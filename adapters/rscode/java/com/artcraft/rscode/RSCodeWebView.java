package com.artcraft.rscode;

import android.app.Activity;
import android.content.Context;
import android.content.pm.ApplicationInfo;
import android.graphics.Color;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.text.InputType;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputConnection;
import android.view.inputmethod.InputMethodManager;
import android.webkit.ConsoleMessage;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.zip.GZIPInputStream;

/**
 * Android WebView hosts for RSCode's webviews (webview panels, extension README/details,
 * custom editors, welcome media and editor insets).
 *
 * <p>NativeActivity takes ownership of the activity window's surface, so HWUI does not draw
 * views added to {@code android.R.id.content}. Each webview therefore lives in its own
 * {@code TYPE_APPLICATION_PANEL} window managed by {@link WindowManager}; the window follows
 * the GPUI bounds given by Rust, sits above the Vulkan surface, and passes touches outside its
 * bounds to the activity behind it. Requests for the host page and {@code vscode-resource}
 * URLs are answered by Rust through {@link #nativeServe} (the same {@code Resources::serve}
 * the macOS/Linux/Windows hosts use), and the bridge script talks to the page via the
 * {@code RSCodeWebViewHost} JavaScript interface. The window is made focusable while the page
 * owns the keyboard and non-focusable while GPUI owns it.
 */
public final class RSCodeWebView {
    private static final String TAG = "RSCodeWebView";

    private static void logInfo(String message) {
        System.err.println("I/" + TAG + ": " + message);
    }

    private static void logWarn(String message) {
        System.err.println("W/" + TAG + ": " + message);
    }

    private static void logWarn(String message, Throwable error) {
        System.err.println("W/" + TAG + ": " + message);
        if (error != null) {
            error.printStackTrace(System.err);
        }
    }

    private static void logError(String message, Throwable error) {
        System.err.println("E/" + TAG + ": " + message);
        if (error != null) {
            error.printStackTrace(System.err);
        }
    }

    private final Activity activity;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final WindowManager windowManager;
    private final Map<Long, Entry> entries = new HashMap<>();
    private volatile boolean anyFocusable = false;
    private boolean debuggingEnabled = false;

    public RSCodeWebView(Activity activity) {
        this.activity = activity;
        this.windowManager = activity.getWindowManager();
    }

    private static final class Entry {
        final WebViewOverlay overlay;
        final WebView webView;
        final String url;
        final WindowManager.LayoutParams params;
        boolean loaded;
        boolean showing;
        boolean focusable;

        Entry(long handle, Activity activity, WebViewOverlay overlay, WebView webView, String url) {
            this.overlay = overlay;
            this.webView = webView;
            this.url = url;
            int flags = WindowManager.LayoutParams.FLAG_HARDWARE_ACCELERATED
                    | WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                    | WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL;
            this.params = new WindowManager.LayoutParams(
                    0,
                    0,
                    WindowManager.LayoutParams.TYPE_APPLICATION_PANEL,
                    flags,
                    PixelFormat.TRANSLUCENT);
            this.params.gravity = Gravity.TOP | Gravity.START;
            this.params.softInputMode = WindowManager.LayoutParams.SOFT_INPUT_ADJUST_NOTHING
                    | WindowManager.LayoutParams.SOFT_INPUT_STATE_UNCHANGED;
            this.params.windowAnimations = 0;
            this.params.setTitle("RSCodeWebView-" + handle);
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                this.params.layoutInDisplayCutoutMode =
                        WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS;
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                this.params.setFitInsetsTypes(0);
            }
            this.params.token = activity.getWindow() == null || activity.getWindow().getDecorView() == null
                    ? null : activity.getWindow().getDecorView().getWindowToken();
        }
    }

    public static final class JsBridge {
        private final long handle;

        JsBridge(long handle) {
            this.handle = handle;
        }

        @JavascriptInterface
        public void postMessage(String message) {
            try {
                nativePostMessage(handle, message == null ? "" : message);
            } catch (Throwable error) {
                logWarn("webview bridge postMessage failed", error);
            }
        }
    }

    /**
     * Android WebView cannot navigate to a custom scheme (and does not call
     * shouldInterceptRequest for one), so present upstream's
     * {@code vscode-webview://<hash>/...} host page as an https URL on the
     * {@code vscode-webview.vscode-cdn.net} host family. The Rust bridge maps that host
     * back to {@code vscode-webview://} before calling {@code Resources::serve}.
     */
    private static String webViewLoadUrl(String url) {
        if (url == null) {
            return null;
        }
        android.net.Uri uri = android.net.Uri.parse(url);
        if (uri == null) {
            return url;
        }
        String scheme = uri.getScheme();
        String host = uri.getHost();
        if (scheme != null && scheme.equalsIgnoreCase("vscode-webview")
                && host != null && !host.isEmpty()) {
            return uri.buildUpon()
                    .scheme("https")
                    .authority(host + ".vscode-webview.vscode-cdn.net")
                    .build()
                    .toString();
        }
        return url;
    }

    /**
     * Android may restore/request focus on the first focusable child of the panel window even while
     * the window is NOT_FOCUSABLE (for example when the activity handles a hardware key event).
     * That would make the host page report DOM focus, which RSCode's did-focus handler answers by
     * taking the keyboard, stealing OS focus back from GPUI. Only allow the WebView view to take
     * focus while the overlay window itself is focusable.
     */
    private final class FocusGuardedWebView extends WebView {
        private final long handle;
        private boolean pendingImeShow = false;
        private long lastTouchUptimeMs = 0L;

        FocusGuardedWebView(Activity activity, long handle) {
            super(activity);
            this.handle = handle;
        }

        void noteTouch() {
            lastTouchUptimeMs = SystemClock.uptimeMillis();
        }

        @Override
        public boolean requestFocus(int direction, Rect previouslyFocusedRect) {
            Entry entry = entries.get(handle);
            if (entry == null || !entry.focusable) {
                return false;
            }
            return super.requestFocus(direction, previouslyFocusedRect);
        }

        @Override
        public InputConnection onCreateInputConnection(EditorInfo outAttrs) {
            InputConnection connection = super.onCreateInputConnection(outAttrs);
            boolean touchedRecently = (SystemClock.uptimeMillis() - lastTouchUptimeMs) < 1000L;
            if (connection != null && outAttrs != null && outAttrs.inputType != InputType.TYPE_NULL && touchedRecently) {
                pendingImeShow = true;
                if (hasWindowFocus()) {
                    // Android may invoke showSoftInput before InputMethodManager finishes binding mServedView
                    // (PHASE_CLIENT_VIEW_SERVED); retry shortly after focus settles.
                    postDelayed(this::flushPendingImeShow, 60L);
                }
            } else {
                pendingImeShow = false;
            }
            return connection;
        }

        @Override
        public void onWindowFocusChanged(boolean hasWindowFocus) {
            super.onWindowFocusChanged(hasWindowFocus);
            if (hasWindowFocus && pendingImeShow) {
                postDelayed(this::flushPendingImeShow, 30L);
            }
        }

        private void flushPendingImeShow() {
            if (!pendingImeShow) {
                return;
            }
            Entry entry = entries.get(handle);
            if (entry == null || !entry.focusable || !hasWindowFocus()) {
                return;
            }
            pendingImeShow = false;
            InputMethodManager imm = (InputMethodManager) activity.getSystemService(Context.INPUT_METHOD_SERVICE);
            if (imm != null) {
                if (!imm.isActive(this)) {
                    imm.restartInput(this);
                }
                imm.showSoftInput(this, 0);
            }
        }
    }

    public void create(final long handle, final String url, final float gpuiScale) {
        mainHandler.post(() -> {
            try {
                if (entries.containsKey(handle)) {
                    return;
                }
                enableDebuggingIfDebuggable();
                float renderFactor = renderFactorFor(gpuiScale);
                WebView webView = new FocusGuardedWebView(activity, handle);
                webView.setBackgroundColor(Color.TRANSPARENT);
                webView.setFocusable(true);
                webView.setFocusableInTouchMode(true);
                WebSettings settings = webView.getSettings();
                settings.setJavaScriptEnabled(true);
                settings.setDomStorageEnabled(true);
                settings.setDatabaseEnabled(true);
                settings.setAllowFileAccess(false);
                settings.setAllowContentAccess(false);
                // Explicit even though the defaults are false on API 30+: minSdk 28 still defaults
                // these to allowed on older releases.
                settings.setAllowFileAccessFromFileURLs(false);
                settings.setAllowUniversalAccessFromFileURLs(false);
                settings.setMediaPlaybackRequiresUserGesture(false);
                settings.setSupportMultipleWindows(false);
                settings.setJavaScriptCanOpenWindowsAutomatically(false);
                settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
                // WebSettings only offers global mixed-content/cookie switches, not per-host ones, so
                // they stay on for the loopback extension frames. The exposure is bounded by
                // shouldOverrideUrlLoading, which keeps the main frame on the page's own origin.
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
                    settings.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
                    CookieManager.getInstance().setAcceptThirdPartyCookies(webView, true);
                }
                // Chromium's own JavaScript bridges are not needed and are a known attack surface.
                webView.removeJavascriptInterface("searchBoxJavaBridge_");
                webView.removeJavascriptInterface("accessibility");
                webView.removeJavascriptInterface("accessibilityTraversal");
                webView.addJavascriptInterface(new JsBridge(handle), "RSCodeWebViewHost");
                webView.setWebViewClient(new Client(handle));
                webView.setWebChromeClient(new WebChromeClient() {
                    @Override
                    public boolean onConsoleMessage(ConsoleMessage message) {
                        if (message == null) return false;
                        ConsoleMessage.MessageLevel level = message.messageLevel();
                        if (level == ConsoleMessage.MessageLevel.ERROR || level == ConsoleMessage.MessageLevel.WARNING) {
                            logWarn("console " + level + ": " + message.message() + " (" + message.sourceId() + ":" + message.lineNumber() + ")");
                        }
                        return true;
                    }
                });
                webView.setOnFocusChangeListener((view, hasFocus) -> {
                    try {
                        nativeFocusChanged(handle, hasFocus);
                    } catch (Throwable ignored) {}
                });

                WebViewOverlay overlay = new WebViewOverlay(activity, handle);
                overlay.setRenderFactor(renderFactor);
                overlay.addView(webView, new FrameLayout.LayoutParams(1, 1));
                entries.put(handle, new Entry(handle, activity, overlay, webView, url));
            } catch (Throwable error) {
                logError("webviewCreate failed", error);
            }
        });
    }

    public void destroy(final long handle) {
        mainHandler.post(() -> {
            Entry entry = entries.remove(handle);
            if (entry == null) {
                return;
            }
            try {
                if (entry.showing) {
                    entry.showing = false;
                    windowManager.removeViewImmediate(entry.overlay);
                }
                entry.overlay.removeAllViews();
                entry.webView.stopLoading();
                entry.webView.destroy();
            } catch (Throwable error) {
                logWarn("webviewDestroy failed", error);
            } finally {
                refreshFocusFlag();
            }
        });
    }

    public void setFrame(
            final long handle,
            final int clipLeft,
            final int clipTop,
            final int clipWidth,
            final int clipHeight,
            final int frameLeft,
            final int frameTop,
            final int frameWidth,
            final int frameHeight) {
        setFrameWithScale(handle, clipLeft, clipTop, clipWidth, clipHeight, frameLeft, frameTop, frameWidth, frameHeight, Float.NaN);
    }

    public void setFrameWithScale(
            final long handle,
            final int clipLeft,
            final int clipTop,
            final int clipWidth,
            final int clipHeight,
            final int frameLeft,
            final int frameTop,
            final int frameWidth,
            final int frameHeight,
            final float gpuiScale) {
        mainHandler.post(() -> {
            Entry entry = entries.get(handle);
            if (entry == null) {
                return;
            }
            if (gpuiScale > 0f && Float.isFinite(gpuiScale)) {
                entry.overlay.setRenderFactor(renderFactorFor(gpuiScale));
            }
            int width = Math.max(1, clipWidth);
            int height = Math.max(1, clipHeight);
            entry.params.x = clipLeft;
            entry.params.y = clipTop;
            entry.params.width = width;
            entry.params.height = height;
            entry.overlay.setGeometry(clipLeft, clipTop, width, height, frameLeft, frameTop, frameWidth, frameHeight);
            try {
                if (!entry.showing) {
                    if (entry.params.token == null) {
                        logWarn("webview window token is null");
                        return;
                    }
                    entry.showing = true;
                    windowManager.addView(entry.overlay, entry.params);
                    if (entry.focusable) {
                        entry.webView.requestFocus();
                    }
                } else {
                    windowManager.updateViewLayout(entry.overlay, entry.params);
                }
                if (!entry.loaded && entry.url != null && !entry.url.isEmpty()) {
                    entry.loaded = true;
                    entry.webView.loadUrl(webViewLoadUrl(entry.url));
                }
            } catch (Throwable error) {
                logWarn("webviewSetFrame failed", error);
            }
        });
    }

    private float renderFactorFor(float gpuiScale) {
        float density = activity.getResources().getDisplayMetrics().density;
        float renderFactor = (density > 0f && gpuiScale > 0f) ? gpuiScale / density : 1f;
        if (!(renderFactor > 0f) || Math.abs(renderFactor - 1f) < 0.01f) {
            renderFactor = 1f;
        }
        return renderFactor;
    }

    public void setScale(final long handle, final float gpuiScale) {
        mainHandler.post(() -> {
            Entry entry = entries.get(handle);
            if (entry == null) {
                return;
            }
            entry.overlay.setRenderFactor(renderFactorFor(gpuiScale));
        });
    }

    public void setVisible(final long handle, final boolean visible) {
        mainHandler.post(() -> {
            Entry entry = entries.get(handle);
            if (entry == null) {
                return;
            }
            if (!visible) {
                hide(entry);
            }
        });
    }

    public void setHitRects(final long handle, final int[] rects, final int[] hole) {
        mainHandler.post(() -> {
            Entry entry = entries.get(handle);
            if (entry == null) {
                return;
            }
            entry.overlay.setHitRects(rects, hole);
        });
    }

    public void evaluate(final long handle, final String script) {
        if (script == null) {
            return;
        }
        mainHandler.post(() -> {
            Entry entry = entries.get(handle);
            if (entry == null) {
                return;
            }
            try {
                entry.webView.evaluateJavascript(script, null);
            } catch (Throwable error) {
                logWarn("webviewEvaluate failed", error);
            }
        });
    }

    public void focus(final long handle) {
        mainHandler.post(() -> {
            Entry entry = entries.get(handle);
            if (entry == null) {
                return;
            }
            try {
                setEntryFocusable(entry, true);
                entry.webView.requestFocus();
            } catch (Throwable error) {
                logWarn("webviewFocus failed", error);
            }
        });
    }

    public void releaseFocus(final long handle) {
        mainHandler.post(() -> {
            Entry entry = entries.get(handle);
            if (entry == null) {
                return;
            }
            clearWebViewFocus(entry);
        });
    }

    public void editCommand(final long handle, final String command) {
        if (command == null || command.isEmpty()) {
            return;
        }
        mainHandler.post(() -> {
            Entry entry = entries.get(handle);
            if (entry == null) {
                return;
            }
            setEntryFocusable(entry, true);
            entry.webView.requestFocus();
            int keyCode;
            int metaState = 0;
            switch (command) {
                case "cut":
                    keyCode = KeyEvent.KEYCODE_CUT;
                    break;
                case "copy":
                    keyCode = KeyEvent.KEYCODE_COPY;
                    break;
                case "paste":
                    keyCode = KeyEvent.KEYCODE_PASTE;
                    break;
                case "selectAll":
                    keyCode = KeyEvent.KEYCODE_A;
                    metaState = KeyEvent.META_CTRL_ON | KeyEvent.META_CTRL_LEFT_ON;
                    break;
                case "undo":
                    keyCode = KeyEvent.KEYCODE_Z;
                    metaState = KeyEvent.META_CTRL_ON | KeyEvent.META_CTRL_LEFT_ON;
                    break;
                case "redo":
                    keyCode = KeyEvent.KEYCODE_Z;
                    metaState = KeyEvent.META_CTRL_ON | KeyEvent.META_CTRL_LEFT_ON
                            | KeyEvent.META_SHIFT_ON | KeyEvent.META_SHIFT_LEFT_ON;
                    break;
                default:
                    return;
            }
            long now = SystemClock.uptimeMillis();
            entry.webView.dispatchKeyEvent(new KeyEvent(now, now, KeyEvent.ACTION_DOWN, keyCode, 0, metaState));
            entry.webView.dispatchKeyEvent(new KeyEvent(now, now, KeyEvent.ACTION_UP, keyCode, 0, metaState));
        });
    }

    public void openInspector(final long handle) {
        mainHandler.post(() -> {
            if (enableDebuggingIfDebuggable()) {
                logInfo("WebView debugging enabled; inspect with chrome://inspect");
            }
        });
    }

    /** Called from GPUI's input path: a touch reached the native surface behind every webview. */
    public void onNativeTouchDown() {
        if (!anyFocusable) {
            return;
        }
        mainHandler.post(() -> {
            for (Entry entry : entries.values()) {
                if (entry.focusable) {
                    clearWebViewFocus(entry);
                }
            }
        });
    }

    private void hide(Entry entry) {
        try {
            clearWebViewFocus(entry);
            if (entry.showing) {
                entry.showing = false;
                windowManager.removeViewImmediate(entry.overlay);
            }
        } catch (Throwable error) {
            logWarn("webview hide failed", error);
        } finally {
            refreshFocusFlag();
        }
    }

    private void setEntryFocusable(Entry entry, boolean focusable) {
        if (entry.focusable == focusable) {
            return;
        }
        entry.focusable = focusable;
        if (focusable) {
            entry.params.flags &= ~WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE;
        } else {
            entry.params.flags |= WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE;
        }
        entry.params.flags |= WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL;
        if (entry.showing) {
            try {
                windowManager.updateViewLayout(entry.overlay, entry.params);
            } catch (Throwable error) {
                logWarn("webview focus update failed", error);
            }
        }
        refreshFocusFlag();
    }

    private void clearWebViewFocus(Entry entry) {
        if (entry.focusable) {
            setEntryFocusable(entry, false);
        }
        try {
            if (entry.webView.hasFocus()) {
                entry.webView.clearFocus();
            }
        } catch (Throwable ignored) {}
    }

    private void refreshFocusFlag() {
        boolean any = false;
        for (Entry entry : entries.values()) {
            if (entry.focusable) {
                any = true;
                break;
            }
        }
        anyFocusable = any;
    }

    private boolean enableDebuggingIfDebuggable() {
        if (debuggingEnabled) {
            return true;
        }
        try {
            ApplicationInfo info = activity.getApplicationInfo();
            if (info != null && (info.flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0) {
                WebView.setWebContentsDebuggingEnabled(true);
                debuggingEnabled = true;
                return true;
            }
        } catch (Throwable ignored) {}
        return false;
    }

    private final class Client extends WebViewClient {
        private final long handle;

        Client(long handle) {
            this.handle = handle;
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            if (request == null || request.getUrl() == null) {
                return false;
            }
            String scheme = request.getUrl().getScheme();
            scheme = scheme == null ? "" : scheme.toLowerCase(Locale.US);
            if (!request.isForMainFrame()) {
                // Extension iframes (loopback servers) keep working; local files never load in a frame.
                return scheme.equals("file") || scheme.equals("content");
            }
            String url = request.getUrl().toString();
            if (isOwnOrigin(handle, request.getUrl())) {
                return false;
            }
            // The main frame never leaves the page's own origin; a user-tapped web link goes to the
            // system browser instead of replacing the host page.
            if ((scheme.equals("http") || scheme.equals("https")) && request.hasGesture()
                    && activity instanceof RSCodeActivity) {
                ((RSCodeActivity) activity).openExternalUrl(url);
            }
            return true;
        }

        /** True when {@code target} has the origin of the page this webview was created with. */
        private boolean isOwnOrigin(long handle, android.net.Uri target) {
            String host = target.getHost();
            String scheme = target.getScheme();
            if (host == null || scheme == null) {
                return false;
            }
            host = host.toLowerCase(Locale.US);
            scheme = scheme.toLowerCase(Locale.US);
            // The WebView loads the vscode-webview://<hash> host page as
            // https://<hash>.vscode-webview.vscode-cdn.net (see webViewLoadUrl).
            if (scheme.equals("https") && host.endsWith(".vscode-webview.vscode-cdn.net")) {
                return true;
            }
            Entry entry = entries.get(handle);
            if (entry == null || entry.url == null) {
                return false;
            }
            android.net.Uri own = android.net.Uri.parse(entry.url);
            String ownHost = own.getHost();
            String ownScheme = own.getScheme();
            if (ownHost == null || ownScheme == null) {
                return false;
            }
            return ownScheme.equalsIgnoreCase(scheme)
                    && ownHost.equalsIgnoreCase(host)
                    && effectivePort(own) == effectivePort(target);
        }

        private int effectivePort(android.net.Uri uri) {
            int port = uri.getPort();
            if (port != -1) {
                return port;
            }
            String scheme = uri.getScheme();
            return "https".equalsIgnoreCase(scheme) ? 443 : "http".equalsIgnoreCase(scheme) ? 80 : -1;
        }

        @Override
        public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
            try {
                if (request == null || request.getUrl() == null) {
                    return null;
                }
                String url = request.getUrl().toString();
                String range = "";
                Map<String, String> requestHeaders = request.getRequestHeaders();
                if (requestHeaders != null) {
                    for (Map.Entry<String, String> entry : requestHeaders.entrySet()) {
                        if (entry.getKey() != null && entry.getKey().equalsIgnoreCase("range")) {
                            range = entry.getValue() == null ? "" : entry.getValue();
                            break;
                        }
                    }
                }
                String[] meta = new String[4];
                byte[] body = nativeServe(handle, url, range, meta);
                if (meta[0] == null || "skip".equals(meta[0])) {
                    WebResourceResponse loopback = interceptLoopbackFrame(request, url);
                    if (loopback != null) {
                        return loopback;
                    }
                    return null;
                }
                if ("error".equals(meta[0])) {
                    logWarn("webview request failed: " + meta[3]);
                    return null;
                }
                int status = 200;
                try {
                    status = Integer.parseInt(meta[0]);
                } catch (NumberFormatException ignored) {}
                String mime = (meta[1] == null || meta[1].isEmpty()) ? "application/octet-stream" : meta[1];
                String reason = meta[2] == null ? "" : meta[2];
                Map<String, String> headers = new HashMap<>();
                if (meta[3] != null && !meta[3].isEmpty()) {
                    for (String line : meta[3].split("\n")) {
                        int colon = line.indexOf(':');
                        if (colon > 0) {
                            headers.put(line.substring(0, colon).trim(), line.substring(colon + 1).trim());
                        }
                    }
                }
                byte[] bytes = body == null ? new byte[0] : body;
                String encoding = null;
                if (mime.startsWith("text/") || mime.contains("javascript") || mime.contains("json") || mime.contains("xml")) {
                    encoding = "utf-8";
                }
                return new WebResourceResponse(mime, encoding, status, reason, headers, new ByteArrayInputStream(bytes));
            } catch (Throwable error) {
                logWarn("shouldInterceptRequest failed", error);
                return null;
            }
        }

        private static String headerIgnoreCase(Map<String, String> headers, String name) {
            if (headers == null) return null;
            for (Map.Entry<String, String> entry : headers.entrySet()) {
                if (entry.getKey() != null && entry.getKey().equalsIgnoreCase(name)) {
                    return entry.getValue();
                }
            }
            return null;
        }

        private static boolean policyBlocksFraming(String policy) {
            if (policy == null) return false;
            for (String directive : policy.split(";")) {
                String trimmed = directive.trim();
                String lower = trimmed.toLowerCase(Locale.US);
                if (lower.equals("frame-ancestors") || lower.startsWith("frame-ancestors ")
                        || lower.startsWith("frame-ancestors\t")) {
                    return true;
                }
            }
            return false;
        }

        private static String stripFrameAncestors(String policy) {
            StringBuilder result = new StringBuilder();
            for (String directive : policy.split(";")) {
                String trimmed = directive.trim();
                if (trimmed.isEmpty()) continue;
                String lower = trimmed.toLowerCase(Locale.US);
                if (lower.equals("frame-ancestors") || lower.startsWith("frame-ancestors ")
                        || lower.startsWith("frame-ancestors\t")) {
                    continue;
                }
                if (result.length() > 0) result.append("; ");
                result.append(trimmed);
            }
            return result.toString();
        }

        private static byte[] readLimited(InputStream input, int limit) throws IOException {
            ByteArrayOutputStream output = new ByteArrayOutputStream();
            byte[] buffer = new byte[16384];
            int read;
            while ((read = input.read(buffer)) > 0) {
                if (output.size() + read > limit) return null;
                output.write(buffer, 0, read);
            }
            return output.toByteArray();
        }

        private static String joinHeaderValues(List<String> values) {
            StringBuilder joined = new StringBuilder();
            for (String value : values) {
                if (value == null) continue;
                if (joined.length() > 0) joined.append(", ");
                joined.append(value);
            }
            return joined.toString();
        }

        /**
         * Extension UIs embedded in webviews often frame a localhost server whose CSP
         * only allows VS Code's vscode-webview: scheme. RSCode's webviews run on the
         * https vscode-webview.vscode-cdn.net origin, so Chromium blocks that iframe
         * with frame-ancestors even though the extension binary works. Answer such
         * loopback HTML frame loads with the same body and headers minus
         * frame-ancestors (cookies are forwarded through CookieManager).
         */
        private WebResourceResponse interceptLoopbackFrame(WebResourceRequest request, String url) {
            try {
                if (request == null || request.isForMainFrame() || !"GET".equalsIgnoreCase(request.getMethod())) {
                    return null;
                }
                URL target = new URL(url);
                if (!"http".equalsIgnoreCase(target.getProtocol())) {
                    return null;
                }
                String host = target.getHost();
                if (host == null) return null;
                host = host.toLowerCase(Locale.US);
                if (!(host.equals("127.0.0.1") || host.equals("localhost") || host.equals("::1") || host.equals("[::1]"))) {
                    return null;
                }
                Map<String, String> requestHeaders = request.getRequestHeaders();
                String accept = headerIgnoreCase(requestHeaders, "Accept");
                String destination = headerIgnoreCase(requestHeaders, "Sec-Fetch-Dest");
                boolean htmlFrame = accept != null && accept.toLowerCase(Locale.US).contains("text/html");
                if (!htmlFrame && destination != null) {
                    String dest = destination.toLowerCase(Locale.US);
                    htmlFrame = dest.equals("iframe") || dest.equals("frame") || dest.equals("embed") || dest.equals("object");
                }
                if (!htmlFrame) {
                    return null;
                }
                HttpURLConnection connection = (HttpURLConnection) target.openConnection();
                connection.setInstanceFollowRedirects(false);
                connection.setConnectTimeout(10000);
                connection.setReadTimeout(30000);
                connection.setRequestMethod("GET");
                connection.setRequestProperty("Accept-Encoding", "identity");
                if (requestHeaders != null) {
                    for (Map.Entry<String, String> header : requestHeaders.entrySet()) {
                        String name = header.getKey();
                        String value = header.getValue();
                        if (name == null || value == null) continue;
                        String lower = name.toLowerCase(Locale.US);
                        if (lower.equals("accept-encoding") || lower.equals("host") || lower.equals("connection")
                                || lower.equals("content-length") || lower.equals("transfer-encoding")
                                || lower.equals("upgrade") || lower.equals("proxy-connection")) {
                            continue;
                        }
                        try {
                            connection.setRequestProperty(name, value);
                        } catch (Throwable ignored) {}
                    }
                }
                String cookie = CookieManager.getInstance().getCookie(url);
                if (cookie != null && !cookie.isEmpty()) {
                    connection.setRequestProperty("Cookie", cookie);
                }
                int status = connection.getResponseCode();
                if (status < 200 || status >= 300) {
                    connection.disconnect();
                    return null;
                }
                String reason = connection.getResponseMessage();
                Map<String, List<String>> rawHeaders = connection.getHeaderFields();
                String contentType = connection.getContentType();
                String mime = "text/html";
                String encoding = "utf-8";
                if (contentType != null) {
                    int semicolon = contentType.indexOf(';');
                    String base = (semicolon >= 0 ? contentType.substring(0, semicolon) : contentType).trim();
                    if (!base.isEmpty()) mime = base;
                    int charset = contentType.toLowerCase(Locale.US).indexOf("charset=");
                    if (charset >= 0) {
                        String value = contentType.substring(charset + "charset=".length()).trim();
                        int end = value.indexOf(';');
                        if (end >= 0) value = value.substring(0, end);
                        value = value.trim().replace("\"", "");
                        if (!value.isEmpty()) encoding = value;
                    }
                }
                if (!mime.toLowerCase(Locale.US).contains("html")) {
                    connection.disconnect();
                    return null;
                }
                boolean blocksFraming = false;
                if (rawHeaders != null) {
                    for (Map.Entry<String, List<String>> entry : rawHeaders.entrySet()) {
                        String name = entry.getKey();
                        List<String> values = entry.getValue();
                        if (name == null || values == null) continue;
                        if (name.equalsIgnoreCase("Content-Security-Policy")
                                || name.equalsIgnoreCase("Content-Security-Policy-Report-Only")) {
                            for (String policy : values) {
                                if (policyBlocksFraming(policy)) blocksFraming = true;
                            }
                        } else if (name.equalsIgnoreCase("Set-Cookie")) {
                            for (String value : values) {
                                if (value != null) CookieManager.getInstance().setCookie(url, value);
                            }
                        }
                    }
                }
                if (!blocksFraming) {
                    connection.disconnect();
                    return null;
                }
                InputStream rawStream = connection.getInputStream();
                String contentEncoding = connection.getContentEncoding();
                InputStream stream = rawStream;
                if (contentEncoding != null && contentEncoding.toLowerCase(Locale.US).contains("gzip")) {
                    stream = new GZIPInputStream(rawStream);
                }
                byte[] bytes;
                try (InputStream managed = stream) {
                    bytes = readLimited(managed, 4 * 1024 * 1024);
                }
                connection.disconnect();
                if (bytes == null) {
                    return null;
                }
                Map<String, String> responseHeaders = new HashMap<>();
                if (rawHeaders != null) {
                    for (Map.Entry<String, List<String>> entry : rawHeaders.entrySet()) {
                        String name = entry.getKey();
                        List<String> values = entry.getValue();
                        if (name == null || values == null || values.isEmpty()) continue;
                        String lower = name.toLowerCase(Locale.US);
                        if (lower.equals("content-length") || lower.equals("content-encoding")
                                || lower.equals("transfer-encoding") || lower.equals("connection")
                                || lower.equals("set-cookie")) {
                            continue;
                        }
                        String joined = joinHeaderValues(values);
                        if (joined.isEmpty()) continue;
                        if (lower.equals("content-security-policy")
                                || lower.equals("content-security-policy-report-only")) {
                            String stripped = stripFrameAncestors(joined);
                            if (!stripped.isEmpty()) responseHeaders.put(name, stripped);
                        } else {
                            responseHeaders.put(name, joined);
                        }
                    }
                }
                if (reason == null || reason.isEmpty()) reason = "OK";
                String html = new String(bytes, StandardCharsets.UTF_8);
                if (html.contains("__APP_CONFIG__")) {
                    // RSCode hosts webviews directly at https://<hash>.vscode-webview.vscode-cdn.net
                    // without Electron's vscode-file:// outer ancestor; whitelist that host site in
                    // __APP_CONFIG__.allowedDomains so embedded extension UIs accept parent replies.
                    String allowHostSite = "<script>(function(){var c=window.__APP_CONFIG__=window.__APP_CONFIG__||{};var d=c.allowedDomains=Array.isArray(c.allowedDomains)?c.allowedDomains:[];if(d.indexOf('vscode-webview.vscode-cdn.net')<0)d.push('vscode-webview.vscode-cdn.net');})();</script>";
                    int headClose = html.toLowerCase(Locale.US).indexOf("</head>");
                    if (headClose >= 0) {
                        html = html.substring(0, headClose) + allowHostSite + html.substring(headClose);
                        bytes = html.getBytes(StandardCharsets.UTF_8);
                    }
                }
                logInfo("relaxed loopback frame CSP for " + target.getHost() + ":" + target.getPort() + target.getPath());
                return new WebResourceResponse(mime, encoding, status, reason, responseHeaders, new ByteArrayInputStream(bytes));
            } catch (Throwable error) {
                logWarn("loopback frame intercept failed", error);
                return null;
            }
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (request != null && request.isForMainFrame()) {
                logWarn("webview load error: " + (error == null ? "" : error.getDescription()) + " for " + request.getUrl());
            }
        }

        @Override
        public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse response) {
            if (request != null && request.isForMainFrame() && response != null) {
                logWarn("webview HTTP " + response.getStatusCode() + " for " + request.getUrl());
            }
        }

        @Override
        public boolean onRenderProcessGone(WebView view, android.webkit.RenderProcessGoneDetail detail) {
            logWarn("webview renderer gone (crashed=" + (detail == null ? "?" : detail.didCrash()) + ")");
            destroy(handle);
            return true;
        }
    }

    private final class WebViewOverlay extends FrameLayout {
        private final long handle;
        private int[] hitRects;
        private int[] hole;
        private float renderFactor = 1f;
        private boolean hasGeometry = false;
        private int clipLeft, clipTop, clipWidth, clipHeight;
        private int frameLeft, frameTop, frameWidth, frameHeight;

        WebViewOverlay(Context context, long handle) {
            super(context);
            this.handle = handle;
            setBackgroundColor(Color.TRANSPARENT);
            setClipChildren(true);
            setClipToPadding(true);
            setFocusable(false);
            setFocusableInTouchMode(false);
        }

        void setRenderFactor(float factor) {
            float next = factor > 0f ? factor : 1f;
            if (Math.abs(next - this.renderFactor) < 0.0001f) {
                return;
            }
            this.renderFactor = next;
            applyGeometry();
        }

        void setHitRects(int[] rects, int[] hole) {
            this.hitRects = rects;
            this.hole = hole;
        }

        void setGeometry(int clipLeft, int clipTop, int clipWidth, int clipHeight, int frameLeft, int frameTop, int frameWidth, int frameHeight) {
            this.clipLeft = clipLeft;
            this.clipTop = clipTop;
            this.clipWidth = clipWidth;
            this.clipHeight = clipHeight;
            this.frameLeft = frameLeft;
            this.frameTop = frameTop;
            this.frameWidth = frameWidth;
            this.frameHeight = frameHeight;
            this.hasGeometry = true;
            applyGeometry();
        }

        private void applyGeometry() {
            if (!hasGeometry || getChildCount() == 0) {
                return;
            }
            View child = getChildAt(0);
            int layoutWidth = Math.max(1, Math.round(frameWidth / renderFactor));
            int layoutHeight = Math.max(1, Math.round(frameHeight / renderFactor));
            FrameLayout.LayoutParams cp = (FrameLayout.LayoutParams) child.getLayoutParams();
            if (cp == null) {
                cp = new FrameLayout.LayoutParams(layoutWidth, layoutHeight);
            }
            cp.width = layoutWidth;
            cp.height = layoutHeight;
            cp.leftMargin = frameLeft - clipLeft;
            cp.topMargin = frameTop - clipTop;
            cp.gravity = Gravity.TOP | Gravity.START;
            child.setLayoutParams(cp);
            child.setPivotX(0f);
            child.setPivotY(0f);
            child.setScaleX(renderFactor);
            child.setScaleY(renderFactor);
        }

        @Override
        public boolean dispatchTouchEvent(MotionEvent event) {
            if (event != null && event.getActionMasked() == MotionEvent.ACTION_DOWN) {
                if (!allowedTouch(event.getX(), event.getY())) {
                    return false;
                }
                Entry entry = entries.get(handle);
                if (entry != null) {
                    onOverlayTouch(entry);
                }
            }
            return super.dispatchTouchEvent(event);
        }

        @Override
        public boolean dispatchKeyEvent(KeyEvent event) {
            if (event != null && (event.getKeyCode() == KeyEvent.KEYCODE_BACK || event.getKeyCode() == KeyEvent.KEYCODE_ESCAPE)) {
                if (event.getAction() == KeyEvent.ACTION_UP) {
                    Entry entry = entries.get(handle);
                    if (entry != null) {
                        onOverlayBack(entry);
                    }
                }
                return true;
            }
            return super.dispatchKeyEvent(event);
        }

        private boolean allowedTouch(float x, float y) {
            if (hole != null && hole.length >= 4 && inside(x, y, hole[0], hole[1], hole[2], hole[3])) {
                return false;
            }
            if (hitRects == null || hitRects.length < 4) {
                return true;
            }
            for (int i = 0; i + 3 < hitRects.length; i += 4) {
                if (inside(x, y, hitRects[i], hitRects[i + 1], hitRects[i + 2], hitRects[i + 3])) {
                    return true;
                }
            }
            return false;
        }

        private boolean inside(float x, float y, int left, int top, int width, int height) {
            return x >= left && y >= top && x < left + width && y < top + height;
        }
    }

    private void onOverlayTouch(Entry entry) {
        try {
            if (entry.webView instanceof FocusGuardedWebView) {
                ((FocusGuardedWebView) entry.webView).noteTouch();
            }
            setEntryFocusable(entry, true);
            entry.webView.requestFocus();
        } catch (Throwable error) {
            logWarn("webview touch focus failed", error);
        }
    }

    private void onOverlayBack(Entry entry) {
        try {
            InputMethodManager imm = (InputMethodManager) activity.getSystemService(Context.INPUT_METHOD_SERVICE);
            if (imm != null && imm.isAcceptingText()) {
                imm.hideSoftInputFromWindow(entry.webView.getWindowToken(), 0);
                return;
            }
            if (entry.webView.canGoBack()) {
                entry.webView.goBack();
                return;
            }
            clearWebViewFocus(entry);
        } catch (Throwable ignored) {}
    }

    private static native byte[] nativeServe(long handle, String url, String range, String[] result);
    private static native void nativePostMessage(long handle, String message);
    private static native void nativeFocusChanged(long handle, boolean focused);
}

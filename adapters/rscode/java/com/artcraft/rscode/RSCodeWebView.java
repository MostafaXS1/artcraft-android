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
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowManager;
import android.view.inputmethod.InputMethodManager;
import android.webkit.ConsoleMessage;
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
import java.util.HashMap;
import java.util.Map;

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
        final long handle;
        final WebViewOverlay overlay;
        final WebView webView;
        final String url;
        final WindowManager.LayoutParams params;
        boolean loaded;
        boolean showing;
        boolean focusable;

        Entry(long handle, Activity activity, WebViewOverlay overlay, WebView webView, String url) {
            this.handle = handle;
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
                String text = message == null ? "" : message;
                if (text.contains("\"did-focus\"") || text.contains("\"did-blur\"")) {
                    logInfo("bridge handle=" + handle + " " + text);
                }
                nativePostMessage(handle, text);
            } catch (Throwable error) {
                logWarn("webview bridge postMessage failed", error);
            }
        }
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

        FocusGuardedWebView(Activity activity, long handle) {
            super(activity);
            this.handle = handle;
        }

        @Override
        public boolean requestFocus(int direction, Rect previouslyFocusedRect) {
            Entry entry = entries.get(handle);
            if (entry == null || !entry.focusable) {
                logInfo("ignoring requestFocus handle=" + handle);
                return false;
            }
            return super.requestFocus(direction, previouslyFocusedRect);
        }
    }

    public void create(final long handle, final String url, final float gpuiScale) {
        mainHandler.post(() -> {
            try {
                if (entries.containsKey(handle)) {
                    return;
                }
                enableDebuggingIfDebuggable();
                float density = activity.getResources().getDisplayMetrics().density;
                float renderFactor = (density > 0f && gpuiScale > 0f) ? gpuiScale / density : 1f;
                if (!(renderFactor > 0f) || Math.abs(renderFactor - 1f) < 0.01f) {
                    renderFactor = 1f;
                }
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
                settings.setMediaPlaybackRequiresUserGesture(false);
                settings.setSupportMultipleWindows(false);
                settings.setJavaScriptCanOpenWindowsAutomatically(false);
                settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
                    settings.setMixedContentMode(WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE);
                }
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
                    logInfo("view focus handle=" + handle + " hasFocus=" + hasFocus);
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
        mainHandler.post(() -> {
            Entry entry = entries.get(handle);
            if (entry == null) {
                return;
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
                    entry.webView.loadUrl(entry.url);
                }
            } catch (Throwable error) {
                logWarn("webviewSetFrame failed", error);
            }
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
        logInfo("request focus handle=" + handle);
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
        logInfo("release focus handle=" + handle);
        mainHandler.post(() -> {
            Entry entry = entries.get(handle);
            if (entry == null) {
                return;
            }
            clearWebViewFocus(entry);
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
        logInfo("native touch down");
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
        logInfo("focusable handle=" + entry.handle + " focusable=" + focusable);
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
            this.renderFactor = factor > 0f ? factor : 1f;
        }

        void setHitRects(int[] rects, int[] hole) {
            this.hitRects = rects;
            this.hole = hole;
        }

        void setGeometry(int clipLeft, int clipTop, int clipWidth, int clipHeight, int frameLeft, int frameTop, int frameWidth, int frameHeight) {
            if (getChildCount() > 0) {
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
        logInfo("overlay touch focus handle=" + entry.handle);
        try {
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

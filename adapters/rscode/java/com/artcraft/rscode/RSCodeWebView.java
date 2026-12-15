package com.artcraft.rscode;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Context;
import android.content.pm.ApplicationInfo;
import android.graphics.Color;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.ViewParent;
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
 * custom editors, welcome media, notebook back layer and editor insets).
 *
 * <p>Each webview is an overlay in the activity's content FrameLayout above GPUI's native
 * surface. Rust places it with logical GPUI bounds converted to physical pixels; requests
 * for the upstream host page and {@code vscode-resource} URLs are answered by Rust through
 * {@link #nativeServe} (the same {@code Resources::serve} the macOS/Linux/Windows hosts use),
 * and the bridge script talks to the page via the {@code RSCodeWebViewHost} JavaScript
 * interface. All view operations are posted to the Java main thread; the native methods are
 * called from WebView threads and marshal requests to GPUI's main loop.</p>
 */
public final class RSCodeWebView {
    private static final String TAG = "RSCodeWebView";

    private final Activity activity;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final Map<Long, Entry> entries = new HashMap<>();
    private ViewGroup content;
    private boolean debuggingEnabled = false;

    public RSCodeWebView(Activity activity) {
        this.activity = activity;
    }

    private static final class Entry {
        final WebViewOverlay overlay;
        final WebView webView;

        Entry(WebViewOverlay overlay, WebView webView) {
            this.overlay = overlay;
            this.webView = webView;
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
                Log.w(TAG, "webview bridge postMessage failed", error);
            }
        }
    }

    public void create(final long handle, final String url) {
        mainHandler.post(() -> {
            try {
                if (entries.containsKey(handle)) {
                    return;
                }
                if (!ensureContent()) {
                    Log.w(TAG, "No content view to host webview");
                    return;
                }
                enableDebuggingIfDebuggable();
                WebView webView = new WebView(activity);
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
                            Log.w(TAG, "console " + level + ": " + message.message() + " (" + message.sourceId() + ":" + message.lineNumber() + ")");
                        }
                        return true;
                    }
                });
                webView.setOnFocusChangeListener((view, hasFocus) -> {
                    try {
                        nativeFocusChanged(handle, hasFocus);
                    } catch (Throwable ignored) {}
                });

                WebViewOverlay overlay = new WebViewOverlay(activity);
                overlay.addView(webView, new FrameLayout.LayoutParams(0, 0));
                overlay.setVisibility(View.GONE);
                FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(0, 0);
                lp.gravity = Gravity.TOP | Gravity.START;
                content.addView(overlay, lp);
                entries.put(handle, new Entry(overlay, webView));
                if (url != null && !url.isEmpty()) {
                    webView.loadUrl(url);
                }
            } catch (Throwable error) {
                Log.e(TAG, "webviewCreate failed", error);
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
                ViewParent parent = entry.overlay.getParent();
                if (parent instanceof ViewGroup) {
                    ((ViewGroup) parent).removeView(entry.overlay);
                }
                entry.overlay.removeAllViews();
                entry.webView.stopLoading();
                entry.webView.destroy();
            } catch (Throwable error) {
                Log.w(TAG, "webviewDestroy failed", error);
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
            entry.overlay.setGeometry(clipLeft, clipTop, clipWidth, clipHeight, frameLeft, frameTop, frameWidth, frameHeight);
            if (entry.overlay.getVisibility() != View.VISIBLE) {
                entry.overlay.setVisibility(View.VISIBLE);
            }
        });
    }

    public void setVisible(final long handle, final boolean visible) {
        mainHandler.post(() -> {
            Entry entry = entries.get(handle);
            if (entry == null) {
                return;
            }
            if (visible) {
                entry.overlay.setVisibility(View.VISIBLE);
            } else {
                entry.overlay.setVisibility(View.GONE);
                clearWebViewFocus(entry.webView);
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
                Log.w(TAG, "webviewEvaluate failed", error);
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
                entry.webView.setFocusable(true);
                entry.webView.setFocusableInTouchMode(true);
                entry.webView.requestFocus();
            } catch (Throwable error) {
                Log.w(TAG, "webviewFocus failed", error);
            }
        });
    }

    public void releaseFocus(final long handle) {
        mainHandler.post(() -> {
            Entry entry = entries.get(handle);
            if (entry == null) {
                return;
            }
            clearWebViewFocus(entry.webView);
        });
    }

    public void openInspector(final long handle) {
        mainHandler.post(() -> {
            if (enableDebuggingIfDebuggable()) {
                Log.i(TAG, "WebView debugging enabled; inspect with chrome://inspect");
            }
        });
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

    private boolean ensureContent() {
        if (content != null) {
            return true;
        }
        if (activity.getWindow() == null) {
            return false;
        }
        View decor = activity.getWindow().getDecorView();
        if (decor == null) {
            return false;
        }
        View found = decor.findViewById(android.R.id.content);
        if (found instanceof ViewGroup) {
            content = (ViewGroup) found;
            return true;
        }
        return false;
    }

    private void clearWebViewFocus(WebView webView) {
        try {
            if (webView.hasFocus()) {
                webView.clearFocus();
            }
        } catch (Throwable ignored) {}
        // Put the Android focus back on the native content view so keys reach GPUI's input queue.
        if (content != null) {
            try {
                for (int i = 0; i < content.getChildCount(); i++) {
                    View child = content.getChildAt(i);
                    if (!(child instanceof WebViewOverlay)) {
                        child.setFocusable(true);
                        child.setFocusableInTouchMode(true);
                        child.requestFocus();
                        return;
                    }
                }
                content.setFocusable(true);
                content.setFocusableInTouchMode(true);
                content.requestFocus();
            } catch (Throwable ignored) {}
        }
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
                    Log.w(TAG, "webview request failed: " + meta[3]);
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
                Log.w(TAG, "shouldInterceptRequest failed", error);
                return null;
            }
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (request != null && request.isForMainFrame()) {
                Log.w(TAG, "webview load error: " + (error == null ? "" : error.getDescription()) + " for " + request.getUrl());
            }
        }

        @Override
        public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse response) {
            if (request != null && request.isForMainFrame() && response != null) {
                Log.w(TAG, "webview HTTP " + response.getStatusCode() + " for " + request.getUrl());
            }
        }

        @Override
        public boolean onRenderProcessGone(WebView view, android.webkit.RenderProcessGoneDetail detail) {
            Log.w(TAG, "webview renderer gone (crashed=" + (detail == null ? "?" : detail.didCrash()) + ")");
            destroy(handle);
            return true;
        }
    }

    private final class WebViewOverlay extends FrameLayout {
        private int[] hitRects;
        private int[] hole;

        WebViewOverlay(Context context) {
            super(context);
            setBackgroundColor(Color.TRANSPARENT);
            setClipChildren(true);
            setClipToPadding(true);
        }

        void setHitRects(int[] rects, int[] hole) {
            this.hitRects = rects;
            this.hole = hole;
        }

        void setGeometry(int clipLeft, int clipTop, int clipWidth, int clipHeight, int frameLeft, int frameTop, int frameWidth, int frameHeight) {
            int width = Math.max(1, clipWidth);
            int height = Math.max(1, clipHeight);
            FrameLayout.LayoutParams lp = (FrameLayout.LayoutParams) getLayoutParams();
            if (lp == null) {
                lp = new FrameLayout.LayoutParams(width, height);
            }
            lp.width = width;
            lp.height = height;
            lp.leftMargin = clipLeft;
            lp.topMargin = clipTop;
            lp.gravity = Gravity.TOP | Gravity.START;
            setLayoutParams(lp);
            if (getChildCount() > 0) {
                View child = getChildAt(0);
                FrameLayout.LayoutParams cp = (FrameLayout.LayoutParams) child.getLayoutParams();
                if (cp == null) {
                    cp = new FrameLayout.LayoutParams(Math.max(1, frameWidth), Math.max(1, frameHeight));
                }
                cp.width = Math.max(1, frameWidth);
                cp.height = Math.max(1, frameHeight);
                cp.leftMargin = frameLeft - clipLeft;
                cp.topMargin = frameTop - clipTop;
                cp.gravity = Gravity.TOP | Gravity.START;
                child.setLayoutParams(cp);
            }
        }

        @Override
        public boolean dispatchTouchEvent(MotionEvent event) {
            if (event != null && event.getActionMasked() == MotionEvent.ACTION_DOWN) {
                float x = event.getX();
                float y = event.getY();
                if (!allowedTouch(x, y)) {
                    return false;
                }
            }
            return super.dispatchTouchEvent(event);
        }

        private boolean allowedTouch(float x, float y) {
            if (hole != null && hole.length >= 4 && inside(x, y, hole[0], hole[1], hole[2], hole[3])) {
                return false;
            }
            if (hitRects == null || hitRects.length < 4) {
                return false;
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

    private static native byte[] nativeServe(long handle, String url, String range, String[] result);
    private static native void nativePostMessage(long handle, String message);
    private static native void nativeFocusChanged(long handle, boolean focused);
}

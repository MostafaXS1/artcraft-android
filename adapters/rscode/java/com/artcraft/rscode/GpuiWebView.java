package com.artcraft.rscode;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.util.Base64;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.PopupWindow;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.lang.ref.WeakReference;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;

/**
 * Android WebView host for GPUI webviews, called from Rust through JNI.
 *
 * GPUI owns painting the workbench on its ANativeWindow surface; a WebView
 * cannot be a child of that surface, so each webview lives in a non-exported
 * {@link PopupWindow} floating over the activity's decor view. Rust reports
 * the painted bounds in device pixels (GPUI logical pixels times the window
 * scale factor, CONVERTED ON THE RUST SIDE) and this class syncs the popup
 * to them. Every entry point posts to the UI thread: Rust calls from the
 * GPUI/native thread, and WebView creation, PopupWindow show/update/dismiss
 * and layout must happen on the thread that owns the activity window.
 *
 * The activity is registered explicitly with {@link #attach(Activity)}
 * (called next to {@code GpuiBridge.attach} in {@code GpuiActivity.onCreate},
 * and {@link #detach(Activity)} in {@code onDestroy});
 * see WEBVIEW-ANDROID.md.
 */
public final class GpuiWebView {
    private static final String TAG = "GpuiWebView";
    private static final Handler UI = new Handler(Looper.getMainLooper());
    private static WeakReference<Activity> activityRef = new WeakReference<>(null);

    static {
        System.loadLibrary("rscode_android");
    }

    private GpuiWebView() {}

    // ---- Activity registration (lead wiring; see class javadoc) ----------

    /** Called by GpuiActivity.onCreate alongside GpuiBridge.attach. */
    public static void attach(Activity activity) {
        activityRef = new WeakReference<>(activity);
    }

    /** Called by GpuiActivity.onDestroy alongside GpuiBridge.detach. */
    public static void detach(Activity activity) {
        if (activityRef.get() != activity) return;
        activityRef = new WeakReference<>(null);
        // The popups and WebViews belong to this activity's window: destroy them with it
        // instead of leaking them. Later calls for these ids find no page and do nothing.
        Runnable destroyAll = () -> {
            for (Page page : new ArrayList<>(pages.values())) page.destroy();
            pages.clear();
        };
        if (Looper.myLooper() == Looper.getMainLooper()) destroyAll.run();
        else UI.post(destroyAll);
    }

    private static Activity activity() {
        return activityRef.get();
    }

    // ---- Page -> native ---------------------------------------------------

    /**
     * A message posted by the page through the JavascriptInterface below.
     * Declared here only (no other file in this patch set declares it) until
     * the lead moves it to its final home, {@code GpuiBridge.webviewMessage}:
     * add {@code public static native void webviewMessage(int, String)} to
     * GpuiBridge (or keep this declaration and export the GpuiWebView JNI
     * name instead), implement the Rust JNI export, and the bridge object
     * below already calls with (webview id, JSON text). Signature and the
     * exact Rust export are spelled out in WEBVIEW-ANDROID.md.
     */
    public static native void webviewMessage(int id, String message);

    /**
     * Answers one http/https subresource request from the Rust
     * {@code Resources::serve} (the virtual hosts the host page and extension
     * resources load under), called only from
     * {@code WebViewClient.shouldInterceptRequest}. Returns a JSON envelope
     * {@code {"status":int,"headers":[[name,value],...],"body":"<base64>"}},
     * or {@code null} to let the request go to the network as usual (any
     * other host, an unknown webview id, or a bad URL). The native side
     * blocks (bounded) waiting for the answer, which is safe only because
     * {@code shouldInterceptRequest} runs on a WebView worker thread, never
     * the UI thread; never call this from a UI-thread entry point.
     */
    public static native String serveResource(int id, String url, String method);

    /** The standard reason phrase for a status the native side answers with. */
    private static String reasonPhrase(int status) {
        switch (status) {
            case 200: return "OK";
            case 206: return "Partial Content";
            case 401: return "Unauthorized";
            case 403: return "Forbidden";
            case 404: return "Not Found";
            case 405: return "Method Not Allowed";
            default: return "Unknown";
        }
    }

    /** The object exposed to page JavaScript as {@code vscodeWebviewHost}. */
    private static final class Bridge {
        private final int id;
        private final Page page;

        Bridge(int id, Page page) {
            this.id = id;
            this.page = page;
        }

        @JavascriptInterface
        public void postMessage(String message) {
            // Runs on a JS-bridge thread: only the page's virtual host may talk to the workbench.
            if (!page.messagesAllowed()) return;
            try {
                webviewMessage(id, message == null ? "" : message);
            } catch (UnsatisfiedLinkError e) {
                // The Rust export lands with the lead's integration step;
                // drop the message loudly instead of crashing the renderer.
                Log.w(TAG, "webviewMessage not exported yet; dropping page message", e);
            }
        }
    }

    /**
     * Runs at page start (and is also prepended by the Rust host page loader):
     * maps the Android JavascriptInterface onto the
     * {@code window.webkit.messageHandlers} shape the shared bridge script
     * ({@code BRIDGE_SCRIPT} in webview.rs) already uses on macOS, and defines
     * the {@code __rscodeWebviewPost} hook {@link #postMessage} evaluates.
     */
    private static final String PAGE_SHIM =
            "window.webkit=window.webkit||{messageHandlers:{}};"
            + "if(window.vscodeWebviewHost&&!window.webkit.messageHandlers.vscodeWebviewHost)"
            + "{window.webkit.messageHandlers.vscodeWebviewHost=window.vscodeWebviewHost;}"
            + "if(!window.__rscodeWebviewPost){window.__rscodeWebviewPost=function(data)"
            + "{try{window.dispatchEvent(new MessageEvent('message',{data:data}));}catch(e){}};}";

    // ---- Rust -> Java statics (all coordinates are device pixels) --------

    /** Creates the hidden WebView and popup for {@code id}. Runs on the UI thread. */
    public static void create(int id) {
        UI.post(() -> {
            Activity activity = activity();
            if (activity == null) {
                Log.w(TAG, "create(" + id + "): no activity attached");
                return;
            }
            Page existing = pages.remove(id);
            if (existing != null) existing.destroy();
            pages.put(id, new Page(activity, id));
        });
    }

    /** Loads {@code html} with {@code baseUrl} as the virtual host base URL. */
    public static void loadHtml(int id, String html, String baseUrl) {
        UI.post(() -> {
            Page page = pages.get(id);
            if (page == null || page.destroyed) return;
            // The virtual host the page loads under is the only origin trusted with the bridge
            // and with main-frame navigation.
            page.allowedOrigin = originOf(baseUrl);
            page.currentOrigin = page.allowedOrigin;
            page.web.loadDataWithBaseURL(baseUrl, html == null ? "" : html,
                    "text/html", "UTF-8", null);
        });
    }

    /** Loads {@code url} directly; subresources go through {@link #serveResource}. */
    public static void loadUrl(int id, String url) {
        UI.post(() -> {
            Page page = pages.get(id);
            if (page == null || page.destroyed) return;
            // Only a virtual host page is trusted with the bridge; any other URL is not.
            String origin = originOf(url);
            Uri parsed = url == null ? null : Uri.parse(url);
            String host = parsed == null ? null : parsed.getHost();
            boolean virtualHost = origin != null && host != null
                    && "https".equals(parsed.getScheme())
                    && host.toLowerCase(Locale.ROOT).endsWith(VIRTUAL_HOST_SUFFIX);
            page.allowedOrigin = virtualHost ? origin : null;
            page.currentOrigin = page.allowedOrigin;
            page.web.loadUrl(url == null ? "about:blank" : url);
        });
    }

    /** Host suffix of the virtual webview host pages load under (https only). */
    private static final String VIRTUAL_HOST_SUFFIX = ".vscode-webview.vscode-cdn.net";

    /** {@code scheme://host[:port]} of {@code url} in lower case, or null without a scheme and host. */
    private static String originOf(String url) {
        if (url == null) return null;
        Uri uri = Uri.parse(url);
        String scheme = uri.getScheme();
        String host = uri.getHost();
        if (scheme == null || host == null) return null;
        int port = uri.getPort();
        return scheme.toLowerCase(Locale.ROOT) + "://" + host.toLowerCase(Locale.ROOT)
                + (port >= 0 ? ":" + port : "");
    }

    /** Opens a link the WebView must not navigate to in the user's own app. */
    private static void openExternally(Context context, Uri uri) {
        try {
            Intent intent = new Intent(Intent.ACTION_VIEW, uri);
            intent.addCategory(Intent.CATEGORY_BROWSABLE);
            if (!(context instanceof Activity)) intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            context.startActivity(intent);
        } catch (ActivityNotFoundException | SecurityException e) {
            // No app handles it: the link just does nothing.
        }
    }

    /** Shows the popup at the last bounds set for {@code id}. */
    public static void show(int id) {
        UI.post(() -> {
            Page page = pages.get(id);
            if (page != null && !page.destroyed) page.show();
        });
    }

    /** Hides the popup; the page keeps its content and bounds. */
    public static void hide(int id) {
        UI.post(() -> {
            Page page = pages.get(id);
            if (page != null && !page.destroyed) page.hide();
        });
    }

    /** Destroys the WebView and dismisses the popup for {@code id}. */
    public static void destroy(int id) {
        UI.post(() -> {
            Page page = pages.remove(id);
            if (page != null) page.destroy();
        });
    }

    /**
     * Moves/resizes the popup to GPUI painted bounds ({@code x}, {@code y},
     * {@code width}, {@code height} in device pixels, window coordinates)
     * and shows it there. Bounds under 1 pixel hide the popup.
     */
    public static void setBounds(int id, int x, int y, int width, int height) {
        setBounds(id, x, y, width, height, x, y, width, height);
    }

    /**
     * As {@link #setBounds(int, int, int, int, int)} but the WebView frame may
     * extend past the clip rectangle: the popup window covers only the clip,
     * and the WebView (at frame size, offset by frame-minus-clip) is cropped
     * by the popup root. This is the notebook back-layer / editor-inset
     * shape: GPUI passes the whole view frame plus the visible clip.
     */
    public static void setBounds(int id, int x, int y, int width, int height,
                                 int clipX, int clipY, int clipWidth, int clipHeight) {
        UI.post(() -> {
            Page page = pages.get(id);
            if (page == null || page.destroyed) return;
            page.setBounds(x, y, width, height, clipX, clipY, clipWidth, clipHeight);
        });
    }

    /** Runs {@code script} in the page via {@code evaluateJavascript}. */
    public static void evaluateJavascript(int id, String script) {
        UI.post(() -> {
            Page page = pages.get(id);
            if (page == null || page.destroyed || script == null) return;
            page.web.evaluateJavascript(script, null);
        });
    }

    /**
     * Posts a JSON text message to the page via {@code evaluateJavascript}:
     * calls the {@code __rscodeWebviewPost} hook the page shim defines, which
     * dispatches a {@code MessageEvent} carrying the text. VS Code channel
     * messages go through {@link #evaluateJavascript} instead (the shared
     * host bridge script's {@code __vscodeWebviewHost.post}), driven from
     * {@code Webview::send} in Rust.
     */
    public static void postMessage(int id, String message) {
        UI.post(() -> {
            Page page = pages.get(id);
            if (page == null || page.destroyed) return;
            String script = "globalThis.__rscodeWebviewPost&&globalThis.__rscodeWebviewPost("
                    + JSONObject.quote(message == null ? "" : message) + ")";
            page.web.evaluateJavascript(script, null);
        });
    }

    /** Gives the WebView (or GPUI's window) the keyboard, popup focus included. */
    public static void setFocus(int id, boolean focused) {
        UI.post(() -> {
            Page page = pages.get(id);
            if (page == null || page.destroyed) return;
            page.setFocus(focused);
        });
    }

    // ---- One webview: WebView in a clip root in a PopupWindow ------------

    // Only ever touched on the UI thread: every static above posts there first.
    private static final Map<Integer, Page> pages = new HashMap<>();

    private static final class Page {
        final int id;
        final WebView web;
        final FrameLayout root;
        final PopupWindow popup;
        boolean destroyed;
        /** Origin the page was loaded under (the virtual host); null trusts no page. */
        volatile String allowedOrigin;
        /** Origin of the main frame's current page, kept by the WebViewClient. */
        volatile String currentOrigin;
        boolean paused = true;
        boolean visible;
        int[] frame; // x, y, width, height (device px, window coordinates)
        int[] clip;  // x, y, width, height (device px, window coordinates)

        // Be explicit about the hardening setters even where Android marks
        // them deprecated (their defaults are already the safe values used).
        @SuppressWarnings("deprecation")
        Page(Activity activity, int pageId) {
            this.id = pageId;
            web = new WebView(activity);
            // The host page's body is transparent by design; an opaque WebView would
            // show white where the workbench theme background should be.
            web.setBackgroundColor(Color.TRANSPARENT);
            WebSettings settings = web.getSettings();
            settings.setJavaScriptEnabled(true);
            settings.setDomStorageEnabled(true);
            // Untrusted page content gets no file or content-provider access,
            // and file URLs cannot reach the network or other origins.
            settings.setAllowFileAccess(false);
            settings.setAllowContentAccess(false);
            settings.setAllowFileAccessFromFileURLs(false);
            settings.setAllowUniversalAccessFromFileURLs(false);
            settings.setDatabaseEnabled(false);
            settings.setGeolocationEnabled(false);
            settings.setSaveFormData(false);
            settings.setSupportMultipleWindows(false);
            settings.setJavaScriptCanOpenWindowsAutomatically(false);
            settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
            settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
            // Drop Chromium's built-in bridges; only ours is exposed.
            web.removeJavascriptInterface("searchBoxJavaBridge_");
            web.removeJavascriptInterface("accessibility");
            web.removeJavascriptInterface("accessibilityTraversal");
            android.webkit.CookieManager.getInstance().setAcceptThirdPartyCookies(web, false);
            web.addJavascriptInterface(new Bridge(id, this), "vscodeWebviewHost");
            web.setWebViewClient(new WebViewClient() {
                @Override
                public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                    Uri url = request.getUrl();
                    if (url == null) return true;
                    String scheme = url.getScheme();
                    boolean isWeb = "http".equals(scheme) || "https".equals(scheme);
                    if (!request.isForMainFrame()) {
                        return !(isWeb || "about".equals(scheme) || "data".equals(scheme)
                                || "blob".equals(scheme));
                    }
                    // The main frame stays on the virtual host it was loaded with; every
                    // other link is blocked here and, for a user-initiated http(s)/mailto
                    // one, handed to the system instead.
                    String origin = originOf(url.toString());
                    if (origin != null && origin.equals(allowedOrigin)) {
                        currentOrigin = origin;
                        return false;
                    }
                    if ((isWeb || "mailto".equals(scheme)) && request.hasGesture()) {
                        openExternally(view.getContext(), url);
                    }
                    return true;
                }

                @Override
                public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                    Uri url = request.getUrl();
                    if (url == null) return null;
                    String scheme = url.getScheme();
                    if ("file".equals(scheme) || "content".equals(scheme)) {
                        return new WebResourceResponse("text/plain", "UTF-8", 403, "Blocked",
                                java.util.Collections.emptyMap(),
                                new ByteArrayInputStream(new byte[0]));
                    }
                    if (!"http".equals(scheme) && !"https".equals(scheme)) return null;
                    // Virtual-host serving: this callback runs on a WebView
                    // worker thread (documented Android threading for
                    // shouldInterceptRequest), never the UI thread, so the
                    // blocking bounded JNI call below is acceptable here; it
                    // must never be posted to or called from the UI handler.
                    // A null envelope (other hosts, unknown id, bad URL, or a
                    // native failure) falls through to the network as before.
                    String envelope;
                    try {
                        envelope = serveResource(id, url.toString(), request.getMethod());
                    } catch (UnsatisfiedLinkError | RuntimeException e) {
                        Log.w(TAG, "serveResource failed for " + url + "; going to the network", e);
                        return null;
                    }
                    if (envelope == null) return null;
                    try {
                        JSONObject json = new JSONObject(envelope);
                        int status = json.optInt("status", -1);
                        if (status < 100 || status > 599) {
                            Log.w(TAG, "serveResource envelope for " + url + " has no usable status");
                            return null;
                        }
                        Map<String, String> headers = new HashMap<>();
                        String mime = null;
                        JSONArray headerPairs = json.optJSONArray("headers");
                        if (headerPairs != null) {
                            for (int i = 0; i < headerPairs.length(); i++) {
                                JSONArray pair = headerPairs.optJSONArray(i);
                                if (pair == null || pair.length() < 2) continue;
                                String name = pair.optString(0, "").trim();
                                String value = pair.optString(1, "");
                                if (name.isEmpty()) continue;
                                // Content-Type becomes the response's MIME
                                // type below, not a duplicate header entry.
                                if ("Content-Type".equalsIgnoreCase(name)) mime = value;
                                else headers.put(name, value);
                            }
                        }
                        // MIME from the Content-Type header (before any
                        // parameters), with a non-sniffing safe default.
                        String mimeType = "application/octet-stream";
                        if (mime != null) {
                            int parameter = mime.indexOf(';');
                            String main = (parameter >= 0 ? mime.substring(0, parameter) : mime)
                                    .trim().toLowerCase(Locale.ROOT);
                            if (main.contains("/")) mimeType = main;
                        }
                        byte[] body = Base64.decode(json.optString("body", ""), Base64.DEFAULT);
                        return new WebResourceResponse(mimeType, "UTF-8", status,
                                reasonPhrase(status), headers, new ByteArrayInputStream(body));
                    } catch (Exception e) {
                        Log.w(TAG, "unusable serveResource envelope for " + url + "; going to the network", e);
                        return null;
                    }
                }

                @Override
                public void onPageStarted(WebView view, String url, Bitmap favicon) {
                    // A data:/about: report (no origin) leaves the origin of the load we made.
                    String origin = originOf(url);
                    if (origin != null) currentOrigin = origin;
                    view.evaluateJavascript(PAGE_SHIM, null);
                }

                @Override
                public boolean onRenderProcessGone(WebView view, android.webkit.RenderProcessGoneDetail detail) {
                    Log.w(TAG, "webview " + id + " renderer gone; destroying its page");
                    if (!destroyed) destroy();
                    return true;
                }
            });
            web.setWebChromeClient(new WebChromeClient() {
                @Override
                public void onPermissionRequest(PermissionRequest request) {
                    request.deny();
                }

                @Override
                public void onGeolocationPermissionsShowPrompt(String origin,
                        android.webkit.GeolocationPermissions.Callback callback) {
                    callback.invoke(origin, false, false);
                }
            });
            web.setDownloadListener((url, userAgent, contentDisposition, mimetype, contentLength) -> {});

            root = new FrameLayout(activity);
            root.setBackgroundColor(Color.TRANSPARENT);
            root.setClipChildren(true);
            root.setClipToPadding(true);
            root.addView(web);
            popup = new PopupWindow(root, 1, 1, false);
            popup.setWindowLayoutType(WindowManager.LayoutParams.TYPE_APPLICATION_PANEL);
            popup.setAttachedInDecor(false);
            popup.setClippingEnabled(false);
            popup.setAnimationStyle(0);
            popup.setElevation(0);
            popup.setBackgroundDrawable(null);
            popup.setTouchModal(false);
            popup.setOutsideTouchable(false);
            popup.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_NOTHING);
        }

        /** Whether the main frame is the page's virtual host; callable from any thread. */
        boolean messagesAllowed() {
            String allowed = allowedOrigin;
            return allowed != null && allowed.equals(currentOrigin);
        }

        void setBounds(int x, int y, int width, int height,
                       int clipX, int clipY, int clipWidth, int clipHeight) {
            if (width < 1 || height < 1 || clipWidth < 1 || clipHeight < 1) {
                hide();
                return;
            }
            frame = new int[]{x, y, width, height};
            clip = new int[]{clipX, clipY, clipWidth, clipHeight};
            FrameLayout.LayoutParams layout = new FrameLayout.LayoutParams(width, height);
            layout.leftMargin = x - clipX;
            layout.topMargin = y - clipY;
            web.setLayoutParams(layout);
            visible = true;
            if (paused) {
                web.onResume();
                paused = false;
            }
            if (!popup.isShowing()) {
                popup.setWidth(clipWidth);
                popup.setHeight(clipHeight);
                Context context = web.getContext();
                View anchor = context instanceof Activity
                        ? ((Activity) context).getWindow().getDecorView()
                        : null;
                if (anchor != null) {
                    popup.showAtLocation(anchor, Gravity.TOP | Gravity.LEFT, clipX, clipY);
                }
            } else {
                popup.update(clipX, clipY, clipWidth, clipHeight);
            }
        }

        void show() {
            if (frame == null || clip == null) return;
            setBounds(frame[0], frame[1], frame[2], frame[3], clip[0], clip[1], clip[2], clip[3]);
        }

        void hide() {
            visible = false;
            if (popup.isShowing()) popup.dismiss();
            if (!paused) {
                web.onPause();
                paused = true;
            }
        }

        void setFocus(boolean focused) {
            if (destroyed) return;
            if (focused) {
                if (!popup.isFocusable()) {
                    popup.setFocusable(true);
                    popup.update();
                }
                web.requestFocus();
            } else {
                web.clearFocus();
                if (popup.isFocusable()) {
                    popup.setFocusable(false);
                    popup.update();
                }
            }
        }

        void destroy() {
            if (destroyed) return;
            destroyed = true;
            allowedOrigin = null;
            hide();
            pages.remove(id);
            root.removeView(web);
            web.removeJavascriptInterface("vscodeWebviewHost");
            web.destroy();
        }
    }
}

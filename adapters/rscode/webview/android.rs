//! platform/webview on Android: a WebView in a PopupWindow owned by the Java host
//! (`com.artcraft.rscode.GpuiWebView`), driven through JNI statics from here.
//! GPUI paints the workbench around the webview on its ANativeWindow surface; the popup floats over the
//! painted bounds `place` reports, in device pixels (GPUI logical pixels times the window scale factor).
//! The host page (pre/index.html) loads with its virtual `https://*.vscode-webview.vscode-cdn.net` URL as
//! the base URL, its bridge script prepended right after `<head>` so page messages reach the Java
//! `vscodeWebviewHost` interface object. Page messages come back through the `webviewMessage` JNI export
//! below (Java declares it in `GpuiWebView`), which routes by webview id to `Resources::receive` exactly as
//! the macOS/Linux/Windows message handlers do. Virtual-host resource serving (`shouldInterceptRequest`)
//! runs through the `serveResource` JNI export below: the Java host calls it on its WebView worker thread
//! for every http/https subresource, and it answers from `Resources::serve` (host page files and
//! contained extension resources) or returns null so other hosts go to the network.

use std::cell::Cell;
use std::collections::HashMap;
use std::rc::Rc;
use std::sync::{Mutex, OnceLock, mpsc};
use std::sync::atomic::{AtomicI32, Ordering};
use std::time::Duration;

use anyhow::{Context, Result};
use base64::{Engine as _, engine::general_purpose::STANDARD};
use gpui::{App, Bounds, Pixels, Window, point};
use jni::{
    JNIEnv, JavaVM,
    objects::{JClass, JObject, JString, JValue},
    sys::{jint, jstring},
};

use super::{BRIDGE_SCRIPT, HOST_SITE, RESOURCE_AUTHORITY, Resources, Response, Webview, is_subdomain};

/// `objc2::rc::Retained` on macOS; here an ordinary reference-counted pointer, as the stub had it.
pub type Retained<T> = Rc<T>;

/// The Java webview's handle: the integer id its statics and bridge object carry. The popup and WebView
/// themselves live on the Android UI thread in `GpuiWebView`.
#[derive(Clone, Copy)]
pub struct View {
    id: i32,
}

static NEXT_ID: AtomicI32 = AtomicI32::new(1);
static SUPPORTED: OnceLock<bool> = OnceLock::new();

/// A webview whose native side is one `GpuiWebView` page, created hidden and shown by `place`.
pub(super) struct Native {
    id: i32,
    /// Kept for the native view's lifetime, as on other platforms; the registry below holds its own clone
    /// for the `webviewMessage` JNI export between creation and drop.
    #[allow(dead_code, reason = "the registry clones it in `new`; the field keeps this view's own reference")]
    resources: Rc<Resources>,
    keyboard: Cell<bool>,
}

impl Native {
    pub(super) fn new(_window: &Window, resources: Rc<Resources>, url: String) -> Self {
        let id = NEXT_ID.fetch_add(1, Ordering::Relaxed);
        let html = host_html(&resources, &url);
        let _ = java_create(id);
        let _ = java_load_html(id, &html, &url);
        register_resources(id, &resources);
        Native { id, resources, keyboard: Cell::new(false) }
    }

    pub(super) fn view(&self) -> View {
        View { id: self.id }
    }

    pub(super) fn hide(&self) {
        self.keyboard.set(false);
        let _ = java_hide(self.id);
    }

    /// The WebView's own editing commands, run as `document.execCommand`, as WebView2's Chromium runs them
    /// (webview.rs only routes other platforms here; undo/redo go through the same deprecated API Chromium
    /// still answers).
    pub(super) fn edit_command(&self, command: &str) {
        if !matches!(command, "cut" | "copy" | "paste" | "selectAll" | "undo" | "redo") {
            return;
        }
        let script = format!("document.execCommand({})", serde_json::to_string(command).expect("a string serializes"));
        self.evaluate(&script);
    }

    /// Gives the popup the keyboard: Java makes it focusable and focuses the WebView (which owns the IME
    /// connection while focused). `has_keyboard` reports this flag, not Android's focus state (unverified).
    pub(super) fn take_keyboard(&self) {
        self.keyboard.set(true);
        let _ = java_set_focus(self.id, true);
    }

    pub(super) fn release_keyboard(&self) {
        self.keyboard.set(false);
        let _ = java_set_focus(self.id, false);
    }

    pub(super) fn has_keyboard(&self) -> bool {
        self.keyboard.get()
    }

    /// Android has no public API to open a WebView inspector from the app; `chrome://inspect` over USB
    /// (`WebView.setWebContentsDebuggingEnabled`) is the remaining step, so this stays a no-op.
    pub(super) fn open_inspector(&self) {}

    pub(super) fn evaluate(&self, script: &str) {
        let _ = java_evaluate(self.id, script);
    }
}

impl Drop for Native {
    fn drop(&mut self) {
        unregister_resources(self.id);
        let _ = java_destroy(self.id);
    }
}

/// Webviews are supported exactly when the Java host class loads through the app class loader: an APK
/// built without `GpuiWebView`, or a process with no Android runtime (unit tests), reports false and the
/// workbench keeps its ordinary editors, as the stub did.
pub fn supported() -> bool {
    *SUPPORTED.get_or_init(|| with_jni(|_, _| Ok(())).is_ok())
}

/// Shows `view` over `bounds`, in GPUI window coordinates converted to device pixels for the popup.
pub fn place(view: &View, window: &Window, bounds: Bounds<Pixels>, _cx: &mut App) {
    let scale = window.scale_factor();
    let (x, y) = (device(bounds.origin.x, scale), device(bounds.origin.y, scale));
    let (width, height) = (device(bounds.size.width, scale), device(bounds.size.height, scale));
    let _ = java_set_bounds(view.id, x, y, width, height, x, y, width, height);
}

/// The notebook's back layer webview lies behind the cells upstream; GPUI cannot clip a PopupWindow the way
/// macOS clips a subview, so this shows the webview's frame cropped to the clip bounds (the Java popup covers
/// only the clip, the WebView keeps the frame's size offset inside it). Hit rects and the hole are not honored
/// yet: presses over GPUI-only parts of the clip still reach the page (see WEBVIEW-ANDROID.md).
pub struct ClipView {
    view: View,
}

impl ClipView {
    pub fn new(_window: &Window, webview: &Webview) -> Retained<Self> {
        Rc::new(ClipView { view: webview.view() })
    }

    pub fn hide(&self) {
        let _ = java_hide(self.view.id);
    }

    /// There is no clip parent to detach from on Android: hiding is the detach, and the page is destroyed
    /// when its `Webview` (and this clip) drop.
    pub fn remove(&self) {
        let _ = java_hide(self.view.id);
    }

    /// Shows the webview at `webview_frame` (relative to the clip's origin, as hit rects are) cropped to
    /// `bounds`, all in GPUI window coordinates.
    pub fn place(
        &self,
        view: &View,
        window: &Window,
        bounds: Bounds<Pixels>,
        webview_frame: Bounds<Pixels>,
        _hit_rects: Vec<Bounds<Pixels>>,
        _hole: Option<Bounds<Pixels>>,
        _cx: &mut App,
    ) {
        let absolute = Bounds::new(point(bounds.origin.x + webview_frame.origin.x, bounds.origin.y + webview_frame.origin.y), webview_frame.size);
        let clip = bounds.intersect(&absolute);
        if clip.is_empty() {
            let _ = java_hide(view.id);
            return;
        }
        let scale = window.scale_factor();
        let _ = java_set_bounds(
            view.id,
            device(absolute.origin.x, scale),
            device(absolute.origin.y, scale),
            device(absolute.size.width, scale),
            device(absolute.size.height, scale),
            device(clip.origin.x, scale),
            device(clip.origin.y, scale),
            device(clip.size.width, scale),
            device(clip.size.height, scale),
        );
    }
}

/// The host page HTML with the WebKit-compat shim and the shared bridge script (`BRIDGE_SCRIPT`, which
/// captures `window.postMessage` for the MessagePort and defines `__vscodeWebviewHost.post`) inserted right
/// after `<head>`: before the page's own scripts, without putting a script before the doctype. The shim
/// maps `window.vscodeWebviewHost` (the Java interface) onto the `window.webkit.messageHandlers` shape
/// `BRIDGE_SCRIPT` uses on macOS. When the pre folder has no index.html (a tree staged without the webview
/// host files), a plain page saying so loads instead of a blank failed navigation to the virtual host.
fn host_html(resources: &Resources, _url: &str) -> String {
    let inject = format!("<script>window.webkit=window.webkit||{{messageHandlers:{{}}}};window.webkit.messageHandlers.vscodeWebviewHost=window.vscodeWebviewHost;{BRIDGE_SCRIPT}</script>");
    match std::fs::read_to_string(resources.pre_dir.join("index.html")) {
        Ok(index) => match index.to_ascii_lowercase().find("<head") {
            Some(head) => match index[head..].find('>') {
                Some(close) => {
                    let at = head + close + 1;
                    format!("{}{inject}{}", &index[..at], &index[at..])
                }
                None => format!("{inject}{index}"),
            },
            None => format!("{inject}{index}"),
        },
        Err(_) => format!("<!doctype html><html><head>{inject}</head><body><p>The VS Code webview host page was not found beside this build.</p></body></html>"),
    }
}

/// GPUI logical pixels to device pixels at the window's scale factor, as the other backends place native
/// views (windows.rs `physical`).
fn device(pixels: Pixels, scale: f32) -> i32 {
    (f32::from(pixels) * scale).round() as i32
}

// ---- Page <-> native: the `webviewMessage`/`serveResource` JNI exports and their registry --------------

/// Webview id -> the `Resources` its page messages go to, registered in `Native::new` and removed in its
/// `Drop`. The map is only ever accessed under its mutex.
struct ResourcesRegistry(Mutex<HashMap<i32, Rc<Resources>>>);

// SAFETY: the values are only cloned out while the mutex is held, so `receive_message` and
// `serve_resource` run on a live `Resources` (kept alive by its own clone) even if the owning `Native`
// drops concurrently; dropping waits for registration removal under the same mutex.
// `Resources::receive` only reads the immutable `id` and sends on the futures unbounded sender
// (internally synchronized), never touching the `roots` RefCell. `Resources::serve` reads the
// immutable `pre_dir`, briefly borrows `roots` for resource hosts, and hands `respond` (an `mpsc`
// sender) to the workbench through its event channel; the only concurrent `roots` writer is the brief
// `set_local_resource_roots` on the GPUI thread, and a conflicting borrow panics into the
// `catch_unwind` at the JNI boundary below rather than unwinding across it. Events built by
// `host_message` carry `read: None`; a `load-resource` event's `respond` is the `mpsc` closure under
// `serve_resource`, whose `Response` payload is `Send`.
unsafe impl Send for ResourcesRegistry {}
unsafe impl Sync for ResourcesRegistry {}

static RESOURCES: OnceLock<ResourcesRegistry> = OnceLock::new();

fn registry() -> &'static ResourcesRegistry {
    RESOURCES.get_or_init(|| ResourcesRegistry(Mutex::new(HashMap::new())))
}

fn register_resources(id: i32, resources: &Rc<Resources>) {
    let mut map = registry().0.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    map.insert(id, resources.clone());
}

fn unregister_resources(id: i32) {
    let mut map = registry().0.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    map.remove(&id);
}

/// Clones webview `id`'s `Resources` out of the registry, recovering a poisoned lock; `None` for an
/// unknown or already-destroyed id.
fn resources_for(id: i32) -> Option<Rc<Resources>> {
    let map = registry().0.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    map.get(&id).cloned()
}

/// Routes one page message to its webview's `Resources::receive`; an unknown or already-destroyed id drops
/// it. A poisoned registry (a panicked registrar) is recovered rather than propagated across JNI.
fn receive_message(id: i32, text: &str) {
    if let Some(resources) = resources_for(id) {
        resources.receive(text);
    }
}

/// `GpuiWebView.webviewMessage(int, String)`: a `{channel, data}` JSON text the page posted through the
/// `vscodeWebviewHost` JavascriptInterface. Runs on the WebView's JS-bridge thread, so it only parses and
/// enqueues (via `receive`); it never touches GPUI. Best-effort like every call here: a null or unreadable
/// string, an unknown id, and even a panic in routing drop the message instead of aborting the process
/// across the JNI boundary.
#[unsafe(no_mangle)]
pub extern "system" fn Java_com_artcraft_rscode_GpuiWebView_webviewMessage(mut env: JNIEnv<'_>, _class: JClass<'_>, id: jint, message: JString<'_>) {
    let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        if message.is_null() {
            return;
        }
        let Ok(message) = env.get_string(&message) else { return };
        let message: String = message.into();
        receive_message(id, &message);
    }));
}

/// How long `serveResource` waits for the workbench to answer a non-`file` resource read before
/// answering 404 itself: the caller is a WebView worker thread, so a few seconds is safe, and an
/// unbounded wait would stall that webview's loading forever if the read is dropped unanswered.
const SERVE_TIMEOUT: Duration = Duration::from_secs(5);

/// The lowercase host and the percent-decoded path and query of an `https` URL, parsed by hand as
/// `https_url_parts` does on Windows (it is `cfg(any(windows, test))` there, so Android cannot call
/// it); the scheme match is case-insensitive and anything else is not an `https` URL.
fn https_parts(url: &str) -> Option<(String, String, String)> {
    let scheme_end = url.find("://")?;
    if !url[..scheme_end].eq_ignore_ascii_case("https") {
        return None;
    }
    let rest = &url[scheme_end + 3..];
    let rest = rest.split_once('#').map_or(rest, |(rest, _)| rest);
    let (host, target) = rest.find(['/', '?']).map_or((rest, ""), |index| rest.split_at(index));
    if host.is_empty() {
        return None;
    }
    let (path, query) = target.split_once('?').unwrap_or((target, ""));
    let path = if path.is_empty() { "/" } else { path };
    Some((host.to_ascii_lowercase(), crate::uri::percent_decode(path), crate::uri::percent_decode(query)))
}

/// The JSON envelope `serveResource` returns: status, `[name, value]` header pairs, and the body as
/// base64 (`base64` is already an unconditional `app` dependency), so binary bodies cross JNI intact.
fn envelope(status: u16, headers: &[(&'static str, String)], body: &[u8]) -> String {
    serde_json::json!({
        "status": status,
        "headers": headers.iter().map(|(name, value)| serde_json::json!([name, value])).collect::<Vec<_>>(),
        "body": STANDARD.encode(body),
    })
    .to_string()
}

/// Answers one request to a virtual host through `Resources::serve`, or `None` to pass it to the
/// network (another host, an unknown id, or a bad URL). Runs on the caller's WebView worker thread:
/// `file` and host-page answers are synchronous, other schemes go out as a `load-resource` event
/// whose responder sends here over `mpsc`, waited on for at most `SERVE_TIMEOUT`; a dropped or
/// timed-out read answers 404 (empty), as the Linux proxy answers a dropped read. The Java
/// signature carries no `Range` header, so `serve` sees `None` and answers the full body (200);
/// only `GET`/`HEAD` are served, other methods on a virtual host answer 405.
fn serve_resource(id: i32, url: &str, method: &str) -> Option<String> {
    let (host, path, query) = https_parts(url)?;
    let resources = resources_for(id)?;
    let method = method.trim().to_ascii_uppercase();
    let virtual_host = is_subdomain(&host, HOST_SITE) || is_subdomain(&host, RESOURCE_AUTHORITY);
    if !method.is_empty() && method != "GET" && method != "HEAD" {
        return virtual_host.then(|| envelope(405, &[], &[]));
    }
    let (sender, receiver) = mpsc::channel::<Response>();
    let served = resources.serve(&host, &path, &query, None, move |response| {
        let _ = sender.send(response);
    });
    if !served {
        return None;
    }
    let (status, headers, body) = match receiver.recv_timeout(SERVE_TIMEOUT) {
        Ok(response) => response,
        Err(_) => return Some(envelope(404, &[], &[])),
    };
    let body: &[u8] = if method == "HEAD" { &[] } else { &body };
    Some(envelope(status, &headers, body))
}

/// `GpuiWebView.serveResource(int, String, String)`: the JSON envelope for one http/https
/// subresource the Java host intercepted, or null to pass it to the network. Runs on the WebView's
/// worker thread (`shouldInterceptRequest`), never the UI thread, so the bounded wait in
/// `serve_resource` is safe there and must stay off the UI/GPUI threads. Best-effort like every
/// call here: a null or unreadable URL, an unknown id, a bad URL, and even a panic in serving
/// return null instead of aborting the process across the JNI boundary.
#[unsafe(no_mangle)]
pub extern "system" fn Java_com_artcraft_rscode_GpuiWebView_serveResource(mut env: JNIEnv<'_>, _class: JClass<'_>, id: jint, url: JString<'_>, method: JString<'_>) -> jstring {
    let null = std::ptr::null_mut();
    let envelope = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| -> Option<String> {
        if url.is_null() {
            return None;
        }
        let url: String = env.get_string(&url).ok()?.into();
        if method.is_null() {
            return serve_resource(id, &url, "");
        }
        let method: String = env.get_string(&method).ok()?.into();
        serve_resource(id, &url, &method)
    }));
    let Ok(Some(envelope)) = envelope else { return null };
    match env.new_string(envelope) {
        Ok(envelope) => envelope.into_raw(),
        Err(_) => {
            clear_exception(&mut env);
            null
        }
    }
}

// ---- JNI to com.artcraft.rscode.GpuiWebView -----------------------------------------------------------
// As patch 0012's exthost HTTP bridge: the VM and activity come from the android-activity runtime's global
// `ndk_context`, app classes load through its class loader, and every call clears its Java exception.
// Failures are swallowed (Java logs the cause): a missing host must never take the workbench down with it.

fn java_create(id: i32) -> Result<()> {
    with_jni(|env, class| {
        env.call_static_method(class, "create", "(I)V", &[JValue::Int(id)])?;
        Ok(())
    })
}

fn java_load_html(id: i32, html: &str, base_url: &str) -> Result<()> {
    with_jni(|env, class| {
        let html = env.new_string(html)?;
        let base_url = env.new_string(base_url)?;
        env.call_static_method(class, "loadHtml", "(ILjava/lang/String;Ljava/lang/String;)V", &[JValue::Int(id), (&html).into(), (&base_url).into()])?;
        Ok(())
    })
}

fn java_hide(id: i32) -> Result<()> {
    with_jni(|env, class| {
        env.call_static_method(class, "hide", "(I)V", &[JValue::Int(id)])?;
        Ok(())
    })
}

fn java_destroy(id: i32) -> Result<()> {
    with_jni(|env, class| {
        env.call_static_method(class, "destroy", "(I)V", &[JValue::Int(id)])?;
        Ok(())
    })
}

/// Frame and clip in device pixels: the Java popup covers the clip, the WebView keeps the frame's size.
fn java_set_bounds(id: i32, x: i32, y: i32, width: i32, height: i32, clip_x: i32, clip_y: i32, clip_width: i32, clip_height: i32) -> Result<()> {
    with_jni(|env, class| {
        env.call_static_method(
            class,
            "setBounds",
            "(IIIIIIIII)V",
            &[
                JValue::Int(id),
                JValue::Int(x),
                JValue::Int(y),
                JValue::Int(width),
                JValue::Int(height),
                JValue::Int(clip_x),
                JValue::Int(clip_y),
                JValue::Int(clip_width),
                JValue::Int(clip_height),
            ],
        )?;
        Ok(())
    })
}

fn java_evaluate(id: i32, script: &str) -> Result<()> {
    with_jni(|env, class| {
        let script = env.new_string(script)?;
        env.call_static_method(class, "evaluateJavascript", "(ILjava/lang/String;)V", &[JValue::Int(id), (&script).into()])?;
        Ok(())
    })
}

fn java_set_focus(id: i32, focused: bool) -> Result<()> {
    with_jni(|env, class| {
        env.call_static_method(class, "setFocus", "(IZ)V", &[JValue::Int(id), JValue::Bool(focused as u8)])?;
        Ok(())
    })
}

/// Runs `call` with a `GpuiWebView` class reference on the calling thread, clearing any Java exception it
/// raised, as in patch 0012's `java_fetch`.
fn with_jni<R>(call: impl FnOnce(&mut JNIEnv<'_>, &JClass<'_>) -> Result<R>) -> Result<R> {
    let vm = android_vm().context("cannot reach the JVM")?;
    let mut guard = vm.attach_current_thread().context("cannot attach the calling thread to the JVM")?;
    let env = &mut *guard;
    let result = (|| {
        let context = context_object()?;
        let class = webview_class(env, &context)?;
        call(env, &class)
    })();
    clear_exception(env);
    result
}

/// The android-activity runtime's global context, or an error outside the app process (host unit tests)
/// where `ndk_context` was never initialized.
fn android_context() -> Result<ndk_context::AndroidContext> {
    // `ndk_context::android_context` panics when uninitialized; report that as an error instead of unwinding.
    std::panic::catch_unwind(std::panic::AssertUnwindSafe(ndk_context::android_context))
        .map_err(|_| anyhow::anyhow!("no Android runtime context: ndk_context is not initialized"))
}

/// The JVM of the app process, from the android-activity runtime's global context.
fn android_vm() -> Result<JavaVM> {
    let context = android_context()?;
    // SAFETY: the pointer comes from android-activity's init and stays valid for the process lifetime, the same
    // guarantee gpui_android's JniBridge relies on for its own `from_raw`.
    Ok(unsafe { JavaVM::from_raw(context.vm().cast()) }?)
}

/// The `ndk_context` application object (the activity) as a JNI reference, for reaching the app class loader.
fn context_object() -> Result<JObject<'static>> {
    let context = android_context()?;
    // SAFETY: a global reference owned by android-activity, valid for the process lifetime; wrapping it as a
    // local never frees it, as in gpui_android's `JniBridge::activity`.
    Ok(unsafe { JObject::from_raw(context.context() as jni::sys::jobject) })
}

/// `com.artcraft.rscode.GpuiWebView` through the app class loader. `find_class` from an attached native thread
/// uses the bootstrap loader, which cannot see app classes.
fn webview_class<'local>(env: &mut JNIEnv<'local>, context: &JObject<'_>) -> Result<JClass<'local>> {
    let loader = env.call_method(context, "getClassLoader", "()Ljava/lang/ClassLoader;", &[])?.l()?;
    let name = env.new_string("com.artcraft.rscode.GpuiWebView")?;
    let loaded = env.call_method(&loader, "loadClass", "(Ljava/lang/String;)Ljava/lang/Class;", &[(&name).into()])?.l()?;
    Ok(JClass::from(loaded))
}

/// Clears a pending Java exception after logging it, so later JNI calls do not trip on it; as in gpui_android.
fn clear_exception(env: &mut JNIEnv<'_>) {
    if env.exception_check().unwrap_or(false) {
        let _ = env.exception_describe();
        let _ = env.exception_clear();
    }
}

#[cfg(test)]
mod tests {
    use futures::StreamExt as _;

    use super::{device, host_html, https_parts, receive_message, register_resources, serve_resource, unregister_resources};
    use gpui::px;
    use std::cell::RefCell;
    use std::rc::Rc;

    use super::super::Resources;

    #[test]
    fn device_pixels_round_at_the_scale_factor() {
        assert_eq!(device(px(10.4), 2.0), 21);
        assert_eq!(device(px(10.4), 1.0), 10);
        assert_eq!(device(px(-1.6), 2.0), -3);
    }

    #[test]
    fn the_host_page_gets_the_bridge_after_head() {
        let dir = std::env::temp_dir().join(format!("rscode-webview-android-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("index.html"), "<!doctype html><html><head data-x=\"1\"><title>t</title></head><body>page</body></html>").unwrap();
        let (events, _receiver) = futures::channel::mpsc::unbounded();
        let resources = Rc::new(Resources { id: "1".into(), pre_dir: dir.clone(), roots: RefCell::new(Vec::new()), events });
        let html = host_html(&resources, "https://x.vscode-webview.vscode-cdn.net/index.html");
        let head_end = html.find("<head data-x=\"1\">").unwrap() + "<head data-x=\"1\">".len();
        assert!(html[head_end..].starts_with("<script>window.webkit="), "{html}");
        assert!(html.contains("__vscodeWebviewHost"), "{html}");
        assert!(html.ends_with("</body></html>"), "{html}");
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn page_messages_reach_their_resources_by_id() {
        let (events, mut receiver) = futures::channel::mpsc::unbounded();
        let resources = Rc::new(Resources { id: "42".into(), pre_dir: std::path::PathBuf::new(), roots: RefCell::new(Vec::new()), events });
        register_resources(7, &resources);
        receive_message(7, r#"{"channel":"onmessage","data":{"x":1}}"#);
        // Not JSON, and not a registered id: both drop silently, neither panics.
        receive_message(7, "not json");
        receive_message(999, r#"{"channel":"onmessage","data":null}"#);
        let event = futures::executor::block_on(receiver.next()).expect("the routed event");
        assert_eq!(event.id, "42");
        assert_eq!(event.channel, "onmessage");
        assert_eq!(event.data["x"], 1);
        unregister_resources(7);
        // After removal the id drops its messages again instead of panicking.
        receive_message(7, r#"{"channel":"onmessage","data":{"x":2}}"#);
    }

    #[test]
    fn https_urls_split_like_https_url_parts() {
        let parts = |url: &str| https_parts(url).map(|(host, path, query)| [host, path, query]);
        assert_eq!(parts("https://File+.VSCODE-resource.vscode-cdn.net/c%3A/a%20b.png?v=%31#top"), Some(["file+.vscode-resource.vscode-cdn.net".into(), "/c:/a b.png".into(), "v=1".into()]));
        assert_eq!(parts("https://x.vscode-webview.vscode-cdn.net?id=1"), Some(["x.vscode-webview.vscode-cdn.net".into(), "/".into(), "id=1".into()]));
        assert_eq!(parts("http://x.vscode-webview.vscode-cdn.net/"), None);
        assert_eq!(parts("https:///no-host"), None);
        assert_eq!(parts("not a url"), None);
    }

    #[test]
    fn virtual_hosts_are_served_through_the_envelope() {
        use base64::Engine as _;

        let dir = std::env::temp_dir().join(format!("rscode-webview-serve-android-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("index.html"), "host page").unwrap();
        let (events, _receiver) = futures::channel::mpsc::unbounded();
        let resources = Rc::new(Resources { id: "9".into(), pre_dir: dir.clone(), roots: RefCell::new(Vec::new()), events });
        register_resources(11, &resources);
        let host_url = "https://abc.vscode-webview.vscode-cdn.net/index.html";
        let envelope: serde_json::Value = serde_json::from_str(&serve_resource(11, host_url, "GET").expect("the host page is served")).unwrap();
        assert_eq!(envelope["status"], 200);
        assert_eq!(envelope["headers"][0], serde_json::json!(["Content-Type", "text/html"]));
        assert_eq!(base64::engine::general_purpose::STANDARD.decode(envelope["body"].as_str().unwrap()).unwrap(), b"host page");
        // HEAD answers keep the status and headers but no body.
        let head: serde_json::Value = serde_json::from_str(&serve_resource(11, host_url, "HEAD").expect("HEAD is served")).unwrap();
        assert_eq!(head["status"], 200);
        assert_eq!(head["body"], "");
        // A missing host-page file is a served 404, not a pass-through.
        let missing: serde_json::Value = serde_json::from_str(&serve_resource(11, "https://abc.vscode-webview.vscode-cdn.net/nope.js", "GET").expect("a served 404")).unwrap();
        assert_eq!(missing["status"], 404);
        // Other methods on a virtual host answer 405; other hosts and unknown ids pass through.
        let post: serde_json::Value = serde_json::from_str(&serve_resource(11, host_url, "POST").expect("a served 405")).unwrap();
        assert_eq!(post["status"], 405);
        assert_eq!(serve_resource(11, "https://example.com/index.html", "GET"), None);
        assert_eq!(serve_resource(999, host_url, "GET"), None);
        assert_eq!(serve_resource(11, "http://abc.vscode-webview.vscode-cdn.net/index.html", "GET"), None);
        unregister_resources(11);
        std::fs::remove_dir_all(&dir).unwrap();
    }
}

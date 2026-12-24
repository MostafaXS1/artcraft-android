//! platform/webview on Android: an Android WebView over GPUI's surface, loading upstream's host page
//! (src/vs/workbench/contrib/webview/browser/pre/index.html) as macos.rs, linux.rs and windows.rs do.
//! The Java host (`RSCodeWebView.java`) creates/places/focuses the view and calls `nativeServe` for
//! requests for the host page and `vscode-resource` URLs; this module answers them through the shared
//! `Resources::serve` on GPUI's main thread (cross-thread requests are queued and wake the main loop).
//! The bridge script is injected at the head of the host page, with a shim routing the
//! `window.webkit.messageHandlers.vscodeWebviewHost` calls to the Android JavaScript interface.

use std::cell::{Cell, RefCell};
use std::collections::{HashMap, VecDeque};
use std::rc::Rc;
use std::sync::atomic::{AtomicI64, Ordering};
use std::sync::{Arc, Condvar, LazyLock, Mutex, OnceLock};
use std::time::{Duration, Instant};

use gpui::{App, Bounds, Pixels, Window, point, px};
use jni::JNIEnv;
use jni::objects::{JByteArray, JClass, JObjectArray, JString};

use super::{BRIDGE_SCRIPT, Resources, Webview};

pub type View = Rc<Host>;
pub type Retained<T> = Rc<T>;

pub fn supported() -> bool {
    true
}

type ResponseSlot = (Mutex<Option<ServeOutcome>>, Condvar);

enum ServeOutcome {
    Skip,
    Response { status: u16, reason: String, mime: String, headers: Vec<(String, String)>, body: Vec<u8> },
    Error(String),
}

enum MainTask {
    Message { handle: i64, text: String },
    Serve { handle: i64, url: String, range: Option<String>, response: Arc<ResponseSlot> },
    FocusChanged { handle: i64, focused: bool },
}

#[derive(Clone, Copy, Default)]
struct FocusState {
    focused: bool,
    touch_grace_until: Option<Instant>,
}

static NEXT_HANDLE: AtomicI64 = AtomicI64::new(1);
static TASKS: LazyLock<Mutex<VecDeque<MainTask>>> = LazyLock::new(|| Mutex::new(VecDeque::new()));
static FOCUS: LazyLock<Mutex<HashMap<i64, FocusState>>> = LazyLock::new(|| Mutex::new(HashMap::new()));

thread_local! {
    static MAIN_WEBVIEWS: RefCell<HashMap<i64, Rc<Resources>>> = RefCell::new(HashMap::new());
    static TICK_INSTALLED: Cell<bool> = const { Cell::new(false) };
}

fn schedule(task: MainTask) {
    {
        let mut tasks = TASKS.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        tasks.push_back(task);
    }
    gpui_platform::wake_main_loop();
}

fn ensure_tick() {
    TICK_INSTALLED.with(|installed| {
        if installed.replace(true) {
            return;
        }
        gpui_platform::set_main_loop_tick(Box::new(drain_tasks));
    });
}

fn drain_tasks() {
    loop {
        let task = {
            let mut tasks = TASKS.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
            tasks.pop_front()
        };
        let Some(task) = task else { break };
        match task {
            MainTask::Message { handle, text } => {
                let resources = MAIN_WEBVIEWS.with(|webviews| webviews.borrow().get(&handle).cloned());
                if let Some(resources) = resources {
                    resources.receive(&text);
                }
            }
            MainTask::Serve { handle, url, range, response } => serve_request(handle, &url, range, &response),
            MainTask::FocusChanged { handle, focused } => {
                if focused && focus_of(handle) {
                    let resources = MAIN_WEBVIEWS.with(|webviews| webviews.borrow().get(&handle).cloned());
                    if let Some(resources) = resources {
                        resources.receive(r#"{"channel":"did-focus","data":null}"#);
                    }
                }
            }
        }
    }
}

/// Upstream loads the host page from `vscode-webview://<hash>/index.html`. Android WebView
/// cannot navigate to a custom scheme, so RSCodeWebView maps it to
/// `https://<hash>.vscode-webview.vscode-cdn.net/index.html`; map that host family back to
/// the upstream `vscode-webview` scheme before asking `Resources::serve` (which also serves
/// `https` `vscode-resource.vscode-cdn.net` URIs unchanged).
const ANDROID_WEBVIEW_HOST_SUFFIX: &str = ".vscode-webview.vscode-cdn.net";

fn webview_request_parts(url: &str) -> Option<(&'static str, String, String, String)> {
    let (scheme, host, path, query) = super::webview_url_parts(url)?;
    if scheme == "https" && host.ends_with(ANDROID_WEBVIEW_HOST_SUFFIX) {
        let hash = &host[..host.len() - ANDROID_WEBVIEW_HOST_SUFFIX.len()];
        return Some((super::HOST_SCHEME, hash.to_owned(), path, query));
    }
    Some((scheme, host, path, query))
}

fn serve_request(handle: i64, url: &str, range: Option<String>, response: &Arc<ResponseSlot>) {
    let resources = MAIN_WEBVIEWS.with(|webviews| webviews.borrow().get(&handle).cloned());
    let Some(resources) = resources else {
        set_outcome(response, ServeOutcome::Error("webview closed".into()));
        return;
    };
    let Some((scheme, host, path, query)) = webview_request_parts(url) else {
        set_outcome(response, ServeOutcome::Skip);
        return;
    };
    let inject = scheme == super::HOST_SCHEME && path == "/index.html";
    let range = range.filter(|range| !range.is_empty());
    let slot = Arc::clone(response);
    let served = resources.serve(scheme, &host, &path, &query, range, move |answer| {
        set_outcome(&slot, response_outcome(answer, inject));
    });
    if !served {
        set_outcome(response, ServeOutcome::Skip);
    }
}

fn response_outcome((status, headers, mut body): super::Response, inject: bool) -> ServeOutcome {
    if inject && status == 200 {
        body = inject_bridge(&body, injection_script());
    }
    let mime = headers
        .iter()
        .find(|(name, _)| name.eq_ignore_ascii_case("Content-Type"))
        .map(|(_, value)| value.clone())
        .unwrap_or_else(|| "application/octet-stream".to_owned());
    let headers = headers.into_iter().map(|(name, value)| (name.to_string(), value)).collect();
    ServeOutcome::Response { status, reason: super::reason(status).to_string(), mime, headers, body }
}

fn set_outcome(slot: &Arc<ResponseSlot>, outcome: ServeOutcome) {
    let (lock, cvar) = &**slot;
    let mut guard = lock.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    *guard = Some(outcome);
    cvar.notify_all();
}

fn injection_script() -> &'static str {
    static SCRIPT: OnceLock<String> = OnceLock::new();
    SCRIPT.get_or_init(|| {
        let mut script = String::new();
        script.push_str(
            "(() => { const native = window.RSCodeWebViewHost; if (!native) { return; } const handler = { postMessage: (message) => native.postMessage(String(message)) }; window.webkit = window.webkit || {}; window.webkit.messageHandlers = window.webkit.messageHandlers || {}; window.webkit.messageHandlers.vscodeWebviewHost = handler; })();\n",
        );
        script.push_str(BRIDGE_SCRIPT);
        script
    })
}

fn inject_bridge(html: &[u8], script: &str) -> Vec<u8> {
    let escaped = script.replace("</script", "<\\/script");
    let tag = format!("<script>{escaped}</script>");
    let lower = String::from_utf8_lossy(html).to_ascii_lowercase();
    if let Some(index) = lower.find("<head>") {
        let end = index + "<head>".len();
        let mut out = Vec::with_capacity(html.len() + tag.len());
        out.extend_from_slice(&html[..end]);
        out.extend_from_slice(tag.as_bytes());
        out.extend_from_slice(&html[end..]);
        return out;
    }
    let mut out = tag.into_bytes();
    out.extend_from_slice(html);
    out
}

fn set_focus(handle: i64, focused: bool) {
    let mut focus = FOCUS.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    let slot = focus.entry(handle).or_default();
    slot.focused = focused;
    slot.touch_grace_until = focused.then(|| Instant::now() + Duration::from_millis(450));
}

fn focus_of(handle: i64) -> bool {
    FOCUS
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
        .get(&handle)
        .is_some_and(|state| state.focused)
}

fn clear_focus_grace(handle: i64) {
    if let Some(slot) = FOCUS.lock().unwrap_or_else(|poisoned| poisoned.into_inner()).get_mut(&handle) {
        slot.touch_grace_until = None;
    }
}

fn should_release_focus(handle: i64) -> bool {
    FOCUS
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
        .get(&handle)
        .is_some_and(|state| {
            state.focused && state.touch_grace_until.is_none_or(|until| Instant::now() >= until)
        })
}

#[derive(Clone, PartialEq)]
struct HostState {
    clip: (i32, i32, i32, i32),
    frame: (i32, i32, i32, i32),
    hit_rects: Vec<(i32, i32, i32, i32)>,
    hole: Option<(i32, i32, i32, i32)>,
}

pub(crate) struct Host {
    handle: i64,
    state: RefCell<Option<HostState>>,
    last_scale: Cell<f32>,
}

fn physical_rect(bounds: Bounds<Pixels>, scale: f32, safe_top: i32) -> (i32, i32, i32, i32) {
    let left = (f32::from(bounds.origin.x) * scale).round() as i32;
    let top = (f32::from(bounds.origin.y) * scale).round() as i32 + safe_top;
    let width = ((f32::from(bounds.size.width) * scale).round() as i32).max(1);
    let height = ((f32::from(bounds.size.height) * scale).round() as i32).max(1);
    (left, top, width, height)
}

fn relative_physical_rect(rect: Bounds<Pixels>, scale: f32) -> (i32, i32, i32, i32) {
    let left = (f32::from(rect.origin.x) * scale).round() as i32;
    let top = (f32::from(rect.origin.y) * scale).round() as i32;
    let width = ((f32::from(rect.size.width) * scale).round() as i32).max(0);
    let height = ((f32::from(rect.size.height) * scale).round() as i32).max(0);
    (left, top, width, height)
}

impl Host {
    fn show(&self, window: &Window, clip: Bounds<Pixels>, frame: Bounds<Pixels>, hit_rects: Vec<Bounds<Pixels>>, hole: Option<Bounds<Pixels>>) {
        let scale = window.scale_factor();
        // The WebView is an Android overlay scaled by renderFactor. Resizing a freeform
        // window across the <600dp breakpoint (or zooming the UI) changes GPUI's scale;
        // without forwarding it the native view keeps the old factor and drifts out of
        // alignment with the GPUI frame around it.
        if self.last_scale.replace(scale) != scale {
            gpui_platform::android_webview::set_scale(self.handle, scale);
        }
        let safe_top = gpui_platform::safe_inset_top();
        let clip = physical_rect(clip, scale, safe_top);
        let frame = physical_rect(frame, scale, safe_top);
        let hit_rects: Vec<(i32, i32, i32, i32)> = hit_rects.into_iter().map(|rect| relative_physical_rect(rect, scale)).collect();
        let hole = hole.map(|rect| relative_physical_rect(rect, scale));
        let next = HostState { clip, frame, hit_rects, hole };
        let mut state = self.state.borrow_mut();
        if state.as_ref() == Some(&next) {
            return;
        }
        gpui_platform::android_webview::set_hit_rects(self.handle, &next.hit_rects, next.hole);
        gpui_platform::android_webview::set_frame(
            self.handle,
            next.clip.0,
            next.clip.1,
            next.clip.2,
            next.clip.3,
            next.frame.0,
            next.frame.1,
            next.frame.2,
            next.frame.3,
        );
        *state = Some(next);
    }

    fn hide(&self) {
        let mut state = self.state.borrow_mut();
        if state.take().is_some() {
            gpui_platform::android_webview::set_visible(self.handle, false);
        }
    }
}

pub(super) struct Native {
    host: Rc<Host>,
}

fn ensure_native_methods() {
    static REGISTERED: std::sync::Once = std::sync::Once::new();
    REGISTERED.call_once(|| {
        gpui_platform::android_webview::register_native_methods(
            "com.artcraft.rscode.RSCodeWebView",
            &[
                (
                    "nativeServe",
                    "(JLjava/lang/String;Ljava/lang/String;[Ljava/lang/String;)[B",
                    Java_com_artcraft_rscode_RSCodeWebView_nativeServe as *const () as *mut std::ffi::c_void,
                ),
                (
                    "nativePostMessage",
                    "(JLjava/lang/String;)V",
                    Java_com_artcraft_rscode_RSCodeWebView_nativePostMessage as *const () as *mut std::ffi::c_void,
                ),
                (
                    "nativeFocusChanged",
                    "(JZ)V",
                    Java_com_artcraft_rscode_RSCodeWebView_nativeFocusChanged as *const () as *mut std::ffi::c_void,
                ),
            ],
        );
    });
}

impl Native {
    pub(super) fn new(window: &Window, resources: Rc<Resources>, url: String) -> Self {
        ensure_native_methods();
        ensure_tick();
        let handle = NEXT_HANDLE.fetch_add(1, Ordering::Relaxed);
        MAIN_WEBVIEWS.with(|webviews| {
            webviews.borrow_mut().insert(handle, resources);
        });
        FOCUS.lock().unwrap_or_else(|poisoned| poisoned.into_inner()).insert(handle, FocusState::default());
        gpui_platform::android_webview::create(handle, &url, window.scale_factor());
        Native {
            host: Rc::new(Host {
                handle,
                state: RefCell::new(None),
                last_scale: Cell::new(f32::NAN),
            }),
        }
    }

    pub(super) fn view(&self) -> View {
        self.host.clone()
    }

    pub(super) fn hide(&self) {
        clear_focus_grace(self.host.handle);
        self.host.hide();
    }

    pub(super) fn take_keyboard(&self) {
        gpui_platform::android_webview::focus(self.host.handle);
        set_focus(self.host.handle, true);
        clear_focus_grace(self.host.handle);
    }

    pub(super) fn release_keyboard(&self) {
        if !should_release_focus(self.host.handle) {
            return;
        }
        gpui_platform::android_webview::release_focus(self.host.handle);
        set_focus(self.host.handle, false);
    }

    pub(super) fn has_keyboard(&self) -> bool {
        focus_of(self.host.handle)
    }

    pub(super) fn evaluate(&self, script: &str) {
        gpui_platform::android_webview::evaluate(self.host.handle, script);
    }

    pub(super) fn edit_command(&self, command: &str) {
        gpui_platform::android_webview::edit_command(self.host.handle, command);
    }

    pub(super) fn open_inspector(&self) {
        gpui_platform::android_webview::open_inspector(self.host.handle);
    }
}

impl Drop for Native {
    fn drop(&mut self) {
        let handle = self.host.handle;
        MAIN_WEBVIEWS.with(|webviews| {
            webviews.borrow_mut().remove(&handle);
        });
        FOCUS.lock().unwrap_or_else(|poisoned| poisoned.into_inner()).remove(&handle);
        gpui_platform::android_webview::destroy(handle);
    }
}

/// The box a webview is placed over: the native overlay shows at `bounds`.
pub fn place(view: &View, window: &mut Window, bounds: Bounds<Pixels>, _cx: &mut App) {
    let whole = Bounds::new(point(px(0.), px(0.)), bounds.size);
    view.show(window, bounds, bounds, vec![whole], None);
}

/// A clipping host for the notebook back layer and editor insets: the webview is placed at
/// `webview_frame` inside `bounds`, and touches outside `hit_rects` (or inside `hole`) pass through
/// to GPUI, as the macos/windows/linux hosts do.
pub struct ClipView {
    view: View,
}

impl ClipView {
    pub fn hide(&self) {
        self.view.hide();
    }

    pub fn remove(&self) {
        self.view.hide();
    }

    pub fn new(_window: &Window, webview: &Webview) -> Retained<Self> {
        Rc::new(ClipView { view: webview.view() })
    }

    pub fn place(
        &self,
        webview: &View,
        window: &mut Window,
        bounds: Bounds<Pixels>,
        webview_frame: Bounds<Pixels>,
        hit_rects: Vec<Bounds<Pixels>>,
        hole: Option<Bounds<Pixels>>,
        _cx: &mut App,
    ) {
        let frame = Bounds::new(bounds.origin + webview_frame.origin, webview_frame.size);
        webview.show(window, bounds, frame, hit_rects, hole);
    }
}

fn jstring(env: &mut JNIEnv<'_>, value: &JString<'_>) -> String {
    match env.get_string(value) {
        Ok(text) => text.to_string_lossy().into_owned(),
        Err(_) => {
            let _ = env.exception_clear();
            String::new()
        }
    }
}

fn set_result_string(env: &mut JNIEnv<'_>, result: &JObjectArray<'_>, index: i32, value: &str) {
    if let Ok(string) = env.new_string(value) {
        let _ = env.set_object_array_element(result, index, &string);
    }
}

#[unsafe(no_mangle)]
pub extern "system" fn Java_com_artcraft_rscode_RSCodeWebView_nativeServe<'local>(
    mut env: JNIEnv<'local>,
    _class: JClass<'local>,
    handle: jni::sys::jlong,
    url: JString<'local>,
    range: JString<'local>,
    result: JObjectArray<'local>,
) -> jni::sys::jbyteArray {
    let url = jstring(&mut env, &url);
    let range = jstring(&mut env, &range);
    let range = (!range.is_empty()).then_some(range);
    let slot: Arc<ResponseSlot> = Arc::new((Mutex::new(None), Condvar::new()));
    schedule(MainTask::Serve { handle, url, range, response: Arc::clone(&slot) });
    let (lock, cvar) = &*slot;
    let deadline = Instant::now() + Duration::from_secs(30);

    let mut guard = lock.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    let outcome = loop {
        if let Some(outcome) = guard.take() {
            break outcome;
        }
        let now = Instant::now();
        if now >= deadline {
            break ServeOutcome::Error("request timed out".into());
        }
        let (next, timeout) = cvar.wait_timeout(guard, deadline - now).unwrap_or_else(|poisoned| poisoned.into_inner());
        guard = next;
        if timeout.timed_out() && guard.is_none() {
            break ServeOutcome::Error("request timed out".into());
        }
    };
    drop(guard);
    match outcome {
        ServeOutcome::Skip => {
            set_result_string(&mut env, &result, 0, "skip");
            JByteArray::default().into_raw()
        }
        ServeOutcome::Error(message) => {
            set_result_string(&mut env, &result, 0, "error");
            set_result_string(&mut env, &result, 3, &message);
            JByteArray::default().into_raw()
        }
        ServeOutcome::Response { status, reason, mime, headers, body } => {
            set_result_string(&mut env, &result, 0, &status.to_string());
            set_result_string(&mut env, &result, 1, &mime);
            set_result_string(&mut env, &result, 2, &reason);
            let header_text = headers
                .into_iter()
                .map(|(name, value)| format!("{name}: {value}"))
                .collect::<Vec<_>>()
                .join("\n");
            set_result_string(&mut env, &result, 3, &header_text);
            match env.byte_array_from_slice(&body) {
                Ok(array) => array.into_raw(),
                Err(_) => {
                    let _ = env.exception_clear();
                    JByteArray::default().into_raw()
                }
            }
        }
    }
}

#[unsafe(no_mangle)]
pub extern "system" fn Java_com_artcraft_rscode_RSCodeWebView_nativePostMessage<'local>(
    mut env: JNIEnv<'local>,
    _class: JClass<'local>,
    handle: jni::sys::jlong,
    message: JString<'local>,
) {
    let text = jstring(&mut env, &message);
    schedule(MainTask::Message { handle, text });
}

#[unsafe(no_mangle)]
pub extern "system" fn Java_com_artcraft_rscode_RSCodeWebView_nativeFocusChanged<'local>(
    _env: JNIEnv<'local>,
    _class: JClass<'local>,
    handle: jni::sys::jlong,
    focused: jni::sys::jboolean,
) {
    let focused = focused != 0;
    set_focus(handle, focused);
    if focused {
        schedule(MainTask::FocusChanged { handle, focused: true });
    }
}

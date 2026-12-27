use crate::dispatcher::AndroidDispatcher;
use crate::display::AndroidDisplay;
use crate::events::{self, TouchGesture};
use crate::keyboard::AndroidKeyboardLayout;
use crate::window::{AndroidWindow, AndroidWindowInner};
use android_activity::input::KeyCharacterMap;
use android_activity::{AndroidApp, MainEvent, PollEvent};
use anyhow::Result;
use futures::channel::oneshot;
use gpui::{
    Action, AnyWindowHandle, BackgroundExecutor, ClipboardItem, CursorStyle, DummyKeyboardMapper,
    ForegroundExecutor, Keymap, Menu, MenuItem, PathPromptOptions, Platform, PlatformDisplay,
    PlatformKeyboardLayout, PlatformKeyboardMapper, PlatformTextSystem, PlatformWindow,
    PriorityQueueReceiver, RunnableVariant, Task, ThermalState, WindowAppearance, WindowParams,
};
use gpui_wgpu::GpuContext;
use std::borrow::Cow;
use std::cell::{Cell, RefCell};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::rc::Rc;
use std::sync::{Arc, OnceLock};
use std::time::{Duration, Instant};

static ANDROID_APP: OnceLock<AndroidApp> = OnceLock::new();
static MAIN_LOOP_WAKER: OnceLock<android_activity::AndroidAppWaker> = OnceLock::new();
static SAFE_INSET_TOP: std::sync::atomic::AtomicI32 = std::sync::atomic::AtomicI32::new(0);
static KEYBOARD_REDRAW: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(true);

thread_local! {
    static MAIN_LOOP_TICK: RefCell<Option<Box<dyn FnMut()>>> = const { RefCell::new(None) };
}

/// Stores the `AndroidApp` handed to `android_main` so that
/// `gpui_platform::current_platform` (which takes no arguments) can reach it.
/// Must be called before constructing the platform.
pub fn init(app: AndroidApp) {
    let waker = app.create_waker();
    let _ = MAIN_LOOP_WAKER.set(waker);
    ANDROID_APP.set(app).ok();
}

/// Wakes the Android event loop from another thread (JNI WebView callbacks).
pub fn wake_main_loop() {
    if let Some(waker) = MAIN_LOOP_WAKER.get() {
        waker.wake();
    }
}

/// Registers a callback run on GPUI's main thread after each event-loop iteration.
pub fn set_main_loop_tick(callback: Box<dyn FnMut()>) {
    MAIN_LOOP_TICK.with(|tick| *tick.borrow_mut() = Some(callback));
}

pub(crate) fn run_main_loop_tick() {
    MAIN_LOOP_TICK.with(|tick| {
        if let Ok(mut slot) = tick.try_borrow_mut()
            && let Some(callback) = slot.as_mut()
        {
            callback();
        }
    });
}

pub fn safe_inset_top() -> i32 {
    SAFE_INSET_TOP.load(std::sync::atomic::Ordering::Relaxed)
}

/// Whether the on-by-default Android keyboard redraw setting is enabled.
pub(crate) fn keyboard_redraw_enabled() -> bool {
    KEYBOARD_REDRAW.load(std::sync::atomic::Ordering::Relaxed)
}

/// Applies the keyboard redraw setting and wakes the loop so the window relayouts at once.
pub(crate) fn set_keyboard_redraw_enabled(enabled: bool) {
    KEYBOARD_REDRAW.store(enabled, std::sync::atomic::Ordering::Relaxed);
    wake_main_loop();
}

pub(crate) fn record_safe_inset_top(top: i32) {
    SAFE_INSET_TOP.store(top.max(0), std::sync::atomic::Ordering::Relaxed);
}

pub(crate) fn android_app() -> Option<&'static AndroidApp> {
    ANDROID_APP.get()
}

const POLL_TIMEOUT: Duration = Duration::from_millis(8);
const FRAME_INTERVAL: Duration = Duration::from_millis(16);

pub struct AndroidPlatform {
    app: AndroidApp,
    background_executor: BackgroundExecutor,
    foreground_executor: ForegroundExecutor,
    main_receiver: PriorityQueueReceiver<RunnableVariant>,
    text_system: Arc<dyn PlatformTextSystem>,
    gpu_context: GpuContext,
    display: Rc<AndroidDisplay>,
    active_window: RefCell<Option<(AnyWindowHandle, Rc<AndroidWindowInner>)>>,
    callbacks: RefCell<AndroidPlatformCallbacks>,
    pending_launch: RefCell<Option<Box<dyn 'static + FnOnce()>>>,
    quit_requested: Cell<bool>,
    key_maps: RefCell<HashMap<i32, KeyCharacterMap>>,
    touch_gesture: RefCell<TouchGesture>,
    last_frame: Cell<Instant>,
    last_ime_poll: Cell<Instant>,
    pointer_icon: Cell<i32>,
}

#[derive(Default)]
struct AndroidPlatformCallbacks {
    open_urls: Option<Box<dyn FnMut(Vec<String>)>>,
    quit: Option<Box<dyn FnMut() -> bool>>,
    displays_changed: Option<Box<dyn FnMut()>>,
    system_sleep: Option<Box<dyn FnMut()>>,
    reopen: Option<Box<dyn FnMut()>>,
    app_menu_action: Option<Box<dyn FnMut(&dyn Action)>>,
    will_open_app_menu: Option<Box<dyn FnMut()>>,
    validate_app_menu_command: Option<Box<dyn FnMut(&dyn Action) -> bool>>,
    keyboard_layout_change: Option<Box<dyn FnMut()>>,
    thermal_state_change: Option<Box<dyn FnMut()>>,
}

impl AndroidPlatform {
    pub fn new(_headless: bool) -> Self {
        log::info!("stage: AndroidPlatform::new enter");
        let app = ANDROID_APP
            .get()
            .expect("gpui_android::init(app) must be called from android_main before building the platform")
            .clone();

        let (main_sender, main_receiver) = PriorityQueueReceiver::new();
        let dispatcher = Arc::new(AndroidDispatcher::new(main_sender, app.create_waker()));
        let background_executor = BackgroundExecutor::new(dispatcher.clone());
        let foreground_executor = ForegroundExecutor::new(dispatcher);

        let text_system = Arc::new(gpui_wgpu::CosmicTextSystem::new_without_system_fonts(
            "Roboto",
        ));
        log::info!("stage: AndroidPlatform::new fonts");
        if let Err(error) = text_system.add_fonts(system_fonts()) {
            log::error!("failed to load Android system fonts: {error:#}");
        }

        Self {
            app,
            background_executor,
            foreground_executor,
            main_receiver,
            text_system,
            gpu_context: GpuContext::default(),
            display: Rc::new(AndroidDisplay::new()),
            active_window: RefCell::new(None),
            callbacks: RefCell::new(AndroidPlatformCallbacks::default()),
            pending_launch: RefCell::new(None),
            quit_requested: Cell::new(false),
            key_maps: RefCell::new(HashMap::new()),
            touch_gesture: RefCell::new(TouchGesture::default()),
            last_frame: Cell::new(Instant::now()),
            last_ime_poll: Cell::new(Instant::now() - Duration::from_secs(1)),
            pointer_icon: Cell::new(1000),
        }
    }

    fn window(&self) -> Option<Rc<AndroidWindowInner>> {
        self.active_window
            .borrow()
            .as_ref()
            .map(|(_, inner)| Rc::clone(inner))
    }

    fn handle_main_event(&self, event: MainEvent<'_>) {
        match event {
            MainEvent::InitWindow { .. } => {
                if let Some(window) = self.window() {
                    window.handle_surface_created();
                }
                let launch = self.pending_launch.borrow_mut().take();
                if let Some(launch) = launch {
                    launch();
                }
            }
            MainEvent::TerminateWindow { .. } => {
                if let Some(window) = self.window() {
                    window.handle_surface_destroyed();
                }
            }
            MainEvent::WindowResized { .. } | MainEvent::ContentRectChanged { .. } => {
                log::info!(
                    "window/content-rect change: content_rect={:?}",
                    self.app.content_rect()
                );
                self.poll_insets_now();
                if let Some(window) = self.window() {
                    window.update_size();
                    window.request_frame(true);
                }
            }
            MainEvent::InsetsChanged { .. } => {
                log::info!(
                    "insets changed: content_rect={:?}",
                    self.app.content_rect()
                );
                self.poll_insets_now();
                if let Some(window) = self.window() {
                    window.update_size();
                    window.request_frame(true);
                }
            }
            MainEvent::ConfigChanged { .. } => {
                self.poll_insets_now();
                if let Some(window) = self.window() {
                    window.update_size();
                    window.set_appearance(self.window_appearance());
                    window.request_frame(true);
                }
            }
            MainEvent::RedrawNeeded { .. } => {
                if let Some(window) = self.window() {
                    window.request_frame(true);
                    self.last_frame.set(Instant::now());
                }
            }
            MainEvent::InputAvailable => self.process_input(),
            MainEvent::GainedFocus => {
                if let Some(window) = self.window() {
                    window.set_active(true);
                }
            }
            MainEvent::LostFocus => {
                events::clear_held_modifiers();
                if let Some(window) = self.window() {
                    window.set_active(false);
                }
            }
            MainEvent::Destroy => self.quit_requested.set(true),
            _ => {}
        }
    }

    fn process_input(&self) {
        let Some(window) = self.window() else {
            return;
        };
        let mut iter = match self.app.input_events_iter() {
            Ok(iter) => iter,
            Err(error) => {
                log::error!("failed to get input events iterator: {error:?}");
                return;
            }
        };
        let mut key_maps = self.key_maps.borrow_mut();
        let mut gesture = self.touch_gesture.borrow_mut();
        loop {
            let more = iter.next(|event| {
                events::handle_input_event(
                    event,
                    &window,
                    &mut gesture,
                    &mut key_maps,
                    &self.app,
                    &self.pointer_icon,
                )
            });
            if !more {
                break;
            }
        }
    }

    fn check_pending_long_press(&self) {
        let Some(window) = self.window() else {
            return;
        };
        let mut gesture = self.touch_gesture.borrow_mut();
        if events::check_long_press(&window, &mut gesture) {
            drop(gesture);
            window.request_frame(true);
            self.last_frame.set(Instant::now());
        }
    }

    fn drain_main_runnables(&self) {
        let receiver = self.main_receiver.clone();
        for runnable in receiver.try_iter() {
            match runnable {
                Ok(runnable) => {
                    runnable.run();
                }
                Err(_) => break,
            }
        }
    }

    fn maybe_request_frame(&self) {
        if self.last_frame.get().elapsed() < FRAME_INTERVAL {
            return;
        }
        if let Some(window) = self.window() {
            self.last_frame.set(Instant::now());
            window.request_frame(false);
        }
    }

    /// A tap was queued by events.rs: force one frame so GPUI has processed the click and
    /// installed the focused input handler, then show the soft keyboard if the tap landed on
    /// that text input (editor, input box, terminal) or hide it for taps on chrome.
    fn check_pending_soft_input(&self) {
        let Some(window) = self.window() else {
            return;
        };
        let Some(tap) = window.pending_soft_input_tap.take() else {
            return;
        };
        window.request_frame(true);
        let hit = window
            .with_input_handler(|handler| {
                let Some(selection) = handler.selected_text_range(false) else {
                    return false;
                };
                let Some(bounds) = handler.bounds_for_range(selection.range.clone()) else {
                    return false;
                };
                let (x, y) = (f32::from(tap.x), f32::from(tap.y));
                let slack_x = 16.0_f32;
                let slack_y = 12.0_f32;
                let inside = x >= f32::from(bounds.left()) - slack_x
                    && x <= f32::from(bounds.right()) + slack_x
                    && y >= f32::from(bounds.top()) - slack_y
                    && y <= f32::from(bounds.bottom()) + slack_y;
                log::info!(
                    "soft input tap=({x:.1},{y:.1}) bounds=({:.1},{:.1})-({:.1},{:.1}) hit={inside}",
                    f32::from(bounds.left()),
                    f32::from(bounds.top()),
                    f32::from(bounds.right()),
                    f32::from(bounds.bottom())
                );
                inside
            })
            .unwrap_or_else(|| {
                log::info!("soft input tap=({:.1},{:.1}) no input handler", f32::from(tap.x), f32::from(tap.y));
                false
            });
        if hit {
            ime_show(&self.app);
        } else {
            ime_hide(&self.app);
        }
    }

    /// Drains Unicode IME deltas queued by SafActivity's `ArtCraftInputView` (`pollIme()`).
    /// Android's `NativeActivity` key event path drops non-English commits (Arabic, CJK, Korean,
    /// Cyrillic, accented Latin, emoji, swipe typing) that arrive through `InputConnection`.
    fn drain_ime_queue(&self) {
        let Some(window) = self.window() else {
            return;
        };
        let mut drained = false;
        while let Some(text) = poll_ime(&self.app) {
            if text.is_empty() {
                continue;
            }
            drained = true;
            let mut buf = String::new();
            let flush = |buf: &mut String| {
                if !buf.is_empty() {
                    let s = std::mem::take(buf);
                    window.with_input_handler(|handler| {
                        handler.replace_text_in_range(None, &s);
                    });
                }
            };
            for ch in text.chars() {
                match ch {
                    '\u{0008}' => {
                        flush(&mut buf);
                        Self::dispatch_synthetic_key(&window, "backspace", None);
                    }
                    '\n' => {
                        flush(&mut buf);
                        Self::dispatch_synthetic_key(&window, "enter", Some("\n"));
                    }
                    _ => buf.push(ch),
                }
            }
            flush(&mut buf);
        }
        if drained {
            window.request_frame(true);
            self.last_frame.set(Instant::now());
        }
    }

    fn dispatch_synthetic_key(window: &AndroidWindowInner, key: &str, key_char: Option<&str>) {
        let keystroke = gpui::Keystroke {
            modifiers: gpui::Modifiers::default(),
            key: key.to_owned(),
            key_char: key_char.map(str::to_owned),
        };
        let result = window.dispatch_input(gpui::PlatformInput::KeyDown(gpui::KeyDownEvent {
            keystroke: keystroke.clone(),
            is_held: false,
            prefer_character_input: false,
        }));
        let propagate = result.is_none_or(|result| result.propagate);
        if propagate
            && let Some(text) = key_char
        {
            window.with_input_handler(|handler| {
                handler.replace_text_in_range(None, text);
            });
        }
        window.dispatch_input(gpui::PlatformInput::KeyUp(gpui::KeyUpEvent { keystroke }));
    }

    /// Poll the Activity's visible IME bottom inset so GPUI lays out above the keyboard.
    fn poll_ime_inset(&self) {
        if self.last_ime_poll.get().elapsed() < Duration::from_millis(33) {
            return;
        }
        self.poll_insets_now();
    }

    fn poll_insets_now(&self) {
        self.last_ime_poll.set(Instant::now());
        // Apply to the current window every poll: the window setters early-return when the
        // inset did not change, and a window recreated after a relaunch starts at zero.
        if let Some(window) = self.window() {
            let ime_bottom = if keyboard_redraw_enabled() {
                query_ime_inset(&self.app)
            } else {
                Some(0)
            };
            let safe_bottom = query_safe_inset_bottom(&self.app);
            if ime_bottom.is_some() || safe_bottom.is_some() {
                // Non-immersive mode exposes a navigation bar inset even when the IME is hidden.
                let bottom = ime_bottom.unwrap_or(0).max(safe_bottom.unwrap_or(0));
                window.set_ime_inset_bottom(bottom);
            }
            if let Some(top) = query_safe_inset_top(&self.app) {
                window.set_safe_inset_top(top);
            }
        }
    }
}

fn call_activity_int(app: &AndroidApp, method: &str) -> Option<i32> {
    use jni::{
        objects::{JObject, JValueOwned},
        JavaVM,
    };
    let vm_ptr = app.vm_as_ptr();
    let act_ptr = app.activity_as_ptr();
    if vm_ptr.is_null() || act_ptr.is_null() {
        return None;
    }
    let vm = unsafe { JavaVM::from_raw(vm_ptr as *mut jni::sys::JavaVM) }.ok()?;
    let mut env = vm.attach_current_thread().ok()?;
    let activity = std::mem::ManuallyDrop::new(unsafe { JObject::from_raw(act_ptr as jni::sys::jobject) });
    let out = env.call_method(&*activity, method, "()I", &[]).ok()?;
    match out {
        JValueOwned::Int(val) => Some(val),
        _ => None,
    }
}

fn query_ime_inset(app: &AndroidApp) -> Option<i32> {
    call_activity_int(app, "getImeInsetBottom")
}

fn query_safe_inset_top(app: &AndroidApp) -> Option<i32> {
    call_activity_int(app, "getSafeInsetTop")
}

fn query_safe_inset_bottom(app: &AndroidApp) -> Option<i32> {
    call_activity_int(app, "getSafeInsetBottom")
}

pub(crate) fn smallest_screen_width_dp(app: &AndroidApp) -> Option<i32> {
    call_activity_int(app, "getSmallestScreenWidthDp").filter(|&dp| dp > 0)
}

pub(crate) fn display_density(app: &AndroidApp) -> Option<f32> {
    call_activity_int(app, "getDensityDpi")
        .filter(|&dpi| dpi > 0)
        .map(|dpi| dpi as f32 / 160.0)
}

fn clipboard_get_text(app: &AndroidApp) -> Option<String> {
    use jni::{
        objects::{JObject, JString, JValueOwned},
        JavaVM,
    };
    let vm_ptr = app.vm_as_ptr();
    let act_ptr = app.activity_as_ptr();
    if vm_ptr.is_null() || act_ptr.is_null() {
        return None;
    }
    let vm = unsafe { JavaVM::from_raw(vm_ptr as *mut jni::sys::JavaVM) }.ok()?;
    let mut env = vm.attach_current_thread().ok()?;
    let activity = std::mem::ManuallyDrop::new(unsafe { JObject::from_raw(act_ptr as jni::sys::jobject) });
    let out = env
        .call_method(&*activity, "getClipboardText", "()Ljava/lang/String;", &[])
        .ok()?;
    if let JValueOwned::Object(obj) = out {
        if !obj.is_null() {
            return env
                .get_string(&JString::from(obj))
                .ok()
                .map(|text| text.to_string_lossy().into_owned());
        }
    }
    None
}

fn open_external_url(app: &AndroidApp, url: &str) {
    use jni::{
        objects::{JObject, JValue},
        JavaVM,
    };
    let vm_ptr = app.vm_as_ptr();
    let act_ptr = app.activity_as_ptr();
    if vm_ptr.is_null() || act_ptr.is_null() {
        return;
    }
    let Ok(vm) = (unsafe { JavaVM::from_raw(vm_ptr as *mut jni::sys::JavaVM) }) else {
        return;
    };
    let Ok(mut env) = vm.attach_current_thread() else {
        return;
    };
    let activity = std::mem::ManuallyDrop::new(unsafe { JObject::from_raw(act_ptr as jni::sys::jobject) });
    if let Ok(value) = env.new_string(url) {
        let _ = env.call_method(
            &*activity,
            "openExternalUrl",
            "(Ljava/lang/String;)V",
            &[JValue::Object(&value)],
        );
        let _ = env.exception_clear();
    }
}

fn clipboard_set_text(app: &AndroidApp, text: &str) {
    use jni::{
        objects::{JObject, JValue},
        JavaVM,
    };
    let vm_ptr = app.vm_as_ptr();
    let act_ptr = app.activity_as_ptr();
    if vm_ptr.is_null() || act_ptr.is_null() {
        return;
    }
    let Ok(vm) = (unsafe { JavaVM::from_raw(vm_ptr as *mut jni::sys::JavaVM) }) else {
        return;
    };
    let Ok(mut env) = vm.attach_current_thread() else {
        return;
    };
    let activity = std::mem::ManuallyDrop::new(unsafe { JObject::from_raw(act_ptr as jni::sys::jobject) });
    if let Ok(value) = env.new_string(text) {
        let _ = env.call_method(
            &*activity,
            "setClipboardText",
            "(Ljava/lang/String;)V",
            &[JValue::Object(&value)],
        );
    }
}

fn call_activity_void<'a>(app: &AndroidApp, method: &str, sig: &str, args: &[jni::objects::JValue<'a, 'a>]) {
    use jni::{objects::JObject, JavaVM};
    let vm_ptr = app.vm_as_ptr();
    let act_ptr = app.activity_as_ptr();
    if vm_ptr.is_null() || act_ptr.is_null() {
        return;
    }
    let Ok(vm) = (unsafe { JavaVM::from_raw(vm_ptr as *mut jni::sys::JavaVM) }) else {
        return;
    };
    let Ok(mut env) = vm.attach_current_thread() else {
        return;
    };
    let activity = std::mem::ManuallyDrop::new(unsafe { JObject::from_raw(act_ptr as jni::sys::jobject) });
    let _ = env.call_method(&*activity, method, sig, args);
}

fn set_pointer_icon(app: &AndroidApp, kind: i32) {
    call_activity_void(app, "setPointerIcon", "(I)V", &[jni::objects::JValue::Int(kind)]);
}

pub(crate) fn ime_show(app: &AndroidApp) {
    call_activity_void(app, "imeShow", "()V", &[]);
}

pub(crate) fn ime_hide(app: &AndroidApp) {
    call_activity_void(app, "imeHide", "()V", &[]);
}

fn poll_ime(app: &AndroidApp) -> Option<String> {
    use jni::{
        objects::{JObject, JString, JValueOwned},
        JavaVM,
    };
    let vm_ptr = app.vm_as_ptr();
    let act_ptr = app.activity_as_ptr();
    if vm_ptr.is_null() || act_ptr.is_null() {
        return None;
    }
    let vm = unsafe { JavaVM::from_raw(vm_ptr as *mut jni::sys::JavaVM) }.ok()?;
    let mut env = vm.attach_current_thread().ok()?;
    let activity = std::mem::ManuallyDrop::new(unsafe { JObject::from_raw(act_ptr as jni::sys::jobject) });
    let out = env.call_method(&*activity, "pollIme", "()Ljava/lang/String;", &[]);
    let result = match out {
        Ok(JValueOwned::Object(obj)) if !obj.is_null() => env
            .get_string(&JString::from(obj))
            .ok()
            .map(|text| text.to_string_lossy().into_owned()),
        _ => None,
    };
    let _ = env.exception_clear();
    result
}

pub(crate) fn move_task_to_back(app: &AndroidApp) {
    call_activity_void(app, "moveAppToBack", "()V", &[]);
}

fn android_pointer_icon(style: CursorStyle) -> i32 {
    // android.view.PointerIcon system icon types.
    match style {
        CursorStyle::ContextualMenu => 1001,
        CursorStyle::PointingHand | CursorStyle::OpenHand | CursorStyle::ClosedHand => 1002,
        CursorStyle::Crosshair => 1006,
        CursorStyle::IBeam | CursorStyle::IBeamCursorForVerticalLayout => 1007,
        CursorStyle::OperationNotAllowed => 1012,
        CursorStyle::ResizeLeft | CursorStyle::ResizeRight => 1014,
        CursorStyle::ResizeLeftRight | CursorStyle::ResizeColumn => 1014,
        CursorStyle::ResizeUp | CursorStyle::ResizeDown => 1015,
        CursorStyle::ResizeUpDown | CursorStyle::ResizeRow => 1015,
        CursorStyle::ResizeUpLeftDownRight | CursorStyle::ResizeUpRightDownLeft => 1016,
        _ => 1000,
    }
}

fn system_fonts() -> Vec<Cow<'static, [u8]>> {
    let mut fonts = Vec::new();
    let Ok(entries) = std::fs::read_dir("/system/fonts") else {
        log::warn!("/system/fonts is not readable");
        return fonts;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        let Some(name) = path.file_name().and_then(|name| name.to_str()) else {
            continue;
        };
        let wanted = name.starts_with("Roboto-")
            || name.starts_with("RobotoStatic-")
            || name == "DroidSansMono.ttf"
            || name == "CutiveMono.ttf"
            || name == "NotoColorEmoji.ttf"
            || name.starts_with("NotoSansSymbols-")
            || matches!(
                name,
                "NotoNaskhArabic-Regular.ttf"
                    | "NotoNaskhArabic-Bold.ttf"
                    | "NotoSansHebrew-Regular.ttf"
                    | "NotoSansHebrew-Bold.ttf"
                    | "NotoSansDevanagari-VF.ttf"
                    | "NotoSansBengali-VF.ttf"
                    | "NotoSansTamil-VF.ttf"
                    | "NotoSansTelugu-VF.ttf"
                    | "NotoSansKannada-VF.ttf"
                    | "NotoSansMalayalam-VF.ttf"
                    | "NotoSansGujarati-Regular.ttf"
                    | "NotoSansGurmukhi-VF.ttf"
                    | "NotoSansOriya-Regular.ttf"
                    | "NotoSansSinhala-VF.ttf"
                    | "NotoSansThai-Regular.ttf"
                    | "NotoSansThai-Bold.ttf"
                    | "NotoSansLao-Regular.ttf"
                    | "NotoSansKhmer-VF.ttf"
                    | "NotoSansMyanmar-Regular.otf"
                    | "NotoSansArmenian-VF.ttf"
                    | "NotoSansGeorgian-VF.ttf"
                    | "NotoSansEthiopic-VF.ttf"
                    | "NotoSerifTibetan-VF.ttf"
            );
        if !wanted {
            continue;
        }
        match std::fs::read(&path) {
            Ok(bytes) => fonts.push(Cow::Owned(bytes)),
            Err(error) => log::warn!("failed to read font {path:?}: {error}"),
        }
    }
    if fonts.is_empty() {
        log::warn!("no Roboto fonts found in /system/fonts; text rendering will fail unless the app bundles fonts");
    }
    fonts
}

/// Blocks the calling (background) thread on the activity's SAF picker host
/// (the generated RSCodeActivity `safRequest*WithAccess` entry points, results
/// as JSON via `safPoll`) and returns the picked real paths, `None` on cancel.
fn saf_prompt(
    app: &AndroidApp,
    kind: &str,
    multiple: bool,
    suggested: &str,
) -> Result<Option<Vec<PathBuf>>> {
    use jni::{
        objects::{JObject, JString, JValue, JValueOwned},
        JavaVM,
    };
    use std::sync::atomic::{AtomicI64, Ordering};

    static NEXT_ID: AtomicI64 = AtomicI64::new(1);
    let id = NEXT_ID.fetch_add(1, Ordering::SeqCst);
    let vm_ptr = app.vm_as_ptr();
    let act_ptr = app.activity_as_ptr();
    if vm_ptr.is_null() || act_ptr.is_null() {
        anyhow::bail!("Android activity unavailable for file picker");
    }
    let vm = unsafe { JavaVM::from_raw(vm_ptr as *mut jni::sys::JavaVM) }?;
    let mut env = vm.attach_current_thread()?;
    // activity_as_ptr() is the activity jobject global ref itself (android-activity's
    // NativeActivityGlue keeps a Global<JObject>), not an ANativeActivity*.
    let activity = std::mem::ManuallyDrop::new(unsafe { JObject::from_raw(act_ptr as jni::sys::jobject) });
    log::info!("saf_prompt kind={kind} id={id} vm={vm_ptr:?} act={act_ptr:?}");
    match kind {
        "folder" => {
            env.call_method(
                &*activity,
                "safRequestFolderWithAccess",
                "(J)V",
                &[JValue::Long(id)],
            )?;
        }
        "save" => {
            let name = env.new_string(suggested)?;
            env.call_method(
                &*activity,
                "safRequestSaveWithAccess",
                "(JLjava/lang/String;)V",
                &[JValue::Long(id), JValue::Object(&name)],
            )?;
        }
        _ => {
            env.call_method(
                &*activity,
                "safRequestOpenWithAccess",
                "(JZ)V",
                &[
                    JValue::Long(id),
                    JValue::Bool(if multiple { 1 } else { 0 }),
                ],
            )?;
        }
    }
    log::info!("saf_prompt kind={kind} id={id} requested, polling safPoll");
    loop {
        let out = env.call_method(&*activity, "safPoll", "()Ljava/lang/String;", &[])?;
        if let JValueOwned::Object(obj) = out {
            if !obj.is_null() {
                let text = env
                    .get_string(&JString::from(obj))?
                    .to_string_lossy()
                    .into_owned();
                let value: serde_json::Value = serde_json::from_str(&text)?;
                if value.get("id").and_then(|v| v.as_i64()) != Some(id) {
                    continue;
                }
                return match value.get("status").and_then(|v| v.as_str()) {
                    Some("ok") => {
                        let mut paths = Vec::new();
                        if let Some(arr) = value.get("paths").and_then(|v| v.as_array()) {
                            paths.extend(
                                arr.iter()
                                    .filter_map(|p| p.as_str())
                                    .map(PathBuf::from),
                            );
                        } else if let Some(p) = value.get("path").and_then(|v| v.as_str()) {
                            paths.push(PathBuf::from(p));
                        }
                        Ok(if paths.is_empty() { None } else { Some(paths) })
                    }
                    Some("cancel") => Ok(None),
                    _ => Err(anyhow::anyhow!(
                        "{}",
                        value
                            .get("message")
                            .and_then(|v| v.as_str())
                            .unwrap_or("Android file picker error")
                    )),
                };
            }
        }
        std::thread::sleep(Duration::from_millis(100));
    }
}

impl Platform for AndroidPlatform {
    fn background_executor(&self) -> BackgroundExecutor {
        self.background_executor.clone()
    }

    fn foreground_executor(&self) -> ForegroundExecutor {
        self.foreground_executor.clone()
    }

    fn text_system(&self) -> Arc<dyn PlatformTextSystem> {
        self.text_system.clone()
    }

    fn run(&self, on_finish_launching: Box<dyn 'static + FnOnce()>) {
        let app = self.app.clone();
        if app.native_window().is_some() {
            // The window already exists: android_main kept polling events while it unpacked the
            // app's files (so the Activity's lifecycle callbacks never waited on it), and that
            // consumed the first InitWindow. Launch now instead of waiting for one.
            on_finish_launching();
        } else {
            *self.pending_launch.borrow_mut() = Some(on_finish_launching);
        }
        while !self.quit_requested.get() {
            app.poll_events(Some(POLL_TIMEOUT), |event| {
                match event {
                    PollEvent::Wake | PollEvent::Timeout => {}
                    PollEvent::Main(main_event) => self.handle_main_event(main_event),
                    _ => {}
                }
                self.drain_main_runnables();
                self.drain_ime_queue();
                if crate::window::take_scale_dirty() {
                    if let Some(window) = self.window() {
                        window.update_size();
                        window.request_frame(true);
                    }
                }
                self.check_pending_long_press();
                self.maybe_request_frame();
                self.check_pending_soft_input();
                self.poll_ime_inset();
                run_main_loop_tick();
            });
        }
        let mut callbacks = self.callbacks.borrow_mut();
        if let Some(ref mut quit) = callbacks.quit {
            let _ = quit();
        }
    }

    fn quit(&self) {
        self.quit_requested.set(true);
    }

    fn restart(&self, _binary_path: Option<PathBuf>, _arguments: Vec<std::ffi::OsString>) {}

    fn activate(&self, _ignoring_other_apps: bool) {}

    fn hide(&self) {}

    fn hide_other_apps(&self) {}

    fn unhide_other_apps(&self) {}

    fn displays(&self) -> Vec<Rc<dyn PlatformDisplay>> {
        vec![self.display.clone()]
    }

    fn primary_display(&self) -> Option<Rc<dyn PlatformDisplay>> {
        Some(self.display.clone())
    }

    fn active_window(&self) -> Option<AnyWindowHandle> {
        self.active_window
            .borrow()
            .as_ref()
            .map(|(handle, _)| *handle)
    }

    fn open_window(
        &self,
        handle: AnyWindowHandle,
        params: WindowParams,
    ) -> anyhow::Result<Box<dyn PlatformWindow>> {
        // One ANativeWindow per activity: a second surface on it fails creation with
        // ERROR_NATIVE_WINDOW_IN_USE_KHR while the first window's surface lives. The
        // relaunch path (open folder / reload) removes the old GPUI window and opens
        // the new one here, but this platform's active_window Rc would keep the old
        // renderer (and its surface) alive until after creation. Release it first.
        let old_window = self.active_window.borrow_mut().take();
        if let Some((_, old_inner)) = old_window {
            old_inner.state.borrow_mut().renderer.unconfigure_surface();
        }
        let window = AndroidWindow::new(
            handle,
            params,
            self.app.clone(),
            self.gpu_context.clone(),
            self.display.clone(),
            self.window_appearance(),
        )?;
        self.display.set_size(window.inner.state.borrow().bounds.size);
        *self.active_window.borrow_mut() = Some((handle, Rc::clone(&window.inner)));
        Ok(Box::new(window))
    }

    fn window_appearance(&self) -> WindowAppearance {
        match self.app.config().ui_mode_night() {
            android_activity::ndk::configuration::UiModeNight::Yes => WindowAppearance::Dark,
            _ => WindowAppearance::Light,
        }
    }

    fn open_url(&self, url: &str) {
        if let Some(app) = android_app() {
            open_external_url(app, url);
        } else {
            log::warn!("AndroidPlatform::open_url without an activity (url: {url})");
        }
    }

    fn on_open_urls(&self, callback: Box<dyn FnMut(Vec<String>)>) {
        self.callbacks.borrow_mut().open_urls = Some(callback);
    }

    fn register_url_scheme(&self, _url: &str) -> Task<Result<()>> {
        Task::ready(Ok(()))
    }

    fn prompt_for_paths(
        &self,
        options: PathPromptOptions,
    ) -> oneshot::Receiver<Result<Option<Vec<PathBuf>>>> {
        let (tx, rx) = oneshot::channel();
        let app = self.app.clone();
        let multiple = options.multiple;
        let kind = if options.directories { "folder" } else { "open" };
        std::thread::spawn(move || {
            let _ = tx.send(saf_prompt(&app, kind, multiple, ""));
        });
        rx
    }

    fn prompt_for_new_path(
        &self,
        _directory: &Path,
        suggested_name: Option<&str>,
    ) -> oneshot::Receiver<Result<Option<PathBuf>>> {
        let (tx, rx) = oneshot::channel();
        let app = self.app.clone();
        let suggested = suggested_name.unwrap_or("untitled").to_owned();
        std::thread::spawn(move || {
            let result = saf_prompt(&app, "save", false, &suggested).map(|paths| {
                paths.and_then(|mut paths| {
                    if paths.is_empty() {
                        None
                    } else {
                        Some(paths.remove(0))
                    }
                })
            });
            let _ = tx.send(result);
        });
        rx
    }

    fn can_select_mixed_files_and_dirs(&self) -> bool {
        false
    }

    fn reveal_path(&self, _path: &Path) {}

    fn open_with_system(&self, _path: &Path) {}

    fn on_quit(&self, callback: Box<dyn FnMut() -> bool>) {
        self.callbacks.borrow_mut().quit = Some(callback);
    }

    fn platform_info(&self) -> gpui::PlatformInfo {
        gpui::PlatformInfo {
            os: gpui::OperatingSystem::Android,
            target: gpui::PlatformTarget::Native,
        }
    }

    fn on_displays_changed(&self, callback: Box<dyn FnMut()>) {
        self.callbacks.borrow_mut().displays_changed = Some(callback);
    }

    fn on_system_sleep(&self, callback: Box<dyn FnMut()>) {
        self.callbacks.borrow_mut().system_sleep = Some(callback);
    }

    fn prevent_idle_sleep(
        &self,
        _reason: &str,
    ) -> Task<anyhow::Result<gpui::ActivityGuard>> {
        Task::ready(Err(anyhow::anyhow!(
            "prevent_idle_sleep is not available on Android"
        )))
    }

    fn on_system_wake(&self, _callback: Box<dyn FnMut()>) {}

    fn on_reopen(&self, callback: Box<dyn FnMut()>) {
        self.callbacks.borrow_mut().reopen = Some(callback);
    }

    fn set_menus(&self, _menus: Vec<Menu>, _keymap: &Keymap) {}

    fn set_dock_menu(&self, _menu: Vec<MenuItem>, _keymap: &Keymap) {}

    fn on_app_menu_action(&self, callback: Box<dyn FnMut(&dyn Action)>) {
        self.callbacks.borrow_mut().app_menu_action = Some(callback);
    }

    fn on_will_open_app_menu(&self, callback: Box<dyn FnMut()>) {
        self.callbacks.borrow_mut().will_open_app_menu = Some(callback);
    }

    fn on_validate_app_menu_command(&self, callback: Box<dyn FnMut(&dyn Action) -> bool>) {
        self.callbacks.borrow_mut().validate_app_menu_command = Some(callback);
    }

    fn thermal_state(&self) -> ThermalState {
        ThermalState::Nominal
    }

    fn on_thermal_state_change(&self, callback: Box<dyn FnMut()>) {
        self.callbacks.borrow_mut().thermal_state_change = Some(callback);
    }

    fn compositor_name(&self) -> &'static str {
        "Android"
    }

    fn app_path(&self) -> Result<PathBuf> {
        Err(anyhow::anyhow!("app_path is not available on Android"))
    }

    fn path_for_auxiliary_executable(&self, _name: &str) -> Result<PathBuf> {
        Err(anyhow::anyhow!(
            "path_for_auxiliary_executable is not available on Android"
        ))
    }

    fn set_cursor_style(&self, style: CursorStyle) {
        let kind = android_pointer_icon(style);
        if self.pointer_icon.replace(kind) != kind {
            set_pointer_icon(&self.app, kind);
        }
    }

    fn hide_cursor_until_mouse_moves(&self) {}

    fn is_cursor_visible(&self) -> bool {
        true
    }

    fn should_auto_hide_scrollbars(&self) -> bool {
        true
    }

    fn read_from_clipboard(&self) -> Option<ClipboardItem> {
        clipboard_get_text(&self.app).map(ClipboardItem::new_string)
    }

    fn write_to_clipboard(&self, item: ClipboardItem) {
        if let Some(text) = item.text() {
            clipboard_set_text(&self.app, &text);
        }
    }

    fn write_credentials(&self, _url: &str, _username: &str, _password: &[u8]) -> Task<Result<()>> {
        Task::ready(Err(anyhow::anyhow!(
            "credential storage is not implemented on Android"
        )))
    }

    fn read_credentials(&self, _url: &str) -> Task<Result<Option<(String, Vec<u8>)>>> {
        Task::ready(Ok(None))
    }

    fn delete_credentials(&self, _url: &str) -> Task<Result<()>> {
        Task::ready(Err(anyhow::anyhow!(
            "credential storage is not implemented on Android"
        )))
    }

    fn keyboard_layout(&self) -> Box<dyn PlatformKeyboardLayout> {
        Box::new(AndroidKeyboardLayout)
    }

    fn keyboard_mapper(&self) -> Rc<dyn PlatformKeyboardMapper> {
        Rc::new(DummyKeyboardMapper)
    }

    fn on_keyboard_layout_change(&self, callback: Box<dyn FnMut()>) {
        self.callbacks.borrow_mut().keyboard_layout_change = Some(callback);
    }
}

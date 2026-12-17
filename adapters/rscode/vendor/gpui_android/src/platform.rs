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

/// Stores the `AndroidApp` handed to `android_main` so that
/// `gpui_platform::current_platform` (which takes no arguments) can reach it.
/// Must be called before constructing the platform.
pub fn init(app: AndroidApp) {
    ANDROID_APP.set(app).ok();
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
    /// False once the activity turned out to have no soft keyboard queue (pollIme).
    soft_ime_available: Cell<bool>,
    /// False once the activity turned out to have no keyboard inset (imeInsetBottom).
    keyboard_inset_available: Cell<bool>,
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
            soft_ime_available: Cell::new(true),
            keyboard_inset_available: Cell::new(true),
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
                if let Some(window) = self.window() {
                    window.update_size();
                }
            }
            MainEvent::InsetsChanged { .. } => {
                log::info!(
                    "insets changed: content_rect={:?}",
                    self.app.content_rect()
                );
            }
            MainEvent::ConfigChanged { .. } => {
                if let Some(window) = self.window() {
                    window.update_size();
                    window.set_appearance(self.window_appearance());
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
                events::handle_input_event(event, &window, &mut gesture, &mut key_maps, &self.app)
            });
            if !more {
                break;
            }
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

    /// Text from the soft keyboard. The activity's input view receives the IME's commits,
    /// Backspace and Enter on its InputConnection, queues them, and wakes this loop
    /// (ArtCraftIme.wake); key events from hardware keyboards never come this way. Backspace and
    /// Enter become key presses so the editor and terminal bindings run; text is inserted where
    /// typed text goes (events.rs does the same for a character key nothing bound).
    fn poll_soft_ime(&self) {
        // RSCode links the stock android-activity, which has no IME wake flag; the queue is a
        // Java ConcurrentLinkedQueue, so one poll per loop turn is cheap. An activity without
        // pollIme turns this off after the first failure.
        if !self.soft_ime_available.get() {
            return;
        }
        let Some(window) = self.window() else {
            return;
        };
        let queued = with_activity(&self.app, |env, activity| {
            let mut list = Vec::new();
            for _ in 0..4096 {
                let value = env.call_method(activity, "pollIme", "()Ljava/lang/String;", &[])?.l()?;
                if value.is_null() {
                    break;
                }
                let value = jni::objects::JString::from(value);
                let text: String = env.get_string(&value)?.into();
                env.delete_local_ref(value)?;
                list.push(text);
            }
            Ok(list)
        });
        let queued = match queued {
            Ok(queued) => queued,
            Err(error) => {
                log::warn!("soft keyboard queue unavailable, not polling it again: {error:#}");
                self.soft_ime_available.set(false);
                return;
            }
        };
        if queued.is_empty() {
            return;
        }
        for text in queued {
            match text.as_str() {
                "\u{8}" => press_key(&window, "backspace"),
                "\n" => press_key(&window, "enter"),
                "" => {}
                text => {
                    window.with_input_handler(|handler| handler.replace_text_in_range(None, text));
                }
            }
        }
        window.request_frame(true);
    }

    /// The soft keyboard covers the bottom of the window (the surface does not resize under
    /// it). The activity reports how much (imeInsetBottom, kept current by a layout listener on
    /// the UI thread); the workbench is laid out above it, so the terminal and the editor's
    /// caret stay visible while typing.
    fn poll_keyboard_inset(&self) {
        if !self.keyboard_inset_available.get() {
            return;
        }
        let Some(window) = self.window() else {
            return;
        };
        let inset = with_activity(&self.app, |env, activity| {
            Ok(env.call_method(activity, "imeInsetBottom", "()I", &[])?.i()?)
        });
        let inset = match inset {
            Ok(inset) => inset,
            Err(error) => {
                log::warn!("keyboard inset unavailable, not polling it again: {error:#}");
                self.keyboard_inset_available.set(false);
                return;
            }
        };
        if window.keyboard_inset.replace(inset) == inset {
            return;
        }
        log::info!("soft keyboard covers {inset} px");
        window.update_size();
        window.request_frame(true);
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
                // A tap on something drawn over the text (a menu item, a quick pick row, a
                // dialog button) is inside the input's bounds too, but leaves its caret where it
                // was; a tap on the text puts the caret (or the selection) at the tapped
                // character. Inputs that cannot map a point to a character (the terminal) keep
                // the bounds test.
                let at_caret = match handler.character_index_for_point(tap) {
                    Some(index) => selection.range.start <= index && index <= selection.range.end,
                    None => true,
                };
                log::info!(
                    "soft input tap=({x:.1},{y:.1}) bounds=({:.1},{:.1})-({:.1},{:.1}) inside={inside} caret={at_caret}",
                    f32::from(bounds.left()),
                    f32::from(bounds.top()),
                    f32::from(bounds.right()),
                    f32::from(bounds.bottom())
                );
                inside && at_caret
            })
            .unwrap_or_else(|| {
                log::info!("soft input tap=({:.1},{:.1}) no input handler", f32::from(tap.x), f32::from(tap.y));
                false
            });
        if hit {
            self.app.show_soft_input(true);
        } else {
            self.app.hide_soft_input(false);
        }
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
        // Mono faces are used by the editor and the integrated terminal: without them
        // GPUI's family lookup falls back to Roboto (proportional) and terminal cells
        // render with broken kerning. Android ships DroidSansMono on most images; newer
        // images may also have RobotoMono / NotoSansMono / CutiveMono.
        let wanted = name.starts_with("Roboto-")
            || name.starts_with("RobotoStatic-")
            || name.starts_with("DroidSansMono")
            || name.starts_with("CutiveMono")
            || name.starts_with("RobotoMono")
            || name.starts_with("NotoSansMono")
            || name == "NotoColorEmoji.ttf"
            || name.starts_with("NotoSansSymbols-");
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

/// One press and release of a named key (no character), as a hardware key would send it.
fn press_key(window: &AndroidWindowInner, key: &str) {
    let keystroke = gpui::Keystroke {
        modifiers: gpui::Modifiers::default(),
        key: key.to_owned(),
        key_char: None,
    };
    window.dispatch_input(gpui::PlatformInput::KeyDown(gpui::KeyDownEvent {
        keystroke: keystroke.clone(),
        is_held: false,
        prefer_character_input: false,
    }));
    window.dispatch_input(gpui::PlatformInput::KeyUp(gpui::KeyUpEvent { keystroke }));
}

/// Runs `f` with a JNI env attached to this thread and the activity, inside a local frame so
/// every local reference it makes is released; a Java exception left pending is cleared.
fn with_activity<R>(
    app: &AndroidApp,
    f: impl FnOnce(&mut jni::JNIEnv, &jni::objects::JObject) -> Result<R>,
) -> Result<R> {
    use jni::{objects::JObject, JavaVM};
    let vm_ptr = app.vm_as_ptr();
    let act_ptr = app.activity_as_ptr();
    if vm_ptr.is_null() || act_ptr.is_null() {
        anyhow::bail!("Android activity unavailable");
    }
    // SAFETY: android-activity owns the VM pointer for the life of the process.
    let vm = unsafe { JavaVM::from_raw(vm_ptr as *mut jni::sys::JavaVM) }?;
    let mut env = vm.attach_current_thread()?;
    // SAFETY: activity_as_ptr() is the activity's global reference (android-activity keeps it
    // alive); ManuallyDrop keeps this wrapper from deleting a reference it does not own.
    let activity = std::mem::ManuallyDrop::new(unsafe { JObject::from_raw(act_ptr as jni::sys::jobject) });
    let result = env.with_local_frame(32, |env| f(env, &activity));
    if env.exception_check().unwrap_or(false) {
        let _ = env.exception_clear();
    }
    result
}

/// Android's ClipboardManager, or null.
fn clipboard_manager<'local>(
    env: &mut jni::JNIEnv<'local>,
    activity: &jni::objects::JObject,
) -> Result<jni::objects::JObject<'local>> {
    use jni::objects::JValue;
    let name = env.new_string("clipboard")?;
    Ok(env
        .call_method(activity, "getSystemService", "(Ljava/lang/String;)Ljava/lang/Object;", &[
            JValue::Object(&name),
        ])?
        .l()?)
}

/// The primary clip as text (any clip type Android can coerce to text), or None.
fn android_clipboard_text(app: &AndroidApp) -> Result<Option<String>> {
    use jni::objects::{JString, JValue};
    with_activity(app, |env, activity| {
        let manager = clipboard_manager(env, activity)?;
        if manager.is_null() {
            return Ok(None);
        }
        let clip = env.call_method(&manager, "getPrimaryClip", "()Landroid/content/ClipData;", &[])?.l()?;
        if clip.is_null() || env.call_method(&clip, "getItemCount", "()I", &[])?.i()? < 1 {
            return Ok(None);
        }
        let item = env
            .call_method(&clip, "getItemAt", "(I)Landroid/content/ClipData$Item;", &[JValue::Int(0)])?
            .l()?;
        let text = env
            .call_method(&item, "coerceToText", "(Landroid/content/Context;)Ljava/lang/CharSequence;", &[
                JValue::Object(activity),
            ])?
            .l()?;
        if text.is_null() {
            return Ok(None);
        }
        let string = env.call_method(&text, "toString", "()Ljava/lang/String;", &[])?.l()?;
        let value: String = env.get_string(&JString::from(string))?.into();
        Ok(Some(value))
    })
}

fn set_android_clipboard_text(app: &AndroidApp, text: &str) -> Result<()> {
    use jni::objects::JValue;
    with_activity(app, |env, activity| {
        let manager = clipboard_manager(env, activity)?;
        if manager.is_null() {
            anyhow::bail!("no clipboard service");
        }
        let label = env.new_string("RSCode")?;
        let value = env.new_string(text)?;
        let clip = env
            .call_static_method(
                "android/content/ClipData",
                "newPlainText",
                "(Ljava/lang/CharSequence;Ljava/lang/CharSequence;)Landroid/content/ClipData;",
                &[JValue::Object(&label), JValue::Object(&value)],
            )?
            .l()?;
        env.call_method(&manager, "setPrimaryClip", "(Landroid/content/ClipData;)V", &[JValue::Object(&clip)])?;
        Ok(())
    })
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
            // The window already exists: android_main kept polling events while it prepared the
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
                self.poll_soft_ime();
                self.poll_keyboard_inset();
                self.maybe_request_frame();
                self.check_pending_soft_input();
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
        log::warn!("AndroidPlatform::open_url is not implemented (url: {url})");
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

    fn set_cursor_style(&self, _style: CursorStyle) {}

    fn hide_cursor_until_mouse_moves(&self) {}

    fn is_cursor_visible(&self) -> bool {
        false
    }

    fn should_auto_hide_scrollbars(&self) -> bool {
        true
    }

    fn read_from_clipboard(&self) -> Option<ClipboardItem> {
        match android_clipboard_text(&self.app) {
            Ok(text) => text.map(ClipboardItem::new_string),
            Err(error) => {
                log::warn!("clipboard read failed: {error:#}");
                None
            }
        }
    }

    fn write_to_clipboard(&self, item: ClipboardItem) {
        let Some(text) = item.text() else {
            return;
        };
        if let Err(error) = set_android_clipboard_text(&self.app, &text) {
            log::warn!("clipboard write failed: {error:#}");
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

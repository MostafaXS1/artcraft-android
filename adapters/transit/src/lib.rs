//! Builder-owned Android shell for Transit.
//!
//! ARTCRAFT_TRANSIT_SAF_BRIDGE_V1

use android_activity::AndroidApp;
use eframe::App as EframeApp;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Arc;
use transit_ui_studio::{Services, StudioApp};

mod system_fonts;
mod gpu_fallback;
mod mobile_text_bar;
mod touch_gestures;
mod saf;
mod mcp_http;

pub static CONTROL_TX: std::sync::Mutex<Option<std::sync::mpsc::Sender<transit_ui_studio::ControlRequest>>> = std::sync::Mutex::new(None);
pub static EGUI_CTX: std::sync::Mutex<Option<egui::Context>> = std::sync::Mutex::new(None);

const SAF_BRIDGE_MARKER: &str = "ARTCRAFT_TRANSIT_SAF_BRIDGE_V1";
const ANDROID_SHELL_MARKER: &str = "ARTCRAFT_TRANSIT_ANDROID_SHELL_V1";

static ALIVE: AtomicBool = AtomicBool::new(true);

fn migrate_dir_contents(src: &Path, dst: &Path) {
    if !src.is_dir() {
        return;
    }
    let _ = std::fs::create_dir_all(dst);
    if let Ok(entries) = std::fs::read_dir(src) {
        for entry in entries.flatten() {
            let src_path = entry.path();
            let file_name = entry.file_name();
            let dst_path = dst.join(file_name);
            if src_path.is_dir() {
                migrate_dir_contents(&src_path, &dst_path);
                let _ = std::fs::remove_dir(&src_path);
            } else if src_path.is_file() {
                if std::fs::rename(&src_path, &dst_path).is_err() {
                    if std::fs::copy(&src_path, &dst_path).is_ok() {
                        let _ = std::fs::remove_file(&src_path);
                    }
                }
            }
        }
    }
    let _ = std::fs::remove_dir(src);
}

fn resolve_media_dir(app: &AndroidApp) -> Option<PathBuf> {
    if let Some(path) = app.external_data_path() {
        let s = path.to_string_lossy();
        if s.contains("/Android/data/") {
            let replaced = s.replace("/Android/data/", "/Android/media/");
            let media_path = PathBuf::from(replaced);
            let _ = std::fs::create_dir_all(&media_path);
            if path.exists() && path != media_path {
                migrate_dir_contents(&path, &media_path);
            }
            return Some(media_path);
        }
        return Some(path);
    }
    app.internal_data_path()
}

#[allow(unused_unsafe)]
fn transit_prefs_dir() -> Option<std::path::PathBuf> {
    std::env::var_os("XDG_CONFIG_HOME").map(std::path::PathBuf::from)
}

/// The desktop app's `load_prefs`/`save_prefs` (apps/transit/src/main.rs + config.rs),
/// reimplemented against the same `ui.json` format: bounded read, the verified audio
/// choice preserved across saves, plugin window state not persisted, and an unchanged
/// file left untouched. Unlike the desktop decoder this does not recover individual
/// fields from a malformed file, and unknown future fields are not preserved on save.
fn transit_load_prefs(dir: &std::path::Path) -> Option<transit_ui_studio::UiState> {
    use std::io::Read as _;
    let mut file = std::fs::File::open(dir.join("ui.json")).ok()?;
    let mut bytes = Vec::new();
    file.take((4 << 20) + 1).read_to_end(&mut bytes).ok()?;
    if bytes.len() as u64 > (4 << 20) {
        return None;
    }
    serde_json::from_slice(&bytes).ok()
}

fn transit_save_prefs(dir: &std::path::Path, ui: &transit_ui_studio::UiState) -> bool {
    let mut saved = ui.clone();
    saved.audio = transit_load_prefs(dir).map(|previous| previous.audio).unwrap_or_default();
    saved.plugin_windows.clear();
    let new_value = match serde_json::to_value(&saved) {
        Ok(value) => value,
        Err(error) => {
            log::warn!("Transit preferences could not be serialised: {error}");
            return false;
        }
    };
    let path = dir.join("ui.json");
    if let Ok(existing) = std::fs::read(&path) {
        if serde_json::from_slice::<serde_json::Value>(&existing).ok().as_ref() == Some(&new_value) {
            return true;
        }
    }
    let bytes = match serde_json::to_vec_pretty(&new_value) {
        Ok(bytes) => bytes,
        Err(error) => {
            log::warn!("Transit preferences could not be serialised: {error}");
            return false;
        }
    };
    if bytes.len() as u64 > (4 << 20) {
        log::warn!("Transit preferences exceed the 4 MiB limit");
        return false;
    }
    let nonce = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0);
    let temporary = path.with_extension(format!("json.{}.{}.tmp", std::process::id(), nonce));
    let written = (|| -> std::io::Result<()> {
        std::fs::create_dir_all(dir)?;
        std::fs::write(&temporary, &bytes)?;
        std::fs::rename(&temporary, &path)
    })();
    if let Err(error) = written {
        let _ = std::fs::remove_file(&temporary);
        log::warn!("Transit preferences could not be saved: {error}");
        return false;
    }
    true
}

fn install_persist_env(app: &AndroidApp) -> Option<PathBuf> {
    let base = resolve_media_dir(app)?;
    let config = base.join("config");
    let cache = base.join("cache");
    let _ = std::fs::create_dir_all(&config);
    let _ = std::fs::create_dir_all(&cache);
    unsafe {
        std::env::set_var("HOME", &base);
        std::env::set_var("APPDATA", &config);
        std::env::set_var("XDG_DATA_HOME", &config);
        std::env::set_var("XDG_CONFIG_HOME", &config);
        std::env::set_var("XDG_CACHE_HOME", &cache);
    }
    Some(base)
}

fn ensure_screen_rect(app: &AndroidApp, ctx: &egui::Context, raw: &mut egui::RawInput) {
    const UNSET: f32 = 4096.0;
    let usable = raw
        .screen_rect
        .is_some_and(|r| r.width() > 0.0 && r.height() > 0.0 && r.width() < UNSET && r.height() < UNSET);
    if usable {
        return;
    }
    let (width, height) = if let Some(window) = app.native_window() {
        let (w, h) = (window.width(), window.height());
        if w > 0 && h > 0 {
            (w as f32, h as f32)
        } else {
            (1920.0, 1200.0)
        }
    } else {
        (1920.0, 1200.0)
    };
    let ppp = ctx.pixels_per_point().max(0.1);
    raw.screen_rect = Some(egui::Rect::from_min_size(
        egui::Pos2::ZERO,
        egui::vec2(width / ppp, height / ppp),
    ));
}

fn apply_android_modifiers(state: &mut egui::Modifiers, raw: &mut egui::RawInput) {
    let mut kept: Vec<egui::Event> = Vec::with_capacity(raw.events.len());
    for mut event in raw.events.drain(..) {
        match &mut event {
            egui::Event::ModifiersChanged(m) => {
                state.shift = m.shift;
                state.ctrl = m.ctrl;
                state.alt = m.alt;
                state.mac_cmd = m.mac_cmd;
                state.command = m.command || m.ctrl;
                kept.push(event);
            }
            egui::Event::Key {
                key,
                physical_key,
                pressed,
                modifiers,
                ..
            } => {
                let tracked = physical_key.unwrap_or(*key);
                match tracked {
                    egui::Key::ShiftLeft | egui::Key::ShiftRight => state.shift = *pressed,
                    egui::Key::ControlLeft | egui::Key::ControlRight => state.ctrl = *pressed,
                    egui::Key::AltLeft | egui::Key::AltRight => state.alt = *pressed,
                    _ => {}
                }
                state.mac_cmd = false;
                state.command = state.ctrl;
                if matches!(*key, egui::Key::Backspace | egui::Key::Delete) {
                    *modifiers = egui::Modifiers::default();
                } else {
                    modifiers.shift |= state.shift;
                    modifiers.ctrl |= state.ctrl;
                    modifiers.alt |= state.alt;
                    modifiers.command |= state.command;
                }
                kept.push(event);
            }
            egui::Event::PointerButton { modifiers, .. } => {
                modifiers.shift |= state.shift;
                modifiers.ctrl |= state.ctrl;
                modifiers.alt |= state.alt;
                modifiers.command |= state.command;
                kept.push(event);
            }
            egui::Event::MouseWheel { modifiers, .. } => {
                modifiers.shift |= state.shift;
                modifiers.ctrl |= state.ctrl;
                modifiers.alt |= state.alt;
                modifiers.command |= state.command;
                kept.push(event);
            }
            egui::Event::Text(_) if state.ctrl || state.command || state.mac_cmd => {}
            egui::Event::WindowFocused(false) => {
                *state = egui::Modifiers::default();
                kept.push(event);
            }
            _ => kept.push(event),
        }
    }
    raw.events = kept;
}

#[derive(Default)]
pub struct SafState {
    next_id: AtomicU64,
    mirror: saf::SaveMirror,
}

impl SafState {
    fn next_id(&self) -> u64 {
        self.next_id.fetch_add(1, Ordering::Relaxed).wrapping_add(1)
    }
}

fn saf_poll(bridge: &saf::Bridge, state: &SafState) -> bool {
    for _ in 0..16 {
        let raw = match bridge.poll() {
            Ok(Some(raw)) => raw,
            Ok(None) => break,
            Err(error) => {
                log::error!("Could not poll Android file picker: {error}");
                break;
            }
        };
        let value: serde_json::Value = match serde_json::from_str(&raw) {
            Ok(v) => v,
            Err(_) => continue,
        };
        let Some(id) = value.get("id").and_then(serde_json::Value::as_u64) else { continue };
        let status = value.get("status").and_then(serde_json::Value::as_str).unwrap_or("error");
        let paths: Option<Vec<PathBuf>> = if status == "ok" {
            Some(saf::picker_paths(&value).into_iter().map(PathBuf::from).collect())
        } else {
            None
        };
        if let Some(ref paths) = paths {
            for path in paths {
                state.mirror.track(id, &path.to_string_lossy());
            }
        }
        rfd::artcraft_saf::deliver(id, paths);
    }
    state.mirror.sync(bridge)
}

fn install_saf_launcher(bridge: saf::Bridge, state: Arc<SafState>) {
    let launcher_bridge = bridge.clone_ref();
    rfd::artcraft_saf::install(Arc::new(move |id, kind| {
        match kind {
            rfd::artcraft_saf::Kind::Open { multiple } => {
                launcher_bridge.request_open(id, multiple).ok();
            }
            rfd::artcraft_saf::Kind::Save(ref name) => {
                launcher_bridge.request_save(id, name).ok();
            }
            rfd::artcraft_saf::Kind::Folder => {
                launcher_bridge.request_folder(id).ok();
            }
        }
    }));

    let blocking_bridge = bridge.clone_ref();
    let blocking_state = Arc::clone(&state);
    rfd::artcraft_saf::install_blocking(Arc::new(move |kind| {
        let id = blocking_state.next_id();
        let answer = match kind {
            rfd::artcraft_saf::Kind::Open { multiple } => {
                let answer = blocking_bridge.pick_open_blocking(id, multiple, saf::PICK_TIMEOUT);
                if let Ok(saf::PickAnswer::Paths(ref paths)) = answer {
                    for path in paths {
                        blocking_state.mirror.track(id, path);
                    }
                }
                answer
            }
            rfd::artcraft_saf::Kind::Save(ref name) => {
                let answer = blocking_bridge.pick_blocking(id, Some(name), saf::PICK_TIMEOUT);
                if let Ok(saf::PickAnswer::Paths(ref paths)) = answer {
                    if let Some(path) = paths.first() {
                        blocking_state.mirror.track(id, path);
                    }
                }
                answer
            }
            rfd::artcraft_saf::Kind::Folder => blocking_bridge.pick_folder_blocking(id, saf::PICK_TIMEOUT),
        };
        match answer {
            Ok(saf::PickAnswer::Paths(paths)) => Some(paths.into_iter().map(PathBuf::from).collect()),
            Ok(saf::PickAnswer::Cancelled) => None,
            Err(error) => {
                log::error!("Transit Android file picker: {error}");
                None
            }
        }
    }));
}

fn watch_incoming(bridge: &saf::Bridge, ctx: &egui::Context) {
    static WATCHER: std::sync::OnceLock<()> = std::sync::OnceLock::new();
    if WATCHER.set(()).is_err() {
        return;
    }
    let bridge = bridge.clone_ref();
    let ctx = ctx.clone();
    std::thread::spawn(move || loop {
        std::thread::sleep(std::time::Duration::from_millis(200));
        if !ALIVE.load(Ordering::Relaxed) {
            break;
        }
        match bridge.intent_pending() {
            Ok(pending) if pending > 0 => ctx.request_repaint(),
            Ok(_) => {}
            Err(_) => break,
        }
    });
}

fn drain_incoming(bridge: &saf::Bridge, state: &SafState, warmup: &mut i64) {
    if *warmup > 0 {
        *warmup -= 1;
        return;
    }
    if *warmup < 0 {
        return;
    }
    for _ in 0..16 {
        match bridge.intent_poll() {
            Ok(Some(path)) => {
                log::info!("Transit received file: {path}");
                state.mirror.track(0, &path);
            }
            Ok(None) => break,
            Err(_) => {
                *warmup = -1;
                break;
            }
        }
    }
}

struct TransitAndroidApp {
    inner: StudioApp,
    app: AndroidApp,
    bridge: saf::Bridge,
    state: Arc<SafState>,
    modifiers: egui::Modifiers,
    intent_warmup: i64,
    _mcp: Option<mcp_http::Endpoint>,
    prefs_last_save: std::time::Instant,
}

impl Drop for TransitAndroidApp {
    fn drop(&mut self) {
        ALIVE.store(false, Ordering::Relaxed);
    }
}

impl EframeApp for TransitAndroidApp {
    fn logic(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        if let Ok(mut g) = EGUI_CTX.lock() {
            *g = Some(ctx.clone());
        }
        if saf_poll(&self.bridge, &self.state) {
            ctx.request_repaint_after(std::time::Duration::from_millis(220));
        }
        watch_incoming(&self.bridge, ctx);
        drain_incoming(&self.bridge, &self.state, &mut self.intent_warmup);
        self.inner.logic(ctx);
        if self.prefs_last_save.elapsed() >= std::time::Duration::from_secs(2) {
            self.prefs_last_save = std::time::Instant::now();
            if let Some(dir) = transit_prefs_dir() {
                transit_save_prefs(&dir, &self.inner.ui);
            }
        }
    }

    fn raw_input_hook(&mut self, ctx: &egui::Context, raw_input: &mut egui::RawInput) {
        mobile_text_bar::process_raw_input(ctx, raw_input);
        touch_gestures::process_raw_input(ctx, raw_input);
        ensure_screen_rect(&self.app, ctx, raw_input);
        apply_android_modifiers(&mut self.modifiers, raw_input);
        self.inner.raw_input_hook(raw_input);
    }

    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        gpu_fallback::mark_ok();
        system_fonts::install_system_fonts(ui.ctx());
        self.inner.ui(ui);
        mobile_text_bar::show_text_bar(ui.ctx());
    }

    fn on_exit(&mut self) {
        self.state.mirror.flush(&self.bridge);
        if let Some(dir) = transit_prefs_dir() {
            transit_save_prefs(&dir, &self.inner.ui);
        }
        self.inner.shut_down();
    }
}


fn device_is_high_density(app: &AndroidApp) -> Option<bool> {
    use jni::{jni_sig, jni_str, JavaVM, objects::JObject};
    let jvm = unsafe { JavaVM::from_raw(app.vm_as_ptr() as *mut _) };
    let activity_raw = app.activity_as_ptr() as jni::sys::jobject;
    let result = jvm.attach_current_thread(|env| -> jni::errors::Result<bool> {
        let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
        Ok(env
            .call_method(&*activity, jni_str!("isHighDensityDevice"), jni_sig!("()Z"), &[])?
            .z()?)
    });
    match result {
        Ok(is_dense) => Some(is_dense),
        Err(error) => {
            log::warn!("Could not determine screen density: {error}");
            None
        }
    }
}

#[cfg(target_os = "android")]
#[unsafe(no_mangle)]
fn android_main(android_app: AndroidApp) {
    #[allow(unused_unsafe)]
    unsafe {
        std::env::set_var("RUST_BACKTRACE", "1");
        if let Some(path) = android_app.internal_data_path().or_else(|| android_app.external_data_path()) {
            let tmp = path.join("tmp");
            let _ = std::fs::create_dir_all(&tmp);
            std::env::set_var("TMPDIR", &tmp);
        }
    }
    std::panic::set_hook(Box::new(|info| {
        log::error!("Transit panic: {info}");
    }));

    android_logger::init_once(
        android_logger::Config::default()
            .with_max_level(log::LevelFilter::Info)
            .with_tag("com.artcraft.transit"),
    );
    log::info!("{SAF_BRIDGE_MARKER} ready ({ANDROID_SHELL_MARKER})");

    egui_winit::android_activity::set_activity(android_app.activity_as_ptr());
    egui_winit::android_activity::set_vm(android_app.vm_as_ptr());
    let config_dir = install_persist_env(&android_app);
    system_fonts::install_font_env(&android_app);
    let gpu_state_dir = android_app.internal_data_path().or_else(|| android_app.external_data_path()).unwrap_or_else(|| std::path::PathBuf::from("."));

    let bridge = saf::Bridge::new(&android_app);
    bridge.request_storage_permission();
    let state = Arc::new(SafState::default());
    install_saf_launcher(bridge.clone_ref(), Arc::clone(&state));

    let mut native = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_title("Transit")
            .with_drag_and_drop(true),
        renderer: eframe::Renderer::Wgpu,
        android_app: Some(android_app.clone()),
        ..Default::default()
    };
    native.wgpu_options.surface.desired_maximum_frame_latency = Some(2);
    let gpu_guard = gpu_fallback::configure_wgpu(&mut native, &gpu_state_dir);
    if let eframe::egui_wgpu::WgpuSetup::CreateNew(create) = &mut native.wgpu_options.wgpu_setup {
        create.instance_descriptor.flags = eframe::wgpu::InstanceFlags::empty();
        create.power_preference = eframe::wgpu::PowerPreference::HighPerformance;
        create.device_descriptor = std::sync::Arc::new(|adapter: &eframe::wgpu::Adapter| {
            let supported = adapter.limits();
            let base = if adapter.get_info().backend == eframe::wgpu::Backend::Gl {
                eframe::wgpu::Limits::downlevel_webgl2_defaults()
            } else {
                eframe::wgpu::Limits::default()
            };
            let base = base.or_worse_values_from(&supported);
            eframe::wgpu::DeviceDescriptor {
                label: Some("wgpu device"),
                required_limits: eframe::wgpu::Limits {
                    max_texture_dimension_2d: supported.max_texture_dimension_2d.min(8192),
                    max_buffer_size: supported.max_buffer_size,
                    ..base
                },
                ..Default::default()
            }
        });
    }

    let open_bridge = bridge.clone_ref();
    let open_state = Arc::clone(&state);
    let save_bridge = bridge.clone_ref();
    let save_state = Arc::clone(&state);

    let services = Services {
        pick_open: Some(Box::new(move |_purpose: &str, _folder: Option<&Path>| {
            let id = open_state.next_id();
            match open_bridge.pick_blocking(id, None, saf::PICK_TIMEOUT) {
                Ok(saf::PickAnswer::Paths(paths)) => {
                    let path = paths.into_iter().next();
                    if let Some(path) = &path {
                        open_state.mirror.track(id, path);
                    }
                    path
                }
                _ => None,
            }
        })),
        pick_save: Some(Box::new(move |name: &str| {
            let id = save_state.next_id();
            match save_bridge.pick_blocking(id, Some(name), saf::PICK_TIMEOUT) {
                Ok(saf::PickAnswer::Paths(paths)) => {
                    let path = paths.into_iter().next();
                    if let Some(path) = &path {
                        save_state.mirror.track(id, path);
                    }
                    path
                }
                _ => None,
            }
        })),
        confirm: None,
        config_dir,
        open_audio: None,
        update_check: None,
        update_off_by_env: true,
        log: None,
    };

    let app_bridge = bridge.clone_ref();
    let result = eframe::run_native(
        "Transit",
        native,
        Box::new(move |cc| {
            if device_is_high_density(app_bridge.android_app()) == Some(true) {
                cc.egui_ctx.set_zoom_factor(0.75);
            }
            if let Ok(mut g) = EGUI_CTX.lock() { *g = Some(cc.egui_ctx.clone()); }
            let (control_tx, control_rx) = std::sync::mpsc::channel();
            if let Ok(mut g) = CONTROL_TX.lock() { *g = Some(control_tx); }
            let mut app = StudioApp::new(transit_engine::Engine::default(), None, services).with_control(control_rx);
            if let Some(dir) = transit_prefs_dir() {
                if let Some(ui) = transit_load_prefs(&dir) {
                    app.ui = ui;
                }
                app.autosave_dir = Some(dir.join("Autosave"));
                app.leftovers = app.autosave_dir.as_deref().map(transit_engine::autosave::leftovers).unwrap_or_default();
                app.apply_middle_c();
                transit_ui_studio::plugin_scan::start(&app.ui.plugin_dirs, Some(&dir), std::env::current_exe().ok());
            }
            let _mcp = mcp_http::start_mcp_service(
                "Transit".to_string(),
                "0.6.2".to_string(),
                Arc::new(|| ALIVE.load(Ordering::Relaxed)),
                resolve_media_dir(app_bridge.android_app()),
            );
            Ok(Box::new(TransitAndroidApp {
                inner: app,
                app: app_bridge.android_app().clone(),
                state: Arc::clone(&state),
                modifiers: egui::Modifiers::default(),
                intent_warmup: 2,
                bridge: app_bridge.clone_ref(),
                _mcp,
                prefs_last_save: std::time::Instant::now(),
            }))
        }),
    );
    if let Err(error) = result {
        log::error!("Transit Android exited with error: {error}");
        gpu_guard.record_error();
    }
}

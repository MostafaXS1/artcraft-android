//! Builder-owned Android shell for rustyteX.

use android_activity::AndroidApp;
use eframe::App as _;
use rustytex::{load_config, App as RustyTexApp};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Arc;

mod mcp_http;
mod mobile_text_bar;
mod saf;
mod system_fonts;
mod tectonic_proxy;
mod touch_gestures;

const SAF_BRIDGE_MARKER: &str = "ARTCRAFT_RUSTYTEX_SAF_BRIDGE_V1";
const ANDROID_SHELL_MARKER: &str = "ARTCRAFT_RUSTYTEX_ANDROID_SHELL_V1";
const TECTONIC_BUNDLE_NAME: &str = "librustytex_tectonic.so";

static ALIVE: AtomicBool = AtomicBool::new(true);

/// Locate the bundled static musl Tectonic executable next to our native library.
fn bundled_tectonic() -> Option<PathBuf> {
    let maps = std::fs::read_to_string("/proc/self/maps").ok()?;
    let library = maps.lines().find_map(|line| {
        let path = line.split_whitespace().last()?;
        (path.ends_with(".so") && path.contains("/lib/")).then(|| PathBuf::from(path))
    })?;
    let program = library.parent()?.join(TECTONIC_BUNDLE_NAME);
    program.is_file().then_some(program)
}

/// Point rustyteX at the bundled Tectonic engine and the localhost HTTPS range proxy.
fn install_tectonic_env() -> Option<tectonic_proxy::Proxy> {
    let Some(program) = bundled_tectonic() else {
        log::warn!("rustyteX: no bundled Tectonic binary next to the native library");
        return None;
    };
    let proxy = match tectonic_proxy::start() {
        Ok(p) => p,
        Err(err) => {
            log::error!("rustyteX: failed to start Tectonic range proxy: {err}");
            return None;
        }
    };
    log::info!(
        "rustyteX: bundled Tectonic at {} (bundle proxy {})",
        program.display(),
        proxy.bundle_url()
    );
    unsafe {
        std::env::set_var("RUSTYTEX_TECTONIC", &program);
        std::env::set_var("RUSTYTEX_TECTONIC_BUNDLE", proxy.bundle_url());
        std::env::set_var("TEXBIN", program.parent().unwrap_or_else(|| Path::new(".")));
    }
    Some(proxy)
}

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

#[allow(unused_unsafe)]
fn install_persist_env(app: &AndroidApp) -> Option<PathBuf> {
    let base = if let Some(path) = app.external_data_path() {
        let s = path.to_string_lossy();
        if s.contains("/Android/data/") {
            let replaced = s.replace("/Android/data/", "/Android/media/");
            let media_path = PathBuf::from(replaced);
            let _ = std::fs::create_dir_all(&media_path);
            if path.exists() && path != media_path {
                migrate_dir_contents(&path, &media_path);
            }
            media_path
        } else {
            path
        }
    } else if let Some(path) = app.internal_data_path() {
        path
    } else {
        return None;
    };
    let config = base.join("config");
    let cache = base.join("cache");
    let docs = base.join("Documents");
    let _ = std::fs::create_dir_all(&config);
    let _ = std::fs::create_dir_all(&cache);
    let _ = std::fs::create_dir_all(&docs);
    unsafe {
        std::env::set_var("HOME", &base);
        std::env::set_var("XDG_CONFIG_HOME", &config);
        std::env::set_var("XDG_CACHE_HOME", &cache);
        std::env::set_var("XDG_DATA_HOME", &base);
    }
    log::info!("settings directory: {}", config.display());
    Some(config)
}

fn apply_immersive_fullscreen(app: &AndroidApp) {
    let app_clone = app.clone();
    app.run_on_java_main_thread(Box::new(move || {
        let jvm = unsafe { jni::JavaVM::from_raw(app_clone.vm_as_ptr() as *mut _) };
        let result = jvm.attach_current_thread(|env| -> jni::errors::Result<()> {
            let activity_raw = app_clone.activity_as_ptr() as jni::sys::jobject;
            let activity = unsafe { env.as_cast_raw::<jni::objects::JObject>(&activity_raw)? };
            let window = env
                .call_method(
                    &*activity,
                    jni::jni_str!("getWindow"),
                    jni::jni_sig!("()Landroid/view/Window;"),
                    &[],
                )?
                .l()?;
            if window.is_null() {
                return Ok(());
            }
            let decor = env
                .call_method(
                    &window,
                    jni::jni_str!("getDecorView"),
                    jni::jni_sig!("()Landroid/view/View;"),
                    &[],
                )?
                .l()?;
            if decor.is_null() {
                return Ok(());
            }
            const IMMERSIVE: i32 =
                0x0000_0100 | 0x0000_0002 | 0x0000_0004 | 0x0000_0200 | 0x0000_0400 | 0x0000_1000;
            const LIGHT_ICON_FLAGS: i32 = 0x2000 | 0x0010;
            let visibility = env
                .call_method(
                    &decor,
                    jni::jni_str!("getSystemUiVisibility"),
                    jni::jni_sig!("()I"),
                    &[],
                )?
                .i()?;
            env.call_method(
                &decor,
                jni::jni_str!("setSystemUiVisibility"),
                jni::jni_sig!("(I)V"),
                &[jni::objects::JValue::Int(
                    (visibility & LIGHT_ICON_FLAGS) | IMMERSIVE,
                )],
            )?;
            Ok(())
        });
        if let Err(e) = result {
            log::warn!("apply_immersive_fullscreen failed: {e}");
        }
    }));
}

#[derive(Default)]
struct SafState {
    next_id: AtomicU64,
    mirror: saf::SaveMirror,
}

impl SafState {
    fn next_id(&self) -> u64 {
        self.next_id.fetch_add(1, Ordering::Relaxed).wrapping_add(1)
    }
}

/// Route rustyteX's `rfd::FileDialog` calls (open folder, import ZIP, save/export)
/// through the system SAF pickers via the generated Activity.
fn install_saf_launcher(bridge: saf::Bridge, state: Arc<SafState>) {
    let picker_bridge = bridge.clone_ref();
    let picker_state = Arc::clone(&state);
    rfd::artcraft_saf::install_blocking(Arc::new(move |kind| {
        let id = picker_state.next_id();
        let answer = match kind {
            rfd::artcraft_saf::Kind::Open { multiple } => {
                let answer = picker_bridge.pick_open_blocking(id, multiple, saf::PICK_TIMEOUT);
                if let Ok(saf::PickAnswer::Paths(ref paths)) = answer {
                    for path in paths {
                        picker_state.mirror.track(id, path);
                    }
                }
                answer
            }
            rfd::artcraft_saf::Kind::Save(ref name) => {
                let answer = picker_bridge.pick_blocking(id, Some(name), saf::PICK_TIMEOUT);
                if let Ok(saf::PickAnswer::Paths(ref paths)) = answer {
                    if let Some(path) = paths.first() {
                        picker_state.mirror.track(id, path);
                    }
                }
                answer
            }
            rfd::artcraft_saf::Kind::Folder => {
                picker_bridge.pick_folder_blocking(id, saf::PICK_TIMEOUT)
            }
        };
        match answer {
            Ok(saf::PickAnswer::Paths(paths)) => {
                Some(paths.into_iter().map(PathBuf::from).collect())
            }
            Ok(saf::PickAnswer::Cancelled) => None,
            Err(error) => {
                log::error!("rustyteX Android file picker: {error}");
                None
            }
        }
    }));
}

struct RustyTeXAndroidApp {
    inner: RustyTexApp,
    bridge: saf::Bridge,
    state: Arc<SafState>,
    _mcp: Option<mcp_http::Endpoint>,
}

impl eframe::App for RustyTeXAndroidApp {
    fn logic(&mut self, ctx: &egui::Context, frame: &mut eframe::Frame) {
        system_fonts::install_system_fonts(ctx);
        if self.state.mirror.sync(&self.bridge) {
            ctx.request_repaint_after(std::time::Duration::from_millis(220));
        }
        self.inner.logic(ctx, frame);
    }

    fn raw_input_hook(&mut self, ctx: &egui::Context, raw_input: &mut egui::RawInput) {
        touch_gestures::process_raw_input(ctx, raw_input);
        mobile_text_bar::process_raw_input(ctx, raw_input);
    }

    fn ui(&mut self, ui: &mut egui::Ui, frame: &mut eframe::Frame) {
        self.inner.ui(ui, frame);
        mobile_text_bar::show_text_bar(ui.ctx());
    }

    fn on_exit(&mut self, gl: Option<&eframe::glow::Context>) {
        self.inner.on_exit(gl);
    }
}

fn device_is_high_density(app: &AndroidApp) -> Option<bool> {
    use jni::{jni_sig, jni_str, objects::JObject, JavaVM};
    let jvm = unsafe { JavaVM::from_raw(app.vm_as_ptr() as *mut _) };
    let activity_raw = app.activity_as_ptr() as jni::sys::jobject;
    let result = jvm.attach_current_thread(|env| -> jni::errors::Result<bool> {
        let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
        Ok(env
            .call_method(
                &*activity,
                jni_str!("isHighDensityDevice"),
                jni_sig!("()Z"),
                &[],
            )?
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
        if let Some(path) = android_app
            .internal_data_path()
            .or_else(|| android_app.external_data_path())
        {
            let tmp = path.join("tmp");
            let _ = std::fs::create_dir_all(&tmp);
            std::env::set_var("TMPDIR", &tmp);
        }
    }
    std::panic::set_hook(Box::new(|info| {
        log::error!("rustyteX panic: {info}");
    }));

    android_logger::init_once(
        android_logger::Config::default()
            .with_max_level(log::LevelFilter::Info)
            .with_tag("com.anything.rustytex"),
    );
    log::info!("{SAF_BRIDGE_MARKER} ready ({ANDROID_SHELL_MARKER})");

    install_persist_env(&android_app);
    system_fonts::install_font_env(&android_app);
    let _tectonic_proxy = install_tectonic_env();
    apply_immersive_fullscreen(&android_app);

    let bridge = saf::Bridge::new(&android_app);
    bridge.request_storage_permission();
    let state = Arc::new(SafState::default());
    install_saf_launcher(bridge.clone_ref(), Arc::clone(&state));

    let native = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default().with_title("rustyteX"),
        renderer: eframe::Renderer::Glow,
        android_app: Some(android_app.clone()),
        ..Default::default()
    };

    let app_bridge = bridge.clone_ref();
    let app_state = Arc::clone(&state);
    let result = eframe::run_native(
        "rustyteX",
        native,
        Box::new(move |cc| {
            if device_is_high_density(app_bridge.android_app()) == Some(true) {
                cc.egui_ctx.set_zoom_factor(0.75);
            }
            let cfg = load_config();
            rustytex::lang::choose(&cfg.language);
            let inner = RustyTexApp::new(&cc.egui_ctx, cfg, None);
            let _mcp = mcp_http::start_mcp_service(
                "rustyteX".to_string(),
                "3.1.3".to_string(),
                Arc::new(|| ALIVE.load(Ordering::Relaxed)),
                app_bridge.android_app().external_data_path().map(|p| {
                    PathBuf::from(p.to_string_lossy().replace("/Android/data/", "/Android/media/"))
                }),
            );
            Ok(Box::new(RustyTeXAndroidApp {
                inner,
                bridge: app_bridge,
                state: app_state,
                _mcp,
            }))
        }),
    );
    if let Err(error) = result {
        log::error!("rustyteX Android exited with error: {error}");
    }
}

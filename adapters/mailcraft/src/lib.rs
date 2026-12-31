//! Builder-owned Android shell for MailCraft (ArtCraft Android suite).
//!
//! ARTCRAFT_MAILCRAFT_ANDROID_SHELL_V1
//!
//! The shell sets up app-private storage for the mailbox and its caches, Android logging,
//! the system clipboard/fonts, and the Storage Access Framework bridge that backs MailCraft's
//! file dialogs (open/save/folder). The real UI runs inside the upstream crate's `android_main`
//! entry point (`src/android_entry.rs`, injected by the adapter).
#![cfg(target_os = "android")]

use android_activity::AndroidApp;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;

mod saf;
mod system_fonts;

const SAF_BRIDGE_MARKER: &str = "ARTCRAFT_MAILCRAFT_SAF_BRIDGE_V1";
const ANDROID_SHELL_MARKER: &str = "ARTCRAFT_MAILCRAFT_ANDROID_SHELL_V1";
const ARTIFACT_TAG: &str = "com.artcraft.mailcraft";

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

/// Hand file-picker answers from the Activity back to rfd, and mirror writes to staged files
/// into the document the Save picker chose.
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

/// Hand documents opened through Android intents (ACTION_VIEW / ACTION_SEND) to MailCraft's
/// `open_from_system` on the UI thread. The Activity stages them in `files/media` first.
fn intents_poll(bridge: &saf::Bridge) -> bool {
    let mut opened = false;
    for _ in 0..16 {
        match bridge.intent_poll() {
            Ok(Some(path)) => {
                log::info!("MailCraft Android intent document: {path}");
                mailcraft::push_incoming(&path);
                opened = true;
            }
            Ok(None) => break,
            Err(error) => {
                log::error!("Could not poll Android incoming document: {error}");
                break;
            }
        }
    }
    opened
}

fn install_saf_launcher(bridge: saf::Bridge, state: Arc<SafState>) {
    let launcher_bridge = bridge.clone_ref();
    rfd::artcraft_saf::install(Arc::new(move |id, kind| {
        match kind {
            rfd::artcraft_saf::Kind::Open { multiple } => {
                if let Err(error) = launcher_bridge.request_open(id, multiple) {
                    log::error!("MailCraft Android file picker (open): {error}");
                }
            }
            rfd::artcraft_saf::Kind::Save(ref name) => {
                if let Err(error) = launcher_bridge.request_save(id, name) {
                    log::error!("MailCraft Android file picker (save): {error}");
                }
            }
            rfd::artcraft_saf::Kind::Folder => {
                if let Err(error) = launcher_bridge.request_folder(id) {
                    log::error!("MailCraft Android file picker (folder): {error}");
                }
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
                        log::info!("MailCraft Android file picker: save {name:?} -> {path:?}");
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
                log::error!("MailCraft Android file picker: {error}");
                None
            }
        }
    }));
}

/// Point MailCraft's settings, cache and temporary files at the app's private external
/// directory (no storage permission needed; readable with `run-as` on debug builds only).
#[allow(unused_unsafe)]
fn install_persist_env(app: &AndroidApp) -> PathBuf {
    let base = app
        .external_data_path()
        .or_else(|| app.internal_data_path())
        .unwrap_or_else(|| PathBuf::from("/data/local/tmp"));
    let config = base.join("config");
    let cache = base.join("cache");
    let data = base.join("data");
    let tmp = base.join("tmp");
    for dir in [&config, &cache, &data, &tmp] {
        let _ = std::fs::create_dir_all(dir);
    }
    unsafe {
        std::env::set_var("HOME", &base);
        std::env::set_var("XDG_CONFIG_HOME", &config);
        std::env::set_var("XDG_CACHE_HOME", &cache);
        std::env::set_var("XDG_DATA_HOME", &data);
        std::env::set_var("TMPDIR", &tmp);
        std::env::set_var("RUST_BACKTRACE", "1");
    }
    base
}

#[cfg(target_os = "android")]
#[unsafe(no_mangle)]
fn android_main(android_app: AndroidApp) {
    std::panic::set_hook(Box::new(|info| {
        log::error!("MailCraft Android panic: {info}");
    }));
    android_logger::init_once(
        android_logger::Config::default()
            .with_max_level(log::LevelFilter::Info)
            .with_tag(ARTIFACT_TAG),
    );
    log::info!("{SAF_BRIDGE_MARKER} ready ({ANDROID_SHELL_MARKER})");
    let base = install_persist_env(&android_app);
    log::info!("MailCraft Android data dir: {}", base.display());

    egui_winit::android_activity::set_activity(android_app.activity_as_ptr());
    egui_winit::android_activity::set_vm(android_app.vm_as_ptr());

    // HOME / XDG_DATA_HOME are pointed at internal storage so the font symlinks can be made.
    system_fonts::install_font_env(&android_app);

    let bridge = saf::Bridge::new(&android_app);
    let state = Arc::new(SafState::default());
    install_saf_launcher(bridge.clone_ref(), Arc::clone(&state));

    let poll_bridge = bridge.clone_ref();
    let poll_state = Arc::clone(&state);
    let _ = std::thread::Builder::new().name("mailcraft-saf".into()).spawn(move || loop {
        std::thread::sleep(std::time::Duration::from_millis(180));
        let _ = saf_poll(&poll_bridge, &poll_state);
        let _ = intents_poll(&poll_bridge);
    });

    let on_created: Box<dyn FnOnce(egui::Context) + Send> = Box::new(|ctx| {
        // egui panics when fonts are queried before the first `Context::run()` ("No fonts
        // available until first call to Context::run()"), so the system-font fallback can only
        // be installed once the window has produced a frame. The font thread waits briefly,
        // installs the fallback, requests a repaint, and then keeps the links refreshed.
        let font_ctx = ctx.clone();
        let _ = std::thread::Builder::new().name("mailcraft-fonts".into()).spawn(move || {
            std::thread::sleep(std::time::Duration::from_millis(700));
            loop {
                system_fonts::install_system_fonts(&font_ctx);
                font_ctx.request_repaint();
                std::thread::sleep(std::time::Duration::from_secs(3));
            }
        });
    });
    mailcraft::android_main(android_app, on_created);
}

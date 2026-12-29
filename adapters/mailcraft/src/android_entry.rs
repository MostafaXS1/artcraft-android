//! Android entry point for MailCraft, compiled as a module of the `mailcraft` crate by the
//! ArtCraft Android builder (see `adapters/mailcraft/prepare.sh`).
//!
//! This mirrors the desktop `main()`'s eframe creator, without the desktop-only pieces
//! (control server, tray, macOS menu bar, monitor rescue). The desktop binary keeps using
//! `main.rs` unchanged; this module only exists on Android.

use super::*;

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, OnceLock};

/// Set by [`raw_input_hook`] when the Android Back key arrives; consumed by [`after_ui`].
static BACK_PENDING: AtomicBool = AtomicBool::new(false);
/// Files handed to the app by Android intents (ACTION_VIEW / ACTION_SEND), staged in `files/media`.
static INCOMING: Mutex<Vec<String>> = Mutex::new(Vec::new());
/// The UI context, so the intent thread can wake a running app.
static UI_CONTEXT: OnceLock<egui::Context> = OnceLock::new();

/// Queue a staged document path for `MailApp::open_from_system` on the UI thread.
pub fn push_incoming(what: &str) {
    if let Ok(mut queue) = INCOMING.lock() {
        queue.push(what.to_string());
    }
    if let Some(ctx) = UI_CONTEXT.get() {
        ctx.request_repaint();
    }
}

/// System Back arrives from winit as `BrowserBack`. Present it to the app as Escape and
/// remember it, so an unconsumed Back can close the window (MailCraft's own quit guard then
/// saves or asks). A mouse right-click is translated back into a Secondary pointer button by
/// the vendored winit, and a Back the on-screen keyboard generates only dismisses the keyboard
/// there too, so neither reaches this hook as `BrowserBack`.
pub fn raw_input_hook(raw: &mut egui::RawInput) {
    let mut pressed_any = false;
    for event in &mut raw.events {
        if let egui::Event::Key { key, pressed, .. } = event {
            if *key == egui::Key::BrowserBack {
                *key = egui::Key::Escape;
                if *pressed {
                    pressed_any = true;
                }
            }
        }
    }
    if pressed_any {
        BACK_PENDING.store(true, Ordering::Release);
    }
}

/// After the app's UI has run: if Back was not consumed, request a normal window close so
/// eframe and `android_main` unwind and the Activity finishes (mailcraft's `quit::decide`
/// keeps the window open while drafts are unsaved and shows its own leave dialog).
pub fn after_ui(ctx: &egui::Context) {
    if !BACK_PENDING.swap(false, Ordering::AcqRel) {
        return;
    }
    let consumed = ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::Escape));
    log::info!("MailCraft Android back: consumed={consumed}");
    if !consumed {
        ctx.send_viewport_cmd(egui::ViewportCommand::Close);
        ctx.request_repaint();
    }
}

/// Open documents handed over by Android intents (called once per logic pass).
pub fn drain_incoming(app: &mut MailApp) {
    let batch: Vec<String> = match INCOMING.lock() {
        Ok(mut queue) if !queue.is_empty() => std::mem::take(&mut *queue),
        _ => return,
    };
    for what in batch {
        log::info!("MailCraft Android incoming document: {what}");
        app.open_from_system(&what);
    }
}

/// Run MailCraft with eframe's native-activity backend.
///
/// `on_created` is called with the egui context once the window exists: the builder shell
/// uses it to install the Android system fonts.
pub fn android_main(app: android_activity::AndroidApp, on_created: Box<dyn FnOnce(egui::Context) + Send>) {
    log::info!("MailCraft Android: starting (version {})", env!("CARGO_PKG_VERSION"));
    let phone_class = app.config().smallest_screen_width_dp().is_some_and(|width| width < 600);
    log::info!("MailCraft Android: phone-class={phone_class}");
    let sample = false;
    let mailbox_path: Option<PathBuf> = default_mailbox_path();
    log::info!("MailCraft Android: mailbox path {:?}", mailbox_path);
    let files: Vec<String> = Vec::new();
    let updates: Option<HostUpdates> = None;
    let mut options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_title("MailCraft")
            .with_app_id(APP_ID)
            .with_drag_and_drop(true),
        renderer: eframe::Renderer::Wgpu,
        android_app: Some(app.clone()),
        ..Default::default()
    };
    options.wgpu_options.surface.desired_maximum_frame_latency = Some(1);
    graphics::fit_limits_to_adapter(&mut options);
    let (prefs, settings_unread) = load_prefs();
    let guard = Some(single_instance::none());
    let claimer = guard.as_ref().map(single_instance::Guard::claimer);
    if let Err(e) = std::thread::Builder::new().name("spelling".into()).spawn(|| {
        let _ = mailcraft_spell::en_us();
    }) {
        log::debug!("the spelling list was not parsed ahead of the window: {e}");
    }
    let result = crate::run_window(
        options,
        None,
        Box::new(move |cc| {
            on_created(cc.egui_ctx.clone());
            let _ = UI_CONTEXT.set(cc.egui_ctx.clone());
            mailcraft_ui_egui::touchpad::install(&cc.egui_ctx);
            let software = cc
                .wgpu_render_state
                .as_ref()
                .is_some_and(|s| s.adapter.get_info().device_type == eframe::wgpu::DeviceType::Cpu);
            if software {
                log::warn!("graphics: drawing with a software rasteriser, expect high processor use");
            }
            mailcraft_ui_egui::software::set_software(software);
            let progress = std::sync::Arc::new(mailcraft_engine::io::OpenProgress::default());
            let reading = progress.clone();
            let anchors = trust_anchors();
            let wake = cc.egui_ctx.clone();
            let (chosen, again, unlock_ctx) = (mailbox_path.clone(), progress.clone(), wake.clone());
            let arriving = launch::start(
                move || launch::first_mailbox(sample, mailbox_path, &reading, secrets::store().as_ref(), None),
                move || wake.request_repaint(),
            );
            let unlock: mailcraft_ui_egui::opening::Unlock = Box::new(move |typed| {
                let (chosen, reading, wake) = (chosen.clone(), again.clone(), unlock_ctx.clone());
                launch::start(
                    move || launch::first_mailbox(sample, chosen, &reading, secrets::store().as_ref(), typed),
                    move || wake.request_repaint(),
                )
            });
            let (file_dialog, dialogs) = file_dialogs::hook(&cc.egui_ctx);
            let ctx = cc.egui_ctx.clone();
            let (first_prefs, host_updates) = (prefs.clone(), updates.clone());
            let build: mailcraft_ui_egui::opening::Build = Box::new(move |arrival| {
                let (mailbox, path, unavailable, again, unchecked, damaged) =
                    (arrival.mailbox, arrival.path, arrival.unavailable, arrival.again, arrival.unchecked, arrival.damaged);
                let mut session = Session::new(mailbox);
                session.zimbra = zimbra_switch();
                let kept = path.is_some();
                session.path = path;
                session.index_words = true;
                session.mailbox_keys = mailbox_keys().map(|keys| std::sync::Arc::new(keys) as _);
                session.sealer = Some(std::sync::Arc::new(encrypting::DraftSealer::new()));
                session.switch_dav(std::env::var("MAILCRAFT_DAV").ok().as_deref());
                let kept_pictures = if kept && !sample && prefs_enabled() { keep_pictures() } else { None };
                let mut services = services(file_dialog, ctx.clone(), kept_pictures, host_updates.as_ref());
                services.window_identity =
                    Some(mailcraft_ui_egui::windows::WindowIdentity { icon: app_icon().map(std::sync::Arc::new), app_id: Some(APP_ID.into()) });
                services.update_start = Default::default();
                services.claim_mailbox =
                    claimer.map(|c| Box::new(move |path: &std::path::Path| c.claim(path)) as Box<dyn Fn(&std::path::Path) -> bool>);
                let mut app = MailApp::new(session, services);
                app.seal_settings = prefs_enabled();
                app.trust_anchors_arriving = Some(anchors);
                app.autosave = kept;
                if let Some(path) = &app.session.path {
                    app.services.saver = background_saver(&ctx, path);
                }
                app.index_words_later();
                let later = match &app.session.path {
                    Some(path) if unchecked => content_later(&ctx, path),
                    _ => None,
                };
                let later = later.map(|(missing, bodies)| {
                    app.check_parts_later(missing, unavailable, again, !damaged);
                    app.take_bodies_later(bodies);
                });
                if damaged {
                    app.status(mailcraft_ui_egui::damaged_mailbox_notice());
                } else if later.is_some() {
                    // (Said once the look is over.)
                } else if unavailable > 0 {
                    app.status(mailcraft_ui_egui::opening::missing_content_notice(unavailable, again));
                }
                let after = mailcraft_engine::cmd::file::after_opening(&mut app.session);
                if after.favorites_now_graph > 0 {
                    app.status(mailcraft_ui_egui::favorites_sync::FAVORITES_NOW_GRAPH);
                }
                for notice in mailcraft_ui_egui::fetched_again_notices(after.unreadable, after.hollow) {
                    app.status(notice);
                }
                app.offer_setup = kept && !sample;
                app.offer_graph_switch = kept && !sample;
                match prefs {
                    Some(ui) => app.apply_prefs(ui),
                    None => {
                        app.fresh_prefs();
                        // First launch on a phone: 80% is the UI's own smallest scale and the
                        // most content a portrait phone can show. Saved preferences (including
                        // a desktop zoom the user chose) are never overridden.
                        if phone_class {
                            if let Some(size) = mailcraft_ui_egui::theme::InterfaceSize::from_percent(80.0) {
                                app.ui.interface_size = size;
                            }
                        }
                    }
                }
                app.settings_unread = settings_unread;
                app.software_drawing = software;
                app.integrated_titlebar = false;
                for f in files {
                    app.open_from_system(&f);
                }
                app
            });
            let mut app = MailApp::opening(
                mailcraft_ui_egui::opening::Opening::new(arriving, progress, build).with_unlock(unlock),
                first_prefs,
                system_locale::system_locale(),
            );
            app.integrated_titlebar = false;
            if let Some(guard) = &guard {
                guard.wake(&cc.egui_ctx);
            }
            Ok(Box::new(App(
                app,
                None,
                None,
                dialogs,
                guard,
                updates,
                tray::Tray::new(&cc.egui_ctx, false),
            )))
        }),
        false,
    );
    if let Err(error) = result {
        log::error!("MailCraft Android exited with an error: {error}");
    }
}

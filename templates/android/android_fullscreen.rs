//! Runtime Android fullscreen (immersive mode) and touch right-click hold delay preferences.
//!
//! Zero external dependencies beyond `std` and `egui`, so it compiles cleanly in shared
//! desktop/Android `ui-egui` crates. On Android, the launcher registers the JNI handler via
//! `set_handler` and initializes the saved preference via `set_initial`.

use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Mutex;

pub const DEFAULT_LONG_PRESS_MS: u64 = 500;
pub const MIN_LONG_PRESS_MS: u64 = 135;
pub const MAX_LONG_PRESS_MS: u64 = 4000;

static FULLSCREEN: AtomicBool = AtomicBool::new(true);
static HANDLER: Mutex<Option<Box<dyn Fn(bool) + Send + Sync>>> = Mutex::new(None);
static KEYBOARD_REDRAW: AtomicBool = AtomicBool::new(true);
static KEYBOARD_HANDLER: Mutex<Option<Box<dyn Fn(bool) + Send + Sync>>> = Mutex::new(None);
static LONG_PRESS_MS: AtomicU64 = AtomicU64::new(DEFAULT_LONG_PRESS_MS);
static LONG_PRESS_LOADED: AtomicBool = AtomicBool::new(false);
static LONG_PRESS_TEXT: Mutex<Option<String>> = Mutex::new(None);

fn long_press_path() -> Option<PathBuf> {
    std::env::var_os("HOME")
        .or_else(|| std::env::var_os("XDG_DATA_HOME"))
        .map(|dir| PathBuf::from(dir).join("long_press_ms.txt"))
}

pub fn long_press_ms() -> u64 {
    if !LONG_PRESS_LOADED.swap(true, Ordering::AcqRel) {
        if let Some(val) = long_press_path()
            .and_then(|p| std::fs::read_to_string(p).ok())
            .and_then(|s| s.trim().parse::<u64>().ok())
        {
            LONG_PRESS_MS.store(
                val.clamp(MIN_LONG_PRESS_MS, MAX_LONG_PRESS_MS),
                Ordering::Relaxed,
            );
        }
    }
    LONG_PRESS_MS.load(Ordering::Relaxed)
}

pub fn set_long_press_ms(ms: u64) {
    let clamped = ms.clamp(MIN_LONG_PRESS_MS, MAX_LONG_PRESS_MS);
    LONG_PRESS_LOADED.store(true, Ordering::Release);
    LONG_PRESS_MS.store(clamped, Ordering::Relaxed);
    if let Some(path) = long_press_path() {
        if let Some(parent) = path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        let _ = std::fs::write(path, clamped.to_string());
    }
}

fn long_press_text() -> String {
    if let Ok(mut guard) = LONG_PRESS_TEXT.lock() {
        return guard
            .get_or_insert_with(|| long_press_ms().to_string())
            .clone();
    }
    long_press_ms().to_string()
}

fn set_long_press_text(text: String) {
    if let Ok(mut guard) = LONG_PRESS_TEXT.lock() {
        *guard = Some(text);
    }
}

pub fn is_enabled() -> bool {
    FULLSCREEN.load(Ordering::Relaxed)
}

pub fn set_initial(enabled: bool) {
    FULLSCREEN.store(enabled, Ordering::Relaxed);
}

pub fn set_handler(handler: impl Fn(bool) + Send + Sync + 'static) {
    if let Ok(mut guard) = HANDLER.lock() {
        *guard = Some(Box::new(handler));
    }
}

pub fn set_enabled(enabled: bool) {
    FULLSCREEN.store(enabled, Ordering::Relaxed);
    if let Ok(guard) = HANDLER.lock() {
        if let Some(h) = guard.as_ref() {
            h(enabled);
        }
    }
}

/// Whether the app should redraw/reflow when the virtual keyboard opens (on by default).
pub fn keyboard_redraw_enabled() -> bool {
    KEYBOARD_REDRAW.load(Ordering::Relaxed)
}

pub fn set_keyboard_redraw_initial(enabled: bool) {
    KEYBOARD_REDRAW.store(enabled, Ordering::Relaxed);
}

pub fn set_keyboard_redraw_handler(handler: impl Fn(bool) + Send + Sync + 'static) {
    if let Ok(mut guard) = KEYBOARD_HANDLER.lock() {
        *guard = Some(Box::new(handler));
    }
}

pub fn set_keyboard_redraw_enabled(enabled: bool) {
    KEYBOARD_REDRAW.store(enabled, Ordering::Relaxed);
    if let Ok(guard) = KEYBOARD_HANDLER.lock() {
        if let Some(h) = guard.as_ref() {
            h(enabled);
        }
    }
}

/// Renders the Android display and touch settings under Theme/Preferences settings.
pub fn ui(ui: &mut egui::Ui) {
    let mut val = is_enabled();
    if ui.checkbox(&mut val, "Fullscreen (Immersive Mode)").changed() {
        set_enabled(val);
    }
    let mut keyboard_redraw = keyboard_redraw_enabled();
    if ui
        .checkbox(
            &mut keyboard_redraw,
            "Redraw screen when virtual keyboard is open",
        )
        .changed()
    {
        set_keyboard_redraw_enabled(keyboard_redraw);
        ui.ctx().request_repaint();
    }
    ui.add_space(4.0);
    ui.horizontal(|ui| {
        ui.label("Right-click hold delay (ms):");
        let mut text = long_press_text();
        let resp = ui.add(
            egui::TextEdit::singleline(&mut text)
                .desired_width(64.0)
                .hint_text("135-4000"),
        );
        if resp.changed() {
            text.retain(|c| c.is_ascii_digit());
            set_long_press_text(text.clone());
            if let Ok(parsed) = text.parse::<u64>() {
                if (MIN_LONG_PRESS_MS..=MAX_LONG_PRESS_MS).contains(&parsed) {
                    set_long_press_ms(parsed);
                }
            }
        }
        if resp.lost_focus() {
            let clamped = text
                .parse::<u64>()
                .unwrap_or_else(|_| long_press_ms())
                .clamp(MIN_LONG_PRESS_MS, MAX_LONG_PRESS_MS);
            set_long_press_ms(clamped);
            set_long_press_text(clamped.to_string());
        }
        ui.weak("(135–4000)");
    });
}

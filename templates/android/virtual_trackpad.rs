//! Optional on-screen virtual trackpad for precise pointer navigation and text selection.
//!
//! Disabled by default. Enable "Virtual trackpad" in the app's Settings / Preferences to show
//! the floating `TP` button in the bottom-left corner. Tapping `TP` opens a translucent pad in
//! the bottom-right corner:
//! - drag on the pad moves a virtual pointer without pressing a button,
//! - tap on the pad clicks at the pointer (placing the caret in a text editor),
//! - hold for a moment and drag holds the primary button down (selecting text / dragging).
//!
//! Touch events inside the pad are consumed and translated into egui pointer events, so the
//! underlying app sees normal mouse input. This is especially useful on phones where a finger
//! hides the caret and small text targets are hard to hit precisely.

use egui::{
    pos2, vec2, Align2, Color32, Context, CornerRadius, Event, FontId, Id, LayerId, Order,
    PointerButton, Pos2, Rect, Stroke, TouchPhase,
};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

const TOGGLE_SIZE: f32 = 42.0;
const POINTER_SPEED: f32 = 1.6;
const HOLD_TO_SELECT: Duration = Duration::from_millis(420);
const TAP_SLOP: f32 = 7.0;
/// Shared `egui::Context` data key toggled by the app's native Settings / Preferences UI.
pub const SETTING_ID_KEY: &str = "artcraft_virtual_trackpad_setting";
const SETTING_FILE: &str = "virtual_trackpad.enabled";

static SETTING_ENABLED: AtomicBool = AtomicBool::new(false);
static NEEDS_CTX_SYNC: AtomicBool = AtomicBool::new(false);
static PERSIST_PATH: OnceLock<Mutex<Option<PathBuf>>> = OnceLock::new();

fn persist_path() -> &'static Mutex<Option<PathBuf>> {
    PERSIST_PATH.get_or_init(|| Mutex::new(None))
}

/// Initializes the virtual trackpad setting from `<data_dir>/virtual_trackpad.enabled` (default off).
pub fn init(data_dir: Option<PathBuf>) {
    let path = data_dir.map(|dir| dir.join(SETTING_FILE));
    let enabled = path
        .as_ref()
        .and_then(|p| std::fs::read_to_string(p).ok())
        .is_some_and(|s| matches!(s.trim(), "1" | "true"));
    if let Ok(mut slot) = persist_path().lock() {
        *slot = path;
    }
    SETTING_ENABLED.store(enabled, Ordering::Relaxed);
    NEEDS_CTX_SYNC.store(true, Ordering::Release);
}

fn save_setting(enabled: bool) {
    let path = persist_path().lock().ok().and_then(|slot| slot.clone());
    if let Some(path) = path {
        if let Some(parent) = path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        let _ = std::fs::write(path, if enabled { b"1" } else { b"0" });
    }
}

fn reset_pad_state(synthetic: &mut Vec<Event>) {
    let Ok(mut state) = state().lock() else {
        return;
    };
    if state.pad_button {
        if let Some(cursor) = state.cursor {
            synthetic.push(pointer_button(cursor, false));
        }
    }
    state.enabled = false;
    state.toggle_touch = None;
    state.pad_touch = None;
    state.pad_start = None;
    state.pad_last = None;
    state.pad_started = None;
    state.pad_moved = false;
    state.pad_button = false;
}

fn sync_setting(ctx: &Context, synthetic: &mut Vec<Event>) -> bool {
    let id = Id::new(SETTING_ID_KEY);
    if NEEDS_CTX_SYNC.load(Ordering::Relaxed) && NEEDS_CTX_SYNC.swap(false, Ordering::AcqRel) {
        let enabled = SETTING_ENABLED.load(Ordering::Relaxed);
        ctx.data_mut(|d| d.insert_temp(id, enabled));
        return enabled;
    }
    let current = SETTING_ENABLED.load(Ordering::Relaxed);
    match ctx.data(|d| d.get_temp::<bool>(id)) {
        Some(val) if val != current => {
            SETTING_ENABLED.store(val, Ordering::Relaxed);
            save_setting(val);
            if !val {
                reset_pad_state(synthetic);
            }
            ctx.request_repaint();
            val
        }
        Some(val) => val,
        None => {
            ctx.data_mut(|d| d.insert_temp(id, current));
            current
        }
    }
}

fn pad_rect(screen: Rect) -> Rect {
    let w = (screen.width() * 0.42).clamp(150.0, 360.0);
    let h = (screen.height() * 0.25).clamp(110.0, 230.0);
    let min = pos2(
        (screen.right() - w - 12.0).max(screen.left() + 12.0),
        (screen.bottom() - h - 12.0).max(screen.top() + 12.0),
    );
    Rect::from_min_size(min, vec2(w, h))
}

fn toggle_rect(screen: Rect) -> Rect {
    let min = pos2(
        screen.left() + 12.0,
        (screen.bottom() - TOGGLE_SIZE - 12.0).max(screen.top() + 12.0),
    );
    Rect::from_min_size(min, vec2(TOGGLE_SIZE, TOGGLE_SIZE))
}

#[derive(Default)]
struct State {
    enabled: bool,
    toggle_touch: Option<egui::TouchId>,
    pad_touch: Option<egui::TouchId>,
    pad_start: Option<Pos2>,
    pad_last: Option<Pos2>,
    pad_started: Option<Instant>,
    pad_moved: bool,
    pad_button: bool,
    cursor: Option<Pos2>,
}

static STATE: OnceLock<Mutex<State>> = OnceLock::new();

fn state() -> &'static Mutex<State> {
    STATE.get_or_init(|| Mutex::new(State::default()))
}

fn pointer_button(pos: Pos2, pressed: bool) -> Event {
    Event::PointerButton {
        pos,
        button: PointerButton::Primary,
        pressed,
        modifiers: egui::Modifiers::NONE,
    }
}

fn handle_pad_touch(
    ctx: &Context,
    state: &mut State,
    phase: TouchPhase,
    pos: Pos2,
    synthetic: &mut Vec<Event>,
) {
    let screen = ctx.content_rect();
    let pad = pad_rect(screen);
    let cursor = *state.cursor.get_or_insert(pad.center());
    match phase {
        TouchPhase::Start => {
            state.pad_start = Some(pos);
            state.pad_last = Some(pos);
            state.pad_started = Some(Instant::now());
            state.pad_moved = false;
            state.pad_button = false;
        }
        TouchPhase::Move => {
            let Some(last) = state.pad_last else { return };
            let delta = pos - last;
            state.pad_last = Some(pos);
            if state
                .pad_start
                .is_some_and(|start| start.distance(pos) > TAP_SLOP)
            {
                state.pad_moved = true;
            }
            let held = state
                .pad_started
                .is_some_and(|started| started.elapsed() >= HOLD_TO_SELECT);
            if held && !state.pad_button {
                state.pad_button = true;
                synthetic.push(pointer_button(cursor, true));
            }
            if delta.length_sq() > 0.01 {
                let next = pos2(
                    (cursor.x + delta.x * POINTER_SPEED)
                        .clamp(screen.left() + 6.0, screen.right() - 6.0),
                    (cursor.y + delta.y * POINTER_SPEED)
                        .clamp(screen.top() + 6.0, screen.bottom() - 6.0),
                );
                state.cursor = Some(next);
                synthetic.push(Event::PointerMoved(next));
                ctx.request_repaint();
            }
        }
        TouchPhase::End => {
            if state.pad_button {
                if let Some(cursor) = state.cursor {
                    synthetic.push(pointer_button(cursor, false));
                }
            } else if !state.pad_moved {
                synthetic.push(pointer_button(cursor, true));
                synthetic.push(pointer_button(cursor, false));
            }
            state.pad_touch = None;
            state.pad_start = None;
            state.pad_last = None;
            state.pad_started = None;
            state.pad_moved = false;
            state.pad_button = false;
            ctx.request_repaint();
        }
        TouchPhase::Cancel => {
            if state.pad_button {
                if let Some(cursor) = state.cursor {
                    synthetic.push(pointer_button(cursor, false));
                }
            }
            state.pad_touch = None;
            state.pad_start = None;
            state.pad_last = None;
            state.pad_started = None;
            state.pad_moved = false;
            state.pad_button = false;
            ctx.request_repaint();
        }
    }
}

/// Intercepts touches inside the virtual trackpad (and its `TP` toggle) before the app sees them.
/// When disabled in Settings (the default), returns immediately with no input interception.
pub fn process_raw_input(ctx: &Context, raw: &mut egui::RawInput) {
    let mut release = Vec::new();
    if !sync_setting(ctx, &mut release) {
        if !release.is_empty() {
            raw.events.extend(release);
        }
        return;
    }
    let screen = ctx.content_rect();
    let pad = pad_rect(screen);
    let toggle = toggle_rect(screen);
    let Ok(mut state) = state().lock() else {
        return;
    };
    let events = std::mem::take(&mut raw.events);
    let mut kept = Vec::with_capacity(events.len() + 8);
    let mut synthetic = Vec::new();

    for event in events {
        if let Event::Touch { id, phase, pos, .. } = &event {
            let id = *id;
            let phase = *phase;
            let pos = *pos;
            if state.toggle_touch == Some(id) {
                if phase == TouchPhase::End && toggle.contains(pos) {
                    state.enabled = !state.enabled;
                    if state.enabled {
                        state.cursor = Some(pad.center());
                    } else {
                        if state.pad_button {
                            if let Some(cursor) = state.cursor {
                                synthetic.push(pointer_button(cursor, false));
                            }
                        }
                        state.pad_touch = None;
                        state.pad_button = false;
                        state.pad_start = None;
                        state.pad_last = None;
                        state.pad_started = None;
                        state.pad_moved = false;
                    }
                    ctx.request_repaint();
                }
                if matches!(phase, TouchPhase::End | TouchPhase::Cancel) {
                    state.toggle_touch = None;
                }
                continue;
            }
            if state.pad_touch == Some(id) {
                handle_pad_touch(ctx, &mut state, phase, pos, &mut synthetic);
                continue;
            }
            if phase == TouchPhase::Start {
                if toggle.contains(pos) {
                    state.toggle_touch = Some(id);
                    continue;
                }
                if state.enabled && pad.contains(pos) {
                    state.pad_touch = Some(id);
                    handle_pad_touch(ctx, &mut state, TouchPhase::Start, pos, &mut synthetic);
                    continue;
                }
            } else if state.enabled && pad.contains(pos) {
                continue;
            }
            kept.push(event);
            continue;
        }
        match &event {
            Event::PointerButton { pos, .. } if state.enabled && pad.contains(*pos) => {}
            Event::PointerMoved(pos) if state.enabled && pad.contains(*pos) => {}
            _ => kept.push(event),
        }
    }
    drop(state);
    kept.extend(synthetic);
    raw.events = kept;
}

/// Draws the floating toggle (and the active pad) as a foreground overlay when enabled in Settings.
pub fn show(ctx: &Context) {
    if !SETTING_ENABLED.load(Ordering::Relaxed) {
        return;
    }
    let screen = ctx.content_rect();
    let pad = pad_rect(screen);
    let toggle = toggle_rect(screen);
    let Ok(mut state) = state().lock() else {
        return;
    };
    let enabled = state.enabled;
    let cursor = if enabled {
        Some(*state.cursor.get_or_insert(pad.center()))
    } else {
        None
    };
    let button_down = state.pad_button;
    drop(state);

    let painter = ctx.layer_painter(LayerId::new(
        Order::Foreground,
        Id::new("artcraft_virtual_trackpad"),
    ));
    let accent = if enabled {
        Color32::from_rgb(102, 153, 255)
    } else {
        Color32::from_rgb(130, 134, 145)
    };
    painter.rect(
        toggle,
        CornerRadius::same(10),
        Color32::from_rgba_unmultiplied(22, 22, 27, 225),
        Stroke::new(1.0, accent),
        egui::StrokeKind::Inside,
    );
    painter.text(
        toggle.center(),
        Align2::CENTER_CENTER,
        "TP",
        FontId::proportional(13.0),
        Color32::from_rgb(235, 236, 242),
    );

    if !enabled {
        return;
    }
    painter.rect(
        pad,
        CornerRadius::same(12),
        Color32::from_rgba_unmultiplied(18, 19, 25, 210),
        Stroke::new(1.5, accent),
        egui::StrokeKind::Inside,
    );
    painter.text(
        pos2(pad.left() + 10.0, pad.top() + 8.0),
        Align2::LEFT_TOP,
        "Virtual Trackpad: drag moves · tap clicks · hold-drag selects",
        FontId::proportional(10.5),
        Color32::from_rgb(190, 195, 210),
    );
    if let Some(c) = cursor {
        let ring = if button_down {
            Color32::from_rgb(255, 210, 90)
        } else {
            Color32::from_rgb(255, 255, 255)
        };
        painter.line_segment(
            [pos2(c.x - 11.0, c.y), pos2(c.x + 11.0, c.y)],
            Stroke::new(1.2, ring),
        );
        painter.line_segment(
            [pos2(c.x, c.y - 11.0), pos2(c.x, c.y + 11.0)],
            Stroke::new(1.2, ring),
        );
        painter.circle_filled(c, 4.0, ring);
        painter.circle_stroke(
            c,
            8.0,
            Stroke::new(1.2, Color32::from_rgba_unmultiplied(0, 0, 0, 180)),
        );
    }
    painter.text(
        pos2(pad.center().x, pad.bottom() - 8.0),
        Align2::CENTER_BOTTOM,
        if button_down { "Selecting" } else { "TP" },
        FontId::proportional(10.5),
        accent,
    );
}

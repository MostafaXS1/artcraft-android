//! Optional on-screen virtual trackpad for precise pointer navigation and text selection.
//!
//! Disabled by default. Enable "Virtual trackpad" in the app's Settings / Preferences to show
//! the floating `TP` button in the bottom-left corner. Tapping `TP` opens a translucent pad in
//! the bottom-right corner:
//! - 1-finger drag moves the virtual pointer without pressing a button,
//! - 1-finger tap left-clicks, 2-finger tap right-clicks, 3-finger tap middle-clicks,
//! - 1-finger stationary hold (420 ms) or double-tap-and-drag holds the primary button down
//!   to select text or drag objects,
//! - 2-finger drag scrolls smoothly (`MouseWheel`).
//!
//! Touch events inside the pad are consumed and translated into egui pointer events, so the
//! underlying app sees normal mouse input.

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
const SCROLL_SPEED: f32 = 1.4;
const HOLD_TO_SELECT: Duration = Duration::from_millis(420);
const DOUBLE_TAP_WINDOW: Duration = Duration::from_millis(320);
const FEEDBACK_DURATION: Duration = Duration::from_millis(650);
const TAP_SLOP: f32 = 7.0;
const MULTI_TAP_SLOP: f32 = 16.0;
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

#[derive(Clone, Copy)]
struct PadTouch {
    id: egui::TouchId,
    start: Pos2,
    last: Pos2,
}

#[derive(Default)]
struct State {
    enabled: bool,
    toggle_touch: Option<egui::TouchId>,
    pad_touches: Vec<PadTouch>,
    gesture_max_fingers: usize,
    gesture_started: Option<Instant>,
    gesture_moved: bool,
    gesture_scrolling: bool,
    pad_button: bool,
    last_primary_tap: Option<Instant>,
    feedback: Option<(&'static str, Instant)>,
    cursor: Option<Pos2>,
}

static STATE: OnceLock<Mutex<State>> = OnceLock::new();

fn state() -> &'static Mutex<State> {
    STATE.get_or_init(|| Mutex::new(State::default()))
}

fn pointer_button(pos: Pos2, button: PointerButton, pressed: bool) -> Event {
    Event::PointerButton {
        pos,
        button,
        pressed,
        modifiers: egui::Modifiers::NONE,
    }
}

fn clear_gesture(state: &mut State, synthetic: &mut Vec<Event>) {
    if state.pad_button {
        if let Some(cursor) = state.cursor {
            synthetic.push(pointer_button(cursor, PointerButton::Primary, false));
        }
    }
    state.pad_touches.clear();
    state.gesture_max_fingers = 0;
    state.gesture_started = None;
    state.gesture_moved = false;
    state.gesture_scrolling = false;
    state.pad_button = false;
}

fn reset_pad_state(synthetic: &mut Vec<Event>) {
    let Ok(mut state) = state().lock() else {
        return;
    };
    clear_gesture(&mut state, synthetic);
    state.enabled = false;
    state.toggle_touch = None;
    state.last_primary_tap = None;
    state.feedback = None;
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

fn set_feedback(state: &mut State, label: &'static str) {
    state.feedback = Some((label, Instant::now() + FEEDBACK_DURATION));
}

fn handle_pad_touch(
    ctx: &Context,
    state: &mut State,
    id: egui::TouchId,
    phase: TouchPhase,
    pos: Pos2,
    synthetic: &mut Vec<Event>,
) {
    let screen = ctx.content_rect();
    let pad = pad_rect(screen);
    let cursor = *state.cursor.get_or_insert(pad.center());
    let now = Instant::now();

    match phase {
        TouchPhase::Start => {
            if let Some(existing) = state.pad_touches.iter_mut().find(|t| t.id == id) {
                existing.start = pos;
                existing.last = pos;
                return;
            }
            let was_empty = state.pad_touches.is_empty();
            state.pad_touches.push(PadTouch {
                id,
                start: pos,
                last: pos,
            });
            let count = state.pad_touches.len();
            if was_empty {
                state.gesture_max_fingers = 1;
                state.gesture_started = Some(now);
                state.gesture_moved = false;
                state.gesture_scrolling = false;
                state.pad_button = false;
                // Double-tap-and-drag: immediately hold primary down for smooth selection/dragging.
                if state
                    .last_primary_tap
                    .is_some_and(|last| now.duration_since(last) <= DOUBLE_TAP_WINDOW)
                {
                    state.last_primary_tap = None;
                    state.pad_button = true;
                    synthetic.push(pointer_button(cursor, PointerButton::Primary, true));
                } else {
                    ctx.request_repaint_after(HOLD_TO_SELECT);
                }
            } else {
                state.gesture_max_fingers = state.gesture_max_fingers.max(count);
                // If a second/third finger joins a brief tap, cancel any pending drag-lock arm.
                if state.pad_button && !state.gesture_moved {
                    state.pad_button = false;
                    synthetic.push(pointer_button(cursor, PointerButton::Primary, false));
                }
            }
            ctx.request_repaint();
        }
        TouchPhase::Move => {
            let Some(idx) = state.pad_touches.iter().position(|t| t.id == id) else {
                return;
            };
            let last = state.pad_touches[idx].last;
            let start = state.pad_touches[idx].start;
            let delta = pos - last;
            state.pad_touches[idx].last = pos;

            let finger_count = state.pad_touches.len();
            let slop = if state.gesture_max_fingers >= 2 {
                MULTI_TAP_SLOP
            } else {
                TAP_SLOP
            };
            if start.distance(pos) > slop {
                state.gesture_moved = true;
            }

            if finger_count >= 2 && !state.pad_button {
                // Two-finger drag scrolls smoothly instead of moving the pointer.
                if state.gesture_moved && delta.length_sq() > 0.01 {
                    state.gesture_scrolling = true;
                    let scroll_delta = (delta * SCROLL_SPEED) / (finger_count as f32);
                    synthetic.push(Event::MouseWheel {
                        unit: egui::MouseWheelUnit::Point,
                        delta: scroll_delta,
                        phase: TouchPhase::Move,
                        source: egui::MouseWheelSource::Trackpad,
                        modifiers: egui::Modifiers::NONE,
                    });
                    ctx.request_repaint();
                }
                return;
            }

            // Only stationary hold arms drag/select; normal 1-finger dragging NEVER forces button down.
            if !state.pad_button
                && !state.gesture_moved
                && state.gesture_max_fingers == 1
                && state
                    .gesture_started
                    .is_some_and(|started| now.duration_since(started) >= HOLD_TO_SELECT)
            {
                state.pad_button = true;
                synthetic.push(pointer_button(cursor, PointerButton::Primary, true));
                ctx.request_repaint();
            }

            if delta.length_sq() > 0.01 && !state.gesture_scrolling {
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
            state.pad_touches.retain(|t| t.id != id);
            if !state.pad_touches.is_empty() {
                return;
            }
            if state.pad_button {
                if let Some(cursor) = state.cursor {
                    synthetic.push(pointer_button(cursor, PointerButton::Primary, false));
                }
                state.last_primary_tap = None;
            } else if !state.gesture_moved && !state.gesture_scrolling {
                match state.gesture_max_fingers {
                    1 => {
                        synthetic.push(pointer_button(cursor, PointerButton::Primary, true));
                        synthetic.push(pointer_button(cursor, PointerButton::Primary, false));
                        state.last_primary_tap = Some(now);
                        set_feedback(state, "Left click");
                    }
                    2 => {
                        synthetic.push(pointer_button(cursor, PointerButton::Secondary, true));
                        synthetic.push(pointer_button(cursor, PointerButton::Secondary, false));
                        state.last_primary_tap = None;
                        set_feedback(state, "Right click");
                    }
                    3 => {
                        synthetic.push(pointer_button(cursor, PointerButton::Middle, true));
                        synthetic.push(pointer_button(cursor, PointerButton::Middle, false));
                        state.last_primary_tap = None;
                        set_feedback(state, "Middle click");
                    }
                    _ => {
                        state.last_primary_tap = None;
                    }
                }
            } else {
                state.last_primary_tap = None;
            }
            state.gesture_max_fingers = 0;
            state.gesture_started = None;
            state.gesture_moved = false;
            state.gesture_scrolling = false;
            state.pad_button = false;
            ctx.request_repaint();
        }
        TouchPhase::Cancel => {
            clear_gesture(state, synthetic);
            state.last_primary_tap = None;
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

    // Promote a stationary single-finger hold to drag/select once HOLD_TO_SELECT elapses,
    // even before the user begins moving the finger.
    let mut synthetic = Vec::new();
    if !state.pad_button
        && !state.gesture_moved
        && state.pad_touches.len() == 1
        && state.gesture_max_fingers == 1
        && state
            .gesture_started
            .is_some_and(|started| started.elapsed() >= HOLD_TO_SELECT)
    {
        if let Some(cursor) = state.cursor.or(Some(pad.center())) {
            state.cursor = Some(cursor);
            state.pad_button = true;
            synthetic.push(pointer_button(cursor, PointerButton::Primary, true));
            ctx.request_repaint();
        }
    }

    let events = std::mem::take(&mut raw.events);
    let mut kept = Vec::with_capacity(events.len() + 8);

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
                        clear_gesture(&mut state, &mut synthetic);
                        state.last_primary_tap = None;
                        state.feedback = None;
                    }
                    ctx.request_repaint();
                }
                if matches!(phase, TouchPhase::End | TouchPhase::Cancel) {
                    state.toggle_touch = None;
                }
                continue;
            }
            let owned_by_pad = state.pad_touches.iter().any(|t| t.id == id);
            if owned_by_pad {
                handle_pad_touch(ctx, &mut state, id, phase, pos, &mut synthetic);
                continue;
            }
            if phase == TouchPhase::Start {
                if toggle.contains(pos) {
                    state.toggle_touch = Some(id);
                    continue;
                }
                if state.enabled && pad.contains(pos) {
                    handle_pad_touch(ctx, &mut state, id, TouchPhase::Start, pos, &mut synthetic);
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
    let scrolling = state.gesture_scrolling;
    let now = Instant::now();
    let feedback_label = match state.feedback {
        Some((label, until)) if now < until => {
            ctx.request_repaint_after(until.saturating_duration_since(now));
            Some(label)
        }
        Some(_) => {
            state.feedback = None;
            None
        }
        None => None,
    };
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
        Stroke::new(
            1.5,
            if button_down {
                Color32::from_rgb(255, 210, 90)
            } else {
                accent
            },
        ),
        egui::StrokeKind::Inside,
    );
    painter.text(
        pos2(pad.left() + 10.0, pad.top() + 8.0),
        Align2::LEFT_TOP,
        "Drag: move · 1/2/3-tap: L/R/M click · Hold-drag: select · 2-drag: scroll",
        FontId::proportional(9.5),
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
    let status_text = if button_down {
        "Selecting (release to drop)"
    } else if scrolling {
        "Scrolling"
    } else if let Some(label) = feedback_label {
        label
    } else {
        "TP"
    };
    painter.text(
        pos2(pad.center().x, pad.bottom() - 8.0),
        Align2::CENTER_BOTTOM,
        status_text,
        FontId::proportional(10.5),
        if button_down {
            Color32::from_rgb(255, 210, 90)
        } else {
            accent
        },
    );
}

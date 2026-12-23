//! Integrated configurable topbar action & modifier buttons for mobile / Android.
//!
//! Supports optional toggles configured in app Settings:
//!   Undo, Redo, Cut, Copy, Paste, Find (Ctrl+F), Delete, Space, Shift, Ctrl, Alt.
//! Only Shift / Ctrl / Alt are enabled by default.
//! Real part of the UI (not an overlay), responsive full-label vs compact icon-only mode.

use egui::{
    vec2, Color32, CornerRadius, Key, Modifiers, Pos2, Rect, Response, Stroke, Ui, WidgetText,
};
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::Mutex;

const MODIFIER_FONT_BYTES: &[u8] = include_bytes!("modifier_symbols.ttf");
const TOPBAR_SYMBOLS1_BYTES: &[u8] = include_bytes!("topbar_symbols1.ttf");
const TOPBAR_SYMBOLS2_BYTES: &[u8] = include_bytes!("topbar_symbols2.ttf");
fn ensure_modifier_fonts(ctx: &egui::Context) {
    let (has_mod, has_sym1, has_sym2) = ctx.fonts(|f| {
        let data = &f.definitions().font_data;
        (
            data.contains_key("modifier-symbols"),
            data.contains_key("topbar-symbols-1"),
            data.contains_key("topbar-symbols-2"),
        )
    });
    if has_mod && has_sym1 && has_sym2 {
        return;
    }
    if !has_mod {
        ctx.add_font(egui::epaint::text::FontInsert::new(
            "modifier-symbols",
            egui::FontData::from_static(MODIFIER_FONT_BYTES),
            vec![
                egui::epaint::text::InsertFontFamily {
                    family: egui::FontFamily::Proportional,
                    priority: egui::epaint::text::FontPriority::Lowest,
                },
                egui::epaint::text::InsertFontFamily {
                    family: egui::FontFamily::Monospace,
                    priority: egui::epaint::text::FontPriority::Lowest,
                },
            ],
        ));
    }
    // Tiny subsets (~3KB + ~7KB) containing only symbol glyphs (✂, ⎘, 📋, 🔍, ⌕) with zero
    // Latin characters, so Highest ensures crisp monochrome icons instead of OS color emoji.
    for (present, name, bytes) in [
        (has_sym1, "topbar-symbols-1", TOPBAR_SYMBOLS1_BYTES),
        (has_sym2, "topbar-symbols-2", TOPBAR_SYMBOLS2_BYTES),
    ] {
        if !present {
            ctx.add_font(egui::epaint::text::FontInsert::new(
                name,
                egui::FontData::from_static(bytes),
                vec![
                    egui::epaint::text::InsertFontFamily {
                        family: egui::FontFamily::Proportional,
                        priority: egui::epaint::text::FontPriority::Highest,
                    },
                    egui::epaint::text::InsertFontFamily {
                        family: egui::FontFamily::Monospace,
                        priority: egui::epaint::text::FontPriority::Highest,
                    },
                ],
            ));
        }
    }
    ctx.request_repaint();
}

/// Whether a hardware keyboard is attached.
static HARDWARE_KEYBOARD: AtomicBool = AtomicBool::new(false);

/// Whether Redo maps to `Ctrl+Y` (Office apps) instead of `Ctrl+Shift+Z` (Creative apps).
static REDO_CTRL_Y: AtomicBool = AtomicBool::new(false);

pub fn hardware_keyboard_connected() -> bool {
    HARDWARE_KEYBOARD.load(Ordering::Relaxed)
}

pub fn set_hardware_keyboard_connected(connected: bool) {
    HARDWARE_KEYBOARD.store(connected, Ordering::Relaxed);
}

pub fn set_redo_uses_ctrl_y(use_ctrl_y: bool) {
    REDO_CTRL_Y.store(use_ctrl_y, Ordering::Relaxed);
}

pub const BIT_UNDO: u32 = 1 << 0;
pub const BIT_REDO: u32 = 1 << 1;
pub const BIT_CUT: u32 = 1 << 2;
pub const BIT_COPY: u32 = 1 << 3;
pub const BIT_PASTE: u32 = 1 << 4;
pub const BIT_FIND: u32 = 1 << 5;
pub const BIT_DELETE: u32 = 1 << 6;
pub const BIT_SPACE: u32 = 1 << 7;
pub const BIT_SHIFT: u32 = 1 << 8;
pub const BIT_CTRL: u32 = 1 << 9;
pub const BIT_ALT: u32 = 1 << 10;

pub const DEFAULT_MASK: u32 = BIT_SHIFT | BIT_CTRL | BIT_ALT;

static ENABLED_MASK: AtomicU32 = AtomicU32::new(DEFAULT_MASK);
static MASK_HANDLER: Mutex<Option<Box<dyn Fn(u32) + Send + Sync>>> = Mutex::new(None);

pub fn enabled_mask() -> u32 {
    ENABLED_MASK.load(Ordering::Relaxed)
}

pub fn set_initial_mask(mask: u32) {
    ENABLED_MASK.store(mask, Ordering::Relaxed);
}

pub fn set_mask_handler(handler: impl Fn(u32) + Send + Sync + 'static) {
    if let Ok(mut guard) = MASK_HANDLER.lock() {
        *guard = Some(Box::new(handler));
    }
}

pub fn set_enabled_mask(mask: u32) {
    ENABLED_MASK.store(mask, Ordering::Relaxed);
    if (mask & BIT_SPACE) == 0 {
        SPACE_ACTIVE.store(false, Ordering::Relaxed);
    }
    if (mask & BIT_SHIFT) == 0 {
        SHIFT_ACTIVE.store(false, Ordering::Relaxed);
    }
    if (mask & BIT_CTRL) == 0 {
        CTRL_ACTIVE.store(false, Ordering::Relaxed);
    }
    if (mask & BIT_ALT) == 0 {
        ALT_ACTIVE.store(false, Ordering::Relaxed);
    }
    if let Ok(guard) = MASK_HANDLER.lock() {
        if let Some(h) = guard.as_ref() {
            h(mask);
        }
    }
}

pub static SPACE_ACTIVE: AtomicBool = AtomicBool::new(false);
pub static SHIFT_ACTIVE: AtomicBool = AtomicBool::new(false);
pub static CTRL_ACTIVE: AtomicBool = AtomicBool::new(false);
pub static ALT_ACTIVE: AtomicBool = AtomicBool::new(false);

static SPACE_HELD_SENT: AtomicBool = AtomicBool::new(false);
static LAST_COMBINED: Mutex<Option<Modifiers>> = Mutex::new(None);

#[derive(Clone, Copy)]
enum PendingAction {
    Undo,
    Redo,
    Cut { text_mode: bool },
    Copy { text_mode: bool },
    Paste,
    Find,
    Delete,
}

static PENDING_ACTIONS: Mutex<Vec<PendingAction>> = Mutex::new(Vec::new());

struct TopbarButtonSpec {
    bit: u32,
    icon: &'static str,
    full_label: &'static str,
    settings_label: &'static str,
    est_full_w: f32,
}

const BUTTONS: [TopbarButtonSpec; 11] = [
    TopbarButtonSpec {
        bit: BIT_UNDO,
        icon: "↺",
        full_label: "↺ Undo",
        settings_label: "↺ Undo (Ctrl+Z)",
        est_full_w: 62.0,
    },
    TopbarButtonSpec {
        bit: BIT_REDO,
        icon: "↻",
        full_label: "↻ Redo",
        settings_label: "↻ Redo",
        est_full_w: 62.0,
    },
    TopbarButtonSpec {
        bit: BIT_CUT,
        icon: "✂",
        full_label: "✂ Cut",
        settings_label: "✂ Cut (Ctrl+X)",
        est_full_w: 54.0,
    },
    TopbarButtonSpec {
        bit: BIT_COPY,
        icon: "⎘",
        full_label: "⎘ Copy",
        settings_label: "⎘ Copy (Ctrl+C)",
        est_full_w: 62.0,
    },
    TopbarButtonSpec {
        bit: BIT_PASTE,
        icon: "📋",
        full_label: "📋 Paste",
        settings_label: "📋 Paste (Ctrl+V)",
        est_full_w: 66.0,
    },
    TopbarButtonSpec {
        bit: BIT_FIND,
        icon: "🔍",
        full_label: "🔍 Find",
        settings_label: "🔍 Find (Ctrl+F)",
        est_full_w: 58.0,
    },
    TopbarButtonSpec {
        bit: BIT_DELETE,
        icon: "⌦",
        full_label: "⌦ Del",
        settings_label: "⌦ Delete",
        est_full_w: 56.0,
    },
    TopbarButtonSpec {
        bit: BIT_SPACE,
        icon: "␣",
        full_label: "␣ Space",
        settings_label: "␣ Space (Hold)",
        est_full_w: 68.0,
    },
    TopbarButtonSpec {
        bit: BIT_SHIFT,
        icon: "⇧",
        full_label: "⇧ Shift",
        settings_label: "⇧ Shift",
        est_full_w: 64.0,
    },
    TopbarButtonSpec {
        bit: BIT_CTRL,
        icon: "⌃",
        full_label: "⌃ Ctrl",
        settings_label: "⌃ Ctrl",
        est_full_w: 60.0,
    },
    TopbarButtonSpec {
        bit: BIT_ALT,
        icon: "⌥",
        full_label: "⌥ Alt",
        settings_label: "⌥ Alt",
        est_full_w: 54.0,
    },
];

/// Returns whether any sticky topbar toggle is currently active.
pub fn is_any_active() -> bool {
    SPACE_ACTIVE.load(Ordering::Relaxed)
        || SHIFT_ACTIVE.load(Ordering::Relaxed)
        || CTRL_ACTIVE.load(Ordering::Relaxed)
        || ALT_ACTIVE.load(Ordering::Relaxed)
}

/// Returns the current active modifier state from topbar toggles.
pub fn active_modifiers() -> Modifiers {
    let shift = SHIFT_ACTIVE.load(Ordering::Relaxed);
    let ctrl = CTRL_ACTIVE.load(Ordering::Relaxed);
    let alt = ALT_ACTIVE.load(Ordering::Relaxed);
    Modifiers {
        alt,
        ctrl,
        shift,
        mac_cmd: false,
        command: ctrl,
    }
}

fn push_key_tap_events(events: &mut Vec<egui::Event>, key: Key, modifiers: Modifiers) {
    for pressed in [true, false] {
        events.push(egui::Event::Key {
            key,
            physical_key: Some(key),
            pressed,
            repeat: false,
            modifiers,
        });
    }
}

fn push_key_tap(raw: &mut egui::RawInput, key: Key, modifiers: Modifiers) {
    push_key_tap_events(&mut raw.events, key, modifiers);
}

/// Maps a single ASCII letter/digit to its egui key so a latched Ctrl/Alt + soft-keyboard
/// character reaches the app's shortcut handler (IME commits characters as `Event::Text`).
fn shortcut_key(ch: char) -> Option<Key> {
    match ch.to_ascii_lowercase() {
        'a' => Some(Key::A),
        'b' => Some(Key::B),
        'c' => Some(Key::C),
        'd' => Some(Key::D),
        'e' => Some(Key::E),
        'f' => Some(Key::F),
        'g' => Some(Key::G),
        'h' => Some(Key::H),
        'i' => Some(Key::I),
        'j' => Some(Key::J),
        'k' => Some(Key::K),
        'l' => Some(Key::L),
        'm' => Some(Key::M),
        'n' => Some(Key::N),
        'o' => Some(Key::O),
        'p' => Some(Key::P),
        'q' => Some(Key::Q),
        'r' => Some(Key::R),
        's' => Some(Key::S),
        't' => Some(Key::T),
        'u' => Some(Key::U),
        'v' => Some(Key::V),
        'w' => Some(Key::W),
        'x' => Some(Key::X),
        'y' => Some(Key::Y),
        'z' => Some(Key::Z),
        '0' => Some(Key::Num0),
        '1' => Some(Key::Num1),
        '2' => Some(Key::Num2),
        '3' => Some(Key::Num3),
        '4' => Some(Key::Num4),
        '5' => Some(Key::Num5),
        '6' => Some(Key::Num6),
        '7' => Some(Key::Num7),
        '8' => Some(Key::Num8),
        '9' => Some(Key::Num9),
        _ => None,
    }
}

/// Merges active topbar toggles and one-shot action presses into egui `RawInput` events.
/// Does NOT mutate `physical`, so toggling off a modifier immediately clears it.
pub fn apply_to_raw_input(physical: &Modifiers, raw: &mut egui::RawInput) {
    if raw
        .events
        .iter()
        .any(|e| matches!(e, egui::Event::WindowFocused(false)))
    {
        SPACE_ACTIVE.store(false, Ordering::Relaxed);
    }

    let top = active_modifiers();
    let combined = Modifiers {
        alt: physical.alt || top.alt,
        ctrl: physical.ctrl || top.ctrl,
        shift: physical.shift || top.shift,
        mac_cmd: false,
        command: physical.command || top.ctrl,
    };

    for event in &mut raw.events {
        match event {
            egui::Event::PointerButton { modifiers, .. }
            | egui::Event::MouseWheel { modifiers, .. }
            | egui::Event::Key { modifiers, .. } => {
                modifiers.alt |= combined.alt;
                modifiers.ctrl |= combined.ctrl;
                modifiers.shift |= combined.shift;
                modifiers.mac_cmd |= combined.mac_cmd;
                modifiers.command |= combined.command;
            }
            _ => {}
        }
    }

    // Android soft keyboards (IME commits) deliver letters as `Event::Text`, not `Event::Key`,
    // so a latched Ctrl/Alt topbar shortcut never reached the app's keyboard shortcut handler.
    // Turn a single ASCII letter/digit typed while a latched Ctrl/Alt is active into the matching
    // key tap with the combined modifiers, and suppress the text insertion (#268).
    if top.ctrl || top.alt {
        let events = std::mem::take(&mut raw.events);
        let mut kept = Vec::with_capacity(events.len() + 4);
        for event in events {
            if let egui::Event::Text(ref text) = event {
                let mut chars = text.chars();
                if let (Some(ch), None) = (chars.next(), chars.next()) {
                    if let Some(key) = shortcut_key(ch) {
                        let mods = Modifiers {
                            alt: combined.alt,
                            ctrl: combined.ctrl,
                            shift: combined.shift,
                            mac_cmd: combined.mac_cmd,
                            command: combined.command,
                        };
                        push_key_tap_events(&mut raw.events, key, mods);
                        continue;
                    }
                }
            }
            kept.push(event);
        }
        kept.append(&mut raw.events);
        raw.events = kept;
    }

    let mut changed = false;
    if let Ok(mut last) = LAST_COMBINED.lock() {
        if *last != Some(combined) {
            *last = Some(combined);
            changed = true;
        }
    }

    if changed {
        raw.events.push(egui::Event::ModifiersChanged(combined));
    }

    // Sticky Space hold (e.g. Space+drag to pan canvas on touch)
    let want_space = SPACE_ACTIVE.load(Ordering::Relaxed);
    let sent_space = SPACE_HELD_SENT.load(Ordering::Relaxed);
    if want_space != sent_space {
        raw.events.push(egui::Event::Key {
            key: Key::Space,
            physical_key: Some(Key::Space),
            pressed: want_space,
            repeat: false,
            modifiers: combined,
        });
        SPACE_HELD_SENT.store(want_space, Ordering::Relaxed);
    }

    // Drain any queued one-shot action button clicks from the previous UI frame
    let actions = if let Ok(mut q) = PENDING_ACTIONS.lock() {
        if q.is_empty() {
            Vec::new()
        } else {
            std::mem::take(&mut *q)
        }
    } else {
        Vec::new()
    };

    let ctrl_mod = Modifiers {
        ctrl: true,
        command: true,
        ..Modifiers::NONE
    };
    let ctrl_shift_mod = Modifiers {
        ctrl: true,
        command: true,
        shift: true,
        ..Modifiers::NONE
    };

    for action in actions {
        match action {
            PendingAction::Undo => push_key_tap(raw, Key::Z, ctrl_mod),
            PendingAction::Redo => {
                if REDO_CTRL_Y.load(Ordering::Relaxed) {
                    push_key_tap(raw, Key::Y, ctrl_mod);
                } else {
                    push_key_tap(raw, Key::Z, ctrl_shift_mod);
                }
            }
            PendingAction::Cut { text_mode } => {
                if text_mode {
                    raw.events.push(egui::Event::Cut);
                } else {
                    push_key_tap(raw, Key::X, ctrl_mod);
                }
            }
            PendingAction::Copy { text_mode } => {
                if text_mode {
                    raw.events.push(egui::Event::Copy);
                } else {
                    push_key_tap(raw, Key::C, ctrl_mod);
                }
            }
            PendingAction::Paste => push_key_tap(raw, Key::V, ctrl_mod),
            PendingAction::Find => push_key_tap(raw, Key::F, ctrl_mod),
            PendingAction::Delete => push_key_tap(raw, Key::Delete, Modifiers::NONE),
        }
    }
}

/// Legacy static compact check (narrow screen fallback when unmeasured).
pub fn is_compact(ctx: &egui::Context) -> bool {
    ctx.content_rect().width() < 640.0
}

fn bar_disabled() -> bool {
    option_env!("ARTCRAFT_NO_BUTTONS").is_some()
        || hardware_keyboard_connected()
        || enabled_mask() == 0
}

/// Width needed for enabled full text+icon buttons.
pub fn modifier_bar_width_full() -> f32 {
    if bar_disabled() {
        return 0.0;
    }
    let mask = enabled_mask();
    let mut sum = 0.0f32;
    let mut count = 0u32;
    for b in &BUTTONS {
        if (mask & b.bit) != 0 {
            sum += b.est_full_w;
            count += 1;
        }
    }
    if count == 0 {
        0.0
    } else if mask == DEFAULT_MASK {
        210.0
    } else {
        sum + 10.0 * (count.saturating_sub(1)) as f32 + 12.0
    }
}

/// Width needed for enabled compact square icon-only buttons.
pub fn modifier_bar_width_compact() -> f32 {
    if bar_disabled() {
        return 0.0;
    }
    let count = (enabled_mask() & ((1 << 11) - 1)).count_ones();
    if count == 0 {
        0.0
    } else {
        24.0 * count as f32 + 2.0 * (count.saturating_sub(1)) as f32
    }
}

/// Returns whether the given topbar (`id`) detected tight horizontal space on the last frame.
pub fn is_tight(ctx: &egui::Context, id: &str) -> bool {
    ctx.data(|d| d.get_temp::<bool>(egui::Id::new(("topbar_mod_tight", id))))
        .unwrap_or(false)
}

/// Records measured natural width of the left bar and updates whether `id` lacks room for
/// left controls + `right_reserved_w` + enabled full text+icon buttons inside `bar_width`.
pub fn update_tight_measured(
    ctx: &egui::Context,
    id: &str,
    bar_width: f32,
    measured_left_w: Option<f32>,
    right_reserved_w: f32,
) -> bool {
    let w_key = egui::Id::new(("topbar_mod_left_w", id));
    let prev_lw = ctx.data(|d| d.get_temp::<f32>(w_key));
    let left_w = if let Some(lw) = measured_left_w.filter(|w| *w > 0.0) {
        if prev_lw.is_none_or(|p| (p - lw).abs() > 0.5) {
            ctx.data_mut(|d| d.insert_temp(w_key, lw));
        }
        lw
    } else {
        prev_lw.unwrap_or(0.0)
    };
    let mod_full = modifier_bar_width_full();
    // Hysteresis: enter tight when the full bar overflows, leave only with slack to
    // spare. Without it the form flips frame-to-frame near the threshold (the left
    // width is measured from a layout the buttons themselves just changed), making
    // the buttons disappear/reappear while resizing.
    let needed = left_w + right_reserved_w + mod_full + 12.0;
    let key = egui::Id::new(("topbar_mod_tight", id));
    let prev = ctx.data(|d| d.get_temp::<bool>(key)).unwrap_or(false);
    let tight = if prev {
        needed > bar_width - 32.0
    } else {
        needed > bar_width
    };
    if mod_full <= 0.0 || left_w <= 0.0 {
        let key0 = egui::Id::new(("topbar_mod_tight", id));
        if ctx.data(|d| d.get_temp::<bool>(key0)) != Some(false) {
            ctx.data_mut(|d| d.insert_temp(key0, false));
        }
        return false;
    }
    if prev != tight {
        ctx.data_mut(|d| d.insert_temp(key, tight));
        ctx.request_repaint();
    }
    tight
}

/// Convenience wrapper when `left_content_w` is always directly measurable on every frame.
pub fn update_tight(
    ctx: &egui::Context,
    id: &str,
    bar_width: f32,
    left_content_w: f32,
    right_reserved_w: f32,
) -> bool {
    update_tight_measured(ctx, id, bar_width, Some(left_content_w), right_reserved_w)
}

/// Width reserved for topbar buttons on the right side of the given topbar (`id`).
pub fn modifier_bar_width_for(ctx: &egui::Context, id: &str) -> f32 {
    if is_tight(ctx, id) {
        modifier_bar_width_compact()
    } else {
        modifier_bar_width_full()
    }
}

/// Width reserved for the topbar buttons on the right side of a topbar.
pub fn modifier_bar_width(ctx: &egui::Context) -> f32 {
    if is_compact(ctx) {
        modifier_bar_width_compact()
    } else {
        modifier_bar_width_full()
    }
}

fn queue_action(action: PendingAction, ctx: &egui::Context) {
    if let Ok(mut q) = PENDING_ACTIONS.lock() {
        q.push(action);
    }
    ctx.request_repaint();
}

fn render_spec_button(ui: &mut Ui, spec: &TopbarButtonSpec, compact: bool) {
    let label = if compact { spec.icon } else { spec.full_label };
    match spec.bit {
        BIT_SPACE => {
            render_toggle_button(ui, label, &SPACE_ACTIVE, compact);
        }
        BIT_SHIFT => {
            render_toggle_button(ui, label, &SHIFT_ACTIVE, compact);
        }
        BIT_CTRL => {
            render_toggle_button(ui, label, &CTRL_ACTIVE, compact);
        }
        BIT_ALT => {
            render_toggle_button(ui, label, &ALT_ACTIVE, compact);
        }
        _ => {
            if render_action_button(ui, spec.bit, label, compact).clicked() {
                let text_mode = ui.ctx().egui_wants_keyboard_input();
                let act = match spec.bit {
                    BIT_UNDO => PendingAction::Undo,
                    BIT_REDO => PendingAction::Redo,
                    BIT_CUT => PendingAction::Cut { text_mode },
                    BIT_COPY => PendingAction::Copy { text_mode },
                    BIT_PASTE => PendingAction::Paste,
                    BIT_FIND => PendingAction::Find,
                    BIT_DELETE => PendingAction::Delete,
                    _ => return,
                };
                queue_action(act, ui.ctx());
            }
        }
    }
}

/// Renders enabled topbar buttons in either full (`label`) or compact square icon-only mode.
pub fn render_topbar_modifiers_for(ui: &mut Ui, compact: bool) {
    if bar_disabled() {
        return;
    }
    ensure_modifier_fonts(ui.ctx());
    // A rotation (or any window resize) reaches the first pass before the title bar has
    // remeasured its trailing room, so the buttons can be laid out against the previous width
    // and end up past the window's edge. Ask one more pass so they are placed for the new size;
    // the apps idle otherwise and the wrong layout would stick until the next touch.
    let size = ui.ctx().content_rect().size();
    let size_id = egui::Id::new("artcraft_topbar_row_size");
    if ui.ctx().data(|d| d.get_temp::<egui::Vec2>(size_id)) != Some(size) {
        ui.ctx().data_mut(|d| d.insert_temp(size_id, size));
        ui.ctx().request_repaint();
    }
    let mask = enabled_mask();
    let rtl = ui.layout().prefer_right_to_left();

    if compact {
        ui.spacing_mut().item_spacing.x = 2.0;
        ui.spacing_mut().button_padding = vec2(0.0, 0.0);
    } else {
        ui.spacing_mut().item_spacing.x = 6.0;
        ui.spacing_mut().button_padding = vec2(6.0, 3.0);
        ui.add_space(4.0);
    }

    if rtl {
        for spec in BUTTONS.iter().rev() {
            if (mask & spec.bit) != 0 {
                render_spec_button(ui, spec, compact);
            }
        }
    } else {
        for spec in &BUTTONS {
            if (mask & spec.bit) != 0 {
                render_spec_button(ui, spec, compact);
            }
        }
    }

    if !compact {
        ui.add_space(4.0);
    }
}

/// Renders enabled topbar buttons inline, auto-detecting compact mode from available width.
pub fn render_topbar_modifiers(ui: &mut Ui) {
    let full_w = modifier_bar_width_full();
    let compact = is_compact(ui.ctx()) || (full_w > 0.0 && ui.available_width() < full_w);
    render_topbar_modifiers_for(ui, compact);
}

/// Renders enabled topbar buttons docked on the right side of a UI row.
pub fn render_topbar_modifiers_for_right(ui: &mut Ui, compact: bool) {
    if bar_disabled() {
        return;
    }
    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
        render_topbar_modifiers_for(ui, compact);
    });
}

/// Renders enabled topbar buttons docked on the right side of a UI row.
pub fn render_topbar_modifiers_right(ui: &mut Ui) {
    if bar_disabled() {
        return;
    }
    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
        render_topbar_modifiers(ui);
    });
}

/// Renders enabled topbar buttons at a specific coordinate inside a parent container.
pub fn render_topbar_modifiers_at_for(ui: &mut Ui, pos: Pos2, compact: bool) {
    let w = if compact {
        modifier_bar_width_compact()
    } else {
        modifier_bar_width_full()
    };
    if w <= 0.0 {
        return;
    }
    let rect = Rect::from_min_size(pos, vec2(w, 26.0));
    ui.scope_builder(
        egui::UiBuilder::new()
            .max_rect(rect)
            .layout(egui::Layout::right_to_left(egui::Align::Center)),
        |ui| {
            // The bar's own slot may clip to a width measured before a rotation; the buttons
            // are placed against the window, so they take the window's clip too.
            ui.set_clip_rect(ui.ctx().content_rect());
            render_topbar_modifiers_for(ui, compact);
        },
    );
}

/// Renders enabled topbar buttons at a specific coordinate inside a parent container.
pub fn render_topbar_modifiers_at(ui: &mut Ui, pos: Pos2) {
    render_topbar_modifiers_at_for(ui, pos, is_compact(ui.ctx()));
}

/// Renders the enabled buttons pinned to the live window's top-right on the bar's row, for a
/// title bar's trailing slot. The slot's width can still be the previous layout's for a pass after
/// a rotation (the bar's end region is measured a pass ahead), which placed the buttons against a
/// stale edge and pushed some of them off screen; the live content rect cannot be stale. The slot
/// clips its child, so the buttons take the window's own clip.
pub fn render_topbar_modifiers_pinned(ui: &mut Ui, compact: bool) {
    if bar_disabled() {
        return;
    }
    let w = if compact {
        modifier_bar_width_compact()
    } else {
        modifier_bar_width_full()
    };
    if w <= 0.0 {
        return;
    }
    let bar = ui.max_rect();
    let right = ui.ctx().content_rect().right();
    let pos = Pos2::new(right - w - 8.0, bar.center().y - 13.0);
    let rect = Rect::from_min_size(pos, vec2(w, 26.0));
    // A Ui of its own, not a child of the bar's slot: a child is measured into the bar's
    // layout, and the buttons placed against the window edge would make the slot claim most
    // of the bar - the menu bar then collapses to its "..." overflow though there is room.
    // This one paints and interacts on the same layer without being part of the bar's layout.
    let mut buttons = Ui::new(
        ui.ctx().clone(),
        ui.id()
            .with(("artcraft_pinned_modifiers", compact, w.to_bits())),
        egui::UiBuilder::new()
            .max_rect(rect)
            .layout(egui::Layout::right_to_left(egui::Align::Center))
            .layer_id(ui.layer_id()),
    );
    buttons.set_clip_rect(ui.ctx().content_rect());
    render_topbar_modifiers_for(&mut buttons, compact);
}

/// Settings panel UI allowing the user to toggle each of the 11 topbar buttons.
pub fn settings_ui(ui: &mut Ui) {
    if option_env!("ARTCRAFT_NO_BUTTONS").is_some() {
        return;
    }
    ensure_modifier_fonts(ui.ctx());
    let mut mask = enabled_mask();
    let old = mask;
    egui::Grid::new("artcraft_topbar_buttons_settings")
        .num_columns(2)
        .spacing([18.0, 6.0])
        .show(ui, |ui| {
            for (i, spec) in BUTTONS.iter().enumerate() {
                let mut on = (mask & spec.bit) != 0;
                if ui.checkbox(&mut on, spec.settings_label).changed() {
                    if on {
                        mask |= spec.bit;
                    } else {
                        mask &= !spec.bit;
                    }
                }
                if i % 2 == 1 {
                    ui.end_row();
                }
            }
            if ui.button("Reset Defaults").clicked() {
                mask = DEFAULT_MASK;
            }
            ui.end_row();
        });
    if mask != old {
        set_enabled_mask(mask);
        ui.ctx().request_repaint();
    }
}

fn lerp_u8(a: u8, b: u8, t: f32) -> u8 {
    (a as f32 + (b as f32 - a as f32) * t)
        .round()
        .clamp(0.0, 255.0) as u8
}

fn lerp_color_premul(a: Color32, b: Color32, t: f32) -> Color32 {
    Color32::from_rgba_premultiplied(
        lerp_u8(a.r(), b.r(), t),
        lerp_u8(a.g(), b.g(), t),
        lerp_u8(a.b(), b.b(), t),
        lerp_u8(a.a(), b.a(), t),
    )
}

/// How long an action button stays coloured after a tap, in seconds.
const ACTION_FLASH_SECS: f64 = 0.160;

/// Whether any one-shot action button is inside its flash window right now. Hosts whose
/// title bar is a version-cached region (PhotoCraft) include this in the region version:
/// the click runs the region (input reaches it), but while the version holds the shell
/// replays the last run instead of re-running the bar, so without it the blue pill would
/// stay painted until some unrelated change re-rendered the bar. Toggling this in the
/// version makes the bar re-run when the flash starts and, crucially, when it ends.
pub fn any_action_flash_active(ctx: &egui::Context) -> bool {
    let now = ctx.input(|i| i.time);
    BUTTONS.iter().any(|b| {
        !matches!(b.bit, BIT_SPACE | BIT_SHIFT | BIT_CTRL | BIT_ALT)
            && ctx
                .data(|d| d.get_temp::<f64>(egui::Id::new(("topbar_action_highlight", b.bit))))
                .map_or(false, |until| now < until)
    })
}

fn render_action_button(ui: &mut Ui, bit: u32, label: &str, compact: bool) -> Response {
    let visuals = ui.visuals().clone();
    let anim_id = egui::Id::new(("topbar_action_highlight", bit));
    let now = ui.input(|i| i.time);
    // A tap fires the action once and shows a coloured pill for a moment (white on the accent
    // fill, as the latched modifiers do). It is never a key held down, so the colour must not
    // outlive the press: a release that misses the widget used to leave Undo/Redo lit and keep
    // asking for frames.
    let flash_until = ui.ctx().data(|d| d.get_temp::<f64>(anim_id)).unwrap_or(0.0);

    // Lay the button out before choosing its colours: a click on this very pass shows the
    // full pill at once instead of a frame later.
    let resp = allocate_topbar_button(ui, label, compact);
    let clicked = resp.clicked();
    let flash = now < flash_until;
    // Undo, Delete and the other one-shot actions stay fully blue for their short flash
    // after the finger lifts, then drop it: a fade read as a snap on the phone.
    let highlight_t = if clicked || flash { 1.0 } else { 0.0 };

    let (base_bg, base_fg, base_stroke) = if compact {
        (
            Color32::TRANSPARENT,
            visuals.strong_text_color(),
            Stroke::NONE,
        )
    } else {
        (
            Color32::TRANSPARENT,
            visuals.strong_text_color(),
            Stroke::NONE,
        )
    };

    let (bg_fill, fg_color, stroke) = if highlight_t > 0.0 {
        (
            lerp_color_premul(base_bg, visuals.selection.bg_fill, highlight_t),
            lerp_color_premul(base_fg, Color32::WHITE, highlight_t),
            if compact && highlight_t < 1.0 {
                Stroke::new(
                    base_stroke.width,
                    lerp_color_premul(base_stroke.color, Color32::TRANSPARENT, highlight_t),
                )
            } else {
                Stroke::NONE
            },
        )
    } else {
        (base_bg, base_fg, base_stroke)
    };
    paint_topbar_button_at(ui, resp.rect, label, bg_fill, fg_color, stroke);

    if clicked {
        let next_flash_until = (now + ACTION_FLASH_SECS).max(flash_until);
        ui.ctx()
            .data_mut(|d| d.insert_temp(anim_id, next_flash_until));
        // Schedule the frame that ends the flash. Without this the click frame's own check
        // below still sees the old (expired) flash_until and schedules nothing, so the blue
        // pill stays on screen until some later input happens to draw a frame.
        ui.ctx()
            .request_repaint_after(std::time::Duration::from_millis(
                (ACTION_FLASH_SECS * 1000.0) as u64,
            ));
    } else if now < flash_until {
        // Keep the 160 ms flash filling until it ends; time-driven, so it always ends.
        let remaining_ms = if now < flash_until {
            ((flash_until - now) * 1000.0) as u64
        } else {
            16
        };
        ui.ctx()
            .request_repaint_after(std::time::Duration::from_millis(
                remaining_ms.min(16).max(1),
            ));
    }

    resp
}

/// Allocates an action button of the size its label asks for, without painting it.
fn allocate_topbar_button(ui: &mut Ui, label: &str, compact: bool) -> Response {
    let font_id = egui::TextStyle::Button.resolve(ui.style());
    let galley = ui
        .painter()
        .layout_no_wrap(label.to_string(), font_id, Color32::WHITE);
    let pad = if compact {
        vec2(4.0, 2.0)
    } else {
        vec2(8.0, 4.0)
    };
    let min_size = if compact {
        vec2(24.0, 24.0)
    } else {
        vec2(40.0, 32.0)
    };
    let size = (galley.size() + pad * 2.0).max(min_size);
    ui.allocate_exact_size(size, egui::Sense::click()).1
}

fn paint_topbar_button(
    ui: &mut Ui,
    label: &str,
    bg_fill: Color32,
    fg_color: Color32,
    stroke: Stroke,
    compact: bool,
) -> Response {
    let resp = allocate_topbar_button(ui, label, compact);
    paint_topbar_button_at(ui, resp.rect, label, bg_fill, fg_color, stroke);
    resp
}

fn paint_topbar_button_at(
    ui: &mut Ui,
    rect: Rect,
    label: &str,
    bg_fill: Color32,
    fg_color: Color32,
    stroke: Stroke,
) {
    if !ui.is_rect_visible(rect) {
        return;
    }
    let radius = CornerRadius::same(4);
    ui.painter().rect_filled(rect, radius, bg_fill);
    if stroke != Stroke::NONE {
        ui.painter()
            .rect_stroke(rect, radius, stroke, egui::StrokeKind::Inside);
    }
    let font_id = egui::TextStyle::Button.resolve(ui.style());
    let galley = ui
        .painter()
        .layout_no_wrap(label.to_string(), font_id.clone(), fg_color);
    let ink_center = galley
        .rows
        .first()
        .map(|row| row.visuals.mesh_bounds)
        .filter(|bounds| bounds.width() > 0.0 && bounds.height() > 0.0)
        .map(|bounds| bounds.center());
    match ink_center {
        Some(ink_center) => {
            let pos = rect.center() - (ink_center - galley.rect.min);
            ui.painter().galley(pos, galley, Color32::TRANSPARENT);
        }
        None => {
            ui.painter().text(
                rect.center(),
                egui::Align2::CENTER_CENTER,
                label,
                font_id,
                fg_color,
            );
        }
    }
}

fn render_toggle_button(ui: &mut Ui, label: &str, state: &AtomicBool, compact: bool) -> Response {
    let active = state.load(Ordering::Relaxed);
    let visuals = ui.visuals().clone();

    let (bg_fill, fg_color, stroke) = if active {
        (visuals.selection.bg_fill, Color32::WHITE, Stroke::NONE)
    } else if compact {
        (
            Color32::TRANSPARENT,
            visuals.strong_text_color(),
            Stroke::NONE,
        )
    } else {
        (
            Color32::TRANSPARENT,
            visuals.strong_text_color(),
            Stroke::NONE,
        )
    };

    let resp = paint_topbar_button(ui, label, bg_fill, fg_color, stroke, compact);
    if resp.clicked() {
        let new_state = !active;
        state.store(new_state, Ordering::Relaxed);
        ui.ctx().request_repaint();
    }
    resp
}

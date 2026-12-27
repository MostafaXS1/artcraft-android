use crate::window::AndroidWindowInner;
use android_activity::input::{
    Axis, Button, ButtonState, InputEvent, KeyAction, KeyCharacterMap, KeyMapChar, Keycode,
    MetaState, MotionAction, Source, ToolType,
};
use android_activity::{AndroidApp, InputStatus};
use gpui::{
    KeyDownEvent, KeyUpEvent, Keystroke, Modifiers, ModifiersChangedEvent, MouseButton,
    MouseDownEvent, MouseExitEvent, MouseMoveEvent, MouseUpEvent, NavigationDirection, Pixels,
    PlatformInput, Point, ScrollDelta, ScrollEvent, ScrollSource, TouchPhase, point, px,
};
use std::cell::Cell;
use std::collections::HashMap;
use std::time::Instant;

/// Distance (logical px) a touch may travel before it stops being a tap and
/// becomes a scroll.
const TOUCH_SLOP: f32 = 8.0;
const DOUBLE_TAP_MILLIS: u128 = 400;
const DOUBLE_TAP_DISTANCE: f32 = 16.0;
/// Default hold time (ms) before a stationary touch pops the right-click context menu immediately.
/// Overridden by `<HOME>/long_press_ms.txt` (135..=4000 ms; #309).
const DEFAULT_LONG_PRESS_MILLIS: u128 = 400;

fn long_press_millis() -> u128 {
    static CACHED: std::sync::atomic::AtomicU64 =
        std::sync::atomic::AtomicU64::new(DEFAULT_LONG_PRESS_MILLIS as u64);
    static LAST_READ_MS: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
    static EPOCH: std::sync::OnceLock<Instant> = std::sync::OnceLock::new();
    let now_ms = EPOCH.get_or_init(Instant::now).elapsed().as_millis() as u64;
    let prev = LAST_READ_MS.load(std::sync::atomic::Ordering::Relaxed);
    if prev == 0 || now_ms.saturating_sub(prev) >= 250 {
        LAST_READ_MS.store(now_ms.max(1), std::sync::atomic::Ordering::Relaxed);
        if let Some(val) = std::env::var_os("HOME")
            .or_else(|| std::env::var_os("XDG_DATA_HOME"))
            .map(|h| std::path::PathBuf::from(h).join("long_press_ms.txt"))
            .and_then(|p| std::fs::read_to_string(p).ok())
            .and_then(|s| s.trim().parse::<u64>().ok())
        {
            CACHED.store(val.clamp(135, 4000), std::sync::atomic::Ordering::Relaxed);
        }
    }
    CACHED.load(std::sync::atomic::Ordering::Relaxed) as u128
}

pub(crate) struct ClickState {
    last_position: Point<Pixels>,
    last_time: Option<Instant>,
    current_count: usize,
}

impl Default for ClickState {
    fn default() -> Self {
        Self {
            last_position: Point::default(),
            last_time: None,
            current_count: 0,
        }
    }
}

impl ClickState {
    fn register_click(&mut self, position: Point<Pixels>) -> usize {
        let now = Instant::now();
        let distance = ((f32::from(position.x) - f32::from(self.last_position.x)).powi(2)
            + (f32::from(position.y) - f32::from(self.last_position.y)).powi(2))
        .sqrt();

        let within_double_tap = self
            .last_time
            .is_some_and(|last| now.duration_since(last).as_millis() < DOUBLE_TAP_MILLIS);
        if within_double_tap && distance < DOUBLE_TAP_DISTANCE {
            self.current_count += 1;
        } else {
            self.current_count = 1;
        }

        self.last_position = position;
        self.last_time = Some(now);
        self.current_count
    }

    /// The click count a press at `position` would receive, without consuming it.
    fn predicted_click_count(&self, position: Point<Pixels>) -> usize {
        let now = Instant::now();
        let distance = ((f32::from(position.x) - f32::from(self.last_position.x)).powi(2)
            + (f32::from(position.y) - f32::from(self.last_position.y)).powi(2))
        .sqrt();
        let within = self
            .last_time
            .is_some_and(|last| now.duration_since(last).as_millis() < DOUBLE_TAP_MILLIS)
            && distance < DOUBLE_TAP_DISTANCE;
        if within {
            self.current_count + 1
        } else {
            1
        }
    }
}

fn mouse_button_from_android(button: Button) -> Option<MouseButton> {
    match button {
        Button::Primary | Button::StylusPrimary => Some(MouseButton::Left),
        Button::Secondary | Button::StylusSecondary => Some(MouseButton::Right),
        Button::Tertiary => Some(MouseButton::Middle),
        Button::Back => Some(MouseButton::Navigate(NavigationDirection::Back)),
        Button::Forward => Some(MouseButton::Navigate(NavigationDirection::Forward)),
        _ => None,
    }
}

thread_local! {
    /// The mouse buttons held at the previous pointer event (input arrives on one thread).
    static LAST_BUTTON_STATE: Cell<u32> = const { Cell::new(0) };
}

/// The button a BUTTON_PRESS or BUTTON_RELEASE is about. MotionEvent.getActionButton() has been
/// in Java since API 23, but the NDK's AMotionEvent_getActionButton only since API 33: linking it
/// stops the native library loading at all on Android 9 to 12 ("cannot locate symbol"). The
/// button is the one whose bit changed in the button state since the previous event.
fn action_button(action: MotionAction, state: ButtonState) -> Button {
    let previous = LAST_BUTTON_STATE.with(|last| last.replace(state.0));
    let changed = match action {
        MotionAction::ButtonPress => state.0 & !previous,
        MotionAction::ButtonRelease => previous & !state.0,
        _ => 0,
    };
    // The lowest changed bit; 0 (nothing changed) maps to no button.
    Button::from(changed & changed.wrapping_neg())
}

fn pressed_mouse_button(state: ButtonState) -> Option<MouseButton> {
    if state.primary() || state.stylus_primary() {
        Some(MouseButton::Left)
    } else if state.secondary() || state.stylus_secondary() {
        Some(MouseButton::Right)
    } else if state.teriary() {
        Some(MouseButton::Middle)
    } else if state.back() {
        Some(MouseButton::Navigate(NavigationDirection::Back))
    } else if state.forward() {
        Some(MouseButton::Navigate(NavigationDirection::Forward))
    } else {
        None
    }
}

fn is_mouse_motion(motion_event: &android_activity::input::MotionEvent<'_>) -> bool {
    if matches!(
        motion_event.source(),
        Source::Mouse | Source::MouseRelative | Source::Touchpad | Source::Trackball
    ) {
        return true;
    }
    let index = motion_event.pointer_index();
    index < motion_event.pointer_count()
        && motion_event.pointer_at_index(index).tool_type() == ToolType::Mouse
}

fn press_mouse(
    window: &AndroidWindowInner,
    button: MouseButton,
    position: Point<Pixels>,
    modifiers: Modifiers,
) {
    if *window.mouse_pressed.borrow() == Some(button) {
        return;
    }
    let click_count = if button == MouseButton::Left {
        window.click_state.borrow_mut().register_click(position)
    } else {
        1
    };
    *window.mouse_pressed.borrow_mut() = Some(button);
    window.mouse_click_count.set(click_count);
    window.dispatch_input(PlatformInput::MouseMove(MouseMoveEvent {
        position,
        pressed_button: None,
        modifiers,
    }));
    window.dispatch_input(PlatformInput::MouseDown(MouseDownEvent {
        button,
        position,
        modifiers,
        click_count,
        first_mouse: false,
    }));
}

fn release_mouse(
    window: &AndroidWindowInner,
    button: MouseButton,
    position: Point<Pixels>,
    modifiers: Modifiers,
) {
    let click_count = if button == MouseButton::Left {
        window.mouse_click_count.get().max(1)
    } else {
        1
    };
    window.mouse_pressed.replace(None);
    window.dispatch_input(PlatformInput::MouseUp(MouseUpEvent {
        button,
        position,
        modifiers,
        click_count,
    }));
}

fn handle_mouse_motion(
    motion_event: &android_activity::input::MotionEvent<'_>,
    window: &AndroidWindowInner,
    position: Point<Pixels>,
) -> InputStatus {
    let modifiers = with_held_modifiers(modifiers_from_meta_state(motion_event.meta_state()));
    {
        let mut state = window.state.borrow_mut();
        state.modifiers = modifiers;
        state.capslock = gpui::Capslock {
            on: motion_event.meta_state().caps_lock_on(),
        };
    }
    // Once per event, so the remembered button state follows every mouse event.
    let changed_button = action_button(motion_event.action(), motion_event.button_state());
    match motion_event.action() {
        MotionAction::HoverEnter => {
            window.set_hovered(true);
            window.dispatch_input(PlatformInput::MouseMove(MouseMoveEvent {
                position,
                pressed_button: None,
                modifiers,
            }));
        }
        MotionAction::HoverExit => {
            window.set_hovered(false);
            window.dispatch_input(PlatformInput::MouseExited(MouseExitEvent {
                position,
                pressed_button: None,
                modifiers,
            }));
        }
        MotionAction::HoverMove => {
            window.dispatch_input(PlatformInput::MouseMove(MouseMoveEvent {
                position,
                pressed_button: None,
                modifiers,
            }));
        }
        MotionAction::Down => {
            let button = mouse_button_from_android(changed_button)
                .or_else(|| pressed_mouse_button(motion_event.button_state()))
                .unwrap_or(MouseButton::Left);
            press_mouse(window, button, position, modifiers);
        }
        MotionAction::ButtonPress => {
            let button = mouse_button_from_android(changed_button)
                .or_else(|| pressed_mouse_button(motion_event.button_state()))
                .unwrap_or(MouseButton::Left);
            press_mouse(window, button, position, modifiers);
        }
        MotionAction::Move => {
            let pressed = pressed_mouse_button(motion_event.button_state())
                .or(*window.mouse_pressed.borrow());
            *window.mouse_pressed.borrow_mut() = pressed;
            window.dispatch_input(PlatformInput::MouseMove(MouseMoveEvent {
                position,
                pressed_button: pressed,
                modifiers,
            }));
        }
        MotionAction::Up => {
            let button = mouse_button_from_android(changed_button)
                .or(*window.mouse_pressed.borrow())
                .unwrap_or(MouseButton::Left);
            release_mouse(window, button, position, modifiers);
        }
        MotionAction::ButtonRelease => {
            let button = mouse_button_from_android(changed_button)
                .or(*window.mouse_pressed.borrow())
                .unwrap_or(MouseButton::Left);
            release_mouse(window, button, position, modifiers);
        }
        MotionAction::Scroll => {
            let pointer = motion_event.pointer_at_index(motion_event.pointer_index());
            let vertical = pointer.axis_value(Axis::Vscroll);
            let horizontal = pointer.axis_value(Axis::Hscroll);
            let vertical = if vertical.is_finite() { vertical } else { 0.0 };
            let horizontal = if horizontal.is_finite() { horizontal } else { 0.0 };
            if vertical != 0.0 || horizontal != 0.0 {
                window.dispatch_input(PlatformInput::Scroll(ScrollEvent {
                    position,
                    delta: ScrollDelta::Lines(Point {
                        x: horizontal,
                        y: vertical,
                    }),
                    modifiers,
                    touch_phase: TouchPhase::Moved,
                    source: ScrollSource::Pointer,
                }));
            }
        }
        MotionAction::Cancel => {
            if let Some(button) = window.mouse_pressed.replace(None) {
                window.dispatch_input(PlatformInput::MouseUp(MouseUpEvent {
                    button,
                    position,
                    modifiers,
                    click_count: 1,
                }));
            }
        }
        _ => return InputStatus::Unhandled,
    }
    InputStatus::Handled
}

/// Single-finger gesture recognizer. GPUI has no touch event variants, so we
/// synthesize: a tap becomes MouseDown + MouseUp, and a drag past the slop
/// becomes a Scroll stream with touch phases (content follows the finger).
#[derive(Default)]
pub(crate) enum TouchGesture {
    #[default]
    None,
    Pending {
        start: Point<Pixels>,
        last: Point<Pixels>,
        started: Instant,
        on_sash: bool,
    },
    Scrolling {
        last: Point<Pixels>,
    },
    /// A drag (double-tap selection or resize sash); moves dispatch Left drag events.
    Selecting,
    /// Long press already fired a synthetic right-click; ignore move/up until lift.
    RightClicked,
}

fn dispatch_right_click(
    window: &AndroidWindowInner,
    position: Point<Pixels>,
    modifiers: Modifiers,
) {
    window.dispatch_input(PlatformInput::MouseMove(MouseMoveEvent {
        position,
        pressed_button: None,
        modifiers,
    }));
    window.dispatch_input(PlatformInput::MouseDown(MouseDownEvent {
        button: MouseButton::Right,
        position,
        modifiers,
        click_count: 1,
        first_mouse: false,
    }));
    window.dispatch_input(PlatformInput::MouseUp(MouseUpEvent {
        button: MouseButton::Right,
        position,
        modifiers,
        click_count: 1,
    }));
}

pub(crate) fn check_long_press(
    window: &AndroidWindowInner,
    gesture: &mut TouchGesture,
) -> bool {
    let TouchGesture::Pending {
        start,
        started,
        on_sash: false,
        ..
    } = gesture
    else {
        return false;
    };
    if started.elapsed().as_millis() < long_press_millis() {
        return false;
    }
    let position = *start;
    let modifiers = window.state.borrow().modifiers;
    dispatch_right_click(window, position, modifiers);
    *gesture = TouchGesture::RightClicked;
    true
}

pub(crate) fn handle_input_event(
    event: &InputEvent<'_>,
    window: &AndroidWindowInner,
    gesture: &mut TouchGesture,
    key_maps: &mut HashMap<i32, KeyCharacterMap>,
    app: &AndroidApp,
    pointer_icon: &Cell<i32>,
) -> InputStatus {
    match event {
        InputEvent::MotionEvent(motion_event) => {
            if matches!(
                motion_event.action(),
                MotionAction::Down | MotionAction::PointerDown
            ) {
                crate::webview_bridge::touch_down();
            }
            let scale = window.state.borrow().scale_factor;
            let pointer_index = motion_event.pointer_index();
            let pointer = motion_event.pointer_at_index(pointer_index);
            let safe_top = window.safe_inset_top.get() as f32;
            let position = point(
                px(pointer.x() / scale),
                px(((pointer.y() - safe_top) / scale).max(0.0)),
            );
            window.state.borrow_mut().mouse_position = position;

            if is_mouse_motion(motion_event) {
                return handle_mouse_motion(motion_event, window, position);
            }
            let modifiers = with_held_modifiers(modifiers_from_meta_state(motion_event.meta_state()));

            match motion_event.action() {
                MotionAction::Down => {
                    let was_hovered = window.hovered.get();
                    window.set_hovered(true);
                    window.dispatch_input(PlatformInput::MouseMove(MouseMoveEvent {
                        position,
                        pressed_button: None,
                        modifiers,
                    }));
                    window.request_frame(true);
                    // PointerIcon 1014..=1017 are horizontal/vertical/diagonal resize cursors.
                    let on_sash = matches!(pointer_icon.get(), 1014..=1017);
                    if !was_hovered {
                        window.set_hovered(false);
                    }
                    *gesture = TouchGesture::Pending {
                        start: position,
                        last: position,
                        started: Instant::now(),
                        on_sash,
                    };
                }
                MotionAction::Move => match gesture {
                    TouchGesture::Pending {
                        start,
                        last,
                        started,
                        on_sash,
                    } => {
                        let moved = ((f32::from(position.x) - f32::from(start.x)).powi(2)
                            + (f32::from(position.y) - f32::from(start.y)).powi(2))
                        .sqrt();
                        if !*on_sash
                            && moved <= TOUCH_SLOP
                            && started.elapsed().as_millis() >= long_press_millis()
                        {
                            let anchor = *start;
                            dispatch_right_click(window, anchor, modifiers);
                            *gesture = TouchGesture::RightClicked;
                        } else if moved > TOUCH_SLOP {
                            let click_count =
                                window.click_state.borrow().predicted_click_count(*start);
                            if *on_sash || click_count >= 2 {
                                // Dragging a resize sash or double-tap-dragging enters Left drag immediately.
                                let anchor = *start;
                                let click_count = if *on_sash { 1 } else { click_count };
                                window.dispatch_input(PlatformInput::MouseMove(MouseMoveEvent {
                                    position: anchor,
                                    pressed_button: None,
                                    modifiers,
                                }));
                                window.dispatch_input(PlatformInput::MouseDown(MouseDownEvent {
                                    button: MouseButton::Left,
                                    position: anchor,
                                    modifiers,
                                    click_count,
                                    first_mouse: false,
                                }));
                                window.dispatch_input(PlatformInput::MouseMove(MouseMoveEvent {
                                    position,
                                    pressed_button: Some(MouseButton::Left),
                                    modifiers,
                                }));
                                *gesture = TouchGesture::Selecting;
                            } else {
                                let delta = point(position.x - last.x, position.y - last.y);
                                let anchor = *start;
                                *gesture = TouchGesture::Scrolling { last: position };
                                window.dispatch_input(PlatformInput::Scroll(ScrollEvent {
                                    position: anchor,
                                    delta: ScrollDelta::Pixels(delta),
                                    modifiers,
                                    touch_phase: TouchPhase::Started,
                                    source: ScrollSource::Touch,
                                }));
                            }
                        } else {
                            *last = position;
                        }
                    }
                    TouchGesture::Scrolling { last } => {
                        let delta = point(position.x - last.x, position.y - last.y);
                        *last = position;
                        window.dispatch_input(PlatformInput::Scroll(ScrollEvent {
                            position,
                            delta: ScrollDelta::Pixels(delta),
                            modifiers,
                            touch_phase: TouchPhase::Moved,
                            source: ScrollSource::Touch,
                        }));
                    }
                    TouchGesture::Selecting => {
                        window.dispatch_input(PlatformInput::MouseMove(MouseMoveEvent {
                            position,
                            pressed_button: Some(MouseButton::Left),
                            modifiers,
                        }));
                    }
                    TouchGesture::RightClicked | TouchGesture::None => {}
                },
                MotionAction::Up => match std::mem::take(gesture) {
                    TouchGesture::Pending { start, started, on_sash, .. } => {
                        if !on_sash && started.elapsed().as_millis() >= long_press_millis() {
                            dispatch_right_click(window, start, modifiers);
                        } else {
                            let click_count = window.click_state.borrow_mut().register_click(start);
                            window.dispatch_input(PlatformInput::MouseMove(MouseMoveEvent {
                                position: start,
                                pressed_button: None,
                                modifiers,
                            }));
                            window.dispatch_input(PlatformInput::MouseDown(MouseDownEvent {
                                button: MouseButton::Left,
                                position: start,
                                modifiers,
                                click_count,
                                first_mouse: false,
                            }));
                            window.dispatch_input(PlatformInput::MouseUp(MouseUpEvent {
                                button: MouseButton::Left,
                                position: start,
                                modifiers,
                                click_count,
                            }));
                            // The click's focus and input handler are installed by GPUI while
                            // the next frame draws; window.draw decides whether the tap landed
                            // on a text input and shows or hides the soft keyboard there.
                            window.pending_soft_input_tap.set(Some(start));
                        }
                    }
                    TouchGesture::Scrolling { .. } => {
                        window.dispatch_input(PlatformInput::Scroll(ScrollEvent {
                            position,
                            delta: ScrollDelta::Pixels(Point::default()),
                            modifiers,
                            touch_phase: TouchPhase::Ended,
                            source: ScrollSource::Touch,
                        }));
                    }
                    TouchGesture::Selecting => {
                        window.dispatch_input(PlatformInput::MouseUp(MouseUpEvent {
                            button: MouseButton::Left,
                            position,
                            modifiers,
                            click_count: 1,
                        }));
                    }
                    TouchGesture::RightClicked | TouchGesture::None => {}
                },
                MotionAction::Cancel => {
                    if matches!(gesture, TouchGesture::Scrolling { .. }) {
                        window.dispatch_input(PlatformInput::Scroll(ScrollEvent {
                            position,
                            delta: ScrollDelta::Pixels(Point::default()),
                            modifiers,
                            touch_phase: TouchPhase::Ended,
                            source: ScrollSource::Touch,
                        }));
                    } else if matches!(gesture, TouchGesture::Selecting) {
                        window.dispatch_input(PlatformInput::MouseUp(MouseUpEvent {
                            button: MouseButton::Left,
                            position,
                            modifiers,
                            click_count: 1,
                        }));
                    }
                    *gesture = TouchGesture::None;
                }
                _ => return InputStatus::Unhandled,
            }
            InputStatus::Handled
        }
        InputEvent::KeyEvent(key_event) => {
            let keycode = key_event.key_code();
            let Some(key) = keycode_to_key(keycode) else {
                return InputStatus::Unhandled;
            };
            let meta_state = key_event.meta_state();
            track_held_modifier(keycode, key_event.action());
            let modifiers = with_held_modifiers(modifiers_from_meta_state(meta_state));

            {
                let mut state = window.state.borrow_mut();
                state.modifiers = modifiers;
                state.capslock = gpui::Capslock {
                    on: meta_state.caps_lock_on(),
                };
            }
            window.dispatch_input(PlatformInput::ModifiersChanged(ModifiersChangedEvent {
                modifiers,
                capslock: gpui::Capslock {
                    on: meta_state.caps_lock_on(),
                },
            }));

            if key.is_empty() {
                return InputStatus::Handled;
            }

            let key_char = key_char_for(key_event.device_id(), keycode, meta_state, key_maps, app);
            let keystroke = Keystroke {
                modifiers,
                key: key.to_owned(),
                key_char: key_char.clone(),
            };

            match key_event.action() {
                KeyAction::Down => {
                    let result = window.dispatch_input(PlatformInput::KeyDown(KeyDownEvent {
                        keystroke,
                        is_held: false,
                        prefer_character_input: false,
                    }));

                    let propagate = result.is_none_or(|result| result.propagate);
                    if keycode == Keycode::Back {
                        if propagate {
                            crate::platform::move_task_to_back(app);
                        }
                        return InputStatus::Handled;
                    }
                    if propagate
                        && modifiers.is_subset_of(&Modifiers::shift())
                        && let Some(text) = key_char
                    {
                        window.with_input_handler(|handler| {
                            handler.replace_text_in_range(None, &text);
                        });
                    }
                    InputStatus::Handled
                }
                KeyAction::Up => {
                    window.dispatch_input(PlatformInput::KeyUp(KeyUpEvent { keystroke }));
                    InputStatus::Handled
                }
                _ => InputStatus::Unhandled,
            }
        }
        _ => InputStatus::Unhandled,
    }
}

fn key_char_for(
    device_id: i32,
    keycode: Keycode,
    meta_state: MetaState,
    key_maps: &mut HashMap<i32, KeyCharacterMap>,
    app: &AndroidApp,
) -> Option<String> {
    const VIRTUAL_KEYBOARD_DEVICE_ID: i32 = -1;

    if !key_maps.contains_key(&device_id) {
        // Some devices (e.g. the emulator's forwarded host keyboard, id 0)
        // have no per-device map; the built-in virtual keyboard map always
        // exists. Cache whichever we got under the original id.
        let map = app.device_key_character_map(device_id).or_else(|error| {
            log::info!(
                "no key character map for device {device_id} ({error:?}); \
                 falling back to the virtual keyboard map"
            );
            app.device_key_character_map(VIRTUAL_KEYBOARD_DEVICE_ID)
        });
        match map {
            Ok(map) => {
                key_maps.insert(device_id, map);
            }
            Err(error) => {
                log::warn!("failed to load key character map for device {device_id}: {error:?}");
                return None;
            }
        }
    }
    let map = key_maps.get(&device_id)?;
    match map.get(keycode, meta_state) {
        Ok(KeyMapChar::Unicode(character)) => Some(character.to_string()),
        Ok(_) => None,
        Err(error) => {
            log::warn!("KeyCharacterMap.get failed: {error:?}");
            None
        }
    }
}

thread_local! {
    /// Modifier keys whose key-down arrived without a matching key-up, as a bit set
    /// (1 ctrl, 2 alt, 4 shift, 8 meta).
    static HELD_MODIFIERS: Cell<u8> = const { Cell::new(0) };
}

fn modifier_bit(keycode: Keycode) -> u8 {
    match keycode {
        Keycode::CtrlLeft | Keycode::CtrlRight => 1,
        Keycode::AltLeft | Keycode::AltRight => 2,
        Keycode::ShiftLeft | Keycode::ShiftRight => 4,
        Keycode::MetaLeft | Keycode::MetaRight => 8,
        _ => 0,
    }
}

/// Some sources send the modifier key events but leave the meta state of the next key empty:
/// Android 12's `input keycombination`, and some IMEs and keyboard bridges. Remember the held
/// modifier keys so Ctrl+C still arrives as Ctrl+C there.
fn track_held_modifier(keycode: Keycode, action: KeyAction) {
    let bit = modifier_bit(keycode);
    if bit == 0 {
        return;
    }
    HELD_MODIFIERS.with(|held| match action {
        KeyAction::Down => held.set(held.get() | bit),
        KeyAction::Up => held.set(held.get() & !bit),
        _ => {}
    });
}

fn with_held_modifiers(mut modifiers: Modifiers) -> Modifiers {
    let held = HELD_MODIFIERS.with(|held| held.get());
    modifiers.control |= held & 1 != 0;
    modifiers.alt |= held & 2 != 0;
    modifiers.shift |= held & 4 != 0;
    modifiers.platform |= held & 8 != 0;
    modifiers
}

/// Forgets held modifier keys; their key-up may never arrive once the window loses focus.
pub(crate) fn clear_held_modifiers() {
    HELD_MODIFIERS.with(|held| held.set(0));
}

fn modifiers_from_meta_state(meta_state: MetaState) -> Modifiers {
    Modifiers {
        control: meta_state.ctrl_on(),
        alt: meta_state.alt_on(),
        shift: meta_state.shift_on(),
        platform: meta_state.meta_on(),
        function: meta_state.function_on(),
    }
}

/// Maps an Android keycode to GPUI's key names (see `Keystroke::parse`).
/// Returns `Some("")` for modifier keys (handled via ModifiersChanged) and
/// `None` for keys we don't handle so the OS can apply default behavior
/// (volume, back, etc.).
fn keycode_to_key(keycode: Keycode) -> Option<&'static str> {
    use Keycode::*;
    Some(match keycode {
        A => "a",
        B => "b",
        C => "c",
        D => "d",
        E => "e",
        F => "f",
        G => "g",
        H => "h",
        I => "i",
        J => "j",
        K => "k",
        L => "l",
        M => "m",
        N => "n",
        O => "o",
        P => "p",
        Q => "q",
        R => "r",
        S => "s",
        T => "t",
        U => "u",
        V => "v",
        W => "w",
        X => "x",
        Y => "y",
        Z => "z",
        Keycode0 => "0",
        Keycode1 => "1",
        Keycode2 => "2",
        Keycode3 => "3",
        Keycode4 => "4",
        Keycode5 => "5",
        Keycode6 => "6",
        Keycode7 => "7",
        Keycode8 => "8",
        Keycode9 => "9",
        Space => "space",
        Enter | NumpadEnter => "enter",
        Tab => "tab",
        Del => "backspace",
        ForwardDel => "delete",
        Escape | Back => "escape",
        DpadUp => "up",
        DpadDown => "down",
        DpadLeft => "left",
        DpadRight => "right",
        PageUp => "pageup",
        PageDown => "pagedown",
        MoveHome => "home",
        MoveEnd => "end",
        Comma => ",",
        Period => ".",
        Minus => "-",
        Equals => "=",
        LeftBracket => "[",
        RightBracket => "]",
        Backslash => "\\",
        Semicolon => ";",
        Apostrophe => "'",
        Slash => "/",
        Grave => "`",
        // Function keys: F5 runs and debugs, F2 renames, F12 goes to the definition.
        F1 => "f1",
        F2 => "f2",
        F3 => "f3",
        F4 => "f4",
        F5 => "f5",
        F6 => "f6",
        F7 => "f7",
        F8 => "f8",
        F9 => "f9",
        F10 => "f10",
        F11 => "f11",
        F12 => "f12",
        Insert => "insert",
        // The numeric keypad types its characters (NumLock on; the keypad's arrows arrive as
        // the D-pad keycodes when it is off).
        Numpad0 => "0",
        Numpad1 => "1",
        Numpad2 => "2",
        Numpad3 => "3",
        Numpad4 => "4",
        Numpad5 => "5",
        Numpad6 => "6",
        Numpad7 => "7",
        Numpad8 => "8",
        Numpad9 => "9",
        NumpadAdd | Plus => "+",
        NumpadSubtract => "-",
        NumpadMultiply | Star => "*",
        NumpadDivide => "/",
        NumpadDot => ".",
        NumpadComma => ",",
        NumpadEquals => "=",
        NumpadLeftParen => "(",
        NumpadRightParen => ")",
        At => "@",
        Pound => "#",
        ShiftLeft | ShiftRight | CtrlLeft | CtrlRight | AltLeft | AltRight | MetaLeft
        | MetaRight | CapsLock => "",
        _ => return None,
    })
}

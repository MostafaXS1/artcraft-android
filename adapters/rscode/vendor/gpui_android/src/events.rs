use crate::window::AndroidWindowInner;
use android_activity::input::{
    Axis, Button, ButtonState, InputEvent, KeyAction, KeyCharacterMap, KeyMapChar, Keycode,
    MetaState, MotionAction, MotionEvent, Pointer, Source, ToolType,
};
use android_activity::{AndroidApp, InputStatus};
use gpui::{
    KeyDownEvent, KeyUpEvent, Keystroke, Modifiers, ModifiersChangedEvent, MouseButton,
    MouseDownEvent, MouseMoveEvent, MouseUpEvent, Pixels, PlatformInput, Point, ScrollDelta,
    ScrollEvent, ScrollSource, TouchPhase, point, px,
};
use std::collections::HashMap;
use std::time::Instant;

/// Distance (logical px) a touch may travel before it stops being a tap and
/// becomes a scroll.
const TOUCH_SLOP: f32 = 8.0;
const DOUBLE_TAP_MILLIS: u128 = 400;
const DOUBLE_TAP_DISTANCE: f32 = 16.0;
/// Hold time (ms) before a stationary finger turns into a mouse drag (text selection)
/// instead of a scroll.
const LONG_PRESS_MILLIS: u128 = 500;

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
    },
    Scrolling {
        last: Point<Pixels>,
    },
    /// A long press started a mouse drag (text selection); moves extend the selection.
    Selecting,
    /// A mouse/stylus button is held (a real pointer drag: tab drag, sash resize, selection).
    /// `contact` is set when ACTION_DOWN started it: Android then also sends BUTTON_PRESS and
    /// BUTTON_RELEASE for the same button, which must not press or release it a second time.
    MouseDown { button: MouseButton, click_count: usize, contact: bool },
}

pub(crate) fn handle_input_event(
    event: &InputEvent<'_>,
    window: &AndroidWindowInner,
    gesture: &mut TouchGesture,
    key_maps: &mut HashMap<i32, KeyCharacterMap>,
    app: &AndroidApp,
) -> InputStatus {
    match event {
        InputEvent::MotionEvent(motion_event) => {
            let scale = window.state.borrow().scale_factor;
            let pointer_index = motion_event.pointer_index();
            let pointer = motion_event.pointer_at_index(pointer_index);
            let position = point(px(pointer.x() / scale), px(pointer.y() / scale));
            window.state.borrow_mut().mouse_position = position;

            let source = motion_event.source();
            let tool = pointer.tool_type();
            let mouse_like = matches!(source, Source::Mouse | Source::MouseRelative | Source::Trackball)
                || matches!(tool, ToolType::Mouse)
                || (matches!(source, Source::Touchpad) && motion_event.pointer_count() <= 1);
            let stylus_like = matches!(source, Source::Stylus | Source::BluetoothStylus)
                || matches!(tool, ToolType::Stylus | ToolType::Eraser);
            if mouse_like || stylus_like {
                handle_mouse_motion(motion_event, &pointer, position, stylus_like, gesture, window);
                return InputStatus::Handled;
            }

            match motion_event.action() {
                MotionAction::Down => {
                    *gesture = TouchGesture::Pending {
                        start: position,
                        last: position,
                        started: Instant::now(),
                    };
                }
                MotionAction::Move => match gesture {
                    TouchGesture::Pending { start, last, started } => {
                        let moved = ((f32::from(position.x) - f32::from(start.x)).powi(2)
                            + (f32::from(position.y) - f32::from(start.y)).powi(2))
                        .sqrt();
                        if started.elapsed().as_millis() >= LONG_PRESS_MILLIS {
                            // A stationary long press becomes a mouse drag so the
                            // editor selects text under the finger. Once the hold has
                            // elapsed, even a large first move selects rather than scrolls.
                            let anchor = *start;
                            window.dispatch_input(PlatformInput::MouseMove(MouseMoveEvent {
                                position: anchor,
                                pressed_button: None,
                                modifiers: Modifiers::default(),
                            }));
                            window.dispatch_input(PlatformInput::MouseDown(MouseDownEvent {
                                button: MouseButton::Left,
                                position: anchor,
                                modifiers: Modifiers::default(),
                                click_count: 1,
                                first_mouse: false,
                            }));
                            window.dispatch_input(PlatformInput::MouseMove(MouseMoveEvent {
                                position,
                                pressed_button: Some(MouseButton::Left),
                                modifiers: Modifiers::default(),
                            }));
                            *gesture = TouchGesture::Selecting;
                        } else if moved > TOUCH_SLOP {
                            let delta = point(position.x - last.x, position.y - last.y);
                            let anchor = *start;
                            *gesture = TouchGesture::Scrolling { last: position };
                            window.dispatch_input(PlatformInput::Scroll(ScrollEvent {
                                position: anchor,
                                delta: ScrollDelta::Pixels(delta),
                                modifiers: Modifiers::default(),
                                touch_phase: TouchPhase::Started,
                                source: ScrollSource::Touch,
                            }));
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
                            modifiers: Modifiers::default(),
                            touch_phase: TouchPhase::Moved,
                            source: ScrollSource::Touch,
                        }));
                    }
                    TouchGesture::Selecting => {
                        window.dispatch_input(PlatformInput::MouseMove(MouseMoveEvent {
                            position,
                            pressed_button: Some(MouseButton::Left),
                            modifiers: Modifiers::default(),
                        }));
                    }
                    TouchGesture::MouseDown { .. } | TouchGesture::None => {}
                },
                MotionAction::Up => match std::mem::take(gesture) {
                    TouchGesture::Pending { start, .. } => {
                        let click_count = window.click_state.borrow_mut().register_click(start);
                        window.dispatch_input(PlatformInput::MouseMove(MouseMoveEvent {
                            position: start,
                            pressed_button: None,
                            modifiers: Modifiers::default(),
                        }));
                        window.dispatch_input(PlatformInput::MouseDown(MouseDownEvent {
                            button: MouseButton::Left,
                            position: start,
                            modifiers: Modifiers::default(),
                            click_count,
                            first_mouse: false,
                        }));
                        window.dispatch_input(PlatformInput::MouseUp(MouseUpEvent {
                            button: MouseButton::Left,
                            position: start,
                            modifiers: Modifiers::default(),
                            click_count,
                        }));
                        // The click's focus and input handler are installed by GPUI while
                        // the next frame draws; window.draw decides whether the tap landed
                        // on a text input and shows or hides the soft keyboard there.
                        window.pending_soft_input_tap.set(Some(start));
                    }
                    TouchGesture::Scrolling { .. } => {
                        window.dispatch_input(PlatformInput::Scroll(ScrollEvent {
                            position,
                            delta: ScrollDelta::Pixels(Point::default()),
                            modifiers: Modifiers::default(),
                            touch_phase: TouchPhase::Ended,
                            source: ScrollSource::Touch,
                        }));
                    }
                    TouchGesture::Selecting => {
                        window.dispatch_input(PlatformInput::MouseUp(MouseUpEvent {
                            button: MouseButton::Left,
                            position,
                            modifiers: Modifiers::default(),
                            click_count: 1,
                        }));
                    }
                    TouchGesture::MouseDown { .. } | TouchGesture::None => {}
                },
                MotionAction::Cancel => {
                    if matches!(gesture, TouchGesture::Scrolling { .. }) {
                        window.dispatch_input(PlatformInput::Scroll(ScrollEvent {
                            position,
                            delta: ScrollDelta::Pixels(Point::default()),
                            modifiers: Modifiers::default(),
                            touch_phase: TouchPhase::Ended,
                            source: ScrollSource::Touch,
                        }));
                    } else if matches!(gesture, TouchGesture::Selecting) {
                        window.dispatch_input(PlatformInput::MouseUp(MouseUpEvent {
                            button: MouseButton::Left,
                            position,
                            modifiers: Modifiers::default(),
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
            if keycode == Keycode::Back {
                return handle_back_key(key_event.action(), window);
            }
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

/// Dispatches real pointer events for a mouse, trackpad or stylus MotionEvent. GPUI drag and
/// drop (editor tabs, sashes, selection) needs MouseDown/MouseMove(pressed)/MouseUp, not the
/// touch scroll gesture synthesized for fingers.
fn handle_mouse_motion(
    motion_event: &MotionEvent<'_>,
    pointer: &Pointer<'_>,
    position: Point<Pixels>,
    stylus: bool,
    gesture: &mut TouchGesture,
    window: &AndroidWindowInner,
) {
    let modifiers = with_held_modifiers(modifiers_from_meta_state(motion_event.meta_state()));
    let button_state = motion_event.button_state();
    let action_button = action_button(motion_event.action(), button_state);
    let held = held_mouse_button(button_state, action_button, stylus);

    match motion_event.action() {
        MotionAction::Down => {
            let button = if stylus {
                if button_state.secondary()
                    || button_state.stylus_secondary()
                    || button_state.stylus_primary()
                {
                    MouseButton::Right
                } else {
                    MouseButton::Left
                }
            } else {
                held.unwrap_or(MouseButton::Left)
            };
            let click_count = if button == MouseButton::Left {
                window.click_state.borrow_mut().register_click(position)
            } else {
                1
            };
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
            *gesture = TouchGesture::MouseDown { button, click_count, contact: true };
        }
        MotionAction::Move => {
            let (pressed, click_count) = match gesture {
                TouchGesture::MouseDown { button, click_count, .. } => (Some(*button), *click_count),
                _ => (held, 1),
            };
            if let Some(button) = pressed {
                *gesture = TouchGesture::MouseDown { button, click_count, contact: true };
            }
            window.dispatch_input(PlatformInput::MouseMove(MouseMoveEvent {
                position,
                pressed_button: pressed,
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
        MotionAction::Up => {
            let (button, click_count) = match std::mem::take(gesture) {
                TouchGesture::MouseDown { button, click_count, .. } => (button, click_count),
                _ => (held.unwrap_or(MouseButton::Left), 1),
            };
            window.dispatch_input(PlatformInput::MouseUp(MouseUpEvent {
                button,
                position,
                modifiers,
                click_count,
            }));
        }
        MotionAction::ButtonPress => {
            let button = mouse_button_from_button(action_button)
                .or(held)
                .unwrap_or(MouseButton::Left);
            // ACTION_DOWN already pressed this button; BUTTON_PRESS follows it on real mice.
            let contact_held = match gesture {
                TouchGesture::MouseDown { button: down, contact, .. } => {
                    if *down == button {
                        return;
                    }
                    *contact
                }
                _ => false,
            };
            let click_count = 1;
            window.dispatch_input(PlatformInput::MouseDown(MouseDownEvent {
                button,
                position,
                modifiers,
                click_count,
                first_mouse: false,
            }));
            // A second button pressed during a contact (right-click while dragging) is released
            // by its own BUTTON_RELEASE; the contact's button stays the one ACTION_UP releases.
            if !contact_held {
                *gesture = TouchGesture::MouseDown { button, click_count, contact: false };
            }
        }
        MotionAction::ButtonRelease => {
            let button = mouse_button_from_button(action_button)
                .or(held)
                .unwrap_or(MouseButton::Left);
            let click_count = match gesture {
                // ACTION_UP releases the button that ACTION_DOWN pressed.
                TouchGesture::MouseDown { button: down, contact: true, .. } if *down == button => return,
                TouchGesture::MouseDown { button: down, click_count, contact: false } if *down == button => {
                    let click_count = *click_count;
                    *gesture = TouchGesture::None;
                    click_count
                }
                _ => 1,
            };
            window.dispatch_input(PlatformInput::MouseUp(MouseUpEvent {
                button,
                position,
                modifiers,
                click_count,
            }));
        }
        MotionAction::Scroll => {
            let vscroll = pointer.axis_value(Axis::Vscroll);
            let hscroll = pointer.axis_value(Axis::Hscroll);
            let generic = pointer.axis_value(Axis::Scroll);
            let (x, y) = if vscroll != 0.0 || hscroll != 0.0 {
                (hscroll, vscroll)
            } else {
                (0.0, generic)
            };
            if x != 0.0 || y != 0.0 {
                window.dispatch_input(PlatformInput::Scroll(ScrollEvent {
                    position,
                    delta: ScrollDelta::Lines(point(x, y)),
                    modifiers,
                    touch_phase: TouchPhase::Moved,
                    source: ScrollSource::Pointer,
                }));
            }
        }
        MotionAction::Cancel => {
            if let TouchGesture::MouseDown { button, click_count, .. } = std::mem::take(gesture) {
                window.dispatch_input(PlatformInput::MouseUp(MouseUpEvent {
                    button,
                    position,
                    modifiers,
                    click_count,
                }));
            }
        }
        _ => {}
    }
}

thread_local! {
    /// The mouse buttons held at the previous pointer event (input arrives on one thread).
    static LAST_BUTTON_STATE: std::cell::Cell<u32> = const { std::cell::Cell::new(0) };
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

fn mouse_button_from_button(button: Button) -> Option<MouseButton> {
    match button {
        Button::Primary => Some(MouseButton::Left),
        Button::Secondary | Button::StylusPrimary | Button::StylusSecondary => {
            Some(MouseButton::Right)
        }
        Button::Tertiary => Some(MouseButton::Middle),
        Button::Back => Some(MouseButton::Navigate(gpui::NavigationDirection::Back)),
        Button::Forward => Some(MouseButton::Navigate(gpui::NavigationDirection::Forward)),
        _ => None,
    }
}

fn held_mouse_button(state: ButtonState, changed: Button, stylus: bool) -> Option<MouseButton> {
    if state.secondary() || state.stylus_secondary() {
        return Some(MouseButton::Right);
    }
    if state.teriary() {
        return Some(MouseButton::Middle);
    }
    if state.primary() {
        return Some(MouseButton::Left);
    }
    if stylus && state.stylus_primary() {
        return Some(MouseButton::Right);
    }
    mouse_button_from_button(changed)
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
    /// Whether the workbench used the current Back press as Escape (set on its key-down).
    static BACK_USED: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}

/// Android's Back button is Escape: it closes a menu, a quick pick, a dialog, the find widget,
/// a selection. The workbench takes every Escape key, so in practice Back never finishes the
/// activity (which ended the session); leaving RSCode is Home or Recents. Only when no window
/// took the key is it left unhandled, and RSCodeActivity.onBackPressed then moves the app to
/// the background instead of finishing it.
fn handle_back_key(action: KeyAction, window: &AndroidWindowInner) -> InputStatus {
    let keystroke = Keystroke {
        modifiers: Modifiers::default(),
        key: "escape".to_owned(),
        key_char: None,
    };
    match action {
        KeyAction::Down => {
            let result = window.dispatch_input(PlatformInput::KeyDown(KeyDownEvent {
                keystroke,
                is_held: false,
                prefer_character_input: false,
            }));
            let used = result.is_some_and(|result| !result.propagate || result.default_prevented);
            BACK_USED.with(|cell| cell.set(used));
            if used { InputStatus::Handled } else { InputStatus::Unhandled }
        }
        KeyAction::Up => {
            if BACK_USED.with(|cell| cell.replace(false)) {
                window.dispatch_input(PlatformInput::KeyUp(KeyUpEvent { keystroke }));
                InputStatus::Handled
            } else {
                InputStatus::Unhandled
            }
        }
        _ => InputStatus::Unhandled,
    }
}

thread_local! {
    /// Modifier keys whose key-down arrived without a matching key-up, as a bit set
    /// (1 ctrl, 2 alt, 4 shift, 8 meta).
    static HELD_MODIFIERS: std::cell::Cell<u8> = const { std::cell::Cell::new(0) };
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
        Escape => "escape",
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

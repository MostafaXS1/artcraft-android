//! What the backend makes of the device a motion event came from.
//!
//! Android describes a device by a bitmask of source flags
//! (`InputDevice.getSources()`) and by the tool that was used with it
//! (`MotionEvent.getToolType()`), and the two have to be read together:
//!
//! * a mouse's source is `SOURCE_MOUSE` and its tool is a mouse;
//! * a touchpad's source is `SOURCE_MOUSE | SOURCE_TOUCHPAD`, but Android documents that
//!   its events "will normally only return `SOURCE_MOUSE`" — the tool is what tells the
//!   two apart: "if it's `TOOL_TYPE_FINGER`, the event is from a touchpad; if it's
//!   `TOOL_TYPE_MOUSE`, the event is from a mouse";
//! * a finger on the glass has a finger's tool too, so the tool on its own means nothing:
//!   it is the source that says whether the finger is on a screen or on a pad.
//!
//! The source is a bitmask and its bits are not exclusive — a touchpad's is a combination
//! of two of them — so a device is recognised by testing the bits and never by matching
//! the whole value against one constant. A value that combines two of them matches no
//! constant at all, and a device that matches nothing is one the backend cannot talk to:
//! its events used to be taken for fingers on the glass, so a trackpad's scroll dragged
//! the document around instead of scrolling it.

/// The type bits of a device's source: they say what kind of device it is.
pub(crate) const TYPE_TOUCHSCREEN: u32 = 0x0000_1000;
pub(crate) const TYPE_MOUSE: u32 = 0x0000_2000;
/// The stylus and the bluetooth stylus, whose type bits overlap.
pub(crate) const TYPE_STYLUS: u32 = 0x0000_c000;
pub(crate) const TYPE_TRACKBALL: u32 = 0x0001_0000;
pub(crate) const TYPE_MOUSE_RELATIVE: u32 = 0x0002_0000;
pub(crate) const TYPE_TOUCHPAD: u32 = 0x0010_0000;

/// The tool a motion event was made with.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(crate) enum Tool {
    /// The tool is not known: a trackball, for instance, has no tool.
    Unknown,
    /// A finger.
    Finger,
    /// A mouse.
    Mouse,
    /// A stylus.
    Stylus,
    /// Anything else: an eraser, a palm.
    Other,
}

/// What the backend makes of the device a motion event came from.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(crate) struct DeviceKind {
    /// A pointing device — a mouse, a touchpad, a trackball: its events are translated
    /// into winit's pointer events (hover, click, wheel) and never into touches.
    pub(crate) pointer: bool,
    /// A touchpad: its scroll is smooth and continuous, where a mouse's is a number of
    /// notches.
    pub(crate) touchpad: bool,
}

/// Work out what a device is from its source and the tool it was used with.
pub(crate) fn classify(source: u32, tool: Tool) -> DeviceKind {
    // A stylus and the eraser always draw and are never treated as a desktop pointer,
    // even if a touchscreen/mouse source flag is also present.
    let is_stylus = (source & TYPE_STYLUS != 0) || tool == Tool::Stylus;
    let pointing = source & (TYPE_MOUSE | TYPE_TRACKBALL | TYPE_MOUSE_RELATIVE | TYPE_TOUCHPAD)
        != 0;
    // Samsung DeX / One UI 8.0 and virtual pointer overlays can tag mouse events with
    // `TYPE_TOUCHSCREEN` alongside `TYPE_MOUSE` (or report `Tool::Mouse` on a screen
    // source). Recognise explicit pointing sources and `Tool::Mouse` as pointers; a plain
    // finger touchscreen has neither `pointing` nor `Tool::Mouse`.
    let pointer = if is_stylus {
        false
    } else if pointing || tool == Tool::Mouse {
        true
    } else if source & TYPE_TOUCHSCREEN != 0 {
        false
    } else {
        false
    };
    // A touchpad is a pointing device whose tool is a finger. An explicit mouse
    // tool takes precedence over a touchpad source bit, so a mixed source
    // reporting `Tool::Mouse` is a mouse and cannot forge a tap-to-click.
    let touchpad = pointer
        && tool != Tool::Mouse
        && (source & TYPE_TOUCHPAD != 0
            || (source & TYPE_MOUSE != 0 && tool == Tool::Finger));
    DeviceKind { pointer, touchpad }
}

/// Bitmasks in `MotionEvent.getButtonState()`.
pub(crate) const BUTTON_PRIMARY: u32 = 1 << 0;
pub(crate) const BUTTON_SECONDARY: u32 = 1 << 1;
pub(crate) const BUTTON_TERTIARY: u32 = 1 << 2;
pub(crate) const BUTTON_BACK: u32 = 1 << 3;

/// Handles `Down`/`PointerDown` for the primary pointer button.
///
/// Touchpads send `button_state == 0` on tap-to-click, whereas physical mice on One UI 8.0
/// can send a spurious `ACTION_DOWN` with `button_state == 0` right before
/// `ACTION_BUTTON_PRESS(SECONDARY)`. Only treat `button_state == 0` as primary press for
/// touchpads so a physical mouse right-click never turns into a left-click.
pub(crate) fn primary_button_on_down(
    primary_down: &mut bool,
    button_state: u32,
    allow_tap: bool,
) -> bool {
    let is_primary_or_tap = (button_state & BUTTON_PRIMARY != 0)
        || (allow_tap && button_state == 0);
    if is_primary_or_tap && !*primary_down {
        *primary_down = true;
        true
    } else {
        false
    }
}

pub(crate) fn button_on_press_event(down: &mut bool) -> bool {
    if !*down {
        *down = true;
        true
    } else {
        false
    }
}

pub(crate) fn button_on_release_event(down: &mut bool) -> bool {
    if *down {
        *down = false;
        true
    } else {
        false
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    // The sources Android reports, with their class bits.
    const MOUSE: u32 = 0x0000_2002;
    const MOUSE_RELATIVE: u32 = 0x0002_0004;
    const STYLUS: u32 = 0x0000_4002;
    const BLUETOOTH_STYLUS: u32 = 0x0000_c002;
    const TOUCHSCREEN: u32 = 0x0000_1002;
    const TRACKBALL: u32 = 0x0001_0004;
    const TOUCHPAD: u32 = 0x0010_0008;
    /// A touchpad that also moves the cursor: the two flags together.
    const TOUCHPAD_AND_MOUSE: u32 = TOUCHPAD | MOUSE;

    #[test]
    fn a_mouse_is_a_pointer_and_not_a_touchpad() {
        let kind = classify(MOUSE, Tool::Mouse);
        assert!(kind.pointer);
        assert!(!kind.touchpad);
    }

    #[test]
    fn a_mouse_whose_source_says_nothing_is_still_a_pointer() {
        let kind = classify(0, Tool::Mouse);
        assert!(kind.pointer);
        assert!(!kind.touchpad);
    }

    #[test]
    fn a_touchpad_is_a_pointer_that_scrolls_smoothly() {
        for source in [TOUCHPAD, TOUCHPAD_AND_MOUSE] {
            let kind = classify(source, Tool::Finger);
            assert!(kind.pointer, "source {source:#x}");
            assert!(kind.touchpad, "source {source:#x}");
        }
    }

    #[test]
    fn a_mouse_source_with_a_fingers_tool_is_a_touchpad() {
        // Android documents that a touchpad's events normally report only `SOURCE_MOUSE`
        // and that the tool is what tells it apart from a mouse.
        let kind = classify(MOUSE, Tool::Finger);
        assert!(kind.pointer);
        assert!(kind.touchpad);
    }

    #[test]
    fn a_mouse_source_with_a_mouses_tool_is_not_a_touchpad() {
        let kind = classify(MOUSE, Tool::Mouse);
        assert!(!kind.touchpad);
    }

    #[test]
    fn the_glass_is_never_a_pointer() {
        for source in [TOUCHSCREEN, STYLUS, BLUETOOTH_STYLUS] {
            let kind = classify(source, Tool::Finger);
            assert!(!kind.pointer, "source {source:#x}");
            assert!(!kind.touchpad, "source {source:#x}");
        }
    }

    #[test]
    fn a_screen_with_a_mouses_tool_or_dex_flags_is_a_pointer() {
        assert!(classify(TOUCHSCREEN, Tool::Mouse).pointer);
        assert!(classify(TOUCHSCREEN | MOUSE, Tool::Mouse).pointer);
        assert!(classify(TOUCHSCREEN | TOUCHPAD, Tool::Finger).pointer);
        assert!(classify(TOUCHSCREEN | TOUCHPAD, Tool::Finger).touchpad);
        assert!(!classify(TOUCHSCREEN | STYLUS, Tool::Stylus).pointer);
    }

    #[test]
    fn mouse_down_with_zero_button_state_does_not_forge_left_click() {
        let mut down = false;
        assert!(!primary_button_on_down(&mut down, 0, false));
        assert!(!down);
        assert!(primary_button_on_down(&mut down, BUTTON_PRIMARY, false));
        assert!(down);

        // Touchpad tap-to-click still emits Primary on button_state == 0.
        let mut pad_down = false;
        assert!(primary_button_on_down(&mut pad_down, 0, true));
        assert!(pad_down);
    }

    #[test]
    fn mouse_tool_on_touchpad_source_does_not_forge_primary_from_zero_state_down() {
        for source in [TOUCHPAD, TOUCHPAD_AND_MOUSE] {
            let kind = classify(source, Tool::Mouse);
            assert!(kind.pointer, "source {source:#x}");
            assert!(!kind.touchpad, "source {source:#x}");
            let mut down = false;
            assert!(
                !primary_button_on_down(&mut down, 0, kind.touchpad),
                "source {source:#x}"
            );
            assert!(!down, "source {source:#x}");
            assert!(primary_button_on_down(
                &mut down,
                BUTTON_PRIMARY,
                kind.touchpad
            ));
        }

        // Finger/unknown touchpads still tap-to-click; a stylus is never a pointer.
        assert!(classify(TOUCHPAD, Tool::Finger).touchpad);
        let mut pad_down = false;
        assert!(primary_button_on_down(
            &mut pad_down,
            0,
            classify(TOUCHPAD, Tool::Finger).touchpad
        ));
        assert!(classify(TOUCHPAD, Tool::Unknown).touchpad);
        assert!(!classify(TOUCHPAD, Tool::Stylus).pointer);
        assert!(!classify(TOUCHPAD, Tool::Stylus).touchpad);
    }

    #[test]
    fn a_trackball_is_a_pointer_and_not_a_touchpad() {
        let kind = classify(TRACKBALL, Tool::Unknown);
        assert!(kind.pointer);
        assert!(!kind.touchpad);
    }

    #[test]
    fn a_mouse_relative_device_is_a_pointer() {
        let kind = classify(MOUSE_RELATIVE, Tool::Unknown);
        assert!(kind.pointer);
        assert!(!kind.touchpad);
    }

    #[test]
    fn an_unknown_device_with_a_fingers_tool_is_not_a_pointer() {
        let kind = classify(0, Tool::Finger);
        assert!(!kind.pointer);
    }
}

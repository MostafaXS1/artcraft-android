use std::cell::Cell;
use std::collections::VecDeque;
use std::hash::Hash;
use std::marker::PhantomData;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::time::{Duration, Instant};

use android_activity::input::{
    Axis, Classification, ImeOptions, InputEvent, InputType, KeyAction, Keycode, MetaState,
    MotionAction, TextInputAction, ToolType,
};
use android_activity::{
    AndroidApp, AndroidAppWaker, ConfigurationRef, InputStatus, MainEvent, Rect,
};
use tracing::{debug, info, trace, warn};

use crate::cursor::Cursor;
use crate::dpi::{PhysicalPosition, PhysicalSize, Position, Size};
use crate::error;
use crate::error::EventLoopError;
use crate::event::{self, Force, Ime, InnerSizeWriter, StartCause};
use crate::event_loop::{self, ActiveEventLoop as RootAEL, ControlFlow, DeviceEvents};
use crate::keyboard::{self, ModifiersState};
use crate::platform::pump_events::PumpStatus;
use crate::platform_impl::Fullscreen;
use crate::window::{
    self, CursorGrabMode, CustomCursor, CustomCursorSource, ImePurpose, ResizeDirection, Theme,
    WindowButtons, WindowLevel,
};

mod device_kind;
mod keycodes;

pub(crate) use crate::cursor::{
    NoCustomCursor as PlatformCustomCursor, NoCustomCursor as PlatformCustomCursorSource,
};
pub(crate) use crate::icon::NoIcon as PlatformIcon;

static HAS_FOCUS: AtomicBool = AtomicBool::new(true);

/// Returns the minimum `Option<Duration>`, taking into account that `None`
/// equates to an infinite timeout, not a zero timeout (so can't just use
/// `Option::min`)
fn min_timeout(a: Option<Duration>, b: Option<Duration>) -> Option<Duration> {
    a.map_or(b, |a_timeout| {
        b.map_or(Some(a_timeout), |b_timeout| Some(a_timeout.min(b_timeout)))
    })
}

/// Points a smooth scroll amount is worth per axis unit. egui's line scroll speed is 40 points per
/// line and a mouse notch is worth a line, so an amount that is counted in notches is converted
/// with the same number.
///
/// A hardware touchpad does not need it: Android reports its gesture in pixels, and those are
/// the pixels the content moves by.
const POINTS_PER_AXIS: f64 = 40.0;

/// How far the two fingers' midpoint must move (physical pixels) before a two-finger gesture
/// counts as a pan (a scroll) rather than staying undecided.
const PAN_DEADZONE_PX: f64 = 36.0;

/// How far the two fingers' spread must change (physical pixels) before a two-finger gesture can
/// be a pinch (a zoom) rather than a pan.
const PINCH_DEADZONE_PX: f64 = 80.0;

/// How much more the two fingers' spread must change than their midpoint moves for a pinch to win
/// the gesture. A pan holds the fingers a fixed distance apart while the pair slides; a pinch
/// mostly changes the distance. Well above 1, so a slightly uneven drag still scrolls.
const PINCH_SPREAD_RATIO: f64 = 1.5;

/// How much faster a two-finger pan scrolls than the fingers move.
const PAN_SPEED: f64 = 1.5;

/// How far the two fingers' rotation angle must change (radians, ~5 degrees) before a two-finger gesture can
/// be a rotation rather than a pan.
const ROTATION_DEADZONE_RAD: f64 = 0.087;

fn wrap_angle(a: f64) -> f64 {
    let mut x = a % (2.0 * std::f64::consts::PI);
    if x > std::f64::consts::PI {
        x -= 2.0 * std::f64::consts::PI;
    } else if x <= -std::f64::consts::PI {
        x += 2.0 * std::f64::consts::PI;
    }
    x
}

fn pointer_position(pointer: &android_activity::input::Pointer<'_>) -> PhysicalPosition<f64> {
    PhysicalPosition {
        x: pointer.x() as f64,
        y: pointer.y() as f64,
    }
}

/// The distance between the first two pointers of a motion event, if it has two.
fn pointer_spread(motion_event: &android_activity::input::MotionEvent<'_>) -> Option<f64> {
    let mut pointers = motion_event.pointers().map(|pointer| pointer_position(&pointer));
    let first = pointers.next()?;
    let second = pointers.next()?;
    Some(((first.x - second.x).powi(2) + (first.y - second.y).powi(2)).sqrt())
}

/// Every finger currently reported by `motion_event`, as (id, position).
fn collect_touch_points(
    motion_event: &android_activity::input::MotionEvent<'_>,
) -> Vec<(i32, PhysicalPosition<f64>)> {
    motion_event
        .pointers()
        .map(|pointer| (pointer.pointer_id(), pointer_position(&pointer)))
        .collect()
}

/// The fingers still on the glass after `motion_event`: an `Up` event carries the finger that is
/// leaving as well, and that one is gone.
fn remaining_touch_points(
    motion_event: &android_activity::input::MotionEvent<'_>,
) -> Vec<(i32, PhysicalPosition<f64>)> {
    let mut points = collect_touch_points(motion_event);
    if matches!(
        motion_event.action(),
        MotionAction::Up | MotionAction::PointerUp
    ) {
        let leaving = motion_event
            .pointer_at_index(motion_event.pointer_index())
            .pointer_id();
        points.retain(|(id, _)| *id != leaving);
    }
    points
}

fn android_mouse_button(button: android_activity::input::Button) -> event::MouseButton {
    use android_activity::input::Button;
    match button {
        Button::Primary => event::MouseButton::Left,
        Button::Secondary => event::MouseButton::Right,
        Button::Tertiary => event::MouseButton::Middle,
        Button::Back => event::MouseButton::Right,
        Button::Forward => event::MouseButton::Forward,
        // Not mappable to a named button; egui ignores `Other` buttons anyway.
        _ => event::MouseButton::Other(0),
    }
}

struct PeekableReceiver<T> {
    recv: mpsc::Receiver<T>,
    first: Option<T>,
}

impl<T> PeekableReceiver<T> {
    pub fn from_recv(recv: mpsc::Receiver<T>) -> Self {
        Self { recv, first: None }
    }

    pub fn has_incoming(&mut self) -> bool {
        if self.first.is_some() {
            return true;
        }
        match self.recv.try_recv() {
            Ok(v) => {
                self.first = Some(v);
                true
            }
            Err(mpsc::TryRecvError::Empty) => false,
            Err(mpsc::TryRecvError::Disconnected) => {
                warn!("Channel was disconnected when checking incoming");
                false
            }
        }
    }

    pub fn try_recv(&mut self) -> Result<T, mpsc::TryRecvError> {
        if let Some(first) = self.first.take() {
            return Ok(first);
        }
        self.recv.try_recv()
    }
}

#[derive(Clone)]
struct SharedFlagSetter {
    flag: Arc<AtomicBool>,
}
impl SharedFlagSetter {
    pub fn set(&self) -> bool {
        self.flag
            .compare_exchange(false, true, Ordering::AcqRel, Ordering::Relaxed)
            .is_ok()
    }
}

struct SharedFlag {
    flag: Arc<AtomicBool>,
}

// Used for queuing redraws from arbitrary threads. We don't care how many
// times a redraw is requested (so don't actually need to queue any data,
// we just need to know at the start of a main loop iteration if a redraw
// was queued and be able to read and clear the state atomically)
impl SharedFlag {
    pub fn new() -> Self {
        Self {
            flag: Arc::new(AtomicBool::new(false)),
        }
    }

    pub fn setter(&self) -> SharedFlagSetter {
        SharedFlagSetter {
            flag: self.flag.clone(),
        }
    }

    pub fn get_and_reset(&self) -> bool {
        self.flag.swap(false, std::sync::atomic::Ordering::AcqRel)
    }
}

#[derive(Clone)]
pub struct RedrawRequester {
    flag: SharedFlagSetter,
    waker: AndroidAppWaker,
}

impl RedrawRequester {
    fn new(flag: &SharedFlag, waker: AndroidAppWaker) -> Self {
        RedrawRequester {
            flag: flag.setter(),
            waker,
        }
    }

    pub fn request_redraw(&self) {
        if self.flag.set() {
            // Only explicitly try to wake up the main loop when the flag
            // value changes
            self.waker.wake();
        }
    }
}

/// Tells the event loop that the application dropped a [`Window`], so it can report
/// `WindowEvent::Destroyed` the way the desktop backends do when a window is dropped.
///
/// eframe relies on that event: when its root viewport closes (File > Exit) it drops its window
/// and leaves the event loop on the next window event. Nothing on Android reported the drop, so
/// the loop slept on with the app frozen on screen until the next touch.
#[derive(Clone)]
struct DropNotifier {
    flag: SharedFlagSetter,
    waker: AndroidAppWaker,
}

impl DropNotifier {
    fn notify(&self) {
        if self.flag.set() {
            self.waker.wake();
        }
    }
}

#[derive(Debug, Clone, Eq, PartialEq, Hash)]
pub struct KeyEventExtra {}

pub struct EventLoop<T: 'static> {
    pub(crate) android_app: AndroidApp,
    window_target: event_loop::ActiveEventLoop,
    redraw_flag: SharedFlag,
    /// Set when the application drops a [`Window`]; see [`DropNotifier`].
    window_dropped: SharedFlag,
    user_events_sender: mpsc::Sender<T>,
    user_events_receiver: PeekableReceiver<T>, // must wake looper whenever something gets sent
    loop_running: bool,                        // Dispatched `NewEvents<Init>`
    running: bool,
    /// The first `InitWindow` has been delivered as `Resumed`, so the application has had its
    /// chance to create its window. Window events sent before that have no window to go to:
    /// eframe treats a window event that arrives while it has no window as "the app is closing"
    /// and exits, which is what killed apps whose launch got a `ConfigChanged` (Android desktop
    /// mode moving a new task from freeform bounds to fullscreen) ahead of `InitWindow`.
    window_created: bool,
    /// There is a native window right now (between `InitWindow` and `TerminateWindow`).
    window_present: bool,
    /// Focus was gained while there was no native window. The application (re)creates its
    /// window state at `InitWindow`, unfocused, so that gain is reported again then.
    focus_change_pending: bool,
    pending_redraw: bool,
    cause: StartCause,
    ignore_volume_keys: bool,
    combining_accent: Option<char>,
    /// Active touch points (finger id -> position in physical pixels), for the two-finger
    /// gesture recognition below. Empty when no fingers are down.
    touch_points: Vec<(i32, PhysicalPosition<f64>)>,
    /// What the current multi-finger gesture has been recognised as.
    gesture: Gesture,
    /// The fingers' spread, midpoint, and angle where the gesture started: the deadzone is measured
    /// against them.
    gesture_origin: Option<(f64, PhysicalPosition<f64>, f64)>,
    /// The spread at the last reported pinch step, so each zoom is relative to the last one.
    gesture_spread: Option<f64>,
    /// The angle at the last reported rotate step, so each rotation is relative to the last one.
    gesture_angle: Option<f64>,
    /// The finger that was already on the glass when a second one joined it: the one whose
    /// touch has to be cancelled when the gesture takes over.
    gesture_pointer: Option<(i32, PhysicalPosition<f64>)>,
    /// Where a hardware touchpad's gesture was when its last event came: the gesture is
    /// reported as a pointer that walks across the screen, and the distance it walked is
    /// the scroll.
    pad_position: Option<PhysicalPosition<f64>>,
    /// How far apart a hardware touchpad's pinch fingers were when its last event came:
    /// the pinch is reported as two pointers that move apart or together.
    pad_spread: Option<f64>,
    primary_pointer_down: bool,
    secondary_pointer_down: bool,
    tertiary_pointer_down: bool,
    modifiers_state: ModifiersState,
    /// Physical modifier keys whose release has not been seen yet. Android's injected key
    /// combinations and some IMEs/remote keyboards deliver the modifier key's own DOWN event
    /// and then the following key with an empty meta state; trusting only the meta state turns
    /// Ctrl+A/C/V/X into plain "a"/"c"/"v"/"x". Real hardware keyboards set the meta state as
    /// well, so these flags only fill in the modifiers the framework left out.
    held_ctrl_left: bool,
    held_ctrl_right: bool,
    held_shift_left: bool,
    held_shift_right: bool,
    held_alt_left: bool,
    held_alt_right: bool,
    held_meta_left: bool,
    held_meta_right: bool,
    touch_seq: Option<TouchSequence>,
    last_stylus_seen: Option<std::time::Instant>,
    stylus_down: bool,
}

#[derive(Clone, Debug)]
struct TouchSequence {
    start_time: std::time::Instant,
    max_pointers: usize,
    moved: bool,
    gestured: bool,
    start_positions: Vec<(i32, PhysicalPosition<f64>)>,
}

const TAP_SLOP_PX: f64 = 40.0;
const TAP_MAX_DURATION: std::time::Duration = std::time::Duration::from_millis(400);

/// What a multi-finger gesture has been recognised as.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Gesture {
    /// Not decided yet: the fingers are still inside the deadzone.
    Undecided,
    /// A two-finger pan: reported as scrolling.
    Pan,
    /// A pinch: reported as a zoom.
    Pinch,
    /// A two-finger rotation: reported as camera rotation.
    Rotate,
}

/// What a hardware touchpad is doing.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum PadGesture {
    /// Not a gesture: the events are ordinary pointer events.
    None,
    /// A two-finger slide: reported as scrolling.
    Scroll,
    /// A two-finger pinch: reported as a zoom.
    Pinch,
}

/// What the backend made of a multi-finger gesture.
enum GestureStep {
    /// Not a two-finger gesture, or still inside the deadzone: the fingers are reported as
    /// touches.
    None,
    /// A pan: the two fingers' midpoint moved by this much (physical pixels).
    Pan(PhysicalPosition<f64>),
    /// A pinch: the fingers spread (or closed) by this factor since the last step.
    Pinch(f64),
    /// A rotation: the fingers turned by this delta in degrees (counterclockwise positive).
    Rotate(f32),
    /// Both pinch and rotation in the same frame.
    PinchAndRotate {
        factor: f64,
        rotation: f32,
    },
    /// A quick tap with 2 or 3 fingers: 2 fingers = Undo (Ctrl+Z), 3 fingers = Redo (Ctrl+Shift+Z).
    Tap(usize),
}

#[derive(Debug, Clone, PartialEq)]
pub(crate) struct PlatformSpecificEventLoopAttributes {
    pub(crate) android_app: Option<AndroidApp>,
    pub(crate) ignore_volume_keys: bool,
}

impl Default for PlatformSpecificEventLoopAttributes {
    fn default() -> Self {
        Self {
            android_app: Default::default(),
            ignore_volume_keys: true,
        }
    }
}

impl<T: 'static> EventLoop<T> {
    pub(crate) fn new(
        attributes: &PlatformSpecificEventLoopAttributes,
    ) -> Result<Self, EventLoopError> {
        let (user_events_sender, user_events_receiver) = mpsc::channel();

        let android_app = attributes.android_app.as_ref().expect(
            "An `AndroidApp` as passed to android_main() is required to create an `EventLoop` on \
             Android",
        );
        // Enable the scroll axes for the GameActivity backend: unlike the
        // NativeActivity InputQueue, GameActivity only fills `axisValues` for
        // axes enabled here (X and Y by default), so the mouse wheel reads 0.
        android_app.enable_motion_axis(Axis::Vscroll);
        android_app.enable_motion_axis(Axis::Hscroll);
        let redraw_flag = SharedFlag::new();
        let window_dropped = SharedFlag::new();

        Ok(Self {
            android_app: android_app.clone(),
            window_target: event_loop::ActiveEventLoop {
                p: ActiveEventLoop {
                    app: android_app.clone(),
                    control_flow: Cell::new(ControlFlow::default()),
                    exit: Cell::new(false),
                    redraw_requester: RedrawRequester::new(
                        &redraw_flag,
                        android_app.create_waker(),
                    ),
                    drop_notifier: DropNotifier {
                        flag: window_dropped.setter(),
                        waker: android_app.create_waker(),
                    },
                },
                _marker: PhantomData,
            },
            redraw_flag,
            window_dropped,
            user_events_sender,
            user_events_receiver: PeekableReceiver::from_recv(user_events_receiver),
            loop_running: false,
            running: false,
            window_created: false,
            window_present: false,
            focus_change_pending: false,
            pending_redraw: false,
            cause: StartCause::Init,
            ignore_volume_keys: attributes.ignore_volume_keys,
            combining_accent: None,
            touch_points: Vec::new(),
            gesture: Gesture::Undecided,
            gesture_origin: None,
            gesture_spread: None,
            gesture_angle: None,
            gesture_pointer: None,
            pad_position: None,
            pad_spread: None,
            primary_pointer_down: false,
            secondary_pointer_down: false,
            tertiary_pointer_down: false,
            modifiers_state: ModifiersState::empty(),
            held_ctrl_left: false,
            held_ctrl_right: false,
            held_shift_left: false,
            held_shift_right: false,
            held_alt_left: false,
            held_alt_right: false,
            held_meta_left: false,
            held_meta_right: false,
            touch_seq: None,
            last_stylus_seen: None,
            stylus_down: false,
        })
    }

    fn single_iteration<F>(&mut self, main_event: Option<MainEvent<'_>>, callback: &mut F)
    where
        F: FnMut(event::Event<T>, &RootAEL),
    {
        trace!("Mainloop iteration");

        let cause = self.cause;
        let mut pending_redraw = self.pending_redraw
            || matches!(
                cause,
                StartCause::Init | StartCause::Poll | StartCause::ResumeTimeReached { .. }
            );
        let mut resized = false;

        callback(event::Event::NewEvents(cause), self.window_target());

        if let Some(event) = main_event {
            trace!("Handling main event {:?}", event);

            match event {
                MainEvent::InitWindow { .. } => {
                    self.window_created = true;
                    self.window_present = true;
                    callback(event::Event::Resumed, self.window_target());
                    // egui-winit starts a new window unfocused, so only a gain needs repeating.
                    if std::mem::take(&mut self.focus_change_pending)
                        && HAS_FOCUS.load(Ordering::Relaxed)
                    {
                        callback(
                            event::Event::WindowEvent {
                                window_id: window::WindowId(WindowId),
                                event: event::WindowEvent::Focused(true),
                            },
                            self.window_target(),
                        );
                    }
                }
                MainEvent::TerminateWindow { .. } => {
                    self.window_present = false;
                    callback(event::Event::Suspended, self.window_target());
                }
                MainEvent::WindowResized { .. } => resized = true,
                MainEvent::RedrawNeeded { .. } => pending_redraw = true,
                MainEvent::ContentRectChanged { .. } => {
                    warn!("TODO: find a way to notify application of content rect change");
                }
                MainEvent::GainedFocus => {
                    HAS_FOCUS.store(true, Ordering::Relaxed);
                    if !self.window_present {
                        self.focus_change_pending = true;
                    }
                    if self.window_created {
                        callback(
                            event::Event::WindowEvent {
                                window_id: window::WindowId(WindowId),
                                event: event::WindowEvent::Focused(true),
                            },
                            self.window_target(),
                        );
                    }
                }
                MainEvent::LostFocus if !self.window_created => {
                    HAS_FOCUS.store(false, Ordering::Relaxed);
                    self.modifiers_state = ModifiersState::empty();
                    self.held_ctrl_left = false;
                    self.held_ctrl_right = false;
                    self.held_shift_left = false;
                    self.held_shift_right = false;
                    self.held_alt_left = false;
                    self.held_alt_right = false;
                    self.held_meta_left = false;
                    self.held_meta_right = false;
                }
                MainEvent::LostFocus => {
                    HAS_FOCUS.store(false, Ordering::Relaxed);
                    callback(
                        event::Event::WindowEvent {
                            window_id: window::WindowId(WindowId),
                            event: event::WindowEvent::Focused(false),
                        },
                        self.window_target(),
                    );
                    if !self.modifiers_state.is_empty() {
                        self.modifiers_state = ModifiersState::empty();
                        self.held_ctrl_left = false;
                        self.held_ctrl_right = false;
                        self.held_shift_left = false;
                        self.held_shift_right = false;
                        self.held_alt_left = false;
                        self.held_alt_right = false;
                        self.held_meta_left = false;
                        self.held_meta_right = false;
                        callback(
                            event::Event::WindowEvent {
                                window_id: window::WindowId(WindowId),
                                event: event::WindowEvent::ModifiersChanged(
                                    self.modifiers_state.into(),
                                ),
                            },
                            self.window_target(),
                        );
                    }
                }
                MainEvent::ConfigChanged { .. } if !self.window_created => {
                    // Nothing to rescale yet: the window is created from the current
                    // configuration when `InitWindow` arrives.
                    debug!("ConfigChanged before the first InitWindow (ignored)");
                }
                MainEvent::ConfigChanged { .. } => {
                    let monitor = MonitorHandle::new(self.android_app.clone());
                    let old_scale_factor = monitor.scale_factor();
                    let scale_factor = monitor.scale_factor();
                    if (scale_factor - old_scale_factor).abs() < f64::EPSILON {
                        let new_inner_size = Arc::new(Mutex::new(
                            MonitorHandle::new(self.android_app.clone()).size(),
                        ));
                        let event = event::Event::WindowEvent {
                            window_id: window::WindowId(WindowId),
                            event: event::WindowEvent::ScaleFactorChanged {
                                inner_size_writer: InnerSizeWriter::new(Arc::downgrade(
                                    &new_inner_size,
                                )),
                                scale_factor,
                            },
                        };
                        callback(event, self.window_target());
                    }
                }
                MainEvent::LowMemory => {
                    callback(event::Event::MemoryWarning, self.window_target());
                }
                MainEvent::Start => {
                    // XXX: how to forward this state to applications?
                    warn!("TODO: forward onStart notification to application");
                }
                MainEvent::Resume { .. } => {
                    debug!("App Resumed - is running");
                    self.running = true;
                }
                MainEvent::SaveState { .. } => {
                    // XXX: how to forward this state to applications?
                    // XXX: also how do we expose state restoration to apps?
                    warn!("TODO: forward saveState notification to application");
                }
                MainEvent::Pause => {
                    debug!("App Paused - stopped running");
                    self.running = false;
                }
                MainEvent::Stop => {
                    // XXX: how to forward this state to applications?
                    warn!("TODO: forward onStop notification to application");
                }
                MainEvent::Destroy => {
                    // XXX: maybe exit mainloop to drop things before being
                    // killed by the OS?
                    warn!("TODO: forward onDestroy notification to application");
                }
                MainEvent::InsetsChanged { .. } => {
                    // XXX: how to forward this state to applications?
                    warn!("TODO: handle Android InsetsChanged notification");
                }
                unknown => {
                    trace!("Unknown MainEvent {unknown:?} (ignored)");
                }
            }
        } else {
            trace!("No main event to handle");
        }

        // temporarily decouple `android_app` from `self` so we aren't holding
        // a borrow of `self` while iterating
        let android_app = self.android_app.clone();

        // Process input events
        match android_app.input_events_iter() {
            Ok(mut input_iter) => loop {
                // Input that arrives before the first window exists is drained and dropped
                // rather than sent to an application that has no window yet.
                let window_created = self.window_created;
                let read_event = input_iter.next(|event| {
                    if window_created {
                        self.handle_input_event(&android_app, event, callback)
                    } else {
                        InputStatus::Unhandled
                    }
                });

                if !read_event {
                    break;
                }
            },
            Err(err) => {
                tracing::warn!("Failed to get input events iterator: {err:?}");
            }
        }

        // Empty the user event buffer
        {
            while let Ok(event) = self.user_events_receiver.try_recv() {
                callback(crate::event::Event::UserEvent(event), self.window_target());
            }
        }

        // `pending_redraw` is kept until the window exists, so the first frame is still drawn.
        if self.running && self.window_created {
            if resized {
                let size = if let Some(native_window) = self.android_app.native_window().as_ref() {
                    let width = native_window.width() as _;
                    let height = native_window.height() as _;
                    PhysicalSize::new(width, height)
                } else {
                    PhysicalSize::new(0, 0)
                };
                let event = event::Event::WindowEvent {
                    window_id: window::WindowId(WindowId),
                    event: event::WindowEvent::Resized(size),
                };
                callback(event, self.window_target());
            }

            pending_redraw |= self.redraw_flag.get_and_reset();
            if pending_redraw {
                pending_redraw = false;
                let event = event::Event::WindowEvent {
                    window_id: window::WindowId(WindowId),
                    event: event::WindowEvent::RedrawRequested,
                };
                callback(event, self.window_target());
            }
        }

        // The application dropped its window in one of the events above (eframe does when its
        // root viewport closed): report it as the desktop backends do, so a loop waiting for it
        // ends now. Not before the first `InitWindow` (no window event is sent then), nor while
        // suspended: eframe drops its window for `Suspended` but keeps running, so there it would
        // only be noise.
        if self.window_dropped.get_and_reset() && self.window_present {
            let event = event::Event::WindowEvent {
                window_id: window::WindowId(WindowId),
                event: event::WindowEvent::Destroyed,
            };
            callback(event, self.window_target());
        }

        // This is always the last event we dispatch before poll again
        callback(event::Event::AboutToWait, self.window_target());

        self.pending_redraw = pending_redraw;
    }

    /// Recognise a multi-finger gesture and report it the way a trackpad does.
    ///
    /// A phone or tablet has no wheel, so a two-finger drag is the platform's scroll gesture (as
    /// on a trackpad). Upstream winit forwards each finger as a separate `Touch` event and
    /// nothing turns the gesture into scrolling, so a two-finger drag did nothing.
    ///
    /// Chromium makes the same decision for a trackpad, and the WebView build of WordCraft
    /// inherits it: a two-finger slide is a scroll (a `DOM_DELTA_PIXEL` wheel event, applied 1:1)
    /// and a two-finger pinch is a zoom (a ctrl-wheel event, which `eframe` turns into
    /// `egui::Event::Zoom`). Android hands us the raw finger positions instead, so the backend
    /// has to make that call — and it has to make it *once*: a gesture that flips from scroll to
    /// zoom halfway through leaves the document half zoomed, and a gesture egui reads as a pinch
    /// (it computes a zoom from the distance between two fingers) turns every scroll into a slow
    /// zoom.
    ///
    /// So the gesture is decided once, inside a deadzone, and then sticks until the fingers lift:
    /// a pan that moves the fingers' midpoint further than [`PAN_DEADZONE_PX`] scrolls, a gesture
    /// that changes their spread further than [`PINCH_DEADZONE_PX`] (and much further than it
    /// moves the midpoint) zooms, and anything in between does nothing at all.
    fn recognise_touch_gesture(
        &mut self,
        motion_event: &android_activity::input::MotionEvent<'_>,
    ) -> GestureStep {
        match motion_event.action() {
            MotionAction::Down => {
                let id = motion_event.pointer_at_index(0).pointer_id();
                let pos = PhysicalPosition {
                    x: motion_event.pointer_at_index(0).x() as f64,
                    y: motion_event.pointer_at_index(0).y() as f64,
                };
                self.touch_seq = Some(TouchSequence {
                    start_time: Instant::now(),
                    max_pointers: 1,
                    moved: false,
                    gestured: false,
                    start_positions: vec![(id, pos)],
                });
                let previous = std::mem::replace(
                    &mut self.touch_points,
                    remaining_touch_points(motion_event),
                );
                self.gesture = Gesture::Undecided;
                self.gesture_origin = None;
                self.gesture_spread = None;
                self.gesture_angle = None;
                self.gesture_pointer = previous.first().copied();
                GestureStep::None
            }
            MotionAction::PointerDown => {
                let count = motion_event.pointer_count();
                if let Some(seq) = &mut self.touch_seq {
                    let idx = motion_event.pointer_index();
                    let p = motion_event.pointer_at_index(idx);
                    seq.start_positions.push((
                        p.pointer_id(),
                        PhysicalPosition {
                            x: p.x() as f64,
                            y: p.y() as f64,
                        },
                    ));
                    seq.max_pointers = seq.max_pointers.max(count);
                }
                let previous = std::mem::replace(
                    &mut self.touch_points,
                    remaining_touch_points(motion_event),
                );
                self.gesture = Gesture::Undecided;
                self.gesture_origin = None;
                self.gesture_spread = None;
                self.gesture_angle = None;
                self.gesture_pointer = previous.first().copied();
                GestureStep::None
            }
            MotionAction::Up | MotionAction::PointerUp => {
                let remaining = remaining_touch_points(motion_event);
                let tap_step = if remaining.is_empty() {
                    if let Some(seq) = self.touch_seq.take() {
                        let elapsed = seq.start_time.elapsed();
                        if !seq.moved && !seq.gestured && elapsed <= TAP_MAX_DURATION {
                            if seq.max_pointers == 2 || seq.max_pointers == 3 {
                                info!("Tap gesture detected: {} fingers (elapsed {:?})", seq.max_pointers, elapsed);
                                Some(GestureStep::Tap(seq.max_pointers))
                            } else {
                                None
                            }
                        } else {
                            debug!("Tap discarded: moved={}, gestured={}, elapsed={:?}, pointers={}", seq.moved, seq.gestured, elapsed, seq.max_pointers);
                            None
                        }
                    } else {
                        None
                    }
                } else {
                    None
                };
                let previous = std::mem::replace(
                    &mut self.touch_points,
                    remaining,
                );
                self.gesture = Gesture::Undecided;
                self.gesture_origin = None;
                self.gesture_spread = None;
                self.gesture_angle = None;
                self.gesture_pointer = previous.first().copied();
                tap_step.unwrap_or(GestureStep::None)
            }
            MotionAction::Cancel => {
                self.touch_seq = None;
                let previous = std::mem::replace(
                    &mut self.touch_points,
                    remaining_touch_points(motion_event),
                );
                self.gesture = Gesture::Undecided;
                self.gesture_origin = None;
                self.gesture_spread = None;
                self.gesture_angle = None;
                self.gesture_pointer = previous.first().copied();
                GestureStep::None
            }
            MotionAction::Move => {
                if let Some(seq) = &mut self.touch_seq {
                    for pointer in motion_event.pointers() {
                        if let Some((_, start)) = seq.start_positions.iter().find(|(id, _)| *id == pointer.pointer_id()) {
                            let dx = pointer.x() as f64 - start.x;
                            let dy = pointer.y() as f64 - start.y;
                            if (dx * dx + dy * dy).sqrt() > TAP_SLOP_PX {
                                seq.moved = true;
                            }
                        }
                    }
                }
                // The number of fingers this event carries, and the number we were tracking. A
                // change in either (a third finger landing, one of two lifting) ends the gesture.
                if self.touch_points.len() != 2 || motion_event.pointer_count() != 2 {
                    // Keep the tracked positions current even for 1 or 3+ fingers (we just don't
                    // scroll for those), so a later two-finger move has a correct previous point.
                    self.sync_touch_points(motion_event);
                    self.gesture = Gesture::Undecided;
                    self.gesture_origin = None;
                    self.gesture_spread = None;
                    self.gesture_angle = None;
                    return GestureStep::None;
                }
                let Some(midpoint) = self.touch_midpoint() else {
                    return GestureStep::None;
                };
                let Some(spread) = self.touch_spread() else {
                    return GestureStep::None;
                };
                let Some(angle) = self.touch_angle() else {
                    return GestureStep::None;
                };
                // Update the tracked positions first, so the next event measures against these.
                self.sync_touch_points(motion_event);
                let Some(new_midpoint) = self.touch_midpoint() else {
                    return GestureStep::None;
                };
                let Some(new_spread) = self.touch_spread() else {
                    return GestureStep::None;
                };
                let Some(new_angle) = self.touch_angle() else {
                    return GestureStep::None;
                };

                // The deadzone is measured from where the gesture started.
                let (origin_spread, origin_midpoint, origin_angle) =
                    *self.gesture_origin.get_or_insert((spread, midpoint, angle));
                let spread_change = (new_spread - origin_spread).abs();
                let angle_change = wrap_angle(new_angle - origin_angle).abs();
                let moved = ((new_midpoint.x - origin_midpoint.x).powi(2)
                    + (new_midpoint.y - origin_midpoint.y).powi(2))
                .sqrt();

                match self.gesture {
                    Gesture::Undecided => {
                        // A pinch changes the spread much more than the midpoint moves; that is a
                        // zoom, not a scroll. Until one of the gestures is clearly bigger, the
                        // gesture stays undecided and nothing is reported: that is the
                        // deadzone between scrolling, zooming, and rotating.
                        if spread_change > PINCH_DEADZONE_PX
                            && spread_change > PINCH_SPREAD_RATIO * moved
                        {
                            self.gesture = Gesture::Pinch;
                        } else if angle_change > ROTATION_DEADZONE_RAD {
                            self.gesture = Gesture::Rotate;
                        } else if moved > PAN_DEADZONE_PX {
                            self.gesture = Gesture::Pan;
                        } else {
                            return GestureStep::None;
                        }
                    }
                    Gesture::Pan => {
                        // A pan that turns into a clear pinch or rotation hands over, but only
                        // once the change is twice as much as the deadzone: a gesture
                        // that has already started scrolling does not flip on a twitch.
                        if spread_change > 2.0 * PINCH_DEADZONE_PX {
                            self.gesture = Gesture::Pinch;
                        } else if angle_change > 2.0 * ROTATION_DEADZONE_RAD {
                            self.gesture = Gesture::Rotate;
                        }
                    }
                    Gesture::Rotate => {
                        if spread_change > 2.0 * PINCH_DEADZONE_PX {
                            self.gesture = Gesture::Pinch;
                        }
                    }
                    Gesture::Pinch => {
                        if angle_change > 2.0 * ROTATION_DEADZONE_RAD {
                            self.gesture = Gesture::Rotate;
                        }
                    }
                }

                match self.gesture {
                    Gesture::Pinch => {
                        if let Some(seq) = &mut self.touch_seq {
                            seq.gestured = true;
                        }
                        // The zoom is relative to the last step, so a pinch that starts at the
                        // deadzone's edge does not jump: the spread change that got us here is
                        // the deadzone's, and the zoom starts from where the fingers are now.
                        let last = self.gesture_spread.replace(new_spread).unwrap_or(origin_spread);
                        let factor = if last > 0.0 { new_spread / last } else { 1.0 };
                        if angle_change > ROTATION_DEADZONE_RAD {
                            let last_angle = self.gesture_angle.replace(new_angle).unwrap_or(origin_angle);
                            let rot_delta = wrap_angle(new_angle - last_angle);
                            let rot_deg = -rot_delta.to_degrees() as f32;
                            GestureStep::PinchAndRotate {
                                factor,
                                rotation: rot_deg,
                            }
                        } else {
                            GestureStep::Pinch(factor)
                        }
                    }
                    Gesture::Rotate => {
                        if let Some(seq) = &mut self.touch_seq {
                            seq.gestured = true;
                        }
                        let last_angle = self.gesture_angle.replace(new_angle).unwrap_or(origin_angle);
                        let rot_delta = wrap_angle(new_angle - last_angle);
                        let rot_deg = -rot_delta.to_degrees() as f32;
                        if spread_change > PINCH_DEADZONE_PX {
                            let last = self.gesture_spread.replace(new_spread).unwrap_or(origin_spread);
                            let factor = if last > 0.0 { new_spread / last } else { 1.0 };
                            GestureStep::PinchAndRotate {
                                factor,
                                rotation: rot_deg,
                            }
                        } else {
                            GestureStep::Rotate(rot_deg)
                        }
                    }
                    Gesture::Pan => {
                        if let Some(seq) = &mut self.touch_seq {
                            seq.gestured = true;
                        }
                        // The fingers' midpoint moved: that is the scroll. The delta is signed
                        // the way a wheel event is (positive = the content moves down/right) and
                        // the content follows the fingers, so it is their own motion.
                        GestureStep::Pan(PhysicalPosition {
                            x: (new_midpoint.x - midpoint.x) * PAN_SPEED,
                            y: (new_midpoint.y - midpoint.y) * PAN_SPEED,
                        })
                    }
                    Gesture::Undecided => GestureStep::None,
                }
            }
            _ => GestureStep::None,
        }
    }

    /// Update the tracked positions of the fingers in `motion_event`, keeping the set in step with
    /// the glass (adding fingers that appeared, dropping the ones that left).
    fn sync_touch_points(&mut self, motion_event: &android_activity::input::MotionEvent<'_>) {
        let seen: Vec<(i32, PhysicalPosition<f64>)> = motion_event
            .pointers()
            .map(|pointer| {
                (
                    pointer.pointer_id(),
                    PhysicalPosition {
                        x: pointer.x() as f64,
                        y: pointer.y() as f64,
                    },
                )
            })
            .collect();
        if seen.len() == self.touch_points.len() {
            // Same fingers: just refresh their positions.
            self.touch_points = seen;
            return;
        }
        // The finger count changed mid-gesture (e.g. a third finger landed): keep the ones we know
        // and adopt the new ones, so the midpoint stays meaningful for the fingers we do track.
        for (id, position) in seen {
            match self.touch_points.iter_mut().find(|(known, _)| *known == id) {
                Some((_, known_position)) => *known_position = position,
                None => self.touch_points.push((id, position)),
            }
        }
    }

    /// The midpoint of exactly two tracked fingers, if both are known.
    fn touch_midpoint(&self) -> Option<PhysicalPosition<f64>> {
        let [(_, a), (_, b)] = self.touch_points.as_slice() else {
            return None;
        };
        Some(PhysicalPosition {
            x: (a.x + b.x) / 2.0,
            y: (a.y + b.y) / 2.0,
        })
    }

    /// The distance between exactly two tracked fingers, if both are known.
    fn touch_spread(&self) -> Option<f64> {
        let [(_, a), (_, b)] = self.touch_points.as_slice() else {
            return None;
        };
        Some(((a.x - b.x).powi(2) + (a.y - b.y).powi(2)).sqrt())
    }

    /// The angle of the vector between exactly two tracked fingers, if both are known.
    /// Uses the vector from the lower pointer_id to higher pointer_id for stable direction.
    fn touch_angle(&self) -> Option<f64> {
        let [a, b] = self.touch_points.as_slice() else {
            return None;
        };
        let (first, second) = if a.0 < b.0 { (&a.1, &b.1) } else { (&b.1, &a.1) };
        Some((second.y - first.y).atan2(second.x - first.x))
    }

    /// Bit mask of the modifier keys whose own DOWN event was seen and whose UP event has not
    /// arrived yet (AMETA_SHIFT_ON/AMETA_ALT_ON/AMETA_CTRL_ON/AMETA_META_ON).
    fn held_modifier_meta_bits(&self) -> u32 {
        let mut bits = 0u32;
        if self.held_shift_left || self.held_shift_right {
            bits |= 0x1;
        }
        if self.held_alt_left || self.held_alt_right {
            bits |= 0x2;
        }
        if self.held_ctrl_left || self.held_ctrl_right {
            bits |= 0x1000;
        }
        if self.held_meta_left || self.held_meta_right {
            bits |= 0x10000;
        }
        bits
    }

    /// Merge a key event's framework meta state with the modifier keys tracked from their own
    /// key events. The tracked state is authoritative for the release of the modifier key itself,
    /// so a stale AMETA_*_ON on the UP event cannot leave a modifier stuck.
    fn track_key_event_modifiers(&mut self, key: &android_activity::input::KeyEvent<'_>) -> MetaState {
        let is_down = matches!(key.action(), KeyAction::Down);
        let mut bits = key.meta_state().0;
        match key.key_code() {
            Keycode::CtrlLeft => {
                self.held_ctrl_left = is_down;
                if is_down {
                    bits |= 0x1000;
                } else {
                    bits &= !0x1000;
                }
            }
            Keycode::CtrlRight => {
                self.held_ctrl_right = is_down;
                if is_down {
                    bits |= 0x1000;
                } else {
                    bits &= !0x1000;
                }
            }
            Keycode::ShiftLeft => {
                self.held_shift_left = is_down;
                if is_down {
                    bits |= 0x1;
                } else {
                    bits &= !0x1;
                }
            }
            Keycode::ShiftRight => {
                self.held_shift_right = is_down;
                if is_down {
                    bits |= 0x1;
                } else {
                    bits &= !0x1;
                }
            }
            Keycode::AltLeft => {
                self.held_alt_left = is_down;
                if is_down {
                    bits |= 0x2;
                } else {
                    bits &= !0x2;
                }
            }
            Keycode::AltRight => {
                self.held_alt_right = is_down;
                if is_down {
                    bits |= 0x2;
                } else {
                    bits &= !0x2;
                }
            }
            Keycode::MetaLeft => {
                self.held_meta_left = is_down;
                if is_down {
                    bits |= 0x10000;
                } else {
                    bits &= !0x10000;
                }
            }
            Keycode::MetaRight => {
                self.held_meta_right = is_down;
                if is_down {
                    bits |= 0x10000;
                } else {
                    bits &= !0x10000;
                }
            }
            _ => {}
        }
        // Keep a modifier held while its partner key is still down; a released modifier is
        // cleared above even if the framework reported it stale on the UP event.
        bits |= self.held_modifier_meta_bits() & !match key.key_code() {
            Keycode::CtrlLeft | Keycode::CtrlRight
                if !self.held_ctrl_left && !self.held_ctrl_right =>
            {
                0x1000
            }
            Keycode::ShiftLeft | Keycode::ShiftRight
                if !self.held_shift_left && !self.held_shift_right =>
            {
                0x1
            }
            Keycode::AltLeft | Keycode::AltRight if !self.held_alt_left && !self.held_alt_right => {
                0x2
            }
            Keycode::MetaLeft | Keycode::MetaRight
                if !self.held_meta_left && !self.held_meta_right =>
            {
                0x10000
            }
            _ => 0,
        };
        MetaState(bits)
    }

    fn update_modifiers<F>(
        &mut self,
        meta_state: MetaState,
        callback: &mut F,
    ) where
        F: FnMut(event::Event<T>, &RootAEL),
    {
        let mut mods = ModifiersState::empty();
        mods.set(ModifiersState::SHIFT, meta_state.shift_on());
        mods.set(ModifiersState::CONTROL, meta_state.ctrl_on());
        mods.set(ModifiersState::ALT, meta_state.alt_on());
        mods.set(ModifiersState::SUPER, meta_state.meta_on());

        if mods != self.modifiers_state {
            self.modifiers_state = mods;
            callback(
                event::Event::WindowEvent {
                    window_id: window::WindowId(WindowId),
                    event: event::WindowEvent::ModifiersChanged(self.modifiers_state.into()),
                },
                self.window_target(),
            );
        }
    }

    fn handle_input_event<F>(
        &mut self,
        android_app: &AndroidApp,
        event: &InputEvent<'_>,
        callback: &mut F,
    ) -> InputStatus
    where
        F: FnMut(event::Event<T>, &RootAEL),
    {
        let mut input_status = InputStatus::Handled;
        match event {
            InputEvent::MotionEvent(motion_event) => {
                self.update_modifiers(motion_event.meta_state(), callback);
                let window_id = window::WindowId(WindowId);
                let device_id = event::DeviceId(DeviceId(motion_event.device_id()));

                // Upstream winit turned *every* motion action into a touch event and dropped
                // everything else (`_ => None // TODO mouse events`), so a connected mouse
                // behaved like a fingertip: no right click, no wheel scrolling, no hover, and
                // egui flipped into its touch-screen interpretation as soon as the mouse
                // moved. Events from pointer-class devices (mouse/trackball/touchpad by
                // source, or anything whose tool is a mouse) are translated to real winit
                // pointer events here; fingers and styluses keep the upstream touch path.
                //
                // What the device is comes from its source *and* from the tool it was used
                // with: Android describes a device by a bitmask of source flags, and a
                // touchpad's is a combination of two of them (`SOURCE_MOUSE |
                // SOURCE_TOUCHPAD`), so matching the whole value against one constant
                // matches nothing at all — and a device that matches nothing is taken for a
                // finger on the glass, which is how a trackpad's scroll ended up dragging
                // the document around instead of scrolling it.
                let tool_type = if motion_event.pointer_count() > 0 {
                    motion_event.pointer_at_index(0).tool_type()
                } else {
                    ToolType::Unknown
                };
                let device = device_kind::classify(
                    u32::from(motion_event.source()),
                    match tool_type {
                        ToolType::Unknown => device_kind::Tool::Unknown,
                        ToolType::Finger => device_kind::Tool::Finger,
                        ToolType::Stylus => device_kind::Tool::Stylus,
                        ToolType::Mouse => device_kind::Tool::Mouse,
                        _ => device_kind::Tool::Other,
                    },
                );
                let pointer_class = device.pointer;
                // A touchpad is a pointing device whose tool is a finger: its scroll is
                // smooth and continuous, where a mouse's is a number of notches.
                let touchpad = device.touchpad;

                // A hardware touchpad's gesture: a two-finger slide or a pinch.
                let pad_gesture = match motion_event.classification() {
                    Classification::TwoFingerSwipe | Classification::MultiFingerSwipe => PadGesture::Scroll,
                    Classification::Pinch => PadGesture::Pinch,
                    _ => PadGesture::None,
                };
                if pad_gesture == PadGesture::None
                    && matches!(motion_event.action(), MotionAction::Down | MotionAction::ButtonPress)
                {
                    android_app.reset_ime_composing_if_dirty();
                }
                if pad_gesture != PadGesture::None {
                    if self.secondary_pointer_down {
                        self.secondary_pointer_down = false;
                        callback(
                            event::Event::WindowEvent {
                                window_id,
                                event: event::WindowEvent::MouseInput {
                                    device_id,
                                    state: event::ElementState::Released,
                                    button: event::MouseButton::Right,
                                },
                            },
                            self.window_target(),
                        );
                    }
                    if self.tertiary_pointer_down {
                        self.tertiary_pointer_down = false;
                        callback(
                            event::Event::WindowEvent {
                                window_id,
                                event: event::WindowEvent::MouseInput {
                                    device_id,
                                    state: event::ElementState::Released,
                                    button: event::MouseButton::Middle,
                                },
                            },
                            self.window_target(),
                        );
                    }
                    if device_kind::button_on_release_event(&mut self.primary_pointer_down) {
                        callback(
                            event::Event::WindowEvent {
                                window_id,
                                event: event::WindowEvent::MouseInput {
                                    device_id,
                                    state: event::ElementState::Released,
                                    button: event::MouseButton::Left,
                                },
                            },
                            self.window_target(),
                        );
                    }
                    let position = motion_event
                        .pointers()
                        .next()
                        .map(|pointer| pointer_position(&pointer));
                    match motion_event.action() {
                        MotionAction::Down | MotionAction::PointerDown => {
                            // The gesture starts here: the pointer is where the cursor is.
                            self.pad_position = position;
                            self.pad_spread = None;
                            if let Some(position) = position {
                                callback(
                                    event::Event::WindowEvent {
                                        window_id,
                                        event: event::WindowEvent::CursorMoved {
                                            device_id,
                                            position,
                                        },
                                    },
                                    self.window_target(),
                                );
                            }
                            match pad_gesture {
                                PadGesture::Scroll => {
                                    callback(
                                        event::Event::WindowEvent {
                                            window_id,
                                            event: event::WindowEvent::MouseWheel {
                                                device_id,
                                                delta: event::MouseScrollDelta::PixelDelta(
                                                    PhysicalPosition { x: 0.0, y: 0.0 },
                                                ),
                                                phase: event::TouchPhase::Started,
                                            },
                                        },
                                        self.window_target(),
                                    );
                                }
                                PadGesture::Pinch => {
                                    callback(
                                        event::Event::WindowEvent {
                                            window_id,
                                            event: event::WindowEvent::PinchGesture {
                                                device_id,
                                                delta: 0.0,
                                                phase: event::TouchPhase::Started,
                                            },
                                        },
                                        self.window_target(),
                                    );
                                }
                                PadGesture::None => {}
                            }
                        }
                        MotionAction::Up | MotionAction::PointerUp | MotionAction::Cancel => {
                            self.pad_position = None;
                            self.pad_spread = None;
                            let phase = if motion_event.action() == MotionAction::Cancel {
                                event::TouchPhase::Cancelled
                            } else {
                                event::TouchPhase::Ended
                            };
                            match pad_gesture {
                                PadGesture::Scroll => {
                                    callback(
                                        event::Event::WindowEvent {
                                            window_id,
                                            event: event::WindowEvent::MouseWheel {
                                                device_id,
                                                delta: event::MouseScrollDelta::PixelDelta(
                                                    PhysicalPosition { x: 0.0, y: 0.0 },
                                                ),
                                                phase,
                                            },
                                        },
                                        self.window_target(),
                                    );
                                }
                                PadGesture::Pinch => {
                                    callback(
                                        event::Event::WindowEvent {
                                            window_id,
                                            event: event::WindowEvent::PinchGesture {
                                                device_id,
                                                delta: 0.0,
                                                phase,
                                            },
                                        },
                                        self.window_target(),
                                    );
                                }
                                PadGesture::None => {}
                            }
                        }
                        MotionAction::Move => match pad_gesture {
                            PadGesture::Scroll => {
                                // The pointer walks with the scroll, so the distance it
                                // walked is the scroll — the same pixels, in the same
                                // direction, as a two-finger drag on the glass.
                                if let Some(current) = position {
                                    if self.pad_position.is_none() {
                                        callback(
                                            event::Event::WindowEvent {
                                                window_id,
                                                event: event::WindowEvent::CursorMoved {
                                                    device_id,
                                                    position: current,
                                                },
                                            },
                                            self.window_target(),
                                        );
                                    }
                                    let delta = self.pad_position.map_or(
                                        PhysicalPosition { x: 0.0, y: 0.0 },
                                        |previous| PhysicalPosition {
                                            x: current.x - previous.x,
                                            y: current.y - previous.y,
                                        },
                                    );
                                    self.pad_position = Some(current);
                                    if delta.x != 0.0 || delta.y != 0.0 {
                                        trace!("Trackpad scroll {device_id:?} {delta:?}");
                                        callback(
                                            event::Event::WindowEvent {
                                                window_id,
                                                event: event::WindowEvent::MouseWheel {
                                                    device_id,
                                                    delta: event::MouseScrollDelta::PixelDelta(
                                                        delta,
                                                    ),
                                                    phase: event::TouchPhase::Moved,
                                                },
                                            },
                                            self.window_target(),
                                        );
                                    }
                                }
                            }
                            PadGesture::Pinch => {
                                // The two pointers move apart or together: how much they
                                // changed is the zoom, relative to the last step.
                                let spread = pointer_spread(&motion_event);
                                if let Some(current) = spread {
                                    let factor = self.pad_spread.map_or(1.0, |previous| {
                                        if previous > 0.0 {
                                            current / previous
                                        } else {
                                            1.0
                                        }
                                    });
                                    self.pad_spread = Some(current);
                                    if factor != 1.0 {
                                        trace!("Trackpad pinch {device_id:?} {factor:?}");
                                        callback(
                                            event::Event::WindowEvent {
                                                window_id,
                                                event: event::WindowEvent::PinchGesture {
                                                    device_id,
                                                    // The log of the factor: `egui` turns it
                                                    // back into the factor itself.
                                                    delta: factor.ln(),
                                                    phase: event::TouchPhase::Moved,
                                                },
                                            },
                                            self.window_target(),
                                        );
                                    }
                                }
                            }
                            PadGesture::None => {}
                        },
                        _ => {}
                    }
                    return input_status;
                }

                match motion_event.action() {
                    // Hover: the cursor moves without any button held. Ordered before the
                    // button/move arms so a hovering mouse never lands in the touch path.
                    MotionAction::HoverMove
                    | MotionAction::HoverEnter
                    | MotionAction::HoverExit =>
                    {
                        if let Some(p) = motion_event.pointers().next() {
                            if matches!(p.tool_type(), ToolType::Stylus | ToolType::Eraser) {
                                self.last_stylus_seen = Some(Instant::now());
                            }
                        }
                        let position = motion_event
                            .pointers()
                            .next()
                            .map(|pointer| pointer_position(&pointer));
                        if let Some(position) = position {
                            trace!("Hover {device_id:?} loc={position:?}");
                            if motion_event.action() == MotionAction::HoverEnter {
                                callback(
                                    event::Event::WindowEvent {
                                        window_id,
                                        event: event::WindowEvent::CursorEntered { device_id },
                                    },
                                    self.window_target(),
                                );
                            }
                            callback(
                                event::Event::WindowEvent {
                                    window_id,
                                    event: event::WindowEvent::CursorMoved {
                                        device_id,
                                        position,
                                    },
                                },
                                self.window_target(),
                            );
                            if motion_event.action() == MotionAction::HoverExit && !pointer_class {
                                callback(
                                    event::Event::WindowEvent {
                                        window_id,
                                        event: event::WindowEvent::CursorLeft { device_id },
                                    },
                                    self.window_target(),
                                );
                            }
                        }
                        // Let the view hierarchy see the hover too. `ViewRootImpl` owns the
                        // Android pointer icon: it resolves the icon from the hovered view and
                        // hands the type to the input manager. A native activity consumes every
                        // input event in `android-activity`, so without this the hover never
                        // reaches `ViewRootImpl`, its pointer-icon cache stays empty, and
                        // `View.setPointerIcon` has nothing to refresh — which is why the
                        // cursor never changed no matter what the app set. Passing the hover
                        // through costs nothing: no view handles it, and the app has already
                        // seen the same event here.
                        input_status = InputStatus::Unhandled;
                    }
                    // Wheel scrolling.
                    //
                    // Chromium draws the same line in the WebView build: a mouse wheel reports
                    // notches (`DOM_DELTA_LINE`) and a trackpad reports smooth, continuous
                    // amounts in pixels (`DOM_DELTA_PIXEL`). Android normalises a mouse's
                    // wheel to ±1 per notch on the scroll axes; a touchpad reports the same
                    // axes, but continuously — and the two are told apart by the *device*, not
                    // by the size of the number: a touchpad's source is `SOURCE_TOUCHPAD`, or
                    // a mouse source whose tool is a finger.
                    //
                    // A hardware touchpad's own two-finger gesture does not come through here
                    // at all: Android reports it as a classified motion event (a pointer that
                    // walks across the screen), which is handled above.
                    //
                    // Deciding by the size of the amount instead (a threshold above which the
                    // amount was treated as pixels) made the scroll jump by a different factor
                    // as soon as a touchpad's amount grew past it, and sent a mouse's notches
                    // down the smooth path, where they fed the momentum and the page coasted
                    // on after the wheel had stopped — a scroll that felt like it happened
                    // twice.
                    MotionAction::Scroll => {
                        let pointer_info = motion_event.pointers().next().map(|pointer| {
                            (
                                pointer_position(&pointer),
                                pointer.axis_value(Axis::Vscroll),
                                pointer.axis_value(Axis::Hscroll),
                            )
                        });
                        if let Some((position, vertical, horizontal)) = pointer_info {
                            callback(
                                event::Event::WindowEvent {
                                    window_id,
                                    event: event::WindowEvent::CursorMoved {
                                        device_id,
                                        position,
                                    },
                                },
                                self.window_target(),
                            );
                            if vertical != 0.0 || horizontal != 0.0 {
                                let scale = MonitorHandle::new(self.android_app.clone()).scale_factor();
                                let delta = if touchpad {
                                    event::MouseScrollDelta::PixelDelta(PhysicalPosition {
                                        x: f64::from(horizontal) * POINTS_PER_AXIS * scale,
                                        y: f64::from(vertical) * POINTS_PER_AXIS * scale,
                                    })
                                } else {
                                    event::MouseScrollDelta::LineDelta(horizontal, vertical)
                                };
                                trace!("Scroll {device_id:?} {delta:?}");
                                callback(
                                    event::Event::WindowEvent {
                                        window_id,
                                        event: event::WindowEvent::MouseWheel {
                                            device_id,
                                            delta,
                                            phase: event::TouchPhase::Moved,
                                        },
                                    },
                                    self.window_target(),
                                );
                            }
                        }
                    }
                    // Secondary/middle/back/forward buttons (the primary one arrives as
                    // plain Down/Up). The cursor position is reported first so egui has a
                    // valid pointer position to interpret the button change against.
                    MotionAction::ButtonPress | MotionAction::ButtonRelease if pointer_class => {
                        let state = if motion_event.action() == MotionAction::ButtonPress {
                            event::ElementState::Pressed
                        } else {
                            event::ElementState::Released
                        };
                        if let Some(position) = motion_event
                            .pointers()
                            .next()
                            .map(|pointer| pointer_position(&pointer))
                        {
                            callback(
                                event::Event::WindowEvent {
                                    window_id,
                                    event: event::WindowEvent::CursorMoved {
                                        device_id,
                                        position,
                                    },
                                },
                                self.window_target(),
                            );
                        }
                        let button_state = motion_event.button_state().0;
                        let mut button = android_mouse_button(motion_event.action_button());
                        if matches!(button, event::MouseButton::Other(0)) {
                            // Pre-API-33 or drivers leaving action_button unset: infer from button_state / tracked state.
                            if state == event::ElementState::Pressed {
                                if (button_state & (device_kind::BUTTON_SECONDARY | device_kind::BUTTON_BACK) != 0)
                                    && !self.secondary_pointer_down
                                {
                                    button = event::MouseButton::Right;
                                } else if (button_state & device_kind::BUTTON_TERTIARY != 0)
                                    && !self.tertiary_pointer_down
                                {
                                    button = event::MouseButton::Middle;
                                } else if (button_state & device_kind::BUTTON_PRIMARY != 0)
                                    && !self.primary_pointer_down
                                {
                                    button = event::MouseButton::Left;
                                }
                            } else if self.secondary_pointer_down
                                && (button_state & (device_kind::BUTTON_SECONDARY | device_kind::BUTTON_BACK) == 0)
                            {
                                button = event::MouseButton::Right;
                            } else if self.tertiary_pointer_down
                                && (button_state & device_kind::BUTTON_TERTIARY == 0)
                            {
                                button = event::MouseButton::Middle;
                            } else if self.primary_pointer_down
                                && (button_state & device_kind::BUTTON_PRIMARY == 0)
                            {
                                button = event::MouseButton::Left;
                            }
                        }
                        let pressed = state == event::ElementState::Pressed;
                        let should_send = match button {
                            event::MouseButton::Left => {
                                if pressed {
                                    device_kind::button_on_press_event(&mut self.primary_pointer_down)
                                } else {
                                    device_kind::button_on_release_event(&mut self.primary_pointer_down)
                                }
                            }
                            event::MouseButton::Right => {
                                if pressed {
                                    device_kind::button_on_press_event(&mut self.secondary_pointer_down)
                                } else {
                                    device_kind::button_on_release_event(&mut self.secondary_pointer_down)
                                }
                            }
                            event::MouseButton::Middle => {
                                if pressed {
                                    device_kind::button_on_press_event(&mut self.tertiary_pointer_down)
                                } else {
                                    device_kind::button_on_release_event(&mut self.tertiary_pointer_down)
                                }
                            }
                            _ => true,
                        };
                        if should_send {
                            trace!("Button {device_id:?} {state:?} {button:?}");
                            callback(
                                event::Event::WindowEvent {
                                    window_id,
                                    event: event::WindowEvent::MouseInput {
                                        device_id,
                                        state,
                                        button,
                                    },
                                },
                                self.window_target(),
                            );
                        }
                    }
                    // Mouse-class down/up/move/cancel: pointer events, never `Touch` (a
                    // single `Event::Touch` would make egui treat every later mouse move as
                    // a finger drag on a touch screen).
                    MotionAction::Down
                    | MotionAction::PointerDown
                    | MotionAction::Up
                    | MotionAction::PointerUp
                    | MotionAction::Move
                    | MotionAction::Cancel
                        if pointer_class =>
                    {
                        let single_pointer = matches!(
                            motion_event.action(),
                            MotionAction::Down
                                | MotionAction::PointerDown
                                | MotionAction::Up
                                | MotionAction::PointerUp
                        );
                        let button_state = motion_event.button_state().0;
                        let is_secondary = (button_state
                            & (device_kind::BUTTON_SECONDARY | device_kind::BUTTON_BACK))
                            != 0;
                        let is_tertiary = (button_state & device_kind::BUTTON_TERTIARY) != 0;
                        let mut button_events = [None, None, None];
                        match motion_event.action() {
                            MotionAction::Down | MotionAction::PointerDown => {
                                if is_secondary
                                    && device_kind::button_on_press_event(
                                        &mut self.secondary_pointer_down,
                                    )
                                {
                                    button_events[0] = Some((
                                        event::MouseButton::Right,
                                        event::ElementState::Pressed,
                                    ));
                                }
                                if is_tertiary
                                    && device_kind::button_on_press_event(
                                        &mut self.tertiary_pointer_down,
                                    )
                                {
                                    button_events[1] = Some((
                                        event::MouseButton::Middle,
                                        event::ElementState::Pressed,
                                    ));
                                }
                                // Only fall back to button_state == 0 (tap) on touchpads so a
                                // physical mouse right-click starting with button_state == 0 on
                                // One UI 8.0 never emits a spurious Left click.
                                if device_kind::primary_button_on_down(
                                    &mut self.primary_pointer_down,
                                    button_state,
                                    touchpad,
                                ) {
                                    button_events[2] = Some((
                                        event::MouseButton::Left,
                                        event::ElementState::Pressed,
                                    ));
                                }
                            }
                            MotionAction::Move => {
                                // Sync any button pressed mid-move without an earlier Down/ButtonPress
                                // (e.g. a drag whose initial Down arrived with button_state == 0).
                                if is_secondary
                                    && device_kind::button_on_press_event(
                                        &mut self.secondary_pointer_down,
                                    )
                                {
                                    button_events[0] = Some((
                                        event::MouseButton::Right,
                                        event::ElementState::Pressed,
                                    ));
                                }
                                if is_tertiary
                                    && device_kind::button_on_press_event(
                                        &mut self.tertiary_pointer_down,
                                    )
                                {
                                    button_events[1] = Some((
                                        event::MouseButton::Middle,
                                        event::ElementState::Pressed,
                                    ));
                                }
                                if (button_state & device_kind::BUTTON_PRIMARY != 0)
                                    && device_kind::button_on_press_event(
                                        &mut self.primary_pointer_down,
                                    )
                                {
                                    button_events[2] = Some((
                                        event::MouseButton::Left,
                                        event::ElementState::Pressed,
                                    ));
                                }
                            }
                            MotionAction::Up | MotionAction::PointerUp | MotionAction::Cancel => {
                                if device_kind::button_on_release_event(
                                    &mut self.secondary_pointer_down,
                                ) {
                                    button_events[0] = Some((
                                        event::MouseButton::Right,
                                        event::ElementState::Released,
                                    ));
                                }
                                if device_kind::button_on_release_event(
                                    &mut self.tertiary_pointer_down,
                                ) {
                                    button_events[1] = Some((
                                        event::MouseButton::Middle,
                                        event::ElementState::Released,
                                    ));
                                }
                                if device_kind::button_on_release_event(
                                    &mut self.primary_pointer_down,
                                ) {
                                    button_events[2] = Some((
                                        event::MouseButton::Left,
                                        event::ElementState::Released,
                                    ));
                                }
                            }
                            _ => {}
                        }
                        let pointers: Box<
                            dyn Iterator<Item = android_activity::input::Pointer<'_>>,
                        > = if single_pointer {
                            Box::new(std::iter::once(
                                motion_event.pointer_at_index(motion_event.pointer_index()),
                            ))
                        } else {
                            Box::new(motion_event.pointers())
                        };

                        let mut button_sent = false;
                        for pointer in pointers {
                            let position = pointer_position(&pointer);
                            trace!("Pointer {device_id:?} loc={position:?}, pointer={pointer:?}");
                            callback(
                                event::Event::WindowEvent {
                                    window_id,
                                    event: event::WindowEvent::CursorMoved {
                                        device_id,
                                        position,
                                    },
                                },
                                self.window_target(),
                            );
                            if !button_sent {
                                button_sent = true;
                                for (button, state) in button_events.into_iter().flatten() {
                                    callback(
                                        event::Event::WindowEvent {
                                            window_id,
                                            event: event::WindowEvent::MouseInput {
                                                device_id,
                                                state,
                                                button,
                                            },
                                        },
                                        self.window_target(),
                                    );
                                }
                            }
                        }
                    }
                    // Fingers and styluses (and any device we don't classify as a pointer):
                    // the upstream touch path, plus the two-finger gesture recognition
                    // (`recognise_touch_gesture`). A two-finger pan emits `MouseWheel` and a
                    // pinch emits `PinchGesture`, the same two things a trackpad's wheel and
                    // pinch turn into in a browser; every other gesture falls through to the
                    // touch path unchanged, so single-finger taps and drags keep working
                    // exactly as before.
                    MotionAction::Down
                    | MotionAction::PointerDown
                    | MotionAction::Up
                    | MotionAction::PointerUp
                    | MotionAction::Move
                    | MotionAction::Cancel => {
                        let any_stylus = motion_event.pointers().any(|p| matches!(p.tool_type(), ToolType::Stylus | ToolType::Eraser));
                        if any_stylus {
                            self.last_stylus_seen = Some(Instant::now());
                            match motion_event.action() {
                                MotionAction::Down | MotionAction::PointerDown | MotionAction::Move => self.stylus_down = true,
                                MotionAction::Up | MotionAction::PointerUp | MotionAction::Cancel => self.stylus_down = false,
                                _ => {}
                            }
                        } else if self.stylus_down || self.last_stylus_seen.as_ref().map_or(false, |t| t.elapsed() < Duration::from_millis(500)) {
                            trace!("Palm rejection: dropping finger touch while stylus is active/near");
                            return input_status;
                        }

                        if !any_stylus {
                            match self.recognise_touch_gesture(motion_event) {
                                GestureStep::Pan(delta) => {
                                    trace!("Two-finger scroll {device_id:?} {delta:?}");
                                    if let Some(midpoint) = self.touch_midpoint() {
                                        callback(
                                            event::Event::WindowEvent {
                                                window_id,
                                                event: event::WindowEvent::CursorMoved {
                                                    device_id,
                                                    position: midpoint,
                                                },
                                            },
                                            self.window_target(),
                                        );
                                    }
                                    callback(
                                        event::Event::WindowEvent {
                                            window_id,
                                            event: event::WindowEvent::MouseWheel {
                                                device_id,
                                                delta: event::MouseScrollDelta::PixelDelta(delta),
                                                phase: event::TouchPhase::Moved,
                                            },
                                        },
                                        self.window_target(),
                                    );
                                    return input_status;
                                }
                                GestureStep::Pinch(factor) => {
                                    trace!("Two-finger pinch {device_id:?} {factor:?}");
                                    if let Some(midpoint) = self.touch_midpoint() {
                                        callback(
                                            event::Event::WindowEvent {
                                                window_id,
                                                event: event::WindowEvent::CursorMoved {
                                                    device_id,
                                                    position: midpoint,
                                                },
                                            },
                                            self.window_target(),
                                        );
                                    }
                                    callback(
                                        event::Event::WindowEvent {
                                            window_id,
                                            event: event::WindowEvent::PinchGesture {
                                                device_id,
                                                // The log of the factor: `egui` turns it back into
                                                // the factor itself.
                                                delta: factor.ln(),
                                                phase: event::TouchPhase::Moved,
                                            },
                                        },
                                        self.window_target(),
                                    );
                                    return input_status;
                                }
                                GestureStep::Rotate(delta) => {
                                    trace!("Two-finger rotate {device_id:?} {delta:?}");
                                    if let Some(midpoint) = self.touch_midpoint() {
                                        callback(
                                            event::Event::WindowEvent {
                                                window_id,
                                                event: event::WindowEvent::CursorMoved {
                                                    device_id,
                                                    position: midpoint,
                                                },
                                            },
                                            self.window_target(),
                                        );
                                    }
                                    callback(
                                        event::Event::WindowEvent {
                                            window_id,
                                            event: event::WindowEvent::RotationGesture {
                                                device_id,
                                                delta,
                                                phase: event::TouchPhase::Moved,
                                            },
                                        },
                                        self.window_target(),
                                    );
                                    return input_status;
                                }
                                GestureStep::PinchAndRotate { factor, rotation } => {
                                    trace!("Two-finger pinch & rotate {device_id:?} {factor:?} {rotation:?}");
                                    if let Some(midpoint) = self.touch_midpoint() {
                                        callback(
                                            event::Event::WindowEvent {
                                                window_id,
                                                event: event::WindowEvent::CursorMoved {
                                                    device_id,
                                                    position: midpoint,
                                                },
                                            },
                                            self.window_target(),
                                        );
                                    }
                                    callback(
                                        event::Event::WindowEvent {
                                            window_id,
                                            event: event::WindowEvent::PinchGesture {
                                                device_id,
                                                delta: factor.ln(),
                                                phase: event::TouchPhase::Moved,
                                            },
                                        },
                                        self.window_target(),
                                    );
                                    callback(
                                        event::Event::WindowEvent {
                                            window_id,
                                            event: event::WindowEvent::RotationGesture {
                                                device_id,
                                                delta: rotation,
                                                phase: event::TouchPhase::Moved,
                                            },
                                        },
                                        self.window_target(),
                                    );
                                    return input_status;
                                }
                                GestureStep::Tap(count) => {
                                    info!("Multi-finger tap gesture: {count} fingers (emitting {})", if count == 2 { "Undo (Ctrl+Z)" } else { "Redo (Ctrl+Shift+Z)" });
                                    let (ctrl, shift) = match count {
                                        2 => (true, false), // 2 fingers = Undo (Ctrl+Z)
                                        3 => (true, true),  // 3 fingers = Redo (Ctrl+Shift+Z)
                                        _ => (false, false),
                                    };
                                    if ctrl {
                                        let emit_key = |cb: &mut F, code: keyboard::KeyCode, key: keyboard::Key, st: event::ElementState| {
                                            cb(
                                                event::Event::WindowEvent {
                                                    window_id,
                                                    event: event::WindowEvent::KeyboardInput {
                                                        device_id,
                                                        event: event::KeyEvent {
                                                            state: st,
                                                            physical_key: keyboard::PhysicalKey::Code(code),
                                                            logical_key: key,
                                                            location: keyboard::KeyLocation::Standard,
                                                            repeat: false,
                                                            text: None,
                                                            platform_specific: KeyEventExtra {},
                                                        },
                                                        is_synthetic: false,
                                                    },
                                                },
                                                self.window_target(),
                                            );
                                        };

                                        let mut tap_mods = ModifiersState::CONTROL;
                                        if shift {
                                            tap_mods |= ModifiersState::SHIFT;
                                        }
                                        callback(
                                            event::Event::WindowEvent {
                                                window_id,
                                                event: event::WindowEvent::ModifiersChanged(tap_mods.into()),
                                            },
                                            self.window_target(),
                                        );

                                        // 1. ControlLeft down
                                        emit_key(callback, keyboard::KeyCode::ControlLeft, keyboard::Key::Named(keyboard::NamedKey::Control), event::ElementState::Pressed);
                                        if shift {
                                            // 2. ShiftLeft down
                                            emit_key(callback, keyboard::KeyCode::ShiftLeft, keyboard::Key::Named(keyboard::NamedKey::Shift), event::ElementState::Pressed);
                                        }

                                        // 3. KeyZ down and up
                                        let z_key = keyboard::Key::Character(smol_str::SmolStr::new(if shift { "Z" } else { "z" }));
                                        emit_key(callback, keyboard::KeyCode::KeyZ, z_key.clone(), event::ElementState::Pressed);
                                        emit_key(callback, keyboard::KeyCode::KeyZ, z_key, event::ElementState::Released);

                                        if shift {
                                            // 4. ShiftLeft up
                                            emit_key(callback, keyboard::KeyCode::ShiftLeft, keyboard::Key::Named(keyboard::NamedKey::Shift), event::ElementState::Released);
                                        }
                                        // 5. ControlLeft up
                                        emit_key(callback, keyboard::KeyCode::ControlLeft, keyboard::Key::Named(keyboard::NamedKey::Control), event::ElementState::Released);

                                        callback(
                                            event::Event::WindowEvent {
                                                window_id,
                                                event: event::WindowEvent::ModifiersChanged(self.modifiers_state.into()),
                                            },
                                            self.window_target(),
                                        );
                                    }
                                    return input_status;
                                }
                                GestureStep::None => {}
                            }

                            // Two or more fingers on the glass: the gesture belongs to the backend
                            // (a scroll or a zoom), so the fingers are not reported as touches —
                            // egui would read them as a drag, or as a pinch of its own.
                            if self.touch_points.len() >= 2 {
                                // A second finger just landed: the first finger's touch, which egui
                                // took for a pointer press, is cancelled, so the gesture does not
                                // start a text selection. The finger is still on the glass, so the
                                // pointer keeps its place: the canvas only takes the scroll while
                                // the pointer is over it.
                                if motion_event.action() == MotionAction::PointerDown {
                                    if let Some((id, location)) = self.gesture_pointer.take() {
                                        callback(
                                            event::Event::WindowEvent {
                                                window_id,
                                                event: event::WindowEvent::Touch(event::Touch {
                                                    device_id,
                                                    phase: event::TouchPhase::Cancelled,
                                                    location,
                                                    id: id as u64,
                                                    force: None,
                                                }),
                                            },
                                            self.window_target(),
                                        );
                                    }
                                }
                                return input_status;
                            }
                        }
                        let phase = match motion_event.action() {
                            MotionAction::Down | MotionAction::PointerDown => {
                                Some(event::TouchPhase::Started)
                            }
                            MotionAction::Up | MotionAction::PointerUp => {
                                Some(event::TouchPhase::Ended)
                            }
                            MotionAction::Move => Some(event::TouchPhase::Moved),
                            MotionAction::Cancel => Some(event::TouchPhase::Cancelled),
                            _ => None,
                        };
                        if let Some(phase) = phase {
                            let pointers: Box<
                                dyn Iterator<Item = android_activity::input::Pointer<'_>>,
                            > = match phase {
                                event::TouchPhase::Started | event::TouchPhase::Ended => {
                                    Box::new(std::iter::once(
                                        motion_event.pointer_at_index(motion_event.pointer_index()),
                                    ))
                                }
                                event::TouchPhase::Moved | event::TouchPhase::Cancelled => {
                                    Box::new(motion_event.pointers())
                                }
                            };

                            for pointer in pointers {
                                let location = PhysicalPosition {
                                    x: pointer.x() as _,
                                    y: pointer.y() as _,
                                };
                                trace!(
                                    "Input event {device_id:?}, {phase:?}, loc={location:?}, \
                                     pointer={pointer:?}"
                                );
                                let is_stylus_pointer = matches!(pointer.tool_type(), ToolType::Stylus | ToolType::Eraser);
                                let touch_id = if is_stylus_pointer {
                                    (pointer.pointer_id() as u64) | (1u64 << 32)
                                } else {
                                    pointer.pointer_id() as u64
                                };
                                let event = event::Event::WindowEvent {
                                    window_id,
                                    event: event::WindowEvent::Touch(event::Touch {
                                        device_id,
                                        phase,
                                        location,
                                        id: touch_id,
                                        force: Some(Force::Normalized(pointer.pressure() as f64)),
                                    }),
                                };
                                callback(event, self.window_target());
                                if is_stylus_pointer && (motion_event.button_state().stylus_primary() || motion_event.button_state().secondary()) {
                                    let button_event = event::Event::WindowEvent {
                                        window_id,
                                        event: event::WindowEvent::MouseInput {
                                            device_id,
                                            state: match phase {
                                                event::TouchPhase::Started | event::TouchPhase::Moved => event::ElementState::Pressed,
                                                event::TouchPhase::Ended | event::TouchPhase::Cancelled => event::ElementState::Released,
                                            },
                                            button: event::MouseButton::Right,
                                        },
                                    };
                                    callback(button_event, self.window_target());
                                }
                            }
                        }
                    }
                    // Anything else (hover/scroll/buttons on touch-only devices, actions
                    // newer than this winit, …): nothing to translate.
                    _ => {}
                }
            }
            InputEvent::KeyEvent(key) => {
                // A mouse/touchpad secondary click arrives both as the right button
                // (translated to MouseInput(Right) below) and as a synthetic Back key.
                // Forwarding that Back as BrowserBack would close the window (or open the
                // app's unsaved-changes prompt) instead of leaving the right click to egui.
                let pointer_back = device_kind::is_pointer_synthetic_back(
                    key.key_code() == Keycode::Back,
                    key.source().is_pointer_class(),
                );
                let soft_keyboard_back = key.key_code() == Keycode::Back && key.flags().soft_keyboard();
                if pointer_back {
                    // Android turns a mouse/touchpad secondary click into KEYCODE_BACK before
                    // the app sees it (the pointer ButtonPress motion event never arrives).
                    // Translate the pointer-sourced Back back into a right-button MouseInput at
                    // the cursor position egui already tracks, so context menus work on Android
                    // instead of a right click closing the window / asking to discard changes.
                    let state = match key.action() {
                        KeyAction::Down => event::ElementState::Pressed,
                        KeyAction::Up => event::ElementState::Released,
                        _ => return InputStatus::Handled,
                    };
                    let window_id = window::WindowId(WindowId);
                    callback(
                        event::Event::WindowEvent {
                            window_id,
                            event: event::WindowEvent::MouseInput {
                                device_id: event::DeviceId(DeviceId(key.device_id())),
                                state,
                                button: event::MouseButton::Right,
                            },
                        },
                        self.window_target(),
                    );
                    return InputStatus::Handled;
                }
                if soft_keyboard_back {
                    // The on-screen keyboard intercepts Back while it is showing and sends the
                    // app a keyboard-flagged simulated Back (source 0, device -1) after hiding
                    // itself. Forwarding that as BrowserBack would close the app's dialog or
                    // compose window instead of just dismissing the keyboard.
                    return InputStatus::Handled;
                }
                let effective_meta = self.track_key_event_modifiers(&key);
                self.update_modifiers(effective_meta, callback);
                match key.key_code() {
                    // Flag keys related to volume as unhandled. While winit does not have a way for
                    // applications to configure what keys to flag as handled,
                    // this appears to be a good default until winit
                    // can be configured.
                    Keycode::VolumeUp | Keycode::VolumeDown | Keycode::VolumeMute
                        if self.ignore_volume_keys =>
                    {
                        input_status = InputStatus::Unhandled
                    }
                    keycode => {
                        let state = match key.action() {
                            KeyAction::Down => event::ElementState::Pressed,
                            KeyAction::Up => event::ElementState::Released,
                            _ => event::ElementState::Released,
                        };

                        if state == event::ElementState::Pressed
                            && !matches!(
                                keycode,
                                Keycode::Unknown
                                    | Keycode::ShiftLeft
                                    | Keycode::ShiftRight
                                    | Keycode::CtrlLeft
                                    | Keycode::CtrlRight
                                    | Keycode::AltLeft
                                    | Keycode::AltRight
                                    | Keycode::MetaLeft
                                    | Keycode::MetaRight
                                    | Keycode::CapsLock
                                    | Keycode::NumLock
                                    | Keycode::ScrollLock
                                    | Keycode::Function
                                    | Keycode::Sym
                                    | Keycode::SwitchCharset
                                    | Keycode::LanguageSwitch
                            )
                        {
                            android_app.reset_ime_composing_if_dirty();
                        }

                        let key_char = keycodes::character_map_and_combine_key(
                            android_app,
                            key,
                            &mut self.combining_accent,
                        );

                        let logical_key = keycodes::to_logical(key_char, keycode);
                        let text = if state == event::ElementState::Pressed {
                            logical_key.to_text().map(smol_str::SmolStr::new)
                        } else {
                            None
                        };

                        let event = event::Event::WindowEvent {
                            window_id: window::WindowId(WindowId),
                            event: event::WindowEvent::KeyboardInput {
                                device_id: event::DeviceId(DeviceId(key.device_id())),
                                event: event::KeyEvent {
                                    state,
                                    physical_key: keycodes::to_physical_key(keycode),
                                    logical_key,
                                    location: keycodes::to_location(keycode),
                                    repeat: key.repeat_count() > 0,
                                    text,
                                    platform_specific: KeyEventExtra {},
                                },
                                is_synthetic: false,
                            },
                        };
                        callback(event, self.window_target());
                    }
                }
            }
            InputEvent::TextEvent(state) => {
                // The IME delivered composing/committed text. Deliver it to egui-winit as
                // `WindowEvent::Ime` so the Rust shell can update its text fields.
                let window_id = window::WindowId(WindowId);
                // If there is a composing region, report it as preedit; otherwise the whole
                // text is committed.
                if let Some(region) = state.compose_region {
                    let start = region.start.min(state.text.len());
                    let end = region.end.min(state.text.len());
                    if start != end || !state.text.is_empty() {
                        callback(
                            event::Event::WindowEvent {
                                window_id,
                                event: event::WindowEvent::Ime(Ime::Preedit(
                                    state.text.clone(),
                                    Some((start, end)),
                                )),
                            },
                            self.window_target(),
                        );
                    }
                } else if !state.text.is_empty() {
                    // No composing region: the whole text is committed (IME finished composing).
                    callback(
                        event::Event::WindowEvent {
                            window_id,
                            event: event::WindowEvent::Ime(Ime::Preedit(
                                state.text.clone(),
                                None,
                            )),
                        },
                        self.window_target(),
                    );
                    callback(
                        event::Event::WindowEvent {
                            window_id,
                            event: event::WindowEvent::Ime(Ime::Commit(state.text.clone())),
                        },
                        self.window_target(),
                    );
                }
            }
            InputEvent::TextAction(_action) => {
                // The IME action button (e.g. "Done", "Go", "Send") was pressed. Report it as a
                // preedit clear so egui-winit knows the IME is still active but no composing text
                // is pending.
                let window_id = window::WindowId(WindowId);
                callback(
                    event::Event::WindowEvent {
                        window_id,
                        event: event::WindowEvent::Ime(Ime::Preedit("".into(), None)),
                    },
                    self.window_target(),
                );
            }
            _ => {
                warn!("Unknown android_activity input event {event:?}")
            }
        }

        input_status
    }

    pub fn run<F>(mut self, event_handler: F) -> Result<(), EventLoopError>
    where
        F: FnMut(event::Event<T>, &event_loop::ActiveEventLoop),
    {
        self.run_on_demand(event_handler)
    }

    pub fn run_on_demand<F>(&mut self, mut event_handler: F) -> Result<(), EventLoopError>
    where
        F: FnMut(event::Event<T>, &event_loop::ActiveEventLoop),
    {
        loop {
            match self.pump_events(None, &mut event_handler) {
                PumpStatus::Exit(0) => {
                    break Ok(());
                }
                PumpStatus::Exit(code) => {
                    break Err(EventLoopError::ExitFailure(code));
                }
                _ => {
                    continue;
                }
            }
        }
    }

    pub fn pump_events<F>(&mut self, timeout: Option<Duration>, mut callback: F) -> PumpStatus
    where
        F: FnMut(event::Event<T>, &RootAEL),
    {
        if !self.loop_running {
            self.loop_running = true;

            // Reset the internal state for the loop as we start running to
            // ensure consistent behaviour in case the loop runs and exits more
            // than once
            self.pending_redraw = false;
            self.cause = StartCause::Init;
            // A window dropped as the last run ended was reported then (or never needs to be).
            let _ = self.window_dropped.get_and_reset();

            // run the initial loop iteration
            self.single_iteration(None, &mut callback);
        }

        // Consider the possibility that the `StartCause::Init` iteration could
        // request to Exit
        if !self.exiting() {
            self.poll_events_with_timeout(timeout, &mut callback);
        }
        if self.exiting() {
            self.loop_running = false;

            callback(event::Event::LoopExiting, self.window_target());

            PumpStatus::Exit(0)
        } else {
            PumpStatus::Continue
        }
    }

    fn poll_events_with_timeout<F>(&mut self, mut timeout: Option<Duration>, mut callback: F)
    where
        F: FnMut(event::Event<T>, &RootAEL),
    {
        let start = Instant::now();

        self.pending_redraw |=
            self.redraw_flag.get_and_reset() || android_activity::take_ime_wake_pending();

        timeout =
            // A redraw held back until the first window exists must not turn the wait for
            // `InitWindow` into a busy loop: `InitWindow` wakes the looper anyway.
            if self.running
                && ((self.pending_redraw && self.window_created)
                    || self.user_events_receiver.has_incoming())
            {
                // If we already have work to do then we don't want to block on the next poll
                Some(Duration::ZERO)
            } else {
                let control_flow_timeout = match self.control_flow() {
                    ControlFlow::Wait => None,
                    ControlFlow::Poll => Some(Duration::ZERO),
                    ControlFlow::WaitUntil(wait_deadline) => {
                        Some(wait_deadline.saturating_duration_since(start))
                    }
                };

                min_timeout(control_flow_timeout, timeout)
            };

        let app = self.android_app.clone(); // Don't borrow self as part of poll expression
        app.poll_events(timeout, |poll_event| {
            let mut main_event = None;

            match poll_event {
                android_activity::PollEvent::Wake => {
                    let ime_wake = android_activity::take_ime_wake_pending();
                    let redraw_requested = self.redraw_flag.get_and_reset();
                    let has_user_events = self.user_events_receiver.has_incoming();
                    if !self.running {
                        self.pending_redraw |= ime_wake || redraw_requested;
                        return;
                    }
                    if !ime_wake && !redraw_requested && !has_user_events && !self.pending_redraw {
                        // Stale wake left over from a `RedrawRequester::request_redraw()` that
                        // was already consumed inside the previous `single_iteration()`. Skip
                        // the redundant back-to-back redraw frame.
                        return;
                    }
                    self.pending_redraw |= ime_wake || redraw_requested;
                }
                android_activity::PollEvent::Timeout => {}
                android_activity::PollEvent::Main(event) => {
                    main_event = Some(event);
                }
                unknown_event => {
                    warn!("Unknown poll event {unknown_event:?} (ignored)");
                }
            }

            self.cause = match self.control_flow() {
                ControlFlow::Poll => StartCause::Poll,
                ControlFlow::Wait => StartCause::WaitCancelled {
                    start,
                    requested_resume: None,
                },
                ControlFlow::WaitUntil(deadline) => {
                    if Instant::now() < deadline {
                        StartCause::WaitCancelled {
                            start,
                            requested_resume: Some(deadline),
                        }
                    } else {
                        StartCause::ResumeTimeReached {
                            start,
                            requested_resume: deadline,
                        }
                    }
                }
            };

            self.single_iteration(main_event, &mut callback);
        });
    }

    pub fn window_target(&self) -> &event_loop::ActiveEventLoop {
        &self.window_target
    }

    pub fn create_proxy(&self) -> EventLoopProxy<T> {
        EventLoopProxy {
            user_events_sender: self.user_events_sender.clone(),
            waker: self.android_app.create_waker(),
        }
    }

    fn control_flow(&self) -> ControlFlow {
        self.window_target.p.control_flow()
    }

    fn exiting(&self) -> bool {
        self.window_target.p.exiting()
    }
}

pub struct EventLoopProxy<T: 'static> {
    user_events_sender: mpsc::Sender<T>,
    waker: AndroidAppWaker,
}

impl<T: 'static> Clone for EventLoopProxy<T> {
    fn clone(&self) -> Self {
        EventLoopProxy {
            user_events_sender: self.user_events_sender.clone(),
            waker: self.waker.clone(),
        }
    }
}

impl<T> EventLoopProxy<T> {
    pub fn send_event(&self, event: T) -> Result<(), event_loop::EventLoopClosed<T>> {
        self.user_events_sender
            .send(event)
            .map_err(|err| event_loop::EventLoopClosed(err.0))?;
        self.waker.wake();
        Ok(())
    }
}

pub struct ActiveEventLoop {
    pub(crate) app: AndroidApp,
    control_flow: Cell<ControlFlow>,
    exit: Cell<bool>,
    redraw_requester: RedrawRequester,
    drop_notifier: DropNotifier,
}

impl ActiveEventLoop {
    pub fn primary_monitor(&self) -> Option<MonitorHandle> {
        Some(MonitorHandle::new(self.app.clone()))
    }

    pub fn create_custom_cursor(&self, source: CustomCursorSource) -> CustomCursor {
        let _ = source.inner;
        CustomCursor {
            inner: PlatformCustomCursor,
        }
    }

    pub fn available_monitors(&self) -> VecDeque<MonitorHandle> {
        let mut v = VecDeque::with_capacity(1);
        v.push_back(MonitorHandle::new(self.app.clone()));
        v
    }

    #[inline]
    pub fn listen_device_events(&self, _allowed: DeviceEvents) {}

    #[cfg(feature = "rwh_05")]
    #[inline]
    pub fn raw_display_handle_rwh_05(&self) -> rwh_05::RawDisplayHandle {
        rwh_05::RawDisplayHandle::Android(rwh_05::AndroidDisplayHandle::empty())
    }

    #[inline]
    pub fn system_theme(&self) -> Option<Theme> {
        None
    }

    #[cfg(feature = "rwh_06")]
    #[inline]
    pub fn raw_display_handle_rwh_06(
        &self,
    ) -> Result<rwh_06::RawDisplayHandle, rwh_06::HandleError> {
        Ok(rwh_06::RawDisplayHandle::Android(
            rwh_06::AndroidDisplayHandle::new(),
        ))
    }

    pub(crate) fn set_control_flow(&self, control_flow: ControlFlow) {
        self.control_flow.set(control_flow)
    }

    pub(crate) fn control_flow(&self) -> ControlFlow {
        self.control_flow.get()
    }

    pub(crate) fn exit(&self) {
        self.exit.set(true)
    }

    pub(crate) fn clear_exit(&self) {
        self.exit.set(false)
    }

    pub(crate) fn exiting(&self) -> bool {
        self.exit.get()
    }

    pub(crate) fn owned_display_handle(&self) -> OwnedDisplayHandle {
        OwnedDisplayHandle
    }
}

#[derive(Clone)]
pub(crate) struct OwnedDisplayHandle;

impl OwnedDisplayHandle {
    #[cfg(feature = "rwh_05")]
    #[inline]
    pub fn raw_display_handle_rwh_05(&self) -> rwh_05::RawDisplayHandle {
        rwh_05::AndroidDisplayHandle::empty().into()
    }

    #[cfg(feature = "rwh_06")]
    #[inline]
    pub fn raw_display_handle_rwh_06(
        &self,
    ) -> Result<rwh_06::RawDisplayHandle, rwh_06::HandleError> {
        Ok(rwh_06::AndroidDisplayHandle::new().into())
    }
}

#[derive(Clone, Copy, Debug, Eq, Hash, Ord, PartialEq, PartialOrd)]
pub(crate) struct WindowId;

impl WindowId {
    pub const fn dummy() -> Self {
        WindowId
    }
}

impl From<WindowId> for u64 {
    fn from(_: WindowId) -> Self {
        0
    }
}

impl From<u64> for WindowId {
    fn from(_: u64) -> Self {
        Self
    }
}

#[derive(Clone, Copy, Debug, Eq, Hash, Ord, PartialEq, PartialOrd)]
pub struct DeviceId(i32);

impl DeviceId {
    pub const fn dummy() -> Self {
        DeviceId(0)
    }
}

#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
pub struct PlatformSpecificWindowAttributes;

pub(crate) struct Window {
    app: AndroidApp,
    redraw_requester: RedrawRequester,
    drop_notifier: DropNotifier,
}

impl Drop for Window {
    fn drop(&mut self) {
        self.drop_notifier.notify();
    }
}

impl Window {
    pub(crate) fn new(
        el: &ActiveEventLoop,
        _window_attrs: window::WindowAttributes,
    ) -> Result<Self, error::OsError> {
        // FIXME this ignores requested window attributes

        Ok(Self {
            app: el.app.clone(),
            redraw_requester: el.redraw_requester.clone(),
            drop_notifier: el.drop_notifier.clone(),
        })
    }

    pub(crate) fn maybe_queue_on_main(&self, f: impl FnOnce(&Self) + Send + 'static) {
        f(self)
    }

    pub(crate) fn maybe_wait_on_main<R: Send>(&self, f: impl FnOnce(&Self) -> R + Send) -> R {
        f(self)
    }

    pub fn id(&self) -> WindowId {
        WindowId
    }

    pub fn primary_monitor(&self) -> Option<MonitorHandle> {
        Some(MonitorHandle::new(self.app.clone()))
    }

    pub fn available_monitors(&self) -> VecDeque<MonitorHandle> {
        let mut v = VecDeque::with_capacity(1);
        v.push_back(MonitorHandle::new(self.app.clone()));
        v
    }

    pub fn current_monitor(&self) -> Option<MonitorHandle> {
        Some(MonitorHandle::new(self.app.clone()))
    }

    pub fn scale_factor(&self) -> f64 {
        MonitorHandle::new(self.app.clone()).scale_factor()
    }

    pub fn request_redraw(&self) {
        self.redraw_requester.request_redraw()
    }

    pub fn pre_present_notify(&self) {}

    pub fn inner_position(&self) -> Result<PhysicalPosition<i32>, error::NotSupportedError> {
        Err(error::NotSupportedError::new())
    }

    pub fn outer_position(&self) -> Result<PhysicalPosition<i32>, error::NotSupportedError> {
        Err(error::NotSupportedError::new())
    }

    pub fn set_outer_position(&self, _position: Position) {
        // no effect
    }

    pub fn inner_size(&self) -> PhysicalSize<u32> {
        self.outer_size()
    }

    pub fn request_inner_size(&self, _size: Size) -> Option<PhysicalSize<u32>> {
        Some(self.inner_size())
    }

    pub fn outer_size(&self) -> PhysicalSize<u32> {
        MonitorHandle::new(self.app.clone()).size()
    }

    pub fn set_min_inner_size(&self, _: Option<Size>) {}

    pub fn set_max_inner_size(&self, _: Option<Size>) {}

    pub fn resize_increments(&self) -> Option<PhysicalSize<u32>> {
        None
    }

    pub fn set_resize_increments(&self, _increments: Option<Size>) {}

    pub fn set_title(&self, _title: &str) {}

    pub fn set_transparent(&self, _transparent: bool) {}

    pub fn set_blur(&self, _blur: bool) {}

    pub fn set_visible(&self, _visibility: bool) {}

    pub fn is_visible(&self) -> Option<bool> {
        None
    }

    pub fn set_resizable(&self, _resizeable: bool) {}

    pub fn is_resizable(&self) -> bool {
        false
    }

    pub fn set_enabled_buttons(&self, _buttons: WindowButtons) {}

    pub fn enabled_buttons(&self) -> WindowButtons {
        WindowButtons::all()
    }

    pub fn set_minimized(&self, _minimized: bool) {}

    pub fn is_minimized(&self) -> Option<bool> {
        None
    }

    pub fn set_maximized(&self, _maximized: bool) {}

    pub fn is_maximized(&self) -> bool {
        false
    }

    pub fn set_fullscreen(&self, _monitor: Option<Fullscreen>) {
        warn!("Cannot set fullscreen on Android");
    }

    pub fn fullscreen(&self) -> Option<Fullscreen> {
        None
    }

    pub fn set_decorations(&self, _decorations: bool) {}

    pub fn is_decorated(&self) -> bool {
        true
    }

    pub fn set_window_level(&self, _level: WindowLevel) {}

    pub fn set_window_icon(&self, _window_icon: Option<crate::icon::Icon>) {}

    pub fn set_ime_cursor_area(&self, _position: Position, _size: Size) {
        // NativeActivity positions the IME candidate window automatically; no explicit area
        // needs to be set. This is a no-op on Android.
    }

    pub fn set_ime_allowed(&self, allowed: bool) {
        if allowed {
            // SHOW_IMPLICIT: let the IME decide whether to show (respects user's "show keyboard"
            // preference and does not force the keyboard on).
            self.app.show_soft_input(false);
        } else {
            // HIDE_NOT_ALWAYS: hide the keyboard even if it was shown explicitly.
            self.app.hide_soft_input(false);
        }
    }

    pub fn set_ime_purpose(&self, purpose: ImePurpose) {
        // Map egui's ImePurpose to Android's InputType + IME action so the soft keyboard
        // shows the right layout and action button for the field.
        let (input_type, action) = match purpose {
            ImePurpose::Normal => (
                InputType::TYPE_CLASS_TEXT,
                TextInputAction::Unspecified,
            ),
            ImePurpose::Password => (
                InputType::TYPE_CLASS_TEXT | InputType::TYPE_TEXT_VARIATION_PASSWORD,
                TextInputAction::Done,
            ),
            ImePurpose::Terminal => (
                InputType::TYPE_CLASS_TEXT,
                TextInputAction::Unspecified,
            ),
        };
        self.app
            .set_ime_editor_info(input_type, action, ImeOptions::empty());
    }

    pub fn reset_ime_with_request(&self, _request_id: u64) {
        // Clear any stale composing span and shadow buffer without hiding/flashing the keyboard.
        self.app.reset_ime_composing();
    }

    pub fn reset_ime(&self) {
        self.reset_ime_with_request(0);
    }

    pub fn focus_window(&self) {}

    pub fn request_user_attention(&self, _request_type: Option<window::UserAttentionType>) {}

    pub fn set_cursor(&self, _: Cursor) {}

    pub fn set_cursor_position(&self, _: Position) -> Result<(), error::ExternalError> {
        Err(error::ExternalError::NotSupported(
            error::NotSupportedError::new(),
        ))
    }

    pub fn set_cursor_grab(&self, _: CursorGrabMode) -> Result<(), error::ExternalError> {
        Err(error::ExternalError::NotSupported(
            error::NotSupportedError::new(),
        ))
    }

    pub fn set_cursor_visible(&self, _: bool) {}

    pub fn drag_window(&self) -> Result<(), error::ExternalError> {
        Err(error::ExternalError::NotSupported(
            error::NotSupportedError::new(),
        ))
    }

    pub fn drag_resize_window(
        &self,
        _direction: ResizeDirection,
    ) -> Result<(), error::ExternalError> {
        Err(error::ExternalError::NotSupported(
            error::NotSupportedError::new(),
        ))
    }

    #[inline]
    pub fn show_window_menu(&self, _position: Position) {}

    pub fn set_cursor_hittest(&self, _hittest: bool) -> Result<(), error::ExternalError> {
        Err(error::ExternalError::NotSupported(
            error::NotSupportedError::new(),
        ))
    }

    #[cfg(feature = "rwh_04")]
    pub fn raw_window_handle_rwh_04(&self) -> rwh_04::RawWindowHandle {
        use rwh_04::HasRawWindowHandle;

        if let Some(native_window) = self.app.native_window().as_ref() {
            native_window.raw_window_handle()
        } else {
            panic!(
                "Cannot get the native window, it's null and will always be null before \
                 Event::Resumed and after Event::Suspended. Make sure you only call this function \
                 between those events."
            );
        }
    }

    #[cfg(feature = "rwh_05")]
    pub fn raw_window_handle_rwh_05(&self) -> rwh_05::RawWindowHandle {
        use rwh_05::HasRawWindowHandle;

        if let Some(native_window) = self.app.native_window().as_ref() {
            native_window.raw_window_handle()
        } else {
            panic!(
                "Cannot get the native window, it's null and will always be null before \
                 Event::Resumed and after Event::Suspended. Make sure you only call this function \
                 between those events."
            );
        }
    }

    #[cfg(feature = "rwh_05")]
    pub fn raw_display_handle_rwh_05(&self) -> rwh_05::RawDisplayHandle {
        rwh_05::RawDisplayHandle::Android(rwh_05::AndroidDisplayHandle::empty())
    }

    #[cfg(feature = "rwh_06")]
    // Allow the usage of HasRawWindowHandle inside this function
    #[allow(deprecated)]
    pub fn raw_window_handle_rwh_06(&self) -> Result<rwh_06::RawWindowHandle, rwh_06::HandleError> {
        use rwh_06::HasRawWindowHandle;

        if let Some(native_window) = self.app.native_window().as_ref() {
            native_window.raw_window_handle()
        } else {
            tracing::error!(
                "Cannot get the native window, it's null and will always be null before \
                 Event::Resumed and after Event::Suspended. Make sure you only call this function \
                 between those events."
            );
            Err(rwh_06::HandleError::Unavailable)
        }
    }

    #[cfg(feature = "rwh_06")]
    pub fn raw_display_handle_rwh_06(
        &self,
    ) -> Result<rwh_06::RawDisplayHandle, rwh_06::HandleError> {
        Ok(rwh_06::RawDisplayHandle::Android(
            rwh_06::AndroidDisplayHandle::new(),
        ))
    }

    pub fn config(&self) -> ConfigurationRef {
        self.app.config()
    }

    pub fn content_rect(&self) -> Rect {
        self.app.content_rect()
    }

    pub fn set_theme(&self, _theme: Option<Theme>) {}

    pub fn theme(&self) -> Option<Theme> {
        None
    }

    pub fn set_content_protected(&self, _protected: bool) {}

    pub fn has_focus(&self) -> bool {
        HAS_FOCUS.load(Ordering::Relaxed)
    }

    pub fn title(&self) -> String {
        String::new()
    }

    pub fn reset_dead_keys(&self) {}
}

#[derive(Default, Clone, Debug)]
pub struct OsError;

use std::fmt::{self, Display, Formatter};
impl Display for OsError {
    fn fmt(&self, fmt: &mut Formatter<'_>) -> Result<(), fmt::Error> {
        write!(fmt, "Android OS Error")
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct MonitorHandle {
    app: AndroidApp,
}
impl PartialOrd for MonitorHandle {
    fn partial_cmp(&self, other: &Self) -> Option<std::cmp::Ordering> {
        Some(self.cmp(other))
    }
}
impl Ord for MonitorHandle {
    fn cmp(&self, _other: &Self) -> std::cmp::Ordering {
        std::cmp::Ordering::Equal
    }
}

impl MonitorHandle {
    pub(crate) fn new(app: AndroidApp) -> Self {
        Self { app }
    }

    pub fn name(&self) -> Option<String> {
        Some("Android Device".to_owned())
    }

    pub fn size(&self) -> PhysicalSize<u32> {
        if let Some(native_window) = self.app.native_window() {
            PhysicalSize::new(native_window.width() as _, native_window.height() as _)
        } else {
            PhysicalSize::new(0, 0)
        }
    }

    pub fn position(&self) -> PhysicalPosition<i32> {
        (0, 0).into()
    }

    pub fn scale_factor(&self) -> f64 {
        self.app
            .config()
            .density()
            .map(|dpi| dpi as f64 / 160.0)
            .unwrap_or(1.0)
    }

    pub fn refresh_rate_millihertz(&self) -> Option<u32> {
        // FIXME no way to get real refresh rate for now.
        None
    }

    pub fn video_modes(&self) -> impl Iterator<Item = VideoModeHandle> {
        let size = self.size().into();
        // FIXME this is not the real refresh rate
        // (it is guaranteed to support 32 bit color though)
        std::iter::once(VideoModeHandle {
            size,
            bit_depth: 32,
            refresh_rate_millihertz: 60000,
            monitor: self.clone(),
        })
    }
}

#[derive(Clone, Debug, Eq, Hash, PartialEq)]
pub struct VideoModeHandle {
    size: (u32, u32),
    bit_depth: u16,
    refresh_rate_millihertz: u32,
    monitor: MonitorHandle,
}

impl VideoModeHandle {
    pub fn size(&self) -> PhysicalSize<u32> {
        self.size.into()
    }

    pub fn bit_depth(&self) -> u16 {
        self.bit_depth
    }

    pub fn refresh_rate_millihertz(&self) -> u32 {
        self.refresh_rate_millihertz
    }

    pub fn monitor(&self) -> MonitorHandle {
        self.monitor.clone()
    }
}

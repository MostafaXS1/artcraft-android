//! Geometry and visibility of a window that eframe closes and opens again (recreates).
//!
//! Copied without changes from storytold/egui's egui-winit (rev 6efc3174, the revision PhotoCraft
//! 0.24.3 and craft-libs pin), minus its unit tests. eframe at that revision calls these
//! functions, and the builder points eframe's egui-winit at this vendored copy, so without them
//! eframe does not compile. eframe never recreates the single Android window: on Android it
//! still calls update_pending_bounds and replacement_window_visibility for each batch of viewport
//! commands, and take_window_positioning_commands / has_window_state_command on a window shown
//! after its first paint, but with no window to replace these only inspect the commands or do
//! nothing. It compiles against stock egui 0.37 as well.

use egui::{Pos2, Vec2, ViewportBuilder, ViewportCommand, ViewportInfo};
use raw_window_handle::HasDisplayHandle as _;
use winit::{
    dpi::{PhysicalPosition, PhysicalSize},
    event_loop::ActiveEventLoop,
    window::Window,
};

/// The inner size and outer position of a window in physical pixels, taken from a window that is
/// about to be replaced and given to its replacement.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct RecreatedWindowBounds {
    pub inner_size: Option<PhysicalSize<u32>>,
    pub outer_position: Option<PhysicalPosition<i32>>,

    /// Scale factor of the old window, without egui zoom.
    pub scale_factor: f64,

    scale_changed: bool,
    destination_reached: bool,

    /// Size limits set by commands while the bounds are pending, in points.
    size_limits: PendingSizeLimits,
}

/// Minimum and maximum inner size from commands.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
struct PendingSizeLimits {
    min_inner_size: SizeLimit,
    max_inner_size: SizeLimit,
}

/// A size limit from a command, or the viewport builder's limit when no command set one.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
enum SizeLimit {
    #[default]
    Builder,
    Set(Option<Vec2>),
}

impl SizeLimit {
    fn or_builder(self, builder: Option<Vec2>) -> Option<Vec2> {
        match self {
            Self::Builder => builder,
            Self::Set(limit) => limit,
        }
    }
}

impl RecreatedWindowBounds {
    /// Read the window's current geometry.
    ///
    /// Returns `None` when the window is minimized, maximized or fullscreen, or has no area,
    /// so the replacement opens with the viewport builder's own size and position.
    pub fn capture(window: &Window, info: &ViewportInfo) -> Option<Self> {
        let (minimized, maximized) = if cfg!(target_os = "macos") {
            (info.minimized, info.maximized.unwrap_or(false))
        } else {
            (window.is_minimized(), window.is_maximized())
        };
        Self::from_state(
            minimized,
            maximized,
            window.fullscreen().is_some(),
            window.inner_size(),
            window.outer_position().ok(),
            window.scale_factor(),
        )
    }

    /// The geometry `info` last recorded for a window that is already gone, such as an owned
    /// window Windows destroyed with its owner. `zoom_factor` is egui's zoom.
    ///
    /// Returns `None` in the same cases as [`Self::capture`], and when `info` has no geometry.
    pub fn from_info(info: &ViewportInfo, zoom_factor: f32) -> Option<Self> {
        let scale_factor = info.native_pixels_per_point?;
        let pixels_per_point = zoom_factor * scale_factor;
        let inner_size = (info.inner_rect?.size() * pixels_per_point).round();
        let outer_position = info
            .outer_rect
            .map(|rect| (rect.min.to_vec2() * pixels_per_point).round());
        Self::from_state(
            info.minimized,
            info.maximized.unwrap_or(false),
            info.fullscreen.unwrap_or(false),
            PhysicalSize::new(inner_size.x as u32, inner_size.y as u32),
            outer_position
                .map(|position| PhysicalPosition::new(position.x as i32, position.y as i32)),
            f64::from(scale_factor),
        )
    }

    fn from_state(
        minimized: Option<bool>,
        maximized: bool,
        fullscreen: bool,
        inner_size: PhysicalSize<u32>,
        outer_position: Option<PhysicalPosition<i32>>,
        scale_factor: f64,
    ) -> Option<Self> {
        if minimized == Some(true)
            || maximized
            || fullscreen
            || inner_size.width == 0
            || inner_size.height == 0
            || !(scale_factor.is_finite() && scale_factor > 0.0)
        {
            return None;
        }
        Some(Self {
            inner_size: Some(inner_size),
            outer_position,
            scale_factor,
            scale_changed: false,
            destination_reached: false,
            size_limits: PendingSizeLimits::default(),
        })
    }

    /// Discard saved geometry for fields that changed in the viewport builder.
    pub fn retain_unchanged_geometry(
        &mut self,
        previous_position: Option<Pos2>,
        previous_inner_size: Option<Vec2>,
        builder: &ViewportBuilder,
    ) {
        if previous_position != builder.position {
            self.outer_position = None;
        }
        if previous_inner_size != builder.inner_size {
            self.inner_size = None;
        }
    }

    /// Set the saved X11 position in the replacement's creation attributes.
    pub fn apply_to_window_attributes(
        self,
        attributes: winit::window::WindowAttributes,
        event_loop: &ActiveEventLoop,
    ) -> winit::window::WindowAttributes {
        let is_x11 = matches!(
            event_loop.display_handle().map(|handle| handle.as_raw()),
            Ok(raw_window_handle::RawDisplayHandle::Xlib(_)
                | raw_window_handle::RawDisplayHandle::Xcb(_))
        );
        self.with_creation_position(attributes, is_x11)
    }

    fn with_creation_position(
        self,
        attributes: winit::window::WindowAttributes,
        is_x11: bool,
    ) -> winit::window::WindowAttributes {
        if is_x11 && let Some(position) = self.outer_position {
            attributes.with_position(position)
        } else {
            attributes
        }
    }

    /// Discard pending restoration when the caller processes a newer resize command.
    pub fn cancel_pending_resize(pending: &mut Option<Self>, commands: &[ViewportCommand]) {
        if commands
            .iter()
            .any(|command| matches!(command, ViewportCommand::InnerSize(_)))
        {
            *pending = None;
        }
    }

    /// Update the size limits for pending bounds and cancel them for an explicit resize.
    pub fn update_pending_bounds(pending: &mut Option<Self>, commands: &[ViewportCommand]) {
        if let Some(bounds) = pending {
            for command in commands {
                match command {
                    ViewportCommand::MinInnerSize(size) => {
                        bounds.size_limits.min_inner_size = SizeLimit::Set(
                            (size.is_finite() && *size != Vec2::ZERO).then_some(*size),
                        );
                    }
                    ViewportCommand::MaxInnerSize(size) => {
                        bounds.size_limits.max_inner_size = SizeLimit::Set(
                            (size.is_finite() && *size != Vec2::INFINITY).then_some(*size),
                        );
                    }
                    _ => {}
                }
            }
        }
        Self::cancel_pending_resize(pending, commands);
    }

    /// Move the replacement `window` to the old window's position, then give it the old size,
    /// kept within the builder's minimum and maximum inner size.
    ///
    /// A replacement that was created maximized or fullscreen keeps its state and bounds.
    /// This returns pending bounds when X11 has not reported the destination scale yet.
    /// The caller forwards subsequent window events to [`Self::apply_pending`] for pending bounds.
    pub fn apply(
        self,
        egui_ctx: &egui::Context,
        builder: &ViewportBuilder,
        window: &Window,
    ) -> Option<Self> {
        if window.is_maximized() || window.fullscreen().is_some() {
            return None;
        }
        if let Some(position) = self.outer_position {
            if cfg!(target_os = "macos") {
                // Mac places windows in points of the window's own monitor.
                window.set_outer_position(position.to_logical::<f64>(self.scale_factor));
            } else {
                window.set_outer_position(position);
            }
        }
        let is_x11 = matches!(
            window.display_handle().map(|handle| handle.as_raw()),
            Ok(raw_window_handle::RawDisplayHandle::Xlib(_)
                | raw_window_handle::RawDisplayHandle::Xcb(_))
        );
        let scale_factor = window.scale_factor();
        if self.waits_for_scale(scale_factor, is_x11) {
            return Some(self);
        }
        if let Some(size) = self.apply_size_limits(egui_ctx, builder, window, scale_factor) {
            let _ = window.request_inner_size(size);
        }
        None
    }

    fn waits_for_scale(self, scale_factor: f64, is_x11: bool) -> bool {
        is_x11 && self.outer_position.is_some() && scale_factor != self.scale_factor
    }

    /// Keep pending X11 bounds until the saved scale arrives or a later move changes the position.
    fn pending_step(
        &mut self,
        scale_factor: Option<f64>,
        position: Option<PhysicalPosition<i32>>,
    ) -> PendingStep {
        if position.is_some() {
            self.destination_reached = self.at_destination(position);
        }
        let at_destination = self.destination_reached;
        match scale_factor {
            Some(scale_factor) if self.waits_for_scale(scale_factor, true) => {
                self.scale_changed = true;
                PendingStep::Keep
            }
            Some(_) if at_destination => PendingStep::Apply,
            Some(_) => PendingStep::Discard,
            None if self.scale_changed && position.is_some() && !at_destination => {
                PendingStep::Discard
            }
            None => PendingStep::Keep,
        }
    }

    fn at_destination(self, position: Option<PhysicalPosition<i32>>) -> bool {
        Option::zip(self.outer_position, position).is_some_and(|(saved, position)| {
            saved.x.abs_diff(position.x) <= 1 && saved.y.abs_diff(position.y) <= 1
        })
    }

    /// Apply pending X11 bounds at the saved scale, or discard them after a later move elsewhere.
    pub fn apply_pending(
        pending: &mut Option<Self>,
        egui_ctx: &egui::Context,
        builder: &ViewportBuilder,
        window: &Window,
        event: &winit::event::WindowEvent,
    ) {
        if pending.is_none() {
            return;
        }
        let scale = match event {
            winit::event::WindowEvent::ScaleFactorChanged { scale_factor, .. } => {
                Some(*scale_factor)
            }
            _ => None,
        };
        let position = match event {
            winit::event::WindowEvent::Moved(position) => Some(*position),
            winit::event::WindowEvent::ScaleFactorChanged { .. } => window.outer_position().ok(),
            _ => return,
        };
        let scale = scale.or_else(|| {
            pending
                .as_ref()
                .filter(|bounds| bounds.at_destination(position))
                .map(|_| window.scale_factor())
        });
        match pending
            .as_mut()
            .map(|bounds| bounds.pending_step(scale, position))
        {
            Some(PendingStep::Discard) => {
                *pending = None;
                return;
            }
            Some(PendingStep::Apply) => {}
            Some(PendingStep::Keep) | None => return,
        }
        if let Some(bounds) = pending.take()
            && !window.is_maximized()
            && window.fullscreen().is_none()
            && let Some(scale_factor) = scale
            && let Some(size) = bounds.apply_size_limits(egui_ctx, builder, window, scale_factor)
        {
            let size = size.to_physical::<u32>(scale_factor);
            if let winit::event::WindowEvent::ScaleFactorChanged {
                inner_size_writer, ..
            } = event
            {
                let _ = inner_size_writer.clone().request_inner_size(size);
                // On X11, `request_inner_size` also sets the fixed size hints of a window that is
                // not resizable, and keeps the limits that `Resizable(true)` restores.
                if !window.is_resizable() {
                    let _ = window.request_inner_size(size);
                }
            } else {
                let _ = window.request_inner_size(size);
            }
        }
    }

    /// The minimum and maximum inner size in points: limits from commands, else the builder's.
    fn size_limits(self, builder: &ViewportBuilder) -> (Option<Vec2>, Option<Vec2>) {
        (
            self.size_limits
                .min_inner_size
                .or_builder(builder.min_inner_size),
            max_inner_size_limit(
                self.size_limits
                    .max_inner_size
                    .or_builder(builder.max_inner_size),
            ),
        )
    }

    fn apply_size_limits(
        self,
        egui_ctx: &egui::Context,
        builder: &ViewportBuilder,
        window: &Window,
        scale_factor: f64,
    ) -> Option<winit::dpi::Size> {
        let pixels_per_point = scale_factor as f32 * egui_ctx.zoom_factor();
        let (min_inner_size, max_inner_size) = self.size_limits(builder);
        if let Some(size) = min_inner_size {
            window.set_min_inner_size(Some(PhysicalSize::new(
                pixels_per_point * size.x,
                pixels_per_point * size.y,
            )));
        }
        if let Some(size) = max_inner_size {
            window.set_max_inner_size(Some(PhysicalSize::new(
                pixels_per_point * size.x,
                pixels_per_point * size.y,
            )));
        }
        let is_wayland = matches!(
            window.display_handle().map(|handle| handle.as_raw()),
            Ok(raw_window_handle::RawDisplayHandle::Wayland(_))
        );
        self.target_size(
            scale_factor,
            egui_ctx.zoom_factor(),
            min_inner_size,
            max_inner_size,
            is_wayland,
        )
    }

    /// Return the replacement's inner size, using logical units on Wayland.
    #[expect(
        clippy::disallowed_types,
        reason = "zoom factor is manually accounted for"
    )]
    fn target_size(
        self,
        new_scale_factor: f64,
        zoom_factor: f32,
        min_points: Option<Vec2>,
        max_points: Option<Vec2>,
        is_wayland: bool,
    ) -> Option<winit::dpi::Size> {
        let inner_size = self.inner_size?;
        let mut width = f64::from(inner_size.width);
        let mut height = f64::from(inner_size.height);
        if is_wayland {
            width /= self.scale_factor;
            height /= self.scale_factor;
        } else if cfg!(target_os = "macos") {
            // Mac keeps the size in points when a window changes monitor.
            width *= new_scale_factor / self.scale_factor;
            height *= new_scale_factor / self.scale_factor;
        }
        let pixels_per_point = if is_wayland { 1.0 } else { new_scale_factor };
        let pixels_per_point = pixels_per_point * f64::from(zoom_factor);
        if let Some(max) = max_points {
            width = width.min(f64::from(max.x) * pixels_per_point);
            height = height.min(f64::from(max.y) * pixels_per_point);
        }
        if let Some(min) = min_points {
            width = width.max(f64::from(min.x) * pixels_per_point);
            height = height.max(f64::from(min.y) * pixels_per_point);
        }
        Some(if is_wayland {
            winit::dpi::LogicalSize::new(width, height).into()
        } else {
            PhysicalSize::new(width, height).into()
        })
    }
}

/// Return the last visibility command, the last requested visibility, or the native visibility.
pub fn replacement_window_visibility<'a>(
    requested_visible: Option<bool>,
    window_visible: Option<bool>,
    commands: impl IntoIterator<Item = &'a ViewportCommand>,
) -> Option<bool> {
    let commanded = commands
        .into_iter()
        .filter_map(|command| match command {
            ViewportCommand::Visible(visible) => Some(*visible),
            _ => None,
        })
        .last();
    commanded.or(requested_visible).or(window_visible)
}

/// Return the visibility for a recreated viewport, including queued commands.
pub fn recreated_window_visibility<'a>(
    requested_visible: Option<bool>,
    window_visible: Option<bool>,
    show_after_first_paint: bool,
    commands: impl IntoIterator<Item = &'a ViewportCommand>,
) -> Option<bool> {
    replacement_window_visibility(
        window_visible.filter(|_| !show_after_first_paint),
        requested_visible,
        commands,
    )
}

/// Return whether `commands` maximize, minimize or fullscreen the window, or undo one of these.
pub fn has_window_state_command(commands: &[ViewportCommand]) -> bool {
    commands.iter().any(is_window_state_command)
}

fn is_window_state_command(command: &ViewportCommand) -> bool {
    matches!(
        command,
        ViewportCommand::Maximized(_)
            | ViewportCommand::Minimized(_)
            | ViewportCommand::Fullscreen(_)
    )
}

/// Remove and return size and position commands in their original order.
///
/// Commands after a maximize, minimize or fullscreen command stay in `commands`, so they still
/// run after it.
pub fn take_window_positioning_commands(
    commands: &mut Vec<ViewportCommand>,
) -> Vec<ViewportCommand> {
    let mut positioning = Vec::new();
    let mut after_state_change = false;
    commands.retain(|command| {
        after_state_change |= is_window_state_command(command);
        if !after_state_change
            && matches!(
                command,
                ViewportCommand::OuterPosition(_)
                    | ViewportCommand::InnerSize(_)
                    | ViewportCommand::MinInnerSize(_)
                    | ViewportCommand::MaxInnerSize(_)
            )
        {
            positioning.push(command.clone());
            false
        } else {
            true
        }
    });
    positioning
}

/// The builder's maximum inner size as a window limit: a maximum that is unbounded on both axes means no maximum,
/// as for [`ViewportCommand::MaxInnerSize`]. A maximum with one finite axis keeps it.
fn max_inner_size_limit(size: Option<Vec2>) -> Option<Vec2> {
    size.filter(|size| size.x.is_finite() || size.y.is_finite())
}

/// What a window event does to pending [`RecreatedWindowBounds`].
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum PendingStep {
    Keep,
    Apply,
    Discard,
}

use crate::display::AndroidDisplay;
use crate::events::ClickState;
use android_activity::AndroidApp;
use anyhow::Context as _;
use gpui::{
    AnyWindowHandle, Bounds, Capslock, Decorations, DevicePixels, DispatchEventResult, GpuSpecs,
    Modifiers, MouseButton, Pixels, PlatformAtlas, PlatformDisplay, PlatformInput,
    FrameRequestSource, PlatformInputHandler, PlatformWindow, Point, PromptButton, PromptLevel,
    RequestFrameOptions, WindowVisibility,
    ResizeEdge, Scene, Size, WindowAppearance, WindowBackgroundAppearance, WindowBounds,
    WindowControlArea, WindowControls, WindowDecorations, WindowParams, px,
};
use gpui_wgpu::{GpuContext, WgpuRenderer, WgpuSurfaceConfig};
use std::cell::{Cell, RefCell};
use std::rc::Rc;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};

/// Wraps the current `ANativeWindow` so `WgpuRenderer` can create a surface
/// from it via raw-window-handle.
#[derive(Clone, Debug)]
pub(crate) struct RawWindow {
    native_window: android_activity::ndk::native_window::NativeWindow,
}

impl RawWindow {
    fn physical_size(&self) -> Size<DevicePixels> {
        Size {
            width: DevicePixels(self.native_window.width()),
            height: DevicePixels(self.native_window.height()),
        }
    }
}

impl raw_window_handle::HasWindowHandle for RawWindow {
    fn window_handle(
        &self,
    ) -> Result<raw_window_handle::WindowHandle<'_>, raw_window_handle::HandleError> {
        let ptr = std::ptr::NonNull::new(self.native_window.ptr().as_ptr().cast::<std::ffi::c_void>())
            .ok_or(raw_window_handle::HandleError::Unavailable)?;
        let handle = raw_window_handle::AndroidNdkWindowHandle::new(ptr);
        Ok(unsafe { raw_window_handle::WindowHandle::borrow_raw(handle.into()) })
    }
}

impl raw_window_handle::HasDisplayHandle for RawWindow {
    fn display_handle(
        &self,
    ) -> Result<raw_window_handle::DisplayHandle<'_>, raw_window_handle::HandleError> {
        Ok(raw_window_handle::DisplayHandle::android())
    }
}

#[derive(Default)]
pub(crate) struct AndroidWindowCallbacks {
    pub(crate) request_frame: Option<Box<dyn FnMut(RequestFrameOptions)>>,
    pub(crate) input: Option<Box<dyn FnMut(PlatformInput) -> DispatchEventResult>>,
    pub(crate) active_status_change: Option<Box<dyn FnMut(bool)>>,
    pub(crate) hover_status_change: Option<Box<dyn FnMut(bool)>>,
    pub(crate) resize: Option<Box<dyn FnMut(Size<Pixels>, f32)>>,
    pub(crate) moved: Option<Box<dyn FnMut()>>,
    pub(crate) should_close: Option<Box<dyn FnMut() -> bool>>,
    pub(crate) close: Option<Box<dyn FnOnce()>>,
    pub(crate) appearance_changed: Option<Box<dyn FnMut()>>,
    pub(crate) visibility_changed: Option<Box<dyn FnMut(WindowVisibility)>>,
    pub(crate) hit_test_window_control: Option<Box<dyn FnMut() -> Option<WindowControlArea>>>,
}

pub(crate) struct AndroidWindowState {
    pub(crate) renderer: WgpuRenderer,
    pub(crate) raw_window: RawWindow,
    pub(crate) bounds: Bounds<Pixels>,
    pub(crate) scale_factor: f32,
    pub(crate) title: String,
    pub(crate) input_handler: Option<PlatformInputHandler>,
    pub(crate) is_active: bool,
    pub(crate) mouse_position: Point<Pixels>,
    pub(crate) modifiers: Modifiers,
    pub(crate) capslock: Capslock,
}

pub(crate) struct AndroidWindowInner {
    pub(crate) app: AndroidApp,
    pub(crate) gpu_context: GpuContext,
    pub(crate) state: RefCell<AndroidWindowState>,
    pub(crate) callbacks: RefCell<AndroidWindowCallbacks>,
    pub(crate) click_state: RefCell<ClickState>,
    pub(crate) surface_configured: Cell<bool>,
    pub(crate) appearance: Cell<WindowAppearance>,
    /// Tap position waiting for the next frame's input handler, to decide whether to
    /// show or hide the soft keyboard.
    pub(crate) pending_soft_input_tap: Cell<Option<Point<Pixels>>>,
    pending_physical_size: Cell<Option<Size<DevicePixels>>>,
    /// Last physical surface size applied to `WgpuRenderer`.
    last_physical_size: Cell<Size<DevicePixels>>,
    /// Visible soft-keyboard height in physical pixels; the GPUI layout height shrinks
    /// by this while the renderer surface stays full-size.
    pub(crate) ime_inset_bottom: Cell<i32>,
    /// Safe-area inset above the app content in physical pixels (Samsung DeX / freeform
    /// caption bar, status bar in non-immersive mode).
    pub(crate) safe_inset_top: Cell<i32>,
    pub(crate) hovered: Cell<bool>,
    pub(crate) mouse_pressed: RefCell<Option<MouseButton>>,
    pub(crate) mouse_click_count: Cell<usize>,
    pub(crate) cursor_visible: Cell<bool>,
    pub(crate) display: Rc<AndroidDisplay>,
    in_request_frame: Cell<bool>,
    pending_redraw: Cell<bool>,
}

pub struct AndroidWindow {
    pub(crate) inner: Rc<AndroidWindowInner>,
    #[allow(dead_code)]
    handle: AnyWindowHandle,
}

/// GPUI drops its platform window when it removes the window (closing it, or reloading and
/// opening a folder in the same place, which removes this window before the next one opens).
/// The platform keeps the inner state for the activity's single surface until then
/// (`active_window`), so release what refers back into GPUI now: the focused element's input
/// handler holds its view (and so the workbench) alive, and the workbench's extension-host
/// session only ends, letting the next window open, once the workbench is released. The
/// callbacks would also keep asking GPUI to draw a window it no longer has. Pairs with the
/// `end_session` patch in prepare.sh (workbench/lifecycle.rs, workbench/host.rs).
impl Drop for AndroidWindow {
    fn drop(&mut self) {
        let handler = match self.inner.state.try_borrow_mut() {
            Ok(mut state) => state.input_handler.take(),
            Err(_) => None,
        };
        drop(handler);
        // The keyboard belongs to the text input of this window; the next window (a folder
        // opened in its place) shows it again only when a tap lands on one of its inputs.
        crate::platform::ime_hide(&self.inner.app);
        let callbacks = match self.inner.callbacks.try_borrow_mut() {
            Ok(mut callbacks) => std::mem::take(&mut *callbacks),
            Err(_) => AndroidWindowCallbacks::default(),
        };
        drop(callbacks);
    }
}

fn surface_config(size: Size<DevicePixels>) -> WgpuSurfaceConfig {
    WgpuSurfaceConfig {
        size,
        transparent: false,
        // Mailbox avoids blocking in get_current_texture() during Android
        // lifecycle transitions; the renderer falls back to Fifo if unsupported.
        preferred_present_mode: Some(wgpu::PresentMode::Mailbox),
    }
}

static USER_SCALE_MULTIPLIER: AtomicU32 = AtomicU32::new(f32::to_bits(1.0));
static USER_SCALE_DIRTY: AtomicBool = AtomicBool::new(false);

pub(crate) fn set_user_scale(scale: f32) {
    let clamped = if scale.is_finite() { scale.clamp(0.4, 2.5) } else { 1.0 };
    let bits = clamped.to_bits();
    if USER_SCALE_MULTIPLIER.swap(bits, Ordering::Relaxed) != bits {
        USER_SCALE_DIRTY.store(true, Ordering::Release);
    }
}

pub(crate) fn take_scale_dirty() -> bool {
    USER_SCALE_DIRTY.swap(false, Ordering::AcqRel)
}

pub(crate) fn scale_factor(app: &AndroidApp) -> f32 {
    // Prefer the Activity's DisplayMetrics density so GPUI and native WebView overlays
    // always agree (especially when an override density differs from ANativeConfiguration).
    let density = crate::platform::display_density(app)
        .or_else(|| app.config().density().map(|dpi| dpi as f32 / 160.0))
        .unwrap_or(2.0);
    // Scale phone layouts (< 600dp smallestScreenWidthDp) so the shortest logical side is 600dp.
    let base = match crate::platform::smallest_screen_width_dp(app) {
        Some(sw) if sw < 600 => density * (sw as f32 / 600.0),
        _ => density,
    };
    let multiplier = f32::from_bits(USER_SCALE_MULTIPLIER.load(Ordering::Relaxed));
    (base * multiplier).max(0.5)
}

impl AndroidWindow {
    pub(crate) fn new(
        handle: AnyWindowHandle,
        _params: WindowParams,
        app: AndroidApp,
        gpu_context: GpuContext,
        display: Rc<AndroidDisplay>,
        appearance: WindowAppearance,
    ) -> anyhow::Result<Self> {
        let native_window = app
            .native_window()
            .context("no native window: open_window must be called after the first InitWindow")?;
        let raw_window = RawWindow { native_window };
        let physical_size = raw_window.physical_size();
        let scale = scale_factor(&app);

        log::info!("stage: AndroidWindow WgpuRenderer::new enter");
        let renderer = WgpuRenderer::new(
            gpu_context.clone(),
            &raw_window,
            surface_config(physical_size),
            None,
        )?;

        let bounds = Bounds {
            origin: Point::default(),
            size: logical_size(physical_size, scale),
        };
        display.set_size(bounds.size);

        let state = AndroidWindowState {
            renderer,
            raw_window,
            bounds,
            scale_factor: scale,
            title: String::new(),
            input_handler: None,
            is_active: true,
            mouse_position: Point::default(),
            modifiers: Modifiers::default(),
            capslock: Capslock::default(),
        };

        let inner = Rc::new(AndroidWindowInner {
            app,
            gpu_context,
            state: RefCell::new(state),
            callbacks: RefCell::new(AndroidWindowCallbacks::default()),
            click_state: RefCell::new(ClickState::default()),
            surface_configured: Cell::new(true),
            appearance: Cell::new(appearance),
            pending_soft_input_tap: Cell::new(None),
            pending_physical_size: Cell::new(None),
            last_physical_size: Cell::new(physical_size),
            ime_inset_bottom: Cell::new(0),
            safe_inset_top: Cell::new(0),
            hovered: Cell::new(false),
            mouse_pressed: RefCell::new(None),
            mouse_click_count: Cell::new(1),
            cursor_visible: Cell::new(true),
            display,
            in_request_frame: Cell::new(false),
            pending_redraw: Cell::new(false),
        });

        Ok(Self {
            inner,
            handle,
        })
    }
}

fn logical_size(physical: Size<DevicePixels>, scale: f32) -> Size<Pixels> {
    Size {
        width: px(physical.width.0 as f32 / scale),
        height: px(physical.height.0 as f32 / scale),
    }
}

impl AndroidWindowInner {
    /// Called on `MainEvent::InitWindow` after the native window was destroyed
    /// and recreated (backgrounding, rotation). Recreates the wgpu surface on
    /// the same device so cached atlas textures stay valid.
    pub(crate) fn handle_surface_created(&self) {
        let Some(native_window) = self.app.native_window() else {
            log::error!("InitWindow received but native_window() returned None");
            return;
        };
        let raw_window = RawWindow { native_window };
        let physical_size = raw_window.physical_size();
        let Some(instance) = self
            .gpu_context
            .borrow()
            .as_ref()
            .map(|context| context.instance.clone())
        else {
            log::error!("surface recreation requested before the GPU context exists");
            return;
        };

        {
            let mut state = self.state.borrow_mut();
            if let Err(error) =
                state
                    .renderer
                    .replace_surface(&raw_window, surface_config(physical_size), &instance)
            {
                log::error!("failed to replace wgpu surface: {error:#}");
                return;
            }
            state.raw_window = raw_window;
        }
        self.last_physical_size.set(physical_size);
        self.pending_physical_size.set(None);
        self.surface_configured.set(true);
        self.update_size();
    }

    /// Called on `MainEvent::TerminateWindow`: the `ANativeWindow` is about to
    /// be destroyed, so rendering must stop until a new surface arrives.
    pub(crate) fn handle_surface_destroyed(&self) {
        self.surface_configured.set(false);
        self.state.borrow_mut().renderer.unconfigure_surface();
    }

    pub(crate) fn update_size(&self) {
        let scale = scale_factor(&self.app);
        let (physical_size, logical, changed, surface_changed) = {
            let mut state = self.state.borrow_mut();
            let physical_size = state.raw_window.physical_size();
            if physical_size.width.0 <= 0 || physical_size.height.0 <= 0 {
                return;
            }
            let top = self
                .safe_inset_top
                .get()
                .clamp(0, (physical_size.height.0 - 1).max(0));
            let ime_bottom = self
                .ime_inset_bottom
                .get()
                .clamp(0, (physical_size.height.0 - 1 - top).max(0));
            let visible_size = Size {
                width: physical_size.width,
                height: DevicePixels((physical_size.height.0 - top - ime_bottom).max(1)),
            };
            let logical = logical_size(visible_size, scale);
            let changed = state.bounds.size != logical || state.scale_factor != scale;
            let surface_changed = self.last_physical_size.get() != physical_size;
            state.bounds.size = logical;
            state.scale_factor = scale;
            (physical_size, logical, changed, surface_changed)
        };
        // GPUI's Display bounds are part of the window's public geometry; keep them in
        // step with the resized window so layout/popup code never sees a stale size.
        self.display.set_size(logical);

        // Always queue a swapchain resize when ANativeWindow dimensions changed, even if
        // logical size stayed identical because an inset shifted in the opposite direction.
        if surface_changed {
            self.pending_physical_size.set(Some(physical_size));
        }

        if !changed {
            return;
        }
        // The renderer keeps the full native surface; only the GPUI layout height shrinks
        // above the soft keyboard, so the top-left of the scene stays 1:1 with the surface.
        self.pending_physical_size.set(Some(physical_size));

        self.invoke_resize(logical, scale);
    }

    pub(crate) fn invoke_resize(&self, logical: Size<Pixels>, scale: f32) {
        let mut resize_cb = self.callbacks.borrow_mut().resize.take();
        if let Some(ref mut callback) = resize_cb {
            callback(logical, scale);
        }
        let mut callbacks = self.callbacks.borrow_mut();
        if callbacks.resize.is_none() {
            callbacks.resize = resize_cb;
        }
    }

    pub(crate) fn set_ime_inset_bottom(&self, bottom: i32) {
        let bottom = bottom.max(0);
        if self.ime_inset_bottom.replace(bottom) == bottom {
            return;
        }
        self.update_size();
        self.request_frame(true);
    }

    pub(crate) fn set_safe_inset_top(&self, top: i32) {
        let top = top.max(0);
        crate::platform::record_safe_inset_top(top);
        if self.safe_inset_top.replace(top) == top {
            return;
        }
        self.update_size();
        self.request_frame(true);
    }

    pub(crate) fn set_hovered(&self, hovered: bool) {
        if self.hovered.replace(hovered) == hovered {
            return;
        }
        let mut callbacks = self.callbacks.borrow_mut();
        if let Some(ref mut callback) = callbacks.hover_status_change {
            callback(hovered);
        }
    }

    pub(crate) fn request_frame(&self, force_render: bool) {
        if !self.surface_configured.get() {
            return;
        }
        // Take the callback out before invoking it so nested draw()/resize() calls cannot
        // double-borrow `self.callbacks` (RefCell panic when resizing in freeform/split-screen).
        let Some(mut callback) = self.callbacks.borrow_mut().request_frame.take() else {
            if self.in_request_frame.get() {
                self.pending_redraw.set(true);
            }
            return;
        };
        self.in_request_frame.set(true);
        let mut force = force_render;
        for _ in 0..3 {
            self.pending_redraw.set(false);
            callback(RequestFrameOptions {
                require_presentation: true,
                force_render: force,
                signal_at: None,
                signal_source: FrameRequestSource::NativeCallback,
            });
            if !self.pending_redraw.get() {
                break;
            }
            force = true;
        }
        self.in_request_frame.set(false);
        let mut callbacks = self.callbacks.borrow_mut();
        if callbacks.request_frame.is_none() {
            callbacks.request_frame = Some(callback);
        }
    }

    pub(crate) fn set_active(&self, is_active: bool) {
        self.state.borrow_mut().is_active = is_active;
        let mut callbacks = self.callbacks.borrow_mut();
        if let Some(ref mut callback) = callbacks.active_status_change {
            callback(is_active);
        }
    }

    pub(crate) fn set_appearance(&self, appearance: WindowAppearance) {
        if self.appearance.replace(appearance) == appearance {
            return;
        }
        let mut callbacks = self.callbacks.borrow_mut();
        if let Some(ref mut callback) = callbacks.appearance_changed {
            callback();
        }
    }

    pub(crate) fn dispatch_input(&self, input: PlatformInput) -> Option<DispatchEventResult> {
        let mut callbacks = self.callbacks.borrow_mut();
        let callback = callbacks.input.as_mut()?;
        Some(callback(input))
    }

    pub(crate) fn with_input_handler<R>(
        &self,
        f: impl FnOnce(&mut PlatformInputHandler) -> R,
    ) -> Option<R> {
        let mut handler = self.state.borrow_mut().input_handler.take()?;
        let result = f(&mut handler);
        self.state.borrow_mut().input_handler = Some(handler);
        Some(result)
    }
}

impl raw_window_handle::HasWindowHandle for AndroidWindow {
    fn window_handle(
        &self,
    ) -> Result<raw_window_handle::WindowHandle<'_>, raw_window_handle::HandleError> {
        let raw_window = self.inner.state.borrow().raw_window.clone();
        let handle = raw_window.window_handle()?.as_raw();
        Ok(unsafe { raw_window_handle::WindowHandle::borrow_raw(handle) })
    }
}

impl raw_window_handle::HasDisplayHandle for AndroidWindow {
    fn display_handle(
        &self,
    ) -> Result<raw_window_handle::DisplayHandle<'_>, raw_window_handle::HandleError> {
        Ok(raw_window_handle::DisplayHandle::android())
    }
}

impl PlatformWindow for AndroidWindow {
    fn bounds(&self) -> Bounds<Pixels> {
        self.inner.state.borrow().bounds
    }

    fn is_maximized(&self) -> bool {
        true
    }

    fn window_bounds(&self) -> WindowBounds {
        WindowBounds::Fullscreen(self.bounds())
    }

    fn content_size(&self) -> Size<Pixels> {
        self.inner.state.borrow().bounds.size
    }

    fn resize(&mut self, _size: Size<Pixels>) {}

    fn scale_factor(&self) -> f32 {
        self.inner.state.borrow().scale_factor
    }

    fn appearance(&self) -> WindowAppearance {
        self.inner.appearance.get()
    }

    fn display(&self) -> Option<Rc<dyn PlatformDisplay>> {
        let display: Rc<dyn PlatformDisplay> = self.inner.display.clone();
        Some(display)
    }

    fn mouse_position(&self) -> Point<Pixels> {
        self.inner.state.borrow().mouse_position
    }

    fn modifiers(&self) -> Modifiers {
        self.inner.state.borrow().modifiers
    }

    fn capslock(&self) -> Capslock {
        self.inner.state.borrow().capslock
    }

    fn set_input_handler(&mut self, input_handler: PlatformInputHandler) {
        // Deliberately does not summon the soft keyboard: GPUI re-registers
        // the handler every frame, so requesting it here re-opens a keyboard
        // the user just dismissed. Taps summon it instead (events.rs).
        self.inner.state.borrow_mut().input_handler = Some(input_handler);
    }

    fn take_input_handler(&mut self) -> Option<PlatformInputHandler> {
        self.inner.state.borrow_mut().input_handler.take()
    }

    fn prompt(
        &self,
        _level: PromptLevel,
        _msg: &str,
        _detail: Option<&str>,
        _answers: &[PromptButton],
    ) -> Option<futures::channel::oneshot::Receiver<usize>> {
        None
    }

    fn activate(&self) {
        self.inner.state.borrow_mut().is_active = true;
    }

    fn is_active(&self) -> bool {
        self.inner.state.borrow().is_active
    }

    fn is_hovered(&self) -> bool {
        self.inner.hovered.get()
    }

    fn background_appearance(&self) -> WindowBackgroundAppearance {
        WindowBackgroundAppearance::Opaque
    }

    fn set_title(&mut self, title: &str) {
        self.inner.state.borrow_mut().title = title.to_owned();
    }

    fn set_background_appearance(&self, _background: WindowBackgroundAppearance) {}

    fn minimize(&self) {}

    fn zoom(&self) {}

    fn toggle_fullscreen(&self) {}

    fn is_fullscreen(&self) -> bool {
        true
    }

    fn on_request_frame(&self, callback: Box<dyn FnMut(RequestFrameOptions)>) {
        self.inner.callbacks.borrow_mut().request_frame = Some(callback);
    }

    fn on_input(&self, callback: Box<dyn FnMut(PlatformInput) -> DispatchEventResult>) {
        self.inner.callbacks.borrow_mut().input = Some(callback);
    }

    fn on_active_status_change(&self, callback: Box<dyn FnMut(bool)>) {
        self.inner.callbacks.borrow_mut().active_status_change = Some(callback);
    }

    fn on_hover_status_change(&self, callback: Box<dyn FnMut(bool)>) {
        self.inner.callbacks.borrow_mut().hover_status_change = Some(callback);
    }

    fn on_resize(&self, callback: Box<dyn FnMut(Size<Pixels>, f32)>) {
        self.inner.callbacks.borrow_mut().resize = Some(callback);
    }

    fn on_moved(&self, callback: Box<dyn FnMut()>) {
        self.inner.callbacks.borrow_mut().moved = Some(callback);
    }

    fn on_should_close(&self, callback: Box<dyn FnMut() -> bool>) {
        self.inner.callbacks.borrow_mut().should_close = Some(callback);
    }

    fn on_close(&self, callback: Box<dyn FnOnce()>) {
        self.inner.callbacks.borrow_mut().close = Some(callback);
    }

    fn on_hit_test_window_control(&self, callback: Box<dyn FnMut() -> Option<WindowControlArea>>) {
        self.inner.callbacks.borrow_mut().hit_test_window_control = Some(callback);
    }

    fn on_appearance_changed(&self, callback: Box<dyn FnMut()>) {
        self.inner.callbacks.borrow_mut().appearance_changed = Some(callback);
    }

    fn draw(&self, scene: &Scene) {
        if !self.inner.surface_configured.get() {
            return;
        }
        let mut pending_resize = None;
        {
            let mut state = self.inner.state.borrow_mut();
            let current_physical = state.raw_window.physical_size();
            let queued = self.inner.pending_physical_size.take();
            if current_physical.width.0 > 0
                && current_physical.height.0 > 0
                && (queued.is_some() || current_physical != self.inner.last_physical_size.get())
            {
                state.renderer.update_drawable_size(current_physical);
                self.inner.last_physical_size.set(current_physical);
                let scale = scale_factor(&self.inner.app);
                let top = self
                    .inner
                    .safe_inset_top
                    .get()
                    .clamp(0, (current_physical.height.0 - 1).max(0));
                let ime_bottom = self
                    .inner
                    .ime_inset_bottom
                    .get()
                    .clamp(0, (current_physical.height.0 - 1 - top).max(0));
                let visible_size = Size {
                    width: current_physical.width,
                    height: DevicePixels((current_physical.height.0 - top - ime_bottom).max(1)),
                };
                let logical = logical_size(visible_size, scale);
                if state.bounds.size != logical || state.scale_factor != scale {
                    state.bounds.size = logical;
                    state.scale_factor = scale;
                    self.inner.display.set_size(logical);
                    pending_resize = Some((logical, scale));
                }
            } else if let Some(physical_size) = queued {
                state.renderer.update_drawable_size(physical_size);
                self.inner.last_physical_size.set(physical_size);
            }
            state
                .renderer
                .set_content_insets(self.inner.safe_inset_top.get(), self.inner.ime_inset_bottom.get());
            // When the surface resized and changed logical bounds/scale, the incoming scene was
            // laid out for the old size; notify GPUI and request a fresh frame instead of drawing
            // a stretched/clipped stale frame into the newly sized swapchain.
            if pending_resize.is_none() {
                state.renderer.draw(scene);
            }
        }
        if let Some((logical, scale)) = pending_resize {
            self.inner.invoke_resize(logical, scale);
            self.inner.request_frame(true);
        }
    }

    fn visibility(&self) -> WindowVisibility {
        if self.inner.state.borrow().is_active {
            WindowVisibility::Visible
        } else {
            WindowVisibility::Hidden
        }
    }

    fn on_visibility_change(&self, callback: Box<dyn FnMut(WindowVisibility)>) {
        self.inner.callbacks.borrow_mut().visibility_changed = Some(callback);
    }

    fn on_display_changed(&self, _callback: Box<dyn FnMut()>) {}

    fn sprite_atlas(&self) -> Arc<dyn PlatformAtlas> {
        self.inner.state.borrow().renderer.sprite_atlas().clone()
    }

    fn is_subpixel_rendering_supported(&self) -> bool {
        self.inner
            .state
            .borrow()
            .renderer
            .supports_dual_source_blending()
    }

    fn gpu_specs(&self) -> Option<GpuSpecs> {
        self.inner.state.borrow().renderer.gpu_specs()
    }

    fn update_ime_position(&self, _bounds: Bounds<Pixels>) {}

    fn request_decorations(&self, _decorations: WindowDecorations) {}

    fn show_window_menu(&self, _position: Point<Pixels>) {}

    fn start_window_move(&self) {}

    fn start_window_resize(&self, _edge: ResizeEdge) {}

    fn window_decorations(&self) -> Decorations {
        Decorations::Server
    }

    fn set_app_id(&mut self, _app_id: &str) {}

    fn window_controls(&self) -> WindowControls {
        WindowControls {
            fullscreen: false,
            maximize: false,
            minimize: false,
            window_menu: false,
        }
    }

    fn set_client_inset(&self, _inset: Pixels) {}
}

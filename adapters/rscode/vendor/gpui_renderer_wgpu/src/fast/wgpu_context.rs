//! The context that draws this thread's windows on platforms that draw with
//! wgpu (Linux: Wayland and X11), for applications that render with wgpu
//! themselves.
//!
//! A `WgpuDynamicTexture` has to be allocated from the context drawing the
//! window that shows it. There, that context lives in the shared slot every
//! window's renderer is created with, which the platform keeps private. A
//! producer that renders on GPUI's device (a map engine, a 3D viewport) draws
//! during `paint` into a dynamic texture from that context and paints it as a
//! sprite, so its content and GPUI's elements reach the screen in one frame,
//! with GPUI's clipping, opacity and painter order.

use std::{cell::RefCell, rc::Rc};

use crate::{GpuContext, WgpuContext};

thread_local! {
    /// The shared context slot of this thread's windows, noted by
    /// [`note_gpu_context`] when a window's renderer is created.
    static GPU_CONTEXT: RefCell<Option<GpuContext>> = const { RefCell::new(None) };
}

/// Notes the slot a window's renderer was created with, as `WgpuRenderer::new`
/// does for every window. Every window of a platform shares one slot, and
/// device recovery replaces the context inside it, so keeping the slot keeps
/// the current context.
pub(crate) fn note_gpu_context(gpu_context: &GpuContext) {
    GPU_CONTEXT.with_borrow_mut(|noted| match noted {
        Some(existing) if Rc::ptr_eq(existing, gpu_context) => {}
        _ => *noted = Some(Rc::clone(gpu_context)),
    });
}

/// The context drawing this thread's windows, once the first window's renderer
/// exists. An application that renders with wgpu allocates its dynamic
/// textures from here, so GPUI can sample what it drew.
///
/// `None` before the first window, while a lost device is being replaced, and
/// on platforms that don't draw with wgpu (macOS, Windows). After a device
/// loss, drop the textures from the old context and allocate new ones from the
/// context this returns then.
pub fn wgpu_context() -> Option<WgpuContext> {
    GPU_CONTEXT.with_borrow(|noted| noted.as_ref()?.borrow().clone())
}

/// Drops this thread's GPU context before the platform closes the display
/// connection that drew its windows, as Linux does when it goes headless.
///
/// This empties the slot every window's renderer was created with, not only
/// this thread's note of it, so call it only once no window exists: a window
/// still drawing from that slot would lose its context.
///
/// Two process-wide holders would otherwise keep the device, and with it the
/// driver, alive with no window to draw: the slot noted for [`wgpu_context`]
/// and the dynamic texture backend. Call it while the connection is still
/// open: the context is dropped here, not with the connection, because the
/// Vulkan instance keeps objects on the Wayland display (Mesa's WSI) and
/// destroying them after the display is disconnected crashes in
/// libwayland-client.
///
/// [`wgpu_context`] returns `None` until the next window's renderer is
/// created; dynamic textures keep their CPU pixels and are uploaded to that
/// renderer's device, as after a device loss.
pub fn release_gpu_context() {
    crate::fast::dynamic_textures::release_lost_device();
    forget_noted_context();
}

/// Forgets the noted slot and drops the context inside it.
fn forget_noted_context() {
    if let Some(slot) = GPU_CONTEXT.with_borrow_mut(Option::take) {
        let context = slot.borrow_mut().take();
        drop(context);
    }
}

#[cfg(test)]
mod tests {
    use std::{cell::RefCell, rc::Rc, sync::Arc};

    use super::{forget_noted_context, note_gpu_context, wgpu_context};
    use crate::WgpuContext;

    // Tests the thread-local half of `release_gpu_context` only: the other
    // half releases the process-wide dynamic texture backend, which the
    // dynamic texture tests share under their own lock.
    #[test]
    fn releasing_lets_go_of_the_noted_slot() {
        let slot = Rc::new(RefCell::new(None));
        note_gpu_context(&slot);
        assert_eq!(Rc::strong_count(&slot), 2, "noted");

        forget_noted_context();
        assert_eq!(Rc::strong_count(&slot), 1, "only the connection's");
        assert!(wgpu_context().is_none());
        // The next window's renderer notes its connection's slot again.
        note_gpu_context(&slot);
        assert_eq!(Rc::strong_count(&slot), 2, "noted again");
    }

    #[test]
    fn returns_the_context_in_the_noted_slot() {
        assert!(wgpu_context().is_none(), "no window yet");
        let slot = Rc::new(RefCell::new(None));
        note_gpu_context(&slot);
        assert!(wgpu_context().is_none(), "no context in the slot yet");

        let (context, _) = WgpuContext::new_headless().expect("GPU required");
        *slot.borrow_mut() = Some(context.clone());
        let found = wgpu_context().expect("the slot's context");
        assert!(Arc::ptr_eq(&found.device, &context.device));

        // Device recovery replaces the context inside the same slot.
        let (replacement, _) = WgpuContext::new_headless().expect("GPU required");
        *slot.borrow_mut() = Some(replacement.clone());
        let found = wgpu_context().expect("the replacement");
        assert!(Arc::ptr_eq(&found.device, &replacement.device));
    }
}

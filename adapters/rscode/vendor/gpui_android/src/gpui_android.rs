#![cfg(target_os = "android")]

//! GPUI backend for Android, driven by `android-activity`'s `NativeActivity`
//! glue. The OS owns the activity lifecycle; `AndroidPlatform::run` blocks in
//! the `android_main` thread pumping `AndroidApp::poll_events`. Rendering and
//! text are provided by `gpui_wgpu` (Vulkan/GL + cosmic-text).

mod dispatcher;
mod display;
mod events;
mod keyboard;
mod platform;
mod rscode_bridge;
pub mod webview_bridge;
mod window;

pub use android_activity::AndroidApp;
pub use platform::{AndroidPlatform, init, safe_inset_top, set_main_loop_tick, wake_main_loop};
pub use rscode_bridge::{rscode_backend_status, rscode_distros, rscode_select_backend, rscode_set_immersive_fullscreen, rscode_set_keyboard_redraw, rscode_set_ui_scale, rscode_start_install};
pub use webview_bridge as android_webview;

pub fn init_logging() {
    // Debug for the sync stack, info elsewhere (wgpu and friends are noisy).
    let filter = android_logger::FilterBuilder::new()
        .parse("info,deltadb=debug,delta_remote=debug")
        .build();
    android_logger::init_once(
        android_logger::Config::default()
            .with_max_level(log::LevelFilter::Debug)
            .with_filter(filter)
            .with_tag("gpui"),
    );
}

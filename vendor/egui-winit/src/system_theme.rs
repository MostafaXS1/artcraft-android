//! Android system light/dark feed.
//!
//! The web builds learn the OS appearance from `prefers-color-scheme`, and desktop winit
//! delivers it as `WindowEvent::ThemeChanged` (which fills `RawInput::system_theme`).
//! Android's winit backend emits neither, so an app following the system theme — the
//! upstream default, `Appearance::System` → `ThemePreference::System` — would sit on its
//! start-up theme forever, and the interface would never switch with the phone.
//!
//! This module closes that gap the same way the clipboard bridge crosses into Java: each
//! frame, `take_egui_input` reads the Activity's current `Configuration.uiMode` over JNI
//! and hands the result to egui as `RawInput::system_theme` — the very field the desktop
//! path fills. egui resolves `ThemePreference::System` against that value, so the whole
//! interface re-themes live, and the shell's per-frame system-bar sync follows it too.
//!
//! A quick-settings toggle never restarts the Activity (the generated manifest declares
//! `uiMode` in its `configChanges`); when the shade closes the window regains focus, that
//! focus event schedules a frame, and the frame picks the new value up — all before the
//! app is visible again.
#![cfg_attr(not(any(target_os = "android", test)), allow(dead_code))]

use egui::Theme;

/// `Configuration.UI_MODE_NIGHT_MASK` / `UI_MODE_NIGHT_YES`: the two bits of
/// `Configuration.uiMode` that say whether the OS is currently in night mode.
const NIGHT_MASK: i32 = 0x30;
const NIGHT_YES: i32 = 0x20;

/// The theme the `Configuration.uiMode` night bits ask for.
pub fn theme_from_ui_mode(ui_mode: i32) -> Theme {
    if ui_mode & NIGHT_MASK == NIGHT_YES {
        Theme::Dark
    } else {
        Theme::Light
    }
}

#[cfg(target_os = "android")]
const THEME_CACHE_TTL: std::time::Duration = std::time::Duration::from_millis(500);

#[cfg(target_os = "android")]
static THEME_CACHE: std::sync::Mutex<Option<(std::time::Instant, Option<Theme>)>> =
    std::sync::Mutex::new(None);

/// Clear the cached Android system theme so the next frame re-reads `Configuration.uiMode`.
#[cfg(target_os = "android")]
pub fn invalidate_cache() {
    if let Ok(mut guard) = THEME_CACHE.lock() {
        *guard = None;
    }
}

/// The OS's current light/dark theme, read from the Activity's `Configuration`.
///
/// Returns `None` when the value cannot be read (egui then keeps its fallback theme —
/// the same behavior as a device that never reports one).
#[cfg(target_os = "android")]
#[expect(unsafe_code)]
pub fn system_theme() -> Option<Theme> {
    use jni::{jni_sig, jni_str, objects::JObject, JavaVM};

    if let Ok(guard) = THEME_CACHE.lock() {
        if let Some((cached_at, cached)) = *guard {
            if cached_at.elapsed() < THEME_CACHE_TTL {
                return cached;
            }
        }
    }

    let activity_raw = crate::android_activity::activity_raw();
    let vm_ptr: Option<*mut jni::sys::JavaVM> = crate::android_activity::vm_raw().or_else(|| {
        let ctx = ndk_context::android_context();
        let p: *mut jni::sys::JavaVM = ctx.vm().cast();
        if p.is_null() { None } else { Some(p) }
    });
    let Some(vm_ptr) = vm_ptr else {
        return None;
    };
    // SAFETY: AndroidApp owns the live VM pointer
    let vm = unsafe { JavaVM::from_raw(vm_ptr) };
    let res = vm.attach_current_thread(|env| -> jni::errors::Result<Option<Theme>> {
        let target_raw = activity_raw.unwrap_or_else(|| {
            let ctx = ndk_context::android_context();
            ctx.context().cast()
        });
        if target_raw.is_null() {
            return Ok(None);
        }
        let target_obj = unsafe { env.as_cast_raw::<JObject<'_>>(&target_raw)? };
        let resources = match env.call_method(
            &*target_obj,
            jni_str!("getResources"),
            jni_sig!("()Landroid/content/res/Resources;"),
            &[],
        ) {
            Ok(val) => val.l()?,
            Err(e) => {
                let _ = env.exception_clear();
                return Err(e);
            }
        };
        if resources.is_null() {
            return Ok(None);
        }
        let config = match env.call_method(
            &resources,
            jni_str!("getConfiguration"),
            jni_sig!("()Landroid/content/res/Configuration;"),
            &[],
        ) {
            Ok(val) => val.l()?,
            Err(e) => {
                let _ = env.exception_clear();
                return Err(e);
            }
        };
        if config.is_null() {
            return Ok(None);
        }
        // `Configuration.uiMode` is a public int field (not a byte); its night bits are all
        // we need. The JNI field signature must match the Java type exactly — a wrong one
        // makes GetFieldID fail with NoSuchFieldError and the read come back `None`.
        let ui_mode = env.get_field(&config, jni_str!("uiMode"), jni_sig!("I"))?.i()?;
        Ok(Some(theme_from_ui_mode(ui_mode)))
    });
    let theme = match res {
        Ok(theme) => theme,
        Err(err) => {
            log::error!("egui-winit Android system theme read failed: {err}");
            None
        }
    };
    if let Ok(mut guard) = THEME_CACHE.lock() {
        *guard = Some((std::time::Instant::now(), theme));
    }
    theme
}

#[cfg(test)]
mod tests {
    use egui::Theme;

    #[test]
    fn night_bits_select_the_theme() {
        // Configuration.UI_MODE_NIGHT_YES on a normal "normal" (non-car/television) UI mode.
        let normal_night = 0x21; // UI_MODE_TYPE_NORMAL (0x01) | UI_MODE_NIGHT_YES (0x20)
        let normal_day = 0x01; // UI_MODE_TYPE_NORMAL | UI_MODE_NIGHT_NO (0x00)
        assert_eq!(super::theme_from_ui_mode(normal_night), Theme::Dark);
        assert_eq!(super::theme_from_ui_mode(normal_day), Theme::Light);
        // The type bits (car, television, …) must not influence the night decision.
        assert_eq!(super::theme_from_ui_mode(0x02 | 0x20), Theme::Dark);
        assert_eq!(super::theme_from_ui_mode(0x04 | 0x00), Theme::Light);
    }
}

#[cfg(target_os = "ios")]
pub use ios::get_safe_area_insets;

#[cfg(target_os = "android")]
#[allow(unused_imports)]
pub use android::{get_safe_area_insets, inset_pixels, invalidate_cache, top_inset_pixels};

#[cfg(not(any(target_os = "ios", target_os = "android")))]
pub fn get_safe_area_insets() -> egui::SafeAreaInsets {
    egui::SafeAreaInsets::default()
}

#[cfg(target_os = "android")]
mod android {
    use egui::{epaint::MarginF32, SafeAreaInsets};
    use jni::{jni_sig, jni_str, objects::JObject, JavaVM};
    use std::sync::Mutex;
    use std::time::{Duration, Instant};

    const INSET_CACHE_TTL: Duration = Duration::from_millis(500);
    static INSET_CACHE: Mutex<Option<(Instant, MarginF32)>> = Mutex::new(None);

    pub fn invalidate_cache() {
        if let Ok(mut guard) = INSET_CACHE.lock() {
            *guard = None;
        }
    }

    #[expect(unsafe_code)]
    pub fn inset_pixels() -> MarginF32 {
        if let Ok(guard) = INSET_CACHE.lock() {
            if let Some((cached_at, cached)) = *guard {
                if cached_at.elapsed() < INSET_CACHE_TTL {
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
            return MarginF32::default();
        };
        let Some(activity_raw) = activity_raw else {
            return MarginF32::default();
        };
        if activity_raw.is_null() {
            return MarginF32::default();
        }
        // SAFETY: AndroidApp owns the live JavaVM pointer for the lifetime of the activity.
        let vm = unsafe { JavaVM::from_raw(vm_ptr) };
        let res = vm.attach_current_thread(|env| -> jni::errors::Result<MarginF32> {
            // SAFETY: AndroidApp retains this unowned global Activity reference.
            let activity = unsafe { env.as_cast_raw::<JObject<'_>>(&activity_raw)? };
            macro_rules! read_inset {
                ($method:literal) => {
                    match env.call_method(&*activity, jni_str!($method), jni_sig!("()I"), &[]) {
                        Ok(val) => val.i().map(|v| v.max(0) as f32).unwrap_or(0.0),
                        Err(_) => {
                            let _ = env.exception_clear();
                            0.0
                        }
                    }
                };
            }
            Ok(MarginF32 {
                left: read_inset!("getSafeInsetLeft"),
                right: read_inset!("getSafeInsetRight"),
                top: read_inset!("getSafeInsetTop"),
                bottom: read_inset!("getSafeInsetBottom"),
            })
        });
        let insets = res.unwrap_or_default();
        if let Ok(mut guard) = INSET_CACHE.lock() {
            *guard = Some((Instant::now(), insets));
        }
        insets
    }

    pub fn top_inset_pixels() -> f32 {
        inset_pixels().top
    }

    pub fn get_safe_area_insets() -> SafeAreaInsets {
        SafeAreaInsets(inset_pixels())
    }
}

#[cfg(target_os = "ios")]
mod ios {
    use egui::{SafeAreaInsets, epaint::MarginF32};
    use objc2::{ClassType, rc::Retained};
    use objc2_foundation::{MainThreadMarker, NSObjectProtocol};
    use objc2_ui_kit::{UIApplication, UISceneActivationState, UIWindowScene};

    /// Gets the ios safe area insets.
    ///
    /// A safe area defines the area within a view that isn’t covered by a navigation bar, tab bar,
    /// toolbar, or other views a window might provide. Safe areas are essential for avoiding a
    /// device’s interactive and display features, like Dynamic Island on iPhone or the camera
    /// housing on some Mac models.
    ///
    /// Once winit v0.31 has been released this can be removed in favor of
    /// `winit::Window::safe_area`.
    pub fn get_safe_area_insets() -> SafeAreaInsets {
        let Some(main_thread_marker) = MainThreadMarker::new() else {
            log::error!("Getting safe area insets needs to be performed on the main thread");
            return SafeAreaInsets::default();
        };

        let app = UIApplication::sharedApplication(main_thread_marker);

        #[expect(unsafe_code)]
        unsafe {
            // Look for the first window scene that's in the foreground
            for scene in app.connectedScenes() {
                if scene.isKindOfClass(UIWindowScene::class())
                    && matches!(
                        scene.activationState(),
                        UISceneActivationState::ForegroundActive
                            | UISceneActivationState::ForegroundInactive
                    )
                {
                    // SAFETY: class kind was checked above with `isKindOfClass`
                    let window_scene = Retained::cast_unchecked::<UIWindowScene>(scene.clone());
                    if let Some(window) = window_scene.keyWindow() {
                        let insets = window.safeAreaInsets();
                        return SafeAreaInsets(MarginF32 {
                            top: insets.top as f32,
                            left: insets.left as f32,
                            right: insets.right as f32,
                            bottom: insets.bottom as f32,
                        });
                    }
                }
            }
        }

        SafeAreaInsets::default()
    }
}

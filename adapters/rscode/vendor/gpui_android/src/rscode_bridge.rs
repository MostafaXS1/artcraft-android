//! JNI calls from the GPUI app to the running RSCodeActivity for the in-workbench
//! Linux Backend Setup modal. The activity owns the Java proot installer and broker.

use crate::platform::android_app;
use jni::objects::{JObject, JString, JValue, JValueOwned};
use jni::JavaVM;

fn call_string0(method: &str) -> Option<String> {
    let app = android_app()?;
    let vm_ptr = app.vm_as_ptr();
    let act_ptr = app.activity_as_ptr();
    if vm_ptr.is_null() || act_ptr.is_null() {
        return None;
    }
    let vm = unsafe { JavaVM::from_raw(vm_ptr as *mut jni::sys::JavaVM) }.ok()?;
    let mut env = vm.attach_current_thread().ok()?;
    let activity = std::mem::ManuallyDrop::new(unsafe { JObject::from_raw(act_ptr as jni::sys::jobject) });
    let out = env.call_method(&*activity, method, "()Ljava/lang/String;", &[]).ok()?;
    let result = match out {
        JValueOwned::Object(obj) if !obj.is_null() => env
            .get_string(&JString::from(obj))
            .ok()
            .map(|text| text.to_string_lossy().into_owned()),
        _ => None,
    };
    let _ = env.exception_clear();
    result
}

fn call_void1(method: &str, argument: &str) {
    let Some(app) = android_app() else { return };
    let vm_ptr = app.vm_as_ptr();
    let act_ptr = app.activity_as_ptr();
    if vm_ptr.is_null() || act_ptr.is_null() {
        return;
    }
    let Ok(vm) = (unsafe { JavaVM::from_raw(vm_ptr as *mut jni::sys::JavaVM) }) else {
        return;
    };
    let Ok(mut env) = vm.attach_current_thread() else {
        return;
    };
    let activity = std::mem::ManuallyDrop::new(unsafe { JObject::from_raw(act_ptr as jni::sys::jobject) });
    if let Ok(value) = env.new_string(argument) {
        let _ = env.call_method(&*activity, method, "(Ljava/lang/String;)V", &[JValue::Object(&value)]);
    }
    let _ = env.exception_clear();
}

pub fn rscode_backend_status() -> Option<String> {
    call_string0("rscodeBackendStatus")
}

pub fn rscode_distros() -> Option<String> {
    call_string0("rscodeDistros")
}

pub fn rscode_start_install(id: &str) {
    call_void1("rscodeStartInstall", id);
}

pub fn rscode_select_backend(backend: &str) {
    call_void1("rscodeSelectBackend", backend);
}

pub fn rscode_set_immersive_fullscreen(enabled: bool) {
    let Some(app) = android_app() else { return };
    let vm_ptr = app.vm_as_ptr();
    let act_ptr = app.activity_as_ptr();
    if vm_ptr.is_null() || act_ptr.is_null() {
        return;
    }
    let Ok(vm) = (unsafe { JavaVM::from_raw(vm_ptr as *mut jni::sys::JavaVM) }) else {
        return;
    };
    let Ok(mut env) = vm.attach_current_thread() else {
        return;
    };
    let activity = std::mem::ManuallyDrop::new(unsafe { JObject::from_raw(act_ptr as jni::sys::jobject) });
    let _ = env.call_method(&*activity, "setImmersiveFullscreen", "(Z)V", &[JValue::Bool(if enabled { 1 } else { 0 })]);
    let _ = env.exception_clear();
}

/// Mirrors RSCode's on-by-default keyboard-redraw setting into the Activity's SharedPreferences
/// and GPUI's platform flag, then wakes the window so it re-lays out above the soft keyboard.
pub fn rscode_set_keyboard_redraw(enabled: bool) {
    if let Some(app) = android_app() {
        let vm_ptr = app.vm_as_ptr();
        let act_ptr = app.activity_as_ptr();
        if !vm_ptr.is_null() && !act_ptr.is_null() {
            if let Ok(vm) = unsafe { JavaVM::from_raw(vm_ptr as *mut jni::sys::JavaVM) } {
                if let Ok(mut env) = vm.attach_current_thread() {
                    let activity = std::mem::ManuallyDrop::new(unsafe { JObject::from_raw(act_ptr as jni::sys::jobject) });
                    let _ = env.call_method(
                        &*activity,
                        "setKeyboardRedrawEnabled",
                        "(Z)V",
                        &[JValue::Bool(if enabled { 1 } else { 0 })],
                    );
                    let _ = env.exception_clear();
                }
            }
        }
    }
    crate::platform::set_keyboard_redraw_enabled(enabled);
}

/// Adjusts GPUI's logical display scale multiplier on Android and wakes the event loop so the
/// active window resizes and redraws immediately.
pub fn rscode_set_ui_scale(scale: f32) {
    crate::window::set_user_scale(scale);
    crate::platform::wake_main_loop();
}

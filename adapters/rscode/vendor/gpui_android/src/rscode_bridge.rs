//! JNI calls from the GPUI app to the running RSCodeActivity for the in-workbench
//! Linux Backend Setup modal. The activity owns the Java proot installer and broker.

use crate::platform::android_app;
use jni::objects::{JObject, JString, JValue, JValueOwned};
use jni::JavaVM;

fn with_activity<'local, R>(f: impl FnOnce(&mut jni::JNIEnv<'local>, &JObject<'local>) -> Option<R>) -> Option<R> {
    let app = android_app()?;
    let vm_ptr = app.vm_as_ptr();
    let act_ptr = app.activity_as_ptr();
    if vm_ptr.is_null() || act_ptr.is_null() {
        return None;
    }
    let vm = unsafe { JavaVM::from_raw(vm_ptr as *mut jni::sys::JavaVM) }.ok()?;
    let mut env = vm.attach_current_thread().ok()?;
    let activity = std::mem::ManuallyDrop::new(unsafe { JObject::from_raw(act_ptr as jni::sys::jobject) });
    let result = f(&mut env, &activity);
    let _ = env.exception_clear();
    result
}

fn call_string0(method: &str) -> Option<String> {
    with_activity(|env, activity| {
        let out = env.call_method(activity, method, "()Ljava/lang/String;", &[]).ok()?;
        match out {
            JValueOwned::Object(obj) if !obj.is_null() => env
                .get_string(&JString::from(obj))
                .ok()
                .map(|text| text.to_string_lossy().into_owned()),
            _ => None,
        }
    })
}

fn call_void1(method: &str, argument: &str) {
    with_activity(|env, activity| {
        let value = env.new_string(argument).ok()?;
        let _ = env.call_method(activity, method, "(Ljava/lang/String;)V", &[JValue::Object(&value)]);
        Some(())
    });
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

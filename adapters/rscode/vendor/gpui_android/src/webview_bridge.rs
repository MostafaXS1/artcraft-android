use crate::platform::android_app;
use jni::objects::{JObject, JValue};
use jni::JavaVM;

macro_rules! with_activity {
    (|$env:ident, $activity:ident| $body:block) => {{
        let Some(app) = android_app() else { return; };
        let vm_ptr = app.vm_as_ptr();
        let act_ptr = app.activity_as_ptr();
        if vm_ptr.is_null() || act_ptr.is_null() {
            return;
        }
        let Ok(vm) = (unsafe { JavaVM::from_raw(vm_ptr as *mut jni::sys::JavaVM) }) else { return; };
        let Ok(mut $env) = vm.attach_current_thread() else { return; };
        let $activity = std::mem::ManuallyDrop::new(unsafe { JObject::from_raw(act_ptr as jni::sys::jobject) });
        $body
        let _ = $env.exception_clear();
    }};
}

pub fn create(handle: i64, url: &str, render_scale: f32) {
    with_activity!(|env, activity| {
        let Ok(url) = env.new_string(url) else { return; };
        let _ = env.call_method(
            &*activity,
            "webviewCreate",
            "(JLjava/lang/String;F)V",
            &[JValue::Long(handle), JValue::Object(&url), JValue::Float(render_scale)],
        );
    });
}

pub fn destroy(handle: i64) {
    with_activity!(|env, activity| {
        let _ = env.call_method(&*activity, "webviewDestroy", "(J)V", &[JValue::Long(handle)]);
    });
}

pub fn set_frame(
    handle: i64,
    clip_left: i32,
    clip_top: i32,
    clip_width: i32,
    clip_height: i32,
    frame_left: i32,
    frame_top: i32,
    frame_width: i32,
    frame_height: i32,
) {
    with_activity!(|env, activity| {
        let _ = env.call_method(
            &*activity,
            "webviewSetFrame",
            "(JIIIIIIII)V",
            &[
                JValue::Long(handle),
                JValue::Int(clip_left),
                JValue::Int(clip_top),
                JValue::Int(clip_width),
                JValue::Int(clip_height),
                JValue::Int(frame_left),
                JValue::Int(frame_top),
                JValue::Int(frame_width),
                JValue::Int(frame_height),
            ],
        );
    });
}

pub fn set_visible(handle: i64, visible: bool) {
    with_activity!(|env, activity| {
        let _ = env.call_method(
            &*activity,
            "webviewSetVisible",
            "(JZ)V",
            &[JValue::Long(handle), JValue::Bool(if visible { 1 } else { 0 })],
        );
    });
}

pub fn set_hit_rects(handle: i64, rects: &[(i32, i32, i32, i32)], hole: Option<(i32, i32, i32, i32)>) {
    with_activity!(|env, activity| {
        let mut values = Vec::with_capacity(rects.len() * 4);
        for &(left, top, width, height) in rects {
            values.extend_from_slice(&[left, top, width, height]);
        }
        let Ok(rects_array) = env.new_int_array(values.len() as i32) else { return; };
        if !values.is_empty() && env.set_int_array_region(&rects_array, 0, &values).is_err() {
            return;
        }
        let hole_array = match hole {
            Some((left, top, width, height)) => {
                let Ok(array) = env.new_int_array(4) else { return; };
                if env.set_int_array_region(&array, 0, &[left, top, width, height]).is_err() {
                    return;
                }
                Some(array)
            }
            None => None,
        };
        let null = JObject::null();
        let rects_object: &JObject = AsRef::<JObject>::as_ref(&rects_array);
        let hole_object: &JObject = match &hole_array {
            Some(array) => AsRef::<JObject>::as_ref(array),
            None => &null,
        };
        let _ = env.call_method(
            &*activity,
            "webviewSetHitRects",
            "(J[I[I)V",
            &[JValue::Long(handle), JValue::Object(rects_object), JValue::Object(hole_object)],
        );
    });
}

pub fn evaluate(handle: i64, script: &str) {
    with_activity!(|env, activity| {
        let Ok(script) = env.new_string(script) else { return; };
        let _ = env.call_method(
            &*activity,
            "webviewEvaluate",
            "(JLjava/lang/String;)V",
            &[JValue::Long(handle), JValue::Object(&script)],
        );
    });
}

pub fn focus(handle: i64) {
    with_activity!(|env, activity| {
        let _ = env.call_method(&*activity, "webviewFocus", "(J)V", &[JValue::Long(handle)]);
    });
}

pub fn release_focus(handle: i64) {
    with_activity!(|env, activity| {
        let _ = env.call_method(&*activity, "webviewReleaseFocus", "(J)V", &[JValue::Long(handle)]);
    });
}

pub fn open_inspector(handle: i64) {
    with_activity!(|env, activity| {
        let _ = env.call_method(&*activity, "webviewOpenInspector", "(J)V", &[JValue::Long(handle)]);
    });
}

pub fn touch_down() {
    with_activity!(|env, activity| {
        let _ = env.call_method(&*activity, "webviewTouchDown", "()V", &[]);
    });
}

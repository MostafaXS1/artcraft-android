// Builder-owned Android Storage Access Framework bridge for Coiman IDE (a copy of the shared
// `templates/android/saf_bridge.rs`, inlined because a custom adapter is copied verbatim).
//
// The Java `CoimanIdActivity` answers the system open/save/folder pickers, stages the chosen file
// inside app-private storage and remembers the chosen SAF destination URI. This module is the Rust
// side: it drives the picker over JNI and waits for the answer. The upstream Coiman crates are never
// modified.
//
// ARTCRAFT_ANDROID_SAF_BRIDGE_V3_COIMAN

use android_activity::AndroidApp;
use jni::{
    JavaVM, jni_sig, jni_str,
    objects::{JObject, JString, JValue},
};
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// Emitted at startup so a device log (and the packaged `.so` strings) can confirm this shell —
/// including the SAF file bridge — is the one running.
pub const SAF_MARKER: &str = "ARTCRAFT_ANDROID_SAF_BRIDGE_V3_COIMAN";

/// How long a synchronous picker waits for the user before giving up (the app carries on as if
/// the dialog was cancelled; the SAF picker itself has no timeout).
pub const PICK_TIMEOUT: Duration = Duration::from_secs(180);

/// The answer a blocking picker returned.
pub enum PickAnswer {
    /// The chosen (staged, app-private) paths. A save dialog has exactly one.
    Paths(Vec<String>),
    /// The user dismissed the picker.
    Cancelled,
}

/// RAII gate for the duration of a blocking pick: while alive, JVM-thread lifecycle callbacks
/// (`set_input`/`set_window`/`set_activity_state`, …) in the vendored `android-activity` glue no
/// longer block waiting for the Rust main thread to pump events. A blocking pick *is* that parked
/// main thread (or otherwise runs long enough that Android would ANR the ~5s wait), so the glue
/// delivers its state through the command pipe instead and the main thread consumes it after the
/// pick. Restored on every exit path — including panics — by `Drop`.
struct NonblockingCallbacks;

impl NonblockingCallbacks {
    fn enable() -> Self {
        android_activity::set_nonblocking_callbacks(true);
        Self
    }
}

impl Drop for NonblockingCallbacks {
    fn drop(&mut self) {
        android_activity::set_nonblocking_callbacks(false);
    }
}

/// Thin JNI wrapper around the `CoimanIdActivity`. `android_main` runs on its own Rust thread, so a
/// picker request is started here and the answer is waited for without freezing the Java UI thread.
pub struct Bridge {
    app: AndroidApp,
    vm: Arc<JavaVM>,
}

impl Bridge {
    pub fn new(app: &AndroidApp) -> Self {
        // SAFETY: AndroidApp owns the live VM pointer for the lifetime of the activity.
        let vm = unsafe { JavaVM::from_raw(app.vm_as_ptr() as *mut _) };
        Self {
            app: app.clone(),
            vm: Arc::new(vm),
        }
    }

    pub fn clone_ref(&self) -> Self {
        Self {
            app: self.app.clone(),
            vm: Arc::clone(&self.vm),
        }
    }

    /// The live `AndroidApp`, for the shared modules (the soft-keyboard bridge) that need it.
    pub fn android_app(&self) -> &AndroidApp {
        &self.app
    }

    /// Ask the Activity (once, remembered) for broad device file access, so the app's own file
    /// browsers can read and write files beyond the ones picked through SAF. Fire-and-forget.
    /// How much of the window the soft keyboard covers, in pixels (0 when it is hidden).
    ///
    /// Android 15 and later keep the window edge to edge and do not resize it for the keyboard:
    /// the keyboard is drawn over the app, and the app has to keep whatever it draws at the
    /// bottom (Coiman keeps its terminal there) clear of it.
    pub fn ime_inset_bottom(&self) -> i32 {
        let result = self.vm.attach_current_thread(|env| -> jni::errors::Result<i32> {
            let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
            // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it.
            let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
            let value = env.call_method(
                &*activity,
                jni_str!("imeInsetBottom"),
                jni_sig!("()I"),
                &[],
            )?;
            Ok(value.i()?)
        });
        match result {
            Ok(inset) => inset.max(0),
            Err(error) => {
                log::warn!("Could not read the keyboard's height: {error}");
                0
            }
        }
    }

    /// Shows the soft keyboard, even when the device reports a hardware keyboard.
    ///
    /// `android-activity`'s `show_soft_input` leaves the soft keyboard alone when a hardware
    /// keyboard is attached, which is right for a text field but not for "the user asked for the
    /// keyboard": on a tablet with a keyboard case that is the only way to get it back.
    pub fn show_soft_input(&self) {
        self.call_activity("imeShow");
    }

    /// Hides the soft keyboard.
    pub fn hide_soft_input(&self) {
        self.call_activity("imeHide");
    }

    /// Calls a method on the Activity, reporting a failure in the log.
    fn call_activity(&self, method: &str) {
        let result = self.vm.attach_current_thread(|env| -> jni::errors::Result<()> {
            let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
            // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it.
            let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
            // `jni_str!` takes a literal, so the two calls are spelled out.
            match method {
                "imeShow" => {
                    env.call_method(&*activity, jni_str!("imeShow"), jni_sig!("()V"), &[])?;
                }
                "imeHide" => {
                    env.call_method(&*activity, jni_str!("imeHide"), jni_sig!("()V"), &[])?;
                }
                _ => {}
            }
            Ok(())
        });
        if let Err(error) = result {
            log::error!("Could not call {method} on the activity: {error}");
        }
    }

    pub fn request_storage_permission(&self) {
        let result = self.vm.attach_current_thread(|env| -> jni::errors::Result<()> {
            let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
            // SAFETY: AndroidApp retains this global Activity reference.
            let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
            env.call_method(
                &*activity,
                jni_str!("safRequestStoragePermission"),
                jni_sig!("()V"),
                &[],
            )?;
            Ok(())
        });
        if let Err(error) = result {
            log::error!("Could not request Android file access: {error}");
        }
    }

    pub fn request_open(&self, id: u64, multiple: bool) -> Result<(), String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<()> {
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it
                // without taking ownership or attempting to delete the reference.
                let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
                env.call_method(
                    &*activity,
                    jni_str!("safRequestOpen"),
                    jni_sig!("(JZ)V"),
                    &[JValue::Long(id as i64), JValue::Bool(multiple)],
                )?;
                Ok(())
            })
            .map_err(|e| e.to_string())
    }

    pub fn request_save(&self, id: u64, name: &str) -> Result<(), String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<()> {
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it.
                let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
                let name = env.new_string(name)?;
                let name_obj = JObject::from(name);
                env.call_method(
                    &*activity,
                    jni_str!("safRequestSave"),
                    jni_sig!("(JLjava/lang/String;)V"),
                    &[JValue::Long(id as i64), JValue::Object(&name_obj)],
                )?;
                Ok(())
            })
            .map_err(|e| e.to_string())
    }

    pub fn request_folder(&self, id: u64) -> Result<(), String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<()> {
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it.
                let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
                env.call_method(&*activity, jni_str!("safRequestFolder"), jni_sig!("(J)V"), &[JValue::Long(id as i64)])?;
                Ok(())
            })
            .map_err(|e| e.to_string())
    }

    pub fn request_termux_open(&self, id: u64) -> Result<(), String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<()> {
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
                env.call_method(&*activity, jni_str!("safRequestTermuxOpen"), jni_sig!("(J)V"), &[JValue::Long(id as i64)])?;
                Ok(())
            })
            .map_err(|e| e.to_string())
    }

    pub fn request_termux_folder(&self, id: u64) -> Result<(), String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<()> {
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
                env.call_method(&*activity, jni_str!("safRequestTermuxFolder"), jni_sig!("(J)V"), &[JValue::Long(id as i64)])?;
                Ok(())
            })
            .map_err(|e| e.to_string())
    }

    pub fn sync_termux_mounts(&self) {
        let _ = self.vm.attach_current_thread(|env| -> jni::errors::Result<()> {
            let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
            let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
            if let Err(err) = env.call_method(&*activity, jni_str!("syncTermuxMounts"), jni_sig!("()V"), &[]) {
                env.exception_clear();
                return Err(err);
            }
            Ok(())
        });
    }

    pub fn poll(&self) -> Result<Option<String>, String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<Option<String>> {
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it.
                let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
                let value = env
                    .call_method(&*activity, jni_str!("safPoll"), jni_sig!("()Ljava/lang/String;"), &[])?
                    .l()?;
                if value.is_null() {
                    return Ok(None);
                }
                let value = JString::cast_local(env, value)?;
                let value: String = value.try_to_string(env)?;
                Ok(Some(value))
            })
            .map_err(|e| e.to_string())
    }

    /// Hand back the private path of one file the system asked us to open (an `ACTION_VIEW` /
    /// `ACTION_SEND`), or `None` when nothing is pending.
    pub fn intent_poll(&self) -> Result<Option<String>, String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<Option<String>> {
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it.
                let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
                let value = match env.call_method(
                    &*activity,
                    jni_str!("intentPoll"),
                    jni_sig!("()Ljava/lang/String;"),
                    &[],
                ) {
                    Ok(value) => value.l()?,
                    Err(error) => {
                        // A missing `intentPoll` leaves a pending NoSuchMethodError on the shared
                        // JNI thread (which the SAF bridge also uses); clear it before returning.
                        env.exception_clear();
                        return Err(error);
                    }
                };
                if value.is_null() {
                    return Ok(None);
                }
                let value = JString::cast_local(env, value)?;
                let value: String = value.try_to_string(env)?;
                Ok(Some(value))
            })
            .map_err(|e| e.to_string())
    }

    /// How many files the system (or a drop) handed us that the shell has not opened yet. Asked
    /// without taking anything off the queue, so the frame that opens the file still finds it there.
    pub fn intent_pending(&self) -> Result<usize, String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<usize> {
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it.
                let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
                let value = match env.call_method(
                    &*activity,
                    jni_str!("intentPending"),
                    jni_sig!("()I"),
                    &[],
                ) {
                    Ok(value) => value.i()?,
                    Err(error) => {
                        env.exception_clear();
                        return Err(error);
                    }
                };
                Ok(value.max(0) as usize)
            })
            .map_err(|e| e.to_string())
    }

    pub fn files_dir(&self) -> Result<PathBuf, String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<PathBuf> {
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it.
                let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
                let value = env
                    .call_method(&*activity, jni_str!("safFilesDir"), jni_sig!("()Ljava/lang/String;"), &[])?
                    .l()?;
                let value = JString::cast_local(env, value)?;
                let value: String = value.try_to_string(env)?;
                Ok(PathBuf::from(value))
            })
            .map_err(|e| e.to_string())
    }

    /// Returns `NONE` for ordinary private paths, `OK` after committing a selected SAF
    /// destination, or `ERROR:<message>` if the Android provider refused the write.
    pub fn commit(&self, path: &str) -> Result<String, String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<String> {
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it.
                let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
                let path = env.new_string(path)?;
                let path_obj = JObject::from(path);
                let value = env
                    .call_method(
                        &*activity,
                        jni_str!("safCommit"),
                        jni_sig!("(Ljava/lang/String;)Ljava/lang/String;"),
                        &[JValue::Object(&path_obj)],
                    )?
                    .l()?;
                let value = JString::cast_local(env, value)?;
                let value: String = value.try_to_string(env)?;
                Ok(value)
            })
            .map_err(|e| e.to_string())
    }

    /// Drain every picker answer queued so far, as raw JSON strings (bounded, so a runaway picker
    /// cannot spin this loop forever).
    pub fn drain(&self) -> Result<Vec<String>, String> {
        let mut answers = Vec::new();
        for _ in 0..64 {
            match self.poll()? {
                Some(raw) => answers.push(raw),
                None => break,
            }
        }
        Ok(answers)
    }

    /// Blocking picker for the synchronous `rfd::FileDialog` API. The system picker runs on the
    /// Android UI thread while `android_main` runs on its own thread, so waiting here does not
    /// freeze the UI; `timeout` stops a stuck picker from hanging the app forever. `save_name`
    /// selects the save picker, otherwise the open picker.
    pub fn pick_blocking(&self, id: u64, save_name: Option<&str>, timeout: Duration) -> Result<PickAnswer, String> {
        let _nonblocking = NonblockingCallbacks::enable();
        match save_name {
            Some(name) => self.request_save(id, name)?,
            None => self.request_open(id, false)?,
        }
        self.wait_answer(id, timeout)
    }

    /// Blocking folder picker: the answer is a real directory path on the device's main storage
    /// (only such folders can be mapped back to a path), or a cancellation.
    pub fn pick_folder_blocking(&self, id: u64, timeout: Duration) -> Result<PickAnswer, String> {
        let _nonblocking = NonblockingCallbacks::enable();
        self.request_folder(id)?;
        self.wait_answer(id, timeout)
    }

    /// Blocking open picker (single or multiple), for the synchronous `rfd::FileDialog` API.
    pub fn pick_open_blocking(&self, id: u64, multiple: bool, timeout: Duration) -> Result<PickAnswer, String> {
        let _nonblocking = NonblockingCallbacks::enable();
        self.request_open(id, multiple)?;
        self.wait_answer(id, timeout)
    }

    /// Blocking file picker rooted at Termux's DocumentsProvider (`com.termux.documents`).
    pub fn pick_termux_open_blocking(&self, id: u64, timeout: Duration) -> Result<PickAnswer, String> {
        let _nonblocking = NonblockingCallbacks::enable();
        self.request_termux_open(id)?;
        self.wait_answer(id, timeout)
    }

    /// Blocking folder picker rooted at Termux's DocumentsProvider (`com.termux.documents`).
    pub fn pick_termux_folder_blocking(&self, id: u64, timeout: Duration) -> Result<PickAnswer, String> {
        let _nonblocking = NonblockingCallbacks::enable();
        self.request_termux_folder(id)?;
        self.wait_answer(id, timeout)
    }

    fn wait_answer(&self, id: u64, timeout: Duration) -> Result<PickAnswer, String> {
        let deadline = Instant::now() + timeout;
        loop {
            // While the main thread parks here, any input events that still reach the app's queue
            // must be finished, or Android's input dispatcher waits on us and ANRs the app.
            self.finish_pending_input();
            for raw in self.drain()? {
                let Ok(value) = serde_json::from_str::<serde_json::Value>(&raw) else { continue };
                if value.get("id").and_then(serde_json::Value::as_u64) != Some(id) {
                    continue;
                }
                return match value.get("status").and_then(serde_json::Value::as_str).unwrap_or("error") {
                    "ok" => Ok(PickAnswer::Paths(picker_paths(&value))),
                    "cancel" => Ok(PickAnswer::Cancelled),
                    _ => Err(value
                        .get("message")
                        .and_then(serde_json::Value::as_str)
                        .unwrap_or("the Android file picker failed")
                        .to_owned()),
                };
            }
            if Instant::now() >= deadline {
                return Err("the Android file picker did not answer".to_owned());
            }
            std::thread::sleep(Duration::from_millis(15));
        }
    }

    /// Drains (and finishes) whatever input events are queued for the app while a blocking pick
    /// parks this thread. Bounded per call; returns without touching anything if winit's own
    /// iterator is alive (only one iterator may exist).
    fn finish_pending_input(&self) {
        let Ok(mut events) = self.app.input_events_iter() else { return };
        for _ in 0..128 {
            if !events.next(|_| android_activity::InputStatus::Handled) {
                break;
            }
        }
    }
}

/// The staged paths in a picker answer: `paths` (open, possibly several) or the single `path` (save).
pub fn picker_paths(value: &serde_json::Value) -> Vec<String> {
    let mut paths: Vec<String> = value
        .get("paths")
        .and_then(serde_json::Value::as_array)
        .into_iter()
        .flatten()
        .filter_map(|entry| entry.as_str().map(str::to_owned))
        .collect();
    if paths.is_empty() {
        if let Some(path) = value.get("path").and_then(serde_json::Value::as_str) {
            paths.push(path.to_owned());
        }
    }
    paths
}

/// Mirrors a private file the app writes itself to a chosen SAF destination: tracks the file and
/// pushes it to the destination URI whenever it changes on disk. The file stays in app-private
/// storage, so later saves to the same path sync too.
#[derive(Default)]
pub struct SaveMirror {
    entries: std::sync::Mutex<std::collections::HashMap<String, Tracked>>,
}

#[derive(Default)]
struct Tracked {
    path: String,
    stamps: std::collections::HashMap<String, (u64, u64)>,
    pending: std::collections::HashMap<String, ((u64, u64), std::time::Instant)>,
    scanned: Option<std::time::Instant>,
}

const SCAN_INTERVAL: std::time::Duration = std::time::Duration::from_millis(200);
const SETTLE_DELAY: std::time::Duration = std::time::Duration::from_millis(200);
const RETRY_DELAY: std::time::Duration = std::time::Duration::from_millis(1000);
const UNSEEN_STAMP: (u64, u64) = (u64::MAX, u64::MAX);

impl SaveMirror {
    /// Watch `path` (a staged save or open destination) for writes.
    pub fn track(&self, _id: u64, path: &str) {
        let mut entries = self.entries.lock().unwrap_or_else(|error| error.into_inner());
        if let Some(existing) = entries.get_mut(path) {
            for candidate in family(path) {
                existing.stamps.entry(candidate.clone()).or_insert_with(|| file_stamp(&candidate));
            }
            return;
        }
        let mut tracked = Tracked { path: path.to_owned(), ..Tracked::default() };
        for candidate in family(path) {
            tracked.stamps.insert(candidate.clone(), file_stamp(&candidate));
        }
        tracked.scanned = Some(std::time::Instant::now());
        entries.insert(path.to_owned(), tracked);
    }

    /// Commit every settled tracked file whose contents changed since the last commit.
    /// Returns `true` when at least one file is still waiting to settle or retry.
    pub fn sync(&self, bridge: &Bridge) -> bool {
        self.sync_inner(bridge, false)
    }

    /// Immediately commit every changed non-empty tracked file (used on focus loss / exit).
    pub fn flush(&self, bridge: &Bridge) {
        let _ = self.sync_inner(bridge, true);
    }

    fn sync_inner(&self, bridge: &Bridge, immediate: bool) -> bool {
        let mut entries = self.entries.lock().unwrap_or_else(|error| error.into_inner());
        let now = std::time::Instant::now();
        let mut waiting = false;
        for tracked in entries.values_mut() {
            if immediate || tracked.scanned.is_none_or(|at| at.elapsed() >= SCAN_INTERVAL) {
                for candidate in family(&tracked.path) {
                    tracked.stamps.entry(candidate.clone()).or_insert(UNSEEN_STAMP);
                }
                tracked.scanned = Some(now);
            }
            let candidates: Vec<String> = tracked.stamps.keys().cloned().collect();
            for candidate in candidates {
                let stamp = file_stamp(&candidate);
                if stamp.1 == 0 {
                    tracked.pending.remove(&candidate);
                    continue;
                }
                if tracked.stamps.get(&candidate) == Some(&stamp) {
                    tracked.pending.remove(&candidate);
                    continue;
                }
                if !immediate {
                    let ready = match tracked.pending.get(&candidate) {
                        Some(&(pending_stamp, ready_at)) if pending_stamp == stamp => now >= ready_at,
                        _ => {
                            tracked.pending.insert(candidate.clone(), (stamp, now + SETTLE_DELAY));
                            false
                        }
                    };
                    if !ready {
                        waiting = true;
                        continue;
                    }
                }
                match bridge.commit(&candidate) {
                    Ok(status) if status == "NONE" || status == "OK" => {
                        tracked.stamps.insert(candidate.clone(), stamp);
                        tracked.pending.remove(&candidate);
                    }
                    Ok(status) => {
                        log::error!("Could not save {candidate}: {status}");
                        tracked.pending.insert(candidate, (stamp, now + RETRY_DELAY));
                        waiting = true;
                    }
                    Err(error) => {
                        log::error!("Could not save {candidate}: {error}");
                        tracked.pending.insert(candidate, (stamp, now + RETRY_DELAY));
                        waiting = true;
                    }
                }
            }
        }
        waiting
    }
}

fn family(path: &str) -> Vec<String> {
    let mut paths = vec![path.to_owned()];
    let staged = std::path::Path::new(path);
    let (Some(parent), Some(stem)) = (staged.parent(), staged.file_stem()) else {
        return paths;
    };
    let Ok(entries) = std::fs::read_dir(parent) else { return paths };
    for entry in entries.flatten() {
        let candidate = entry.path();
        if candidate.file_stem().is_some_and(|other| other == stem) {
            if let Some(candidate) = candidate.to_str() {
                if candidate != path {
                    paths.push(candidate.to_owned());
                }
            }
        }
    }
    paths
}

fn file_stamp(path: &str) -> (u64, u64) {
    std::fs::metadata(path)
        .map(|meta| {
            let mtime = meta
                .modified()
                .ok()
                .and_then(|time| time.duration_since(std::time::UNIX_EPOCH).ok())
                .map(|since| since.as_nanos() as u64)
                .unwrap_or(0);
            (mtime, meta.len())
        })
        .unwrap_or((0, 0))
}

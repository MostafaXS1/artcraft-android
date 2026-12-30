//! Builder-owned Android shell for PhotoCraft.
//! Platform file operations use Android's Storage Access Framework (SAF). Selected documents
//! are staged inside app-private storage, with a persistent URI mapping used to write saved bytes
//! back through ContentResolver. The upstream PhotoCraft crates remain unchanged.
//! ARTCRAFT_PHOTOCRAFT_SAF_JNI022_FIX_V1

use android_activity::AndroidApp;
use jni::{
    JavaVM, jni_sig, jni_str,
    objects::{JObject, JString, JValue},
};
use photocraft_doc::Document;
use photocraft_engine::preset_store::PresetStoreExt;
use photocraft_engine::Session;
use photocraft_format::RecoveryStore;
use photocraft_ui_egui::{Inbox, PhotocraftApp, Recoverable, Services};
use std::cell::RefCell;
use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::rc::Rc;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};

// Shared with the generated launchers: brings the device's own system fonts into the egui fallback
// chain and makes them visible to the app's own font scanners (see templates/android/system_fonts.rs).
mod system_fonts;
mod gpu_fallback;
mod mcp_http;
mod mobile_text_bar;
mod touch_gestures;
mod virtual_trackpad;
mod control_server;

pub static CONTROL_INFO: std::sync::OnceLock<(String, String)> = std::sync::OnceLock::new();

/// Emitted at startup so a device log (and the packaged `.so` strings) can confirm this shell —
/// including the Android modifier-key fix and immersive fullscreen — is the one that is running.
const ANDROID_SHELL_MARKER: &str = "ARTCRAFT_PHOTOCRAFT_ANDROID_SHELL_V2_MODIFIERS_FULLSCREEN";

/// Cleared when the app shuts down, so a background watcher stops talking to the Activity.
///
/// Android releases the Activity's Java object as soon as the native thread returns, so a
/// watcher that kept asking it for files after that would call into a dead object. The flag is
/// cleared when the app is dropped, which happens before the native thread returns.
static ALIVE: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(true);

struct AndroidFileBridge {
    app: AndroidApp,
    vm: Arc<JavaVM>,
}

impl AndroidFileBridge {
    fn new(app: AndroidApp) -> Result<Self, String> {
        // AndroidApp owns the live VM pointer for the lifetime of the activity.
        let vm = unsafe { JavaVM::from_raw(app.vm_as_ptr() as *mut _) };
        Ok(Self {
            app,
            vm: Arc::new(vm),
        })
    }

    fn request_open(&self, id: u64, multiple: bool) -> Result<(), String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<()> {
                // AndroidApp returns an unowned global ref. Do not delete it when this wrapper drops.
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it
                // without taking ownership or attempting to delete the reference.
                let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
                env.call_method(
                    &*activity,
                    jni_str!("pcRequestOpen"),
                    jni_sig!("(JZ)V"),
                    &[JValue::Long(id as i64), JValue::Bool(multiple)],
                )?;
                Ok(())
            })
            .map_err(|e| e.to_string())
    }

    fn request_save(&self, id: u64, name: &str) -> Result<(), String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<()> {
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it
                // without taking ownership or attempting to delete the reference.
                let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
                let name = env.new_string(name)?;
                let name_obj = JObject::from(name);
                env.call_method(
                    &*activity,
                    jni_str!("pcRequestSave"),
                    jni_sig!("(JLjava/lang/String;)V"),
                    &[JValue::Long(id as i64), JValue::Object(&name_obj)],
                )?;
                Ok(())
            })
            .map_err(|e| e.to_string())
    }

    fn poll_result(&self) -> Result<Option<String>, String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<Option<String>> {
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it
                // without taking ownership or attempting to delete the reference.
                let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
                let value = env
                    .call_method(
                        &*activity,
                        jni_str!("pcPollPickerResult"),
                        jni_sig!("()Ljava/lang/String;"),
                        &[],
                    )?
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

    /// Hand back the private path of one file the system asked this app to open (an
    /// `ACTION_VIEW`/`ACTION_SEND` it is registered for), or `None` when nothing is pending. Returns
    /// an error when the Activity has no intent host; the caller then stops asking.
    fn intent_poll(&self) -> Result<Option<String>, String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<Option<String>> {
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it
                // without taking ownership or attempting to delete the reference.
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
                        // JNI thread (the picker bridge uses it too); clear it before returning.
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

    /// How many files the system (or a drop) handed us that the shell has not opened yet.
    /// Asked without taking anything off the queue, so the frame that opens the file still
    /// finds it there. The watcher's thread uses it to wake an idle app.
    fn intent_pending(&self) -> Result<usize, String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<usize> {
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it
                // without taking ownership or attempting to delete the reference.
                let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
                let value = match env.call_method(
                    &*activity,
                    jni_str!("intentPending"),
                    jni_sig!("()I"),
                    &[],
                ) {
                    Ok(value) => value.i()?,
                    Err(error) => {
                        // A missing `intentPending` leaves a pending NoSuchMethodError on the shared
                        // JNI thread (which the SAF bridge also uses); clear it before returning.
                        env.exception_clear();
                        return Err(error);
                    }
                };
                Ok(value.max(0) as usize)
            })
            .map_err(|e| e.to_string())
    }

    fn files_dir(&self) -> Result<PathBuf, String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<PathBuf> {
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it
                // without taking ownership or attempting to delete the reference.
                let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
                let value = env
                    .call_method(
                        &*activity,
                        jni_str!("pcFilesDir"),
                        jni_sig!("()Ljava/lang/String;"),
                        &[],
                    )?
                    .l()?;
                let value = JString::cast_local(env, value)?;
                let value: String = value.try_to_string(env)?;
                Ok(PathBuf::from(value))
            })
            .map_err(|e| e.to_string())
    }

    /// Returns NONE for ordinary private paths, OK after committing a selected SAF destination,
    /// or ERROR:<message> if the Android provider refused the write.
    fn commit_if_mapped(&self, path: &str) -> Result<String, String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<String> {
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it
                // without taking ownership or attempting to delete the reference.
                let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
                let path = env.new_string(path)?;
                let path_obj = JObject::from(path);
                let value = env
                    .call_method(
                        &*activity,
                        jni_str!("pcCommitIfMapped"),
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

    pub fn request_folder(&self, id: u64) -> Result<(), String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<()> {
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
                env.call_method(
                    &*activity,
                    jni_str!("pcRequestFolder"),
                    jni_sig!("(J)V"),
                    &[JValue::Long(id as i64)],
                )?;
                Ok(())
            })
            .map_err(|e| e.to_string())
    }

    /// Ask for one or more font files (File › Add Font File…).
    pub fn request_font_files(&self, id: u64, multiple: bool) -> Result<(), String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<()> {
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
                env.call_method(
                    &*activity,
                    jni_str!("pcRequestFontFiles"),
                    jni_sig!("(JZ)V"),
                    &[JValue::Long(id as i64), JValue::Bool(multiple)],
                )?;
                Ok(())
            })
            .map_err(|e| e.to_string())
    }

    /// Ask for a folder of fonts (File › Add Font Folder…).
    pub fn request_font_folder(&self, id: u64) -> Result<(), String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<()> {
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
                env.call_method(
                    &*activity,
                    jni_str!("pcRequestFontFolder"),
                    jni_sig!("(J)V"),
                    &[JValue::Long(id as i64)],
                )?;
                Ok(())
            })
            .map_err(|e| e.to_string())
    }

    /// The next finished font import, as the JSON the Activity queued.
    pub fn poll_fonts(&self) -> Result<Option<String>, String> {
        self.vm
            .attach_current_thread(|env| -> jni::errors::Result<Option<String>> {
                let activity_raw = self.app.activity_as_ptr() as jni::sys::jobject;
                let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
                let value = env
                    .call_method(
                        &*activity,
                        jni_str!("pcPollFonts"),
                        jni_sig!("()Ljava/lang/String;"),
                        &[],
                    )?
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
}

#[derive(Default)]
struct PickerState {
    next_id: AtomicU64,
    pending: Mutex<HashMap<u64, craft::host::PendingPick>>,
    answers: Mutex<HashMap<u64, craft::host::Picked>>,
    /// Bytes for a queued Save pick, written when the chosen path arrives.
    saves: Mutex<HashMap<u64, Vec<u8>>>,
}

struct AndroidFiles {
    bridge: AndroidFileBridge,
    picker: Arc<PickerState>,
}

impl craft::host::Files for AndroidFiles {
    fn pick(&self, request: craft::host::PickRequest) -> craft::host::PickId {
        let id = self.picker.launch(&self.bridge, request);
        craft::host::PickId(id)
    }

    fn take_answer(&self, id: craft::host::PickId) -> Option<craft::host::Picked> {
        let answer = self
            .picker
            .answers
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .remove(&id.0);
        let bytes = self
            .picker
            .saves
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .remove(&id.0);
        if let (Some(craft::host::Picked::Saved { path, .. }), Some(bytes)) = (&answer, bytes) {
            if let Err(error) = write_mobile(&self.bridge, &path.to_string_lossy(), &bytes) {
                log::error!("Failed to write saved document {path:?}: {error}");
                return Some(craft::host::Picked::Failed(error));
            }
        }
        answer
    }

    fn forget(&self, id: craft::host::PickId) {
        self.picker
            .pending
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .remove(&id.0);
        self.picker
            .answers
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .remove(&id.0);
        self.picker
            .saves
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .remove(&id.0);
    }

    fn last_folder(&self, _purpose: &str) -> Option<PathBuf> {
        None
    }

    fn save(&self, request: craft::host::PickRequest, bytes: Vec<u8>) -> craft::host::PickId {
        let id = self.picker.launch(&self.bridge, request);
        self.picker
            .saves
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .insert(id, bytes);
        craft::host::PickId(id)
    }

    fn can_pick(&self) -> bool {
        true
    }

    fn browser_saves(&self) -> bool {
        false
    }

    fn pending_pick(&self) -> Option<craft::host::PendingPick> {
        self.picker
            .pending
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .values()
            .next()
            .cloned()
    }

    fn read(&self, path: &Path) -> Result<Vec<u8>, craft::host::FileError> {
        std::fs::read(path).map_err(craft::host::FileError::from)
    }

    fn write(
        &self,
        path: &Path,
        bytes: &[u8],
        _intent: craft::host::WriteIntent,
    ) -> Result<bool, craft::host::FileError> {
        write_mobile(&self.bridge, &path.to_string_lossy(), bytes)
            .map(|()| false)
            .map_err(craft::host::FileError::Other)
    }
}

impl PickerState {
    fn launch(&self, bridge: &AndroidFileBridge, request: craft::host::PickRequest) -> u64 {
        let id = self.next_id.fetch_add(1, Ordering::Relaxed).wrapping_add(1);
        self.pending
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .insert(
                id,
                craft::host::PendingPick {
                    request: request.clone(),
                    sheet: false,
                },
            );
        let launch_result = match request.kind {
            craft::host::PickKind::Open => bridge.request_open(id, false),
            craft::host::PickKind::OpenMany => bridge.request_open(id, true),
            craft::host::PickKind::Save => {
                let name = request
                    .file_name
                    .as_deref()
                    .filter(|s| !s.is_empty())
                    .map(str::to_owned)
                    .unwrap_or_else(|| {
                        let ext = request
                            .suggested_extension
                            .as_deref()
                            .unwrap_or("pcraft");
                        format!("Untitled.{ext}")
                    });
                bridge.request_save(id, &name)
            }
            craft::host::PickKind::Folder => bridge.request_folder(id),
        };
        if let Err(error) = launch_result {
            self.pending
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .remove(&id);
            self.answers
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .insert(
                    id,
                    craft::host::Picked::Unavailable(format!(
                        "Could not start Android file picker: {error}"
                    )),
                );
        }
        id
    }

    fn poll(&self, bridge: &AndroidFileBridge, ctx: &egui::Context) {
        // Each result is one short JSON object queued by PhotoCraftActivity after picker I/O ends.
        for _ in 0..8 {
            let raw = match bridge.poll_result() {
                Ok(Some(raw)) => raw,
                Ok(None) => break,
                Err(error) => {
                    log::error!("Android file picker polling failed: {error}");
                    break;
                }
            };
            let value: serde_json::Value = match serde_json::from_str(&raw) {
                Ok(value) => value,
                Err(error) => {
                    log::error!("Invalid Android picker result: {error}: {raw}");
                    continue;
                }
            };
            let Some(id) = value.get("id").and_then(serde_json::Value::as_u64) else {
                log::error!("Android picker result has no request id: {raw}");
                continue;
            };
            let removed = self
                .pending
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .remove(&id);
            if removed.is_none() {
                log::warn!("Ignoring stale Android picker reply {id}");
                continue;
            }
            let status = value
                .get("status")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("error");
            let kind = value
                .get("kind")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("");
            let answer = match status {
                "cancel" => craft::host::Picked::Cancelled,
                "ok" if kind == "open" => {
                    let paths = value
                        .get("paths")
                        .and_then(serde_json::Value::as_array)
                        .into_iter()
                        .flatten()
                        .filter_map(serde_json::Value::as_str)
                        .map(PathBuf::from)
                        .collect::<Vec<_>>();
                    if paths.is_empty() {
                        craft::host::Picked::Cancelled
                    } else {
                        craft::host::Picked::Paths(paths)
                    }
                }
                "ok" if kind == "save" || kind == "folder" => match value
                    .get("path")
                    .and_then(serde_json::Value::as_str)
                {
                    Some(path) if kind == "save" => craft::host::Picked::Saved {
                        path: PathBuf::from(path),
                        file_type: None,
                    },
                    Some(path) => craft::host::Picked::Paths(vec![PathBuf::from(path)]),
                    None => craft::host::Picked::Cancelled,
                },
                _ => craft::host::Picked::Unavailable(
                    value
                        .get("message")
                        .and_then(serde_json::Value::as_str)
                        .unwrap_or("Android file operation failed")
                        .to_owned(),
                ),
            };
            self.answers
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .insert(id, answer);
            ctx.request_repaint();
        }
        if !self.pending.lock().unwrap_or_else(|e| e.into_inner()).is_empty() {
            ctx.request_repaint_after(std::time::Duration::from_millis(50));
        }
    }
}

fn write_mobile(bridge: &AndroidFileBridge, path: &str, bytes: &[u8]) -> Result<(), String> {
    let target = Path::new(path);
    if let Some(parent) = target.parent().filter(|p| !p.as_os_str().is_empty()) {
        fs::create_dir_all(parent)
            .map_err(|e| format!("Could not create {}: {e}", parent.display()))?;
    }
    let name = target
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("photocraft-output");
    let parent = target
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or_else(|| Path::new("."));
    let temporary = parent.join(format!(".{name}.tmp-{}", std::process::id()));
    fs::write(&temporary, bytes)
        .map_err(|e| format!("Could not write {}: {e}", temporary.display()))?;
    if let Err(error) = fs::rename(&temporary, target) {
        let _ = fs::remove_file(&temporary);
        return Err(format!(
            "Could not finish writing {}: {error}",
            target.display()
        ));
    }
    match bridge.commit_if_mapped(path)? {
        state if state == "NONE" => {
            log::debug!("File {path} written to internal/private storage (unmapped)");
            Ok(())
        }
        state if state == "OK" => {
            log::info!("Successfully committed SAF document for {path} ({} bytes)", bytes.len());
            Ok(())
        }
        state if state.starts_with("ERROR:") => {
            let msg = state.trim_start_matches("ERROR:").trim();
            log::error!("Failed to commit SAF document for {path}: {msg}");
            Err(msg.to_owned())
        }
        state => Err(format!("Unexpected Android save result: {state}")),
    }
}

type SharedRecovery = Rc<RefCell<Option<RecoveryStore>>>;

fn with_store<R>(store: &SharedRecovery, f: impl FnOnce(&mut RecoveryStore) -> R) -> Result<R, String> {
    let mut slot = store.try_borrow_mut().map_err(|_| "crash recovery is busy".to_string())?;
    Ok(f(slot.as_mut().ok_or("no config directory")?))
}

fn services(bridge: AndroidFileBridge, picker: Arc<PickerState>, prefs_path: PathBuf, inbox: Inbox) -> Services {
    let write_bridge = bridge.clone_for_services();
    let save_bridge = bridge.clone_for_services();
    let files_bridge = bridge.clone_for_services();

    let app_dir = prefs_path.parent().map(Path::to_path_buf);
    let recovery_dir = app_dir.as_ref().map(|p| p.join("recovery"));
    let presets_dir = app_dir.as_ref().map(|p| p.join("Presets"));
    let settings = Some(craft::settings::SettingsStore::open_with(
        photocraft_engine::prefs::store_options(app_dir.as_deref()),
    ));
    let recover_dir = recovery_dir.clone();
    let store: SharedRecovery = Rc::new(RefCell::new(recovery_dir.map(RecoveryStore::new)));
    let (s1, s2, s4, s5) = (store.clone(), store.clone(), store.clone(), store.clone());

    Services {
        // Files the system asked us to open (ACTION_VIEW/ACTION_SEND) are queued here and drained
        // by the app's own per-frame inbox, exactly like a document chosen in the picker.
        inbox: Some(inbox),
        files: Some(Arc::new(AndroidFiles {
            bridge: files_bridge,
            picker,
        })),
        settings,
        import: Some(Box::new(
            |name: &str, bytes: &[u8], opts: &photocraft_io::ImportOptions| {
                photocraft_io::import_with_options(name, bytes, opts)
                    .map(|r| (r.document, r.warnings))
                    .map_err(|e| e.to_string())
            },
        )),
        export: Some(Box::new(
            |doc: &Document, path: &str, settings: &photocraft_ui_egui::ExportSettings| {
                let mut opts = photocraft_io::ExportOptions::default();
                if let Some(q) = settings.jpeg_quality {
                    opts.encode.jpeg_quality = q;
                }
                opts.encode.webp_lossless = settings.webp_lossless;
                if let Some(q) = settings.webp_quality {
                    opts.encode.webp_quality = q;
                }
                opts.tiff_layers = settings.tiff_layers;
                opts.xmp = if settings.xmp_all {
                    photocraft_io::XmpEmbed::All
                } else {
                    photocraft_io::XmpEmbed::None
                };
                opts.tga_bits = settings.tga_bits;
                opts.image_previews = settings.image_previews;
                opts.psd_maximize_compatibility = settings.psd_maximize_compatibility;
                photocraft_io::export(doc, path, &opts)
                    .map(|r| (r.bytes, r.warnings))
                    .map_err(|e| e.to_string())
            },
        )),
        // Native .pcraft Save uses save_file rather than export. Route it through the same SAF-aware writer.
        save_file: Some(std::sync::Arc::new(
            move |doc: &Document,
                  path: &str,
                  settings: &photocraft_ui_egui::ExportSettings,
                  ctl: &photocraft_ui_egui::jobs_ui::SaveCtl| {
                ctl.progress(0.0, "Encoding");
                let mut opts = photocraft_io::ExportOptions::default();
                if let Some(q) = settings.jpeg_quality {
                    opts.encode.jpeg_quality = q;
                }
                opts.encode.webp_lossless = settings.webp_lossless;
                if let Some(q) = settings.webp_quality {
                    opts.encode.webp_quality = q;
                }
                opts.tiff_layers = settings.tiff_layers;
                opts.xmp = if settings.xmp_all {
                    photocraft_io::XmpEmbed::All
                } else {
                    photocraft_io::XmpEmbed::None
                };
                opts.tga_bits = settings.tga_bits;
                opts.image_previews = settings.image_previews;
                opts.psd_maximize_compatibility = settings.psd_maximize_compatibility;
                let result = photocraft_io::export(doc, path, &opts).map_err(|e| e.to_string())?;
                ctl.commit()?;
                ctl.progress(0.85, "Writing");
                write_mobile(&save_bridge, path, &result.bytes)?;
                ctl.progress(1.0, "");
                Ok(result.warnings)
            },
        )),
        write: Some(Box::new(move |path: &str, bytes: &[u8]| {
            write_mobile(&write_bridge, path, bytes)
        })),
        open_url: Some(Box::new(|url: &str| {
            if egui_winit::open_url::open_url(url) {
                Ok(())
            } else {
                Err("Failed to open URL".to_owned())
            }
        })),
        autosave: Some(Box::new(move |doc: &Arc<Document>, revision: u64, path: Option<&str>| {
            with_store(&s1, |s| s.autosave_checked(doc, revision, path.map(str::to_string)))?
        })),
        autosave_results: Some(Box::new(move || with_store(&s4, RecoveryStore::take_completed).unwrap_or_default())),
        flush_autosaves: Some(Box::new(move || with_store(&s5, RecoveryStore::flush).unwrap_or_default())),
        discard_autosave: Some(Box::new(move |id: u64| {
            let _ = with_store(&s2, |s| s.discard(id));
        })),
        recover: Some(Box::new(move || {
            let Some(dir) = recover_dir.as_ref() else { return Vec::new() };
            photocraft_format::list_recovery(dir)
                .into_iter()
                .map(|e| Recoverable {
                    key: e.info.key.clone(),
                    name: e.info.document_name.clone(),
                    path: e.info.original_path.clone(),
                    load: Box::new(move || photocraft_format::recover(&e).map_err(|e| e.to_string())),
                })
                .collect()
        })),
        adopt_autosave: Some(Box::new(move |id: u64, key: &str| {
            let _ = with_store(&store, |s| s.adopt(id, key));
        })),
        preset_store: presets_dir.map(photocraft_engine::preset_store::open_dir_async),
        ..Services::default()
    }
}

// Keep the JavaVM and the AndroidApp cheap to clone into platform-service closures.
impl AndroidFileBridge {
    fn clone_for_services(&self) -> Self {
        Self {
            app: self.app.clone(),
            vm: self.vm.clone(),
        }
    }
}

/// Reconstruct egui's modifier state on Android.
///
/// winit's Android backend delivers `KeyboardInput` events but never emits `ModifiersChanged`
/// (it discards the `KeyEvent`'s meta state), so egui's modifier state stays empty and
/// `Ctrl`/`Alt` shortcuts are ignored while plain keys continue to work. Physical modifier keys
/// do arrive as `Event::Key` events (`Key::ControlLeft`, `Key::AltLeft`, ...), so we track them
/// and stamp the resulting state onto this frame's events. This mirrors `egui-winit`'s
/// `ModifiersChanged` handling and suppresses the text character that would otherwise be emitted
/// alongside a Ctrl/Command shortcut.
fn apply_android_modifiers(state: &mut egui::Modifiers, raw: &mut egui::RawInput) {
    let before = *state;
    let mut kept: Vec<egui::Event> = Vec::with_capacity(raw.events.len());
    for mut event in raw.events.drain(..) {
        match &mut event {
            egui::Event::ModifiersChanged(m) => {
                state.shift = m.shift;
                state.ctrl = m.ctrl;
                state.alt = m.alt;
                state.mac_cmd = m.mac_cmd;
                state.command = m.command || m.ctrl;
                kept.push(event);
            }
            egui::Event::Key {
                key,
                physical_key,
                pressed,
                modifiers,
                ..
            } => {
                let tracked = physical_key.unwrap_or(*key);
                match tracked {
                    egui::Key::ShiftLeft | egui::Key::ShiftRight => state.shift = *pressed,
                    egui::Key::ControlLeft | egui::Key::ControlRight => state.ctrl = *pressed,
                    egui::Key::AltLeft | egui::Key::AltRight => state.alt = *pressed,
                    _ => {}
                }
                state.mac_cmd = false;
                state.command = state.ctrl;
                if matches!(*key, egui::Key::Backspace | egui::Key::Delete) {
                    *modifiers = egui::Modifiers::default();
                } else {
                    modifiers.shift |= state.shift;
                    modifiers.ctrl |= state.ctrl;
                    modifiers.alt |= state.alt;
                    modifiers.command |= state.command;
                }
                kept.push(event);
            }
            egui::Event::PointerButton { modifiers, .. } => {
                modifiers.shift |= state.shift;
                modifiers.ctrl |= state.ctrl;
                modifiers.alt |= state.alt;
                modifiers.command |= state.command;
                kept.push(event);
            }
            egui::Event::MouseWheel { modifiers, .. } => {
                modifiers.shift |= state.shift;
                modifiers.ctrl |= state.ctrl;
                modifiers.alt |= state.alt;
                modifiers.command |= state.command;
                kept.push(event);
            }
            egui::Event::Text(_) if state.ctrl || state.command || state.mac_cmd => {
                // Suppress text emitted with a modifier chord.
            }
            egui::Event::WindowFocused(false) => {
                *state = egui::Modifiers::default();
                kept.push(event);
            }
            _ => kept.push(event),
        }
    }
    raw.events = kept;
    if *state != before {
        // `RawInput` has no modifier field in this egui version: `InputState.modifiers` is driven
        // purely by this event (plus its own per-event copies), so it must be emitted on change.
        raw.events.push(egui::Event::ModifiersChanged(*state));
    }
}

/// Read the Android system clipboard's text (empty when there is none).
fn android_clipboard_get(app: &AndroidApp) -> String {
    let app = app.clone();
    let vm = unsafe { JavaVM::from_raw(app.vm_as_ptr() as *mut _) };
    let activity_raw = app.activity_as_ptr() as jni::sys::jobject;
    let result = vm.attach_current_thread(|env| -> jni::errors::Result<String> {
        let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
        let service = JObject::from(env.new_string("clipboard")?);
        let manager = env
            .call_method(
                &*activity,
                jni_str!("getSystemService"),
                jni_sig!("(Ljava/lang/String;)Ljava/lang/Object;"),
                &[JValue::Object(&service)],
            )?
            .l()?;
        if manager.is_null() {
            return Ok(String::new());
        }
        let clip = env
            .call_method(
                &manager,
                jni_str!("getPrimaryClip"),
                jni_sig!("()Landroid/content/ClipData;"),
                &[],
            )?
            .l()?;
        if clip.is_null() {
            return Ok(String::new());
        }
        let count = env
            .call_method(&clip, jni_str!("getItemCount"), jni_sig!("()I"), &[])?
            .i()?;
        if count <= 0 {
            return Ok(String::new());
        }
        let item = env
            .call_method(
                &clip,
                jni_str!("getItemAt"),
                jni_sig!("(I)Landroid/content/ClipData$Item;"),
                &[JValue::Int(0)],
            )?
            .l()?;
        if item.is_null() {
            return Ok(String::new());
        }
        let text = env
            .call_method(
                &item,
                jni_str!("getText"),
                jni_sig!("()Ljava/lang/CharSequence;"),
                &[],
            )?
            .l()?;
        let text = if !text.is_null() {
            text
        } else {
            // A URI item (an image or file clip) without text is not document text:
            // coerceToText would hand back its content:// address and Paste would type
            // that. An item that also carries text is text.
            let uri = env
                .call_method(&item, jni_str!("getUri"), jni_sig!("()Landroid/net/Uri;"), &[])?
                .l()?;
            if !uri.is_null() {
                return Ok(String::new());
            }
            env.call_method(
                &item,
                jni_str!("coerceToText"),
                jni_sig!("(Landroid/content/Context;)Ljava/lang/CharSequence;"),
                &[JValue::Object(&*activity)],
            )?
            .l()?
        };
        if text.is_null() {
            return Ok(String::new());
        }
        let text = env
            .call_method(
                &text,
                jni_str!("toString"),
                jni_sig!("()Ljava/lang/String;"),
                &[],
            )?
            .l()?;
        if text.is_null() {
            return Ok(String::new());
        }
        let text = JString::cast_local(env, text)?;
        Ok(text.try_to_string(env)?)
    });
    result.unwrap_or_else(|error| {
        log::error!("Could not read the Android clipboard: {error}");
        String::new()
    })
}

/// Write text to the Android system clipboard (`ClipboardManager`).
fn android_clipboard_set(app: &AndroidApp, text: &str) {
    let app = app.clone();
    let text = text.to_owned();
    let vm = unsafe { JavaVM::from_raw(app.vm_as_ptr() as *mut _) };
    let activity_raw = app.activity_as_ptr() as jni::sys::jobject;
    let result = vm.attach_current_thread(|env| -> jni::errors::Result<()> {
        let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
        let service = JObject::from(env.new_string("clipboard")?);
        let manager = env
            .call_method(
                &*activity,
                jni_str!("getSystemService"),
                jni_sig!("(Ljava/lang/String;)Ljava/lang/Object;"),
                &[JValue::Object(&service)],
            )?
            .l()?;
        if manager.is_null() {
            return Ok(());
        }
        let text_obj = JObject::from(env.new_string(&text)?);
        let label = JObject::from(env.new_string("egui")?);
        let clip = env
            .call_static_method(
                jni_str!("android/content/ClipData"),
                jni_str!("newPlainText"),
                jni_sig!("(Ljava/lang/CharSequence;Ljava/lang/CharSequence;)Landroid/content/ClipData;"),
                &[JValue::Object(&label), JValue::Object(&text_obj)],
            )?
            .l()?;
        if clip.is_null() {
            return Ok(());
        }
        env.call_method(
            &manager,
            jni_str!("setPrimaryClip"),
            jni_sig!("(Landroid/content/ClipData;)V"),
            &[JValue::Object(&clip)],
        )?;
        Ok(())
    });
    if let Err(error) = result {
        log::error!("Could not write the Android clipboard: {error}");
    }
}


#[allow(dead_code)]
/// Diff keyboard text into the edit egui understands.
fn ime_diff(prev: &str, now: &str) -> (usize, String, bool) {
    let common = prev.chars().zip(now.chars()).take_while(|(a, b)| a == b).count();
    let backspaces = prev.chars().count() - common;
    let added: String = now.chars().skip(common).collect();
    let enter = added.contains('\n');
    let insert: String = added.chars().filter(|c| *c != '\n' && *c != '\r').collect();
    (backspaces, insert, enter)
}

#[allow(dead_code)]
fn ime_events(edit: &(usize, String, bool)) -> Vec<egui::Event> {
    let (backspaces, insert, enter) = edit.clone();
    let key = |key| egui::Event::Key {
        key,
        physical_key: None,
        pressed: true,
        repeat: false,
        modifiers: egui::Modifiers::NONE,
    };
    let mut out: Vec<egui::Event> = Vec::with_capacity(backspaces + 2);
    for _ in 0..backspaces {
        out.push(key(egui::Key::Backspace));
    }
    if !insert.is_empty() {
        out.push(egui::Event::Text(insert));
    }
    if enter {
        out.push(key(egui::Key::Enter));
    }
    out
}

struct PhotoCraftAndroidApp {
    inner: PhotocraftApp,
    bridge: AndroidFileBridge,
    picker: Arc<PickerState>,
    ime_text: String,
    ime_stale: Option<String>,
    editing: bool,
    modifiers: egui::Modifiers,
    // Files the system asked us to open are staged by the Activity; this is the shared queue the
    // app's own inbox drains. `intent_warmup` skips the first couple of frames so the app has
    // finished its own start-up, and goes negative (stop polling) if the host has no intent bridge.
    intent_inbox: Inbox,
    intent_warmup: i64,
    // Staged working copies under media/ the app still refers to (see `staged_prune_tick`), and
    // when the one-time orphan sweep of the directory is due.
    staged_seen: Vec<String>,
    staged_sweep_at: Option<std::time::Instant>,
    staged_last: Option<std::time::Instant>,
    persist_last: Option<std::time::Instant>,
    persist_last_input: Option<std::time::Instant>,
    focus_lost_flush: bool,
    system_theme: Option<egui::Theme>,
    _mcp: Option<mcp_http::Endpoint>,
}

/// Read the files the system asked this app to open (an `ACTION_VIEW`/`ACTION_SEND` it is registered
/// for) into the app's import inbox, exactly like a document chosen in the picker. Each staged path
/// is read once; a launcher without the intent host stops the poll after one error.
/// Watch for files the system (or another app's drop) handed the app while it was idle.
///
/// egui runs a frame only when something asks it to, so a file that arrives while the app sits
/// untouched would wait in the Activity's queue until the user happened to touch the screen. The
/// watcher asks the Activity how many files are waiting (without taking any of them) and asks
/// egui for a repaint when there is one, so the file opens on its own. The file itself is still
/// opened on the frame thread, in `drain_incoming`.
fn watch_incoming(bridge: &AndroidFileBridge, ctx: &egui::Context) {
    static WATCHER: std::sync::OnceLock<()> = std::sync::OnceLock::new();
    if WATCHER.set(()).is_err() {
        return;
    }
    let bridge = bridge.clone_for_services();
    let ctx = ctx.clone();
    std::thread::spawn(move || loop {
        std::thread::sleep(std::time::Duration::from_millis(200));
        if !ALIVE.load(std::sync::atomic::Ordering::Relaxed) {
            break;
        }
        match bridge.intent_pending() {
            Ok(pending) if pending > 0 => ctx.request_repaint(),
            Ok(_) => {}
            Err(error) => {
                log::info!("Launcher does not report incoming files: {error}");
                break;
            }
        }
    });
}

fn drain_incoming(bridge: &AndroidFileBridge, inbox: &Inbox, warmup: &mut i64) {
    if *warmup > 0 {
        *warmup -= 1;
        return;
    }
    if *warmup < 0 {
        return;
    }
    for _ in 0..16 {
        match bridge.intent_poll() {
            Ok(Some(path)) => match fs::read(&path) {
                Ok(bytes) => {
                    let name = Path::new(&path)
                        .file_name()
                        .map(|name| name.to_string_lossy().into_owned())
                        .unwrap_or_else(|| "imported-file".to_string());
                    log::info!("Opening the file the system handed the app: {path}");
                    inbox.lock().unwrap_or_else(|e| e.into_inner()).push((name, bytes));
                }
                Err(error) => log::error!("Could not read the incoming file {path}: {error}"),
            },
            Ok(None) => break,
            Err(error) => {
                log::info!("Launcher does not report incoming files: {error}");
                *warmup = -1;
                break;
            }
        }
    }
}

impl PhotoCraftAndroidApp {
    /// The staged copy of a document, if `path` names one: a *direct* child of the app's own
    /// `media/` directory (see PhotoCraftActivity.newStageFile). Anything else on the device is
    /// never touched.
    fn staged_media_file(&self, path: &str) -> Option<PathBuf> {
        let files = self.bridge.files_dir().ok()?;
        let media = files.join("media");
        let file = PathBuf::from(path);
        (file.parent() == Some(media.as_path())).then_some(file)
    }

    /// Delete every staged copy under `media/` that neither the recent list nor an open document
    /// refers to, sparing files written in the last minute (a document may be mid-import). This
    /// clears out copies orphaned before this pruning existed, or by an app killed mid-session.
    fn staged_sweep_orphans(bridge: &AndroidFileBridge, recent: &[String], open: &[String]) {
        let Ok(files) = bridge.files_dir() else { return };
        let media = files.join("media");
        let Ok(entries) = fs::read_dir(&media) else { return };
        for entry in entries.flatten() {
            let path = entry.path();
            if recent.iter().any(|keep| Path::new(keep) == path.as_path())
                || open.iter().any(|keep| Path::new(keep) == path.as_path())
            {
                continue;
            }
            let Ok(meta) = entry.metadata() else { continue };
            if !meta.is_file() {
                continue;
            }
            let fresh = meta
                .modified()
                .ok()
                .and_then(|at| at.elapsed().ok())
                .is_some_and(|age| age < std::time::Duration::from_secs(60));
            if fresh {
                continue;
            }
            let name = path.to_string_lossy().into_owned();
            match fs::remove_file(&path) {
                Ok(()) => log::info!("deleted an orphaned staged copy: {name}"),
                Err(error) => log::warn!("could not delete the staged copy {name}: {error}"),
            }
        }
    }

    /// When an entry leaves the recent-files list (the list is cleared, an entry is removed with
    /// its ×, or it ages out of the capped list) and no open document is showing that file, its
    /// staged copy under `media/` is deleted: the document's original still lives at its SAF
    /// location. The `uri:` mapping in SharedPreferences is deliberately kept, so re-opening the
    /// same document reuses the same path and a later save still reaches the original. A delayed
    /// sweep of the whole directory clears out copies this diff never saw (an older session, or a
    /// crash); it runs once, half a minute after start, to let session restore finish first.
    fn staged_prune_tick(&mut self) {
        let now = std::time::Instant::now();
        if self.staged_last.is_some_and(|last| now.duration_since(last) < std::time::Duration::from_secs(2)) {
            return;
        }
        self.staged_last = Some(now);
        let current: Vec<String> = self.inner.ui.recent_files.to_vec();
        let open: Vec<String> = self
            .inner
            .session
            .documents()
            .iter()
            .filter_map(|doc| doc.path.clone())
            .collect::<Vec<_>>();
        for stale in self
            .staged_seen
            .iter()
            .filter(|path| !current.contains(*path) && !open.contains(*path))
        {
            let Some(file) = self.staged_media_file(stale) else { continue };
            match fs::remove_file(&file) {
                Ok(()) => log::info!("deleted the staged copy of a recent file the app let go: {stale}"),
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
                Err(error) => log::warn!("could not delete the staged copy {stale}: {error}"),
            }
        }
        if self.staged_sweep_at.is_some_and(|at| std::time::Instant::now() >= at) {
            self.staged_sweep_at = None;
            Self::staged_sweep_orphans(&self.bridge, &current, &open);
        }
        self.staged_seen = current;
    }

    fn persist_tick(&mut self) {
        let now = std::time::Instant::now();
        let since_last = self.persist_last.map(|last| now.duration_since(last));
        if since_last.is_some_and(|elapsed| elapsed < std::time::Duration::from_secs(5)) {
            return;
        }
        let active = self
            .persist_last_input
            .is_some_and(|last| now.duration_since(last) < std::time::Duration::from_secs(3));
        if active && since_last.is_none_or(|elapsed| elapsed < std::time::Duration::from_secs(15)) {
            return;
        }
        self.persist_last = Some(now);
        self.inner.session.sync_preset_store();
        if let Some(flush) = self.inner.services.flush_autosaves.as_mut() {
            let _ = flush();
        }
    }

    fn persist_now(&mut self) {
        self.inner.flush_persistence();
        if let Some(flush) = self.inner.services.flush_autosaves.as_mut() {
            let _ = flush();
        }
    }

    /// Poll android-activity's IME text and turn changes into egui events.
    ///
    /// winit opens the soft keyboard for a focused text field but drops GameActivity's text
    /// events, so the shell drains the keyboard's own text state. While a field has focus the
    /// buffer is polled every frame and a change becomes Backspace/Text/Enter events, the same
    /// mechanism the upstream PhotoCraft Android port uses.
    #[allow(dead_code)]
    fn poll_ime(&mut self, ctx: &egui::Context, raw: &mut egui::RawInput) {
        // A focused egui field, or text the app edits on its canvas: the canvas asks for the
        // keyboard through egui's IME output instead of focusing a field.
        let editing = ctx.egui_wants_keyboard_input() || ctx.output(|o| o.ime.is_some());
        if editing != self.editing && !(!editing && !ctx.input(|i| i.focused)) {
            self.editing = editing;
            if editing {
                self.bridge.app.set_ime_editor_info(
                    android_activity::input::InputType::TYPE_CLASS_TEXT
                        | android_activity::input::InputType::TYPE_TEXT_FLAG_MULTI_LINE,
                    android_activity::input::TextInputAction::None,
                    android_activity::input::ImeOptions::IME_FLAG_NO_FULLSCREEN,
                );
                self.bridge.app.set_text_input_state(
                    android_activity::input::TextInputState {
                        text: String::new(),
                        selection: android_activity::input::TextSpan {
                            start: 0,
                            end: 0,
                        },
                        compose_region: None,
                    },
                );
                let old = std::mem::take(&mut self.ime_text);
                self.ime_stale = if old.is_empty() { None } else { Some(old) };
                self.bridge.app.show_soft_input(false);
            } else {
                self.bridge.app.hide_soft_input(false);
            }
        }
        if self.editing {
            // The user tapped in the text again or pressed a key: if Android's back key had
            // dismissed the keyboard, bring it back. Escape is the back key itself.
            let interacted = raw.events.iter().any(|event| match event {
                egui::Event::PointerButton { pressed: true, .. } => true,
                egui::Event::Key { key, pressed: true, .. } => *key != egui::Key::Escape,
                _ => false,
            });
            if interacted {
                self.bridge.app.show_soft_input(false);
            }
            let now = self.bridge.app.text_input_state().text;
            if self.ime_stale.as_ref().is_some_and(|old| *old != now) {
                self.ime_stale = None;
            }
            if now != self.ime_text && self.ime_stale.is_none() {
                let prev = self.ime_text.clone();
                self.ime_text = now.clone();
                for event in ime_events(&ime_diff(&prev, &now)) {
                    raw.events.push(event);
                }
            }
            // GameActivity's text events don't wake the UI: keep a frame coming while typing.
            ctx.request_repaint_after(std::time::Duration::from_millis(16));
        }
    }
}

impl Drop for PhotoCraftAndroidApp {
    fn drop(&mut self) {
        // The Activity is about to go: stop the watcher before the native thread returns.
        ALIVE.store(false, std::sync::atomic::Ordering::Relaxed);
    }
}

impl eframe::App for PhotoCraftAndroidApp {
    fn logic(&mut self, ctx: &egui::Context, frame: &mut eframe::Frame) {
        self.picker.poll(&self.bridge, ctx);
        // Wake the app when a file the system handed us is waiting, then deliver it through the
        // app's own inbox.
        watch_incoming(&self.bridge, ctx);
        drain_incoming(&self.bridge, &self.intent_inbox, &mut self.intent_warmup);
        self.staged_prune_tick();
        self.persist_tick();
        // Sync appearance when system theme changes if set to Auto
        if self.inner.session.prefs().interface.appearance_mode == photocraft_engine::prefs::AppearanceMode::Auto {
            let is_light = egui_winit::system_theme::system_theme() == Some(egui::Theme::Light);
            let target_kind = if is_light {
                photocraft_ui_egui::theme::AppTheme::pro_light()
            } else {
                photocraft_ui_egui::theme::AppTheme::pro()
            };
            if self.inner.ui.theme.is_dark() == is_light {
                self.inner.set_theme(ctx, target_kind);
            }
        }
        self.inner.logic(ctx, frame);
        if self.focus_lost_flush {
            self.focus_lost_flush = false;
            self.persist_now();
        }
        if self.inner.session.has_jobs() || !self.inner.jobs.opens.is_empty() {
            ctx.request_repaint_after(std::time::Duration::from_millis(16));
        }
    }

    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        gpu_fallback::mark_ok();
        system_fonts::install_system_fonts(ui.ctx());
        self.inner.ui(ui, _frame);
        mobile_text_bar::show_text_bar(ui.ctx());
        virtual_trackpad::show(ui.ctx());
    }

    fn raw_input_hook(&mut self, ctx: &egui::Context, raw: &mut egui::RawInput) {
        // Android's egui-winit only fills `RawInput::system_theme`; raise the event egui resolves
        // its System choice from.
        if raw.system_theme.is_some() && raw.system_theme != self.system_theme {
            self.system_theme = raw.system_theme;
            raw.events.extend(raw.system_theme.map(egui::Event::SystemTheme));
        }
        virtual_trackpad::process_raw_input(ctx, raw);
        mobile_text_bar::process_raw_input(ctx, raw);
        touch_gestures::process_taps_only(ctx, raw);
        apply_android_modifiers(&mut self.modifiers, raw);
        photocraft_ui_egui::topbar_modifiers::apply_to_raw_input(&self.modifiers, raw);
        // The Shift/Ctrl/Alt buttons stand in for the soft keyboard: with a hardware
        // keyboard attached they are in the way.
        photocraft_ui_egui::topbar_modifiers::set_hardware_keyboard_connected(
            android_activity::hardware_keyboard_connected(),
        );
        if raw.events.iter().any(|event| {
            matches!(
                event,
                egui::Event::Key { pressed: true, .. }
                    | egui::Event::Text(_)
                    | egui::Event::Ime(_)
                    | egui::Event::PointerMoved(_)
                    | egui::Event::Touch { .. }
            )
        }) {
            self.persist_last_input = Some(std::time::Instant::now());
        }
        if raw.events.iter().any(|event| matches!(event, egui::Event::WindowFocused(false))) {
            photocraft_ui_egui::prefs_ui::autosave_now(&mut self.inner);
            self.focus_lost_flush = true;
            self.persist_now();
        }
        self.inner.raw_input_hook(ctx, raw);
    }

    fn on_exit(&mut self) {
        self.persist_now();
        self.inner.on_exit();
    }
}

/// Screen below 600 dpi (phones) applies the scale; denser screens stay at Auto.
#[cfg(target_os = "android")]
fn device_is_high_density(app: &AndroidApp) -> Option<bool> {
    // SAFETY: AndroidApp owns the live VM pointer for the lifetime of the activity.
    let jvm = unsafe { JavaVM::from_raw(app.vm_as_ptr() as *mut _) };
    let activity_raw = app.activity_as_ptr() as jni::sys::jobject;
    let result = jvm.attach_current_thread(|env| -> jni::errors::Result<bool> {
        let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
        Ok(env
            .call_method(&*activity, jni_str!("isHighDensityDevice"), jni_sig!("()Z"), &[])?
            .z()?)
    });
    match result {
        Ok(is_dense) => Some(is_dense),
        Err(error) => {
            log::warn!("Could not determine the screen density: {error}");
            None
        }
    }
}

/// Whether the high-density UI scale should be applied to this launch, and the sidecar that
/// remembers that it was.
///
/// The scale belongs to the *device*, but `preferences.json` belongs to the *user*: it is written on
/// the first launch and never revisited, so a screen that later stops being high-density (a
/// foldable, an external display, a display-size change) kept the old scale. The choice is
/// remembered in its own sidecar (`device_class`), so "first launch" means "the scale has not been
/// set for this device yet" and a user who changes the scale by hand keeps it: the sidecar already
/// says it was applied, so nothing is re-applied.
#[cfg(target_os = "android")]
fn device_scale_pending(dir: &Path) -> bool {
    // Check only: the marker is written after the bootstrapped scale has been saved, so a
    // launch that dies in between retries the bootstrap instead of losing the scale forever.
    !fs::read_to_string(dir.join("device_class")).ok().is_some_and(|saved| saved.trim() == "scaled")
}

#[cfg(target_os = "android")]
fn mark_device_scaled(dir: &Path) {
    let path = dir.join("device_class");
    let temporary = path.with_extension("tmp");
    if let Err(error) = fs::create_dir_all(dir).and_then(|()| fs::write(&temporary, b"scaled")).and_then(|()| fs::rename(&temporary, &path)) {
        log::warn!("settings: {}: {error}", path.display());
    }
}

#[cfg(target_os = "android")]
#[unsafe(no_mangle)]
fn android_main(android_app: AndroidApp) {
    #[allow(unused_unsafe)]
    unsafe {
        std::env::set_var("RUST_BACKTRACE", "1");
        if let Some(path) = android_app.internal_data_path().or_else(|| android_app.external_data_path()) {
            let tmp = path.join("tmp");
            let _ = std::fs::create_dir_all(&tmp);
            std::env::set_var("TMPDIR", &tmp);
        }
    }
    android_logger::init_once(
        android_logger::Config::default()
            .with_max_level(log::LevelFilter::Info)
            .with_tag("com.artcraft.photocraft"),
    );
    log::info!("{ANDROID_SHELL_MARKER} ready; ARTCRAFT_ANDROID_NATIVE_IME_V1");
    egui_winit::android_activity::set_activity(android_app.activity_as_ptr());
    egui_winit::android_activity::set_vm(android_app.vm_as_ptr());
    let gpu_state_dir = android_app.internal_data_path().or_else(|| android_app.external_data_path()).unwrap_or_else(|| std::path::PathBuf::from("."));
    let bridge = match AndroidFileBridge::new(android_app.clone()) {
        Ok(bridge) => bridge,
        Err(error) => {
            log::error!("PhotoCraft Android startup failed: {error}");
            return;
        }
    };
    let files_dir = match bridge.files_dir() {
        Ok(path) => path,
        Err(error) => {
            log::error!("Could not locate PhotoCraft app-private storage: {error}");
            return;
        }
    };
    fn migrate_dir_if_missing(src: &std::path::Path, dst: &std::path::Path) {
        if src == dst || !src.is_dir() {
            return;
        }
        let Ok(entries) = fs::read_dir(src) else { return };
        for entry in entries.flatten() {
            let from = entry.path();
            let name = entry.file_name();
            if name.to_string_lossy().ends_with(".lock") {
                continue;
            }
            let to = dst.join(&name);
            if from.is_dir() {
                let _ = fs::create_dir_all(&to);
                migrate_dir_if_missing(&from, &to);
            } else if !to.exists() {
                if let Some(parent) = to.parent() {
                    let _ = fs::create_dir_all(parent);
                }
                let _ = fs::copy(&from, &to);
            }
        }
    }
    let internal_dir = android_app.internal_data_path().unwrap_or_else(|| files_dir.clone());
    let config = internal_dir.join("config");
    let cache = internal_dir.join("cache");
    let state = internal_dir.join("state");
    let prefs_dir = internal_dir.join("PhotoCraft");
    let _ = fs::create_dir_all(&config);
    let _ = fs::create_dir_all(&cache);
    let _ = fs::create_dir_all(&state);
    let _ = fs::create_dir_all(&prefs_dir);
    migrate_dir_if_missing(&files_dir.join("config"), &config);
    migrate_dir_if_missing(&files_dir.join("PhotoCraft"), &prefs_dir);
    unsafe {
        std::env::set_var("XDG_DATA_HOME", &files_dir);
        std::env::set_var("XDG_CONFIG_HOME", &config);
        std::env::set_var("XDG_CACHE_HOME", &cache);
        std::env::set_var("XDG_STATE_HOME", &state);
    }
    // Runs after `files_dir` env setup so `HOME` and `XDG_DATA_HOME` stay pointed at internal
    // storage (which supports symlinks into `/system/fonts` and `/storage/emulated/0/Fonts`).
    system_fonts::install_font_env(&android_app);
    let prefs_path = prefs_dir.join("preferences.json");
    if let Some(parent) = prefs_path.parent() {
        if let Err(error) = fs::create_dir_all(parent) {
            log::error!("Could not create preferences directory: {error}");
        }
    }
    let picker = Arc::new(PickerState::default());
    let intent_inbox: Inbox = Arc::new(Mutex::new(Vec::new()));
    let mut options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_title("PhotoCraft")
            .with_drag_and_drop(true),
        renderer: eframe::Renderer::Wgpu,
        android_app: Some(android_app),
        persistence_path: prefs_path.parent().map(|dir| dir.join("ui.ron")),
        ..Default::default()
    };
    // The adapter's real texture and buffer limits, so large documents stay on the GPU canvas;
    // Vulkan with a GLES fallback, the same setup the desktop app and the official-suite
    // generated launchers use.
    options.wgpu_options.surface.desired_maximum_frame_latency = Some(1);
    photocraft_ui_egui::gpu_canvas::use_adapter_limits(&mut options.wgpu_options.wgpu_setup);
    let gpu_guard = gpu_fallback::configure_wgpu_vulkan(&mut options, &gpu_state_dir);
    if let eframe::egui_wgpu::WgpuSetup::CreateNew(create) = &mut options.wgpu_options.wgpu_setup {
        create.instance_descriptor.flags = eframe::wgpu::InstanceFlags::empty();
        create.power_preference = eframe::wgpu::PowerPreference::HighPerformance;
    }
    let app_bridge = bridge.clone_for_services();
    let app_picker = picker.clone();
    let app_intent_inbox = intent_inbox.clone();
    let result = eframe::run_native(
        "PhotoCraft",
        options,
        Box::new(move |cc| {
            let initial_theme = if egui_winit::system_theme::system_theme() == Some(egui::Theme::Light) {
                photocraft_ui_egui::theme::AppTheme::pro_light()
            } else {
                photocraft_ui_egui::theme::AppTheme::pro()
            };
            PhotocraftApp::setup_context(&cc.egui_ctx, initial_theme);
            // The desktop main warms the installed-font scan off the UI thread at start-up.
            // Without this the Type tool's first font picker paid for the scan and its scrolling
            // stuttered/hung on Android (#283).
            photocraft_ui_egui::type_tool::warm_fonts();
            // The app must run on eframe's context: `new` would give it a context of its own, and
            // every `app.ctx()` read (the tool host's gesture, pointer and frame services) would
            // then see an empty context — the Type tool lost its press on release, and with it no
            // text was ever created on touch. The desktop app builds itself the same way.
            let mut app = PhotocraftApp::with_context(
                cc.egui_ctx.clone(),
                Session::new(),
                services(
                    app_bridge.clone_for_services(),
                    app_picker.clone(),
                    prefs_path.clone(),
                    app_intent_inbox.clone(),
                ),
            );
            app.background_jobs = true;
            let control_rx = match std::net::TcpListener::bind("127.0.0.1:0") {
                Ok(listener) => {
                    let addr = listener.local_addr().map(|a| a.to_string()).unwrap_or_else(|_| "127.0.0.1:0".to_string());
                    let token = generate_control_token();
                    let rx = control_server::start(listener, token.clone(), cc.egui_ctx.clone());
                    let _ = CONTROL_INFO.set((addr, token));
                    Some(rx)
                }
                Err(e) => {
                    log::warn!("Could not bind PhotoCraft control server: {e}");
                    None
                }
            };
            if let Some(rx) = control_rx {
                app = app.with_control(rx);
            }
            // A high-density screen gets the app's 150 % UI scale; every other screen keeps its own
            // default, Auto. Applied once (`device_scale_first_time`), which covers a first launch
            // and an upgrade from a build without this bootstrap; a user who sets the scale by hand
            // keeps it, since the sidecar already says it was applied. The app saves it through
            // `save_prefs` on its normal schedule.
            let class_dir = prefs_path.parent().unwrap_or_else(|| Path::new("."));
            if device_is_high_density(&app_bridge.app) == Some(true) && device_scale_pending(class_dir) {
                let _ = app.session.execute("prefs.set", serde_json::json!({"values": {"interface.uiScale": "150"}}));
                app.flush_persistence();
                mark_device_scaled(class_dir);
            }
            // Hand the canvas the live render state when the device is a real GPU, and record the
            // adapter for Help › System Info either way — without this the canvas stays on the CPU
            // compositor and System Info reports no adapter ("unknown").
            if let Some(rs) = cc.wgpu_render_state.clone() {
                let info = rs.adapter.get_info();
                log::info!("wgpu adapter: {} ({:?})", info.name, info.backend);
                app.perf.gpu_info.set_adapter(&info);
                if info.device_type != eframe::wgpu::DeviceType::Cpu && !gpu_fallback::is_powervr_adapter(&info) {
                    app.perf.gpu_info.canvas = "gpu".into();
                    app.set_wgpu(rs);
                    app.start_compositor(&cc.egui_ctx);
                } else {
                    if gpu_fallback::is_powervr_adapter(&info) {
                        log::warn!("PowerVR GPU detected ({}); using CPU canvas fallback", info.name);
                        app.perf.gpu_info.canvas = "cpu".into();
                        app.perf.gpu_info.fallback = Some(format!("PowerVR GLES canvas fallback ({})", info.name));
                    }
                    app.watch_window_device(&rs.device);
                }
            }
            let data_dir = app_bridge
                .app
                .external_data_path()
                .map(|p| std::path::PathBuf::from(p.to_string_lossy().replace("/Android/data/", "/Android/media/")))
                .or_else(|| app_bridge.app.internal_data_path());
            virtual_trackpad::init(data_dir.clone());
            let _mcp = mcp_http::start_mcp_service(
                "PhotoCraft".to_string(),
                "0.21.0".to_string(),
                Arc::new(|| ALIVE.load(Ordering::Relaxed)),
                data_dir,
            );
            let app_clip = app_bridge.app.clone();
            mobile_text_bar::set_clipboard_getter(move || android_clipboard_get(&app_clip));
            let app_clip_set = app_bridge.app.clone();
            mobile_text_bar::set_clipboard_setter(move |text| android_clipboard_set(&app_clip_set, text));
            Ok(Box::new(PhotoCraftAndroidApp {
                inner: *app,
                bridge: app_bridge.clone_for_services(),
                picker: app_picker.clone(),
                ime_text: String::new(),
                ime_stale: None,
                editing: false,
                modifiers: egui::Modifiers::default(),
                intent_inbox: app_intent_inbox.clone(),
                intent_warmup: 2,
                staged_seen: Vec::new(),
                staged_sweep_at: Some(std::time::Instant::now() + std::time::Duration::from_secs(30)),
                staged_last: None,
                persist_last: None,
                persist_last_input: None,
                focus_lost_flush: false,
                system_theme: egui_winit::system_theme::system_theme(),
                _mcp,
            }))
        }),
    );
    if let Err(error) = result {
        log::error!("PhotoCraft Android exited with an error: {error}");
        gpu_guard.record_error();
    }
}

/// Generate a fresh 256-bit random hex token for authenticating local control server IPC.
fn generate_control_token() -> String {
    let mut bytes = [0u8; 32];
    let mut filled = false;
    if let Ok(mut f) = std::fs::File::open("/dev/urandom") {
        use std::io::Read;
        if f.read_exact(&mut bytes).is_ok() {
            filled = true;
        }
    }
    if !filled {
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(12345);
        let pid = std::process::id() as u128;
        let mut seed = now ^ (pid << 64);
        for byte in &mut bytes {
            seed = seed.wrapping_mul(6364136223846793005).wrapping_add(1);
            *byte = (seed >> 56) as u8;
        }
    }
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut out = String::with_capacity(64);
    for &b in &bytes {
        out.push(HEX[(b >> 4) as usize] as char);
        out.push(HEX[(b & 0x0f) as usize] as char);
    }
    out
}


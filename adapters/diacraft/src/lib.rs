//! Builder-owned Android shell for DiaCraft.
//!
//! ARTCRAFT_DIACRAFT_SAF_BRIDGE_V1

use android_activity::AndroidApp;
use diacraft_engine::build_info::BuildInfo;
use diacraft_engine::measure;
use diacraft_engine::prefs::{DesktopStore, MyShapesStore, RecentStore};
use diacraft_ui_egui::prefs_host::{Profile, WindowPrefs};
use diacraft_ui_egui::{
    DataPickers, DiacraftApp, DocumentOpens, Duplex, ExportPicker, FilePicker, PrintCancel, PrintJob, PrintService,
    PrinterInfo, SavePicker, SaveRequest, SystemBin,
};
use eframe::App as _;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Arc;

mod gpu_fallback;
mod mobile_text_bar;
mod saf;
mod system_fonts;

const SAF_BRIDGE_MARKER: &str = "ARTCRAFT_DIACRAFT_SAF_BRIDGE_V1";
const ANDROID_SHELL_MARKER: &str = "ARTCRAFT_DIACRAFT_ANDROID_SHELL_V1";

static ALIVE: AtomicBool = AtomicBool::new(true);

fn migrate_dir_contents(src: &Path, dst: &Path) {
    if !src.is_dir() {
        return;
    }
    let _ = std::fs::create_dir_all(dst);
    if let Ok(entries) = std::fs::read_dir(src) {
        for entry in entries.flatten() {
            let src_path = entry.path();
            let file_name = entry.file_name();
            let dst_path = dst.join(file_name);
            if src_path.is_dir() {
                migrate_dir_contents(&src_path, &dst_path);
                let _ = std::fs::remove_dir(&src_path);
            } else if src_path.is_file() {
                if std::fs::rename(&src_path, &dst_path).is_err() {
                    if std::fs::copy(&src_path, &dst_path).is_ok() {
                        let _ = std::fs::remove_file(&src_path);
                    }
                }
            }
        }
    }
    let _ = std::fs::remove_dir(src);
}

fn resolve_media_dir(app: &AndroidApp) -> Option<PathBuf> {
    if let Some(path) = app.external_data_path() {
        let s = path.to_string_lossy();
        if s.contains("/Android/data/") {
            let replaced = s.replace("/Android/data/", "/Android/media/");
            let media_path = PathBuf::from(replaced);
            let _ = std::fs::create_dir_all(&media_path);
            if path.exists() && path != media_path {
                migrate_dir_contents(&path, &media_path);
            }
            return Some(media_path);
        }
        return Some(path);
    }
    app.internal_data_path()
}

#[allow(unused_unsafe)]
fn install_persist_env(app: &AndroidApp) -> Option<PathBuf> {
    let base = resolve_media_dir(app)?;
    let config = base.join("config");
    let cache = base.join("cache");
    let state = base.join("state");
    let _ = std::fs::create_dir_all(&config);
    let _ = std::fs::create_dir_all(&cache);
    let _ = std::fs::create_dir_all(&state);
    unsafe {
        std::env::set_var("XDG_CONFIG_HOME", &config);
        std::env::set_var("XDG_CACHE_HOME", &cache);
        std::env::set_var("XDG_STATE_HOME", &state);
        std::env::set_var("XDG_DATA_HOME", &base);
    }
    log::info!("DiaCraft Android app data: {}", base.display());
    Some(base)
}

fn ensure_screen_rect(app: &AndroidApp, ctx: &egui::Context, raw: &mut egui::RawInput) {
    const UNSET: f32 = 4096.0;
    let usable = raw
        .screen_rect
        .is_some_and(|r| r.width() > 0.0 && r.height() > 0.0 && r.width() < UNSET && r.height() < UNSET);
    if usable {
        return;
    }
    let (width, height) = if let Some(window) = app.native_window() {
        let (w, h) = (window.width(), window.height());
        if w > 0 && h > 0 {
            (w as f32, h as f32)
        } else {
            (1920.0, 1200.0)
        }
    } else {
        (1920.0, 1200.0)
    };
    let ppp = ctx.pixels_per_point().max(0.1);
    raw.screen_rect = Some(egui::Rect::from_min_size(
        egui::Pos2::ZERO,
        egui::vec2(width / ppp, height / ppp),
    ));
}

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
            egui::Event::Text(_) if state.ctrl || state.command || state.mac_cmd => {}
            egui::Event::WindowFocused(false) => {
                *state = egui::Modifiers::default();
                kept.push(event);
            }
            _ => kept.push(event),
        }
    }
    raw.events = kept;
    if *state != before {
        raw.events.push(egui::Event::ModifiersChanged(*state));
    }
}

#[derive(Default)]
struct SafState {
    next_id: AtomicU64,
    mirror: saf::SaveMirror,
}

impl SafState {
    fn next_id(&self) -> u64 {
        self.next_id.fetch_add(1, Ordering::Relaxed).wrapping_add(1)
    }
}

fn install_saf_launcher(bridge: saf::Bridge, state: Arc<SafState>) {
    // DiaCraft opens every chooser on its own worker thread while the frame loop
    // keeps pumping Android lifecycle events. The worker blocking pickers must not
    // toggle the main-thread non-blocking callback mode.
    rfd::artcraft_saf::install_blocking(Arc::new(move |kind| {
        let id = state.next_id();
        let answer = match kind {
            rfd::artcraft_saf::Kind::Open { .. } => {
                bridge.pick_blocking_worker(id, None, saf::PICK_TIMEOUT)
            }
            rfd::artcraft_saf::Kind::Save(name) => {
                bridge.pick_blocking_worker(id, Some(&name), saf::PICK_TIMEOUT)
            }
            rfd::artcraft_saf::Kind::Folder => {
                bridge.pick_folder_blocking_worker(id, saf::PICK_TIMEOUT)
            }
        };
        match answer {
            Ok(saf::PickAnswer::Paths(paths)) => {
                for path in &paths {
                    state.mirror.track(id, path);
                }
                Some(paths.into_iter().map(PathBuf::from).collect())
            }
            Ok(saf::PickAnswer::Cancelled) => None,
            Err(error) => {
                log::error!("DiaCraft Android file picker: {error}");
                None
            }
        }
    }));
}

// ---------------------------------------------------------------------------
// Native choosers. These match apps/diacraft/src/dialogs.rs, but rfd is routed
// through the Android Storage Access Framework by the bridge above.
// ---------------------------------------------------------------------------

const LINK_FILE_TITLE: &str = "Link to File";
const EXPORT_TITLE: &str = "Export";

const EXPORT_FILTERS: [(&str, &[&str]); 11] = [
    ("PNG image (.png)", &["png"]),
    ("SVG drawing (.svg)", &["svg"]),
    ("PDF document (.pdf)", &["pdf"]),
    ("Web page (.html)", &["html", "htm"]),
    ("Presentation (.pptx)", &["pptx"]),
    ("draw.io diagram (.drawio)", &["drawio"]),
    ("draw.io diagram in an SVG image (.drawio.svg)", &["drawio.svg"]),
    ("draw.io diagram in a PNG image (.drawio.png)", &["drawio.png"]),
    (diacraft_engine::file::ExcalidrawExport::Scene.label(), &["excalidraw"]),
    (diacraft_engine::file::ExcalidrawExport::Png.label(), &["excalidraw.png"]),
    (diacraft_engine::file::ExcalidrawExport::Svg.label(), &["excalidraw.svg"]),
];

fn open_filters() -> [(&'static str, &'static [&'static str]); 13] {
    std::array::from_fn(|at| {
        diacraft_ui_egui::kinds::OPEN_GROUPS
            .get(at)
            .copied()
            .unwrap_or(("All files", &["*"]))
    })
}

fn open_picker() -> FilePicker {
    drawing_picker("Open a drawing")
}

fn compare_picker() -> FilePicker {
    drawing_picker("Choose the drawing to compare it with")
}

fn drawing_picker(title: &'static str) -> FilePicker {
    Arc::new(move || {
        let mut dialog = rfd::FileDialog::new().set_title(title);
        for (label, extensions) in open_filters() {
            dialog = dialog.add_filter(label, extensions);
        }
        dialog.pick_file()
    })
}

fn compare_results_picker() -> ExportPicker {
    csv_save_picker("Save the changes as a CSV file")
}

fn stencil_picker() -> FilePicker {
    Arc::new(|| {
        rfd::FileDialog::new()
            .set_title("Open a stencil")
            .add_filter("Stencils", &diacraft_ui_egui::kinds::STENCIL_EXTENSIONS)
            .add_filter("All files", &["*"])
            .pick_file()
    })
}

fn picture_picker() -> FilePicker {
    Arc::new(|| {
        rfd::FileDialog::new()
            .set_title("Insert a picture")
            .add_filter("Pictures", &diacraft_ui_egui::kinds::PICTURE_EXTENSIONS)
            .add_filter("All files", &["*"])
            .pick_file()
    })
}

fn dictionary_picker() -> FilePicker {
    Arc::new(|| {
        rfd::FileDialog::new()
            .set_title("Add a dictionary")
            .add_filter("Dictionaries", &diacraft_ui_egui::kinds::DICTIONARY_EXTENSIONS_DESKTOP)
            .add_filter("All files", &["*"])
            .pick_file()
    })
}

fn link_file_picker() -> FilePicker {
    Arc::new(|| rfd::FileDialog::new().set_title(LINK_FILE_TITLE).pick_file())
}

fn employee_picker() -> FilePicker {
    Arc::new(|| {
        rfd::FileDialog::new()
            .set_title("Import employee data")
            .add_filter("Employee tables", &diacraft_ui_egui::kinds::EMPLOYEE_TABLE_EXTENSIONS)
            .pick_file()
    })
}

fn data_pickers() -> DataPickers {
    DataPickers {
        workbook: data_picker(
            "Choose a workbook",
            "Excel workbooks (.xlsx, .xlsm)",
            &diacraft_ui_egui::kinds::DATA_WORKBOOK_EXTENSIONS,
        ),
        text: data_picker(
            "Choose a text file",
            "Text files (.csv, .tsv, .txt)",
            &diacraft_ui_egui::kinds::DATA_TEXT_EXTENSIONS,
        ),
        any: data_picker(
            "Choose the file to import",
            "Workbooks and text files",
            &diacraft_ui_egui::kinds::DATA_FILE_EXTENSIONS,
        ),
    }
}

fn data_picker(
    title: &'static str,
    kinds: &'static str,
    extensions: &'static [&'static str],
) -> FilePicker {
    Arc::new(move || {
        rfd::FileDialog::new()
            .set_title(title)
            .add_filter(kinds, extensions)
            .add_filter("All files", &["*"])
            .pick_file()
    })
}

fn filter_extensions<'a>(suggested: &str, extension: &'a str) -> Vec<&'a str> {
    match extension.rsplit_once('.') {
        Some((_, last)) if suggested.to_ascii_lowercase().ends_with(&format!(".{extension}")) => {
            vec![extension, last]
        }
        _ => vec![extension],
    }
}

fn save_picker() -> SavePicker {
    Arc::new(|request: SaveRequest| {
        let mut dialog = rfd::FileDialog::new()
            .set_title("Save the drawing")
            .set_file_name(request.name.as_str());
        if let Some(directory) = &request.directory {
            dialog = dialog.set_directory(directory);
        }
        for kind in &request.kinds {
            dialog = dialog.add_filter(kind.label, &filter_extensions(&request.name, kind.extension));
        }
        dialog.save_file()
    })
}

fn export_picker() -> ExportPicker {
    Arc::new(|suggestion: String| {
        let mut dialog = rfd::FileDialog::new()
            .set_title(EXPORT_TITLE)
            .set_file_name(suggestion);
        for (label, extensions) in EXPORT_FILTERS {
            dialog = dialog.add_filter(label, extensions);
        }
        dialog.save_file()
    })
}

fn csv_picker() -> ExportPicker {
    csv_save_picker("Save report as")
}

fn csv_save_picker(title: &'static str) -> ExportPicker {
    Arc::new(move |suggestion: String| {
        rfd::FileDialog::new()
            .set_title(title)
            .set_file_name(suggestion)
            .add_filter("CSV file (.csv)", &["csv"])
            .save_file()
    })
}

fn print_pdf_picker() -> ExportPicker {
    Arc::new(|suggestion: String| {
        rfd::FileDialog::new()
            .set_title("Save what would be printed as a PDF")
            .set_file_name(suggestion)
            .add_filter("PDF document (.pdf)", &["pdf"])
            .save_file()
    })
}

// ---------------------------------------------------------------------------
// Android printing and trash.
// ---------------------------------------------------------------------------

struct AndroidPrint {
    bridge: saf::Bridge,
}

impl PrintService for AndroidPrint {
    fn printers(&self) -> Vec<PrinterInfo> {
        vec![PrinterInfo {
            name: "Android Print".to_owned(),
            label: "Android print system".to_owned(),
            default: true,
        }]
    }

    fn submit(&self, pdf: &[u8], job: &PrintJob, _cancel: &PrintCancel) -> Result<String, String> {
        let duplex = match job.duplex {
            Duplex::PrinterDefault => "default",
            Duplex::OneSided => "off",
            Duplex::LongEdge => "long_edge",
            Duplex::ShortEdge => "short_edge",
        };
        let options = serde_json::json!({
            "grayscale": job.grayscale,
            "duplex": duplex,
            "copies": job.copies,
            "collate": job.collate,
        })
        .to_string();
        match self
            .bridge
            .print_document_with_options(&job.title, pdf, &options)
        {
            Ok(answer) if answer == "OK" => Ok("queued with Android print".to_owned()),
            Ok(answer) => {
                let message = answer
                    .strip_prefix("ERROR:")
                    .map(str::trim)
                    .filter(|s| !s.is_empty())
                    .unwrap_or(answer.trim())
                    .to_owned();
                Err(if message.is_empty() {
                    "the Android print service refused the job".to_owned()
                } else {
                    message
                })
            }
            Err(error) => Err(error),
        }
    }
}

/// App-private bin for Delete file on a recent drawing. Files are moved here, never
/// permanently deleted. Recoverable by a file manager with access to the app's media folder.
struct AndroidBin {
    dir: PathBuf,
}

impl AndroidBin {
    fn new(dir: PathBuf) -> Self {
        Self { dir }
    }

    fn move_into_bin(&self, path: &Path) -> Result<(), String> {
        let meta = std::fs::symlink_metadata(path).map_err(|e| e.to_string())?;
        if !meta.is_file() {
            return Err("it is not a plain file".to_owned());
        }
        std::fs::create_dir_all(&self.dir).map_err(|e| e.to_string())?;
        let name = path
            .file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_else(|| "deleted".to_owned());
        let stamp = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or_default();
        let target = self.dir.join(format!("{stamp}-{name}"));
        if std::fs::rename(path, &target).is_ok() {
            return Ok(());
        }
        std::fs::copy(path, &target).map_err(|e| e.to_string())?;
        std::fs::remove_file(path).map_err(|e| e.to_string())?;
        Ok(())
    }
}

impl SystemBin for AndroidBin {
    fn name(&self) -> &str {
        "DiaCraft Trash"
    }

    fn take(
        &self,
        path: &Path,
        _copied: &dyn Fn(&Path),
    ) -> Result<diacraft_ui_egui::system_bin::Taken, String> {
        self.move_into_bin(path)?;
        Ok(diacraft_ui_egui::system_bin::Taken::InBin)
    }
}

// ---------------------------------------------------------------------------
// Incoming VIEW/SEND intents and drag-and-drop.
// ---------------------------------------------------------------------------

fn watch_incoming(bridge: saf::Bridge, state: Arc<SafState>, opens: DocumentOpens) {
    static WATCHER: std::sync::OnceLock<()> = std::sync::OnceLock::new();
    if WATCHER.set(()).is_err() {
        return;
    }
    std::thread::Builder::new()
        .name("diacraft-intents".to_owned())
        .spawn(move || loop {
            std::thread::sleep(std::time::Duration::from_millis(200));
            if !ALIVE.load(Ordering::Relaxed) {
                break;
            }
            match bridge.intent_pending() {
                Ok(0) => {}
                Ok(_) => {
                    for _ in 0..16 {
                        match bridge.intent_poll() {
                            Ok(Some(path)) => {
                                log::info!("DiaCraft incoming file: {path}");
                                state.mirror.track(0, &path);
                                opens.push(Path::new(&path));
                            }
                            Ok(None) => break,
                            Err(error) => {
                                log::warn!("DiaCraft incoming file poll stopped: {error}");
                                return;
                            }
                        }
                    }
                }
                Err(_) => return,
            }
        })
        .ok();
}

// ---------------------------------------------------------------------------
// The eframe App wrapper.
// ---------------------------------------------------------------------------

struct DiaCraftAndroidApp {
    app: AndroidApp,
    bridge: saf::Bridge,
    state: Arc<SafState>,
    modifiers: egui::Modifiers,
    inner: DiacraftApp,
}

impl Drop for DiaCraftAndroidApp {
    fn drop(&mut self) {
        ALIVE.store(false, Ordering::Relaxed);
    }
}

impl eframe::App for DiaCraftAndroidApp {
    fn logic(&mut self, ctx: &egui::Context, frame: &mut eframe::Frame) {
        if self.state.mirror.sync(&self.bridge) {
            ctx.request_repaint_after(std::time::Duration::from_millis(220));
        }
        self.inner.logic(ctx, frame);
    }

    fn raw_input_hook(&mut self, ctx: &egui::Context, raw_input: &mut egui::RawInput) {
        ensure_screen_rect(&self.app, ctx, raw_input);
        apply_android_modifiers(&mut self.modifiers, raw_input);
        mobile_text_bar::process_raw_input(ctx, raw_input);
        self.inner.raw_input_hook(ctx, raw_input);
    }

    fn ui(&mut self, ui: &mut egui::Ui, frame: &mut eframe::Frame) {
        gpu_fallback::mark_ok();
        system_fonts::install_system_fonts(ui.ctx());
        self.inner.ui(ui, frame);
        mobile_text_bar::show_text_bar(ui.ctx());
    }

    fn on_exit(&mut self) {
        self.state.mirror.flush(&self.bridge);
        self.inner.on_exit();
    }
}

fn device_is_high_density(app: &AndroidApp) -> Option<bool> {
    use jni::{JavaVM, jni_sig, jni_str, objects::JObject};
    let jvm = unsafe { JavaVM::from_raw(app.vm_as_ptr() as *mut _) };
    let activity_raw = app.activity_as_ptr() as jni::sys::jobject;
    let result = jvm.attach_current_thread(|env| -> jni::errors::Result<bool> {
        let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
        Ok(env
            .call_method(
                &*activity,
                jni_str!("isHighDensityDevice"),
                jni_sig!("()Z"),
                &[],
            )?
            .z()?)
    });
    match result {
        Ok(is_dense) => Some(is_dense),
        Err(error) => {
            log::warn!("Could not determine screen density: {error}");
            None
        }
    }
}

#[cfg(target_os = "android")]
#[unsafe(no_mangle)]
fn android_main(android_app: AndroidApp) {
    #[allow(unused_unsafe)]
    unsafe {
        std::env::set_var("RUST_BACKTRACE", "1");
        if let Some(path) = android_app
            .internal_data_path()
            .or_else(|| android_app.external_data_path())
        {
            let tmp = path.join("tmp");
            let _ = std::fs::create_dir_all(&tmp);
            std::env::set_var("TMPDIR", &tmp);
        }
    }
    std::panic::set_hook(Box::new(|info| {
        log::error!("DiaCraft panic: {info}");
    }));

    android_logger::init_once(
        android_logger::Config::default()
            .with_max_level(log::LevelFilter::Info)
            .with_tag("com.anything.diacraft"),
    );
    log::info!("{SAF_BRIDGE_MARKER} ready ({ANDROID_SHELL_MARKER})");

    egui_winit::android_activity::set_activity(android_app.activity_as_ptr());
    egui_winit::android_activity::set_vm(android_app.vm_as_ptr());
    let base = install_persist_env(&android_app);
    system_fonts::install_font_env(&android_app);

    let gpu_state_dir = android_app
        .internal_data_path()
        .or_else(|| android_app.external_data_path())
        .unwrap_or_else(|| PathBuf::from("."));

    let bridge = saf::Bridge::new(&android_app);
    bridge.request_storage_permission();
    let state = Arc::new(SafState::default());
    install_saf_launcher(bridge.clone_ref(), Arc::clone(&state));

    let opens = DocumentOpens::default();
    watch_incoming(bridge.clone_ref(), Arc::clone(&state), opens.clone());

    // Start reading the device / craft fonts on a worker thread before the first
    // frame, exactly as the desktop startup does.
    let fonts = measure::scan_fonts_with(diacraft_fonts::FontDb::system_and_bundled);
    let build = BuildInfo::new(env!("CARGO_PKG_VERSION"), "2026");

    let mut native = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_title("DiaCraft")
            .with_drag_and_drop(true),
        renderer: eframe::Renderer::Wgpu,
        android_app: Some(android_app.clone()),
        ..Default::default()
    };
    native.wgpu_options.surface.desired_maximum_frame_latency = Some(2);
    let gpu_guard = gpu_fallback::configure_wgpu(&mut native, &gpu_state_dir);
    if let eframe::egui_wgpu::WgpuSetup::CreateNew(create) = &mut native.wgpu_options.wgpu_setup {
        create.instance_descriptor.flags = eframe::wgpu::InstanceFlags::empty();
        create.power_preference = eframe::wgpu::PowerPreference::HighPerformance;
        create.device_descriptor = std::sync::Arc::new(|adapter: &eframe::wgpu::Adapter| {
            let supported = adapter.limits();
            let base = if adapter.get_info().backend == eframe::wgpu::Backend::Gl {
                eframe::wgpu::Limits::downlevel_webgl2_defaults()
            } else {
                eframe::wgpu::Limits::default()
            };
            let base = base.or_worse_values_from(&supported);
            eframe::wgpu::DeviceDescriptor {
                label: Some("wgpu device"),
                required_limits: eframe::wgpu::Limits {
                    max_texture_dimension_2d: supported.max_texture_dimension_2d.min(8192),
                    max_buffer_size: supported.max_buffer_size,
                    ..base
                },
                ..Default::default()
            }
        });
    }

    let app_bridge = bridge.clone_ref();
    let app_state = Arc::clone(&state);
    let app_opens = opens.clone();
    let result = eframe::run_native(
        "DiaCraft",
        native,
        Box::new(move |cc| {
            if device_is_high_density(app_bridge.android_app()) == Some(true) {
                cc.egui_ctx.set_zoom_factor(0.75);
            }
            diacraft_engine::build_info::set(build);

            let (profile, prefs_report) = Profile::<WindowPrefs>::open_from_env();
            let (recent, recent_report) = RecentStore::open_from_env();
            let my_shapes: Arc<dyn MyShapesStore> = match &base {
                Some(base) => Arc::new(DesktopStore::new(base.join("My Shapes"))),
                None => diacraft_engine::prefs::open_my_shapes_from_env().0,
            };

            let mut app = DiacraftApp::new(diacraft_ui_egui::start_session(), None)
                .with_fonts(fonts)
                .with_file_picker(open_picker())
                .with_stencil_picker(stencil_picker())
                .with_compare_pickers(compare_picker(), compare_results_picker())
                .with_picture_picker(picture_picker())
                .with_dictionary_picker(dictionary_picker())
                .with_link_file_picker(link_file_picker())
                .with_employee_picker(employee_picker())
                .with_data_pickers(data_pickers())
                .with_save_picker(save_picker())
                .with_export_picker(export_picker())
                .with_csv_picker(csv_picker())
                .with_print_service(Arc::new(AndroidPrint {
                    bridge: app_bridge.clone_ref(),
                }))
                .with_print_pdf_picker(print_pdf_picker())
                .with_document_opens(app_opens, &cc.egui_ctx)
                .with_prefs(profile)
                .with_recent(recent)
                .with_my_shapes_store(my_shapes)
                .with_system_languages(diacraft_i18n::system_languages())
                .with_start_splash()
                .with_launch_page()
                .with_update_notice();
            if let Some(base) = &base {
                app = app
                    .with_recovery(base.join("Recovery"))
                    .with_system_bin(Arc::new(AndroidBin::new(base.join("Trash"))));
            }

            let mut notes: Vec<String> = Vec::new();
            if let Some(note) = prefs_report.sentence() {
                notes.push(note);
            }
            if !recent_report.notes.is_empty() {
                notes.push(recent_report.notes.join("; "));
            }
            if !notes.is_empty() {
                app = app.with_notice(notes.join("; "));
            }

            Ok(Box::new(DiaCraftAndroidApp {
                app: app_bridge.android_app().clone(),
                bridge: app_bridge.clone_ref(),
                state: Arc::clone(&app_state),
                modifiers: egui::Modifiers::default(),
                inner: app,
            }))
        }),
    );
    if let Err(error) = result {
        log::error!("DiaCraft Android exited with error: {error}");
        gpu_guard.record_error();
    }
}

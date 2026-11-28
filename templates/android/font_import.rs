//! Builder-owned Android font import: the two File-menu commands and their status window.
//!
//! `lib/font_import.sh` inserts `Add Font File…` and `Add Font Folder…` at the bottom of the
//! app's File menu and routes the two commands here. The Android shell supplies the platform
//! picker (see `pump`); this module owns the pending request, the bounded folder scan, the
//! background indexer, startup restore of `custom-fonts/`, the status window and the call into the
//! app's own text engine (`register`).
//!
//! Nothing here edits an upstream app crate by hand: the builder copies this file into
//! `crates/ui-egui/src/` (or `apps/tracedraw/src/`) and appends the app's `register`
//! implementation at build time.

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicU8, Ordering};
use std::sync::mpsc::{self, Receiver, Sender};
use std::sync::{Mutex, OnceLock};
use std::time::Duration;

/// The command that asks the platform for one or more font files.
pub const FILE_ID: &str = "artcraft.fontFile";
/// The command that asks the platform for a folder of fonts.
pub const FOLDER_ID: &str = "artcraft.fontFolder";

/// Which picker the user asked for.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Kind {
    /// One or more `.ttf` / `.otf` / `.ttc` / `.otc` files.
    File,
    /// A folder scanned (bounded) for font files.
    Folder,
}

impl Kind {
    fn code(self) -> u8 {
        match self {
            Kind::File => 1,
            Kind::Folder => 2,
        }
    }

    fn from_code(code: u8) -> Option<Kind> {
        match code {
            1 => Some(Kind::File),
            2 => Some(Kind::Folder),
            _ => None,
        }
    }
}

/// Whether `id` is one of the two font commands.
pub fn is_font_command(id: &str) -> bool {
    id == FILE_ID || id == FOLDER_ID
}

/// The kind `id` names, or `None` for any other command.
pub fn kind_of(id: &str) -> Option<Kind> {
    if id == FILE_ID {
        Some(Kind::File)
    } else if id == FOLDER_ID {
        Some(Kind::Folder)
    } else {
        None
    }
}

/// The command id that runs `kind` (the menu rows use these).
pub fn id(kind: Kind) -> &'static str {
    match kind {
        Kind::File => FILE_ID,
        Kind::Folder => FOLDER_ID,
    }
}

/// A font file the platform staged: the largest face one import accepts.
const MAX_ONE_FONT: u64 = 32 * 1024 * 1024;
/// The most font files one import accepts.
const MAX_FILES: usize = 5_000;
/// The most folder levels one import walks.
const MAX_FOLDERS: usize = 1_000;
/// The cumulative bytes one import may copy.
const MAX_BYTES: u64 = 4 * 1024 * 1024 * 1024;
/// Batch size between brief yields so the background indexer never starves the UI/locks.
const BATCH_SIZE: usize = 8;

static PENDING: AtomicU8 = AtomicU8::new(0);
static NEXT_ID: AtomicU64 = AtomicU64::new(1);
static OPEN: AtomicBool = AtomicBool::new(false);
static BUSY: AtomicBool = AtomicBool::new(false);
static RESTORED: AtomicBool = AtomicBool::new(false);
static MESSAGE: Mutex<Option<String>> = Mutex::new(None);

enum Job {
    Restore(PathBuf),
    AddFiles(Vec<PathBuf>),
    AddFolder(PathBuf),
}

enum WorkerEvent {
    Done {
        added: usize,
        failed: usize,
        total: usize,
        truncated: bool,
        silent: bool,
    },
}

struct Worker {
    tx: Sender<Job>,
    rx: Mutex<Receiver<WorkerEvent>>,
}

static WORKER: OnceLock<Option<Worker>> = OnceLock::new();

fn worker() -> Option<&'static Worker> {
    WORKER
        .get_or_init(|| {
            let (tx, rx_jobs) = mpsc::channel::<Job>();
            let (tx_events, rx_events) = mpsc::channel::<WorkerEvent>();
            let spawned = std::thread::Builder::new()
                .name("artcraft-font-import".into())
                .spawn(move || run_worker(rx_jobs, tx_events));
            match spawned {
                Ok(_) => Some(Worker {
                    tx,
                    rx: Mutex::new(rx_events),
                }),
                Err(error) => {
                    log::warn!("Could not start font import worker: {error}");
                    None
                }
            }
        })
        .as_ref()
}

fn run_worker(rx: Receiver<Job>, tx: Sender<WorkerEvent>) {
    while let Ok(job) = rx.recv() {
        BUSY.store(true, Ordering::Relaxed);
        let (files, truncated, silent) = match job {
            Job::Restore(folder) => {
                let (files, truncated) = scan_folder(&folder);
                (files, truncated, true)
            }
            Job::AddFiles(paths) => (filter_font_paths(paths), false, false),
            Job::AddFolder(folder) => {
                let (files, truncated) = scan_folder(&folder);
                (files, truncated, false)
            }
        };

        let total = files.len();
        let mut added = 0usize;
        let mut failed = 0usize;
        for chunk in files.chunks(BATCH_SIZE) {
            for path in chunk {
                match std::fs::read(path)
                    .map_err(|error| error.to_string())
                    .and_then(register)
                {
                    Ok(0) => {
                        failed += 1;
                        log::warn!("Skipping font {}: no supported face", path.display());
                    }
                    Ok(count) => added += count,
                    Err(error) => {
                        failed += 1;
                        log::warn!("Skipping font {}: {error}", path.display());
                    }
                }
            }
            std::thread::sleep(Duration::from_millis(8));
        }

        BUSY.store(false, Ordering::Relaxed);
        let _ = tx.send(WorkerEvent::Done {
            added,
            failed,
            total,
            truncated,
            silent,
        });
    }
}

fn filter_font_paths(paths: Vec<PathBuf>) -> Vec<PathBuf> {
    let mut out = Vec::new();
    let mut bytes = 0u64;
    for path in paths {
        if !is_font_path(&path) {
            continue;
        }
        let Ok(meta) = std::fs::metadata(&path) else {
            continue;
        };
        let size = meta.len();
        if size == 0 || size > MAX_ONE_FONT {
            continue;
        }
        if out.len() >= MAX_FILES || size > MAX_BYTES.saturating_sub(bytes) {
            break;
        }
        bytes += size;
        out.push(path);
    }
    out
}

/// The menu commands call this: ask the platform for fonts, or for a font folder.
pub fn request(kind: Kind) {
    PENDING.store(kind.code(), Ordering::Relaxed);
    note(match kind {
        Kind::File => "Opening font picker…",
        Kind::Folder => "Opening font folder picker…",
    });
}

/// Restore previously imported fonts from `folder` once per launch, silently in the background.
pub fn restore(folder: &Path) {
    if RESTORED.swap(true, Ordering::Relaxed) {
        return;
    }
    if !folder.is_dir() {
        return;
    }
    if let Some(w) = worker() {
        let _ = w.tx.send(Job::Restore(folder.to_path_buf()));
    }
}

/// Restore previously imported fonts once per launch using `resolve_dir` (e.g. `files_dir()/custom-fonts`).
pub fn restore_from(resolve_dir: impl FnOnce() -> Option<PathBuf>) {
    if RESTORED.load(Ordering::Relaxed) {
        return;
    }
    if let Some(dir) = resolve_dir() {
        restore(&dir);
    } else {
        RESTORED.store(true, Ordering::Relaxed);
    }
}

/// Show `message` in the status window (import progress, a picker error).
pub fn note(message: impl Into<String>) {
    set_message(message.into());
    OPEN.store(true, Ordering::Relaxed);
}

fn set_message(message: String) {
    if let Ok(mut slot) = MESSAGE.lock() {
        *slot = Some(message);
    }
}

/// Dismiss the status window.
pub fn hide() {
    OPEN.store(false, Ordering::Relaxed);
}

/// Register font bytes with the app's own text engine, so the face is usable for real text and
/// not only listed. The builder appends the app's implementation to this file; this fallback
/// keeps the module compiling when it is missing.
pub fn register(bytes: Vec<u8>) -> Result<usize, String> {
    let _ = bytes;
    Err("Font import is not wired for this app".into())
}

/// Start a requested picker, then drain the results the platform queued and finished worker jobs.
///
/// `open` runs the platform picker for `kind` under `id`; `poll` returns the next finished
/// result as the JSON the Activity queued (`{id, kind, status, paths?, path?, message?}`).
/// Call once a frame from the shell's `ui`.
pub fn pump(
    open: impl Fn(Kind, u64) -> Result<(), String>,
    poll: impl Fn() -> Result<Option<String>, String>,
) {
    let requested = PENDING.swap(0, Ordering::Relaxed);
    if let Some(kind) = Kind::from_code(requested) {
        let id = NEXT_ID.fetch_add(1, Ordering::Relaxed);
        if let Err(error) = open(kind, id) {
            note(format!("Could not open the font picker: {error}"));
        }
    }

    for _ in 0..8 {
        let raw = match poll() {
            Ok(Some(raw)) => raw,
            Ok(None) => break,
            Err(error) => {
                note(format!("Font picker: {error}"));
                break;
            }
        };
        let value: serde_json::Value = match serde_json::from_str(&raw) {
            Ok(value) => value,
            Err(_) => continue,
        };
        let status = value
            .get("status")
            .and_then(serde_json::Value::as_str)
            .unwrap_or("error");
        if status == "cancel" {
            hide();
            continue;
        }
        if status != "ok" {
            let message = value
                .get("message")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("Unknown Android error");
            note(format!("Font import: {message}"));
            continue;
        }

        // A file pick returns `paths`; a folder pick returns either `paths` or the folder `path`.
        let files: Vec<PathBuf> = value
            .get("paths")
            .and_then(serde_json::Value::as_array)
            .into_iter()
            .flatten()
            .filter_map(serde_json::Value::as_str)
            .map(PathBuf::from)
            .collect();

        if !files.is_empty() {
            let count = files.len();
            if let Some(w) = worker() {
                if w.tx.send(Job::AddFiles(files)).is_ok() {
                    note(format!("Importing {count} font file(s)…"));
                } else {
                    note("Font indexer unavailable.");
                }
            } else {
                note("Font indexer unavailable.");
            }
            continue;
        }

        if let Some(folder) = value.get("path").and_then(serde_json::Value::as_str) {
            if let Some(w) = worker() {
                if w.tx.send(Job::AddFolder(PathBuf::from(folder))).is_ok() {
                    note("Scanning font folder…");
                } else {
                    note("Font indexer unavailable.");
                }
            } else {
                note("Font indexer unavailable.");
            }
            continue;
        }

        note("No font files were found in the selection.");
    }

    if let Some(w) = worker() {
        if let Ok(rx) = w.rx.lock() {
            while let Ok(ev) = rx.try_recv() {
                match ev {
                    WorkerEvent::Done {
                        added,
                        failed,
                        total,
                        truncated,
                        silent,
                    } => {
                        if silent {
                            if added > 0 {
                                log::info!("Restored {added} imported font face(s) from {total} file(s)");
                            }
                            continue;
                        }
                        if total == 0 {
                            note("No font files were found in the selection.");
                            continue;
                        }
                        let mut message = format!("Fonts: {added} face(s) added from {total} file(s)");
                        if failed > 0 {
                            message.push_str(&format!(", {failed} skipped"));
                        }
                        if truncated {
                            message.push_str(" (scan limit reached)");
                        }
                        note(message);
                    }
                }
            }
        }
    }
}

/// Draw the status window while one is open. Call once a frame from the shell's `ui`.
pub fn show(ctx: &egui::Context) {
    if BUSY.load(Ordering::Relaxed) {
        ctx.request_repaint_after(Duration::from_millis(80));
    }
    if !OPEN.load(Ordering::Relaxed) {
        return;
    }
    let mut open = true;
    egui::Window::new("Fonts")
        .collapsible(false)
        .resizable(false)
        .default_pos([24.0, 100.0])
        .open(&mut open)
        .show(ctx, |ui| {
            let message = MESSAGE.lock().ok().and_then(|slot| slot.clone());
            if let Some(message) = message {
                ui.label(message);
            }
            ui.label("Imported fonts are added to this app's font list.");
        });
    if !open {
        hide();
    }
}

/// The font files under `folder`, bounded so a huge tree cannot stall the app.
fn scan_folder(folder: &Path) -> (Vec<PathBuf>, bool) {
    let mut pending = vec![folder.to_path_buf()];
    let mut files = Vec::new();
    let mut bytes = 0u64;
    let mut visited = 0usize;
    let mut truncated = false;
    while let Some(dir) = pending.pop() {
        visited += 1;
        if visited > MAX_FOLDERS {
            truncated = true;
            break;
        }
        let Ok(entries) = std::fs::read_dir(&dir) else {
            continue;
        };
        for entry in entries.flatten() {
            let Ok(kind) = entry.file_type() else {
                continue;
            };
            if kind.is_symlink() {
                continue;
            }
            let path = entry.path();
            if kind.is_dir() {
                pending.push(path);
                continue;
            }
            if !kind.is_file() || !is_font_path(&path) {
                continue;
            }
            let Ok(size) = entry.metadata().map(|meta| meta.len()) else {
                continue;
            };
            if size == 0 || size > MAX_ONE_FONT {
                continue;
            }
            if files.len() >= MAX_FILES || size > MAX_BYTES.saturating_sub(bytes) {
                truncated = true;
                break;
            }
            bytes += size;
            files.push(path);
        }
        if truncated {
            break;
        }
    }
    (files, truncated || !pending.is_empty())
}

/// Whether `path` names a font file this module can import.
fn is_font_path(path: &Path) -> bool {
    path.extension()
        .and_then(|ext| ext.to_str())
        .is_some_and(|ext| {
            ext.eq_ignore_ascii_case("ttf")
                || ext.eq_ignore_ascii_case("otf")
                || ext.eq_ignore_ascii_case("ttc")
                || ext.eq_ignore_ascii_case("otc")
        })
}

//! Termux tool forwarding, discovery probing, and workspace path mapping for Android.
//!
//! Coiman calls `quiet_command` for every external program it runs: Git, the Run button, the
//! language servers, tests, formatters and the plugin tools. On Android those programs do not
//! exist in the app's own sandbox; they live in Termux. The builder's shell bundles a small shim
//! (`libcoiman_termux_shim.so`) and points this module at it through `COIMAN_TERMUX_SHIM`.
//!
//! `quiet_command` asks [`tool_for`] whether a program is one of the tools Termux provides. If it
//! is, the command is started as the shim with `COIMAN_TERMUX_TOOL=<name>`; the shim sends the
//! invocation to Termux's `RUN_COMMAND` service and relays stdin/stdout/stderr as if the program
//! had run locally.
//!
//! [`probe_tool`] queries Termux's `PATH` in a single cached batch command so Coiman knows which
//! tools and language servers are genuinely installed (e.g. falling back from `pyright-langserver`
//! to `basedpyright-langserver` or `pylsp` cleanly).
//!
//! ARTCRAFT_COIMANIDE_TERMUX_TOOLS_V2

use std::collections::HashSet;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant, SystemTime};

/// The shim `prepare.sh` bundles next to the app's native libraries.
pub fn shim() -> Option<PathBuf> {
    std::env::var_os("COIMAN_TERMUX_SHIM")
        .map(PathBuf::from)
        .filter(|path| path.is_file())
}

/// The terminal shim (`libcoiman_termux_shell.so`), falling back to the tool shim when the build
/// bundled only one binary.
pub fn shell_shim() -> Option<PathBuf> {
    std::env::var_os("COIMAN_TERMUX_SHELL")
        .map(PathBuf::from)
        .filter(|path| path.is_file())
        .or_else(shim)
}

fn normalize_tool_name(program: &Path) -> Option<String> {
    let name = program.file_name()?.to_str()?.to_ascii_lowercase();
    Some(name.strip_suffix(".exe").unwrap_or(&name).to_owned())
}

/// The Termux tool name for `program`, or `None` when it should run locally.
pub fn tool_for(program: &Path) -> Option<String> {
    let name = normalize_tool_name(program)?;
    TOOLS.contains(&name.as_str()).then_some(name)
}

fn termux_ready() -> bool {
    let Some(public) = std::env::var_os("COIMAN_TERMUX_PUBLIC") else {
        return false;
    };
    let status_path = PathBuf::from(public).join("status");
    match std::fs::read_to_string(status_path) {
        Ok(text) => text.trim() == "ready",
        Err(_) => false,
    }
}

#[derive(Default)]
struct ProbeCache {
    installed: HashSet<String>,
    last_ok: Option<Instant>,
    last_fail: Option<Instant>,
}

static PROBE_CACHE: OnceLock<Mutex<ProbeCache>> = OnceLock::new();

/// Probes whether `name` is actually installed inside Termux's `$PATH`.
///
/// Uses a single batched `command -v` invocation cached for 60 seconds so language server
/// selection (e.g. `pyright-langserver` vs `basedpyright-langserver` vs `pylsp`, or `clangd` vs
/// `clangd-19`) picks a server that exists in Termux without spawning per-tool roundtrips.
pub fn probe_tool(name: &str) -> Option<PathBuf> {
    let tool = tool_for(Path::new(name))?;
    if !termux_ready() {
        return None;
    }
    let cache = PROBE_CACHE.get_or_init(|| Mutex::new(ProbeCache::default()));
    let mut guard = cache.lock().unwrap_or_else(|e| e.into_inner());
    let now = Instant::now();
    let fresh = guard
        .last_ok
        .is_some_and(|t| now.duration_since(t) < Duration::from_secs(60));
    if !fresh {
        let backoff = guard
            .last_fail
            .is_some_and(|t| now.duration_since(t) < Duration::from_secs(5));
        if !backoff {
            if let Some(found) = batch_probe_termux() {
                guard.installed = found;
                guard.last_ok = Some(Instant::now());
                guard.last_fail = None;
            } else {
                guard.last_fail = Some(Instant::now());
            }
        }
    }
    guard.installed.contains(&tool).then(|| PathBuf::from(tool))
}

fn batch_probe_termux() -> Option<HashSet<String>> {
    let shim = shim()?;
    let list = TOOLS.join(" ");
    let script = format!(
        "for t in {list}; do command -v \"$t\" >/dev/null 2>&1 && printf '%s\\n' \"$t\"; done"
    );
    let output = Command::new(shim)
        .env("COIMAN_TERMUX_TOOL", "sh")
        .env("COIMAN_TERMUX_START_TIMEOUT_MS", "5000")
        .args(["-c", &script])
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .output()
        .ok()?;
    if !output.status.success() && output.stdout.is_empty() {
        return None;
    }
    let text = String::from_utf8_lossy(&output.stdout);
    let mut found = HashSet::new();
    for line in text.lines() {
        let trimmed = line.trim();
        if !trimmed.is_empty() {
            found.insert(trimmed.to_ascii_lowercase());
        }
    }
    Some(found)
}

#[derive(Default)]
struct MountCache {
    stamp: Option<(u64, u64)>,
    checked: Option<Instant>,
    entries: Vec<(String, String)>,
}

static MOUNT_CACHE: OnceLock<Mutex<MountCache>> = OnceLock::new();

fn mount_stamp(path: &Path) -> Option<(u64, u64)> {
    let meta = std::fs::metadata(path).ok()?;
    let mtime = meta
        .modified()
        .ok()
        .and_then(|t| t.duration_since(SystemTime::UNIX_EPOCH).ok())
        .map(|d| d.as_nanos() as u64)
        .unwrap_or(0);
    Some((mtime, meta.len()))
}

fn active_mounts() -> Vec<(String, String)> {
    let Some(req_root) = std::env::var_os("COIMAN_TERMUX_REQ") else {
        return Vec::new();
    };
    let cache = MOUNT_CACHE.get_or_init(|| Mutex::new(MountCache::default()));
    let mut guard = cache.lock().unwrap_or_else(|e| e.into_inner());
    if let Some(last) = guard.checked
        && last.elapsed() < Duration::from_millis(400)
    {
        return guard.entries.clone();
    }
    guard.checked = Some(Instant::now());
    let path = PathBuf::from(req_root).join("mounts.tsv");
    let stamp = mount_stamp(&path);
    if stamp == guard.stamp {
        return guard.entries.clone();
    }
    guard.stamp = stamp;
    guard.entries.clear();
    if let Ok(text) = std::fs::read_to_string(&path) {
        for line in text.lines() {
            let mut parts = line.split('\t');
            let (Some(mirror), Some(termux)) = (parts.next(), parts.next()) else {
                continue;
            };
            let mirror = mirror.trim();
            let termux = termux.trim();
            if !mirror.is_empty() && !termux.is_empty() {
                guard.entries.push((mirror.to_owned(), termux.to_owned()));
            }
        }
    }
    guard.entries.clone()
}

fn rewrite_prefix(text: &str, from: &str, to: &str) -> Option<String> {
    if let Some(rest) = text.strip_prefix("file://")
        && let Some(suffix) = rest.strip_prefix(from)
        && (suffix.is_empty() || suffix.starts_with('/'))
    {
        return Some(format!("file://{to}{suffix}"));
    }
    if let Some(suffix) = text.strip_prefix(from)
        && (suffix.is_empty() || suffix.starts_with('/'))
    {
        return Some(format!("{to}{suffix}"));
    }
    None
}

fn rewrite_value(val: &mut serde_json::Value, to_termux: bool) {
    let mounts = active_mounts();
    if mounts.is_empty() {
        return;
    }
    rewrite_value_inner(val, &mounts, to_termux);
}

fn rewrite_value_inner(val: &mut serde_json::Value, mounts: &[(String, String)], to_termux: bool) {
    match val {
        serde_json::Value::String(s) => {
            for (mirror, termux) in mounts {
                let (from, to) = if to_termux { (mirror, termux) } else { (termux, mirror) };
                if let Some(next) = rewrite_prefix(s, from, to) {
                    *s = next;
                    break;
                }
            }
        }
        serde_json::Value::Array(items) => {
            for item in items {
                rewrite_value_inner(item, mounts, to_termux);
            }
        }
        serde_json::Value::Object(map) => {
            for (_, v) in map.iter_mut() {
                rewrite_value_inner(v, mounts, to_termux);
            }
        }
        _ => {}
    }
}

/// Translates app-private Termux workspace mirror paths/URIs in an outgoing LSP JSON-RPC payload
/// into real Termux filesystem paths before encoding `Content-Length`.
pub fn translate_lsp_to_termux(val: &mut serde_json::Value) {
    rewrite_value(val, true);
}

/// Translates real Termux filesystem paths/URIs in an incoming LSP JSON-RPC payload back to the
/// Coiman workspace mirror paths.
pub fn translate_lsp_from_termux(val: &mut serde_json::Value) {
    rewrite_value(val, false);
}

// ---------------------------------------------------------------------------
// In-app Termux file explorer & two-way workspace mirroring
// ---------------------------------------------------------------------------

use std::collections::HashMap;
use std::io::{self, Write as _};
use std::path::Component;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::UNIX_EPOCH;

use crate::project::dir_listing::Entry;

const TERMUX_PREFIXES: &[&str] = &["/data/data/com.termux", "/data/user/0/com.termux"];
const SKIP_TOP_DIRS: &[&str] = &["target", "node_modules", ".venv", "__pycache__", ".gradle"];

/// Returns Termux's home directory path inside Termux.
pub fn termux_home() -> PathBuf {
    std::env::var_os("COIMAN_TERMUX_HOME")
        .filter(|v| !v.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("/data/data/com.termux/files/home"))
}

/// Returns whether the Termux bridge shim is available on this device.
pub fn termux_available() -> bool {
    shim().is_some()
}

/// Returns true if `path` points inside Termux's private filesystem (`/data/data/com.termux/...`).
pub fn is_termux_path(path: &Path) -> bool {
    TERMUX_PREFIXES.iter().any(|prefix| path.starts_with(prefix))
}

fn shell_quote(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('\'');
    for ch in s.chars() {
        if ch == '\'' {
            out.push_str("'\\''");
        } else {
            out.push(ch);
        }
    }
    out.push('\'');
    out
}

fn run_termux_sh(script: &str, stdin_bytes: Option<&[u8]>, timeout_ms: u64) -> Result<Vec<u8>, String> {
    let shim_path = shim().ok_or_else(|| "Termux bridge shim is missing".to_owned())?;
    let mut cmd = Command::new(shim_path);
    cmd.env("COIMAN_TERMUX_TOOL", "sh")
        .env("COIMAN_TERMUX_START_TIMEOUT_MS", timeout_ms.to_string())
        .args(["-c", script])
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    let output = if let Some(input) = stdin_bytes {
        cmd.stdin(Stdio::piped());
        let mut child = cmd
            .spawn()
            .map_err(|e| format!("Failed to invoke Termux bridge: {e}"))?;
        let mut writer = child.stdin.take();
        let owned = input.to_vec();
        let feed = std::thread::spawn(move || {
            if let Some(mut stdin) = writer.take() {
                let _ = stdin.write_all(&owned);
            }
        });
        let out = child
            .wait_with_output()
            .map_err(|e| format!("Termux command wait failed: {e}"))?;
        let _ = feed.join();
        out
    } else {
        cmd.stdin(Stdio::null());
        cmd.output()
            .map_err(|e| format!("Failed to invoke Termux bridge: {e}"))?
    };

    if !output.status.success() {
        let err = String::from_utf8_lossy(&output.stderr).trim().to_owned();
        let msg = if err.is_empty() {
            format!("Termux exited with {}", output.status)
        } else {
            err
        };
        return Err(msg);
    }
    Ok(output.stdout)
}

#[derive(Clone)]
struct CachedDir {
    result: Result<Vec<Entry>, String>,
    fetched: Instant,
}

static DIR_CACHE: OnceLock<Mutex<HashMap<PathBuf, CachedDir>>> = OnceLock::new();
static KIND_CACHE: OnceLock<Mutex<HashMap<PathBuf, (bool, Instant)>>> = OnceLock::new();

/// Clears cached Termux directory listings so the next view refresh fetches fresh metadata.
pub fn invalidate_termux_cache() {
    if let Some(cache) = DIR_CACHE.get() {
        cache.lock().unwrap_or_else(|e| e.into_inner()).clear();
    }
    if let Some(cache) = KIND_CACHE.get() {
        cache.lock().unwrap_or_else(|e| e.into_inner()).clear();
    }
}

fn cache_kind(path: &Path, is_dir: bool) {
    let cache = KIND_CACHE.get_or_init(|| Mutex::new(HashMap::new()));
    cache
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .insert(path.to_path_buf(), (is_dir, Instant::now()));
}

/// Checks whether a Termux path is a directory, using cached listings before spawning Termux.
pub fn is_termux_dir(path: &Path) -> bool {
    if !is_termux_path(path) {
        return false;
    }
    let text = path.to_string_lossy();
    let trimmed = text.trim_end_matches('/');
    if matches!(
        trimmed,
        "/data/data/com.termux"
            | "/data/data/com.termux/files"
            | "/data/data/com.termux/files/home"
            | "/data/user/0/com.termux"
            | "/data/user/0/com.termux/files"
            | "/data/user/0/com.termux/files/home"
    ) || path == termux_home()
    {
        return true;
    }

    let cache = KIND_CACHE.get_or_init(|| Mutex::new(HashMap::new()));
    if let Some((is_dir, fetched)) = cache
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .get(path)
        .copied()
        && fetched.elapsed() < Duration::from_secs(30)
    {
        return is_dir;
    }

    let script = format!("[ -d {} ] && printf 1 || printf 0", shell_quote(trimmed));
    let is_dir = run_termux_sh(&script, None, 6_000)
        .map(|out| out.starts_with(b"1"))
        .unwrap_or(false);
    cache_kind(path, is_dir);
    is_dir
}

/// Lists entries of a Termux directory through the `RUN_COMMAND` shim with short caching so 2s
/// File Manager auto-relists stay responsive without spamming Termux.
pub fn list_termux_dir(dir: &Path) -> io::Result<Vec<Entry>> {
    let dir_cache = DIR_CACHE.get_or_init(|| Mutex::new(HashMap::new()));
    {
        let guard = dir_cache.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(cached) = guard.get(dir) {
            let ttl = if cached.result.is_ok() {
                Duration::from_secs(15)
            } else {
                Duration::from_secs(5)
            };
            if cached.fetched.elapsed() < ttl {
                return cached
                    .result
                    .clone()
                    .map_err(|e| io::Error::other(e));
            }
        }
    }

    let dir_str = dir.to_string_lossy();
    let quoted = shell_quote(&dir_str);
    let script = format!(
        "d={quoted}\n\
         if [ ! -e \"$d\" ] && [ ! -L \"$d\" ]; then echo \"Folder does not exist: $d\" >&2; exit 2; fi\n\
         if [ ! -d \"$d\" ]; then echo \"Not a folder: $d\" >&2; exit 2; fi\n\
         for p in \"$d\"/* \"$d\"/.[!.]* \"$d\"/..?*; do\n\
           [ -e \"$p\" ] || [ -L \"$p\" ] || continue\n\
           [ -d \"$p\" ] && t=d || t=f\n\
           info=$(stat -L -c '%s:%Y' -- \"$p\" 2>/dev/null || stat -c '%s:%Y' -- \"$p\" 2>/dev/null || echo '0:0')\n\
           [ -w \"$p\" ] && w=1 || w=0\n\
           printf '%s\\t%s\\t%s\\t%s\\n' \"$t\" \"$info\" \"$w\" \"${{p##*/}}\"\n\
         done"
    );

    let result = run_termux_sh(&script, None, 10_000).map(|stdout| {
        let mut entries = Vec::new();
        let text = String::from_utf8_lossy(&stdout);
        for line in text.lines() {
            let mut parts = line.splitn(4, '\t');
            let (Some(kind), Some(info), Some(writable), Some(raw_name)) =
                (parts.next(), parts.next(), parts.next(), parts.next())
            else {
                continue;
            };
            let name = raw_name.trim_end_matches('\r').to_owned();
            if name.is_empty() || name == "." || name == ".." {
                continue;
            }
            let is_dir = kind == "d";
            let (size_s, mtime_s) = info.split_once(':').unwrap_or(("0", "0"));
            let size = if is_dir { 0 } else { size_s.trim().parse().unwrap_or(0) };
            let mtime = mtime_s.trim().parse::<u64>().unwrap_or(0);
            let modified = (mtime > 0).then(|| UNIX_EPOCH + Duration::from_secs(mtime));
            let path = dir.join(&name);
            cache_kind(&path, is_dir);
            entries.push(Entry {
                hidden: name.starts_with('.'),
                readonly: writable != "1",
                size,
                modified,
                is_dir,
                name,
                path,
            });
        }
        cache_kind(dir, true);
        entries
    });

    dir_cache.lock().unwrap_or_else(|e| e.into_inner()).insert(
        dir.to_path_buf(),
        CachedDir {
            result: result.clone(),
            fetched: Instant::now(),
        },
    );
    result.map_err(io::Error::other)
}

/// Returns entry count for File Manager preview, reusing the cached listing when available.
pub fn termux_folder_count(dir: &Path) -> Result<usize, String> {
    list_termux_dir(dir).map(|v| v.len()).map_err(|e| e.to_string())
}

/// Reads up to `max_bytes` from a Termux file for File Manager preview.
pub fn termux_read_head(path: &Path, max_bytes: u64) -> Result<Vec<u8>, String> {
    let script = format!("head -c {max_bytes} -- {}", shell_quote(&path.to_string_lossy()));
    run_termux_sh(&script, None, 8_000)
}

#[derive(Clone, Copy, PartialEq, Eq)]
struct FileStamp {
    mtime_nanos: u128,
    len: u64,
}

fn local_stamp(path: &Path) -> Option<FileStamp> {
    let meta = std::fs::metadata(path).ok()?;
    let mtime_nanos = meta
        .modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    Some(FileStamp {
        mtime_nanos,
        len: meta.len(),
    })
}

struct TermuxMirror {
    termux_root: PathBuf,
    files: HashMap<PathBuf, FileStamp>,
    last_pull: Instant,
}

static MIRRORS: OnceLock<Mutex<HashMap<PathBuf, TermuxMirror>>> = OnceLock::new();
static SINGLE_FILES: OnceLock<Mutex<HashMap<PathBuf, (PathBuf, FileStamp)>>> = OnceLock::new();
static MOUNTS_FILE_LOCK: OnceLock<Mutex<()>> = OnceLock::new();
static SYNC_IN_FLIGHT: AtomicBool = AtomicBool::new(false);
static LAST_ASYNC_SYNC: OnceLock<Mutex<Option<Instant>>> = OnceLock::new();

fn req_dir() -> Result<PathBuf, String> {
    std::env::var_os("COIMAN_TERMUX_REQ")
        .filter(|v| !v.is_empty())
        .map(PathBuf::from)
        .ok_or_else(|| "COIMAN_TERMUX_REQ is not configured".to_owned())
}

fn workspaces_root() -> Result<PathBuf, String> {
    let req = req_dir()?;
    let base = req
        .parent()
        .ok_or_else(|| "Invalid COIMAN_TERMUX_REQ path".to_owned())?;
    let root = base.join("termux-workspaces");
    std::fs::create_dir_all(&root).map_err(|e| format!("Cannot create workspaces folder: {e}"))?;
    Ok(root)
}

fn fnv1a_hex(input: &str) -> String {
    let mut hash: u64 = 0xcbf29ce484222325;
    for b in input.as_bytes() {
        hash ^= *b as u64;
        hash = hash.wrapping_mul(0x100000001b3);
    }
    format!("{:08x}", (hash as u32) ^ ((hash >> 32) as u32))
}

fn termux_slug(path: &Path) -> String {
    let base = path
        .file_name()
        .and_then(|n| n.to_str())
        .filter(|n| !n.is_empty())
        .unwrap_or("termux");
    let safe: String = base
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-') {
                c
            } else {
                '_'
            }
        })
        .collect();
    format!("{safe}-{}", fnv1a_hex(&path.to_string_lossy()))
}

fn should_skip_rel(rel: &Path, skip_git: bool) -> bool {
    let mut comps = rel.components();
    let Some(first) = comps.next() else {
        return false;
    };
    let first_str = first.as_os_str().to_string_lossy();
    if skip_git && first_str == ".git" {
        return true;
    }
    if first_str == ".git" {
        if let Some(second) = comps.next()
            && second.as_os_str() == "objects"
        {
            return true;
        }
    }
    for comp in rel.components() {
        let name = comp.as_os_str().to_string_lossy();
        if SKIP_TOP_DIRS.contains(&name.as_ref()) {
            return true;
        }
    }
    false
}

fn sanitize_tar_relpath(raw: &Path) -> Option<PathBuf> {
    let mut out = PathBuf::new();
    for comp in raw.components() {
        match comp {
            Component::CurDir => {}
            Component::Normal(part) => out.push(part),
            Component::ParentDir | Component::RootDir | Component::Prefix(_) => return None,
        }
    }
    (!out.as_os_str().is_empty()).then_some(out)
}

fn record_folder_mount(mirror_root: &Path, termux_dir: &Path) -> Result<(), String> {
    let lock = MOUNTS_FILE_LOCK.get_or_init(|| Mutex::new(()));
    let _guard = lock.lock().unwrap_or_else(|e| e.into_inner());
    let path = req_dir()?.join("mounts.tsv");
    let mirror_s = mirror_root.to_string_lossy();
    let termux_s = termux_dir.to_string_lossy();
    let mut lines: Vec<String> = Vec::new();
    let mut replaced = false;
    if let Ok(existing) = std::fs::read_to_string(&path) {
        for line in existing.lines() {
            let trimmed = line.trim();
            if trimmed.is_empty() {
                continue;
            }
            let first = trimmed.split('\t').next().unwrap_or("");
            if first == mirror_s.as_ref() {
                lines.push(format!("{mirror_s}\t{termux_s}"));
                replaced = true;
            } else {
                lines.push(trimmed.to_owned());
            }
        }
    }
    if !replaced {
        lines.push(format!("{mirror_s}\t{termux_s}"));
    }
    let content = if lines.is_empty() {
        String::new()
    } else {
        format!("{}\n", lines.join("\n"))
    };
    std::fs::write(&path, content).map_err(|e| format!("Could not write mounts.tsv: {e}"))?;
    if let Some(cache) = MOUNT_CACHE.get() {
        let mut guard = cache.lock().unwrap_or_else(|e| e.into_inner());
        guard.stamp = None;
        guard.checked = None;
    }
    Ok(())
}

fn record_single_file_mount(local_path: &Path, termux_file: &Path) {
    let Ok(dir) = req_dir() else {
        return;
    };
    let lock = MOUNTS_FILE_LOCK.get_or_init(|| Mutex::new(()));
    let _guard = lock.lock().unwrap_or_else(|e| e.into_inner());
    let path = dir.join("file_mounts.tsv");
    let local_s = local_path.to_string_lossy();
    let termux_s = termux_file.to_string_lossy();
    let mut lines = Vec::new();
    let mut replaced = false;
    if let Ok(existing) = std::fs::read_to_string(&path) {
        for line in existing.lines() {
            let trimmed = line.trim();
            if trimmed.is_empty() {
                continue;
            }
            if trimmed.split('\t').next().unwrap_or("") == local_s.as_ref() {
                lines.push(format!("{local_s}\t{termux_s}"));
                replaced = true;
            } else {
                lines.push(trimmed.to_owned());
            }
        }
    }
    if !replaced {
        lines.push(format!("{local_s}\t{termux_s}"));
    }
    let _ = std::fs::write(&path, format!("{}\n", lines.join("\n")));
}

fn parse_tar_octal(field: &[u8]) -> Option<u64> {
    let trimmed = std::str::from_utf8(field)
        .ok()?
        .trim_matches(|c: char| c == '\0' || c.is_ascii_whitespace());
    if trimmed.is_empty() {
        return Some(0);
    }
    u64::from_str_radix(trimmed, 8).ok()
}

fn cstr_slice(field: &[u8]) -> &str {
    let end = field.iter().position(|&b| b == 0).unwrap_or(field.len());
    std::str::from_utf8(&field[..end]).unwrap_or("")
}

fn parse_pax_path(payload: &[u8]) -> Option<String> {
    let text = std::str::from_utf8(payload).ok()?;
    for line in text.lines() {
        if let Some((_, kv)) = line.split_once(' ')
            && let Some(val) = kv.strip_prefix("path=")
        {
            return Some(val.to_owned());
        }
    }
    None
}

fn unpack_tar_into(
    bytes: &[u8],
    mirror_root: &Path,
    prune_missing: bool,
    only_if_unmodified_against: Option<&HashMap<PathBuf, FileStamp>>,
) -> Result<HashMap<PathBuf, FileStamp>, String> {
    let mut seen_rel: HashMap<PathBuf, FileStamp> = HashMap::new();
    let mut seen_paths: std::collections::HashSet<PathBuf> = std::collections::HashSet::new();
    let mut next_long_name: Option<String> = None;
    let mut offset = 0usize;

    while offset + 512 <= bytes.len() {
        let hdr = &bytes[offset..offset + 512];
        offset += 512;
        if hdr.iter().all(|&b| b == 0) {
            break;
        }
        let size = parse_tar_octal(&hdr[124..136]).unwrap_or(0) as usize;
        let mtime = parse_tar_octal(&hdr[136..148]).unwrap_or(0);
        let mode = parse_tar_octal(&hdr[100..108]).unwrap_or(0o644) as u32;
        let typeflag = hdr[156];

        let aligned = size.div_ceil(512) * 512;
        if offset + size > bytes.len() {
            return Err("Truncated Termux tar stream".to_owned());
        }
        let payload = &bytes[offset..offset + size];
        offset = (offset + aligned).min(bytes.len());

        if typeflag == b'L' {
            let s = std::str::from_utf8(payload)
                .unwrap_or("")
                .trim_end_matches('\0');
            if !s.is_empty() {
                next_long_name = Some(s.to_owned());
            }
            continue;
        }
        if typeflag == b'x' {
            if let Some(p) = parse_pax_path(payload) {
                next_long_name = Some(p);
            }
            continue;
        }
        if typeflag == b'g' || typeflag == b'K' || typeflag == b'V' {
            continue;
        }

        let raw_name = if let Some(long) = next_long_name.take() {
            long
        } else {
            let name = cstr_slice(&hdr[0..100]);
            let prefix = if &hdr[257..263] == b"ustar\0" || &hdr[257..263] == b"ustar " {
                cstr_slice(&hdr[345..500])
            } else {
                ""
            };
            if prefix.is_empty() {
                name.to_owned()
            } else {
                format!("{prefix}/{name}")
            }
        };

        let Some(rel) = sanitize_tar_relpath(Path::new(&raw_name)) else {
            continue;
        };
        if should_skip_rel(&rel, false) {
            continue;
        }
        let dest = mirror_root.join(&rel);
        if typeflag == b'5' {
            std::fs::create_dir_all(&dest)
                .map_err(|e| format!("Failed to create {}: {e}", dest.display()))?;
            continue;
        }
        if typeflag != b'0' && typeflag != 0 {
            continue;
        }
        seen_paths.insert(rel.clone());
        if let Some(baseline) = only_if_unmodified_against
            && let (Some(prev), Some(curr)) = (baseline.get(&rel), local_stamp(&dest))
            && *prev != curr
        {
            // Local file was edited in Coiman since last sync; let push win.
            continue;
        }
        if let Some(parent) = dest.parent() {
            std::fs::create_dir_all(parent)
                .map_err(|e| format!("Failed to create {}: {e}", parent.display()))?;
        }
        let mut file = std::fs::File::create(&dest)
            .map_err(|e| format!("Failed writing {}: {e}", dest.display()))?;
        file.write_all(payload)
            .map_err(|e| format!("Failed writing {}: {e}", dest.display()))?;
        if mtime > 0 {
            let _ = file.set_modified(UNIX_EPOCH + Duration::from_secs(mtime));
        }
        drop(file);
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = std::fs::set_permissions(&dest, std::fs::Permissions::from_mode(mode | 0o600));
        }
        if let Some(stamp) = local_stamp(&dest) {
            seen_rel.insert(rel, stamp);
        }
    }

    if prune_missing {
        let mut disk_files = Vec::new();
        collect_local_files(mirror_root, Path::new(""), false, &mut disk_files);
        for (rel, _) in disk_files {
            if !seen_paths.contains(&rel) && !should_skip_rel(&rel, false) {
                let _ = std::fs::remove_file(mirror_root.join(&rel));
            }
        }
    }
    Ok(seen_rel)
}

fn write_tar_header(
    out: &mut Vec<u8>,
    name_bytes: &[u8],
    mode: u32,
    size: u64,
    mtime: u64,
    typeflag: u8,
) {
    let mut hdr = [0u8; 512];
    let n = name_bytes.len().min(100);
    hdr[0..n].copy_from_slice(&name_bytes[..n]);
    let write_oct = |dst: &mut [u8], val: u64| {
        let s = format!("{:0width$o}\0", val, width = dst.len() - 1);
        let b = s.as_bytes();
        let copy_len = b.len().min(dst.len());
        dst[..copy_len].copy_from_slice(&b[..copy_len]);
    };
    write_oct(&mut hdr[100..108], mode as u64);
    write_oct(&mut hdr[108..116], 0);
    write_oct(&mut hdr[116..124], 0);
    write_oct(&mut hdr[124..136], size);
    write_oct(&mut hdr[136..148], mtime);
    hdr[148..156].fill(b' ');
    hdr[156] = typeflag;
    hdr[257..263].copy_from_slice(b"ustar\0");
    hdr[263..265].copy_from_slice(b"00");
    let cksum: u32 = hdr.iter().map(|&b| b as u32).sum();
    let cs = format!("{cksum:06o}\0 ");
    hdr[148..156].copy_from_slice(cs.as_bytes());
    out.extend_from_slice(&hdr);
}

fn build_tar_bytes(mirror_root: &Path, rels: &[(PathBuf, FileStamp)]) -> Vec<u8> {
    let mut out = Vec::new();
    for (rel, _) in rels {
        let abs = mirror_root.join(rel);
        let Ok(contents) = std::fs::read(&abs) else {
            continue;
        };
        let Ok(meta) = std::fs::metadata(&abs) else {
            continue;
        };
        let mtime = meta
            .modified()
            .ok()
            .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
            .map(|d| d.as_secs())
            .unwrap_or(0);
        #[cfg(unix)]
        let mode = {
            use std::os::unix::fs::PermissionsExt;
            meta.permissions().mode() & 0o7777
        };
        #[cfg(not(unix))]
        let mode = 0o644;

        let rel_str = rel.to_string_lossy().replace('\\', "/");
        let name_bytes = rel_str.as_bytes();
        if name_bytes.len() > 100 {
            let mut long_payload = name_bytes.to_vec();
            long_payload.push(0);
            write_tar_header(
                &mut out,
                b"././@LongLink",
                0o644,
                long_payload.len() as u64,
                0,
                b'L',
            );
            out.extend_from_slice(&long_payload);
            let pad = (512 - (long_payload.len() % 512)) % 512;
            out.resize(out.len() + pad, 0);
        }
        write_tar_header(&mut out, name_bytes, mode, contents.len() as u64, mtime, b'0');
        out.extend_from_slice(&contents);
        let pad = (512 - (contents.len() % 512)) % 512;
        out.resize(out.len() + pad, 0);
    }
    out.resize(out.len() + 1024, 0);
    out
}

fn collect_local_files(
    root: &Path,
    rel: &Path,
    skip_git: bool,
    out: &mut Vec<(PathBuf, FileStamp)>,
) {
    let abs = if rel.as_os_str().is_empty() {
        root.to_path_buf()
    } else {
        root.join(rel)
    };
    let Ok(rd) = std::fs::read_dir(&abs) else {
        return;
    };
    for item in rd.flatten() {
        let name = item.file_name();
        let child_rel = if rel.as_os_str().is_empty() {
            PathBuf::from(&name)
        } else {
            rel.join(&name)
        };
        if should_skip_rel(&child_rel, skip_git) {
            continue;
        }
        let Ok(ft) = item.file_type() else {
            continue;
        };
        if ft.is_dir() {
            collect_local_files(root, &child_rel, skip_git, out);
        } else if ft.is_file()
            && let Some(stamp) = local_stamp(&item.path())
        {
            out.push((child_rel, stamp));
        }
    }
}

/// Copies a Termux folder into an app-private workspace mirror using `tar` over the Termux bridge,
/// registers `<mirror>\t<termux>` in `mounts.tsv` for Git/LSP/terminal path mapping, and tracks it
/// for two-way sync.
pub fn materialize_termux_folder(termux_dir: &Path) -> Result<PathBuf, String> {
    let mirror_root = workspaces_root()?.join(termux_slug(termux_dir));
    std::fs::create_dir_all(&mirror_root)
        .map_err(|e| format!("Failed creating workspace dir: {e}"))?;

    let quoted = shell_quote(&termux_dir.to_string_lossy());
    let script = format!(
        "src={quoted}\n\
         [ -d \"$src\" ] || {{ echo \"Termux folder not found: $src\" >&2; exit 2; }}\n\
         tar --exclude='.git/objects' --exclude='target' --exclude='node_modules' \
         --exclude='.venv' --exclude='__pycache__' --exclude='.gradle' -C \"$src\" -cf - ."
    );
    let tar_bytes = run_termux_sh(&script, None, 45_000)?;
    let _unpacked = unpack_tar_into(&tar_bytes, &mirror_root, true, None)?;

    let mut all_files = Vec::new();
    collect_local_files(&mirror_root, Path::new(""), true, &mut all_files);
    let files_map: HashMap<PathBuf, FileStamp> = all_files.into_iter().collect();

    record_folder_mount(&mirror_root, termux_dir)?;
    let mirrors = MIRRORS.get_or_init(|| Mutex::new(HashMap::new()));
    mirrors.lock().unwrap_or_else(|e| e.into_inner()).insert(
        mirror_root.clone(),
        TermuxMirror {
            termux_root: termux_dir.to_path_buf(),
            files: files_map,
            last_pull: Instant::now(),
        },
    );
    Ok(mirror_root)
}

/// Copies a single Termux file into an app-private mirror and tracks edits so saves sync back to
/// Termux without requiring SAF grants.
pub fn materialize_termux_file(termux_file: &Path) -> Result<PathBuf, String> {
    let name = termux_file
        .file_name()
        .ok_or_else(|| "Invalid Termux file path".to_owned())?;
    let parent = termux_file.parent().unwrap_or_else(|| Path::new("/"));
    let local_dir = workspaces_root()?.join("single-files").join(termux_slug(parent));
    std::fs::create_dir_all(&local_dir)
        .map_err(|e| format!("Failed creating local mirror folder: {e}"))?;
    let local_path = local_dir.join(name);

    let script = format!("cat -- {}", shell_quote(&termux_file.to_string_lossy()));
    let bytes = run_termux_sh(&script, None, 15_000)?;
    std::fs::write(&local_path, &bytes)
        .map_err(|e| format!("Failed writing local copy {}: {e}", local_path.display()))?;

    if let Some(stamp) = local_stamp(&local_path) {
        let single = SINGLE_FILES.get_or_init(|| Mutex::new(HashMap::new()));
        single
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .insert(local_path.clone(), (termux_file.to_path_buf(), stamp));
    }
    record_single_file_mount(&local_path, termux_file);
    Ok(local_path)
}

fn ensure_persisted_mirrors_loaded() {
    let Ok(dir) = req_dir() else {
        return;
    };
    let mirrors = MIRRORS.get_or_init(|| Mutex::new(HashMap::new()));
    if let Ok(text) = std::fs::read_to_string(dir.join("mounts.tsv")) {
        let mut guard = mirrors.lock().unwrap_or_else(|e| e.into_inner());
        for line in text.lines() {
            let mut parts = line.split('\t');
            let (Some(mirror), Some(termux), third) = (parts.next(), parts.next(), parts.next())
            else {
                continue;
            };
            // 3-column rows carry SAF tree URIs managed by CoimanIdActivity.java.
            if third.is_some_and(|u| !u.trim().is_empty()) {
                continue;
            }
            let mirror_root = PathBuf::from(mirror.trim());
            let termux_root = PathBuf::from(termux.trim());
            if mirror_root.is_dir() && !guard.contains_key(&mirror_root) {
                let mut baseline = Vec::new();
                collect_local_files(&mirror_root, Path::new(""), true, &mut baseline);
                guard.insert(
                    mirror_root.clone(),
                    TermuxMirror {
                        termux_root,
                        files: baseline.into_iter().collect(),
                        last_pull: Instant::now()
                            .checked_sub(Duration::from_secs(10))
                            .unwrap_or_else(Instant::now),
                    },
                );
            }
        }
    }

    let single = SINGLE_FILES.get_or_init(|| Mutex::new(HashMap::new()));
    if let Ok(text) = std::fs::read_to_string(dir.join("file_mounts.tsv")) {
        let mut guard = single.lock().unwrap_or_else(|e| e.into_inner());
        for line in text.lines() {
            let mut parts = line.split('\t');
            let (Some(local_s), Some(termux_s)) = (parts.next(), parts.next()) else {
                continue;
            };
            let local_path = PathBuf::from(local_s.trim());
            let termux_path = PathBuf::from(termux_s.trim());
            if !guard.contains_key(&local_path)
                && let Some(stamp) = local_stamp(&local_path)
            {
                guard.insert(local_path, (termux_path, stamp));
            }
        }
    }
}

fn sync_one_folder_mirror(mirror_root: &Path, pull_remote: bool, timeout_ms: u64) {
    let (termux_root, prev_files, should_pull) = {
        let mirrors = MIRRORS.get_or_init(|| Mutex::new(HashMap::new()));
        let guard = mirrors.lock().unwrap_or_else(|e| e.into_inner());
        let Some(m) = guard.get(mirror_root) else {
            return;
        };
        (
            m.termux_root.clone(),
            m.files.clone(),
            pull_remote && m.last_pull.elapsed() >= Duration::from_secs(4),
        )
    };

    let mut current_files = Vec::new();
    collect_local_files(mirror_root, Path::new(""), true, &mut current_files);
    let current_map: HashMap<PathBuf, FileStamp> = current_files.iter().cloned().collect();

    let changed: Vec<(PathBuf, FileStamp)> = current_files
        .iter()
        .filter(|(rel, stamp)| prev_files.get(rel) != Some(stamp))
        .cloned()
        .collect();
    let deleted: Vec<PathBuf> = prev_files
        .keys()
        .filter(|rel| !current_map.contains_key(*rel))
        .cloned()
        .collect();

    if !changed.is_empty() {
        let tar_bytes = build_tar_bytes(mirror_root, &changed);
        if !tar_bytes.is_empty() {
            let cmd = format!(
                "mkdir -p {q} && tar -C {q} -xf -",
                q = shell_quote(&termux_root.to_string_lossy())
            );
            if run_termux_sh(&cmd, Some(&tar_bytes), timeout_ms).is_ok() {
                let mirrors = MIRRORS.get_or_init(|| Mutex::new(HashMap::new()));
                if let Some(m) = mirrors.lock().unwrap_or_else(|e| e.into_inner()).get_mut(mirror_root) {
                    for (rel, stamp) in changed {
                        m.files.insert(rel, stamp);
                    }
                }
            }
        }
        return;
    }

    if !deleted.is_empty() {
        let mut args = String::new();
        for rel in &deleted {
            args.push(' ');
            args.push_str(&shell_quote(&rel.to_string_lossy()));
        }
        let cmd = format!(
            "cd {} && rm -f --{}",
            shell_quote(&termux_root.to_string_lossy()),
            args
        );
        if run_termux_sh(&cmd, None, timeout_ms).is_ok() {
            let mirrors = MIRRORS.get_or_init(|| Mutex::new(HashMap::new()));
            if let Some(m) = mirrors.lock().unwrap_or_else(|e| e.into_inner()).get_mut(mirror_root) {
                for rel in deleted {
                    m.files.remove(&rel);
                }
            }
        }
        return;
    }

    if should_pull {
        let now_secs = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0);
        let since = now_secs.saturating_sub(6);
        let quoted = shell_quote(&termux_root.to_string_lossy());
        let cmd = format!(
            "src={quoted}\n\
             [ -d \"$src\" ] || exit 0\n\
             cd \"$src\" || exit 0\n\
             tmp=\"${{TMPDIR:-/data/data/com.termux/files/usr/tmp}}/coiman-pull-$$.list\"\n\
             find . \\( -path './.git/objects' -o -name target -o -name node_modules \
             -o -name .venv -o -name __pycache__ -o -name .gradle \\) -prune \
             -o -type f -newermt \"@{since}\" -print0 > \"$tmp\" 2>/dev/null\n\
             if [ -s \"$tmp\" ]; then tar -C \"$src\" --null -T \"$tmp\" -cf -; fi\n\
             rm -f \"$tmp\""
        );
        let pulled = run_termux_sh(&cmd, None, timeout_ms);
        let mirrors = MIRRORS.get_or_init(|| Mutex::new(HashMap::new()));
        if let Ok(bytes) = pulled {
            if !bytes.is_empty()
                && let Ok(updated) = unpack_tar_into(&bytes, mirror_root, false, Some(&prev_files))
                && let Some(m) = mirrors.lock().unwrap_or_else(|e| e.into_inner()).get_mut(mirror_root)
            {
                m.files.extend(updated);
            }
        }
        if let Some(m) = mirrors.lock().unwrap_or_else(|e| e.into_inner()).get_mut(mirror_root) {
            m.last_pull = Instant::now();
        }
    }
}

fn sync_single_files(timeout_ms: u64) {
    let snapshot: Vec<(PathBuf, PathBuf, FileStamp)> = {
        let single = SINGLE_FILES.get_or_init(|| Mutex::new(HashMap::new()));
        single
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .iter()
            .map(|(l, (r, s))| (l.clone(), r.clone(), *s))
            .collect()
    };
    for (local_path, termux_path, prev) in snapshot {
        let Some(curr) = local_stamp(&local_path) else {
            continue;
        };
        if curr == prev {
            continue;
        }
        let Ok(bytes) = std::fs::read(&local_path) else {
            continue;
        };
        let cmd = format!("cat > {}", shell_quote(&termux_path.to_string_lossy()));
        if run_termux_sh(&cmd, Some(&bytes), timeout_ms).is_ok() {
            let single = SINGLE_FILES.get_or_init(|| Mutex::new(HashMap::new()));
            if let Some(entry) = single
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .get_mut(&local_path)
            {
                entry.1 = curr;
            }
        }
    }
}

/// Synchronizes edited Termux mirror files back to Termux (and periodically pulls newer files from
/// Termux) on a background worker thread without blocking the UI.
pub fn sync_mounts_async() {
    if shim().is_none() {
        return;
    }
    let last = LAST_ASYNC_SYNC.get_or_init(|| Mutex::new(None));
    {
        let mut guard = last.lock().unwrap_or_else(|e| e.into_inner());
        if guard.is_some_and(|t| t.elapsed() < Duration::from_secs(2)) {
            return;
        }
        *guard = Some(Instant::now());
    }
    if SYNC_IN_FLIGHT.swap(true, Ordering::AcqRel) {
        return;
    }
    std::thread::spawn(|| {
        ensure_persisted_mirrors_loaded();
        let keys: Vec<PathBuf> = MIRRORS
            .get_or_init(|| Mutex::new(HashMap::new()))
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .keys()
            .cloned()
            .collect();
        for mirror_root in keys {
            sync_one_folder_mirror(&mirror_root, true, 12_000);
        }
        sync_single_files(10_000);
        SYNC_IN_FLIGHT.store(false, Ordering::Release);
    });
}

/// Pushes any local workspace changes back to Termux synchronously before backgrounding or exit.
pub fn sync_mounts_blocking() {
    if shim().is_none() {
        return;
    }
    ensure_persisted_mirrors_loaded();
    let keys: Vec<PathBuf> = MIRRORS
        .get_or_init(|| Mutex::new(HashMap::new()))
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .keys()
        .cloned()
        .collect();
    for mirror_root in keys {
        sync_one_folder_mirror(&mirror_root, false, 5_000);
    }
    sync_single_files(5_000);
}

/// Programs Termux is expected to provide. Keep this list to tools that finish on their own or
/// speak a line/pipe protocol (the language servers); a terminal is started through the shell
/// shim, not through this path.
const TOOLS: &[&str] = &[
    // Source control and project hosts.
    "git", "gh", "git-lfs", "lazygit", "ssh", "scp", "rsync",
    // Downloads, search and archives.
    "curl", "wget", "tar", "gzip", "gunzip", "xz", "unxz", "zstd", "unzip", "zip", "jq",
    "rg", "fd", "fzf", "diff", "patch",
    // Run buttons, tests and builds.
    "cargo", "rustc", "rustup", "rustfmt", "cargo-clippy", "clippy-driver", "python", "python3",
    "pip", "pip3", "uv", "poetry", "pytest", "ruff", "black", "mypy", "flake8",
    "node", "npm", "npx", "yarn", "pnpm", "bun", "deno", "tsx", "tsc", "prettier", "eslint", "biome",
    "go", "gofmt", "java", "javac", "jar", "mvn", "gradle", "gradlew", "kotlin", "kotlinc",
    "dotnet", "gleam", "dart", "flutter",
    "gcc", "g++", "cc", "c++", "clang", "clang++", "clang-format", "lldb", "gdb",
    "make", "cmake", "ninja", "ruby", "perl", "php", "lua", "sqlite3",
    "ffmpeg", "ffprobe", "openssl", "bash", "sh", "env",
    // Language servers (they stream JSON-RPC over the same relay).
    "rust-analyzer", "gopls", "pyright", "pyright-langserver", "basedpyright", "basedpyright-langserver",
    "pylsp", "jedi-language-server", "ruff-lsp",
    "clangd", "clangd-17", "clangd-18", "clangd-19", "clangd-20", "clangd-21",
    "typescript-language-server", "vtsls",
    "bash-language-server", "yaml-language-server",
    "vscode-json-language-server", "vscode-html-language-server",
    "vscode-css-language-server", "vscode-eslint-language-server",
    "taplo", "jdtls", "lua-language-server", "intelephense", "csharp-ls", "zls", "marksman",
    "kotlin-language-server", "lemminx",
    // Agent and developer tools.
    "opencode",
];

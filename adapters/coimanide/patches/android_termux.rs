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

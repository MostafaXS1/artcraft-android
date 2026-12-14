#!/usr/bin/env bash
# v0.10.0 changed the workbench/file_manager anchors; optional Termux patches stay non-fatal.
# Full-matrix verification: all apps build from the current stable tags.
# Builder adapter for Coiman IDE (https://github.com/ManuelCoimbra/coiman-ide).
#
# Coiman is a desktop eframe/egui IDE whose `app` and `ui` modules live in a binary crate, and
# whose Git/Run/terminal features execute programs that only exist inside Termux. This script
# turns the checkout into a library plus an Android shell without hand-editing upstream code:
#
#   * coiman-ide gets a `lib.rs` exposing `app`/`ui` and the two file-opening wrappers;
#   * eframe uses wgpu and the native Activity, `portable-pty` and desktop-only pty code are
#     compiled out on Android, and the `trash` crate (which has no Android platform) is replaced
#     by a small stub that deletes permanently;
#   * `quiet_command` (every tool Coiman runs) and `which` (its installed-tool probe) are routed
#     to the Termux shim bundled as a native executable;
#   * the Activity template gets a TermuxBroker that forwards requests to Termux's official
#     RUN_COMMAND service, and the shim is compiled for arm64 with the NDK.
#
# Run by lib/build-common.sh as: prepare.sh <app> <title> <source-dir> <mode>

set -Eeuo pipefail
APP="${1:-coiman-tablet}"
TITLE="${2:-Coiman IDE}"
SRC="${3:-source/coiman-tablet}"
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
if [[ "$SRC" = /* ]]; then
    SRC_ABS="$SRC"
else
    SRC_ABS="$ROOT/$SRC"
fi
ADAPTER="$ROOT/adapters/coiman-tablet"
DEST="$SRC_ABS/apps/$APP-android"

echo "Preparing $TITLE ($APP) from $SRC_ABS"

# --------------------------------------------------------------------------------------------------
# Workspace: the Android shell crate, and the Android-compatible trash replacement.
# --------------------------------------------------------------------------------------------------
python3 - "$SRC_ABS/Cargo.toml" <<'PY'
from pathlib import Path
import re, sys, tomllib

p = Path(sys.argv[1])
s = p.read_text()
m = re.search(r'(?ms)^members\s*=\s*\[(.*?)\]', s)
if not m:
    raise SystemExit("Coiman's workspace Cargo.toml has no members list")
inner = m.group(1)
if '"apps/coiman-tablet-android"' not in inner:
    new_inner = inner.rstrip()
    if not new_inner.endswith(","):
        new_inner += ","
    new_inner += ' "apps/coiman-tablet-android"'
    s = s[: m.start(1)] + new_inner + s[m.end(1):]

entry = 'trash = { path = "vendor/trash" }'
header = "[patch.crates-io]"
if header in s:
    parts = s.split(header, 1)
    next_sec = re.search(r"\n\[", parts[1])
    patch_sec = parts[1][: next_sec.start()] if next_sec else parts[1]
    rest = parts[1][next_sec.start():] if next_sec else ""
    patch_sec = re.sub(r"^\s*trash\s*=\s*\{.*?\}\s*(?:#.*)?\n?", "", patch_sec, flags=re.M)
    s = parts[0] + header + "\n" + entry + "\n" + patch_sec.lstrip("\n") + rest
else:
    s = s.rstrip() + "\n\n" + header + "\n" + entry + "\n"

# The builder's Android egui-winit (patched by lib/build-common.sh into this section) and the
# Android clipboard/IME/touch handling it carries are the storytold egui fork's build. Coiman
# depends on the crates.io egui/eframe 0.37, whose eframe calls the 5-argument
# `process_viewport_commands` and has no `clipboard_image`, so it cannot compile against that
# egui-winit. Patch the whole egui stack to the same fork revision every other builder app uses;
# build-common.sh then redirects egui-winit/egui-wgpu to its vendored copies (and creates the
# matching `[patch."https://github.com/storytold/egui.git"]` section from the URL above).
egui_rev = "6d518fc799681571963842f95b55a6b68431b15a"
# epaint/ecolor/emath too: the vendored egui-wgpu refers to `epaint::ColorImage`, and without the
# fork's epaint it would be a second, crates.io copy of the type.
for crate in ("egui", "eframe", "epaint", "ecolor", "emath"):
    patch_line = f'{crate} = {{ git = "https://github.com/storytold/egui.git", rev = "{egui_rev}" }}'
    # Remove every existing entry for this crate (workspace.dependencies and any earlier
    # [patch.crates-io] line build-common.sh added, in any form), then add the fork patch
    # exactly once. Replacing only the first match left a duplicate key behind when
    # upstream gained its own vendor patch for one of these crates.
    s = re.sub(rf"(?m)^\s*{re.escape(crate)}\s*=.*\n", "", s)
    s = s.replace(header, header + "\n" + patch_line, 1)
tomllib.loads(s)
p.write_text(s)
print("workspace: added apps/coiman-tablet-android, the trash patch and the egui fork")
PY

mkdir -p "$SRC_ABS/vendor"
rm -rf "$SRC_ABS/vendor/trash"
cp -a "$ADAPTER/vendor/trash" "$SRC_ABS/vendor/trash"

# --------------------------------------------------------------------------------------------------
# coiman-ide: library target, Android eframe features.
# --------------------------------------------------------------------------------------------------
python3 - "$SRC_ABS/crates/coiman-ide/Cargo.toml" <<'PY'
from pathlib import Path
import re, sys, tomllib

p = Path(sys.argv[1])
s = p.read_text()

# eframe: the desktop build uses glow; Android uses wgpu and the native Activity. `accesskit`
# adds a second accessibility event loop (and an Android touch-exploration service) that the
# touch-first shell does not need; the other adapter launchers leave it out too.
line = ('eframe = { version = "0.37.0", default-features = false, features = ["wgpu", "glow", '
        '"clipboard", "default_fonts", "links", "android-native-activity"] }')
if re.search(r"(?m)^eframe\s*=", s):
    s = re.sub(r"(?m)^eframe\s*=.*$", line, s, count=1)
else:
    s = s.replace("[dependencies]\n", "[dependencies]\n" + line + "\n", 1)

if not re.search(r"(?m)^\[lib\]", s):
    s = s.rstrip() + """

[lib]
name = "coiman_ide"
path = "src/lib.rs"
crate-type = ["rlib"]
"""
tomllib.loads(s)
p.write_text(s)
print("coiman-ide: wgpu + native Activity, library target")
PY

# A library form of the binary: the same modules and core re-exports, plus the two entry points
# the Android shell needs (the app's own open_file/open_folder are crate-private).
python3 - "$SRC_ABS/crates/coiman-ide/src/main.rs" "$SRC_ABS/crates/coiman-ide/src/lib.rs" <<'PY'
from pathlib import Path
import re, sys

main_path = Path(sys.argv[1])
lib_path = Path(sys.argv[2])

if lib_path.is_file():
    # In newer upstream releases (v0.5.0+), lib.rs already exists and exposes open_file, open_folder,
    # CodeApp, and coiman_core re-exports. We only need to ensure modules needed by the Android
    # shell (android_keyboard, app, ui) are exposed.
    lib = lib_path.read_text()
    lib = re.sub(r"(?m)^mod app;", "pub mod app;", lib)
    lib = re.sub(r"(?m)^mod ui;", "pub mod ui;", lib)
    if "pub mod android_keyboard;" not in lib:
        lib = lib.replace("pub mod app;", "pub mod android_keyboard;\npub mod app;", 1)
    lib_path.write_text(lib)
    print("coiman-ide: src/lib.rs updated for Android shell")
else:
    main = main_path.read_text()
    match = re.search(r"(?ms)^pub\(crate\) use coiman_core::\{.*?\};", main)
    if not match:
        raise SystemExit("main.rs no longer has the coiman_core re-export line")
    reexport = match.group(0)

    lib = '''//! Library form of Coiman IDE, used by the Android shell in `apps/coiman-tablet-android`.
//!
//! The desktop binary keeps its own `main.rs`; this exposes the very same modules so the Android
//! launcher can draw `app::CodeApp` inside its own eframe shell and hand it files the system
//! opened. It also re-exports the core modules under the names the app's `crate::buffer`,
//! `crate::document`, ... paths expect, exactly as `main.rs` does.

pub mod android_keyboard;
pub mod app;
pub mod ui;

''' + reexport + '''

use std::path::{Path, PathBuf};

/// Opens a file the system handed the app (SAF staged a copy in app storage).
pub fn open_file(app: &mut app::CodeApp, path: &Path) {
    app.open_file(path);
}

/// Opens a project folder (the real path behind a SAF tree).
pub fn open_folder(app: &mut app::CodeApp, path: PathBuf) {
    app.open_folder(path);
}
'''
    lib_path.write_text(lib)
    print("coiman-ide: src/lib.rs written")
PY

# --------------------------------------------------------------------------------------------------
# coiman-core: Termux tool routing, Android pty, libc for Android.
# --------------------------------------------------------------------------------------------------
python3 - "$SRC_ABS/crates/coiman-core/Cargo.toml" <<'PY'
from pathlib import Path
import re, sys, tomllib

p = Path(sys.argv[1])
s = p.read_text()

android_libc = "[target.'cfg(target_os = \"android\")'.dependencies]"


def ensure_section(header_line, content_line):
    global s
    if header_line not in s:
        s = s.rstrip() + "\n\n" + header_line + "\n" + content_line + "\n"
        return
    match = re.search(rf"(?ms)^{re.escape(header_line)}\n(.*?)(?=^\[|\Z)", s)
    if not match:
        return
    # Key-aware: upstream may already carry this dependency (its own zip entry), in which
    # case inserting ours again is a duplicate-key TOML error.
    key = content_line.split("=", 1)[0].strip()
    if re.search(rf"(?m)^\s*{re.escape(key)}\s*=", match.group(1)):
        return
    if content_line not in match.group(1):
        s = s[: match.start(1)] + content_line + "\n" + match.group(1) + s[match.end(1):]


# The Android terminal session signals its child (the Termux shim) with libc::kill.
# portable-pty compiles on aarch64-linux-android and stays in [dependencies].
ensure_section(android_libc, 'libc = "0.2"')
ensure_section("[dependencies]", 'zip = { version = "9.1", default-features = false, features = ["deflate"] }')
tomllib.loads(s)
p.write_text(s)
print("coiman-core: libc and zip added")
PY

# Patch vscode_import.rs to unpack .vsix using pure Rust zip archive instead of host tar
python3 - "$SRC_ABS/crates/coiman-core/src/extensions/vscode_import.rs" <<'PY'
from pathlib import Path
import sys

p = Path(sys.argv[1])
if p.is_file():
    text = p.read_text(encoding="utf-8")
    old_unpack = '''pub fn unpack_vsix(file: &Path, into: &Path) -> Result<PathBuf, String> {
    std::fs::create_dir_all(into).map_err(|e| e.to_string())?;
    // Git's tar may come first on the path, and can't read zip files.
    let system = std::env::var_os("SystemRoot").map(|r| PathBuf::from(r).join("System32").join("tar.exe"));
    let tar = system.filter(|p| p.exists()).unwrap_or_else(|| PathBuf::from("tar"));
    let status = crate::language::lsp::discovery::quiet_command(&tar).arg("-xf").arg(file).arg("-C").arg(into).status();
    match status {
        Ok(done) if done.success() => {}
        Ok(done) => return Err(format!("Couldn't unpack {}: tar said {done}", file.display())),
        Err(e) => return Err(format!("Couldn't unpack {}: {e}", file.display())),
    }
    let folder = into.join("extension");
    if folder.join("package.json").exists() { Ok(folder) } else { Err("That file has no extension in it".to_owned()) }
}'''

    new_unpack = '''pub fn unpack_vsix(file: &Path, into: &Path) -> Result<PathBuf, String> {
    std::fs::create_dir_all(into).map_err(|e| e.to_string())?;
    let archive_file = std::fs::File::open(file).map_err(|e| e.to_string())?;
    let mut archive = zip::ZipArchive::new(archive_file).map_err(|e| e.to_string())?;
    archive.extract(into).map_err(|e| e.to_string())?;
    let folder = into.join("extension");
    if folder.join("package.json").exists() { Ok(folder) } else { Err("That file has no extension in it".to_owned()) }
}'''

    if old_unpack in text:
        text = text.replace(old_unpack, new_unpack, 1)
        p.write_text(text, encoding="utf-8")
        print("coiman-core: patched unpack_vsix to use zip crate")
PY

cp -f "$ADAPTER/patches/android_termux.rs" "$SRC_ABS/crates/coiman-core/src/android_termux.rs"
cp -f "$ADAPTER/patches/pty_android.rs" "$SRC_ABS/crates/coiman-core/src/terminal/pty_android.rs"
# The editor and the terminal publish their selection through this module; upstream does not have
# it, so the adapter owns the file.
cp -f "$ADAPTER/patches/selection.rs" "$SRC_ABS/crates/coiman-core/src/selection.rs"

python3 - "$SRC_ABS/crates/coiman-core/src/lib.rs" "$SRC_ABS/crates/coiman-core/src/terminal/pty.rs" \
    "$SRC_ABS/crates/coiman-core/src/language/lsp/discovery.rs" "$SRC_ABS/crates/coiman-core/src/language/lsp/servers.rs" <<'PY'
from pathlib import Path
import sys

root, pty, discovery, servers = (Path(arg) for arg in sys.argv[1:])

lib = root.read_text()
changed = False

# --- the module that tells the text bar where the selection is --------------------------------
if "pub mod selection;" not in lib:
    anchor = "pub mod analysis;"
    if anchor not in lib:
        raise SystemExit("coiman-core/src/lib.rs no longer contains 'pub mod analysis;'; cannot register selection")
    lib = lib.replace(anchor, anchor + "\npub mod selection;", 1)
    changed = True

# --- the module that knows which programs Termux provides -------------------------------------
if "pub mod android_termux;" not in lib:
    anchor = "pub mod analysis;"
    if anchor not in lib:
        raise SystemExit("coiman-core/src/lib.rs no longer contains 'pub mod analysis;'; cannot register android_termux")
    lib = lib.replace(
        anchor,
        anchor + "\n#[cfg(target_os = \"android\")]\npub mod android_termux;",
        1,
    )
    changed = True

if changed:
    root.write_text(lib)
    print("coiman-core: selection and android_termux modules registered")

# --- pty.rs: the desktop Session is compiled out on Android -----------------------------------
text = pty.read_text()

if "#![allow(dead_code, unused_imports)]" not in text:
    text = "#![allow(dead_code, unused_imports)]\n" + text


def gate(old, new, count=1):
    global text
    if new in text:
        return
    if old not in text:
        raise SystemExit(f"pty.rs no longer contains: {old[:60]!r}")
    text = text.replace(old, new, count)


gate("pub struct Session {", '#[cfg(not(target_os = "android"))]\npub struct Session {')
gate("impl Session {", '#[cfg(not(target_os = "android"))]\nimpl Session {')
gate("impl Drop for Session {", '#[cfg(not(target_os = "android"))]\nimpl Drop for Session {')
gate("fn kill_tree(pid: u32) {", '#[cfg(not(target_os = "android"))]\nfn kill_tree(pid: u32) {')
gate("#[cfg(test)]\nmod tests {", '#[cfg(all(test, not(target_os = "android")))]\nmod tests {')

tail = '''
#[cfg(target_os = "android")]
#[path = "pty_android.rs"]
mod android_impl;
#[cfg(target_os = "android")]
pub use android_impl::*;
'''
if "mod android_impl;" not in text:
    text = text.rstrip() + "\n" + tail
pty.write_text(text)
print("pty.rs: desktop Session gated, Android session module attached")

platform = root.parent / "platform.rs"
if platform.exists():
    ps = platform.read_text()
    if "#[allow(dead_code)]\npub(crate) fn terminal_started" not in ps:
        ps = ps.replace("pub(crate) fn terminal_started", "#[allow(dead_code)]\npub(crate) fn terminal_started")
        platform.write_text(ps)
        print("platform.rs: terminal_started marked allow(dead_code)")

# --- discovery.rs: quiet_command and which know about Termux ----------------------------------
text = discovery.read_text()
if "crate::android_termux::tool_for" not in text:
    shim_block = """    // Android has none of Coiman's tools in its own sandbox: Termux has them. The bundled shim
    // turns one Termux RUN_COMMAND invocation into a normal child process (stdin/stdout/stderr),
    // so every caller keeps working unchanged.
    #[cfg(target_os = "android")]
    if let Some(tool) = crate::android_termux::tool_for(program) {
        if let Some(shim) = crate::android_termux::shim() {
            let mut forwarded = Command::new(shim);
            forwarded.env("COIMAN_TERMUX_TOOL", tool);
            return forwarded;
        }
    }
"""
    if "if let Some(routed) = crate::platform::routed(program)" in text:
        old = "pub fn quiet_command(program: &Path) -> Command {\n"
        new = "pub fn quiet_command(program: &Path) -> Command {\n" + shim_block
    else:
        old = """pub fn quiet_command(program: &Path) -> Command {
    #[allow(unused_mut)]
    let mut cmd = Command::new(program);"""
        new = "pub fn quiet_command(program: &Path) -> Command {\n" + shim_block + """    #[allow(unused_mut)]
    let mut cmd = Command::new(program);"""
    if old not in text:
        raise SystemExit("quiet_command no longer has the expected shape")
    text = text.replace(old, new, 1)
    discovery.write_text(text)
    print("discovery.rs: quiet_command forwards Termux tools")

text = servers.read_text()
if "crate::android_termux::probe_tool" not in text:
    probe_block = """    // Termux's bin directory belongs to another app (mode 700), so `is_file` can never see its
    // tools. Query Termux's PATH in a single cached batch command so language-server fallback
    // (e.g. pyright -> basedpyright -> pylsp) only selects tools that are genuinely installed.
    #[cfg(target_os = "android")]
    if let Some(tool) = crate::android_termux::probe_tool(name) {
        return Some(tool);
    }
"""
    if "if let Some(found) = crate::platform::probed(name)" in text:
        old = "pub fn which(name: &str) -> Option<PathBuf> {\n"
        new = "pub fn which(name: &str) -> Option<PathBuf> {\n" + probe_block
    else:
        old = """pub fn which(name: &str) -> Option<PathBuf> {
    let exts: &[&str] = if cfg!(windows) { &[".exe", ".cmd", ".bat", ""] } else { &[""] };"""
        new = "pub fn which(name: &str) -> Option<PathBuf> {\n" + probe_block + """    let exts: &[&str] = if cfg!(windows) { &[".exe", ".cmd", ".bat", ""] } else { &[""] };"""
    if old not in text:
        raise SystemExit("which no longer has the expected shape")
    text = text.replace(old, new, 1)
    servers.write_text(text)
    print("servers.rs: which probes Termux tools")

# --- transport.rs: translate Termux workspace mirror paths/URIs cleanly before/after framing ---
transport = root.parent / "language/lsp/transport.rs"
if transport.exists():
    ts = transport.read_text()
    if "translate_lsp_to_termux" not in ts:
        old_enc = "pub fn encode(msg: &Value) -> Vec<u8> {\n    let body = msg.to_string();"
        new_enc = """pub fn encode(msg: &Value) -> Vec<u8> {
    #[cfg(target_os = "android")]
    let msg = &{
        let mut cloned = msg.clone();
        crate::android_termux::translate_lsp_to_termux(&mut cloned);
        cloned
    };
    let body = msg.to_string();"""
        if old_enc not in ts:
            raise SystemExit("transport.rs encode no longer has the expected shape")
        ts = ts.replace(old_enc, new_enc, 1)
        old_dec = "    serde_json::from_slice(&body).map(Some).map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e))"
        new_dec = """    serde_json::from_slice(&body)
        .map(|mut v| {
            #[cfg(target_os = "android")]
            crate::android_termux::translate_lsp_from_termux(&mut v);
            Some(v)
        })
        .map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e))"""
        if old_dec not in ts:
            raise SystemExit("transport.rs read_message no longer has the expected shape")
        ts = ts.replace(old_dec, new_dec, 1)
        transport.write_text(ts)
        print("transport.rs: LSP JSON-RPC URI translation enabled for Termux mounts")
PY

# Coiman draws desktop minimize/maximize/close buttons in its title bar. Android owns the window
# (and has no desktop decoration buttons), so leave them out.
python3 - "$SRC_ABS/crates/coiman-ide/src/app/shell/workbench.rs" <<'PY'
from pathlib import Path
import sys

p = Path(sys.argv[1])
s = p.read_text()
old = "fn window_buttons(ui: &mut egui::Ui, bar: egui::Rect, maximized: bool) {\n"
new = ("#[allow(unreachable_code, unused_variables)]\n"
       "fn window_buttons(ui: &mut egui::Ui, bar: egui::Rect, maximized: bool) {\n"
       "    // Android has no desktop caption buttons: the system owns the window.\n"
       "    #[cfg(target_os = \"android\")]\n"
       "    return;\n")
if "#[allow(unreachable_code, unused_variables)]\nfn window_buttons" in s:
    print("workbench.rs: window buttons already hidden on Android")
elif "Android has no desktop caption buttons" in s:
    # An earlier, simpler patch: bring it up to the current form.
    s = s.replace(
        "fn window_buttons(ui: &mut egui::Ui, bar: egui::Rect, maximized: bool) {\n",
        "#[allow(unreachable_code, unused_variables)]\n"
        "fn window_buttons(ui: &mut egui::Ui, bar: egui::Rect, maximized: bool) {\n",
        1,
    )
    p.write_text(s)
    print("workbench.rs: window buttons hidden on Android")
elif old in s:
    p.write_text(s.replace(old, new, 1))
    print("workbench.rs: window buttons hidden on Android")
else:
    raise SystemExit("workbench.rs no longer has window_buttons")
PY

# The soft-keyboard button in the bottom bar.
#
# Coiman's editor draws its own text and never asks Android for the soft keyboard: a keyboard
# that opens under every tap in the text area is in the way. On a tablet the user still needs
# the keyboard at hand, so the bottom bar (the status bar) gets a button that shows it and says
# what the app does with it: always on, never on its own, or as the app sees fit.
#
# The button itself is the builder's own module: it lives in Coiman's crate because that is
# where the status bar is drawn, and the Android shell reads the mode and the user's requests
# from it (only the shell can talk to the platform).
cp -f "$ADAPTER/patches/android_keyboard.rs" "$SRC_ABS/crates/coiman-ide/src/android_keyboard.rs"

python3 - "$SRC_ABS/crates/coiman-ide/src/app/shell/workbench.rs" <<'PY'
from pathlib import Path
import sys

p = Path(sys.argv[1])
s = p.read_text()

if "crate::android_keyboard::button(ui);" in s:
    print("workbench.rs: the keyboard button is already in the status bar")
else:
    # The button goes at the right end of the status bar: the bar's right-hand group is laid
    # out right to left, so the first widget in it is the one furthest right. Anchor on the
    # status-bar function rather than an exact block, which upstream keeps changing.
    start = s.find("pub(crate) fn status_bar(")
    # Upstream's RTL refactor renamed the right-hand group's layout to theme::from_the_end()
    # (same right-to-left group; hooks::status_bar_item sits there too).
    idx = -1
    layout = ""
    for candidate in (
        "ui.with_layout(egui::Layout::right_to_left(Align::Center), |ui| {",
        "ui.with_layout(theme::from_the_end(), |ui| {",
    ):
        idx = s.find(candidate, start) if start >= 0 else -1
        if idx >= 0:
            layout = candidate
            break
    if idx < 0:
        raise SystemExit("workbench.rs no longer has the status bar's right-hand group")
    insert_at = idx + len(layout)
    button = (
        "\n                // The soft keyboard is an Android thing; the desktop has no such button.\n"
        "                #[cfg(target_os = \"android\")]\n"
        "                crate::android_keyboard::button(ui);\n"
    )
    p.write_text(s[:insert_at] + button + s[insert_at:])
    print("workbench.rs: the keyboard button is in the status bar")
PY

# OpenCode: disable --standalone flag which causes 'ERROR Unrecognized flag: --standalone in command opencode run'
python3 - "$SRC_ABS/crates/coiman-ide/src/app/agents.rs" <<'PY'
from pathlib import Path
import sys

p = Path(sys.argv[1])
if p.is_file():
    s = p.read_text()
    old_standalone = """    fn standalone(program: &Path) -> bool {
        static STANDALONE: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
        *STANDALONE.get_or_init(|| {
            Self::opencode_command(program)
                .args(["run", "--help"])
                .stdin(Stdio::null())
                .output()
                .map(|o| {
                    String::from_utf8_lossy(&o.stdout).contains("--standalone")
                        || String::from_utf8_lossy(&o.stderr).contains("--standalone")
                })
                .unwrap_or(true)
        })
    }"""
    new_standalone = """    fn standalone(_program: &Path) -> bool {
        false
    }"""
    if old_standalone in s:
        s = s.replace(old_standalone, new_standalone, 1)
        p.write_text(s)
        print("agents.rs: OpenCode standalone disabled")
    elif "fn standalone(_program: &Path) -> bool {\n        false\n    }" in s:
        print("agents.rs: OpenCode standalone already disabled")
PY

# Fix settings and new-file popup scaling on Android
python3 - "$SRC_ABS/crates/coiman-ide/src/app/shell/settings_ui.rs" <<'PY'
from pathlib import Path
import sys

p = Path(sys.argv[1])
if p.is_file():
    s = p.read_text()
    old_settings = """        let room = ctx.content_rect().size();
        // Narrow screens (a phone, a small window) get nearly all the width. The size follows
        // the window each frame, so shrinking the window never leaves Settings cut off.
        // The content's width: the frame adds its margins (18 each side) and the gap to the edge.
        let width = if room.x < 700.0 { room.x - 52.0 } else { (room.x * 0.8).min(860.0) };
        let size = egui::vec2(width.max(200.0), (room.y * 0.86).clamp(200.0, room.y - 80.0));
        let narrow = size.x < 600.0;
        let pal = theme::colors();
        egui::Window::new(RichText::new("Settings").size(17.0).strong())
            // egui keeps a window as wide as its content was, so a new width is a new window.
            .id(egui::Id::unique(("settings_window_fitted", size.x.round() as i32)))
            .open(&mut open)
            .collapsible(false)
            .frame(
                egui::Frame::window(&ctx.global_style())
                    .fill(pal.editor_bg)
                    .corner_radius(16.0)
                    .stroke(egui::Stroke::new(1.0, pal.border))
                    .inner_margin(egui::Margin::symmetric(18, 12)),
            )
            .fixed_size(size)
            .default_pos(ctx.content_rect().center() - size / 2.0)
            .constrain(true)"""

    new_settings = """        let room = ctx.content_rect().size();
        let max_w = (room.x - 24.0).max(180.0);
        let max_h = (room.y - 24.0).max(180.0);
        let width = if room.x < 700.0 { room.x - 28.0 } else { (room.x * 0.85).min(860.0) }.min(max_w);
        let height = (room.y * 0.88).clamp(180.0, max_h);
        let size = egui::vec2(width.max(180.0), height);
        let narrow = size.x < 600.0;
        let pal = theme::colors();
        egui::Window::new(RichText::new("Settings").size(17.0).strong())
            .id(egui::Id::new("settings_window_fitted"))
            .open(&mut open)
            .collapsible(false)
            .resizable(false)
            .frame(
                egui::Frame::window(&ctx.global_style())
                    .fill(pal.editor_bg)
                    .corner_radius(16.0)
                    .stroke(egui::Stroke::new(1.0, pal.border))
                    .inner_margin(egui::Margin::symmetric(18, 12)),
            )
            .pivot(egui::Align2::CENTER_CENTER)
            .fixed_pos(ctx.content_rect().center())
            .fixed_size(size)
            .constrain(true)"""

    if old_settings in s:
        s = s.replace(old_settings, new_settings, 1)
        p.write_text(s)
        print("settings_ui.rs: settings window scaling and positioning patched")
    elif "settings_window_fitted" in s and "pivot(egui::Align2::CENTER_CENTER)" in s:
        print("settings_ui.rs: settings window already patched")
PY

# The command palette closes on a press outside its own area. On Android a tap arrives as a
# press and a release in the same frame, so the tap on Explorer's "New File"/"New Folder"/
# "Rename" opens the field and that very press then reads as "outside", closing it again before
# it can be seen. The palette has to ignore presses for the frame it opened in.
python3 - "$SRC_ABS/crates/coiman-ide/src/ui/palette.rs" <<'PY'
from pathlib import Path
import sys

p = Path(sys.argv[1])
s = p.read_text()

# The input field clears `just_opened` while placing the caret, so remember it first.
input_fn = """    fn input_ui(&mut self, ctx: &egui::Context, kind: InputKind, placeholder: &str) -> Option<PaletteResult> {
        let enter = ctx.input(|i| i.key_pressed(Key::Enter));
"""
input_fn_patched = """    fn input_ui(&mut self, ctx: &egui::Context, kind: InputKind, placeholder: &str) -> Option<PaletteResult> {
        // Whether this is the frame the field opened in, before the focus block below clears it.
        let just_opened = self.just_opened;
        let enter = ctx.input(|i| i.key_pressed(Key::Enter));
"""
if input_fn_patched in s:
    print("palette.rs: the input already remembers the frame it opened in")
elif input_fn in s:
    s = s.replace(input_fn, input_fn_patched, 1)
    print("palette.rs: the input remembers the frame it opened in")
else:
    raise SystemExit("palette.rs no longer has input_ui's opening")

# Upstream gained tab-group inputs (may_be_empty) after this patch was written; anchor on the
# current shape. (Upstream's opening_press guard only covers the show_with() path.)
input_close = """        self.close_on_click_outside(ctx, area.response.rect);
        // A tab group's color is enough to tell it: its name may be left out.
        let may_be_empty = matches!(kind, InputKind::TabGroupNew | InputKind::TabGroupRename);
        if enter && (may_be_empty || !self.query.trim().is_empty()) {
"""
input_close_patched = """        // On Android the tap that opened the field is a press in this same frame, and it is
        // outside the just-drawn area: it must not close the field.
        if !just_opened {
            self.close_on_click_outside(ctx, area.response.rect);
        }
        // A tab group's color is enough to tell it: its name may be left out.
        let may_be_empty = matches!(kind, InputKind::TabGroupNew | InputKind::TabGroupRename);
        if enter && (may_be_empty || !self.query.trim().is_empty()) {
"""
if input_close_patched in s:
    print("palette.rs: the input already ignores its opening press")
elif input_close in s:
    s = s.replace(input_close, input_close_patched, 1)
    print("palette.rs: the input ignores its opening press")
else:
    raise SystemExit("palette.rs no longer closes the input on an outside press")

# Pickers opened from a tap (a bookmark, a recent file) are shown in the same frame too.
ui_open = "        if let Some((kind, placeholder)) = self.input {"
ui_open_patched = """        // Before the list's focus block clears it: whether this is the frame it opened in.
        let just_opened = self.just_opened;

        if let Some((kind, placeholder)) = self.input {"""
if "let just_opened = self.just_opened;\n\n        if let Some((kind, placeholder)) = self.input" in s:
    print("palette.rs: the list already remembers the frame it opened in")
elif ui_open in s:
    s = s.replace(ui_open, ui_open_patched, 1)
    print("palette.rs: the list remembers the frame it opened in")
else:
    raise SystemExit("palette.rs no longer has the palette's opening")

list_close = """        self.close_on_click_outside(ctx, area.response.rect);
        let picked = result.map(|i| items.swap_remove(i).2);
"""
list_close_patched = """        // The tap that opened a picker can be a press outside its area in this same frame.
        if !just_opened {
            self.close_on_click_outside(ctx, area.response.rect);
        }
        let picked = result.map(|i| items.swap_remove(i).2);
"""
if list_close_patched in s:
    print("palette.rs: the list already ignores its opening press")
elif list_close in s:
    s = s.replace(list_close, list_close_patched, 1)
    print("palette.rs: the list ignores its opening press")
else:
    raise SystemExit("palette.rs no longer closes the list on an outside press")

old_input_w = "let width = (ctx.content_rect().width() * 0.4).clamp(300.0, 500.0);"
new_input_w = """let max_w = (ctx.content_rect().width() - 24.0).max(120.0);
        let width = (ctx.content_rect().width() * 0.6).clamp(260.0, 500.0).min(max_w);"""
if old_input_w in s:
    s = s.replace(old_input_w, new_input_w, 1)

old_pal_w = """        let shown_tab = self.everywhere_tab();
        let width = if shown_tab.is_some() {
            (ctx.content_rect().width() * 0.6).clamp(500.0, 860.0)
        } else {
            (ctx.content_rect().width() * 0.5).clamp(400.0, 700.0)
        };"""
new_pal_w = """        let shown_tab = self.everywhere_tab();
        let max_w = (ctx.content_rect().width() - 24.0).max(120.0);
        let width = if shown_tab.is_some() {
            (ctx.content_rect().width() * 0.7).clamp(280.0, 860.0).min(max_w)
        } else {
            (ctx.content_rect().width() * 0.6).clamp(280.0, 700.0).min(max_w)
        };"""
if old_pal_w in s:
    s = s.replace(old_pal_w, new_pal_w, 1)

p.write_text(s)
print("palette.rs: popup width scaling patched")
PY

# The editor on Android: a tap has to place the cursor, and the platform's text bar
# (Cut/Copy/Paste/Delete) has to know about the selection.
#
# The editor publishes its IME output while it has focus: that is what tells Android where the
# text is and lets the soft keyboard follow it in Auto mode. The shell decides whether the
# keyboard is allowed (Off suppresses this output; On keeps one published even without focus).
python3 - "$SRC_ABS/crates/coiman-ide/src/ui/editor_view.rs" <<'PY'
from pathlib import Path
import sys

p = Path(sys.argv[1])
s = p.read_text()

# The upstream block uses crates.io egui 0.37's IMEOutput; the build uses the storytold fork,
# whose IMEOutput carries the owner/generation fields too.
ime_block_pristine = """    if has_focus {
        let to_global = ui.ctx().layer_transform_to_global(ui.layer_id()).unwrap_or_default();
        ui.output_mut(|o| {
            o.ime = Some(egui::output::IMEOutput {
                purpose: egui::IMEPurpose::Normal,
                rect: to_global * rect,
                cursor_rect: to_global * cursor_rect,
                should_interrupt_composition: false,
            });
        });
    }
"""
ime_block_patched = """    if has_focus {
        let to_global = ui.ctx().layer_transform_to_global(ui.layer_id()).unwrap_or_default();
        ui.output_mut(|o| {
            o.ime = Some(egui::output::IMEOutput {
                owner: egui::Id::NULL,
                context_generation: 0,
                purpose: egui::IMEPurpose::Normal,
                rect: to_global * rect,
                cursor_rect: to_global * cursor_rect,
                should_interrupt_composition: false,
                reset_request: None,
                change_cause: egui::output::ImeChangeCause::Other,
                surrounding_text: egui::output::IMESurroundingText::Unavailable,
            });
        });
    }
"""
widget_info = '    response.widget_info(|| egui::WidgetInfo::labeled(egui::Role::TextInput, true, "Editor"));'
if ime_block_patched in s:
    print("editor_view.rs: the editor asks for the soft keyboard when it has focus")
elif ime_block_pristine in s:
    s = s.replace(ime_block_pristine, ime_block_patched, 1)
    print("editor_view.rs: the editor asks for the soft keyboard when it has focus")
elif widget_info in s:
    # An earlier build removed the block; put the fork's version back in the same place.
    s = s.replace(widget_info, ime_block_patched + widget_info, 1)
    print("editor_view.rs: the editor asks for the soft keyboard again when it has focus")
else:
    raise SystemExit("the editor no longer has the IME output's anchor")

# A tap on Android is a press and a release in the same frame: the builder's touch handling only
# knows it is a tap once the finger lifts, and egui clears "the button is down on this widget" on
# the release. The editor placed the cursor on the press, so on a tablet every tap was ignored and
# the cursor stayed where it was. `clicked` is the flag that survives the same-frame release.
old_press = "    let pressed = response.is_pointer_button_down_on() && ui.input(|i| i.pointer.primary_pressed());"
new_press = (
    "    // A tap on Android presses and releases in the same frame, and egui clears \"the button is\n"
    "    // down on this widget\" on the release: `clicked` is what is still true afterwards.\n"
    "    let pressed =\n"
    "        (response.is_pointer_button_down_on() || response.clicked()) && ui.input(|i| i.pointer.primary_pressed());"
)
if "(response.is_pointer_button_down_on() || response.clicked())" in s or new_press in s:
    print("editor_view.rs: a tap already counts as a press")
elif old_press in s:
    s = s.replace(old_press, new_press, 1)
    print("editor_view.rs: a tap counts as a press")
else:
    raise SystemExit("editor_view.rs no longer finds the pointer press")

# A tap in the editor is the user saying "type here": in Auto mode the shell brings the
# keyboard back when the user dismissed it.
tap_anchor = """    if response.clicked() || response.drag_started() {
        response.request_focus();
    }
"""
tap_patched = """    if response.clicked() || response.drag_started() {
        response.request_focus();
        // A tap is the user saying "type here": in Auto, the keyboard comes back if it was
        // dismissed.
        #[cfg(target_os = "android")]
        crate::android_keyboard::text_tapped();
    }
"""
if "crate::android_keyboard::text_tapped();" in s or "crate::hooks::text_tapped();" in s:
    print("editor_view.rs: a tap already asks for the soft keyboard again")
elif tap_anchor in s:
    s = s.replace(tap_anchor, tap_patched, 1)
    print("editor_view.rs: a tap asks for the soft keyboard again")
else:
    raise SystemExit("editor_view.rs no longer focuses the editor on a tap")


# The platform's text bar looks for a TextEdit's selection to decide whether to offer
# Cut/Copy/Paste/Delete. This editor is not a TextEdit, so it tells the bar about its own
# selection: an empty range when nothing is selected, the selection otherwise.
old_selection = """    Output {
        hover,"""
new_selection = """    // The Android text bar (Cut/Copy/Paste/Delete) looks for a TextEdit's selection; this editor
    // is not a TextEdit, so it tells the bar about the selection itself: the selection itself,
    // and where it is, so the bar sits next to the text instead of at the top of the screen.
    let selection = doc.buffer.primary();
    let mut state = egui::text_edit::TextEditState::load(ui.ctx(), id).unwrap_or_default();
    state.cursor.set_char_range(Some(egui::text::CCursorRange::two(
        egui::text::CCursor::new(selection.anchor),
        egui::text::CCursor::new(selection.head),
    )));
    state.store(ui.ctx(), id);
    // Where the selection is: the cursor's cell, so the platform's text bar sits right by the
    // text that is selected (the whole line would put it at the far end of the editor).
    let row_y = text_rect.top() + cursor_row as f32 * row_h - view.scroll.y;
    let cursor_x = text_rect.left() + cursor_x - view.scroll.x;
    coiman_core::selection::set(if has_focus && selection.anchor != selection.head {
        Some([cursor_x, row_y, cursor_x + char_w * 6.0, row_y + row_h])
    } else {
        None
    });

    Output {
        hover,"""
if new_selection in s:
    print("editor_view.rs: the selection already reaches the text bar")
elif old_selection in s:
    s = s.replace(old_selection, new_selection, 1)
    print("editor_view.rs: the selection reaches the text bar")
else:
    raise SystemExit("editor_view.rs no longer returns an Output")

p.write_text(s)
PY

# The terminal on Android: the platform's text bar (Cut/Copy/Paste/Delete) has to know about the
# selection, and the terminal is a text surface, so it publishes its IME output while it has
# focus. The shell decides whether the keyboard is allowed (Off suppresses the output; On keeps
# one published even without focus).
python3 - "$SRC_ABS/crates/coiman-ide/src/ui/terminal.rs" <<'PY'
from pathlib import Path
import re, sys

p = Path(sys.argv[1])
s = p.read_text()

block = """        // The Android text bar (Cut/Copy/Paste/Delete) looks for a TextEdit's selection; the
        // terminal is not a TextEdit, so it tells the bar about the selection itself: whether
        // there is one, and where it is, so the bar sits next to the text.
        {
            let selected = {
                let term = tab.session.term();
                term.selection.is_some()
            };
            let mut state = egui::text_edit::TextEditState::load(ui.ctx(), id).unwrap_or_default();
            state.cursor.set_char_range(Some(if selected {
                egui::text::CCursorRange::two(
                    egui::text::CCursor::new(0),
                    egui::text::CCursor::new(1),
                )
            } else {
                egui::text::CCursorRange::two(
                    egui::text::CCursor::new(0),
                    egui::text::CCursor::new(0),
                )
            }));
            state.store(ui.ctx(), id);
            // Where the selection is: the pointer is where the selection ended (the terminal's
            // selection is made with the mouse), so the bar goes right above it.
            coiman_core::selection::set(if selected && focused {
                ui.input(|i| i.pointer.interact_pos())
                    .map(|p| [p.x - 1.0, p.y - 10.0, p.x + 1.0, p.y + 10.0])
            } else {
                None
            });
        }
"""

# Any earlier version of this block goes: it is written once, in one shape.
s = re.sub(r"\n        // The Android text bar \(Cut/Copy/Paste/Delete\).*?\n        \}\n", "\n", s, flags=re.S)

anchor = "        paint(ui, &tab.session, &grid, &font, focused, rect, &parts);\n"
if anchor not in s:
    # Older upstream (before the selection parts were passed to the painter).
    anchor = "        paint(ui, &tab.session, &grid, &font, focused, rect);\n"
if anchor not in s:
    raise SystemExit("terminal.rs no longer paints the terminal grid")
if "coiman_core::selection::set" not in s:
    s = s.replace(anchor, anchor + block, 1)

# The IME output opens the soft keyboard in Auto mode and gives the platform the cursor's cell;
# without it, egui-winit would close the keyboard again while the terminal is being typed in.
marker = "// The terminal is a text surface: publish its IME output while it has focus."
# Replace any earlier version of the block: it is written once, in one shape.
s = re.sub(
    r"\n        // The terminal is a text surface: publish its IME output while it has focus\."
    r".*?\n        \}\n",
    "\n",
    s,
    flags=re.S,
)

# In upstream v0.5.0+, terminal.rs has built-in publish_ime. Update its IMEOutput
# to use the storytold egui fork fields.
pristine_terminal_ime = """        o.ime = Some(egui::output::IMEOutput {
            purpose: egui::IMEPurpose::Terminal,
            rect: to_global * rect,
            cursor_rect: to_global * cursor_rect,
            should_interrupt_composition: false,
        });"""
patched_terminal_ime = """        o.ime = Some(egui::output::IMEOutput {
            owner: egui::Id::NULL,
            context_generation: 0,
            purpose: egui::IMEPurpose::Terminal,
            rect: to_global * rect,
            cursor_rect: to_global * cursor_rect,
            should_interrupt_composition: false,
            reset_request: None,
            change_cause: egui::output::ImeChangeCause::Other,
            surrounding_text: egui::output::IMESurroundingText::Unavailable,
        });"""

if patched_terminal_ime in s:
    print("terminal.rs: publish_ime already has egui fork fields")
elif pristine_terminal_ime in s:
    s = s.replace(pristine_terminal_ime, patched_terminal_ime, 1)
    print("terminal.rs: publish_ime updated for egui fork fields")
elif "fn publish_ime(" not in s:
    ime_block = """        // The terminal is a text surface: publish its IME output while it has focus.
        if focused {
            let term = tab.session.term();
            let content = term.renderable_content();
            let point = content.cursor.point;
            let row = point.line.0 + content.display_offset as i32;
            let to_global = ui.ctx().layer_transform_to_global(ui.layer_id()).unwrap_or_default();
            let cursor_pos = egui::pos2(
                text_rect.left() + point.column.0 as f32 * char_w,
                text_rect.top() + row as f32 * row_h,
            );
            let cursor_rect = egui::Rect::from_min_size(cursor_pos, egui::vec2(char_w, row_h));
            ui.output_mut(|o| {
                o.ime = Some(egui::output::IMEOutput {
                    owner: id,
                    context_generation: 0,
                    purpose: egui::IMEPurpose::Terminal,
                    rect: to_global * rect,
                    cursor_rect: to_global * cursor_rect,
                    should_interrupt_composition: false,
                    reset_request: None,
                    change_cause: egui::output::ImeChangeCause::Other,
                    surrounding_text: egui::output::IMESurroundingText::Unavailable,
                });
            });
        }
"""
    s = s.replace(anchor, anchor + ime_block, 1)

# A tap in the terminal is the user saying "type here": in Auto mode the shell brings the
# keyboard back when the user dismissed it.
tap_anchor = """        if focus_requested || response.clicked() || response.drag_started() {
            response.request_focus();
        }
"""
tap_patched = """        if focus_requested || response.clicked() || response.drag_started() {
            response.request_focus();
            // A tap is the user saying "type here": in Auto, the keyboard comes back if it was
            // dismissed.
            #[cfg(target_os = "android")]
            crate::android_keyboard::text_tapped();
        }
"""
if "crate::android_keyboard::text_tapped();" in s or "crate::hooks::text_tapped();" in s:
    print("terminal.rs: a tap already asks for the soft keyboard again")
elif tap_anchor in s:
    s = s.replace(tap_anchor, tap_patched, 1)
    print("terminal.rs: a tap asks for the soft keyboard again")
else:
    raise SystemExit("terminal.rs no longer focuses the terminal on a tap")
p.write_text(s)
print("terminal.rs: the selection reaches the text bar, and the terminal asks for the soft keyboard")
PY

# egui's text cursor lives in `egui::text` (the `cursor` module is epaint's and is not
# re-exported under it), so the selection the editor and the terminal publish uses that path.
python3 - "$SRC_ABS/crates/coiman-ide/src/ui/editor_view.rs" "$SRC_ABS/crates/coiman-ide/src/ui/terminal.rs" <<'PY'
from pathlib import Path
import sys

for name in sys.argv[1:]:
    p = Path(name)
    s = p.read_text()
    if "egui::text::cursor::CCursor" in s:
        p.write_text(s.replace("egui::text::cursor::CCursor", "egui::text::CCursor"))
        print(f"{p.name}: the text cursor path is fixed")
PY

# The caption buttons (minimize, maximize, close) are desktop-only; Android owns the window. The
# bar still reserved the space they would take, which left an empty strip at the right of the
# title bar. Give that space back.
python3 - "$SRC_ABS/crates/coiman-ide/src/app/shell/workbench.rs" <<'PY'
from pathlib import Path
import sys

p = Path(sys.argv[1])
s = p.read_text()
if "fn window_buttons_space() -> f32 {" in s:
    print("workbench.rs: the caption buttons' space is already given back")
    raise SystemExit(0)

count = s.count("3.0 * WINDOW_BUTTON")
if count == 0:
    raise SystemExit("workbench.rs no longer reserves the caption buttons' space")
s = s.replace("3.0 * WINDOW_BUTTON", "window_buttons_space()")

helper = """/// The width the caption buttons take at the right of the bar.
///
/// Android has none: the system owns the window, so the space goes back to the bar.
fn window_buttons_space() -> f32 {
    if cfg!(target_os = "android") {
        0.0
    } else {
        3.0 * WINDOW_BUTTON
    }
}

/// Size for secondary workbench text (breadcrumbs, status bar): 12/13 of the UI font.
const WINDOW_BUTTON: f32 = 46.0;"""
old_const = """/// Size for secondary workbench text (breadcrumbs, status bar): 12/13 of the UI font.
const WINDOW_BUTTON: f32 = 46.0;"""
if old_const not in s:
    raise SystemExit("workbench.rs no longer has the WINDOW_BUTTON constant")
s = s.replace(old_const, helper, 1)
p.write_text(s)
print(f"workbench.rs: {count} places now leave the caption buttons' space to the bar")
PY

# Expose explicit "Open Termux Folder..." and "Open Termux File..." options in the File menu,
# Explorer empty view, and Welcome page so users open an in-app Termux file explorer (via the
# Termux RUN_COMMAND bridge) instead of an external Android SAF prompt.
python3 - "$SRC_ABS/crates/coiman-ide/src/app/shell/workbench.rs" "$SRC_ABS/crates/coiman-ide/src/app/shell/welcome.rs" <<'PY'
from pathlib import Path
import sys

wb_path, wc_path = Path(sys.argv[1]), Path(sys.argv[2])
wb = wb_path.read_text()
if "open_termux_explorer" not in wb:
    # Detect legacy SAF blocks cleanly via regex so prepare.sh works on both fresh upstream
    # clones and an existing source/coimanide checkout built with an earlier adapter revision.
    import re
    saf_re = re.compile(
        r'        #\[cfg\(target_os = "android"\)\]\n        if termux_open_file \{\n'
        r'.*?        \}\n        #\[cfg\(target_os = "android"\)\]\n        if termux_open_folder \{\n.*?\n        \}',
        re.S,
    )
    saf_exp_re = re.compile(
        r'                #\[cfg\(target_os = "android"\)\]\n'
        r'                if self\.explorer\.root\.is_none\(\)\n'
        r'                    && ui\.button\("Open Termux Folder"\)\.clicked\(\)\n'
        r'.*?                \}',
        re.S,
    )
    new_saf_handle = '''        #[cfg(target_os = "android")]
        if termux_open_file || termux_open_folder {
            self.open_termux_explorer();
        }'''
    new_saf_exp = '''                #[cfg(target_os = "android")]
                if self.explorer.root.is_none() && ui.button("Open Termux Folder").clicked() {
                    self.open_termux_explorer();
                }'''

    if saf_re.search(wb) and saf_exp_re.search(wb):
        wb = saf_re.sub(new_saf_handle, wb, count=1)
        wb = saf_exp_re.sub(new_saf_exp, wb, count=1)
    else:
        old_recent_var = "        let mut cmd = None;\n        let mut recent_click = None;\n"
        new_recent_var = "        let mut cmd = None;\n        let mut recent_click = None;\n        let mut termux_open_file = false;\n        let mut termux_open_folder = false;\n"
        menu_re = re.compile(
            r'                item\(ui, (?:t!\()?"Open Folder\.\.\."(?:\))?, Command::OpenFolder\);\n'
        )
        menu_extra = '''                #[cfg(target_os = "android")]
                if ui.button("Open Termux File...").clicked() {
                    termux_open_file = true;
                    ui.close();
                }
                #[cfg(target_os = "android")]
                if ui.button("Open Termux Folder...").clicked() {
                    termux_open_folder = true;
                    ui.close();
                }
'''
        old_recent_handle = '''        if let Some(click) = recent_click {
            self.recent_click(click);
        }'''
        new_recent_handle = old_recent_handle + "\n" + new_saf_handle
        exp_re = re.compile(
            r'                if self\.explorer\.root\.is_none\(\) && ui\.button\((?:t!\()?"Open Folder"(?:\))?\)\.clicked\(\) \{\n'
            r'                    self\.run_command\(ui\.ctx\(\), Command::OpenFolder\);\n'
            r'                \}\n'
        )
        if old_recent_var not in wb or not menu_re.search(wb) or old_recent_handle not in wb or not exp_re.search(wb):
            raise SystemExit("workbench.rs no longer has expected structure")
        wb = wb.replace(old_recent_var, new_recent_var, 1)
        wb = menu_re.sub(lambda m: m.group(0) + menu_extra, wb, count=1)
        wb = wb.replace(old_recent_handle, new_recent_handle, 1)
        wb = exp_re.sub(lambda m: m.group(0) + new_saf_exp, wb, count=1)
    wb_path.write_text(wb)
    print("workbench.rs: Termux open actions routed to in-app explorer")

wc = wc_path.read_text()
if "open_termux_explorer" not in wc:
    import re
    saf_wc_re = re.compile(
        r'        #\[cfg\(target_os = "android"\)\]\n        if termux_open_folder \{\n'
        r'.*?        \}\n        #\[cfg\(target_os = "android"\)\]\n        if termux_open_file \{\n.*?\n        \}',
        re.S,
    )
    new_saf_wc = '''        #[cfg(target_os = "android")]
        if termux_open_folder || termux_open_file {
            self.open_termux_explorer();
        }'''
    if saf_wc_re.search(wc):
        wc = saf_wc_re.sub(new_saf_wc, wc, count=1)
    else:
        old_init = "        let mut cmd = None;\n        let mut recent_click = None;\n"
        new_init = "        let mut cmd = None;\n        let mut recent_click = None;\n        let mut termux_open_folder = false;\n        let mut termux_open_file = false;\n"
        # Upstream's RTL refactor turned the tiles row into theme::reading_row, and 0.11.0
        # chunks the tiles into rows (tiles.chunks(in_row)).
        old_tiles_end = '''                    for (i, row) in tiles.chunks(in_row).enumerate() {
                        if i > 0 {
                            ui.add_space(gap);
                        }
                        theme::reading_row(ui, |ui| {
                            ui.spacing_mut().item_spacing.x = gap;
                            for (icon, title, line, k, c) in row {
                                if tile(ui, tile_w, *icon, title, line, k) {
                                    cmd = Some(*c);
                                }
                            }
                        });
                    }'''
        new_tiles_end = old_tiles_end + '''
                    #[cfg(target_os = "android")]
                    {
                        ui.add_space(10.0);
                        ui.horizontal(|ui| {
                            ui.spacing_mut().item_spacing.x = gap;
                            if ui.button("Open Termux Folder...").clicked() {
                                termux_open_folder = true;
                            }
                            if ui.button("Open Termux File...").clicked() {
                                termux_open_file = true;
                            }
                        });
                    }'''
        old_ret = "        if let Some(click) = recent_click {"
        new_ret = new_saf_wc + "\n        if let Some(click) = recent_click {"
        if old_init not in wc or old_tiles_end not in wc or old_ret not in wc:
            raise SystemExit("welcome.rs no longer has the expected shape for Termux buttons")
        wc = wc.replace(old_init, new_init, 1).replace(old_tiles_end, new_tiles_end, 1).replace(old_ret, new_ret, 1)
    wc_path.write_text(wc)
    print("welcome.rs: Termux buttons routed to in-app explorer")
PY

# Wire Coiman's built-in FileManager and dir_listing to browse Termux's filesystem over the
# RUN_COMMAND bridge and materialize chosen folders/files cleanly into app-private workspaces.
python3 - "$SRC_ABS/crates/coiman-core/src/project/dir_listing.rs" "$SRC_ABS/crates/coiman-ide/src/app/views/file_manager.rs" <<'PY'
from pathlib import Path
import sys

dl_path, fm_path = Path(sys.argv[1]), Path(sys.argv[2])
dl = dl_path.read_text()
if "android_termux::list_termux_dir" not in dl:
    old_list = """pub fn list(dir: &Path) -> io::Result<Vec<Entry>> {
    let mut out = Vec::new();"""
    new_list = """pub fn is_dir(path: &Path) -> bool {
    #[cfg(target_os = "android")]
    if crate::android_termux::is_termux_path(path) {
        return crate::android_termux::is_termux_dir(path);
    }
    path.is_dir()
}

pub fn list(dir: &Path) -> io::Result<Vec<Entry>> {
    #[cfg(target_os = "android")]
    if crate::android_termux::is_termux_path(dir) {
        return crate::android_termux::list_termux_dir(dir);
    }
    let mut out = Vec::new();"""
    old_places = """pub fn places() -> Vec<(String, PathBuf)> {
    // On a phone: its storage and Termux's home come first.
    let mut out = crate::mobile::phone().places();"""
    new_places = """pub fn places() -> Vec<(String, PathBuf)> {
    // On a phone: its storage and Termux's home come first.
    let mut out = crate::mobile::phone().places();
    #[cfg(target_os = "android")]
    if crate::android_termux::termux_available() {
        let thome = crate::android_termux::termux_home();
        if !out.iter().any(|(_, p)| p == &thome) {
            out.push(("Termux home".to_owned(), thome));
        }
    }"""
    if old_list not in dl or old_places not in dl:
        raise SystemExit("dir_listing.rs no longer has expected list/places layout")
    dl = dl.replace(old_list, new_list, 1).replace(old_places, new_places, 1)
    dl_path.write_text(dl)
    print("dir_listing.rs: added Termux directory listing and Places entry")

fm = fm_path.read_text()
if "open_termux_explorer" not in fm:
    old_preview = """fn preview_of(entry: &Entry) -> Preview {
    if entry.is_dir {"""
    new_preview = """fn preview_of(entry: &Entry) -> Preview {
    #[cfg(target_os = "android")]
    if coiman_core::android_termux::is_termux_path(&entry.path) {
        if entry.is_dir {
            return match coiman_core::android_termux::termux_folder_count(&entry.path) {
                Ok(n) => Preview::Folder(n),
                Err(e) => Preview::Unreadable(e),
            };
        }
        if entry.size > PREVIEW_BYTES {
            return Preview::TooLarge;
        }
        return match coiman_core::android_termux::termux_read_head(&entry.path, PREVIEW_BYTES) {
            Ok(bytes) if bytes.contains(&0) => Preview::Binary,
            Ok(bytes) => {
                let text = String::from_utf8_lossy(&bytes);
                Preview::Text(text.lines().take(PREVIEW_LINES).collect::<Vec<_>>().join("\\n"))
            }
            Err(e) => Preview::Unreadable(e),
        };
    }
    if entry.is_dir {"""

    old_view_new = "let existing = |dirs: &[PathBuf]| -> Vec<PathBuf> { dirs.iter().filter(|d| d.is_dir()).cloned().collect() };"
    new_view_new = "let existing = |dirs: &[PathBuf]| -> Vec<PathBuf> { dirs.iter().filter(|d| dir_listing::is_dir(d)).cloned().collect() };"

    old_relist = """    fn relist_all(&mut self) {
        for pane in &mut self.panes {"""
    new_relist = """    fn relist_all(&mut self) {
        #[cfg(target_os = "android")]
        coiman_core::android_termux::invalidate_termux_cache();
        for pane in &mut self.panes {"""

    old_cursor = """    fn open_cursor(&mut self, out: &mut Vec<Do>) {
        let folder = self.focused();
        let Some(path) = folder.cursor.clone().filter(|c| folder.selected.contains(c)) else { return };
        if path.is_dir() {"""
    new_cursor = """    fn open_cursor(&mut self, out: &mut Vec<Do>) {
        let folder = self.focused();
        let Some(path) = folder.cursor.clone().filter(|c| folder.selected.contains(c)) else { return };
        let is_dir = folder
            .entries
            .iter()
            .find(|e| e.path == path)
            .map(|e| e.is_dir)
            .unwrap_or_else(|| dir_listing::is_dir(&path));
        if is_dir {"""

    old_pick_bar = """    fn pick_bar(&mut self, ui: &mut egui::Ui, out: &mut Vec<Do>) {
        let Some(pick) = self.pick else { return };
        let pal = theme::colors();
        let folder = self.focused();
        let picked = folder.picked();
        egui::Frame::new()
            .fill(pal.accent.gamma_multiply(0.15))
            .stroke(egui::Stroke::new(1.0, pal.accent))
            .corner_radius(8.0)
            .inner_margin(egui::Margin::symmetric(10, 6))
            .show(ui, |ui| {
                ui.horizontal(|ui| {
                    let open = match pick {
                        PickFor::Folder => {
                            // The one folder picked, else the folder showing.
                            let target = match picked.as_slice() {
                                [one] if one.is_dir() => one.clone(),
                                _ => folder.dir.clone(),
                            };
                            ui.label("Choose a folder to open as the project.");
                            let label = format!("Open \\"{}\\"", name_of(&target));
                            ui.button(RichText::new(label).strong()).clicked().then_some(Do::OpenProject(target))
                        }
                        PickFor::Files => {
                            let files: Vec<PathBuf> = picked.iter().filter(|p| !p.is_dir()).cloned().collect();
                            ui.label("Choose files to open (double-click one, or pick several).");
                            let label = match files.as_slice() {
                                [] => "Open".to_owned(),
                                [one] => format!("Open \\"{}\\"", name_of(one)),
                                many => format!("Open {} files", many.len()),
                            };
                            let button = egui::Button::new(RichText::new(label).strong());
                            ui.add_enabled(!files.is_empty(), button).clicked().then_some(Do::OpenFiles(files))
                        }
                    };
                    if let Some(open) = open {
                        out.push(open);
                    }
                    if ui.button("Cancel").on_hover_text("Escape").clicked() {
                        out.push(Do::EndPick);
                    }
                });
            });
        ui.add_space(4.0);
    }"""
    new_pick_bar = """    fn pick_bar(&mut self, ui: &mut egui::Ui, out: &mut Vec<Do>) {
        let Some(pick) = self.pick else { return };
        let pal = theme::colors();
        let mut browse = None;
        let mut refresh_termux = false;
        {
            let folder = self.focused();
            let picked = folder.picked();
            let is_dir_entry = |p: &PathBuf| {
                folder
                    .entries
                    .iter()
                    .find(|e| &e.path == p)
                    .map(|e| e.is_dir)
                    .unwrap_or_else(|| dir_listing::is_dir(p))
            };
            #[cfg(target_os = "android")]
            let in_termux = coiman_core::android_termux::is_termux_path(&folder.dir);
            #[cfg(not(target_os = "android"))]
            let in_termux = false;
            egui::Frame::new()
                .fill(pal.accent.gamma_multiply(0.15))
                .stroke(egui::Stroke::new(1.0, pal.accent))
                .corner_radius(8.0)
                .inner_margin(egui::Margin::symmetric(10, 6))
                .show(ui, |ui| {
                    ui.horizontal_wrapped(|ui| {
                        let open = match pick {
                            PickFor::Folder => {
                                // The one folder picked, else the folder showing.
                                let picked_folder = match picked.as_slice() {
                                    [one] if is_dir_entry(one) => Some(one.clone()),
                                    _ => None,
                                };
                                let files: Vec<PathBuf> =
                                    picked.iter().filter(|p| !is_dir_entry(p)).cloned().collect();
                                let target = picked_folder.clone().unwrap_or_else(|| folder.dir.clone());
                                if in_termux {
                                    ui.label("Termux — tap Open to choose this folder, Browse to enter a subfolder, or double-click a file.");
                                } else {
                                    ui.label("Choose a folder to open as the project.");
                                }
                                let label = format!("Open \\"{}\\"", name_of(&target));
                                let open_folder =
                                    ui.button(RichText::new(label).strong()).clicked().then_some(Do::OpenProject(target));
                                if let Some(sub) = picked_folder
                                    && ui.button(format!("Browse \\"{}\\"", name_of(&sub))).clicked()
                                {
                                    browse = Some(sub);
                                }
                                let open_file = match files.as_slice() {
                                    [] => None,
                                    [one] => ui
                                        .button(format!("Open file \\"{}\\"", name_of(one)))
                                        .clicked()
                                        .then(|| Do::Open(one.clone())),
                                    many => ui
                                        .button(format!("Open {} files", many.len()))
                                        .clicked()
                                        .then(|| Do::OpenFiles(files)),
                                };
                                open_folder.or(open_file)
                            }
                            PickFor::Files => {
                                let files: Vec<PathBuf> =
                                    picked.iter().filter(|p| !is_dir_entry(p)).cloned().collect();
                                ui.label("Choose files to open (double-click one, or pick several).");
                                let label = match files.as_slice() {
                                    [] => "Open".to_owned(),
                                    [one] => format!("Open \\"{}\\"", name_of(one)),
                                    many => format!("Open {} files", many.len()),
                                };
                                let button = egui::Button::new(RichText::new(label).strong());
                                ui.add_enabled(!files.is_empty(), button).clicked().then_some(Do::OpenFiles(files))
                            }
                        };
                        if let Some(open) = open {
                            out.push(open);
                        }
                        if in_termux && ui.button("Refresh").clicked() {
                            refresh_termux = true;
                        }
                        if ui.button("Cancel").on_hover_text("Escape").clicked() {
                            out.push(Do::EndPick);
                        }
                    });
                });
        }
        if let Some(dir) = browse {
            self.focused_mut().go(dir);
        }
        if refresh_termux {
            self.relist_all();
        }
        ui.add_space(4.0);
    }"""

    old_nav = "if typed.is_dir() {"
    new_nav = "if dir_listing::is_dir(&typed) {"

    old_pick_method = """    pub(crate) fn pick_with_file_manager(&mut self, pick: PickFor) {
        let kind = if pick == PickFor::Folder { "open_folder" } else { "open_file" };
        let dir = self.dialog_dirs.get(kind).map(Path::to_path_buf).or_else(|| self.explorer.root.clone());
        self.file_manager.to_open = Some((dir, Some(pick)));
    }"""
    new_pick_method = old_pick_method + """

    #[cfg(target_os = "android")]
    pub(crate) fn open_termux_explorer(&mut self) {
        let dir = self
            .file_manager
            .view
            .as_ref()
            .and_then(|v| v.panes.first().map(|p| p.folder().dir.clone()))
            .filter(|d| coiman_core::android_termux::is_termux_path(d))
            .unwrap_or_else(coiman_core::android_termux::termux_home);
        self.file_manager.to_open = Some((Some(dir), Some(PickFor::Folder)));
    }"""

    old_view_filter = "            let dir = dir.filter(|d| d.is_dir());"
    new_view_filter = """            let dir = dir.filter(|d| {
                #[cfg(target_os = "android")]
                if coiman_core::android_termux::is_termux_path(d) {
                    return *d == coiman_core::android_termux::termux_home() || dir_listing::is_dir(d);
                }
                dir_listing::is_dir(d)
            });"""

    old_do_head = """    fn file_manager_do(&mut self, ctx: &egui::Context, out: Vec<Do>) {
        if out.is_empty() {
            return;
        }
        let picking_files = self.file_manager.view.as_ref().is_some_and(|v| v.pick == Some(PickFor::Files));
        for action in out {
            match action {
                // Choosing for Open File: a file opened is the choice.
                Do::Open(path) if picking_files => {
                    self.dialog_chose("open_file", &path);
                    self.end_pick();
                    self.open_file(&path);
                }
                Do::Open(path) => self.open_file(&path),
                Do::OpenProject(dir) => {
                    self.dialog_chose("open_folder", &dir);
                    self.end_pick();
                    self.open_folder(dir);
                }
                Do::OpenFiles(files) => {
                    if let Some(first) = files.first() {
                        self.dialog_chose("open_file", first);
                    }
                    self.end_pick();
                    for file in &files {
                        self.open_file(file);
                    }
                }
                Do::EndPick => self.end_pick(),
                Do::Move(files, dir) => self.move_into(&files, &dir),
                Do::Copy(files, dir) => {
                    let failed = Self::copy_into_paths(&files, &dir);
                    self.explorer.refresh();
                    self.finder.mark_stale();
                    self.status = Some(if failed.is_empty() {
                        format!("Copied {} to {}", count(files.len()), name_of(&dir))
                    } else {
                        format!("Could not copy {}", failed.join("; "))
                    });
                }
                Do::Delete(paths, permanent) => self.start_delete(ctx, paths, permanent),
                Do::Rename(path, name) => {
                    self.path_target = Some(path);
                    self.finish_rename_path(&name);
                }
                Do::NewFolder(dir, name) => {
                    self.path_target = Some(dir);
                    self.finish_new_path(&name, true);
                }"""
    new_do_head = """    fn file_manager_do(&mut self, ctx: &egui::Context, out: Vec<Do>) {
        if out.is_empty() {
            return;
        }
        let picking_files = self.file_manager.view.as_ref().is_some_and(|v| v.pick == Some(PickFor::Files));
        let pick_closes = self.file_manager.view.as_ref().is_some_and(|v| v.pick_closes);
        #[cfg(target_os = "android")]
        let any_termux = |paths: &[PathBuf]| paths.iter().any(|p| coiman_core::android_termux::is_termux_path(p));
        #[cfg(not(target_os = "android"))]
        let any_termux = |_paths: &[PathBuf]| false;
        for action in out {
            match action {
                Do::Open(path) => {
                    #[cfg(target_os = "android")]
                    if coiman_core::android_termux::is_termux_path(&path) {
                        match coiman_core::android_termux::materialize_termux_file(&path) {
                            Ok(local) => {
                                if picking_files || pick_closes {
                                    self.end_pick();
                                }
                                self.open_file(&local);
                                self.status = Some(format!("Opened Termux file {}", path.display()));
                            }
                            Err(e) => {
                                self.status = Some(format!("Could not open Termux file: {e}"));
                            }
                        }
                        continue;
                    }
                    if picking_files {
                        self.dialog_chose("open_file", &path);
                        self.end_pick();
                    }
                    self.open_file(&path);
                }
                Do::OpenProject(dir) => {
                    #[cfg(target_os = "android")]
                    if coiman_core::android_termux::is_termux_path(&dir) {
                        match coiman_core::android_termux::materialize_termux_folder(&dir) {
                            Ok(mirror) => {
                                self.end_pick();
                                self.open_folder(mirror);
                                self.status = Some(format!("Opened Termux folder {}", dir.display()));
                            }
                            Err(e) => {
                                self.status = Some(format!("Could not open Termux folder: {e}"));
                            }
                        }
                        continue;
                    }
                    self.dialog_chose("open_folder", &dir);
                    self.end_pick();
                    self.open_folder(dir);
                }
                Do::OpenFiles(files) => {
                    let mut opened = Vec::new();
                    let mut failed = None;
                    for file in &files {
                        #[cfg(target_os = "android")]
                        if coiman_core::android_termux::is_termux_path(file) {
                            match coiman_core::android_termux::materialize_termux_file(file) {
                                Ok(local) => opened.push(local),
                                Err(e) => {
                                    failed = Some(e);
                                    break;
                                }
                            }
                            continue;
                        }
                        opened.push(file.clone());
                    }
                    if let Some(e) = failed {
                        self.status = Some(format!("Could not open Termux file: {e}"));
                        continue;
                    }
                    if let Some(first) = opened.first() && !any_termux(&files) {
                        self.dialog_chose("open_file", first);
                    }
                    self.end_pick();
                    for file in &opened {
                        self.open_file(file);
                    }
                }
                Do::EndPick => self.end_pick(),
                Do::Move(files, dir) => {
                    if any_termux(&files) || any_termux(std::slice::from_ref(&dir)) {
                        self.status = Some("Open the Termux folder first to organize files.".to_owned());
                        continue;
                    }
                    self.move_into(&files, &dir);
                }
                Do::Copy(files, dir) => {
                    if any_termux(&files) || any_termux(std::slice::from_ref(&dir)) {
                        self.status = Some("Open the Termux folder first to copy files.".to_owned());
                        continue;
                    }
                    let failed = Self::copy_into_paths(&files, &dir);
                    self.explorer.refresh();
                    self.finder.mark_stale();
                    self.status = Some(if failed.is_empty() {
                        format!("Copied {} to {}", count(files.len()), name_of(&dir))
                    } else {
                        format!("Could not copy {}", failed.join("; "))
                    });
                }
                Do::Delete(paths, permanent) => {
                    if any_termux(&paths) {
                        self.status = Some("Open the Termux folder first to delete files.".to_owned());
                        continue;
                    }
                    self.start_delete(ctx, paths, permanent);
                }
                Do::Rename(path, name) => {
                    if any_termux(std::slice::from_ref(&path)) {
                        self.status = Some("Open the Termux folder first to rename files.".to_owned());
                        continue;
                    }
                    self.path_target = Some(path);
                    self.finish_rename_path(&name);
                }
                Do::NewFolder(dir, name) => {
                    if any_termux(std::slice::from_ref(&dir)) {
                        self.status = Some("Open the Termux folder first to create folders.".to_owned());
                        continue;
                    }
                    self.path_target = Some(dir);
                    self.finish_new_path(&name, true);
                }"""

    for label, old, new in [
        ("preview_of", old_preview, new_preview),
        ("View::new", old_view_new, new_view_new),
        ("relist_all", old_relist, new_relist),
        ("open_cursor", old_cursor, new_cursor),
        ("nav_row", old_nav, new_nav),
        ("open_termux_explorer", old_pick_method, new_pick_method),
        ("file_manager_view filter", old_view_filter, new_view_filter),
    ]:
        if old not in fm:
            raise SystemExit(f"file_manager.rs missing anchor for {label}")
        fm = fm.replace(old, new, 1)

    paste_v9 = "                Do::Paste(dir) => self.paste_into(ctx, &dir),"
    paste_v8 = "                Do::Paste(dir) => self.paste_into(&dir),"
    if paste_v9 in fm and "let any_termux" in fm:
        fm = fm.replace(
            paste_v9,
            """                Do::Paste(dir) => {
                    if any_termux(std::slice::from_ref(&dir)) {
                        self.status = Some("Open the Termux folder first to paste files.".to_owned());
                        continue;
                    }
                    self.paste_into(ctx, &dir);
                }""",
            1,
        )
    elif paste_v8 in fm and "let any_termux" in fm:
        fm = fm.replace(
            paste_v8,
            """                Do::Paste(dir) => {
                    if any_termux(std::slice::from_ref(&dir)) {
                        self.status = Some("Open the Termux folder first to paste files.".to_owned());
                        continue;
                    }
                    self.paste_into(&dir);
                }""",
            1,
        )
    else:
        print("file_manager.rs: Do::Paste anchor not found; keeping upstream paste behavior")
    fm_path.write_text(fm)
    print("file_manager.rs: wired Termux browsing, preview, and materialization")
elif 'self.dialog_dirs.insert("termux_folder"' in fm:
    old_fn = """    #[cfg(target_os = "android")]
    pub(crate) fn open_termux_explorer(&mut self) {
        let dir = self
            .dialog_dirs
            .get("termux_folder")
            .map(Path::to_path_buf)
            .filter(|d| coiman_core::android_termux::is_termux_path(d))
            .unwrap_or_else(coiman_core::android_termux::termux_home);
        self.file_manager.to_open = Some((Some(dir), Some(PickFor::Folder)));
    }"""
    new_fn = """    #[cfg(target_os = "android")]
    pub(crate) fn open_termux_explorer(&mut self) {
        let dir = self
            .file_manager
            .view
            .as_ref()
            .and_then(|v| v.panes.first().map(|p| p.folder().dir.clone()))
            .filter(|d| coiman_core::android_termux::is_termux_path(d))
            .unwrap_or_else(coiman_core::android_termux::termux_home);
        self.file_manager.to_open = Some((Some(dir), Some(PickFor::Folder)));
    }"""
    fm = fm.replace(old_fn, new_fn, 1).replace('                                self.dialog_dirs.insert("termux_folder".to_owned(), dir.clone());\n', "", 1)
    fm_path.write_text(fm)
    print("file_manager.rs: updated open_termux_explorer DialogDirs usage")
PY

# The themes the user has in VS Code, bundled with the app.
#
# Coiman's theme picker reads VS Code color themes (it has its own VS Code theme loader), and it
# finds them in the user's VS Code extensions folder or in `<config>/themes`. On a tablet there
# is no VS Code, so the themes are bundled as assets, unpacked by the Activity and copied into
# Coiman's config folder, where the picker lists them.
# Theme injection comes from the builder (adapter), not the source checkout.
THEMES_DIR="$ADAPTER/themes"
ADAPTER_ASSETS_DIR="$ADAPTER/assets"
if [[ -d "$THEMES_DIR" ]] && [[ -n "$(ls -A "$THEMES_DIR" 2>/dev/null)" ]]; then
    rm -rf "$ADAPTER_ASSETS_DIR/coiman-themes"
    mkdir -p "$ADAPTER_ASSETS_DIR/coiman-themes"
    cp "$THEMES_DIR"/*.json "$ADAPTER_ASSETS_DIR/coiman-themes/"
    echo "Bundled $(ls -1 "$ADAPTER_ASSETS_DIR/coiman-themes" | wc -l) themes with the app."
fi

# The Android shell crate itself.
# --------------------------------------------------------------------------------------------------
mkdir -p "$DEST"
# The staged launcher is rebuilt from scratch every time: a leftover file from an earlier build
# (or from the builder's own generated launcher) must not survive into the APK.
rm -rf "$DEST"
mkdir -p "$DEST"
cp -a "$ADAPTER/." "$DEST/"
rm -f "$DEST/prepare.sh" "$DEST/README.md"
# The shim sources and patches are only inputs to this script; keep the staged launcher small.
rm -rf "$DEST/shim" "$DEST/patches" "$DEST/vendor"
cp -f "$ROOT/templates/android/system_fonts.rs" "$DEST/src/system_fonts.rs"
cp -f "$ROOT/templates/android/touch_gestures.rs" "$DEST/src/touch_gestures.rs"

# Coiman does not use the floating Cut/Copy/Paste/Delete bar in any case (not even with a
# selection): its editor and terminal draw their own text, so the builder's text bar is disabled
# here with the shared stub.
cp -f "$ROOT/templates/android/mobile_text_bar_disabled.rs" "$DEST/src/coiman_text_bar.rs"

# The Java Activity: the builder's SAF template plus the Termux broker.
mkdir -p "$DEST/java/com/artcraft/coimantablet"
python3 - "$ROOT/templates/android/SafActivity.java" "$DEST/java/com/artcraft/coimantablet/CoimanIdActivity.java" <<'PY'
from pathlib import Path
import sys

src = Path(sys.argv[1]).read_text()
text = (
    src.replace("__PACKAGE__", "com.artcraft.coimantablet")
    .replace("__CLASS__", "CoimanIdActivity")
    .replace("__TAG__", "CoimanIdActivity")
)

field_anchor = '    private static final String TAG = "CoimanIdActivity";'

# The system's NativeActivity loads the native library for its own class loader; the app's
# classes (ArtCraftIme, whose JNI wake the keyboard listener calls) need it in their own. Loading
# it here as well is harmless when it is already loaded, and makes the JNI symbol resolve.
lib_loader = field_anchor + """

    static {
        try {
            System.loadLibrary("coimantablet_android");
        } catch (Throwable ignored) {
        }
    }
"""
if 'System.loadLibrary("coimantablet_android")' not in text:
    text = text.replace(field_anchor, lib_loader, 1)
    print("CoimanIdActivity.java: the app class loader can resolve the JNI wake")

if "private TermuxBroker termuxBroker;" not in text:
    text = text.replace(
        field_anchor,
        field_anchor + "\n    /** Forwards Coiman's tool/terminal requests to Termux. */\n"
        "    private TermuxBroker termuxBroker;",
        1,
    )

# The broker starts with the Activity; the anchors are single lines, and a missing one is an
# error: a silently skipped injection leaves the app without its Termux bridge.
start_anchor = "        super.onCreate(savedInstanceState);\n"
if "termuxBroker = new TermuxBroker(this);" not in text:
    if start_anchor not in text:
        raise SystemExit("the SAF Activity template no longer has the onCreate to start the broker in")
    text = text.replace(
        start_anchor,
        start_anchor
        + "        termuxBroker = new TermuxBroker(this);\n"
        + "        termuxBroker.start();\n",
        1,
    )

if "watchKeyboardHeight();" not in text:
    if "        installInputView();\n" not in text:
        raise SystemExit("the SAF Activity template no longer installs the input view")
    text = text.replace(
        "        installInputView();\n",
        "        installInputView();\n        watchKeyboardHeight();\n        extractThemes();\n        loadTermuxMounts();\n",
        1,
    )

folder_anchor = """        if (requestCode == REQ_FOLDER) {
            Uri tree = data.getData();
            String path = tree == null ? null : treeToPath(tree);
            if (path == null) {
                enqueueError(id, kind, "Only folders on device storage can be opened");
                return;
            }"""
folder_replacement = """        if (requestCode == REQ_FOLDER) {
            Uri tree = data.getData();
            if (tree != null && TERMUX_AUTHORITY.equals(tree.getAuthority())) {
                persistPermission(tree, data);
                io.execute(() -> openTermuxTree(id, tree));
                return;
            }
            String path = tree == null ? null : treeToPath(tree);
            if (path == null) {
                enqueueError(id, kind, "Only folders on device storage or Termux can be opened");
                return;
            }"""
if "TERMUX_AUTHORITY.equals(tree.getAuthority())" not in text:
    if folder_anchor not in text:
        raise SystemExit("the SAF Activity template no longer has the expected REQ_FOLDER branch")
    text = text.replace(folder_anchor, folder_replacement, 1)

destroy_anchor = "    protected void onDestroy() {\n        try {"
if "termuxBroker.stop();" not in text:
    if destroy_anchor not in text:
        raise SystemExit("the SAF Activity template no longer has the onDestroy to stop the broker in")
    text = text.replace(
        destroy_anchor,
        "    protected void onDestroy() {\n"
        "        if (termuxBroker != null) {\n"
        "            termuxBroker.stop();\n"
        "        }\n"
        "        try {",
        1,
    )

if "public String termuxStatus()" not in text:
    text = text.rstrip()
    if not text.endswith("}"):
        raise SystemExit("the SAF Activity template no longer ends with a class brace")
    text = text[:-1] + r"""
    /** One-line Termux bridge state (the shared status file carries it to the shim too). */
    public String termuxStatus() {
        return termuxBroker == null ? "" : termuxBroker.status();
    }

    private static final String TERMUX_AUTHORITY = "com.termux.documents";
    private static final String TERMUX_HOME_DOC_ID = "/data/data/com.termux/files/home";

    private static class TermuxMount {
        final File mirrorRoot;
        final String termuxRoot;
        final Uri treeUri;
        final String treeDocId;
        final java.util.Map<String, String> dirDocIds = new java.util.HashMap<>();
        final java.util.Map<String, TermuxEntry> files = new java.util.HashMap<>();
        long lastPullMs = 0L;

        TermuxMount(File mirrorRoot, String termuxRoot, Uri treeUri, String treeDocId) {
            this.mirrorRoot = mirrorRoot;
            this.termuxRoot = termuxRoot;
            this.treeUri = treeUri;
            this.treeDocId = treeDocId;
            this.dirDocIds.put("", treeDocId);
        }
    }

    private static class TermuxEntry {
        Uri docUri;
        String docId;
        long localMtime;
        long localSize;
        long remoteMtime;
        long remoteSize;

        TermuxEntry(Uri docUri, String docId, long lm, long ls, long rm, long rs) {
            this.docUri = docUri;
            this.docId = docId;
            this.localMtime = lm;
            this.localSize = ls;
            this.remoteMtime = rm;
            this.remoteSize = rs;
        }
    }

    private final java.util.Map<String, TermuxMount> termuxMounts = new java.util.LinkedHashMap<>();
    private final java.util.concurrent.atomic.AtomicBoolean termuxSyncBusy =
            new java.util.concurrent.atomic.AtomicBoolean(false);

    public void safRequestTermuxOpen(long id) {
        runOnUiThread(() -> {
            try {
                Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
                intent.addCategory(Intent.CATEGORY_OPENABLE);
                intent.setType("*/*");
                intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION
                        | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                        | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    try {
                        intent.putExtra(
                                DocumentsContract.EXTRA_INITIAL_URI,
                                DocumentsContract.buildDocumentUri(TERMUX_AUTHORITY, TERMUX_HOME_DOC_ID));
                    } catch (Throwable ignored) {
                    }
                }
                requestIds.put(REQ_OPEN, id);
                startActivityForResult(intent, REQ_OPEN);
            } catch (Exception e) {
                enqueueError(id, "open", e.toString());
            }
        });
    }

    public void safRequestTermuxFolder(long id) {
        runOnUiThread(() -> {
            try {
                Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
                intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION
                        | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                        | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION
                        | Intent.FLAG_GRANT_PREFIX_URI_PERMISSION);
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    try {
                        intent.putExtra(
                                DocumentsContract.EXTRA_INITIAL_URI,
                                DocumentsContract.buildDocumentUri(TERMUX_AUTHORITY, TERMUX_HOME_DOC_ID));
                    } catch (Throwable ignored) {
                    }
                }
                requestIds.put(REQ_FOLDER, id);
                startActivityForResult(intent, REQ_FOLDER);
            } catch (Exception e) {
                enqueueError(id, "folder", e.toString());
            }
        });
    }

    private static boolean shouldSkipTermuxSubdir(String relPath, String name) {
        if ("target".equals(name) || "node_modules".equals(name) || ".venv".equals(name)
                || "__pycache__".equals(name) || ".gradle".equals(name)) {
            return true;
        }
        return relPath.equals(".git/objects") || relPath.startsWith(".git/objects/");
    }

    private static boolean shouldSkipLocalPushDir(String name) {
        return ".git".equals(name) || "target".equals(name) || "node_modules".equals(name)
                || ".venv".equals(name) || "__pycache__".equals(name) || ".gradle".equals(name);
    }

    private static String termuxSlug(String termuxPath) {
        String base = new File(termuxPath).getName();
        if (base == null || base.isEmpty()) base = "termux";
        String safe = base.replaceAll("[^A-Za-z0-9._-]", "_");
        return safe + "-" + Integer.toHexString(termuxPath.hashCode());
    }

    private void openTermuxTree(long id, Uri tree) {
        try {
            String treeDocId = DocumentsContract.getTreeDocumentId(tree);
            if (treeDocId == null || treeDocId.isEmpty()) {
                enqueueError(id, "folder", "Could not resolve Termux folder path");
                return;
            }
            String termuxRoot = treeDocId.startsWith("/") ? treeDocId : TERMUX_HOME_DOC_ID;
            File mirrorRoot = new File(new File(getFilesDir(), "termux-workspaces"), termuxSlug(termuxRoot));
            mirrorRoot.mkdirs();
            TermuxMount mount = new TermuxMount(mirrorRoot, termuxRoot, tree, treeDocId);
            pullTermuxSubtree(mount, "", treeDocId);
            mount.lastPullMs = System.currentTimeMillis();
            synchronized (termuxMounts) {
                termuxMounts.put(mirrorRoot.getAbsolutePath(), mount);
            }
            writeTermuxMountsTsv();
            JSONArray paths = new JSONArray();
            paths.put(mirrorRoot.getAbsolutePath());
            JSONObject result = base(id, "folder", "ok");
            result.put("paths", paths);
            results.offer(result.toString());
        } catch (Throwable t) {
            ALogger.e(TAG, "Failed to open Termux tree", t);
            enqueueError(id, "folder", "Could not open Termux folder: " + t.getMessage());
        }
    }

    private void writeTermuxMountsTsv() {
        File reqDir = new File(getFilesDir(), "coiman-termux");
        reqDir.mkdirs();
        File mountsFile = new File(reqDir, "mounts.tsv");
        java.util.LinkedHashSet<String> seenMirrors = new java.util.LinkedHashSet<>();
        StringBuilder sb = new StringBuilder();
        synchronized (termuxMounts) {
            for (TermuxMount m : termuxMounts.values()) {
                String mirror = m.mirrorRoot.getAbsolutePath();
                seenMirrors.add(mirror);
                sb.append(mirror)
                        .append('\t')
                        .append(m.termuxRoot)
                        .append('\t')
                        .append(m.treeUri.toString())
                        .append('\n');
            }
        }
        if (mountsFile.isFile()) {
            try {
                byte[] existing = java.nio.file.Files.readAllBytes(mountsFile.toPath());
                for (String line : new String(existing, java.nio.charset.StandardCharsets.UTF_8).split("\\r?\\n")) {
                    String trimmed = line.trim();
                    if (trimmed.isEmpty()) continue;
                    String[] parts = trimmed.split("\\t");
                    if (parts.length >= 2 && !seenMirrors.contains(parts[0]) && parts.length < 3) {
                        sb.append(trimmed).append('\n');
                    }
                }
            } catch (Exception ignored) {
            }
        }
        try (FileOutputStream out = new FileOutputStream(mountsFile)) {
            out.write(sb.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8));
        } catch (Exception e) {
            ALogger.w(TAG, "Could not write mounts.tsv", e);
        }
    }

    private void loadTermuxMounts() {
        File mountsFile = new File(new File(getFilesDir(), "coiman-termux"), "mounts.tsv");
        if (!mountsFile.isFile()) return;
        io.execute(() -> {
            try {
                byte[] bytes = java.nio.file.Files.readAllBytes(mountsFile.toPath());
                String content = new String(bytes, java.nio.charset.StandardCharsets.UTF_8);
                for (String line : content.split("\\r?\\n")) {
                    String[] parts = line.split("\\t");
                    if (parts.length < 3) continue;
                    File mirrorRoot = new File(parts[0]);
                    String termuxRoot = parts[1];
                    Uri tree = Uri.parse(parts[2]);
                    String treeDocId = DocumentsContract.getTreeDocumentId(tree);
                    if (treeDocId == null || treeDocId.isEmpty()) continue;
                    TermuxMount mount = new TermuxMount(mirrorRoot, termuxRoot, tree, treeDocId);
                    pullTermuxSubtree(mount, "", treeDocId);
                    mount.lastPullMs = System.currentTimeMillis();
                    synchronized (termuxMounts) {
                        termuxMounts.put(mirrorRoot.getAbsolutePath(), mount);
                    }
                }
            } catch (Throwable t) {
                ALogger.w(TAG, "Could not restore Termux mounts", t);
            }
        });
    }

    private void pullTermuxSubtree(TermuxMount mount, String relPrefix, String parentDocId) {
        ContentResolver resolver = getContentResolver();
        Uri childrenUri = DocumentsContract.buildChildDocumentsUriUsingTree(mount.treeUri, parentDocId);
        String[] proj = new String[] {
                DocumentsContract.Document.COLUMN_DOCUMENT_ID,
                DocumentsContract.Document.COLUMN_DISPLAY_NAME,
                DocumentsContract.Document.COLUMN_MIME_TYPE,
                DocumentsContract.Document.COLUMN_LAST_MODIFIED,
                DocumentsContract.Document.COLUMN_SIZE
        };
        try (Cursor c = resolver.query(childrenUri, proj, null, null, null)) {
            if (c == null) return;
            while (c.moveToNext()) {
                String docId = c.getString(0);
                String name = c.getString(1);
                String mime = c.getString(2);
                long remoteMtime = c.isNull(3) ? 0L : c.getLong(3);
                long remoteSize = c.isNull(4) ? 0L : c.getLong(4);
                if (docId == null || name == null) continue;
                String rel = relPrefix.isEmpty() ? name : (relPrefix + "/" + name);
                boolean isDir = DocumentsContract.Document.MIME_TYPE_DIR.equals(mime);
                if (isDir) {
                    if (shouldSkipTermuxSubdir(rel, name)) continue;
                    new File(mount.mirrorRoot, rel).mkdirs();
                    mount.dirDocIds.put(rel, docId);
                    pullTermuxSubtree(mount, rel, docId);
                    continue;
                }
                if (remoteSize > 16L * 1024L * 1024L) continue;
                File local = new File(mount.mirrorRoot, rel);
                TermuxEntry prev = mount.files.get(rel);
                // If local copy was modified by Coiman since last sync, let push overwrite remote.
                if (prev != null && local.exists()
                        && (local.lastModified() != prev.localMtime || local.length() != prev.localSize)) {
                    continue;
                }
                if (prev != null && local.exists()
                        && remoteMtime == prev.remoteMtime && remoteSize == prev.remoteSize) {
                    continue;
                }
                Uri docUri = DocumentsContract.buildDocumentUriUsingTree(mount.treeUri, docId);
                try {
                    if (local.getParentFile() != null) local.getParentFile().mkdirs();
                    try (InputStream in = resolver.openInputStream(docUri)) {
                        if (in == null) continue;
                        try (OutputStream out = new FileOutputStream(local)) {
                            byte[] buf = new byte[64 * 1024];
                            int n;
                            while ((n = in.read(buf)) != -1) out.write(buf, 0, n);
                        }
                    }
                    mount.files.put(rel, new TermuxEntry(
                            docUri, docId, local.lastModified(), local.length(), remoteMtime, remoteSize));
                } catch (Exception e) {
                    ALogger.w(TAG, "Skipping unreadable Termux file " + rel + ": " + e.getMessage());
                }
            }
        } catch (Throwable t) {
            ALogger.w(TAG, "Could not list Termux directory " + relPrefix + ": " + t.getMessage());
        }
    }

    private String ensureTermuxDirDocId(TermuxMount mount, String relDir) throws Exception {
        String existing = mount.dirDocIds.get(relDir);
        if (existing != null) return existing;
        int slash = relDir.lastIndexOf('/');
        String parentRel = slash > 0 ? relDir.substring(0, slash) : "";
        String name = slash > 0 ? relDir.substring(slash + 1) : relDir;
        String parentDocId = ensureTermuxDirDocId(mount, parentRel);
        Uri parentUri = DocumentsContract.buildDocumentUriUsingTree(mount.treeUri, parentDocId);
        Uri created = DocumentsContract.createDocument(
                getContentResolver(), parentUri, DocumentsContract.Document.MIME_TYPE_DIR, name);
        if (created == null) throw new java.io.IOException("createDocument returned null for " + relDir);
        String docId = DocumentsContract.getDocumentId(created);
        mount.dirDocIds.put(relDir, docId);
        return docId;
    }

    private void pushLocalChanges(TermuxMount mount, File dir, String relPrefix) {
        File[] children = dir.listFiles();
        if (children == null) return;
        ContentResolver resolver = getContentResolver();
        for (File child : children) {
            String name = child.getName();
            if (child.isDirectory()) {
                if (shouldSkipLocalPushDir(name)) continue;
                String rel = relPrefix.isEmpty() ? name : (relPrefix + "/" + name);
                pushLocalChanges(mount, child, rel);
                continue;
            }
            if (!child.isFile()) continue;
            String rel = relPrefix.isEmpty() ? name : (relPrefix + "/" + name);
            long lm = child.lastModified();
            long ls = child.length();
            TermuxEntry entry = mount.files.get(rel);
            if (entry != null && lm == entry.localMtime && ls == entry.localSize) {
                continue;
            }
            try {
                Uri docUri = entry != null ? entry.docUri : null;
                String docId = entry != null ? entry.docId : null;
                if (docUri == null) {
                    int slash = rel.lastIndexOf('/');
                    String parentRel = slash > 0 ? rel.substring(0, slash) : "";
                    String parentDocId = ensureTermuxDirDocId(mount, parentRel);
                    Uri parentUri = DocumentsContract.buildDocumentUriUsingTree(mount.treeUri, parentDocId);
                    docUri = DocumentsContract.createDocument(resolver, parentUri, mimeFor(name), name);
                    if (docUri == null) continue;
                    docId = DocumentsContract.getDocumentId(docUri);
                }
                OutputStream out = openSafOutputStream(docUri);
                if (out == null) continue;
                try (InputStream in = new FileInputStream(child); OutputStream target = out) {
                    byte[] buf = new byte[64 * 1024];
                    int n;
                    while ((n = in.read(buf)) != -1) target.write(buf, 0, n);
                    target.flush();
                }
                long[] remoteMeta = queryDocStamp(docUri);
                mount.files.put(rel, new TermuxEntry(docUri, docId, lm, ls, remoteMeta[0], remoteMeta[1]));
            } catch (Exception e) {
                ALogger.w(TAG, "Could not push " + rel + " to Termux: " + e.getMessage());
            }
        }
    }

    private long[] queryDocStamp(Uri docUri) {
        String[] proj = new String[] {
                DocumentsContract.Document.COLUMN_LAST_MODIFIED,
                DocumentsContract.Document.COLUMN_SIZE
        };
        try (Cursor c = getContentResolver().query(docUri, proj, null, null, null)) {
            if (c != null && c.moveToFirst()) {
                return new long[] {
                        c.isNull(0) ? 0L : c.getLong(0),
                        c.isNull(1) ? 0L : c.getLong(1)
                };
            }
        } catch (Throwable ignored) {
        }
        return new long[] { 0L, 0L };
    }

    public void syncTermuxMounts() {
        boolean hasMounts;
        synchronized (termuxMounts) {
            hasMounts = !termuxMounts.isEmpty();
        }
        if (!hasMounts || !termuxSyncBusy.compareAndSet(false, true)) return;
        io.execute(() -> {
            try {
                java.util.List<TermuxMount> snapshot;
                synchronized (termuxMounts) {
                    snapshot = new java.util.ArrayList<>(termuxMounts.values());
                }
                long now = System.currentTimeMillis();
                for (TermuxMount mount : snapshot) {
                    pushLocalChanges(mount, mount.mirrorRoot, "");
                    if (now - mount.lastPullMs >= 2500L) {
                        pullTermuxSubtree(mount, "", mount.treeDocId);
                        mount.lastPullMs = System.currentTimeMillis();
                    }
                }
            } catch (Throwable t) {
                ALogger.w(TAG, "Termux mount sync failed", t);
            } finally {
                termuxSyncBusy.set(false);
            }
        });
    }

    /**
     * Unpacks the bundled themes into the app's files folder. The shell copies them into Coiman's
     * config folder, where its theme picker lists them.
     */
    private void extractThemes() {
        try {
            String[] names = getAssets().list("coiman-themes");
            if (names == null || names.length == 0) {
                ALogger.e(TAG, "extractThemes: assets/coiman-themes is missing or empty");
                return;
            }
            File target = new File(getFilesDir(), "coiman-themes");
            target.mkdirs();
            int copied = 0;
            for (String name : names) {
                if (!name.endsWith(".json")) continue;
                File file = new File(target, name);
                if (file.exists() && file.length() > 0) continue;
                try (InputStream in = getAssets().open("coiman-themes/" + name);
                     OutputStream out = new FileOutputStream(file)) {
                    byte[] buf = new byte[64 * 1024];
                    int read;
                    while ((read = in.read(buf)) != -1) out.write(buf, 0, read);
                    copied++;
                }
            }
            ALogger.i(TAG, "extractThemes: " + copied + " theme(s) added, " + names.length + " asset(s) found");
        } catch (Throwable t) {
            ALogger.e(TAG, "extractThemes failed", t);
        }
    }

    /**
     * How much of the window the soft keyboard covers, in pixels (0 when it is hidden).
     *
     * The value is read on the UI thread by {@link #watchKeyboardHeight} and kept here: the
     * shell asks for it from the render thread every frame, and window insets may only be read
     * from the UI thread.
     */
    public int imeInsetBottom() {
        return imeInset;
    }

    /** The keyboard inset the layout listener saw last, in pixels. */
    private volatile int imeInset = 0;

    /** The height reported last; -1 when it has never been reported. */
    private int lastImeHeight = -1;

    /** Reads the keyboard's inset; UI thread only. */
    private int computeImeInset() {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                android.view.WindowInsets insets =
                        getWindow() == null ? null : getWindow().getDecorView().getRootWindowInsets();
                if (insets != null) {
                    return insets.getInsets(android.view.WindowInsets.Type.ime()).bottom;
                }
            }
        } catch (Throwable ignored) {
        }
        return 0;
    }

    /**
     * Reports the keyboard's height whenever the window's layout changes (the keyboard opens or
     * closes). The shell needs a repaint to draw the new layout, and nothing else would ask for
     * one at that moment: {@link #wakeNativeLoop()} sends it an input event.
     */
    private void watchKeyboardHeight() {
        android.view.View decor = getWindow() == null ? null : getWindow().getDecorView();
        if (decor == null) return;
        decor.getViewTreeObserver().addOnGlobalLayoutListener(() -> {
            int height = computeImeInset();
            imeInset = height;
            if (height == lastImeHeight) return;
            lastImeHeight = height;
            ALogger.i(TAG, "keyboard height: " + height + " px");
            wakeNativeLoop();
        });
    }
}
"""
Path(sys.argv[2]).write_text(text)
print("CoimanIdActivity.java: SAF Activity + TermuxBroker")
PY

python3 "$ROOT/lib/app_icons.py" --src "$SRC_ABS" --app "$APP" --dest "$DEST/res" || true

# The file-association filters for code and text documents.
python3 - "$DEST/Cargo.toml" "$ROOT" "$APP" <<'PY'
from pathlib import Path
import sys, tomllib
path, root, app = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
sys.path.insert(0, str(root / "lib"))
import file_associations
if not file_associations.patch_cargo_toml(path, app):
    print("warning: no intent_filter line to patch in the launcher manifest")
tomllib.loads(path.read_text())
PY

# --------------------------------------------------------------------------------------------------
# The Termux shim, compiled twice: tools (quiet_command) and the interactive terminal.
# --------------------------------------------------------------------------------------------------
find_ndk() {
    local candidate
    for candidate in "${ANDROID_NDK_HOME:-}" "${ANDROID_NDK_ROOT:-}" "${NDK_HOME:-}"; do
        [[ -n "$candidate" && -d "$candidate" ]] && { echo "$candidate"; return; }
    done
    candidate="$(find "$ROOT/android-sdk/ndk" -maxdepth 1 -mindepth 1 -type d 2>/dev/null | sort -V | tail -n 1)"
    [[ -n "$candidate" ]] && { echo "$candidate"; return; }
    return 1
}
NDK_PATH="$(find_ndk || true)"
[[ -n "$NDK_PATH" ]] || { echo "ERROR: could not find the Android NDK to build the Termux shim" >&2; exit 1; }
TOOLCHAIN="$NDK_PATH/toolchains/llvm/prebuilt/linux-x86_64"
CC="$TOOLCHAIN/bin/aarch64-linux-android28-clang"
if [[ ! -x "$CC" ]]; then
    CC="$(find "$TOOLCHAIN/bin" -maxdepth 1 -name 'aarch64-linux-android*-clang' -type f | sort -V | tail -n 1)"
fi
[[ -n "$CC" && -x "$CC" ]] || { echo "ERROR: no arm64 clang in $TOOLCHAIN/bin" >&2; exit 1; }

SHIM_DIR="$DEST/extra-jniLibs/arm64-v8a"
mkdir -p "$SHIM_DIR"
echo "Compiling the Termux shim with $CC"
"$CC" -O2 -fPIE -pie -pthread -o "$SHIM_DIR/libcoiman_termux_shim.so" "$ADAPTER/shim/termux_shim.c"
cp -f "$SHIM_DIR/libcoiman_termux_shim.so" "$SHIM_DIR/libcoiman_termux_shell.so"
chmod 0755 "$SHIM_DIR/libcoiman_termux_shim.so" "$SHIM_DIR/libcoiman_termux_shell.so"

# The emulator ABI is not a supported build target here (Termux is an arm64 device application),
# but Gradle packages a multi-ABI jniLibs tree as-is. An x86_64 emulator build is opt-in.
if [[ "${ARTCRAFT_TERMUX_X86_64:-}" == "1" ]]; then
    mkdir -p "$DEST/extra-jniLibs/x86_64"
    CC64="$TOOLCHAIN/bin/x86_64-linux-android28-clang"
    [[ -x "$CC64" ]] || CC64="$(find "$TOOLCHAIN/bin" -maxdepth 1 -name 'x86_64-linux-android*-clang' -type f | sort -V | tail -n 1)"
    "$CC64" -O2 -fPIE -pie -pthread -o "$DEST/extra-jniLibs/x86_64/libcoiman_termux_shim.so" "$ADAPTER/shim/termux_shim.c"
    cp -f "$DEST/extra-jniLibs/x86_64/libcoiman_termux_shim.so" "$DEST/extra-jniLibs/x86_64/libcoiman_termux_shell.so"
fi

printf 'Generated by artcraft-android-builder; custom adapter sourced from adapters/coiman-tablet.\n' \
    > "$DEST/.artcraft-android-builder-generated"

echo "Installed $TITLE adapter in $DEST"

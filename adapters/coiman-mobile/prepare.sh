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
APP="${1:-coiman-mobile}"
TITLE="${2:-Coiman IDE}"
SRC="${3:-source/coiman-mobile}"
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
if [[ "$SRC" = /* ]]; then
    SRC_ABS="$SRC"
else
    SRC_ABS="$ROOT/$SRC"
fi
ADAPTER="$ROOT/adapters/coiman-mobile"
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
if '"apps/coiman-mobile-android"' not in inner:
    new_inner = inner.rstrip()
    if not new_inner.endswith(","):
        new_inner += ","
    new_inner += ' "apps/coiman-mobile-android"'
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

# Mobile keeps upstream's crates.io egui/eframe stack (its entry crate pins
# eframe glow + winit 0.30); the builder egui-fork patches are tablet-only.
tomllib.loads(s)
p.write_text(s)
print("workspace: added apps/coiman-mobile-android, the trash patch")
PY

mkdir -p "$SRC_ABS/vendor"
rm -rf "$SRC_ABS/vendor/trash"
cp -a "$ADAPTER/vendor/trash" "$SRC_ABS/vendor/trash"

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

python3 - "$SRC_ABS/crates/coiman-core/src/lib.rs" "$SRC_ABS/crates/coiman-core/src/terminal/pty.rs" \
    "$SRC_ABS/crates/coiman-core/src/language/lsp/discovery.rs" "$SRC_ABS/crates/coiman-core/src/language/lsp/servers.rs" <<'PY'
from pathlib import Path
import sys

root, pty, discovery, servers = (Path(arg) for arg in sys.argv[1:])

lib = root.read_text()
changed = False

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
    print("coiman-core: android_termux module registered")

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
# Android polish for the mobile UI: keep /sdcard as the default folder name (canonicalize turns it
# into /storage/emulated/0, whose basename "0" hides the default folder), and retry Git detection
# while Termux's RUN_COMMAND permission is still being granted after the first frame.
python3 - "$SRC_ABS/crates/coiman-ide/src/app/mod.rs" "$SRC_ABS/crates/coiman-ide/src/app/project/git_setup.rs" <<'PY'
from pathlib import Path
import sys
mod = Path(sys.argv[1])
t = mod.read_text()
old = """        if let Some(path) = start_path {
            let path = path.canonicalize().map(strip_verbatim).unwrap_or(path);
            if path.is_dir() {"""
new = """        if let Some(path) = start_path {
            // Android: keep the path as given so /sdcard stays /sdcard.
            #[cfg(target_os = "android")]
            let path = path;
            #[cfg(not(target_os = "android"))]
            let path = path.canonicalize().map(strip_verbatim).unwrap_or(path);
            if path.is_dir() {"""
if new in t:
    print("app/mod.rs: Android start path already uncanonicalized")
elif t.count(old) == 1:
    mod.write_text(t.replace(old, new, 1))
    print("app/mod.rs: Android start path kept as given (/sdcard)")
else:
    raise SystemExit(f"app/mod.rs start_path anchor gone (count={t.count(old)})")

setup = Path(sys.argv[2])
s = setup.read_text()
old = """    pub(crate) fn pump_git_setup(&mut self, ctx: &egui::Context) {
        let root = self.git_repo().map(|r| r.root.clone());"""
new = """    pub(crate) fn pump_git_setup(&mut self, ctx: &egui::Context) {
        // Android: Termux's RUN_COMMAND permission is granted after the first frame; keep
        // re-probing every couple of seconds until Git is found.
        #[cfg(target_os = "android")]
        if self.git_setup.reading.is_none()
            && self.git_setup.info.as_ref().is_some_and(|info| info.installed.is_none())
        {
            use std::sync::{Mutex, OnceLock};
            static NEXT_RETRY: OnceLock<Mutex<Option<std::time::Instant>>> = OnceLock::new();
            let now = std::time::Instant::now();
            let slot = NEXT_RETRY.get_or_init(|| Mutex::new(None));
            let mut due = slot.lock().unwrap_or_else(|e| e.into_inner());
            if due.is_none_or(|at| now >= at) {
                *due = Some(now + std::time::Duration::from_secs(2));
                self.git_setup.read_for = None;
            }
            ctx.request_repaint_after(std::time::Duration::from_millis(500));
        }
        let root = self.git_repo().map(|r| r.root.clone());"""
if new in s:
    print("git_setup.rs: Android git retry already present")
elif s.count(old) == 1:
    setup.write_text(s.replace(old, new, 1))
    print("git_setup.rs: Android retries git detection until Termux answers")
else:
    raise SystemExit(f"git_setup.rs pump_git_setup anchor gone (count={s.count(old)})")
PY

# --------------------------------------------------------------------------------------------------
# The Android shell crate itself: upstream's own coiman-android entry (its lib.rs +
# outside.rs and Java side), renamed to this app's package, with the builder's Termux
# bridge grafted in (the coiman-core Termux patches above are shared with the tablet
# variant). The renderer stays upstream's glow path (no wgpu), so the builder's
# gpu_fallback template does not apply here. File access stays
# upstream's: Outside.java's system chooser is SAF (ACTION_OPEN_DOCUMENT) with
# write-back to the originating app, and storage() lists device storage once
# all-files access is granted. No bootstrap zip is packaged: without it the entry
# falls back to /system/bin/sh, and the Termux shim/session patches above route
# tools and the terminal through Termux instead.
# --------------------------------------------------------------------------------------------------
mkdir -p "$DEST"
# The staged launcher is rebuilt from scratch every time: a leftover file from an earlier build
# (or from the builder's own generated launcher) must not survive into the APK.
rm -rf "$DEST"
mkdir -p "$DEST/src" "$DEST/java/com/anything/coimanmobile" "$DEST/res" "$DEST/assets"
cp -f "$SRC_ABS/crates/coiman-android/src/lib.rs" "$DEST/src/lib.rs"
cp -f "$SRC_ABS/crates/coiman-android/src/outside.rs" "$DEST/src/outside.rs"
cp -f "$ADAPTER/src/termux.rs" "$DEST/src/termux.rs"
cp -a "$ADAPTER/assets/." "$DEST/assets/" 2>/dev/null || true
python3 - "$DEST/src/lib.rs" "$DEST/src/outside.rs" <<'PY'
from pathlib import Path
import sys

for arg in sys.argv[1:]:
    p = Path(arg)
    t = p.read_text()
    t = t.replace("io.github.manuelcoimbra.coimanide", "com.anything.coimanmobile")
    t = t.replace("io_github_manuelcoimbra_coimanide", "com_anything_coimanmobile")
    p.write_text(t)

print("coiman-android: package renamed for JNI")

lib = Path(sys.argv[1])
t = lib.read_text()

# The builder's Termux bridge (same env contract as the tablet port): install the shim env
# before anything runs tools, the terminal or the explorer.
if "mod termux;" not in t:
    anchor = "#[cfg(target_os = \"android\")]\nmod outside;"
    if anchor not in t:
        raise SystemExit("coiman-android lib.rs no longer declares mod outside")
    t = t.replace(anchor, anchor + "\n\n#[cfg(target_os = \"android\")]\nmod termux;", 1)

if "termux::install_env(&app);" not in t:
    anchor = "    coiman_core::applog::start();\n"
    if anchor not in t:
        raise SystemExit("coiman-android lib.rs applog start anchor gone")
    t = t.replace(anchor, anchor + "    termux::install_env(&app);\n", 1)

# Default opened directory: the shared storage root (/sdcard/) when no project was left open.
old_start = "    let start = home_dir.map(|home| std::path::PathBuf::from(home).join(\"projects\"));"
new_start = "    let start = home_dir.map(|_| std::path::PathBuf::from(\"/sdcard\"));"
if old_start in t:
    t = t.replace(old_start, new_start, 1)
elif new_start not in t:
    raise SystemExit("coiman-android lib.rs default start anchor gone")

# Ask for device storage access at startup (all-files settings on Android 11+, runtime
# permission before that), like the tablet shell does.
if "outside::allow_storage(&app);" not in t:
    anchor = "    outside::set_up(&app);\n"
    if anchor not in t:
        raise SystemExit("coiman-android lib.rs outside::set_up anchor gone")
    t = t.replace(anchor, anchor + "    outside::allow_storage(&app);\n", 1)

lib.write_text(t)
print("coiman-android lib.rs: Termux env wired, default folder /sdcard, storage access requested")

outside = Path(sys.argv[2])
o = outside.read_text()
if "pub fn allow_storage" not in o:
    anchor = "fn call(env: &mut JNIEnv, activity: &JObject, name: &str) -> jni::errors::Result<()> {"
    if anchor not in o:
        raise SystemExit("coiman-android outside.rs call() anchor gone")
    addition = '''/// Asks Android for access to the device's shared storage (the all-files settings screen on
/// Android 11+, the runtime permission prompt on older versions).
pub fn allow_storage(app: &AndroidApp) {
    let _ = with_activity(app, |env, a| call(env, a, "allowStorage"));
}

'''
    o = o.replace(anchor, addition + anchor, 1)
    outside.write_text(o)
print("coiman-android outside.rs: allow_storage added")
PY

# Wire the builder's on-by-default keyboard-redraw toggle into the upstream coiman-android
# shell (jni 0.21 API) so the shared settings_ui checkbox controls the Activity pref.
python3 - "$DEST/src/lib.rs" "$SRC_ABS/crates/coiman-ide/src/lib.rs" <<'PY'
from pathlib import Path
import sys

lib_path, ui_lib_path = Path(sys.argv[1]), Path(sys.argv[2])
t = lib_path.read_text()
if "init_android_keyboard_redraw" not in t:
    anchor = "    termux::install_env(&app);\n"
    if anchor not in t:
        raise SystemExit("coiman-android lib.rs termux env anchor gone")
    t = t.replace(anchor, anchor + "    init_android_keyboard_redraw(&app);\n", 1)
    helper = r"""
#[cfg(target_os = "android")]
fn init_android_keyboard_redraw(app: &winit::platform::android::activity::AndroidApp) {
    use jni::{objects::{JObject, JValue}, JavaVM};
    let read_enabled = || -> bool {
        let Ok(jvm) = (unsafe { JavaVM::from_raw(app.vm_as_ptr() as *mut jni::sys::JavaVM) }) else {
            return true;
        };
        let Ok(mut env) = jvm.attach_current_thread() else { return true; };
        let activity = unsafe { JObject::from_raw(app.activity_as_ptr() as jni::sys::jobject) };
        match env.call_method(&activity, "isKeyboardRedrawEnabled", "()Z", &[]) {
            Ok(value) => value.z().unwrap_or(true),
            Err(_) => {
                let _ = env.exception_clear();
                true
            }
        }
    };
    coiman_ide::android_fullscreen::set_keyboard_redraw_initial(read_enabled());
    let app_for_cb = app.clone();
    coiman_ide::android_fullscreen::set_keyboard_redraw_handler(move |enabled| {
        let Ok(jvm) = (unsafe { JavaVM::from_raw(app_for_cb.vm_as_ptr() as *mut jni::sys::JavaVM) }) else {
            return;
        };
        let Ok(mut env) = jvm.attach_current_thread() else { return; };
        let activity = unsafe { JObject::from_raw(app_for_cb.activity_as_ptr() as jni::sys::jobject) };
        let _ = env.call_method(
            &activity,
            "setKeyboardRedrawEnabled",
            "(Z)V",
            &[JValue::Bool(if enabled { 1 } else { 0 })],
        );
        let _ = env.exception_clear();
    });
}
"""
    t = t.rstrip() + "\n" + helper
    lib_path.write_text(t)
    print("coiman-android lib.rs: keyboard redraw JNI bridge wired")

if ui_lib_path.is_file():
    u = ui_lib_path.read_text()
    if "pub mod android_fullscreen;" not in u:
        ui_lib_path.write_text(u.rstrip() + "\npub mod android_fullscreen;\n")
print("coiman-ide lib.rs: android_fullscreen module ensured")
PY

# Java side: upstream's CoimanActivity/Outside/JobsService/TypingView, renamed to this app's
# package, plus the builder's TermuxBroker wired into the activity (same field + start()
# injection the tablet variant does into its SAF Activity).
for f in CoimanActivity.java Outside.java JobsService.java TypingView.java; do
    cp -f "$SRC_ABS/android/java/io/github/manuelcoimbra/coimanide/$f" "$DEST/java/com/anything/coimanmobile/$f"
done
cp -f "$ADAPTER/java/com/anything/coimanmobile/TermuxBroker.java" "$DEST/java/com/anything/coimanmobile/TermuxBroker.java"
python3 - "$DEST/java/com/anything/coimanmobile/CoimanActivity.java" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
t = p.read_text()
t = t.replace("io.github.manuelcoimbra.coimanide", "com.anything.coimanmobile")
field_anchor = "    private TypingView typing;"
if field_anchor not in t:
    raise SystemExit("CoimanActivity.java no longer has the typing field anchor")
if "private TermuxBroker termuxBroker;" not in t:
    t = t.replace(field_anchor, field_anchor + "\n    private TermuxBroker termuxBroker;", 1)
init_anchor = "        outside = new Outside(this);\n"
if init_anchor not in t:
    raise SystemExit("CoimanActivity.java no longer constructs Outside in onCreate")
if "termuxBroker = new TermuxBroker(this);" not in t:
    t = t.replace(init_anchor, init_anchor + "        termuxBroker = new TermuxBroker(this);\n        termuxBroker.start();\n", 1)
p.write_text(t)
print("CoimanActivity.java: TermuxBroker wired in")
PY
python3 - "$DEST/java/com/anything/coimanmobile/Outside.java" "$DEST/java/com/anything/coimanmobile/JobsService.java" "$DEST/java/com/anything/coimanmobile/TypingView.java" "$DEST/java/com/anything/coimanmobile/TermuxBroker.java" <<'PY'
from pathlib import Path
import sys
for arg in sys.argv[1:]:
    p = Path(arg)
    t = p.read_text()
    t = t.replace("io.github.manuelcoimbra.coimanide", "com.anything.coimanmobile")
    t = t.replace("com.anything.coimantablet", "com.anything.coimanmobile")
    p.write_text(t)
print("java: package renamed to com.anything.coimanmobile")
PY
# Storage access on modern Android: the legacy WRITE_EXTERNAL_STORAGE check is never granted
# on Android 11+ (manifest maxSdkVersion 29), so Outside must use the all-files toggle
# (MANAGE_EXTERNAL_STORAGE) there, like the tablet shell's safRequestStoragePermission.
python3 - "$DEST/java/com/anything/coimanmobile/Outside.java" <<'PY'
from pathlib import Path
import sys

p = Path(sys.argv[1])
t = p.read_text()

old_allow = """    /** Asks for access to the device's storage; where Android asks no more, its settings page. */
    void allow() {
        if (askedInVain) {
            Uri app = Uri.fromParts("package", activity.getPackageName(), null);
            activity.startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, app));
            return;
        }
        activity.requestPermissions(
                new String[] {Manifest.permission.READ_EXTERNAL_STORAGE, Manifest.permission.WRITE_EXTERNAL_STORAGE},
                ALLOW);
    }"""
new_allow = """    /** Asks for access to the device's storage; where Android asks no more, its settings page. */
    void allow() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            // Android 11+: broad storage access is the "All files access" toggle in settings.
            if (Environment.isExternalStorageManager()) {
                return;
            }
            try {
                Intent intent = new Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION);
                intent.setData(Uri.parse("package:" + activity.getPackageName()));
                activity.startActivity(intent);
            } catch (Exception e) {
                try {
                    activity.startActivity(new Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION));
                } catch (Exception ignored) {
                }
            }
            return;
        }
        if (askedInVain) {
            Uri app = Uri.fromParts("package", activity.getPackageName(), null);
            activity.startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, app));
            return;
        }
        activity.requestPermissions(
                new String[] {Manifest.permission.READ_EXTERNAL_STORAGE, Manifest.permission.WRITE_EXTERNAL_STORAGE},
                ALLOW);
    }"""

old_allowed = """    private boolean allowed() {
        return activity.checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE)
                == PackageManager.PERMISSION_GRANTED;
    }"""
new_allowed = """    private boolean allowed() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            return Environment.isExternalStorageManager();
        }
        return activity.checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE)
                == PackageManager.PERMISSION_GRANTED;
    }"""

if "isExternalStorageManager" not in t:
    if old_allow not in t or old_allowed not in t:
        raise SystemExit("Outside.java allow()/allowed() anchors gone")
    t = t.replace(old_allow, new_allow, 1).replace(old_allowed, new_allowed, 1)
    p.write_text(t)
    print("Outside.java: Android 11+ all-files access for storage()/allow()")
PY
cp -a "$SRC_ABS/android/res/." "$DEST/res/"

cat > "$DEST/Cargo.toml" <<'EOF'
[package]
name = "coiman-mobile-android"
version = "0.11.0"
edition = "2024"
license = "MIT"
publish = false

[lib]
name = "coiman_android"
crate-type = ["cdylib"]

[dependencies]
coiman-ide = { path = "../../crates/coiman-ide" }
coiman-core = { path = "../../crates/coiman-core" }
eframe = { version = "0.37.0", default-features = false, features = ["android-native-activity", "glow", "clipboard", "default_fonts", "links"] }
jni = "0.21.1"
winit = { version = "0.30.13", default-features = false, features = ["android-native-activity"] }

[package.metadata.android]
package = "com.anything.coimanmobile"
apk_name = "coiman-mobile"
build_targets = ["aarch64-linux-android", "x86_64-linux-android"]
resources = "res"
java_sources = "java"

[package.metadata.android.sdk]
min_sdk_version = 28
target_sdk_version = 35

[[package.metadata.android.uses_permission]]
name = "android.permission.INTERNET"

[[package.metadata.android.uses_permission]]
name = "android.permission.MANAGE_EXTERNAL_STORAGE"

[[package.metadata.android.uses_permission]]
name = "android.permission.READ_EXTERNAL_STORAGE"
max_sdk_version = 32

[[package.metadata.android.uses_permission]]
name = "android.permission.WRITE_EXTERNAL_STORAGE"
max_sdk_version = 29

[[package.metadata.android.uses_permission]]
name = "android.permission.FOREGROUND_SERVICE"

[[package.metadata.android.uses_permission]]
name = "android.permission.POST_NOTIFICATIONS"

[[package.metadata.android.uses_permission]]
name = "android.permission.WAKE_LOCK"

# Termux gates RUN_COMMAND on this signature permission; the service refuses commands from an
# app that does not hold it.
[[package.metadata.android.uses_permission]]
name = "com.termux.permission.RUN_COMMAND"

# Android 11+ package visibility: without this the RUN_COMMAND service cannot be resolved.
[[package.metadata.android.queries]]
package = "com.termux"

[package.metadata.android.application]
label = "Coiman IDE Mobile"
theme = "@android:style/Theme.Material.NoActionBar"
icon = "@mipmap/ic_launcher"

[[package.metadata.android.application.activity]]
name = ".CoimanActivity"
config_changes = "orientation|screenSize|screenLayout|smallestScreenSize|keyboard|keyboardHidden|navigation|uiMode|density|fontScale|locale|layoutDirection|touchscreen|colorMode|fontWeightAdjustment|mcc|mnc"
label = "Coiman IDE Mobile"
launch_mode = "singleTask"
exported = true
window_soft_input_mode = "adjustResize|stateHidden"
# The MAIN/LAUNCHER filter that gives the APK a launcher icon; lib/file_associations.py may
# append VIEW/SEND filters for source and text documents by rewriting this single line.
intent_filter = [{ actions = ["android.intent.action.MAIN"], categories = ["android.intent.category.LAUNCHER"] }]

[[package.metadata.android.application.activity.meta_data]]
name = "android.app.lib_name"
value = "coiman_android"

[[package.metadata.android.application.service]]
name = ".JobsService"
exported = false
EOF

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

printf 'Generated by artcraft-android-builder; custom adapter sourced from adapters/coiman-mobile.\n' \
    > "$DEST/.artcraft-android-builder-generated"

echo "Installed $TITLE adapter in $DEST"

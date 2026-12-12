#!/usr/bin/env bash
set -Eeuo pipefail
APP="${1:-diagramcraft}"
TITLE="${2:-DiagramCraft}"
SRC="${3:-source/diagramcraft}"
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
SRC_ABS="$ROOT/$SRC"
ADAPTER="$ROOT/adapters/diagramcraft"
DEST="$SRC_ABS/apps/$APP-android"

# Inject storytold/egui 0.37 patches so eframe matches vendored egui-winit and egui-wgpu
python3 - "$SRC_ABS/Cargo.toml" <<'PY'
from pathlib import Path
import sys, tomllib
p = Path(sys.argv[1])
s = p.read_text()
entries = '''
ecolor = { git = "https://github.com/storytold/egui.git", rev = "6d518fc799681571963842f95b55a6b68431b15a" }
emath = { git = "https://github.com/storytold/egui.git", rev = "6d518fc799681571963842f95b55a6b68431b15a" }
epaint = { git = "https://github.com/storytold/egui.git", rev = "6d518fc799681571963842f95b55a6b68431b15a" }
epaint_default_fonts = { git = "https://github.com/storytold/egui.git", rev = "6d518fc799681571963842f95b55a6b68431b15a" }
egui = { git = "https://github.com/storytold/egui.git", rev = "6d518fc799681571963842f95b55a6b68431b15a" }
egui_glow = { git = "https://github.com/storytold/egui.git", rev = "6d518fc799681571963842f95b55a6b68431b15a" }
egui_extras = { git = "https://github.com/storytold/egui.git", rev = "6d518fc799681571963842f95b55a6b68431b15a" }
egui_kittest = { git = "https://github.com/storytold/egui.git", rev = "6d518fc799681571963842f95b55a6b68431b15a" }
egui_system_font_provider = { git = "https://github.com/storytold/egui.git", rev = "6d518fc799681571963842f95b55a6b68431b15a" }
eframe = { git = "https://github.com/storytold/egui.git", rev = "6d518fc799681571963842f95b55a6b68431b15a" }
'''
dc_ui_toml = (p.parent / "crates" / "dc-ui" / "Cargo.toml").read_text() if (p.parent / "crates" / "dc-ui" / "Cargo.toml").is_file() else ""
upstream_038 = 'eframe = { version = "0.38' in dc_ui_toml
if upstream_038:
    print("DiagramCraft upstream is on egui/eframe 0.38; skipping storytold 0.37 fork patches (registry 0.38 stack is used)")
elif "https://github.com/storytold/egui.git" not in s:
    header = "[patch.crates-io]"
    s = (s.replace(header, header + "\n" + entries.strip(), 1) if header in s
         else s.rstrip() + "\n\n" + header + "\n" + entries.strip() + "\n")
    tomllib.loads(s)
    p.write_text(s)
PY

# DiagramCraft v0.2.13 asks for rfd 0.18, which has no Android backend; the builder vendors
# the Android-compatible rfd 0.17.2 and patches it in, so ask for that version too.
python3 - "$SRC_ABS/crates/dc-ui/Cargo.toml" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
s = p.read_text()
old = 'rfd = { version = "0.18.0", default-features = false, features = ["xdg-portal"] }'
new = 'rfd = { version = "0.17", default-features = false, features = ["xdg-portal"] }'
if old in s:
    p.write_text(s.replace(old, new))
    print("Pinned dc-ui rfd to 0.17 (vendored Android backend)")
elif 'version = "0.17"' in s:
    print("dc-ui rfd already pinned to 0.17")
else:
    print("WARNING: dc-ui rfd dependency not in the expected form")
PY

# Patch dc spellcheck.rs for Android (system_dict_dirs has no default on Android)
python3 - "$SRC_ABS/crates/dc/src/spellcheck.rs" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
s = p.read_text()
target = "fn system_dict_dirs() -> Vec<PathBuf> {"
replacement = target + '\n    #[cfg(target_os = "android")]\n    return Vec::new();'
if 'target_os = "android"' in s:
    print("dc spellcheck.rs already patched for Android")
elif target in s:
    s = s.replace(target, replacement, 1)
    p.write_text(s)
    print("Patched dc spellcheck.rs for Android")
else:
    raise SystemExit("Could not find system_dict_dirs in dc spellcheck.rs")
PY

# Patch dc-ui to handle Android if an older checkout still launches hyperlinks via std::process::Command
python3 - "$SRC_ABS/crates/dc-ui/src" <<'PY'
from pathlib import Path
import re, sys

dc_ui_src = Path(sys.argv[1])
candidates = [p for p in [dc_ui_src / "app.rs", *sorted((dc_ui_src / "app").glob("*.rs"))] if p.is_file()]
target_file = next((p for p in candidates if "fn follow_hyperlink" in p.read_text() and "std::process::Command::new(open)" in p.read_text()), None)
if target_file is None:
    print("dc-ui has no std::process::Command hyperlink launcher; skipping")
    sys.exit(0)

s = target_file.read_text()
if 'target_os = "android"' in s and 'not supported on Android' in s:
    print(f"{target_file.name} already patched for Android")
elif '        #[cfg(not(target_arch = "wasm32"))]\n        {' in s:
    # Current upstream shape: the OS-openers live in a `not(wasm32)` block after the
    # wasm `open_url` branch. Give Android its own early return ahead of that block and
    # exclude Android from it.
    new_anchor = '        #[cfg(not(target_arch = "wasm32"))]\n        {'
    android_block = (
        '        #[cfg(target_os = "android")]\n'
        '        {\n'
        '            // On Android there is no process to hand the link to; the app shell handles\n'
        '            // VIEW/SEND intents instead.\n'
        '            self.status = crate::i18n::strs().msg_could_not_open_address_e(address, "not supported on Android".to_string());\n'
        '            return;\n'
        '        }\n'
        '        #[cfg(not(any(target_arch = "wasm32", target_os = "android")))]\n'
        '        {'
    )
    target_file.write_text(s.replace(new_anchor, android_block, 1))
    print(f"Patched {target_file.name} for Android")
else:
    pattern = r'(fn follow_hyperlink\(&mut self, address: &str, sub: &str\) \{.*?)(\n        #\[cfg\(target_os = "linux"\)\]\n        let open = "xdg-open";.*?\n        match cmd\.arg\(&address\)\.spawn\(\) \{.*?\n        \})'
    replacement = r"""\1
        #[cfg(target_os = "linux")]
        let open = "xdg-open";
        #[cfg(target_os = "macos")]
        let open = "open";
        #[cfg(target_os = "windows")]
        let open = "cmd";
        #[cfg(target_os = "windows")]
        let flag = "/C";
        #[cfg(not(target_os = "windows"))]
        let flag = "";
        #[cfg(target_os = "android")]
        {
            // On Android there is no process to hand the link to; the app shell handles
            // VIEW/SEND intents instead.
            self.status = crate::i18n::strs().msg_could_not_open_address_e(address, "not supported on Android".to_string());
            return;
        }
        #[cfg(not(target_os = "android"))]
        {
            let mut cmd = std::process::Command::new(open);
            if !flag.is_empty() {
                cmd.arg(flag);
            }
            match cmd.arg(&address).spawn() {
                Ok(_) => self.status = crate::i18n::strs().msg_opened_address(address.clone()),
                Err(e) => {
                    self.status =
                        crate::i18n::strs().msg_could_not_open_address_e(address, e.to_string())
                }
            }
        }"""
    new_s, n = re.subn(pattern, replacement, s, flags=re.DOTALL)
    if n > 0:
        target_file.write_text(new_s)
        print(f"Patched {target_file.name} for Android")
    else:
        raise SystemExit(f"Could not patch follow_hyperlink in {target_file}")
PY

# Expose a public "open this file into the running app" seam for the Android shell's incoming
# VIEW/SEND intents. `load` is private upstream, and replacing the whole App would discard the
# user's settings, recents and loaded stencils.
python3 - "$SRC_ABS/crates/dc-ui/src" <<'PY'
from pathlib import Path
import re, sys

dc_ui_src = Path(sys.argv[1])
p = next((cand for cand in (dc_ui_src / "app" / "construct.rs", dc_ui_src / "app.rs") if cand.is_file()), None)
if p is None:
    raise SystemExit(f"Could not find dc-ui app.rs or app/construct.rs under {dc_ui_src}")
s = p.read_text()

addition = '''
    /// Open `path` into this running app (the Android shell's incoming VIEW/SEND intents).
    /// Unlike `with_doc`, this preserves the app's settings, recents and loaded stencils.
    pub fn open_document(&mut self, path: PathBuf) {
        self.load(path);
    }
'''

if "pub fn open_document" in s:
    print(f"dc-ui {p.name} already exposes open_document")
else:
    m = re.search(r'(pub fn with_doc\(path: &std::path::Path\) -> App \{.*?\n    \})', s, re.DOTALL)
    if m:
        target = m.group(1)
        s = s.replace(target, target + "\n" + addition, 1)
        p.write_text(s)
        print(f"Patched dc-ui {p.name} with open_document")
    else:
        raise SystemExit(f"Could not find dc-ui with_doc anchor in {p}")
PY

mkdir -p "$DEST"
cp -r "$ADAPTER/." "$DEST/"
rm -f "$DEST/prepare.sh" "$DEST/README.md"
rm -rf "$DEST/assets"
if [[ -d "$ADAPTER/assets" && ! -d "$SRC_ABS/assets" ]]; then
    cp -a "$ADAPTER/assets" "$SRC_ABS/"
fi
cp -f "$ROOT/templates/android/system_fonts.rs" "$DEST/src/system_fonts.rs"
cp -f "$ROOT/templates/android/mobile_text_bar.rs" "$DEST/src/mobile_text_bar.rs"
cp -f "$ROOT/templates/android/touch_gestures.rs" "$DEST/src/touch_gestures.rs"
[[ -f "$ADAPTER/src/mcp_http.rs" ]] || cp -f "$ROOT/templates/android/mcp_http.rs" "$DEST/src/mcp_http.rs"

python3 "$ROOT/lib/app_icons.py" --src "$SRC_ABS" --app "$APP" --dest "$DEST/res" || true
printf 'Generated by artcraft-android-builder; custom adapter sourced from adapters/diagramcraft.\n' > "$DEST/.artcraft-android-builder-generated"

python3 - "$DEST/Cargo.toml" "$ROOT" "$APP" <<'PY'
from pathlib import Path
import sys, tomllib
path, root, app = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
sys.path.insert(0, str(root / "lib"))
import file_associations
file_associations.patch_cargo_toml(path, app)
tomllib.loads(path.read_text())
PY
echo "Installed DiagramCraft adapter in $DEST"

# Make the launcher a member of the upstream workspace so its [patch.crates-io] and
# [patch."https://github.com/storytold/egui.git"] tables apply to the Android build. Without
# this the launcher is its own workspace, so the vendored winit never reaches egui-winit and
# the build fails with a stock winit that lacks the storytold IME extensions.
python3 - "$SRC_ABS/Cargo.toml" <<'PY'
from pathlib import Path
import re
import sys
p = Path(sys.argv[1])
s = p.read_text()
m = re.search(r'(?ms)^members\s*=\s*\[(.*?)\]', s)
if not m:
    raise SystemExit("DiagramCraft workspace has no members list; update the adapter prepare.sh")
inner = m.group(1)
if '"apps/diagramcraft-android"' not in inner:
    new_inner = inner.rstrip()
    if not new_inner.endswith(','):
        new_inner += ','
    new_inner += ' "apps/diagramcraft-android"'
    s = s[:m.start(1)] + new_inner + s[m.end(1):]
    p.write_text(s)
    print("Added apps/diagramcraft-android to the DiagramCraft workspace members")
PY
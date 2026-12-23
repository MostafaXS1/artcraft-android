#!/usr/bin/env bash
set -Eeuo pipefail
APP="${1:-notecraft}"
TITLE="${2:-NoteCraft}"
SRC="${3:-source/notecraft}"
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
SRC_ABS="$ROOT/$SRC"
ADAPTER="$ROOT/adapters/notecraft"
DEST="$SRC_ABS/apps/$APP-android"

# NoteCraft pinned rfd to 0.15 with tokio feature, but vendor/rfd is 0.17.2 (with ArtCraft SAF support).
# Bump rfd to 0.17 without the obsolete tokio feature so cargo can patch it to vendor/rfd.
sed -i 's/rfd = { version = "0.15".*/rfd = "0.17"/' "$SRC_ABS/Cargo.toml"

# Inject storytold/egui 0.37 patches so eframe matches vendored egui-winit and egui-wgpu
python3 - "$SRC_ABS/Cargo.toml" <<'PY'
from pathlib import Path
import re, sys, tomllib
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
'''.strip().splitlines()
header = "[patch.crates-io]"
m = re.search(r'(?m)^\[patch\.crates-io\]\s*$', s)
if m:
    after = s[m.end():]
    next_sec = re.search(r'(?m)^\[', after)
    patch_sec = after[:next_sec.start()] if next_sec else after
    rest = after[next_sec.start():] if next_sec else ""
    existing = set(re.findall(r'(?m)^\s*([A-Za-z0-9_-]+)\s*=', patch_sec))
    # Upstream patches `eframe` and (since v0.0.34) `epaint` to local vendor copies.
    # Both must be replaced by the git fork entries: a crates-io patch to a path copy
    # does not rewrite the copies inside the git egui checkout, so egui-wgpu would end
    # up with two different `epaint` crates (ColorImage type mismatch, E0308) — and
    # with two different `eframe`s. This drops NoteCraft's vendored-epaint RTL layout
    # fix (#857) on Android until the fork carries it.
    for replaced in ("eframe", "epaint"):
        patch_sec = re.sub(rf'(?m)^\s*{replaced}\s*=.*\n?', '', patch_sec)
        existing.discard(replaced)
    to_add = [line for line in entries if line.split("=", 1)[0].strip() not in existing]
    if to_add:
        s = s[:m.end()] + "\n" + "\n".join(to_add) + patch_sec + rest
        tomllib.loads(s)
        p.write_text(s)
else:
    s = s.rstrip() + "\n\n" + header + "\n" + "\n".join(entries) + "\n"
    tomllib.loads(s)
    p.write_text(s)
PY

# If upstream includes its own android crate (e.g. android/Cargo.toml), remove it to avoid
# duplicate package name collisions with apps/notecraft-android in the workspace.
if [[ -d "$SRC_ABS/android" ]]; then
    rm -rf "$SRC_ABS/android"
fi

python3 - "$SRC_ABS/Cargo.toml" <<'PY'
from pathlib import Path
import re, sys
p = Path(sys.argv[1])
s = p.read_text()
m = re.search(r'(?ms)^members\s*=\s*\[(.*?)\]', s)
if m:
    inner = m.group(1)
    inner = re.sub(r'["\']android["\']\s*,?', '', inner)
    new_inner = inner
    if '"apps/notecraft-android"' not in inner:
        new_inner = inner.rstrip()
        if not new_inner.endswith(','):
            new_inner += ','
        new_inner += ' "apps/notecraft-android"'
    s = s[:m.start(1)] + new_inner + s[m.end(1):]
    p.write_text(s)
PY

# Upstream's Android rfd stand-in (filepicker.android.rs) picks nothing: every save/open/folder
# dialog through it silently does nothing, which breaks importing into and exporting from
# NoteCraft. Replace it with a hookable shim and register the adapter shell's SAF bridge as the
# hook (see install_saf_launcher in src/lib.rs), so those dialogs answer with real SAF picks.
python3 - "$SRC_ABS/crates/ui-egui/src/filepicker.android.rs" "$SRC_ABS/crates/ui-egui/src/lib.rs" <<'PY'
from pathlib import Path
import sys

fp = Path(sys.argv[1])
lib = Path(sys.argv[2])
s = fp.read_text() if fp.is_file() else ""
if "set_picker_hook" not in s:
    fp.write_text('''//! File and folder dialogs on Android (builder SAF picker hook).
//!
//! Upstream's stand-in picked nothing, breaking import/export. The Android shell registers
//! a hook backed by the SAF bridge; without one (desktop tests) the old notice behaviour remains.

use std::cell::RefCell;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

thread_local! {
    static NOTICE: RefCell<Option<String>> = const { RefCell::new(None) };
}

/// The note left by the last dialog that could not open, taken once.
pub fn take_notice() -> Option<String> {
    NOTICE.with(|notice| notice.borrow_mut().take())
}

fn unavailable() {
    let note = crate::tl_id!("ui.android_no_file_picker").to_string();
    log::info!("file dialog requested on Android: {note}");
    NOTICE.with(|notice| *notice.borrow_mut() = Some(note));
}

/// What kind of dialog was asked for.
pub enum PickKind {
    Open,
    Save(String),
    Folder,
}

type Hook = Box<dyn Fn(PickKind) -> Option<PathBuf> + Send + Sync>;

static HOOK: OnceLock<Hook> = OnceLock::new();

/// Registers the Android shell's picker. Returns `false` if one is already registered.
pub fn set_picker_hook(hook: impl Fn(PickKind) -> Option<PathBuf> + Send + Sync + 'static) -> bool {
    HOOK.set(Box::new(hook)).is_ok()
}

fn pick(kind: PickKind) -> Option<PathBuf> {
    match HOOK.get() {
        Some(hook) => hook(kind),
        None => {
            unavailable();
            None
        }
    }
}

/// The subset of `rfd::FileDialog` that NoteCraft uses.
#[derive(Default)]
pub struct FileDialog {
    name: Option<String>,
}

impl FileDialog {
    pub fn new() -> FileDialog {
        FileDialog::default()
    }
    pub fn set_title(self, _title: impl Into<String>) -> FileDialog {
        self
    }
    pub fn set_directory(self, _path: impl AsRef<Path>) -> FileDialog {
        self
    }
    pub fn set_file_name(mut self, name: impl Into<String>) -> FileDialog {
        self.name = Some(name.into());
        self
    }
    pub fn add_filter(self, _name: impl Into<String>, _extensions: &[impl ToString]) -> FileDialog {
        self
    }
    pub fn pick_file(self) -> Option<PathBuf> {
        pick(PickKind::Open)
    }
    pub fn pick_folder(self) -> Option<PathBuf> {
        pick(PickKind::Folder)
    }
    pub fn save_file(self) -> Option<PathBuf> {
        pick(PickKind::Save(self.name.unwrap_or_default()))
    }
}
''')
    print("filepicker.android.rs: SAF picker hook shim installed")
else:
    print("filepicker.android.rs: picker hook already present")

ls = lib.read_text()
if "pub(crate) mod filepicker;" in ls:
    lib.write_text(ls.replace("pub(crate) mod filepicker;", "pub mod filepicker;", 1))
    print("ui-egui lib.rs: filepicker module made pub for the adapter hook")
PY

# Insert › Picture / File / Printout (and the source view's Add File) send Android to NoteCraft's
# own folder browser (browse.rs), which can only read shared storage with "All files access":
# without it the dialog offers nothing but NoteCraft's own folder, and the app never shows a
# normal picker (#271). The rfd stand-in above is backed by the SAF bridge, so let those
# commands take the desktop path, which asks it: the system picker opens, the chosen document
# is staged, and the page gets its copy. Guarded: a missing anchor leaves upstream as it is.
python3 - "$SRC_ABS/crates/ui-egui/src/app.rs" <<'PY'
from pathlib import Path
import re, sys

p = Path(sys.argv[1])
if p.is_file():
    s = p.read_text(encoding="utf-8")
    marker = "/* artcraft-android: SAF picker (#271) */"
    anchors = [
        # Insert › Printout
        r'if cfg!\(target_os = "android"\)( \{\s*let documents = \[)',
        # Insert › Picture / File
        r'if cfg!\(target_os = "android"\)( \{\s*let \(title, want\) = if matches!\(act, ribbon::Act::AddPicture\))',
        # Source view › Add File
        r'if cfg!\(target_os = "android"\)(\s*&& let Some\(dir\) = self\.editor\.as_ref\(\)\.map\(\|ed\| ed\.dir\.clone\(\)\)\s*\{\s*self\.browse\(crate::tl_id!\("ui\.add_file_to_this_page"\))',
    ]
    patched = 0
    for anchor in anchors:
        s, n = re.subn(anchor, "if false " + marker + r"\1", s, count=1)
        patched += n
    if patched:
        p.write_text(s, encoding="utf-8")
        print(f"app.rs: {patched} picker command(s) routed to the SAF picker (#271)")
    elif marker in s:
        print("app.rs: picker commands already routed to the SAF picker")
    else:
        print("app.rs: no Android browse branch found for Insert › Picture/File; left as is")
PY

mkdir -p "$DEST"
cp -a "$ADAPTER/." "$DEST/"
rm -f "$DEST/prepare.sh" "$DEST/README.md"
cp -f "$ROOT/templates/android/system_fonts.rs" "$DEST/src/system_fonts.rs"
cp -f "$ROOT/templates/android/mobile_text_bar.rs" "$DEST/src/mobile_text_bar.rs"
cp -f "$ROOT/templates/android/touch_gestures.rs" "$DEST/src/touch_gestures.rs"
[[ -f "$ADAPTER/src/mcp_http.rs" ]] || cp -f "$ROOT/templates/android/mcp_http.rs" "$DEST/src/mcp_http.rs"

python3 "$ROOT/lib/app_icons.py" --src "$SRC_ABS" --app "$APP" --dest "$DEST/res" || true
printf 'Generated by artcraft-android-builder; custom adapter sourced from adapters/notecraft.\n' > "$DEST/.artcraft-android-builder-generated"

python3 - "$DEST/Cargo.toml" "$ROOT" "$APP" <<'PY'
from pathlib import Path
import sys, tomllib
path, root, app = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
sys.path.insert(0, str(root / "lib"))
import file_associations
file_associations.patch_cargo_toml(path, app)
tomllib.loads(path.read_text())
PY
echo "Installed NoteCraft adapter in $DEST"

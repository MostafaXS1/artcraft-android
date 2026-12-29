#!/usr/bin/env bash
# ArtCraft Android adapter for MailCraft (https://github.com/UCSLabs/mailcraft).
#
# MailCraft is a modular workspace whose desktop GUI is `apps/mailcraft` (main.rs). The adapter
# compiles that crate as a library too, adds `src/android_entry.rs` (the eframe creator of main()
# without desktop-only pieces) and builds the Android shell in `apps/mailcraft-android-rs`, which
# links the real UI and provides app-private storage, Android logging, system fonts and the
# Storage Access Framework bridge behind MailCraft's file dialogs.
set -Eeuo pipefail
APP="${1:-mailcraft}"
TITLE="${2:-MailCraft}"
SRC="${3:-source/mailcraft}"
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
if [[ "$SRC" = /* ]]; then
    SRC_ABS="$SRC"
else
    SRC_ABS="$ROOT/$SRC"
fi
ADAPTER="$ROOT/adapters/mailcraft"
DEST="$SRC_ABS/apps/mailcraft-android-rs"
PKG="com.artcraft.mailcraft"
CLS="MailCraftActivity"

# 0. MailCraft pins crates.io egui/eframe 0.37.0, whose eframe calls the 5-argument
#    `process_viewport_commands` and has no `clipboard_image`, so it cannot compile against the
#    builder's storytold-fork egui-winit. Patch the egui stack to the same fork revision that
#    every other builder app uses; build-common.sh then redirects egui-winit/egui-wgpu to its
#    vendored copies (the same workaround as adapters/coiman-tablet/prepare.sh).
python3 - "$SRC_ABS/Cargo.toml" <<'PY'
from pathlib import Path
import re, sys, tomllib

p = Path(sys.argv[1])
s = p.read_text()
header = "[patch.crates-io]"
if header not in s:
    raise SystemExit("MailCraft's workspace Cargo.toml has no [patch.crates-io]")
egui_rev = "6d518fc799681571963842f95b55a6b68431b15a"
for crate in ("egui", "eframe", "epaint", "ecolor", "emath"):
    patch_line = f'{crate} = {{ git = "https://github.com/storytold/egui.git", rev = "{egui_rev}" }}'
    # Drop only earlier entries inside [patch.crates-io]; the workspace.dependencies
    # requirements must stay (members say `egui = { workspace = true }`).
    m = re.search(r"(?m)^\[patch\.crates-io\]\s*$", s)
    if m:
        tail = s[m.end():]
        nxt = re.search(r"(?m)^\[", tail)
        sec = tail[: nxt.start()] if nxt else tail
        rest = tail[nxt.start():] if nxt else ""
        sec = re.sub(rf"^\s*{re.escape(crate)}\s*=.*\n", "", sec, flags=re.M)
        s = s[: m.end()] + sec + rest
    s = s.replace(header, header + "\n" + patch_line, 1)
tomllib.loads(s)
p.write_text(s)
print("workspace: patched the egui/eframe stack to the storytold fork")
PY

# 1. eframe on Android's native-activity backend: drop the desktop-only backends.
sed -i 's/"accesskit", "wayland", "x11", //' "$SRC_ABS/apps/mailcraft/Cargo.toml" || true

# 2. The upstream GUI crate gets a [lib] target (main.rs stays the desktop binary) and an
#    Android-only android-activity dependency for the entry point.
python3 - "$SRC_ABS/apps/mailcraft/Cargo.toml" <<'PY'
from pathlib import Path
import sys, tomllib
p = Path(sys.argv[1])
s = p.read_text()
if not s.lstrip().startswith("[package]"):
    raise SystemExit(f"unexpected manifest layout: {p}")
if "\n[lib]" not in s:
    s = s.replace("[dependencies]", '[lib]\nname = "mailcraft"\npath = "src/lib.rs"\ncrate-type = ["rlib"]\n\n[dependencies]', 1)
if "android-activity" not in s:
    s = s.rstrip() + '\n\n[target.\'cfg(target_os = "android")\'.dependencies]\nandroid-activity = { version = "0.6", default-features = false, features = ["native-activity"] }\n'
tomllib.loads(s)
p.write_text(s)
PY

# 3. Build `apps/mailcraft/src/lib.rs` from main.rs (identical code + the Android entry module).
python3 - "$SRC_ABS/apps/mailcraft/src/main.rs" "$SRC_ABS/apps/mailcraft/src/lib.rs" <<'PY'
from pathlib import Path
import sys
main = Path(sys.argv[1]).read_text()
extra = '''

// ---- ArtCraft Android builder: library entry for the Android shell ----
#[cfg(target_os = "android")]
mod touch_gestures;

#[cfg(target_os = "android")]
mod mobile_text_bar;

#[cfg(target_os = "android")]
mod android_entry;

#[cfg(target_os = "android")]
pub use android_entry::{android_main, push_incoming};
'''
Path(sys.argv[2]).write_text(main + extra)
PY
cp -f "$ADAPTER/src/android_entry.rs" "$SRC_ABS/apps/mailcraft/src/android_entry.rs"
cp -f "$ROOT/templates/android/touch_gestures.rs" "$SRC_ABS/apps/mailcraft/src/touch_gestures.rs"
cp -f "$ROOT/templates/android/mobile_text_bar.rs" "$SRC_ABS/apps/mailcraft/src/mobile_text_bar.rs"

# 3a. Hook the Android-only pieces into the upstream window: Back as Escape and two-finger
#     touch scrolling/zooming in raw_input_hook; Back-to-close after the UI pass; documents
#     handed over by Android intents on the logic pass.
python3 - "$SRC_ABS/apps/mailcraft/src/lib.rs" <<'PY'
from pathlib import Path
import sys
path = Path(sys.argv[1])
s = path.read_text()
back_hook = """        // ArtCraft Android: Back as Escape and two-finger touch scrolling/zooming.
        #[cfg(target_os = "android")]
        {
            android_entry::raw_input_hook(raw);
            touch_gestures::process_raw_input(ctx, raw);
            mobile_text_bar::process_raw_input(ctx, raw);
        }
"""
after_ui = """        // ArtCraft Android: Back that the UI did not consume closes the window.
        #[cfg(target_os = "android")]
        {
            mobile_text_bar::show_text_bar(ui.ctx());
            android_entry::after_ui(ui.ctx());
        }
"""
incoming = """        // ArtCraft Android: documents opened from other apps' intents.
        #[cfg(target_os = "android")]
        android_entry::drain_incoming(&mut self.0);
"""
for anchor, marker, insert, before in (
    ("        self.0.raw_input_hook(raw);\n", "android_entry::raw_input_hook(raw);", back_hook, True),
    ("        self.0.ui(ui);\n", "android_entry::after_ui(ui.ctx());", after_ui, False),
    ("        self.0.logic(ctx);\n", "android_entry::drain_incoming(&mut self.0);", incoming, False),
):
    if marker in s:
        continue
    if s.count(anchor) != 1:
        raise SystemExit(f"MailCraft lib.rs: hook anchor not unique or missing: {anchor!r}")
    s = s.replace(anchor, insert + anchor if before else anchor + insert, 1)
path.write_text(s)
PY

# 3b. The storytold egui fork's IMEOutput carries owner/context_generation fields that
#     crates.io egui 0.37.0 does not; MailCraft's table-cell editor builds the older literal.
python3 - "$SRC_ABS/crates/ui-egui/src/compose/editor.rs" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
s = p.read_text()
old = """            o.ime = Some(egui::output::IMEOutput {
                purpose: egui::IMEPurpose::Normal,
                rect: to_global * rect,
                cursor_rect: to_global * caret,
                should_interrupt_composition: came_back,
            });"""
new = """            let mut ime = egui::output::IMEOutput::new(
                ui.scope_id(),
                1,
                egui::IMEPurpose::Normal,
                to_global * rect,
                to_global * caret,
            );
            ime.should_interrupt_composition = came_back;
            o.ime = Some(ime);"""
if old in s:
    s = s.replace(old, new, 1)
elif "IMEOutput::new(" not in s:
    raise SystemExit("MailCraft editor.rs: IMEOutput constructor shape not recognised")
p.write_text(s)
PY

# 4. Copy the Android shell crate into the workspace.
mkdir -p "$DEST"
cp -a "$ADAPTER/." "$DEST/"
rm -f "$DEST/prepare.sh" "$DEST/README.md" "$DEST/src/android_entry.rs"

# The shared SAF bridge template is wrapped in `mod saf { ... }` because generated launchers
# inline it into their lib.rs; this adapter includes it as a module file, so unwrap it.
python3 - "$ROOT/templates/android/saf_bridge.rs" "$DEST/src/saf.rs" <<'PY'
from pathlib import Path
import sys
lines = Path(sys.argv[1]).read_text().splitlines()
start = next((i for i, line in enumerate(lines) if line.strip() == "mod saf {"), None)
if start is None:
    raise SystemExit("saf_bridge.rs has no `mod saf {` wrapper")
if lines[-1].strip() != "}":
    raise SystemExit("saf_bridge.rs no longer ends with `}`")
body = lines[start + 1 : -1]
out = lines[:start] + [line[4:] if line.startswith("    ") else line for line in body]
Path(sys.argv[2]).write_text("\n".join(out) + "\n")
PY
cp -f "$ROOT/templates/android/system_fonts.rs" "$DEST/src/system_fonts.rs"

# 5. Java Activity (shared SAF template instantiated for this package).
mkdir -p "$DEST/java/com/artcraft/mailcraft"
python3 - "$ROOT/templates/android/SafActivity.java" "$DEST/java/com/artcraft/mailcraft/$CLS.java" <<'PY'
from pathlib import Path
import sys
src = Path(sys.argv[1]).read_text()
dst = (
    src.replace("__PACKAGE__", "com.artcraft.mailcraft")
    .replace("__CLASS__", "MailCraftActivity")
    .replace("__TAG__", "MailCraftActivity")
)
guard = "super.onCreate(savedInstanceState);"
if dst.count(guard) != 1:
    raise SystemExit("MailCraftActivity.java: onCreate super call not found")
Path(sys.argv[2]).write_text(dst)
PY

# 6. Launcher icons (MailCraft ships its own artwork under assets/app-icon).
python3 "$ROOT/lib/app_icons.py" --src "$SRC_ABS" --app "$APP" --dest "$DEST/res" || true

# 7. Intent filters / file associations.
python3 - "$DEST/Cargo.toml" "$ROOT" "$APP" <<'PY'
from pathlib import Path
import sys, tomllib
path, root, app = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
sys.path.insert(0, str(root / "lib"))
import file_associations
file_associations.patch_cargo_toml(path, app)
tomllib.loads(path.read_text())
PY

printf 'Generated by artcraft-android-builder; custom adapter sourced from adapters/mailcraft.\n' > "$DEST/.artcraft-android-builder-generated"
echo "Installed MailCraft adapter in $DEST"

#!/usr/bin/env bash
set -Eeuo pipefail
APP="${1:-diacraft}"
TITLE="${2:-DiaCraft}"
SRC="${3:-source/diacraft}"
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
SRC_ABS="$ROOT/$SRC"
ADAPTER="$ROOT/adapters/diacraft"
DEST="$SRC_ABS/apps/$APP-android"

# DiaCraft pins the intergrado egui 0.37 fork whose epaint uses an external vello
# font stack. The builder's Android egui-winit/egui-wgpu copies are built against
# the storytold 0.37 fork, so point the patch entries at that fork and keep the
# Android native activity surface/IME bridges compatible. Also drop the Linux-only
# wayland/x11 features that diacraft-ui-egui requests unconditionally: the Android
# vendored winit has no Wayland backend.
python3 - "$SRC_ABS/Cargo.toml" "$SRC_ABS/crates/ui-egui/Cargo.toml" <<'PY'
from pathlib import Path
import re
import sys
import tomllib

root_toml = Path(sys.argv[1])
ui_toml = Path(sys.argv[2])
text = root_toml.read_text(encoding="utf-8")
storytold_rev = "6d518fc799681571963842f95b55a6b68431b15a"
crates = (
    "ecolor", "emath", "epaint", "epaint_default_fonts", "egui",
    "egui-winit", "egui-wgpu", "egui_glow", "egui_kittest", "eframe",
)
section = re.search(r'(?ms)^\[patch\.crates-io\]\s*\n(.*?)(?=^\[|\Z)', text)
if not section:
    raise SystemExit("DiaCraft Cargo.toml has no [patch.crates-io] section")
body = section.group(1)
for crate in crates:
    line = f'{crate} = {{ git = "https://github.com/storytold/egui.git", rev = "{storytold_rev}" }}'
    pattern = re.compile(rf'(?m)^{re.escape(crate)}\s*=\s*\{{[^}}]*\}}\s*$')
    if pattern.search(body):
        body = pattern.sub(lambda _m: line, body, count=1)
    else:
        body = body.rstrip("\n") + "\n" + line + "\n"
text = text[:section.start(1)] + body + text[section.end(1):]
tomllib.loads(text)
root_toml.write_text(text, encoding="utf-8")

ui_text = ui_toml.read_text(encoding="utf-8")
ui_text = re.sub(
    r'(?m)^eframe\s*=\s*\{\s*workspace\s*=\s*true\s*,\s*features\s*=\s*\[[^\]]*\]\s*\}\s*$',
    'eframe = { workspace = true }',
    ui_text,
    count=1,
)
tomllib.loads(ui_text)
ui_toml.write_text(ui_text, encoding="utf-8")
PY

# The storytold egui fork exposes the bundled faces as constants (the intergrado fork
# also wraps them in accessor functions), and lacks a few focus/accessibility/layer
# helpers that intergrado's DiaCraft branch added to egui. Keep the UI crate on the
# Android-supported fork with small source-compatible shims.
python3 - "$SRC_ABS" <<'PY'
from pathlib import Path
import re
import sys

src = Path(sys.argv[1])
for rel in ("crates/ui-egui/src/window/fonts.rs", "crates/fonts/src/db.rs"):
    path = src / rel
    if not path.is_file():
        continue
    text = path.read_text(encoding="utf-8")
    text = text.replace("epaint_default_fonts::hack_regular()", "epaint_default_fonts::HACK_REGULAR")
    text = text.replace("epaint_default_fonts::ubuntu_light()", "epaint_default_fonts::UBUNTU_LIGHT")
    path.write_text(text, encoding="utf-8")

ui = src / "crates" / "ui-egui" / "src"
compat = ui / "compat.rs"
compat.write_text(
    """//! Android builder compatibility shims for APIs carried only by the intergrado egui fork.

use egui::{Response, accesskit::Role};

pub(crate) trait DescribeForAccessibility {
    fn describe_for_accessibility(&self, text: &str);
}

impl DescribeForAccessibility for Response {
    fn describe_for_accessibility(&self, text: &str) {
        if self.ctx.has_accesskit_node(self.id) {
            self.ctx.accesskit_node_builder(self.id, |node| {
                if node.description().is_none() {
                    node.set_description(text);
                }
                if node.role() != Role::Label
                    && node.labelled_by().is_empty()
                    && node.label().is_none_or(str::is_empty)
                {
                    node.set_label(text);
                }
            });
        }
    }
}
""",
    encoding="utf-8",
)
lib_rs = ui / "lib.rs"
lib_text = lib_rs.read_text(encoding="utf-8")
if "mod compat;" not in lib_text:
    lib_rs.write_text(lib_text.rstrip() + "\nmod compat;\n", encoding="utf-8")

for rel in ("stencils/shapes_window.rs", "help/tips.rs"):
    path = ui / rel
    text = path.read_text(encoding="utf-8")
    import_line = "use crate::compat::DescribeForAccessibility as _;"
    if import_line not in text:
        anchor = "use crate::app::DiacraftApp;"
        if anchor in text:
            text = text.replace(anchor, anchor + "\n" + import_line, 1)
        else:
            text = import_line + "\n" + text
        path.write_text(text, encoding="utf-8")

over = ui / "help" / "over_dialog.rs"
over_text = over.read_text(encoding="utf-8")
old_layer_order = """        // Above the dialog on view, and above that the menus the dialog has open.
        let dialog = ctx.memory(|m| m.top_modal_layer());
        let mut order: Vec<LayerId> = dialog.into_iter().chain([layer()]).collect();
        if let Some(dialog) = dialog {
            order.extend(ctx.memory(|m| m.areas().child_layers(dialog).collect::<Vec<_>>()));
        }
        ctx.set_layer_order(&order);
"""
if old_layer_order in over_text:
    over_text = over_text.replace(
        old_layer_order,
        "        // This egui fork has no per-frame layer-order override; the Help pane is\n"
        "        // still drawn as a Foreground area above the dialog.\n",
        1,
    )
    over.write_text(over_text, encoding="utf-8")

view = ui / "help" / "search" / "view.rs"
view_text = view.read_text(encoding="utf-8")
view_text = view_text.replace(
    "ui.memory_mut(|m| m.request_focus_with_filter(id, filter()));",
    "ui.memory_mut(|m| m.request_focus(id));",
)
view_text = view_text.replace(
    "        ui.memory_mut(|m| m.set_focus_surrender(id, SurrenderFocusOn::Never));\n",
    "",
)
view_text = view_text.replace(", SurrenderFocusOn, TextEdit", ", TextEdit")
view.write_text(view_text, encoding="utf-8")

# Diacraft v0.3.1 moved to newer intergrado-egui APIs that the storytold 0.37 fork lacks:
# EventFilter-based focus, Key::NumpadAdd/NumpadEnter, TextEditState::preedit(),
# ViewportBuilder::with_owner and Context::try_show_viewport_immediate. Shim them so the
# Android build stays on the working 0.37 fork.
focus_re = re.compile(
    r"request_focus_with_filter\(([^,]+),\s*(?:KEEP|KEYS|own|SLIDER_KEYS|TITLE_KEYS|filter\(\))\)"
)
for rs in ui.rglob("*.rs"):
    text = rs.read_text(encoding="utf-8")
    patched = focus_re.sub(r"request_focus(\1)", text)
    if patched != text:
        rs.write_text(patched, encoding="utf-8")

text_keys = ui / "commands" / "shortcuts" / "text_keys.rs"
if text_keys.is_file():
    text = text_keys.read_text(encoding="utf-8")
    text = text.replace("        || physical == Some(Key::NumpadAdd)\n", "")
    zoom_start = text.find("pub(super) fn take_keypad_zoom(ctx: &Context) -> bool {")
    if zoom_start != -1:
        zoom_end = text.find("\n}\n", zoom_start)
        if zoom_end != -1:
            text = text[:zoom_start] + (
                "pub(super) fn take_keypad_zoom(_ctx: &Context) -> bool {\n"
                "    // The storytold egui fork has no Key::NumpadAdd; keypad zoom stripping is a no-op.\n"
                "    false\n"
                "}\n"
            ) + text[zoom_end + 3:]
    text_keys.write_text(text, encoding="utf-8")

card_enter = ui / "dialogs" / "ask" / "card_enter.rs"
if card_enter.is_file():
    text = card_enter.read_text(encoding="utf-8")
    text = text.replace("matches!(key, Key::Enter | Key::NumpadEnter)", "matches!(key, Key::Enter)")
    card_enter.write_text(text, encoding="utf-8")

corrections = ui / "edit" / "typing" / "text" / "corrections.rs"
if corrections.is_file():
    text = corrections.read_text(encoding="utf-8")
    text = text.replace("boxed.preedit().is_none()", "true")
    corrections.write_text(text, encoding="utf-8")

frame = ui / "window" / "inner_window" / "outside" / "frame.rs"
if frame.is_file():
    text = frame.read_text(encoding="utf-8")
    start = text.find("        let shown = ctx.try_show_viewport_immediate(")
    if start != -1:
        end_marker = "\n        });\n"
        end = text.find(end_marker, start)
        if end != -1:
            text = text[:start] + (
                "        // The storytold egui fork lacks try_show_viewport_immediate(); on Android,\n"
                "        // keep outside panes inside the main window instead of opening an OS window.\n"
                "        let shown: Option<()> = None;\n"
            ) + text[end + len(end_marker):]
    text = text.replace("        .with_owner(ViewportId::ROOT)\n", "")
    frame.write_text(text, encoding="utf-8")
PY

# The workspace wildcard `apps/*` already includes apps/diacraft-android. Make sure
# the adapter is not accidentally left out if upstream switches to an explicit list.
python3 - "$SRC_ABS/Cargo.toml" "$APP" <<'PY'
from pathlib import Path
import re
import sys
import tomllib

path, app = Path(sys.argv[1]), sys.argv[2]
text = path.read_text(encoding="utf-8")
m = re.search(r'(?ms)^members\s*=\s*\[(.*?)\]', text)
if m:
    inner = m.group(1)
    if f'"apps/{app}-android"' not in inner and not re.search(r'"apps/\*"', inner):
        new_inner = inner.rstrip()
        if not new_inner.endswith(','):
            new_inner += ','
        new_inner += f' "apps/{app}-android"'
        text = text[:m.start(1)] + new_inner + text[m.end(1):]
        tomllib.loads(text)
        path.write_text(text, encoding="utf-8")
PY

mkdir -p "$DEST"
rm -rf "$DEST"
mkdir -p "$DEST"
cp -a "$ADAPTER/." "$DEST/"
rm -f "$DEST/prepare.sh" "$DEST/README.md"
cp -f "$ROOT/templates/android/system_fonts.rs" "$DEST/src/system_fonts.rs"
cp -f "$ROOT/templates/android/mobile_text_bar.rs" "$DEST/src/mobile_text_bar.rs"
cp -f "$ROOT/templates/android/gpu_fallback.rs" "$DEST/src/gpu_fallback.rs"

python3 "$ROOT/lib/app_icons.py" --src "$SRC_ABS" --app "$APP" --dest "$DEST/res" || true
printf 'Generated by artcraft-android-builder; custom adapter sourced from adapters/diacraft.\n' > "$DEST/.artcraft-android-builder-generated"

python3 - "$DEST/Cargo.toml" "$ROOT" "$APP" <<'PY'
from pathlib import Path
import sys, tomllib
path, root, app = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
sys.path.insert(0, str(root / "lib"))
import file_associations
file_associations.patch_cargo_toml(path, app)
tomllib.loads(path.read_text())
PY
echo "Installed DiaCraft adapter in $DEST"

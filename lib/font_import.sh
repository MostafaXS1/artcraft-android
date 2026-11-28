#!/usr/bin/env bash
# Android font import — the app-side patches.
#
# Adds `Add Font File…` and `Add Font Folder…` to the bottom of the File menu of the creative
# apps, and routes the two commands to the platform file picker (see
# templates/android/font_import.rs for the shared module and templates/android/SafActivity.java
# / per-app Activity Java files for the picker).
#
# The upstream app crates are never edited by hand: this script copies the shared module into
# `crates/ui-egui/src/` (or `apps/tracedraw/src/` for TraceDraw), appends the app's own `register`
# (so an imported face is usable for real text, not only listed), inserts the two menu rows, and
# calls the module from the Android shell. Every edit is guarded and idempotent, so it no-ops
# once upstream grows the same commands and is re-applied on a fresh checkout.
#
# To test WITHOUT the patches, comment out the call to this script in lib/build-common.sh.
#
# Usage: font_import.sh <source-dir> <app> <title>
set -euo pipefail

SRC="${1:?source dir}"
APP="${2:?app}"
TITLE="${3:?title}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

python3 - "$ROOT" "$SRC" "$APP" "$TITLE" <<'PY'
from pathlib import Path
import sys

root, src, app, title = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]

MODULE = root / "templates" / "android" / "font_import.rs"

# The fallback `register` the shared module ships with; each app replaces it with its own text
# engine call so an imported font is usable for real text.
FALLBACK = '''pub fn register(bytes: Vec<u8>) -> Result<usize, String> {
    let _ = bytes;
    Err("Font import is not wired for this app".into())
}'''


def apply_candidates(rel: str, candidates: list[tuple[str, str]], before: bool) -> str:
    path = src / rel
    try:
        text = path.read_text()
    except OSError:
        return "missing"
    if any(block.strip() in text for _, block in candidates):
        return "already"
    for anchor, block in candidates:
        if text.count(anchor) == 1:
            replacement = (block + anchor) if before else (anchor + block)
            path.write_text(text.replace(anchor, replacement, 1))
            return "applied"
    return "missing"


def insert_before(rel: str, anchor: str, block: str) -> str:
    return apply_candidates(rel, [(anchor, block)], before=True)


def insert_after(rel: str, anchor: str, block: str) -> str:
    return apply_candidates(rel, [(anchor, block)], before=False)


def copy_module(ui_dir: str, register: str) -> str:
    """Copy the shared module into the app's UI crate and append its `register`."""
    ui = src / ui_dir
    if not ui.is_dir():
        return "missing"
    text = MODULE.read_text()
    if FALLBACK not in text:
        raise SystemExit("templates/android/font_import.rs changed; update lib/font_import.sh")
    mod_path = ui / "font_import.rs"
    new_mod = text.replace(FALLBACK, register, 1)
    status = "already" if mod_path.is_file() and mod_path.read_text() == new_mod else "applied"
    mod_path.write_text(new_mod)
    lib_rs = ui / "lib.rs"
    if lib_rs.is_file():
        lib_text = lib_rs.read_text()
        if "pub mod font_import;" not in lib_text:
            lib_rs.write_text(lib_text + "\npub mod font_import;\n")
            status = "applied"
    return status


def wire_shell(
    rel: str,
    crate: str,
    open_file: str,
    open_folder: str,
    poll: str,
    restore_dir: str,
) -> str:
    """Call the module from the Android shell's `ui` (restore, user-dir sync, pump picker, show)."""
    anchor = "system_fonts::install_system_fonts(ui.ctx());"
    block = (
        f"\n        {crate}::font_import::restore_from(|| {restore_dir});\n"
        f"        {crate}::font_import::sync_user_dirs(system_fonts::user_font_revision(), system_fonts::user_font_dirs());\n"
        f"        {crate}::font_import::pump(\n"
        f"            |kind, font_id| match kind {{\n"
        f"                {crate}::font_import::Kind::File => {open_file},\n"
        f"                {crate}::font_import::Kind::Folder => {open_folder},\n"
        f"            }},\n"
        f"            || {poll},\n"
        f"        );\n"
        f"        {crate}::font_import::show(ui.ctx());\n"
    )
    return insert_after(rel, anchor, block)


changed = []
missing = []


def require(what: str, status: str, rel: str = "") -> None:
    if status == "applied":
        changed.append(what)
    elif status == "missing":
        missing.append(f"{what} ({rel})" if rel else what)


# --- PhotoCraft ---------------------------------------------------------------------------
if app == "photocraft":
    ui = "crates/ui-egui/src"
    require("module", copy_module(ui, '''pub fn register(bytes: Vec<u8>) -> Result<usize, String> {
    let mut engine = photocraft_text::shared()
        .lock()
        .map_err(|error| format!("Font engine lock failed: {error}"))?;
    Ok(engine.fonts.register_font_data(bytes).len())
}'''), f"{ui}/font_import.rs")
    photocraft_row_block = (
        "    // Android: the builder's font import, at the bottom of the File menu (above Exit).\n"
        "    {\n"
        "        let at = rows\n"
        "            .iter()\n"
        "            .position(|row| row.command.id == \"file.exit\")\n"
        "            .unwrap_or_else(|| {\n"
        "                rows.iter()\n"
        "                    .rposition(|row| row.path.first().map(String::as_str) == Some(\"File\"))\n"
        "                    .map_or(rows.len(), |p| p + 1)\n"
        "            });\n"
        "        rows.insert(at, Row::new(&[\"File\"], crate::font_import::FILE_ID, \"Add Font File…\").enabled(true));\n"
        "        rows.insert(at + 1, Row::new(&[\"File\"], crate::font_import::FOLDER_ID, \"Add Font Folder…\").enabled(true));\n"
        "        rows.insert(at + 2, Row::separator(&[\"File\"]));\n"
        "    }\n"
    )
    photocraft_item_block = (
        "    // Android: the builder's font import, at the bottom of the File menu (above Exit).\n"
        "    {\n"
        "        let at = items\n"
        "            .iter()\n"
        "            .position(|item| item.id == \"file.exit\")\n"
        "            .unwrap_or_else(|| {\n"
        "                items.iter()\n"
        "                    .rposition(|item| item.path.first().map(String::as_str) == Some(\"File\"))\n"
        "                    .map_or(items.len(), |p| p + 1)\n"
        "            });\n"
        "        let file_path = vec![\"File\".to_string()];\n"
        "        items.insert(at, MenuItem { id: crate::font_import::FILE_ID.into(), label: \"Add Font File…\".into(), path: file_path.clone(), shortcut: None, enabled: true, checked: None, color: None });\n"
        "        items.insert(at + 1, MenuItem { id: crate::font_import::FOLDER_ID.into(), label: \"Add Font Folder…\".into(), path: file_path.clone(), shortcut: None, enabled: true, checked: None, color: None });\n"
        "        items.insert(at + 2, MenuItem { id: \"---\".into(), label: \"---\".into(), path: file_path, shortcut: None, enabled: false, checked: None, color: None });\n"
        "    }\n"
    )
    require("rows", apply_candidates(
        f"{ui}/menus/items.rs",
        [
            ("    crate::plugin_ui::rows(app, &mut rows);", photocraft_row_block),
            ("    crate::plugin_ui::insert_menu_items(app, &mut items);", photocraft_item_block),
        ],
        before=True,
    ), f"{ui}/menus/items.rs")
    require("live", insert_after(
        f"{ui}/menus/items.rs",
        "pub fn is_live(id: &str) -> bool {",
        "\n    if crate::font_import::is_font_command(id) {\n        return true;\n    }\n",
    ), f"{ui}/menus/items.rs")
    require("enabled", insert_after(
        f"{ui}/menus/state.rs",
        "pub fn is_enabled(app: &PhotocraftApp, id: &str) -> bool {",
        "\n    if crate::font_import::is_font_command(id) {\n        return true;\n    }\n",
    ), f"{ui}/menus/state.rs")
    require("invoke", insert_after(
        f"{ui}/menus/invoke.rs",
        "    if crate::discard_ui::intercept(app, id, &params) {\n        return Ok(Value::Null);\n    }",
        "\n    if let Some(kind) = crate::font_import::kind_of(id) {\n"
        "        crate::font_import::request(kind);\n"
        "        return Ok(Value::Null);\n"
        "    }",
    ), f"{ui}/menus/invoke.rs")
    require("shell", wire_shell(
        "apps/photocraft-android/src/lib.rs",
        "photocraft_ui_egui",
        "self.bridge.request_font_files(font_id, true)",
        "self.bridge.request_font_folder(font_id)",
        "self.bridge.poll_fonts()",
        "self.bridge.files_dir().ok().map(|d| d.join(\"custom-fonts\"))",
    ), "apps/photocraft-android/src/lib.rs")

# --- VectorCraft --------------------------------------------------------------------------
elif app == "vectorcraft":
    ui = "crates/ui-egui/src"
    require("module", copy_module(ui, '''pub fn register(bytes: Vec<u8>) -> Result<usize, String> {
    Ok(vectorcraft_text::FontDb::global().add_font(bytes))
}'''), f"{ui}/font_import.rs")
    vectorcraft_row_block = (
        '                c("Add Font File…", crate::font_import::FILE_ID),\n'
        '                c("Add Font Folder…", crate::font_import::FOLDER_ID),\n'
        '                Sep,\n'
    )
    require("rows", apply_candidates(
        f"{ui}/menus/tree.rs",
        [
            ('                c("Exit", "app.quit").role(ItemRole::Quit),', vectorcraft_row_block),
            ('                c("Exit", "app.quit"),', vectorcraft_row_block),
        ],
        before=True,
    ), f"{ui}/menus/tree.rs")
    require("enabled", insert_after(
        f"{ui}/menus/state.rs",
        "pub fn enabled(app: &VectorcraftApp, id: &str) -> bool {",
        "\n    if crate::font_import::is_font_command(id) {\n        return true;\n    }\n",
    ), f"{ui}/menus/state.rs")
    require("invoke", insert_after(
        f"{ui}/menus/invoke.rs",
        "pub fn invoke(app: &mut VectorcraftApp, id: &str, p: Value) {",
        "\n    if let Some(kind) = crate::font_import::kind_of(id) {\n"
        "        crate::font_import::request(kind);\n"
        "        return;\n"
        "    }\n",
    ), f"{ui}/menus/invoke.rs")
    require("shell", wire_shell(
        "apps/vectorcraft-android/src/lib.rs",
        "vectorcraft_ui_egui",
        "self.bridge.request_font_files(font_id, true)",
        "self.bridge.request_font_folder(font_id)",
        "self.bridge.poll_fonts()",
        'self.bridge.files_dir().ok().map(|d| std::path::PathBuf::from(d).join("custom-fonts"))',
    ), "apps/vectorcraft-android/src/lib.rs")

# --- DesignCraft (builder-generated launcher) ---------------------------------------------
elif app == "designcraft":
    ui = "crates/ui-egui/src"
    require("module", copy_module(ui, '''pub fn register(bytes: Vec<u8>) -> Result<usize, String> {
    Ok(designcraft_fonts::FontDb::global().add_font(bytes))
}'''), f"{ui}/font_import.rs")
    require("rows", insert_before(
        f"{ui}/menus/tables.rs",
        '            "ui:app.quit",',
        '            "ui:artcraft.fontFile",\n'
        '            "ui:artcraft.fontFolder",\n'
        '            "-",\n',
    ), f"{ui}/menus/tables.rs")
    require("labels", insert_before(
        f"{ui}/menus/ui_commands.rs",
        '    ("app.quit",',
        '    ("artcraft.fontFile", "Add Font File…", None, "{}"),\n'
        '    ("artcraft.fontFolder", "Add Font Folder…", None, "{}"),\n',
    ), f"{ui}/menus/ui_commands.rs")
    require("enabled", insert_after(
        f"{ui}/menus/state.rs",
        "pub fn menu_enabled(app: &DesignApp, id: &str) -> bool {",
        "\n    if crate::font_import::is_font_command(id) {\n        return true;\n    }\n",
    ), f"{ui}/menus/state.rs")
    require("invoke", insert_after(
        f"{ui}/menus/invoke.rs",
        "pub fn activate(app: &mut DesignApp, id: &str, params: &Value) {",
        "\n    if let Some(kind) = crate::font_import::kind_of(id) {\n"
        "        crate::font_import::request(kind);\n"
        "        return;\n"
        "    }\n",
    ), f"{ui}/menus/invoke.rs")
    require("shell", wire_shell(
        "apps/designcraft-android/src/lib.rs",
        "designcraft_ui_egui",
        "self.saf_bridge.request_font_files(font_id, true)",
        "self.saf_bridge.request_font_folder(font_id)",
        "self.saf_bridge.poll_fonts()",
        'self.saf_bridge.files_dir().ok().map(|d| d.join("custom-fonts"))',
    ), "apps/designcraft-android/src/lib.rs")

# --- TraceDraw (adapter calling tracedraw::android::android_main) -------------------------
elif app == "tracedraw":
    ui = "apps/tracedraw/src"
    require("text_api", insert_before(
        "crates/text/src/lib.rs",
        "    pub fn add_document_fonts(&self, fonts: &[DocumentFont]) -> Vec<String> {",
        "    /// Register a user font file (TTF/OTF/TTC/OTC bytes) at runtime and notify views.\n"
        "    pub fn add_user_font_bytes(&self, data: Vec<u8>) -> usize {\n"
        "        let source = fontdb::Source::Binary(Arc::new(data));\n"
        "        let loaded = {\n"
        "            let mut db = self.db.write().unwrap_or_else(|e| e.into_inner());\n"
        "            db.load_font_source(source)\n"
        "        };\n"
        "        if loaded.is_empty() {\n"
        "            return 0;\n"
        "        }\n"
        "        let mut added_names = Vec::new();\n"
        "        {\n"
        "            let db = self.db();\n"
        "            for id in &loaded {\n"
        "                if let Some(face) = db.face(*id) {\n"
        "                    for (name, _) in &face.families {\n"
        "                        added_names.push(name.clone());\n"
        "                    }\n"
        "                }\n"
        "            }\n"
        "        }\n"
        "        added_names.extend(self.register_legacy(&loaded));\n"
        "        added_names.sort();\n"
        "        added_names.dedup();\n"
        "        if !added_names.is_empty() {\n"
        "            let mut families = self.families.write().unwrap_or_else(|e| e.into_inner());\n"
        "            families.extend(added_names);\n"
        "            families.sort();\n"
        "            families.dedup();\n"
        "        }\n"
        "        self.fonts_changed();\n"
        "        loaded.len()\n"
        "    }\n\n",
    ), "crates/text/src/lib.rs")
    require("module", copy_module(ui, '''pub fn register(bytes: Vec<u8>) -> Result<usize, String> {
    Ok(tracedraw_text::fonts().add_user_font_bytes(bytes))
}'''), f"{ui}/font_import.rs")
    require("rows", insert_before(
        f"{ui}/ui/menus.rs",
        '    if item(ui, "menu.file.exit", "Alt+F4", true) {',
        '    #[cfg(target_os = "android")]\n'
        '    {\n'
        '        if item_text(ui, "Add Font File…", "", true, None, crate::font_import::FILE_ID) {\n'
        '            crate::font_import::request(crate::font_import::Kind::File);\n'
        '        }\n'
        '        if item_text(ui, "Add Font Folder…", "", true, None, crate::font_import::FOLDER_ID) {\n'
        '            crate::font_import::request(crate::font_import::Kind::Folder);\n'
        '        }\n'
        '        sep(ui);\n'
        '    }\n',
    ), f"{ui}/ui/menus.rs")
    # Append fonts_jni module at the end of apps/tracedraw/src/android.rs cleanly.
    android_rs = src / f"{ui}/android.rs"
    if not android_rs.is_file():
        missing.append(f"jni ({ui}/android.rs)")
    else:
        atext = android_rs.read_text()
        if "pub(crate) mod fonts_jni" not in atext:
            android_rs.write_text(atext + '''
pub(crate) mod fonts_jni {
    use super::*;
    use jni::objects::JString;
    use jni::{jni_sig, jni_str, JValue};

    pub fn request_files(id: u64, multiple: bool) -> Result<(), String> {
        with_activity("font files picker", |env, activity| {
            env.call_method(
                activity,
                jni_str!("tdRequestFontFiles"),
                jni_sig!("(JZ)V"),
                &[JValue::Long(id as i64), JValue::Bool(multiple)],
            )?;
            Ok(())
        })
        .ok_or_else(|| "Activity unavailable".to_string())
    }

    pub fn request_folder(id: u64) -> Result<(), String> {
        with_activity("font folder picker", |env, activity| {
            env.call_method(
                activity,
                jni_str!("tdRequestFontFolder"),
                jni_sig!("(J)V"),
                &[JValue::Long(id as i64)],
            )?;
            Ok(())
        })
        .ok_or_else(|| "Activity unavailable".to_string())
    }

    pub fn poll() -> Result<Option<String>, String> {
        Ok(with_activity("poll font import", |env, activity| {
            let value = env
                .call_method(
                    activity,
                    jni_str!("tdPollFonts"),
                    jni_sig!("()Ljava/lang/String;"),
                    &[],
                )?
                .l()?;
            let s: JString = env.cast_local::<JString>(value)?;
            Ok(string_of(env, &s))
        })
        .flatten())
    }

    pub fn files_dir() -> Option<String> {
        with_activity("font files dir", |env, activity| {
            let value = env
                .call_method(
                    activity,
                    jni_str!("tdFilesDir"),
                    jni_sig!("()Ljava/lang/String;"),
                    &[],
                )?
                .l()?;
            let s: JString = env.cast_local::<JString>(value)?;
            Ok(string_of(env, &s))
        })
        .flatten()
    }
}
''')
            changed.append("jni")
    require("shell", insert_before(
        f"{ui}/lib.rs",
        "        app.sync_fonts();",
        "        #[cfg(target_os = \"android\")]\n"
        "        {\n"
        "            crate::font_import::restore_from(|| {\n"
        "                android::fonts_jni::files_dir().map(|d| std::path::PathBuf::from(d).join(\"custom-fonts\"))\n"
        "            });\n"
        "            crate::font_import::poll_user_dirs(&[\"/storage/emulated/0/Fonts\", \"/sdcard/Fonts\"]);\n"
        "            crate::font_import::pump(\n"
        "                |kind, font_id| match kind {\n"
        "                    crate::font_import::Kind::File => android::fonts_jni::request_files(font_id, true),\n"
        "                    crate::font_import::Kind::Folder => android::fonts_jni::request_folder(font_id),\n"
        "                },\n"
        "                android::fonts_jni::poll,\n"
        "            );\n"
        "            crate::font_import::show(ui.ctx());\n"
        "        }\n",
    ), f"{ui}/lib.rs")

# --- FigCraft (builder-generated launcher) ------------------------------------------------
elif app == "figcraft":
    ui = "crates/ui-egui/src"
    require("module", copy_module(ui, '''pub fn register(bytes: Vec<u8>) -> Result<usize, String> {
    Ok(figcraft_text::load_font_bytes(bytes).len())
}'''), f"{ui}/font_import.rs")
    require("rows", insert_after(
        "crates/engine/src/catalog.rs",
        '    m!("File", "Open recent", "file.openRecent"),',
        '\n    m!("File", SEP, ""),\n'
        '    m!("File", "Add Font File…", "artcraft.fontFile"),\n'
        '    m!("File", "Add Font Folder…", "artcraft.fontFolder"),',
    ), "crates/engine/src/catalog.rs")
    require("enabled", insert_after(
        f"{ui}/menus.rs",
        '    "file.placeImage",',
        '\n    "artcraft.fontFile",\n    "artcraft.fontFolder",',
    ), f"{ui}/menus.rs")
    require("invoke", insert_after(
        f"{ui}/menus.rs",
        "    if dev_mode_refuses(app, id) {\n        return;\n    }",
        "\n    if let Some(kind) = crate::font_import::kind_of(id) {\n"
        "        crate::font_import::request(kind);\n"
        "        return;\n"
        "    }",
    ), f"{ui}/menus.rs")
    require("shell", wire_shell(
        "apps/figcraft-android/src/lib.rs",
        "figcraft_ui_egui",
        "self.saf_bridge.request_font_files(font_id, true)",
        "self.saf_bridge.request_font_folder(font_id)",
        "self.saf_bridge.poll_fonts()",
        'self.saf_bridge.files_dir().ok().map(|d| d.join("custom-fonts"))',
    ), "apps/figcraft-android/src/lib.rs")

# --- EffectCraft (builder-generated launcher) ---------------------------------------------
elif app == "effectcraft":
    ui = "crates/ui-egui/src"
    require("module", copy_module(ui, '''pub fn register(bytes: Vec<u8>) -> Result<usize, String> {
    Ok(effectcraft_text::fonts::add_font_data(bytes).len())
}'''), f"{ui}/font_import.rs")
    require("rows", insert_before(
        "crates/engine/src/menus.rs",
        "  [!mac] ---\n  [!mac] Exit | app.quit",
        "  ---\n"
        "  Add Font File... | artcraft.fontFile\n"
        "  Add Font Folder... | artcraft.fontFolder\n",
    ), "crates/engine/src/menus.rs")
    require("enabled", insert_before(
        f"{ui}/menus/entries.rs",
        '    if e.command == "window.panel" {',
        "    if crate::font_import::is_font_command(&e.command) {\n        return true;\n    }\n",
    ), f"{ui}/menus/entries.rs")
    require("invoke", insert_after(
        f"{ui}/menus/invoke.rs",
        "    crate::control::check_script_render(app, id)?;",
        "\n    if let Some(kind) = crate::font_import::kind_of(id) {\n"
        "        crate::font_import::request(kind);\n"
        "        return Ok(Value::Null);\n"
        "    }",
    ), f"{ui}/menus/invoke.rs")
    require("shell", wire_shell(
        "apps/effectcraft-android/src/lib.rs",
        "effectcraft_ui_egui",
        "self.saf_bridge.request_font_files(font_id, true)",
        "self.saf_bridge.request_font_folder(font_id)",
        "self.saf_bridge.poll_fonts()",
        'self.saf_bridge.files_dir().ok().map(|d| d.join("custom-fonts"))',
    ), "apps/effectcraft-android/src/lib.rs")

else:
    print(f"  No font-import recipe for {app}; skipping.")
    sys.exit(0)

if missing:
    raise SystemExit(f"Font import ({title}): missing anchors for {', '.join(missing)}")

if changed:
    print(f"  Font import ({title}): patched {', '.join(changed)}")
else:
    print(f"  Font import ({title}): already in place.")
PY

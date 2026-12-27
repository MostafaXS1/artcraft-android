#!/usr/bin/env python3
"""Tests for lib/font_import.sh and the adapter/SAF font-import bridges."""

import re
import shutil
import subprocess  # nosec B404 - test harness runs trusted local tools, always with shell=False
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "lib" / "font_import.sh"
MODULE = ROOT / "templates" / "android" / "font_import.rs"

# The smallest tree each recipe needs: the UI crate the module goes into, the menu file the rows
# go into, and the staged Android shell the pump is wired into.
PHOTOCRAFT = {
    "crates/ui-egui/src/lib.rs": "pub mod app;\n",
    "crates/ui-egui/src/menus/items.rs": (
        "pub fn is_live(id: &str) -> bool {\n"
        "    false\n"
        "}\n"
        "pub fn base_rows() -> Vec<Row> {\n"
        "    let mut rows: Vec<Row> = Vec::new();\n"
        "    rows.push(Row::new(&[\"File\"], \"file.open\", \"Open…\"));\n"
        "    rows.push(Row::new(&[\"File\"], \"file.exit\", \"Exit\"));\n"
        "    crate::plugin_ui::rows(app, &mut rows);\n"
        "    rows\n"
        "}\n"
    ),
    "crates/ui-egui/src/menus/state.rs": (
        "pub fn is_enabled(app: &PhotocraftApp, id: &str) -> bool {\n"
        "    let _ = (app, id);\n"
        "    false\n"
        "}\n"
    ),
    "crates/ui-egui/src/menus/invoke.rs": (
        "pub fn invoke(app: &mut App, ctx: &egui::Context, id: &str, params: Value) -> Result<Value, String> {\n"
        "    if crate::discard_ui::intercept(app, id, &params) {\n"
        "        return Ok(Value::Null);\n"
        "    }\n"
        "    Ok(Value::Null)\n"
        "}\n"
    ),
    "apps/photocraft-android/src/lib.rs": (
        "impl eframe::App for Shell {\n"
        "    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {\n"
        "        system_fonts::install_system_fonts(ui.ctx());\n"
        "        self.inner.ui(ui, _frame);\n"
        "    }\n"
        "}\n"
    ),
}

PHOTOCRAFT_V023 = {
    **PHOTOCRAFT,
    "crates/ui-egui/src/menus/items.rs": (
        "pub fn is_live(id: &str) -> bool {\n"
        "    false\n"
        "}\n"
        "pub fn menu_items(app: &PhotocraftApp) -> Vec<MenuItem> {\n"
        "    let mut items: Vec<MenuItem> = Vec::new();\n"
        "    crate::plugin_ui::insert_menu_items(app, &mut items);\n"
        "    items\n"
        "}\n"
    ),
}

VECTORCRAFT = {
    "crates/ui-egui/src/lib.rs": "pub mod app;\n",
    "crates/ui-egui/src/menus/tree.rs": (
        "pub fn menu_tree() -> Vec<(&'static str, Vec<Node>)> {\n"
        "    vec![(\"File\", vec![\n"
        "                c(\"Print…\", \"file.print\"),\n"
        "                Sep,\n"
        "                c(\"Exit\", \"app.quit\").role(ItemRole::Quit),\n"
        "    ])]\n"
        "}\n"
    ),
    "crates/ui-egui/src/menus/state.rs": (
        "pub fn enabled(app: &VectorcraftApp, id: &str) -> bool {\n"
        "    why_off(app, id).is_none()\n"
        "}\n"
    ),
    "crates/ui-egui/src/menus/invoke.rs": (
        "pub fn invoke(app: &mut VectorcraftApp, id: &str, p: Value) {\n"
        "    let _ = p;\n"
        "}\n"
    ),
    "apps/vectorcraft-android/src/lib.rs": (
        "impl eframe::App for Shell {\n"
        "    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {\n"
        "        system_fonts::install_system_fonts(ui.ctx());\n"
        "        self.inner.ui(ui);\n"
        "    }\n"
        "}\n"
    ),
}

VECTORCRAFT_V024 = {
    **VECTORCRAFT,
    "crates/ui-egui/src/menus/tree.rs": (
        "pub fn menu_tree() -> Vec<(&'static str, Vec<Node>)> {\n"
        "    vec![(\"File\", vec![\n"
        "                c(\"Print…\", \"file.print\"),\n"
        "                Sep,\n"
        "                c(\"Exit\", \"app.quit\"),\n"
        "    ])]\n"
        "}\n"
    ),
}

DESIGNCRAFT = {
    "crates/ui-egui/src/lib.rs": "pub mod app;\n",
    "crates/ui-egui/src/menus/tables.rs": (
        "pub const MENUS: &[(&str, &[&str])] = &[\n"
        "    (\n"
        "        \"File\",\n"
        "        &[\n"
        "            \"cmd:file.info\",\n"
        "            \"-\",\n"
        "            \"ui:app.quit\",\n"
        "        ],\n"
        "    ),\n"
        "];\n"
    ),
    "crates/ui-egui/src/menus/ui_commands.rs": (
        "pub const UI_COMMANDS: &[(&str, &str, Option<&str>, &str)] = &[\n"
        "    (\"app.quit\", \"Quit DesignCraft\", Some(\"Cmd+Q\"), \"{}\"),\n"
        "];\n"
    ),
    "crates/ui-egui/src/menus/state.rs": (
        "pub fn menu_enabled(app: &DesignApp, id: &str) -> bool {\n"
        "    true\n"
        "}\n"
    ),
    "crates/ui-egui/src/menus/invoke.rs": (
        "pub fn activate(app: &mut DesignApp, id: &str, params: &Value) {\n"
        "    let _ = (app, id, params);\n"
        "}\n"
    ),
    "apps/designcraft-android/src/lib.rs": (
        "impl eframe::App for Shell {\n"
        "    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {\n"
        "        system_fonts::install_system_fonts(ui.ctx());\n"
        "        self.inner.ui(ui, _frame);\n"
        "    }\n"
        "}\n"
    ),
}

TRACEDRAW = {
    "crates/text/src/lib.rs": (
        "impl FontSystem {\n"
        "    pub fn add_document_fonts(&self, fonts: &[DocumentFont]) -> Vec<String> {\n"
        "        Vec::new()\n"
        "    }\n"
        "}\n"
    ),
    "apps/tracedraw/src/lib.rs": (
        "mod app;\n"
        "impl eframe::App for Shell {\n"
        "    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {\n"
        "        app.sync_fonts();\n"
        "    }\n"
        "}\n"
    ),
    "apps/tracedraw/src/ui/menus.rs": (
        "fn file_menu(app: &mut App, ui: &mut Ui) {\n"
        "    if item(ui, \"menu.file.exit\", \"Alt+F4\", true) {\n"
        "        app.request_exit();\n"
        "    }\n"
        "}\n"
    ),
    "apps/tracedraw/src/android.rs": "pub mod screen_insets {}\n",
}

FIGCRAFT = {
    "crates/ui-egui/src/lib.rs": "pub mod app;\n",
    "crates/engine/src/catalog.rs": (
        "pub static MENU: &[MenuItem] = &[\n"
        "    m!(\"File\", \"Open recent\", \"file.openRecent\"),\n"
        "];\n"
    ),
    "crates/ui-egui/src/menus.rs": (
        "pub const UI_COMMANDS: &[&str] = &[\n"
        "    \"file.placeImage\",\n"
        "];\n"
        "pub fn invoke(app: &mut FigApp, id: &str) {\n"
        "    if dev_mode_refuses(app, id) {\n"
        "        return;\n"
        "    }\n"
        "}\n"
    ),
    "apps/figcraft-android/src/lib.rs": (
        "impl eframe::App for Shell {\n"
        "    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {\n"
        "        system_fonts::install_system_fonts(ui.ctx());\n"
        "        self.inner.ui(ui, _frame);\n"
        "    }\n"
        "}\n"
    ),
}

EFFECTCRAFT = {
    "crates/ui-egui/src/lib.rs": "pub mod app;\n",
    "crates/engine/src/menus.rs": (
        "File\n"
        "  Open Project... | file.open\n"
        "  [!mac] ---\n"
        "  [!mac] Exit | app.quit\n"
    ),
    "crates/ui-egui/src/menus/entries.rs": (
        "pub(crate) fn entry_enabled(app: &EffectcraftApp, e: &MenuEntry) -> bool {\n"
        "    if e.command == \"window.panel\" {\n"
        "        return true;\n"
        "    }\n"
        "    app.session.is_enabled(&e.command)\n"
        "}\n"
    ),
    "crates/ui-egui/src/menus/invoke.rs": (
        "pub fn invoke(app: &mut EffectcraftApp, ctx: &egui::Context, id: &str, params: Value) -> Result<Value, String> {\n"
        "    crate::control::check_script_render(app, id)?;\n"
        "    Ok(Value::Null)\n"
        "}\n"
    ),
    "apps/effectcraft-android/src/lib.rs": (
        "impl eframe::App for Shell {\n"
        "    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {\n"
        "        system_fonts::install_system_fonts(ui.ctx());\n"
        "        self.inner.ui(ui, _frame);\n"
        "    }\n"
        "}\n"
    ),
}

CASES = [
    ("photocraft", "PhotoCraft", PHOTOCRAFT, "crates/ui-egui/src", "photocraft_text::shared()", "poll_fonts()"),
    ("photocraft", "PhotoCraft", PHOTOCRAFT_V023, "crates/ui-egui/src", "photocraft_text::shared()", "poll_fonts()"),
    ("vectorcraft", "VectorCraft", VECTORCRAFT, "crates/ui-egui/src", "vectorcraft_text::FontDb::global()", "poll_fonts()"),
    ("vectorcraft", "VectorCraft", VECTORCRAFT_V024, "crates/ui-egui/src", "vectorcraft_text::FontDb::global()", "poll_fonts()"),
    ("designcraft", "DesignCraft", DESIGNCRAFT, "crates/ui-egui/src", "designcraft_fonts::FontDb::global()", "self.saf_bridge.poll_fonts()"),
    ("tracedraw", "TraceDraw", TRACEDRAW, "apps/tracedraw/src", "tracedraw_text::fonts()", "android::fonts_jni::poll"),
    ("figcraft", "FigCraft", FIGCRAFT, "crates/ui-egui/src", "figcraft_text::load_font_bytes(", "self.saf_bridge.poll_fonts()"),
    ("effectcraft", "EffectCraft", EFFECTCRAFT, "crates/ui-egui/src", "effectcraft_text::fonts::add_font_data(", "self.saf_bridge.poll_fonts()"),
]


def run(src: Path, app: str, title: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [shutil.which("bash"), str(SCRIPT), str(src), app, title],
        capture_output=True,
        text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell


class TestFontImport(unittest.TestCase):
    def make_tree(self, files: dict) -> Path:
        tmp = Path(tempfile.mkdtemp())
        for rel, text in files.items():
            path = tmp / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        return tmp

    def test_every_recipe_patches_and_is_idempotent(self):
        for app, title, files, ui_dir, register, expected_poll in CASES:
            with self.subTest(app=app):
                src = self.make_tree(files)
                try:
                    first = run(src, app, title)
                    self.assertEqual(first.returncode, 0, first.stderr)
                    self.assertIn("patched", first.stdout)

                    module = (src / ui_dir / "font_import.rs").read_text()
                    self.assertIn(register, module)
                    self.assertNotIn("Font import is not wired for this app", module)
                    self.assertIn("pub mod font_import;", (src / ui_dir / "lib.rs").read_text())

                    shell_rel = "apps/tracedraw/src/lib.rs" if app == "tracedraw" else f"apps/{app}-android/src/lib.rs"
                    shell = (src / shell_rel).read_text()
                    self.assertIn("font_import::restore_from(", shell)
                    self.assertIn("font_import::pump(", shell)
                    self.assertIn("font_import::show(ui.ctx());", shell)
                    self.assertIn(expected_poll, shell)

                    menus = "".join(
                        (src / rel).read_text()
                        for rel in files
                        if "menu" in rel or "catalog.rs" in rel
                    )
                    self.assertTrue(
                        "artcraft.fontFile" in menus or "font_import::FILE_ID" in menus,
                        menus,
                    )
                    self.assertTrue(
                        "artcraft.fontFolder" in menus or "font_import::FOLDER_ID" in menus,
                        menus,
                    )
                    if app == "designcraft":
                        uic = (src / "crates/ui-egui/src/menus/ui_commands.rs").read_text()
                        self.assertIn('"artcraft.fontFile", "Add Font File…"', uic)
                        self.assertIn('"artcraft.fontFolder", "Add Font Folder…"', uic)

                    second = run(src, app, title)
                    self.assertEqual(second.returncode, 0, second.stderr)
                    self.assertIn("already in place.", second.stdout)
                finally:
                    shutil.rmtree(src, ignore_errors=True)

    def test_unknown_app_is_a_no_op(self):
        src = self.make_tree({"crates/ui-egui/src/lib.rs": "pub mod app;\n"})
        try:
            result = run(src, "notanapp", "Not An App")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("skipping", result.stdout)
            self.assertEqual((src / "crates/ui-egui/src/lib.rs").read_text(), "pub mod app;\n")
        finally:
            shutil.rmtree(src, ignore_errors=True)

    def test_module_declares_the_two_commands_and_a_bounded_scan(self):
        text = MODULE.read_text()
        self.assertIn('pub const FILE_ID: &str = "artcraft.fontFile";', text)
        self.assertIn('pub const FOLDER_ID: &str = "artcraft.fontFolder";', text)
        self.assertIn("pub fn is_font_command(id: &str) -> bool", text)
        self.assertIn("pub fn request(kind: Kind)", text)
        self.assertIn("pub fn restore(folder: &Path)", text)
        self.assertIn("pub fn restore_from(", text)
        self.assertIn("pub fn sync_user_dirs(", text)
        self.assertIn("pub fn poll_user_dirs(", text)
        self.assertIn("pub fn pump(", text)
        self.assertIn("pub fn show(ctx: &egui::Context)", text)
        self.assertIn("MAX_FILES", text)
        self.assertIn("MAX_FOLDERS", text)
        self.assertIn("MAX_BYTES", text)

        sys_fonts = (ROOT / "templates" / "android" / "system_fonts.rs").read_text()
        self.assertIn("pub fn user_font_revision() -> u64", sys_fonts)
        self.assertIn("pub fn user_font_dirs() -> &'static [&'static str]", sys_fonts)

        pc_lib = (ROOT / "adapters" / "photocraft" / "src" / "lib.rs").read_text()
        self.assertGreater(
            pc_lib.index("system_fonts::install_font_env(&android_app);"),
            pc_lib.index('std::env::set_var("XDG_DATA_HOME", &files_dir);'),
            "PhotoCraft must call install_font_env after setting XDG_DATA_HOME",
        )

    def test_missing_anchor_fails_loudly(self):
        src = self.make_tree({
            "crates/ui-egui/src/lib.rs": "pub mod app;\n",
            "crates/ui-egui/src/menus/items.rs": "pub fn nothing() {}\n",
        })
        try:
            result = run(src, "photocraft", "PhotoCraft")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("missing anchors", result.stderr)
        finally:
            shutil.rmtree(src, ignore_errors=True)

    def test_adapters_and_activities_have_no_nested_methods_or_missing_locale(self):
        for rel in [
            "adapters/photocraft/src/lib.rs",
            "adapters/vectorcraft/src/lib.rs",
        ]:
            text = (ROOT / rel).read_text()
            self.assertNotIn(") -> Result<(), String> {\n    ///", text, rel)
            self.assertNotIn(") -> Result<Option<String>, String> {\n    ///", text, rel)
            self.assertIn("pub fn request_font_files(", text, rel)
            self.assertIn("pub fn request_font_folder(", text, rel)
            self.assertIn("pub fn poll_fonts(", text, rel)

        for rel in [
            "adapters/photocraft/java/com/anything/photocraft/PhotoCraftActivity.java",
            "adapters/vectorcraft/java/com/anything/vectorcraft/VectorCraftActivity.java",
            "adapters/tracedraw/java/com/anything/tracedraw/TraceDrawActivity.java",
            "templates/android/SafActivity.java",
        ]:
            text = (ROOT / rel).read_text()
            self.assertIn("import java.util.Locale;", text, rel)
            self.assertIn("import java.util.ArrayDeque;", text, rel)
            self.assertNotRegex(
                text,
                re.compile(r"public\s+String\s+\w+\(\)\s*\{\s*\n\s*/\*\*.*\*/\s*\n\s*public\s+String\s+\w+"),
                rel,
            )

    def test_real_sources_anchors_when_present(self):
        """Dry-run lib/font_import.sh against temporary copies of sources/ if present (never mutating sources/)."""
        checks = [
            (
                "photocraft",
                "PhotoCraft",
                [
                    "crates/ui-egui/src/lib.rs",
                    "crates/ui-egui/src/menus/items.rs",
                    "crates/ui-egui/src/menus/state.rs",
                    "crates/ui-egui/src/menus/invoke.rs",
                ],
                "adapters/photocraft/src/lib.rs",
                "apps/photocraft-android/src/lib.rs",
            ),
            (
                "vectorcraft",
                "VectorCraft",
                [
                    "crates/ui-egui/src/lib.rs",
                    "crates/ui-egui/src/menus/tree.rs",
                    "crates/ui-egui/src/menus/state.rs",
                    "crates/ui-egui/src/menus/invoke.rs",
                ],
                "adapters/vectorcraft/src/lib.rs",
                "apps/vectorcraft-android/src/lib.rs",
            ),
            (
                "designcraft",
                "DesignCraft",
                [
                    "crates/ui-egui/src/lib.rs",
                    "crates/ui-egui/src/menus/tables.rs",
                    "crates/ui-egui/src/menus/ui_commands.rs",
                    "crates/ui-egui/src/menus/state.rs",
                    "crates/ui-egui/src/menus/invoke.rs",
                ],
                None,
                "apps/designcraft-android/src/lib.rs",
            ),
        ]
        for app, title, rels, adapter_shell, staged_shell in checks:
            real_src = ROOT / "sources" / app
            if not real_src.is_dir():
                continue
            with self.subTest(real_source=app):
                tmp = Path(tempfile.mkdtemp())
                try:
                    for rel in rels:
                        dst = tmp / rel
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(real_src / rel, dst)
                    dst_shell = tmp / staged_shell
                    dst_shell.parent.mkdir(parents=True, exist_ok=True)
                    if adapter_shell:
                        shutil.copy2(ROOT / adapter_shell, dst_shell)
                    else:
                        dst_shell.write_text(
                            "impl eframe::App for Shell {\n"
                            "    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {\n"
                            "        system_fonts::install_system_fonts(ui.ctx());\n"
                            "    }\n"
                            "}\n"
                        )
                    res = run(tmp, app, title)
                    self.assertEqual(res.returncode, 0, res.stderr)
                    for step in ["module", "rows", "invoke", "shell"]:
                        self.assertIn(step, res.stdout, f"{app}: missing {step} in {res.stdout}")
                    if app == "designcraft":
                        self.assertIn("labels", res.stdout)
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()

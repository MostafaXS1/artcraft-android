#!/usr/bin/env python3
"""Tests for lib/font_import.sh (Android File > Add Font File… / Add Font Folder…)."""

import subprocess
import sys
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
        "    crate::plugin_ui::rows(app, &mut rows);\n"
        "    rows\n"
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

CASES = [
    ("photocraft", "PhotoCraft", PHOTOCRAFT, "photocraft_text::shared()"),
    ("vectorcraft", "VectorCraft", VECTORCRAFT, "vectorcraft_text::FontDb::global()"),
    ("designcraft", "DesignCraft", DESIGNCRAFT, "designcraft_fonts::FontDb::global()"),
]


def run(src: Path, app: str, title: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(SCRIPT), str(src), app, title],
        capture_output=True,
        text=True,
    )


class TestFontImport(unittest.TestCase):
    def make_tree(self, files: dict) -> Path:
        tmp = Path(tempfile.mkdtemp())
        for rel, text in files.items():
            path = tmp / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        return tmp

    def test_every_recipe_patches_and_is_idempotent(self):
        for app, title, files, register in CASES:
            with self.subTest(app=app):
                src = self.make_tree(files)
                first = run(src, app, title)
                self.assertEqual(first.returncode, 0, first.stderr)
                self.assertIn("patched", first.stdout)

                # The two commands exist, the module is in the UI crate, and the app's own text
                # engine registers the face (not only a selector entry).
                module = (src / "crates/ui-egui/src/font_import.rs").read_text()
                self.assertIn(register, module)
                self.assertNotIn("Font import is not wired for this app", module)
                self.assertIn("pub mod font_import;", (src / "crates/ui-egui/src/lib.rs").read_text())

                # The shell pumps the picker and draws the status window.
                shell = (src / f"apps/{app}-android/src/lib.rs").read_text()
                self.assertIn("::font_import::pump(", shell)
                self.assertIn("::font_import::show(ui.ctx());", shell)

                # The File menu carries both commands (by id, or by the module's constants).
                menus = "".join((src / rel).read_text() for rel in files if "menus/" in rel)
                self.assertTrue(
                    "artcraft.fontFile" in menus or "font_import::FILE_ID" in menus,
                    menus,
                )
                self.assertTrue(
                    "artcraft.fontFolder" in menus or "font_import::FOLDER_ID" in menus,
                    menus,
                )

                # A second run changes nothing but the regenerated module.
                second = run(src, app, title)
                self.assertEqual(second.returncode, 0, second.stderr)
                self.assertEqual(second.stdout.count("patched"), 1, second.stdout)

    def test_unknown_app_is_a_no_op(self):
        src = self.make_tree({"crates/ui-egui/src/lib.rs": "pub mod app;\n"})
        result = run(src, "notanapp", "Not An App")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("skipping", result.stdout)
        self.assertEqual((src / "crates/ui-egui/src/lib.rs").read_text(), "pub mod app;\n")

    def test_module_declares_the_two_commands_and_a_bounded_scan(self):
        text = MODULE.read_text()
        self.assertIn('pub const FILE_ID: &str = "artcraft.fontFile";', text)
        self.assertIn('pub const FOLDER_ID: &str = "artcraft.fontFolder";', text)
        self.assertIn("pub fn is_font_command(id: &str) -> bool", text)
        self.assertIn("pub fn request(kind: Kind)", text)
        self.assertIn("pub fn pump(", text)
        self.assertIn("pub fn show(ctx: &egui::Context)", text)
        # The folder walk is bounded so a huge tree cannot stall the app.
        self.assertIn("MAX_FILES", text)
        self.assertIn("MAX_FOLDERS", text)


if __name__ == "__main__":
    unittest.main()
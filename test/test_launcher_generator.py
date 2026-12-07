#!/usr/bin/env python3
"""Unit tests for lib/launcher_generator.py."""

import py_compile
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
GENERATOR_SCRIPT = ROOT / "lib" / "launcher_generator.py"


class TestLauncherGenerator(unittest.TestCase):
    def test_script_exists_and_executable(self):
        self.assertTrue(GENERATOR_SCRIPT.is_file(), f"{GENERATOR_SCRIPT} does not exist")
        import os

        self.assertTrue(os.access(GENERATOR_SCRIPT, os.X_OK), f"{GENERATOR_SCRIPT} is not executable")

    def test_py_compile_syntax(self):
        compiled = py_compile.compile(str(GENERATOR_SCRIPT), doraise=True)
        self.assertIsNotNone(compiled)

    def test_cli_usage_on_missing_args(self):
        result = subprocess.run(
            [sys.executable, str(GENERATOR_SCRIPT)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("Usage: launcher_generator.py", result.stderr)

    def test_launcher_generation_on_wordcraft(self):
        wordcraft_src = ROOT / "source" / "wordcraft"
        if not wordcraft_src.is_dir():
            self.skipTest(f"source/wordcraft not present at {wordcraft_src}")

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_root = Path(tmp_dir)
            tmp_src = tmp_root / "wordcraft"
            # Copy source/wordcraft to temp dir to avoid mutating main workspace
            shutil.copytree(
                wordcraft_src,
                tmp_src,
                ignore=shutil.ignore_patterns(".git", "target", "apps/*-android"),
            )

            cmd = [
                sys.executable,
                str(GENERATOR_SCRIPT),
                str(ROOT),
                str(tmp_src),
                "wordcraft",
                "WordCraft",
                "34",
                "WordCraft",
                "com.artcraft.wordcraft",
                "",
                "false",
            ]
            result = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(
                result.returncode,
                0,
                f"launcher_generator.py failed: stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
            )

            android_app_dir = tmp_src / "apps" / "wordcraft-android"
            self.assertTrue(android_app_dir.is_dir(), "apps/wordcraft-android directory not created")
            self.assertTrue(
                (android_app_dir / ".artcraft-android-builder-generated").is_file(),
                ".artcraft-android-builder-generated marker missing",
            )
            self.assertTrue((android_app_dir / "Cargo.toml").is_file(), "Cargo.toml missing")
            self.assertTrue((android_app_dir / "src" / "lib.rs").is_file(), "src/lib.rs missing")
            self.assertTrue((android_app_dir / "src" / "mcp_http.rs").is_file(), "src/mcp_http.rs missing")
            self.assertTrue(
                (android_app_dir / "src" / "mobile_text_bar.rs").is_file(),
                "src/mobile_text_bar.rs missing",
            )
            lib_rs = (android_app_dir / "src" / "lib.rs").read_text()
            self.assertIn("if inner.autosaves() && inner.session.dirty", lib_rs)
            self.assertNotIn("if inner.session.dirty && inner.session.path.is_some()", lib_rs)
            self.assertIn("self.saf_state.mirror.track(0, path);", lib_rs)
            self.assertIn('self.inner.run("file.open", serde_json::json!({"path": path}))', lib_rs)
            self.assertNotIn("saf::picker_name(path)", lib_rs)

            system_fonts_rs = (android_app_dir / "src" / "system_fonts.rs").read_text()
            self.assertIn('std::env::set_var("CRAFT_FONT_STORE", &font_store);', system_fonts_rs)
            # File dialogs go through the Android file service, not the default one that cancels (#237).
            if "pub fn with_host" in (tmp_src / "crates" / "ui-egui" / "src" / "app.rs").read_text():
                self.assertIn("impl craft::host::Files for AndroidFiles {", lib_rs)
                self.assertIn("inner = inner.with_host(saf_host(", lib_rs)
            else:
                self.assertNotIn("AndroidFiles", lib_rs)

    def test_launcher_generation_on_figcraft(self):
        figcraft_src = ROOT / "source" / "figcraft"
        if not figcraft_src.is_dir():
            self.skipTest(f"source/figcraft not present at {figcraft_src}")

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_root = Path(tmp_dir)
            tmp_src = tmp_root / "figcraft"
            shutil.copytree(
                figcraft_src,
                tmp_src,
                ignore=shutil.ignore_patterns(".git", "target", "apps/*-android"),
            )

            cmd = [
                sys.executable,
                str(GENERATOR_SCRIPT),
                str(ROOT),
                str(tmp_src),
                "figcraft",
                "FigCraft",
                "34",
                "FigCraft",
                "com.artcraft.figcraft",
                "",
                "false",
            ]
            result = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(
                result.returncode,
                0,
                f"launcher_generator.py failed: stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
            )

            android_app_dir = tmp_src / "apps" / "figcraft-android"
            cargo_toml = (android_app_dir / "Cargo.toml").read_text()
            self.assertIn("figcraft-text = { workspace = true }", cargo_toml)
            lib_rs = (android_app_dir / "src" / "lib.rs").read_text()
            self.assertIn("figcraft_text::scan_system_fonts();", lib_rs)
            self.assertIn("figcraft_text::rescan_system_fonts();", lib_rs)
            self.assertIn("system_fonts::refresh_font_links();", lib_rs)


if __name__ == "__main__":
    unittest.main()

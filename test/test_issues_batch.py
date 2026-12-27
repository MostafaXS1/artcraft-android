"""Regression tests for issues #298, #307, #308, and #309."""

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


class LongPressDelay309Tests(unittest.TestCase):
    def test_android_fullscreen_template_has_text_input_and_range(self):
        src = (ROOT / "templates/android/android_fullscreen.rs").read_text(encoding="utf-8")
        self.assertIn("pub const DEFAULT_LONG_PRESS_MS: u64 = 500;", src)
        self.assertIn("pub const MIN_LONG_PRESS_MS: u64 = 135;", src)
        self.assertIn("pub const MAX_LONG_PRESS_MS: u64 = 4000;", src)
        self.assertIn("egui::TextEdit::singleline", src)
        self.assertIn("long_press_ms.txt", src)
        self.assertIn('var_os("XDG_DATA_HOME")', src)

    def test_all_egui_winit_and_canvas_readers_clamp_135_to_4000(self):
        for rel in (
            "vendor/egui-winit/src/lib.rs",
            "vendor/egui-winit-0.36/src/lib.rs",
            "lib/cargo_patches.py",
        ):
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("long_press_ms.txt", src, rel)
            self.assertIn("clamp(135, 4000)", src, rel)
            self.assertIn('var_os("XDG_DATA_HOME")', src, rel)
            self.assertNotIn("const HOLD_DURATION_MS: u64 = 500;", src, rel)

    def test_rscode_setting_and_events_reader(self):
        events = (ROOT / "adapters/rscode/vendor/gpui_android/src/events.rs").read_text(encoding="utf-8")
        self.assertIn("const DEFAULT_LONG_PRESS_MILLIS: u128 = 400;", events)
        self.assertIn("long_press_ms.txt", events)
        self.assertIn("clamp(135, 4000)", events)
        self.assertIn('var_os("XDG_DATA_HOME")', events)
        self.assertNotIn("const LONG_PRESS_MILLIS: u128 = 400;", events)

        prep = (ROOT / "adapters/rscode/prepare.sh").read_text(encoding="utf-8")
        self.assertIn('settings["window.androidLongPressMs"]', prep)
        self.assertIn('"default": 400', prep)
        self.assertIn('"minimum": 135', prep)
        self.assertIn('"maximum": 4000', prep)
        self.assertIn("sync_android_long_press_ms", prep)
        self.assertIn('var_os("XDG_DATA_HOME")', prep)


class BackButton308Tests(unittest.TestCase):
    def test_non_close_guard_apps_finish_on_accepted_close_and_reset_on_cancel(self):
        src = (ROOT / "lib/launcher_generator.py").read_text(encoding="utf-8")
        m = re.search(r'^GENERATOR_VERSION = "(\d+)"', src, re.MULTILINE)
        self.assertIsNotNone(m)
        self.assertGreaterEqual(int(m.group(1)), 99)
        self.assertIn("close_pending_frames: u8", src)
        self.assertIn("self.close_asked = true; self.close_pending_frames = 0;", src)
        self.assertIn("if self.close_asked && !self.closing", src)
        self.assertIn("finish_activity(&self.app);", src)
        # Ensure we do not rely on close_requested() remaining true for 3 frames (eframe clears
        # viewport.info.events after every frame).
        self.assertNotIn("self.close_pending_frames >= 3", src)


class ApkSigning307Tests(unittest.TestCase):
    def test_launcher_keystore_password_typo_fixed(self):
        src = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
        self.assertNotIn(
            "secrets.ARTCRAFT_KEY_PASSWORD || secrets.KEY_PASSWORD || secrets.ARTCRAFT_KEY_PASSWORD",
            src,
        )
        self.assertIn(
            "secrets.ARTCRAFT_KEY_PASSWORD || secrets.KEY_PASSWORD || secrets.ARTCRAFT_KEYSTORE_PASSWORD",
            src,
        )

    def test_workflows_verify_v1_v2_v3_signatures(self):
        for rel in (".github/workflows/build.yml", ".github/workflows/publish-release.yml"):
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("apksigner", src, rel)
            self.assertIn("v1 scheme", src, rel)
            self.assertIn("v2 scheme", src, rel)
            self.assertIn("v3 scheme", src, rel)


class PhotoCraftPsdExport298Tests(unittest.TestCase):
    def test_upstream_patches_align_layer_blocks_and_rewrite_depth_markers(self):
        src = (ROOT / "lib/upstream_patches.py").read_text(encoding="utf-8")
        self.assertIn('"crates/io/src/psd_export.rs"', src)
        self.assertIn("next_multiple_of(4)", src)
        self.assertIn("craft_psd::metadata::parse_shmd", src)
        self.assertIn('"crates/io/src/psd_export/document.rs"', src)
        self.assertIn("b\\\"Mt16\\\"", src)
        self.assertIn("b\\\"Mt32\\\"", src)
        self.assertIn("b\\\"Mtrn\\\"", src)


if __name__ == "__main__":
    unittest.main()

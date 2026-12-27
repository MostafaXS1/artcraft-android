#!/usr/bin/env python3
"""Unit tests for lib/launcher_generator.py."""

import py_compile
from pathlib import Path
import shutil
import subprocess  # nosec B404 - test harness runs trusted local tools, always with shell=False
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
            text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
        self.assertEqual(result.returncode, 1)
        self.assertIn("Usage: launcher_generator.py", result.stderr)

    def test_generated_shell_uses_adapter_texture_limits_without_8192_cap(self):
        # Generated shells must not re-impose egui's 8192px texture cap (documents
        # wider/taller fell back to the CPU compositor) and must describe the
        # GL-first backend selection they actually request via gpu_fallback.
        text = GENERATOR_SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("Vulkan first", text)
        self.assertNotIn("max_texture_dimension_2d.min(8192)", text)
        self.assertIn("max_texture_dimension_2d: supported.max_texture_dimension_2d,", text)
        self.assertIn("gpu_fallback::configure_wgpu", text)

    def test_official_suite_apps_use_vulkan_with_gl_fallback(self):
        # Official Storytold suite GPU features (canvas/compositor/export/3D) need Vulkan;
        # community apps keep the working GLES path. Custom official adapters must match.
        text = GENERATOR_SCRIPT.read_text(encoding="utf-8")
        official = (
            "photocraft", "vectorcraft", "filmcraft", "lightcraft", "pdfcraft", "effectcraft",
            "designcraft", "figcraft", "wordcraft", "soundcraft", "deckcraft", "cadcraft",
            "gridcraft", "materialcraft", "texturecraft", "anicraft",
        )
        for app in official:
            self.assertIn(f'"{app}"', text)
        self.assertIn('gpu_configure = "gpu_fallback::configure_wgpu_vulkan" if official_app else "gpu_fallback::configure_wgpu"', text)
        self.assertIn("let gpu_guard = {gpu_configure}(&mut options, &gpu_state_dir);", text)
        # Official apps' desktop GPU wiring has to be replicated in generated shells:
        # FilmCraft sets its compositor on eframe's device; MaterialCraft attaches its 3D/2D
        # GPU views and blur executor; their device descriptors carry app-required setup.
        self.assertIn("filmcraft_has_set_wgpu", text)
        self.assertIn("materialcraft_has_gpu_attach", text)
        self.assertIn('"        inner.set_wgpu(rs);\\n"', text)
        self.assertIn('"        inner.attach_window_gpu(rs, &cc.egui_ctx);\\n"', text)
        self.assertIn("filmcraft_gpu::optional_features(adapter)", text)
        self.assertIn("materialcraft_ui_egui::configure_material_device(&mut descriptor, adapter)", text)
        self.assertIn("texturecraft_ui_egui::gpu_memory::configure_device_memory(adapter, &mut descriptor)", text)
        for adapter in ("photocraft", "vectorcraft", "anicraft"):
            lib = (ROOT / "adapters" / adapter / "src" / "lib.rs").read_text(encoding="utf-8")
            self.assertIn("gpu_fallback::configure_wgpu_vulkan", lib, adapter)
            self.assertNotIn("max_texture_dimension_2d: supported.max_texture_dimension_2d.min(8192)", lib, adapter)

    def test_gpu_fallback_has_vulkan_preference_and_bounded_gles_fallback(self):
        fallback = (ROOT / "templates" / "android" / "gpu_fallback.rs").read_text(encoding="utf-8")
        self.assertIn("pub fn configure_wgpu_vulkan(", fallback)
        self.assertIn("eframe::wgpu::Backends::VULKAN | eframe::wgpu::Backends::GL", fallback)
        self.assertIn("const GL_RETRY_AFTER_SECS: u64 = 7 * 24 * 60 * 60;", fallback)
        self.assertIn("gl_fallback_fresh(&backend_pref)", fallback)
        self.assertIn("gl:{}\\n", fallback)
        self.assertIn("pub fn configure_wgpu(options: &mut eframe::NativeOptions, state_dir: &Path) -> StartupGuard", fallback)
        self.assertIn("eframe::wgpu::Backends::GL", fallback)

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
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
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
            self.assertIn('self.inner.open_from_platform(path, None)', lib_rs)
            self.assertNotIn("saf::picker_name(path)", lib_rs)

            system_fonts_rs = (android_app_dir / "src" / "system_fonts.rs").read_text()
            self.assertIn('std::env::set_var("CRAFT_FONT_STORE", &font_store);', system_fonts_rs)
            # File dialogs go through the Android file service, not the default one that cancels (#237).
            if "pub fn with_host" in (tmp_src / "crates" / "ui-egui" / "src" / "app.rs").read_text():
                self.assertIn("impl craft::host::Files for AndroidFiles {", lib_rs)
                self.assertIn(".with_host(saf_host(saf_bridge.clone_ref(), std::sync::Arc::clone(&saf_state)", lib_rs)
            else:
                self.assertNotIn("AndroidFiles", lib_rs)
            # The interface theme and language reach the runtime, and the settings live in
            # WordCraft's own store (#247), where the source has the entry points for it.
            ui_text = "\n".join(
                p.read_text(errors="replace") for p in (tmp_src / "crates" / "ui-egui" / "src").rglob("*.rs")
            )
            entry_points = (
                "pub fn with_settings", "pub fn frame_input", "pub fn legacy_ui_json_slots", "pub fn lang_from_tag",
                '"WORDCRAFT_LANGUAGE"',
            )
            if "pub fn with_host" in ui_text and all(entry in ui_text for entry in entry_points):
                self.assertIn("craft::ui::shell::embed::before_input(ctx, |out| {", lib_rs)
                self.assertIn("let input = self.inner.frame_input(out);", lib_rs)
                self.assertIn(".with_settings(word_settings);", lib_rs)
                self.assertIn("wordcraft_system_language(&android_app);", lib_rs)
                self.assertIn("&wordcraft_ui_egui::ui_fonts(wordcraft_lang()),", lib_rs)
                self.assertIn("store.flush()", lib_rs)
                self.assertNotIn('persist_write(dir, "ui.json"', lib_rs)
                self.assertNotIn("let _ = (ctx, raw);", lib_rs)
                cargo_toml = (android_app_dir / "Cargo.toml").read_text()
                self.assertIn('features = ["ui", "window", "platform", "settings"]', cargo_toml)
            else:
                self.assertNotIn("embed::before_input", lib_rs)
                self.assertNotIn("with_settings", lib_rs)

    @staticmethod
    def _generate_stub_wordcraft(tmp_dir, ui_lib):
        """Generate the WordCraft launcher for a stub tree whose UI crate is `ui_lib`; returns its lib.rs.

        Only the generator's source checks read the tree, so a workspace with the two crates is
        enough. Icons need Pillow, so `app_icons` is replaced by a stand-in for the run.
        """
        src = Path(tmp_dir) / "wordcraft"
        (src / "crates" / "engine" / "src").mkdir(parents=True)
        (src / "crates" / "ui-egui" / "src").mkdir(parents=True)
        (src / "Cargo.toml").write_text('[workspace]\nmembers = ["crates/*", "apps/*"]\nresolver = "2"\n')
        for crate, name in (("engine", "wordcraft-engine"), ("ui-egui", "wordcraft-ui-egui")):
            (src / "crates" / crate / "Cargo.toml").write_text(
                f'[package]\nname = "{name}"\nversion = "0.20.2"\nedition = "2024"\n'
            )
        (src / "crates" / "engine" / "src" / "lib.rs").write_text("")
        (src / "crates" / "ui-egui" / "src" / "lib.rs").write_text(ui_lib)
        runner = (
            "import runpy, sys, types\n"
            "from pathlib import Path\n"
            "icons = types.ModuleType('app_icons')\n"
            "icons.generate = lambda src, app, res, explicit=None: Path(src) / 'icon.png'\n"
            "sys.modules['app_icons'] = icons\n"
            "sys.argv = sys.argv[1:]\n"
            "runpy.run_path(sys.argv[0], run_name='__main__')\n"
        )
        args = [str(ROOT), str(src), "wordcraft", "WordCraft", "34", "WordCraft", "com.artcraft.wordcraft", "", "false"]
        result = subprocess.run(
            [sys.executable, "-c", runner, str(GENERATOR_SCRIPT), *args], capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
        if result.returncode != 0:
            raise AssertionError(f"launcher_generator.py failed: stdout:\n{result.stdout}\nstderr:\n{result.stderr}")
        android_dir = src / "apps" / "wordcraft-android"
        return (android_dir / "src" / "lib.rs").read_text(), (android_dir / "Cargo.toml").read_text()

    def test_wordcraft_stub_tree_with_settings_entry_points(self):
        """A tree with WordCraft 0.20's settings entry points gets the #247 launcher; one without keeps the old one."""
        ui_lib = (
            "pub struct WordApp;\n"
            "impl WordApp {\n"
            "    pub fn with_host(self) -> Self { self }\n"
            "    pub fn with_settings(self) -> Self { self }\n"
            "    pub fn frame_input(&mut self) {}\n"
            "}\n"
            "pub fn legacy_ui_json_slots() {}\n"
            "pub fn lang_from_tag() {}\n"
            "pub struct FileDialogRequest;\n"
            'const LANGUAGE: &str = "WORDCRAFT_LANGUAGE";\n'
        )
        with tempfile.TemporaryDirectory() as tmp_dir:
            lib_rs, cargo_toml = self._generate_stub_wordcraft(tmp_dir, ui_lib)
        # Every frame starts with WordCraft's input.
        self.assertIn("self.before_input(ctx, raw);", lib_rs)
        self.assertIn("craft::ui::shell::embed::before_input(ctx, |out| {", lib_rs)
        self.assertNotIn("let _ = (ctx, raw);", lib_rs)
        # The settings store goes to the app and its host.
        self.assertIn(".with_settings(word_settings);", lib_rs)
        self.assertIn("&word_settings))", lib_rs)
        self.assertIn('features = ["ui", "window", "platform", "settings"]', cargo_toml)
        # The launcher saves through the store, never ui.json.
        save = lib_rs.split("fn persist_save(inner: &mut WordApp", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("let _ = save_wordcraft_settings(inner.prefs());", save)
        self.assertNotIn("ui.json", save)
        # A size from before #247 goes back to Auto, and the marker follows a successful save only.
        load = lib_rs.split("fn persist_load(inner: &mut WordApp", 1)[1].split("\n}\n", 1)[0]
        reset = load.index("inner.ui.interface_size = wordcraft_ui_egui::theme::InterfaceSize::AUTO;")
        saved = load.index("saved = save_wordcraft_settings(inner.prefs());")
        marker = load.index('persist_write(dir, "wordcraft_interface_size", b"auto");')
        self.assertLess(reset, saved)
        self.assertLess(saved, marker)
        self.assertIn("if saved {", load)
        self.assertIn("!WORDCRAFT_SETTINGS_FROM_FILE.load(", load)
        self.assertIn("WORDCRAFT_SETTINGS_FROM_FILE.store(report.source == Source::File,", lib_rs)
        # The mobile UI-scale bootstrap applies (150% absolute on <600dpi screens), after the
        # pre-#247 reset above, and the density probe it needs is present.
        self.assertIn("device_scale_pending(dir)", lib_rs)
        self.assertIn("fn device_is_high_density", lib_rs)

        # Without the entry points, the launcher is the one from before #247.
        with tempfile.TemporaryDirectory() as tmp_dir:
            lib_rs, cargo_toml = self._generate_stub_wordcraft(tmp_dir, "pub struct WordApp;\n")
        self.assertIn("let _ = (ctx, raw);", lib_rs)
        self.assertNotIn("embed::before_input", lib_rs)
        self.assertNotIn("with_settings", lib_rs)
        self.assertIn('persist_write(dir, "ui.json"', lib_rs)
        self.assertIn("device_scale_pending(dir)", lib_rs)
        self.assertIn("fn device_is_high_density", lib_rs)
        self.assertNotIn('"settings"]', cargo_toml)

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
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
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

    def test_generated_shell_frame_latency(self):
        """Generated shells keep frame latency 1 so CPU-bound UI frames do not add extra input lag."""
        gen = GENERATOR_SCRIPT.read_text(encoding="utf-8")
        self.assertIn("options.wgpu_options.surface.desired_maximum_frame_latency = Some(1);", gen)

    def test_android_perf_profile_is_wired_into_launchers_and_adapters(self):
        """Every official-suite shell publishes RAM/CPU-tier thread and cache defaults at startup."""
        profile = (ROOT / "templates" / "android" / "perf_profile.rs").read_text(encoding="utf-8")
        for marker in (
            "pub enum PerfTier",
            "pub fn init() -> PerfProfile",
            "RAYON_NUM_THREADS",
            "OMP_NUM_THREADS",
            "OPENBLAS_NUM_THREADS",
            "ARTCRAFT_ANDROID_PERF_TIER",
            "ARTCRAFT_ANDROID_PERF_WORKERS",
            "/proc/meminfo",
            "cpuinfo_max_freq",
            "available_parallelism",
            "big_cores",
        ):
            self.assertIn(marker, profile)

        gen = GENERATOR_SCRIPT.read_text(encoding="utf-8")
        self.assertIn('imports.append("mod perf_profile;")', gen)
        self.assertGreaterEqual(gen.count("perf_profile::init();"), 2)
        self.assertIn('"perf_profile.rs"', gen)
        self.assertIn('root / "templates" / "android" / "perf_profile.rs"', gen)

        build_common = (ROOT / "lib" / "build-common.sh").read_text(encoding="utf-8")
        self.assertIn("templates/android/perf_profile.rs", build_common)

        for adapter in ("photocraft", "vectorcraft", "anicraft"):
            lib = (ROOT / "adapters" / adapter / "src" / "lib.rs").read_text(encoding="utf-8")
            self.assertIn("mod perf_profile;", lib, adapter)
            self.assertIn("perf_profile::init();", lib, adapter)
        for adapter in ("photocraft", "anicraft"):
            prep = (ROOT / "adapters" / adapter / "prepare.sh").read_text(encoding="utf-8")
            self.assertIn("templates/android/perf_profile.rs", prep, adapter)

        with tempfile.TemporaryDirectory() as tmp_dir:
            lib_rs, _ = self._generate_stub_wordcraft(tmp_dir, "pub struct WordApp;\n")
            self.assertIn("mod perf_profile;", lib_rs)
            self.assertIn("perf_profile::init();", lib_rs)
            copied = Path(tmp_dir) / "wordcraft" / "apps" / "wordcraft-android" / "src" / "perf_profile.rs"
            self.assertTrue(copied.is_file(), "generated launcher must contain the shared perf_profile module")
            # init runs after the Android logger and before any app/window setup.
            self.assertLess(lib_rs.index("android_logger::init_once("), lib_rs.index("perf_profile::init();"))
            self.assertLess(lib_rs.index("perf_profile::init();"), lib_rs.index("eframe::run_native("))


if __name__ == "__main__":
    unittest.main()

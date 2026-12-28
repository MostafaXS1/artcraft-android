#!/usr/bin/env python3
"""Regression tests for the Dec 2026 CI/security failure cluster.

Each test pins one failure mode that reached CI before it was caught:

- DeckCraft: generated shell called `deck_data_dir` on the old (Session, Services)
  API, where only `app_data_dir` exists (E0425).
- LightCraft/DesignCraft: generator emitted `egui::Event::SystemTheme` against an
  egui rev that has no such variant (E0599).
- CadCraft: vendoring copied egui-wgpu-0.37fork (`Option<f32>` paint return) under
  an eframe pinned to `f32` returns (E0308 inside eframe), and later the generator
  emitted `agent_folders`/`live::folders_reply`, which only exist on upstream main
  (E0407/E0433 on stable v0.21.0).
- NoteCraft: upstream's `[patch.crates-io] epaint = { path = "vendor/epaint" }`
  survived prepare.sh, splitting epaint into two crates (E0308 in egui-wgpu).
- Security tab: 828 alerts, almost all scanner noise (see TestSecurityScanTuning).

The generator/vendoring checks are text contracts in the style of
test_android_fixes.py; the NoteCraft check runs prepare.sh against a stub tree.
"""

import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent.parent
GENERATOR = ROOT / "lib" / "launcher_generator.py"


class TestGeneratorApiDriftRegressions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.generator = GENERATOR.read_text()

    def test_deckcraft_mcp_dir_keys_on_detected_api_shape(self):
        # The MCP dir helper must follow the detected constructor shape, not the
        # app name: old-API shells have app_data_dir (persistence block) and no
        # deck_data_dir; Platform-API shells are the reverse.
        self.assertIn(
            'mcp_dir_expr = "deck_data_dir(&app)" if deckcraft_platform_new else "app_data_dir(&app)"',
            self.generator,
        )
        self.assertNotIn(
            'mcp_dir_expr = "deck_data_dir(&app)" if app == "deckcraft" else "app_data_dir(&app)"',
            self.generator,
        )

    def test_system_theme_event_gated_on_pinned_egui_rev(self):
        # Event::SystemTheme exists in newer storytold/egui revs (b9770908) but not
        # in 6d518fc7 (LightCraft/DesignCraft). Both emission sites (generic shell
        # hook and WordCraft frame-input) must be gated on the detection.
        self.assertIn("egui_has_system_theme_event", self.generator)
        self.assertIn(
            '"6d518fc799681571963842f95b55a6b68431b15a" not in root_manifest.read_text',
            self.generator,
        )
        self.assertIn("if egui_has_system_theme_event", self.generator)
        self.assertIn("if not egui_has_system_theme_event:", self.generator)

    def test_cadcraft_agent_folders_gated_on_upstream_trait(self):
        # agent_folders + live::folders_reply exist only on upstream main's
        # cadcraft-mcp; stable v0.21.0 has neither. Detection must read the
        # checked-out backend/lib and the method must be stripped otherwise.
        self.assertIn("cadcraft_agent_folders", self.generator)
        self.assertIn('"crates" / "mcp" / "src" / "backend.rs"', self.generator)
        self.assertIn('"fn agent_folders" in _cadcraft_mcp_backend.read_text', self.generator)
        self.assertIn('"pub mod live" in _cadcraft_mcp_lib.read_text', self.generator)
        self.assertIn('if app == "cadcraft" and not cadcraft_agent_folders:', self.generator)
        self.assertIn("cadcraft_mcp::live::folders_reply(&Default::default(), false)", self.generator)


class TestVendoringRegressions(unittest.TestCase):
    def test_cadcraft_does_not_use_the_037fork_egui_wgpu(self):
        # The fork crate's paint_and_update_textures returns Option<f32>; CadCraft's
        # pinned eframe (b9770908) expects f32. No build script may copy the fork
        # crate in, and the unused vendored tree must stay deleted.
        vendoring = (ROOT / "lib" / "vendoring.sh").read_text()
        self.assertNotIn('cp -a "$ROOT/vendor/egui-wgpu-0.37fork"', vendoring)
        self.assertFalse(
            (ROOT / "vendor" / "egui-wgpu-0.37fork").exists(),
            "vendor/egui-wgpu-0.37fork is unused and its Option<f32> paint API "
            "mismatches pinned eframe revs; CadCraft must use vendor/egui-wgpu",
        )

    def test_designcraft_effectcraft_keep_upstream_fork_pinned_egui_wgpu(self):
        # Their upstream [patch.crates-io] pins egui-wgpu to a storytold/egui rev whose
        # eframe expects Painter::has_surface / Option<f32>; the builder's 0.37.0 copy breaks
        # them (E0599). Skip both the copy and the crates-io redirect, like AniCraft.
        vendoring = (ROOT / "lib" / "vendoring.sh").read_text()
        skip_line = next(line for line in vendoring.splitlines() if '"$APP" == "designcraft"' in line)
        self.assertIn('"$APP" == "effectcraft"', skip_line)
        self.assertIn('"$APP" == "anicraft"', skip_line)
        self.assertIn('"$APP" == "lightcraft"', skip_line)
        # All of these apps also skip the [patch.crates-io] egui-wgpu redirect.
        redirect_line = next(line for line in vendoring.splitlines() if '"$APP" != "solidcraft"' in line)
        self.assertIn('"$APP" != "designcraft"', redirect_line)
        self.assertIn('"$APP" != "effectcraft"', redirect_line)
        self.assertIn('"$APP" != "lightcraft"', redirect_line)

    def test_vendored_egui_winit_exposes_owner_handle_and_recreated_bounds_shims(self):
        # DesignCraft v0.23.0 (eframe fork 327a96f) calls these; on Android they are no-ops.
        lib = (ROOT / "vendor" / "egui-winit" / "src" / "lib.rs").read_text(encoding="utf-8")
        for symbol in ("pub struct OwnerHandle", "pub struct DisabledOwner",
                       "pub fn apply_owner_to_window_attributes("):
            self.assertIn(symbol, lib)
        recreated = (ROOT / "vendor" / "egui-winit" / "src" / "recreated_window.rs").read_text(encoding="utf-8")
        self.assertIn("pub fn from_info(info: &ViewportInfo, zoom_factor: f32) -> Option<Self>", recreated)

    def test_registry_patch_covers_egui_winit_038_patch_releases(self):
        # RustGIS and DiagramCraft resolve crates.io egui-winit 0.38.1, which has the same
        # exhaustive WindowEvent matches as 0.38.0; the patch glob must cover 0.38.x.
        script = (ROOT / "lib" / "cargo_patches.py").read_text(encoding="utf-8")
        self.assertIn('base.glob("**/egui-winit-0.38.*/src/lib.rs")', script)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "cargo"
            src = home / "registry" / "src" / "index" / "egui-winit-0.38.1" / "src"
            src.mkdir(parents=True)
            fixture = (
                "fn on_window_event() {\n"
                "            WindowEvent::PanGesture { .. } => {\n"
                "                EventResponse {\n"
                "                    repaint: true,\n"
                "                    consumed: self.egui_ctx.egui_wants_pointer_input(),\n"
                "                }\n"
                "            }\n"
                "        }\n"
                "    }\n"
                "\n"
                "    #[cfg(not(target_os = \"windows\"))]\n"
                "}\n"
                "fn describe() {\n"
                "    match event {\n"
                "        WindowEvent::PanGesture { .. } => \"WindowEvent::PanGesture\",\n"
                "    }\n"
                "}\n"
            )
            lib = src / "lib.rs"
            lib.write_text(fixture)
            result = subprocess.run(
                [sys.executable, str(ROOT / "lib" / "cargo_patches.py"), "patch-wgpu-registry", str(home), "diagramcraft"],
                capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, result.stderr)
            patched = lib.read_text()
            self.assertIn("WindowEvent::ImeResetCompleted { .. } => EventResponse {", patched)
            self.assertIn('WindowEvent::ImeResetCompleted { .. } => "WindowEvent::ImeResetCompleted"', patched)


class TestNoteCraftPreparePatchRewrite(unittest.TestCase):
    def test_prepare_replaces_upstream_epaint_and_eframe_path_patches(self):
        # Upstream NoteCraft ships [patch.crates-io] entries pointing eframe and
        # epaint at local vendor copies. prepare.sh must replace BOTH with the
        # storytold/egui git entries, or egui-wgpu sees two different epaint
        # crates (E0308). Runs the real prepare.sh against a stub tree.
        source_root = ROOT / "source"
        source_root.mkdir(exist_ok=True)
        stub = Path(tempfile.mkdtemp(prefix="notecraft-regression-", dir=source_root))
        try:
            (stub / "crates" / "engine").mkdir(parents=True)
            # prepare.sh installs its SAF filepicker shim into crates/ui-egui/src/
            # and rewrites the filepicker module declaration in its lib.rs.
            ui_src = stub / "crates" / "ui-egui" / "src"
            ui_src.mkdir(parents=True)
            (ui_src / "lib.rs").write_text("pub(crate) mod filepicker;\n")
            (stub / "apps" / "notecraft" / "src").mkdir(parents=True)
            (stub / "android").mkdir()
            (stub / "Cargo.toml").write_text(
                '[workspace]\n'
                'resolver = "3"\n'
                'members = ["crates/*", "apps/*", "android"]\n'
                '\n'
                '[workspace.package]\n'
                'version = "0.0.34"\n'
                'edition = "2024"\n'
                '\n'
                '[workspace.dependencies]\n'
                'rfd = { version = "0.15", default-features = false, features = ["xdg-portal", "tokio"] }\n'
                '\n'
                '[patch.crates-io]\n'
                'winit = { path = "vendor/winit" }\n'
                'eframe = { path = "vendor/eframe" }\n'
                'epaint = { path = "vendor/epaint" }\n'
            )
            rel = stub.relative_to(ROOT)
            result = subprocess.run(
                ["bash", str(ROOT / "adapters" / "notecraft" / "prepare.sh"), "notecraft", "NoteCraft", str(rel)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, f"prepare.sh failed:\n{result.stdout}\n{result.stderr}")
            manifest = (stub / "Cargo.toml").read_text()
            parsed = tomllib.loads(manifest)
            patch = parsed["patch"]["crates-io"]
            for name in ("eframe", "epaint"):
                entry = patch[name]
                self.assertEqual(
                    entry.get("git"),
                    "https://github.com/storytold/egui.git",
                    f"{name} patch must be replaced by the git fork entry, got {entry}",
                )
                self.assertNotIn("path", entry, f"{name} vendor path patch survived prepare.sh")
            # Unrelated upstream patches are left alone.
            self.assertEqual(patch["winit"], {"path": "vendor/winit"})
            self.assertNotIn("vendor/epaint", manifest.split("[patch.crates-io]")[1])
        finally:
            shutil.rmtree(stub, ignore_errors=True)


class TestCiBuildReliability(unittest.TestCase):
    def test_sccache_setup_retries_and_degrades_instead_of_failing_job(self):
        # DeckCraft failed before compilation when sccache-action hit a transient
        # 403 downloading the release tarball. The setup must retry the download and
        # simply build without RUSTC_WRAPPER when sccache cannot be fetched.
        workflow = (ROOT / ".github" / "workflows" / "build.yml").read_text()
        self.assertNotIn("mozilla-actions/sccache-action", workflow)
        self.assertIn("Could not download sccache; continuing without compiler cache", workflow)
        self.assertIn("for attempt in 1 2 3 4 5", workflow)
        self.assertIn("--retry-all-errors", workflow)
        self.assertIn('echo "RUSTC_WRAPPER=sccache" >> "$GITHUB_ENV"', workflow)
        self.assertIn('echo "RUSTC_WRAPPER=" >> "$GITHUB_ENV"', workflow)
        self.assertNotIn('RUSTC_WRAPPER: "sccache"', workflow)
        self.assertNotIn("RUSTC_WRAPPER: sccache", workflow)


class TestSecurityScanTuning(unittest.TestCase):
    def test_mobsf_config_ignores_the_noise_rules(self):
        config = (ROOT / ".mobsf").read_text()
        for rule in (
            "android_logging",
            "android_detect_tapjacking",
            "android_root_detection",
            "android_prevent_screenshot",
            "android_certificate_pinning",
            "android_certificate_transparency",
            "android_safetynet_api",
        ):
            self.assertIn(rule, config)

    def test_bandit_workflow_does_not_scan_tests(self):
        workflow = (ROOT / ".github" / "workflows" / "security-scan.yml").read_text()
        self.assertIn("bandit -r lib/ scripts/", workflow)
        self.assertNotIn("bandit -r lib/ test/", workflow)

    def test_no_save_target_key_false_positive_trigger(self):
        # mobsfscan's hardcoded_api_key rule fired on the SAVE_TARGET_KEY constant
        # name in every Activity copy. The renamed constant must stay renamed.
        offenders = [
            str(p.relative_to(ROOT))
            for base in (ROOT / "templates" / "android", ROOT / "adapters")
            for p in base.rglob("*.java")
            if "SAVE_TARGET_KEY" in p.read_text(errors="replace")
        ]
        self.assertEqual(offenders, [])
        self.assertIn(
            "SAVE_TARGET_MARKER",
            (ROOT / "templates" / "android" / "SafActivity.java").read_text(),
        )

    def test_launcher_updater_pendingintents_carry_mobsf_suppression(self):
        updater_path = (
            ROOT
            / "launcher/apps/artcraft-launcher-android/android/app/src/main/java/com/artcraft/launcher/Updater.java"
        )
        if not updater_path.exists():
            self.skipTest("legacy Rust launcher replaced by the native Android fork")
        updater = updater_path.read_text()
        self.assertEqual(updater.count("mobsf-ignore: android_pending_intent_not_immutable"), 3)


if __name__ == "__main__":
    unittest.main()

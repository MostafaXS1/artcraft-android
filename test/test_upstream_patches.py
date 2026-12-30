#!/usr/bin/env python3
"""Unit tests for lib/upstream_patches.py."""

import os
from pathlib import Path
import py_compile
import shutil
import subprocess  # nosec B404 - test harness runs trusted local tools, always with shell=False
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
PATCHES_SCRIPT = ROOT / "lib" / "upstream_patches.py"
SCROLLING_SCRIPT = ROOT / "lib" / "scrolling.sh"


class TestUpstreamPatches(unittest.TestCase):
    def test_script_exists_and_executable(self):
        self.assertTrue(PATCHES_SCRIPT.is_file(), f"{PATCHES_SCRIPT} does not exist")
        self.assertTrue(os.access(PATCHES_SCRIPT, os.X_OK), f"{PATCHES_SCRIPT} is not executable")

    def test_py_compile_syntax(self):
        compiled = py_compile.compile(str(PATCHES_SCRIPT), doraise=True)
        self.assertIsNotNone(compiled)

    def test_cli_usage_on_missing_args(self):
        result = subprocess.run(
            [sys.executable, str(PATCHES_SCRIPT)],
            capture_output=True,
            text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
        self.assertEqual(result.returncode, 1)
        self.assertIn("Usage: upstream_patches.py", result.stderr)

    def test_noop_on_clean_repo(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            cmd = [
                sys.executable,
                str(PATCHES_SCRIPT),
                str(tmp_src),
                "wordcraft",
                "WordCraft",
            ]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stdout.strip(), "")

    def test_patch_application_and_idempotence(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            target_file = tmp_src / "crates" / "ui-egui" / "src" / "window_ui.rs"
            target_file.parent.mkdir(parents=True, exist_ok=True)
            original_content = (
                "// Header\n"
                "        let WindowUi { $($(#[$attr])* $field: _),* } = &*$w;\n"
                "// Footer\n"
            )
            target_file.write_text(original_content)

            cmd = [
                sys.executable,
                str(PATCHES_SCRIPT),
                str(tmp_src),
                "wordcraft",
                "WordCraft",
            ]
            # 1. First run should apply the patch
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0)
            self.assertIn("Repaired upstream compile errors still present in WordCraft", result.stdout)
            self.assertIn("swap_fields pattern", result.stdout)

            patched_content = target_file.read_text()
            self.assertIn("let WindowUi { $($(#[$attr])* $field: _),*, .. } = &*$w;", patched_content)

            # 2. Second run should be a silent no-op (idempotent)
            result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result2.returncode, 0)
            self.assertEqual(result2.stdout.strip(), "")
            self.assertEqual(target_file.read_text(), patched_content)

    def test_coimanide_touch_drag_places_cursor_and_selects(self):
        # A finger dragged over Coiman IDE's editor text must slide the cursor and extend
        # the selection (like a mouse drag), not scroll the view.
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            target_file = tmp_src / "crates" / "coiman-ide" / "src" / "ui" / "touch.rs"
            target_file.parent.mkdir(parents=True, exist_ok=True)
            target_file.write_text(
                "            (G::Idle, true) | (G::Waiting, true) if f.moved > SLOP => (G::Scrolling, A::Scroll),\n"
                "    fn a_drag_scrolls_and_never_selects() {\n"
                "        let acts = run(&[down(0.0, 0.0), down(4.0, 0.05), down(30.0, 0.1), down(200.0, 0.9), UP]);\n"
                "        assert_eq!(acts, [Action::Nothing, Action::Nothing, Action::Scroll, Action::Scroll, Action::Fling]);\n"
                "    }\n"
            )
            theme_file = tmp_src / "crates" / "coiman-ide" / "src" / "ui" / "theme.rs"
            theme_file.write_text("        job.left_to_right = true;\n")
            cmd = [
                sys.executable,
                str(PATCHES_SCRIPT),
                str(tmp_src),
                "coiman-tablet",
                "Coiman IDE",
            ]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0)
            self.assertIn("touch drag on text selects like a mouse", result.stdout)
            patched = target_file.read_text()
            self.assertIn("(G::Selecting, A::PlaceCursor)", patched)
            self.assertNotIn("A::Scroll", patched)
            self.assertIn("job.halign_min_is_start = false;", theme_file.read_text())

            # Idempotent on a second run.
            result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result2.returncode, 0)
            self.assertEqual(result2.stdout.strip(), "")
            self.assertEqual(target_file.read_text(), patched)

    def test_cadcraft_command_line_tap_shows_the_soft_keyboard(self):
        # #175: the command line owns no focus, so only its own IME request can show the soft
        # keyboard; a tap on it must request one, not only an active text prompt.
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            target_file = tmp_src / "crates" / "ui-egui" / "src" / "cmdline.rs"
            target_file.parent.mkdir(parents=True, exist_ok=True)
            target_file.write_text(
                "pub fn keyboard(app: &mut CadApp, ctx: &egui::Context) {\n"
                "    let text_prompt = app.session.current_prompt().is_some();\n"
                "    if text_prompt {\n"
                "        enable_ime(app, ctx);\n"
                "    } else {\n"
                "        app.cmd.ime_on = false;\n"
                "    }\n"
                "}\n"
                "fn history(app: &mut CadApp, ui: &mut egui::Ui, canvas: Rect, bar: Rect) {\n"
                "    let z = zones(app, canvas, bar);\n"
                '    let resp = ui.interact(z.all, ui.scope_id().with("cmdline"), Sense::click_and_drag());\n'
                "}\n",
                encoding="utf-8",
            )
            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "cadcraft", "CADCraft"]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("soft keyboard while typing a command", result.stdout)
            self.assertIn("tap opens the soft keyboard", result.stdout)
            patched = target_file.read_text(encoding="utf-8")
            self.assertIn("if text_prompt || android_typing {", patched)
            self.assertIn("ui.ctx().data_mut(|d| d.insert_temp(typing, true));", patched)

            result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result2.returncode, 0)
            self.assertEqual(result2.stdout.strip(), "")
            self.assertEqual(target_file.read_text(encoding="utf-8"), patched)

    def test_wordcraft_autosave_save_in_place_patch(self):
        for rel_path, indent in (
            ("crates/ui-egui/src/chrome/title_bar.rs", "            "),
            ("crates/ui-egui/src/chrome.rs", "                            "),
        ):
            with tempfile.TemporaryDirectory() as tmp_dir:
                tmp_src = Path(tmp_dir)
                target_file = tmp_src / rel_path
                target_file.parent.mkdir(parents=True, exist_ok=True)
                target_file.write_text(
                    f"{indent}// AutoSave comes on once Save As has saved (maybe on a later frame, #94).\n"
                    f"{indent}Some(b) if b.save_as_helps() => {{\n"
                )
                cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "wordcraft", "WordCraft"]
                result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
                self.assertEqual(result.returncode, 0)
                self.assertIn("AutoSave toggle saves opened file in place", result.stdout)
                patched = target_file.read_text()
                self.assertIn("Some(crate::AutoSaveBlock::NotSavedHere) => {", patched)
                self.assertIn('app.run("file.save", json!({}))', patched)

                # Idempotent on second run
                result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
                self.assertEqual(result2.returncode, 0)
                self.assertEqual(result2.stdout.strip(), "")
                self.assertEqual(target_file.read_text(), patched)

    def test_diagramcraft_spellcheck_patch(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            target_file = tmp_src / "crates" / "dc" / "src" / "spellcheck.rs"
            target_file.parent.mkdir(parents=True, exist_ok=True)
            original_content = (
                "fn system_dict_dirs() -> Vec<PathBuf> {\n"
                "    #[cfg(target_os = \"linux\")]\n"
                "    {\n"
                "        vec![PathBuf::from(\"/usr/share/hunspell\")]\n"
                "    }\n"
                "    #[cfg(target_os = \"macos\")]\n"
                "    {\n"
                "        vec![PathBuf::from(\"/Library/Spelling\")]\n"
                "    }\n"
                "    #[cfg(windows)]\n"
                "    {\n"
                "        Vec::new()\n"
                "    }\n"
                "}\n"
            )
            target_file.write_text(original_content)

            cmd = [
                sys.executable,
                str(PATCHES_SCRIPT),
                str(tmp_src),
                "diagramcraft",
                "DiagramCraft",
            ]
            # 1. First run applies patch
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0)
            self.assertIn("Repaired upstream compile errors still present in DiagramCraft", result.stdout)
            self.assertIn("system_dict_dirs android fallback", result.stdout)

            patched_content = target_file.read_text()
            self.assertIn('#[cfg(target_os = "android")]\n    {\n        Vec::new()\n    }', patched_content)

            # 2. Second run is a silent no-op
            result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result2.returncode, 0)
            self.assertEqual(result2.stdout.strip(), "")
            self.assertEqual(target_file.read_text(), patched_content)

    def test_solidcraft_hlr_thread_stack_patch(self):
        """HLR scoped workers must use par::kernel_thread (8 MiB KERNEL_STACK)
        like every other solidcore thread, not the default stack."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            hlr_rs = tmp_src / "crates" / "kernel-solidcore" / "src" / "hlr.rs"
            hlr_rs.parent.mkdir(parents=True, exist_ok=True)
            hlr_rs.write_text(
                "                (0..count).filter_map(|_| std::thread::Builder::new().name(\"solidcraft-hlr\".into()).spawn_scoped(scope, work).ok()).collect();\n"
            )

            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "solidcraft", "SolidCraft"]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, f"STDOUT: {result.stdout}\nSTDERR: {result.stderr}")
            self.assertIn("crates/kernel-solidcore/src/hlr.rs (8 MiB stack for HLR scoped workers)", result.stdout)
            self.assertIn('crate::par::kernel_thread("solidcraft-hlr").spawn_scoped(scope, work)', hlr_rs.read_text())

            result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result2.returncode, 0)
            self.assertNotIn("8 MiB stack for HLR scoped workers", result2.stdout)

    def test_filmcraft_dual_shape_anchors(self):
        """CI builds the stable tag, local checks build main: the shapes that
        differ between the two (ExportRenderer struct/constructor, SHARED
        tuple, plane_texture body, Done-in status) must each have a variant."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            (tmp_src / "crates" / "gpu" / "src").mkdir(parents=True)
            (tmp_src / "crates" / "export" / "src").mkdir(parents=True)
            er_rs = tmp_src / "crates" / "gpu" / "src" / "export_renderer.rs"
            er_rs.write_text(
                "pub struct ExportRenderer {\n"
                "    _instance: wgpu::Instance,\n"
                '    #[expect(dead_code, reason = "kept for future frame-accuracy flows (readback fences)")]\n'
                "    device: wgpu::Device,\n"
                '    #[expect(dead_code, reason = "kept for future frame-accuracy flows (readback fences)")]\n'
                "    queue: wgpu::Queue,\n"
                "    compositor: GpuCompositor,\n"
                "}\n"
                "        static SHARED: std::sync::OnceLock<Option<(wgpu::Instance, wgpu::Device, wgpu::Queue)>> = std::sync::OnceLock::new();\n"
                "        let (instance, device, queue) = SHARED\n"
                "                Some((instance, device, queue))\n"
                "            })\n"
                "        Some(Self { _instance: instance, device, queue, compositor })\n"
                "    }\n"
            )
            # v0.21.1 stable tag has no plane_uploads counter; no Nv12 arm.
            gpu_rs = tmp_src / "crates" / "gpu" / "src" / "lib.rs"
            gpu_rs.write_text(
                "    fn plane_texture(&mut self, w: u32, h: u32, format: wgpu::TextureFormat, bytes: &[u8], bpp: u32) -> wgpu::TextureView {\n"
                '        let t = self.device.create_texture(&wgpu::TextureDescriptor {\n'
                '            label: Some("filmcraft-plane"),\n'
                '            size: wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 },\n'
                "            mip_level_count: 1,\n"
                "            sample_count: 1,\n"
                "            dimension: wgpu::TextureDimension::D2,\n"
                "            format,\n"
                "            usage: wgpu::TextureUsages::TEXTURE_BINDING | wgpu::TextureUsages::COPY_DST,\n"
                "            view_formats: &[],\n"
                "        });\n"
                "        self.queue.write_texture(\n"
                "            wgpu::TexelCopyTextureInfo { texture: &t, mip_level: 0, origin: wgpu::Origin3d::ZERO, aspect: wgpu::TextureAspect::All },\n"
                "            bytes,\n"
                "            wgpu::TexelCopyBufferLayout { offset: 0, bytes_per_row: Some(w * bpp), rows_per_image: Some(h) },\n"
                "            wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 },\n"
                "        );\n"
                "        self.uploaded_bytes += bytes.len() as u64;\n"
                "        t.create_view(&Default::default())\n"
                "    }\n"
            )
            job_rs = tmp_src / "crates" / "export" / "src" / "job.rs"
            job_rs.write_text(
                '            progress.set_status(format!("Done in {secs:.1}s"));\n'
            )

            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "filmcraft", "FilmCraft"]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, f"STDOUT: {result.stdout}\nSTDERR: {result.stderr}")
            for label in (
                "ExportRenderer surface field",
                "ExportRenderer shared adapter",
                "ExportRenderer shared return adapter",
                "ExportRenderer new with adapter",
                "GpuCompositor plane_texture pool reuse",
                "export status HW indicator and log",
            ):
                self.assertIn(label, result.stdout)
            self.assertNotIn("Uploaded textures for resident NV12", result.stdout)
            # None of the tested variants may be reported missed (other
            # patches' anchors are absent from this stub by design).
            self.assertNotIn("no ExportRenderer struct variant", result.stderr)
            self.assertNotIn("no SHARED tuple variant", result.stderr)
            self.assertNotIn("no shared-return variant", result.stderr)
            self.assertNotIn("no ExportRenderer constructor variant", result.stderr)
            self.assertNotIn("no plane_texture anchor variant", result.stderr)
            self.assertNotIn("no export-status anchor variant", result.stderr)

            er = er_rs.read_text()
            self.assertIn("    adapter: wgpu::Adapter,\n", er)
            self.assertIn("Some((instance, adapter, device, queue))", er)
            self.assertIn("Some(Self { instance, adapter, device, queue, compositor, surface: None, surface_format: None })", er)
            self.assertNotIn("shared_with_encoder", er)
            gpu = gpu_rs.read_text()
            self.assertIn("fn plane_texture_owned(", gpu)
            self.assertIn("self.uploaded_bytes += bytes.len() as u64;", gpu)
            self.assertIn('format!("Done in {secs:.1}s{hw_info}")', job_rs.read_text())

            result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result2.returncode, 0)
            for label in (
                "ExportRenderer surface field",
                "GpuCompositor plane_texture pool reuse",
                "export status HW indicator and log",
            ):
                self.assertNotIn(label, result2.stdout)

    def test_filmcraft_export_renderer_surface_anchors(self):
        """ExportRenderer surface patches must anchor on the current upstream
        shape (shared_with_encoder field, 5-tuple SHARED with offered flag)."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            er_rs = tmp_src / "crates" / "gpu" / "src" / "export_renderer.rs"
            er_rs.parent.mkdir(parents=True, exist_ok=True)
            er_rs.write_text(
                "pub struct ExportRenderer {\n"
                "    _instance: wgpu::Instance,\n"
                "    device: wgpu::Device,\n"
                "    queue: wgpu::Queue,\n"
                "    shared_with_encoder: bool,\n"
                "    compositor: GpuCompositor,\n"
                "}\n"
                "        static SHARED: std::sync::OnceLock<Option<(wgpu::Instance, wgpu::Device, wgpu::Queue, bool, bool)>> = std::sync::OnceLock::new();\n"
                "        let (instance, device, queue, shared_with_encoder, offered) = SHARED\n"
                "                Some((instance, device, queue, shared_with_encoder, open.is_some()))\n"
                "            })\n"
                "        Some(Self { _instance: instance, device, queue, shared_with_encoder, compositor })\n"
                "    }\n"
            )

            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "filmcraft", "FilmCraft"]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, f"STDOUT: {result.stdout}\nSTDERR: {result.stderr}")
            for label in (
                "ExportRenderer surface field",
                "ExportRenderer shared adapter",
                "ExportRenderer shared return adapter",
                "ExportRenderer new with adapter",
            ):
                self.assertIn(label, result.stdout)

            patched = er_rs.read_text()
            self.assertIn("    adapter: wgpu::Adapter,\n", patched)
            self.assertIn("    surface: Option<wgpu::Surface<'static>>,\n", patched)
            self.assertIn("shared_with_encoder: bool,", patched)
            self.assertIn("(wgpu::Instance, wgpu::Adapter, wgpu::Device, wgpu::Queue, bool, bool)", patched)
            self.assertIn("Some((instance, adapter, device, queue, shared_with_encoder, open.is_some()))", patched)
            self.assertIn("Some(Self { instance, adapter, device, queue, shared_with_encoder, compositor, surface: None, surface_format: None })", patched)

            result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result2.returncode, 0)
            self.assertNotIn("ExportRenderer surface field", result2.stdout)

    def test_filmcraft_plane_pool_patch(self):
        """Re-landed plane_pool: every Uploaded initializer must gain the
        textures field and plane_texture must delegate to the pooled owned
        variant. (The first attempt half-applied against v0.21.0: missing
        initializers and tuple returns at un-updated sites.) Anchor texts
        mirror crates/gpu/src/lib.rs as verified against upstream main."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            gpu_rs = tmp_src / "crates" / "gpu" / "src" / "lib.rs"
            gpu_rs.parent.mkdir(parents=True, exist_ok=True)
            gpu_rs.write_text(
                "struct Uploaded {\n"
                "    /// Y, Cb, Cr (or the RGBA texture) and the alpha plane (the dummy texture when there is none).\n"
                "    views: [wgpu::TextureView; 4],\n"
                "}\n"
                "pub struct GpuCompositor {\n"
                "    uploads: HashMap<(usize, u32, u32), Uploaded>,\n"
                "}\n"
                "impl GpuCompositor {\n"
                "    fn plane_texture(&mut self, w: u32, h: u32, format: wgpu::TextureFormat, bytes: &[u8], bpp: u32) -> wgpu::TextureView {\n"
                '        let t = self.device.create_texture(&wgpu::TextureDescriptor {\n'
                '            label: Some("filmcraft-plane"),\n'
                '            size: wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 },\n'
                "            mip_level_count: 1,\n"
                "            sample_count: 1,\n"
                "            dimension: wgpu::TextureDimension::D2,\n"
                "            format,\n"
                "            usage: wgpu::TextureUsages::TEXTURE_BINDING | wgpu::TextureUsages::COPY_DST,\n"
                "            view_formats: &[],\n"
                "        });\n"
                "        self.queue.write_texture(\n"
                "            wgpu::TexelCopyTextureInfo { texture: &t, mip_level: 0, origin: wgpu::Origin3d::ZERO, aspect: wgpu::TextureAspect::All },\n"
                "            bytes,\n"
                "            wgpu::TexelCopyBufferLayout { offset: 0, bytes_per_row: Some(w * bpp), rows_per_image: Some(h) },\n"
                "            wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 },\n"
                "        );\n"
                "        self.plane_uploads += 1;\n"
                "        self.uploaded_bytes += bytes.len() as u64;\n"
                "        t.create_view(&Default::default())\n"
                "    }\n"
                "    fn upload(&mut self) {\n"
                "                    Uploaded {\n"
                "                        views: [v.y.clone(), v.uv.clone(), dummy(), dummy()],\n"
                "                let v = self.plane_texture(w, h, wgpu::TextureFormat::Rgba8UnormSrgb, d, 4);\n"
                "                Uploaded {\n"
                "                    views: [v, dummy(), dummy(), dummy()],\n"
                "                let v = self.plane_texture(w, h, wgpu::TextureFormat::Rgba16Float, half, 8);\n"
                "                Uploaded {\n"
                "                    views: [v, dummy(), dummy(), dummy()],\n"
                "                let y = self.plane_texture(w, h, wgpu::TextureFormat::R8Unorm, &planes[0], 1);\n"
                "                let u = self.plane_texture(cw, ch, wgpu::TextureFormat::R8Unorm, &planes[1], 1);\n"
                "                let v = self.plane_texture(cw, ch, wgpu::TextureFormat::R8Unorm, &planes[2], 1);\n"
                "                let a = alpha.as_ref().map(|a| self.plane_texture(w, h, wgpu::TextureFormat::R8Unorm, a, 1));\n"
                "                let alpha_scale = if a.is_some() { 1.0 } else { 0.0 };\n"
                "                Uploaded {\n"
                "                    views: [y, u, v, a.unwrap_or_else(dummy)],\n"
                "                Uploaded {\n"
                "                    views: [y, u, v, a.unwrap_or_else(dummy)],\n"
                "                    kind: 2,\n"
                "                    code_scale,\n"
                "    }\n"
                "    fn evict_uploads(&mut self) {\n"
                "        if self.uploads.len() > 24 {\n"
                "            let mut v: Vec<(u64, (usize, u32, u32))> = self.uploads.iter().map(|(k, u)| (u.last_used, *k)).collect();\n"
                "            v.sort_unstable();\n"
                "            for (_, k) in v.into_iter().take(self.uploads.len() - 24) {\n"
                "                self.uploads.remove(&k);\n"
                "            }\n"
                "        }\n"
                "    }\n"
                "}\n"
                "fn init() {\n"
                "        let c = GpuCompositor {\n"
                "            uploads: HashMap::new(),\n"
                "        };\n"
                "}\n"
            )

            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "filmcraft", "FilmCraft"]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, f"STDOUT: {result.stdout}\nSTDERR: {result.stderr}")
            for label in (
                "struct Uploaded textures field",
                "GpuCompositor plane_pool field",
                "GpuCompositor plane_pool init",
                "GpuCompositor plane_texture pool reuse",
                "Uploaded textures for resident NV12",
                "Uploaded textures for Rgba8",
                "Uploaded textures for RgbaF32",
                "Uploaded textures for Yuv8",
                "Uploaded textures for Yuv16",
                "bound texture upload cache and recycle textures into plane_pool",
            ):
                self.assertIn(label, result.stdout)
            # No pool anchor may be reported missed (other patches' anchors are
            # absent from this stub by design and may warn).
            self.assertNotIn("plane_pool", result.stderr)
            self.assertNotIn("Uploaded textures", result.stderr)
            self.assertNotIn("struct Uploaded", result.stderr)

            patched = gpu_rs.read_text()
            self.assertIn("textures: [Option<(u32, u32, wgpu::TextureFormat, wgpu::Texture)>; 4],", patched)
            self.assertIn("plane_pool: Vec::new(),", patched)
            self.assertIn("fn plane_texture_owned(", patched)
            self.assertIn("self.plane_pool.push((w, h, fmt, tex, view));", patched)
            # every Uploaded initializer carries a textures field
            self.assertEqual(patched.count("textures: ["), 6)
            self.assertIn("a.as_ref().and_then(|(t, _)| t.clone())", patched)

            # Idempotent on re-run
            result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result2.returncode, 0)
            self.assertNotIn("plane_pool", result2.stdout)

    def test_filmcraft_platform_rayon_ndk_patch(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            target_cargo = tmp_src / "crates" / "platform" / "Cargo.toml"
            target_cargo.parent.mkdir(parents=True, exist_ok=True)
            (tmp_src / "crates" / "platform" / "src").mkdir(parents=True, exist_ok=True)
            original_content = (
                '[package]\nname = "filmcraft-platform"\n\n'
                '[target.\'cfg(target_os = "linux")\'.dependencies]\nlibloading = "0.8"\n\n'
                '[dependencies]\n'
            )
            target_cargo.write_text(original_content)

            cmd = [
                sys.executable,
                str(PATCHES_SCRIPT),
                str(tmp_src),
                "filmcraft",
                "FilmCraft",
            ]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, f"STDOUT: {result.stdout}\nSTDERR: {result.stderr}")
            patched_content = target_cargo.read_text()
            self.assertIn('rayon = { workspace = true }', patched_content)
            self.assertIn('ndk = { version = "0.9"', patched_content)

    def test_photocraft_cursor_and_persistence_patches(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            mem_system = tmp_src / "crates" / "raster" / "src" / "memory" / "system.rs"
            tool_cursor = tmp_src / "crates" / "ui-egui" / "src" / "canvas" / "tool_cursor.rs"
            last_brush = tmp_src / "crates" / "ui-egui" / "src" / "last_brush.rs"
            tool_memory = tmp_src / "crates" / "ui-egui" / "src" / "tool_memory.rs"
            app_rs = tmp_src / "crates" / "ui-egui" / "src" / "app.rs"
            for f in (mem_system, tool_cursor, last_brush, tool_memory, app_rs):
                f.parent.mkdir(parents=True, exist_ok=True)

            mem_system.write_text(
                '#[cfg(target_os = "linux")]\nmod a {}\n'
                '#[cfg(not(any(target_os = "linux", windows, target_os = "macos")))] fn b() {}\n'
                '#[cfg(target_os = "linux")] fn c() {}\n'
                '#[cfg(not(target_os = "linux"))] fn d() {}\n'
                '#[cfg(target_os = "linux")] mod linux {\n'
                '        let (cgroup_ram, cgroup_swap) = match cgroup_limits(proc_root, sys_root) {\n'
                '            CgroupLimits::NotConstrained => (None, None),\n'
                '            CgroupLimits::Limited { ram, swap } => (ram, swap),\n'
                '            CgroupLimits::Unreadable => return SystemMemory { available_ram: Some(0), swap_free: Some(0), commit_headroom: None, constraint_unreadable: true },\n'
                '        };\n'
                '}\n'
            )

            tool_cursor.write_text(
                'fn native(ctx: &egui::Context) -> bool {\n'
                '    cfg!(not(target_arch = "wasm32")) && ctx.viewport_id() == egui::ViewportId::ROOT && !scaled_wayland(ctx)\n'
                '}\n'
            )
            last_brush.write_text(
                'pub fn persist(app: &mut PhotocraftApp, ctx: &egui::Context) {\n'
                '    if !ctx.input(|i| i.pointer.any_down()) {\n'
                '        photocraft_engine::brush_cmds::remember_brush(&mut app.session);\n'
                '    }\n'
                '}\n'
            )
            tool_memory.write_text(
                '    persist_brushes(app);\n'
                '    if app.prefs_rt.tool_options.as_ref() == Some(&app.ui.tool_options) {\n'
                '        return;\n'
                '    }\n'
                '    app.prefs_rt.tool_options = Some(app.ui.tool_options.clone());\n'
                '    let now = changed(&app.ui.tool_options);\n'
                '    if app.session.prefs().tool_options != now {\n'
                '        app.session.prefs.edit(|p| p.tool_options = now);\n'
                '    }\n'
                '}\n'
                'fn persist_brushes(app: &mut PhotocraftApp) {\n'
                '    let (owner, brushes) = (saved_owner(app), &app.ui.tool_brushes);\n'
                '    if app.prefs_rt.tool_brushes.as_ref().is_some_and(|(o, b)| *o == owner && b == brushes) {\n'
                '        return;\n'
                '    }\n'
                '    let old = app.session.prefs().tool_brushes.get("brushes").and_then(Value::as_object).cloned().unwrap_or_default();\n'
                '    let mut saved = Map::new();\n'
                '    for (tool, brush) in brushes {\n'
                '        // The owner\'s brush is the session brush, remembered as `last_brush`.\n'
                '        if *tool == owner {\n'
                '            continue;\n'
                '        }\n'
                '        let Ok(Value::String(key)) = serde_json::to_value(tool) else { continue };\n'
                '        if let Some(v) = photocraft_engine::brush_cmds::remembered_settings(brush).or_else(|| old.get(&key).cloned()) {\n'
                '            saved.insert(key, v);\n'
                '        }\n'
                '    }\n'
                '    // Nothing to remember while the Brush owns the session brush and no other tool has its own.\n'
                '    let now = match serde_json::to_value(owner) {\n'
                '        Ok(o) if !saved.is_empty() || owner != Tool::Brush => json!({"owner": o, "brushes": saved}),\n'
                '        _ => Value::Null,\n'
                '    };\n'
                '    app.prefs_rt.tool_brushes = Some((owner, brushes.clone()));\n'
                '    if app.session.prefs().tool_brushes != now {\n'
                '        app.session.prefs.edit(|p| p.tool_brushes = now);\n'
                '    }\n'
                '}\n'
            )
            app_rs.write_text(
                'impl eframe::App for PhotocraftApp {\n'
                '    fn on_exit(&mut self) {\n'
                '        let _ = tool_memory::save_on_exit(self);\n'
                '    }\n'
                '}\n'
            )

            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "photocraft", "PhotoCraft"]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, f"STDOUT: {result.stdout}\nSTDERR: {result.stderr}")
            mem_patched = mem_system.read_text()
            self.assertNotIn('#[cfg(target_os = "linux")]', mem_patched)
            self.assertNotIn('#[cfg(not(target_os = "linux"))]', mem_patched)
            self.assertEqual(mem_patched.count('#[cfg(any(target_os = "linux", target_os = "android"))]'), 3)
            self.assertIn('if cfg!(target_os = "android")', mem_patched)
            self.assertIn('target_os = "android"', tool_cursor.read_text())
            self.assertIn("ctx.request_repaint()", last_brush.read_text())
            self.assertIn("fn persist_brushes(app: &mut PhotocraftApp, ctx: &egui::Context)", tool_memory.read_text())
            self.assertEqual(tool_memory.read_text().count("ctx.request_repaint()"), 2)
            self.assertIn("pub fn flush_persistence(&mut self)", app_rs.read_text())

            # Idempotent on re-run
            result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result2.returncode, 0)
            self.assertEqual(result2.stdout.strip(), "")

    def test_vectorcraft_modal_popup_sublayer_patch(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            modal_rs = tmp_src / "crates" / "ui-egui" / "src" / "dialogs" / "modal.rs"
            modal_rs.parent.mkdir(parents=True, exist_ok=True)
            modal_rs.write_text(
                "    let shown = egui::Window::new(title)\n"
                "        .id(id)\n"
                "        .order(egui::Order::Foreground)\n"
                "        .show(ctx, add)?;\n"
                "    keep_rest(ctx, id, shown.response.rect.height());\n"
                "    shown.inner\n"
            )

            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "vectorcraft", "VectorCraft"]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, f"STDOUT: {result.stdout}\nSTDERR: {result.stderr}")
            self.assertIn("keep modal popups above modal dialog", result.stdout)
            patched = modal_rs.read_text()
            self.assertIn("layer.open_popups.iter()", patched)
            self.assertIn("ctx.set_sublayer(dialog_layer, popup_layer);", patched)

            # Idempotent on re-run
            result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result2.returncode, 0)
            self.assertEqual(result2.stdout.strip(), "")

    def test_vectorcraft_two_finger_rotation_and_scrolling_patches(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            input_rs = tmp_src / "crates" / "ui-egui" / "src" / "canvas" / "input.rs"
            view_rs = tmp_src / "crates" / "ui-egui" / "src" / "canvas" / "view.rs"
            input_rs.parent.mkdir(parents=True, exist_ok=True)
            input_rs.write_text(
                "    if resp.hovered() {\n"
                "        if (factor - 1.0).abs() > 1e-6\n"
                "            && let (Some(p), Some(vm)) = (hover, app.view_mut())\n"
                "        {\n"
                "            zoom_about(vm, rect, p, vm.zoom * factor);\n"
                "        }\n"
                "        if scroll != egui::Vec2::ZERO {\n"
                "            scroll_view(app, ui, scroll);\n"
                "        }\n"
                "        if let Some(p) = hover\n"
                "            && let Some(deg) = trackpad_turn(ui, app.session.prefs.trackpad_rotate_view)\n"
                "            && let Some(vm) = app.view_mut()\n"
                "        {\n"
                "            rotate_about(vm, rect, p, deg);\n"
                "        }\n"
                "    }\n"
            )
            view_rs.write_text(
                "    let (deg, now) = ui.input(|i| {\n"
                "        let rad: f32 =\n"
                "            if i.multi_touch().is_some() { 0.0 } else { i.events.iter().map(|e| if let egui::Event::Rotate(r) = e { *r } else { 0.0 }).sum() };\n"
                "        (f64::from(rad).to_degrees(), i.time)\n"
                "    });\n"
                "    let turn = if t.turning {\n"
                "        Some(deg)\n"
                "    } else if t.total.abs() >= ROTATE_DEAD_ZONE {\n"
                "        t.turning = true;\n"
                "        Some(t.total)\n"
                "    } else {\n"
                "        None\n"
                "    };\n"
                "                } else if *unit == egui::MouseWheelUnit::Point || !animate {\n"
                "                    zoom *= (f64::from(d.y) * WHEEL_ZOOM).exp();\n"
                "                    scroll.x += d.x;\n"
                "                } else {\n"
            )

            cmd = [shutil.which("bash"), str(SCROLLING_SCRIPT), str(tmp_src), "vectorcraft", "VectorCraft"]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, f"STDOUT: {result.stdout}\nSTDERR: {result.stderr}")
            self.assertIn("touch rotation and zoom pivot", result.stdout)
            self.assertIn("touch rotation recognition", result.stdout)
            self.assertIn("touch rotation responsiveness", result.stdout)
            self.assertIn("trackpad/touch 2-finger panning", result.stdout)

            patched_input = input_rs.read_text()
            self.assertIn("let pivot = hover.or_else(|| pointer.interact_pos())", patched_input)
            self.assertIn("rotate_about(vm, rect, pivot, deg);", patched_input)

            patched_view = view_rs.read_text()
            self.assertIn("t.turning || cfg!(target_os = \"android\")", patched_view)
            self.assertIn("*source == egui::MouseWheelSource::Trackpad || cfg!(target_os = \"android\")", patched_view)

            # Idempotent on re-run
            result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result2.returncode, 0)
            self.assertEqual(result2.stdout.strip(), "")
    def test_materialcraft_two_finger_pan_scrolling_patch(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            cam_rs = tmp_src / "crates" / "ui-egui" / "src" / "graph" / "graph_camera.rs"
            cam_rs.parent.mkdir(parents=True, exist_ok=True)
            cam_rs.write_text(
                "    /// Zoom around the pointer by the wheel or a pinch. `zoom_direction` is -1 for inverted zoom.\n"
                "    pub(crate) fn zoom_from_input(&mut self, ui: &Ui, view: Rect, zoom_direction: f32) {\n"
                "        const PINCH_TO_SCROLL_POINTS: f32 = 200.0;\n"
                "        const ZOOM_PER_SCROLL_POINT: f32 = 0.0025;\n"
                "\n"
                "        self.zoom = self.zoom.clamp(crate::state::GraphCamera::ZOOM.0, crate::state::GraphCamera::ZOOM.1);\n"
                "        if !ui.rect_contains_pointer(view) {\n"
                "            return;\n"
                "        }\n"
                "\n"
                "        let Some(pointer) = ui.input(|input| input.pointer.hover_pos()).filter(|pointer| view.contains(*pointer)) else { return };\n"
                "\n"
                "        let scroll = zoom_direction * ui.input(|input| input.smooth_scroll_delta.y + input.zoom_delta().ln() * PINCH_TO_SCROLL_POINTS);\n"
                "        if scroll.is_finite() && scroll != 0.0 {\n"
                "            let before = self.to_graph(pointer);\n"
                "            self.zoom = (self.zoom * (scroll * ZOOM_PER_SCROLL_POINT).exp()).clamp(crate::state::GraphCamera::ZOOM.0, crate::state::GraphCamera::ZOOM.1);\n"
                "            self.pan = before.to_vec2() - (pointer - self.origin) / self.zoom;\n"
                "        }\n"
                "    }\n"
            )

            cmd = [shutil.which("bash"), str(SCROLLING_SCRIPT), str(tmp_src), "materialcraft", "MaterialCraft"]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, f"STDOUT: {result.stdout}\nSTDERR: {result.stderr}")
            self.assertIn("two-finger pan and touch zoom pivot", result.stdout)
            patched = cam_rs.read_text()
            self.assertIn("egui::MouseWheelSource::Trackpad", patched)
            self.assertIn("self.pan -= pan_delta / self.zoom;", patched)

            # Idempotent on re-run
            result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result2.returncode, 0)
            self.assertEqual(result2.stdout.strip(), "")

        # Also verify the release-commit (65f7bfd3) 2-argument zoom_from_input + gesture.rs
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            cam_rs = tmp_src / "crates" / "ui-egui" / "src" / "graph" / "graph_camera.rs"
            gesture_rs = tmp_src / "crates" / "ui-egui" / "src" / "graph" / "gesture.rs"
            cam_rs.parent.mkdir(parents=True, exist_ok=True)
            cam_rs.write_text(
                "    pub(crate) fn zoom_from_input(&mut self, ui: &Ui, view: Rect) {\n"
                "        self.zoom = self.zoom.clamp(crate::state::GraphCamera::ZOOM.0, crate::state::GraphCamera::ZOOM.1);\n"
                "        if !ui.rect_contains_pointer(view) {\n"
                "            return;\n"
                "        }\n"
                "\n"
                "        let Some(pointer) = ui.input(|input| input.pointer.hover_pos()).filter(|pointer| view.contains(*pointer)) else { return };\n"
                "\n"
                "        let scroll = ui.input(|input| input.smooth_scroll_delta.y + input.zoom_delta().ln() * 200.0);\n"
                "        if scroll.is_finite() && scroll != 0.0 {\n"
                "            let before = self.to_graph(pointer);\n"
                "            self.zoom = (self.zoom * (scroll * 0.0025).exp()).clamp(crate::state::GraphCamera::ZOOM.0, crate::state::GraphCamera::ZOOM.1);\n"
                "            self.pan = before.to_vec2() - (pointer - self.origin) / self.zoom;\n"
                "        }\n"
                "    }\n"
            )
            gesture_rs.write_text(
                "pub(crate) fn cancelled(ui: &Ui) -> bool {\n"
                "    ui.input(|input| !input.focused || input.key_pressed(egui::Key::Escape))\n"
                "}\n"
            )

            cmd = [shutil.which("bash"), str(SCROLLING_SCRIPT), str(tmp_src), "materialcraft", "MaterialCraft"]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, f"STDOUT: {result.stdout}\nSTDERR: {result.stderr}")
            self.assertIn("two-finger pan and touch zoom pivot, v1", result.stdout)
            self.assertIn("cancel drag on multi-touch/PointerGone", result.stdout)
            self.assertIn("self.pan -= pan_delta / self.zoom;", cam_rs.read_text())
            self.assertIn("egui::Event::PointerGone", gesture_rs.read_text())

            result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result2.returncode, 0)
            self.assertEqual(result2.stdout.strip(), "")

    def test_wordcraft_font_dirs_include_craft_font_store(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            names_rs = tmp_src / "crates" / "fonts" / "src" / "fontdb" / "names.rs"
            names_rs.parent.mkdir(parents=True, exist_ok=True)
            names_rs.write_text(
                '        dirs.extend(["/run/host/fonts", "/run/host/local-fonts", "/run/host/user-fonts", "/run/host/user-fonts-legacy"].map(Into::into));\n'
            )

            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "wordcraft", "WordCraft"]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0)
            self.assertIn("system and user font directories", result.stdout)
            patched = names_rs.read_text()
            self.assertIn("/system/fonts", patched)
            self.assertIn('std::env::var_os("CRAFT_FONT_STORE")', patched)

            result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result2.returncode, 0)
            self.assertEqual(result2.stdout.strip(), "")

    def test_figcraft_android_font_dirs_patch(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            fontdb_rs = tmp_src / "crates" / "text" / "src" / "fontdb.rs"
            fontdb_rs.parent.mkdir(parents=True, exist_ok=True)
            fontdb_rs.write_text(
                '    #[cfg(all(unix, not(target_os = "macos")))]\n'
                "    {\n"
                "        // The standard folders, the user's (`~/.fonts`, `$XDG_DATA_HOME/fonts`), `$XDG_DATA_DIRS`\n"
                "        // and those fontconfig names (NixOS and Guix keep fonts only there).\n"
                "        v.extend(craft_font_catalog::font_dirs(&craft_font_catalog::FontEnv::from_process()));\n"
                "    }\n"
                "    // Fonts any Craft app downloaded into the suite's font store (a download being installed is a\n"
                "    // `.part` file, which the walk skips).\n"
                '    #[cfg(not(target_arch = "wasm32"))]\n'
                "    v.extend(craft_font_catalog::font_store_dir(&craft_font_catalog::FontEnv::from_process()));\n"
            )

            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "figcraft", "FigCraft"]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, f"STDOUT: {result.stdout}\nSTDERR: {result.stderr}")
            self.assertIn("Android font_dirs/font_store_dir", result.stdout)
            patched = fontdb_rs.read_text()
            self.assertIn("env.os = craft_font_catalog::Os::Unix;", patched)

            result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result2.returncode, 0)
            self.assertEqual(result2.stdout.strip(), "")

    def test_topbar_modifiers_settings_ui_across_all_seven_apps(self):
        cases = [
            (
                "photocraft",
                "PhotoCraft",
                "crates/ui-egui/src/prefs/prefs_ui/fields.rs",
                '    egui::Grid::new(("prefs-grid", section)).num_columns(2).spacing([14.0, 7.0]).show(ui, |ui| field_rows(ui, section, obj, keys, lang));\n}',
            ),
            (
                "vectorcraft",
                "VectorCraft",
                "crates/ui-egui/src/prefs_dialog.rs",
                '        }\n        found_paint(ui, d, mark);\n    }\n}',
            ),
            (
                "designcraft",
                "DesignCraft",
                "crates/ui-egui/src/dialogs.rs",
                '                        translated_combo(&lang, ui, d, "toolsColumns", &[("single", "Single Column"), ("double", "Double Column")])\n                            .labelled_by(name.id);\n                    });',
            ),
            (
                "wordcraft",
                "WordCraft",
                "crates/ui-egui/src/options.rs",
                '    ui.checkbox(&mut app.ui.font_download_notice, tl!("Tell me when a document\'s missing fonts can be downloaded"));\n    default_app_button(app, ui);',
            ),
            (
                "gridcraft",
                "GridCraft",
                "crates/ui-egui/src/backstage/options.rs",
                '    ui.add_space(18.0);\n    section(ui, lang, "Options|Editing");',
            ),
            (
                "deckcraft",
                "DeckCraft",
                "crates/ui-egui/src/dialogs/body.rs",
                '        let _ = ui.add(egui::TextEdit::singleline(&mut app.session.prefs.author)).labelled_by(label.id);\n    });\n    let (ok, cancel) = buttons(ui, "Done");',
            ),
            (
                "tracedraw",
                "TraceDraw",
                "apps/tracedraw/src/ui/options.rs",
                '        ui.vertical(|ui| {\n            crate::ui::chrome::section(ui, &tr("options.other"));',
            ),
        ]
        script = ROOT / "lib" / "topbar_modifiers.sh"
        for app, title, rel, sample in cases:
            with self.subTest(app=app), tempfile.TemporaryDirectory() as tmp_dir:
                tmp_src = Path(tmp_dir)
                target = tmp_src / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(sample)
                ui_root = tmp_src / ("apps/tracedraw/src" if app == "tracedraw" else "crates/ui-egui/src")
                (ui_root / "lib.rs").write_text("")
                res = subprocess.run([shutil.which("bash"), str(script), str(tmp_src), app, title], capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn("topbar_modifiers::settings_ui", target.read_text())
                self.assertTrue((ui_root / "topbar_symbols1.ttf").is_file())
                self.assertTrue((ui_root / "topbar_symbols2.ttf").is_file())

    def test_photocraft_toolbar_footer_layout_guards_missing_region_versions_fn(self):
        """Ensure toolbar.rs only calls toolbar_footer_layout when region_versions.rs defines it."""
        old_region_versions = (
            "pub(crate) fn toolbar_footer(app: &PhotocraftApp) -> u64 {\n"
            "    let quick_mask = super::toolbar::QuickMaskState::of(app);\n"
            "    let place = (app.session.active().is_some(), app.services.files.is_some(), crate::menus::is_enabled(app, super::toolbar::PLACE_IMAGE));\n"
            "    chrome(app, (colours(app), quick_mask, app.ui.view.screen_mode, place))\n"
            "}\n"
        )
        new_region_versions = (
            "pub(crate) fn toolbar_footer(app: &PhotocraftApp) -> u64 {\n"
            "    let quick_mask = super::toolbar::QuickMaskState::of(app);\n"
            "    let place = (app.session.active().is_some(), app.services.files.is_some(), crate::menus::is_enabled(app, super::toolbar::PLACE_IMAGE), true);\n"
            "    chrome(app, (colours(app), quick_mask, app.ui.view.screen_mode, place))\n"
            "}\n"
        )
        old_toolbar = (
            "    let version = super::region_versions::toolbar_footer(app);\n"
            "    let props = FooterProps { version, columns: rail.columns, measuring, app };\n"
            "    let _ = MemoView::new(\"photocraft.toolbar_footer\", props, |props: &mut FooterProps<\'_>, ui: &mut egui::Ui| {\n"
            "        footer_now(props.app, ui, props.columns, props.measuring)\n"
            "    })\n"
            "    .show(ui);\n"
        )

        # Older upstream where toolbar_footer anchor matches -> toolbar_footer_layout is injected and called.
        with tempfile.TemporaryDirectory() as tmp_dir:
            src = Path(tmp_dir)
            rv = src / "crates/ui-egui/src/panels/region_versions.rs"
            tb = src / "crates/ui-egui/src/panels/toolbar.rs"
            rv.parent.mkdir(parents=True, exist_ok=True)
            rv.write_text(old_region_versions)
            tb.write_text(old_toolbar)
            res = subprocess.run(
                [sys.executable, str(PATCHES_SCRIPT), str(src), "photocraft", "PhotoCraft"],
                capture_output=True, text=True, shell=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("fn toolbar_footer_layout(", rv.read_text())
            self.assertIn("super::region_versions::toolbar_footer_layout(app)", tb.read_text())

        # v0.25.0+ upstream where toolbar_footer anchor drifted -> falls back to toolbar_footer(app).
        with tempfile.TemporaryDirectory() as tmp_dir:
            src = Path(tmp_dir)
            rv = src / "crates/ui-egui/src/panels/region_versions.rs"
            tb = src / "crates/ui-egui/src/panels/toolbar.rs"
            rv.parent.mkdir(parents=True, exist_ok=True)
            rv.write_text(new_region_versions)
            tb.write_text(old_toolbar)
            res = subprocess.run(
                [sys.executable, str(PATCHES_SCRIPT), str(src), "photocraft", "PhotoCraft"],
                capture_output=True, text=True, shell=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertNotIn("fn toolbar_footer_layout(", rv.read_text())
            tb_out = tb.read_text()
            self.assertNotIn("toolbar_footer_layout", tb_out)
            self.assertIn("super::region_versions::toolbar_footer(app)", tb_out)

    def test_topbar_modifiers_custom_rows_page_does_not_use_unimported_section(self):
        """Ensure custom_rows.rs topbarButtons page uses plain Ui widgets instead of unimported Section."""
        script = ROOT / "lib" / "topbar_modifiers.sh"
        script_text = script.read_text(encoding="utf-8")
        self.assertNotIn('Section::new("Topbar Buttons")', script_text)

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            ui_root = tmp_src / "crates" / "ui-egui" / "src"
            custom_rows = ui_root / "prefs" / "prefs_ui" / "custom_rows.rs"
            dialogs = ui_root / "prefs" / "prefs_ui" / "dialogs.rs"
            custom_rows.parent.mkdir(parents=True, exist_ok=True)
            (ui_root / "lib.rs").write_text("")
            custom_rows.write_text(
                "    fn page(&mut self, ui: &mut egui::Ui, page: &str, draft: &mut SettingsDraft) -> bool {\n"
                "        false\n"
                "    }\n"
            )
            dialogs.write_text(
                "    let pages: Vec<PageInfo> = StandardPage::ALL.into_iter().map(StandardPage::info).collect();\n"
                '    let doc = doc.pages(pages).rules(rules(app.ctx())).custom_page("cursors");\n'
            )
            res = subprocess.run(
                [shutil.which("bash"), str(script), str(tmp_src), "photocraft", "PhotoCraft"],
                capture_output=True, text=True, shell=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            out = custom_rows.read_text(encoding="utf-8")
            self.assertIn('if page == "topbarButtons"', out)
            self.assertIn('ui.heading("Topbar Buttons")', out)
            self.assertIn("crate::topbar_modifiers::settings_ui(ui);", out)
            self.assertNotIn("Section::new(", out)

    def test_figcraft_layers_touch_drop_patch(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            layers_rs = tmp_src / "crates" / "ui-egui" / "src" / "panels" / "layers.rs"
            layers_rs.parent.mkdir(parents=True, exist_ok=True)
            layers_rs.write_text(
                "fn pages() {\n"
                "    let dragging: Option<NodeId> = ui.data(|d| d.get_temp(layer_drag_id()));\n"
                "    let pointer = ui.input(|i| i.pointer.hover_pos());\n"
                "}\n"
                "fn layers() {\n"
                "            let clip = ui.clip_rect();\n"
                "            let over = dragging.is_some() && ui.input(|i| i.pointer.hover_pos()).is_some_and(|p| r.contains(p) && clip.contains(p));\n"
                "            // What is inside the dragged layers, and inside an instance, takes no drop.\n"
                "            refused |= over\n"
                "                && (doc.ancestors(row.id).iter().any(|a| moving.contains(a))\n"
                "                    || n.parent.is_some_and(|p| figcraft_engine::components::structure_locked(&doc, p)));\n"
                "            if dragging.is_some()\n"
                "                && !blocked(row.id)\n"
                "                && let Some(p) = ui.input(|i| i.pointer.hover_pos())\n"
                "                && r.contains(p)\n"
                "                && clip.contains(p)\n"
                "            {}\n"
                "}\n"
            )

            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "figcraft", "FigCraft"]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, f"STDOUT: {result.stdout}\nSTDERR: {result.stderr}")
            self.assertIn("touch drop onto pages", result.stdout)
            self.assertIn("touch drop in layer hierarchy", result.stdout)
            patched = layers_rs.read_text()
            self.assertEqual(patched.count("i.pointer.interact_pos()"), 2)

            # Idempotent on re-run
            result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result2.returncode, 0)
            self.assertEqual(result2.stdout.strip(), "")

    def test_transit_android_libc_and_note_out_patch(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            rt_toml = tmp_src / "crates" / "rt" / "Cargo.toml"
            note_rs = tmp_src / "crates" / "vst3-host" / "src" / "ffi" / "note_out.rs"
            rt_toml.parent.mkdir(parents=True, exist_ok=True)
            note_rs.parent.mkdir(parents=True, exist_ok=True)
            rt_toml.write_text(
                '[target.\'cfg(any(target_os = "linux", target_os = "macos"))\'.dependencies]\nlibc = "=0.2.190"\n'
            )
            note_rs.write_text(
                "        out.values = OutValues::Controller { number: c.controlNumber, value: c.value };\n"
            )

            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "transit", "Transit"]
            res = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn('target_os = "android"', rt_toml.read_text())
            self.assertIn("value: c.value as i8", note_rs.read_text())

            res2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res2.returncode, 0)
            self.assertEqual(res2.stdout.strip(), "")

    def test_prowave_unclosed_match_arms_patch(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            main_rs = tmp_src / "crates" / "prowave-app" / "src" / "main.rs"
            menus_rs = tmp_src / "crates" / "prowave-app" / "src" / "menus.rs"
            main_rs.parent.mkdir(parents=True, exist_ok=True)
            main_rs.write_text(
                "    /// The track whose Deepwater window is open.\n"
                "    pub show_deepwater: Option<usize>,\n"
                "    /// View > Show Colors: the colours window (Tinge).\n"
                "    pub show_colors: bool,\n"
                "    /// The track whose Deepwater window is open.\n"
                "    pub show_deepwater: Option<usize>,\n"
                "            show_deepwater: None,\n"
                "            show_colors: false,\n"
                "\n"
                "            show_deepwater: None,\n"
                '        "tideswing" | "riptide" => {\n'
                '            let kind = if kind == "riptide" {\n'
                '                FxKind::FreqShift\n'
                '            } else {\n'
                '                FxKind::AutoPan\n'
                '        "tideswing" | "riptide" | "breakwater" | "whitecap" => {\n'
            )
            menus_rs.write_text(
                "/// Logic's default key commands for the entries this app implements.\n"
                "\n"
                "pub(crate) fn shortcut(label: &str) -> Option<KeyboardShortcut> {\n"
                "\n"
                "pub(crate) fn shortcut_of(label: &str) -> Option<KeyboardShortcut> {\n"
                "    shortcut(label)\n"
                "}\n"
                "/// Logic's default key commands for the entries this app implements (the older ones; `helm.rs`\n"
                "/// has the others).\n"
                "fn shortcut(label: &str) -> Option<KeyboardShortcut> {\n"
                '        "Split at Playhead" => {\n'
                '            crate::region_edit::can_split(p, &s.tracks) || crate::waterline::can_split(p, &s.tracks)\n'
                '        "Split at Playhead" => crate::region_edit::can_split(p, &s.tracks),\n'
            )
            tracks_rs = tmp_src / "crates" / "prowave-app" / "src" / "tracks_area.rs"
            tracks_rs.write_text(
                "    ] {\n"
                "        g.line_segment([at + a, at + b], stroke(c));\n"
                "    }\n"
                "fn draw_solo_tool(g: &Painter, at: Pos2, c: Color32) {}\n"
                "        if i == 0 && v.tool == TrackTool::Marquee {\n"
                "            draw_marquee_tool(g, icon_at, TEXT);\n"
                "        if i == 0 && v.tool == TrackTool::Solo {\n"
                "        }\n"
                "            // The Marquee tool works on time, not on regions: they are not clicked or dragged.\n"
                "            if v.tool == TrackTool::Marquee {\n"
                "\n"
                "            // Eddy: the loop's repeats, and the handle that drags them out of the region's right\n"
            )

            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "prowave", "ProWave"]
            res = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("crates/prowave-app/src/main.rs", res.stdout)
            self.assertIn("crates/prowave-app/src/menus.rs", res.stdout)
            self.assertIn("crates/prowave-app/src/tracks_area.rs", res.stdout)
            self.assertIn("// Repaired duplicated arm header left open upstream", main_rs.read_text())
            self.assertEqual(main_rs.read_text().count("pub show_deepwater:"), 1)
            self.assertEqual(main_rs.read_text().count("show_deepwater: None,"), 1)
            self.assertEqual(main_rs.read_text().count('"tideswing" | "riptide"'), 1)
            self.assertEqual(menus_rs.read_text().count("pub(crate) fn shortcut("), 1)
            self.assertEqual(menus_rs.read_text().count("\nfn shortcut("), 0)
            self.assertEqual(menus_rs.read_text().count('"Split at Playhead"'), 1)
            self.assertIn("        }\n", menus_rs.read_text())
            self.assertIn("        } else if i == 0 && v.tool == TrackTool::Solo {\n", tracks_rs.read_text())
            self.assertIn("            if v.tool == TrackTool::Marquee {\n                continue;\n            }\n", tracks_rs.read_text())

            res2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res2.returncode, 0)
            self.assertEqual(res2.stdout.strip(), "")

    def test_photocraft_quick_export_cadcraft_scale_and_gridcraft_options_patches(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            export_dlg = tmp_src / "crates" / "ui-egui" / "src" / "dialogs" / "export_dialog.rs"
            export_dlg.parent.mkdir(parents=True, exist_ok=True)
            export_dlg.write_text(
                'fn quick_export(app: &mut PhotocraftApp, p: Value) -> Result<Value, String> {\n'
                '    let r = app.run("file.export.quickExport", p)?;\n'
                '    let template = "Exported {path}";\n'
                '    app.ui.status = crate::i18n::fmt(tl!(template), &[("path", r["path"].as_str().unwrap_or_default())]);\n'
                '    Ok(r)\n'
                '}\n'
            )
            res = subprocess.run([sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "photocraft", "PhotoCraft"], capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("app.services.write.as_mut()", export_dlg.read_text())

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            opt_dlg = tmp_src / "crates" / "ui-egui" / "src" / "options" / "dialog.rs"
            opt_dlg.parent.mkdir(parents=True, exist_ok=True)
            opt_dlg.write_text(
                "            ui.set_width(WIDTH);\n"
                "            for n in [75u16, 100, 125, 150, 175, 200, 250, 300] {\n"
            )
            res = subprocess.run([sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "cadcraft", "CADCraft"], capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res.returncode, 0, res.stderr)
            txt = opt_dlg.read_text()
            self.assertIn("clamp(260.0, WIDTH)", txt)
            self.assertIn("[50u16, 75, 100", txt)

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            gc_opt = tmp_src / "crates" / "ui-egui" / "src" / "backstage" / "options.rs"
            gc_opt.parent.mkdir(parents=True, exist_ok=True)
            gc_opt.write_text(
                '                for l in i18n::Language::for_picker() {\n'
                '                    if ui.selectable_label(l == lang, l.name()).clicked() {\n'
                '                        app.run_or_alert("app.language.set", json!({"language": l.code()}));\n'
                '                    }\n'
                '                }\n'
                '            })\n'
                '            .response\n'
                '            .labelled_by(label.id);\n'
                '        ui.end_row();\n'
                '    });\n'
                '}\n'
            )
            res = subprocess.run([sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "gridcraft", "GridCraft"], capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn('view.interfaceScale', gc_opt.read_text())

    def test_deckcraft_wordcraft_effectcraft_v074_patches(self):
        """Ensure DeckCraft Android fonts, EffectCraft tap-to-apply, and WordCraft narrow export patches apply."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            dc_fontdb = tmp_src / "crates" / "fonts" / "src" / "fontdb.rs"
            dc_fontdb.parent.mkdir(parents=True, exist_ok=True)
            dc_fontdb.write_text('        dirs.extend(["/run/host/fonts", "/run/host/local-fonts", "/run/host/user-fonts"].map(Into::into));\n')
            res = subprocess.run([sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "deckcraft", "DeckCraft"], capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("/system/fonts", dc_fontdb.read_text())
            self.assertIn("/storage/emulated/0/Fonts", dc_fontdb.read_text())

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            fx = tmp_src / "crates" / "ui-egui" / "src" / "panels" / "effects_presets.rs"
            fx.parent.mkdir(parents=True, exist_ok=True)
            fx.write_text(
                '    if resp.clicked() {\n'
                '        nav_click(&ctx, app, id);\n'
                '    }\n'
                '    if resp.double_clicked() {\n'
                '        *apply = Some(Apply::Effect(e.id.to_string()));\n'
                '    }\n'
                '    if resp.clicked() {\n'
                '        nav_click(ui.ctx(), app, id);\n'
                '    }\n'
                '    if resp.drag_started() {\n'
                '        egui::DragAndDrop::set_payload(ui.ctx(), DragPayload::Preset { preset: preset.clone(), name: name.to_string() });\n'
                '    }\n'
                '    if resp.double_clicked() {\n'
                '        *apply = Some(Apply::Preset(preset));\n'
                '    }\n'
            )
            res = subprocess.run([sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "effectcraft", "EffectCraft"], capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res.returncode, 0, res.stderr)
            fx_txt = fx.read_text()
            self.assertIn("if selected {\n            *apply = Some(Apply::Effect(e.id.to_string()));", fx_txt)
            self.assertIn("if selected {\n            *apply = Some(Apply::Preset(preset.clone()));", fx_txt)

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            bs = tmp_src / "crates" / "ui-egui" / "src" / "backstage.rs"
            pp = tmp_src / "crates" / "ui-egui" / "src" / "print_page.rs"
            bs.parent.mkdir(parents=True, exist_ok=True)
            bs.write_text('        let pad = egui::Frame::NONE.inner_margin(egui::Margin::symmetric(40, 0));\n')
            pp.write_text(
                '    for &(label, ext) in EXPORT_FORMATS {\n'
                '        if ui.add(egui::Button::new(egui::RichText::new(tl!(label)).font(medium(13.5))).min_size(vec2(320.0, 34.0))).clicked() {\n'
                '            app.export_dialog(ext);\n'
                '        }\n'
                '        ui.add_space(4.0);\n'
                '    }\n'
                '    // Linux and the BSDs (#3535): WordCraft\'s own browser when the system dialog doesn\'t appear.\n'
                '    #[cfg(all(unix, not(target_os = "macos"), not(target_arch = "wasm32")))]\n'
            )
            res = subprocess.run([sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "wordcraft", "WordCraft"], capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("if ui.available_width() < 520.0 { 12 } else { 40 }", bs.read_text())
            pp_txt = pp.read_text()
            self.assertIn("320.0_f32.min(ui.available_width())", pp_txt)
            self.assertIn('not(target_os = "android")', pp_txt)
    def test_photocraft_android_memory_and_compositor_panic_patches(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            mem_rs = tmp_src / "crates" / "engine" / "src" / "memory.rs"
            mem_core_rs = tmp_src / "crates" / "engine-core" / "src" / "memory.rs"
            gpu_canvas_rs = tmp_src / "crates" / "ui-egui" / "src" / "canvas" / "gpu_canvas.rs"
            for f in (mem_rs, mem_core_rs, gpu_canvas_rs):
                f.parent.mkdir(parents=True, exist_ok=True)

            mem_rs.write_text(
                'pub fn detect_physical_memory() -> Option<u64> {\n'
                '    #[cfg(target_os = "linux")]\n'
                '    {\n'
                '        std::fs::read_to_string("/proc/meminfo").ok().map(|_| 1)\n'
                '    }\n'
                '    #[cfg(not(any(target_os = "macos", target_os = "linux", target_os = "freebsd", windows)))]\n'
                '    {\n'
                '        None\n'
                '    }\n'
                '}\n'
            )
            # v0.24+ moved the engine crate to engine-core; the same patch must apply there too.
            mem_core_rs.write_text(mem_rs.read_text())
            gpu_canvas_rs.write_text(
                '        let mut comp = match res.compositor.take() {\n'
                '            Some(c) => c,\n'
                '            None => match photocraft_gpu::Compositor::try_new_with_format(device, photocraft_gpu::Compositor::preferred_acc_format(&self.rs.adapter)) {\n'
                '                Ok(c) => c,\n'
                '                Err(e) => {\n'
                '                    // `render_path::note` logs it, once, as this document\'s reason.\n'
                '                    res.compositor_failed = Some(e.clone());\n'
                '                    return Err(e);\n'
                '                }\n'
                '            },\n'
                '        };\n'
            )

            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "photocraft", "PhotoCraft"]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, f"STDOUT: {result.stdout}\nSTDERR: {result.stderr}")
            self.assertIn("crates/engine/src/memory.rs (Android physical_memory)", result.stdout)
            self.assertIn("crates/ui-egui/src/canvas/gpu_canvas.rs (catch_unwind compositor init)", result.stdout)

            mem_patched = mem_rs.read_text()
            self.assertIn('#[cfg(any(target_os = "linux", target_os = "android"))]', mem_patched)
            self.assertIn('#[cfg(not(any(target_os = "macos", target_os = "linux", target_os = "android", target_os = "freebsd", windows)))]', mem_patched)
            mem_core_patched = mem_core_rs.read_text()
            self.assertIn('#[cfg(any(target_os = "linux", target_os = "android"))]', mem_core_patched)
            self.assertIn('#[cfg(not(any(target_os = "macos", target_os = "linux", target_os = "android", target_os = "freebsd", windows)))]', mem_core_patched)

            gpu_patched = gpu_canvas_rs.read_text()
            self.assertIn("std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {", gpu_patched)
            self.assertIn('photocraft_gpu::Unsupported("building the GPU compositor panicked".into())', gpu_patched)

            # Idempotent on re-run
            result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result2.returncode, 0)
            self.assertEqual(result2.stdout.strip(), "")

    def test_materialcraft_attach_window_gpu_patch(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            target = tmp_src / "crates" / "ui-egui" / "src" / "material_craft_app.rs"
            target.parent.mkdir(parents=True)
            target.write_text(
                "impl MaterialCraftApp {\n"
                "    /// Installs the framework runtime on `ctx`: the app's root environment, fonts and window frame. Returns the\n"
                "    /// installed font stack.\n"
                "    pub fn install_runtime() {}\n"
                "}\n"
                "impl MaterialCraftApp {\n"
                "    pub fn new(cc: &eframe::CreationContext<'_>) {\n"
                "        if let Some(display) = &cc.wgpu_render_state {\n"
                "            let health = app.view3d.attach_gpu(display);\n"
                "            app.view2d.attach_gpu(display, health.clone());\n"
                "            app.session.install_blur_factory(move || materialcraft_render::presentation_executor());\n"
                "        }\n"
                "    }\n"
                "    pub fn headless() {}\n"
                "}\n"
            )
            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "materialcraft", "MaterialCraft"]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, f"STDOUT: {result.stdout}\nSTDERR: {result.stderr}")
            self.assertIn("material_craft_app.rs (attach_window_gpu for launcher)", result.stdout)
            patched = target.read_text()
            self.assertIn("pub fn attach_window_gpu(", patched)
            self.assertIn("self.view3d.attach_gpu(display)", patched)
            self.assertIn("self.view2d.attach_gpu(display, health.clone())", patched)
            self.assertIn("materialcraft_render::presentation_executor", patched)
            result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result2.returncode, 0)
            self.assertEqual(result2.stdout.strip(), "")
            self.assertEqual(target.read_text(), patched)

    def test_materialcraft_attach_window_gpu_skips_cpu_only_release(self):
        """MaterialCraft v0.5.0 (current stable tag) has no GPU viewport; the
        attach patch must not be injected there (it would not compile)."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            target = tmp_src / "crates" / "ui-egui" / "src" / "material_craft_app.rs"
            target.parent.mkdir(parents=True)
            original = (
                "impl MaterialCraftApp {\n"
                "    /// Installs the framework runtime on `ctx`: the app's root environment, fonts and window frame. Returns the\n"
                "    /// installed font stack.\n"
                "    pub fn install_runtime() {}\n"
                "    pub fn headless() {}\n"
                "}\n"
            )
            target.write_text(original)
            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "materialcraft", "MaterialCraft"]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, f"STDOUT: {result.stdout}\nSTDERR: {result.stderr}")
            self.assertEqual(target.read_text(), original)
            self.assertNotIn("attach_window_gpu", result.stdout)

    def test_lightcraft_android_meminfo_patch_applies(self):
        """Regression: the LightCraft meminfo fix sat in a second, unreachable
        `elif app == "lightcraft"` branch, so `gpu_canvas` kept assuming
        16 GB RAM on Android. It must apply from the live LightCraft branch."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            mem_rs = tmp_src / "crates" / "engine" / "src" / "memory.rs"
            mem_rs.parent.mkdir(parents=True, exist_ok=True)
            mem_rs.write_text(
                '#[cfg(target_os = "linux")]\n'
                '#[cfg(not(any(target_os = "linux", target_os = "macos", target_os = "freebsd")))]\n'
            )

            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "lightcraft", "LightCraft"]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, f"STDOUT: {result.stdout}\nSTDERR: {result.stderr}")
            self.assertIn("crates/engine/src/memory.rs (Android meminfo)", result.stdout)

            patched = mem_rs.read_text()
            self.assertIn('#[cfg(any(target_os = "linux", target_os = "android"))]', patched)
            self.assertIn('#[cfg(not(any(target_os = "linux", target_os = "android", target_os = "macos", target_os = "freebsd")))]', patched)

            # Idempotent on re-run: already-applied is not reported as a miss.
            result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result2.returncode, 0)
            self.assertEqual(result2.stdout.strip(), "")
            self.assertNotIn("WARNING", result2.stderr)

    def test_lightcraft_android_meminfo_patch_handles_multi_cfg_and_sysmem(self):
        """Regression: run 51745016874 failed E0308 in total_ram() because upstream
        lightcraft now has multiple #[cfg(target_os = "linux")] arms in memory.rs
        and reads /proc/meminfo inside crates/sysmem/src/limits.rs."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            mem_rs = tmp_src / "crates" / "engine" / "src" / "memory.rs"
            mem_rs.parent.mkdir(parents=True, exist_ok=True)
            mem_rs.write_text(
                "pub(crate) fn total_ram() -> Option<usize> {\n"
                '    #[cfg(target_os = "linux")]\n'
                "    { lightcraft_sysmem::effective_total().map(|b| b as usize) }\n"
                '    #[cfg(not(any(target_os = "linux", target_os = "macos", target_os = "freebsd")))]\n'
                "    { None }\n"
                "}\n"
                "pub(crate) fn available_ram() -> Option<u64> {\n"
                '    #[cfg(target_os = "linux")]\n'
                "    { lightcraft_sysmem::available() }\n"
                '    #[cfg(not(target_os = "linux"))]\n'
                "    { None }\n"
                "}\n"
            )
            sysmem_rs = tmp_src / "crates" / "sysmem" / "src" / "limits.rs"
            sysmem_rs.parent.mkdir(parents=True, exist_ok=True)
            sysmem_rs.write_text(
                "pub fn effective_total() -> Option<u64> {\n"
                '    #[cfg(target_os = "linux")]\n'
                "    { Some(1) }\n"
                '    #[cfg(not(target_os = "linux"))]\n'
                "    { None }\n"
                "}\n"
            )

            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "lightcraft", "LightCraft"]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, f"STDOUT: {result.stdout}\nSTDERR: {result.stderr}")
            self.assertIn("crates/engine/src/memory.rs (Android meminfo)", result.stdout)
            self.assertIn("crates/sysmem/src/limits.rs (Android meminfo)", result.stdout)
            self.assertNotIn("memory.rs", result.stderr)

            mem_patched = mem_rs.read_text()
            self.assertNotIn('#[cfg(target_os = "linux")]', mem_patched)
            self.assertNotIn('#[cfg(not(target_os = "linux"))]', mem_patched)
            self.assertIn('#[cfg(not(any(target_os = "linux", target_os = "android", target_os = "macos", target_os = "freebsd")))]', mem_patched)

            sysmem_patched = sysmem_rs.read_text()
            self.assertNotIn('#[cfg(target_os = "linux")]', sysmem_patched)
            self.assertNotIn('#[cfg(not(target_os = "linux"))]', sysmem_patched)

            # Idempotent on re-run.
            result2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result2.returncode, 0)
            self.assertNotIn("meminfo", result2.stdout)

    def test_patch_anchor_drift_is_reported_and_strict_mode_fails(self):
        """A patch whose anchor drifted upstream must be reported on stderr
        (previously fix() failed silently), and ARTCRAFT_PATCH_STRICT=1 must
        turn that report into a build failure."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            mem_rs = tmp_src / "crates" / "engine" / "src" / "memory.rs"
            mem_rs.parent.mkdir(parents=True, exist_ok=True)
            mem_rs.write_text("// upstream refactored memory detection; no cfg anchors here\n")

            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "lightcraft", "LightCraft"]
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, f"STDOUT: {result.stdout}\nSTDERR: {result.stderr}")
            self.assertIn("did not apply", result.stderr)
            self.assertIn("crates/engine/src/memory.rs", result.stderr)
            self.assertNotIn("Android meminfo)", result.stdout)

            strict_env = {**os.environ, "ARTCRAFT_PATCH_STRICT": "1"}
            strict_result = subprocess.run(cmd, capture_output=True, text=True, shell=False, env=strict_env)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(strict_result.returncode, 1, f"STDOUT: {strict_result.stdout}\nSTDERR: {strict_result.stderr}")
            self.assertIn("did not apply", strict_result.stderr)

    def test_effectcraft_model_download_without_curl_patch(self):
        """EffectCraft downloads Roto Brush / Face Tracking models in-process on Android (#30)."""
        import tomllib

        curl_block = (
            '        let tmp = dir.join(format!("{}.part", m.file_name));\n'
            '        let out = std::process::Command::new("curl")\n'
            '            .args(["-fsSL", "--retry", "2", "--connect-timeout", "20", "-o"])\n'
            '            .arg(&tmp)\n'
            '            .arg(m.url)\n'
            '            .output()\n'
            '            .map_err(|e| format!("downloading needs curl ({e}); or download {} in a browser and use Install from File", m.url))?;\n'
            '        if !out.status.success() {\n'
            '            let _ = std::fs::remove_file(&tmp);\n'
            '            return Err(format!("download failed: {}", String::from_utf8_lossy(&out.stderr).trim()));\n'
            '        }\n'
            '        let bytes = std::fs::read(&tmp).map_err(|e| format!("cannot read the download: {e}"))?;\n'
        )
        engine_toml_text = (
            '[target.\'cfg(not(target_arch = "wasm32"))\'.dependencies]\n'
            'effectcraft-sam2 = { workspace = true }\n'
        )
        android_cfg = 'cfg(target_os = "android")'

        def run_patch(tmp_src, models_text, toml_text):
            models = tmp_src / "crates" / "engine" / "src" / "analysis" / "models.rs"
            engine_toml = tmp_src / "crates" / "engine" / "Cargo.toml"
            models.parent.mkdir(parents=True, exist_ok=True)
            models.write_text(models_text)
            engine_toml.write_text(toml_text)
            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "effectcraft", "EffectCraft"]
            res = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res.returncode, 0, res.stderr)
            return cmd, models, engine_toml, res.stdout

        def android_ureq(toml):
            return tomllib.loads(toml).get("target", {}).get(android_cfg, {}).get("dependencies", {}).get("ureq")

        with tempfile.TemporaryDirectory() as tmp_dir:
            cmd, models, engine_toml, out = run_patch(Path(tmp_dir), curl_block, engine_toml_text)
            self.assertIn("download models without curl on Android", out)
            txt = models.read_text()
            # Android fetches with ureq; desktop keeps the curl call, unchanged but cfg-gated.
            self.assertEqual(txt.count('#[cfg(target_os = "android")]'), 1)
            self.assertIn("ureq::Agent::config_builder()", txt)
            self.assertIn("RootCerts::PlatformVerifier", txt)
            # A stalled server is a (retried) time-out, not a worker blocked forever.
            self.assertIn(".timeout_recv_response(Some(Duration::from_secs(60)))", txt)
            self.assertIn(".timeout_per_read(Some(Duration::from_secs(30)))", txt)
            self.assertIn("fetch(&agent, m.url, &tmp, m.size + 1)", txt)
            # Errors writing the file are not retried; the final error keeps upstream's browser hint.
            self.assertIn("file.write_all(&buf[..n]).map_err(cannot_write)?", txt)
            self.assertIn('return Err(format!("download failed: {why}; or download {} in a browser and use Install from File", m.url));', txt)
            self.assertIn('        #[cfg(not(target_os = "android"))]\n        {\n            let out = std::process::Command::new("curl")\n', txt)
            self.assertEqual(txt.count('Command::new("curl")'), 1)
            self.assertTrue(txt.endswith('let bytes = std::fs::read(&tmp).map_err(|e| format!("cannot read the download: {e}"))?;\n'))
            toml = engine_toml.read_text()
            self.assertTrue(toml.startswith(engine_toml_text))
            self.assertIn("[target.'cfg(target_os = \"android\")'.dependencies.ureq]\nversion = \"3.5\"\ndefault-features = false\n", toml)
            self.assertEqual(android_ureq(toml)["features"], ["rustls-no-provider", "_ring", "gzip", "platform-verifier"])

            # Idempotent on re-run.
            res2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res2.returncode, 0, res2.stderr)
            self.assertEqual(res2.stdout.strip(), "")
            self.assertEqual(models.read_text(), txt)
            self.assertEqual(engine_toml.read_text(), toml)

        with tempfile.TemporaryDirectory() as tmp_dir:
            # An existing Android dependency table stays one table: ureq is a valid sub-table of it.
            _, _, engine_toml, _ = run_patch(Path(tmp_dir), curl_block, engine_toml_text + f"\n[target.'{android_cfg}'.dependencies]\nndk = \"0.9\"\n")
            toml = engine_toml.read_text()
            deps = tomllib.loads(toml)["target"][android_cfg]["dependencies"]
            self.assertEqual(deps["ndk"], "0.9")
            self.assertEqual(deps["ureq"]["version"], "3.5")

        with tempfile.TemporaryDirectory() as tmp_dir:
            # A ureq dev-dependency, or one for every target but Android, does not stand in for it.
            other_ureq = engine_toml_text + '\n[dev-dependencies]\nureq = "3"\n\n[target.\'cfg(not(target_os = "android"))\'.dependencies]\nureq = "3"\n'
            _, _, engine_toml, _ = run_patch(Path(tmp_dir), curl_block, other_ureq)
            toml = engine_toml.read_text()
            self.assertTrue(toml.startswith(other_ureq))
            self.assertEqual(android_ureq(toml)["version"], "3.5")

        with tempfile.TemporaryDirectory() as tmp_dir:
            # An Android ureq the crate already declares, however its cfg is spelled, is kept as is.
            own_ureq = engine_toml_text + '\n[target.\'cfg(any(target_os="android", target_os="linux"))\'.dependencies]\nureq = "3"\n'
            _, models, engine_toml, _ = run_patch(Path(tmp_dir), curl_block, own_ureq)
            self.assertIn("ureq::Agent::config_builder()", models.read_text())
            self.assertEqual(engine_toml.read_text(), own_ureq)

        with tempfile.TemporaryDirectory() as tmp_dir:
            # A changed upstream curl call is left alone, with a note, and no dependency is added.
            tmp_src = Path(tmp_dir)
            models = tmp_src / "crates" / "engine" / "src" / "analysis" / "models.rs"
            engine_toml = tmp_src / "crates" / "engine" / "Cargo.toml"
            models.parent.mkdir(parents=True, exist_ok=True)
            changed = curl_block.replace('"--retry", "2"', '"--retry", "3"')
            models.write_text(changed)
            engine_toml.write_text(engine_toml_text)
            res = subprocess.run([sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "effectcraft", "EffectCraft"], capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("skipped the Android no-curl download patch", res.stdout)
            self.assertEqual(models.read_text(), changed)
            self.assertEqual(engine_toml.read_text(), engine_toml_text)

    def test_effectcraft_plugin_library_download_without_curl_patch(self):
        """EffectCraft downloads plug-ins in-process on Android, keeping the host allowlist checks."""
        library_curl = (
            '            let out = std::process::Command::new("curl")\n'
            '                .args([\n'
            '                    "-q",\n'
            '                    "--globoff",\n'
            '                    "-fsSL",\n'
            '                    "--proto",\n'
            '                    "=https",\n'
            '                    "--proto-redir",\n'
            '                    "=https",\n'
            '                    "--max-redirs",\n'
            '                    "5",\n'
            '                    "-w",\n'
            '                    "%{url_effective}",\n'
            '                    "--retry",\n'
            '                    "2",\n'
            '                    "--connect-timeout",\n'
            '                    "20",\n'
            '                    "--max-time",\n'
            '                    "900",\n'
            '                ])\n'
            '                .args(["--max-filesize", &max.to_string(), "-o"])\n'
            '                .arg(&tmp)\n'
            '                .arg(url)\n'
            '                .output()\n'
            '                .map_err(|e| format!("downloading needs curl ({e})"))?;\n'
            "            // The size is checked before reading: `--max-filesize` can't stop a stream of unknown length.\n"
            '            let too_big = std::fs::metadata(&tmp).is_ok_and(|m| m.len() > max);\n'
            '            let bytes = if too_big {\n'
            '                Err(format!("the download is larger than {} MB", max >> 20))\n'
            '            } else if out.status.success() {\n'
            '                // Redirects are followed, so check where the download ended up.\n'
            '                let end = String::from_utf8_lossy(&out.stdout).trim().to_string();\n'
            '                match source(&end, None) {\n'
            '                    Ok(Source::Https(_)) => std::fs::read(&tmp).map_err(|e| format!("cannot read the download: {e}")),\n'
            '                    _ => Err(format!("`{url}` redirected to `{end}`, which isn\'t on GitHub")),\n'
            '                }\n'
            '            } else {\n'
            '                Err(format!("download failed: {}", String::from_utf8_lossy(&out.stderr).trim()))\n'
            '            };\n'
        )
        library_text = (
            'fn fetch(url: &str, tmp: &Path, max: u64) -> Result<Vec<u8>, String> {\n'
            + library_curl
            + '            let _ = std::fs::remove_file(&tmp);\n'
            + '}\n'
        )
        engine_toml_text = (
            '[target.\'cfg(not(target_arch = "wasm32"))\'.dependencies]\n'
            'effectcraft-sam2 = { workspace = true }\n'
        )
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            library = tmp_src / "crates" / "engine" / "src" / "system" / "library.rs"
            engine_toml = tmp_src / "crates" / "engine" / "Cargo.toml"
            library.parent.mkdir(parents=True, exist_ok=True)
            library.write_text(library_text)
            engine_toml.write_text(engine_toml_text)
            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "effectcraft", "EffectCraft"]
            res = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("download plug-ins without curl on Android", res.stdout)
            txt = library.read_text()
            # Android fetches with ureq (https-only, capped reads); desktop keeps curl, cfg-gated.
            self.assertIn("download plug-ins with ureq (rustls) instead.", txt)
            self.assertIn(".https_only(true)", txt)
            self.assertIn(".max_redirects(5)", txt)
            self.assertIn(".timeout_global(Some(std::time::Duration::from_secs(900)))", txt)
            self.assertIn("fetch(&agent, url, &tmp, max + 1)", txt)
            self.assertIn("resp.get_uri().to_string()", txt)
            self.assertIn("use ureq::ResponseExt as _;", txt)
            self.assertIn("Ok(Source::Https(_)) => std::fs::read(&tmp).map_err(|e| format!(\"cannot read the download: {e}\")),", txt)
            self.assertEqual(txt.count('Command::new("curl")'), 1)
            self.assertIn('#[cfg(not(target_os = "android"))]\n        let bytes = {\n                let out = std::process::Command::new("curl")\n', txt)
            # The Android ureq dependency table is added even when models.rs is absent.
            self.assertIn("[target.'cfg(target_os = \"android\")'.dependencies.ureq]", engine_toml.read_text())
            # Idempotent on re-run.
            res2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res2.returncode, 0, res2.stderr)
            self.assertEqual(res2.stdout.strip(), "")
            self.assertEqual(library.read_text(), txt)

    def test_android_perf_patches_cover_every_official_app(self):
        """All 16 official Storytold apps get Android cache/thread/budget patches."""
        src = PATCHES_SCRIPT.read_text(encoding="utf-8")
        expected = {
            "photocraft": ("Android default Memory Usage 2 GB", "Android History byte cap 256 MiB", "Android page conversion thread cap"),
            "vectorcraft": ("Android image cache max cap", "Android history budget cap", "Worker::spawn_fill"),
            "filmcraft": ("Android frame worker cap", "Android playback prefetch depth", "Android GOP frame budget cap"),
            "lightcraft": ("Android memory budget cap", "Android preview worker cap", "Android softpaint thread cap"),
            "pdfcraft": ("Android optimize worker cap", "Android page render thread cap", "Android page text cache cap"),
            "effectcraft": ("Android /proc/meminfo", "Android cache budget cap", "Android GPU working texture pool cap"),
            "designcraft": ("Android decoded image cache cap", "Android raster thread cap", "Android asset store cache cap"),
            "figcraft": ("Android single image decode cap", "Android isolated layer budget cap", "Android render band pool cap"),
            "wordcraft": ("Android raster thread cap", "Android decoded media cache cap", "Android outline cache cap"),
            "soundcraft": ("Android stream cache default cap", "Android waveform detail cache cap", "Android whole-file scan cap"),
            "deckcraft": ("Android decoded picture cache cap", "Android GIF cache cap", "Android picture raster thread cap"),
            "cadcraft": ("Android text mesh cache cap", "Android image loader cap", "Android Lisp string budget cap"),
            "gridcraft": ("Android cell picture cache cap", "Android floating picture cache cap", "Android chart cache cap"),
            "materialcraft": ("Android cook cache default", "Android cook cache max", "Android node parser pool cap"),
            "texturecraft": ("Android Auto GPU cache cap", "Android background compile worker cap", "Android tile composite work cap"),
            "anicraft": ("Android render frame cache cap", "Android video embed budget cap", "Android GPU bitmap cache cap"),
        }
        for app, markers in expected.items():
            self.assertIn(f'elif app == "{app}":' if app != "photocraft" else 'if app == "photocraft":', src, app)
            for marker in markers:
                self.assertIn(marker, src, f"{app}: missing {marker}")

    def test_lightcraft_android_memory_budget_cap(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            mem_rs = tmp_src / "crates" / "engine" / "src" / "memory.rs"
            mem_rs.parent.mkdir(parents=True, exist_ok=True)
            mem_rs.write_text(
                '#[cfg(target_os = "linux")]\n'
                '#[cfg(not(any(target_os = "linux", target_os = "macos", target_os = "freebsd")))]\n'
                "fn budget_for(total: Option<usize>) -> usize {\n"
                "    let cap = 3usize << 29; // 1.5 GiB\n"
                "    match total {\n"
                "        // at least a byte: 0 means \"not computed yet\" to [`budget`]\n"
                "        Some(ram) => (ram / 4).clamp(1, cap),\n"
                "        None => cap,\n"
                "    }\n"
                "}\n"
            )
            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "lightcraft", "LightCraft"]
            res = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("crates/engine/src/memory.rs (Android memory budget cap)", res.stdout)
            self.assertNotIn("WARNING", res.stderr)
            text = mem_rs.read_text()
            self.assertIn('#[cfg(target_os = "android")]', text)
            self.assertIn("512usize << 20", text)
            self.assertIn("(ram / 8).clamp(1, cap)", text)
            res2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res2.returncode, 0, res2.stderr)
            self.assertNotIn("Android memory budget cap", res2.stdout)
            self.assertNotIn("WARNING", res2.stderr)

    def test_filmcraft_android_cache_and_worker_caps(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            frames = tmp_src / "crates" / "ui-egui" / "src" / "frames.rs"
            frames.parent.mkdir(parents=True, exist_ok=True)
            frames.write_text(
                "impl PlanCache {\n"
                "    const MAX: usize = 96;\n"
                "    const BUDGET: usize = 1 << 30;\n"
                "}\n"
                "fn new_shared() {\n"
                "        let shared = Arc::new(Shared {\n"
                "            queue: Mutex::new(VecDeque::new()),\n"
                "            cv: Condvar::new(),\n"
                "            done: Mutex::new(Cache { map: HashMap::new(), bytes: 0, budget: 768 << 20, clock: 0 }),\n"
                "        });\n"
                "}\n"
                "impl FrameServer {\n"
                "    pub fn default_workers() -> usize {\n"
                "        std::thread::available_parallelism().map(|n| n.get().clamp(2, 6)).unwrap_or(3)\n"
                "    }\n"
                "}\n"
                "pub fn prefetch_depth(speed: f64) -> i64 {\n"
                "    if speed.abs() > 1.5 { 24 } else { 14 }\n"
                "}\n"
            )
            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "filmcraft", "FilmCraft"]
            res = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res.returncode, 0, res.stderr)
            for label in (
                "Android plan cache cap",
                "Android frame cache cap",
                "Android frame worker cap",
                "Android playback prefetch depth",
            ):
                self.assertIn(label, res.stdout)
            self.assertNotIn("frames.rs", res.stderr)
            text = frames.read_text()
            self.assertIn("const BUDGET: usize = 128 << 20;", text)
            self.assertIn("if cfg!(target_os = \"android\") { 192 << 20 } else { 768 << 20 }", text)
            self.assertIn("let max = if cfg!(target_os = \"android\") { 3 } else { 6 };", text)
            self.assertIn("if speed.abs() > 1.5 { 6 } else { 4 }", text)
            res2 = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res2.returncode, 0, res2.stderr)
            self.assertNotIn("Android frame worker cap", res2.stdout)

    def test_effectcraft_android_memory_and_cache_caps(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_src = Path(tmp_dir)
            sysinfo = tmp_src / "crates" / "engine" / "src" / "system" / "sysinfo.rs"
            sysinfo.parent.mkdir(parents=True, exist_ok=True)
            sysinfo.write_text(
                "pub fn memory() -> Option<SysMemory> {\n"
                "    #[cfg(target_os = \"linux\")]\n"
                "    {\n"
                "        return parse_meminfo(&std::fs::read_to_string(\"/proc/meminfo\").ok()?);\n"
                "    }\n"
                "    None\n"
                "}\n"
                "pub fn disk_space(path: &std::path::Path) -> Option<(u64, u64)> {\n"
                "    #[cfg(any(target_os = \"linux\", target_os = \"macos\", target_os = \"freebsd\"))]\n"
                "    {\n"
                "        return parse_df(&run(\"df\", &[\"-Pk\", &path.to_string_lossy()])?);\n"
                "    }\n"
                "    None\n"
                "}\n"
            )
            queries = tmp_src / "crates" / "engine" / "src" / "settings" / "prefs" / "queries.rs"
            queries.parent.mkdir(parents=True, exist_ok=True)
            queries.write_text(
                "pub const FALLBACK_MEMORY_BUDGET: u64 = 5 << 30;\n"
                "impl Prefs {\n"
                "    pub fn memory_budget(&self) -> MemoryBudget {\n"
                "        let mut bytes = 5u64 << 30;\n"
                "        let bytes = bytes.max(MIN_MEMORY_BUDGET);\n"
                "        MemoryBudget { bytes: usize::try_from(bytes).unwrap_or(usize::MAX), installed, reduced }\n"
                "    }\n"
                "}\n"
            )
            cmd = [sys.executable, str(PATCHES_SCRIPT), str(tmp_src), "effectcraft", "EffectCraft"]
            res = subprocess.run(cmd, capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res.returncode, 0, res.stderr)
            for label in (
                "Android /proc/meminfo",
                "Android disk_space",
                "Android fallback cache budget",
                "Android cache budget cap",
            ):
                self.assertIn(label, res.stdout)
            self.assertIn('#[cfg(any(target_os = "linux", target_os = "android"))]', sysinfo.read_text())
            self.assertIn('target_os = "android", target_os = "macos"', sysinfo.read_text())
            q = queries.read_text()
            self.assertIn("pub const FALLBACK_MEMORY_BUDGET: u64 = 512 << 20;", q)
            self.assertIn("let bytes = bytes.min(512 << 20).max(MIN_MEMORY_BUDGET);", q)

if __name__ == "__main__":
    unittest.main()

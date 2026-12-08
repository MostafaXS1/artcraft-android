#!/usr/bin/env python3
"""Tests for the Android platform fixes (signing, SAF, associations, export folders)."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import file_associations  # noqa: E402


class TestSigning(unittest.TestCase):
    def test_signing_validates_the_key_before_building(self):
        text = (ROOT / "lib" / "signing.sh").read_text()
        self.assertIn("keytool -list", text)
        self.assertIn("Refusing to build an unsigned APK", text)

    def test_packaging_verifies_the_apk_signature(self):
        packaging = (ROOT / "lib" / "packaging.sh").read_text()
        toolchain = (ROOT / "lib" / "toolchain.sh").read_text()
        self.assertIn("verify_apk_signature", packaging)
        self.assertIn("verify_apk_signature()", toolchain)
        self.assertIn("apksigner verify", toolchain)

    def test_ci_keeps_the_keystore_password_when_no_secret_is_set(self):
        workflow = (ROOT / ".github" / "workflows" / "build.yml").read_text()
        self.assertNotIn('echo "${ARTCRAFT_KEYSTORE_PASSWORD:-android}"', workflow)
        self.assertIn('if [ -n "$ARTCRAFT_KEYSTORE_PASSWORD" ]; then', workflow)


class TestSafMultiple(unittest.TestCase):
    def test_every_picker_allows_multiple_selection(self):
        files = list((ROOT / "templates" / "android").glob("*.java"))
        files += list((ROOT / "adapters").glob("*/java/com/artcraft/*/*.java"))
        offenders = [str(p) for p in files if "EXTRA_ALLOW_MULTIPLE, multiple)" in p.read_text()]
        self.assertEqual(offenders, [], f"pickers still limit selection: {offenders}")

    def test_the_shared_picker_asks_for_multiple(self):
        text = (ROOT / "templates" / "android" / "SafActivity.java").read_text()
        self.assertIn("EXTRA_ALLOW_MULTIPLE, true", text)


class TestFileAssociations(unittest.TestCase):
    def test_cadcraft_advertises_dwg_mime_types(self):
        """content:// URIs have no path, so the MIME filter is what makes the chooser appear (#197)."""
        text = file_associations.intent_filter_toml("cadcraft")
        for mime in ("application/acad", "image/vnd.dwg", "application/x-dwg"):
            self.assertIn(mime, text)
        self.assertIn("android.intent.category.DEFAULT", text)

    def test_dwg_has_no_path_only_association(self):
        self.assertIn("dwg", file_associations.ASSOCIATIONS["cadcraft"])
        self.assertIn("dwg", file_associations.EXT_MIME)


class TestExportFolders(unittest.TestCase):
    def test_the_shell_gets_the_shared_media_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            src.mkdir()
            (src / "lib.rs").write_text(
                "fn install() {\n"
                '    std::env::set_var("XDG_CACHE_HOME", &cache);\n'
                "}\n"
            )
            result = subprocess.run(
                ["bash", str(ROOT / "lib" / "export_paths.sh"), str(Path(tmp))],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            text = (src / "lib.rs").read_text()
            for var in ("XDG_PICTURES_DIR", "XDG_VIDEOS_DIR", "XDG_DOCUMENTS_DIR"):
                self.assertIn(var, text)
            self.assertIn("/storage/emulated/0/Pictures", text)
            self.assertIn("/storage/emulated/0/Movies", text)

            # A second run changes nothing.
            before = text
            subprocess.run(
                ["bash", str(ROOT / "lib" / "export_paths.sh"), str(Path(tmp))],
                capture_output=True,
                text=True,
            )
            self.assertEqual((src / "lib.rs").read_text(), before)


class TestAppCrashes(unittest.TestCase):
    def test_solidcraft_guards_opening_a_file(self):
        text = (ROOT / "adapters" / "solidcraft" / "src" / "lib.rs").read_text()
        self.assertIn("catch_unwind", text)
        self.assertIn("open_path_async", text)
        self.assertIn("RUST_MIN_STACK", text)
        self.assertIn("pick_open_blocking_worker", text)
        self.assertIn("Depth24PlusStencil8", text)

    def test_solidcraft_worker_threads_use_8mib_stack(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)
            (src / "Cargo.toml").write_text("[workspace]\n")
            wasm_lib = src / "crates" / "craft-plugin-wasm" / "src" / "lib.rs"
            wasm_lib.parent.mkdir(parents=True)
            wasm_lib.write_text(
                '#[cfg(any(target_arch = "x86_64", target_arch = "aarch64"))]\n'
                'mod native;\n'
                '#[cfg(any(target_arch = "x86_64", target_arch = "aarch64"))]\n'
                'pub use native::screen::{ScreenSession, thread_stack_bytes as screen_thread_stack_bytes};\n'
            )
            file_load = src / "crates" / "ui-egui" / "src" / "file_load.rs"
            file_load.parent.mkdir(parents=True)
            file_load.write_text(
                '        let _ = std::thread::Builder::new().name("file-load-picture".into()).spawn(move || {\n'
                '    let spawned = std::thread::Builder::new().name("file-load".into()).spawn(move || {\n'
            )
            open_meshing = src / "crates" / "ui-egui" / "src" / "open_meshing.rs"
            open_meshing.write_text(
                '        let spawned = threads()\n'
                '            && std::thread::Builder::new()\n'
                '                .name("open-meshing".into())\n'
                '                .spawn(move || {\n'
            )
            result = subprocess.run(
                [sys.executable, str(ROOT / "lib" / "upstream_patches.py"), str(src), "solidcraft", "SolidCraft"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("pub struct ScreenSession", wasm_lib.read_text())
            self.assertIn("pub fn screen_thread_stack_bytes", wasm_lib.read_text())
            self.assertIn('.name("file-load-picture".into()).stack_size(8 << 20)', file_load.read_text())
            self.assertIn('.name("file-load".into()).stack_size(8 << 20)', file_load.read_text())
            self.assertIn(".stack_size(8 << 20)", open_meshing.read_text())

    def test_lightcraft_opens_a_busy_library_unprotected(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)
            (src / "Cargo.toml").write_text("[workspace]\n")
            lock = src / "crates" / "catalog" / "src" / "lock.rs"
            lock.parent.mkdir(parents=True)
            lock.write_text(
                "            Err(TryLockError::WouldBlock) => {\n"
                "                let owner = std::fs::read(dir.join(OWNER)).ok().and_then(|b| serde_json::from_slice::<LockOwner>(&b).ok());\n"
                "                return Err(LockError::InUse(owner));\n"
                "            }\n"
            )
            library = src / "crates" / "engine" / "src" / "library.rs"
            library.parent.mkdir(parents=True)
            library.write_text(
                "fn unlocked_warning(lock: Option<&LibraryLock>) -> Option<String> {\n"
                "    lock.filter(|l| !l.held()).map(|_| {\n"
            )
            result = subprocess.run(
                [sys.executable, str(ROOT / "lib" / "upstream_patches.py"), str(src), "lightcraft", "LightCraft"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('cfg(target_os = "android")', lock.read_text())
            self.assertIn("locked on Android", lock.read_text())
            self.assertIn('if cfg!(target_os = "android")', library.read_text())

    def test_tracedraw_modifier_fonts_reinstall_after_set_fonts(self):
        text = (ROOT / "templates" / "android" / "topbar_modifiers.rs").read_text()
        self.assertNotIn("static FONT_INSTALLED: AtomicBool", text)
        self.assertIn('data.contains_key("modifier-symbols")', text)
        self.assertIn('data.contains_key("topbar-symbols-1")', text)
        self.assertIn('data.contains_key("topbar-symbols-2")', text)

    def test_designcraft_uses_rfd_dialogs_and_no_download_service(self):
        text = (ROOT / "lib" / "launcher_generator.py").read_text()
        self.assertIn('rfd_dep = \'rfd = "0.17"\\n\' if re.search(r"\\brfd::", ui_text) or app in ("pdfcraft", "materialcraft", "texturecraft", "designcraft")', text)
        self.assertIn('self.inner.show_file_dialogs(Some(&*frame));', text)
        # Ensure browser-download bypass (`download: Some(...)` / `open_async: Some(...)`) is removed from DesignCraft's SAF recipe.
        dc_section = text.split('"designcraft": {', 1)[1].split('"deckcraft": {', 1)[0]
        self.assertNotIn("download:", dc_section)
        self.assertNotIn("open_async:", dc_section)
        self.assertIn("RFD_SAF_SETUP", dc_section)
        self.assertIn("RFD_SAF_POLL", dc_section)

    def test_coiman_defaults_home_and_prefix(self):
        text = (ROOT / "adapters" / "coimanide" / "shim" / "termux_shim.c").read_text()
        # The C string literal escapes the quotes: "... export HOME=\"${HOME:-%s}\"\n".
        self.assertIn('export HOME=\\"${HOME:-', text)
        self.assertIn('export PREFIX=\\"${PREFIX:-', text)
        self.assertIn("safe.directory", text)
        self.assertIn("core.filemode", text)
        self.assertIn("mounts.tsv", text)
        self.assertIn("stat -c", text)

        tools_rs = (ROOT / "adapters" / "coimanide" / "patches" / "android_termux.rs").read_text()
        self.assertIn("pub fn probe_tool(", tools_rs)
        self.assertIn("translate_lsp_to_termux", tools_rs)
        self.assertIn("pub fn list_termux_dir(", tools_rs)
        self.assertIn("pub fn materialize_termux_folder(", tools_rs)
        self.assertIn("pub fn materialize_termux_file(", tools_rs)

        adapter_lib = (ROOT / "adapters" / "coimanide" / "src" / "lib.rs").read_text()
        self.assertIn("coiman_ide::hooks::set_file_picker", adapter_lib)
        self.assertIn("sync_termux_mounts", adapter_lib)
        self.assertIn("sync_mounts_async", adapter_lib)

        prepare_sh = (ROOT / "adapters" / "coimanide" / "prepare.sh").read_text()
        self.assertIn("com.termux.documents", prepare_sh)
        self.assertIn("open_termux_explorer", prepare_sh)
        self.assertNotIn('set_title("termux:', prepare_sh)
        self.assertIn("list_termux_dir", prepare_sh)
        self.assertIn("materialize_termux_folder", prepare_sh)
        self.assertIn("Open Termux Folder...", prepare_sh)
        self.assertIn("Open Termux File...", prepare_sh)
        self.assertIn("translate_lsp_to_termux", prepare_sh)
        self.assertIn('text = text[:-1] + r"""', prepare_sh)
        solidcraft_lib = (ROOT / "adapters" / "solidcraft" / "src" / "lib.rs").read_text()
        self.assertIn("std::sync::Mutex::new", solidcraft_lib)


class TestBuildPatches(unittest.TestCase):
    def test_vendored_egui_winit_reports_mouse_motion_repaint(self):
        for rel in ("vendor/egui-winit/src/lib.rs", "vendor/egui-winit-0.36/src/lib.rs"):
            text = (ROOT / rel).read_text()
            self.assertIn("pub fn mouse_motion_needs_repaint(&self) -> bool", text, rel)

    def test_craft_platform_clipboard_is_gated_off_android(self):
        with tempfile.TemporaryDirectory() as tmp:
            cargo_home = Path(tmp) / "cargo"
            offer = cargo_home / "git" / "checkouts" / "craft-libs-abc" / "0a6e42b" / "crates" / "platform" / "src" / "clipboard" / "offer" / "mod.rs"
            offer.parent.mkdir(parents=True)
            offer.write_text(
                '#[cfg(all(unix, not(target_os = "macos")))]\nmod unix;\n'
                '#[cfg(all(unix, not(target_os = "macos")))]\nuse self::unix as platform;\n'
                '#[cfg(all(unix, not(target_os = "macos")))]\n    let holds = unix::offered_has;\n'
            )
            result = subprocess.run(
                [sys.executable, str(ROOT / "lib" / "cargo_patches.py"), "patch-craft-libs", str(cargo_home)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            text = offer.read_text()
            self.assertIn('not(target_os = "android")', text)
            self.assertIn("mod android;", text)
            self.assertIn("use self::android as platform;", text)
            self.assertTrue((offer.parent / "android.rs").is_file())
            # Idempotent: a second run leaves the file alone.
            before = text
            subprocess.run(
                [sys.executable, str(ROOT / "lib" / "cargo_patches.py"), "patch-craft-libs", str(cargo_home)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(offer.read_text(), before)

    def test_craft_font_catalog_discovers_android_fonts(self):
        with tempfile.TemporaryDirectory() as tmp:
            cargo_home = Path(tmp) / "cargo"
            env_rs = cargo_home / "git" / "checkouts" / "craft-libs-abc" / "476e89c" / "crates" / "font-catalog" / "src" / "env.rs"
            env_rs.parent.mkdir(parents=True)
            env_rs.write_text(
                'impl Os {\n'
                '    pub fn current() -> Self {\n'
                '        if cfg!(target_arch = "wasm32") || cfg!(target_os = "android") || cfg!(target_os = "ios") {\n'
                '            Self::None\n'
                '        } else {\n'
                '            Self::Unix\n'
                '        }\n'
                '    }\n'
                '}\n'
                'pub fn font_dirs(env: &FontEnv) -> Vec<PathBuf> {\n'
                '    match env.os {\n'
                '        Os::Unix => {\n'
                '            dirs.extend(\n'
                '                ["/usr/share/fonts", "/usr/local/share/fonts", "/run/host/fonts", "/run/host/local-fonts", "/run/host/user-fonts"]\n'
                '                    .map(|d| env.rooted(d)),\n'
                '            );\n'
                '        }\n'
                '    }\n'
                '}\n'
            )
            result = subprocess.run(
                [sys.executable, str(ROOT / "lib" / "cargo_patches.py"), "patch-craft-libs", str(cargo_home)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            text = env_rs.read_text()
            self.assertIn('if cfg!(target_arch = "wasm32") || cfg!(target_os = "ios") {', text)
            self.assertNotIn('|| cfg!(target_os = "android") ||', text)
            self.assertIn('"/storage/emulated/0/Fonts"', text)
            self.assertIn('cfg.join("wordcraft/fonts")', text)
            # Idempotent: a second run leaves the file unchanged.
            before = text
            result2 = subprocess.run(
                [sys.executable, str(ROOT / "lib" / "cargo_patches.py"), "patch-craft-libs", str(cargo_home)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result2.returncode, 0, result2.stderr)
            self.assertEqual(env_rs.read_text(), before)

    def test_patch_craft_libs_keeps_tab_in_document_canvas_editor(self):
        with tempfile.TemporaryDirectory() as tmp:
            cargo_home = Path(tmp) / "cargo"
            canvas_mod = (
                cargo_home
                / "git"
                / "checkouts"
                / "craft-libs-abc123"
                / "rev1"
                / "crates"
                / "ui-canvas"
                / "src"
                / "canvas"
                / "mod.rs"
            )
            canvas_mod.parent.mkdir(parents=True)
            canvas_mod.write_text(
                "    fn keys(&self) -> KeyUse {\n"
                "        let keys = match self.editor {\n"
                "            Some(_) => {\n"
                "                let keys = KeyUse::of(Input::Editor).with_chrome_key(true).with_moves().with_inactive(self.inactive_edits);\n"
                "                if self.editor_command_keys { keys.with_command_keys() } else { keys }\n"
                "            }\n"
                "            None => Self::KEYS,\n"
                "        };\n"
                "        keys\n"
                "    }\n"
            )

            result = subprocess.run(
                [sys.executable, str(ROOT / "lib" / "cargo_patches.py"), "patch-craft-libs", str(cargo_home)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            patched = canvas_mod.read_text()
            self.assertIn(
                "KeyUse::of(Input::Editor).with_chrome_key(true).with_keep(crate::runtime::focus::KeepKeys::Tab).with_moves().with_inactive(self.inactive_edits)",
                patched,
            )
            # Idempotent on second run.
            result2 = subprocess.run(
                [sys.executable, str(ROOT / "lib" / "cargo_patches.py"), "patch-craft-libs", str(cargo_home)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result2.returncode, 0, result2.stderr)
            self.assertEqual(canvas_mod.read_text(), patched)


    def test_ffmpeg_downloads_retry_transient_errors(self):
        text = (ROOT / "lib" / "ffmpeg_android.sh").read_text()
        self.assertIn("--retry-all-errors", text)
        self.assertIn("--retry 5", text)


class TestSafCommitAndMirror(unittest.TestCase):
    def test_saf_commit_validates_source_and_truncates_safely(self):
        java_files = [
            ROOT / "templates" / "android" / "SafActivity.java",
            ROOT / "templates" / "android" / "__CLASS__.java",
            *sorted((ROOT / "adapters").glob("*/java/com/artcraft/*/*Activity.java")),
        ]
        for path in java_files:
            text = path.read_text()
            self.assertIn("if (!srcFile.isFile())", text, path)
            self.assertIn("try (InputStream in = new FileInputStream(srcFile))", text, path)
            self.assertLess(
                text.index("try (InputStream in = new FileInputStream(srcFile))"),
                text.index("OutputStream out = openSafOutputStream(uri)"),
                f"openSafOutputStream must run after FileInputStream opens in {path}",
            )
            self.assertIn("fos.getChannel().truncate(0)", text, path)
            self.assertIn("fd.sync()", text, path)

    def test_save_mirrors_have_settle_flush_and_family(self):
        rust_files = [
            ROOT / "templates" / "android" / "saf_bridge.rs",
            ROOT / "adapters" / "solidcraft" / "src" / "lib.rs",
            *sorted((ROOT / "adapters").glob("*/src/saf.rs")),
        ]
        for path in rust_files:
            text = path.read_text()
            self.assertIn("SETTLE_DELAY", text, path)
            self.assertIn("pub fn flush(", text, path)
            self.assertIn("fn family(", text, path)
            self.assertIn("Ok(status) if status == \"NONE\" || status == \"OK\" => {", text, path)


class TestSolidCraftAndSignatureFixes(unittest.TestCase):
    def test_solidcraft_wraps_pthread_keys(self):
        c_src = (ROOT / "adapters" / "solidcraft" / "tls_keys_wrap.c").read_text()
        build_rs = (ROOT / "adapters" / "solidcraft" / "build.rs").read_text()
        self.assertIn("__wrap_pthread_key_create", c_src)
        self.assertIn("MAX_VKEYS", c_src)
        self.assertIn("--wrap={sym}", build_rs)

    def test_launcher_recovers_from_signature_mismatch(self):
        updater = (
            ROOT / "launcher" / "apps" / "artcraft-launcher-android"
            / "android" / "app" / "src" / "main" / "java" / "com" / "artcraft" / "launcher" / "Updater.java"
        ).read_text()
        bridge = (ROOT / "launcher" / "apps" / "artcraft-launcher-android" / "src" / "bridge.rs").read_text()
        backend = (ROOT / "launcher" / "apps" / "artcraft-launcher-android" / "src" / "backend.rs").read_text()
        self.assertIn("signature_mismatch", updater)
        self.assertIn("SIGNATURE_MISMATCH", bridge)
        self.assertIn("SIGNATURE_MISMATCH", backend)


if __name__ == "__main__":
    unittest.main()
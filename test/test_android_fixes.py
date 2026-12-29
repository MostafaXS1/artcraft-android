#!/usr/bin/env python3
"""Tests for the Android platform fixes (signing, SAF, associations, export folders)."""

import json
import re
import shutil
import subprocess  # nosec B404 - test harness runs trusted local tools, always with shell=False
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import file_associations  # noqa: E402


def _between(text, start, end):
    """The slice of `text` from `start` up to the following `end` (for region assertions)."""
    begin = text.index(start)
    return text[begin : text.index(end, begin + len(start))]


class TestWindowInsets(unittest.TestCase):
    def test_android_insets_applied_once_in_egui_winit(self):
        # #236: screen_rect is pre-inset on Android; also reporting safe_area_insets
        # made egui subtract them again for content_rect, shifting every
        # content_rect consumer one bar height below the panel UI in windowed mode.
        for rel in (
            "vendor/egui-winit/src/lib.rs",
            "vendor/egui-winit-0.36/src/lib.rs",
            "vendor/egui-winit-0.34/src/lib.rs",
        ):
            text = (ROOT / rel).read_text()
            self.assertIn(
                "Pos2::new(safe_insets_points.left, safe_insets_points.top)", text, rel
            )
            self.assertNotIn(
                "self.egui_input.safe_area_insets = Some(egui::SafeAreaInsets(safe_insets_points))",
                text,
                rel,
            )
        patch = (ROOT / "lib" / "patch_egui_winit_safe_area.py").read_text()
        self.assertNotIn(
            "self.egui_input.safe_area_insets = Some(egui::SafeAreaInsets(safe_insets_points))",
            patch,
        )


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

    def test_packaging_builds_separate_abi_apks_without_universal(self):
        packaging = (ROOT / "lib" / "packaging.sh").read_text()
        self.assertIn("artcraft_packaging_abis()", packaging)
        self.assertIn('final_apk="$ROOT/output/$APP-$APP_VERSION-$detected.apk"', packaging)
        self.assertIn("universal APKs are not built", packaging)
        self.assertIn("Gradle did not produce an APK for requested ABI", packaging)

    def test_ci_keeps_the_keystore_password_when_no_secret_is_set(self):
        workflow = (ROOT / ".github" / "workflows" / "build.yml").read_text()
        self.assertNotIn('echo "${ARTCRAFT_KEYSTORE_PASSWORD:-android}"', workflow)
        self.assertIn('if [ -n "$ARTCRAFT_KEYSTORE_PASSWORD" ]; then', workflow)


class TestSafMultiple(unittest.TestCase):
    def test_every_picker_allows_multiple_selection(self):
        files = list((ROOT / "templates" / "android").glob("*.java"))
        files += [p for p in (ROOT / "adapters").glob("*/java/com/anything/*/*.java") if "tracedraw" not in p.parts]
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
                [shutil.which("bash"), str(ROOT / "lib" / "export_paths.sh"), str(Path(tmp))],
                capture_output=True,
                text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, result.stderr)
            text = (src / "lib.rs").read_text()
            for var in ("XDG_PICTURES_DIR", "XDG_VIDEOS_DIR", "XDG_DOCUMENTS_DIR"):
                self.assertIn(var, text)
            self.assertIn("/storage/emulated/0/Pictures", text)
            self.assertIn("/storage/emulated/0/Movies", text)

            # A second run changes nothing.
            before = text
            subprocess.run(
                [shutil.which("bash"), str(ROOT / "lib" / "export_paths.sh"), str(Path(tmp))],
                capture_output=True,
                text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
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
                '        let spawned = !browser\n'
                '            && threads()\n'
                '            && std::thread::Builder::new()\n'
                '                .name("open-meshing".into())\n'
                '                .spawn(move || {\n'
            )
            result = subprocess.run(
                [sys.executable, str(ROOT / "lib" / "upstream_patches.py"), str(src), "solidcraft", "SolidCraft"],
                capture_output=True,
                text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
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
                text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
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
        self.assertIn('rfd_dep = \'rfd = "0.17"\\n\' if re.search(r"\\brfd::", ui_text) or app in ("pdfcraft", "materialcraft", "texturecraft", "designcraft") or (app == "wordcraft" and not wordcraft_islahi_recipe)', text)
        self.assertIn('self.inner.show_file_dialogs(Some(&*frame));', text)
        # Ensure browser-download bypass (`download: Some(...)` / `open_async: Some(...)`) is removed from DesignCraft's SAF recipe.
        dc_section = text.split('"designcraft": {', 1)[1].split('"deckcraft": {', 1)[0]
        self.assertNotIn("download:", dc_section)
        self.assertNotIn("open_async:", dc_section)
        self.assertIn("RFD_SAF_SETUP", dc_section)
        self.assertIn("RFD_SAF_POLL", dc_section)

    def test_wordcraft_host_files_reach_the_system_picker(self):
        """WordCraft 0.20 picks through `host.files()`; the default host answers every pick cancelled (#237)."""
        text = (ROOT / "lib" / "launcher_generator.py").read_text()
        wc_section = text.split('    "wordcraft": {\n        "activity"', 1)[1].split('    "effectcraft": {', 1)[0]
        # The recipe an older tree (no `WordApp::with_host`) gets is unchanged: no host code in it.
        self.assertNotIn("craft::host", wc_section)
        self.assertIn("RFD_SAF_SETUP", wc_section)
        host = text.split("WORDCRAFT_HOST_FILES = '''", 1)[1].split("'''", 1)[0]
        self.assertIn("impl craft::host::Files for AndroidFiles {", host)
        self.assertIn(".files(Arc::new(AndroidFiles { bridge, state }))", host)
        # WordCraft's pick ids never meet rfd's (rfd::artcraft_saf counts from 1).
        self.assertIn("const SAF_HOST_PICKS: u64 = 1 << 48;", host)
        self.assertIn("let id = SAF_HOST_PICKS + saf_next_id(&self.state);", host)
        poll = text.split("WORDCRAFT_HOST_FILES_POLL = '''", 1)[1].split("'''", 1)[0]
        # The picker's answers are taken off its queue and handed to the pick that asked...
        self.assertIn("bridge.poll()", poll)
        self.assertIn("saf_lock(&state.answers).insert(id, picked);", poll)
        self.assertIn("craft::host::Picked::Saved {", poll)
        # ...an rfd dialog started by RFD_SAF_SETUP still gets its answer...
        self.assertIn("if id < SAF_HOST_PICKS {", poll)
        self.assertIn("rfd::artcraft_saf::deliver(id,", poll)
        # ...a forgotten pick's late answer is dropped before anything is tracked...
        forgotten = "let Some(pick) = saf_lock(&state.picks).remove(&id) else { continue };"
        self.assertIn(forgotten, poll)
        host_part = poll.split(forgotten, 1)[1]
        self.assertIn("state.mirror.track(id, path);", host_part)
        # ...and a single-file Open keeps only the first of the picker's paths.
        self.assertLess(host_part.index("paths.truncate(1);"), host_part.index("state.mirror.track(id, path);"))
        # The host, its fields and its poll are added only where the source lets the launcher replace the host.
        guard = text.split('if app == "wordcraft" and not wordcraft_islahi_recipe and re.search(r"pub fn with_host\\b", ui_text):', 1)[1].split("\n\n", 1)[0]
        self.assertIn("WORDCRAFT_HOST_FILES_FIELDS", guard)
        self.assertIn("+ WORDCRAFT_HOST_FILES\n", guard)
        self.assertIn('_wordcraft["poll"] = WORDCRAFT_HOST_FILES_POLL', guard)
        self.assertIn("inner = inner.with_host(saf_host(saf_bridge.clone_ref(), std::sync::Arc::clone(&saf_state)));", guard)

    def test_wordcraft_applies_its_theme_language_and_settings(self):
        """WordCraft's Interface theme and language reach the craft runtime, as on the desktop (#247)."""
        text = (ROOT / "lib" / "launcher_generator.py").read_text()
        # Only a tree with every entry point the launcher calls gets the new code; any other keeps
        # the recipe it had.
        gate = text.split("wordcraft_settings = (\n", 1)[1].split("\n)\n", 1)[0]
        self.assertIn('app == "wordcraft"', gate)
        for entry in ("with_host", "with_settings", "frame_input", "legacy_ui_json_slots", "lang_from_tag"):
            self.assertIn(f'r"pub fn {entry}\\b"', gate)
        self.assertIn("r'\"WORDCRAFT_LANGUAGE\"'", gate)
        # Every frame starts with WordCraft's input, which carries the theme and binds the language.
        frame = text.split("    if wordcraft_settings and not wordcraft_islahi_recipe:\n        inner_hook = ", 1)[1].split("\n    # The Android back button", 1)[0]
        self.assertIn('"self.before_input(ctx, raw);"', frame)
        self.assertIn("craft::ui::shell::embed::before_input(ctx, |out| {", frame)
        self.assertIn("let input = self.inner.frame_input(out);", frame)
        # Android's light/dark mode reaches the runtime as the desktop's integration reports it...
        self.assertIn("raw.events.extend(raw.system_theme.map(egui::Event::SystemTheme));", frame)
        # ...and egui (so the system bars) follows the theme the runtime draws.
        self.assertIn("craft::theme::ModeChoice::Dark => egui::Theme::Dark,", frame)
        self.assertIn("ctx.set_theme(drawn);", frame)
        # The settings live in WordCraft's own store, where the desktop keeps them, and a launcher's
        # old ui.json is imported once rather than overwritten.
        settings = text.split("WORDCRAFT_SETTINGS = '''", 1)[1].split("'''", 1)[0]
        self.assertIn("wordcraft_control_key::settings_dir()", settings)
        self.assertIn("OpenOptions::new(Location::Dir(dir)).legacy(legacy)", settings)
        self.assertIn("for folder in launcher_dir.iter().chain(std::iter::once(&dir))", settings)
        self.assertIn('LegacyFile { paths: vec![folder.join("ui.json")], parse: legacy_ui_json_slots }', settings)
        self.assertIn('std::env::set_var("WORDCRAFT_LANGUAGE", tag);', settings)
        self.assertIn('jni_str!("android/os/LocaleList")', settings)
        # Saving goes through the store, and says whether it reached the disk.
        self.assertIn("WORDCRAFT_SETTINGS_FROM_FILE.store(report.source == Source::File,", settings)
        saver = settings.split("fn save_wordcraft_settings(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("store.set(prefs);", saver)
        self.assertIn("if store.is_read_only() {\n        return false;", saver)
        self.assertIn("match store.flush() {\n        Ok(()) => true,", saver)
        host =text.split("WORDCRAFT_SETTINGS_HOST = '''", 1)[1].split("'''", 1)[0]
        self.assertIn(".settings(Arc::new(settings.clone()))", host)
        self.assertIn(".lang(lang.craft_lang())", host)
        self.assertNotIn("Lang::EN", host)
        applied = text.split("if wordcraft_settings and not wordcraft_islahi_recipe:\n    _wordcraft = SAF_RECIPES", 1)[1].split("\n\n", 1)[0]
        self.assertIn(".with_settings(word_settings);", applied)
        persist = text.split('if wordcraft_settings and not wordcraft_islahi_recipe:\n    PERSIST_RECIPES["wordcraft"] = {', 1)[1].split("\n\n", 1)[0]
        self.assertNotIn('"ui.json"', persist)
        self.assertIn("let _ = save_wordcraft_settings(inner.prefs());", persist)
        self.assertIn('UI_SCALE_BOOTSTRAP.pop("wordcraft", None)', persist)
        # Any size saved before #247 (chosen while it had no effect) goes back to Auto, once, and
        # the marker is written only after that reset is saved.
        self.assertIn("let before_247 = !WORDCRAFT_SETTINGS_FROM_FILE.load(", persist)
        self.assertIn("if before_247 && inner.ui.interface_size != @UI@::theme::InterfaceSize::AUTO {", persist)
        self.assertNotIn("Some(150)", persist)
        reset = persist.index("saved = save_wordcraft_settings(inner.prefs());")
        marker = persist.index('if saved {\n            persist_write(dir, "wordcraft_interface_size", b"auto");')
        self.assertLess(reset, marker)
        # The density probe's only caller was the bootstrap, so it is left out with it.
        self.assertNotIn("device_is_high_density", persist)
        self.assertIn('persist_env_call += "    wordcraft_system_language(&android_app);\\n"', text)
        self.assertIn('"settings"] }\\n\'', text.split("    elif wordcraft_settings:\n        # `craft::settings`", 1)[1].split("\n\n", 1)[0])
        # The runtime starts from the system's real mode and the saved language's fonts.
        install = text.split("    if wordcraft_settings and not wordcraft_islahi_recipe:\n        # The system reader starts", 1)[1].split("    theme_line = (", 1)[0]
        self.assertIn('"system.report_theme(if dark_mode {",', install)
        self.assertIn('"&wordcraft_ui_egui::ui_fonts(wordcraft_lang()),",', install)

    def test_coiman_defaults_home_and_prefix(self):
        text = (ROOT / "adapters" / "coiman-tablet" / "shim" / "termux_shim.c").read_text()
        # The C string literal escapes the quotes: "... export HOME=\"${HOME:-%s}\"\n".
        self.assertIn('export HOME=\\"${HOME:-', text)
        self.assertIn('export PREFIX=\\"${PREFIX:-', text)
        self.assertIn("safe.directory", text)
        self.assertIn("core.filemode", text)
        self.assertIn("mounts.tsv", text)
        self.assertIn("stat -c", text)

        tools_rs = (ROOT / "adapters" / "coiman-tablet" / "patches" / "android_termux.rs").read_text()
        self.assertIn("pub fn probe_tool(", tools_rs)
        self.assertIn("translate_lsp_to_termux", tools_rs)
        self.assertIn("pub fn list_termux_dir(", tools_rs)
        self.assertIn("pub fn materialize_termux_folder(", tools_rs)
        self.assertIn("pub fn materialize_termux_file(", tools_rs)

        adapter_lib = (ROOT / "adapters" / "coiman-tablet" / "src" / "lib.rs").read_text()
        self.assertIn("coiman_ide::hooks::set_file_picker", adapter_lib)
        self.assertIn("sync_termux_mounts", adapter_lib)
        self.assertIn("sync_mounts_async", adapter_lib)

        prepare_sh = (ROOT / "adapters" / "coiman-tablet" / "prepare.sh").read_text()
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

    def test_rscode_opens_termux_folders_via_saf_mirror(self):
        prepare_sh = (ROOT / "adapters" / "rscode" / "prepare.sh").read_text()
        self.assertIn("com.termux.documents", prepare_sh)
        self.assertIn("TERMUX_AUTHORITY.equals(tree.getAuthority())", prepare_sh)
        self.assertIn("openTermuxTree(id, tree)", prepare_sh)
        self.assertIn("mounts.tsv", prepare_sh)
        self.assertIn("syncTermuxMounts()", prepare_sh)
        self.assertIn("loadTermuxMounts();", prepare_sh)
        shim = (ROOT / "adapters" / "rscode" / "shim" / "termux_shim.c").read_text()
        self.assertIn("mounts.tsv", shim)


class TestBuildPatches(unittest.TestCase):
    def test_vendored_egui_winit_reports_mouse_motion_repaint(self):
        for rel in ("vendor/egui-winit/src/lib.rs", "vendor/egui-winit-0.36/src/lib.rs"):
            text = (ROOT / rel).read_text()
            self.assertIn("pub fn mouse_motion_needs_repaint(&self) -> bool", text, rel)

    def test_vendored_winit_reports_a_dropped_window_as_destroyed(self):
        # eframe leaves its event loop after a closed root viewport only on the next window event:
        # without `Destroyed` on Android, File > Exit waited for another tap (#203).
        text = (ROOT / "vendor" / "winit" / "src" / "platform_impl" / "android" / "mod.rs").read_text()
        self.assertIn("impl Drop for Window {\n    fn drop(&mut self) {\n        self.drop_notifier.notify();", text)
        check = text.index("if self.window_dropped.get_and_reset() && self.window_present {")
        destroyed = text.index("event: event::WindowEvent::Destroyed,", check)
        # The close frame drops the window inside `RedrawRequested`, so the report must come after
        # that dispatch in the same iteration, and before `AboutToWait`.
        redraw = text.rindex("event: event::WindowEvent::RedrawRequested,", 0, check)
        about_to_wait = text.index("callback(event::Event::AboutToWait", destroyed)
        self.assertLess(redraw, check)
        self.assertLess(destroyed, about_to_wait)
        # Nothing is reported before the first `InitWindow` (`window_present` starts false), and a
        # second run of the same event loop starts without a stale drop.
        self.assertIn("window_present: false,", text)
        self.assertIn("self.cause = StartCause::Init;\n            // A window dropped as the last run ended", text)

    def test_rustgis_finishes_the_activity_once_eframe_closes(self):
        # RustGIS runs on crates.io winit, so it ends the Activity itself, from `on_exit` (only a
        # close its unsaved-changes guard let through gets there), not on `quit_requested`.
        text = (ROOT / "adapters" / "rustgis" / "src" / "lib.rs").read_text()
        on_exit = text[text.index("    fn on_exit(&mut self) {"):]
        self.assertIn("        finish_activity(&self.app);\n    }\n}", on_exit)
        self.assertIn('env.call_method(&*activity, jni_str!("finish"), jni_sig!("()V"), &[])?;', text)
    def test_vendored_egui_stack_builds_with_the_newer_fork_eframe(self):
        """eframe at storytold/egui 6efc3174 (PhotoCraft 0.24.3, VectorCraft 0.25.3) is built against these copies."""
        winit = (ROOT / "vendor/egui-winit/src/lib.rs").read_text(encoding="utf-8")
        # ViewportBuilder fields that only some egui builds have (`tool_window`) must not break the destructure.
        self.assertRegex(winit, r"\.\.\s*\}\s*=\s*viewport_builder;")
        recreated = (ROOT / "vendor/egui-winit/src/recreated_window.rs").read_text(encoding="utf-8")
        self.assertIn("pub struct RecreatedWindowBounds", recreated)
        for name in (
            "has_window_state_command",
            "recreated_window_visibility",
            "replacement_window_visibility",
            "take_window_positioning_commands",
        ):
            # Defined in the copied module and re-exported from the crate root, where eframe looks.
            self.assertRegex(recreated, rf"pub fn {name}\b")
            self.assertIn(name, winit)
        self.assertIn("RecreatedWindowBounds", winit)
        wgpu = (ROOT / "vendor/egui-wgpu/src/winit.rs").read_text(encoding="utf-8")
        self.assertIn("pub fn set_viewport_transparent(", wgpu)
        self.assertIn("pub fn viewport_transparent(", wgpu)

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
                text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(result.returncode, 0, result.stderr)
            text = offer.read_text()
            self.assertIn('not(target_os = "android")', text)
            self.assertIn("mod android;", text)
            self.assertIn("use self::android as platform;", text)
            self.assertTrue((offer.parent / "android.rs").is_file())
            # The Android offer delegates to arboard (a no-op write made PDFCraft's copy/paste
            # do nothing, #303) and reports the system clipboard's text format.
            stub = (offer.parent / "android.rs").read_text()
            self.assertIn("arboard_write(handle, plan)", stub)
            self.assertIn("arboard::Clipboard::new()", stub)
            self.assertIn("out.push(TEXT.to_owned());", stub)
            self.assertNotIn("Ok(0)", stub)
            # Idempotent: a second run leaves the file alone.
            before = text
            subprocess.run(
                [sys.executable, str(ROOT / "lib" / "cargo_patches.py"), "patch-craft-libs", str(cargo_home)],
                capture_output=True,
                text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(offer.read_text(), before)

    def test_gradle_enables_v1_v2_v3_with_agp_8_property_names(self):
        # Enable all signing schemes explicitly with AGP 8.7's property names; apksigner needs
        # --min-sdk-version 21 to report v1/v2 for minSdk 28 APKs (#301).
        gen = (ROOT / "lib" / "android_project.py").read_text(encoding="utf-8")
        for line in ("enableV1Signing = true", "enableV2Signing = true", "enableV3Signing = true"):
            self.assertIn(line, gen)
        self.assertNotIn("v1SigningEnabled true", gen)
        self.assertNotIn("enableV1Signing true", gen)
        launcher_path = ROOT / "launcher/app/src/main/kotlin/com/anything/launcher/MainActivity.kt"
        if launcher_path.exists():
            # Native Android Droid-ify fork: the signing schemes live in the Kotlin Gradle DSL.
            launcher = (ROOT / "launcher/app/build.gradle.kts").read_text(encoding="utf-8")
            for line in ("enableV1Signing = true", "enableV2Signing = true", "enableV3Signing = true"):
                self.assertIn(line, launcher)
            self.assertIn('applicationId = "com.anything.launcher"', launcher)
            self.assertNotIn("v1SigningEnabled true", launcher)
            self.assertNotIn("enableV1Signing true", launcher)
        else:
            launcher = (ROOT / "launcher/apps/artcraft-launcher-android/android/app/build.gradle").read_text(encoding="utf-8")
            for line in ("enableV1Signing = true", "enableV2Signing = true", "enableV3Signing = true"):
                self.assertIn(line, launcher)
            self.assertNotIn("v1SigningEnabled true", launcher)
            self.assertNotIn("enableV1Signing true", launcher)
        toolchain = (ROOT / "lib/toolchain.sh").read_text(encoding="utf-8")
        self.assertIn("--min-sdk-version 21", toolchain)
        self.assertIn("missing_schemes", toolchain)
        self.assertIn("is missing required signing scheme", toolchain)

    def test_arboard_android_html_copy_writes_text(self):
        text = (ROOT / "vendor/arboard/src/platform/android.rs").read_text(encoding="utf-8")
        self.assertIn("pub(crate) fn set_html", text)
        self.assertIn("self.set_text(text)", text)

    def test_incoming_uri_copy_streams_and_rejects_zero_bytes(self):
        java_files = [Path("templates/android/SafActivity.java"), Path("templates/android/__CLASS__.java")]
        java_files += [p for p in sorted(Path("adapters").glob("*/java/com/anything/*/*.java")) if "tracedraw" not in p.parts]
        checked = 0
        for rel in java_files:
            text = (ROOT / rel).read_text(encoding="utf-8")
            if "copyStreamBytes" not in text:
                continue
            checked += 1
            self.assertIn("returned 0 bytes for", text, str(rel))
            self.assertIn("copyStreamBytes(in, out)", text, str(rel))
            self.assertIn('"file".equalsIgnoreCase(uri.getScheme())', text, str(rel))
            # A zero-byte staged file is deleted instead of being handed to the app (#294).
            self.assertIn("destination.delete();", text, str(rel))
        self.assertEqual(checked, 26)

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
                text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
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
                text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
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
                text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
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
                text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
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
            *[p for p in sorted((ROOT / "adapters").glob("*/java/com/anything/*/*Activity.java")) if "tracedraw" not in p.parts],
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

    @staticmethod
    def _method(text, signature):
        start = text.index(signature)
        end = text.index("\n    }\n", start)
        return text[start:end]

    def test_sibling_writes_only_resolve_to_save_targets(self):
        """A sidecar beside an opened document (RAW Develop's photo.xmp beside photo.CR2) must
        never be committed into it; only a Save target may take a sibling write."""
        java_files = [
            ROOT / "templates" / "android" / "SafActivity.java",
            ROOT / "templates" / "android" / "__CLASS__.java",
            *sorted((ROOT / "adapters").glob("*/java/**/*Activity.java")),
        ]
        checked = 0
        for path in java_files:
            text = path.read_text()
            if "uriForSibling(" not in text:
                continue
            checked += 1
            flat = lambda s: re.sub(r"\s+", " ", s)  # noqa: E731
            sibling = flat(self._method(text, "private String uriForSibling(String path)"))
            # Every candidate is classified by its save mark, an opened one blocks the answer,
            # and nothing is returned from inside the scan.
            self.assertIn("if (!all.containsKey(SAVE_TARGET_MARKER + staged)) { opened = staged; }", sibling, path)
            self.assertIn("if (extended != null && opened == null) return extended;", sibling, path)
            self.assertIn("if (opened != null) { ALogger.w(TAG,", sibling, path)
            self.assertIn("targetParent.equals(stagedParent)", sibling, path)
            loop = sibling[sibling.index("for (Map.Entry"):sibling.index("} catch (Exception e)")]
            self.assertNotIn("return", loop, path)
            remember = flat(self._method(text, "private void rememberUri(File path, Uri uri, boolean saveTarget)"))
            self.assertIn("edit.putBoolean(SAVE_TARGET_MARKER + path.getAbsolutePath(), true)", remember, path)
            self.assertIn("edit.remove(SAVE_TARGET_MARKER + path.getAbsolutePath())", remember, path)
            self.assertIn("rememberUri(path, uri, false);", self._method(text, "private void rememberUri(File path, Uri uri)"), path)
            # Exactly one mapping is a Save target: the Save picker's result.
            saves = re.findall(r"rememberUri\([^)]*, true\);\s*enqueue(?:Save\(|Paths\(id, \"save\")", text)
            self.assertEqual(len(saves), 1, path)
            self.assertEqual(len(re.findall(r"rememberUri\([^)]*, true\)", text)), 1, path)
            # PhotoCraft never rewrites the extension of a picked save path: no different-extension
            # answer at all.
            if path.name == "PhotoCraftActivity.java":
                self.assertNotIn("return replaced", sibling)
            else:
                self.assertIn("if (replacedCount == 1) return replaced;", sibling, path)
        self.assertGreaterEqual(checked, 20)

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
        legacy_root = ROOT / "launcher/apps/artcraft-launcher-android"
        if legacy_root.is_dir():
            updater = (
                legacy_root / "android/app/src/main/java/com/artcraft/launcher/Updater.java"
            ).read_text()
            bridge = (legacy_root / "src/bridge.rs").read_text()
            backend = (legacy_root / "src/backend.rs").read_text()
            self.assertIn("signature_mismatch", updater)
            self.assertIn("SIGNATURE_MISMATCH", bridge)
            self.assertIn("SIGNATURE_MISMATCH", backend)
            return
        # Native Android fork: every downloaded APK is verified before it reaches the installer.
        validator = (
            ROOT / "launcher/app/src/main/kotlin/com/anything/launcher/service/ReleaseFileValidator.kt"
        ).read_text()
        self.assertIn("integrity_check_error_DESC", validator)
        self.assertIn("invalid_metadata_error_DESC", validator)
        self.assertIn("invalid_signature_error_DESC", validator)


@unittest.skipUnless(
    (ROOT / "launcher/apps/artcraft-launcher-android/src/backend.rs").exists(),
    "legacy Rust launcher replaced by the native Android fork",
)
class TestLauncherInstallJobs(unittest.TestCase):
    """Regression tests for the launcher being unable to install apps, or to download several
    at once. One worker thread used to run every download and installer prompt in series (a
    queued install showed no progress, Pause/Cancel could not reach it, and duplicate taps
    queued duplicate downloads); detection queued behind install prompts on the bridge lock;
    the unknown-apps permission was answered before the user came back from Settings; and two
    apps' renamed GitHub repos made their releases unfindable. The behavior is covered by the
    Rust tests in the Android crate (bridge/jobs/catalog); these tests pin the wiring that
    lives in the Android-only backend and the Java bridge, which host builds cannot compile."""

    @classmethod
    def setUpClass(cls):
        launcher = ROOT / "launcher" / "apps" / "artcraft-launcher-android"
        cls.backend = (launcher / "src" / "backend.rs").read_text()
        cls.bridge = (launcher / "src" / "bridge.rs").read_text()
        cls.catalog_rs = (launcher / "src" / "catalog.rs").read_text()
        cls.catalog_json = json.loads((launcher / "app-catalog.json").read_text())
        cls.activity = (
            launcher / "android" / "app" / "src" / "main" / "java" / "com" / "anything" / "launcher" / "ArtCraftLauncherActivity.java"
        ).read_text()
        cls.updater = (
            launcher / "android" / "app" / "src" / "main" / "java" / "com" / "anything" / "launcher" / "Updater.java"
        ).read_text()

    def test_installs_start_on_their_own_threads(self):
        # No single worker draining a job channel again: that serialized every download and
        # every (up to five-minute) installer prompt behind the previous app's.
        self.assertNotIn("fn worker_main", self.backend)
        self.assertNotIn("enum Job", self.backend)
        self.assertNotIn("jobs.send", self.backend)
        self.assertNotIn("mpsc::channel", self.backend)

    def test_a_job_is_claimed_before_its_thread_starts(self):
        # Registration must happen on the UI thread, before the spawn: a job still downloading
        # or queued for the installer has to be visible to Pause/Cancel and to the duplicate
        # check, or it looks dead and a second tap queues a second download.
        for arm, following in (
            ("Command::Install { app }", "Command::Uninstall { app }"),
            ("Command::Uninstall { app }", "Command::Launch { app, args: _ }"),
        ):
            region = _between(self.backend, arm, following)
            self.assertIn("jobs.claim(&app)", region, arm)
            self.assertIn("thread::spawn", region, arm)
            self.assertLess(region.index("jobs.claim(&app)"), region.index("thread::spawn"), arm)
            self.assertIn("JobGuard::new", region, arm)
        self.assertEqual(self.backend.count("JobGuard::new"), 2)

    def test_only_the_installer_step_is_serialized(self):
        # Downloads run outside the queue (in parallel); the PackageInstaller confirmation,
        # which Android shows one at a time, is the only serialized step, for installs and
        # uninstalls alike. The queue is cancellable while waiting, hence the Waiting phase.
        self.assertGreaterEqual(self.backend.count("INSTALLER.alone"), 2)
        self.assertIn("JobPhase::Waiting", self.backend)
        install = _between(self.backend, "fn install(shared:", "fn percent(")
        self.assertLess(install.index("http.download"), install.index("INSTALLER.alone"))
        uninstall = _between(self.backend, "fn uninstall(shared:", "fn now_seconds(")
        self.assertIn("INSTALLER.alone", uninstall)

    def test_checks_and_detection_do_not_block_installs(self):
        check = _between(self.backend, "Command::CheckForUpdates { force }", "Command::Detect =>")
        self.assertIn("checking.swap(true", check)
        self.assertIn("thread::spawn", check)
        self.assertIn("fn coordinator_main", self.backend)
        self.assertIn("request_detect(&self.shared, &self.bridge)", self.backend)
        # Detection gives up quickly while an install prompt holds the bridge, instead of
        # queueing behind it for minutes; the coordinator retries.
        versions = _between(self.bridge, "pub fn installed_versions", "pub fn install_apk")
        self.assertIn("ask_with_lock_timeout", versions)
        self.assertIn("TryLockError::WouldBlock", self.bridge)

    def test_bridge_requests_are_published_atomically(self):
        # Java polls request.json every 150 ms; a direct write could be read half-written.
        region = _between(self.bridge, "fn write_request", "fn wait_for_response")
        self.assertIn("request.json.tmp", region)
        self.assertIn("fs::rename(&tmp, &path)", region)

    def test_unknown_apps_permission_answer_waits_for_the_user(self):
        # Answering "permission" up front made Rust report failure (and drop the eventual
        # success) even though Java then installed the app on return from Settings.
        install = _between(self.updater, "void installApkFile", "private void startAppInstall")
        self.assertNotIn('answerBridge(false, "permission")', install)
        self.assertIn("ACTION_MANAGE_UNKNOWN_APP_SOURCES", install)
        resume = _between(self.updater, "void resumePendingInstalls", "void installApkFile")
        self.assertIn('answerBridge(false, "permission")', resume)
        self.assertIn("canRequestPackageInstalls", resume)
        # The session handed to PackageInstaller carries the size and reason like the other
        # install paths in this file.
        session = _between(self.updater, "private void startAppInstall", "private void registerAppReceiver")
        self.assertIn("params.setSize(apk.length())", session)
        self.assertIn("setInstallReason", session)

    def test_catalog_release_repos_match_the_generated_rust(self):
        # catalog.rs is generated from app-catalog.json; a repo rename (or any edit) applied
        # to only one silently breaks that app's release lookup in the launcher.
        expected = {}
        for section in ("official_apps", "community_apps"):
            for app in self.catalog_json[section]:
                if app.get("release"):
                    expected[app["id"]] = (app["release"]["repo"], app["release"]["asset"])
        generated = {
            app_id: (repo, asset)
            for app_id, repo, asset in re.findall(
                r'\("([^"]+)", ReleaseSource \{ repo: "([^"]+)", asset_pattern: Some\("([^"]+)"\) \}\)',
                self.catalog_rs,
            )
        }
        self.assertEqual(generated, expected)
        # ProCraft/CapCraft's org was renamed on GitHub (artcraft-android/* 301s). Under the
        # old name the lookup drops every asset on URL-prefix mismatch and the apps can
        # never be installed from the launcher.
        self.assertEqual(expected["procraft"], ("bearcraft-studios/procraft", "procraft-*-android-arm64.apk"))
        self.assertEqual(expected["capcraft"], ("bearcraft-studios/capcraft-android", "capcraft-android-*.apk"))

    def test_install_receivers_register_before_the_session_commits(self):
        # Posting the registration from the worker thread raced the installer's first status
        # broadcast: a broadcast that arrives before its receiver exists is lost for good,
        # so no confirmation prompt is ever shown and the bridge request only times out.
        # All three install paths register synchronously, before committing the session.
        app_session = _between(self.updater, "private void startAppInstall", "private void registerAppReceiver")
        self.assertIn("registerAppReceiver();", app_session)
        self.assertNotIn("main.post(this::registerAppReceiver)", app_session)
        self.assertLess(app_session.index("registerAppReceiver();"), app_session.index("net.execute"))
        for start, end in (
            ("private void installApk(File apk", "void resumePendingInstalls"),
            ("private void installLauncherApk", "private void registerReceiver"),
        ):
            region = _between(self.updater, start, end)
            self.assertIn("registerReceiver();", region, start)
            self.assertNotIn("main.post(this::registerReceiver)", region, start)

    def test_can_request_installs_is_api_guarded(self):
        # canRequestPackageInstalls() only exists on API 26+ (the launcher's minSdk is 24);
        # calling it below that fails to link with an Error the poll loop's catch (Exception)
        # cannot catch, killing installs before any prompt. Every call site goes through the
        # guarded helper; the unguarded call survives only inside it.
        self.assertIn("private boolean canRequestInstalls()", self.updater)
        self.assertIn("Build.VERSION_CODES.O", self.updater)
        self.assertEqual(self.updater.count("activity.getPackageManager().canRequestPackageInstalls()"), 1)

    def test_a_stuck_pending_prompt_cannot_block_the_bridge(self):
        # checkRequest refuses to process anything while a picker/uninstall request is
        # pending; if its result is ever lost (recreation, killed prompt), every later
        # request—installs included—would wait forever. onResume answers a leftover pending
        # request from current state, after onActivityResult has had its chance to arrive.
        resume = _between(self.activity, "protected void onResume()", "public void onWindowFocusChanged")
        self.assertIn("pendingUninstallId != -1", resume)
        self.assertIn("pendingId != -1", resume)
        self.assertEqual(
            self.activity.count('answer(new JSONObject().put("id", uninstallId).put("success", removed))'), 2
        )

    def test_install_path_logs_its_steps(self):
        # The whole prompt chain (bridge request -> permission -> session -> status ->
        # confirmation) must be diagnosable from logcat alone; a silent no-prompt failure
        # is otherwise undebuggable from a bug report.
        for marker in (
            "installApkFile pkg=",
            "install session starting",
            "install session committed",
            "install status received",
            "install confirmation component=",
        ):
            self.assertIn(marker, self.updater)

    def test_stored_confirmation_is_not_dispatched_twice(self):
        # Re-dispatching the stored confirmation on every resume stacked a second prompt
        # for the same session (confirming the top copy left the duplicate behind, so the
        # prompt "appeared again" after a successful install). Only a confirmation whose
        # foreground dispatch never happened (a background start silently BAL-blocked) is
        # re-dispatched; every terminal status and every new confirmation resets the flag.
        resume = _between(self.updater, "void resumePendingInstalls", "void installApkFile")
        self.assertIn("!pendingConfirmationDispatched", resume)
        self.assertIn("dispatchConfirmation(pendingConfirmation)", resume)
        helper = _between(self.updater, "private void dispatchConfirmation", "private static Intent resolveConfirmationIntent")
        self.assertIn("hasWindowFocus", helper)
        self.assertIn("pendingConfirmationDispatched = true", helper)
        self.assertGreaterEqual(self.updater.count("pendingConfirmationDispatched = false"), 5)
        self.assertEqual(self.updater.count("pendingConfirmationDispatched = true"), 1)


if __name__ == "__main__":
    unittest.main()

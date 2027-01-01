#!/usr/bin/env python3
"""Unit tests for adapters in adapters/."""

import os
from pathlib import Path
import re
import shutil
import subprocess  # nosec B404 - test harness runs trusted local tools, always with shell=False
import sys
import tomllib
import unittest

ROOT = Path(__file__).resolve().parent.parent
ADAPTERS_DIR = ROOT / "adapters"
CATALOG_SH = ROOT / "lib" / "catalog.sh"


class TestAdapters(unittest.TestCase):
    def setUp(self):
        self.adapters = [d for d in sorted(ADAPTERS_DIR.iterdir()) if d.is_dir()]
        self.assertTrue(len(self.adapters) > 0, "No adapters found in adapters/")

    def test_all_adapters_have_valid_bash_syntax(self):
        """Verify bash -n on every prepare.sh found across all adapters."""
        checked = 0
        for adapter in self.adapters:
            prep = adapter / "prepare.sh"
            if prep.is_file():
                res = subprocess.run([shutil.which("bash"), "-n", str(prep)], capture_output=True, text=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
                self.assertEqual(
                    res.returncode,
                    0,
                    f"Syntax error in {prep.relative_to(ROOT)}:\n{res.stderr}",
                )
                self.assertTrue(os.access(prep, os.X_OK), f"{prep.relative_to(ROOT)} is not executable")
                checked += 1
        self.assertGreater(checked, 15, "Expected at least 15 adapters with prepare.sh")

    def test_all_adapters_cargo_toml_valid(self):
        """Verify all Cargo.toml files in adapters/ are valid TOML."""
        checked = 0
        for adapter in self.adapters:
            cargo = adapter / "Cargo.toml"
            if cargo.is_file():
                try:
                    with open(cargo, "rb") as f:
                        data = tomllib.load(f)
                except Exception as e:
                    self.fail(f"Invalid TOML in {cargo.relative_to(ROOT)}: {e}")
                self.assertIn("package", data, f"{cargo.relative_to(ROOT)} missing [package] table")
                package_name = data["package"].get("name", "")
                self.assertTrue(
                    package_name.endswith("-android"),
                    f"Package name in {cargo.relative_to(ROOT)} should end with -android, got: {package_name}",
                )
                checked += 1
        self.assertGreater(checked, 15, "Expected at least 15 adapters with Cargo.toml")

    def test_all_adapter_cargo_package_ids(self):
        """Verify [package.metadata.android] package ID follows com.anything.<app>."""
        for adapter in self.adapters:
            cargo = adapter / "Cargo.toml"
            if cargo.is_file():
                with open(cargo, "rb") as f:
                    data = tomllib.load(f)
                meta = data.get("package", {}).get("metadata", {}).get("android", {})
                package_id = meta.get("package", "")
                if package_id:
                    self.assertTrue(
                        package_id.startswith("com.anything."),
                        f"Unexpected package ID in {cargo.relative_to(ROOT)}: {package_id}",
                    )

    def test_embedded_python_heredocs_syntax(self):
        """Verify that all Python heredocs inside prepare.sh compile without syntax or indentation errors."""
        checked_heredocs = 0
        for adapter in self.adapters:
            prep = adapter / "prepare.sh"
            if not prep.is_file():
                continue
            text = prep.read_text()
            # Match python3 - ... <<'PY' ... PY blocks
            matches = re.findall(r"<<\s*['\"]?PY['\"]?\n(.*?\n)PY", text, re.DOTALL)
            for idx, code in enumerate(matches):
                try:
                    compile(code, f"{adapter.name}/prepare.sh:heredoc_{idx}", "exec")
                except SyntaxError as e:
                    self.fail(
                        f"Python syntax/indentation error in {adapter.name}/prepare.sh block {idx}:\n"
                        f"Line {e.lineno}: {e.msg}\n{e.text}"
                    )
                checked_heredocs += 1
        self.assertGreater(checked_heredocs, 10, "Expected to find embedded Python heredocs in prepare.sh")

    def test_adapter_catalog_sync(self):
        """Verify that any custom adapter directory names match supported catalog apps."""
        catalog_text = CATALOG_SH.read_text()
        for adapter in self.adapters:
            app_name = adapter.name
            # The app name must appear in lib/catalog.sh
            self.assertIn(
                app_name,
                catalog_text,
                f"Adapter directory {app_name} does not appear anywhere in lib/catalog.sh",
            )

    def test_vendoring_egui_36_app_consistency(self):
        """Ensure the set of apps vendoring egui-winit-0.36 and egui-wgpu-0.36 in lib/vendoring.sh are identical."""
        vendoring_sh = ROOT / "lib" / "vendoring.sh"
        self.assertTrue(vendoring_sh.is_file())
        text = vendoring_sh.read_text()

        # Find egui-winit 0.36 match block
        winit_match = re.search(r'if \[\[(.*?)\]\]; then\s+rm -rf "\$src_dir/vendor/egui-winit"\s+cp -a "\$ROOT/vendor/egui-winit-0.36"', text)
        self.assertIsNotNone(winit_match, "Could not find egui-winit-0.36 branch in lib/vendoring.sh")
        winit_apps = set(re.findall(r'"\$APP" == "([^"]+)"', winit_match.group(1)))

        # Find egui-wgpu 0.36 match block
        wgpu_match = re.search(r'elif \[\[(.*?)\]\]; then\s+rm -rf "\$src_dir/vendor/egui-wgpu"\s+cp -a "\$ROOT/vendor/egui-wgpu-0.36"', text)
        self.assertIsNotNone(wgpu_match, "Could not find egui-wgpu-0.36 branch in lib/vendoring.sh")
        wgpu_apps = set(re.findall(r'"\$APP" == "([^"]+)"', wgpu_match.group(1)))

        self.assertEqual(
            winit_apps,
            wgpu_apps,
            f"Mismatch between egui-winit-0.36 and egui-wgpu-0.36 apps in lib/vendoring.sh: {winit_apps ^ wgpu_apps}",
        )
        self.assertIn("clothcraft", winit_apps)

    def test_touch_gestures_mousewheel_source_sanitization(self):
        """Verify that MouseWheelSource stripping regex in build-common.sh and launcher_generator.py strips Trackpad/Unknown."""
        template_tg = (ROOT / "templates" / "android" / "touch_gestures.rs").read_text()
        self.assertIn("source: egui::MouseWheelSource::", template_tg)

        # 1. Test build-common.sh sed replacement logic:
        # sed -i '/source: egui::MouseWheelSource::/d'
        sed_applied = re.sub(r'(?m)^.*source: egui::MouseWheelSource::.*\n?', '', template_tg)
        self.assertNotIn("source: egui::MouseWheelSource::", sed_applied)
        self.assertIn("phase: TouchPhase::Move,", sed_applied)

        # 2. Test launcher_generator.py regex replacement logic
        py_regex = re.compile(r'(?m)^\s*source:\s*egui::MouseWheelSource::.*?\n')
        regex_applied = py_regex.sub('', template_tg)
        self.assertNotIn("source: egui::MouseWheelSource::", regex_applied)
        self.assertIn("phase: TouchPhase::Move,", regex_applied)

    def test_photocraft_preset_store_and_persistence_wiring(self):
        """Verify PhotoCraft wires preset_store, persistence flushing, ui.ron, and SAF save naming."""
        pc_lib = (ADAPTERS_DIR / "photocraft" / "src" / "lib.rs").read_text()
        pc_java = (
            ADAPTERS_DIR
            / "photocraft"
            / "java"
            / "com"
            / "anything"
            / "photocraft"
            / "PhotoCraftActivity.java"
        ).read_text()

        self.assertIn("photocraft_engine::preset_store::open_dir_async", pc_lib)
        self.assertIn("preset_store:", pc_lib)
        self.assertIn("self.inner.flush_persistence()", pc_lib)
        self.assertIn("self.inner.on_exit()", pc_lib)
        self.assertIn("autosave_now(&mut self.inner)", pc_lib)
        self.assertIn("self.inner.session.sync_preset_store()", pc_lib)
        self.assertIn('dir.join("ui.ron")', pc_lib)

        for symbol in (
            "extensionLast",
            "renameDocument",
            'startsWith(stagedFile.getName() + ".")',
        ):
            self.assertIn(symbol, pc_java, f"Missing {symbol} in PhotoCraftActivity.java")

    def test_bimcraft_keeps_settings_and_recent_files(self):
        """Verify BIMCraft wires the desktop's settings/recent/templates files beside the favorites (#220)."""
        lib_rs = (ADAPTERS_DIR / "bimcraft" / "src" / "lib.rs").read_text()
        prepare_sh = (ADAPTERS_DIR / "bimcraft" / "prepare.sh").read_text()

        self.assertIn("bimcraft_core::favorites::default_path()", lib_rs)
        self.assertIn("bimcraft_ui_egui::settings::beside", lib_rs)
        self.assertIn("bimcraft_ui_egui::settings::language_in", lib_rs)
        self.assertIn("app.use_settings(path);", lib_rs)
        self.assertIn("app.keep_recent_in(bimcraft_ui_egui::recent::beside(path));", lib_rs)
        # The settings path must be handed over after the start page is set up, as the desktop does.
        self.assertLess(lib_rs.index("app.show_start_page();"), lib_rs.index("app.use_settings(path);"))
        # XDG_CONFIG_HOME (where default_path() looks on Android) must point at persistent storage.
        self.assertIn('std::env::set_var("XDG_CONFIG_HOME", &config);', lib_rs)
        # The blank project starts in the interface's language, as on the desktop.
        self.assertIn('session.execute("new", &serde_json::json!({ "language": language.project().code() }))', lib_rs)
        self.assertIn("session.reset(model, path);", lib_rs)
        # A project reopened from Open Recent in a later run must be watched for saves too.
        self.assertIn("self.state.mirror.track(0, &path.to_string_lossy());", lib_rs)
        # BIMCraft 1.0 uses egui/eframe 0.38 and its own vendored egui-winit (round_borderless):
        # the adapter must not use the old 0.36 egui-winit hooks and must drive BimApp::logic.
        self.assertIn("use eframe::App as _;", lib_rs)
        self.assertIn("self.inner.logic(ctx, _frame);", lib_rs)
        self.assertNotIn("egui_winit::android_activity", lib_rs)
        adapter_cargo = (ADAPTERS_DIR / "bimcraft" / "Cargo.toml").read_text()
        self.assertIn('features = ["wgpu", "persistence", "android-native-activity"]', adapter_cargo)
        self.assertIn("egui-winit = { workspace = true }", adapter_cargo)
        self.assertIn('default-features = false', prepare_sh)
        self.assertIn('features = ["wgpu", "default_fonts", "clipboard", "links"]', prepare_sh)
        self.assertIn('features = ["clipboard", "links"]', prepare_sh)

        # keep_templates_in only exists after v0.12.0: enabled by prepare.sh, guarded on the upstream API.
        self.assertIn("// ARTCRAFT_BIMCRAFT_PROJECT_TEMPLATES ", lib_rs)
        self.assertNotIn("app.keep_templates_in(", lib_rs)
        self.assertIn('grep -qs "pub fn keep_templates_in"', prepare_sh)
        sed = re.search(r"sed -i '(s\|// ARTCRAFT_BIMCRAFT_PROJECT_TEMPLATES [^']*)'", prepare_sh)
        self.assertIsNotNone(sed, "prepare.sh must enable the templates marker with sed")
        try:
            gnu_sed = "GNU" in subprocess.run([shutil.which("sed"), "--version"], capture_output=True, text=True, shell=False).stdout  # nosec B603 -- trusted local tool, argv list, no shell
        except OSError:
            gnu_sed = False
        if not gnu_sed:
            self.skipTest("GNU sed is not available to run the prepare.sh templates step")
        out = subprocess.run(
            [shutil.which("sed"), sed.group(1)], input=lib_rs, capture_output=True, text=True, check=True, shell=False).stdout  # nosec B603 -- trusted local tool, argv list, no shell
        self.assertIn(
            "                app.keep_templates_in(bimcraft_ui_egui::project_templates::beside(path));\n",
            out,
        )
        self.assertNotIn("ARTCRAFT_BIMCRAFT_PROJECT_TEMPLATES", out)

    def test_transit_keeps_prefs_between_runs(self):
        """Verify Transit loads its UiState prefs at startup and saves them periodically/on exit."""
        lib_rs = (ADAPTERS_DIR / "transit" / "src" / "lib.rs").read_text()

        # Startup: saved prefs replace the default UiState, autosave mirrors the desktop wiring.
        self.assertIn("if let Some(ui) = transit_load_prefs(&dir) {", lib_rs)
        self.assertIn("app.ui = ui;", lib_rs)
        self.assertIn('app.autosave_dir = Some(dir.join("Autosave"));', lib_rs)
        self.assertIn("app.apply_middle_c();", lib_rs)
        # Saving: periodic poll in logic() and a final save in on_exit(), before shutdown.
        self.assertEqual(lib_rs.count("transit_save_prefs(&dir, &self.inner.ui);"), 2)
        self.assertLess(lib_rs.index("transit_save_prefs(&dir, &self.inner.ui);"), lib_rs.index("self.inner.shut_down();"))
        # The prefs folder is the persistent XDG config dir the adapter installs at startup.
        self.assertIn('std::env::set_var("XDG_CONFIG_HOME", &config);', lib_rs)
        self.assertIn('var_os("XDG_CONFIG_HOME")', lib_rs)
    def test_ferrite_applies_saved_language_on_startup(self):
        """Verify Ferrite applies its saved interface language at startup, as the desktop main does."""
        lib_rs = (ADAPTERS_DIR / "ferrite" / "src" / "lib.rs").read_text()

        self.assertIn("let settings = ferrite::config::load_config();", lib_rs)
        self.assertIn("rust_i18n::set_locale(settings.language.locale_code());", lib_rs)
        self.assertLess(
            lib_rs.index("rust_i18n::set_locale(settings.language.locale_code());"),
            lib_rs.index("let inner = FerriteApp::new(cc, false);"),
        )

    def test_rustgis_wires_prefs_services(self):
        """Verify RustGIS hands the app the desktop prefs services (load/save/update) on Android."""
        lib_rs = (ADAPTERS_DIR / "rustgis" / "src" / "lib.rs").read_text()

        self.assertIn("let mut app = app.with_services(services);", lib_rs)
        self.assertIn("rustgis_engine::prefs::pending(key)", lib_rs)
        self.assertIn("rustgis_engine::prefs::write(key, value)", lib_rs)
        self.assertIn("rustgis_engine::prefs::update(key, value)", lib_rs)
        self.assertIn("app.start(&rustgis_ui_egui::Start::default())", lib_rs)

    def test_adapter_saf_activity_template_sync_is_scoped(self):
        """Verify build-common syncs the SAF Activity template only for unmodified-copy adapters."""
        build_common = (ROOT / "lib" / "build-common.sh").read_text()

        self.assertIn('templates/android/__CLASS__.java', build_common)
        self.assertIn("synced $saf_cls.java from the SAF template", build_common)
        self.assertIn("templates/android/saf_bridge.rs", build_common)
        self.assertIn("synced {dst.name} from the SAF bridge template", build_common)
        self.assertIn("adapter-specific bridge methods", build_common)
        for app in ("anicraft", "diacraft", "earthcraft", "ferrite", "fieldcraft", "mapcraft", "papercraft", "pcbcraft", "pixelcraft", "prowave", "pubcraft", "rustgis", "rustytex", "solidcraft", "transit"):
            self.assertIn(f'*" {app} "*', build_common)
        # Customized Activities are not overwritten by the template sync.
        self.assertNotIn('*" photocraft "*', build_common)
        self.assertNotIn('*" vectorcraft "*', build_common)
        self.assertNotIn('*" subcraft "*', build_common)

    def test_every_saf_bridge_adapter_wires_its_picker(self):
        """Verify every adapter that creates the SAF bridge also wires its pickers.

        A shell that builds a saf::Bridge but never installs an rfd launcher
        (artcraft_saf::install / install_blocking) or calls the bridge's pickers
        directly leaves every file dialog resolving to "cancelled": the app
        launches but its Save / Open silently do nothing (issue #288: PaperCraft;
        Ferrite had the same gap until its launcher was installed).
        """
        checked = 0
        for adapter in self.adapters:
            lib_rs = adapter / "src" / "lib.rs"
            if not lib_rs.is_file():
                continue
            text = lib_rs.read_text()
            if "saf::Bridge::new" not in text:
                continue
            checked += 1
            wired = (
                "artcraft_saf::install" in text
                or "pick_blocking(" in text
                or "pick_open_blocking(" in text
                or "pick_folder_blocking(" in text
            )
            self.assertTrue(
                wired,
                f"{adapter.name} creates a saf::Bridge but never wires its pickers: install an "
                "rfd launcher (artcraft_saf::install_blocking) or call the bridge's "
                "pick_*_blocking directly, else every file dialog resolves to 'cancelled' "
                "(issue #288).",
            )
        self.assertGreaterEqual(checked, 20, "Expected at least 20 adapters with a SAF bridge")

    def test_prowave_loads_saved_recent_projects(self):
        """Verify ProWave's synthesized create_app loads the saved recent list, as desktop main does."""
        prepare_sh = (ADAPTERS_DIR / "prowave" / "prepare.sh").read_text()

        self.assertIn("app.ui.recent = recent_files::Recent::load();", prepare_sh)
        # Android has no POSIX shm_open/shm_unlink: both old and combined unix cfg wrappers must be disabled
        # and prowave-app must fall back to ExperimentalInstrument through vst3_track_engine.
        self.assertIn('#[cfg(all(not(target_os = "android"), any(unix, all(windows, target_pointer_width = "64"))))]', prepare_sh)
        self.assertIn('#[cfg(all(not(target_os = "android"), any(unix, windows), target_pointer_width = "64"))]', prepare_sh)
        self.assertIn("vst3_track_engine.rs", prepare_sh)
        self.assertIn("use in-process host on Android", prepare_sh)

    def test_rscode_bundles_current_termux_proot_package(self):
        """RSCode's pinned Termux proot package must exist in the Termux pool (old pin returned 404)."""
        prepare_sh = (ADAPTERS_DIR / "rscode" / "prepare.sh").read_text()
        self.assertIn("proot_5.1.107.107_aarch64.deb", prepare_sh)
        self.assertIn("5436ecca1fa271ec1dfb8e48dd5df9bd2a6eba4e29c7f5066a07bddc7906beb3", prepare_sh)
        self.assertNotIn("proot_5.1.107.106_aarch64.deb", prepare_sh)

    def test_rustytex_bundles_tectonic_tex_engine(self):
        """rustyteX must ship the static Tectonic TeX engine inside the APK for both ABIs."""
        prepare_sh = (ADAPTERS_DIR / "rustytex" / "prepare.sh").read_text()
        tectonic_sh = (ROOT / "lib" / "tectonic_android.sh").read_text()
        lib_rs = (ADAPTERS_DIR / "rustytex" / "src" / "lib.rs").read_text()
        cargo = (ADAPTERS_DIR / "rustytex" / "Cargo.toml").read_text()
        self.assertIn('TECTONIC_VERSION="0.17.0"', tectonic_sh)
        self.assertIn("aarch64-unknown-linux-musl", tectonic_sh)
        self.assertIn("x86_64-unknown-linux-musl", tectonic_sh)
        self.assertIn("sha256sum -c -", tectonic_sh)
        self.assertIn('TECTONIC_BUNDLE_NAME="librustytex_tectonic.so"', prepare_sh)
        self.assertIn("lib/tectonic_android.sh", prepare_sh)
        self.assertIn("RUSTYTEX_TECTONIC", lib_rs)
        self.assertIn("RUSTYTEX_TECTONIC_BUNDLE", lib_rs)
        self.assertIn("ureq", cargo)

    def test_notecraft_insert_picture_uses_the_saf_picker(self):
        """#271: Insert › Picture/File/Printout must not send Android to the in-app folder browser."""
        prepare_sh = (ADAPTERS_DIR / "notecraft" / "prepare.sh").read_text(encoding="utf-8")
        blocks = re.findall(r"<<\s*['\"]?PY['\"]?\n(.*?\n)PY", prepare_sh, re.DOTALL)
        patch = next((b for b in blocks if "SAF picker (#271)" in b), None)
        self.assertIsNotNone(patch, "notecraft/prepare.sh lost its #271 picker patch")

        upstream = '''
            ribbon::Act::AddPrintout => {
                if cfg!(target_os = "android") {
                    let documents = ["pdf", "doc"];
                    self.browse(title, want, None, Picked::Printout { dir });
                    return;
                }
            }
            ribbon::Act::AddFile | ribbon::Act::AddPicture => {
                if cfg!(target_os = "android") {
                    let (title, want) = if matches!(act, ribbon::Act::AddPicture) {
                        (a, b)
                    } else {
                        (c, d)
                    };
                    self.browse(title, want, None, Picked::Attach { dir });
                    return;
                }
            }
            crate::codeview::FileAction::AddFile => {
                if cfg!(target_os = "android")
                    && let Some(dir) = self.editor.as_ref().map(|ed| ed.dir.clone())
                {
                    self.browse(crate::tl_id!("ui.add_file_to_this_page"), want, None, Picked::Attach { dir });
                }
            }
            // Unrelated Android branches stay as they are.
            if cfg!(target_os = "android") { keep(); }
        '''
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            app_rs = Path(tmp) / "app.rs"
            app_rs.write_text(upstream, encoding="utf-8")
            script = Path(tmp) / "patch.py"
            script.write_text(patch, encoding="utf-8")
            for _ in range(2):  # the second run must be a no-op
                res = subprocess.run(  # nosec B603 -- trusted local interpreter, argv list, no shell
                    [sys.executable, str(script), str(app_rs)],
                    capture_output=True, text=True, shell=False,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
            patched = app_rs.read_text(encoding="utf-8")
        self.assertEqual(patched.count("if false /* artcraft-android: SAF picker (#271) */"), 3, patched)
        self.assertEqual(patched.count('if cfg!(target_os = "android")'), 1, "only the unrelated branch may remain")

    def test_vectorcraft_saf_folder_picker_and_save_export(self):
        """Verify VectorCraft wires PickKind::Folder and handles SAF save filename suffixes."""
        vc_lib = (ADAPTERS_DIR / "vectorcraft" / "src" / "lib.rs").read_text()
        vc_java = (
            ADAPTERS_DIR
            / "vectorcraft"
            / "java"
            / "com"
            / "anything"
            / "vectorcraft"
            / "VectorCraftActivity.java"
        ).read_text()

        # Folder picker must be wired to vcRequestFolder instead of returning None
        self.assertIn("PickKind::Folder =>", vc_lib)
        self.assertIn('jni_str!("vcRequestFolder")', vc_lib)
        self.assertNotIn("PickKind::Folder => return None", vc_lib)

        # Save requests must never pass wildcard */* to ACTION_CREATE_DOCUMENT
        self.assertIn('"*/*".equals(mime)', vc_java)

        # Java Activity must implement folder picking and duplicate-suffix normalization for Export As
        for symbol in (
            "REQ_FOLDER",
            "vcRequestFolder",
            "treeToPath",
            "extensionLast",
            "renameDocument",
            'startsWith(stagedFile.getName() + ".")',
        ):
            self.assertIn(symbol, vc_java, f"Missing {symbol} in VectorCraftActivity.java")

    def test_on_check_is_text_editor_does_not_require_focus_and_restores_soft_input(self):
        """Ensure virtual keyboard language/subtype switching works by decoupling onCheckIsTextEditor from isFocused."""
        java_files = list((ROOT / "adapters").glob("*/java/**/*.java"))
        java_files.append(ROOT / "templates" / "android" / "SafActivity.java")
        java_files.append(ROOT / "templates" / "android" / "__CLASS__.java")

        checked_text_editors = 0
        for f in java_files:
            text = f.read_text()
            if "onCheckIsTextEditor" in text:
                # Must never check isFocused() inside onCheckIsTextEditor(), which terminates InputConnection on dialogs
                self.assertNotIn(
                    "isFocused() && getVisibility()",
                    text,
                    f"{f.relative_to(ROOT)} onCheckIsTextEditor() must not require isFocused()",
                )
                if "class TextInputView" not in text:
                    self.assertIn(
                        "return getVisibility() == View.VISIBLE;",
                        text,
                        f"{f.relative_to(ROOT)} onCheckIsTextEditor() must return getVisibility() == View.VISIBLE;",
                    )
                    # Window focus recovery must re-assert soft keyboard visibility
                    self.assertIn(
                        "imm.showSoftInput(inputView,",
                        text,
                        f"{f.relative_to(ROOT)} onWindowFocusChanged must restore soft input via imm.showSoftInput",
                    )
                    self.assertIn(
                        "public void imeShowImplicit()",
                        text,
                        f"{f.relative_to(ROOT)} must expose imeShowImplicit() for hardware-keyboard IME binding",
                    )
                    self.assertIn(
                        "InputMethodManager.SHOW_IMPLICIT",
                        text,
                        f"{f.relative_to(ROOT)} must pass SHOW_IMPLICIT when showing IME implicitly",
                    )
                    checked_text_editors += 1

        self.assertEqual(checked_text_editors, 28, f"Expected exactly 28 activities checked, got {checked_text_editors}")

        # The legacy Rust launcher was replaced by the native Android fork (launcher/), so its
        # egui input view is no longer part of the build. Keep the checks only if that legacy
        # tree exists (e.g. when running this suite on an older branch).
        legacy_launcher = ROOT / "launcher/apps/artcraft-launcher-android"
        if legacy_launcher.is_dir():
            launcher_input = (
                legacy_launcher / "android/app/src/main/java/com/artcraft/launcher/ArtCraftInputView.java"
            ).read_text()
            self.assertNotIn("isFocused() && getVisibility()", launcher_input)
            self.assertIn("return getVisibility() == VISIBLE;", launcher_input)
            launcher_activity = (
                legacy_launcher / "android/app/src/main/java/com/artcraft/launcher/ArtCraftLauncherActivity.java"
            ).read_text()
            self.assertIn("imm.showSoftInput(inputView, 0);", launcher_activity)

    def test_ime_not_hidden_when_android_window_unfocused(self):
        """Ensure egui-winit and poll_ime do not call imeHide/set_ime_allowed(false) while window focus is lost."""
        for rel in (
            "vendor/egui-winit/src/lib.rs",
            "vendor/egui-winit-0.36/src/lib.rs",
            "vendor/egui-winit-0.34/src/lib.rs",
            "launcher/vendor-egui-winit-0.37/src/lib.rs",
        ):
            path = ROOT / rel
            if not path.exists():
                # The legacy Rust launcher (and its vendored egui-winit) was replaced by the
                # native Android fork; the remaining app runtimes are still checked.
                continue
            text = path.read_text()
            self.assertIn(
                "!self.egui_input.focused",
                text,
                f"{rel} must guard set_ime_allowed(false) against unfocused Android windows",
            )
        for adapter in ("photocraft", "vectorcraft", "subcraft"):
            text = (ROOT / "adapters" / adapter / "src" / "lib.rs").read_text()
            self.assertIn(
                "!(!editing && !ctx.input(|i| i.focused))",
                text,
                f"adapters/{adapter}/src/lib.rs poll_ime must guard hide_soft_input when unfocused",
            )

    def test_hardware_keyboard_binds_ime_implicitly(self):
        """Ensure show_soft_input binds IME via imeShowImplicit instead of returning early on hardware keyboards."""
        native_act = (
            ROOT / "vendor" / "android-activity" / "src" / "native_activity" / "mod.rs"
        ).read_text()
        self.assertIn("imeShowImplicit", native_act)
        self.assertIn("hardware_keyboard_pointing", native_act)
        # Must not early-return before attaching to JVM and binding InputConnection
        fn_start = native_act.index("pub fn show_soft_input(")
        fn_body = native_act[fn_start : fn_start + 700]
        self.assertNotIn("return;", fn_body)

    def test_saf_commit_truncates_output_stream_before_writing(self):
        """Ensure SAF commits open content:// URIs in truncating mode ('wt'/'rwt') before falling back to 'w'."""
        java_files = list((ROOT / "adapters").glob("*/java/**/*.java"))
        java_files.append(ROOT / "templates" / "android" / "SafActivity.java")
        java_files.append(ROOT / "templates" / "android" / "__CLASS__.java")

        checked = 0
        for f in java_files:
            text = f.read_text()
            if "openOutputStream(" not in text:
                continue
            rel = f.relative_to(ROOT)
            self.assertNotIn(
                'openOutputStream(uri, "w")',
                text,
                f"{rel} must not call openOutputStream(uri, \"w\") directly without trying \"wt\" first",
            )
            wt_idx = text.find('"wt"')
            self.assertNotEqual(wt_idx, -1, f"{rel} must try truncating mode \"wt\" when opening SAF output stream")
            w_idx = text.find('"w"', wt_idx)
            self.assertNotEqual(w_idx, -1, f"{rel} must keep \"w\" fallback after \"wt\"")
            checked += 1

        self.assertEqual(checked, 29, f"Expected 29 Java files with SAF openOutputStream checked, got {checked}")

    def test_copy_uri_to_file_streams_and_rejects_empty_copies(self):
        """Ensure copyUriToFile streams descriptors to EOF (no size reliance) and rejects 0-byte copies (#294)."""
        java_files = list((ROOT / "adapters").glob("*/java/**/*.java"))
        java_files.append(ROOT / "templates" / "android" / "SafActivity.java")
        java_files.append(ROOT / "templates" / "android" / "__CLASS__.java")

        checked = 0
        for f in java_files:
            text = f.read_text()
            if "private void copyUriToFile(" not in text:
                continue
            rel = f.relative_to(ROOT)
            self.assertIn("copyStreamBytes(in, out)", text, f"{rel} must stream the descriptor to EOF")
            self.assertIn(
                "Android document provider returned 0 bytes for ",
                text,
                f"{rel} must refuse to hand a zero-byte copy to the app",
            )
            self.assertNotIn("inChannel.size()", text, f"{rel} must not rely on the descriptor's reported size")
            checked += 1

        self.assertEqual(checked, 28, f"Expected 28 Java files with copyUriToFile, got {checked}")

    def test_coiman_spawn_args_and_shim_use_pty(self):
        """Ensure Coiman IDE Run-button spawn_args requests a PTY in termux_shim.c."""
        pty_rs = (ROOT / "adapters" / "coiman-tablet" / "patches" / "pty_android.rs").read_text()
        self.assertIn('cmd.env("COIMAN_TERMUX_PTY", "1");', pty_rs)
        shim_c = (ROOT / "adapters" / "coiman-tablet" / "shim" / "termux_shim.c").read_text()
        self.assertIn('getenv("COIMAN_TERMUX_PTY")', shim_c)
        self.assertIn("bool use_pty = is_terminal ||", shim_c)

    def test_photocraft_targets_v024_apis(self):
        """Ensure PhotoCraft adapter matches v0.24.1 APIs (craft::host::Files, AppTheme, SettingsStore)."""
        cargo = (ROOT / "adapters" / "photocraft" / "Cargo.toml").read_text()
        self.assertIn("craft = ", cargo)
        lib_rs = (ROOT / "adapters" / "photocraft" / "src" / "lib.rs").read_text()
        self.assertIn("craft::host::Files", lib_rs)
        self.assertIn("AppTheme::pro_light()", lib_rs)
        self.assertIn("mod control_server;", lib_rs)
        self.assertIn("settings,", lib_rs)
        prepare_sh = (ROOT / "adapters" / "photocraft" / "prepare.sh").read_text()
        self.assertIn("control_server.rs", prepare_sh)

    def test_launcher_generator_wires_pdfcraft_and_cadcraft_runtimes(self):
        """Ensure PDFCraft uses cc.egui_ctx + craft embed::install, and CADCraft wires scaling hooks."""
        gen = (ROOT / "lib" / "launcher_generator.py").read_text()
        self.assertIn('"construct_expr": "PdfCraftApp::new(&cc.egui_ctx)"', gen)
        self.assertIn('craft = { workspace = true, features = ["ui", "window", "platform"] }', gen)
        self.assertIn("craft::ui::shell::embed::install(", gen)
        self.assertIn("cadcraft_ui_egui::framework::install_headless(&cc.egui_ctx);", gen)
        self.assertIn("self.inner.close_path(ctx);", gen)
        self.assertIn("cadcraft_ui_egui::framework::before_ui(ui.ctx(), frame);", gen)
        self.assertIn("self.inner.before_input(ctx);", gen)

    def test_v074_launcher_ime_and_font_fixes(self):
        """Ensure v0.7.4 fixes for GridCraft, PDFCraft, DeX close guard, Cyrillic, IME, and keyboard reopen are wired."""
        gen = (ROOT / "lib" / "launcher_generator.py").read_text()
        self.assertIn("state.mirror.track(id, &path);", gen)
        self.assertIn("open_async: None,", gen)
        self.assertIn("inner.apply_settings(settings.get());", gen)
        self.assertIn("SystemReader::unwatched()", gen)
        self.assertIn("ViewportCommand::CancelClose", gen)
        self.assertIn("PdfCraft manages its own on-demand font stack", gen)

        sys_fonts = (ROOT / "templates" / "android" / "system_fonts.rs").read_text()
        self.assertIn('"artcraft-cyrillic"', sys_fonts)

        aa_mod = (ROOT / "vendor" / "android-activity" / "src" / "native_activity" / "mod.rs").read_text()
        self.assertIn("register_ime_natives(env, jni_activity);", aa_mod)

        for ew in ("egui-winit", "egui-winit-0.36"):
            ew_lib = (ROOT / "vendor" / ew / "src" / "lib.rs").read_text()
            self.assertIn("tapped_ime_rect", ew_lib)

    def test_fieldcraft_set_wgpu_avoids_removed_render_state_msaa_samples(self):
        """Verify FieldCraft passes a valid u32 sample count to set_wgpu instead of removed RenderState::msaa_samples."""
        lib_rs = (ADAPTERS_DIR / "fieldcraft" / "src" / "lib.rs").read_text()
        self.assertNotIn("rs.msaa_samples", lib_rs)
        self.assertIn("inner.set_wgpu(rs, 24, 1, &cc.egui_ctx);", lib_rs)

    def test_patch_craft_libs_menu_scrolling(self):
        """Ensure patch_craft_libs replaces hover-only menu strips with scrollbars and touch drag-to-scroll."""
        import cargo_patches
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            checkout = base / "git" / "checkouts" / "craft-libs-abc" / "rev1"
            popup_rs = checkout / "crates" / "ui-widgets" / "src" / "menu" / "popup.rs"
            scroll_rs = checkout / "crates" / "ui-contract" / "src" / "contract" / "body" / "scroll.rs"
            hooks_rs = checkout / "crates" / "ui-contract" / "src" / "contract" / "items" / "hooks.rs"
            targets_rs = checkout / "crates" / "ui-panels" / "src" / "docking" / "targets.rs"
            divider_rs = checkout / "crates" / "ui-panels" / "src" / "docking" / "divider.rs"
            tool_host_rs = checkout / "crates" / "ui-canvas" / "src" / "canvas" / "tool_host.rs"
            popup_rs.parent.mkdir(parents=True)
            scroll_rs.parent.mkdir(parents=True)
            hooks_rs.parent.mkdir(parents=True)
            targets_rs.parent.mkdir(parents=True)
            tool_host_rs.parent.mkdir(parents=True)
            popup_rs.write_text("let p = ContainerProps::new().scroll(Scroll::vertical().strips());\n")
            scroll_rs.write_text(
                "        if let Some(range) = core.scroll_moved(SCROLL_Y) {\n"
                "            offset.y = range.start;\n"
                "        }\n"
            )
            hooks_rs.write_text(
                "    if let Some(range) = core.scroll_moved(SCROLL) {\n"
                "        offset = range.start;\n"
                "    }\n"
            )
            targets_rs.write_text("            reach: size.hit.target,\n")
            divider_rs.write_text(
                "    pub(crate) fn column_edge(rect: Rect, edge: DockEdge, (least, most): (f32, f32), reach: f32) -> Self {\n"
                "        divider.bar = divider.bar.intersect(rect);\n"
            )
            tool_host_rs.write_text(
                "        if let Some(at) = press.context {\n"
                "            self.response.context = Some(ContextRequest { at, mods: press.mods, momentary: self.momentary, source: ContextSource::Pointer });\n"
                "        }\n"
                "            PressPhase::Down { start, .. } => {\n"
                "                self.state.spent = false;\n"
                "                self.begin(press_pointer(start, start.origin, start.time, press, self.kind));\n"
                "                self.every_move(start, press);\n"
                "            }\n"
                "            PressPhase::Held { start, .. } => {\n"
                "                self.every_move(start, press);\n"
                "            }\n"
                "            PressPhase::DragStart { start, pos, .. } | PressPhase::Drag { start, pos, .. } => {\n"
            )
            cargo_patches.patch_craft_libs(cargo_home=base)
            self.assertIn(".scroll(Scroll::vertical())", popup_rs.read_text())
            self.assertNotIn(".strips()", popup_rs.read_text())
            self.assertIn("craft_touch_scroll", scroll_rs.read_text())
            self.assertIn("std::sync::Arc<[(egui::TouchId, egui::TouchPhase, egui::Pos2)]>", scroll_rs.read_text())
            self.assertIn("if st != prev_st", scroll_rs.read_text())
            self.assertIn("crate::runtime::drag::running(&ctx)", scroll_rs.read_text())
            self.assertIn("on_timeline_drag", scroll_rs.read_text())
            self.assertIn("craft_touch_scroll", hooks_rs.read_text())
            self.assertIn("std::sync::Arc<[(egui::TouchId, egui::TouchPhase, egui::Pos2)]>", hooks_rs.read_text())
            self.assertIn("if st != prev_st", hooks_rs.read_text())
            self.assertIn("crate::runtime::drag::running(&core.ctx)", hooks_rs.read_text())
            self.assertIn("on_timeline_drag", hooks_rs.read_text())
            self.assertIn("abs_y > 6.0 && abs_y >= abs_x", hooks_rs.read_text())
            self.assertIn("reach: size.hit.target.max(44.0),", targets_rs.read_text())
            self.assertIn("divider.bar = divider.bar.intersect(rect);", divider_rs.read_text())
            self.assertIn("column reach clamped", divider_rs.read_text())
            self.assertIn("PressPhase::DragStart", tool_host_rs.read_text())

    def test_patch_craft_libs_touch_scroll_shown_view_and_seen_view(self):
        """Verify craft_touch_scroll matches shown_view vs seen_view in scroll.rs and repairs stale patches."""
        try:
            import cargo_patches
        except ModuleNotFoundError:
            sys.path.insert(0, str(ROOT / "lib"))
            import cargo_patches
        import contextlib
        import io
        import tempfile

        anchor = (
            "        if let Some(range) = core.scroll_moved(SCROLL_Y) {\n"
            "            offset.y = range.start;\n"
            "        }\n"
        )

        # 1. Older craft-libs with fn shown_view( keeps self.shown_view(...)
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            scroll_rs = (
                base / "git" / "checkouts" / "craft-libs-old" / "rev1"
                / "crates" / "ui-contract" / "src" / "contract" / "body" / "scroll.rs"
            )
            scroll_rs.parent.mkdir(parents=True)
            scroll_rs.write_text(
                "impl BodyHooks {\n"
                "    fn shown_view(&self, scroll: Scroll, rect: Rect) -> Option<Rect> { None }\n"
                "}\n"
                "fn body() {\n"
                + anchor
                + "}\n"
            )
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                cargo_patches.patch_craft_libs(cargo_home=base)
            patched = scroll_rs.read_text()
            self.assertIn("craft_touch_scroll", patched)
            self.assertIn("self.shown_view(scroll, rect_of(at))", patched)
            self.assertNotIn("self.seen_view(", patched)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                cargo_patches.patch_craft_libs(cargo_home=base)
            self.assertEqual(scroll_rs.read_text(), patched)

        # 2. Newer craft-libs with only fn seen_view( emits self.seen_view(...)
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            scroll_rs = (
                base / "git" / "checkouts" / "craft-libs-new" / "rev2"
                / "crates" / "ui-contract" / "src" / "contract" / "body" / "scroll.rs"
            )
            scroll_rs.parent.mkdir(parents=True)
            scroll_rs.write_text(
                "impl BodyHooks {\n"
                "    fn seen_view(&self, scroll: Scroll, rect: Rect) -> Option<Rect> { None }\n"
                "}\n"
                "fn body() {\n"
                + anchor
                + "}\n"
            )
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                cargo_patches.patch_craft_libs(cargo_home=base)
            patched = scroll_rs.read_text()
            self.assertIn("craft_touch_scroll", patched)
            self.assertIn("self.seen_view(scroll, rect_of(at))", patched)
            self.assertNotIn("self.shown_view(", patched)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                cargo_patches.patch_craft_libs(cargo_home=base)
            self.assertEqual(scroll_rs.read_text(), patched)

        # 3. Already-patched file with self.shown_view( is repaired when only fn seen_view( exists
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            scroll_rs = (
                base / "git" / "checkouts" / "craft-libs-repair" / "rev3"
                / "crates" / "ui-contract" / "src" / "contract" / "body" / "scroll.rs"
            )
            scroll_rs.parent.mkdir(parents=True)
            scroll_rs.write_text(
                "impl BodyHooks {\n"
                "    fn seen_view(&self, scroll: Scroll, rect: Rect) -> Option<Rect> { None }\n"
                "}\n"
                "fn body() {\n"
                + anchor
                + "    // craft_touch_scroll\n"
                + "    let _ = self.last.view.map(|at| self.shown_view(scroll, rect_of(at)));\n"
                + "}\n"
            )
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                cargo_patches.patch_craft_libs(cargo_home=base)
            repaired = scroll_rs.read_text()
            self.assertEqual(repaired.count("craft_touch_scroll"), 1)
            self.assertIn("self.seen_view(scroll, rect_of(at))", repaired)
            self.assertNotIn("self.shown_view(", repaired)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                cargo_patches.patch_craft_libs(cargo_home=base)
            self.assertEqual(scroll_rs.read_text(), repaired)

    def test_patch_craft_libs_warns_on_perf_anchor_drift(self):
        """Ensure patch_craft_libs reports stderr warnings when critical perf anchors drift."""
        import cargo_patches
        import contextlib
        import io
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            checkout = base / "git" / "checkouts" / "craft-libs-def" / "rev2"
            server_rs = checkout / "crates" / "automation" / "src" / "server.rs"
            control_rs = checkout / "crates" / "automation" / "src" / "control.rs"
            frame_rs = checkout / "crates" / "ui-contract" / "src" / "runtime" / "frame.rs"
            env_rs = checkout / "crates" / "ui-contract" / "src" / "runtime" / "env.rs"
            access_rs = checkout / "crates" / "ui-contract" / "src" / "runtime" / "egui" / "access.rs"
            for p in (server_rs, control_rs, frame_rs, env_rs, access_rs):
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("// drifted upstream file\n")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                cargo_patches.patch_craft_libs(cargo_home=base)
            err = stderr.getvalue()
            self.assertIn("lazy AccessKit server", err)
            self.assertIn("lazy AccessKit poll_input", err)
            self.assertIn("pass_state::hold hoist", err)
            self.assertIn("Android motion-off", err)
            self.assertIn("skip AccessKit when off", err)

    def test_patch_craft_libs_accesskit_ribbon_motion_and_legacy_hold(self):
        """Verify skip-AccessKit-when-off, idle ribbon transform skip (#4285), let mut motion, and legacy hold hoist."""
        import cargo_patches
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            checkout = base / "git" / "checkouts" / "craft-libs-ghi" / "rev3"
            access_rs = checkout / "crates" / "ui-contract" / "src" / "runtime" / "egui" / "access.rs"
            ribbon_rs = checkout / "crates" / "menu" / "src" / "ribbon.rs"
            env_rs = checkout / "crates" / "ui-contract" / "src" / "runtime" / "env.rs"
            frame_rs = checkout / "crates" / "ui-contract" / "src" / "runtime" / "frame.rs"
            for p in (access_rs, ribbon_rs, env_rs, frame_rs):
                p.parent.mkdir(parents=True, exist_ok=True)

            access_rs.write_text(
                "pub(crate) fn builds_nodes(ctx: &Context) -> bool {\n    ctx.with_accesskit_parents(|_| ()).is_some()\n}\n"
                "pub(crate) fn create_node(ctx: &Context, id: Id) -> bool {\n    emit(ctx, id);\n    true\n}\n"
                "fn emit(ctx: &Context, id: Id) {\n}\n"
                "pub(crate) fn note_written(ctx: &Context, id: Id) {\n}\n"
                "pub(crate) fn note_clip(ctx: &Context, id: Id, clip: egui::Rect) {\n}\n"
                "fn note_folded(ctx: &Context, widget: Id, owner: Id) {\n}\n"
                "pub(crate) fn hide(ctx: &Context, id: Id) {\n}\n"
                "pub(crate) fn pass_through(ctx: &Context, id: Id) {\n}\n"
                "pub(crate) fn offer_context_menu(ctx: &Context, id: Id) {\n}\n"
                "pub(crate) fn offer_part_context_menu(ctx: &Context, owner: Id, node: Id) {\n}\n"
                "pub(crate) fn offers_context_menu(ctx: &Context, id: Id) -> bool {\n    false\n}\n"
            )
            ribbon_rs.write_text(
                "    fn slide(lead: f32) -> Self {\n"
                "        let props = ContainerProps::new().sizing(Sizing::FillWidth).transform(CanvasTransform::new(1.0, vec2(lead, 0.0)));\n"
                "        Region { common: Common::new(), props, senses: false }\n"
                "    }\n"
            )
            env_rs.write_text(
                "        let mut motion = MotionPolicy::new(motion_mode(ctx, resolved.motion), tokens.tokens().motion);\n"
                "        fn motion_mode(ctx: &Context, motion: MotionMode) -> MotionMode { motion.lowered_by(MotionMode::Off) }\n"
            )
            frame_rs.write_text(
                "pub(crate) fn begin_pass(ui: &mut Ui) {\n"
                "    let ctx = ui.ctx().clone();\n"
                "    // The pass this hook begins is not on the running stack yet.\n"
                "    pass_state::hold(&ctx);\n"
                "    if root_pass.is_some() && pass::first_of_frame(&ctx) {\n"
            )
            cargo_patches.patch_craft_libs(cargo_home=base)
            access_out = access_rs.read_text()
            self.assertEqual(access_out.count("android_skip_accesskit_when_off"), 10)
            self.assertIn("if lead != 0.0 {", ribbon_rs.read_text())
            self.assertIn("let mut motion = MotionPolicy::new(", env_rs.read_text())
            self.assertIn("MotionMode::Off", env_rs.read_text())
            frame_out = frame_rs.read_text()
            self.assertEqual(frame_out.count("pass_state::hold(&ctx);"), 1)
            self.assertIn("let ctx = ui.ctx().clone();\n    pass_state::hold(&ctx);\n", frame_out)

            # Legacy access.rs without `fn builds_nodes` (8fa4db64a / a4db79956 / 9888a5855)
            legacy = base / "git" / "checkouts" / "craft-libs-legacy" / "rev4"
            legacy_access = legacy / "crates" / "ui-contract" / "src" / "runtime" / "egui" / "access.rs"
            legacy_access.parent.mkdir(parents=True, exist_ok=True)
            legacy_access.write_text(
                "pub(crate) fn check_parents_acyclic(ctx: &Context) {\n    let _ = ctx.with_accesskit_parents(|_| ());\n}\n"
                "pub(crate) fn create_node(ctx: &Context, id: Id) -> bool {\n    emit(ctx, id);\n    true\n}\n"
                "fn emit(ctx: &Context, id: Id) {\n}\n"
            )
            cargo_patches.patch_craft_libs(cargo_home=base)
            legacy_out = legacy_access.read_text()
            self.assertNotIn("builds_nodes(", legacy_out)
            self.assertEqual(legacy_out.count("ctx.with_accesskit_parents(|_| ()).is_some()"), 2)
    def test_photocraft_starts_gpu_compositor_and_checks_rw_permissions(self):
        """Ensure PhotoCraft starts the GPU compositor asynchronously and checks both R/W storage permissions."""
        lib_rs = (ROOT / "adapters" / "photocraft" / "src" / "lib.rs").read_text()
        set_idx = lib_rs.find("app.set_wgpu(rs);")
        self.assertNotEqual(set_idx, -1, "adapters/photocraft/src/lib.rs must call app.set_wgpu(rs)")
        start_idx = lib_rs.find("app.start_compositor(&cc.egui_ctx);", set_idx)
        self.assertNotEqual(
            start_idx,
            -1,
            "adapters/photocraft/src/lib.rs must call app.start_compositor(&cc.egui_ctx) after app.set_wgpu(rs)",
        )

        activity_java = (
            ROOT / "adapters" / "photocraft" / "java" / "com" / "anything" / "photocraft" / "PhotoCraftActivity.java"
        ).read_text()
        self.assertIn("boolean hasRead = checkSelfPermission(Manifest.permission.READ_EXTERNAL_STORAGE)", activity_java)
        self.assertIn("boolean hasWrite = checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE)", activity_java)
        self.assertIn("if (hasRead && hasWrite) return;", activity_java)

    def test_patch_craft_libs_android_text_cache_cap(self):
        """Shared text layout cache is capped on Android to keep shaped glyph runs small."""
        import cargo_patches
        import contextlib
        import io
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            text_rs = base / "git" / "checkouts" / "craft-libs-jkl" / "rev1" / "crates" / "ui-contract" / "src" / "primitives" / "text.rs"
            text_rs.parent.mkdir(parents=True, exist_ok=True)
            text_rs.write_text(
                "const BUDGET_BYTES: usize = 32 * 1024 * 1024;\n"
                "const EVICT_TO_BYTES: usize = BUDGET_BYTES / 4 * 3;\n"
            )
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                cargo_patches.patch_craft_libs(cargo_home=base)
            out = text_rs.read_text()
            self.assertIn("#[cfg(target_os = \"android\")]\nconst BUDGET_BYTES: usize = 12 * 1024 * 1024;", out)
            self.assertIn("#[cfg(not(target_os = \"android\"))]\nconst BUDGET_BYTES: usize = 32 * 1024 * 1024;", out)
            self.assertIn("const EVICT_TO_BYTES: usize = BUDGET_BYTES / 4 * 3;", out)
            self.assertIn("android_text_cache_cap", out)

    def test_anicraft_prepare_lib_keeps_root_window_options(self):
        """AniCraft's generated lib.rs must carry WindowOptions/Look from main.rs for gpu_watch/startup."""
        import tempfile
        prep = (ROOT / "adapters" / "anicraft" / "prepare.sh").read_text(encoding="utf-8")
        blocks = re.findall(r"<<'PY'\n(.*?\n)PY", prep, re.DOTALL)
        block = next(b for b in blocks if "lib_p = Path(sys.argv[2])" in b)
        fixture_main = (
            "mod app;\n"
            "mod gpu_watch;\n"
            "mod startup;\n"
            "mod skipped_tests;\n"
            "/// look docs\n"
            '#[cfg(not(target_arch = "wasm32"))]\n'
            "#[derive(Clone, Debug, Default, PartialEq)]\n"
            "struct Look {\n"
            "    theme: Option<theme::Palette>,\n"
            "    shot_width: Option<u32>,\n"
            "}\n"
            '#[cfg(not(target_arch = "wasm32"))]\n'
            "#[derive(Clone, Debug, Default, PartialEq)]\n"
            "struct WindowOptions {\n"
            "    shot: Option<PathBuf>,\n"
            "    look: Look,\n"
            "}\n"
            '#[cfg(not(target_arch = "wasm32"))]\n'
            "impl WindowOptions {\n"
            "    fn reopen_view(&self, recovery_pending: bool) -> Option<&str> {\n"
            '        match self.open.as_deref() { view @ Some("about") => view, _ => None }\n'
            "    }\n"
            "}\n"
            "fn main() {}\n"
        )
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            main_rs = tmp / "main.rs"
            lib_rs = tmp / "lib.rs"
            main_rs.write_text(fixture_main, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-c", block, str(main_rs), str(lib_rs)],
                capture_output=True,
                text=True,
                shell=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            generated = lib_rs.read_text(encoding="utf-8")
            self.assertIn("pub mod app;", generated)
            self.assertIn("pub mod gpu_watch;", generated)
            self.assertIn("pub mod startup;", generated)
            self.assertNotIn("pub mod skipped_tests;", generated)
            self.assertIn("pub struct Look {", generated)
            self.assertIn("pub struct WindowOptions {", generated)
            self.assertIn("impl WindowOptions {", generated)
            self.assertIn("fn reopen_view(", generated)
            self.assertIn("use std::path::{Path, PathBuf};", generated)
            self.assertNotIn("fn main()", generated)

    def test_diacraft_adapter_wires_pickers_and_persistent_services(self):
        lib_rs = (ADAPTERS_DIR / "diacraft" / "src" / "lib.rs").read_text()
        prepare_sh = (ADAPTERS_DIR / "diacraft" / "prepare.sh").read_text()
        cargo = (ADAPTERS_DIR / "diacraft" / "Cargo.toml").read_text()
        for snippet in (
            "rfd::artcraft_saf::install_blocking",
            "pick_blocking_worker(",
            "pick_folder_blocking_worker(",
            "with_file_picker(",
            "with_stencil_picker(",
            "with_save_picker(",
            "with_export_picker(",
            "with_print_service(",
            "with_document_opens(",
            "Profile::<WindowPrefs>::open_from_env()",
            "RecentStore::open_from_env()",
            "DesktopStore::new(",
            "XDG_CONFIG_HOME",
            "XDG_STATE_HOME",
            "watch_incoming(",
            "mobile_text_bar::process_raw_input",
            "self.inner.raw_input_hook(",
            "self.inner.ui(ui, frame)",
            "self.inner.on_exit()",
        ):
            self.assertIn(snippet, lib_rs, f"diacraft adapter missing {snippet}")
        self.assertIn("stencil-tables", cargo)
        self.assertIn("com.anything.diacraft", cargo)
        self.assertIn("storytold/egui.git", prepare_sh)
        self.assertIn("epaint_default_fonts::HACK_REGULAR", prepare_sh)
        self.assertIn("epaint_default_fonts::UBUNTU_LIGHT", prepare_sh)
        self.assertIn("file_associations.patch_cargo_toml", prepare_sh)
        self.assertIn("compat.rs", prepare_sh)
        self.assertIn("request_focus(id)", prepare_sh)
        self.assertIn("focus_re = re.compile(", prepare_sh)
        self.assertIn("take_keypad_zoom", prepare_sh)
        self.assertIn("let shown: Option<()> = None;", prepare_sh)
        self.assertIn(".with_owner(ViewportId::ROOT)", prepare_sh)
        self.assertIn("boxed.preedit().is_none()", prepare_sh)
        self.assertIn("Key::Enter | Key::NumpadEnter", prepare_sh)

    def test_pubcraft_adapter_wires_worker_pickers_and_library_shim(self):
        lib_rs = (ADAPTERS_DIR / "pubcraft" / "src" / "lib.rs").read_text()
        saf_rs = (ADAPTERS_DIR / "pubcraft" / "src" / "saf.rs").read_text()
        prepare_sh = (ADAPTERS_DIR / "pubcraft" / "prepare.sh").read_text()
        cargo = (ADAPTERS_DIR / "pubcraft" / "Cargo.toml").read_text()
        for snippet in (
            "rfd::artcraft_saf::install_blocking",
            "pick_open_blocking_worker(",
            "pick_blocking_worker(",
            "pick_folder_blocking_worker(",
            "self.inner.open_path(&path)",
            "self.inner.frame(ui)",
            "XDG_CONFIG_HOME",
            "XDG_CACHE_HOME",
            "XDG_STATE_HOME",
            "XDG_DATA_HOME",
            "watch_incoming(",
            "mobile_text_bar::process_raw_input",
            "mobile_text_bar::show_text_bar",
            "touch_gestures::process_raw_input",
        ):
            self.assertIn(snippet, lib_rs, f"pubcraft adapter missing {snippet}")
        self.assertIn("pub fn pick_open_blocking_worker(", saf_rs)
        self.assertIn("wait_answer_worker(", saf_rs)
        self.assertIn("com.anything.pubcraft", cargo)
        self.assertIn("name = \"pubcraft\"", prepare_sh)
        self.assertIn("path = \"src/lib.rs\"", prepare_sh)
        self.assertIn("options.zoom_factor", prepare_sh)
        self.assertIn("file_associations.patch_cargo_toml", prepare_sh)


if __name__ == "__main__":
    unittest.main()

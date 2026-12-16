#!/usr/bin/env python3
"""Unit tests for adapters in adapters/."""

import os
from pathlib import Path
import re
import shutil
import subprocess  # nosec B404 - test harness runs trusted local tools, always with shell=False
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
        """Verify [package.metadata.android] package ID follows com.artcraft.<app> or dev.tracedraw.app."""
        for adapter in self.adapters:
            cargo = adapter / "Cargo.toml"
            if cargo.is_file():
                with open(cargo, "rb") as f:
                    data = tomllib.load(f)
                meta = data.get("package", {}).get("metadata", {}).get("android", {})
                package_id = meta.get("package", "")
                if package_id:
                    self.assertTrue(
                        package_id.startswith("com.artcraft.") or package_id == "dev.tracedraw.app",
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
            / "artcraft"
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
        for app in ("anicraft", "earthcraft", "ferrite", "fieldcraft", "mapcraft", "papercraft", "pcbcraft", "pixelcraft", "prowave", "rustgis", "solidcraft", "transit"):
            self.assertIn(f'*" {app} "*', build_common)
        # Customized Activities are not overwritten by the template sync.
        self.assertNotIn('*" photocraft "*', build_common)
        self.assertNotIn('*" vectorcraft "*', build_common)
        self.assertNotIn('*" subcraft "*', build_common)

    def test_prowave_loads_saved_recent_projects(self):
        """Verify ProWave's synthesized create_app loads the saved recent list, as desktop main does."""
        prepare_sh = (ADAPTERS_DIR / "prowave" / "prepare.sh").read_text()

        self.assertIn("app.ui.recent = recent_files::Recent::load();", prepare_sh)

    def test_vectorcraft_saf_folder_picker_and_save_export(self):
        """Verify VectorCraft wires PickRequest::Folder and handles SAF save filename suffixes."""
        vc_lib = (ADAPTERS_DIR / "vectorcraft" / "src" / "lib.rs").read_text()
        vc_java = (
            ADAPTERS_DIR
            / "vectorcraft"
            / "java"
            / "com"
            / "artcraft"
            / "vectorcraft"
            / "VectorCraftActivity.java"
        ).read_text()

        # Folder picker must be wired to vcRequestFolder instead of returning None
        self.assertIn("PickRequest::Folder =>", vc_lib)
        self.assertIn('jni_str!("vcRequestFolder")', vc_lib)
        self.assertNotIn("PickRequest::Folder => return None", vc_lib)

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

        self.assertEqual(checked_text_editors, 25, f"Expected exactly 25 activities checked, got {checked_text_editors}")

        # ArtCraft Launcher input view & activity checks
        launcher_input = (
            ROOT
            / "launcher"
            / "apps"
            / "artcraft-launcher-android"
            / "android"
            / "app"
            / "src"
            / "main"
            / "java"
            / "com"
            / "artcraft"
            / "launcher"
            / "ArtCraftInputView.java"
        ).read_text()
        self.assertNotIn("isFocused() && getVisibility()", launcher_input)
        self.assertIn("return getVisibility() == VISIBLE;", launcher_input)

        launcher_activity = (
            ROOT
            / "launcher"
            / "apps"
            / "artcraft-launcher-android"
            / "android"
            / "app"
            / "src"
            / "main"
            / "java"
            / "com"
            / "artcraft"
            / "launcher"
            / "ArtCraftLauncherActivity.java"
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
            text = (ROOT / rel).read_text()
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

        self.assertEqual(checked, 26, f"Expected 26 Java files with SAF openOutputStream checked, got {checked}")

    def test_copy_uri_to_file_falls_back_when_channel_size_is_zero(self):
        """Ensure copyUriToFile never returns 0B silently when FileChannel.size() is 0 or incomplete."""
        java_files = list((ROOT / "adapters").glob("*/java/**/*.java"))
        java_files.append(ROOT / "templates" / "android" / "SafActivity.java")
        java_files.append(ROOT / "templates" / "android" / "__CLASS__.java")

        checked = 0
        for f in java_files:
            text = f.read_text()
            if "outChannel.transferFrom" not in text:
                continue
            rel = f.relative_to(ROOT)
            self.assertIn(
                "if (size > 0 && transferred == size)",
                text,
                f"{rel} must verify size > 0 && transferred == size before skipping InputStream fallback",
            )
            checked += 1

        self.assertGreaterEqual(checked, 23)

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
            divider_rs.write_text("        divider.bar = divider.bar.intersect(rect);\n")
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
            self.assertIn("craft_touch_scroll", hooks_rs.read_text())
            self.assertIn("reach: size.hit.target.max(44.0),", targets_rs.read_text())
            self.assertNotIn("divider.bar.intersect(rect)", divider_rs.read_text())
            self.assertIn("PressPhase::DragStart", tool_host_rs.read_text())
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
            ROOT / "adapters" / "photocraft" / "java" / "com" / "artcraft" / "photocraft" / "PhotoCraftActivity.java"
        ).read_text()
        self.assertIn("boolean hasRead = checkSelfPermission(Manifest.permission.READ_EXTERNAL_STORAGE)", activity_java)
        self.assertIn("boolean hasWrite = checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE)", activity_java)
        self.assertIn("if (hasRead && hasWrite) return;", activity_java)

    def test_rscode_android_webview_host_wiring(self):
        """RSCode's Android WebView backend, Java host and staged host page must stay wired."""
        prep = (ADAPTERS_DIR / "rscode" / "prepare.sh").read_text()
        for needle in (
            '(webview_dir / "android.rs").write_text',
            "mod android;",
            "pub use android::{ClipView, Retained, View, place, supported};",
            'cp -f "$ADAPTER/java/com/artcraft/rscode/GpuiWebView.java"',
            "GpuiWebView.attach(this);",
            "GpuiWebView.detach(this);",
            'WEBVIEW_PRE="$SRC_ABS/upstream/src/vs/workbench/contrib/webview/browser/pre"',
            'jni = \\"0.21\\"',
            'ndk-context = \\"0.1\\"',
        ):
            self.assertIn(needle, prep)
        rs = (ADAPTERS_DIR / "rscode" / "webview" / "android.rs").read_text()
        self.assertIn("Java_com_artcraft_rscode_GpuiWebView_webviewMessage", rs)
        self.assertIn("Java_com_artcraft_rscode_GpuiWebView_serveResource", rs)
        self.assertIn('"com.artcraft.rscode.GpuiWebView"', rs)
        self.assertNotIn("com.rscode.android", rs)
        java = (ADAPTERS_DIR / "rscode" / "java" / "com" / "artcraft" / "rscode" / "GpuiWebView.java").read_text()
        self.assertIn("package com.artcraft.rscode;", java)
        self.assertIn("public static native void webviewMessage(int id, String message);", java)
        self.assertIn("public static native String serveResource(int id, String url, String method);", java)
        self.assertIn('System.loadLibrary("rscode_android");', java)

    def test_rscode_android_exthost_runtime_wiring(self):
        """RSCode's Android extension host, runtime extraction, HTTP bridge and shims must stay wired."""
        adapter = ADAPTERS_DIR / "rscode"
        prep = (adapter / "prepare.sh").read_text()
        for needle in (
            'cp -f "$ADAPTER/patches/exthost-request-android.rs"',
            'cp -f "$ADAPTER/java/com/artcraft/rscode/RuntimeAssets.java"',
            'cp -f "$ADAPTER/java/com/artcraft/rscode/HttpBridge.java"',
            'extract_runtime_assets(&app);',
            'com.artcraft.rscode.RuntimeAssets',
            'com/artcraft/rscode/RuntimeAssets',
            'RSCODE_NODE_BIN',
            'VSCODE_CWD',
            'use android::{lookup_kerberos_authorization, resolve_proxy_with, send};',
            'Runtime::executable',
            'let runtime = Runtime::Node;',
            'exthost-assets/',
            'out-exthost.zip',
            'node_modules.zip',
            'extensions.zip',
            'libnode_bin.so',
        ):
            self.assertIn(needle, prep, f"prepare.sh missing {needle!r}")
        rs = (adapter / "patches" / "exthost-request-android.rs").read_text()
        self.assertIn('"com.artcraft.rscode.HttpBridge"', rs)
        self.assertIn('"httpFetch"', rs)
        self.assertIn('"httpDownload"', rs)
        self.assertIn("pub(super) fn download(", rs)
        self.assertNotIn("com.rscode.android", rs)
        http_java = (adapter / "java" / "com" / "artcraft" / "rscode" / "HttpBridge.java").read_text()
        self.assertIn("package com.artcraft.rscode;", http_java)
        self.assertIn("public static String httpFetch(", http_java)
        self.assertIn("public static int httpDownload(", http_java)
        self.assertIn("FileOutputStream", http_java)
        self.assertIn("get_to_file", prep)
        self.assertIn("download_vsix_to_file", prep)
        self.assertIn("download_to_file", prep)
        runtime_java = (adapter / "java" / "com" / "artcraft" / "rscode" / "RuntimeAssets.java").read_text()
        self.assertIn("package com.artcraft.rscode;", runtime_java)
        self.assertIn('"exthost-assets/"', runtime_java)
        self.assertIn('"out-exthost.zip"', runtime_java)
        self.assertIn('"node_modules.zip"', runtime_java)
        self.assertIn('"extensions.zip"', runtime_java)
        self.assertIn("public static void extract(Context context)", runtime_java)
        for shim_target in (
            "node_modules/@vscode/spdlog/index.js",
            "node_modules/@vscode/native-watchdog/index.js",
            "node_modules/node-pty/lib/index.js",
            "node_modules/@parcel/watcher/index.js",
            "node_modules/keytar/index.js",
            "node_modules/native-keymap/index.js",
            "node_modules/@vscode/policy-watcher/index.js",
            "node_modules/@vscode/sqlite3/index.js",
        ):
            self.assertIn(shim_target, runtime_java)
        self.assertIn('SHIM_ASSET_DIR="$DEST/assets/exthost-assets/shims"', prep)
        self.assertIn('copyShims(context, targetRoot)', runtime_java)
        shims = sorted(p.name for p in (adapter / "shims").glob("*.js"))
        self.assertEqual(
            shims,
            [
                "keytar.js",
                "native-keymap.js",
                "native-watchdog.js",
                "node-pty.js",
                "parcel-watcher.js",
                "policy-watcher.js",
                "spdlog-shim.js",
                "sqlite3.js",
            ],
        )
        for tool in ("fetch-node-android.sh", "prepare-upstream.sh"):
            self.assertTrue((adapter / "tools" / tool).is_file(), f"adapters/rscode/tools/{tool} missing")

    def test_rscode_termux_setup_guide(self):
        """Termux allow-external-apps is detected by a probe and guided with copy/open/retry."""
        adapter = ADAPTERS_DIR / "rscode"
        src = (adapter / "java" / "com" / "artcraft" / "rscode" / "TermuxBroker.java").read_text()
        for needle in (
            "allow-external-apps=true",
            "termux-reload-settings",
            "PREF_ALLOW_EXTERNAL_OK",
            "maybeProbeExternalApps",
            "Finish Termux setup",
            "Open Termux",
            "Copy command",
            "onActivityResumed",
            "termux-setup-storage",
            "hasAllFilesAccess",
            "Allow file access for terminal",
            "ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION",
        ):
            self.assertIn(needle, src, f"TermuxBroker.java missing {needle!r}")
        prep = (adapter / "prepare.sh").read_text()
        self.assertIn("termuxBroker.onActivityResumed();", prep)

    def test_rscode_monospace_font_loaded(self):
        """Android GPUI loads a real monospace family for editor/terminal rendering."""
        adapter = ADAPTERS_DIR / "rscode"
        platform = (adapter / "vendor" / "gpui_android" / "src" / "platform.rs").read_text()
        self.assertIn('name.starts_with("DroidSansMono")', platform)
        self.assertIn('name.starts_with("RobotoMono")', platform)
        self.assertIn('name.starts_with("NotoSansMono")', platform)
        prep = (adapter / "prepare.sh").read_text()
        self.assertIn("ANDROID_MONOSPACE_FAMILIES", prep)
        self.assertIn('"Droid Sans Mono"', prep)

    def test_rscode_claude_code_glibc_runtime(self):
        """Claude Code's linux-arm64 CLI must run through the bundled glibc loader and wrapper."""
        adapter = ADAPTERS_DIR / "rscode"
        prep = (adapter / "prepare.sh").read_text()
        for needle in (
            "libclaude_cli.so",
            "libclaude_launcher.so",
            "claude-code-${CLAUDE_VERSION}-linux-arm64.bin",
            "glibc_${GLIBC_VERSION}_aarch64.deb",
            "Claude Code launcher",
            "android_patch_extension_package",
            "RSCODE_GLIBC_LIBS",
            "RSCODE_CLAUDE_WRAPPER",
            "ACCESS_NETWORK_STATE",
            'cfg!(target_os = "android") || self.setting("window.dialogStyle") == "custom"',
        ):
            self.assertIn(needle, prep, f"prepare.sh missing {needle!r}")
        self.assertIn("patch('workbench/dialogs.rs'", prep)
        launcher = (adapter / "shim" / "claude_launcher.c").read_text()
        for needle in ("--library-path", "libclaude_cli.so", "RSCODE_GLIBC_LIBS", "native-binary"):
            self.assertIn(needle, launcher)
        runtime_java = (adapter / "java" / "com" / "artcraft" / "rscode" / "RuntimeAssets.java").read_text()
        for needle in (
            "prepareClaudeRuntime",
            "claudeCode.claudeProcessWrapper",
            "resolv.conf",
            "libglibc_ld.so",
            "ConnectivityManager",
            "claude-wrapper",
        ):
            self.assertIn(needle, runtime_java)

if __name__ == "__main__":
    unittest.main()

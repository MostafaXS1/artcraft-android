#!/usr/bin/env python3
"""Unit tests for adapters in adapters/."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess  # nosec B404 - test harness runs trusted local tools, always with shell=False
import sys
import tempfile
import time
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
            # Unpacked on a worker thread while android_main keeps answering the Activity.
            'extract_runtime_assets(&worker_app);',
            'app.input_events_iter()',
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
        self.assertIn('cp -f "$ADAPTER/shims/android-linux-exec.cjs" "$SHIM_ASSET_DIR/android-linux-exec.cjs"', prep)
        self.assertIn('{"shims/android-linux-exec.cjs", "android-linux-exec.cjs"}', runtime_java)
        self.assertIn('copyShims(context, targetRoot)', runtime_java)
        shims = sorted(p.name for p in (adapter / "shims").glob("*.*js"))
        self.assertEqual(
            shims,
            [
                "android-linux-exec.cjs",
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
        """Termux setup is one persistent checklist: install from GitHub, permission, one paste."""
        adapter = ADAPTERS_DIR / "rscode"
        java = adapter / "java" / "com" / "artcraft" / "rscode"
        broker = (java / "TermuxBroker.java").read_text()
        setup = (java / "TermuxSetup.java").read_text()
        for needle in (
            "PREF_ALLOW_EXTERNAL_OK",
            "maybeProbeExternalApps",
            "onActivityResumed",
            "hasAllFilesAccess",
            "ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION",
            "rscode-termux-setup",  # the extension's trigger file
            "Allow file access for terminal",  # container users still get the storage guide
            # A sent intent that Termux never starts (Xiaomi Autostart) is noticed and re-sent.
            "checkNotStarted",
            "resendNotStarted",
            "NOT_STARTED_GIVE_UP_MS",
            "catch (IllegalStateException blocked)",
        ):
            self.assertIn(needle, broker, f"TermuxBroker.java missing {needle!r}")
        for needle in (
            "Set Up Termux",
            # One pasted line: storage access and external apps together.
            "termux-setup-storage",
            "allow-external-apps=true",
            "termux-reload-settings",
            "Copy and Open Termux",
            # Termux from its GitHub release, verified before install.
            "api.github.com/repos/termux/termux-app/releases/latest",
            "72fdb596045116bf5ba1b5bdf5b26fddb9acc0bd074ad9f2da9eb0ae85e83a4e",
            "canRequestPackageInstalls",
            "PackageInstaller.STATUS_PENDING_USER_ACTION",
            # Version guards for Android 9 to 17.
            "RECEIVER_NOT_EXPORTED",
            "POST_NOTIFICATIONS",
        ):
            self.assertIn(needle, setup, f"TermuxSetup.java missing {needle!r}")
        self.assertNotIn("Finish Termux setup", broker)  # the vanishing popup is gone
        self.assertIn("showTermuxNotStarted", setup)
        # API 31 exception classes must not be named (verification on Android 9-11).
        self.assertNotIn("BackgroundServiceStartNotAllowedException blocked", broker)
        prep = (adapter / "prepare.sh").read_text()
        self.assertIn("termuxBroker.onActivityResumed();", prep)
        self.assertIn("termuxBroker.stop();", prep)
        self.assertIn('"$ADAPTER/java/com/artcraft/rscode/TermuxSetup.java"', prep)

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

    def test_rscode_android_pointer_drag_events(self):
        """Mouse/trackpad/stylus drags dispatch real pointer events (GPUI drag-and-drop)."""
        events = (ADAPTERS_DIR / "rscode" / "vendor" / "gpui_android" / "src" / "events.rs").read_text()
        for needle in (
            "Source::Mouse",
            "ToolType::Mouse",
            "ToolType::Stylus",
            "handle_mouse_motion",
            "MouseDownEvent",
            "pressed_button: pressed",
            "MotionAction::Scroll",
            "ScrollSource::Pointer",
            # A real mouse sends DOWN+BUTTON_PRESS and BUTTON_RELEASE+UP for one click: the
            # button must be pressed and released once, not twice.
            "contact: true",
            "MotionAction::ButtonPress",
            "MotionAction::ButtonRelease",
        ):
            self.assertIn(needle, events, f"events.rs missing {needle!r}")

    def test_rscode_linux_environment_choice(self):
        """Terminals and tools run in Termux or in a Linux container (bundled proot) the user picks."""
        adapter = ADAPTERS_DIR / "rscode"
        ext = adapter / "extensions" / "android-environment"
        manifest = json.loads((ext / "package.json").read_text())
        commands = {c["command"] for c in manifest["contributes"]["commands"]}
        for command in ("rscode.android.selectEnvironment", "rscode.android.installContainer",
                        "rscode.android.removeContainer", "rscode.android.setDefaultContainer",
                        "rscode.android.setUpTermux"):
            self.assertIn(command, commands)
        # The Termux setup checklist is opened through a trigger file the broker watches.
        self.assertIn("rscode-termux-setup", (ext / "extension.js").read_text())
        prep_text = (adapter / "prepare.sh").read_text()
        for permission in ("android.permission.REQUEST_INSTALL_PACKAGES", "android.permission.POST_NOTIFICATIONS"):
            self.assertIn(permission, prep_text)
        # The wrapper an earlier build shipped is gone; its leftover setting value is cleared.
        self.assertIn(r"/files\/\.rscode\/claude-wrapper$/", (ext / "extension.js").read_text())
        settings = manifest["contributes"]["configuration"]["properties"]
        # "android": the built-in Android shell, with no Linux environment installed.
        self.assertEqual(settings["android.linuxEnvironment"]["enum"], ["termux", "container", "android"])
        self.assertEqual(settings["android.linuxEnvironment"]["default"], "termux")
        self.assertEqual(manifest["capabilities"]["untrustedWorkspaces"]["supported"], True)
        self.assertIn("android.defaultContainer", settings)
        self.assertIn("onStartupFinished", manifest["activationEvents"])
        catalog = (ext / "containers.js").read_text()
        for needle in (
            "rscode-environment",
            # Pinned downloads, checked before unpacking.
            "ec3045bc27d4fdb0a6f4405f7f8a71058477832225c03f853f062e949d442964",  # Alpine 3.25.1
            "5a1906794ced63a71a8119c3f211ef5f0bbe0a243001b4bbd41fdf80c5b219fd",  # Ubuntu 26.04.1
            "sha256:48fb00926fe468d83ca04ee6775f36350d17e0f328dfcb03aadb5de0c52ae3f6",  # Debian 13
            "sha256:ccc3f7378f0e8e37b5eda3f83b32968509a7ac59ae2223657eafba6bcd62b7ff",  # Arch Linux ARM
            ".wh..wh..opq",
        ):
            self.assertIn(needle, catalog, f"containers.js missing {needle!r}")
        shim = (adapter / "shim" / "termux_shim.c").read_text()
        for needle in ("rscode-environment", "libproot.so", "libproot_loader.so", "PROOT_LOADER",
                       "--link2symlink", "Android: Install Linux Container", "make_terminal_cooked",
                       # An early exit in Termux must not leave the input feeder blocked on its FIFO.
                       "kill \\\"$feeder\\\" 2>/dev/null; rm -f \\\"$fifo\\\"' EXIT",
                       "kill -0 $$ 2>/dev/null || break",
                       # The PTY size watcher ends with the program it resizes.
                       "(while kill -0 $$ 2>/dev/null; do",
                       # A re-sent request runs at most once, and never after it gave up.
                       "/claim 2>/dev/null || exit 0\\n",
                       # Shared storage has no symlinks: a project's .venv lives in the container.
                       '"%s/containers/%s/venvs/%016llx"', '"%s:%s/.venv"',
                       # ...for the open workspace folders too, under /sdcard as well.
                       'getenv("RSCODE_WORKSPACE_FOLDERS")', '"%s:/sdcard%s/.venv"',
                       "python3 python3-venv python3-pip", "python python-pip"):
            self.assertIn(needle, shim, f"termux_shim.c missing {needle!r}")
        self.assertNotIn("proot-distro", shim)
        prep = (adapter / "prepare.sh").read_text()
        for needle in ("libproot.so", "libproot_loader.so", "libtalloc.so", "libandroid-shmem.so",
                       "da329490a50b9708d3be17357013cb3cd1c20b84c1849b51d437cb19ea2b1439",
                       "elf_relink.py", '"$SHIM_ASSET_DIR/extensions/android-environment/"'):
            self.assertIn(needle, prep, f"prepare.sh missing {needle!r}")
        runtime_java = (adapter / "java" / "com" / "artcraft" / "rscode" / "RuntimeAssets.java").read_text()
        for path in sorted(ext.rglob("*.js")) + [ext / "package.json"]:
            relative = path.relative_to(ext).as_posix()
            if relative.startswith("test/"):
                continue
            self.assertIn(f'"extensions/android-environment/{relative}"', runtime_java)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_rscode_container_manager_node_tests(self):
        """The container manager's download, hash, tar/OCI unpacking and removal tests pass."""
        ext = ADAPTERS_DIR / "rscode" / "extensions" / "android-environment"
        result = subprocess.run(["node", "--test"], cwd=ext, capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0, result.stdout[-3000:] + result.stderr[-2000:])

    def test_rscode_elf_relink(self):
        """elf_relink.py rewrites DT_NEEDED and DT_RUNPATH in place without moving offsets."""
        tool = ADAPTERS_DIR / "rscode" / "tools" / "elf_relink.py"
        sample = shutil.which("cc") and Path("/bin/true")
        if not sample or not sample.exists() or not sys.platform.startswith("linux"):
            self.skipTest("needs a Linux ELF to patch")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "elf"
            shutil.copy(sample, target)
            size = target.stat().st_size
            result = subprocess.run([sys.executable, str(tool), str(target), "--needed", "libc.so.6=libc.so"],
                                    capture_output=True, text=True, check=True)
            self.assertIn("NEEDED libc.so", result.stdout)
            self.assertEqual(target.stat().st_size, size)

    @unittest.skipUnless(shutil.which("cc") and sys.platform.startswith("linux"), "needs a host C compiler")
    def test_rscode_shim_runs_tools_in_chosen_container(self):
        """In container mode the shim execs the bundled proot with the rootfs, binds and a clean env."""
        source = ADAPTERS_DIR / "rscode" / "shim" / "termux_shim.c"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            libdir = root / "lib"
            libdir.mkdir()
            binary = libdir / "librscode_termux_shim.so"
            subprocess.run(["cc", "-O1", "-pthread", "-o", str(binary), str(source)], check=True,
                           capture_output=True)
            recorded = root / "proot-args"
            fake_proot = libdir / "libproot.so"
            fake_proot.write_text("#!/bin/sh\nfor a in \"$@\"; do printf '%s\\n' \"$a\"; done > \"$RECORD\"\n"
                                  "printf '%s\\n' \"$PROOT_LOADER\" > \"$RECORD.loader\"\nexit 7\n")
            fake_proot.chmod(0o755)
            (libdir / "libproot_loader.so").write_bytes(b"")
            (libdir / "libproot_loader.so").chmod(0o755)
            data = root / "data"
            files = data / "files"
            request_root = files / "coiman-termux"
            request_root.mkdir(parents=True)
            (data / "glib" / "etc").mkdir(parents=True)
            (data / "glib" / "etc" / "resolv.conf").write_text("nameserver 192.0.2.1\n")
            rootfs = files / "containers" / "alpine" / "rootfs"
            rootfs.mkdir(parents=True)
            work = files / "work dir"
            work.mkdir()
            env = dict(os.environ, RSCODE_TERMUX_REQ=str(request_root), RSCODE_TERMUX_TOOL="git",
                       GIT_TEST="1", RECORD=str(recorded), RSCODE_SECRET="x")

            def run(choice):
                (files / "rscode-environment").write_text(choice + "\n")
                recorded.unlink(missing_ok=True)
                return subprocess.run([str(binary), "status", "a b"], cwd=work, env=env, capture_output=True,
                                      text=True, timeout=20)

            result = run("container alpine")
            self.assertEqual(result.returncode, 7, result.stderr)  # proot's own exit status
            args = recorded.read_text().splitlines()
            self.assertEqual(args[:2], ["-0", "--link2symlink"])
            self.assertEqual(args[args.index("-r") + 1], str(rootfs))
            self.assertIn(f"{data / 'glib' / 'etc' / 'resolv.conf'}:/etc/resolv.conf", args)
            # Only the working folder of the app's private data is visible, not all of it.
            self.assertIn(f"{work}:{work}", args)
            # The launcher paths extensions type into the terminal (<files>/bin/python3) run the
            # container's own interpreter, the project's .venv first.
            launchers = files / "containers" / "alpine" / "launchers"
            self.assertIn(f"{launchers}:{files / 'bin'}", args)
            venv_bin = work / ".venv" / "bin"
            venv_bin.mkdir(parents=True)
            (venv_bin / "python3").write_text("#!/bin/sh\necho \"venv python3 $*\"\n")
            (venv_bin / "python3").chmod(0o755)
            ran = subprocess.run(["sh", str(launchers / "python3"), "main.py"], cwd=work,
                                 env=dict(os.environ, VIRTUAL_ENV=""), capture_output=True, text=True, timeout=20)
            self.assertEqual(ran.stdout.strip(), "venv python3 main.py", ran.stderr)
            shutil.rmtree(work / ".venv")
            self.assertFalse(any(a.startswith(f"{data}:") or a == str(data) for a in args))
            self.assertEqual(args[args.index("-w") + 1], str(work))

            # The app names its data directory through a link (/data/user/0 -> /data/data), while
            # getcwd() reports the real path: the folder is still found and bound under both names,
            # and so is the app's TMPDIR (Claude Code writes its cwd file there by absolute path).
            alias = root / "user0"
            alias.symlink_to(data)
            app_tmp = alias / "files" / "tmp"
            (data / "files" / "tmp").mkdir()
            aliased = dict(env, RSCODE_TERMUX_REQ=str(alias / "files" / "coiman-termux"), TMPDIR=str(app_tmp))
            (files / "rscode-environment").write_text("container alpine")
            outside = root / "outside"
            outside.mkdir()
            # Installed extensions: the Python extension runs its helpers and debugpy from there.
            ext_dir = data / "files" / ".rscode"
            ext_dir.mkdir()
            for cwd, expect_work in ((work, True), (outside, False)):
                recorded.unlink(missing_ok=True)
                result = subprocess.run([str(binary), "status"], cwd=cwd, env=aliased, capture_output=True,
                                        text=True, timeout=20)
                self.assertEqual(result.returncode, 7, result.stderr)
                binds = recorded.read_text().splitlines()
                if expect_work:
                    self.assertIn(f"{work}:{work}", binds)
                    self.assertIn(f"{work}:{alias / 'files' / 'work dir'}", binds)
                    self.assertEqual(binds[binds.index("-w") + 1], str(work))
                else:
                    self.assertEqual(binds[binds.index("-w") + 1], "/root")
                # The host side is the canonical path; the guest sees it under both names.
                real_tmp = data / "files" / "tmp"
                self.assertIn(f"{real_tmp}:{app_tmp}", binds)
                self.assertIn(f"{real_tmp}:{real_tmp}", binds)
                self.assertIn(f"{ext_dir}:{alias / 'files' / '.rscode'}", binds)
                self.assertIn(f"{ext_dir}:{ext_dir}", binds)
                # Never the app's data directory itself.
                self.assertFalse(any(b.startswith(f"{data}:") or b.startswith(f"{alias}:") for b in binds))

            # A TMPDIR that leaves app data through ".." binds nothing.
            escaped = dict(aliased, TMPDIR=str(alias / "files" / ".." / ".." / "outside"))
            recorded.unlink(missing_ok=True)
            subprocess.run([str(binary), "status"], cwd=outside, env=escaped, capture_output=True, timeout=20)
            self.assertFalse(any(str(outside) in b for b in recorded.read_text().splitlines()))
            self.assertEqual(args[args.index("/usr/bin/env") + 1], "-i")
            self.assertIn("HOME=/root", args)
            self.assertIn("GIT_TEST=1", args)
            self.assertIn("GIT_CONFIG_KEY_0=safe.directory", args)
            self.assertFalse(any(a.startswith("RSCODE_SECRET") or a.startswith("RECORD=") for a in args))
            self.assertEqual(args[-3:], ["git", "status", "a b"])
            self.assertIn("apk add $0", args[-4])
            self.assertEqual(recorded.with_suffix(".loader").read_text().strip(), str(libdir / "libproot_loader.so"))

            # Python: the hint names what a venv and pip need, and a project's .venv comes first.
            py_env = dict(env, RSCODE_TERMUX_TOOL="python3")
            (files / "rscode-environment").write_text("container alpine")
            subprocess.run([str(binary), "-V"], cwd=work, env=py_env, capture_output=True, timeout=20)
            command = recorded.read_text().splitlines()[-3]
            self.assertIn("apk add python3 py3-pip", command)
            self.assertIn('PATH="$VIRTUAL_ENV/bin:$PATH"', command)
            self.assertTrue(command.startswith('if [ -x "$PWD/.venv/bin/python" ]'))

            # Any number of arguments (no fixed argv cap).
            many = [f"file{i}" for i in range(500)]
            (files / "rscode-environment").write_text("container alpine")
            result = subprocess.run([str(binary), "add", *many], cwd=work, env=env, capture_output=True,
                                    text=True, timeout=20)
            self.assertEqual(result.returncode, 7, result.stderr)
            self.assertEqual(recorded.read_text().splitlines()[-500:], many)

            # SHELL is files/bin/bash (this shim): `bash` on a terminal with no command is the
            # interactive shell; `bash -c ...` stays a command.
            bash_link = root / "bin" / "bash"
            bash_link.parent.mkdir()
            bash_link.symlink_to(binary)
            shell_env = {k: v for k, v in env.items() if k != "RSCODE_TERMUX_TOOL"}
            master, slave = os.openpty()
            try:
                (files / "rscode-environment").write_text("container alpine")
                subprocess.run([str(bash_link), "-l"], cwd=work, env=shell_env, stdin=slave,
                               capture_output=True, timeout=20)
                self.assertIn("exec bash -l", recorded.read_text())
                # Shell integration adds an app-private --init-file: still the interactive shell.
                recorded.write_text("")
                subprocess.run([str(bash_link), "--init-file", "/app/shellIntegration-bash.sh"], cwd=work,
                               env=shell_env, stdin=slave, capture_output=True, timeout=20)
                self.assertIn("exec bash -l", recorded.read_text())
                self.assertNotIn("shellIntegration", recorded.read_text())
                subprocess.run([str(bash_link), "-c", "echo hi"], cwd=work, env=shell_env, stdin=slave,
                               capture_output=True, timeout=20)
                self.assertEqual(recorded.read_text().splitlines()[-3:], ["bash", "-c", "echo hi"])
            finally:
                os.close(master)
                os.close(slave)

            result = run("container ubuntu")  # not installed
            self.assertEqual(result.returncode, 127)
            self.assertIn("Android: Install Linux Container", result.stderr)
            self.assertFalse(recorded.exists())

            result = run("container ../etc")  # invalid: falls back to Termux (not set up here)
            self.assertFalse(recorded.exists())
            self.assertNotEqual(result.returncode, 7)

    @unittest.skipUnless(shutil.which("cc") and sys.platform.startswith("linux"), "needs a host C compiler")
    def test_rscode_shim_builtin_tools_and_android_shell(self):
        """git/rg/fastfetch run the bundled binaries in every environment; "android" needs nothing."""
        source = ADAPTERS_DIR / "rscode" / "shim" / "termux_shim.c"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            libdir = root / "lib"
            libdir.mkdir()
            binary = libdir / "librscode_termux_shim.so"
            subprocess.run(["cc", "-O1", "-pthread", "-o", str(binary), str(source)], check=True,
                           capture_output=True)
            recorded = root / "tool-run"
            for tool in ("git", "rg", "fastfetch"):
                fake = libdir / f"libtool_{tool}.so"
                fake.write_text("#!/bin/sh\n{ echo \"$0\"; for a in \"$@\"; do echo \"arg:$a\"; done; env; }"
                                f" > \"$RECORD\"\nexit 5\n")
                fake.chmod(0o755)
            files = root / "data" / "files"
            request_root = files / "coiman-termux"
            request_root.mkdir(parents=True)
            (files / "git" / "libexec" / "git-core").mkdir(parents=True)
            (files / "git" / "share" / "git-minimal").mkdir(parents=True)
            (files / "git" / "share" / "git-minimal" / "curl-ca-bundle.crt").write_text("ca")
            bindir = root / "bin"
            bindir.mkdir()
            for name in ("git", "rg", "fastfetch", "python3", "bash"):
                (bindir / name).symlink_to(binary)
            env = {"PATH": os.environ.get("PATH", ""), "RSCODE_TERMUX_REQ": str(request_root),
                   "RSCODE_TERMUX_PUBLIC": str(root / "public"), "RECORD": str(recorded),
                   "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.name", "GIT_CONFIG_VALUE_0": "me"}

            # The bundled git runs whatever the environment is, with its helper paths set and the
            # shared-storage settings added after the caller's own GIT_CONFIG entries.
            for choice in ("termux", "container alpine", "android"):
                (files / "rscode-environment").write_text(choice)
                recorded.unlink(missing_ok=True)
                result = subprocess.run([str(bindir / "git"), "status", "a b"], env=env,
                                        capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 5, choice + ": " + result.stderr)
                out = recorded.read_text().splitlines()
                self.assertTrue(out[0].endswith("libtool_git.so"), out[0])
                self.assertEqual(out[1:3], ["arg:status", "arg:a b"])
                self.assertIn(f"GIT_EXEC_PATH={files / 'git' / 'libexec' / 'git-core'}", out)
                self.assertIn(f"GIT_SSL_CAINFO={files / 'git' / 'share' / 'git-minimal' / 'curl-ca-bundle.crt'}", out)
                self.assertIn("GIT_CONFIG_COUNT=3", out)
                self.assertIn("GIT_CONFIG_KEY_0=user.name", out)
                self.assertIn("GIT_CONFIG_KEY_1=safe.directory", out)
                self.assertIn("GIT_CONFIG_KEY_2=core.filemode", out)
            for tool in ("rg", "fastfetch"):
                recorded.unlink(missing_ok=True)
                result = subprocess.run([str(bindir / tool), "--version"], env=env, capture_output=True,
                                        text=True, timeout=20)
                self.assertEqual(result.returncode, 5, result.stderr)
                self.assertTrue(recorded.read_text().splitlines()[0].endswith(f"libtool_{tool}.so"))
                self.assertNotIn("GIT_EXEC_PATH=", recorded.read_text())

            # "android": nothing else is available, and the message says how to get it.
            (files / "rscode-environment").write_text("android\n")
            result = subprocess.run([str(bindir / "python3"), "-V"], env=env, capture_output=True,
                                    text=True, timeout=20)
            self.assertEqual(result.returncode, 127)
            self.assertIn("needs a Linux environment", result.stderr)
            self.assertIn("Android: Select Linux Environment", result.stderr)
            # `bash -c` runs in Android's shell (absent on this host: the error names it).
            result = subprocess.run([str(bindir / "bash"), "-c", "echo hi"], env=env, capture_output=True,
                                    text=True, timeout=20)
            if not Path("/system/bin/sh").exists():
                self.assertEqual(result.returncode, 126)
                self.assertIn("/system/bin/sh", result.stderr)

            # A build without the bundled git routes the name to the environment as before.
            (libdir / "libtool_git.so").unlink()
            result = subprocess.run([str(bindir / "git"), "status"], env=env, capture_output=True,
                                    text=True, timeout=20)
            self.assertEqual(result.returncode, 127)
            self.assertIn("needs a Linux environment", result.stderr)

    def test_rscode_builtin_tools_staged(self):
        """prepare.sh stages pinned static git/ripgrep/fastfetch and ptyrun; RuntimeAssets links git."""
        adapter = ADAPTERS_DIR / "rscode"
        prep = (adapter / "prepare.sh").read_text()
        for needle in (
            "f62332d84b40c15e3d572dff87fe91d9ddead7da3b81d3123a7abe424e4e0a4e",  # git-minimal 2.56.1
            "374f1886be881e8e8683d7107278f7af1b6017fda75eb97de71f5783f42b0110",  # ripgrep 16.0.0 musl
            "0706eb7ea93a816f54faf8063e594a22651341db8c9097be48c0f8e537ce4ceb",  # fastfetch 2.72.0
            'b"/bin/sh\\x00", b"sh\\x00\\x00\\x00\\x00\\x00\\x00"',  # git's SHELL_PATH -> PATH lookup
            'b"#!/system/bin/sh"',
            "links.txt",
            '"$TOOLS_OUT/git.zip" "$DEST/assets/exthost-assets/git.zip"',
            '"$ADAPTER/tools/ptyrun/ptyrun.c"',
            '-o "$SHIM_DIR/libptyrun.so"',
        ):
            self.assertIn(needle, prep, f"prepare.sh missing {needle!r}")
        self.assertTrue((adapter / "tools" / "ptyrun" / "ptyrun.c").is_file())
        runtime_java = (adapter / "java" / "com" / "artcraft" / "rscode" / "RuntimeAssets.java").read_text()
        for needle in ("prepareGitRuntime(context);", "exthost-assets/git.zip", "links.txt",
                       "libexec/git-core", "Files.createSymbolicLink(link, target.toPath())"):
            self.assertIn(needle, runtime_java)
        shim = (adapter / "shim" / "termux_shim.c").read_text()
        for needle in ('"libtool_git.so"', '"libtool_rg.so"', '"libtool_fastfetch.so"',
                       "run_in_android_shell", '"/system/bin/sh"'):
            self.assertIn(needle, shim)

    def test_rscode_native_libraries_load_on_android_9(self):
        """Every native library resolves against the API 28 platform (minSdk), or it cannot load."""
        apk = ROOT / "output" / "rscode-0.1.0.apk"
        ndk_root = Path.home() / "Android" / "Sdk" / "ndk"
        ndks = sorted(ndk_root.glob("27.*")) if ndk_root.is_dir() else []
        if not apk.is_file() or not ndks or not shutil.which("nm"):
            self.skipTest("needs a built APK, NDK 27 and nm")
        stubs = ndks[-1] / "toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/aarch64-linux-android/28"

        def exported(paths):
            names = set()
            for path in paths:
                out = subprocess.run(["nm", "-D", "--defined-only", str(path)], capture_output=True, text=True).stdout
                names.update(line.split()[-1].split("@")[0] for line in out.splitlines() if line.strip())
            return names

        import zipfile
        with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(apk) as archive:
            libs = []
            for name in archive.namelist():
                if name.startswith("lib/arm64-v8a/") and name.endswith(".so"):
                    target = Path(tmp) / Path(name).name
                    target.write_bytes(archive.read(name))
                    libs.append(target)
            platform = exported(stubs.glob("*.so"))
            own = exported(libs)
            for lib in libs:
                if lib.name == "libtool_fastfetch.so":
                    continue  # fastfetch's release build needs Android 11 (AImageDecoder)
                out = subprocess.run(["nm", "-D", "--undefined-only", str(lib)], capture_output=True, text=True).stdout
                strong = {line.split()[-1].split("@")[0] for line in out.splitlines()
                          if line.split() and line.split()[0] == "U"}
                missing = sorted(strong - platform - own)
                self.assertEqual(missing, [], f"{lib.name} needs symbols newer than Android 9: {missing[:10]}")

    def test_rscode_gpui_soft_keyboard_and_clipboard(self):
        """GPUI on Android reads the soft keyboard's queue and uses the system clipboard."""
        platform = (ADAPTERS_DIR / "rscode" / "vendor" / "gpui_android" / "src" / "platform.rs").read_text()
        # The activity's input view queues IME text; RSCode's loop drains it (stock
        # android-activity has no wake flag, so it polls, and stops if the queue is missing).
        self.assertNotIn("take_ime_wake_pending", platform)
        self.assertIn('"pollIme"', platform)
        self.assertIn("self.soft_ime_available.set(false);", platform)
        self.assertIn("self.poll_soft_ime();", platform)
        self.assertIn('"\\u{8}" => press_key(&window, "backspace")', platform)
        # Copy and paste go through ClipboardManager instead of being dropped.
        self.assertIn('"getPrimaryClip"', platform)
        self.assertIn('"setPrimaryClip"', platform)
        self.assertNotIn("fn write_to_clipboard(&self, _item: ClipboardItem) {}", platform)
        # A removed window lets go of GPUI (its input handler holds the workbench), or opening a
        # folder in the same window waits for ever on the old window's extension host.
        window = (ADAPTERS_DIR / "rscode" / "vendor" / "gpui_android" / "src" / "window.rs").read_text()
        self.assertIn("impl Drop for AndroidWindow", window)
        self.assertIn("state.input_handler.take()", window)
        self.assertNotIn("rscode-debug", window)
        # ...and the old window's extension host session ends when the window is removed, not
        # only when its workbench is released (which never came on Android).
        prep = (ADAPTERS_DIR / "rscode" / "prepare.sh").read_text()
        self.assertIn("pub(super) end_session: Option<Box<dyn FnOnce()>>", prep)
        self.assertEqual(prep.count("if let Some(end_session) = workbench.lifecycle.end_session.take()"), 2)
        self.assertNotIn("rscode-debug", prep)
        # The removed window's keyboard does not stay up over the next window.
        self.assertIn("self.inner.app.hide_soft_input(false);", window)

    def test_rscode_phone_screens(self):
        """Fixes found on an Android 12 phone: modifiers, menus, scale and the Termux prompt."""
        gpui = ADAPTERS_DIR / "rscode" / "vendor" / "gpui_android" / "src"
        events = (gpui / "events.rs").read_text()
        platform = (gpui / "platform.rs").read_text()
        # Android 12's `input keycombination` (and some IMEs) send Ctrl as a key event only.
        self.assertIn("track_held_modifier(keycode, key_event.action());", events)
        self.assertIn("with_held_modifiers(modifiers_from_meta_state(meta_state))", events)
        self.assertIn("events::clear_held_modifiers();", platform)
        # AMotionEvent_getActionButton is API 33: the button comes from the button state instead.
        self.assertNotIn("motion_event.action_button()", events)
        # Every new atlas texture is written whole once: a new window's first-frame tile uploads
        # otherwise crash Adreno's Vulkan driver in vkCmdCopyBufferToImage (none in 76 with it).
        atlas = (ADAPTERS_DIR / "rscode" / "vendor" / "gpui_renderer_wgpu" / "src" / "wgpu_atlas.rs").read_text()
        self.assertIn('if cfg!(target_os = "android") {\n            let zeros = vec![0u8; byte_size];', atlas)
        self.assertNotIn("debug.rscode.gpu", atlas)
        # A phone's short side stays at least 480 logical pixels wide; tablets keep the density.
        window = (gpui / "window.rs").read_text()
        self.assertIn("const MIN_LOGICAL_WIDTH_DP: f32 = 480.0;", window)
        self.assertIn(".smallest_screen_width_dp()", window)
        # Without Metal's blur the 80% frosted surfaces let the page show through menus.
        prep = (ADAPTERS_DIR / "rscode" / "prepare.sh").read_text()
        self.assertIn('!cfg!(target_os = "android")\\n            && self.setting("workbench.modernUIFrostedGlass") != false', prep)
        # Under 600 logical pixels the default menu bar is the one-button compact menu.
        self.assertIn('"classic" if f32::from(window.viewport_size().width) < 600. => "compact"', prep)
        # The Termux checklist stays closed once the Android shell or a container is chosen.
        java = ADAPTERS_DIR / "rscode" / "java" / "com" / "artcraft" / "rscode"
        broker = (java / "TermuxBroker.java").read_text()
        setup = (java / "TermuxSetup.java").read_text()
        self.assertIn('!env.startsWith("container") && !env.equals("android")', broker)
        self.assertIn("if (inProgress && dialog == null && !broker.termuxChosen())", setup)
        # The built-in fastfetch needs Android 11 (AImageDecoder); older devices get a message.
        shim = (ADAPTERS_DIR / "rscode" / "shim" / "termux_shim.c").read_text()
        self.assertIn("android_get_device_api_level() < 30", shim)
        # Function keys and the numeric keypad reach the keybindings (F5 debugs, F2 renames).
        self.assertIn('F5 => "f5",', events)
        self.assertIn('Numpad7 => "7",', events)
        # A tap on a menu drawn over the editor leaves the caret alone: no soft keyboard for it.
        self.assertIn("handler.character_index_for_point(tap)", platform)
        # The workbench is laid out above the soft keyboard.
        self.assertIn("self.poll_keyboard_inset();", platform)
        self.assertIn("fn visible_size(physical: Size<DevicePixels>, keyboard_inset: i32)", window)
        self.assertIn("public int imeInsetBottom()", prep)
        self.assertIn("android.view.WindowInsets.Type.ime()", prep)
        # Back is Escape while something can be closed, then backgrounds the app (no finish).
        self.assertIn("return handle_back_key(key_event.action(), window);", events)
        self.assertIn("if (!moveTaskToBack(true)) super.onBackPressed();", prep)
        # No on-screen keyboard while a physical one is connected (unless Android is set to).
        self.assertIn("public boolean softKeyboardAllowed()", prep)
        self.assertIn('"show_ime_with_hard_keyboard", 0) == 1;', prep)
        self.assertIn('t = t.replace(show, "if (softKeyboardAllowed()) " + show, 1)', prep)
        # No macOS wording off macOS.
        self.assertIn('windowActions#openRecentPlaceholder"), "Select to open (hold Ctrl-key', prep)
        self.assertIn('{ "\\\\u{2318}Enter" } else { "Ctrl+Enter" }', prep)
        # The extension lists the workspace folders, so each one in shared storage gets a .venv.
        ext = (ADAPTERS_DIR / "rscode" / "extensions" / "android-environment" / "extension.js").read_text()
        self.assertIn("process.env.RSCODE_WORKSPACE_FOLDERS = value;", ext)
        self.assertIn("vscode.workspace.onDidChangeWorkspaceFolders(() => publishWorkspaceFolders(context))", ext)

    @unittest.skipUnless(shutil.which("node") and sys.platform.startswith("linux"), "needs node on Linux")
    def test_rscode_preload_runs_static_binaries_through_proot(self):
        """A static AArch64 binary in app storage (the Python extension's `pet`) runs via proot."""
        import struct
        preload = ADAPTERS_DIR / "rscode" / "shims" / "android-linux-exec.cjs"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib = root / "lib"
            lib.mkdir()
            for name in ("libglibc_ld.so", "libproot_loader.so"):
                (lib / name).write_text("")
            record = root / "record"
            fake_proot = lib / "libproot.so"
            fake_proot.write_text("#!/bin/sh\n{ for a in \"$@\"; do echo \"arg:$a\"; done;"
                                  " echo \"loader:$PROOT_LOADER\"; echo \"tmp:$PROOT_TMP_DIR\";"
                                  " echo \"keep:$KEEP\"; } > \"$RECORD\"\nexit 3\n")
            fake_proot.chmod(0o755)
            app = root / "app"
            app.mkdir()
            # A minimal static AArch64 executable: ELF header and one PT_LOAD, no PT_INTERP.
            header = struct.pack("<4sBBBBB7sHHIQQQIHHHHHH", b"\x7fELF", 2, 1, 1, 0, 0, b"\0" * 7,
                                 2, 183, 1, 0x400078, 64, 0, 0, 64, 56, 1, 0, 0, 0)
            phdr = struct.pack("<IIQQQQQQ", 1, 5, 0, 0x400000, 0x400000, 120, 120, 0x1000)
            pet = app / "pet"
            pet.write_bytes(header + phdr)
            pet.chmod(0o755)
            plain = app / "plain.txt"
            plain.write_text("not an executable")
            script = (
                f"require({json.dumps(str(preload))});\n"
                "const cp = require('child_process');\n"
                f"const r = cp.spawnSync({json.dumps(str(pet))}, ['server', 'a b'], "
                "{ env: Object.assign({}, process.env, { KEEP: 'yes' }) });\n"
                "console.log('status:' + r.status);\n"
                f"const p = cp.spawnSync({json.dumps(str(plain))}, []);\n"
                "console.log('plain:' + (p.error ? p.error.code : p.status));\n"
            )
            env = dict(os.environ, RSCODE_GLIBC_LOADER=str(lib / "libglibc_ld.so"), RSCODE_GLIBC_LIBS="x",
                       RSCODE_NOEXEC_ROOTS=str(app), RSCODE_TERMUX_REQ=str(root / "files" / "coiman-termux"),
                       RECORD=str(record))
            result = subprocess.run(["node", "-e", script], env=env, capture_output=True, text=True, timeout=60)
            self.assertIn("status:3", result.stdout, result.stdout + result.stderr)
            lines = record.read_text().splitlines()
            self.assertEqual(lines[:4], ["arg:--kill-on-exit", f"arg:{pet}", "arg:server", "arg:a b"])
            self.assertIn(f"loader:{lib / 'libproot_loader.so'}", lines)
            self.assertIn(f"tmp:{root / 'files' / 'proot-tmp'}", lines)
            self.assertIn("keep:yes", lines)  # the caller's own environment is kept
            # A file that is not an AArch64 executable is left to the normal spawn.
            self.assertNotIn("plain:3", result.stdout)

    @unittest.skipUnless(shutil.which("cc") and sys.platform.startswith("linux"), "needs a host C compiler")
    def test_rscode_ptyrun_gives_a_tty(self):
        """ptyrun runs a program on a real pty: isatty, the requested size, and its exit status."""
        source = ADAPTERS_DIR / "rscode" / "tools" / "ptyrun" / "ptyrun.c"
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "ptyrun"
            build = subprocess.run(["cc", "-O1", "-o", str(binary), str(source), "-lutil"],
                                   capture_output=True, text=True)
            self.assertEqual(build.returncode, 0, build.stderr)
            result = subprocess.run([str(binary), "--cols", "100", "--rows", "30", "/bin/sh", "-c",
                                     "[ -t 1 ] && echo TTY_YES; stty size; exit 7"],
                                    stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
            self.assertIn("TTY_YES", result.stdout)
            self.assertIn("30 100", result.stdout)
            self.assertEqual(result.returncode, 7)

    def test_rscode_extension_media_bundles_built(self):
        """Webview/notebook media bundles are built (else webviews 404 on media/index.js, katex...)."""
        adapter = ADAPTERS_DIR / "rscode"
        upstream = (adapter / "tools" / "prepare-upstream.sh").read_text()
        self.assertIn("compile_extension_media", upstream)
        for needle in (
            "extensions/markdown-language-features/esbuild.webview.mts|extensions/markdown-language-features/media/index.js",
            "extensions/markdown-language-features/esbuild.notebook.mts",
            "extensions/markdown-language-features/esbuild.markdownEditor.mts",
            "extensions/markdown-math/esbuild.notebook.mts|extensions/markdown-math/notebook-out/katex.min.css",
            "extensions/mermaid-markdown-features/esbuild.webview.mts",
            "extensions/notebook-renderers/esbuild.notebook.mts",
            "extensions/pdf-preview/esbuild.webview.mts",
            "extensions/simple-browser/esbuild.webview.mts",
        ):
            self.assertIn(needle, upstream)
        # The upstream tree is prepared again when the media bundle is missing.
        prep = (adapter / "prepare.sh").read_text()
        self.assertIn("markdown-language-features/media/index.js", prep)
        runtime_java = (adapter / "java" / "com" / "artcraft" / "rscode" / "RuntimeAssets.java").read_text()
        self.assertIn('MARKER = ".artcraft-runtime-ready-2"', runtime_java)
        webview = (adapter / "java" / "com" / "artcraft" / "rscode" / "GpuiWebView.java").read_text()
        self.assertGreaterEqual(webview.count("setBackgroundColor(Color.TRANSPARENT)"), 2)
        self.assertNotIn("setWebContentsDebuggingEnabled(true)", webview)

    def test_rscode_android_main_reentry(self):
        """A second android_main in one process relaunches instead of panicking on USER_DATA."""
        adapter = ADAPTERS_DIR / "rscode"
        prep = (adapter / "prepare.sh").read_text()
        self.assertIn("ANDROID_MAIN_ENTERED.swap(true", prep)
        self.assertIn('"relaunch", "(Landroid/app/Activity;)V"', prep)
        self.assertIn("USER_DATA.set(user_data.clone()).is_err()", prep)
        # The runtime patch must not insert its lines again on every build.
        self.assertIn("extra = new[: -len(old)]", prep)
        runtime_java = (adapter / "java" / "com" / "artcraft" / "rscode" / "RuntimeAssets.java").read_text()
        self.assertIn("public static void relaunch(android.app.Activity activity)", runtime_java)
        self.assertIn("FLAG_ACTIVITY_CLEAR_TASK", runtime_java)

    def test_rscode_android_dialogs_use_custom_message_box(self):
        """Android has no native message box; modal dialogs must use the GPUI custom dialog."""
        prep = (ADAPTERS_DIR / "rscode" / "prepare.sh").read_text()
        self.assertIn("patch('workbench/dialogs.rs'", prep)
        self.assertIn('cfg!(target_os = "android") || self.setting("window.dialogStyle") == "custom"', prep)

    def test_rscode_android_extensions_glibc_runtime(self):
        """Extensions' Linux ARM64 glibc binaries run through the generic glibc loader preload."""
        adapter = ADAPTERS_DIR / "rscode"
        prep = (adapter / "prepare.sh").read_text()
        for needle in (
            "glibc_${GLIBC_VERSION}_aarch64.deb",
            "libglibc_ld.so",
            "RSCODE_GLIBC_LOADER",
            "RSCODE_GLIBC_LIBS",
            "NODE_OPTIONS",
            "ACCESS_NETWORK_STATE",
            "android-linux-exec.cjs",
        ):
            self.assertIn(needle, prep, f"prepare.sh missing {needle!r}")
        for forbidden in (
            "libclaude_cli.so",
            "libclaude_launcher.so",
            "claude-code-${CLAUDE_VERSION}",
            "CLAUDE_VERSION",
            "claude_launcher.c",
            "claudeCode.claudeProcessWrapper",
            "android_patch_extension_package",
            "RSCODE_CLAUDE_WRAPPER",
        ):
            self.assertNotIn(forbidden, prep, f"prepare.sh still has Claude-specific {forbidden!r}")
        self.assertFalse((adapter / "shim" / "claude_launcher.c").exists())
        # resources/app/package.json is "type": "module": a CommonJS preload must be .cjs.
        self.assertFalse((adapter / "shims" / "android-linux-exec.js").exists())
        shim = (adapter / "shims" / "android-linux-exec.cjs").read_text()
        for needle in (
            "RSCODE_GLIBC_LOADER",
            "RSCODE_GLIBC_LIBS",
            "PT_INTERP",
            "ld-linux-",
            "child_process",
            "--library-path",
            "execFile",
            "spawnSync",
        ):
            self.assertIn(needle, shim)
        self.assertNotIn("claude", shim.lower())
        runtime_java = (adapter / "java" / "com" / "artcraft" / "rscode" / "RuntimeAssets.java").read_text()
        for needle in (
            "prepareGlibcRuntime",
            "resolv.conf",
            "libglibc_ld.so",
            "ConnectivityManager",
        ):
            self.assertIn(needle, runtime_java)
        self.assertNotIn("claude", runtime_java.lower())
        self.assertNotIn("prepareClaudeRuntime", runtime_java)

if __name__ == "__main__":
    unittest.main()

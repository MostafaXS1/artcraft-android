#!/usr/bin/env python3
"""Regression tests for hardware-keyboard typing latency and IME composition fixes
across GridCraft, WordCraft, DeckCraft, and PDFCraft."""

import os
from pathlib import Path
import subprocess  # nosec B404 - test harness runs trusted local tools, always with shell=False
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent


class TestTypingLatencyAndImeFixes(unittest.TestCase):
    def test_activity_templates_diff_ime_deltas_and_reset_composing(self):
        for rel in ("templates/android/SafActivity.java", "templates/android/__CLASS__.java"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            # wakeNativeLoop must return directly after ArtCraftIme.wake() instead of injecting
            # synthetic KEYCODE_UNKNOWN key events on every IME delta.
            wake_start = text.index("private void wakeNativeLoop()")
            wake_body = text[wake_start : wake_start + 350]
            self.assertIn("com.artcraft.ime.ArtCraftIme.wake();\n            return;", wake_body, rel)

            # ObservableEditable.replace must diff by Unicode code-point boundaries and coalesce wakes.
            self.assertIn("Character.codePointAt(oldSeq, prefix)", text, rel)
            self.assertIn("Character.codePointCount(oldSeq, prefix, oldLen)", text, rel)
            self.assertIn("enqueueImeDelta(deleteCodePoints, inserted);", text, rel)

            # Cursor navigation / composition interruption must clear the shadow buffer and restart
            # input synchronously on the UI thread without hiding or flashing the soft keyboard,
            # and without gating restartInput on hasEditableContent() (prevents Samsung Keyboard
            # duplicate-word races on physical keyboard navigation/editing keys and screen taps).
            self.assertIn("public void imeResetComposing()", text, rel)
            self.assertIn("private void resetImeComposingSync()", text, rel)
            self.assertIn("public boolean dispatchKeyEvent(KeyEvent event)", text, rel)
            self.assertIn("if (isImeResetKey(event) && !isFromSoftKeyboard(event))", text, rel)
            self.assertIn("if (action == MotionEvent.ACTION_DOWN) {\n            resetImeComposingSync();", text, rel)
            self.assertNotIn("inputView.hasEditableContent()", text, rel)
            self.assertIn("BaseInputConnection.removeComposingSpans(editable);", text, rel)
            self.assertIn("imm.restartInput(inputView);", text, rel)

            # Backspace must queue directly, not via a mirror-Editable diff: the mirror only
            # holds IME-typed text since the last reset, so document backspaces vanished.
            self.assertIn("public boolean deleteSurroundingText(int beforeLength, int afterLength)", text, rel)
            self.assertIn("onImeDelete(beforeLength);", text, rel)
            self.assertIn("public void onImeDelete(int count)", text, rel)
            self.assertNotIn("case KeyEvent.KEYCODE_DEL:", text, rel)

            # Hardware keyboards should disable predictive-text suggestions while keeping TYPE_CLASS_TEXT
            # so non-Latin / CJK / Hangul hardware IMEs still work.
            self.assertIn("InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS", text, rel)
            self.assertIn("isHardwareKeyboardActive()", text, rel)
            self.assertIn("if (!implicit || !wasVisible)", text, rel)

    def test_solidcraft_ime_is_wake_driven_without_repaint_poll(self):
        # SolidCraft's adapter Activity must match the shared templates:
        # wakeNativeLoop returns right after ArtCraftIme.wake() (synthetic
        # KEYCODE_UNKNOWN only as fallback), and prepare.sh must not inject
        # the old 16ms repaint-after poll into its vendored egui-winit (that
        # forced a continuous 60fps loop while IME was allowed). The
        # per-frame queue drain stays: wake-driven frames run it per commit.
        activity = (ROOT / "adapters" / "solidcraft" / "java" / "com" / "artcraft" / "solidcraft" / "SolidCraftActivity.java").read_text(encoding="utf-8")
        wake_start = activity.index("private void wakeNativeLoop()")
        wake_body = activity[wake_start : wake_start + 350]
        self.assertIn("com.artcraft.ime.ArtCraftIme.wake();\n            return;", wake_body)

        prepare = (ROOT / "adapters" / "solidcraft" / "prepare.sh").read_text(encoding="utf-8")
        self.assertNotIn("request_repaint_after(std::time::Duration::from_millis(16))", prepare)
        self.assertIn("poll_all_ime_events()", prepare)

    def test_android_activity_caches_key_character_map_and_tracks_ime_wake(self):
        sdk_rs = (ROOT / "vendor" / "android-activity" / "src" / "input" / "sdk.rs").read_text(encoding="utf-8")
        self.assertIn("inner: Arc<KeyCharacterMapInner>", sdk_rs)
        self.assertIn("cache: Mutex<HashMap<(jint, jint), KeyMapChar>>", sdk_rs)
        self.assertNotIn("env.new_global_ref(&self.key_map)", sdk_rs)

        lib_rs = (ROOT / "vendor" / "android-activity" / "src" / "lib.rs").read_text(encoding="utf-8")
        self.assertIn("pub fn take_ime_wake_pending() -> bool", lib_rs)
        self.assertIn("pub fn reset_ime_composing(&self)", lib_rs)
        self.assertIn("pub fn reset_ime_composing_if_dirty(&self)", lib_rs)

        native_rs = (
            ROOT / "vendor" / "android-activity" / "src" / "native_activity" / "mod.rs"
        ).read_text(encoding="utf-8")
        self.assertIn("IME_MAY_HAVE_CONTENT.store(true", native_rs)
        self.assertIn("crate::mark_ime_wake_pending();", native_rs)
        self.assertIn('jni::jni_str!("imeResetComposing")', native_rs)
        self.assertIn("guard.clear();", native_rs)

        game_rs = (
            ROOT / "vendor" / "android-activity" / "src" / "game_activity" / "mod.rs"
        ).read_text(encoding="utf-8")
        self.assertIn("pub fn reset_ime_composing(&self)", game_rs)
        self.assertIn("pub fn reset_ime_composing_if_dirty(&self)", game_rs)
        self.assertIn("guard.clear();", game_rs)

    def test_winit_eliminates_double_redraw_and_resets_stale_ime(self):
        winit_rs = (
            ROOT / "vendor" / "winit" / "src" / "platform_impl" / "android" / "mod.rs"
        ).read_text(encoding="utf-8")
        self.assertIn("android_activity::take_ime_wake_pending()", winit_rs)
        self.assertIn("if !ime_wake && !redraw_requested && !has_user_events && !self.pending_redraw", winit_rs)
        self.assertIn("android_app.reset_ime_composing_if_dirty();", winit_rs)
        self.assertIn("self.app.reset_ime_composing();", winit_rs)
        # reset_ime_with_request must no longer toggle set_ime_allowed(false)/(true)
        reset_idx = winit_rs.index("pub fn reset_ime_with_request(")
        reset_body = winit_rs[reset_idx : reset_idx + 220]
        self.assertNotIn("self.set_ime_allowed(false);", reset_body)

    def test_egui_winit_removes_60fps_ime_spin_and_caches_jni(self):
        ew_lib = (ROOT / "vendor" / "egui-winit" / "src" / "lib.rs").read_text(encoding="utf-8")
        take_start = ew_lib.index("pub fn take_egui_input(")
        take_body = ew_lib[take_start : take_start + 3500]
        self.assertNotIn("request_repaint_after(std::time::Duration::from_millis(16))", take_body)
        self.assertIn("crate::ime::android::reset_composing();", ew_lib)
        self.assertIn("crate::safe_area::invalidate_cache();", ew_lib)
        self.assertIn("crate::system_theme::invalidate_cache();", ew_lib)

        ime_rs = (ROOT / "vendor" / "egui-winit" / "src" / "ime.rs").read_text(encoding="utf-8")
        self.assertIn("pub fn reset_composing()", ime_rs)
        self.assertIn('jni_str!("imeResetComposing")', ime_rs)

        safe_rs = (ROOT / "vendor" / "egui-winit" / "src" / "safe_area.rs").read_text(encoding="utf-8")
        self.assertIn("INSET_CACHE", safe_rs)
        self.assertIn("pub fn invalidate_cache()", safe_rs)

        theme_rs = (ROOT / "vendor" / "egui-winit" / "src" / "system_theme.rs").read_text(encoding="utf-8")
        self.assertIn("THEME_CACHE", theme_rs)
        self.assertIn("pub fn invalidate_cache()", theme_rs)

    def test_launcher_and_shared_templates_avoid_per_frame_stalls(self):
        sys_fonts = (ROOT / "templates" / "android" / "system_fonts.rs").read_text(encoding="utf-8")
        self.assertIn("UNAVAILABLE_SCRIPTS", sys_fonts)
        self.assertIn("pub fn ensure_interact_cursor(", sys_fonts)
        self.assertIn("fn refresh_font_links_async()", sys_fonts)

        saf_bridge = (ROOT / "templates" / "android" / "saf_bridge.rs").read_text(encoding="utf-8")
        self.assertIn("if entries.is_empty()", saf_bridge)
        self.assertIn("STAMP_CHECK_INTERVAL", saf_bridge)

        gen = (ROOT / "lib" / "launcher_generator.py").read_text(encoding="utf-8")
        self.assertIn("static LAST_WRITTEN", gen)
        self.assertIn("persist_last_input", gen)
        self.assertIn("typing_active", gen)
        self.assertIn("WordCraft manages its own on-demand font stack", gen)
        self.assertIn("static INTENT_READY", gen)
        self.assertIn("state.pending_rfd.load(Ordering::Acquire) > 0", gen)
        self.assertIn("state.pending_opens.load(Ordering::Acquire) > 0", gen)

    def test_wordcraft_v020_full_android_integration_and_snappy_typing(self):
        # WordCraft is unpinned in catalog.sh so stable tracks official v0.20.2+.
        catalog = (ROOT / "lib" / "catalog.sh").read_text(encoding="utf-8")
        self.assertNotIn('BUILD_SOURCE="v0.19.1"', catalog)

        # Launcher wires full craft::ui embed lifecycle, SAF Host::files, clipboard, printing,
        # settings + legacy ui.json migration, user fonts, native frame (no desktop captions),
        # no duplicate Ctrl+V paste, and 1-frame swapchain latency.
        gen = (ROOT / "lib" / "launcher_generator.py").read_text(encoding="utf-8")
        self.assertIn("wordcraft_v20 = app == \"wordcraft\"", gen)
        self.assertIn("craft::ui::shell::embed::install(", gen)
        self.assertIn("craft::ui::shell::embed::before_input(ctx, |out| self.inner.frame_input(out))", gen)
        self.assertIn("craft::ui::shell::embed::logic(ctx, || self.inner.close_decision())", gen)
        self.assertIn("craft::ui::shell::embed::before_ui(ui.ctx(), frame)", gen)
        self.assertIn("impl craft::host::Files for WordCraftAndroidFiles", gen)
        self.assertIn("impl craft::platform::clipboard::ClipboardBackend for WordCraftAndroidClipboard", gen)
        self.assertIn("impl craft::print::spool::SpoolBackend for WordCraftPrintBackend", gen)
        self.assertIn("legacy_ui_json_slots", gen)
        self.assertIn("load_wordcraft_user_fonts_with_ctx(android_app, Some(&cc.egui_ctx));", gen)
        self.assertIn("craft::font_manager::Catalog::global()", gen)
        self.assertIn("catalog.set_app_dirs(all_dirs);", gen)
        self.assertIn('"font-manager"', gen)
        self.assertIn("craft::ui::shell::Frame::Native", gen)
        self.assertIn("desired_maximum_frame_latency = Some(1);", gen)
        self.assertIn("(!modifiers.command && !modifiers.ctrl) || modifiers.shift || modifiers.alt", gen)

        # Upstream patches cover scroll speed, caret animation default, high-DPI sync page render,
        # Linux display server / Browse in WordCraft hiding, Options folder picker Browse button,
        # and Catalog::global() font rescanning when fonts change.
        patches = (ROOT / "lib" / "upstream_patches.py").read_text(encoding="utf-8")
        self.assertIn('target_os = "android", target_arch = "wasm32"', patches)
        self.assertIn('caret_animation: !cfg!(target_os = "android")', patches)
        self.assertIn('const SYNC_PIXELS: f32 = if cfg!(target_os = "android") { 2.0e6 }', patches)
        self.assertIn("AfterPick::FolderOption", patches)
        self.assertIn("map.insert(key.to_string(), json!(path));", patches)
        self.assertIn("crates/ui-egui/src/app/fonts.rs", patches)
        self.assertIn("craft::font_manager::Catalog::global()", patches)

        # About dialog supports v0.20 credits.rs + app/frame.rs first-run open.
        about = (ROOT / "lib" / "about_dialog.sh").read_text(encoding="utf-8")
        self.assertIn('credits.rs', about)
        self.assertIn('crate::dialogs::open(self, "about"', about)

        # Topbar modifiers support v0.20 tab-row overlay + options.rs.
        topbar = (ROOT / "lib" / "topbar_modifiers.sh").read_text(encoding="utf-8")
        self.assertIn("artcraft_tab_row(", topbar)
        self.assertIn("render_topbar_modifiers_for(ui,", topbar)
        self.assertIn('RowSpec::new("general.topbarButtons"', topbar)

    def test_officecraft_suite_fixes_and_egui_winit_variant_parity(self):
        # egui-winit-0.36 and egui-winit-0.34 must match egui-winit: no 60 FPS idle spin,
        # cached JNI handles, and reset_composing() on Android.
        for variant in ("egui-winit-0.36", "egui-winit-0.34"):
            lib_rs = (ROOT / "vendor" / variant / "src" / "lib.rs").read_text(encoding="utf-8")
            self.assertNotIn(
                "if self.allow_ime {\n                self.egui_ctx.request_repaint_after(std::time::Duration::from_millis(16));",
                lib_rs,
                variant,
            )
            ime_rs = (ROOT / "vendor" / variant / "src" / "ime.rs").read_text(encoding="utf-8")
            self.assertIn("pub fn reset_composing()", ime_rs, variant)
            safe_rs = (ROOT / "vendor" / variant / "src" / "safe_area.rs").read_text(encoding="utf-8")
            self.assertIn("INSET_CACHE", safe_rs, variant)
        lib_036 = (ROOT / "vendor" / "egui-winit-0.36" / "src" / "lib.rs").read_text(encoding="utf-8")
        self.assertIn("crate::ime::android::reset_composing();", lib_036)
        theme_036 = (ROOT / "vendor" / "egui-winit-0.36" / "src" / "system_theme.rs").read_text(encoding="utf-8")
        self.assertIn("THEME_CACHE", theme_036)

        # Launcher keeps recovery/lock stores on internal ext4/f2fs storage (never Android FUSE)
        # and wires craft-ui runtime hooks for DeckCraft v0.20+ and GridCraft v0.20+.
        gen = (ROOT / "lib" / "launcher_generator.py").read_text(encoding="utf-8")
        self.assertIn('std::env::set_var("XDG_STATE_HOME", &state_dir);', gen)
        self.assertIn(".internal_data_path()\n        .map(|d| d.join(\"recovery\"))", gen)
        self.assertIn("has_craft_framework", gen)
        self.assertIn("deckcraft_ui_egui::framework::install_headless(&cc.egui_ctx);", gen)
        self.assertIn("deckcraft_ui_egui::install_ime_pass_hooks(&cc.egui_ctx);", gen)
        self.assertIn("gridcraft_ui_egui::framework::install_headless(&cc.egui_ctx);", gen)
        # GridCraft's installed-font catalog never starts (upstream #974): start the scan the
        # app's own entry point starts, so system files and /storage/emulated/0/Fonts are found.
        self.assertIn("gridcraft_ui_egui::fonts::start_scan();", gen)
        self.assertIn("inner.session.recovery_dir = Some(internal.join(", gen)

        # DeckCraft Presenter View embedded click-through & contrast fixes + GridCraft Android font dirs.
        patches = (ROOT / "lib" / "upstream_patches.py").read_text(encoding="utf-8")
        self.assertIn("ctx.layer_id_at(p).is_some_and(|l| l.order != egui::Order::Background)", patches)
        self.assertIn("crates/ui-egui/src/show/presenter.rs (high-contrast A-/A+ notes buttons)", patches)
        self.assertIn('dirs.push(cfg.join("gridcraft/fonts"));', patches)

        # PdfCraft v0.23+ HostedAbout disclaimer + WordCraft/DeckCraft v0.20 fullscreen toggle.
        about = (ROOT / "lib" / "about_dialog.sh").read_text(encoding="utf-8")
        self.assertIn("app.open_about(craft::ui::patterns::form_dialogs::AboutTab::default());", about)
        fullscreen = (ROOT / "lib" / "fullscreen_toggle.sh").read_text(encoding="utf-8")
        self.assertIn('RowSpec::new("general.fullscreen", "", RowKind::CustomRows)', fullscreen)
        self.assertIn('elif app == "deckcraft":', fullscreen)

    def test_wordcraft_dynamic_paragraph_spacing_menu_patch(self):
        # Verify upstream_patches.py dynamically switches Add/Remove Space Before/After
        # labels, marks the active line spacing, aligns engine multi-paragraph toggle
        # logic, and invalidates ribbon_slot_version when paragraph spacing changes.
        with tempfile.TemporaryDirectory() as td:
            src = Path(td)
            (src / "crates/engine/src/cmd/para").mkdir(parents=True)
            (src / "crates/ui-egui/src/ribbon").mkdir(parents=True)

            (src / "crates/engine/src/cmd/para/format.rs").write_text(
                "pub fn fmt(s: &mut Session, f: &dyn Fn(&mut ParaProps)) -> CmdResult {\n"
                "    let story = s.sel.focus.story;\n"
                "    for path in crate::cmd::selected_paths(s) {\n"
                "        let para = s.doc.para_mut(story, &path)?;\n"
                "        f(&mut para.props);\n"
                "        para.touch();\n"
                "    }\n"
                "    sel_result(s)\n"
                "}\n",
                encoding="utf-8",
            )
            (src / "crates/engine/src/cmd/para.rs").write_text(
                "use format::{align, asian_typography, cur, direction, line_spacing, ls, set_align, set_props, tog};\n"
                "pub use format::{cur as selection_para, fmt, indent, outdent};\n"
                '        CommandSpec::new("para.addSpaceBefore", "Add Space Before Paragraph", "Home \u203a Paragraph \u203a Line Spacing", |s, _| {\n'
                "            let rp = cur(s);\n"
                "            let has = rp.space_before > 0.0;\n"
                "            fmt(s, &|p| {\n"
                "                p.space_before = Some(if has { 0.0 } else { 12.0 });\n"
                "                if rp.before_auto {\n"
                "                    p.space_before_auto = Some(false);\n"
                "                }\n"
                "            })\n"
                "        })\n"
                '        .key("Mod+0"),\n'
                '        CommandSpec::new("para.removeSpaceAfter", "Remove Space After Paragraph", "Home \u203a Paragraph \u203a Line Spacing", |s, _| {\n'
                "            let rp = cur(s);\n"
                "            let has = rp.space_after > 0.0;\n"
                "            fmt(s, &|p| {\n"
                "                p.space_after = Some(if has { 0.0 } else { 8.0 });\n"
                "                if rp.after_auto {\n"
                "                    p.space_after_auto = Some(false);\n"
                "                }\n"
                "            })\n"
                "        }),\n",
                encoding="utf-8",
            )
            (src / "crates/ui-egui/src/ribbon/home.rs").write_text(
                "pub(super) fn home(row: &mut RibbonRow<'_>, app: &mut WordApp) {\n"
                '                    menu_button(ui, face, tl!("Line and Paragraph Spacing").to_string(), Some("para.lineSpacing"), |ui, _| {\n'
                "                        for v in [1.0, 1.15, 1.5, 2.0, 2.5, 3.0] {\n"
                '                            MenuItem::command(CommandRef::with_params("para.lineSpacing", json!({"value": v}))).label(format!("{v}")).show(ui);\n'
                "                        }\n"
                "                        Divider::horizontal().show(ui);\n"
                "                        for (label, id) in [\n"
                '                            ("Add Space Before Paragraph", "para.addSpaceBefore"),\n'
                '                            ("Remove Space After Paragraph", "para.removeSpaceAfter"),\n'
                '                            ("Line Spacing Options\u2026", "para.dialog"),\n'
                "                        ] {\n"
                "                            MenuItem::command(CommandRef::new(id)).label(tl!(label).to_string()).show(ui);\n"
                "                        }\n"
                "                    });\n"
                "}\n",
                encoding="utf-8",
            )
            (src / "crates/ui-egui/src/chrome.rs").write_text(
                "            if let Some(p) = self.session.doc.para_at(&self.session.sel.focus) {\n"
                "                p.props.align.hash(&mut h);\n"
                "                p.props.bidi.hash(&mut h);\n"
                "                p.props.numbering.is_some().hash(&mut h);\n"
                "                if let Some(n) = &p.props.numbering {\n"
                "                    (n.num, n.level).hash(&mut h);\n"
                "                }\n"
                "            }\n"
                "/// Hashes a cached `format::state` JSON value without allocating.\n"
                "fn hash_json_value() {}\n",
                encoding="utf-8",
            )

            env = dict(os.environ, PYTHONUTF8="1")
            res = subprocess.run(
                [sys.executable, str(ROOT / "lib" / "upstream_patches.py"), str(src), "wordcraft", "WordCraft"],
                capture_output=True,
                text=True,
                env=env,
                check=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertIn("dynamic Add/Remove Space Before/After menu labels", res.stdout)

            home_rs = (src / "crates/ui-egui/src/ribbon/home.rs").read_text(encoding="utf-8")
            self.assertIn('"Remove Space Before Paragraph"', home_rs)
            self.assertIn('"Add Space After Paragraph"', home_rs)
            self.assertIn(".check(checked)", home_rs)
            self.assertIn("line_spacing_menu(ui, app, rp.as_ref());", home_rs)

            para_rs = (src / "crates/engine/src/cmd/para.rs").read_text(encoding="utf-8")
            self.assertIn("toggle_space_before(s)", para_rs)
            self.assertIn("toggle_space_after(s)", para_rs)
            self.assertIn("selection_has_space_before", para_rs)

            format_rs = (src / "crates/engine/src/cmd/para/format.rs").read_text(encoding="utf-8")
            self.assertIn("pub fn selection_has_space_before", format_rs)
            self.assertIn("pub fn selection_has_space_after", format_rs)

            chrome_rs = (src / "crates/ui-egui/src/chrome.rs").read_text(encoding="utf-8")
            self.assertIn("p.props.space_before.map(f32::to_bits).hash(&mut h);", chrome_rs)
            self.assertIn("fn line_spacing_bits(", chrome_rs)

            # Second run must be a clean idempotent no-op.
            res2 = subprocess.run(
                [sys.executable, str(ROOT / "lib" / "upstream_patches.py"), str(src), "wordcraft", "WordCraft"],
                capture_output=True,
                text=True,
                env=env,
                check=True, shell=False)  # nosec B603 -- trusted local tool, argv list, no shell
            self.assertEqual(res2.stdout.strip(), "")

    def test_soft_keyboard_paste_reaches_editors(self):
        # A soft keyboard's clipboard paste / long-press Paste and a multi-line IME commit
        # must reach the editor the same way Ctrl+V does (issue #279).
        for rel in ("templates/android/SafActivity.java", "templates/android/__CLASS__.java"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            # Paste through the input connection's context menu reads the clipboard and
            # commits it through the mirror; BaseInputConnection has no TextView target here.
            self.assertIn("public boolean performContextMenuAction(int id)", text, rel)
            self.assertIn("if (id == android.R.id.paste)", text, rel)
            self.assertIn("commitText(text, 1);", text, rel)
            # The mirror holds longer text before resetting, and a reset clears it whole
            # instead of deleting its middle (which desynced later IME deltas from the doc).
            self.assertIn("MIRROR_MAX_CHARS = 64 * 1024", text, rel)
            self.assertIn("MIRROR_KEEP_CHARS = 4096", text, rel)
            self.assertNotIn("length() > 2000", text, rel)
            self.assertIn("BaseInputConnection.getComposingSpanStart(this) >= 0", text, rel)
            self.assertIn("super.clear();", text, rel)
            # Only textual clips are pasted; the app's own image copy writes a URI clip,
            # and URI-list clips must not paste or open their URI string.
            self.assertIn('mime.startsWith("text/")', text, rel)
            self.assertIn('!mime.equals("text/uri-list")', text, rel)
            # An item with no text that is a URI (a file/image clip) is never coerced to its
            # URI string; an item that also carries text is text.
            self.assertIn("ClipData.Item item = clip.getItemAt(0);", text, rel)
            self.assertIn("CharSequence text = item.getText();", text, rel)
            self.assertIn("if (text == null && item.getUri() == null) {", text, rel)
            # Some clips carry text with no text/* entry in their description: still paste it.
            self.assertIn("clip.getItemAt(0).getText() != null", text, rel)

        for rel in (
            "vendor/egui-winit/src/lib.rs",
            "vendor/egui-winit-0.36/src/lib.rs",
            "vendor/egui-winit-0.34/src/lib.rs",
        ):
            winit = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("else if ev.chars().any(char::is_control)", winit, rel)
            self.assertIn("self.egui_input.events.push(egui::Event::Paste(text));", winit, rel)
            self.assertIn('ev.replace("\\r\\n", "\\n")', winit, rel)
            self.assertIn("replace('\\r', \"\\n\")", winit, rel)

    def test_clipboard_readers_never_paste_a_uri_item_as_text(self):
        # Copying an image in PhotoCraft puts a content:// URI clip on the clipboard. Every
        # ClipboardManager reader fell back to coerceToText, which turns such an item into its
        # URI string: Paste typed "content://..." into the document. A URI item without text
        # now reads as no text; an item that also carries text is text (getText is tried
        # first, and the URI check only guards the coerceToText fallback).
        gen = (ROOT / "lib" / "launcher_generator.py").read_text(encoding="utf-8")
        get = gen.split("fn android_clipboard_get(app: &AndroidApp) -> String {", 1)[1].split("\n}\n", 1)[0]
        rust_readers = [(get, "lib/launcher_generator.py android_clipboard_get")]
        for rel in (
            "adapters/photocraft/src/lib.rs",
            "adapters/vectorcraft/src/lib.rs",
            "adapters/solidcraft/src/lib.rs",
        ):
            text = (ROOT / rel).read_text(encoding="utf-8")
            start = text.index('jni_str!("coerceToText")')
            rust_readers.append((text[max(0, start - 1600):start + 200], rel))
        for rel in (
            "vendor/arboard/src/platform/android.rs",
            "vendor/egui-winit/src/clipboard.rs",
            "vendor/egui-winit-0.36/src/clipboard.rs",
            "vendor/egui-winit-0.34/src/clipboard.rs",
        ):
            text = (ROOT / rel).read_text(encoding="utf-8")
            start = text.index('jni_str!("coerceToText")')
            rust_readers.append((text[max(0, start - 1600):start + 200], rel))
        for body, rel in rust_readers:
            self.assertLess(body.index('jni_str!("getText")'), body.index('jni_str!("getUri")'), rel)
            self.assertLess(body.index('jni_str!("getUri")'), body.index('jni_str!("coerceToText")'), rel)
            guard = body[body.index("if !uri.is_null()"):].split("}", 1)[0]
            self.assertIn("return Ok(None);" if "vendor/" in rel else "return Ok(String::new());", guard, rel)
        # The Java clipboard readers follow the same rule.
        for rel in (
            "adapters/notecraft/java/com/artcraft/notecraft/NoteCraftActivity.java",
            "adapters/rscode/prepare.sh",
        ):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertLess(text.index("item.getText()"), text.index("item.getUri() == null"), rel)
            self.assertLess(text.index("item.getUri() == null"), text.index("item.coerceToText"), rel)


if __name__ == "__main__":
    unittest.main()

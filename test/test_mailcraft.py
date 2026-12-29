#!/usr/bin/env python3
"""Regression tests for the MailCraft Android port (catalog, associations, adapter, prepare.sh)."""

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess  # nosec B404 - test harness runs trusted local tools, always with shell=False
import tempfile
import tomllib
import unittest

ROOT = Path(__file__).resolve().parent.parent
ADAPTER = ROOT / "adapters" / "mailcraft"
PREPARE = ADAPTER / "prepare.sh"
CATALOG_SH = ROOT / "lib" / "catalog.sh"
TOOLCHAIN_SH = ROOT / "lib" / "toolchain.sh"


def load_file_associations():
    spec = importlib.util.spec_from_file_location("file_associations", ROOT / "lib" / "file_associations.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(shutil.which("bash"), "bash is required")
class TestMailcraftCatalog(unittest.TestCase):
    def test_catalog_resolution(self):
        cmd = (
            f'source "{CATALOG_SH}" && resolve_app_catalog mailcraft && '
            'echo "$TITLE|$REPO|$APP_ORIGIN|$SRC|${APP_ANDROID_DIR:-}"'
        )
        res = subprocess.run([shutil.which("bash"), "-c", cmd], capture_output=True, text=True, shell=False)  # nosec B603
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(
            res.stdout.strip(),
            "MailCraft|https://github.com/UCSLabs/mailcraft.git|https://github.com/UCSLabs/mailcraft|source/mailcraft|mailcraft-android-rs",
        )

    def test_needs_saf_includes_mailcraft(self):
        cmd = f'source "{TOOLCHAIN_SH}" && needs_saf mailcraft && echo yes'
        res = subprocess.run([shutil.which("bash"), "-c", cmd], capture_output=True, text=True, shell=False)  # nosec B603
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip(), "yes")


class TestMailcraftAssociations(unittest.TestCase):
    def test_ext_mime_and_associations(self):
        fa = load_file_associations()
        self.assertEqual(fa.ASSOCIATIONS["mailcraft"], ["eml", "mbox", "ics", "vcf"])
        self.assertIn("application/mbox", fa.EXT_MIME["mbox"])
        self.assertIn("text/vcard", fa.EXT_MIME["vcf"])
        self.assertIn("message/rfc822", fa.EXT_MIME["eml"])
        self.assertIn("text/calendar", fa.EXT_MIME["ics"])

    def test_intent_filters_cover_mail_types_and_extensions(self):
        fa = load_file_associations()
        toml_value = fa.intent_filter_toml("mailcraft")
        for mime in ("message/rfc822", "application/mbox", "text/calendar", "text/vcard"):
            self.assertIn(f'mime_type = "{mime}"', toml_value)
        self.assertIn("android.intent.action.VIEW", toml_value)
        self.assertIn("android.intent.action.SEND_MULTIPLE", toml_value)
        for ext in ("eml", "mbox", "ics", "vcf"):
            self.assertIn('path_pattern = "' + fa._path_pattern(ext) + '"', toml_value)


class TestMailcraftAdapter(unittest.TestCase):
    def test_manifest_metadata(self):
        with open(ADAPTER / "Cargo.toml", "rb") as handle:
            data = tomllib.load(handle)
        meta = data["package"]["metadata"]["android"]
        self.assertEqual(meta["package"], "com.artcraft.mailcraft")
        self.assertEqual(meta["apk_name"], "mailcraft")
        self.assertEqual(meta["sdk"]["min_sdk_version"], 28)
        self.assertEqual(meta["sdk"]["target_sdk_version"], 35)
        permissions = {p["name"] for p in meta["uses_permission"]}
        self.assertTrue(
            {
                "android.permission.INTERNET",
                "android.permission.ACCESS_NETWORK_STATE",
                "android.permission.MANAGE_EXTERNAL_STORAGE",
            }
            <= permissions
        )
        self.assertEqual(meta["application"]["label"], "MailCraft")
        activity = meta["application"]["activity"][0]
        self.assertEqual(activity["name"], ".MailCraftActivity")
        self.assertEqual(activity["launch_mode"], "singleTask")
        self.assertEqual(activity["orientation"], "sensorLandscape")

    def test_shell_wires_saf_ime_and_storage(self):
        lib_rs = (ADAPTER / "src" / "lib.rs").read_text(encoding="utf-8")
        for marker in (
            "ARTCRAFT_MAILCRAFT_ANDROID_SHELL_V1",
            "ARTCRAFT_MAILCRAFT_SAF_BRIDGE_V1",
            "rfd::artcraft_saf::install(",
            "rfd::artcraft_saf::install_blocking(",
            "egui_winit::android_activity::set_activity(",
            "system_fonts::install_font_env(",
            "XDG_CONFIG_HOME",
            "XDG_CACHE_HOME",
            "mailcraft::android_main(",
        ):
            self.assertIn(marker, lib_rs)
        entry = (ADAPTER / "src" / "android_entry.rs").read_text(encoding="utf-8")
        self.assertIn("services.update_start = Default::default();", entry)
        self.assertIn("renderer: eframe::Renderer::Wgpu", entry)

    def test_prepare_sh_pins_fork_and_copies_shared_modules(self):
        text = PREPARE.read_text(encoding="utf-8")
        self.assertIn("6d518fc799681571963842f95b55a6b68431b15a", text)
        self.assertIn("IMEOutput::new(", text)
        self.assertIn("saf_bridge.rs", text)
        self.assertIn("system_fonts.rs", text)
        self.assertIn("file_associations.patch_cargo_toml", text)

    def _write_fixture(self, root: Path) -> None:
        (root / "apps" / "mailcraft" / "src").mkdir(parents=True)
        (root / "crates" / "ui-egui" / "src" / "compose").mkdir(parents=True)
        (root / "assets" / "app-icon").mkdir(parents=True)
        (root / "Cargo.toml").write_text(
            "[workspace]\nmembers = [\"apps/mailcraft\"]\n\n"
            "[workspace.dependencies]\n"
            "egui = \"0.37\"\neframe = \"0.37\"\n"
            "winit = { git = \"https://github.com/UCSLabs/winit\", rev = \"abc\" }\n\n"
            "[patch.crates-io]\n"
            "winit = { git = \"https://github.com/UCSLabs/winit\", rev = \"abc\" }\n"
            "egui = \"0.37\"\n"
            "wgpu = { git = \"https://github.com/UCSLabs/wgpu\", rev = \"def\" }\n",
            encoding="utf-8",
        )
        (root / "apps" / "mailcraft" / "Cargo.toml").write_text(
            "[package]\nname = \"mailcraft\"\nversion = \"0.19.0\"\nedition = \"2024\"\n\n"
            "[dependencies]\neframe = { version = \"0.37\", default-features = false, "
            "features = [\"default_fonts\", \"accesskit\", \"wayland\", \"x11\", \"wgpu\"] }\n"
            "egui = { workspace = true }\n",
            encoding="utf-8",
        )
        (root / "apps" / "mailcraft" / "src" / "main.rs").write_text(
            "struct App;\n"
            "impl App {\n"
            "    fn logic(&mut self, ctx: &egui::Context) {\n"
            "        self.0.logic(ctx);\n"
            "    }\n"
            "    fn raw_input_hook(&mut self, ctx: &egui::Context, raw: &mut egui::RawInput) {\n"
            "        self.0.raw_input_hook(raw);\n"
            "    }\n"
            "    fn ui(&mut self, ui: &mut egui::Ui, frame: &mut eframe::Frame) {\n"
            "        self.0.ui(ui);\n"
            "    }\n"
            "}\n"
            "fn main() { println!(\"desktop\"); }\n",
            encoding="utf-8",
        )
        (root / "crates" / "ui-egui" / "src" / "compose" / "editor.rs").write_text(
            "fn f(ui: &egui::Ui, o: &mut egui::Output, rect: egui::Rect, caret: egui::Rect, to_global: egui::emath::TSTransform, came_back: bool) {\n"
            "            o.ime = Some(egui::output::IMEOutput {\n"
            "                purpose: egui::IMEPurpose::Normal,\n"
            "                rect: to_global * rect,\n"
            "                cursor_rect: to_global * caret,\n"
            "                should_interrupt_composition: came_back,\n"
            "            });\n}\n",
            encoding="utf-8",
        )
        # 1x1 transparent PNG so app_icons.py can find artwork for the app.
        png = bytes.fromhex(
            "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
            "0000000d49444154789c6360000002000100e221bc330000000049454e44ae426082"
        )
        (root / "assets" / "app-icon" / "mailcraft-1024.png").write_bytes(png)

    def test_prepare_sh_on_fresh_fixture_is_idempotent(self):
        with tempfile.TemporaryDirectory(prefix="mailcraft-prepare-") as tmp:
            fixture = Path(tmp)
            self._write_fixture(fixture)
            for run in (1, 2):
                res = subprocess.run(
                    [shutil.which("bash"), str(PREPARE), "mailcraft", "MailCraft", str(fixture)],
                    capture_output=True,
                    text=True,
                    shell=False,
                    env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
                )  # nosec B603
                self.assertEqual(res.returncode, 0, f"prepare.sh run {run} failed:\n{res.stdout}\n{res.stderr}")

            dest = fixture / "apps" / "mailcraft-android-rs"
            self.assertTrue((dest / ".artcraft-android-builder-generated").is_file())
            self.assertFalse((dest / "src" / "android_entry.rs").exists())
            self.assertTrue((dest / "src" / "saf.rs").is_file())
            self.assertTrue((dest / "src" / "system_fonts.rs").is_file())
            saf_rs = (dest / "src" / "saf.rs").read_text(encoding="utf-8")
            self.assertNotIn("mod saf {", saf_rs)
            java = dest / "java" / "com" / "artcraft" / "mailcraft" / "MailCraftActivity.java"
            self.assertTrue(java.is_file())
            java_text = java.read_text(encoding="utf-8")
            self.assertIn("package com.artcraft.mailcraft;", java_text)
            self.assertIn("class MailCraftActivity", java_text)
            self.assertNotIn("__PACKAGE__", java_text)

            # Workspace: egui stack pinned to the builder fork; winit replacement survives.
            cargo = tomllib.loads((fixture / "Cargo.toml").read_text(encoding="utf-8"))
            patch = cargo["patch"]["crates-io"]
            for crate in ("egui", "eframe", "epaint", "ecolor", "emath"):
                self.assertEqual(patch[crate]["git"], "https://github.com/storytold/egui.git")
                self.assertEqual(patch[crate]["rev"], "6d518fc799681571963842f95b55a6b68431b15a")
            self.assertEqual(patch["winit"]["rev"], "abc")
            self.assertIn("wgpu", patch)
            # The workspace.dependencies requirements must stay intact.
            self.assertEqual(cargo["workspace"]["dependencies"]["egui"], "0.37")
            patch_text = (fixture / "Cargo.toml").read_text(encoding="utf-8")
            self.assertEqual(patch_text.count('eframe = { git = "https://github.com/storytold/egui.git"'), 1)

            # GUI crate: lib target + Android entry, desktop backends removed from eframe features.
            gui = tomllib.loads((fixture / "apps" / "mailcraft" / "Cargo.toml").read_text(encoding="utf-8"))
            self.assertEqual(gui["lib"]["name"], "mailcraft")
            self.assertEqual(gui["lib"]["path"], "src/lib.rs")
            self.assertIn("android-activity", gui["target"]["cfg(target_os = \"android\")"]["dependencies"])
            eframe_features = (fixture / "apps" / "mailcraft" / "Cargo.toml").read_text(encoding="utf-8")
            self.assertNotIn('"wayland"', eframe_features)
            self.assertNotIn('"x11"', eframe_features)
            lib_rs = (fixture / "apps" / "mailcraft" / "src" / "lib.rs").read_text(encoding="utf-8")
            self.assertIn("pub use android_entry::{android_main, push_incoming};", lib_rs)
            self.assertIn("mod touch_gestures;", lib_rs)
            self.assertIn("mod mobile_text_bar;", lib_rs)
            self.assertIn("android_entry::raw_input_hook(raw);", lib_rs)
            self.assertIn("touch_gestures::process_raw_input(ctx, raw);", lib_rs)
            self.assertIn("mobile_text_bar::process_raw_input(ctx, raw);", lib_rs)
            self.assertIn("mobile_text_bar::show_text_bar(ui.ctx());", lib_rs)
            self.assertIn("android_entry::after_ui(ui.ctx());", lib_rs)
            self.assertIn("android_entry::drain_incoming(&mut self.0);", lib_rs)
            self.assertTrue((fixture / "apps" / "mailcraft" / "src" / "android_entry.rs").is_file())
            self.assertTrue((fixture / "apps" / "mailcraft" / "src" / "touch_gestures.rs").is_file())
            self.assertTrue((fixture / "apps" / "mailcraft" / "src" / "mobile_text_bar.rs").is_file())
            editor = (fixture / "crates" / "ui-egui" / "src" / "compose" / "editor.rs").read_text(encoding="utf-8")
            self.assertIn("IMEOutput::new(", editor)
            self.assertIn("ui.scope_id()", editor)

            # The copied shell manifest carries the mail/calendar/contact intent filters.
            shell = tomllib.loads((dest / "Cargo.toml").read_text(encoding="utf-8"))
            meta = shell["package"]["metadata"]["android"]
            activity = meta["application"]["activity"][0]
            self.assertEqual(activity["orientation"], "sensorLandscape")
            filters = activity["intent_filter"]
            self.assertGreaterEqual(len(filters), 6)
            mimes = set()
            for flt in filters:
                for datum in flt.get("data", []):
                    if "mime_type" in datum:
                        mimes.add(datum["mime_type"])
            self.assertTrue(
                {"message/rfc822", "application/mbox", "text/calendar", "text/vcard"}
                <= mimes
            )
            actions = {action for flt in filters for action in flt.get("actions", [])}
            self.assertIn("android.intent.action.SEND_MULTIPLE", actions)


class TestMailcraftAndroidInputSupport(unittest.TestCase):
    """Regression guards for Android-only fixes that MailCraft's on-device testing uncovered."""

    def test_winit_tracks_held_modifier_keys(self):
        # Android's `input keycombination` (and some IMEs/remote keyboards) deliver the modifier
        # as its own DOWN event and then the next key with an empty meta state. Winit must merge
        # the modifier keys it has seen held into the effective meta state, otherwise Ctrl+A/C/V/X
        # silently turn into plain text insertion in every ArtCraft app.
        winit = (ROOT / "vendor" / "winit" / "src" / "platform_impl" / "android" / "mod.rs").read_text(
            encoding="utf-8"
        )
        for needle in (
            "held_ctrl_left: bool,",
            "fn held_modifier_meta_bits(&self) -> u32",
            "fn track_key_event_modifiers(&mut self, key: &android_activity::input::KeyEvent<'_>) -> MetaState",
            "let effective_meta = self.track_key_event_modifiers(&key);",
            "self.update_modifiers(effective_meta, callback);",
            "Keycode::CtrlLeft => {",
            "bits |= 0x1000;",
        ):
            self.assertIn(needle, winit)

    def test_shell_defers_system_font_install_until_after_first_frame(self):
        # egui panics with "No fonts available until first call to Context::run()" when the
        # system-font fallback is installed synchronously from the eframe creator callback.
        shell = (ADAPTER / "src" / "lib.rs").read_text(encoding="utf-8")
        creator = shell.split("let on_created", 1)[1].split("mailcraft::android_main", 1)[0]
        before_thread = creator.split("std::thread::Builder::new()", 1)[0]
        self.assertNotIn("install_system_fonts(&ctx)", before_thread)
        self.assertIn("install_system_fonts(&font_ctx)", after_thread := creator.split("std::thread::Builder::new()", 1)[1])
        self.assertIn("from_millis(700)", after_thread)
        self.assertIn("from_secs(3)", after_thread)

    def test_winit_keeps_pointer_sourced_back_as_the_secondary_click(self):
        # Android reports a mouse/touchpad right click both as BUTTON_SECONDARY (forwarded to
        # egui as MouseInput(Right)) and as a synthetic Back key. Winit must drop the synthetic
        # Back so the right click reaches egui's context menu instead of closing the app or
        # opening MailCraft's unsaved-message prompt.
        winit = (ROOT / "vendor" / "winit" / "src" / "platform_impl" / "android" / "mod.rs").read_text(
            encoding="utf-8"
        )
        for needle in (
            "device_kind::is_pointer_synthetic_back(",
            "key.key_code() == Keycode::Back,",
            "key.source().is_pointer_class(),",
        ):
            self.assertIn(needle, winit)
        kinds = (ROOT / "vendor" / "winit" / "src" / "platform_impl" / "android" / "device_kind.rs").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "pub(crate) fn is_pointer_synthetic_back(keycode_is_back: bool, pointer_class: bool) -> bool",
            kinds,
        )
        # On Android a right click inside a text field can instead arrive as a keyboard-flagged
        # Back the on-screen keyboard generated while dismissing itself; that Back must only
        # hide the keyboard. A pointer-sourced Back with the soft keyboard hidden is turned back
        # into a Secondary MouseInput so egui opens its context menu.
        for needle in (
            "key.flags().soft_keyboard()",
            "if soft_keyboard_back {",
            "button: event::MouseButton::Right,",
        ):
            self.assertIn(needle, winit)
        # MailCraft builds android-activity with the native-activity backend, whose KeyEvent
        # needs `flags()` too (the game-activity backend already had it).
        native_input = (
            ROOT / "vendor" / "android-activity" / "src" / "native_activity" / "input.rs"
        ).read_text(encoding="utf-8")
        self.assertIn("pub fn flags(&self) -> KeyEventFlags {", native_input)
        self.assertIn("self.ndk_event.flags().into()", native_input)

    def test_adapter_wires_touch_gestures_back_and_intents(self):
        prepare = PREPARE.read_text(encoding="utf-8")
        for needle in (
            "touch_gestures.rs",
            "mobile_text_bar.rs",
            "touch_gestures::process_raw_input(ctx, raw);",
            "mobile_text_bar::process_raw_input(ctx, raw);",
            "mobile_text_bar::show_text_bar(ui.ctx());",
            "android_entry::after_ui(ui.ctx());",
            "android_entry::drain_incoming(&mut self.0);",
        ):
            self.assertIn(needle, prepare)
        shell = (ADAPTER / "src" / "lib.rs").read_text(encoding="utf-8")
        for needle in ("bridge.intent_poll()", "mailcraft::push_incoming(&path)", "intents_poll(&poll_bridge)"):
            self.assertIn(needle, shell)
        entry = (ADAPTER / "src" / "android_entry.rs").read_text(encoding="utf-8")
        for needle in (
            "egui::Key::BrowserBack",
            "egui::Key::Escape",
            "egui::ViewportCommand::Close",
            "app.open_from_system(&what)",
            "InterfaceSize::from_percent(80.0)",
            "smallest_screen_width_dp()",
        ):
            self.assertIn(needle, entry)

    def test_back_hook_arms_only_on_pressed_events(self):
        # Android delivers Back (and a mouse secondary click's synthetic Back) as a press AND a
        # release. Relabel both to Escape, but only arm the pending flag from the press, or the
        # release's Escape (pressed == false) is never "consumed" and closes the window.
        entry = (ADAPTER / "src" / "android_entry.rs").read_text(encoding="utf-8")
        hook = entry.split("pub fn raw_input_hook", 1)[1].split("pub fn after_ui", 1)[0]
        self.assertIn("if let egui::Event::Key { key, pressed, .. } = event", hook)
        self.assertIn("if *pressed {", hook)
        self.assertIn("pressed_any = true;", hook)
        self.assertIn("if pressed_any {", hook)
        self.assertEqual(hook.count("BACK_PENDING.store(true"), 1)
        self.assertLess(hook.index("if pressed_any {"), hook.index("BACK_PENDING.store(true"))
        # Mouse right-click translation and soft-keyboard Back swallowing live in the vendored
        # winit; the app hook stays a plain BrowserBack -> Escape mapper.
        for removed in ("Secondary", "HELD_BACK", "LAST_SECONDARY_CLICK_MS", "BACK_HOLD_MS"):
            self.assertNotIn(removed, hook)

    def test_android_default_zoom_never_overrides_saved_preferences(self):
        entry = (ADAPTER / "src" / "android_entry.rs").read_text(encoding="utf-8")
        build = entry.split("match prefs {", 1)[1].split("app.settings_unread", 1)[0]
        saved, fresh = build.split("None => {", 1)
        self.assertIn("Some(ui) => app.apply_prefs(ui)", saved)
        self.assertNotIn("InterfaceSize", saved)
        self.assertIn("if phone_class {", fresh)
        self.assertIn("InterfaceSize::from_percent(80.0)", fresh)


if __name__ == "__main__":
    unittest.main()

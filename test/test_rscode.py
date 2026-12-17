#!/usr/bin/env python3
"""Tests for the RSCode Android adapter (adapters/rscode).

Most run on any host: they parse prepare.sh, run its helper scripts on scratch trees, or pin
the Android-specific code paths that have regressed before. Tests that need a built APK, the
NDK or Node skip when those are missing.
"""

import os
from pathlib import Path
import re
import shutil
import subprocess  # nosec B404 - test harness runs trusted local tools, always with shell=False
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parent.parent
ADAPTER = ROOT / "adapters" / "rscode"
GPUI_ANDROID = ADAPTER / "vendor" / "gpui_android" / "src"
JAVA = ADAPTER / "java" / "com" / "artcraft" / "rscode"


def read(path):
    return Path(path).read_text(encoding="utf-8")


def python_heredocs(script):
    """(first line number, source) of every `python3 - ... <<'TAG'` block in a shell script."""
    lines = script.split("\n")
    blocks = []
    i = 0
    while i < len(lines):
        match = re.search(r"python3 - .*<<'(\w+)'\s*$", lines[i])
        if match:
            tag, start = match.group(1), i + 1
            end = start
            while end < len(lines) and lines[end] != tag:
                end += 1
            blocks.append((start + 1, "\n".join(lines[start:end])))
            i = end
        i += 1
    return blocks


class TestRSCodePrepare(unittest.TestCase):
    def test_prepare_python_blocks_compile(self):
        """Every embedded Python block in prepare.sh is valid Python (a typo fails the build late)."""
        blocks = python_heredocs(read(ADAPTER / "prepare.sh"))
        self.assertGreater(len(blocks), 10)
        for line, source in blocks:
            with self.subTest(line=line):
                compile(source, f"prepare.sh:{line}", "exec")

    def test_window_removal_ends_the_session(self):
        """Opening a folder in the same window must not hang: the session ends on removal."""
        window = read(GPUI_ANDROID / "window.rs")
        self.assertIn("impl Drop for AndroidWindow", window)
        self.assertIn("state.input_handler.take()", window)
        self.assertIn("std::mem::take(&mut *callbacks)", window)
        prep = read(ADAPTER / "prepare.sh")
        self.assertIn("patch('workbench/lifecycle.rs'", prep)
        self.assertIn("pub(super) end_session: Option<Box<dyn FnOnce()>>", prep)
        self.assertIn("self.lifecycle.end_session = Some(Box::new(move || {", prep)
        # Both removal paths (window close, and quit) end the session before remove_window().
        self.assertEqual(prep.count("if let Some(end_session) = workbench.lifecycle.end_session.take() {"), 2)

    def test_android_main_unpacks_off_thread_and_relaunches_on_reentry(self):
        prep = read(ADAPTER / "prepare.sh")
        self.assertIn("ANDROID_MAIN_ENTERED.swap(true", prep)
        self.assertIn('env.call_method(&*activity, "rscodeRelaunch", "()V", &[])', prep)
        self.assertIn("public void rscodeRelaunch()", prep)
        self.assertIn("FLAG_ACTIVITY_CLEAR_TASK", prep)
        self.assertIn("std::thread::spawn(move || extract_app_root(&worker_app))", prep)
        self.assertIn("while !worker.is_finished()", prep)
        # The wait above can consume the first InitWindow: run() must launch without one.
        platform = read(GPUI_ANDROID / "platform.rs")
        self.assertIn("if app.native_window().is_some() {", platform)

    def test_soft_keyboard_respects_physical_keyboard(self):
        prep = read(ADAPTER / "prepare.sh")
        self.assertIn("public boolean softKeyboardAllowed()", prep)
        self.assertIn('"show_ime_with_hard_keyboard"', prep)
        self.assertIn('"if (softKeyboardAllowed()) " + show', prep)

    def test_android_dialogs_use_custom_message_box(self):
        """Android has no native message box; modal dialogs must use the GPUI custom dialog."""
        prep = read(ADAPTER / "prepare.sh")
        self.assertIn('let native_box = !cfg!(target_os = "android");', prep)

    def test_solid_menus_and_os_wording(self):
        prep = read(ADAPTER / "prepare.sh")
        self.assertIn('!cfg!(target_os = "android")\\n            && self.setting("workbench.modernUIFrostedGlass")', prep)
        self.assertIn("windowActions#openRecentPlaceholder\"), \"Select to open (hold Ctrl-key", prep)
        self.assertIn('"Ctrl+Enter"', prep)
        self.assertIn('(true, false) => "Ctrl",', prep)

    def test_monospace_font_fallback(self):
        """The editor and terminal resolve a real monospace face, not proportional Roboto."""
        platform = read(GPUI_ANDROID / "platform.rs")
        self.assertIn("DroidSansMono", platform)
        prep = read(ADAPTER / "prepare.sh")
        self.assertIn("ANDROID_MONOSPACE_FAMILIES", prep)
        self.assertIn('"Droid Sans Mono", "Roboto Mono"', prep)


class TestRSCodeInput(unittest.TestCase):
    def setUp(self):
        self.events = read(GPUI_ANDROID / "events.rs")

    def test_no_api33_action_button(self):
        """AMotionEvent_getActionButton is API 33: linking it stops the library loading on Android 9-12."""
        self.assertNotIn(".action_button()", self.events)
        self.assertIn("fn action_button(action: MotionAction, state: ButtonState) -> Button", self.events)
        self.assertIn("LAST_BUTTON_STATE", self.events)

    def test_function_and_keypad_keys(self):
        for needle in ('F1 => "f1"', 'F5 => "f5"', 'F12 => "f12"', 'Insert => "insert"',
                       'Numpad0 => "0"', 'NumpadDot => "."', 'NumpadAdd | Plus => "+"'):
            self.assertIn(needle, self.events)

    def test_held_modifiers(self):
        """Ctrl/Alt key events without meta state on the next key (input keycombination, IMEs)."""
        self.assertIn("track_held_modifier(keycode, key_event.action());", self.events)
        self.assertGreaterEqual(self.events.count("with_held_modifiers(modifiers_from_meta_state("), 3)
        self.assertIn("events::clear_held_modifiers();", read(GPUI_ANDROID / "platform.rs"))

    def test_pointer_events(self):
        """Mouse and trackpad dispatch real pointer events (GPUI drag-and-drop, context menus)."""
        for needle in ("Source::Mouse", "ToolType::Mouse", "fn handle_mouse_motion", "MouseDownEvent",
                       "MotionAction::ButtonPress", "MotionAction::ButtonRelease", "MotionAction::Scroll"):
            self.assertIn(needle, self.events)


class TestRSCodeJava(unittest.TestCase):
    def test_webview_hardening(self):
        webview = read(JAVA / "RSCodeWebView.java")
        for bridge in ("searchBoxJavaBridge_", "accessibility", "accessibilityTraversal"):
            self.assertIn(f'webView.removeJavascriptInterface("{bridge}");', webview)
        self.assertIn("setAllowFileAccessFromFileURLs(false)", webview)
        self.assertIn("setAllowUniversalAccessFromFileURLs(false)", webview)
        self.assertIn("setAllowFileAccess(false)", webview)
        self.assertIn("if (isOwnOrigin(handle, request.getUrl())) {", webview)

    def test_http_redirects_and_buffer_cap(self):
        http = read(JAVA / "RSCodeHttp.java")
        self.assertIn("if (dropCredentials && isCredentialHeader(name)) {", http)
        self.assertEqual(http.count("if (!sameOrigin(current, next)) {"), 2)  # request() and download()
        for header in ("Authorization", "Proxy-Authorization", "Cookie"):
            self.assertIn(f'name.equalsIgnoreCase("{header}")', http)
        self.assertIn("MAX_BUFFERED_BYTES = 64 * 1024 * 1024", http)
        self.assertIn("throw new ResponseTooLargeException();", http)

    def test_termux_broker_reads_whole_script(self):
        """A single 8 KB read() cut long commands short; half a script must never run."""
        broker = read(JAVA / "TermuxBroker.java")
        self.assertIn("MAX_SCRIPT_BYTES = 512 * 1024", broker)
        self.assertIn("scriptContent = readScript(scriptFile);", broker)


class TestRSCodeApk(unittest.TestCase):
    def test_native_libraries_load_on_android_9(self):
        """Every native library resolves against the API 28 platform (minSdk), or it cannot load."""
        apks = sorted((ROOT / "output").glob("rscode-*.apk"))
        sdk = Path(os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT") or Path.home() / "Android" / "Sdk")
        ndks = sorted((sdk / "ndk").glob("27.*")) if (sdk / "ndk").is_dir() else []
        if not apks or not ndks or not shutil.which("nm"):
            self.skipTest("needs a built APK, NDK 27 and nm")
        stubs = ndks[-1] / "toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/aarch64-linux-android/28"
        if not stubs.is_dir():
            self.skipTest("NDK has no API 28 stubs for this host")

        def symbols(paths, flag):
            names = set()
            for path in paths:
                out = subprocess.run(["nm", "-D", flag, str(path)], capture_output=True, text=True).stdout
                for line in out.splitlines():
                    parts = line.split()
                    if parts and (flag != "--undefined-only" or parts[0] == "U"):
                        names.add(parts[-1].split("@")[0])
            return names

        with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(apks[-1]) as archive:
            libs = []
            for name in archive.namelist():
                if name.startswith("lib/arm64-v8a/") and name.endswith(".so"):
                    target = Path(tmp) / Path(name).name
                    target.write_bytes(archive.read(name))
                    libs.append(target)
            available = symbols(stubs.glob("*.so"), "--defined-only") | symbols(libs, "--defined-only")
            for lib in libs:
                missing = sorted(symbols([lib], "--undefined-only") - available)
                with self.subTest(lib=lib.name):
                    self.assertEqual(missing, [], f"{lib.name} needs symbols newer than Android 9: {missing[:10]}")


if __name__ == "__main__":
    unittest.main()

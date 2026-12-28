#!/usr/bin/env python3
"""Tests for the RSCode Android adapter (adapters/rscode).

Most run on any host: they parse prepare.sh, run its helper scripts on scratch trees, or pin
the Android-specific code paths that have regressed before. Tests that need a built APK, the
NDK or Node skip when those are missing.
"""

import io
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess  # nosec B404 - test harness runs trusted local tools, always with shell=False
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import zipfile

ROOT = Path(__file__).resolve().parent.parent
ADAPTER = ROOT / "adapters" / "rscode"
GPUI_ANDROID = ADAPTER / "vendor" / "gpui_android" / "src"
JAVA = ADAPTER / "java" / "com" / "anything" / "rscode"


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
        self.assertIn("self.lifecycle.end_session = Some(Box::new(move || host.close()));", prep)
        # The window-close path ends the session before remove_window().
        self.assertEqual(prep.count("if let Some(end_session) = workbench.lifecycle.end_session.take() {"), 1)

    def test_prepare_tracks_current_rscode_and_webview_apis(self):
        prep = read(ADAPTER / "prepare.sh")
        self.assertIn('BUILD_EXTHOST="port/tools/build/build-exthost"', prep)
        self.assertIn("fn editor_laid_out_inner", prep)
        self.assertIn("fn prepare_user_data(override_dir: Option<&str>)", prep)
        webview = read(ADAPTER / "webview" / "android.rs")
        self.assertIn("let Some((scheme, host, path, query)) = webview_request_parts(url)", webview)
        self.assertIn("resources.serve(scheme, &host, &path, &query", webview)
        self.assertNotIn("https_url_parts", webview)
        self.assertNotIn("HOST_SITE", webview)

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


class TestRSCodeResize(unittest.TestCase):
    def test_window_resize_updates_display_and_requests_redraw(self):
        window = read(GPUI_ANDROID / "window.rs")
        self.assertIn("use crate::display::AndroidDisplay;", window)
        self.assertIn("display.set_size(bounds.size);", window)
        self.assertIn("self.display.set_size(logical);", window)
        platform = read(GPUI_ANDROID / "platform.rs")
        self.assertIn("window.update_size();\n                    window.request_frame(true);", platform)

    def test_webview_render_scale_tracks_window_resize_scale(self):
        rust = read(ADAPTER / "webview" / "android.rs")
        self.assertIn("last_scale: Cell<f32>", rust)
        self.assertIn("gpui_platform::android_webview::set_frame_with_scale(", rust)
        bridge = read(GPUI_ANDROID / "webview_bridge.rs")
        self.assertIn("pub fn set_scale(handle: i64, gpui_scale: f32)", bridge)
        self.assertIn("pub fn set_frame_with_scale(", bridge)
        webview = read(JAVA / "RSCodeWebView.java")
        self.assertIn("public void setScale(final long handle, final float gpuiScale)", webview)
        self.assertIn("public void setFrameWithScale(", webview)
        self.assertIn("entry.overlay.setRenderFactor(renderFactorFor(gpuiScale));", webview)
        self.assertIn("private void applyGeometry()", webview)
        prep = read(ADAPTER / "prepare.sh")
        self.assertIn("public void webviewSetScale(final long handle, final float gpuiScale)", prep)
        self.assertIn("public void webviewSetFrameWithScale(", prep)
        self.assertIn("public int getDensityDpi()", prep)

    def test_resize_syncs_surface_insets_and_rounded_clips(self):
        window = read(GPUI_ANDROID / "window.rs")
        self.assertIn("last_physical_size: Cell<Size<DevicePixels>>", window)
        self.assertIn("crate::platform::display_density(app)", window)
        platform = read(GPUI_ANDROID / "platform.rs")
        self.assertIn("pub(crate) fn display_density(app: &AndroidApp)", platform)
        self.assertIn("self.poll_insets_now();", platform)
        clip = read(ADAPTER / "vendor" / "gpui_renderer_wgpu" / "src" / "fast" / "rounded_clip.rs")
        self.assertIn("viewport_origin: (u32, u32)", clip)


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

    def test_webview_maps_vscode_webview_scheme_for_android(self):
        """Upstream's vscode-webview:// host page cannot load in Android WebView directly."""
        webview = read(JAVA / "RSCodeWebView.java")
        self.assertIn("private static String webViewLoadUrl(String url)", webview)
        self.assertIn('scheme.equalsIgnoreCase("vscode-webview")', webview)
        self.assertIn('host + ".vscode-webview.vscode-cdn.net"', webview)
        self.assertIn('entry.webView.loadUrl(webViewLoadUrl(entry.url));', webview)
        rust = read(ADAPTER / "webview" / "android.rs")
        self.assertIn('const ANDROID_WEBVIEW_HOST_SUFFIX: &str = ".vscode-webview.vscode-cdn.net";', rust)
        self.assertIn("fn webview_request_parts(url: &str)", rust)
        self.assertIn("return Some((super::HOST_SCHEME, hash.to_owned(), path, query));", rust)
        self.assertIn("let Some((scheme, host, path, query)) = webview_request_parts(url) else {", rust)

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

    def test_termux_broker_gives_up_by_claiming_and_sweeps_tombstones(self):
        broker = read(JAVA / "TermuxBroker.java")
        # The give-up takes run.sh's own claim; the error is written only when that succeeded.
        self.assertIn('if (new File(entry.scratch, "claim").mkdir()) {', broker)
        self.assertIn('entry.getName().contains(".dead.")', broker)
        # A request folder the shim renamed away reads as "the request ended".
        self.assertIn("!entry.scratch.isDirectory()", broker)
        # Choosing Termux in the modal must not pop the storage dialog on top of the checklist.
        self.assertRegex(broker, r"No dialogs from here[\s\S]{0,400}refreshStatus\(false\);")

    def test_exec_bridge_binds_the_python_launchers(self):
        bridge = read(ADAPTER / "exthost" / "android_exec_bridge.js")
        self.assertIn('path.join(prootBase, distro, "launchers")', bridge)
        self.assertIn('"--bind=" + launchers + ":" + filesDir + "/bin"', bridge)


class TestRSCodeSetupMarketplace(unittest.TestCase):
    """The first-run setup toggles Open VSX only (default) and Visual Studio Marketplace only."""

    def test_setup_marketplace_toggle_writes_only_the_selected_store(self):
        modal = read(ADAPTER / "linux_backend_setup_editor.rs")
        for needle in (
            "fn setup_marketplace_is_official",
            "fn setup_marketplace_stores",
            "fn setup_radio_row",
            "fn linux_backend_setup_marketplace_section",
            "fn write_setup_marketplace_mode",
            '"setup-marketplace-openvsx"',
            '"setup-marketplace-official"',
            '"Open VSX (default)"',
            '"Visual Studio Marketplace"',
            "marketplace_official: false",
            'self.setting("extensions.stores")',
            'settings.update_value(\n                "extensions.stores"',
            "config::service::Target::User",
            "self.configuration_changed(&change, before, cx)",
            "if opening && !has_user_stores && self.stores.lock().is_none()",
            "self.write_setup_marketplace_mode(false, cx)",
        ):
            self.assertIn(needle, modal)
        # The setup chooser and the distro picker both show the marketplace section.
        self.assertEqual(modal.count("self.linux_backend_setup_marketplace_section(cx)"), 2)

        body = modal[
            modal.index("fn setup_marketplace_stores") : modal.index("fn format_bytes")
        ]
        arrays = re.findall(r"serde_json::json!\((\[.*?\])\)", body, re.S)
        self.assertEqual(len(arrays), 2, body)
        official, openvsx = (json.loads(array) for array in arrays)
        self.assertEqual(
            openvsx,
            [
                {"id": "open-vsx", "enabled": True},
                {"id": "zed-community", "enabled": False},
            ],
        )
        self.assertEqual(
            official,
            [
                {"id": "open-vsx", "enabled": False},
                {"id": "zed-community", "enabled": False},
                {
                    "id": "vs-marketplace",
                    "name": "Visual Studio Marketplace",
                    "type": "vscode",
                    "url": "https://marketplace.visualstudio.com/_apis/public/gallery",
                    "verify": "none",
                },
            ],
        )


class TestRSCodeProotDistros(unittest.TestCase):
    """Ubuntu, Manjaro and Gentoo are offered with their icons, brand colors and install steps."""

    DISTROS = (
        (
            "ubuntu", "Ubuntu", "0xFFE95420", "57831960L",
            "https://github.com/termux/proot-distro/releases/download/v4.30.1/ubuntu-questing-aarch64-pd-v4.30.1.tar.xz",
            "5ab35b90cd9a9f180656261ba400a135c4c01c2da4b74522118342f985c2d328",
        ),
        (
            "manjaro", "Manjaro", "0xFF35BFA4", "140599100L",
            "https://github.com/termux/proot-distro/releases/download/v4.34.2/manjaro-aarch64-pd-v4.34.2.tar.xz",
            "9778ecfc6efb623a20b441b901da433d5703d570546245ee8179dcede2921544",
        ),
        (
            "gentoo", "Gentoo", "0xFF54487A", "248503064L",
            "https://distfiles.gentoo.org/releases/arm64/autobuilds/20261227T234611Z/stage3-arm64-openrc-20261227T234611Z.tar.xz",
            "582996179eac622543c831dc5013098e92884391cae0ba57c144b35d83c29300",
        ),
    )

    def test_distro_table_icons_and_brand_colors(self):
        java = read(JAVA / "RSCodeProotInstaller.java")
        modal = read(ADAPTER / "linux_backend_setup_editor.rs")
        for distro_id, name, color, size, url, sha256 in self.DISTROS:
            with self.subTest(distro=distro_id):
                for needle in (f'"{distro_id}", "{name}"', color, size, url, sha256):
                    self.assertIn(needle, java)
                icon = ADAPTER / "assets" / "setup-icons" / f"{distro_id}.png"
                header = icon.read_bytes()[:24]
                self.assertEqual(header[:8], b"\x89PNG\r\n\x1a\n")
                self.assertEqual(struct.unpack(">II", header[16:24]), (128, 128))
                self.assertIn(f'include_bytes!("linux_backend_setup_icons/{distro_id}.png")', modal)
        # Ubuntu shares Debian's apt flow; portage installations use a hardened proot profile.
        self.assertIn('"debian".equals(distro.id) || "ubuntu".equals(distro.id)', java)
        self.assertIn('if ("manjaro".equals(distro.id))', java)
        self.assertIn('if ("gentoo".equals(distro.id))', java)
        self.assertIn("emerge-webrsync --quiet", java)
        self.assertIn("--getbinpkg --usepkg", java)
        self.assertIn("EMERGE_PROOT_FEATURES", java)
        self.assertIn('ensurePackageWrapper(localBin, rootfs, "emerge", "/usr/bin/emerge")', java)
        self.assertIn('name.equals("emerge")', java)
        # Gentoo's stage3 tarball has no wrapping top-level directory (unlike proot-distro).
        self.assertIn('extractXz(context, distro, archive, rootfs, libDir, nativeDir, tmpDir, !"gentoo".equals(distro.id));', java)
        # The extension host and Python shim recognise the new container names.
        bridge = read(ADAPTER / "exthost" / "android_exec_bridge.js")
        self.assertIn('["ubuntu", "gentoo", "manjaro", "fedora", "debian", "alpine", "arch"]', bridge)
        shim = read(ADAPTER / "shim" / "termux_shim.c")
        self.assertIn('strcmp(distro, "manjaro") == 0', shim)
        self.assertIn('strcmp(distro, "gentoo") == 0', shim)
        self.assertIn("emerge --noreplace dev-lang/python dev-python/pip", shim)

    @unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "needs a JDK")
    def test_tar_extractor_gentoo_stage3_without_top_level_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            classes = root / "classes"
            classes.mkdir()
            harness = root / "com" / "anything" / "rscode" / "ExtractHarness.java"
            harness.parent.mkdir(parents=True)
            harness.write_text(
                "package com.anything.rscode;\n"
                "import java.io.*;\n"
                "import java.nio.file.*;\n"
                "public class ExtractHarness {\n"
                "  public static void main(String[] args) throws Exception {\n"
                "    byte[] bytes = Files.readAllBytes(Paths.get(args[0]));\n"
                "    RSCodeTarExtractor.extract(new ByteArrayInputStream(bytes), new File(args[1]), n -> {}, Boolean.parseBoolean(args[2]));\n"
                "  }\n"
                "}\n"
            )
            build = subprocess.run(
                ["javac", "-d", str(classes), str(JAVA / "RSCodeTarExtractor.java"), str(harness)],
                capture_output=True, text=True,
            )
            self.assertEqual(build.returncode, 0, build.stderr)

            def run(entries, strip):
                archive = root / ("archive-" + ("strip" if strip else "flat") + ".tar")
                with tarfile.open(archive, "w") as tar:
                    for name, kind in entries:
                        info = tarfile.TarInfo(name)
                        if kind is None:
                            info.type = tarfile.DIRTYPE
                            info.mode = 0o755
                            tar.addfile(info)
                        else:
                            data = kind.encode()
                            info.type = tarfile.REGTYPE
                            info.size = len(data)
                            info.mode = 0o644
                            tar.addfile(info, io.BytesIO(data))
                out = root / ("out-" + ("strip" if strip else "flat"))
                result = subprocess.run(
                    ["java", "-cp", str(classes), "com.anything.rscode.ExtractHarness",
                     str(archive), str(out), "true" if strip else "false"],
                    capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                return out

            gentoo = run([
                ("./", None), ("./usr/", None), ("./usr/bin/", None),
                ("./usr/bin/sh", "sh"), ("./etc/", None), ("./etc/os-release", "Gentoo\n"),
            ], strip=False)
            self.assertTrue((gentoo / "usr/bin/sh").is_file())
            self.assertEqual((gentoo / "etc/os-release").read_text(), "Gentoo\n")
            self.assertFalse((gentoo / "usr" / "usr").exists())

            ubuntu = run([
                ("ubuntu-questing-aarch64/", None),
                ("ubuntu-questing-aarch64/etc/", None),
                ("ubuntu-questing-aarch64/etc/os-release", "Ubuntu\n"),
            ], strip=True)
            self.assertEqual((ubuntu / "etc/os-release").read_text(), "Ubuntu\n")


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


HOST_CC = unittest.skipUnless(shutil.which("cc") and sys.platform.startswith("linux"), "needs a host C compiler")


class TestRSCodeBuiltinBackend(unittest.TestCase):
    """The built-in Android backend (no Linux environment) and Python in proot containers."""

    SHIM = ADAPTER / "shim" / "termux_shim.c"

    def build_shim(self, directory, *defines):
        directory.mkdir(parents=True, exist_ok=True)
        binary = directory / "librscode_termux_shim.so"
        build = subprocess.run(["cc", "-O1", "-pthread", *defines, "-o", str(binary), str(self.SHIM)],
                               capture_output=True, text=True)
        self.assertEqual(build.returncode, 0, build.stderr)
        return binary

    @HOST_CC
    def test_android_backend_runs_bundled_tools_and_the_android_shell(self):
        """"android": git/rg/fastfetch are the bundled executables, the shell is Android's, the rest is refused."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            libdir = root / "lib"
            binary = self.build_shim(libdir)
            recorded = root / "tool-run"
            for tool in ("git", "rg", "fastfetch"):
                fake = libdir / f"libtool_{tool}.so"
                fake.write_text("#!/bin/sh\n{ echo \"$0\"; for a in \"$@\"; do echo \"arg:$a\"; done; env; }"
                                " > \"$RECORD\"\nexit 5\n")
                fake.chmod(0o755)
            files = root / "data" / "files"
            (files / "git" / "libexec" / "git-core").mkdir(parents=True)
            (files / "git" / "share" / "git-minimal").mkdir(parents=True)
            (files / "git" / "share" / "git-minimal" / "curl-ca-bundle.crt").write_text("ca")
            backend = files / "linux-backend.conf"
            bindir = root / "bin"
            bindir.mkdir()
            for name in ("git", "rg", "fastfetch", "python3", "bash", "rscode_termux_shell"):
                link = bindir / name
                link.symlink_to(binary)
            env = {"PATH": os.environ.get("PATH", ""), "RSCODE_BACKEND_FILE": str(backend),
                   "RECORD": str(recorded), "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.name",
                   "GIT_CONFIG_VALUE_0": "me"}

            backend.write_text("android\n")
            recorded.unlink(missing_ok=True)
            result = subprocess.run([str(bindir / "git"), "status", "a b"], env=env, capture_output=True,
                                    text=True, timeout=20)
            self.assertEqual(result.returncode, 5, result.stderr)
            out = recorded.read_text().splitlines()
            self.assertTrue(out[0].endswith("libtool_git.so"), out[0])
            self.assertEqual(out[1:3], ["arg:status", "arg:a b"])
            self.assertIn(f"GIT_EXEC_PATH={files / 'git' / 'libexec' / 'git-core'}", out)
            self.assertIn(f"GIT_SSL_CAINFO={files / 'git' / 'share' / 'git-minimal' / 'curl-ca-bundle.crt'}", out)
            # The caller's own GIT_CONFIG entries stay; shared-storage settings come after them.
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

            # Everything else needs a Linux environment, and the message says how to get one.
            result = subprocess.run([str(bindir / "python3"), "-V"], env=env, capture_output=True, text=True,
                                    timeout=20)
            self.assertEqual(result.returncode, 127)
            self.assertIn("needs a Linux environment", result.stderr)
            self.assertIn("RSCode: Linux Backend Setup", result.stderr)

            # `bash -c ...` and the terminal run in Android's shell (absent on this host: the error
            # names it).
            if not Path("/system/bin/sh").exists():
                result = subprocess.run([str(bindir / "bash"), "-c", "echo hi"], env=env, capture_output=True,
                                        text=True, timeout=20)
                self.assertEqual(result.returncode, 126)
                self.assertIn("/system/bin/sh", result.stderr)

            # The PTY helper gives the shell a terminal when the caller has none; a caller that has
            # one runs the shell directly.
            ptyrun = libdir / "libptyrun.so"
            ptyrun.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\" > \"$RECORD\"\nexit 9\n")
            ptyrun.chmod(0o755)
            recorded.unlink(missing_ok=True)
            result = subprocess.run([str(bindir / "rscode_termux_shell")], env=env, stdin=subprocess.DEVNULL,
                                    capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 9, result.stderr)
            self.assertEqual(recorded.read_text().split(), ["/system/bin/sh"])
            master, slave = os.openpty()
            try:
                recorded.unlink(missing_ok=True)
                result = subprocess.run([str(bindir / "rscode_termux_shell")], env=env, stdin=slave,
                                        capture_output=True, text=True, timeout=20)
                self.assertFalse(recorded.exists())
                if not Path("/system/bin/sh").exists():
                    self.assertEqual(result.returncode, 126)
            finally:
                os.close(master)
                os.close(slave)

            # Termux and proot choices never reach the bundled tools, and a terminal profile that
            # forces Termux skips the built-in shell.
            for choice, forced, expect in (
                ("termux", None, "RSCODE_TERMUX_REQ is not set"),
                ("proot:debian", None, "Proot runtime environment is incomplete"),
                ("android", "termux", "RSCODE_TERMUX_REQ is not set"),
            ):
                backend.write_text(choice)
                recorded.unlink(missing_ok=True)
                forced_env = dict(env, RSCODE_TERMINAL_BACKEND=forced) if forced else env
                result = subprocess.run([str(bindir / "git"), "status"], env=forced_env, capture_output=True,
                                        text=True, timeout=20)
                self.assertEqual(result.returncode, 127, choice + ": " + result.stderr)
                self.assertIn(expect, result.stderr)
                self.assertFalse(recorded.exists(), choice)

    def proot_setup(self, root, shared):
        """A shim built for a scratch shared storage, a fake proot that records its arguments, and a debian rootfs."""
        libdir = root / "lib"
        binary = self.build_shim(libdir, f'-DSHARED_ROOT="{shared}"')
        recorded = root / "proot-args"
        fake_proot = libdir / "libproot.so"
        fake_proot.write_text("#!/bin/sh\nfor a in \"$@\"; do printf '%s\\n' \"$a\"; done > \"$RECORD\"\nexit 7\n")
        fake_proot.chmod(0o755)
        (libdir / "libproot_loader.so").write_bytes(b"")
        files = root / "data" / "files"
        base = files / "proot"
        for name in ("lib", "tmp", "debian/rootfs", "alpine/rootfs", "fedora/rootfs", "arch/rootfs"):
            (base / name).mkdir(parents=True)
        (files / "linux-backend.conf").write_text("proot:debian\n")
        env = {"PATH": os.environ.get("PATH", ""), "RECORD": str(recorded),
               "RSCODE_BACKEND_FILE": str(files / "linux-backend.conf"), "RSCODE_PROOT_BASE": str(base),
               "RSCODE_PROOT_BIN": str(fake_proot), "RSCODE_PROOT_LOADER": str(libdir / "libproot_loader.so"),
               "RSCODE_PROOT_LIB": str(base / "lib"), "RSCODE_PROOT_TMP": str(base / "tmp")}
        return binary, recorded, files, base, env

    @HOST_CC
    def test_proot_runs_python_with_launchers_venvs_and_install_hints(self):
        """In proot the Android interpreter path runs the distro's Python, a project gets a working .venv."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()  # getcwd() reports the canonical path
            shared = root / "storage" / "emulated" / "0"
            project = shared / "proj"
            (project / "src").mkdir(parents=True)
            (project / ".git").mkdir()
            (shared / "other").mkdir()
            binary, recorded, files, base, env = self.proot_setup(root, shared)
            python3 = root / "bin" / "python3"
            python3.parent.mkdir()
            python3.symlink_to(binary)

            def run(tool, *args, cwd=project / "src", extra=None, distro="debian"):
                (files / "linux-backend.conf").write_text(f"proot:{distro}\n")
                recorded.unlink(missing_ok=True)
                result = subprocess.run([str(root / "bin" / tool), *args], cwd=cwd, env=dict(env, **(extra or {})),
                                        capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 7, result.stderr)  # the fake proot's own status
                return recorded.read_text().splitlines()

            (root / "bin" / "git").symlink_to(binary)
            args = run("python3", "-V", extra={"RSCODE_WORKSPACE_FOLDERS": f"/sdcard/other\n{root / 'missing'}\n"})
            # The launchers are what the container sees at <files>/bin, the Android launcher path.
            launchers = base / "debian" / "launchers"
            self.assertIn(f"--bind={launchers}:{files / 'bin'}", args)
            # The working folder, the project above it (it has a .git), and a listed workspace folder
            # each get a .venv kept with the distro, under both names of shared storage.
            for folder in (project / "src", project, shared / "other"):
                bind = next(a for a in args if a.startswith("--bind=") and a.endswith(f":{folder}/.venv"))
                backing = Path(bind[len("--bind="):-len(f":{folder}/.venv")])
                self.assertEqual(backing.parent, base / "debian" / "venvs")
                self.assertTrue(backing.is_dir())
                relative = folder.relative_to(shared)
                self.assertIn(f"--bind={backing}:/sdcard/{relative}/.venv", args)
            self.assertFalse(any(a.endswith(f"{root / 'missing'}/.venv") for a in args))
            self.assertFalse(any(a.endswith(f"{shared}/.venv") for a in args))
            # They come after the binds they nest in, and before the program.
            env_at = args.index("/usr/bin/env")
            self.assertLess(args.index(f"--bind={files}:{files}"), args.index(f"--bind={launchers}:{files / 'bin'}"))
            self.assertLess(args.index(f"--bind={launchers}:{files / 'bin'}"), env_at)
            # The mount points exist in the rootfs for proot.
            self.assertTrue((base / "debian" / "rootfs" / str(project).lstrip("/") / ".venv").is_dir())
            self.assertTrue((base / "debian" / "rootfs" / "sdcard" / "proj" / ".venv").is_dir())
            self.assertTrue((base / "debian" / "rootfs" / str(files / "bin").lstrip("/")).is_dir())

            # Python runs through the project's environment, and says what is missing otherwise.
            self.assertEqual(args[env_at + 1], "-i")
            self.assertEqual(args[-5:-3], ["/bin/sh", "-c"])
            script = args[-3]
            self.assertEqual(args[-2:], ["python3", "-V"])
            self.assertTrue(script.startswith('if [ -x "$PWD/.venv/bin/python" ]'))
            self.assertIn('PATH="$VIRTUAL_ENV/bin:$PATH"', script)
            self.assertIn("apt update && apt install python3 python3-venv python3-pip", script)
            for distro, hint in (("alpine", "apk update && apk add python3 py3-pip"),
                                 ("fedora", "dnf install python3 python3-pip"),
                                 ("arch", "pacman -Sy python python-pip")):
                self.assertIn(hint, run("python3", "-V", distro=distro)[-3])
            # pip is Python too.
            (root / "bin" / "pip").symlink_to(binary)
            self.assertEqual(run("pip", "list")[-5:-3], ["/bin/sh", "-c"])

            # Other tools are run as before: no wrapper shell.
            args = run("git", "status")
            self.assertEqual(args[-2:], ["git", "status"])
            self.assertNotIn("-c", args[args.index("/usr/bin/env"):])

            # A folder outside shared storage gets no .venv of its own.
            outside = root / "outside"
            outside.mkdir()
            args = run("python3", cwd=outside)
            self.assertFalse(any(a.endswith(f"{outside}/.venv") for a in args))

            # The launcher scripts the container sees at <files>/bin run its own interpreter, the
            # project's .venv first.
            venv_bin = project / ".venv" / "bin"
            venv_bin.mkdir(parents=True)
            (venv_bin / "python3").write_text("#!/bin/sh\necho \"venv python3 $*\"\n")
            (venv_bin / "python3").chmod(0o755)
            ran = subprocess.run(["sh", str(launchers / "python3"), "main.py"], cwd=project,
                                 env=dict(os.environ, VIRTUAL_ENV=""), capture_output=True, text=True, timeout=20)
            self.assertEqual(ran.stdout.strip(), "venv python3 main.py", ran.stderr)
            self.assertTrue(all((launchers / name).stat().st_mode & 0o100 for name in ("python", "python3", "pip", "pip3")))

    def termux_request_setup(self, root):
        """A shim built for a scratch public folder, and the environment of a Termux-path request.

        No broker runs: the test plays Termux (and the broker) by touching the request's scratch
        folder the way run.sh does.
        """
        binary = self.build_shim(root / "lib")
        public = root / "public"
        env = {"PATH": os.environ.get("PATH", ""), "RSCODE_TERMUX_PUBLIC": str(public),
               "RSCODE_TERMUX_REQ": str(root / "req"), "RSCODE_TERMUX_TOOL": "git",
               "RSCODE_TERMUX_SHARED_ROOTS": str(root), "RSCODE_BACKEND_FILE": str(root / "no-backend"),
               "RSCODE_TERMUX_START_TIMEOUT_MS": "5000"}  # the shim's lowest accepted timeout
        return binary, public / "scratch", env

    @HOST_CC
    def test_termux_timeout_takes_the_claim_and_retires_the_scratch_folder(self):
        """The give-up claims the request itself, and the folder is renamed away before removal."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            binary, scratch_root, env = self.termux_request_setup(root)
            seen = {"tombstone": False, "claim": False}
            finished = threading.Event()

            def watch():
                while not finished.is_set():
                    try:
                        names = os.listdir(scratch_root)
                    except OSError:
                        names = []
                    for name in names:
                        if ".dead." in name:
                            seen["tombstone"] = True
                            if (scratch_root / name / "claim").is_dir():
                                seen["claim"] = True
                    time.sleep(0.005)

            watcher = threading.Thread(target=watch)
            watcher.start()
            try:
                result = subprocess.run([str(binary)], env=env, cwd=root, stdin=subprocess.DEVNULL,
                                        capture_output=True, text=True, timeout=60)
            finally:
                finished.set()
                watcher.join()
            self.assertEqual(result.returncode, 124, result.stderr)
            self.assertIn("Termux did not start the command", result.stderr)
            # The claim was the shim's own (nothing else claimed), kept in the renamed folder, and
            # everything is gone afterwards: scratch folder, tombstone and published request.
            self.assertTrue(seen["tombstone"], "the scratch folder was not renamed before removal")
            self.assertTrue(seen["claim"], "the give-up did not take the claim")
            self.assertEqual(os.listdir(scratch_root), [])
            self.assertEqual(os.listdir(root / "req"), [])

    @HOST_CC
    def test_termux_claimed_request_keeps_waiting_and_cannot_be_claimed_twice(self):
        """Termux claimed in time: the shim waits past its timeout, and no second copy can claim."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            binary, scratch_root, env = self.termux_request_setup(root)
            successes = []
            finished = threading.Event()

            def late_copies():
                """Plays Termux: claims the request once, then keeps trying like re-sent copies."""
                folder = None
                began = 0.0
                marked = False
                while not finished.is_set():
                    if folder is None:
                        try:
                            names = [n for n in os.listdir(scratch_root) if ".dead." not in n]
                        except OSError:
                            names = []
                        if names:
                            folder = scratch_root / names[0]
                    if folder is not None:
                        try:
                            os.mkdir(folder / "claim")
                            successes.append(time.monotonic())
                            began = began or time.monotonic()
                        except OSError:
                            pass
                    # Past the shim's 5 s timeout, report the command started, then finished.
                    if began and not marked and time.monotonic() - began > 6.0:
                        marked = True
                        (folder / "started").write_text("1\n")
                        time.sleep(0.3)
                        (folder / "exit").write_text("0\n")

            thread = threading.Thread(target=late_copies)
            thread.start()
            try:
                result = subprocess.run([str(binary)], env=env, cwd=root, stdin=subprocess.DEVNULL,
                                        capture_output=True, text=True, timeout=60)
            finally:
                finished.set()
                thread.join()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("did not start", result.stderr)
            # Exactly one claim ever succeeded, including while the shim cleaned up.
            self.assertEqual(len(successes), 1, successes)
            self.assertEqual(os.listdir(scratch_root), [])

    @HOST_CC
    def test_ptyrun_gives_a_tty(self):
        """ptyrun runs a program on a real pty: isatty, the requested size, and its exit status."""
        source = ADAPTER / "tools" / "ptyrun" / "ptyrun.c"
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

    def test_android_backend_is_offered_stored_and_ready(self):
        """The setup modal offers the backend, RSCodeBackend persists it and reports it ready."""
        modal = read(ADAPTER / "linux_backend_setup_editor.rs")
        for needle in ('"setup-android-card"', "Built-in Android shell", "fn choose_android",
                       'apply_linux_backend_choice("android"', 'backend == "android"'):
            self.assertIn(needle, modal)
        backend = read(JAVA / "RSCodeBackend.java")
        for needle in ('ANDROID_BACKEND = "android"', "ANDROID_BACKEND.equals(backend)",
                       "ANDROID_BACKEND.equals(value)", "rscode-tools/git.zip", "libtool_git.so",
                       "Files.createSymbolicLink(link, target.toPath())"):
            self.assertIn(needle, backend)
        shim = read(ADAPTER / "shim" / "termux_shim.c")
        for needle in ('strcmp(backend, "android") == 0', '"libtool_git.so"', '"libtool_rg.so"',
                       '"libtool_fastfetch.so"', '"/system/bin/sh"', "libptyrun.so",
                       "write_container_launchers", "bind_project_venv", "python_install_hint"):
            self.assertIn(needle, shim)
        self.assertTrue((ADAPTER / "tools" / "ptyrun" / "ptyrun.c").is_file())

    def test_prepare_stages_builtin_tools(self):
        """The build fetches the pinned tools, ships them as libtool_*.so and builds libptyrun.so."""
        prep = read(ADAPTER / "prepare.sh")
        for pin in ("f62332d84b40c15e3d572dff87fe91d9ddead7da3b81d3123a7abe424e4e0a4e",   # git 2.56.1
                    "374f1886be881e8e8683d7107278f7af1b6017fda75eb97de71f5783f42b0110",   # ripgrep 16.0.0
                    "0706eb7ea93a816f54faf8063e594a22651341db8c9097be48c0f8e537ce4ceb"):  # fastfetch 2.72.0
            self.assertIn(pin, prep)
        self.assertIn('cp -f "$TOOLS_OUT/git.zip" "$DEST/assets/rscode-tools/git.zip"', prep)
        self.assertIn('-o "$SHIM_DIR/libptyrun.so" "$ADAPTER/tools/ptyrun/ptyrun.c"', prep)
        # Staged before the final chmod of the lib dir, and fastfetch gets a files/bin entry.
        self.assertLess(prep.index('"$ADAPTER/tools/ptyrun/ptyrun.c"'), prep.index('chmod 0755 "$SHIM_DIR"/*.so'))
        self.assertIn("for tool in rscode_termux_shell git rg fastfetch ", prep)
        self.assertIn('_ if backend.trim() == "android" => "Android shell".to_owned(),', prep)

    def test_non_fullscreen_viewport_origin_and_resize_handling(self):
        """Fragment shaders subtract viewport_origin, bottom nav inset is polled, and stale resize draws are skipped."""
        wgpu_renderer = read(ADAPTER / "vendor" / "gpui_renderer_wgpu" / "src" / "wgpu_renderer.rs")
        fast_frame = read(ADAPTER / "vendor" / "gpui_renderer_wgpu" / "src" / "fast" / "frame.rs")
        shaders = read(ADAPTER / "vendor" / "gpui_renderer_wgpu" / "src" / "shaders.wgsl")
        platform = read(ADAPTER / "vendor" / "gpui_android" / "src" / "platform.rs")
        window = read(ADAPTER / "vendor" / "gpui_android" / "src" / "window.rs")

        self.assertIn("pub(crate) viewport_origin: [f32; 2],", wgpu_renderer)
        self.assertIn("viewport_origin: [0.0, top_inset as f32],", wgpu_renderer)
        self.assertIn("plan.viewport_origin.1 as f32", fast_frame)
        self.assertIn("viewport_origin: vec2<f32>,", shaders)
        pos_lines = [line.strip() for line in shaders.splitlines() if "input.position" in line]
        self.assertEqual(len(pos_lines), 5)
        for line in pos_lines:
            self.assertEqual(line, "let frag_pos = input.position.xy - globals.viewport_origin;")
        # rounded_clip::shader continues to wrap returns with framebuffer coords.
        rounded_clip = read(ADAPTER / "vendor" / "gpui_renderer_wgpu" / "src" / "fast" / "rounded_clip.rs")
        self.assertIn("if (is_opaque_rectangle(quad)) {", shaders)
        self.assertIn("globals.pad == 0u", rounded_clip)
        self.assertIn('call_activity_int(app, "getSafeInsetBottom")', platform)
        self.assertIn("ime_bottom.unwrap_or(0).max(safe_bottom.unwrap_or(0))", platform)
        self.assertIn("if pending_resize.is_none() {\n                state.renderer.draw(scene);\n            }", window)
        self.assertIn("self.inner.invoke_resize(logical, scale);", window)
        self.assertIn("self.inner.request_frame(true);", window)
        self.assertIn("in_request_frame", window)
        self.assertIn("pending_redraw", window)
        # Android soft-input hit testing requires full input box bounds, not the 1px caret rect.
        prep = read(ADAPTER / "prepare.sh")
        self.assertNotIn("self.input_bounds_for_range(id, range).or(Some(element_bounds))", prep)
        self.assertIn("let _ = (id, &range);\\n'\n        '                return Some(element_bounds);", prep)
        # Non-English IME commits flow through SafActivity's ArtCraftInputView + pollIme().
        self.assertIn('call_activity_void(app, "imeShow", "()V", &[]);', platform)
        self.assertIn('call_activity_void(app, "imeHide", "()V", &[]);', platform)
        self.assertIn('"pollIme"', platform)
        self.assertIn("self.drain_ime_queue();", platform)
        self.assertIn("handler.replace_text_in_range(None, &s);", platform)
        self.assertIn("crate::platform::ime_hide(&self.inner.app);", window)
        self.assertIn('"NotoNaskhArabic-Regular.ttf"', platform)
        self.assertIn('"NotoSansHebrew-Regular.ttf"', platform)
        self.assertIn('"NotoSansDevanagari-VF.ttf"', platform)


if __name__ == "__main__":
    unittest.main()

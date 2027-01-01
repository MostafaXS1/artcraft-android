#!/usr/bin/env bash
# Adapter for RSCode (https://github.com/rokartur/rscode): VS Code rebuilt in Rust on GPUI
# (longbridge/gpui-fast, retained mode), reading a plain VS Code checkout (upstream/) at
# build time. GPUI upstream has no Android platform in the pinned fork rev, so this adapter
# transplants Zed's gpui-android branch platform (vendored under vendor/, deps rewritten to
# the gpui-fast workspace) into the build:
#
#   * crates/gpui_android vendored from zed gpui-android branch, gpui_platform from the
#     pinned gpui-fast rev with the Android arm + android_init added (see vendor/);
#   * native/[patch] gets gpui_platform pointed at the vendored copy;
#   * the app crate becomes a library too (main.rs renamed entry), and a thin Android
#     shell crate (apps/rscode-android) exports android_main: HOME/XDG/TMPDIR into app
#     storage, gpui_platform::android_init, then the app's own main;
#   * the VS Code tree (tag from port/product.json's upstream version, 1.151.0) is cloned
#     shallow into upstream/ if missing - the app's build scripts read its src/vs tree.
#
# Extensions do not run on Android yet (the extension host is Bun; not packaged here):
# the workbench, editor, settings and file operations are the port's Rust code and run
# standalone. File access is direct paths under the all-files permission (the app's own
# file services), with /sdcard as the natural root.
#
# Run by lib/build-common.sh as: prepare.sh <app> <title> <source-dir> <mode>

set -Eeuo pipefail
APP="${1:-rscode}"
TITLE="${2:-RSCode}"
SRC="${3:-source/rscode}"
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
if [[ "$SRC" = /* ]]; then
    SRC_ABS="$SRC"
else
    SRC_ABS="$ROOT/$SRC"
fi
ADAPTER="$ROOT/adapters/$APP"
DEST="$SRC_ABS/apps/$APP-android"

echo "Preparing $TITLE ($APP) from $SRC_ABS"

# --------------------------------------------------------------------------------------------------
# The VS Code tree the port reads at build time (native/vscode_src.rs): upstream/ beside native/.
# --------------------------------------------------------------------------------------------------
if [[ ! -d "$SRC_ABS/upstream/src/vs" ]]; then
    echo "Cloning VS Code 1.151.0 (shallow) into $SRC_ABS/upstream..."
    rm -rf "$SRC_ABS/upstream"
    git -c filter.lfs.smudge= -c filter.lfs.required=false clone -q --depth 1 --branch 1.151.0 \
        https://github.com/microsoft/vscode "$SRC_ABS/upstream"
fi

# --------------------------------------------------------------------------------------------------
# Vendor the Android GPUI platform into the tree and point gpui_platform at it.
# --------------------------------------------------------------------------------------------------
mkdir -p "$SRC_ABS/native/vendor/builder-android"
rm -rf "$SRC_ABS/native/vendor/builder-android/gpui_android" "$SRC_ABS/native/vendor/builder-android/gpui_platform" "$SRC_ABS/native/vendor/builder-android/gpui_renderer_wgpu"
cp -a "$ADAPTER/vendor/gpui_android" "$SRC_ABS/native/vendor/builder-android/gpui_android"
cp -a "$ADAPTER/vendor/gpui_platform" "$SRC_ABS/native/vendor/builder-android/gpui_platform"
cp -a "$ADAPTER/vendor/gpui_renderer_wgpu" "$SRC_ABS/native/vendor/builder-android/gpui_renderer_wgpu"

python3 - "$SRC_ABS/native/Cargo.toml" "$ROOT/vendor" "$SRC_ABS/native" <<'PY'
from pathlib import Path
import re, sys

p = Path(sys.argv[1])
s = p.read_text()
# trash has no Android platform implementation upstream (its platform module is
# cfg'd out), so the files crate's trash = "5" cannot compile for Android. Point
# it at the builder's trash stub (permanent-delete semantics, full API surface).
import shutil
stub_src = Path(sys.argv[2]) / "trash"
stub_dst = Path(sys.argv[3]) / "vendor" / "trash"
if stub_dst.exists():
    shutil.rmtree(stub_dst)
shutil.copytree(stub_src, stub_dst)
if '[patch.crates-io]' not in s:
    s = s.rstrip() + '\n\n[patch.crates-io]\ntrash = { path = "vendor/trash" }\n'
else:
    if 'trash = { path = "vendor/trash" }' not in s:
        s = s.replace('[patch.crates-io]\n', '[patch.crates-io]\ntrash = { path = "vendor/trash" }\n', 1)
header = '[patch."https://github.com/longbridge/gpui-fast"]'
entries = ('gpui_platform = { path = "vendor/builder-android/gpui_platform" }\n'
           'gpui_renderer_wgpu = { path = "vendor/builder-android/gpui_renderer_wgpu" }')
if header not in s:
    raise SystemExit("native/Cargo.toml has no gpui-fast patch section to extend")
parts = s.split(header, 1)
next_sec = re.search(r"\n\[", parts[1])
patch_sec = parts[1][: next_sec.start()] if next_sec else parts[1]
rest = parts[1][next_sec.start():] if next_sec else ""
patch_sec = re.sub(r"^\s*gpui_platform\s*=.*\n?", "", patch_sec, flags=re.M)
patch_sec = re.sub(r"^\s*gpui_renderer_wgpu\s*=.*\n?", "", patch_sec, flags=re.M)
s = parts[0] + header + "\n" + entries + "\n" + patch_sec.lstrip("\n") + rest
p.write_text(s)
print("native/Cargo.toml: gpui_platform + gpui_renderer_wgpu pointed at vendored copies")
PY

# The vendored gpui re-export of the priority-queue dispatcher types is cfg'd to
# windows/linux/wasm; gpui_android's dispatcher needs them on Android too (the queue
# module itself is ungated and portable).
python3 - "$SRC_ABS/native/vendor/gpui-fast/crates/gpui/src/gpui.rs" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
t = p.read_text()
old = '#[cfg(any(target_os = "windows", target_os = "linux", target_family = "wasm"))]\npub use queue::{PriorityQueueReceiver, PriorityQueueSender};'
new = '#[cfg(any(target_os = "windows", target_os = "linux", target_os = "android", target_family = "wasm"))]\npub use queue::{PriorityQueueReceiver, PriorityQueueSender};'
changed = False
if old in t:
    t = t.replace(old, new, 1)
    changed = True
    print("gpui.rs: priority-queue re-export enabled for Android")
elif new not in t:
    print("gpui.rs: priority-queue re-export already ungated (newer gpui-fast); skipping")
mod_old = "#[cfg(any(\n    test,\n    target_os = \"windows\",\n    target_os = \"linux\",\n    target_family = \"wasm\",\n    feature = \"test-support\",\n    feature = \"bench-support\"\n))]\npub mod queue;"
mod_new = "#[cfg(any(\n    test,\n    target_os = \"windows\",\n    target_os = \"linux\",\n    target_os = \"android\",\n    target_family = \"wasm\",\n    feature = \"test-support\",\n    feature = \"bench-support\"\n))]\npub mod queue;"
if mod_old in t:
    t = t.replace(mod_old, mod_new, 1)
    changed = True
    print("gpui.rs: queue module enabled for Android")
elif mod_new not in t:
    print("gpui.rs: queue module already ungated (newer gpui-fast); skipping")
if changed:
    p.write_text(t)
# The Platform trait's clipboard_format defaults are cfg'd the same way; without
# them the App methods above have nothing to call on Android.
pp = p.parent / "platform.rs"
pt = pp.read_text()
for fn_name in ("write_clipboard_format", "read_clipboard_format"):
    old_c = f'    #[cfg(any(target_os = "linux", target_os = "freebsd", target_os = "windows"))]\n    fn {fn_name}('
    new_c = f'    #[cfg(any(target_os = "linux", target_os = "freebsd", target_os = "windows", target_os = "android"))]\n    fn {fn_name}('
    if pt.count(old_c) == 1:
        pt = pt.replace(old_c, new_c, 1)
        print(f"platform.rs: {fn_name} enabled for Android")
    elif pt.count(new_c) != 1:
        raise SystemExit(f"platform.rs {fn_name} cfg anchor gone")
pp.write_text(pt)
PY

# --------------------------------------------------------------------------------------------------
# exthost Android fallbacks: the extension-host crate gates its platform items to
# macos/linux/windows. Android reuses the Linux target name and in-memory secrets (via the
# io::Error alias like Windows); HTTP requests go through RSCodeHttp in the APK (Android
# HttpURLConnection) because many devices ship no curl binary.
# --------------------------------------------------------------------------------------------------
python3 - "$SRC_ABS/native/crates/exthost/src/stores/mod.rs" "$SRC_ABS/native/crates/exthost/src/main_thread_secret_state.rs" "$SRC_ABS/native/crates/exthost/src/request.rs" "$SRC_ABS/native/crates/exthost/Cargo.toml" <<'PY'
from pathlib import Path
import sys

def patch(path, pairs):
    p = Path(path)
    t = p.read_text()
    for old, new in pairs:
        if t.count(new) >= 1:
            print(f"{p.name}: already patched, skipping")
        elif t.count(old) == 1:
            t = t.replace(old, new, 1)
        else:
            raise SystemExit(f"anchor gone in {path}: {old[:60]!r} (count={t.count(old)})")
    p.write_text(t)
    print(f"{p.name}: Android fallbacks added")

patch(sys.argv[1], [(
    '#[cfg(target_os = "windows")]\npub const CURRENT_TARGET_PLATFORM: &str = if cfg!(target_arch = "aarch64") { "win32-arm64" } else { "win32-x64" };',
    '#[cfg(target_os = "windows")]\npub const CURRENT_TARGET_PLATFORM: &str = if cfg!(target_arch = "aarch64") { "win32-arm64" } else { "win32-x64" };\n#[cfg(target_os = "android")]\npub const CURRENT_TARGET_PLATFORM: &str = if cfg!(target_arch = "aarch64") { "linux-arm64" } else { "linux-x64" };',
)])
patch(sys.argv[2], [(
    '#[cfg(target_os = "windows")]\nuse std::io::Error as KeychainError;',
    '#[cfg(target_os = "windows")]\nuse std::io::Error as KeychainError;\n#[cfg(target_os = "android")]\nuse std::io::Error as KeychainError;',
), (
    '    #[cfg(target_os = "macos")]\n    fn accounts(&self) -> Result<Vec<String>, KeychainError> {',
    '    /// The account of every secret, for `secretStorageService.keys()`.\n'
    '    #[cfg(target_os = "android")]\n'
    '    fn accounts(&self) -> Result<Vec<String>, KeychainError> {\n'
    '        match &self.secrets {\n'
    '            Secrets::Memory(secrets) => Ok(secrets.keys().cloned().collect()),\n'
    '            _ => Ok(Vec::new()),\n'
    '        }\n'
    '    }\n\n'
    '    #[cfg(target_os = "macos")]\n'
    '    fn accounts(&self) -> Result<Vec<String>, KeychainError> {',
)])
p = Path(sys.argv[3])
t = p.read_text()
old_mod = '#[cfg(any(target_os = "linux", target_os = "windows"))]\nmod linux;'
old_mod_with_android = '#[cfg(any(target_os = "linux", target_os = "android", target_os = "windows"))]\nmod linux;'
new_mod = old_mod + '\n#[cfg(target_os = "android")]\nmod android;'
if old_mod in t and 'mod android;' not in t:
    t = t.replace(old_mod, new_mod, 1)
elif old_mod_with_android in t:
    t = t.replace(old_mod_with_android, new_mod, 1)
elif 'mod android;' not in t:
    raise SystemExit("request.rs linux module anchor gone")
old_use = '#[cfg(target_os = "linux")]\nuse linux::{lookup_kerberos_authorization, resolve_proxy_with, send};'
old_use_with_android = '#[cfg(any(target_os = "linux", target_os = "android"))]\nuse linux::{lookup_kerberos_authorization, resolve_proxy_with, send};'
if old_use in t and 'use android::' not in t:
    t = t.replace(old_use, old_use + '\n#[cfg(target_os = "android")]\nuse android::{lookup_kerberos_authorization, resolve_proxy_with, send};', 1)
elif old_use_with_android in t:
    t = t.replace(old_use_with_android, old_use + '\n#[cfg(target_os = "android")]\nuse android::{lookup_kerberos_authorization, resolve_proxy_with, send};', 1)
elif 'use android::' not in t:
    raise SystemExit("request.rs linux use anchor gone")
p.write_text(t)
print("request.rs: Android request module wired")

cargo = Path(sys.argv[4])
t = cargo.read_text()
anchor = "[target.'cfg(target_os = \"linux\")'.dependencies]"
if "ndk-context" not in t:
    if anchor not in t:
        raise SystemExit("exthost Cargo.toml linux target deps anchor gone")
    t = t.replace(anchor, "[target.'cfg(target_os = \"android\")'.dependencies]\njni = \"0.21\"\nndk-context = \"0.1\"\n\n" + anchor, 1)
    cargo.write_text(t)
    print("exthost Cargo.toml: Android jni + ndk-context added")
else:
    print("exthost Cargo.toml: Android deps already present")
PY
mkdir -p "$SRC_ABS/native/crates/exthost/src/request"
cp -f "$ADAPTER/exthost/request_android.rs" "$SRC_ABS/native/crates/exthost/src/request/android.rs"
echo "request/android.rs: RSCodeHttp JNI sender copied"
# Android extension installs stream the VSIX to disk through RSCodeHttp.download instead
# of buffering and returning the whole response through JNI (large extensions OOM the
# Java heap). This ports PR #287's extension-download fix onto RSCodeHttp.
python3 - "$SRC_ABS/native/crates/exthost/src/request.rs" "$SRC_ABS/native/crates/exthost/src/stores/vscode.rs" <<'PY'
from pathlib import Path
import sys

request_path, vscode_path = (Path(arg) for arg in sys.argv[1:3])

t = request_path.read_text()
if "pub fn download_to_file(" in t:
    print("request.rs: Android download_to_file already added")
else:
    old = '#[cfg(target_os = "android")]\nuse android::{lookup_kerberos_authorization, resolve_proxy_with, send};'
    new = old + '''

/// Streams an Android GET response straight into `dest` through RSCodeHttp.download (no
/// whole-body buffer in the Java or native heap).
#[cfg(target_os = "android")]
pub fn download_to_file(url: &str, headers: &[(&str, &str)], dest: &std::path::Path) -> anyhow::Result<u16> {
    let proxy = current_session_proxy();
    let authorization = PROXY_AUTHORIZATION.lock().unwrap().clone();
    android::download(url, headers, dest, proxy.as_ref(), authorization.as_deref())
}'''
    if t.count(old) != 1:
        raise SystemExit(f"request.rs android use anchor gone ({t.count(old)})")
    request_path.write_text(t.replace(old, new, 1))
    print("request.rs: Android download_to_file helper added")

t = vscode_path.read_text()
if "#[cfg(target_os = \"android\")]\n    fn get_to_file(" in t:
    print("vscode.rs: Android streamed downloads already added")
else:
    old_get_end = '''        request(&Request { url, method: "GET", headers: &headers, body: None, timeout: Duration::from_secs(60) })
    }
'''
    new_get_end = old_get_end + '''
    /// Android: stream a store GET straight into `dest` (no whole-file buffer in the JNI/Java heap).
    #[cfg(target_os = "android")]
    fn get_to_file(&self, url: &str, accept: &str, dest: &Path) -> anyhow::Result<u16> {
        let plain = |url: &str| url.get(..7).is_some_and(|scheme| scheme.eq_ignore_ascii_case("http://"));
        anyhow::ensure!(is_store_url(url) && (!plain(url) || plain(&self.store.url)), "The store '{}' sent the URL '{url}', which is not https.", self.store.name);
        let [client, agent] = self.headers();
        let headers = [(client.0, client.1.as_str()), (agent.0, agent.1.as_str()), ("Accept", accept), ("Content-Type", "application/json")];
        crate::request::download_to_file(url, &headers, dest)
    }

    /// Android getAsset to a file: the asset's uri, then its fallback uri.
    #[cfg(target_os = "android")]
    fn get_asset_to_file(&self, asset: &Asset, dest: &Path) -> anyhow::Result<()> {
        let first = self.get_to_file(&asset.uri, "*/*", dest);
        match first {
            Ok(200) => Ok(()),
            _ => {
                let _ = std::fs::remove_file(dest);
                let status = self.get_to_file(&asset.fallback_uri, "*/*", dest)?;
                if status != 200 {
                    bail!("Expected 200, got back {status} instead.");
                }
                Ok(())
            }
        }
    }
'''
    if t.count(old_get_end) != 1:
        raise SystemExit(f"vscode.rs get end anchor gone ({t.count(old_get_end)})")
    t = t.replace(old_get_end, new_get_end, 1)

    old_fn = '''    /// `None` is "not verified": `extensions.verifySignature` is off, or the store asks for no signature.
    fn download_and_verify(&self, extension: &GalleryExtension, operation: Operation, folder: &Path, verify_signature: bool) -> anyhow::Result<(PathBuf, Option<VerificationCode>)> {
        let location = download_location(extension, folder)?;
        let vsix = match std::fs::read(&location) {
            Ok(vsix) => vsix,
            Err(_) => {
                let vsix = self.download_vsix(extension, operation).context("Download")?;
                std::fs::write(&location, &vsix)?;
                vsix
            }
        };
        if !verify_signature || self.store.verify == Verify::None {
            return Ok((location, None));
        }
        let (Some(signature), Some(public_key)) = (&extension.signature, &extension.public_key) else {
            return Ok((location, Some(VerificationCode::NotSigned)));
        };
        let code = self.download_signature_and_verify(&vsix, signature, public_key);
        if !matches!(code, Ok(code) if code != VerificationCode::PackageIsInvalidZip && code != VerificationCode::SignatureArchiveIsInvalidZip) {
            let _ = std::fs::remove_file(&location);
        }
        match code? {
            VerificationCode::PackageIsInvalidZip | VerificationCode::SignatureArchiveIsInvalidZip => bail!("{CORRUPT_ZIP_MESSAGE}"),
            code => Ok((location, Some(code))),
        }
    }
'''
    new_fn = '''    /// `None` is "not verified": `extensions.verifySignature` is off, or the store asks for no signature.
    fn download_and_verify(&self, extension: &GalleryExtension, operation: Operation, folder: &Path, verify_signature: bool) -> anyhow::Result<(PathBuf, Option<VerificationCode>)> {
        let location = download_location(extension, folder)?;
        #[cfg(target_os = "android")]
        {
            if !location.is_file() {
                self.download_vsix_to_file(extension, operation, &location).context("Download")?;
            }
            if !verify_signature || self.store.verify == Verify::None {
                return Ok((location, None));
            }
            let (Some(signature), Some(public_key)) = (&extension.signature, &extension.public_key) else {
                return Ok((location, Some(VerificationCode::NotSigned)));
            };
            let vsix = std::fs::read(&location)?;
            let code = self.download_signature_and_verify(&vsix, signature, public_key);
            if !matches!(code, Ok(code) if code != VerificationCode::PackageIsInvalidZip && code != VerificationCode::SignatureArchiveIsInvalidZip) {
                let _ = std::fs::remove_file(&location);
            }
            return match code? {
                VerificationCode::PackageIsInvalidZip | VerificationCode::SignatureArchiveIsInvalidZip => bail!("{CORRUPT_ZIP_MESSAGE}"),
                code => Ok((location, Some(code))),
            };
        }
        #[cfg(not(target_os = "android"))]
        {
            let vsix = match std::fs::read(&location) {
                Ok(vsix) => vsix,
                Err(_) => {
                    let vsix = self.download_vsix(extension, operation).context("Download")?;
                    std::fs::write(&location, &vsix)?;
                    vsix
                }
            };
            if !verify_signature || self.store.verify == Verify::None {
                return Ok((location, None));
            }
            let (Some(signature), Some(public_key)) = (&extension.signature, &extension.public_key) else {
                return Ok((location, Some(VerificationCode::NotSigned)));
            };
            let code = self.download_signature_and_verify(&vsix, signature, public_key);
            if !matches!(code, Ok(code) if code != VerificationCode::PackageIsInvalidZip && code != VerificationCode::SignatureArchiveIsInvalidZip) {
                let _ = std::fs::remove_file(&location);
            }
            match code? {
                VerificationCode::PackageIsInvalidZip | VerificationCode::SignatureArchiveIsInvalidZip => bail!("{CORRUPT_ZIP_MESSAGE}"),
                code => Ok((location, Some(code))),
            }
        }
    }
'''
    if t.count(old_fn) != 1:
        raise SystemExit(f"vscode.rs download_and_verify anchor gone ({t.count(old_fn)})")
    t = t.replace(old_fn, new_fn, 1)

    old_download_to = '''    /// `download(extension, location, InstallOperation.None)`: the VSIX as the gallery serves it, unchecked.
    pub fn download_to(&self, extension: &GalleryExtension, location: &Path) -> anyhow::Result<()> {
        Ok(std::fs::write(location, self.get_asset(&extension.download)?.body)?)
    }
'''
    new_download_to = '''    /// `download(extension, location, InstallOperation.None)`: the VSIX as the gallery serves it, unchecked.
    pub fn download_to(&self, extension: &GalleryExtension, location: &Path) -> anyhow::Result<()> {
        #[cfg(target_os = "android")]
        {
            let _ = std::fs::remove_file(location);
            return self.get_asset_to_file(&extension.download, location);
        }
        #[cfg(not(target_os = "android"))]
        {
            Ok(std::fs::write(location, self.get_asset(&extension.download)?.body)?)
        }
    }

    /// Android downloadVSIX: stream to `location`, two attempts, each checked to be a zip with extension/package.json.
    #[cfg(target_os = "android")]
    fn download_vsix_to_file(&self, extension: &GalleryExtension, operation: Operation, location: &Path) -> anyhow::Result<()> {
        let parameter = match operation {
            Operation::Install => "install",
            Operation::Update => "update",
        };
        let with_parameter = |uri: &str| format!("{uri}{}{parameter}=true", if uri.contains('?') { '&' } else { '?' });
        let asset = Asset { uri: with_parameter(&extension.download.uri), fallback_uri: with_parameter(&extension.download.fallback_uri) };
        let mut last_error = None;
        for _ in 0..2 {
            let _ = std::fs::remove_file(location);
            let check = self.get_asset_to_file(&asset, location).and_then(|()| {
                Archive::open(std::fs::read(location)?)?.entry("extension/package.json").context("extension/package.json not found in zip")?;
                Ok(())
            });
            match check {
                Ok(()) => return Ok(()),
                Err(error) => last_error = Some(error),
            }
        }
        Err(last_error.expect("two attempts ran"))
    }
'''
    if t.count(old_download_to) != 1:
        raise SystemExit(f"vscode.rs download_to anchor gone ({t.count(old_download_to)})")
    t = t.replace(old_download_to, new_download_to, 1)

    old_vsix_fn = "    /// `downloadVSIX`: two attempts, each checked to be a zip with `extension/package.json`.\n    fn download_vsix("
    new_vsix_fn = "    /// `downloadVSIX`: two attempts, each checked to be a zip with `extension/package.json`.\n    #[cfg(not(target_os = \"android\"))]\n    fn download_vsix("
    if t.count(old_vsix_fn) == 1:
        t = t.replace(old_vsix_fn, new_vsix_fn, 1)
    elif new_vsix_fn not in t:
        raise SystemExit("vscode.rs download_vsix signature anchor gone")
    vscode_path.write_text(t)
    print("vscode.rs: Android streamed VSIX downloads added")
PY

# Settings search performance: keep the Settings model across query edits, O(1) key index,
# cached query parsing/filter terms, ASCII filter fast paths.
python3 "$ADAPTER/patch_settings_search.py" "$SRC_ABS"

# exthost runtime: the APK bundles Bun's Android arm64 executable in the native
# library directory (librscode_bun.so); RSCODE_BUN points at it from the shell.
python3 - "$SRC_ABS/native/crates/exthost/src/lib.rs" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
t = p.read_text()
old = '''    pub fn executable(self) -> PathBuf {
        let name = match self {
            Runtime::Bun => "bun",
            Runtime::Node => "node",
        };'''
new = '''    pub fn executable(self) -> PathBuf {
        #[cfg(target_os = "android")]
        if self == Runtime::Bun {
            if let Some(bun) = std::env::var_os("RSCODE_BUN") {
                if !bun.is_empty() {
                    return PathBuf::from(bun);
                }
            }
        }
        let name = match self {
            Runtime::Bun => "bun",
            Runtime::Node => "node",
        };'''
if "RSCODE_BUN" in t:
    print("exthost lib.rs: Android Bun path already patched")
elif t.count(old) == 1:
    p.write_text(t.replace(old, new, 1))
    print("exthost lib.rs: Android Bun path via RSCODE_BUN")
else:
    raise SystemExit(f"exthost lib.rs Runtime::executable anchor gone (count={t.count(old)})")
PY

# --------------------------------------------------------------------------------------------------
# App-crate Android fallbacks: the workbench's per-OS modules (webview, power,
# keyboard layout, clipboard pasteboard, hotkeys, accessibility, diagnostics,
# policy, icons, host window toggles) define their items only for macos/linux/
# windows. Android gets the Linux implementations where they are portable Rust
# (reading /proc, env vars, GPUI clipboard formats) and inert stubs where they are
# desktop-only (webviews, global hotkeys, screen readers, power assertions).
# --------------------------------------------------------------------------------------------------
python3 - "$SRC_ABS/native/crates/app/src" <<'PY'
from pathlib import Path
import sys

src = Path(sys.argv[1])

def patch(rel, pairs):
    p = src / rel
    t = p.read_text()
    for old, new in pairs:
        if t.count(new) >= 1:
            print(f"{rel}: already patched, skipping")
        elif t.count(old) == 1:
            t = t.replace(old, new, 1)
        else:
            raise SystemExit(f"anchor gone in {rel}: {old[:60]!r} (count={t.count(old)})")
    p.write_text(t)
    print(f"{rel}: Android fallbacks added")

# terminal profiles: on Android the default terminal is the backend/Termux shim in $SHELL, not
# the local bash a settings-default profile resolves to on PATH (handled below alongside
# Termux + Proot profile enumeration).

# Touch input: the terminal registers an input handler too, so a tap on it is recognised as a
# text surface (summons the soft keyboard); the workbench input handler routes text to the
# terminal while it has focus and reports the terminal bounds for it.
patch('workbench/terminal_view.rs', [(
    '    fn paint_terminal_pane(&mut self, id: u32, bounds: Bounds<Pixels>, window: &mut Window, cx: &mut Context<Self>) {\n        self.terminal_metrics(window);',
    '    fn paint_terminal_pane(&mut self, id: u32, bounds: Bounds<Pixels>, window: &mut Window, cx: &mut Context<Self>) {\n        self.terminal_metrics(window);\n'
    '        #[cfg(target_os = "android")]\n'
    '        {\n'
    '            let entity = cx.entity();\n'
    '            window.handle_input(&self.terminal_view.focus, gpui::ElementInputHandler::new(bounds, entity), &*cx);\n'
    '        }',
)])
patch('workbench/text_input.rs', [
    (
        '    fn text_for_range(&mut self, range: Range<usize>, adjusted_range: &mut Option<Range<usize>>, window: &mut Window, _: &mut Context<Self>) -> Option<String> {\n        if let Some(id) = self.focused_input(window) {',
        '    fn text_for_range(&mut self, range: Range<usize>, adjusted_range: &mut Option<Range<usize>>, window: &mut Window, _: &mut Context<Self>) -> Option<String> {\n'
        '        #[cfg(target_os = "android")]\n'
        '        if self.terminal_view.focus.is_focused(window) {\n'
        '            *adjusted_range = Some(0..0);\n'
        '            return Some(String::new());\n'
        '        }\n'
        '        if let Some(id) = self.focused_input(window) {',
    ),
    (
        '    fn selected_text_range(&mut self, _: bool, window: &mut Window, _: &mut Context<Self>) -> Option<UTF16Selection> {\n        if let Some(id) = self.focused_input(window) {',
        '    fn selected_text_range(&mut self, _: bool, window: &mut Window, _: &mut Context<Self>) -> Option<UTF16Selection> {\n'
        '        #[cfg(target_os = "android")]\n'
        '        if self.terminal_view.focus.is_focused(window) {\n'
        '            return Some(UTF16Selection { range: 0..0, reversed: false });\n'
        '        }\n'
        '        if let Some(id) = self.focused_input(window) {',
    ),
    (
        '    fn marked_text_range(&self, window: &mut Window, _: &mut Context<Self>) -> Option<Range<usize>> {\n        if let Some(id) = self.focused_input(window) {',
        '    fn marked_text_range(&self, window: &mut Window, _: &mut Context<Self>) -> Option<Range<usize>> {\n'
        '        #[cfg(target_os = "android")]\n'
        '        if self.terminal_view.focus.is_focused(window) {\n'
        '            return None;\n'
        '        }\n'
        '        if let Some(id) = self.focused_input(window) {',
    ),
    (
        '    fn unmark_text(&mut self, window: &mut Window, _: &mut Context<Self>) {\n        if let Some(id) = self.focused_input(window) {',
        '    fn unmark_text(&mut self, window: &mut Window, _: &mut Context<Self>) {\n'
        '        #[cfg(target_os = "android")]\n'
        '        if self.terminal_view.focus.is_focused(window) {\n'
        '            return;\n'
        '        }\n'
        '        if let Some(id) = self.focused_input(window) {',
    ),
    (
        '    fn replace_text_in_range(&mut self, range: Option<Range<usize>>, text: &str, window: &mut Window, cx: &mut Context<Self>) {\n        if let Some(id) = self.focused_input(window) {',
        '    fn replace_text_in_range(&mut self, range: Option<Range<usize>>, text: &str, window: &mut Window, cx: &mut Context<Self>) {\n'
        '        #[cfg(target_os = "android")]\n'
        '        if self.terminal_view.focus.is_focused(window) {\n'
        '            if let Some(instance) = self.terminal_view.active_instance_mut() {\n'
        '                instance.input(text);\n'
        '            }\n'
        '            cx.notify();\n'
        '            return;\n'
        '        }\n'
        '        if let Some(id) = self.focused_input(window) {',
    ),
    (
        '    fn replace_and_mark_text_in_range(&mut self, range: Option<Range<usize>>, new_text: &str, new_selected_range: Option<Range<usize>>, window: &mut Window, cx: &mut Context<Self>) {\n        if let Some(id) = self.focused_input(window) {',
        '    fn replace_and_mark_text_in_range(&mut self, range: Option<Range<usize>>, new_text: &str, new_selected_range: Option<Range<usize>>, window: &mut Window, cx: &mut Context<Self>) {\n'
        '        #[cfg(target_os = "android")]\n'
        '        if self.terminal_view.focus.is_focused(window) {\n'
        '            self.replace_text_in_range(range, new_text, window, cx);\n'
        '            return;\n'
        '        }\n'
        '        if let Some(id) = self.focused_input(window) {',
    ),
    (
        '    fn bounds_for_range(&mut self, range: Range<usize>, _: Bounds<Pixels>, window: &mut Window, _: &mut Context<Self>) -> Option<Bounds<Pixels>> {\n        if let Some(id) = self.focused_input(window) {\n            return self.input_bounds_for_range(id, range);\n        }',
        '    fn bounds_for_range(&mut self, range: Range<usize>, element_bounds: Bounds<Pixels>, window: &mut Window, _: &mut Context<Self>) -> Option<Bounds<Pixels>> {\n'
        '        #[cfg(target_os = "android")]\n'
        '        if self.terminal_view.focus.is_focused(window) {\n'
        '            return std::mem::take(&mut self.allow_terminal_soft_input).then_some(element_bounds);\n'
        '        }\n'
        '        if let Some(id) = self.focused_input(window) {\n'
        '            #[cfg(target_os = "android")]\n'
        '            {\n'
        '                let _ = (id, &range);\n'
        '                return Some(element_bounds);\n'
        '            }\n'
        '            #[cfg(not(target_os = "android"))]\n'
        '            {\n'
        '                let _ = &element_bounds;\n'
        '                return self.input_bounds_for_range(id, range);\n'
        '            }\n'
        '        }\n'
        '        #[cfg(target_os = "android")]\n'
        '        #[allow(unreachable_code)]\n'
        '        {\n'
        '            let _ = &range;\n'
        '            return std::mem::take(&mut self.allow_editor_soft_input).then_some(element_bounds);\n'
        '        }',
    ),
])

# Soft-input origin gating, IME caret reveal, friendly Termux tab title, and responsive menubar overflow.
patch('workbench.rs', [
    (
        '    /// The custom menu bar\'s focus state.\n    menubar_focus: menubar::MenubarFocus,',
        '    /// The custom menu bar\'s focus state.\n    menubar_focus: menubar::MenubarFocus,\n'
        '    #[cfg(target_os = "android")]\n'
        '    allow_editor_soft_input: bool,\n'
        '    #[cfg(target_os = "android")]\n'
        '    allow_terminal_soft_input: bool,',
    ),
    (
        '            menubar_focus: Default::default(),',
        '            menubar_focus: Default::default(),\n'
        '            #[cfg(target_os = "android")]\n'
        '            allow_editor_soft_input: false,\n'
        '            #[cfg(target_os = "android")]\n'
        '            allow_terminal_soft_input: false,',
    ),
    (
        '        let left = if OS == Os::Windows && !auxiliary && command_center_visible {',
        '        let left = if (OS == Os::Windows && command_center_visible || cfg!(target_os = "android")) && !auxiliary {',
    ),
])
# Window close and "open a folder in this window" (relaunch): the window's extension host
# session ends when the workbench entity is released, and the next window opens only after
# that. On Android something keeps the released window's workbench alive (traced on a device:
# the platform window is dropped, the relaunch waits, the release never comes), so the session
# never ends, the next window never opens and the app looks frozen. End the session when the
# window is removed instead: on desktop the release follows the removal at once, so this is the
# same order of events. Pairs with `impl Drop for AndroidWindow` (vendor/gpui_android/window.rs).
patch('workbench/lifecycle.rs', [
    ('    pub(super) session_ended: Option<oneshot::Receiver<()>>,\n',
     '    pub(super) session_ended: Option<oneshot::Receiver<()>>,\n'
     '    /// Android: ends the extension host session when the window is removed (host.rs).\n'
     '    #[cfg(target_os = "android")]\n'
     '    pub(super) end_session: Option<Box<dyn FnOnce()>>,\n'),
    ('            workbench.remove_auxiliary_windows(cx);\n            window.remove_window();\n',
     '            workbench.remove_auxiliary_windows(cx);\n'
     '            #[cfg(target_os = "android")]\n'
     '            if let Some(end_session) = workbench.lifecycle.end_session.take() {\n'
     '                end_session();\n'
     '            }\n'
     '            window.remove_window();\n'),
])
patch('workbench/host.rs', [
    ('    pub fn watch_session_end(&mut self, shutdown: HostShutdown, ended: oneshot::Receiver<()>, cx: &mut Context<Self>) {\n        if let Some(previous) = self.lifecycle.host_shutdown.replace(shutdown) {\n',
     '    pub fn watch_session_end(&mut self, shutdown: HostShutdown, ended: oneshot::Receiver<()>, cx: &mut Context<Self>) {\n'
     '        #[cfg(target_os = "android")]\n'
     '        {\n'
     '            let host = shutdown.clone();\n'
     '            self.lifecycle.end_session = Some(Box::new(move || host.close()));\n'
     '        }\n'
     '        if let Some(previous) = self.lifecycle.host_shutdown.replace(shutdown) {\n'),
])
# Frosted glass (menus, pickers, hovers): the blur behind the 80% surface exists only on Metal
# (gpui Window::paint_backdrop_blur); elsewhere the surface is painted unblurred, and on a phone
# the page behind shows through menus clearly enough to make them hard to read. Android paints
# the solid surface, as with "workbench.reduceTransparency": "on".
patch('workbench/quick_input_view.rs', [(
    '    pub(super) fn frosted_glass_enabled(&self) -> bool {\n        self.setting("workbench.modernUIFrostedGlass") != false\n',
    '    pub(super) fn frosted_glass_enabled(&self) -> bool {\n        !cfg!(target_os = "android")\n            && self.setting("workbench.modernUIFrostedGlass") != false\n',
)])
# macOS wording off macOS: these three always used the Mac text, where upstream picks by OS
# (windowActions.ts `openRecentPlaceholder`, walkThroughPart.ts `UILabelProvider.modifierLabels[OS]`),
# so Android showed "hold Cmd-key", "\u2318Enter" and \u2318/\u2325 in the walkthrough.
patch('workbench/workspace_actions.rs', [(
    '        input.placeholder = Some(crate::nls::localize_key(Some("vs/workbench/browser/actions/windowActions#openRecentPlaceholderMac"), "Select to open (hold Cmd-key to force new window or Option-key for same window)").into_owned());\n',
    '        input.placeholder = Some(match crate::keybindings::OS {\n'
    '            crate::keybindings::Os::Macintosh => crate::nls::localize_key(Some("vs/workbench/browser/actions/windowActions#openRecentPlaceholderMac"), "Select to open (hold Cmd-key to force new window or Option-key for same window)").into_owned(),\n'
    '            _ => crate::nls::localize_key(Some("vs/workbench/browser/actions/windowActions#openRecentPlaceholder"), "Select to open (hold Ctrl-key to force new window or Alt-key for same window)").into_owned(),\n'
    '        });\n',
)])
patch('workbench/workspace_trust_editor.rs', [(
    '.italic().child("\\u{2318}Enter"));\n',
    '.italic().child(if matches!(crate::keybindings::OS, crate::keybindings::Os::Macintosh) { "\\u{2318}Enter" } else { "Ctrl+Enter" }));\n',
)])
patch('workbench/walkthrough_part.rs', [(
    '        let modifier = match self.setting(MULTI_CURSOR_MODIFIER.key) == json!("ctrlCmd") {\n'
    '            true => "\\u{2318}",\n'
    '            false => "\\u{2325}",\n'
    '        };\n',
    '        let mac = matches!(crate::keybindings::OS, crate::keybindings::Os::Macintosh);\n'
    '        let modifier = match (self.setting(MULTI_CURSOR_MODIFIER.key) == json!("ctrlCmd"), mac) {\n'
    '            (true, true) => "\\u{2318}",\n'
    '            (false, true) => "\\u{2325}",\n'
    '            (true, false) => "Ctrl",\n'
    '            (false, false) => "Alt",\n'
    '        };\n',
)])
# Fonts: Android ships DroidSansMono (not Menlo/DejaVu), and gpui_android loads the mono faces;
# name them in the monospace fallback list so editor/terminal family resolution finds a real
# monospace face instead of falling back to Roboto (proportional; broken terminal cells).
patch('workbench/editor_view/font_info.rs', [(
    'const MONOSPACE_FAMILIES: &[&str] = if cfg!(target_os = "linux") {\n    LINUX_MONOSPACE_FAMILIES\n} else if cfg!(target_os = "windows") {\n    &["Consolas", "Courier New"]\n} else {\n    &[EDITOR_FONT]\n};\nconst LINUX_MONOSPACE_FAMILIES: &[&str] = &["DejaVu Sans Mono", "Liberation Mono", "Noto Sans Mono", "Ubuntu Mono", "Droid Sans Mono"];',
    'const MONOSPACE_FAMILIES: &[&str] = if cfg!(target_os = "linux") {\n    LINUX_MONOSPACE_FAMILIES\n} else if cfg!(target_os = "android") {\n    ANDROID_MONOSPACE_FAMILIES\n} else if cfg!(target_os = "windows") {\n    &["Consolas", "Courier New"]\n} else {\n    &[EDITOR_FONT]\n};\nconst LINUX_MONOSPACE_FAMILIES: &[&str] = &["DejaVu Sans Mono", "Liberation Mono", "Noto Sans Mono", "Ubuntu Mono", "Droid Sans Mono"];\nconst ANDROID_MONOSPACE_FAMILIES: &[&str] = &["Droid Sans Mono", "Roboto Mono", "Noto Sans Mono", "Cutive Mono", "Menlo"];',
)])
patch('workbench/editor_view.rs', [
    (
        '                    ).on_mouse_down(\n'
        '                        MouseButton::Left,\n'
        '                        cx.listener(|workbench, event: &MouseDownEvent, window, cx| {\n'
        '                            window.focus(&workbench.editor_focus, cx);',
        '                    ).on_mouse_down(\n'
        '                        MouseButton::Left,\n'
        '                        cx.listener(|workbench, event: &MouseDownEvent, window, cx| {\n'
        '                            #[cfg(target_os = "android")]\n'
        '                            { workbench.allow_editor_soft_input = true; }\n'
        '                            window.focus(&workbench.editor_focus, cx);',
    ),
    (
        '                    .on_mouse_down(MouseButton::Left, cx.listener(move |workbench, event: &MouseDownEvent, window, cx| {\n'
        '                        // The empty area under the lines (CONTENT_EMPTY) has its own press.\n'
        '                        cx.stop_propagation();\n'
        '                        if !workbench.row_line_active(model_id, index) {\n'
        '                            return;\n'
        '                        }\n'
        '                        window.focus(&workbench.editor_focus, cx);',
        '                    .on_mouse_down(MouseButton::Left, cx.listener(move |workbench, event: &MouseDownEvent, window, cx| {\n'
        '                        // The empty area under the lines (CONTENT_EMPTY) has its own press.\n'
        '                        cx.stop_propagation();\n'
        '                        if !workbench.row_line_active(model_id, index) {\n'
        '                            return;\n'
        '                        }\n'
        '                        #[cfg(target_os = "android")]\n'
        '                        { workbench.allow_editor_soft_input = true; }\n'
        '                        window.focus(&workbench.editor_focus, cx);',
    ),
    (
        '                if workbench.quick_diffs.hovered_glyph == Some((model_id, index)) || !workbench.row_line_active(model_id, index) {\n'
        '                    return;\n'
        '                }\n'
        '                window.focus(&workbench.editor_focus, cx);',
        '                if workbench.quick_diffs.hovered_glyph == Some((model_id, index)) || !workbench.row_line_active(model_id, index) {\n'
        '                    return;\n'
        '                }\n'
        '                #[cfg(target_os = "android")]\n'
        '                { workbench.allow_editor_soft_input = true; }\n'
        '                window.focus(&workbench.editor_focus, cx);',
    ),
    (
        '    fn editor_laid_out_inner(&mut self, viewport: Viewport, minimap: Option<(MinimapLayoutInfo, f64)>, window: Option<(EditorMetrics, &mut Window)>) -> bool {\n'
        '        let resized = self.editors.viewport != viewport;\n',
        '    fn editor_laid_out_inner(&mut self, viewport: Viewport, minimap: Option<(MinimapLayoutInfo, f64)>, window: Option<(EditorMetrics, &mut Window)>) -> bool {\n'
        '        let prev_height = self.editors.viewport.height;\n'
        '        let resized = self.editors.viewport != viewport;\n',
    ),
    (
        '        if let Some(editor) = self.editors.active_mut()\n'
        '            && let Some(line) = editor.reveal_after_layout.take()\n'
        '        {\n'
        '            editor.reveal_range(line, line, VerticalReveal::CenterIfOutsideViewport, viewport);\n'
        '        }',
        '        if let Some(editor) = self.editors.active_mut()\n'
        '            && let Some(line) = editor.reveal_after_layout.take()\n'
        '        {\n'
        '            editor.reveal_range(line, line, VerticalReveal::CenterIfOutsideViewport, viewport);\n'
        '        } else if cfg!(target_os = "android") && prev_height > 0. && viewport.height < prev_height\n'
        '            && let Some(editor) = self.editors.active_mut()\n'
        '        {\n'
        '            let caret = editor.selection().head;\n'
        '            editor.reveal_range(caret, caret, VerticalReveal::CenterIfOutsideViewport, viewport);\n'
        '        }',
    ),
])
patch('workbench/terminal_view.rs', [
    (
        '    fn terminal_mouse_down(&mut self, id: u32, event: &MouseDownEvent, window: &mut Window, cx: &mut Context<Self>) {\n'
        '        self.terminal_view.set_active(id);\n'
        '        // terminalSuggestAddon.ts: a click in the terminal hides the widget.\n'
        '        self.hide_terminal_suggest(false);\n'
        '        window.focus(&self.terminal_view.focus, cx);',
        '    fn terminal_mouse_down(&mut self, id: u32, event: &MouseDownEvent, window: &mut Window, cx: &mut Context<Self>) {\n'
        '        #[cfg(target_os = "android")]\n'
        '        if event.button == MouseButton::Left {\n'
        '            self.allow_terminal_soft_input = true;\n'
        '        }\n'
        '        self.terminal_view.set_active(id);\n'
        '        // terminalSuggestAddon.ts: a click in the terminal hides the widget.\n'
        '        self.hide_terminal_suggest(false);\n'
        '        window.focus(&self.terminal_view.focus, cx);',
    ),
])
patch('terminal.rs', [
    (
        '        let name = if cfg!(windows) { launch.executable.file_stem() } else { launch.executable.file_name() };\n'
        '        let process_title = name.map(|name| name.to_string_lossy().into_owned()).unwrap_or_default();',
        '        let name = if cfg!(windows) { launch.executable.file_stem() } else { launch.executable.file_name() };\n'
        '        let mut process_title = name.map(|name| name.to_string_lossy().into_owned()).unwrap_or_default();\n'
        '        #[cfg(target_os = "android")]\n'
        '        if process_title.contains("librscode_termux_shell") {\n'
        '            process_title = "Termux".into();\n'
        '        }',
    ),
])
# Upstream v1.151.0.6 includes native responsive menubar overflow (overflow_start / container_query);
# workbench.rs enables that branch on Android above.
patch('workbench/context_menu.rs', [
    (
        '    pub(super) origin: Point<Pixels>,\n'
        '    pub(super) width: f32,\n'
        '    pub(super) focused: Option<usize>,\n'
        '    pub(super) parent: Option<usize>,',
        '    pub(super) origin: Point<Pixels>,\n'
        '    pub(super) width: f32,\n'
        '    pub(super) max_height: f32,\n'
        '    pub(super) focused: Option<usize>,\n'
        '    pub(super) parent: Option<usize>,\n'
        '    pub(super) scroll: gpui::ScrollHandle,',
    ),
    (
        '        let viewport = window.viewport_size();\n'
        '        let origin = layout2d(Size { width: f32::from(viewport.width), height: f32::from(viewport.height) }, Size { width, height: menu_height(&actions) }, anchor_rect(anchor), LayoutAnchorPosition::Before, horizontal);',
        '        let viewport = window.viewport_size();\n'
        '        let (vw, vh) = (f32::from(viewport.width), f32::from(viewport.height));\n'
        '        let anchor_box = anchor_rect(anchor);\n'
        '        let below = vh - (anchor_box.origin.y + anchor_box.size.height) - 4.;\n'
        '        let above = anchor_box.origin.y - 4.;\n'
        '        let max_fit = below.max(above).max(160.).min((vh - 8.).max(120.));\n'
        '        let origin = layout2d(Size { width: vw, height: vh }, Size { width, height: menu_height(&actions).min(max_fit) }, anchor_box, LayoutAnchorPosition::Before, horizontal);\n'
        '        let max_height = (vh - f32::from(origin.y) - 4.).max(120.);',
    ),
    (
        '            levels: vec![MenuLevel { actions, origin, width, focused: None, parent: None }],',
        '            levels: vec![MenuLevel { actions, origin, width, max_height, focused: None, parent: None, scroll: gpui::ScrollHandle::new() }],',
    ),
    (
        '        let level = &mut menu.levels[0];\n'
        '        let labels = level.actions.iter().filter_map(|action| match action {\n'
        '            MenuAction::Command { title, .. } => Some(text_width(&mnemonic_menu_label(title), window)),\n'
        '            _ => None,\n'
        '        });\n'
        '        level.width = labels.fold(0., f32::max) + 2. * REACTION_LABEL_PADDING + 2. * ITEM_MARGIN + 2.;\n'
        '        let viewport = window.viewport_size();\n'
        '        let viewport = Size { width: f32::from(viewport.width), height: f32::from(viewport.height) };\n'
        '        level.origin = layout2d(viewport, Size { width: level.width, height: menu_height(&level.actions) }, anchor_rect(anchor), LayoutAnchorPosition::Before, LayoutAnchorPosition::Before);',
        '        let level = &mut menu.levels[0];\n'
        '        let labels = level.actions.iter().filter_map(|action| match action {\n'
        '            MenuAction::Command { title, .. } => Some(text_width(&mnemonic_menu_label(title), window)),\n'
        '            _ => None,\n'
        '        });\n'
        '        level.width = labels.fold(0., f32::max) + 2. * REACTION_LABEL_PADDING + 2. * ITEM_MARGIN + 2.;\n'
        '        let viewport = window.viewport_size();\n'
        '        let viewport = Size { width: f32::from(viewport.width), height: f32::from(viewport.height) };\n'
        '        level.origin = layout2d(viewport, Size { width: level.width, height: menu_height(&level.actions).min((viewport.height - 8.).max(120.)) }, anchor_rect(anchor), LayoutAnchorPosition::Before, LayoutAnchorPosition::Before);\n'
        '        level.max_height = (viewport.height - f32::from(level.origin.y) - 4.).max(120.);',
    ),
    (
        '        let item_top: f32 = parent.actions[..index].iter().map(row_height).sum();\n'
        '        // The entry box: the item\'s row across the menu, grown by the bar\'s padding above and below.\n'
        '        let entry = Bounds {\n'
        '            origin: point(f32::from(parent.origin.x) + 1., f32::from(parent.origin.y) + 1. + item_top),\n'
        '            size: Size { width: parent.width - 2., height: ITEM_HEIGHT + 2. * BAR_PADDING },\n'
        '        };\n'
        '        let viewport = window.viewport_size();\n'
        '        let viewport = Size { width: f32::from(viewport.width), height: f32::from(viewport.height) };\n'
        '        let origin = submenu_layout(viewport, size, entry);\n'
        '        let focused = if select_first { focus_next(&actions, actions.len() - 1) } else { None };\n'
        '        menu.levels.truncate(level + 1);\n'
        '        menu.levels.push(MenuLevel { actions, origin, width: size.width, focused, parent: Some(index) });',
        '        let scroll_y = f32::from(parent.scroll.offset().y);\n'
        '        let item_top: f32 = parent.actions[..index].iter().map(row_height).sum::<f32>() + scroll_y;\n'
        '        // The entry box: the item\'s row across the menu, grown by the bar\'s padding above and below.\n'
        '        let entry = Bounds {\n'
        '            origin: point(f32::from(parent.origin.x) + 1., f32::from(parent.origin.y) + 1. + item_top),\n'
        '            size: Size { width: parent.width - 2., height: ITEM_HEIGHT + 2. * BAR_PADDING },\n'
        '        };\n'
        '        let viewport = window.viewport_size();\n'
        '        let viewport = Size { width: f32::from(viewport.width), height: f32::from(viewport.height) };\n'
        '        let fit_size = Size { width: size.width, height: size.height.min((viewport.height - 8.).max(120.)) };\n'
        '        let origin = submenu_layout(viewport, fit_size, entry);\n'
        '        let max_height = (viewport.height - f32::from(origin.y) - 4.).max(120.);\n'
        '        let focused = if select_first { focus_next(&actions, actions.len() - 1) } else { None };\n'
        '        menu.levels.truncate(level + 1);\n'
        '        menu.levels.push(MenuLevel { actions, origin, width: size.width, max_height, focused, parent: Some(index), scroll: gpui::ScrollHandle::new() });',
    ),
    (
        '        root.origin = layout2d_beside(viewport, Size { width: root.width, height: menu_height(&root.actions) }, anchor_rect(anchor));',
        '        let fit_h = menu_height(&root.actions).min((viewport.height - 8.).max(120.));\n'
        '        root.origin = layout2d_beside(viewport, Size { width: root.width, height: fit_h }, anchor_rect(anchor));\n'
        '        root.max_height = (viewport.height - f32::from(root.origin.y) - 4.).max(120.);',
    ),
    (
        '            // `min-width: 160px` holds for the content box, inside the 1px border.\n'
        '            .when(!menu.reaction_picker, |panel| panel.min_w(px(MIN_WIDTH + 2.)))\n'
        '            .py(px(BAR_PADDING))\n'
        '            .rounded(px(RADIUS))',
        '            // `min-width: 160px` holds for the content box, inside the 1px border.\n'
        '            .when(!menu.reaction_picker, |panel| panel.min_w(px(MIN_WIDTH + 2.)))\n'
        '            .max_h(px(open.max_height))\n'
        '            .rounded(px(RADIUS))',
    ),
    (
        '            .on_modifiers_changed(cx.listener(|workbench, event: &ModifiersChangedEvent, _, cx| {\n'
        '                if let Some(menu) = workbench.context_menu.as_mut() {\n'
        '                    menu.alt = event.modifiers.alt;\n'
        '                    cx.notify();\n'
        '                }\n'
        '            }))\n'
        '            .children(rows);',
        '            .on_modifiers_changed(cx.listener(|workbench, event: &ModifiersChangedEvent, _, cx| {\n'
        '                if let Some(menu) = workbench.context_menu.as_mut() {\n'
        '                    menu.alt = event.modifiers.alt;\n'
        '                    cx.notify();\n'
        '                }\n'
        '            }))\n'
        '            .child(\n'
        '                div()\n'
        '                    .id(("context-menu-scroll", level))\n'
        '                    .max_h(px((open.max_height - 2.).max(40.)))\n'
        '                    .overflow_y_scroll()\n'
        '                    .track_scroll(&open.scroll)\n'
        '                    .py(px(BAR_PADDING))\n'
        '                    .children(rows),\n'
        '            );',
    ),
])
patch('workbench/part_grid.rs', [
    (
        '        let highlight_inset = if vertical && !compact { super::layout::CARD_MARGIN } else { 0. };\n'
        '        let element = div()\n'
        '            .id(id)\n'
        '            .absolute()\n'
        '            .left(px(x))\n'
        '            .top(px(y))\n'
        '            .w(px(width))\n'
        '            .h(px(height))\n'
        '            // sashHandles.css: compact cards meet edge to edge, without grips.\n'
        '            .when(!active && !compact && !self.part_grid.grippers_hidden, |element| element.child(self.sash_gripper(vertical, width, height)))\n'
        '            .children(self.sash_highlight(id, active, div().absolute().top_0().left_0().right_0().bottom(px(highlight_inset)).rounded(px(self.sash_hover_size() / 2.))));',
        '        let highlight_inset = if vertical && !compact { super::layout::CARD_MARGIN } else { 0. };\n'
        '        let touch_pad = if cfg!(target_os = "android") { 8. } else { 0. };\n'
        '        let (hx, hy, hw, hh, ix, iy) = if vertical {\n'
        '            (x - touch_pad, y, width + 2. * touch_pad, height, touch_pad, 0.)\n'
        '        } else {\n'
        '            (x, y - touch_pad, width, height + 2. * touch_pad, 0., touch_pad)\n'
        '        };\n'
        '        let visual = div()\n'
        '            .absolute()\n'
        '            .left(px(ix))\n'
        '            .top(px(iy))\n'
        '            .w(px(width))\n'
        '            .h(px(height))\n'
        '            // sashHandles.css: compact cards meet edge to edge, without grips.\n'
        '            .when(!active && !compact && !self.part_grid.grippers_hidden, |element| element.child(self.sash_gripper(vertical, width, height)))\n'
        '            .children(self.sash_highlight(id, active, div().absolute().top_0().left_0().right_0().bottom(px(highlight_inset)).rounded(px(self.sash_hover_size() / 2.))));\n'
        '        let element = div().id(id).absolute().left(px(hx)).top(px(hy)).w(px(hw)).h(px(hh)).child(visual);',
    ),
])

# webview: real Android WebView overlay (patched + copied after this python block).

# power: inert assertions, no idle/battery/thermal signals, no watchers
patch('power.rs', [(
    '#[cfg(target_os = "windows")]\npub use windows::{animations_disabled, high_contrast, on_battery_power, screen_reader, system_idle_time, thermal_state, watch, watch_accessibility_display};',
    '#[cfg(target_os = "windows")]\npub use windows::{animations_disabled, high_contrast, on_battery_power, screen_reader, system_idle_time, thermal_state, watch, watch_accessibility_display};\n'
    '#[cfg(target_os = "android")]\n'
    'pub struct Assertion;\n'
    '#[cfg(target_os = "android")]\n'
    'fn screen_locked() -> bool {\n'
    '    false\n'
    '}\n'
    '#[cfg(target_os = "android")]\n'
    'fn create_assertion(_blocker_type: &str) -> Option<Assertion> {\n'
    '    None\n'
    '}\n'
    '#[cfg(target_os = "android")]\n'
    'fn release_assertion(_assertion: Assertion) {}\n'
    '#[cfg(target_os = "android")]\n'
    'pub fn system_idle_time() -> u64 {\n'
    '    0\n'
    '}\n'
    '#[cfg(target_os = "android")]\n'
    'pub fn thermal_state() -> &\'static str {\n'
    '    "nominal"\n'
    '}\n'
    '#[cfg(target_os = "android")]\n'
    'pub fn on_battery_power() -> bool {\n'
    '    false\n'
    '}\n'
    '#[cfg(target_os = "android")]\n'
    'pub fn animations_disabled() -> bool {\n'
    '    false\n'
    '}\n'
    '#[cfg(target_os = "android")]\n'
    'pub fn watch(_events: futures::channel::mpsc::UnboundedSender<PowerEvent>) {}\n'
    '#[cfg(target_os = "android")]\n'
    'pub fn watch_accessibility_display(_changed: futures::channel::mpsc::UnboundedSender<()>) {}',
)])

# keyboard layout: no X11/Wayland layout source on Android (soft keyboard reports its own events)
patch('keyboard_layout.rs', [(
    '#[cfg(target_os = "windows")]\npub use windows::{current_key_event, current_layout_info, current_raw_mapping, virtual_key};',
    '#[cfg(target_os = "windows")]\npub use windows::{current_key_event, current_layout_info, current_raw_mapping, virtual_key};\n'
    '#[cfg(target_os = "android")]\n'
    'pub fn current_layout_info() -> Value {\n'
    '    Value::Null\n'
    '}\n'
    '#[cfg(target_os = "android")]\n'
    'pub fn current_raw_mapping() -> Value {\n'
    '    serde_json::json!({})\n'
    '}\n'
    '#[cfg(target_os = "android")]\n'
    'pub fn current_key_event() -> Option<KeyEvent> {\n'
    '    None\n'
    '}',
)])

# clipboard: the Linux pasteboard (GPUI clipboard formats) is portable to Android
patch('clipboard.rs', [(
    '#[cfg(all(not(test), target_os = "linux"))]\nmod pasteboard {',
    '#[cfg(all(not(test), any(target_os = "linux", target_os = "android")))]\nmod pasteboard {',
)])

# system-wide hotkeys: no global-shortcut registration on Android
patch('system_wide_keybindings.rs', [(
    '#[cfg(target_os = "windows")]\npub use windows::HotKeys;',
    '#[cfg(target_os = "windows")]\npub use windows::HotKeys;\n'
    '#[cfg(target_os = "android")]\n'
    'pub struct HotKeys;\n'
    '#[cfg(target_os = "android")]\n'
    'impl HotKeys {\n'
    '    pub fn new(_presses: futures::channel::mpsc::UnboundedSender<u32>) -> HotKeys {\n'
    '        HotKeys\n'
    '    }\n\n'
    '    pub fn accelerator(&self, _id: u32) -> Option<&str> {\n'
    '        None\n'
    '    }\n'
    '}\n'
    '#[cfg(target_os = "android")]\n'
    'impl ShortcutRegistry for HotKeys {\n'
    '    fn register(&mut self, _binding: &Candidate) -> bool {\n'
    '        false\n'
    '    }\n\n'
    '    fn unregister(&mut self, _accelerator: &str) {}\n'
    '}',
)])

# accessibility: no screen reader / assistive-app watching on Android
patch('workbench/accessibility.rs', [
    ('#[cfg(target_os = "windows")]\npub(crate) fn watch_assistive_apps(_cx: &mut gpui::App) {}',
     '#[cfg(any(target_os = "windows", target_os = "android"))]\npub(crate) fn watch_assistive_apps(_cx: &mut gpui::App) {}'),
    ('#[cfg(target_os = "windows")]\npub(crate) fn screen_reader_running() -> bool {',
     '#[cfg(target_os = "android")]\npub(crate) fn screen_reader_running() -> bool {\n    false\n}\n\n#[cfg(target_os = "windows")]\npub(crate) fn screen_reader_running() -> bool {'),
])

# diagnostics: Linux machine() reads /proc (portable); load averages from /proc/loadavg
p = src / 'diagnostics.rs'
t = p.read_text()
old = '#[cfg(target_os = "linux")]\npub fn machine() -> Machine {'
new = '#[cfg(any(target_os = "linux", target_os = "android"))]\npub fn machine() -> Machine {'
if t.count(old) == 1:
    t = t.replace(old, new, 1)
elif t.count(new) != 1:
    raise SystemExit(f"diagnostics.rs machine() anchor gone (count={t.count(old)})")
old = '#[cfg(unix)]\nfn load_average() -> [f64; 3] {'
new = '#[cfg(all(unix, not(target_os = "android")))]\nfn load_average() -> [f64; 3] {'
if t.count(old) == 1:
    t = t.replace(old, new, 1)
elif t.count(new) != 1:
    raise SystemExit(f"diagnostics.rs load_average anchor gone (count={t.count(old)})")
anchor = '#[cfg(all(unix, not(target_os = "android")))]'
add = ('#[cfg(target_os = "android")]\n'
       'fn load_average() -> [f64; 3] {\n'
       '    std::fs::read_to_string("/proc/loadavg").map_or([0.; 3], |text| {\n'
       '        let mut values = [0f64; 3];\n'
       '        for (i, part) in text.split_whitespace().take(3).enumerate() {\n'
       '            values[i] = part.parse().unwrap_or(0.);\n'
       '        }\n'
       '        values\n'
       '    })\n'
       '}\n\n')
if '#[cfg(target_os = "android")]\nfn load_average()' not in t:
    t = t.replace(anchor, add + anchor, 1)
p.write_text(t)
print("diagnostics.rs: Android fallbacks added")

# nls locale: Linux env-var chain is right for Android too
patch('nls.rs', [(
    '#[cfg(target_os = "linux")]\nfn os_locale() -> String {',
    '#[cfg(any(target_os = "linux", target_os = "android"))]\nfn os_locale() -> String {',
)])

# settings import: Android user data lives under ~/.config like Linux XDG
patch('settings_import.rs', [(
    '#[cfg(target_os = "linux")]\n    let support = home.join(".config");',
    '#[cfg(any(target_os = "linux", target_os = "android"))]\n    let support = home.join(".config");',
)])

# process explorer memory total: sysconf works on Android libc
patch('workbench/process_explorer.rs', [(
    '#[cfg(target_os = "linux")]\n        // SAFETY: sysconf takes a name constant; no pointers pass.',
    '#[cfg(any(target_os = "linux", target_os = "android"))]\n        // SAFETY: sysconf takes a name constant; no pointers pass.',
)])

# shell command script path: Linux layout
patch('workbench/shell_command.rs', [(
    '#[cfg(target_os = "linux")]\nfn shell_script(app_root: &Path) -> PathBuf {',
    '#[cfg(any(target_os = "linux", target_os = "android"))]\nfn shell_script(app_root: &Path) -> PathBuf {',
)])

# metered connection: no watcher on Android (no-op registration)
patch('metered_connection.rs', [(
    "/// Chromium on Windows (network_cost_change_notifier_win.cc): `INetworkCostManager`'s machine-wide cost, metered",
    "#[cfg(target_os = \"android\")]\npub fn watch(_updates: UnboundedSender<bool>) {}\n\n/// Chromium on Windows (network_cost_change_notifier_win.cc): `INetworkCostManager`'s machine-wide cost, metered",
)])

# policy: no managed-policy watcher on Android; values stay unset
patch('policy.rs', [
    ('#[cfg(target_os = "windows")]\npub use windows::{WATCHED_PATH, watch_policy_changes};',
     '#[cfg(target_os = "windows")]\npub use windows::{WATCHED_PATH, watch_policy_changes};\n'
     '#[cfg(target_os = "android")]\n'
     'pub const WATCHED_PATH: &str = "";\n'
     '#[cfg(target_os = "android")]\n'
     'pub fn watch_policy_changes(_path: &str, _on_change: impl Fn() + Send + \'static) {}'),
    ('        #[cfg(target_os = "windows")]\n        let value = windows::read_policy(&name, kind);',
     '        #[cfg(target_os = "windows")]\n        let value = windows::read_policy(&name, kind);\n'
     '        #[cfg(target_os = "android")]\n'
     '        let value = None::<Value>;'),
])

# product: bundled-app suffix on Android (never bundled; checkout layout)
patch('product.rs', [(
    '#[cfg(any(target_os = "linux", target_os = "windows"))]\npub const BUNDLED_APP: &str = "resources/app";',
    '#[cfg(any(target_os = "linux", target_os = "windows"))]\npub const BUNDLED_APP: &str = "resources/app";\n'
    '#[cfg(target_os = "android")]\n'
    'pub const BUNDLED_APP: &str = "resources/app";',
)])

# update install: no bundle concept on Android
patch('update/install.rs', [(
    '#[cfg(any(target_os = "linux", target_os = "windows"))]\npub fn running_bundle() -> Option<PathBuf> {',
    '#[cfg(target_os = "android")]\npub fn running_bundle() -> Option<PathBuf> {\n    None\n}\n\n'
    '#[cfg(any(target_os = "linux", target_os = "windows"))]\npub fn running_bundle() -> Option<PathBuf> {',
)])

# main: no bundled-resources dir on Android (checkout/VSCODE_SRC layout via env)
patch('main.rs', [(
    '    #[cfg(any(target_os = "linux", target_os = "windows"))]\n    let bundled = std::env::current_exe()?.parent().map(|root| root.join("resources/app"));',
    '    #[cfg(any(target_os = "linux", target_os = "windows"))]\n    let bundled = std::env::current_exe()?.parent().map(|root| root.join("resources/app"));\n'
    '    #[cfg(target_os = "android")]\n    let bundled: Option<PathBuf> = None;',
)])

# app icon: Linux/Windows arms (no-op image/logo/set) cover Android
p = src / 'app_icon.rs'
t = p.read_text()
n_old = t.count('#[cfg(any(target_os = "linux", target_os = "windows"))]')
n_new = t.count('#[cfg(any(target_os = "linux", target_os = "windows", target_os = "android"))]')
assert n_old in (0, 2) and n_new == 2 - n_old, (n_old, n_new)
t = t.replace('#[cfg(any(target_os = "linux", target_os = "windows"))]',
              '#[cfg(any(target_os = "linux", target_os = "windows", target_os = "android"))]')
n_old = t.count('#[cfg(any(test, target_os = "linux", target_os = "windows"))]')
n_new = t.count('#[cfg(any(test, target_os = "linux", target_os = "windows", target_os = "android"))]')
assert n_old in (0, 1) and n_new == 1 - n_old, (n_old, n_new)
t = t.replace('#[cfg(any(test, target_os = "linux", target_os = "windows"))]',
              '#[cfg(any(test, target_os = "linux", target_os = "windows", target_os = "android"))]')
p.write_text(t)
print("app_icon.rs: Android fallbacks added")

# themes: host color scheme from GPUI's window appearance (like Linux)
patch('workbench/themes.rs', [(
    '#[cfg(target_os = "windows")]\npub fn host_color_scheme(cx: &gpui::App) -> HostColorScheme {',
    '#[cfg(target_os = "android")]\npub fn host_color_scheme(cx: &gpui::App) -> HostColorScheme {\n'
    '    let dark = matches!(cx.window_appearance(), gpui::WindowAppearance::Dark | gpui::WindowAppearance::VibrantDark);\n'
    '    HostColorScheme { dark, high_contrast: false }\n'
    '}\n\n'
    '#[cfg(target_os = "windows")]\npub fn host_color_scheme(cx: &gpui::App) -> HostColorScheme {',
)])

# host: always-on-top is a desktop window-manager concept; inert on Android
patch('workbench/host.rs', [(
    '#[cfg(test)]\nmod tests;',
    '#[cfg(target_os = "android")]\npub(super) fn is_always_on_top(_window: &Window) -> bool {\n    false\n}\n'
    '#[cfg(target_os = "android")]\n'
    'fn set_always_on_top(_window: &Window, _on_top: bool) {}\n\n'
    '#[cfg(test)]\nmod tests;',
)])

# workbench: macOS Tahoe check is false everywhere else (extend the existing fallback)
patch('workbench.rs', [(
    '#[cfg(any(target_os = "linux", target_os = "windows"))]\nfn is_tahoe_or_newer() -> bool {',
    '#[cfg(any(target_os = "linux", target_os = "windows", target_os = "android"))]\nfn is_tahoe_or_newer() -> bool {',
)])
PY

# Terminal profiles on Android: expose the active backend profile (Proot distro or Termux)
# AND always include a Termux profile (`RSCODE_TERMINAL_BACKEND=termux`) so users can open a
# Termux shell anytime even when the backend is set to Proot. Also honor explicit user
# `defaultProfile` choice before falling back to the backend default.
python3 - "$SRC_ABS/native/crates/app/src/terminal/profiles.rs" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
t = p.read_text()

old_default = '''pub fn default_profile(profiles: &[Profile], default_name: Option<&str>, system_shell: &str) -> Profile {
    if let Some(profile) = default_name.and_then(|name| profiles.iter().find(|profile| profile.name == name && !profile.auto_detected)) {
        return profile.clone();
    }'''

new_default = '''pub fn default_profile(profiles: &[Profile], default_name: Option<&str>, system_shell: &str) -> Profile {
    if let Some(profile) = default_name.and_then(|name| profiles.iter().find(|profile| profile.name == name && !profile.auto_detected)) {
        return profile.clone();
    }
    #[cfg(target_os = "android")]
    if system_shell.contains("librscode_termux_shell") {
        let backend = std::env::var_os("RSCODE_BACKEND_FILE")
            .and_then(|path| std::fs::read_to_string(path).ok())
            .unwrap_or_default();
        let name = match backend.trim().strip_prefix("proot:") {
            Some(distro) if !distro.is_empty() => format!("Linux ({distro})"),
            _ if backend.trim() == "android" => "Android shell".to_owned(),
            _ => "Termux".to_owned(),
        };
        return Profile { name, path: PathBuf::from(system_shell), args: Vec::new(), env: HashMap::new(), icon: None, color: None, override_name: false, auto_detected: false, is_from_path: false };
    }'''

old_detect_end = '''    apply_config_profiles(&mut entries, configured);
    entries.into_iter().filter_map(|(name, value)| validate(name, &value, env_path)).collect()
}'''

new_detect_end = '''    apply_config_profiles(&mut entries, configured);
    let mut result: Vec<Profile> = entries.into_iter().filter_map(|(name, value)| validate(name, &value, env_path)).collect();
    #[cfg(target_os = "android")]
    if let Some(shell) = std::env::var("SHELL").ok().filter(|s| s.contains("librscode_termux_shell")) {
        let backend = std::env::var_os("RSCODE_BACKEND_FILE")
            .and_then(|path| std::fs::read_to_string(path).ok())
            .unwrap_or_default();
        if let Some(distro) = backend.trim().strip_prefix("proot:").filter(|d| !d.is_empty()) {
            let name = format!("Linux ({distro})");
            if !result.iter().any(|p| p.name == name) {
                result.push(Profile {
                    name,
                    path: PathBuf::from(&shell),
                    args: Vec::new(),
                    env: HashMap::new(),
                    icon: Some("terminal-linux".into()),
                    color: None,
                    override_name: false,
                    auto_detected: false,
                    is_from_path: false,
                });
            }
        }
        if !result.iter().any(|p| p.name == "Termux") {
            let mut env = HashMap::new();
            // Under proot or the built-in Android shell, this extra profile still opens Termux.
            let not_termux = backend.trim().starts_with("proot:") || backend.trim() == "android";
            if not_termux {
                env.insert("RSCODE_TERMINAL_BACKEND".to_owned(), Some("termux".to_owned()));
            }
            result.push(Profile {
                name: "Termux".to_owned(),
                path: PathBuf::from(shell),
                args: Vec::new(),
                env,
                icon: Some("terminal-tmux".into()),
                color: None,
                override_name: not_termux,
                auto_detected: false,
                is_from_path: false,
            });
        }
    }
    result
}'''

if 'RSCODE_TERMINAL_BACKEND' in t:
    print("terminal/profiles.rs: Android Termux + backend profiles already applied")
else:
    if t.count(old_default) != 1:
        raise SystemExit(f"terminal/profiles.rs default_profile anchor gone (count={t.count(old_default)})")
    if t.count(old_detect_end) != 1:
        raise SystemExit(f"terminal/profiles.rs detect anchor gone (count={t.count(old_detect_end)})")
    t = t.replace(old_default, new_default, 1).replace(old_detect_end, new_detect_end, 1)
    p.write_text(t)
    print("terminal/profiles.rs: Android Termux + backend profiles applied")
PY


# webview: real Android WebView overlay (Java RSCodeWebView + Rust webview/android.rs).
mkdir -p "$SRC_ABS/native/crates/app/src/webview"
cp -f "$ADAPTER/webview/android.rs" "$SRC_ABS/native/crates/app/src/webview/android.rs"
python3 "$ADAPTER/patch_webview_android.py" "$SRC_ABS"

# App-crate Android fallbacks, round 2 (surfaced by the first full compile):
# GPUI clipboard-format methods are cfg'd to linux/windows/wasm in the vendored gpui
# (the platform trait defaults are no-ops, so enabling them on Android is safe);
# diagnostics /proc helpers and the terminal Pty /proc readers are Linux-portable;
# secret storage falls back to the in-memory store; sounds and reduced-transparency
# are inert.
python3 - "$SRC_ABS/native/vendor/gpui-fast/crates/gpui/src/app.rs" "$SRC_ABS/native/crates/exthost/src/main_thread_secret_state.rs" "$SRC_ABS/native/crates/app/src/diagnostics.rs" "$SRC_ABS/native/crates/app/src/terminal/pty.rs" "$SRC_ABS/native/crates/app/src/accessibility_signals.rs" "$SRC_ABS/native/crates/app/src/workbench/quick_input_view.rs" <<'PY'
from pathlib import Path
import sys

def patch(path, pairs):
    p = Path(path)
    t = p.read_text()
    for old, new in pairs:
        if t.count(new) >= 1:
            print(f"{p.name}: already patched, skipping")
        elif t.count(old) == 1:
            t = t.replace(old, new, 1)
        else:
            raise SystemExit(f"anchor gone in {path}: {old[:60]!r} (count={t.count(old)})")
    p.write_text(t)
    print(f"{p.name}: Android fallbacks added")

patch(sys.argv[1], [
    ('    #[cfg(any(target_os = "linux", target_os = "freebsd", target_os = "windows"))]\n    pub fn write_clipboard_format(',
     '    #[cfg(any(target_os = "linux", target_os = "freebsd", target_os = "windows", target_os = "android"))]\n    pub fn write_clipboard_format('),
    ('    #[cfg(any(target_os = "linux", target_os = "freebsd", target_os = "windows"))]\n    pub fn read_clipboard_format(',
     '    #[cfg(any(target_os = "linux", target_os = "freebsd", target_os = "windows", target_os = "android"))]\n    pub fn read_clipboard_format('),
])
patch(sys.argv[2], [(
    '    pub fn in_memory() -> Self {',
    '    #[cfg(target_os = "android")]\n'
    '    pub fn keychain() -> Result<Self, KeychainError> {\n'
    '        Ok(Self::in_memory())\n'
    '    }\n\n'
    '    pub fn in_memory() -> Self {',
)])
p = Path(sys.argv[3])
t = p.read_text()
n_old = t.count('#[cfg(any(target_os = "linux", test))]')
n_new = t.count('#[cfg(any(target_os = "linux", target_os = "android", test))]')
assert (n_old == 2 and n_new == 0) or (n_old == 0 and n_new == 2), (n_old, n_new)
t = t.replace('#[cfg(any(target_os = "linux", test))]',
              '#[cfg(any(target_os = "linux", target_os = "android", test))]')
p.write_text(t)
print("diagnostics.rs: proc helpers enabled for Android")
patch(sys.argv[4], [
    ('    #[cfg(target_os = "linux")]\n    pub fn has_child_processes(&self) -> bool {',
     '    #[cfg(any(target_os = "linux", target_os = "android"))]\n    pub fn has_child_processes(&self) -> bool {'),
    ('    #[cfg(target_os = "linux")]\n    pub fn foreground_process(&self) -> Option<String> {',
     '    #[cfg(any(target_os = "linux", target_os = "android"))]\n    pub fn foreground_process(&self) -> Option<String> {'),
    ('#[cfg(target_os = "linux")]\nfn foreground_process_name(cmdline: &[u8]) -> Option<String> {\n'
     '    // node-pty pty.cc `pty_getproc` returns NULL for both EOF and a leading NUL.\n'
     '    let name = cmdline.split(|byte| *byte == 0).next().filter(|name| !name.is_empty())?;\n'
     '    Some(String::from_utf8_lossy(name).into_owned())\n'
     '}',
     '#[cfg(any(target_os = "linux", target_os = "android"))]\nfn foreground_process_name(cmdline: &[u8]) -> Option<String> {\n'
     '    // node-pty pty.cc `pty_getproc` returns NULL for both EOF and a leading NUL.\n'
     '    let name = cmdline.split(|byte| *byte == 0).next().filter(|name| !name.is_empty())?;\n'
     '    let raw = String::from_utf8_lossy(name).into_owned();\n'
     '    #[cfg(target_os = "android")]\n'
     '    {\n'
     '        if raw.contains("librscode_termux_shell") {\n'
     '            return Some("Termux".into());\n'
     '        }\n'
     '        if let Some(base) = std::path::Path::new(&raw).file_name() {\n'
     '            let base = base.to_string_lossy();\n'
     '            if !base.is_empty() {\n'
     '                return Some(base.into_owned());\n'
     '            }\n'
     '        }\n'
     '    }\n'
     '    Some(raw)\n'
     '}'),
    ('    #[cfg(target_os = "linux")]\n    pub fn cwd(&self) -> Option<String> {',
     '    #[cfg(any(target_os = "linux", target_os = "android"))]\n    pub fn cwd(&self) -> Option<String> {'),
    # Android: the Termux child is a shim relaying bytes to Termux's own pty, which handles
    # line discipline; the local pty must be raw so keys reach Termux immediately and are not
    # echoed twice (local kernel echo + remote readline echo). A proot child runs directly on
    # this pty, so keep the kernel line discipline (echo, canonical editing, ONLCR) intact.
    ('    if unsafe { libc::tcgetattr(master.as_raw_fd(), &mut termios) } == 0 {\n        termios.c_iflag |= libc::IUTF8;',
     '    if unsafe { libc::tcgetattr(master.as_raw_fd(), &mut termios) } == 0 {\n'
     '        #[cfg(target_os = "android")]\n'
     '        {\n'
     '            let proot_backend = std::env::var_os("RSCODE_BACKEND_FILE")\n'
     '                .and_then(|path| std::fs::read_to_string(path).ok())\n'
     '                .map(|value| value.trim_start().starts_with("proot:"))\n'
     '                .unwrap_or(false);\n'
     '            if !proot_backend {\n'
     '                // SAFETY: `termios` was just filled by tcgetattr; cfmakeraw only writes it.\n'
     '                unsafe { libc::cfmakeraw(&mut termios) };\n'
     '            }\n'
     '        }\n'
     '        termios.c_iflag |= libc::IUTF8;'),
])
patch(sys.argv[5], [(
    '    #[cfg(target_os = "linux")]\n    pub fn play(&mut self, file_name: &\'static str, volume_percent: f64) {',
    '    #[cfg(target_os = "android")]\n'
    '    pub fn play(&mut self, _file_name: &\'static str, _volume_percent: f64) {}\n\n'
    '    #[cfg(target_os = "linux")]\n'
    '    pub fn play(&mut self, file_name: &\'static str, volume_percent: f64) {',
)])
patch(sys.argv[6], [(
    '    #[cfg(target_os = "windows")]\n    return false;\n}',
    '    #[cfg(target_os = "windows")]\n    return false;\n'
    '    #[cfg(target_os = "android")]\n'
    '    return false;\n}',
)])
PY

# search: ripgrep on Android is the Termux `rg` shim on PATH (files/bin/rg), not the
# unbundled node_modules binary the desktop package ships.
python3 - "$SRC_ABS/native/crates/search/src/ripgrep.rs" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
t = p.read_text()
old = "pub fn rg_path(app_root: &Path) -> PathBuf {\n    let arch = match std::env::consts::ARCH {"
new = ("pub fn rg_path(app_root: &Path) -> PathBuf {\n"
       "    #[cfg(target_os = \"android\")]\n"
       "    {\n"
       "        let _ = app_root;\n"
       "        return PathBuf::from(\"rg\");\n"
       "    }\n"
       "    let arch = match std::env::consts::ARCH {")
if "PathBuf::from(\"rg\")" in t:
    print("ripgrep.rs: Android rg path already set")
elif t.count(old) == 1:
    p.write_text(t.replace(old, new, 1))
    print("ripgrep.rs: Android rg path uses the PATH shim")
else:
    raise SystemExit(f"ripgrep.rs rg_path anchor gone (count={t.count(old)})")
PY

# storage's rusqlite: the bundled amalgamation builds only on Windows upstream; Android
# has no system libsqlite3 to link, so enable bundled there too.
python3 - "$SRC_ABS/native/crates/storage/Cargo.toml" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
t = p.read_text()
old = "[target.'cfg(target_os = \"windows\")'.dependencies]\nrusqlite = { version = \"0.44\", features = [\"bundled\"] }"
new = "[target.'cfg(any(target_os = \"windows\", target_os = \"android\"))'.dependencies]\nrusqlite = { version = \"0.44\", features = [\"bundled\"] }"
if t.count(old) == 1:
    t = t.replace(old, new, 1)
elif t.count(new) != 1:
    raise SystemExit("storage Cargo.toml bundled-rusqlite anchor gone")
p.write_text(t)
print("storage Cargo.toml: bundled rusqlite on Android")
PY

# Android's NativeActivity glue passes no argv (std::env::args() is empty), so the
# desktop main's args[1..] slices panic (and argv.json entries appended to window_args
# would shift into index 0). Seed argv[0] on Android and guard all args[1..] slices.
python3 - "$SRC_ABS/native/crates/app/src" <<'PY'
from pathlib import Path
import sys

src = Path(sys.argv[1])

def patch_one(rel, old, new):
    p = src / rel
    t = p.read_text()
    if t.count(new) >= 1:
        print(f"{rel}: already patched ({new[:45]!r})")
        return
    if t.count(old) != 1:
        raise SystemExit(f"{rel} anchor gone ({t.count(old)}): {old[:60]!r}")
    p.write_text(t.replace(old, new, 1))
    print(f"{rel}: patched")

patch_one(
    "main.rs",
    "    let args: Vec<String> = std::env::args().collect();",
    "    #[allow(unused_mut)]\n"
    "    let mut args: Vec<String> = std::env::args().collect();\n"
    "    #[cfg(target_os = \"android\")]\n"
    "    if args.is_empty() {\n"
    "        args.push(\"rscode\".to_owned());\n"
    "    }",
)
patch_one(
    "main.rs",
    "    let user_data = prepare_user_data(argv::user_data_dir(&args[1..]).as_deref())?;",
    "    let args_rest: &[String] = if args.len() > 1 { &args[1..] } else { &[] };\n"
    "    let user_data = prepare_user_data(argv::user_data_dir(args_rest).as_deref())?;",
)
patch_one(
    "main.rs",
    "    let parsed = match argv::parse_and_validate(&args[1..]) {",
    "    let parsed = match argv::parse_and_validate(args_rest) {",
)
patch_one(
    "workbench/startup_timings.rs",
    "        let args = crate::argv::parse_and_validate(&cx.global::<crate::AppState>().args[1..]).map(|(args, _)| args).unwrap_or_default();",
    "        let args = crate::argv::parse_and_validate(cx.global::<crate::AppState>().args.get(1..).unwrap_or_default()).map(|(args, _)| args).unwrap_or_default();",
)
patch_one(
    "workbench/unattended_restart.rs",
    "            let raw = app.args[1..].to_vec();",
    "            let raw = app.args.get(1..).unwrap_or_default().to_vec();",
)
patch_one(
    "workbench/host.rs",
    "    let parsed = match crate::argv::parse_and_validate(&args[1..]) {",
    "    let parsed = match crate::argv::parse_and_validate(args.get(1..).unwrap_or_default()) {",
)
print("app crate: args slices guarded for empty Android argv")
PY

# Stage checkpoints inside the desktop main (Android stderr is swallowed, so the
# shim appends to a file on shared storage instead; harmless in production).
python3 - "$SRC_ABS/native/crates/app/src/main.rs" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
t = p.read_text()
if True:
    sig = ("pub fn rscode_main() -> anyhow::Result<()> {" if "pub fn rscode_main() -> anyhow::Result<()> {" in t
           else "fn main() -> anyhow::Result<()> {")
    pairs = []
    if "fn stage_log" not in t:
        pairs.append((
         sig,
         "#[cfg(target_os = \"android\")]\n"
         "fn stage_log(msg: &str) {\n"
         "    use std::io::Write;\n"
         "    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(\"/sdcard/rscode-stage.log\") {\n"
         "        let _ = writeln!(f, \"{msg}\");\n"
         "    }\n"
         "}\n\n"
         + sig + "\n"
         "    #[cfg(target_os = \"android\")]\n"
         "    stage_log(\"enter\");"))
    pairs += [
        ("    product::load(&app_root, product::is_bundled(&app_root));",
         "    product::load(&app_root, product::is_bundled(&app_root));\n"
         "    #[cfg(target_os = \"android\")]\n"
         "    stage_log(&format!(\"product ok, app_root={}\", app_root.display()));"),
        ("    let positional = &parsed.positional;",
         "    #[cfg(target_os = \"android\")]\n"
         "    stage_log(\"argv ok\");\n"
         "    let positional = &parsed.positional;"),
        ("    let application = application();",
         "    #[cfg(target_os = \"android\")]\n"
         "    stage_log(\"before application run\");\n"
         "    let application = application();"),
        ("    let development = ExtensionDevelopment::from_args(&args)?;",
         "    let development = ExtensionDevelopment::from_args(&args)?;\n"
         "    #[cfg(target_os = \"android\")]\n"
         "    stage_log(\"development ok\");"),
        ("    let builtins = scan_system_extensions(&app_root)?;",
         "    #[cfg(target_os = \"android\")]\n"
         "    stage_log(&format!(\"scan enter: extensions dir exists={}, app_root={}\", app_root.join(\"extensions\").is_dir(), app_root.display()));\n"
         "    let builtins = scan_system_extensions(&app_root)?;\n"
         "    #[cfg(target_os = \"android\")]\n"
         "    stage_log(\"scan ok\");"),
        ("    std::fs::create_dir_all(&extensions_folder)?;",
         "    std::fs::create_dir_all(&extensions_folder)?;\n"
         "    #[cfg(target_os = \"android\")]\n"
         "    stage_log(\"extdir ok\");"),
        ("    UserExtensions::new(extensions_folder.clone(), &VERSION).clean_up()?;",
         "    UserExtensions::new(extensions_folder.clone(), &VERSION).clean_up()?;\n"
         "    #[cfg(target_os = \"android\")]\n"
         "    stage_log(\"cleanup ok\");"),
        ("    let cli_profile = CliProfile::from_args(&args, std::env::var(\"VSCODE_CLI\").is_ok_and(|cli| cli == \"1\"));",
         "    #[cfg(target_os = \"android\")]\n"
         "    stage_log(\"storage ok\");\n"
         "    let cli_profile = CliProfile::from_args(&args, std::env::var(\"VSCODE_CLI\").is_ok_and(|cli| cli == \"1\"));"),
        ("        if opens_startup {\n"
         "            let (opened, files_window) = open_startup_windows(startup.into_iter(), |request| open_window(request, cx));\n"
         "            if opened == 0 && cx.windows().is_empty() {\n"
         "                std::process::exit(1);",
         "        if opens_startup {\n"
         "            let (opened, files_window) = open_startup_windows(startup.into_iter(), |request| open_window(request, cx));\n"
         "            if opened == 0 && cx.windows().is_empty() {\n"
         "                #[cfg(target_os = \"android\")]\n"
         "                stage_log(\"open_startup_windows opened 0 windows\");\n"
         "                std::process::exit(1);"),
    ]
    for old, new in pairs:
        if old is None:
            continue
        if t.count(new) >= 1:
            continue
        assert t.count(old) == 1, old[:60]
        t = t.replace(old, new, 1)
    p.write_text(t)
    print("main.rs: stage checkpoints added")
PY

# Android: the resolved login-shell environment belongs to Termux's sandbox (HOME/PATH/TMPDIR
# under /data/data/com.termux), which this app cannot access; merging it redirects app storage
# into Termux's private files and fails with Permission denied. Windows skips resolution too;
# Android does the same (the shim env set in android_main already has the right PATH/SHELL).
python3 - "$SRC_ABS/native/crates/app/src/main.rs" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
t = p.read_text()
old = "#[cfg(unix)]\nfn apply_shell_env(force_disable: bool, user_data: &Path) -> Option<String> {"
new = ("#[cfg(target_os = \"android\")]\n"
       "fn apply_shell_env(_force_disable: bool, _user_data: &Path) -> Option<String> {\n"
       "    None\n"
       "}\n\n"
       "#[cfg(all(unix, not(target_os = \"android\")))]\n"
       "fn apply_shell_env(force_disable: bool, user_data: &Path) -> Option<String> {")
if "fn apply_shell_env(_force_disable: bool, _user_data: &Path) -> Option<String> {\n    None\n}\n\n#[cfg(all(unix, not(target_os = \"android\")))]" in t:
    print("main.rs: shell-env resolution already disabled on Android")
elif t.count(old) == 1:
    t = t.replace(old, new, 1)
    p.write_text(t)
    print("main.rs: shell-env resolution disabled on Android")
else:
    raise SystemExit(f"main.rs apply_shell_env anchor gone (count={t.count(old)})")
PY

# --------------------------------------------------------------------------------------------------
# The app crate as a library: same main.rs, entry renamed, plus a [lib] target so the
# Android shell crate can depend on it.
# --------------------------------------------------------------------------------------------------
python3 - "$SRC_ABS/native/crates/app/Cargo.toml" "$SRC_ABS/native/crates/app/src/main.rs" <<'PY'
from pathlib import Path
import sys

cargo = Path(sys.argv[1])
t = cargo.read_text()
# Drop the desktop-only gpui_platform features (wayland/x11/font-kit forward to
# target-specific platform crates that do not exist on Android).
t = t.replace('gpui_platform = { workspace = true, features = ["font-kit", "wayland", "x11"] }',
              'gpui_platform = { workspace = true }')
if "[lib]" not in t:
    t = t.replace('[[bin]]\nname = "rscode"\npath = "src/main.rs"',
                  '[[bin]]\nname = "rscode"\npath = "src/main.rs"\n\n[lib]\nname = "rscode_app"\npath = "src/main.rs"\ncrate-type = ["rlib"]')
cargo.write_text(t)

main = Path(sys.argv[2])
m = main.read_text()
old = "fn main() -> anyhow::Result<()> {"
if m.count(old) == 1:
    m = m.replace(old, "pub fn rscode_main() -> anyhow::Result<()> {", 1)
elif "pub fn rscode_main() -> anyhow::Result<()> {" not in m:
    raise SystemExit("app main() anchor gone")
main.write_text(m)
print("app crate: library target + rscode_main entry")
PY

# --------------------------------------------------------------------------------------------------
# The Android shell crate: android_main shim over the app's own main.
# --------------------------------------------------------------------------------------------------
mkdir -p "$DEST"
rm -rf "$DEST"
mkdir -p "$DEST/src" "$DEST/java/com/anything/rscode" "$DEST/res"
cat > "$DEST/src/lib.rs" <<'EOF'
//! Android entry for RSCode: HOME/XDG/TMPDIR into app storage (the desktop main
//! resolves its data dir from them), GPUI's Android platform init, then the app's
//! own main unchanged.

/// Termux backend wiring (same bridge as the Coiman ports): the APK's lib dir goes
/// first on PATH (shim copies named git/rg/python3/... live there), SHELL points at
/// the terminal shim, and the shim's request root is files/coiman-termux, the folder the
/// broker polls (they must match or Termux never sees a request). Best-effort:
/// with no Termux installed the shim reports that from its status file instead.
#[cfg(target_os = "android")]
fn termux_env(app: &android_activity::AndroidApp) {
    let libdir = native_library_dir(app);
    let Some(libdir) = libdir else { return };
    let shell = format!("{libdir}/librscode_termux_shell.so");
    let req = app
        .internal_data_path()
        .map(|dir| std::path::PathBuf::from(dir).join("coiman-termux"));
    if let Some(req) = &req {
        let _ = std::fs::create_dir_all(req);
    }
    if let Some(dir) = app.internal_data_path() {
        let dir = std::path::PathBuf::from(dir);
        let proot = dir.join("proot");
        let _ = std::fs::create_dir_all(proot.join("lib"));
        let _ = std::fs::create_dir_all(proot.join("tmp"));
        let resolv = proot.join("resolv.conf");
        if !resolv.is_file() {
            let _ = std::fs::write(&resolv, "nameserver 1.1.1.1\nnameserver 8.8.8.8\n");
        }
    }
    // Plain-named tool symlinks first on PATH: the APK lib dir only carries lib<tool>.so
    // copies, but app code spawns tools by name (git, rg, python3, ...). The shim
    // dispatches on argv[0], so files/bin/<tool> -> lib<tool>.so routes into Termux.
    let bindir = app.internal_data_path().map(|dir| {
        let bin = std::path::PathBuf::from(dir).join("bin");
        let _ = std::fs::create_dir_all(&bin);
        for tool in ["git", "rg", "fastfetch", "python3", "node", "cargo", "rust-analyzer"] {
            let link = bin.join(tool);
            let _ = std::fs::remove_file(&link);
            let _ = std::os::unix::fs::symlink(format!("{libdir}/lib{tool}.so"), &link);
        }
        bin
    });
    // SAFETY: before any thread starts (android_main entry).
    unsafe {
        if let Some(req) = &req {
            std::env::set_var("RSCODE_TERMUX_REQ", req);
        }
        std::env::set_var("RSCODE_TERMUX_PUBLIC", "/sdcard/Documents/RSCodeTermux");
        std::env::set_var("RSCODE_BUN", format!("{libdir}/librscode_bun.so"));
        std::env::set_var("SHELL", &shell);
        if let Some(dir) = app.internal_data_path() {
            let dir = std::path::PathBuf::from(dir);
            std::env::set_var("VSCODE_SRC", dir.join("resources/app"));
            std::env::set_var("RSCODE_BACKEND_FILE", dir.join("linux-backend.conf"));
            std::env::set_var("RSCODE_PROOT_BASE", dir.join("proot"));
            std::env::set_var("RSCODE_PROOT_BIN", format!("{libdir}/libproot.so"));
            std::env::set_var("RSCODE_PROOT_LOADER", format!("{libdir}/libproot_loader.so"));
            std::env::set_var("RSCODE_PROOT_LIB", dir.join("proot/lib"));
            std::env::set_var("RSCODE_PROOT_TMP", dir.join("proot/tmp"));
        }
        let old_path = std::env::var("PATH").unwrap_or_default();
        match &bindir {
            Some(bin) => std::env::set_var(
                "PATH",
                format!("{}:{libdir}:/system/bin:/system/xbin:{old_path}", bin.display()),
            ),
            None => std::env::set_var("PATH", format!("{libdir}:/system/bin:/system/xbin:{old_path}")),
        }
    }
}

#[cfg(target_os = "android")]
fn native_library_dir(app: &android_activity::AndroidApp) -> Option<String> {
    use jni::objects::{JObject, JString};
    // SAFETY: both are the running app's, and stay for as long as it does.
    let (vm, activity) = unsafe {
        let Ok(vm) = jni::JavaVM::from_raw(app.vm_as_ptr().cast()) else { return None };
        (vm, JObject::from_raw(app.activity_as_ptr().cast()))
    };
    let mut env = vm.attach_current_thread().ok()?;
    let result = env.with_local_frame(8, |env| -> jni::errors::Result<String> {
        let info = env.call_method(&activity, "getApplicationInfo", "()Landroid/content/pm/ApplicationInfo;", &[])?.l()?;
        let dir = env.get_field(&info, "nativeLibraryDir", "Ljava/lang/String;")?.l()?;
        let dir = JString::from(dir);
        Ok(env.get_string(&dir)?.into())
    });
    if result.is_err() {
        let _ = env.exception_clear();
    }
    result.ok()
}

#[cfg(target_os = "android")]
fn read_asset_text(assets: &android_activity::ndk::asset::AssetManager, path: &str) -> Option<String> {
    use std::io::Read;
    let c_path = std::ffi::CString::new(path).ok()?;
    let mut asset = assets.open(&c_path)?;
    let mut text = String::new();
    asset.read_to_string(&mut text).ok()?;
    Some(text)
}

#[cfg(target_os = "android")]
fn valid_relative(relative: &str) -> bool {
    !relative.is_empty()
        && !relative.starts_with('/')
        && !relative.contains('\0')
        && relative
            .split('/')
            .all(|component| !component.is_empty() && component != "." && component != "..")
}

/// Extract the bundled VS Code app root (assets/app) into files/resources/app on
/// first launch, before rscode_main reads product.json from it. Android assets
/// keep neither symlinks, directory entries, nor hidden files (aapt2 drops every
/// component starting with a dot), so the APK stores regular files under
/// app/data with hidden leading dots percent-encoded, plus manifests under
/// app/manifest describing the original paths, modes and symlinks. Extraction is
/// versioned by bundle-id and redone when the APK's staged bundle changed.
#[cfg(target_os = "android")]
fn extract_app_root(app: &android_activity::AndroidApp) {
    use std::time::Instant;
    let Some(base) = app.internal_data_path() else { return };
    let root = std::path::PathBuf::from(base).join("resources/app");
    let assets = app.asset_manager();
    let Some(bundle_id) = read_asset_text(&assets, "app/manifest/bundle-id.txt").map(|text| text.trim().to_owned()) else {
        log::error!("stage: assets/app/manifest/bundle-id.txt missing");
        return;
    };
    let marker = root.join(".bundle-id");
    if std::fs::read_to_string(&marker).ok().is_some_and(|current| current.trim() == bundle_id)
        && root.join("product.json").is_file()
    {
        return;
    }
    let started = Instant::now();
    if root.exists() {
        let _ = std::fs::remove_dir_all(&root);
    }
    if let Err(error) = std::fs::create_dir_all(&root) {
        log::error!("stage: cannot create app root: {error}");
        return;
    }
    let Some(files) = read_asset_text(&assets, "app/manifest/files.txt") else {
        log::error!("stage: assets/app/manifest/files.txt missing");
        return;
    };
    let mut extracted = 0usize;
    let mut failed = 0usize;
    let mut logged = 0usize;
    let mut log_error = |message: String| {
        if logged < 8 {
            log::error!("stage: {message}");
        }
        logged += 1;
    };
    for line in files.lines() {
        if line.is_empty() {
            continue;
        }
        let mut parts = line.split('\t');
        let (Some(asset_rel), Some(relative), Some(mode)) = (parts.next(), parts.next(), parts.next()) else {
            log_error(format!("malformed files.txt line: {line}"));
            failed += 1;
            continue;
        };
        let mode = u32::from_str_radix(mode, 8).unwrap_or(0o644);
        if !valid_relative(relative) || !valid_relative(asset_rel) {
            log_error(format!("unsafe path in files.txt: {relative}"));
            failed += 1;
            continue;
        }
        let Ok(asset_path) = std::ffi::CString::new(format!("app/data/{asset_rel}")) else {
            failed += 1;
            continue;
        };
        let Some(mut asset) = assets.open(&asset_path) else {
            log_error(format!("missing asset app/data/{asset_rel}"));
            failed += 1;
            continue;
        };
        let target = root.join(relative);
        if let Some(parent) = target.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        match std::fs::File::create(&target) {
            Ok(mut file) => {
                if let Err(error) = std::io::copy(&mut asset, &mut file) {
                    log_error(format!("write failed for {relative}: {error}"));
                    failed += 1;
                } else {
                    #[cfg(unix)]
                    {
                        use std::os::unix::fs::PermissionsExt;
                        let _ = std::fs::set_permissions(&target, std::fs::Permissions::from_mode(mode));
                    }
                    extracted += 1;
                }
            }
            Err(error) => {
                log_error(format!("create failed for {relative}: {error}"));
                failed += 1;
            }
        }
    }
    let mut linked = 0usize;
    if let Some(links) = read_asset_text(&assets, "app/manifest/symlinks.txt") {
        for line in links.lines() {
            let Some((relative, target)) = line.split_once('\t') else { continue };
            if relative.is_empty() || target.is_empty() {
                continue;
            }
            if !valid_relative(relative) {
                log_error(format!("unsafe symlink path: {relative}"));
                failed += 1;
                continue;
            }
            let link = root.join(relative);
            if let Some(parent) = link.parent() {
                let _ = std::fs::create_dir_all(parent);
            }
            let _ = std::fs::remove_file(&link);
            if let Err(error) = std::os::unix::fs::symlink(target, &link) {
                log_error(format!("symlink failed for {relative} -> {target}: {error}"));
                failed += 1;
            } else {
                linked += 1;
            }
        }
    }
    if failed != 0 {
        log::error!("stage: app root extraction incomplete ({failed} failures, {extracted} files, {linked} symlinks)");
        return;
    }
    let _ = std::fs::write(&marker, &bundle_id);
    log::info!(
        "stage: extracted app root to {} ({extracted} files, {linked} symlinks, {:.1}s)",
        root.display(),
        started.elapsed().as_secs_f32()
    );
}

/// Starts the app again in a new process (RSCodeActivity.rscodeRelaunch). The workbench keeps
/// process-wide state (user data dir, GPUI globals, the extension host) that only a fresh
/// process can set up again.
#[cfg(target_os = "android")]
fn relaunch_process(app: &android_activity::AndroidApp) {
    use jni::objects::JObject;
    let Ok(vm) = (unsafe { jni::JavaVM::from_raw(app.vm_as_ptr().cast()) }) else { return };
    let Ok(mut env) = vm.attach_current_thread() else { return };
    // SAFETY: the activity's global reference, owned by android-activity; ManuallyDrop keeps
    // this wrapper from deleting it.
    let activity = std::mem::ManuallyDrop::new(unsafe { JObject::from_raw(app.activity_as_ptr().cast()) });
    if let Err(error) = env.call_method(&*activity, "rscodeRelaunch", "()V", &[]) {
        if env.exception_check().unwrap_or(false) {
            let _ = env.exception_describe();
            let _ = env.exception_clear();
        }
        log::error!("stage: relaunch failed: {error}");
    }
}

#[cfg(target_os = "android")]
static ANDROID_MAIN_ENTERED: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

#[cfg(target_os = "android")]
#[unsafe(no_mangle)]
pub extern "C" fn android_main(app: android_activity::AndroidApp) {
    android_logger::init_once(
        android_logger::Config::default()
            .with_max_level(log::LevelFilter::Info)
            .with_tag("rscode-shim"),
    );
    // android-activity calls android_main once per Activity. If Android creates a second
    // Activity in a process that already ran the workbench, process-global OnceLocks cannot be
    // initialized twice (and this extern "C" panic would abort); relaunch in a fresh process.
    if ANDROID_MAIN_ENTERED.swap(true, std::sync::atomic::Ordering::SeqCst) {
        log::warn!("stage: android_main entered again in this process; relaunching");
        relaunch_process(&app);
        return;
    }
    log::info!("stage: android_main enter");
    // Unpacking the app root takes a while after an install or update. The Activity's
    // lifecycle callbacks wait for this thread to answer each event, so the files are unpacked
    // on a worker thread while this one keeps answering (and drains input, so a touch during
    // the wait cannot time out into "app not responding"). gpui_android's run() launches the
    // workbench at once when the window already exists.
    {
        let worker_app = app.clone();
        let worker = std::thread::spawn(move || extract_app_root(&worker_app));
        while !worker.is_finished() {
            app.poll_events(Some(std::time::Duration::from_millis(50)), |_| {});
            if let Ok(mut input) = app.input_events_iter() {
                while input.next(|_| android_activity::InputStatus::Unhandled) {}
            }
        }
        if worker.join().is_err() {
            log::error!("stage: unpacking the app root panicked");
        }
    }
    termux_env(&app);
    log::info!("stage: termux_env done");
    if let Some(dir) = app.internal_data_path() {
        let dir = std::path::PathBuf::from(dir);
        // SAFETY: first thing in the app, before any thread starts.
        unsafe {
            std::env::set_var("HOME", &dir);
            std::env::set_var("XDG_CONFIG_HOME", dir.join("config"));
            std::env::set_var("XDG_DATA_HOME", dir.join("data"));
            std::env::set_var("TMPDIR", dir.join("tmp"));
        }
        let _ = std::fs::create_dir_all(dir.join("tmp"));
        let _ = std::fs::create_dir_all(dir.join("config"));
    }
    gpui_platform::android_init(app);
    std::panic::set_hook(Box::new(|info| {
        log::error!("RSCODE PANIC: {info}");
    }));
    log::info!("stage: android_init done, entering rscode_main");
    let result = rscode_app::rscode_main();
    log::info!("stage: rscode_main returned: {result:?}");
}
EOF

cat > "$DEST/Cargo.toml" <<'EOF'
[package]
name = "rscode-android"
version = "0.1.0"
edition = "2024"
license = "Apache-2.0"
publish = false

[lib]
name = "rscode_android"
crate-type = ["cdylib"]

[dependencies]
app = { path = "../../native/crates/app" }
gpui_platform = { path = "../../native/vendor/builder-android/gpui_platform" }

[target.'cfg(target_os = "android")'.dependencies]
android-activity = { version = "0.6", features = ["native-activity"] }
android_logger = "0.15"
jni = "0.21.1"
log = "0.4"

[package.metadata.android]
package = "com.anything.rscode"
apk_name = "rscode"
build_targets = ["aarch64-linux-android"]
resources = "res"
java_sources = "java"

[package.metadata.android.sdk]
min_sdk_version = 28
target_sdk_version = 35

[[package.metadata.android.uses_permission]]
name = "android.permission.INTERNET"

[[package.metadata.android.uses_permission]]
name = "android.permission.ACCESS_NETWORK_STATE"

[[package.metadata.android.uses_permission]]
name = "android.permission.MANAGE_EXTERNAL_STORAGE"

[[package.metadata.android.uses_permission]]
name = "android.permission.READ_EXTERNAL_STORAGE"
max_sdk_version = 32

[[package.metadata.android.uses_permission]]
name = "android.permission.WRITE_EXTERNAL_STORAGE"
max_sdk_version = 29

[[package.metadata.android.uses_permission]]
name = "android.permission.FOREGROUND_SERVICE"

[[package.metadata.android.uses_permission]]
name = "android.permission.FOREGROUND_SERVICE_SPECIAL_USE"

[[package.metadata.android.uses_permission]]
name = "android.permission.POST_NOTIFICATIONS"

# Installing Termux from its GitHub release (TermuxSetup, PackageInstaller).
[[package.metadata.android.uses_permission]]
name = "android.permission.REQUEST_INSTALL_PACKAGES"

[package.metadata.android.application]
label = "RSCode"
theme = "@android:style/Theme.Material.NoActionBar"
icon = "@mipmap/ic_launcher"
uses_cleartext_traffic = true

[[package.metadata.android.application.activity]]
name = ".RSCodeActivity"
config_changes = "orientation|screenSize|screenLayout|smallestScreenSize|keyboard|keyboardHidden|navigation|uiMode|density|fontScale|locale|layoutDirection|touchscreen|colorMode|fontWeightAdjustment|mcc|mnc"
label = "RSCode"
launch_mode = "singleTask"
exported = true
window_soft_input_mode = "adjustResize|stateHidden"
# The MAIN/LAUNCHER filter that gives the APK a launcher icon; lib/file_associations.py may
# append VIEW/SEND filters for source and text documents by rewriting this single line.
intent_filter = [{ actions = ["android.intent.action.MAIN"], categories = ["android.intent.category.LAUNCHER"] }]

[[package.metadata.android.application.activity.meta_data]]
name = "android.app.lib_name"
value = "rscode_android"

[[package.metadata.android.application.service]]
name = ".RSCodeRuntimeService"
exported = false
stop_with_task = true
foreground_service_type = "specialUse"
property = [{ name = "android.app.PROPERTY_SPECIAL_USE_FGS_SUBTYPE", value = "Keeps local IDE workspace servers, extension host processes, and browser OAuth callbacks connected across app switches." }]

EOF

# This crate is its own workspace root (excluded from the shim root workspace), so
# the native workspace's [patch] sections do not apply to this build. Mirror them
# into this manifest (paths re-rooted at ../../native/), and fix the vendored
# gpui_platform's gpui-fast paths for the vendored-crate layout in this checkout
# (gpui_apple/gpui_linux/... vs gpui_platform_apple/... renamed upstream).
python3 - "$DEST/Cargo.toml" "$SRC_ABS/native/Cargo.toml" "$SRC_ABS/native/vendor/builder-android/gpui_platform/Cargo.toml" "$SRC_ABS/native/vendor/gpui-fast/crates" <<'PY'
from pathlib import Path
import sys, tomllib

dest_path, native_path, plat_path, crates_dir = (Path(a) for a in sys.argv[1:5])

def pkg_name(crate_dir):
    try:
        return tomllib.loads((crate_dir / "Cargo.toml").read_text())["package"]["name"]
    except Exception:
        return None

def find_dir(candidates):
    for name in candidates:
        d = crates_dir / name
        if (d / "Cargo.toml").is_file():
            return d
    raise SystemExit(f"none of {candidates} found under {crates_dir}")

apple = find_dir(["gpui_apple", "gpui_platform_apple"])
linux = find_dir(["gpui_linux", "gpui_platform_linux"])
windows = find_dir(["gpui_windows", "gpui_platform_windows"])

plat = plat_path.read_text()
plat = plat.replace("../../gpui-fast/crates/gpui_apple", f"../../gpui-fast/crates/{apple.name}")
plat = plat.replace("../../gpui-fast/crates/gpui_linux", f"../../gpui-fast/crates/{linux.name}")
plat = plat.replace("../../gpui-fast/crates/gpui_windows", f"../../gpui-fast/crates/{windows.name}")
apple_pkg = pkg_name(apple)
plat = plat.replace('package = "gpui_apple"', f'package = "{apple_pkg}"')
# Newer gpui-fast dropped the windows-manifest feature the vendored copy names.
plat = plat.replace('gpui = { path = "../../gpui-fast/crates/gpui", features = ["windows-manifest"] }',
                    'gpui = { path = "../../gpui-fast/crates/gpui" }')
for dep_key, crate_dir in (("gpui_linux", linux), ("gpui_windows", windows)):
    real_name = pkg_name(crate_dir)
    if real_name != dep_key:
        old_dep = f'{dep_key} = {{ path = "../../gpui-fast/crates/{crate_dir.name}" }}'
        assert plat.count(old_dep) == 1, (dep_key, plat.count(old_dep))
        plat = plat.replace(old_dep, f'{dep_key} = {{ path = "../../gpui-fast/crates/{crate_dir.name}", package = "{real_name}" }}', 1)
plat_path.write_text(plat)
print(f"gpui_platform deps pointed at {apple.name}/{linux.name}/{windows.name}")

native = tomllib.loads(native_path.read_text())
lines = []
for section, entries in native.get("patch", {}).items():
    lines.append(f'[patch."{section}"]')
    for key, val in entries.items():
        if "path" in val:
            lines.append(f'{key} = {{ path = "../../native/{val["path"]}" }}')
        elif "git" in val:
            bits = [f'git = "{val["git"]}"']
            if "rev" in val: bits.append(f'rev = "{val["rev"]}"')
            if "branch" in val: bits.append(f'branch = "{val["branch"]}"')
            if "tag" in val: bits.append(f'tag = "{val["tag"]}"')
            lines.append(f"{key} = {{ {', '.join(bits)} }}")
        else:
            lines.append(f"{key} = {val!r}")
    lines.append("")
dest = dest_path.read_text()
if "[patch." not in dest:
    dest_path.write_text(dest.rstrip() + "\n\n" + "\n".join(lines))
print("DEST Cargo.toml: native workspace [patch] sections mirrored")
PY

# Java Activity: the builder's NativeActivity template under this app's class/package.
python3 - "$ROOT/templates/android/__CLASS__.java" "$DEST/java/com/anything/rscode/RSCodeActivity.java" <<'PY'
from pathlib import Path
import sys
src = Path(sys.argv[1]).read_text()
text = (
    src.replace("__PACKAGE__", "com.anything.rscode")
    .replace("__CLASS__", "RSCodeActivity")
    .replace("__TAG__", "RSCodeActivity")
)
Path(sys.argv[2]).write_text(text)
print("RSCodeActivity.java: from the NativeActivity template")
PY

# The Termux broker (builder's, from the Coiman ports): forwards shim requests to
# Termux's RUN_COMMAND service. Wired into the activity like the tablet variant does.
cp -f "$ADAPTER/java/com/anything/rscode/TermuxBroker.java" "$DEST/java/com/anything/rscode/TermuxBroker.java"
cp -f "$ADAPTER/java/com/anything/rscode/TermuxSetup.java" "$DEST/java/com/anything/rscode/TermuxSetup.java"
# In-process HTTP bridge for exthost requests (Open VSX search/download without curl).
cp -f "$ADAPTER/java/com/anything/rscode/RSCodeHttp.java" "$DEST/java/com/anything/rscode/RSCodeHttp.java"
cp -f "$ADAPTER/java/com/anything/rscode/RSCodeBackend.java" "$DEST/java/com/anything/rscode/RSCodeBackend.java"
cp -f "$ADAPTER/java/com/anything/rscode/RSCodeProotInstaller.java" "$DEST/java/com/anything/rscode/RSCodeProotInstaller.java"
cp -f "$ADAPTER/java/com/anything/rscode/RSCodeTarExtractor.java" "$DEST/java/com/anything/rscode/RSCodeTarExtractor.java"
cp -f "$ADAPTER/java/com/anything/rscode/RSCodeRuntimeService.java" "$DEST/java/com/anything/rscode/RSCodeRuntimeService.java"
# Android has no native message-box implementation in dialog.rs (the cfg branches cover
# macOS, Linux and Windows only), so window.dialogStyle == native (the default) made every
# show_message_box silently do nothing: external-link confirmation prompts, confirmations,
# etc. Force the custom GPUI message box on Android.
python3 - "$SRC_ABS/native/crates/app/src/dialog.rs" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
t = p.read_text()
old = '''    #[cfg(not(target_os = "linux"))]
    let native_box = true;'''
new = '''    #[cfg(not(target_os = "linux"))]
    let native_box = !cfg!(target_os = "android");'''
if new in t:
    print("dialog.rs: Android custom message boxes already applied")
elif t.count(old) == 1:
    p.write_text(t.replace(old, new, 1))
    print("dialog.rs: Android custom message boxes")
else:
    raise SystemExit(f"dialog.rs native_box anchor gone (count={t.count(old)})")
PY

# Android can kill the Bun extension-host child (background / phantom-process
# reclamation) or it can crash. Upstream leaves the stopped host in place until an
# explicit restart, so extension installs afterwards fail with "The extension host
# is not running." Restart unexpectedly exited hosts automatically with a burst cap,
# retry when the window regains focus, and treat a failed start after the launch
# attempt as an exit so the retry path covers it.
python3 - \
    "$SRC_ABS/native/crates/app/src/workbench/extension_host_restart.rs" \
    "$SRC_ABS/native/crates/app/src/workbench/opener.rs" \
    "$SRC_ABS/native/crates/app/src/extension_host_start.rs" <<'PY'
from pathlib import Path
import sys

restart_path, opener_path, start_path = (Path(arg) for arg in sys.argv[1:4])

# 1. Android auto-restart helpers + call on unexpected exit.
t = restart_path.read_text()
helper_marker = 'fn schedule_extension_host_restart'
if helper_marker in t:
    print("extension_host_restart.rs: Android host restart already applied")
else:
    anchor = "    /// abstractExtensionService.ts `_onExtensionHostCrashOrExit` of the current host: `_onExtensionHostCrashed` of a\n"
    if t.count(anchor) != 1:
        raise SystemExit(f"extension_host_restart.rs helpers anchor gone (count={t.count(anchor)})")
    helpers = '''    /// Android can kill the Bun extension-host child with the app backgrounded (or it can crash). Bring the
    /// stopped host back once the window is foreground so host-backed commands (extension install, language features)
    /// keep working instead of failing with "The extension host is not running."
    #[cfg(target_os = "android")]
    pub(super) fn restart_stopped_extension_host(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        if self.host_launch.is_some()
            && !self.extension_development
            && !self.lifecycle.window_closed
            && self.extension_host_stopped == Some(self.extension_host_starts)
            && !self.host.started
        {
            self.start_extension_hosts(window, cx);
        }
    }

    #[cfg(target_os = "android")]
    fn schedule_extension_host_restart(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        use std::sync::{LazyLock, Mutex};
        use std::time::{Duration, Instant};
        static BURST: LazyLock<Mutex<(Instant, u32)>> = LazyLock::new(|| Mutex::new((Instant::now(), 0)));
        {
            let mut burst = BURST.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
            let now = Instant::now();
            if now.duration_since(burst.0) > Duration::from_secs(30) {
                *burst = (now, 0);
            }
            if burst.1 >= 10 {
                return;
            }
            burst.1 += 1;
        }
        cx.spawn_in(window, async move |workbench, cx| {
            cx.background_executor().timer(Duration::from_millis(300)).await;
            let _ = workbench.update_in(cx, |workbench, window, cx| {
                workbench.restart_stopped_extension_host(window, cx);
            });
        })
        .detach();
    }

'''
    t = t.replace(anchor, helpers + anchor, 1)
    old_exit = '''        self.stop_extension_host(cx);
        if !self.extension_development {
            return self.extension_host_crashed(window, cx);
        }
'''
    new_exit = '''        self.stop_extension_host(cx);
        if !self.extension_development {
            #[cfg(target_os = "android")]
            self.schedule_extension_host_restart(window, cx);
            return;
        }
'''
    if t.count(old_exit) != 1:
        raise SystemExit(f"extension_host_restart.rs exit anchor gone (count={t.count(old_exit)})")
    t = t.replace(old_exit, new_exit, 1)
    restart_path.write_text(t)
    print("extension_host_restart.rs: Android host auto-restart added")

# 2. Retry a stopped host whenever the window regains focus.
t = opener_path.read_text()
old_focus = '''            if window.is_window_active() {
                workbench.system_wide_window_activated();
                workbench.window_activated(None, cx);
            } else {
'''
new_focus = '''            if window.is_window_active() {
                workbench.system_wide_window_activated();
                workbench.window_activated(None, cx);
                #[cfg(target_os = "android")]
                workbench.restart_stopped_extension_host(window, cx);
            } else {
'''
if "#[cfg(target_os = \"android\")]\n                workbench.restart_stopped_extension_host" in t:
    print("opener.rs: Android focus host restart already applied")
else:
    if t.count(old_focus) != 1:
        raise SystemExit(f"opener.rs focus anchor gone (count={t.count(old_focus)})")
    opener_path.write_text(t.replace(old_focus, new_focus, 1))
    print("opener.rs: Android focus host restart added")

# 3. Failed start counts as an exit on Android so the retry path covers it.
t = start_path.read_text()
old_condition = '''                if line == EXITED_LINE || (handshake_done && line.starts_with(FAILED_PREFIX)) {
'''
new_condition = '''                if line == EXITED_LINE || ((handshake_done || cfg!(target_os = "android")) && line.starts_with(FAILED_PREFIX)) {
'''
if 'handshake_done || cfg!(target_os = "android")' in t:
    print("extension_host_start.rs: Android startup failure handling already applied")
else:
    if t.count(old_condition) != 1:
        raise SystemExit(f"extension_host_start.rs condition anchor gone (count={t.count(old_condition)})")
    start_path.write_text(t.replace(old_condition, new_condition, 1))
    print("extension_host_start.rs: Android startup failure handling added")
PY

# Android user data (`~/.rscode`): live in shared media storage so settings and extensions can
# be edited with file managers outside the app; add `.nomedia` so the media scanner skips it.
# Existing internal data is copied once, and never overwrites content already in the new place.
python3 - \
    "$SRC_ABS/native/crates/app/src/main.rs" \
    "$SRC_ABS/native/crates/app/src/output/log_levels.rs" <<'PY'
from pathlib import Path
import sys

main_path, log_levels_path = (Path(arg) for arg in sys.argv[1:3])

t = main_path.read_text()
if "ANDROID_USER_DATA_DIR" in t:
    # Upgrade a checkout patched by an earlier builder revision with the new package directory.
    if 'pub(crate) const ANDROID_USER_DATA_DIR: &str = "/storage/emulated/0/Android/media/com.anything.rscode";' not in t:
        t = t.replace(
            'pub(crate) const ANDROID_USER_DATA_DIR: &str = "/storage/emulated/0/Android/media/com.artcraft.rscode";',
            'pub(crate) const ANDROID_USER_DATA_DIR: &str = "/storage/emulated/0/Android/media/com.anything.rscode";',
            1,
        )
        old_legacy = 'pub(crate) const ANDROID_LEGACY_SHARED_DIR: &str = "/storage/emulated/0/Android/media/com.rscode";'
        new_legacy = old_legacy + '\n\n/// The immediately previous builder package id before the Android-Anything rebrand.\n#[cfg(target_os = "android")]\npub(crate) const ANDROID_LEGACY_ARTCRAFT_DIR: &str = "/storage/emulated/0/Android/media/com.artcraft.rscode";'
        t = t.replace(old_legacy, new_legacy, 1)
        t = t.replace(
            "            android_migrate_legacy_shared(Path::new(ANDROID_LEGACY_SHARED_DIR), &dir);",
            "            android_migrate_legacy_shared(Path::new(ANDROID_LEGACY_ARTCRAFT_DIR), &dir);\n            android_migrate_legacy_shared(Path::new(ANDROID_LEGACY_SHARED_DIR), &dir);",
            1,
        )
        t = t.replace(
            "            let updated = text.replace(ANDROID_LEGACY_SHARED_DIR, ANDROID_USER_DATA_DIR);",
            "            let updated = text\n                .replace(ANDROID_LEGACY_ARTCRAFT_DIR, ANDROID_USER_DATA_DIR)\n                .replace(ANDROID_LEGACY_SHARED_DIR, ANDROID_USER_DATA_DIR);",
            1,
        )
        if "ANDROID_LEGACY_ARTCRAFT_DIR" not in t:
            raise SystemExit("main.rs: could not upgrade legacy Android user data constants")
        main_path.write_text(t)
        print("main.rs: Android user data directory upgraded to com.anything.rscode")
    else:
        print("main.rs: Android user data directory already applied")
else:
    anchor = '''fn prepare_user_data(override_dir: Option<&str>) -> anyhow::Result<PathBuf> {
    let dir = match (override_dir, portable::data()) {
'''
    replacement = '''/// RSCode's `~/.rscode` on Android: shared media storage, so settings and extensions can be
/// edited outside the app, without the media scanner picking up its files.
#[cfg(target_os = "android")]
pub(crate) const ANDROID_USER_DATA_DIR: &str = "/storage/emulated/0/Android/media/com.anything.rscode";

/// Earlier builds kept user data under the app id `com.rscode`; move it into the app's actual
/// media directory so all RSCode data lives under `Android/media/com.anything.rscode`.
#[cfg(target_os = "android")]
pub(crate) const ANDROID_LEGACY_SHARED_DIR: &str = "/storage/emulated/0/Android/media/com.rscode";

/// The immediately previous builder package id before the Android-Anything rebrand.
#[cfg(target_os = "android")]
pub(crate) const ANDROID_LEGACY_ARTCRAFT_DIR: &str = "/storage/emulated/0/Android/media/com.artcraft.rscode";

/// Moves one entry from the legacy shared directory into the target tree, merging
/// directories and replacing files. A same-volume rename is fast (extensions and
/// settings move in one step); copy+unlink is the fallback.
#[cfg(target_os = "android")]
fn android_move_shared_entry(source: &Path, target: &Path) -> bool {
    let Ok(metadata) = std::fs::symlink_metadata(source) else {
        return true;
    };
    // Fast path: when the destination doesn't exist yet, rename the whole entry in one
    // operation. Shared-storage FUSE charges per operation, so moving 4k extension files
    // individually before the UI loop starts can hold up Java lifecycle callbacks long
    // enough to ANR the runtime service (and does so badly under low memory).
    if !target.exists() && std::fs::rename(source, target).is_ok() {
        return true;
    }
    if metadata.is_dir() {
        if target.exists() && !target.is_dir() {
            return false;
        }
        if std::fs::create_dir_all(target).is_err() {
            return false;
        }
        let Ok(entries) = std::fs::read_dir(source) else {
            return false;
        };
        let mut moved = true;
        for entry in entries.flatten() {
            if !android_move_shared_entry(&entry.path(), &target.join(entry.file_name())) {
                moved = false;
            }
        }
        if moved {
            let _ = std::fs::remove_dir(source);
        }
        moved
    } else if metadata.is_file() {
        if let Some(parent) = target.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        if target.is_dir() {
            return false;
        }
        if target.exists() {
            let _ = std::fs::remove_file(target);
        }
        if std::fs::rename(source, target).is_ok() {
            return true;
        }
        std::fs::copy(source, target).is_ok() && std::fs::remove_file(source).is_ok()
    } else {
        let _ = std::fs::remove_file(source);
        true
    }
}

/// Extension metadata stores absolute paths under the legacy `com.rscode` media directory;
/// repair them on every startup, including devices that migrated before the rename.
#[cfg(target_os = "android")]
fn android_rewrite_legacy_media_paths(target: &Path) {
    for relative in ["extensions/extensions.json", "languagepacks.json", "User/globalStorage/storage.json"] {
        let path = target.join(relative);
        if let Ok(text) = std::fs::read_to_string(&path) {
            let updated = text
                .replace(ANDROID_LEGACY_ARTCRAFT_DIR, ANDROID_USER_DATA_DIR)
                .replace(ANDROID_LEGACY_SHARED_DIR, ANDROID_USER_DATA_DIR);
            if updated != text {
                let _ = std::fs::write(&path, updated);
            }
        }
    }
}

#[cfg(target_os = "android")]
fn android_migrate_legacy_shared(legacy: &Path, target: &Path) {
    android_rewrite_legacy_media_paths(target);
    if !legacy.is_dir() {
        return;
    }
    let Ok(entries) = std::fs::read_dir(legacy) else {
        return;
    };
    let mut removed_all = true;
    for entry in entries.flatten() {
        if !android_move_shared_entry(&entry.path(), &target.join(entry.file_name())) {
            removed_all = false;
        }
    }
    if removed_all {
        let _ = std::fs::remove_dir(legacy);
    }
}

/// Copy the previous internal `~/.rscode` contents into the shared media directory once, so
/// existing settings and extensions survive the move. Best effort: unreadable files are skipped
/// and the caller still uses the new directory. Files copy concurrently because shared-storage
/// FUSE has high per-file latency.
#[cfg(target_os = "android")]
fn android_migrate_user_data(legacy: &Path, target: &Path) {
    fn collect(source: &Path, target: &Path, files: &mut Vec<(PathBuf, PathBuf)>, dirs: &mut Vec<PathBuf>) {
        let Ok(metadata) = std::fs::symlink_metadata(source) else {
            return;
        };
        if metadata.is_dir() {
            if target.exists() && !target.is_dir() {
                return;
            }
            dirs.push(target.to_path_buf());
            let Ok(entries) = std::fs::read_dir(source) else {
                return;
            };
            for entry in entries.flatten() {
                collect(&entry.path(), &target.join(entry.file_name()), files, dirs);
            }
        } else if metadata.file_type().is_symlink() {
            // Emulated storage may not support symlinks, so follow the link and copy its contents.
            let Ok(real) = std::fs::canonicalize(source) else {
                return;
            };
            if real.is_dir() {
                collect(&real, target, files, dirs);
            } else if !target.exists() {
                files.push((real, target.to_path_buf()));
            }
        } else if metadata.is_file() && !target.exists() {
            files.push((source.to_path_buf(), target.to_path_buf()));
        }
    }
    let marker = target.join(".migrated-from-internal");
    if marker.exists() || !legacy.is_dir() {
        return;
    }
    let mut dirs = Vec::new();
    let mut files = Vec::new();
    if let Ok(entries) = std::fs::read_dir(legacy) {
        for entry in entries.flatten() {
            let name = entry.file_name();
            let name = name.to_string_lossy();
            // Rebuildable caches and logs are skipped; settings and extensions are migrated.
            if matches!(name.as_ref(), "logs" | "CachedData" | "CachedProfilesData" | "CachedExtensionVSIXs" | "Cache" | "Code Cache" | "GPUCache") {
                continue;
            }
            collect(&entry.path(), &target.join(&*name), &mut files, &mut dirs);
        }
    }
    for dir in dirs {
        let _ = std::fs::create_dir_all(&dir);
    }
    let queue = std::sync::Mutex::new(files.into_iter());
    let workers = std::thread::available_parallelism().map_or(4, |parallelism| parallelism.get().min(8));
    std::thread::scope(|scope| {
        for _ in 0..workers {
            scope.spawn(|| loop {
                let next = {
                    let mut queue = queue.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
                    queue.next()
                };
                let Some((source, target)) = next else { break };
                if target.exists() {
                    continue;
                }
                if let Some(parent) = target.parent() {
                    let _ = std::fs::create_dir_all(parent);
                }
                let _ = std::fs::copy(&source, &target);
            });
        }
    });
    let _ = std::fs::write(marker, b"");
}

fn prepare_user_data(override_dir: Option<&str>) -> anyhow::Result<PathBuf> {
    #[cfg(target_os = "android")]
    if override_dir.is_none() && portable::data().is_none() {
        let home = home_dir();
        let dir = PathBuf::from(ANDROID_USER_DATA_DIR);
        if std::fs::create_dir_all(&dir).is_ok() && std::fs::write(dir.join(".nomedia"), b"").is_ok() {
            // com.artcraft.rscode is migrated only by the launcher conflict trampoline when the
            // user chooses "Migrate data and uninstall"; never move it behind their back.
            android_migrate_legacy_shared(Path::new(ANDROID_LEGACY_SHARED_DIR), &dir);
            if let Some(home) = home.as_deref() {
                android_migrate_user_data(&home.join(".rscode"), &dir);
            }
            eprintln!("[user-data] using {}", dir.display());
            return Ok(dir);
        }
        if let Some(home) = home.as_deref() {
            eprintln!(
                "[user-data] cannot use {}, falling back to {}",
                dir.display(),
                home.join(".rscode").display()
            );
        }
    }
    let dir = match (override_dir, portable::data()) {
'''
    if t.count(anchor) != 1:
        raise SystemExit(f"main.rs default_user_data anchor gone (count={t.count(anchor)})")
    main_path.write_text(t.replace(anchor, replacement, 1))
    print("main.rs: Android user data directory added")

# Older builder revisions added an automatic migration from com.artcraft.rscode; that is now
# owned by the conflict trampoline's explicit Migrate choice.
try:
    patched = main_path.read_text()
except OSError:
    patched = ""
cleaned = patched.replace(
    "            android_migrate_legacy_shared(Path::new(ANDROID_LEGACY_ARTCRAFT_DIR), &dir);\n",
    "",
)
if cleaned != patched:
    main_path.write_text(cleaned)

t = log_levels_path.read_text()
if "crate::ANDROID_USER_DATA_DIR" in t:
    print("output/log_levels.rs: Android argv.json path already applied")
else:
    old_argv = '''pub fn argv_file(home: &Path) -> PathBuf {
    match crate::portable::data() {
        Some(portable) => portable.join("argv.json"),
        None => home.join(".rscode/argv.json"),
    }
}
'''
    new_argv = '''pub fn argv_file(home: &Path) -> PathBuf {
    #[cfg(target_os = "android")]
    {
        let _ = home;
        PathBuf::from(crate::ANDROID_USER_DATA_DIR).join("argv.json")
    }
    #[cfg(not(target_os = "android"))]
    {
        match crate::portable::data() {
            Some(portable) => portable.join("argv.json"),
            None => home.join(".rscode/argv.json"),
        }
    }
}
'''
    if t.count(old_argv) != 1:
        raise SystemExit(f"output/log_levels.rs argv_file anchor gone (count={t.count(old_argv)})")
    log_levels_path.write_text(t.replace(old_argv, new_argv, 1))
    print("output/log_levels.rs: Android argv.json path added")
PY

# Android: user data lives on shared storage (FUSE), which does not allow binding a Unix
# domain socket. Keep the single-instance IPC socket in the app's internal temp dir.
python3 - "$SRC_ABS/native/crates/app/src/launch.rs" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
t = p.read_text()
if "// Unix sockets cannot bind on shared storage" in t:
    print("launch.rs: Android internal socket path already applied")
else:
    old = '''pub fn socket_path(user_data: &Path) -> PathBuf {
    if cfg!(windows) {
        return windows_pipe_name(user_data, &crate::VERSION);
    }
    let runtime = if cfg!(target_os = "linux") && std::env::var_os("VSCODE_PORTABLE").is_none_or(|value| value.is_empty()) {
'''
    new = '''pub fn socket_path(user_data: &Path) -> PathBuf {
    if cfg!(windows) {
        return windows_pipe_name(user_data, &crate::VERSION);
    }
    #[cfg(target_os = "android")]
    {
        // Unix sockets cannot bind on shared storage; TMPDIR is the app's internal files/tmp.
        let temp = std::env::temp_dir();
        return unix_socket_path(user_data, &crate::VERSION, Some(temp.as_path()));
    }
    let runtime = if cfg!(target_os = "linux") && std::env::var_os("VSCODE_PORTABLE").is_none_or(|value| value.is_empty()) {
'''
    if t.count(old) != 1:
        raise SystemExit(f"launch.rs socket_path anchor gone (count={t.count(old)})")
    p.write_text(t.replace(old, new, 1))
    print("launch.rs: Android internal socket path added")
PY


# Theme changes must also restyle an open extension README/changelog webview. Extension
# editor webviews are not in webview_panels, so the workbench's restyle pass missed them
# and a theme switch left the description rendered with the previous theme's colors.
python3 - \
    "$SRC_ABS/native/crates/app/src/workbench/webview_panels.rs" \
    "$SRC_ABS/native/crates/app/src/workbench/extension_editor.rs" <<'PY'
from pathlib import Path
import sys
panels_path, editor_path = (Path(arg) for arg in sys.argv[1:3])

t = panels_path.read_text()
old = '''        for webview in self.webview_panels.insets.iter_mut().filter_map(|inset| inset.webview.as_mut()) {
            webview.send("styles", styles.clone());
        }
    }'''
new = '''        for webview in self.webview_panels.insets.iter_mut().filter_map(|inset| inset.webview.as_mut()) {
            webview.send("styles", styles.clone());
        }
        self.restyle_extension_editor_webviews(&styles);
    }'''
if "restyle_extension_editor_webviews(&styles)" in t:
    print("webview_panels.rs: extension editor restyle already wired")
elif t.count(old) != 1:
    raise SystemExit(f"webview_panels.rs restyle anchor gone (count={t.count(old)})")
else:
    panels_path.write_text(t.replace(old, new, 1))
    print("webview_panels.rs: extension editor restyle wired")

t = editor_path.read_text()
if "fn restyle_extension_editor_webviews" in t:
    print("extension_editor.rs: restyle helper already present")
else:
    anchor = '''    fn webview_theme_styles(&self) -> Value {
        let label = self.color_themes.iter().find(|entry| entry.settings_id == self.theme.settings_id).map_or(self.theme.settings_id.clone(), |entry| entry.label.clone());
        webview::theme_data(&self.theme, &label, &self.setting("editor"), self.setting("accessibility.underlineLinks") == true, self.is_motion_reduced())
    }
'''
    if t.count(anchor) != 1:
        raise SystemExit(f"extension_editor.rs webview_theme_styles anchor gone (count={t.count(anchor)})")
    helper = anchor + '''
    /// Theme changes also restyle an open extension README/changelog webview.
    pub(crate) fn restyle_extension_editor_webviews(&mut self, styles: &Value) {
        for editor in &mut self.extension_editors {
            if let Some((_, webview)) = &mut editor.webview {
                webview.send("styles", styles.clone());
            }
        }
    }
'''
    editor_path.write_text(t.replace(anchor, helper, 1))
    print("extension_editor.rs: restyle helper added")
PY

# Android WebView host manager for platform/webview (panels, README, welcome media, notebooks).
cp -f "$ADAPTER/java/com/anything/rscode/RSCodeWebView.java" "$DEST/java/com/anything/rscode/RSCodeWebView.java"
python3 - "$DEST/java/com/anything/rscode/RSCodeActivity.java" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
t = p.read_text()
field_anchor = "    @Override\n    protected void onCreate(Bundle savedInstanceState) {"
if field_anchor not in t:
    raise SystemExit("RSCodeActivity.java template onCreate anchor gone")
if "sNativeOwner" not in t:
    t = t.replace(field_anchor,
        "    private static volatile RSCodeActivity sNativeOwner;\n"
        "    private boolean duplicateInstance = false;\n"
        "    private TermuxBroker termuxBroker;\n\n" + field_anchor, 1)
create_anchor = (
    "    @Override\n"
    "    protected void onCreate(Bundle savedInstanceState) {\n"
    "        super.onCreate(savedInstanceState);\n"
)
if "RSCodeActivity owner = sNativeOwner;" not in t:
    if create_anchor not in t:
        raise SystemExit("RSCodeActivity.java template super.onCreate anchor gone")
    init_calls = (
        "        RSCodeRuntimeService.ensureStarted(this);\n"
        "        RSCodeProotInstaller.refreshDns(this);\n"
        "        RSCodeProotInstaller.startNetworkMonitor(this);\n"
        "        RSCodeProotInstaller.ensurePackageWrappers(this);\n"
        "        termuxBroker = new TermuxBroker(this);\n"
        "        termuxBroker.start();\n"
    )
    new_create = (
        "    @Override\n"
        "    protected void onCreate(Bundle savedInstanceState) {\n"
        "        RSCodeActivity owner = sNativeOwner;\n"
        "        if (owner == null || owner == this || owner.isDestroyed()) {\n"
        "            sNativeOwner = this;\n"
        "        } else {\n"
        "            duplicateInstance = true;\n"
        "        }\n"
        "        super.onCreate(savedInstanceState);\n" + init_calls
    )
    t = t.replace(create_anchor, new_create, 1)
resume_old = '''    @Override
    protected void onResume() {
        super.onResume();
        suppressSelectionHandles();
    }
'''
resume_new = '''    @Override
    protected void onResume() {
        super.onResume();
        RSCodeRuntimeService.ensureStarted(this);
        RSCodeProotInstaller.refreshDns(this);
        if (termuxBroker != null) termuxBroker.onActivityResumed();
        suppressSelectionHandles();
    }
'''
if resume_old in t:
    t = t.replace(resume_old, resume_new, 1)
elif "RSCodeProotInstaller.refreshDns(this);\n        if (termuxBroker != null) termuxBroker.onActivityResumed();" not in t:
    raise SystemExit("RSCodeActivity.java template onResume anchor gone")
old_destroy = '''    @Override
    protected void onDestroy() {
        try {
            if (audioManager != null) {
                audioManager.setSpeakerphoneOn(originalSpeakerphoneOn);
                audioManager.setMode(originalAudioMode);
            }
        } catch (Throwable error) {
            ALogger.e(TAG, "Could not restore audio routing", error);
        }
        if (isFinishing()) {
            io.shutdown();
            try {
                if (!io.awaitTermination(20, TimeUnit.SECONDS)) {
                    ALogger.w(TAG, "staged copies still copying after 20 s; ending anyway");
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
            ALogger.i(TAG, "finished; ending the process");
            android.os.Process.killProcess(android.os.Process.myPid());
        }
        super.onDestroy();
    }
'''
new_destroy = '''    @Override
    protected void onDestroy() {
        if (duplicateInstance) {
            super.onDestroy();
            return;
        }
        try {
            if (audioManager != null) {
                audioManager.setSpeakerphoneOn(originalSpeakerphoneOn);
                audioManager.setMode(originalAudioMode);
            }
        } catch (Throwable error) {
            ALogger.e(TAG, "Could not restore audio routing", error);
        }
        if (isFinishing()) {
            io.shutdown();
            try {
                if (!io.awaitTermination(20, TimeUnit.SECONDS)) {
                    ALogger.w(TAG, "staged copies still copying after 20 s; ending anyway");
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        }
        // android_main relaunches a second Activity in a fresh process. End the owner process
        // on any teardown too so a later launch (including after low-memory Activity
        // destruction) starts with clean native state instead of re-entering the workbench.
        if (termuxBroker != null) termuxBroker.stop();
        RSCodeRuntimeService.stop(this);
        ALogger.i(TAG, "activity destroyed (finishing=" + isFinishing() + "); ending the process");
        android.os.Process.killProcess(android.os.Process.myPid());
        super.onDestroy();
    }
'''
if old_destroy in t:
    t = t.replace(old_destroy, new_destroy, 1)
elif "activity destroyed (finishing=" not in t:
    raise SystemExit("RSCodeActivity.java template onDestroy block anchor gone")
p.write_text(t)
print("RSCodeActivity.java: TermuxBroker + RSCodeRuntimeService + single-instance lifecycle wired in")
PY

# In-workbench Linux Backend Setup: GPUI's modal editor talks to the activity through these
# small JNI-facing methods; the backend/installer stay in Java.
python3 - "$DEST/java/com/anything/rscode/RSCodeActivity.java" <<'JAVA_PATCH'
from pathlib import Path
import sys
p = Path(sys.argv[1])
t = p.read_text()
if "rscodeBackendStatus" not in t:
    anchor = "    public int getSafeInsetBottom() {"
    if anchor not in t:
        raise SystemExit("RSCodeActivity.java getSafeInsetBottom anchor gone")
    methods = """    public String rscodeBackendStatus() {
        return RSCodeBackend.statusJson(this);
    }

    public String rscodeDistros() {
        return RSCodeBackend.distrosJson();
    }

    public void rscodeStartInstall(final String id) {
        RSCodeBackend.startInstall(getApplicationContext(), id);
    }

    public void rscodeSelectBackend(final String value) {
        RSCodeBackend.writeBackend(this, value);
        if (termuxBroker != null) termuxBroker.onBackendChanged();
    }

"""
    t = t.replace(anchor, methods + anchor, 1)
    p.write_text(t)
    print("RSCodeActivity.java: Linux backend setup bridge added")
else:
    print("RSCodeActivity.java: Linux backend setup bridge already present")
JAVA_PATCH

# rscodeRelaunch: android_main calls it when Android created a second Activity in a process
# whose workbench already ran (its process-wide state cannot be set up twice).
python3 - "$DEST/java/com/anything/rscode/RSCodeActivity.java" <<'PY'
from pathlib import Path
import sys

p = Path(sys.argv[1])
t = p.read_text()
if "public void rscodeRelaunch()" in t:
    print("RSCodeActivity.java: relaunch already present")
    raise SystemExit(0)
method = '''
    /**
     * Restarts RSCode in a new process: the launch intent is started while this Activity is in
     * the foreground, then the process ends and Android starts the Activity in a fresh one.
     */
    public void rscodeRelaunch() {
        try {
            android.content.Intent launch = getPackageManager().getLaunchIntentForPackage(getPackageName());
            if (launch != null) {
                launch.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK
                        | android.content.Intent.FLAG_ACTIVITY_CLEAR_TASK);
                startActivity(launch);
            }
        } catch (Throwable error) {
            android.util.Log.e("RSCodeActivity", "Cannot relaunch RSCode", error);
        }
        android.os.Process.killProcess(android.os.Process.myPid());
    }
'''
head, brace, tail = t.rpartition("\n}")
if not brace:
    raise SystemExit("RSCodeActivity has no closing brace")
p.write_text(head + "\n" + method + brace + tail)
print("RSCodeActivity.java: relaunch added")
PY

# SAF host for RSCode: all-files-access gate in front of the generated pickers (opened folders
# and files resolve to real paths the workbench can read only with MANAGE_EXTERNAL_STORAGE),
# real-primary-path returns for open/save, folder picker starting at the storage root, and the
# Termux package visibility + RUN_COMMAND declarations its broker needs.
python3 - "$DEST/java/com/anything/rscode/RSCodeActivity.java" "$DEST/Cargo.toml" <<'PY'
from pathlib import Path
import sys
java = Path(sys.argv[1]); cargo_toml = Path(sys.argv[2])
t = java.read_text()

# 1. All-files gate: gpui_android's prompt_for_paths calls the *WithAccess entry points; without
#    the grant they route to the All files access settings first and dispatch once granted.
gate = '''
    private static final int REQ_ALLFILES = 0x5047;
    private final java.util.Map<Long, String> pendingAfterAllFiles = new java.util.concurrent.ConcurrentHashMap<>();
    private final java.util.Map<Long, String> pendingSaveNames = new java.util.concurrent.ConcurrentHashMap<>();

    private boolean needsAllFilesAccess() {
        return android.os.Build.VERSION.SDK_INT >= 30 && !android.os.Environment.isExternalStorageManager();
    }

    public void safRequestFolderWithAccess(final long id) {
        if (needsAllFilesAccess()) { askAllFilesAccess(id, "folder", null); }
        else { safRequestFolder(id); }
    }

    public void safRequestOpenWithAccess(final long id, final boolean multiple) {
        if (needsAllFilesAccess()) { askAllFilesAccess(id, "open", null); }
        else { safRequestOpen(id, multiple); }
    }

    public void safRequestSaveWithAccess(final long id, final String suggestedName) {
        if (needsAllFilesAccess()) { askAllFilesAccess(id, "save", suggestedName); }
        else { safRequestSave(id, suggestedName); }
    }

    private void askAllFilesAccess(final long id, final String kind, final String suggestedName) {
        pendingAfterAllFiles.put(id, kind);
        if (suggestedName != null) pendingSaveNames.put(id, suggestedName);
        requestIds.put(REQ_ALLFILES, id);
        runOnUiThread(() -> {
            try {
                Intent intent = new Intent(android.provider.Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION);
                intent.setData(Uri.parse("package:" + getPackageName()));
                startActivityForResult(intent, REQ_ALLFILES);
            } catch (Exception e) {
                try {
                    Intent intent = new Intent(android.provider.Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION);
                    startActivityForResult(intent, REQ_ALLFILES);
                } catch (Exception e2) {
                    pendingAfterAllFiles.remove(id);
                    pendingSaveNames.remove(id);
                    enqueueError(id, kind, "Could not open All files access settings: " + e2);
                }
            }
        });
    }

    // Resolve a single-document URI on the primary volume to a real path (the workbench opens
    // folders/files by path; staged copies would disconnect edits from the originals).
    private String docToPath(Uri doc) {
        try {
            String documentId = android.provider.DocumentsContract.getDocumentId(doc);
            if (documentId == null) return null;
            int colon = documentId.indexOf(':');
            if (colon < 0) return null;
            String volume = documentId.substring(0, colon);
            String relative = documentId.substring(colon + 1);
            File base;
            if ("primary".equalsIgnoreCase(volume)) {
                base = Environment.getExternalStorageDirectory();
            } else {
                base = new File("/storage/" + volume);
                if (!base.exists()) return null;
            }
            return relative.isEmpty() ? base.getAbsolutePath() : new File(base, relative).getAbsolutePath();
        } catch (Exception e) {
            return null;
        }
    }

'''
if "safRequestFolderWithAccess" not in t:
    anchor = "    protected void onActivityResult(int requestCode, int resultCode, Intent data) {"
    full = "    @Override\n" + anchor
    assert full in t, "onActivityResult anchor gone"
    t = t.replace(full, gate + full, 1)

# 2. Route REQ_ALLFILES returns: granted -> dispatch the pending picker, else cancel.
guard = "        if (requestCode != REQ_OPEN && requestCode != REQ_SAVE && requestCode != REQ_FOLDER) return;"
assert guard in t, "onActivityResult request-code guard gone"
t = t.replace(guard, "        if (requestCode != REQ_OPEN && requestCode != REQ_SAVE && requestCode != REQ_FOLDER && requestCode != REQ_ALLFILES) return;", 1)
after_id = "        if (boxedId == null) return;\n        final long id = boxedId;\n"
assert t.count(after_id) == 1, "onActivityResult boxedId anchor gone or ambiguous"
dispatch = after_id + '''
        if (requestCode == REQ_ALLFILES) {
            String pendingKind = pendingAfterAllFiles.remove(id);
            if (pendingKind == null) return;
            if (needsAllFilesAccess()) {
                pendingSaveNames.remove(id);
                enqueueCancel(id, pendingKind);
            } else if ("folder".equals(pendingKind)) {
                safRequestFolder(id);
            } else if ("save".equals(pendingKind)) {
                safRequestSave(id, pendingSaveNames.remove(id));
            } else {
                safRequestOpen(id, true);
            }
            return;
        }
'''
t = t.replace(after_id, dispatch, 1)

# 3. Open/save return real primary paths when all-files access is granted.
save_old = """                File stage = newStageFile(name, uri);
                rememberUri(stage, uri, true);
                enqueueSave(id, stage.getAbsolutePath());"""
save_new = """                String realPath = docToPath(uri);
                if (realPath != null && !needsAllFilesAccess()) {
                    rememberUri(new File(realPath), uri, true);
                    enqueueSave(id, realPath);
                } else {
                    File stage = newStageFile(name, uri);
                    rememberUri(stage, uri, true);
                    enqueueSave(id, stage.getAbsolutePath());
                }"""
assert save_old in t, "REQ_SAVE staging block gone"
t = t.replace(save_old, save_new, 1)

open_old = """                    File stage = newStageFile(displayName(uri), uri);
                    copyUriToFile(uri, stage);
                    rememberUri(stage, uri);
                    paths.put(stage.getAbsolutePath());"""
open_new = """                    String realPath = docToPath(uri);
                    if (realPath != null && !needsAllFilesAccess()) {
                        rememberUri(new File(realPath), uri);
                        paths.put(realPath);
                    } else {
                        File stage = newStageFile(displayName(uri), uri);
                        copyUriToFile(uri, stage);
                        rememberUri(stage, uri);
                        paths.put(stage.getAbsolutePath());
                    }"""
assert open_old in t, "REQ_OPEN staging block gone"
t = t.replace(open_old, open_new, 1)

# 4. Folder picker starts at the storage root instead of Documents.
assert '"primary:Documents"' in t, "folder picker initial URI gone"
t = t.replace('"primary:Documents"', '"primary:"', 1)

# 5. Open folders picked from Termux's DocumentsProvider (com.termux.documents, #315) by
#    mirroring into files/termux-workspaces/<slug>, registering <mirror>\t<termux>\t<treeUri>
#    in files/coiman-termux/mounts.tsv for termux_shim.c, and syncing edits both ways.
if "TERMUX_AUTHORITY.equals(tree.getAuthority())" not in t:
    folder_old = """        if (requestCode == REQ_FOLDER) {
            Uri tree = data.getData();
            String path = tree == null ? null : treeToPath(tree);
            if (path == null) {
                enqueueError(id, kind, "Only folders on device storage can be opened");
                return;
            }"""
    folder_new = """        if (requestCode == REQ_FOLDER) {
            Uri tree = data.getData();
            if (tree != null && TERMUX_AUTHORITY.equals(tree.getAuthority())) {
                persistPermission(tree, data);
                io.execute(() -> openTermuxTree(id, tree));
                return;
            }
            String path = tree == null ? null : treeToPath(tree);
            if (path == null) {
                enqueueError(id, kind, "Only folders on device storage or Termux can be opened");
                return;
            }"""
    assert folder_old in t, "REQ_FOLDER branch gone"
    t = t.replace(folder_old, folder_new, 1)

if "loadTermuxMounts();" not in t:
    broker_start = "        termuxBroker.start();\n"
    assert broker_start in t, "termuxBroker.start() anchor gone"
    t = t.replace(broker_start, broker_start + "        loadTermuxMounts();\n", 1)

if "startTermuxMountSyncLoop();" not in t:
    resume_anchor = "        if (termuxBroker != null) termuxBroker.onActivityResumed();\n"
    assert resume_anchor in t, "termuxBroker.onActivityResumed() anchor gone"
    t = t.replace(
        resume_anchor,
        resume_anchor + "        startTermuxMountSyncLoop();\n",
        1,
    )

if "private void openTermuxTree(long id, Uri tree)" not in t:
    t_stripped = t.rstrip()
    assert t_stripped.endswith("}"), "RSCodeActivity.java no longer ends with }"
    t = t_stripped[:-1] + r"""
    private static final String TERMUX_AUTHORITY = "com.termux.documents";
    private static final String TERMUX_HOME_DOC_ID = "/data/data/com.termux/files/home";

    private static class TermuxMount {
        final File mirrorRoot;
        final String termuxRoot;
        final Uri treeUri;
        final String treeDocId;
        final java.util.Map<String, String> dirDocIds = new java.util.HashMap<>();
        final java.util.Map<String, TermuxEntry> files = new java.util.HashMap<>();
        long lastPullMs = 0L;

        TermuxMount(File mirrorRoot, String termuxRoot, Uri treeUri, String treeDocId) {
            this.mirrorRoot = mirrorRoot;
            this.termuxRoot = termuxRoot;
            this.treeUri = treeUri;
            this.treeDocId = treeDocId;
            this.dirDocIds.put("", treeDocId);
        }
    }

    private static class TermuxEntry {
        Uri docUri;
        String docId;
        long localMtime;
        long localSize;
        long remoteMtime;
        long remoteSize;

        TermuxEntry(Uri docUri, String docId, long lm, long ls, long rm, long rs) {
            this.docUri = docUri;
            this.docId = docId;
            this.localMtime = lm;
            this.localSize = ls;
            this.remoteMtime = rm;
            this.remoteSize = rs;
        }
    }

    private final java.util.Map<String, TermuxMount> termuxMounts = new java.util.LinkedHashMap<>();
    private final java.util.concurrent.atomic.AtomicBoolean termuxSyncBusy =
            new java.util.concurrent.atomic.AtomicBoolean(false);
    private java.util.concurrent.ScheduledExecutorService termuxSyncScheduler;
    private java.util.concurrent.ScheduledFuture<?> termuxSyncFuture;

    @Override
    protected void onPause() {
        stopTermuxMountSyncLoop();
        syncTermuxMounts();
        super.onPause();
    }

    private void startTermuxMountSyncLoop() {
        if (termuxSyncScheduler == null || termuxSyncScheduler.isShutdown()) {
            termuxSyncScheduler = java.util.concurrent.Executors.newSingleThreadScheduledExecutor();
        }
        if (termuxSyncFuture != null && !termuxSyncFuture.isCancelled()) return;
        termuxSyncFuture = termuxSyncScheduler.scheduleWithFixedDelay(
                this::syncTermuxMounts, 2L, 3L, TimeUnit.SECONDS);
    }

    private void stopTermuxMountSyncLoop() {
        if (termuxSyncFuture != null) {
            termuxSyncFuture.cancel(false);
            termuxSyncFuture = null;
        }
    }

    private static boolean shouldSkipTermuxSubdir(String relPath, String name) {
        if ("target".equals(name) || "node_modules".equals(name) || ".venv".equals(name)
                || "__pycache__".equals(name) || ".gradle".equals(name)) {
            return true;
        }
        return relPath.equals(".git/objects") || relPath.startsWith(".git/objects/");
    }

    private static boolean shouldSkipLocalPushDir(String name) {
        return ".git".equals(name) || "target".equals(name) || "node_modules".equals(name)
                || ".venv".equals(name) || "__pycache__".equals(name) || ".gradle".equals(name);
    }

    private static String termuxSlug(String termuxPath) {
        String base = new File(termuxPath).getName();
        if (base == null || base.isEmpty()) base = "termux";
        String safe = base.replaceAll("[^A-Za-z0-9._-]", "_");
        return safe + "-" + Integer.toHexString(termuxPath.hashCode());
    }

    private void openTermuxTree(long id, Uri tree) {
        try {
            String treeDocId = android.provider.DocumentsContract.getTreeDocumentId(tree);
            if (treeDocId == null || treeDocId.isEmpty()) {
                enqueueError(id, "folder", "Could not resolve Termux folder path");
                return;
            }
            String termuxRoot = treeDocId.startsWith("/") ? treeDocId : TERMUX_HOME_DOC_ID;
            File mirrorRoot = new File(new File(getFilesDir(), "termux-workspaces"), termuxSlug(termuxRoot));
            mirrorRoot.mkdirs();
            TermuxMount mount = new TermuxMount(mirrorRoot, termuxRoot, tree, treeDocId);
            pullTermuxSubtree(mount, "", treeDocId, false);
            mount.lastPullMs = System.currentTimeMillis();
            synchronized (termuxMounts) {
                termuxMounts.put(mirrorRoot.getAbsolutePath(), mount);
            }
            writeTermuxMountsTsv();
            ALogger.i(TAG, "Opened Termux folder " + termuxRoot + " -> " + mirrorRoot.getAbsolutePath());
            JSONArray paths = new JSONArray();
            paths.put(mirrorRoot.getAbsolutePath());
            JSONObject result = base(id, "folder", "ok");
            result.put("paths", paths);
            results.offer(result.toString());
        } catch (Throwable t) {
            ALogger.e(TAG, "Failed to open Termux tree", t);
            enqueueError(id, "folder", "Could not open Termux folder: " + t.getMessage());
        }
    }

    private void writeTermuxMountsTsv() {
        File reqDir = new File(getFilesDir(), "coiman-termux");
        reqDir.mkdirs();
        File mountsFile = new File(reqDir, "mounts.tsv");
        java.util.LinkedHashSet<String> seenMirrors = new java.util.LinkedHashSet<>();
        StringBuilder sb = new StringBuilder();
        synchronized (termuxMounts) {
            for (TermuxMount m : termuxMounts.values()) {
                String mirror = m.mirrorRoot.getAbsolutePath();
                seenMirrors.add(mirror);
                sb.append(mirror)
                        .append('\t')
                        .append(m.termuxRoot)
                        .append('\t')
                        .append(m.treeUri.toString())
                        .append('\n');
            }
        }
        if (mountsFile.isFile()) {
            try {
                byte[] existing = java.nio.file.Files.readAllBytes(mountsFile.toPath());
                for (String line : new String(existing, java.nio.charset.StandardCharsets.UTF_8).split("\\r?\\n")) {
                    String trimmed = line.trim();
                    if (trimmed.isEmpty()) continue;
                    String[] parts = trimmed.split("\\t");
                    if (parts.length >= 2 && !seenMirrors.contains(parts[0]) && parts.length < 3) {
                        sb.append(trimmed).append('\n');
                    }
                }
            } catch (Exception ignored) {
            }
        }
        try (FileOutputStream out = new FileOutputStream(mountsFile)) {
            out.write(sb.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8));
        } catch (Exception e) {
            ALogger.w(TAG, "Could not write mounts.tsv", e);
        }
    }

    private void loadTermuxMounts() {
        File mountsFile = new File(new File(getFilesDir(), "coiman-termux"), "mounts.tsv");
        if (!mountsFile.isFile()) return;
        io.execute(() -> {
            try {
                byte[] bytes = java.nio.file.Files.readAllBytes(mountsFile.toPath());
                String content = new String(bytes, java.nio.charset.StandardCharsets.UTF_8);
                for (String line : content.split("\\r?\\n")) {
                    String[] parts = line.split("\\t");
                    if (parts.length < 3) continue;
                    File mirrorRoot = new File(parts[0]);
                    String termuxRoot = parts[1];
                    Uri tree = Uri.parse(parts[2]);
                    String treeDocId = android.provider.DocumentsContract.getTreeDocumentId(tree);
                    if (treeDocId == null || treeDocId.isEmpty()) continue;
                    TermuxMount mount = new TermuxMount(mirrorRoot, termuxRoot, tree, treeDocId);
                    pullTermuxSubtree(mount, "", treeDocId, true);
                    mount.lastPullMs = System.currentTimeMillis();
                    synchronized (termuxMounts) {
                        termuxMounts.put(mirrorRoot.getAbsolutePath(), mount);
                    }
                }
            } catch (Throwable t) {
                ALogger.w(TAG, "Could not restore Termux mounts", t);
            }
        });
    }

    private void pullTermuxSubtree(TermuxMount mount, String relPrefix, String parentDocId, boolean isRestore) {
        android.content.ContentResolver resolver = getContentResolver();
        Uri childrenUri = android.provider.DocumentsContract.buildChildDocumentsUriUsingTree(
                mount.treeUri, parentDocId);
        String[] proj = new String[] {
                android.provider.DocumentsContract.Document.COLUMN_DOCUMENT_ID,
                android.provider.DocumentsContract.Document.COLUMN_DISPLAY_NAME,
                android.provider.DocumentsContract.Document.COLUMN_MIME_TYPE,
                android.provider.DocumentsContract.Document.COLUMN_LAST_MODIFIED,
                android.provider.DocumentsContract.Document.COLUMN_SIZE
        };
        try (android.database.Cursor c = resolver.query(childrenUri, proj, null, null, null)) {
            if (c == null) return;
            while (c.moveToNext()) {
                String docId = c.getString(0);
                String name = c.getString(1);
                String mime = c.getString(2);
                long remoteMtime = c.isNull(3) ? 0L : c.getLong(3);
                long remoteSize = c.isNull(4) ? 0L : c.getLong(4);
                if (docId == null || name == null) continue;
                String rel = relPrefix.isEmpty() ? name : (relPrefix + "/" + name);
                boolean isDir = android.provider.DocumentsContract.Document.MIME_TYPE_DIR.equals(mime);
                if (isDir) {
                    if (shouldSkipTermuxSubdir(rel, name)) continue;
                    new File(mount.mirrorRoot, rel).mkdirs();
                    mount.dirDocIds.put(rel, docId);
                    pullTermuxSubtree(mount, rel, docId, isRestore);
                    continue;
                }
                if (remoteSize > 16L * 1024L * 1024L) continue;
                File local = new File(mount.mirrorRoot, rel);
                Uri docUri = android.provider.DocumentsContract.buildDocumentUriUsingTree(
                        mount.treeUri, docId);
                if (isRestore && local.exists()) {
                    long lm = local.lastModified();
                    long ls = local.length();
                    if (lm > remoteMtime) {
                        // Keep newer unsynced local edits; next push will send them back to Termux.
                        mount.files.put(rel, new TermuxEntry(docUri, docId, lm - 1L, ls, remoteMtime, remoteSize));
                        continue;
                    }
                    if (lm == remoteMtime && ls == remoteSize) {
                        mount.files.put(rel, new TermuxEntry(docUri, docId, lm, ls, remoteMtime, remoteSize));
                        continue;
                    }
                }
                TermuxEntry prev = mount.files.get(rel);
                if (prev != null && local.exists()
                        && (local.lastModified() != prev.localMtime || local.length() != prev.localSize)) {
                    continue;
                }
                if (prev != null && local.exists()
                        && remoteMtime == prev.remoteMtime && remoteSize == prev.remoteSize) {
                    continue;
                }
                try {
                    if (local.getParentFile() != null) local.getParentFile().mkdirs();
                    try (InputStream in = resolver.openInputStream(docUri)) {
                        if (in == null) continue;
                        try (OutputStream out = new FileOutputStream(local)) {
                            byte[] buf = new byte[64 * 1024];
                            int n;
                            while ((n = in.read(buf)) != -1) out.write(buf, 0, n);
                        }
                    }
                    mount.files.put(rel, new TermuxEntry(
                            docUri, docId, local.lastModified(), local.length(), remoteMtime, remoteSize));
                } catch (Exception e) {
                    ALogger.w(TAG, "Skipping unreadable Termux file " + rel + ": " + e.getMessage());
                }
            }
        } catch (Throwable t) {
            ALogger.w(TAG, "Could not list Termux directory " + relPrefix + ": " + t.getMessage());
        }
    }

    private String ensureTermuxDirDocId(TermuxMount mount, String relDir) throws Exception {
        String existing = mount.dirDocIds.get(relDir);
        if (existing != null) return existing;
        int slash = relDir.lastIndexOf('/');
        String parentRel = slash > 0 ? relDir.substring(0, slash) : "";
        String name = slash > 0 ? relDir.substring(slash + 1) : relDir;
        String parentDocId = ensureTermuxDirDocId(mount, parentRel);
        Uri parentUri = android.provider.DocumentsContract.buildDocumentUriUsingTree(
                mount.treeUri, parentDocId);
        Uri created = android.provider.DocumentsContract.createDocument(
                getContentResolver(), parentUri, android.provider.DocumentsContract.Document.MIME_TYPE_DIR, name);
        if (created == null) throw new java.io.IOException("createDocument returned null for " + relDir);
        String docId = android.provider.DocumentsContract.getDocumentId(created);
        mount.dirDocIds.put(relDir, docId);
        return docId;
    }

    private void pushLocalChanges(TermuxMount mount, File dir, String relPrefix) {
        File[] children = dir.listFiles();
        if (children == null) return;
        android.content.ContentResolver resolver = getContentResolver();
        for (File child : children) {
            String name = child.getName();
            if (child.isDirectory()) {
                if (shouldSkipLocalPushDir(name)) continue;
                String rel = relPrefix.isEmpty() ? name : (relPrefix + "/" + name);
                pushLocalChanges(mount, child, rel);
                continue;
            }
            if (!child.isFile()) continue;
            String rel = relPrefix.isEmpty() ? name : (relPrefix + "/" + name);
            long lm = child.lastModified();
            long ls = child.length();
            TermuxEntry entry = mount.files.get(rel);
            if (entry != null && lm == entry.localMtime && ls == entry.localSize) {
                continue;
            }
            try {
                Uri docUri = entry != null ? entry.docUri : null;
                String docId = entry != null ? entry.docId : null;
                if (docUri == null) {
                    int slash = rel.lastIndexOf('/');
                    String parentRel = slash > 0 ? rel.substring(0, slash) : "";
                    String parentDocId = ensureTermuxDirDocId(mount, parentRel);
                    Uri parentUri = android.provider.DocumentsContract.buildDocumentUriUsingTree(
                            mount.treeUri, parentDocId);
                    docUri = android.provider.DocumentsContract.createDocument(
                            resolver, parentUri, mimeFor(name), name);
                    if (docUri == null) continue;
                    docId = android.provider.DocumentsContract.getDocumentId(docUri);
                }
                OutputStream out = openSafOutputStream(docUri);
                if (out == null) continue;
                try (InputStream in = new FileInputStream(child); OutputStream target = out) {
                    byte[] buf = new byte[64 * 1024];
                    int n;
                    while ((n = in.read(buf)) != -1) target.write(buf, 0, n);
                    target.flush();
                }
                long[] remoteMeta = queryDocStamp(docUri);
                mount.files.put(rel, new TermuxEntry(docUri, docId, lm, ls, remoteMeta[0], remoteMeta[1]));
            } catch (Exception e) {
                ALogger.w(TAG, "Could not push " + rel + " to Termux: " + e.getMessage());
            }
        }
    }

    private long[] queryDocStamp(Uri docUri) {
        String[] proj = new String[] {
                android.provider.DocumentsContract.Document.COLUMN_LAST_MODIFIED,
                android.provider.DocumentsContract.Document.COLUMN_SIZE
        };
        try (android.database.Cursor c = getContentResolver().query(docUri, proj, null, null, null)) {
            if (c != null && c.moveToFirst()) {
                return new long[] {
                        c.isNull(0) ? 0L : c.getLong(0),
                        c.isNull(1) ? 0L : c.getLong(1)
                };
            }
        } catch (Throwable ignored) {
        }
        return new long[] { 0L, 0L };
    }

    public void syncTermuxMounts() {
        boolean hasMounts;
        synchronized (termuxMounts) {
            hasMounts = !termuxMounts.isEmpty();
        }
        if (!hasMounts || !termuxSyncBusy.compareAndSet(false, true)) return;
        io.execute(() -> {
            try {
                java.util.List<TermuxMount> snapshot;
                synchronized (termuxMounts) {
                    snapshot = new java.util.ArrayList<>(termuxMounts.values());
                }
                long now = System.currentTimeMillis();
                for (TermuxMount mount : snapshot) {
                    pushLocalChanges(mount, mount.mirrorRoot, "");
                    if (now - mount.lastPullMs >= 2500L) {
                        pullTermuxSubtree(mount, "", mount.treeDocId, false);
                        mount.lastPullMs = System.currentTimeMillis();
                    }
                }
            } catch (Throwable t) {
                ALogger.w(TAG, "Termux mount sync failed", t);
            } finally {
                termuxSyncBusy.set(false);
            }
        });
    }
}
"""

java.write_text(t)
print("RSCodeActivity.java: SAF all-files gate + real-path returns + Termux SAF folder mirror (#315)")

# The packaged AndroidManifest.xml is rendered from this Cargo.toml's
# [package.metadata.android] (lib/android_project.py), so the Termux declarations go here:
# RUN_COMMAND permission (the broker requests it at start) and a <queries> package entry
# (without it PackageManager reports com.termux as not installed on Android 11+).
c = cargo_toml.read_text()
if 'com.termux.permission.RUN_COMMAND' not in c:
    anchor = "\n[package.metadata.android.application]\n"
    assert anchor in c, "DEST Cargo.toml application section gone"
    addition = '''
[[package.metadata.android.uses_permission]]
name = "com.termux.permission.RUN_COMMAND"

[[package.metadata.android.queries]]
package = "com.termux"
'''
    c = c.replace(anchor, addition + anchor, 1)
    cargo_toml.write_text(c)
print("DEST Cargo.toml: Termux RUN_COMMAND permission + queries package")
PY

# A physical keyboard is connected: no on-screen keyboard, as Android's own rule (unless the
# user turned on "Show on-screen keyboard while physical keyboard is active"). The template
# re-showed it on every window focus with an explicit request, which ignores the hardware
# keyboard, so it popped up after each app switch or dialog.
python3 - "$DEST/java/com/anything/rscode/RSCodeActivity.java" <<'PY'
from pathlib import Path
import sys

p = Path(sys.argv[1])
t = p.read_text()
if "public boolean softKeyboardAllowed()" in t:
    print("RSCodeActivity.java: physical-keyboard rule already present")
    raise SystemExit(0)
for show in ("imm.showSoftInput(inputView, implicit ? InputMethodManager.SHOW_IMPLICIT : 0);",
             "imm.showSoftInput(inputView, imeShowImplicitFlag ? InputMethodManager.SHOW_IMPLICIT : 0);"):
    if t.count(show) != 1:
        raise SystemExit(f"RSCodeActivity showSoftInput anchor gone (count={t.count(show)}): {show}")
    t = t.replace(show, "if (softKeyboardAllowed()) " + show, 1)
method = '''
    /**
     * Whether the on-screen keyboard may open: not while a physical keyboard is connected,
     * unless the user asked Android to show it anyway (Settings, "Show on-screen keyboard while
     * physical keyboard is active"). Any thread.
     */
    public boolean softKeyboardAllowed() {
        try {
            android.content.res.Configuration config = getResources().getConfiguration();
            boolean hardware = config.keyboard == android.content.res.Configuration.KEYBOARD_QWERTY
                    && config.hardKeyboardHidden == android.content.res.Configuration.HARDKEYBOARDHIDDEN_NO;
            if (!hardware) return true;
            return android.provider.Settings.Secure.getInt(
                    getContentResolver(), "show_ime_with_hard_keyboard", 0) == 1;
        } catch (Throwable ignored) {
            return true;
        }
    }
'''
head, brace, tail = t.rpartition("\n}")
if not brace:
    raise SystemExit("RSCodeActivity has no closing brace")
p.write_text(head + "\n" + method + brace + tail)
print("RSCodeActivity.java: no on-screen keyboard while a physical one is connected")
PY

# Soft keyboard inset + clipboard host for the GPUI Android platform.
# - getImeInsetBottom() reports the visible IME height (physical px) from the latest
#   WindowInsets dispatch; gpui_android polls it and shrinks the GPUI layout height so
#   the UI redraws above the keyboard even when edge-to-edge adjustResize is ignored.
# - setClipboardText()/getClipboardText() back GPUI's clipboard API (editor copy/paste).
python3 - "$DEST/java/com/anything/rscode/RSCodeActivity.java" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
t = p.read_text()

if "imeInsetBottom" not in t:
    anchor = "    private int lastInsetsHash = -1;\n"
    if anchor not in t:
        raise SystemExit("RSCodeActivity.java lastInsetsHash anchor gone")
    t = t.replace(anchor, anchor + "    // Bottom IME inset in physical pixels, refreshed from WindowInsets dispatches.\n    private volatile int imeInsetBottom = 0;\n", 1)

hash_anchor = "            int hash = (top & 0xFF) ^ ((bottom & 0xFF) << 8) ^ ((left & 0xFF) << 16) ^ ((right & 0xFF) << 24);\n"
ime_update = '''            int imeBottom = 0;
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                WindowInsets currentInsets = insets != null ? insets : decor.getRootWindowInsets();
                if (currentInsets != null) {
                    imeBottom = currentInsets.getInsets(WindowInsets.Type.ime()).bottom;
                }
            }
            if (imeBottom != imeInsetBottom) {
                imeInsetBottom = imeBottom;
                try {
                    dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_UNKNOWN));
                    dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, KeyEvent.KEYCODE_UNKNOWN));
                } catch (Throwable ignored) {}
            }
'''
if ime_update not in t and "KeyboardRedraw.updateIme" not in t:
    if t.count(hash_anchor) != 1:
        raise SystemExit(f"RSCodeActivity.java applyCaptionBarInsets anchor gone (count={t.count(hash_anchor)})")
    t = t.replace(hash_anchor, ime_update + hash_anchor, 1)

if "getSmallestScreenWidthDp" not in t:
    method_anchor = "    public int getSafeInsetBottom() {"
    if method_anchor not in t:
        raise SystemExit("RSCodeActivity.java getSafeInsetBottom anchor gone")
    methods = '''    public int getSmallestScreenWidthDp() {
        try {
            return getResources().getConfiguration().smallestScreenWidthDp;
        } catch (Throwable ignored) {
            return 0;
        }
    }

    public int getDensityDpi() {
        try {
            return getResources().getDisplayMetrics().densityDpi;
        } catch (Throwable ignored) {
            return 0;
        }
    }

    public void setPointerIcon(final int type) {
        runOnUiThread(() -> {
            try {
                Window window = getWindow();
                if (window != null) {
                    window.getDecorView().setPointerIcon(android.view.PointerIcon.getSystemIcon(this, type));
                }
            } catch (Throwable ignored) {}
        });
    }

    public void moveAppToBack() {
        runOnUiThread(() -> {
            try {
                moveTaskToBack(true);
            } catch (Throwable ignored) {}
        });
    }

    public void setClipboardText(final String text) {
        final Runnable task = () -> {
            try {
                android.content.ClipboardManager clipboard = (android.content.ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
                if (clipboard != null) {
                    clipboard.setPrimaryClip(ClipData.newPlainText("RSCode", text == null ? "" : text));
                }
            } catch (Throwable t) {
                android.util.Log.w("RSCodeActivity", "setClipboardText failed", t);
            }
        };
        if (android.os.Looper.myLooper() == android.os.Looper.getMainLooper()) {
            task.run();
        } else {
            runOnUiThread(task);
        }
    }

    public void openExternalUrl(final String url) {
        if (url == null || url.isEmpty()) return;
        runOnUiThread(() -> {
            try {
                android.net.Uri uri = android.net.Uri.parse(url);
                String scheme = uri.getScheme();
                if (scheme == null) return;
                scheme = scheme.toLowerCase();
                if (!scheme.equals("http") && !scheme.equals("https") && !scheme.equals("mailto")) return;
                RSCodeRuntimeService.ensureStarted(RSCodeActivity.this);
                startActivity(new android.content.Intent(android.content.Intent.ACTION_VIEW, uri));
            } catch (Throwable t) {
                android.util.Log.w("RSCodeActivity", "openExternalUrl failed: " + url, t);
            }
        });
    }

    public String getClipboardText() {
        final String[] holder = new String[1];
        final java.util.concurrent.CountDownLatch latch = new java.util.concurrent.CountDownLatch(1);
        final Runnable task = () -> {
            try {
                android.content.ClipboardManager clipboard = (android.content.ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
                if (clipboard != null && clipboard.hasPrimaryClip()) {
                    ClipData clip = clipboard.getPrimaryClip();
                    if (clip != null && clip.getItemCount() > 0) {
                        CharSequence text = clip.getItemAt(0).coerceToText(this);
                        if (text != null) holder[0] = text.toString();
                    }
                }
            } catch (Throwable t) {
                android.util.Log.w("RSCodeActivity", "getClipboardText failed", t);
            } finally {
                latch.countDown();
            }
        };
        if (android.os.Looper.myLooper() == android.os.Looper.getMainLooper()) {
            task.run();
        } else {
            runOnUiThread(task);
            try {
                latch.await(250, java.util.concurrent.TimeUnit.MILLISECONDS);
            } catch (InterruptedException ignored) {
                Thread.currentThread().interrupt();
            }
        }
        return holder[0];
    }

'''
    t = t.replace(method_anchor, methods + method_anchor, 1)
p.write_text(t)
print("RSCodeActivity.java: IME inset getter + clipboard bridge added")
PY

# Android WebView host: delegates called from gpui_android's JNI bridge (webview_bridge.rs)
# to the RSCodeWebView manager copied beside the activity.
python3 - "$DEST/java/com/anything/rscode/RSCodeActivity.java" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
t = p.read_text()
if "webviewCreate" not in t:
    field_anchor = "    private int lastInsetsHash = -1;\n"
    if field_anchor not in t:
        raise SystemExit("RSCodeActivity.java lastInsetsHash anchor gone")
    t = t.replace(field_anchor, field_anchor + "    private RSCodeWebView webviewHost;\n", 1)
    init_anchor = "        termuxBroker.start();\n"
    if init_anchor not in t:
        raise SystemExit("RSCodeActivity.java termuxBroker start anchor gone")
    t = t.replace(init_anchor, init_anchor + "        webviewHost = new RSCodeWebView(this);\n", 1)
    method_anchor = "    public int getSafeInsetBottom() {"
    if method_anchor not in t:
        raise SystemExit("RSCodeActivity.java getSafeInsetBottom anchor gone")
    methods = '''    public void webviewCreate(final long handle, final String url, final float gpuiScale) {
        if (webviewHost != null) {
            webviewHost.create(handle, url, gpuiScale);
        }
    }

    public void webviewDestroy(final long handle) {
        if (webviewHost != null) {
            webviewHost.destroy(handle);
        }
    }

    public void webviewSetFrame(final long handle, final int clipLeft, final int clipTop, final int clipWidth, final int clipHeight, final int frameLeft, final int frameTop, final int frameWidth, final int frameHeight) {
        if (webviewHost != null) {
            webviewHost.setFrame(handle, clipLeft, clipTop, clipWidth, clipHeight, frameLeft, frameTop, frameWidth, frameHeight);
        }
    }

    public void webviewSetFrameWithScale(final long handle, final int clipLeft, final int clipTop, final int clipWidth, final int clipHeight, final int frameLeft, final int frameTop, final int frameWidth, final int frameHeight, final float gpuiScale) {
        if (webviewHost != null) {
            webviewHost.setFrameWithScale(handle, clipLeft, clipTop, clipWidth, clipHeight, frameLeft, frameTop, frameWidth, frameHeight, gpuiScale);
        }
    }

    public void webviewSetScale(final long handle, final float gpuiScale) {
        if (webviewHost != null) {
            webviewHost.setScale(handle, gpuiScale);
        }
    }

    public void webviewSetVisible(final long handle, final boolean visible) {
        if (webviewHost != null) {
            webviewHost.setVisible(handle, visible);
        }
    }

    public void webviewSetHitRects(final long handle, final int[] rects, final int[] hole) {
        if (webviewHost != null) {
            webviewHost.setHitRects(handle, rects, hole);
        }
    }

    public void webviewEvaluate(final long handle, final String script) {
        if (webviewHost != null) {
            webviewHost.evaluate(handle, script);
        }
    }

    public void webviewFocus(final long handle) {
        if (webviewHost != null) {
            webviewHost.focus(handle);
        }
    }

    public void webviewReleaseFocus(final long handle) {
        if (webviewHost != null) {
            webviewHost.releaseFocus(handle);
        }
    }

    public void webviewOpenInspector(final long handle) {
        if (webviewHost != null) {
            webviewHost.openInspector(handle);
        }
    }

    public void webviewTouchDown() {
        if (webviewHost != null) {
            webviewHost.onNativeTouchDown();
        }
    }

    public void webviewEditCommand(final long handle, final String command) {
        if (webviewHost != null) {
            webviewHost.editCommand(handle, command);
        }
    }

'''
    t = t.replace(method_anchor, methods + method_anchor, 1)
    p.write_text(t)
    print("RSCodeActivity.java: WebView host delegates added")
else:
    print("RSCodeActivity.java: WebView host delegates already present")
PY

python3 "$ROOT/lib/app_icons.py" --src "$SRC_ABS" --app "$APP" --dest "$DEST/res" || true

# --------------------------------------------------------------------------------------------------
# Extension host runtime and the full packaged app root.
#
# Bun publishes a pinned Android arm64 executable (librscode_bun.so beside the native
# library); the extension host bundle is rebuilt from this repo's latest main sources via
# upstream's port/tools/build-exthost. VS Code's compiled built-in extensions and their
# node_modules are taken from RSCode's release app root for the same pinned VS Code
# 1.151.0 source tag, overlaid with this checkout's latest port/extensions and product
# metadata. The app root is staged as regular files + manifests because Android assets
# keep neither symlinks nor directory entries.
BUN_VERSION="1.4.5"
BUN_CACHE="$SRC_ABS/.rscode-bun-${BUN_VERSION}"
mkdir -p "$BUN_CACHE"
case "$(uname -m)" in
    aarch64|arm64) BUN_HOST_ASSET="bun-linux-aarch64" ;;
    *) BUN_HOST_ASSET="bun-linux-x64" ;;
esac
BUN_HOST="$BUN_CACHE/$BUN_HOST_ASSET/bun"
if [[ ! -x "$BUN_HOST" ]]; then
    if [[ ! -f "$BUN_CACHE/$BUN_HOST_ASSET.zip" ]]; then
        echo "Downloading Bun ${BUN_VERSION} for Linux ($BUN_HOST_ASSET)..."
        curl -fsSL --retry 3 -o "$BUN_CACHE/$BUN_HOST_ASSET.zip" \
            "https://github.com/oven-sh/bun/releases/download/bun-v${BUN_VERSION}/${BUN_HOST_ASSET}.zip" \
            || { echo "ERROR: could not download Bun ${BUN_VERSION}" >&2; exit 1; }
    fi
    unzip -q -o "$BUN_CACHE/$BUN_HOST_ASSET.zip" -d "$BUN_CACHE"
    chmod +x "$BUN_HOST"
fi
BUN_ANDROID="$BUN_CACHE/bun-linux-aarch64-android/bun"
if [[ ! -f "$BUN_ANDROID" ]]; then
    if [[ ! -f "$BUN_CACHE/bun-linux-aarch64-android.zip" ]]; then
        echo "Downloading Bun ${BUN_VERSION} for Android arm64..."
        curl -fsSL --retry 3 -o "$BUN_CACHE/bun-linux-aarch64-android.zip" \
            "https://github.com/oven-sh/bun/releases/download/bun-v${BUN_VERSION}/bun-linux-aarch64-android.zip" \
            || { echo "ERROR: could not download Bun ${BUN_VERSION} for Android" >&2; exit 1; }
    fi
    unzip -q -o "$BUN_CACHE/bun-linux-aarch64-android.zip" -d "$BUN_CACHE"
fi
[[ -f "$BUN_ANDROID" ]] || { echo "ERROR: Bun Android executable missing after extraction" >&2; exit 1; }

echo "Building the extension host bundle from latest main sources..."
BUILD_EXTHOST="port/tools/build/build-exthost"
[[ -f "$SRC_ABS/$BUILD_EXTHOST" ]] || BUILD_EXTHOST="port/tools/build-exthost"
[[ -f "$SRC_ABS/$BUILD_EXTHOST" ]] || { echo "ERROR: build-exthost script not found in $SRC_ABS" >&2; exit 1; }
# Android CI does not install VS Code's pnpm node_modules; the packaged app root tarball
# downloaded below provides the built-in extensions and their node_modules.
python3 - "$SRC_ABS/$BUILD_EXTHOST" <<'PY'
from pathlib import Path
import sys

p = Path(sys.argv[1])
t = p.read_text()
old = "for (const manifest of [...new Glob('extensions/builtin/*/package.json').scanSync()].sort()) {"
new = "if (existsSync(join(vscodeSrc, 'node_modules/.pnpm'))) for (const manifest of [...new Glob('extensions/builtin/*/package.json').scanSync()].sort()) {"
if new in t:
    print("build-exthost: builtin pnpm link guard already applied")
elif t.count(old) == 1:
    p.write_text(t.replace(old, new, 1))
    print("build-exthost: skipping builtin pnpm links when upstream node_modules/.pnpm is absent")
PY
( cd "$SRC_ABS" && "$BUN_HOST" "$BUILD_EXTHOST" ) || { echo "ERROR: build-exthost failed" >&2; exit 1; }
python3 - "$SRC_ABS/out-exthost/bootstrap-exthost.js" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
t = p.read_text()
old = '_isLinux = nodeProcess.platform === "linux";'
new = '_isLinux = nodeProcess.platform === "linux" || nodeProcess.platform === "android";'
if new in t:
    print("exthost bundle: Android platform already treated as Linux")
elif t.count(old) == 1:
    p.write_text(t.replace(old, new, 1))
    print("exthost bundle: Android platform treated as Linux")
else:
    raise SystemExit(f"exthost bundle platform anchor gone (count={t.count(old)})")
PY
# Bun's ESM `vscode` interceptor derives its roots from the extension description's
# `type` field. The Rust scanner forwards package.json verbatim, but keep a manifest
# fallback so an ESM extension whose description lost the field still resolves
# `import 'vscode'` instead of failing with "Cannot find package 'vscode'".
# Android also resolves `/data/user/0` and `/data/data` as distinct mount points, so
# register both the URI's fsPath and its real path with Bun's path filter.
python3 - "$SRC_ABS/out-exthost/bootstrap-exthost.js" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
t = p.read_text()
roots_old = '''function esmRootsOf(extension) {
  const location = extension.extensionLocation.fsPath;
  const roots = extension.type === "module" ? [realpathSync.native(location)] : [];
  for (const name of Object.keys(extension.dependencies ?? {})) {
    const packageFolder = join4(location, "node_modules", name);
    try {
      if (JSON.parse(readFileSync(join4(packageFolder, "package.json"), "utf8")).type === "module") {
        roots.push(realpathSync.native(packageFolder));
      }
    } catch {}
  }
  return roots;
}'''
roots_new = '''function esmRootsOf(extension) {
  const where = extension.extensionLocation;
  const location = typeof where === "string" ? where : where && (where.fsPath || where.path);
  const id = extension.identifier && extension.identifier.value;
  if (!location) {
    console.log(`[esm] extension ${id} has no fsPath`);
    return [];
  }
  let isModule = extension.type === "module";
  if (!isModule) {
    try {
      isModule = JSON.parse(readFileSync(join4(location, "package.json"), "utf8")).type === "module";
    } catch {
    }
  }
  const roots = [];
  const add = (folder) => {
    if (!folder || roots.indexOf(folder) >= 0) return;
    roots.push(folder);
    try {
      const real = realpathSync.native(folder);
      if (real !== folder && roots.indexOf(real) < 0) roots.push(real);
    } catch (error) {
      console.log(`[esm] realpath ${folder} failed: ${error && error.message || error}`);
    }
  };
  if (isModule) add(location);
  for (const name of Object.keys(extension.dependencies ?? {})) {
    const packageFolder = join4(location, "node_modules", name);
    try {
      if (JSON.parse(readFileSync(join4(packageFolder, "package.json"), "utf8")).type === "module") add(packageFolder);
    } catch {
    }
  }
  if (isModule) console.log(`[esm] module extension ${id} type=${extension.type} roots=${roots.join(",")}`);
  return roots;
}'''
collect_old = '''    const roots = registry.getAllExtensionDescriptions().flatMap((extension) => esmRootsOf(extension)).filter((root) => !coveredRoots.has(root));
    roots.forEach((root) => coveredRoots.add(root));
    return roots.map(escapeRegExpCharacters);'''
collect_new = '''    const roots = [];
    for (const extension of registry.getAllExtensionDescriptions()) {
      try {
        roots.push(...esmRootsOf(extension));
      } catch (error) {
        console.log(`[esm] roots failed for ${extension.identifier && extension.identifier.value}: ${error && error.stack || error}`);
      }
    }
    const added = roots.filter((root) => !coveredRoots.has(root));
    added.forEach((root) => coveredRoots.add(root));
    return added.map(escapeRegExpCharacters);'''
if collect_new in t:
    print("exthost bundle: ESM root fallback already applied")
elif t.count(roots_old) == 1 and t.count(collect_old) == 1:
    t = t.replace(roots_old, roots_new, 1)
    t = t.replace(collect_old, collect_new, 1)
    t = t.replace('  const esmRoots = newESMRoots();\n',
                  '  const esmRoots = newESMRoots();\n  console.log(`[esm] interceptor roots: ${esmRoots.length}`);\n', 1)
    t = t.replace('const source = readFileSync(path, "utf8");',
                  'const source = readFileSync(path, "utf8");\n        if (source.includes("vscode")) console.log("[esm] rewrite " + path);', 1)
    index_old = '''          const uri = await this._realPathExtensionUri(ext.extensionLocation);
          tst.set(uri, ext);'''
    index_new = '''          const uri = await this._realPathExtensionUri(ext.extensionLocation);
          tst.set(uri, ext);
          if (ext.extensionLocation && ext.extensionLocation.toString() !== uri.toString()) tst.set(ext.extensionLocation, ext);'''
    if index_new not in t:
        if t.count(index_old) != 1:
            raise SystemExit(f"exthost bundle extension path index anchor gone (count={t.count(index_old)})")
        t = t.replace(index_old, index_new, 1)
    p.write_text(t)
    print("exthost bundle: ESM root fallback applied")
else:
    raise SystemExit(f"exthost bundle ESM roots anchor gone (roots={t.count(roots_old)} collect={t.count(collect_old)})")
call_old = '''      if (process.versions.bun) {
        this._store.add(installBunESMInterceptor(this._extensionRegistry.all, resolveImport));
        return;
      }'''
call_new = '''      if (process.versions.bun) {
        try {
          this._store.add(installBunESMInterceptor(this._extensionRegistry.all, resolveImport));
        } catch (error) {
          console.log(`[esm] interceptor install failed: ${error && error.stack || error}`);
        }
        return;
      }'''
if call_new in t:
    print("exthost bundle: ESM interceptor install already guarded")
elif t.count(call_old) == 1:
    t = t.replace(call_old, call_new, 1)
    p.write_text(t)
    print("exthost bundle: ESM interceptor install guarded")
else:
    raise SystemExit(f"exthost bundle ESM install anchor gone (count={t.count(call_old)})")
PY

RSCode_RELEASE_TAG="$(git -C "$SRC_ABS" describe --tags --exact-match 2>/dev/null || echo 'v1.151.0.3')"
RSCode_RELEASE_VERSION="${RSCode_RELEASE_TAG#v}"
# Android: route child_process launches of Linux binaries from shared/app storage through
# the selected proot container. Shared storage is noexec and targetSdk 35 blocks direct
# execve of app-private files, so extensions like Claude Code/Antigravity otherwise fail
# with EACCES when spawning their bundled Linux executables.
python3 - "$SRC_ABS/out-exthost/bootstrap-exthost.js" "$ADAPTER/exthost/android_exec_bridge.js" <<'PY'
from pathlib import Path
import sys

target_path, bridge_path = (Path(item) for item in sys.argv[1:3])
target_text = target_path.read_text()
bridge_text = bridge_path.read_text()
marker = "// RSCode Android extension exec bridge."
if marker in target_text:
    print("exthost bundle: Android exec bridge already present")
else:
    target_path.write_text(bridge_text.rstrip() + "\n" + target_text)
    print("exthost bundle: Android exec bridge prepended")
PY

RELEASE_CACHE="$SRC_ABS/.rscode-release-${RSCode_RELEASE_TAG}"
RELEASE_TAR="$RELEASE_CACHE/release-linux-x64.tar.gz"
RELEASE_APP="$RELEASE_CACHE/RSCode-linux-x64/resources/app"
if [[ ! -d "$RELEASE_APP" ]]; then
    mkdir -p "$RELEASE_CACHE"
    if [[ ! -f "$RELEASE_TAR" ]]; then
        echo "Downloading RSCode ${RSCode_RELEASE_TAG} packaged app root (VS Code built-ins + node_modules)..."
        curl -fsSL --retry 3 -o "$RELEASE_TAR.tmp" \
            "https://github.com/rokartur/rscode/releases/download/${RSCode_RELEASE_TAG}/RSCode-${RSCode_RELEASE_VERSION}-linux-x64.tar.gz" \
            || { echo "ERROR: could not download RSCode release app root" >&2; exit 1; }
        mv -f "$RELEASE_TAR.tmp" "$RELEASE_TAR"
    fi
    tar -xzf "$RELEASE_TAR" -C "$RELEASE_CACHE" "RSCode-linux-x64/resources/app" \
        || { echo "ERROR: could not extract RSCode release app root" >&2; exit 1; }
fi
[[ -d "$RELEASE_APP" ]] || { echo "ERROR: RSCode release app root missing" >&2; exit 1; }

APP_STAGE="$SRC_ABS/.rscode-android-app-stage"
rm -rf "$APP_STAGE"
mkdir -p "$APP_STAGE"
cp -a "$RELEASE_APP/." "$APP_STAGE/"
cp -f "$SRC_ABS/out-exthost/bootstrap-exthost.js" "$APP_STAGE/out-exthost/bootstrap-exthost.js"

# Latest port extensions (language packs / dotenv / apache) override the release copies.
for port_ext in "$SRC_ABS"/port/extensions/*; do
    [[ -d "$port_ext" ]] || continue
    name="$(basename "$port_ext")"
    rm -rf "$APP_STAGE/extensions/$name"
    cp -a "$port_ext" "$APP_STAGE/extensions/$name"
done
# Ensure the workbench's runtime media and tree-sitter highlight queries are from this tag.
for media_rel in \
    "src/vs/platform/accessibilitySignal/browser/media" \
    "src/vs/workbench/contrib/extensions/browser/media" \
    "src/vs/workbench/contrib/terminal/common/scripts" \
    "src/vs/workbench/contrib/webview/browser/pre" \
    "src/vs/editor/common/languages/highlights"; do
    if [[ -d "$SRC_ABS/upstream/$media_rel" ]]; then
        mkdir -p "$APP_STAGE/$media_rel"
        cp -a "$SRC_ABS/upstream/$media_rel/." "$APP_STAGE/$media_rel/"
    fi
done
if [[ -f "$SRC_ABS/upstream/src/vs/workbench/browser/media/code-icon.svg" ]]; then
    mkdir -p "$APP_STAGE/src/vs/workbench/browser/media"
    cp -f "$SRC_ABS/upstream/src/vs/workbench/browser/media/code-icon.svg" \
        "$APP_STAGE/src/vs/workbench/browser/media/code-icon.svg"
fi
for source_file in \
    "src/vs/workbench/contrib/markdown/browser/markdownDocumentRenderer.ts"; do
    if [[ -f "$SRC_ABS/upstream/$source_file" ]]; then
        mkdir -p "$APP_STAGE/$(dirname "$source_file")"
        cp -f "$SRC_ABS/upstream/$source_file" "$APP_STAGE/$source_file"
    fi
done

# Apply the port's extension patches if the release copy does not already carry them.
for ext_patch in "$SRC_ABS"/port/patches/extensions-*.patch; do
    [[ -f "$ext_patch" ]] || continue
    if patch --dry-run -p1 -N -s -d "$APP_STAGE" -i "$ext_patch" >/dev/null 2>&1; then
        patch -p1 -N -s -d "$APP_STAGE" -i "$ext_patch" || exit 1
        echo "Applied $(basename "$ext_patch") to staged extensions"
    elif patch --dry-run -p1 -R -s -d "$APP_STAGE" -i "$ext_patch" >/dev/null 2>&1; then
        echo "$(basename "$ext_patch") already applied in packaged extensions"
    else
        echo "ERROR: $(basename "$ext_patch") neither applies nor is already applied" >&2
        exit 1
    fi
done

# Latest product/package metadata from this checkout's VS Code tag and port overlay.
python3 - "$SRC_ABS/upstream/product.json" "$SRC_ABS/port/product.json" "$APP_STAGE/product.json" <<'PY'
import json, sys
from pathlib import Path
upstream = json.loads(Path(sys.argv[1]).read_text())
overlay = json.loads(Path(sys.argv[2]).read_text())
upstream.update(overlay)
Path(sys.argv[3]).write_text(json.dumps(upstream, indent=2) + "\n")
print("assets/app/product.json: upstream merged with RSCode overlay (bundled layout)")
PY
cp -f "$SRC_ABS/upstream/package.json" "$APP_STAGE/package.json"

# Replace the Linux x64 spdlog native addon with an inert logger on Android: extension
# logging still goes through console forwarding and Output channels, and the Native
# module is built for x64 glibc and cannot load under Bun Android.
spdlog_link="$APP_STAGE/node_modules/@vscode/spdlog"
if [[ -L "$spdlog_link" ]]; then
    spdlog_real="$(readlink -f "$spdlog_link")"
    rm -rf "$spdlog_real"
    mkdir -p "$spdlog_real"
    cat > "$spdlog_real/package.json" <<'JSON'
{
  "name": "@vscode/spdlog",
  "version": "0.15.8-android",
  "main": "index.js"
}
JSON
    cat > "$spdlog_real/index.js" <<'JS'
'use strict';
class AndroidLogger {
    trace() {}
    debug() {}
    info() {}
    warn() {}
    error() {}
    critical() {}
    getLevel() { return 0; }
    setLevel() {}
    clearFormatters() {}
    setPattern() {}
    flush() {}
    drop() {}
}
exports.setFlushOn = function () {};
exports.setLevel = function () {};
exports.createAsyncRotatingLogger = async function () { return new AndroidLogger(); };
exports.createRotatingLogger = async function () { return new AndroidLogger(); };
JS
fi
# Drop native Linux x64 binaries shipped for the desktop release; Android uses Termux's
# rg via the PATH shim and its own native runtime where available.
find "$APP_STAGE" -type f \
    \( -name '*.node' \
       -o -path '*/tombi-toml.tombi/server/tombi' \
       -o -path '*/@vscode/ripgrep-universal/bin/*' \) \
    -delete

rm -rf "$DEST/assets/app"
mkdir -p "$DEST/assets/app"
python3 "$ADAPTER/stage_app.py" "$APP_STAGE" "$DEST/assets/app"
rm -rf "$APP_STAGE"

# The file-association filters for code and text documents.
python3 - "$DEST/Cargo.toml" "$ROOT" "$APP" <<'PY'
from pathlib import Path
import sys, tomllib
path, root, app = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
sys.path.insert(0, str(root / "lib"))
import file_associations
if not file_associations.patch_cargo_toml(path, app):
    print("warning: no intent_filter line to patch in the launcher manifest")
tomllib.loads(path.read_text())
PY
# In-workbench Linux Backend Setup modal editor (Android): the setup chooser,
# distro picker, installer progress and result live in the same GPUI modal editor
# part as Settings, so it is part of RSCode rather than a separate activity.
mkdir -p "$SRC_ABS/native/crates/app/src/workbench/linux_backend_setup_icons"
cp -f "$ADAPTER/assets/setup-icons/"*.png "$SRC_ABS/native/crates/app/src/workbench/linux_backend_setup_icons/"
cp -f "$ADAPTER/linux_backend_setup_editor.rs" "$SRC_ABS/native/crates/app/src/workbench/linux_backend_setup_editor.rs"
python3 - "$SRC_ABS/native/crates/app/src" <<'LINUX_SETUP_PATCH'
from pathlib import Path
import sys

src = Path(sys.argv[1])

def patch(rel, pairs):
    p = src / rel
    t = p.read_text()
    for old, new in pairs:
        if new in t:
            print(f"{rel}: already patched, skipping")
            continue
        count = t.count(old)
        if count != 1:
            raise SystemExit(f"anchor gone in {rel}: {old[:80]!r} (count={count})")
        t = t.replace(old, new, 1)
    p.write_text(t)
    print(f"{rel}: Linux backend setup wired")

patch("workbench.rs", [
    ("mod settings_editor_view;\n", "mod linux_backend_setup_editor;\nmod settings_editor_view;\n"),
    ("    pub settings_editor: settings_editor_view::SettingsEditor,\n", "    pub settings_editor: settings_editor_view::SettingsEditor,\n    pub linux_backend_setup: linux_backend_setup_editor::LinuxBackendSetupEditor,\n"),
    ("            settings_editor: settings_editor_view::SettingsEditor::new(cx),\n", "            settings_editor: settings_editor_view::SettingsEditor::new(cx),\n            linux_backend_setup: linux_backend_setup_editor::LinuxBackendSetupEditor::new(),\n"),
    ("        workbench.register_settings_editor_commands();\n", "        workbench.register_settings_editor_commands();\n        workbench.register_linux_backend_setup_commands();\n"),
])

patch("workbench/modal_editor_group.rs", [
    ('pub(super) const APPEARANCE_EDITOR_PATH: &str = "/appearanceeditor";\n',
     'pub(super) const APPEARANCE_EDITOR_PATH: &str = "/appearanceeditor";\npub(super) const LINUX_BACKEND_SETUP_EDITOR_PATH: &str = "/linuxbackendsetup";\n'),
    ('const PREFERENCES_EDITOR_PATHS: [&str; 5] = [SETTINGS_EDITOR_PATH, KEYBINDINGS_EDITOR_PATH, PROFILES_EDITOR_PATH, WORKSPACE_TRUST_EDITOR_PATH, APPEARANCE_EDITOR_PATH];',
     'const PREFERENCES_EDITOR_PATHS: [&str; 6] = [SETTINGS_EDITOR_PATH, KEYBINDINGS_EDITOR_PATH, PROFILES_EDITOR_PATH, WORKSPACE_TRUST_EDITOR_PATH, APPEARANCE_EDITOR_PATH, LINUX_BACKEND_SETUP_EDITOR_PATH];'),
    ('            APPEARANCE_EDITOR_PATH => true,\n',
     '            APPEARANCE_EDITOR_PATH => true,\n            LINUX_BACKEND_SETUP_EDITOR_PATH => true,\n'),
    ('let alive = self.settings_editor.open || self.keybindings_editor.open || self.user_data_profiles.editor.open || self.trust_editor.open || self.appearance_editor.open;',
     'let alive = self.settings_editor.open || self.keybindings_editor.open || self.user_data_profiles.editor.open || self.trust_editor.open || self.appearance_editor.open || self.linux_backend_setup.open;'),
    ('        if self.appearance_editor.open && !self.preferences_editor_open(APPEARANCE_EDITOR_PATH) {\n            self.dispose_appearance_editor(cx);\n        }\n',
     '        if self.appearance_editor.open && !self.preferences_editor_open(APPEARANCE_EDITOR_PATH) {\n            self.dispose_appearance_editor(cx);\n        }\n        if self.linux_backend_setup.open && !self.preferences_editor_open(LINUX_BACKEND_SETUP_EDITOR_PATH) {\n            self.dispose_linux_backend_setup_editor(cx);\n        }\n'),
    ('            _ => self.appearance_editor_focused(window),\n',
     '            LINUX_BACKEND_SETUP_EDITOR_PATH => self.linux_backend_setup_editor_focused(window),\n            _ => self.appearance_editor_focused(window),\n'),
    ('            _ => self.focus_appearance_editor(window, cx),\n',
     '            LINUX_BACKEND_SETUP_EDITOR_PATH => self.focus_linux_backend_setup_editor(window, cx),\n            _ => self.focus_appearance_editor(window, cx),\n'),
    ('    pub(super) fn modal_can_move_to_editor_area(&self) -> bool {\n        if self.modal_shows(APPEARANCE_EDITOR_PATH) {\n            return false;\n        }',
     '    pub(super) fn modal_can_move_to_editor_area(&self) -> bool {\n        if self.modal_shows(APPEARANCE_EDITOR_PATH) || self.modal_shows(LINUX_BACKEND_SETUP_EDITOR_PATH) {\n            return false;\n        }'),
    ('                Some(APPEARANCE_EDITOR_PATH) => Some(self.appearance_editor_widget(window, cx)),\n',
     '                Some(APPEARANCE_EDITOR_PATH) => Some(self.appearance_editor_widget(window, cx)),\n                Some(LINUX_BACKEND_SETUP_EDITOR_PATH) => Some(self.linux_backend_setup_editor_widget(window, cx)),\n'),
])

patch("workbench/keybindings_editor_view.rs", [
    ('            Some(super::modal_editor_group::APPEARANCE_EDITOR_PATH) => self.appearance_editor_part(window, cx),\n',
     '            Some(super::modal_editor_group::APPEARANCE_EDITOR_PATH) => self.appearance_editor_part(window, cx),\n            Some(super::modal_editor_group::LINUX_BACKEND_SETUP_EDITOR_PATH) => self.linux_backend_setup_editor_part(window, cx),\n'),
])

patch("workbench/search_editor_view.rs", [
    ('                Some(super::modal_editor_group::APPEARANCE_EDITOR_PATH) => crate::nls::localize_key(Some("vs/workbench/contrib/terminal/browser/terminalActions#editTerminalTabTitle"), "Edit Terminal Tab").into_owned(),\n',
     '                Some(super::modal_editor_group::APPEARANCE_EDITOR_PATH) => crate::nls::localize_key(Some("vs/workbench/contrib/terminal/browser/terminalActions#editTerminalTabTitle"), "Edit Terminal Tab").into_owned(),\n                Some(super::modal_editor_group::LINUX_BACKEND_SETUP_EDITOR_PATH) => "Linux Backend Setup".to_owned(),\n'),
])

patch("workbench/unattended_restart.rs", [
    ('use super::modal_editor_group::{APPEARANCE_EDITOR_PATH, PREFERENCES_EDITOR_SCHEME, PROFILES_EDITOR_PATH, SETTINGS_EDITOR_PATH, WORKSPACE_TRUST_EDITOR_PATH};',
     'use super::modal_editor_group::{APPEARANCE_EDITOR_PATH, LINUX_BACKEND_SETUP_EDITOR_PATH, PREFERENCES_EDITOR_SCHEME, PROFILES_EDITOR_PATH, SETTINGS_EDITOR_PATH, WORKSPACE_TRUST_EDITOR_PATH};'),
    ('                Some(APPEARANCE_EDITOR_PATH) => "workbench.input.appearanceEditor",\n',
     '                Some(APPEARANCE_EDITOR_PATH) => "workbench.input.appearanceEditor",\n                Some(LINUX_BACKEND_SETUP_EDITOR_PATH) => "workbench.input.linuxBackendSetup",\n'),
])

patch("command_palette.rs", [
    ('    items.push(MenuItem { id: crate::workbench::manage_stores::MANAGE_STORES.into(),',
     '    items.push(MenuItem { id: "rscode.openLinuxBackendSetup".into(), title: "Linux Backend Setup".into(), category: Some("RSCode".into()), description: None, when: None, precondition: None, source: None });\n    items.push(MenuItem { id: crate::workbench::manage_stores::MANAGE_STORES.into(),'),
])
LINUX_SETUP_PATCH
python3 - "$SRC_ABS/native/crates/app/src/main.rs" <<'LINUX_SETUP_MAIN'
from pathlib import Path
import sys
p = Path(sys.argv[1])
t = p.read_text()
old = "    workbench.show_release_notes_after_update(args.iter().any(|arg| arg == \"--skip-release-notes\"), window, cx);\n"
new = old + "    #[cfg(target_os = \"android\")]\n    workbench.open_linux_backend_setup_if_needed(window, cx);\n"
if "open_linux_backend_setup_if_needed" in t:
    print("main.rs: Linux backend setup auto-open already present")
elif t.count(old) != 1:
    raise SystemExit(f"main.rs release notes anchor gone (count={t.count(old)})")
else:
    p.write_text(t.replace(old, new, 1))
    print("main.rs: Linux backend setup auto-opened in workbench")
LINUX_SETUP_MAIN

# Android fullscreen (immersive mode) setting: registered as a searchable RSCode setting and
# mirrored into the activity's native system-bar state on startup and on every setting change.
python3 - "$SRC_ABS/native/crates/config/port-settings.json" <<'IMMERSIVE_SETTING_PATCH'
from pathlib import Path
import json, sys
path = Path(sys.argv[1])
settings = json.loads(path.read_text())
settings["window.androidImmersiveFullscreen"] = {
    "type": "boolean",
    "default": True,
    "scope": 4,
    "description": "RSCode: enable Android fullscreen (immersive mode), hiding the status bar and navigation bar while RSCode is active. Swipe from the screen edge to reveal the system bars temporarily.",
    "keywords": ["fullscreen", "full screen", "immersive", "immersive mode", "status bar", "navigation bar", "system bars", "android"],
    "section": {"id": "window", "title": "Window", "order": 8},
    "restricted": False,
}
settings["window.androidLongPressMs"] = {
    "type": "number",
    "default": 400,
    "minimum": 135,
    "maximum": 4000,
    "scope": 4,
    "description": "RSCode: touch hold duration (in milliseconds, 135–4000) before triggering a right-click context menu on Android.",
    "keywords": ["long press", "right click", "context menu", "hold", "delay", "touch", "android", "ms"],
    "section": {"id": "window", "title": "Window", "order": 9},
    "restricted": False,
}
settings["window.androidKeyboardRedraw"] = {
    "type": "boolean",
    "default": True,
    "scope": 4,
    "description": "RSCode: redraw and lay out the window above the soft keyboard when it opens on Android.",
    "keywords": ["keyboard", "soft keyboard", "virtual keyboard", "ime", "redraw", "inset", "android"],
    "section": {"id": "window", "title": "Window", "order": 10},
    "restricted": False,
}
path.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n")
print("port-settings.json: Android immersive fullscreen + keyboard redraw settings registered")
IMMERSIVE_SETTING_PATCH

python3 - "$SRC_ABS/native/crates/app/src/workbench.rs" "$SRC_ABS/native/crates/app/src/workbench/configuration.rs" "$SRC_ABS/native/crates/app/src/main.rs" <<'IMMERSIVE_WIRE_PATCH'
from pathlib import Path
import sys

workbench_path, configuration_path, main_path = (Path(arg) for arg in sys.argv[1:4])

workbench = workbench_path.read_text()
old = '''    /// No color resolves to transparent, as an unset CSS variable does.
    fn color(&self, key: &str) -> Rgba {
'''
new = '''    /// Android: mirror `window.androidImmersiveFullscreen` into the activity so the status
    /// and navigation bars are hidden (immersive fullscreen) or shown.
    #[cfg(target_os = "android")]
    pub(crate) fn sync_android_immersive_fullscreen(&self) {
        let enabled = self.setting("window.androidImmersiveFullscreen").as_bool().unwrap_or(true);
        gpui_platform::rscode_set_immersive_fullscreen(enabled);
        self.sync_android_long_press_ms();
    }

    /// Android: mirror `window.androidKeyboardRedraw` so the Activity and GPUI layout
    /// shrink/redraw above the soft keyboard (on by default).
    #[cfg(target_os = "android")]
    pub(crate) fn sync_android_keyboard_redraw(&self) {
        let enabled = self.setting("window.androidKeyboardRedraw").as_bool().unwrap_or(true);
        gpui_platform::rscode_set_keyboard_redraw(enabled);
    }

    /// Android: persist `window.androidLongPressMs` (135..=4000 ms, default 400 ms) so
    /// gpui_android's touch long-press right-click recognizer picks it up live (#309).
    #[cfg(target_os = "android")]
    pub(crate) fn sync_android_long_press_ms(&self) {
        let ms = self.setting("window.androidLongPressMs").as_f64().unwrap_or(400.0);
        let clamped = if ms.is_finite() { (ms.round() as u64).clamp(135, 4000) } else { 400 };
        if let Some(home) = std::env::var_os("HOME").or_else(|| std::env::var_os("XDG_DATA_HOME")) {
            let path = std::path::PathBuf::from(home).join("long_press_ms.txt");
            let _ = std::fs::write(path, clamped.to_string());
        }
    }

''' + old
if "sync_android_keyboard_redraw" in workbench:
    print("workbench.rs: Android immersive fullscreen + keyboard redraw sync already present")
elif "sync_android_immersive_fullscreen" in workbench:
    anchor = "    /// Android: persist `window.androidLongPressMs` (135..=4000 ms, default 400 ms) so\n"
    addition = """    /// Android: mirror `window.androidKeyboardRedraw` so the Activity and GPUI layout
    /// shrink/redraw above the soft keyboard (on by default).
    #[cfg(target_os = "android")]
    pub(crate) fn sync_android_keyboard_redraw(&self) {
        let enabled = self.setting("window.androidKeyboardRedraw").as_bool().unwrap_or(true);
        gpui_platform::rscode_set_keyboard_redraw(enabled);
    }

"""
    if anchor not in workbench:
        raise SystemExit("workbench.rs long press doc anchor gone")
    workbench_path.write_text(workbench.replace(anchor, addition + anchor, 1))
    print("workbench.rs: Android keyboard redraw sync added to existing immersive patch")
elif workbench.count(old) != 1:
    raise SystemExit(f"workbench.rs color anchor gone (count={workbench.count(old)})")
else:
    workbench_path.write_text(workbench.replace(old, new, 1))
    print("workbench.rs: Android immersive fullscreen sync added")

configuration = configuration_path.read_text()
old = '''        if affects(change, "window.appIcon") {
            self.sync_app_icon();
        }
'''
new = old + '''        #[cfg(target_os = "android")]
        if affects(change, "window.androidImmersiveFullscreen") {
            self.sync_android_immersive_fullscreen();
        }
        #[cfg(target_os = "android")]
        if affects(change, "window.androidLongPressMs") {
            self.sync_android_long_press_ms();
        }
        #[cfg(target_os = "android")]
        if affects(change, "window.androidKeyboardRedraw") {
            self.sync_android_keyboard_redraw();
        }
'''
if "window.androidKeyboardRedraw" in configuration:
    print("configuration.rs: immersive fullscreen + keyboard redraw listeners already present")
elif "window.androidImmersiveFullscreen" in configuration:
    anchor = """        #[cfg(target_os = "android")]
        if affects(change, "window.androidImmersiveFullscreen") {
            self.sync_android_immersive_fullscreen();
        }
"""
    addition = """        #[cfg(target_os = "android")]
        if affects(change, "window.androidKeyboardRedraw") {
            self.sync_android_keyboard_redraw();
        }
"""
    if anchor not in configuration:
        raise SystemExit("configuration.rs immersive listener anchor gone")
    configuration_path.write_text(configuration.replace(anchor, anchor + addition, 1))
    print("configuration.rs: Android keyboard redraw listener added to existing patch")
elif configuration.count(old) != 1:
    raise SystemExit(f"configuration.rs appIcon anchor gone (count={configuration.count(old)})")
else:
    configuration_path.write_text(configuration.replace(old, new, 1))
    print("configuration.rs: Android immersive fullscreen setting listener added")

main = main_path.read_text()
old = '''    #[cfg(target_os = "android")]
    workbench.open_linux_backend_setup_if_needed(window, cx);
'''
new = old + '''    #[cfg(target_os = "android")]
    workbench.sync_android_immersive_fullscreen();
    #[cfg(target_os = "android")]
    workbench.sync_android_keyboard_redraw();
'''
if "sync_android_keyboard_redraw" in main:
    print("main.rs: immersive fullscreen + keyboard redraw startup sync already present")
elif "sync_android_immersive_fullscreen" in main:
    anchor = "    workbench.sync_android_immersive_fullscreen();\n"
    addition = "    #[cfg(target_os = \"android\")]\n    workbench.sync_android_keyboard_redraw();\n"
    if anchor not in main:
        raise SystemExit("main.rs immersive startup sync anchor gone")
    main_path.write_text(main.replace(anchor, anchor + addition, 1))
    print("main.rs: Android keyboard redraw startup sync added to existing patch")
elif main.count(old) != 1:
    raise SystemExit(f"main.rs setup startup anchor gone (count={main.count(old)})")
else:
    main_path.write_text(main.replace(old, new, 1))
    print("main.rs: Android immersive fullscreen applied on window startup")
IMMERSIVE_WIRE_PATCH

# Android UI scaling: wire `window.zoomLevel`, `workbench.action.zoomIn`/`zoomOut`/`zoomReset`,
# and compact Scale [- / % / + / Reset] controls in the Settings header so users can scale the
# entire GPUI workbench smaller or larger anytime.
python3 - "$SRC_ABS/native/crates/app/src/workbench.rs" "$SRC_ABS/native/crates/app/src/workbench/configuration.rs" "$SRC_ABS/native/crates/app/src/main.rs" "$SRC_ABS/native/crates/app/src/workbench/settings_editor_view.rs" <<'ZOOM_WIRE_PATCH'
from pathlib import Path
import sys

workbench_path, configuration_path, main_path, settings_view_path = (Path(arg) for arg in sys.argv[1:5])

workbench = workbench_path.read_text()
old_wb = '''    /// No color resolves to transparent, as an unset CSS variable does.
    fn color(&self, key: &str) -> Rgba {'''
new_wb = '''    /// Android: mirror `window.zoomLevel` into gpui_android's logical scale multiplier.
    #[cfg(target_os = "android")]
    pub(crate) fn sync_android_zoom(&self) {
        let level = self.setting("window.zoomLevel").as_f64().unwrap_or(0.0);
        self.sync_android_zoom_level(level);
    }

    #[cfg(target_os = "android")]
    pub(crate) fn sync_android_zoom_level(&self, level: f64) {
        let clamped = if level.is_finite() { level.clamp(-4.0, 4.0) } else { 0.0 };
        gpui_platform::rscode_set_ui_scale(1.2f32.powf(clamped as f32));
    }

    pub(crate) fn zoom_window(&mut self, delta: Option<f64>, cx: &mut Context<Self>) {
        let current = self.setting("window.zoomLevel").as_f64().unwrap_or(0.0);
        let current = if current.is_finite() { current } else { 0.0 };
        let next = match delta {
            Some(step) => ((current + step) * 2.0).round() / 2.0,
            None => 0.0,
        }
        .clamp(-4.0, 4.0);
        if (next - current).abs() < 1e-6 && delta.is_some() {
            return;
        }
        self.update_setting("window.zoomLevel", serde_json::json!(next));
        #[cfg(target_os = "android")]
        self.sync_android_zoom_level(next);
        cx.notify();
    }

''' + old_wb
if "sync_android_zoom" in workbench:
    print("workbench.rs: Android zoom helpers already present")
elif workbench.count(old_wb) != 1:
    raise SystemExit(f"workbench.rs zoom anchor gone (count={workbench.count(old_wb)})")
else:
    workbench_path.write_text(workbench.replace(old_wb, new_wb, 1))
    print("workbench.rs: Android zoom helpers added")

configuration = configuration_path.read_text()
old_cfg = '''        #[cfg(target_os = "android")]
        if affects(change, "window.androidImmersiveFullscreen") {
            self.sync_android_immersive_fullscreen();
        }
'''
new_cfg = old_cfg + '''        #[cfg(target_os = "android")]
        if affects(change, "window.zoomLevel") {
            self.sync_android_zoom();
        }
'''
if 'affects(change, "window.zoomLevel")' in configuration:
    print("configuration.rs: window.zoomLevel listener already present")
elif configuration.count(old_cfg) != 1:
    raise SystemExit(f"configuration.rs android zoom anchor gone (count={configuration.count(old_cfg)})")
else:
    configuration_path.write_text(configuration.replace(old_cfg, new_cfg, 1))
    print("configuration.rs: window.zoomLevel listener added")

main = main_path.read_text()
old_main = '''    #[cfg(target_os = "android")]
    workbench.sync_android_immersive_fullscreen();
'''
new_main = old_main + '''    #[cfg(target_os = "android")]
    workbench.sync_android_zoom();
'''
if "sync_android_zoom" in main:
    print("main.rs: Android zoom startup sync already present")
elif main.count(old_main) != 1:
    raise SystemExit(f"main.rs zoom startup anchor gone (count={main.count(old_main)})")
else:
    main_path.write_text(main.replace(old_main, new_main, 1))
    print("main.rs: Android zoom applied on window startup")

sv = settings_view_path.read_text()
old_cmd = '''        commands.register("workbench.action.openAccessibilitySettings", |workbench, _, window, cx| {
            workbench.open_settings_editor(Some("@tag:accessibility".into()), None, window, cx);
            Outcome::done()
        });'''
new_cmd = old_cmd + '''
        commands.register("workbench.action.zoomIn", |workbench, _, _, cx| {
            workbench.zoom_window(Some(0.5), cx);
            Outcome::done()
        });
        commands.register("workbench.action.zoomOut", |workbench, _, _, cx| {
            workbench.zoom_window(Some(-0.5), cx);
            Outcome::done()
        });
        commands.register("workbench.action.zoomReset", |workbench, _, _, cx| {
            workbench.zoom_window(None, cx);
            Outcome::done()
        });'''
if "workbench.action.zoomIn" in sv:
    print("settings_editor_view.rs: zoom commands already present")
elif sv.count(old_cmd) != 1:
    raise SystemExit(f"settings_editor_view.rs zoom cmd anchor gone (count={sv.count(old_cmd)})")
else:
    sv = sv.replace(old_cmd, new_cmd, 1)

old_tabs = '''        div()
            .mt(px(10.))
            .flex()
            .child(tab("settings-tab-user", label(&crate::nls::localize_key(Some("vs/workbench/contrib/preferences/browser/preferencesWidgets#userSettings"), "User"), Target::UserLocal), editor.target == Target::UserLocal).on_click(cx.listener(|workbench, _, _, cx| {'''
new_tabs = '''        let zoom_level = self.setting("window.zoomLevel").as_f64().unwrap_or(0.0);
        let zoom_level = if zoom_level.is_finite() { zoom_level.clamp(-4.0, 4.0) } else { 0.0 };
        let scale_pct = (1.2f64.powf(zoom_level) * 100.0).round() as i32;
        let muted = self.color("descriptionForeground");
        let fg = self.color("foreground");
        let hover_bg = self.color("toolbar.hoverBackground");
        let badge_bg = self.color("badge.background");
        let scale_btn = |id: &'static str, text: &'static str| {
            div()
                .id(id)
                .px(px(7.))
                .py(px(1.))
                .rounded(px(4.))
                .border_1()
                .border_color(self.theme.color("editorWidget.border").unwrap_or(muted))
                .bg(badge_bg)
                .text_size(px(11.5))
                .font_weight(FontWeight::SEMIBOLD)
                .text_color(fg)
                .cursor_pointer()
                .hover(move |el| el.bg(hover_bg))
                .child(text)
        };
        let scale_bar = div()
            .flex()
            .items_center()
            .gap(px(4.))
            .child(div().text_size(px(11.)).text_color(muted).mr(px(2.)).child("UI Scale"))
            .child(scale_btn("settings-scale-smaller", "−").on_click(cx.listener(|workbench, _, _, cx| workbench.zoom_window(Some(-0.5), cx))))
            .child(div().min_w(px(38.)).text_center().text_size(px(11.5)).font_weight(FontWeight::SEMIBOLD).text_color(fg).child(format!("{scale_pct}%")))
            .child(scale_btn("settings-scale-bigger", "+").on_click(cx.listener(|workbench, _, _, cx| workbench.zoom_window(Some(0.5), cx))))
            .when(zoom_level.abs() >= 0.01, |bar| {
                bar.child(scale_btn("settings-scale-reset", "Reset").on_click(cx.listener(|workbench, _, _, cx| workbench.zoom_window(None, cx))))
            });
        div()
            .mt(px(10.))
            .flex()
            .flex_wrap()
            .items_center()
            .gap_y(px(6.))
            .child(tab("settings-tab-user", label(&crate::nls::localize_key(Some("vs/workbench/contrib/preferences/browser/preferencesWidgets#userSettings"), "User"), Target::UserLocal), editor.target == Target::UserLocal).on_click(cx.listener(|workbench, _, _, cx| {'''
if "settings-scale-smaller" in sv:
    print("settings_editor_view.rs: scale controls already present")
elif sv.count(old_tabs) != 1:
    raise SystemExit(f"settings_editor_view.rs tabs anchor gone (count={sv.count(old_tabs)})")
else:
    sv = sv.replace(old_tabs, new_tabs, 1)

old_tabs_end = '''                tabs.child(layout)
            })
    }

    /// `layoutSettings.resource`:'''
new_tabs_end = '''                tabs.child(layout)
            })
            .child(div().flex_1().min_w(px(8.)))
            .child(scale_bar)
    }

    /// `layoutSettings.resource`:'''
if "child(scale_bar)" in sv:
    print("settings_editor_view.rs: scale bar already attached")
elif sv.count(old_tabs_end) != 1:
    raise SystemExit(f"settings_editor_view.rs tabs end anchor gone (count={sv.count(old_tabs_end)})")
else:
    sv = sv.replace(old_tabs_end, new_tabs_end, 1)

settings_view_path.write_text(sv)
print("settings_editor_view.rs: zoom commands and UI scale controls added")
ZOOM_WIRE_PATCH

# Manifest: RSCodeActivity is the launcher and owns the workbench; the Linux backend
# setup is now a modal editor inside it (the same modal window as Settings), not a
# separate Android activity.
python3 - "$DEST/Cargo.toml" <<'MANIFEST_PATCH'
from pathlib import Path
import sys, tomllib
path = Path(sys.argv[1])
text = path.read_text()
if 'RSCodeSetupActivity' in text:
    raise SystemExit("Cargo.toml still declares the removed RSCodeSetupActivity")
parsed = tomllib.loads(text)
activities = parsed["package"]["metadata"]["android"]["application"]["activity"]
if not isinstance(activities, list) or activities[0].get("name") != ".RSCodeActivity":
    raise SystemExit("Cargo.toml launcher activity is not RSCodeActivity")
filters = activities[0].get("intent_filter", [])
if not any("android.intent.action.MAIN" in (f.get("actions") or []) and "android.intent.category.LAUNCHER" in (f.get("categories") or []) for f in filters):
    raise SystemExit("RSCodeActivity is missing the MAIN/LAUNCHER filter")
print("Cargo.toml: RSCodeActivity is the launcher, no setup activity")
MANIFEST_PATCH

# The builder's vendoring step patches $SRC/Cargo.toml (the repo root), but RSCode's
# workspace lives in native/. A root workspace shim with no members satisfies those
# patch calls (their entries stay unused: RSCode has no egui/winit deps).
if [[ ! -f "$SRC_ABS/Cargo.toml" ]]; then
    printf '[workspace]\nmembers = []\nexclude = ["apps/rscode-android", "native", "upstream"]\nresolver = "2"\n' > "$SRC_ABS/Cargo.toml"
    echo "root Cargo.toml: workspace shim for builder vendoring (real workspace is native/)"
fi

# --------------------------------------------------------------------------------------------------
# The Termux shim (same bridge as the Coiman ports): one binary, several names in the
# APK lib dir. PATH-resolved copies (libgit.so, librg.so, ...) dispatch on argv[0];
# librscode_termux_shell.so is the integrated terminal's shell (SHELL env, __terminal__).
# --------------------------------------------------------------------------------------------------
find_ndk() {
    local candidate
    for candidate in "${ANDROID_NDK_HOME:-}" "${ANDROID_NDK_ROOT:-}" "${NDK_HOME:-}"; do
        [[ -n "$candidate" && -d "$candidate" ]] && { echo "$candidate"; return; }
    done
    candidate="$(find "$ROOT/android-sdk/ndk" -maxdepth 1 -mindepth 1 -type d 2>/dev/null | sort -V | tail -n 1)"
    [[ -n "$candidate" ]] && { echo "$candidate"; return; }
    candidate="$(find "$HOME/Android/Sdk/ndk" "$HOME/Android/sdk/ndk" -maxdepth 1 -mindepth 1 -type d 2>/dev/null | sort -V | tail -n 1)"
    [[ -n "$candidate" ]] && { echo "$candidate"; return; }
    return 1
}
NDK_PATH="$(find_ndk || true)"
[[ -n "$NDK_PATH" ]] || { echo "ERROR: could not find the Android NDK to build the Termux shim" >&2; exit 1; }
TOOLCHAIN="$NDK_PATH/toolchains/llvm/prebuilt/linux-x86_64"
CC="$TOOLCHAIN/bin/aarch64-linux-android28-clang"
if [[ ! -x "$CC" ]]; then
    CC="$(find "$TOOLCHAIN/bin" -maxdepth 1 -name 'aarch64-linux-android*-clang' -type f | sort -V | tail -n 1)"
fi
[[ -n "$CC" && -x "$CC" ]] || { echo "ERROR: no arm64 clang in $TOOLCHAIN/bin" >&2; exit 1; }

SHIM_DIR="$DEST/extra-jniLibs/arm64-v8a"
mkdir -p "$SHIM_DIR"
echo "Compiling the Termux shim with $CC"
"$CC" -O2 -fPIE -pie -pthread -o "$SHIM_DIR/librscode_termux_shim.so" "$ADAPTER/shim/termux_shim.c"
for tool in rscode_termux_shell git rg fastfetch python3 node cargo rust-analyzer; do
    cp -f "$SHIM_DIR/librscode_termux_shim.so" "$SHIM_DIR/lib${tool}.so"
done
# Bundle the proot runtime (Termux's Android arm64 build) and xz/liblzma from pinned
# Termux packages. Files live in the APK native library directory so targetSdk 35 permits
# execve of proot, its loader and xz; writable shared libraries are copied by the installer.
PROOT_CACHE="$SRC_ABS/.rscode-proot-runtime"
mkdir -p "$PROOT_CACHE"
fetch_deb() {
    local name="$1" url="$2" sha="$3"
    local deb="$PROOT_CACHE/$name.deb"
    if [[ ! -f "$deb" ]] || ! printf '%s  %s\n' "$sha" "$deb" | sha256sum -c --status; then
        echo "Downloading Termux $name package..."
        curl -fsSL --retry 3 -o "$deb.tmp" "$url" || { echo "ERROR: could not download $name" >&2; exit 1; }
        printf '%s  %s\n' "$sha" "$deb.tmp" | sha256sum -c --status || { echo "ERROR: checksum mismatch for $name" >&2; exit 1; }
        mv -f "$deb.tmp" "$deb"
    fi
}
TERMUX_POOL="https://packages.termux.dev/apt/termux-main/pool/main"
fetch_deb proot "$TERMUX_POOL/p/proot/proot_5.1.107.107_aarch64.deb" 5436ecca1fa271ec1dfb8e48dd5df9bd2a6eba4e29c7f5066a07bddc7906beb3
fetch_deb libtalloc "$TERMUX_POOL/libt/libtalloc/libtalloc_2.6.0_aarch64.deb" 9e1a28ccd53d96cf3f45ee51275f006f642cada4ee551dc38a1a96d4978d753d
fetch_deb libandroid-shmem "$TERMUX_POOL/liba/libandroid-shmem/libandroid-shmem_0.7_aarch64.deb" 0da3a24d558b93c92bcf8d611e0826a99ff96e396b148e6cdf33b47c47c57ff6
fetch_deb xz-utils "$TERMUX_POOL/x/xz-utils/xz-utils_5.8.5_aarch64.deb" a072317e6bfcd3924c4d308c74913fc09662cbdc3c4772fe8aaf2e6b67cfc354
fetch_deb liblzma "$TERMUX_POOL/libl/liblzma/liblzma_5.8.5_aarch64.deb" 941f2d822b81dd649ff921d14c024f7823ae55d9ddb085292634a9eb430b0de7
PROOT_EXTRACT="$PROOT_CACHE/extract"
extract_deb() {
    local name="$1"
    local out="$PROOT_EXTRACT/$name"
    if [[ ! -d "$out/data" ]]; then
        rm -rf "$out"
        mkdir -p "$out"
        if command -v dpkg-deb >/dev/null 2>&1; then
            dpkg-deb -x "$PROOT_CACHE/$name.deb" "$out" || { echo "ERROR: could not extract $name" >&2; exit 1; }
        else
            ar p "$PROOT_CACHE/$name.deb" data.tar.xz | tar -xJf - -C "$out" || { echo "ERROR: could not extract $name" >&2; exit 1; }
        fi
    fi
}
for pkg in proot libtalloc libandroid-shmem xz-utils liblzma; do extract_deb "$pkg"; done
cp -f "$PROOT_EXTRACT/proot/data/data/com.termux/files/usr/bin/proot" "$SHIM_DIR/libproot.so"
cp -f "$PROOT_EXTRACT/proot/data/data/com.termux/files/usr/libexec/proot/loader" "$SHIM_DIR/libproot_loader.so"
cp -f "$PROOT_EXTRACT/libtalloc/data/data/com.termux/files/usr/lib/libtalloc.so.2.6.0" "$SHIM_DIR/libproot_talloc.so"
cp -f "$PROOT_EXTRACT/libandroid-shmem/data/data/com.termux/files/usr/lib/libandroid-shmem.so" "$SHIM_DIR/libproot_shmem.so"
cp -f "$PROOT_EXTRACT/xz-utils/data/data/com.termux/files/usr/bin/xz" "$SHIM_DIR/libxz.so"
cp -f "$PROOT_EXTRACT/liblzma/data/data/com.termux/files/usr/lib/liblzma.so.5.8.5" "$SHIM_DIR/libproot_lzma.so"
cp -f "$BUN_ANDROID" "$SHIM_DIR/librscode_bun.so"
# --------------------------------------------------------------------------------------------------
# Built-in tools for the built-in Android shell backend ("android" in Linux Backend Setup): git,
# ripgrep and fastfetch work with no Linux environment at all, and app paths need no
# translation. Static builds from pinned release assets, checked against pinned sha256:
#   git 2.56.1      baulk/git-minimal musl-static aarch64 (GPL-2.0; build tooling MIT)
#   ripgrep 16.0.0  BurntSushi/ripgrep aarch64-unknown-linux-musl (MIT or Unlicense)
#   fastfetch 2.72  fastfetch-cli/fastfetch android-aarch64 (MIT; needs only system libraries)
# Executables go to the APK lib dir as libtool_*.so (the only place an app may exec from);
# files/bin/<tool> still points at the shim, which launches them with their paths set.
# git: its compiled-in shell "/bin/sh" (hooks, aliases, editors) does not exist on Android; it is
# rewritten to "sh", which git looks up on PATH (/system/bin/sh). Helper scripts get the Android
# shebang. Data (templates, CA bundle, sourced shell libraries) ships as git.zip with links.txt:
# RSCodeBackend.ensureBuiltinTools extracts it to files/git and links each helper in
# libexec/git-core to the lib dir.
# --------------------------------------------------------------------------------------------------
TOOLS_OUT="$SRC_ABS/.rscode-builtin-tools"
TOOLS_STAMP="git 2.56.1, ripgrep 16.0.0, fastfetch 2.72.0, layout 1"
if [[ "$(cat "$TOOLS_OUT/.stamp" 2>/dev/null)" != "$TOOLS_STAMP" ]]; then
    echo "Fetching built-in git, ripgrep and fastfetch..."
    rm -rf "$TOOLS_OUT"; mkdir -p "$TOOLS_OUT/lib"
    python3 - "$TOOLS_OUT" <<'PY'
import hashlib, io, os, stat, sys, tarfile, urllib.request, zipfile
from pathlib import Path
out = Path(sys.argv[1])
lib = out / "lib"

def fetch(url, sha256):
    with urllib.request.urlopen(url, timeout=300) as response:
        data = response.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != sha256:
        raise SystemExit(f"{url}: sha256 {digest} does not match the pinned {sha256}")
    return data

def members(data, mode):
    archive = tarfile.open(fileobj=io.BytesIO(data), mode=mode)
    for member in archive.getmembers():
        name = member.name.lstrip("./")
        if name.startswith("/") or ".." in Path(name).parts:
            raise SystemExit(f"unsafe path in archive: {member.name}")
        yield archive, member, name

def elf_aarch64(blob, what):
    if blob[:4] != b"\x7fELF" or blob[4] != 2 or int.from_bytes(blob[18:20], "little") != 183:
        raise SystemExit(f"{what}: not a 64-bit aarch64 ELF")

def put(name, blob):
    path = lib / name
    path.write_bytes(blob)
    path.chmod(0o755)

# git: the binary, the HTTPS helper and gettext's envsubst are ELF; scripts and data are text.
git = fetch("https://github.com/baulk/git-minimal/releases/download/v2.56.1/"
            "git-minimal-musl-v2.56.1-linux-aarch64.tar.xz",
            "f62332d84b40c15e3d572dff87fe91d9ddead7da3b81d3123a7abe424e4e0a4e")
ELF_HELPERS = {"git-remote-http": "libtool_git_remote_http.so",
               "git-sh-i18n--envsubst": "libtool_git_sh_i18n_envsubst.so"}
HELPER_ALIASES = {"git-remote-https": "git-remote-http", "git-remote-ftp": "git-remote-http",
                  "git-remote-ftps": "git-remote-http"}
links = {"git": "libtool_git.so"}
data = {}
def shell_path_patched(blob, what):
    # SHELL_PATH: exactly one "/bin/sh" string in git's binaries that run commands.
    count = blob.count(b"/bin/sh\x00")
    if count > 1:
        raise SystemExit(f"{what}: {count} '/bin/sh' strings, expected at most one")
    return blob.replace(b"/bin/sh\x00", b"sh\x00\x00\x00\x00\x00\x00")
for archive, member, name in members(git, "r:xz"):
    if not member.isfile():
        continue
    # Paths sit under one top folder: git-minimal-musl-v2.56.1-linux-aarch64/bin/git.
    name = name.split("/", 1)[1] if "/" in name else name
    blob = archive.extractfile(member).read()
    base = name.rsplit("/", 1)[-1]
    if name == "bin/git":
        elf_aarch64(blob, name)
        if blob.count(b"/bin/sh\x00") != 1:
            raise SystemExit("bin/git: expected exactly one '/bin/sh' (SHELL_PATH) to rewrite")
        put("libtool_git.so", shell_path_patched(blob, name))
    elif name.startswith("libexec/git-core/"):
        rel = name[len("libexec/git-core/"):]
        if base in ELF_HELPERS:
            elf_aarch64(blob, name)
            put(ELF_HELPERS[base], shell_path_patched(blob, name))
            links[base] = ELF_HELPERS[base]
        elif blob.startswith(b"#!/bin/sh") and "/" not in rel:
            libname = "libtool_" + base.replace("-", "_") + ".so"
            put(libname, b"#!/system/bin/sh" + blob[len(b"#!/bin/sh"):])
            links[base] = libname
        elif not blob.startswith(b"\x7fELF"):
            data["libexec/git-core/" + rel] = blob  # sourced shell libraries, mergetools
    elif name.startswith("share/git-core/templates/") or name == "share/git-minimal/curl-ca-bundle.crt":
        data[name] = blob
for alias, target in HELPER_ALIASES.items():
    links[alias] = links[target]
if "git-remote-http" not in links or "share/git-minimal/curl-ca-bundle.crt" not in data:
    raise SystemExit("git-minimal layout changed: git-remote-http or the CA bundle is missing")
with zipfile.ZipFile(out / "git.zip", "w", zipfile.ZIP_DEFLATED) as z:
    for name in sorted(data):
        z.writestr(name, data[name])
    z.writestr("links.txt", "".join(f"{link} {target}\n" for link, target in sorted(links.items())))
    z.writestr("VERSION", "git-minimal 2.56.1 layout 1\n")

# ripgrep: one static binary.
rg = fetch("https://github.com/BurntSushi/ripgrep/releases/download/16.0.0/"
           "ripgrep-16.0.0-aarch64-unknown-linux-musl.tar.gz",
           "374f1886be881e8e8683d7107278f7af1b6017fda75eb97de71f5783f42b0110")
for archive, member, name in members(rg, "r:gz"):
    if member.isfile() and name.endswith("/rg"):
        blob = archive.extractfile(member).read()
        elf_aarch64(blob, name)
        put("libtool_rg.so", blob)
# fastfetch: Termux-style tree; the binary links only Android system libraries.
ff = fetch("https://github.com/fastfetch-cli/fastfetch/releases/download/2.72.0/"
           "fastfetch-android-aarch64.tar.gz",
           "0706eb7ea93a816f54faf8063e594a22651341db8c9097be48c0f8e537ce4ceb")
for archive, member, name in members(ff, "r:gz"):
    if member.isfile() and name.endswith("/usr/bin/fastfetch"):
        blob = archive.extractfile(member).read()
        elf_aarch64(blob, name)
        put("libtool_fastfetch.so", blob)
for needed in ("libtool_git.so", "libtool_rg.so", "libtool_fastfetch.so"):
    if not (lib / needed).is_file():
        raise SystemExit(f"{needed} was not staged")
print(f"built-in tools staged: {len(list(lib.iterdir()))} executables, git.zip with "
      f"{len(data)} data files and {len(links)} links")
PY
    printf '%s' "$TOOLS_STAMP" > "$TOOLS_OUT/.stamp"
fi
cp -f "$TOOLS_OUT"/lib/libtool_*.so "$SHIM_DIR/"
chmod 0755 "$SHIM_DIR"/libtool_*.so
mkdir -p "$DEST/assets/rscode-tools"
cp -f "$TOOLS_OUT/git.zip" "$DEST/assets/rscode-tools/git.zip"
# PTY helper: the built-in Android shell backend runs the shell through it when its caller gave
# it no terminal (pipes); the integrated terminal has its own pty.
"$CC" -static -Os -s -Wall -Wextra -o "$SHIM_DIR/libptyrun.so" "$ADAPTER/tools/ptyrun/ptyrun.c"
chmod 0755 "$SHIM_DIR"/*.so

printf 'Generated by artcraft-android-builder; custom adapter sourced from adapters/rscode.\n' \
    > "$DEST/.artcraft-android-builder-generated"

echo "Installed $TITLE adapter in $DEST"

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
#   * the VS Code tree (tag from port/product.json's upstream version, 1.150.0) is cloned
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
    echo "Cloning VS Code 1.150.0 (shallow) into $SRC_ABS/upstream..."
    rm -rf "$SRC_ABS/upstream"
    git -c filter.lfs.smudge= -c filter.lfs.required=false clone -q --depth 1 --branch 1.150.0 \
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

def ungated(text, item):
    """True when `item` exists and its attribute line (if any) does not leave Android out."""
    at = text.find(item)
    if at < 0:
        return False
    before = text[:at].rstrip("\n")
    attribute = before[before.rfind("#[cfg("):] if before.endswith(")]") and "#[cfg(" in before else ""
    return not attribute or "android" in attribute

if old in t:
    t = t.replace(old, new, 1)
    changed = True
    print("gpui.rs: priority-queue re-export enabled for Android")
elif new not in t:
    if not ungated(t, "pub use queue::{PriorityQueueReceiver, PriorityQueueSender};"):
        raise SystemExit("gpui.rs: priority-queue re-export anchor gone and the re-export is still gated")
    print("gpui.rs: priority-queue re-export already ungated (newer gpui-fast); skipping")
mod_old = "#[cfg(any(\n    test,\n    target_os = \"windows\",\n    target_os = \"linux\",\n    target_family = \"wasm\",\n    feature = \"test-support\",\n    feature = \"bench-support\"\n))]\npub mod queue;"
mod_new = "#[cfg(any(\n    test,\n    target_os = \"windows\",\n    target_os = \"linux\",\n    target_os = \"android\",\n    target_family = \"wasm\",\n    feature = \"test-support\",\n    feature = \"bench-support\"\n))]\npub mod queue;"
if mod_old in t:
    t = t.replace(mod_old, mod_new, 1)
    changed = True
    print("gpui.rs: queue module enabled for Android")
elif mod_new not in t:
    if not ungated(t, "pub mod queue;"):
        raise SystemExit("gpui.rs: queue module anchor gone and the module is still gated")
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
# macos/linux/windows. Android reuses the Linux ones (target platform name, curl-based
# request service - curl is absent on Android, so requests fail gracefully at runtime;
# secrets fall back to the in-memory store via the io::Error alias like Windows).
# --------------------------------------------------------------------------------------------------
python3 - "$SRC_ABS/native/crates/exthost/src/stores/mod.rs" "$SRC_ABS/native/crates/exthost/src/main_thread_secret_state.rs" "$SRC_ABS/native/crates/exthost/src/request.rs" "$SRC_ABS/native/crates/exthost/src/request/linux.rs" <<'PY'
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
# request.rs on Android: no curl binary on device, so HTTP goes through the Java
# HttpBridge class (HttpURLConnection) over JNI (request/android.rs). The Linux
# module stays for linux/windows only (its Android cfg helpers above are unused).
# Normalize any earlier state first (raw upstream, intermediate Linux-on-Android,
# or already final) and then write the final cfg selection.
rreq = Path(sys.argv[3])
t = rreq.read_text()
t = t.replace(
    '#[cfg(any(target_os = "linux", target_os = "windows"))]\nmod linux;\n#[cfg(target_os = "android")]\nmod android;',
    '#[cfg(any(target_os = "linux", target_os = "windows"))]\nmod linux;', 1)
t = t.replace(
    '#[cfg(any(target_os = "linux", target_os = "android", target_os = "windows"))]\nmod linux;',
    '#[cfg(any(target_os = "linux", target_os = "windows"))]\nmod linux;', 1)
t = t.replace(
    '#[cfg(target_os = "linux")]\nuse linux::{lookup_kerberos_authorization, resolve_proxy_with, send};\n'
    '#[cfg(target_os = "android")]\nuse android::{lookup_kerberos_authorization, resolve_proxy_with, send};',
    '#[cfg(target_os = "linux")]\nuse linux::{lookup_kerberos_authorization, resolve_proxy_with, send};', 1)
t = t.replace(
    '#[cfg(any(target_os = "linux", target_os = "android"))]\nuse linux::{lookup_kerberos_authorization, resolve_proxy_with, send};',
    '#[cfg(target_os = "linux")]\nuse linux::{lookup_kerberos_authorization, resolve_proxy_with, send};', 1)
old_mod = '#[cfg(any(target_os = "linux", target_os = "windows"))]\nmod linux;'
new_mod = ('#[cfg(any(target_os = "linux", target_os = "windows"))]\nmod linux;\n'
           '#[cfg(target_os = "android")]\nmod android;')
old_use = '#[cfg(target_os = "linux")]\nuse linux::{lookup_kerberos_authorization, resolve_proxy_with, send};'
new_use = ('#[cfg(target_os = "linux")]\nuse linux::{lookup_kerberos_authorization, resolve_proxy_with, send};\n'
           '#[cfg(target_os = "android")]\nuse android::{lookup_kerberos_authorization, resolve_proxy_with, send};')
if t.count(old_mod) != 1 or t.count(old_use) != 1:
    raise SystemExit(f"request.rs mod/use anchors gone (mod={t.count(old_mod)}, use={t.count(old_use)})")
t = t.replace(old_mod, new_mod, 1).replace(old_use, new_use, 1)
rreq.write_text(t)
print("request.rs: Android module selected (HttpBridge over JNI)")
p = Path(sys.argv[4])
t = p.read_text()
for fn in ("resolve_proxy_with", "lookup_kerberos_authorization"):
    old = f'#[cfg(target_os = "linux")]\npub(super) fn {fn}'
    new = f'#[cfg(any(target_os = "linux", target_os = "android"))]\npub(super) fn {fn}'
    if t.count(old) == 1:
        t = t.replace(old, new, 1)
    elif t.count(new) != 1:
        raise SystemExit(f"request/linux.rs anchor gone for {fn}")
p.write_text(t)
print("request/linux.rs: Android fallbacks added")
PY

# --------------------------------------------------------------------------------------------------
# Android extension host: the bundled Node launcher (libnode_bin.so) runs the exthost bundle
# staged under app_root/out-exthost. Runtime::executable uses RSCODE_NODE_BIN (set by the
# Android shell), requests go through HttpBridge (JNI), and app main always picks Node.
# --------------------------------------------------------------------------------------------------
cp -f "$ADAPTER/patches/exthost-request-android.rs" "$SRC_ABS/native/crates/exthost/src/request/android.rs"
# Android extension installs stream the VSIX to disk through HttpBridge.httpDownload instead
# of buffering + base64 in the Java heap (large extensions OOM the 256 MB Dalvik heap).
python3 - "$SRC_ABS/native/crates/exthost/src/request.rs" "$SRC_ABS/native/crates/exthost/src/stores/vscode.rs" <<'PY'
from pathlib import Path
import sys

p = Path(sys.argv[1])
t = p.read_text()
marker = "#[cfg(target_os = \"android\")]\npub fn download_to_file("
if marker not in t:
    old = '#[cfg(target_os = "android")]\nuse android::{lookup_kerberos_authorization, resolve_proxy_with, send};'
    new = old + '''

/// Streams a GET response into `dest` (Android: HttpBridge.httpDownload over JNI, no whole-body buffer).
#[cfg(target_os = "android")]
pub fn download_to_file(url: &str, headers: &[(&str, &str)], dest: &std::path::Path) -> anyhow::Result<u16> {
    android::download(url, headers, dest)
}'''
    if t.count(old) != 1:
        raise SystemExit(f"request.rs android use anchor gone ({t.count(old)})")
    t = t.replace(old, new, 1)
    p.write_text(t)
print("request.rs: Android download_to_file helper added")

p = Path(sys.argv[2])
t = p.read_text()
if "#[cfg(target_os = \"android\")]\n    fn get_to_file(" not in t:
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

    # The non-Android download_vsix stays for other targets; silence dead-code on Android by cfg.
    old_vsix_fn = "    /// `downloadVSIX`: two attempts, each checked to be a zip with `extension/package.json`.\n    fn download_vsix("
    new_vsix_fn = "    /// `downloadVSIX`: two attempts, each checked to be a zip with `extension/package.json`.\n    #[cfg(not(target_os = \"android\"))]\n    fn download_vsix("
    if t.count(old_vsix_fn) == 1:
        t = t.replace(old_vsix_fn, new_vsix_fn, 1)
    elif new_vsix_fn not in t:
        raise SystemExit("vscode.rs download_vsix signature anchor gone")
    p.write_text(t)
print("vscode.rs: Android VSIX downloads stream to disk")
PY
python3 - "$SRC_ABS/native/crates/exthost/src/lib.rs" "$SRC_ABS/native/crates/exthost/Cargo.toml" "$SRC_ABS/native/crates/app/src/main.rs" <<'PY'
from pathlib import Path
import sys

# Runtime::executable: Android has no bundled `node` beside app_process64; use RSCODE_NODE_BIN.
p = Path(sys.argv[1])
t = p.read_text()
if "#[cfg(target_os = \"android\")]\n        if matches!(self, Runtime::Node)" not in t:
    old = "    pub fn executable(self) -> PathBuf {\n        let name = match self {"
    new = (
        "    pub fn executable(self) -> PathBuf {\n"
        "        // Android: `current_exe()` is the system's app_process64. The bundled Node launcher\n"
        "        // ships as libnode_bin.so in the APK's native library directory (the only exec-allowed\n"
        "        // place) and the Android shell passes its absolute path as RSCODE_NODE_BIN.\n"
        "        #[cfg(target_os = \"android\")]\n"
        "        if matches!(self, Runtime::Node) {\n"
        "            if let Some(node_bin) = std::env::var_os(\"RSCODE_NODE_BIN\").filter(|node_bin| !node_bin.is_empty()) {\n"
        "                return PathBuf::from(node_bin);\n"
        "            }\n"
        "            return PathBuf::from(\"libnode_bin.so\");\n"
        "        }\n"
        "        let name = match self {"
    )
    if t.count(old) == 1:
        t = t.replace(old, new, 1)
        p.write_text(t)
        print("exthost lib.rs: Runtime::executable uses RSCODE_NODE_BIN on Android")
    elif new not in t:
        raise SystemExit("exthost lib.rs Runtime::executable anchor gone")
else:
    print("exthost lib.rs: Runtime::executable already patched")

# exthost Cargo.toml: JNI deps for request/android.rs.
p = Path(sys.argv[2])
t = p.read_text()
if "[target.'cfg(target_os = \"android\")'.dependencies]" not in t:
    anchor = "[target.'cfg(target_os = \"macos\")'.dependencies]"
    if anchor not in t:
        raise SystemExit("exthost Cargo.toml macOS anchor gone")
    t = t.replace(anchor, "[target.'cfg(target_os = \"android\")'.dependencies]\njni = \"0.21\"\nndk-context = \"0.1\"\n\n" + anchor, 1)
    p.write_text(t)
print("exthost Cargo.toml: jni + ndk-context on Android")

# app main: Android has no `--node` argv and no Bun binary; always run the Node exthost.
p = Path(sys.argv[3])
t = p.read_text()
old = "    let runtime = if args.iter().any(|arg| arg == \"--node\") { Runtime::Node } else { Runtime::Bun };"
new = (
    "    // Android: the app process never receives `--node` (no command line) and no Bun\n"
    "    // binary exists on device, so the bundled Node launcher always runs the host.\n"
    "    #[cfg(target_os = \"android\")]\n"
    "    let runtime = Runtime::Node;\n"
    "    #[cfg(not(target_os = \"android\"))]\n"
    "    let runtime = if args.iter().any(|arg| arg == \"--node\") { Runtime::Node } else { Runtime::Bun };"
)
# `old` is also the last line of `new`, so the patched file still contains it once: check for
# `new` first. Earlier builds re-inserted the Android lines on every run; collapse those copies.
extra = new[: -len(old)]
while t.count(extra) > 1:
    t = t.replace(extra, "", 1)
if new in t:
    p.write_text(t)
    print("main.rs: Android exthost runtime is Node (already patched)")
elif t.count(old) == 1:
    t = t.replace(old, new, 1)
    p.write_text(t)
    print("main.rs: Android exthost runtime is Node")
else:
    raise SystemExit("main.rs runtime selection anchor gone")

# Android can start a second Activity, and so a second android_main, in a process that already
# ran one (the system destroyed the first Activity without finishing it). android_main relaunches
# a fresh process then; this keeps a re-entry from aborting on the already-set user data dir.
t = p.read_text()
old = '    workbench::command_line::USER_DATA.set(user_data.clone()).expect("set once");'
new = (
    '    #[cfg(target_os = "android")]\n'
    '    if workbench::command_line::USER_DATA.set(user_data.clone()).is_err() {\n'
    '        stage_log("main entered again in this process; keeping the first user data dir");\n'
    '    }\n'
    '    #[cfg(not(target_os = "android"))]\n'
    + old
)
if new in t:
    print("main.rs: USER_DATA re-entry already tolerated")
elif t.count(old) == 1:
    p.write_text(t.replace(old, new, 1))
    print("main.rs: USER_DATA re-entry tolerated on Android")
else:
    raise SystemExit(f"main.rs USER_DATA anchor gone (count={t.count(old)})")
PY

# --------------------------------------------------------------------------------------------------
# App-crate Android fallbacks: the workbench's per-OS modules (webview, power,
# keyboard layout, clipboard pasteboard, hotkeys, accessibility, diagnostics,
# policy, icons, host window toggles) define their items only for macos/linux/
# windows. Android gets the Linux implementations where they are portable Rust
# (reading /proc, env vars, GPUI clipboard formats) and inert stubs where they are
# desktop-only (webviews, global hotkeys, screen readers, power assertions).
# --------------------------------------------------------------------------------------------------
python3 - "$SRC_ABS/native/crates/app/src" "$ADAPTER" <<'PY'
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

# Dialogs: dialog::show_message_box only implements macOS, Linux and Windows message boxes
# (dialog.rs). On Android a non-custom call spawns a task that sends nothing and drops the
# reply, so every modal message box (extension showWarningMessage/showErrorMessage,
# trust prompts, About, ...) resolves as refused/closed without showing.
# Route every dialog through the GPUI custom dialog instead; webview_panels already hides
# native Android WebViews while a custom dialog is open.
patch('workbench/dialogs.rs', [(
    '    /// `useCustomDialog`: `window.dialogStyle` is `custom`.\n'
    '    pub(crate) fn uses_custom_dialogs(&self) -> bool {\n'
    '        self.setting("window.dialogStyle") == "custom"\n'
    '    }',
    '    /// `useCustomDialog`: `window.dialogStyle` is `custom`.\n'
    '    pub(crate) fn uses_custom_dialogs(&self) -> bool {\n'
    '        cfg!(target_os = "android") || self.setting("window.dialogStyle") == "custom"\n'
    '    }',
)])

# terminal profiles: on Android the default terminal is the Termux shim in $SHELL, not the
# local bash a settings-default profile resolves to on PATH. SHELL is files/bin/bash (the same
# shim under the name tools look for; Android itself has no bash). Earlier builds matched only
# the .so name: upgrade a tree patched by them first, so the patch below finds its result.
profiles_rs = src / "terminal/profiles.rs"
profiles_text = profiles_rs.read_text()
old_condition = '    if system_shell.contains("librscode_termux_shell") {\n'
if old_condition in profiles_text:
    profiles_rs.write_text(profiles_text.replace(
        old_condition,
        '    if system_shell.contains("librscode_termux_shell") || system_shell.ends_with("/bin/bash") {\n', 1))
    print("terminal/profiles.rs: Android shell profile upgraded to match SHELL=.../bin/bash")
patch('terminal/profiles.rs', [(
    'pub fn default_profile(profiles: &[Profile], default_name: Option<&str>, system_shell: &str) -> Profile {\n    if let Some(profile) = default_name.and_then(|name| profiles.iter().find(|profile| profile.name == name && !profile.auto_detected)) {',
    'pub fn default_profile(profiles: &[Profile], default_name: Option<&str>, system_shell: &str) -> Profile {\n'
    '    #[cfg(target_os = "android")]\n'
    '    if system_shell.contains("librscode_termux_shell") || system_shell.ends_with("/bin/bash") {\n'
    '        return Profile { name: "Termux".into(), path: PathBuf::from(system_shell), args: Vec::new(), env: HashMap::new(), icon: None, color: None, override_name: false, auto_detected: false, is_from_path: false };\n'
    '    }\n'
    '    if let Some(profile) = default_name.and_then(|name| profiles.iter().find(|profile| profile.name == name && !profile.auto_detected)) {',
)])

# Window close and "open a folder in this window" (relaunch): the window's extension host
# session ends when the workbench entity is released, and the next window opens only after
# that. On Android something keeps the released window's workbench alive (traced on a device:
# the platform window is dropped, the relaunch waits, the release never comes), so the session
# never ends, the next window never opens and the app looks frozen. End the session when the
# window is removed instead: on desktop the release follows the removal at once, so this is the
# same order of events.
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
    ('    pub fn watch_session_end(&mut self, closed: Arc<AtomicBool>, waker: Waker, ended: oneshot::Receiver<()>, cx: &mut Context<Self>) {\n        cx.on_release(move |_, _| {\n',
     '    pub fn watch_session_end(&mut self, closed: Arc<AtomicBool>, waker: Waker, ended: oneshot::Receiver<()>, cx: &mut Context<Self>) {\n'
     '        #[cfg(target_os = "android")]\n'
     '        {\n'
     '            let (closed, waker) = (closed.clone(), waker.clone());\n'
     '            self.lifecycle.end_session = Some(Box::new(move || {\n'
     '                closed.store(true, Ordering::Relaxed);\n'
     '                waker.wake();\n'
     '            }));\n'
     '        }\n'
     '        cx.on_release(move |_, _| {\n'),
    ('            cx.set_quit_mode(gpui::QuitMode::Explicit);\n            window.remove_window();\n',
     '            cx.set_quit_mode(gpui::QuitMode::Explicit);\n'
     '            #[cfg(target_os = "android")]\n'
     '            if let Some(end_session) = workbench.lifecycle.end_session.take() {\n'
     '                end_session();\n'
     '            }\n'
     '            window.remove_window();\n'),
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
# Phone screens: the menu titles do not fit beside the command center (RSCode has no menubar
# overflow yet, so the command center is drawn over View and Go). Under 600 logical pixels the
# default "classic" menu bar becomes the "compact" one-button menu; a value the user set wins.
patch('workbench/menubar.rs', [(
    '        let setting = self.setting("window.menuBarVisibility");\n        let visibility = menubar_visibility(&setting);\n',
    '        let setting = self.setting("window.menuBarVisibility");\n        let visibility = menubar_visibility(&setting);\n'
    '        #[cfg(target_os = "android")]\n'
    '        let visibility = match visibility {\n'
    '            "classic" if f32::from(window.viewport_size().width) < 600. => "compact",\n'
    '            other => other,\n'
    '        };\n',
)])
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
        '    fn bounds_for_range(&mut self, range: Range<usize>, _: Bounds<Pixels>, window: &mut Window, _: &mut Context<Self>) -> Option<Bounds<Pixels>> {\n        if self.focused_input(window).is_some() {\n            return None;\n        }',
        '    fn bounds_for_range(&mut self, range: Range<usize>, element_bounds: Bounds<Pixels>, window: &mut Window, _: &mut Context<Self>) -> Option<Bounds<Pixels>> {\n'
        '        #[cfg(target_os = "android")]\n'
        '        if self.terminal_view.focus.is_focused(window) {\n'
        '            return Some(element_bounds);\n'
        '        }\n'
        '        if self.focused_input(window).is_some() {\n'
        '            #[cfg(target_os = "android")]\n'
        '            {\n'
        '                return Some(element_bounds);\n'
        '            }\n'
        '            #[cfg(not(target_os = "android"))]\n'
        '            {\n'
        '                let _ = &element_bounds;\n'
        '                return None;\n'
        '            }\n'
        '        }\n'
        '        #[cfg(target_os = "android")]\n'
        '        return Some(element_bounds);',
    ),
])

# webview: Android WebView in a PopupWindow owned by com.artcraft.rscode.GpuiWebView.
# The Rust backend (adapters/rscode/webview/android.rs) drives the Java host over JNI;
# the host page (src/vs/workbench/contrib/webview/browser/pre) is staged under assets/app
# below, where extract_app_root puts it at app_root/src/vs/... for the workbench.
adapter_dir = Path(sys.argv[2])
webview_dir = src / "webview"
webview_dir.mkdir(parents=True, exist_ok=True)
(webview_dir / "android.rs").write_text((adapter_dir / "webview" / "android.rs").read_text())
wp = src / "webview.rs"
wt = wp.read_text()
# Drop an older inline stub if a checkout was prepared by an earlier adapter revision.
inline_start = wt.find('#[cfg(target_os = "android")]\nmod android {')
if inline_start != -1:
    inline_end_marker = '#[cfg(target_os = "android")]\npub use android::{ClipView, Retained, View, place, supported};'
    inline_end = wt.find(inline_end_marker, inline_start)
    if inline_end == -1:
        raise SystemExit("webview.rs old inline stub end not found")
    wt = wt[:inline_start] + wt[inline_end + len(inline_end_marker):]
old = '#[cfg(target_os = "windows")]\npub use windows::{ClipView, Retained, View, place, supported};'
new = old + '\n#[cfg(target_os = "android")]\nmod android;\n#[cfg(target_os = "android")]\nuse android::Native;\n#[cfg(target_os = "android")]\npub use android::{ClipView, Retained, View, place, supported};'
if new in wt:
    print("webview.rs: Android webview backend already selected")
elif wt.count(old) == 1:
    wt = wt.replace(old, new, 1)
    print("webview.rs: Android webview backend selected")
else:
    raise SystemExit(f"webview.rs Android anchor gone (count={wt.count(old)})")
wp.write_text(wt)
print("webview/android.rs: Android WebView backend staged")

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
anchor = new  # the load_average() just gated above, not the first such cfg in the file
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

# Fonts: Android ships DroidSansMono (not Menlo/DejaVu). The vendored gpui_android
# loads the mono faces; name them in the monospace fallback list so editor/terminal
# family resolution finds a real monospace face instead of falling back to Roboto.
patch('workbench/editor_view/font_info.rs', [(
    'const MONOSPACE_FAMILIES: &[&str] = if cfg!(target_os = "linux") {\n    LINUX_MONOSPACE_FAMILIES\n} else if cfg!(target_os = "windows") {\n    &["Consolas", "Courier New"]\n} else {\n    &[EDITOR_FONT]\n};\nconst LINUX_MONOSPACE_FAMILIES: &[&str] = &["DejaVu Sans Mono", "Liberation Mono", "Noto Sans Mono", "Ubuntu Mono", "Droid Sans Mono"];',
    'const MONOSPACE_FAMILIES: &[&str] = if cfg!(target_os = "linux") {\n    LINUX_MONOSPACE_FAMILIES\n} else if cfg!(target_os = "android") {\n    ANDROID_MONOSPACE_FAMILIES\n} else if cfg!(target_os = "windows") {\n    &["Consolas", "Courier New"]\n} else {\n    &[EDITOR_FONT]\n};\nconst LINUX_MONOSPACE_FAMILIES: &[&str] = &["DejaVu Sans Mono", "Liberation Mono", "Noto Sans Mono", "Ubuntu Mono", "Droid Sans Mono"];\nconst ANDROID_MONOSPACE_FAMILIES: &[&str] = &["Droid Sans Mono", "Roboto Mono", "Noto Sans Mono", "Cutive Mono", "Menlo"];',
)])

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
    ('    #[cfg(target_os = "linux")]\n    pub fn cwd(&self) -> Option<String> {',
     '    #[cfg(any(target_os = "linux", target_os = "android"))]\n    pub fn cwd(&self) -> Option<String> {'),
    # Android: the child is the Termux shim (bytes relayed to Termux's own pty, which handles
    # line discipline); the local pty must be raw so keys reach Termux immediately and are not
    # echoed twice (local kernel echo + remote readline echo).
    ('    if unsafe { libc::tcgetattr(master.as_raw_fd(), &mut termios) } == 0 {\n        termios.c_iflag |= libc::IUTF8;',
     '    if unsafe { libc::tcgetattr(master.as_raw_fd(), &mut termios) } == 0 {\n'
     '        #[cfg(target_os = "android")]\n'
     '        // SAFETY: `termios` was just filled by tcgetattr; cfmakeraw only writes it.\n'
     '        unsafe { libc::cfmakeraw(&mut termios) };\n'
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
# desktop main's args[1..] slice panics. Guard it.
python3 - "$SRC_ABS/native/crates/app/src/main.rs" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
t = p.read_text()
old = "    let parsed = match argv::parse_and_validate(&args[1..]) {"
new = ("    let argv_rest: &[String] = if args.len() > 1 { &args[1..] } else { &[] };\n"
       "    let parsed = match argv::parse_and_validate(argv_rest) {")
if t.count(old) == 1:
    t = t.replace(old, new, 1)
    p.write_text(t)
    print("main.rs: argv slice guarded for empty Android argv")
elif t.count(new) != 1:
    raise SystemExit("main.rs argv[1..] anchor gone")
PY

# Stage checkpoints inside the desktop main (Android stderr is swallowed, so the
# shim appends to a file on shared storage instead; harmless in production).
python3 - "$SRC_ABS/native/crates/app/src/main.rs" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
t = p.read_text()
# The checkpoints go to the app's private temp folder (TMPDIR, set by android_main), kept
# small: shared storage would let other apps read them and nothing would ever trim it.
STAGE_LOG_BODY = (
    "    use std::io::Write;\n"
    "    let Some(dir) = std::env::var_os(\"TMPDIR\") else { return };\n"
    "    let path = std::path::Path::new(&dir).join(\"rscode-stage.log\");\n"
    "    let append = std::fs::metadata(&path).is_ok_and(|meta| meta.len() < 256 * 1024);\n"
    "    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).write(true).append(append).truncate(!append).open(&path) {\n"
    "        let _ = writeln!(f, \"{msg}\");\n"
    "    }\n"
)
OLD_STAGE_LOG_BODY = (
    "    use std::io::Write;\n"
    "    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(\"/sdcard/rscode-stage.log\") {\n"
    "        let _ = writeln!(f, \"{msg}\");\n"
    "    }\n"
)
if OLD_STAGE_LOG_BODY in t:
    t = t.replace(OLD_STAGE_LOG_BODY, STAGE_LOG_BODY, 1)
if True:
    sig = ("pub fn rscode_main() -> anyhow::Result<()> {" if "pub fn rscode_main() -> anyhow::Result<()> {" in t
           else "fn main() -> anyhow::Result<()> {")
    pairs = []
    if "fn stage_log" not in t:
        pairs.append((
         sig,
         "#[cfg(target_os = \"android\")]\n"
         "fn stage_log(msg: &str) {\n"
         + STAGE_LOG_BODY +
         "}\n\n"
         + sig + "\n"
         "    #[cfg(target_os = \"android\")]\n"
         "    stage_log(\"enter\");"))
    pairs += [
        ("    std::fs::create_dir_all(&user_data).with_context(|| format!(\"creating {}\", user_data.display()))?;",
         "    std::fs::create_dir_all(&user_data).with_context(|| format!(\"creating {}\", user_data.display()))?;\n"
         "    #[cfg(target_os = \"android\")]\n"
         "    stage_log(&format!(\"user_data ok: {}\", user_data.display()));"),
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
        ("        if opens_startup && let Err(error) = open_window(startup, cx) {\n"
         "            eprintln!(\"{error:#}\");\n"
         "            std::process::exit(1);",
         "        if opens_startup && let Err(error) = open_window(startup, cx) {\n"
         "            eprintln!(\"{error:#}\");\n"
         "            #[cfg(target_os = \"android\")]\n"
         "            stage_log(&format!(\"open_window failed: {error:#}\"));\n"
         "            std::process::exit(1);"),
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
# Android webview backend (webview/android.rs) calls GpuiWebView statics over JNI.
if "[target.'cfg(target_os = \"android\")'.dependencies]" not in t:
    anchor = "[target.'cfg(target_os = \"macos\")'.dependencies]"
    if anchor not in t:
        raise SystemExit("app Cargo.toml macOS target anchor gone")
    t = t.replace(anchor, "[target.'cfg(target_os = \"android\")'.dependencies]\njni = \"0.21\"\nndk-context = \"0.1\"\n\n" + anchor, 1)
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
mkdir -p "$DEST/src" "$DEST/java/com/artcraft/rscode" "$DEST/res"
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
    // Plain-named tool symlinks first on PATH: the APK lib dir only carries lib<tool>.so
    // copies, but app code spawns tools by name (git, rg, python3, ...). The shim
    // dispatches on argv[0], so files/bin/<tool> -> lib<tool>.so routes into Termux.
    let bindir = app.internal_data_path().map(|dir| {
        let bin = std::path::PathBuf::from(dir).join("bin");
        let _ = std::fs::create_dir_all(&bin);
        // Links from earlier builds for shells that are not routed.
        for stale in ["zsh", "fish"] {
            let _ = std::fs::remove_file(bin.join(stale));
        }
        // (No `node` here: libnode.so is the real Node library that libnode_bin.so loads, not a
        // shim copy; `node` goes through the shim below like the other tools.)
        for tool in ["git", "rg", "python3", "cargo", "rust-analyzer"] {
            let link = bin.join(tool);
            let _ = std::fs::remove_file(&link);
            let _ = std::os::unix::fs::symlink(format!("{libdir}/lib{tool}.so"), &link);
        }
        // Other programs extensions, tasks and language tools start by name. They run in the
        // chosen Linux environment (Termux or a container) through the same shim, which
        // takes the program from the name it was started as. `bash` is the POSIX shell that
        // tools look for (agents and task runners run their commands through it; Android
        // has none of its own), and SHELL names it too (below).
        for tool in [
            "bash", "node", "python", "pip", "pip3", "npm", "npx", "yarn", "pnpm", "deno",
            "bun", "make", "cmake", "ninja", "gcc", "g++", "cc", "c++", "clang", "clang++",
            "clangd", "gdb", "lldb", "go", "gopls", "java", "javac", "kotlin", "ruby", "gem",
            "perl", "php", "lua", "rustc", "rustup", "rustfmt", "zig", "dotnet", "ssh", "scp",
            "fastfetch",
        ] {
            let link = bin.join(tool);
            let _ = std::fs::remove_file(&link);
            let _ = std::os::unix::fs::symlink(format!("{libdir}/librscode_termux_shim.so"), &link);
        }
        bin
    });
    // SAFETY: before any thread starts (android_main entry).
    unsafe {
        if let Some(req) = &req {
            std::env::set_var("RSCODE_TERMUX_REQ", req);
        }
        std::env::set_var("RSCODE_TERMUX_PUBLIC", "/sdcard/Documents/RSCodeTermux");
        // SHELL names a `bash` (files/bin/bash, the shim): tools that need a POSIX shell look
        // for one by that name. Started without arguments on a terminal, the shim opens the
        // interactive shell of the chosen environment, as librscode_termux_shell.so does.
        let bash = bindir.as_ref().map(|bin| bin.join("bash")).filter(|bash| bash.exists());
        match bash {
            Some(bash) => std::env::set_var("SHELL", bash),
            None => std::env::set_var("SHELL", &shell),
        }
        if let Some(dir) = app.internal_data_path() {
            let root = std::path::PathBuf::from(&dir).join("resources/app");
            std::env::set_var("NODE_PATH", format!("{}:{}", root.join("node_modules").display(), root.join("out-exthost/node_modules").display()));
            std::env::set_var("VSCODE_CWD", &root);
            std::env::set_var("RSCODE_APP_ROOT", &root);
            std::env::set_var("VSCODE_SRC", &root);
            // The app process starts in `/`; run the extension-host child in the app root like
            // the desktop launch does from the workspace/app directory.
            let _ = std::env::set_current_dir(&root);
            // Extensions can ship Linux ARM64 glibc binaries. Android forbids exec from app
            // data, but the glibc loader bundled in the APK's lib dir can run them from there.
            // Hand the Node extension host a preload that routes such spawns through it.
            let data_root = std::path::PathBuf::from(&dir)
                .parent()
                .map(std::path::Path::to_path_buf)
                .unwrap_or_else(|| std::path::PathBuf::from(&dir));
            std::env::set_var("RSCODE_GLIBC_LIBS", data_root.join("glib").join("lib"));
            std::env::set_var("RSCODE_GLIBC_LOADER", format!("{libdir}/libglibc_ld.so"));
            // `.cjs`: resources/app/package.json declares ES modules, so a `.js` preload there
            // would load as ESM, where `require` is undefined, and the extension host would exit.
            let preload = root.join("android-linux-exec.cjs");
            let node_options = std::env::var("NODE_OPTIONS").unwrap_or_default();
            let require_flag = format!("--require {}", preload.display());
            if !node_options.contains(&require_flag) {
                let combined = if node_options.trim().is_empty() {
                    require_flag
                } else {
                    format!("{node_options} {require_flag}")
                };
                std::env::set_var("NODE_OPTIONS", combined);
            }
        }
        // The bundled Node launcher is an executable in the APK's native library directory
        // (the only app-owned place exec is allowed), beside libnode.so and libc++_shared.so.
        std::env::set_var("RSCODE_NODE_BIN", format!("{libdir}/libnode_bin.so"));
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

/// Extract the bundled VS Code app root (assets/app) into files/resources/app before
/// rscode_main reads product.json from it. A stamp naming this install (the native library
/// directory, which Android renames on every install and update) is written only after a
/// complete pass, so an interrupted first launch extracts again, and an update replaces the
/// files (product.json, webview pages, codicons, grammars) instead of keeping the old ones.
#[cfg(target_os = "android")]
fn extract_app_root(app: &android_activity::AndroidApp) {
    use std::io::Read;
    let Some(base) = app.internal_data_path() else { return };
    let root = std::path::PathBuf::from(base).join("resources/app");
    let stamp_path = root.join(".app-root-stamp");
    let stamp = native_library_dir(app).unwrap_or_default();
    if !stamp.is_empty() && std::fs::read_to_string(&stamp_path).is_ok_and(|old| old == stamp) {
        return;
    }
    let assets = app.asset_manager();
    // Asset listings show files only, so prepare.sh ships app/dirs.txt naming every asset
    // directory (not a dotfile: Gradle asset packaging drops those). An entry is a directory
    // exactly when it is listed there; everything else is a file, empty ones included.
    let mut dirs: Vec<String> = Vec::new();
    if let Some(mut listing) = assets.open(c"app/dirs.txt") {
        let mut text = String::new();
        if listing.read_to_string(&mut text).is_ok() {
            dirs = text.lines().filter(|line| !line.is_empty()).map(str::to_owned).collect();
        }
    }
    if dirs.is_empty() {
        log::error!("stage: app/dirs.txt is missing; the app root cannot be extracted");
        return;
    }
    let mut complete = true;
    for dir in std::iter::once(String::new()).chain(dirs.iter().cloned()) {
        let rel = if dir.is_empty() { "app".to_owned() } else { format!("app/{dir}") };
        let out = if dir.is_empty() { root.clone() } else { root.join(&dir) };
        if std::fs::create_dir_all(&out).is_err() {
            complete = false;
            continue;
        }
        let Ok(rel_c) = std::ffi::CString::new(rel.as_str()) else { continue };
        let Some(mut listing) = assets.open_dir(&rel_c) else { continue };
        while let Some(name) = listing.next() {
            let name = name.to_string_lossy().into_owned();
            let child = if dir.is_empty() { name.clone() } else { format!("{dir}/{name}") };
            if dirs.contains(&child) {
                continue; // a directory: extracted by its own pass
            }
            let Ok(child_c) = std::ffi::CString::new(format!("app/{child}")) else { continue };
            // An empty file is listed but cannot be opened (the asset manager has no data for
            // it), so a listed file that does not open is written empty.
            let mut data = Vec::new();
            let opened = assets.open(&child_c).map(|mut asset| asset.read_to_end(&mut data).is_ok());
            if opened == Some(false) || std::fs::write(out.join(&name), &data).is_err() {
                log::warn!("stage: could not extract app/{child}");
                complete = false;
            }
        }
    }
    let _ = std::fs::create_dir_all(root.join("extensions"));
    if complete && !stamp.is_empty() {
        let _ = std::fs::write(&stamp_path, &stamp);
    }
    log::info!("stage: app root extracted to {} (complete={complete})", root.display());
}

/// Extract the extension-host runtime archives (assets/exthost-assets/*.zip) into
/// files/resources/app with the Java RuntimeAssets helper, before rscode_main scans the
/// built-in extensions and starts the extension host. Uses the same app handle as
/// native_library_dir; failures are logged and leave the app running without the host.
#[cfg(target_os = "android")]
fn extract_runtime_assets(app: &android_activity::AndroidApp) {
    use jni::objects::{JClass, JObject, JValue};
    let Ok(vm) = (unsafe { jni::JavaVM::from_raw(app.vm_as_ptr().cast()) }) else { return };
    let Ok(mut env) = vm.attach_current_thread() else { return };
    let activity = unsafe { JObject::from_raw(app.activity_as_ptr().cast()) };
    // find_class from an attached native thread uses the bootstrap loader, which cannot see
    // app classes; resolve RuntimeAssets through the Activity's application class loader.
    let result = env.with_local_frame(8, |env| -> jni::errors::Result<()> {
        let loader = env.call_method(&activity, "getClassLoader", "()Ljava/lang/ClassLoader;", &[])?.l()?;
        let name = env.new_string("com.artcraft.rscode.RuntimeAssets")?;
        let loaded = env.call_method(&loader, "loadClass", "(Ljava/lang/String;)Ljava/lang/Class;", &[(&name).into()])?.l()?;
        let class = JClass::from(loaded);
        env.call_static_method(&class, "extract", "(Landroid/content/Context;)V", &[JValue::Object(&activity)])?;
        Ok(())
    });
    match result {
        Ok(()) => log::info!("stage: runtime assets extracted"),
        Err(error) => {
            if env.exception_check().unwrap_or(false) {
                let _ = env.exception_describe();
                let _ = env.exception_clear();
            }
            log::warn!("stage: RuntimeAssets.extract failed: {error}");
        }
    }
}

/// Starts the app again in a new process (RuntimeAssets.relaunch). The workbench keeps
/// process-wide state (user data dir, GPUI globals, the extension host) that only a fresh
/// process can set up again.
#[cfg(target_os = "android")]
fn relaunch_process(app: &android_activity::AndroidApp) {
    use jni::objects::{JClass, JObject, JValue};
    let Ok(vm) = (unsafe { jni::JavaVM::from_raw(app.vm_as_ptr().cast()) }) else { return };
    let Ok(mut env) = vm.attach_current_thread() else { return };
    let activity = unsafe { JObject::from_raw(app.activity_as_ptr().cast()) };
    let result = env.with_local_frame(8, |env| -> jni::errors::Result<()> {
        let loader = env.call_method(&activity, "getClassLoader", "()Ljava/lang/ClassLoader;", &[])?.l()?;
        let name = env.new_string("com.artcraft.rscode.RuntimeAssets")?;
        let loaded = env.call_method(&loader, "loadClass", "(Ljava/lang/String;)Ljava/lang/Class;", &[(&name).into()])?.l()?;
        env.call_static_method(&JClass::from(loaded), "relaunch", "(Landroid/app/Activity;)V", &[JValue::Object(&activity)])?;
        Ok(())
    });
    if let Err(error) = result {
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
            // Info: Trace logs every JNI thread attach and font lookup, on every frame.
            .with_max_level(log::LevelFilter::Info)
            .with_tag("rscode-shim"),
    );
    log::info!("stage: android_main enter");
    // GameActivity calls android_main once per Activity. When Android recreates the Activity in
    // a process that already ran the workbench (the first Activity was destroyed without
    // finishing), the process-wide state is already set: start over in a fresh process.
    if ANDROID_MAIN_ENTERED.swap(true, std::sync::atomic::Ordering::SeqCst) {
        log::warn!("stage: android_main entered again in this process; relaunching");
        relaunch_process(&app);
        return;
    }
    // Unpacking the app files takes a minute after an install or update. The Activity's
    // lifecycle callbacks wait for this thread to answer each event, so the files are unpacked
    // on a worker thread while this one keeps answering (and drains input, so a touch during
    // the wait cannot time out into "app not responding"). The platform launches the
    // workbench at once when the window already exists (gpui_android run()).
    {
        let worker_app = app.clone();
        let worker = std::thread::spawn(move || {
            extract_app_root(&worker_app);
            extract_runtime_assets(&worker_app);
        });
        while !worker.is_finished() {
            app.poll_events(Some(std::time::Duration::from_millis(50)), |_| {});
            if let Ok(mut input) = app.input_events_iter() {
                while input.next(|_| android_activity::InputStatus::Unhandled) {}
            }
        }
        if worker.join().is_err() {
            log::error!("stage: preparing the app files panicked");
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
package = "com.artcraft.rscode"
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
name = "android.permission.MANAGE_EXTERNAL_STORAGE"

[[package.metadata.android.uses_permission]]
name = "android.permission.READ_EXTERNAL_STORAGE"
max_sdk_version = 32

[[package.metadata.android.uses_permission]]
name = "android.permission.WRITE_EXTERNAL_STORAGE"
max_sdk_version = 29

[package.metadata.android.application]
label = "RSCode"
theme = "@android:style/Theme.Material.NoActionBar"
icon = "@mipmap/ic_launcher"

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
python3 - "$ROOT/templates/android/__CLASS__.java" "$DEST/java/com/artcraft/rscode/RSCodeActivity.java" <<'PY'
from pathlib import Path
import sys
src = Path(sys.argv[1]).read_text()
text = (
    src.replace("__PACKAGE__", "com.artcraft.rscode")
    .replace("__CLASS__", "RSCodeActivity")
    .replace("__TAG__", "RSCodeActivity")
)
Path(sys.argv[2]).write_text(text)
print("RSCodeActivity.java: from the NativeActivity template")
PY

# The Termux broker (builder's, from the Coiman ports): forwards shim requests to
# Termux's RUN_COMMAND service. Wired into the activity like the tablet variant does.
cp -f "$ADAPTER/java/com/artcraft/rscode/TermuxBroker.java" "$DEST/java/com/artcraft/rscode/TermuxBroker.java"
cp -f "$ADAPTER/java/com/artcraft/rscode/TermuxSetup.java" "$DEST/java/com/artcraft/rscode/TermuxSetup.java"
python3 - "$DEST/java/com/artcraft/rscode/RSCodeActivity.java" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
t = p.read_text()
field_anchor = "    @Override\n    protected void onCreate(Bundle savedInstanceState) {"
if field_anchor not in t:
    raise SystemExit("RSCodeActivity.java template onCreate anchor gone")
if "private TermuxBroker termuxBroker;" not in t:
    t = t.replace(field_anchor,
        "    private TermuxBroker termuxBroker;\n\n" + field_anchor, 1)
init_anchor = "        super.onCreate(savedInstanceState);\n"
if init_anchor not in t:
    raise SystemExit("RSCodeActivity.java template super.onCreate anchor gone")
if "termuxBroker = new TermuxBroker(this);" not in t:
    t = t.replace(init_anchor,
        init_anchor + "        termuxBroker = new TermuxBroker(this);\n        termuxBroker.start();\n", 1)
resume_anchor = "    @Override\n    protected void onResume() {\n        super.onResume();\n"
if "termuxBroker.onActivityResumed();" not in t:
    if t.count(resume_anchor) != 1:
        raise SystemExit(f"RSCodeActivity onResume anchor gone (count={t.count(resume_anchor)})")
    t = t.replace(resume_anchor,
        resume_anchor + "        if (termuxBroker != null) termuxBroker.onActivityResumed();\n", 1)
p.write_text(t)
print("RSCodeActivity.java: TermuxBroker wired in (with resume re-check)")
PY

# Android WebView host: the Java class beside RSCodeActivity plus its attach/detach hooks.
cp -f "$ADAPTER/java/com/artcraft/rscode/GpuiWebView.java" "$DEST/java/com/artcraft/rscode/GpuiWebView.java"
# Extension host helpers: RuntimeAssets extracts exthost-assets/*.zip into files/resources/app;
# HttpBridge implements HTTP for the exthost request module over HttpURLConnection.
cp -f "$ADAPTER/java/com/artcraft/rscode/RuntimeAssets.java" "$DEST/java/com/artcraft/rscode/RuntimeAssets.java"
cp -f "$ADAPTER/java/com/artcraft/rscode/HttpBridge.java" "$DEST/java/com/artcraft/rscode/HttpBridge.java"
python3 - "$DEST/java/com/artcraft/rscode/RSCodeActivity.java" <<'PY'
from pathlib import Path
import sys

p = Path(sys.argv[1])
t = p.read_text()
create_anchor = "    protected void onCreate(Bundle savedInstanceState) {\n"
if "GpuiWebView.attach(this);" not in t:
    if t.count(create_anchor) != 1:
        raise SystemExit(f"RSCodeActivity onCreate anchor gone (count={t.count(create_anchor)})")
    t = t.replace(create_anchor, create_anchor + "        GpuiWebView.attach(this);\n", 1)
destroy_anchor = "    protected void onDestroy() {\n"
if "GpuiWebView.detach(this);" not in t:
    if t.count(destroy_anchor) != 1:
        raise SystemExit(f"RSCodeActivity onDestroy anchor gone (count={t.count(destroy_anchor)})")
    t = t.replace(destroy_anchor, destroy_anchor + "        GpuiWebView.detach(this);\n", 1)
# The broker's setup checklist and receivers belong to this Activity.
if "termuxBroker.stop();" not in t:
    t = t.replace(destroy_anchor, destroy_anchor + "        if (termuxBroker != null) termuxBroker.stop();\n", 1)
p.write_text(t)
print("RSCodeActivity.java: GpuiWebView attach/detach + Termux broker stop wired")
PY

# The soft keyboard covers the bottom of the window (the native surface does not resize under
# it), so the terminal and the editor's caret were hidden while typing. The activity reports the
# keyboard's height (imeInsetBottom); gpui_android polls it and lays the workbench out above it.
python3 - "$DEST/java/com/artcraft/rscode/RSCodeActivity.java" <<'PY'
from pathlib import Path
import sys

p = Path(sys.argv[1])
t = p.read_text()
if "public int imeInsetBottom()" not in t:
    anchor = "        installCaptionBarInsets();\n"
    if t.count(anchor) != 1:
        raise SystemExit(f"RSCodeActivity installCaptionBarInsets anchor gone (count={t.count(anchor)})")
    t = t.replace(anchor, anchor + "        watchKeyboardHeight();\n", 1)
    methods = '''
    /**
     * How much of the window the soft keyboard covers, in pixels (0 when it is hidden). Read by
     * the native loop every turn; window insets may only be read on the UI thread, so the layout
     * listener in {@link #watchKeyboardHeight} keeps this current.
     */
    public int imeInsetBottom() {
        return rscodeImeInset;
    }

    private volatile int rscodeImeInset = 0;
    private int rscodeLastImeInset = -1;

    /** The keyboard's inset; UI thread only. */
    private int computeImeInset(android.view.View decor) {
        try {
            if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.R) {
                android.view.WindowInsets insets = decor.getRootWindowInsets();
                return insets == null ? 0 : insets.getInsets(android.view.WindowInsets.Type.ime()).bottom;
            }
            // Android 9 and 10 have no IME inset type: the part of the window below the visible
            // frame, when it is more than a navigation bar could be, is the keyboard.
            android.graphics.Rect visible = new android.graphics.Rect();
            decor.getWindowVisibleDisplayFrame(visible);
            int covered = decor.getRootView().getHeight() - visible.bottom;
            return covered > decor.getRootView().getHeight() / 6 ? covered : 0;
        } catch (Throwable ignored) {
            return 0;
        }
    }

    /** Reports the keyboard's height whenever the layout changes (it opens or closes). */
    private void watchKeyboardHeight() {
        android.view.View decor = getWindow() == null ? null : getWindow().getDecorView();
        if (decor == null) return;
        decor.getViewTreeObserver().addOnGlobalLayoutListener(() -> {
            int height = computeImeInset(decor);
            rscodeImeInset = height;
            if (height == rscodeLastImeInset) return;
            rscodeLastImeInset = height;
            wakeNativeLoop();
        });
    }
'''
    head, brace, tail = t.rpartition("\n}")
    if not brace:
        raise SystemExit("RSCodeActivity has no closing brace")
    t = head + "\n" + methods + brace + tail
p.write_text(t)
print("RSCodeActivity.java: soft keyboard inset reported")
PY

# A physical keyboard is connected: no on-screen keyboard, as Android's own rule (unless the
# user turned on "Show on-screen keyboard while physical keyboard is active"). The template
# re-showed it on every window focus with an explicit request, which ignores the hardware
# keyboard, so it popped up after each app switch or dialog; gpui_android asks too.
python3 - "$DEST/java/com/artcraft/rscode/RSCodeActivity.java" <<'PY'
from pathlib import Path
import sys

p = Path(sys.argv[1])
t = p.read_text()
if "public boolean softKeyboardAllowed()" not in t:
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
    t = head + "\n" + method + brace + tail
p.write_text(t)
print("RSCodeActivity.java: no on-screen keyboard while a physical one is connected")
PY

# Back with nothing to close (gpui_android uses it as Escape first) moves RSCode to the
# background like other editors, instead of finishing the activity and ending the session.
python3 - "$DEST/java/com/artcraft/rscode/RSCodeActivity.java" <<'PY'
from pathlib import Path
import sys

p = Path(sys.argv[1])
t = p.read_text()
if "public void onBackPressed()" not in t:
    method = '''
    /** Back that nothing in the workbench took: keep RSCode running in the background. */
    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (!moveTaskToBack(true)) super.onBackPressed();
    }
'''
    head, brace, tail = t.rpartition("\n}")
    if not brace:
        raise SystemExit("RSCodeActivity has no closing brace")
    t = head + "\n" + method + brace + tail
p.write_text(t)
print("RSCodeActivity.java: Back moves the app to the background")
PY

# SAF host for RSCode: all-files-access gate in front of the generated pickers (opened folders
# and files resolve to real paths the workbench can read only with MANAGE_EXTERNAL_STORAGE),
# real-primary-path returns for open/save, folder picker starting at the storage root, and the
# Termux package visibility + RUN_COMMAND declarations its broker needs.
python3 - "$DEST/java/com/artcraft/rscode/RSCodeActivity.java" "$DEST/Cargo.toml" <<'PY'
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

java.write_text(t)
print("RSCodeActivity.java: SAF all-files gate + real-path returns")

# The packaged AndroidManifest.xml is rendered from this Cargo.toml's
# [package.metadata.android] (lib/android_project.py), so the Termux declarations go here:
# RUN_COMMAND permission (the broker requests it at start) and a <queries> package entry
# (without it PackageManager reports com.termux as not installed on Android 11+).
c = cargo_toml.read_text()
anchor = "\n[package.metadata.android.application]\n"
assert anchor in c, "DEST Cargo.toml application section gone"
if 'com.termux.permission.RUN_COMMAND' not in c:
    addition = '''
[[package.metadata.android.uses_permission]]
name = "com.termux.permission.RUN_COMMAND"

[[package.metadata.android.queries]]
package = "com.termux"
'''
    c = c.replace(anchor, addition + anchor, 1)
    cargo_toml.write_text(c)
print("DEST Cargo.toml: Termux RUN_COMMAND permission + queries package")
# The glibc resolver used for Linux extension binaries reads Android's active-network DNS.
if 'android.permission.ACCESS_NETWORK_STATE' not in c:
    assert anchor in c, "DEST Cargo.toml application section gone"
    c = c.replace(anchor, '\n[[package.metadata.android.uses_permission]]\nname = "android.permission.ACCESS_NETWORK_STATE"\n' + anchor, 1)
    cargo_toml.write_text(c)
print("DEST Cargo.toml: ACCESS_NETWORK_STATE permission for glibc resolver DNS config")
# Termux setup checklist (TermuxSetup.java): installs Termux from its GitHub release with the
# platform package installer, and reminds the user what to paste while they are in Termux
# (the notification permission is a runtime one only on Android 13 and later).
for permission in ("android.permission.REQUEST_INSTALL_PACKAGES", "android.permission.POST_NOTIFICATIONS"):
    if permission not in c:
        c = c.replace(anchor, f'\n[[package.metadata.android.uses_permission]]\nname = "{permission}"\n' + anchor, 1)
cargo_toml.write_text(c)
print("DEST Cargo.toml: package install + notification permissions for the Termux setup")
PY

python3 "$ROOT/lib/app_icons.py" --src "$SRC_ABS" --app "$APP" --dest "$DEST/res" || true

# Minimal VS Code app root inside the APK (extracted to filesDir/app on first launch
# by the Rust shim (extract_app_root), then VSCODE_SRC points there):
# product.json/package.json from the VS Code tree plus an empty extensions dir.
# The full VS Code tree (hundreds of MB of built-in extension JS) is desktop-only;
# the workbench core runs without built-in extensions.
mkdir -p "$DEST/assets/app/extensions"
python3 - "$SRC_ABS/upstream/product.json" "$SRC_ABS/port/product.json" "$DEST/assets/app/product.json" <<'PY'
import json, sys
from pathlib import Path
upstream = json.loads(Path(sys.argv[1]).read_text())
overlay = json.loads(Path(sys.argv[2]).read_text())
upstream.update(overlay)
Path(sys.argv[3]).write_text(json.dumps(upstream, indent=2) + "\n")
print("assets/app/product.json: upstream merged with RSCode overlay (bundled layout)")
PY
cp -f "$SRC_ABS/upstream/package.json" "$DEST/assets/app/package.json"
touch "$DEST/assets/app/extensions/placeholder.txt"
# The default color theme (Dark 2026) is contributed by the built-in theme-defaults
# extension; without it open_window fails theme load and the app exits at startup.
cp -a "$SRC_ABS/upstream/extensions/theme-defaults" "$DEST/assets/app/extensions/theme-defaults"
cp -a "$SRC_ABS/upstream/extensions/theme-seti" "$DEST/assets/app/extensions/theme-seti"
# Codicon SVGs and tree-sitter grammars live in node_modules in a full VS Code tree; the shallow
# clone has none. Without the codicon SVGs every workbench icon $(...) renders blank, and without
# the wasm grammars there is no syntax highlighting. Fetch the pinned npm tarballs (versions from
# upstream package.json) and ship them in the app root.
CODICONS_PKG="$SRC_ABS/.pkg-codicons"
if [ ! -d "$CODICONS_PKG/package/src/icons" ]; then
  rm -rf "$CODICONS_PKG"; mkdir -p "$CODICONS_PKG"
  CODICONS_TGZ="$SRC_ABS/.codicons-0.0.46-54.tgz"
  [ -f "$CODICONS_TGZ" ] || curl -fL --retry 3 -o "$CODICONS_TGZ" "https://registry.npmjs.org/@vscode/codicons/-/codicons-0.0.46-54.tgz"
  tar xzf "$CODICONS_TGZ" -C "$CODICONS_PKG" package/src/icons package/src/template/mapping.json
fi
mkdir -p "$DEST/assets/app/node_modules/@vscode/codicons/src"
cp -a "$CODICONS_PKG/package/src/icons" "$DEST/assets/app/node_modules/@vscode/codicons/src/icons"
cp -a "$CODICONS_PKG/package/src/template" "$DEST/assets/app/node_modules/@vscode/codicons/src/template"

TSWASM_PKG="$SRC_ABS/.pkg-tree-sitter-wasm"
if [ ! -d "$TSWASM_PKG/package/wasm" ]; then
  rm -rf "$TSWASM_PKG"; mkdir -p "$TSWASM_PKG"
  TSWASM_TGZ="$SRC_ABS/.tree-sitter-wasm-0.3.1.tgz"
  [ -f "$TSWASM_TGZ" ] || curl -fL --retry 3 -o "$TSWASM_TGZ" "https://registry.npmjs.org/@vscode/tree-sitter-wasm/-/tree-sitter-wasm-0.3.1.tgz"
  tar xzf "$TSWASM_TGZ" -C "$TSWASM_PKG" package/wasm
fi
mkdir -p "$DEST/assets/app/node_modules/@vscode/tree-sitter-wasm"
cp -a "$TSWASM_PKG/package/wasm" "$DEST/assets/app/node_modules/@vscode/tree-sitter-wasm/wasm"

# Built-in language extensions: the workbench registers languages (file-name guesses, brackets,
# comments) and TextMate grammars from extensions/*/package.json. Without them every file stays
# Plain Text. Ship the language-only built-ins whole (a few MB); the feature extensions
# (git, emmet, *-language-features with JS servers) stay out.
for ext in bat clojure coffeescript cpp csharp css dart diff docker dotenv fsharp go groovy handlebars hlsl html ini java javascript json julia latex less log lua make markdown-basics objective-c perl php powershell pug python r razor ruby rust scss shaderlab shellscript sql swift typescript-basics vb xml yaml; do
  cp -a "$SRC_ABS/upstream/extensions/$ext" "$DEST/assets/app/extensions/$ext"
done

# Tree-sitter highlight queries for the four TREESITTER_ALLOWED_SUPPORT languages, read from
# app_root/src/vs/editor/common/languages/highlights/<lang>.scm.
mkdir -p "$DEST/assets/app/src/vs/editor/common/languages/highlights"
cp -a "$SRC_ABS/upstream/src/vs/editor/common/languages/highlights/." "$DEST/assets/app/src/vs/editor/common/languages/highlights/"

# Webview host page: index.html, fake.html and service-worker.js, read at runtime
# from app_root/src/vs/workbench/contrib/webview/browser/pre.
WEBVIEW_PRE="$SRC_ABS/upstream/src/vs/workbench/contrib/webview/browser/pre"
if [[ -d "$WEBVIEW_PRE" ]]; then
  mkdir -p "$DEST/assets/app/src/vs/workbench/contrib/webview/browser/pre"
  cp -a "$WEBVIEW_PRE/." "$DEST/assets/app/src/vs/workbench/contrib/webview/browser/pre/"
else
  echo "WARNING: $WEBVIEW_PRE missing; webviews will show the host-page-not-found page" >&2
fi

# Directory manifest for the shim extractor (asset dir listings omit directory entries).
python3 - "$DEST/assets/app" <<'PY'
import os
from pathlib import Path
import sys
root = Path(sys.argv[1])
dirs = []
for dirpath, _dirnames, _filenames in os.walk(root):
    rel = Path(dirpath).relative_to(root).as_posix()
    if rel != ".":
        dirs.append(rel)
(root / "dirs.txt").write_text("\n".join(sorted(dirs)) + "\n")
print(f"assets/app/dirs.txt: {len(dirs)} directories")
PY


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
# (libnode.so is the real Node library staged below, so `node` gets no shim copy.)
for tool in rscode_termux_shell git rg python3 cargo rust-analyzer; do
    cp -f "$SHIM_DIR/librscode_termux_shim.so" "$SHIM_DIR/lib${tool}.so"
done

# --------------------------------------------------------------------------------------------------
# Extension host runtime: bundled Android Node (libnode_bin.so + libnode.so + libc++_shared.so
# from the pinned digidem/nodejs-mobile release), the exthost bundle built by bun, and the
# built-in extension JS (runtime/assets staged as zips, extracted on first launch by
# RuntimeAssets). Native libraries go in extra-jniLibs (exec-allowed, extracted by the
# platform because extra-jniLibs enables legacy packaging).
# --------------------------------------------------------------------------------------------------
NODE_CACHE="$ROOT/.cache/node-android"
NODE_VERSION=24.20.0-0
NODE_DIR="$NODE_CACHE/$NODE_VERSION"
if [[ ! -s "$NODE_DIR/libnode_bin.so" || ! -s "$NODE_DIR/libnode.so" || ! -s "$NODE_DIR/libc++_shared.so" ]]; then
    echo "Fetching the Android Node runtime (digidem/nodejs-mobile $NODE_VERSION)..."
    RSCODE_NODE_CACHE="$NODE_CACHE" bash "$ADAPTER/tools/fetch-node-android.sh" || {
        echo "ERROR: could not fetch the Android Node runtime" >&2; exit 1; }
fi
for lib in libnode.so libnode_bin.so libc++_shared.so; do
    cp -f "$NODE_DIR/$lib" "$SHIM_DIR/$lib"
done
chmod 0755 "$SHIM_DIR"/libnode.so "$SHIM_DIR"/libnode_bin.so "$SHIM_DIR"/libc++_shared.so

# The upstream VS Code checkout needs pnpm deps and compiled built-in extensions (tsc + media
# esbuild bundles). Prepared once; skipped when the compiled outputs already exist.
UP="$SRC_ABS/upstream"
if [[ ! -f "$UP/node_modules/.modules.yaml" || ! -f "$UP/extensions/git/out/main.js" \
      || ! -f "$UP/extensions/markdown-language-features/media/index.js" ]]; then
    echo "Preparing the VS Code upstream tree (pnpm install + built-in extension builds)..."
    export PATH="$HOME/.bun/bin:$PATH"
    RSCODE_PNPM="${RSCODE_PNPM:-pnpm}" RSCODE_VSCODE_SRC_DIR="$UP" \
        RSCODE_STAMP_DIR="$SRC_ABS/.rscode-upstream" \
        bash "$ADAPTER/tools/prepare-upstream.sh" || {
        echo "ERROR: prepare-upstream.sh failed (set GITHUB_TOKEN if pnpm hit rate limits)" >&2; exit 1; }
fi
EXTHOST_DIR="$SRC_ABS/out-exthost"
if [[ ! -f "$EXTHOST_DIR/bootstrap-exthost.js" ]]; then
    echo "Building the extension host bundle (bun port/tools/build-exthost)..."
    (cd "$SRC_ABS" && PATH="$HOME/.bun/bin:$PATH" VSCODE_SRC=upstream bun port/tools/build-exthost) || {
        echo "ERROR: bun port/tools/build-exthost failed" >&2; exit 1; }
fi

ASSET_CACHE="$SRC_ABS/.runtime-assets"
mkdir -p "$ASSET_CACHE" "$DEST/assets/exthost-assets"

# --------------------------------------------------------------------------------------------------
# Glibc runtime for Linux ARM64 binaries inside extensions. Android forbids exec from app
# data and ships no glibc; ship Termux's glibc in extra-jniLibs with its prefix rewritten to
# the app's own data dir (37 bytes: /data/user/0/com.artcraft.rscode/glib) so the Node
# preload shim (shims/android-linux-exec.cjs) can run an extension's installed glibc binary
# through the bundled loader. RuntimeAssets creates the symlinked library dir and resolver
# config. No extension binary is bundled.
# --------------------------------------------------------------------------------------------------
GLIBC_VERSION=2.44
# From the termux-glibc repository index (dists/glibc/stable/binary-aarch64/Packages).
GLIBC_SHA256=5392d254e84c436e96783bcb6ffffe429d6b24c7ad00490f23f06f66c4769fb6
GLIBC_DEB_CACHE="$ASSET_CACHE/glibc_${GLIBC_VERSION}_aarch64.deb"
if [[ ! -s "$GLIBC_DEB_CACHE" ]] || ! echo "$GLIBC_SHA256  $GLIBC_DEB_CACHE" | sha256sum -c --status; then
    echo "Fetching Termux glibc $GLIBC_VERSION runtime..."
    rm -rf "$ASSET_CACHE/glibc-android"
    curl -fL --retry 3 -o "$GLIBC_DEB_CACHE.part" \
        "https://packages-cf.termux.dev/apt/termux-glibc/pool/stable/g/glibc/glibc_${GLIBC_VERSION}_aarch64.deb" || {
        echo "ERROR: could not download Termux glibc" >&2; exit 1; }
    echo "$GLIBC_SHA256  $GLIBC_DEB_CACHE.part" | sha256sum -c --status || {
        rm -f "$GLIBC_DEB_CACHE.part"
        echo "ERROR: Termux glibc $GLIBC_VERSION does not match its pinned sha256" >&2; exit 1; }
    mv -f "$GLIBC_DEB_CACHE.part" "$GLIBC_DEB_CACHE"
fi
GLIBC_OUT="$ASSET_CACHE/glibc-android"
if [[ ! -s "$GLIBC_OUT/libglibc_c.so" || ! -s "$GLIBC_OUT/libglibc_ld.so" ]]; then
    rm -rf "$GLIBC_OUT"; mkdir -p "$GLIBC_OUT"
    python3 - "$GLIBC_DEB_CACHE" "$GLIBC_OUT" <<'PY'
import io, sys, tarfile
from pathlib import Path
deb, out = Path(sys.argv[1]), Path(sys.argv[2])
data = deb.read_bytes()
# Debian ar archive: find the data.tar.* member's bytes.
pos = 8
payload = None
while pos + 60 <= len(data):
    name = data[pos:pos + 16].decode("ascii", "replace").rstrip()
    size = int(data[pos + 48:pos + 58].decode("ascii").strip() or "0")
    start = pos + 60
    if name.startswith("data.tar"):
        payload = data[start:start + size]
        break
    pos = start + size + (size & 1)
if payload is None:
    raise SystemExit("no data.tar in glibc deb")
mode = "r:xz" if payload[:6] == b"\xfd7zXZ\x00" else "r:gz"
wanted = {
    "libc.so.6": "libglibc_c.so",
    "libm.so.6": "libglibc_m.so",
    "libpthread.so.0": "libglibc_pthread.so",
    "libdl.so.2": "libglibc_dl.so",
    "librt.so.1": "libglibc_rt.so",
    "libresolv.so.2": "libglibc_resolv.so",
    "libnss_dns.so.2": "libglibc_nss_dns.so",
    "libnss_files.so.2": "libglibc_nss_files.so",
    "ld-linux-aarch64.so.1": "libglibc_ld.so",
}
old = b"/data/data/com.termux/files/usr/glibc"
new = b"/data/user/0/com.artcraft.rscode/glib"
assert len(old) == len(new) == 37, (len(old), len(new))
found = 0
with tarfile.open(fileobj=io.BytesIO(payload), mode=mode) as archive:
    for member in archive.getmembers():
        base = member.name.rsplit("/", 1)[-1]
        if base in wanted and member.isfile():
            source = archive.extractfile(member)
            if source is not None:
                (out / wanted[base]).write_bytes(source.read().replace(old, new))
                found += 1
if found != len(wanted):
    raise SystemExit(f"expected {len(wanted)} glibc libraries, extracted {found}")
print(f"glibc libraries staged: {found}")
PY
fi
for lib in "$GLIBC_OUT"/*.so; do
    ln -f "$lib" "$SHIM_DIR/$(basename "$lib")" 2>/dev/null || cp -f "$lib" "$SHIM_DIR/$(basename "$lib")"
done
chmod 0755 "$SHIM_DIR"/libglibc_*.so

# --------------------------------------------------------------------------------------------------
# Bundled proot for Linux containers ("android.linuxEnvironment": "container"). The built-in
# android-environment extension downloads a distribution's root filesystem into app-private
# storage; the Termux shim runs terminals and tools in it through this proot, without Termux.
# Android only lets an app execute files from its native library directory, so proot, its
# loader and its two libraries ship there as lib*.so. Termux builds them for its own prefix:
# elf_relink.py renames the libtalloc dependency and sets the library search path to $ORIGIN
# (proot's own directory). The loader is static; proot is told where it is (PROOT_LOADER).
# --------------------------------------------------------------------------------------------------
PROOT_OUT="$ASSET_CACHE/proot-android"
# The stamp names the pinned packages and the patcher, so a change to either restages.
PROOT_STAMP="proot 5.1.107.105, libtalloc 2.5.0, libandroid-shmem 0.7, relink $(sha256sum "$ADAPTER/tools/elf_relink.py" | cut -c1-16)"
if [[ "$(cat "$PROOT_OUT/.stamp" 2>/dev/null)" != "$PROOT_STAMP" ]]; then
    echo "Fetching Termux proot..."
    rm -rf "$PROOT_OUT"; mkdir -p "$PROOT_OUT"
    python3 - "$PROOT_OUT" "$ADAPTER/tools/elf_relink.py" <<'PY'
import hashlib, io, subprocess, sys, tarfile, urllib.request
from pathlib import Path
out, relink = Path(sys.argv[1]), sys.argv[2]
REPO = "https://packages.termux.dev/apt/termux-main/"
PACKAGES = [  # (pool path, sha256 from the repository's Packages index, {member: staged name})
    ("pool/main/p/proot/proot_5.1.107.105_aarch64.deb",
     "da329490a50b9708d3be17357013cb3cd1c20b84c1849b51d437cb19ea2b1439",
     {"bin/proot": "libproot.so", "libexec/proot/loader": "libproot_loader.so"}),
    ("pool/main/libt/libtalloc/libtalloc_2.5.0_aarch64.deb",
     "556591f43bb773ad8777e1a29522640866a55f95dab71914418b94a8c58ad5a7",
     {"lib/libtalloc.so.2.5.0": "libtalloc.so"}),
    ("pool/main/liba/libandroid-shmem/libandroid-shmem_0.7_aarch64.deb",
     "0da3a24d558b93c92bcf8d611e0826a99ff96e396b148e6cdf33b47c47c57ff6",
     {"lib/libandroid-shmem.so": "libandroid-shmem.so"}),
]
PREFIX = "./data/data/com.termux/files/usr/"

def data_tar(deb):
    pos = 8
    while pos + 60 <= len(deb):
        name = deb[pos:pos + 16].decode("ascii", "replace").rstrip()
        size = int(deb[pos + 48:pos + 58].decode("ascii").strip() or "0")
        if name.startswith("data.tar"):
            return deb[pos + 60:pos + 60 + size]
        pos += 60 + size + (size & 1)
    raise SystemExit("no data.tar in deb")

for pool, sha256, wanted in PACKAGES:
    with urllib.request.urlopen(REPO + pool, timeout=120) as response:
        deb = response.read()
    digest = hashlib.sha256(deb).hexdigest()
    if digest != sha256:
        raise SystemExit(f"{pool}: sha256 {digest} does not match the pinned {sha256}")
    payload = data_tar(deb)
    mode = "r:xz" if payload[:6] == b"\xfd7zXZ\x00" else "r:gz"
    with tarfile.open(fileobj=io.BytesIO(payload), mode=mode) as archive:
        for member, staged in wanted.items():
            source = archive.extractfile(PREFIX + member)
            if source is None:
                raise SystemExit(f"{pool}: {member} missing")
            (out / staged).write_bytes(source.read())
def relinked(path, *args):
    report = subprocess.run([sys.executable, relink, str(path), *args], check=True,
                            capture_output=True, text=True).stdout
    print(report, end="")
    return report

# The bundled names must be what the patched binaries ask for, or proot fails on the device.
report = relinked(out / "libproot.so", "--needed", "libtalloc.so.2=libtalloc.so", "--runpath", "$ORIGIN")
for line in ("NEEDED libtalloc.so\n", "NEEDED libandroid-shmem.so\n", "RUNPATH $ORIGIN\n"):
    if line not in report:
        raise SystemExit(f"libproot.so relink: expected {line.strip()!r}, got:\n{report}")
for lib in ("libtalloc.so", "libandroid-shmem.so"):
    if "RUNPATH $ORIGIN\n" not in relinked(out / lib, "--runpath", "$ORIGIN"):
        raise SystemExit(f"{lib} relink: RUNPATH not set")
print("proot staged")
PY
    printf '%s' "$PROOT_STAMP" > "$PROOT_OUT/.stamp"
fi
for lib in libproot.so libproot_loader.so libtalloc.so libandroid-shmem.so; do
    cp -f "$PROOT_OUT/$lib" "$SHIM_DIR/$lib"
    chmod 0755 "$SHIM_DIR/$lib"
done

# --------------------------------------------------------------------------------------------------
# Built-in tools: git, ripgrep and fastfetch work with no Linux environment at all, and git and
# search never go through Termux or proot (faster, and app paths need no translation). Static
# builds from pinned release assets, checked against pinned sha256:
#   git 2.56.1      baulk/git-minimal musl-static aarch64 (GPL-2.0; build tooling MIT)
#   ripgrep 16.0.0  BurntSushi/ripgrep aarch64-unknown-linux-musl (MIT or Unlicense)
#   fastfetch 2.72  fastfetch-cli/fastfetch android-aarch64 (MIT; needs only system libraries)
# Executables go to the APK lib dir as libtool_*.so (the only place an app may exec from);
# files/bin/<tool> still points at the shim, which launches them with their paths set.
# git: its compiled-in shell "/bin/sh" (hooks, aliases, editors) does not exist on Android; it is
# rewritten to "sh", which git looks up on PATH (/system/bin/sh). Helper scripts get the Android
# shebang. Data (templates, CA bundle, sourced shell libraries) ships as git.zip with links.txt:
# RuntimeAssets extracts it to files/git and links each helper in libexec/git-core to the lib dir.
# --------------------------------------------------------------------------------------------------
TOOLS_OUT="$ASSET_CACHE/tools-android"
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
cp -f "$TOOLS_OUT/git.zip" "$DEST/assets/exthost-assets/git.zip"
# PTY helper for extensions that use node-pty directly (the integrated terminal has its own pty):
# the node-pty shim finds libptyrun.so beside libnode_bin.so.
"$CC" -static -Os -s -Wall -Wextra -o "$SHIM_DIR/libptyrun.so" "$ADAPTER/tools/ptyrun/ptyrun.c"

# The zips are cached between builds; each is rebuilt when a stamp of its inputs changes
# (an interrupted zip is never mistaken for a finished one: it is written beside and moved).
EXTHOST_STAMP="exthost $(git -C "$SRC_ABS" rev-parse HEAD 2>/dev/null || echo unknown) $(stat -c %Y "$EXTHOST_DIR/bootstrap-exthost.js" 2>/dev/null || echo 0)"
if [[ ! -f "$ASSET_CACHE/out-exthost.zip" || "$(cat "$ASSET_CACHE/out-exthost.stamp" 2>/dev/null)" != "$EXTHOST_STAMP" ]]; then
    echo "Staging extension host bundle zip..."
    rm -f "$ASSET_CACHE/out-exthost.zip" "$ASSET_CACHE/out-exthost.zip.part"
    (cd "$EXTHOST_DIR" && zip -qr "$ASSET_CACHE/out-exthost.zip.part" . -x 'node_modules' 'node_modules/*') || {
        echo "ERROR: could not zip out-exthost" >&2; exit 1; }
    mv -f "$ASSET_CACHE/out-exthost.zip.part" "$ASSET_CACHE/out-exthost.zip"
    printf '%s' "$EXTHOST_STAMP" > "$ASSET_CACHE/out-exthost.stamp"
fi
# The built-in extensions depend on the VS Code checkout and on the extension builds,
# including the webview media bundles (markdown preview's media/index.js and the like).
EXTENSIONS_STAMP="extensions $(git -C "$UP" rev-parse HEAD 2>/dev/null || echo unknown) $(sha256sum "$ADAPTER/tools/prepare-upstream.sh" | cut -c1-16) media:$(
    for marker in markdown-language-features/media/index.js markdown-math/notebook-out/katex.min.css \
        mermaid-markdown-features/webview-out/markdown-preview.js notebook-renderers/renderer-out/index.js \
        pdf-preview/preview-out/index.js simple-browser/media/index.js; do
        [[ -s "$UP/extensions/$marker" ]] && printf 1 || printf 0
    done)"
if [[ ! -f "$ASSET_CACHE/extensions.zip" || "$(cat "$ASSET_CACHE/extensions.stamp" 2>/dev/null)" != "$EXTENSIONS_STAMP" ]]; then
    echo "Staging built-in extensions zip..."
    rm -f "$ASSET_CACHE/extensions.zip" "$ASSET_CACHE/extensions.zip.part"
    (cd "$UP/extensions" && zip -qr "$ASSET_CACHE/extensions.zip.part" .) || {
        echo "ERROR: could not zip extensions" >&2; exit 1; }
    mv -f "$ASSET_CACHE/extensions.zip.part" "$ASSET_CACHE/extensions.zip"
    printf '%s' "$EXTENSIONS_STAMP" > "$ASSET_CACHE/extensions.stamp"
fi
# Shims replace desktop native addons that have no Android build. They are baked into
# node_modules.zip at the package entry points so extraction installs a working tree at once.
shims_json="$(python3 - "$ADAPTER/shims" "$UP" <<'PY'
import hashlib, sys
from pathlib import Path
h = hashlib.sha256()
for f in sorted(Path(sys.argv[1]).rglob("*.js")):
    # Only the addon shims are baked into node_modules.zip; the exec preload is staged
    # separately, so editing it must not force a full node_modules re-zip.
    if f.name == "android-linux-exec.cjs":
        continue
    h.update(f.relative_to(sys.argv[1]).as_posix().encode()); h.update(f.read_bytes())
# The dependency tree itself: an upstream update that changes it re-zips node_modules.
for name in ("pnpm-lock.yaml", "package.json"):
    lock = Path(sys.argv[2]) / name
    h.update(name.encode()); h.update(lock.read_bytes() if lock.is_file() else b"")
print(h.hexdigest())
PY
)"
shims_stamp="$ASSET_CACHE/node_modules.shims"
if [[ ! -f "$ASSET_CACHE/node_modules.zip" || ! -f "$shims_stamp" || "$(cat "$shims_stamp" 2>/dev/null)" != "$shims_json" ]]; then
    echo "Staging node_modules zip with Android shims..."
    rm -f "$ASSET_CACHE/node_modules.zip"
    (cd "$UP/node_modules" && zip -qr "$ASSET_CACHE/node_modules.zip" . \
        -x '[@]vscode/spdlog/index.js' \
           '[@]vscode/native-watchdog/index.js' \
           'node-pty/lib/index.js' \
           '[@]parcel/watcher/index.js' \
           'keytar/index.js' \
           'native-keymap/index.js' \
           '[@]vscode/policy-watcher/index.js' \
           '[@]vscode/sqlite3/index.js') || {
        echo "ERROR: could not zip node_modules" >&2; exit 1; }
    shim_tmp="$(mktemp -d)"
    mkdir -p "$shim_tmp/@vscode/spdlog" "$shim_tmp/@vscode/native-watchdog" \
        "$shim_tmp/node-pty/lib" "$shim_tmp/@parcel/watcher" "$shim_tmp/keytar" \
        "$shim_tmp/native-keymap" "$shim_tmp/@vscode/policy-watcher" "$shim_tmp/@vscode/sqlite3"
    cp -f "$ADAPTER/shims/spdlog-shim.js" "$shim_tmp/@vscode/spdlog/index.js"
    cp -f "$ADAPTER/shims/native-watchdog.js" "$shim_tmp/@vscode/native-watchdog/index.js"
    cp -f "$ADAPTER/shims/node-pty.js" "$shim_tmp/node-pty/lib/index.js"
    cp -f "$ADAPTER/shims/parcel-watcher.js" "$shim_tmp/@parcel/watcher/index.js"
    cp -f "$ADAPTER/shims/keytar.js" "$shim_tmp/keytar/index.js"
    cp -f "$ADAPTER/shims/native-keymap.js" "$shim_tmp/native-keymap/index.js"
    cp -f "$ADAPTER/shims/policy-watcher.js" "$shim_tmp/@vscode/policy-watcher/index.js"
    cp -f "$ADAPTER/shims/sqlite3.js" "$shim_tmp/@vscode/sqlite3/index.js"
    (cd "$shim_tmp" && zip -qr "$ASSET_CACHE/node_modules.zip" .) || {
        rm -rf "$shim_tmp"; echo "ERROR: could not add shims to node_modules.zip" >&2; exit 1; }
    rm -rf "$shim_tmp"
    printf '%s' "$shims_json" > "$shims_stamp"
fi
for zip in out-exthost.zip node_modules.zip extensions.zip; do
    # Hardlink when the cache and destination share a filesystem: the zips are read-only
    # assets and copying ~1 GB per build on a slow mount is needless.
    ln -f "$ASSET_CACHE/$zip" "$DEST/assets/exthost-assets/$zip" 2>/dev/null \
        || cp -f "$ASSET_CACHE/$zip" "$DEST/assets/exthost-assets/$zip"
done
# Small JS shims for desktop native addons without Android builds. RuntimeAssets copies
# these over the package entry points on every launch, so existing extractions are fixed
# without re-expanding node_modules.zip.
SHIM_ASSET_DIR="$DEST/assets/exthost-assets/shims"
rm -rf "$SHIM_ASSET_DIR"
mkdir -p "$SHIM_ASSET_DIR/@vscode/spdlog" "$SHIM_ASSET_DIR/@vscode/native-watchdog" \
    "$SHIM_ASSET_DIR/node-pty/lib" "$SHIM_ASSET_DIR/@parcel/watcher" \
    "$SHIM_ASSET_DIR/keytar" "$SHIM_ASSET_DIR/native-keymap" \
    "$SHIM_ASSET_DIR/@vscode/policy-watcher" "$SHIM_ASSET_DIR/@vscode/sqlite3"
cp -f "$ADAPTER/shims/spdlog-shim.js" "$SHIM_ASSET_DIR/@vscode/spdlog/index.js"
cp -f "$ADAPTER/shims/native-watchdog.js" "$SHIM_ASSET_DIR/@vscode/native-watchdog/index.js"
cp -f "$ADAPTER/shims/node-pty.js" "$SHIM_ASSET_DIR/node-pty/lib/index.js"
cp -f "$ADAPTER/shims/parcel-watcher.js" "$SHIM_ASSET_DIR/@parcel/watcher/index.js"
cp -f "$ADAPTER/shims/keytar.js" "$SHIM_ASSET_DIR/keytar/index.js"
cp -f "$ADAPTER/shims/native-keymap.js" "$SHIM_ASSET_DIR/native-keymap/index.js"
cp -f "$ADAPTER/shims/policy-watcher.js" "$SHIM_ASSET_DIR/@vscode/policy-watcher/index.js"
cp -f "$ADAPTER/shims/sqlite3.js" "$SHIM_ASSET_DIR/@vscode/sqlite3/index.js"
cp -f "$ADAPTER/shims/android-linux-exec.cjs" "$SHIM_ASSET_DIR/android-linux-exec.cjs"
# Built-in android-environment extension: the Termux-or-container setting, the first-run
# choice and the container manager (download, verify, unpack into files/containers).
# RuntimeAssets copies it into resources/app/extensions/ on every launch, beside the
# extensions from extensions.zip, so the zip is not rebuilt when it changes.
mkdir -p "$SHIM_ASSET_DIR/extensions/android-environment"
cp -f "$ADAPTER/extensions/android-environment/package.json" \
    "$ADAPTER/extensions/android-environment/extension.js" \
    "$ADAPTER/extensions/android-environment/containers.js" \
    "$SHIM_ASSET_DIR/extensions/android-environment/"
chmod 0755 "$SHIM_DIR"/*.so

printf 'Generated by artcraft-android-builder; custom adapter sourced from adapters/rscode.\n' \
    > "$DEST/.artcraft-android-builder-generated"

echo "Installed $TITLE adapter in $DEST"

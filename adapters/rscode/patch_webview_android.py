#!/usr/bin/env python3
"""Wire RSCode's real Android WebView host into the app crate.

The app crate's webview.rs gets its Android module arm (Native/ClipView/place/supported),
the bridge script is injected into the local host page by webview/android.rs, and
`edit_command` uses the host page's `execCommand` channel as on Windows/Chromium.
The app crate gains a target-Android jni dependency for the JNI entry points the Java
RSCodeWebView class calls.
"""
from pathlib import Path
import sys

root = Path(sys.argv[1])
webview = root / "native/crates/app/src/webview.rs"
cargo = root / "native/crates/app/Cargo.toml"
text = webview.read_text()


def replace_once(path, old, new, marker, *, already_ok=None, text_override=None):
    t = text_override if text_override is not None else path.read_text()
    if marker in t or (already_ok is not None and already_ok in t):
        print(f"{path.name}: already patched ({marker})")
        return t
    count = t.count(old)
    if count != 1:
        raise SystemExit(f"anchor gone in {path}: {old[:80]!r} (count={count})")
    t = t.replace(old, new, 1)
    path.write_text(t)
    print(f"{path.name}: patched ({marker})")
    return t


text = replace_once(
    webview,
    '''#[cfg(target_os = "windows")]
mod windows;
#[cfg(target_os = "windows")]
use windows::Native;
#[cfg(target_os = "windows")]
pub use windows::{ClipView, Retained, View, place, supported};''',
    '''#[cfg(target_os = "windows")]
mod windows;
#[cfg(target_os = "windows")]
use windows::Native;
#[cfg(target_os = "windows")]
pub use windows::{ClipView, Retained, View, place, supported};
#[cfg(target_os = "android")]
mod android;
#[cfg(target_os = "android")]
use android::Native;
#[cfg(target_os = "android")]
pub use android::{ClipView, Retained, View, place, supported};''',
    '#[cfg(target_os = "android")]\nmod android;',
)

text = replace_once(
    webview,
    '''        self.native.take_keyboard();
        #[cfg(target_os = "windows")]
        self.send("execCommand", json!(command));
        #[cfg(not(target_os = "windows"))]
        self.native.edit_command(command);''',
    '''        self.native.take_keyboard();
        #[cfg(any(target_os = "windows", target_os = "android"))]
        self.send("execCommand", json!(command));
        #[cfg(not(any(target_os = "windows", target_os = "android")))]
        self.native.edit_command(command);''',
    'any(target_os = "windows", target_os = "android")',
)

text = replace_once(
    webview,
    '#[cfg(any(target_os = "windows", test))]\nfn https_url_parts(',
    '#[cfg(any(target_os = "windows", target_os = "android", test))]\nfn https_url_parts(',
    'target_os = "android", test))]\nfn https_url_parts',
)

notebook = root / "native/crates/app/src/workbench/notebook_editor.rs"
replace_once(
    notebook,
    '        let Some((tab, notebook)) = active.filter(|_| crate::webview::supported()) else { return };',
    '        // Android overlays live in their own windows and cannot pass touches through cell holes.\n'
    '        let Some((tab, notebook)) = active.filter(|_| crate::webview::supported() && !cfg!(target_os = "android")) else { return };',
    '!cfg!(target_os = "android")',
)

cargo_text = cargo.read_text()
if 'jni = "0.21"' not in cargo_text:
    anchor = "[target.'cfg(target_os = \"macos\")'.dependencies]"
    if anchor not in cargo_text:
        raise SystemExit("app Cargo.toml macos target deps anchor gone")
    cargo_text = cargo_text.replace(
        anchor,
        "[target.'cfg(target_os = \"android\")'.dependencies]\njni = \"0.21\"\n\n" + anchor,
        1,
    )
    cargo.write_text(cargo_text)
    print("app Cargo.toml: Android jni dependency added")
else:
    print("app Cargo.toml: Android jni dependency already present")

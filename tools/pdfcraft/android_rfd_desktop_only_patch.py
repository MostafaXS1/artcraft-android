#!/usr/bin/env python3
"""Keep rfd's desktop-only native error dialog out of the Android build."""
from pathlib import Path
import sys
import tomllib

root = Path(sys.argv[1])
manifest = root / "apps/pdfcraft/Cargo.toml"
main = root / "apps/pdfcraft/src/main.rs"
if not manifest.is_file() or not main.is_file():
    raise SystemExit("PDFCraft app manifest/main source layout changed; refusing patch")

toml = manifest.read_text()
old = 'rfd = { workspace = true }'
new = """[target.'cfg(not(target_os = "android"))'.dependencies]
# rfd 0.17.2 has desktop and WASM backends only; Android uses the existing SAF bridge.
rfd = { workspace = true }
"""
if toml.count(old) == 1:
    toml = toml.replace(old, new, 1)
elif new not in toml:
    raise SystemExit("expected single unconditional rfd workspace dependency")
tomllib.loads(toml)

source = main.read_text()
old_block = '''    if refusal_dialog(build_flavor::COMPILED, desktop_session, cfg!(target_os = "macos")) {
        if let Err(err) = initialize_nightly_process_identity() {
            let _ = std::io::Write::write_fmt(&mut std::io::stderr(), format_args!("PdfCraft launch profile: {err}\\n"));
            return;
        }
        let _ = rfd::MessageDialog::new()
            .set_title("PdfCraft Nightly")
            .set_description(error)
            .set_level(rfd::MessageLevel::Error)
            .set_buttons(rfd::MessageButtons::Ok)
            .show();
    }'''
new_block = '''    #[cfg(not(target_os = "android"))]
    if refusal_dialog(build_flavor::COMPILED, desktop_session, cfg!(target_os = "macos")) {
        if let Err(err) = initialize_nightly_process_identity() {
            let _ = std::io::Write::write_fmt(&mut std::io::stderr(), format_args!("PdfCraft launch profile: {err}\\n"));
            return;
        }
        let _ = rfd::MessageDialog::new()
            .set_title("PdfCraft Nightly")
            .set_description(error)
            .set_level(rfd::MessageLevel::Error)
            .set_buttons(rfd::MessageButtons::Ok)
            .show();
    }'''
if source.count(old_block) == 1:
    source = source.replace(old_block, new_block, 1)
elif new_block not in source:
    raise SystemExit("native error dialog block changed; review required")

manifest.write_text(toml)
main.write_text(source)
print("PASS: rfd is desktop-only; Android keeps SAF and logs launch-profile errors")

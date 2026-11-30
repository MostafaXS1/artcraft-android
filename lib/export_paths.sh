#!/usr/bin/env bash
# Default export locations — the XDG user folders on Android.
#
# Desktop apps resolve their Pictures/Movies/Documents folders through the XDG user
# directories. Android has no such variables, so an app that falls back to its own
# sandbox (or to Download) exports where the user cannot find the file. Point the
# variables at the shared media folders instead; apps that honour them (the `dirs`
# crate, `directories`, or a hand-rolled lookup) then export to Pictures, Movies,
# Documents or Music, and an app that ignores them is unaffected.
#
# The edit is guarded and idempotent, and runs on the staged Android shell, so it
# covers both the generated launchers and the per-app adapters.
#
# Usage: export_paths.sh <android-dir>
set -euo pipefail

ANDROID_DIR="${1:?android dir}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

python3 - "$ROOT" "$ANDROID_DIR" <<'PY'
from pathlib import Path
import sys

root, android_dir = Path(sys.argv[1]), Path(sys.argv[2])
shell = android_dir / "src" / "lib.rs"
if not shell.is_file():
    sys.exit(0)

text = shell.read_text()
if "XDG_PICTURES_DIR" in text:
    print("  Default export folders already set.")
    sys.exit(0)

anchor = 'std::env::set_var("XDG_CACHE_HOME"'
if anchor not in text:
    print("  No XDG cache setup found; skipping the default export folders.")
    sys.exit(0)

block = (
    '        // Android\'s shared media folders, so an app that honours the XDG user\n'
    '        // directories exports to Pictures/Movies/Documents/Music instead of its\n'
    '        // own sandbox (where the user cannot find the file).\n'
    '        for (var, dir) in [\n'
    '            ("XDG_PICTURES_DIR", "/storage/emulated/0/Pictures"),\n'
    '            ("XDG_VIDEOS_DIR", "/storage/emulated/0/Movies"),\n'
    '            ("XDG_MUSIC_DIR", "/storage/emulated/0/Music"),\n'
    '            ("XDG_DOCUMENTS_DIR", "/storage/emulated/0/Documents"),\n'
    '            ("XDG_DOWNLOAD_DIR", "/storage/emulated/0/Download"),\n'
    '        ] {\n'
    '            if std::path::Path::new(dir).is_dir() {\n'
    '                std::env::set_var(var, dir);\n'
    '            }\n'
    '        }\n'
)

lines = text.splitlines(keepends=True)
for i, line in enumerate(lines):
    if anchor in line:
        lines.insert(i + 1, block)
        shell.write_text("".join(lines))
        print("  Set the default export folders (Pictures/Movies/Documents/Music).")
        break
PY
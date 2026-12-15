#!/usr/bin/env python3
"""Stage RSCode's Android app root inside APK assets.

Android's asset system stores regular files only: it neither preserves symlinks
(pnpm's node_modules layout is symlink-heavy) nor asset directory entries, and
aapt2 drops every path component that starts with a dot (which would lose the
whole node_modules/.pnpm store).  This copies the staged app tree as regular
files under assets/app/data/ with hidden leading dots percent-encoded, and
writes manifests the Rust shim replays on first launch:

  * assets/app/manifest/files.txt     "<asset path>\\t<app path>\\t<octal mode>"
  * assets/app/manifest/symlinks.txt  "<app path>\\t<symlink target>"
  * assets/app/manifest/bundle-id.txt content hash of everything staged

Usage: stage_app.py <staged-app-dir> <assets-app-dir>
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sys
from pathlib import Path


def encode_component(component: str) -> str:
    # Percent-encode '%' everywhere so decoding is unambiguous, and encode a
    # leading dot or underscore: aapt2 drops hidden components (leading dot)
    # and skips directories whose name starts with '_' (e.g. _iconCloud).
    encoded = component.replace("%", "%25")
    if encoded.startswith("."):
        encoded = "%2E" + encoded[1:]
    elif encoded.startswith("_"):
        encoded = "%5F" + encoded[1:]
    return encoded


def encode_rel(path: str) -> str:
    return "/".join(encode_component(part) for part in path.split("/"))


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    src = Path(sys.argv[1])
    dst = Path(sys.argv[2])
    if not src.is_dir():
        print(f"error: staged app root not found: {src}", file=sys.stderr)
        return 1

    if dst.exists():
        shutil.rmtree(dst)
    data_dir = dst / "data"
    manifest_dir = dst / "manifest"
    data_dir.mkdir(parents=True)
    manifest_dir.mkdir(parents=True)

    digest = hashlib.sha256()
    files: list[tuple[str, str, int]] = []
    links: list[tuple[str, str]] = []
    total_bytes = 0

    for dirpath, dirnames, filenames in os.walk(src, followlinks=False):
        dirnames.sort()
        filenames.sort()
        rel_dir = Path(dirpath).relative_to(src)
        # Do not descend into symlinked directories; record them as symlinks.
        real_dirs = []
        for name in dirnames:
            full = Path(dirpath) / name
            rel = (rel_dir / name).as_posix()
            if full.is_symlink():
                target = os.readlink(full)
                links.append((rel, target))
            else:
                real_dirs.append(name)
        dirnames[:] = real_dirs

        for name in filenames:
            full = Path(dirpath) / name
            rel = (rel_dir / name).as_posix()
            if full.is_symlink():
                links.append((rel, os.readlink(full)))
                continue
            try:
                st = full.stat()
            except OSError:
                continue
            if not os.path.isfile(full):
                continue
            if "\t" in rel or "\n" in rel:
                raise SystemExit(f"error: unsupported character in staged path {rel!r}")
            asset_rel = encode_rel(rel)
            mode = 0o755 if (st.st_mode & 0o111 or rel.endswith(".sh")) else 0o644
            out = data_dir / asset_rel
            out.parent.mkdir(parents=True, exist_ok=True)
            digest.update(b"F")
            digest.update(rel.encode("utf-8"))
            digest.update(b"\0")
            with full.open("rb") as fin, out.open("wb") as fout:
                while True:
                    chunk = fin.read(1024 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
                    fout.write(chunk)
            os.chmod(out, mode)
            files.append((asset_rel, rel, mode))
            total_bytes += st.st_size

    for rel, target in links:
        if "\t" in rel or "\n" in rel or "\t" in target or "\n" in target:
            raise SystemExit(f"error: unsupported character in staged symlink {rel!r} -> {target!r}")
        digest.update(b"L")
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(target.encode("utf-8"))
        digest.update(b"\0")

    files.sort()
    links.sort()
    (manifest_dir / "files.txt").write_text(
        "".join(f"{asset_rel}\t{rel}\t{mode:o}\n" for asset_rel, rel, mode in files),
        encoding="utf-8",
    )
    (manifest_dir / "symlinks.txt").write_text(
        "".join(f"{rel}\t{target}\n" for rel, target in links),
        encoding="utf-8",
    )
    bundle_id = digest.hexdigest()
    (manifest_dir / "bundle-id.txt").write_text(bundle_id + "\n", encoding="utf-8")

    print(
        f"assets/app staged: {len(files)} files ({total_bytes / 1048576:.1f} MiB), "
        f"{len(links)} symlinks, bundle {bundle_id[:16]}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

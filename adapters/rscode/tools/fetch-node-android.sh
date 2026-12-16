#!/usr/bin/env bash
# Fetch the Android Node.js runtime used by RSCode's extension host and
# build the small launcher executable that runs it.
#
# Source (pinned): digidem/nodejs-mobile release v24.20.0-0 (Node.js
# 24.20.0), full Android zip. It ships a self-contained aarch64
# libnode.so (only libc/libm/libdl/liblog/libc++_shared.so are needed)
# plus the node headers. This script verifies the zip against the
# SHA256 published for that GitHub release asset, extracts only
# bin/arm64-v8a/libnode.so and include/node/, then compiles a tiny
# PIE launcher (main() -> node::Start()) against libnode.so with the
# NDK clang++. The launcher is staged as libnode_bin.so; its RUNPATH
# is $ORIGIN so the Android linker finds libnode.so beside it.
# libc++_shared.so is taken from the pinned NDK ($NDK_VERSION) and
# refreshed whenever the cached copy differs: an old copy from another
# NDK or another Node build misses C++ symbols libnode.so needs.
#
# Nothing downloaded is executed or evaluated: the zip is only read
# (python3 zipfile, names checked), checksummed, and linked against.
# All state stays under .cache/node-android/ (gitignored).
#
# Manual drop-in (no download): put files under
# .cache/node-android/manual/ and run with --manual:
#   libnode.so          (required, aarch64)
#   libnode_bin.so      (optional if include/ is present to compile it)
#   libc++_shared.so    (optional if an NDK sysroot is locatable)
#   include/node/node.h (optional, only needed to compile the launcher)
#
# See docs/EXTENSION-HOST.md for the full design and alternatives.
set -euo pipefail
shopt -s nullglob

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"

# Pinned release. To bump: update these three values, the matching
# constants in docs/EXTENSION-HOST.md and tests/test_node_runtime.py,
# then re-verify the SHA256 against the GitHub release asset digest.
NODE_MOBILE_VERSION="${RSCODE_NODE_VERSION:-24.20.0-0}"
NODE_ZIP_NAME="nodejs-mobile-android-${NODE_MOBILE_VERSION}.zip"
NODE_ZIP_URL="${RSCODE_NODE_ZIP_URL:-https://github.com/digidem/nodejs-mobile/releases/download/v${NODE_MOBILE_VERSION}/${NODE_ZIP_NAME}}"
NODE_ZIP_SHA256="${RSCODE_NODE_ZIP_SHA256:-f5ffbaf4f2679fa9180b0758c637c2f8fc8828300f95129badf213a028fb37bb}"
NODE_API="${RSCODE_NODE_API:-26}"
# libc++_shared.so must come from the same NDK generation the launcher is
# linked with; other copies (an older NDK's, or one bundled with another
# Node build) miss C++ symbols libnode.so needs at runtime.
NDK_VERSION="${RSCODE_NDK_VERSION:-27.2.12479018}"

CACHE_DIR="${RSCODE_NODE_CACHE:-$ROOT/.cache/node-android}"
VERSION_DIR="$CACHE_DIR/$NODE_MOBILE_VERSION"
MANUAL_DIR="$CACHE_DIR/manual"

FORCE="false"
MANUAL="false"
NO_LAUNCHER="false"
DRY_RUN="false"
TMP_EXTRACT=""

say() { printf '%s\n' "$*"; }
fail() { echo "ERROR: $*" >&2; exit 1; }

cleanup() {
    if [[ -n "${TMP_EXTRACT:-}" && -d "$TMP_EXTRACT" ]]; then
        rm -rf -- "$TMP_EXTRACT"
    fi
}
trap cleanup EXIT

usage() {
    cat <<USAGE
Usage: bash tools/fetch-node-android.sh [options]

Download (or stage from a manual drop-in) the pinned Android Node.js
runtime into .cache/node-android/<version>/ and build libnode_bin.so.

Options:
  --manual        Do not download; use the manual drop-in directory
                  $CACHE_DIR/manual/ (libnode.so, optionally a prebuilt
                  libnode_bin.so and libc++_shared.so)
  --no-launcher   Download/extract only; do not compile libnode_bin.so
  --force         Re-download and rebuild even if the cache looks done
  --dry-run       Print the URL, checksum and paths; create nothing
  -h, --help      Show this help

Environment:
  RSCODE_NODE_CACHE     Cache dir (default: <repo>/.cache/node-android)
  RSCODE_NODE_VERSION   Mobile build version (default: $NODE_MOBILE_VERSION)
  RSCODE_NODE_API       Android API for the launcher (default: 26)
  RSCODE_NDK_VERSION    NDK for libc++_shared.so (default: $NDK_VERSION)
  RSCODE_NODE_CXX       NDK clang++ to compile the launcher with
  ANDROID_NDK_HOME, ANDROID_HOME, ANDROID_SDK_ROOT
                        Searched for the NDK clang++ and libc++_shared.so
USAGE
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        -h|--help) usage; exit 0 ;;
        --manual) MANUAL="true" ;;
        --no-launcher) NO_LAUNCHER="true" ;;
        --force) FORCE="true" ;;
        --dry-run) DRY_RUN="true" ;;
        *) echo "ERROR: unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done

if [[ ! "$NODE_API" =~ ^[0-9]+$ ]] || (( NODE_API < 21 || NODE_API > 35 )); then
    fail "RSCODE_NODE_API must be a number from 21 to 35 (got: $NODE_API)"
fi
if [[ ! "$NODE_ZIP_SHA256" =~ ^[0-9a-f]{64}$ ]]; then
    fail "the pinned SHA256 is not 64 lowercase hex characters: $NODE_ZIP_SHA256"
fi

sha256_of() {
    local file="$1"
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$file" | awk '{print $1}'
    elif command -v python3 >/dev/null 2>&1; then
        python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$file"
    else
        fail "need sha256sum or python3 to verify the download"
    fi
}

# Every plausible NDK root, in the order a copy is taken from: the pinned
# version under any SDK first, so libc++_shared.so is reproducible even when
# ANDROID_NDK_HOME names a newer NDK (the usual state after an SDK update);
# then an explicitly set ANDROID_NDK_HOME/ROOT; then every other NDK.
ndk_roots() {
    local explicit=() pinned=() rest=() others=() d d2
    [[ -n "${ANDROID_NDK_HOME:-}" ]] && explicit+=("$ANDROID_NDK_HOME")
    [[ -n "${ANDROID_NDK_ROOT:-}" ]] && explicit+=("$ANDROID_NDK_ROOT")
    for d in "${ANDROID_HOME:-}" "${ANDROID_SDK_ROOT:-}" "$HOME/Android/Sdk" "$HOME/Android/sdk" /opt/android-sdk "$ROOT/android-sdk"; do
        [[ -n "$d" ]] || continue
        for d2 in "$d"/ndk/*; do
            [[ -d "$d2" ]] && rest+=("$d2")
        done
    done
    for d in "$HOME"/Android/Sdk/ndk/* /opt/android-sdk/ndk/*; do
        [[ -d "$d" ]] && rest+=("$d")
    done
    for d in "${rest[@]+"${rest[@]}"}"; do
        case "$d" in
            */"$NDK_VERSION") pinned+=("$d") ;;
            *) others+=("$d") ;;
        esac
    done
    printf '%s\n' "${pinned[@]+"${pinned[@]}"}" "${explicit[@]+"${explicit[@]}"}" "${others[@]+"${others[@]}"}" \
        | awk 'NF && !seen[$0]++'
}

find_clangxx() {
    if [[ -n "${RSCODE_NODE_CXX:-}" ]]; then
        [[ -x "$RSCODE_NODE_CXX" ]] || fail "RSCODE_NODE_CXX is not executable: $RSCODE_NODE_CXX"
        printf '%s' "$RSCODE_NODE_CXX"
        return 0
    fi
    local root prebuilt cxx
    while IFS= read -r root; do
        [[ -n "$root" ]] || continue
        for prebuilt in "$root"/toolchains/llvm/prebuilt/*; do
            cxx="$prebuilt/bin/aarch64-linux-android${NODE_API}-clang++"
            # Skip Windows-host NDKs mounted under /mnt/: their
            # wrappers may run via WSL interop, but the Windows
            # clang++ cannot open /mnt/... source paths. A Linux-host
            # NDK (prebuilt/linux-x86_64) is required in WSL.
            case "$prebuilt" in
                /mnt/*) continue ;;
            esac
            if [[ -x "$cxx" ]] && "$cxx" --version >/dev/null 2>&1; then
                printf '%s' "$cxx"
                return 0
            fi
        done
    done < <(ndk_roots)
    return 1
}

# libcxx_defines_streams <libc++_shared.so> [prebuilt-dir]
# True when the file exports the standard C++ stream symbols. A copy from
# a much older or foreign NDK can load fine yet lack them (the exthost then
# dies on the first std::ostringstream). Non-ELF files and hosts without a
# symbol tool are accepted: the NDK version stamp is the other guard.
libcxx_defines_streams() {
    local file="$1" prebuilt="${2:-}" tool output=""
    [[ -f "$file" ]] || return 1
    [[ "$(head -c 4 -- "$file" 2>/dev/null)" == $'\x7fELF' ]] || return 0
    for tool in ${prebuilt:+"$prebuilt/bin/llvm-nm"} nm llvm-nm readelf; do
        command -v "$tool" >/dev/null 2>&1 || continue
        case "$(basename -- "$tool")" in
            readelf) output="$("$tool" -sW "$file" 2>/dev/null || true)" ;;
            *) output="$("$tool" -D --defined-only "$file" 2>/dev/null || "$tool" -D "$file" 2>/dev/null || true)" ;;
        esac
        [[ -n "$output" ]] || continue
        grep -q 'basic_ostringstream' <<<"$output"
        return
    done
    return 0
}

find_libcxx_shared() {
    local root prebuilt candidate
    while IFS= read -r root; do
        [[ -n "$root" ]] || continue
        for prebuilt in "$root"/toolchains/llvm/prebuilt/*; do
            candidate="$prebuilt/sysroot/usr/lib/aarch64-linux-android/libc++_shared.so"
            [[ -f "$candidate" ]] || continue
            if libcxx_defines_streams "$candidate" "$prebuilt"; then
                printf '%s' "$candidate"
                return 0
            fi
            echo "WARNING: ignoring $candidate: no C++ stream symbols (not a usable libc++_shared.so)" >&2
        done
    done < <(ndk_roots)
    return 1
}

# compile_launcher <include-dir> <lib-dir> <output>
# include-dir holds node/node.h; lib-dir holds libnode.so.
compile_launcher() {
    local include_dir="$1" lib_dir="$2" out="$3"
    local cxx
    cxx="$(find_clangxx)" \
        || fail "no executable aarch64-linux-android${NODE_API}-clang++ found. Install a Linux-host NDK in WSL (prebuilt/linux-x86_64), set RSCODE_NODE_CXX, or drop a prebuilt libnode_bin.so into $MANUAL_DIR/ and run with --manual."
    local src_dir="$VERSION_DIR/src"
    mkdir -p "$src_dir"
    cat > "$src_dir/launcher.cpp" <<'EOF'
// RSCode Android: turns libnode.so into a standalone node executable.
// node::Start runs the normal Node.js main loop on this thread, so the
// extension host stays a child process exactly as on desktop, where
// RSCode launches `node out-exthost/bootstrap-exthost.js`.
#include <node/node.h>
int main(int argc, char* argv[]) {
    return node::Start(argc, argv);
}
EOF
    say "  compiling the launcher with $cxx"
    # -Wl,-rpath,$ORIGIN: find libnode.so beside libnode_bin.so in the
    # APK lib dir. max-page-size=16384: 16 KB LOAD alignment, matching
    # libnode.so, for 16 KB-page devices (harmless on 4 KB devices).
    if ! "$cxx" -std=c++20 -O2 -fPIE -pie \
            -I"$include_dir" -I"$include_dir/node" \
            "$src_dir/launcher.cpp" \
            -L"$lib_dir" \
            '-Wl,-rpath,$ORIGIN' -Wl,-z,max-page-size=16384 \
            -lnode -o "$out.tmp"; then
        rm -f -- "$out.tmp"
        fail "launcher compile failed (see output above)."
    fi
    mv -f -- "$out.tmp" "$out"
    chmod +x "$out"
}

stage_libcxx() {
    local dest="$VERSION_DIR/libc++_shared.so"
    # An explicit manual drop-in always wins over a cached copy: the
    # owner put that exact file there on purpose.
    if [[ "$MANUAL" == "true" && -f "$MANUAL_DIR/libc++_shared.so" ]]; then
        if [[ ! -f "$dest" ]] || ! cmp -s -- "$MANUAL_DIR/libc++_shared.so" "$dest"; then
            cp -f -- "$MANUAL_DIR/libc++_shared.so" "$dest"
        fi
        printf '%s\n' "manual:$MANUAL_DIR/libc++_shared.so" > "$VERSION_DIR/libc++_shared.source"
        return 0
    fi
    # No blind early return on an existing copy: a stale libc++_shared.so
    # from another NDK (or another Node build) is exactly what breaks the
    # runtime later. Compare and replace.
    local found=""
    found="$(find_libcxx_shared || true)"
    [[ -n "$found" ]] \
        || fail "libc++_shared.so not found. Install NDK $NDK_VERSION (sdkmanager \"ndk;$NDK_VERSION\"), set ANDROID_NDK_HOME, or copy the aarch64 one into $MANUAL_DIR/ and run with --manual."
    case "$found" in
        */"$NDK_VERSION"/*) ;;
        *) say "  WARNING: libc++_shared.so comes from an NDK other than $NDK_VERSION: $found"
           say "           Install the pinned NDK (sdkmanager \"ndk;$NDK_VERSION\") if the runtime fails to load C++ symbols." ;;
    esac
    if [[ -f "$dest" ]] && cmp -s -- "$found" "$dest"; then
        say "  libc++_shared.so already matches $found"
    else
        [[ -f "$dest" ]] && say "  replacing existing libc++_shared.so with $found"
        cp -f -- "$found" "$dest"
    fi
    printf '%s\n' "$found" > "$VERSION_DIR/libc++_shared.source"
}

finish() {
    [[ -s "$VERSION_DIR/libnode.so" ]] || fail "libnode.so missing or empty in $VERSION_DIR"
    [[ -s "$VERSION_DIR/libc++_shared.so" ]] || fail "libc++_shared.so missing or empty in $VERSION_DIR (NDK $NDK_VERSION)"
    if [[ "$NO_LAUNCHER" != "true" && ! -f "$VERSION_DIR/libnode_bin.so" ]]; then
        fail "libnode_bin.so missing in $VERSION_DIR (build it with a clang++ as above, or drop a prebuilt one into $MANUAL_DIR/)"
    fi
    printf '%s  %s\n' "$NODE_ZIP_SHA256" "$NODE_ZIP_NAME" > "$VERSION_DIR/SHA256SUMS.txt"
    say "Node runtime ready in $VERSION_DIR:"
    local f
    for f in libnode.so libnode_bin.so libc++_shared.so; do
        if [[ -f "$VERSION_DIR/$f" ]]; then
            say "  $VERSION_DIR/$f ($(stat -c %s "$VERSION_DIR/$f") bytes)"
        fi
    done
    say "Next: bash tools/stage-runtime.sh"
}

if [[ "$DRY_RUN" == "true" ]]; then
    say "DRY RUN: nothing will be downloaded or created."
    if [[ "$MANUAL" == "true" ]]; then
        say "  manual drop-in dir: $MANUAL_DIR"
        say "  required:           $MANUAL_DIR/libnode.so"
        say "  optional prebuilt:  $MANUAL_DIR/libnode_bin.so, $MANUAL_DIR/libc++_shared.so"
    else
        say "  url:      $NODE_ZIP_URL"
        say "  sha256:   $NODE_ZIP_SHA256"
        say "  zip:      $CACHE_DIR/downloads/$NODE_ZIP_NAME"
        say "  version:  $VERSION_DIR (API $NODE_API launcher)"
        say "  libc++:   NDK $NDK_VERSION (RSCODE_NDK_VERSION) libc++_shared.so"
        say "  compile:  aarch64-linux-android${NODE_API}-clang++ -std=c++20 -fPIE -pie -Wl,-rpath,\$ORIGIN -Wl,-z,max-page-size=16384 -lnode -> libnode_bin.so"
    fi
    exit 0
fi

mkdir -p "$VERSION_DIR"

if [[ "$MANUAL" == "true" ]]; then
    say "manual drop-in: $MANUAL_DIR"
    [[ -s "$MANUAL_DIR/libnode.so" ]] \
        || fail "manual drop-in needs $MANUAL_DIR/libnode.so (aarch64 libnode.so). See docs/EXTENSION-HOST.md."
    cp -f -- "$MANUAL_DIR/libnode.so" "$VERSION_DIR/libnode.so"
    if [[ -f "$MANUAL_DIR/libnode_bin.so" ]]; then
        cp -f -- "$MANUAL_DIR/libnode_bin.so" "$VERSION_DIR/libnode_bin.so"
        chmod +x "$VERSION_DIR/libnode_bin.so"
    elif [[ "$NO_LAUNCHER" != "true" ]]; then
        [[ -f "$MANUAL_DIR/include/node/node.h" ]] \
            || fail "$MANUAL_DIR has no libnode_bin.so and no include/node/node.h to compile one from. Provide one of them; see docs/EXTENSION-HOST.md."
        mkdir -p "$VERSION_DIR/include"
        cp -r -- "$MANUAL_DIR/include/." "$VERSION_DIR/include/"
        compile_launcher "$VERSION_DIR/include" "$VERSION_DIR" "$VERSION_DIR/libnode_bin.so"
    fi
    stage_libcxx
    finish
    exit 0
fi

# --- download path -----------------------------------------------------------
command -v curl >/dev/null 2>&1 || fail "curl is required to download the Node runtime."
ZIP_PATH="$CACHE_DIR/downloads/$NODE_ZIP_NAME"
mkdir -p "$CACHE_DIR/downloads"

need_download="true"
if [[ -f "$ZIP_PATH" && "$FORCE" != "true" ]]; then
    if [[ "$(sha256_of "$ZIP_PATH")" == "$NODE_ZIP_SHA256" ]]; then
        say "cached zip already matches the pinned SHA256: $ZIP_PATH"
        need_download="false"
    else
        say "cached zip does not match the pinned SHA256; downloading again."
    fi
fi

if [[ "$need_download" == "true" ]]; then
    say "downloading $NODE_ZIP_URL"
    curl -fsSL --retry 3 -o "$ZIP_PATH.tmp" "$NODE_ZIP_URL" \
        || fail "download failed: $NODE_ZIP_URL"
    mv -f -- "$ZIP_PATH.tmp" "$ZIP_PATH"
fi

actual="$(sha256_of "$ZIP_PATH")"
[[ "$actual" == "$NODE_ZIP_SHA256" ]] \
    || fail "SHA256 mismatch for $NODE_ZIP_NAME: got $actual, pinned $NODE_ZIP_SHA256. Refusing to use it."
say "SHA256 verified: $actual"

TMP_EXTRACT="$(mktemp -d "${TMPDIR:-/tmp}/rscode-node.XXXXXX")"
say "extracting libnode.so and headers (nothing is executed)..."
python3 - "$ZIP_PATH" "$TMP_EXTRACT" <<'PY'
import sys, zipfile
from pathlib import Path

zip_path, dest = sys.argv[1], Path(sys.argv[2])
keep_file = "bin/arm64-v8a/libnode.so"
keep_prefix = "include/node/"
with zipfile.ZipFile(zip_path) as z:
    for name in z.namelist():
        if name != keep_file and not name.startswith(keep_prefix):
            continue
        # Reject absolute names and path traversal outright.
        parts = Path(name).parts
        if Path(name).is_absolute() or ".." in parts:
            sys.exit(f"unsafe zip entry: {name}")
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if name.endswith("/"):
            continue
        target.write_bytes(z.read(name))
PY
EXTRACT_LIB="bin/arm64-v8a/libnode.so"
[[ -s "$TMP_EXTRACT/$EXTRACT_LIB" ]] || fail "libnode.so not found in the zip at $EXTRACT_LIB"

cp -f -- "$TMP_EXTRACT/$EXTRACT_LIB" "$VERSION_DIR/libnode.so"
mkdir -p "$VERSION_DIR/include"
cp -r -- "$TMP_EXTRACT/include/." "$VERSION_DIR/include/"

if [[ "$NO_LAUNCHER" != "true" && ( "$FORCE" == "true" || ! -f "$VERSION_DIR/libnode_bin.so" ) ]]; then
    mkdir -p "$VERSION_DIR/lib"
    cp -f -- "$TMP_EXTRACT/$EXTRACT_LIB" "$VERSION_DIR/lib/libnode.so"
    compile_launcher "$VERSION_DIR/include" "$VERSION_DIR/lib" "$VERSION_DIR/libnode_bin.so"
    rm -rf -- "$VERSION_DIR/lib"
fi

stage_libcxx
finish

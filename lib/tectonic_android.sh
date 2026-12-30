#!/usr/bin/env bash
# Fetch and cache the official static musl Tectonic binary for Android (arm64-v8a / x86_64).
#
# rustyteX shells out to xelatex/xdvipdfmx to compile LaTeX documents. Android has neither,
# and full TeX Live is hundreds of MB to several GB. Tectonic embeds XeTeX, xdvipdfmx, and
# BibTeX in a single statically linked binary and fetches only the LaTeX packages a document
# actually uses into XDG_CACHE_HOME/Tectonic.
#
# Installed into extra-jniLibs/<abi>/librustytex_tectonic.so (the ".so" suffix ensures
# Gradle keeps it under lib/<abi>/ and useLegacyPackaging extracts it executable).
#
# Usage: bash lib/tectonic_android.sh [install-dir] [install-name]
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
ABI="${TECTONIC_ANDROID_ABI:-arm64-v8a}"
INSTALL_DIR="${1:-}"
INSTALL_NAME="${2:-librustytex_tectonic.so}"
TECTONIC_VERSION="0.17.0"

case "$ABI" in
    arm64-v8a)
        TARGET_TRIPLE="aarch64-unknown-linux-musl"
        EXPECTED_SHA256="b10954a95404f3ab2328d2fa59a5ebab8e657f893fab096f98be8db7c0c979b8"
        ;;
    x86_64)
        TARGET_TRIPLE="x86_64-unknown-linux-musl"
        EXPECTED_SHA256="8533d07f9ccbd7a65824b9e0459041bca34af1eb33daba48f59215593753a3b7"
        ;;
    *)
        echo "ERROR: unsupported Android ABI for Tectonic: $ABI" >&2
        exit 1
        ;;
esac

CACHE_DIR="${TECTONIC_ANDROID_CACHE:-$ROOT/.cache/tectonic-android-$TECTONIC_VERSION-$ABI}"
BIN_PATH="$CACHE_DIR/tectonic"

if [[ ! -x "$BIN_PATH" ]]; then
    mkdir -p "$CACHE_DIR"
    TMP_DIR="$(mktemp -d)"
    trap 'rm -rf "$TMP_DIR"' EXIT
    ARCHIVE="$TMP_DIR/tectonic.tar.gz"
    URL="https://github.com/tectonic-typesetting/tectonic/releases/download/tectonic%40${TECTONIC_VERSION}/tectonic-${TECTONIC_VERSION}-${TARGET_TRIPLE}.tar.gz"
    echo "Downloading Tectonic ${TECTONIC_VERSION} (${TARGET_TRIPLE})..."
    curl -fsSL --retry 5 --retry-delay 3 --retry-all-errors -o "$ARCHIVE" "$URL"
    echo "${EXPECTED_SHA256}  ${ARCHIVE}" | sha256sum -c - || {
        echo "ERROR: SHA-256 mismatch for $URL" >&2
        exit 1
    }
    tar xzf "$ARCHIVE" -C "$TMP_DIR"
    test -f "$TMP_DIR/tectonic" || {
        echo "ERROR: tectonic binary missing from archive" >&2
        exit 1
    }
    mv -f "$TMP_DIR/tectonic" "$BIN_PATH"
    chmod 755 "$BIN_PATH"
fi

if [[ -n "$INSTALL_DIR" ]]; then
    mkdir -p "$INSTALL_DIR"
    cp -f "$BIN_PATH" "$INSTALL_DIR/$INSTALL_NAME"
    chmod 755 "$INSTALL_DIR/$INSTALL_NAME"
    echo "Installed Tectonic ${TECTONIC_VERSION} ($ABI) as $INSTALL_DIR/$INSTALL_NAME"
fi

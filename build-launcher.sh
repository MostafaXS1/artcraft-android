#!/usr/bin/env bash
# Build Android-Anything Launcher's Android APK and output to output/Android-Anything-launcher.apk
#
# Usage:
#   ./build-launcher.sh              # release APK
#   PROFILE=debug ./build-launcher.sh  # debug APK (faster, unoptimized)
#   RELEASE_BUILD=3 ./build-launcher.sh  # 3rd Android release of this version

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LAUNCHER_DIR="$SCRIPT_DIR/launcher"
OUT_DIR="$SCRIPT_DIR/output"
OUT_APK="$OUT_DIR/Android-Anything-launcher.apk"

export ANDROID_HOME="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$SCRIPT_DIR/android-sdk}}"
export RELEASE_BUILD="${RELEASE_BUILD:-0}"

cd "$LAUNCHER_DIR"
PROFILE="${PROFILE:-release}"
case "$PROFILE" in
    debug|dev)
        ./gradlew --no-daemon assembleDebug
        BUILD_DIR="$LAUNCHER_DIR/app/build/outputs/apk/debug"
        ;;
    release|*)
        ./gradlew --no-daemon assembleRelease
        BUILD_DIR="$LAUNCHER_DIR/app/build/outputs/apk/release"
        ;;
esac

BUILT_APK="$(find "$BUILD_DIR" -maxdepth 1 -type f -name '*.apk' | head -n 1)"
if [[ -z "$BUILT_APK" || ! -f "$BUILT_APK" ]]; then
    echo "error: built APK not found under $BUILD_DIR" >&2
    exit 1
fi

mkdir -p "$OUT_DIR"
cp "$BUILT_APK" "$OUT_APK"

echo "✓ APK ready: $OUT_APK"
sha256sum "$OUT_APK"

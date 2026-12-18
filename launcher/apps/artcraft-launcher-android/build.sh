#!/usr/bin/env bash
# Build ArtCraft Launcher's Android APK (arm64-v8a): the Rust library with cargo-ndk, then the APK
# with Gradle. Needs ANDROID_HOME (SDK with platform 35 and build-tools), ANDROID_NDK_HOME (r27+),
# JDK 17, `rustup target add aarch64-linux-android` and `cargo install cargo-ndk`.
#
#   apps/artcraft-launcher-android/build.sh            # release APK
#   PROFILE=dev apps/artcraft-launcher-android/build.sh  # unoptimised library, faster to build
#   RELEASE_BUILD=3 apps/artcraft-launcher-android/build.sh  # the 3rd Android release of this version
#
# The APK lands in target/android/artcraft-launcher-<version>[-<build>]-<abi|universal>.apk. A release of it
# is tagged android-v<version>[-<build>] with the APK attached: installed copies offer to update
# to it (android/app/src/main/java/.../Updater.java).

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
PROFILE="${PROFILE:-release}"
API="${ANDROID_API:-24}"

: "${ANDROID_HOME:?set ANDROID_HOME to the Android SDK}"
: "${ANDROID_NDK_HOME:?set ANDROID_NDK_HOME to the Android NDK (r27 or newer)}"
command -v cargo-ndk >/dev/null || { echo "error: cargo-ndk not found (cargo install cargo-ndk)" >&2; exit 1; }

FEATURE_ARGS=()
if [[ -n "${FEATURES:-}" ]]; then
    FEATURE_ARGS=(--features "${FEATURES}")
fi

# `cargo build` has no `--dev`: the dev profile is the default, only release needs a flag.
PROFILE_ARGS=()
if [[ "$PROFILE" == "release" ]]; then
    PROFILE_ARGS=(--release)
fi

# Read workspace version from root Cargo.toml
VERSION=$(grep '^version' "$ROOT/Cargo.toml" | head -1 | sed -E 's/.*"([^"]+)".*/\1/')
RELEASE_BUILD="${RELEASE_BUILD:-0}"
if [[ "$RELEASE_BUILD" -gt 0 ]]; then
    APK_VERSION="${VERSION}-${RELEASE_BUILD}"
    TAG="android-v${VERSION}-${RELEASE_BUILD}"
else
    APK_VERSION="${VERSION}"
    TAG="android-v${VERSION}"
fi

ABIS_RAW="${ARTCRAFT_ABIS:-arm64-v8a}"
ABIS="${ABIS_RAW//,/ }"
echo "Building ArtCraft Launcher ${APK_VERSION} (${PROFILE}) for ${ABIS}"

# ---- 1. Build the Rust library with cargo-ndk -------------------------------

cd "$HERE"

# Keep src/catalog.rs in sync with the single-file app catalog before compiling.
if [[ -f "$HERE/app-catalog.json" ]]; then
    "$HERE/generate-catalog.sh"
    "$HERE/generate-about.sh"
fi

rm -rf "$HERE/android/app/src/main/jniLibs"
for abi in $ABIS; do
    case "$abi" in
        arm64-v8a) rust_target="aarch64-linux-android" ;;
        x86_64) rust_target="x86_64-linux-android" ;;
        *) echo "error: unsupported Android ABI: $abi" >&2; exit 1 ;;
    esac
    export BINDGEN_EXTRA_CLANG_ARGS="--target=${rust_target}${API}"
    echo "Building ArtCraft Launcher for $abi ($rust_target)"
    cargo ndk -t "$abi" -o "$HERE/android/app/src/main/jniLibs" \
        --platform "$API" --manifest-path "$HERE/Cargo.toml" build ${FEATURE_ARGS[@]} ${PROFILE_ARGS[@]}

    lib="$HERE/android/app/src/main/jniLibs/$abi/libartcraft_launcher_android.so"
    if [[ ! -f "$lib" ]]; then
        echo "error: Rust library not found at $lib" >&2
        exit 1
    fi
    if [[ "$PROFILE" == "release" ]]; then
        "$ANDROID_NDK_HOME/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-strip" "$lib" || true
    fi
done

# ---- 2. Build the APK with Gradle ------------------------------------------

cd "$HERE/android"

# Connect builder's signing keystore if available and not explicitly overridden
BUILDER_KEYSTORE="$(cd "$ROOT/.." && pwd)/keys/artcraft-builder.jks"
if [[ -z "${ARTCRAFT_KEYSTORE:-}" && -f "$BUILDER_KEYSTORE" ]]; then
    export ARTCRAFT_KEYSTORE="$BUILDER_KEYSTORE"
    export ARTCRAFT_KEY_ALIAS="artcraftbuilder"
fi
# The builder keystore's password is kept beside it (lib/signing.sh). Use it whenever that keystore
# is the one in use and no password was given in any variable Gradle reads (app/build.gradle):
# CI sets ARTCRAFT_KEYSTORE itself, and on a fork without signing secrets the password variables
# are empty, so Gradle fell back to "android".
if [[ -z "${ARTCRAFT_KEYSTORE_PASSWORD:-}${ARTCRAFT_KEY_PASSWORD:-}${RELEASE_KEYSTORE_PASSWORD:-}${RELEASE_KEY_PASSWORD:-}" \
    && -f "$ROOT/../keys/.keystore-password" \
    && -f "${ARTCRAFT_KEYSTORE:-}" && -f "$BUILDER_KEYSTORE" \
    && "${ARTCRAFT_KEYSTORE:-}" -ef "$BUILDER_KEYSTORE" ]]; then
    ARTCRAFT_KEYSTORE_PASSWORD="$(tr -d '\r\n' <"$ROOT/../keys/.keystore-password")"
    export ARTCRAFT_KEYSTORE_PASSWORD
    export ARTCRAFT_KEY_PASSWORD="$ARTCRAFT_KEYSTORE_PASSWORD"
fi

# Set the version for Gradle
export APP_VERSION="${VERSION}"
export RELEASE_BUILD="${RELEASE_BUILD}"

# Transient plugin-repository/network failures (Maven Central 429s, plugin portal
# hiccups) fail the whole Gradle build on the first attempt; retry like lib/packaging.sh.
gradle_attempt=1
while :; do
    if ./gradlew assembleRelease --no-daemon --stacktrace; then
        break
    fi
    if [[ $gradle_attempt -ge 5 ]]; then
        echo "error: Gradle assembleRelease failed after $gradle_attempt attempts" >&2
        exit 1
    fi
    echo "Gradle assembleRelease failed (attempt $gradle_attempt/5); retrying in 30s..." >&2
    sleep 30
    gradle_attempt=$((gradle_attempt + 1))
done

# ---- 3. Copy APK to target/android -----------------------------------------

OUT_DIR="$ROOT/target/android"
mkdir -p "$OUT_DIR"

APK_SOURCE="$HERE/android/app/build/outputs/apk/release/app-release.apk"
if [[ "$ABIS" == "arm64-v8a" ]]; then
    APK_ABI_SUFFIX="arm64-v8a"
else
    APK_ABI_SUFFIX="universal"
fi
APK_DEST="$OUT_DIR/artcraft-launcher-${APK_VERSION}-${APK_ABI_SUFFIX}.apk"

cp "$APK_SOURCE" "$APK_DEST"
echo "APK ready: $APK_DEST"

# Print SHA256
sha256sum "$APK_DEST"
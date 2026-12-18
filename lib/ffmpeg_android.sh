#!/usr/bin/env bash
# Build a self-contained ffmpeg for Android (arm64), for the apps that shell out to it.
#
# AniCraft's video export runs an ffmpeg program (the `ANICRAFT_FFMPEG` environment
# variable, else `ffmpeg` from the PATH). Android has neither, so without a bundled ffmpeg
# the export cannot work at all.
#
# The build is shared and cached: the result lands in `build/ffmpeg-android` and every app
# that bundles it reuses it, so the (slow) cross-compile is paid once for the whole suite.
#
# Usage: bash lib/ffmpeg_android.sh [install-dir] [install-name]
#   With an install dir, the built program is copied there under `install-name`.
#
# The encoders are the ones AniCraft asks for:
#   .mp4 -> libx264 (H.264) + aac
#   .webm -> libvpx-vp9 (VP9) + libopus
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
# The cache lives on the workspace filesystem, not on `build/` (a removable drive that cannot
# set file permissions, which the libraries' `make install` needs).
# Target ABI (default arm64-v8a). Callers building a universal APK call this once per ABI
# with FFMPEG_ANDROID_ABI set; each ABI has its own cached prefix.
ABI="${FFMPEG_ANDROID_ABI:-arm64-v8a}"
case "$ABI" in
    arm64-v8a)
        TARGET_ARCH="aarch64-linux-android"
        FFMPEG_ARCH="aarch64"
        LIBVPX_TARGET="arm64-android-gcc"
        LIBVPX_EXTRA_ARGS=""
        ;;
    x86_64)
        TARGET_ARCH="x86_64-linux-android"
        FFMPEG_ARCH="x86_64"
        LIBVPX_TARGET="x86_64-android-gcc"
        LIBVPX_EXTRA_ARGS="--disable-asm"
        ;;
    *)
        echo "ERROR: unsupported Android ABI for ffmpeg: $ABI" >&2
        exit 1
        ;;
esac
PREFIX="${FFMPEG_ANDROID_PREFIX:-$ROOT/.cache/ffmpeg-android-$ABI}"
INSTALL_DIR="${1:-}"
INSTALL_NAME="${2:-ffmpeg}"
JOBS="$(nproc 2>/dev/null || echo 4)"

FFMPEG_VERSION="${FFMPEG_ANDROID_VERSION:-7.1.1}"
X264_URL="https://code.videolan.org/videolan/x264/-/archive/stable/x264-stable.tar.gz"
VPX_URL="https://github.com/webmproject/libvpx/archive/refs/tags/v1.14.1.tar.gz"
OPUS_URL="https://github.com/xiph/opus/releases/download/v1.5.2/opus-1.5.2.tar.gz"
FFMPEG_URL="https://ffmpeg.org/releases/ffmpeg-${FFMPEG_VERSION}.tar.xz"

# Pinned SHA-256 cryptographic digests for third-party tarballs
VPX_SHA256="${VPX_SHA256:-901747254d80a7937c933d03bd7c5d41e8e6c883e0665fadcb172542167c7977}"
OPUS_SHA256="${OPUS_SHA256:-65c1d2f78b9f2fb20082c38cbe47c951ad5839345876e46941612ee87f9a7ce1}"
FFMPEG_7_1_1_SHA256="733984395e0dbbe5c046abda2dc49a5544e7e0e1e2366bba849222ae9e3a03b1"
FFMPEG_SHA256="${FFMPEG_SHA256:-$FFMPEG_7_1_1_SHA256}"

if [[ -x "$PREFIX/bin/ffmpeg" && -x "$PREFIX/bin/ffprobe" ]]; then
    echo "ffmpeg and ffprobe for Android are already built: $PREFIX/bin/ffmpeg, $PREFIX/bin/ffprobe"
else
    # --- The NDK toolchain -------------------------------------------------
    if [[ -n "${ANDROID_NDK_HOME:-}" && -d "$ANDROID_NDK_HOME" ]]; then
        NDK_PATH="$ANDROID_NDK_HOME"
    elif [[ -n "${NDK_HOME:-}" && -d "$NDK_HOME" ]]; then
        NDK_PATH="$NDK_HOME"
    elif [[ -n "${ANDROID_HOME:-}" && -d "$ANDROID_HOME/ndk" ]]; then
        NDK_PATH=$(find "$ANDROID_HOME/ndk" -maxdepth 1 -mindepth 1 -name "27.*" -type d 2>/dev/null | sort -V | tail -n 1)
        if [[ -z "$NDK_PATH" ]]; then
            NDK_PATH=$(find "$ANDROID_HOME/ndk" -maxdepth 1 -mindepth 1 -type d | grep -v "/30\." | sort -V | tail -n 1)
        fi
    elif [[ -d "$ROOT/android-sdk/ndk/27.2.12479018" ]]; then
        NDK_PATH="$ROOT/android-sdk/ndk/27.2.12479018"
    elif [[ -d "$ROOT/android-sdk/ndk" ]]; then
        NDK_PATH=$(find "$ROOT/android-sdk/ndk" -maxdepth 1 -mindepth 1 -type d | sort -V | tail -n 1)
    else
        echo "ERROR: Could not find the Android NDK" >&2
        exit 1
    fi
    TOOLCHAIN="$NDK_PATH/toolchains/llvm/prebuilt/linux-x86_64"
    API_LEVEL="28"
    export CC="$TOOLCHAIN/bin/${TARGET_ARCH}${API_LEVEL}-clang"
    export CXX="$TOOLCHAIN/bin/${TARGET_ARCH}${API_LEVEL}-clang++"
    export AR="$TOOLCHAIN/bin/llvm-ar"
    export RANLIB="$TOOLCHAIN/bin/llvm-ranlib"
    export STRIP="$TOOLCHAIN/bin/llvm-strip"
    export NM="$TOOLCHAIN/bin/llvm-nm"
    export OBJDUMP="$TOOLCHAIN/bin/llvm-objdump"
    export OBJCOPY="$TOOLCHAIN/bin/llvm-objcopy"
    export PATH="$TOOLCHAIN/bin:$PATH"
    export PKG_CONFIG_PATH="$PREFIX/lib/pkgconfig:${PKG_CONFIG_PATH:-}"
    export PKG_CONFIG_LIBDIR="$PREFIX/lib/pkgconfig"
    # x264's configure looks for ${host}-ar and friends; the NDK ships them as llvm-*.
    for tool in ar ranlib strip strings nm objdump objcopy; do
        if [[ ! -f "$TOOLCHAIN/bin/${TARGET_ARCH}-$tool" ]]; then
            ln -sf "llvm-$tool" "$TOOLCHAIN/bin/${TARGET_ARCH}-$tool" 2>/dev/null || true
        fi
    done

    WORK="${FFMPEG_ANDROID_WORK:-$ROOT/.cache/ffmpeg-android-work-$ABI}"
    mkdir -p "$WORK" "$PREFIX"

    # --- One library at a time ----------------------------------------------
    build_lib() {
        local name="$1" url="$2" version="$3" configure_args="${4:-}" expected_sha256="${5:-}"
        local build_dir="$WORK/$name"
        if [[ -f "$PREFIX/lib/lib${name}.a" || ( "$name" == "libvpx" && -f "$PREFIX/lib/libvpx.a" ) ]]; then
            echo "$name is already built: skipping"
            return 0
        fi
        echo "Building $name for Android..."
        rm -rf "$build_dir"
        mkdir -p "$build_dir"
        cd "$build_dir"
        if [[ "$url" == *.git ]]; then
            git clone --depth 1 --branch "$version" "$url" .
        else
            local archive="$WORK/$name.archive"
            # GitHub's CDN answers some downloads with a non-standard 618; curl only retries
            # 5xx/429 by default, so ask it to retry every transient error.
            curl -fsSL --retry 5 --retry-delay 3 --retry-all-errors -o "$archive" "$url"
            if [[ -n "$expected_sha256" ]]; then
                echo "$expected_sha256  $archive" | sha256sum -c - || { echo "ERROR: Checksum mismatch for $name" >&2; exit 1; }
            fi
            if [[ "$url" == *.tar.xz ]]; then
                tar xJf "$archive" --strip-components=1
            else
                tar xzf "$archive" --strip-components=1
            fi
            rm -f "$archive"
        fi
        export CFLAGS="-fPIC -O2"
        export CXXFLAGS="-fPIC -O2"
        export LDFLAGS="-Wl,-z,max-page-size=16384"
        case "$name" in
            x264)
                ./configure \
                    --prefix="$PREFIX" \
                    --host="$TARGET_ARCH" \
                    --cross-prefix="${TARGET_ARCH}-" \
                    --enable-static \
                    --disable-cli \
                    --enable-pic \
                    --disable-asm \
                    $configure_args
                ;;
            libvpx)
                export AS="$CC"
                ./configure \
                    --prefix="$PREFIX" \
                    --target="$LIBVPX_TARGET" \
                    --disable-examples \
                    --disable-tools \
                    --disable-docs \
                    --enable-vp9-highbitdepth \
                    --as=auto \
                    --enable-pic \
                    --disable-shared \
                    --enable-static \
                    $LIBVPX_EXTRA_ARGS \
                    $configure_args
                ;;
            opus)
                ./configure \
                    --prefix="$PREFIX" \
                    --host="$TARGET_ARCH" \
                    --enable-static \
                    --disable-shared \
                    --disable-extra-programs \
                    --disable-doc \
                    $configure_args
                ;;
        esac
        make -j"$JOBS"
        make install
        cd "$ROOT"
    }

    build_lib "x264" "$X264_URL" "stable" "" "${X264_SHA256:-}"
    build_lib "libvpx" "$VPX_URL" "v1.14.1" "" "$VPX_SHA256"
    build_lib "opus" "$OPUS_URL" "v1.5.2" "" "$OPUS_SHA256"

    # --- ffmpeg itself, with the program ------------------------------------
    echo "Building ffmpeg $FFMPEG_VERSION for Android..."
    FFMPEG_DIR="$WORK/ffmpeg"
    rm -rf "$FFMPEG_DIR"
    mkdir -p "$FFMPEG_DIR"
    cd "$FFMPEG_DIR"
    ffmpeg_archive="$WORK/ffmpeg.tar.xz"
    curl -fsSL --retry 5 --retry-delay 3 --retry-all-errors -o "$ffmpeg_archive" "$FFMPEG_URL"
    if [[ -n "$FFMPEG_SHA256" ]]; then
        echo "$FFMPEG_SHA256  $ffmpeg_archive" | sha256sum -c - || { echo "ERROR: Checksum mismatch for ffmpeg" >&2; exit 1; }
    fi
    tar xJf "$ffmpeg_archive" --strip-components=1
    rm -f "$ffmpeg_archive"
    export CFLAGS="-fPIC -O2"
    export CXXFLAGS="-fPIC -O2"
    export LDFLAGS="-Wl,-z,max-page-size=16384"
    ./configure \
        --prefix="$PREFIX" \
        --enable-cross-compile \
        --cross-prefix="${TARGET_ARCH}-" \
        --target-os=android \
        --arch="$FFMPEG_ARCH" \
        --cc="$CC" \
        --cxx="$CXX" \
        --ar="$AR" \
        --ranlib="$RANLIB" \
        --nm="$NM" \
        --strip="$STRIP" \
        --pkg-config=pkg-config \
        --pkg-config-flags=--static \
        --extra-cflags="-fPIC -I$PREFIX/include" \
        --extra-ldflags="-L$PREFIX/lib -static-libstdc++ -Wl,-z,max-page-size=16384" \
        --enable-static \
        --disable-shared \
        --enable-pic \
        --enable-jni \
        --enable-mediacodec \
        --enable-gpl \
        --enable-libx264 \
        --enable-libvpx \
        --enable-libopus \
        --disable-doc \
        --disable-debug \
        --disable-x86asm \
        --disable-programs \
        --enable-ffmpeg \
        --enable-ffprobe
    # The programs are what AniCraft runs, so they are built after the libraries.
    make -j"$JOBS" ffmpeg ffprobe
    make install
    cd "$ROOT"
    # The sources and the object files are large; only the installed program is kept.
    rm -rf "$WORK"
fi

if [[ -n "$INSTALL_DIR" ]]; then
    mkdir -p "$INSTALL_DIR"
    cp -f "$PREFIX/bin/ffmpeg" "$INSTALL_DIR/$INSTALL_NAME"
    chmod 0755 "$INSTALL_DIR/$INSTALL_NAME"
    echo "Installed the Android ffmpeg as $INSTALL_DIR/$INSTALL_NAME"
    if [[ -f "$PREFIX/bin/ffprobe" && $# -ge 3 ]]; then
        INSTALL_PROBE_NAME="$3"
        cp -f "$PREFIX/bin/ffprobe" "$INSTALL_DIR/$INSTALL_PROBE_NAME"
        chmod 0755 "$INSTALL_DIR/$INSTALL_PROBE_NAME"
        echo "Installed the Android ffprobe as $INSTALL_DIR/$INSTALL_PROBE_NAME"
    fi
fi
echo "ffmpeg for Android: $PREFIX/bin/ffmpeg"
"$PREFIX/bin/ffmpeg" -version 2>/dev/null | head -1 || true
if [[ -f "$PREFIX/bin/ffprobe" ]]; then
    echo "ffprobe for Android: $PREFIX/bin/ffprobe"
    "$PREFIX/bin/ffprobe" -version 2>/dev/null | head -1 || true
fi

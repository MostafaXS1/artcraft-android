#!/usr/bin/env bash
# Android SDK, NDK, JDK and toolchain discovery and bootstrap helpers.
# Extracted from lib/build-common.sh as part of modularization (issue #73).

command -v fail >/dev/null 2>&1 || fail() { echo "ERROR: $*" >&2; exit 1; }
command -v say >/dev/null 2>&1 || say() { echo "==> $*"; }

# Apps whose launcher (adapter or builder-generated) ships a Java Storage Access Framework Activity.
# Kept here in addition to the manifest check below so bridge verification covers the very first
# build too, before the launcher has been generated. Keep in sync with SAF_RECIPES in this file.
SAF_APPS=" designcraft deckcraft gridcraft wordcraft lightcraft effectcraft filmcraft cadcraft soundcraft pdfcraft figcraft subcraft solidcraft materialcraft texturecraft notecraft diagramcraft diacraft paintcraft bimcraft tracedraw picassosuite capsulecraft humanmotioncraft rustgis earthcraft mapcraft prowave transit anicraft coiman-tablet coiman-mobile rscode pcbcraft fieldcraft papercraft ferrite pixelcraft clothcraft rustytex pubcraft "
needs_saf() {
    [[ " $SAF_APPS " == *" $1 "* ]]
}

# An adapter (or generated launcher) that ships Java sources (the Storage Access Framework file
# pickers) needs its Activity compiled into the APK, which the Gradle Android Plugin does below.
# `needs_apk2` still marks those apps for bridge verification after the build.
needs_apk2() {
    needs_saf "$1" && return 0
    local manifest="$ROOT/adapters/$1/Cargo.toml"
    [[ -f "$manifest" ]] && grep -q '^[[:space:]]*java_sources' "$manifest"
}

check_cargo_ndk() {
    # The build compiles the native library with cargo-ndk (a jniLibs tree) and packages that tree,
    # the Java Activity and the generated manifest with Gradle (see below). cargo-apk/cargo-apk2 are
    # no longer invoked.
    if ! cargo ndk --help >/dev/null 2>&1; then
        echo "cargo-ndk is needed to build $TITLE's native Android library. Installing it..."
        cargo install cargo-ndk --locked || fail "Could not install cargo-ndk. Install it manually with: cargo install cargo-ndk --locked"
    fi
    cargo ndk -V >/dev/null 2>&1 || fail "cargo-ndk is required but not working. Install it with: cargo install cargo-ndk --locked"
    export PERL5LIB="$ROOT/lib/perl5:${PERL5LIB:-}"
}

# Gradle 8.11.1 with AGP 8.7.3 (see lib/android_project.py) cannot run on the newest JDKs —
# Java 25 dies in the Groovy build scripts with "Unsupported class file major version 69" —
# while keytool above is happiest on one. Use a detected JDK 17-23 for Gradle, or fetch a
# Temurin 21 into the builder's cache once when there is none.
find_gradle_jdk() {
    local dir major
    for dir in /usr/lib/jvm/* /usr/lib*/jvm/* /opt/java/* /opt/jdk/* "$HOME"/.sdkman/candidates/java/*; do
        [[ -x "$dir/bin/java" && -x "$dir/bin/javac" ]] || continue
        major="$("$dir/bin/java" -version 2>&1 | head -n1 | sed -nE 's/.*version "([0-9]+).*/\1/p')"
        [[ "$major" =~ ^[0-9]+$ ]] || continue
        if ((major >= 17 && major <= 23)); then
            printf '%s\n' "$dir"
            return 0
        fi
    done
    return 1
}

bootstrap_gradle_jdk() {
    local cache="$ROOT/.cache/jdk" dir="$ROOT/.cache/jdk/temurin-21" arch extracted tmp
    if [[ -x "$dir/bin/java" && -x "$dir/bin/javac" ]]; then
        printf '%s\n' "$dir"
        return 0
    fi
    case "$(uname -m)" in
        x86_64) arch="x64" ;;
        aarch64 | arm64) arch="aarch64" ;;
        *) fail "No Temurin JDK 21 build is known for architecture $(uname -m). Install a JDK 17-23 manually." ;;
    esac
    mkdir -p "$cache"
    tmp="$(mktemp -d "$cache/jdk-download.XXXXXX")"
    local jdk_url="https://api.adoptium.net/v3/binary/latest/21/ga/linux/$arch/jdk/hotspot/normal/eclipse"
    curl -fL --retry 3 -o "$tmp/jdk.tar.gz" "$jdk_url" \
        || { rm -rf "$tmp"; fail "Could not download the Temurin JDK 21 Gradle needs. Install a JDK 17-23 manually."; }
    local expected_sha256="${JDK_SHA256:-}"
    if [[ -z "$expected_sha256" ]]; then
        local loc
        loc="$(curl -fsSL --retry 3 "$jdk_url" -I 2>/dev/null | grep -i '^location:' | head -n1 | tr -d '\r' | awk '{print $2}')"
        if [[ -n "$loc" && "$loc" == http* ]]; then
            expected_sha256="$(curl -fsSL --retry 3 "${loc}.sha256.txt" 2>/dev/null | awk '{print $1}')"
        fi
    fi
    if [[ -n "$expected_sha256" ]]; then
        echo "$expected_sha256  $tmp/jdk.tar.gz" | sha256sum -c - >&2 \
            || { rm -rf "$tmp"; fail "Cryptographic SHA-256 checksum verification failed for downloaded JDK."; }
    fi
    tar -xzf "$tmp/jdk.tar.gz" -C "$tmp" || { rm -rf "$tmp"; fail "The downloaded JDK archive could not be extracted."; }
    extracted="$(find "$tmp" -maxdepth 1 -mindepth 1 -type d -name 'jdk-*' | head -n1)"
    [[ -n "$extracted" && -x "$extracted/bin/javac" ]] || { rm -rf "$tmp"; fail "The downloaded JDK archive is missing bin/javac."; }
    rm -rf "$dir"
    mv "$extracted" "$dir"
    rm -rf "$tmp"
    printf '%s\n' "$dir"
}

# An APK with no signing certificate cannot be installed at all ("The installation package
# does not contain any certificates"). Gradle can emit one when a signingConfig has no
# storeFile, so verify the finished APK instead of trusting the build type.
verify_apk_signature() {
    local apk="$1" certs
    if ! command -v apksigner >/dev/null 2>&1; then
        echo "  -> apksigner not found; skipping the APK signature check" >&2
        return 0
    fi
    # apksigner verifies only the schemes that apply at the APK's own minSdk: for minSdk 28
    # it reports v1/v2 as false and verifies v3 alone even when the APK carries all three
    # signatures. Force min-sdk-version 21 so v1 (<24), v2 (24-27) and v3 (28+) are all
    # verified (#301).
    certs="$(apksigner verify --verbose --min-sdk-version 21 --print-certs "$apk" 2>&1)" || {
        fail "The built APK $apk is not signed (apksigner: $certs). Check the signing key and ARTCRAFT_KEYSTORE_PASSWORD."
    }
    if ! grep -Eq 'Signer #1|V[0-9.]+ Signer:' <<<"$certs"; then
        fail "The built APK $apk has no signing certificate. Check the signing key and ARTCRAFT_KEYSTORE_PASSWORD."
    fi
    # Enable all three schemes in Gradle (a v3-only APK is rejected by some Android installers,
    # #301): fail the build if one of them was silently left off again.
    local missing_schemes=""
    for scheme in "v1 scheme (JAR signing)" "v2 scheme (APK Signature Scheme v2)" "v3 scheme (APK Signature Scheme v3)"; do
        if ! grep -q "Verified using $scheme: true" <<<"$certs"; then
            missing_schemes="${missing_schemes:+$missing_schemes, }$scheme"
        fi
    done
    if [[ -n "$missing_schemes" ]]; then
        fail "The built APK $apk is missing required signing scheme(s): $missing_schemes. Check enableV1Signing = true / enableV2Signing = true / enableV3Signing = true in the generated build.gradle."
    fi
    echo "Verified the APK signature: $(grep -Em1 'Signer #1|V[0-9.]+ Signer:' <<<"$certs" | sed 's/^[[:space:]]*//')"
    echo "  schemes: v1, v2, v3 verified"
}

# Prove the packaged APK really carries the Android file bridge the adapter declares. The
# generated manifest mirrors the adapter's Cargo metadata one to one, so an activity that
# omits its MAIN/LAUNCHER intent-filter would still build into an APK with no launcher icon
# (unstartable from the home screen); a green build alone would not catch that.
verify_android_bridge() {
    local app="$1" apk="$2"
    needs_apk2 "$app" || return 0
    local manifest="$ROOT/adapters/$app/Cargo.toml"
    [[ -f "$manifest" ]] || manifest="$ROOT/source/$app/apps/$app-android/Cargo.toml"
    [[ -f "$manifest" ]] || { echo "WARNING: no manifest found for '$app'; skipping file-bridge verification." >&2; return 0; }
    local pkg activity launcher expected_launcher proxy
    read -r pkg activity launcher expected_launcher proxy < <(python3 - "$manifest" <<'PY'
import sys, tomllib
from pathlib import Path
data = tomllib.loads(Path(sys.argv[1]).read_text())
android = data["package"]["metadata"]["android"]
pkg = android.get("package", "")
acts = android.get("application", {}).get("activity", [])
if isinstance(acts, dict):
    acts = [acts]
name, launches = "", False
for a in acts:
    name = a.get("name") or "android.app.NativeActivity"
    for f in a.get("intent_filter", []):
        if "android.intent.action.MAIN" in f.get("actions", []):
            launches = True
    if name:
        break
proxy = pkg.startswith("com.anything.") and bool(name) and name != "android.app.NativeActivity"
launcher_component = "com.anything.migration.LegacyConflictActivity" if proxy else f"{pkg}.{name.lstrip('.')}"
print(pkg, name.lstrip("."), "1" if launches else "0", launcher_component, "1" if proxy else "0")
PY
)
    [[ -n "$pkg" && -n "$activity" ]] || { echo "WARNING: could not read the manifest for '$app'; skipping file-bridge verification." >&2; return 0; }
    if [[ "$launcher" != "1" ]]; then
        fail "$manifest declares activity '$activity' without a MAIN intent-filter, so the built APK would have no launcher icon. Add [[package.metadata.android.application.activity.intent_filter]]."
    fi
    if command -v aapt2 >/dev/null 2>&1; then
        local badging
        badging="$(aapt2 dump badging "$apk" 2>/dev/null || true)"
        if ! grep -q "launchable-activity: name='$expected_launcher'" <<<"$badging"; then
            fail "The built APK has no launcher activity '$expected_launcher' (its manifest is missing the MAIN/LAUNCHER intent-filter), so it could not be started from the home screen."
        fi
    fi
    if ! python3 - "$apk" "$activity" "$pkg" <<'PY'
import sys, zipfile
apk, activity, pkg = sys.argv[1], sys.argv[2], sys.argv[3]
needles = [activity.encode()]
if pkg.startswith("com.anything."):
    needles.append(b"LegacyConflictActivity")
with zipfile.ZipFile(apk) as z:
    names = z.namelist()
    dex_files = [z.read(n) for n in names if n.endswith(".dex")]
    in_dex = all(any(needle in dex for dex in dex_files) for needle in needles)
    libs = [n for n in names if n.startswith("lib/") and n.endswith(".so")]
sys.exit(0 if (in_dex and libs) else 1)
PY
    then
        fail "The built APK is missing the compiled Activity '$activity' (or conflict launcher) or its native library, so the Java SAF file picker is not in the APK."
    fi
    echo "Verified the Android file bridge: $pkg.$activity launches the app and is compiled into the APK."
}

# ---- The Android SDK -------------------------------------------------------------------------
# The builder keeps its own SDK in `android-sdk/`, beside the other build state, and fetches it
# when the machine has none: the command-line tools (which carry `sdkmanager`), the compile
# platform, the build tools, and the NDK. An SDK that is already on the machine is used where it
# lies, and an NDK that is already installed is never fetched twice — it is a gigabyte unpacked.
#
# The NDK is not tied to an SDK root (it is named through `ANDROID_NDK_HOME`), so the search for
# one reaches every SDK on the machine, not only the chosen root.

# The SDK root to use: the first candidate that holds the compile platform and some build tools.
# The builder's own `android-sdk/` is where a missing one is fetched to, and the machine's own
# SDKs are searched as well, so a machine that already has one does not download a second.
find_android_sdk() {
    local dir
    for dir in "${ARTCRAFT_SDK_DIR:-}" "${ANDROID_HOME:-}" "${ANDROID_SDK_ROOT:-}" \
               "$ROOT/android-sdk" "$HOME"/Android*/Sdk /opt/android-sdk; do
        [[ -n "$dir" && -d "$dir/platforms/android-$TARGET_SDK" && -d "$dir/build-tools" ]] || continue
        printf '%s\n' "$dir"
        return 0
    done
    printf '%s\n' "$ROOT/android-sdk"
}

# An NDK on the machine, wherever it lies.
find_android_ndk() {
    local dir
    for dir in "${ANDROID_NDK_HOME:-}" "${ANDROID_NDK_ROOT:-}" "${NDK_HOME:-}" \
               "$ROOT/android-sdk/ndk"/* /opt/android-sdk/ndk/* "$HOME"/Android*/Sdk/ndk/*; do
        [[ -n "$dir" && -d "$dir/toolchains/llvm/prebuilt" ]] || continue
        printf '%s\n' "$dir"
        return 0
    done
    return 1
}

# The newest command-line tools package for Linux, from Google's own repository index. The
# archive carries `sdkmanager`, which installs the platform, the build tools and the NDK.
android_cmdline_tools_url() {
    python3 - <<'PY'
import re
import urllib.request

best = 0
for index in ("repository2-3.xml", "repository2-1.xml"):
    try:
        with urllib.request.urlopen(
            f"https://dl.google.com/android/repository/{index}", timeout=60
        ) as response:
            data = response.read().decode("utf-8", "replace")
    except Exception:
        continue
    for number in re.findall(r"commandlinetools-linux-(\d+)_latest\.zip", data):
        best = max(best, int(number))
if best:
    print(f"https://dl.google.com/android/repository/commandlinetools-linux-{best}_latest.zip")
PY
}

# Fetch what the SDK is missing: the command-line tools, the compile platform, the build tools,
# and — when the machine has no NDK at all — the NDK as well.
ensure_android_sdk() {
    local sdk="$1" ndk_package="${2:-}" java_home tmp url
    mkdir -p "$sdk"
    if [[ ! -x "$sdk/cmdline-tools/latest/bin/sdkmanager" ]]; then
        say 2 "  -> fetching the Android command-line tools into $sdk"
        tmp="$(mktemp -d "$sdk/.cmdline-tools.XXXXXX")"
        url="$(android_cmdline_tools_url)"
        [[ -n "$url" ]] || { rm -rf "$tmp"; fail "Could not find the Android command-line tools. Set ANDROID_HOME to an SDK with them."; }
        curl -fL --retry 3 -o "$tmp/tools.zip" "$url" \
            || { rm -rf "$tmp"; fail "Could not download the Android command-line tools from $url."; }
        python3 - "$tmp/tools.zip" "$tmp" <<'PY' || { rm -rf "$tmp"; fail "The downloaded command-line tools archive could not be extracted."; }
import sys
import zipfile

with zipfile.ZipFile(sys.argv[1]) as archive:
    archive.extractall(sys.argv[2])
PY
        [[ -d "$tmp/cmdline-tools" ]] || { rm -rf "$tmp"; fail "The downloaded command-line tools archive is missing the cmdline-tools folder."; }
        mkdir -p "$sdk/cmdline-tools"
        rm -rf "$sdk/cmdline-tools/latest"
        mv "$tmp/cmdline-tools" "$sdk/cmdline-tools/latest"
        rm -rf "$tmp"
        # The archive is unpacked with python, which keeps no permissions: `sdkmanager` and its
        # companions have to be made executable again.
        chmod +x "$sdk/cmdline-tools/latest/bin/"* 2>/dev/null || true
    fi
    # `sdkmanager` is a Java program, so it needs a JDK: the one Gradle uses, or a fetched one.
    java_home="$(find_gradle_jdk || bootstrap_gradle_jdk)"
    local sdkmanager="$sdk/cmdline-tools/latest/bin/sdkmanager"
    # The licences are asked for once: without them the packages are refused.
    yes | JAVA_HOME="$java_home" "$sdkmanager" --sdk_root="$sdk" --licenses >/dev/null 2>&1 || true
    say 2 "  -> installing the Android platform, the build tools${ndk_package:+ and the NDK}"
    JAVA_HOME="$java_home" "$sdkmanager" --sdk_root="$sdk" \
        "platform-tools" "platforms;android-$TARGET_SDK" "build-tools;$BUILD_TOOLS_VERSION" $ndk_package \
        || fail "Could not install the Android SDK packages into $sdk."
}


# RSCode's libghostty-vt-sys build script shells out to zig (0.17.x). Fetch it once into
# the builder cache when the app needs it.
ensure_zig_for_rscode() {
    local dir="$ROOT/.cache/zig-0.17.1" url="https://ziglang.org/download/0.17.1/zig-x86_64-linux-0.17.1.tar.xz"
    if [[ ! -x "$dir/zig" ]]; then
        echo "Fetching Zig 0.17.1 (libghostty-vt build)..."
        mkdir -p "$ROOT/.cache"
        local tmp="$ROOT/.cache/zig-dl"
        rm -rf "$tmp"; mkdir -p "$tmp"
        curl -fsSL "$url" -o "$tmp/zig.tar.xz" || fail "could not download Zig 0.17.1 from $url"
        tar -xJf "$tmp/zig.tar.xz" -C "$tmp" || fail "could not extract Zig 0.17.1"
        rm -rf "$dir"; mv "$tmp/zig-x86_64-linux-0.17.1" "$dir"
    fi
    export PATH="$dir:$PATH"
    echo "Zig: $(zig version)"

    # Zig 0.17.1 crashes (SIGABRT / general protection exception) when a cold libghostty-vt-sys
    # build fetches Ghostty's Zig packages itself. Pre-populate Zig's global package cache with
    # the exact archives for the pinned Ghostty commit using the cache layout zig build expects.
    local zig_cache="${ZIG_GLOBAL_CACHE_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/zig}"
    mkdir -p "$zig_cache/p"
    while read -r package hash; do
        [[ -n "$package" && -n "$hash" ]] || continue
        [[ -f "$zig_cache/p/$hash.tar.gz" ]] && continue
        local work
        work="$(mktemp -d)"
        mkdir -p "$work/$hash"
        if curl -fsSL --retry 3 --retry-delay 2 "https://deps.files.ghostty.org/$package.tar.gz" \
                | tar xz -C "$work/$hash" --strip-components=1; then
            tar czf "$zig_cache/p/$hash.tar.gz" -C "$work" "$hash"
            echo "Prefetched Ghostty Zig package $package"
        else
            echo "WARNING: could not prefetch Ghostty Zig package $package" >&2
        fi
        rm -rf "$work"
    done <<'ZIG_PACKAGES'
aro-d0c8c4d9c55daa7ef6e40cf0f630a5b5e900989b aro-0.0.0-JSD1QtuBNwCASyBtNF3pqTl_W3oAJQGEVyFAtrBSE_Pa
uucode-1fb73433bba5d93366c57f23ff2e9d7939746500 uucode-0.2.0-ZZjBPm6FVgBcY-79AHV8ckQj86z0JwOyVyj89VeZrEiv
highway-66486a10623fa0d72fe91260f96c892e41aceb06 N-V-__8AAGmZhABbsPJLfbqrh6JTHsXhY6qCaLAQyx25e0XE
wuffs-7411f488fe2e2c205c3d3b3d28638b7356522930 N-V-__8AAP5JWgCGP_AD0teWpa4krRvE9VPZzvviGdbmN4jI
translate_c-02ff0c523fb92a38939b04d0145c4a9602a74d56 translate_c-2.0.0-Q_BUWltOBwBYABF84EUL208pIFeUIwbBs29FmVBaafN5
ZIG_PACKAGES
}

artcraft_rust_target_for_abi() {
    case "${1:-}" in
        arm64-v8a) printf '%s\n' "aarch64-linux-android" ;;
        x86_64) printf '%s\n' "x86_64-linux-android" ;;
        *) return 1 ;;
    esac
}

init_toolchain() {
    check_cargo_ndk
    say 2 "Finding Android SDK and NDK (the builder's own SDK lives in $ROOT/android-sdk)..."
    TARGET_SDK="${ARTCRAFT_TARGET_SDK:-35}"
    BUILD_TOOLS_VERSION="${ARTCRAFT_BUILD_TOOLS_VERSION:-37.0.0}"
    NDK_VERSION="${ARTCRAFT_NDK_VERSION:-27.2.12479018}"
    SDK="$(find_android_sdk)"
    NDK="$(find_android_ndk || true)"
    if [[ ! -d "$SDK/platforms/android-$TARGET_SDK" || ! -d "$SDK/build-tools" || -z "$NDK" ]]; then
        # Something is missing. The builder's own folder is where it is fetched to, so a machine
        # without an SDK ends up with one that needs no setup at all.
        SDK="$ROOT/android-sdk"
        NDK_PACKAGE=""
        [[ -n "$NDK" ]] || NDK_PACKAGE="ndk;$NDK_VERSION"
        ensure_android_sdk "$SDK" "$NDK_PACKAGE"
        [[ -n "$NDK" ]] || NDK="$SDK/ndk/$NDK_VERSION"
    fi
    [[ -d "$SDK/platforms/android-$TARGET_SDK" ]] || fail "Android SDK platform android-$TARGET_SDK not found under $SDK/platforms. Install it with sdkmanager or set ARTCRAFT_TARGET_SDK to an installed platform."
    [[ -d "$SDK/build-tools" ]] || fail "Android build-tools directory missing under $SDK."
    BUILD_TOOLS="${ARTCRAFT_BUILD_TOOLS_VERSION:-$(find "$SDK/build-tools" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' 2>/dev/null | sort -V | tail -n 1)}"
    [[ -n "$BUILD_TOOLS" && -d "$SDK/build-tools/$BUILD_TOOLS" ]] || fail "No usable Android Build Tools installation found."
    [[ -n "$NDK" && -d "$NDK" ]] || fail "No Android NDK found. Install one using Android SDK Manager."
    export ANDROID_HOME="$SDK" ANDROID_SDK_ROOT="$SDK"
    export ANDROID_NDK_HOME="$NDK" ANDROID_NDK_ROOT="$NDK" NDK_HOME="$NDK"
    NDK_TOOLCHAIN="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin"
    [[ -d "$NDK_TOOLCHAIN" ]] || NDK_TOOLCHAIN="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin"
    export PATH="$NDK_TOOLCHAIN:$SDK/platform-tools:$SDK/build-tools/$BUILD_TOOLS:$PATH"
    local raw_abis="${ARTCRAFT_ABIS:-arm64-v8a}"
    raw_abis="${raw_abis//,/ }"
    local abi rust_target
    local abis=()
    for abi in $raw_abis; do
        case "$abi" in
            arm64-v8a) rust_target="aarch64-linux-android" ;;
            x86_64) rust_target="x86_64-linux-android" ;;
            *) fail "Unsupported Android ABI in ARTCRAFT_ABIS: $abi (use arm64-v8a and/or x86_64)" ;;
        esac
        abis+=("$abi")
    done
    [[ ${#abis[@]} -gt 0 ]] || fail "ARTCRAFT_ABIS is empty; use arm64-v8a and/or x86_64"
    local check_abis=("${abis[@]}")
    case "$APP" in
        rscode) check_abis=("arm64-v8a") ;;
    esac
    if [[ " ${check_abis[*]} " == *" x86_64 "* ]]; then
        export ARTCRAFT_TERMUX_X86_64=1
    else
        unset ARTCRAFT_TERMUX_X86_64
    fi
    if [[ "$APP" == "rscode" ]]; then
        ensure_zig_for_rscode
        # RSCode's rust-toolchain.toml pins 1.100.0 (gpui_macros trim_prefix, gpui's
        # DropGuard): the default stable may be older. Install/select it explicitly.
        if command -v rustup >/dev/null 2>&1; then
            if ! rustup toolchain list 2>/dev/null | grep -q '^1\.100\.0'; then
                echo "Installing Rust 1.100.0 toolchain for RSCode..."
                rustup toolchain install 1.100.0 --profile minimal --target aarch64-linux-android || fail "could not install Rust 1.100.0 toolchain"
            fi
            export RUSTUP_TOOLCHAIN="1.100.0"
            echo "Rust toolchain: $(rustc --version)"
        fi
    fi
    echo "SDK: $SDK"
    echo "Platform: android-$TARGET_SDK"
    echo "Build Tools: $BUILD_TOOLS"
    echo "NDK: $NDK"
    if command -v rustup >/dev/null 2>&1; then
        for abi in "${check_abis[@]}"; do
            rust_target="$(artcraft_rust_target_for_abi "$abi")"
            if ! rustup target list --installed | grep -qx "$rust_target"; then
                fail "Rust target $rust_target is missing. Install it once with: rustup target add $rust_target"
            fi
        done
    fi
    
    # Enable cross-crate inlining (ThinLTO, -O3, cgu=1) so craft-ui's generic runtime
    # helpers across ~10 crates inline on ARM64; matches upstream PhotoCraft Cargo.toml.
    # Callers on low-RAM machines can still override via env vars.
    export CARGO_PROFILE_RELEASE_CODEGEN_UNITS="${CARGO_PROFILE_RELEASE_CODEGEN_UNITS:-1}"
    export CARGO_PROFILE_RELEASE_LTO="${CARGO_PROFILE_RELEASE_LTO:-thin}"
    export CARGO_PROFILE_RELEASE_OPT_LEVEL="${CARGO_PROFILE_RELEASE_OPT_LEVEL:-3}"
    export CARGO_PROFILE_RELEASE_STRIP="${CARGO_PROFILE_RELEASE_STRIP:-true}"
    export CARGO_PROFILE_RELEASE_DEBUG="${CARGO_PROFILE_RELEASE_DEBUG:-false}"
    
    # Avoid downloading large LFS assets that may be missing upstream (e.g. NoteCraft's 404 Large Desktop.one).
    export GIT_LFS_SKIP_SMUDGE=1
    git config --global core.quotePath false 2>/dev/null || true
    # Ensure bindgen and clang use versioned target triples on NDK 27+ / 30+. For multi-ABI
    # builds, packaging.sh sets the right target before each cargo-ndk invocation.
    if [[ ${#check_abis[@]} -eq 1 ]]; then
        export BINDGEN_EXTRA_CLANG_ARGS="--target=$(artcraft_rust_target_for_abi "${check_abis[0]}")28 ${BINDGEN_EXTRA_CLANG_ARGS:-}"
    else
        unset BINDGEN_EXTRA_CLANG_ARGS
    fi
}

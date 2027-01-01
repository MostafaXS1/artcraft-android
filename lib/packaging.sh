#!/usr/bin/env bash
# Asset embedding, native compilation, and Gradle packaging for ArtCraft Android.
# Extracted from lib/build-common.sh as part of modularization (issue #73).

embed_craft_assets() {
    # Craft fonts
    local craft_fonts_dir="$ROOT/source/craft-fonts"
    if [[ -f "$craft_fonts_dir/fonts/manifest.txt" ]]; then
        echo "Reusing the craft-fonts checkout in $craft_fonts_dir"
    elif [[ -e "$craft_fonts_dir" ]]; then
        if [[ -d "$craft_fonts_dir" && -z "$(ls -A "$craft_fonts_dir" 2>/dev/null)" ]]; then
            rmdir "$craft_fonts_dir" 2>/dev/null || true
        fi
        if [[ -e "$craft_fonts_dir" ]]; then
            echo "The craft-fonts checkout at $craft_fonts_dir has no fonts/manifest.txt; leaving it alone." >&2
        fi
    fi
    if [[ ! -e "$craft_fonts_dir" ]]; then
        echo "Fetching craft-fonts (the shared faces the apps embed)..."
        git clone --depth 1 https://github.com/storytold/craft-fonts.git "$craft_fonts_dir" || {
            echo "Could not fetch craft-fonts; the apps will build without the shared faces." >&2
        }
    fi
    if [[ -f "$craft_fonts_dir/fonts/manifest.txt" ]]; then
        export CRAFT_FONTS_DIR="$craft_fonts_dir"
        echo "  -> embedding the craft-fonts faces ($(grep -cve '^#' -e '^$' "$craft_fonts_dir/fonts/manifest.txt") of them)"
    fi

    # Craft i18n
    local craft_i18n_dir="$ROOT/source/craft-i18n"
    if [[ -d "$craft_i18n_dir/locales" ]]; then
        echo "Reusing the craft-i18n checkout in $craft_i18n_dir"
    elif [[ -e "$craft_i18n_dir" ]]; then
        if [[ -d "$craft_i18n_dir" && -z "$(ls -A "$craft_i18n_dir" 2>/dev/null)" ]]; then
            rmdir "$craft_i18n_dir" 2>/dev/null || true
        fi
        if [[ -e "$craft_i18n_dir" ]]; then
            echo "The craft-i18n checkout at $craft_i18n_dir has no locales/; leaving it alone." >&2
        fi
    fi
    if [[ ! -e "$craft_i18n_dir" ]]; then
        echo "Fetching craft-i18n (the shared translations the apps embed)..."
        git clone --depth 1 https://github.com/storytold/craft-i18n.git "$craft_i18n_dir" || {
            echo "Could not fetch craft-i18n; the apps will build without the shared translations." >&2
        }
    fi
    if [[ -d "$craft_i18n_dir/locales" ]]; then
        export CRAFT_I18N_DIR="$craft_i18n_dir"
        echo "  -> embedding the craft-i18n catalogs"
    fi

    # PdfCraft OCR models
    if [[ "$APP" == "pdfcraft" ]]; then
        local models_dir="$ROOT/$SRC/assets/models"
        if [[ ! -f "$models_dir/text-detection.onnx" || ! -f "$models_dir/text-recognition.onnx" ]]; then
            echo "Fetching OCR models for PdfCraft..."
            mkdir -p "$models_dir"
            curl -sSL "https://ocrs-models.s3-accelerate.amazonaws.com/text-detection.onnx" -o "$models_dir/text-detection.onnx" || true
            curl -sSL "https://ocrs-models.s3-accelerate.amazonaws.com/text-recognition.onnx" -o "$models_dir/text-recognition.onnx" || true
        fi
        if [[ -f "$models_dir/text-detection.onnx" && -f "$models_dir/text-recognition.onnx" ]]; then
            echo "  -> packaging OCR models for PdfCraft"
        fi
    fi

    # Contributor credits
    if [[ -f "$ROOT/data/contributors/$APP.json" && -d "$ROOT/$SRC/contributors" ]]; then
        echo "  -> embedding refreshed contributor snapshot from data/contributors/$APP.json"
        cp "$ROOT/data/contributors/$APP.json" "$ROOT/$SRC/contributors/contributors.json"
    fi
}

artcraft_packaging_abis() {
    local abis="${ARTCRAFT_ABIS:-arm64-v8a}"
    abis="${abis//,/ }"
    local abi filtered=""
    for abi in $abis; do
        [[ -n "$abi" ]] || continue
        # RSCode bundles arm64-only tools (proot, Bun, git, ...), so it has no x86_64 build.
        if [[ "$APP" == "rscode" && "$abi" != "arm64-v8a" ]]; then
            continue
        fi
        filtered="${filtered:+$filtered }$abi"
    done
    if [[ -z "$filtered" ]]; then
        if [[ "$APP" == "rscode" ]]; then
            fail "$APP currently supports only arm64-v8a (its bundled native assets are arm64-only)."
        fi
        fail "ARTCRAFT_ABIS is empty"
    fi
    printf '%s\n' "$filtered"
}

build_native_library() {
    # Generate AndroidManifest.xml, themes.xml and Gradle project
    echo "  -> generating AndroidManifest.xml, the theme resource and the Gradle project"
    python3 "$ROOT/lib/android_project.py" "$ROOT" "$ANDROID_DIR" "$APP" "$APP_VERSION"

    # shellcheck source=/dev/null
    source "$ANDROID_DIR/.artcraft-gradle.properties"

    echo "  -> pre-fetching Cargo dependencies"
    cargo fetch --manifest-path "$ANDROID_DIR/Cargo.toml" || true

    echo "  -> patching wgpu for Adreno Vulkan swapchain support across the suite"
    python3 "$ROOT/lib/cargo_patches.py" patch-wgpu-registry "${CARGO_HOME:-}" "$APP"

    # craft-platform compiles its Wayland/X11 clipboard backend on every Unix target, Android
    # included, and that backend needs the Linux-only wl_clipboard_rs crate. Route Android to
    # the no-op backend (the real clipboard goes through the patched egui-winit JNI bridge).
    python3 "$ROOT/lib/cargo_patches.py" patch-craft-libs

    if [[ "$MODE" == "release" ]]; then
        local var_sha="${APP_UPPER}_BUILD_SHA"
        if [[ -z "${!var_sha:-}" && -d "$ROOT/$SRC/.git" ]]; then
            local app_commit_sha
            app_commit_sha="$(git -C "$ROOT/$SRC" rev-parse HEAD 2>/dev/null || true)"
            if [[ -n "$app_commit_sha" ]]; then
                export "${APP_UPPER}_BUILD_SHA"="$app_commit_sha"
                export "${APP_UPPER}_BUILD_DATE"="$(date -u +%Y-%m-%d)"
                export BUILD_SHA="$app_commit_sha"
                export BUILD_DATE="$(date -u +%Y-%m-%d)"
            fi
        fi
    fi

    export RUST_FONTCONFIG_DLOPEN=1

    # Each requested ABI is compiled and then packaged as its own APK (Gradle ABI splits,
    # universalApk false). Local builds stay arm64-v8a unless ARTCRAFT_ABIS asks for more.
    local abis
    abis="$(artcraft_packaging_abis)"
    echo "  -> building the native library with cargo-ndk ($abis, API $MIN_SDK)"
    rm -rf "$ANDROID_DIR/jniLibs"
    : > "$ROOT/$LOG"

    # For apps using path dependencies from workspace root
    local ndk_jobs=""
    if [[ "$APP" == "solidcraft" ]]; then
        export CARGO_BUILD_JOBS=2
        ndk_jobs="-j 2"
        # SolidCraft's heavy geometry crates OOM under ThinLTO/-O3 or cgu=1 (exit 143);
        # keep the opt-level=2, lto=off, cgu=16 profile that succeeded in run 51337170037.
        export CARGO_PROFILE_RELEASE_OPT_LEVEL=2
        export CARGO_PROFILE_RELEASE_LTO=off
        export CARGO_PROFILE_RELEASE_CODEGEN_UNITS=16
    elif [[ "$APP" == "bimcraft" ]]; then
        export CARGO_BUILD_JOBS=2
        ndk_jobs="-j 2"
        # BIMCraft v1.0.0 OOMs the CI runner under ThinLTO/-O3/cgu=1 during final link (exit 143);
        # use the same opt-level=2, lto=off, cgu=16 profile as SolidCraft.
        export CARGO_PROFILE_RELEASE_OPT_LEVEL=2
        export CARGO_PROFILE_RELEASE_LTO=off
        export CARGO_PROFILE_RELEASE_CODEGEN_UNITS=16
    elif [[ "$APP" == "diacraft" ]]; then
        export CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-4}"
        ndk_jobs="-j ${CARGO_BUILD_JOBS}"
        # Large Rust codebase with many stencil tables: avoid ThinLTO/-O3/cgu=1 timeouts.
        export CARGO_PROFILE_RELEASE_OPT_LEVEL=2
        export CARGO_PROFILE_RELEASE_LTO=off
        export CARGO_PROFILE_RELEASE_CODEGEN_UNITS=16
    elif [[ "$APP" == "fieldcraft" ]]; then
        export CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-4}"
        ndk_jobs="-j ${CARGO_BUILD_JOBS}"
        # Community FEA app (not craft-ui): ThinLTO/-O3/cgu=1 exceeds CI timeout; keep fast profile.
        export CARGO_PROFILE_RELEASE_OPT_LEVEL=2
        export CARGO_PROFILE_RELEASE_LTO=off
        export CARGO_PROFILE_RELEASE_CODEGEN_UNITS=16
    else
        export CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-4}"
        ndk_jobs="-j ${CARGO_BUILD_JOBS}"
    fi
    local ndk_manifest_packages=0
    if [[ "$APP" == "solidcraft" || "$APP" == "pcbcraft" || "$APP" == "fieldcraft" || "$APP" == "ferrite" || "$APP" == "papercraft" || "$APP" == "pixelcraft" || "$APP" == "clothcraft" || "$APP" == "diacraft" || "$APP" == "rustytex" || "$APP" == "pubcraft" ]]; then
        ndk_manifest_packages=1
    fi
    local ndk_package="$APP-android"
    local ndk_manifest="$ROOT/$SRC/Cargo.toml"
    local abi rust_target
    for abi in $abis; do
        case "$abi" in
            arm64-v8a) rust_target="aarch64-linux-android" ;;
            x86_64) rust_target="x86_64-linux-android" ;;
            *) fail "Unsupported Android ABI: $abi (use arm64-v8a and/or x86_64)" ;;
        esac
        # Bindgen must target the ABI currently compiled; the value is per cargo-ndk call.
        export BINDGEN_EXTRA_CLANG_ARGS="--target=${rust_target}${MIN_SDK}"
        echo "  -> compiling for $abi ($rust_target)"
        if [[ "$ndk_manifest_packages" -eq 1 ]]; then
            if [[ "$MODE" == "release" ]]; then
                if ! cargo ndk -t "$abi" -P "$MIN_SDK" -o "$ANDROID_DIR/jniLibs" --manifest-path "$ndk_manifest" build --release $ndk_jobs -p "$ndk_package" 2>&1 | tee -a "$ROOT/$LOG"; then
                    fail "Release native build failed for $abi. Log: $ROOT/$LOG"
                fi
            else
                if ! cargo ndk -t "$abi" -P "$MIN_SDK" -o "$ANDROID_DIR/jniLibs" --manifest-path "$ndk_manifest" build $ndk_jobs -p "$ndk_package" 2>&1 | tee -a "$ROOT/$LOG"; then
                    fail "Debug native build failed for $abi. Log: $ROOT/$LOG"
                fi
            fi
        else
            if [[ "$MODE" == "release" ]]; then
                if ! cargo ndk -t "$abi" -P "$MIN_SDK" -o "$ANDROID_DIR/jniLibs" build --release $ndk_jobs 2>&1 | tee -a "$ROOT/$LOG"; then
                    fail "Release native build failed for $abi. Log: $ROOT/$LOG"
                fi
            else
                if ! cargo ndk -t "$abi" -P "$MIN_SDK" -o "$ANDROID_DIR/jniLibs" build $ndk_jobs 2>&1 | tee -a "$ROOT/$LOG"; then
                    fail "Debug native build failed for $abi. Log: $ROOT/$LOG"
                fi
            fi
        fi
    done

    # Bundle libc++_shared.so per ABI if any native library needs it.
    local needs_libcxx
    needs_libcxx="$(find "$ANDROID_DIR/jniLibs" -name "*.so" -exec readelf -d {} + 2>/dev/null | grep 'Shared library: \[libc++_shared\.so\]' || true)"
    if [[ -n "$needs_libcxx" ]]; then
        echo "  -> bundling libc++_shared.so from NDK..."
        local libcxx
        for abi in $abis; do
            case "$abi" in
                arm64-v8a) rust_target="aarch64-linux-android" ;;
                x86_64) rust_target="x86_64-linux-android" ;;
            esac
            libcxx="$NDK/toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/${rust_target}/libc++_shared.so"
            if [[ -f "$libcxx" && -d "$ANDROID_DIR/jniLibs/$abi" ]]; then
                cp -f "$libcxx" "$ANDROID_DIR/jniLibs/$abi/libc++_shared.so"
            elif [[ -f "$libcxx" ]]; then
                echo "  -> WARNING: no $abi native libraries were produced; skipping libc++_shared.so for $abi" >&2
            else
                echo "  -> WARNING: the NDK has no libc++_shared.so for $abi; that ABI may not start" >&2
            fi
        done
    fi
}

package_and_sign_apk() {
    local gradle_jdk
    gradle_jdk="$(find_gradle_jdk || true)"
    if [[ -z "$gradle_jdk" ]]; then
        echo "  -> no JDK 17-23 found; downloading Temurin JDK 21 into .cache/jdk"
        gradle_jdk="$(bootstrap_gradle_jdk)"
    fi
    echo "  -> Gradle JDK: $gradle_jdk"

    local abis
    abis="$(artcraft_packaging_abis)"

    local gradle_task gradle_variant
    if [[ "$MODE" == "release" ]]; then
        gradle_task="assembleRelease"
        gradle_variant="release"
    else
        gradle_task="assembleDebug"
        gradle_variant="debug"
    fi

    echo "  -> packaging and signing with Gradle ($gradle_task; separate APKs for: $abis)"
    local gradle_status=0
    local gradle_attempt=1
    while (( gradle_attempt <= 5 )); do
        gradle_status=0
        (
            cd "$ANDROID_DIR/android" && \
            JAVA_HOME="$gradle_jdk" \
            ARTCRAFT_KEYSTORE="$KEY" \
            ARTCRAFT_KEYSTORE_PASSWORD="$KEY_PASSWORD" \
            ARTCRAFT_KEY_ALIAS="$KEY_ALIAS" \
            ARTCRAFT_KEY_PASSWORD="$KEY_PASSWORD" \
            ./gradlew --console=plain "$gradle_task"
        ) 2>&1 | tee -a "$ROOT/$LOG" || gradle_status="${PIPESTATUS[0]}"
        if [[ "$gradle_status" -eq 0 ]]; then
            break
        fi
        if (( gradle_attempt < 5 )); then
            echo "  -> Gradle $gradle_task failed (attempt $gradle_attempt/5, exit $gradle_status); retrying in 30s (transient Maven Central 429/network error)..." | tee -a "$ROOT/$LOG"
            sleep 30
        fi
        gradle_attempt=$((gradle_attempt + 1))
    done
    if [[ "$gradle_status" -ne 0 ]]; then
        fail "Gradle $gradle_task failed (exit $gradle_status). Log: $ROOT/$LOG"
    fi

    local apk_dir="$ANDROID_DIR/android/build/outputs/apk/$gradle_variant"
    local built_apks=()
    local found_apk
    while IFS= read -r found_apk; do
        [[ -n "$found_apk" ]] && built_apks+=("$found_apk")
    done < <(find "$apk_dir" -maxdepth 1 -type f -name '*.apk' ! -name '*-unsigned.apk' 2>/dev/null | sort)
    if (( ${#built_apks[@]} == 0 )); then
        echo "Expected Gradle APKs under $apk_dir" >&2
        echo "Searching generated artifacts:" >&2
        find "$ANDROID_DIR/android/build/outputs" -type f -name '*.apk' -print >&2 || true
        fail "Gradle reported success but no APK artifacts were found. Log: $ROOT/$LOG"
    fi

    local final_apks=()
    local produced_abis=""
    local built_apk detected final_apk apk_abis abi
    for built_apk in "${built_apks[@]}"; do
        detected=""
        for abi in $abis; do
            if [[ "$(basename "$built_apk")" == *"-$abi"* ]]; then
                detected="$abi"
                break
            fi
        done
        apk_abis="$(python3 -c 'import re,sys,zipfile; z=zipfile.ZipFile(sys.argv[1]); print(" ".join(sorted({m.group(1) for n in z.namelist() for m in [re.match(r"lib/([^/]+)/", n)] if m})))' "$built_apk")"
        if [[ "$apk_abis" == *" "* ]]; then
            fail "APK $built_apk contains multiple ABIs ($apk_abis); universal APKs are not built."
        fi
        if [[ -z "$detected" ]]; then
            detected="$apk_abis"
        fi
        if [[ -z "$detected" ]]; then
            fail "Could not determine the ABI packaged in $built_apk."
        fi
        if [[ -n "$apk_abis" && "$apk_abis" != "$detected" ]]; then
            fail "APK $built_apk filename ABI ($detected) does not match packaged native code ($apk_abis)."
        fi
        case " $abis " in
            *" $detected "*) ;;
            *) fail "Unexpected ABI '$detected' in $built_apk (requested: $abis)." ;;
        esac
        case " $produced_abis " in
            *" $detected "*) fail "Gradle produced more than one APK for ABI $detected." ;;
        esac
        produced_abis="${produced_abis:+$produced_abis }$detected"
        if [[ "$MODE" == "release" ]]; then
            final_apk="$ROOT/output/$APP-$APP_VERSION-$detected.apk"
        else
            final_apk="$ROOT/output/$APP-$APP_VERSION-$detected-debug.apk"
        fi
        cp -f "$built_apk" "${final_apk}.tmp" && mv -f "${final_apk}.tmp" "$final_apk"
        final_apks+=("$final_apk")
        echo "  -> $detected APK: $final_apk"
    done
    for abi in $abis; do
        case " $produced_abis " in
            *" $abi "*) ;;
            *) fail "Gradle did not produce an APK for requested ABI $abi (produced: ${produced_abis:-none})." ;;
        esac
    done

    say 7 "Verifying the Android file bridge and signature in the built APKs..."
    local index
    for index in "${!final_apks[@]}"; do
        verify_apk_signature "${final_apks[$index]}"
        verify_android_bridge "$APP" "${built_apks[$index]}"
    done

    # Drop a legacy universal APK from an older local build for this version.
    if [[ "$MODE" == "release" ]]; then
        rm -f "$ROOT/output/$APP-$APP_VERSION.apk"
    else
        rm -f "$ROOT/output/$APP-$APP_VERSION-debug.apk"
    fi

    say 8 "Build succeeded."
    echo "App: $TITLE"
    echo "Mode: $MODE"
    for final_apk in "${final_apks[@]}"; do
        echo "APK: $final_apk"
        echo "Size: $(du -h "$final_apk" | awk '{print $1}')"
        echo "SHA-256: $(sha256sum "$final_apk" | awk '{print $1}')"
    done
    echo "Log: $ROOT/$LOG"
    echo
    echo "This is a locally signed build. Keep keys/artcraft-builder.jks for compatible future updates."
    echo "Public distribution should use a separately managed signing key."
}

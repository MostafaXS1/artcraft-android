#!/usr/bin/env bash
# Vendoring and crate patching orchestration for ArtCraft Android.
# Extracted from lib/build-common.sh as part of modularization (issue #73).

vendor_dependencies() {
    local src_dir="$ROOT/$SRC"

    # egui-winit
    echo "Vendoring the Android-compatible egui-winit for $TITLE (system clipboard via JNI)..."
    mkdir -p "$src_dir/vendor"
    if [[ "$APP" == "subcraft" || "$APP" == "tracedraw" || "$APP" == "picassosuite" || "$APP" == "earthcraft" || "$APP" == "mapcraft" || "$APP" == "transit" || "$APP" == "papercraft" || "$APP" == "pixelcraft" || "$APP" == "clothcraft" ]]; then
        rm -rf "$src_dir/vendor/egui-winit"
        cp -a "$ROOT/vendor/egui-winit-0.36" "$src_dir/vendor/egui-winit"
    elif [[ "$APP" == "ferrite" ]]; then
        rm -rf "$src_dir/vendor/egui-winit"
        cp -a "$ROOT/vendor/egui-winit-0.34" "$src_dir/vendor/egui-winit"
    elif [[ "$APP" == "solidcraft" || "$APP" == "pcbcraft" || "$APP" == "fieldcraft" || "$APP" == "rustgis" || "$APP" == "rustytex" || "$APP" == "coiman-mobile" || "$APP" == "bimcraft" ]]; then
        # BIMCraft v1.0 ships its own patched egui-winit 0.38 (round_borderless) in vendor/egui-winit.
        echo "Skipping builder egui-winit copy for $APP (handled by prepare.sh / upstream vendor)"
    else
        rm -rf "$src_dir/vendor/egui-winit"
        cp -a "$ROOT/vendor/egui-winit" "$src_dir/vendor/egui-winit"
    fi
    if [[ "$APP" == "solidcraft" || "$APP" == "pcbcraft" || "$APP" == "fieldcraft" || "$APP" == "rustgis" || "$APP" == "rustytex" || "$APP" == "coiman-mobile" || "$APP" == "bimcraft" ]]; then
        echo "Skipping egui patching for $APP (handled by prepare.sh)"
    else
        python3 "$ROOT/lib/cargo_patches.py" patch-crates-io "$src_dir/Cargo.toml" egui-winit auto "https://github.com/storytold/egui.git"
    fi

    # rfd
    if grep -rqE '\brfd::' "$src_dir"/crates/*/src "$src_dir"/apps/*/src 2>/dev/null || grep -qE '^\s*rfd\s*=' "$src_dir/Cargo.toml" 2>/dev/null || grep -qE '^name = "rfd"' "$src_dir/Cargo.lock" 2>/dev/null || grep -rqE '\brfd\b' "$ROOT/adapters/$APP" 2>/dev/null; then
        local rfd_vendor_dir="$ROOT/vendor/rfd"
        if python3 - "$src_dir" <<'PY'
import pathlib, re, sys

src = pathlib.Path(sys.argv[1])
manifests = [src / "Cargo.toml"]
for pattern in ("crates/*/Cargo.toml", "apps/*/Cargo.toml", "*/Cargo.toml"):
    manifests.extend(src.glob(pattern))
for manifest in manifests:
    if not manifest.is_file():
        continue
    try:
        text = manifest.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        continue
    for line in text.splitlines():
        stripped = line.strip()
        if re.match(r"^rfd\s*=", stripped) and re.search(r'0\.18(?:\.|\b|["\'])', stripped):
            sys.exit(0)
lock = src / "Cargo.lock"
if lock.is_file():
    for block in lock.read_text(encoding="utf-8", errors="ignore").split("[[package]]"):
        if re.search(r'^\s*name\s*=\s*"rfd"\s*$', block, re.M) and re.search(r'^\s*version\s*=\s*"0\.18\.', block, re.M):
            sys.exit(0)
sys.exit(1)
PY
        then
            rfd_vendor_dir="$ROOT/vendor/rfd-0.18"
            echo "Selecting the vendored rfd 0.18 Android backend for $TITLE"
        fi
        echo "Vendoring an Android-compatible rfd for $TITLE (native file dialogs route through SAF)..."
        mkdir -p "$src_dir/vendor"
        rm -rf "$src_dir/vendor/rfd"
        cp -a "$rfd_vendor_dir" "$src_dir/vendor/rfd"
        python3 "$ROOT/lib/cargo_patches.py" patch-crates-io "$src_dir/Cargo.toml" rfd "vendor/rfd"
    fi

    # trash
    if grep -qE '^name = "trash"' "$src_dir/Cargo.lock" 2>/dev/null || grep -rqE '^\s*trash\s*=' "$src_dir"/Cargo.toml "$src_dir"/crates/*/Cargo.toml 2>/dev/null; then
        echo "Vendoring an Android-compatible trash for $TITLE (the system trash is refused)..."
        mkdir -p "$src_dir/vendor"
        rm -rf "$src_dir/vendor/trash"
        cp -a "$ROOT/vendor/trash" "$src_dir/vendor/trash"
        python3 "$ROOT/lib/cargo_patches.py" patch-crates-io "$src_dir/Cargo.toml" trash "vendor/trash"
    fi

    # display-info
    if grep -qE '^name = "display-info"' "$src_dir/Cargo.lock" 2>/dev/null; then
        echo "Vendoring an Android-compatible display-info for $TITLE (no desktop Wayland/X11 linkage)..."
        mkdir -p "$src_dir/vendor"
        rm -rf "$src_dir/vendor/display-info"
        cp -a "$ROOT/vendor/display-info" "$src_dir/vendor/display-info"
        python3 "$ROOT/lib/cargo_patches.py" patch-crates-io "$src_dir/Cargo.toml" display-info "vendor/display-info"
    fi

    # arboard
    if grep -rqE '\barboard\b' "$src_dir"/crates "$src_dir"/apps "$src_dir"/src "$src_dir"/Cargo.lock "$src_dir"/Cargo.toml 2>/dev/null; then
        echo "Vendoring an Android-compatible arboard for $TITLE (clipboard access becomes a no-op)..."
        mkdir -p "$src_dir/vendor"
        rm -rf "$src_dir/vendor/arboard"
        cp -a "$ROOT/vendor/arboard" "$src_dir/vendor/arboard"
        python3 "$ROOT/lib/cargo_patches.py" patch-arboard "$src_dir/Cargo.toml" "$src_dir"
    fi

    # midir
    if [[ -d "$ROOT/vendor/midir" ]] && (grep -rqE '\bmidir\b' "$src_dir"/crates "$src_dir"/apps "$src_dir"/src 2>/dev/null || grep -qE '^\s*midir\s*=' "$src_dir/Cargo.toml" 2>/dev/null); then
        echo "Vendoring an Android-compatible midir for $TITLE (dummy MIDI backend)..."
        mkdir -p "$src_dir/vendor"
        rm -rf "$src_dir/vendor/midir"
        cp -a "$ROOT/vendor/midir" "$src_dir/vendor/midir"
        python3 "$ROOT/lib/cargo_patches.py" patch-crates-io "$src_dir/Cargo.toml" midir "vendor/midir"
    fi

    # rustls-platform-verifier
    if [[ -d "$ROOT/vendor/rustls-platform-verifier" ]] && (grep -rqE '\brustls-platform-verifier\b' "$src_dir/Cargo.lock" "$src_dir"/Cargo.toml 2>/dev/null); then
        echo "Vendoring an Android-compatible rustls-platform-verifier for $TITLE (WebPKI Mozilla root certs)..."
        mkdir -p "$src_dir/vendor"
        rm -rf "$src_dir/vendor/rustls-platform-verifier"
        cp -a "$ROOT/vendor/rustls-platform-verifier" "$src_dir/vendor/rustls-platform-verifier"
        python3 "$ROOT/lib/cargo_patches.py" patch-crates-io "$src_dir/Cargo.toml" rustls-platform-verifier "vendor/rustls-platform-verifier"
    fi

    # winit (coiman-mobile keeps upstream's winit 0.30.13 + its own IME/TypingView handling)
    if [[ "$APP" != "coiman-mobile" ]]; then
        echo "Vendoring the mouse/scroll-aware winit for $TITLE..."
        mkdir -p "$src_dir/vendor"
        if [[ -d "$src_dir/vendor/winit/src/platform_impl" ]]; then
            rm -rf "$src_dir/vendor/winit/src/platform_impl/android"
            cp -a "$ROOT/vendor/winit/src/platform_impl/android" "$src_dir/vendor/winit/src/platform_impl/android"
        else
            rm -rf "$src_dir/vendor/winit"
            cp -a "$ROOT/vendor/winit" "$src_dir/vendor/winit"
        fi

        python3 "$ROOT/lib/cargo_patches.py" patch-winit-ime "$src_dir"
    fi

    # egui_dock
    if [[ "$APP" != "coiman-mobile" ]] && grep -rqE '\begui_dock\b' "$src_dir"/crates/*/src "$src_dir"/apps/*/src 2>/dev/null; then
        mkdir -p "$src_dir/vendor"
        if [[ -d "$src_dir/vendor/egui_dock" ]]; then
            echo "Keeping upstream vendor/egui_dock for $TITLE..."
        else
            echo "Vendoring egui_dock against the vendored egui for $TITLE..."
            cp -a "$ROOT/vendor/egui_dock" "$src_dir/vendor/egui_dock"
        fi
        python3 "$ROOT/lib/cargo_patches.py" patch-egui-dock "$src_dir"
    fi

    # accesskit_winit in subcraft
    python3 "$ROOT/lib/cargo_patches.py" patch-subcraft-accesskit "$src_dir"
    if [[ "$APP" != "coiman-mobile" ]]; then
        python3 "$ROOT/lib/cargo_patches.py" patch-crates-io "$src_dir/Cargo.toml" winit "vendor/winit"
    fi

    # egui-wgpu
    echo "Vendoring the surface-fixing egui-wgpu for $TITLE..."
    if [[ ("$APP" == "solidcraft" || "$APP" == "fieldcraft" || "$APP" == "pcbcraft") && (-d "$src_dir/vendor/egui/crates/egui-wgpu" || -d "$src_dir/vendor/egui-wgpu") ]]; then
        local wgpu_target="$src_dir/vendor/egui/crates/egui-wgpu"
        [[ -d "$wgpu_target" ]] || wgpu_target="$src_dir/vendor/egui-wgpu"
        python3 "$ROOT/lib/cargo_patches.py" patch-egui-wgpu-surface "$wgpu_target"
    elif [[ "$APP" == "solidcraft" || "$APP" == "fieldcraft" || "$APP" == "pcbcraft" || "$APP" == "ferrite" || "$APP" == "rustgis" || "$APP" == "rustytex" || "$APP" == "vectorcraft" || "$APP" == "cadcraft" || "$APP" == "wordcraft" || "$APP" == "photocraft" || "$APP" == "materialcraft" || "$APP" == "coiman-mobile" || "$APP" == "anicraft" || "$APP" == "designcraft" || "$APP" == "effectcraft" || "$APP" == "lightcraft" || "$APP" == "bimcraft" ]]; then
        # VectorCraft/CadCraft/WordCraft/PhotoCraft/MaterialCraft/AniCraft/DesignCraft/EffectCraft/LightCraft:
        # upstream's own [patch] pins egui-wgpu to its storytold/egui
        # fork rev, the same rev as its eframe. Replacing it with the builder copy broke the
        # build when upstream bumped the fork rev (eframe gained has_surface / Option<f32>
        # expectations the crates.io copy does not have). AniCraft hit this on 2026-12-18
        # (run 50333661355): its [patch.crates-io] pins the whole egui family incl. eframe and
        # egui-wgpu to fork rev c81dc56; the builder redirect swapped egui-wgpu for the older
        # 0.37.0 copy and the fork's eframe failed with E0599 (has_surface / Option<f32>).
        # DesignCraft v0.23.0 and EffectCraft v0.27.0 hit the same API drift on 2026-12-22;
        # LightCraft (egui fork rev f911a07) hit it on 2026-12-25 (run 51723896040), also
        # expecting finish_screenshots / wait_for_screenshots / &mut screenshot_callbacks.
        echo "Skipping builder egui-wgpu copy for $APP (handled by prepare.sh / upstream patch)"

    elif [[ "$APP" == "subcraft" || "$APP" == "tracedraw" || "$APP" == "picassosuite" || "$APP" == "earthcraft" || "$APP" == "mapcraft" || "$APP" == "transit" || "$APP" == "papercraft" || "$APP" == "pixelcraft" || "$APP" == "clothcraft" ]]; then
        rm -rf "$src_dir/vendor/egui-wgpu"
        cp -a "$ROOT/vendor/egui-wgpu-0.36" "$src_dir/vendor/egui-wgpu"
    else
        rm -rf "$src_dir/vendor/egui-wgpu"
        cp -a "$ROOT/vendor/egui-wgpu" "$src_dir/vendor/egui-wgpu"
    fi

    if [[ "$APP" != "solidcraft" && "$APP" != "fieldcraft" && "$APP" != "pcbcraft" && "$APP" != "ferrite" && "$APP" != "rustgis" && "$APP" != "rustytex" && "$APP" != "vectorcraft" && "$APP" != "cadcraft" && "$APP" != "wordcraft" && "$APP" != "photocraft" && "$APP" != "materialcraft" && "$APP" != "coiman-mobile" && "$APP" != "anicraft" && "$APP" != "designcraft" && "$APP" != "effectcraft" && "$APP" != "bimcraft" && "$APP" != "lightcraft" ]]; then
        python3 "$ROOT/lib/cargo_patches.py" patch-crates-io "$src_dir/Cargo.toml" egui-wgpu "vendor/egui-wgpu" "https://github.com/storytold/egui.git"
    fi

    cargo update -p winit --manifest-path "$src_dir/Cargo.toml" 2>/dev/null || true

    # android-activity
    echo "Vendoring the ANR-safe android-activity glue for $TITLE..."
    rm -rf "$src_dir/vendor/android-activity"
    cp -a "$ROOT/vendor/android-activity" "$src_dir/vendor/android-activity"
    python3 "$ROOT/lib/cargo_patches.py" patch-crates-io "$src_dir/Cargo.toml" android-activity "vendor/android-activity"
    cargo update -p android-activity --manifest-path "$src_dir/Cargo.toml" 2>/dev/null || true

    # sys-locale
    if grep -rqE '\bsys_locale\b' "$src_dir"/crates/*/src "$src_dir"/apps/*/src 2>/dev/null || grep -qE '^\s*sys-locale\s*=' "$src_dir/Cargo.toml" 2>/dev/null || [[ "$APP" == "pubcraft" ]]; then
        echo "Vendoring an Android SELinux-safe sys-locale for $TITLE..."
        mkdir -p "$src_dir/vendor"
        rm -rf "$src_dir/vendor/sys-locale"
        cp -a "$ROOT/vendor/sys-locale" "$src_dir/vendor/sys-locale"
        python3 "$ROOT/lib/cargo_patches.py" patch-crates-io "$src_dir/Cargo.toml" sys-locale "vendor/sys-locale"
    fi

    # cleanup nested target/
    rm -rf "$src_dir/vendor"/*/target

    # ensure workspace dependencies
    python3 "$ROOT/lib/cargo_patches.py" ensure-workspace-deps "$src_dir" "$APP"

    # strip winit wayland features
    python3 "$ROOT/lib/cargo_patches.py" strip-winit-wayland "$src_dir"
}

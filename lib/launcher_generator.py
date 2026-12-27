#!/usr/bin/env python3
"""Generate NativeActivity launcher wrappers for ArtCraft apps.

Synthesizes Android NativeActivity launcher crates, Cargo manifests,
JNI bindings, SAF bridges, and Java Activities for ArtCraft applications.
Extracted from lib/build-common.sh as part of modularization (issue #73).
"""

from pathlib import Path
import re
import shutil
import sys
import tomllib

if len(sys.argv) < 10:
    print(
        "Usage: launcher_generator.py <root> <src> <app> <title> <target_sdk> <appname> <packagename> <appicon> <no_buttons>",
        file=sys.stderr,
    )
    sys.exit(1)


root, src_s, app, title, target_sdk, appname, packagename, appicon, no_buttons_str = sys.argv[1:10]
root, src = Path(root), Path(src_s)
if not src.is_absolute():
    src = root / src
no_buttons = no_buttons_str.lower() in ("true", "1", "yes")
text_bar_file = "mobile_text_bar_disabled.rs" if no_buttons else "mobile_text_bar.rs"
# Shared file-association table (Android open/share intent filters), also used by the adapter
# prepare scripts so every launcher advertises the same associations.
sys.path.insert(0, str(root / "lib"))
import file_associations
android_dir = src / "apps" / f"{app}-android"
marker = android_dir / ".artcraft-android-builder-generated"

# Bump this whenever the generated launcher template changes so stale wrappers (which live in the
# source checkout and would otherwise be preserved forever) are regenerated automatically instead
# of failing against a newer app API.
GENERATOR_VERSION = "101"

# Official Storytold suite apps use the fork's GPU canvas/compositor, GPU export and 3D renderers.
# Those features need Vulkan capabilities the Android GLES backend lacks or never converges on
# (GLES is kept as the per-app crash fallback). Community apps stay on the stable GLES backend.
OFFICIAL_STORYTOLD_APPS = (
    "photocraft",
    "vectorcraft",
    "filmcraft",
    "lightcraft",
    "pdfcraft",
    "effectcraft",
    "designcraft",
    "figcraft",
    "wordcraft",
    "soundcraft",
    "deckcraft",
    "cadcraft",
    "gridcraft",
    "materialcraft",
    "texturecraft",
    "anicraft",
)

# A complete adapter supplied by the user wins over auto-detection. This folder is maintained
# inside the builder, while its contents are copied into this source checkout.
custom = root / "adapters" / app
if (custom / "Cargo.toml").is_file() and (custom / "src" / "lib.rs").is_file():
    if android_dir.exists() and not marker.exists():
        raise SystemExit(f"Refusing to overwrite non-builder directory: {android_dir}")
    if android_dir.exists():
        shutil.rmtree(android_dir)
    shutil.copytree(custom, android_dir, ignore=shutil.ignore_patterns("README.md", ".git"))
    # Ship the shared Android system-font module alongside the adapter so its launcher can pull the
    # device's own fonts in (see templates/android/system_fonts.rs). Kept here rather than inside
    # each adapter so the one copy stays in step with the generator.
    shutil.copy2(root / "templates" / "android" / "system_fonts.rs", android_dir / "src" / "system_fonts.rs")
    if not (custom / "src" / "mcp_http.rs").is_file():
        shutil.copy2(root / "templates" / "android" / "mcp_http.rs", android_dir / "src" / "mcp_http.rs")
    shutil.copy2(root / "templates" / "android" / text_bar_file, android_dir / "src" / "mobile_text_bar.rs")
    shutil.copy2(root / "templates" / "android" / "touch_gestures.rs", android_dir / "src" / "touch_gestures.rs")
    shutil.copy2(root / "templates" / "android" / "gpu_fallback.rs", android_dir / "src" / "gpu_fallback.rs")
    shutil.copy2(root / "templates" / "android" / "perf_profile.rs", android_dir / "src" / "perf_profile.rs")
    shutil.copy2(root / "templates" / "android" / "virtual_trackpad.rs", android_dir / "src" / "virtual_trackpad.rs")
    if app in ("subcraft", "tracedraw", "picassosuite", "bimcraft", "earthcraft", "mapcraft", "transit", "anicraft", "papercraft", "ferrite", "pixelcraft", "clothcraft"):
        tg = android_dir / "src" / "touch_gestures.rs"
        if tg.is_file():
            tg.write_text(re.sub(r'(?m)^\s*source:\s*egui::MouseWheelSource::.*?\n', '', tg.read_text()))
    # The custom IME bridge is removed to allow egui native IME. Do not copy ime_bridge.rs
    # The adapter's launcher gets the same icons as the generated ones: density mipmaps plus the
    # API 26+ adaptive layers (see lib/app_icons.py). An adapter that ships its own `assets/app-icon`
    # seeds the app tree with it when the app has no icon of its own (SubCraft ships only a Windows
    # .ico), so the artwork comes from the adapter instead of another app's branding. Icon generation
    # is best-effort: an app with no usable artwork keeps the generic Android icon rather than
    # failing the whole build (like the PhotoCraft adapter's prepare.sh).
    import app_icons

    if (custom / "assets" / "app-icon").is_dir() and not (src / "assets" / "app-icon").is_dir():
        shutil.copytree(custom / "assets" / "app-icon", src / "assets" / "app-icon")
    try:
        app_icons.generate(src, app, android_dir / "res", Path(appicon) if appicon else None)
    except SystemExit as error:
        print(f"No icon could be generated for {app} ({error}); using a generic Android icon.")
        manifest = android_dir / "Cargo.toml"
        manifest.write_text("\n".join(
            line for line in manifest.read_text().splitlines() if not line.startswith("icon = ")
        ) + "\n")
    # Advertise the app's file associations (Android open/share intent filters) in the copied
    # manifest, from the same table the generated launchers use.
    file_associations.patch_cargo_toml(android_dir / "Cargo.toml", app)
    marker.write_text(f"{GENERATOR_VERSION}\nGenerated/copied by artcraft-android-builder; custom adapter.\n")
    print(f"Installed custom adapter from {custom}")
    raise SystemExit(0)

if android_dir.exists():
    if marker.is_file():
        if marker.read_text(errors="replace").splitlines()[:1] == [GENERATOR_VERSION]:
            print("Android launcher already generated; preserving it.")
            # The shared modules are refreshed even when the launcher itself is kept: they are
            # copied into it rather than generated, so a change to one of them (the system-font
            # bridge) has to reach the launcher that is already there. IME is handled natively by
            # Android's input method framework via NativeActivity — egui's TextEdit widgets
            # request the soft keyboard automatically, no bridge needed.
            for shared in ("system_fonts.rs", "mobile_text_bar.rs", "touch_gestures.rs", "gpu_fallback.rs", "perf_profile.rs", "virtual_trackpad.rs"):
                real_shared = text_bar_file if shared == "mobile_text_bar.rs" else shared
                src_shared = root / "templates" / "android" / real_shared
                dst_shared = android_dir / "src" / shared
                if src_shared.is_file() and dst_shared.parent.is_dir():
                    shutil.copy2(src_shared, dst_shared)
            if app in ("subcraft", "tracedraw", "picassosuite", "bimcraft", "earthcraft", "mapcraft", "transit", "anicraft", "papercraft", "ferrite", "pixelcraft", "clothcraft"):
                tg = android_dir / "src" / "touch_gestures.rs"
                if tg.is_file():
                    tg.write_text(re.sub(r'(?m)^\s*source:\s*egui::MouseWheelSource::.*?\n', '', tg.read_text()))
            raise SystemExit(0)
        print("Regenerating the Android launcher for this builder version.")
        shutil.rmtree(android_dir)
    else:
        raise SystemExit(f"Refusing to overwrite {android_dir}: it exists but is not marked as builder-generated. If this is your own adapter, place a complete adapter in adapters/{app}/ and move the directory manually first.")

root_manifest = src / "Cargo.toml"
if not root_manifest.is_file():
    raise SystemExit(f"No workspace Cargo.toml found in {src}")
try:
    ws = tomllib.loads(root_manifest.read_text())
except Exception as e:
    raise SystemExit(f"Cannot parse workspace Cargo.toml: {e}")
if "workspace" not in ws:
    raise SystemExit("Source root is not a Cargo workspace; a custom adapter is required.")
members = ws["workspace"].get("members", [])
if not any("apps/*" in m or m in (f"apps/{app}-android", f"apps/{app}-android/") for m in members):
    if (src / "apps").is_dir():
        manifest_text = root_manifest.read_text()
        m = re.search(r'(?ms)(members\s*=\s*\[)(.*?)(\])', manifest_text)
        if m:
            prefix, current, suffix = m.group(1), m.group(2), m.group(3)
            new_member = f"apps/{app}-android"
            if f'"{new_member}"' not in current and f"'{new_member}'" not in current:
                if '\n' in current:
                    new_current = current.rstrip() + f'\n    "{new_member}",\n'
                    manifest_text = manifest_text[:m.start()] + prefix + new_current + suffix + manifest_text[m.end():]
                else:
                    new_current = current.strip()
                    if new_current and not new_current.endswith(','):
                        new_current += ', '
                    elif new_current:
                        new_current += ' '
                    new_current += f'"{new_member}"'
                    manifest_text = manifest_text[:m.start()] + prefix + ' ' + new_current + ' ' + suffix + manifest_text[m.end():]
                root_manifest.write_text(manifest_text)
                ws = tomllib.loads(manifest_text)
                members = ws["workspace"].get("members", [])
                print(f"Added {new_member} to workspace members in Cargo.toml")
    if not any("apps/*" in m or m in (f"apps/{app}-android", f"apps/{app}-android/") for m in members):
        raise SystemExit("Workspace does not include apps/*; auto-add failed. Create a custom adapter or update the workspace members explicitly.")

engine_manifest = src / "crates" / "engine" / "Cargo.toml"
ui_manifest = src / "crates" / "ui-egui" / "Cargo.toml"
ui_src = src / "crates" / "ui-egui" / "src"
for p in (engine_manifest, ui_manifest, ui_src / "lib.rs"):
    if not p.exists():
        # The shared layout is what every app of the suite is expected to have. A checkout that
        # is missing it is far more often an interrupted clone than an app with a different
        # layout, so say which of the two it is instead of pointing at the adapter.
        crates = src / "crates"
        present = sorted(d.name for d in crates.iterdir() if d.is_dir()) if crates.is_dir() else []
        if len(present) < 5:
            raise SystemExit(
                f"The source checkout is incomplete: crates/ holds {len(present)} directories "
                f"({', '.join(present) if present else 'none'}) instead of the full workspace. "
                f"Move {src} aside and run the build again to re-clone it."
            )
        raise SystemExit(f"Expected shared engine/UI layout is missing: {p.relative_to(src)}. This app needs an app-specific adapter under adapters/{app}/.")

def pkg_name(path: Path) -> str:
    data = tomllib.loads(path.read_text())
    try:
        return data["package"]["name"]
    except KeyError as e:
        raise SystemExit(f"Manifest has no package.name: {path}") from e

engine_pkg = pkg_name(engine_manifest)
ui_pkg = pkg_name(ui_manifest)
ui_root = (ui_src / "lib.rs").read_text(errors="replace")
ui_text = "\n".join(p.read_text(errors="replace") for p in ui_src.rglob("*.rs"))
wordcraft_v20 = app == "wordcraft" and bool(re.search(r"pub\s+fn\s+frame_input\b", ui_text))
filmcraft_new_ctx = app == "filmcraft" and bool(re.search(r"pub\s+fn\s+new\s*\(\s*session\s*:\s*Session\s*,\s*ctx\s*:\s*&egui::Context", ui_text))
filmcraft_has_set_wgpu = app == "filmcraft" and bool(re.search(r"pub\s+fn\s+set_wgpu\b", ui_text))
_filmcraft_gpu_lib = src / "crates" / "gpu" / "src" / "lib.rs"
filmcraft_has_optional_features = (
    app == "filmcraft"
    and _filmcraft_gpu_lib.is_file()
    and bool(re.search(r"pub\s+fn\s+optional_features\b", _filmcraft_gpu_lib.read_text(errors="replace")))
)
materialcraft_has_gpu_attach = app == "materialcraft" and "pub fn attach_window_gpu" in ui_text
deckcraft_platform_new = app == "deckcraft" and bool(
    re.search(r"pub\s+fn\s+new\s*\(\s*ctx\s*:\s*&egui::Context\s*,\s*platform\s*:\s*Platform\s*\)", ui_text)
)
# `egui::Event::SystemTheme` exists in newer storytold/egui fork revs (e.g. b9770908, pinned by
# DeckCraft/CadCraft) but not in the older 6d518fc7 rev pinned by LightCraft/DesignCraft, which
# carries the theme only via `RawInput::system_theme`. Emitting the event line against 6d518fc7
# fails with E0599, so gate it on the pinned rev.
egui_has_system_theme_event = (
    "6d518fc799681571963842f95b55a6b68431b15a" not in root_manifest.read_text(errors="replace")
)
# CadCraft's upstream `main` Backend trait gained a required `agent_folders` method (answered via
# `cadcraft_mcp::live::folders_reply`); stable v0.21.0 has neither the method nor the `live` module.
# The cadcraft suites snippet below implements it unconditionally, which fails stable builds with
# E0407/E0433, so only emit it where the checked-out cadcraft-mcp actually declares both.
_cadcraft_mcp_backend = src / "crates" / "mcp" / "src" / "backend.rs"
_cadcraft_mcp_lib = src / "crates" / "mcp" / "src" / "lib.rs"
cadcraft_agent_folders = (
    app == "cadcraft"
    and _cadcraft_mcp_backend.is_file()
    and _cadcraft_mcp_lib.is_file()
    and "fn agent_folders" in _cadcraft_mcp_backend.read_text(errors="replace")
    and "pub mod live" in _cadcraft_mcp_lib.read_text(errors="replace")
)
has_craft_framework = (
    app in ("cadcraft", "deckcraft", "gridcraft")
    and bool(re.search(r"\bpub\s+mod\s+framework\b", ui_root))
    and bool(re.search(r"\bpub\s+fn\s+before_input\b", ui_text))
)

wordcraft_settings = (
    app == "wordcraft"
    and all(
        re.search(pattern, ui_text)
        for pattern in (
            r"pub fn with_host\b",
            r"pub fn with_settings\b",
            r"pub fn frame_input\b",
            r"pub fn legacy_ui_json_slots\b",
            r"pub fn lang_from_tag\b",
            r'"WORDCRAFT_LANGUAGE"',
        )
    )
)
wordcraft_file_dialog_api = bool(re.search(r"FileDialogRequest", ui_text))
wordcraft_islahi_recipe = wordcraft_v20 and (not wordcraft_settings or not wordcraft_file_dialog_api)
wordcraft_blank_pub = app == "wordcraft" and bool(
    re.search(
        r"pub fn blank_document",
        (src / "crates" / "engine" / "src" / "session" / "query.rs").read_text(errors="replace")
        if (src / "crates" / "engine" / "src" / "session" / "query.rs").is_file()
        else "",
    )
)
has_ime_pass_hooks = bool(re.search(r"\bpub\s+(?:use\s+[^;]*::|fn\s+)install_ime_pass_hooks\b", ui_text))
has_close_path = bool(re.search(r"\bpub\s+fn\s+close_path\b", ui_text))
has_deckcraft_recovery = (
    app == "deckcraft"
    and (src / "crates" / "engine" / "src" / "lib.rs").is_file()
    and "pub recovery_dir:" in (src / "crates" / "engine" / "src" / "lib.rs").read_text(errors="replace")
)
candidates = set()
for p in ui_src.rglob("*.rs"):
    if p.name.endswith(".rs"):
        text = p.read_text(errors="replace")
        candidates.update(re.findall(r"\bpub\s+(?:struct|enum)\s+([A-Za-z_][A-Za-z0-9]*App)\b", text))

# Most apps expose the conventional shape: a public `<Stem>App` built with
# `<App>::new(Session::new(), Services::default())` that implements `eframe::App` directly. A few
# differ in the constructor, in which crate defines the pieces, or in whether the type is the
# eframe app at all (their desktop `main.rs` wraps an inner type exposing `logic`/`ui`). Record those
# differences here so one launcher template still launches every app in the suite.
SPECIAL = {
    "filmcraft": {"app_type": "FilmcraftApp", "construct": "{app}::new(Session::default())"},
    "pdfcraft": {"construct": "{app}::new()"},
    "effectcraft": {"app_type": "EffectcraftApp", "construct": "{app}::new(effectcraft_host::session())"},
    "lightcraft": {"app_type": "LightcraftApp", "construct": "{app}::new(Session::new().with_fs(), Services::default())"},
    "figcraft": {"app_type": "FigApp", "construct": "{app}::new(Session::new(), Box::new(NoServices))"},
    "wordcraft": {
        "app_type": "WordApp",
        # Android starts at Word's File › Home start screen (Blank document, the templates and
        # Recent) instead of a blank document or the "The Open Studio Handbook" sample, which made
        # the app look like it had opened someone else's file. `WordApp::new` never shows the start
        # screen itself, so we call `start_screen()` after building the app (see `create_hook`).
        "construct": "{app}::new(Session::new({engine}::blank_document(&{engine}::Region::default())), Services::default())",
    },
    "soundcraft": {"app_type": "SoundApp", "construct": "{app}::new({engine}::Engine::default(), None, Services::default())"},
    "cadcraft": {"app_type": "CadApp", "construct": "{app}::new(Session::empty(), Services::default())"},
    "solidcraft": {"app_type": "SolveApp", "construct": "{app}::new(Session::default(), Services::default())"},
    "materialcraft": {"app_type": "MaterialCraftApp", "construct": "{app}::headless({engine}::sample_session(), {ui}::UiState::default())"},
    "texturecraft": {
        "app_type": "TextureCraftApp",
        "construct": "{app}::new(cc, {engine}::sample_session(1024, 256).expect(\"sample session\"))",
    },
}
spec = SPECIAL.get(app, {})

# Apps that can use the Android Storage Access Framework (SAF) through the builder-generated
# NativeActivity subclass + JNI bridge (see templates/android/). Each entry supplies the app's
# picker glue. Apps written for asynchronous pickers drive them from `saf_poll`; apps whose file
# API is synchronous use the blocking helpers below, which is safe because `android_main` runs on
# its own Rust thread, not the Java UI thread that shows the system picker. Apps with a full custom
# adapter (adapters/<app>/) take a different path and never reach here. The upstream app crates are
# never modified.
SYNC_SAF_IMPORTS = "use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};\nuse std::sync::Arc;"
SYNC_SAF_STATE = '''
pub type SafInbox = ();

#[derive(Default)]
pub struct SafState {
    next_id: AtomicU64,
    #[allow(dead_code)]
    pending_rfd: AtomicUsize,
    mirror: saf::SaveMirror,
}

pub fn saf_new_state() -> Arc<SafState> {
    Arc::new(SafState::default())
}

fn saf_next_id(state: &SafState) -> u64 {
    state.next_id.fetch_add(1, Ordering::Relaxed).wrapping_add(1)
}

/// Open the Android picker and block until the user answers. The picker runs on the Java UI thread
/// while `android_main` runs on its own thread, so waiting here does not freeze the UI. Empty on
/// cancel or error; `pick_blocking` has its own timeout so a stuck picker cannot hang the app.
fn saf_open_paths(bridge: &saf::Bridge, state: &SafState) -> Vec<String> {
    let id = saf_next_id(state);
    match bridge.pick_blocking(id, None, saf::PICK_TIMEOUT) {
        Ok(saf::PickAnswer::Paths(paths)) => {
            for path in &paths {
                state.mirror.track(id, path);
            }
            paths
        }
        Ok(saf::PickAnswer::Cancelled) => Vec::new(),
        Err(error) => {
            log::error!("Android open picker: {error}");
            Vec::new()
        }
    }
}

/// Save dialog: the staged app-private destination, watched so the app's own write is mirrored to
/// the chosen SAF document on the next frames.
fn saf_save_path(bridge: &saf::Bridge, state: &SafState, name: &str) -> Option<String> {
    let id = saf_next_id(state);
    match bridge.pick_blocking(id, Some(name), saf::PICK_TIMEOUT) {
        Ok(saf::PickAnswer::Paths(paths)) => {
            let path = paths.into_iter().next();
            if let Some(path) = &path {
                state.mirror.track(id, path);
            }
            path
        }
        Ok(saf::PickAnswer::Cancelled) => None,
        Err(error) => {
            log::error!("Android save picker: {error}");
            None
        }
    }
}

/// Folder dialog: a real directory path on the device's main storage (SAF folders elsewhere cannot
/// be mapped to one), or `None` when cancelled.
fn saf_folder_path(bridge: &saf::Bridge, state: &SafState) -> Option<String> {
    let id = saf_next_id(state);
    match bridge.pick_folder_blocking(id, saf::PICK_TIMEOUT) {
        Ok(saf::PickAnswer::Paths(paths)) => paths.into_iter().next(),
        Ok(saf::PickAnswer::Cancelled) => None,
        Err(error) => {
            log::error!("Android folder picker: {error}");
            None
        }
    }
}
'''
SYNC_SAF_POLL = '''
fn saf_poll(bridge: &saf::Bridge, state: &SafState, _inbox: &SafInbox) -> bool {
    state.mirror.sync(bridge)
}
'''
RFD_SAF_POLL = '''
fn saf_poll(bridge: &saf::Bridge, state: &SafState, _inbox: &SafInbox) -> bool {
    if state.pending_rfd.load(Ordering::Acquire) > 0 {
        for _ in 0..16 {
            let raw = match bridge.poll() {
                Ok(Some(raw)) => raw,
                Ok(None) => break,
                Err(error) => {
                    log::error!("Could not poll the Android file picker: {error}");
                    break;
                }
            };
            let _ = state.pending_rfd.fetch_update(Ordering::AcqRel, Ordering::Acquire, |n| Some(n.saturating_sub(1)));
            let value: serde_json::Value = match serde_json::from_str(&raw) {
                Ok(value) => value,
                Err(error) => {
                    log::error!("Ignoring a malformed Android picker result ({error}): {raw}");
                    continue;
                }
            };
            let Some(id) = value.get("id").and_then(serde_json::Value::as_u64) else { continue };
            let kind = value.get("kind").and_then(serde_json::Value::as_str).unwrap_or_default();
            let status = value.get("status").and_then(serde_json::Value::as_str).unwrap_or("error");
            let paths: Option<Vec<std::path::PathBuf>> = if status == "ok" {
                Some(saf::picker_paths(&value).into_iter().map(std::path::PathBuf::from).collect())
            } else {
                None
            };
            // The staged destination is written by the app itself; watch it so any writes are
            // mirrored to the chosen SAF document.
            if let Some(ref paths) = paths {
                for path in paths {
                    state.mirror.track(id, &path.to_string_lossy());
                }
            }
            rfd::artcraft_saf::deliver(id, paths);
        }
    }
    state.mirror.sync(bridge)
}
'''
RFD_SAF_SETUP = '''
    let launcher_bridge = saf_bridge.clone_ref();
    let launcher_state = std::sync::Arc::clone(&saf_state);
    rfd::artcraft_saf::install(std::sync::Arc::new(move |id, kind| {
        let started = match kind {
            rfd::artcraft_saf::Kind::Open { multiple } => launcher_bridge.request_open(id, multiple).is_ok(),
            rfd::artcraft_saf::Kind::Save(ref name) => launcher_bridge.request_save(id, name).is_ok(),
            rfd::artcraft_saf::Kind::Folder => launcher_bridge.request_folder(id).is_ok(),
        };
        if started {
            launcher_state.pending_rfd.fetch_add(1, std::sync::atomic::Ordering::AcqRel);
        }
    }));
    let blocking_bridge = saf_bridge.clone_ref();
    let blocking_state = std::sync::Arc::clone(&saf_state);
    rfd::artcraft_saf::install_blocking(std::sync::Arc::new(move |kind| {
        let id = saf_next_id(&blocking_state);
        let answer = match kind {
            rfd::artcraft_saf::Kind::Open { multiple } => {
                let answer = blocking_bridge.pick_open_blocking(id, multiple, saf::PICK_TIMEOUT);
                if let Ok(saf::PickAnswer::Paths(ref paths)) = answer {
                    for path in paths {
                        blocking_state.mirror.track(id, path);
                    }
                }
                answer
            }
            rfd::artcraft_saf::Kind::Save(ref name) => {
                let answer = blocking_bridge.pick_blocking(id, Some(name), saf::PICK_TIMEOUT);
                if let Ok(saf::PickAnswer::Paths(ref paths)) = answer {
                    if let Some(path) = paths.first() {
                        blocking_state.mirror.track(id, path);
                    }
                }
                answer
            }
            rfd::artcraft_saf::Kind::Folder => blocking_bridge.pick_folder_blocking(id, saf::PICK_TIMEOUT),
        };
        match answer {
            Ok(saf::PickAnswer::Paths(paths)) => Some(paths.into_iter().map(std::path::PathBuf::from).collect()),
            Ok(saf::PickAnswer::Cancelled) => None,
            Err(error) => {
                log::error!("File picker failed: {error}");
                None
            }
        }
    }));
'''
SAF_RECIPES = {
    "designcraft": {
        "activity": "DesignCraftActivity",
        "imports": SYNC_SAF_IMPORTS,
        "state": SYNC_SAF_STATE + '''
/// Write to the staged private path, then push it through SAF when it was a chosen save
/// destination (a plain private path is a no-op commit).
fn saf_write_and_commit(bridge: &saf::Bridge, path: &str, bytes: &[u8]) -> Result<(), String> {
    let target = std::path::Path::new(path);
    if let Some(parent) = target.parent().filter(|parent| !parent.as_os_str().is_empty()) {
        std::fs::create_dir_all(parent).map_err(|error| format!("Could not create {}: {error}", parent.display()))?;
    }
    std::fs::write(target, bytes).map_err(|error| format!("Could not write {}: {error}", target.display()))?;
    match bridge.commit(path)? {
        status if status == "NONE" || status == "OK" => Ok(()),
        status if status.starts_with("ERROR:") => Err(status.trim_start_matches("ERROR:").trim().to_owned()),
        status => Err(format!("Unexpected Android save result: {status}")),
    }
}
''',
        "services": '''
fn saf_services(bridge: saf::Bridge, _state: Arc<SafState>, _inbox: SafInbox) -> Services {
    let write_bridge = bridge.clone_ref();
    // DesignCraft v0.22+ routes Open, Place, Save, Export and New Library through `craft-dialogs`
    // (`rfd` + `show_file_dialogs`). Setting `open_async` or `download` enables the browser-download
    // path where `ask_save` skips the dialog and passes bare relative names like `"Library.dclib"`
    // directly to `atomic_write`, failing with `"Library.dclib is not writable"`.
    Services {
        read: Some(Box::new(|path: &str| std::fs::read(path).map_err(|error| format!("Could not read {path}: {error}")))),
        write: Some(Box::new(move |path: &str, bytes: &[u8]| saf_write_and_commit(&write_bridge, path, bytes))),
        open_in_background: true,
        ..Services::default()
    }
}
''',
        "setup": RFD_SAF_SETUP + "    let platform_services = saf_services(saf_bridge.clone_ref(), std::sync::Arc::clone(&saf_state), saf_inbox.clone());\n",
        "poll": RFD_SAF_POLL,
    },
    "deckcraft": {
        "activity": "DeckCraftActivity",
        "imports": "mod audio;\nuse deckcraft_ui_egui::{InboxEvent, InboxFile};\nuse std::collections::HashMap;\nuse std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};\nuse std::sync::{Arc, Mutex};",
        "state": '''
pub type SafInbox = deckcraft_ui_egui::Inbox;

#[derive(Default)]
pub struct SafState {
    next_id: AtomicU64,
    pending_opens: AtomicUsize,
    saves: Mutex<HashMap<u64, Vec<u8>>>,
    mirror: saf::SaveMirror,
}

pub fn saf_new_state() -> Arc<SafState> {
    Arc::new(SafState::default())
}

fn saf_next_id(state: &SafState) -> u64 {
    state.next_id.fetch_add(1, Ordering::Relaxed).wrapping_add(1)
}

/// Write to the staged private path, then push it through SAF when it was a chosen save
/// destination (a plain private path is a no-op commit).
fn saf_write_and_commit(bridge: &saf::Bridge, path: &str, bytes: &[u8]) -> Result<(), String> {
    let target = std::path::Path::new(path);
    if let Some(parent) = target.parent().filter(|parent| !parent.as_os_str().is_empty()) {
        std::fs::create_dir_all(parent).map_err(|error| format!("Could not create {}: {error}", parent.display()))?;
    }
    std::fs::write(target, bytes).map_err(|error| format!("Could not write {}: {error}", target.display()))?;
    match bridge.commit(path)? {
        status if status == "NONE" || status == "OK" => Ok(()),
        status if status.starts_with("ERROR:") => Err(status.trim_start_matches("ERROR:").trim().to_owned()),
        status => Err(format!("Unexpected Android save result: {status}")),
    }
}

/// Pick a file to open and block until the user answers. Safe because the SAF bridge makes a
/// frame-thread wait non-blocking for the JVM callbacks (`NonblockingCallbacks`), and the pick has
/// its own timeout. `None` on cancel or error; the path is the staged app-private copy.
fn saf_pick_open(bridge: &saf::Bridge, state: &SafState) -> Option<String> {
    let id = saf_next_id(state);
    match bridge.pick_blocking(id, None, saf::PICK_TIMEOUT) {
        Ok(saf::PickAnswer::Paths(paths)) => {
            if let Some(path) = paths.into_iter().next() {
                state.mirror.track(id, &path);
                Some(path)
            } else {
                None
            }
        }
        Ok(saf::PickAnswer::Cancelled) => None,
        Err(error) => {
            log::error!("Android open picker: {error}");
            None
        }
    }
}

/// Save dialog: the staged app-private destination, watched so the app's own write is mirrored to
/// the chosen SAF document on the next frames (DeckCraft's file API is path-based). `None` on
/// cancel.
fn saf_pick_save(bridge: &saf::Bridge, state: &SafState, name: &str) -> Option<String> {
    let id = saf_next_id(state);
    match bridge.pick_blocking(id, Some(name), saf::PICK_TIMEOUT) {
        Ok(saf::PickAnswer::Paths(paths)) => {
            let path = paths.into_iter().next();
            if let Some(path) = &path {
                state.mirror.track(id, path);
            }
            path
        }
        Ok(saf::PickAnswer::Cancelled) => None,
        Err(error) => {
            log::error!("Android save picker: {error}");
            None
        }
    }
}
''',
        "services": '''
fn saf_services(bridge: saf::Bridge, state: Arc<SafState>, inbox: SafInbox) -> Services {
    let open_bridge = bridge.clone_ref();
    let save_bridge = bridge.clone_ref();
    let write_bridge = bridge.clone_ref();
    let pick_open_bridge = bridge.clone_ref();
    let pick_save_bridge = bridge.clone_ref();
    let open_inbox = inbox.clone();
    let open_state = Arc::clone(&state);
    let save_state = Arc::clone(&state);
    let pick_open_state = Arc::clone(&state);
    let pick_save_state = Arc::clone(&state);
    Services {
        read: Some(Box::new(|path: &str| std::fs::read(path).map_err(|error| format!("Could not read {path}: {error}")))),
        write: Some(Box::new(move |path: &str, bytes: &[u8]| saf_write_and_commit(&write_bridge, path, bytes))),
        // Save As / Export use the synchronous `pick_save`, which Android never provided, so those
        // menu items were a silent no-op. The picker blocks on the frame thread, which the SAF
        // bridge makes safe (`NonblockingCallbacks`), exactly as EffectCraft does.
        pick_open: Some(Box::new(move |_purpose: &str| saf_pick_open(&pick_open_bridge, &pick_open_state))),
        pick_save: Some(Box::new(move |name: &str| saf_pick_save(&pick_save_bridge, &pick_save_state, name))),
        open_async: Some(Box::new(move |_purpose: &str, id: u64| {
            // DeckCraft hands us the request id it already tracks; echo it back on completion.
            if let Err(error) = open_bridge.request_open(id, false) {
                log::error!("Could not start the Android open picker: {error}");
                open_inbox.lock().unwrap_or_else(|error| error.into_inner()).push(InboxEvent::Cancelled { id });
            } else {
                open_state.pending_opens.fetch_add(1, Ordering::AcqRel);
            }
        })),
        download: Some(Box::new(move |name: &str, bytes: &[u8]| {
            let id = saf_next_id(&save_state);
            save_state.saves.lock().unwrap_or_else(|error| error.into_inner()).insert(id, bytes.to_vec());
            if let Err(error) = save_bridge.request_save(id, name) {
                log::error!("Could not start the Android save picker: {error}");
                save_state.saves.lock().unwrap_or_else(|error| error.into_inner()).remove(&id);
            }
        })),
        inbox: Some(inbox),
        // Media playback is clocked by the cpal output device (apps/deckcraft/src/audio.rs), exactly
        // as on the desktop; a backend that fails to initialise degrades to silent playback.
        audio_out: std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            Box::new(audio::CpalOut::default()) as Box<dyn deckcraft_media::AudioOut>
        })).ok(),
        ..Services::default()
    }
}
''',
        "poll": '''
fn saf_poll(bridge: &saf::Bridge, state: &SafState, inbox: &SafInbox) -> bool {
    let has_pending = state.pending_opens.load(Ordering::Acquire) > 0
        || !state.saves.lock().unwrap_or_else(|error| error.into_inner()).is_empty();
    if has_pending {
        for _ in 0..16 {
            let raw = match bridge.poll() {
                Ok(Some(raw)) => raw,
                Ok(None) => break,
                Err(error) => {
                    log::error!("Could not poll the Android file picker: {error}");
                    break;
                }
            };
            let value: serde_json::Value = match serde_json::from_str(&raw) {
                Ok(value) => value,
                Err(error) => {
                    log::error!("Ignoring a malformed Android picker result ({error}): {raw}");
                    continue;
                }
            };
            let Some(id) = value.get("id").and_then(serde_json::Value::as_u64) else { continue };
            let kind = value.get("kind").and_then(serde_json::Value::as_str).unwrap_or_default();
            let status = value.get("status").and_then(serde_json::Value::as_str).unwrap_or("error");
            if kind == "open" {
                let _ = state.pending_opens.fetch_update(Ordering::AcqRel, Ordering::Acquire, |n| Some(n.saturating_sub(1)));
            }
            match (kind, status) {
                ("open", "ok") => {
                    let paths: Vec<String> = value
                        .get("paths")
                        .and_then(serde_json::Value::as_array)
                        .into_iter()
                        .flatten()
                        .filter_map(|entry| entry.as_str().map(str::to_owned))
                        .collect();
                    for path in paths {
                        match std::fs::read(&path) {
                            Ok(bytes) => {
                                let name = std::path::Path::new(&path)
                                    .file_name()
                                    .map(|name| name.to_string_lossy().into_owned())
                                    .unwrap_or_else(|| "imported-file".to_owned());
                                inbox.lock().unwrap_or_else(|error| error.into_inner()).push(InboxEvent::File(InboxFile { id, name, bytes }));
                            }
                            Err(error) => log::error!("Could not read the picked file {path}: {error}"),
                        }
                    }
                }
                ("open", "cancel") => {
                    inbox.lock().unwrap_or_else(|error| error.into_inner()).push(InboxEvent::Cancelled { id });
                }
                ("save", "ok") => {
                    let bytes = state.saves.lock().unwrap_or_else(|error| error.into_inner()).remove(&id);
                    if let Some(bytes) = bytes {
                        match value.get("path").and_then(serde_json::Value::as_str) {
                            Some(path) => {
                                if let Err(error) = saf_write_and_commit(bridge, path, &bytes) {
                                    log::error!("Could not write the saved file: {error}");
                                }
                            }
                            None => log::error!("Android save picker returned no destination path"),
                        }
                    }
                }
                ("save", "cancel") => {
                    state.saves.lock().unwrap_or_else(|error| error.into_inner()).remove(&id);
                }
                _ => {
                    if kind == "open" {
                        inbox.lock().unwrap_or_else(|error| error.into_inner()).push(InboxEvent::Cancelled { id });
                    }
                    if let Some(message) = value.get("message").and_then(serde_json::Value::as_str) {
                        log::error!("Android file picker error: {message}");
                    }
                    state.saves.lock().unwrap_or_else(|error| error.into_inner()).remove(&id);
                }
            }
        }
    }
    // A save through `pick_save` is written by the app itself to the staged path; push it to the
    // chosen SAF document once the write lands.
    state.mirror.sync(bridge)
}
''',
    },
    "gridcraft": {
        "activity": "GridCraftActivity",
        "imports": "use std::collections::HashMap;\nuse std::sync::atomic::{AtomicU64, Ordering};\nuse std::sync::{Arc, Mutex};",
        "state": '''
pub type SafInbox = gridcraft_ui_egui::Inbox;

#[derive(Default)]
pub struct SafState {
    next_id: AtomicU64,
    /// Which inbox each open request should deliver to: the app's shared inbox for File › Open,
    /// or a dialog's private inbox for its picture picker.
    opens: Mutex<HashMap<u64, SafInbox>>,
    saves: Mutex<HashMap<u64, Vec<u8>>>,
    mirror: saf::SaveMirror,
}

pub fn saf_new_state() -> Arc<SafState> {
    Arc::new(SafState::default())
}

fn saf_next_id(state: &SafState) -> u64 {
    state.next_id.fetch_add(1, Ordering::Relaxed).wrapping_add(1)
}

/// Write to the staged private path, then push it through SAF when it was a chosen save
/// destination (a plain private path is a no-op commit).
fn saf_write_and_commit(bridge: &saf::Bridge, path: &str, bytes: &[u8]) -> Result<(), String> {
    let target = std::path::Path::new(path);
    if let Some(parent) = target.parent().filter(|parent| !parent.as_os_str().is_empty()) {
        std::fs::create_dir_all(parent).map_err(|error| format!("Could not create {}: {error}", parent.display()))?;
    }
    std::fs::write(target, bytes).map_err(|error| format!("Could not write {}: {error}", target.display()))?;
    match bridge.commit(path)? {
        status if status == "NONE" || status == "OK" => Ok(()),
        status if status.starts_with("ERROR:") => Err(status.trim_start_matches("ERROR:").trim().to_owned()),
        status => Err(format!("Unexpected Android save result: {status}")),
    }
}

/// Pick a file to open and block until the user answers. Safe because the SAF bridge makes a
/// frame-thread wait non-blocking for the JVM callbacks (`NonblockingCallbacks`), and the pick has
/// its own timeout. `None` on cancel or error; the path is the staged app-private copy.
fn saf_pick_open(bridge: &saf::Bridge, state: &SafState) -> Option<String> {
    let id = saf_next_id(state);
    match bridge.pick_blocking(id, None, saf::PICK_TIMEOUT) {
        Ok(saf::PickAnswer::Paths(paths)) => {
            if let Some(path) = paths.into_iter().next() {
                state.mirror.track(id, &path);
                Some(path)
            } else {
                None
            }
        }
        Ok(saf::PickAnswer::Cancelled) => None,
        Err(error) => {
            log::error!("Android open picker: {error}");
            None
        }
    }
}

/// Save dialog: the staged app-private destination, watched so the app's own write is mirrored to
/// the chosen SAF document on the next frames (GridCraft's file API is path-based). `None` on
/// cancel.
///
/// GridCraft's Save As hands over the bare title of a new workbook ("Book1") and adds the
/// ".xlsx" itself, but only after the picker has returned. Android would then create the
/// document without an extension, and the app would write "Book1.xlsx" beside the staged
/// copy: the document the user chose kept its bare name and stayed empty, because the write
/// went to a different file. Give the picker the name the app is going to write, so the
/// staged path is the path the app writes.
fn saf_pick_save(bridge: &saf::Bridge, state: &SafState, name: &str) -> Option<String> {
    let id = saf_next_id(state);
    let name = if !name.is_empty() && std::path::Path::new(name).extension().is_none() {
        format!("{name}.xlsx")
    } else {
        name.to_owned()
    };
    match bridge.pick_blocking(id, Some(&name), saf::PICK_TIMEOUT) {
        Ok(saf::PickAnswer::Paths(paths)) => {
            let path = paths.into_iter().next();
            if let Some(path) = &path {
                state.mirror.track(id, path);
            }
            path
        }
        Ok(saf::PickAnswer::Cancelled) => None,
        Err(error) => {
            log::error!("Android save picker: {error}");
            None
        }
    }
}
''',
        "services": '''
fn saf_services(bridge: saf::Bridge, state: Arc<SafState>, inbox: SafInbox) -> Services {
    let open_bridge = bridge.clone_ref();
    let picture_bridge = bridge.clone_ref();
    let save_bridge = bridge.clone_ref();
    let pick_open_bridge = bridge.clone_ref();
    let pick_save_bridge = bridge.clone_ref();
    let open_state = Arc::clone(&state);
    let picture_state = Arc::clone(&state);
    let save_state = Arc::clone(&state);
    let pick_open_state = Arc::clone(&state);
    let pick_save_state = Arc::clone(&state);
    let open_inbox = inbox.clone();
    let print_bridge = bridge.clone_ref();
    Services {
        // Android does not let an app enumerate printers: printer choice, paper, duplex, colour and
        // page range live in the system print dialog. Offer its one entry — named and defaulted so
        // File > Print's automatic selection settles on it and enables submission — and hand the
        // collated PDF to the Java print bridge, which stages it and opens that dialog. Without
        // these two, every File > Print said "Printing is unavailable here; export a PDF instead."
        printers: Some(Box::new(|| {
            let (tx, rx) = std::sync::mpsc::channel();
            let mut printer = gridcraft_ui_egui::printing::Printer::new("Android print system");
            printer.default = true;
            let _ = tx.send(vec![printer]);
            rx
        })),
        print_native: Some(Box::new(move |bytes: Vec<u8>, settings: gridcraft_ui_egui::printing::Settings| {
            let (tx, rx) = std::sync::mpsc::channel();
            let duplex_debug = format!("{:?}", settings.duplex).to_lowercase();
            let duplex_str = if duplex_debug.contains("long") {
                "long_edge"
            } else if duplex_debug.contains("short") {
                "short_edge"
            } else if duplex_debug.contains("off") {
                "off"
            } else {
                "default"
            };
            let options = serde_json::json!({
                "duplex": duplex_str,
                "grayscale": settings.grayscale,
                "copies": settings.copies,
            }).to_string();
            // Java answers inside this call ("OK", or the reason it failed); an empty receipt
            // renders as the clean "Print job submitted." message, as the desktop spooler would.
            let receipt = print_bridge
                .print_document_with_options("GridCraft", &bytes, &options)
                .and_then(|answer| {
                    if answer == "OK" {
                        Ok(String::new())
                    } else {
                        Err(answer)
                    }
                });
            let _ = tx.send(receipt);
            rx
        })),
        // Save As / Export use the synchronous `pick_save`, which Android never provided, so those
        // menu items were a silent no-op. The picker blocks on the frame thread, which the SAF
        // bridge makes safe (`NonblockingCallbacks`), exactly as EffectCraft does.
        pick_open: Some(Box::new(move || saf_pick_open(&pick_open_bridge, &pick_open_state))),
        pick_save: Some(Box::new(move |name: &str| saf_pick_save(&pick_save_bridge, &pick_save_state, name))),
        // GridCraft must use `pick_open` (not `open_async`) so `open_path(&path)` sets `d.path = Some(...)`
        // and subsequent `File > Save` overwrites the opened file instead of opening "Save As" (#222).
        open_async: None,
        pick_picture_async: Some(Box::new(move |target: SafInbox| {
            let id = saf_next_id(&picture_state);
            picture_state.opens.lock().unwrap_or_else(|error| error.into_inner()).insert(id, target);
            if let Err(error) = picture_bridge.request_open(id, false) {
                log::error!("Could not start the Android picture picker: {error}");
                picture_state.opens.lock().unwrap_or_else(|error| error.into_inner()).remove(&id);
            }
        })),
        download: Some(Box::new(move |name: &str, bytes: &[u8]| {
            let id = saf_next_id(&save_state);
            save_state.saves.lock().unwrap_or_else(|error| error.into_inner()).insert(id, bytes.to_vec());
            if let Err(error) = save_bridge.request_save(id, name) {
                log::error!("Could not start the Android save picker: {error}");
                save_state.saves.lock().unwrap_or_else(|error| error.into_inner()).remove(&id);
            }
        })),
        inbox: Some(inbox),
        ..Services::default()
    }
}
''',
        "poll": '''
fn saf_poll(bridge: &saf::Bridge, state: &SafState, _inbox: &SafInbox) -> bool {
    let has_pending = !state.opens.lock().unwrap_or_else(|error| error.into_inner()).is_empty()
        || !state.saves.lock().unwrap_or_else(|error| error.into_inner()).is_empty();
    if has_pending {
        for _ in 0..16 {
            let raw = match bridge.poll() {
                Ok(Some(raw)) => raw,
                Ok(None) => break,
                Err(error) => {
                    log::error!("Could not poll the Android file picker: {error}");
                    break;
                }
            };
            let value: serde_json::Value = match serde_json::from_str(&raw) {
                Ok(value) => value,
                Err(error) => {
                    log::error!("Ignoring a malformed Android picker result ({error}): {raw}");
                    continue;
                }
            };
            let Some(id) = value.get("id").and_then(serde_json::Value::as_u64) else { continue };
            let kind = value.get("kind").and_then(serde_json::Value::as_str).unwrap_or_default();
            let status = value.get("status").and_then(serde_json::Value::as_str).unwrap_or("error");
            match (kind, status) {
                ("open", "ok") => {
                    let target = state.opens.lock().unwrap_or_else(|error| error.into_inner()).remove(&id);
                    let paths: Vec<String> = value
                        .get("paths")
                        .and_then(serde_json::Value::as_array)
                        .into_iter()
                        .flatten()
                        .filter_map(|entry| entry.as_str().map(str::to_owned))
                        .collect();
                    if let Some(target) = target {
                        for path in paths {
                            match std::fs::read(&path) {
                                Ok(bytes) => {
                                    let name = std::path::Path::new(&path)
                                        .file_name()
                                        .map(|name| name.to_string_lossy().into_owned())
                                        .unwrap_or_else(|| "imported-file".to_owned());
                                    target.lock().unwrap_or_else(|error| error.into_inner()).push((name, bytes));
                                }
                                Err(error) => log::error!("Could not read the picked file {path}: {error}"),
                            }
                        }
                    }
                }
                ("open", "cancel") => {
                    state.opens.lock().unwrap_or_else(|error| error.into_inner()).remove(&id);
                }
                ("save", "ok") => {
                    let bytes = state.saves.lock().unwrap_or_else(|error| error.into_inner()).remove(&id);
                    if let Some(bytes) = bytes {
                        match value.get("path").and_then(serde_json::Value::as_str) {
                            Some(path) => {
                                if let Err(error) = saf_write_and_commit(bridge, path, &bytes) {
                                    log::error!("Could not write the saved file: {error}");
                                }
                            }
                            None => log::error!("Android save picker returned no destination path"),
                        }
                    }
                }
                ("save", "cancel") => {
                    state.saves.lock().unwrap_or_else(|error| error.into_inner()).remove(&id);
                }
                _ => {
                    if kind == "open" {
                        state.opens.lock().unwrap_or_else(|error| error.into_inner()).remove(&id);
                    }
                    if let Some(message) = value.get("message").and_then(serde_json::Value::as_str) {
                        log::error!("Android file picker error: {message}");
                    }
                    state.saves.lock().unwrap_or_else(|error| error.into_inner()).remove(&id);
                }
            }
        }
    }
    // A save through `pick_save` is written by the app itself to the staged path; push it to the
    // chosen SAF document once the write lands.
    state.mirror.sync(bridge)
}
''',
    },
    "wordcraft": {
        "activity": "WordCraftActivity",
        "imports": "use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};\nuse std::sync::Arc;",
        "post_construct": """    load_wordcraft_user_fonts(&android_app);
""",
        "state": '''
pub type SafInbox = wordcraft_ui_egui::Inbox;

#[derive(Default)]
pub struct SafState {
    next_id: AtomicU64,
    #[allow(dead_code)]
    pending_rfd: AtomicUsize,
    mirror: saf::SaveMirror,
}

static LAST_LOADED_FONT_STATE: std::sync::Mutex<Option<Vec<(std::path::PathBuf, u64, u64)>>> = std::sync::Mutex::new(None);

pub fn load_wordcraft_user_fonts(app: &AndroidApp) {
    let mut candidate_dirs: Vec<std::path::PathBuf> = Vec::new();

    // 1. Shared storage fonts folders
    for shared in ["/storage/emulated/0/Fonts", "/sdcard/Fonts"] {
        let p = std::path::PathBuf::from(shared);
        if p.is_dir() && !candidate_dirs.contains(&p) {
            candidate_dirs.push(p);
        }
    }

    // 2. App-private external data fonts folder (/storage/emulated/0/Android/data/com.anything.wordcraft/files/fonts)
    if let Some(base) = app_data_dir(app) {
        let p = base.join("fonts");
        let _ = std::fs::create_dir_all(&p);
        if !candidate_dirs.contains(&p) {
            candidate_dirs.push(p);
        }
    }

    // 3. Settings dir fonts folder (e.g. config/wordcraft/fonts)
    let settings_font_dir = wordcraft_control_key::settings_dir().map(|d| d.join("fonts"));
    if let Some(ref dir) = settings_font_dir {
        let _ = std::fs::create_dir_all(dir);
        if !candidate_dirs.contains(dir) {
            candidate_dirs.push(dir.clone());
        }
    }

    // Fingerprint candidate folders to avoid redundant reloads
    let current_state: Vec<(std::path::PathBuf, u64, u64)> = candidate_dirs
        .iter()
        .map(|d| {
            let entries = std::fs::read_dir(d).map(|rd| rd.flatten().count() as u64).unwrap_or(0);
            let modified = std::fs::metadata(d)
                .and_then(|m| m.modified())
                .ok()
                .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
                .map(|s| s.as_nanos() as u64)
                .unwrap_or(0);
            (d.clone(), entries, modified)
        })
        .collect();

    {
        let mut guard = LAST_LOADED_FONT_STATE.lock().unwrap_or_else(|e| e.into_inner());
        if guard.as_ref() == Some(&current_state) {
            return;
        }
        *guard = Some(current_state);
    }

    let db = wordcraft_fonts::FontDb::global();
    for dir in &candidate_dirs {
        if dir.is_dir() {
            let (loaded, skipped) = db.load_user_fonts(dir);
            if !loaded.is_empty() || !skipped.is_empty() {
                log::info!("WordCraft user fonts: {} loaded, {} skipped from {}", loaded.len(), skipped.len(), dir.display());
            }
        }
    }

    // Direct user_font_dir to the persistent writable folder so font.add saves there
    if let Some(ref dir) = settings_font_dir {
        db.load_user_fonts(dir);
    } else if let Some(base) = app_data_dir(app) {
        db.load_user_fonts(&base.join("fonts"));
    }

    let _ = db.load_system_fonts();
    wordcraft_engine::packs::use_font_store(true);
}

/// Show WordCraft's native file dialog without blocking the frame loop (#94, #511). WordCraft has
/// an asynchronous dialog API (`Services::file_dialog`) that exists for exactly this: the pick runs
/// on a worker thread and the app picks the answer up on a later frame (`poll_file_dialog`).
///
/// Blocking the frame thread instead is what broke Save As / Open / Export on Android: the frame
/// thread *is* the event-loop pump, so while it was parked the app never received Android's
/// `Suspended` lifecycle event and its wgpu surface was never torn down. On resume Android hands
/// over a new `ANativeWindow`, and recreating the surface for a window that still had a live
/// `VkSurfaceKHR` aborted the process with `AndroidSurface failed: ERROR_NATIVE_WINDOW_IN_USE_KHR`.
fn saf_file_dialog(
    bridge: saf::Bridge,
    state: Arc<SafState>,
    request: wordcraft_ui_egui::FileDialogRequest,
) -> std::sync::mpsc::Receiver<wordcraft_ui_egui::FileDialogAnswer> {
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let id = saf_next_id(&state);
        let is_folder = matches!(&request, wordcraft_ui_egui::FileDialogRequest::Folder { .. });
        let answer = if is_folder {
            bridge.pick_folder_blocking_worker(id, saf::PICK_TIMEOUT)
        } else {
            let save_name = match &request {
                // `..` and not a field list: the request has gained fields over time (the
                // folder the picker starts in, `dir`), and the launcher only cares about the
                // name, so it must not break when the source adds another one.
                wordcraft_ui_egui::FileDialogRequest::Save { name, .. } => Some(name.as_str()),
                // Every other request is an open; the catch-all keeps this working whether the
                // source has one open variant or several (`Open`, `OpenMany`).
                _ => None,
            };
            bridge.pick_blocking_worker(id, save_name, saf::PICK_TIMEOUT)
        };
        let answer = match answer {
            Ok(saf::PickAnswer::Paths(paths)) => {
                // WordCraft's file API is path-based: it writes the document itself, so watch the
                // staged destination and mirror any writes to the chosen SAF document later.
                if !is_folder {
                    for path in &paths {
                        state.mirror.track(id, path);
                    }
                }
                PICKED_PATHS
            }
            Ok(saf::PickAnswer::Cancelled) => PICK_CANCELLED,
            Err(error) => {
                log::error!("Android file picker: {error}");
                Err(error)
            }
        };
        let _ = tx.send(answer);
    });
    rx
}

pub fn saf_new_state() -> Arc<SafState> {
    wordcraft_engine::packs::use_font_store(true);
    Arc::new(SafState::default())
}

fn saf_next_id(state: &SafState) -> u64 {
    state.next_id.fetch_add(1, Ordering::Relaxed).wrapping_add(1)
}
''',
        "services": '''
fn saf_services(bridge: saf::Bridge, state: Arc<SafState>, inbox: SafInbox) -> Services {
    let print_bridge = bridge.clone_ref();
    let dialog_bridge = bridge.clone_ref();
    let dialog_state = Arc::clone(&state);
    Services {
        // Open / Save As / Export go through `ask_file`, which prefers this asynchronous dialog
        // (see `saf_file_dialog`): the pick runs off the frame thread, so the event loop keeps
        // pumping Android's lifecycle and the renderer swaps its surface safely around the picker.
        // A synchronous `pick_open`/`pick_save` here would park the frame thread and crash on a
        // surface that was never torn down (`ERROR_NATIVE_WINDOW_IN_USE_KHR`).
        file_dialog: Some(Box::new(move |request: wordcraft_ui_egui::FileDialogRequest| {
            saf_file_dialog(dialog_bridge.clone_ref(), Arc::clone(&dialog_state), request)
        })),
        // NOTE: no `open_async`. Every dialog — Open, Insert/Change Picture, Add Font, recipients,
        // Save As, Export, Print-to-PDF — goes through `file_dialog` above, so the app knows what
        // each picked file is for (`AfterPick`) and there is exactly one place that consumes picker
        // answers (the dialog's worker thread). `open_async` would answer through `inbox` instead,
        // competing with the worker for the same answer queue.
        //
        // NOTE: no `download` service. `download` is the browser's save mechanism: when it is set,
        // `file.save`/`file.saveAs`/`file.exportPdf`/`file.exportPng` ignore the picked path and
        // ask a second save dialog for the bytes, so exporting opened the picker twice (the first
        // destination stayed empty). Android saves like the desktop does — the engine writes to the
        // picked path and `SaveMirror` commits that staged file to the chosen SAF document — so the
        // path-based `file_dialog` above does the whole job with one dialog.
        // Android keeps printer choice inside the system print dialog: it reaches every printer
        // the device knows (Wi-Fi, network, cloud print services), not just ones an in-app list
        // could discover itself. Offer exactly that one entry — named and defaulted so File >
        // Print's auto-selection settles on it and enables submission — and the dialog the
        // submit opens does the real printer/paper/duplex/color/page-range picking.
        printers: Some(Box::new(|| {
            let (tx, rx) = std::sync::mpsc::channel();
            let _ = tx.send(vec![wordcraft_ui_egui::printing::Printer {
                name: "Android print system".to_owned(),
                label: "Android print system".to_owned(),
                default: true,
            }]);
            rx
        })),
        // The document arrives as a PDF WordCraft already collated (range and settings baked
        // in), so handing it straight to the system spooler is the whole job; Java answers
        // inside the same call, letting us report success or the reason for failure right
        // where the desktop spooler would have.
        print_native: Some(Box::new(move |bytes: Vec<u8>, settings: wordcraft_ui_egui::printing::Settings, _collate: bool, _options: Vec<(String, String)>| {
            let (tx, rx) = std::sync::mpsc::channel();
            let duplex_debug = format!("{:?}", settings.duplex).to_lowercase();
            let duplex_str = if duplex_debug.contains("long") {
                "long_edge"
            } else if duplex_debug.contains("short") {
                "short_edge"
            } else if duplex_debug.contains("off") {
                "off"
            } else {
                "default"
            };
            let options = serde_json::json!({
                "duplex": duplex_str,
                "grayscale": settings.grayscale,
                "copies": settings.copies,
            }).to_string();
            let receipt = print_bridge
                .print_document_with_options("WordCraft", &bytes, &options)
                .and_then(|answer| {
                    if answer == "OK" {
                        // Empty receipt renders as the clean "Print job submitted." message.
                        Ok(String::new())
                    } else {
                        Err(answer)
                    }
                });
            let _ = tx.send(receipt);
            rx
        })),
        templates_dir: wordcraft_control_key::settings_dir().map(|d| d.join("Templates")),
        inbox: Some(inbox),
        ..Services::default()
    }
}
''',
        "setup": RFD_SAF_SETUP + "    let platform_services = saf_services(saf_bridge.clone_ref(), std::sync::Arc::clone(&saf_state), saf_inbox.clone());\n",
        "poll": '''
fn saf_poll(bridge: &saf::Bridge, state: &SafState, _inbox: &SafInbox) -> bool {
    // Picker answers are consumed by the dialog's worker thread (`wait_answer_worker`), never here:
    // both would `poll()` the same queue and the frame could steal the answer the dialog is waiting
    // for. The frame only mirrors a finished path-based save to its chosen SAF document, once the
    // engine has written the staged file.
    state.mirror.sync(bridge)
}
''',
    },
    # ---- Synchronous file-dialog apps: the app asks for a path and continues at once. ----
    "effectcraft": {
        "activity": "EffectCraftActivity",
        "imports": "use effectcraft_ui_egui::Hooks;\nmod audio_out;\n" + SYNC_SAF_IMPORTS,
        "state": SYNC_SAF_STATE + '''
/// Open the picker allowing several files at once (imports take a list); empty on cancel or error.
fn saf_open_paths_many(bridge: &saf::Bridge, state: &SafState) -> Vec<String> {
    let id = saf_next_id(state);
    match bridge.pick_open_blocking(id, true, saf::PICK_TIMEOUT) {
        Ok(saf::PickAnswer::Paths(paths)) => paths,
        Ok(saf::PickAnswer::Cancelled) => Vec::new(),
        Err(error) => {
            log::error!("Android open picker: {error}");
            Vec::new()
        }
    }
}
''',
        "services": '''
/// Show a native file dialog without blocking the frame loop: the dialog runs on a worker thread
/// and answers through `done`, which the app may call from any thread. Blocking on the frame thread
/// instead stalls `AndroidApp::poll_events`, which Android's lifecycle callbacks wait on, so the
/// picker's `onPause` never returns and the system kills the app with an input-dispatch ANR;
/// `Hooks::file_dialog_async` exists for exactly this (#511).
fn saf_dialog_async(bridge: saf::Bridge, state: Arc<SafState>, dialog: effectcraft_ui_egui::FileDialog, done: effectcraft_ui_egui::DialogDone) {
    std::thread::spawn(move || {
        use effectcraft_ui_egui::FileDialog;
        let paths = match dialog {
            FileDialog::Open { many: true, .. } | FileDialog::Script { many: true, .. } => saf_open_paths_many(&bridge, &state),
            FileDialog::Open { .. } | FileDialog::OpenProject | FileDialog::Script { .. } => {
                saf_open_paths(&bridge, &state).into_iter().take(1).collect()
            }
            FileDialog::Folder | FileDialog::ScriptFolder { .. } => saf_folder_path(&bridge, &state).into_iter().collect(),
            FileDialog::Save { default, .. } | FileDialog::ScriptSave { default, .. } => saf_save_path(&bridge, &state, &default).into_iter().collect(),
        };
        done(Ok(paths));
    });
}

fn saf_hooks(bridge: saf::Bridge, state: Arc<SafState>, _inbox: SafInbox) -> Hooks {
    let dialog_bridge = bridge.clone_ref();
    let dialog_state = Arc::clone(&state);
    let files_bridge = bridge.clone_ref();
    let files_state = Arc::clone(&state);
    let folder_bridge = bridge.clone_ref();
    let folder_state = Arc::clone(&state);
    let project_bridge = bridge.clone_ref();
    let project_state = Arc::clone(&state);
    let save_bridge = bridge.clone_ref();
    let save_state = Arc::clone(&state);
    let save_file_bridge = bridge.clone_ref();
    let save_file_state = Arc::clone(&state);
    Hooks {
        file_dialog_async: Some(Box::new(move |dialog: effectcraft_ui_egui::FileDialog, done: effectcraft_ui_egui::DialogDone| saf_dialog_async(dialog_bridge.clone_ref(), Arc::clone(&dialog_state), dialog, done))),
        pick_files: Some(Box::new(move |_exts: &[&str]| saf_open_paths(&files_bridge, &files_state))),
        pick_folder: Some(Box::new(move || saf_folder_path(&folder_bridge, &folder_state))),
        pick_open_project: Some(Box::new(move || saf_open_paths(&project_bridge, &project_state).into_iter().next())),
        pick_save: Some(Box::new(move |name: &str| saf_save_path(&save_bridge, &save_state, name))),
        pick_save_file: Some(Box::new(move |default: &str, _ext: &str| saf_save_path(&save_file_bridge, &save_file_state, default))),
        ..Hooks::default()
    }
}
''',
        "poll": SYNC_SAF_POLL,
        "construct_expr": "EffectcraftApp::new(effectcraft_host::session())",
        "post_construct": "    inner.hooks = saf_hooks(saf_bridge.clone_ref(), std::sync::Arc::clone(&saf_state), saf_inbox.clone());\n    inner.hooks.audio_device = Some(Box::new(|out: &effectcraft_ui_egui::audio::AudioOutput| std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| audio_out::open(out))).ok().flatten()));\n    inner.hooks.audio_devices = Some(Box::new(|| std::panic::catch_unwind(std::panic::AssertUnwindSafe(audio_out::devices)).unwrap_or_default()));\n",
    },
    "filmcraft": {
        "activity": "FilmCraftActivity",
        "imports": "use filmcraft_ui_egui::HostHooks;\nmod audio;\n" + SYNC_SAF_IMPORTS,
        "state": SYNC_SAF_STATE,
        "services": '''
struct GpuFrameRenderer(filmcraft_gpu::ExportRenderer);

impl filmcraft_export::FrameRenderer for GpuFrameRenderer {
    fn render(
        &mut self,
        project: &filmcraft_project::Project,
        seq: filmcraft_project::ItemId,
        t: filmcraft_time::Tick,
        opts: filmcraft_render::RenderOptions,
        sources: &dyn filmcraft_render::SourceProvider,
    ) -> Option<filmcraft_render::Image> {
        self.0.render(project, seq, t, opts, sources)
    }

    fn caps(&self) -> filmcraft_render::plan::DeviceCaps {
        self.0.caps()
    }

    fn bind_surface(&mut self, window: *mut std::ffi::c_void, w: u32, h: u32) -> bool {
        self.0.bind_surface(window, w, h)
    }

    fn render_plan_to_surface(&mut self, plan: &filmcraft_render::plan::FramePlan) -> Option<bool> {
        self.0.render_plan_to_surface(plan)
    }

    fn render_to_surface(
        &mut self,
        project: &filmcraft_project::Project,
        seq: filmcraft_project::ItemId,
        t: filmcraft_time::Tick,
        opts: filmcraft_render::RenderOptions,
        sources: &dyn filmcraft_render::SourceProvider,
    ) -> Option<bool> {
        self.0.render_to_surface(project, seq, t, opts, sources)
    }

    fn render_rgba8(
        &mut self,
        project: &filmcraft_project::Project,
        seq: filmcraft_project::ItemId,
        t: filmcraft_time::Tick,
        opts: filmcraft_render::RenderOptions,
        sources: &dyn filmcraft_render::SourceProvider,
    ) -> Option<(usize, usize, Vec<u8>)> {
        self.0.render_rgba8(project, seq, t, opts, sources)
    }
}

/// Show a native file dialog without blocking the frame loop: the app gets the receiver, keeps
/// running its frames and runs the continuation once this worker thread answers. Blocking on the
/// frame thread instead stalls `AndroidApp::poll_events`, which Android's lifecycle callbacks wait
/// on, so the picker's `onPause` never returns and the system kills the app with an input-dispatch
/// ANR (native_dialogs.rs exists for exactly this; see its module docs).
fn saf_dialog_async(bridge: saf::Bridge, state: Arc<SafState>, dialog: filmcraft_ui_egui::native_dialogs::FileDialog) -> std::sync::mpsc::Receiver<Vec<String>> {
    let (sender, receiver) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        use filmcraft_ui_egui::native_dialogs::FileDialog;
        let paths = match dialog {
            FileDialog::OpenFiles { .. } => saf_open_paths(&bridge, &state),
            FileDialog::OpenFile { .. } | FileDialog::OpenProject | FileDialog::Relink { .. } => {
                saf_open_paths(&bridge, &state).into_iter().take(1).collect()
            }
            FileDialog::SaveProject { name } => saf_save_path(&bridge, &state, &name).into_iter().collect(),
            FileDialog::SaveAs { name, .. } => saf_save_path(&bridge, &state, &name).into_iter().collect(),
            FileDialog::Folder { .. } => saf_folder_path(&bridge, &state).into_iter().collect(),
        };
        // Sending fails only when the app dropped the dialog meanwhile, so the answer is moot.
        let _ = sender.send(paths);
    });
    receiver
}

fn saf_hooks(bridge: saf::Bridge, state: Arc<SafState>, _inbox: SafInbox) -> HostHooks {
    let dialog_bridge = bridge.clone_ref();
    let dialog_state = Arc::clone(&state);
    let files_bridge = bridge.clone_ref();
    let files_state = Arc::clone(&state);
    let folder_bridge = bridge.clone_ref();
    let folder_state = Arc::clone(&state);
    let folder_at_bridge = bridge.clone_ref();
    let folder_at_state = Arc::clone(&state);
    let project_bridge = bridge.clone_ref();
    let project_state = Arc::clone(&state);
    let save_bridge = bridge.clone_ref();
    let save_state = Arc::clone(&state);
    let save_as_bridge = bridge.clone_ref();
    let save_as_state = Arc::clone(&state);
    let open_file_bridge = bridge.clone_ref();
    let open_file_state = Arc::clone(&state);
    HostHooks {
        run_dialog: Some(Box::new(move |dialog: filmcraft_ui_egui::native_dialogs::FileDialog| saf_dialog_async(dialog_bridge.clone_ref(), Arc::clone(&dialog_state), dialog))),
        pick_files: Some(Box::new(move |_exts: &[&str]| saf_open_paths(&files_bridge, &files_state))),
        pick_folder: Some(Box::new(move || saf_folder_path(&folder_bridge, &folder_state))),
        pick_folder_at: Some(Box::new(move |_start: &str| saf_folder_path(&folder_at_bridge, &folder_at_state))),
        pick_open_project: Some(Box::new(move || saf_open_paths(&project_bridge, &project_state).into_iter().next())),
        pick_save: Some(Box::new(move |name: &str| saf_save_path(&save_bridge, &save_state, name))),
        pick_save_as: Some(Box::new(move |_filter: &str, _exts: &[&str], name: &str| saf_save_path(&save_as_bridge, &save_as_state, name))),
        pick_open_file: Some(Box::new(move |_filter: &str, _exts: &[&str]| saf_open_paths(&open_file_bridge, &open_file_state).into_iter().next())),
        ..HostHooks::default()
    }
}
''',
        "poll": SYNC_SAF_POLL,
        "setup": (
            "    filmcraft_platform::register();\n"
            "    filmcraft_export::register_frame_renderer(|| {\n"
            "        filmcraft_gpu::ExportRenderer::new().map(|r| Box::new(GpuFrameRenderer(r)) as Box<dyn filmcraft_export::FrameRenderer>)\n"
            "    });\n"
        ),
        "construct_expr": "FilmcraftApp::new(Session::default())",
        "post_construct": "    inner.hooks = saf_hooks(saf_bridge.clone_ref(), std::sync::Arc::clone(&saf_state), saf_inbox.clone());\n    inner.audio = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| Box::new(audio::CpalOut::new()) as Box<dyn filmcraft_ui_egui::AudioOut>)).ok();\n",
    },
    "lightcraft": {
        "activity": "LightCraftActivity",
        "imports": SYNC_SAF_IMPORTS,
        "state": SYNC_SAF_STATE + '''
/// Write to the staged private path, then push it through SAF when it was a chosen destination
/// (an ordinary private path commits nothing). LightCraft writes exports through `Services::write`.
fn saf_write_and_commit(bridge: &saf::Bridge, path: &str, bytes: &[u8]) -> Result<(), String> {
    let target = std::path::Path::new(path);
    if let Some(parent) = target.parent().filter(|parent| !parent.as_os_str().is_empty()) {
        std::fs::create_dir_all(parent).map_err(|error| format!("Could not create {}: {error}", parent.display()))?;
    }
    std::fs::write(target, bytes).map_err(|error| format!("Could not write {}: {error}", target.display()))?;
    match bridge.commit(path)? {
        status if status == "NONE" || status == "OK" => Ok(()),
        status if status.starts_with("ERROR:") => Err(status.trim_start_matches("ERROR:").trim().to_owned()),
        status => Err(format!("Unexpected Android save result: {status}")),
    }
}

/// Open the picker allowing several files at once (imports take a list); empty on cancel or error.
fn saf_open_paths_many(bridge: &saf::Bridge, state: &SafState) -> Vec<String> {
    let id = saf_next_id(state);
    match bridge.pick_open_blocking(id, true, saf::PICK_TIMEOUT) {
        Ok(saf::PickAnswer::Paths(paths)) => {
            for path in &paths {
                state.mirror.track(id, path);
            }
            paths
        }
        Ok(saf::PickAnswer::Cancelled) => Vec::new(),
        Err(error) => {
            log::error!("Android open picker: {error}");
            Vec::new()
        }
    }
}
''',
        "services": '''
/// Start the picker for a command's dialog off the UI thread and answer through a channel, which
/// the app polls (`lightcraft_ui_egui::pick` was written for exactly this, #191). Blocking the
/// frame thread instead stalls `AndroidApp::poll_events`, which Android's lifecycle callbacks wait
/// on, so the picker's `onPause` never returns and the system kills the app with an input-dispatch
/// ANR.
fn saf_services(bridge: saf::Bridge, state: Arc<SafState>, _inbox: SafInbox) -> Services {
    let picker_bridge = bridge.clone_ref();
    let picker_state = Arc::clone(&state);
    let write_bridge = bridge.clone_ref();
    let files_bridge = bridge.clone_ref();
    let files_state = Arc::clone(&state);
    let denoise_bridge = bridge.clone_ref();
    let denoise_state = Arc::clone(&state);
    let model_bridge = bridge.clone_ref();
    let model_state = Arc::clone(&state);
    let presets_bridge = bridge.clone_ref();
    let presets_state = Arc::clone(&state);
    let tracklog_bridge = bridge.clone_ref();
    let tracklog_state = Arc::clone(&state);
    let display_bridge = bridge.clone_ref();
    let display_state = Arc::clone(&state);
    let keywords_bridge = bridge.clone_ref();
    let keywords_state = Arc::clone(&state);
    let curves_bridge = bridge.clone_ref();
    let curves_state = Arc::clone(&state);
    let catalog_bridge = bridge.clone_ref();
    let catalog_state = Arc::clone(&state);
    let folder_bridge = bridge.clone_ref();
    let folder_state = Arc::clone(&state);
    let save_preset_bridge = bridge.clone_ref();
    let save_preset_state = Arc::clone(&state);
    let save_keywords_bridge = bridge.clone_ref();
    let save_keywords_state = Arc::clone(&state);
    let save_curves_bridge = bridge.clone_ref();
    let save_curves_state = Arc::clone(&state);
    Services {
        picker: Some(Box::new(move |request: lightcraft_ui_egui::pick::PickRequest| {
            let bridge = picker_bridge.clone_ref();
            let state = Arc::clone(&picker_state);
            let (sender, receiver) = std::sync::mpsc::channel();
            std::thread::spawn(move || {
                use lightcraft_ui_egui::pick::PickKind;
                let paths = match request.kind {
                    PickKind::Files => saf_open_paths_many(&bridge, &state),
                    PickKind::File => saf_open_paths(&bridge, &state).into_iter().take(1).collect(),
                    PickKind::Folder => saf_folder_path(&bridge, &state).into_iter().collect(),
                    PickKind::Save => {
                        let name = request.file_name.clone().unwrap_or_default();
                        saf_save_path(&bridge, &state, &name).into_iter().collect()
                    }
                };
                let _ = sender.send(paths);
            });
            Ok(receiver)
        })),
        pick_files: Some(Box::new(move || saf_open_paths(&files_bridge, &files_state))),
        pick_denoise_model: Some(Box::new(move |_include_legacy: bool| saf_open_paths(&denoise_bridge, &denoise_state))),
        pick_model_file: Some(Box::new(move || saf_open_paths(&model_bridge, &model_state))),
        pick_preset_files: Some(Box::new(move || saf_open_paths(&presets_bridge, &presets_state))),
        pick_tracklog: Some(Box::new(move || saf_open_paths(&tracklog_bridge, &tracklog_state))),
        pick_display_profile: Some(Box::new(move || saf_open_paths(&display_bridge, &display_state))),
        pick_keyword_list: Some(Box::new(move || saf_open_paths(&keywords_bridge, &keywords_state))),
        pick_curve_preset_files: Some(Box::new(move || saf_open_paths(&curves_bridge, &curves_state))),
        pick_lightroom_catalog: Some(Box::new(move || saf_folder_path(&catalog_bridge, &catalog_state))),
        pick_folder: Some(Box::new(move || saf_folder_path(&folder_bridge, &folder_state))),
        save_preset_file: Some(Box::new(move |name: &str| saf_save_path(&save_preset_bridge, &save_preset_state, name))),
        save_keyword_list: Some(Box::new(move |name: &str| saf_save_path(&save_keywords_bridge, &save_keywords_state, name))),
        save_curve_preset_file: Some(Box::new(move |name: &str| saf_save_path(&save_curves_bridge, &save_curves_state, name))),
        write: Some(Box::new(move |path: &str, bytes: &[u8]| saf_write_and_commit(&write_bridge, path, bytes))),
        ..Services::default()
    }
}
''',
        "poll": SYNC_SAF_POLL,
    },
    "cadcraft": {
        "activity": "CadCraftActivity",
        # Staged working copies under media/: drop one when the app lets go of it and no view is
        # showing the drawing.
        "recent_paths": "self.inner.ui.recent_files.clone()",
        "open_paths": "self.inner.session.docs.iter().filter_map(|d| d.path.clone()).collect::<Vec<_>>()",
        "imports": SYNC_SAF_IMPORTS,
        "state": SYNC_SAF_STATE,
        "services": '''
fn saf_services(bridge: saf::Bridge, state: Arc<SafState>, _inbox: SafInbox) -> Services {
    let open_bridge = bridge.clone_ref();
    let open_state = Arc::clone(&state);
    let save_bridge = bridge.clone_ref();
    let save_state = Arc::clone(&state);
    Services {
        pick_open: Some(Box::new(move || saf_open_paths(&open_bridge, &open_state).into_iter().next())),
        pick_save: Some(Box::new(move |name: &str| saf_save_path(&save_bridge, &save_state, name))),
        ..Services::default()
    }
}
''',
        "poll": SYNC_SAF_POLL,
    },
    "soundcraft": {
        "activity": "SoundCraftActivity",
        # SoundCraft's Services::pick_open/pick_save/pick_folder take/return PathBuf/&Path,
        # not String/&str like the generic SAF glue.
        "imports": SYNC_SAF_IMPORTS + "\nuse std::path::{Path, PathBuf};",
        "state": SYNC_SAF_STATE,
        "services": '''
fn saf_services(bridge: saf::Bridge, state: Arc<SafState>, _inbox: SafInbox) -> Services {
    let open_bridge = bridge.clone_ref();
    let open_state = Arc::clone(&state);
    let save_bridge = bridge.clone_ref();
    let save_state = Arc::clone(&state);
    let folder_bridge = bridge.clone_ref();
    let folder_state = Arc::clone(&state);
    Services {
        pick_open: Some(Box::new(move |_title: &str, _exts: &[&str]| saf_open_paths(&open_bridge, &open_state).into_iter().next().map(PathBuf::from))),
        pick_open_many: None,
        pick_save: Some(Box::new(move |_title: &str, name: &Path| saf_save_path(&save_bridge, &save_state, name.to_str().unwrap_or_default()).map(PathBuf::from))),
        pick_folder: Some(Box::new(move |_title: &Path| saf_folder_path(&folder_bridge, &folder_state).map(PathBuf::from))),
        at_exit: None,
    }
}
''',
        "poll": SYNC_SAF_POLL,
    },
    # ---- rfd-driven apps: pdfcraft, materialcraft, texturecraft call rfd directly (no Services to inject). ----
    # The vendored rfd's Android backend routes its async and sync pickers through rfd::artcraft_saf,
    # which the launcher below drives: the launcher's per-frame poll delivers the system picker's answer.
    "pdfcraft": {
        "activity": "PdfCraftActivity",
        # Staged working copies under media/: drop one when the app lets go of it (Clear Recent, a
        # per-entry ×, or the capped list aging it out) and no tab is showing the document.
        "recent_paths": "self.inner.recent.iter().map(|r| r.path.clone()).collect::<Vec<_>>()",
        "open_paths": "self.inner.views.iter().filter_map(|v| self.inner.session.get(v.id).and_then(|d| d.path.clone())).collect::<Vec<_>>()",
        "imports": SYNC_SAF_IMPORTS,
        "state": SYNC_SAF_STATE,
        "services": "",
        "poll": RFD_SAF_POLL,
        "setup": RFD_SAF_SETUP,
        "construct_expr": "PdfCraftApp::new(&cc.egui_ctx)",
        "post_construct": """    let print_bridge = saf_bridge.clone_ref();
    inner.printer_source = Some(std::sync::Arc::new(|| vec![
        pdfcraft_engine::print::spool::Printer {
            name: "Android print system".to_owned(),
            default: true,
            two_sided: None,
            description: "System print spooler".to_owned(),
        }
    ]));
    let spool_bridge = saf_bridge.clone_ref();
    inner.spooler = Some(std::sync::Arc::new(move |bytes: &[u8], job: &pdfcraft_engine::print::spool::Job| {
        let name = if job.title.is_empty() { "PdfCraft" } else { &job.title };
        let duplex_debug = format!("{:?}", job.duplex).to_lowercase();
        let duplex_str = if duplex_debug.contains("long") {
            "long_edge"
        } else if duplex_debug.contains("short") {
            "short_edge"
        } else if duplex_debug.contains("off") {
            "off"
        } else {
            "default"
        };
        let options = serde_json::json!({
            "duplex": duplex_str,
            "grayscale": job.grayscale,
            "copies": job.copies,
        }).to_string();
        spool_bridge.print_document_with_options(name, bytes, &options).and_then(|answer| {
            if answer == "OK" {
                Ok(String::new())
            } else {
                Err(answer)
            }
        })
    }));
    inner.print_handler = Some(std::sync::Arc::new(move |title: &str, bytes: &[u8]| {
        print_bridge.print_document(title, bytes).and_then(|answer| {
            if answer == "OK" {
                Ok(String::new())
            } else {
                Err(answer)
            }
        })
    }));
""",
    },
    # ---- figcraft: a Services trait (not a struct) injected as Box<dyn Services>. ----
    # figcraft's Services::pick_open/pick_save/pick_folder return DialogFuture (async futures),
    # not plain Option<PathBuf>. Rewrite the sync form to async.
    "figcraft": {
        "activity": "FigCraftActivity",
        "imports": "use figcraft_ui_egui::{DialogFuture, Services};\nuse std::pin::Pin;\n" + SYNC_SAF_IMPORTS,
        "state": SYNC_SAF_STATE,
        "services": '''
struct SafServices {
    bridge: saf::Bridge,
    state: Arc<SafState>,
    app: AndroidApp,
}

impl SafServices {
    fn new(bridge: saf::Bridge, state: Arc<SafState>, _inbox: SafInbox, app: AndroidApp) -> Self {
        Self { bridge, state, app }
    }
}

impl Services for SafServices {
    fn pick_open(&mut self, _title: &str, _exts: &[&str]) -> DialogFuture {
        let bridge = self.bridge.clone_ref();
        let state = Arc::clone(&self.state);
        Box::pin(async move {
            saf_open_paths(&bridge, &state).into_iter().next().map(std::path::PathBuf::from)
        })
    }
    fn pick_save(&mut self, _title: &str, name: &str, _exts: &[&str]) -> DialogFuture {
        let bridge = self.bridge.clone_ref();
        let state = Arc::clone(&self.state);
        let name = name.to_owned();
        Box::pin(async move {
            saf_save_path(&bridge, &state, &name).map(std::path::PathBuf::from)
        })
    }
    fn pick_folder(&mut self, _title: &str) -> DialogFuture {
        let bridge = self.bridge.clone_ref();
        let state = Arc::clone(&self.state);
        Box::pin(async move {
            saf_folder_path(&bridge, &state).map(std::path::PathBuf::from)
        })
    }
    fn clipboard_get_text(&mut self) -> Option<String> {
        let t = android_clipboard_get(&self.app);
        if t.is_empty() { None } else { Some(t) }
    }
    fn clipboard_get_html(&mut self) -> Option<String> {
        android_clipboard_get_html(&self.app)
    }
    fn clipboard_set_text(&mut self, s: &str) {
        android_clipboard_set(&self.app, s);
    }
    fn open_url(&mut self, url: &str) {
        #[cfg(target_os = "android")]
        egui_winit::open_url::open_url(url);
    }
}
''',
        "poll": SYNC_SAF_POLL,
        "construct_expr": "FigApp::new(Session::new(), Box::new(SafServices::new(saf_bridge.clone_ref(), std::sync::Arc::clone(&saf_state), saf_inbox.clone(), android_app.clone())))",
    },
    "solidcraft": {
        "activity": "SolidCraftActivity",
        "imports": "use std::pin::Pin;\n" + SYNC_SAF_IMPORTS,
        "state": SYNC_SAF_STATE,
        "services": '''
fn saf_services(bridge: saf::Bridge, state: Arc<SafState>, _inbox: SafInbox) -> Services {
    let open_bridge = bridge.clone_ref();
    let open_state = Arc::clone(&state);
    let save_bridge = bridge.clone_ref();
    let save_state = Arc::clone(&state);
    let file_bridge = bridge.clone_ref();
    let file_state = Arc::clone(&state);
    Services {
        pick_open: Some(Box::new(move |_filters| {
            let bridge = open_bridge.clone_ref();
            let state = Arc::clone(&open_state);
            Box::pin(async move {
                saf_open_paths(&bridge, &state).into_iter().next()
            })
        })),
        pick_save: Some(Box::new(move |name: &str, _exts: &[&str]| {
            let bridge = save_bridge.clone_ref();
            let state = Arc::clone(&save_state);
            let name = name.to_owned();
            Box::pin(async move {
                saf_save_path(&bridge, &state, &name)
            })
        })),
        pick_file: Some(Box::new(move |_label: &str, _exts: &[&str]| {
            let bridge = file_bridge.clone_ref();
            let state = Arc::clone(&file_state);
            Box::pin(async move {
                saf_open_paths(&bridge, &state).into_iter().next()
            })
        })),
        ..Services::default()
    }
}
''',
        "poll": SYNC_SAF_POLL,
    },
    "materialcraft": {
        "activity": "MaterialCraftActivity",
        "recent_paths": "self.inner.ui.recent.clone()",
        "open_paths": "self.inner.session.path.clone().into_iter().collect::<Vec<_>>()",
        "imports": SYNC_SAF_IMPORTS,
        "state": SYNC_SAF_STATE,
        "services": "",
        "poll": RFD_SAF_POLL,
        "setup": RFD_SAF_SETUP,
        "construct_expr": "MaterialCraftApp::headless(materialcraft_engine::sample_session(), materialcraft_ui_egui::UiState::default())",
    },
    "texturecraft": {
        "activity": "TextureCraftActivity",
        "recent_paths": "self.inner.ui.recent.clone()",
        "open_paths": "self.inner.session.path.clone().into_iter().collect::<Vec<_>>()",
        "imports": SYNC_SAF_IMPORTS,
        "state": SYNC_SAF_STATE,
        "services": "",
        "poll": RFD_SAF_POLL,
        "setup": RFD_SAF_SETUP,
        "construct_expr": "TextureCraftApp::new(cc, texturecraft_engine::sample_session(1024, 256).expect(\"sample session\"))",
    },
}

if deckcraft_platform_new:
    SAF_RECIPES["deckcraft"] = {
        "activity": "DeckCraftActivity",
        "imports": "mod audio;\nuse std::collections::HashMap;\nuse std::path::{Path, PathBuf};\nuse std::sync::atomic::{AtomicU64, Ordering};\nuse std::sync::{Arc, Mutex, MutexGuard};",
        "state": '''
pub type SafInbox = ();

#[derive(Default)]
pub struct SafState {
    next_id: AtomicU64,
    mirror: saf::SaveMirror,
    pending: Mutex<HashMap<u64, craft::host::PendingPick>>,
    answers: Mutex<HashMap<u64, craft::host::Picked>>,
    saves: Mutex<HashMap<u64, Vec<u8>>>,
    last_folders: Mutex<HashMap<String, PathBuf>>,
}

pub fn saf_new_state() -> Arc<SafState> {
    Arc::new(SafState::default())
}

fn saf_next_id(state: &SafState) -> u64 {
    state.next_id.fetch_add(1, Ordering::Relaxed).wrapping_add(1)
}

fn saf_lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(|error| error.into_inner())
}

fn saf_write_file(path: &Path, bytes: &[u8]) -> Result<(), String> {
    if let Some(parent) = path.parent().filter(|parent| !parent.as_os_str().is_empty()) {
        std::fs::create_dir_all(parent).map_err(|error| error.to_string())?;
    }
    std::fs::write(path, bytes).map_err(|error| error.to_string())
}

fn saf_write_and_commit(bridge: &saf::Bridge, path: &Path, bytes: &[u8]) -> Result<(), String> {
    saf_write_file(path, bytes)?;
    match bridge.commit(&path.to_string_lossy())? {
        status if status == "NONE" || status == "OK" => Ok(()),
        status if status.starts_with("ERROR:") => Err(status.trim_start_matches("ERROR:").trim().to_owned()),
        status => Err(format!("Unexpected Android save result: {status}")),
    }
}
''',
        "services": '''
fn deck_data_dir(app: &AndroidApp) -> Option<PathBuf> {
    if let Some(path) = app.external_data_path() {
        let text = path.to_string_lossy();
        if text.contains("/Android/data/") {
            let media = PathBuf::from(text.replace("/Android/data/", "/Android/media/"));
            let _ = std::fs::create_dir_all(&media);
            return Some(media);
        }
        return Some(path);
    }
    app.internal_data_path()
}

struct DeckAndroidFiles {
    bridge: saf::Bridge,
    state: Arc<SafState>,
}

impl DeckAndroidFiles {
    fn new(bridge: saf::Bridge, state: Arc<SafState>) -> Self {
        Self { bridge, state }
    }

    fn launch(&self, request: craft::host::PickRequest, bytes: Option<Vec<u8>>) -> u64 {
        let id = saf_next_id(&self.state);
        if let Some(bytes) = bytes {
            saf_lock(&self.state.saves).insert(id, bytes);
        }
        saf_lock(&self.state.pending).insert(id, craft::host::PendingPick { request: request.clone(), sheet: false });
        let result = match request.kind {
            craft::host::PickKind::Open => self.bridge.request_open(id, false),
            craft::host::PickKind::OpenMany => self.bridge.request_open(id, true),
            craft::host::PickKind::Folder => self.bridge.request_folder(id),
            craft::host::PickKind::Save => {
                let name = request
                    .file_name
                    .as_deref()
                    .filter(|name| !name.trim().is_empty())
                    .map(str::to_owned)
                    .unwrap_or_else(|| {
                        let ext = request.suggested_extension.as_deref().unwrap_or("deckcraft");
                        format!("Presentation.{ext}")
                    });
                self.bridge.request_save(id, &name)
            }
        };
        if let Err(error) = result {
            saf_lock(&self.state.pending).remove(&id);
            saf_lock(&self.state.saves).remove(&id);
            saf_lock(&self.state.answers).insert(
                id,
                craft::host::Picked::Unavailable(format!("Could not start the Android file picker: {error}")),
            );
        }
        id
    }
}

impl craft::host::Files for DeckAndroidFiles {
    fn pick(&self, request: craft::host::PickRequest) -> craft::host::PickId {
        craft::host::PickId(self.launch(request, None))
    }

    fn take_answer(&self, id: craft::host::PickId) -> Option<craft::host::Picked> {
        saf_lock(&self.state.answers).remove(&id.0)
    }

    fn forget(&self, id: craft::host::PickId) {
        saf_lock(&self.state.pending).remove(&id.0);
        saf_lock(&self.state.answers).remove(&id.0);
        saf_lock(&self.state.saves).remove(&id.0);
    }

    fn pending_pick(&self) -> Option<craft::host::PendingPick> {
        saf_lock(&self.state.pending).values().next().cloned()
    }

    fn read(&self, path: &Path) -> Result<Vec<u8>, craft::host::FileError> {
        std::fs::read(path).map_err(craft::host::FileError::from)
    }

    fn write(&self, path: &Path, bytes: &[u8], _intent: craft::host::WriteIntent) -> Result<bool, craft::host::FileError> {
        saf_write_and_commit(&self.bridge, path, bytes)
            .map(|()| false)
            .map_err(craft::host::FileError::Other)
    }

    fn exists(&self, path: &Path) -> bool {
        path.exists()
    }

    fn last_folder(&self, purpose: &str) -> Option<PathBuf> {
        saf_lock(&self.state.last_folders).get(purpose).cloned()
    }

    fn save(&self, request: craft::host::PickRequest, bytes: Vec<u8>) -> craft::host::PickId {
        craft::host::PickId(self.launch(request, Some(bytes)))
    }

    fn can_pick(&self) -> bool {
        true
    }

    fn browser_saves(&self) -> bool {
        false
    }
}

struct DeckAndroidClipboard {
    app: AndroidApp,
}

impl craft::platform::clipboard::ClipboardBackend for DeckAndroidClipboard {
    fn write(&mut self, flavors: &[craft::platform::clipboard::Flavor]) -> Result<usize, craft::platform::clipboard::ClipboardError> {
        use craft::platform::clipboard::{ClipboardError, HTML, TEXT};
        if flavors.is_empty() {
            android_clipboard_set(&self.app, "");
            return Ok(0);
        }
        let text_entry = flavors
            .iter()
            .enumerate()
            .find(|(_, f)| f.mime == TEXT)
            .and_then(|(i, f)| std::str::from_utf8(&f.data).ok().map(|s| (i, s)));
        let html_entry = flavors
            .iter()
            .enumerate()
            .find(|(_, f)| f.mime == HTML)
            .and_then(|(i, f)| std::str::from_utf8(&f.data).ok().map(|s| (i, s)));
        match (text_entry, html_entry) {
            (Some((ti, text)), Some((_, html))) if !html.is_empty() => {
                if !android_clipboard_set_html(&self.app, text, html) {
                    android_clipboard_set(&self.app, text);
                }
                Ok(ti)
            }
            (None, Some((hi, html))) if !html.is_empty() => {
                if android_clipboard_set_html(&self.app, html, html) {
                    Ok(hi)
                } else {
                    Err(ClipboardError::Unavailable)
                }
            }
            (Some((ti, text)), _) => {
                android_clipboard_set(&self.app, text);
                Ok(ti)
            }
            _ => Err(ClipboardError::NoFormat),
        }
    }

    fn read(&mut self, mimes: &[&str], limit: u64) -> Result<Option<craft::platform::clipboard::Flavor>, craft::platform::clipboard::ClipboardError> {
        use craft::platform::clipboard::{ClipboardError, Flavor, HTML, TEXT};
        for &mime in mimes {
            if mime == HTML {
                if let Some(html) = android_clipboard_get_html(&self.app) {
                    if !html.is_empty() {
                        if html.len() as u64 > limit {
                            return Err(ClipboardError::TooLarge { limit });
                        }
                        return Ok(Some(Flavor::new(HTML, html.into_bytes())));
                    }
                }
            } else if mime == TEXT {
                let text = android_clipboard_get(&self.app);
                if !text.is_empty() {
                    if text.len() as u64 > limit {
                        return Err(ClipboardError::TooLarge { limit });
                    }
                    return Ok(Some(Flavor::text(&text)));
                }
            }
        }
        Ok(None)
    }

    fn read_image(&mut self, _limit: u64) -> Result<Option<craft::platform::clipboard::ClipboardImage>, craft::platform::clipboard::ClipboardError> {
        Ok(None)
    }

    fn read_files(&mut self, _limit: usize) -> Result<Option<Vec<PathBuf>>, craft::platform::clipboard::ClipboardError> {
        Ok(None)
    }

    fn has(&mut self, mimes: &[&str]) -> bool {
        use craft::platform::clipboard::{HTML, TEXT};
        for &mime in mimes {
            if mime == HTML && android_clipboard_get_html(&self.app).is_some_and(|h| !h.is_empty()) {
                return true;
            }
            if mime == TEXT && !android_clipboard_get(&self.app).is_empty() {
                return true;
            }
        }
        false
    }

    fn formats(&mut self) -> Vec<String> {
        use craft::platform::clipboard::{HTML, TEXT};
        let mut out = Vec::new();
        if android_clipboard_get_html(&self.app).is_some_and(|h| !h.is_empty()) {
            out.push(HTML.to_owned());
        }
        if !android_clipboard_get(&self.app).is_empty() {
            out.push(TEXT.to_owned());
        }
        out
    }
}

fn deck_platform(bridge: saf::Bridge, state: Arc<SafState>, app: AndroidApp) -> deckcraft_ui_egui::Platform {
    let (control_tx, control_rx) = std::sync::mpsc::channel();
    if let Ok(mut g) = CONTROL_TX.lock() {
        *g = Some(control_tx);
    }
    let system = craft::ui::runtime::env::SystemReader::unwatched();
    system.report_theme(
        if egui_winit::system_theme::system_theme() == Some(egui::Theme::Dark) {
            craft::platform::appearance::Theme::Dark
        } else {
            craft::platform::appearance::Theme::Light
        },
    );
    let install = craft::ui::InstallSpec::new(
        craft::host::target::ShellInfo::default(),
        Arc::new(craft::window::system::NoWindows),
    )
    .system(system)
    .app_id(deckcraft_ui_egui::os_window::app_id())
    .clipboard(craft::platform::clipboard::Clipboard::new(DeckAndroidClipboard { app: app.clone() }));
    let files = Arc::new(deckcraft_ui_egui::confined_files::ConfinedFiles::new(Arc::new(
        DeckAndroidFiles::new(bridge, state),
    )));
    let host = craft::host::Host::builder(craft::host::AppInfo {
        id: "deckcraft",
        name: deckcraft_ui_egui::os_window::name_for(deckcraft_ui_egui::os_window::identity()),
        version: env!("CARGO_PKG_VERSION"),
    })
    .files(files)
    .i18n(deckcraft_ui_egui::i18n::host_i18n())
    .build();
    let wake = craft::host::Wake::new(move || {
        if let Ok(g) = EGUI_CTX.lock() {
            if let Some(ctx) = g.as_ref() {
                ctx.request_repaint();
            }
        }
    });
    let (intake, _sender) = craft::platform::open::FileIntake::new(wake);
    let settings = deck_data_dir(&app)
        .map(|base| craft::settings::Location::Dir(base.join("config")))
        .unwrap_or(craft::settings::Location::Memory);
    let audio_out = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        Box::new(audio::CpalOut::default()) as Box<dyn deckcraft_media::AudioOut>
    }))
    .ok();
    deckcraft_ui_egui::Platform {
        install,
        host,
        settings,
        intake: Some(intake),
        audio_out,
        control: Some(craft::automation::control::ControlChannel::new(control_rx)),
        frame: craft::window::policy::Frame::Native,
        at_exit: None,
    }
}
''',
        "setup": "    let platform = deck_platform(saf_bridge.clone_ref(), std::sync::Arc::clone(&saf_state), android_app.clone());\n",
        "construct_expr": "SlideApp::new(&cc.egui_ctx, platform)?",
        "post_construct": """    // DeckCraft's own default appearance is Light; follow Android on first launch only.
    if let Some(base) = deck_data_dir(&android_app) {
        let marker = base.join("config").join("deckcraft_system_appearance");
        if !marker.exists() {
            inner.ui.brightness = if dark_mode {
                deckcraft_ui_egui::Brightness::Dark
            } else {
                deckcraft_ui_egui::Brightness::Light
            };
            let _ = std::fs::create_dir_all(&base);
            let _ = std::fs::write(marker, b"1");
        }
    }
""",
        "poll": '''
fn saf_poll(bridge: &saf::Bridge, state: &SafState, _inbox: &SafInbox) -> bool {
    for _ in 0..16 {
        let raw = match bridge.poll() {
            Ok(Some(raw)) => raw,
            Ok(None) => break,
            Err(error) => {
                log::error!("Could not poll the Android file picker: {error}");
                break;
            }
        };
        let value: serde_json::Value = match serde_json::from_str(&raw) {
            Ok(value) => value,
            Err(error) => {
                log::error!("Ignoring a malformed Android picker result ({error}): {raw}");
                continue;
            }
        };
        let Some(id) = value.get("id").and_then(serde_json::Value::as_u64) else { continue };
        let status = value.get("status").and_then(serde_json::Value::as_str).unwrap_or("error");
        let Some(pick) = saf_lock(&state.pending).remove(&id) else { continue };
        let bytes = saf_lock(&state.saves).remove(&id);
        let mut paths = if status == "ok" { saf::picker_paths(&value) } else { Vec::new() };
        if matches!(pick.request.kind, craft::host::PickKind::Open) {
            paths.truncate(1);
        }
        if !matches!(pick.request.kind, craft::host::PickKind::Folder) {
            for path in &paths {
                state.mirror.track(id, path);
            }
        }
        if let Some(parent) = paths.first().and_then(|path| Path::new(path).parent()) {
            saf_lock(&state.last_folders).insert(pick.request.purpose.clone(), parent.to_path_buf());
        }
        let mut picked = match status {
            "ok" if paths.is_empty() => craft::host::Picked::Cancelled,
            "ok" if matches!(pick.request.kind, craft::host::PickKind::Save) => {
                craft::host::Picked::Saved { path: PathBuf::from(&paths[0]), file_type: None }
            }
            "ok" => craft::host::Picked::Paths(paths.into_iter().map(PathBuf::from).collect()),
            "cancel" => craft::host::Picked::Cancelled,
            _ => craft::host::Picked::Failed(
                value.get("message").and_then(serde_json::Value::as_str).unwrap_or("the Android file picker failed").to_owned(),
            ),
        };
        if let (craft::host::Picked::Saved { path, .. }, Some(bytes)) = (&picked, bytes) {
            if let Err(error) = saf_write_file(path, &bytes) {
                picked = craft::host::Picked::Failed(error);
            }
        }
        saf_lock(&state.answers).insert(id, picked);
    }
    let picking = !saf_lock(&state.pending).is_empty();
    state.mirror.sync(bridge) || picking
}
''',
    }

if wordcraft_islahi_recipe:
    SAF_RECIPES["wordcraft"] = {
        "activity": "WordCraftActivity",
        "imports": (
            "use std::collections::HashMap;\n"
            "use std::path::{Path, PathBuf};\n"
            "use std::sync::atomic::{AtomicU64, Ordering};\n"
            "use std::sync::{Arc, Mutex};"
        ),
        "construct_expr": "wordcraft_android_build(cc, &android_app, &saf_bridge, &saf_state, dark_mode)",
        "state": '''
pub type SafInbox = ();

#[derive(Default)]
pub struct SafState {
    next_id: AtomicU64,
    mirror: saf::SaveMirror,
    pending: Mutex<HashMap<u64, craft::host::PendingPick>>,
    answers: Mutex<HashMap<u64, craft::host::Picked>>,
    saves: Mutex<HashMap<u64, Vec<u8>>>,
    last_folders: Mutex<HashMap<String, PathBuf>>,
}

static WORDCRAFT_SETTINGS: Mutex<Option<craft::settings::SharedSettings<wordcraft_ui_egui::prefs::Prefs>>> = Mutex::new(None);
static WORDCRAFT_SETTINGS_FROM_FILE: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
static WORDCRAFT_SPOOL: Mutex<Option<craft::print::spool::Spool>> = Mutex::new(None);
static LAST_LOADED_FONT_STATE: Mutex<Option<Vec<(PathBuf, u64, u64)>>> = Mutex::new(None);

fn font_dir_fingerprint(dir: &Path) -> (PathBuf, u64, u64) {
    let mut entries: u64 = 0;
    let mut latest_mtime: u64 = std::fs::metadata(dir)
        .and_then(|m| m.modified())
        .ok()
        .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
        .map(|s| s.as_nanos() as u64)
        .unwrap_or(0);
    if let Ok(rd) = std::fs::read_dir(dir) {
        for entry in rd.flatten() {
            entries = entries.saturating_add(1);
            let path = entry.path();
            if path.is_dir() {
                if let Ok(sub_rd) = std::fs::read_dir(&path) {
                    entries = entries.saturating_add(sub_rd.flatten().count() as u64);
                }
                if let Some(t) = std::fs::metadata(&path)
                    .and_then(|m| m.modified())
                    .ok()
                    .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
                    .map(|s| s.as_nanos() as u64)
                {
                    latest_mtime = latest_mtime.max(t);
                }
            }
        }
    }
    (dir.to_path_buf(), entries, latest_mtime)
}

pub fn load_wordcraft_user_fonts(app: &AndroidApp) {
    load_wordcraft_user_fonts_with_ctx(app, None);
}

pub fn load_wordcraft_user_fonts_with_ctx(app: &AndroidApp, ctx: Option<&egui::Context>) {
    let mut shared_dirs: Vec<PathBuf> = Vec::new();
    let mut private_dirs: Vec<PathBuf> = Vec::new();
    let mut seen_canon: std::collections::HashSet<PathBuf> = std::collections::HashSet::new();

    let mut push_unique = |list: &mut Vec<PathBuf>, dir: PathBuf| {
        let key = std::fs::canonicalize(&dir).unwrap_or_else(|_| dir.clone());
        if seen_canon.insert(key) {
            list.push(dir);
        }
    };

    // 1. Shared storage fonts folders (e.g. /storage/emulated/0/Fonts)
    for shared in ["/storage/emulated/0/Fonts", "/sdcard/Fonts"] {
        let p = PathBuf::from(shared);
        if p.is_dir() {
            push_unique(&mut shared_dirs, p);
        }
    }

    // 2. App-private external and internal user font folders
    if let Some(base) = app_data_dir(app) {
        let fonts = base.join("fonts");
        let _ = std::fs::create_dir_all(&fonts);
        push_unique(&mut private_dirs, fonts);
        let custom = base.join("custom-fonts");
        if custom.is_dir() {
            push_unique(&mut private_dirs, custom);
        }
    }
    if let Some(internal) = app.internal_data_path() {
        let custom = internal.join("custom-fonts");
        if custom.is_dir() {
            push_unique(&mut private_dirs, custom);
        }
    }

    // 3. Settings dir fonts folder (e.g. config/wordcraft/fonts) — writable Add Font… destination
    let settings_font_dir = wordcraft_control_key::settings_dir().map(|d| d.join("fonts"));
    if let Some(ref dir) = settings_font_dir {
        let _ = std::fs::create_dir_all(dir);
        push_unique(&mut private_dirs, dir.clone());
    }

    let mut all_dirs: Vec<PathBuf> = Vec::with_capacity(shared_dirs.len() + private_dirs.len());
    all_dirs.extend(shared_dirs.iter().cloned());
    all_dirs.extend(private_dirs.iter().cloned());

    // Fingerprint candidate folders to avoid redundant reloads on refocus, while still catching
    // newly granted All Files Access or fonts copied into /storage/emulated/0/Fonts.
    let current_state: Vec<(PathBuf, u64, u64)> = all_dirs.iter().map(|d| font_dir_fingerprint(d)).collect();

    {
        let mut guard = LAST_LOADED_FONT_STATE.lock().unwrap_or_else(|e| e.into_inner());
        if guard.as_ref() == Some(&current_state) {
            return;
        }
        *guard = Some(current_state);
    }

    // Register WordCraft's bundled faces + all Android user/external font folders into
    // craft::font_manager::Catalog::global(), which backs WordCraft v0.20+'s font dropdowns.
    static BUNDLED_CATALOG_INIT: std::sync::Once = std::sync::Once::new();
    let catalog = craft::font_manager::Catalog::global();
    BUNDLED_CATALOG_INIT.call_once(|| {
        for &bytes in wordcraft_fonts::bundled() {
            let _ = catalog.add_static(bytes, craft::font_manager::Source::Bundled);
        }
        for font in wordcraft_fonts::CRAFT_FONTS {
            let _ = catalog.add_static(font.bytes, craft::font_manager::Source::Bundled);
        }
    });
    catalog.set_app_dirs(all_dirs);

    // Load small app-private user font folders synchronously and point FontDb's writable user font
    // folder at settings_dir/fonts so `Add Font…` persists across restarts.
    let db = wordcraft_fonts::FontDb::global();
    for dir in &private_dirs {
        if dir.is_dir() {
            let (loaded, skipped) = db.load_user_fonts(dir);
            if !loaded.is_empty() || !skipped.is_empty() {
                log::info!("WordCraft user fonts: {} loaded, {} skipped from {}", loaded.len(), skipped.len(), dir.display());
            }
        }
    }
    if let Some(ref dir) = settings_font_dir {
        db.load_user_fonts(dir);
    } else if let Some(base) = app_data_dir(app) {
        db.load_user_fonts(&base.join("fonts"));
    }

    wordcraft_engine::packs::use_font_store(true);

    // Scan Android system fonts + /storage/emulated/0/Fonts lazily (header-only) into both FontDb
    // and craft::font_manager::Catalog on a background thread so startup and refocus never stall.
    let cat = Arc::clone(catalog);
    let repaint_ctx = ctx.cloned();
    if std::thread::Builder::new()
        .name("wordcraft-font-scan".into())
        .spawn(move || {
            system_fonts::refresh_font_links();
            let sys_faces = db.load_system_fonts();
            let cat_faces = cat.rescan();
            log::info!("WordCraft fonts indexed: {sys_faces} FontDb system faces, {cat_faces} Catalog faces");
            if let Some(c) = repaint_ctx {
                c.request_repaint();
            }
        })
        .is_err()
    {
        system_fonts::refresh_font_links();
        let _ = db.load_system_fonts();
        let _ = catalog.rescan();
    }
}

pub fn saf_new_state() -> Arc<SafState> {
    wordcraft_engine::packs::use_font_store(true);
    Arc::new(SafState::default())
}

fn saf_next_id(state: &SafState) -> u64 {
    state.next_id.fetch_add(1, Ordering::Relaxed).wrapping_add(1)
}

fn wordcraft_write_and_commit(bridge: &saf::Bridge, path: &Path, bytes: &[u8]) -> Result<(), String> {
    if let Some(parent) = path.parent().filter(|p| !p.as_os_str().is_empty()) {
        std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    std::fs::write(path, bytes).map_err(|e| e.to_string())?;
    let path_str = path.to_string_lossy();
    match bridge.commit(&path_str)? {
        status if status == "NONE" || status == "OK" => Ok(()),
        status => Err(status),
    }
}

/// Android SAF implementation of `craft::host::Files` for WordCraft v0.20+.
/// Launches non-blocking Android SAF pickers so the event loop stays alive around Activity pauses,
/// tracks staged paths in `SaveMirror` so path-based engine saves sync back to Android `content://`
/// URIs, and makes zero JNI calls on idle typing frames.
struct WordCraftAndroidFiles {
    bridge: saf::Bridge,
    state: Arc<SafState>,
}

impl WordCraftAndroidFiles {
    fn new(bridge: saf::Bridge, state: Arc<SafState>) -> Self {
        Self { bridge, state }
    }

    fn launch(&self, request: craft::host::PickRequest) -> u64 {
        let id = saf_next_id(&self.state);
        self.state
            .pending
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .insert(id, craft::host::PendingPick { request: request.clone(), sheet: false });
        let result = match request.kind {
            craft::host::PickKind::Open => self.bridge.request_open(id, false),
            craft::host::PickKind::OpenMany => self.bridge.request_open(id, true),
            craft::host::PickKind::Folder => self.bridge.request_folder(id),
            craft::host::PickKind::Save => {
                let name = request
                    .file_name
                    .as_deref()
                    .filter(|s| !s.is_empty())
                    .map(str::to_owned)
                    .unwrap_or_else(|| {
                        let ext = request.suggested_extension.as_deref().unwrap_or("docx");
                        format!("Document.{ext}")
                    });
                self.bridge.request_save(id, &name)
            }
        };
        if let Err(error) = result {
            self.state.pending.lock().unwrap_or_else(|e| e.into_inner()).remove(&id);
            self.state.answers.lock().unwrap_or_else(|e| e.into_inner()).insert(
                id,
                craft::host::Picked::Unavailable(format!("Could not start Android file picker: {error}")),
            );
        }
        id
    }
}

impl craft::host::Files for WordCraftAndroidFiles {
    fn pick(&self, request: craft::host::PickRequest) -> craft::host::PickId {
        craft::host::PickId(self.launch(request))
    }

    fn take_answer(&self, id: craft::host::PickId) -> Option<craft::host::Picked> {
        let answer = self.state.answers.lock().unwrap_or_else(|e| e.into_inner()).remove(&id.0);
        let bytes = self.state.saves.lock().unwrap_or_else(|e| e.into_inner()).remove(&id.0);
        if let (Some(craft::host::Picked::Saved { path, .. }), Some(bytes)) = (&answer, bytes) {
            if let Err(error) = wordcraft_write_and_commit(&self.bridge, path, &bytes) {
                log::error!("Failed to write saved document {path:?}: {error}");
                return Some(craft::host::Picked::Failed(error));
            }
        }
        answer
    }

    fn forget(&self, id: craft::host::PickId) {
        self.state.pending.lock().unwrap_or_else(|e| e.into_inner()).remove(&id.0);
        self.state.answers.lock().unwrap_or_else(|e| e.into_inner()).remove(&id.0);
        self.state.saves.lock().unwrap_or_else(|e| e.into_inner()).remove(&id.0);
    }

    fn pending_pick(&self) -> Option<craft::host::PendingPick> {
        self.state.pending.lock().unwrap_or_else(|e| e.into_inner()).values().next().cloned()
    }

    fn read(&self, path: &Path) -> Result<Vec<u8>, craft::host::FileError> {
        std::fs::read(path).map_err(craft::host::FileError::from)
    }

    fn write(&self, path: &Path, bytes: &[u8], _intent: craft::host::WriteIntent) -> Result<bool, craft::host::FileError> {
        wordcraft_write_and_commit(&self.bridge, path, bytes)
            .map(|()| false)
            .map_err(craft::host::FileError::Other)
    }

    fn exists(&self, path: &Path) -> bool {
        path.exists()
    }

    fn last_folder(&self, purpose: &str) -> Option<PathBuf> {
        self.state.last_folders.lock().unwrap_or_else(|e| e.into_inner()).get(purpose).cloned()
    }

    fn save(&self, request: craft::host::PickRequest, bytes: Vec<u8>) -> craft::host::PickId {
        let id = self.launch(request);
        self.state.saves.lock().unwrap_or_else(|e| e.into_inner()).insert(id, bytes);
        craft::host::PickId(id)
    }

    fn can_pick(&self) -> bool {
        true
    }

    fn browser_saves(&self) -> bool {
        false
    }
}

/// Android clipboard backend for `craft::platform::clipboard::Clipboard`.
/// Reads and writes plain text and HTML via Android `ClipboardManager` over JNI so Ctrl+C/X/V,
/// ribbon Copy/Cut/Paste, and rich-formatting paste work cleanly with Android apps.
struct WordCraftAndroidClipboard {
    app: AndroidApp,
}

impl WordCraftAndroidClipboard {
    fn new(app: AndroidApp) -> Self {
        Self { app }
    }
}

impl craft::platform::clipboard::ClipboardBackend for WordCraftAndroidClipboard {
    fn write(&mut self, flavors: &[craft::platform::clipboard::Flavor]) -> Result<usize, craft::platform::clipboard::ClipboardError> {
        use craft::platform::clipboard::{ClipboardError, HTML, TEXT};
        if flavors.is_empty() {
            android_clipboard_set(&self.app, "");
            return Ok(0);
        }
        let text_entry = flavors
            .iter()
            .enumerate()
            .find(|(_, f)| f.mime == TEXT)
            .and_then(|(i, f)| std::str::from_utf8(&f.data).ok().map(|s| (i, s)));
        let html_entry = flavors
            .iter()
            .enumerate()
            .find(|(_, f)| f.mime == HTML)
            .and_then(|(i, f)| std::str::from_utf8(&f.data).ok().map(|s| (i, s)));
        match (text_entry, html_entry) {
            (Some((ti, text)), Some((_, html))) if !html.is_empty() => {
                if !android_clipboard_set_html(&self.app, text, html) {
                    android_clipboard_set(&self.app, text);
                }
                Ok(ti)
            }
            (None, Some((hi, html))) if !html.is_empty() => {
                if android_clipboard_set_html(&self.app, html, html) {
                    Ok(hi)
                } else {
                    Err(ClipboardError::Unavailable)
                }
            }
            (Some((ti, text)), _) => {
                android_clipboard_set(&self.app, text);
                Ok(ti)
            }
            _ => Err(ClipboardError::NoFormat),
        }
    }

    fn read(&mut self, mimes: &[&str], limit: u64) -> Result<Option<craft::platform::clipboard::Flavor>, craft::platform::clipboard::ClipboardError> {
        use craft::platform::clipboard::{ClipboardError, Flavor, HTML, TEXT};
        for &mime in mimes {
            if mime == HTML {
                if let Some(html) = android_clipboard_get_html(&self.app) {
                    if !html.is_empty() {
                        if html.len() as u64 > limit {
                            return Err(ClipboardError::TooLarge { limit });
                        }
                        return Ok(Some(Flavor::new(HTML, html.into_bytes())));
                    }
                }
            } else if mime == TEXT {
                let text = android_clipboard_get(&self.app);
                if !text.is_empty() {
                    if text.len() as u64 > limit {
                        return Err(ClipboardError::TooLarge { limit });
                    }
                    return Ok(Some(Flavor::text(&text)));
                }
            }
        }
        Ok(None)
    }

    fn read_image(&mut self, _limit: u64) -> Result<Option<craft::platform::clipboard::ClipboardImage>, craft::platform::clipboard::ClipboardError> {
        Ok(None)
    }

    fn read_files(&mut self, _limit: usize) -> Result<Option<Vec<PathBuf>>, craft::platform::clipboard::ClipboardError> {
        Ok(None)
    }

    fn has(&mut self, mimes: &[&str]) -> bool {
        use craft::platform::clipboard::{HTML, TEXT};
        for &mime in mimes {
            if mime == HTML && android_clipboard_get_html(&self.app).is_some_and(|h| !h.is_empty()) {
                return true;
            }
            if mime == TEXT && !android_clipboard_get(&self.app).is_empty() {
                return true;
            }
        }
        false
    }

    fn formats(&mut self) -> Vec<String> {
        use craft::platform::clipboard::{HTML, TEXT};
        let mut out = Vec::new();
        if android_clipboard_get_html(&self.app).is_some_and(|h| !h.is_empty()) {
            out.push(HTML.to_owned());
        }
        if !android_clipboard_get(&self.app).is_empty() {
            out.push(TEXT.to_owned());
        }
        out
    }
}

/// Android print backend for `craft::print::spool::Spool`.
/// Android lets the user choose the printer inside the native system print sheet, so
/// `chooses_printer()` returns `false` and File › Print enables the Print button immediately.
struct WordCraftPrintBackend {
    bridge: saf::Bridge,
}

impl WordCraftPrintBackend {
    fn new(bridge: saf::Bridge) -> Self {
        Self { bridge }
    }
}

impl craft::print::spool::SpoolBackend for WordCraftPrintBackend {
    fn printers(&self) -> Option<Vec<craft::print::Printer>> {
        None
    }

    fn chooses_printer(&self) -> bool {
        false
    }

    fn prepare(&self, pdf: Vec<u8>, job: craft::print::Job) -> craft::print::spool::Pending {
        let bridge = self.bridge.clone_ref();
        let title = if job.title.trim().is_empty() {
            "WordCraft".to_owned()
        } else {
            job.title.clone()
        };
        let duplex_str = match job.duplex {
            Some(craft::print::Duplex::LongEdge) => "long_edge",
            Some(craft::print::Duplex::ShortEdge) => "short_edge",
            Some(craft::print::Duplex::Off) => "off",
            None => "default",
        };
        let options = serde_json::json!({
            "duplex": duplex_str,
            "grayscale": job.grayscale,
            "copies": job.copies,
        })
        .to_string();
        craft::print::spool::Pending {
            cancel: Box::new(|| false),
            run: Box::new(move || {
                bridge
                    .print_document_with_options(&title, &pdf, &options)
                    .map_err(craft::print::Error::Spool)
                    .and_then(|answer| {
                        if answer == "OK" {
                            Ok(String::new())
                        } else {
                            Err(craft::print::Error::Spool(answer))
                        }
                    })
            }),
            waits_after_cancel: false,
        }
    }
}

fn open_wordcraft_settings(
    app: &AndroidApp,
) -> (
    craft::settings::SharedSettings<wordcraft_ui_egui::prefs::Prefs>,
    craft::settings::LoadReport,
) {
    use craft::settings::{LegacyFile, Location, OpenOptions, SettingsStore, SharedSettings, Source};
    let dir = wordcraft_control_key::settings_dir().or_else(|| persist_dir(app));
    let mut options = match &dir {
        Some(dir) => OpenOptions::new(Location::Dir(dir.clone())),
        None => OpenOptions::new(Location::Memory),
    };
    let mut legacy_paths = Vec::new();
    if let Some(dir) = &dir {
        legacy_paths.push(dir.join("ui.json"));
    }
    if let Some(pdir) = persist_dir(app) {
        let legacy = pdir.join("ui.json");
        if !legacy_paths.contains(&legacy) {
            legacy_paths.push(legacy);
        }
    }
    if !legacy_paths.is_empty() {
        options = options.legacy(vec![LegacyFile {
            paths: legacy_paths,
            parse: wordcraft_ui_egui::prefs::legacy_ui_json_slots,
        }]);
    }
    let (store, report) = SettingsStore::<wordcraft_ui_egui::prefs::Prefs>::open_with(options);
    WORDCRAFT_SETTINGS_FROM_FILE.store(report.source == Source::File, std::sync::atomic::Ordering::Relaxed);
    if report.has_problems() {
        log::warn!("WordCraft preferences: {report:?}");
    }
    (SharedSettings::new(store), report)
}

fn load_wordcraft_user_dictionary(
    session: &mut wordcraft_engine::Session,
    settings: &craft::settings::SharedSettings<wordcraft_ui_egui::prefs::Prefs>,
) {
    let Some(default_path) = wordcraft_control_key::settings_dir().map(|b| b.join(wordcraft_engine::Session::USER_DICT_FILE)) else {
        return;
    };
    session.default_user_dict_path = Some(default_path.clone());
    let custom = settings.lock().get().editing.custom_dictionary.as_ref().map(PathBuf::from);
    let mut words = Vec::new();
    let mut loaded = false;
    if let Some(p) = &custom {
        if p.is_file() {
            match wordcraft_engine::custom_dict::load_custom_dictionary_replacing(p) {
                Ok(w) => {
                    words = w;
                    session.user_dict_path = Some(p.clone());
                    loaded = true;
                }
                Err(e) => log::warn!("custom dictionary: failed to load '{}': {e}", p.display()),
            }
        }
    }
    if !loaded {
        if default_path.is_file() {
            if custom.is_some() {
                match wordcraft_engine::custom_dict::load_custom_dictionary_replacing(&default_path) {
                    Ok(w) => words = w,
                    Err(e) => log::warn!("default dictionary: failed to load '{}': {e}", default_path.display()),
                }
            } else {
                words = wordcraft_proof::load_user_dictionary(&default_path);
                session.user_dict_path = Some(default_path);
            }
        } else if custom.is_none() {
            session.user_dict_path = Some(default_path);
        }
    }
    settings.lock().update(|prefs| {
        for word in words {
            if !prefs.dictionary.contains(&word) {
                prefs.dictionary.push(word);
            }
        }
    });
}
''',
        "services": '''
fn wordcraft_android_build(
    cc: &eframe::CreationContext<'_>,
    android_app: &AndroidApp,
    saf_bridge: &saf::Bridge,
    saf_state: &Arc<SafState>,
    dark_mode: bool,
) -> WordApp {
    load_wordcraft_user_fonts_with_ctx(android_app, Some(&cc.egui_ctx));
    let (settings, report) = open_wordcraft_settings(android_app);
    *WORDCRAFT_SETTINGS.lock().unwrap_or_else(|e| e.into_inner()) = Some(settings.clone());

    let lang = wordcraft_ui_egui::i18n::Lang::from_pref(&settings.lock().get().language);
    let system = craft::ui::runtime::env::SystemReader::unwatched();
    system.report_theme(if dark_mode {
        craft::platform::appearance::Theme::Dark
    } else {
        craft::platform::appearance::Theme::Light
    });
    let spec = craft::ui::InstallSpec::new(
        craft::host::target::ShellInfo::current(),
        Arc::new(craft::window::system::NoWindows),
    )
    .app_id(wordcraft_ui_egui::os_window::app_id())
    .frame(craft::window::policy::Decision {
        frame: craft::ui::shell::Frame::Native,
        overridden: None,
        desktop: craft::window::policy::Desktop {
            kind: craft::window::policy::DesktopKind::Other,
            ssd: None,
            gtk_theme: None,
            icon_theme: None,
        },
    })
    .system(system)
    .clipboard(craft::platform::clipboard::Clipboard::new(WordCraftAndroidClipboard::new(android_app.clone())));
    if let Err(e) = craft::ui::shell::embed::install(&cc.egui_ctx, spec, &wordcraft_ui_egui::ui_fonts(lang)) {
        log::error!("WordCraft runtime install failed: {e}");
    }

    let host = Arc::new(
        craft::host::Host::builder(wordcraft_ui_egui::APP)
            .i18n(wordcraft_ui_egui::i18n::catalogs())
            .files(Arc::new(WordCraftAndroidFiles::new(saf_bridge.clone_ref(), Arc::clone(saf_state))))
            .settings(Arc::new(settings.clone()))
            .lang(lang.craft_lang())
            .build(),
    );
    let spool = craft::print::spool::Spool::with_backend(
        host.jobs_shared().clone(),
        Arc::new(WordCraftPrintBackend::new(saf_bridge.clone_ref())),
    );
    *WORDCRAFT_SPOOL.lock().unwrap_or_else(|e| e.into_inner()) = Some(spool.clone());

    let region = wordcraft_engine::Region::default();
    let doc = wordcraft_engine::blank_document(&region);
    let mut session = Session::new(doc);
    session.system_region = region;
    load_wordcraft_user_dictionary(&mut session, &settings);

    let services = wordcraft_ui_egui::Services {
        print: Some(spool),
        templates_dir: wordcraft_control_key::settings_dir().map(|d| d.join("Templates")),
        ..wordcraft_ui_egui::Services::default()
    };
    let mut inner = WordApp::new(session, services).with_host(host).with_settings(settings);
    inner.settings_loaded(&cc.egui_ctx, &report);

    if let Some(state) = &cc.wgpu_render_state {
        let info = state.adapter.get_info();
        let software = info.device_type == eframe::wgpu::DeviceType::Cpu;
        if software {
            log::warn!("graphics: drawing in software on {} ({:?})", info.name, info.backend);
        }
        inner.set_software_drawing(software);
    }
    if inner.session.prefs.region.is_some() {
        let doc = inner.session.blank_document();
        inner.replace_startup_document(doc);
    }
    inner.tell_about_font_downloads();
    // Local recovery acquires an OS flock on `owner.lock` (`File::try_lock`), which fails with an
    // I/O error on Android's FUSE/sdcardfs emulated external storage (`/storage/emulated/0/...`).
    // Keep the recovery store on internal ext4/f2fs app storage so file locking succeeds cleanly.
    let recovery_dir = android_app
        .internal_data_path()
        .map(|d| d.join("recovery"))
        .or_else(|| wordcraft_control_key::settings_dir().map(|d| d.join("recovery")));
    if let Some(dir) = recovery_dir {
        let ctx_rec = cc.egui_ctx.clone();
        if let Err(e) = inner.session.enable_recovery(
            dir,
            Arc::new(move || ctx_rec.request_repaint()),
        ) {
            log::warn!("local recovery unavailable: {e}");
        }
    }
    inner
}
''',
        "poll": '''
fn saf_poll(bridge: &saf::Bridge, state: &SafState, _inbox: &SafInbox) -> bool {
    let has_pending = !state.pending.lock().unwrap_or_else(|e| e.into_inner()).is_empty();
    let mut answered_any = false;
    if has_pending {
        for _ in 0..8 {
            let raw = match bridge.poll() {
                Ok(Some(raw)) => raw,
                Ok(None) => break,
                Err(error) => {
                    log::error!("Android file picker polling failed: {error}");
                    break;
                }
            };
            let value: serde_json::Value = match serde_json::from_str(&raw) {
                Ok(value) => value,
                Err(error) => {
                    log::error!("Invalid Android picker result: {error}: {raw}");
                    continue;
                }
            };
            let Some(id) = value.get("id").and_then(serde_json::Value::as_u64) else {
                log::error!("Android picker result has no request id: {raw}");
                continue;
            };
            let removed = state.pending.lock().unwrap_or_else(|e| e.into_inner()).remove(&id);
            let Some(pending) = removed else {
                log::warn!("Ignoring stale Android picker reply {id}");
                continue;
            };
            let status = value.get("status").and_then(serde_json::Value::as_str).unwrap_or("error");
            let kind = value.get("kind").and_then(serde_json::Value::as_str).unwrap_or("");
            let answer = match status {
                "cancel" => craft::host::Picked::Cancelled,
                "ok" if kind == "open" => {
                    let paths = saf::picker_paths(&value);
                    if paths.is_empty() {
                        craft::host::Picked::Cancelled
                    } else {
                        for path in &paths {
                            state.mirror.track(id, path);
                        }
                        if let Some(parent) = Path::new(&paths[0]).parent().filter(|p| !p.as_os_str().is_empty()) {
                            state
                                .last_folders
                                .lock()
                                .unwrap_or_else(|e| e.into_inner())
                                .insert(pending.request.purpose.clone(), parent.to_path_buf());
                        }
                        craft::host::Picked::Paths(paths.into_iter().map(PathBuf::from).collect())
                    }
                }
                "ok" if kind == "save" => match saf::picker_paths(&value).into_iter().next() {
                    Some(path) => {
                        state.mirror.track(id, &path);
                        if let Some(parent) = Path::new(&path).parent().filter(|p| !p.as_os_str().is_empty()) {
                            state
                                .last_folders
                                .lock()
                                .unwrap_or_else(|e| e.into_inner())
                                .insert(pending.request.purpose.clone(), parent.to_path_buf());
                        }
                        craft::host::Picked::Saved {
                            path: PathBuf::from(path),
                            file_type: None,
                        }
                    }
                    None => craft::host::Picked::Cancelled,
                },
                "ok" if kind == "folder" => match saf::picker_paths(&value).into_iter().next() {
                    Some(path) => {
                        let pb = PathBuf::from(path);
                        state
                            .last_folders
                            .lock()
                            .unwrap_or_else(|e| e.into_inner())
                            .insert(pending.request.purpose.clone(), pb.clone());
                        craft::host::Picked::Paths(vec![pb])
                    }
                    None => craft::host::Picked::Cancelled,
                },
                _ => craft::host::Picked::Unavailable(
                    value
                        .get("message")
                        .and_then(serde_json::Value::as_str)
                        .unwrap_or("Android file operation failed")
                        .to_owned(),
                ),
            };
            state.answers.lock().unwrap_or_else(|e| e.into_inner()).insert(id, answer);
            answered_any = true;
        }
    }
    let still_pending = !state.pending.lock().unwrap_or_else(|e| e.into_inner()).is_empty();
    let mirror_waiting = state.mirror.sync(bridge);
    still_pending || answered_any || mirror_waiting
}
''',
    }
else:
    # WordCraft's file-dialog answer type changed upstream: it used to be a single optional path
    # (`Result<Option<String>, String>`) and is now the list of picked paths, empty when the user
    # cancelled (`Result<Vec<String>, String>`), so that "Add Font…" can pick several files. The
    # picker's answer is written in whichever shape the checked-out source expects, so the launcher
    # keeps building against both.
    _answer_type = re.search(r"pub type FileDialogAnswer\s*=\s*Result<\s*(\w+)", ui_text)
    if _answer_type and _answer_type.group(1) == "Option":
        SAF_RECIPES["wordcraft"]["state"] = (
            SAF_RECIPES["wordcraft"]["state"]
            .replace("PICKED_PATHS", "Ok(paths.into_iter().next())")
            .replace("PICK_CANCELLED", "Ok(None)")
        )
    else:
        SAF_RECIPES["wordcraft"]["state"] = (
            SAF_RECIPES["wordcraft"]["state"]
            .replace("PICKED_PATHS", "Ok(paths)")
            .replace("PICK_CANCELLED", "Ok(Vec::new())")
        )

# WordCraft 0.20 asks for every file (Open, Save As, Export, Insert Picture, Add Font, Print to PDF)
# through its host's file service and takes the answer on a later frame. The host `WordApp::new`
# builds has craft's `NoPickFiles`, which answers every pick "cancelled" at once, so none of those
# dialogs did anything (#237). Where the source lets the launcher replace the host
# (`WordApp::with_host`), the recipe gains an Android file service and a poll that hands the system
# picker's answers back to it; an older tree keeps the recipe exactly as it was.
WORDCRAFT_HOST_FILES_FIELDS = '''    /// WordCraft's picks (`AndroidFiles`) whose system picker has not answered yet, oldest first.
    picks: std::sync::Mutex<std::collections::BTreeMap<u64, craft::host::PendingPick>>,
    /// The answers `saf_poll` took off the picker's queue, until WordCraft takes them.
    answers: std::sync::Mutex<std::collections::HashMap<u64, craft::host::Picked>>,
    /// The bytes of a `Files::save`, written to its destination once the picker names one.
    saves: std::sync::Mutex<std::collections::HashMap<u64, Vec<u8>>>,
'''

WORDCRAFT_HOST_FILES = '''
/// WordCraft's own picks are numbered from here, apart from the ids of `rfd`'s dialogs
/// (`rfd::artcraft_saf`, counting from 1) and of the blocking picker (`saf_next_id`), so an answer's
/// id alone says whose it is.
const SAF_HOST_PICKS: u64 = 1 << 48;

fn saf_lock<T>(mutex: &std::sync::Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(|error| error.into_inner())
}

/// WordCraft's file service (`Host::files`) on Android. WordCraft 0.20 asks for every file through
/// its host and takes the answer on a later frame; the host `WordApp::new` builds has craft's
/// `NoPickFiles`, which cancels every pick at once (#237), and the desktop app installs
/// craft-dialogs' service instead. Here a pick starts the system picker and `saf_poll` hands its
/// answer back.
struct AndroidFiles {
    bridge: saf::Bridge,
    state: Arc<SafState>,
}

impl AndroidFiles {
    /// Starts the system picker for `request`; `bytes` are written where a Save picker points.
    ///
    /// A request with `fallback` set asks for the app's own file browser rather than the system
    /// dialog (WordCraft's `ui.fileBrowser`, for one). That browser is craft-dialogs' `FilePanels`,
    /// which only the desktop shell runs: answered `Picked::Unavailable`, WordCraft shows a status
    /// line and cancels, so a fallback request gets the system picker too, the one browser Android
    /// has.
    fn start(&self, request: craft::host::PickRequest, bytes: Option<Vec<u8>>) -> craft::host::PickId {
        let id = SAF_HOST_PICKS + saf_next_id(&self.state);
        let kind = request.kind;
        // WordCraft always suggests a name with its extension; the picker keeps that extension.
        let name = match (&request.file_name, &request.suggested_extension) {
            (Some(name), _) if !name.is_empty() => name.clone(),
            (_, Some(extension)) => format!("untitled.{extension}"),
            _ => "untitled".to_owned(),
        };
        if let Some(bytes) = bytes {
            saf_lock(&self.state.saves).insert(id, bytes);
        }
        saf_lock(&self.state.picks).insert(id, craft::host::PendingPick { request, sheet: false });
        let started = match kind {
            craft::host::PickKind::Save => self.bridge.request_save(id, &name),
            craft::host::PickKind::Folder => self.bridge.request_folder(id),
            craft::host::PickKind::OpenMany => self.bridge.request_open(id, true),
            _ => self.bridge.request_open(id, false),
        };
        if let Err(error) = started {
            log::error!("Could not start the Android file picker: {error}");
            saf_lock(&self.state.picks).remove(&id);
            saf_lock(&self.state.saves).remove(&id);
            saf_lock(&self.state.answers).insert(id, craft::host::Picked::Unavailable(error));
        }
        craft::host::PickId(id)
    }
}

impl craft::host::Files for AndroidFiles {
    fn pick(&self, request: craft::host::PickRequest) -> craft::host::PickId {
        self.start(request, None)
    }

    fn take_answer(&self, id: craft::host::PickId) -> Option<craft::host::Picked> {
        saf_lock(&self.state.answers).remove(&id.0)
    }

    fn forget(&self, id: craft::host::PickId) {
        saf_lock(&self.state.picks).remove(&id.0);
        saf_lock(&self.state.saves).remove(&id.0);
        saf_lock(&self.state.answers).remove(&id.0);
    }

    fn pending_pick(&self) -> Option<craft::host::PendingPick> {
        saf_lock(&self.state.picks).values().next().cloned()
    }

    fn read(&self, path: &std::path::Path) -> Result<Vec<u8>, craft::host::FileError> {
        std::fs::read(path).map_err(|error| saf_file_error(error, path))
    }

    fn write(&self, path: &std::path::Path, bytes: &[u8], _intent: craft::host::WriteIntent) -> Result<bool, craft::host::FileError> {
        saf_write_file(path, bytes).map(|()| false)
    }

    fn exists(&self, path: &std::path::Path) -> bool {
        path.exists()
    }

    fn last_folder(&self, _purpose: &str) -> Option<std::path::PathBuf> {
        None
    }

    fn save(&self, request: craft::host::PickRequest, bytes: Vec<u8>) -> craft::host::PickId {
        self.start(request, Some(bytes))
    }

    fn can_pick(&self) -> bool {
        true
    }

    fn browser_saves(&self) -> bool {
        false
    }
}

fn saf_file_error(error: std::io::Error, path: &std::path::Path) -> craft::host::FileError {
    match error.kind() {
        std::io::ErrorKind::NotFound => craft::host::FileError::NotFound(path.to_owned()),
        std::io::ErrorKind::PermissionDenied => craft::host::FileError::PermissionDenied(path.to_owned()),
        _ => craft::host::FileError::Other(format!("{}: {error}", path.display())),
    }
}

/// Writes `bytes` to `path` through a hidden sibling renamed over it, so the mirror never commits
/// a half-written file (the sibling shares no stem with `path`).
fn saf_write_file(path: &std::path::Path, bytes: &[u8]) -> Result<(), craft::host::FileError> {
    let name = path.file_name().map(|name| name.to_string_lossy().into_owned()).unwrap_or_default();
    let temporary = path.with_file_name(format!(".{name}.tmp-{}", std::process::id()));
    std::fs::write(&temporary, bytes).and_then(|()| std::fs::rename(&temporary, path)).map_err(|error| {
        let _ = std::fs::remove_file(&temporary);
        saf_file_error(error, path)
    })
}

/// The host `WordApp::new` builds (the app, its catalogs, English until the saved language
/// applies), with the Android file service in place of the one without pickers. `WordApp.host` is
/// `pub(crate)`, so this copies that builder (app.rs:102 in WordCraft 0.20.2): when WordCraft
/// changes its host, change this to match.
fn saf_host(bridge: saf::Bridge, state: Arc<SafState>) -> Arc<craft::host::Host> {
    Arc::new(
        craft::host::Host::builder(wordcraft_ui_egui::APP)
            .i18n(wordcraft_ui_egui::i18n::catalogs())
            .lang(craft::i18n::Lang::EN)
            .files(Arc::new(AndroidFiles { bridge, state }))
            .build(),
    )
}
'''

WORDCRAFT_HOST_FILES_POLL = '''
fn saf_poll(bridge: &saf::Bridge, state: &SafState, _inbox: &SafInbox) -> bool {
    for _ in 0..16 {
        let raw = match bridge.poll() {
            Ok(Some(raw)) => raw,
            Ok(None) => break,
            Err(error) => {
                log::error!("Could not poll the Android file picker: {error}");
                break;
            }
        };
        let value: serde_json::Value = match serde_json::from_str(&raw) {
            Ok(value) => value,
            Err(error) => {
                log::error!("Ignoring a malformed Android picker result ({error}): {raw}");
                continue;
            }
        };
        let Some(id) = value.get("id").and_then(serde_json::Value::as_u64) else { continue };
        let kind = value.get("kind").and_then(serde_json::Value::as_str).unwrap_or_default();
        let status = value.get("status").and_then(serde_json::Value::as_str).unwrap_or("error");
        let mut paths = if status == "ok" { saf::picker_paths(&value) } else { Vec::new() };
        if id < SAF_HOST_PICKS {
            // An `rfd` dialog's answer (see RFD_SAF_SETUP). The app writes the staged paths itself:
            // watch them, so every later Save is mirrored to the chosen SAF document.
            if kind != "folder" {
                for path in &paths {
                    state.mirror.track(id, path);
                }
            }
            let _ = state.pending_rfd.fetch_update(Ordering::AcqRel, Ordering::Acquire, |n| Some(n.saturating_sub(1)));
            rfd::artcraft_saf::deliver(id, (status == "ok").then(|| paths.into_iter().map(std::path::PathBuf::from).collect()));
            continue;
        }
        // A pick WordCraft forgot (it stopped waiting) is no longer here: its late answer goes nowhere.
        let Some(pick) = saf_lock(&state.picks).remove(&id) else { continue };
        let bytes = saf_lock(&state.saves).remove(&id);
        // The system picker always lets the user select several files; a single-file Open takes the first.
        if matches!(pick.request.kind, craft::host::PickKind::Open) {
            paths.truncate(1);
        }
        // WordCraft writes a chosen save destination itself, and saves an opened document back to
        // its staged copy: watch both, so every later Save is mirrored to the chosen SAF document.
        if !matches!(pick.request.kind, craft::host::PickKind::Folder) {
            for path in &paths {
                state.mirror.track(id, path);
            }
        }
        let mut picked = match status {
            "ok" if paths.is_empty() => craft::host::Picked::Cancelled,
            "ok" if matches!(pick.request.kind, craft::host::PickKind::Save) => {
                craft::host::Picked::Saved { path: std::path::PathBuf::from(&paths[0]), file_type: None }
            }
            "ok" => craft::host::Picked::Paths(paths.into_iter().map(std::path::PathBuf::from).collect()),
            "cancel" => craft::host::Picked::Cancelled,
            _ => craft::host::Picked::Failed(
                value.get("message").and_then(serde_json::Value::as_str).unwrap_or("the Android file picker failed").to_owned(),
            ),
        };
        let failed = match (&picked, bytes) {
            (craft::host::Picked::Saved { path, .. }, Some(bytes)) => saf_write_file(path, &bytes).err(),
            _ => None,
        };
        if let Some(error) = failed {
            picked = craft::host::Picked::Failed(error.to_string());
        }
        saf_lock(&state.answers).insert(id, picked);
    }
    // A picker's answer can come after the app is back on screen: keep polling until it does.
    let picking = !saf_lock(&state.picks).is_empty();
    state.mirror.sync(bridge) || picking
}
'''

if wordcraft_islahi_recipe and not wordcraft_blank_pub:
    # WordCraft 0.21 made blank_document pub(crate) (crates/engine/src/session/query.rs); its
    # desktop app now starts from doc::Document::new() and creates blank documents through
    # Session::normal_document. Emit those forms on trees without the old public API.
    _wc = SAF_RECIPES["wordcraft"]
    for _key in ("services", "construct_expr", "state", "post_construct"):
        if _key in _wc:
            _wc[_key] = (
                _wc[_key]
                .replace("wordcraft_engine::blank_document(&region)", "wordcraft_engine::doc::Document::new()")
                .replace("inner.session.blank_document()", "inner.session.normal_document()")
            )

if app == "wordcraft" and not wordcraft_islahi_recipe and re.search(r"pub fn with_host\b", ui_text):
    _wordcraft = SAF_RECIPES["wordcraft"]
    _state_end = "    mirror: saf::SaveMirror,\n}\n"
    if _wordcraft["state"].count(_state_end) != 1:
        raise SystemExit("The WordCraft recipe's SafState changed: update WORDCRAFT_HOST_FILES_FIELDS' anchor.")
    _wordcraft["state"] = (
        _wordcraft["state"].replace(_state_end, "    mirror: saf::SaveMirror,\n" + WORDCRAFT_HOST_FILES_FIELDS + "}\n")
        + WORDCRAFT_HOST_FILES
    )
    _wordcraft["poll"] = WORDCRAFT_HOST_FILES_POLL
    _wordcraft["post_construct"] = (
        "    inner = inner.with_host(saf_host(saf_bridge.clone_ref(), std::sync::Arc::clone(&saf_state)));\n"
        + _wordcraft["post_construct"]
    )

# WordCraft 0.20 keeps its preferences in craft's settings store and draws through the craft UI
# runtime. The desktop app opens the store (apps/wordcraft/src/prefs.rs), gives it to the app
# (`WordApp::with_settings`) and to the host, installs the interface fonts for the saved language,
# and starts every frame with `embed::before_input(ctx, |out| app.frame_input(out))`: the frame's
# root values (interface theme, interface size, direction), its command states and its host, with
# the interface language bound. The launcher did none of that, so the runtime drew every frame
# with its fallback root (light, English): File › Options › General › Interface theme and
# Interface language were saved and had no effect (#247). Where the source has those entry points
# the launcher does what the desktop does; an older tree keeps the recipe it had.

WORDCRAFT_SETTINGS = '''
/// WordCraft's settings store (`config.toml`), opened once. The app saves through it
/// (`WordApp::with_settings`) and its host reads the sections it keeps from it.
static WORDCRAFT_SETTINGS: std::sync::OnceLock<craft::settings::SharedSettings<wordcraft_ui_egui::prefs::Prefs>> =
    std::sync::OnceLock::new();

/// Whether the store read its settings from its own `config.toml`. Until that file is saved the
/// settings are the ones from before #247: imported from an earlier launcher's `ui.json`, or the
/// defaults.
static WORDCRAFT_SETTINGS_FROM_FILE: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// The settings store, opened where the desktop app opens it (apps/wordcraft/src/prefs.rs): in
/// WordCraft's settings folder, `$XDG_CONFIG_HOME/wordcraft`, which `install_persist_env` puts in
/// the app's own storage.
fn wordcraft_settings(app: &AndroidApp) -> craft::settings::SharedSettings<wordcraft_ui_egui::prefs::Prefs> {
    WORDCRAFT_SETTINGS.get_or_init(|| open_wordcraft_settings(persist_dir(app))).clone()
}

/// Opens the store in WordCraft's settings folder (in memory without one). With no `config.toml`
/// yet, the `ui.json` earlier launchers wrote in `launcher_dir` is imported once, so an update keeps
/// the user's settings; failing that, WordCraft's own older `ui.json`. Neither file is changed.
fn open_wordcraft_settings(launcher_dir: Option<std::path::PathBuf>) -> craft::settings::SharedSettings<wordcraft_ui_egui::prefs::Prefs> {
    use craft::settings::{LegacyFile, Location, OpenOptions, SettingsStore, SharedSettings, Source};
    use wordcraft_ui_egui::prefs::{Prefs, legacy_ui_json_slots};
    let (store, report) = match wordcraft_control_key::settings_dir() {
        Some(dir) => {
            let mut legacy = Vec::new();
            for folder in launcher_dir.iter().chain(std::iter::once(&dir)) {
                legacy.push(LegacyFile { paths: vec![folder.join("ui.json")], parse: legacy_ui_json_slots });
            }
            SettingsStore::<Prefs>::open_with(OpenOptions::new(Location::Dir(dir)).legacy(legacy))
        }
        None => SettingsStore::<Prefs>::open_with(OpenOptions::new(Location::Memory)),
    };
    match store.path() {
        Some(path) => log::info!("WordCraft settings: {}", path.display()),
        None => log::warn!("WordCraft settings: no settings folder, nothing is saved"),
    }
    if let Source::Legacy(path) = &report.source {
        log::info!("WordCraft settings: imported {}", path.display());
    }
    if report.has_problems() {
        log::warn!("WordCraft settings: {report:?}");
    }
    WORDCRAFT_SETTINGS_FROM_FILE.store(report.source == Source::File, std::sync::atomic::Ordering::Relaxed);
    SharedSettings::new(store)
}

/// Hands the store the app's settings and saves them now. False when they are not saved: a
/// read-only store, a failed write, or no store.
fn save_wordcraft_settings(prefs: wordcraft_ui_egui::prefs::Prefs) -> bool {
    let Some(settings) = WORDCRAFT_SETTINGS.get() else {
        return false;
    };
    let mut store = settings.lock();
    store.set(prefs);
    if store.is_read_only() {
        return false;
    }
    match store.flush() {
        Ok(()) => true,
        Err(error) => {
            log::warn!("saving settings: {error}");
            false
        }
    }
}

/// The interface language the settings hold, or the system's for Automatic.
fn wordcraft_lang() -> wordcraft_ui_egui::i18n::Lang {
    let pref = WORDCRAFT_SETTINGS.get().map(|settings| settings.lock().get().language.clone()).unwrap_or_default();
    wordcraft_ui_egui::i18n::Lang::from_pref(&pref)
}

/// Android's preferred languages in the user's order (Settings › System › Languages), as BCP 47 tags.
fn android_locale_tags(app: &AndroidApp) -> Vec<String> {
    // SAFETY: AndroidApp owns the live VM pointer for the lifetime of the activity.
    let vm = unsafe { JavaVM::from_raw(app.vm_as_ptr() as *mut _) };
    let tags = vm.attach_current_thread(|env| -> jni::errors::Result<String> {
        let list = env
            .call_static_method(jni_str!("android/os/LocaleList"), jni_str!("getDefault"), jni_sig!("()Landroid/os/LocaleList;"), &[])?
            .l()?;
        if list.is_null() {
            return Ok(String::new());
        }
        let tags = env.call_method(&list, jni_str!("toLanguageTags"), jni_sig!("()Ljava/lang/String;"), &[])?.l()?;
        if tags.is_null() {
            return Ok(String::new());
        }
        let tags = JString::cast_local(env, tags)?;
        Ok(tags.try_to_string(env)?)
    });
    match tags {
        Ok(tags) => tags.split(',').map(str::trim).filter(|tag| !tag.is_empty()).map(str::to_owned).collect(),
        Err(error) => {
            log::warn!("Could not read the system languages: {error}");
            Vec::new()
        }
    }
}

/// Automatic, the default interface language, follows the system's preferred languages in order, as
/// on the desktop: the first one WordCraft has a catalog for. WordCraft reads `WORDCRAFT_LANGUAGE`
/// before the locale crate, which sees only Android's first language (`LANG`), so that language
/// goes there. Runs before anything asks WordCraft for the system language (it is read once).
#[allow(unused_unsafe)]
fn wordcraft_system_language(app: &AndroidApp) {
    if std::env::var_os("WORDCRAFT_LANGUAGE").is_some() {
        return;
    }
    let tags = android_locale_tags(app);
    let Some(tag) = tags.iter().find(|tag| wordcraft_ui_egui::i18n::lang_from_tag(tag).is_some()) else {
        log::info!("WordCraft has no catalog for the system languages {tags:?}");
        return;
    };
    log::info!("System languages {tags:?}: WordCraft's Automatic language is {tag}");
    // SAFETY: `android_main` runs this before the app starts any thread that reads the environment.
    unsafe {
        std::env::set_var("WORDCRAFT_LANGUAGE", tag);
    }
}
'''

WORDCRAFT_SETTINGS_HOST = '''/// The host the desktop app builds (apps/wordcraft/src/main.rs): the app, its catalogs, the
/// settings store for the sections it keeps and the saved interface language, with the Android
/// file service in place of craft-dialogs'. `WordApp.host` is `pub(crate)`: when WordCraft changes
/// its host, change this to match.
fn saf_host(
    bridge: saf::Bridge,
    state: Arc<SafState>,
    settings: &craft::settings::SharedSettings<wordcraft_ui_egui::prefs::Prefs>,
) -> Arc<craft::host::Host> {
    let lang = wordcraft_ui_egui::i18n::Lang::from_pref(&settings.lock().get().language);
    Arc::new(
        craft::host::Host::builder(wordcraft_ui_egui::APP)
            .i18n(wordcraft_ui_egui::i18n::catalogs())
            .files(Arc::new(AndroidFiles { bridge, state }))
            .settings(Arc::new(settings.clone()))
            .lang(lang.craft_lang())
            .build(),
    )
}
'''

if wordcraft_settings and not wordcraft_islahi_recipe:
    _wordcraft = SAF_RECIPES["wordcraft"]
    _host_start = "/// The host `WordApp::new` builds"
    _old_host = WORDCRAFT_HOST_FILES[WORDCRAFT_HOST_FILES.index(_host_start):]
    _with_host = "    inner = inner.with_host(saf_host(saf_bridge.clone_ref(), std::sync::Arc::clone(&saf_state)));\n"
    if _wordcraft["state"].count(_old_host) != 1 or _wordcraft["post_construct"].count(_with_host) != 1:
        raise SystemExit("The WordCraft host recipe changed: update WORDCRAFT_SETTINGS_HOST's anchors.")
    _wordcraft["state"] = _wordcraft["state"].replace(_old_host, WORDCRAFT_SETTINGS_HOST) + WORDCRAFT_SETTINGS
    _wordcraft["post_construct"] = _wordcraft["post_construct"].replace(
        _with_host,
        "    // Set up as the desktop app sets WordCraft up (apps/wordcraft/src/main.rs), less what\n"
        "    // Android has no use for or the launcher cannot reach, on purpose:\n"
        "    // - `embed::logic` (the root window's close path) and `embed::before_ui` (handing the runtime\n"
        "    //   the native window, fitting it to its monitor): the window is the Activity's, and the\n"
        "    //   shell's own Back and close handling asks the app and ends the Activity.\n"
        "    // - `prefs::load_user_dictionary`: it is in the desktop app's crate, not in\n"
        "    //   wordcraft-ui-egui, so the custom dictionary file is not read.\n"
        "    // - `settings_loaded(report)`: the app is built before egui's context exists, so the\n"
        "    //   store's load report goes to the log (`open_wordcraft_settings`), not to the notices.\n"
        "    let word_settings = wordcraft_settings(&android_app);\n"
        "    inner = inner\n"
        "        .with_host(saf_host(saf_bridge.clone_ref(), std::sync::Arc::clone(&saf_state), &word_settings))\n"
        "        .with_settings(word_settings);\n",
    )

# How the launcher opens a document the system handed it (an ACTION_VIEW/ACTION_SEND intent it is
# registered for), once per staged file. Each entry is the body of the shell's `open_incoming`, so it
# can use `self.inner`, `self.saf_inbox` and the `saf` bridge helpers. Apps with an import inbox
# receive name+bytes exactly like a file chosen in the picker; the others are asked to open the
# staged path through their own document API. Apps absent here simply ignore incoming files.
INTENT_OPEN = {
    "designcraft": '''        if let Err(error) = self.inner.open_dropped(path) {
            log::error!("Could not open the incoming file {path}: {error}");
        }
''',
    "deckcraft": '''        if let Err(error) = self.inner.open_path(path) {
            log::error!("Could not open the incoming file {path}: {error}");
        }
''',
    "gridcraft": '''        self.inner.open_path(path);
''',
    "wordcraft": '''        self.saf_state.mirror.track(0, path);
        if let Err(error) = self.inner.open_from_platform(path, None) {
            log::error!("Could not open the incoming file {path}: {error}");
        }
        self.inner.ui.backstage = false;
''',
    "cadcraft": '''        self.inner.open_path(std::path::Path::new(path));
''',
    "pdfcraft": '''        self.inner.open_path(path);
''',
    "lightcraft": '''        if let Err(error) = lightcraft_ui_egui::import::open(&mut self.inner, vec![path.to_owned()]) {
            log::error!("Could not open the incoming file {path}: {error}");
        }
''',
    "soundcraft": '''        if let Err(error) = soundcraft_ui_egui::dialogs::run_or_ask(&mut self.inner, "session.open", serde_json::json!({ "path": path })) {
            log::error!("Could not open the incoming file {path}: {error}");
        }
''',
    "effectcraft": '''        if let Err(error) = self.inner.session.execute("file.open", serde_json::json!({ "path": path })) {
            log::error!("Could not open the incoming file {path}: {error}");
        }
''',
    "filmcraft": '''        if let Err(error) = self.inner.file_dialog("file.open", &serde_json::json!({ "path": path })) {
            log::error!("Could not open the incoming file {path}: {error}");
        }
''',
    "figcraft": '''        let _ = self.inner.run("file.open", serde_json::json!({ "path": path }));
''',
    "solidcraft": '''        self.inner.open_path(path);
''',
    "materialcraft": '''        materialcraft_ui_egui::windows::open_path(&mut self.inner, path);
''',
    "texturecraft": '''        texturecraft_ui_egui::windows::open_path(&mut self.inner, path);
''',
}
if app == "filmcraft" and filmcraft_new_ctx:
    INTENT_OPEN["filmcraft"] = """        let ctx = EGUI_CTX.lock().ok().and_then(|g| g.clone());
        match ctx {
            Some(ctx) => {
                if let Err(error) = self.inner.file_dialog(&ctx, "file.open", &serde_json::json!({ "path": path })) {
                    log::error!("Could not open the incoming file {path}: {error}");
                }
            }
            None => log::warn!("No egui context yet to open the incoming file {path}"),
        }
"""

saf = SAF_RECIPES.get(app)

stem = app[:-len("craft")] if app.endswith("craft") else app
expected = stem[:1].upper() + stem[1:] + "App"
app_type = spec.get("app_type") or next((x for x in candidates if x.lower() == expected.lower()), None)
if app_type is None:
    matching = sorted(x for x in candidates if x.lower().startswith(stem.lower()))
    if len(matching) == 1:
        app_type = matching[0]
    elif len(candidates) == 1:
        app_type = next(iter(candidates))
    else:
        raise SystemExit(
            f"Cannot uniquely discover the public UI app type for {app}. Candidates: {sorted(candidates)}. "
            f"Create adapters/{app}/Cargo.toml and adapters/{app}/src/lib.rs; see adapters/README.md."
        )
if app_type not in ui_root and not re.search(r"pub\s+use[\s\S]{0,500}" + re.escape(app_type), ui_root):
    raise SystemExit(
        f"Found {app_type}, but it is not visibly re-exported from crates/ui-egui/src/lib.rs. "
        f"A custom adapter is required; see adapters/README.md."
    )

engine_ident = engine_pkg.replace("-", "_")
ui_ident = ui_pkg.replace("-", "_")
construct = spec.get("construct", "{app}::new(Session::new(), Services::default())").format(
    app=app_type, engine=engine_ident, ui=ui_ident
)
if app == "wordcraft":
    # WordCraft 0.21 dropped the public `wordcraft_engine::blank_document` (it is
    # `pub(crate)` now); the desktop app opens `wordcraft_engine::doc::Document::new()`.
    _engine_lib = (engine_manifest.parent / "src" / "lib.rs").read_text(errors="replace")
    if "blank_document" not in _engine_lib:
        construct = construct.replace(
            f"{engine_ident}::blank_document(&{engine_ident}::Region::default())",
            f"{engine_ident}::doc::Document::new()",
        )

# ---- Saving on Android: settings, preferences and the recent-files list ----------------------
# The desktop apps load and save these in `apps/<app>/src/main.rs` (a per-user config folder via
# `HOME`/`XDG_CONFIG_HOME`), and the web apps keep them in the browser. Neither is compiled into
# the generated NativeActivity launcher, so on Android nothing was written and every launch started
# from the defaults — settings, preferences and "recent files" were forgotten (only PhotoCraft, a
# custom adapter, had wired this up). The launcher now reproduces each app's own load/save calls,
# pointed at the app's private files directory (`AndroidApp::internal_data_path()`), which survives
# restarts and updates.
#
# `@UI@`/`@ENGINE@` become the app's crate idents. `inner` is the app and `dir` its config folder;
# `persist_read`/`persist_write` are the shared helpers below.
PERSIST_RECIPES = {
    "wordcraft": {
        "load": '''if let Some(bytes) = persist_read(dir, "ui.json") {
        if let Some(ui) = @UI@::UiState::from_json(&bytes) {
            inner.apply_prefs(ui);
        }
    }''',
        "save": '''match serde_json::to_vec_pretty(&inner.prefs()) {
        Ok(bytes) => persist_write(dir, "ui.json", &bytes),
        Err(error) => log::warn!("saving settings: {error}"),
    }
    if inner.autosaves() && inner.session.dirty {
        let _ = inner.run("file.save", serde_json::json!({}));
    }''',
    },
    "designcraft": {
        "load": '''if let Some(bytes) = persist_read(dir, "ui.json") {
        if let Ok(ui) = @UI@::UiState::from_preferences_json(&bytes) {
            inner.ui = ui;
        }
    }
    if let Some(bytes) = persist_read(dir, "prefs.json") {
        if let Ok(prefs) = serde_json::from_slice::<@ENGINE@::Prefs>(&bytes) {
            inner.session.prefs = prefs;
        }
    }
    let recovery_root = dir.join("Recovery");
    if let Ok(run_dir) = @ENGINE@::recovery::run_dir(&recovery_root) {
        inner.session.recovery_dir = Some(run_dir);
        let _ = inner.session.execute("file.recovery.open", &serde_json::json!({}));
    }''',
        "save": '''if let Ok(bytes) = serde_json::to_vec_pretty(&inner.ui) {
        persist_write(dir, "ui.json", &bytes);
    }
    if let Ok(bytes) = serde_json::to_vec_pretty(&inner.session.prefs) {
        persist_write(dir, "prefs.json", &bytes);
    }
    if inner.session.recovery_dir.is_some() && inner.session.documents().iter().any(|d| d.is_dirty()) {
        let _ = inner.session.execute("file.recovery.save", &serde_json::json!({}));
    }''',
    },
    "lightcraft": {
        "load": '''if let Some(bytes) = persist_read(dir, "ui.json") {
        match serde_json::from_slice::<@UI@::UiState>(&bytes) {
            Ok(ui) => inner.ui = ui.sanitized(),
            Err(error) => log::warn!("settings: {error}"),
        }
    }
    let lib_dir = dir.join("library");
    inner.ui.settings.library_path = lib_dir.to_string_lossy().into_owned();
    if let Err(error) = inner.session.open_library(&lib_dir, false) {
        log::warn!("opening library in {}: {error}", lib_dir.display());
    }''',
        "save": '''if let Ok(bytes) = serde_json::to_vec_pretty(&inner.ui) {
        persist_write(dir, "ui.json", &bytes);
    }
    let _ = inner.session.persist();
    inner.session.save_view();
    let _ = inner.session.save_prefs();''',
    },
    "gridcraft": {
        "load": '''let mut ui_loaded = false;
    if let Some(bytes) = persist_read(dir, "ui.json") {
        if let Ok(ui) = serde_json::from_slice::<@UI@::UiState>(&bytes) {
            inner.ui = ui;
            ui_loaded = true;
        }
    }
    // Follow the system's light/dark appearance until the user chooses one in the app, as the
    // desktop launcher sets `system_theme` before loading saved preferences. Builds before this
    // default saved the untouched (system_theme=false, dark=false) default into ui.json, which
    // is indistinguishable from an explicit Light choice except that no migration marker was
    // written yet, so that one case is migrated once; an explicit Dark choice is untouched.
    let migrated = persist_read(dir, ".system_theme_defaulted").is_some();
    if !ui_loaded || (!migrated && !inner.ui.system_theme && !inner.ui.dark) {
        inner.ui.system_theme = true;
    }
    if !migrated {
        persist_write(dir, ".system_theme_defaulted", b"1");
    }
    if let Some(bytes) = persist_read(dir, "prefs.json") {
        if let Ok(prefs) = serde_json::from_slice(&bytes) {
            inner.session.prefs = prefs;
        }
    }''',
        "save": '''if let Ok(bytes) = serde_json::to_vec_pretty(&inner.ui) {
        persist_write(dir, "ui.json", &bytes);
    }
    if let Ok(bytes) = serde_json::to_vec_pretty(&inner.session.prefs) {
        persist_write(dir, "prefs.json", &bytes);
    }''',
    },
    "deckcraft": {
        "load": '''let (ui, prefs) = @UI@::settings::load(dir);
    if let Some(ui) = ui {
        inner.ui = ui;
    }
    if let Some(prefs) = prefs {
        inner.session.prefs = prefs;
    }''',
        "save": '''@UI@::settings::save(dir, &inner.ui, &inner.session.prefs);''',
    },
    "soundcraft": {
        "load": '''if let Some(bytes) = persist_read(dir, "ui.json") {
        if let Ok(ui) = serde_json::from_slice::<@UI@::UiState>(&bytes) {
            inner.ui = ui;
        }
    }
    inner.autosave_dir = Some(dir.join("autosave"));
    inner.leftovers = @ENGINE@::autosave::leftovers(&dir.join("autosave"));''',
        "save": '''if let Ok(bytes) = serde_json::to_vec_pretty(&inner.ui) {
        persist_write(dir, "ui.json", &bytes);
    }
    if inner.engine.is_dirty() && inner.engine.path.is_some() {
        let _ = inner.run("session.save", serde_json::json!({}));
    }''',
    },
    "cadcraft": {
        "load": '''if let Some(bytes) = persist_read(dir, "prefs.json") {
        if let Ok(json) = std::str::from_utf8(&bytes) {
            inner.load_prefs(json);
        }
    }
    if let Some(bytes) = persist_read(dir, "profile.json") {
        if let Ok(json) = std::str::from_utf8(&bytes) {
            inner.load_profile(json);
        }
    }
    if let Some(bytes) = persist_read(dir, "autosave.json") {
        if let Ok(json) = std::str::from_utf8(&bytes) {
            @UI@::autosave::load_prefs(json);
        }
    }
    inner.enable_autosave(&dir.join("autosave"));
    inner.session.set_lisp_support_dir(Some(dir.join("support")));''',
        "save": '''persist_write(dir, "prefs.json", inner.prefs_json().as_bytes());
    persist_write(dir, "profile.json", inner.profile_json().as_bytes());
    persist_write(dir, "autosave.json", @UI@::autosave::prefs_json().as_bytes());
    if inner.session.docs.iter().any(|d| d.is_dirty() && d.path.is_some()) {
        let _ = inner.run("qsave", serde_json::json!({}));
    }''',
    },
    "effectcraft": {
        "load": '''inner.session.autosave.background = true;
    inner.session.config = Some(std::sync::Arc::new(@ENGINE@::config::DirConfig::new(dir)));
    inner.session.load_settings();
    if let Some(recovery) = inner.session.begin_recovery() {
        inner.offer_recovery(recovery);
    }''',
        "save": '''inner.session.save_prefs();
    if inner.session.is_dirty() {
        let _ = inner.session.autosave_now();
        let _ = inner.session.autosave_wait();
    }''',
    },
    "filmcraft": {
        "load": '''let cfg = @ENGINE@::autosave::AutosaveConfig::new(dir.to_path_buf());
    if let Err(error) = inner.session.start_autosave(cfg) {
        log::warn!("auto-save and crash recovery unavailable: {error}");
    } else if !inner.session.recovery_candidates().is_empty() {
        inner.dialog = Some(@UI@::Dialog::Recovery);
    }''',
        "save": '''let prefs = inner.session.prefs.clone();
    if let Err(error) = inner.session.set_prefs(prefs) {
        log::warn!("saving preferences: {error}");
    }
    let _ = inner.session.execute("file.autoSaveNow", serde_json::json!({}));
    inner.session.sync_persistence();
    if let Some(p) = inner.session.persistence.as_ref() {
        p.flush();
    }''',
    },
    "pdfcraft": {
        "load": '''let _ = dir;
    let settings = @UI@::settings::open();
    inner.apply_settings(settings.get());
    inner.attach_settings(settings);''',
        "save": '''let _ = dir;
    struct NoopStorage;
    impl eframe::Storage for NoopStorage {
        fn get_string(&self, _key: &str) -> Option<String> { None }
        fn set_string(&mut self, _key: &str, _value: String) {}
        fn remove_string(&mut self, _key: &str) {}
        fn flush(&mut self) {}
    }
    let mut storage = NoopStorage;
    eframe::App::save(inner, &mut storage);''',
    },
    "figcraft": {
        "load": '''if let Some(bytes) = persist_read(dir, "state.json") {
        if let Ok(value) = serde_json::from_slice::<serde_json::Value>(&bytes) {
            if let Some(prefs) = value.get("prefs").and_then(|p| serde_json::from_value::<@ENGINE@::Prefs>(p.clone()).ok()) {
                inner.session.prefs = prefs;
            }
        }
    }''',
        "save": '''match serde_json::to_string(&serde_json::json!({ "prefs": inner.session.prefs })) {
        Ok(json) => persist_write(dir, "state.json", json.as_bytes()),
        Err(error) => log::warn!("saving preferences: {error}"),
    }''',
    },
    "solidcraft": {
        "load": '''if let Some(bytes) = persist_read(dir, "prefs.json") {
        if let Ok(prefs) = std::str::from_utf8(&bytes) {
            inner.load_prefs(prefs);
        }
    }''',
        "save": '''persist_write(dir, "prefs.json", inner.prefs().as_bytes());''',
    },
    "materialcraft": {
        "load": '''if let Some(bytes) = persist_read(dir, "ui.json") {
        if let Ok(ui) = serde_json::from_slice::<@UI@::UiState>(&bytes) {
            inner.ui = ui;
            inner.apply_prefs();
        }
    }''',
        "save": '''if let Ok(bytes) = serde_json::to_vec_pretty(&inner.ui) {
        persist_write(dir, "ui.json", &bytes);
    }''',
    },
    "texturecraft": {
        "load": '''if let Some(bytes) = persist_read(dir, "ui.json") {
        if let Ok(ui) = serde_json::from_slice::<@UI@::UiState>(&bytes) {
            inner.ui = ui;
        }
    }''',
        "save": '''if let Ok(bytes) = serde_json::to_vec_pretty(&inner.ui) {
        persist_write(dir, "ui.json", &bytes);
    }''',
    },
}

# ---- UI scale on high-density screens -----------------------------------------------------------
# A dense screen (more than 600 dpi, see SafActivity.isHighDensityDevice) already draws the system
# interface very large, so the app's own interface scale has to be set explicitly or it comes out
# oversized. Screens at or below that density — tablets in particular — are left untouched: the app
# keeps its own default, Auto, which is the display scale Android reports and is comfortable there.
#
# The choice is remembered in a `device_class` sidecar (`device_scale_first_time`), so a first
# launch, and an upgrade from a version without this bootstrap, get the scale once, while a user's
# own later change is kept.
#
# The apps do not share one scale key or representation (int percent, choice string, f32 factor,
# `InterfaceSize` percentage), so each entry below spells out, per app, the Rust run after
# `persist_load` (against the loaded state) on such a screen. The values are the ones each app's own
# settings JSON stores — e.g. EffectCraft's `uiScale` is a percent, WordCraft's an absolute
# `InterfaceSize`, DesignCraft's `uiScale` a factor — so the app accepts them like its own.
# LightCraft has no persisted interface scale at all, so it is absent and untouched. PhotoCraft and
# SubCraft ship their own launchers and carry their own copy of this bootstrap; VectorCraft is
# listed here only so the builder's table is complete (its adapter's copy is the one that runs).
# `@UI@`/`@ENGINE@` are filled in like the recipes above.
UI_SCALE_BOOTSTRAP = {
    "effectcraft": '''let _ = inner.session.execute("prefs.set", serde_json::json!({"key": "appearance.uiScale", "value": "75"}));''',
    # FilmCraft's uiScale is absolute pixels-per-point ("100" = 1 px/pt), like PhotoCraft ("150")
    # and WordCraft (150%); "75" made mobile UI tiny, so high-density screens get "150".
    "filmcraft": '''let _ = inner.session.execute("prefs.set", serde_json::json!({"key": "appearance.uiScale", "value": "150"}));''',
    # VectorCraft's scale is a factor (1.0 is the system's own size); 0.75 gives the canvas more room.
    "vectorcraft": '''let _ = inner.session.execute("prefs.set", serde_json::json!({"key": "uiScaling", "value": 0.75}));''',
    # WordCraft's sizes are absolute ("100%" is one screen pixel per point, not the system's scale),
    # so a dense screen gets 150 % of that baseline.
    "wordcraft": '''inner.ui.interface_size = @UI@::theme::InterfaceSize::from_percent(150.0).unwrap_or_default();''',
    "designcraft": '''inner.ui.ui_scale = 0.75;''',
    "deckcraft": '''inner.ui.ui_scale = 0.75;''',
    # SoundCraft's slider tops out at 1.5 (set to 0.75 / 75% for mobile).
    "soundcraft": '''inner.ui.ui_scale = 0.75;''',
    # GridCraft's scale is a percentage (75–200).
    "gridcraft": '''inner.ui.interface_scale = 75;''',
    "pdfcraft": '''inner.ui_scale = @UI@::ui_scale::valid(1.5);''',
    # FigCraft keeps the scale in the engine's preferences, as a factor.
    "figcraft": '''inner.session.prefs.ui_scale = 0.75;''',
    "cadcraft": '''inner.options.interface_scale = 0.75;''',
    # Mobile apps scaled to 75%.
    "subcraft": '''inner.ui.ui_scale = 0.75;''',
    # MaterialCraft/TextureCraft keep the scale in their UiState prefs (a factor, applied per
    # frame); without this they render at the full system density on phones.
    "materialcraft": '''inner.ui.prefs.ui_scale = 0.75;
inner.apply_prefs();''',
    "texturecraft": '''inner.ui.prefs.ui_scale = 0.75;''',
}

# Run once right after `persist_load`, to open a launch on the app's own homepage instead of an
# empty document. The desktop apps do this in their `main.rs` (Word: a Start screen when launched
# without a document, `#766`; the rest open the File tab's Backstage Home). The generated launcher
# reaches the same public method/command, so a launch shows Blank document / templates / Recent —
# and nothing the loader applied can overwrite it, since it runs after `persist_load`.
# `@UI@` becomes the app's UI crate ident, like the recipes above.
PERSIST_AFTER_LOAD = {
    "wordcraft": "            inner.start_screen();\n"
    "            // Phones: start with the ribbon collapsed (one-time, marker-guarded) so the\n"
    "            // page gets the height; the tab row's collapse control expands it again.\n"
    "            if !dir.join(\"wordcraft_ribbon_collapsed\").exists() {\n"
    "                let _ = inner.run(\"ui.collapseRibbon\", serde_json::json!({}));\n"
    "                persist_write(dir, \"wordcraft_ribbon_collapsed\", b\"1\");\n"
    "            }\n",
    "gridcraft": "            inner.open_backstage(@UI@::backstage::Page::Home);\n",
    "deckcraft": "            inner.open_backstage(@UI@::backstage::Page::Home);\n",
}

# WordCraft with its own settings store (see `wordcraft_settings`): `WordApp::with_settings` has
# applied the settings before the shell loads anything, and the app saves them through the store
# each frame, so the launcher only flushes the store when Android may stop the app. The `ui.json`
# earlier launchers wrote is left alone, for the store's one-time import.
#
# The interface size reaches the screen now. It never did before, so a size saved before #247 was
# chosen without being seen, and the high-density bootstrap saved 150 % for a phone: WordCraft's
# sizes are absolute (150 % is 1.5 screen pixels per point), while Auto, which every phone has been
# drawing at, is the screen's own density (about 2.6-3.5), so 150 % would draw the interface at
# about half the size it has always had. The bootstrap is dropped for WordCraft, and a size from
# before #247 (settings not read from WordCraft's own config.toml) goes back to Auto, once. The
# `wordcraft_interface_size` marker is written only once that reset is saved, so a launch that
# ends before the store's first save, or a store that cannot save, resets the imported size again;
# a size chosen after the fix is read from config.toml and kept.
if wordcraft_settings and not wordcraft_islahi_recipe:
    PERSIST_RECIPES["wordcraft"] = {
        "load": '''    // Until #247 no interface size reached the screen, so a size saved before it was chosen
    // without being seen (a phone had 150 % saved for it). Such a size, one not read from
    // WordCraft's own config.toml, goes back to Auto once. The marker is written only when that is
    // saved, so a launch that ends first, or a store that cannot save, resets it again next time.
    if !dir.join("wordcraft_interface_size").exists() {
        let before_247 = !WORDCRAFT_SETTINGS_FROM_FILE.load(std::sync::atomic::Ordering::Relaxed);
        let mut saved = true;
        if before_247 && inner.ui.interface_size != @UI@::theme::InterfaceSize::AUTO {
            inner.ui.interface_size = @UI@::theme::InterfaceSize::AUTO;
            saved = save_wordcraft_settings(inner.prefs());
        }
        if saved {
            persist_write(dir, "wordcraft_interface_size", b"auto");
        }
    }''',
        "save": '''// The store keeps its own folder (WordCraft's settings folder).
    let _ = dir;
    let _ = save_wordcraft_settings(inner.prefs());
    if inner.autosaves() && inner.session.dirty {
        let _ = inner.run("file.save", serde_json::json!({}));
    }''',
    }
if wordcraft_islahi_recipe:
    UI_SCALE_BOOTSTRAP.pop("wordcraft", None)

# Shared Rust helpers the recipes above call (single braces: not interpolated as format fields).
PERSIST_SUPPORT = r'''
fn migrate_dir_contents(src: &std::path::Path, dst: &std::path::Path) {
    if !src.is_dir() {
        return;
    }
    let _ = std::fs::create_dir_all(dst);
    if let Ok(entries) = std::fs::read_dir(src) {
        for entry in entries.flatten() {
            let src_path = entry.path();
            let file_name = entry.file_name();
            let dst_path = dst.join(file_name);
            if src_path.is_dir() {
                migrate_dir_contents(&src_path, &dst_path);
                let _ = std::fs::remove_dir(&src_path);
            } else if src_path.is_file() {
                if std::fs::rename(&src_path, &dst_path).is_err() {
                    if std::fs::copy(&src_path, &dst_path).is_ok() {
                        let _ = std::fs::remove_file(&src_path);
                    }
                }
            }
        }
    }
    let _ = std::fs::remove_dir(src);
}

/// The app's private storage directory. Android exposes two: the internal one
/// (`/data/user/0/<pkg>/files`), which a file manager or a computer never sees, and the app-specific
/// external one (`/storage/emulated/0/Android/data/<pkg>/files`), which the user can reach over USB
/// or MTP without root. The external directory is preferred so the settings, autosaves and exported
/// documents are actually findable; the internal directory is the fallback for the rare device where
/// external storage is unmounted or unavailable. Both survive restarts and app updates.
fn app_data_dir(app: &AndroidApp) -> Option<std::path::PathBuf> {
    if let Some(path) = app.external_data_path() {
        let s = path.to_string_lossy();
        if s.contains("/Android/data/") {
            let replaced = s.replace("/Android/data/", "/Android/media/");
            let media_path = std::path::PathBuf::from(replaced);
            let _ = std::fs::create_dir_all(&media_path);
            if path.exists() && path != media_path {
                migrate_dir_contents(&path, &media_path);
            }
            if let Some(parent) = path.parent() {
                if parent.exists() {
                    if let Ok(entries) = std::fs::read_dir(parent) {
                        for entry in entries.flatten() {
                            let ep = entry.path();
                            if ep != path {
                                if let Some(name) = ep.file_name() {
                                    let dst = media_path.join(name);
                                    if ep.is_dir() {
                                        migrate_dir_contents(&ep, &dst);
                                    } else {
                                        let _ = std::fs::rename(&ep, &dst);
                                    }
                                }
                            }
                        }
                    }
                }
            }
            return Some(media_path);
        }
        return Some(path);
    }
    app.internal_data_path()
}

/// Internal app-private directory for lockable config, state, cache, and temp files so `flock`
/// and atomic rename do not hit external FUSE `MediaProvider` stalls or I/O errors.
fn internal_persist_base(app: &AndroidApp) -> Option<std::path::PathBuf> {
    app.internal_data_path().or_else(|| app_data_dir(app))
}

fn migrate_persist_tree(src: &std::path::Path, dst: &std::path::Path) {
    if src == dst || !src.is_dir() {
        return;
    }
    let Ok(entries) = std::fs::read_dir(src) else { return };
    for entry in entries.flatten() {
        let from = entry.path();
        let name = entry.file_name();
        if name.to_string_lossy().ends_with(".lock") {
            continue;
        }
        let to = dst.join(&name);
        if from.is_dir() {
            let _ = std::fs::create_dir_all(&to);
            migrate_persist_tree(&from, &to);
        } else if !to.exists() {
            if let Some(parent) = to.parent() {
                let _ = std::fs::create_dir_all(parent);
            }
            let _ = std::fs::copy(&from, &to);
        }
    }
}

/// The app's internal files directory plus a `config` subfolder, where settings, preferences and
/// recent-files lists are kept. The folder survives restarts and app updates without hitting FUSE
/// `flock` errors.
fn persist_dir(app: &AndroidApp) -> Option<std::path::PathBuf> {
    internal_persist_base(app).map(|base| base.join("config"))
}

/// Point the platform path helpers at internal app-private storage before the app reads them, so
/// settings locks, autosave, recovery copies, caches, and temp files avoid external FUSE stalls.
#[allow(unused_unsafe)]
fn install_persist_env(app: &AndroidApp) {
    let Some(persist_base) = internal_persist_base(app) else { return };
    let data_base = app_data_dir(app).unwrap_or_else(|| persist_base.clone());
    let config = persist_base.join("config");
    let cache = persist_base.join("cache");
    let tmp = persist_base.join("tmp");
    let state_dir = persist_base.join("state");
    let _ = std::fs::create_dir_all(config.join(".config"));
    let _ = std::fs::create_dir_all(&cache);
    let _ = std::fs::create_dir_all(&tmp);
    let _ = std::fs::create_dir_all(&state_dir);
    let legacy_config = data_base.join("config");
    if legacy_config != config && legacy_config.is_dir() {
        migrate_persist_tree(&legacy_config, &config);
    }
    // SAFETY: `android_main` runs before the app starts any worker thread, so no other thread is
    // reading the environment here.
    unsafe {
        std::env::set_var("XDG_CONFIG_HOME", &config);
        std::env::set_var("XDG_CACHE_HOME", &cache);
        std::env::set_var("XDG_DATA_HOME", &data_base);
        std::env::set_var("XDG_STATE_HOME", &state_dir);
        std::env::set_var("TMPDIR", &tmp);
        let internal = app.internal_data_path().map(|p| p.join("models")).unwrap_or_else(|| data_base.join("models"));
        let external = data_base.join("models");
        if !internal.join("text-detection.onnx").is_file() || !internal.join("text-recognition.onnx").is_file() {
            let _ = std::fs::create_dir_all(&internal);
            for name in ["text-detection.onnx", "text-recognition.onnx"] {
                if let Ok(cname) = std::ffi::CString::new(format!("models/{name}")) {
                    if let Some(mut asset) = app.asset_manager().open(&cname) {
                        let dest = internal.join(name);
                        if let Ok(mut f) = std::fs::File::create(&dest) {
                            let _ = std::io::copy(&mut asset, &mut f);
                        }
                    }
                }
            }
        }
        if internal.join("text-detection.onnx").is_file() {
            std::env::set_var("PDFCRAFT_MODELS", &internal);
        } else {
            std::env::set_var("PDFCRAFT_MODELS", &external);
        }
    }
    log::info!("settings directory: {}", config.display());
}

#[allow(dead_code)]
fn persist_read(dir: &std::path::Path, name: &str) -> Option<Vec<u8>> {
    std::fs::read(dir.join(name)).ok()
}

/// Write `bytes` to `dir/name` through a temporary file renamed over the old one, so a crash leaves
/// the old file or the new one whole, never a truncated one. Skips the disk write completely when
/// the exact same bytes were already persisted in this session.
#[allow(dead_code)]
fn persist_write(dir: &std::path::Path, name: &str, bytes: &[u8]) {
    static LAST_WRITTEN: std::sync::OnceLock<
        std::sync::Mutex<std::collections::HashMap<std::path::PathBuf, Vec<u8>>>,
    > = std::sync::OnceLock::new();
    let path = dir.join(name);
    let cache = LAST_WRITTEN.get_or_init(|| std::sync::Mutex::new(std::collections::HashMap::new()));
    if let Ok(guard) = cache.lock() {
        if guard.get(&path).is_some_and(|prev| prev.as_slice() == bytes) {
            return;
        }
    }
    if let Err(error) = std::fs::create_dir_all(dir) {
        log::warn!("settings: {}: {error}", dir.display());
        return;
    }
    let temporary = path.with_extension("tmp");
    let written = std::fs::write(&temporary, bytes).and_then(|()| std::fs::rename(&temporary, &path));
    match written {
        Ok(()) => {
            if let Ok(mut guard) = cache.lock() {
                guard.insert(path, bytes.to_vec());
            }
        }
        Err(error) => {
            log::warn!("settings: {}: {error}", path.display());
        }
    }
}

/// Whether the high-density UI scale should be applied to this launch, and the sidecar that
/// remembers that it was.
///
/// The scale belongs to the *device*, but the settings file it lands in belongs to the *user*: it is
/// written on the first launch and never revisited, so
///   * a screen that later stops being high-density (a foldable, an external display, a display-size
///     change) kept the old scale, and
///   * an install that already had a settings file — an upgrade from a version before this
///     bootstrap existed — never got it at all, so an updated app and a freshly installed one
///     behaved differently.
///
/// The choice is remembered in its own sidecar (`device_class`), separate from the app's settings,
/// so "first launch" means "the scale has not been set for this device yet", not "first launch of
/// this file". A user who changes the scale by hand keeps it: the sidecar already says it was
/// applied, so nothing is re-applied.
#[allow(dead_code)]
fn device_scale_pending(dir: &std::path::Path) -> bool {
    // Check only: the marker is written after the bootstrapped scale has been saved, so a
    // launch that dies in between retries the bootstrap instead of losing the scale forever.
    !std::fs::read_to_string(dir.join("device_class")).ok().is_some_and(|saved| saved.trim() == "scaled")
}
'''

PERSIST_METHODS = r'''
    /// Save settings, preferences and the recent-files list periodically, debounced while the user
    /// is actively typing so synchronous document/settings disk writes never stutter keystrokes.
    /// Android can kill a backgrounded app without a clean exit, so `persist_now` still flushes
    /// immediately on focus loss and exit, and continuous typing still flushes every 15 seconds.
    fn persist_tick(&mut self) {
        let Some(dir) = self.persist.clone() else { return };
        let now = std::time::Instant::now();
        let since_last = self.persist_last.map(|last| now.duration_since(last));
        if since_last.is_some_and(|elapsed| elapsed < std::time::Duration::from_secs(5)) {
            return;
        }
        let typing_active = self
            .persist_last_input
            .is_some_and(|last| now.duration_since(last) < std::time::Duration::from_secs(3));
        if typing_active
            && since_last.is_none_or(|elapsed| elapsed < std::time::Duration::from_secs(15))
        {
            return;
        }
        self.persist_last = Some(now);
        persist_save(&mut self.inner, &dir);
    }

    /// Save now: the window lost focus (the app is being backgrounded) or it is exiting.
    fn persist_now(&mut self) {
        if let Some(dir) = self.persist.clone() {
            persist_save(&mut self.inner, &dir);
        }
        self.saf_state.mirror.flush(&self.saf_bridge);
    }
'''

PERSIST_HOOK = '''        if raw.events.iter().any(|event| {
            matches!(
                event,
                egui::Event::Key { pressed: true, .. }
                    | egui::Event::Text(_)
                    | egui::Event::Ime(_)
            )
        }) {
            self.persist_last_input = Some(std::time::Instant::now());
        }
        if raw.events.iter().any(|event| matches!(event, egui::Event::WindowFocused(false))) {
            self.persist_now();
        }
'''

PERSIST_ON_EXIT = '''
    fn on_exit(&mut self) {
        self.persist_now();
    }
'''

PERSIST_ON_EXIT_GLOW = '''
    fn on_exit(&mut self, _gl: Option<&eframe::glow::Context>) {
        self.persist_now();
    }
'''

# Prune the staged working copies under `media/` (see SafActivity.newStageFile) once the app no
# longer refers to them. The copy is a cache of a document whose original lives at its SAF
# location, so deleting it loses nothing while keeping `Android/data/<pkg>/files` small — which is
# the whole point of the directory being user-visible. `__RECENT__`/`__OPEN__` are filled in per
# app: expressions yielding the current recent-file paths and the paths of open documents.
STAGED_SWEEP_METHODS = r'''
    /// The staged copy of a document, if `path` names one: a *direct* child of the app's own
    /// `media/` directory. Anything else on the device is never touched.
    fn staged_media_file(bridge: &saf::Bridge, path: &str) -> Option<std::path::PathBuf> {
        let files = bridge.files_dir().ok()?;
        let media = files.join("media");
        let file = std::path::PathBuf::from(path);
        (file.parent() == Some(media.as_path())).then_some(file)
    }

    /// Delete every staged copy under `media/` that neither the recent list nor an open document
    /// refers to, sparing files written in the last minute (a document may be mid-import). This
    /// clears out copies orphaned before this pruning existed, or by an app killed mid-session.
    fn staged_sweep_orphans(bridge: &saf::Bridge, recent: &[String], open: &[String]) {
        let Ok(files) = bridge.files_dir() else { return };
        let media = files.join("media");
        let Ok(entries) = std::fs::read_dir(&media) else { return };
        for entry in entries.flatten() {
            let path = entry.path();
            if recent.iter().any(|keep| std::path::Path::new(keep) == path.as_path())
                || open.iter().any(|keep| std::path::Path::new(keep) == path.as_path())
            {
                continue;
            }
            let Ok(meta) = entry.metadata() else { continue };
            if !meta.is_file() {
                continue;
            }
            let fresh = meta
                .modified()
                .ok()
                .and_then(|at| at.elapsed().ok())
                .is_some_and(|age| age < std::time::Duration::from_secs(60));
            if fresh {
                continue;
            }
            let name = path.to_string_lossy().into_owned();
            match std::fs::remove_file(&path) {
                Ok(()) => log::info!("deleted an orphaned staged copy: {name}"),
                Err(error) => log::warn!("could not delete the staged copy {name}: {error}"),
            }
        }
    }

    /// When an entry leaves the recent-files list (the list is cleared, an entry is removed with
    /// its ×, or it ages out of the capped list) and no open document is showing that file, its
    /// staged copy under `media/` is deleted: the document's original still lives at its SAF
    /// location. The `uri:` mapping in SharedPreferences is deliberately kept, so re-opening the
    /// same document reuses the same path and a later save still reaches the original. A delayed
    /// sweep of the whole directory clears out copies this diff never saw (an older session, or a
    /// crash); it runs once, half a minute after start, to let session restore finish first.
    fn staged_prune_tick(&mut self) {
        let now = std::time::Instant::now();
        if self.staged_last.is_some_and(|last| now.duration_since(last) < std::time::Duration::from_secs(2)) {
            return;
        }
        self.staged_last = Some(now);
        let current: Vec<String> = __RECENT__;
        let open: Vec<String> = __OPEN__;
        for stale in self.staged_seen.iter().filter(|path| !current.contains(*path) && !open.contains(*path)) {
            let Some(file) = Self::staged_media_file(&self.saf_bridge, stale) else { continue };
            match std::fs::remove_file(&file) {
                Ok(()) => log::info!("deleted the staged copy of a recent file the app let go: {stale}"),
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
                Err(error) => log::warn!("could not delete the staged copy {stale}: {error}"),
            }
        }
        if self.staged_sweep_at.is_some_and(|at| std::time::Instant::now() >= at) {
            self.staged_sweep_at = None;
            Self::staged_sweep_orphans(&self.saf_bridge, &current, &open);
        }
        self.staged_seen = current;
    }
'''

_persist = PERSIST_RECIPES.get(app)
if deckcraft_platform_new:
    _persist = None
if wordcraft_islahi_recipe:
    _persist = {
        "load": '''if !dir.join("wordcraft_interface_size").exists() {
        let before_247 = !WORDCRAFT_SETTINGS_FROM_FILE.load(std::sync::atomic::Ordering::Relaxed);
        let mut saved = true;
        if before_247 && inner.ui.interface_size != @UI@::theme::InterfaceSize::AUTO {
            inner.ui.interface_size = @UI@::theme::InterfaceSize::AUTO;
            saved = false;
            if let Some(settings) = WORDCRAFT_SETTINGS.lock().unwrap_or_else(|e| e.into_inner()).clone() {
                let mut store = settings.lock();
                store.set(inner.prefs());
                saved = store.flush().is_ok();
            }
        }
        if saved {
            persist_write(dir, "wordcraft_interface_size", b"auto");
        }
    }''',
        "save": '''let _ = dir;
    if let Some(settings) = WORDCRAFT_SETTINGS.lock().unwrap_or_else(|e| e.into_inner()).clone() {
        let current = inner.prefs();
        let mut store = settings.lock();
        store.set(current);
        if let Err(error) = store.flush() {
            log::warn!("saving settings: {error}");
        }
    }
    if inner.autosaves() && inner.session.dirty {
        let _ = inner.run("file.save", serde_json::json!({}));
    }''',
    }
if _persist:
    _load = _persist["load"].replace("@UI@", ui_ident).replace("@ENGINE@", engine_ident)
    _save = _persist["save"].replace("@UI@", ui_ident).replace("@ENGINE@", engine_ident)
    persist_support = PERSIST_SUPPORT + f'''
fn persist_load(inner: &mut {app_type}, dir: &std::path::Path) {{
{_load}
}}

fn persist_save(inner: &mut {app_type}, dir: &std::path::Path) {{
{_save}
}}
'''
    persist_fields = "\n    persist: Option<std::path::PathBuf>,\n    persist_last: Option<std::time::Instant>,\n    persist_last_input: Option<std::time::Instant>,"
    # Open a launch on the app's own homepage (see PERSIST_AFTER_LOAD); runs after `persist_load`.
    _after = PERSIST_AFTER_LOAD.get(app, "").replace("@UI@", ui_ident)
    _bootstrap = UI_SCALE_BOOTSTRAP.get(app)
    if _bootstrap:
        # Give the app its own UI-scale default on a high-density screen, once (`device_scale_first_time`,
        # whose `device_class` sidecar keeps this independent of the settings file — so an upgrade
        # gets it too, while a user's own later change is kept). Every other screen is left at the
        # app's own default — Auto, the display scale Android reports — which is already comfortable
        # there.
        #
        # The scale runs *after* `persist_load` (so nothing the loader applies can overwrite it) and
        # is written straight back by `persist_save`.
        _scale = _bootstrap.replace("@UI@", ui_ident).replace("@ENGINE@", engine_ident)
        _filmcraft_upgrade = (
            "            else if !dir.join(\"filmcraft_scale_150\").exists() {\n"
            "                persist_write(dir, \"filmcraft_scale_150\", b\"1\");\n"
            "                if device_is_high_density(&app) == Some(true) && inner.session.prefs.appearance.ui_scale == \"75\" {\n"
            f"                    {_scale}\n"
            "                    persist_save(&mut inner, dir);\n"
            "                }\n"
            "            }\n"
            if app == "filmcraft"
            else ""
        )
        _bootstrap_body = (
            "let persist = persist_dir(&app);\n"
            "        if let Some(dir) = &persist {\n"
            "            persist_load(&mut inner, dir);\n"
            + _after
            + "            if device_is_high_density(&app) == Some(true) && device_scale_pending(dir) {\n"
            f"                {_scale}\n"
            + ("                persist_write(dir, \"filmcraft_scale_150\", b\"1\");\n" if app == "filmcraft" else "")
            + "                persist_save(&mut inner, dir);\n"
            + "                persist_write(dir, \"device_class\", b\"scaled\");\n"
            "            }\n"
            + _filmcraft_upgrade
            + "        }\n"
            "        "
        )
    else:
        _bootstrap_body = (
            "let persist = persist_dir(&app);\n"
            "        if let Some(dir) = &persist {\n"
            "            persist_load(&mut inner, dir);\n"
            + _after
            + "        }\n"
            "        "
        )
    persist_new_body = _bootstrap_body
    persist_new_init = ", persist, persist_last: Some(std::time::Instant::now()), persist_last_input: None"
    persist_methods = PERSIST_METHODS
    persist_logic = "        self.persist_tick();\n"
    persist_hook = PERSIST_HOOK
    if app == "wordcraft":
        if wordcraft_islahi_recipe:
            persist_hook += """        if raw.events.iter().any(|event| matches!(event, egui::Event::WindowFocused(true))) {
            load_wordcraft_user_fonts_with_ctx(&self.app, Some(ctx));
        }
"""
        else:
            persist_hook += """        if raw.events.iter().any(|event| matches!(event, egui::Event::WindowFocused(true))) {
            load_wordcraft_user_fonts(&self.app);
        }
"""
    if app == "figcraft":
        persist_hook += """        if raw.events.iter().any(|event| matches!(event, egui::Event::WindowFocused(true))) {
            system_fonts::refresh_font_links();
            let ctx_fonts = ctx.clone();
            std::thread::spawn(move || {
                let rescan = figcraft_text::rescan_system_fonts();
                if !rescan.changed.is_empty() {
                    ctx_fonts.request_repaint();
                }
            });
        }
"""
    lock_path = Path("Cargo.lock")
    eframe_has_glow = False
    if lock_path.is_file():
        lock_text = lock_path.read_text(errors="replace")
        m = re.search(r'\[\[package\]\]\s+name = "eframe".*?dependencies = \[(.*?)\]', lock_text, re.DOTALL)
        if m and '"glow"' in m.group(1):
            eframe_has_glow = True
    if app == "pdfcraft":
        eframe_has_glow = True

    if wordcraft_islahi_recipe:
        persist_on_exit = (
            "\n    fn on_exit(&mut self, _gl: Option<&eframe::glow::Context>) {\n"
            "        if let Some(spool) = WORDCRAFT_SPOOL.lock().unwrap_or_else(|e| e.into_inner()).clone() {\n"
            "            spool.shutdown();\n"
            "        }\n"
            "        self.inner.session.finish_recovery();\n"
            "        self.persist_now();\n"
            "    }\n"
            if eframe_has_glow
            else "\n    fn on_exit(&mut self) {\n"
            "        if let Some(spool) = WORDCRAFT_SPOOL.lock().unwrap_or_else(|e| e.into_inner()).clone() {\n"
            "            spool.shutdown();\n"
            "        }\n"
            "        self.inner.session.finish_recovery();\n"
            "        self.persist_now();\n"
            "    }\n"
        )
    else:
        persist_on_exit = PERSIST_ON_EXIT_GLOW if eframe_has_glow else PERSIST_ON_EXIT
    persist_env_call = "    install_persist_env(&android_app);\n"
    if wordcraft_settings and not wordcraft_islahi_recipe:
        # Before anything reads WordCraft's system language (see WORDCRAFT_SETTINGS).
        persist_env_call += "    wordcraft_system_language(&android_app);\n"
else:
    persist_support = ""
    persist_fields = ""
    persist_new_body = ""
    persist_new_init = ""
    persist_methods = ""
    persist_logic = ""
    persist_hook = ""
    persist_on_exit = ""
    persist_env_call = ""
if deckcraft_platform_new:
    persist_on_exit = "\n    fn on_exit(&mut self) {\n        self.inner.leave();\n    }\n"
# Staged-copy pruning (see STAGED_SWEEP_METHODS): only for apps whose recipe spells out how to
# read their recent list and open documents; the others keep whatever is under `media/`.
_staged = (saf or {}).get("recent_paths")
if _staged:
    staged_fields = "\n    staged_seen: Vec<String>,\n    staged_sweep_at: Option<std::time::Instant>,\n    staged_last: Option<std::time::Instant>,"
    staged_new_init = ", staged_seen: Vec::new(), staged_sweep_at: Some(std::time::Instant::now() + std::time::Duration::from_secs(30)), staged_last: None"
    staged_methods = STAGED_SWEEP_METHODS.replace("__RECENT__", _staged).replace("__OPEN__", (saf or {}).get("open_paths") or "Vec::new()")
    staged_logic = "        self.staged_prune_tick();\n"
else:
    staged_fields = ""
    staged_new_init = ""
    staged_methods = ""
    staged_logic = ""
control_tx_def = ""
control_init = ""
ctx_store = ""
if deckcraft_platform_new:
    control_tx_def = """pub static CONTROL_TX: std::sync::Mutex<Option<std::sync::mpsc::Sender<craft::automation::control::ControlRequest>>> = std::sync::Mutex::new(None);
pub static EGUI_CTX: std::sync::Mutex<Option<egui::Context>> = std::sync::Mutex::new(None);

"""
    control_init = ""
    ctx_store = """        if let Ok(mut g) = EGUI_CTX.lock() {
            *g = Some(ctx.clone());
        }
"""
elif app in ("cadcraft", "deckcraft", "designcraft", "lightcraft", "soundcraft") or (app == "wordcraft" and bool(re.search(r"pub (?:use .*::|struct )ControlRequest\b", ui_text))):
    control_tx_def = f"""pub static CONTROL_TX: std::sync::Mutex<Option<std::sync::mpsc::Sender<{ui_ident}::ControlRequest>>> = std::sync::Mutex::new(None);
pub static EGUI_CTX: std::sync::Mutex<Option<egui::Context>> = std::sync::Mutex::new(None);

"""
    control_init = """        let (control_tx, control_rx) = std::sync::mpsc::channel();
        if let Ok(mut g) = CONTROL_TX.lock() {
            *g = Some(control_tx);
        }
        inner = inner.with_control(control_rx);
"""
    ctx_store = """        if let Ok(mut g) = EGUI_CTX.lock() {
            *g = Some(ctx.clone());
        }
"""
elif app == "gridcraft":
    control_tx_def = f"""pub static CONTROL_TX: std::sync::Mutex<Option<std::sync::mpsc::Sender<{ui_ident}::ControlRequest>>> = std::sync::Mutex::new(None);
pub static EGUI_CTX: std::sync::Mutex<Option<egui::Context>> = std::sync::Mutex::new(None);

"""
    control_init = """        let (control_tx, control_rx) = std::sync::mpsc::channel();
        if let Ok(mut g) = CONTROL_TX.lock() {
            *g = Some(control_tx);
        }
        inner.control_rx = Some(control_rx);
"""
    ctx_store = """        if let Ok(mut g) = EGUI_CTX.lock() {
            *g = Some(ctx.clone());
        }
"""
elif app == "filmcraft" and filmcraft_new_ctx:
    control_tx_def = "pub static EGUI_CTX: std::sync::Mutex<Option<egui::Context>> = std::sync::Mutex::new(None);\n\n"
    ctx_store = """        if let Ok(mut g) = EGUI_CTX.lock() {
            *g = Some(ctx.clone());
        }
"""
elif app == "figcraft":
    control_tx_def = f"""pub static CONTROL_QUEUE: std::sync::Mutex<Vec<{ui_ident}::ControlRequest>> = std::sync::Mutex::new(Vec::new());
pub static EGUI_CTX: std::sync::Mutex<Option<egui::Context>> = std::sync::Mutex::new(None);

"""
    control_init = ""
    ctx_store = """        if let Ok(mut g) = EGUI_CTX.lock() {
            *g = Some(ctx.clone());
        }
        if let Ok(mut q) = crate::CONTROL_QUEUE.lock() {
            self.inner.control_queue.extend(q.drain(..));
        }
"""
# A type that does not implement `eframe::App` is an inner app state; its desktop `main.rs` wraps it
# in a tiny struct that forwards `logic`/`ui`. Emit the same wrapper here.
has_eframe_app = bool(re.search(r"impl\s+eframe::App\s+for\s+" + re.escape(app_type) + r"\b", ui_text))
has_logic = bool(re.search(r"\b(?:pub\s+)?fn\s+logic\b", ui_text)) and app != "figcraft"
has_raw_hook = bool(re.search(r"pub fn raw_input_hook\b", ui_text))
# A close guard: the app's own "may I close?" check. The desktop runs it when its window closes,
# so a document with unsaved changes asks first ("Do you want to quit without saving unsaved
# changes?"); the Android back button runs the very same check, so the app's own prompt appears
# instead of the app vanishing with unsaved work. Only the apps that have one are asked.
has_close_guard = bool(re.search(r"pub fn close_requested\s*\(\s*&(?:mut\s+)?self\b", ui_text))
# The flag such an app sets once the user answered that prompt ("Don't save", or the save
# finished). The desktop closes the window when it is set; on Android the activity finishes.
has_quit_flag = bool(re.search(r"pub quit_requested\b", ui_text))
if not re.search(r"\bServices\b|\bNoServices\b", construct) and "Services" not in ui_root and not spec:
    raise SystemExit(f"The UI crate does not visibly export Services; a custom adapter is required for {app}.")

# figcraft's `Services::pick_*` methods return a future on newer source releases and a plain
# Option on older ones. The recipe is written in the sync form, so rewrite it — and import the
# future type — to whatever the checked-out trait declares; otherwise a regenerated launcher
# cannot compile against the source it was generated from.
if saf and app == "figcraft" and re.search(r"fn pick_open\([^)]*\)\s*->\s*DialogFuture", ui_root):
    saf["imports"] += f"\nuse {ui_ident}::DialogFuture;"
    saf["services"] = re.sub(
        r"(fn pick_\w+\([^)]*\)) -> Option<[^>]*> \{\n(\s+)(.*?)\n\s*\}",
        lambda m: (
            f"{m.group(1)} -> DialogFuture {{\n"
            f"{m.group(2)}let result = {m.group(3).strip()};\n"
            f"{m.group(2)}Box::pin(async move {{ result }})\n"
            f"{m.group(2)[:-4]}}}"
        ),
        saf["services"],
        flags=re.S,
    )
    saf["services"] = saf["services"].replace(
        "fn pick_open(&mut self, _title: &str, _exts: &[&str]) -> DialogFuture {",
        "fn pick_open(&mut self, _title: &str, _exts: &[&str]) -> DialogFuture {"
    )

# Launcher icons come from the one shared module: density mipmaps plus the API 26+ adaptive
# layers (background / foreground / monochrome — see lib/app_icons.py). It prefers an explicit
# -appicon, then the app's own vector source, then its largest own PNG, and never another
# ArtCraft app's branding.
import app_icons

# Stage in a temporary sibling and publish the Android crate only when every generated file is ready.
staging_dir = android_dir.with_name(android_dir.name + ".artcraft-staging")
if staging_dir.exists():
    shutil.rmtree(staging_dir)
staging_dir.mkdir(parents=True)
try:
    icon = app_icons.generate(src, app, staging_dir / "res", Path(appicon) if appicon else None)

    serde_dep = 'serde_json = { workspace = true }\n' if (saf or _persist) else ''
    # The SAF bridge for rfd-driven apps (pdfcraft) calls `rfd::artcraft_saf` from the launcher, so
    # the launcher needs rfd as a direct dependency. The app's workspace patches it to the vendored
    # Android copy (see below), which carries the artcraft_saf module.
    rfd_dep = 'rfd = "0.17"\n' if re.search(r"\brfd::", ui_text) or app in ("pdfcraft", "materialcraft", "texturecraft", "designcraft") or (app == "wordcraft" and not wordcraft_islahi_recipe) else ''
    # Audio output on Android comes from the platform layer: the launcher compiles the app's own
    # desktop cpal module (copied in below, next to `mod audio;`) and injects it into the app, so
    # the launcher needs cpal as a direct dependency. Only these apps ship such a module; the third
    # entry is (module name, source file, extra launcher dependencies).
    AUDIO_MODULES = {
        "filmcraft": ("audio", "audio.rs", ()),
        "effectcraft": ("audio_out", "audio_out.rs", ()),
        "deckcraft": ("audio", "audio.rs", ("deckcraft-media = { workspace = true }",)),
        "soundcraft": ("audio", "audio.rs", ()),
    }
    cpal_ver = "0.18"
    if app in AUDIO_MODULES:
        lock_p = src / "Cargo.lock"
        if lock_p.is_file():
            m_cpal = re.search(r'name = "cpal"\s+version = "(\d+\.\d+)', lock_p.read_text())
            if m_cpal:
                cpal_ver = m_cpal.group(1)
        else:
            for toml_p in src.glob("**/Cargo.toml"):
                m_cpal = re.search(r'cpal\s*=\s*(?:\{[^}]*version\s*=\s*)?"(\d+\.\d+)', toml_p.read_text())
                if m_cpal:
                    cpal_ver = m_cpal.group(1)
                    break
    cpal_dep = "".join(f"{dep}\n" for dep in (f'cpal = "{cpal_ver}"', *AUDIO_MODULES[app][2])) if app in AUDIO_MODULES else ''
    # EffectCraft's Android launcher must build a fully wired session (`effectcraft-host`), not a
    # bare `Session::new()`: without the host's importer and exporter, every import and export fails
    # with "media import is not available in this build" / "export is not available in this build".
    host_dep = 'effectcraft-host = { path = "../../crates/host" }\n' if app == "effectcraft" else ''
    # CADCraft keeps its file formats out of the engine on purpose (it stays I/O-agnostic): the
    # host installs them as global hooks — the DXF/DWG/SVG reader and writer, the plotter and the
    # entity codec AutoLISP's entget/entmake/entmod use. The desktop app does that (see
    # apps/cadcraft/src/main.rs); the launcher did not, so the engine had no file formats at all and
    # every open failed with "file formats are not available in this build". The launcher needs the
    # `cadcraft-io` crate to install them.
    io_dep = 'cadcraft-io = { path = "../../crates/io" }\n' if app == "cadcraft" else ''
    if app == "pdfcraft":
        craft_dep = 'craft = { workspace = true, features = ["ui", "window", "platform"] }\n'
    elif wordcraft_islahi_recipe:
        craft_dep = 'craft = { workspace = true, features = ["ui", "ui-app", "font-manager", "print", "settings", "window", "platform-appearance", "platform-clipboard"] }\n'
    elif wordcraft_settings:
        # `craft::settings`: WordCraft's settings store (see WORDCRAFT_SETTINGS).
        craft_dep = 'craft = { workspace = true, features = ["ui", "window", "platform", "settings"] }\n'
    elif app == "wordcraft":
        craft_dep = 'craft = { workspace = true, features = ["ui", "window", "platform"] }\n'
    elif deckcraft_platform_new:
        craft_dep = 'craft = { workspace = true, features = ["ui", "window", "platform", "settings", "automation"] }\n'
    else:
        craft_dep = ''
    if wordcraft_islahi_recipe:
        wordcraft_dep = (
            'wordcraft-fonts = { workspace = true }\n'
            'wordcraft-control-key = { workspace = true }\n'
            'wordcraft-proof = { workspace = true }\n'
        )
    elif app == "wordcraft":
        wordcraft_dep = 'wordcraft-fonts = { workspace = true }\nwordcraft-control-key = { workspace = true }\n'
    else:
        wordcraft_dep = ''
    figcraft_dep = 'figcraft-text = { workspace = true }\n' if app == "figcraft" else ''
    platform_dep = (
        'filmcraft-platform = { path = "../../crates/platform" }\n'
        'filmcraft-gpu = { path = "../../crates/gpu" }\n'
        'filmcraft-export = { path = "../../crates/export" }\n'
        'filmcraft-render = { path = "../../crates/render" }\n'
        'filmcraft-project = { path = "../../crates/project" }\n'
        'filmcraft-time = { path = "../../crates/time" }\n'
        if app == "filmcraft"
        else ''
    )
    mcp_crates = {
        "solidcraft": "solidcraft-mcp",
        "cadcraft": "cadcraft-mcp",
        "wordcraft": "wordcraft-mcp",
        "figcraft": "figcraft-mcp",
        "gridcraft": "gridcraft-mcp",
        "deckcraft": "deckcraft-mcp",
        "designcraft": "designcraft-mcp",
        "lightcraft": "lightcraft-mcp",
    }
    automation_crates = {
        "pdfcraft": "pdfcraft-automation",
        "soundcraft": "soundcraft-automation",
        "effectcraft": "effectcraft-automation",
        "materialcraft": "materialcraft-automation",
        "texturecraft": "texturecraft-automation",
        "filmcraft": "filmcraft-automation",
    }
    mcp_dep = ""
    if app in mcp_crates:
        mcp_dep = f'{mcp_crates[app]} = {{ path = "../../crates/mcp" }}\n'
    elif app in automation_crates:
        mcp_dep = f'{automation_crates[app]} = {{ path = "../../crates/automation" }}\n'
    if app in ("materialcraft", "texturecraft", "filmcraft"):
        mcp_dep += 'tokio = { version = "1", features = ["rt", "sync", "io-util"] }\n'
    if app in ("materialcraft", "texturecraft"):
        mcp_dep += 'rmcp = { workspace = true }\n'
    if saf or _persist or app in mcp_crates or app in automation_crates:
        serde_dep = 'serde_json = { workspace = true }\n'
    java_sources = 'java_sources = "java"\n' if saf else ''
    config_changes = "orientation|keyboard|keyboardHidden|navigation|screenSize|screenLayout|smallestScreenSize|density|layoutDirection|uiMode|fontScale|locale"
    # Android open/share associations for the app's document types (the MAIN/LAUNCHER entry is always
    # first). Shared with the adapter launchers; see lib/file_associations.py.
    intent_filter_value = file_associations.intent_filter_toml(app)
    if saf:
        activity_block = f'''[[package.metadata.android.application.activity]]
name = ".{saf['activity']}"
config_changes = "{config_changes}"
label = "{title}"
launch_mode = "singleTask"
orientation = "unspecified"
exported = true
# The MAIN/LAUNCHER filter that gives the APK a launcher icon; the remaining filters register
# the app for its document types so the system can open and share them with it. Keep it inline:
# lib/file_associations.py rewrites the single `intent_filter = ...` line in place.
intent_filter = {intent_filter_value}

[[package.metadata.android.application.activity.meta_data]]
name = "android.app.lib_name"
value = "{app}_android"
'''
    else:
        activity_block = f'''[package.metadata.android.application.activity]
config_changes = "{config_changes}"
label = "{title}"
launch_mode = "singleTask"
orientation = "unspecified"
exported = true
intent_filter = {intent_filter_value}
'''

    package_name = packagename if packagename else f"com.anything.{app}"
    # Read the app's version from the source workspace manifest so the APK is named photocraft-0.8.0.apk.
    try:
        app_version = ws["workspace"]["package"]["version"]
    except (KeyError, TypeError):
        app_version = "0.0.0"
    apk_basename = f"{app}-{app_version}"
    ws_manifest_text = root_manifest.read_text(errors="replace")
    is_eframe_36 = bool(
        re.search(r'eframe\s*=\s*\{[^}]*version\s*=\s*"=?0\.36', ws_manifest_text)
        or re.search(r'eframe\s*=\s*"=?0\.36', ws_manifest_text)
    )
    eframe_features = (
        '["wgpu", "persistence"]'
        if (app == "solidcraft" or is_eframe_36)
        else '["wgpu", "persistence", "clipboard"]'
    )
    soundcraft_permission = ""
    if app == "soundcraft":
        soundcraft_permission = """
[[package.metadata.android.uses_permission]]
name = "android.permission.RECORD_AUDIO"
"""

    manifest = f'''[package]
name = "{app}-android"
version.workspace = true
edition.workspace = true
license.workspace = true

[lib]
crate-type = ["cdylib"]

[dependencies]
{engine_pkg} = {{ path = "../../crates/engine" }}
{ui_pkg} = {{ path = "../../crates/ui-egui" }}
eframe = {{ workspace = true, default-features = false, features = {eframe_features} }}
egui = {{ workspace = true }}
egui-winit = {{ workspace = true }}
log = {{ workspace = true }}
jni = "0.22"
{serde_dep}{rfd_dep}{cpal_dep}{host_dep}{io_dep}{craft_dep}{wordcraft_dep}{figcraft_dep}{platform_dep}{mcp_dep}
[target.'cfg(target_os = "android")'.dependencies]
android-activity = {{ version = "0.6", default-features = false, features = ["native-activity"] }}
# Rust `log` records go to logcat (tag = the crate name). Without this every `log::error!`
# in the launcher and the SAF bridge vanished silently on device.
android_logger = "0.15"

[package.metadata.android]
package = "{package_name}"
apk_name = "{apk_basename}"
build_targets = ["aarch64-linux-android", "x86_64-linux-android"]
resources = "res"
{java_sources}
[package.metadata.android.sdk]
min_sdk_version = 28
target_sdk_version = {target_sdk}

# Let the app's own file browsers read and write files on the device (see
# templates/android/SafActivity.java: safRequestStoragePermission). Legacy permissions cover
# Android 12 and older; "All files access" covers Android 11+.
[[package.metadata.android.uses_permission]]
name = "android.permission.READ_EXTERNAL_STORAGE"
max_sdk_version = 32

[[package.metadata.android.uses_permission]]
name = "android.permission.WRITE_EXTERNAL_STORAGE"
max_sdk_version = 29

[[package.metadata.android.uses_permission]]
name = "android.permission.MANAGE_EXTERNAL_STORAGE"

# The update checker asks GitHub for a newer release of the builder (see
# templates/android/UpdateCheck.java). Without this the request fails and no update is offered.
[[package.metadata.android.uses_permission]]
name = "android.permission.INTERNET"

# Audio input for recording (SoundCraft only). Required at runtime;
# cpal's AAudio backend requests the input stream only if the app opens it, but Android rejects
# the stream without the manifest permission.
{soundcraft_permission}

[package.metadata.android.application]
label = "{title}"
# NativeActivity integrates with Android's system input method framework: the soft keyboard
# appears automatically for focused egui text fields, no EditText bridge or manual IME polling
# needed. The Gradle step below generates res/values/themes.xml with this style.
theme = "@style/Theme.Artcraft"
icon = "@mipmap/ic_launcher"

{activity_block}'''
    (staging_dir / "Cargo.toml").write_text(manifest)

    if saf:
        pkg = packagename if packagename else f"com.anything.{app}"
        java_src = (root / "templates" / "android" / "SafActivity.java").read_text()
        java_src = (
            java_src.replace("__PACKAGE__", pkg)
            .replace("__CLASS__", saf["activity"])
            .replace("__TAG__", saf["activity"])
        )
        java_dir = staging_dir / "java" / Path(*pkg.split("."))
        java_dir.mkdir(parents=True, exist_ok=True)
        (java_dir / f"{saf['activity']}.java").write_text(java_src)

    imports = []
    # Pull in the shared Android system-font module (written next to our rust source below) so the
    # launcher can fall back to the device's own fonts for scripts the app's fonts do not cover.
    imports.append("mod system_fonts;")
    imports.append("mod mcp_http;")
    imports.append("mod mobile_text_bar;")
    imports.append("mod touch_gestures;")
    imports.append("mod gpu_fallback;")
    imports.append("mod perf_profile;")
    virtual_trackpad_apps = ("wordcraft", "designcraft", "gridcraft", "deckcraft", "photocraft", "vectorcraft")
    if app in virtual_trackpad_apps:
        imports.append("mod virtual_trackpad;")
    # The custom IME bridge is removed: reference Android apps use egui's native IME via
    # android-activity + eframe, without an EditText bridge. The custom bridge conflicts with
    # egui's IMEOutput handling and breaks input.
    # imports.append("mod ime_bridge;")
    if re.search(r"\bSession\b", construct):
        imports.append(f"use {engine_ident}::Session;")
    services_syms = [s for s in ("NoServices", "Services") if re.search(r"\b" + s + r"\b", (SAF_RECIPES.get(app) or {}).get("construct_expr") or construct)]
    if services_syms:
        imports.append("use " + ui_ident + "::{" + ", ".join([app_type] + services_syms) + "};")
    else:
        imports.append(f"use {ui_ident}::{app_type};")
    if not deckcraft_platform_new and (app in ("cadcraft", "deckcraft", "designcraft", "lightcraft", "soundcraft") or (app == "wordcraft" and bool(re.search(r"pub (?:use .*::|struct )ControlRequest\b", ui_text)))):
        imports.append(f"use {ui_ident}::ControlRequest;")
    use_block = "\n".join(imports)
    saf_block = ""
    if saf:
        use_block = use_block + "\n" + saf["imports"]
        saf_block = (root / "templates" / "android" / "saf_bridge.rs").read_text()
        saf_block = saf_block + "\n" + saf["state"] + saf["services"] + saf["poll"]

    # The soft keyboard is put away as soon as the app is scrolling or drawing rather than
    # editing. The app's canvas decides that and sets `request_ime_hide` (see lib/scrolling.sh,
    # which patches WordCraft's canvas); the shell reads it here, after the frame ran, and tells
    # the Activity to hide the keyboard. Only WordCraft carries the flag, so only it gets the
    # block; the other apps keep the keyboard where the platform puts it.
    ime_hide_logic = ""
    if app == "wordcraft" and "request_ime_hide" in ui_text:
        ime_hide_logic = (
            "        // The canvas worked out that the user is scrolling or drawing, not editing:\n"
            "        // put the soft keyboard away at once. It is read here, after the frame ran,\n"
            "        // because the input hook and the frame itself run before the IME output is\n"
            "        // handed to the platform.\n"
            "        if self.inner.request_ime_hide {\n"
            "            self.inner.request_ime_hide = false;\n"
            "            self.app.hide_soft_input(false);\n"
            "        }\n"
        )

    # With a mouse over the window, every hovered interactive widget must show the pointing hand;
    # egui only sets the OS pointer icon when `visuals.interact_cursor` names one, and the apps'
    # own themes never do. `system_fonts::install_system_fonts` is the one hook every shell calls
    # every frame (generated and adapter-owned alike), so the fix lives there; see
    # `templates/android/system_fonts.rs`.
    interact_cursor_logic = ""

    if deckcraft_platform_new:
        inner_logic = "let _ = frame;\n        self.inner.logic(ctx);"
        inner_ui = "craft::ui::shell::embed::before_ui(ui.ctx(), frame);\n        self.inner.ui(ui);"
        inner_hook = "self.inner.raw_input_hook(ctx, raw);"
    elif has_eframe_app:
        inner_logic = "self.inner.logic(ctx, frame);"
        inner_ui = "self.inner.ui(ui, frame);"
        inner_hook = "self.inner.raw_input_hook(ctx, raw);"
    else:
        if app == "cadcraft" or (has_craft_framework and has_close_path):
            inner_logic = "let _ = frame;\n        self.inner.logic(ctx);\n        self.inner.close_path(ctx);"
        elif wordcraft_islahi_recipe:
            inner_logic = (
                "let _ = frame;\n"
                "        self.inner.logic(ctx);\n"
                "        craft::ui::shell::embed::logic(ctx, || self.inner.close_decision());"
            )
        elif has_logic:
            inner_logic = "let _ = frame;\n        self.inner.logic(ctx);"
        else:
            inner_logic = "let _ = (ctx, frame);"
        if app == "lightcraft":
            inner_ui = (
                "self.inner.perf.host_frame_ms = frame.info().cpu_usage.map(|s| f64::from(s) * 1000.0);\n"
                "        self.inner.ui(ui);"
            )
        elif app == "cadcraft":
            inner_ui = "cadcraft_ui_egui::framework::before_ui(ui.ctx(), frame);\n        self.inner.ui(ui);"
        elif has_craft_framework:
            inner_ui = f"{ui_ident}::framework::before_ui(ui.ctx(), &*frame);\n        self.inner.ui(ui);"
        elif wordcraft_islahi_recipe:
            inner_ui = "craft::ui::shell::embed::before_ui(ui.ctx(), frame);\n        self.inner.ui(ui);"
        else:
            inner_ui = "let _ = frame;\n        self.inner.ui(ui);"
        if wordcraft_islahi_recipe:
            inner_hook = (
                "let _ = raw;\n"
                "        craft::ui::shell::embed::before_input(ctx, |out| self.inner.frame_input(out));"
            )
        elif has_raw_hook:
            if app == "cadcraft" or has_craft_framework:
                inner_hook = "self.inner.raw_input_hook(ctx, raw);\n        self.inner.before_input(ctx);"
            elif re.search(r"pub\s+fn\s+raw_input_hook\s*\(\s*&mut\s+self\s*,\s*raw\s*:", ui_text):
                inner_hook = "let _ = ctx;\n        self.inner.raw_input_hook(raw);"
            else:
                inner_hook = "self.inner.raw_input_hook(ctx, raw);"
        else:
            inner_hook = "let _ = (ctx, raw);"

    # Android's egui-winit fills `RawInput::system_theme` but emits no egui event for it. Give the
    # runtime the `SystemTheme` event so egui's System choice and craft dialogs follow the phone,
    # not the light fallback. WordCraft's `before_input` below already does this.
    system_theme_field = "\n    system_theme: Option<egui::Theme>,"
    system_theme_init = ", system_theme: None"
    system_theme_event_line = (
        "            raw.events.extend(raw.system_theme.map(egui::Event::SystemTheme));\n"
        if egui_has_system_theme_event
        else ""
    )
    if not (wordcraft_settings and not wordcraft_islahi_recipe):
        inner_hook = (
            "if raw.system_theme.is_some() && raw.system_theme != self.system_theme {\n"
            "            self.system_theme = raw.system_theme;\n"
            + system_theme_event_line
            + "        }\n"
            "        " + inner_hook
        )
    else:
        system_theme_field = ""
        system_theme_init = ""

    # WordCraft's frame input (see `wordcraft_settings`), handed over last in the shell's
    # `raw_input_hook`, as the desktop app does in its own.
    frame_input_fields = ""
    frame_input_init = ""
    frame_input_methods = ""
    if wordcraft_settings and not wordcraft_islahi_recipe:
        inner_hook = "self.before_input(ctx, raw);"
        frame_input_fields = "\n    system_theme: Option<egui::Theme>,\n    drawn_theme: Option<egui::Theme>,"
        frame_input_init = ", system_theme: None, drawn_theme: None"
        frame_input_methods = '''
    /// Hand WordCraft what the craft runtime gathered since the last frame and give the frame
    /// WordCraft's input, as the desktop app does before every frame (`embed::before_input` with
    /// `WordApp::frame_input`): the root values (interface theme, interface size, direction), the
    /// command states and the host, with the interface language bound. Without it the runtime drew
    /// every frame with its fallback root, light and English, whatever the settings held (#247).
    fn before_input(&mut self, ctx: &egui::Context, raw: &mut egui::RawInput) {
        // Android's light or dark mode reaches the runtime's system reader the way the desktop
        // integration reports it (`Event::SystemTheme`), so "Use system setting" follows it, a
        // change while the app runs included. The vendored egui-winit only fills `system_theme`.
        if raw.system_theme.is_some() && raw.system_theme != self.system_theme {
            self.system_theme = raw.system_theme;
            raw.events.extend(raw.system_theme.map(egui::Event::SystemTheme));
        }
        let system = self.system_theme;
        let mut drawn = egui::Theme::Light;
        craft::ui::shell::embed::before_input(ctx, |out| {
            let input = self.inner.frame_input(out);
            // As the runtime resolves it (`RootEnv::resolved_for`): System is the OS's, else light.
            drawn = match input.root.mode {
                craft::theme::ModeChoice::Dark => egui::Theme::Dark,
                craft::theme::ModeChoice::Light => egui::Theme::Light,
                _ => system.unwrap_or(egui::Theme::Light),
            };
            input
        });
        // egui's own light or dark choice follows the theme the runtime draws, so the system bars
        // (`sync_bar_appearance`) and the shell's own egui overlays match the interface.
        if self.drawn_theme != Some(drawn) {
            self.drawn_theme = Some(drawn);
            ctx.set_theme(drawn);
        }
    }
'''
        if not egui_has_system_theme_event:
            frame_input_methods = frame_input_methods.replace(
                "            raw.events.extend(raw.system_theme.map(egui::Event::SystemTheme));\n", ""
            )

    # The Android back button asks the app before it leaves, so an app with unsaved work opens
    # its own "quit without saving?" prompt instead of the app disappearing. The check is the
    # desktop's own (`close_requested`), and the flag the app sets once the user answered it
    # (`quit_requested`) ends the app. Apps without either close as they are.
    # Without a close_requested() guard the app may still field the desktop window-close
    # path itself (craft embed CloseDecision, File > Exit dirty checks, on_exit): send a
    # real viewport Close and let that machinery (plus quit_check/Destroyed) end the app,
    # instead of finishing the Activity behind its back (#251).
    close_finish_code = (
        "        self.closing = true;\n"
        "        finish_activity(&self.app);\n"
        if has_close_guard
        else "        self.close_asked = true; self.close_pending_frames = 0; ctx.send_viewport_cmd_to(egui::ViewportId::ROOT, egui::ViewportCommand::Close); ctx.request_repaint();\n"
    )
    if has_close_guard:
        close_guard_code = (
            "        if !self.inner.close_requested() {\n"
            "            // The app asked the user first (it opened its own prompt) and will finish\n"
            "            // the app itself once the user confirms.\n"
            "            self.close_asked = true;\n"
            "            return;\n"
            "        }\n"
        )
        viewport_close_guard = (
            ""
            if wordcraft_islahi_recipe
            else (
                "        if ctx.input(|i| i.viewport().close_requested()) && !self.inner.close_requested() {\n"
                "            ctx.send_viewport_cmd(egui::ViewportCommand::CancelClose);\n"
                "            self.close_asked = true;\n"
                "        }\n"
            )
        )
    else:
        close_guard_code = ""
        viewport_close_guard = "        if self.close_asked { if ctx.input(|i| i.viewport().close_requested()) { self.close_pending_frames = self.close_pending_frames.saturating_add(1); } else if self.close_pending_frames > 0 { self.close_asked = false; self.close_pending_frames = 0; } }\n"  # issue #308: clear close_asked after a canceled Close (unsaved-work prompt); accepted Close drops AndroidShell and calls finish_activity
    if has_quit_flag:
        quit_check = (
            "        if !self.closing && self.inner.quit_requested {\n"
            "            // The user confirmed the app's own prompt (\"Don't save\", or the save\n"
            "            // finished): the app may go now.\n"
            "            self.closing = true;\n"
            "            finish_activity(&self.app);\n"
            "        }\n"
        )
    else:
        quit_check = ""

    app_upper = re.sub(r"[^A-Za-z0-9]", "_", app).upper()
    # The SAF marker tracks the generator version so a reader can tell which template produced a
    # given APK. The non-SAF marker keeps its own feature version (fullscreen + modifier fix).
    shell_marker = (
        f"ARTCRAFT_{app_upper}_ANDROID_SHELL_V{GENERATOR_VERSION}_SAF_FILEACCESS"
        if saf
        else f"ARTCRAFT_{app_upper}_ANDROID_SHELL_V3_MODIFIERS_FULLSCREEN"
    )

    platform = r'''
use android_activity::AndroidApp;
use jni::{JavaVM, jni_sig, jni_str, objects::{JObject, JString, JValue}};

/// Emitted at startup so a device log (and the packaged `.so` strings) can confirm that this
/// shell — including the Android modifier-key fix and immersive fullscreen — is the one running.
const ARTCRAFT_ANDROID_SHELL_MARKER: &str = "MARKER_PLACEHOLDER";

/// Hide the Android status and navigation bars so the egui canvas owns the whole screen.
///
/// The theme's `windowFullscreen` flag only hides the status bar; the navigation bar needs sticky
/// immersive mode. `android_main` runs on its own Rust thread, so the Java main (UI) thread is
/// free and these window calls can run on it without a Java activity subclass.
fn apply_immersive_fullscreen(app: &AndroidApp) {
    let app_clone = app.clone();
    app.run_on_java_main_thread(Box::new(move || {
        // SAFETY: AndroidApp owns the live VM pointer for the lifetime of the activity.
        let jvm = unsafe { JavaVM::from_raw(app_clone.vm_as_ptr() as *mut _) };
        let result = jvm.attach_current_thread(|env| -> jni::errors::Result<()> {
            let activity_raw = app_clone.activity_as_ptr() as jni::sys::jobject;
            // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it.
            let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
            let window = env
                .call_method(&*activity, jni_str!("getWindow"), jni_sig!("()Landroid/view/Window;"), &[])?
                .l()?;
            if window.is_null() {
                return Ok(());
            }
            let decor = env
                .call_method(&window, jni_str!("getDecorView"), jni_sig!("()Landroid/view/View;"), &[])?
                .l()?;
            if decor.is_null() {
                return Ok(());
            }
            // LAYOUT_STABLE | HIDE_NAVIGATION | FULLSCREEN | LAYOUT_HIDE_NAVIGATION
            // | LAYOUT_FULLSCREEN | IMMERSIVE_STICKY
            const IMMERSIVE: i32 =
                0x0000_0100 | 0x0000_0002 | 0x0000_0004 | 0x0000_0200 | 0x0000_0400 | 0x0000_1000;
            // SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR: this
            // replace-style set must not wipe the icon contrast that reflects the app's theme
            // (setBarIconAppearance) on Android 9/10, where the refresh can run repeatedly.
            const LIGHT_ICON_FLAGS: i32 = 0x2000 | 0x0010;
            let visibility = env
                .call_method(
                    &decor,
                    jni_str!("getSystemUiVisibility"),
                    jni_sig!("()I"),
                    &[],
                )?
                .i()?;
            env.call_method(
                &decor,
                jni_str!("setSystemUiVisibility"),
                jni_sig!("(I)V"),
                &[JValue::Int((visibility & LIGHT_ICON_FLAGS) | IMMERSIVE)],
            )?;
            Ok(())
        });
        if let Err(error) = result {
            log::error!("Could not apply immersive fullscreen: {error}");
        }
    }));
}

/// Keep the system-bar icon contrast on the app's active theme.
///
/// The bars are edge-to-edge (they float over the canvas when a swipe brings them in), so their
/// icon color must follow what egui is drawing: dark icons over a light theme, light icons over
/// a dark one. egui's choice arrives here as `light_theme` and the Activity applies
/// `APPEARANCE_LIGHT_*` on the Java main thread, just like the fullscreen calls — `android_main`
/// must not block waiting for it. Runs only when the theme actually changes.
fn apply_bar_appearance(app: &AndroidApp, light_theme: bool) {
    let app_clone = app.clone();
    app.run_on_java_main_thread(Box::new(move || {
        // SAFETY: AndroidApp owns the live VM pointer for the lifetime of the activity.
        let jvm = unsafe { JavaVM::from_raw(app_clone.vm_as_ptr() as *mut _) };
        let result = jvm.attach_current_thread(|env| -> jni::errors::Result<()> {
            let activity_raw = app_clone.activity_as_ptr() as jni::sys::jobject;
            // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it.
            let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
            env.call_method(
                &*activity,
                jni_str!("setBarIconAppearance"),
                jni_sig!("(Z)V"),
                &[JValue::Bool(light_theme)],
            )?;
            Ok(())
        });
        if let Err(error) = result {
            log::error!("Could not style the Android system bars: {error}");
        }
    }));
}

/// Finish the Activity, ending the app. The Activity's own `onDestroy` ends the process once it
/// is finishing (see templates/android/SafActivity.java). Runs on the Java main thread, like the
/// fullscreen and bar-appearance calls, because `Activity.finish()` must be called there.
fn finish_activity(app: &AndroidApp) {
    let app_clone = app.clone();
    app.run_on_java_main_thread(Box::new(move || {
        // SAFETY: AndroidApp owns the live VM pointer for the lifetime of the activity.
        let jvm = unsafe { JavaVM::from_raw(app_clone.vm_as_ptr() as *mut _) };
        let result = jvm.attach_current_thread(|env| -> jni::errors::Result<()> {
            let activity_raw = app_clone.activity_as_ptr() as jni::sys::jobject;
            // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it.
            let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
            env.call_method(&*activity, jni_str!("finish"), jni_sig!("()V"), &[])?;
            Ok(())
        });
        if let Err(error) = result {
            log::error!("Could not finish the activity: {error}");
        }
    }));
}

/// Ask the Activity whether the screen is dense enough (>600 dpi) to give the app its own UI scale
/// instead of the system's. Returns `None` when the answer cannot be read, in which case the caller
/// leaves the UI scale alone.
///
/// The Activity reads the screen's `densityDpi`; the test and its rationale live in
/// `SafActivity.isHighDensityDevice`. Called once, on the Java main thread, using the same
/// activity-via-JNI pattern as the fullscreen and bar-appearance helpers above.
fn device_is_high_density(app: &AndroidApp) -> Option<bool> {
    // SAFETY: AndroidApp owns the live VM pointer for the lifetime of the activity.
    let jvm = unsafe { JavaVM::from_raw(app.vm_as_ptr() as *mut _) };
    let activity_raw = app.activity_as_ptr() as jni::sys::jobject;
    let result = jvm.attach_current_thread(|env| -> jni::errors::Result<bool> {
        // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it.
        let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
        Ok(env
            .call_method(&*activity, jni_str!("isHighDensityDevice"), jni_sig!("()Z"), &[])?
            .z()?)
    });
    match result {
        Ok(is_dense) => Some(is_dense),
        Err(error) => {
            log::warn!("Could not determine the screen density: {error}");
            None
        }
    }
}

/// Reconstruct egui's modifier state on Android.
///
/// winit's Android backend delivers `KeyboardInput` events but never emits `ModifiersChanged`
/// (it discards the `KeyEvent`'s meta state), so egui's modifier state stays empty and
/// `Ctrl`/`Alt` shortcuts are ignored while plain keys continue to work. Physical modifier keys
/// do arrive as `Event::Key` events (`Key::ControlLeft`, `Key::AltLeft`, ...), so we track them
/// and stamp the resulting state onto this frame's events, suppressing the text character that
/// would otherwise be emitted alongside a Ctrl/Command shortcut.
fn apply_android_modifiers(state: &mut egui::Modifiers, raw: &mut egui::RawInput) {
    let before = *state;
    let mut kept: Vec<egui::Event> = Vec::with_capacity(raw.events.len());
    for mut event in raw.events.drain(..) {
        match &mut event {
            egui::Event::ModifiersChanged(m) => {
                state.shift = m.shift;
                state.ctrl = m.ctrl;
                state.alt = m.alt;
                state.mac_cmd = m.mac_cmd;
                state.command = m.command || m.ctrl;
                kept.push(event);
            }
            egui::Event::Key { key, physical_key, pressed, modifiers, .. } => {
                let tracked = physical_key.unwrap_or(*key);
                match tracked {
                    egui::Key::ShiftLeft | egui::Key::ShiftRight => state.shift = *pressed,
                    egui::Key::ControlLeft | egui::Key::ControlRight => state.ctrl = *pressed,
                    egui::Key::AltLeft | egui::Key::AltRight => state.alt = *pressed,
                    _ => {}
                }
                state.mac_cmd = false;
                state.command = state.ctrl;
                if matches!(*key, egui::Key::Backspace | egui::Key::Delete) {
                    *modifiers = egui::Modifiers::default();
                } else {
                    modifiers.shift |= state.shift;
                    modifiers.ctrl |= state.ctrl;
                    modifiers.alt |= state.alt;
                    modifiers.command |= state.command;
                }
                kept.push(event);
            }
            egui::Event::PointerButton { modifiers, .. } => {
                modifiers.shift |= state.shift;
                modifiers.ctrl |= state.ctrl;
                modifiers.alt |= state.alt;
                modifiers.command |= state.command;
                kept.push(event);
            }
            egui::Event::MouseWheel { modifiers, .. } => {
                modifiers.shift |= state.shift;
                modifiers.ctrl |= state.ctrl;
                modifiers.alt |= state.alt;
                modifiers.command |= state.command;
                kept.push(event);
            }
            egui::Event::Text(_) if state.ctrl || state.command || state.mac_cmd => {}
            egui::Event::WindowFocused(false) => {
                *state = egui::Modifiers::default();
                kept.push(event);
            }
            _ => kept.push(event),
        }
    }
    raw.events = kept;
    if *state != before {
        raw.events.push(egui::Event::ModifiersChanged(*state));
    }
}

/// Read the Android system clipboard's text (empty when there is none). Reaches
/// `ClipboardManager` through JNI using the live VM and Activity held by `AndroidApp`,
/// so it works from `android_main`'s own thread without a Java activity subclass.
fn android_clipboard_get(app: &AndroidApp) -> String {
    let app = app.clone();
    // SAFETY: AndroidApp owns the live VM pointer for the lifetime of the activity.
    let vm = unsafe { JavaVM::from_raw(app.vm_as_ptr() as *mut _) };
    let activity_raw = app.activity_as_ptr() as jni::sys::jobject;
    let result = vm.attach_current_thread(|env| -> jni::errors::Result<String> {
        // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it
        // without taking ownership or attempting to delete the reference.
        let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
        let service = JObject::from(env.new_string("clipboard")?);
        let manager = env
            .call_method(
                &*activity,
                jni_str!("getSystemService"),
                jni_sig!("(Ljava/lang/String;)Ljava/lang/Object;"),
                &[JValue::Object(&service)],
            )?
            .l()?;
        if manager.is_null() {
            return Ok(String::new());
        }
        let clip = env
            .call_method(
                &manager,
                jni_str!("getPrimaryClip"),
                jni_sig!("()Landroid/content/ClipData;"),
                &[],
            )?
            .l()?;
        if clip.is_null() {
            return Ok(String::new());
        }
        let count = env
            .call_method(&clip, jni_str!("getItemCount"), jni_sig!("()I"), &[])?
            .i()?;
        if count <= 0 {
            return Ok(String::new());
        }
        let item = env
            .call_method(
                &clip,
                jni_str!("getItemAt"),
                jni_sig!("(I)Landroid/content/ClipData$Item;"),
                &[JValue::Int(0)],
            )?
            .l()?;
        if item.is_null() {
            return Ok(String::new());
        }
        let text = env
            .call_method(
                &item,
                jni_str!("getText"),
                jni_sig!("()Ljava/lang/CharSequence;"),
                &[],
            )?
            .l()?;
        let text = if !text.is_null() {
            text
        } else {
            env.call_method(
                &item,
                jni_str!("coerceToText"),
                jni_sig!("(Landroid/content/Context;)Ljava/lang/CharSequence;"),
                &[JValue::Object(&*activity)],
            )?
            .l()?
        };
        if text.is_null() {
            return Ok(String::new());
        }
        let text = env
            .call_method(
                &text,
                jni_str!("toString"),
                jni_sig!("()Ljava/lang/String;"),
                &[],
            )?
            .l()?;
        if text.is_null() {
            return Ok(String::new());
        }
        let text = JString::cast_local(env, text)?;
        Ok(text.try_to_string(env)?)
    });
    result.unwrap_or_else(|error| {
        log::error!("Could not read the Android clipboard: {error}");
        String::new()
    })
}

/// Write text to the Android system clipboard (`ClipboardManager`). Best-effort:
/// a refusal is logged, never raised into the frame loop.
fn android_clipboard_set(app: &AndroidApp, text: &str) {
    let app = app.clone();
    let text = text.to_owned();
    // SAFETY: AndroidApp owns the live VM pointer for the lifetime of the activity.
    let vm = unsafe { JavaVM::from_raw(app.vm_as_ptr() as *mut _) };
    let activity_raw = app.activity_as_ptr() as jni::sys::jobject;
    let result = vm.attach_current_thread(|env| -> jni::errors::Result<()> {
        // SAFETY: AndroidApp retains this global Activity reference; as_cast_raw borrows it
        // without taking ownership or attempting to delete the reference.
        let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
        let service = JObject::from(env.new_string("clipboard")?);
        let manager = env
            .call_method(
                &*activity,
                jni_str!("getSystemService"),
                jni_sig!("(Ljava/lang/String;)Ljava/lang/Object;"),
                &[JValue::Object(&service)],
            )?
            .l()?;
        if manager.is_null() {
            return Ok(());
        }
        let text_obj = JObject::from(env.new_string(&text)?);
        let label = JObject::from(env.new_string("egui")?);
        let clip = env
            .call_static_method(
                jni_str!("android/content/ClipData"),
                jni_str!("newPlainText"),
                jni_sig!("(Ljava/lang/CharSequence;Ljava/lang/CharSequence;)Landroid/content/ClipData;"),
                &[JValue::Object(&label), JValue::Object(&text_obj)],
            )?
            .l()?;
        if clip.is_null() {
            return Ok(());
        }
        env.call_method(
            &manager,
            jni_str!("setPrimaryClip"),
            jni_sig!("(Landroid/content/ClipData;)V"),
            &[JValue::Object(&clip)],
        )?;
        Ok(())
    });
    if let Err(error) = result {
        log::error!("Could not write the Android clipboard: {error}");
    }
}

/// Read HTML text from the Android system clipboard (None when there is none).
fn android_clipboard_get_html(app: &AndroidApp) -> Option<String> {
    let app = app.clone();
    let vm = unsafe { JavaVM::from_raw(app.vm_as_ptr() as *mut _) };
    let activity_raw = app.activity_as_ptr() as jni::sys::jobject;
    let result = vm.attach_current_thread(|env| -> jni::errors::Result<Option<String>> {
        let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
        let service = JObject::from(env.new_string("clipboard")?);
        let manager = env
            .call_method(
                &*activity,
                jni_str!("getSystemService"),
                jni_sig!("(Ljava/lang/String;)Ljava/lang/Object;"),
                &[JValue::Object(&service)],
            )?
            .l()?;
        if manager.is_null() {
            return Ok(None);
        }
        let clip = env
            .call_method(
                &manager,
                jni_str!("getPrimaryClip"),
                jni_sig!("()Landroid/content/ClipData;"),
                &[],
            )?
            .l()?;
        if clip.is_null() {
            return Ok(None);
        }
        let count = env
            .call_method(&clip, jni_str!("getItemCount"), jni_sig!("()I"), &[])?
            .i()?;
        if count <= 0 {
            return Ok(None);
        }
        let item = env
            .call_method(
                &clip,
                jni_str!("getItemAt"),
                jni_sig!("(I)Landroid/content/ClipData$Item;"),
                &[JValue::Int(0)],
            )?
            .l()?;
        if item.is_null() {
            return Ok(None);
        }
        let html = env
            .call_method(
                &item,
                jni_str!("getHtmlText"),
                jni_sig!("()Ljava/lang/String;"),
                &[],
            )?
            .l()?;
        if html.is_null() {
            return Ok(None);
        }
        let html = JString::cast_local(env, html)?;
        let s = html.try_to_string(env)?;
        if s.is_empty() {
            Ok(None)
        } else {
            Ok(Some(s))
        }
    });
    result.unwrap_or_else(|error| {
        log::error!("Could not read HTML from Android clipboard: {error}");
        None
    })
}

/// Set HTML and plain text to the Android clipboard.
fn android_clipboard_set_html(app: &AndroidApp, text: &str, html: &str) -> bool {
    let app = app.clone();
    let text = text.to_owned();
    let html = html.to_owned();
    let vm = unsafe { JavaVM::from_raw(app.vm_as_ptr() as *mut _) };
    let activity_raw = app.activity_as_ptr() as jni::sys::jobject;
    let result = vm.attach_current_thread(|env| -> jni::errors::Result<bool> {
        let activity = unsafe { env.as_cast_raw::<JObject>(&activity_raw)? };
        let service = JObject::from(env.new_string("clipboard")?);
        let manager = env
            .call_method(
                &*activity,
                jni_str!("getSystemService"),
                jni_sig!("(Ljava/lang/String;)Ljava/lang/Object;"),
                &[JValue::Object(&service)],
            )?
            .l()?;
        if manager.is_null() {
            return Ok(false);
        }
        let label = JObject::from(env.new_string("egui")?);
        let text_obj = JObject::from(env.new_string(&text)?);
        let html_obj = JObject::from(env.new_string(&html)?);
        let clip = env.call_static_method(
            jni_str!("android/content/ClipData"),
            jni_str!("newHtmlText"),
            jni_sig!("(Ljava/lang/CharSequence;Ljava/lang/CharSequence;Ljava/lang/String;)Landroid/content/ClipData;"),
            &[JValue::Object(&label), JValue::Object(&text_obj), JValue::Object(&html_obj)],
        )?.l()?;
        if clip.is_null() {
            return Ok(false);
        }
        env.call_method(
            &manager,
            jni_str!("setPrimaryClip"),
            jni_sig!("(Landroid/content/ClipData;)V"),
            &[JValue::Object(&clip)],
        )?;
        Ok(true)
    });
    result.unwrap_or_else(|error| {
        log::error!("Could not write HTML to Android clipboard: {error}");
        false
    })
}
'''.replace("MARKER_PLACEHOLDER", shell_marker)
    # CADCraft's file-format hooks. The engine stays I/O-agnostic on purpose: the *host* installs
    # them — the desktop app does (see apps/cadcraft/src/main.rs), and the launcher now does too.
    # Without them the engine has no file formats at all, and every open fails with "file formats
    # are not available in this build".
    if app == "cadcraft":
        platform += r'''
/// CADCraft's file formats: the DXF/DWG/SVG reader and writer, the plotter, and the entity
/// codec AutoLISP's `entget`/`entmake`/`entmod` use. The engine keeps its I/O out on purpose —
/// the host installs these (the desktop app does, see apps/cadcraft/src/main.rs).
fn install_cadcraft_io() {
    __ENGINE__::cmd::file::set_io(__ENGINE__::cmd::file::IoHooks {
        read: |b, name| cadcraft_io::read(b, name).map_err(|e| e.to_string()),
        write: |d, name| cadcraft_io::write(d, name).map_err(|e| e.to_string()),
        plot: Some(|d, space, opts| cadcraft_io::plotter::plot(d, space, opts).map_err(|e| e.to_string())),
    });
    __ENGINE__::cmd::file::set_write_as(|d, name, o| {
        cadcraft_io::write_with(d, name, &cadcraft_io::SaveOptions { version: o.version, binary: o.binary })
            .map_err(|e| e.to_string())
    });
    // AutoLISP's entget, entmake and entmod see entities as DXF groups.
    __ENGINE__::cmd::file::set_entity_codec(__ENGINE__::cmd::file::EntityCodec {
        groups: cadcraft_io::entity_groups,
        entity: cadcraft_io::entity_from_groups,
    });
}
'''.replace("__ENGINE__", engine_ident)

    if saf:
        saf_fields = "\n    saf_bridge: saf::Bridge,\n    saf_state: std::sync::Arc<SafState>,\n    saf_inbox: SafInbox,"
        saf_new_params = ", saf_bridge: saf::Bridge, saf_state: std::sync::Arc<SafState>, saf_inbox: SafInbox"
        saf_new_init = ", saf_bridge, saf_state, saf_inbox"
        saf_poll_delay_ms = 50 if wordcraft_v20 else 220
        saf_poll_method = f'''
    /// Drain any finished Android file-picker requests and hand the results to the app.
    fn poll_file_picker(&mut self, ctx: &egui::Context) {{
        if saf_poll(&self.saf_bridge, &self.saf_state, &self.saf_inbox) {{
            ctx.request_repaint_after(std::time::Duration::from_millis({saf_poll_delay_ms}));
        }}
    }}
'''
        saf_logic_poll = "        self.poll_file_picker(ctx);\n"
        # Open documents the system handed us (ACTION_VIEW/ACTION_SEND). The Activity stages each
        # file off the UI thread and queues its private path; wait a couple of frames so the app has
        # finished its own start-up, then open one per frame exactly like a picked file.
        intent_body = INTENT_OPEN.get(app, "")
        if intent_body:
            intent_method = f'''
    fn open_incoming(&mut self, path: &str) {{
        log::info!("Opening the file the system handed the app: {{path}}");
        self.saf_state.mirror.track(0, path);
{intent_body}    }}

    /// Watch for files the system (or another app's drop) handed the app while it was idle.
    ///
    /// egui runs a frame only when something asks it to, so a file that arrives while the app
    /// sits untouched would wait in the Activity's queue until the user happened to touch the
    /// screen. The watcher asks the Activity how many files are waiting (without taking any of
    /// them) and asks egui for a repaint when there is one, so the file opens on its own. The
    /// file itself is still opened on the frame thread, in `poll_incoming_files`.
    fn watch_incoming(&mut self, ctx: &egui::Context) {{
        static WATCHER: std::sync::OnceLock<()> = std::sync::OnceLock::new();
        if WATCHER.set(()).is_err() {{
            return;
        }}
        let bridge = self.saf_bridge.clone_ref();
        let ctx = ctx.clone();
        std::thread::spawn(move || loop {{
            std::thread::sleep(std::time::Duration::from_millis(200));
            if !ALIVE.load(std::sync::atomic::Ordering::Relaxed) {{
                break;
            }}
            match bridge.intent_pending() {{
                Ok(pending) if pending > 0 => {{
                    INTENT_READY.store(true, std::sync::atomic::Ordering::Release);
                    ctx.request_repaint();
                }}
                Ok(_) => {{}}
                Err(error) => {{
                    log::info!("Launcher does not report incoming files: {{error}}");
                    break;
                }}
            }}
        }});
    }}

    /// Open any file the system handed the app (an intent it is registered for). Runs once per
    /// staged file and is a no-op afterwards; a launcher without the intent host stops the poll.
    fn poll_incoming_files(&mut self) {{
        if self.intent_warmup > 0 {{
            self.intent_warmup -= 1;
            return;
        }}
        if self.intent_warmup < 0 {{
            return;
        }}
        if !INTENT_READY.swap(false, std::sync::atomic::Ordering::AcqRel) {{
            return;
        }}
        for _ in 0..16 {{
            match self.saf_bridge.intent_poll() {{
                Ok(Some(path)) => self.open_incoming(&path),
                Ok(None) => break,
                Err(error) => {{
                    log::info!("Launcher does not report incoming files: {{error}}");
                    self.intent_warmup = -1;
                    break;
                }}
            }}
        }}
    }}
'''
            intent_logic = "        self.watch_incoming(ctx);\n        self.poll_incoming_files();\n"
            intent_field = "\n    intent_warmup: i64,"
            intent_init = ", intent_warmup: 2"
        else:
            intent_method = ""
            intent_logic = ""
            intent_field = ""
            intent_init = ""
        saf_setup = saf.get("setup", "")
        post_construct = saf.get("post_construct", "")
        # The desktop apps' main.rs enables their GPU canvas/compositor on eframe's device; the
        # generated shell has to do the same for official-suite GPU rendering to leave the CPU.
        if filmcraft_has_set_wgpu and "inner.set_wgpu(" not in post_construct:
            post_construct += (
                "    if let Some(rs) = cc.wgpu_render_state.clone()\n"
                "        && std::env::var_os(\"FILMCRAFT_CPU_COMPOSITE\").is_none()\n"
                "    {\n"
                "        inner.set_wgpu(rs);\n"
                "    }\n"
            )
        if materialcraft_has_gpu_attach and "attach_window_gpu" not in post_construct:
            post_construct += (
                "    if let Some(rs) = cc.wgpu_render_state.as_ref() {\n"
                "        inner.attach_window_gpu(rs, &cc.egui_ctx);\n"
                "    }\n"
            )
        if has_deckcraft_recovery and "recovery_dir" not in post_construct:
            post_construct += (
                "    // Keep DeckCraft's AutoRecover folder on internal ext4/f2fs storage so its\n"
                "    // lock file (`File::try_lock`) never hits Android FUSE/sdcardfs I/O errors.\n"
                "    if let Some(internal) = android_app.internal_data_path() {\n"
                "        inner.session.recovery_dir = Some(internal.join(\"recovery\"));\n"
                "    }\n"
            )
        # DesignCraft and LightCraft install the craft UI runtime from a method on the app itself
        # (desktop calls it in the app creator, before the first pass, with the real context).
        # Without it their framework dialogs and root env fall back to the light defaults while
        # the app's own canvas is dark. Referencing `cc` here moves construction into the creator
        # closure, where the context exists; the generated shell already feeds each frame's input
        # through the app's own `raw_input_hook`, which hands the runtime its root env.
        if app == "designcraft" and re.search(r"pub fn install_framework\s*\(\s*&mut self", ui_text):
            post_construct += "    inner.install_framework(&cc.egui_ctx);\n"
        if app == "lightcraft" and re.search(r"pub fn try_install_framework\b", ui_text):
            post_construct += (
                "    if let Err(error) = inner.try_install_framework(&cc.egui_ctx) {\n"
                "        log::error!(\"LightCraft UI runtime install failed: {error}\");\n"
                "    }\n"
            )
        if "construct_expr" in saf:
            construct_expr = saf["construct_expr"]
            if app == "filmcraft" and filmcraft_new_ctx:
                # FilmCraft 0.21.2+ builds its frame server and font catalogue on the context.
                construct_expr = construct_expr.replace("Session::default())", "Session::default(), &cc.egui_ctx)")
            if app == "lightcraft" and ".with_fs()" not in construct_expr:
                construct_expr = construct_expr.replace("Session::new()", "Session::new().with_fs()")
        else:
            if "Services::default()" not in construct:
                raise SystemExit(f"The SAF recipe for {app} expects a `Services::default()` constructor, found: {construct}")
            construct_expr = construct.replace("Services::default()", "platform_services")
            # Ensure filesystem hooks are installed for apps that need to read staged files (e.g., lightcraft with SAF)
            if app == "lightcraft" and ".with_fs()" not in construct_expr:
                construct_expr = construct_expr.replace("Session::new()", "Session::new().with_fs()")
            if not saf_setup:
                saf_setup = "    let platform_services = saf_services(saf_bridge.clone_ref(), std::sync::Arc::clone(&saf_state), saf_inbox.clone());\n"
        inner_decl = "let mut inner" if post_construct else "let inner"
    else:
        saf_fields = ""
        saf_new_params = ""
        saf_new_init = ""
        saf_poll_method = ""
        saf_logic_poll = ""
        construct_expr = construct
        saf_setup = ""
        post_construct = ""
        inner_decl = "let inner"
        intent_method = ""
        intent_logic = ""
        intent_field = ""
        intent_init = ""

    show_file_dialogs_hook = (
        "        self.inner.show_file_dialogs(Some(&*frame));\n"
        if app == "designcraft"
        else ""
    )

    # WordCraft's modifier buttons are rendered by topbar_modifiers.sh inside the app's own
    # ribbon.rs, at the right end of the File/Home/Insert tab row (see RibbonOutput.tabs).

    # craft-libs CONTRACT apps recognise multi-touch (pinch/pan) themselves from the touch
    # events; the builder's raw wheel injection and pointer suppression would double-drive
    # their canvas and cancel their drags. They only need the 2/3-finger tap undo/redo taps.
    # MaterialCraft is the plain-egui generated app and keeps the full gesture translation.
    touch_hook = (
        "touch_gestures::process_taps_only(ctx, raw);"
        if app in (
            "cadcraft", "deckcraft", "designcraft", "effectcraft", "figcraft", "filmcraft",
            "gridcraft", "lightcraft", "pdfcraft", "soundcraft", "texturecraft", "wordcraft",
        )
        else "touch_gestures::process_raw_input(ctx, raw);"
    )

    topbar_modifier_hook = ""
    if app in ("designcraft", "wordcraft", "gridcraft", "deckcraft"):
        # The Shift/Ctrl/Alt buttons stand in for the soft keyboard: with a hardware keyboard
        # attached they are in the way, so the launcher tells the app's top bar about it.
        topbar_modifier_hook = (
            f"        {ui_ident}::topbar_modifiers::apply_to_raw_input(&self.modifiers, raw);\n"
            f"        {ui_ident}::topbar_modifiers::set_hardware_keyboard_connected(\n"
            f"            android_activity::hardware_keyboard_connected(),\n"
            f"        );\n"
        )

    virtual_trackpad_hook = (
        "        virtual_trackpad::process_raw_input(ctx, raw);\n"
        if app in virtual_trackpad_apps
        else ""
    )
    virtual_trackpad_ui = (
        "        virtual_trackpad::show(ui.ctx());\n"
        if app in virtual_trackpad_apps
        else ""
    )
    virtual_trackpad_init = (
        "        virtual_trackpad::init(mcp_dir.clone());\n"
        if app in virtual_trackpad_apps
        else ""
    )

    app_clipboard_init = ""
    if app == "wordcraft" and not wordcraft_islahi_recipe:
        app_clipboard_init = """        let app_clip_text = app.clone();
        inner.services.clipboard_text = Some(Box::new({
            let app = app_clip_text.clone();
            move || {
                let t = android_clipboard_get(&app);
                if t.is_empty() {
                    None
                } else {
                    Some(t)
                }
            }
        }));
        let app_clip_html = app.clone();
        inner.services.clipboard_html = Some(Box::new({
            let app = app_clip_html.clone();
            move || android_clipboard_get_html(&app)
        }));
        let app_clip_set_rich = app.clone();
        inner.services.set_clipboard_rich = Some(Box::new({
            let app = app_clip_set_rich.clone();
            move |text, html, _rtf, _mathml| {
                if !html.is_empty() {
                    android_clipboard_set_html(&app, text, html)
                } else {
                    android_clipboard_set(&app, text);
                    true
                }
            }
        }));
"""
    elif app == "designcraft":
        app_clipboard_init = """        let app_clip_text = app.clone();
        inner.services.clipboard_text = Some(Box::new({
            let app = app_clip_text.clone();
            move || {
                let t = android_clipboard_get(&app);
                if t.is_empty() {
                    None
                } else {
                    Some(t)
                }
            }
        }));
"""
    elif app == "effectcraft":
        app_clipboard_init = """        let app_clip_text = app.clone();
        inner.hooks.clipboard_text = Some(Box::new({
            let app = app_clip_text.clone();
            move || {
                let t = android_clipboard_get(&app);
                if t.is_empty() {
                    None
                } else {
                    Some(t)
                }
            }
        }));
"""
    elif app == "gridcraft":
        app_clipboard_init = """        let app_clip_text = app.clone();
        inner.services.paste_text = Some(Box::new({
            let app = app_clip_text.clone();
            move || {
                let t = android_clipboard_get(&app);
                if t.is_empty() {
                    None
                } else {
                    Some(t)
                }
            }
        }));
        let app_clip_html = app.clone();
        inner.services.paste_html = Some(Box::new({
            let app = app_clip_html.clone();
            move || android_clipboard_get_html(&app)
        }));
"""
    elif app == "deckcraft" and not deckcraft_platform_new:
        app_clipboard_init = """        let app_clip_html = app.clone();
        inner.services.clipboard_html = Some(Box::new({
            let app = app_clip_html.clone();
            move || android_clipboard_get_html(&app)
        }));
        let app_clip_set_html = app.clone();
        inner.services.clipboard_set_html = Some(Box::new({
            let app = app_clip_set_html.clone();
            move |html, text| {
                android_clipboard_set_html(&app, text, html)
            }
        }));
"""

    if app == "pdfcraft":
        font_ui_line = (
            "// PdfCraft manages its own on-demand font stack (`ui_fonts`).\n"
            "        system_fonts::ensure_interact_cursor(ui.ctx());"
        )
    elif app == "wordcraft":
        font_ui_line = (
            "// WordCraft manages its own on-demand font stack (`ui_fonts`).\n"
            "        system_fonts::ensure_interact_cursor(ui.ctx());"
        )
    else:
        font_ui_line = "system_fonts::install_system_fonts(ui.ctx());"

    clipboard_shortcut_hook = (
        "        // WordCraft v0.20+ routes Ctrl+C/X/V through craft::ui keymap + WordCraftAndroidClipboard.\n"
        if wordcraft_islahi_recipe
        else "        self.handle_clipboard_shortcuts(raw);\n"
    )
    # DeckCraft on the Platform API (`deckcraft_platform_new`) has no persistence block, so the
    # shared `app_data_dir` helper is not emitted for it; its recipe defines `deck_data_dir`
    # instead (see the settings location). DeckCraft on the older (Session, Services) API keeps
    # the persistence block — and its `app_data_dir` — and its recipe defines no `deck_data_dir`,
    # so the MCP dir must use `app_data_dir` there.
    mcp_dir_expr = "deck_data_dir(&app)" if deckcraft_platform_new else "app_data_dir(&app)"
    shell = f'''
/// On-device input diagnostics (reported through `adb logcat`).
///
/// Counts the egui events the platform backend produced since the last report: pointer
/// motion, mouse buttons, wheel scrolls and touches. The stock touch-only winit backend
/// turned a connected mouse into a finger: every mouse move/click arrived wrapped in
/// `Event::Touch`, so `touch` grew while hovering. With the builder-patched backend the
/// same mouse activity grows `pointer`/`buttons`/`wheel` and leaves `touch` at zero
/// (only real fingers grow it). Reports at most once per second, and only when a counter
/// actually changed.
#[derive(Default)]
struct InputProbe {{
    pointer_moved: u64,
    buttons: u64,
    wheels: u64,
    touches: u64,
    reported: (u64, u64, u64, u64),
    last_report: Option<std::time::Instant>,
}}

impl InputProbe {{
    fn observe(&mut self, raw: &egui::RawInput) {{
        for event in &raw.events {{
            match event {{
                egui::Event::PointerMoved(_) => self.pointer_moved += 1,
                egui::Event::PointerButton {{ .. }} => self.buttons += 1,
                egui::Event::MouseWheel {{ .. }} => self.wheels += 1,
                egui::Event::Touch {{ .. }} => self.touches += 1,
                _ => {{}}
            }}
        }}
        let totals = (self.pointer_moved, self.buttons, self.wheels, self.touches);
        if totals == self.reported {{
            return;
        }}
        let now = std::time::Instant::now();
        if self
            .last_report
            .is_some_and(|last| now.duration_since(last) < std::time::Duration::from_secs(1))
        {{
            return;
        }}
        log::info!(
            "input-probe: pointer={{}} buttons={{}} wheel={{}} touch={{}} (event totals)",
            totals.0, totals.1, totals.2, totals.3
        );
        self.reported = totals;
        self.last_report = Some(now);
    }}
}}

{persist_support}
/// Cleared when the shell shuts down, so a background watcher stops talking to the Activity.
///
/// Android releases the Activity's Java object as soon as the native thread returns, so a
/// watcher that kept asking it for files after that would call into a dead object. The flag is
/// cleared when the shell is dropped, which happens before the native thread returns.
static ALIVE: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(true);
/// Set at startup, on focus gain, and by `watch_incoming` whenever `intentPending() > 0`, so
/// `poll_incoming_files` does not make a per-frame JNI call during normal typing.
#[allow(dead_code)]
static INTENT_READY: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(true);

{control_tx_def}struct AndroidShell {{
    inner: {app_type},
    app: AndroidApp,
    modifiers: egui::Modifiers,
    fullscreen_applied: bool,
    probe: InputProbe,
    bars_theme: Option<bool>,
    back_pending: bool,
    closing: bool,
    close_asked: bool,
    close_pending_frames: u8,
    _mcp: Option<mcp_http::Endpoint>,{saf_fields}{intent_field}{persist_fields}{staged_fields}{frame_input_fields}{system_theme_field}
}}

impl AndroidShell {{
    fn new(mut inner: {app_type}, app: AndroidApp{saf_new_params}) -> Self {{
{control_init}        let mcp_dir = {mcp_dir_expr};
{virtual_trackpad_init}        let _mcp = mcp_http::start_mcp_service(
            "{title}".to_string(),
            "{app_version}".to_string(),
            std::sync::Arc::new(|| ALIVE.load(std::sync::atomic::Ordering::Relaxed)),
            mcp_dir,
        );
        let app_clip = app.clone();
        mobile_text_bar::set_clipboard_getter(move || android_clipboard_get(&app_clip));
        let app_clip_set = app.clone();
        mobile_text_bar::set_clipboard_setter(move |text| android_clipboard_set(&app_clip_set, text));
{app_clipboard_init}        {persist_new_body}Self {{ inner, app, modifiers: egui::Modifiers::default(), fullscreen_applied: false, probe: InputProbe::default(), bars_theme: None, back_pending: false, closing: false, close_asked: false, close_pending_frames: 0, _mcp{saf_new_init}{intent_init}{persist_new_init}{staged_new_init}{frame_input_init}{system_theme_init} }}
    }}
{saf_poll_method}{intent_method}{persist_methods}{staged_methods}{frame_input_methods}
    /// Keep the system-bar icon contrast on the app's active theme: egui's light/dark choice is
    /// compared every frame and only a flip reaches Java (`apply_bar_appearance`), where the
    /// edge-to-edge bars get dark icons over a light canvas and light icons over a dark one.
    fn sync_bar_appearance(&mut self, ctx: &egui::Context) {{
        // `Context::style()` is gone in egui 0.36; `theme()` is what selects the active
        // light/dark style, so it is exactly the choice the bars must mirror.
        let light_theme = ctx.theme() == egui::Theme::Light;
        if self.bars_theme == Some(light_theme) {{
            return;
        }}
        self.bars_theme = Some(light_theme);
        apply_bar_appearance(&self.app, light_theme);
    }}

    /// Re-apply sticky immersive mode on the first frame and whenever the window regains focus
    /// (the system restores the bars after a gesture or when another activity closes).
    fn refresh_fullscreen(&mut self, raw: &egui::RawInput) {{
        let refocused = raw
            .events
            .iter()
            .any(|event| matches!(event, egui::Event::WindowFocused(true)));
        if !self.fullscreen_applied || refocused {{
            self.fullscreen_applied = true;
            if refocused {{
                INTENT_READY.store(true, std::sync::atomic::Ordering::Release);
            }}
            apply_immersive_fullscreen(&self.app);
        }}
    }}

    /// Map Android's system back button onto Escape.
    ///
    /// winit's Android backend consumes `KEYCODE_BACK` (it reports the key as handled), so the
    /// framework's own back handling never runs and the button only reaches egui as
    /// `Key::BrowserBack` — which almost no app listens for. Every app already treats Escape as
    /// "close the dialog / cancel / go back", so the back press is re-labelled as Escape, giving
    /// the button its usual meaning with no app change. The press is also remembered, so
    /// [`AndroidShell::ui`] can finish the app when nothing consumed it (the normal Android
    /// "back exits" behaviour).
    fn map_android_back(&mut self, raw: &mut egui::RawInput) {{
        let mut pressed = false;
        for event in &mut raw.events {{
            if let egui::Event::Key {{ key, pressed: is_pressed, .. }} = event
                && *key == egui::Key::BrowserBack
            {{
                *key = egui::Key::Escape;
                pressed |= *is_pressed;
            }}
        }}
        if pressed {{
            self.back_pending = true;
            log::info!("Android: back press mapped to Escape");
        }}
    }}

    /// The user asked to leave (the Android back button). Let the app have the first word: the
    /// apps that guard against losing work ask first, and only a close they agree to ends the
    /// app. `close_requested` is the desktop's own check — the desktop runs it when its window
    /// closes — so the app opens the same "Do you want to quit without saving unsaved changes?"
    /// prompt it shows on the desktop instead of vanishing with unsaved work.
    fn request_close(&mut self, ctx: &egui::Context) {{
        if self.closing {{
            return;
        }}
        log::info!("Android: the app asked to close");
{close_guard_code}{close_finish_code}    }}

    /// Emit egui `Copy`/`Cut`/`Paste` events for Ctrl/Cmd+C/X/V key presses.
    ///
    /// winit's Android backend never emits `ModifiersChanged`, so egui-winit's own
    /// modifier-based clipboard-shortcut detection never fires there. The shell detects the
    /// shortcuts after [`apply_android_modifiers`] has reconstructed the modifier state and
    /// synthesizes the events egui's widgets (text edits, label selection) expect.
    #[allow(dead_code)]
    fn handle_clipboard_shortcuts(&mut self, raw: &mut egui::RawInput) {{
        let mut synthesized: Vec<egui::Event> = Vec::new();
        for event in &raw.events {{
            let egui::Event::Key {{ key, pressed: true, modifiers, .. }} = event else {{ continue }};
            if (!modifiers.command && !modifiers.ctrl) || modifiers.shift || modifiers.alt {{
                continue;
            }}
            match key {{
                egui::Key::C => synthesized.push(egui::Event::Copy),
                egui::Key::X => synthesized.push(egui::Event::Cut),
                egui::Key::V => {{
                    let text = android_clipboard_get(&self.app);
                    if !text.is_empty() {{
                        synthesized.push(egui::Event::Paste(text));
                    }}
                }}
                _ => {{}}
            }}
        }}
        raw.events.extend(synthesized);
    }}
}}

impl Drop for AndroidShell {{
    fn drop(&mut self) {{
        // The Activity is about to go: stop the watcher before the native thread returns.
        ALIVE.store(false, std::sync::atomic::Ordering::Relaxed);
        if self.close_asked && !self.closing {{
            // eframe accepted ViewportCommand::Close for an app without a detected close guard
            // (#308); finish the Android Activity so it returns to the launcher cleanly.
            self.closing = true;
            finish_activity(&self.app);
        }}
    }}
}}

impl eframe::App for AndroidShell {{
    fn logic(&mut self, ctx: &egui::Context, frame: &mut eframe::Frame) {{
{ctx_store}{intent_logic}{saf_logic_poll}{persist_logic}{staged_logic}        {inner_logic}
{ime_hide_logic}        self.sync_bar_appearance(ctx);
{interact_cursor_logic}{viewport_close_guard}{quit_check}    }}

    fn ui(&mut self, ui: &mut egui::Ui, frame: &mut eframe::Frame) {{
        gpu_fallback::mark_ok();
        {font_ui_line}
        {inner_ui}
{show_file_dialogs_hook}        mobile_text_bar::show_text_bar(ui.ctx());
{virtual_trackpad_ui}
        if self.back_pending {{
            self.back_pending = false;
            // A back press was mapped onto Escape. If the app consumed that Escape (a dialog
            // closed, a panel went back), the button did its job; otherwise back means "leave",
            // as it does on Android — which the app may still refuse, by asking first.
            if ui.ctx().input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::Escape)) {{
                if self.close_asked {{
                    // The app had its say last time (it opened a prompt, which this press just
                    // dismissed); don't ask it again straight away.
                    self.close_asked = false;
                }} else {{
                    self.request_close(ui.ctx());
                }}
            }}
        }}
    }}

    fn raw_input_hook(&mut self, ctx: &egui::Context, raw: &mut egui::RawInput) {{
{virtual_trackpad_hook}        mobile_text_bar::process_raw_input(ctx, raw);
        {touch_hook}
        self.probe.observe(raw);
        self.refresh_fullscreen(raw);
        apply_android_modifiers(&mut self.modifiers, raw);
{topbar_modifier_hook}        self.map_android_back(raw);
{clipboard_shortcut_hook}{persist_hook}        {inner_hook}
    }}
{persist_on_exit}}}
'''

    # Install fonts before the first pass. Some apps (figcraft) lay out text with a named font family
    # ("semibold") that only exists after their theme installs the fonts, and egui applies `set_fonts`
    # at the *next* pass: installing from the app's own first frame is one pass too late, so the frame
    # that first draws with that family panics ("FontFamily::Name(\"semibold\") is not bound to any
    # fonts"). The eframe creator runs before the first pass, so installing there makes the family
    # available from frame one.
    create_hook = {
        "figcraft": (
            ("            figcraft_ui_egui::framework::install_headless(&cc.egui_ctx);\n" if re.search(r"pub fn install_headless\b", ui_text) else "")
            + "            figcraft_ui_egui::theme::install_fonts(&cc.egui_ctx, false, 0);\n"
            "            let ctx_fonts = cc.egui_ctx.clone();\n"
            "            std::thread::spawn(move || {\n"
            "                figcraft_text::scan_system_fonts();\n"
            "                ctx_fonts.request_repaint();\n"
            "            });\n"
        ),
        # CADCraft's file formats have to be in place before the app opens anything, and its craft UI
        # runtime must be installed on the real context so interface scaling & frame hooks run.
        "cadcraft": (
            "            install_cadcraft_io();\n"
            "            cadcraft_ui_egui::framework::install_headless(&cc.egui_ctx);\n"
        ),
        "deckcraft": (
            (
                "            deckcraft_ui_egui::framework::install_headless(&cc.egui_ctx);\n"
                + ("            deckcraft_ui_egui::install_ime_pass_hooks(&cc.egui_ctx);\n" if has_ime_pass_hooks else "")
            )
            if has_craft_framework
            else ""
        ),
        "gridcraft": (
            "            gridcraft_ui_egui::framework::install_headless(&cc.egui_ctx);\n"
            if has_craft_framework
            else ""
        ),
        "effectcraft": (
            "            effectcraft_ui_egui::framework::install_headless(&cc.egui_ctx);\n"
            if re.search(r"pub fn install_headless\b", ui_text)
            else ""
        ),
        "filmcraft": (
            "            filmcraft_ui_egui::framework::install_headless(&cc.egui_ctx);\n"
            if re.search(r"pub fn install_headless\b", ui_text)
            else ""
        ),
        "soundcraft": (
            "            soundcraft_ui_egui::framework::install_headless(&cc.egui_ctx);\n"
            if re.search(r"pub fn install_headless\b", ui_text)
            else ""
        ),
        "texturecraft": (
            "            texturecraft_ui_egui::framework::install_headless(&cc.egui_ctx);\n"
            if re.search(r"pub fn install_headless\b", ui_text)
            else ""
        ),
        # PdfCraft's craft-ui runtime must be installed before PdfCraftApp::new(&cc.egui_ctx) so
        # frame input/UI hooks run and UI panels/tools respond to input.
        "wordcraft": (
            "            {\n"
            "                let system = craft::ui::runtime::env::SystemReader::unwatched();\n"
            "                system.report_theme(if matches!(cc.egui_ctx.theme(), egui::Theme::Dark) {\n"
            "                    craft::platform::appearance::Theme::Dark\n"
            "                } else {\n"
            "                    craft::platform::appearance::Theme::Light\n"
            "                });\n"
            "                let spec = craft::ui::InstallSpec::new(\n"
            "                    craft::host::target::ShellInfo::default(),\n"
            "                    std::sync::Arc::new(craft::window::system::NoWindows),\n"
            "                )\n"
            "                .system(system);\n"
            "                if let Err(e) = craft::ui::shell::embed::install(\n"
            "                    &cc.egui_ctx,\n"
            "                    spec,\n"
            "                    &wordcraft_ui_egui::ui_fonts(wordcraft_ui_egui::i18n::Lang::EN),\n"
            "                ) {\n"
            "                    log::error!(\"WordCraft runtime install failed: {e}\");\n"
            "                }\n"
            "            }\n"
        ) if not wordcraft_islahi_recipe else "",
        "pdfcraft": (
            "            {\n"
            "                let system = craft::ui::runtime::env::SystemReader::unwatched();\n"
            "                system.report_theme(if matches!(cc.egui_ctx.theme(), egui::Theme::Dark) {\n"
            "                    craft::platform::appearance::Theme::Dark\n"
            "                } else {\n"
            "                    craft::platform::appearance::Theme::Light\n"
            "                });\n"
            "                let spec = craft::ui::InstallSpec::new(\n"
            "                    craft::host::target::ShellInfo::default(),\n"
            "                    std::sync::Arc::new(craft::window::system::NoWindows),\n"
            "                )\n"
            "                .system(system);\n"
            "                if let Err(e) = craft::ui::shell::embed::install(\n"
            "                    &cc.egui_ctx,\n"
            "                    spec,\n"
            "                    &pdfcraft_ui_egui::fonts::ui_fonts(pdfcraft_ui_egui::i18n::Lang::EN),\n"
            "                ) {\n"
            "                    log::error!(\"PdfCraft runtime install failed: {e}\");\n"
            "                }\n"
            "            }\n"
        ),
        "materialcraft": (
            "            if let Err(e) = materialcraft_ui_egui::MaterialCraftApp::install_headless_runtime(&cc.egui_ctx, None) {\n"
            "                log::error!(\"MaterialCraft runtime install failed: {e}\");\n"
            "            }\n"
        ),
        "solidcraft": """            solidcraft_ui_egui::fonts::setup_bundled_fonts(&cc.egui_ctx);
            if let Some(rs) = &cc.wgpu_render_state {
                let supported = eframe::egui_wgpu::supported_msaa_samples(&rs.adapter, &rs.device, rs.target_format, None);
                let samples = if supported.contains(&4) { 4 } else if supported.contains(&2) { 2 } else { 1 };
                shell.inner.set_wgpu_split(rs, 24, 8, samples);
                solidcraft_ui_egui::gpu::install_picture_renderer(rs);
            }
""",
    }.get(app, "")
    if wordcraft_settings and not wordcraft_islahi_recipe:
        # The system reader starts from the mode the Activity's configuration reports (egui has no
        # system theme before the first frame; the shell's `before_input` reports later changes),
        # and the interface fonts are the saved language's, as the desktop app installs them.
        _replacements = (
            (
                "system.report_theme(if matches!(cc.egui_ctx.theme(), egui::Theme::Dark) {",
                "system.report_theme(if dark_mode {",
            ),
            (
                "&wordcraft_ui_egui::ui_fonts(wordcraft_ui_egui::i18n::Lang::EN),",
                "&wordcraft_ui_egui::ui_fonts(wordcraft_lang()),",
            ),
        )
        for _old, _new in _replacements:
            if create_hook.count(_old) != 1:
                raise SystemExit("WordCraft's runtime install changed: update the #247 replacements.")
            create_hook = create_hook.replace(_old, _new)
    theme_line = (
        "            cc.egui_ctx.set_theme(if dark_mode { egui::Theme::Dark } else { egui::Theme::Light });\n"
    )
    needs_cc = bool(re.search(r"\bcc\b", construct_expr) or re.search(r"\bcc\b", post_construct))
    if needs_cc:
        creator = (
            "Box::new(move |cc| {\n"
            + theme_line
            + create_hook
            + f"            {inner_decl} = {construct_expr};\n"
            + f"{post_construct}"
            + "            let shell = AndroidShell::new(inner, android_app.clone(), saf_bridge.clone_ref(), saf_state.clone(), saf_inbox.clone());\n"
            + "            Ok(Box::new(shell))\n        })"
        )
        outer_construct = f"{saf_setup}    // inner and shell constructed inside eframe creator closure below (requires cc)\n"
    else:
        creator = (
            "Box::new(move |cc| {\n"
            + theme_line
            + create_hook
            + "            Ok(Box::new(shell))\n        })"
        )
        shell_decl = "let mut shell" if (app == "solidcraft" or "shell." in create_hook) else "let shell"
        outer_construct = f"{saf_setup}    {inner_decl} = {construct_expr};\n{post_construct}    {shell_decl} = AndroidShell::new(inner, android_app.clone(), saf_bridge, saf_state, saf_inbox);\n"

    soundcraft_mic = "    saf_bridge.request_microphone_permission();\n" if app == "soundcraft" else ""
    official_app = app in OFFICIAL_STORYTOLD_APPS
    gpu_configure = "gpu_fallback::configure_wgpu_vulkan" if official_app else "gpu_fallback::configure_wgpu"
    gpu_backend_comment = (
        "    // Official Storytold suite apps prefer Vulkan with an OpenGL ES fallback: their GPU\n"
        "    // canvas, compositor, export and 3D renderers need capabilities the Android GLES\n"
        "    // backend lacks or never converges on, while a failed Vulkan start falls back to GLES.\n"
        if official_app
        else "    // Community apps keep the stable OpenGL ES backend; the startup marker makes a\n"
        "    // driver crash recoverable without pinning them to another backend.\n"
    )
    # App-specific device setup from the desktop entry points, so the shared window device
    # carries the features/limits those GPU engines expect.
    gpu_device_adjust = ""
    if filmcraft_has_optional_features:
        gpu_device_adjust += "            descriptor.required_features |= filmcraft_gpu::optional_features(adapter);\n"
    if app == "materialcraft" and "configure_material_device" in ui_text:
        gpu_device_adjust += "            materialcraft_ui_egui::configure_material_device(&mut descriptor, adapter);\n"
    if app == "texturecraft" and "pub use texturecraft_render::gpu_memory" in ui_text:
        gpu_device_adjust += (
            "            texturecraft_ui_egui::gpu_memory::configure_device_memory(adapter, &mut descriptor);\n"
            "            descriptor.required_limits = supported;\n"
            "            descriptor.required_features |= adapter.features() & eframe::wgpu::Features::PIPELINE_CACHE;\n"
        )
    gpu_descriptor_decl = "let mut descriptor" if gpu_device_adjust else "let descriptor"

    if saf:
        entry = f'''//! Generated Android launcher for {title}.
//! Starts the app's egui UI with Android Storage Access Framework (SAF) file services plus the
//! shared Android platform shell (immersive fullscreen and the Ctrl/Alt modifier-key fix).

{use_block}{platform}{saf_block}{shell}
#[cfg(target_os = "android")]
#[unsafe(no_mangle)]
fn android_main(android_app: android_activity::AndroidApp) {{
    // A panic's backtrace, to see where the Vulkan surface is created.
    #[allow(unused_unsafe)]
    unsafe {{
        std::env::set_var("RUST_BACKTRACE", "1");
        if let Some(path) = android_app.internal_data_path().or_else(|| android_app.external_data_path()) {{
            let tmp = path.join("tmp");
            let _ = std::fs::create_dir_all(&tmp);
            std::env::set_var("TMPDIR", &tmp);
        }}
    }}
    // Route Rust `log` records to logcat; without this a failed picker/save was invisible.
    android_logger::init_once(
        android_logger::Config::default()
            .with_max_level(log::LevelFilter::Info)
            .with_tag("{package_name}"),
    );
    // Detect RAM/CPU tier and publish conservative thread/cache defaults before any worker
    // pool or app thread is created (see templates/android/perf_profile.rs).
    perf_profile::init();
    log::info!("{{ARTCRAFT_ANDROID_SHELL_MARKER}} ready ({{}})", saf::SAF_MARKER);
    apply_immersive_fullscreen(&android_app);
    egui_winit::android_activity::set_activity(android_app.activity_as_ptr());
    egui_winit::android_activity::set_vm(android_app.vm_as_ptr());
{persist_env_call}    system_fonts::install_font_env(&android_app);
    let saf_bridge = saf::Bridge::new(&android_app);
    saf_bridge.request_storage_permission();
{soundcraft_mic}    let saf_state = saf_new_state();
    let saf_inbox = SafInbox::default();
{outer_construct}    let mut options = eframe::NativeOptions {{
        renderer: eframe::Renderer::Wgpu,
        viewport: egui::ViewportBuilder::default()
            .with_title("{title}")
            .with_drag_and_drop(true),
        android_app: Some(android_app.clone()),
        ..Default::default()
    }};
    // Initialize egui theme from Android system UI mode (light/dark preference)
    let dark_mode = {{
        use jni::{{JavaVM, jni_sig, jni_str, objects::JObject}};
        let app_clone = android_app.clone();
        let vm = unsafe {{ JavaVM::from_raw(app_clone.vm_as_ptr() as *mut _) }};
        vm.attach_current_thread(|env| -> jni::errors::Result<bool> {{
            let activity_raw = app_clone.activity_as_ptr() as jni::sys::jobject;
            let activity = unsafe {{ env.as_cast_raw::<JObject>(&activity_raw)? }};
            let resources = env.call_method(activity, jni_str!("getResources"), jni_sig!("()Landroid/content/res/Resources;"), &[])?
                .l()?;
            let config = env.call_method(&resources, jni_str!("getConfiguration"), jni_sig!("()Landroid/content/res/Configuration;"), &[])?
                .l()?;
            let ui_mode = env.get_field(&config, jni_str!("uiMode"), jni_sig!("I"))?.i()?;
            // UI_MODE_NIGHT_YES = 0x20, UI_MODE_NIGHT_MASK = 0x30
            let is_dark = (ui_mode & 0x30) == 0x20;
            Ok(is_dark)
        }}).unwrap_or(false)
    }};

    // Backend selection via gpu_fallback below, and the adapter's own texture/buffer sizes:
    // do not re-impose egui's 8192 px default cap here, which sends documents wider or taller
    // than that to the CPU compositor (the desktop apps raise it in their gpu_canvas too).
{gpu_backend_comment}    options.wgpu_options.surface.desired_maximum_frame_latency = Some(1);
    let gpu_state_dir = android_app.internal_data_path().or_else(|| android_app.external_data_path()).unwrap_or_else(|| std::path::PathBuf::from("."));
    let gpu_guard = {gpu_configure}(&mut options, &gpu_state_dir);
    if let eframe::egui_wgpu::WgpuSetup::CreateNew(create) = &mut options.wgpu_options.wgpu_setup {{
        create.instance_descriptor.flags = eframe::wgpu::InstanceFlags::empty();
        create.power_preference = eframe::wgpu::PowerPreference::HighPerformance;
        create.device_descriptor = std::sync::Arc::new(|adapter: &eframe::wgpu::Adapter| {{
            let supported = adapter.limits();
            let base = if adapter.get_info().backend == eframe::wgpu::Backend::Gl {{
                eframe::wgpu::Limits::downlevel_webgl2_defaults()
            }} else {{
                eframe::wgpu::Limits::default()
            }};
            let base = base.or_worse_values_from(&supported);
            {gpu_descriptor_decl} = eframe::wgpu::DeviceDescriptor {{
                label: Some("{title} wgpu device"),
                required_limits: eframe::wgpu::Limits {{
                    max_texture_dimension_2d: supported.max_texture_dimension_2d,
                    max_buffer_size: supported.max_buffer_size,
                    ..base
                }},
                ..Default::default()
            }};
{gpu_device_adjust}            descriptor
        }});
    }}
    let result = eframe::run_native(
        "{title}",
        options,
        {creator},
    );
    if let Err(error) = result {{
        log::error!("{title} Android exited with an error: {{error}}");
        gpu_guard.record_error();
    }}
}}
'''
    else:
        entry = f'''//! Generated Android launcher for {title}.
//! Starts the app's egui UI with default services plus the shared Android platform shell
//! (immersive fullscreen and the Ctrl/Alt modifier-key fix).

{use_block}{platform}{saf_block}{shell}
#[cfg(target_os = "android")]
#[unsafe(no_mangle)]
fn android_main(android_app: android_activity::AndroidApp) {{
    // A panic's backtrace, to see where the Vulkan surface is created.
    #[allow(unused_unsafe)]
    unsafe {{
        std::env::set_var("RUST_BACKTRACE", "1");
        if let Some(path) = android_app.internal_data_path().or_else(|| android_app.external_data_path()) {{
            let tmp = path.join("tmp");
            let _ = std::fs::create_dir_all(&tmp);
            std::env::set_var("TMPDIR", &tmp);
        }}
    }}
    // Route Rust `log` records to logcat; without this a failed picker/save was invisible.
    android_logger::init_once(
        android_logger::Config::default()
            .with_max_level(log::LevelFilter::Info)
            .with_tag("{package_name}"),
    );
    // Detect RAM/CPU tier and publish conservative thread/cache defaults before any worker
    // pool or app thread is created (see templates/android/perf_profile.rs).
    perf_profile::init();
    log::info!("{{ARTCRAFT_ANDROID_SHELL_MARKER}} ready ({{}})", saf::SAF_MARKER);
    apply_immersive_fullscreen(&android_app);
    egui_winit::android_activity::set_activity(android_app.activity_as_ptr());
    egui_winit::android_activity::set_vm(android_app.vm_as_ptr());
{persist_env_call}    system_fonts::install_font_env(&android_app);
    let shell_app = android_app.clone();
    let mut options = eframe::NativeOptions {{
        renderer: eframe::Renderer::Wgpu,
        viewport: egui::ViewportBuilder::default()
            .with_title("{title}")
            .with_drag_and_drop(true),
        android_app: Some(android_app.clone()),
        ..Default::default()
    }};
    // Initialize egui theme from Android system UI mode (light/dark preference)
    let dark_mode = {{
        use jni::{{JavaVM, jni_sig, jni_str, objects::JObject}};
        let app_clone = android_app.clone();
        let vm = unsafe {{ JavaVM::from_raw(app_clone.vm_as_ptr() as *mut _) }};
        vm.attach_current_thread(|env| -> jni::errors::Result<bool> {{
            let activity_raw = app_clone.activity_as_ptr() as jni::sys::jobject;
            let activity = unsafe {{ env.as_cast_raw::<JObject>(&activity_raw)? }};
            let resources = env.call_method(activity, jni_str!("getResources"), jni_sig!("()Landroid/content/res/Resources;"), &[])?
                .l()?;
            let config = env.call_method(&resources, jni_str!("getConfiguration"), jni_sig!("()Landroid/content/res/Configuration;"), &[])?
                .l()?;
            let ui_mode = env.get_field(&config, jni_str!("uiMode"), jni_sig!("I"))?.i()?;
            let is_dark = (ui_mode & 0x30) == 0x20;
            Ok(is_dark)
        }}).unwrap_or(false)
    }};

    // Backend selection via gpu_fallback below, and the adapter's own texture/buffer sizes:
    // do not re-impose egui's 8192 px default cap here, which sends documents wider or taller
    // than that to the CPU compositor (the desktop apps raise it in their gpu_canvas too).
{gpu_backend_comment}    options.wgpu_options.surface.desired_maximum_frame_latency = Some(1);
    let gpu_state_dir = android_app.internal_data_path().or_else(|| android_app.external_data_path()).unwrap_or_else(|| std::path::PathBuf::from("."));
    let gpu_guard = {gpu_configure}(&mut options, &gpu_state_dir);
    if let eframe::egui_wgpu::WgpuSetup::CreateNew(create) = &mut options.wgpu_options.wgpu_setup {{
        create.instance_descriptor.flags = eframe::wgpu::InstanceFlags::empty();
        create.power_preference = eframe::wgpu::PowerPreference::HighPerformance;
        create.device_descriptor = std::sync::Arc::new(|adapter: &eframe::wgpu::Adapter| {{
            let supported = adapter.limits();
            let base = if adapter.get_info().backend == eframe::wgpu::Backend::Gl {{
                eframe::wgpu::Limits::downlevel_webgl2_defaults()
            }} else {{
                eframe::wgpu::Limits::default()
            }};
            let base = base.or_worse_values_from(&supported);
            {gpu_descriptor_decl} = eframe::wgpu::DeviceDescriptor {{
                label: Some("{title} wgpu device"),
                required_limits: eframe::wgpu::Limits {{
                    max_texture_dimension_2d: supported.max_texture_dimension_2d,
                    max_buffer_size: supported.max_buffer_size,
                    ..base
                }},
                ..Default::default()
            }};
{gpu_device_adjust}            descriptor
        }});
    }}
    let result = eframe::run_native(
        "{title}",
        options,
        Box::new(move |cc| {{
            cc.egui_ctx.set_theme(egui::ThemePreference::System);
            Ok(Box::new(AndroidShell::new({construct_expr}, shell_app.clone())))
        }}),
    );
    if let Err(error) = result {{
        log::error!("{title} Android exited with an error: {{error}}");
        gpu_guard.record_error();
    }}
}}
'''
    (staging_dir / "src").mkdir()

    # The shared Android system-font module, referenced by `mod system_fonts;` in the entry above.
    shutil.copy2(root / "templates" / "android" / "system_fonts.rs", staging_dir / "src" / "system_fonts.rs")
    shutil.copy2(root / "templates" / "android" / text_bar_file, staging_dir / "src" / "mobile_text_bar.rs")
    shutil.copy2(root / "templates" / "android" / "touch_gestures.rs", staging_dir / "src" / "touch_gestures.rs")
    shutil.copy2(root / "templates" / "android" / "gpu_fallback.rs", staging_dir / "src" / "gpu_fallback.rs")
    shutil.copy2(root / "templates" / "android" / "perf_profile.rs", staging_dir / "src" / "perf_profile.rs")
    shutil.copy2(root / "templates" / "android" / "virtual_trackpad.rs", staging_dir / "src" / "virtual_trackpad.rs")
    if app in ("subcraft", "tracedraw", "picassosuite", "bimcraft", "earthcraft", "mapcraft", "transit", "anicraft", "papercraft", "ferrite", "pixelcraft", "clothcraft"):
        tg = staging_dir / "src" / "touch_gestures.rs"
        if tg.is_file():
            tg.write_text(re.sub(r'(?m)^\s*source:\s*egui::MouseWheelSource::.*?\n', '', tg.read_text()))
    mcp_code = (root / "templates" / "android" / "mcp_http.rs").read_text()
    suites = {
        "solidcraft": """
struct SuiteMcpServer(solidcraft_mcp::Server);
unsafe impl Send for SuiteMcpServer {}
impl McpServer for SuiteMcpServer {
    fn handle_line(&mut self, line: &str) -> Option<String> {
        self.0.handle_line(line)
    }
}
let make: MakeServer = Arc::new(move || {
    let session = solidcraft_engine::Session::default();
    let backend = Box::new(solidcraft_mcp::Headless::new(session));
    Box::new(SuiteMcpServer(solidcraft_mcp::Server::new(backend)))
});
""",
        "cadcraft": """
struct UiControlBackend;
impl cadcraft_mcp::Backend for UiControlBackend {
    fn call(&mut self, method: &str, params: serde_json::Value) -> Result<serde_json::Value, String> {
        let tx = {
            let g = crate::CONTROL_TX.lock().map_err(|e| e.to_string())?;
            g.clone().ok_or_else(|| "CadApp UI not initialized".to_string())?
        };
        let (req, pending) = cadcraft_ui_egui::ControlRequest::new(method, params);
        tx.send(req).map_err(|e| format!("failed to send to UI: {e}"))?;
        if let Ok(g) = crate::EGUI_CTX.lock() {
            if let Some(ctx) = g.as_ref() {
                ctx.request_repaint();
            }
        }
        let res = pending.wait(std::time::Duration::from_secs(30));
        if let Some(ok) = res.get("ok").and_then(|v| v.as_bool()) {
            if ok {
                Ok(res.get("result").cloned().unwrap_or(res))
            } else {
                let err = res.get("error").and_then(|v| v.as_str()).unwrap_or("command failed");
                Err(err.to_string())
            }
        } else if let Some(err) = res.get("error").and_then(|v| v.as_str()) {
            Err(err.to_string())
        } else {
            Ok(res)
        }
    }
    fn has_ui(&self) -> bool { true }
    fn describe(&self) -> String { "CADCraft Android Live UI".to_string() }
    fn agent_folders(&mut self) -> Result<serde_json::Value, String> {
        Ok(cadcraft_mcp::live::folders_reply(&Default::default(), false))
    }
}
struct SuiteMcpServer(cadcraft_mcp::Server);
unsafe impl Send for SuiteMcpServer {}
impl McpServer for SuiteMcpServer {
    fn handle_line(&mut self, line: &str) -> Option<String> {
        self.0.handle_line(line)
    }
}
let make: MakeServer = Arc::new(move || {
    let backend = Box::new(UiControlBackend);
    Box::new(SuiteMcpServer(cadcraft_mcp::Server::new(backend)))
});
""",
        "wordcraft": """
struct UiControlBackend;
impl wordcraft_mcp::Backend for UiControlBackend {
    fn call(&mut self, method: &str, params: serde_json::Value) -> Result<serde_json::Value, String> {
        let tx = {
            let g = crate::CONTROL_TX.lock().map_err(|e| e.to_string())?;
            g.clone().ok_or_else(|| "WordCraft UI not initialized".to_string())?
        };
        let (req, rx) = wordcraft_ui_egui::ControlRequest::new(method, params);
        tx.send(req).map_err(|e| format!("failed to send to UI: {e}"))?;
        if let Ok(g) = crate::EGUI_CTX.lock() {
            if let Some(ctx) = g.as_ref() {
                ctx.request_repaint();
            }
        }
        let res = rx.recv_timeout(std::time::Duration::from_secs(30)).map_err(|e| format!("UI timeout: {e}"))?;
        if let Some(ok) = res.get("ok").and_then(|v| v.as_bool()) {
            if ok {
                Ok(res.get("result").cloned().unwrap_or(res))
            } else {
                let err = res.get("error").and_then(|v| v.as_str()).unwrap_or("command failed");
                Err(err.to_string())
            }
        } else if let Some(err) = res.get("error").and_then(|v| v.as_str()) {
            Err(err.to_string())
        } else {
            Ok(res)
        }
    }
    fn has_ui(&self) -> bool { true }
    fn describe(&self) -> String { "WordCraft Android Live UI".to_string() }
}
struct SuiteMcpServer(wordcraft_mcp::Server);
unsafe impl Send for SuiteMcpServer {}
impl McpServer for SuiteMcpServer {
    fn handle_line(&mut self, line: &str) -> Option<String> {
        self.0.handle_line(line)
    }
}
let make: MakeServer = Arc::new(move || {
    let backend = Box::new(UiControlBackend);
    Box::new(SuiteMcpServer(wordcraft_mcp::Server::new(backend)))
});
""",
        "figcraft": """
struct UiControlBackend;
impl figcraft_mcp::Backend for UiControlBackend {
    fn call(&mut self, method: &str, params: serde_json::Value) -> Result<serde_json::Value, String> {
        let (reply, rx) = std::sync::mpsc::channel();
        let req = figcraft_ui_egui::ControlRequest {
            id: serde_json::json!(1),
            method: method.to_string(),
            params,
            reply,
            state: Default::default(),
            // The Android shell has no agent-supplied roots; the app's own roots apply.
            roots: None,
        };
        if let Ok(mut q) = crate::CONTROL_QUEUE.lock() {
            q.push(req);
        } else {
            return Err("FigCraft UI queue lock failed".to_string());
        }
        if let Ok(g) = crate::EGUI_CTX.lock() {
            if let Some(ctx) = g.as_ref() {
                ctx.request_repaint();
            }
        }
        let res = rx.recv_timeout(std::time::Duration::from_secs(30)).map_err(|e| format!("UI timeout: {e}"))?;
        res.result
    }
    fn has_ui(&self) -> bool { true }
    fn describe(&self) -> String { "FigCraft Android Live UI".to_string() }
}
struct SuiteMcpServer(figcraft_mcp::Server);
unsafe impl Send for SuiteMcpServer {}
impl McpServer for SuiteMcpServer {
    fn handle_line(&mut self, line: &str) -> Option<String> {
        self.0.handle_line(line)
    }
}
let make: MakeServer = Arc::new(move || {
    let backend = Box::new(UiControlBackend);
    Box::new(SuiteMcpServer(figcraft_mcp::Server::new(backend)))
});
""",
        "gridcraft": """
struct UiControlBackend;
impl gridcraft_mcp::Backend for UiControlBackend {
    fn call(&mut self, method: &str, params: serde_json::Value) -> Result<serde_json::Value, String> {
        let tx = {
            let g = crate::CONTROL_TX.lock().map_err(|e| e.to_string())?;
            g.clone().ok_or_else(|| "GridCraft UI not initialized".to_string())?
        };
        let (req, rx) = gridcraft_ui_egui::ControlRequest::new(method, params);
        tx.send(req).map_err(|e| format!("failed to send to UI: {e}"))?;
        if let Ok(g) = crate::EGUI_CTX.lock() {
            if let Some(ctx) = g.as_ref() {
                ctx.request_repaint();
            }
        }
        let res = rx.recv_timeout(std::time::Duration::from_secs(30)).map_err(|e| format!("UI timeout: {e}"))?;
        if let Some(ok) = res.get("ok").and_then(|v| v.as_bool()) {
            if ok {
                Ok(res.get("result").cloned().unwrap_or(res))
            } else {
                let err = res.get("error").and_then(|v| v.as_str()).unwrap_or("command failed");
                Err(err.to_string())
            }
        } else if let Some(err) = res.get("error").and_then(|v| v.as_str()) {
            Err(err.to_string())
        } else {
            Ok(res)
        }
    }
    fn has_ui(&self) -> bool { true }
    fn describe(&self) -> String { "GridCraft Android Live UI".to_string() }
}
struct SuiteMcpServer(gridcraft_mcp::Server);
unsafe impl Send for SuiteMcpServer {}
impl McpServer for SuiteMcpServer {
    fn handle_line(&mut self, line: &str) -> Option<String> {
        self.0.handle_line(line)
    }
}
let make: MakeServer = Arc::new(move || {
    let backend = Box::new(UiControlBackend);
    Box::new(SuiteMcpServer(gridcraft_mcp::Server::new(backend)))
});
""",
        "deckcraft": """
struct UiControlBackend;
impl deckcraft_mcp::Backend for UiControlBackend {
    fn call(&mut self, method: &str, params: serde_json::Value) -> Result<serde_json::Value, String> {
        let tx = {
            let g = crate::CONTROL_TX.lock().map_err(|e| e.to_string())?;
            g.clone().ok_or_else(|| "DeckCraft UI not initialized".to_string())?
        };
        let (req, rx) = deckcraft_ui_egui::ControlRequest::new(method, params);
        tx.send(req).map_err(|e| format!("failed to send to UI: {e}"))?;
        if let Ok(g) = crate::EGUI_CTX.lock() {
            if let Some(ctx) = g.as_ref() {
                ctx.request_repaint();
            }
        }
        let res = rx.recv_timeout(std::time::Duration::from_secs(30)).map_err(|e| format!("UI timeout: {e}"))?;
        if let Some(ok) = res.get("ok").and_then(|v| v.as_bool()) {
            if ok {
                Ok(res.get("result").cloned().unwrap_or(res))
            } else {
                let err = res.get("error").and_then(|v| v.as_str()).unwrap_or("command failed");
                Err(err.to_string())
            }
        } else if let Some(err) = res.get("error").and_then(|v| v.as_str()) {
            Err(err.to_string())
        } else {
            Ok(res)
        }
    }
    fn has_ui(&self) -> bool { true }
    fn describe(&self) -> String { "DeckCraft Android Live UI".to_string() }
}
struct SuiteMcpServer(deckcraft_mcp::Server);
unsafe impl Send for SuiteMcpServer {}
impl McpServer for SuiteMcpServer {
    fn handle_line(&mut self, line: &str) -> Option<String> {
        self.0.handle_line(line)
    }
}
let make: MakeServer = Arc::new(move || {
    let backend = Box::new(UiControlBackend);
    Box::new(SuiteMcpServer(deckcraft_mcp::Server::new(backend)))
});
""",
        "designcraft": """
struct UiControlBackend;
impl designcraft_mcp::Backend for UiControlBackend {
    fn call(&mut self, method: &str, params: serde_json::Value) -> Result<serde_json::Value, String> {
        let tx = {
            let g = crate::CONTROL_TX.lock().map_err(|e| e.to_string())?;
            g.clone().ok_or_else(|| "DesignCraft UI not initialized".to_string())?
        };
        let (req, rx) = designcraft_ui_egui::ControlRequest::new(method, params);
        tx.send(req).map_err(|e| format!("failed to send to UI: {e}"))?;
        if let Ok(g) = crate::EGUI_CTX.lock() {
            if let Some(ctx) = g.as_ref() {
                ctx.request_repaint();
            }
        }
        let res = rx.recv_timeout(std::time::Duration::from_secs(30)).map_err(|e| format!("UI timeout: {e}"))?;
        if let Some(ok) = res.get("ok").and_then(|v| v.as_bool()) {
            if ok {
                Ok(res.get("result").cloned().unwrap_or(res))
            } else {
                let err = res.get("error").and_then(|v| v.as_str()).unwrap_or("command failed");
                Err(err.to_string())
            }
        } else if let Some(err) = res.get("error").and_then(|v| v.as_str()) {
            Err(err.to_string())
        } else {
            Ok(res)
        }
    }
    fn has_ui(&self) -> bool { true }
    fn describe(&self) -> String { "DesignCraft Android Live UI".to_string() }
}
struct SuiteMcpServer(designcraft_mcp::Server);
unsafe impl Send for SuiteMcpServer {}
impl McpServer for SuiteMcpServer {
    fn handle_line(&mut self, line: &str) -> Option<String> {
        self.0.handle_line(line)
    }
}
let make: MakeServer = Arc::new(move || {
    let backend = Box::new(UiControlBackend);
    Box::new(SuiteMcpServer(designcraft_mcp::Server::new(backend)))
});
""",
        "lightcraft": """
struct UiControlBackend;
impl lightcraft_mcp::Backend for UiControlBackend {
    fn call(&mut self, method: &str, params: serde_json::Value) -> Result<serde_json::Value, String> {
        let tx = {
            let g = crate::CONTROL_TX.lock().map_err(|e| e.to_string())?;
            g.clone().ok_or_else(|| "LightCraft UI not initialized".to_string())?
        };
        let (req, rx) = lightcraft_ui_egui::ControlRequest::new(method, params);
        tx.send(req).map_err(|e| format!("failed to send to UI: {e}"))?;
        if let Ok(g) = crate::EGUI_CTX.lock() {
            if let Some(ctx) = g.as_ref() {
                ctx.request_repaint();
            }
        }
        let res = rx.recv_timeout(std::time::Duration::from_secs(30)).map_err(|e| format!("UI timeout: {e}"))?;
        if let Some(ok) = res.get("ok").and_then(|v| v.as_bool()) {
            if ok {
                Ok(res.get("result").cloned().unwrap_or(res))
            } else {
                let err = res.get("error").and_then(|v| v.as_str()).unwrap_or("command failed");
                Err(err.to_string())
            }
        } else if let Some(err) = res.get("error").and_then(|v| v.as_str()) {
            Err(err.to_string())
        } else {
            Ok(res)
        }
    }
    fn has_ui(&self) -> bool { true }
    fn describe(&self) -> String { "LightCraft Android Live UI".to_string() }
}
struct SuiteMcpServer(lightcraft_mcp::Server);
unsafe impl Send for SuiteMcpServer {}
impl McpServer for SuiteMcpServer {
    fn handle_line(&mut self, line: &str) -> Option<String> {
        self.0.handle_line(line)
    }
}
let make: MakeServer = Arc::new(move || {
    let backend = Box::new(UiControlBackend);
    Box::new(SuiteMcpServer(lightcraft_mcp::Server::new(backend)))
});
""",
        "pdfcraft": """
struct SuiteMcpServer(pdfcraft_automation::mcp::McpServer);
unsafe impl Send for SuiteMcpServer {}
impl McpServer for SuiteMcpServer {
    fn handle_line(&mut self, line: &str) -> Option<String> {
        self.0.handle_line(line)
    }
}
let make: MakeServer = Arc::new(move || {
    let auto = pdfcraft_automation::Automation::new();
    Box::new(SuiteMcpServer(pdfcraft_automation::mcp::McpServer::new(auto)))
});
""",
        "soundcraft": """
struct UiControlBackend;
impl soundcraft_automation::Backend for UiControlBackend {
    fn call(&mut self, method: &str, params: serde_json::Value) -> Result<serde_json::Value, String> {
        let tx = {
            let g = crate::CONTROL_TX.lock().map_err(|e| e.to_string())?;
            g.clone().ok_or_else(|| "SoundCraft UI not initialized".to_string())?
        };
        let (req, rx) = soundcraft_ui_egui::ControlRequest::new(method, params);
        tx.send(req).map_err(|e| format!("failed to send to UI: {e}"))?;
        if let Ok(g) = crate::EGUI_CTX.lock() {
            if let Some(ctx) = g.as_ref() {
                ctx.request_repaint();
            }
        }
        let res = rx.recv_timeout(std::time::Duration::from_secs(30)).map_err(|e| format!("UI timeout: {e}"))?;
        if let Some(ok) = res.get("ok").and_then(|v| v.as_bool()) {
            if ok {
                Ok(res.get("result").cloned().unwrap_or(res))
            } else {
                let err = res.get("error").and_then(|v| v.as_str()).unwrap_or("command failed");
                Err(err.to_string())
            }
        } else if let Some(err) = res.get("error").and_then(|v| v.as_str()) {
            Err(err.to_string())
        } else {
            Ok(res)
        }
    }
    fn has_ui(&self) -> bool { true }
    fn describe(&self) -> String { "SoundCraft Android Live UI".to_string() }
}
struct SuiteMcpServer(soundcraft_automation::mcp::Server<UiControlBackend>);
unsafe impl Send for SuiteMcpServer {}
impl McpServer for SuiteMcpServer {
    fn handle_line(&mut self, line: &str) -> Option<String> {
        let msg: serde_json::Value = serde_json::from_str(line).ok()?;
        let res = self.0.handle(&msg)?;
        serde_json::to_string(&res).ok()
    }
}
let make: MakeServer = Arc::new(move || {
    let backend = UiControlBackend;
    Box::new(SuiteMcpServer(soundcraft_automation::mcp::Server::new(backend)))
});
""",
        "effectcraft": """
struct SuiteMcpServer(effectcraft_automation::McpServer);
unsafe impl Send for SuiteMcpServer {}
impl McpServer for SuiteMcpServer {
    fn handle_line(&mut self, line: &str) -> Option<String> {
        self.0.handle_line(line)
    }
}
let make: MakeServer = Arc::new(move || {
    let session = effectcraft_engine::Session::new();
    let backend = effectcraft_automation::Backend::headless(session);
    Box::new(SuiteMcpServer(effectcraft_automation::McpServer::new(backend)))
});
""",
        "filmcraft": """
use filmcraft_automation::FilmcraftMcp;
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader as TokioBufReader};

struct SuiteMcpServer {
    rt: tokio::runtime::Runtime,
    client_in: tokio::io::DuplexStream,
    lines: tokio::io::Lines<TokioBufReader<tokio::io::DuplexStream>>,
}

impl SuiteMcpServer {
    fn new() -> Option<Self> {
        let rt = tokio::runtime::Builder::new_current_thread().enable_all().build().ok()?;
        let (client_in, server_in) = tokio::io::duplex(65536);
        let (server_out, client_out) = tokio::io::duplex(65536);
        let lines = TokioBufReader::new(client_out).lines();
        let session = filmcraft_engine::Session::default();
        let mcp = FilmcraftMcp::headless(session);
        rt.spawn(async move {
            let _ = mcp.serve_io(server_in, server_out).await;
        });
        Some(Self { rt, client_in, lines })
    }
}

impl McpServer for SuiteMcpServer {
    fn handle_line(&mut self, line: &str) -> Option<String> {
        let input = format!("{line}\\n");
        self.rt.block_on(async {
            self.client_in.write_all(input.as_bytes()).await.ok()?;
            self.client_in.flush().await.ok()?;
            self.lines.next_line().await.ok()?
        })
    }
}

let make: MakeServer = Arc::new(move || {
    SuiteMcpServer::new().map(|s| Box::new(s) as Box<dyn McpServer>).unwrap_or_else(|| {
        Box::new(DefaultMcpServer::new(app_name.clone(), app_version.clone()))
    })
});
""",
        "materialcraft": """
use materialcraft_automation::MaterialCraftMcp;
use rmcp::ServiceExt;
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader as TokioBufReader};

struct SuiteMcpServer {
    rt: tokio::runtime::Runtime,
    client_in: tokio::io::DuplexStream,
    lines: tokio::io::Lines<TokioBufReader<tokio::io::DuplexStream>>,
}

impl SuiteMcpServer {
    fn new() -> Option<Self> {
        let rt = tokio::runtime::Builder::new_current_thread().enable_all().build().ok()?;
        let (client_in, server_in) = tokio::io::duplex(65536);
        let (server_out, client_out) = tokio::io::duplex(65536);
        let lines = TokioBufReader::new(client_out).lines();
        let session = materialcraft_automation::Headless::default_session();
        let headless = materialcraft_automation::Headless::new(session, materialcraft_automation::Filesystem::TrustedLocal);
        let mcp = MaterialCraftMcp::headless(headless);
        rt.spawn(async move {
            let _ = mcp.serve((server_in, server_out)).await;
        });
        Some(Self { rt, client_in, lines })
    }
}

impl McpServer for SuiteMcpServer {
    fn handle_line(&mut self, line: &str) -> Option<String> {
        let input = format!("{line}\\n");
        self.rt.block_on(async {
            self.client_in.write_all(input.as_bytes()).await.ok()?;
            self.client_in.flush().await.ok()?;
            self.lines.next_line().await.ok()?
        })
    }
}

let make: MakeServer = Arc::new(move || {
    SuiteMcpServer::new().map(|s| Box::new(s) as Box<dyn McpServer>).unwrap_or_else(|| {
        Box::new(DefaultMcpServer::new(app_name.clone(), app_version.clone()))
    })
});
""",
        "texturecraft": """
use texturecraft_automation::TexturecraftMcp;
use rmcp::ServiceExt;
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader as TokioBufReader};

struct SuiteMcpServer {
    rt: tokio::runtime::Runtime,
    client_in: tokio::io::DuplexStream,
    lines: tokio::io::Lines<TokioBufReader<tokio::io::DuplexStream>>,
}

impl SuiteMcpServer {
    fn new() -> Option<Self> {
        let rt = tokio::runtime::Builder::new_current_thread().enable_all().build().ok()?;
        let (client_in, server_in) = tokio::io::duplex(65536);
        let (server_out, client_out) = tokio::io::duplex(65536);
        let lines = TokioBufReader::new(client_out).lines();
        let session = texturecraft_automation::Headless::default_session().ok()?;
        let headless = texturecraft_automation::Headless::new(session, texturecraft_automation::Filesystem::TrustedLocal);
        let mcp = TexturecraftMcp::headless(headless);
        rt.spawn(async move {
            let _ = mcp.serve((server_in, server_out)).await;
        });
        Some(Self { rt, client_in, lines })
    }
}

impl McpServer for SuiteMcpServer {
    fn handle_line(&mut self, line: &str) -> Option<String> {
        let input = format!("{line}\\n");
        self.rt.block_on(async {
            self.client_in.write_all(input.as_bytes()).await.ok()?;
            self.client_in.flush().await.ok()?;
            self.lines.next_line().await.ok()?
        })
    }
}

let make: MakeServer = Arc::new(move || {
    SuiteMcpServer::new().map(|s| Box::new(s) as Box<dyn McpServer>).unwrap_or_else(|| {
        Box::new(DefaultMcpServer::new(app_name.clone(), app_version.clone()))
    })
});
"""
    }
    default_make = '''    let make: MakeServer = Arc::new(move || {
        Box::new(DefaultMcpServer::new(app_name.clone(), app_version.clone()))
    });'''
    if app in suites and (app != "wordcraft" or bool(re.search(r"pub (?:use .*::|struct )ControlRequest\b", ui_text))):
        mcp_code = mcp_code.replace(default_make, suites[app].strip())
    if deckcraft_platform_new:
        mcp_code = mcp_code.replace("deckcraft_ui_egui::ControlRequest::new", "craft::automation::control::ControlRequest::new")
    if app == "cadcraft" and not cadcraft_agent_folders:
        mcp_code = mcp_code.replace(
            "    fn agent_folders(&mut self) -> Result<serde_json::Value, String> {\n"
            "        Ok(cadcraft_mcp::live::folders_reply(&Default::default(), false))\n"
            "    }\n",
            "",
        )
    (staging_dir / "src" / "mcp_http.rs").write_text(mcp_code)
    # The custom IME bridge is removed to allow egui native IME. Do not copy ime_bridge.rs

    # Audio output on Android: the apps get their audio backend from the platform layer (cpal), and
    # their desktop modules are plain cpal code compiled straight from the app's own source into the
    # launcher (no app edit). `mod audio;` / `mod audio_out;` in the entry picks them up.
    # (AUDIO_MODULES is defined above, beside the launcher dependencies it implies.)
    if app in AUDIO_MODULES:
        _, filename, _ = AUDIO_MODULES[app]
        src_audio = src / "apps" / app / "src" / filename
        if src_audio.is_file():
            shutil.copy2(src_audio, staging_dir / "src" / filename)
    (staging_dir / "src" / "lib.rs").write_text(entry)
    (staging_dir / ".artcraft-android-builder-generated").write_text(
        GENERATOR_VERSION + "\n"
        "Generated by artcraft-android-builder. Edit adapters/" + app + "/ for persistent customizations; "
        "do not hand-edit generated source if you want regeneration.\n"
    )
    # Validate the generated manifest before publishing the directory into Cargo's apps/* workspace glob.
    tomllib.loads((staging_dir / "Cargo.toml").read_text())
    staging_dir.rename(android_dir)
except BaseException:
    shutil.rmtree(staging_dir, ignore_errors=True)
    raise
print(f"Generated NativeActivity wrapper for {title}.")
print(f"  Engine crate: {engine_pkg}")
print(f"  UI crate: {ui_pkg}")
print(f"  UI app type: {app_type}")
print(f"  Icon: {icon.relative_to(src) if icon.is_relative_to(src) else icon}")
print("  Orientation: sensor (allows portrait and landscape rotation)")

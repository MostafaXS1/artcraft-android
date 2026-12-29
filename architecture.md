# ArtCraft Android Builder - Architecture

This document describes the end-to-end architecture of the ArtCraft Android Builder. It is intended to be a complete technical reference covering every system, component, and integration point in this repository.

## Table of Contents

- [Overview](#overview)
- [Repository Layout](#repository-layout)
- [Supported Apps](#supported-apps)
- [High-Level Build Flow](#high-level-build-flow)
- [Entry Points and Orchestration](#entry-points-and-orchestration)
- [Build Pipeline (8 Stages)](#build-pipeline-8-stages)
- [Source Acquisition and Integrity](#source-acquisition-and-integrity)
- [Upstream Fixes and Patches](#upstream-fixes-and-patches)
- [Launcher Generation (Generated vs Adapters)](#launcher-generation-generated-vs-adapters)
- [Cargo Workspace Patching and Vendoring](#cargo-workspace-patching-and-vendoring)
- [Android Project Generation](#android-project-generation)
- [Shared Runtime Modules](#shared-runtime-modules)
- [Storage Access Framework (SAF)](#storage-access-framework-saf)
- [File Associations and Intents](#file-associations-and-intents)
- [Soft Keyboard and IME](#soft-keyboard-and-ime)
- [System Fonts](#system-fonts)
- [Persistence and UI Scale](#persistence-and-ui-scale)
- [Staged Copy Management](#staged-copy-management)
- [Printing](#printing)
- [Clipboard](#clipboard)
- [Updates](#updates)
- [Icons and Theming](#icons-and-theming)
- [Hardware-Accelerated Video Rendering & Playback Engine](#hardware-accelerated-video-rendering--playback-engine)
- [Mouse, Touch, Scrolling, and Input](#mouse-touch-scrolling-and-input)
- [Back Button Handling](#back-button-handling)
- [Lifecycle, Fullscreen, and Edge-to-Edge](#lifecycle-fullscreen-and-edge-to-edge)
- [Signing and Build Output](#signing-and-build-output)
- [Verification](#verification)
- [Adapters (Custom Ports)](#adapters-custom-ports)
- [Vendored Crates](#vendored-crates)
- [CI/CD](#cicd)
- [Logging and Debugging](#logging-and-debugging)
- [Operational Notes and Failure Modes](#operational-notes-and-failure-modes)
- [Key Files Reference](#key-files-reference)

---

## Overview

The ArtCraft Android Builder produces locally-signed 64-bit Android APKs (`arm64-v8a`, plus `x86_64` for universal builds where supported; RSCode is arm64-only) from official upstream repositories of the ArtCraft suite and community creative tools. It uses a hybrid approach:
- Directly builds 40 applications and the standalone ArtCraft Launcher APK.
- For standard apps, it generates a thin GameActivity-based Rust launcher that wires up platform services (file dialogs, persistence, printing, font import) into the app's APIs (`GENERATOR_VERSION="97"`).
- For apps needing specialized JNI, C libraries, Termux IPC, or custom lifecycles, it uses custom adapters across 27 per-app adapter directories in `adapters/` (including PhotoCraft, VectorCraft, Coiman IDE, RSCode, SubCraft, SolidCraft, PicassoSuite, AniCraft, ClothCraft, etc.).
- It vendors and patches dependencies (`winit`, `egui-winit`, `rfd`, `arboard`, `egui-wgpu`, `android-activity`, `krilla`, `ffmpeg-sys-next`, `midir`, etc.) to add Android-specific desktop input (mouse/trackpad hover, wheel, gestures), system clipboard via JNI, SAF integration, ANR-safe non-blocking lifecycles, and surface recovery fixes.
- It shares runtime modules (SAF bridge, font import, system fonts, update checker, hardware-accelerated video rendering) across generated launchers and adapters; soft-keyboard input uses `android-activity`'s native GameActivity IME.
- It manages SDK/NDK/JDK discovery and bootstrap, automated Gradle packaging, local keystore signing, and release artifact verification.
- The overall ecosystem supports 47 applications (40 directly built + 7 external catalog apps) plus the ArtCraft Launcher (48 entries total; see [`docs/ported-apps.md`](docs/ported-apps.md)).

---

## Repository Layout

```
artcraft-android-builder/
├── build.sh                 # Release build entry point for applications
├── build-debug.sh           # Debug build entry point for applications
├── build-launcher.sh        # Dedicated build script for ArtCraft Launcher APK
├── clean.sh                 # Workspace cleanup script
├── lib/
│   ├── build-common.sh      # Modular coordinator script (~245 lines)
│   ├── toolchain.sh         # SDK/NDK/JDK discovery, constants, tool verification
│   ├── catalog.sh           # App catalog resolution, titles, repos, origins
│   ├── source.sh            # Source acquisition, clone/checkout, integrity checks
│   ├── upstream_patches.py  # Standalone upstream compile fixes
│   ├── launcher_generator.py# Generates GameActivity launchers & SAF recipes
│   ├── vendoring.sh         # Dependency vendoring & workspace setup
│   ├── cargo_patches.py     # Cargo workspace patching & crate overrides
│   ├── signing.sh           # Keystore & certificate generation
│   ├── packaging.sh         # cargo-ndk compilation, Gradle assembly, verification
│   ├── android_project.py   # Generates AndroidManifest.xml, Gradle project, themes
│   ├── app_icons.py         # Generates adaptive and legacy launcher icons
│   ├── file_associations.py  # Central intent filter and MIME registry
│   ├── scrolling.sh         # App-side two-finger scroll and momentum patches
│   ├── ime.sh               # Soft keyboard Backspace return patches (WordCraft)
│   ├── font_import.sh       # File > Add Font File… / Add Font Folder… (creative apps)
│   ├── export_paths.sh      # Default export folders (Pictures/Movies/Documents/Music)
│   ├── topbar_modifiers.sh  # Configurable Shift/Ctrl/Alt + action buttons in the topbar
│   ├── fullscreen_toggle.sh # Immersive-mode toggle and its JNI bridge
│   ├── about_dialog.sh      # Unofficial-port disclaimer in the About dialog
│   ├── subcraft.sh          # SubCraft file handoff patch (files::deliver_android)
│   ├── ffmpeg_android.sh    # Builds Android FFmpeg / libvpx / opus / mediacodec libraries
│   └── patch_egui_winit_safe_area.py # Display-cutout safe-area patch for egui-winit
├── test/                    # Validation and unit test suite
│   ├── check_releases.py        # Release tag and upstream sync validator
│   ├── test_adapters.py         # Tests for all custom adapters
│   ├── test_android_project.py  # Tests for Gradle project generation
│   ├── test_cargo_patches.py    # Tests for Cargo workspace patching
│   ├── test_catalog.py          # Tests for app catalog resolution
│   ├── test_file_associations.py # Tests for file associations & MIME
│   ├── test_font_import.py     # Tests for the File > Add Font File… patches
│   ├── test_android_fixes.py   # Signing, SAF multi-select, DWG, export folders, crash guards
│   ├── test_launcher_generator.py # Tests for launcher generator
│   ├── test_source.py           # Tests for source tree completeness
│   ├── test_toolchain.py        # Tests for toolchain and SDK discovery
│   └── test_upstream_patches.py # Tests for upstream compile fixes
├── templates/
│   ├── android/             # Shared Java and Rust runtime modules
│   │   ├── SafActivity.java
│   │   ├── saf_bridge.rs
│   │   ├── font_import.rs   # File > Add Font File… / Add Font Folder…
│   │   ├── system_fonts.rs
│   │   ├── ArtCraftIme.java
│   │   └── UpdateCheck.java
│   └── gradle/              # Gradle wrapper templates
├── launcher/                # ArtCraft Launcher suite source code
│   ├── Cargo.toml
│   ├── apps/
│   │   ├── artcraft-launcher-android/ # Android launcher app & catalog (47 apps)
│   │   ├── artcraft-launcher-web/     # Web launcher target
│   │   └── artcraft-launcher/         # Desktop launcher binary
│   └── crates/
│       ├── core/            # Catalog, versioning, release metadata
│       ├── native/          # Platform runtime utilities
│       └── ui-egui/         # egui user interface components
├── adapters/                # 27 per-app custom adapters (photocraft, vectorcraft, coiman-tablet, rscode, etc.)
├── vendor/                  # Vendored and patched native crates
├── docs/                    # Technical documentation
│   ├── ported-apps.md       # Complete index of all 48 ported app/launcher entries
│   ├── porting-guide.md     # Detailed porting processes and runtime bridges
│   ├── ci-workflow.md       # CI/CD architecture and pipeline reference
│   └── FILMCRAFT_OPTIMIZATION_ROADMAP.md # Video pipeline performance roadmap
├── .github/workflows/       # GitHub Actions CI matrix workflows
├── source/                  # Upstream git checkouts (per-app)
├── sources/                 # Local read-only clones used while porting (gitignored)
├── build/                   # Isolated Cargo target build directories per app
├── output/                  # Built release and debug APKs
├── logs/                    # Timestamped build logs
└── keys/                    # Signing keystore and password
```

Notes:
- `source/` checkouts are preserved across builds (not reset). Changes to Android port are kept.
- `build/<app>/target/` is isolated per app.
- `android-sdk/` may be created by builder if missing.
- `.cache/jdk/` for downloaded Temurin JDK if needed.

---

## Supported Apps

ArtCraft Android supports **48 applications plus the ArtCraft Launcher** (49 entries), categorized into:

1. **Official Storytold Suite (16 apps):**
   `photocraft`, `vectorcraft`, `filmcraft`, `lightcraft`, `pdfcraft`, `effectcraft`, `designcraft`, `figcraft`, `wordcraft`, `soundcraft`, `deckcraft`, `cadcraft`, `gridcraft`, `materialcraft`, `texturecraft`, `anicraft`.
2. **Community Applications with In-Tree Adapters & Direct CI Builds (25 apps):**
   `subcraft`, `solidcraft`, `bimcraft`, `capsulecraft`, `diagramcraft`, `earthcraft`, `humanmotioncraft`, `mapcraft`, `notecraft`, `paintcraft`, `picassosuite`, `prowave`, `rustgis`, `tracedraw`, `transit`, `coiman-tablet`, `coiman-mobile`, `pcbcraft`, `rscode`, `fieldcraft`, `papercraft`, `ferrite`, `pixelcraft`, `clothcraft`, `mailcraft`.
3. **Community Applications Tracked via Launcher Catalog (7 apps):**
   `keydeck`, `values`, `letters`, `procraft`, `capcraft`, `concat`, `shapecraft`.
4. **ArtCraft Launcher (1 app):**
   `launcher` (`artcraft-launcher-android`).

All 41 applications in groups 1 and 2 plus the ArtCraft Launcher are built via `build.sh` / `build-launcher.sh` and are verified in the CI matrix. For complete details, upstream links, and repository origins, see [`docs/ported-apps.md`](docs/ported-apps.md).

---

## High-Level Build Flow

```mermaid
flowchart TD
  A[build.sh/build-debug.sh] --> B[lib/build-common.sh]
  B --> C[lib/toolchain.sh: Validate tools, lock, bootstrap SDK/NDK/JDK]
  B --> D[lib/catalog.sh: Resolve app metadata & origins]
  B --> E[lib/source.sh: Fetch/reuse upstream source & integrity]
  B --> F[lib/upstream_patches.py: Apply upstream fixes]
  B --> G[Apply patches: scrolling/ime/subcraft]
  B --> H[lib/launcher_generator.py or adapter: Prepare launcher]
  B --> I[lib/vendoring.sh & lib/cargo_patches.py: Patch Cargo.toml & vendor deps]
  B --> J[lib/android_project.py & lib/app_icons.py: Gradle project & icons]
  B --> K[lib/signing.sh: Keystore & signing key]
  B --> L[lib/packaging.sh: cargo-ndk build, Gradle assemble, verify bridge]
  L --> M[Copy to output/]
```

---

## Entry Points and Orchestration

### `build.sh` / `build-debug.sh`
Simple wrappers that call `lib/build-common.sh` with `MODE` ("release"/"debug") and pass arguments.

### `build-launcher.sh`
Dedicated script that compiles the native ArtCraft Launcher Android APK (`output/Artcraft-launcher.apk`) with Gradle from `launcher/`.

### `lib/build-common.sh`
Modular coordinator script (~245 lines). It coordinates the 8 build stages by sourcing single-responsibility shell modules and invoking dedicated Python tools:
- **`lib/toolchain.sh`**: Discovers and bootstraps Android SDK/NDK and Temurin JDK, manages `.artcraft-build.lock`, verifies CLI tools (`cargo ndk`, `git`, `python3`), and defines platform constants (`BUILDER_VERSION="0.7.1"` in `lib/build-common.sh`, `UPDATE_API_URL`, `UPDATE_PAGE_URL`, `SAF_APPS`, `TARGET_SDK`, `BUILD_TOOLS_VERSION`).
- **`lib/catalog.sh`**: Central registry for supported apps (`resolve_app_catalog`), mapping app identifiers to `TITLE`, upstream `REPO`, and custom `APP_ORIGIN` routing (e.g. SubCraft, SolidCraft, Coiman IDE, PicassoSuite, ProWave, Transit, ClothCraft).
- **`lib/source.sh`**: Handles upstream git cloning (`--depth 1`), release tag resolution (`-stable`), branch checkout (`-main`), source reuse verification (`source_tree_is_complete`), and craft fonts checkout.
- **`lib/upstream_patches.py`**: Standalone script applying upstream compilation fixes (PhotoCraft export presets, CADCraft egui downgrade, Coiman IDE, DiagramCraft).
- **`lib/launcher_generator.py`**: Generates thin GameActivity launchers (`apps/$APP-android/`), SAF recipe glue, and manifest configurations (`GENERATOR_VERSION="97"`).
- **`lib/vendoring.sh`**: Handles crate vendoring from `vendor/` to `source/$APP/vendor/` and workspace configuration.
- **`lib/cargo_patches.py`**: Applies `[patch.crates-io]` workspace overrides to `Cargo.toml`, strips Wayland/X11 from winit, updates crates, and installs the update checker bridge.
- **`lib/signing.sh`**: Manages the local keystore, certificate generation, and signing keys.
- **`lib/packaging.sh`**: Executes `cargo-ndk` compilation, Gradle project build, bridge verification (`verify_android_bridge`), APK alignment, and release copying to `output/`.

---

## Build Pipeline (8 Stages)

As indicated by `say 1`..`say 8`:
1. **Checking build tools...** - verify git/cargo/python3/tomllib, cargo-ndk present/installed
2. **Finding Android SDK and NDK...** - discover/bootstrap SDK/NDK/JDK for Gradle
3. **Fetching official source for $TITLE...** - clone/reuse source with integrity checks
4. **Preparing the GameActivity launcher...** - adapter or generator, apply patches
5. **Preparing a builder-owned signing key...** - create/use JKS keystore
6. **Building $TITLE ($MODE)...** - cargo-ndk + Gradle
7. **Verifying the Android file bridge in the built APK...** - `verify_android_bridge`
8. **Build succeeded.**

---

## Source Acquisition and Integrity

### Reuse logic
If `source/$APP` exists:
- Must be a git checkout (`.git` dir) else fail
- Origin must match expected origin (`APP_ORIGIN` or `REPO` trimmed) else fail
- `source_tree_is_complete()` checks tracked files in `crates` and `apps` exist on disk; if missing (interrupted clone) fail and ask to move aside

### Clone logic
If missing:
- Clone to scratch `source/.clone-$APP.$$`, verify complete, move into place
- Disk space check: >= 1GB free in `source/`
- Ref selection:
  - `-stable` (default): resolve latest published release tag via GitHub releases redirect (`/releases/latest`) with `git ls-remote` semver fallback, checkout tag if found else default branch
  - `-main|-latest`: default branch
  - `-tag=...` or `-branch=...`: use specified ref
- Clone with `--depth 1`

### Craft fonts (optional)
For apps embedding shared fonts (WordCraft, PdfCraft): looks for `source/craft-fonts/fonts/manifest.txt`, clones from `https://github.com/storytold/craft-fonts.git` if missing (depth 1), sets `CRAFT_FONTS_DIR` if present.

---

## Upstream Fixes and Patches

### Upstream compile fixes (`lib/upstream_patches.py`)
Guarded fixes applied only if broken text present and not already fixed:
- **PhotoCraft**: adds missing `export_presets: take(&mut m, "export_presets")` in `crates/engine/src/presets/mod.rs`
- **CADCraft**: downgrades dependencies due to egui 0.37 breakage (egui/eframe/egui-wgpu to 0.36, harfrust to 0.13.3, quick-xml to 0.41, rstar to 0.12)
- **Coiman IDE**: patches upstream dependencies and Termux command shims

### App-side patches (shell scripts)
- **`lib/scrolling.sh`**: Patches app source for two-finger scrolling/momentum. Works with vendored winit/egui-winit that recognize gestures. Patches to prevent selection on first finger, add momentum (Android sends no momentum). Applied to all apps.
- **`lib/subcraft.sh`**: Adds `files::deliver_android(purpose, paths)` to SubCraft so incoming files (intents/drops) go into same queue as picked files. Only for SubCraft.
- **`lib/ime.sh`**: WordCraft's source-level Backspace fix for IMEs that deliver `DeleteSurrounding` at the start of a paragraph. Applied only to WordCraft.

All patches are guarded/idempotent.

---

## Launcher Generation (Generated vs Adapters)

### Detection
- If `adapters/$APP/prepare.sh` exists and is executable: run it with args `"$APP" "$TITLE" "$SRC" "$MODE"`. Sets up custom adapter.
- Else: run `lib/launcher_generator.py` to create `source/$APP/apps/$APP-android/`.

### Generator behavior (summary)
- Creates Android crate dir `apps/$APP-android/`
- Uses `GENERATOR_VERSION="97"`. Marker file `.artcraft-android-builder-generated` contains version; if present and matches, may skip full regen in some cases, but generator runs each build and writes files.
- Inspects upstream workspace: reads `Cargo.toml` to find crates, detects UI crate type (eframe/App, Services/Hooks patterns), determines app type/constructors
- Copies shared modules: `templates/android/system_fonts.rs`, `templates/android/font_import.rs` (with the app's `register`), and conditionally `templates/android/saf_bridge.rs` (if SAF needed)
- Generates `src/lib.rs` with `android_main` wiring eframe/GameActivity, immersive fullscreen, modifier key handling, clipboard shortcuts (Ctrl/Cmd+C/X/V), native IME polling, system fonts, bar appearance, back button mapping to Escape, close-guard integration, input probe, persistence/UI scale/staged pruning logic as applicable
- Adds dependencies to `Cargo.toml` of launcher (eframe with features, egui-winit, android-activity, log, android_logger, serde_json if needed, jni)
- Copies resources/icons via `lib/app_icons.py`
- Patches intent filters via `lib/file_associations.py`
- Installs update checker (`UpdateCheck.java`) later via `lib/cargo_patches.py`

### Adapter behavior
- `adapters/README.md` describes adapter structure: `adapters/<app>/Cargo.toml`, `src/lib.rs`, `res/...`, optionally `java/...`, `prepare.sh`
- `prepare.sh` copies adapter into `source/$APP/apps/$APP-android/`, removes `prepare.sh`/`README.md`, copies shared `system_fonts.rs` next to adapter sources
- Adapters provide complete shell (e.g. PhotoCraft/VectorCraft have custom JNI SAF bridges, SubCraft inlines SAF bridge)
- Builder does not rewrite adapter sources like it does generated ones

---

## Cargo Workspace Patching and Vendoring

For each build, patches applied to `source/$APP/Cargo.toml` via Python regex replacements in `[patch.crates-io]`:

- **egui-winit**: replace with `vendor/egui-winit` (patched for Android clipboard via JNI)
- **rfd** (if used): replace with `vendor/rfd` (Android stub/backend routing through `rfd::artcraft_saf`)
- **arboard** (if used): replace with `vendor/arboard` (Android stub)
- **winit**: replace with `vendor/winit` (patched Android backend for mouse/trackpad/wheel/hover; for apps that already vendor winit, only `src/platform_impl/android` overwritten)
- **egui-wgpu**: replace with `vendor/egui-wgpu` (surface recovery fix)
- **android-activity**: replace with `vendor/android-activity` (ANR-safe callbacks, native GameActivity IME show/hide, exported `set_nonblocking_callbacks`)

Also copies from `ROOT/vendor/*` to `SRC/vendor/*`, removes `vendor/*/target` dirs.

---

## Android Project Generation

`lib/android_project.py` reads launcher crate `[package.metadata.android]` and generates:
- `AndroidManifest.xml`: permissions, application/activity entries, MAIN/LAUNCHER intent filter, meta-data. No `<package>` attr (AGP sets namespace), no `<uses-sdk>` (handled by defaultConfig).
- `res/values/themes.xml`: `Theme.Artcraft` parent `Theme.AppCompat.NoActionBar`, `android:windowFullscreen=true`, `android:windowBackground=@android:color/black`
- `android/` Gradle project: `settings.gradle`, `build.gradle` (AGP 8.7.3), `gradle.properties`, wrapper copied from `templates/gradle/`. Source sets point up one level to `../java`, `../res`, `../jniLibs`, manifest at `../AndroidManifest.xml`. Signing configured via env vars `ARTCRAFT_KEYSTORE*`. Dependencies include AppCompat, androidx.core, androidx.games:games-activity, Kotlin BOM.
- `.artcraft-gradle.properties`: `MIN_SDK` for cargo-ndk

`versionCode` computed as `(1 << 24) | (major << 16) | (minor << 8) | patch` from app semver (ndk-build2 compatible).

---

## Shared Runtime Modules

### `templates/android/SafActivity.java` (shared Activity base logic)
Extends `GameActivity` (via generated/adapted Activities), package `__PACKAGE__`. Key features:
- Permissions: requests MANAGE_EXTERNAL_STORAGE/READ/WRITE as needed, `safRequestStoragePermission()`
- SAF pickers: `safRequestOpen(id,multiple)`, `safRequestSave(id,name)`, `safRequestFolder(id)` start `Intent.ACTION_OPEN_DOCUMENT`/`ACTION_CREATE_DOCUMENT`/`ACTION_OPEN_DOCUMENT_TREE`, results in `onActivityResult` queued as JSON to `results` queue
- Font import: `safRequestFontFiles(id,multiple)`, `safRequestFontFolder(id)`, `safPollFonts()` use their **own** request codes and `fontResults` queue, so a font pick is never mistaken for a document open/save. The chosen fonts are copied into app-private `custom-fonts/` by a worker thread, bounded to 32 MiB per file, 5,000 files, 4 GiB and 1,000 folders.
- URI persistence: `SharedPreferences PREFS = "<pkg>_saf_uri_map"` maps staged paths to `content://` URIs (`uri:<path>`)
- Staging: files copied to app-private storage under `files/media/` with collision handling (suffixes like ` (2)`) and name sanitization. Reuses existing staged file if name matches and not taken. Tracks suggested names.
- `safCommit(path)`: writes staged file bytes to remembered SAF URI via `ContentResolver.openOutputStream`, tries to match a Save target by stem if exact path not found (never an opened document), adjusts extension if needed
- Intent handling: collects incoming URIs from `getIntent()`/`getClipData()`, copies them off UI thread to `files/media/` staging, queues paths for `intentPoll()`. Supports drag-drop.
- IME: no Java host. While egui wants the keyboard, the Rust shell sets the editor info, resets `AndroidApp::set_text_input_state`, polls `AndroidApp::text_input_state().text` each frame, diffs the buffer into egui `Backspace`/`Text`/`Enter` events, and requests a 16 ms repaint so typing appears without waiting for another wakeup. `show_soft_input(false)`/`hide_soft_input(false)` open and close the native GameActivity IME.
- Printing: `printDocument(title, pdfBytes)` creates temp PDF, uses `PrintManager` with custom `PdfPrintAdapter`, returns "OK" or error
- Fullscreen/insets: applies immersive sticky mode, edge-to-edge, bar icon appearance based on theme
- Back key: `onKeyDown` for `KEYCODE_BACK` returns false (lets winit see it as handled) so winit reports `Key::BrowserBack` (mapped to Escape by shell)
- Drag-drop, motion events, modifiers handled
- Device classification: `isHighDensityDevice()` returns `true` if `smallestScreenWidthDp < 600` (phone-class) — despite comments saying ">600 dpi" in some places, implementation is width-based
- Update checker integration point (`UpdateCheck.start(this)`)
- Markers and logging

### `templates/android/saf_bridge.rs` (Rust JNI SAF bridge)
Module `saf`. Shared by generated launchers and SubCraft adapter copies it inline.
- `SAF_MARKER = "ARTCRAFT_ANDROID_SAF_BRIDGE_V3"`, `PICK_TIMEOUT = 180s`
- `NonblockingCallbacks` RAII: sets `android_activity::set_nonblocking_callbacks(true)` during blocking picks, restores on drop (prevents ANR of JVM callbacks)
- `Bridge` holds `AndroidApp` and `Arc<JavaVM>`, methods: `request_open/save/folder`, `request_font_files`, `request_font_folder`, `poll_fonts`, `pick_blocking`, `pick_blocking_worker`, `commit`, `poll`, `files_dir`, `intent_poll`, `intent_pending`, `print_document`, `request_storage_permission`
- `SaveMirror`: tracks staged save paths by id, watches for writes, calls `commit()` to mirror to SAF URI. Scans periodically (every ~200ms family scan mentioned) to detect writes. A file that appears beside the staged path after the pick is the app's own write (it added or replaced the extension) and is committed too, even when it was already fully written when it was discovered — otherwise the chosen document stays 0 B.
- JSON protocol over JNI for picker results

### `templates/android/system_fonts.rs`
Installs system fonts from `/system/fonts`, `/product/fonts` as lowest priority in egui font families (checked each frame). Links fonts to user locations in **internal** storage: `$HOME/.fonts`, `$HOME/.local/share/fonts`, `$XDG_DATA_HOME/fonts` with minimal `fonts.conf`. Internal storage needed because external refuses symlink. Discovers user fonts from `/storage/emulated/0/Fonts`, `/sdcard/Fonts` or subdirs (needs MANAGE_EXTERNAL_STORAGE). Maintains links every few seconds, handles migration from old single-link setup. Also provides `install_font_env(app)` to set `HOME`/`XDG_DATA_HOME` to internal dir and env vars.

### `templates/android/UpdateCheck.java`
Checks GitHub latest release vs baked `__BUILDER_VERSION__`, shows notification after 5s delay (once per version, unless snoozed for 3 days via "Remind me in 3 days"). Uses `INTERNET` permission.

### `templates/android/font_import.rs` (File › Add Font File… / Add Font Folder…)
Shared UI-side module copied into each app's UI crate by `lib/font_import.sh`. It owns the pending
request (`request`/`kind_of`), the bounded recursive folder scan, the status window (`show`), the
per-app `register` (appended at build time so an imported face reaches the app's own text engine),
and `restore`/`sync_user_dirs`/`poll_user_dirs` for re-indexing on startup and for the shared
`/storage/emulated/0/Fonts` folder. The shell calls `pump(open, poll)` once a frame; the menu
commands call `request(kind)`. Recipes exist for PhotoCraft, VectorCraft, DesignCraft, TraceDraw,
FigCraft and EffectCraft; other apps are skipped with a log line rather than failing the build.

---

## Storage Access Framework (SAF)

### Design
- Java side stages chosen documents in app-private external dir: `/storage/emulated/0/Android/data/<pkg>/files/media/<name>` (with collision suffixes). External dir preferred (visible via USB/MTP) vs internal (invisible). Internal used only for font links.
- `SharedPreferences` maps `uri:<stagedPath>` -> SAF `content://` URI for write-back.
- Apps write to staged paths as if local files; `SaveMirror` detects writes and calls `safCommit()` to copy to original SAF URI.
- `safCommit()` tries exact path match, else matches by stem (extension may change), ensures suggested extension preserved.
- Picker results queued as JSON to `results` queue, polled by Rust `saf_poll()`.
- Blocking picks use `NonblockingCallbacks` (android-activity patch) to avoid ANR.
- Timeout 180s for blocking picks.

### SAF Apps
`SAF_APPS` (defined in `lib/toolchain.sh`) covers all 39 other direct apps (`designcraft`, `deckcraft`, `gridcraft`, `wordcraft`, `lightcraft`, `effectcraft`, `filmcraft`, `cadcraft`, `soundcraft`, `pdfcraft`, `figcraft`, `subcraft`, `solidcraft`, `materialcraft`, `texturecraft`, `notecraft`, `diagramcraft`, `paintcraft`, `bimcraft`, `tracedraw`, `picassosuite`, `capsulecraft`, `humanmotioncraft`, `rustgis`, `earthcraft`, `mapcraft`, `prowave`, `transit`, `anicraft`, `coiman-tablet`, `coiman-mobile`, `rscode`, `pcbcraft`, `fieldcraft`, `papercraft`, `ferrite`, `pixelcraft`, `clothcraft`, `mailcraft`). PhotoCraft and VectorCraft use custom adapters with the same SAF patterns.

### Per-app SAF Recipes (in generator)
Complex recipes define how each app integrates SAF:
- **State**: `SafState` with id counter, inboxes/maps, `SaveMirror`
- **Services/Hooks**: injected into app (e.g. `Services::pick_open`, `pick_save`, `file_dialog`, `Hooks::file_dialog_async`, `printer`/`print_native`, etc.)
- **Poll**: `saf_poll()` consumes results, routes to inboxes or triggers commits
- **Async dialogs**: many apps run pickers on worker threads (to avoid blocking frame loop / ANR on surface loss)
- **WordCraft** special: 0.20+ asks for every file through its host's file service (`host.files().pick`, answer taken on a later frame); the launcher installs `AndroidFiles` with `WordApp::with_host` (the default host answers every pick "cancelled"), `saf_poll` hands the picker's answers to it (and any other id to `rfd::artcraft_saf`), and watches the chosen documents via `SaveMirror`
- **PDFCraft**: uses vendored rfd Android backend routed through `rfd::artcraft_saf`, `saf_poll` delivers results to rfd
- **GridCraft/DeckCraft/LightCraft/CADCraft/SoundCraft/EffectCraft/FilmCraft/FigCraft**: various patterns (sync blocking, async workers, Services trait vs struct, etc.)
- **Intent opening**: apps can register `open_incoming(path)` and watcher thread calls `intentPending()` every ~200ms to wake, polls with `intentPoll()`. Note: shared `SafActivity.java` does NOT define `intentPending()` - adapters (PhotoCraft/VectorCraft/SubCraft) define it; generated launchers rely on it? Generator adds watcher if intent handling configured; missing method causes NoSuchMethodError caught in Rust (logs and stops watcher per comments in codebase)

---

## File Associations and Intents

`lib/file_associations.py` is single source of truth:
- `EXT_MIME`: maps extensions to MIME types (verified against Android). First is primary, others are aliases.
- `ASSOCIATIONS`: per-app extension lists
- `intent_filter_toml(app)`: builds full intent filter array
  - Always includes MAIN/LAUNCHER
  - For apps with mimes: adds VIEW with mimes, VIEW http/https with mimes (browsable), SEND/SEND_MULTIPLE with mimes
  - For apps with extensions: adds VIEW by extension (no MIME, matches typeless) and VIEW by extension with `mimeType="*/*"` (for octet-stream cases). Uses `scheme` content/file, `host="*"`, `pathPattern` for `.*\.<ext>` (properly escaped for TOML/manifest)
- Patched into Cargo.toml manifests by generator and adapters

---

## Soft Keyboard and IME

- android-activity/GameActivity owns the native IME; there is no Java `EditText` host or `InputConnection`
- The shell treats a focused egui field or egui's IME output (`ctx.output(|o| o.ime.is_some())`) as editing, so canvas text tools work too
- On focus gain it sets the editor info, clears `text_input_state`, and calls `show_soft_input(false)`; on focus loss it calls `hide_soft_input(false)`
- Each frame while editing it diffs `text_input_state().text`: removed characters become `Event::Key` Backspace, added text becomes `Event::Text`, a newline becomes `Event::Key` Enter
- A 16 ms repaint keeps typing responsive because GameActivity text events do not wake winit
- A pointer press or non-Escape key while editing re-shows the keyboard after Android's Back key dismissed it
- Keyboard overlays the surface (doesn't resize)

---

## System Fonts

- Loads faces from `/system/fonts`, `/product/fonts` as lowest priority in every egui font family (re-checked each frame)
- Links to internal dirs: `$HOME/.fonts`, `$HOME/.local/share/fonts`, `$XDG_DATA_HOME/fonts` (internal because symlink not allowed on external). Creates minimal `fonts.conf`
- Finds user fonts in `/storage/emulated/0/Fonts` (or subdirs) after MANAGE_EXTERNAL_STORAGE granted
- Deduplicates via single real folder with symlinks from others
- Migrates old single-link setups
- Refreshes links every few seconds
- `HOME`/`XDG_DATA_HOME` point to internal even though other data goes to external

---

## Persistence and UI Scale

### Persistence
- Apps with persistence recipes get load/save hooks
- Config stored in app's private external storage under `config/` (restored at startup)
- `XDG_CONFIG_HOME`, `XDG_CACHE_HOME` pointed to same location; `HOME`, `XDG_DATA_HOME` pointed to internal (for fonts)
- Persist dir helpers, load after construction, save periodically/on exit
- Per-app recipes define how to load/save (e.g. from `inner.ui`/`inner.session`)
- **WordCraft** 0.20+ (where the source has `WordApp::with_settings` and `frame_input`): the launcher opens WordCraft's own settings store (`config/wordcraft/config.toml`, as on the desktop), imports the launcher's older `config/ui.json` once, hands the store to `WordApp::with_settings` and the host, and only flushes it on pause/exit. The shell starts every frame with `embed::before_input(ctx, |out| app.frame_input(out))`, so Interface theme, Interface language and Interface size apply; Automatic language follows Android's preferred languages, and egui's light/dark (system bars) follows the theme WordCraft draws. WordCraft gets no phone 150% bootstrap (its sizes are absolute), and an interface size saved before #247 (chosen while it had no effect) goes back to Auto once; the marker that records this is written only after the reset is saved

### UI Scale
- On first launch for phone-class devices (smallest width < 600dp): applies default scale once
- PhotoCraft-like 150% for document apps, 85% for canvas apps (VectorCraft 75%), others per recipe
- Controlled by `device_scale_first_time(dir)` using `device_class` sidecar (independent of settings file so upgrades get it)
- Applied after `persist_load`, written back via `persist_save`
- Tablets left alone

`isHighDensityDevice()` in Java returns `smallestScreenWidthDp < 600` (phone-class).

---

## Staged Copy Management

For apps with `recent_paths`/`open_paths` in recipes:
- Tracks staged files in `files/media/`
- When files leave recent list and not open, staged copy deleted (original SAF URI remains)
- `uri:` mappings in SharedPreferences kept for re-opening
- Delayed sweep after 30s clears orphaned staged copies (not referenced, older than 60s)
- Pruning runs periodically

---

## Printing

- WordCraft/GridCraft offer printer "Android print system"
- Rust calls `bridge.print_document(title, pdf_bytes)`
- Java creates temp PDF, uses `PrintManager.print()` with `PdfPrintAdapter` 
- Returns "OK" or error string

---

## Clipboard

- Patched egui-winit provides system clipboard via JNI (`ClipboardManager`) on Android
- Shell also handles Ctrl/Cmd+C/X/V shortcuts, synthesizing egui Copy/Cut/Paste events
- `craft::platform::clipboard::SystemClipboard` (used by PDFCraft, PhotoCraft, VectorCraft, …)
  writes and reads through `vendor/arboard`'s Android JNI backend. `patch_craft_libs` in
  `lib/cargo_patches.py` injects the Android `offer` backend that delegates `write`/`formats` to
  arboard (the Wayland/X11 backend cannot compile on Android), so menu Copy/Cut/Paste works.

---

## Updates

- `UpdateCheck.java` checks GitHub releases API after 5s delay
- Compares baked `BUILDER_VERSION` with latest release tag/version
- Notifies once per version if newer, unless snoozed for 3 days via "Remind me in 3 days"
- Needs `INTERNET` permission

---

## Icons and Theming

### Icons
- Generated via `lib/app_icons.py` 
- Produces legacy mipmaps + adaptive icons (API 26+): background (solid brand color vector), foreground (artwork on transparent 108dp safe zone), monochrome layer for themed icons
- Prefers explicit `-appicon`, then app's vector icon, then largest PNG, never other ArtCraft app branding
- PhotoCraft/VectorCraft adapters also get same treatment

### Theming
- Follows system light/dark (`prefers-color-scheme`), live updates
- In-app appearance setting can override (system default)
- Status/nav bar icons adjusted per theme
- Theme is `Theme.Artcraft` (AppCompat.NoActionBar) with fullscreen and black background

---

## Hardware-Accelerated Video Rendering & Playback Engine

Video playback, trimming, timeline scrubbing, and high-resolution exporting on Android require sustained high-throughput frame processing. ArtCraft Android integrates a comprehensive hardware acceleration engine across all video suite applications (`picassosuite`, `filmcraft`):

### 1. Android NDK AMediaCodec Architecture
- Leverages the Android NDK `AMediaCodec` low-level native API (`libmediandk.so`).
- Dedicated hardware video decoders and encoders for major mobile codecs:
  - H.264 / AVC (`h264_mediacodec`)
  - HEVC / H.265 (`hevc_mediacodec`)
  - VP9 (`vp9_mediacodec`)
  - AV1 (`av1_mediacodec`)
- Bypasses slow CPU software routines (`libx264`, `libvpx`, `dav1d`), dramatically lowering thermal throttling, eliminating dropped frames during playback, and slashing export times by up to 10x.

### 2. FFmpeg CLI Hardware Binding via Named MediaCodec Wrappers
- Architectural requirement: in FFmpeg CLI, `-hwaccel mediacodec` does not auto-bind MediaCodec to default decoders (`h264`, `hevc`). Instead, FFmpeg requires explicit named decoder wrappers (`-c:v h264_mediacodec`, `-c:v hevc_mediacodec`, `-c:v vp9_mediacodec`, `-c:v av1_mediacodec`) specified before `-i <file>`.
- MediaCodec hardware decoders resolve hardware stride padding directly into standard system planar memory (RGBA / NV12 / YUV420P).
- Decoded frames stream directly into egui color textures (`TextureHandle`) without requiring intermediary OpenGL surface callbacks or CPU pixel manipulation loops.
- Hardware-accelerated encoding is utilized for timeline rendering and clip export via `-c:v h264_mediacodec -b:v <bitrate> -pix_fmt nv12`, avoiding CPU software encoding stalls.

### 3. Builder-Level FFmpeg Toolchain (`lib/ffmpeg_android.sh`)
- Automated cross-compilation pipeline produces standalone Android ARM64 `ffmpeg` and `ffprobe` binaries.
- Configured with `--enable-jni --enable-mediacodec --enable-libx264 --enable-libvpx --enable-libopus --disable-vulkan`.
- Embedded inside the APK under `extra-jniLibs/arm64-v8a/` and discovered dynamically at runtime via `/proc/self/maps` and native library directories, requiring zero Termux or external packages.

### 4. Per-Application Acceleration & CPU Fallback Elimination
- **PicassoSuite (`adapters/picassosuite/prepare.sh`)**:
  - `crates/picasso-decode/src/hw.rs` & `lib.rs`: Eliminates the startup latency benchmark trap where initial 50–100ms MediaCodec initialization caused `Trial` benchmarks to permanently force CPU decoding (`faster_way = false`); Android forces `faster_way = Some(true)` and disables trial step down.
  - `crates/picasso-export/src/lib.rs` & `video.rs`: Defaults `Hardware::MediaCodec` on Android across `ExportSpec`, `Options::default()`, and `DeliverForm`; disables B-frames (`enc.set_max_b_frames(0)`) for MediaCodec stability, forces `Pixel::NV12`, and omits `GLOBAL_HEADER` to prevent container stalls.
- **FilmCraft (`templates/filmcraft/android_mediacodec.rs`)**:
  - Zero-Copy Surface Pipeline: Initializes `COLOR_FormatSurface` (2130706441) via `AMediaCodec_createInputSurface` with `priority = 0` and `operating-rate = 10000.0`, unlocking direct GPU texture-to-encoder rendering.
  - In-Place Direct Buffer Conversion (`rgba_to_nv12_direct`): Parallelized Rayon integer conversion writes directly into `input_buf.buffer_mut()`, eliminating intermediate `Vec<u8>` heap allocations and full-frame `memcpy` overhead.
  - Decoder Fallback Trap Elimination: Removed `HybridDecoder` tripwire in `decoder_factory`, returning `MediaCodecDecoder` directly so transient timeouts or parameter set updates never degrade to CPU software decoding.

---

## Mouse, Touch, Scrolling, and Input

- Patched winit provides proper mouse support (hover, buttons, wheel, trackpad) vs touch-only
- Two-finger scroll/pinch-zoom via patched backend; app-side patches prevent selection, add momentum
- Trackpad smooth scrolling with coasting, mouse wheel in notches
- Drag-drop supported

---

## Back Button Handling

- winit consumes back key, reports as `Key::BrowserBack`
- Shell maps `BrowserBack` to `Key::Escape` (consumed if app handles it)
- If not consumed and app has close guard, shows app's quit prompt; otherwise finishes activity
- Apps with `close_requested()`/`quit_requested` get same behavior as desktop window close

---

## Lifecycle, Fullscreen, and Edge-to-Edge

- Immersive sticky fullscreen, bars transparent
- Bar icon appearance synced to theme
- Selection handles/long-press toolbar suppressed over native surface
- Edge-to-edge drawing

---

## Signing and Build Output

- Keystore: `keys/artcraft-builder.jks` (JKS), created if missing with RSA 2048 10000 days
- Password stored in `keys/.keystore-password` (random if creating new keystore, 'android' for compatibility if keystore exists from older builds)
- Passed to Gradle via env vars `ARTCRAFT_KEYSTORE`, `ARTCRAFT_KEYSTORE_PASSWORD`, `ARTCRAFT_KEY_ALIAS="artcraftbuilder"`, `ARTCRAFT_KEY_PASSWORD`
- APK naming: `output/<app>-<version>.apk` (release) or `output/<app>-<version>-debug.apk` (debug), version from app Cargo.toml
- Output paths: `source/<app>/`, `build/<app>/target/`, `logs/<app>-<mode>-<stamp>.log`

---

## Verification

### Build-time verification
- `verify_android_bridge(app, apk)` checks:
  - If app needs APK2/bridge (in `SAF_APPS` or adapter has java_sources), verify
  - Reads manifest from adapter or generated launcher to get package/activity and MAIN/LAUNCHER
  - If using aapt2, checks launchable-activity
  - Checks APK contains Activity class in dex and has .so files in lib/
- Fails build if bridge missing

### CI verification
- Checks APK size >= 1MB
- Runs `unzip -tq` on APK
- Validates all artifacts before bundling/release

---

## Adapters (Custom Ports)

Located in `adapters/` (27 custom adapters):
- **photocraft**: Custom shell with JNI SAF bridge (`pcRequestOpen/Save`, `pcPollPickerResult`), Java Activity `PhotoCraftActivity`, custom persistence/intent handling, modifier tracking, has `prepare.sh`
- **vectorcraft**: Custom shell with JNI SAF bridge (`vcRequestOpen/Save`, `vcPollPickerResult`), Java Activity `VectorCraftActivity`, modifier key tracking, uses `start_pick` pattern
- **subcraft**: Custom shell, inlines SAF bridge (`adapters/subcraft/src/saf.rs`), uses vendored rfd with Android backend, has `files::deliver_android` support via `subcraft.sh`
- **solidcraft**: Parametric 3D CAD modeling, custom egui/wgpu vendoring, non-LTO link optimizations
- **coiman-tablet / coiman-mobile**: Full desktop code editor, Termux IPC bridge via `com.termux.RUN_COMMAND` to run git/cargo/python and LSP, custom soft keyboard bottom inset and status bar toggle, VS Code themes
- **rscode**: VS Code rebuilt in Rust on GPUI with Android shell backends (proot/Termux bridge, built-in git/ripgrep/fastfetch, Android WebView panels and custom IME)
- **picassosuite**: Multi-page video editing suite, bundled libvpx and FFmpeg cross-compiled for Android
- **anicraft**: Frame-by-frame 2D animation, bundled FFmpeg Android export pipeline (`lib/ffmpeg_android.sh`)
- **prowave**: Digital audio workstation (DAW) and synthesizer, MIDI and DSP synthesis pipelines
- **bimcraft**: Building Information Modeling (BIM) architectural viewer with IFC model parsing
- **capsulecraft**: Note-taking and email message archives using `.eml` files
- **diagramcraft**: Visio-style technical diagramming, flowcharts, and stencil manipulation
- **earthcraft**: 3D globe explorer with tile streaming and touch navigation
- **humanmotioncraft**: Humanoid character posing, skeletal kinematics, and 3D animation
- **mapcraft**: Brush-based 3D level editor and geometry tools
- **notecraft**: Local-first markdown notebooks and knowledge management
- **paintcraft**: Digital painting and sketching canvas
- **rustgis**: Geospatial information systems (GIS) and map rendering
- **tracedraw**: Vector illustration and bezier tracing
- **transit**: Digital audio workstation track sequencing and arrangement
- **pcbcraft**: Printed circuit board design and layout, vendored custom `egui-wgpu`, SAF document bridge, dedicated manifest namespace
- **fieldcraft**: Finite element analysis and simulation, GPU mesh simulation crates, 24-bit depth buffer, clamped texture limits (8192), SAF storage migration
- **papercraft**: Local vector design and infinite canvas, SAF document import/export, multi-touch pinch zoom/pan/rotate
- **ferrite**: Lightweight Markdown/JSON text editor, custom `termios` shim (`vendor/termios`), GameActivity IME soft keyboard bridge and dynamic viewport resize
- **pixelcraft**: Fast native pixel art editor and animator, touch canvas navigation and pixel grid scaling
- **clothcraft**: Cloth simulation and garment patterning, DXF/SVG pattern import, multi-touch draped mesh navigation

Adapter README (`adapters/README.md`) explains when to use adapters vs generated launcher.

---

## Vendored Crates

Patched dependencies are maintained in `vendor/`:
- **android-activity**: ANR-safe callbacks, native GameActivity IME show/hide, exported `set_nonblocking_callbacks`
- **arboard**: Android JNI clipboard backend (`ClipboardManager`); `set_html` writes the plain-text alternative
- **egui_dock**: Docking tab panels for egui workspaces
- **egui-wgpu** / **egui-wgpu-0.36**: Surface recovery fix (release old surface before creating new); skipped where upstream already pins its own storytold/egui fork rev (AniCraft, DesignCraft, EffectCraft, VectorCraft, CadCraft, WordCraft, PhotoCraft, MaterialCraft, and others)
- **egui-winit** / **egui-winit-0.36**: Android clipboard backend via JNI. The 0.37 copy also exposes non-Windows `OwnerHandle`/`DisabledOwner`/`apply_owner_to_window_attributes` and `RecreatedWindowBounds::from_info` shims for newer fork eframe revisions; `patch_wgpu_registry` patches crates.io `egui-winit` 0.38.x for the vendored winit's `ImeResetCompleted` variant
- **ffmpeg-sys-next**: NDK FFmpeg C bindings with automatic Android MediaCodec decode hardware acceleration
- **krilla** / **krilla-svg**: Vector graphics and PDF rendering engine
- **midir**: Android MIDI subsystem backend
- **rfd**: Android backend routing through `rfd::artcraft_saf`
- **rustls-platform-verifier**: Android platform X.509 certificate verification
- **sys-locale**: Android system locale discovery
- **winit**: Android backend patched for pointer, mouse hover, wheel, and trackpad gestures

---

## CI/CD

See `.github/workflows/build.yml` and `docs/ci-workflow.md`. Key points:
- **Dynamic Matrix Evaluation (`prepare`):** Evaluates inputs and commit message directives (`[build: wordcraft]`, `[build: launcher]`, `[skip ci]`), dynamically building only the requested apps or the full 40-app matrix.
- **Parallel Builds:** Builds all 40 applications and the ArtCraft Launcher in parallel runner matrix jobs.
- **Triggers:** Push to branches/tags, manual dispatch (mode: release/debug, source_version: stable/main, release_build).
- **Concurrency Control:** Cancels in-progress runs for the same git reference to prevent runner queue starvation.
- **Caching:** Multi-tier caching with `sccache` (GHA backend for C/C++ and Rust object files), Cargo registry/git db, and Gradle caches.
- **Toolchain:** Python 3.12, Java 21 (Temurin 21), Rust stable (`aarch64-linux-android`), and prebuilt `cargo-ndk`.
- **Integrity Validation & Release:** Validates APK size (>= 1MB) and ZIP structure (`unzip -tq`), aggregates all APKs into `artcraft-all-apks`, packages failed build logs, and automatically creates GitHub Releases on version tag pushes (`v*` or `android-v*`).
- **Failure diagnostics:** a failed job also appends the last 150 log lines to the public run summary (`Report build log on failure`), because the raw job log needs authentication to read.
- **Signing:** the builder validates the keystore before building and verifies the finished APK with `apksigner verify --verbose --min-sdk-version 21 --print-certs` (`verify_apk_signature`), checking that v1, v2 and v3 schemes are all present; `--min-sdk-version 21` is required because apksigner otherwise skips v1/v2 verification for minSdk 28 APKs.

---

## Logging and Debugging

- Build logs in `logs/<app>-<mode>-<stamp>.log`
- Rust logs go to logcat (via android_logger)
- Shell uses `say N "message"`, failures go through `fail()` which reports line number
- Markers in .so: e.g. `ARTCRAFT_*_ANDROID_SHELL_V*`, `ARTCRAFT_ANDROID_SAF_BRIDGE_V3`, `ARTCRAFT_ANDROID_NATIVE_IME_V1`

---

## Operational Notes and Failure Modes

- **Single build at a time**: enforced by flock lock
- **Incomplete checkout**: detected and refused; move aside and retry
- **Disk space**: checks for >=1GB before cloning
- **Origin safety**: refuses to reuse checkout with unexpected origin
- **JDK version**: Gradle needs 17-23; builder finds or downloads Temurin 21
- **SDK/NDK**: searches common locations, downloads if missing
- **Upstream fixes**: guarded, no-op if already fixed
- **Patches**: idempotent where possible
- **ANR prevention**: NonblockingCallbacks for blocking SAF picks, async dialogs for some apps
- **Surface loss**: egui-wgpu fix, WordCraft uses async dialogs
- **Font links**: must be in internal storage (external can't symlink)
- **Intent pending**: only adapters define it; generated launchers may have watcher issues if not handled
- **isHighDensityDevice naming**: returns true for small screens (width < 600dp), not high DPI
- **Supported scale**: 40 directly buildable applications + ArtCraft Launcher, with 48 ported app/launcher entries (40 direct + 7 external catalog apps + launcher) documented in `docs/ported-apps.md`

---

## Key Files Reference

| File | Purpose |
|------|---------|
| `build.sh` / `build-debug.sh` | Main application build entry points |
| `build-launcher.sh` | Dedicated ArtCraft Launcher build entry point |
| `lib/build-common.sh` | Modular coordinator script (< 250 lines) |
| `lib/toolchain.sh` | SDK/NDK/JDK discovery, constants, tool verification, lock management |
| `lib/catalog.sh` | App catalog resolution, titles, repository URLs, custom origin checks |
| `lib/source.sh` | Source acquisition, git shallow cloning, integrity checks, craft fonts |
| `lib/upstream_patches.py` | Standalone script for upstream compile fixes (PhotoCraft, CADCraft, Coiman IDE) |
| `lib/launcher_generator.py` | Standalone GameActivity launcher generator & per-app SAF recipes |
| `lib/vendoring.sh` | Crate vendoring and workspace setup |
| `lib/cargo_patches.py` | Cargo workspace patching, crates-io overrides, winit stripping, updater injection |
| `lib/signing.sh` | Keystore management and local certificate signing |
| `lib/packaging.sh` | cargo-ndk compilation, Gradle assembly, bridge verification, output copying |
| `lib/android_project.py` | Manifest/Gradle/theme generation |
| `lib/file_associations.py` | Intent filter registry |
| `lib/app_icons.py` | Icon generation |
| `lib/scrolling.sh` | Scroll/momentum patches |
| `lib/ime.sh` | WordCraft Backspace-at-paragraph-start patch |
| `lib/subcraft.sh` | SubCraft file handoff patch |
| `launcher/` | ArtCraft Launcher source code (desktop & Android) |
| `test/check_releases.py` | Release tag and upstream sync validator |
| `test/test_launcher_generator.py` | Unit tests for launcher generator |
| `test/test_upstream_patches.py` | Unit tests for upstream compile fixes |
| `test/test_cargo_patches.py` | Unit tests for Cargo workspace patching |
| `test/test_toolchain.py` | Unit tests for toolchain and SDK discovery |
| `test/test_catalog.py` | Unit tests for app catalog resolution |
| `templates/android/SafActivity.java` | Shared Activity base |
| `templates/android/saf_bridge.rs` | Rust SAF JNI bridge |
| `templates/android/system_fonts.rs` | System fonts |
| `templates/android/UpdateCheck.java` | Update checker |
| `adapters/*` | 27 custom adapters |
| `vendor/*` | 15 patched dependencies |
| `.github/workflows/build.yml` | CI/CD build matrix workflow |
| `README.md` | General overview and quickstart |
| `docs/ported-apps.md` | Comprehensive index of all 48 ported app/launcher entries |
| `docs/porting-guide.md` | Detailed step-by-step porting processes and runtime bridges |
| `docs/ci-workflow.md` | Detailed CI/CD documentation |

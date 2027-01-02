# Changelog

## v0.9.0 — 2026-12-30

**Added**: **Android-Anything** rebrand and redesigned launcher — new upright Android-head `A` brand logo and green customizable accent, Studio Grid Blue layout, unified app directory with category filters, Markdown rendering in About/Changelog, enlarged card icons, polished detail header/progress bar/red Cancel button, centered favourite button, and streamlined 5-tab navigation (`Apps · Updates · Favourites · Installed · Settings`) with the overflow menu removed
**Added**: **Android-Anything Website** hosted via GitHub Pages with live GitHub Releases APK downloads (`arm64-v8a` / `x86_64`), device screenshot lightbox, FAQ, shareable `?app=` / `?category=` deep links, What's New modal, Open Graph previews, and verified F-Droid repo link
**Added**: **DiaCraft** (`-diacraft`) — diagramming, stencils, and ShapeSheet formulas, now ported and indexed in the launcher
**Added**: **rustyteX** (`-rustytex`) — offline LaTeX reader and editor with live PDF preview (`hayro`), now ported and indexed in the launcher
**Added**: **Pubcraft** (`-pubcraft`) — desktop publishing app for `.pubx` flyers, newsletters, and brochures with `.pub` import and PDF/image/Office export, now ported and indexed in the launcher
**Added**: **KDE Android apps** from [MostafaXS1/kde-android](https://github.com/MostafaXS1/kde-android) — **Kdenlive**, **Glaxnimate**, **Kate**, **Subtitle Composer**, **Okular**, **Kalzium**, **KStars**, **LabPlot**, **Calligra Words**, **Calligra Sheets**, **Calligra Stage**, **Karbon**, and **Calligra Plan** — indexed in the launcher catalog and website
**Added**: **PdfCraft X** external app indexed in the launcher catalog, plus configurable **long-press-to-right-click delay** (`135`–`4000 ms`) across apps (#309)
**Added**: In-app launcher **self-update checker** (replacing the launcher's own catalog entry) with banner and Settings controls
**Added**: **RSCode** extension marketplace toggle and expanded Linux setup options (Ubuntu, Manjaro, Gentoo)
**Changed**: All built app package IDs migrated from `com.artcraft.*` to **`com.anything.*`**, with automatic **legacy conflict detection** (Migrate / Uninstall dialog), parallel scoped-storage media migration, and seamless launcher upgrades from legacy packages
**Changed**: **README.md** and launcher wording unified under **Android-Anything**, removing separate suite/origin splits
**Changed**: Website copy now focuses on native Android desktop apps and lists all 56 cataloged site apps with live GitHub Releases downloads from both `artcraft-android` and `kde-android`
**Changed**: Builder version bumped to `0.9.0`, stale upstream version pins removed so apps track latest stable releases automatically, and CI gained `arm` / `amd` / `both` target flags with `sccache` fallback retries
**Improved**: **RSCode** non-ASCII and Unicode input + virtual keyboard handling via the `SafActivity` IME bridge (`imeShow`/`imeHide`/`pollIme`), system fallback fonts for Arabic, Hebrew, Indic, and Southeast Asian scripts, and smoother resize redraws
**Improved**: **VectorCraft** drawing and canvas performance (zero-copy CMYK compose, `0.5x` drag preview, frame latency tuning, `vello_cpu` big.LITTLE thread cap, and stale GLES lock reset) while keeping full `opt-level=3`, ThinLTO, and `codegen-units=1` release builds
**Improved**: Broader Android runtime tuning, cache handling, and worker settings across the app suite
**Fixed**: Hold-to-right-click now fires as soon as the configured delay elapses without waiting for finger lift (wakes `ALooper` immediately)
**Fixed**: **BIMCraft** v1.0.0 build on Android (egui/eframe 0.38 with vendored `egui-winit` kept intact, desktop X11/Wayland/accesskit features disabled, `BimApp::logic` wired, and fast release profile to avoid ThinLTO OOM), **DiaCraft** v0.3.1 build on the Android egui 0.37 fork (compatibility shims for focus filters, numpad keys, preedit, and outside viewport APIs), **ProWave** Android build (POSIX shared-memory plugin sandbox disabled with in-process instrument host fallback), **RSCode** Termux `proot` pin updated to `5.1.107.107`, and **rustyteX** verified to bundle the static musl Tectonic 0.17.0 TeX engine (`librustytex_tectonic.so`) with no extra shared libraries needed
**Fixed**: Android **Back button** navigation behavior across apps (#308) and `x86_64` APK signing checks (#307)
**Fixed**: **RSCode** Termux document folder access (#315) via SAF mirroring and bidirectional sync, `RefCell` double-borrow on resize, `element_bounds` soft-input hit testing, `argv[0]` startup seeding, builtin `pnpm` symlinks on `v1.151.0.6`, viewport-origin shader offset / bottom inset alignment, and pinned Termux `proot` package (`5.1.107.107`)
**Fixed**: Duplicate **ProCraft** entry in the F-Droid repository (kept latest stable `0.0.9-beta`, excluded `procraft-pocket` alpha)
**Fixed**: **PhotoCraft** v0.25.0 build compatibility (`seen_view`, `toolbar_footer_layout`, `Topbar Buttons` settings page) and PSD export (#298)
**Fixed**: **FieldCraft** Android build (`egui-winit` JNI bridge, safe-area deps, `msaa_samples`), **AniCraft** generated `lib.rs` exports, and Rust 2024 `gen` identifier compatibility in `egui-winit`
**Fixed**: **Launcher** Compose crash in Settings/Credits, switch off-state contrast across light/dark/AMOLED themes, nav label centering, card selection animation jank, and uncolored 14dp gap above the **Install** button
**Fixed**: Removed unused publisher line from launcher app cards (kept in detail view), aligned RSCode and RustGIS orange accents, and kept RustGIS on local builds

---

## v0.8.25 — 2026-12-25

**Improved**: Virtual trackpad gestures across WordCraft, PhotoCraft, VectorCraft, DesignCraft, GridCraft, and DeckCraft:
- Normal 1-finger dragging now moves the cursor freely without forcing the primary button down
- 2-finger tap right-clicks, 3-finger tap middle-clicks, and 2-finger drag scrolls smoothly (`MouseWheel`)
- Stationary 1-finger hold (420 ms) or double-tap-and-drag activates drag/select mode (`Selecting` indicator)
- Brief on-pad click feedback (`Left click` / `Right click` / `Middle click`)
**Changed**: Builder `versionCode` now encodes `BUILDER_VERSION` (`0.8.25` → `132,5xx,xxx`) ahead of the upstream app semver, so ArtCraft Launcher cleanly offers updates for all 40 apps even when upstream’s version number did not change
**Changed**: ArtCraft Launcher updated to `0.15.9 (2000009)` — also displays the ArtCraft release tag (e.g. `(v0.8.25)`) beside app versions
**Fixed**: Touch-dragging videos on/onto the timeline in FilmCraft — `craft_touch_scroll` no longer steals or cancels active drag sessions (`drag::running`), touches on timeline clips/trims/transitions/playhead/markers/value lines (`shapes_at`), or sideways/diagonal drags inside collections (MediaBin)
**Fixed**: RSCode Android UI resize alignment:
- Always sync `WgpuRenderer` swapchain size whenever `ANativeWindow` dimensions change (both in `update_size()` and immediately in `draw()`)
- Guard against zero-sized transient windows during freeform resize
- Align GPUI and native WebView overlay density using Activity `DisplayMetrics.densityDpi`, eliminating override-density mismatches (e.g. `204 dpi` vs `240 dpi`)
- Apply WebView frame, clip, and render scale atomically in a single UI-thread call (`webviewSetFrameWithScale`)
- Poll safe/IME insets immediately on `InsetsChanged`, `WindowResized`, `ContentRectChanged`, and `ConfigChanged`
- Offset rounded-clip mask bounds by `viewport_origin` so rounded clips stay aligned when `safe_inset_top > 0`

---

## v0.8.2 — 2026-12-24

**Added**: Brand-new native **ArtCraft Launcher** (rebranded Droid-ify fork, GPL-3.0-or-later with upstream credit) featuring a clean editorial UI with navy/dark-blue accents, bundled icons, Official/Community tabs, and custom F-Droid repository support
**Changed**: **Split ABI APKs** replace universal APKs — apps now build as separate `arm64-v8a` and `x86_64` APKs via Gradle ABI splits (`universalApk false`) so downloads are roughly half the size; **RSCode** remains `arm64-v8a`-only (**80** release APK assets: 39 apps × 2 ABIs + RSCode `arm64-v8a` + ArtCraft Launcher; **41** workflow artifacts)
**Changed**: F-Droid repo generator groups both ABI assets under one app entry with per-ABI release records (`nativecode`, `apkName`, `hash`, `size`), and ArtCraft Launcher automatically downloads the APK matching the device’s detected ABI (`Android.platforms` / `primaryPlatform`)
**Changed**: Updated builder version number to `0.8.2` (previously `0.7.45`) in `lib/build-common.sh` and SolidCraft's `UpdateCheck.java`
**Fixed**: RSCode UI and WebView overlays now stay aligned and re-scale immediately on window resize or UI-scale changes

---

## v0.8.1 — 2026-12-24

**Added**: Virtual trackpad support expanded to PhotoCraft, VectorCraft, DesignCraft, GridCraft, and DeckCraft (joining WordCraft, #285)
**Changed**: The virtual trackpad (`TP` floating button) is now **off by default** across all six apps (WordCraft, PhotoCraft, VectorCraft, DesignCraft, GridCraft, and DeckCraft) and controlled by a persisted toggle inside each app's native Settings / Preferences dialog

---

## v0.8.0 — 2026-12-23

**Added**: **RSCode** on Android — VS Code rebuilt in Rust, with built-in Android shell backends, first-run Termux/proot setup and a Linux distro installer (Alpine, Arch, Debian, Fedora), Python support, settings search, WebView compatibility fixes, and improved keyboard, mouse, terminal and extension reliability
**Added**: Universal APKs for both `arm64-v8a` and `x86_64` devices (#272), plus a virtual trackpad in WordCraft (#285)
**Improved**: Major UI and rendering performance boost across the 16 official Storytold apps — desktop-grade release optimizations (`-O3`, ThinLTO, single codegen unit) and lower per-frame Android overhead make scrolling, typing and previews noticeably smoother. In testing on Snapdragon 695 (`SM_X216B`), PhotoCraft’s steady-state interface pass was about **3× faster** (`54–61 ms → ~17 ms`) with fewer slow-frame bursts and less background CPU use
**Improved**: Smoother touch and canvas interaction across the official apps — less idle work, faster menu/ribbon updates, lower CPU use while browsing or editing, and reduced battery drain
**Fixed**: Performance fixes across the official apps and Android shell:
- Skipped unnecessary AccessKit bookkeeping and replay journaling (~780+ entries/frame) while AccessKit is off on Android, with fallback support for older `craft-libs` pins
- Backported idle Ribbon transform-layer skipping (`craft-libs#4285`) so settled ribbons stay cached instead of rebuilding every frame
- Fixed drifted `craft-libs` anchors for `pass_state::hold`, lazy AccessKit activation, and Android `MotionMode::Off`, with build-time drift warnings so future updates don’t silently regress performance
- Eliminated per-container touch-event `Vec` clones and redundant state writes in `craft_touch_scroll`, and throttled stationary touch hold-to-right-click polling (`16 ms → 50 ms`)
- Removed VectorCraft’s periodic UI-thread recovery/`wait_all()` stall (full flush kept on focus loss and exit), deferred PhotoCraft/VectorCraft periodic saves while input is active (`2 s → 5 s`, up to `15 s`), and throttled staged-file pruning to every `2 s`
- Added a lock-free fast path in the mobile text-selection bar, dirty-checked topbar width caching, and kept `desired_maximum_frame_latency = Some(1)` across official adapters and generated shells
- Revived LightCraft’s Android memory detection patch, re-enabled FilmCraft `plane_pool` texture recycling, used adapter texture limits in generated shells, and switched SolidCraft IME to wake-driven updates without a 16 ms repaint poll
**Fixed**: GPU features in the 16 official Storytold apps — Vulkan is now preferred with an automatic OpenGL ES fallback if a driver fails; removed a driver extension that could hang Adreno devices; restored the desktop GPU setup for FilmCraft, TextureCraft and MaterialCraft (when supported upstream); large documents are no longer capped at 8192 px on the GPU canvas; and PhotoCraft keeps its full GPU feature set
**Fixed**: Release APK checks now verify all three Android signing schemes (v1, v2 and v3), so unsigned or partially signed builds are caught before shipping (#301)
**Fixed**: PDFCraft copy, cut and paste now work with the Android clipboard (#303)
**Fixed**: Opening shared files no longer leaves empty 0 B documents (#294)
**Fixed**: File pickers now work in PaperCraft and Ferrite (#290)
**Fixed**: WordCraft soft-keyboard paste (#286), FilmCraft and EffectCraft media browser access to shared storage (#284), NoteCraft picture picking and storage (#271), and font-picker sizing (#283, #275)
**Fixed**: Build compatibility with the latest RustGIS, DiagramCraft, DesignCraft and EffectCraft upstream updates

---

## v0.7.5 — 2026-12-12

**Changed**: Consolidated stack from #249 — WordCraft pickers/theme, Desktop-Mode/Exit, settings persistence, EffectCraft downloads, PhotoCraft build, launcher signing and IME latency
**Fixed**: Stop PhotoCraft's RAW sidecar from overwriting the original raw file (#262)

---

## v0.7.45 — 2026-12-07

**Fixed**: Backported scrollable context menu behavior for `craft::ui` apps (restored standard vertical scrollbars instead of hover-only scroll strips and enabled touch drag-to-scroll inside popup menus)
**Fixed**: Coiman IDE terminal failing with `coiman-*.pty.sh: No such file or directory` due to literal quotes in the generated `pty_script`/`fifo` path
**Fixed**: Sidebar and panel divider resizing on touchscreens by widening divider grab reach and removing half-bar edge clipping in `craft::ui`
**Fixed**: Long-press right-click on the canvas with brush/drawing tools in `craft::ui` apps (cancels the pending dab and opens the canvas context/brush menu)
**Fixed**: Restored Topbar Buttons settings under Preferences > Workspace in PhotoCraft v0.24+

---

## v0.7.4 — 2026-12-06

**Fixed**: PDFCraft settings not persisting across restarts, ignoring Android system light/dark mode, lagging when idle due to eager system-font loading, and missing Cyrillic UI fallback glyphs
**Fixed**: PDFCraft Search bar (and CADCraft command line) failing to reopen the Android soft keyboard when tapped after dismissing it
**Fixed**: GridCraft first Save after opening a file opening "Save As" instead of overwriting the opened file
**Fixed**: `ArtCraftIme.wake()` failing JNI native method lookup (`No implementation found`) across apps
**Fixed**: WordCraft updated to v0.20.1 (`craft::ui` + `rfd`) with responsive narrow-window Export/Backstage layout, hidden desktop-only file browser button, and DeX window `X` close-button save confirmation prompt
**Fixed**: DeckCraft not discovering Android system and user fonts
**Fixed**: EffectCraft Effects and Animation Presets not applying on touchscreens (tapping an already-selected row now applies it)
**Fixed**: Removed desktop window decorations (close, minimize, maximize/restore buttons and their reserved space) in PDFCraft and Ferrite

---

## v0.7.3 — 2026-12-03

**Added**: Interface scale selector (`File` > `Options` > `Interface size`) in GridCraft
**Fixed**: Right-click registering as left-click on Android 16 / One UI 8.0 across apps (GridCraft, PhotoCraft, WordCraft, etc.), and right-click / click-and-drag cell selection on Samsung DeX
**Fixed**: Mouse hover and button clicks (such as `Install` buttons) on ArtCraft Launcher
**Fixed**: PDFCraft UI being completely unresponsive on Android and Samsung DeX
**Fixed**: CADCraft mobile UI scaling and overly wide Options dialogs on small screens (also added a `50%` scale preset)
**Fixed**: PhotoCraft failing to open saved works or images and leaving `0 B` Quick Export / staged SAF files on Android 14+ (also applied the `0 B` SAF copy fallback across all apps)
**Fixed**: Coiman IDE Python Run console missing keyboard input and shifting output lines horizontally

---

## v0.7.2 — 2026-12-02

**Added**: More virtual buttons (`Undo/Redo/Cut/Copy/Paste/Find/Delete/Space`)
**Added**: Toggling all virtual buttons with active press highlights and compact icon mode
**Added**: Scrollable topbar to prevent overlap on smaller screens
**Added**: Optional fullscreen (immersive mode) toggle. Useful for tablets.
**Added**: Better font importing across creative apps (under the `File` menu)
**Added**: Rotating the canvas with your finger in graphics editing apps (enable under `Preferences` > `Enhanced Controls` > `Rotate view with trackpad`)
**Added**: In-app Termux file explorer in Coiman IDE to browse and open Termux folders/files directly without system picker prompts, along with automatic file sync, Git, terminal, language server, and OpenCode support
**Added**: Multi-file selection when picking files across apps
**Added**: Per-app categories and search result details in the Android launcher
**Added**: Kinetic scrolling for the Hand (pan) tool in PDFCraft
**Added**: Browse folder picker button for the Dictionaries folder in WordCraft
**Fixed**: Saving 0 B or corrupted files across apps when overwriting documents or committing staged exports
**Fixed**: SolidCraft crashing when loading designs due to Android thread-local key limits
**Fixed**: ArtCraft Launcher failing app updates with a signature mismatch error (automatically prompts clean replacement)
**Fixed**: VectorCraft missing icons (restored VectorCraft v0.24.1 UI)
**Fixed**: SolidCraft crashing when opening designs
**Fixed**: LightCraft showing a library lock popup on launch
**Fixed**: DesignCraft failing with a read-only library error when exporting or saving
**Fixed**: TraceDraw showing blank white squares on topbar buttons and overlapping floating canvas keys
**Fixed**: FilmCraft video export failures and mobile interface scaling
**Fixed**: Coiman IDE slow startup delay, Termux background error notifications, terminal window sizing on mobile, and overlapping virtual modifier keys
**Fixed**: Coiman pinch-to-zoom accidentally scaling the whole UI on Android (now restricted to the terminal panel)
**Fixed**: NoteCraft not opening `.one` / `.onetoc2` / `.onepkg` files
**Fixed**: Opening `.dwg` / `.dwt` files in CADCraft directly from Android file managers like Google Files
**Fixed**: Crashes on PowerVR GPUs
**Fixed**: Physical and on-screen keyboard input reliability, duplicate typed characters, and the virtual keyboard closing when switching languages (globe icon)
**Fixed**: File drag-and-drop between Android apps
**Fixed**: Overwriting existing files leaving leftover data at the end of saved documents
**Fixed**: FigCraft Layers panel touch drag-and-drop and Android system/user font scanning
**Fixed**: PDFCraft Bengali/Indic font fallbacks and Android print dialog options and progress handling
**Fixed**: WordCraft opening shared files, language pack fonts, AutoSave saving in place, and DOCX export
**Fixed**: PhotoCraft brush, settings, and canvas cursor persistence, startup stability, and popup/camera preview sizing
**Fixed**: VectorCraft two-finger rotation and pan, exporting 0B files, preserving brightness settings, and keeping dropdown menus in front of dialogs
**Fixed**: MaterialCraft two-finger pan in graph editors and stuck touch drag handling
**Fixed**: App installations failing due to unsigned APKs and improved UI scaling on phones and tablets
**Changed**: Updated apps and adapters to latest base

---

## v0.7.0 — 2026-11-21

> **Summary:**  
> This release officially opens the **ArtCraft Launcher to everyone**—allowing third-party open-source apps to be discovered, installed, and updated directly alongside the suite! We have also added **5 new community applications**, rolled out a comprehensive **documentation overhaul**, resolved **over 15 CVEs**, migrated user storage to **`Android/media`** for easy file access, and launched the unofficial **[Artcraft Android Discord](https://discord.gg/J8GhXx8tCD)**.

### 🚀 Major: ArtCraft Launcher Opened to Everyone
* **Open Community Distribution**: The launcher is now an open hub! Open-source creative desktop and Rust/egui apps can now be indexed right alongside the ArtCraft suite, complete with automatic updates, collapsible sections, and an adaptive mobile view (<680px).
* **Join the Artcraft Android Discord**: We invite everyone to join the unofficial **[Artcraft Android Discord](https://discord.gg/J8GhXx8tCD)**! Join for updates, community support, or to talk with us. Developers can request porting assistance, submit apps for launcher inclusion, and apply for their own project channels.

### Added
* **New Community Applications**: Added full support and launcher indexing for [PCBCraft](https://github.com/tangency-labs/pcbcraft), [FieldCraft](https://github.com/tangency-labs/fieldcraft), [PaperCraft](https://github.com/slyim/papercraft), [Ferrite](https://github.com/OlaProeis/Ferrite), and [PixelCraft](https://github.com/asad-albadi/PixelCraft).
* **Gestures**: 2-finger panning, pinch zoom, and canvas scrolling across all suite apps.
* **First-Launch Disclaimer**: Added a first-run community notice modal clarifying our independent, unofficial status.

### 📚 Documentation
* **Android Porting Guide (`docs/porting-guide.md`)**: Full blueprint for SAF, soft-keyboard IME, and input handling.
* **Ported Applications Directory (`docs/ported-apps.md`)**: Catalog of all 40 supported applications and repositories.
* **Expanded FAQ & Security (`README.md` & `SECURITY.md`)**: Detailed project FAQ, vulnerability disclosure process, and submission audit policy.

### 🛡️ Security
* **Vulnerability Fixes**: Resolved over 15 CVEs (including 7 high-risk vulnerabilities) across CI, SAF URI checks, Termux bridge shims, and MCP endpoints.

### ⚙️ Changed
* **User-Accessible Storage**: Migrated all storage, autosaves, and caches to `Android/media` so your files remain user-accessible in standard Android file managers.
* **Official RustGIS Release**: Replaced the custom launcher build with the official RustGIS Android release (`org.rustgis.mobile`).
* **TraceDraw Canvas Scale**: Now defaults to 85% scale on app start for better framing on mobile.

### 🐛 Fixed
* **Mouse Clicks**: Fixed right-click and middle-click release events not registering on Android.
* **Clipboard**: Fixed clipboard crashes and text/image pasting bugs.
* **Orientation Lock**: Apps now respect when auto-rotate is disabled in Android settings.

---

### Previous Unreleased Changes
- Added Android port targets and APK build support for:
  - **SolidCraft** (`tangency-labs/solidcraft`): Parametric 3D CAD application in pure Rust with support for `.sc`, `.solidcraft`, `.step`, `.stp`, `.stl`, `.3mf`, `.dxf`, and `.obj` formats.
  - **MaterialCraft** (`storytold/materialcraft`): Node-based procedural PBR material designer with support for `.mcraft`, `.materialcraft`, `.sbs`, and `.mcmat` formats.
  - **TextureCraft** (`storytold/texturecraft`): 3D texture painting application with support for `.tcraft`, `.texturecraft`, `.spp`, and 3D mesh formats (`.obj`, `.gltf`, `.glb`, `.fbx`).
- Added an Android build target for **Coiman IDE** (`ManuelCoimbra/coiman-ide`), a desktop
  eframe/egui IDE, together with the custom adapter in `adapters/coimanide/`:
  - The adapter turns the binary crate into a library (`crates/coiman-ide/src/lib.rs` with the
    same modules and core re-exports as `main.rs`, plus `open_file`/`open_folder`), switches
    eframe to wgpu and the native Activity, compiles the desktop pty out on Android, replaces
    the `trash` crate (which has no Android platform) with a stub that deletes permanently, and
    points the egui stack at the builder's egui fork (the Android clipboard, IME and touch
    handling every other app uses). All of it happens at build time in `prepare.sh`; the upstream
    checkout is never edited.
  - **A Termux bridge**: Coiman's Git panel, its Run button, its tests and its terminal run
    programs that only exist inside Termux, and Android gives an app no way to run another app's
    binaries. `quiet_command` (every tool Coiman runs) and `which` (its "is this installed?"
    probe) are routed to a small native shim (`shim/termux_shim.c`, bundled twice as
    `libcoiman_termux_shim.so` and `libcoiman_termux_shell.so`), the shim writes a request, and
    the Activity's `TermuxBroker` forwards it to Termux's official `RUN_COMMAND` service
    (`com.termux/com.termux.app.RunCommandService`). The shim relays stdin, stdout, stderr and
    the exit code, so the caller sees an ordinary child process.
  - Everything the two apps exchange lives in `/sdcard/Documents/CoimanTermux`: Termux cannot
    read an app's own external files directory, so shared storage is the only place both can
    write. Shared storage has no named pipes (`mkfifo` is refused there), so the stdin bridge is
    a regular file that the script feeds into a FIFO it creates inside Termux's own temporary
    directory.
  - The app asks for Termux's `RUN_COMMAND` permission at runtime (Termux declares it as a
    runtime permission), declares `<queries><package android:name="com.termux"/></queries>` so
    Android 11+ can resolve the service, and asks the user to install Termux with a dialog like
    the builder's update window (**Download** opens its F-Droid page, **Ignore once** and
    **Always ignore**).
  - The 23 VS Code themes the builder's user has (without Breeze Dark and Breeze Light) are
    bundled with the app: Coiman can read VS Code color themes already, so they are packed as
    assets, unpacked by the Activity and copied into Coiman's config folder, where its theme
    picker lists them.
  - Registered in `lib/build-common.sh` (title, repository, SAF launcher, the usage list) and
    documented in `adapters/README.md`.
  - A **keyboard button in the bottom bar** for Coiman IDE: at the right end of the status bar,
    a keyboard icon followed by the mode the app is in. Tapping it opens a menu with the three
    modes — **On** (the keyboard stays up and comes back when it is dismissed), **Off** (the app
    never opens the keyboard by itself) and **Auto** (the keyboard follows the text: it opens
    for the editor, the terminal and the real text fields, and goes away when none of them is
    focused) — plus "Show now" and "Hide now". The mode is kept in Coiman's own settings folder,
    so it survives a restart. The button replaces the back-button toggle, which handed the back
    button back to the app.
- Added file associations and intent filters for source code and configuration documents
  (Rust, Python, C/C++, Java, Go, shell, TOML, YAML, HTML, CSS, SQL, …) for Coiman IDE in
  `lib/file_associations.py`.
- Added `<queries>` support to the manifest generator in `lib/android_project.py`, so an app can
  declare the packages it talks to (Termux's `RUN_COMMAND` service for Coiman IDE). Apps without
  the metadata are unaffected: their manifests are unchanged.
- Added file associations and intent filters for 3D CAD, model, and procedural texture formats in `lib/file_associations.py`.
- Added `solidcraft`, `materialcraft`, and `texturecraft` to GitHub Actions CI build matrix (`.github/workflows/build.yml`).
- Added `coimanide` to the GitHub Actions CI build matrix (`.github/workflows/build.yml`): Coiman
  IDE is built by CI like every other target.
- Registered build targets and SAF launcher recipes in `lib/build-common.sh`.

### Fixed
- **Three Android builds that CI could not build** — each was a change in the upstream project
  the builder follows, and each is now taken from upstream at build time instead of being frozen
  in the adapter:
  - **PhotoCraft**: the adapter shipped a frozen copy of upstream's `control_server.rs`, and
    upstream v0.23 replaced `security::authentication_reply` with the `ServerHandshake` state
    machine, so the build stopped with `error[E0432]: unresolved import
    photocraft_automation::security::authentication_reply`. The file is now taken from the
    upstream checkout on every build; only the desktop's `eprintln!` becomes the Android logger
    and the test module (which needs the desktop's test dependencies) is dropped.
  - **ProWave**: upstream's `main` gave `prowave-app` the default features `x11` and
    `accessibility`, and `accessibility` pulls `eframe/accesskit`, which eframe refuses with the
    `android-native-activity` backend the Android build uses ("`accesskit` feature is only
    available with `android-game-activity`"). The Android launcher now asks for the crate without
    its default features. Upstream also added fields to its `App` struct (`shot`, `shot_exit`),
    which broke the adapter's hand-written constructor ("missing fields `shot` and `shot_exit` in
    initializer of `App`"); the constructor is now built from upstream's own `App { ... }` literal,
    so a new field no longer breaks the Android build.
  - **CapsuleCraft**: `prepare.sh` writes the root workspace manifest (upstream ships none), and
    it left out `exclude = ["vendor"]`. The vendored egui fork is a nested workspace of its own,
    so cargo took its crates as members of the outer one, and the fork's `egui-winit` then
    inherited a `rust-version` the outer manifest does not define ("error inheriting
    `rust-version` from workspace root manifest's `workspace.package.rust-version`"). The
    manifest now excludes the vendored fork and declares the `rust-version` the fork asks for.
    A pristine checkout also needs the fork's `android_activity` and `ime` modules, which the
    adapter now writes and declares itself, and every egui crate now resolves to the vendored
    fork instead of compiling two different `egui` crates (eframe from the git fork, egui-winit
    from the path copy), which failed with mismatched `egui::Context` types.
- **Coiman IDE on Android** — the first Android build of Coiman had a handful of platform
  problems, all fixed in the adapter and in build-time patches of the upstream sources:
  - A tap in the editor did nothing: on Android a tap is a press *and* a release in the same
    frame, and egui clears "the button is down on this widget" on the release, so the editor's
    "the cursor goes where the pointer went down" test was never true. The editor now also
    accepts `clicked()`, which survives the same-frame release.
  - The soft keyboard could not follow Coiman's text. The editor and the terminal draw their own
    text, so neither is a `TextEdit`; both now publish an IME output while they have focus, so
    the keyboard opens and closes with them, and a tap in either asks for it back after it was
    dismissed. The **keyboard button in the bottom bar** chooses the policy: **Auto** follows
    the text, **On** keeps the keyboard up, **Off** never opens it. The search popups (real text
    fields) work the same way, and a popup still closes on the back button.
  - The keyboard covered the terminal: Android 15 and later keep the window edge to edge and do
    not resize it for the keyboard. The Activity caches the keyboard's inset on the UI thread
    and wakes the shell when it changes; the shell shortens egui's screen by it, so the whole
    layout — the editor above, the terminal panel at the bottom — moves above the keyboard.
  - The Cut/Copy/Paste/Delete bar never appeared, and appeared at the top of the screen. The
    editor and the terminal publish their selection now (into egui's own `TextEditState`, which
    is what the bar looks for, and into `coiman_core::selection`, which is where the bar goes).
  - Coiman's command palette closed itself the instant it opened: it closes on a press outside
    its own area, and the press that opened it (a tap on "Rename…" in a menu) is outside that
    area. The palette now ignores the press that opened it, so renaming and the new-file field
    work with a tap.
  - The Enter key acted twice in the terminal: Android's IME bridge sends Enter as a key event
    *and* as `Text("\n")`, and the terminal wrote both.
  - The title bar kept an empty strip at the right where the desktop caption buttons (minimize,
    maximize, close) would be; that space goes back to the bar.
  - Every Termux shell started with `setlocale: LC_ALL: cannot change locale (en-GB)`: the shim
    forwarded the app's locale, which Termux does not have. The locale is not forwarded any more.
  - A project folder in shared storage belongs to the editor app, not to Termux, so git refused
    to work in it ("dubious ownership"). The shim now runs git with `safe.directory=*`.
- **Physical keyboard shortcuts (SolidCraft `D` dimension tool, CADCraft tools, WordCraft shortcuts)** — `ArtCraftInputView` previously held window focus 100% of the time with `onCheckIsTextEditor() = true`, causing Android's IME to intercept physical keys as text commits (`egui::Event::Text`) instead of raw key presses (`egui::Event::Key`), breaking tool shortcuts. `ArtCraftInputView` is now `View.GONE` and non-focusable by default; it is only displayed and focused when egui explicitly requests soft-keyboard input (`imeShow()`). When hidden (`imeHide()`), window focus returns to the native content view so hardware keyboard events flow directly to `AInputQueue`.
- **Physical keyboard Backspace with text selection (WordCraft text deletion without Shift)** — `InputConnection.sendKeyEvent` previously swallowed all `KEYCODE_DEL` events and converted them to `\b` without waking the native event loop, leaving the looper asleep until another key (such as Shift) was pressed. Added `isFromSoftKeyboard(KeyEvent)` to let hardware keyboard events pass unmodified to the native input queue, and added `wakeNativeLoop()` to wake `ALooper` immediately whenever soft-keyboard commits, deletes, or enters arrive.
- **Gboard, SwiftKey, and Samsung Keyboard typing compatibility and word duplication fix** — Replaced the dummy `BaseInputConnection` with a full-edit connection backed by `ObservableEditable` (`SpannableStringBuilder`). This allows keyboards to read `getTextBeforeCursor` for suggestions, autocorrect, and swipe typing, while accurately calculating deletion and insertion diffs, completely eliminating the word duplication bug caused by `finishComposingText()` on Samsung Keyboard and SwiftKey.
- **Physical modifier tracking on Android (`Shift`, `Ctrl`, `Alt`, `Super`)** — `winit`'s Android backend now inspects `meta_state()` on both `KeyEvent` and `MotionEvent`, emitting `WindowEvent::ModifiersChanged` whenever modifier state changes. `egui-winit` and `egui-winit-0.36` now also propagate active modifiers into polled IME Backspace and Enter events.
- **GENERATOR_VERSION bumped to 71** — Forces automatic regeneration of all launcher activities and manifests to incorporate the improved IME input view and focus lifecycle.
- **PdfCraft OCR models packaging & runtime extraction** — Pre-trained OCR models (`text-detection.onnx` and `text-recognition.onnx`) are automatically downloaded and packaged into APK assets at build time. On Android, `SafActivity` and `install_persist_env` extract the models to app storage and point `PDFCRAFT_MODELS` at them, enabling Scan & OCR text recognition on device.
- **SubCraft Java build fix** — Fixed missing `import android.content.Context;` in `SubCraftActivity.java`.
- **Non-English soft-keyboard typing (Arabic, CJK, Cyrillic, emoji, accented text)** — On NativeActivity, `NativeContentView` did not implement an editable `InputConnection` or declare `onCheckIsTextEditor() = true`, causing keyboards to treat the window as `InputType.TYPE_NULL` and drop all non-ASCII character input. Added `ArtCraftInputView` with `InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS` and a dedicated `InputConnection` across all activities (`SafActivity.java`, `PhotoCraftActivity.java`, `SubCraftActivity.java`, `VectorCraftActivity.java`). Committed text is delivered over JNI into `egui-winit` and `egui-winit-0.36` (`take_egui_input`) as `egui::Event::Text`.
- **Soft-keyboard Backspace and Enter in canvas tools (Type Tool) and editors** — `Activity.dispatchKeyEvent` on NativeActivity was swallowed by Java and never reached the native `AInputQueue`. The `InputConnection` now intercepts `deleteSurroundingText`, `sendKeyEvent` (`KEYCODE_DEL` / `KEYCODE_ENTER`), and `performEditorAction`, queuing delete/enter actions that `egui-winit` dispatches directly as `egui::Event::Key { key: Backspace / Enter }`.
- **Soft-keyboard show/hide targeting** — `android-activity` hardcoded `DecorView` when calling `InputMethodManager.showSoftInput`, which caused Android to reject keyboard display requests because `DecorView` was not the served editor view. `android-activity` now calls the Activity's `imeShow()` / `imeHide()` methods to properly target the served input view.
- **GENERATOR_VERSION bumped to 70** — Forces regeneration of all launcher activities and manifests to include the IME input view and bridges.
- **SubCraft launch crash on low-memory devices** — The viewport's first-frame placeholder rect (10,000×10,000 points) was passed to the render target without clamping, requesting a texture that exceeded `max_texture_dimension_2d` and 2.4 GB of VRAM, triggering the Android OOM killer. Patched `lib/subcraft.sh` to apply the viewport clamp at the new `physical_size` call site, capped `RenderTarget::new` to 4096 px, and added a safe fallback in `ensure_screen_rect` (adapters/subcraft) when the native window is not yet available.
- **SubCraft viewport size clamping skipped by pattern mismatch** — Upstream changed the viewport sizing from manual rounding to `physical_size()`, so the builder's patch no longer matched. `lib/subcraft.sh` now matches both the old and new signatures.

### Changed
- All 32 build targets were rebuilt one after the other in alphabetical order (`anicraft` …
  `wordcraft`, Coiman IDE included) and all of them build; the new Coiman IDE adapter and the
  shared `<queries>` support are the only changes to the builder's own files.

## v39 — 2026-11-03

### Fixed
- WordCraft crashed on launch. Its generated launcher was stale: the Java Activity still
  extended `GameActivity` while the native library was built for `NativeActivity`, so the
  process died before the first frame. `GENERATOR_VERSION` is now `67`, which forces every
  app's generated launcher (including WordCraft's) to regenerate. WordCraft now starts and
  runs with `WordCraftActivity extends NativeActivity`.

- Startup light/dark mode is back to following the Android system setting. The generated
  launcher again reads `Configuration.uiMode` and calls `egui_ctx.set_theme(...)`, matching
  the v38 baseline. The v39 experiment that removed this override (leaving the theme at the
  app default) has been reverted.

- PDFCraft's menu icons are back. The regression came from the v39 builder changes; the
  v38 baseline is restored, and PDFCraft's tracked vendored crates are left untouched.

- Soft-keyboard typing is retained from the v39 work on top of the v38 baseline: winit's
  Android backend translates `InputEvent::TextEvent` / `TextAction` into
  `WindowEvent::Ime::Preedit` / `Commit` for egui-winit, `set_ime_purpose` maps egui's
  `ImePurpose` to Android `InputType`/`TextInputAction`, and `set_ime_allowed` uses
  `SHOW_IMPLICIT` / `HIDE_NOT_ALWAYS` so the keyboard shows and hides reliably.

- Local release builds no longer crash AAPT2: `lib/android_project.py` keeps Gradle's JVM at
  `-Xmx4g` (CI continues to use its own value).

### Changed
- Restored the last CI-green baseline (v38) for the builder: `lib/build-common.sh`,
  `lib/scrolling.sh`, `lib/ime.sh`, the PhotoCraft/SubCraft/VectorCraft adapters, the
  vendored `arboard`/`egui_dock`/`egui-winit` crates, and the GitHub Actions workflow. Only
  the IME additions above remain on top of it.
- GENERATOR_VERSION: `66` → `67` (regenerates all launchers, notably WordCraft).
- Removed 15 unused Python helpers from `lib/` that no build path referenced
  (`apply_patches.py`, `fix_services.py`, the `patch_*` scripts, `repair_services.py`,
  `safe_patcher*.py`, `patcher_*.py`). Only `android_project.py`, `app_icons.py`,
  `file_associations.py`, and `subcraft.sh` remain.
- All 14 apps rebuilt in release mode: CADCraft, DeckCraft, DesignCraft, EffectCraft,
  FigCraft, FilmCraft, GridCraft, LightCraft, PDFCraft, PhotoCraft, SoundCraft, SubCraft,
  VectorCraft, WordCraft.

## v38 — 2026-11-02

### Fixed
- The soft keyboard could not type into any app. The root cause: all builder apps used
  `GameActivity` (`android-game-activity`), which does not integrate with Android's system
  input method framework. Manual IME polling (`set_ime_editor_info`,
  `set_text_input_state`, `text_input_state().text` diff → egui events) was a fragile
  workaround that never worked reliably — input was laggy or broken.

- All builder apps switched to `NativeActivity` (`android-native-activity`), matching the
  reference implementation at `Nandaje/wordcraft-android`. NativeActivity integrates natively
  with Android's input method framework: egui's `TextEdit` widgets request keyboard input
  automatically, the soft keyboard appears instantly when a field is tapped, and typed
  characters arrive as `egui::Event::Text` through winit's standard event loop — no polling,
  no 16 ms repaint timer, no Java `EditText`, no custom `InputConnection`, no IME bridge.

- Removed all manual IME polling code from generated launchers:
  - Deleted `ime_diff`, `ime_events`, `poll_ime` functions
  - Deleted `ime_text`, `ime_stale`, `editing` shell state fields
  - Removed `set_ime_editor_info`, `set_text_input_state`, `show_soft_input`,
    `hide_soft_input` calls
  - Removed the 16 ms repaint timer while editing

- Removed `templates/android/ime_bridge.rs` entirely. `lib/ime.sh` keeps only WordCraft's
  source-level Backspace-at-the-start-of-a-paragraph fix.

- Vendored winit patched to drop `MotionEvent::classification()` calls that only exist with
  `game-activity` (touchpad gesture detection is now a no-op on NativeActivity).

- Vendored eframe patched to allow `accesskit` feature with `android-native-activity`
  (removed the `compile_error!` that blocked it).

- eframe feature changed from `android-game-activity` to `android-native-activity` in all
  generated launchers and all adapters (PhotoCraft, SubCraft, VectorCraft).

- Kotlin Activity class changed from `GameActivity` to `NativeActivity` in
  `templates/android/SafActivity.java` and all adapter Java files.

- `GENERATOR_VERSION` bumped to `65`, which regenerates every launcher.

- All 14 apps rebuilt in release mode and verified: CADCraft, DeckCraft, DesignCraft,
  EffectCraft, FigCraft, FilmCraft, GridCraft, LightCraft, PDFCraft, PhotoCraft,
  SoundCraft, SubCraft, VectorCraft, WordCraft. Every APK ships with NativeActivity and
  relies on Android's native soft-keyboard input — egui `TextEdit` widgets just work.

### Changed
- GENERATOR_VERSION: `63` → `65`
- eframe: `android-game-activity` → `android-native-activity`
- android-activity: `game-activity` → `native-activity`
- Activity class: `GameActivity` → `NativeActivity`
  editor-info set on focus, and 16 ms repaint while editing.

## v37 — 2026-10-20

### Fixed
- Two-way Storage Access Framework (SAF) auto-sync and document autosave across all 14 apps. Files
  opened via system file pickers or incoming intents (`ACTION_VIEW`/`ACTION_SEND`) are now tracked by
  path in `SaveMirror`. The periodic 2-second background tick and focus-lost (`WindowFocused(false)`) /
  exit handlers automatically flush dirty documents with paths to disk, and `SaveMirror.sync()`
  immediately streams changes back to the original SAF document URI via Android's `ContentResolver`.
- Resolved CI build failures across `vectorcraft` (`&Value` parameter type mismatch), `designcraft`,
  `gridcraft`, `deckcraft`, `effectcraft`, `filmcraft`, and `figcraft` caused by conflicting session fields.
- Restored PhotoCraft crash-recovery and periodic autosave on Android by wiring `RecoveryStore` services
  (`autosave`, `autosave_results`, `flush_autosaves`, `discard_autosave`, `recover`, and `adopt_autosave`)
  into the shell adapter, honoring the autosave interval and "Recover on launch" preferences in File Handling.
- Optimized SAF document staging using `ParcelFileDescriptor` with NIO zero-copy channel transfer
  and enabled PhotoCraft background worker jobs (`app.background_jobs = true`), drastically reducing
  file load latency on large image files such as 20MB PSDs.
- Typing on the soft keyboard lagged by up to half a second — a backspace above all: the letter
  stayed until the next scheduled frame. The keyboard's events are queued by the Activity and
  drained by the shell once per frame, but the shell's loop sleeps in `ALooper_pollOnce` while
  nothing touches the screen, and a queued event is not an input event: the loop woke only when
  egui's cursor blink came round (half a second) or the user touched the screen. Every queued
  keyboard event now wakes the loop the way an input event does — through `GameActivity.onKeyDown`,
  whose native glue calls `ALooper_wake` — with a `KEYCODE_UNKNOWN` event that winit reads as
  `Key::Unidentified` and no widget acts on. The character goes in the frame the key went down.
- A machine with no Android SDK could not build at all: the builder looked for one in
  `ANDROID_HOME` (or `~/Android/Sdk`) and stopped with "Android SDK platform directory not
  found". The builder now keeps its own SDK in `android-sdk/` beside the other build state and
  fetches it when the machine has none — the command-line tools (which carry `sdkmanager`), the
  compile platform and the build tools. An SDK that is already on the machine is used where it
  lies, and an NDK that is already installed is never fetched twice: it is a gigabyte unpacked,
  and the NDK is not tied to an SDK root.
- The first launch on a phone-class screen did not raise the interface to 150% in most apps, only in
  PhotoCraft. The launcher asks the Activity whether the device is a phone-class screen
  (`smallestScreenWidthDp < 600`, Android's own `sw600dp` boundary) over JNI, and the shared
  Activity had no such method: the call failed, the launcher took the answer for "unknown", and the
  scale was left alone. The method is in the shared Activity now, and FigCraft and CadCraft — which
  do have an interface scale, but had no entry in the builder's list of apps that raise it — are in
  it too. LightCraft has no interface scale at all and is left alone.
- A hardware trackpad's two-finger scroll did nothing at all. The backend told a mouse, a touchpad
  and a trackball apart by matching the device's whole source against one constant, but Android
  describes a device by a *bitmask*: a touchpad is `SOURCE_MOUSE | SOURCE_TOUCHPAD` (0x0010200a),
  which matches no constant, so the touchpad was taken for a finger on the glass and its scroll
  dragged the document around instead of scrolling it. The source is now read bit by bit (with the
  tool as the second hint, as Android's own documentation prescribes: a touchpad's events normally
  report only `SOURCE_MOUSE`, and `TOOL_TYPE_FINGER` is what tells it apart from a mouse). The
  touchpad's gesture is also read from the right place: Android reports it as a classified motion
  event whose pointer walks across the screen as the gesture goes on, and the distance it walked is
  the scroll — the same pixels, in the same direction, as a two-finger drag on the glass. A
  two-finger pinch is reported as a zoom, the way a browser reports it. The classification is a
  separate, tested function (`vendor/winit/src/platform_impl/android/device_kind.rs`, with a host
  test in `tests/android_device_kind.rs`).
- The soft keyboard rose over the document while it was being scrolled or drawn on. Android shows
  the keyboard whenever the focused text field asks for it, and the canvas — holding the caret —
  asked on every frame, so a two-finger scroll or a pen stroke raised it over the very page the
  user was working on. A scroll, a pan or a drawing gesture now surrenders the keyboard for the
  frame and asks the shell to put it away; the shell reads that request after the frame ran and
  calls the Activity's `imeHide`. A drag that belongs to a gesture no longer takes focus either,
  and on Android the canvas takes focus only from an explicit tap, so nothing raises the keyboard
  before the user touches the page. WordCraft only (see `lib/scrolling.sh`, `lib/ime.sh` and the
  launcher template in `lib/build-common.sh`).
- Backspace on the soft keyboard sometimes erased two characters. Some input methods report one
  press twice — through `deleteSurroundingText` and through a synthesised `sendKeyEvent` — and the
  second report, forwarded to the host view, reached winit as another real Backspace. The two
  reports of one press are now recognised as a pair (different methods, microseconds apart) and
  the second is dropped, while a quick double-tap — two presses of the same method — still erases
  twice; the synthesised key pair is consumed at the host view so it never reaches the native
  queue.
- A desktop window (Samsung DeX and the other freeform modes) cut the top off the interface. A
  desktop window carries a title bar of its own, which the system draws over the top of the window,
  and its inset is a *consuming* one: the system hands it to the app instead of applying it to the
  content, so edge to edge the app's interface was drawn under that title bar and the first row of
  it was hidden behind it. The content view is now padded by the title bar's height, which moves
  the native surface (and the interface on it) below it.
- A black bar along the top of a desktop window, which stayed there after the window was dragged
  back to normal. The padding that keeps the interface below the title bar above was read once —
  when the window took focus — and cached, but the platform reports that inset unreliably while a
  window is being resized: it hardcodes the height to the full frame during a drag
  (`InsetsSource.calculateInsets`) and only serves the caption source to *floating* windows
  (`InsetsPolicy`), so a window that had been floating kept being handed the old height after it
  was returned to fullscreen. The cached padding therefore stuck, and the strip it reserved showed
  the theme's black window background. The padding is driven by the window's own inset *dispatches*
  now, so it is recomputed in both directions, and the reserved strip is painted in the app's own
  theme colour, so even the one frame the system takes to settle is invisible.
- The two-finger pan scrolled the document the wrong way round. The content follows the fingers, but
  the backend reported the movement of the two fingers' midpoint with the opposite sign, so a slide
  up moved the document down.
- A mouse's wheel and a trackpad's scroll were told apart by the size of the amount instead of by
  the device. Android normalises a mouse's wheel to ±1 per notch and reports it on the scroll axes;
  a touchpad reports the same axes continuously, and only the device says which it is (the
  touchpad's own source, or a mouse whose tool is a finger). The size-based guess made a trackpad's
  scroll change speed the moment its amount grew past the threshold, and sent a mouse's notches
  down the smooth path now and then, where they fed the momentum and the page coasted on after the
  wheel had stopped — a scroll that felt like it happened twice. A mouse's notches are line deltas
  (one notch, one step, no coast) and a trackpad's are pixel deltas (smooth, and they coast).
- Save As and Export in WordCraft aborted the app the moment the system picker appeared. The
  picker was run on the frame thread, and that thread *is* the event-loop pump: while it was
  parked the app never received Android's `Suspended` lifecycle event, so the renderer never tore
  down its wgpu/Vulkan surface. On resume Android hands the app a new `ANativeWindow`, and creating
  a surface for a window that still had a live `VkSurfaceKHR` aborts the process with
  `AndroidSurface failed: ERROR_NATIVE_WINDOW_IN_USE_KHR` (confirmed in logcat; it killed the app
  on every save and export). WordCraft has an asynchronous dialog API for exactly this
  (`Services::file_dialog`, `#94`/`#511`), so the launcher now shows every dialog — Open,
  Insert/Change Picture, Add Font, recipients, Save As, Export, Print-to-PDF — through it on a
  worker thread while the frame loop keeps pumping; the app picks the answer up on a later frame.
  A new `saf::Bridge::pick_blocking_worker` waits on the worker without the frame-thread
  `NonblockingCallbacks` (the frame thread is alive now, so the glue's lifecycle callbacks complete
  on their own and input stays with winit's own iterator).
- WordCraft's Export opened the save dialog **twice**, and the first destination stayed a 0-byte
  file. The launcher set `Services::download`, the *browser's* save mechanism: with it set,
  `file.saveAs`/`file.exportPdf`/`file.exportPng` ignore the picked path and ask a second dialog
  for the bytes, while the first picker had already been opened for a path. Android saves like the
  desktop — the engine writes the picked path and `SaveMirror` commits that staged file to the
  chosen SAF document — so `download` (and `open_async`, which competed for the same answer queue)
  are no longer set, leaving exactly one dialog per action.
- A file handed to a **running** app was not opened until the user touched the screen. The system
  hands an opened file to the app as an intent; the Activity stages it and queues its private
  path, and the Rust shell drains that queue from `eframe::App::logic` — but egui runs a frame
  only when something asks it to, so an app sitting untouched never ran the frame that would
  have opened the file. The file appeared in the app's Recent list only after the next touch
  (the intent's own copy is queued, not lost), and the editor stayed on the previous document.
  The launcher now watches for it: a background thread asks the Activity how many files are
  waiting — a new `intentPending()` that counts the queue without taking anything off it — and
  asks egui for a repaint when there is one, so the file opens on its own. The file itself is
  still opened on the frame thread, in the same place as before. The watcher stops when the app
  shuts down, before Android releases the Activity's Java object, so it can never call into a
  dead Activity.
- Drag and drop now works in the PhotoCraft and VectorCraft adapters as well. The two custom
  adapters carry their own Activity, so the drop support that the generated launchers got (a
  window-wide `OnDragListener`, the staged copy, the persistable read/write grant) was missing
  there: a file dragged onto those apps was ignored. Both adapters now have the same drop path,
  and a dropped file lands in the same queue as a shared one, so it opens the same way.
- The drop listener now takes the drag's *enter* as well as its drop. The framework keeps a
  drag with the view that accepted the enter and hands the drop to that same view, so
  declining the enter swallowed the drop before it arrived — the file was never staged. The
  listener also asks for a persistable **write** grant first and falls back to a read grant:
  a dropped document is saved back to the place it came from, and the staged copy remembers
  the source URI, so a source that offered write access should get it.
- The PhotoCraft and VectorCraft adapters could not read the device's storage at all. Every other
  app declares `READ`/`WRITE_EXTERNAL_STORAGE` and "All files access" and asks for it once on the
  first launch; the two custom adapters declared none of it and never asked, so anything outside
  the app's own directories — the shared storage the file browsers work in, and the font folders
  the shell links — was unreadable there. They now carry the same permissions and the same
  one-time ask.
- On an app installed before this version, no font at all could be linked into the folders the
  apps' scanners read. That build linked each of those folders as a whole (`.fonts` →
  `/system/fonts`), and the leftover still reads as an existing folder, so it was kept — while
  every link made *inside* it failed silently with `EROFS`, its entries living on the read-only
  system partition, and no user font could ever show up there. The leftover is now recognised and
  replaced with the real folder of links on the first start. (The folder configuration the
  fontconfig readers get is rewritten on every start for the same reason: the list of folders
  grows — the user's own was added with this version — and a stale file would hide it from them.)
- The soft keyboard never came back after the back key had dismissed it. Android takes the back
  key as "hide the keyboard" and tells the app nothing, so the app kept believing the keyboard was
  up, and the next edit — a tap in the text, a caret moved by key — went unseen by the keyboard,
  which stayed down until the app was restarted. The Activity now watches the keyboard's own
  window insets and knows when it was dismissed; the shell reports every edit it sees, and the
  keyboard returns with it. The back key still hides the keyboard, and it stays hidden until the
  document is worked on again.
- The build could stop without saying why. A command that failed on its own — rather than one the
  script handled with `|| true`, an `if` or a `case` — ended the run with nothing but the last
  progress line in the log. The failing line is now named, so the log always says what went wrong.
- A build whose source checkout was incomplete failed with a message that pointed at the wrong
  thing. `git clone` can be interrupted — a killed build, or a full disk — after it has written
  the commit and the origin but before it has written the whole tree; Git then reports a perfectly
  normal origin and commit while most of the crates are missing from disk. The builder reused that
  checkout as if it were sound, and the run ended with "this app needs an app-specific adapter
  under adapters/<app>/", which is not what had happened. The checkout is now verified before it is
  reused, an incomplete one is named as such and re-cloned, and the clone itself goes into a
  scratch directory that is only moved into place once the tree has been checked — so an
  interrupted clone can never become the checkout a later build reuses. A clone that runs out of
  disk is now reported as such before it starts, and the space it needs is freed by name.

### Added
- The fonts in the user's own `Fonts` folder, treated like the device's own. `/storage/emulated/0/Fonts`
  (and `/sdcard/Fonts`, and a subfolder of either) is already where a user can drop faces; its files
  are now linked next to the system faces in the folder the apps' font scanners read and listed in
  the font configuration, so WordCraft, GridCraft, DeckCraft, DesignCraft, VectorCraft, PdfCraft,
  FigCraft, PhotoCraft and EffectCraft find them the way they find an installed one. The scanner
  folders are one real folder holding a link per file, with the other names
  (`$HOME/.local/share/fonts`, `$XDG_DATA_HOME/fonts`) linked *to* it: only a per-file folder can
  carry the device's faces and the user's together, and every name resolving to one folder is what
  keeps a scanner that reads two of them from listing every family twice. The links are kept
  current while the app runs — the folder is looked at every couple of seconds and re-linked only
  when something changed — so a font added later, or the "all files access" being granted after the
  app started (which is how the ask plays out: the launcher opens the settings screen, and the user
  answers while the app is already running), takes effect without relaunching. The shell logs what
  it found (`Android: user fonts: N file(s) …`), and says so in plain words when the folder cannot
  be read, since that is the one reason a font dropped there does not show up.

### Changed
- The interface size a phone-class screen gets on its first launch is now 85% for the canvas apps
  (GridCraft, DeckCraft, DesignCraft and FigCraft) and 75% for VectorCraft, instead of 150% for
  every app: those apps draw their work on a canvas, and a larger interface on a phone takes the
  room the drawing needs. The document apps (WordCraft, PdfCraft, CadCraft, SoundCraft,
  EffectCraft and FilmCraft) keep 150%, which is what a ribbon and a menu want.
- The apps ask for "All files access" again on every launch until it is granted. The ask used to
  happen once, and a dismissal was remembered as an answer that lasted, so an app installed before
  the ask existed never asked at all and could not read the device's storage. The permission is
  what the apps need for the shared storage (the font folders the shell links, the files they open
  and save), so the ask is repeated while it is missing and stops for good once it is granted.
- WordCraft, GridCraft and DeckCraft now start on their own homepage instead of an empty document.
  WordCraft shows Word's File › Home start screen (Blank document, the templates and Recent) and
  previously opened "The Open Studio Handbook", the sample document, which looked like it had
  loaded someone else's file; GridCraft and DeckCraft open the File tab's Backstage Home the way
  their desktop apps do. The generated launcher reaches each app's own public entry point right
  after the settings load — `WordApp::start_screen()` for WordCraft (its launch-with-no-document
  path, `#766`/`#1129`) and `open_backstage(Page::Home)` for the other two — so nothing the loader
  applied can overwrite it. In WordCraft, Esc or the back arrow then leaves an empty window and a
  document is opened only when the user picks Blank document, a template, or a file.

### Added
- Rust logging is installed on Android. The launchers (and the PhotoCraft/VectorCraft adapters)
  never called `android_logger::init_once`, so every `log::error!`/`log::info!` from the app, winit
  and eframe — including eframe's fatal `Exiting because of error: …` — vanished on device and only
  the hardest crashes (a raw panic) were visible. Now the whole log stream lands in logcat under the
  app's own tag.
- First-launch UI scaling for small screens. On a phone-class screen the desktop-sized interface is
  uncomfortably small, so the **first** launch of each app now raises its UI scale to 150 %. The
  decision uses Android's own form-factor test — `smallestScreenWidthDp < 600`, the same `sw600dp`
  boundary the platform and Play Store use to bucket tablets — exposed by a new
  `isPhoneDevice()` Activity method and read once over JNI (`device_is_phone`). It is the *shortest*
  screen edge in density-independent pixels, so it is stable across rotation, and it describes
  screen size rather than density (dpi): a large low-density tablet is not misread as a phone. Each
  app's scale key and representation differ (int percent, choice string, `f32` factor,
  `InterfaceSize` percentage), so the bootstrap is spelled out per app in
  `UI_SCALE_BOOTSTRAP` (`lib/build-common.sh`) and in the PhotoCraft/VectorCraft adapters. It runs
  only while the app's own settings file is absent, so a user who changes the scale later keeps
  their choice; tablets, and every later launch, are left exactly as the user set them. Covered:
  photocraft, vectorcraft, effectcraft, filmcraft, wordcraft, designcraft, deckcraft, soundcraft,
  gridcraft, pdfcraft. LightCraft, FigCraft and CadCraft persist no interface scale and are
  untouched. `GENERATOR_VERSION` 32 → 33 regenerates every launcher (35 for the file-dialog and
  blank-document changes above).
- The last unbounded lifecycle wait in the vendored `android_app_glue` is now bounded like the other
  three: `android_app_free`'s wait for `android_app->destroyed` (`ARTCRAFT_NONBLOCKING_CALLBACKS`)
  could stall the Java main thread during a pick. It still records `APP_CMD_DESTROY`; only the wait
  is skipped.
- Two-finger scrolling on touch screens, rebuilt the way a browser does it. A phone or tablet has no
  wheel, so a two-finger drag is the only way to scroll, and the gesture has to be *recognised* the
  way Chromium recognises a trackpad's: a two-finger slide scrolls, a two-finger pinch zooms. The
  vendored winit backend decides the gesture once, inside a deadzone, and sticks to it: a slide that
  moves the fingers' midpoint further than 12 physical pixels scrolls, a gesture that changes the
  distance between the fingers further than 36 pixels (and much further than it moves the midpoint)
  zooms, and anything in between does nothing at all — that deadzone is what keeps a scroll from
  turning into a slow zoom halfway through. The gesture is then reported the way a platform reports
  a trackpad's: the slide as continuous pixel deltas, applied 1:1 in physical pixels and 1.5× faster
  than the fingers move, and the pinch as a zoom factor. The fingers' touches are withheld while the
  gesture runs, and the first finger's touch is cancelled when the second lands, so egui never reads
  the same two fingers as a pinch of its own (which is what turned every scroll into a slow zoom)
  and the gesture never starts a text selection. The vendored egui-winit releases the pointer when
  that cancellation arrives but keeps the pointer's place, so the canvas still knows the pointer is
  over it. WordCraft gets an app-side guard (applied to its own source at build time) that ignores
  a press — and drops any drag already begun — while the gesture is in progress; it now watches for
  the backend's cancellation rather than egui's multi-touch state, which the backend keeps clear on
  purpose. All of this lives in `lib/scrolling.sh` and the vendored backends; comment out the one
  line in `lib/build-common.sh` that calls the script to build without the app-side guard for
  testing. It currently covers WordCraft only (the PdfCraft guard was removed at the owner's
  request).
- The flick's coast on Android. The app synthesises the momentum for the platforms that send none:
  macOS and Windows send their own, and so does Chromium on the web (which is why the web build
  must not make one as well). Android's touchscreen sends no momentum of its own for a two-finger
  pan, so the builder's `lib/scrolling.sh` no longer excludes Android: a flick coasts to a stop
  now, the way it does in a browser. Only the smooth deltas feed it, so a mouse's notches still
  land in one step.
- The Android system back button does something. winit's Android backend consumes
  `KEYCODE_BACK` (it reports the key as handled), so Android's own back handling never ran and
  the button reached the apps only as egui's `Key::BrowserBack` — which almost none of them
  listen for: the button did nothing at all. The shell now re-labels a back press as **Escape**,
  the key every app already treats as "close the dialog / cancel / go back", so the button gets
  its usual meaning with no app change. When the app consumed that Escape (a dialog closed, a
  panel went back) nothing else happens; when nothing consumed it, the app finishes, which is
  what back means on Android. The finish runs on the Java main thread (`Activity.finish()`),
  and the Activity's own `onDestroy` ends the process as it already did.
- Every app checks GitHub for a newer builder release and offers the download. Each APK carries
  the builder's own version (currently 0.2.0), and a few seconds after launch a background
  thread asks GitHub for the repository's latest release; when that version is newer, the user
  is told and offered the new APK. The check is unobtrusive — off the main thread, after a
  delay, and skipped once a version has been offered — and any failure (no network, a rate
  limit, an unexpected API shape) is logged and ignored. The shared checker is one Java class
  (`templates/android/UpdateCheck.java`) that the builder installs next to every launcher's
  Activity, so the generated launchers and the per-app adapters share it; the apps need the
  `INTERNET` permission for it.
- The back button no longer throws unsaved work away. On the desktop, closing a WordCraft window
  with unsaved changes asks first ("Do you want to quit without saving unsaved changes?"), and
  the Android back button now runs the very same check: the app's own `close_requested` opens its
  own prompt, and the app only ends once the user confirms ("Don't save", or the save finished).
  Apps without such a check close as they are. The prompt is the app's own, so it looks and
  behaves exactly like the desktop's.
- The apps use the fonts in the device's `Fonts` folder. A face dropped in
  `/storage/emulated/0/Fonts` (or `/sdcard/Fonts`) is now found by the apps' own font scanners —
  the ones WordCraft, GridCraft, DeckCraft, DesignCraft, VectorCraft and PdfCraft use for
  document and palette fonts — and by the interface's per-script fallback, so a script the device
  has no face for can be covered by a font the user supplied. The folder is read once the app has
  been granted "all files access", which the launcher already asks for. The scanner folders now
  hold a link per font file rather than a link to one folder, because they have to carry the
  device's faces and the user's at the same time; a face the user supplied replaces a system file
  of the same name.
- PdfCraft can use the device's own fonts as the interface fallback, as it does on the desktop.
  Its fallback face is an *installed* font, found through the fontconfig configuration the
  launcher writes, so the configuration now lists the device's font folders and the user's own
  one; it is rewritten on every start, so a configuration written by an earlier build is not
  left behind. The face itself is never embedded or shipped — it is read at runtime, like on the
  desktop.

### Added (in progress — hover not yet reaching winit)
- An Android pointer-icon bridge in the vendored `egui-winit`: `pointer_icon.rs` translates the
  `egui::CursorIcon` the interface resolves each frame into an `android.view.PointerIcon` and
  pushes it to the Activity's `InputEnabledSurfaceView` over JNI, so a mouse could show the
  native I-beam over text, a pointing hand over buttons, and resize arrows over splitters.
  winit's Android `set_cursor` is a no-op, so without this the icon never reaches the screen.
  The Activity handle is published once by each launcher (`android_activity.rs`) because
  `ndk-context` only carries the *Application*, and `Activity.getWindow()`/`startActivity()` are
  Activity-only. Verified on-device: the bridge runs and sets the icon on the surface view.
- A native link opener in the vendored `egui-winit`: `open_url.rs` opens a URL with an
  `ACTION_VIEW` intent on the Activity. egui's link widgets emit an `OpenUrl` command that
  `egui-winit` forwards to `webbrowser::open`, but that is compiled only under the `links`
  feature, which the ArtCraft apps leave off — so on Android a clicked link did nothing. The
  app's own `open_url` service is likewise unset on Android, so every link path ends here.

### Fixed
- PdfCraft refused Arabic text on Android ("The PDF text fonts can't draw “ا” (U+0627)"), while
  the desktop build accepted it. The apps that embed the shared craft-fonts (WordCraft, PdfCraft)
  read them from a `CRAFT_FONTS_DIR` build input, and the Android build never provided one: it
  only made an empty directory where the checkout was expected, so the apps were built with no
  face of their own for a script the device may not have — and the PDF text writer, which shapes
  Arabic with that face, refused the text instead of writing it. The builder now fetches the
  craft-fonts checkout (like the apps' own sources, and keeping a local pin) and points the
  build at it, so the same faces the desktop release embeds are embedded here. The APKs grow by
  the faces they now carry (PdfCraft +25 MB, WordCraft +42 MB, which also embeds the Chinese
  interface face).
- PdfCraft's last-resort interface face — an *installed* font, found on the desktop by name —
  was never found on Android, because the device ships the same scripts under other names: its
  Arabic face is the Naskh family and the Indic scripts are variable fonts, while the app looks
  for `NotoSansArabic-Regular.ttf` and the static Indic faces. The launcher now offers the
  device's faces under those names in the font configuration, so the app finds the face it wants
  (the log line `interface font fallback: …` says which). The interface's own per-script fallback
  gained the variable-font files, so the Indic scripts (Hindi, Telugu, Sinhala, Tamil) are drawn
  by the device's own faces instead of blank boxes.
- CADCraft could not open any drawing on Android. The engine keeps its file formats out on
  purpose — it stays I/O-agnostic and the *host* installs them as global hooks (the DXF/DWG/SVG
  reader and writer, the plotter, and the entity codec AutoLISP's `entget`/`entmake`/`entmod`
  use). The desktop host does that (see `apps/cadcraft/src/main.rs`); the Android launcher did
  not, and `cadcraft-io` was not even among its dependencies, so the engine had no file formats at
  all: every open failed with *"invalid parameters for 'open': file formats are not available in
  this build"*. The launcher now installs the same hooks and links the crate that provides them.
  A DXF and a real Autodesk DWG both open and draw, and Save As writes a valid DXF (AC1015) to
  the chosen document.
- **An app died when it came back from the Android file picker.** Picking a file parks the frame
  thread (it is the event-loop pump), so the app's window is torn down and recreated while it
  waits; the queued "window destroyed / window created" events are then handled in one go, and the
  paint that follows finds a surface whose window no longer exists. egui-wgpu's answer to a lost
  surface is to *recreate* it, and on Android that means asking Vulkan for a second surface for a
  window that still has the first — which Vulkan refuses (`ERROR_NATIVE_WINDOW_IN_USE_KHR`), and
  wgpu turns that refusal into a panic (`expect("AndroidSurface failed")`), so the whole process
  went down. The builder now ships a patched egui-wgpu: the lost surface is released *before* a
  new one is made, the device is waited for so the old Vulkan handle is really gone, and on
  Android the dead surface is simply dropped — `set_window` runs for the current window every
  frame, so the next frame makes a fresh surface for the window that is there now. CADCraft
  (DXF/DWG), WordCraft and every other app survive the picker round trip now.
- WordCraft's file dialog could not be built against the current upstream source. The answer
  type changed from a single optional path (`Result<Option<String>, String>`) to the list of
  picked paths, empty when the user cancelled (`Result<Vec<String>, String>`), so that "Add
  Font…" can pick several files. The launcher's picker now answers in whichever shape the
  checked-out source declares, and the request it sends no longer names the open variants, so
  it keeps building against a source that has one open request or several.
- EffectCraft could not import or export at all: every import said "media import is not available in
  this build" and every export "export is not available in this build". The generated launcher
  started a bare `Session::new()`, which has no media importer, no Render Queue exporter, no
  expression engine and no scripting; the desktop app instead builds `effectcraft_host::session()`.
  The launcher now depends on `effectcraft-host` and constructs `EffectcraftApp::new(
  effectcraft_host::session())`, so its import and export paths work. `effectcraft-host` compiles
  for `aarch64-linux-android`; the APK grows (64 MB → 87 MB) because the media decoders and the
  export encoders are now linked in. (This was mis-diagnosed earlier as a blocking-picker ANR; the
  picker itself was fine — the staged file even landed in `media/` — but the session had nothing to
  import it with.)
- SoundCraft's launcher icon came out as a white background with a nearly all-black bird, instead
  of the white bird on teal it should be. Two bugs in `lib/app_icons.py` combined. (1) Its
  `icon.svg` draws the artwork inside a rounded-square clip (transparent corners), and `magick` was
  rasterising the SVG onto an opaque white canvas: those corners came back white, which then won the
  brand-colour vote, so the adaptive background layer was generated `#FFFFFF` and the legacy mipmaps
  carried white corner wedges; `_raster`/`_write_legacy` now pass `-background none`. (2) The
  adaptive foreground is the artwork with its background flood-filled away, seeded at the image
  edges — but SoundCraft's bird runs off the bottom and right edges (its paths reach `520,520` and
  `530,540`, past the 512 viewBox), so the flood reached the *cream body* and erased it, leaving only
  the dark outline. `_strip_background` now identifies the background colour (the most common opaque
  border colour) and clears a flooded pixel only when it actually *was* that colour, so a flood that
  bleeds into edge-touching artwork leaves the artwork intact. Result: background `#14A9C4`, a cream
  `#EFE9DC` bird on it, and transparent legacy corners. Other apps are unchanged (their artwork does
  not touch the edge); the white-corner fix still applies to every rounded-square icon.

### Known gap
- The pointer icon still does not change on a real mouse hover. `apply_cursor` (and
  `on_cursor_moved`) are never reached, so hover is not arriving at winit even though the
  Activity's window receives it (the framework logs `updatePointerIcon`). GameActivity attaches
  an `OnGenericMotionListener` to the `InputEnabledSurfaceView`, but the view appears not to
  receive hover; to be continued.

## v36 — 2026-10-19

### Fixed
- The API-33 guard on `AMotionEvent_getActionButton` is back in the vendored
  `android-activity` crate. It had been reverted to the committed crate during the mouse
  input rollback, which restored the direct `ndk_sys` reference to a function Android only
  added in 13 — so native-activity builds again died at launch on Android 12L and below with
  `cannot locate symbol "AMotionEvent_getActionButton"` (the report came from gridcraft,
  0.8.0). The call is resolved once through `libc::dlsym` against `RTLD_DEFAULT` and cached
  in a `OnceLock`; a device without the symbol reports an unknown button, exactly as the
  v33 fix behaved. GameActivity builds never read the symbol (the button arrives from the
  Java event), so nothing changes there.

### Changed
- One more mouse-wheel fix, in the other backend: the GameActivity pointer struct only
  carries the axes the app asks for, and only X/Y are on by default, so the scroll wheels
  read as zero and no `MouseWheel` was ever emitted. `EventLoop::new` now enables
  `Axis::Vscroll` and `Axis::Hscroll` before the loop starts (lock-safe, unlike a call from
  inside the event callback), which restores wheel scrolling.
- Rebuilt gridcraft, photocraft, vectorcraft and designcraft. All four launch cold with no
  `UnsatisfiedLinkError`, and `readelf` finds zero references to `AMotionEvent_getActionButton`
  in the shipped libraries.

## v35 — 2026-10-19

### Fixed
- The nine apps that had not been rebuilt since the v33 symbol fix still refused to start on
  Android 12L and below, dying at launch with "cannot locate symbol
  AMotionEvent_getActionButton". Their shipped APKs predated the guard (and, on those trees,
  the GameActivity migration), so lifting them onto the current builder was the whole fix —
  every build re-vendors the patched `android-activity` crate fresh. All nine, plus the four
  already-current gate apps rebuilt in the same pass, now carry **zero** references to the
  symbol, checked with `readelf` against the libraries inside the shipped APKs.

### Restored
- Pointer-icon support is back — the v34 removal is undone — now living in the shared vendored
  `egui-winit`, which is where the hook always belonged: each build vendors that one crate, so
  a per-app copy is just a build artifact the next build overwrites, which is exactly how the
  five wired copies were quietly dropped in the first place. A mouse or trackpad over any app
  again gets the interface's cursor shape (text I-beam over text, resize arrows on an edge,
  grabbing hand while dragging, and so on). Every app was rebuilt with it, so all thirteen
  APKs carry the bridge.

## v34 — 2026-10-19

### Fixed
- Light/dark following never worked on a device. v31's per-frame poll reads
  `Configuration.uiMode`, which is a Java **`int`**, but the JNI field lookup asked for a
  `byte` — so `GetFieldID` failed with `NoSuchFieldError` on every frame and the theme read
  always came back `None`, leaving the interface on its start-up theme. The field is now read
  with its real signature (`I`), so an app opened in dark mode is dark from the first frame,
  and switching the phone's appearance while the app runs re-themes it live.
- PhotoCraft's canvas fell back to the CPU compositor and Help › System Info reported no
  adapter ("unknown"). The adapter never handed eframe's render state to the app. It now
  requests the GPU renderer explicitly (Vulkan first, GLES as fallback), widens the device to
  the adapter's own texture and buffer limits like the desktop build, records the adapter for
  System Info, and starts the wgpu canvas — a device that reports a CPU adapter still falls
  back honestly.

### Removed
- The pointer-icon experiment (forwarding egui's cursor shape to Android's system pointer
  icon over JNI). It had already been dropped from the shared vendored `egui-winit`, but the
  five app trees vendored while it lived (vectorcraft, lightcraft, effectcraft, designcraft,
  soundcraft) still carried it wired — those copies are back to the committed crate, and the
  duplicated empty "Mouse and trackpad" heading it left in the README is gone too.
  *(Reverted in v35: the hook now sits in the shared vendored crate, so no build can drop it
  again.)*

## v33 — 2026-10-19

### Fixed
- The apps no longer refuse to start on Android 12L and below, dying at launch with a
  "cannot locate symbol AMotionEvent_getActionButton" link error. The mouse/scroll input
  path reads the button a press or release refers to through the NDK function
  `AMotionEvent_getActionButton`, which Android only added in API 33 (Android 13). The
  direct reference kept that symbol in the library's dynamic table, so on every older
  device the dynamic linker refused to load the whole app before a single frame was
  drawn. The call is now resolved once through `dlsym` — the same way the platform
  resolves it — and devices without it report an unknown button: no button identity was
  reported there before either (the field cannot exist on those versions), so click
  handling behaves exactly as it did, and every other input field keeps working.
  GameActivity builds were never affected — that backend receives the button from the
  Java event, which exists since API 23 — but the guard covers the vendored
  android-activity crate's native-activity path too, and all shipped APKs now carry no
  reference to the symbol at all (verified with `readelf`).

## v32 — 2026-10-19

### Changed
- Every app now runs its Android lifecycle through GameActivity (`androidx.games:games-activity`
  4.4.0) instead of a framework NativeActivity, and the Gradle Android Plugin assembles the APK
  instead of cargo-apk. GameActivity is the Activity Google maintains for native apps (NativeActivity
  receives no updates), and its Java half is what hosts the soft keyboard's input connection against
  a real view — the decor-view path never did that reliably. The Rust side of android-activity gains
  the matching `game-activity` backend, into which the builder's earlier patches were ported: the
  sync-picker ANR fix now bounds all three of the glue's JVM-thread waits (window handoff,
  activity-state handoff and save-state — each a two-second timed wait), so a blocking file pick
  still cannot freeze the UI thread's callbacks into an ANR; `show_soft_input`/`hide_soft_input`
  prefer the Activity's imeShow/imeHide bridge before falling through to the stock calls; and
  `set_nonblocking_callbacks` — the switch the SAF bridge flips around each pick — is exported for
  the new backend too. The three Java activities extend GameActivity accordingly and gain the
  kill-on-finish guard GameActivity needs: its destroy handshake waits for a native loop that a
  stopped eframe can no longer service, so a finishing activity takes the process down with it
  after waiting out a bounded grace period (a non-finishing destroy — the configuration-change
  path — stays on the normal flow).
- Because GameActivity extends AppCompatActivity, it refuses to inflate under the framework-only
  theme every app used (the launch would die with "You need to use a Theme.AppCompat theme"). The
  generated manifest now points at `Theme.Artcraft`, a generated AppCompat theme that keeps
  `windowFullscreen` — the flag the edge-to-edge code builds on — plus a black first frame before
  the Rust UI draws.
- The build itself: cargo-ndk compiles the native library into a `jniLibs` tree, and a generated
  single-module Gradle project (Gradle 8.11.1 wrapper, AGP 8.7.3) packages it with the Activity,
  the resources and a freshly generated `AndroidManifest.xml` — parsed from the same Cargo metadata
  tables cargo-apk2 read, so intent filters, permissions and activity attributes carry over one to
  one, and libraries are stored uncompressed and page-aligned for direct loading. The APKs keep the
  exact `versionCode` formula, `applicationId` and keystore of the cargo-apk era, so the in-app
  Updater accepts them as ordinary updates of the same app; signing moved from cargo-apk
  environment variables into Gradle's signingConfigs, fed the same builder key through the
  environment at build time. Launchers also request the GPU renderer explicitly — Vulkan first,
  GLES as the fallback for devices without usable Vulkan — and the adapter's real texture and
  buffer limits (the values the desktop apps use), so wide and tall documents stay on the GPU
  compositor instead of falling to egui's 8192 px CPU path. The generator version moves to **31**
  so every generated launcher regenerates.
- Gradle needs a JDK in the 17–23 range; the builder uses the first one it finds and, when there
  is none, downloads Temurin 21 into `.cache/jdk/` once (the signing keystore itself is still
  created with the system `keytool`).
- The photocraft and vectorcraft adapters now declare the same full `configChanges` set as the
  generated launchers, `uiMode` included: v31's live light/dark switching polls the theme every
  frame, but without `uiMode` in the manifest a quick-settings toggle would instead have recreated
  those two apps' activities mid-session.

### Removed
- The cargo-apk/cargo-apk2 dependency: neither tool is invoked or checked for any more.

## v31 — 2026-10-19

### Added
- The interface follows the phone's light/dark setting. Every app defaults to `Appearance`
  → system (the upstream default), which egui resolves against the OS theme it receives —
  but on Android that theme never arrived: every other platform delivers it as a winit
  `ThemeChanged` event, and Android's backend doesn't emit it, so an app opened in the
  wrong mode stayed there for the whole session. The vendored egui-winit now reads the
  Activity's `Configuration.uiMode` over JNI once per frame — the same bridge pattern the
  clipboard backend uses — and fills `RawInput::system_theme`, the identical field the
  desktop path fills, so the cold start is already correct. A quick-settings toggle then
  switches live: `uiMode` is in the manifest's `configChanges` (no restart), and the
  focus round-trip through the shade schedules the frame that carries the new value
  before the app is visible again — with the per-frame system-bar icon sync following it
  into the new theme. The mapping from the `uiMode` night bits to egui's theme is a pure
  function, unit-tested alongside the module it lives in.

## v30 — 2026-10-19

### Added
- Adaptive launcher icons for every app. Modern launchers mask icons into circles, squircles and
  rounded squares, and Android 13+ can tint them with the wallpaper's palette (Material You
  themed icons) — neither works properly with a flat square PNG, which is why the icons looked
  out of place when themed. Every app now ships the two-layer adaptive icon the platform expects:
  the brand colour as a solid `ic_launcher_background` vector, the artwork as
  `ic_launcher_foreground` with its own solid background flood-filled away from the edges (so the
  layer is the artwork silhouette on transparency, scaled to 66.56/108 of the canvas — inside the
  launcher's visible safe zone), and the same foreground registered as the `<monochrome>` layer,
  which gives themed icons a clean single-tint silhouette instead of a tinted square. The flat
  density mipmaps remain for file managers and other surfaces that still read them. The artwork
  source is the app's own vector icon where one exists (rasterised through ImageMagick), else its
  largest own PNG; an explicit `-appicon` goes through the same pipeline. A new shared module,
  `lib/app_icons.py`, owns the whole pipeline, and photocraft's adapter and the generated
  launchers (plus vectorcraft's committed `res/`) all produce identical resources from it. The
  generator version moves to **30** so every generated launcher regenerates.

### Removed
- The mouse pointer-shape experiment from the unreleased v29 work is gone again: it never showed
  the contextual shapes on real devices, so the vendored egui-winit is back to its prior state
  (the clipboard backend untouched) and mouse hover, wheel and secondary-click *events* remain
  the supported pointer surface.

## v29 — 2026-10-19

### Added
- Files can be dragged onto a running app. Dragging a file out of the Files app (or a browser)
  onto the window in split-screen opens it in the app, through the identical path a share-sheet
  delivery uses: the Activity's drag listener collects the dropped URIs, copies them into
  app-private staging off the UI thread with the same helpers, and queues the paths for the Rust
  shell's `intentPoll()`. Drags that carry no files are declined so they don't interfere with
  anything else on the window, and a persistable read grant is requested when the source offered
  one — drag grants are otherwise temporary, so without it the copy can race the end of the drag
  (the system file picker's drags do offer persistable access).
- WordCraft prints through Android's native print system. The print flow gains a printer named
  "Android print system" — the one entry a device-side printer list cannot have, because Android
  keeps enumeration inside the system print dialog so that Wi-Fi, network and cloud print
  services are all reachable. Selecting it (auto-selected on first discovery) and submitting
  opens the real dialog, where printer, paper size, duplex, color and page range live; the PDF
  WordCraft already collated — range, copies and settings baked in — is staged in the cache
  directory and served to the spooler unchanged by a `PrintDocumentAdapter` that reports the page
  count from the system's own `PdfRenderer` and streams the full document on write (a sub-range
  picked in the dialog itself falls back to the full document, which the app's own range settings
  have already shaped). The submission answers synchronously over the SAF bridge, so the app
  reports "Print job submitted." or the failure text where the desktop spooler's feedback
  appears. `templates/android/saf_bridge.rs` grew `print_document`, and the bridge marker moves
  to **V3**.

### Changed
- Apps present edge-to-edge: the interface draws behind transparent system bars, and the bar
  icons (clock, battery, navigation) switch between light and dark with the app's own theme each
  frame, so a light document no longer sits under white-on-white status icons. This is the
  platform equivalent of AndroidX's `enableEdgeToEdge`, without the AndroidX dependency:
  `Window.setDecorFitsSystemWindows(false)` with transparent bar colors on Android 11+, the
  legacy layout flags below it. The Rust shell reports the active egui theme to the Activity at
  the end of each frame (`sync_bar_appearance`; egui 0.36's `Context::theme()` is the source of
  truth, `Context::style()` no longer exists), and the Activity applies the matching
  `APPEARANCE_LIGHT_STATUS_BAR`/`APPEARANCE_LIGHT_NAVIGATION_BAR` window flags — or the legacy
  `SYSTEM_UI_FLAG_*` equivalents on Android 9 and 10, carried across the replace-style set
  instead of dropped. Selection handles and the long-press toolbar are suppressed over the
  native surface, where they otherwise appear on every touch with no text field to belong to.
- Hardware acceleration needed no intervention; this release verifies that rather than changing
  it. cargo-apk2 emits no `android:hardwareAccelerated` attribute, so the platform default — on
  for every `targetSdkVersion` of 14 and later, and every app here targets at least 28 — applies,
  and the fullscreen `DeviceDefault` theme doesn't disable it. The rendering path was always
  native (a `SurfaceView` window surface driven by wgpu); the builder has no WebView anywhere,
  so WebView-only tuning such as `offscreenPreRaster` has nothing to apply to. Glyphs are
  rasterized by epaint on the CPU as on every other egui platform and composited on the GPU
  after that.
- The generator version moves to 29, so every generated launcher regenerates on its next build
  and picks all of this up. The two adapters (PhotoCraft, VectorCraft) ship their own launcher
  sources and were untouched by the template changes.

Everything above is build-verified (each stage gated on three randomly chosen apps, including
WordCraft for the print work); on-device confirmation is pending — the test device was unplugged
during this batch.

## v26 — 2026-10-18

### Fixed
- GridCraft's text renders in Arabic, Hebrew, CJK and the other non-Latin scripts. Every launcher
  hands epaint the device's own faces (`/system/fonts`) as the last fallback of each active font
  *family*, but the fallback was appended only to the families that existed on the pass it ran, and
  a family born later was never given it: `Context::add_font` does nothing for a face whose key the
  definition set already holds, so once the face was recorded it could no longer reach a family
  introduced afterwards. Most apps draw with egui's default `Proportional` family, which exists from
  the first pass and therefore got the fallback; GridCraft draws the interface and every cell with
  its own named families (`FontFamily::Name("ui")`, `"cell"`, the per-workbook `fnt:…` roles), which
  it binds in a `set_fonts` call applied on the *next* pass — after the fallback had already been
  appended to the defaults. The shell now checks the fallback per family each frame and re-adds it
  (under a fresh key) to any family still missing it, so a family bound at any point ends up with
  the system faces as its lowest-priority entries. The change lives in the shared
  `templates/android/system_fonts.rs`, which every launcher — generated and adapter — compiles.

## v25 — 2026-10-18

### Fixed
- Arabic, Hebrew, Chinese/Japanese/Korean and the other non-Latin scripts render again. v23 moved the
  *font environment* to the external app directory along with the app's data, but Android's emulated
  external storage (`/storage/emulated/0/...`, a FUSE/sdcardfs mount) refuses `symlink`, so the links
  that expose `/system/fonts` as `$HOME/.fonts`, `$HOME/.local/share/fonts` and `$XDG_DATA_HOME/fonts`
  were never created — silently, because the failure is discarded. Every app whose font scanner reads
  those directories (which is how the apps see any system face on Android, since `/usr/share/fonts`
  does not exist there) found no font for a script its own embedded faces lack, and the interface and
  documents showed blank boxes. Verified on device: the links were missing in every installed app, and
  `symlink` succeeds under `/data/...` but fails with `Permission denied` under `/sdcard`.
- The font environment is now built on **internal** storage, where the links can be made. Fonts are
  not user data, so nothing user-visible moves: the settings/preferences/recent list keep living in
  `.../Android/data/<pkg>/files/config` and the SAF working copies in `.../files/media`, both still
  reachable over USB/MTP. Only `HOME` and `XDG_DATA_HOME` (the roots the font scanners read, plus
  per-app dotfiles and fontconfig's cache) stay internal; `XDG_CONFIG_HOME` and `XDG_CACHE_HOME` stay
  external. The generated launchers and both adapters set `HOME`/`XDG_DATA_HOME` in one place
  (`system_fonts::install_font_env`) so the two can no longer disagree about which storage they use.

## v24 — 2026-10-17

### Changed
- Clearing the recent-files list now removes the document's staged working copy as well. Importing
  a PDF (or any file) through Storage Access Framework copies it to
  `/storage/emulated/0/Android/data/com.artcraft.<app>/files/media/<document name>`, and it used to
  stay there forever after the app forgot it. The shell now keeps a snapshot of the recent list each
  frame: when an entry leaves it — Clear Recent, the × on one entry, or the capped list aging it
  out — and no open document is showing that file, the staged copy under `media/` is deleted. Only
  direct children of the app's own `media/` directory are ever touched, so nothing else on the
  device can be lost. The `uri:` mapping in SharedPreferences is deliberately kept: re-opening the
  same document reuses the same path (the SAF original is recopied) and a save still reaches the
  document the user picked. The staged copy is a cache — the original lives at its SAF location —
  so nothing but the cache is ever lost.
- A one-time sweep, half a minute after start, deletes staged copies no longer referred to by
  anything: leftovers from before this change, or from an app Android killed mid-session. It waits
  for session restore, spares files written in the last minute (a document may be mid-import),
  skips files the recent list or an open document still names, and — like the per-entry pruning —
  only ever deletes direct children of `media/`.
- A name whose staged copy was deleted is free again: `newStageFile` reuses the path instead of
  adding a ` (2)` suffix when the previously mapped file no longer exists, so a cleared document
  that is imported again lands on its original, suffix-free path. A different, still-existing file
  with the same name keeps the suffix as before.
- Enabled for pdfCraft, PhotoCraft and VectorCraft, and for CadCraft's next build; the remaining
  generated apps switch it on one by one as their recent-list recipes are added (an app without a
  recipe simply keeps everything under `media/`, the old behaviour).

## v23 — 2026-10-17

### Changed
- Release and debug APKs are now named after the version the app's own source declares, e.g.
  `output/vectorcraft-0.12.0.apk` (debug: `output/vectorcraft-0.12.0-debug.apk`). The builder reads
  the workspace `[workspace.package] version` from the checkout — the same value cargo writes into
  the APK's `versionName` — so the file name always matches the build without anyone remembering to
  pass it in. Sources that do not pin a workspace version fall back to the launcher crate's version.
- The Android package is `com.artcraft.<app>` for all thirteen apps (the eleven generated launchers
  and the two adapters, PhotoCraft and VectorCraft). Because the package id changes, Android treats
  each build as a new app: uninstall the previous `ai.storyteller.*` installation before testing, or
  it will sit next to the new one.
- App data now lives in the app-specific external directory
  `/storage/emulated/0/Android/data/com.artcraft.<app>/files` (settings, preferences, recent files,
  autosaves, caches, the fontconfig cache and the working copy of every document opened through
  Storage Access Framework) instead of the internal `/data/user/0/<pkg>/files`,
  which a phone file manager or a connected computer cannot reach. The internal directory is kept as
  a fallback for devices without external storage. Android 11+ still hides `Android/data` from the
  on-device file picker; it is visible over USB/MTP.

### Fixed
- Two builds running at the same time no longer destroy each other. They share the launcher crate
  under `source/<app>/apps/<app>-android`: `prepare.sh` replaces it, and the other run's `javac`
  inherits its working directory from that same directory, so the second build deleted the first
  one's working directory and it died with `java.lang.Error: Properties init: Could not determine
  current working directory`. A lock now refuses the second build up front and names the build that
  holds it.
- A document opened "with" an ArtCraft app is now staged at
  `/storage/emulated/0/Android/data/com.artcraft.<app>/files/media/<document name>` (internal storage
  only as the fallback). It used to be hidden in the internal `/data/user/0/<pkg>/files/...`
  directory — invisible to a phone file manager or a connected computer — inside a random per-open
  subdirectory such as `.../files/PhotoCraft/saf/<uuid>/example.psd`, so the working copy piled up
  under meaningless names. The same document now always maps to the same path; if the name is already
  taken by a different document, a ` (2)`-style suffix is added rather than sharing the file, because
  the staged path is what maps a save back to the document the user picked.
- "Open with" now actually offers the right ArtCraft app. The intent filters were present all along,
  but many MIME types were spelled the way the IANA register names them rather than the way Android's
  MIME database does, and Android matches types literally: `.psd` is `image/x-photoshop` (not
  `image/vnd.adobe.photoshop`), `.bmp` is `image/x-ms-bmp`, `.raf` is `image/x-fuji-raf`, `.rtf` is
  `text/rtf`, `.csv` is `text/comma-separated-values`, the `.docm`/`.dotm`/`.xlsm`/`.xltm`/`.xlsb`
  macro formats use a lower-case `macroenabled`, and so on. `lib/file_associations.py` now lists the
  Android-reported type for every extension plus the registered alias, and the mapping is documented
  against AOSP's `android.mime.types`/`MimeUtils` and a live device's `MediaStore`.
- "Open with" offered every ArtCraft app for *every* file, APKs included. A `<data>` element that
  declares a scheme and a `pathPattern` but no `android:host` does not constrain the path at all:
  AOSP `IntentFilter.matchData` only performs the path check inside its `if (mDataAuthorities !=
  null)` branch, so the element degenerated into a scheme-only match and claimed every `file://`
  and `content://` URI. Path elements now also declare `android:host="*"`, which matches any
  authority while the path pattern does the real work, and the extension glob escapes its dot
  (`.*\.psd`) so it cannot match an unrelated name that merely ends in the same letters.
- Files whose extension Android does not know (`.psb`, `.cr3`, `.ora`, the apps' own project
  formats) are reported as `application/octet-stream`, which a filter that declares only a path
  pattern does not match, because a filter that declares a MIME type makes the intent have to carry
  one. A second, separate VIEW-only filter pairs the same path patterns with `mimeType="*/*"`, so a
  typed chooser entry matches while the path pattern keeps the app off unrelated files. It is
  VIEW-only because a share intent carries its file in `EXTRA_STREAM` and has no data URI, so it can
  never match a filter that declares a scheme; shares of known types are served by the type-only
  `SEND` filter.

### Supported apps
photocraft, vectorcraft, filmcraft, lightcraft, pdfcraft, effectcraft,
designcraft, figcraft, wordcraft, soundcraft, deckcraft, cadcraft, gridcraft

## v20 — 2026-10-17

### Added
- Every app can now be opened from another app ("Open with") or receive a shared file. Each
  launcher and both adapters declare Android `VIEW` and `SEND`/`SEND_MULTIPLE` intent filters for
  the document types that app handles — PDF with pdfcraft, designcraft and vectorcraft, Word
  documents with wordcraft, spreadsheets with gridcraft, images and camera raw with photocraft and
  lightcraft, video and audio with filmcraft and soundcraft, and so on. The table lives in one place
  (`lib/file_associations.py`) and is applied to the generated launchers and to the adapters'
  copied manifests, so the associations cannot drift. Filters cover `content://` URIs by MIME type,
  `file://`/`content://` URIs by file-name pattern (for the apps' own project formats, which have no
  registered MIME), and `http`/`https` links for browser-opened documents.
- A file handed to the app is copied into app-private staging off the UI thread and opened exactly
  like a file chosen in the app's own open picker: the async-inbox apps (designcraft, deckcraft,
  gridcraft, wordcraft) receive it in their import inbox, the others are asked to open the staged
  path through their document API (`open_path`, `import::open`, `session.open`, …). This also works
  while the app is already running, through `onNewIntent`.

### Fixed
- A transient upstream compile error on an app's `main` can no longer block the build. Before
  preparing the launcher, the builder runs a small repair step that fills in the `export_presets`
  field PhotoCraft's preset loader is missing (the regression introduced by "load each persisted
  preset set independently"). The step only edits the file while the broken text is present, so it
  is a no-op once upstream ships the fix, and the entry can then be deleted; the checkout is still
  never reset.

### Supported apps
photocraft, vectorcraft, filmcraft, lightcraft, pdfcraft, effectcraft,
designcraft, figcraft, wordcraft, soundcraft, deckcraft, cadcraft, gridcraft

## v19 — 2026-10-17

### Fixed
- The Android soft keyboard is now reliable in every app. Previously it appeared only sometimes,
  flashed in and out, and never delivered typed text: a bare `NativeActivity` has no editable view,
  so `InputMethodManager.showSoftInput` on the decor view was unreliable, and egui's own text input
  had no `InputConnection` to receive commits. Every Activity now installs a tiny, invisible but
  focusable `EditText` (`templates/android/SafActivity.java` and both adapter Activities) whose real
  `InputConnection` makes the keyboard show/dismiss on request and reports every
  commit/composition/delete/editor-action. A shared Rust module
  (`templates/android/ime_bridge.rs`, copied into every generated launcher and both adapters) drains
  those events each frame into egui `ImeEvent`s for the focused `TextEdit`.
- The vendored `android-activity` now forwards `show_soft_input`/`hide_soft_input` to the Activity's
  `imeShow`/`imeHide` when it provides them, instead of always targeting the decor view; and the
  vendored `egui-winit` no longer toggles `set_ime_allowed(false)+(true)` to interrupt a composition
  on Android, which mapped to a visible hide+show flash. The Activity also sets
  `SOFT_INPUT_ADJUST_NOTHING` so the keyboard overlays the fullscreen native surface instead of
  resizing or panning it.
- The keyboard host stays invisible to every other input path. It never consumes touch or hardware key
  events, so those keep flowing to the native surface and `winit` exactly as before (physical
  keyboards still work). Its Enter/newline key and editor action are translated to an egui
  `Key::Enter`, which egui applies per field: a newline in multiline fields, confirm-and-dismiss in
  single-line ones (a bare committed newline would otherwise be dropped by egui). On devices that
  ignore an immediate `showSoftInput`, the Activity retries once after focus and layout settle.

### Supported apps
photocraft, vectorcraft, filmcraft, lightcraft, pdfcraft, effectcraft,
designcraft, figcraft, wordcraft, soundcraft, deckcraft, cadcraft, gridcraft

## v18 — 2026-10-17

### Added
- Android system fonts are now used, alongside each app's own embedded fonts, so non-Latin scripts
  (CJK, Arabic, Hebrew, Devanagari and the other Indic scripts, Thai, Khmer, Myanmar, Georgian,
  Armenian, Ethiopic, …) render instead of appearing as blank boxes. A shared module
  (`templates/android/system_fonts.rs`, copied into every generated launcher and both adapters)
  installs the device's `/system/fonts` (`/product/fonts`) faces as *lowest*-priority epaint
  fallbacks, so they are only consulted for glyphs the app's own fonts lack. A script is skipped when
  the app can already draw it, and each face is read at most once.
- The system font folder is also linked into the per-user locations the apps' own font scanners
  expect (`$HOME/.fonts`, `$HOME/.local/share/fonts`, `$XDG_DATA_HOME/fonts`) and a minimal
  `fonts.conf` is written with `FONTCONFIG_FILE`/`FONTCONFIG_PATH`, so their document/palette
  rendering (wordcraft, gridcraft, deckcraft, designcraft, vectorcraft, pdfcraft, …) sees the same
  fonts as the interface.

### Fixed
- Generated launcher and adapter `ui` methods install the fallbacks each frame, so an app that
  replaces its font definitions with `set_fonts` (e.g. on a language switch) does not drop them.

### Supported apps
photocraft, vectorcraft, filmcraft, lightcraft, pdfcraft, effectcraft,
designcraft, figcraft, wordcraft, soundcraft, deckcraft, cadcraft, gridcraft

## v16 — 2026-10-16

### Added
- Settings, preferences and recent-file lists are saved on Android and restored at startup for
  every app except PhotoCraft (whose adapter already saved). Each app's own load/save calls are
  reproduced in the generated launcher and pointed at the app's private files directory
  (`<internal data>/config`), which survives restarts and app updates. Saves happen on a short
  timer, when the window loses focus (the app is being backgrounded), and at exit.
- The platform path helpers (`HOME`, `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_CACHE_HOME`) are
  pointed at app-private storage before the app starts, so files the apps write themselves
  (autosave, crash-recovery copies, caches) land there too.

### Fixed
- FigCraft launcher against the current `DialogFuture` picker API.
- DesignCraft launcher against the current `Services::download` signature (it now returns a
  `Result`, so a picker that fails to start is reported instead of only logged).

### Supported apps
photocraft, vectorcraft, filmcraft, lightcraft, pdfcraft, effectcraft,
designcraft, figcraft, wordcraft, soundcraft, deckcraft, cadcraft, gridcraft

## v13 — 2026-10-15

### Fixed
- Crash on hardware keyboard/mouse connect/disconnect (configChanges fix)
- LightCraft SAF image import (missing `.with_fs()` file hooks)
- Right/middle-click also triggering left-click (winit Android button mapping)

### Added
- Android system clipboard via JNI (vendored arboard + egui-winit)
- Ctrl+C/X/V shortcut handling in the shell
- Immersive fullscreen + Ctrl/Alt modifier-key fix (carried from v12)

### Supported apps
photocraft, vectorcraft, filmcraft, lightcraft, pdfcraft, effectcraft,
designcraft, figcraft, wordcraft, soundcraft, deckcraft, cadcraft, gridcraft

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/android-anything-lockup-white.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/brand/android-anything-lockup-ink.svg">
    <img src="docs/brand/android-anything-lockup-ink.svg" alt="Android-Anything" width="460">
  </picture>
</p>

<p align="center">
  <strong>Desktop apps. Native on Android.</strong><br>
  A community effort to port open-source desktop apps natively to Android: zero ads, zero trackers, verified APKs via GitHub Releases, F-Droid repo, and the self-updating <strong>Android-Anything Launcher</strong>.
</p>

[Website](https://mostafaxs1.github.io/artcraft-android/) · [Download Releases](https://github.com/MostafaXS1/artcraft-android/releases/) · [Discord](https://discord.gg/xU6hGWUTe) · [F-Droid Repo](https://raw.githubusercontent.com/MostafaXS1/artcraft-android/fdroid-repo)

![Android-Anything](artcraft-android-1.png)

> [!NOTE]
> **About this project:** Android-Anything is an independent community effort to port open-source desktop applications natively to Android. The ArtCraft / Storytold suite ports are independent and unofficial; this project is not affiliated with, related to, or endorsed by ArtCraft / Storytold. The **Android-Anything Launcher** is a modified fork of [Droid-ify](https://github.com/Droid-ify/client) licensed under `GPL-3.0-or-later`.

Android-Anything compiles desktop applications straight from their upstream source code as separate native `arm64-v8a` and `x86_64` APKs (never universal APKs), paired with shared platform integrations and thin app-specific adapters. Whether you are on a phone, tablet, or an Android device with a keyboard, mouse, or trackpad, the apps retain their desktop capabilities while fitting Android's storage, input, display, and printing systems.

---

## Platform Capabilities

### Native Android File Integration

- **Storage Access Framework (SAF):** Open documents and choose save destinations through Android's system document picker.
- **Direct document access:** Read and edit files from Android document providers, including external storage and supported cloud providers.
- **Save changes back:** SAF staging writes updated content cleanly back to the selected document.
- **Open with:** Launch supported files directly from compatible file managers and other Android apps.
- **File sharing:** Receive files through Android intent and share workflows where supported.
- **Drag and drop:** Open files by dragging from compatible apps, file managers, and browsers.
- **File associations:** A shared MIME registry routes supported file extensions to the right application.
- **RSCode Termux bridge:** Open folders from Termux's DocumentsProvider (`com.termux.documents`) directly in RSCode via SAF folder picking.

### Touch, Mouse, Trackpad & Keyboard

- **Touch gestures:** Two-finger scrolling, momentum scrolling, pinch/pan navigation for large documents and canvases, and a configurable hold-to-right-click delay (`135-4000 ms`).
- **Mouse support:** Pointer motion, hover events, buttons, and scroll wheel.
- **Trackpad support:** Desktop-style cursor and scrolling on tablets and compatible devices.
- **Physical keyboards:** Full keyboard shortcuts and modifier keys (`Ctrl`, `Alt`, `Shift`, etc.).
- **Android soft keyboard (IME):** Text entry, composition, deletion, and editor action handling with Unicode and international input support.
- **System clipboard:** Copy, cut, and paste integrated with Android's clipboard.
- **Back-button exit:** Android Back maps cleanly to the host app's exit or navigation behavior.

### Android System Integration

- **System fonts:** Android system fonts are exposed to the app renderer alongside configured user fonts.
- **Android printing:** Integrated with Android's print framework in supported workflows, including **WordCraft** and **GridCraft**.
- **Persistent preferences:** Settings and workspace configuration persist across launches.
- **Display adaptation:** Full-screen presentation and display scaling tuned for phones and tablets.
- **System appearance / theming:** Light and dark appearance follows the Android environment where supported.
- **Release update checks:** Installed apps check for newer Android-Anything releases and notify when updates are available.

### Hardware-Accelerated Video Rendering & Playback Engine

Video editing and timeline apps require throughput beyond software CPU decoding alone. Android-Anything includes a dedicated hardware-accelerated rendering and playback engine:

- **MediaCodec NDK acceleration:** Hardware decoding via Android NDK `AMediaCodec` (`h264_mediacodec`, `hevc_mediacodec`, `vp9_mediacodec`, `av1_mediacodec`).
- **Direct system memory buffering:** Hardware stride and crop geometry are unpacked directly into standard RGBA/NV12/YUV buffers for zero-copy texture uploads without costly CPU colorspace conversions.
- **Custom Android FFmpeg engine:** Cross-compiled FFmpeg and FFprobe built with `--enable-jni --enable-mediacodec`, `--enable-libx264`, `--enable-libvpx`, and `--enable-libopus`, bundled per-ABI in the APK.
- **Adaptive fallback:** Automatically falls back to multi-threaded CPU software decoding for unsupported profiles or codecs.
- **Suite-wide integration:** Active in **FilmCraft** and **PicassoSuite**.

---

## Ecosystem & Catalog

Android-Anything combines **41 directly buildable apps**, **8 external community apps** indexed in the launcher catalog (**49 apps total** in `fdroid/catalog.json`), and the **Android-Anything Launcher**:

- **41 directly buildable apps:** `17` Official Suite apps plus `24` Community In-Tree Adapters built directly from source by `build.sh` / `build-debug.sh` and GitHub Actions.
- **8 external community apps:** indexed and tracked in the launcher catalog via [`docs/ported-apps.md`](docs/ported-apps.md).
- **Android-Anything Launcher:** built with `bash build-launcher.sh`, based on Droid-ify (`GPL-3.0-or-later`), with per-app accent colors, bundled icons, Markdown changelogs, F-Droid index updates, and direct self-updates from GitHub Releases.

---

## Community Apps & Getting Listed

If you maintain an open-source creative tool, engineering app, or utility (especially Rust/egui or desktop-native apps) and want it distributed on Android:

- **Get listed in the launcher:** Add your app to the catalog (`fdroid/catalog.json`) so Android users can discover it, install it, and receive release updates directly.
- **Porting assistance:** Reuse shared Android integration components, SAF document bridges, soft-keyboard IME handling, and touch/trackpad patches in [porting-guide.md](docs/porting-guide.md) and [ci-workflow.md](docs/ci-workflow.md#9-adding-new-android-ports-to-the-build-system--ci).
- **How to apply:** Contact us on **[Discord](https://discord.gg/xU6hGWUTe)**. Project maintainers are welcome to join and request their own channel.
- **Security audit:** Every app submitted for inclusion undergoes a security audit for vulnerabilities before being added.

---

## Build from Source

Local builds produce separate `arm64-v8a` and `x86_64` APKs (never one universal APK; `RSCode` is `arm64-v8a` only) from pinned upstream tags or branches.

### Requirements

- Git
- Rust and Cargo
- Python 3
- A Java Development Kit (JDK; JDK 21 is used in CI)
- Android SDK and NDK build components

The build scripts can discover or bootstrap supported Android SDK/NDK components when not already configured.

### Quick Start

Run scripts from any directory; each script resolves its own path and switches to the repository root.

```sh
# Optimized release APK for any supported application
bash build.sh -pdfcraft

# Debug APK for testing
bash build-debug.sh -pdfcraft

# Build the Android-Anything Launcher APK
bash build-launcher.sh
```

Replace `-pdfcraft` with any supported application flag listed below.

### Supported Build Targets

App flags are passed with a leading hyphen, such as `-photocraft` or `-diacraft`.

> [!IMPORTANT]
> **Build target counts:** Derived from `fdroid/catalog.json` and `.github/workflows/build.yml` (`ALL_APPS`), there are **41 directly buildable apps** (`17` Official Suite + `24` Community In-Tree Adapters). **RSCode** (`-rscode`) bundles `arm64`-only tools and builds for **`arm64-v8a` only** (no `x86_64` build). An additional **8 external community apps** are indexed in the launcher catalog via [`docs/ported-apps.md`](docs/ported-apps.md).

#### Official Suite (17 apps)

| App | Flag | Description |
| :--- | :--- | :--- |
| **AniCraft** | `-anicraft` | Frame-by-frame 2D animation |
| **CadCraft** | `-cadcraft` | 2D and 3D CAD drawings |
| **DeckCraft** | `-deckcraft` | Presentations and slide decks |
| **DesignCraft** | `-designcraft` | Graphic design and layout |
| **EffectCraft** | `-effectcraft` | Image effects and filters |
| **FigCraft** | `-figcraft` | Diagramming and whiteboarding |
| **FilmCraft** | `-filmcraft` | Video editing, color and sound (MediaCodec accelerated) |
| **GridCraft** | `-gridcraft` | Spreadsheets and tables |
| **LightCraft** | `-lightcraft` | Photo library and raw development |
| **MaterialCraft** | `-materialcraft` | Materials and textures for 3D work |
| **NoteCraft** | `-notecraft` | Notebooks and notes on local files |
| **PdfCraft** | `-pdfcraft` | Reading, organizing and protecting PDFs |
| **PhotoCraft** | `-photocraft` | Image editing |
| **SoundCraft** | `-soundcraft` | Audio recording and editing |
| **TextureCraft** | `-texturecraft` | 3D texture painting |
| **VectorCraft** | `-vectorcraft` | Vector illustration |
| **WordCraft** | `-wordcraft` | Writing and word processing |

#### Community In-Tree Adapters (24 apps)

| App | Flag | Description |
| :--- | :--- | :--- |
| **BIMCraft** | `-bimcraft` | Building information modeling |
| **CapsuleCraft** | `-capsulecraft` | Notes as plain `.eml` files |
| **ClothCraft** | `-clothcraft` | Native garment editor and CPU FEM drape simulation |
| **Coiman IDE Mobile** | `-coiman-mobile` | Code editor with language servers and Git (phone UI) |
| **Coiman IDE Tablet** | `-coiman-tablet` | Code editor with language servers and Git (tablet UI) |
| **DiaCraft** | `-diacraft` | Diagramming, stencils and ShapeSheet formulas |
| **DiagramCraft** | `-diagramcraft` | Visio-style diagrams and stencils |
| **EarthCraft** | `-earthcraft` | 3D globe explorer |
| **Ferrite** | `-ferrite` | Fast, lightweight text editor for Markdown and JSON |
| **FieldCraft** | `-fieldcraft` | Finite element analysis and physics simulation |
| **HumanMotionCraft** | `-humanmotioncraft` | Humanoid pose and animation |
| **MapCraft** | `-mapcraft` | Brush-based 3D level editor |
| **PaintCraft** | `-paintcraft` | Painting and image editing |
| **PaperCraft** | `-papercraft` | Local design canvas built in Rust and egui |
| **PCBCraft** | `-pcbcraft` | Printed circuit board design and layout |
| **PicassoSuite** | `-picassosuite` | Video editing on Resolve-style pages (MediaCodec accelerated) |
| **PixelCraft** | `-pixelcraft` | Fast, native pixel art editor and animator |
| **ProWave** | `-prowave` | Music production and DAW |
| **RSCode** | `-rscode` | VS Code rebuilt in Rust (`arm64-v8a` only) |
| **RustGIS** | `-rustgis` | Geospatial maps and analysis |
| **SolidCraft** | `-solidcraft` | Parametric 3D CAD |
| **SubCraft** | `-subcraft` | 3D texture painting on models |
| **TraceDraw** | `-tracedraw` | Vector illustration and print |
| **Transit** | `-transit` | Digital audio workstation |

#### External Community Catalog (8 apps)

Indexed in `fdroid/catalog.json` and distributed through the Android-Anything Launcher (see [`docs/ported-apps.md`](docs/ported-apps.md) for details):

- **CapCraft** ([`bearcraft-studios/capcraft-android`](https://github.com/bearcraft-studios/capcraft-android)): Mobile video editing with filters, effects, transitions, and captions
- **Concat** ([`jub0t/Concat`](https://github.com/jub0t/Concat)): Local-first video editor, scriptable through JSON-RPC
- **Keydeck** ([`bramble-apps/bramble-office`](https://github.com/bramble-apps/bramble-office)): Presentations for Keynote and PowerPoint files
- **Letters** ([`bramble-apps/bramble-office`](https://github.com/bramble-apps/bramble-office)): Word processing and page layout
- **PdfCraft X** ([`MohamedRef/pdfcraft-android`](https://github.com/MohamedRef/pdfcraft-android)): Independent PDF reader, pen annotator, editor, and scanner
- **ProCraft** ([`bearcraft-studios/procraft`](https://github.com/bearcraft-studios/procraft)): Digital painting and illustration with pressure-sensitive brushes and layers
- **ShapeCraft** ([`jackharvest/shapecraft`](https://github.com/jackharvest/shapecraft)): Direct-modeling CAD for STEP, IGES, STL, OBJ, and `.shapr` files
- **Values** ([`bramble-apps/bramble-office`](https://github.com/bramble-apps/bramble-office)): Spreadsheets for Numbers and Excel files

#### Suite Dashboard / Launcher

- **Android-Anything Launcher** (`bash build-launcher.sh`): Centralized Android dashboard for discovering, launching, and self-updating apps from GitHub Releases (`output/Android-Anything-launcher.apk`). Supports `PROFILE=debug bash build-launcher.sh` for debug builds and `RELEASE_BUILD=<n>` for repeat release builds.

### Build Options

| Option | Description |
| :--- | :--- |
| `-stable` | Build against the latest stable upstream release tag (default). |
| `-main` or `-latest` | Build against the rolling upstream `main` branch. |
| `-tag=<tag>` | Build against a specific Git tag, for example `-tag=v0.12.1`. |
| `-branch=<branch>` | Build against a specific Git branch. |
| `-appname=<name>` | Override the Android display name. |
| `-packagename=<pkg>` | Override the Android package name. Default is `com.anything.<app>`. |
| `-appicon=<path>` | Use a custom launcher icon PNG. |
| `--no-buttons` | Build without virtual Shift/Ctrl/Alt and Cut/Copy/Paste/Delete buttons. |
| `--noupdate` | Skip checking for and downloading newer source. |
| `-h` or `--help` | Show command help. |

### Build Examples

```sh
# Build PhotoCraft
bash build.sh -photocraft

# Build a debug APK for testing
bash build-debug.sh -photocraft

# Build DiaCraft from upstream main
bash build.sh -diacraft -branch=main

# Customize Android app metadata and icon
bash build.sh -vectorcraft \
  -appname="My Vector App" \
  -packagename=com.example.myvectorapp \
  -appicon=/path/to/icon.png
```

### Build Output

- **Release/Debug APKs:** `output/<app>-<version>.apk`
- **Launcher APK:** `output/Android-Anything-launcher.apk`
- **Build logs:** `logs/`
- **Checked-out source:** `source/<app>/`
- **Build artifacts:** `build/<app>/target/`

Release APKs are optimized with `-O3`, ThinLTO, and linker-stripped native libraries. Debug APKs are larger and slower and intended for testing and troubleshooting.

### Testing on a Device

Install an APK and inspect its logs with Android Debug Bridge (ADB):

```sh
# Install an APK
adb install -r output/photocraft-*.apk

# View application logs
adb logcat -s com.anything.photocraft

# Check requested permissions
adb shell dumpsys package com.anything.photocraft | grep -A 15 "requested permissions"
```

### Signing & Source Checkouts

Builds use a local development keystore stored under `keys/`. Keep the keystore and password safe if you want future local builds to install as updates over previous builds signed with the same key.

Do not use the local development key for public distribution; use a separately managed release-signing key for public releases.

The builder validates the keystore before building and verifies every completed APK with `apksigner` across v1, v2, and v3 signature schemes (see `verify_apk_signature` in `lib/toolchain.sh`).

Existing source checkouts under `source/<app>/` are reused to preserve local Android port work and are not automatically reset. Update checkouts deliberately with Git and review diffs before switching upstream versions.

---

## Documentation & Links

- **Website:** [mostafaxs1.github.io/artcraft-android](https://mostafaxs1.github.io/artcraft-android/)
- **Source code:** [MostafaXS1/artcraft-android](https://github.com/MostafaXS1/artcraft-android)
- **Downloads:** [GitHub Releases](https://github.com/MostafaXS1/artcraft-android/releases/)
- **Discord:** [discord.gg/xU6hGWUTe](https://discord.gg/xU6hGWUTe)
- **F-Droid Repo:** [raw.githubusercontent.com/MostafaXS1/artcraft-android/fdroid-repo](https://raw.githubusercontent.com/MostafaXS1/artcraft-android/fdroid-repo)
- **FAQ:** [`docs/faq.md`](docs/faq.md)
- **Ported Applications:** [`docs/ported-apps.md`](docs/ported-apps.md)
- **Porting Guide & Processes:** [`docs/porting-guide.md`](docs/porting-guide.md)
- **Framework Proposal (Future Architecture):** [`docs/framework-proposal.md`](docs/framework-proposal.md)
- **Android Fundamentals & Learning Guide:** [`docs/android-fundamentals.md`](docs/android-fundamentals.md)
- **CI/CD Workflow:** [`docs/ci-workflow.md`](docs/ci-workflow.md)
- **Tooling & Testing Guide:** [`docs/tooling-and-testing.md`](docs/tooling-and-testing.md)
- **Manual Tester Checklists:** [`docs/testing.md`](docs/testing.md) (human on-device checklists and sample files in [artcraft-android-testing](https://github.com/Afnankabiro/artcraft-android-testing))
- **Adapter Documentation:** [`adapters/README.md`](adapters/README.md)
- **Architecture Documentation:** [`architecture.md`](architecture.md)
- **Changelog:** [`CHANGELOG.md`](CHANGELOG.md)
- **Security Policy:** [`SECURITY.md`](SECURITY.md)

---

## Frequently Asked Questions (FAQ)

See [`docs/faq.md`](docs/faq.md) for answers covering file storage, input devices, installing and updating apps, and getting an app added to the launcher.

---

## Security

We take security seriously across all Android-Anything ports and the launcher. For vulnerability disclosure guidelines, see [`SECURITY.md`](SECURITY.md).

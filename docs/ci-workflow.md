# GitHub Actions CI/CD Workflow (`.github/workflows/build.yml`)

This document details the architecture, design principles, caching strategy, security permissions, and execution lifecycle of the ArtCraft Android continuous integration and release pipeline.

---

## 1. Overview & Architecture

The workflow automates building, testing, verifying, and publishing Android APKs for all 40 supported applications across an independent build matrix.

```mermaid
flowchart TD
    Trigger([Push / Tag / Manual Dispatch]) --> Matrix[Matrix Jobs: one runner per selected app]
    
    subgraph BuildJob ["build (matrix per app)"]
        SetupToolchain[Setup Python 3.12, Java 21, Rust ARM64, NDK]
        RestoreCaches[Restore Caches: Gradle, Cargo, sccache]
        ResolveSource[Resolve Source: Stable Tag vs. Main Branch]
        CompileApp[Compile APK via build.sh / cargo-ndk]
        VerifyAPK[Verify Integrity: Size &gt; 1MB + unzip -tq]
        UploadAppArtifact[Upload per-app APK / Build Logs]
    end

    Matrix --> BuildJob
    BuildJob --> BundleJob[bundle: Runs after all matrix jobs]

    subgraph BundleJobRun ["bundle (all-apks)"]
        DownloadAll[Download all *-apk artifacts]
        PruneBad[Validate &amp; Prune invalid APKs]
        UploadAllBundle[Upload artcraft-all-apks artifact]
        TagCheck{Tag push e.g. v*?}
        CreateRelease[Create GitHub Release with softprops/action-gh-release]
    end

    BundleJob --> DownloadAll
    PruneBad --> UploadAllBundle
    UploadAllBundle --> TagCheck
    TagCheck -- Yes --> CreateRelease
    TagCheck -- No --> Done([Complete])
    CreateRelease --> Done
```

---

## 2. Triggers & Concurrency

### Triggers
1. **Push to Branches (`branches: ['**']`):**
   - **Default behavior:** Automatically builds all 40 applications and the ArtCraft Launcher.
   - **Commit Message Directives:** You can selectively control which apps build by including tags in the commit message or description:
     - `[build: wordcraft]` or `[ci: wordcraft]` — Builds only WordCraft.
     - `[build: wordcraft, filmcraft]` — Builds WordCraft and FilmCraft.
     - `[build: launcher]` — Builds only the ArtCraft Launcher.
     - `[build: wordcraft, launcher]` — Builds WordCraft and the ArtCraft Launcher.
     - `[arch: arm64-v8a]`, `[arch: x86_64]`, or `[arch: both]` (also accepts `[abi: …]`) — Restricts the build to one ABI, or builds both ABIs as separate split APKs (the default). Independent of the app directive and combinable with it, e.g. `[ci: vectorcraft] [arch: arm]` or inline `[ci: vectorcraft, arm]`. Aliases: `arm` / `arm64` / `aarch64` → `arm64-v8a`; `amd` / `amd64` / `x64` / `x86` / `x86-64` → `x86_64`; `both` / `all` → both ABIs. Release tags always build both. RSCode is arm64-only (no x86_64 builds of its bundled tools exist), so it is excluded with a warning from x86_64-only runs rather than failing them; when both ABIs are requested it ships as an arm64-only APK.
     - `[skip ci]`, `[ci skip]`, or `[build: none]` — Skips all build matrix and packaging jobs completely.
2. **Push to Tags (`tags: ['**']`):**
   When pushing semantic release tags (e.g. `v1`, `v0.2.0`), triggers the full matrix build and publishes an official GitHub Release with all compiled APKs.
3. **Manual Dispatch (`workflow_dispatch`):**
   Allows manual runs from the GitHub Actions UI with custom parameters:
   - `apps`: Specific apps to build (comma or space separated, e.g. `wordcraft, filmcraft`; or `all` to build everything).
   - `build_launcher`: Boolean checkbox to build the ArtCraft Launcher APK (default: `true`).
   - `mode`: `release` (default, optimized) or `debug` (faster build, larger binary).
   - `source_version`: `stable` (default, latest release tags) or `main` (bleeding-edge rolling upstream commits).
   - `arch`: Build architecture — `both` (default, separate `arm64-v8a` and `x86_64` APKs), `arm64-v8a` only, or `x86_64` only.
   - `release_build`: Android release build number for repeat builds of the same version.

### Execution Lifecycle
A preliminary `prepare` job dynamically evaluates inputs and commit messages before spinning up build runners:
1. `prepare`: Parses inputs or commit message directives, outputs a dynamic matrix JSON array (`apps`), `has_apps`, `build_launcher`, and `abis` (resolved from the `arch` dropdown, the `[arch: …]` / `[abi: …]` / inline ABI commit directive, or `both` for release tags).
2. `build`: Matrix jobs run only for the target apps selected by `prepare`.
3. `build-launcher`: Runs only if requested (`build_launcher == 'true'`).
4. `bundle`: Downloads and bundles all built APKs into `artcraft-all-apks`.

### Concurrency Control
```yaml
concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: true
```
If new commits are pushed to the same branch while a build is running, older pending runs are immediately cancelled. This prevents runner queue starvation and saves GitHub Actions minutes.

---

## 3. Permissions

The workflow specifies two explicit permissions:
```yaml
permissions:
  contents: write
  actions: write
```

| Permission | Purpose |
| :--- | :--- |
| `contents: write` | Required to create GitHub Releases, tag releases, and attach compiled `.apk` files via `softprops/action-gh-release@v2`. |
| `actions: write` | Required for GitHub Actions cache management (`actions/cache@v4`) and artifact handling. |

---

## 4. Multi-Layer Caching Strategy

Rust Android cross-compilation builds hundreds of native crates and dependencies per app. The pipeline uses a three-tier caching hierarchy to reduce build times from ~30 minutes down to ~5–8 minutes on warm runners:

### Tier 1: `sccache` (Shared Compiler Cache)
* **Action:** `mozilla-actions/sccache-action@v0.0.11` + `actions/cache@v4`
* **Backend:** Local disk cache (`~/.cache/sccache`) archived and restored via `actions/cache@v4`.
* **Compiler Wrapper:** `RUSTC_WRAPPER: "sccache"`
* **What it caches:** Compiled C/C++ and Rust crate artifacts (`.o`, `.rlib`, `.rmeta`). If multiple apps share identical dependencies (e.g., `egui`, `vello`, `winit`, `cpal`, `symphonia`), `sccache` shares compilation hits across matrix jobs.

### Tier 2: Cargo Registry & Git DB
* **Action:** `actions/cache@v4`
* **Paths:** `~/.cargo/registry/index/`, `~/.cargo/registry/cache/`, `~/.cargo/git/db/`
* **Key:** `cargo-registry-${{ runner.os }}-${{ matrix.app }}-${{ hashFiles('lib/build-common.sh', 'lib/*.sh', 'lib/*.py') }}`
* **Purpose:** Avoids re-downloading source crates and git repos from crates.io on every job.

### Tier 3: Gradle Wrapper & Cache
* **Action:** `actions/cache@v4`
* **Paths:** `~/.gradle/caches`, `~/.gradle/wrapper`
* **Key:** `gradle-${{ runner.os }}-${{ matrix.app }}-${{ hashFiles('lib/build-common.sh', 'lib/*.sh', 'lib/*.py') }}`
* **Purpose:** Caches the Gradle binary and downloaded Android Gradle Plugin (AGP) dependencies.

---

## 5. Toolchain & Environment Optimization

### Rust & Cross-Compilation
* Rust stable with the `aarch64-linux-android` target installed via `dtolnay/rust-toolchain@stable`.
* Compiler tuning via environment variables:
  - `CARGO_PROFILE_RELEASE_CODEGEN_UNITS: "16"`: Parallelizes LLVM code generation across all available CPU cores.
  - `CARGO_PROFILE_RELEASE_LTO: "off"`: Disables whole-program LTO during release builds, drastically speeding up linking time (especially for massive monolithic crates like SolidCraft, reducing link times from 13+ minutes down to seconds) without sacrificing core runtime optimization flags.
  - `CARGO_PROFILE_RELEASE_DEBUG: "false"`: Strips debug symbols to conserve disk space and build cache size.

### Android SDK & NDK
* Dynamic runner discovery: Checks for pre-installed NDKs on GitHub Ubuntu runners (typically `27.2.12479018`) and sets `ANDROID_NDK_HOME` and `NDK_HOME`.
* Pinned `ARTCRAFT_BUILD_TOOLS_VERSION: "35.0.0"`.

### Rapid `cargo-ndk` Installation
Rather than building `cargo-ndk` from source via `cargo install` (which takes 3–5 minutes), the workflow extracts the pre-built musl binary release (`v4.1.2`) directly into `~/.cargo/bin` in < 2 seconds.

### Icon Preprocessing
* Uses Python 3.12 and Pillow.
* `lib/app_icons.py` generates adaptive Android launcher icons directly from pristine 1024×1024 PNG master sources using Pillow Lanczos filtering, avoiding ImageMagick SVG rendering bottlenecks.

---

## 6. Execution Lifecycle: The `build` Matrix Job

Each app runs as an independent runner in the matrix:
```yaml
strategy:
  fail-fast: false
  matrix:
    app:
      - photocraft
      - vectorcraft
      - filmcraft
      - lightcraft
      - pdfcraft
      - effectcraft
      - designcraft
      - figcraft
      - wordcraft
      - soundcraft
      - deckcraft
      - cadcraft
      - gridcraft
      - subcraft
      - solidcraft
      - materialcraft
      - texturecraft
```

### Why `fail-fast: false` is Critical
If upstream changes in one app cause a compilation failure, `fail-fast: false` ensures the remaining apps continue building without being prematurely cancelled.

### Source Resolution (Stable Releases vs. Main)
The step passes `BUILD_SOURCE: ${{ inputs.source_version || 'stable' }}` to `build.sh`:
* When `BUILD_SOURCE == "stable"`: Resolves the latest official release tag via GitHub releases (`/releases/latest`) with a clean semver `git ls-remote` fallback, and checks out that release tag (e.g. `soundcraft` -> `v0.12.1`). This isolates CI builds from broken commits, unfinished merges on upstream `main`, or unreleased/aborted CI tags.
* When `BUILD_SOURCE == "main"`: Clones the head of the default upstream branch.

### Atomic Output & Integrity Verification
1. **Pre-build cleanup:** `rm -f output/*.apk output/*.tmp` ensures stale builds are never uploaded.
2. **Integrity checks:**
   ```bash
   # Check size
   if [ "$size" -lt 1000000 ]; then ... exit 1; fi
   # Check zip structure
   if ! unzip -tq "$apk"; then ... exit 1; fi
   ```
   Ensures that empty (0-byte) or truncated APKs fail the job immediately rather than being uploaded as corrupt artifacts.

### Diagnostic Uploads
* **Success:** Uploads `<app>-apk` containing the verified APK.
* **Failure (`if: failure()`):** Uploads `<app>-build-log` containing `logs/` to allow developers to inspect the compiler output and traceback without runner access.

---

## 7. Execution Lifecycle: The `bundle` Job

The `bundle` job runs after all matrix jobs finish:
```yaml
bundle:
  name: Bundle All APKs
  needs: build
  runs-on: ubuntu-latest
  if: always()
```

1. **`if: always()`:** Always executes, even if some apps failed.
2. **Download Artifacts:** Pulls all `*-apk` artifacts into `all-apks/`.
3. **Second-Pass Validation:** Inspects all downloaded APKs, removes any corrupted or incomplete files, and sets `has_apks=true` if valid APKs exist.
4. **Combined Artifact:** Uploads `artcraft-all-apks` containing all successfully built APKs in one zip.
5. **Release Creation:**
   If the pipeline was triggered by a tag starting with `v` (e.g. `git push origin v1`), `softprops/action-gh-release@v2` publishes a GitHub Release containing all individual APKs and generated release notes.

---

## 8. Summary of Workflow Best Practices

1. **Never ship broken APKs:** Multi-stage validation (`size > 1MB` and `unzip -tq`) ensures corrupt or empty artifacts are discarded.
2. **Reproducible builds:** Stable tag targeting guarantees deterministic builds identical to upstream releases.
3. **Resilient matrix:** Individual failures do not disrupt the rest of the suite.
4. **Traceable debugging:** Full build logs are captured and preserved as artifacts on failure, automatically bundled into a zip archive if more than one log is present.

---

## 9. Adding New Android Ports to the Build System & CI

To introduce a new app into ArtCraft Android (such as a newly released Craft app like `AniCraft`, or a standalone external Rust project), follow these steps:

### Step 1: Register the App in `lib/catalog.sh` and `lib/toolchain.sh`

1. **App Title & Repository Definition:**
   Locate `resolve_app_catalog()` in `lib/catalog.sh`:
   ```bash
   case "$app" in
       photocraft) TITLE="PhotoCraft" ;;
       ...
       cadcraft) TITLE="CADCraft" ;;
       gridcraft) TITLE="GridCraft" ;;
       # Add new app here:
       myapp)
           TITLE="MyApp"
           # If the app is external (not under storytold/), override REPO:
           # REPO="https://github.com/my-org/myapp.git"
           ;;
       *) echo "Unsupported app: $app" >&2; return 1 ;;
   esac
   ```

2. **Add the CLI Flag to `print_usage()`:**
   Add `-myapp` to the `App names:` list in `print_usage()` in `lib/catalog.sh` so it appears in `--help`.

3. **Storage Access Framework (SAF) Registration:**
   If the application requires the Storage Access Framework (SAF) document bridge, add the app ID to `SAF_APPS` in `lib/toolchain.sh`.

---

### Step 2: Android Port Adapter (`adapters/<app>/` or Auto-Generator)

ArtCraft Android supports two porting models:

* **Model A: Automatic Generator (Zero Code):**
  If the application is a standard Rust `egui`/`eframe` workspace (similar to the Craft suite), `lib/launcher_generator.py` automatically inspects the workspace, creates `apps/<app>-android`, synthesizes JNI entrypoints (`android_main`), and sets up Gradle build scripts.
* **Model B: Custom Adapter (`adapters/<app>/`):**
  If the app requires custom window loops, JNI bridges, Android Storage Access Framework (SAF) file pickers, or specific C library bindings:
  1. Create directory `adapters/<app>/`
  2. Provide:
     - `adapters/<app>/Cargo.toml`: Declares `crate-type = ["cdylib"]` and `[package.metadata.android]`.
     - `adapters/<app>/src/lib.rs`: Exports `#[no_mangle] pub fn android_main(app: AndroidApp)`.
     - `adapters/<app>/java/` (optional): Custom `NativeActivity` Java subclass for Android SAF/lifecycle handling.
     - `adapters/<app>/res/`: Drawables, styles, and layouts.

  The build script automatically detects `adapters/<app>` and copies it into the app workspace prior to compilation.

---

### Step 3: Add to the GitHub Actions CI Matrix (`.github/workflows/build.yml`)

Add the new app identifier to the `matrix.app` list in `.github/workflows/build.yml`:

```yaml
    strategy:
      fail-fast: false
      matrix:
        app:
          - photocraft
          - vectorcraft
          ...
          - gridcraft
          - myapp   # <-- Add here
```

**What happens automatically in CI:**
- The runner automatically executes `bash build.sh -myapp`.
- Caching (`sccache`, Cargo registry, Gradle) is dynamically isolated and namespaced to `myapp`.
- The built APK is verified for minimum size and zip integrity.
- Artifacts are uploaded as `myapp-apk` and bundled into `artcraft-all-apks` and GitHub Releases. On build failure, detailed logs are captured and bundled into a zip archive if multiple failure logs occur.

---

### Step 4: Test Locally & Document

1. Test the local release build:
   ```bash
   bash build.sh -myapp
   ```
2. Verify the generated APK in `output/`:
   ```bash
   unzip -tq output/myapp-*.apk
   ```
3. Update `README.md` to list the new app under **Supported apps**.

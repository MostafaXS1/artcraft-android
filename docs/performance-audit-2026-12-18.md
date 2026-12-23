# Performance Audit — ArtCraft Suite on Android (2026-12-18)

Scope: the 16 Storytold suite apps plus SolidCraft, and the shared Android shell
every generated app runs on (`lib/`, `templates/android/`, `vendor/` patches,
adapters). Method: code audit of the builder, patch inventories, commit history,
and the existing test pins. **No on-device benchmarks were run for this audit** —
figures below are quoted from in-repo records (device logs in commit messages and
patch comments) and are labelled as such. Items marked *unverified* need a device
run to quantify. Note: `docs/FILMCRAFT_OPTIMIZATION_ROADMAP.md` is deliberately
**excluded** as evidence — it is outdated (maintainer, 2026-12-18) — so FilmCraft
export timings in particular are treated as unverified throughout.

## Correction: the craft-libs texture-region work is not merged

To be explicit, since this was ambiguous in an earlier summary:

- PR [#2760](https://github.com/storytold/craft-libs/pull/2760) by @Afnankabiro (2026-11-21) — "primitives/textures: allow background jobs and sources to return region updates" — is **OPEN** against `storytold/craft-libs`. Verified locally: its 10 commits exist only on
  `Afnankabiro:feat/texture-region-update` in the `Afnankabiro/craft-libs` fork
  (`git merge-base --is-ancestor` against `upstream/main` returns false), and
  `storytold/craft-libs` `main` contains no merge of it.
- What *has* merged upstream are storytold's own `perf/2218-*` and
  `perf/2332`/`perf/2333` branches — different work, different authors. Do not
  conflate the two.
- The matching WordCraft work is likewise **not** in `storytold/wordcraft`
  `main`: it lives on `Afnankabiro:perf/1109-partial-render` in the
  `Afnankabiro/wordcraft` fork, addressing issue
  [#1109](https://github.com/storytold/wordcraft/issues/1109) by @przemek-arch (2026-10-12) — "Perf: every edit and zoom step re-renders whole pages on the CPU" (OPEN).
  Per instruction, this item is **parked** — listed at the end, no action taken.

## Coverage matrix

| App | Perf surface in this repo | Status |
|---|---|---|
| PhotoCraft | Adapter + patch section (`lib/upstream_patches.py:59` onward): meminfo/RAM budgets, dock-resize clone cost, `background_jobs` (`adapters/photocraft/src/lib.rs:1483`) | Fixed in builder; meminfo patch pinned by test |
| VectorCraft | Adapter + small patch section (`lib/upstream_patches.py:3279`) | No known open item; relies on shared shell |
| FilmCraft | Large patch section (`lib/upstream_patches.py:1832` onward); roadmap doc excluded as outdated | Mitigated in builder; export-path perf unverified (P1 FilmCraft item) |
| LightCraft | Draft caps + wait budget (`lib/upstream_patches.py:1170` onward); meminfo patch **dead** (item 2) | Partially unverified |
| PdfCraft | Patch section (`lib/upstream_patches.py:3325` onward); idle font-loading lag fixed Dec 2026 | Fixed in builder; add regression pin (P3 harness item) |
| EffectCraft | Patch section (`lib/upstream_patches.py:1403` onward); borrows FilmCraft's MediaCodec stack; in-process downloads replace `curl` | Inherits FilmCraft items |
| DesignCraft | Generated shell only — no patch section, no adapter | **Unverified** (item 9) |
| FigCraft | Small patch section (`lib/upstream_patches.py:3404` onward); stale local checkout under `source/figcraft/` | No known open item |
| WordCraft | Large patch section (`lib/upstream_patches.py:514` onward) | Typing fixed in builder; whole-page re-render parked (see end) |
| SoundCraft | Generated shell only — no patch section, no adapter | **Unverified** (item 9) |
| DeckCraft | Ribbon relayout debounce (`lib/topbar_modifiers.sh`, commit [f45980c](https://github.com/MostafaXS1/artcraft-android/commit/f45980ca614e581f38eaa4c17c819d1775eae918) by MethDealer (2026-12-10)); fonts/presenter patches | Fixed in builder; anchor-fragile (item 2) |
| CadCraft | Patch section (`lib/upstream_patches.py:345` onward): fonts only | No perf patch; kernel/viewport perf untouched (**unverified beyond fonts**) |
| GridCraft | Patch section (`lib/upstream_patches.py:418` onward): UI scale + fonts | No perf patch beyond shell (**unverified beyond fonts**) |
| MaterialCraft | Idle cook-loop stop (`lib/upstream_patches.py:3728` onward) | Mitigated in builder; root cause upstream (item 7) |
| TextureCraft | Idle repaint clamps (`lib/upstream_patches.py:3750` onward) | Mitigated in builder; root cause upstream (item 7) |
| AniCraft | Adapter + caps (`lib/upstream_patches.py:3842` onward) | Mitigated; startup heap root cause open (item 1) |
| SolidCraft | Adapter + patch section (`lib/upstream_patches.py:3499` onward) | IME poll open (item 3); TLS/stack mitigations in place (items 7, 8) |

Shared shell (all generated apps): SAF `SaveMirror` throttled to 500 ms scans
(`templates/android/saf_bridge.rs:592`), intent watcher thread waking only on
pending files (`lib/launcher_generator.py`, `watch_incoming`), wake-based IME
(pinned by `test/test_typing_latency_and_ime.py`), GL-first GPU selection
(`templates/android/gpu_fallback.rs:108`, commit [2de7a63](https://github.com/MostafaXS1/artcraft-android/commit/2de7a634bcb5817509c6988f3dea996d56a77767) by MethDealer (2026-12-13)).

## Actionable items

### P1 — AniCraft startup heap growth: mitigated, root cause still upstream

- **Evidence:** `lib/upstream_patches.py:3842` section — desktop budgets
  (768 MB render cache + 512 MB history) pushed the process over the device
  limit within seconds; at launch `tiles_for` can request thousands of visible
  tiles (stage zoom × pixels-per-point) and the LRU never evicts because every
  key is in the keep set, so textures accumulate without bound. Commit
  [7b05123](https://github.com/MostafaXS1/artcraft-android/commit/7b05123fb5c8f6b46cb569e5aa0a4cbe105333f7) by MethDealer (2026-12-11) bounded jobs (192, centre-first),
  prefetch (64), and hard-capped the texture list. Forcing the CPU stage
  renderer was tried and dropped as ineffective — commit
  [9a67861](https://github.com/MostafaXS1/artcraft-android/commit/9a67861b8278a9290f19766a766c1795553e652d) by MethDealer (2026-12-11).
- **Impact:** caps keep the app alive, but launch still does churny tile work
  sized for desktop; on low-RAM devices this is the difference between smooth
  start and LMK pressure.
- **Action:** allocation tracing on device (the temporary logging used before
  was removed, per the patch comment) to find the retention that survives the
  caps; then an upstream issue against AniCraft's `tiles_for`/keep-set logic
  with the trace attached.
- **Verify:** cold-start RSS + time-to-first-interactive on a ≤4 GB RAM device,
  before/after.

### P1 — Perf patches fail silently when upstream drifts (systemic)

- **Status 2026-12-18 (later, working tree):** dead LightCraft meminfo patch moved into the live LightCraft branch (dead `elif` removed); `fix()` now records anchor misses for files that exist (absent files and already-applied patches stay silent), reports them on stderr at end of run, and `ARTCRAFT_PATCH_STRICT=1` exits 1 on any miss. Pinned by `test_lightcraft_android_meminfo_patch_applies` and `test_patch_anchor_drift_is_reported_and_strict_mode_fails` in `test/test_upstream_patches.py` (26/26 pass). Remaining: flipping strict mode on in CI per app once real-tree miss noise is triaged.

- **Evidence:** `fix()` / `fix_all()` at `lib/upstream_patches.py:32` and
  `lib/upstream_patches.py:45` return `False` when an anchor is missing,
  already-fixed, or ambiguous; only successes are printed (end of file).
  Precedents: FilmCraft's texture-pool patch was half-applied against v0.21.0
  and backed out — commit [f52d8b1](https://github.com/MostafaXS1/artcraft-android/commit/f52d8b1c9fb88de0e05c43a46b08c5011fa14cb0) by MostafaXS1 (2026-11-29); SubCraft's viewport clamp silently
  stopped matching after an upstream refactor (CHANGELOG v39 entry).
- **Concrete dead patch found in this audit:** the second
  `elif app == "lightcraft"` block at `lib/upstream_patches.py:3321` is
  unreachable (the live LightCraft branch at `lib/upstream_patches.py:1170`
  matches first), so LightCraft's `engine/memory.rs` Android-meminfo patch
  never runs. PhotoCraft has the same fix live
  (`lib/upstream_patches.py:134`); without it, `gpu_canvas` can assume 16 GB
  RAM / 4 GB GPU budgets on Android — the exact OOM mode PhotoCraft had.
- **Action:**
  1. Move the dead meminfo fix into the live LightCraft section; confirm the
     upstream path still exists (`crates/engine/src/memory.rs` vs
     `engine-core`).
  2. Make `fix()` record misses and print a per-app "patch did not apply"
     report; fail CI for a curated list of perf-critical anchors (LightCraft
     draft caps, DeckCraft debounce, MaterialCraft/TextureCraft idle stops,
     FilmCraft caps, AniCraft caps).
  3. Extend `test/test_upstream_patches.py` pins beyond the current few
     (PhotoCraft memory, DeckCraft/WordCraft/EffectCraft v0.7.4 batch,
     FilmCraft platform/Rayon).
- **Verify:** `test/test_upstream_patches.py` green; a deliberately broken
  anchor fails the run loudly in a scratch tree.

### P1 — SolidCraft: 16 ms IME repaint poll + per-frame JNI poll loop

- **Status 2026-12-18 (later, working tree):** `SolidCraftActivity.wakeNativeLoop()` now returns right after `ArtCraftIme.wake()` (synthetic-key fallback kept only when the native wake is unavailable), matching the shared templates; the injected 16 ms `request_repaint_after` poll was removed from `adapters/solidcraft/prepare.sh` (per-frame queue drain kept — wake-driven frames run it per commit). Pinned by `test_solidcraft_ime_is_wake_driven_without_repaint_poll`. Still needs an on-device typing-latency/idle-CPU check before release.

- **Evidence:** `adapters/solidcraft/prepare.sh:117` injects
  `request_repaint_after(16ms)` whenever IME is allowed, and
  `adapters/solidcraft/prepare.sh:47` polls `pollIme` over JNI per frame into a
  fresh `Vec<String>`. The rest of the suite fixed this class of bug with the
  wake-based `ArtCraftIme` mechanism (pinned in
  `test/test_typing_latency_and_ime.py`); SolidCraft's vendored egui-winit copy
  still uses the old polling pattern.
- **Impact:** while the soft keyboard is up, SolidCraft renders a continuous
  60 fps loop and does a JNI attach + string allocations every frame — pure
  battery/CPU cost, worst on exactly the input-heavy flows CAD work consists of.
- **Action:** port the wake-based IME path into SolidCraft's vendored
  egui-winit (same `wakeNativeLoop` shape as `templates/android/SafActivity.java`);
  delete the 16 ms poll and the per-frame JNI loop.
- **Verify:** idle CPU (Perfetto/`simpleperf`) with keyboard open and closed;
  typing-latency regression test extended to SolidCraft's injected code.

### P1 — FilmCraft: export-path perf unverified; texture pool dropped

- **Status 2026-12-18 (later, working tree):** `plane_pool` re-landed against current upstream main (verified by applying `lib/upstream_patches.py` to a fresh upstream checkout: all pool anchors apply; `rustfmt --edition 2024` parses clean). The re-land keeps `plane_texture`'s signature (delegates to a tracked `plane_texture_owned`), tracks owned textures at all five `Uploaded` construction sites (Yuv16 planes stay untracked), and recycles on eviction in patch 9. Pinned by `test_filmcraft_plane_pool_patch`. Still open: on-device export baseline (1:1 and downscaled) and a cargo type-check in CI — the fixture/rustfmt checks here are textual, not a compile. Also removed 2026-12-18: the superseded `render_export_rgba8` injection and the first whole-match pool block (both missed on current main; upstream ships `render_export_rgba8_prepared/_texture` and nothing calls the old name). Remaining drift on current main: 13 patch misses (export_renderer 4, export registry 3, pipeline 2, job 2, biplanar 1) around upstream's refactored surface/export path — needs a dedicated re-anchor pass, tracked here as follow-up. Re-anchor pass done 2026-12-18: export_renderer x4, pipeline field, job status + make_venc/variant chains (record_miss=False + single miss per chain), biplanar chroma_stride; fast-rgba8 dispatch deleted (upstream `frame_for_encoder` superseded it). Verified on a fresh upstream checkout: 0 misses including under `ARTCRAFT_PATCH_STRICT=1`; `cargo check -p filmcraft-gpu -p filmcraft-export` passes (one dead-code warning). 2026-12-19: CI built the v0.21.1 stable tag and half-applied the main-only anchors (filmcraft APK failed); the affected patches now carry dual-shape variants (main + v0.21.1: ExportRenderer struct/constructor/SHARED tuple, plane_texture without plane_uploads, single-line Done-in status; NV12 site stays optional) — verified zero misses and a clean cargo check on a fresh v0.21.1 clone. On-device export baseline still open.

- **Evidence:** the builder's FilmCraft section (`lib/upstream_patches.py:1832`
  onward) installs the MediaCodec/surface export path (numbered patches 0–17:
  decoder/encoder registration, surface rendering, NEON de-interleave) and the
  Android caps at `lib/upstream_patches.py:2146` onward (single GPU renderer,
  upload cache 24→4, in-flight budget 512 MB→64 MB, batch→2, GOP cache
  384→96 MiB). The `plane_pool` texture-recycling optimization was backed out
  for v0.21.0 after a half-applied patch — commit
  [f52d8b1](https://github.com/MostafaXS1/artcraft-android/commit/f52d8b1c9fb88de0e05c43a46b08c5011fa14cb0) by MostafaXS1 (2026-11-29); `grep plane_pool lib/upstream_patches.py` is
  empty today. No reliable shipped export-time figures exist in the records
  relied on here: the optimization roadmap doc is outdated and excluded
  (see header), so both 1:1 and downscaled export throughput are *unverified*.
- **Impact:** unknown current export speed; without the pool, per-frame Vulkan
  texture allocation/upload churn is paid on every frame (per the dropped
  patch's own commit message, a "performance tweak (fewer Vulkan
  allocations)").
- **Action:** (a) establish a device baseline (1:1 and downscaled exports,
  stage timings from the export report log the patches already write);
  (b) re-land `plane_pool` cleanly against current upstream with a
  `test_upstream_patches.py` pin so it cannot half-apply silently again.
  Separately, decide the outdated roadmap doc's fate (update or delete) —
  maintainer call, not assumed here.
- **Verify:** baseline recorded on a documented device; pool re-land builds,
  pin test green, and export stage timings compared before/after.

### P2 — MaterialCraft / TextureCraft idle loops: patched, root cause is GL non-convergence

- **Evidence:** MaterialCraft cook self-retrigger (~670% CPU at idle) stopped
  at `lib/upstream_patches.py:3728`; TextureCraft TAA/warmup polls clamped to
  250 ms at `lib/upstream_patches.py:3750` — commits
  [2310b13](https://github.com/MostafaXS1/artcraft-android/commit/2310b1307c6e024d2ffee1f884266fec7837fe90),
  [1244872](https://github.com/MostafaXS1/artcraft-android/commit/1244872c94b2e60c692225b30a4d3e543161cdae),
  and [00267bb](https://github.com/MostafaXS1/artcraft-android/commit/00267bb929b37332730de9b6737b7e8dd1815390)
  by MethDealer (2026-12-13). Both root causes are "never converges/completes
  on the Android GL driver" — a consequence of the suite-wide GL default
  (commit [2de7a63](https://github.com/MostafaXS1/artcraft-android/commit/2de7a634bcb5817509c6988f3dea996d56a77767) by MethDealer (2026-12-13)).
- **Action:** file upstream issues with device traces (TAA accumulation and
  material warmup never settling under GL); if any app is re-enabled on Vulkan
  per-device, re-measure idle CPU first — the 250 ms clamps assume GL.
- **Verify:** idle CPU per app on Adreno and Mali/PowerVR devices.

### P2 — Generated-shell texture cap sends >8192 px documents to the CPU compositor

- **Evidence:** both generated shell templates cap
  `max_texture_dimension_2d` at 8192 (`lib/launcher_generator.py:6171` and
  `lib/launcher_generator.py:6267`) and set
  `desired_maximum_frame_latency = Some(1)` (`lib/launcher_generator.py:6154`);
  the adjacent comment admits documents wider/taller than the cap fall to the
  CPU compositor. (Custom adapters such as PhotoCraft size from the device and
  are not affected.) The stale "Vulkan first" comment at
  `lib/launcher_generator.py:6151` also contradicts the GL-first
  `configure_wgpu` actually called — fix the comment while/aside from this.
- **Action:** raise the cap to the adapter-reported maximum when the device
  supports more (as the adapters do), or document per-app the ceiling and its
  repaint cost.
- **Verify:** repaint frame time on a >8192 px document in one generated-shell
  app (e.g. FigCraft) before/after.

### P2 — SolidCraft: wasmtime bypass and kernel thread stacks need verification

- **Status 2026-12-18 (later):** verified against a fresh upstream SolidCraft checkout. Upstream now sets stacks itself: `kernel-solidcore/src/par.rs` defines `KERNEL_STACK` (8 MiB) used by `kernel_thread()` and its Rayon pools, and `ui-egui/src/worker.rs` has `spawn_with_main_stack`. Our three forced-stack patches still apply (the open-meshing anchor had drifted with a `!browser` guard — caught by miss-reporting and updated). One gap found and patched: `kernel-solidcore/src/hlr.rs` scoped workers used the default stack; they now use `crate::par::kernel_thread`. Wasmtime stubs verified clean: `plugin_screens.rs` propagates the stub error once at screen start (`screen_thread_stack_bytes` → `?`), so `tick` never runs — feature unavailable on Android, but no per-frame error churn.

- **Evidence:** `lib/upstream_patches.py:3500` onward replaces the wasmtime JIT
  screen runtime with stubs that return a `Trap` error — plugins' screens
  simply error on Android (correctness/feature item, but check the UI doesn't
  retry `tick()` per frame and churn errors). The 8 MiB stack patches at
  `lib/upstream_patches.py:3570` cover three `thread::Builder` sites
  (`file-load`, `file-load-picture`, `open-meshing`); upstream Rayon pools
  (`crates/kernel/src/par.rs`) are not patched — their stack size on Bionic is
  **unverified**.
- **Action:** confirm how often the screen `tick` error path fires in the UI;
  check Rayon's configured stack size for SolidCore's recursive B-Rep code and
  patch the pool builder if it inherits Bionic's 1 MiB default.
- **Verify:** logcat error rate with a plugin screen open; load a deep-recursion
  model on device without stack-overflow abort.

### P3 — SolidCraft build profile clobber and TLS shim cost (minor, unmeasured)

- **Evidence:** `adapters/solidcraft/prepare.sh:251` replaces the whole
  `[profile.release]` with `opt-level = 2`, `lto = off`, `codegen-units = 1`
  (build-time cost; also clobbers any future upstream profile keys). The TLS
  shim (`adapters/solidcraft/tls_keys_wrap.c:7`, linked from
  `adapters/solidcraft/build.rs`) multiplexes 700+ `thread_local!` statics onto
  one Bionic key (128-key limit) — necessary, but every access now goes through
  bounds-checked array indexing; commit
  [9d5f2fe](https://github.com/MostafaXS1/artcraft-android/commit/9d5f2feac63adfcbb3908bb1ee58ae964f14bc9d) by MethDealer (2026-11-23) capped build jobs to 2 for the same OOM reason.
- **Action:** narrow the profile rewrite to only the keys we must override;
  `simpleperf` a heavy recompute to confirm the TLS shim isn't hot; long-term,
  upstream should reduce `thread_local!` count.
- **Verify:** build wall-time; kernel recompute profile.

### P3 — No on-device performance regression harness; two apps unaudited

- **Evidence:** `test/` contains text-contract and unit tests only (no
  frame-time/idle-CPU checks); manual checklists live in
  `docs/testing.md`. SoundCraft and DesignCraft have no patch section and no
  adapter in this repo, so this audit could not assess their upstream perf
  behaviour. PdfCraft's idle font-loading fix (commit
  [28c0b10](https://github.com/MostafaXS1/artcraft-android/commit/28c0b101bc4888fe76048bd8a0b8ec4a81160010) by MethDealer (2026-12-06)) has no dedicated regression pin found.
- **Action:** add idle-CPU and cold-start checks to the manual device checklist
  per app (same device, scripted idle 30 s); smoke-audit SoundCraft (audio
  thread behaviour) and DesignCraft (page render) on device; add a pin test
  for the PdfCraft font-loading behaviour.
- **Verify:** checklist records per app; regressions caught in review.

## Already fixed in the builder (verified present in current code)

- **WordCraft typing:** synchronous caret-page render on Android
  (`lib/upstream_patches.py:763`, 4.0e6→12.0e6 px), caret animation off by
  default, font-catalog rescan on a worker thread gated by generation
  (`lib/upstream_patches.py:880` onward), no-alloc JSON hashing for cached
  format state.
- **PhotoCraft:** dock-resize no longer clones shortcut tables per pointer
  move ("tens of milliseconds per frame" per the patch comment at
  `lib/upstream_patches.py:62`); meminfo-driven RAM/GPU budgets
  (`lib/upstream_patches.py:107` onward, both engine paths); brush-cursor
  painting on canvas instead of native cursor upload.
- **LightCraft:** interactive drafts capped to 960 px / 0.35 CPU scale
  (was 80–150 ms per draft at full 2560 px; `lib/upstream_patches.py:1170`
  onward) — *subject to item 2's anchor check.*
- **DeckCraft:** ribbon spare-room relayout debounced to 100 ms (was ~77% of a
  core at idle) — commit [f45980c](https://github.com/MostafaXS1/artcraft-android/commit/f45980ca614e581f38eaa4c17c819d1775eae918) by MethDealer (2026-12-10).
- **FilmCraft UI:** caches/decoder release moved off the 2 s tick to
  background-only, decoder pool bounded — commits
  [079d78a](https://github.com/MostafaXS1/artcraft-android/commit/079d78a6ccc2c248bd8cbee7a3d35cf1b92260aa) by Afnankabiro (2026-11-13) and
  [83d7b19](https://github.com/MostafaXS1/artcraft-android/commit/83d7b19b007ea575cc62f317708c0c90212274f3) by Afnankabiro (2026-11-12).
- **PDFCraft:** idle lag from eager system-font loading fixed (commit
  [28c0b10](https://github.com/MostafaXS1/artcraft-android/commit/28c0b101bc4888fe76048bd8a0b8ec4a81160010) by MethDealer (2026-12-06); a regression pin is suggested in the P3 harness item above).
- **Suite-wide IME:** queued keyboard events wake the looper instead of
  waiting for the cursor-blink frame (was up to 0.5 s lag) — pinned by
  `test/test_typing_latency_and_ime.py`. SolidCraft is the remaining exception
  (item 3).

## Parked (per instruction — no action taken)

- **WordCraft whole-page CPU re-render:** issue
  [#1109](https://github.com/storytold/wordcraft/issues/1109) by @przemek-arch (2026-10-12) — "Perf: every edit and zoom step re-renders whole pages on the CPU"
  (OPEN, `storytold/wordcraft`). Work exists on
  `Afnankabiro:perf/1109-partial-render` (`Afnankabiro/wordcraft` fork) and
  depends on PR [#2760](https://github.com/storytold/craft-libs/pull/2760) by @Afnankabiro (2026-11-21) — "primitives/textures: allow background jobs and sources to return region updates"
  (OPEN, `storytold/craft-libs`). Neither is merged into its upstream `main`
  (verified by ancestor checks during this audit). Left untouched.

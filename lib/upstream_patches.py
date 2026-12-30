#!/usr/bin/env python3
"""Apply transient upstream compile error repairs for ArtCraft Android apps.

Upstream `main` branches are normally green, but temporary regressions can
occur. Each fix-up is guarded: it edits the checkout only while the broken text
is still present, and is a silent no-op once upstream repairs it, so nothing is
permanently forked.

Extracted from lib/build-common.sh as part of modularization (issue #73).
"""

from pathlib import Path
import os
import re
import sys

if len(sys.argv) < 4:
    print("Usage: upstream_patches.py <src> <app> <title>", file=sys.stderr)
    sys.exit(1)

src, app, title = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
ROOT = Path(__file__).resolve().parent.parent


def read(rel: str) -> str:
    """The text of `rel`, or `""` when the checkout does not have it (a partial fixture)."""
    try:
        return (src / rel).read_text(encoding="utf-8")
    except OSError:
        return ""


MISSED_PATCHES = []


def fix(rel: str, old: str, new: str, record_miss: bool = True) -> bool:
    """Replace the single `old` in `rel` with `new`, unless it is already gone or already fixed.

    A missing file is silent (partial checkouts, dual-path tries such as
    engine/engine-core). A file that exists but whose anchor is absent or
    ambiguous is recorded in MISSED_PATCHES and reported at the end, so an
    upstream drift that silently drops a repair (or a perf patch) is visible
    in the build log instead of vanishing. Anchor-variant chains pass
    record_miss=False per variant and record one miss themselves if no
    variant applies.
    """
    path = src / rel
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    if new in text:
        return False
    if old not in text or text.count(old) != 1:
        if record_miss:
            reason = "anchor absent" if old not in text else "anchor ambiguous"
            MISSED_PATCHES.append(f"{rel}: {reason}: {old[:70]!r}")
        return False
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    return True


def fix_all(rel: str, old: str, new: str) -> bool:
    """Replace all occurrences of `old` in `rel` with `new`, unless it is already gone."""
    path = src / rel
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    if old not in text:
        return False
    path.write_text(text.replace(old, new), encoding="utf-8")
    return True


def virtual_trackpad_toggle_rs(indent: str = "    ") -> str:
    """Self-contained Android-only off-by-default Settings toggle for the virtual trackpad."""
    lines = [
        '#[cfg(target_os = "android")]',
        "{",
        '    let vt_id = egui::Id::new("artcraft_virtual_trackpad_setting");',
        "    let mut vt_enabled = ui.ctx().data(|d| d.get_temp::<bool>(vt_id).unwrap_or(false));",
        "    if ui",
        '        .checkbox(&mut vt_enabled, "Virtual trackpad (floating TP button)")',
        '        .on_hover_text("Show a floating TP button for precise pointer control: drag moves, tap clicks, hold-drag selects.")',
        "        .changed()",
        "    {",
        "        ui.ctx().data_mut(|d| d.insert_temp(vt_id, vt_enabled));",
        "    }",
        "}",
    ]
    return "\n".join(f"{indent}{line}" for line in lines)


fixed = []
if app == "photocraft":
    # Resizing a dock writes its section every pointer move. `remember` clones the shortcut
    # tables and every section to decide what changed; on the phone that cost tens of
    # milliseconds per frame and made the divider lag behind the finger. Sections have their
    # own revisions and cannot change the catalog, so update just them.
    if fix(
        "crates/engine-core/src/prefs/store.rs",
        '    /// Revision of catalog-affecting preferences.\n'
        '    pub fn catalog_rev(&self) -> u64 {',
        '    /// Store remembered sections only: bumps the revision frontends persist on, and each\n'
        '    /// changed section\'s own revision, without cloning the shortcut tables for a change\n'
        '    /// they cannot affect.\n'
        '    pub fn remember_sections(&mut self, changed: impl IntoIterator<Item = (String, Value)>) {\n'
        '        self.rev = self.rev.wrapping_add(1);\n'
        '        for (key, value) in changed {\n'
        '            if self.values.sections.get(&key) == Some(&value) {\n'
        '                continue;\n'
        '            }\n'
        '            self.values.sections.insert(key.clone(), value);\n'
        '            let revision = self.section_revs.entry(key).or_default();\n'
        '            *revision = revision.wrapping_add(1);\n'
        '        }\n'
        '    }\n'
        '\n'
        '    /// Revision of catalog-affecting preferences.\n'
        '    pub fn catalog_rev(&self) -> u64 {',
    ):
        fixed.append("crates/engine-core/src/prefs/store.rs (section-only remember)")
    if fix(
        "crates/ui-egui/src/app/framework.rs",
        '            if !changed.is_empty() {\n'
        '                session.prefs.remember(|p| p.sections.extend(changed));\n'
        '            }',
        '            if !changed.is_empty() {\n'
        '                session.prefs.remember_sections(changed);\n'
        '            }',
    ):
        fixed.append("crates/ui-egui/src/app/framework.rs (section-only remember)")
    # "load each persisted preset set independently" added `export_presets` to the serialised
    # `Persisted` set and to its write path, but not to the read initialiser, so the crate no
    # longer compiles. Fill in the missing field; the code below it already reads it back.
    if fix(
        "crates/engine/src/presets/mod.rs",
        '            recent_documents: take(&mut m, "recent_documents"),\n',
        '            recent_documents: take(&mut m, "recent_documents"),\n'
        '            export_presets: take(&mut m, "export_presets"),\n',
    ):
        fixed.append("crates/engine/src/presets/mod.rs")
    if fix_all("crates/raster/src/memory/system.rs", '#[cfg(target_os = "linux")]', '#[cfg(any(target_os = "linux", target_os = "android"))]'):
        fixed.append("crates/raster/src/memory/system.rs (Android meminfo)")
    fix_all("crates/raster/src/memory/system.rs", '#[cfg(not(target_os = "linux"))]', '#[cfg(not(any(target_os = "linux", target_os = "android")))]')
    fix_all("crates/raster/src/memory/system.rs", '#[cfg(not(any(target_os = "linux", windows, target_os = "macos")))]', '#[cfg(not(any(target_os = "linux", target_os = "android", windows, target_os = "macos")))]')
    # Android's untrusted_app SELinux sandbox blocks reading /proc/self/cgroup and /sys/fs/cgroup,
    # causing `cgroup_limits` to return `CgroupLimits::Unreadable` (`available_ram = Some(0)`) and
    # hard-refuse opening files. Skip cgroup probing on Android so `/proc/meminfo` (or `UNKNOWN` if
    # unreadable) drives the budget instead of `Some(0)`.
    if fix(
        "crates/raster/src/memory/system.rs",
        '        let (cgroup_ram, cgroup_swap) = match cgroup_limits(proc_root, sys_root) {\n'
        '            CgroupLimits::NotConstrained => (None, None),\n'
        '            CgroupLimits::Limited { ram, swap } => (ram, swap),\n'
        '            CgroupLimits::Unreadable => return SystemMemory { available_ram: Some(0), swap_free: Some(0), commit_headroom: None, constraint_unreadable: true },\n'
        '        };',
        '        let (cgroup_ram, cgroup_swap) = if cfg!(target_os = "android") {\n'
        '            let _ = sys_root;\n'
        '            (None, None)\n'
        '        } else {\n'
        '            match cgroup_limits(proc_root, sys_root) {\n'
        '                CgroupLimits::NotConstrained => (None, None),\n'
        '                CgroupLimits::Limited { ram, swap } => (ram, swap),\n'
        '                CgroupLimits::Unreadable => return SystemMemory { available_ram: Some(0), swap_free: Some(0), commit_headroom: None, constraint_unreadable: true },\n'
        '            }\n'
        '        };',
    ):
        fixed.append("crates/raster/src/memory/system.rs (skip cgroup on Android)")
    # `detect_physical_memory` in engine/memory.rs gates `/proc/meminfo` on `target_os = "linux"`,
    # returning `None` on Android and causing `gpu_canvas` to assume 16 GB RAM (4 GB GPU budgets),
    # which can OOM mobile devices when opening/importing images. Read `/proc/meminfo` on Android too.
    # v0.24+ moved the engine crate to `crates/engine-core`, so try both locations; fix_all on a
    # missing path is a no-op.
    mem_applied = False
    for mem_rel in ("crates/engine/src/memory.rs", "crates/engine-core/src/memory.rs"):
        if fix_all(
            mem_rel,
            '#[cfg(target_os = "linux")]',
            '#[cfg(any(target_os = "linux", target_os = "android"))]',
        ):
            mem_applied = True
        fix_all(
            mem_rel,
            '#[cfg(not(any(target_os = "macos", target_os = "linux", target_os = "freebsd", windows)))]',
            '#[cfg(not(any(target_os = "macos", target_os = "linux", target_os = "android", target_os = "freebsd", windows)))]',
        )
    if mem_applied:
        fixed.append("crates/engine/src/memory.rs (Android physical_memory)")
    # The persistence flush below calls the preset-store extension; current main stopped
    # importing it in app.rs, so bring it into scope for the added calls.
    if fix(
        "crates/ui-egui/src/app.rs",
        "use super::services::{",
        "use photocraft_engine::preset_store::PresetStoreExt;\nuse super::services::{",
    ):
        fixed.append("crates/ui-egui/src/app.rs (PresetStoreExt import)")
    # If `GpuCanvas::composite` falls back to synchronous compositor creation (e.g. before
    # `start_compositor` finishes or without it), guard `try_new_with_format` with `catch_unwind`
    # just like `compositor_build.rs` does so a mobile GPU driver panic cannot crash the app.
    if fix(
        "crates/ui-egui/src/canvas/gpu_canvas.rs",
        '            None => match photocraft_gpu::Compositor::try_new_with_format(device, photocraft_gpu::Compositor::preferred_acc_format(&self.rs.adapter)) {\n'
        '                Ok(c) => c,\n'
        '                Err(e) => {\n'
        '                    // `render_path::note` logs it, once, as this document\'s reason.\n'
        '                    res.compositor_failed = Some(e.clone());\n'
        '                    return Err(e);\n'
        '                }\n'
        '            },',
        '            None => match std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {\n'
        '                photocraft_gpu::Compositor::try_new_with_format(device, photocraft_gpu::Compositor::preferred_acc_format(&self.rs.adapter))\n'
        '            })) {\n'
        '                Ok(Ok(c)) => c,\n'
        '                Ok(Err(e)) => {\n'
        '                    // `render_path::note` logs it, once, as this document\'s reason.\n'
        '                    res.compositor_failed = Some(e.clone());\n'
        '                    return Err(e);\n'
        '                }\n'
        '                Err(_) => {\n'
        '                    let e = photocraft_gpu::Unsupported("building the GPU compositor panicked".into());\n'
        '                    res.compositor_failed = Some(e.clone());\n'
        '                    return Err(e);\n'
        '                }\n'
        '            },',
    ):
        fixed.append("crates/ui-egui/src/canvas/gpu_canvas.rs (catch_unwind compositor init)")
    # Android's winit backend stubs out custom cursor bitmaps (`create_custom_cursor` and
    # `set_cursor` are no-ops), so uploading a native cursor image leaves only the system stylus dot
    # and skips painting the brush tip outline on the canvas. Paint tool cursors on canvas instead.
    if fix(
        "crates/ui-egui/src/canvas/tool_cursor.rs",
        '    cfg!(not(target_arch = "wasm32")) && ctx.viewport_id() == egui::ViewportId::ROOT && !scaled_wayland(ctx)',
        '    cfg!(not(any(target_arch = "wasm32", target_os = "android"))) && ctx.viewport_id() == egui::ViewportId::ROOT && !scaled_wayland(ctx)',
    ):
        fixed.append("crates/ui-egui/src/canvas/tool_cursor.rs (paint tool cursors on Android)")
    # `last_brush::persist` and `tool_memory::persist` run at the end of `ui_frame` after
    # `prefs_ui::tick` already ran in `logic_frame`. Request a repaint when they edit preferences
    # so the updated brush settings / tool options flush on the very next frame rather than waiting
    # for unrelated input.
    if fix(
        "crates/ui-egui/src/last_brush.rs",
        '    if !ctx.input(|i| i.pointer.any_down()) {\n'
        '        photocraft_engine::brush_cmds::remember_brush(&mut app.session);\n'
        '    }',
        '    if !ctx.input(|i| i.pointer.any_down()) {\n'
        '        let before = app.session.tools.brush_saved_rev;\n'
        '        photocraft_engine::brush_cmds::remember_brush(&mut app.session);\n'
        '        if app.session.tools.brush_saved_rev != before {\n'
        '            ctx.request_repaint();\n'
        '        }\n'
        '    }',
    ):
        fixed.append("crates/ui-egui/src/last_brush.rs (repaint after remember_brush)")
    if fix(
        "crates/ui-egui/src/tool_memory.rs",
        '    persist_brushes(app);\n'
        '    if app.prefs_rt.tool_options.as_ref() == Some(&app.ui.tool_options) {\n'
        '        return;\n'
        '    }\n'
        '    app.prefs_rt.tool_options = Some(app.ui.tool_options.clone());\n'
        '    let now = changed(&app.ui.tool_options);\n'
        '    if app.session.prefs().tool_options != now {\n'
        '        app.session.prefs.edit(|p| p.tool_options = now);\n'
        '    }',
        '    persist_brushes(app, ctx);\n'
        '    if app.prefs_rt.tool_options.as_ref() == Some(&app.ui.tool_options) {\n'
        '        return;\n'
        '    }\n'
        '    app.prefs_rt.tool_options = Some(app.ui.tool_options.clone());\n'
        '    let now = changed(&app.ui.tool_options);\n'
        '    if app.session.prefs().tool_options != now {\n'
        '        app.session.prefs.edit(|p| p.tool_options = now);\n'
        '        ctx.request_repaint();\n'
        '    }',
    ):
        fixed.append("crates/ui-egui/src/tool_memory.rs (repaint after tool_options edit)")
    if fix(
        "crates/ui-egui/src/tool_memory.rs",
        'fn persist_brushes(app: &mut PhotocraftApp) {\n'
        '    let (owner, brushes) = (saved_owner(app), &app.ui.tool_brushes);\n'
        '    if app.prefs_rt.tool_brushes.as_ref().is_some_and(|(o, b)| *o == owner && b == brushes) {\n'
        '        return;\n'
        '    }\n'
        '    let old = app.session.prefs().tool_brushes.get("brushes").and_then(Value::as_object).cloned().unwrap_or_default();\n'
        '    let mut saved = Map::new();\n'
        '    for (tool, brush) in brushes {\n'
        '        // The owner\'s brush is the session brush, remembered as `last_brush`.\n'
        '        if *tool == owner {\n'
        '            continue;\n'
        '        }\n'
        '        let Ok(Value::String(key)) = serde_json::to_value(tool) else { continue };\n'
        '        if let Some(v) = photocraft_engine::brush_cmds::remembered_settings(brush).or_else(|| old.get(&key).cloned()) {\n'
        '            saved.insert(key, v);\n'
        '        }\n'
        '    }\n'
        '    // Nothing to remember while the Brush owns the session brush and no other tool has its own.\n'
        '    let now = match serde_json::to_value(owner) {\n'
        '        Ok(o) if !saved.is_empty() || owner != Tool::Brush => json!({"owner": o, "brushes": saved}),\n'
        '        _ => Value::Null,\n'
        '    };\n'
        '    app.prefs_rt.tool_brushes = Some((owner, brushes.clone()));\n'
        '    if app.session.prefs().tool_brushes != now {\n'
        '        app.session.prefs.edit(|p| p.tool_brushes = now);\n'
        '    }',
        'fn persist_brushes(app: &mut PhotocraftApp, ctx: &egui::Context) {\n'
        '    let (owner, brushes) = (saved_owner(app), &app.ui.tool_brushes);\n'
        '    if app.prefs_rt.tool_brushes.as_ref().is_some_and(|(o, b)| *o == owner && b == brushes) {\n'
        '        return;\n'
        '    }\n'
        '    let old = app.session.prefs().tool_brushes.get("brushes").and_then(Value::as_object).cloned().unwrap_or_default();\n'
        '    let mut saved = Map::new();\n'
        '    for (tool, brush) in brushes {\n'
        '        // The owner\'s brush is the session brush, remembered as `last_brush`.\n'
        '        if *tool == owner {\n'
        '            continue;\n'
        '        }\n'
        '        let Ok(Value::String(key)) = serde_json::to_value(tool) else { continue };\n'
        '        if let Some(v) = photocraft_engine::brush_cmds::remembered_settings(brush).or_else(|| old.get(&key).cloned()) {\n'
        '            saved.insert(key, v);\n'
        '        }\n'
        '    }\n'
        '    // Nothing to remember while the Brush owns the session brush and no other tool has its own.\n'
        '    let now = match serde_json::to_value(owner) {\n'
        '        Ok(o) if !saved.is_empty() || owner != Tool::Brush => json!({"owner": o, "brushes": saved}),\n'
        '        _ => Value::Null,\n'
        '    };\n'
        '    app.prefs_rt.tool_brushes = Some((owner, brushes.clone()));\n'
        '    if app.session.prefs().tool_brushes != now {\n'
        '        app.session.prefs.edit(|p| p.tool_brushes = now);\n'
        '        ctx.request_repaint();\n'
        '    }',
    ):
        fixed.append("crates/ui-egui/src/tool_memory.rs (repaint after tool_brushes edit)")
    # Expose immediate state flushing so the Android shell can persist brush presets and
    # preferences on focus loss / pause before Android terminates the process.
    if fix(
        "crates/ui-egui/src/app.rs",
        'impl eframe::App for PhotocraftApp {\n'
        '    fn on_exit(&mut self) {\n',
        'impl PhotocraftApp {\n'
        '    /// Flush pending brush-preset store writes and tool/brush/preference state immediately.\n'
        '    pub fn flush_persistence(&mut self) {\n'
        '        self.session.sync_preset_store();\n'
        '        if let Err(err) = tool_memory::save_on_exit(self) {\n'
        '            log::warn!("Preferences: could not save the tool state: {err}");\n'
        '        }\n'
        '    }\n'
        '}\n'
        '\n'
        'impl eframe::App for PhotocraftApp {\n'
        '    fn on_exit(&mut self) {\n'
        '        self.session.sync_preset_store();\n',
    ):
        fixed.append("crates/ui-egui/src/app.rs (flush_persistence)")
    # Quick Export writes via engine atomic_write on disk, bypassing Services::write / Android SAF
    # commit. Route the exported bytes through app.services.write so SAF content:// documents get
    # the exported pixels instead of remaining 0 B on Android.
    if fix(
        "crates/ui-egui/src/dialogs/export_dialog.rs",
        'fn quick_export(app: &mut PhotocraftApp, p: Value) -> Result<Value, String> {\n'
        '    let r = app.run("file.export.quickExport", p)?;\n'
        '    let template = "Exported {path}";\n'
        '    app.ui.status = crate::i18n::fmt(tl!(template), &[("path", r["path"].as_str().unwrap_or_default())]);\n'
        '    Ok(r)\n'
        '}',
        'fn quick_export(app: &mut PhotocraftApp, p: Value) -> Result<Value, String> {\n'
        '    let r = app.run("file.export.quickExport", p)?;\n'
        '    if let Some(out) = r["path"].as_str().filter(|s| !s.is_empty())\n'
        '        && let Some(write) = app.services.write.as_mut()\n'
        '        && let Ok(bytes) = std::fs::read(out)\n'
        '    {\n'
        '        write(out, &bytes)?;\n'
        '    }\n'
        '    let template = "Exported {path}";\n'
        '    app.ui.status = crate::i18n::fmt(tl!(template), &[("path", r["path"].as_str().unwrap_or_default())]);\n'
        '    Ok(r)\n'
        '}',
    ):
        fixed.append("crates/ui-egui/src/dialogs/export_dialog.rs (SAF write on Quick Export)")
    # Keep layout versions stable across live colour/slider drags so dragging the colour picker,
    # sliders, or canvas does not cascade measure_run across docked panels, toolbar footer, or
    # options bars.
    if fix(
        "crates/ui-egui/src/panels/region_versions.rs",
        "pub(crate) fn show_panel(app: &mut PhotocraftApp, ui: &mut egui::Ui, id: &str) {\n"
        "    let version = panel(app, id);\n"
        "    let body = PanelBody { id, version, app };\n"
        "    let _ =\n"
        '        MemoView::new(("photocraft.panel", id), body, |body: &mut PanelBody<\'_>, ui: &mut egui::Ui| super::panel_docking::body(body.app, ui, body.id)).show(ui);\n'
        "}",
        "pub(crate) fn show_panel(app: &mut PhotocraftApp, ui: &mut egui::Ui, id: &str) {\n"
        "    let version = panel(app, id);\n"
        "    let layout = panel_layout(app, id);\n"
        "    let body = PanelBody { id, version, app };\n"
        "    let _ =\n"
        '        MemoView::new(("photocraft.panel", id), body, |body: &mut PanelBody<\'_>, ui: &mut egui::Ui| super::panel_docking::body(body.app, ui, body.id))\n'
        "            .layout_version(layout)\n"
        "            .show(ui);\n"
        "}",
    ):
        fixed.append("crates/ui-egui/src/panels/region_versions.rs (show_panel layout_version)")
    if fix(
        "crates/ui-egui/src/panels/region_versions.rs",
        "pub(crate) fn options_bar(app: &PhotocraftApp) -> u64 {\n"
        "    options_bar_of(app, crate::transform_tool::bar_key(app))\n"
        "}\n"
        "\n"
        "/// The layout version of the options bar ([`options_bar`] with the open Free Transform's [`bar_layout_key`] in place of\n"
        "/// its live box): a Free Transform drag changes the values of the bar's fields in every frame and not what the bar\n"
        "/// shows, so the bar keeps its layout through the drag instead of measuring itself again in every frame (#21698).\n"
        "///\n"
        "/// [`bar_layout_key`]: crate::transform_tool::bar_layout_key\n"
        "pub(crate) fn options_bar_layout(app: &PhotocraftApp) -> u64 {\n"
        "    options_bar_of(app, crate::transform_tool::bar_layout_key(app))\n"
        "}\n"
        "\n"
        "/// [`options_bar`] with `transform` as the open Free Transform's key.\n"
        "fn options_bar_of(app: &PhotocraftApp, transform: Option<u64>) -> u64 {",
        "pub(crate) fn options_bar(app: &PhotocraftApp) -> u64 {\n"
        "    options_bar_of(app, crate::transform_tool::bar_key(app), true)\n"
        "}\n"
        "\n"
        "/// The layout version of the options bar ([`options_bar`] with the open Free Transform's [`bar_layout_key`] in place of\n"
        "/// its live box): a Free Transform drag changes the values of the bar's fields in every frame and not what the bar\n"
        "/// shows, so the bar keeps its layout through the drag instead of measuring itself again in every frame (#21698).\n"
        "///\n"
        "/// [`bar_layout_key`]: crate::transform_tool::bar_layout_key\n"
        "pub(crate) fn options_bar_layout(app: &PhotocraftApp) -> u64 {\n"
        "    options_bar_of(app, crate::transform_tool::bar_layout_key(app), false)\n"
        "}\n"
        "\n"
        "/// [`options_bar`] with `transform` as the open Free Transform's key.\n"
        "fn options_bar_of(app: &PhotocraftApp, transform: Option<u64>, include_colours: bool) -> u64 {",
    ) and fix(
        "crates/ui-egui/src/panels/region_versions.rs",
        "    version(app, (bar_view(app), sessions, shown, brush(app), colours(app), gesture, paths, right_end, app.session.prefs().workspace.narrow_options_bar()))",
        "    let c = include_colours.then(|| colours(app));\n"
        "    version(app, (bar_view(app), sessions, shown, brush(app), c, gesture, paths, right_end, app.session.prefs().workspace.narrow_options_bar()))",
    ):
        fixed.append("crates/ui-egui/src/panels/region_versions.rs (options_bar_layout excludes colours)")
    if fix(
        "crates/ui-egui/src/panels/region_versions.rs",
        "pub(crate) fn toolbar_footer(app: &PhotocraftApp) -> u64 {\n"
        "    let quick_mask = super::toolbar::QuickMaskState::of(app);\n"
        "    let place = (app.session.active().is_some(), app.services.files.is_some(), crate::menus::is_enabled(app, super::toolbar::PLACE_IMAGE));\n"
        "    chrome(app, (colours(app), quick_mask, app.ui.view.screen_mode, place))\n"
        "}",
        "pub(crate) fn toolbar_footer(app: &PhotocraftApp) -> u64 {\n"
        "    toolbar_footer_of(app, true)\n"
        "}\n"
        "\n"
        "pub(crate) fn toolbar_footer_layout(app: &PhotocraftApp) -> u64 {\n"
        "    toolbar_footer_of(app, false)\n"
        "}\n"
        "\n"
        "fn toolbar_footer_of(app: &PhotocraftApp, include_colours: bool) -> u64 {\n"
        "    let quick_mask = super::toolbar::QuickMaskState::of(app);\n"
        "    let place = (app.session.active().is_some(), app.services.files.is_some(), crate::menus::is_enabled(app, super::toolbar::PLACE_IMAGE));\n"
        "    chrome(app, (include_colours.then(|| colours(app)), quick_mask, app.ui.view.screen_mode, place))\n"
        "}",
    ):
        fixed.append("crates/ui-egui/src/panels/region_versions.rs (toolbar_footer_layout)")
    footer_layout_fn = (
        "toolbar_footer_layout"
        if "fn toolbar_footer_layout(" in read("crates/ui-egui/src/panels/region_versions.rs")
        else "toolbar_footer"
    )
    if fix(
        "crates/ui-egui/src/panels/toolbar.rs",
        '    let version = super::region_versions::toolbar_footer(app);\n'
        '    let props = FooterProps { version, columns: rail.columns, measuring, app };\n'
        '    let _ = MemoView::new("photocraft.toolbar_footer", props, |props: &mut FooterProps<\'_>, ui: &mut egui::Ui| {\n'
        '        footer_now(props.app, ui, props.columns, props.measuring)\n'
        '    })\n'
        '    .show(ui);',
        '    let version = super::region_versions::toolbar_footer(app);\n'
        f'    let layout_key = craft::ui::contract::MemoKey::of(&(super::region_versions::{footer_layout_fn}(app), rail.columns, measuring));\n'
        '    let layout = (layout_key as u64) ^ ((layout_key >> 64) as u64);\n'
        '    let props = FooterProps { version, columns: rail.columns, measuring, app };\n'
        '    let _ = MemoView::new("photocraft.toolbar_footer", props, |props: &mut FooterProps<\'_>, ui: &mut egui::Ui| {\n'
        '        footer_now(props.app, ui, props.columns, props.measuring)\n'
        '    })\n'
        '    .layout_version(layout)\n'
        '    .show(ui);',
    ):
        fixed.append(f"crates/ui-egui/src/panels/toolbar.rs (toolbar_footer layout_version via {footer_layout_fn})")
    if fix(
        "crates/ui-egui/src/panels/region_versions.rs",
        "pub(crate) fn panel(app: &PhotocraftApp, id: &str) -> u64 {\n"
        "    match id {",
        "pub(crate) fn panel(app: &PhotocraftApp, id: &str) -> u64 {\n"
        "    panel_of(app, id, true)\n"
        "}\n"
        "\n"
        "pub(crate) fn panel_layout(app: &PhotocraftApp, id: &str) -> u64 {\n"
        "    panel_of(app, id, false)\n"
        "}\n"
        "\n"
        "fn panel_of(app: &PhotocraftApp, id: &str, include_colours: bool) -> u64 {\n"
        "    let c = || include_colours.then(|| colours(app));\n"
        "    match id {",
    ) and fix(
        "crates/ui-egui/src/panels/region_versions.rs",
        '        "properties" => version(\n'
        '            app,\n'
        '            (crate::color_picker_ui::window_picker_state(app, PickWindow::Properties), colours(app), text_target(app), crate::type_tool::families_key()),\n'
        '        ),\n'
        '        "brushSettings" | "brushes" => version(app, brush(app)),\n'
        '        "histogram" => version(app, (adjustment_preview(app), histograms(app))),\n'
        '        "character" => version(app, (colours(app), type_defaults(app), text_target(app), crate::type_tool::families_key())),\n'
        '        "paragraph" => version(app, (type_defaults(app), text_target(app))),\n'
        '        "glyphs" => version(app, (text_target(app), crate::type_tool::families_key())),\n'
        '        "color" | "swatches" | "gradients" | "gradientEditor" => version(app, colours(app)),',
        '        "properties" => version(\n'
        '            app,\n'
        '            (crate::color_picker_ui::window_picker_state(app, PickWindow::Properties), c(), text_target(app), crate::type_tool::families_key()),\n'
        '        ),\n'
        '        "brushSettings" | "brushes" => version(app, brush(app)),\n'
        '        "histogram" => version(app, (adjustment_preview(app), histograms(app))),\n'
        '        "character" => version(app, (c(), type_defaults(app), text_target(app), crate::type_tool::families_key())),\n'
        '        "paragraph" => version(app, (type_defaults(app), text_target(app))),\n'
        '        "glyphs" => version(app, (text_target(app), crate::type_tool::families_key())),\n'
        '        "color" | "swatches" | "gradients" | "gradientEditor" => version(app, c()),',
    ):
        fixed.append("crates/ui-egui/src/panels/region_versions.rs (panel_layout excludes live colours)")
    if fix(
        "crates/ui-egui/src/panels/options_bar/paint.rs",
        '    let _ = MemoView::new("paint-members", props, paint_view).show(ui);',
        '    let layout_key = craft::ui::contract::MemoKey::of(&(props.tool, &props.eraser, props.threshold));\n'
        '    let layout = (layout_key as u64) ^ ((layout_key >> 64) as u64);\n'
        '    let _ = MemoView::new("paint-members", props, paint_view).layout_version(layout).show(ui);',
    ):
        fixed.append("crates/ui-egui/src/panels/options_bar/paint.rs (paint-members layout_version)")
    # On Android GLES, wgpu-hal's single AdapterContext mutex panics ("Could not lock adapter
    # context") if background Rayon threads compile shaders concurrently with the UI thread.
    # Initialize the GPU compositor lazily on the UI thread instead so GPU Rendering activates
    # without background GLES contention.
    if fix(
        "crates/ui-egui/src/canvas/gpu_canvas/compositor_build.rs",
        "pub(super) fn start(device: &eframe::wgpu::Device, format: eframe::wgpu::TextureFormat, ctx: &egui::Context, slot: &Slot, completion: &Completion) {\n"
        "    let mut state = slot.lock().unwrap_or_else(std::sync::PoisonError::into_inner);\n"
        "    if !matches!(*state, BuildState::NotStarted) {\n"
        "        return;\n"
        "    }",
        "pub(super) fn start(device: &eframe::wgpu::Device, format: eframe::wgpu::TextureFormat, ctx: &egui::Context, slot: &Slot, completion: &Completion) {\n"
        "    let mut state = slot.lock().unwrap_or_else(std::sync::PoisonError::into_inner);\n"
        "    if !matches!(*state, BuildState::NotStarted) {\n"
        "        return;\n"
        "    }\n"
        '    #[cfg(target_os = "android")]\n'
        "    {\n"
        "        match std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {\n"
        "            photocraft_gpu::Compositor::try_new_with_format(device, format)\n"
        "        })) {\n"
        "            Ok(Ok(comp)) => {\n"
        "                *state = BuildState::Ready(Box::new(comp));\n"
        "                *completion.lock().unwrap_or_else(std::sync::PoisonError::into_inner) = Some(Ok(()));\n"
        "            }\n"
        "            Ok(Err(error)) => {\n"
        "                let msg = error.to_string();\n"
        "                *state = BuildState::Failed(error);\n"
        "                *completion.lock().unwrap_or_else(std::sync::PoisonError::into_inner) = Some(Err((msg, false)));\n"
        "            }\n"
        "            Err(_) => {\n"
        '                let msg = "building the GPU compositor panicked".to_owned();\n'
        "                *state = BuildState::Failed(photocraft_gpu::Unsupported(msg.clone()));\n"
        "                *completion.lock().unwrap_or_else(std::sync::PoisonError::into_inner) = Some(Err((msg, false)));\n"
        "            }\n"
        "        }\n"
        "        return;\n"
        "    }",
    ):
        fixed.append("crates/ui-egui/src/canvas/gpu_canvas/compositor_build.rs (single-thread GLES compositor init on Android)")
    # Edit › Preferences › General: off-by-default toggle for the Android virtual trackpad.
    if fix(
        "crates/ui-egui/src/prefs/prefs_ui/custom_rows.rs",
        "            RESET_WARNING_DIALOGS_ROW => {\n"
        '                if Button::new(tl!("Reset All Warning Dialogs")).show(ui).clicked() {\n'
        "                    ui.data_mut(|data| data.insert_temp(reset_warning_dialogs_id(), true));\n"
        "                }\n"
        "            }\n",
        "            RESET_WARNING_DIALOGS_ROW => {\n"
        '                if Button::new(tl!("Reset All Warning Dialogs")).show(ui).clicked() {\n'
        "                    ui.data_mut(|data| data.insert_temp(reset_warning_dialogs_id(), true));\n"
        "                }\n"
        + virtual_trackpad_toggle_rs("                ")
        + "\n"
        "            }\n",
    ):
        fixed.append("crates/ui-egui/src/prefs/prefs_ui/custom_rows.rs (Android virtual trackpad toggle)")
    # PhotoCraft v0.24.6 pads layer tagged blocks to 2 bytes (`len % 2 == 1`), causing Photopea
    # ("wrong signature") and Photoshop to reject exported PSDs (#298 / upstream #15944).
    # Backport upstream's 4-byte `align_layer_block` (updating `shmd`'s trailing item length)
    # and PR #34445's depth-specific merged-transparency marker rewrite (`Mt16`/`Mt32` -> `Mtrn`).
    if fix(
        "crates/io/src/psd_export.rs",
        "        // Layer-level blocks keep their pad byte inside the length, as Photoshop writes them:\n"
        "        // readers such as psd-tools do not skip a pad after an odd length, so a regenerated\n"
        "        // odd-length `lfx2` misaligned every block after it (#200).\n"
        "        for b in &mut blocks {\n"
        "            if b.data.len() % 2 == 1 && b.padding.is_none() {\n"
        "                b.data.push(0);\n"
        "            }\n"
        "        }",
        "        // Photoshop and Photopea count four-byte alignment padding in a layer block's length\n"
        "        // (#298 / upstream #15944); padding only to 2 bytes misaligns later blocks.\n"
        "        for b in &mut blocks {\n"
        "            if b.padding.is_none() {\n"
        "                let size = b.data.len();\n"
        "                let aligned = size.next_multiple_of(4);\n"
        "                if size != aligned {\n"
        "                    if b.key == *b\"shmd\" {\n"
        "                        if let Ok(items) = craft_psd::metadata::parse_shmd(&b.data) {\n"
        "                            if let Some(last) = items.last() {\n"
        "                                if let Ok(length) = u32::try_from(last.data.len() + (aligned - size)) {\n"
        "                                    let data_start = size - last.data.len();\n"
        "                                    b.data[data_start - 4..data_start].copy_from_slice(&length.to_be_bytes());\n"
        "                                }\n"
        "                            }\n"
        "                        }\n"
        "                    }\n"
        "                    b.data.resize(aligned, 0);\n"
        "                }\n"
        "            }\n"
        "        }",
    ):
        fixed.append("crates/io/src/psd_export.rs (4-byte layer block alignment for Photopea/Photoshop #298)")
    if fix(
        "crates/io/src/psd_export/document.rs",
        "        let block = global_block(sig, key, &data);\n"
        "        // A kept merged-transparency marker describes the opened file's composite. Over an opaque\n"
        "        // one it would make the first alpha channel read back as the transparency, and vanish.\n"
        "        if !has_alpha && block.is_merged_transparency_marker() {\n"
        "            continue;\n"
        "        }",
        "        // A kept merged-transparency marker describes the opened file's composite. Over an opaque\n"
        "        // one it would make the first alpha channel read back as the transparency, and vanish.\n"
        "        // Rewrite depth-specific markers (`Mt16`, `Mt32`) when saved at another depth (upstream #34445).\n"
        "        let mut block = global_block(sig, key, &data);\n"
        "        if block.is_merged_transparency_marker() {\n"
        "            if !has_alpha {\n"
        "                continue;\n"
        "            }\n"
        "            let wrong_depth = (key == *b\"Mt16\" && sample != SampleType::U16)\n"
        "                || (key == *b\"Mt32\" && sample != SampleType::F32);\n"
        "            if wrong_depth {\n"
        "                let saved = match sample {\n"
        "                    SampleType::U8 => *b\"Mtrn\",\n"
        "                    SampleType::U16 => *b\"Mt16\",\n"
        "                    SampleType::F32 => *b\"Mt32\",\n"
        "                };\n"
        "                block = global_block(sig, saved, &data);\n"
        "            }\n"
        "        }",
    ):
        fixed.append("crates/io/src/psd_export/document.rs (rewrite depth-specific merged transparency marker #298)")

    # Android performance: desktop defaults (8 GB Memory Usage, 70% History, 768 MB effect cache,
    # 512 MB GPU budgets, 512 MB prefix cache, half-a-core snapshot conversions) over-commit RAM on
    # phones and slow the UI with 8-16 scoped threads per page upload. Cap budgets and thread pools
    # on Android only; desktop/macOS/Windows behaviour and the host test expectations are unchanged.
    if fix(
        "crates/engine-core/src/prefs.rs",
        "/// [`Performance::memory_usage_mb`]'s default.\n"
        "pub const DEFAULT_MEMORY_USAGE_MB: u32 = 8192;\n",
        "/// [`Performance::memory_usage_mb`]'s default.\n"
        "#[cfg(target_os = \"android\")]\n"
        "pub const DEFAULT_MEMORY_USAGE_MB: u32 = 2048;\n"
        "#[cfg(not(target_os = \"android\"))]\n"
        "pub const DEFAULT_MEMORY_USAGE_MB: u32 = 8192;\n",
    ):
        fixed.append("crates/engine-core/src/prefs.rs (Android default Memory Usage 2 GB)")
    if fix(
        "crates/engine-core/src/prefs.rs",
        "        match ram.filter(|&r| r > 0) {\n"
        "            Some(ram) => {\n"
        "                let percent = u64::from(self.memory_usage_percent.unwrap_or(DEFAULT_MEMORY_USAGE_PERCENT).clamp(1, 95));\n"
        "                pref.min(usize::try_from(ram / 100 * percent).unwrap_or(usize::MAX))\n"
        "            }\n"
        "            None => pref,\n"
        "        }\n"
        "    }\n",
        "        let budget = match ram.filter(|&r| r > 0) {\n"
        "            Some(ram) => {\n"
        "                let percent = u64::from(self.memory_usage_percent.unwrap_or(DEFAULT_MEMORY_USAGE_PERCENT).clamp(1, 95));\n"
        "                pref.min(usize::try_from(ram / 100 * percent).unwrap_or(usize::MAX))\n"
        "            }\n"
        "            None => pref,\n"
        "        };\n"
        "        #[cfg(target_os = \"android\")]\n"
        "        {\n"
        "            budget.min(256 << 20)\n"
        "        }\n"
        "        #[cfg(not(target_os = \"android\"))]\n"
        "        {\n"
        "            budget\n"
        "        }\n"
        "    }\n",
    ):
        fixed.append("crates/engine-core/src/prefs.rs (Android History byte cap 256 MiB)")
    if fix(
        "crates/engine-core/src/prefs.rs",
        "            gpu_memory_mb: 0,\n"
        "            effect_cache_mb: 768,\n",
        "            gpu_memory_mb: 0,\n"
        "            effect_cache_mb: if cfg!(target_os = \"android\") { 192 } else { 768 },\n",
    ):
        fixed.append("crates/engine-core/src/prefs.rs (Android effect cache default 192 MB)")
    if fix(
        "crates/compose/src/prefix.rs",
        "#[cfg(not(target_arch = \"wasm32\"))]\n"
        "pub const PREFIX_CACHE_BYTES: u64 = 512 << 20;\n",
        "#[cfg(all(not(target_arch = \"wasm32\"), target_os = \"android\"))]\n"
        "pub const PREFIX_CACHE_BYTES: u64 = 96 << 20;\n"
        "#[cfg(all(not(target_arch = \"wasm32\"), not(target_os = \"android\")))]\n"
        "pub const PREFIX_CACHE_BYTES: u64 = 512 << 20;\n",
    ):
        fixed.append("crates/compose/src/prefix.rs (Android CPU prefix cache cap)")
    if fix(
        "crates/ui-egui/src/canvas/gpu_canvas/budget.rs",
        "/// Floor of the compositor's memory budget: enough for a viewport's pages of a dozen layers.\n"
        "pub const MIN_GPU_BUDGET: u64 = 512 << 20;\n",
        "/// Floor of the compositor's memory budget: enough for a viewport's pages of a dozen layers.\n"
        "#[cfg(target_os = \"android\")]\n"
        "pub const MIN_GPU_BUDGET: u64 = 128 << 20;\n"
        "#[cfg(not(target_os = \"android\"))]\n"
        "pub const MIN_GPU_BUDGET: u64 = 512 << 20;\n"
        "/// Ceiling of the compositor's and canvas's GPU budgets on mobile unified-memory GPUs.\n"
        "#[cfg(target_os = \"android\")]\n"
        "const MAX_GPU_BUDGET: u64 = 256 << 20;\n"
        "#[cfg(not(target_os = \"android\"))]\n"
        "const MAX_GPU_BUDGET: u64 = u64::MAX;\n",
    ):
        fixed.append("crates/ui-egui/src/canvas/gpu_canvas/budget.rs (Android GPU budget floor/ceiling)")
    if fix(
        "crates/ui-egui/src/canvas/gpu_canvas/budget.rs",
        "    if fixed > 0 {\n"
        "        return fixed.min(card).max(MIN_GPU_BUDGET);\n"
        "    }\n",
        "    if fixed > 0 {\n"
        "        return fixed.min(card).min(MAX_GPU_BUDGET).max(MIN_GPU_BUDGET);\n"
        "    }\n",
    ):
        fixed.append("crates/ui-egui/src/canvas/gpu_canvas/budget.rs (Android fixed GPU budget cap)")
    if fix(
        "crates/ui-egui/src/canvas/gpu_canvas/budget.rs",
        "    allowance.saturating_sub(charged).min(ram / 4).min(card).max(MIN_GPU_BUDGET)\n",
        "    allowance.saturating_sub(charged).min(ram / 4).min(card).max(MIN_GPU_BUDGET).min(MAX_GPU_BUDGET)\n",
    ):
        fixed.append("crates/ui-egui/src/canvas/gpu_canvas/budget.rs (Android compositor memory budget cap)")
    if fix(
        "crates/ui-egui/src/canvas/gpu_canvas/budget.rs",
        "    (ram.unwrap_or(16 << 30) / 4).min(vram.map_or(u64::MAX, vram_share)).max(MIN_GPU_BUDGET)\n",
        "    (ram.unwrap_or(16 << 30) / 4).min(vram.map_or(u64::MAX, vram_share)).max(MIN_GPU_BUDGET).min(MAX_GPU_BUDGET)\n",
    ):
        fixed.append("crates/ui-egui/src/canvas/gpu_canvas/budget.rs (Android canvas GPU budget cap)")
    if fix(
        "crates/ui-egui/src/canvas/gpu_canvas/texels.rs",
        "    #[cfg(not(target_arch = \"wasm32\"))]\n"
        "    if px.len() > 1 << 18 {\n"
        "        let threads = std::thread::available_parallelism().map_or(4, |n| n.get()).min(16);\n"
        "        let chunk = px.len().div_ceil(threads);\n"
        "        std::thread::scope(|s| {\n"
        "            for (src, dst) in px.chunks(chunk).zip(out.chunks_mut(chunk * bpp)) {\n"
        "                s.spawn(move || convert(src, dst));\n"
        "            }\n"
        "        });\n"
        "        return;\n"
        "    }\n",
        "    #[cfg(not(target_arch = \"wasm32\"))]\n"
        "    {\n"
        "        // Android: page uploads run on the UI thread; 8-16 freshly spawned threads per page\n"
        "        // cost more in contention/page faults than they save. Cap the pool and raise the\n"
        "        // parallel threshold.\n"
        "        let threshold = if cfg!(target_os = \"android\") { 1 << 20 } else { 1 << 18 };\n"
        "        if px.len() > threshold {\n"
        "            let max_threads = if cfg!(target_os = \"android\") { 4 } else { 16 };\n"
        "            let threads = std::thread::available_parallelism().map_or(4, |n| n.get()).min(max_threads);\n"
        "            if threads > 1 {\n"
        "                let chunk = px.len().div_ceil(threads);\n"
        "                std::thread::scope(|s| {\n"
        "                    for (src, dst) in px.chunks(chunk).zip(out.chunks_mut(chunk * bpp)) {\n"
        "                        s.spawn(move || convert(src, dst));\n"
        "                    }\n"
        "                });\n"
        "                return;\n"
        "            }\n"
        "        }\n"
        "    }\n",
    ):
        fixed.append("crates/ui-egui/src/canvas/gpu_canvas/texels.rs (Android page conversion thread cap)")
    if fix(
        "crates/ui-egui/src/canvas/move_ui.rs",
        "const LIVE_LIMIT: u64 = 512 << 20;\n",
        "#[cfg(target_os = \"android\")]\n"
        "const LIVE_LIMIT: u64 = 128 << 20;\n"
        "#[cfg(not(target_os = \"android\"))]\n"
        "const LIVE_LIMIT: u64 = 512 << 20;\n",
    ):
        fixed.append("crates/ui-egui/src/canvas/move_ui.rs (Android live move snapshot limit)")
    if fix(
        "crates/ui-egui/src/canvas/move_ui.rs",
        "        let n = std::thread::available_parallelism().map_or(2, |n| (n.get() / 2).max(1));\n",
        "        let n = std::thread::available_parallelism().map_or(2, |n| (n.get() / 2).max(1)).min(if cfg!(target_os = \"android\") { 4 } else { usize::MAX });\n",
    ):
        fixed.append("crates/ui-egui/src/canvas/move_ui.rs (Android snapshot pool cap)")
elif app == "cadcraft":
    # cadcraft's own crates/fonts/src/complex.rs was written against harfrust 0.14
    # (FontRef::from_index, ShaperData, UnicodeBuffer::push(u32, u32), shape()), but the
    # workspace pinned harfrust 0.12.0. Bump it to 0.14 so the fonts crate compiles.
    # egui/eframe/egui-wgpu stay at 0.37 (they are path deps to the vendored fork, the
    # "0.37" -> "0.36" patterns below never match path deps and are left as no-ops).
    for rel, old, new in [
        ("Cargo.toml", 'harfrust = "0.12.0"', 'harfrust = "0.12.0"'),
        ("Cargo.toml", 'harfrust = "0.13.3"', 'harfrust = "0.12.0"'),
        ("Cargo.toml", 'harfrust = "0.14.0"', 'harfrust = "0.12.0"'),
        ("Cargo.toml", 'harfrust = "0.15.0"', 'harfrust = "0.12.0"'),
        ("Cargo.toml", 'quick-xml = "0.42"', 'quick-xml = "0.41"'),
        ("crates/engine/Cargo.toml", 'rstar = { version = "0.13", default-features = false }', 'rstar = { version = "0.12", default-features = false }'),
        ("crates/engine/Cargo.toml", 'rstar = { version = "0.14", default-features = false }', 'rstar = { version = "0.12", default-features = false }'),
        ("crates/engine/Cargo.toml", 'rstar = { version = "0.15", default-features = false }', 'rstar = { version = "0.12", default-features = false }'),
    ]:
        if fix(rel, old, new):
            fixed.append(f"{rel} ({old} -> {new})")

    # Android has no /usr/share/fonts, and upstream's Chinese-interface check (theme::cjk_font)
    # only looks in desktop font folders, so Simplified Chinese always failed with "No Chinese
    # font is installed" even though Android ships Noto Sans CJK in /system/fonts. Look there,
    # and in the user's own Fonts folder (which the shell links into the app's font environment),
    # before giving up. (Ported from PR #157.)
    if fix(
        "crates/ui-egui/src/theme.rs",
        '                let candidates: &[&str] = if cfg!(target_os = "macos") {\n'
        '                    &["/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/STHeiti Light.ttc", "/System/Library/Fonts/Hiragino Sans GB.ttc"]\n',
        '                let candidates: &[&str] = if cfg!(target_os = "android") {\n'
        '                    &[\n'
        '                        "/storage/emulated/0/Fonts/NotoSansCJKsc-Regular.otf",\n'
        '                        "/sdcard/Fonts/NotoSansCJKsc-Regular.otf",\n'
        '                        "/system/fonts/NotoSansCJKsc-Regular.otf",\n'
        '                        "/system/fonts/NotoSansHans-Regular.otf",\n'
        '                        "/system/fonts/NotoSansCJK-Regular.ttc",\n'
        '                        "/system/fonts/DroidSansFallback.ttf",\n'
        '                    ]\n'
        '                } else if cfg!(target_os = "macos") {\n'
        '                    &["/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/STHeiti Light.ttc", "/System/Library/Fonts/Hiragino Sans GB.ttc"]\n',
    ):
        fixed.append("crates/ui-egui/src/theme.rs (Android CJK font paths)")

    # Fix rstar 0.12 API (locate_in_envelope_intersecting takes &T::Envelope)
    if fix(
        "crates/engine/src/spatial.rs",
        'self.tree.locate_in_envelope_intersecting(env)',
        'self.tree.locate_in_envelope_intersecting(&env)',
    ):
        fixed.append("crates/engine/src/spatial.rs (rstar API)")

    # Fix quick-xml into_inner() API (returns &[u8], which does not have .as_bytes())
    if fix_all(
        "crates/io/src/svg_read.rs",
        ".into_inner().as_bytes()",
        ".into_inner()",
    ):
        fixed.append("crates/io/src/svg_read.rs (quick-xml into_inner)")

    # Keep CADCraft's Options dialog inside narrow mobile screens and offer 50% scale
    # alongside the larger presets (options.rs already allows 0.5..=3.0).
    if fix(
        "crates/ui-egui/src/options/dialog.rs",
        "            ui.set_width(WIDTH);\n",
        "            ui.set_width((ctx.content_rect().width() - 24.0).clamp(260.0, WIDTH));\n",
    ):
        fixed.append("crates/ui-egui/src/options/dialog.rs (responsive width)")
    if fix(
        "crates/ui-egui/src/options/dialog.rs",
        "            for n in [75u16, 100, 125, 150, 175, 200, 250, 300] {\n",
        "            for n in [50u16, 75, 100, 125, 150, 175, 200, 250, 300] {\n",
    ):
        fixed.append("crates/ui-egui/src/options/dialog.rs (50% interface scale)")

    # The command line owns no keyboard focus (typing goes to it from anywhere), so egui never asks
    # for the IME itself: upstream publishes an IME request only while a prompt collects text. On
    # Android that request is what shows the soft keyboard, so tapping the command line to type a
    # command showed nothing while every other text box did (#175). A tap on the command line now
    # keeps the keyboard requested until the next press elsewhere (the drawing, a panel).
    if fix(
        "crates/ui-egui/src/cmdline.rs",
        "    if text_prompt {\n        enable_ime(app, ctx);\n",
        "    let android_typing = cfg!(target_os = \"android\")\n"
        "        && ctx.data(|d| d.get_temp::<bool>(egui::Id::new(\"artcraft_cmdline_soft_keyboard\")).unwrap_or(false));\n"
        "    if text_prompt || android_typing {\n        enable_ime(app, ctx);\n",
    ):
        fixed.append("crates/ui-egui/src/cmdline.rs (soft keyboard while typing a command)")
    if fix(
        "crates/ui-egui/src/cmdline.rs",
        '    let resp = ui.interact(z.all, ui.scope_id().with("cmdline"), Sense::click_and_drag());\n',
        '    let resp = ui.interact(z.all, ui.scope_id().with("cmdline"), Sense::click_and_drag());\n'
        '    if cfg!(target_os = "android") {\n'
        '        let typing = egui::Id::new("artcraft_cmdline_soft_keyboard");\n'
        '        if resp.clicked() {\n'
        '            ui.ctx().data_mut(|d| d.insert_temp(typing, true));\n'
        '        } else if ui.input(|i| i.pointer.any_pressed()) && !resp.contains_pointer() {\n'
        '            ui.ctx().data_mut(|d| d.insert_temp(typing, false));\n'
        '        }\n'
        '    }\n',
    ):
        fixed.append("crates/ui-egui/src/cmdline.rs (tap opens the soft keyboard)")

    # Android memory caps: big text/picture caches and per-image loaders otherwise size
    # themselves for desktop workstations (8 loaders, 64 MB text meshes, 2 GB Lisp strings).
    if fix(
        "crates/render/src/text.rs",
        "const MAX_CACHE_BYTES: usize = 64 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_CACHE_BYTES: usize = 24 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_CACHE_BYTES: usize = 64 << 20;\n",
    ):
        fixed.append("crates/render/src/text.rs (Android text mesh cache cap)")
    if fix(
        "crates/engine/src/cmd/image.rs",
        "    let processors = std::thread::available_parallelism().map(std::num::NonZero::get).unwrap_or(1);\n",
        "    let processors = std::thread::available_parallelism().map(std::num::NonZero::get).unwrap_or(1).min(if cfg!(target_os = \"android\") { 4 } else { usize::MAX });\n",
    ):
        fixed.append("crates/engine/src/cmd/image.rs (Android image loader cap)")
    if fix(
        "crates/engine/src/lisp/value.rs",
        "pub const STRING_BUDGET: u64 = 2 << 30;\n",
        "#[cfg(target_os = \"android\")]\npub const STRING_BUDGET: u64 = 512 << 20;\n#[cfg(not(target_os = \"android\"))]\npub const STRING_BUDGET: u64 = 2 << 30;\n",
    ):
        fixed.append("crates/engine/src/lisp/value.rs (Android Lisp string budget cap)")

elif app == "gridcraft":
    # Expose GridCraft's Interface size control inside File > Options > General alongside the View
    # ribbon control so Chromebook/tablet users looking in Options find it right away (#212).
    if fix(
        "crates/ui-egui/src/backstage/options.rs",
        '                for l in i18n::Language::for_picker() {\n'
        '                    if ui.selectable_label(l == lang, l.name()).clicked() {\n'
        '                        app.run_or_alert("app.language.set", json!({"language": l.code()}));\n'
        '                    }\n'
        '                }\n'
        '            })\n'
        '            .response\n'
        '            .labelled_by(label.id);\n'
        '        ui.end_row();\n'
        '    });\n'
        '}',
        '                for l in i18n::Language::for_picker() {\n'
        '                    if ui.selectable_label(l == lang, l.name()).clicked() {\n'
        '                        app.run_or_alert("app.language.set", json!({"language": l.code()}));\n'
        '                    }\n'
        '                }\n'
        '            })\n'
        '            .response\n'
        '            .labelled_by(label.id);\n'
        '        ui.end_row();\n'
        '        let label = ui.label(lang.tr("Interface size"));\n'
        '        let current = app.ui.interface_scale;\n'
        '        let scale_text = |v: u16| if v == 100 { lang.tr("Auto").to_string() } else { format!("{v}%") };\n'
        '        egui::ComboBox::from_id_salt("backstage_interface_size")\n'
        '            .width(160.0)\n'
        '            .selected_text(scale_text(current))\n'
        '            .show_ui(ui, |ui| {\n'
        '                for v in [100u16, 75, 90, 110, 125, 150, 175, 200] {\n'
        '                    if ui.selectable_label(v == current, scale_text(v)).clicked() {\n'
        '                        app.run_or_alert("view.interfaceScale", json!({"percent": v}));\n'
        '                    }\n'
        '                }\n'
        '            })\n'
        '            .response\n'
        '            .labelled_by(label.id);\n'
        '        ui.end_row();\n'
        '    });\n'
        '}',
    ):
        fixed.append("crates/ui-egui/src/backstage/options.rs (Interface size option)")
    # Ensure GridCraft discovers Android system fonts, shared storage Fonts folder,
    # and app-private fonts folders, matching DeckCraft and WordCraft.
    if fix(
        "crates/ui-egui/src/fonts.rs",
        '        } else {\n'
        '            dirs.extend(["/usr/share/fonts", "/usr/local/share/fonts", "/usr/share/fonts/TTF"].map(Into::into));\n'
        '            if let Some(h) = &home {\n'
        '                dirs.push(h.join(".fonts"));\n'
        '                dirs.push(h.join(".local/share/fonts"));\n'
        '            }\n'
        '        }',
        '        } else {\n'
        '            dirs.extend(["/usr/share/fonts", "/usr/local/share/fonts", "/usr/share/fonts/TTF", "/system/fonts", "/product/fonts", "/storage/emulated/0/Fonts", "/sdcard/Fonts"].map(Into::into));\n'
        '            if let Some(store) = std::env::var_os("CRAFT_FONT_STORE").map(PathBuf::from) {\n'
        '                dirs.push(store);\n'
        '            }\n'
        '            if let Some(cfg) = std::env::var_os("XDG_CONFIG_HOME").map(PathBuf::from) {\n'
        '                dirs.push(cfg.join("gridcraft/fonts"));\n'
        '                dirs.push(cfg.join("fonts"));\n'
        '            }\n'
        '            if let Some(h) = &home {\n'
        '                dirs.push(h.join(".fonts"));\n'
        '                dirs.push(h.join(".local/share/fonts"));\n'
        '            }\n'
        '        }',
    ):
        fixed.append("crates/ui-egui/src/fonts.rs (Android system and user font directories)")
    # File › Options › General: off-by-default toggle for the Android virtual trackpad.
    if fix(
        "crates/ui-egui/src/backstage/options.rs",
        "    let mut highlight_row = app.ui.highlight_active_row;\n"
        '    if ui.checkbox(&mut highlight_row, lang.tr("Highlight the active cell\'s row")).changed() {\n'
        '        app.run_or_alert("options.highlightActiveRow", json!({"on": highlight_row}));\n'
        "    }\n",
        "    let mut highlight_row = app.ui.highlight_active_row;\n"
        '    if ui.checkbox(&mut highlight_row, lang.tr("Highlight the active cell\'s row")).changed() {\n'
        '        app.run_or_alert("options.highlightActiveRow", json!({"on": highlight_row}));\n'
        "    }\n"
        + virtual_trackpad_toggle_rs("    ")
        + "\n",
    ):
        fixed.append("crates/ui-egui/src/backstage/options.rs (Android virtual trackpad toggle)")

    # Android memory caps for picture/undo caches (Workbook previews otherwise keep hundreds of
    # MB of decoded bitmaps, chart primitives and print picture pixels alongside the sheet).
    if fix(
        "crates/ui-egui/src/cell_pictures.rs",
        "const MAX_CACHE_BYTES: usize = 64 * 1024 * 1024;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_CACHE_BYTES: usize = 24 * 1024 * 1024;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_CACHE_BYTES: usize = 64 * 1024 * 1024;\n",
    ):
        fixed.append("crates/ui-egui/src/cell_pictures.rs (Android cell picture cache cap)")
    if fix(
        "crates/ui-egui/src/floating_pictures.rs",
        "const MAX_DECODE_BYTES: u64 = 512 * 1024 * 1024;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_DECODE_BYTES: u64 = 192 * 1024 * 1024;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_DECODE_BYTES: u64 = 512 * 1024 * 1024;\n",
    ):
        fixed.append("crates/ui-egui/src/floating_pictures.rs (Android floating picture decode cap)")
    if fix(
        "crates/ui-egui/src/floating_pictures.rs",
        "const MAX_CACHE_BYTES: usize = 128 * 1024 * 1024;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_CACHE_BYTES: usize = 48 * 1024 * 1024;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_CACHE_BYTES: usize = 128 * 1024 * 1024;\n",
    ):
        fixed.append("crates/ui-egui/src/floating_pictures.rs (Android floating picture cache cap)")
    if fix(
        "crates/ui-egui/src/chartcache.rs",
        "const MAX_BYTES: usize = 48 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_BYTES: usize = 16 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_BYTES: usize = 48 << 20;\n",
    ):
        fixed.append("crates/ui-egui/src/chartcache.rs (Android chart cache cap)")
    if fix(
        "crates/engine/src/cmd/print/objects.rs",
        "const MAX_PIC_CACHE_BYTES: u64 = 256 * 1024 * 1024;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_PIC_CACHE_BYTES: u64 = 64 * 1024 * 1024;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_PIC_CACHE_BYTES: u64 = 256 * 1024 * 1024;\n",
    ):
        fixed.append("crates/engine/src/cmd/print/objects.rs (Android print picture cache cap)")
    if fix(
        "crates/engine/src/lib.rs",
        "const UNDO_BYTES_LIMIT: usize = 128 * 1024 * 1024;\n",
        "#[cfg(target_os = \"android\")]\nconst UNDO_BYTES_LIMIT: usize = 64 * 1024 * 1024;\n#[cfg(not(target_os = \"android\"))]\nconst UNDO_BYTES_LIMIT: usize = 128 * 1024 * 1024;\n",
    ):
        fixed.append("crates/engine/src/lib.rs (Android undo byte budget cap)")

elif app == "diagramcraft":
    # DiagramCraft's system_dict_dirs() only defines branches for linux, macos, and windows.
    # On Android, none match, implicitly returning () and causing a type mismatch (expected Vec<PathBuf>).
    # Provide an empty fallback Vec<PathBuf> for Android.
    if fix(
        "crates/dc/src/spellcheck.rs",
        '    #[cfg(target_os = "macos")]\n'
        '    {\n'
        '        vec![PathBuf::from("/Library/Spelling")]\n'
        '    }\n'
        '    #[cfg(windows)]',
        '    #[cfg(target_os = "macos")]\n'
        '    {\n'
        '        vec![PathBuf::from("/Library/Spelling")]\n'
        '    }\n'
        '    #[cfg(target_os = "android")]\n'
        '    {\n'
        '        Vec::new()\n'
        '    }\n'
        '    #[cfg(windows)]',
    ):
        fixed.append("crates/dc/src/spellcheck.rs (system_dict_dirs android fallback)")

elif app == "wordcraft":
    # rustc 1.99 rejects exhaustive struct patterns that name a field which is private to another
    # module ("pattern requires `..` due to inaccessible fields"). The `swap_fields!` macro
    # destructures `WindowUi` exhaustively by name, so add `..` to keep it compiling against the
    # updated struct. Guarded like the other fixes; a no-op once upstream repairs it.
    if fix(
        "crates/ui-egui/src/window_ui.rs",
        '        let WindowUi { $($(#[$attr])* $field: _),* } = &*$w;',
        '        let WindowUi { $($(#[$attr])* $field: _),*, .. } = &*$w;',
    ):
        fixed.append("crates/ui-egui/src/window_ui.rs (swap_fields pattern)")
    if fix(
        "crates/ui-egui/src/window_ui.rs",
        "            clipboard_published: _,\n        } = self;",
        "            clipboard_published: _,\n            ..\n        } = self;",
    ):
        fixed.append("crates/ui-egui/src/window_ui.rs (WordApp destructure ..)")

    if fix(
        "crates/ui-egui/src/window_ui.rs",
        "            shown_document,\n            clipboard_published: _,\n        } = self;\n",
        "            shown_document,\n            clipboard_published: _,\n            ..\n        } = self;\n",
    ):
        fixed.append("crates/ui-egui/src/window_ui.rs (WordApp pattern ..)")

    # Ensure system_font_dirs discovers Android system fonts, shared storage Fonts folder,
    # and app-private fonts folders.
    if fix(
        "crates/fonts/src/fontdb/names.rs",
        '        dirs.extend(["/run/host/fonts", "/run/host/local-fonts", "/run/host/user-fonts", "/run/host/user-fonts-legacy"].map(Into::into));',
        '        dirs.extend(["/run/host/fonts", "/run/host/local-fonts", "/run/host/user-fonts", "/run/host/user-fonts-legacy", "/system/fonts", "/product/fonts", "/storage/emulated/0/Fonts", "/sdcard/Fonts"].map(Into::into));\n        if let Some(base) = std::env::var_os("XDG_DATA_HOME").map(std::path::PathBuf::from) {\n            dirs.push(base.join("fonts"));\n        }\n        if let Some(store) = std::env::var_os("CRAFT_FONT_STORE").map(std::path::PathBuf::from) {\n            dirs.push(store);\n        }\n        if let Some(cfg) = std::env::var_os("XDG_CONFIG_HOME").map(std::path::PathBuf::from) {\n            dirs.push(cfg.join("wordcraft/fonts"));\n            dirs.push(cfg.join("fonts"));\n        }',
    ):
        fixed.append("crates/fonts/src/fontdb/names.rs (system and user font directories)")

    # Clicking the AutoSave switch on an opened document (NotSavedHere) should save in place
    # and enable AutoSave rather than opening Save As (#143).
    if fix(
        "crates/ui-egui/src/chrome/title_bar.rs",
        '            // AutoSave comes on once Save As has saved (maybe on a later frame, #94).\n'
        '            Some(b) if b.save_as_helps() => {',
        '            Some(crate::AutoSaveBlock::NotSavedHere) => {\n'
        '                if app.run("file.save", json!({})).is_ok() && app.saved_here() {\n'
        '                    let _ = app.run("file.autosave", json!({"value": true}));\n'
        '                }\n'
        '            }\n'
        '            // AutoSave comes on once Save As has saved (maybe on a later frame, #94).\n'
        '            Some(b) if b.save_as_helps() => {',
    ):
        fixed.append("crates/ui-egui/src/chrome/title_bar.rs (AutoSave toggle saves opened file in place)")
    if fix(
        "crates/ui-egui/src/chrome.rs",
        '                            // AutoSave comes on once Save As has saved (maybe on a later frame, #94).\n'
        '                            Some(b) if b.save_as_helps() => {',
        '                            Some(crate::AutoSaveBlock::NotSavedHere) => {\n'
        '                                if app.run("file.save", json!({})).is_ok() && app.saved_here() {\n'
        '                                    let _ = app.run("file.autosave", json!({"value": true}));\n'
        '                                }\n'
        '                            }\n'
        '                            // AutoSave comes on once Save As has saved (maybe on a later frame, #94).\n'
        '                            Some(b) if b.save_as_helps() => {',
    ):
        fixed.append("crates/ui-egui/src/chrome.rs (AutoSave toggle saves opened file in place)")

    # Make Backstage Export/Print fit narrow Android/DeX windows (#228, #230) and hide the
    # desktop-only built-in file browser button on Export.
    if fix(
        "crates/ui-egui/src/backstage.rs",
        '        let pad = egui::Frame::NONE.inner_margin(egui::Margin::symmetric(40, 0));',
        '        let h_margin = if ui.available_width() < 520.0 { 12 } else { 40 };\n'
        '        let pad = egui::Frame::NONE.inner_margin(egui::Margin::symmetric(h_margin, 0));',
    ):
        fixed.append("crates/ui-egui/src/backstage.rs (responsive narrow margin)")
    if fix(
        "crates/ui-egui/src/print_page.rs",
        '    for &(label, ext) in EXPORT_FORMATS {\n'
        '        if ui.add(egui::Button::new(egui::RichText::new(tl!(label)).font(medium(13.5))).min_size(vec2(320.0, 34.0))).clicked() {\n'
        '            app.export_dialog(ext);\n'
        '        }\n'
        '        ui.add_space(4.0);\n'
        '    }\n'
        '    // Linux and the BSDs (#3535): WordCraft\'s own browser when the system dialog doesn\'t appear.\n'
        '    #[cfg(all(unix, not(target_os = "macos"), not(target_arch = "wasm32")))]',
        '    let btn_w = 320.0_f32.min(ui.available_width());\n'
        '    for &(label, ext) in EXPORT_FORMATS {\n'
        '        if ui.add(egui::Button::new(egui::RichText::new(tl!(label)).font(medium(13.5))).min_size(vec2(btn_w, 34.0))).clicked() {\n'
        '            app.export_dialog(ext);\n'
        '        }\n'
        '        ui.add_space(4.0);\n'
        '    }\n'
        '    // Linux and the BSDs (#3535): WordCraft\'s own browser when the system dialog doesn\'t appear.\n'
        '    #[cfg(all(unix, not(target_os = "macos"), not(target_os = "android"), not(target_arch = "wasm32")))]',
    ):
        fixed.append("crates/ui-egui/src/print_page.rs (responsive export buttons and hide desktop browser on Android)")
    if fix(
        "crates/ui-egui/src/print_page.rs",
        '    // Linux and the BSDs (#3535): WordCraft\'s own browser when the system dialog doesn\'t appear.\n'
        '    #[cfg(all(unix, not(target_os = "macos"), not(target_arch = "wasm32")))]\n'
        '    {\n'
        '        if clicked(&Button::new(tl!("Browse in WordCraft…"))',
        '    // Linux and the BSDs (#3535): WordCraft\'s own browser when the system dialog doesn\'t appear.\n'
        '    #[cfg(all(unix, not(target_os = "macos"), not(target_os = "android"), not(target_arch = "wasm32")))]\n'
        '    {\n'
        '        if clicked(&Button::new(tl!("Browse in WordCraft…"))',
    ):
        fixed.append("crates/ui-egui/src/print_page.rs (hide desktop browser on Android)")

    # Add a Browse… folder picker button beside Clear in Options › Language › Dictionaries (#142).
    if (src / "crates/ui-egui/src/file_dialogs.rs").is_file() and "enum FileDialogRequest" in read("crates/ui-egui/src/file_dialogs.rs"):
        if fix(
            "crates/ui-egui/src/file_dialogs.rs",
            '    Save { name: String, dir: Option<String> },\n}',
            '    Save { name: String, dir: Option<String> },\n    /// Pick a folder (Options › Language › Dictionaries folder).\n    Folder { purpose: String },\n}',
        ):
            fixed.append("crates/ui-egui/src/file_dialogs.rs (FileDialogRequest::Folder)")
        if fix(
            "crates/ui-egui/src/file_dialogs.rs",
            '            FileDialogRequest::Save { name, .. } => self.services.pick_save.as_ref().and_then(|f| f(name)),',
            '            FileDialogRequest::Save { name, .. } => self.services.pick_save.as_ref().and_then(|f| f(name)),\n'
            '            FileDialogRequest::Folder { .. } => None,',
        ):
            fixed.append("crates/ui-egui/src/file_dialogs.rs (ask_file Folder arm)")
        if fix(
            "crates/ui-egui/src/file_dialogs.rs",
            '    /// Import the picked Word bibliography file (`b:Sources`: Word\'s `Sources.xml`) into the\n'
            '    /// document through Manage Sources (#2640).\n'
            '    #[cfg(not(target_arch = "wasm32"))]\n'
            '    Sources,',
            '    /// Import the picked Word bibliography file (`b:Sources`: Word\'s `Sources.xml`) into the\n'
            '    /// document through Manage Sources (#2640).\n'
            '    #[cfg(not(target_arch = "wasm32"))]\n'
            '    Sources,\n'
            '    /// Set Options › Language › Dictionaries folder.\n'
            '    DictionariesFolder,',
        ):
            fixed.append("crates/ui-egui/src/file_dialogs.rs (AfterPick::DictionariesFolder)")
        if fix(
            "crates/ui-egui/src/file_dialogs.rs",
            '            AfterPick::ForDialog => {',
            '            AfterPick::DictionariesFolder => {\n'
            '                let Some(path) = picked else { return Ok(json!({"cancelled": true})) };\n'
            '                self.run("file.options", json!({"dictionariesFolder": path}))\n'
            '            }\n'
            '            AfterPick::ForDialog => {',
        ):
            fixed.append("crates/ui-egui/src/file_dialogs.rs (finish_pick DictionariesFolder)")
    if fix(
        "crates/ui-egui/src/file_browser.rs",
        '            FileDialogRequest::Save { name, .. } => {\n'
        '                let ext = Path::new(name).extension().and_then(std::ffi::OsStr::to_str).filter(|e| !e.is_empty());\n'
        '                let mut f: Vec<(String, Vec<String>)> = ext.map(|e| (format!("*.{e}"), vec![e.to_string()])).into_iter().collect();\n'
        '                f.push(("All files".into(), vec!["*".into()]));\n'
        '                (name.clone(), f)\n'
        '            }',
        '            FileDialogRequest::Save { name, .. } => {\n'
        '                let ext = Path::new(name).extension().and_then(std::ffi::OsStr::to_str).filter(|e| !e.is_empty());\n'
        '                let mut f: Vec<(String, Vec<String>)> = ext.map(|e| (format!("*.{e}"), vec![e.to_string()])).into_iter().collect();\n'
        '                f.push(("All files".into(), vec!["*".into()]));\n'
        '                (name.clone(), f)\n'
        '            }\n'
        '            FileDialogRequest::Folder { .. } => (String::new(), Vec::new()),',
    ):
        fixed.append("crates/ui-egui/src/file_browser.rs (new Folder arm)")
    if fix(
        "crates/ui-egui/src/file_browser.rs",
        '                Step::Pick(path)\n'
        '            }\n'
        '        }\n'
        '    }',
        '                Step::Pick(path)\n'
        '            }\n'
        '            FileDialogRequest::Folder { .. } => Step::Pick(self.dir.clone()),\n'
        '        }\n'
        '    }',
    ):
        fixed.append("crates/ui-egui/src/file_browser.rs (confirm Folder arm)")
    if fix(
        "crates/ui-egui/src/file_browser.rs",
        '            FileDialogRequest::Save { .. } => "Save As",\n        }',
        '            FileDialogRequest::Save { .. } => "Save As",\n            FileDialogRequest::Folder { .. } => "Choose Folder",\n        }',
    ):
        fixed.append("crates/ui-egui/src/file_browser.rs (title Folder arm)")
    if fix(
        "crates/ui-egui/src/file_browser.rs",
        '            FileDialogRequest::Save { .. } => "Save",\n        }',
        '            FileDialogRequest::Save { .. } => "Save",\n            FileDialogRequest::Folder { .. } => "Select",\n        }',
    ):
        fixed.append("crates/ui-egui/src/file_browser.rs (ok_label Folder arm)")
    if fix(
        "crates/ui-egui/src/options.rs",
        '    let id = egui::Id::unique("options_dictionaries_folder");\n'
        '    let mut folder = ui.data(|d| d.get_temp::<String>(id)).unwrap_or_else(|| saved.clone());',
        '    let id = egui::Id::unique("options_dictionaries_folder");\n'
        '    let saved_id = egui::Id::unique("options_dictionaries_folder_saved");\n'
        '    let prev_saved = ui.data(|d| d.get_temp::<String>(saved_id));\n'
        '    let mut folder = if prev_saved.as_ref() != Some(&saved) {\n'
        '        ui.data_mut(|d| d.insert_temp(saved_id, saved.clone()));\n'
        '        saved.clone()\n'
        '    } else {\n'
        '        ui.data(|d| d.get_temp::<String>(id)).unwrap_or_else(|| saved.clone())\n'
        '    };',
    ):
        fixed.append("crates/ui-egui/src/options.rs (sync dictionaries folder draft)")
    if fix(
        "crates/ui-egui/src/options.rs",
        '        if ui.add_enabled(!saved.is_empty(), egui::Button::new(tl!("Clear"))).clicked()\n'
        '            && app.run("file.options", json!({"dictionariesFolder": "auto"})).is_ok()\n'
        '        {\n'
        '            folder.clear();\n'
        '        }\n'
        '    });',
        '        if ui.add_enabled(!saved.is_empty(), egui::Button::new(tl!("Clear"))).clicked()\n'
        '            && app.run("file.options", json!({"dictionariesFolder": "auto"})).is_ok()\n'
        '        {\n'
        '            folder.clear();\n'
        '        }\n'
        '        if ui.add(egui::Button::new(tl!("Browse…"))).clicked() {\n'
        '            let _ = app.ask_file(\n'
        '                crate::file_dialogs::FileDialogRequest::Folder { purpose: "dictionaries".into() },\n'
        '                crate::file_dialogs::AfterPick::DictionariesFolder,\n'
        '            );\n'
        '        }\n'
        '    });',
    ):
        fixed.append("crates/ui-egui/src/options.rs (Dictionaries folder Browse button)")

    # WordCraft v0.20+ Android patches:
    # 1. Two-finger touch panning emits point deltas directly on Android; the 4.0× Wayland
    #    multiplier makes scrolling 4× too fast on tablets/phones.
    if fix(
        "crates/ui-egui/src/scroll.rs",
        'const NORMAL_TOUCHPAD_FACTOR: f32 = if cfg!(any(target_os = "macos", target_arch = "wasm32")) { 1.0 } else { 4.0 };',
        'const NORMAL_TOUCHPAD_FACTOR: f32 = if cfg!(any(target_os = "macos", target_os = "android", target_arch = "wasm32")) { 1.0 } else { 4.0 };',
    ):
        fixed.append("crates/ui-egui/src/scroll.rs (1.0x Android touch scroll speed)")

    # 2. Default caret glide/fade animation off on Android for snappier physical-keyboard typing
    #    (still user-toggleable in File > Options > Advanced > Animation).
    if fix(
        "crates/ui-egui/src/prefs.rs",
        "            caret_animation: true,\n",
        '            caret_animation: !cfg!(target_os = "android"),\n',
    ):
        fixed.append("crates/ui-egui/src/prefs.rs (snappier non-gliding caret default on Android)")

    # 3. Render moderate viewport caret pages synchronously on Android while keeping large zoomed
    #    pages (>2 Mpx) on the background worker thread so zoom/scroll drags stay interactive.
    if fix(
        "crates/ui-egui/src/canvas/source.rs",
        "const SYNC_PIXELS: f32 = 4.0e6;",
        'const SYNC_PIXELS: f32 = if cfg!(target_os = "android") { 2.0e6 } else { 4.0e6 };',
    ):
        fixed.append("crates/ui-egui/src/canvas/source.rs (synchronous high-DPI caret page render on Android)")

    # 4. Hide desktop-only Linux display server option and built-in file browser buttons on Android.
    if fix(
        "crates/ui-egui/src/options.rs",
        '        if cfg!(all(unix, not(target_os = "macos"))) {\n            use crate::DisplayServer;',
        '        if cfg!(all(unix, not(target_os = "macos"), not(target_os = "android"))) {\n            use crate::DisplayServer;',
    ):
        fixed.append("crates/ui-egui/src/options.rs (hide Linux display server on Android)")
    if fix(
        "crates/ui-egui/src/backstage/home.rs",
        '    #[cfg(all(unix, not(target_os = "macos"), not(target_arch = "wasm32")))]\n    if clicked(\n        &Button::new(label("Browse in WordCraft…"))',
        '    #[cfg(all(unix, not(target_os = "macos"), not(target_os = "android"), not(target_arch = "wasm32")))]\n    if clicked(\n        &Button::new(label("Browse in WordCraft…"))',
    ):
        fixed.append("crates/ui-egui/src/backstage/home.rs (hide desktop Browse in WordCraft on Android)")
    if fix(
        "crates/ui-egui/src/backstage/pages.rs",
        '    #[cfg(all(unix, not(target_os = "macos"), not(target_arch = "wasm32")))]\n    if clicked(&Button::new(label("Browse in WordCraft…")).id_salt("save-as-browse-own").show(ui)) {',
        '    #[cfg(all(unix, not(target_os = "macos"), not(target_os = "android"), not(target_arch = "wasm32")))]\n    if clicked(&Button::new(label("Browse in WordCraft…")).id_salt("save-as-browse-own").show(ui)) {',
    ):
        fixed.append("crates/ui-egui/src/backstage/pages.rs (hide desktop Save As browser on Android)")

    # 5. Add a native Browse… folder picker button to WordCraft v0.20+ Options folder rows
    #    (Language > Dictionaries folder and Advanced > User templates).
    if (src / "crates/ui-egui/src/file_dialogs.rs").is_file() and "use craft::host::{" in read("crates/ui-egui/src/file_dialogs.rs"):
        if fix(
            "crates/ui-egui/src/file_dialogs.rs",
            '    /// Import the picked Word bibliography file (`b:Sources`: Word\'s `Sources.xml`) into the\n'
            '    /// document through Manage Sources (#2640).\n'
            '    #[cfg(not(target_arch = "wasm32"))]\n'
            '    Sources,\n}',
            '    /// Import the picked Word bibliography file (`b:Sources`: Word\'s `Sources.xml`) into the\n'
            '    /// document through Manage Sources (#2640).\n'
            '    #[cfg(not(target_arch = "wasm32"))]\n'
            '    Sources,\n'
            '    /// Set a folder option in File > Options (Dictionaries folder, User templates).\n'
            '    FolderOption { key: &\'static str },\n}',
        ):
            fixed.append("crates/ui-egui/src/file_dialogs.rs (AfterPick::FolderOption)")
        if fix(
            "crates/ui-egui/src/file_dialogs.rs",
            '            AfterPick::Recipients => {\n'
            '                let Some(path) = picked else { return Ok(json!({"cancelled": true})) };\n'
            '                self.load_recipients(json!({"path": path}))\n'
            '            }',
            '            AfterPick::FolderOption { key } => {\n'
            '                let Some(path) = picked else { return Ok(json!({"cancelled": true})) };\n'
            '                let mut map = serde_json::Map::new();\n'
            '                map.insert(key.to_string(), json!(path));\n'
            '                self.run("file.options", Value::Object(map))\n'
            '            }\n'
            '            AfterPick::Recipients => {\n'
            '                let Some(path) = picked else { return Ok(json!({"cancelled": true})) };\n'
            '                self.load_recipients(json!({"path": path}))\n'
            '            }',
        ):
            fixed.append("crates/ui-egui/src/file_dialogs.rs (finish_pick FolderOption)")
        if fix(
            "crates/ui-egui/src/options.rs",
            '            let clear = Button::new(tl!("Clear")).enabled(!saved.is_empty()).show(ui).clicked();\n'
            '            if apply {\n'
            '                self.set(key, PrefValue::Text(typed));\n'
            '                changed = true;\n'
            '            } else if clear {\n'
            '                self.set(key, PrefValue::Text(String::new()));\n'
            '                draft.text.clear();\n'
            '                changed = true;\n'
            '            }',
            '            let clear = Button::new(tl!("Clear")).enabled(!saved.is_empty()).show(ui).clicked();\n'
            '            let browse = Button::new(tl!("Browse…")).show(ui).clicked();\n'
            '            if apply {\n'
            '                self.set(key, PrefValue::Text(typed));\n'
            '                changed = true;\n'
            '            } else if clear {\n'
            '                self.set(key, PrefValue::Text(String::new()));\n'
            '                draft.text.clear();\n'
            '                changed = true;\n'
            '            } else if browse {\n'
            '                let (purpose, option_key) = if key == "advanced.templatesFolder" {\n'
            '                    ("templates", "userTemplatesFolder")\n'
            '                } else {\n'
            '                    ("dictionaries", "dictionariesFolder")\n'
            '                };\n'
            '                let _ = self.app.ask_file(\n'
            '                    craft::host::PickRequest::folder(purpose),\n'
            '                    crate::file_dialogs::AfterPick::FolderOption { key: option_key },\n'
            '                );\n'
            '            }',
        ):
            fixed.append("crates/ui-egui/src/options.rs (folder_row Browse button)")

    # 6. Keep craft::font_manager::Catalog::global() (the v0.20+ font dropdown catalog) in sync
    #    with wordcraft_fonts::FontDb::global(): rescan Catalog when Add Font… / Remove Added Font
    #    updates FontDb, and relayout + refresh previews when Catalog finishes scanning external
    #    Android fonts (/storage/emulated/0/Fonts, config/wordcraft/fonts).
    if fix(
        "crates/ui-egui/src/app/fonts.rs",
        "    pub(crate) fn watch_fonts(&mut self, ctx: &egui::Context) {\n"
        "        let db = wordcraft_fonts::FontDb::global();\n"
        "        let generation = db.generation();\n"
        "        if generation == self.font_generation {\n"
        "            return;\n"
        "        }\n"
        "        self.font_generation = generation;\n"
        "        self.session.relayout();\n"
        "        self.previews.fonts_changed();\n"
        "        ctx.request_repaint();\n"
        "    }",
        "    pub(crate) fn watch_fonts(&mut self, ctx: &egui::Context) {\n"
        "        static LAST_CATALOG_GEN: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);\n"
        "        let db = wordcraft_fonts::FontDb::global();\n"
        "        let generation = db.generation();\n"
        "        let db_changed = generation != self.font_generation;\n"
        "        let catalog = craft::font_manager::Catalog::global();\n"
        "        let cat_gen = if catalog.is_ready() { catalog.generation() } else { 0 };\n"
        "        let cat_changed = cat_gen != 0 && LAST_CATALOG_GEN.swap(cat_gen, std::sync::atomic::Ordering::AcqRel) != cat_gen;\n"
        "        if !db_changed && !cat_changed {\n"
        "            return;\n"
        "        }\n"
        "        if db_changed {\n"
        "            self.font_generation = generation;\n"
        "            #[cfg(not(target_arch = \"wasm32\"))]\n"
        "            {\n"
        "                let cat = std::sync::Arc::clone(catalog);\n"
        "                let repaint_ctx = ctx.clone();\n"
        "                let _ = std::thread::Builder::new().name(\"font-catalog-rescan\".into()).spawn(move || {\n"
        "                    let _ = cat.rescan();\n"
        "                    repaint_ctx.request_repaint();\n"
        "                });\n"
        "            }\n"
        "        }\n"
        "        self.session.relayout();\n"
        "        self.previews.fonts_changed();\n"
        "        ctx.request_repaint();\n"
        "    }",
    ):
        fixed.append("crates/ui-egui/src/app/fonts.rs (sync Catalog::global() with external and added fonts)")

    # 7. Make Home › Paragraph › Line and Paragraph Spacing toggle its menu labels dynamically
    #    between "Add Space Before/After Paragraph" and "Remove Space Before/After Paragraph"
    #    based on the selected paragraphs' resolved spacing (matching Word), check the active
    #    multiple line spacing, evaluate multi-paragraph selections consistently across both UI
    #    and engine commands, and include paragraph spacing in ribbon_slot_version so MemoView
    #    always reflects spacing changes immediately.
    if fix(
        "crates/engine/src/cmd/para/format.rs",
        "pub fn fmt(s: &mut Session, f: &dyn Fn(&mut ParaProps)) -> CmdResult {\n"
        "    let story = s.sel.focus.story;\n"
        "    for path in crate::cmd::selected_paths(s) {\n"
        "        let para = s.doc.para_mut(story, &path)?;\n"
        "        f(&mut para.props);\n"
        "        para.touch();\n"
        "    }\n"
        "    sel_result(s)\n"
        "}",
        "pub fn fmt(s: &mut Session, f: &dyn Fn(&mut ParaProps)) -> CmdResult {\n"
        "    let story = s.sel.focus.story;\n"
        "    for path in crate::cmd::selected_paths(s) {\n"
        "        let para = s.doc.para_mut(story, &path)?;\n"
        "        f(&mut para.props);\n"
        "        para.touch();\n"
        "    }\n"
        "    sel_result(s)\n"
        "}\n"
        "\n"
        "/// Whether any selected paragraph has resolved space before (including automatic spacing).\n"
        "pub fn selection_has_space_before(s: &Session) -> bool {\n"
        "    let story = s.sel.focus.story;\n"
        "    let paths = crate::cmd::selected_paths(s);\n"
        "    if paths.is_empty() {\n"
        "        let r = cur(s);\n"
        "        return r.space_before > 0.0 || r.before_auto;\n"
        "    }\n"
        "    paths.iter().any(|path| {\n"
        "        s.doc.para(story, path).is_some_and(|p| {\n"
        "            let r = s.doc.styles.resolve_para(&p.props);\n"
        "            r.space_before > 0.0 || r.before_auto\n"
        "        })\n"
        "    })\n"
        "}\n"
        "\n"
        "/// Whether any selected paragraph has resolved space after (including automatic spacing).\n"
        "pub fn selection_has_space_after(s: &Session) -> bool {\n"
        "    let story = s.sel.focus.story;\n"
        "    let paths = crate::cmd::selected_paths(s);\n"
        "    if paths.is_empty() {\n"
        "        let r = cur(s);\n"
        "        return r.space_after > 0.0 || r.after_auto;\n"
        "    }\n"
        "    paths.iter().any(|path| {\n"
        "        s.doc.para(story, path).is_some_and(|p| {\n"
        "            let r = s.doc.styles.resolve_para(&p.props);\n"
        "            r.space_after > 0.0 || r.after_auto\n"
        "        })\n"
        "    })\n"
        "}\n"
        "\n"
        "pub(super) fn toggle_space_before(s: &mut Session) -> CmdResult {\n"
        "    let has = selection_has_space_before(s);\n"
        "    let target = if has { 0.0 } else { 12.0 };\n"
        "    let story = s.sel.focus.story;\n"
        "    for path in crate::cmd::selected_paths(s) {\n"
        "        let auto = s.doc.para(story, &path).is_some_and(|p| s.doc.styles.resolve_para(&p.props).before_auto);\n"
        "        let para = s.doc.para_mut(story, &path)?;\n"
        "        para.props.space_before = Some(target);\n"
        "        if auto {\n"
        "            para.props.space_before_auto = Some(false);\n"
        "        }\n"
        "        para.touch();\n"
        "    }\n"
        "    sel_result(s)\n"
        "}\n"
        "\n"
        "pub(super) fn toggle_space_after(s: &mut Session) -> CmdResult {\n"
        "    let has = selection_has_space_after(s);\n"
        "    let target = if has { 0.0 } else { 8.0 };\n"
        "    let story = s.sel.focus.story;\n"
        "    for path in crate::cmd::selected_paths(s) {\n"
        "        let auto = s.doc.para(story, &path).is_some_and(|p| s.doc.styles.resolve_para(&p.props).after_auto);\n"
        "        let para = s.doc.para_mut(story, &path)?;\n"
        "        para.props.space_after = Some(target);\n"
        "        if auto {\n"
        "            para.props.space_after_auto = Some(false);\n"
        "        }\n"
        "        para.touch();\n"
        "    }\n"
        "    sel_result(s)\n"
        "}",
    ):
        fixed.append("crates/engine/src/cmd/para/format.rs (selection paragraph spacing toggle helpers)")
    if fix(
        "crates/engine/src/cmd/para.rs",
        "pub use format::{cur as selection_para, fmt, indent, outdent};",
        "pub use format::{cur as selection_para, fmt, indent, outdent, selection_has_space_after, selection_has_space_before};",
    ):
        fixed.append("crates/engine/src/cmd/para.rs (re-export selection spacing helpers)")
    # Upstream added `cancel_line_spacing` so changing spacing in points clears inherited
    # line-based spacing; keep that call after the selection-wide toggle. The old form is kept
    # for older checkouts and the unit-test fixture.
    if fix(
        "crates/engine/src/cmd/para.rs",
        '        CommandSpec::new("para.addSpaceBefore", "Add Space Before Paragraph", "Home \u203a Paragraph \u203a Line Spacing", |s, _| {\n'
        "            let rp = cur(s);\n"
        "            let has = rp.space_before > 0.0;\n"
        "            fmt(s, &|p| {\n"
        "                p.space_before = Some(if has { 0.0 } else { 12.0 });\n"
        "                if rp.before_auto {\n"
        "                    p.space_before_auto = Some(false);\n"
        "                }\n"
        "            })?;\n"
        "            cancel_line_spacing(s, true, false)\n"
        "        })\n"
        '        .key("Mod+0"),\n'
        '        CommandSpec::new("para.removeSpaceAfter", "Remove Space After Paragraph", "Home \u203a Paragraph \u203a Line Spacing", |s, _| {\n'
        "            let rp = cur(s);\n"
        "            let has = rp.space_after > 0.0;\n"
        "            fmt(s, &|p| {\n"
        "                p.space_after = Some(if has { 0.0 } else { 8.0 });\n"
        "                if rp.after_auto {\n"
        "                    p.space_after_auto = Some(false);\n"
        "                }\n"
        "            })?;\n"
        "            cancel_line_spacing(s, false, true)\n"
        "        }),",
        '        CommandSpec::new("para.addSpaceBefore", "Add Space Before Paragraph", "Home \u203a Paragraph \u203a Line Spacing", |s, _| {\n'
        "            format::toggle_space_before(s)?;\n"
        "            cancel_line_spacing(s, true, false)\n"
        "        })\n"
        '        .key("Mod+0"),\n'
        '        CommandSpec::new("para.removeSpaceAfter", "Remove Space After Paragraph", "Home \u203a Paragraph \u203a Line Spacing", |s, _| {\n'
        "            format::toggle_space_after(s)?;\n"
        "            cancel_line_spacing(s, false, true)\n"
        "        }),",
    ) or fix(
        "crates/engine/src/cmd/para.rs",
        '        CommandSpec::new("para.addSpaceBefore", "Add Space Before Paragraph", "Home \u203a Paragraph \u203a Line Spacing", |s, _| {\n'
        "            let rp = cur(s);\n"
        "            let has = rp.space_before > 0.0;\n"
        "            fmt(s, &|p| {\n"
        "                p.space_before = Some(if has { 0.0 } else { 12.0 });\n"
        "                if rp.before_auto {\n"
        "                    p.space_before_auto = Some(false);\n"
        "                }\n"
        "            })\n"
        "        })\n"
        '        .key("Mod+0"),\n'
        '        CommandSpec::new("para.removeSpaceAfter", "Remove Space After Paragraph", "Home \u203a Paragraph \u203a Line Spacing", |s, _| {\n'
        "            let rp = cur(s);\n"
        "            let has = rp.space_after > 0.0;\n"
        "            fmt(s, &|p| {\n"
        "                p.space_after = Some(if has { 0.0 } else { 8.0 });\n"
        "                if rp.after_auto {\n"
        "                    p.space_after_auto = Some(false);\n"
        "                }\n"
        "            })\n"
        "        }),",
        '        CommandSpec::new("para.addSpaceBefore", "Add Space Before Paragraph", "Home \u203a Paragraph \u203a Line Spacing", |s, _| {\n'
        "            format::toggle_space_before(s)\n"
        "        })\n"
        '        .key("Mod+0"),\n'
        '        CommandSpec::new("para.removeSpaceAfter", "Remove Space After Paragraph", "Home \u203a Paragraph \u203a Line Spacing", |s, _| {\n'
        "            format::toggle_space_after(s)\n"
        "        }),",
    ):
        fixed.append("crates/engine/src/cmd/para.rs (consistent multi-paragraph spacing toggles)")
    if fix(
        "crates/ui-egui/src/ribbon/home.rs",
        "pub(super) fn home(row: &mut RibbonRow<'_>, app: &mut WordApp) {",
        "/// The Home \u203a Paragraph \u203a Line and Paragraph Spacing menu: marks the current multiple line\n"
        "/// spacing and switches Add/Remove Space Before/After labels to match the selected paragraphs.\n"
        "fn line_spacing_menu(ui: &mut Ui, app: &WordApp, rp: Option<&wordcraft_doc::resolve::ResolvedPara>) {\n"
        "    let line_spacing = rp.map(|r| r.line_spacing);\n"
        "    for v in [1.0_f64, 1.15, 1.5, 2.0, 2.5, 3.0] {\n"
        "        let checked = matches!(line_spacing, Some(wordcraft_doc::props::LineSpacing::Multiple(m)) if (f64::from(m) - v).abs() < 0.01);\n"
        '        MenuItem::command(CommandRef::with_params("para.lineSpacing", json!({"value": v})))\n'
        '            .label(format!("{v}"))\n'
        "            .check(checked)\n"
        "            .show(ui);\n"
        "    }\n"
        "    Divider::horizontal().show(ui);\n"
        "    let before_label = if wordcraft_engine::cmd::para::selection_has_space_before(&app.session) {\n"
        '        "Remove Space Before Paragraph"\n'
        "    } else {\n"
        '        "Add Space Before Paragraph"\n'
        "    };\n"
        "    let after_label = if wordcraft_engine::cmd::para::selection_has_space_after(&app.session) {\n"
        '        "Remove Space After Paragraph"\n'
        "    } else {\n"
        '        "Add Space After Paragraph"\n'
        "    };\n"
        "    for (label, id) in [\n"
        '        (before_label, "para.addSpaceBefore"),\n'
        '        (after_label, "para.removeSpaceAfter"),\n'
        '        ("Line Spacing Options\u2026", "para.dialog"),\n'
        "    ] {\n"
        "        MenuItem::command(CommandRef::new(id)).label(tl!(label).to_string()).show(ui);\n"
        "    }\n"
        "}\n"
        "\n"
        "pub(super) fn home(row: &mut RibbonRow<'_>, app: &mut WordApp) {",
    ):
        fixed.append("crates/ui-egui/src/ribbon/home.rs (line_spacing_menu helper)")
    if fix(
        "crates/ui-egui/src/ribbon/home.rs",
        '                    menu_button(ui, face, tl!("Line and Paragraph Spacing").to_string(), Some("para.lineSpacing"), |ui, _| {\n'
        "                        for v in [1.0, 1.15, 1.5, 2.0, 2.5, 3.0] {\n"
        '                            MenuItem::command(CommandRef::with_params("para.lineSpacing", json!({"value": v}))).label(format!("{v}")).show(ui);\n'
        "                        }\n"
        "                        Divider::horizontal().show(ui);\n"
        "                        for (label, id) in [\n"
        '                            ("Add Space Before Paragraph", "para.addSpaceBefore"),\n'
        '                            ("Remove Space After Paragraph", "para.removeSpaceAfter"),\n'
        '                            ("Line Spacing Options\u2026", "para.dialog"),\n'
        "                        ] {\n"
        "                            MenuItem::command(CommandRef::new(id)).label(tl!(label).to_string()).show(ui);\n"
        "                        }\n"
        "                    });",
        '                    menu_button(ui, face, tl!("Line and Paragraph Spacing").to_string(), Some("para.lineSpacing"), |ui, _| {\n'
        "                        line_spacing_menu(ui, app, rp.as_ref());\n"
        "                    });",
    ):
        fixed.append("crates/ui-egui/src/ribbon/home.rs (dynamic Add/Remove Space Before/After menu labels)")
    if fix(
        "crates/ui-egui/src/chrome.rs",
        "            if let Some(p) = self.session.doc.para_at(&self.session.sel.focus) {\n"
        "                p.props.align.hash(&mut h);\n"
        "                p.props.bidi.hash(&mut h);\n"
        "                p.props.numbering.is_some().hash(&mut h);\n"
        "                if let Some(n) = &p.props.numbering {\n"
        "                    (n.num, n.level).hash(&mut h);\n"
        "                }\n"
        "            }",
        "            if let Some(p) = self.session.doc.para_at(&self.session.sel.focus) {\n"
        "                p.props.align.hash(&mut h);\n"
        "                p.props.bidi.hash(&mut h);\n"
        "                p.props.numbering.is_some().hash(&mut h);\n"
        "                if let Some(n) = &p.props.numbering {\n"
        "                    (n.num, n.level).hash(&mut h);\n"
        "                }\n"
        "                p.props.space_before.map(f32::to_bits).hash(&mut h);\n"
        "                p.props.space_after.map(f32::to_bits).hash(&mut h);\n"
        "                p.props.space_before_auto.hash(&mut h);\n"
        "                p.props.space_after_auto.hash(&mut h);\n"
        "                p.props.line_spacing.map(line_spacing_bits).hash(&mut h);\n"
        "            }",
    ):
        fixed.append("crates/ui-egui/src/chrome.rs (hash paragraph spacing in ribbon_slot_version)")
    if fix(
        "crates/ui-egui/src/chrome.rs",
        "/// Hashes a cached `format::state` JSON value without allocating.\n"
        "fn hash_json_value(",
        "fn line_spacing_bits(ls: wordcraft_doc::props::LineSpacing) -> (u8, u32) {\n"
        "    match ls {\n"
        "        wordcraft_doc::props::LineSpacing::Multiple(v) => (0, v.to_bits()),\n"
        "        wordcraft_doc::props::LineSpacing::AtLeast(v) => (1, v.to_bits()),\n"
        "        wordcraft_doc::props::LineSpacing::Exactly(v) => (2, v.to_bits()),\n"
        "    }\n"
        "}\n"
        "\n"
        "/// Hashes a cached `format::state` JSON value without allocating.\n"
        "fn hash_json_value(",
    ):
        fixed.append("crates/ui-egui/src/chrome.rs (line_spacing_bits helper)")
    # File › Options › General: off-by-default toggle for the Android virtual trackpad (#285).
    if fix(
        "crates/ui-egui/src/options.rs",
        "        let can_default = app.services.make_default_app.is_some() || cfg!(target_os = \"macos\");\n",
        "        let can_default = app.services.make_default_app.is_some() || cfg!(target_os = \"macos\") || cfg!(target_os = \"android\");\n",
    ):
        fixed.append("crates/ui-egui/src/options.rs (show general.defaultApp row on Android)")
    if fix(
        "crates/ui-egui/src/options.rs",
        '            .shade(Shade::Faint)\n'
        "            .show(ui);\n"
        "    }\n"
        "    false\n"
        "}\n",
        '            .shade(Shade::Faint)\n'
        "            .show(ui);\n"
        "    }\n"
        + virtual_trackpad_toggle_rs("    ")
        + "\n"
        "    false\n"
        "}\n",
    ):
        fixed.append("crates/ui-egui/src/options.rs (Android virtual trackpad toggle)")

    # Android performance: cap the vello_cpu worker count and decoded-media/font caches. The
    # desktop defaults size themselves for 8+ core workstations (7 raster threads, 128 MB media
    # caches per kind, 16k/8k font caches) and push phones into memory pressure.
    if fix(
        "crates/render/src/lib.rs",
        "        *N.get_or_init(|| std::thread::available_parallelism().map(|n| (n.get().saturating_sub(1)).clamp(1, 8) as u16).unwrap_or(2))\n",
        "        *N.get_or_init(|| std::thread::available_parallelism().map(|n| (n.get().saturating_sub(1)).clamp(1, if cfg!(target_os = \"android\") { 3 } else { 8 }) as u16).unwrap_or(2))\n",
    ):
        fixed.append("crates/render/src/lib.rs (Android raster thread cap)")
    if fix(
        "crates/render/src/media.rs",
        "pub(crate) const CACHE_BYTES: usize = 256 * 1024 * 1024 / 2;\n",
        "#[cfg(target_os = \"android\")]\npub(crate) const CACHE_BYTES: usize = 48 * 1024 * 1024;\n#[cfg(not(target_os = \"android\"))]\npub(crate) const CACHE_BYTES: usize = 256 * 1024 * 1024 / 2;\n",
    ):
        fixed.append("crates/render/src/media.rs (Android decoded media cache cap)")
    if fix(
        "crates/render/src/color_glyph.rs",
        "const CACHE_ENTRIES: usize = 4096;\n"
        "const CACHE_BYTES: usize = 32 * 1024 * 1024;\n",
        "#[cfg(target_os = \"android\")]\nconst CACHE_ENTRIES: usize = 2048;\n#[cfg(not(target_os = \"android\"))]\nconst CACHE_ENTRIES: usize = 4096;\n"
        "#[cfg(target_os = \"android\")]\nconst CACHE_BYTES: usize = 16 * 1024 * 1024;\n#[cfg(not(target_os = \"android\"))]\nconst CACHE_BYTES: usize = 32 * 1024 * 1024;\n",
    ):
        fixed.append("crates/render/src/color_glyph.rs (Android color glyph cache cap)")
    if fix(
        "crates/fonts/src/fontdb/face.rs",
        "pub(super) const OUTLINE_CACHE_MAX: usize = 16_384;\n",
        "#[cfg(target_os = \"android\")]\npub(super) const OUTLINE_CACHE_MAX: usize = 8_192;\n#[cfg(not(target_os = \"android\"))]\npub(super) const OUTLINE_CACHE_MAX: usize = 16_384;\n",
    ):
        fixed.append("crates/fonts/src/fontdb/face.rs (Android outline cache cap)")
    if fix(
        "crates/fonts/src/fontdb/face.rs",
        "pub(super) const HINTED_CACHE_MAX: usize = 8_192;\n",
        "#[cfg(target_os = \"android\")]\npub(super) const HINTED_CACHE_MAX: usize = 4_096;\n#[cfg(not(target_os = \"android\"))]\npub(super) const HINTED_CACHE_MAX: usize = 8_192;\n",
    ):
        fixed.append("crates/fonts/src/fontdb/face.rs (Android hinted glyph cache cap)")
    if fix(
        "crates/fonts/src/fontdb/fallback_data.rs",
        "pub(super) const FALLBACK_CACHE_MAX: usize = 20_000;\n",
        "#[cfg(target_os = \"android\")]\npub(super) const FALLBACK_CACHE_MAX: usize = 10_000;\n#[cfg(not(target_os = \"android\"))]\npub(super) const FALLBACK_CACHE_MAX: usize = 20_000;\n",
    ):
        fixed.append("crates/fonts/src/fontdb/fallback_data.rs (Android fallback cache cap)")

elif app == "lightcraft":
    # Interactive slider / curve performance on Android:
    # 1. Whole-frame drafts on high-DPI Android screens rendered at full 2560px canvas resolution,
    #    consuming huge memory bandwidth and 80-150ms per draft on mobile GPUs/CPUs. Cap mobile
    #    interactive drafts to 960px (and 0.35 CPU draft scale) for fluid 60-120 FPS slider updates.
    # Android runs one instance of the app, but the shell, the MCP backend and an
    # export can each open the library: the second opener then gets "This library is
    # already open ...", which is the file-usage error on startup. The OS lock is
    # only there to keep two *programs* apart, so treat a busy lock as unprotected on
    # Android (the same path a file system without locks already takes).
    # `detect_physical_memory` gates /proc/meminfo on target_os = "linux", so on
    # Android it returns None and the GPU canvas assumes 16 GB RAM (4 GB GPU
    # budgets) — the same OOM-on-import failure PhotoCraft patches. (This fix
    # previously sat in a second, unreachable `elif app == "lightcraft"` branch
    # near the pdfcraft section and never ran; it lives here now.)
    mem_path = src / "crates/engine/src/memory.rs"
    if mem_path.is_file() and "pub(crate) fn total_ram() -> Option<usize>" in mem_path.read_text(encoding="utf-8", errors="ignore"):
        mem_text = mem_path.read_text(encoding="utf-8")
        mem_updated = (
            mem_text
            .replace('#[cfg(target_os = "linux")]', '#[cfg(any(target_os = "linux", target_os = "android"))]')
            .replace('#[cfg(not(target_os = "linux"))]', '#[cfg(not(any(target_os = "linux", target_os = "android")))]')
            .replace(
                '#[cfg(not(any(target_os = "linux", target_os = "macos", target_os = "freebsd")))]',
                '#[cfg(not(any(target_os = "linux", target_os = "android", target_os = "macos", target_os = "freebsd")))]',
            )
        )
        if mem_updated != mem_text:
            mem_path.write_text(mem_updated, encoding="utf-8")
            fixed.append("crates/engine/src/memory.rs (Android meminfo)")
    else:
        if fix(
            "crates/engine/src/memory.rs",
            '#[cfg(target_os = "linux")]',
            '#[cfg(any(target_os = "linux", target_os = "android"))]',
        ):
            fixed.append("crates/engine/src/memory.rs (Android meminfo)")
        if fix(
            "crates/engine/src/memory.rs",
            '#[cfg(not(any(target_os = "linux", target_os = "macos", target_os = "freebsd")))]',
            '#[cfg(not(any(target_os = "linux", target_os = "android", target_os = "macos", target_os = "freebsd")))]',
        ):
            fixed.append("crates/engine/src/memory.rs (Android meminfo fallback cfg)")
    sysmem_path = src / "crates/sysmem/src/limits.rs"
    if sysmem_path.is_file():
        sysmem_text = sysmem_path.read_text(encoding="utf-8")
        sysmem_updated = (
            sysmem_text
            .replace('#[cfg(target_os = "linux")]', '#[cfg(any(target_os = "linux", target_os = "android"))]')
            .replace('#[cfg(not(target_os = "linux"))]', '#[cfg(not(any(target_os = "linux", target_os = "android")))]')
        )
        if sysmem_updated != sysmem_text:
            sysmem_path.write_text(sysmem_updated, encoding="utf-8")
            fixed.append("crates/sysmem/src/limits.rs (Android meminfo)")
    if fix(
        "crates/catalog/src/lock.rs",
        '            Err(TryLockError::WouldBlock) => {\n'
        '                let owner = std::fs::read(dir.join(OWNER)).ok().and_then(|b| serde_json::from_slice::<LockOwner>(&b).ok());\n'
        '                return Err(LockError::InUse(owner));\n'
        '            }\n',
        '            Err(TryLockError::WouldBlock) => {\n'
        '                #[cfg(target_os = "android")]\n'
        '                {\n'
        '                    log::warn!("library {}: {} is already locked; opening it without protection on Android", dir.display(), LOCK);\n'
        '                    return Ok(unlocked(io::Error::new(io::ErrorKind::Other, "locked on Android")));\n'
        '                }\n'
        '                #[cfg(not(target_os = "android"))]\n'
        '                {\n'
        '                    let owner = std::fs::read(dir.join(OWNER)).ok().and_then(|b| serde_json::from_slice::<LockOwner>(&b).ok());\n'
        '                    return Err(LockError::InUse(owner));\n'
        '                }\n'
        '            }\n',
    ):
        fixed.append("crates/catalog/src/lock.rs (Android: a busy library lock opens unprotected)")
    if fix(
        "crates/engine/src/library.rs",
        'fn unlocked_warning(lock: Option<&LibraryLock>) -> Option<String> {\n'
        '    lock.filter(|l| !l.held()).map(|_| {\n',
        'fn unlocked_warning(lock: Option<&LibraryLock>) -> Option<String> {\n'
        '    if cfg!(target_os = "android") {\n'
        '        return None;\n'
        '    }\n'
        '    lock.filter(|l| !l.held()).map(|_| {\n',
    ):
        fixed.append("crates/engine/src/library.rs (Android: suppress catalog.lock warning)")
    if fix(
        "crates/ui-egui/src/region.rs",
        '/// Size of a slider drag\'s whole-frame draft when full size would be too slow (the CPU renders\n'
        '/// it, or full-size drafts of this drag went over [`DRAFT_BUDGET_MS`]), against the render at rest.\n'
        'pub const CPU_DRAFT_SCALE: f32 = 0.6;\n',
        '/// Size of a slider drag\'s whole-frame draft when full size would be too slow (the CPU renders\n'
        '/// it, or full-size drafts of this drag went over [`DRAFT_BUDGET_MS`]), against the render at rest.\n'
        '#[cfg(target_os = "android")]\n'
        'pub const CPU_DRAFT_SCALE: f32 = 0.35;\n'
        '#[cfg(not(target_os = "android"))]\n'
        'pub const CPU_DRAFT_SCALE: f32 = 0.6;\n'
        '\n'
        '/// The maximum long edge for whole-frame drafts during interactive dragging on mobile.\n'
        '/// Keeps draft rendering within ~2-5 ms on mobile GPUs and drastically reduces memory bandwidth.\n'
        '#[cfg(target_os = "android")]\n'
        'pub const DRAFT_EDGE_MAX: usize = 960;\n'
        '#[cfg(not(target_os = "android"))]\n'
        'pub const DRAFT_EDGE_MAX: usize = usize::MAX;\n',
    ):
        fixed.append("crates/ui-egui/src/region.rs (mobile draft constants)")

    if fix(
        "crates/ui-egui/src/region.rs",
        '    if !v.windows {\n'
        '        // the whole frame at the size it is drawn (a whole-frame diagnostic has no\n'
        '        // window); while a slider drags, a canvas-sized draft as with windows: a drag at 1:1 must\n'
        '        // not render the photo\'s every pixel each frame\n'
        '        let long = if v.draft.is_some() { drawn_long.min(canvas_long) } else { drawn_long };\n'
        '        let main_edge = settings.loupe_edge(long * scale, v.native_long, v.texture_side);\n'
        '        return LoupePlan { main_edge, window_edge: None };\n'
        '    }\n'
        '    // a user who chose a size above the preview source level (3840, 5120) means it; otherwise the\n'
        '    // original is not decoded for the whole-frame render\n'
        '    let source_cap = if settings.preview_limit == 0 { lightcraft_engine::SourceLevel::Preview.max_edge() } else { settings.preview_limit as usize };\n'
        '    let edge_at = |scale: f32| settings.loupe_edge(drawn_long.min(canvas_long) * scale, v.native_long, v.texture_side).min(source_cap);\n'
        '    let frame_edge = settings.window_frame_edge(drawn_long, v.native_long);\n'
        '    // a user who capped the preview size has chosen speed over sharpness at fit\n'
        '    let fit = drawn_long <= canvas_long * 1.05;\n'
        '    // (against the undrafted whole-frame render: a drag must not switch the window off and on)\n'
        '    let window_edge = (frame_edge as f32 > edge_at(1.0) as f32 * WINDOW_RATIO && !(fit && settings.preview_limit != 0)).then_some(frame_edge);\n'
        '    // with a window over it, the whole-frame draft is hidden (it feeds the histogram and stands in\n'
        '    // where the window has no pixels yet): the small draft does, and the window keeps the frame time\n'
        '    let scale = if window_edge.is_some() && v.draft.is_some() { scale.min(CPU_DRAFT_SCALE) } else { scale };\n'
        '    LoupePlan { main_edge: edge_at(scale), window_edge }',
        '    if !v.windows {\n'
        '        // the whole frame at the size it is drawn (a whole-frame diagnostic has no\n'
        '        // window); while a slider drags, a canvas-sized draft as with windows: a drag at 1:1 must\n'
        '        // not render the photo\'s every pixel each frame\n'
        '        let long = if v.draft.is_some() { drawn_long.min(canvas_long) } else { drawn_long };\n'
        '        let mut main_edge = settings.loupe_edge(long * scale, v.native_long, v.texture_side);\n'
        '        if v.draft.is_some() {\n'
        '            main_edge = main_edge.min(DRAFT_EDGE_MAX);\n'
        '        }\n'
        '        return LoupePlan { main_edge, window_edge: None };\n'
        '    }\n'
        '    // a user who chose a size above the preview source level (3840, 5120) means it; otherwise the\n'
        '    // original is not decoded for the whole-frame render\n'
        '    let source_cap = if settings.preview_limit == 0 { lightcraft_engine::SourceLevel::Preview.max_edge() } else { settings.preview_limit as usize };\n'
        '    let edge_at = |scale: f32| settings.loupe_edge(drawn_long.min(canvas_long) * scale, v.native_long, v.texture_side).min(source_cap);\n'
        '    let frame_edge = settings.window_frame_edge(drawn_long, v.native_long);\n'
        '    // a user who capped the preview size has chosen speed over sharpness at fit\n'
        '    let fit = drawn_long <= canvas_long * 1.05;\n'
        '    // (against the undrafted whole-frame render: a drag must not switch the window off and on)\n'
        '    let window_edge = (frame_edge as f32 > edge_at(1.0) as f32 * WINDOW_RATIO && !(fit && settings.preview_limit != 0)).then_some(frame_edge);\n'
        '    // with a window over it, the whole-frame draft is hidden (it feeds the histogram and stands in\n'
        '    // where the window has no pixels yet): the small draft does, and the window keeps the frame time\n'
        '    let scale = if window_edge.is_some() && v.draft.is_some() { scale.min(CPU_DRAFT_SCALE) } else { scale };\n'
        '    let mut main_edge = edge_at(scale);\n'
        '    if v.draft.is_some() {\n'
        '        main_edge = main_edge.min(DRAFT_EDGE_MAX);\n'
        '    }\n'
        '    LoupePlan { main_edge, window_edge }',
    ):
        fixed.append("crates/ui-egui/src/region.rs (clamp mobile draft to DRAFT_EDGE_MAX)")

    # 2. `wait_for_draft` lockout: previous render at rest (25-50ms) made `last_main_ms * 1.5 >= budget`
    #    fail on the first draft frame, so wait_for_draft never waited during drags. On Android, wait
    #    when GPU is available so fast 960px drafts show in the very same frame without backlog lag.
    if fix(
        "crates/ui-egui/src/render.rs",
        '    #[cfg(not(target_arch = "wasm32"))]\n'
        '    pub fn wait_for_draft(&mut self, ctx: &egui::Context, session: &mut Session, budget: std::time::Duration) {\n'
        '        if self.offload.is_some() || self.last_main_ms * 1.5 >= budget.as_secs_f64() * 1e3 {\n'
        '            return;\n'
        '        }',
        '    #[cfg(not(target_arch = "wasm32"))]\n'
        '    pub fn wait_for_draft(&mut self, ctx: &egui::Context, session: &mut Session, budget: std::time::Duration) {\n'
        '        #[cfg(target_os = "android")]\n'
        '        let skip_wait = self.offload.is_some() || (!lightcraft_engine::gpu::available() && self.last_main_ms > 80.0);\n'
        '        #[cfg(not(target_os = "android"))]\n'
        '        let skip_wait = self.offload.is_some() || self.last_main_ms * 1.5 >= budget.as_secs_f64() * 1e3;\n'
        '        if skip_wait {\n'
        '            return;\n'
        '        }',
    ):
        fixed.append("crates/ui-egui/src/render.rs (wait_for_draft Android GPU support)")

    # 3. Provide sufficient budget (~10ms) on Android for fast drafts to complete synchronously.
    if fix(
        "crates/ui-egui/src/panels/detail.rs",
        '        #[cfg(not(target_arch = "wasm32"))]\n'
        '        if interacting && whole_draft {\n'
        '            let frame = ui.input(|i| i.predicted_dt).clamp(1.0 / 240.0, 1.0 / 30.0);\n'
        '            // (a frame time that is not a number waits for nothing)\n'
        '            let budget = std::time::Duration::try_from_secs_f32(frame * 0.4).unwrap_or_default();\n'
        '            app.renderer.wait_for_draft(ui.ctx(), &mut app.session, budget);\n'
        '        }',
        '        #[cfg(not(target_arch = "wasm32"))]\n'
        '        if interacting && whole_draft {\n'
        '            let frame = ui.input(|i| i.predicted_dt).clamp(1.0 / 240.0, 1.0 / 30.0);\n'
        '            // (a frame time that is not a number waits for nothing)\n'
        '            #[cfg(target_os = "android")]\n'
        '            let budget = std::time::Duration::try_from_secs_f32(frame.max(1.0 / 60.0) * 0.6).unwrap_or(std::time::Duration::from_millis(10));\n'
        '            #[cfg(not(target_os = "android"))]\n'
        '            let budget = std::time::Duration::try_from_secs_f32(frame * 0.4).unwrap_or_default();\n'
        '            app.renderer.wait_for_draft(ui.ctx(), &mut app.session, budget);\n'
        '        }',
    ):
        fixed.append("crates/ui-egui/src/panels/detail.rs (Android wait_for_draft budget)")

    # Android memory/thread caps: the preview JobPool, soft-paint bands, GPU kernel compiler and
    # catalog checker otherwise scale to every logical core (8 on big.LITTLE) and use a desktop
    # memory budget (quarter RAM, up to 1.5 GiB) that leaves too little for the GPU canvas.
    if "fn budget_for(total: Option<usize>) -> usize {" in read("crates/engine/src/memory.rs") and fix(
        "crates/engine/src/memory.rs",
        "fn budget_for(total: Option<usize>) -> usize {\n"
        "    let cap = 3usize << 29; // 1.5 GiB\n"
        "    match total {\n"
        "        // at least a byte: 0 means \"not computed yet\" to [`budget`]\n"
        "        Some(ram) => (ram / 4).clamp(1, cap),\n"
        "        None => cap,\n"
        "    }\n"
        "}\n",
        "fn budget_for(total: Option<usize>) -> usize {\n"
        "    #[cfg(target_os = \"android\")]\n"
        "    {\n"
        "        let cap = 512usize << 20;\n"
        "        return match total {\n"
        "            Some(ram) => (ram / 8).clamp(1, cap),\n"
        "            None => cap,\n"
        "        };\n"
        "    }\n"
        "    #[cfg(not(target_os = \"android\"))]\n"
        "    {\n"
        "        let cap = 3usize << 29; // 1.5 GiB\n"
        "        match total {\n"
        "            // at least a byte: 0 means \"not computed yet\" to [`budget`]\n"
        "            Some(ram) => (ram / 4).clamp(1, cap),\n"
        "            None => cap,\n"
        "        }\n"
        "    }\n"
        "}\n",
    ):
        fixed.append("crates/engine/src/memory.rs (Android memory budget cap)")
    if fix(
        "crates/preview/src/pool.rs",
        "            std::thread::available_parallelism().map(|n| n.get().saturating_sub(1)).unwrap_or(4).clamp(2, 8)\n",
        "            std::thread::available_parallelism().map(|n| n.get().saturating_sub(1)).unwrap_or(4).clamp(2, if cfg!(target_os = \"android\") { 4 } else { 8 })\n",
    ):
        fixed.append("crates/preview/src/pool.rs (Android preview worker cap)")
    if fix(
        "crates/ui-egui/src/softpaint.rs",
        "    if cfg!(target_arch = \"wasm32\") { 1 } else { std::thread::available_parallelism().map_or(1, |n| n.get()).min(16) }\n",
        "    if cfg!(target_arch = \"wasm32\") { 1 } else { std::thread::available_parallelism().map_or(1, |n| n.get()).min(if cfg!(target_os = \"android\") { 4 } else { 16 }) }\n",
    ):
        fixed.append("crates/ui-egui/src/softpaint.rs (Android softpaint thread cap)")
    if fix(
        "crates/gpu/src/ctx.rs",
        "    let workers = std::thread::available_parallelism().map_or(1, |n| n.get()).min(jobs.len()).saturating_sub(1);\n",
        "    let max_workers = if cfg!(target_os = \"android\") { 4 } else { usize::MAX };\n"
        "    let workers = std::thread::available_parallelism().map_or(1, |n| n.get()).min(jobs.len()).min(max_workers).saturating_sub(1);\n",
    ):
        fixed.append("crates/gpu/src/ctx.rs (Android GPU kernel compile worker cap)")
    if fix(
        "crates/catalog/src/local.rs",
        "        let threads = std::thread::available_parallelism().map_or(1, |n| n.get()).min(8);\n",
        "        let threads = std::thread::available_parallelism().map_or(1, |n| n.get()).min(if cfg!(target_os = \"android\") { 4 } else { 8 });\n",
    ):
        fixed.append("crates/catalog/src/local.rs (Android catalog check thread cap)")

elif app == "deckcraft":
    # Ensure system_font_dirs discovers Android system fonts, shared storage Fonts folder,
    # and app-private fonts folders (#229).
    if fix(
        "crates/fonts/src/fontdb.rs",
        '        dirs.extend(["/run/host/fonts", "/run/host/local-fonts", "/run/host/user-fonts"].map(Into::into));',
        '        dirs.extend(["/run/host/fonts", "/run/host/local-fonts", "/run/host/user-fonts", "/system/fonts", "/product/fonts", "/storage/emulated/0/Fonts", "/sdcard/Fonts"].map(Into::into));\n'
        '        if let Some(store) = std::env::var_os("CRAFT_FONT_STORE").map(std::path::PathBuf::from) {\n'
        '            dirs.push(store);\n'
        '        }\n'
        '        if let Some(cfg) = std::env::var_os("XDG_CONFIG_HOME").map(std::path::PathBuf::from) {\n'
        '            dirs.push(cfg.join("deckcraft/fonts"));\n'
        '            dirs.push(cfg.join("fonts"));\n'
        '        }',
    ):
        fixed.append("crates/fonts/src/fontdb.rs (Android system and user font directories)")
    # On single-viewport Android, `ctx.show_viewport_immediate("deckcraft_presenter", ...)` embeds
    # Presenter View as an `egui::Window` (Order::Middle) inside the root viewport. `handle_clicks`
    # runs before `presenter_window` and only skipped the bottom bar, so tapping `◀ Previous` first
    # advanced the audience slide (+1) and then Presenter View went back (-1), leaving the slide
    # unchanged (and `Next ▶` skipped 2 slides). Treat any pointer over a non-Background layer as a
    # control hit so taps inside Presenter View never bleed through to the audience slide.
    if fix(
        "crates/ui-egui/src/show/zoom.rs",
        "    pub(super) fn reading_bar_hit(&self, ctx: &egui::Context) -> bool {\n"
        "        // Clicks on the on-screen controls must not also advance.\n"
        "        ctx.input(|i| i.pointer.interact_pos()).is_some_and(|p| {\n"
        "            let r = ctx.content_rect();\n"
        "            (self.reading && p.y > r.max.y - 34.0) || (!self.reading && tool_bar_rect(r).expand(8.0).contains(p))\n"
        "        })\n"
        "    }",
        "    pub(super) fn reading_bar_hit(&self, ctx: &egui::Context) -> bool {\n"
        "        // Clicks on the on-screen controls or an embedded Presenter View window must not also advance.\n"
        "        ctx.input(|i| i.pointer.interact_pos()).is_some_and(|p| {\n"
        "            let r = ctx.content_rect();\n"
        "            ctx.layer_id_at(p).is_some_and(|l| l.order != egui::Order::Background)\n"
        "                || (self.reading && p.y > r.max.y - 34.0)\n"
        "                || (!self.reading && tool_bar_rect(r).expand(8.0).contains(p))\n"
        "        })\n"
        "    }",
    ):
        fixed.append("crates/ui-egui/src/show/zoom.rs (ignore embedded Presenter View clicks on audience slide)")
    if fix(
        "crates/ui-egui/src/show/ui.rs",
        "    if secondary && !show.ended && !show.grid && show.zoom.is_none() && !show.zoom_arm {\n"
        "        out.actions.push(show.state.prev(doc));\n"
        "    }",
        "    if secondary && !show.ended && !show.grid && show.zoom.is_none() && !show.zoom_arm && !show.reading_bar_hit(ctx) {\n"
        "        out.actions.push(show.state.prev(doc));\n"
        "    }",
    ):
        fixed.append("crates/ui-egui/src/show/ui.rs (ignore secondary clicks over Presenter View/controls)")
    # Presenter View has a dark background; its A- and A+ speaker-notes font-size buttons used
    # default light-theme buttons (dark text on dark fill). Style them to match the other buttons.
    if fix(
        "crates/ui-egui/src/show/presenter.rs",
        '                    if ui.button("A-").clicked() {\n'
        "                        show.nudge_notes(-NOTES_STEP);\n"
        "                    }\n"
        '                    ui.label(egui::RichText::new(format!("{}", show.notes_px as i32)).size(13.0).color(Color32::from_gray(200)));\n'
        '                    if ui.button("A+").clicked() {',
        '                    let note_btn = |ui: &mut Ui, s: &str| {\n'
        "                        ui.add(egui::Button::new(egui::RichText::new(s).size(13.0).color(Color32::WHITE)).fill(Color32::from_gray(60)))\n"
        "                    };\n"
        '                    if note_btn(ui, "A-").clicked() {\n'
        "                        show.nudge_notes(-NOTES_STEP);\n"
        "                    }\n"
        '                    ui.label(egui::RichText::new(format!("{}", show.notes_px as i32)).size(13.0).color(Color32::from_gray(200)));\n'
        '                    if note_btn(ui, "A+").clicked() {',
    ):
        fixed.append("crates/ui-egui/src/show/presenter.rs (high-contrast A-/A+ notes buttons)")
    # Preferences › General: off-by-default toggle for the Android virtual trackpad.
    if fix(
        "crates/ui-egui/src/dialogs/body.rs",
        '        ui.radio_value(units, deckcraft_geom::Unit::Inches, "Inches");\n'
        '        ui.radio_value(units, deckcraft_geom::Unit::Centimeters, "Centimeters");\n'
        "    });\n",
        '        ui.radio_value(units, deckcraft_geom::Unit::Inches, "Inches");\n'
        '        ui.radio_value(units, deckcraft_geom::Unit::Centimeters, "Centimeters");\n'
        "    });\n"
        + virtual_trackpad_toggle_rs("    ")
        + "\n",
    ):
        fixed.append("crates/ui-egui/src/dialogs/body.rs (Android virtual trackpad toggle)")

    # Android performance: cap the decoded picture/GIF caches, UI font-face budgets and the
    # rasterizer's worker count (vello_cpu otherwise spawns up to 8 threads per render and the
    # picture cache keeps 512 MB of decoded pixmaps).
    if fix(
        "crates/render/src/images.rs",
        "const BUDGET: usize = 512 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst BUDGET: usize = 192 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst BUDGET: usize = 512 << 20;\n",
    ):
        fixed.append("crates/render/src/images.rs (Android decoded picture cache cap)")
    if fix(
        "crates/render/src/images.rs",
        "const GIF_BUDGET: usize = 64 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst GIF_BUDGET: usize = 32 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst GIF_BUDGET: usize = 64 << 20;\n",
    ):
        fixed.append("crates/render/src/images.rs (Android GIF frame budget cap)")
    if fix(
        "crates/render/src/images.rs",
        "const GIF_CACHE_BUDGET: usize = 192 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst GIF_CACHE_BUDGET: usize = 64 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst GIF_CACHE_BUDGET: usize = 192 << 20;\n",
    ):
        fixed.append("crates/render/src/images.rs (Android GIF cache cap)")
    if fix(
        "crates/ui-egui/src/canvas/picture.rs",
        "    if cfg!(target_arch = \"wasm32\") { 0 } else { std::thread::available_parallelism().map(|n| n.get().min(8) as u16).unwrap_or(0) }\n",
        "    if cfg!(target_arch = \"wasm32\") { 0 } else { std::thread::available_parallelism().map(|n| n.get().min(if cfg!(target_os = \"android\") { 4 } else { 8 }) as u16).unwrap_or(0) }\n",
    ):
        fixed.append("crates/ui-egui/src/canvas/picture.rs (Android picture raster thread cap)")
    if fix(
        "crates/ui-egui/src/show/render.rs",
        "    if cfg!(target_arch = \"wasm32\") { 0 } else { std::thread::available_parallelism().map(|n| n.get().min(8) as u16).unwrap_or(0) }\n",
        "    if cfg!(target_arch = \"wasm32\") { 0 } else { std::thread::available_parallelism().map(|n| n.get().min(if cfg!(target_os = \"android\") { 4 } else { 8 }) as u16).unwrap_or(0) }\n",
    ):
        fixed.append("crates/ui-egui/src/show/render.rs (Android show backdrop raster thread cap)")
    if fix(
        "crates/ui-egui/src/uifonts.rs",
        "const MAX_FACE_BYTES: usize = 128 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_FACE_BYTES: usize = 64 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_FACE_BYTES: usize = 128 << 20;\n",
    ):
        fixed.append("crates/ui-egui/src/uifonts.rs (Android UI font face cap)")
    if fix(
        "crates/ui-egui/src/uifonts.rs",
        "const MAX_AGGREGATE_BYTES: usize = 3 * MAX_FACE_BYTES;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_AGGREGATE_BYTES: usize = 96 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_AGGREGATE_BYTES: usize = 3 * MAX_FACE_BYTES;\n",
    ):
        fixed.append("crates/ui-egui/src/uifonts.rs (Android UI font aggregate cap)")
    if fix(
        "crates/render/src/text_draw.rs",
        "const GLYPH_CACHE_MAX_ELEMENTS: usize = 1 << 22;\n",
        "#[cfg(target_os = \"android\")]\nconst GLYPH_CACHE_MAX_ELEMENTS: usize = 1 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst GLYPH_CACHE_MAX_ELEMENTS: usize = 1 << 22;\n",
    ):
        fixed.append("crates/render/src/text_draw.rs (Android glyph outline cache cap)")
    if fix(
        "crates/engine/src/lib.rs",
        "pub const UNDO_BYTE_BUDGET: usize = 256 << 20;\n",
        "#[cfg(target_os = \"android\")]\npub const UNDO_BYTE_BUDGET: usize = 128 << 20;\n#[cfg(not(target_os = \"android\"))]\npub const UNDO_BYTE_BUDGET: usize = 256 << 20;\n",
    ):
        fixed.append("crates/engine/src/lib.rs (Android undo byte budget cap)")

elif app == "effectcraft":
    # The builder points HOME at app-private storage (fonts/config), so the Media Browser's
    # default Home folder showed only the app's own directory and shared footage was unreachable
    # (#284). On Android open the browser at shared storage instead; MANAGE_EXTERNAL_STORAGE
    # (requested by the builder shell) allows listing it once granted.
    if fix(
        "crates/engine/src/footage/media_browser.rs",
        '/// The user\'s home folder (or `/`).\n'
        'pub fn home() -> String {\n'
        '    std::env::var("HOME").or_else(|_| std::env::var("USERPROFILE")).unwrap_or_else(|_| "/".into())\n'
        '}\n',
        '/// The user\'s home folder (or `/`).\n'
        'pub fn home() -> String {\n'
        '    #[cfg(target_os = "android")]\n'
        '    {\n'
        '        let shared = "/storage/emulated/0";\n'
        '        if std::path::Path::new(shared).is_dir() {\n'
        '            return shared.into();\n'
        '        }\n'
        '    }\n'
        '    std::env::var("HOME").or_else(|_| std::env::var("USERPROFILE")).unwrap_or_else(|_| "/".into())\n'
        '}\n',
    ):
        fixed.append("crates/engine/src/footage/media_browser.rs (Android shared-storage home; #284)")

    # Allow touch devices to apply effects and animation presets by tapping an already-selected row (#231).
    if fix(
        "crates/ui-egui/src/panels/effects_presets.rs",
        '    if resp.clicked() {\n'
        '        nav_click(&ctx, app, id);\n'
        '    }\n'
        '    if resp.double_clicked() {\n'
        '        *apply = Some(Apply::Effect(e.id.to_string()));\n'
        '    }',
        '    if resp.clicked() {\n'
        '        if selected {\n'
        '            *apply = Some(Apply::Effect(e.id.to_string()));\n'
        '        } else {\n'
        '            nav_click(&ctx, app, id);\n'
        '        }\n'
        '    }\n'
        '    if resp.double_clicked() {\n'
        '        *apply = Some(Apply::Effect(e.id.to_string()));\n'
        '    }',
    ):
        fixed.append("crates/ui-egui/src/panels/effects_presets.rs (tap selected effect row to apply)")
    if fix(
        "crates/ui-egui/src/panels/effects_presets.rs",
        '    if resp.clicked() {\n'
        '        nav_click(ui.ctx(), app, id);\n'
        '    }\n'
        '    if resp.drag_started() {\n'
        '        egui::DragAndDrop::set_payload(ui.ctx(), DragPayload::Preset { preset: preset.clone(), name: name.to_string() });\n'
        '    }\n'
        '    if resp.double_clicked() {\n'
        '        *apply = Some(Apply::Preset(preset));\n'
        '    }',
        '    if resp.clicked() {\n'
        '        if selected {\n'
        '            *apply = Some(Apply::Preset(preset.clone()));\n'
        '        } else {\n'
        '            nav_click(ui.ctx(), app, id);\n'
        '        }\n'
        '    }\n'
        '    if resp.drag_started() {\n'
        '        egui::DragAndDrop::set_payload(ui.ctx(), DragPayload::Preset { preset: preset.clone(), name: name.to_string() });\n'
        '    }\n'
        '    if resp.double_clicked() {\n'
        '        *apply = Some(Apply::Preset(preset));\n'
        '    }',
    ):
        fixed.append("crates/ui-egui/src/panels/effects_presets.rs (tap selected preset row to apply)")
    # 0. Allow unsafe code in workspace for hardware surface interop.
    if fix(
        "Cargo.toml",
        'unsafe_code = "forbid"\n',
        'unsafe_code = "allow"\n',
    ):
        fixed.append("Cargo.toml (unsafe_code = allow)")

    # 1. Add ndk dependency to crates/media/Cargo.toml for AMediaCodec.
    if fix(
        "crates/media/Cargo.toml",
        'log = { workspace = true }\n',
        'log = { workspace = true }\n\n'
        '[target.\'cfg(target_os = "android")\'.dependencies]\n'
        'ndk = { version = "0.9", features = ["media"], default-features = false }\n'
        'ndk-sys = "0.6"\n',
    ):
        fixed.append("crates/media/Cargo.toml (ndk dependency)")

    # 1b. Add filmcraft-isobmff to crates/media/Cargo.toml for android_mediacodec.rs SampleEntry.
    root_cargo = src / "Cargo.toml"
    fc_rev = "e7345f6e04a9bb921c2613a6aa92d162edf39b3b"
    if root_cargo.is_file():
        m = re.search(r'filmcraft-codecs\s*=\s*\{[^}]*rev\s*=\s*"([^"]+)"', root_cargo.read_text())
        if m:
            fc_rev = m.group(1)
    media_cargo = src / "crates/media/Cargo.toml"
    if media_cargo.is_file() and "filmcraft-isobmff" not in media_cargo.read_text():
        if fix(
            "crates/media/Cargo.toml",
            'ndk-sys = "0.6"\n',
            f'ndk-sys = "0.6"\nfilmcraft-isobmff = {{ git = "https://github.com/storytold/filmcraft", rev = "{fc_rev}" }}\n',
        ):
            fixed.append("crates/media/Cargo.toml (filmcraft-isobmff dependency)")

    # 2. Copy android_decoder.rs to crates/media/src/android_mediacodec.rs.
    dec_target = src / "crates/media/src/android_mediacodec.rs"
    dec_tmpl = ROOT / "templates/effectcraft/android_decoder.rs"
    if not dec_tmpl.exists():
        dec_tmpl = Path.cwd() / "templates/effectcraft/android_decoder.rs"
    if dec_tmpl.exists() and dec_target.parent.is_dir():
        content = dec_tmpl.read_text()
        if not dec_target.exists() or dec_target.read_text() != content:
            dec_target.write_text(content)
            fixed.append("crates/media/src/android_mediacodec.rs (copied from template)")

    # 3. Expose android_mediacodec in crates/media/src/lib.rs.
    if fix(
        "crates/media/src/lib.rs",
        'mod pool;\n',
        'mod pool;\n'
        '#[cfg(target_os = "android")]\n'
        'pub mod android_mediacodec;\n',
    ):
        fixed.append("crates/media/src/lib.rs (android_mediacodec module)")

    # 4. Register android_mediacodec decoder in crates/media/src/pool.rs.
    if fix(
        "crates/media/src/pool.rs",
        '    pub fn with_budget(bytes: usize) -> Self {\n        Self {\n',
        '    pub fn with_budget(bytes: usize) -> Self {\n'
        '        #[cfg(target_os = "android")]\n'
        '        {\n'
        '            static REG: std::sync::Once = std::sync::Once::new();\n'
        '            REG.call_once(|| {\n'
        '                crate::android_mediacodec::register();\n'
        '            });\n'
        '        }\n'
        '        Self {\n',
    ):
        fixed.append("crates/media/src/pool.rs (register android_mediacodec)")

    # 5. Add ndk dependency to crates/export/Cargo.toml.
    if fix(
        "crates/export/Cargo.toml",
        'log = { workspace = true }\n',
        'log = { workspace = true }\n\n'
        '[target.\'cfg(target_os = "android")\'.dependencies]\n'
        'ndk = { version = "0.9", features = ["media"], default-features = false }\n'
        'ndk-sys = "0.6"\n',
    ):
        fixed.append("crates/export/Cargo.toml (ndk dependency)")

    export_cargo = src / "crates/export/Cargo.toml"
    if export_cargo.is_file() and "filmcraft-isobmff" not in export_cargo.read_text():
        if fix(
            "crates/export/Cargo.toml",
            'ndk-sys = "0.6"\n',
            f'ndk-sys = "0.6"\nfilmcraft-isobmff = {{ git = "https://github.com/storytold/filmcraft", rev = "{fc_rev}" }}\n',
        ):
            fixed.append("crates/export/Cargo.toml (filmcraft-isobmff dependency)")

    # 6. Copy android_encoder.rs to crates/export/src/android_mediacodec.rs.
    enc_target = src / "crates/export/src/android_mediacodec.rs"
    enc_tmpl = ROOT / "templates/effectcraft/android_encoder.rs"
    if not enc_tmpl.exists():
        enc_tmpl = Path.cwd() / "templates/effectcraft/android_encoder.rs"
    if enc_tmpl.exists() and enc_target.parent.is_dir():
        content = enc_tmpl.read_text()
        if not enc_target.exists() or enc_target.read_text() != content:
            enc_target.write_text(content)
            fixed.append("crates/export/src/android_mediacodec.rs (copied from template)")

    # 7. Expose android_mediacodec in crates/export/src/lib.rs and use in crates/export/src/encode.rs.
    if fix(
        "crates/export/src/lib.rs",
        'mod encode;\n',
        'mod encode;\n'
        '#[cfg(target_os = "android")]\n'
        'pub(crate) mod android_mediacodec;\n',
    ):
        fixed.append("crates/export/src/lib.rs (android_mediacodec module)")

    if fix(
        "crates/export/src/encode.rs",
        'struct H264 {\n',
        '#[cfg(target_os = "android")]\n'
        'use crate::android_mediacodec;\n\n'
        'struct H264 {\n',
    ):
        fixed.append("crates/export/src/encode.rs (use android_mediacodec)")

    if fix(
        "crates/export/src/encode.rs",
        '        OutputFormat::H264 => Box::new(H264::new(w, h, rate, job.output.bitrate_kbps, codes)?),\n',
        '        OutputFormat::H264 => {\n'
        '            #[cfg(target_os = "android")]\n'
        '            {\n'
        '                if let Ok(hw) = android_mediacodec::AndroidH264::new(w, h, rate, job.output.bitrate_kbps, codes) {\n'
        '                    Box::new(hw)\n'
        '                } else {\n'
        '                    Box::new(H264::new(w, h, rate, job.output.bitrate_kbps, codes)?)\n'
        '                }\n'
        '            }\n'
        '            #[cfg(not(target_os = "android"))]\n'
        '            Box::new(H264::new(w, h, rate, job.output.bitrate_kbps, codes)?)\n'
        '        },\n',
    ):
        fixed.append("crates/export/src/encode.rs (dispatch H.264 to android_mediacodec)")

    # 8. Default export directory: Movies on Android in crates/engine/src/render_queue.rs.
    if fix(
        "crates/engine/src/render_queue.rs",
        'pub(crate) fn default_output_base(home: Option<std::path::PathBuf>) -> Option<std::path::PathBuf> {\n',
        'pub(crate) fn default_output_base(home: Option<std::path::PathBuf>) -> Option<std::path::PathBuf> {\n'
        '    #[cfg(target_os = "android")]\n'
        '    {\n'
        '        for candidate in ["/storage/emulated/0/Movies", "/sdcard/Movies", "/storage/emulated/0/Download", "/sdcard/Download"] {\n'
        '            let p = std::path::Path::new(candidate);\n'
        '            if p.exists() || p.parent().map(|par| par.is_dir()).unwrap_or(false) {\n'
        '                let _ = std::fs::create_dir_all(p);\n'
        '                if p.is_dir() {\n'
        '                    return Some(p.to_path_buf());\n'
        '                }\n'
        '            }\n'
        '        }\n'
        '    }\n',
    ):
        fixed.append("crates/engine/src/render_queue.rs (default export dir to Movies on Android)")

    # 9. Roto Brush / Face Tracking model downloads (#30): upstream runs the system `curl`, which
    # stock Android does not ship ("downloading needs curl"). Download in-process with ureq there:
    # the same ureq build (rustls + ring, platform verifier) craft-update already links into the
    # Android app, so no new crate is built, and lib/vendoring.sh's rustls-platform-verifier copy
    # checks certificates against Mozilla's roots. Same behaviour as `curl -fsSL --retry 2
    # --connect-timeout 20 -o <tmp>`, plus read time-outs so a stalled server cannot hold the
    # model worker forever; the unchanged code after it then verifies size and SHA-256 and writes
    # the model atomically. Desktop keeps curl.
    models_rs = "crates/engine/src/analysis/models.rs"
    curl_download = (
        '        let out = std::process::Command::new("curl")\n'
        '            .args(["-fsSL", "--retry", "2", "--connect-timeout", "20", "-o"])\n'
        '            .arg(&tmp)\n'
        '            .arg(m.url)\n'
        '            .output()\n'
        '            .map_err(|e| format!("downloading needs curl ({e}); or download {} in a browser and use Install from File", m.url))?;\n'
        '        if !out.status.success() {\n'
        '            let _ = std::fs::remove_file(&tmp);\n'
        '            return Err(format!("download failed: {}", String::from_utf8_lossy(&out.stderr).trim()));\n'
        '        }\n'
    )
    android_download_marker = "// ArtCraft Android: no `curl` on Android"
    android_download = (
        f'        {android_download_marker}; download with ureq (rustls) instead.\n'
        '        #[cfg(target_os = "android")]\n'
        '        {\n'
        '            /// One attempt; `Err((retry, why))`. As with `curl --retry 2`, two more tries follow\n'
        '            /// time-outs, network errors and HTTP 408/429/5xx; other HTTP errors and errors\n'
        '            /// writing the file fail at once.\n'
        '            fn fetch(agent: &ureq::Agent, url: &str, to: &Path, max: u64) -> std::result::Result<(), (bool, String)> {\n'
        '                use std::io::{Read, Write};\n'
        '                let mut resp = agent.get(url).call().map_err(|e| {\n'
        '                    let retry = matches!(e, ureq::Error::Timeout(_) | ureq::Error::Io(_) | ureq::Error::ConnectionFailed | ureq::Error::StatusCode(408 | 429 | 500 | 502 | 503 | 504));\n'
        '                    (retry, e.to_string())\n'
        '                })?;\n'
        '                let cannot_write = |e: std::io::Error| (false, format!("cannot write {}: {e}", to.display()));\n'
        '                let mut file = std::fs::File::create(to).map_err(cannot_write)?;\n'
        '                let mut body = resp.body_mut().as_reader().take(max);\n'
        '                let mut buf = vec![0; 1 << 16];\n'
        '                loop {\n'
        '                    match body.read(&mut buf) {\n'
        '                        Ok(0) => return Ok(()),\n'
        '                        Ok(n) => file.write_all(&buf[..n]).map_err(cannot_write)?,\n'
        '                        Err(e) if e.kind() == std::io::ErrorKind::Interrupted => {}\n'
        '                        Err(e) => return Err((true, e.to_string())),\n'
        '                    }\n'
        '                }\n'
        '            }\n'
        '            let agent = ureq::Agent::config_builder()\n'
        '                .tls_config(ureq::tls::TlsConfig::builder().root_certs(ureq::tls::RootCerts::PlatformVerifier).build())\n'
        '                .timeout_connect(Some(Duration::from_secs(20)))\n'
        '                // A server that stops sending fails the try (and is retried) instead of blocking forever.\n'
        '                .timeout_recv_response(Some(Duration::from_secs(60)))\n'
        '                .timeout_per_read(Some(Duration::from_secs(30)))\n'
        '                .build()\n'
        '                .new_agent();\n'
        '            // Read at most one byte past the published size: a longer file then fails the size check.\n'
        '            let mut tries = 0;\n'
        '            while let Err((retry, why)) = fetch(&agent, m.url, &tmp, m.size + 1) {\n'
        '                tries += 1;\n'
        '                if !retry || tries > 2 {\n'
        '                    let _ = std::fs::remove_file(&tmp);\n'
        '                    return Err(format!("download failed: {why}; or download {} in a browser and use Install from File", m.url));\n'
        '                }\n'
        '                std::thread::sleep(Duration::from_secs(1 << tries));\n'
        '            }\n'
        '        }\n'
        '        #[cfg(not(target_os = "android"))]\n'
        '        {\n'
        + "".join("    " + line for line in curl_download.splitlines(True))
        + '        }\n'
    )
    if fix(models_rs, curl_download, android_download):
        fixed.append(f"{models_rs} (download models without curl on Android)")
    elif 'Command::new("curl")' in read(models_rs) and android_download_marker not in read(models_rs):
        print(f"  Note: {title}'s model download changed upstream; skipped the Android no-curl download patch in {models_rs}")
    # 10. Plug-in Library downloads: library.rs runs the same system `curl` (https-only,
    # GitHub-host allowlist checked against the final URL, size-capped). On Android, fetch
    # with ureq instead (`https_only` enforces the proto restriction, the read is capped at
    # max + 1 so oversized downloads still fail the size check, and the final URL goes
    # through the same `source()` allowlist check as curl's %{url_effective}). Desktop keeps curl.
    library_rs = "crates/engine/src/system/library.rs"
    library_curl = (
        '            let out = std::process::Command::new("curl")\n'
        '                .args([\n'
        '                    "-q",\n'
        '                    "--globoff",\n'
        '                    "-fsSL",\n'
        '                    "--proto",\n'
        '                    "=https",\n'
        '                    "--proto-redir",\n'
        '                    "=https",\n'
        '                    "--max-redirs",\n'
        '                    "5",\n'
        '                    "-w",\n'
        '                    "%{url_effective}",\n'
        '                    "--retry",\n'
        '                    "2",\n'
        '                    "--connect-timeout",\n'
        '                    "20",\n'
        '                    "--max-time",\n'
        '                    "900",\n'
        '                ])\n'
        '                .args(["--max-filesize", &max.to_string(), "-o"])\n'
        '                .arg(&tmp)\n'
        '                .arg(url)\n'
        '                .output()\n'
        '                .map_err(|e| format!("downloading needs curl ({e})"))?;\n'
        "            // The size is checked before reading: `--max-filesize` can't stop a stream of unknown length.\n"
        '            let too_big = std::fs::metadata(&tmp).is_ok_and(|m| m.len() > max);\n'
        '            let bytes = if too_big {\n'
        '                Err(format!("the download is larger than {} MB", max >> 20))\n'
        '            } else if out.status.success() {\n'
        '                // Redirects are followed, so check where the download ended up.\n'
        '                let end = String::from_utf8_lossy(&out.stdout).trim().to_string();\n'
        '                match source(&end, None) {\n'
        '                    Ok(Source::Https(_)) => std::fs::read(&tmp).map_err(|e| format!("cannot read the download: {e}")),\n'
        '                    _ => Err(format!("`{url}` redirected to `{end}`, which isn\'t on GitHub")),\n'
        '                }\n'
        '            } else {\n'
        '                Err(format!("download failed: {}", String::from_utf8_lossy(&out.stderr).trim()))\n'
        '            };\n'
    )
    library_android = (
        f'        {android_download_marker}; download plug-ins with ureq (rustls) instead.\n'
        '        #[cfg(target_os = "android")]\n'
        '        let bytes = {\n'
        '            /// One attempt; `Err((retry, why))` and, on success, the final URL after redirects.\n'
        '            fn fetch(agent: &ureq::Agent, url: &str, to: &Path, max: u64) -> std::result::Result<String, (bool, String)> {\n'
        '                use std::io::{Read, Write};\n'
        '                use ureq::ResponseExt as _;\n'
        '                let mut resp = agent.get(url).call().map_err(|e| {\n'
        '                    let retry = matches!(e, ureq::Error::Timeout(_) | ureq::Error::Io(_) | ureq::Error::ConnectionFailed | ureq::Error::StatusCode(408 | 429 | 500 | 502 | 503 | 504));\n'
        '                    (retry, e.to_string())\n'
        '                })?;\n'
        '                let end = resp.get_uri().to_string();\n'
        '                let cannot_write = |e: std::io::Error| (false, format!("cannot write {}: {e}", to.display()));\n'
        '                let mut file = std::fs::File::create(to).map_err(cannot_write)?;\n'
        '                let mut body = resp.body_mut().as_reader().take(max);\n'
        '                let mut buf = vec![0; 1 << 16];\n'
        '                loop {\n'
        '                    match body.read(&mut buf) {\n'
        '                        Ok(0) => return Ok(end),\n'
        '                        Ok(n) => file.write_all(&buf[..n]).map_err(cannot_write)?,\n'
        '                        Err(e) if e.kind() == std::io::ErrorKind::Interrupted => {}\n'
        '                        Err(e) => return Err((true, e.to_string())),\n'
        '                    }\n'
        '                }\n'
        '            }\n'
        '            let agent = ureq::Agent::config_builder()\n'
        '                .tls_config(ureq::tls::TlsConfig::builder().root_certs(ureq::tls::RootCerts::PlatformVerifier).build())\n'
        '                .https_only(true)\n'
        '                .max_redirects(5)\n'
        '                .timeout_connect(Some(std::time::Duration::from_secs(20)))\n'
        '                .timeout_recv_response(Some(std::time::Duration::from_secs(60)))\n'
        '                .timeout_per_read(Some(std::time::Duration::from_secs(30)))\n'
        '                .timeout_global(Some(std::time::Duration::from_secs(900)))\n'
        '                .build()\n'
        '                .new_agent();\n'
        '            let mut tries = 0;\n'
        '            loop {\n'
        '                match fetch(&agent, url, &tmp, max + 1) {\n'
        '                    Ok(end) => break if std::fs::metadata(&tmp).is_ok_and(|m| m.len() > max) {\n'
        '                        Err(format!("the download is larger than {} MB", max >> 20))\n'
        '                    } else {\n'
        '                        match source(&end, None) {\n'
        '                            Ok(Source::Https(_)) => std::fs::read(&tmp).map_err(|e| format!("cannot read the download: {e}")),\n'
        '                            _ => Err(format!("`{url}` redirected to `{end}`, which isn\'t on GitHub")),\n'
        '                        }\n'
        '                    },\n'
        '                    Err((retry, why)) => {\n'
        '                        tries += 1;\n'
        '                        if !retry || tries > 2 {\n'
        '                            break Err(format!("download failed: {why}"));\n'
        '                        }\n'
        '                        std::thread::sleep(std::time::Duration::from_secs(1 << tries));\n'
        '                    }\n'
        '                }\n'
        '            }\n'
        '        };\n'
        '        #[cfg(not(target_os = "android"))]\n'
        '        let bytes = {\n'
        + "".join("    " + line for line in library_curl.splitlines(True))
        + '        };\n'
    )
    if fix(library_rs, library_curl, library_android):
        fixed.append(f"{library_rs} (download plug-ins without curl on Android)")
    elif 'Command::new("curl")' in read(library_rs) and android_download_marker not in read(library_rs):
        print(f"  Note: {title}'s plug-in library download changed upstream; skipped the Android no-curl download patch in {library_rs}")

    # ureq for that code, as its own `[target.'cfg(target_os = "android")'.dependencies.ureq]` table:
    # valid whether or not the crate already has an Android dependency table. Skipped when an
    # Android (or every-target) ureq is already declared, and when the result would not parse.
    engine_toml = "crates/engine/Cargo.toml"
    engine_text = read(engine_toml)
    if (android_download_marker in read(models_rs) or android_download_marker in read(library_rs)) and engine_text:
        import tomllib

        def android_ureq(manifest: dict) -> bool:
            tables = [manifest] + [
                spec for cfg, spec in manifest.get("target", {}).items()
                if "android" in cfg and not re.search(r'not\(\s*target_os\s*=\s*"android"', cfg)
            ]
            return any("ureq" in table.get("dependencies", {}) for table in tables)

        ureq_table = (
            "\n# ArtCraft Android: model downloads without curl (craft-update's ureq build).\n"
            "[target.'cfg(target_os = \"android\")'.dependencies.ureq]\n"
            'version = "3.5"\n'
            "default-features = false\n"
            'features = ["rustls-no-provider", "_ring", "gzip", "platform-verifier"]\n'
        )
        try:
            if not android_ureq(tomllib.loads(engine_text)):
                patched = engine_text.rstrip("\n") + "\n" + ureq_table
                if android_ureq(tomllib.loads(patched)):
                    (src / engine_toml).write_text(patched)
                    fixed.append(f"{engine_toml} (ureq for Android model downloads)")
        except tomllib.TOMLDecodeError as err:
            print(f"  Note: could not add ureq to {title}'s {engine_toml} ({err}); the Android model download will not build")

    # Android performance: EffectCraft otherwise reads no system memory on Android (memory() is
    # cfg(target_os="linux")), so the cache budget falls back to 5 GiB on a 3-4 GB phone. Enable
    # /proc/meminfo and cap the shared cache budget, preview/export budgets, GPU pools and worker
    # threads to mobile-friendly sizes.
    if fix(
        "crates/engine/src/system/sysinfo.rs",
        "    #[cfg(target_os = \"linux\")]\n"
        "    {\n"
        "        return parse_meminfo(&std::fs::read_to_string(\"/proc/meminfo\").ok()?);\n"
        "    }\n",
        "    #[cfg(any(target_os = \"linux\", target_os = \"android\"))]\n"
        "    {\n"
        "        return parse_meminfo(&std::fs::read_to_string(\"/proc/meminfo\").ok()?);\n"
        "    }\n",
    ):
        fixed.append("crates/engine/src/system/sysinfo.rs (Android /proc/meminfo)")
    if fix(
        "crates/engine/src/system/sysinfo.rs",
        "    #[cfg(any(target_os = \"linux\", target_os = \"macos\", target_os = \"freebsd\"))]\n"
        "    {\n"
        "        return parse_df(&run(\"df\", &[\"-Pk\", &path.to_string_lossy()])?);\n"
        "    }\n",
        "    #[cfg(any(target_os = \"linux\", target_os = \"android\", target_os = \"macos\", target_os = \"freebsd\"))]\n"
        "    {\n"
        "        return parse_df(&run(\"df\", &[\"-Pk\", &path.to_string_lossy()])?);\n"
        "    }\n",
    ):
        fixed.append("crates/engine/src/system/sysinfo.rs (Android disk_space)")
    if fix(
        "crates/engine/src/settings/prefs/queries.rs",
        "pub const FALLBACK_MEMORY_BUDGET: u64 = 5 << 30;\n",
        "#[cfg(target_os = \"android\")]\npub const FALLBACK_MEMORY_BUDGET: u64 = 512 << 20;\n#[cfg(not(target_os = \"android\"))]\npub const FALLBACK_MEMORY_BUDGET: u64 = 5 << 30;\n",
    ):
        fixed.append("crates/engine/src/settings/prefs/queries.rs (Android fallback cache budget)")
    if fix(
        "crates/engine/src/settings/prefs/queries.rs",
        "        let bytes = bytes.max(MIN_MEMORY_BUDGET);\n"
        "        MemoryBudget { bytes: usize::try_from(bytes).unwrap_or(usize::MAX), installed, reduced }\n",
        "        let bytes = bytes.max(MIN_MEMORY_BUDGET);\n"
        "        #[cfg(target_os = \"android\")]\n"
        "        let bytes = bytes.min(512 << 20).max(MIN_MEMORY_BUDGET);\n"
        "        MemoryBudget { bytes: usize::try_from(bytes).unwrap_or(usize::MAX), installed, reduced }\n",
    ):
        fixed.append("crates/engine/src/settings/prefs/queries.rs (Android cache budget cap)")
    if fix(
        "crates/ui-egui/src/frames.rs",
        "const MAX_KEEPERS: usize = 64;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_KEEPERS: usize = 16;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_KEEPERS: usize = 64;\n",
    ):
        fixed.append("crates/ui-egui/src/frames.rs (Android preview keeper cap)")
    if fix(
        "crates/ui-egui/src/frames.rs",
        "const GPU_BUDGET: usize = 1 << 30;\n",
        "#[cfg(target_os = \"android\")]\nconst GPU_BUDGET: usize = 256 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst GPU_BUDGET: usize = 1 << 30;\n",
    ):
        fixed.append("crates/ui-egui/src/frames.rs (Android GPU frame budget cap)")
    if fix(
        "crates/ui-egui/src/frames.rs",
        "const MAX_GPU_RENDERS: usize = 2;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_GPU_RENDERS: usize = 1;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_GPU_RENDERS: usize = 2;\n",
    ):
        fixed.append("crates/ui-egui/src/frames.rs (Android GPU render concurrency cap)")
    if fix(
        "crates/ui-egui/src/frames.rs",
        "        let threads = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(4).clamp(2, 16);\n",
        "        let threads = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(4).clamp(2, if cfg!(target_os = \"android\") { 4 } else { 16 });\n",
    ):
        fixed.append("crates/ui-egui/src/frames.rs (Android preview pool thread cap)")
    if fix(
        "crates/ui-egui/src/frames.rs",
        "            budget: 3 << 30,\n"
        "            gpu_budget: GPU_BUDGET,\n",
        "            budget: if cfg!(target_os = \"android\") { 512 << 20 } else { 3 << 30 },\n"
        "            gpu_budget: GPU_BUDGET,\n",
    ):
        fixed.append("crates/ui-egui/src/frames.rs (Android RAM preview cache cap)")
    if fix(
        "crates/media/src/pool.rs",
        "pub const DEFAULT_BUDGET: usize = 1 << 30;\n",
        "#[cfg(target_os = \"android\")]\npub const DEFAULT_BUDGET: usize = 256 << 20;\n#[cfg(not(target_os = \"android\"))]\npub const DEFAULT_BUDGET: usize = 1 << 30;\n",
    ):
        fixed.append("crates/media/src/pool.rs (Android media frame cache cap)")
    if fix(
        "crates/media/src/pool.rs",
        "            let n = std::thread::available_parallelism().map_or(4, |n| n.get()).clamp(4, 32);\n",
        "            let n = std::thread::available_parallelism().map_or(4, |n| n.get());\n"
        "            let n = if cfg!(target_os = \"android\") { n.clamp(2, 4) } else { n.clamp(4, 32) };\n",
    ):
        fixed.append("crates/media/src/pool.rs (Android decode thread cap)")
    if fix(
        "crates/media/src/craft_source.rs",
        "const MAX_CACHED_FRAMES: usize = 256;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_CACHED_FRAMES: usize = 64;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_CACHED_FRAMES: usize = 256;\n",
    ):
        fixed.append("crates/media/src/craft_source.rs (Android cached frame count cap)")
    if fix(
        "crates/media/src/craft_source.rs",
        "const MAX_CACHED_BYTES: usize = 384 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_CACHED_BYTES: usize = 128 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_CACHED_BYTES: usize = 384 << 20;\n",
    ):
        fixed.append("crates/media/src/craft_source.rs (Android cached frame bytes cap)")
    if fix(
        "crates/media/src/craft_source.rs",
        "const MAX_SHARED_APV_CACHE_BYTES: usize = 384 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_SHARED_APV_CACHE_BYTES: usize = 128 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_SHARED_APV_CACHE_BYTES: usize = 384 << 20;\n",
    ):
        fixed.append("crates/media/src/craft_source.rs (Android APV cache cap)")
    if fix(
        "crates/media/src/craft_source.rs",
        "fn worker_cap() -> usize {\n"
        "    std::thread::available_parallelism().map_or(4, |n| n.get()).clamp(1, MAX_WORKERS)\n"
        "}\n",
        "fn worker_cap() -> usize {\n"
        "    let cap = if cfg!(target_os = \"android\") { 4 } else { MAX_WORKERS };\n"
        "    std::thread::available_parallelism().map_or(4, |n| n.get()).clamp(1, cap)\n"
        "}\n",
    ):
        fixed.append("crates/media/src/craft_source.rs (Android decoder worker cap)")
    if fix(
        "crates/gpu/src/context.rs",
        "const POOL_BUDGET: usize = 256 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst POOL_BUDGET: usize = 96 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst POOL_BUDGET: usize = 256 << 20;\n",
    ):
        fixed.append("crates/gpu/src/context.rs (Android GPU working texture pool cap)")
    if fix(
        "crates/gpu/src/context.rs",
        "const STAGING_BUDGET: u64 = 256 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst STAGING_BUDGET: u64 = 96 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst STAGING_BUDGET: u64 = 256 << 20;\n",
    ):
        fixed.append("crates/gpu/src/context.rs (Android readback staging cap)")
    if fix(
        "crates/gpu/src/upload.rs",
        "pub(crate) const PICTURE_BUDGET: usize = 256 << 20;\n",
        "#[cfg(target_os = \"android\")]\npub(crate) const PICTURE_BUDGET: usize = 96 << 20;\n#[cfg(not(target_os = \"android\"))]\npub(crate) const PICTURE_BUDGET: usize = 256 << 20;\n",
    ):
        fixed.append("crates/gpu/src/upload.rs (Android picture texture pool cap)")
    if fix(
        "crates/gpu/src/upload.rs",
        "const STAGING_BUDGET: u64 = 192 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst STAGING_BUDGET: u64 = 64 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst STAGING_BUDGET: u64 = 192 << 20;\n",
    ):
        fixed.append("crates/gpu/src/upload.rs (Android upload staging cap)")
    if fix(
        "crates/export/src/pipeline.rs",
        "pub const CACHE_BUDGET: usize = 1 << 29;\n",
        "#[cfg(target_os = \"android\")]\npub const CACHE_BUDGET: usize = 128 << 20;\n#[cfg(not(target_os = \"android\"))]\npub const CACHE_BUDGET: usize = 1 << 29;\n",
    ):
        fixed.append("crates/export/src/pipeline.rs (Android export layer cache cap)")
    if fix(
        "crates/effects/src/roto.rs",
        "const CACHE_BYTES: usize = 768 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst CACHE_BYTES: usize = 192 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst CACHE_BYTES: usize = 768 << 20;\n",
    ):
        fixed.append("crates/effects/src/roto.rs (Android roto segmentation cache cap)")
    if fix(
        "crates/effects/src/utility.rs",
        "const MAX_CACHED_LUTS: usize = 64;\n"
        "const MAX_CACHED_BYTES: usize = 512 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_CACHED_LUTS: usize = 16;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_CACHED_LUTS: usize = 64;\n"
        "#[cfg(target_os = \"android\")]\nconst MAX_CACHED_BYTES: usize = 128 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_CACHED_BYTES: usize = 512 << 20;\n",
    ):
        fixed.append("crates/effects/src/utility.rs (Android LUT cache cap)")

elif app == "filmcraft":
    # HOME is app-private on Android (fonts/config), so the Media Browser opened in its own
    # directory and listed only inaccessible desktop volumes (#284). Add Android shared storage
    # (primary + removable volumes) and use it as the default Home.
    if fix(
        "crates/engine/src/media_browser.rs",
        '    v.push(Volume { name: "/".into(), path: "/".into(), kind: VolumeKind::Local });\n'
        '    for base in ["/media", "/mnt", "/run/media"] {\n',
        '    #[cfg(target_os = "android")]\n'
        '    {\n'
        '        let shared = "/storage/emulated/0";\n'
        '        if std::path::Path::new(shared).is_dir() {\n'
        '            v.push(Volume { name: "Internal storage".into(), path: shared.into(), kind: VolumeKind::Local });\n'
        '        }\n'
        '        for n in dir_names("/storage") {\n'
        '            if n == "emulated" || n == "self" {\n'
        '                continue;\n'
        '            }\n'
        '            let p = format!("/storage/{n}");\n'
        '            if std::path::Path::new(&p).is_dir() {\n'
        '                v.push(Volume { name: n, path: p, kind: VolumeKind::Local });\n'
        '            }\n'
        '        }\n'
        '    }\n'
        '    v.push(Volume { name: "/".into(), path: "/".into(), kind: VolumeKind::Local });\n'
        '    for base in ["/media", "/mnt", "/run/media"] {\n',
    ):
        fixed.append("crates/engine/src/media_browser.rs (Android shared-storage volumes; #284)")
    if fix(
        "crates/engine/src/media_browser.rs",
        'pub fn std_home_dir() -> Option<String> {\n'
        '    let vars = if cfg!(windows) { ["USERPROFILE", "HOME"] } else { ["HOME", "USERPROFILE"] };\n',
        'pub fn std_home_dir() -> Option<String> {\n'
        '    #[cfg(target_os = "android")]\n'
        '    {\n'
        '        let shared = "/storage/emulated/0";\n'
        '        if std::path::Path::new(shared).is_dir() {\n'
        '            return Some(shared.into());\n'
        '        }\n'
        '    }\n'
        '    let vars = if cfg!(windows) { ["USERPROFILE", "HOME"] } else { ["HOME", "USERPROFILE"] };\n',
    ):
        fixed.append("crates/engine/src/media_browser.rs (Android shared-storage home; #284)")

    # 0. Allow unsafe code in workspace for hardware surface interop.
    if fix(
        "Cargo.toml",
        'unsafe_code = "forbid"\n',
        'unsafe_code = "allow"\n',
    ):
        fixed.append("Cargo.toml (unsafe_code = allow)")

    # 1. Add ndk dependency to crates/platform/Cargo.toml for AMediaCodec.
    if fix(
        "crates/platform/Cargo.toml",
        '[target.\'cfg(target_os = "linux")\'.dependencies]\nlibloading = "0.8"\n',
        '[target.\'cfg(target_os = "linux")\'.dependencies]\nlibloading = "0.8"\n\n'
        '# Android: hardware H.264 video encoding through Android\'s NDK MediaCodec API (libmediandk).\n'
        '[target.\'cfg(target_os = "android")\'.dependencies]\nndk = { version = "0.9", features = ["media", "nativewindow", "api-level-28", "rwh_06"], default-features = false }\nndk-sys = "0.6"\njni = "0.22.4"\nndk-context = "0.1.1"\nrayon = { workspace = true }\n',
    ):
        fixed.append("crates/platform/Cargo.toml (ndk dependency)")

    # 1a. Allow unsafe code in crates/platform/Cargo.toml for NEON SIMD optimizations.
    if fix(
        "crates/platform/Cargo.toml",
        '[lints.rust]\nunsafe_code = "deny"\n',
        '[lints.rust]\nunsafe_code = "allow"\n',
    ):
        fixed.append("crates/platform/Cargo.toml (unsafe_code = allow)")

    # 1b. Add log dependency to crates/export/Cargo.toml for export logging.
    if fix(
        "crates/export/Cargo.toml",
        'rayon = { workspace = true }\n',
        'rayon = { workspace = true }\nlog = { workspace = true }\n',
    ):
        fixed.append("crates/export/Cargo.toml (log dependency)")

    # 2. Add android_mediacodec module declaration in crates/platform/src/lib.rs.
    if fix(
        "crates/platform/src/lib.rs",
        'mod annexb;\n',
        'mod annexb;\n'
        '#[cfg(target_os = "android")]\n'
        'pub mod android_mediacodec;\n',
    ):
        fixed.append("crates/platform/src/lib.rs (android_mediacodec module)")

    # 3. Register android_mediacodec factory in crates/platform/src/lib.rs.
    if fix(
        "crates/platform/src/lib.rs",
        '    #[cfg(not(any(target_os = "macos", target_os = "windows", target_os = "linux")))]\n'
        '    {\n'
        '        Availability::Unavailable("no hardware video decoder for this system yet")\n'
        '    }\n'
        '}\n'
        '\n'
        '/// Whether [`register`] has put a hardware decoder factory in front of our decoders.\n'
        'pub fn registered() -> bool {\n'
        '    #[cfg(target_os = "macos")]\n'
        '    {\n'
        '        filmcraft_codecs::video_decoder_registered(videotoolbox_factory)\n'
        '    }\n'
        '    #[cfg(target_os = "windows")]\n'
        '    {\n'
        '        filmcraft_codecs::video_decoder_registered(media_foundation_factory)\n'
        '    }\n'
        '    #[cfg(target_os = "linux")]\n'
        '    {\n'
        '        #[cfg(target_pointer_width = "64")]\n'
        '        if filmcraft_codecs::video_decoder_registered(nvdec_factory) {\n'
        '            return true;\n'
        '        }\n'
        '        filmcraft_codecs::video_decoder_registered(vaapi_factory)\n'
        '    }\n'
        '    #[cfg(not(any(target_os = "macos", target_os = "windows", target_os = "linux")))]\n',
        '    #[cfg(target_os = "android")]\n'
        '    {\n'
        '        static ONCE: std::sync::Once = std::sync::Once::new();\n'
        '        ONCE.call_once(|| {\n'
        '            filmcraft_codecs::register_video_decoder(android_mediacodec::decoder_factory);\n'
        '            filmcraft_export::register_encoder(android_mediacodec::factory);\n'
        '            filmcraft_codecs::hw::set_hw_backend("MediaCodec");\n'
        '            android_mediacodec::register_scaler();\n'
        '        });\n'
        '        Availability::Available("MediaCodec")\n'
        '    }\n'
        '    #[cfg(not(any(target_os = "macos", target_os = "windows", target_os = "linux", target_os = "android")))]\n'
        '    {\n'
        '        Availability::Unavailable("no hardware video decoder for this system yet")\n'
        '    }\n'
        '}\n'
        '\n'
        '/// Whether [`register`] has put a hardware decoder factory in front of our decoders.\n'
        'pub fn registered() -> bool {\n'
        '    #[cfg(target_os = "macos")]\n'
        '    {\n'
        '        filmcraft_codecs::video_decoder_registered(videotoolbox_factory)\n'
        '    }\n'
        '    #[cfg(target_os = "windows")]\n'
        '    {\n'
        '        filmcraft_codecs::video_decoder_registered(media_foundation_factory)\n'
        '    }\n'
        '    #[cfg(target_os = "linux")]\n'
        '    {\n'
        '        #[cfg(target_pointer_width = "64")]\n'
        '        if filmcraft_codecs::video_decoder_registered(nvdec_factory) {\n'
        '            return true;\n'
        '        }\n'
        '        filmcraft_codecs::video_decoder_registered(vaapi_factory)\n'
        '    }\n'
        '    #[cfg(target_os = "android")]\n'
        '    {\n'
        '        filmcraft_codecs::video_decoder_registered(android_mediacodec::decoder_factory)\n'
        '            && filmcraft_export::encoder_registered(android_mediacodec::factory)\n'
        '    }\n'
        '    #[cfg(not(any(target_os = "macos", target_os = "windows", target_os = "linux", target_os = "android")))]\n',
    ):
        fixed.append("crates/platform/src/lib.rs (MediaCodec registration)")

    # 3b. Support hardware_decoder_for on Android in crates/platform/src/lib.rs.
    if fix(
        "crates/platform/src/lib.rs",
        '    #[cfg(not(any(target_os = "macos", target_os = "windows", target_os = "linux")))]\n'
        '    {\n'
        '        let _ = entry;\n'
        '        false\n'
        '    }\n'
        '}\n',
        '    #[cfg(target_os = "android")]\n'
        '    {\n'
        '        filmcraft_codecs::hw::NalStreamInfo::from_entry(entry).and_then(|r| r.ok()).is_some_and(|info| {\n'
        '            android_mediacodec::decoder_for(&info)\n'
        '        })\n'
        '    }\n'
        '    #[cfg(not(any(target_os = "macos", target_os = "windows", target_os = "linux", target_os = "android")))]\n'
        '    {\n'
        '        let _ = entry;\n'
        '        false\n'
        '    }\n'
        '}\n',
    ):
        fixed.append("crates/platform/src/lib.rs (MediaCodec decoder_for)")

    # 3c. Support direct surface bridge in crates/codecs/src/hw.rs.
    if fix(
        "crates/codecs/src/hw.rs",
        'static ENABLED: AtomicBool = AtomicBool::new(true);\n',
        'static ENABLED: AtomicBool = AtomicBool::new(true);\n\n'
        'static DIRECT_SURFACE: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);\n\n'
        'static DIRECT_SURFACE_DIMS: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);\n\n'
        'pub fn set_direct_surface(surface: *mut std::ffi::c_void, w: u32, h: u32) {\n'
        '    let dims = ((w as u64) << 32) | (h as u64);\n'
        '    DIRECT_SURFACE_DIMS.store(dims, Ordering::SeqCst);\n'
        '    DIRECT_SURFACE.store(surface as usize, Ordering::SeqCst);\n'
        '}\n\n'
        'pub fn clear_direct_surface() {\n'
        '    DIRECT_SURFACE.store(0, Ordering::SeqCst);\n'
        '    DIRECT_SURFACE_DIMS.store(0, Ordering::SeqCst);\n'
        '    clear_surface_scaler();\n'
        '}\n\n'
        'pub fn has_direct_surface() -> bool {\n'
        '    DIRECT_SURFACE.load(Ordering::SeqCst) != 0\n'
        '}\n\n'
        'pub fn direct_surface() -> Option<*mut std::ffi::c_void> {\n'
        '    let p = DIRECT_SURFACE.load(Ordering::SeqCst);\n'
        '    if p != 0 {\n'
        '        Some(p as *mut std::ffi::c_void)\n'
        '    } else {\n'
        '        None\n'
        '    }\n'
        '}\n\n'
        'pub fn direct_surface_for(w: u32, h: u32) -> Option<*mut std::ffi::c_void> {\n'
        '    let dims = DIRECT_SURFACE_DIMS.load(Ordering::SeqCst);\n'
        '    let expected = ((w as u64) << 32) | (h as u64);\n'
        '    if dims != 0 && dims == expected {\n'
        '        direct_surface()\n'
        '    } else {\n'
        '        None\n'
        '    }\n'
        '}\n\n'
        'pub type ScalerInitFn = fn(*mut std::ffi::c_void, u32, u32, u32, u32) -> Option<*mut std::ffi::c_void>;\n'
        'pub type ScalerBlitFn = fn() -> bool;\n'
        'pub type ScalerCheckFn = fn() -> bool;\n'
        'pub type ScalerClearFn = fn();\n\n'
        'static SCALER_INIT: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);\n'
        'static SCALER_BLIT: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);\n'
        'static SCALER_CHECK: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);\n'
        'static SCALER_CLEAR: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);\n\n'
        'pub fn register_surface_scaler(init: ScalerInitFn, blit: ScalerBlitFn, check: ScalerCheckFn, clear: ScalerClearFn) {\n'
        '    SCALER_INIT.store(init as usize, Ordering::SeqCst);\n'
        '    SCALER_BLIT.store(blit as usize, Ordering::SeqCst);\n'
        '    SCALER_CHECK.store(check as usize, Ordering::SeqCst);\n'
        '    SCALER_CLEAR.store(clear as usize, Ordering::SeqCst);\n'
        '}\n\n'
        'pub fn init_surface_scaler(window: *mut std::ffi::c_void, src_w: u32, src_h: u32, dst_w: u32, dst_h: u32) -> Option<*mut std::ffi::c_void> {\n'
        '    let p = SCALER_INIT.load(Ordering::SeqCst);\n'
        '    if p != 0 {\n'
        '        let f: ScalerInitFn = unsafe { std::mem::transmute(p) };\n'
        '        f(window, src_w, src_h, dst_w, dst_h)\n'
        '    } else {\n'
        '        None\n'
        '    }\n'
        '}\n\n'
        'pub fn blit_surface_scaler() -> bool {\n'
        '    let p = SCALER_BLIT.load(Ordering::SeqCst);\n'
        '    if p != 0 {\n'
        '        let f: ScalerBlitFn = unsafe { std::mem::transmute(p) };\n'
        '        f()\n'
        '    } else {\n'
        '        false\n'
        '    }\n'
        '}\n\n'
        'pub fn has_surface_scaler() -> bool {\n'
        '    let p = SCALER_CHECK.load(Ordering::SeqCst);\n'
        '    if p != 0 {\n'
        '        let f: ScalerCheckFn = unsafe { std::mem::transmute(p) };\n'
        '        f()\n'
        '    } else {\n'
        '        false\n'
        '    }\n'
        '}\n\n'
        'pub fn clear_surface_scaler() {\n'
        '    let p = SCALER_CLEAR.load(Ordering::SeqCst);\n'
        '    if p != 0 {\n'
        '        let f: ScalerClearFn = unsafe { std::mem::transmute(p) };\n'
        '        f();\n'
        '    }\n'
        '}\n',
    ):
        fixed.append("crates/codecs/src/hw.rs (direct surface bridge tracking)")

    # 4. Copy android_mediacodec.rs template to checkout.
    mediacodec_target = src / "crates/platform/src/android_mediacodec.rs"
    template_file = Path.cwd() / "templates/filmcraft/android_mediacodec.rs"
    if template_file.exists() and mediacodec_target.parent.is_dir():
        content = template_file.read_text()
        if not mediacodec_target.exists() or mediacodec_target.read_text() != content:
            mediacodec_target.write_text(content)
            fixed.append("crates/platform/src/android_mediacodec.rs (updated from template)")

    # 5. Show hardware encoding status in export completion message and write export report log.
    #    Dual-shape: current main reports through the warnings/encoder match;
    #    the v0.21.1 stable tag still has the single-line Done-in format.
    _job_status_tail = (
        '            let log_path = format!("{}.log", self.settings.path);\n'
        '            let mut diag = String::new();\n'
        '            diag.push_str("=== FILMCRAFT EXPORT REPORT ===\\n");\n'
        '            diag.push_str(&format!("Output: {}\\n", self.settings.path));\n'
        '            diag.push_str(&format!("Status: {st}\\n"));\n'
        '            diag.push_str(&format!("Frames: {nframes}\\n"));\n'
        '            diag.push_str(&format!("Duration: {secs:.2}s\\n"));\n'
        '            diag.push_str(&format!("Render FPS: {:.2}\\n", nframes as f64 / secs.max(1e-6)));\n'
        '            diag.push_str(&format!("File size: {bytes} bytes\\n\\n"));\n'
        '            diag.push_str("--- Pipeline Statistics ---\\n");\n'
        '            diag.push_str(&format!("GOP total decoded pictures: {}\\n", gop.frames));\n'
        '            diag.push_str(&format!("Hardware decoded pictures: {}\\n", dec.frames));\n'
        '            diag.push_str(&format!("Software decoded pictures: {}\\n", gop.frames.saturating_sub(dec.frames)));\n'
        '            diag.push_str(&format!("Hardware decoder sessions: {}, declined: {}, fallbacks: {}\\n", dec.sessions, dec.declined, dec.fallbacks));\n'
        '            diag.push_str(&format!("GPU composited frames: {}\\n", gpu.frames));\n'
        '            diag.push_str(&format!("Hardware encoded frames: {}\\n\\n", enc.frames));\n'
        '            diag.push_str("--- Stage Timings ---\\n");\n'
        '            for (stage, ns) in crate::stage_times() {\n'
        '                let ms = ns as f64 / 1_000_000.0;\n'
        '                diag.push_str(&format!("  {:?}: {:.1} ms ({:.2}s)\\n", stage, ms, ms / 1000.0));\n'
        '            }\n'
        '            log::info!("{diag}");\n'
        '            let _ = std::fs::write(&log_path, &diag);\n'
    )
    _applied = fix(
        "crates/export/src/job.rs",
        '            progress.set_status(match self.warnings.first() {\n'
        '                Some(why) => format!("Done in {secs:.1}s ({encoder} - {why})"),\n'
        '                None => format!("Done in {secs:.1}s ({encoder})"),\n'
        '            });\n',
        '            let enc = crate::hw_encode_stats();\n'
        '            let dec = filmcraft_codecs::hw::hw_stats();\n'
        '            let gop = filmcraft_codecs::gop_stats();\n'
        '            let gpu = crate::gpu_render_stats();\n'
        '            let hw_info = if gop.frames == 0 {\n'
        '                format!(" (Still/Gen, GPU: {}, Enc: {} HW)", gpu.frames, enc.frames)\n'
        '            } else {\n'
        '                format!(" (Dec: {}/{} HW, GPU: {}, Enc: {} HW)", dec.frames, gop.frames, gpu.frames, enc.frames)\n'
        '            };\n'
        '            let st = match self.warnings.first() {\n'
        '                Some(why) => format!("Done in {secs:.1}s ({encoder} - {why}){hw_info}"),\n'
        '                None => format!("Done in {secs:.1}s ({encoder}){hw_info}"),\n'
        '            };\n'
        '            progress.set_status(st.clone());\n'
        + _job_status_tail,
        record_miss=False,
    ) or fix(
        "crates/export/src/job.rs",
        '            progress.set_status(format!("Done in {secs:.1}s"));\n',
        '            let enc = crate::hw_encode_stats();\n'
        '            let dec = filmcraft_codecs::hw::hw_stats();\n'
        '            let gop = filmcraft_codecs::gop_stats();\n'
        '            let gpu = crate::gpu_render_stats();\n'
        '            let hw_info = if gop.frames == 0 {\n'
        '                format!(" (Still/Gen, GPU: {}, Enc: {} HW)", gpu.frames, enc.frames)\n'
        '            } else {\n'
        '                format!(" (Dec: {}/{} HW, GPU: {}, Enc: {} HW)", dec.frames, gop.frames, gpu.frames, enc.frames)\n'
        '            };\n'
        '            let st = format!("Done in {secs:.1}s{hw_info}");\n'
        '            progress.set_status(st.clone());\n'
        + _job_status_tail,
        record_miss=False,
    )
    if not _applied:
        MISSED_PATCHES.append("crates/export/src/job.rs: no export-status anchor variant matched")
    if _applied:
        fixed.append("crates/export/src/job.rs (export status HW indicator and log)")

    # 6. Display export status on the on-screen status bar when complete and show live progress.
    if fix(
        "crates/ui-egui/src/app/frame.rs",
        '        let job = running?;\n',
        '        for j in self.session.jobs.iter().rev() {\n'
        '            if j.progress.finished.load(Ordering::Relaxed) {\n'
        '                let st = j.progress.status.lock().unwrap_or_else(|e| e.into_inner()).clone();\n'
        '                if (st.starts_with("Done in ") || st.starts_with("Export failed")) && self.status_seen.0 != st {\n'
        '                    log::info!("Export complete: {st}");\n'
        '                    self.ui.status = st.clone();\n'
        '                    self.status_seen = (st, ctx.input(|i| i.time));\n'
        '                    ctx.request_repaint();\n'
        '                }\n'
        '                break;\n'
        '            }\n'
        '        }\n'
        '        let job = running?;\n'
        '        let done = job.progress.done.load(Ordering::Relaxed);\n'
        '        let total = job.progress.total.load(Ordering::Relaxed);\n'
        '        if total > 0 && !job.progress.finished.load(Ordering::Relaxed) {\n'
        '            let pct = (done as f32 / total as f32 * 100.0).clamp(0.0, 100.0);\n'
        '            self.ui.status = format!("Exporting: {done}/{total} frames ({pct:.0}%) [GPU Zero-Copy Enc]");\n'
        '        }\n',
    ):
        fixed.append("crates/ui-egui/src/app/frame.rs (export completion status and progress in UI)")

    # 7. Add diagnostics for make_video_decoder in crates/codecs/src/lib.rs.
    if fix(
        "crates/codecs/src/lib.rs",
        'pub fn make_video_decoder(entry: &filmcraft_isobmff::SampleEntry) -> Result<Box<dyn VideoDecoder>> {\n',
        'pub fn make_video_decoder(entry: &filmcraft_isobmff::SampleEntry) -> Result<Box<dyn VideoDecoder>> {\n'
        '    log::info!("make_video_decoder called for codec: {}", entry.codec.name());\n',
    ):
        fixed.append("crates/codecs/src/lib.rs (make_video_decoder diagnostic logging)")

    # 8. Single GPU frame renderer on Android to conserve unified memory and avoid TBDR context contention.
    if fix(
        "crates/export/src/pipeline.rs",
        '            let count = rayon::current_num_threads().clamp(2, 4);\n',
        '            let count = if cfg!(target_os = "android") { 1 } else { rayon::current_num_threads().clamp(2, 4) };\n',
    ):
        fixed.append("crates/export/src/pipeline.rs (bound GPU renderers on Android)")

    # 9. Bound GPU texture upload cache on Android; recycle evicted plane textures
    #    into plane_pool (patch 9b) for reuse instead of returning them to the
    #    allocator — every reuse skips a Vulkan image allocation + view creation.
    if fix(
        "crates/gpu/src/lib.rs",
        '        if self.uploads.len() > 24 {\n'
        '            let mut v: Vec<(u64, (usize, u32, u32))> = self.uploads.iter().map(|(k, u)| (u.last_used, *k)).collect();\n'
        '            v.sort_unstable();\n'
        '            for (_, k) in v.into_iter().take(self.uploads.len() - 24) {\n'
        '                self.uploads.remove(&k);\n'
        '            }\n'
        '        }\n',
        '        let max_uploads = if cfg!(target_os = "android") { 4 } else { 24 };\n'
        '        if self.uploads.len() > max_uploads {\n'
        '            let mut v: Vec<(u64, (usize, u32, u32))> = self.uploads.iter().map(|(k, u)| (u.last_used, *k)).collect();\n'
        '            v.sort_unstable();\n'
        '            for (_, k) in v.into_iter().take(self.uploads.len() - max_uploads) {\n'
        '                if let Some(removed) = self.uploads.remove(&k) {\n'
        '                    for opt in removed.textures {\n'
        '                        if let Some((w, h, fmt, tex)) = opt {\n'
        '                            if self.plane_pool.len() < if cfg!(target_os = "android") { 8 } else { 32 } {\n'
        '                                let view = tex.create_view(&Default::default());\n'
        '                                self.plane_pool.push((w, h, fmt, tex, view));\n'
        '                            }\n'
        '                        }\n'
        '                    }\n'
        '                }\n'
        '            }\n'
        '        }\n',
    ):
        fixed.append("crates/gpu/src/lib.rs (bound texture upload cache and recycle textures into plane_pool on Android)")

    # 9b. Persistent plane-texture pool on GpuCompositor. Re-landed after an earlier
    #     attempt was dropped when it half-applied against v0.21.0 (initializers
    #     missing the new field, tuple returns at un-updated call sites). This
    #     version keeps plane_texture's signature (it delegates to the tracked
    #     variant), tracks owned textures on Uploaded at every construction site,
    #     and anchors are verified against current upstream; fix() miss-reporting
    #     now surfaces any future drift instead of failing half-applied.
    if fix(
        "crates/gpu/src/lib.rs",
        'struct Uploaded {\n'
        '    /// Y, Cb, Cr (or the RGBA texture) and the alpha plane (the dummy texture when there is none).\n'
        '    views: [wgpu::TextureView; 4],\n',
        'struct Uploaded {\n'
        '    textures: [Option<(u32, u32, wgpu::TextureFormat, wgpu::Texture)>; 4],\n'
        '    /// Y, Cb, Cr (or the RGBA texture) and the alpha plane (the dummy texture when there is none).\n'
        '    views: [wgpu::TextureView; 4],\n',
    ):
        fixed.append("crates/gpu/src/lib.rs (struct Uploaded textures field)")
    if fix(
        "crates/gpu/src/lib.rs",
        '    uploads: HashMap<(usize, u32, u32), Uploaded>,\n',
        '    uploads: HashMap<(usize, u32, u32), Uploaded>,\n'
        '    plane_pool: Vec<(u32, u32, wgpu::TextureFormat, wgpu::Texture, wgpu::TextureView)>,\n',
    ):
        fixed.append("crates/gpu/src/lib.rs (GpuCompositor plane_pool field)")
    if fix(
        "crates/gpu/src/lib.rs",
        '            uploads: HashMap::new(),\n',
        '            uploads: HashMap::new(),\n'
        '            plane_pool: Vec::new(),\n',
    ):
        fixed.append("crates/gpu/src/lib.rs (GpuCompositor plane_pool init)")
    _applied = fix(
        "crates/gpu/src/lib.rs",
        '    fn plane_texture(&mut self, w: u32, h: u32, format: wgpu::TextureFormat, bytes: &[u8], bpp: u32) -> wgpu::TextureView {\n'
        '        let t = self.device.create_texture(&wgpu::TextureDescriptor {\n'
        '            label: Some("filmcraft-plane"),\n'
        '            size: wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 },\n'
        '            mip_level_count: 1,\n'
        '            sample_count: 1,\n'
        '            dimension: wgpu::TextureDimension::D2,\n'
        '            format,\n'
        '            usage: wgpu::TextureUsages::TEXTURE_BINDING | wgpu::TextureUsages::COPY_DST,\n'
        '            view_formats: &[],\n'
        '        });\n'
        '        self.queue.write_texture(\n'
        '            wgpu::TexelCopyTextureInfo { texture: &t, mip_level: 0, origin: wgpu::Origin3d::ZERO, aspect: wgpu::TextureAspect::All },\n'
        '            bytes,\n'
        '            wgpu::TexelCopyBufferLayout { offset: 0, bytes_per_row: Some(w * bpp), rows_per_image: Some(h) },\n'
        '            wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 },\n'
        '        );\n'
        '        self.plane_uploads += 1;\n'
        '        self.uploaded_bytes += bytes.len() as u64;\n'
        '        t.create_view(&Default::default())\n'
        '    }\n',
        '    fn plane_texture_owned(&mut self, w: u32, h: u32, format: wgpu::TextureFormat, bytes: &[u8], bpp: u32) -> (Option<(u32, u32, wgpu::TextureFormat, wgpu::Texture)>, wgpu::TextureView) {\n'
        '        let (t, v) = if let Some(idx) = self.plane_pool.iter().position(|(pw, ph, pfmt, _, _)| *pw == w && *ph == h && *pfmt == format) {\n'
        '            let (_, _, _, t, v) = self.plane_pool.swap_remove(idx);\n'
        '            (t, v)\n'
        '        } else {\n'
        '            let t = self.device.create_texture(&wgpu::TextureDescriptor {\n'
        '                label: Some("filmcraft-plane"),\n'
        '                size: wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 },\n'
        '                mip_level_count: 1,\n'
        '                sample_count: 1,\n'
        '                dimension: wgpu::TextureDimension::D2,\n'
        '                format,\n'
        '                usage: wgpu::TextureUsages::TEXTURE_BINDING | wgpu::TextureUsages::COPY_DST,\n'
        '                view_formats: &[],\n'
        '            });\n'
        '            let v = t.create_view(&Default::default());\n'
        '            (t, v)\n'
        '        };\n'
        '        self.queue.write_texture(\n'
        '            wgpu::TexelCopyTextureInfo { texture: &t, mip_level: 0, origin: wgpu::Origin3d::ZERO, aspect: wgpu::TextureAspect::All },\n'
        '            bytes,\n'
        '            wgpu::TexelCopyBufferLayout { offset: 0, bytes_per_row: Some(w * bpp), rows_per_image: Some(h) },\n'
        '            wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 },\n'
        '        );\n'
        '        self.plane_uploads += 1;\n'
        '        self.uploaded_bytes += bytes.len() as u64;\n'
        '        (Some((w, h, format, t)), v)\n'
        '    }\n'
        '\n'
        '    fn plane_texture(&mut self, w: u32, h: u32, format: wgpu::TextureFormat, bytes: &[u8], bpp: u32) -> wgpu::TextureView {\n'
        '        self.plane_texture_owned(w, h, format, bytes, bpp).1\n'
        '    }\n',
        record_miss=False,
    ) or fix(
        "crates/gpu/src/lib.rs",
        '    fn plane_texture(&mut self, w: u32, h: u32, format: wgpu::TextureFormat, bytes: &[u8], bpp: u32) -> wgpu::TextureView {\n'
        '        let t = self.device.create_texture(&wgpu::TextureDescriptor {\n'
        '            label: Some("filmcraft-plane"),\n'
        '            size: wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 },\n'
        '            mip_level_count: 1,\n'
        '            sample_count: 1,\n'
        '            dimension: wgpu::TextureDimension::D2,\n'
        '            format,\n'
        '            usage: wgpu::TextureUsages::TEXTURE_BINDING | wgpu::TextureUsages::COPY_DST,\n'
        '            view_formats: &[],\n'
        '        });\n'
        '        self.queue.write_texture(\n'
        '            wgpu::TexelCopyTextureInfo { texture: &t, mip_level: 0, origin: wgpu::Origin3d::ZERO, aspect: wgpu::TextureAspect::All },\n'
        '            bytes,\n'
        '            wgpu::TexelCopyBufferLayout { offset: 0, bytes_per_row: Some(w * bpp), rows_per_image: Some(h) },\n'
        '            wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 },\n'
        '        );\n'
        '        self.uploaded_bytes += bytes.len() as u64;\n'
        '        t.create_view(&Default::default())\n'
        '    }\n',
        '    fn plane_texture_owned(&mut self, w: u32, h: u32, format: wgpu::TextureFormat, bytes: &[u8], bpp: u32) -> (Option<(u32, u32, wgpu::TextureFormat, wgpu::Texture)>, wgpu::TextureView) {\n'
        '        let (t, v) = if let Some(idx) = self.plane_pool.iter().position(|(pw, ph, pfmt, _, _)| *pw == w && *ph == h && *pfmt == format) {\n'
        '            let (_, _, _, t, v) = self.plane_pool.swap_remove(idx);\n'
        '            (t, v)\n'
        '        } else {\n'
        '            let t = self.device.create_texture(&wgpu::TextureDescriptor {\n'
        '                label: Some("filmcraft-plane"),\n'
        '                size: wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 },\n'
        '                mip_level_count: 1,\n'
        '                sample_count: 1,\n'
        '                dimension: wgpu::TextureDimension::D2,\n'
        '                format,\n'
        '                usage: wgpu::TextureUsages::TEXTURE_BINDING | wgpu::TextureUsages::COPY_DST,\n'
        '                view_formats: &[],\n'
        '            });\n'
        '            let v = t.create_view(&Default::default());\n'
        '            (t, v)\n'
        '        };\n'
        '        self.queue.write_texture(\n'
        '            wgpu::TexelCopyTextureInfo { texture: &t, mip_level: 0, origin: wgpu::Origin3d::ZERO, aspect: wgpu::TextureAspect::All },\n'
        '            bytes,\n'
        '            wgpu::TexelCopyBufferLayout { offset: 0, bytes_per_row: Some(w * bpp), rows_per_image: Some(h) },\n'
        '            wgpu::Extent3d { width: w, height: h, depth_or_array_layers: 1 },\n'
        '        );\n'
        '        self.uploaded_bytes += bytes.len() as u64;\n'
        '        (Some((w, h, format, t)), v)\n'
        '    }\n'
        '\n'
        '    fn plane_texture(&mut self, w: u32, h: u32, format: wgpu::TextureFormat, bytes: &[u8], bpp: u32) -> wgpu::TextureView {\n'
        '        self.plane_texture_owned(w, h, format, bytes, bpp).1\n'
        '    }\n',
        record_miss=False,
    )
    if not _applied:
        MISSED_PATCHES.append("crates/gpu/src/lib.rs: no plane_texture anchor variant matched")
    if _applied:
        fixed.append("crates/gpu/src/lib.rs (GpuCompositor plane_texture pool reuse)")
    if fix(
        "crates/gpu/src/lib.rs",
        '                    Uploaded {\n'
        '                        views: [v.y.clone(), v.uv.clone(), dummy(), dummy()],\n',
        '                    Uploaded {\n'
        '                        textures: [None, None, None, None],\n'
        '                        views: [v.y.clone(), v.uv.clone(), dummy(), dummy()],\n',
        record_miss=False,
    ):
        fixed.append("crates/gpu/src/lib.rs (Uploaded textures for resident NV12)")
    if fix(
        "crates/gpu/src/lib.rs",
        '                let v = self.plane_texture(w, h, wgpu::TextureFormat::Rgba8UnormSrgb, d, 4);\n'
        '                Uploaded {\n'
        '                    views: [v, dummy(), dummy(), dummy()],\n',
        '                let (t, v) = self.plane_texture_owned(w, h, wgpu::TextureFormat::Rgba8UnormSrgb, d, 4);\n'
        '                Uploaded {\n'
        '                    textures: [t, None, None, None],\n'
        '                    views: [v, dummy(), dummy(), dummy()],\n',
    ):
        fixed.append("crates/gpu/src/lib.rs (Uploaded textures for Rgba8)")
    if fix(
        "crates/gpu/src/lib.rs",
        '                let v = self.plane_texture(w, h, wgpu::TextureFormat::Rgba16Float, half, 8);\n'
        '                Uploaded {\n'
        '                    views: [v, dummy(), dummy(), dummy()],\n',
        '                let (t, v) = self.plane_texture_owned(w, h, wgpu::TextureFormat::Rgba16Float, half, 8);\n'
        '                Uploaded {\n'
        '                    textures: [t, None, None, None],\n'
        '                    views: [v, dummy(), dummy(), dummy()],\n',
    ):
        fixed.append("crates/gpu/src/lib.rs (Uploaded textures for RgbaF32)")
    if fix(
        "crates/gpu/src/lib.rs",
        '                let y = self.plane_texture(w, h, wgpu::TextureFormat::R8Unorm, &planes[0], 1);\n'
        '                let u = self.plane_texture(cw, ch, wgpu::TextureFormat::R8Unorm, &planes[1], 1);\n'
        '                let v = self.plane_texture(cw, ch, wgpu::TextureFormat::R8Unorm, &planes[2], 1);\n'
        '                let a = alpha.as_ref().map(|a| self.plane_texture(w, h, wgpu::TextureFormat::R8Unorm, a, 1));\n'
        '                let alpha_scale = if a.is_some() { 1.0 } else { 0.0 };\n'
        '                Uploaded {\n'
        '                    views: [y, u, v, a.unwrap_or_else(dummy)],\n',
        '                let (yt, y) = self.plane_texture_owned(w, h, wgpu::TextureFormat::R8Unorm, &planes[0], 1);\n'
        '                let (ut, u) = self.plane_texture_owned(cw, ch, wgpu::TextureFormat::R8Unorm, &planes[1], 1);\n'
        '                let (vt, v) = self.plane_texture_owned(cw, ch, wgpu::TextureFormat::R8Unorm, &planes[2], 1);\n'
        '                let a = alpha.as_ref().map(|a| self.plane_texture_owned(w, h, wgpu::TextureFormat::R8Unorm, a, 1));\n'
        '                let alpha_scale = if a.is_some() { 1.0 } else { 0.0 };\n'
        '                Uploaded {\n'
        '                    textures: [yt, ut, vt, a.as_ref().and_then(|(t, _)| t.clone())],\n'
        '                    views: [y, u, v, a.map(|(_, view)| view).unwrap_or_else(dummy)],\n',
    ):
        fixed.append("crates/gpu/src/lib.rs (Uploaded textures for Yuv8)")
    if fix(
        "crates/gpu/src/lib.rs",
        '                Uploaded {\n'
        '                    views: [y, u, v, a.unwrap_or_else(dummy)],\n'
        '                    kind: 2,\n'
        '                    code_scale,\n',
        '                Uploaded {\n'
        '                    textures: [None, None, None, None],\n'
        '                    views: [y, u, v, a.unwrap_or_else(dummy)],\n'
        '                    kind: 2,\n'
        '                    code_scale,\n',
    ):
        fixed.append("crates/gpu/src/lib.rs (Uploaded textures for Yuv16)")

    # 10. Bound in-flight export memory budget and batch size on Android to prevent OOM/LMK during 4K exports.
    if fix(
        "crates/export/src/job.rs",
        'pub const IN_FLIGHT_BUDGET: u64 = 1 << 29;\n',
        'pub const IN_FLIGHT_BUDGET: u64 = if cfg!(target_os = "android") { 1 << 26 } else { 1 << 29 };\n',
    ):
        fixed.append("crates/export/src/job.rs (bound in-flight memory budget on Android)")

    if fix(
        "crates/export/src/job.rs",
        '            batch: rayon::current_num_threads().clamp(2, 16) as i64,\n',
        '            batch: if cfg!(target_os = "android") { 2 } else { rayon::current_num_threads().clamp(2, 16) as i64 },\n',
    ):
        fixed.append("crates/export/src/job.rs (bound default batch size on Android)")

    # 11. Bound GOP decoded frame cache ceiling on Android (96 MiB instead of 384 MiB).
    if fix(
        "crates/codecs/src/gop.rs",
        'const FRAME_CACHE_CEILING: usize = 384 << 20;\n',
        'const FRAME_CACHE_CEILING: usize = if cfg!(target_os = "android") { 96 << 20 } else { 384 << 20 };\n',
    ):
        fixed.append("crates/codecs/src/gop.rs (bound GOP frame cache ceiling on Android)")

    # 12. Fast contiguous luma and ARM64 NEON SIMD chroma de-interleave in biplanar::to_frame.
    if fix(
        "crates/platform/src/biplanar.rs",
        'fn row(plane: &[u8], stride: usize, y: usize, x: usize, len: usize) -> Result<&[u8], String> {\n'
        '    let start = y.checked_mul(stride).and_then(|s| s.checked_add(x)).ok_or("plane offset overflows")?;\n'
        '    plane.get(start..start.checked_add(len).ok_or("plane offset overflows")?).ok_or_else(|| "plane row out of range".to_string())\n'
        '}\n',
        'fn row(plane: &[u8], stride: usize, y: usize, x: usize, len: usize) -> Result<&[u8], String> {\n'
        '    let start = y.checked_mul(stride).and_then(|s| s.checked_add(x)).ok_or("plane offset overflows")?;\n'
        '    plane.get(start..start.checked_add(len).ok_or("plane offset overflows")?).ok_or_else(|| "plane row out of range".to_string())\n'
        '}\n\n'
        '#[allow(unsafe_code)]\n'
        '#[inline(always)]\n'
        'fn deinterleave_uv(pairs: &[u8], u: &mut [u8], v: &mut [u8]) {\n'
        '    let mut i = 0;\n'
        '    let mut out = 0;\n'
        '    let len = u.len().min(v.len()).min(pairs.len() / 2);\n'
        '    #[cfg(target_arch = "aarch64")]\n'
        '    // SAFETY: out + 16 <= len <= pairs.len() / 2 ensures i + 32 <= pairs.len(), and out + 16 <= u.len() and v.len(). All pointers are within bounds.\n'
        '    unsafe {\n'
        '        while out + 16 <= len {\n'
        '            let uv = std::arch::aarch64::vld2q_u8(pairs.as_ptr().add(i));\n'
        '            std::arch::aarch64::vst1q_u8(u.as_mut_ptr().add(out), uv.0);\n'
        '            std::arch::aarch64::vst1q_u8(v.as_mut_ptr().add(out), uv.1);\n'
        '            i += 32;\n'
        '            out += 16;\n'
        '        }\n'
        '    }\n'
        '    while out < len {\n'
        '        if let (Some(&u_val), Some(&v_val)) = (pairs.get(i), pairs.get(i + 1)) {\n'
        '            if let Some(u_slot) = u.get_mut(out) {\n'
        '                *u_slot = u_val;\n'
        '            }\n'
        '            if let Some(v_slot) = v.get_mut(out) {\n'
        '                *v_slot = v_val;\n'
        '            }\n'
        '        }\n'
        '        i += 2;\n'
        '        out += 1;\n'
        '    }\n'
        '}\n',
    ):
        fixed.append("crates/platform/src/biplanar.rs (NEON deinterleave_uv helper)")

    if fix(
        "crates/platform/src/biplanar.rs",
        '    let data = if bps == 1 {\n'
        '        let mut yp = pool::take_u8(w * h);\n'
        '        for y in 0..h {\n'
        '            yp.extend_from_slice(row(src.luma, src.stride, oy + y, ox, w)?);\n'
        '        }\n'
        '        let (mut u, mut v) = (pool::take_u8(cw * ch), pool::take_u8(cw * ch));\n'
        '        for y in 0..ch {\n'
        '            // two passes over the row: each is a simple strided copy the compiler vectorises\n'
        '            let pairs = row(src.chroma, src.chroma_stride, coy + y, cox * 2, cw * 2)?.as_chunks::<2>().0;\n'
        '            u.extend(pairs.iter().map(|p| p[0]));\n'
        '            v.extend(pairs.iter().map(|p| p[1]));\n'
        '        }\n'
        '        PixelData::Yuv8 { planes: [Arc::new(yp), Arc::new(u), Arc::new(v)], chroma: Chroma::C420, alpha: None }\n',
        '    let data = if bps == 1 {\n'
        '        let mut yp = pool::take_u8(w * h);\n'
        '        if ox == 0 && oy == 0 && src.stride == w && src.rows >= h {\n'
        '            if let Some(luma_slice) = src.luma.get(..w * h) {\n'
        '                yp.extend_from_slice(luma_slice);\n'
        '            }\n'
        '        }\n'
        '        if yp.len() < w * h {\n'
        '            yp.clear();\n'
        '            for y in 0..h {\n'
        '                yp.extend_from_slice(row(src.luma, src.stride, oy + y, ox, w)?);\n'
        '            }\n'
        '        }\n'
        '        let mut u = pool::take_u8(cw * ch);\n'
        '        let mut v = pool::take_u8(cw * ch);\n'
        '        u.resize(cw * ch, 0);\n'
        '        v.resize(cw * ch, 0);\n'
        '        let total_chroma_needed = cw.saturating_mul(ch).saturating_mul(2);\n'
        '        let mut done = false;\n'
        '        if cox == 0 && coy == 0 && src.stride == w && src.chroma_stride == cw * 2 && src.rows >= h {\n'
        '            if let Some(chroma_slice) = src.chroma.get(..total_chroma_needed) {\n'
        '                deinterleave_uv(chroma_slice, &mut u, &mut v);\n'
        '                done = true;\n'
        '            }\n'
        '        }\n'
        '        if !done {\n'
        '            for y in 0..ch {\n'
        '                let row_bytes = row(src.chroma, src.chroma_stride, coy + y, cox * 2, cw * 2)?;\n'
        '                let row_start = y * cw;\n'
        '                let row_end = row_start + cw;\n'
        '                if let (Some(row_u), Some(row_v)) = (u.get_mut(row_start..row_end), v.get_mut(row_start..row_end)) {\n'
        '                    deinterleave_uv(row_bytes, row_u, row_v);\n'
        '                }\n'
        '            }\n'
        '        }\n'
        '        PixelData::Yuv8 { planes: [Arc::new(yp), Arc::new(u), Arc::new(v)], chroma: Chroma::C420, alpha: None }\n',
    ):
        fixed.append("crates/platform/src/biplanar.rs (fast contiguous luma and NEON SIMD chroma copy)")

    # 13. Support input_surface and surface rendering in VideoEncoder and FrameRenderer.
    _venc_methods = (
        '    /// On platforms supporting direct GPU-to-hardware-encoder surface rendering (Android AMediaCodec),\n'
        '    /// returns the native window pointer (*mut std::ffi::c_void) of the input surface.\n'
        '    fn input_surface(&self) -> Option<*mut std::ffi::c_void> {\n'
        '        None\n'
        '    }\n'
        '    /// Switch from surface mode to buffer mode if surface binding fails.\n'
        '    fn fallback_to_buffer(&mut self) -> bool {\n'
        '        false\n'
        '    }\n'
        '}\n'
    )
    _applied = fix(
        "crates/export/src/registry.rs",
        '    fn prepare_ahead(&self) -> Option<PrepareAhead> {\n'
        '        None\n'
        '    }\n'
        '}\n',
        '    fn prepare_ahead(&self) -> Option<PrepareAhead> {\n'
        '        None\n'
        '    }\n' + _venc_methods,
        record_miss=False,
    ) or fix(
        "crates/export/src/registry.rs",
        '    fn hardware(&self) -> Option<&\'static str> {\n'
        '        None\n'
        '    }\n'
        '}\n',
        '    fn hardware(&self) -> Option<&\'static str> {\n'
        '        None\n'
        '    }\n' + _venc_methods,
        record_miss=False,
    ) or fix(
        "crates/export/src/registry.rs",
        '    fn id(&self) -> &\'static str {\n'
        '        "software"\n'
        '    }\n'
        '}\n',
        '    fn id(&self) -> &\'static str {\n'
        '        "software"\n'
        '    }\n' + _venc_methods,
        record_miss=False,
    )
    if not _applied:
        MISSED_PATCHES.append("crates/export/src/registry.rs: no VideoEncoder trait anchor variant matched")
    if _applied:
        fixed.append("crates/export/src/registry.rs (VideoEncoder input_surface)")

    _frame_renderer_surface = (
        '    fn bind_surface(&mut self, _window: *mut std::ffi::c_void, _w: u32, _h: u32) -> bool {\n'
        '        false\n'
        '    }\n'
        '    fn render_to_surface(\n'
        '        &mut self,\n'
        '        _project: &Project,\n'
        '        _seq: ItemId,\n'
        '        _t: Tick,\n'
        '        _opts: filmcraft_render::RenderOptions,\n'
        '        _sources: &dyn SourceProvider,\n'
        '    ) -> Option<bool> {\n'
        '        None\n'
        '    }\n'
        '    fn render_plan_to_surface(&mut self, _plan: &filmcraft_render::plan::FramePlan) -> Option<bool> {\n'
        '        None\n'
        '    }\n'
    )
    _applied = fix(
        "crates/export/src/registry.rs",
        '    fn caps(&self) -> filmcraft_render::plan::DeviceCaps;\n'
        '}\n',
        '    fn caps(&self) -> filmcraft_render::plan::DeviceCaps;\n'
        + _frame_renderer_surface
        + '    fn render_rgba8(\n'
        '        &mut self,\n'
        '        _project: &Project,\n'
        '        _seq: ItemId,\n'
        '        _t: Tick,\n'
        '        _opts: filmcraft_render::RenderOptions,\n'
        '        _sources: &dyn SourceProvider,\n'
        '    ) -> Option<Vec<u8>> {\n'
        '        None\n'
        '    }\n'
        '}\n',
        record_miss=False,
    ) or fix(
        "crates/export/src/registry.rs",
        '    fn caps(&self) -> filmcraft_render::plan::DeviceCaps;\n'
        '\n'
        '    /// The frame as [`render`](Self::render)',
        '    fn caps(&self) -> filmcraft_render::plan::DeviceCaps;\n'
        + _frame_renderer_surface
        + '\n'
        '    /// The frame as [`render`](Self::render)',
        record_miss=False,
    )
    if not _applied:
        MISSED_PATCHES.append("crates/export/src/registry.rs: no FrameRenderer trait anchor variant matched")
    if _applied:
        fixed.append("crates/export/src/registry.rs (FrameRenderer surface and rgba8 methods)")

    # 13.5 Add fs_linear to composite.wgsl for direct hardware sRGB surface rendering.
    if fix(
        "crates/gpu/src/composite.wgsl",
        '    return vec4(select(hi, lo, c <= vec3(0.0031308)), 1.0);\n'
        '}\n',
        '    return vec4(select(hi, lo, c <= vec3(0.0031308)), 1.0);\n'
        '}\n\n'
        '@fragment\n'
        'fn fs_linear(@builtin(position) pos: vec4<f32>) -> @location(0) vec4<f32> {\n'
        '    let c = clamp(textureLoad(accum, vec2<i32>(pos.xy), 0).rgb, vec3(0.0), vec3(1.0));\n'
        '    return vec4(c, 1.0);\n'
        '}\n',
    ):
        fixed.append("crates/gpu/src/composite.wgsl (fs_linear for sRGB surface)")

    # 14. Add render_to_view and render_export_rgba8 on GpuCompositor.
    if fix(
        "crates/gpu/src/lib.rs",
        '    accum_readback_buf: Option<(wgpu::Buffer, u64)>,\n',
        '    accum_readback_buf: Option<(wgpu::Buffer, u64)>,\n'
        + (
            ""
            if "output_readback_buf: Option<(wgpu::Buffer, u64)>," in read("crates/gpu/src/lib.rs")
            else "    output_readback_buf: Option<(wgpu::Buffer, u64)>,\n"
        )
        + '    surface_pipeline: Option<(wgpu::TextureFormat, wgpu::RenderPipeline)>,\n'
    ):
        fixed.append("crates/gpu/src/lib.rs (GpuCompositor output_readback_buf and surface_pipeline fields)")

    if fix(
        "crates/gpu/src/lib.rs",
        '            accum_readback_buf: None,\n',
        '            accum_readback_buf: None,\n'
        + (
            ""
            if "output_readback_buf: Option<(wgpu::Buffer, u64)>," in read("crates/gpu/src/lib.rs")
            else "            output_readback_buf: None,\n"
        )
        + '            surface_pipeline: None,\n'
    ):
        fixed.append("crates/gpu/src/lib.rs (GpuCompositor output_readback_buf and surface_pipeline init)")

    if fix(
        "crates/gpu/src/lib.rs",
        '    pub fn render_export_prepared(&mut self, plan: &FramePlan, prep: Option<&PreparedPlan>) -> Option<(u32, u32, Vec<f32>)> {\n',
        '    /// Direct GPU render into a target view (surface texture) using format-matched pipeline.\n'
        '    pub fn render_to_view(&mut self, plan: &FramePlan, prep: Option<&PreparedPlan>, target_view: &wgpu::TextureView, target_format: wgpu::TextureFormat) -> Option<()> {\n'
        '        let t = std::time::Instant::now();\n'
        '        let (accum_view, _) = self.render_plan(plan, prep, true, false);\n'
        '        let final_bg = self.device.create_bind_group(&wgpu::BindGroupDescriptor {\n'
        '            label: Some("final-to-view"),\n'
        '            layout: &self.final_bgl,\n'
        '            entries: &[wgpu::BindGroupEntry { binding: 0, resource: wgpu::BindingResource::TextureView(&accum_view) }],\n'
        '        });\n'
        '        if target_format != OUTPUT_FORMAT\n'
        '            && self.surface_pipeline.as_ref().map_or(true, |(fmt, _)| *fmt != target_format)\n'
        '        {\n'
        '            let shader = self.device.create_shader_module(wgpu::ShaderModuleDescriptor {\n'
        '                label: Some("composite-surface"),\n'
        '                source: wgpu::ShaderSource::Wgsl(include_str!("composite.wgsl").into()),\n'
        '            });\n'
        '            let fpl = self.device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor {\n'
        '                label: Some("final-surface"),\n'
        '                bind_group_layouts: &[Some(&self.final_bgl)],\n'
        '                immediate_size: 0,\n'
        '            });\n'
        '            let entry_point = if target_format.is_srgb() { "fs_linear" } else { "fs_full" };\n'
        '            let p = self.device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {\n'
        '                label: Some("final-surface"),\n'
        '                layout: Some(&fpl),\n'
        '                vertex: wgpu::VertexState { module: &shader, entry_point: Some("vs_full"), compilation_options: Default::default(), buffers: &[] },\n'
        '                primitive: wgpu::PrimitiveState::default(),\n'
        '                depth_stencil: None,\n'
        '                multisample: wgpu::MultisampleState::default(),\n'
        '                fragment: Some(wgpu::FragmentState {\n'
        '                    module: &shader,\n'
        '                    entry_point: Some(entry_point),\n'
        '                    compilation_options: Default::default(),\n'
        '                    targets: &[Some(wgpu::ColorTargetState { format: target_format, blend: None, write_mask: wgpu::ColorWrites::ALL })],\n'
        '                }),\n'
        '                multiview_mask: None,\n'
        '                cache: None,\n'
        '            });\n'
        '            self.surface_pipeline = Some((target_format, p));\n'
        '        }\n'
        '        let pipeline = if target_format == OUTPUT_FORMAT {\n'
        '            &self.final_pipeline\n'
        '        } else {\n'
        '            &self.surface_pipeline.as_ref()?.1\n'
        '        };\n'
        '        let mut enc = self.device.create_command_encoder(&wgpu::CommandEncoderDescriptor { label: Some("filmcraft-composite-to-view") });\n'
        '        {\n'
        '            let mut pass = enc.begin_render_pass(&wgpu::RenderPassDescriptor {\n'
        '                label: Some("resolve-to-view"),\n'
        '                color_attachments: &[Some(wgpu::RenderPassColorAttachment {\n'
        '                    view: target_view,\n'
        '                    depth_slice: None,\n'
        '                    resolve_target: None,\n'
        '                    ops: wgpu::Operations { load: wgpu::LoadOp::Clear(wgpu::Color::BLACK), store: wgpu::StoreOp::Store },\n'
        '                })],\n'
        '                depth_stencil_attachment: None,\n'
        '                timestamp_writes: None,\n'
        '                occlusion_query_set: None,\n'
        '                multiview_mask: None,\n'
        '            });\n'
        '            pass.set_pipeline(pipeline);\n'
        '            pass.set_bind_group(0, &final_bg, &[]);\n'
        '            pass.draw(0..3, 0..1);\n'
        '        }\n'
        '        self.queue.submit([enc.finish()]);\n'
        '        export_renderer::timing::add_submit(t.elapsed());\n'
        '        Some(())\n'
        '    }\n\n'
        '    pub fn render_export_prepared(&mut self, plan: &FramePlan, prep: Option<&PreparedPlan>) -> Option<(u32, u32, Vec<f32>)> {\n',
    ):
        fixed.append("crates/gpu/src/lib.rs (GpuCompositor render_to_view)")

    # Removed: the render_export_rgba8 injection (upstream now ships
    # render_export_rgba8_prepared/_texture and nothing calls the old name)
    # and the first plane-pool attempt (superseded by 9/9b above; its anchor
    # missed on current upstream and it would double-apply against 9b).

    # 15. Add hardware surface binding and direct surface rendering on ExportRenderer.
    # Dual-shape (main has shared_with_encoder; the v0.21.1 stable tag does not).
    _applied = fix(
        "crates/gpu/src/export_renderer.rs",
        'pub struct ExportRenderer {\n'
        '    _instance: wgpu::Instance,\n'
        '    device: wgpu::Device,\n'
        '    queue: wgpu::Queue,\n'
        '    shared_with_encoder: bool,\n'
        '    compositor: GpuCompositor,\n'
        '}\n',
        'pub struct ExportRenderer {\n'
        '    instance: wgpu::Instance,\n'
        '    adapter: wgpu::Adapter,\n'
        '    device: wgpu::Device,\n'
        '    queue: wgpu::Queue,\n'
        '    shared_with_encoder: bool,\n'
        '    compositor: GpuCompositor,\n'
        '    surface: Option<wgpu::Surface<\'static>>,\n'
        '    surface_format: Option<wgpu::TextureFormat>,\n'
        '}\n',
        record_miss=False,
    ) or fix(
        "crates/gpu/src/export_renderer.rs",
        'pub struct ExportRenderer {\n'
        '    _instance: wgpu::Instance,\n'
        '    #[expect(dead_code, reason = "kept for future frame-accuracy flows (readback fences)")]\n'
        '    device: wgpu::Device,\n'
        '    #[expect(dead_code, reason = "kept for future frame-accuracy flows (readback fences)")]\n'
        '    queue: wgpu::Queue,\n'
        '    compositor: GpuCompositor,\n'
        '}\n',
        'pub struct ExportRenderer {\n'
        '    instance: wgpu::Instance,\n'
        '    adapter: wgpu::Adapter,\n'
        '    #[expect(dead_code, reason = "kept for future frame-accuracy flows (readback fences)")]\n'
        '    device: wgpu::Device,\n'
        '    #[expect(dead_code, reason = "kept for future frame-accuracy flows (readback fences)")]\n'
        '    queue: wgpu::Queue,\n'
        '    compositor: GpuCompositor,\n'
        '    surface: Option<wgpu::Surface<\'static>>,\n'
        '    surface_format: Option<wgpu::TextureFormat>,\n'
        '}\n',
        record_miss=False,
    )
    if not _applied:
        MISSED_PATCHES.append("crates/gpu/src/export_renderer.rs: no ExportRenderer struct variant matched")
    if _applied:
        fixed.append("crates/gpu/src/export_renderer.rs (ExportRenderer surface field)")

    _applied = fix(
        "crates/gpu/src/export_renderer.rs",
        '        static SHARED: std::sync::OnceLock<Option<(wgpu::Instance, wgpu::Device, wgpu::Queue, bool, bool)>> = std::sync::OnceLock::new();\n'
        '        let (instance, device, queue, shared_with_encoder, offered) = SHARED\n',
        '        static SHARED: std::sync::OnceLock<Option<(wgpu::Instance, wgpu::Adapter, wgpu::Device, wgpu::Queue, bool, bool)>> = std::sync::OnceLock::new();\n'
        '        let (instance, adapter, device, queue, shared_with_encoder, offered) = SHARED\n',
        record_miss=False,
    ) or fix(
        "crates/gpu/src/export_renderer.rs",
        '        static SHARED: std::sync::OnceLock<Option<(wgpu::Instance, wgpu::Device, wgpu::Queue)>> = std::sync::OnceLock::new();\n'
        '        let (instance, device, queue) = SHARED\n',
        '        static SHARED: std::sync::OnceLock<Option<(wgpu::Instance, wgpu::Adapter, wgpu::Device, wgpu::Queue)>> = std::sync::OnceLock::new();\n'
        '        let (instance, adapter, device, queue) = SHARED\n',
        record_miss=False,
    )
    if not _applied:
        MISSED_PATCHES.append("crates/gpu/src/export_renderer.rs: no SHARED tuple variant matched")
    if _applied:
        fixed.append("crates/gpu/src/export_renderer.rs (ExportRenderer shared adapter)")

    _applied = fix(
        "crates/gpu/src/export_renderer.rs",
        '                Some((instance, device, queue, shared_with_encoder, open.is_some()))\n'
        '            })\n',
        '                Some((instance, adapter, device, queue, shared_with_encoder, open.is_some()))\n'
        '            })\n',
        record_miss=False,
    ) or fix(
        "crates/gpu/src/export_renderer.rs",
        '                Some((instance, device, queue))\n'
        '            })\n',
        '                Some((instance, adapter, device, queue))\n'
        '            })\n',
        record_miss=False,
    )
    if not _applied:
        MISSED_PATCHES.append("crates/gpu/src/export_renderer.rs: no shared-return variant matched")
    if _applied:
        fixed.append("crates/gpu/src/export_renderer.rs (ExportRenderer shared return adapter)")

    _applied = fix(
        "crates/gpu/src/export_renderer.rs",
        '        Some(Self { _instance: instance, device, queue, shared_with_encoder, compositor })\n'
        '    }\n',
        '        Some(Self { instance, adapter, device, queue, shared_with_encoder, compositor, surface: None, surface_format: None })\n'
        '    }\n',
        record_miss=False,
    ) or fix(
        "crates/gpu/src/export_renderer.rs",
        '        Some(Self { _instance: instance, device, queue, compositor })\n'
        '    }\n',
        '        Some(Self { instance, adapter, device, queue, compositor, surface: None, surface_format: None })\n'
        '    }\n',
        record_miss=False,
    )
    if not _applied:
        MISSED_PATCHES.append("crates/gpu/src/export_renderer.rs: no ExportRenderer constructor variant matched")
    if _applied:
        fixed.append("crates/gpu/src/export_renderer.rs (ExportRenderer new with adapter)")

    # v0.21.0 imports `prepare_with` (not `prepare`), so the surface path must use it.
    _gpu_surface_render = (
        '                let prep = prepare_with(plan, self.compositor.uploads_raw_16bit());\n'
        '                self.compositor.render_to_view(plan, Some(&prep), &view, format)?;\n'
    )
    if fix(
        "crates/gpu/src/export_renderer.rs",
        '    pub fn render(&mut self, project: &Project, seq: ItemId, t: Tick, opts: RenderOptions, sources: &dyn SourceProvider) -> Option<Image> {\n',
        '    pub fn bind_surface(&mut self, window_ptr: *mut std::ffi::c_void, w: u32, h: u32) -> bool {\n'
        '        if window_ptr.is_null() {\n'
        '            return false;\n'
        '        }\n'
        '        #[cfg(target_os = "android")]\n'
        '        {\n'
        '            #[link(name = "android")]\n'
        '            unsafe extern "C" {\n'
        '                fn ANativeWindow_setBuffersGeometry(window: *mut std::ffi::c_void, width: i32, height: i32, format: i32) -> i32;\n'
        '            }\n'
        '            unsafe {\n'
        '                // 1 = WINDOW_FORMAT_RGBA_8888 in android/native_window.h\n'
        '                let res = ANativeWindow_setBuffersGeometry(window_ptr, w as i32, h as i32, 1);\n'
        '                log::info!("ANativeWindow_setBuffersGeometry({w}x{h}, format=RGBA_8888) = {res}");\n'
        '            }\n'
        '        }\n'
        '        let non_null = match std::ptr::NonNull::new(window_ptr) {\n'
        '            Some(p) => p,\n'
        '            None => return false,\n'
        '        };\n'
        '        let handle = wgpu::rwh::AndroidNdkWindowHandle::new(non_null);\n'
        '        let target = wgpu::SurfaceTargetUnsafe::RawHandle {\n'
        '            raw_display_handle: Some(wgpu::rwh::RawDisplayHandle::Android(wgpu::rwh::AndroidDisplayHandle::new())),\n'
        '            raw_window_handle: wgpu::rwh::RawWindowHandle::AndroidNdk(handle),\n'
        '        };\n'
        '        let surface: wgpu::Surface<\'static> = match unsafe { self.instance.create_surface_unsafe(target) } {\n'
        '            Ok(s) => s,\n'
        '            Err(e) => {\n'
        '                log::warn!("Failed to create wgpu::Surface on native window: {e:?}");\n'
        '                return false;\n'
        '            }\n'
        '        };\n'
        '        let caps = surface.get_capabilities(&self.adapter);\n'
        '        log::info!("Surface capabilities: formats={:?}, present_modes={:?}, alpha={:?}", caps.formats, caps.present_modes, caps.alpha_modes);\n'
        '        if caps.formats.is_empty() || caps.present_modes.is_empty() {\n'
        '            log::warn!("Surface has no supported formats or present modes with adapter; declining surface mode");\n'
        '            return false;\n'
        '        }\n'
        '        let format = if caps.formats.contains(&crate::OUTPUT_FORMAT) { crate::OUTPUT_FORMAT } else { caps.formats[0] };\n'
        '        let present_mode = if caps.present_modes.contains(&wgpu::PresentMode::AutoNoVsync) { wgpu::PresentMode::AutoNoVsync } else { caps.present_modes[0] };\n'
        '        let alpha_mode = caps.alpha_modes[0];\n'
        '        let config = wgpu::SurfaceConfiguration {\n'
        '            usage: wgpu::TextureUsages::RENDER_ATTACHMENT,\n'
        '            format,\n'
        '            color_space: wgpu::SurfaceColorSpace::Auto,\n'
        '            width: w,\n'
        '            height: h,\n'
        '            present_mode,\n'
        '            desired_maximum_frame_latency: 2,\n'
        '            alpha_mode,\n'
        '            view_formats: vec![],\n'
        '        };\n'
        '        let configure_res = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {\n'
        '            surface.configure(&self.device, &config);\n'
        '        }));\n'
        '        if configure_res.is_err() {\n'
        '            log::warn!("surface.configure panicked on this hardware window; declining surface mode");\n'
        '            return false;\n'
        '        }\n'
        '        log::info!("ExportRenderer successfully configured hardware surface: {w}x{h} ({format:?})");\n'
        '        self.surface = Some(surface);\n'
        '        self.surface_format = Some(format);\n'
        '        true\n'
        '    }\n\n'
        '    pub fn render_plan_to_surface(&mut self, plan: &filmcraft_render::plan::FramePlan) -> Option<bool> {\n'
        '        let surface = self.surface.as_ref()?;\n'
        '        let format = self.surface_format?;\n'
        '        match plan {\n'
        '            FramePlan::Layers { .. } | FramePlan::Composite { .. } => {\n'
        '                if device_failed() {\n'
        '                    return None;\n'
        '                }\n'
        '                let surface_tex = match surface.get_current_texture() {\n'
        '                    wgpu::CurrentSurfaceTexture::Success(tex) | wgpu::CurrentSurfaceTexture::Suboptimal(tex) => tex,\n'
        '                    e => {\n'
        '                        log::warn!("Surface get_current_texture failed: {e:?}");\n'
        '                        return None;\n'
        '                    }\n'
        '                };\n'
        '                let view = surface_tex.texture.create_view(&wgpu::TextureViewDescriptor::default());\n'
        + _gpu_surface_render
        + '                self.queue.present(surface_tex);\n'
        '                if device_failed() {\n'
        '                    return None;\n'
        '                }\n'
        '                timing::add_frame();\n'
        '                Some(true)\n'
        '            }\n'
        '            FramePlan::Image(_) => None,\n'
        '        }\n'
        '    }\n\n'
        '    pub fn render_to_surface(\n'
        '        &mut self,\n'
        '        project: &Project,\n'
        '        seq: ItemId,\n'
        '        t: Tick,\n'
        '        opts: RenderOptions,\n'
        '        sources: &dyn SourceProvider,\n'
        '    ) -> Option<bool> {\n'
        '        let plan = plan_frame(project, seq, t, opts, self.compositor.caps(), sources);\n'
        '        self.render_plan_to_surface(&plan)\n'
        '    }\n\n'
        '    pub fn render(&mut self, project: &Project, seq: ItemId, t: Tick, opts: RenderOptions, sources: &dyn SourceProvider) -> Option<Image> {\n',
    ):
        fixed.append("crates/gpu/src/export_renderer.rs (ExportRenderer bind_surface, render_to_surface and render_rgba8)")

    # Removed: Pipeline fast-rgba8 dispatch injection. Upstream now has
    # frame_for_encoder/direct_rgba8 doing this natively (render_gpu_rgba8
    # resident/host dispatch); the old anchor (pool filter + gpu match)
    # no longer exists and the injection would duplicate upstream.

    # 16. Support surface rendering in Pipeline.
    _pipeline_fields = (
        '    pub src_w: u32,\n'
        '    pub src_h: u32,\n'
        '    surface_renderer: std::sync::Mutex<Option<Box<dyn FrameRenderer>>>,\n'
        '    surface_bound: std::sync::atomic::AtomicBool,\n'
        '    surface_caps: std::sync::atomic::AtomicU32,\n'
    )
    if fix(
        "crates/export/src/pipeline.rs",
        '    rgba8_direct: bool,\n',
        '    rgba8_direct: bool,\n' + _pipeline_fields,
    ):
        fixed.append("crates/export/src/pipeline.rs (Pipeline surface_bound field)")

    if fix(
        "crates/export/src/pipeline.rs",
        '            trim_pool: !settings.part_of_batch,\n'
        '            project: project.clone(),\n',
        '            trim_pool: !settings.part_of_batch,\n'
        '            src_w: q.settings.width,\n'
        '            src_h: q.settings.height,\n'
        '            surface_renderer: std::sync::Mutex::new(None),\n'
        '            surface_bound: std::sync::atomic::AtomicBool::new(false),\n'
        '            surface_caps: std::sync::atomic::AtomicU32::new(0),\n'
        '            project: project.clone(),\n',
    ):
        fixed.append("crates/export/src/pipeline.rs (Pipeline init surface_bound)")

    if fix(
        "crates/export/src/pipeline.rs",
        '    pub fn frame(&self, f: i64, sources: &dyn SourceProvider) -> (Vec<u8>, Vec<f32>) {\n',
        '    pub fn bind_surface(&self, window_ptr: *mut std::ffi::c_void) -> bool {\n'
        '        if !self.can_surface_render() {\n'
        '            return false;\n'
        '        }\n'
        '        let is_1to1 = (self.opts.scale - 1.0).abs() < 1e-4;\n'
        '        if cfg!(target_os = "android") {\n'
        '            if is_1to1 {\n'
        '                filmcraft_codecs::hw::set_direct_surface(window_ptr, self.w, self.h);\n'
        '                self.surface_bound.store(true, std::sync::atomic::Ordering::Relaxed);\n'
        '                log::info!("Pipeline configured direct 1:1 decoder-to-encoder hardware surface bridge for {}x{}", self.w, self.h);\n'
        '                return true;\n'
        '            } else if let Some(decoder_win) = filmcraft_codecs::hw::init_surface_scaler(window_ptr, self.src_w, self.src_h, self.w, self.h) {\n'
        '                filmcraft_codecs::hw::set_direct_surface(decoder_win, self.src_w, self.src_h);\n'
        '                self.surface_bound.store(true, std::sync::atomic::Ordering::Relaxed);\n'
        '                log::info!("Pipeline configured zero-copy HardwareSurfaceScaler: {}x{} -> {}x{}", self.src_w, self.src_h, self.w, self.h);\n'
        '                return true;\n'
        '            }\n'
        '        }\n'
        '        if let Some(pool) = &self.renderer {\n'
        '            let (w, h) = (self.w, self.h);\n'
        '            let mut free = pool.renderers.lock().unwrap_or_else(std::sync::PoisonError::into_inner);\n'
        '            if let Some(mut r) = free.pop() {\n'
        '                let ok = r.bind_surface(window_ptr, w, h);\n'
        '                if ok {\n'
        '                    let caps = r.caps();\n'
        '                    self.surface_caps.store(caps.adjust_side, std::sync::atomic::Ordering::Relaxed);\n'
        '                    *self.surface_renderer.lock().unwrap_or_else(std::sync::PoisonError::into_inner) = Some(r);\n'
        '                    self.surface_bound.store(true, std::sync::atomic::Ordering::Relaxed);\n'
        '                    log::info!("Pipeline configured GPU surface renderer for {}x{} (scale={:.3})", w, h, self.opts.scale);\n'
        '                    return true;\n'
        '                } else {\n'
        '                    free.push(r);\n'
        '                }\n'
        '            }\n'
        '        }\n'
        '        false\n'
        '    }\n\n'
        '    pub fn has_surface(&self) -> bool {\n'
        '        self.surface_bound.load(std::sync::atomic::Ordering::Relaxed)\n'
        '    }\n\n'
        '    pub fn can_surface_render(&self) -> bool {\n'
        '        let is_fullscreen = match self.geom.content {\n'
        '            None => true,\n'
        '            Some((cw, ch)) => cw == self.w as usize && ch == self.h as usize,\n'
        '        };\n'
        '        !self.hdr_out\n'
        '            && is_fullscreen\n'
        '            && self.geom.offset == (0, 0)\n'
        '            && !self.effects.image_overlay.enabled\n'
        '            && !self.effects.name_overlay.enabled\n'
        '            && !self.effects.timecode_overlay.enabled\n'
        '            && !self.effects.video_limiter.enabled\n'
        '    }\n\n'
        '    pub fn surface_caps(&self) -> filmcraft_render::plan::DeviceCaps {\n'
        '        filmcraft_render::plan::DeviceCaps {\n'
        '            adjust_side: self.surface_caps.load(std::sync::atomic::Ordering::Relaxed),\n'
        '            ..filmcraft_render::plan::DeviceCaps::NONE\n'
        '        }\n'
        '    }\n\n'
        '    pub fn plan_frame(&self, t: filmcraft_time::Tick, sources: &dyn SourceProvider) -> filmcraft_render::plan::FramePlan {\n'
        '        filmcraft_render::plan::plan_frame(&self.project, self.seq, t, self.opts, self.surface_caps(), sources)\n'
        '    }\n\n'
        '    pub fn render_plan_to_surface(&self, plan: &filmcraft_render::plan::FramePlan) -> Option<bool> {\n'
        '        if filmcraft_codecs::hw::has_direct_surface() {\n'
        '            if filmcraft_codecs::hw::has_surface_scaler() {\n'
        '                return Some(filmcraft_codecs::hw::blit_surface_scaler());\n'
        '            }\n'
        '            return Some(true);\n'
        '        }\n'
        '        let mut guard = self.surface_renderer.lock().unwrap_or_else(std::sync::PoisonError::into_inner);\n'
        '        let r = guard.as_mut()?;\n'
        '        r.render_plan_to_surface(plan)\n'
        '    }\n\n'
        '    pub fn render_to_surface(&self, t: filmcraft_time::Tick, sources: &dyn SourceProvider) -> Option<bool> {\n'
        '        let plan = self.plan_frame(t, sources);\n'
        '        self.render_plan_to_surface(&plan)\n'
        '    }\n\n'
        '    /// Output frame `f` as straight sRGB RGBA8 at the output size, or for HDR exports the encoded\n'
        '    /// R\'G\'B\' floats (3 per pixel).\n'
        '    pub fn frame(&self, f: i64, sources: &dyn SourceProvider) -> (Vec<u8>, Vec<f32>) {\n',
    ):
        fixed.append("crates/export/src/pipeline.rs (Pipeline bind_surface and render_to_surface)")

    # 17. Bind surface in Exporter::set_up and use step_surface_batch for zero-copy hardware encoding.
    _applied = fix(
        "crates/export/src/job.rs",
        '        let venc = make_venc(&settings, pipe.w, pipe.h, pipe.rate)?;\n',
        '        let mut venc = make_venc(&settings, pipe.w, pipe.h, pipe.rate)?;\n',
        record_miss=False,
    ) or fix(
        "crates/export/src/job.rs",
        '        let (venc, declined) = make_venc(&settings, pipe.w, pipe.h, pipe.rate)?;\n',
        '        let (mut venc, declined) = make_venc(&settings, pipe.w, pipe.h, pipe.rate)?;\n',
        record_miss=False,
    )
    if not _applied:
        MISSED_PATCHES.append("crates/export/src/job.rs: no make_venc anchor variant matched")
    if _applied:
        fixed.append("crates/export/src/job.rs (Exporter let mut venc in set_up)")

    if fix(
        "crates/export/src/job.rs",
        '        let measured = !settings.effects.loudness.enabled || audio.is_none();\n'
        '        Ok(Self {\n',
        '        let measured = !settings.effects.loudness.enabled || audio.is_none();\n'
        '        if pipe.can_surface_render() {\n'
        '            if let Some(surface_ptr) = venc.input_surface() {\n'
        '                filmcraft_codecs::release_idle();\n'
        '                if pipe.bind_surface(surface_ptr) {\n'
        '                    log::info!("Exporter enabled zero-copy hardware surface pipeline for {}x{}", pipe.w, pipe.h);\n'
        '                } else {\n'
        '                    log::warn!("Pipeline failed to bind hardware surface; falling back to buffer mode");\n'
        '                    let _ = venc.fallback_to_buffer();\n'
        '                }\n'
        '            }\n'
        '        }\n'
        '        Ok(Self {\n',
    ):
        fixed.append("crates/export/src/job.rs (Exporter bind_surface in set_up)")

    if fix(
        "crates/export/src/job.rs",
        '        if self.next < self.f1 {\n'
        '            return self.step_batch(sources, progress);\n'
        '        }\n',
        '        if self.next < self.f1 {\n'
        '            if self.pipe.has_surface() && self.venc.input_surface().is_some() {\n'
        '                return self.step_surface_batch(sources, progress);\n'
        '            }\n'
        '            return self.step_batch(sources, progress);\n'
        '        }\n',
    ):
        fixed.append("crates/export/src/job.rs (Exporter step_surface_batch dispatch)")

    if fix(
        "crates/export/src/job.rs",
        '    /// Encode (and mux) the batch starting at `self.next`, rendering the one after it meanwhile.\n'
        '    fn step_batch(&mut self, sources: &dyn SourceProvider, progress: &Progress) -> Result<Step> {\n',
        '    fn step_surface_batch(&mut self, sources: &dyn SourceProvider, progress: &Progress) -> Result<Step> {\n'
        '        let f = self.next;\n'
        '        let batch_size = if cfg!(target_os = "android") { 64 } else { self.batch_len() };\n'
        '        let end = self.next.saturating_add(batch_size).min(self.f1);\n'
        '        if end <= f {\n'
        '            return Err(ExportError::Encode("internal: an empty batch was rendered".into()));\n'
        '        }\n'
        '        let cuts: Vec<i64> = (f + 1..=end).filter(|&g| (g - self.f0) % INTERLEAVE == 0).collect();\n'
        '        let mut mixed = Vec::with_capacity(cuts.len());\n'
        '        if let Some(sr) = self.audio.as_ref().map(|a| a.sr) {\n'
        '            let t = web_time::Instant::now();\n'
        '            for &g in &cuts {\n'
        '                let until = self.sample_at_frame(g, sr);\n'
        '                mixed.push(self.audio.as_mut().and_then(|a| a.pull(until, sources)));\n'
        '            }\n'
        '            note_stage(Stage::Audio, t.elapsed());\n'
        '        }\n'
        '        if filmcraft_media::pending::take() {\n'
        '            return Ok(Step::Pending);\n'
        '        }\n'
        '        let mut mixed = mixed.into_iter();\n'
        '        let pipe = self.pipe.clone();\n'
        '        let f0 = self.f0;\n'
        '        let pipe_w = pipe.w;\n'
        '        let pipe_h = pipe.h;\n'
        '        for fi in f..end {\n'
        '            if progress.cancel.load(Ordering::Relaxed) {\n'
        '                filmcraft_codecs::hw::clear_direct_surface();\n'
        '                filmcraft_codecs::release_idle();\n'
        '                return Err(ExportError::Cancelled);\n'
        '            }\n'
        '            let t = pipe.rate.tick_of(fi);\n'
        '            let plan = pipe.plan_frame(t, sources);\n'
        '            let rendered = timed(Stage::Render, || pipe.render_plan_to_surface(&plan));\n'
        '            if rendered != Some(true) {\n'
        '                log::warn!("Hardware surface render fallback at frame {fi}; switching to buffer batch");\n'
        '                filmcraft_codecs::hw::clear_direct_surface();\n'
        '                filmcraft_codecs::release_idle();\n'
        '                let _ = self.venc.fallback_to_buffer();\n'
        '                return self.step_batch(sources, progress);\n'
        '            }\n'
        '            let fr = EncoderFrame {\n'
        '                width: pipe_w,\n'
        '                height: pipe_h,\n'
        '                rgba: &[],\n'
        '                hdr: None,\n'
        '                index: (fi - f0) as u64,\n'
        '            };\n'
        '            let packets = match timed(Stage::Encode, || self.venc.encode(&fr)) {\n'
        '                Ok(p) => p,\n'
        '                Err(e) => return Err(e),\n'
        '            };\n'
        '            self.queued.extend(packets);\n'
        '            if cuts.contains(&(fi + 1)) {\n'
        '                let mux_res = timed(Stage::Mux, || -> Result<()> {\n'
        '                    if self.mux.is_none() && self.mxf.is_none() {\n'
        '                        self.open_mux()?;\n'
        '                    }\n'
        '                    let packets = std::mem::take(&mut self.queued);\n'
        '                    self.write_video(packets)\n'
        '                });\n'
        '                mux_res?;\n'
        '                let pcm = mixed.next().flatten();\n'
        '                timed(Stage::Audio, || self.write_audio(pcm))?;\n'
        '            }\n'
        '        }\n'
        '        progress.done.fetch_add((end - f) as u64, Ordering::Relaxed);\n'
        '        self.next = end;\n'
        '        Ok(Step::Progress)\n'
        '    }\n\n'
        '    /// Encode (and mux) the batch starting at `self.next`, rendering the one after it meanwhile.\n'
        '    fn step_batch(&mut self, sources: &dyn SourceProvider, progress: &Progress) -> Result<Step> {\n',
    ):
        fixed.append("crates/export/src/job.rs (Exporter step_surface_batch implementation)")

    if fix(
        "crates/export/src/job.rs",
        '        note_stage(Stage::Finish, finishing.elapsed());\n'
        '        let secs = self.t0.elapsed().as_secs_f64();\n',
        '        note_stage(Stage::Finish, finishing.elapsed());\n'
        '        filmcraft_codecs::hw::clear_direct_surface();\n'
        '        filmcraft_codecs::release_idle();\n'
        '        let secs = self.t0.elapsed().as_secs_f64();\n',
    ):
        fixed.append("crates/export/src/job.rs (Exporter finish direct surface cleanup)")

    if fix(
        "crates/export/src/job.rs",
        '        if progress.cancel.load(Ordering::Relaxed) {\n'
        '            self.ahead = None;\n'
        '            return Err(ExportError::Cancelled);\n'
        '        }\n',
        '        if progress.cancel.load(Ordering::Relaxed) {\n'
        '            self.ahead = None;\n'
        '            filmcraft_codecs::hw::clear_direct_surface();\n'
        '            filmcraft_codecs::release_idle();\n'
        '            return Err(ExportError::Cancelled);\n'
        '        }\n',
    ):
        fixed.append("crates/export/src/job.rs (Exporter cancel direct surface cleanup)")

    if fix(
        "crates/export/src/job.rs",
        'impl Exporter {\n',
        'impl Drop for Exporter {\n'
        '    fn drop(&mut self) {\n'
        '        filmcraft_codecs::hw::clear_direct_surface();\n'
        '        filmcraft_codecs::release_idle();\n'
        '    }\n'
        '}\n\n'
        'impl Exporter {\n',
    ):
        fixed.append("crates/export/src/job.rs (Exporter Drop cleanup)")

    # Smooth playback (#182): on Android cpal 0.16's AAudio backend reports
    # AudioTrack.getMinBufferSize (a byte count) as the minimum frame count, so the 512-frame
    # buffer FilmCraft asks for is rejected and the stream runs on the large default buffer: the
    # audio clock then advances in ~85-110 ms steps on some devices (Snapdragon 8 Elite). The
    # Program monitor picked its frame from that raw clock and showed ~12 pictures a second,
    # skipping 2-3 frames each time (yellow drop dot), while the UI and the Timeline playhead
    # (already smoothed) ran at 60 fps. Show the frame on the same smoothed clock: wall time since
    # the last drawn position, eased 10% per UI frame toward the audio clock, never stepping back,
    # jumping at once past 0.25 s (seeks, loops). A no-op where the audio clock is already smooth.
    if fix(
        "crates/ui-egui/src/app/playback.rs",
        '            self.session.set_playhead(t);\n'
        '            self.playback.smooth_playhead = Some((self.smooth_playhead(t, now), now));\n',
        '            let shown = self.smooth_playhead(t, now);\n'
        '            self.session.set_playhead(shown);\n'
        '            self.playback.smooth_playhead = Some((shown, now));\n',
    ):
        fixed.append("crates/ui-egui/src/app/playback.rs (Program frame follows the smoothed playback clock)")

    # Android performance: frame workers, UI frame/plan caches, GOP decode pool and animation
    # caches otherwise scale for a desktop (6 workers, 768 MB frame cache, 1 GiB plan/GOP budgets,
    # every-core decode pool, 14-frame playback prefetch). Cap them on Android.
    if fix(
        "crates/ui-egui/src/frames.rs",
        "impl PlanCache {\n"
        "    const MAX: usize = 96;\n"
        "    const BUDGET: usize = 1 << 30;\n",
        "impl PlanCache {\n"
        "    const MAX: usize = 96;\n"
        "    #[cfg(target_os = \"android\")]\n"
        "    const BUDGET: usize = 128 << 20;\n"
        "    #[cfg(not(target_os = \"android\"))]\n"
        "    const BUDGET: usize = 1 << 30;\n",
    ):
        fixed.append("crates/ui-egui/src/frames.rs (Android plan cache cap)")
    if fix(
        "crates/ui-egui/src/frames.rs",
        "        let shared = Arc::new(Shared {\n"
        "            queue: Mutex::new(VecDeque::new()),\n"
        "            cv: Condvar::new(),\n"
        "            done: Mutex::new(Cache { map: HashMap::new(), bytes: 0, budget: 768 << 20, clock: 0 }),\n",
        "        let shared = Arc::new(Shared {\n"
        "            queue: Mutex::new(VecDeque::new()),\n"
        "            cv: Condvar::new(),\n"
        "            done: Mutex::new(Cache { map: HashMap::new(), bytes: 0, budget: if cfg!(target_os = \"android\") { 192 << 20 } else { 768 << 20 }, clock: 0 }),\n",
    ):
        fixed.append("crates/ui-egui/src/frames.rs (Android frame cache cap)")
    if fix(
        "crates/ui-egui/src/frames.rs",
        "    pub fn default_workers() -> usize {\n"
        "        std::thread::available_parallelism().map(|n| n.get().clamp(2, 6)).unwrap_or(3)\n"
        "    }\n",
        "    pub fn default_workers() -> usize {\n"
        "        let max = if cfg!(target_os = \"android\") { 3 } else { 6 };\n"
        "        std::thread::available_parallelism().map(|n| n.get().clamp(2, max)).unwrap_or(3.min(max))\n"
        "    }\n",
    ):
        fixed.append("crates/ui-egui/src/frames.rs (Android frame worker cap)")
    if fix(
        "crates/ui-egui/src/frames.rs",
        "pub fn prefetch_depth(speed: f64) -> i64 {\n"
        "    if speed.abs() > 1.5 { 24 } else { 14 }\n"
        "}\n",
        "pub fn prefetch_depth(speed: f64) -> i64 {\n"
        "    if cfg!(target_os = \"android\") {\n"
        "        if speed.abs() > 1.5 { 6 } else { 4 }\n"
        "    } else if speed.abs() > 1.5 {\n"
        "        24\n"
        "    } else {\n"
        "        14\n"
        "    }\n"
        "}\n",
    ):
        fixed.append("crates/ui-egui/src/frames.rs (Android playback prefetch depth)")
    if fix(
        "crates/codecs/src/gop.rs",
        "const MAX_LIVE_DECODERS: usize = 4;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_LIVE_DECODERS: usize = 2;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_LIVE_DECODERS: usize = 4;\n",
    ):
        fixed.append("crates/codecs/src/gop.rs (Android live decoder cap)")
    if fix(
        "crates/codecs/src/gop.rs",
        "pub const FRAME_BUDGET: usize = 1 << 30;\n",
        "#[cfg(target_os = \"android\")]\npub const FRAME_BUDGET: usize = 192 << 20;\n#[cfg(not(target_os = \"android\"))]\npub const FRAME_BUDGET: usize = 1 << 30;\n",
    ):
        fixed.append("crates/codecs/src/gop.rs (Android GOP frame budget cap)")
    if fix(
        "crates/codecs/src/gop.rs",
        "    POOL.get_or_init(|| {\n"
        "        let n = std::thread::available_parallelism().map(std::num::NonZeroUsize::get).unwrap_or(1);\n"
        "        rayon::ThreadPoolBuilder::new().num_threads(n).thread_name(|i| format!(\"decode-{i}\")).build().ok()\n"
        "    })\n",
        "    POOL.get_or_init(|| {\n"
        "        let n = std::thread::available_parallelism().map(std::num::NonZeroUsize::get).unwrap_or(1);\n"
        "        let n = if cfg!(target_os = \"android\") { n.min(4) } else { n };\n"
        "        rayon::ThreadPoolBuilder::new().num_threads(n).thread_name(|i| format!(\"decode-{i}\")).build().ok()\n"
        "    })\n",
    ):
        fixed.append("crates/codecs/src/gop.rs (Android decode pool thread cap)")
    if fix(
        "crates/media/src/animated.rs",
        "pub const MAX_DECODED_BYTES: usize = 1 << 30;\n",
        "#[cfg(target_os = \"android\")]\npub const MAX_DECODED_BYTES: usize = 128 << 20;\n#[cfg(not(target_os = \"android\"))]\npub const MAX_DECODED_BYTES: usize = 1 << 30;\n",
    ):
        fixed.append("crates/media/src/animated.rs (Android animation decoded bytes cap)")
    if fix(
        "crates/media/src/animated.rs",
        "const MAX_DECODED_FRAME_BYTES: usize = 512 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_DECODED_FRAME_BYTES: usize = 128 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_DECODED_FRAME_BYTES: usize = 512 << 20;\n",
    ):
        fixed.append("crates/media/src/animated.rs (Android animation frame bytes cap)")
    if fix(
        "crates/media/src/animated.rs",
        "pub const ANIMATED_BUDGET: usize = 1 << 30;\n",
        "#[cfg(target_os = \"android\")]\npub const ANIMATED_BUDGET: usize = 256 << 20;\n#[cfg(not(target_os = \"android\"))]\npub const ANIMATED_BUDGET: usize = 1 << 30;\n",
    ):
        fixed.append("crates/media/src/animated.rs (Android animation cache budget cap)")
elif app == "vectorcraft":
    if fix("crates/render/src/images.rs", '#[cfg(target_os = "linux")]', '#[cfg(any(target_os = "linux", target_os = "android"))]'):
        fixed.append("crates/render/src/images.rs (Android meminfo)")
    # nusb 0.2.9 keeps its Android usbfs backend private: `nusb::list_devices()` is compiled only
    # for Linux, macOS, Windows and wasm, so vectorcraft-cut's Android cfg failed to build. Treat
    # Android like the systems without a USB backend (serial, network and file ports still work)
    # until nusb exports device listing there.
    if fix_all("crates/cut/src/device.rs", 'target_os = "android", ', ""):
        fixed.append("crates/cut/src/device.rs (USB cutter discovery needs nusb list_devices, absent on Android)")
    if fix_all("crates/cut/Cargo.toml", 'target_os = "android", ', ""):
        fixed.append("crates/cut/Cargo.toml (no nusb on Android)")
    # The Android MCP bridge names the control request type; the UI crate only imports it
    # privately, so re-export it for the shell.
    if fix(
        "crates/ui-egui/src/lib.rs",
        "use craft::automation::{ControlChannel, ControlRequest};",
        "pub use craft::automation::{ControlChannel, ControlRequest};",
    ):
        fixed.append("crates/ui-egui/src/lib.rs (ControlRequest re-export for the Android MCP bridge)")
    fix_all("crates/render/src/images.rs", '#[cfg(any(target_os = "linux", test))]', '#[cfg(any(target_os = "linux", target_os = "android", test))]')
    fix("crates/render/src/images.rs", '#[cfg(not(any(target_os = "linux", windows, target_os = "macos", target_os = "freebsd")))]', '#[cfg(not(any(target_os = "linux", target_os = "android", windows, target_os = "macos", target_os = "freebsd")))]')
    if fix(
        "crates/ui-egui/src/dialogs/modal.rs",
        "        .show(ctx, add)?;\n    keep_rest(ctx, id, shown.response.rect.height());\n    shown.inner",
        "        .show(ctx, add)?;\n"
        "    let dialog_layer = shown.response.layer_id;\n"
        "    let popups: Vec<Id> = ctx.viewport(|vp| {\n"
        "        vp.this_pass\n"
        "            .layers\n"
        "            .get(&dialog_layer)\n"
        "            .map_or_else(Vec::new, |layer| layer.open_popups.iter().copied().collect())\n"
        "    });\n"
        "    for popup_id in popups {\n"
        "        let popup_layer = egui::LayerId::new(egui::Order::Foreground, popup_id);\n"
        "        if dialog_layer.order == popup_layer.order && dialog_layer != popup_layer {\n"
        "            ctx.set_sublayer(dialog_layer, popup_layer);\n"
        "        }\n"
        "    }\n"
        "    keep_rest(ctx, id, shown.response.rect.height());\n"
        "    shown.inner",
    ):
        fixed.append("crates/ui-egui/src/dialogs/modal.rs (keep modal popups above modal dialog)")
    # Edit › Preferences › User Interface: off-by-default toggle for the Android virtual trackpad.
    if fix(
        "crates/ui-egui/src/prefs_dialog/model.rs",
        '            "uiScaling" => self.slider(ui, key, 0.75..=2.0, 0.05, Some(UnitKind::Times), |v| json!(v)),\n',
        '            "uiScaling" => {\n'
        "                let changed = self.slider(ui, key, 0.75..=2.0, 0.05, Some(UnitKind::Times), |v| json!(v));\n"
        + virtual_trackpad_toggle_rs("                ")
        + "\n"
        "                changed\n"
        "            }\n",
    ):
        fixed.append("crates/ui-egui/src/prefs_dialog/model.rs (Android virtual trackpad toggle)")
    # Android perf #1: raise CMYK ink-compose band size so interactive frames don't spawn
    # fresh OS threads on every frame (write_bands uses std::thread::scope per call).
    if fix(
        "crates/render/src/ink.rs",
        "const BAND_PIXELS: usize = 1 << 16;",
        'const BAND_PIXELS: usize = if cfg!(target_os = "android") { 1 << 20 } else { 1 << 16 };',
    ):
        fixed.append("crates/render/src/ink.rs (avoid per-frame thread spawns on small Android CMYK frames)")
    # Android perf #2: expose ink::compose_into so CMYK display frames write directly into
    # the aligned Vec<u32> buffer instead of allocating Vec<u8> and copying 9+ MB word-by-word.
    if fix(
        "crates/render/src/ink.rs",
        "pub(crate) fn compose(cmy: &[u8], k: &[u8], rich: &[u8], opts: &RenderOptions, threads: u16) -> (Vec<u8>, usize) {\n"
        "    // With a proof that preserves the numbers, the inks show as the proof's device shows them,\n"
        "    // and the background as it shows white paper.\n"
        "    let lut = match crate::proof::preserving(opts) {\n"
        "        Some(p) => proofed_lut(p),\n"
        "        None => cached(&DISPLAY, InkLut::build).0,\n"
        "    };\n"
        "    // Match the premultiplied bytes written beneath an empty pixel on each plane.\n"
        "    let premultiplied = |rgba| {\n"
        "        let mut pixel = [0; 4];\n"
        "        crate::renderer::over_background(&mut pixel, rgba);\n"
        "        pixel\n"
        "    };\n"
        "    let bg = opts\n"
        "        .background\n"
        "        .map(|b| (premultiplied(Ink::Cmy.fixed8(b)), premultiplied(Ink::K.fixed8(b)), premultiplied(crate::proof::under_art(opts, b))));\n"
        "    let mut out = vec![0; cmy.len().min(k.len()) / 4 * 4];\n"
        "    let pixels = out.len() / 4;\n"
        "    let bands = (pixels / BAND_PIXELS).clamp(1, usize::from(threads).max(1));\n"
        "    // A proof shows its device's black, not Appearance of Black's rich black.\n"
        "    let rich_black = needs_black_coverage(opts);\n"
        "    let size = pixels.div_ceil(bands).max(1) * 4;\n"
        "    let used = write_bands(&mut out, size, |at, part| {\n"
        "        let end = at + part.len();\n"
        "        let coverage = if rich_black { rich.get(at / 4..).unwrap_or_default() } else { &[] };\n"
        "        compose_band(part, &cmy[at..end], &k[at..end], &lut, bg, coverage);\n"
        "    });\n"
        "    (out, used)\n"
        "}",
        "pub(crate) fn compose(cmy: &[u8], k: &[u8], rich: &[u8], opts: &RenderOptions, threads: u16) -> (Vec<u8>, usize) {\n"
        "    let mut out = vec![0; cmy.len().min(k.len()) / 4 * 4];\n"
        "    let used = compose_into(&mut out, cmy, k, rich, opts, threads);\n"
        "    (out, used)\n"
        "}\n"
        "\n"
        "pub(crate) fn compose_into(out: &mut [u8], cmy: &[u8], k: &[u8], rich: &[u8], opts: &RenderOptions, threads: u16) -> usize {\n"
        "    // With a proof that preserves the numbers, the inks show as the proof's device shows them,\n"
        "    // and the background as it shows white paper.\n"
        "    let lut = match crate::proof::preserving(opts) {\n"
        "        Some(p) => proofed_lut(p),\n"
        "        None => cached(&DISPLAY, InkLut::build).0,\n"
        "    };\n"
        "    // Match the premultiplied bytes written beneath an empty pixel on each plane.\n"
        "    let premultiplied = |rgba| {\n"
        "        let mut pixel = [0; 4];\n"
        "        crate::renderer::over_background(&mut pixel, rgba);\n"
        "        pixel\n"
        "    };\n"
        "    let bg = opts\n"
        "        .background\n"
        "        .map(|b| (premultiplied(Ink::Cmy.fixed8(b)), premultiplied(Ink::K.fixed8(b)), premultiplied(crate::proof::under_art(opts, b))));\n"
        "    let pixels = out.len() / 4;\n"
        "    let bands = (pixels / BAND_PIXELS).clamp(1, usize::from(threads).max(1));\n"
        "    // A proof shows its device's black, not Appearance of Black's rich black.\n"
        "    let rich_black = needs_black_coverage(opts);\n"
        "    let size = pixels.div_ceil(bands).max(1) * 4;\n"
        "    write_bands(out, size, |at, part| {\n"
        "        let end = at + part.len();\n"
        "        let coverage = if rich_black { rich.get(at / 4..).unwrap_or_default() } else { &[] };\n"
        "        compose_band(part, &cmy[at..end], &k[at..end], &lut, bg, coverage);\n"
        "    })\n"
        "}",
    ):
        fixed.append("crates/render/src/ink.rs (add zero-copy compose_into)")
    if fix(
        "crates/render/src/renderer.rs",
        "            let pixels = if matches!(output, FrameOutput::Inks) {\n"
        "                ink::amounts(&cmy, &k)\n"
        "            } else {\n"
        "                let rich = if ink::needs_black_coverage(opts) {\n"
        "                    self.black_coverage(budgets, initial_band_work, banded, |r, ink| {\n"
        "                        r.draw_frame(&Frame { ink, exact_pans: true, plates: None, ..frame }, w, h)\n"
        "                    })\n"
        "                } else {\n"
        "                    Vec::new()\n"
        "                };\n"
        "                if let FrameOutput::Sample(extra) = output {\n"
        "                    *extra.borrow_mut() = RegionPlanes { inks: Some(ink::amounts(&cmy, &k)), coverage: (!rich.is_empty()).then(|| rich.clone()) };\n"
        "                }\n"
        "                if matches!(output, FrameOutput::BlackCoverage) {\n"
        "                    // Store coverage in four bytes per pixel for the same downsampling as the frame.\n"
        "                    for (i, pixel) in cmy.as_chunks_mut::<4>().0.iter_mut().enumerate() {\n"
        "                        *pixel = [rich.get(i).copied().unwrap_or(0); 4];\n"
        "                    }\n"
        "                    std::mem::take(&mut cmy)\n"
        "                } else {\n"
        "                    let (pixels, composed) = ink::compose(&cmy, &k, &rich, opts, threads);\n"
        "                    self.stats.ink_threads = composed;\n"
        "                    pixels\n"
        "                }\n"
        "            };\n"
        "            drop((cmy, k));\n"
        "            P::from_bytes(pixels)",
        "            let pixels = if matches!(output, FrameOutput::Inks) {\n"
        "                P::from_bytes(ink::amounts(&cmy, &k))\n"
        "            } else {\n"
        "                let rich = if ink::needs_black_coverage(opts) {\n"
        "                    self.black_coverage(budgets, initial_band_work, banded, |r, ink| {\n"
        "                        r.draw_frame(&Frame { ink, exact_pans: true, plates: None, ..frame }, w, h)\n"
        "                    })\n"
        "                } else {\n"
        "                    Vec::new()\n"
        "                };\n"
        "                if let FrameOutput::Sample(extra) = output {\n"
        "                    *extra.borrow_mut() = RegionPlanes { inks: Some(ink::amounts(&cmy, &k)), coverage: (!rich.is_empty()).then(|| rich.clone()) };\n"
        "                }\n"
        "                if matches!(output, FrameOutput::BlackCoverage) {\n"
        "                    // Store coverage in four bytes per pixel for the same downsampling as the frame.\n"
        "                    for (i, pixel) in cmy.as_chunks_mut::<4>().0.iter_mut().enumerate() {\n"
        "                        *pixel = [rich.get(i).copied().unwrap_or(0); 4];\n"
        "                    }\n"
        "                    P::from_bytes(std::mem::take(&mut cmy))\n"
        "                } else {\n"
        "                    let mut out = P::blank(cmy.len().min(k.len()) / 4);\n"
        "                    self.stats.ink_threads = ink::compose_into(out.bytes_mut(), &cmy, &k, &rich, opts, threads);\n"
        "                    out\n"
        "                }\n"
        "            };\n"
        "            drop((cmy, k));\n"
        "            pixels",
    ):
        fixed.append("crates/render/src/renderer.rs (zero-copy CMYK display compose_into)")
    # Android perf #3: render at 0.5x resolution (4x fewer pixels) while actively dragging
    # or interacting on Android, then snap back to full 1.0x resolution on release.
    if fix(
        "crates/ui-egui/src/canvas/raster.rs",
        "    let ppp = frame_ppp(rect.size(), device_ppp, max_side);\n"
        "    let (w, h) = frame_size(rect.size(), ppp);\n"
        "    // View › Pixel Preview: the art as it rasterizes, one pixel per point, while a document pixel\n"
        "    // is bigger than a screen pixel (below that the screen render already shows it).\n"
        "    let pixel = (app.ui.view.pixel_preview && view.zoom * device_ppp as f64 > 1.0).then(|| pixel_region(&view, max_side)).flatten();",
        "    let mut ppp = frame_ppp(rect.size(), device_ppp, max_side);\n"
        "    // View › Pixel Preview: the art as it rasterizes, one pixel per point, while a document pixel\n"
        "    // is bigger than a screen pixel (below that the screen render already shows it).\n"
        "    let pixel = (app.ui.view.pixel_preview && view.zoom * device_ppp as f64 > 1.0).then(|| pixel_region(&view, max_side)).flatten();\n"
        '    if cfg!(target_os = "android") && pixel.is_none() && (st.interaction.is_some() || in_gesture(app, ui.ctx())) {\n'
        "        ppp *= 0.5;\n"
        "    }\n"
        "    let (w, h) = frame_size(rect.size(), ppp);",
    ):
        fixed.append("crates/ui-egui/src/canvas/raster.rs (0.5x interactive preview scale on Android)")

    # Android performance: cap image/history/FX/raster caches (each currently sizes at 25% of
    # RAM or 512 MB-1 GiB on a phone) and run the low-resolution fill worker on 2 raster threads
    # instead of duplicating the main worker's 4-thread pool.
    if fix(
        "crates/render/src/images.rs",
        "pub const IMAGE_CACHE_MAX: usize = 1 << 30;\n",
        "#[cfg(target_os = \"android\")]\npub const IMAGE_CACHE_MAX: usize = 256 << 20;\n#[cfg(not(target_os = \"android\"))]\npub const IMAGE_CACHE_MAX: usize = 1 << 30;\n",
    ):
        fixed.append("crates/render/src/images.rs (Android image cache max cap)")
    if fix(
        "crates/render/src/images.rs",
        "fn budget_for(memory: u64) -> usize {\n"
        "    usize::try_from(memory / 4).unwrap_or(usize::MAX).min(usize::MAX / 4)\n"
        "}\n",
        "fn budget_for(memory: u64) -> usize {\n"
        "    #[cfg(target_os = \"android\")]\n"
        "    {\n"
        "        return usize::try_from(memory / 4).unwrap_or(usize::MAX).min(256 << 20).min(usize::MAX / 4);\n"
        "    }\n"
        "    #[cfg(not(target_os = \"android\"))]\n"
        "    {\n"
        "        usize::try_from(memory / 4).unwrap_or(usize::MAX).min(usize::MAX / 4)\n"
        "    }\n"
        "}\n",
    ):
        fixed.append("crates/render/src/images.rs (Android image cache budget cap)")
    if fix(
        "crates/engine/src/history.rs",
        "pub(crate) fn history_budget_for(memory: Option<u64>) -> usize {\n"
        "    memory.filter(|&m| m > 0).map_or(1 << 30, |m| usize::try_from(m / 4).unwrap_or(usize::MAX).clamp(64 << 20, usize::MAX / 4))\n"
        "}\n",
        "pub(crate) fn history_budget_for(memory: Option<u64>) -> usize {\n"
        "    #[cfg(target_os = \"android\")]\n"
        "    {\n"
        "        return memory\n"
        "            .filter(|&m| m > 0)\n"
        "            .map_or(128 << 20, |m| usize::try_from(m / 4).unwrap_or(usize::MAX).clamp(64 << 20, 128 << 20).min(usize::MAX / 4));\n"
        "    }\n"
        "    #[cfg(not(target_os = \"android\"))]\n"
        "    {\n"
        "        memory.filter(|&m| m > 0).map_or(1 << 30, |m| usize::try_from(m / 4).unwrap_or(usize::MAX).clamp(64 << 20, usize::MAX / 4))\n"
        "    }\n"
        "}\n",
    ):
        fixed.append("crates/engine/src/history.rs (Android history budget cap)")
    if fix(
        "crates/render/src/fx/entries.rs",
        "pub(crate) const FX_RASTER_BUDGET: usize = 512 << 20;\n",
        "#[cfg(target_os = \"android\")]\npub(crate) const FX_RASTER_BUDGET: usize = 128 << 20;\n#[cfg(not(target_os = \"android\"))]\npub(crate) const FX_RASTER_BUDGET: usize = 512 << 20;\n",
    ):
        fixed.append("crates/render/src/fx/entries.rs (Android FX raster cache cap)")
    for name, old, android in (
        ("TEXT_BUDGET", 128, 64),
        ("CHAR_STROKE_BUDGET", 128, 64),
        ("PATTERN_BUDGET", 128, 64),
        ("TYPE_EDGE_BUDGET", 128, 64),
        ("CLIP_BUDGET", 32, 16),
        ("FX_ART_BUDGET", 64, 32),
        ("PLACED_ART_BUDGET", 64, 32),
        ("BRUSH_BUDGET", 64, 32),
        ("LIVE_BUDGET", 64, 32),
    ):
        if fix(
            "crates/render/src/lru.rs",
            f"pub(crate) const {name}: usize = {old} << 20;\n",
            f"#[cfg(target_os = \"android\")]\npub(crate) const {name}: usize = {android} << 20;\n"
            f"#[cfg(not(target_os = \"android\"))]\npub(crate) const {name}: usize = {old} << 20;\n",
        ):
            fixed.append(f"crates/render/src/lru.rs (Android {name} cap)")
    if fix(
        "crates/render/src/placed_document.rs",
        "const BUDGET: usize = 512 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst BUDGET: usize = 128 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst BUDGET: usize = 512 << 20;\n",
    ):
        fixed.append("crates/render/src/placed_document.rs (Android placed document cache cap)")
    if fix(
        "crates/render/src/paint.rs",
        "const MAX_DECODE_ALLOC: u64 = if cfg!(target_arch = \"wasm32\") { 512 << 20 } else { 2 << 30 };\n",
        "const MAX_DECODE_ALLOC: u64 = if cfg!(target_arch = \"wasm32\") || cfg!(target_os = \"android\") { 512 << 20 } else { 2 << 30 };\n",
    ):
        fixed.append("crates/render/src/paint.rs (Android paint decode allocation cap)")
    if fix(
        "crates/render/src/renderer.rs",
        "impl Renderer {\n"
        "    pub fn new() -> Self {\n"
        "        // Envelopes map type from its glyphs here too, without an engine session.\n"
        "        vectorcraft_text::register_envelope_ink();\n",
        "impl Renderer {\n"
        "    /// A renderer whose vello_cpu contexts use `threads` rasterizer threads (0 = current thread).\n"
        "    pub fn with_threads(mut self, threads: u16) -> Self {\n"
        "        self.threads = threads;\n"
        "        self\n"
        "    }\n"
        "\n"
        "    pub fn new() -> Self {\n"
        "        // Envelopes map type from its glyphs here too, without an engine session.\n"
        "        vectorcraft_text::register_envelope_ink();\n",
    ):
        fixed.append("crates/render/src/renderer.rs (Renderer::with_threads for fill worker)")
    if fix(
        "crates/ui-egui/src/render_worker.rs",
        "    pub fn spawn(ctx: egui::Context) -> Option<Self> {\n"
        "        Self::spawn_with_render(ctx, trim_generation, render)\n"
        "    }\n"
        "\n"
        "    /// Spawn with the generation reader and frame renderer used for each job.\n"
        "    pub(crate) fn spawn_with_render(\n"
        "        ctx: egui::Context,\n"
        "        generation: impl Fn() -> u64 + Send + 'static,\n"
        "        mut draw: impl FnMut(&mut Renderer, &mut Option<crate::canvas::KeptFrame>, Job) -> Done + Send + 'static,\n"
        "    ) -> Option<Self> {\n",
        "    pub fn spawn(ctx: egui::Context) -> Option<Self> {\n"
        "        Self::spawn_with_render(ctx, trim_generation, render)\n"
        "    }\n"
        "\n"
        "    /// Spawn the low-resolution fill worker with fewer raster threads on Android so it does\n"
        "    /// not compete with the main render worker for the big cores.\n"
        "    pub fn spawn_fill(ctx: egui::Context) -> Option<Self> {\n"
        "        Self::spawn_with_render_threads(ctx, trim_generation, render, if cfg!(target_os = \"android\") { Some(2) } else { None })\n"
        "    }\n"
        "\n"
        "    /// Spawn with the generation reader and frame renderer used for each job.\n"
        "    pub(crate) fn spawn_with_render(\n"
        "        ctx: egui::Context,\n"
        "        generation: impl Fn() -> u64 + Send + 'static,\n"
        "        draw: impl FnMut(&mut Renderer, &mut Option<crate::canvas::KeptFrame>, Job) -> Done + Send + 'static,\n"
        "    ) -> Option<Self> {\n"
        "        Self::spawn_with_render_threads(ctx, generation, draw, None)\n"
        "    }\n"
        "\n"
        "    fn spawn_with_render_threads(\n"
        "        ctx: egui::Context,\n"
        "        generation: impl Fn() -> u64 + Send + 'static,\n"
        "        mut draw: impl FnMut(&mut Renderer, &mut Option<crate::canvas::KeptFrame>, Job) -> Done + Send + 'static,\n"
        "        threads: Option<u16>,\n"
        "    ) -> Option<Self> {\n",
    ):
        fixed.append("crates/ui-egui/src/render_worker.rs (Worker::spawn_fill)")
    if fix(
        "crates/ui-egui/src/render_worker.rs",
        "            .spawn(move || {\n"
        "                let mut r = Renderer::new();\n"
        "                let mut kept = None;\n",
        "            .spawn(move || {\n"
        "                let mut r = match threads {\n"
        "                    Some(n) => Renderer::new().with_threads(n),\n"
        "                    None => Renderer::new(),\n"
        "                };\n"
        "                let mut kept = None;\n",
    ):
        fixed.append("crates/ui-egui/src/render_worker.rs (fill worker thread count)")
    if fix(
        "crates/ui-egui/src/canvas/raster.rs",
        "            app.canvas.fill_worker = crate::render_worker::Worker::spawn(ui.ctx().clone());\n",
        "            app.canvas.fill_worker = crate::render_worker::Worker::spawn_fill(ui.ctx().clone());\n",
    ):
        fixed.append("crates/ui-egui/src/canvas/raster.rs (fill worker uses reduced thread count)")
elif app == "pdfcraft":
    if fix(
        "crates/ui-egui/src/chrome.rs",
        "    let out = TitleBar::new()\n",
        "    let out = TitleBar::new()\n        .frame(craft::ui::shell::Frame::Native)\n",
    ):
        fixed.append("crates/ui-egui/src/chrome.rs (hide window caption buttons and space)")
    if fix(
        "crates/ui-egui/src/app.rs",
        "            printer_source: None,\n",
        "            printer_source: None,\n            print_handler: None,\n",
    ):
        fixed.append("crates/ui-egui/src/app.rs (print_handler)")
    if fix(
        "crates/ui-egui/src/lib.rs",
        "    pub printer_source: Option<PrinterSource>,\n",
        "    pub printer_source: Option<PrinterSource>,\n    pub print_handler: Option<std::sync::Arc<dyn Fn(&str, &[u8]) -> Result<String, String> + Send + Sync>>,\n",
    ):
        fixed.append("crates/ui-egui/src/lib.rs (print_handler)")
    if fix(
        "crates/ui-egui/src/workflows/print_ui.rs",
        "        let spooler = self.spooler.clone();\n        std::thread::spawn(move || {\n",
        "        let spooler = self.spooler.clone();\n        let handler = self.print_handler.clone();\n        std::thread::spawn(move || {\n",
    ) or fix(
        "crates/ui-egui/src/workflows/print_ui.rs",
        "        let ctx = self.ctx.clone();\n        std::thread::spawn(move || {\n",
        "        let ctx = self.ctx.clone();\n        let handler = self.print_handler.clone();\n        std::thread::spawn(move || {\n",
    ):
        fixed.append("crates/ui-egui/src/workflows/print_ui.rs (handler closure)")
    old_print_spooler = """            let result = match &spooler {
                Some(submit) => submit(&bytes, &job),
                None => spool::submit_with_progress(&bytes, &job, &mut |sent, sheets| {
                    let _ = tx.send(JobNews::Sent(sent, sheets));
                    repaint();
                })
                .map_err(|e| e.to_string()),
            };"""
    new_print_spooler = """            let result = if let Some(handler) = &handler {
                let name = if job.title.is_empty() { "PdfCraft".to_string() } else { job.title.clone() };
                handler(&name, &bytes)
            } else if let Some(submit) = &spooler {
                submit(&bytes, &job)
            } else {
                spool::submit_with_progress(&bytes, &job, &mut |sent, sheets| {
                    let _ = tx.send(JobNews::Sent(sent, sheets));
                    repaint();
                }).map_err(|e| e.to_string())
            };"""
    if fix("crates/ui-egui/src/workflows/print_ui.rs", old_print_spooler, new_print_spooler):
        fixed.append("crates/ui-egui/src/workflows/print_ui.rs (send_to_printer spooler)")
    modern_spooler_target = """                match &spooler {
                    Some(submit) => submit(&bytes, &job),
                    None => spool::submit_with_progress(&bytes, &job, &mut |sent, sheets| {
                        progress.set(sent, sheets);
                        wake.wake();
                    })
                    .map_err(|e| e.to_string()),
                }"""
    modern_spooler_repl = """                if let Some(handler) = &handler {
                    let name = if job.title.is_empty() { "PdfCraft".to_string() } else { job.title.clone() };
                    handler(&name, &bytes)
                } else {
                    match &spooler {
                        Some(submit) => submit(&bytes, &job),
                        None => spool::submit_with_progress(&bytes, &job, &mut |sent, sheets| {
                            progress.set(sent, sheets);
                            wake.wake();
                        })
                        .map_err(|e| e.to_string()),
                    }
                }"""
    if fix(
        "crates/ui-egui/src/workflows/print_ui.rs",
        "        let spooler = self.spooler.clone();\n        self.print_tasks.jobs.submit(",
        "        let spooler = self.spooler.clone();\n        let handler = self.print_handler.clone();\n        self.print_tasks.jobs.submit(",
    ):
        fixed.append("crates/ui-egui/src/workflows/print_ui.rs (jobs.submit handler closure)")
    if fix("crates/ui-egui/src/workflows/print_ui.rs", modern_spooler_target, modern_spooler_repl):
        fixed.append("crates/ui-egui/src/workflows/print_ui.rs (modern send_to_printer spooler)")

    # Android performance: cap OCR/optimize/export/page-text workers and page-text cache so
    # background PDF jobs do not saturate all big.LITTLE cores or retain 64 MB of text per doc.
    if fix(
        "crates/optimize/src/pool.rs",
        "const MAX_WORKERS: usize = 8;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_WORKERS: usize = 4;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_WORKERS: usize = 8;\n",
    ):
        fixed.append("crates/optimize/src/pool.rs (Android optimize worker cap)")
    if fix(
        "crates/engine/src/doc_state.rs",
        "    std::thread::available_parallelism().map(std::num::NonZeroUsize::get).unwrap_or(4).clamp(2, 8) - 1\n",
        "    std::thread::available_parallelism().map(std::num::NonZeroUsize::get).unwrap_or(4).clamp(2, if cfg!(target_os = \"android\") { 4 } else { 8 }) - 1\n",
    ):
        fixed.append("crates/engine/src/doc_state.rs (Android page render thread cap)")
    if fix(
        "crates/engine/src/export.rs",
        "const MAX_IMAGE_WORKERS: usize = 8;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_IMAGE_WORKERS: usize = 4;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_IMAGE_WORKERS: usize = 8;\n",
    ):
        fixed.append("crates/engine/src/export.rs (Android export image worker cap)")
    if fix(
        "crates/automation/src/pages.rs",
        "    let workers = if cfg!(target_arch = \"wasm32\") { 1 } else { std::thread::available_parallelism().map_or(1, std::num::NonZeroUsize::get).min(8) };\n",
        "    let workers = if cfg!(target_arch = \"wasm32\") { 1 } else { std::thread::available_parallelism().map_or(1, std::num::NonZeroUsize::get).min(if cfg!(target_os = \"android\") { 4 } else { 8 }) };\n",
    ):
        fixed.append("crates/automation/src/pages.rs (Android page extraction worker cap)")
    if fix(
        "crates/automation/src/text_cache.rs",
        "const BYTE_BUDGET: usize = 64 * 1024 * 1024;\n",
        "#[cfg(target_os = \"android\")]\nconst BYTE_BUDGET: usize = 24 * 1024 * 1024;\n#[cfg(not(target_os = \"android\"))]\nconst BYTE_BUDGET: usize = 64 * 1024 * 1024;\n",
    ):
        fixed.append("crates/automation/src/text_cache.rs (Android page text cache cap)")
elif app == "figcraft":
    # craft_font_catalog::Os::current() returns Os::None on Android, which makes font_dirs() and
    # font_store_dir() return empty/None. Treat Android as Os::Unix so system_font_dirs() reads
    # the font folders and FONTCONFIG_FILE set up by system_fonts::install_font_env().
    if fix(
        "crates/text/src/fontdb.rs",
        "    #[cfg(all(unix, not(target_os = \"macos\")))]\n"
        "    {\n"
        "        // The standard folders, the user's (`~/.fonts`, `$XDG_DATA_HOME/fonts`), `$XDG_DATA_DIRS`\n"
        "        // and those fontconfig names (NixOS and Guix keep fonts only there).\n"
        "        v.extend(craft_font_catalog::font_dirs(&craft_font_catalog::FontEnv::from_process()));\n"
        "    }\n"
        "    // Fonts any Craft app downloaded into the suite's font store (a download being installed is a\n"
        "    // `.part` file, which the walk skips).\n"
        "    #[cfg(not(target_arch = \"wasm32\"))]\n"
        "    v.extend(craft_font_catalog::font_store_dir(&craft_font_catalog::FontEnv::from_process()));\n",
        "    #[cfg(all(unix, not(target_os = \"macos\")))]\n"
        "    {\n"
        "        // The standard folders, the user's (`~/.fonts`, `$XDG_DATA_HOME/fonts`), `$XDG_DATA_DIRS`\n"
        "        // and those fontconfig names (NixOS and Guix keep fonts only there).\n"
        "        let mut env = craft_font_catalog::FontEnv::from_process();\n"
        "        if cfg!(target_os = \"android\") {\n"
        "            env.os = craft_font_catalog::Os::Unix;\n"
        "        }\n"
        "        v.extend(craft_font_catalog::font_dirs(&env));\n"
        "    }\n"
        "    // Fonts any Craft app downloaded into the suite's font store (a download being installed is a\n"
        "    // `.part` file, which the walk skips).\n"
        "    #[cfg(not(target_arch = \"wasm32\"))]\n"
        "    {\n"
        "        let mut env = craft_font_catalog::FontEnv::from_process();\n"
        "        if cfg!(target_os = \"android\") {\n"
        "            env.os = craft_font_catalog::Os::Unix;\n"
        "        }\n"
        "        v.extend(craft_font_catalog::font_store_dir(&env));\n"
        "    }\n",
    ):
        fixed.append("crates/text/src/fontdb.rs (Android font_dirs/font_store_dir)")
    # On Android touch release (TouchPhase::Ended), egui-winit emits PointerGone in the same
    # frame as PointerButton release, clearing both `hover_pos()` and `latest_pos()` to None while
    # `interact_pos()` retains the release position. Fall back to `interact_pos()` on release so
    # layer reordering, reparenting into frames/groups, and dropping layers onto pages commit on
    # touchscreens.
    if fix(
        "crates/ui-egui/src/panels/layers.rs",
        "    let dragging: Option<NodeId> = ui.data(|d| d.get_temp(layer_drag_id()));\n"
        "    let pointer = ui.input(|i| i.pointer.hover_pos());\n",
        "    let dragging: Option<NodeId> = ui.data(|d| d.get_temp(layer_drag_id()));\n"
        "    let pointer = ui.input(|i| i.pointer.hover_pos().or_else(|| i.pointer.any_released().then(|| i.pointer.interact_pos()).flatten()));\n",
    ):
        fixed.append("crates/ui-egui/src/panels/layers.rs (touch drop onto pages)")
    if fix(
        "crates/ui-egui/src/panels/layers.rs",
        "    if !ui.input(|i| i.pointer.latest_pos()).is_some_and(|p| moved.inner_rect.expand2(vec2(0.0, 3.0)).contains(p)) {\n",
        "    if !ui.input(|i| i.pointer.hover_pos().or_else(|| i.pointer.any_released().then(|| i.pointer.interact_pos()).flatten())).is_some_and(|p| moved.inner_rect.expand2(vec2(0.0, 3.0)).contains(p)) {\n",
    ):
        fixed.append("crates/ui-egui/src/panels/layers.rs (touch drop bounds in pages)")
    if fix(
        "crates/ui-egui/src/panels/layers.rs",
        "            let clip = ui.clip_rect();\n"
        "            let over = dragging.is_some() && ui.input(|i| i.pointer.hover_pos()).is_some_and(|p| r.contains(p) && clip.contains(p));\n"
        "            // What is inside the dragged layers, and inside an instance, takes no drop.\n"
        "            refused |= over\n"
        "                && (doc.ancestors(row.id).iter().any(|a| moving.contains(a))\n"
        "                    || n.parent.is_some_and(|p| figcraft_engine::components::structure_locked(&doc, p)));\n"
        "            if dragging.is_some()\n"
        "                && !blocked(row.id)\n"
        "                && let Some(p) = ui.input(|i| i.pointer.hover_pos())\n"
        "                && r.contains(p)\n"
        "                && clip.contains(p)\n",
        "            let clip = ui.clip_rect();\n"
        "            let drag_pos = if dragging.is_some() {\n"
        "                ui.input(|i| i.pointer.hover_pos().or_else(|| i.pointer.any_released().then(|| i.pointer.interact_pos()).flatten()))\n"
        "            } else {\n"
        "                None\n"
        "            };\n"
        "            let over = drag_pos.is_some_and(|p| r.contains(p) && clip.contains(p));\n"
        "            // What is inside the dragged layers, and inside an instance, takes no drop.\n"
        "            refused |= over\n"
        "                && (doc.ancestors(row.id).iter().any(|a| moving.contains(a))\n"
        "                    || n.parent.is_some_and(|p| figcraft_engine::components::structure_locked(&doc, p)));\n"
        "            if dragging.is_some()\n"
        "                && !blocked(row.id)\n"
        "                && let Some(p) = drag_pos\n"
        "                && r.contains(p)\n"
        "                && clip.contains(p)\n",
    ):
        fixed.append("crates/ui-egui/src/panels/layers.rs (touch drop in layer hierarchy)")
    if fix(
        "crates/ui-egui/src/panels/list_drag.rs",
        "        let (pos, released) = ui.input(|i| (i.pointer.latest_pos(), i.pointer.any_released()));\n",
        "        let (pos, released) = ui.input(|i| (i.pointer.hover_pos().or_else(|| i.pointer.any_released().then(|| i.pointer.interact_pos()).flatten()), i.pointer.any_released()));\n",
    ):
        fixed.append("crates/ui-egui/src/panels/list_drag.rs (touch drop)")

    # Android performance: image decoded/unadjusted/animation caches and the isolated-layer
    # budget are desktop-sized (512 MB caches, 2 GB layers); the adjust pass and band pool also
    # spawn one thread per logical core. Cap them on Android.
    if fix(
        "crates/render/src/images.rs",
        "const MAX_DECODED_BYTES: u64 = 512 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_DECODED_BYTES: u64 = 256 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_DECODED_BYTES: u64 = 512 << 20;\n",
    ):
        fixed.append("crates/render/src/images.rs (Android single image decode cap)")
    if fix(
        "crates/render/src/images.rs",
        "pub(crate) const MAX_CACHED_BYTES: u64 = 512 << 20;\n",
        "#[cfg(target_os = \"android\")]\npub(crate) const MAX_CACHED_BYTES: u64 = 192 << 20;\n#[cfg(not(target_os = \"android\"))]\npub(crate) const MAX_CACHED_BYTES: u64 = 512 << 20;\n",
    ):
        fixed.append("crates/render/src/images.rs (Android decoded image cache cap)")
    if fix(
        "crates/render/src/images.rs",
        "const MAX_UNADJUSTED_BYTES: u64 = 256 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_UNADJUSTED_BYTES: u64 = 128 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_UNADJUSTED_BYTES: u64 = 256 << 20;\n",
    ):
        fixed.append("crates/render/src/images.rs (Android unadjusted image cache cap)")
    if fix(
        "crates/render/src/images.rs",
        "pub const MAX_ANIMATION_BYTES: u64 = 128 << 20;\n",
        "#[cfg(target_os = \"android\")]\npub const MAX_ANIMATION_BYTES: u64 = 64 << 20;\n#[cfg(not(target_os = \"android\"))]\npub const MAX_ANIMATION_BYTES: u64 = 128 << 20;\n",
    ):
        fixed.append("crates/render/src/images.rs (Android animation bytes cap)")
    if fix(
        "crates/render/src/images.rs",
        "const MAX_CACHED_ANIMATION_BYTES: u64 = 256 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_CACHED_ANIMATION_BYTES: u64 = 96 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_CACHED_ANIMATION_BYTES: u64 = 256 << 20;\n",
    ):
        fixed.append("crates/render/src/images.rs (Android animation cache cap)")
    if fix(
        "crates/render/src/images.rs",
        "        let jobs = std::thread::available_parallelism().map_or(1, usize::from).min(pixels.len() / PIXELS_PER_JOB);\n",
        "        let max_jobs = if cfg!(target_os = \"android\") { 4 } else { usize::MAX };\n"
        "        let jobs = std::thread::available_parallelism().map_or(1, usize::from).min(pixels.len() / PIXELS_PER_JOB).min(max_jobs);\n",
    ):
        fixed.append("crates/render/src/images.rs (Android image adjust thread cap)")
    if fix(
        "crates/render/src/layer_budget.rs",
        "pub const BUDGET: u64 = 2 << 30;\n",
        "#[cfg(target_os = \"android\")]\npub const BUDGET: u64 = 512 << 20;\n#[cfg(not(target_os = \"android\"))]\npub const BUDGET: u64 = 2 << 30;\n",
    ):
        fixed.append("crates/render/src/layer_budget.rs (Android isolated layer budget cap)")
    if fix(
        "crates/render/src/lib.rs",
        "fn band_pool() -> Option<&'static rayon::ThreadPool> {\n"
        "    static POOL: std::sync::OnceLock<Option<rayon::ThreadPool>> = std::sync::OnceLock::new();\n"
        "    POOL.get_or_init(|| rayon::ThreadPoolBuilder::new().thread_name(|i| format!(\"figcraft-band-{i}\")).stack_size(RENDER_STACK).build().ok()).as_ref()\n"
        "}\n",
        "fn band_pool() -> Option<&'static rayon::ThreadPool> {\n"
        "    static POOL: std::sync::OnceLock<Option<rayon::ThreadPool>> = std::sync::OnceLock::new();\n"
        "    POOL.get_or_init(|| {\n"
        "        let builder = rayon::ThreadPoolBuilder::new().thread_name(|i| format!(\"figcraft-band-{i}\")).stack_size(RENDER_STACK);\n"
        "        #[cfg(target_os = \"android\")]\n"
        "        let builder = builder.num_threads(std::thread::available_parallelism().map_or(2, |n| n.get().clamp(1, 4)));\n"
        "        builder.build().ok()\n"
        "    })\n"
        "    .as_ref()\n"
        "}\n",
    ):
        fixed.append("crates/render/src/lib.rs (Android render band pool cap)")
    if fix(
        "crates/engine/src/icons_sketch.rs",
        "    let threads = std::thread::available_parallelism().map_or(1, usize::from).clamp(1, 8);\n",
        "    let threads = std::thread::available_parallelism().map_or(1, usize::from).clamp(1, if cfg!(target_os = \"android\") { 4 } else { 8 });\n",
    ):
        fixed.append("crates/engine/src/icons_sketch.rs (Android icon sketch worker cap)")

elif app == "solidcraft":
    # rquickjs-sys 0.15 ships prebuilt bindings only for selected targets; Android is not one of
    # them (the same gap upstream already handles for FreeBSD and 32-bit Windows). Leave the JS
    # runtime out on Android and use the existing "unavailable" fallback instead of pulling in
    # bindgen/libclang; the workspace script runtime then fails cleanly when asked to run TS.
    if fix(
        "crates/script/Cargo.toml",
        '[target.\'cfg(not(any(all(target_os = "windows", target_arch = "x86"), target_os = "freebsd")))\'.dependencies]',
        '[target.\'cfg(not(any(all(target_os = "windows", target_arch = "x86"), target_os = "freebsd", target_os = "android")))\'.dependencies]',
    ):
        fixed.append("crates/script/Cargo.toml (skip rquickjs on Android: no prebuilt bindings)")
    if fix_all(
        "crates/script/src/ts/mod.rs",
        '#[cfg(not(any(all(target_os = "windows", target_arch = "x86"), target_os = "freebsd")))]',
        '#[cfg(not(any(all(target_os = "windows", target_arch = "x86"), target_os = "freebsd", target_os = "android")))]',
    ):
        fixed.append("crates/script/src/ts/mod.rs (Android uses unavailable TS runtime)")
    if fix_all(
        "crates/script/src/ts/mod.rs",
        '#[cfg(any(all(target_os = "windows", target_arch = "x86"), target_os = "freebsd"))]',
        '#[cfg(any(all(target_os = "windows", target_arch = "x86"), target_os = "freebsd", target_os = "android"))]',
    ):
        fixed.append("crates/script/src/ts/mod.rs (include unavailable.rs on Android)")

    # Bypass wasmtime JIT runtime on Android (prevents multi-gigabyte memory consumption and OOM crashes)
    if fix(
        "crates/craft-plugin-wasm/Cargo.toml",
        '[target.\'cfg(any(target_arch = "x86_64", target_arch = "aarch64"))\'.dependencies]',
        '[target.\'cfg(all(any(target_arch = "x86_64", target_arch = "aarch64"), not(target_os = "android")))\'.dependencies]',
    ):
        fixed.append("crates/craft-plugin-wasm/Cargo.toml (bypass wasmtime on Android)")

    if fix_all(
        "crates/craft-plugin-wasm/src/lib.rs",
        '#[cfg(any(target_arch = "x86_64", target_arch = "aarch64"))]',
        '#[cfg(all(any(target_arch = "x86_64", target_arch = "aarch64"), not(target_os = "android")))]',
    ):
        fixed.append("crates/craft-plugin-wasm/src/lib.rs (cfg not android for native)")

    if fix_all(
        "crates/craft-plugin-wasm/src/lib.rs",
        '#[cfg(not(any(target_arch = "x86_64", target_arch = "aarch64")))]',
        '#[cfg(not(all(any(target_arch = "x86_64", target_arch = "aarch64"), not(target_os = "android"))))]',
    ):
        fixed.append("crates/craft-plugin-wasm/src/lib.rs (cfg android fallback)")

    if fix(
        "crates/craft-plugin-wasm/src/lib.rs",
        '#[cfg(all(any(target_arch = "x86_64", target_arch = "aarch64"), not(target_os = "android")))]\n'
        'pub use native::screen::{ScreenSession, thread_stack_bytes as screen_thread_stack_bytes};\n',
        '#[cfg(all(any(target_arch = "x86_64", target_arch = "aarch64"), not(target_os = "android")))]\n'
        'pub use native::screen::{ScreenSession, thread_stack_bytes as screen_thread_stack_bytes};\n'
        '#[cfg(not(all(any(target_arch = "x86_64", target_arch = "aarch64"), not(target_os = "android"))))]\n'
        'pub struct ScreenSession {\n'
        '    spec: craft_plugin::screen::ScreenSpec,\n'
        '}\n'
        '#[cfg(not(all(any(target_arch = "x86_64", target_arch = "aarch64"), not(target_os = "android"))))]\n'
        'impl ScreenSession {\n'
        '    pub fn start(_manifest: &Manifest, _component: &[u8], _file: Option<&std::path::Path>, _options: RuntimeOptions) -> Result<Self> {\n'
        '        Err(craft_plugin::HostError::Trap { reason: "component execution requires an x86-64 or AArch64 native build".into() })\n'
        '    }\n'
        '    pub fn spec(&self) -> &craft_plugin::screen::ScreenSpec {\n'
        '        &self.spec\n'
        '    }\n'
        '    pub fn tick(&mut self, _now_ms: u64, _input: &[craft_plugin::screen::Input]) -> Result<Option<craft_plugin::screen::Frame>> {\n'
        '        Err(craft_plugin::HostError::Trap { reason: "component execution requires an x86-64 or AArch64 native build".into() })\n'
        '    }\n'
        '}\n'
        '#[cfg(not(all(any(target_arch = "x86_64", target_arch = "aarch64"), not(target_os = "android"))))]\n'
        'pub fn screen_thread_stack_bytes(_manifest: &Manifest, _options: RuntimeOptions) -> Result<usize> {\n'
        '    Err(craft_plugin::HostError::Trap { reason: "component execution requires an x86-64 or AArch64 native build".into() })\n'
        '}\n',
    ):
        fixed.append("crates/craft-plugin-wasm/src/lib.rs (cfg android screen fallback)")

    if fix(
        "crates/craft-plugin-wasm/src/lib.rs",
        '#[cfg(all(any(target_arch = "x86_64", target_arch = "aarch64"), not(target_os = "android")))]\n'
        'pub fn precompile(manifest: &Manifest, component: &[u8], options: RuntimeOptions) -> Result<bool> {\n'
        '    native::precompile(manifest, component, options)\n'
        '}\n',
        '#[cfg(all(any(target_arch = "x86_64", target_arch = "aarch64"), not(target_os = "android")))]\n'
        'pub fn precompile(manifest: &Manifest, component: &[u8], options: RuntimeOptions) -> Result<bool> {\n'
        '    native::precompile(manifest, component, options)\n'
        '}\n'
        '#[cfg(not(all(any(target_arch = "x86_64", target_arch = "aarch64"), not(target_os = "android"))))]\n'
        'pub fn precompile(_manifest: &Manifest, _component: &[u8], _options: RuntimeOptions) -> Result<bool> {\n'
        '    Err(craft_plugin::HostError::Trap { reason: "component execution requires an x86-64 or AArch64 native build".into() })\n'
        '}\n',
    ):
        fixed.append("crates/craft-plugin-wasm/src/lib.rs (cfg android precompile fallback)")

    # Android Bionic threads default to 1 MiB stacks, while SolidCore B-Rep kernel algorithms
    # recurse deeply and expect 8 MiB stacks (see crates/kernel/src/par.rs).
    if fix(
        "crates/ui-egui/src/file_load.rs",
        '        let _ = std::thread::Builder::new().name("file-load-picture".into()).spawn(move || {',
        '        let _ = std::thread::Builder::new().name("file-load-picture".into()).stack_size(8 << 20).spawn(move || {',
    ):
        fixed.append("crates/ui-egui/src/file_load.rs (8 MiB stack for file-load-picture)")
    if fix(
        "crates/ui-egui/src/file_load.rs",
        '    let spawned = std::thread::Builder::new().name("file-load".into()).spawn(move || {',
        '    let spawned = std::thread::Builder::new().name("file-load".into()).stack_size(8 << 20).spawn(move || {',
    ):
        fixed.append("crates/ui-egui/src/file_load.rs (8 MiB stack for file-load)")
    if fix(
        "crates/ui-egui/src/open_meshing.rs",
        '        let spawned = !browser\n'
        '            && threads()\n'
        '            && std::thread::Builder::new()\n'
        '                .name("open-meshing".into())\n'
        '                .spawn(move || {',
        '        let spawned = !browser\n'
        '            && threads()\n'
        '            && std::thread::Builder::new()\n'
        '                .name("open-meshing".into())\n'
        '                .stack_size(8 << 20)\n'
        '                .spawn(move || {',
    ):
        fixed.append("crates/ui-egui/src/open_meshing.rs (8 MiB stack for open-meshing)")

    # HLR scoped workers spawn with the default stack, unlike every other kernel
    # thread (par::kernel_thread and the rayon pools all use KERNEL_STACK 8 MiB).
    # HLR recurses over B-Rep faces like the rest of solidcore; give it the same.
    # (Upstream's step_in parallel code already uses this exact pattern.)
    if fix(
        "crates/kernel-solidcore/src/hlr.rs",
        'std::thread::Builder::new().name("solidcraft-hlr".into()).spawn_scoped(scope, work)',
        'crate::par::kernel_thread("solidcraft-hlr").spawn_scoped(scope, work)',
    ):
        fixed.append("crates/kernel-solidcore/src/hlr.rs (8 MiB stack for HLR scoped workers)")

elif app == "notecraft":
    if fix(
        "crates/ui-egui/src/app.rs",
        "    pub fn open_path(&mut self, path: &str) {\n"
        "        // An explicit command-line/control request wins over the page saved by the\n",
        "    pub fn open_path(&mut self, path: &str) {\n"
        "        let p = Path::new(path);\n"
        "        if p.extension().and_then(|e| e.to_str()).is_some_and(|e| {\n"
        "            e.eq_ignore_ascii_case(\"one\")\n"
        "                || e.eq_ignore_ascii_case(\"onetoc2\")\n"
        "                || e.eq_ignore_ascii_case(\"onepkg\")\n"
        "        }) {\n"
        "            self.import_onenote_source(p.to_path_buf());\n"
        "            return;\n"
        "        }\n"
        "        // An explicit command-line/control request wins over the page saved by the\n",
    ):
        fixed.append("crates/ui-egui/src/app.rs (import .one/.onetoc2/.onepkg in open_path)")
    # The upstream Java activity (android/java) is not built by the builder's generated shell.
    # Point the Rust JNI helper at the builder's com.anything.notecraft.NoteCraftActivity, which
    # implements the same static callbacks (notably All-files-access and storage roots; #271).
    if fix_all(
        "crates/ui-egui/src/java.android.rs",
        "com.alientechsoftware.notecraft.NoteCraftActivity",
        "com.anything.notecraft.NoteCraftActivity",
    ):
        fixed.append("crates/ui-egui/src/java.android.rs (builder NoteCraftActivity JNI class)")

elif app in ("coiman-tablet", "coiman-mobile"):
    if fix(
        "crates/coiman-ide/src/app/shell/window.rs",
        "            match hovered {\n"
        "                Some(ZoomPart::Code) => self.change_font_zoom(ctx, ZoomPart::Code, self.font_size * delta),\n"
        "                Some(ZoomPart::Terminal) => {\n"
        "                    self.change_font_zoom(ctx, ZoomPart::Terminal, self.terminal_font() * delta);\n"
        "                }\n"
        "                None => self.change_zoom(ctx, self.zoom * delta),\n"
        "            }\n",
        "            match hovered {\n"
        "                Some(ZoomPart::Terminal) => {\n"
        "                    self.change_font_zoom(ctx, ZoomPart::Terminal, self.terminal_font() * delta);\n"
        "                }\n"
        "                #[cfg(not(target_os = \"android\"))]\n"
        "                Some(ZoomPart::Code) => self.change_font_zoom(ctx, ZoomPart::Code, self.font_size * delta),\n"
        "                #[cfg(not(target_os = \"android\"))]\n"
        "                None => self.change_zoom(ctx, self.zoom * delta),\n"
        "                #[cfg(target_os = \"android\")]\n"
        "                _ => {}\n"
        "            }\n",
    ):
        fixed.append("crates/coiman-ide/src/app/shell/window.rs (disable pinch UI zoom on Android, keep terminal zoom)")

    # Touch on the editor text: a drag puts the cursor where the finger has reached and then
    # extends the selection from there, like a mouse drag, instead of scrolling the view.
    # Scrolling stays available on the scrollbar/minimap and via wheel/two-finger gestures;
    # a tap still places the cursor and a long press still selects the word.
    if fix(
        "crates/coiman-ide/src/ui/touch.rs",
        "            (G::Idle, true) | (G::Waiting, true) if f.moved > SLOP => (G::Scrolling, A::Scroll),",
        "            (G::Idle, true) | (G::Waiting, true) if f.moved > SLOP => (G::Selecting, A::PlaceCursor),",
    ):
        fixed.append("crates/coiman-ide/src/ui/touch.rs (touch drag on text selects like a mouse, no scroll)")
    if fix(
        "crates/coiman-ide/src/ui/touch.rs",
        "    fn a_drag_scrolls_and_never_selects() {\n"
        "        let acts = run(&[down(0.0, 0.0), down(4.0, 0.05), down(30.0, 0.1), down(200.0, 0.9), UP]);\n"
        "        assert_eq!(acts, [Action::Nothing, Action::Nothing, Action::Scroll, Action::Scroll, Action::Fling]);\n"
        "    }",
        "    fn a_drag_places_the_cursor_and_selects() {\n"
        "        let acts = run(&[down(0.0, 0.0), down(4.0, 0.05), down(30.0, 0.1), down(200.0, 0.9), UP]);\n"
        "        assert_eq!(acts, [Action::Nothing, Action::Nothing, Action::PlaceCursor, Action::ExtendSelection, Action::Nothing]);\n"
        "    }",
    ):
        fixed.append("crates/coiman-ide/src/ui/touch.rs (drag test follows the new gesture)")

    # Upstream now uses the egui fork's newer `LayoutJob.left_to_right` (every row flush
    # left). The builder's pinned fork rev expresses that with halign_min_is_start = false
    # on the default left alignment. Tablet only: the mobile variant builds against the
    # crates.io egui stack, which has no halign_min_is_start field.
    for rel, old, new in (
        (
            "crates/coiman-ide/src/ui/theme.rs",
            "        job.left_to_right = true;\n",
            "        job.halign_min_is_start = false;\n",
        ),
        (
            "crates/coiman-ide/src/ui/editor_view.rs",
            "    let mut job = LayoutJob { left_to_right: true, ..Default::default() };",
            "    let mut job = LayoutJob { halign_min_is_start: false, ..Default::default() };",
        ),
        (
            "crates/coiman-ide/src/ui/search_panel.rs",
            "    let mut job = LayoutJob { left_to_right: true, ..Default::default() };",
            "    let mut job = LayoutJob { halign_min_is_start: false, ..Default::default() };",
        ),
    ):
        if app == "coiman-tablet" and fix(rel, old, new):
            fixed.append(f"{rel} (LayoutJob.left_to_right -> halign_min_is_start for the pinned egui fork)")

    # Tablet only: upstream 0.11's phone_keys/app_window code targets the crates.io egui
    # IMEOutput (Copy, fewer fields). The builder's pinned egui fork rev has a richer
    # IMEOutput (owner/context_generation/reset_request/change_cause/surrounding_text, not
    # Copy), so adapt: drop Copy from the Typing snapshot, clone on the way through
    # ctx.output, and build the terminal IME descriptor via the fork's IMEOutput::new.
    if app == "coiman-tablet":
        if fix(
            "crates/coiman-ide/src/app/shell/phone_keys.rs",
            "#[derive(Clone, Copy)]\nstruct Typing {",
            "#[derive(Clone)]\nstruct Typing {",
        ):
            fixed.append("crates/coiman-ide/src/app/shell/phone_keys.rs (Typing is Clone, not Copy, on the fork IMEOutput)")
        if fix(
            "crates/coiman-ide/src/app/shell/phone_keys.rs",
            "        let mut typing = match (ctx.output(|o| o.ime), typing) {",
            "        let mut typing = match (ctx.output(|o| o.ime.clone()), typing) {",
        ):
            fixed.append("crates/coiman-ide/src/app/shell/phone_keys.rs (clone IMEOutput out of ctx.output)")
        if fix(
            "crates/coiman-ide/src/app/shell/phone_keys.rs",
            "        ctx.output_mut(|o| o.ime = Some(typing.asked));",
            "        ctx.output_mut(|o| o.ime = Some(typing.asked.clone()));",
        ):
            fixed.append("crates/coiman-ide/src/app/shell/phone_keys.rs (clone asked back into ctx.output)")
        if fix(
            "crates/coiman-ide/src/app/views/app_window.rs",
            "                o.ime = Some(egui::output::IMEOutput {\n"
            "                    purpose: egui::IMEPurpose::Terminal,\n"
            "                    rect: room,\n"
            "                    cursor_rect: egui::Rect::from_min_size(room.center(), egui::vec2(1.0, 16.0)),\n"
            "                    should_interrupt_composition: false,\n"
            "                });",
            "                o.ime = Some(egui::output::IMEOutput::new(\n"
            "                    response.id,\n"
            "                    1,\n"
            "                    egui::IMEPurpose::Terminal,\n"
            "                    room,\n"
            "                    egui::Rect::from_min_size(room.center(), egui::vec2(1.0, 16.0)),\n"
            "                ));",
        ):
            fixed.append("crates/coiman-ide/src/app/views/app_window.rs (IMEOutput::new for the fork IMEOutput fields)")

elif app == "materialcraft":
    # Android's generated shell builds MaterialCraftApp::headless() with the shared headless
    # craft runtime (no desktop window services); expose the window-device attach step from
    # ::new so the launcher can attach the 3D/2D views and blur executor. Without it the 3D
    # viewport never initializes on Vulkan and stays on the CPU ray tracer.
    # Only newer upstream sources (main / after v0.5.0) have a GPU viewport to attach.
    # v0.5.0 is CPU-only and has no `view3d.attach_gpu`, `display_loss` or blur factory;
    # inserting the method there breaks the build.
    app_rs = "crates/ui-egui/src/material_craft_app.rs"
    app_text = read(app_rs)
    if (
        "app.view3d.attach_gpu(display)" in app_text
        and "materialcraft_render::presentation_executor" in app_text
        and ".install_blur_factory(" in app_text
        and fix(
            app_rs,
            "impl MaterialCraftApp {\n"
            "    /// Installs the framework runtime on `ctx`: the app's root environment, fonts and window frame. Returns the",
            "impl MaterialCraftApp {\n"
            "    /// Attach the window's wgpu device to the 3D/2D views and the filter executor (the GPU step of [`Self::new`]).\n"
            "    pub fn attach_window_gpu(&mut self, display: &eframe::egui_wgpu::RenderState, ctx: &egui::Context) {\n"
            "        #[cfg(not(target_arch = \"wasm32\"))]\n"
            "        {\n"
            "            let health = self.view3d.attach_gpu(display);\n"
            "            self.display_loss.watch(display, ctx, health.clone());\n"
            "            if let Some(health) = health {\n"
            "                self.view2d.attach_gpu(display, health.clone());\n"
            "                let (device, queue, info) = (display.device.clone(), display.queue.clone(), display.adapter.get_info());\n"
            "                self.session.install_blur_factory(move || materialcraft_render::presentation_executor(device.clone(), queue.clone(), info.clone(), health.clone()));\n"
            "            }\n"
            "        }\n"
            "        #[cfg(target_arch = \"wasm32\")]\n"
            "        let _ = (display, ctx);\n"
            "    }\n\n"
            "    /// Installs the framework runtime on `ctx`: the app's root environment, fonts and window frame. Returns the",
        )
    ):
        fixed.append("crates/ui-egui/src/material_craft_app.rs (attach_window_gpu for launcher)")
    # Idle cook loop: the retained-thumbnail rebuild below re-dirties the session whenever a
    # pinned/visible port's cooked output is still flagged as a thumbnail. On the Android GL
    # path those outputs never graduate to full pictures, so the cook worker re-ran forever at
    # idle (~670% CPU on device). Ordinary edits still dirty and cook normally; only this
    # self-retrigger is disabled on Android.
    if fix(
        "crates/ui-egui/src/cook.rs",
        "    if !app.session.dirty\n"
        "        && !app.cooker.suspended\n"
        "        && !app.cooker.stopped_by_user\n"
        "        && app.cooker.cancelled_preview_epoch != Some(app.session.cook_epoch)\n"
        "        && app.session.cooked.preview_source.is_some()",
        "    if !app.session.dirty\n"
        "        && !cfg!(target_os = \"android\")\n"
        "        && !app.cooker.suspended\n"
        "        && !app.cooker.stopped_by_user\n"
        "        && app.cooker.cancelled_preview_epoch != Some(app.session.cook_epoch)\n"
        "        && app.session.cooked.preview_source.is_some()",
    ):
        fixed.append("crates/ui-egui/src/cook.rs (no idle thumbnail-rebuild cook loop on Android)")

    # Android performance: MaterialCraft's cook cache (up to 2 GB), decoded images, background
    # viewport image, blur queue and parallel branch/loader pools are sized for a desktop GPU /
    # many-core workstation. Cap them on Android without changing desktop defaults.
    if fix(
        "crates/eval/src/cache.rs",
        "    pub const DEFAULT_MIB: u32 = 256;\n",
        "    #[cfg(target_os = \"android\")]\n    pub const DEFAULT_MIB: u32 = 96;\n    #[cfg(not(target_os = \"android\"))]\n    pub const DEFAULT_MIB: u32 = 256;\n",
    ):
        fixed.append("crates/eval/src/cache.rs (Android cook cache default)")
    if fix(
        "crates/engine/src/cook_resources.rs",
        "    pub const MAX_CACHE_MIB: u32 = 2048;\n",
        "    #[cfg(target_os = \"android\")]\n    pub const MAX_CACHE_MIB: u32 = 512;\n    #[cfg(not(target_os = \"android\"))]\n    pub const MAX_CACHE_MIB: u32 = 2048;\n",
    ):
        fixed.append("crates/engine/src/cook_resources.rs (Android cook cache max)")
    if fix(
        "crates/engine/src/decoded_images.rs",
        "const DEFAULT_LIMIT_BYTES: usize = 128 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst DEFAULT_LIMIT_BYTES: usize = 48 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst DEFAULT_LIMIT_BYTES: usize = 128 << 20;\n",
    ):
        fixed.append("crates/engine/src/decoded_images.rs (Android decoded image cache cap)")
    if fix(
        "crates/ui-egui/src/view2d/viewport.rs",
        "#[cfg(not(target_arch = \"wasm32\"))]\n"
        "const MAX_BACKGROUND_BYTES: u64 = 256 << 20;\n",
        "#[cfg(all(not(target_arch = \"wasm32\"), target_os = \"android\"))]\n"
        "const MAX_BACKGROUND_BYTES: u64 = 96 << 20;\n"
        "#[cfg(all(not(target_arch = \"wasm32\"), not(target_os = \"android\")))]\n"
        "const MAX_BACKGROUND_BYTES: u64 = 256 << 20;\n",
    ):
        fixed.append("crates/ui-egui/src/view2d/viewport.rs (Android background image cap)")
    if fix(
        "crates/render/src/compute/blur_device.rs",
        "        const QUEUE_BUDGET: u64 = 256 << 20;\n",
        "        const QUEUE_BUDGET: u64 = if cfg!(target_os = \"android\") { 96 << 20 } else { 256 << 20 };\n",
    ):
        fixed.append("crates/render/src/compute/blur_device.rs (Android blur queue budget cap)")
    if fix(
        "crates/engine/src/node_library.rs",
        "            let workers = std::thread::available_parallelism().map_or(1, usize::from).min(unique.len()).min(MAX_PARSERS);\n",
        "            let max_parsers = if cfg!(target_os = \"android\") { 4 } else { MAX_PARSERS };\n"
        "            let workers = std::thread::available_parallelism().map_or(1, usize::from).min(unique.len()).min(max_parsers);\n",
    ):
        fixed.append("crates/engine/src/node_library.rs (Android node parser pool cap)")
    if fix(
        "crates/eval/src/branch_schedule.rs",
        "    let available = std::thread::available_parallelism().map_or(1, |n| n.get());\n",
        "    let available = std::thread::available_parallelism().map_or(1, |n| n.get()).min(if cfg!(target_os = \"android\") { 4 } else { usize::MAX });\n",
    ):
        fixed.append("crates/eval/src/branch_schedule.rs (Android branch schedule worker cap)")

elif app == "texturecraft":
    # TAA accumulation does not converge on the Android GL driver (and CPU compositing keeps
    # the display pending), so the viewport repaints continuously at idle (~240% CPU even
    # polled at 16ms = a full 60fps render loop). Poll accumulation/composite progress at
    # 250ms on Android (it still converges and bakes update at that cadence); active painting
    # strokes keep the tighter 16ms poll.
    if fix(
        "crates/ui-egui/src/viewport.rs",
        "    if app.session.stroke_active() || accumulating {\n"
        "        ui.ctx().request_repaint();\n"
        "    }",
        "    if app.session.stroke_active() {\n"
        "        #[cfg(target_os = \"android\")]\n"
        "        ui.ctx().request_repaint_after(std::time::Duration::from_millis(16));\n"
        "        #[cfg(not(target_os = \"android\"))]\n"
        "        ui.ctx().request_repaint();\n"
        "    } else if accumulating {\n"
        "        #[cfg(target_os = \"android\")]\n"
        "        ui.ctx().request_repaint_after(std::time::Duration::from_millis(250));\n"
        "        #[cfg(not(target_os = \"android\"))]\n"
        "        ui.ctx().request_repaint();\n"
        "    }",
    ):
        fixed.append("crates/ui-egui/src/viewport.rs (throttle accumulation repaint on Android)")
    if fix(
        "crates/ui-egui/src/viewport.rs",
        "        if scene.compositor_changed || display_pending || composite_pending || bake_busy {\n"
        "            ui.ctx().request_repaint();\n"
        "        }",
        "        if scene.compositor_changed || display_pending || composite_pending || bake_busy {\n"
        "            #[cfg(target_os = \"android\")]\n"
        "            ui.ctx().request_repaint_after(std::time::Duration::from_millis(250));\n"
        "            #[cfg(not(target_os = \"android\"))]\n"
        "            ui.ctx().request_repaint();\n"
        "        }",
    ):
        fixed.append("crates/ui-egui/src/viewport.rs (throttle pending-composite repaint on Android)")
    # The material warmup never completes on the Android GL driver (GPU cache stays empty),
    # so its 16ms-minimum poll otherwise repaints a full frame (incl. CPU compositing) forever.
    if fix(
        "crates/ui-egui/src/viewport.rs",
        "        if gpu.seam_padding_pending() {\n"
        "            ui.ctx().request_repaint_after(SEAM_PADDING_POLL);\n"
        "        }\n"
        "        #[cfg(not(target_arch = \"wasm32\"))]\n"
        "        let cache_poll = gpu.material_cache_poll_after();\n"
        "        #[cfg(not(target_arch = \"wasm32\"))]\n"
        "        if let Some(delay) = cache_poll {\n"
        "            ui.ctx().request_repaint_after(delay);\n"
        "        }",
        "        if gpu.seam_padding_pending() {\n"
        "            #[cfg(target_os = \"android\")]\n"
        "            ui.ctx().request_repaint_after(SEAM_PADDING_POLL.max(std::time::Duration::from_millis(250)));\n"
        "            #[cfg(not(target_os = \"android\"))]\n"
        "            ui.ctx().request_repaint_after(SEAM_PADDING_POLL);\n"
        "        }\n"
        "        #[cfg(not(target_arch = \"wasm32\"))]\n"
        "        let cache_poll = gpu.material_cache_poll_after();\n"
        "        #[cfg(not(target_arch = \"wasm32\"))]\n"
        "        if let Some(delay) = cache_poll {\n"
        "            #[cfg(target_os = \"android\")]\n"
        "            ui.ctx().request_repaint_after(delay.max(std::time::Duration::from_millis(250)));\n"
        "            #[cfg(not(target_os = \"android\"))]\n"
        "            ui.ctx().request_repaint_after(delay);\n"
        "        }",
    ):
        fixed.append("crates/ui-egui/src/viewport.rs (clamp warmup/seam polls to 250ms on Android)")

    # Android performance: bound Auto GPU cache budgets, pipeline compile and project save/load
    # workers, and tile composite work so mobile unified-memory GPUs are not over-committed.
    if fix(
        "crates/render/src/gpu_memory/gpu_memory_budget.rs",
        "    pub fn bytes(self) -> u64 {\n"
        "        self.chosen_bytes.unwrap_or(u64::MAX)\n"
        "    }\n",
        "    pub fn bytes(self) -> u64 {\n"
        "        self.chosen_bytes.unwrap_or(if cfg!(target_os = \"android\") { 256 << 20 } else { u64::MAX })\n"
        "    }\n",
    ):
        fixed.append("crates/render/src/gpu_memory/gpu_memory_budget.rs (Android Auto GPU cache cap)")
    if fix(
        "crates/render/src/compile_queue.rs",
        "        let cores = std::thread::available_parallelism().map_or(1, std::num::NonZeroUsize::get);\n"
        "        Self::with_background_workers((cores / 2).max(1))\n",
        "        let cores = std::thread::available_parallelism().map_or(1, std::num::NonZeroUsize::get);\n"
        "        let workers = (cores / 2).max(1).min(if cfg!(target_os = \"android\") { 4 } else { usize::MAX });\n"
        "        Self::with_background_workers(workers)\n",
    ):
        fixed.append("crates/render/src/compile_queue.rs (Android background compile worker cap)")
    if fix(
        "crates/formats/src/project_file/load_threads.rs",
        "        cores.saturating_sub(super::reserved_cores()).max(1).min(entries)\n",
        "        cores.saturating_sub(super::reserved_cores()).max(1).min(entries).min(if cfg!(target_os = \"android\") { 4 } else { usize::MAX })\n",
    ):
        fixed.append("crates/formats/src/project_file/load_threads.rs (Android project load worker cap)")
    if fix(
        "crates/formats/src/project_file/entries.rs",
        "    let cores = std::thread::available_parallelism().map_or(1, usize::from);\n"
        "    (cores, limits::available_ram())\n",
        "    let cores = std::thread::available_parallelism().map_or(1, usize::from).min(if cfg!(target_os = \"android\") { 4 } else { usize::MAX });\n"
        "    (cores, limits::available_ram())\n",
    ):
        fixed.append("crates/formats/src/project_file/entries.rs (Android save worker core cap)")
    if fix(
        "crates/automation/src/desktop_prefs.rs",
        "        let available_threads = std::thread::available_parallelism().map_or(1, std::num::NonZeroUsize::get);\n",
        "        let available_threads = std::thread::available_parallelism().map_or(1, std::num::NonZeroUsize::get).min(if cfg!(target_os = \"android\") { 4 } else { usize::MAX });\n",
    ):
        fixed.append("crates/automation/src/desktop_prefs.rs (Android worker-pool setting cap)")
    if fix(
        "crates/render/src/gpu_composite.rs",
        "const MAX_TILE_WORK_PER_BAND: u64 = 64 << 20;\n"
        "const MAX_TILE_WORK_PER_SUBMISSION: u64 = 256 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_TILE_WORK_PER_BAND: u64 = 32 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_TILE_WORK_PER_BAND: u64 = 64 << 20;\n"
        "#[cfg(target_os = \"android\")]\nconst MAX_TILE_WORK_PER_SUBMISSION: u64 = 96 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_TILE_WORK_PER_SUBMISSION: u64 = 256 << 20;\n",
    ):
        fixed.append("crates/render/src/gpu_composite.rs (Android tile composite work cap)")

elif app == "subcraft":
    # Android phones (<600 dpi) get the tighter 75% default UI size instead of the desktop 85%.
    # Existing saves at the old default (95) migrate through upstream's own apply_ui_size path.
    if fix(
        "crates/ui/src/recovery.rs",
        "pub const DEFAULT_UI_SIZE: u32 = 85;",
        "#[cfg(target_os = \"android\")]\npub const DEFAULT_UI_SIZE: u32 = 75;\n#[cfg(not(target_os = \"android\"))]\npub const DEFAULT_UI_SIZE: u32 = 85;",
    ):
        fixed.append("crates/ui/src/recovery.rs (Android default UI size 75%)")

elif app == "transit":
    if fix(
        "crates/rt/Cargo.toml",
        "[target.'cfg(any(target_os = \"linux\", target_os = \"macos\"))'.dependencies]",
        "[target.'cfg(any(target_os = \"linux\", target_os = \"macos\", target_os = \"android\"))'.dependencies]",
    ):
        fixed.append("crates/rt/Cargo.toml (add Android to libc dependency target)")
    if fix(
        "crates/vst3-host/src/ffi/note_out.rs",
        "out.values = OutValues::Controller { number: c.controlNumber, value: c.value };",
        "out.values = OutValues::Controller { number: c.controlNumber, value: c.value as i8 };",
    ):
        fixed.append("crates/vst3-host/src/ffi/note_out.rs (cast c_char c.value to i8 on ARM64)")

elif app == "anicraft":
    # Memory caps for Android: the desktop-sized render cache (768MB) + history budget
    # (512MB) + tile textures pushed the process over the device limit within seconds of
    # launch (the render workers churn tile re-renders at startup on this SoC while the
    # accounted budgets keep admitting more). Cap them like the web build's budgets.
    if fix(
        "src/platform.rs",
        "pub fn stage_cache_bytes(os: Os) -> usize {\n    match os {",
        "pub fn stage_cache_bytes(os: Os) -> usize {\n    // Android port: cap the render cache like the web build (see patch note).\n    if cfg!(target_os = \"android\") { return 256 * 1024 * 1024; }\n    match os {",
    ):
        fixed.append("src/platform.rs (Android render-cache cap)")
    if fix(
        "crates/engine/src/history.rs",
        "pub const DEFAULT_BUDGET_BYTES: usize = 512 * 1024 * 1024;",
        "pub const DEFAULT_BUDGET_BYTES: usize = 128 * 1024 * 1024;",
    ):
        fixed.append("crates/engine/src/history.rs (Android history budget cap)")
    if fix(
        "src/stage.rs",
        "const LOOKAHEAD: u32 = 12;",
        "const LOOKAHEAD: u32 = 0;",
    ):
        fixed.append("src/stage.rs (disable playback lookahead prefetch on Android)")
    if fix(
        "src/stage.rs",
        "const MAX_TILE_TEXTURES: usize = 192;",
        "const MAX_TILE_TEXTURES: usize = 96;",
    ):
        fixed.append("src/stage.rs (Android tile texture cap)")
    # Startup heap growth on Android (traced with temporary logging, since removed):
    # at launch the effective zoom (stage zoom x pixels_per_point) can make tiles_for
    # ask for thousands of visible tiles. Every uploaded tile then stays in the stage's
    # texture list because its key is in the current keep set, so the LRU eviction never
    # finds a victim and textures accumulate without bound (OOM before the first frame).
    # Bound the work and the list: visible jobs centre-first (tiles_for sorts by distance
    # to the view centre), a short prefetch ring, and a hard cap on the texture list.
    if fix(
        "src/stage.rs",
        "        let mut jobs: Vec<(TileSpec, FrameJob)> = visible.into_iter().map(|t| { let j = tile_job(&t); (t, j) }).collect();",
        "        let mut jobs: Vec<(TileSpec, FrameJob)> = visible.into_iter().map(|t| { let j = tile_job(&t); (t, j) }).collect();\n        jobs.truncate(192); // Android: centre-first visible tiles only (see patch note)",
    ):
        fixed.append("src/stage.rs (Android visible tile job cap)")
    if fix(
        "src/stage.rs",
        "            svc.prefetch(ahead);",
        "            ahead.truncate(64);\n            svc.prefetch(ahead);",
    ):
        fixed.append("src/stage.rs (Android prefetch cap)")
    if fix(
        "src/stage.rs",
        "        // Evict least recently used tiles that are not on screen.\n        while self.tiles.len() > MAX_TILE_TEXTURES {\n            let victim = self.tiles.iter().enumerate().filter(|(_, t)| !keep.contains(&t.key)).min_by_key(|(_, t)| t.used).map(|(i, _)| i);\n            match victim {\n                Some(i) => {\n                    self.tiles.swap_remove(i);\n                }\n                None => break,\n            }\n        }",
        "        // Evict least recently used tiles that are not on screen.\n        while self.tiles.len() > MAX_TILE_TEXTURES {\n            let victim = self.tiles.iter().enumerate().filter(|(_, t)| !keep.contains(&t.key)).min_by_key(|(_, t)| t.used).map(|(i, _)| i);\n            match victim {\n                Some(i) => {\n                    self.tiles.swap_remove(i);\n                }\n                None => break,\n            }\n        }\n        // Hard cap (Android): if every kept tile is on screen the list must still not grow\n        // without bound; evict least recently used overall.\n        while self.tiles.len() > MAX_TILE_TEXTURES {\n            let victim = self.tiles.iter().enumerate().min_by_key(|(_, t)| t.used).map(|(i, _)| i);\n            match victim {\n                Some(i) => {\n                    self.tiles.swap_remove(i);\n                }\n                None => break,\n            }\n        }",
    ):
        fixed.append("src/stage.rs (Android tile list hard cap)")

    # Android performance: bound the render-service frame/GPU caches, reference-video cache,
    # imported-GPU bitmap cache and audio level analysis budget; these otherwise reserve hundreds
    # of MB each on a phone.
    if fix(
        "crates/engine/src/render_service.rs",
        "pub const DEFAULT_CACHE_BYTES: usize = 768 * 1024 * 1024;\n",
        "#[cfg(target_os = \"android\")]\npub const DEFAULT_CACHE_BYTES: usize = 192 * 1024 * 1024;\n#[cfg(not(target_os = \"android\"))]\npub const DEFAULT_CACHE_BYTES: usize = 768 * 1024 * 1024;\n",
    ):
        fixed.append("crates/engine/src/render_service.rs (Android render frame cache cap)")
    if fix(
        "crates/engine/src/render_service.rs",
        "pub const DEFAULT_NATIVE_CACHE_BYTES: usize = 384 * 1024 * 1024;\n",
        "#[cfg(target_os = \"android\")]\npub const DEFAULT_NATIVE_CACHE_BYTES: usize = 128 * 1024 * 1024;\n#[cfg(not(target_os = \"android\"))]\npub const DEFAULT_NATIVE_CACHE_BYTES: usize = 384 * 1024 * 1024;\n",
    ):
        fixed.append("crates/engine/src/render_service.rs (Android GPU raster cache cap)")
    if fix(
        "crates/engine/src/render_service.rs",
        "pub fn lookahead_batch() -> usize {\n"
        "    rayon::current_num_threads().clamp(1, BATCH)\n"
        "}\n",
        "pub fn lookahead_batch() -> usize {\n"
        "    rayon::current_num_threads().clamp(1, if cfg!(target_os = \"android\") { 4 } else { BATCH })\n"
        "}\n",
    ):
        fixed.append("crates/engine/src/render_service.rs (Android lookahead batch cap)")
    if fix(
        "crates/engine/src/video.rs",
        "pub const EMBED_BUDGET: u64 = 1 << 30;\n",
        "#[cfg(target_os = \"android\")]\npub const EMBED_BUDGET: u64 = 256 << 20;\n#[cfg(not(target_os = \"android\"))]\npub const EMBED_BUDGET: u64 = 1 << 30;\n",
    ):
        fixed.append("crates/engine/src/video.rs (Android video embed budget cap)")
    if fix(
        "crates/engine/src/video.rs",
        "pub const DEFAULT_CACHE_BYTES: u64 = 256 * 1024 * 1024;\n",
        "#[cfg(target_os = \"android\")]\npub const DEFAULT_CACHE_BYTES: u64 = 96 * 1024 * 1024;\n#[cfg(not(target_os = \"android\"))]\npub const DEFAULT_CACHE_BYTES: u64 = 256 * 1024 * 1024;\n",
    ):
        fixed.append("crates/engine/src/video.rs (Android reference video cache cap)")
    if fix(
        "crates/gpu/src/images.rs",
        "pub const IMAGE_BUDGET: u64 = 256 << 20;\n",
        "#[cfg(target_os = \"android\")]\npub const IMAGE_BUDGET: u64 = 96 << 20;\n#[cfg(not(target_os = \"android\"))]\npub const IMAGE_BUDGET: u64 = 256 << 20;\n",
    ):
        fixed.append("crates/gpu/src/images.rs (Android GPU bitmap cache cap)")
    if fix(
        "crates/audio/src/analysis.rs",
        "const LEVEL_BUDGET: usize = 96 * 1024 * 1024;\n",
        "#[cfg(target_os = \"android\")]\nconst LEVEL_BUDGET: usize = 48 * 1024 * 1024;\n#[cfg(not(target_os = \"android\"))]\nconst LEVEL_BUDGET: usize = 96 * 1024 * 1024;\n",
    ):
        fixed.append("crates/audio/src/analysis.rs (Android audio level budget cap)")
    # Removed: the test_movie.rs IMEOutput struct-literal rewrite. Upstream
    # now builds the descriptor through the fork's own IMEOutput::new(...)
    # (AniCraft pins the storytold/egui fork rev in [patch.crates-io]), so the
    # struct-literal anchor is gone and the fork constructor already carries
    # the extra fields.

elif app == "prowave":
    if fix(
        "crates/prowave-app/src/main.rs",
        "    /// View > Show Colors: the colours window (Tinge).\n"
        "    pub show_colors: bool,\n"
        "    /// The track whose Deepwater window is open.\n"
        "    pub show_deepwater: Option<usize>,\n",
        "    /// View > Show Colors: the colours window (Tinge).\n"
        "    pub show_colors: bool,\n"
        "    // Repaired duplicate show_deepwater field left upstream\n",
    ):
        fixed.append("crates/prowave-app/src/main.rs (drop duplicate show_deepwater field)")
    if fix(
        "crates/prowave-app/src/main.rs",
        "            show_colors: false,\n"
        "\n"
        "            show_deepwater: None,\n",
        "            show_colors: false,\n"
        "            // Repaired duplicate show_deepwater init left upstream\n",
    ):
        fixed.append("crates/prowave-app/src/main.rs (drop duplicate show_deepwater init)")
    if fix(
        "crates/prowave-app/src/main.rs",
        '        "tideswing" | "riptide" => {\n'
        '            let kind = if kind == "riptide" {\n'
        '                FxKind::FreqShift\n'
        '            } else {\n'
        '                FxKind::AutoPan\n'
        '        "tideswing" | "riptide" | "breakwater" | "whitecap" => {\n',
        '        // Repaired duplicated arm header left open upstream\n'
        '        "tideswing" | "riptide" | "breakwater" | "whitecap" => {\n',
    ):
        fixed.append("crates/prowave-app/src/main.rs (drop duplicate half-merged tideswing match arm)")
    if fix(
        "crates/prowave-app/src/menus.rs",
        "/// Logic's default key commands for the entries this app implements.\n"
        "\n"
        "pub(crate) fn shortcut(label: &str) -> Option<KeyboardShortcut> {\n"
        "\n"
        "pub(crate) fn shortcut_of(label: &str) -> Option<KeyboardShortcut> {\n",
        "// Repaired orphaned duplicate shortcut header left open upstream\n"
        "pub(crate) fn shortcut_of(label: &str) -> Option<KeyboardShortcut> {\n",
    ):
        fixed.append("crates/prowave-app/src/menus.rs (drop duplicate half-merged shortcut header)")
    if fix(
        "crates/prowave-app/src/menus.rs",
        "/// Logic's default key commands for the entries this app implements (the older ones; `helm.rs`\n"
        "/// has the others).\n"
        "fn shortcut(label: &str) -> Option<KeyboardShortcut> {\n",
        "/// Logic's default key commands for the entries this app implements (the older ones; `helm.rs`\n"
        "/// has the others).\n"
        "pub(crate) fn shortcut(label: &str) -> Option<KeyboardShortcut> {\n",
    ):
        fixed.append("crates/prowave-app/src/menus.rs (make shortcut pub(crate))")
    if fix(
        "crates/prowave-app/src/menus.rs",
        '        "Split at Playhead" => {\n'
        '            crate::region_edit::can_split(p, &s.tracks) || crate::waterline::can_split(p, &s.tracks)\n'
        '        "Split at Playhead" => crate::region_edit::can_split(p, &s.tracks),\n',
        '        "Split at Playhead" => {\n'
        '            crate::region_edit::can_split(p, &s.tracks) || crate::waterline::can_split(p, &s.tracks)\n'
        '        }\n',
    ):
        fixed.append("crates/prowave-app/src/menus.rs (close Split at Playhead arm)")
    if fix(
        "crates/prowave-app/src/tracks_area.rs",
        "    ] {\n"
        "        g.line_segment([at + a, at + b], stroke(c));\n"
        "    }\n"
        "fn draw_solo_tool(g: &Painter, at: Pos2, c: Color32) {\n",
        "    ] {\n"
        "        g.line_segment([at + a, at + b], stroke(c));\n"
        "    }\n"
        "}\n"
        "\n"
        "fn draw_solo_tool(g: &Painter, at: Pos2, c: Color32) {\n",
    ):
        fixed.append("crates/prowave-app/src/tracks_area.rs (close draw_marquee_tool)")
    if fix(
        "crates/prowave-app/src/tracks_area.rs",
        "        if i == 0 && v.tool == TrackTool::Marquee {\n"
        "            draw_marquee_tool(g, icon_at, TEXT);\n"
        "        if i == 0 && v.tool == TrackTool::Solo {\n",
        "        if i == 0 && v.tool == TrackTool::Marquee {\n"
        "            draw_marquee_tool(g, icon_at, TEXT);\n"
        "        } else if i == 0 && v.tool == TrackTool::Solo {\n",
    ):
        fixed.append("crates/prowave-app/src/tracks_area.rs (close Marquee tool icon branch)")
    if fix(
        "crates/prowave-app/src/tracks_area.rs",
        "            // The Marquee tool works on time, not on regions: they are not clicked or dragged.\n"
        "            if v.tool == TrackTool::Marquee {\n"
        "\n"
        "            // Eddy: the loop's repeats, and the handle that drags them out of the region's right\n",
        "            // The Marquee tool works on time, not on regions: they are not clicked or dragged.\n"
        "            if v.tool == TrackTool::Marquee {\n"
        "                continue;\n"
        "            }\n"
        "\n"
        "            // Eddy: the loop's repeats, and the handle that drags them out of the region's right\n",
    ):
        fixed.append("crates/prowave-app/src/tracks_area.rs (close Marquee region skip)")

elif app == "soundcraft":
    # Android performance: cap streamed-audio cache defaults, waveform detail cache, file-scan
    # windows and automation screenshot buffers (desktop defaults keep up to 1 GiB of stream
    # cache per process and 256 MB file scans).
    if fix(
        "crates/mix/src/stream.rs",
        "pub const STREAM_CACHE_BLOCKS: usize = 32;\n",
        "#[cfg(target_os = \"android\")]\npub const STREAM_CACHE_BLOCKS: usize = 16;\n#[cfg(not(target_os = \"android\"))]\npub const STREAM_CACHE_BLOCKS: usize = 32;\n",
    ):
        fixed.append("crates/mix/src/stream.rs (Android stream cache blocks cap)")
    if fix(
        "crates/mix/src/stream.rs",
        "const STREAM_CACHE_DEFAULT: u64 = 1 << 30;\n",
        "#[cfg(target_os = \"android\")]\nconst STREAM_CACHE_DEFAULT: u64 = 192 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst STREAM_CACHE_DEFAULT: u64 = 1 << 30;\n",
    ):
        fixed.append("crates/mix/src/stream.rs (Android stream cache default cap)")
    if fix(
        "crates/ui-egui/src/panels/workspace.rs",
        "const WHOLE: u64 = 256 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst WHOLE: u64 = 96 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst WHOLE: u64 = 256 << 20;\n",
    ):
        fixed.append("crates/ui-egui/src/panels/workspace.rs (Android whole-file scan cap)")
    if fix(
        "crates/ui-egui/src/waveform/detail.rs",
        "const LIMIT: usize = 128 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst LIMIT: usize = 48 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst LIMIT: usize = 128 << 20;\n",
    ):
        fixed.append("crates/ui-egui/src/waveform/detail.rs (Android waveform detail cache cap)")
    if fix(
        "crates/engine/src/io/overviews.rs",
        "const MAX_WAITING: usize = 64 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_WAITING: usize = 24 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_WAITING: usize = 64 << 20;\n",
    ):
        fixed.append("crates/engine/src/io/overviews.rs (Android overview waiting cap)")
    if fix(
        "crates/engine/src/selection_repeat.rs",
        "const MAX_BYTES: usize = 128 * 1024 * 1024;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_BYTES: usize = 48 * 1024 * 1024;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_BYTES: usize = 128 * 1024 * 1024;\n",
    ):
        fixed.append("crates/engine/src/selection_repeat.rs (Android selection repeat cap)")
    if fix(
        "crates/ui-egui/src/control.rs",
        "const MAX_SHOT_BYTES: usize = 64 << 20;\n"
        "const MAX_SHOT_TOTAL_BYTES: usize = 192 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst MAX_SHOT_BYTES: usize = 24 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_SHOT_BYTES: usize = 64 << 20;\n"
        "#[cfg(target_os = \"android\")]\nconst MAX_SHOT_TOTAL_BYTES: usize = 64 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst MAX_SHOT_TOTAL_BYTES: usize = 192 << 20;\n",
    ):
        fixed.append("crates/ui-egui/src/control.rs (Android screenshot buffer cap)")

elif app == "designcraft":
    # Edit › Preferences › General: off-by-default toggle for the Android virtual trackpad.
    if fix(
        "crates/ui-egui/src/dialogs/preferences.rs",
        '    group(ui, &tr("Page Numbering"), |ui| check(ui, d, "absolutePageNumbers", &tr("Absolute Numbering (instead of Section Numbering)")));\n',
        '    group(ui, &tr("Page Numbering"), |ui| check(ui, d, "absolutePageNumbers", &tr("Absolute Numbering (instead of Section Numbering)")));\n'
        '    #[cfg(target_os = "android")]\n'
        '    group(ui, "Android", |ui| {\n'
        + virtual_trackpad_toggle_rs("        ")
        + "\n"
        "    });\n",
    ):
        fixed.append("crates/ui-egui/src/dialogs/preferences.rs (Android virtual trackpad toggle)")

    # Android performance: cap decoded image/page caches and vello_cpu worker threads, which
    # otherwise keep 768 MB of decoded images, 512 MB of introspected assets and 7 raster threads
    # for an 8-core phone.
    if fix(
        "crates/render/src/images.rs",
        "const BUDGET: usize = 768 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst BUDGET: usize = 192 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst BUDGET: usize = 768 << 20;\n",
    ):
        fixed.append("crates/render/src/images.rs (Android decoded image cache cap)")
    if fix(
        "crates/render/src/images.rs",
        "        std::thread::available_parallelism().map_or(2, std::num::NonZero::get).clamp(2, 8)\n",
        "        std::thread::available_parallelism().map_or(2, std::num::NonZero::get).clamp(2, if cfg!(target_os = \"android\") { 4 } else { 8 })\n",
    ):
        fixed.append("crates/render/src/images.rs (Android warm decode thread cap)")
    if fix(
        "crates/render/src/types.rs",
        "        std::thread::available_parallelism().map(|n| (n.get().saturating_sub(1)).clamp(0, 8) as u16).unwrap_or(0)\n",
        "        std::thread::available_parallelism().map(|n| (n.get().saturating_sub(1)).clamp(0, if cfg!(target_os = \"android\") { 4 } else { 8 }) as u16).unwrap_or(0)\n",
    ):
        fixed.append("crates/render/src/types.rs (Android raster thread cap)")
    if fix(
        "crates/render/src/color.rs",
        "pub(crate) const PLATE_CACHE_BYTES: usize = 192 << 20;\n",
        "#[cfg(target_os = \"android\")]\npub(crate) const PLATE_CACHE_BYTES: usize = 96 << 20;\n#[cfg(not(target_os = \"android\"))]\npub(crate) const PLATE_CACHE_BYTES: usize = 192 << 20;\n",
    ):
        fixed.append("crates/render/src/color.rs (Android separation plate cache cap)")
    if fix(
        "crates/render/src/pdf_layers.rs",
        "const KEEP_BYTES: u64 = 256 << 20;\n",
        "#[cfg(target_os = \"android\")]\nconst KEEP_BYTES: u64 = 96 << 20;\n#[cfg(not(target_os = \"android\"))]\nconst KEEP_BYTES: u64 = 256 << 20;\n",
    ):
        fixed.append("crates/render/src/pdf_layers.rs (Android PDF layer cache cap)")
    if fix(
        "crates/doc/src/asset_data/store.rs",
        "pub const STORE_BUDGET: u64 = 512 << 20;\n",
        "#[cfg(target_os = \"android\")]\npub const STORE_BUDGET: u64 = 128 << 20;\n#[cfg(not(target_os = \"android\"))]\npub const STORE_BUDGET: u64 = 512 << 20;\n",
    ):
        fixed.append("crates/doc/src/asset_data/store.rs (Android asset store cache cap)")


if fixed:
    print(f"  Repaired upstream compile errors still present in {title}: {', '.join(fixed)}")

if MISSED_PATCHES:
    print(
        f"  WARNING {title}: {len(MISSED_PATCHES)} patch anchor(s) did not apply "
        "(upstream drift? the repair/perf fix is NOT in this build):",
        file=sys.stderr,
    )
    for missed in MISSED_PATCHES:
        print(f"    - {missed}", file=sys.stderr)
    if os.environ.get("ARTCRAFT_PATCH_STRICT"):
        sys.exit(1)

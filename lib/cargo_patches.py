#!/usr/bin/env python3
"""Consolidated Cargo and Workspace patching for ArtCraft Android apps.

Handles vendored crate injection into [patch.crates-io], workspace dependency
validation, winit/egui-wgpu platform adjustments, and wgpu Cargo registry
hot-patching for Android Vulkan swapchain support.

Extracted from lib/build-common.sh as part of modularization (issue #73).
"""

from pathlib import Path
import os
import re
import stat
import sys
import tomllib


def patch_crates_io(
    cargo_toml: Path,
    crate_name: str,
    path_rel: str,
    git_url: str | None = None,
) -> None:
    """Patch a crate path into [patch.crates-io] and optionally [patch.<git_url>]."""
    if path_rel == "auto" and crate_name == "egui-winit":
        path_rel = (
            "vendor/egui/crates/egui-winit"
            if (cargo_toml.parent / "vendor/egui/crates/egui-winit").is_dir()
            else "vendor/egui-winit"
        )
    text = cargo_toml.read_text()
    entry = f'{crate_name} = {{ path = "{path_rel}" }}'

    header = "[patch.crates-io]"
    m_header = re.search(r"(?m)^\[patch\.crates-io\]\s*$", text)
    if m_header:
        before = text[: m_header.start()]
        after_header = text[m_header.end() :]
        next_sec = re.search(r"(?m)^\[", after_header)
        patch_sec = after_header[: next_sec.start()] if next_sec else after_header
        rest = after_header[next_sec.start() :] if next_sec else ""
        patch_sec = re.sub(
            rf"^\s*{re.escape(crate_name)}\s*=\s*\{{.*?\}}\s*(?:#.*)?\n?",
            "",
            patch_sec,
            flags=re.M,
        )
        text = before + header + "\n" + entry + "\n" + patch_sec.lstrip("\n") + rest
    else:
        text = text.rstrip() + "\n\n" + header + "\n" + entry + "\n"

    if git_url and git_url in text:
        git_header = f'[patch."{git_url}"]'
        m_git = re.search(rf'(?m)^{re.escape(git_header)}\s*$', text)
        if m_git:
            after_git = text[m_git.end() :]
            next_git_sec = re.search(r"(?m)^\[", after_git)
            section = after_git[: next_git_sec.start()] if next_git_sec else after_git
            if entry not in section:
                text = text[: m_git.end()] + "\n" + entry + after_git
        else:
            text = text.rstrip() + "\n\n" + git_header + "\n" + entry + "\n"

    tomllib.loads(text)
    cargo_toml.write_text(text)


def patch_arboard(root_toml: Path, src_root: Path) -> None:
    """Patch arboard dependency and sync lockfile version if needed."""
    s = root_toml.read_text()

    entry_path = 'arboard = { path = "vendor/arboard" }'

    def repl_arboard(m: re.Match) -> str:
        inner = m.group(0)
        features = re.search(r"features\s*=\s*\[([^\]]+)\]", inner)
        default_feats = re.search(r"default-features\s*=\s*(false|true)", inner)
        parts = ['path = "vendor/arboard"']
        if default_feats:
            parts.append(f"default-features = {default_feats.group(1)}")
        if features:
            parts.append(f"features = [{features.group(1)}]")
        joined = ", ".join(parts)
        return f"arboard = {{ {joined} }}"

    s = re.sub(r"^\s*arboard\s*=\s*\{[^}]*\}\s*(?:#.*)?$", repl_arboard, s, flags=re.M)
    s = re.sub(
        r'^\s*arboard\s*=\s*"[^"]*"\s*(?:#.*)?$',
        'arboard = { path = "vendor/arboard" }',
        s,
        flags=re.M,
    )

    header = "[patch.crates-io]"
    m_header = re.search(r"(?m)^\[patch\.crates-io\]\s*$", s)
    if m_header:
        before = s[: m_header.start()]
        after_header = s[m_header.end() :]
        next_sec = re.search(r"(?m)^\[", after_header)
        patch_sec = after_header[: next_sec.start()] if next_sec else after_header
        rest = after_header[next_sec.start() :] if next_sec else ""
        patch_sec = re.sub(r"^\s*arboard\s*=\s*\{.*?\}\s*(?:#.*)?\n?", "", patch_sec, flags=re.M)
        s = before + header + "\n" + entry_path + "\n" + patch_sec.lstrip("\n") + rest
    else:
        s = s.rstrip() + "\n\n" + header + "\n" + entry_path + "\n"

    tomllib.loads(s)
    root_toml.write_text(s)

    lock_path = src_root / "Cargo.lock"
    if lock_path.exists():
        try:
            lock_text = lock_path.read_text()
            m = re.search(
                r'\[\[package\]\]\s*name\s*=\s*"arboard"\s*version\s*=\s*"([^"]+)"',
                lock_text,
            )
            if m:
                lock_ver = m.group(1)
                vendored_toml = src_root / "vendor" / "arboard" / "Cargo.toml"
                if vendored_toml.exists():
                    vtext = vendored_toml.read_text()
                    vtext = re.sub(
                        r'(name\s*=\s*"arboard"\s*\nversion\s*=\s*)"[^"]+"',
                        rf'\g<1>"{lock_ver}"',
                        vtext,
                        count=1,
                    )
                    vendored_toml.write_text(vtext)
        except Exception as e:
            print(f"WARNING: failed to sync arboard version with lockfile: {e}", file=sys.stderr)


def patch_winit_ime(src: Path) -> None:
    """Sync winit IME-reset protocol with storytold fork egui-winit."""
    event_rs = src / "vendor" / "winit" / "src" / "event.rs"
    window_rs = src / "vendor" / "winit" / "src" / "window.rs"
    mod_rs = src / "vendor" / "winit" / "src" / "platform_impl" / "android" / "mod.rs"
    if not event_rs.is_file() or not window_rs.is_file() or not mod_rs.is_file():
        return

    changed = False

    ev = event_rs.read_text()
    if "ImeResetCompleted" not in ev:
        anchor = "    Ime(Ime),\n"
        if anchor in ev:
            ev = ev.replace(
                anchor,
                anchor
                + """\
    /// The ordered cancellation fence requested by [`Window::reset_ime_with_request`].
    ///
    /// ## Platform-specific
    ///
    /// - **Android:** No-op; Android drives its own input-method pipeline.
    ImeResetCompleted { request_id: u64 },
""",
            )
            event_rs.write_text(ev)
            changed = True

    wn = window_rs.read_text()
    if "fn reset_ime_with_request" not in wn:
        m = re.search(r"set_ime_purpose\(purpose\)\)\s*\n    \}\n", wn)
        if m:
            end = m.end()
            wn = (
                wn[:end]
                + """
    /// Requests an IME reset, identifying the request with `request_id`. No-op on Android.
    #[inline]
    pub fn reset_ime_with_request(&self, _request_id: u64) {}
"""
                + wn[end:]
            )
            window_rs.write_text(wn)
            changed = True

    text = mod_rs.read_text()
    text = re.sub(r"    pub fn reset_ime_with_request\(&self, _request_id: u64\) \{\}\n", "", text)
    text = text.replace(
        "    pub fn set_ime_purpose(&self, _purpose: ImePurpose) {}\n"
        "    pub fn set_ime_purpose(&self, _purpose: ImePurpose) {}\n",
        "    pub fn set_ime_purpose(&self, _purpose: ImePurpose) {}\n",
    )
    if "fn reset_ime_with_request" not in text:
        marker = "    pub fn set_ime_purpose(&self, _purpose: ImePurpose) {}\n"
        idx = text.find(marker)
        if idx >= 0:
            insert = """
    /// No-op on Android: the platform drives its own input-method pipeline and does not use the
    /// winit IME-reset protocol.
    pub fn reset_ime_with_request(&self, _request_id: u64) {}
"""
            text = text[: idx + len(marker)] + insert + text[idx + len(marker) :]
            mod_rs.write_text(text)
            changed = True

    for ew_path in (
        src / "vendor" / "egui" / "crates" / "egui-winit" / "src" / "lib.rs",
        src / "vendor" / "egui-winit" / "src" / "lib.rs",
    ):
        if ew_path.is_file():
            ew = ew_path.read_text()
            ew_changed = False
            if "ImeResetCompleted" not in ew:
                target1 = "WindowEvent::DoubleTapGesture { .. } => EventResponse {"
                repl1 = (
                    "WindowEvent::DoubleTapGesture { .. }\n"
                    "            | WindowEvent::ImeResetCompleted { .. } => EventResponse {"
                )
                if target1 in ew:
                    ew = ew.replace(target1, repl1, 1)
                    ew_changed = True
                target2 = 'WindowEvent::ActivationTokenDone { .. } => "WindowEvent::ActivationTokenDone",\n'
                repl2 = (
                    target2
                    + '        WindowEvent::ImeResetCompleted { .. } => "WindowEvent::ImeResetCompleted",\n'
                )
                if target2 in ew:
                    ew = ew.replace(target2, repl2, 1)
                    ew_changed = True
            if ew_changed:
                ew_path.write_text(ew)
                changed = True

    if changed:
        print("  Synced winit IME-reset support with fork egui-winit")


def patch_egui_dock(src: Path) -> None:
    """Point egui_dock in [workspace.dependencies] at vendored copy."""
    ws_toml = src / "Cargo.toml"
    if not ws_toml.is_file():
        return
    ws_text = ws_toml.read_text()
    new_ws, n = re.subn(
        r"^\s*egui_dock\s*=\s*\{[^}]*\}\s*(?:#.*)?\n?",
        'egui_dock = { path = "vendor/egui_dock", features = ["serde"] }\n',
        ws_text,
        flags=re.M,
    )
    if n > 0:
        ws_toml.write_text(new_ws)
        print("  Replaced egui_dock with vendored path in [workspace.dependencies]")
    elif 'egui_dock = { path = "vendor/egui_dock"' not in ws_text:
        marker = "[workspace.dependencies]\n"
        idx = ws_text.find(marker)
        if idx >= 0:
            ws_text = (
                ws_text[: idx + len(marker)]
                + 'egui_dock = { path = "vendor/egui_dock", features = ["serde"] }\n'
                + ws_text[idx + len(marker) :]
            )
            ws_toml.write_text(ws_text)
            print("  Added egui_dock to [workspace.dependencies]")


def patch_subcraft_accesskit(src: Path) -> None:
    """Repair relative path to accesskit_winit in subcraft fork egui-winit."""
    efw = src / "vendor" / "egui" / "crates" / "egui-winit" / "Cargo.toml"
    if not efw.is_file():
        return
    text = efw.read_text()
    new = re.sub(r'path = "[^"]*/winit"', 'path = "../../../winit"', text)
    new = new.replace(
        'accesskit_winit = { path = "../../../winit", optional = true }',
        "accesskit_winit = { workspace = true, optional = true }",
    )
    if new != text:
        efw.write_text(new)
        print("  Fixed subcraft fork egui-winit accesskit_winit path")


def patch_egui_wgpu_surface(wgpu_target: Path) -> None:
    """Fix egui-wgpu Android surface-loss recovery in winit.rs."""
    winit_rs = wgpu_target / "src" / "winit.rs"
    if not winit_rs.is_file():
        return
    text = winit_rs.read_text()
    if 'cfg!(target_os = "android")' not in text:
        target = """        let Some(old_state) = self.surfaces.remove(&viewport_id) else {
            return Ok(());
        };"""
        replacement = """        let Some(old_state) = self.surfaces.remove(&viewport_id) else {
            return Ok(());
        };

        if cfg!(target_os = "android") {
            log::info!("egui-wgpu: dropping the lost surface of {viewport_id:?} (Android)");
            return Ok(());
        }"""
        if target in text:
            text = text.replace(target, replacement, 1)
            winit_rs.write_text(text)
            print("  Patched existing vendored egui-wgpu recreate_surface for Android surface handling")
    else:
        buggy = """        let (requested, resizing, mut retry) = (old_state.requested, old_state.resizing, old_state.retry);

        if cfg!(target_os = "android") {
            log::info!("egui-wgpu: dropping the lost surface of {viewport_id:?} (Android)");
            return Ok(());
        }

        self.instance.poll_all(true);

        drop(old_state);"""
        clean = """        if cfg!(target_os = "android") {
            log::info!("egui-wgpu: dropping the lost surface of {viewport_id:?} (Android)");
            return Ok(());
        }"""
        if buggy in text:
            text = text.replace(buggy, clean)
        if "let mut retry = old_state.retry" not in text and "retry.recreated();" in text:
            text = text.replace(
                "retry.recreated();",
                "let mut retry = old_state.retry;\n        retry.recreated();",
                1,
            )
        if "requested.0" in text:
            text = text.replace(
                "requested.0,\n            requested.1,\n            resizing,\n            retry,",
                "old_state.requested.0,\n            old_state.requested.1,\n            old_state.resizing,\n            retry,",
            )
        winit_rs.write_text(text)
        print("  Cleaned up egui-wgpu recreate_surface patch for Android surface handling")


def ensure_workspace_dependencies(src: Path, app: str) -> None:
    """Ensure missing [workspace.dependencies] are populated for inherited crates."""
    for key, relpaths in [
        ("egui-wgpu", ["vendor/egui-wgpu", "vendor/egui/crates/egui-wgpu"]),
        ("egui-winit", ["vendor/egui-winit", "vendor/egui/crates/egui-winit"]),
        ("winit", ["vendor/winit"]),
        ("arboard", ["vendor/arboard"]),
    ]:
        try:
            text = (src / "Cargo.toml").read_text()
        except OSError as error:
            print(f"  -> best-effort step skipped: {error}")
            continue
        if "[workspace.dependencies]" not in text:
            continue
        section = text.split("[workspace.dependencies]", 1)[1].split("\n[", 1)[0]
        if re.search(rf"^\s*{re.escape(key)}\s*=", section, flags=re.M):
            continue
        relpath = next((p for p in relpaths if (src / p).is_dir()), None)
        if not relpath:
            continue
        marker = "[workspace.dependencies]\n"
        idx = text.find(marker)
        if idx >= 0:
            text = (
                text[: idx + len(marker)]
                + f'{key} = {{ path = "{relpath}" }}\n'
                + text[idx + len(marker) :]
            )
            (src / "Cargo.toml").write_text(text)
            print(f"  Added {key} to [workspace.dependencies]")


def strip_winit_wayland(src: Path) -> None:
    """Empty desktop wayland features from vendor/winit to avoid fontconfig conflicts."""
    winit_toml = src / "vendor" / "winit" / "Cargo.toml"
    if not winit_toml.is_file():
        return
    text = winit_toml.read_text()
    for name in ("wayland", "wayland-dlopen", "wayland-csd-adwaita"):
        text = re.sub(rf'(?m)^\s*"{re.escape(name)}",\s*\n', "", text)
    for name in (
        "wayland",
        "wayland-dlopen",
        "wayland-csd-adwaita",
        "wayland-csd-adwaita-crossfont",
        "wayland-csd-adwaita-notitle",
    ):
        text = re.sub(
            rf"(?ms)^(\s*{re.escape(name)}\s*=\s*\[\s*\n)(.*?)^(\s*\]\s*\n)",
            r"\1\3",
            text,
        )
    for name in ("wayland-dlopen", "wayland-csd-adwaita-notitle"):
        text = re.sub(
            rf"(?m)^(\s*{re.escape(name)}\s*=\s*\[)[^\]]*(\]\s*)$",
            r"\1\2",
            text,
        )
    winit_toml.write_text(text)
    print("  Emptied wayland features in vendor/winit/Cargo.toml (fontconfig links conflict)")


def patch_craft_libs(cargo_home: Path | None = None) -> None:
    """Make craft-platform's clipboard offer compile on Android.

    `crates/platform/src/clipboard/offer/mod.rs` compiles the Wayland/X11 backend for every
    Unix target, including Android, and that backend needs `wl_clipboard_rs` (a Linux-only
    dependency). Route Android to a no-op backend instead: the real clipboard is served by the
    patched egui-winit/arboard JNI bridge.
    """
    if cargo_home is None:
        cargo_home = Path(os.environ.get("CARGO_HOME", os.path.expanduser("~/.cargo")))
    roots = [cargo_home / "git" / "checkouts", Path.home() / ".cargo" / "git" / "checkouts"]
    android_stub = '''//! Android: the offer helpers delegate to the system clipboard through the patched arboard
//! JNI backend (there is no Wayland/X11 here). A no-op write/formats made `craft`'s
//! `SystemClipboard` report success without writing and claim no formats were available, so
//! PDFCraft's copy/cut/paste did nothing (#303).
use super::{arboard_write, Plan};
use crate::clipboard::types::{ClipboardError, HTML, TEXT};

pub(super) struct State;

impl State {
    pub(super) fn new() -> Self {
        State
    }

    pub(super) fn forget(&mut self) {}
}

pub(super) fn offered_has(offered: &[String], mime: &str) -> bool {
    offered.iter().any(|name| name == mime)
}

pub(super) fn write(
    handle: &mut arboard::Clipboard,
    _state: &mut State,
    plan: &Plan<'_>,
    _owner: &[u8],
) -> Result<usize, ClipboardError> {
    let (index, _) = arboard_write(handle, plan)?;
    Ok(index)
}

pub(super) fn rtf(_state: &mut State, _limit: u64) -> Result<Option<Vec<u8>>, ClipboardError> {
    Ok(None)
}

pub(super) fn formats(_state: &mut State) -> Vec<String> {
    let mut out = Vec::new();
    if let Ok(mut clipboard) = arboard::Clipboard::new() {
        if clipboard.get().text().map(|text| !text.is_empty()).unwrap_or(false) {
            out.push(TEXT.to_owned());
        }
        if clipboard.get().html().map(|html| !html.is_empty()).unwrap_or(false) {
            out.push(HTML.to_owned());
        }
    }
    out
}

pub(super) fn owns(_state: &mut State, _owner: &[u8]) -> Option<bool> {
    None
}
'''
    for base in roots:
        if not base.exists():
            continue
        for mod_rs in base.glob("craft-libs-*/**/clipboard/offer/mod.rs"):
            try:
                mod_rs.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                text = mod_rs.read_text()
                if "mod android;" in text:
                    continue
                text = text.replace(
                    '#[cfg(all(unix, not(target_os = "macos")))]\nmod unix;',
                    '#[cfg(all(unix, not(target_os = "macos"), not(target_os = "android")))]\nmod unix;\n'
                    '#[cfg(target_os = "android")]\nmod android;',
                    1,
                )
                text = text.replace(
                    '#[cfg(all(unix, not(target_os = "macos")))]\nuse self::unix as platform;',
                    '#[cfg(all(unix, not(target_os = "macos"), not(target_os = "android")))]\nuse self::unix as platform;\n'
                    '#[cfg(target_os = "android")]\nuse self::android as platform;',
                    1,
                )
                text = text.replace(
                    '#[cfg(all(unix, not(target_os = "macos")))]\n    let holds = unix::offered_has;',
                    '#[cfg(all(unix, not(target_os = "macos"), not(target_os = "android")))]\n    let holds = unix::offered_has;\n'
                    '    #[cfg(target_os = "android")]\n    let holds = android::offered_has;',
                    1,
                )
                (mod_rs.parent / "android.rs").write_text(android_stub)
                mod_rs.write_text(text)
                print(f"  -> patched craft-platform clipboard for Android in {mod_rs}")
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")

        # Backport scrollable menu behavior for touchscreens:
        # 1. Replace hover-only scroll strips on Menu with a standard vertical scrollbar.
        for popup_rs in base.glob("craft-libs-*/**/menu/popup.rs"):
            try:
                popup_rs.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                text = popup_rs.read_text()
                if ".scroll(Scroll::vertical().strips())" in text:
                    text = text.replace(".scroll(Scroll::vertical().strips())", ".scroll(Scroll::vertical())")
                    popup_rs.write_text(text)
                    print(f"  -> patched craft-ui-widgets menu scrollbar in {popup_rs}")
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")

        # 2. Allow single-finger touch drag-to-scroll inside all scrollable containers & collections.
        for scroll_rs in base.glob("craft-libs-*/**/contract/body/scroll.rs"):
            try:
                scroll_rs.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                text = scroll_rs.read_text()
                anchor = "        if let Some(range) = core.scroll_moved(SCROLL_Y) {\n            offset.y = range.start;\n        }\n"
                marker = "craft_touch_scroll"
                if marker not in text:
                    if "fn shown_view(" in text:
                        view_call = "self.shown_view(scroll, rect_of(at))"
                    elif "fn seen_view(" in text:
                        view_call = "self.seen_view(scroll, rect_of(at))"
                    else:
                        view_call = "self.shown_view(scroll, rect_of(at))"
                    drag_body = """        if let Some(view_rect) = self.last.view.map(|at| self.shown_view(scroll, rect_of(at))) {
            let frame_nr = ctx.cumulative_pass_nr();
            let cache_key = egui::Id::unique("craft_touch_scroll_cache");
            let touches: std::sync::Arc<[(egui::TouchId, egui::TouchPhase, egui::Pos2)]> = match ctx.data(|d| d.get_temp::<(u64, std::sync::Arc<[(egui::TouchId, egui::TouchPhase, egui::Pos2)]>)>(cache_key)) {
                Some((f, v)) if f == frame_nr => v,
                _ => {
                    let v: std::sync::Arc<[(egui::TouchId, egui::TouchPhase, egui::Pos2)]> = ctx.input(|i| {
                        i.events
                            .iter()
                            .filter_map(|ev| match ev {
                                egui::Event::Touch { id, phase, pos, .. } => Some((*id, *phase, *pos)),
                                _ => None,
                            })
                            .collect()
                    });
                    ctx.data_mut(|d| d.insert_temp(cache_key, (frame_nr, std::sync::Arc::clone(&v))));
                    v
                }
            };
            if !touches.is_empty() {
                let thumb_pressed = core.part_if_declared(SCROLL_Y).is_some_and(|p| p.pressed())
                    || core.part_if_declared(SCROLL_X).is_some_and(|p| p.pressed());
                let mut seen: Vec<egui::TouchId> = Vec::new();
                for (id, phase, _) in touches.iter() {
                    if matches!(phase, egui::TouchPhase::Start | egui::TouchPhase::Move) && !seen.contains(id) {
                        seen.push(*id);
                    }
                }
                #[derive(Clone, Copy, Default, PartialEq)]
                struct TouchScrollState {
                    id: Option<egui::TouchId>,
                    start: egui::Pos2,
                    last: egui::Pos2,
                    scrolling: bool,
                }
                let key = egui::Id::unique((core.id, "craft_touch_scroll"));
                let claim_key = egui::Id::unique("craft_touch_scroll_claim");
                let claimed_by_child = ctx.data(|d| d.get_temp::<(u64, egui::Id)>(claim_key))
                    .is_some_and(|(f, owner)| f == frame_nr && owner != core.id);
                let drag_running = crate::runtime::drag::running(&ctx);
                let multi = seen.len() > 1 || ctx.input(|i| i.multi_touch().is_some());
                let prev_st = ctx.data(|d| d.get_temp::<TouchScrollState>(key)).unwrap_or_default();
                let mut st = prev_st;
                let view_size = view_rect.size();
                let can_v = scroll.vertical_on() && self.last_extent.1 > view_size.y + 0.5;
                let can_h = scroll.horizontal_on() && self.last_extent.0 > view_size.x + 0.5;
                if multi || thumb_pressed || claimed_by_child || drag_running {
                    st = TouchScrollState::default();
                } else if can_v || can_h {
                    for (id, phase, pos) in touches.iter() {
                        let (id, phase, pos) = (*id, *phase, *pos);
                        match phase {
                            egui::TouchPhase::Start => {
                                let on_timeline_drag = crate::runtime::pointer::shapes_at(&ctx, pos)
                                    .into_iter()
                                    .any(|(_, part)| part.is_some_and(|p| matches!(
                                        p.key.name(),
                                        "clip" | "clipStart" | "clipEnd" | "clipCopy" | "throughEdit"
                                            | "transition" | "transition.in" | "transition.out" | "transition.cut" | "transition.copy"
                                            | "cut.a" | "cut.b" | "span.in" | "span.out"
                                            | "scrub" | "workBar" | "workStart" | "workEnd" | "inEnd" | "outEnd"
                                            | "marker" | "markerEnd" | "markerRange"
                                            | "heightTop" | "heightBottom"
                                            | "valueLine" | "valueLineBand" | "valueLineKey"
                                    )));
                                if view_rect.contains(pos) && !on_timeline_drag {
                                    st = TouchScrollState { id: Some(id), start: pos, last: pos, scrolling: false };
                                }
                            }
                            egui::TouchPhase::Move => {
                                if st.id == Some(id) {
                                    let delta = pos - st.last;
                                    let total = pos - st.start;
                                    if !st.scrolling
                                        && ((can_v && total.y.abs() > 6.0) || (can_h && total.x.abs() > 6.0))
                                    {
                                        st.scrolling = true;
                                    }
                                    if st.scrolling {
                                        let mut applied = false;
                                        if can_v && delta.y != 0.0 {
                                            offset.y -= f64::from(delta.y);
                                            applied = true;
                                        }
                                        if can_h && delta.x != 0.0 {
                                            offset.x -= f64::from(delta.x);
                                            applied = true;
                                        }
                                        if applied {
                                            crate::runtime::pointer::cancel_press(&ctx, craft_behavior::PressCancel::Host);
                                            ctx.stop_dragging();
                                            ctx.data_mut(|d| d.insert_temp(claim_key, (frame_nr, core.id)));
                                        }
                                    }
                                    st.last = pos;
                                }
                            }
                            egui::TouchPhase::End | egui::TouchPhase::Cancel => {
                                if st.id == Some(id) {
                                    if st.scrolling {
                                        crate::runtime::pointer::cancel_press(&ctx, craft_behavior::PressCancel::Host);
                                        ctx.stop_dragging();
                                    }
                                    st = TouchScrollState::default();
                                }
                            }
                        }
                    }
                }
                if st != prev_st {
                    ctx.data_mut(|d| d.insert_temp(key, st));
                }
            }
        }
""".replace("self.shown_view(scroll, rect_of(at))", view_call, 1)
                    alt_anchor = "        if let Some(range) = cx.scroll_moved(SCROLL_Y) {\n            offset.y = range.start;\n        }\n"
                    if anchor in text:
                        scroll_rs.write_text(text.replace(anchor, anchor + drag_body, 1))
                        print(f"  -> patched craft-ui-contract touch drag-to-scroll in {scroll_rs}")
                    elif alt_anchor in text:
                        alt_body = drag_body.replace("core.id", "cx.core.id").replace("core.part_if_declared", "cx.core.part_if_declared")
                        scroll_rs.write_text(text.replace(alt_anchor, alt_anchor + alt_body, 1))
                        print(f"  -> patched craft-ui-contract touch drag-to-scroll (cx anchor) in {scroll_rs}")
                elif (
                    "fn seen_view(" in text
                    and "fn shown_view(" not in text
                    and "self.shown_view(" in text
                ):
                    updated = text.replace("self.shown_view(", "self.seen_view(")
                    if updated != text:
                        scroll_rs.write_text(updated)
                        print(f"  -> repaired craft-ui-contract touch drag-to-scroll shown_view -> seen_view in {scroll_rs}")
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")

        for hooks_rs in base.glob("craft-libs-*/**/contract/items/hooks.rs"):
            try:
                hooks_rs.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                text = hooks_rs.read_text()
                anchor = "    if let Some(range) = core.scroll_moved(SCROLL) {\n        offset = range.start;\n    }\n"
                marker = "craft_touch_scroll"
                if anchor in text and marker not in text:
                    hooks_patch = anchor + """    if scrolls && !core.memory.is_peek() && !crate::runtime::measure::active(&core.ctx) {
        let frame_nr = core.ctx.cumulative_pass_nr();
        let cache_key = egui::Id::unique("craft_touch_scroll_cache");
        let touches: std::sync::Arc<[(egui::TouchId, egui::TouchPhase, egui::Pos2)]> = match core.ctx.data(|d| d.get_temp::<(u64, std::sync::Arc<[(egui::TouchId, egui::TouchPhase, egui::Pos2)]>)>(cache_key)) {
            Some((f, v)) if f == frame_nr => v,
            _ => {
                let v: std::sync::Arc<[(egui::TouchId, egui::TouchPhase, egui::Pos2)]> = core.ctx.input(|i| {
                    i.events
                        .iter()
                        .filter_map(|ev| match ev {
                            egui::Event::Touch { id, phase, pos, .. } => Some((*id, *phase, *pos)),
                            _ => None,
                        })
                        .collect()
                });
                core.ctx.data_mut(|d| d.insert_temp(cache_key, (frame_nr, std::sync::Arc::clone(&v))));
                v
            }
        };
        if !touches.is_empty() {
            #[derive(Clone, Copy, Default, PartialEq)]
            struct TouchScrollState {
                id: Option<egui::TouchId>,
                start: egui::Pos2,
                last: egui::Pos2,
                scrolling: bool,
            }
            let key = egui::Id::unique((core.id, "craft_touch_scroll"));
            let claim_key = egui::Id::unique("craft_touch_scroll_claim");
            let claimed_by_child = core.ctx.data(|d| d.get_temp::<(u64, egui::Id)>(claim_key))
                .is_some_and(|(f, owner)| f == frame_nr && owner != core.id);
            let drag_running = crate::runtime::drag::running(&core.ctx);
            let mut seen: Vec<egui::TouchId> = Vec::new();
            for (id, phase, _) in touches.iter() {
                if matches!(phase, egui::TouchPhase::Start | egui::TouchPhase::Move) && !seen.contains(id) {
                    seen.push(*id);
                }
            }
            let multi = seen.len() > 1 || core.ctx.input(|i| i.multi_touch().is_some());
            let prev_st = core.ctx.data(|d| d.get_temp::<TouchScrollState>(key)).unwrap_or_default();
            let mut st = prev_st;
            if multi || claimed_by_child || drag_running {
                st = TouchScrollState::default();
            } else {
                for (id, phase, pos) in touches.iter() {
                    let (id, phase, pos) = (*id, *phase, *pos);
                    match phase {
                        egui::TouchPhase::Start => {
                            let on_timeline_drag = crate::runtime::pointer::shapes_at(&core.ctx, pos)
                                .into_iter()
                                .any(|(_, part)| part.is_some_and(|p| matches!(
                                    p.key.name(),
                                    "clip" | "clipStart" | "clipEnd" | "clipCopy" | "throughEdit"
                                        | "transition" | "transition.in" | "transition.out" | "transition.cut" | "transition.copy"
                                        | "cut.a" | "cut.b" | "span.in" | "span.out"
                                        | "scrub" | "workBar" | "workStart" | "workEnd" | "inEnd" | "outEnd"
                                        | "marker" | "markerEnd" | "markerRange"
                                        | "heightTop" | "heightBottom"
                                        | "valueLine" | "valueLineBand" | "valueLineKey"
                                )));
                            if rect.contains(pos) && !on_timeline_drag {
                                st = TouchScrollState { id: Some(id), start: pos, last: pos, scrolling: false };
                            }
                        }
                        egui::TouchPhase::Move => {
                            if st.id == Some(id) {
                                let dy = pos.y - st.last.y;
                                let abs_x = (pos.x - st.start.x).abs();
                                let abs_y = (pos.y - st.start.y).abs();
                                if !st.scrolling && abs_y > 6.0 && abs_y >= abs_x {
                                    st.scrolling = true;
                                }
                                if st.scrolling {
                                    if dy != 0.0 {
                                        offset -= f64::from(dy);
                                        crate::runtime::pointer::cancel_press(&core.ctx, craft_behavior::PressCancel::Host);
                                        core.ctx.stop_dragging();
                                        core.ctx.data_mut(|d| d.insert_temp(claim_key, (frame_nr, core.id)));
                                    }
                                }
                                st.last = pos;
                            }
                        }
                        egui::TouchPhase::End | egui::TouchPhase::Cancel => {
                            if st.id == Some(id) {
                                if st.scrolling {
                                    crate::runtime::pointer::cancel_press(&core.ctx, craft_behavior::PressCancel::Host);
                                    core.ctx.stop_dragging();
                                }
                                st = TouchScrollState::default();
                            }
                        }
                    }
                }
            }
            if st != prev_st {
                core.ctx.data_mut(|d| d.insert_temp(key, st));
            }
        }
    }
"""
                    hooks_rs.write_text(text.replace(anchor, hooks_patch, 1))
                    print(f"  -> patched craft-ui-contract collection touch drag-to-scroll in {hooks_rs}")
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")

        # 3. Widen sidebar/panel divider hit target for touch resizing.
        for targets_rs in base.glob("craft-libs-*/**/docking/targets.rs"):
            try:
                targets_rs.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                text = targets_rs.read_text()
                reach_re = re.compile(r"(?m)^(\s*)reach: size\.hit\.target,$")
                text, reach_n = reach_re.subn(r"\1reach: size.hit.target.max(44.0),", text, count=1)
                if reach_n:
                    targets_rs.write_text(text)
                    print(f"  -> patched craft-ui-panels divider reach in {targets_rs}")
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")

        for divider_rs in base.glob("craft-libs-*/**/docking/divider.rs"):
            try:
                divider_rs.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                text = divider_rs.read_text()
                # Keep the bar inside the column (the upstream intersect) and clamp
                # its reach to half the column width: with the 44pt reach above and
                # no intersect, the bar spanned the whole ~22pt tools strip and ate
                # every toolbar press (toolbar taps dead, keyboard shortcuts fine).
                anchor = "    pub(crate) fn column_edge(rect: Rect, edge: DockEdge, (least, most): (f32, f32), reach: f32) -> Self {\n"
                if anchor in text and "column reach clamped" not in text:
                    text = text.replace(
                        anchor,
                        anchor + "        let reach = reach.min((rect.width() * 0.5).max(6.0)); // column reach clamped\n",
                        1,
                    )
                    divider_rs.write_text(text)
                    print(f"  -> patched craft-ui-panels column_edge reach clamp in {divider_rs}")
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")

        # 4. Trigger canvas context menu on touch long-press (cancelling any in-progress stroke).
        for tool_host_rs in base.glob("craft-libs-*/**/canvas/tool_host.rs"):
            try:
                tool_host_rs.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                text = tool_host_rs.read_text()
                old_ctx = """        if let Some(at) = press.context {
            self.response.context = Some(ContextRequest { at, mods: press.mods, momentary: self.momentary, source: ContextSource::Pointer });
        }"""
                new_ctx = """        if let Some(at) = press.context {
            if self.state.gesture.is_some() {
                self.cancel(CancelReason::HostChanged);
            }
            self.state.spent = true;
            self.response.context = Some(ContextRequest { at, mods: press.mods, momentary: self.momentary, source: ContextSource::Pointer });
        }"""
                if old_ctx in text:
                    text = text.replace(old_ctx, new_ctx, 1)

                old_held = """            PressPhase::Down { start, .. } => {
                self.state.spent = false;
                self.begin(press_pointer(start, start.origin, start.time, press, self.kind));
                self.every_move(start, press);
            }
            PressPhase::Held { start, .. } => {
                self.every_move(start, press);
            }
            PressPhase::DragStart { start, pos, .. } | PressPhase::Drag { start, pos, .. } => {"""
                new_held = """            PressPhase::Down { start, .. } => {
                if start.button == PointerButton::Primary && self.ctx.input(|i| i.any_touches()) {
                    let hold_ms = {
                        static CACHED: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(500);
                        static LAST: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
                        static EPOCH: std::sync::OnceLock<std::time::Instant> = std::sync::OnceLock::new();
                        let now = EPOCH.get_or_init(std::time::Instant::now).elapsed().as_millis() as u64;
                        let prev = LAST.load(std::sync::atomic::Ordering::Relaxed);
                        if prev == 0 || now.saturating_sub(prev) >= 250 {
                            LAST.store(now.max(1), std::sync::atomic::Ordering::Relaxed);
                            if let Some(v) = std::env::var_os("HOME").or_else(|| std::env::var_os("XDG_DATA_HOME")).map(|h| std::path::PathBuf::from(h).join("long_press_ms.txt")).and_then(|p| std::fs::read_to_string(p).ok()).and_then(|s| s.trim().parse::<u64>().ok()) {
                                CACHED.store(v.clamp(135, 4000), std::sync::atomic::Ordering::Relaxed);
                            }
                        }
                        CACHED.load(std::sync::atomic::Ordering::Relaxed)
                    };
                    self.ctx.request_repaint_after(std::time::Duration::from_millis(hold_ms.saturating_add(20)));
                }
                self.state.spent = false;
                self.begin(press_pointer(start, start.origin, start.time, press, self.kind));
                self.every_move(start, press);
            }
            PressPhase::Held { start, .. } => {
                let hold_ms = {
                    static CACHED: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(500);
                    static LAST: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
                    static EPOCH: std::sync::OnceLock<std::time::Instant> = std::sync::OnceLock::new();
                    let now = EPOCH.get_or_init(std::time::Instant::now).elapsed().as_millis() as u64;
                    let prev = LAST.load(std::sync::atomic::Ordering::Relaxed);
                    if prev == 0 || now.saturating_sub(prev) >= 250 {
                        LAST.store(now.max(1), std::sync::atomic::Ordering::Relaxed);
                        if let Some(v) = std::env::var_os("HOME").or_else(|| std::env::var_os("XDG_DATA_HOME")).map(|h| std::path::PathBuf::from(h).join("long_press_ms.txt")).and_then(|p| std::fs::read_to_string(p).ok()).and_then(|s| s.trim().parse::<u64>().ok()) {
                            CACHED.store(v.clamp(135, 4000), std::sync::atomic::Ordering::Relaxed);
                        }
                    }
                    CACHED.load(std::sync::atomic::Ordering::Relaxed)
                };
                if !self.state.spent
                    && start.button == PointerButton::Primary
                    && self.ctx.input(|i| i.any_touches())
                {
                    let elapsed = self.time - start.time;
                    if elapsed >= hold_ms as f64 / 1000.0 {
                        self.cancel(CancelReason::HostChanged);
                        self.state.spent = true;
                        self.response.context = Some(ContextRequest {
                            at: start.origin,
                            mods: press.mods,
                            momentary: self.momentary,
                            source: ContextSource::Pointer,
                        });
                        self.ctx.request_repaint();
                    } else {
                        let remaining_ms = ((hold_ms as f64 - elapsed * 1000.0).ceil() as u64).clamp(16, 50);
                        self.ctx.request_repaint_after(std::time::Duration::from_millis(remaining_ms));
                        self.every_move(start, press);
                    }
                } else {
                    self.every_move(start, press);
                }
            }
            PressPhase::DragStart { start, pos, .. } | PressPhase::Drag { start, pos, .. } => {"""
                if old_held in text:
                    tool_host_rs.write_text(text.replace(old_held, new_held, 1))
                    print(f"  -> patched craft-ui-canvas touch long-press context menu in {tool_host_rs}")
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")

        # 5. Let craft-font-catalog discover Android system and user fonts (/storage/emulated/0/Fonts,
        #    /sdcard/Fonts, $HOME/.fonts, $FONTCONFIG_FILE, $XDG_CONFIG_HOME/wordcraft/fonts)
        #    instead of returning Os::None (which leaves Catalog::global() empty of external fonts
        #    in WordCraft v0.20+ and other craft-font-manager pickers).
        for env_rs in base.glob("craft-libs-*/**/font-catalog/src/env.rs"):
            try:
                env_rs.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                text = env_rs.read_text()
                changed = False
                old_os = 'if cfg!(target_arch = "wasm32") || cfg!(target_os = "android") || cfg!(target_os = "ios") {'
                new_os = 'if cfg!(target_arch = "wasm32") || cfg!(target_os = "ios") {'
                if old_os in text:
                    text = text.replace(old_os, new_os, 1)
                    changed = True
                old_unix = (
                    "        Os::Unix => {\n"
                    "            dirs.extend(\n"
                    '                ["/usr/share/fonts", "/usr/local/share/fonts", "/run/host/fonts", "/run/host/local-fonts", "/run/host/user-fonts"]\n'
                    "                    .map(|d| env.rooted(d)),\n"
                    "            );"
                )
                new_unix = (
                    "        Os::Unix => {\n"
                    "            dirs.extend(\n"
                    '                ["/usr/share/fonts", "/usr/local/share/fonts", "/run/host/fonts", "/run/host/local-fonts", "/run/host/user-fonts"]\n'
                    "                    .map(|d| env.rooted(d)),\n"
                    "            );\n"
                    '            if cfg!(target_os = "android") {\n'
                    "                dirs.extend(\n"
                    '                    ["/system/fonts", "/product/fonts", "/storage/emulated/0/Fonts", "/sdcard/Fonts"]\n'
                    "                        .map(|d| env.rooted(d)),\n"
                    "                );\n"
                    "                if let Some(cfg) = env.config_home() {\n"
                    '                    dirs.push(cfg.join("wordcraft/fonts"));\n'
                    '                    dirs.push(cfg.join("deckcraft/fonts"));\n'
                    '                    dirs.push(cfg.join("gridcraft/fonts"));\n'
                    '                    dirs.push(cfg.join("pdfcraft/fonts"));\n'
                    '                    dirs.push(cfg.join("fonts"));\n'
                    "                }\n"
                    "            }"
                )
                if old_unix in text and '"/storage/emulated/0/Fonts"' not in text:
                    text = text.replace(old_unix, new_unix, 1)
                    changed = True
                if changed:
                    env_rs.write_text(text)
                    print(f"  -> patched craft-font-catalog Android font discovery in {env_rs}")
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")

        # 6. Keep Tab and Shift+Tab inside document canvas editors (`Canvas::editor(...)`, e.g.
        #    WordCraft v0.20+ PageView). Without `KeepKeys::Tab`, pressing Tab on a hardware
        #    keyboard triggers focus traversal (jumping focus from the page to the ruler) instead
        #    of delivering `EditorInput::Tab` / `EditorInput::BackTab` (`text.tab` / `text.backTab`).
        for canvas_mod_rs in base.glob("craft-libs-*/**/ui-canvas/src/canvas/mod.rs"):
            try:
                canvas_mod_rs.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                text = canvas_mod_rs.read_text()
                old_keys = (
                    "            Some(_) => {\n"
                    "                let keys = KeyUse::of(Input::Editor).with_chrome_key(true).with_moves().with_inactive(self.inactive_edits);"
                )
                new_keys = (
                    "            Some(_) => {\n"
                    "                let keys = KeyUse::of(Input::Editor).with_chrome_key(true).with_keep(crate::runtime::focus::KeepKeys::Tab).with_moves().with_inactive(self.inactive_edits);"
                )
                if old_keys in text:
                    canvas_mod_rs.write_text(text.replace(old_keys, new_keys, 1))
                    print(f"  -> patched craft-ui-canvas document editor KeepKeys::Tab in {canvas_mod_rs}")
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")

        # 7. Enable AccessKit lazily when automation/MCP requests arrive instead of forcing it on
        #    for every normal touch/pointer frame at idle (~10-15% CPU + allocator churn).
        for server_rs in base.glob("craft-libs-*/**/automation/src/server.rs"):
            try:
                server_rs.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                text = server_rs.read_text()
                old_boots = [
                    (
                        "    // Inspection must work for the first request, before any connection has arrived.\n"
                        "    host.keep_access_tree();\n"
                    ),
                    (
                        "    // `ui.inspect`, `ui.click {label}` and `ui.focus` read the kept tree of the last presented frame; it is kept\n"
                        "    // from before the first connection, so the first request already finds it.\n"
                        "    host.keep_access_tree();\n"
                    ),
                ]
                new_boot = (
                    "    // Enable AccessKit lazily once an automation connection arrives.\n"
                )
                old_accept = "            let Some(permit) = limiter.try_acquire() else {\n"
                new_accept = (
                    "            host.keep_access_tree();\n"
                    "            let Some(permit) = limiter.try_acquire() else {\n"
                )
                matched_boot = next((b for b in old_boots if b in text), None)
                if matched_boot and old_accept in text:
                    text = text.replace(matched_boot, new_boot, 1).replace(old_accept, new_accept, 1)
                    server_rs.write_text(text)
                    print(f"  -> patched lazy AccessKit activation in {server_rs}")
                elif new_boot not in text:
                    print(
                        f"WARNING: craft-libs perf patch missed (lazy AccessKit server): {server_rs}",
                        file=sys.stderr,
                    )
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")

        for control_rs in base.glob("craft-libs-*/**/automation/src/control.rs"):
            try:
                control_rs.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                text = control_rs.read_text()
                old_poll_new = (
                    "    pub fn poll_input(&mut self, host: &WindowHost) {\n"
                    "        host.keep_access_trees();\n"
                    "        if self.held.is_none() {\n"
                    "            self.held = self.rx.try_recv().ok();\n"
                    "        }\n"
                    "        if self.held.is_some() {\n"
                    "            host.repaint_in(egui::ViewportId::ROOT, -1.0);\n"
                    "        }"
                )
                new_poll_new = (
                    "    pub fn poll_input(&mut self, host: &WindowHost) {\n"
                    "        if self.held.is_none() {\n"
                    "            self.held = self.rx.try_recv().ok();\n"
                    "        }\n"
                    "        if self.held.is_some() || !self.tree_waiters.is_empty() || !self.input_waiters.is_empty() {\n"
                    "            host.keep_access_trees();\n"
                    "        }\n"
                    "        if self.held.is_some() {\n"
                    "            host.repaint_in(egui::ViewportId::ROOT, -1.0);\n"
                    "        }"
                )
                old_poll_old = (
                    "    pub fn poll_input(&mut self, host: &WindowHost) {\n"
                    "        host.keep_access_trees();\n"
                )
                new_poll_old = (
                    "    pub fn poll_input(&mut self, host: &WindowHost) {\n"
                    "        if !self.tree_waiters.is_empty() || !self.input_waiters.is_empty() {\n"
                    "            host.keep_access_trees();\n"
                    "        }\n"
                )
                if old_poll_new in text:
                    control_rs.write_text(text.replace(old_poll_new, new_poll_new, 1))
                    print(f"  -> patched lazy AccessKit poll_input in {control_rs}")
                elif old_poll_old in text:
                    control_rs.write_text(text.replace(old_poll_old, new_poll_old, 1))
                    print(f"  -> patched lazy AccessKit poll_input (legacy) in {control_rs}")
                elif "!self.tree_waiters.is_empty()" not in text:
                    print(
                        f"WARNING: craft-libs perf patch missed (lazy AccessKit poll_input): {control_rs}",
                        file=sys.stderr,
                    )
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")

        # 8. Move pass_state::hold(&ctx) to the start of begin_pass so FrameState and PerViewport
        #    reads run against HELD TLS without three extra IdTypeMap remove/insert + Mutex trips
        #    on every pass. Covers both post-Nov-27 (begin_running) and pre-Nov-27 (8fa4db64a /
        #    a4db79956 / b2d2a1e94) craft-libs pins.
        for frame_rs in base.glob("craft-libs-*/**/ui-contract/src/runtime/frame.rs"):
            try:
                frame_rs.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                text = frame_rs.read_text()
                old_top = (
                    "pub(crate) fn begin_pass(ui: &mut Ui) {\n"
                    "    let ctx = ui.ctx().clone();\n"
                    "    // The pass this hook begins is not on the running stack yet."
                )
                new_top = (
                    "pub(crate) fn begin_pass(ui: &mut Ui) {\n"
                    "    let ctx = ui.ctx().clone();\n"
                    "    pass_state::hold(&ctx);\n"
                    "    // The pass this hook begins is not on the running stack yet."
                )
                old_later_new = (
                    "    pass_state::hold(&ctx);\n"
                    "    pass_state::begin_running(&ctx, PassFacts { viewport, pass_nr, frame_nr, now, elapsed });"
                )
                new_later_new = (
                    "    pass_state::begin_running(&ctx, PassFacts { viewport, pass_nr, frame_nr, now, elapsed });"
                )
                old_later_old = (
                    "    pass_state::hold(&ctx);\n"
                    "    if root_pass.is_some() && pass::first_of_frame(&ctx) {"
                )
                new_later_old = (
                    "    if root_pass.is_some() && pass::first_of_frame(&ctx) {"
                )
                if old_top in text and old_later_new in text:
                    text = text.replace(old_top, new_top, 1).replace(old_later_new, new_later_new, 1)
                    frame_rs.write_text(text)
                    print(f"  -> patched pass_state::hold hoist in {frame_rs}")
                elif old_top in text and old_later_old in text:
                    text = text.replace(old_top, new_top, 1).replace(old_later_old, new_later_old, 1)
                    frame_rs.write_text(text)
                    print(f"  -> patched pass_state::hold hoist (legacy frame.rs) in {frame_rs}")
                elif new_top not in text:
                    print(
                        f"WARNING: craft-libs perf patch missed (pass_state::hold hoist): {frame_rs}",
                        file=sys.stderr,
                    )
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")

        # 9. Android: skip the framework's hover/press/open animations and their per-frame
        #    repaint traces. On mobile GPUs rebuilding and compositing frames while dragging a
        #    dock divider or scrolling a popup reads as lag; the state changes still apply
        #    instantly, and desktop keeps the full motion. Matches both `let motion =` and
        #    newer `let mut motion =` (craft-libs HEAD).
        for env_rs in base.glob("craft-libs-*/**/ui-contract/src/runtime/env.rs"):
            try:
                env_rs.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                text = env_rs.read_text()
                motion_re = re.compile(
                    r"(?m)^([ \t]*let (?:mut )?motion = )MotionPolicy::new\(motion_mode\(ctx, resolved\.motion\), tokens\.tokens\(\)\.motion\);$"
                )
                if 'if cfg!(target_os = "android") { MotionMode::Off }' in text:
                    pass
                elif motion_re.search(text):
                    text = motion_re.sub(
                        r'\1MotionPolicy::new(\n'
                        r'            if cfg!(target_os = "android") { MotionMode::Off } else { motion_mode(ctx, resolved.motion) },\n'
                        r'            tokens.tokens().motion,\n'
                        r'        );',
                        text,
                        count=1,
                    )
                    env_rs.write_text(text)
                    print(f"  -> patched Android motion-off in {env_rs}")
                else:
                    print(
                        f"WARNING: craft-libs perf patch missed (Android motion-off): {env_rs}",
                        file=sys.stderr,
                    )
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")

        # 11. Android: skip AccessKit bookkeeping and replay journaling while AccessKit is off
        #     (photocraft#17147). Even with AccessKit disabled on Android, `access::emit`,
        #     `note_written`, `note_clip`, `note_folded`, `offer_context_menu` and `create_node`
        #     still inserted into per-pass HashMaps/IdSets and boxed ~780+ `Arc<dyn Noted>`
        #     journal entries every single frame, re-running them on every MemoView replay.
        #     `lazy.rs` already keys settled runs on `builds_nodes(ctx)`, so enabling AccessKit
        #     later re-runs settled views with full nodes.
        for access_rs in base.glob("craft-libs-*/**/ui-contract/src/runtime/egui/access.rs"):
            try:
                access_rs.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                text = access_rs.read_text()
                if "android_skip_accesskit_when_off" in text:
                    continue
                if "fn builds_nodes(" in text:
                    nodes_on = "builds_nodes(ctx)"
                elif "with_accesskit_parents" in text:
                    nodes_on = "ctx.with_accesskit_parents(|_| ()).is_some()"
                else:
                    print(
                        f"WARNING: craft-libs perf patch missed (skip AccessKit when off — no builds_nodes/with_accesskit_parents): {access_rs}",
                        file=sys.stderr,
                    )
                    continue
                guard_void = f'    if cfg!(target_os = "android") && !{nodes_on} {{\n        return; // android_skip_accesskit_when_off\n    }}\n'
                guard_false = f'    if cfg!(target_os = "android") && !{nodes_on} {{\n        return false; // android_skip_accesskit_when_off\n    }}\n'
                repls = [
                    ("pub(crate) fn create_node(ctx: &Context, id: Id) -> bool {\n", guard_false),
                    ("fn emit(ctx: &Context, id: Id) {\n", guard_void),
                    ("fn note_folded(ctx: &Context, widget: Id, owner: Id) {\n", guard_void),
                    ("pub(crate) fn note_written(ctx: &Context, id: Id) {\n", guard_void),
                    ("pub(crate) fn note_clip(ctx: &Context, id: Id, clip: egui::Rect) {\n", guard_void),
                    ("pub(crate) fn hide(ctx: &Context, id: Id) {\n", guard_void),
                    ("pub(crate) fn pass_through(ctx: &Context, id: Id) {\n", guard_void),
                    ("pub(crate) fn offer_context_menu(ctx: &Context, id: Id) {\n", guard_void),
                    ("pub(crate) fn offer_part_context_menu(ctx: &Context, owner: Id, node: Id) {\n", guard_void),
                    ("pub(crate) fn offers_context_menu(ctx: &Context, id: Id) -> bool {\n", guard_false),
                ]
                applied = 0
                for sig, guard in repls:
                    if sig in text:
                        text = text.replace(sig, sig + guard, 1)
                        applied += 1
                if applied > 0:
                    access_rs.write_text(text)
                    print(f"  -> patched Android skip-AccessKit-when-off ({applied} hooks) in {access_rs}")
                else:
                    print(
                        f"WARNING: craft-libs perf patch missed (skip AccessKit when off): {access_rs}",
                        file=sys.stderr,
                    )
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")

        # 12. Backport craft-libs#4285: skip the unconditional CanvasTransform layer on settled
        #     Ribbon rows (`lead == 0.0`). Older pinned craft-libs revs (DeckCraft, GridCraft,
        #     SoundCraft, FilmCraft, LightCraft, PdfCraft) always attached a transform layer,
        #     blocking enclosing MemoView replay and rebuilding the entire ribbon every frame
        #     (~3.5-4.2 ms desktop, 15-40+ ms mobile ARM).
        for ribbon_rs in base.glob("craft-libs-*/**/menu/src/ribbon.rs"):
            try:
                ribbon_rs.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                text = ribbon_rs.read_text()
                old_slide = (
                    "    fn slide(lead: f32) -> Self {\n"
                    "        let props = ContainerProps::new().sizing(Sizing::FillWidth).transform(CanvasTransform::new(1.0, vec2(lead, 0.0)));\n"
                    "        Region { common: Common::new(), props, senses: false }\n"
                    "    }"
                )
                new_slide = (
                    "    fn slide(lead: f32) -> Self {\n"
                    "        let mut props = ContainerProps::new().sizing(Sizing::FillWidth);\n"
                    "        if lead != 0.0 {\n"
                    "            props = props.transform(CanvasTransform::new(1.0, vec2(lead, 0.0)));\n"
                    "        }\n"
                    "        Region { common: Common::new(), props, senses: false }\n"
                    "    }"
                )
                if old_slide in text:
                    ribbon_rs.write_text(text.replace(old_slide, new_slide, 1))
                    print(f"  -> patched craft-libs#4285 idle ribbon transform skip in {ribbon_rs}")
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")

        # 10. Font picker popup on Android: the default dropdown cap is 50% of the window width
        #     and 40% of its height, leaving the font panel tiny and cutting family names/samples
        #     off (#283). Give the font picker nearly the whole window so it is readable and
        #     scrolls comfortably.
        for rows_rs in base.glob("craft-libs-*/**/font-manager/src/picker/rows.rs"):
            try:
                rows_rs.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                text = rows_rs.read_text()
                old_popup = "    let overlay = Overlay::dropdown().dismiss(Dismiss::new().focus_left(true)).list(families);\n"
                new_popup = (
                    "    let overlay = Overlay::dropdown().dismiss(Dismiss::new().focus_left(true)).list(families);\n"
                    "    #[cfg(target_os = \"android\")]\n"
                    "    let overlay = overlay.fit(craft_ui::contract::overlay::OverlayFit::ContentCapped(\n"
                    "        craft_ui::contract::overlay::ViewportShare::new(0.98, 0.85),\n"
                    "    ));\n"
                )
                if old_popup in text:
                    rows_rs.write_text(text.replace(old_popup, new_popup, 1))
                    print(f"  -> patched Android font-picker popup size in {rows_rs}")
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")

        # 13. Android: cap the shared text-layout cache (32 MiB desktop, evicting to 24 MiB) so
        #     WordCraft/DeckCraft/GridCraft keep fewer shaped glyph runs on memory-tight phones.
        for text_rs in base.glob("craft-libs-*/**/ui-contract/src/primitives/text.rs"):
            try:
                text_rs.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                text = text_rs.read_text()
                if "android_text_cache_cap" in text:
                    continue
                anchor = "const BUDGET_BYTES: usize = 32 * 1024 * 1024;\n"
                if anchor in text:
                    replacement = (
                        "#[cfg(target_os = \"android\")]\n"
                        "const BUDGET_BYTES: usize = 12 * 1024 * 1024; // android_text_cache_cap\n"
                        "#[cfg(not(target_os = \"android\"))]\n"
                        "const BUDGET_BYTES: usize = 32 * 1024 * 1024;\n"
                    )
                    text_rs.write_text(text.replace(anchor, replacement, 1))
                    print(f"  -> patched Android text layout cache cap in {text_rs}")
                else:
                    print(
                        f"WARNING: craft-libs perf patch missed (Android text cache cap): {text_rs}",
                        file=sys.stderr,
                    )
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")

def patch_wgpu_registry(cargo_home: Path | None = None, app: str | None = None) -> None:
    """Hot-patch wgpu crates in Cargo registry for Adreno Vulkan swapchain support.

    `app` is accepted for CLI compatibility; every app's vendored winit receives the
    ImeResetCompleted variant through `patch-winit-ime`, so any registry egui-winit 0.38.x
    is patched unconditionally.
    """
    if cargo_home is None:
        cargo_home = Path(os.environ.get("CARGO_HOME", os.path.expanduser("~/.cargo")))
    search_dirs = [cargo_home / "registry" / "src", Path.home() / ".cargo" / "registry" / "src"]

    for base in search_dirs:
        if not base.exists():
            continue
        # 1. Patch wgpu-hal swapchain latency calculation
        for p in base.glob("**/wgpu-hal-*/src/vulkan/swapchain/native.rs"):
            try:
                p.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                txt = p.read_text()
                old = "maximum_frame_latency: (caps.min_image_count - 1)..=(max_image_count - 1)"
                if old in txt:
                    new = (
                        "maximum_frame_latency: {\n"
                        "                let min_lat = caps.min_image_count.saturating_sub(1);\n"
                        "                let max_lat = if max_image_count == 0 { min_lat.max(2) } else { max_image_count.saturating_sub(1) };\n"
                        "                let (lo, hi) = if min_lat <= max_lat { (min_lat, max_lat) } else { (max_lat, min_lat) };\n"
                        "                lo..=hi\n"
                        "            }"
                    )
                    p.write_text(txt.replace(old, new))
                    print(f"  -> patched wgpu-hal swapchain latency in {p.name}")
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")

        # 2. Patch wgpu-core clamp panic guard
        for p in base.glob("**/wgpu-core-*/src/device/resource.rs"):
            try:
                p.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                txt = p.read_text()
                old = (
                    "                let maximum_frame_latency = config.desired_maximum_frame_latency.clamp(\n"
                    "                    *caps.maximum_frame_latency.start(),\n"
                    "                    *caps.maximum_frame_latency.end(),\n"
                    "                );"
                )
                if old in txt:
                    new = (
                        "                let max_lat_lo = *caps.maximum_frame_latency.start();\n"
                        "                let max_lat_hi = (*caps.maximum_frame_latency.end()).max(max_lat_lo);\n"
                        "                let maximum_frame_latency = config.desired_maximum_frame_latency.clamp(\n"
                        "                    max_lat_lo,\n"
                        "                    max_lat_hi,\n"
                        "                );"
                    )
                    p.write_text(txt.replace(old, new))
                    print(f"  -> patched wgpu-core clamp guard in {p.name}")
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")

        # 3. Do NOT enable VK_ANDROID_external_memory_android_hardware_buffer. wgpu-hal 30/31
        #    does not import AHardwareBuffer images itself, while asking Adreno Vulkan drivers
        #    for that unused extension makes them probe 4x4 GraphicBuffers through gralloc
        #    (rejected), which hangs or crashes device creation. Earlier builder versions
        #    injected the extension into registry sources (and CI caches them), so remove that
        #    injection wherever it is still present and leave the device extension list alone.
        for p in base.glob("**/wgpu-hal-*/src/vulkan/adapter.rs"):
            try:
                p.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                txt = p.read_text()
                cleaned = re.sub(
                    r'(?m)^[ \t]*const ANDROID_HWB_EXT: &std::ffi::CStr = c"VK_ANDROID_external_memory_android_hardware_buffer";\n'
                    r"[ \t]*if self\.supports_extension\(ANDROID_HWB_EXT\) \{\n"
                    r"[ \t]*extensions\.push\(ANDROID_HWB_EXT\);\n"
                    r"[ \t]*\}\n",
                    "",
                    txt,
                )
                if cleaned != txt:
                    p.write_text(cleaned)
                    print(f"  -> removed wgpu-hal android_hardware_buffer extension from {p.name}")
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")

        # 4. Patch egui-winit 0.38.x exhaustive WindowEvent matches for the builder winit's
        # ImeResetCompleted variant (added by patch-winit-ime; upstream 0.38.0/0.38.1 predate it).
        for p in base.glob("**/egui-winit-0.38.*/src/lib.rs"):
            try:
                p.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
                txt = p.read_text()
                if "ImeResetCompleted" in txt:
                    continue
                changed = False
                old_tail = """                EventResponse {
                    repaint: true,
                    consumed: self.egui_ctx.egui_wants_pointer_input(),
                }
            }
        }
    }

    #[cfg(not(target_os = "windows"))]"""
                new_tail = """                EventResponse {
                    repaint: true,
                    consumed: self.egui_ctx.egui_wants_pointer_input(),
                }
            }

            WindowEvent::ImeResetCompleted { .. } => EventResponse {
                repaint: false,
                consumed: false,
            },
        }
    }

    #[cfg(not(target_os = "windows"))]"""
                if old_tail in txt:
                    txt = txt.replace(old_tail, new_tail, 1)
                    changed = True
                old_desc = '        WindowEvent::PanGesture { .. } => "WindowEvent::PanGesture",\n    }\n}'
                new_desc = '        WindowEvent::PanGesture { .. } => "WindowEvent::PanGesture",\n        WindowEvent::ImeResetCompleted { .. } => "WindowEvent::ImeResetCompleted",\n    }\n}'
                if old_desc in txt:
                    txt = txt.replace(old_desc, new_desc, 1)
                    changed = True
                if changed:
                    p.write_text(txt)
                    print(f"  -> patched egui-winit 0.38 ImeResetCompleted arms in {p.name}")
            except Exception as error:
                print(f"  -> best-effort step skipped: {error}")




def install_updater(
    source: Path, target: Path, version: str, api_url: str, page_url: str
) -> None:
    """Install UpdateCheck.java template with builder version and URLs."""
    txt = source.read_text()
    txt = (
        txt.replace("__BUILDER_VERSION__", version)
        .replace("__UPDATE_RELEASE_ENDPOINT__", api_url)
        .replace("__UPDATE_DOWNLOAD_PAGE__", page_url)
        .replace("__UPDATE_API_URL__", api_url)
        .replace("__UPDATE_PAGE_URL__", page_url)
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(txt)


def resolve_app_version(root: Path, app: str) -> str:
    """Resolve upstream app version from Cargo workspace or launcher crate."""
    normalize = lambda value: re.sub(r"[^a-z0-9]", "", value.lower())
    app_key = normalize(app)

    def read_version(path: Path) -> str | None:
        if not path.is_file():
            return None
        try:
            data = tomllib.loads(path.read_text())
        except (OSError, tomllib.TOMLDecodeError) as error:
            print(f"  -> best-effort step skipped: {error}")
            return None
        version = data.get("workspace", {}).get("package", {}).get("version")
        if not version:
            version = data.get("package", {}).get("version")
        return version if isinstance(version, str) and version else None

    for path in (root / "Cargo.toml", root / "apps" / app / "Cargo.toml"):
        version = read_version(path)
        if version:
            return version

    # Variant ids (coiman-tablet/coiman-mobile) resolve through their base crate prefix.
    app_bases = {app_key, app_key.removesuffix("tablet"), app_key.removesuffix("mobile")}
    for path in sorted(root.glob("crates/*/Cargo.toml")):
        try:
            name = tomllib.loads(path.read_text()).get("package", {}).get("name", "")
        except (OSError, tomllib.TOMLDecodeError) as error:
            print(f"  -> best-effort step skipped: {error}")
            continue
        if name and any(normalize(name) == base or normalize(name).startswith(base) for base in app_bases if len(base) > 4):
            version = read_version(path)
            if version:
                return version

    version = read_version(root / "apps" / f"{app}-android" / "Cargo.toml")
    return version or "0.0.0"

def main(argv: list[str] | None = None) -> None:
    if argv is None:
        argv = sys.argv[1:]

    if not argv:
        print(
            "Usage: cargo_patches.py <command> [args...]\n\n"
            "Commands:\n"
            "  patch-crates-io <cargo_toml> <crate_name> <path_rel> [git_url]\n"
            "  patch-arboard <cargo_toml> <src_root>\n"
            "  patch-winit-ime <src_root>\n"
            "  patch-egui-dock <src_root>\n"
            "  patch-subcraft-accesskit <src_root>\n"
            "  patch-egui-wgpu-surface <wgpu_target_dir>\n"
            "  ensure-workspace-deps <src_root> <app>\n"
            "  strip-winit-wayland <src_root>\n"
            "  patch-wgpu-registry [cargo_home]\n"
            "  install-updater <source> <target> <version> <api_url> <page_url>\n"
            "  resolve-version <root> <app>\n",
            file=sys.stderr,
        )
        sys.exit(1)

    cmd = argv[0]
    if cmd == "patch-crates-io":
        if len(argv) < 4:
            raise SystemExit("Usage: patch-crates-io <cargo_toml> <crate_name> <path_rel> [git_url]")
        patch_crates_io(
            Path(argv[1]),
            argv[2],
            argv[3],
            argv[4] if len(argv) > 4 else None,
        )
    elif cmd == "patch-arboard":
        if len(argv) < 3:
            raise SystemExit("Usage: patch-arboard <cargo_toml> <src_root>")
        patch_arboard(Path(argv[1]), Path(argv[2]))
    elif cmd == "patch-winit-ime":
        if len(argv) < 2:
            raise SystemExit("Usage: patch-winit-ime <src_root>")
        patch_winit_ime(Path(argv[1]))
    elif cmd == "patch-egui-dock":
        if len(argv) < 2:
            raise SystemExit("Usage: patch-egui-dock <src_root>")
        patch_egui_dock(Path(argv[1]))
    elif cmd == "patch-subcraft-accesskit":
        if len(argv) < 2:
            raise SystemExit("Usage: patch-subcraft-accesskit <src_root>")
        patch_subcraft_accesskit(Path(argv[1]))
    elif cmd == "patch-egui-wgpu-surface":
        if len(argv) < 2:
            raise SystemExit("Usage: patch-egui-wgpu-surface <wgpu_target_dir>")
        patch_egui_wgpu_surface(Path(argv[1]))
    elif cmd == "ensure-workspace-deps":
        if len(argv) < 3:
            raise SystemExit("Usage: ensure-workspace-deps <src_root> <app>")
        ensure_workspace_dependencies(Path(argv[1]), argv[2])
    elif cmd == "strip-winit-wayland":
        if len(argv) < 2:
            raise SystemExit("Usage: strip-winit-wayland <src_root>")
        strip_winit_wayland(Path(argv[1]))
    elif cmd == "patch-wgpu-registry":
        patch_wgpu_registry(
            Path(argv[1]) if len(argv) > 1 and argv[1] else None,
            argv[2] if len(argv) > 2 else None,
        )
    elif cmd == "patch-craft-libs":
        patch_craft_libs(Path(argv[1]) if len(argv) > 1 else None)
    elif cmd == "install-updater":
        if len(argv) < 6:
            raise SystemExit("Usage: install-updater <source> <target> <version> <api_url> <page_url>")
        install_updater(Path(argv[1]), Path(argv[2]), argv[3], argv[4], argv[5])
    elif cmd == "resolve-version":
        if len(argv) < 3:
            raise SystemExit("Usage: resolve-version <root> <app>")
        print(resolve_app_version(Path(argv[1]), argv[2]))
    else:
        raise SystemExit(f"Unknown command: {cmd}")


if __name__ == "__main__":
    main()

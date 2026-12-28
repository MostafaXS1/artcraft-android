//! The Linux Backend Setup editor inside the RSCode workbench modal editor part
//! (the same modal window Settings uses). First launch opens it when no backend is
//! ready, letting the user choose Termux or install a self-contained proot distro
//! with live progress and log output, then persists the choice through the
//! RSCodeActivity JNI bridge.

use std::sync::{Arc, OnceLock};
use std::time::Duration;

use gpui::{
    AnyElement, ClickEvent, Context, Div, FocusHandle, FontWeight, Image, ImageFormat, MouseButton,
    ObjectFit, Rgba, ScrollHandle, Stateful, Window, div, img, prelude::*, px,
};
use serde_json::Value;

use super::Workbench;
use super::keybindings_editor_view::ModalHeader;
use crate::commands::Outcome;

pub(super) const OPEN_LINUX_BACKEND_SETUP_COMMAND: &str = "rscode.openLinuxBackendSetup";

#[derive(Clone, Copy, PartialEq, Eq)]
enum Page {
    Chooser,
    Distros,
    Progress,
    Success,
    Error,
    /// The Termux checklist: install Termux, allow commands, one paste, file access.
    Termux,
}

/// The Termux checklist as the Activity reports it (`TermuxSetup.snapshot`). Termux is installed
/// by the Activity, so this page only draws the state and forwards button presses.
#[derive(Clone, Default)]
struct TermuxStatus {
    installed: bool,
    version: String,
    permission: bool,
    termux_storage: bool,
    external: bool,
    checking: bool,
    all_files: bool,
    complete: bool,
    in_progress: bool,
    /// "idle", "fetching", "downloading", "needs_sources", "installing" or "failed".
    phase: String,
    detail: String,
    bytes_read: i64,
    bytes_total: i64,
    setup_command: String,
}

impl TermuxStatus {
    fn parse(value: &Value) -> Self {
        let flag = |key: &str| value.get(key).and_then(Value::as_bool).unwrap_or(false);
        let string = |key: &str| value.get(key).and_then(Value::as_str).unwrap_or("").to_owned();
        TermuxStatus {
            installed: flag("installed"),
            version: string("version"),
            permission: flag("permission"),
            termux_storage: flag("termuxStorage"),
            external: flag("external"),
            checking: flag("checking"),
            all_files: flag("allFiles"),
            complete: flag("complete"),
            in_progress: flag("inProgress"),
            phase: string("phase"),
            detail: string("detail"),
            bytes_read: value.get("bytesRead").and_then(Value::as_i64).unwrap_or(0),
            bytes_total: value.get("bytesTotal").and_then(Value::as_i64).unwrap_or(0),
            setup_command: string("setupCommand"),
        }
    }

    fn installing(&self) -> bool {
        matches!(self.phase.as_str(), "fetching" | "downloading" | "installing")
    }

    /// Termux accepts commands from RSCode and can reach shared storage (the one-paste step).
    fn paste_done(&self) -> bool {
        self.external && self.termux_storage
    }
}

#[derive(Clone, Default)]
struct SetupStatus {
    backend: String,
    ready: bool,
    running: bool,
    succeeded: bool,
    failed: bool,
    progress: i32,
    indeterminate: bool,
    active_distro: String,
    phase: String,
    error: String,
    bytes_read: i64,
    bytes_total: i64,
    log: String,
    termux: TermuxStatus,
}

impl SetupStatus {
    fn parse(text: &str) -> Option<Self> {
        let value: Value = serde_json::from_str(text).ok()?;
        let string = |key: &str| value.get(key).and_then(Value::as_str).unwrap_or("").to_owned();
        Some(SetupStatus {
            backend: string("backend"),
            ready: value.get("ready").and_then(Value::as_bool).unwrap_or(false),
            running: value.get("running").and_then(Value::as_bool).unwrap_or(false),
            succeeded: value.get("succeeded").and_then(Value::as_bool).unwrap_or(false),
            failed: value.get("failed").and_then(Value::as_bool).unwrap_or(false),
            progress: value.get("progress").and_then(Value::as_i64).unwrap_or(0) as i32,
            indeterminate: value.get("indeterminate").and_then(Value::as_bool).unwrap_or(false),
            active_distro: string("activeDistro"),
            phase: string("phase"),
            error: string("error"),
            bytes_read: value.get("bytesRead").and_then(Value::as_i64).unwrap_or(0),
            bytes_total: value.get("bytesTotal").and_then(Value::as_i64).unwrap_or(0),
            log: string("log"),
            termux: value.get("termux").map(TermuxStatus::parse).unwrap_or_default(),
        })
    }
}

#[derive(Clone)]
struct DistroInfo {
    id: String,
    name: String,
    badge: String,
    tagline: String,
    description: String,
    size_label: String,
    accent: Rgba,
}

impl DistroInfo {
    fn parse_list(text: &str) -> Vec<DistroInfo> {
        let value: Value = match serde_json::from_str(text) {
            Ok(value) => value,
            Err(_) => return Vec::new(),
        };
        let Some(items) = value.as_array() else { return Vec::new() };
        items
            .iter()
            .filter_map(|item| {
                let id = item.get("id")?.as_str()?.to_owned();
                let rgb = item.get("accent").and_then(Value::as_u64).unwrap_or(0x3794ff) as u32;
                let accent = Rgba {
                    r: ((rgb >> 16) & 0xff) as f32 / 255.,
                    g: ((rgb >> 8) & 0xff) as f32 / 255.,
                    b: (rgb & 0xff) as f32 / 255.,
                    a: 1.,
                };
                Some(DistroInfo {
                    id,
                    name: item.get("name").and_then(Value::as_str).unwrap_or("Linux").to_owned(),
                    badge: item.get("badge").and_then(Value::as_str).unwrap_or("L").to_owned(),
                    tagline: item.get("tagline").and_then(Value::as_str).unwrap_or("").to_owned(),
                    description: item.get("description").and_then(Value::as_str).unwrap_or("").to_owned(),
                    size_label: item.get("sizeLabel").and_then(Value::as_str).unwrap_or("").to_owned(),
                    accent,
                })
            })
            .collect()
    }
}

#[cfg(target_os = "android")]
fn native_status() -> Option<SetupStatus> {
    gpui_platform::rscode_backend_status().and_then(|text| SetupStatus::parse(&text))
}
#[cfg(not(target_os = "android"))]
fn native_status() -> Option<SetupStatus> {
    None
}

#[cfg(target_os = "android")]
fn native_distros() -> Vec<DistroInfo> {
    gpui_platform::rscode_distros().map(|text| DistroInfo::parse_list(&text)).unwrap_or_default()
}
#[cfg(not(target_os = "android"))]
fn native_distros() -> Vec<DistroInfo> {
    Vec::new()
}

#[cfg(target_os = "android")]
fn native_start_install(id: &str) {
    gpui_platform::rscode_start_install(id);
}
#[cfg(not(target_os = "android"))]
fn native_start_install(_id: &str) {}

#[cfg(target_os = "android")]
fn native_select_backend(backend: &str) {
    gpui_platform::rscode_select_backend(backend);
}
#[cfg(not(target_os = "android"))]
fn native_select_backend(_backend: &str) {}

/// Runs one Termux checklist step in the Activity. Termux shares the container installer's JNI
/// entry (`rscodeStartInstall`): "termux" installs it, "termux:<step>" runs a step
/// (begin, allow, files, paste, recheck, fdroid, later, never).
fn native_termux_action(action: &str) {
    native_start_install(&format!("termux:{action}"));
}

pub struct LinuxBackendSetupEditor {
    pub open: bool,
    page: Page,
    selected_distro: Option<String>,
    /// false = Open VSX only (default), true = Visual Studio Marketplace only.
    marketplace_official: bool,
    opt_git: bool,
    opt_python: bool,
    opt_node: bool,
    opt_tools: bool,
    status: SetupStatus,
    distros: Vec<DistroInfo>,
    focus: Option<FocusHandle>,
    part_focus: Option<FocusHandle>,
    scroll: ScrollHandle,
    polling: bool,
    /// Bumped each time a polling task starts; a task whose number is stale exits at its next
    /// tick. `polling` alone cannot tell the old task from the new one when it is reset while a
    /// task still sleeps (closing and reopening the modal, retrying an install).
    poll_generation: u64,
}

impl LinuxBackendSetupEditor {
    pub fn new() -> Self {
        LinuxBackendSetupEditor {
            open: false,
            page: Page::Chooser,
            selected_distro: None,
            marketplace_official: false,
            opt_git: true,
            opt_python: false,
            opt_node: false,
            opt_tools: false,
            status: SetupStatus::default(),
            distros: Vec::new(),
            focus: None,
            part_focus: None,
            scroll: ScrollHandle::new(),
            polling: false,
            poll_generation: 0,
        }
    }

    fn install_spec(&self, distro_id: &str) -> String {
        let mut opts = Vec::new();
        if self.opt_git {
            opts.push("git");
        }
        if self.opt_python {
            opts.push("python");
        }
        if self.opt_node {
            opts.push("node");
        }
        if self.opt_tools {
            opts.push("tools");
        }
        format!("{distro_id}?opt={}", opts.join(","))
    }
}

fn cached_png_image(slot: &OnceLock<Arc<Image>>, bytes: &'static [u8]) -> Arc<Image> {
    slot.get_or_init(|| Arc::new(Image::from_bytes(ImageFormat::Png, bytes.to_vec()))).clone()
}

fn setup_icon_image(key: &str) -> Option<Arc<Image>> {
    static TERMUX: OnceLock<Arc<Image>> = OnceLock::new();
    static PROOT: OnceLock<Arc<Image>> = OnceLock::new();
    static DEBIAN: OnceLock<Arc<Image>> = OnceLock::new();
    static FEDORA: OnceLock<Arc<Image>> = OnceLock::new();
    static ALPINE: OnceLock<Arc<Image>> = OnceLock::new();
    static ARCH: OnceLock<Arc<Image>> = OnceLock::new();
    static UBUNTU: OnceLock<Arc<Image>> = OnceLock::new();
    static MANJARO: OnceLock<Arc<Image>> = OnceLock::new();
    static GENTOO: OnceLock<Arc<Image>> = OnceLock::new();
    match key {
        "termux" => Some(cached_png_image(&TERMUX, include_bytes!("linux_backend_setup_icons/termux.png"))),
        "proot" => Some(cached_png_image(&PROOT, include_bytes!("linux_backend_setup_icons/tux.png"))),
        "debian" => Some(cached_png_image(&DEBIAN, include_bytes!("linux_backend_setup_icons/debian.png"))),
        "fedora" => Some(cached_png_image(&FEDORA, include_bytes!("linux_backend_setup_icons/fedora.png"))),
        "alpine" => Some(cached_png_image(&ALPINE, include_bytes!("linux_backend_setup_icons/alpine.png"))),
        "arch" => Some(cached_png_image(&ARCH, include_bytes!("linux_backend_setup_icons/arch.png"))),
        "ubuntu" => Some(cached_png_image(&UBUNTU, include_bytes!("linux_backend_setup_icons/ubuntu.png"))),
        "manjaro" => Some(cached_png_image(&MANJARO, include_bytes!("linux_backend_setup_icons/manjaro.png"))),
        "gentoo" => Some(cached_png_image(&GENTOO, include_bytes!("linux_backend_setup_icons/gentoo.png"))),
        _ => None,
    }
}

fn backend_label(backend: &str, distros: &[DistroInfo]) -> String {
    if backend == "termux" {
        return "Termux".to_owned();
    }
    if backend == "android" {
        return "Built-in Android shell".to_owned();
    }
    if let Some(id) = backend.strip_prefix("proot:") {
        let name = distros.iter().find(|distro| distro.id.as_str() == id).map_or(id, |distro| distro.name.as_str());
        return format!("Proot • {name}");
    }
    backend.to_owned()
}

fn setup_marketplace_is_official(stores: &Value) -> bool {
    stores.as_array().is_some_and(|entries| {
        entries.iter().any(|entry| {
            entry.get("id").and_then(Value::as_str) == Some("vs-marketplace")
                && entry.get("enabled").and_then(Value::as_bool).unwrap_or(true)
        })
    })
}

fn setup_marketplace_stores(official: bool) -> Value {
    if official {
        serde_json::json!([
            { "id": "open-vsx", "enabled": false },
            { "id": "zed-community", "enabled": false },
            {
                "id": "vs-marketplace",
                "name": "Visual Studio Marketplace",
                "type": "vscode",
                "url": "https://marketplace.visualstudio.com/_apis/public/gallery",
                "verify": "none"
            }
        ])
    } else {
        serde_json::json!([
            { "id": "open-vsx", "enabled": true },
            { "id": "zed-community", "enabled": false }
        ])
    }
}

fn format_bytes(bytes: i64) -> String {
    if bytes < 1024 {
        format!("{bytes} B")
    } else if bytes < 1024 * 1024 {
        format!("{:.1} KB", bytes as f64 / 1024.)
    } else {
        format!("{:.1} MB", bytes as f64 / (1024. * 1024.))
    }
}

impl Workbench {
    pub(super) fn register_linux_backend_setup_commands(&mut self) {
        self.commands.register(OPEN_LINUX_BACKEND_SETUP_COMMAND, |workbench, _, window, cx| {
            workbench.open_linux_backend_setup_editor(window, cx);
            Outcome::done()
        });
    }

    /// On Android first launch (or after uninstalling a container) open the setup modal inside
    /// the workbench, like Settings, instead of showing a separate activity window.
    pub(crate) fn open_linux_backend_setup_if_needed(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        let status = native_status().unwrap_or_default();
        if status.ready {
            return;
        }
        self.open_linux_backend_setup_editor(window, cx);
    }

    pub(super) fn open_linux_backend_setup_editor(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        self.open_preferences_editor(super::modal_editor_group::LINUX_BACKEND_SETUP_EDITOR_PATH, window, cx);
        let status = native_status().unwrap_or_default();
        let distros = native_distros();
        let opening = !self.linux_backend_setup.open;
        if self.linux_backend_setup.distros.is_empty() && !distros.is_empty() {
            self.linux_backend_setup.distros = distros;
        }
        if opening {
            self.linux_backend_setup.open = true;
            self.linux_backend_setup.focus = Some(cx.focus_handle());
            self.linux_backend_setup.part_focus = Some(cx.focus_handle());
            self.linux_backend_setup.scroll = ScrollHandle::new();
            self.linux_backend_setup.selected_distro = None;
            self.linux_backend_setup.polling = false;
        }
        self.linux_backend_setup.status = status.clone();
        if self.linux_backend_setup.selected_distro.is_none() {
            if !status.active_distro.is_empty() {
                self.linux_backend_setup.selected_distro = Some(status.active_distro.clone());
            } else if let Some(id) = status.backend.strip_prefix("proot:") {
                self.linux_backend_setup.selected_distro = Some(id.to_owned());
            }
        }
        self.linux_backend_setup.marketplace_official =
            setup_marketplace_is_official(&self.setting("extensions.stores"));
        let has_user_stores = {
            let settings = self.settings.lock().unwrap();
            let inspected = settings.configuration.inspect(
                "extensions.stores",
                &config::configuration::Overrides::default(),
            );
            inspected.user_local.value.or(inspected.application.value).is_some()
        };
        if opening {
            self.linux_backend_setup.page = if status.running {
                Page::Progress
            } else if status.backend == "termux" && status.termux.in_progress && !status.termux.complete {
                // An unfinished checklist (also after Android killed RSCode in Termux) comes back
                // on its page; this must precede the proot-success branch, whose flag outlives it.
                Page::Termux
            } else if status.succeeded && !status.ready {
                let id = if !status.active_distro.is_empty() {
                    status.active_distro.clone()
                } else {
                    self.linux_backend_setup.selected_distro.clone().unwrap_or_default()
                };
                if !id.is_empty() {
                    let backend = format!("proot:{id}");
                    native_select_backend(&backend);
                    self.linux_backend_setup.selected_distro = Some(id);
                    self.linux_backend_setup.status.backend = backend;
                    self.linux_backend_setup.status.ready = true;
                }
                Page::Success
            } else {
                Page::Chooser
            };
        }
        let focus = self.linux_backend_setup.focus.clone().expect("the setup editor is open");
        window.focus(&focus, cx);
        if matches!(self.linux_backend_setup.page, Page::Progress | Page::Termux) {
            self.start_linux_backend_setup_polling(window, cx);
        }
        cx.notify();
        if opening && !has_user_stores && self.stores.lock().is_none() {
            // Make "only Open VSX" the explicit default for users who never changed the
            // store list; an existing user choice (including the official marketplace) is kept.
            self.write_setup_marketplace_mode(false, cx);
        }
    }

    pub(super) fn focus_linux_backend_setup_editor(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        if let Some(focus) = self.linux_backend_setup.focus.clone() {
            window.focus(&focus, cx);
            cx.notify();
        }
    }

    pub(super) fn linux_backend_setup_editor_focused(&self, window: &Window) -> bool {
        let editor = &self.linux_backend_setup;
        editor.open
            && [editor.focus.as_ref(), editor.part_focus.as_ref()]
                .into_iter()
                .flatten()
                .any(|focus| focus.is_focused(window))
    }

    pub(super) fn dispose_linux_backend_setup_editor(&mut self, cx: &mut Context<Self>) {
        self.linux_backend_setup.open = false;
        if !self.linux_backend_setup.status.running {
            self.linux_backend_setup.polling = false;
        }
        // Closing the modal is the user's choice to leave the checklist; only an app kill keeps
        // it "in progress" so it comes back on the next start.
        if self.linux_backend_setup.page == Page::Termux {
            native_termux_action("later");
        }
        cx.notify();
    }

    /// Selects Termux and, unless it is already fully set up, shows its checklist page.
    fn choose_termux(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        // Mark the checklist in progress before the backend changes, so nothing reacting to the
        // new backend (the broker's status refresh) treats the user as outside the checklist.
        native_termux_action("begin");
        self.apply_linux_backend_choice("termux", window, cx);
        // Without the Android bridge (desktop builds) there is nothing to set up.
        let termux = native_status()
            .map(|status| status.termux)
            .unwrap_or_else(|| TermuxStatus { complete: true, ..TermuxStatus::default() });
        if termux.complete {
            self.close_modal_editor(window, cx);
        } else {
            self.linux_backend_setup.status.termux = termux;
            self.linux_backend_setup.page = Page::Termux;
            self.linux_backend_setup.scroll = ScrollHandle::new();
            self.start_linux_backend_setup_polling(window, cx);
        }
        cx.notify();
    }

    /// Selects the built-in Android shell: nothing to download or set up (the shell is Android's
    /// own, and git, ripgrep and fastfetch ship in the APK), so the modal closes at once.
    fn choose_android(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        self.apply_linux_backend_choice("android", window, cx);
        self.close_modal_editor(window, cx);
        cx.notify();
    }

    fn apply_linux_backend_choice(&mut self, backend: &str, window: &mut Window, cx: &mut Context<Self>) {
        native_select_backend(backend);
        self.linux_backend_setup.status.backend = backend.to_owned();
        self.linux_backend_setup.status.ready = true;
        // The extension host's Android exec bridge reads the backend when it boots; restart it
        // so proot-routed extension binaries use the selected container immediately.
        let _ = self.execute_command("workbench.action.restartExtensionHost", Vec::new(), window, cx);
    }

    fn start_linux_backend_setup_polling(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        if self.linux_backend_setup.polling {
            return;
        }
        self.linux_backend_setup.polling = true;
        self.linux_backend_setup.poll_generation += 1;
        let generation = self.linux_backend_setup.poll_generation;
        cx.spawn_in(window, async move |workbench, cx| {
            loop {
                cx.background_executor().timer(Duration::from_millis(180)).await;
                let raw = {
                    #[cfg(target_os = "android")]
                    {
                        gpui_platform::rscode_backend_status()
                    }
                    #[cfg(not(target_os = "android"))]
                    {
                        None
                    }
                };
                let keep = workbench
                    .update_in(cx, |workbench, window, cx| {
                        // A newer task took over: leave its state alone and stop.
                        if workbench.linux_backend_setup.poll_generation != generation {
                            return false;
                        }
                        workbench.apply_linux_backend_setup_status(raw, window, cx)
                    })
                    .unwrap_or(false);
                if !keep {
                    break;
                }
            }
        })
        .detach();
    }

    fn apply_linux_backend_setup_status(&mut self, raw: Option<String>, window: &mut Window, cx: &mut Context<Self>) -> bool {
        let Some(status) = raw.as_deref().and_then(SetupStatus::parse) else {
            return self.linux_backend_setup.polling;
        };
        self.linux_backend_setup.status = status.clone();
        if self.linux_backend_setup.selected_distro.is_none() && !status.active_distro.is_empty() {
            self.linux_backend_setup.selected_distro = Some(status.active_distro.clone());
        }
        if self.linux_backend_setup.page == Page::Termux {
            // The checklist redraws from the fresh state; keep polling while it is on screen.
            if !self.linux_backend_setup.open {
                self.linux_backend_setup.polling = false;
                return false;
            }
            cx.notify();
            return true;
        }
        if self.linux_backend_setup.page != Page::Progress {
            self.linux_backend_setup.polling = false;
            return false;
        }
        if status.failed {
            self.linux_backend_setup.page = Page::Error;
            self.linux_backend_setup.polling = false;
            cx.notify();
            return false;
        }
        if status.succeeded {
            let id = if !status.active_distro.is_empty() {
                status.active_distro.clone()
            } else {
                self.linux_backend_setup.selected_distro.clone().unwrap_or_default()
            };
            if !id.is_empty() {
                self.linux_backend_setup.selected_distro = Some(id.clone());
                self.apply_linux_backend_choice(&format!("proot:{id}"), window, cx);
            }
            self.linux_backend_setup.page = Page::Success;
            self.linux_backend_setup.polling = false;
            cx.notify();
            return false;
        }
        if !status.running {
            self.linux_backend_setup.page = Page::Error;
            if self.linux_backend_setup.status.error.is_empty() {
                self.linux_backend_setup.status.error = "The installation stopped unexpectedly.".to_owned();
            }
            self.linux_backend_setup.polling = false;
            cx.notify();
            return false;
        }
        cx.notify();
        true
    }

    pub(super) fn linux_backend_setup_editor_widget(&mut self, window: &mut Window, cx: &mut Context<Self>) -> AnyElement {
        let header = ModalHeader { icon: "server", title: "Linux Backend Setup", json_title: "", json_command: "", json_args: Vec::new(), resource: None, args: Vec::new() };
        let focus = self.linux_backend_setup.focus.clone().expect("the setup editor is open");
        self.modal_editor_part(header, &focus, window, cx, |workbench, _, _, window, cx| workbench.linux_backend_setup_editor_part(window, cx).1)
    }

    pub(super) fn linux_backend_setup_editor_part(&mut self, window: &mut Window, cx: &mut Context<Self>) -> (FocusHandle, AnyElement) {
        let focus = self.linux_backend_setup.focus.clone().expect("the setup editor is open");
        let part_focus = self.linux_backend_setup.part_focus.clone().expect("the setup editor is open");
        let body = self.linux_backend_setup_body(window, cx);
        let root = div()
            .id("linux-backend-setup-editor")
            .debug_selector(|| "linux-backend-setup-editor".into())
            .track_focus(&focus)
            .flex_1()
            .min_h_0()
            .flex()
            .flex_col()
            .text_size(px(13.))
            .line_height(px(18.))
            .text_color(self.color("foreground"))
            .child(body)
            .into_any_element();
        (part_focus, root)
    }

    fn linux_backend_setup_body(&mut self, _window: &mut Window, cx: &mut Context<Self>) -> Stateful<Div> {
        let page = self.linux_backend_setup.page;
        let mut content = div()
            .flex()
            .flex_col()
            .w_full()
            .max_w(px(760.))
            .mx_auto()
            .px(px(24.))
            .pt(px(18.))
            .pb(px(24.));
        content = match page {
            Page::Chooser => self.linux_backend_setup_chooser(content, cx),
            Page::Distros => self.linux_backend_setup_distros(content, cx),
            Page::Progress => self.linux_backend_setup_progress(content),
            Page::Success => self.linux_backend_setup_success(content, cx),
            Page::Error => self.linux_backend_setup_error(content, cx),
            Page::Termux => self.linux_backend_setup_termux(content, cx),
        };
        let content = div().id("linux-backend-setup-content").child(content);
        self.dom_scrollable("linux-backend-setup-scroll", Some(&self.linux_backend_setup.scroll), content, cx)
            .flex_1()
            .min_h_0()
    }

    fn setup_option_card(
        &self,
        id: (&'static str, usize),
        icon_key: &str,
        badge: &str,
        accent: Rgba,
        title: &str,
        tag: Option<&str>,
        description: &str,
        trailing: &str,
        selected: bool,
        hover: Rgba,
        border: Rgba,
        fg: Rgba,
        muted: Rgba,
        badge_bg: Rgba,
        badge_fg: Rgba,
        cx: &mut Context<Workbench>,
        on_click: impl Fn(&mut Workbench, &mut Window, &mut Context<Workbench>) + 'static,
    ) -> Stateful<Div> {
        let card_bg = if selected {
            Rgba { a: 0.15, ..accent }
        } else {
            self.theme.color("editorWidget.background").unwrap_or_else(|| self.color("editor.background"))
        };
        let border_color = if selected { accent } else { border };
        let (icon_bg, icon_border) = match icon_key {
            "termux" => (
                Rgba { r: 0.0, g: 0.0, b: 0.0, a: 1.0 },
                Rgba { r: 0.28, g: 0.28, b: 0.30, a: 1.0 },
            ),
            "proot" => (
                Rgba { r: 0.98, g: 0.80, b: 0.08, a: 1.0 },
                Rgba { r: 0.85, g: 0.64, b: 0.02, a: 1.0 },
            ),
            _ => (Rgba { a: 0.16, ..accent }, Rgba { a: 0.55, ..accent }),
        };
        let mut icon = div()
            .w(px(36.))
            .h(px(36.))
            .flex_none()
            .flex()
            .items_center()
            .justify_center()
            .rounded(px(4.))
            .border_1()
            .border_color(icon_border)
            .bg(icon_bg)
            .text_color(accent)
            .text_size(px(13.))
            .font_weight(FontWeight::BOLD);
        if let Some(image) = setup_icon_image(icon_key) {
            let image_el = img(image).size(px(26.)).object_fit(ObjectFit::Contain);
            icon = icon.child(if icon_key == "termux" { image_el.rounded(px(5.)) } else { image_el });
        } else {
            icon = icon.child(badge.to_owned());
        }
        let body = div()
            .flex()
            .flex_col()
            .flex_1()
            .min_w_0()
            .ml(px(12.))
            .child(
                div()
                    .flex()
                    .items_center()
                    .child(div().font_weight(FontWeight::SEMIBOLD).text_color(fg).child(title.to_owned()))
                    .when_some(tag, |row, tag| {
                        row.child(
                            div()
                                .ml(px(8.))
                                .px(px(6.))
                                .py(px(1.))
                                .rounded(px(3.))
                                .bg(badge_bg)
                                .text_color(badge_fg)
                                .text_size(px(9.5))
                                .font_weight(FontWeight::MEDIUM)
                                .child(tag.to_owned()),
                        )
                    }),
            )
            .child(div().mt(px(3.)).text_color(muted).text_size(px(11.5)).line_height(px(16.)).child(description.to_owned()));
        let tail = div()
            .ml(px(10.))
            .flex_none()
            .text_color(if selected { accent } else { muted })
            .text_size(px(18.))
            .child(trailing.to_owned());
        div()
            .id(id)
            .w_full()
            .px(px(13.))
            .py(px(10.))
            .rounded(px(5.))
            .border_1()
            .border_color(border_color)
            .bg(card_bg)
            .cursor_pointer()
            .when(!selected, |card| card.hover(move |card| card.bg(hover)))
            .on_mouse_down(MouseButton::Left, |_, _, cx| cx.stop_propagation())
            .on_click(cx.listener(move |workbench, _: &ClickEvent, window, cx| on_click(workbench, window, cx)))
            .flex()
            .items_center()
            .child(icon)
            .child(body)
            .child(tail)
    }

    fn setup_radio_row(
        &self,
        id: &'static str,
        title: &str,
        detail: &str,
        selected: bool,
        cx: &mut Context<Self>,
        on_click: impl Fn(&mut Workbench, &mut Context<Workbench>) + 'static,
    ) -> Stateful<Div> {
        let fg = self.color("foreground");
        let muted = self.color("descriptionForeground");
        let accent = self.color("focusBorder");
        let border = self.theme.color("editorWidget.border").or_else(|| self.theme.color("button.border")).unwrap_or(muted);
        let panel = self.theme.color("editorWidget.background").unwrap_or(self.color("editor.background"));
        let hover = self.color("list.hoverBackground");
        let check_bg = if selected { accent } else { panel };
        let check_border = if selected { accent } else { border };
        div()
            .id((id, 0usize))
            .w_full()
            .px(px(12.))
            .py(px(9.))
            .rounded(px(5.))
            .border_1()
            .border_color(if selected { accent } else { border })
            .bg(panel)
            .cursor_pointer()
            .hover(|el| el.bg(hover))
            .on_mouse_down(MouseButton::Left, |_, _, cx| cx.stop_propagation())
            .on_click(cx.listener(move |workbench, _: &ClickEvent, _window, cx| {
                on_click(workbench, cx);
                cx.notify();
            }))
            .flex()
            .items_center()
            .gap(px(10.))
            .child(
                div()
                    .w(px(18.))
                    .h(px(18.))
                    .flex_none()
                    .rounded(px(9.))
                    .border_1()
                    .border_color(check_border)
                    .bg(check_bg)
                    .flex()
                    .items_center()
                    .justify_center()
                    .text_size(px(10.))
                    .font_weight(FontWeight::BOLD)
                    .text_color(Rgba { r: 1., g: 1., b: 1., a: 1. })
                    .child(if selected { "✓" } else { "" }),
            )
            .child(
                div()
                    .flex_1()
                    .min_w_0()
                    .flex()
                    .flex_col()
                    .child(div().text_size(px(12.5)).font_weight(FontWeight::SEMIBOLD).text_color(fg).child(title.to_owned()))
                    .child(div().mt(px(2.)).text_size(px(11.)).line_height(px(15.)).text_color(muted).child(detail.to_owned())),
            )
    }

    fn linux_backend_setup_marketplace_section(&self, cx: &mut Context<Self>) -> Div {
        let muted = self.color("descriptionForeground");
        let official = self.linux_backend_setup.marketplace_official;
        div()
            .mt(px(16.))
            .child(div().text_size(px(10.)).font_weight(FontWeight::SEMIBOLD).text_color(muted).child("EXTENSION MARKETPLACE"))
            .child(
                div()
                    .mt(px(4.))
                    .text_color(muted)
                    .text_size(px(11.5))
                    .line_height(px(16.))
                    .child("Choose the only extension store RSCode searches and installs from. Open VSX is the default."),
            )
            .child(
                div()
                    .mt(px(8.))
                    .flex()
                    .flex_col()
                    .gap(px(6.))
                    .child(self.setup_radio_row(
                        "setup-marketplace-openvsx",
                        "Open VSX (default)",
                        "Open source marketplace with gallery signature verification.",
                        !official,
                        cx,
                        |workbench, cx| workbench.write_setup_marketplace_mode(false, cx),
                    ))
                    .child(self.setup_radio_row(
                        "setup-marketplace-official",
                        "Visual Studio Marketplace",
                        "Microsoft's official marketplace. Installs with verify: none because it does not serve Open VSX signatures.",
                        official,
                        cx,
                        |workbench, cx| workbench.write_setup_marketplace_mode(true, cx),
                    )),
            )
    }

    fn write_setup_marketplace_mode(&mut self, official: bool, cx: &mut Context<Self>) {
        let before = self.model_creation_options();
        let value = setup_marketplace_stores(official);
        let result = {
            let mut settings = self.settings.lock().unwrap();
            settings.update_value(
                "extensions.stores",
                Some(&value),
                config::service::Target::User,
                None,
                &[],
            )
        };
        match result {
            Ok(change) if !change.is_empty() => self.configuration_changed(&change, before, cx),
            Ok(_) => {}
            Err(error) => eprintln!("writing extensions.stores: {error}"),
        }
        self.linux_backend_setup.marketplace_official = official;
        cx.notify();
    }

    fn setup_button(
        &self,
        id: (&'static str, usize),
        label: &str,
        primary: bool,
        enabled: bool,
        cx: &mut Context<Workbench>,
        run: impl Fn(&mut Workbench, &mut Window, &mut Context<Workbench>) + 'static,
    ) -> Stateful<Div> {
        let (background, foreground, hover, border_key) = match primary {
            true => ("button.background", "button.foreground", "button.hoverBackground", "button.border"),
            false => ("button.secondaryBackground", "button.secondaryForeground", "button.secondaryHoverBackground", "button.secondaryBorder"),
        };
        let bg = self.color(background);
        let fg = self.color(foreground);
        let hover = self.color(hover);
        let border = self.theme.color(border_key).unwrap_or(bg);
        div()
            .id(id)
            .h(px(28.))
            .px(px(12.))
            .rounded(px(4.))
            .flex()
            .items_center()
            .justify_center()
            .bg(bg)
            .text_color(fg)
            .border_1()
            .border_color(border)
            .when(!enabled, |button| button.opacity(0.45).on_mouse_down(MouseButton::Left, |_, _, cx| cx.stop_propagation()))
            .when(enabled, |button| {
                button
                    .cursor_pointer()
                    .hover(move |button| button.bg(hover))
                    .on_mouse_down(MouseButton::Left, |_, _, cx| cx.stop_propagation())
                    .on_click(cx.listener(move |workbench, _: &ClickEvent, window, cx| run(workbench, window, cx)))
            })
            .child(label.to_owned())
    }

    fn setup_text_button(
        &self,
        id: (&'static str, usize),
        label: &str,
        cx: &mut Context<Workbench>,
        run: impl Fn(&mut Workbench, &mut Window, &mut Context<Workbench>) + 'static,
    ) -> Stateful<Div> {
        let link = self.color("textLink.foreground");
        let active = self.color("textLink.activeForeground");
        div()
            .id(id)
            .px(px(4.))
            .py(px(6.))
            .rounded(px(3.))
            .cursor_pointer()
            .text_color(link)
            .hover(move |style| style.text_color(active).underline())
            .on_mouse_down(MouseButton::Left, |_, _, cx| cx.stop_propagation())
            .on_click(cx.listener(move |workbench, _: &ClickEvent, window, cx| run(workbench, window, cx)))
            .child(label.to_owned())
    }

    fn setup_heading(&self, content: Div, title: &str, subtitle: &str) -> Div {
        let muted = self.color("descriptionForeground");
        content
            .child(div().text_size(px(22.)).font_weight(FontWeight::SEMIBOLD).line_height(px(28.)).child(title.to_owned()))
            .child(div().mt(px(6.)).text_color(muted).line_height(px(19.)).child(subtitle.to_owned()))
    }

    fn linux_backend_setup_chooser(&mut self, content: Div, cx: &mut Context<Self>) -> Div {
        let fg = self.color("foreground");
        let muted = self.color("descriptionForeground");
        let border = self.theme.color("editorWidget.border").or_else(|| self.theme.color("button.border")).unwrap_or(muted);
        let hover = self.color("list.hoverBackground");
        let link = self.color("textLink.foreground");
        let badge_bg = self.color("badge.background");
        let badge_fg = self.color("badge.foreground");
        let panel = self.theme.color("editorWidget.background").unwrap_or(self.color("editor.background"));
        let success = self.theme.color("testing.iconPassed").or_else(|| self.theme.color("terminal.ansiGreen")).unwrap_or(link);
        let current_label = {
            let editor = &self.linux_backend_setup;
            if editor.status.ready && !editor.status.backend.is_empty() {
                Some(backend_label(&editor.status.backend, &editor.distros))
            } else {
                None
            }
        };
        let mut content = self.setup_heading(
            content,
            "Choose your Linux backend",
            "Select how Git, the terminal, and language tools should run on this device.",
        );
        if let Some(label) = current_label {
            content = content.child(
                div()
                    .mt(px(10.))
                    .px(px(10.))
                    .py(px(5.))
                    .rounded(px(4.))
                    .bg(badge_bg)
                    .text_color(badge_fg)
                    .text_size(px(11.5))
                    .child(format!("Current backend: {label}")),
            );
        }
        let termux_card = self.setup_option_card(
            ("setup-termux-card", 0),
            "termux",
            ">_",
            success,
            "Termux",
            Some("EXISTING APP"),
            "Connect to the Termux app for Git, the terminal, Python, Node.js and language servers. Lightweight when Termux is already installed; RSCode can install it for you.",
            "›",
            false,
            hover,
            border,
            fg,
            muted,
            badge_bg,
            badge_fg,
            cx,
            move |workbench, window, cx| workbench.choose_termux(window, cx),
        );
        let proot_card = self.setup_option_card(
            ("setup-proot-card", 0),
            "proot",
            "PR",
            link,
            "Built-in Proot",
            Some("STANDALONE"),
            "Install a self-contained Linux container inside RSCode with Git, curl, Python, Node.js and other essentials. No Termux needed.",
            "›",
            false,
            hover,
            border,
            fg,
            muted,
            badge_bg,
            badge_fg,
            cx,
            move |workbench, _window, cx| {
                workbench.linux_backend_setup.page = Page::Distros;
                workbench.linux_backend_setup.selected_distro = None;
                workbench.linux_backend_setup.scroll = ScrollHandle::new();
                cx.notify();
            },
        );
        let android_card = self.setup_option_card(
            ("setup-android-card", 0),
            "android",
            "SH",
            muted,
            "Built-in Android shell",
            Some("NO DOWNLOAD"),
            "Use Android's own shell with Git, ripgrep and fastfetch included. Nothing to install; Python, Node.js and language servers need Termux or a container.",
            "›",
            false,
            hover,
            border,
            fg,
            muted,
            badge_bg,
            badge_fg,
            cx,
            move |workbench, window, cx| workbench.choose_android(window, cx),
        );
        content
            .child(div().mt(px(20.)).text_size(px(10.)).font_weight(FontWeight::SEMIBOLD).text_color(muted).child("BACKEND"))
            .child(div().mt(px(8.)).flex().flex_col().gap(px(8.)).child(termux_card).child(proot_card).child(android_card))
            .child(
                div()
                    .mt(px(14.))
                    .px(px(11.))
                    .py(px(9.))
                    .rounded(px(4.))
                    .border_1()
                    .border_color(border)
                    .bg(panel)
                    .text_color(muted)
                    .text_size(px(11.5))
                    .line_height(px(17.))
                    .child("Projects stay in shared storage. The backend only supplies the Linux tools RSCode runs. You can change this later from the Command Palette (RSCode: Linux Backend Setup)."),
            )
            .child(self.linux_backend_setup_marketplace_section(cx))
    }

    fn linux_backend_setup_distros(&mut self, content: Div, cx: &mut Context<Self>) -> Div {
        let fg = self.color("foreground");
        let muted = self.color("descriptionForeground");
        let border = self.theme.color("editorWidget.border").or_else(|| self.theme.color("button.border")).unwrap_or(muted);
        let hover = self.color("list.hoverBackground");
        let badge_bg = self.color("badge.background");
        let badge_fg = self.color("badge.foreground");
        let distros = self.linux_backend_setup.distros.clone();
        let selected = self.linux_backend_setup.selected_distro.clone();
        let mut cards = div().flex().flex_col().gap(px(8.));
        for (index, distro) in distros.iter().enumerate() {
            let selected_now = selected.as_deref() == Some(distro.id.as_str());
            let id = distro.id.clone();
            let description = format!("{} {}", distro.description, distro.tagline);
            let card = self.setup_option_card(
                ("setup-distro-card", index),
                &distro.id,
                &distro.badge,
                distro.accent,
                &distro.name,
                Some(distro.size_label.as_str()),
                &description,
                if selected_now { "✓" } else { "" },
                selected_now,
                hover,
                border,
                fg,
                muted,
                badge_bg,
                badge_fg,
                cx,
                move |workbench, _window, cx| {
                    workbench.linux_backend_setup.selected_distro = Some(id.clone());
                    cx.notify();
                },
            );
            cards = cards.child(card);
        }
        let chosen = selected.as_deref().and_then(|id| distros.iter().find(|distro| distro.id.as_str() == id)).map(|distro| (distro.id.clone(), distro.name.clone()));
        let install_label = match &chosen {
            Some((_, name)) => format!("Install {name}"),
            None => "Select a distribution".to_owned(),
        };
        let install_id = chosen.as_ref().map(|(id, _)| id.clone());
        let enabled = install_id.is_some();
        let accent = self.color("focusBorder");
        let panel = self.theme.color("editorWidget.background").unwrap_or(self.color("editor.background"));
        let runtime_option = |id: &'static str, title: &'static str, detail: &'static str, checked: bool, on_toggle: Box<dyn Fn(&mut Workbench, &mut Context<Workbench>)>| {
            let check_bg = if checked { accent } else { panel };
            let check_border = if checked { accent } else { border };
            div()
                .id(id)
                .w_full()
                .px(px(12.))
                .py(px(9.))
                .rounded(px(5.))
                .border_1()
                .border_color(if checked { accent } else { border })
                .bg(panel)
                .cursor_pointer()
                .hover(|el| el.bg(hover))
                .on_mouse_down(MouseButton::Left, cx.listener(move |workbench, _, _, cx| {
                    on_toggle(workbench, cx);
                    cx.notify();
                }))
                .flex()
                .items_center()
                .gap(px(10.))
                .child(
                    div()
                        .w(px(18.))
                        .h(px(18.))
                        .flex_none()
                        .rounded(px(4.))
                        .border_1()
                        .border_color(check_border)
                        .bg(check_bg)
                        .flex()
                        .items_center()
                        .justify_center()
                        .text_size(px(11.5))
                        .font_weight(FontWeight::BOLD)
                        .text_color(Rgba { r: 1., g: 1., b: 1., a: 1. })
                        .child(if checked { "✓" } else { "" }),
                )
                .child(
                    div()
                        .flex_1()
                        .min_w_0()
                        .flex()
                        .flex_col()
                        .child(div().text_size(px(12.5)).font_weight(FontWeight::SEMIBOLD).text_color(fg).child(title))
                        .child(div().text_size(px(11.)).text_color(muted).child(detail)),
                )
        };
        let runtimes = div()
            .flex()
            .flex_col()
            .gap(px(6.))
            .child(runtime_option(
                "setup-opt-git",
                "Git",
                "Version control and repository cloning (~15-30 MB)",
                self.linux_backend_setup.opt_git,
                Box::new(|w, _| w.linux_backend_setup.opt_git = !w.linux_backend_setup.opt_git),
            ))
            .child(runtime_option(
                "setup-opt-python",
                "Python & pip",
                "Optional Python 3 runtime and pip package manager (~120+ MB)",
                self.linux_backend_setup.opt_python,
                Box::new(|w, _| w.linux_backend_setup.opt_python = !w.linux_backend_setup.opt_python),
            ))
            .child(runtime_option(
                "setup-opt-node",
                "Node.js & npm",
                "Optional Node.js runtime and npm package manager (~150+ MB)",
                self.linux_backend_setup.opt_node,
                Box::new(|w, _| w.linux_backend_setup.opt_node = !w.linux_backend_setup.opt_node),
            ))
            .child(runtime_option(
                "setup-opt-tools",
                "Search & CLI utilities",
                "ripgrep, wget, nano, unzip and zip archives (~25-40 MB)",
                self.linux_backend_setup.opt_tools,
                Box::new(|w, _| w.linux_backend_setup.opt_tools = !w.linux_backend_setup.opt_tools),
            ));
        let install_button = self.setup_button(
            ("setup-install-button", 0),
            &install_label,
            true,
            enabled,
            cx,
            move |workbench, window, cx| {
                let Some(id) = install_id.as_deref() else { return };
                let spec = workbench.linux_backend_setup.install_spec(id);
                native_start_install(&spec);
                workbench.linux_backend_setup.selected_distro = Some(id.to_owned());
                workbench.linux_backend_setup.page = Page::Progress;
                workbench.linux_backend_setup.polling = false;
                workbench.linux_backend_setup.scroll = ScrollHandle::new();
                workbench.start_linux_backend_setup_polling(window, cx);
                cx.notify();
            },
        );
        let back = self.setup_text_button(("setup-back", 0), "←  Back", cx, move |workbench, _window, cx| {
            workbench.linux_backend_setup.page = Page::Chooser;
            cx.notify();
        });
        let use_termux = self.setup_text_button(("setup-use-termux", 0), "Use Termux instead", cx, move |workbench, window, cx| {
            workbench.choose_termux(window, cx);
        });
        content
            .child(div().mb(px(6.)).child(back))
            .child(div().text_size(px(22.)).font_weight(FontWeight::SEMIBOLD).line_height(px(28.)).child("Select a Linux distribution"))
            .child(div().mt(px(6.)).text_color(muted).line_height(px(19.)).child("RSCode downloads the base image, sets up the rscode user with curl/sudo, and installs only the optional tools you select below."))
            .child(div().mt(px(18.)).text_size(px(10.)).font_weight(FontWeight::SEMIBOLD).text_color(muted).child("DISTRIBUTIONS"))
            .child(div().mt(px(8.)).child(cards))
            .child(div().mt(px(16.)).text_size(px(10.)).font_weight(FontWeight::SEMIBOLD).text_color(muted).child("OPTIONAL RUNTIMES & TOOLS"))
            .child(div().mt(px(8.)).child(runtimes))
            .child(self.linux_backend_setup_marketplace_section(cx))
            .child(div().mt(px(14.)).flex().items_center().gap(px(8.)).child(install_button).child(use_termux))
    }

    fn linux_backend_setup_progress(&mut self, content: Div) -> Div {
        let status = self.linux_backend_setup.status.clone();
        let selected = self.linux_backend_setup.selected_distro.clone().unwrap_or_default();
        let name = self
            .linux_backend_setup
            .distros
            .iter()
            .find(|distro| distro.id.as_str() == selected.as_str() || distro.id.as_str() == status.active_distro.as_str())
            .map(|distro| distro.name.clone())
            .unwrap_or_else(|| if selected.is_empty() { "Linux".to_owned() } else { selected.clone() });
        let muted = self.color("descriptionForeground");
        let fg = self.color("foreground");
        let border = self.theme.color("editorWidget.border").or_else(|| self.theme.color("panel.border")).unwrap_or(muted);
        let panel = self.theme.color("editorWidget.background").unwrap_or(self.color("editor.background"));
        let progress_color = self.color("progressBar.background");
        let track = self.theme.color("editorWidget.border").unwrap_or(border);
        let phase = if status.phase.is_empty() { "Working…".to_owned() } else { status.phase.clone() };
        let fraction = if status.indeterminate {
            0.35
        } else {
            (status.progress as f32 / 100.).clamp(0.02, 1.)
        };
        let bytes = if status.bytes_total > 0 && status.phase.starts_with("Downloading") {
            format!("{} / {}", format_bytes(status.bytes_read), format_bytes(status.bytes_total))
        } else {
            String::new()
        };
        let bar = div()
            .w_full()
            .h(px(5.))
            .rounded(px(3.))
            .overflow_hidden()
            .bg(track)
            .child(div().h_full().w(gpui::relative(fraction)).bg(progress_color));
        content
            .child(div().text_size(px(22.)).font_weight(FontWeight::SEMIBOLD).line_height(px(28.)).child(format!("Setting up {name}")))
            .child(div().mt(px(6.)).text_color(muted).line_height(px(19.)).child(phase))
            .child(
                div()
                    .mt(px(16.))
                    .w_full()
                    .rounded(px(5.))
                    .border_1()
                    .border_color(border)
                    .bg(panel)
                    .px(px(13.))
                    .py(px(11.))
                    .child(
                        div()
                            .flex()
                            .items_center()
                            .child(div().text_size(px(14.)).font_weight(FontWeight::SEMIBOLD).text_color(fg).child(if status.indeterminate { "•••".to_owned() } else { format!("{}%", status.progress) }))
                            .child(div().flex_1().text_size(px(11.)).text_color(muted).text_right().child(bytes)),
                    )
                    .child(div().mt(px(9.)).child(bar)),
            )
            .child(div().mt(px(14.)).text_size(px(10.)).font_weight(FontWeight::SEMIBOLD).text_color(muted).child("INSTALL LOG"))
            .child(self.setup_log_box(&status.log, 10))
            .child(div().mt(px(10.)).text_size(px(11.5)).text_color(muted).child("Keep RSCode open while the container is installed. This only happens once."))
    }

    fn linux_backend_setup_success(&mut self, content: Div, cx: &mut Context<Self>) -> Div {
        let selected = self.linux_backend_setup.selected_distro.clone().unwrap_or_default();
        let name = self
            .linux_backend_setup
            .distros
            .iter()
            .find(|distro| distro.id.as_str() == selected.as_str())
            .map(|distro| distro.name.clone())
            .unwrap_or_else(|| if selected.is_empty() { "Linux".to_owned() } else { selected.clone() });
        let fg = self.color("foreground");
        let muted = self.color("descriptionForeground");
        let border = self.theme.color("editorWidget.border").or_else(|| self.theme.color("panel.border")).unwrap_or(muted);
        let panel = self.theme.color("editorWidget.background").unwrap_or(self.color("editor.background"));
        let link = self.color("textLink.foreground");
        let success = self.theme.color("testing.iconPassed").or_else(|| self.theme.color("terminal.ansiGreen")).unwrap_or(link);
        let done = self.setup_button(("setup-done-button", 0), "Start using RSCode", true, true, cx, move |workbench, window, cx| {
            workbench.close_modal_editor(window, cx);
            cx.notify();
        });
        content
            .child(
                div()
                    .flex()
                    .items_center()
                    .child(self.icon("check", 26., 20., success))
                    .child(div().ml(px(8.)).text_size(px(22.)).font_weight(FontWeight::SEMIBOLD).line_height(px(28.)).child(format!("{name} is ready"))),
            )
            .child(div().mt(px(8.)).text_color(muted).line_height(px(19.)).child("The Linux container and your selected tools are installed for the rscode user."))
            .child(
                div()
                    .mt(px(16.))
                    .w_full()
                    .rounded(px(5.))
                    .border_1()
                    .border_color(border)
                    .bg(panel)
                    .px(px(13.))
                    .py(px(11.))
                    .child(div().text_size(px(10.)).font_weight(FontWeight::SEMIBOLD).text_color(muted).child("BACKEND"))
                    .child(div().mt(px(5.)).font_weight(FontWeight::SEMIBOLD).text_color(fg).child(format!("Proot • {name}")))
                    .child(div().mt(px(3.)).text_color(muted).text_size(px(11.5)).child("Default user: rscode   •   Passwordless sudo enabled")),
            )
            .child(div().mt(px(16.)).child(done))
    }

    fn linux_backend_setup_error(&mut self, content: Div, cx: &mut Context<Self>) -> Div {
        let status = self.linux_backend_setup.status.clone();
        let muted = self.color("descriptionForeground");
        let error_color = self.theme.color("errorForeground").unwrap_or(self.color("foreground"));
        let message = if status.error.is_empty() { "The container installation did not complete.".to_owned() } else { status.error.clone() };
        let selected = self.linux_backend_setup.selected_distro.clone();
        let retry = self.setup_button(("setup-retry-button", 0), "Try again", true, selected.is_some(), cx, move |workbench, window, cx| {
            let Some(id) = workbench.linux_backend_setup.selected_distro.clone() else { return };
            let spec = workbench.linux_backend_setup.install_spec(&id);
            native_start_install(&spec);
            workbench.linux_backend_setup.page = Page::Progress;
            workbench.linux_backend_setup.polling = false;
            workbench.linux_backend_setup.scroll = ScrollHandle::new();
            workbench.start_linux_backend_setup_polling(window, cx);
            cx.notify();
        });
        let choose_another = self.setup_button(("setup-choose-distro-button", 0), "Choose another distribution", false, true, cx, move |workbench, _window, cx| {
            workbench.linux_backend_setup.page = Page::Distros;
            workbench.linux_backend_setup.selected_distro = None;
            cx.notify();
        });
        let use_termux = self.setup_text_button(("setup-error-use-termux", 0), "Use Termux instead", cx, move |workbench, window, cx| {
            workbench.choose_termux(window, cx);
        });
        content
            .child(
                div()
                    .flex()
                    .items_center()
                    .child(self.icon("error", 26., 20., error_color))
                    .child(div().ml(px(8.)).text_size(px(22.)).font_weight(FontWeight::SEMIBOLD).line_height(px(28.)).child("Setup couldn't finish")),
            )
            .child(div().mt(px(8.)).text_color(error_color).text_size(px(12.5)).line_height(px(18.)).child(message))
            .child(div().mt(px(14.)).text_size(px(10.)).font_weight(FontWeight::SEMIBOLD).text_color(muted).child("DETAILS"))
            .child(self.setup_log_box(&status.log, 12))
            .child(div().mt(px(14.)).flex().items_center().gap(px(8.)).child(retry).child(choose_another))
            .child(div().mt(px(2.)).child(use_termux))
    }

    /// One checklist row: a mark (done / working / todo), a title and a short explanation. The
    /// caller adds the step's controls with `.child(...)`.
    fn termux_step(&self, done: bool, working: bool, title: &str, description: &str) -> Div {
        let fg = self.color("foreground");
        let muted = self.color("descriptionForeground");
        let border = self.theme.color("editorWidget.border").or_else(|| self.theme.color("panel.border")).unwrap_or(muted);
        let panel = self.theme.color("editorWidget.background").unwrap_or(self.color("editor.background"));
        let link = self.color("textLink.foreground");
        let success = self.theme.color("testing.iconPassed").or_else(|| self.theme.color("terminal.ansiGreen")).unwrap_or(link);
        let (mark, mark_color) = if done {
            ("✓", success)
        } else if working {
            ("…", muted)
        } else {
            ("•", muted)
        };
        div()
            .w_full()
            .px(px(13.))
            .py(px(10.))
            .rounded(px(5.))
            .border_1()
            .border_color(border)
            .bg(panel)
            .flex()
            .flex_col()
            .child(
                div()
                    .flex()
                    .items_center()
                    .child(div().w(px(20.)).text_size(px(15.)).font_weight(FontWeight::BOLD).text_color(mark_color).child(mark))
                    .child(div().font_weight(FontWeight::SEMIBOLD).text_color(fg).child(title.to_owned())),
            )
            .child(div().mt(px(3.)).ml(px(20.)).text_color(muted).text_size(px(11.5)).line_height(px(16.)).child(description.to_owned()))
    }

    /// The row a step's buttons sit in, indented under the step's title.
    fn termux_actions(&self) -> Div {
        div().mt(px(8.)).ml(px(20.)).flex().items_center().gap(px(8.))
    }

    /// The Termux checklist. The Activity does the work (download, install, permissions); this
    /// page draws its state and forwards the buttons, so the modal stays the only setup UI.
    fn linux_backend_setup_termux(&mut self, content: Div, cx: &mut Context<Self>) -> Div {
        let t = self.linux_backend_setup.status.termux.clone();
        let fg = self.color("foreground");
        let muted = self.color("descriptionForeground");
        let border = self.theme.color("editorWidget.border").or_else(|| self.theme.color("panel.border")).unwrap_or(muted);
        let panel = self.theme.color("editorWidget.background").unwrap_or(self.color("editor.background"));
        let editor_bg = self.theme.color("editor.background").unwrap_or(panel);
        let error_color = self.theme.color("errorForeground").unwrap_or(fg);
        let progress_color = self.color("progressBar.background");
        let track = self.theme.color("editorWidget.border").unwrap_or(border);

        let back = self.setup_text_button(("termux-back", 0), "←  Back", cx, move |workbench, _window, cx| {
            native_termux_action("later");
            workbench.linux_backend_setup.page = Page::Chooser;
            cx.notify();
        });
        let (title, subtitle) = if t.complete {
            ("Termux is ready", "RSCode can run Git, the terminal and your language tools in Termux.")
        } else {
            ("Set up Termux", "RSCode runs Git, the terminal and language tools inside Termux. These steps are needed once; they are remembered if you leave RSCode to finish them.")
        };
        let content = content.child(div().mb(px(6.)).child(back));
        let content = self.setup_heading(content, title, subtitle);

        // a. Install Termux (downloaded from its GitHub release, checksum-verified, installed by Android).
        let installing = t.installing();
        let installed_text = if t.version.is_empty() {
            "Termux is installed.".to_owned()
        } else {
            format!("Termux {} is installed.", t.version)
        };
        let mut step_a = self.termux_step(
            t.installed,
            installing,
            "Install Termux",
            if t.installed { installed_text.as_str() } else { "RSCode downloads Termux from its GitHub release, checks its checksum and installs it." },
        );
        if !t.installed {
            if !t.detail.is_empty() {
                let color = if t.phase == "failed" { error_color } else { muted };
                step_a = step_a.child(div().mt(px(6.)).ml(px(20.)).text_size(px(11.5)).line_height(px(16.)).text_color(color).child(t.detail.clone()));
            }
            if t.phase == "downloading" && t.bytes_total > 0 {
                let fraction = (t.bytes_read as f32 / t.bytes_total as f32).clamp(0.02, 1.);
                step_a = step_a
                    .child(
                        div()
                            .mt(px(8.))
                            .ml(px(20.))
                            .h(px(5.))
                            .rounded(px(3.))
                            .overflow_hidden()
                            .bg(track)
                            .child(div().h_full().w(gpui::relative(fraction)).bg(progress_color)),
                    )
                    .child(div().mt(px(4.)).ml(px(20.)).text_size(px(11.)).text_color(muted).child(format!("{} / {}", format_bytes(t.bytes_read), format_bytes(t.bytes_total))));
            }
            let label = if installing {
                "Working…"
            } else {
                match t.phase.as_str() {
                    "needs_sources" => "Allow installs…",
                    "failed" => "Try again",
                    _ => "Install Termux",
                }
            };
            let install = self.setup_button(("termux-install", 0), label, true, !installing, cx, move |_, _, _| native_start_install("termux"));
            let fdroid = self.setup_text_button(("termux-fdroid", 0), "Other sources (F-Droid)", cx, move |_, _, _| native_termux_action("fdroid"));
            step_a = step_a.child(self.termux_actions().child(install).child(fdroid));
        }

        // b. Termux's RUN_COMMAND permission.
        let mut step_b = self.termux_step(
            t.permission,
            false,
            "Allow RSCode to run commands in Termux",
            if t.permission {
                "RSCode may run commands in Termux."
            } else if t.installed {
                "Android asks once for permission to run commands in Termux."
            } else {
                "Available once Termux is installed."
            },
        );
        if !t.permission {
            let allow = self.setup_button(("termux-allow", 0), "Allow", true, t.installed, cx, move |_, _, _| native_termux_action("allow"));
            step_b = step_b.child(self.termux_actions().child(allow));
        }

        // c. One line pasted inside Termux: storage access and allow-external-apps.
        let paste_done = t.paste_done();
        let mut step_c = self.termux_step(
            paste_done,
            t.checking,
            "Set up Termux (one paste)",
            if paste_done {
                "Termux accepts commands from RSCode and can reach your storage."
            } else {
                "Copy the line below, paste it in Termux, press Enter and allow storage access when Termux asks. Then come back here."
            },
        );
        if !paste_done {
            let storage = if t.termux_storage { "allowed" } else { "not yet" };
            let commands = if t.external {
                "allowed"
            } else if t.checking {
                "checking…"
            } else {
                "not yet"
            };
            step_c = step_c.child(div().mt(px(6.)).ml(px(20.)).text_size(px(11.5)).text_color(muted).child(format!("Storage access: {storage}   Commands from RSCode: {commands}")));
            if !t.all_files && !t.external {
                step_c = step_c.child(div().mt(px(2.)).ml(px(20.)).text_size(px(11.5)).text_color(muted).child("RSCode can only verify this after file access (next step) is allowed."));
            }
            step_c = step_c.child(
                div()
                    .mt(px(6.))
                    .ml(px(20.))
                    .px(px(8.))
                    .py(px(7.))
                    .rounded(px(4.))
                    .border_1()
                    .border_color(border)
                    .bg(editor_bg)
                    .font_family("Menlo")
                    .text_size(px(11.))
                    .line_height(px(15.))
                    .text_color(fg)
                    .child(t.setup_command.clone()),
            );
            let paste = self.setup_button(("termux-paste", 0), "Copy and open Termux", true, t.installed, cx, move |_, _, _| native_termux_action("paste"));
            let recheck = self.setup_text_button(("termux-recheck", 0), "Check again", cx, move |_, _, _| native_termux_action("recheck"));
            step_c = step_c.child(self.termux_actions().child(paste).child(recheck));
        }

        // d. All files access (Termux's output lives in shared storage).
        let mut step_d = self.termux_step(
            t.all_files,
            false,
            "Allow RSCode to reach your files",
            if t.all_files { "RSCode can exchange files with Termux." } else { "RSCode needs “All files access” to read what Termux writes." },
        );
        if !t.all_files {
            let files = self.setup_button(("termux-files", 0), "Allow", true, true, cx, move |_, _, _| native_termux_action("files"));
            step_d = step_d.child(self.termux_actions().child(files));
        }

        let footer = if t.complete {
            let done = self.setup_button(("termux-done", 0), "Start using RSCode", true, true, cx, move |workbench, window, cx| {
                workbench.close_modal_editor(window, cx);
                cx.notify();
            });
            div().flex().items_center().gap(px(8.)).child(done)
        } else {
            let later = self.setup_text_button(("termux-later", 0), "Skip for now", cx, move |workbench, window, cx| {
                native_termux_action("later");
                workbench.close_modal_editor(window, cx);
                cx.notify();
            });
            let never = self.setup_text_button(("termux-never", 0), "Don't show again", cx, move |workbench, window, cx| {
                native_termux_action("never");
                workbench.close_modal_editor(window, cx);
                cx.notify();
            });
            div().flex().items_center().gap(px(8.)).child(later).child(never)
        };
        content
            .child(div().mt(px(16.)).flex().flex_col().gap(px(8.)).child(step_a).child(step_b).child(step_c).child(step_d))
            .child(div().mt(px(14.)).child(footer))
    }

    fn setup_log_box(&self, log: &str, max_lines: usize) -> Div {
        let border = self.theme.color("editorWidget.border").or_else(|| self.theme.color("panel.border")).unwrap_or(self.color("descriptionForeground"));
        let bg = self.theme.color("editor.background").unwrap_or(self.color("editorWidget.background"));
        let fg = self.color("descriptionForeground");
        let all: Vec<&str> = log.lines().filter(|line| !line.trim().is_empty()).collect();
        let start = all.len().saturating_sub(max_lines);
        let lines: Vec<String> = if all.is_empty() {
            vec!["Waiting for output…".to_owned()]
        } else {
            all[start..].iter().map(|line| (*line).to_owned()).collect()
        };
        div()
            .mt(px(10.))
            .w_full()
            .rounded(px(4.))
            .border_1()
            .border_color(border)
            .bg(bg)
            .px(px(10.))
            .py(px(8.))
            .flex()
            .flex_col()
            .gap(px(1.))
            .font_family("Menlo")
            .text_size(px(11.))
            .line_height(px(15.))
            .text_color(fg)
            .children(lines.into_iter().map(|line| div().w_full().overflow_hidden().whitespace_nowrap().text_ellipsis().child(line)))
    }
}


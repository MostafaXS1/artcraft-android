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

pub struct LinuxBackendSetupEditor {
    pub open: bool,
    page: Page,
    selected_distro: Option<String>,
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
}

impl LinuxBackendSetupEditor {
    pub fn new() -> Self {
        LinuxBackendSetupEditor {
            open: false,
            page: Page::Chooser,
            selected_distro: None,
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
    match key {
        "termux" => Some(cached_png_image(&TERMUX, include_bytes!("linux_backend_setup_icons/termux.png"))),
        "proot" => Some(cached_png_image(&PROOT, include_bytes!("linux_backend_setup_icons/tux.png"))),
        "debian" => Some(cached_png_image(&DEBIAN, include_bytes!("linux_backend_setup_icons/debian.png"))),
        "fedora" => Some(cached_png_image(&FEDORA, include_bytes!("linux_backend_setup_icons/fedora.png"))),
        "alpine" => Some(cached_png_image(&ALPINE, include_bytes!("linux_backend_setup_icons/alpine.png"))),
        "arch" => Some(cached_png_image(&ARCH, include_bytes!("linux_backend_setup_icons/arch.png"))),
        _ => None,
    }
}

fn backend_label(backend: &str, distros: &[DistroInfo]) -> String {
    if backend == "termux" {
        return "Termux".to_owned();
    }
    if let Some(id) = backend.strip_prefix("proot:") {
        let name = distros.iter().find(|distro| distro.id.as_str() == id).map_or(id, |distro| distro.name.as_str());
        return format!("Proot • {name}");
    }
    backend.to_owned()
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
        if opening {
            self.linux_backend_setup.page = if status.running {
                Page::Progress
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
        if self.linux_backend_setup.page == Page::Progress {
            self.start_linux_backend_setup_polling(window, cx);
        }
        cx.notify();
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
                    .update_in(cx, |workbench, window, cx| workbench.apply_linux_backend_setup_status(raw, window, cx))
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
        if self.linux_backend_setup.page != Page::Progress {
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
            "Connect to the Termux app for Git, the terminal, Python, Node.js and language servers. Lightweight when Termux is already installed.",
            "›",
            false,
            hover,
            border,
            fg,
            muted,
            badge_bg,
            badge_fg,
            cx,
            move |workbench, window, cx| {
                workbench.apply_linux_backend_choice("termux", window, cx);
                workbench.close_modal_editor(window, cx);
                cx.notify();
            },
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
        content
            .child(div().mt(px(20.)).text_size(px(10.)).font_weight(FontWeight::SEMIBOLD).text_color(muted).child("BACKEND"))
            .child(div().mt(px(8.)).flex().flex_col().gap(px(8.)).child(termux_card).child(proot_card))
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
            workbench.apply_linux_backend_choice("termux", window, cx);
            workbench.close_modal_editor(window, cx);
            cx.notify();
        });
        content
            .child(div().mb(px(6.)).child(back))
            .child(div().text_size(px(22.)).font_weight(FontWeight::SEMIBOLD).line_height(px(28.)).child("Select a Linux distribution"))
            .child(div().mt(px(6.)).text_color(muted).line_height(px(19.)).child("RSCode downloads the base image, sets up the rscode user with curl/sudo, and installs only the optional tools you select below."))
            .child(div().mt(px(18.)).text_size(px(10.)).font_weight(FontWeight::SEMIBOLD).text_color(muted).child("DISTRIBUTIONS"))
            .child(div().mt(px(8.)).child(cards))
            .child(div().mt(px(16.)).text_size(px(10.)).font_weight(FontWeight::SEMIBOLD).text_color(muted).child("OPTIONAL RUNTIMES & TOOLS"))
            .child(div().mt(px(8.)).child(runtimes))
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
            workbench.apply_linux_backend_choice("termux", window, cx);
            workbench.close_modal_editor(window, cx);
            cx.notify();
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


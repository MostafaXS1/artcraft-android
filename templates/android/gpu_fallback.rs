//! Android GPU backend selection and crash-safe OpenGL ES fallback for PowerVR,
//! Adreno and unstable Vulkan drivers.

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

static STARTUP_MARKER: Mutex<Option<(PathBuf, Option<PathBuf>)>> = Mutex::new(None);

/// Tracks a pending startup so a native crash or `eframe::run_native` error
/// before the first rendered frame falls back to OpenGL ES on the next launch.
pub struct StartupGuard {
    state_dir: PathBuf,
    vulkan_enabled: bool,
}

impl StartupGuard {
    /// Clears the startup marker and persists GLES fallback if `eframe::run_native`
    /// returned an error while Vulkan was enabled.
    pub fn record_error(&self) {
        if let Ok(mut guard) = STARTUP_MARKER.lock() {
            if let Some((marker, _)) = guard.take() {
                let _ = fs::remove_file(marker);
            }
        }
        if self.vulkan_enabled {
            let _ = fs::write(self.state_dir.join("gpu-backend.txt"), format!("gl:{}\n", now_secs()));
        }
    }
}

/// Clears the startup marker once the first UI frame renders (and resets Vulkan
/// startup strikes when Vulkan itself reached the first frame).
pub fn mark_ok() {
    if let Ok(mut guard) = STARTUP_MARKER.lock() {
        if let Some((marker, strikes_on_vulkan_ok)) = guard.take() {
            let _ = fs::remove_file(marker);
            if let Some(strikes) = strikes_on_vulkan_ok {
                let _ = fs::remove_file(strikes);
            }
        }
    }
}

fn is_powervr_device() -> bool {
    Path::new("/sys/module/pvrsrvkm").exists() || Path::new("/dev/pvrsrvkm").exists()
}

fn now_secs() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

/// How long a persisted GLES fallback is honoured before Vulkan is retried. Without this a
/// single startup kill (a force-stop while the marker was up, or an OOM kill elsewhere) would
/// pin an app to GLES forever, silently losing the Vulkan path and the GPU canvas/export
/// features that need it on every later launch.
const GL_RETRY_AFTER_SECS: u64 = 7 * 24 * 60 * 60;

fn gl_fallback_fresh(pref: &Path) -> bool {
    let Ok(text) = fs::read_to_string(pref) else { return false };
    let text = text.trim();
    let Some(stamp) = text.strip_prefix("gl:") else {
        // Legacy format without a timestamp: retry Vulkan now (the startup marker still
        // protects against a crash loop), then stamp the outcome.
        return false;
    };
    match stamp.trim().parse::<u64>() {
        Ok(ts) => now_secs().saturating_sub(ts) < GL_RETRY_AFTER_SECS,
        Err(_) => false,
    }
}

pub fn is_powervr_adapter(info: &eframe::wgpu::AdapterInfo) -> bool {
    if info.vendor == 0x1010 {
        return true;
    }
    let lower = info.name.to_ascii_lowercase();
    lower.contains("powervr") || lower.contains("rogue") || lower.contains("ge8322") || lower.contains("bxm")
}

/// Return-type adapter so `select_adapter` works with both `egui-wgpu` 0.34/0.35
/// (`Result<Option<Adapter>, String>`) and 0.36+ (`Result<Adapter, String>`).
pub trait AdapterSelectionResult: Sized {
    fn from_adapter(adapter: Result<eframe::wgpu::Adapter, String>) -> Self;
}

impl AdapterSelectionResult for Result<eframe::wgpu::Adapter, String> {
    fn from_adapter(adapter: Result<eframe::wgpu::Adapter, String>) -> Self {
        adapter
    }
}

impl AdapterSelectionResult for Result<Option<eframe::wgpu::Adapter>, String> {
    fn from_adapter(adapter: Result<eframe::wgpu::Adapter, String>) -> Self {
        adapter.map(Some)
    }
}

/// Selects a compatible Android adapter, preferring GLES over PowerVR Vulkan
/// while keeping Vulkan first on other hardware GPUs.
pub fn select_adapter<R: AdapterSelectionResult>(
    adapters: &[eframe::wgpu::Adapter],
    surface: Option<&eframe::wgpu::Surface<'_>>,
) -> R {
    let mut best: Option<(u8, &eframe::wgpu::Adapter)> = None;
    for adapter in adapters {
        if let Some(s) = surface {
            if !adapter.is_surface_supported(s) {
                continue;
            }
        }
        let info = adapter.get_info();
        let rank = match (info.device_type, info.backend) {
            (eframe::wgpu::DeviceType::Cpu, _) => 4,
            (_, eframe::wgpu::Backend::Vulkan) if is_powervr_adapter(&info) => 3,
            (_, eframe::wgpu::Backend::Vulkan) => 0,
            (_, eframe::wgpu::Backend::Gl) => 1,
            _ => 2,
        };
        if best.map_or(true, |(best_rank, _)| rank < best_rank) {
            best = Some((rank, adapter));
        }
    }
    R::from_adapter(
        best.map(|(_, a)| a.clone())
            .ok_or_else(|| "No compatible Android graphics adapter found".to_string()),
    )
}

/// Applies the Android backend choice, `select_adapter`, and the crash-safe startup
/// marker to `options.wgpu_options`.
///
/// Community apps default to OpenGL ES: the Vulkan path's AHardwareBuffer / 3D driver
/// interactions are unstable on several shipped Adreno drivers, while these apps only need
/// basic egui presentation and run cleanly on GL. Official Storytold suite apps call
/// [`configure_wgpu_vulkan`] instead because their GPU canvas, compositor, export and 3D
/// renderers need the Vulkan backend (GLES drops them to CPU or never converges).
pub fn configure_wgpu(options: &mut eframe::NativeOptions, state_dir: &Path) -> StartupGuard {
    configure_wgpu_for(options, state_dir, false)
}

/// Official Storytold suite apps: prefer Vulkan with OpenGL ES fallback.
///
/// A driver that dies creating the Vulkan device leaves the startup marker behind; the next
/// launch runs on GLES for a week (so one crash cannot crash-loop the app), then retries
/// Vulkan. PowerVR devices stay on GLES from the start.
pub fn configure_wgpu_vulkan(options: &mut eframe::NativeOptions, state_dir: &Path) -> StartupGuard {
    configure_wgpu_for(options, state_dir, true)
}

fn configure_wgpu_for(options: &mut eframe::NativeOptions, state_dir: &Path, prefer_vulkan: bool) -> StartupGuard {
    let _ = fs::create_dir_all(state_dir);
    let marker = state_dir.join("gpu-startup.lock");
    let backend_pref = state_dir.join("gpu-backend.txt");
    let strikes_file = state_dir.join("gpu-vulkan-strikes.txt");
    let reset_v2 = state_dir.join("gpu-vulkan-reset-v2.done");
    // Older builds persisted a 7-day GLES fallback after a single killed startup.
    // Reset that stale lock once so upgraded official apps retry Vulkan immediately;
    // the two-strike / error fallback still protects against real Vulkan failures.
    if prefer_vulkan && !reset_v2.exists() {
        let _ = fs::remove_file(&backend_pref);
        let _ = fs::remove_file(&strikes_file);
        let _ = fs::write(&reset_v2, b"1\n");
    }
    let backends = if is_powervr_device() {
        log::info!("PowerVR GPU detected; using OpenGL ES backend for stability");
        eframe::wgpu::Backends::GL
    } else if !prefer_vulkan {
        log::info!("Using OpenGL ES backend on Android for this app");
        eframe::wgpu::Backends::GL
    } else if gl_fallback_fresh(&backend_pref) {
        log::info!("Using persisted OpenGL ES fallback for this app (Vulkan retry is scheduled)");
        eframe::wgpu::Backends::GL
    } else if marker.exists() {
        // A single killed startup (force-stop / OOM / swipe-away during load) falls back to
        // OpenGL ES for one launch only; only two consecutive unfinished Vulkan startups
        // persist the 7-day GLES fallback.
        let prev = fs::read_to_string(&strikes_file)
            .ok()
            .and_then(|s| s.trim().parse::<u32>().ok())
            .unwrap_or(0);
        let strikes = prev.saturating_add(1);
        if strikes >= 2 {
            log::warn!("Two consecutive Vulkan startups did not finish; persisting OpenGL ES fallback for 7 days");
            let _ = fs::write(&backend_pref, format!("gl:{}\n", now_secs()));
            let _ = fs::remove_file(&strikes_file);
        } else {
            log::warn!("Previous startup did not finish; using OpenGL ES once and retrying Vulkan next launch");
            let _ = fs::write(&strikes_file, format!("{strikes}\n"));
        }
        eframe::wgpu::Backends::GL
    } else {
        log::info!("Using Vulkan with OpenGL ES fallback for this app's GPU features");
        eframe::wgpu::Backends::VULKAN | eframe::wgpu::Backends::GL
    };
    let vulkan_enabled = backends.contains(eframe::wgpu::Backends::VULKAN);
    if let eframe::egui_wgpu::WgpuSetup::CreateNew(create) = &mut options.wgpu_options.wgpu_setup {
        create.instance_descriptor.backends = backends;
        create.native_adapter_selector = Some(Arc::new(select_adapter));
    }
    let _ = fs::write(&marker, b"starting\n");
    if let Ok(mut guard) = STARTUP_MARKER.lock() {
        *guard = Some((marker, vulkan_enabled.then_some(strikes_file)));
    }
    StartupGuard {
        state_dir: state_dir.to_path_buf(),
        vulkan_enabled,
    }
}

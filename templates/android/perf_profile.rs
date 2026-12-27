//! Android runtime performance profile shared by generated launchers and adapters.
//!
//! Phones and tablets vary widely in RAM and CPU topology, but Rust and the upstream
//! applications otherwise size caches and worker pools for desktop machines (`num_cpus`
//! threads and multi-hundred-MB budgets). This module reads the device's RAM and CPU
//! topology once at startup (before any worker pool is created) and publishes conservative
//! defaults through environment variables:
//!
//! - `ARTCRAFT_ANDROID_PERF_TIER` — `low` (<= 4 GB), `balanced` (<= 8 GB) or `high`.
//! - `ARTCRAFT_ANDROID_RAM_MB` / `ARTCRAFT_ANDROID_AVAIL_MB` / `ARTCRAFT_ANDROID_BIG_CORES`.
//! - `ARTCRAFT_ANDROID_PERF_WORKERS` — the recommended CPU worker count.
//! - `RAYON_NUM_THREADS`, `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS` — caps for the shared
//!   parallel runtimes (set only when the user/launcher has not already chosen a value).
//!
//! All existing variables are preserved, so callers can still opt into another value.

#![allow(dead_code)]

use std::sync::OnceLock;

/// Coarse memory tier used by launchers and per-app patches.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PerfTier {
    /// 4 GB RAM or less (low-memory phones/tablets).
    Low,
    /// More than 4 GB and up to 8 GB.
    Balanced,
    /// More than 8 GB.
    High,
}

impl PerfTier {
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Low => "low",
            Self::Balanced => "balanced",
            Self::High => "high",
        }
    }
}

/// The detected device profile.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct PerfProfile {
    pub tier: PerfTier,
    /// `MemTotal` from `/proc/meminfo` in MiB (0 when unreadable).
    pub total_ram_mb: u64,
    /// `MemAvailable` from `/proc/meminfo` in MiB (0 when unreadable).
    pub available_ram_mb: u64,
    /// Logical processors available to the process.
    pub logical_cores: usize,
    /// Processors in the fastest CPU cluster when the topology is readable, else `logical_cores`.
    pub big_cores: usize,
    /// Recommended worker count for Rayon/vello/other CPU pools.
    pub worker_threads: usize,
}

static PROFILE: OnceLock<PerfProfile> = OnceLock::new();

/// Detect and publish the Android performance profile. Idempotent: later calls return the
/// profile resolved at the first call. Call this as early as possible in `android_main`,
/// after the Android logger is initialized and before any application threads start.
pub fn init() -> PerfProfile {
    let profile = *PROFILE.get_or_init(detect);
    publish(profile);
    profile
}

/// The profile resolved by `init`, or a conservative default when called before `init`.
pub fn current() -> PerfProfile {
    *PROFILE.get_or_init(detect)
}

/// Whether the device is in the low-memory tier.
pub fn is_low_memory() -> bool {
    current().tier == PerfTier::Low
}

/// The recommended worker count (never zero).
pub fn worker_threads() -> usize {
    current().worker_threads
}

/// Recommended threads for the Vello CPU rasterizer (a little more conservative than the
/// generic worker pool on large big.LITTLE chips).
pub fn render_threads() -> usize {
    let p = current();
    if p.logical_cores > 4 { p.logical_cores.min(4) } else { p.logical_cores.max(1) }
}

fn detect() -> PerfProfile {
    let (total_kib, avail_kib) = read_meminfo().unwrap_or((None, None));
    let total_ram_mb = total_kib.map(|k| k / 1024).unwrap_or(0);
    let available_ram_mb = avail_kib.map(|k| k / 1024).unwrap_or(0);
    let logical_cores = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(1).max(1);
    let big_cores = detect_big_cores(logical_cores).unwrap_or(logical_cores).clamp(1, logical_cores);
    let tier = tier_for_ram_mb(total_ram_mb);
    let worker_threads = choose_worker_threads(tier, logical_cores, big_cores);
    PerfProfile { tier, total_ram_mb, available_ram_mb, logical_cores, big_cores, worker_threads }
}

fn tier_for_ram_mb(total_ram_mb: u64) -> PerfTier {
    // An unreadable MemTotal is treated as a small/unknown device: fewer threads is the safer
    // default on OEM kernels that restrict /proc.
    if total_ram_mb == 0 || total_ram_mb <= 4096 {
        PerfTier::Low
    } else if total_ram_mb <= 8192 {
        PerfTier::Balanced
    } else {
        PerfTier::High
    }
}

/// Worker threads for shared CPU pools. Big.LITTLE phones suffer when one thread per logical
/// core (often 2 fast + 6 slow cores) hits a barrier in the little cores; half the logical
/// count (clamped to 2..=4) is much faster and leaves the UI thread a core.
fn choose_worker_threads(tier: PerfTier, logical: usize, _big: usize) -> usize {
    let logical = logical.max(1);
    match tier {
        PerfTier::Low => match logical {
            1 => 1,
            2..=4 => logical,
            _ => logical.div_ceil(2).clamp(3, 4),
        },
        PerfTier::Balanced | PerfTier::High => logical.min(6).max(1),
    }
}

fn read_meminfo() -> Option<(Option<u64>, Option<u64>)> {
    let text = std::fs::read_to_string("/proc/meminfo").ok()?;
    let read = |key: &str| -> Option<u64> {
        let rest = text.lines().find_map(|line| line.strip_prefix(key))?;
        rest.split_whitespace().next()?.parse::<u64>().ok()
    };
    Some((read("MemTotal:"), read("MemAvailable:")))
}

/// Count cores in the fastest CPU cluster (big/performance cores). Uses the per-CPU maximum
/// frequency when available, falling back to `cpu_capacity`. Returns `None` when the topology
/// cannot be read or is effectively homogeneous.
fn detect_big_cores(logical: usize) -> Option<usize> {
    let mut freqs = Vec::new();
    for cpu in 0..logical.min(64) {
        let path = format!("/sys/devices/system/cpu/cpu{cpu}/cpufreq/cpuinfo_max_freq");
        if let Ok(value) = std::fs::read_to_string(&path) {
            if let Ok(freq) = value.trim().parse::<u64>() {
                if freq > 0 {
                    freqs.push(freq);
                }
            }
        }
    }
    let values = if freqs.len() == logical {
        freqs
    } else {
        let mut caps = Vec::new();
        for cpu in 0..logical.min(64) {
            let path = format!("/sys/devices/system/cpu/cpu{cpu}/cpu_capacity");
            if let Ok(value) = std::fs::read_to_string(&path) {
                if let Ok(cap) = value.trim().parse::<u64>() {
                    if cap > 0 {
                        caps.push(cap);
                    }
                }
            }
        }
        if caps.len() != logical { return None; }
        caps
    };
    let max = *values.iter().max()?;
    let min = *values.iter().min()?;
    // Within ~12% of the same clock they are one cluster (or marketing binning): count all.
    if max.saturating_mul(100) < min.saturating_mul(112) {
        return Some(logical);
    }
    // Cores within 10% of the fastest cluster are the performance cores (e.g. 2x 2.2 GHz vs
    // 6x 1.8 GHz gives 2).
    let big = values.iter().filter(|&&v| v.saturating_mul(90) >= max.saturating_mul(100)).count();
    (big > 0 && big < logical).then_some(big)
}

fn set_env_if_unset(key: &str, value: impl AsRef<std::ffi::OsStr>) {
    if std::env::var_os(key).is_none() {
        // SAFETY: called at startup before application threads start or read the environment.
        // The single-threaded contract matches the Android main/launcher entry point.
        #[allow(unused_unsafe)]
        unsafe {
            std::env::set_var(key, value);
        }
    }
}

fn publish(p: PerfProfile) {
    let workers = p.worker_threads.to_string();
    set_env_if_unset("ARTCRAFT_ANDROID_PERF_TIER", p.tier.as_str());
    set_env_if_unset("ARTCRAFT_ANDROID_RAM_MB", p.total_ram_mb.to_string());
    set_env_if_unset("ARTCRAFT_ANDROID_AVAIL_MB", p.available_ram_mb.to_string());
    set_env_if_unset("ARTCRAFT_ANDROID_BIG_CORES", p.big_cores.to_string());
    set_env_if_unset("ARTCRAFT_ANDROID_PERF_WORKERS", &workers);
    // Shared parallel runtimes across the suite. Existing values win.
    set_env_if_unset("RAYON_NUM_THREADS", &workers);
    set_env_if_unset("OMP_NUM_THREADS", &workers);
    set_env_if_unset("OPENBLAS_NUM_THREADS", &workers);
    set_env_if_unset("BLIS_NUM_THREADS", &workers);
    set_env_if_unset("NUMEXPR_NUM_THREADS", &workers);
    log::info!(
        "ArtCraft performance profile: tier={} ram={}MB available={}MB logical={} big={} workers={} (RAYON_NUM_THREADS={})",
        p.tier.as_str(),
        p.total_ram_mb,
        p.available_ram_mb,
        p.logical_cores,
        p.big_cores,
        p.worker_threads,
        std::env::var("RAYON_NUM_THREADS").unwrap_or_default(),
    );
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tiers_follow_installed_ram() {
        assert_eq!(tier_for_ram_mb(0), PerfTier::Low);
        assert_eq!(tier_for_ram_mb(3416), PerfTier::Low);
        assert_eq!(tier_for_ram_mb(4096), PerfTier::Low);
        assert_eq!(tier_for_ram_mb(4097), PerfTier::Balanced);
        assert_eq!(tier_for_ram_mb(8192), PerfTier::Balanced);
        assert_eq!(tier_for_ram_mb(12288), PerfTier::High);
    }

    #[test]
    fn big_little_worker_cap() {
        assert_eq!(choose_worker_threads(PerfTier::Low, 8, 2), 4);
        assert_eq!(choose_worker_threads(PerfTier::Low, 6, 2), 3);
        assert_eq!(choose_worker_threads(PerfTier::Low, 4, 4), 4);
        assert_eq!(choose_worker_threads(PerfTier::Low, 1, 1), 1);
        assert_eq!(choose_worker_threads(PerfTier::Balanced, 8, 4), 6);
        assert_eq!(choose_worker_threads(PerfTier::High, 16, 8), 6);
    }
}

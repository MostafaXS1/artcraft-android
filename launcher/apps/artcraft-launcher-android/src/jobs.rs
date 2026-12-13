//! Running app jobs (install/update/uninstall), one per app.
//!
//! A job claims its app's slot before its thread starts, so a second tap on Install for the same
//! app cannot start a duplicate download, and Pause/Cancel find the job's stop point even while
//! it is still queued behind the system installer. The [`JobGuard`] releases the slot when the
//! job's thread ends, however it ends. Downloads themselves run in parallel on those threads;
//! only the system-installer step is serialized, in the backend.

use std::collections::HashMap;
use std::sync::{Arc, Mutex, PoisonError};

use artcraft_launcher_native::http::Stop;

/// The stop points of the jobs currently running or queued, keyed by app id.
pub struct JobRegistry {
    stops: Mutex<HashMap<String, Arc<Stop>>>,
}

impl Default for JobRegistry {
    fn default() -> Self {
        Self::new()
    }
}

impl JobRegistry {
    pub fn new() -> Self {
        Self { stops: Mutex::new(HashMap::new()) }
    }

    /// Takes `app`'s slot, returning the job's stop point (Pause/Cancel go through it), or
    /// `None` when a job for the app is already running or queued.
    pub fn claim(&self, app: &str) -> Option<Arc<Stop>> {
        let stop = Arc::new(Stop::default());
        let mut stops = self.stops.lock().unwrap_or_else(PoisonError::into_inner);
        if stops.contains_key(app) {
            return None;
        }
        stops.insert(app.to_string(), stop.clone());
        Some(stop)
    }

    /// The stop point of `app`'s job, if one is running or queued.
    pub fn stop_for(&self, app: &str) -> Option<Arc<Stop>> {
        self.stops.lock().unwrap_or_else(PoisonError::into_inner).get(app).cloned()
    }

    /// How many jobs are running or queued right now. The backend uses it to keep the
    /// download foreground service up from the first job to the last.
    pub fn active(&self) -> usize {
        self.stops.lock().unwrap_or_else(PoisonError::into_inner).len()
    }

    /// Frees `app`'s slot (called by [`JobGuard`] when a job's thread ends).
    pub fn release(&self, app: &str) {
        self.stops.lock().unwrap_or_else(PoisonError::into_inner).remove(app);
    }
}

/// Releases an app's slot when the job's thread ends, however it ends.
pub struct JobGuard {
    jobs: Arc<JobRegistry>,
    app: String,
}

impl JobGuard {
    pub fn new(jobs: Arc<JobRegistry>, app: String) -> Self {
        Self { jobs, app }
    }
}

impl Drop for JobGuard {
    fn drop(&mut self) {
        self.jobs.release(&self.app);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use artcraft_launcher_core::protocol::{CANCELLED, PAUSED};

    #[test]
    fn a_second_job_for_the_same_app_is_rejected_until_the_first_releases() {
        let jobs = JobRegistry::new();
        assert!(jobs.claim("photocraft").is_some());
        // A duplicate tap while the first job runs (or waits for the installer) must not queue
        // a second download of the same app.
        assert!(jobs.claim("photocraft").is_none());
        // Other apps are unaffected: their downloads run in parallel.
        assert!(jobs.claim("vectorcraft").is_some());
        jobs.release("photocraft");
        assert!(jobs.claim("photocraft").is_some());
    }

    #[test]
    fn pause_and_cancel_reach_the_claimed_stop_from_any_thread() {
        let jobs = JobRegistry::new();
        let photo = jobs.claim("photocraft").unwrap();
        let vector = jobs.claim("vectorcraft").unwrap();
        assert!(jobs.stop_for("wordcraft").is_none());

        jobs.stop_for("photocraft").unwrap().pause();
        assert_eq!(photo.check(), Err(PAUSED.into()));

        jobs.stop_for("vectorcraft").unwrap().cancel();
        assert_eq!(vector.check(), Err(CANCELLED.into()));
    }

    #[test]
    fn active_counts_running_jobs() {
        let jobs = JobRegistry::new();
        assert_eq!(jobs.active(), 0);
        let _a = jobs.claim("photocraft");
        let _b = jobs.claim("vectorcraft");
        assert_eq!(jobs.active(), 2);
        jobs.release("photocraft");
        assert_eq!(jobs.active(), 1);
        jobs.release("vectorcraft");
        assert_eq!(jobs.active(), 0);
    }

    #[test]
    fn the_guard_releases_the_slot_on_drop_and_only_its_own_app() {
        let jobs = Arc::new(JobRegistry::new());
        let _photo = jobs.claim("photocraft").unwrap();
        let _vector = jobs.claim("vectorcraft").unwrap();
        {
            let _guard = JobGuard::new(jobs.clone(), "vectorcraft".to_string());
            assert!(jobs.claim("vectorcraft").is_none());
        }
        // Dropping VectorCraft's guard frees VectorCraft only; PhotoCraft's job still holds its
        // slot.
        assert!(jobs.claim("vectorcraft").is_some());
        assert!(jobs.claim("photocraft").is_none());
    }
}

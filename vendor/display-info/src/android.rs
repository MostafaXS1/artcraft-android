//! Android: the system reports one display through its own UI; this crate has no portable way
//! to enumerate it from a NativeActivity, so the desktop "full screen on monitor" picker sees
//! no monitors. The app still draws on the phone's display normally.

use crate::error::{DIError, DIResult};
use crate::DisplayInfo;

pub type ScreenRawHandle = ();

impl DisplayInfo {
    pub fn all() -> DIResult<Vec<DisplayInfo>> {
        Ok(Vec::new())
    }

    pub fn from_point(_x: i32, _y: i32) -> DIResult<DisplayInfo> {
        Err(DIError::new("display info is not available on Android"))
    }
}

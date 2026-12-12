//! Android has no system trash: every operation is refused with a clear error at run time.
//! Deleting to the trash is a desktop feature; the Android host routes file removal through
//! its document picker instead. The stub keeps the crate compiling on Android.

use std::borrow::Borrow;
use std::collections::HashSet;
use std::path::PathBuf;

use crate::{Error, TrashItem, TrashItemMetadata};

fn unsupported() -> Error {
    Error::Unknown { description: "the system trash is not available on Android".to_string() }
}

#[derive(Clone, Default, Debug)]
pub struct PlatformTrashContext;

impl PlatformTrashContext {
    pub const fn new() -> Self {
        Self
    }
}

impl crate::TrashContext {
    pub(crate) fn delete_all_canonicalized(&self, _full_paths: Vec<PathBuf>) -> Result<(), Error> {
        Err(unsupported())
    }
}

pub fn list() -> Result<Vec<TrashItem>, Error> {
    Err(unsupported())
}

pub fn is_empty() -> Result<bool, Error> {
    Ok(true)
}

pub fn trash_folders() -> Result<HashSet<PathBuf>, Error> {
    Ok(HashSet::new())
}

pub fn metadata(_item: &TrashItem) -> Result<TrashItemMetadata, Error> {
    Err(unsupported())
}

pub fn purge_all<I>(_items: I) -> Result<(), Error>
where
    I: IntoIterator,
    <I as IntoIterator>::Item: Borrow<TrashItem>,
{
    Err(unsupported())
}

pub fn restore_all<I>(_items: I) -> Result<(), Error>
where
    I: IntoIterator<Item = TrashItem>,
{
    Err(unsupported())
}

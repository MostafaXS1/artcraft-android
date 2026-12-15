use crate::message_dialog::MessageDialogResult;
use crate::FileHandle;
use std::future::Future;
#[cfg(not(target_family = "wasm"))]
use std::path::PathBuf;
use std::pin::Pin;

#[cfg(all(rfd_unixlike, not(feature = "gtk3"), not(feature = "gtk4")))]
mod linux;

#[cfg(all(rfd_unixlike, feature = "gtk3"))]
mod gtk3;
#[cfg(all(rfd_unixlike, feature = "gtk4"))]
mod gtk4;
#[cfg(target_os = "macos")]
mod macos;
#[cfg(target_family = "wasm")]
mod wasm;
#[cfg(target_os = "windows")]
mod win_cid;
// ArtCraft Android builder patch: upstream rfd ships no Android backend, so this stub lets desktop
// apps that call `rfd` directly still compile for `aarch64-linux-android`. Dialogs route through
// `rfd::artcraft_saf` (system Storage Access Framework) and resolve to "cancelled" without a launcher.
#[cfg(target_os = "android")]
mod android;
#[cfg(all(rfd_unixlike, not(feature = "gtk3"), not(feature = "gtk4")))]
mod xdg_desktop_portal;

//
// Sync
//

/// Dialog used to pick file/files
#[cfg(not(target_family = "wasm"))]
pub trait FilePickerDialogImpl {
    fn pick_file(self) -> Option<PathBuf>;
    fn pick_files(self) -> Option<Vec<PathBuf>>;
}

/// Dialog used to save file
#[cfg(not(target_family = "wasm"))]
pub trait FileSaveDialogImpl {
    fn save_file(self) -> Option<PathBuf>;
}

/// Dialog used to pick folder
#[cfg(not(target_family = "wasm"))]
pub trait FolderPickerDialogImpl {
    fn pick_folder(self) -> Option<PathBuf>;
    fn pick_folders(self) -> Option<Vec<PathBuf>>;
}

/// Dialog used to pick folder or files
#[cfg(target_os = "macos")]
pub trait FileOrFolderPickerDialogImpl {
    fn pick_file_or_folder(self) -> Option<PathBuf>;
    fn pick_files_or_folders(self) -> Option<Vec<PathBuf>>;
}

pub trait MessageDialogImpl {
    fn show(self) -> MessageDialogResult;
}

//
// Async
//

// Return type of async dialogs:
#[cfg(not(target_family = "wasm"))]
pub type DialogFutureType<T> = Pin<Box<dyn Future<Output = T> + Send>>;
#[cfg(target_family = "wasm")]
pub type DialogFutureType<T> = Pin<Box<dyn Future<Output = T>>>;

/// Dialog used to pick file/files
pub trait AsyncFilePickerDialogImpl {
    fn pick_file_async(self) -> DialogFutureType<Option<FileHandle>>;
    fn pick_files_async(self) -> DialogFutureType<Option<Vec<FileHandle>>>;
}

/// Dialog used to pick folder
#[cfg(not(target_family = "wasm"))]
pub trait AsyncFolderPickerDialogImpl {
    fn pick_folder_async(self) -> DialogFutureType<Option<FileHandle>>;
    fn pick_folders_async(self) -> DialogFutureType<Option<Vec<FileHandle>>>;
}

/// Dialog used to pick folder or files
#[cfg(target_os = "macos")]
pub trait AsyncFileOrFolderPickerDialogImpl {
    fn pick_file_or_folder_async(self) -> DialogFutureType<Option<FileHandle>>;
    fn pick_files_or_folders_async(self) -> DialogFutureType<Option<Vec<FileHandle>>>;
}

/// Dialog used to pick folder
pub trait AsyncFileSaveDialogImpl {
    fn save_file_async(self) -> DialogFutureType<Option<FileHandle>>;
}

pub trait AsyncMessageDialogImpl {
    fn show_async(self) -> DialogFutureType<MessageDialogResult>;
}

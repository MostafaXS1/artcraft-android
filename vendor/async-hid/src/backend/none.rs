//! Stub backend for platforms async-hid has no backend for (Android, wasm hosts compiled
//! natively, ...). Added by the ArtCraft Android builder: without it the generated backend
//! enums are empty on such targets and the macro's matches are non-exhaustive. Every
//! operation fails with a message error, so callers see "no devices" and the feature is
//! silently absent, exactly as when no HID device is connected.

use std::future::Future;

use futures_lite::stream::Boxed;

use crate::backend::{Backend, DeviceInfoStream};
use crate::device_info::DeviceId;
use crate::traits::{AsyncHidFeatureHandle, AsyncHidRead, AsyncHidWrite};
use crate::{DeviceEvent, DeviceInfo, HidError, HidResult};

fn unsupported<T>() -> HidResult<T> {
    Err(HidError::message("async-hid has no backend for this platform"))
}

/// The stub backend selected where no platform backend is compiled in.
#[derive(Debug, Default)]
pub struct NoneBackend;

pub struct NoneReader;
pub struct NoneWriter;
pub struct NoneFeatureHandle;

impl Backend for NoneBackend {
    type Reader = NoneReader;
    type Writer = NoneWriter;
    type FeatureHandle = NoneFeatureHandle;

    fn enumerate(&self) -> impl Future<Output = HidResult<DeviceInfoStream>> + Send {
        async { unsupported() }
    }

    fn watch(&self) -> HidResult<Boxed<DeviceEvent>> {
        unsupported()
    }

    fn query_info(
        &self,
        _id: &DeviceId,
    ) -> impl Future<Output = HidResult<Vec<DeviceInfo>>> + Send {
        async { unsupported() }
    }

    fn open(
        &self,
        _id: &DeviceId,
        _read: bool,
        _write: bool,
    ) -> impl Future<Output = HidResult<(Option<Self::Reader>, Option<Self::Writer>)>> + Send {
        async { unsupported() }
    }

    fn open_feature_handle(
        &self,
        _id: &DeviceId,
    ) -> impl Future<Output = HidResult<Self::FeatureHandle>> + Send {
        async { unsupported() }
    }
}

impl AsyncHidRead for NoneReader {
    fn read_input_report<'a>(
        &'a mut self,
        _buf: &'a mut [u8],
    ) -> impl Future<Output = HidResult<usize>> + Send + 'a {
        async { unsupported() }
    }
}

impl AsyncHidWrite for NoneWriter {
    fn write_output_report<'a>(
        &'a mut self,
        _buf: &'a [u8],
    ) -> impl Future<Output = HidResult<()>> + Send + 'a {
        async { unsupported() }
    }
}

impl AsyncHidFeatureHandle for NoneFeatureHandle {
    fn read_feature_report<'a>(
        &'a mut self,
        _buf: &'a mut [u8],
    ) -> impl Future<Output = HidResult<usize>> + Send + 'a {
        async { unsupported() }
    }

    fn write_feature_report<'a>(
        &'a mut self,
        _buf: &'a [u8],
    ) -> impl Future<Output = HidResult<()>> + Send + 'a {
        async { unsupported() }
    }
}

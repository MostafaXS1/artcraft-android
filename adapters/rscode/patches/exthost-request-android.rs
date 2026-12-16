//! request.rs on Android: no curl binary and no Rust HTTP client is linked, so `send` calls the Java host's
//! `HttpBridge.httpFetch` static (HttpURLConnection, which applies the system proxy and trust store) through JNI.
//! The VM handle comes from the android-activity runtime's global `ndk_context`, so no vendor change is needed.
//! Until the Java host implements `httpFetch` every request fails with an error naming it; there is no system
//! proxy reader and no GSS-API binding either.

use anyhow::{Context, bail};
use jni::{
    JNIEnv,
    objects::{JClass, JObject, JString},
};

use super::{Request, Response, SessionProxy};

/// proxy-agent asks only when neither `http.proxy` nor the proxy variables name a proxy; Android's proxy is read
/// by the Java networking stack, not here, so there is nothing to resolve.
pub(super) fn resolve_proxy_with(_url: &str, _proxy: Option<&SessionProxy>) -> Option<String> {
    Some("DIRECT".to_owned())
}

// No GSS-API binding on Android, as on Linux: a proxy that needs Kerberos fails.
pub(super) fn lookup_kerberos_authorization(_spn: &str) -> anyhow::Result<String> {
    bail!("Kerberos is not available on Android")
}

pub(super) fn send(options: &Request, proxy: Option<&SessionProxy>, proxy_authorization: Option<&str>) -> anyhow::Result<Response> {
    // The Java stack applies the system proxy itself; an explicit `http.proxy` cannot be forwarded through
    // `httpFetch` yet, so fail loudly instead of silently bypassing the user's proxy.
    if proxy.is_some_and(|proxy| !proxy.rules.is_empty()) {
        bail!("HTTP requests with an explicit proxy are not available on Android yet (HttpBridge.httpFetch takes no proxy)");
    }
    check_headers(options.headers, proxy_authorization)?;
    let envelope = java_fetch(options, proxy_authorization).context("HTTP requests are not available on Android")?;
    parse_envelope(&envelope)
}

/// Node's http refuses these (`ERR_INVALID_CHAR`); curl would end the header there and the Java host would throw.
fn check_headers(headers: &[(&str, &str)], proxy_authorization: Option<&str>) -> anyhow::Result<()> {
    let extra = proxy_authorization.map(|authorization| ("Proxy-Authorization", authorization));
    for (name, value) in headers.iter().copied().chain(extra) {
        if format!("{name}{value}").contains(['\r', '\n', '\0']) {
            bail!("Invalid character in header content [\"{name}\"]");
        }
    }
    Ok(())
}

/// The request headers as the `httpFetch` JSON argument: `[["Name", "value"], ...]`; the proxy authorization is
/// appended as a `Proxy-Authorization` header, as curl's `--proxy-header` does on Linux.
fn headers_json(headers: &[(&str, &str)], proxy_authorization: Option<&str>) -> String {
    let mut all: Vec<[&str; 2]> = headers.iter().map(|(name, value)| [*name, *value]).collect();
    if let Some(authorization) = proxy_authorization {
        all.push(["Proxy-Authorization", authorization]);
    }
    // Serializing `&str` pairs cannot fail; fall back to no headers rather than refusing the request.
    serde_json::to_string(&all).unwrap_or_else(|_| "[]".to_owned())
}

/// Calls the Java host's `HttpBridge.httpFetch` and returns its response envelope verbatim.
fn java_fetch(options: &Request, proxy_authorization: Option<&str>) -> anyhow::Result<String> {
    let headers = headers_json(options.headers, proxy_authorization);
    let timeout_ms = options.timeout.as_millis().min(i64::MAX as u128) as i64;
    let body = options.body.unwrap_or_default();

    let vm = android_vm().context("cannot reach the JVM")?;
    let mut guard = vm.attach_current_thread().context("cannot attach the calling thread to the JVM")?;
    let env = &mut *guard;
    let result = (|| {
        let context = context_object(env)?;
        let class = bridge_class(env, &context)?;
        let url = env.new_string(options.url)?;
        let method = env.new_string(options.method)?;
        let headers = env.new_string(&headers)?;
        let body = env.byte_array_from_slice(body)?;
        let response = env
            .call_static_method(
                &class,
                "httpFetch",
                "(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;[BJ)Ljava/lang/String;",
                &[(&url).into(), (&method).into(), (&headers).into(), (&body).into(), timeout_ms.into()],
            )
            .context("HttpBridge.httpFetch is not implemented in the Java host")?;
        let response = response.l()?;
        if response.is_null() {
            bail!("HttpBridge.httpFetch returned null: the request did not complete (network, TLS or timeout; see logcat)");
        }
        let response = JString::from(response);
        let text = env.get_string(&response)?;
        Ok(text.into())
    })();
    clear_exception(env);
    result.context("cannot complete the HTTP request through the Java host")
}

/// Streams a GET response straight into `dest` through the Java host's `HttpBridge.httpDownload`
/// (extension VSIX downloads are too large to buffer and base64 through the JNI string).
pub(super) fn download(url: &str, headers: &[(&str, &str)], dest: &std::path::Path) -> anyhow::Result<u16> {
    let headers = headers_json(headers, None);
    let timeout_ms = 60_000i64;
    let vm = android_vm().context("cannot reach the JVM")?;
    let mut guard = vm.attach_current_thread().context("cannot attach the calling thread to the JVM")?;
    let env = &mut *guard;
    let result = (|| -> anyhow::Result<u16> {
        let context = context_object(env)?;
        let class = bridge_class(env, &context)?;
        let url = env.new_string(url)?;
        let headers = env.new_string(&headers)?;
        let dest = env.new_string(dest.to_string_lossy().as_ref())?;
        let status = env
            .call_static_method(
                &class,
                "httpDownload",
                "(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;J)I",
                &[(&url).into(), (&headers).into(), (&dest).into(), timeout_ms.into()],
            )
            .context("HttpBridge.httpDownload is not implemented in the Java host")?
            .i()?;
        if status < 0 {
            bail!("HttpBridge.httpDownload failed (code {status}; see logcat)");
        }
        let status = u16::try_from(status).context("HttpBridge.httpDownload returned an out-of-range status")?;
        Ok(status)
    })();
    clear_exception(env);
    result.context("cannot download the file through the Java host")
}

/// The android-activity runtime's global context, or an error outside the app process (host unit tests, a bare
/// device test binary) where `ndk_context` was never initialized.
fn android_context() -> anyhow::Result<ndk_context::AndroidContext> {
    // `ndk_context::android_context` panics when uninitialized; report that as an error instead of unwinding.
    std::panic::catch_unwind(std::panic::AssertUnwindSafe(ndk_context::android_context))
        .map_err(|_| anyhow::anyhow!("no Android runtime context: ndk_context is not initialized"))
}

/// The JVM of the app process, from the android-activity runtime's global context.
fn android_vm() -> anyhow::Result<jni::JavaVM> {
    let context = android_context()?;
    // SAFETY: the pointer comes from android-activity's init and stays valid for the process lifetime, the same
    // guarantee gpui_android's JniBridge relies on for its own `from_raw`.
    Ok(unsafe { jni::JavaVM::from_raw(context.vm().cast()) }?)
}

/// The `ndk_context` application object as a JNI reference, for reaching the app class loader below.
fn context_object<'local>(_env: &mut JNIEnv<'local>) -> anyhow::Result<JObject<'local>> {
    let context = android_context()?;
    // SAFETY: a global reference owned by android-activity, valid for the process lifetime; wrapping it as a
    // local never frees it, as in gpui_android's `JniBridge::activity`.
    Ok(unsafe { JObject::from_raw(context.context() as jni::sys::jobject) })
}

/// `com.artcraft.rscode.HttpBridge` through the app class loader. `find_class` from an attached native thread uses
/// the bootstrap loader, which cannot see app classes; the application object loads them, as in gpui_android's
/// `JniBridge::class`.
fn bridge_class<'local>(env: &mut JNIEnv<'local>, context: &JObject<'local>) -> anyhow::Result<JClass<'local>> {
    let loader = env.call_method(context, "getClassLoader", "()Ljava/lang/ClassLoader;", &[])?.l()?;
    let name = env.new_string("com.artcraft.rscode.HttpBridge")?;
    let bridge = env.call_method(&loader, "loadClass", "(Ljava/lang/String;)Ljava/lang/Class;", &[(&name).into()])?.l()?;
    Ok(JClass::from(bridge))
}

/// Clears a pending Java exception after logging it, so later JNI calls do not trip on it; as in gpui_android.
fn clear_exception(env: &mut JNIEnv<'_>) {
    if env.exception_check().unwrap_or(false) {
        let _ = env.exception_describe();
        let _ = env.exception_clear();
    }
}

/// The Java host's response envelope, `{"status":200,"body":"<base64>"}`, as a `Response`.
/// Note: v1.151.0.1 `Response` has only `status`/`body` (no headers field), so response headers cannot be
/// surfaced even if the envelope carried them; the Java envelope therefore carries status + body only.
fn parse_envelope(envelope: &str) -> anyhow::Result<Response> {
    let envelope: serde_json::Value = serde_json::from_str(envelope).context("HttpBridge.httpFetch returned an envelope that is not JSON")?;
    let status = envelope["status"].as_u64().context("HttpBridge.httpFetch returned an envelope without a status")?;
    let status = u16::try_from(status).map_err(|_| anyhow::anyhow!("HttpBridge.httpFetch returned an out-of-range status: {status}"))?;
    let body = envelope["body"].as_str().context("HttpBridge.httpFetch returned an envelope without a body")?;
    use base64::Engine as _;
    let body = base64::engine::general_purpose::STANDARD.decode(body).context("HttpBridge.httpFetch returned a body that is not base64")?;
    Ok(Response { status, body })
}

#[cfg(test)]
mod tests {
    use base64::Engine as _;

    use super::super::{Request, SessionProxy};
    use super::{check_headers, headers_json, parse_envelope};

    #[test]
    fn headers_json_carries_the_proxy_authorization() {
        let headers = [("X-Market-Client-Id", "VSCode 1.147.0")];
        assert_eq!(
            headers_json(&headers, Some("Basic dTpw")),
            r#"[["X-Market-Client-Id","VSCode 1.147.0"],["Proxy-Authorization","Basic dTpw"]]"#
        );
        assert_eq!(headers_json(&[], None), "[]");
    }

    #[test]
    fn a_line_break_in_a_header_is_refused() {
        for (headers, proxy_authorization) in [(&[("X", "a\r\nX-Evil: 1")][..], None), (&[("X\n", "a")][..], None), (&[][..], Some("Basic a\0"))] {
            let error = check_headers(headers, proxy_authorization).err().expect("refused").to_string();
            assert!(error.starts_with("Invalid character in header content"), "{error}");
        }
    }

    #[test]
    fn envelope_status_and_body() {
        let body = base64::engine::general_purpose::STANDARD.encode(b"{\"a\": true}");
        let response = parse_envelope(&format!("{{\"status\":200,\"body\":\"{body}\"}}")).unwrap();
        assert_eq!(response.status, 200);
        assert_eq!(response.as_json().unwrap(), serde_json::json!({ "a": true }));
        assert!(parse_envelope(r#"{"status":"200","body":""}"#).is_err());
        assert!(parse_envelope(r#"{"status":200,"body":"!!!"}"#).is_err());
        assert!(parse_envelope("not json").is_err());
    }

    #[test]
    fn an_explicit_proxy_is_refused() {
        let proxy = SessionProxy { rules: "http://proxy:8080".into(), bypass_rules: "<local>".into() };
        let error = super::send(&Request::get("http://example.invalid/"), Some(&proxy), None).err().expect("refused").to_string();
        assert!(error.contains("explicit proxy"), "{error}");
    }
}

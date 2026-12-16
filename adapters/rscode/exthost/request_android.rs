//! request.rs `send` through Android's `HttpURLConnection` (RSCodeHttp.request in the APK): the
//! system TLS trust store and proxies, without depending on a `curl` binary many devices lack.

use anyhow::{Context, bail};

use super::{Request, Response, SessionProxy};

pub(super) fn resolve_proxy_with(_url: &str, proxy: Option<&SessionProxy>) -> Option<String> {
    let proxy = proxy?;
    let rules = proxy.rules.trim();
    if rules.is_empty() {
        return Some("DIRECT".to_owned());
    }
    let first = rules
        .split(';')
        .map(str::trim)
        .find(|rule| !rule.is_empty())
        .unwrap_or(rules);
    let (scheme, address) = if let Some((key, value)) = first.split_once('=') {
        let key = key.trim();
        if matches!(key, "http" | "https" | "socks" | "socks4" | "socks5") {
            (key, value.trim())
        } else {
            ("http", first)
        }
    } else if let Some((scheme, address)) = first.split_once("://") {
        (scheme.trim(), address.trim())
    } else {
        ("http", first)
    };
    let address = address.trim_end_matches('/');
    if address.is_empty() {
        return Some("DIRECT".to_owned());
    }
    Some(if matches!(scheme, "socks" | "socks4" | "socks5") {
        format!("SOCKS5 {address}")
    } else {
        format!("PROXY {address}")
    })
}

pub(super) fn lookup_kerberos_authorization(_spn: &str) -> anyhow::Result<String> {
    bail!("Kerberos is not available on Android")
}

pub(super) fn send(
    options: &Request,
    proxy: Option<&SessionProxy>,
    proxy_authorization: Option<&str>,
) -> anyhow::Result<Response> {
    let timeout = i32::try_from(options.timeout.as_secs().max(1)).unwrap_or(i32::MAX);
    let (status, body) = jni_request(
        options.method,
        options.url,
        options.headers,
        options.body,
        timeout,
        proxy.map(|proxy| proxy.rules.as_str()),
        proxy.map(|proxy| proxy.bypass_rules.as_str()),
        proxy_authorization,
    )?;
    if status < 0 {
        bail!("{}", String::from_utf8_lossy(&body));
    }
    let status = u16::try_from(status)
        .ok()
        .filter(|status| *status >= 100)
        .context("Android HTTP request returned no status")?;
    Ok(Response { status, body })
}

/// Streams a GET response straight to `dest` through RSCodeHttp.download (no whole-body
/// buffer in the Java or native heap), used for extension VSIX downloads.
pub(super) fn download(
    url: &str,
    headers: &[(&str, &str)],
    dest: &std::path::Path,
    proxy: Option<&SessionProxy>,
    proxy_authorization: Option<&str>,
) -> anyhow::Result<u16> {
    let status = jni_download(
        url,
        headers,
        dest,
        proxy.map(|proxy| proxy.rules.as_str()),
        proxy.map(|proxy| proxy.bypass_rules.as_str()),
        proxy_authorization,
        600,
    )?;
    if status < 0 {
        bail!("Android HTTP download failed (code {status}; see logcat)");
    }
    let status = u16::try_from(status).context("Android HTTP download returned an out-of-range status")?;
    Ok(status)
}

fn jni_download(
    url: &str,
    headers: &[(&str, &str)],
    dest: &std::path::Path,
    proxy_rules: Option<&str>,
    proxy_bypass: Option<&str>,
    proxy_authorization: Option<&str>,
    timeout: i32,
) -> anyhow::Result<i32> {
    use jni::objects::{JClass, JObject, JObjectArray, JString, JValue};
    use jni::JavaVM;

    fn string_array<'local>(
        env: &mut jni::JNIEnv<'local>,
        values: &[&str],
    ) -> jni::errors::Result<JObjectArray<'local>> {
        let array = env.new_object_array(
            values.len() as i32,
            "java/lang/String",
            JObject::null(),
        )?;
        for (index, value) in values.iter().enumerate() {
            let string = env.new_string(*value)?;
            env.set_object_array_element(&array, index as i32, &string)?;
        }
        Ok(array)
    }

    let context = ndk_context::android_context();
    // SAFETY: ndk-context exposes the process's live JavaVM pointer for the lifetime of the runtime.
    let vm = unsafe { JavaVM::from_raw(context.vm().cast()) }
        .map_err(|error| anyhow::anyhow!("Android JavaVM unavailable: {error}"))?;
    let mut env = vm
        .attach_current_thread()
        .map_err(|error| anyhow::anyhow!("attach Android download thread: {error}"))?;
    // SAFETY: the context jobject is a global reference owned by android-activity for the process
    // lifetime; borrow it without dropping it.
    let context_ref = std::mem::ManuallyDrop::new(unsafe { JObject::from_raw(context.context().cast()) });

    env.with_local_frame(32, |env| -> anyhow::Result<i32> {
        let loader = env
            .call_method(
                &*context_ref,
                "getClassLoader",
                "()Ljava/lang/ClassLoader;",
                &[],
            )?
            .l()?;
        let class_name = env.new_string("com.artcraft.rscode.RSCodeHttp")?;
        let class_object = env
            .call_method(
                &loader,
                "loadClass",
                "(Ljava/lang/String;)Ljava/lang/Class;",
                &[JValue::Object(&class_name)],
            )?
            .l()?;
        let class = JClass::from(class_object);

        let url_string = env.new_string(url)?;
        let dest_string = env.new_string(dest.to_string_lossy().as_ref())?;
        let names: Vec<&str> = headers.iter().map(|(name, _)| *name).collect();
        let values: Vec<&str> = headers.iter().map(|(_, value)| *value).collect();
        let names_array = string_array(env, &names)?;
        let values_array = string_array(env, &values)?;
        let rules_string = match proxy_rules {
            Some(rules) => Some(env.new_string(rules)?),
            None => None,
        };
        let bypass_string = match proxy_bypass {
            Some(bypass) => Some(env.new_string(bypass)?),
            None => None,
        };
        let auth_string = match proxy_authorization {
            Some(auth) => Some(env.new_string(auth)?),
            None => None,
        };

        let null = JObject::null();
        let rules_object: &JObject = match &rules_string {
            Some(value) => AsRef::<JObject>::as_ref(value),
            None => &null,
        };
        let bypass_object: &JObject = match &bypass_string {
            Some(value) => AsRef::<JObject>::as_ref(value),
            None => &null,
        };
        let auth_object: &JObject = match &auth_string {
            Some(value) => AsRef::<JObject>::as_ref(value),
            None => &null,
        };

        let arguments = [
            JValue::Object(&url_string),
            JValue::Object(&names_array),
            JValue::Object(&values_array),
            JValue::Object(&dest_string),
            JValue::Int(timeout),
            JValue::Object(rules_object),
            JValue::Object(bypass_object),
            JValue::Object(auth_object),
        ];
        let status = env.call_static_method(
            &class,
            "download",
            "(Ljava/lang/String;[Ljava/lang/String;[Ljava/lang/String;Ljava/lang/String;ILjava/lang/String;Ljava/lang/String;Ljava/lang/String;)I",
            &arguments,
        )?;
        Ok(status.i()?)
    })
}

fn jni_request(
    method: &str,
    url: &str,
    headers: &[(&str, &str)],
    body: Option<&[u8]>,
    timeout: i32,
    proxy_rules: Option<&str>,
    proxy_bypass: Option<&str>,
    proxy_authorization: Option<&str>,
) -> anyhow::Result<(i32, Vec<u8>)> {
    use jni::objects::{JByteArray, JClass, JObject, JObjectArray, JString, JValue, JValueOwned};
    use jni::JavaVM;

    fn string_array<'local>(
        env: &mut jni::JNIEnv<'local>,
        values: &[&str],
    ) -> jni::errors::Result<JObjectArray<'local>> {
        let array = env.new_object_array(
            values.len() as i32,
            "java/lang/String",
            JObject::null(),
        )?;
        for (index, value) in values.iter().enumerate() {
            let string = env.new_string(*value)?;
            env.set_object_array_element(&array, index as i32, &string)?;
        }
        Ok(array)
    }

    let context = ndk_context::android_context();
    // SAFETY: ndk-context exposes the process's live JavaVM pointer for the lifetime of the runtime.
    let vm = unsafe { JavaVM::from_raw(context.vm().cast()) }
        .map_err(|error| anyhow::anyhow!("Android JavaVM unavailable: {error}"))?;
    let mut env = vm
        .attach_current_thread()
        .map_err(|error| anyhow::anyhow!("attach Android request thread: {error}"))?;
    // SAFETY: the context jobject is a global reference owned by android-activity for the process
    // lifetime; borrow it without dropping it.
    let context_ref = std::mem::ManuallyDrop::new(unsafe { JObject::from_raw(context.context().cast()) });

    env.with_local_frame(32, |env| -> anyhow::Result<(i32, Vec<u8>)> {
        let loader = env
            .call_method(
                &*context_ref,
                "getClassLoader",
                "()Ljava/lang/ClassLoader;",
                &[],
            )?
            .l()?;
        let class_name = env.new_string("com.artcraft.rscode.RSCodeHttp")?;
        let class_object = env
            .call_method(
                &loader,
                "loadClass",
                "(Ljava/lang/String;)Ljava/lang/Class;",
                &[JValue::Object(&class_name)],
            )?
            .l()?;
        let class = JClass::from(class_object);

        let method_string = env.new_string(method)?;
        let url_string = env.new_string(url)?;
        let names: Vec<&str> = headers.iter().map(|(name, _)| *name).collect();
        let values: Vec<&str> = headers.iter().map(|(_, value)| *value).collect();
        let names_array = string_array(env, &names)?;
        let values_array = string_array(env, &values)?;
        let body_array = match body {
            Some(bytes) => Some(env.byte_array_from_slice(bytes)?),
            None => None,
        };
        let rules_string = match proxy_rules {
            Some(rules) => Some(env.new_string(rules)?),
            None => None,
        };
        let bypass_string = match proxy_bypass {
            Some(bypass) => Some(env.new_string(bypass)?),
            None => None,
        };
        let auth_string = match proxy_authorization {
            Some(auth) => Some(env.new_string(auth)?),
            None => None,
        };
        let result = env.new_int_array(1)?;

        let null = JObject::null();
        let body_object: &JObject = match &body_array {
            Some(array) => AsRef::<JObject>::as_ref(array),
            None => &null,
        };
        let rules_object: &JObject = match &rules_string {
            Some(value) => AsRef::<JObject>::as_ref(value),
            None => &null,
        };
        let bypass_object: &JObject = match &bypass_string {
            Some(value) => AsRef::<JObject>::as_ref(value),
            None => &null,
        };
        let auth_object: &JObject = match &auth_string {
            Some(value) => AsRef::<JObject>::as_ref(value),
            None => &null,
        };

        let arguments = [
            JValue::Object(&method_string),
            JValue::Object(&url_string),
            JValue::Object(&names_array),
            JValue::Object(&values_array),
            JValue::Object(body_object),
            JValue::Int(timeout),
            JValue::Object(rules_object),
            JValue::Object(bypass_object),
            JValue::Object(auth_object),
            JValue::Object(&result),
        ];
        let response = env.call_static_method(
            &class,
            "request",
            "(Ljava/lang/String;Ljava/lang/String;[Ljava/lang/String;[Ljava/lang/String;[BILjava/lang/String;Ljava/lang/String;Ljava/lang/String;[I)[B",
            &arguments,
        )?;
        let response_object = match response {
            JValueOwned::Object(object) => object,
            _ => bail!("RSCodeHttp.request returned no bytes"),
        };
        let bytes = if response_object.is_null() {
            Vec::new()
        } else {
            let array = JByteArray::from(response_object);
            env.convert_byte_array(&array)?
        };
        let mut status = [0i32; 1];
        env.get_int_array_region(&result, 0, &mut status)?;
        Ok((status[0], bytes))
    })
}

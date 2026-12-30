//! Localhost HTTP range proxy for the bundled static musl Tectonic binary.
//!
//! Static musl binaries cannot use Android's Bionic DNS (`/etc/resolv.conf` does not exist on
//! Android) or Android's system CA store. Running a tiny HTTP/1.1 forwarder inside the native
//! Android process lets Tectonic fetch on-demand TeX bundle byte ranges over `127.0.0.1` while
//! `ureq` (with `rustls` + `webpki-roots`) handles DNS and TLS natively through Android.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::sync::{Arc, OnceLock};
use std::time::Duration;

const RELAY_BUNDLE_URL: &str = "https://relay.fullyjustified.net/default_bundle_v33.tar";
const USER_AGENT: &str = "tectonic/0.17.0";
const MAX_REQUEST_HEADERS: usize = 64;

/// Handle keeping the local proxy listener alive.
pub struct Proxy {
    bundle_url: String,
}

impl Proxy {
    pub fn bundle_url(&self) -> &str {
        &self.bundle_url
    }
}

/// Start the localhost range proxy on an ephemeral port.
pub fn start() -> std::io::Result<Proxy> {
    let listener = TcpListener::bind("127.0.0.1:0")?;
    let port = listener.local_addr()?.port();
    let agent = Arc::new(
        ureq::AgentBuilder::new()
            .timeout_connect(Duration::from_secs(15))
            .timeout_read(Duration::from_secs(60))
            .timeout_write(Duration::from_secs(30))
            .max_idle_connections(16)
            .max_idle_connections_per_host(8)
            .user_agent(USER_AGENT)
            .build(),
    );
    let resolved_base = Arc::new(OnceLock::<String>::new());

    std::thread::Builder::new()
        .name("rustytex-tectonic-proxy".to_owned())
        .spawn(move || {
            for incoming in listener.incoming() {
                let Ok(stream) = incoming else {
                    continue;
                };
                let agent = Arc::clone(&agent);
                let resolved_base = Arc::clone(&resolved_base);
                std::thread::spawn(move || {
                    if let Err(err) = handle_client(stream, &agent, &resolved_base) {
                        log::debug!("tectonic proxy request error: {err}");
                    }
                });
            }
        })?;

    Ok(Proxy {
        bundle_url: format!("http://127.0.0.1:{port}/bundle"),
    })
}

fn resolve_base(agent: &ureq::Agent, cache: &OnceLock<String>) -> String {
    if let Some(url) = cache.get() {
        return url.clone();
    }
    // Probe the small `.index.gz` redirect once so subsequent byte-range requests hit the CDN
    // host directly without repeating a 302 round-trip on every single TeX file.
    let probe = format!("{RELAY_BUNDLE_URL}.index.gz");
    if let Ok(resp) = agent.head(&probe).call() {
        let final_url = resp.get_url().to_owned();
        if let Some(base) = final_url.strip_suffix(".index.gz") {
            let _ = cache.set(base.to_owned());
            return base.to_owned();
        }
    }
    RELAY_BUNDLE_URL.to_owned()
}

fn handle_client(
    mut stream: TcpStream,
    agent: &ureq::Agent,
    resolved_base: &OnceLock<String>,
) -> std::io::Result<()> {
    stream.set_read_timeout(Some(Duration::from_secs(30)))?;
    stream.set_write_timeout(Some(Duration::from_secs(60)))?;

    let mut reader = BufReader::new(stream.try_clone()?);
    let mut request_line = String::new();
    if reader.read_line(&mut request_line)? == 0 {
        return Ok(());
    }
    let mut parts = request_line.split_whitespace();
    let method = parts.next().unwrap_or("");
    let path = parts.next().unwrap_or("");
    if (method != "GET" && method != "HEAD") || !path.starts_with("/bundle") {
        return write_simple(&mut stream, 404, "Not Found");
    }

    let mut range_header = None;
    for _ in 0..MAX_REQUEST_HEADERS {
        let mut line = String::new();
        if reader.read_line(&mut line)? == 0 || line == "\r\n" || line == "\n" {
            break;
        }
        if let Some((name, value)) = line.split_once(':') {
            if name.eq_ignore_ascii_case("range") {
                range_header = Some(value.trim().to_owned());
            }
        }
    }

    let suffix = path.strip_prefix("/bundle").unwrap_or("");
    // Allow only expected Tectonic bundle paths (exact tar, index, or checksum).
    if suffix != "" && suffix != ".index.gz" && suffix != ".sha256sum" {
        return write_simple(&mut stream, 403, "Forbidden");
    }
    let base = resolve_base(agent, resolved_base);
    let target = format!("{base}{suffix}");

    let mut req = if method == "HEAD" {
        agent.head(&target)
    } else {
        agent.get(&target)
    };
    if let Some(ref range) = range_header {
        req = req.set("Range", range);
    }

    let resp = match req.call() {
        Ok(r) => r,
        Err(ureq::Error::Status(code, r)) => {
            let status_text = r.status_text().to_owned();
            return write_simple(&mut stream, code, &status_text);
        }
        Err(err) => {
            log::warn!("tectonic proxy upstream failed for {target}: {err}");
            return write_simple(&mut stream, 502, "Bad Gateway");
        }
    };

    let status = resp.status();
    let status_text = resp.status_text().to_owned();
    let mut header_buf = format!("HTTP/1.1 {status} {status_text}\r\n");
    for name in [
        "Content-Type",
        "Content-Length",
        "Content-Range",
        "Accept-Ranges",
        "ETag",
        "Last-Modified",
    ] {
        if let Some(val) = resp.header(name) {
            header_buf.push_str(name);
            header_buf.push_str(": ");
            header_buf.push_str(val);
            header_buf.push_str("\r\n");
        }
    }
    header_buf.push_str("Connection: close\r\n\r\n");
    stream.write_all(header_buf.as_bytes())?;

    if method != "HEAD" {
        let mut upstream = resp.into_reader();
        let mut buf = [0u8; 32 * 1024];
        loop {
            let n = upstream.read(&mut buf)?;
            if n == 0 {
                break;
            }
            stream.write_all(&buf[..n])?;
        }
    }
    stream.flush()
}

fn write_simple(stream: &mut TcpStream, code: u16, reason: &str) -> std::io::Result<()> {
    let body = format!("{code} {reason}\n");
    let resp = format!(
        "HTTP/1.1 {code} {reason}\r\nContent-Type: text/plain\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
        body.len()
    );
    stream.write_all(resp.as_bytes())?;
    stream.flush()
}

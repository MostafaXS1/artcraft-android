package com.artcraft.rscode;

import android.util.Log;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.InetSocketAddress;
import java.net.Proxy;
import java.net.URL;
import java.util.Locale;
import java.util.zip.GZIPInputStream;
import java.util.zip.InflaterInputStream;

/**
 * HTTP requests for the extension host's request service (Open VSX search and extension
 * downloads), run in-process instead of spawning a {@code curl} binary that many Android
 * devices do not ship.
 *
 * <p>Called from native code on a background thread via JNI as
 * {@code RSCodeHttp.request(...)}. Returns the response body bytes and writes the HTTP
 * status into {@code result[0]}; on failure {@code result[0]} is -1 and the returned bytes
 * are the UTF-8 error message.</p>
 */
public final class RSCodeHttp {
    private static final String TAG = "RSCodeHttp";
    private static final int MAX_REDIRECTS = 10;
    private static final int MAX_TIMEOUT_SECONDS = 600;
    /** Largest response request() buffers in the heap; bigger bodies belong in download(). */
    private static final int MAX_BUFFERED_BYTES = 64 * 1024 * 1024;

    private static final class ResponseTooLargeException extends IOException {
        ResponseTooLargeException() {
            super("response too large");
        }
    }

    private RSCodeHttp() {}

    public static byte[] request(
            String method,
            String urlText,
            String[] headerNames,
            String[] headerValues,
            byte[] body,
            int timeoutSeconds,
            String proxyRules,
            String proxyBypass,
            String proxyAuthorization,
            int[] result) {
        if (result != null) {
            result[0] = -1;
        }
        try {
            if (urlText == null || urlText.isEmpty()) {
                return error("Empty request URL");
            }
            String requestMethod = (method == null || method.isEmpty())
                    ? "GET"
                    : method.toUpperCase(Locale.ROOT);
            int timeoutMs = Math.max(1, Math.min(timeoutSeconds, MAX_TIMEOUT_SECONDS)) * 1000;
            boolean allowInsecureRedirect = !urlText.regionMatches(true, 0, "https://", 0, 8);
            URL current = new URL(urlText);
            String currentMethod = requestMethod;
            byte[] currentBody = body;
            boolean dropCredentials = false;

            for (int redirect = 0; ; redirect++) {
                Proxy.Type proxyType = Proxy.Type.HTTP;
                Proxy proxy = chooseProxy(current, proxyRules, proxyBypass);
                HttpURLConnection connection;
                if (proxy == null) {
                    connection = (HttpURLConnection) current.openConnection();
                } else {
                    connection = (HttpURLConnection) current.openConnection(proxy);
                    proxyType = proxy.type();
                }
                connection.setInstanceFollowRedirects(false);
                connection.setConnectTimeout(timeoutMs);
                connection.setReadTimeout(timeoutMs);
                connection.setUseCaches(false);
                connection.setRequestMethod(currentMethod);

                boolean hasAcceptEncoding = false;
                if (headerNames != null && headerValues != null) {
                    int count = Math.min(headerNames.length, headerValues.length);
                    for (int i = 0; i < count; i++) {
                        String name = headerNames[i];
                        String value = headerValues[i];
                        if (name == null || value == null || name.isEmpty()) {
                            continue;
                        }
                        if (name.equalsIgnoreCase("Content-Length") || name.equalsIgnoreCase("Host")) {
                            continue;
                        }
                        if (dropCredentials && isCredentialHeader(name)) {
                            continue;
                        }
                        if (name.equalsIgnoreCase("Accept-Encoding")) {
                            hasAcceptEncoding = true;
                        }
                        connection.setRequestProperty(name, value);
                    }
                }
                if (!hasAcceptEncoding) {
                    connection.setRequestProperty("Accept-Encoding", "gzip");
                }
                if (proxyAuthorization != null
                        && !proxyAuthorization.isEmpty()
                        && proxyType != Proxy.Type.DIRECT
                        && proxy != null) {
                    connection.setRequestProperty("Proxy-Authorization", proxyAuthorization);
                }

                boolean sendsBody = currentMethod.equals("POST")
                        || currentMethod.equals("PUT")
                        || currentMethod.equals("PATCH")
                        || (currentBody != null && currentBody.length > 0);
                if (sendsBody) {
                    byte[] payload = currentBody == null ? new byte[0] : currentBody;
                    connection.setDoOutput(true);
                    connection.setFixedLengthStreamingMode(payload.length);
                    try (OutputStream out = connection.getOutputStream()) {
                        out.write(payload);
                    }
                }

                int status = connection.getResponseCode();
                if (isRedirect(status)) {
                    String location = connection.getHeaderField("Location");
                    if (location != null && !location.isEmpty()) {
                        if (redirect >= MAX_REDIRECTS) {
                            connection.disconnect();
                            return error("Too many redirects");
                        }
                        URL next = new URL(current, location);
                        String scheme = next.getProtocol().toLowerCase(Locale.ROOT);
                        if (!scheme.equals("http") && !scheme.equals("https")) {
                            connection.disconnect();
                            return error("Unsupported redirect scheme: " + scheme);
                        }
                        if (!allowInsecureRedirect && scheme.equals("http")) {
                            connection.disconnect();
                            return error("Refusing redirect from https to http");
                        }
                        if (status == 303
                                || ((status == 301 || status == 302)
                                        && !currentMethod.equals("GET")
                                        && !currentMethod.equals("HEAD"))) {
                            currentMethod = "GET";
                            currentBody = null;
                        }
                        // A different origin must not receive the caller's credentials; once
                        // dropped they stay dropped for the rest of the chain.
                        if (!sameOrigin(current, next)) {
                            dropCredentials = true;
                        }
                        connection.disconnect();
                        current = next;
                        continue;
                    }
                }

                if (result != null) {
                    result[0] = status;
                }
                byte[] responseBody;
                try {
                    responseBody = readBody(connection, status);
                } catch (ResponseTooLargeException tooLarge) {
                    connection.disconnect();
                    if (result != null) {
                        result[0] = -1;
                    }
                    return error("Response larger than " + (MAX_BUFFERED_BYTES / (1024 * 1024))
                            + " MB; use a download instead of buffering it");
                }
                connection.disconnect();
                return responseBody;
            }
        } catch (Throwable error) {
            if (result != null) {
                result[0] = -1;
            }
            return error(error);
        }
    }

    /**
     * Streams a GET response into {@code destPath} instead of buffering it in the Java
     * heap. Used for extension VSIX downloads, which can be far larger than the Dalvik
     * heap limit. Follows redirects (refusing https to http downgrades), writes a
     * temporary file and renames it into place. Returns the HTTP status, or a negative
     * code on failure (-1 error, -2 refused redirect, -3 file/rename setup error, -4
     * rename error).
     */
    public static int download(
            String urlText,
            String[] headerNames,
            String[] headerValues,
            String destPath,
            int timeoutSeconds,
            String proxyRules,
            String proxyBypass,
            String proxyAuthorization) {
        File temp = null;
        HttpURLConnection connection = null;
        try {
            if (urlText == null || urlText.isEmpty() || destPath == null || destPath.isEmpty()) {
                return -1;
            }
            int timeoutMs = Math.max(1, Math.min(timeoutSeconds, MAX_TIMEOUT_SECONDS)) * 1000;
            boolean allowInsecureRedirect = !urlText.regionMatches(true, 0, "https://", 0, 8);
            URL current = new URL(urlText);
            boolean dropCredentials = false;
            for (int redirect = 0; ; redirect++) {
                Proxy.Type proxyType = Proxy.Type.HTTP;
                Proxy proxy = chooseProxy(current, proxyRules, proxyBypass);
                if (proxy == null) {
                    connection = (HttpURLConnection) current.openConnection();
                } else {
                    connection = (HttpURLConnection) current.openConnection(proxy);
                    proxyType = proxy.type();
                }
                connection.setInstanceFollowRedirects(false);
                connection.setConnectTimeout(timeoutMs);
                connection.setReadTimeout(timeoutMs);
                connection.setUseCaches(false);
                connection.setRequestMethod("GET");

                if (headerNames != null && headerValues != null) {
                    int count = Math.min(headerNames.length, headerValues.length);
                    for (int i = 0; i < count; i++) {
                        String name = headerNames[i];
                        String value = headerValues[i];
                        if (name == null || value == null || name.isEmpty()) {
                            continue;
                        }
                        if (name.equalsIgnoreCase("Content-Length")
                                || name.equalsIgnoreCase("Host")
                                || name.equalsIgnoreCase("Accept-Encoding")) {
                            continue;
                        }
                        if (dropCredentials && isCredentialHeader(name)) {
                            continue;
                        }
                        connection.setRequestProperty(name, value);
                    }
                }
                // Keep the byte stream identical to the VSIX on disk; decode if a server ignores this.
                connection.setRequestProperty("Accept-Encoding", "identity");
                if (proxyAuthorization != null
                        && !proxyAuthorization.isEmpty()
                        && proxyType != Proxy.Type.DIRECT
                        && proxy != null) {
                    connection.setRequestProperty("Proxy-Authorization", proxyAuthorization);
                }

                int status = connection.getResponseCode();
                if (isRedirect(status)) {
                    String location = connection.getHeaderField("Location");
                    connection.disconnect();
                    connection = null;
                    if (location == null || location.isEmpty()) {
                        return -1;
                    }
                    if (redirect >= MAX_REDIRECTS) {
                        return -1;
                    }
                    URL next = new URL(current, location);
                    String scheme = next.getProtocol().toLowerCase(Locale.ROOT);
                    if (!scheme.equals("http") && !scheme.equals("https")) {
                        return -1;
                    }
                    if (!allowInsecureRedirect && scheme.equals("http")) {
                        return -2;
                    }
                    if (!sameOrigin(current, next)) {
                        dropCredentials = true;
                    }
                    current = next;
                    continue;
                }
                if (status < 200 || status >= 300) {
                    connection.disconnect();
                    connection = null;
                    return status;
                }

                File dest = new File(destPath);
                File parent = dest.getParentFile();
                if (parent != null && !parent.exists() && !parent.mkdirs()) {
                    connection.disconnect();
                    connection = null;
                    return -3;
                }
                temp = new File(destPath + ".part");
                InputStream raw = connection.getInputStream();
                InputStream stream = raw;
                String encoding = connection.getContentEncoding();
                if (encoding != null) {
                    String normalized = encoding.toLowerCase(Locale.ROOT).trim();
                    if (normalized.equals("gzip") || normalized.equals("x-gzip")) {
                        stream = new GZIPInputStream(raw);
                    } else if (normalized.equals("deflate")) {
                        stream = new InflaterInputStream(raw);
                    }
                }
                long written = 0;
                try (InputStream in = stream; FileOutputStream out = new FileOutputStream(temp)) {
                    byte[] buffer = new byte[65536];
                    int read;
                    while ((read = in.read(buffer)) != -1) {
                        out.write(buffer, 0, read);
                        written += read;
                    }
                } finally {
                    connection.disconnect();
                    connection = null;
                }
                if (dest.exists() && !dest.delete()) {
                    temp.delete();
                    return -3;
                }
                if (!temp.renameTo(dest)) {
                    temp.delete();
                    return -4;
                }
                temp = null;
                Log.i(TAG, "downloaded " + written + " bytes to " + dest.getName());
                return status;
            }
        } catch (Throwable error) {
            if (connection != null) {
                try {
                    connection.disconnect();
                } catch (Throwable ignored) {
                }
            }
            if (temp != null) {
                temp.delete();
            }
            Log.w(TAG, "download failed", error);
            return -1;
        }
    }

    private static boolean isCredentialHeader(String name) {
        return name.equalsIgnoreCase("Authorization")
                || name.equalsIgnoreCase("Proxy-Authorization")
                || name.equalsIgnoreCase("Cookie");
    }

    private static boolean sameOrigin(URL a, URL b) {
        return a.getProtocol().equalsIgnoreCase(b.getProtocol())
                && a.getHost().equalsIgnoreCase(b.getHost())
                && effectivePort(a) == effectivePort(b);
    }

    private static int effectivePort(URL url) {
        return url.getPort() != -1 ? url.getPort() : url.getDefaultPort();
    }

    private static boolean isRedirect(int status) {
        return status == 301 || status == 302 || status == 303 || status == 307 || status == 308;
    }

    private static byte[] error(Throwable error) {
        String message = error.getClass().getSimpleName();
        if (error.getMessage() != null && !error.getMessage().isEmpty()) {
            message += ": " + error.getMessage();
        }
        return error(message);
    }

    private static byte[] error(String message) {
        return message.getBytes(java.nio.charset.StandardCharsets.UTF_8);
    }

    private static byte[] readBody(HttpURLConnection connection, int status) throws IOException {
        if (status == 204 || status == 304) {
            return new byte[0];
        }
        InputStream raw;
        try {
            raw = status >= 400 ? connection.getErrorStream() : connection.getInputStream();
        } catch (IOException error) {
            raw = connection.getErrorStream();
            if (raw == null) {
                if (status >= 400) {
                    return new byte[0];
                }
                throw error;
            }
        }
        if (raw == null) {
            return new byte[0];
        }
        InputStream stream = raw;
        String encoding = connection.getContentEncoding();
        if (encoding != null) {
            String normalized = encoding.toLowerCase(Locale.ROOT).trim();
            if (normalized.equals("gzip") || normalized.equals("x-gzip")) {
                stream = new GZIPInputStream(raw);
            } else if (normalized.equals("deflate")) {
                stream = new InflaterInputStream(raw);
            }
        }
        try (InputStream in = stream) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[16384];
            int read;
            while ((read = in.read(buffer)) != -1) {
                if (out.size() + read > MAX_BUFFERED_BYTES) {
                    throw new ResponseTooLargeException();
                }
                out.write(buffer, 0, read);
            }
            return out.toByteArray();
        }
    }

    /** null uses the platform default proxy; NO_PROXY forces a direct connection. */
    private static Proxy chooseProxy(URL url, String rules, String bypass) {
        if (rules == null) {
            return null;
        }
        String host = url.getHost();
        host = host == null ? "" : host.toLowerCase(Locale.ROOT);
        if (isBypassed(host, bypass)) {
            return Proxy.NO_PROXY;
        }
        String rule = firstRule(rules.trim());
        if (rule.isEmpty()) {
            return Proxy.NO_PROXY;
        }
        String scheme;
        String address;
        int equals = rule.indexOf('=');
        if (equals > 0) {
            String key = rule.substring(0, equals).trim().toLowerCase(Locale.ROOT);
            if (key.equals("http") || key.equals("https") || key.equals("socks")
                    || key.equals("socks4") || key.equals("socks5")) {
                scheme = key;
                address = rule.substring(equals + 1).trim();
            } else {
                scheme = "http";
                address = rule;
            }
        } else {
            int separator = rule.indexOf("://");
            if (separator > 0) {
                scheme = rule.substring(0, separator).trim().toLowerCase(Locale.ROOT);
                address = rule.substring(separator + 3).trim();
            } else {
                scheme = "http";
                address = rule;
            }
        }
        address = address.replaceAll("/+$", "");
        if (address.isEmpty()) {
            return Proxy.NO_PROXY;
        }
        String hostPart;
        int port;
        int defaultPort;
        if (scheme.equals("socks") || scheme.equals("socks4") || scheme.equals("socks5")) {
            defaultPort = 1080;
        } else if (scheme.equals("https")) {
            defaultPort = 443;
        } else {
            defaultPort = 80;
        }
        port = defaultPort;
        if (address.startsWith("[")) {
            int close = address.indexOf(']');
            if (close < 0) {
                return Proxy.NO_PROXY;
            }
            hostPart = address.substring(1, close);
            if (close + 1 < address.length() && address.charAt(close + 1) == ':') {
                try {
                    port = Integer.parseInt(address.substring(close + 2));
                } catch (NumberFormatException ignored) {
                    return Proxy.NO_PROXY;
                }
            }
        } else {
            int colon = address.lastIndexOf(':');
            if (colon > 0 && address.indexOf(':') == colon) {
                hostPart = address.substring(0, colon);
                try {
                    port = Integer.parseInt(address.substring(colon + 1));
                } catch (NumberFormatException ignored) {
                    return Proxy.NO_PROXY;
                }
            } else {
                hostPart = address;
            }
        }
        if (hostPart.isEmpty() || port <= 0 || port > 65535) {
            return Proxy.NO_PROXY;
        }
        Proxy.Type type = (scheme.equals("socks") || scheme.equals("socks4") || scheme.equals("socks5"))
                ? Proxy.Type.SOCKS
                : Proxy.Type.HTTP;
        return new Proxy(type, InetSocketAddress.createUnresolved(hostPart, port));
    }

    private static String firstRule(String rules) {
        for (String part : rules.split(";")) {
            String rule = part.trim();
            if (!rule.isEmpty()) {
                return rule;
            }
        }
        return "";
    }

    private static boolean isBypassed(String host, String bypassRules) {
        if (bypassRules == null || host.isEmpty()) {
            return false;
        }
        for (String raw : bypassRules.split(",")) {
            String rule = raw.trim().toLowerCase(Locale.ROOT);
            if (rule.isEmpty()) {
                continue;
            }
            if (rule.equals("<local>")) {
                if (!host.contains(".") && !host.contains(":")) {
                    return true;
                }
                continue;
            }
            if (rule.startsWith("*.")) {
                String suffix = rule.substring(1);
                if (host.endsWith(suffix)) {
                    return true;
                }
                continue;
            }
            if (rule.startsWith(".")) {
                String suffix = rule.substring(1);
                if (host.equals(suffix) || host.endsWith(rule)) {
                    return true;
                }
                continue;
            }
            if (host.equals(rule)) {
                return true;
            }
        }
        return false;
    }
}

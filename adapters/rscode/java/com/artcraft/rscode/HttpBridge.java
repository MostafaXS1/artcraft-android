package com.artcraft.rscode;

import android.util.Base64;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.List;

/**
 * Synchronous HTTP fetch for the exthost request module, called from native
 * code through JNI on the calling (native) thread, never the UI thread.
 * HttpURLConnection applies the system proxy and trust store. Returns
 * {"status":N,"body":"<base64 NO_WRAP>"} or null on error.
 */
public final class HttpBridge {
    private static final String TAG = "RSCodeHttp";

    /** httpFetch buffers the body and returns it base64 in JSON (about 2.7x in the heap). */
    private static final int MAX_FETCH_BYTES = 64 * 1024 * 1024;

    private HttpBridge() {}

    /**
     * A redirect to another origin must not carry the caller's credentials (a marketplace token
     * would otherwise reach a CDN or any host the server names), as browsers and curl do.
     */
    private static List<String[]> forRedirect(List<String[]> headers, URL from, URL to) {
        boolean sameOrigin = from.getProtocol().equalsIgnoreCase(to.getProtocol())
                && from.getHost().equalsIgnoreCase(to.getHost())
                && from.getPort() == to.getPort();
        if (sameOrigin) return headers;
        List<String[]> kept = new ArrayList<>();
        for (String[] header : headers) {
            String name = header[0];
            if (name.equalsIgnoreCase("Authorization") || name.equalsIgnoreCase("Proxy-Authorization")
                    || name.equalsIgnoreCase("Cookie")) {
                continue;
            }
            kept.add(header);
        }
        return kept;
    }

    public static String httpFetch(String url, String method, String headersJson,
                                   byte[] body, long timeoutMs) {
        try {
            List<String[]> headers = new ArrayList<>();
            JSONArray array = new JSONArray(headersJson);
            for (int i = 0; i < array.length(); i++) {
                JSONArray pair = array.getJSONArray(i);
                headers.add(new String[]{pair.getString(0), pair.getString(1)});
            }
            URL current = new URL(url);
            String currentMethod = method;
            byte[] currentBody = body;
            for (int redirects = 0; ; redirects++) {
                HttpURLConnection connection = (HttpURLConnection) current.openConnection();
                int timeout = (int) Math.min(Math.max(timeoutMs, 1), Integer.MAX_VALUE);
                connection.setConnectTimeout(timeout);
                connection.setReadTimeout(timeout);
                connection.setInstanceFollowRedirects(false);
                connection.setRequestMethod(currentMethod);
                for (String[] header : headers) connection.setRequestProperty(header[0], header[1]);
                if (currentBody != null && currentBody.length > 0) {
                    connection.setDoOutput(true);
                    connection.setFixedLengthStreamingMode(currentBody.length);
                    try (OutputStream out = connection.getOutputStream()) {
                        out.write(currentBody);
                    }
                }
                int status = connection.getResponseCode();
                if ((status == 301 || status == 302 || status == 303 || status == 307 || status == 308)
                        && redirects < 10) {
                    String location = connection.getHeaderField("Location");
                    connection.disconnect();
                    if (location == null) return null;
                    URL next = new URL(current, location);
                    if ("https".equals(current.getProtocol()) && !"https".equals(next.getProtocol())) {
                        return null;
                    }
                    headers = forRedirect(headers, current, next);
                    current = next;
                    if (status == 303) {
                        currentMethod = "GET";
                        currentBody = new byte[0];
                    }
                    continue;
                }
                InputStream in = status >= 400 ? connection.getErrorStream() : connection.getInputStream();
                ByteArrayOutputStream buffer = new ByteArrayOutputStream();
                if (in != null) {
                    try (InputStream response = in) {
                        byte[] chunk = new byte[16384];
                        int n;
                        while ((n = response.read(chunk)) > 0) {
                            if (buffer.size() + n > MAX_FETCH_BYTES) {
                                connection.disconnect();
                                Log.w(TAG, "httpFetch response over " + MAX_FETCH_BYTES + " bytes: " + url);
                                return null;
                            }
                            buffer.write(chunk, 0, n);
                        }
                    }
                }
                connection.disconnect();
                JSONObject envelope = new JSONObject();
                envelope.put("status", status);
                envelope.put("body", Base64.encodeToString(buffer.toByteArray(), Base64.NO_WRAP));
                return envelope.toString();
            }
        } catch (Throwable e) {
            Log.w(TAG, "httpFetch failed for " + url, e);
            return null;
        }
    }

    /**
     * Streams a GET response into destPath (used for extension VSIX downloads that can be
     * well over 100 MB, which must not be buffered/base64-encoded in the Dalvik heap).
     * Follows redirects, refuses https -> http downgrades, writes a temp file and renames
     * it into place. Returns the HTTP status, or a negative code on failure (-1 error,
     * -2 refused redirect, -3/-4 rename error).
     */
    public static int httpDownload(String url, String headersJson, String destPath, long timeoutMs) {
        File temp = null;
        try {
            List<String[]> headers = new ArrayList<>();
            JSONArray array = new JSONArray(headersJson);
            for (int i = 0; i < array.length(); i++) {
                JSONArray pair = array.getJSONArray(i);
                headers.add(new String[]{pair.getString(0), pair.getString(1)});
            }
            URL current = new URL(url);
            for (int redirects = 0; ; redirects++) {
                HttpURLConnection connection = (HttpURLConnection) current.openConnection();
                int timeout = (int) Math.min(Math.max(timeoutMs, 1), Integer.MAX_VALUE);
                connection.setConnectTimeout(timeout);
                connection.setReadTimeout(timeout);
                connection.setInstanceFollowRedirects(false);
                connection.setRequestMethod("GET");
                for (String[] header : headers) connection.setRequestProperty(header[0], header[1]);
                int status = connection.getResponseCode();
                if ((status == 301 || status == 302 || status == 303 || status == 307 || status == 308)
                        && redirects < 10) {
                    String location = connection.getHeaderField("Location");
                    connection.disconnect();
                    if (location == null) return -1;
                    URL next = new URL(current, location);
                    if ("https".equals(current.getProtocol()) && !"https".equals(next.getProtocol())) {
                        return -2;
                    }
                    headers = forRedirect(headers, current, next);
                    current = next;
                    continue;
                }
                if (status < 200 || status >= 300) {
                    connection.disconnect();
                    return status;
                }
                File dest = new File(destPath);
                File parent = dest.getParentFile();
                if (parent != null && !parent.exists() && !parent.mkdirs()) return -3;
                temp = new File(destPath + ".part");
                try (InputStream in = connection.getInputStream();
                     FileOutputStream out = new FileOutputStream(temp)) {
                    byte[] chunk = new byte[65536];
                    int n;
                    while ((n = in.read(chunk)) > 0) out.write(chunk, 0, n);
                } finally {
                    connection.disconnect();
                }
                if (dest.exists() && !dest.delete()) return -3;
                if (!temp.renameTo(dest)) return -4;
                temp = null;
                return status;
            }
        } catch (Throwable e) {
            Log.w(TAG, "httpDownload failed for " + url, e);
            if (temp != null) temp.delete();
            return -1;
        }
    }
}

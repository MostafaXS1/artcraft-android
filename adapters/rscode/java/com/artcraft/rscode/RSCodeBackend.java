package com.artcraft.rscode;

import android.content.Context;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;

/**
 * The selected Linux backend (`linux-backend.conf` in app-private files) and the JSON
 * snapshots/commands the GPUI workbench calls over JNI to render the in-workbench
 * Linux Backend Setup modal editor (the same modal window as Settings).
 */
final class RSCodeBackend {
    static final String BACKEND_FILE = "linux-backend.conf";

    private RSCodeBackend() {}

    static String readBackend(Context context) {
        File file = new File(context.getFilesDir(), BACKEND_FILE);
        if (!file.isFile()) return "";
        try (FileInputStream in = new FileInputStream(file)) {
            byte[] data = new byte[(int) Math.min(256, file.length())];
            int read = in.read(data);
            return read <= 0 ? "" : new String(data, 0, read, StandardCharsets.UTF_8).trim();
        } catch (IOException error) {
            return "";
        }
    }

    static void writeBackend(Context context, String value) {
        try (FileOutputStream out = new FileOutputStream(new File(context.getFilesDir(), BACKEND_FILE))) {
            out.write((value == null ? "" : value).getBytes(StandardCharsets.UTF_8));
        } catch (IOException ignored) {
        }
    }

    static boolean isProotBackend(Context context) {
        return readBackend(context).startsWith("proot:");
    }

    static boolean isBackendReady(Context context) {
        String backend = readBackend(context);
        // A Termux checklist the user left unfinished (or that Android killed mid-way) brings the
        // setup modal back on the next start, on the checklist page.
        if ("termux".equals(backend)) return !TermuxSetup.inProgress();
        if (backend.startsWith("proot:")) {
            String id = backend.substring("proot:".length());
            return RSCodeProotInstaller.distro(id) != null && RSCodeProotInstaller.isInstalled(context, id);
        }
        return false;
    }

    /**
     * "termux" installs Termux and "termux:<action>" drives one checklist step (see
     * {@link TermuxSetup#handleAction}); anything else is a distro spec for the proot installer.
     * Termux shares this entry point so the modal needs no extra JNI bridge.
     */
    static void startInstall(Context context, String id) {
        if (TermuxSetup.handleAction(id)) return;
        RSCodeProotInstaller.start(context, id);
    }

    static String statusJson(Context context) {
        try {
            JSONObject json = new JSONObject();
            json.put("backend", readBackend(context));
            json.put("ready", isBackendReady(context));
            json.put("running", RSCodeProotInstaller.running);
            json.put("succeeded", RSCodeProotInstaller.succeeded);
            json.put("failed", RSCodeProotInstaller.failed);
            json.put("progress", RSCodeProotInstaller.progress);
            json.put("indeterminate", RSCodeProotInstaller.indeterminate);
            json.put("activeDistro", nonNull(RSCodeProotInstaller.activeDistro));
            json.put("phase", nonNull(RSCodeProotInstaller.phase));
            json.put("error", nonNull(RSCodeProotInstaller.error));
            json.put("bytesRead", RSCodeProotInstaller.bytesRead);
            json.put("bytesTotal", RSCodeProotInstaller.bytesTotal);
            String log = nonNull(RSCodeProotInstaller.logTail());
            if (log.length() > 6000) log = log.substring(log.length() - 6000);
            json.put("log", log);
            JSONObject termux = TermuxSetup.snapshot();
            if (termux != null) json.put("termux", termux);
            return json.toString();
        } catch (Exception error) {
            return "{}";
        }
    }

    static String distrosJson() {
        try {
            JSONArray array = new JSONArray();
            for (RSCodeProotInstaller.Distro distro : RSCodeProotInstaller.DISTROS) {
                JSONObject item = new JSONObject();
                item.put("id", distro.id);
                item.put("name", distro.name);
                item.put("badge", distro.badge);
                item.put("tagline", distro.tagline);
                item.put("description", distro.description);
                item.put("sizeLabel", distro.sizeLabel);
                item.put("accent", distro.accent & 0xFFFFFF);
                array.put(item);
            }
            return array.toString();
        } catch (Exception error) {
            return "[]";
        }
    }

    private static String nonNull(String value) {
        return value == null ? "" : value;
    }
}

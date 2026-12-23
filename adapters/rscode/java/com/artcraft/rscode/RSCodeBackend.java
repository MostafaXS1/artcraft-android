package com.artcraft.rscode;

import android.content.Context;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/**
 * The selected Linux backend (`linux-backend.conf` in app-private files) and the JSON
 * snapshots/commands the GPUI workbench calls over JNI to render the in-workbench
 * Linux Backend Setup modal editor (the same modal window as Settings).
 *
 * The file holds `termux`, `proot:<distro>` or `android`, the built-in Android shell: no Linux
 * environment, with git, ripgrep and fastfetch shipped in the APK (see termux_shim.c).
 */
final class RSCodeBackend {
    static final String BACKEND_FILE = "linux-backend.conf";
    static final String ANDROID_BACKEND = "android";
    private static final String TAG = "RSCodeBackend";
    /** git's data (templates, CA bundle, helper scripts) and the links to its helpers. */
    private static final String GIT_ASSET = "rscode-tools/git.zip";
    private static volatile boolean builtinToolsStarted;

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
        if (ANDROID_BACKEND.equals(value)) ensureBuiltinTools(context);
    }

    static boolean isProotBackend(Context context) {
        return readBackend(context).startsWith("proot:");
    }

    static boolean isBackendReady(Context context) {
        String backend = readBackend(context);
        // A Termux checklist the user left unfinished (or that Android killed mid-way) brings the
        // setup modal back on the next start, on the checklist page.
        if ("termux".equals(backend)) return !TermuxSetup.inProgress();
        // Nothing to install: the shell and the tools are in the APK. The app's start asks for the
        // status, which is when git's data is brought up to date for this install.
        if (ANDROID_BACKEND.equals(backend)) {
            ensureBuiltinTools(context);
            return true;
        }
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

    /**
     * The built-in git (libtool_git.so in the APK lib dir) needs its data: templates, the CA
     * bundle and the shell libraries its scripts source. Once per process, off the UI thread, it
     * is extracted from git.zip to files/git when the zip's VERSION changes, and every helper
     * named in links.txt is linked from files/git/libexec/git-core to its executable in the lib
     * dir. The links are refreshed on every start because the lib dir moves with each install.
     * The shim points GIT_EXEC_PATH there. A build without the zip (or without libtool_git.so)
     * does nothing.
     */
    static void ensureBuiltinTools(Context context) {
        synchronized (RSCodeBackend.class) {
            if (builtinToolsStarted) return;
            builtinToolsStarted = true;
        }
        final Context app = context.getApplicationContext();
        Thread thread = new Thread(() -> prepareGit(app), "rscode-builtin-git");
        thread.setDaemon(true);
        thread.start();
    }

    private static void prepareGit(Context context) {
        try {
            String nativeDir = context.getApplicationInfo().nativeLibraryDir;
            if (nativeDir == null || !new File(nativeDir, "libtool_git.so").isFile()) return;
            File gitRoot = new File(context.getFilesDir(), "git");
            String wanted = readZipEntry(context, GIT_ASSET, "VERSION");
            if (wanted == null) return;
            File versionFile = new File(gitRoot, "VERSION");
            String have = versionFile.isFile()
                ? new String(Files.readAllBytes(versionFile.toPath()), StandardCharsets.UTF_8) : "";
            if (!wanted.equals(have)) {
                deleteTree(gitRoot);
                if (!gitRoot.mkdirs() && !gitRoot.isDirectory()) {
                    Log.w(TAG, "Cannot create " + gitRoot);
                    return;
                }
                String rootCanonical = gitRoot.getCanonicalPath();
                byte[] buffer = new byte[16384];
                try (ZipInputStream zis = new ZipInputStream(
                        new BufferedInputStream(context.getAssets().open(GIT_ASSET)))) {
                    ZipEntry entry;
                    while ((entry = zis.getNextEntry()) != null) {
                        if (entry.isDirectory() || "VERSION".equals(entry.getName())) continue;
                        File out = new File(gitRoot, entry.getName());
                        if (!out.getCanonicalPath().startsWith(rootCanonical + File.separator)) {
                            Log.w(TAG, "Skipping git.zip entry outside its root: " + entry.getName());
                            continue;
                        }
                        File parent = out.getParentFile();
                        if (parent != null) parent.mkdirs();
                        try (FileOutputStream fos = new FileOutputStream(out)) {
                            int n;
                            while ((n = zis.read(buffer)) > 0) fos.write(buffer, 0, n);
                        }
                    }
                }
                // Last, so an interrupted extraction is repeated on the next start.
                try (FileOutputStream fos = new FileOutputStream(versionFile)) {
                    fos.write(wanted.getBytes(StandardCharsets.UTF_8));
                }
            }
            File linksFile = new File(gitRoot, "links.txt");
            if (!linksFile.isFile()) return;
            File execDir = new File(gitRoot, "libexec/git-core");
            execDir.mkdirs();
            for (String line : new String(Files.readAllBytes(linksFile.toPath()), StandardCharsets.UTF_8)
                    .split("\n")) {
                String[] parts = line.trim().split(" ");
                if (parts.length != 2 || parts[0].contains("/") || parts[1].contains("/")) continue;
                File target = new File(nativeDir, parts[1]);
                if (!target.isFile()) continue;
                // Files.createSymbolicLink needs API 26; minSdk is 28.
                Path link = new File(execDir, parts[0]).toPath();
                try {
                    if (Files.isSymbolicLink(link) && Files.readSymbolicLink(link).equals(target.toPath())) {
                        continue;
                    }
                    Files.deleteIfExists(link);
                    Files.createSymbolicLink(link, target.toPath());
                } catch (Exception error) {
                    Log.w(TAG, "Cannot link git helper " + parts[0] + ": " + error);
                }
            }
        } catch (Throwable error) {
            Log.w(TAG, "Cannot prepare the built-in git: " + error);
        }
    }

    /** One small text entry of a zip asset, or null (a build without the built-in git). */
    private static String readZipEntry(Context context, String asset, String name) {
        try (ZipInputStream zis = new ZipInputStream(new BufferedInputStream(context.getAssets().open(asset)))) {
            ZipEntry entry;
            while ((entry = zis.getNextEntry()) != null) {
                if (!name.equals(entry.getName())) continue;
                ByteArrayOutputStream bytes = new ByteArrayOutputStream();
                byte[] buffer = new byte[4096];
                int n;
                while ((n = zis.read(buffer)) > 0 && bytes.size() < 4096) bytes.write(buffer, 0, n);
                return new String(bytes.toByteArray(), StandardCharsets.UTF_8);
            }
        } catch (IOException missing) {
            // No asset: nothing to extract.
        }
        return null;
    }

    private static void deleteTree(File file) {
        if (file == null || !file.exists() && !Files.isSymbolicLink(file.toPath())) return;
        if (file.isDirectory() && !Files.isSymbolicLink(file.toPath())) {
            File[] children = file.listFiles();
            if (children != null) for (File child : children) deleteTree(child);
        }
        //noinspection ResultOfMethodCallIgnored
        file.delete();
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

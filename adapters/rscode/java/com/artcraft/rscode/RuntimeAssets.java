package com.artcraft.rscode;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.LinkProperties;
import android.net.Network;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.BufferedOutputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.attribute.PosixFilePermissions;
import java.net.InetAddress;
import java.util.LinkedHashSet;
import java.util.Set;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/**
 * Extracts RSCode's staged runtime zips from assets into filesDir/resources/app.
 *
 * Called on first launch, before native code reads product.json and starts
 * {@code node out-exthost/bootstrap-exthost.js}. The staged zips hold roughly
 * 112k entries / 900 MB uncompressed, so entries are streamed through one
 * reusable 64 KB buffer rather than ever being held in memory as a whole.
 */
public final class RuntimeAssets {
    private static final String TAG = "RSCodeRuntime";
    private static final int BUFFER_SIZE = 64 * 1024;
    private static final int S_IFMT = 0170000;
    private static final int S_IFLNK = 0120000;

    public static final String MARKER = ".artcraft-runtime-ready-1";

    /** Zip asset name -> extraction directory below targetRoot. */
    private static final String[][] ZIPS = {
        {"out-exthost.zip", "out-exthost"},
        {"node_modules.zip", "node_modules"},
        {"extensions.zip", "extensions"},
    };

    /**
     * Desktop native addons have no Android build; each package entry point is replaced by a
     * JS shim staged under exthost-assets/shims/ (copied on every launch so an existing
     * extraction picks up new shims without re-expanding the archives).
     */
    private static final String[][] SHIMS = {
        {"shims/@vscode/spdlog/index.js", "node_modules/@vscode/spdlog/index.js"},
        {"shims/@vscode/native-watchdog/index.js", "node_modules/@vscode/native-watchdog/index.js"},
        {"shims/node-pty/lib/index.js", "node_modules/node-pty/lib/index.js"},
        {"shims/@parcel/watcher/index.js", "node_modules/@parcel/watcher/index.js"},
        {"shims/keytar/index.js", "node_modules/keytar/index.js"},
        {"shims/native-keymap/index.js", "node_modules/native-keymap/index.js"},
        {"shims/@vscode/policy-watcher/index.js", "node_modules/@vscode/policy-watcher/index.js"},
        {"shims/@vscode/sqlite3/index.js", "node_modules/@vscode/sqlite3/index.js"},
    };

    /**
     * ZipEntry.getUnixMode() exists in libcore but is hidden from SDK stubs, so
     * resolve it reflectively once. null means no mode metadata on this device;
     * permissions are then left at the process umask defaults.
     */
    private static final Method UNIX_MODE = lookupUnixMode();

    private RuntimeAssets() {}

    private static Method lookupUnixMode() {
        try {
            return ZipEntry.class.getMethod("getUnixMode");
        } catch (Exception e) {
            return null;
        }
    }

    /**
     * Best-effort, idempotent extraction. A completed earlier run is a no-op;
     * any failure is logged so app startup is never aborted by a broken zip.
     */
    public static void extract(Context context) {
        try {
            // Runs every launch so config/symlinks/extension overrides catch newly installed
            // Claude Code extensions even when the big runtime archives are already extracted.
            prepareClaudeRuntime(context);
            File targetRoot = new File(context.getFilesDir(), "resources/app");
            File marker = new File(targetRoot, MARKER);
            File bootstrap = new File(targetRoot, "out-exthost/bootstrap-exthost.js");
            // Existing installs already have the extraction marker but may still contain the
            // desktop addon entry points, so refresh the small shim files on every launch.
            // Re-walking 112k entries on every launch would be painfully slow.
            if (marker.exists() && bootstrap.isFile()) {
                copyShims(context, targetRoot);
                return;
            }
            if (!targetRoot.mkdirs() && !targetRoot.isDirectory()) {
                Log.e(TAG, "Cannot create runtime root: " + targetRoot);
                return;
            }
            final String rootCanonical = targetRoot.getCanonicalPath();
            byte[] buffer = new byte[BUFFER_SIZE];
            for (String[] zip : ZIPS) {
                File dest = new File(targetRoot, zip[1]);
                if (!dest.mkdirs() && !dest.isDirectory()) {
                    Log.w(TAG, "Cannot create runtime directory: " + dest);
                    continue;
                }
                InputStream asset;
                try {
                    asset = context.getAssets().open("exthost-assets/" + zip[0]);
                } catch (IOException missing) {
                    // Builds may stage only a subset of the zips; keep going.
                    Log.w(TAG, "Missing runtime asset exthost-assets/" + zip[0] + ": " + missing);
                    continue;
                }
                try (ZipInputStream zis = new ZipInputStream(new BufferedInputStream(asset))) {
                    ZipEntry entry;
                    while ((entry = zis.getNextEntry()) != null) {
                        extractEntry(entry, zis, dest, targetRoot, rootCanonical, buffer);
                    }
                } catch (IOException e) {
                    Log.w(TAG, "Failed reading " + zip[0] + ": " + e);
                }
            }
            // After the archives so desktop addon entry points in node_modules.zip (if any)
            // are replaced by the Android shims, and before the marker blesses the tree.
            copyShims(context, targetRoot);
            // Only bless the extraction when the two things node actually needs exist.
            File nodeModules = new File(targetRoot, "node_modules");
            if (bootstrap.isFile() && nodeModules.isDirectory()) {
                try (FileOutputStream out = new FileOutputStream(marker)) {
                    out.write(MARKER.getBytes(StandardCharsets.UTF_8));
                }
            } else {
                Log.w(TAG, "Runtime incomplete; marker not written (bootstrap="
                        + bootstrap.isFile() + ", node_modules=" + nodeModules.isDirectory() + ")");
            }
        } catch (Exception e) {
            // Still safe to launch: native extraction can retry on the next run.
            Log.e(TAG, "Runtime asset extraction failed", e);
        }
    }

    private static void copyShims(Context context, File targetRoot) {
        for (String[] shim : SHIMS) {
            File out = new File(targetRoot, shim[1]);
            InputStream in;
            try {
                in = context.getAssets().open("exthost-assets/" + shim[0]);
            } catch (IOException missing) {
                // Older builds without staged shims keep working as before.
                continue;
            }
            try (InputStream source = in) {
                File parent = out.getParentFile();
                if (parent != null && !parent.exists() && !parent.mkdirs() && !parent.isDirectory()) {
                    Log.w(TAG, "Cannot create shim directory: " + parent);
                    continue;
                }
                if (java.nio.file.Files.isSymbolicLink(out.toPath())) {
                    java.nio.file.Files.deleteIfExists(out.toPath());
                }
                try (FileOutputStream target = new FileOutputStream(out)) {
                    byte[] buffer = new byte[8192];
                    int read;
                    while ((read = source.read(buffer)) != -1) {
                        target.write(buffer, 0, read);
                    }
                }
            } catch (Exception e) {
                Log.w(TAG, "Cannot install runtime shim " + shim[1] + ": " + e);
            }
        }
    }

    /**
     * Wires the bundled Android-compatible Claude Code runtime.
     *
     * The extension's linux-arm64 binary needs a glibc loader and Android forbids
     * executing app data files. The APK ships libglibc_*.so and libclaude_cli.so in
     * its native library directory (executable). This creates the glibc search
     * directory (exact sonames linked to the APK copies), writes resolver config
     * (the Termux glibc build reads its prefix's etc/resolv.conf), links the wrapper,
     * and sets the Claude extension's claudeCode.claudeProcessWrapper default.
     */
    private static final String GLIBC_PREFIX_DIR = "glib";

    private static final String[][] GLIBC_LINKS = {
        {"libc.so.6", "libglibc_c.so"},
        {"libm.so.6", "libglibc_m.so"},
        {"libpthread.so.0", "libglibc_pthread.so"},
        {"libdl.so.2", "libglibc_dl.so"},
        {"librt.so.1", "libglibc_rt.so"},
        {"libresolv.so.2", "libglibc_resolv.so"},
        {"ld-linux-aarch64.so.1", "libglibc_ld.so"},
        {"libnss_dns.so.2", "libglibc_nss_dns.so"},
        {"libnss_files.so.2", "libglibc_nss_files.so"},
    };

    private static void prepareClaudeRuntime(Context context) {
        try {
            File filesDir = context.getFilesDir();
            File dataRoot = filesDir.getParentFile();
            String nativeDir = context.getApplicationInfo().nativeLibraryDir;
            if (dataRoot == null || nativeDir == null) return;
            File glibcRoot = new File(dataRoot, GLIBC_PREFIX_DIR);
            File libDir = new File(glibcRoot, "lib");
            File etcDir = new File(glibcRoot, "etc");
            libDir.mkdirs();
            etcDir.mkdirs();

            for (String[] entry : GLIBC_LINKS) {
                File target = new File(nativeDir, entry[1]);
                if (!target.isFile()) continue;
                Path link = new File(libDir, entry[0]).toPath();
                try {
                    Path existing = new File(libDir, entry[0]).toPath();
                    if (Files.exists(existing, java.nio.file.LinkOption.NOFOLLOW_LINKS)) {
                        Files.delete(existing);
                    }
                    Files.createSymbolicLink(link, target.toPath());
                } catch (Exception error) {
                    Log.w(TAG, "Cannot link glibc library " + entry[0] + ": " + error);
                }
            }

            writeTextFile(new File(etcDir, "nsswitch.conf"),
                "passwd: files\n"
                + "group: files\n"
                + "shadow: files\n"
                + "hosts: files dns\n"
                + "networks: files\n"
                + "protocols: files\n"
                + "services: files\n");
            writeTextFile(new File(etcDir, "hosts"),
                "127.0.0.1 localhost\n::1 localhost ip6-localhost ip6-loopback\n");
            writeTextFile(new File(etcDir, "resolv.conf"), buildResolvConf(context));

            File userDir = new File(filesDir, ".rscode");
            userDir.mkdirs();
            File launcher = new File(nativeDir, "libclaude_launcher.so");
            File wrapper = new File(userDir, "claude-wrapper");
            if (launcher.isFile()) {
                try {
                    Path wrapperPath = wrapper.toPath();
                    if (Files.exists(wrapperPath, java.nio.file.LinkOption.NOFOLLOW_LINKS)) {
                        Files.delete(wrapperPath);
                    }
                    Files.createSymbolicLink(wrapperPath, launcher.toPath());
                    patchClaudeExtensions(new File(userDir, "extensions"), wrapper.getAbsolutePath());
                } catch (Exception error) {
                    Log.w(TAG, "Cannot link Claude Code launcher: " + error);
                }
            }
        } catch (Throwable error) {
            Log.w(TAG, "Cannot prepare Claude Code runtime: " + error);
        }
    }

    private static String buildResolvConf(Context context) {
        StringBuilder out = new StringBuilder();
        Set<String> seen = new LinkedHashSet<>();
        try {
            ConnectivityManager manager = (ConnectivityManager)
                context.getSystemService(Context.CONNECTIVITY_SERVICE);
            if (manager != null) {
                Network active = manager.getActiveNetwork();
                if (active != null) {
                    addDnsServers(manager.getLinkProperties(active), seen, out);
                }
                if (out.length() == 0) {
                    for (Network network : manager.getAllNetworks()) {
                        addDnsServers(manager.getLinkProperties(network), seen, out);
                    }
                }
            }
        } catch (Throwable error) {
            Log.w(TAG, "Could not read DNS servers for glibc: " + error);
        }
        if (out.length() == 0) {
            out.append("nameserver 1.1.1.1\nnameserver 8.8.8.8\n");
        }
        return out.toString();
    }

    private static void addDnsServers(LinkProperties properties, Set<String> seen, StringBuilder out) {
        if (properties == null) return;
        for (InetAddress address : properties.getDnsServers()) {
            if (address == null) continue;
            String host = address.getHostAddress();
            if (host == null || host.isEmpty()) continue;
            int zone = host.indexOf('%');
            if (zone >= 0) host = host.substring(0, zone);
            if (host.toLowerCase().startsWith("fe80:")) continue;
            if (seen.add(host)) {
                out.append("nameserver ").append(host).append('\n');
            }
        }
    }

    private static void writeTextFile(File file, String text) throws IOException {
        try (FileOutputStream out = new FileOutputStream(file)) {
            out.write(text.getBytes(StandardCharsets.UTF_8));
        }
    }

    private static void patchClaudeExtensions(File extensionsDir, String wrapperPath) {
        File[] directories = extensionsDir.listFiles();
        if (directories == null) return;
        for (File directory : directories) {
            if (!directory.isDirectory() || !directory.getName().startsWith("anthropic.claude-code")) {
                continue;
            }
            patchClaudePackage(new File(directory, "package.json"), wrapperPath);
        }
    }

    private static void patchClaudePackage(File packageJson, String wrapperPath) {
        try {
            if (!packageJson.isFile()) return;
            JSONObject root = new JSONObject(
                new String(Files.readAllBytes(packageJson.toPath()), StandardCharsets.UTF_8));
            JSONObject contributes = root.optJSONObject("contributes");
            if (contributes == null) return;
            Object configuration = contributes.opt("configuration");
            JSONObject properties = null;
            if (configuration instanceof JSONObject) {
                properties = ((JSONObject) configuration).optJSONObject("properties");
            } else if (configuration instanceof JSONArray) {
                JSONArray items = (JSONArray) configuration;
                for (int i = 0; i < items.length(); i++) {
                    JSONObject item = items.optJSONObject(i);
                    if (item != null && item.optJSONObject("properties") != null) {
                        properties = item.optJSONObject("properties");
                        break;
                    }
                }
            }
            if (properties == null) return;
            JSONObject setting = properties.optJSONObject("claudeCode.claudeProcessWrapper");
            if (setting == null) return;
            if (wrapperPath.equals(setting.optString("default", ""))) return;
            setting.put("default", wrapperPath);
            writeTextFile(packageJson, root.toString(2));
        } catch (Throwable error) {
            Log.w(TAG, "Cannot patch Claude extension defaults: " + error);
        }
    }

    private static void extractEntry(ZipEntry entry, InputStream in, File dest, File targetRoot,
                                     String rootCanonical, byte[] buffer) {
        String name = entry.getName().replace('\\', '/');
        File target = safeResolve(dest, name, targetRoot, rootCanonical);
        if (target == null) {
            Log.w(TAG, "Skipping unsafe runtime entry: " + name);
            return;
        }
        int mode = unixMode(entry);
        if ((mode & S_IFMT) == S_IFLNK) {
            // A symlink entry's payload is the link target, not file content.
            // createSymbolicLink fails if the path already exists, so clear it.
            try {
                String linkTarget = new String(readAll(in), StandardCharsets.UTF_8);
                if (linkTarget.isEmpty()) return;
                if (Files.isSymbolicLink(target.toPath())) {
                    Files.delete(target.toPath());
                } else if (target.exists() && !target.delete()) {
                    Log.w(TAG, "Cannot replace symlink path: " + target);
                    return;
                }
                Files.createSymbolicLink(target.toPath(), Paths.get(linkTarget));
            } catch (Exception e) {
                Log.w(TAG, "Cannot create symlink " + name + ": " + e);
            }
            return;
        }
        if (entry.isDirectory() || name.endsWith("/")) {
            if (!target.exists() && !target.mkdirs()) Log.w(TAG, "Cannot create " + target);
            return;
        }
        File parent = target.getParentFile();
        if (parent != null && !parent.exists() && !parent.mkdirs()) {
            Log.w(TAG, "Cannot create parent of " + target);
            return;
        }
        try (BufferedOutputStream out = new BufferedOutputStream(new FileOutputStream(target))) {
            int read;
            while ((read = in.read(buffer)) != -1) out.write(buffer, 0, read);
        } catch (IOException e) {
            Log.w(TAG, "Cannot write runtime entry " + name + ": " + e);
            return;
        }
        // Native helper scripts need their +x bit; data files get plain 0644.
        if (mode >= 0) {
            try {
                String perms = (mode & 0111) != 0 ? "rwxr-xr-x" : "rw-r--r--";
                Files.setPosixFilePermissions(target.toPath(), PosixFilePermissions.fromString(perms));
            } catch (Exception e) {
                Log.w(TAG, "Cannot set permissions on " + name + ": " + e);
            }
        }
    }

    /** Reject absolute names, Zip Slip ".." segments, and paths outside targetRoot. */
    private static File safeResolve(File dest, String name, File targetRoot, String rootCanonical) {
        if (name.isEmpty() || name.startsWith("/") || name.matches("^[A-Za-z]:.*")) return null;
        for (String part : name.split("/")) {
            if (part.equals("..")) return null;
        }
        File file = new File(dest, name);
        try {
            String canonical = file.getCanonicalPath();
            if (!canonical.equals(rootCanonical)
                    && !canonical.startsWith(rootCanonical + File.separator)) {
                return null;
            }
        } catch (IOException e) {
            Log.w(TAG, "Cannot resolve runtime entry " + name + ": " + e);
            return null;
        }
        return file;
    }

    private static int unixMode(ZipEntry entry) {
        if (UNIX_MODE == null) return -1;
        try {
            return (Integer) UNIX_MODE.invoke(entry);
        } catch (Exception e) {
            return -1;
        }
    }

    private static byte[] readAll(InputStream in) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] chunk = new byte[256];
        int read;
        while ((read = in.read(chunk)) != -1) out.write(chunk, 0, read);
        return out.toByteArray();
    }
}

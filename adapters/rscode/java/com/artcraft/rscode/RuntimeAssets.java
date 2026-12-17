package com.artcraft.rscode;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.LinkProperties;
import android.net.Network;
import android.util.Log;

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

    // Bump to make existing installs re-extract the archives (2: the built-in extensions now
    // carry their webview media bundles, so markdown preview and friends find media/index.js).
    public static final String MARKER = ".artcraft-runtime-ready-2";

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
        {"shims/android-linux-exec.cjs", "android-linux-exec.cjs"},
        // Built-in extension: "Android: Select Linux Environment" (Termux or proot-distro).
        {"shims/extensions/android-environment/package.json", "extensions/android-environment/package.json"},
        {"shims/extensions/android-environment/extension.js", "extensions/android-environment/extension.js"},
        {"shims/extensions/android-environment/containers.js", "extensions/android-environment/containers.js"},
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
            // Runs every launch so symlinks and resolver config track the current network
            // even when the big runtime archives are already extracted.
            prepareGlibcRuntime(context);
            prepareGitRuntime(context);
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
            // Unpacking about a gigabyte takes a minute or more; say what the wait is for.
            new android.os.Handler(android.os.Looper.getMainLooper()).post(() -> {
                try {
                    android.widget.Toast.makeText(context, "Preparing RSCode… This takes a minute after an install or update.",
                        android.widget.Toast.LENGTH_LONG).show();
                } catch (Throwable ignored) {
                }
            });
            final String rootCanonical = targetRoot.getCanonicalPath();
            byte[] buffer = new byte[BUFFER_SIZE];
            // Every archive must extract completely before the marker is written, so a failed or
            // interrupted one is extracted again on the next launch instead of staying broken.
            boolean complete = true;
            for (String[] zip : ZIPS) {
                File dest = new File(targetRoot, zip[1]);
                if (!dest.mkdirs() && !dest.isDirectory()) {
                    Log.w(TAG, "Cannot create runtime directory: " + dest);
                    complete = false;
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
                    complete = false;
                }
            }
            // After the archives so desktop addon entry points in node_modules.zip (if any)
            // are replaced by the Android shims, and before the marker blesses the tree.
            copyShims(context, targetRoot);
            // Only bless the extraction when every archive extracted and the two things node
            // actually needs exist.
            File nodeModules = new File(targetRoot, "node_modules");
            if (complete && bootstrap.isFile() && nodeModules.isDirectory()) {
                try (FileOutputStream out = new FileOutputStream(marker)) {
                    out.write(MARKER.getBytes(StandardCharsets.UTF_8));
                }
            } else {
                Log.w(TAG, "Runtime incomplete; marker not written (archives=" + complete + ", bootstrap="
                        + bootstrap.isFile() + ", node_modules=" + nodeModules.isDirectory() + ")");
            }
        } catch (Exception e) {
            // Still safe to launch: native extraction can retry on the next run.
            Log.e(TAG, "Runtime asset extraction failed", e);
        }
    }

    /**
     * Restarts the app in a new process. Called by android_main when Android created a second
     * Activity in a process whose workbench already ran: its process-wide state cannot be set
     * up twice. The launch intent is started while this Activity is in the foreground, then
     * the process ends; Android starts the Activity in a fresh process.
     */
    public static void relaunch(android.app.Activity activity) {
        try {
            android.content.Intent launch =
                activity.getPackageManager().getLaunchIntentForPackage(activity.getPackageName());
            if (launch != null) {
                launch.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK
                    | android.content.Intent.FLAG_ACTIVITY_CLEAR_TASK);
                activity.startActivity(launch);
            }
        } catch (Throwable error) {
            Log.e(TAG, "Cannot relaunch RSCode", error);
        }
        android.os.Process.killProcess(android.os.Process.myPid());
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
     * Wires the generic glibc runtime for Linux ARM64 ELF binaries shipped by extensions.
     *
     * The APK carries libglibc_*.so in its native library directory (the executable app-owned
     * location); the Node preload shim routes any extension spawn of a glibc Linux binary
     * through that loader. This creates the glibc search directory (exact sonames linked to
     * the APK copies) and writes resolver config (the Termux glibc build reads its prefix's
     * etc/resolv.conf).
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

    private static void prepareGlibcRuntime(Context context) {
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
        } catch (Throwable error) {
            Log.w(TAG, "Cannot prepare glibc runtime: " + error);
        }
    }

    /**
     * The built-in git (libtool_git.so in the APK lib dir): its data (templates, CA bundle, the
     * shell libraries its scripts source) is extracted from git.zip to files/git when the zip's
     * VERSION changes, and every helper named in links.txt is linked from
     * files/git/libexec/git-core to its executable in the lib dir. The links are refreshed on
     * every launch because the lib dir moves with each install. The shim sets GIT_EXEC_PATH.
     */
    static void prepareGitRuntime(Context context) {
        try {
            String nativeDir = context.getApplicationInfo().nativeLibraryDir;
            if (nativeDir == null || !new File(nativeDir, "libtool_git.so").isFile()) return;
            File gitRoot = new File(context.getFilesDir(), "git");
            String wanted = readZipEntry(context, "exthost-assets/git.zip", "VERSION");
            if (wanted == null) return;
            File versionFile = new File(gitRoot, "VERSION");
            String have = versionFile.isFile() ? new String(Files.readAllBytes(versionFile.toPath()),
                StandardCharsets.UTF_8) : "";
            if (!wanted.equals(have)) {
                deleteTree(gitRoot);
                if (!gitRoot.mkdirs() && !gitRoot.isDirectory()) {
                    Log.w(TAG, "Cannot create " + gitRoot);
                    return;
                }
                String rootCanonical = gitRoot.getCanonicalPath();
                byte[] buffer = new byte[BUFFER_SIZE];
                try (ZipInputStream zis = new ZipInputStream(new BufferedInputStream(
                        context.getAssets().open("exthost-assets/git.zip")))) {
                    ZipEntry entry;
                    while ((entry = zis.getNextEntry()) != null) {
                        if (entry.isDirectory() || "VERSION".equals(entry.getName())) continue;
                        File out = new File(gitRoot, entry.getName());
                        String canonical = out.getCanonicalPath();
                        if (!canonical.startsWith(rootCanonical + File.separator)) {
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
                // Last, so an interrupted extraction is repeated on the next launch.
                writeTextFile(versionFile, wanted);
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
                Path link = new File(execDir, parts[0]).toPath();
                try {
                    if (Files.isSymbolicLink(link)
                            && Files.readSymbolicLink(link).equals(target.toPath())) {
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

    /** One small text entry of a zip asset, or null. */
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
            // A build without the built-in git.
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

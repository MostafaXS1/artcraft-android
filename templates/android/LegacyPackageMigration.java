package com.anything.migration;

import android.Manifest;
import android.app.Activity;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.widget.Toast;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ForkJoinPool;
import java.util.concurrent.RecursiveAction;
import java.util.concurrent.atomic.AtomicLong;

/**
 * Data migration and uninstall helpers for the Android package rename from
 * {@code com.artcraft.<app>} (and {@code dev.tracedraw.app}) to
 * {@code com.anything.<app>}.
 *
 * <p>Android identifies an app by its package name, so the renamed APK cannot replace the
 * old package: both appear side by side. {@link LegacyConflictActivity} runs before the app
 * itself loads and offers to migrate the old data and remove the old package. Migration is
 * deliberately only done when the user chooses it, never on normal startup.</p>
 *
 * <p>Shared media/external files are moved (rename first, copying only when rename is not
 * possible) so a large data directory does not double in size. Private app directories are
 * copied best-effort when readable. Everything never throws into the caller.</p>
 */
public final class LegacyPackageMigration {
    private LegacyPackageMigration() {}

    static final String DIALOG_PREFS = "com.anything.migration";
    static final String PREF_IGNORED_PACKAGE = "ignored_legacy_package";

    /** One failed rename means the old package's tree is not writable: stop trying to move/delete it. */
    private static final class MoveState {
        boolean allowMove = true;
    }

    /** Optional progress callback, invoked from worker threads while copying old data. */
    public interface Progress {
        void onProgress(long files, long bytes);
    }

    /** The package name used before the Android-Anything rename. */
    public static String legacyPackageName(String current) {
        if (current == null || current.isEmpty()) {
            return null;
        }
        if ("com.anything.tracedraw".equals(current)) {
            return "dev.tracedraw.app";
        }
        if ("com.anything.launcher".equals(current)) {
            return "com.artcraft.launcher";
        }
        final String prefix = "com.anything.";
        if (current.startsWith(prefix) && current.length() > prefix.length()) {
            return "com.artcraft." + current.substring(prefix.length());
        }
        return null;
    }

    /** True when the pre-rename package for this app is still installed. */
    public static boolean isLegacyInstalled(Context context) {
        if (context == null) {
            return false;
        }
        final String legacy = legacyPackageName(context.getPackageName());
        if (legacy == null || legacy.equals(context.getPackageName())) {
            return false;
        }
        return isPackageInstalled(context, legacy);
    }

    static boolean isPackageInstalled(Context context, String packageName) {
        if (context == null || packageName == null || packageName.isEmpty()) {
            return false;
        }
        try {
            PackageManager pm = context.getPackageManager();
            return pm != null && pm.getPackageInfo(packageName, 0) != null;
        } catch (Throwable ignored) {
            return false;
        }
    }

    static boolean isIgnored(Context context, String legacy) {
        if (context == null || legacy == null) {
            return false;
        }
        try {
            SharedPreferences prefs = context.getSharedPreferences(DIALOG_PREFS, Context.MODE_PRIVATE);
            return legacy.equals(prefs.getString(PREF_IGNORED_PACKAGE, ""));
        } catch (Throwable ignored) {
            return false;
        }
    }

    static void markIgnored(Context context, String legacy) {
        if (context == null || legacy == null) {
            return;
        }
        try {
            context.getSharedPreferences(DIALOG_PREFS, Context.MODE_PRIVATE)
                    .edit()
                    .putString(PREF_IGNORED_PACKAGE, legacy)
                    .apply();
        } catch (Throwable ignored) {
        }
    }

    /**
     * Move/copy the old package's data into the new package's directories. Call this from a
     * background thread: large shared-storage trees can take a while.
     */
    public static void migrate(Context context) {
        migrate(context, null);
    }

    public static void migrate(Context context, Progress progress) {
        if (context == null) {
            return;
        }
        try {
            final String current = context.getPackageName();
            final String legacy = legacyPackageName(current);
            if (legacy == null || legacy.equals(current)) {
                return;
            }
            migrateExternal(context, current, legacy, progress);
            migrateInternal(context, legacy);
        } catch (Throwable ignored) {
            // Migration must never crash the caller.
        }
    }

    /** True when this build can uninstall the old package directly without user UI. */
    private static boolean canSilentlyUninstall(Context context) {
        if (context == null || Build.VERSION.SDK_INT < Build.VERSION_CODES.LOLLIPOP) {
            return false;
        }
        try {
            return context.checkCallingOrSelfPermission(Manifest.permission.DELETE_PACKAGES)
                    == PackageManager.PERMISSION_GRANTED;
        } catch (Throwable ignored) {
            return false;
        }
    }

    private static boolean trySilentUninstall(Context context, String legacy) {
        if (context == null || legacy == null || Build.VERSION.SDK_INT < Build.VERSION_CODES.LOLLIPOP) {
            return false;
        }
        try {
            PackageInstaller installer = context.getPackageManager().getPackageInstaller();
            if (installer == null) {
                return false;
            }
            int flags = PendingIntent.FLAG_UPDATE_CURRENT;
            if (Build.VERSION.SDK_INT >= 31) {
                flags |= PendingIntent.FLAG_MUTABLE;
            }
            Intent statusIntent = new Intent(context.getPackageName() + ".action.LEGACY_UNINSTALL_STATUS")
                    .setPackage(context.getPackageName());
            PendingIntent status = PendingIntent.getBroadcast(
                    context,
                    legacy.hashCode(),
                    statusIntent,
                    flags);
            installer.uninstall(legacy, status.getIntentSender());
            return true;
        } catch (Throwable ignored) {
            return false;
        }
    }

    /**
     * Ask Android to uninstall the old package. Returns true when a system uninstaller UI was
     * started (so the caller can wait for its activity to resume before restarting the app);
     * false when the package was already gone, silently removed, or no uninstaller could launch.
     */
    static boolean openUninstaller(Context context, String legacy) {
        if (context == null || legacy == null) {
            return false;
        }
        if (!isPackageInstalled(context, legacy)) {
            return false;
        }
        if (canSilentlyUninstall(context) && trySilentUninstall(context, legacy)) {
            return false;
        }
        boolean fromActivity = context instanceof Activity;
        try {
            Intent intent = new Intent(Intent.ACTION_UNINSTALL_PACKAGE, Uri.parse("package:" + legacy));
            if (!fromActivity) {
                intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            }
            context.startActivity(intent);
            return true;
        } catch (Throwable ignored) {
        }
        try {
            Intent intent = new Intent(Intent.ACTION_DELETE, Uri.parse("package:" + legacy));
            if (!fromActivity) {
                intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            }
            context.startActivity(intent);
            return true;
        } catch (Throwable error) {
            try {
                Toast.makeText(context.getApplicationContext(),
                        "Could not open the uninstaller for the old app.",
                        Toast.LENGTH_LONG).show();
            } catch (Throwable ignored) {
            }
            return false;
        }
    }

    private static void migrateExternal(Context context, String current, String legacy, Progress progress) {
        MoveState state = new MoveState();
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R
                    && !Environment.isExternalStorageManager()) {
                // Scoped storage forbids renaming/deleting another package's media files.
                state.allowMove = false;
            }
        } catch (Throwable ignored) {
        }
        try {
            File newFiles = context.getExternalFilesDir(null);
            if (newFiles != null) {
                File newPkgDir = newFiles.getParentFile();
                if (newPkgDir != null) {
                    File androidData = newPkgDir.getParentFile();
                    if (androidData != null) {
                        File oldPkgDir = new File(androidData, legacy);
                        if (oldPkgDir.isDirectory()) {
                            if (state.allowMove) {
                                moveTree(oldPkgDir, newPkgDir, true, state);
                            } else {
                                copyExternalTree(oldPkgDir, newPkgDir, true, progress);
                            }
                        }
                        File androidRoot = androidData.getParentFile();
                        if (androidRoot != null) {
                            File mediaRoot = new File(androidRoot, "media");
                            moveMediaDir(mediaRoot, legacy, current, state, progress);
                        }
                    }
                }
            }
        } catch (Throwable ignored) {
        }
        // Some older tools wrote under the shared Android/data and Android/media roots directly.
        try {
            File primary = Environment.getExternalStorageDirectory();
            if (primary != null) {
                File androidRoot = new File(primary, "Android");
                moveMediaDir(new File(androidRoot, "media"), legacy, current, state, progress);
                File oldPkgDir = new File(new File(androidRoot, "data"), legacy);
                File newPkgDir = new File(new File(androidRoot, "data"), current);
                if (oldPkgDir.isDirectory()) {
                    if (state.allowMove) {
                        moveTree(oldPkgDir, newPkgDir, true, state);
                    } else {
                        copyExternalTree(oldPkgDir, newPkgDir, true, progress);
                    }
                }
            }
        } catch (Throwable ignored) {
        }
    }

    private static void moveMediaDir(File mediaRoot, String legacy, String current,
            MoveState state, Progress progress) {
        try {
            File oldMedia = new File(mediaRoot, legacy);
            if (!oldMedia.isDirectory()) {
                return;
            }
            File newMedia = new File(mediaRoot, current);
            if (oldMedia.getCanonicalPath().equals(newMedia.getCanonicalPath())) {
                return;
            }
            if (state.allowMove) {
                boolean ok = moveTree(oldMedia, newMedia, false, state);
                if (ok && state.allowMove) {
                    deleteIfEmpty(oldMedia);
                }
            } else {
                copyExternalTree(oldMedia, newMedia, false, progress);
            }
        } catch (Throwable ignored) {
        }
    }

    private static void copyExternalTree(File src, File dst, boolean skipCaches, Progress progress) {
        if (src == null || dst == null || !src.exists()) {
            return;
        }
        AtomicLong files = new AtomicLong();
        AtomicLong bytes = new AtomicLong();
        int workers = Math.min(8, Math.max(2, Runtime.getRuntime().availableProcessors()));
        ForkJoinPool pool = new ForkJoinPool(workers);
        try {
            pool.invoke(new CopyTreeTask(src, dst, skipCaches, files, bytes, progress));
        } catch (Throwable ignored) {
        } finally {
            pool.shutdown();
        }
    }

    private static final class CopyTreeTask extends RecursiveAction {
        private final File src;
        private final File dst;
        private final boolean skipCaches;
        private final AtomicLong files;
        private final AtomicLong bytes;
        private final Progress progress;

        CopyTreeTask(File src, File dst, boolean skipCaches,
                AtomicLong files, AtomicLong bytes, Progress progress) {
            this.src = src;
            this.dst = dst;
            this.skipCaches = skipCaches;
            this.files = files;
            this.bytes = bytes;
            this.progress = progress;
        }

        @Override
        protected void compute() {
            try {
                if (!src.exists()) {
                    return;
                }
                if (src.isDirectory()) {
                    if (!dst.exists() && !dst.mkdirs()) {
                        return;
                    }
                    File[] entries = src.listFiles();
                    if (entries == null || entries.length == 0) {
                        return;
                    }
                    List<CopyTreeTask> children = new ArrayList<>();
                    for (File entry : entries) {
                        String name = entry.getName();
                        if (skipCaches && ("cache".equals(name) || "code_cache".equals(name))) {
                            continue;
                        }
                        File target = new File(dst, name);
                        if (entry.isDirectory()) {
                            children.add(new CopyTreeTask(entry, target, skipCaches,
                                    files, bytes, progress));
                        } else if (entry.isFile()) {
                            copyOne(entry, target);
                        }
                    }
                    if (children.size() == 1) {
                        children.get(0).invoke();
                    } else if (!children.isEmpty()) {
                        invokeAll(children);
                    }
                } else if (src.isFile()) {
                    copyOne(src, dst);
                }
            } catch (Throwable ignored) {
            }
        }

        private void copyOne(File from, File to) {
            long size = from.length();
            if (copyFileDirect(from, to)) {
                long totalFiles = files.incrementAndGet();
                long totalBytes = bytes.addAndGet(size);
                if (progress != null && (totalFiles == 1 || totalFiles % 50 == 0)) {
                    try {
                        progress.onProgress(totalFiles, totalBytes);
                    } catch (Throwable ignored) {
                    }
                }
            }
        }
    }

    private static boolean copyFileDirect(File src, File dst) {
        if (src == null || dst == null || !src.isFile()) {
            return false;
        }
        try {
            File parent = dst.getParentFile();
            if (parent != null && !parent.exists() && !parent.mkdirs()) {
                return false;
            }
            if (dst.isDirectory()) {
                deleteRecursively(dst);
            }
            try (InputStream in = new FileInputStream(src);
                 OutputStream out = new FileOutputStream(dst)) {
                byte[] buffer = new byte[128 * 1024];
                int read;
                while ((read = in.read(buffer)) > 0) {
                    out.write(buffer, 0, read);
                }
                out.flush();
            }
            return true;
        } catch (Throwable ignored) {
            return false;
        }
    }

    private static void migrateInternal(Context context, String legacy) {
        try {
            File dataDir = context.getFilesDir() != null ? context.getFilesDir().getParentFile() : null;
            if (dataDir == null) {
                return;
            }
            File oldData = new File(dataDir.getParentFile(), legacy);
            if (!oldData.isDirectory()) {
                oldData = new File("/data/data", legacy);
            }
            if (!oldData.isDirectory()) {
                return;
            }
            File oldFiles = new File(oldData, "files");
            if (oldFiles.isDirectory()) {
                copyTree(oldFiles, context.getFilesDir(), false);
            }
            File oldDatabases = new File(oldData, "databases");
            File newDatabases = new File(dataDir, "databases");
            if (oldDatabases.isDirectory()) {
                copyTree(oldDatabases, newDatabases, false);
            }
            File oldDatastore = new File(oldData, "datastore");
            File newDatastore = new File(dataDir, "datastore");
            if (oldDatastore.isDirectory()) {
                copyTree(oldDatastore, newDatastore, false);
            }
            File oldPrefs = new File(oldData, "shared_prefs");
            File newPrefs = new File(dataDir, "shared_prefs");
            if (oldPrefs.isDirectory()) {
                copySharedPrefs(oldPrefs, newPrefs);
            }
        } catch (Throwable ignored) {
        }
    }

    private static void copySharedPrefs(File oldDir, File newDir) {
        try {
            File[] entries = oldDir.listFiles();
            if (entries == null) {
                return;
            }
            if (!newDir.exists() && !newDir.mkdirs()) {
                return;
            }
            for (File entry : entries) {
                if (!entry.isFile()) {
                    continue;
                }
                String targetName = entry.getName()
                        .replace("com.artcraft.", "com.anything.")
                        .replace("dev.tracedraw.app", "com.anything.tracedraw");
                copyFileIfMissing(entry, new File(newDir, targetName));
            }
        } catch (Throwable ignored) {
        }
    }

    /**
     * Copy/move one tree onto another. A rename is tried only while writes to the old package
     * tree are permitted (all-files/legacy storage); the first failure switches the whole
     * migration to read-only copy without touching the old files. That matters on Android 11+
     * where FUSE rejects every rename/delete in the old package's Android/media tree (with a
     * slow MediaProvider round-trip per path), which would otherwise make migration crawl.
     */
    private static boolean moveTree(File src, File dst, boolean skipCaches, MoveState state) {
        if (src == null || dst == null || !src.exists()) {
            return true;
        }
        try {
            String name = src.getName();
            if (skipCaches && ("cache".equals(name) || "code_cache".equals(name))) {
                return true;
            }
            if (src.isDirectory()) {
                if (state.allowMove && !dst.exists()) {
                    File parent = dst.getParentFile();
                    if (parent != null && !parent.exists()) {
                        parent.mkdirs();
                    }
                    if (src.renameTo(dst)) {
                        return true;
                    }
                    state.allowMove = false;
                }
                if (dst.exists() && !dst.isDirectory()) {
                    if (!state.allowMove) {
                        return false;
                    }
                    deleteRecursively(dst);
                }
                if (!dst.exists() && !dst.mkdirs()) {
                    return false;
                }
                File[] entries = src.listFiles();
                if (entries == null) {
                    return false;
                }
                boolean ok = true;
                for (File entry : entries) {
                    if (!moveTree(entry, new File(dst, entry.getName()), skipCaches, state)) {
                        ok = false;
                    }
                }
                if (ok && state.allowMove) {
                    File[] remaining = src.listFiles();
                    if (remaining == null || remaining.length == 0) {
                        src.delete();
                    }
                }
                return ok;
            } else if (src.isFile()) {
                if (state.allowMove && !dst.isDirectory() && !dst.exists() && src.renameTo(dst)) {
                    return true;
                }
                if (!state.allowMove && dst.isDirectory()) {
                    return false;
                }
                if (dst.isDirectory()) {
                    deleteRecursively(dst);
                }
                if (copyFile(src, dst, true)) {
                    if (state.allowMove) {
                        src.delete();
                    }
                    return true;
                }
                return false;
            } else {
                if (state.allowMove) {
                    return src.delete();
                }
                return true;
            }
        } catch (Throwable ignored) {
            return false;
        }
    }

    private static void copyTree(File src, File dst, boolean skipCaches) {
        if (src == null || dst == null || !src.isDirectory()) {
            return;
        }
        try {
            if (!dst.exists() && !dst.mkdirs()) {
                return;
            }
            File[] entries = src.listFiles();
            if (entries == null) {
                return;
            }
            for (File entry : entries) {
                String name = entry.getName();
                if (skipCaches && ("cache".equals(name) || "code_cache".equals(name))) {
                    continue;
                }
                File target = new File(dst, name);
                if (entry.isDirectory()) {
                    copyTree(entry, target, skipCaches);
                } else if (entry.isFile()) {
                    copyFileIfMissing(entry, target);
                }
            }
        } catch (Throwable ignored) {
        }
    }

    private static void copyFileIfMissing(File src, File dst) {
        if (src == null || dst == null || dst.exists() || !src.isFile()) {
            return;
        }
        copyFile(src, dst, true);
    }

    private static boolean copyFile(File src, File dst, boolean removePartial) {
        if (src == null || dst == null || !src.isFile()) {
            return false;
        }
        File tmp = null;
        try {
            File parent = dst.getParentFile();
            if (parent != null && !parent.exists()) {
                parent.mkdirs();
            }
            tmp = new File(parent, dst.getName() + ".migration-tmp");
            try (InputStream in = new FileInputStream(src);
                 OutputStream out = new FileOutputStream(tmp)) {
                byte[] buffer = new byte[256 * 1024];
                int read;
                while ((read = in.read(buffer)) > 0) {
                    out.write(buffer, 0, read);
                }
                out.flush();
            }
            if (dst.exists()) {
                dst.delete();
            }
            if (tmp.renameTo(dst)) {
                return true;
            }
            return false;
        } catch (Throwable ignored) {
            return false;
        } finally {
            if (tmp != null && tmp.exists()) {
                if (removePartial || !dst.exists()) {
                    try {
                        tmp.delete();
                    } catch (Throwable ignored) {
                    }
                }
            }
        }
    }

    private static void deleteIfEmpty(File dir) {
        try {
            File[] entries = dir.listFiles();
            if (entries != null && entries.length == 0) {
                dir.delete();
            }
        } catch (Throwable ignored) {
        }
    }

    private static void deleteRecursively(File file) {
        if (file == null || !file.exists()) {
            return;
        }
        try {
            if (file.isDirectory()) {
                File[] entries = file.listFiles();
                if (entries != null) {
                    for (File entry : entries) {
                        deleteRecursively(entry);
                    }
                }
            }
            file.delete();
        } catch (Throwable ignored) {
        }
    }
}

package com.anything.migration;

import android.content.Context;
import android.os.Environment;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;

/**
 * Best-effort migration of app data after the Android package rename from
 * {@code com.artcraft.<app>} (and {@code dev.tracedraw.app}) to
 * {@code com.anything.<app>}.
 *
 * <p>Android gives every package its own sandbox. The new package can always see shared
 * storage (where "All files access" is granted), and on rooted/legacy devices it may also
 * be able to read the old package's private directory. Everything here is therefore
 * best-effort: missing or unreadable legacy locations are skipped silently, and files that
 * already exist in the new location are never overwritten.</p>
 */
public final class LegacyPackageMigration {
    private LegacyPackageMigration() {}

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

    /**
     * Copy old-package external/media files (and private files when readable) into the new
     * package's directories without overwriting anything that already exists.
     */
    public static void migrate(Context context) {
        if (context == null) {
            return;
        }
        try {
            final String current = context.getPackageName();
            final String legacy = legacyPackageName(current);
            if (legacy == null || legacy.equals(current)) {
                return;
            }
            migrateExternal(context, current, legacy);
            migrateInternal(context, legacy);
        } catch (Throwable ignored) {
            // Migration must never prevent the app from starting.
        }
    }

    private static void migrateExternal(Context context, String current, String legacy) {
        try {
            File newFiles = context.getExternalFilesDir(null);
            if (newFiles == null) {
                return;
            }
            File newPkgDir = newFiles.getParentFile();
            if (newPkgDir == null) {
                return;
            }
            File androidData = newPkgDir.getParentFile();
            if (androidData != null) {
                String dataName = androidData.getName();
                File androidRoot = androidData.getParentFile();
                File oldPkgDir = new File(androidData, legacy);
                if (oldPkgDir.isDirectory()) {
                    copyTree(oldPkgDir, newPkgDir, true);
                }
                if (androidRoot != null && "data".equals(dataName)) {
                    File mediaRoot = new File(androidRoot, "media");
                    File oldMedia = new File(mediaRoot, legacy);
                    File newMedia = new File(mediaRoot, current);
                    if (oldMedia.isDirectory()) {
                        copyTree(oldMedia, newMedia, false);
                    }
                }
            }
        } catch (Throwable ignored) {
        }
        // Some older tools wrote under the shared Android/data and Android/media roots directly.
        try {
            File primary = Environment.getExternalStorageDirectory();
            if (primary != null) {
                File dataRoot = new File(primary, "Android/data");
                File oldPkgDir = new File(dataRoot, legacy);
                File newPkgDir = new File(dataRoot, current);
                if (oldPkgDir.isDirectory()) {
                    copyTree(oldPkgDir, newPkgDir, true);
                }
                File mediaRoot = new File(primary, "Android/media");
                File oldMedia = new File(mediaRoot, legacy);
                File newMedia = new File(mediaRoot, current);
                if (oldMedia.isDirectory()) {
                    copyTree(oldMedia, newMedia, false);
                }
            }
        } catch (Throwable ignored) {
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
            File oldPrefs = new File(oldData, "shared_prefs");
            File newPrefs = new File(dataDir, "shared_prefs");
            if (oldPrefs.isDirectory()) {
                copySharedPrefs(oldPrefs, newPrefs, legacy, context.getPackageName());
            }
        } catch (Throwable ignored) {
        }
    }

    private static void copySharedPrefs(File oldDir, File newDir, String legacy, String current) {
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
                String name = entry.getName();
                String targetName = name
                        .replace("com.artcraft.", "com.anything.")
                        .replace("dev.tracedraw.app", "com.anything.tracedraw");
                File target = new File(newDir, targetName);
                copyFileIfMissing(entry, target);
            }
        } catch (Throwable ignored) {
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
        try {
            File parent = dst.getParentFile();
            if (parent != null && !parent.exists()) {
                parent.mkdirs();
            }
            try (InputStream in = new FileInputStream(src);
                 OutputStream out = new FileOutputStream(dst)) {
                byte[] buffer = new byte[64 * 1024];
                int read;
                while ((read = in.read(buffer)) > 0) {
                    out.write(buffer, 0, read);
                }
                out.flush();
            }
        } catch (Throwable ignored) {
            // Leave a partial destination out of the way? Keep whatever exists; never crash.
        }
    }
}

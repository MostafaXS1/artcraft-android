package com.anything.migration;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.PendingIntent;
import android.content.Context;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.widget.Toast;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;

/**
 * Best-effort migration and conflict handling after the Android package rename from
 * {@code com.artcraft.<app>} (and {@code dev.tracedraw.app}) to
 * {@code com.anything.<app>}.
 *
 * <p>Android identifies an app by its package name, so installing the renamed APK cannot
 * replace the old package: both appear side by side. The new app therefore copies old data
 * (shared storage always; private directories when readable) and, while the old package is
 * still installed, offers to uninstall it.</p>
 *
 * <p>Everything here is best-effort: missing or unreadable legacy locations are skipped
 * silently, files that already exist in the new location are never overwritten, and conflict
 * UI failures never prevent the app from starting.</p>
 */
public final class LegacyPackageMigration {
    private LegacyPackageMigration() {}

    private static final String DIALOG_PREFS = "com.anything.migration";
    private static final String PREF_IGNORED_PACKAGE = "ignored_legacy_package";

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

    private static boolean isPackageInstalled(Context context, String packageName) {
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

    /**
     * Called from every Activity's {@code onCreate}. If the old package is still installed,
     * try a direct removal when this build is privileged enough (root/system/device owner),
     * otherwise show a dialog letting the user ignore the conflict, uninstall the old app,
     * or migrate its data and then uninstall it.
     */
    public static void showConflictDialogIfNeeded(final Activity activity) {
        if (activity == null) {
            return;
        }
        try {
            final String legacy = legacyPackageName(activity.getPackageName());
            if (legacy == null || legacy.equals(activity.getPackageName())) {
                return;
            }
            if (!isPackageInstalled(activity, legacy)) {
                return;
            }
            if (isIgnored(activity, legacy)) {
                return;
            }
            // A root/system/device-owner build may hold DELETE_PACKAGES and can replace the
            // old package without a system prompt. Normal installs fall through to the dialog.
            if (canSilentlyUninstall(activity)) {
                migrate(activity);
                if (trySilentUninstall(activity, legacy)) {
                    return;
                }
            }
            final View decor = activity.getWindow() != null
                    ? activity.getWindow().getDecorView()
                    : null;
            if (decor != null) {
                decor.post(new Runnable() {
                    @Override
                    public void run() {
                        showDialog(activity, legacy);
                    }
                });
            } else {
                showDialog(activity, legacy);
            }
        } catch (Throwable ignored) {
            // Conflict handling must never keep the app from starting.
        }
    }

    private static boolean isIgnored(Context context, String legacy) {
        try {
            SharedPreferences prefs = context.getSharedPreferences(DIALOG_PREFS, Context.MODE_PRIVATE);
            return legacy.equals(prefs.getString(PREF_IGNORED_PACKAGE, ""));
        } catch (Throwable ignored) {
            return false;
        }
    }

    private static void markIgnored(Context context, String legacy) {
        try {
            context.getSharedPreferences(DIALOG_PREFS, Context.MODE_PRIVATE)
                    .edit()
                    .putString(PREF_IGNORED_PACKAGE, legacy)
                    .apply();
        } catch (Throwable ignored) {
        }
    }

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

    private static void showDialog(final Activity activity, final String legacy) {
        if (activity == null || activity.isFinishing() || activity.isDestroyed()) {
            return;
        }
        try {
            final String current = activity.getPackageName();
            String appName = current;
            try {
                CharSequence label = activity.getPackageManager().getApplicationLabel(
                        activity.getPackageManager().getApplicationInfo(current, 0));
                if (label != null && label.length() > 0) {
                    appName = label.toString();
                }
            } catch (Throwable ignored) {
            }
            String message = "The old " + appName + " app (" + legacy + ") is still installed.\n\n"
                    + "Android treats this new app (" + current + ") as a separate app because "
                    + "its package name changed, so it cannot replace the old app automatically.\n\n"
                    + "You can migrate the old app's data and uninstall it, uninstall the old app, "
                    + "or ignore the conflict and keep both apps.";
            new AlertDialog.Builder(activity)
                    .setTitle("Old " + appName + " app detected")
                    .setMessage(message)
                    .setPositiveButton("Migrate data and uninstall", new DialogInterface.OnClickListener() {
                        @Override
                        public void onClick(DialogInterface dialog, int which) {
                            migrateAndUninstall(activity, legacy);
                        }
                    })
                    .setNeutralButton("Uninstall old app", new DialogInterface.OnClickListener() {
                        @Override
                        public void onClick(DialogInterface dialog, int which) {
                            requestUninstall(activity, legacy);
                        }
                    })
                    .setNegativeButton("Ignore", new DialogInterface.OnClickListener() {
                        @Override
                        public void onClick(DialogInterface dialog, int which) {
                            markIgnored(activity, legacy);
                        }
                    })
                    .setOnCancelListener(new DialogInterface.OnCancelListener() {
                        @Override
                        public void onCancel(DialogInterface dialog) {
                            markIgnored(activity, legacy);
                        }
                    })
                    .show();
        } catch (Throwable ignored) {
            // Never let a missing window token or theme break app startup.
        }
    }

    private static void migrateAndUninstall(final Activity activity, final String legacy) {
        if (activity == null || legacy == null) {
            return;
        }
        final Context appContext = activity.getApplicationContext();
        try {
            Toast.makeText(appContext, "Copying data from the old app\u2026", Toast.LENGTH_SHORT).show();
        } catch (Throwable ignored) {
        }
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    migrate(appContext);
                } catch (Throwable ignored) {
                }
                new Handler(Looper.getMainLooper()).post(new Runnable() {
                    @Override
                    public void run() {
                        try {
                            if (isPackageInstalled(appContext, legacy)) {
                                Toast.makeText(
                                        appContext,
                                        "Old app data copied. Confirm uninstalling the old app.",
                                        Toast.LENGTH_LONG).show();
                                requestUninstall(appContext, legacy);
                            }
                        } catch (Throwable ignored) {
                        }
                    }
                });
            }
        }, "legacy-package-migration").start();
    }

    private static void requestUninstall(Context context, String legacy) {
        if (context == null || legacy == null) {
            return;
        }
        if (!isPackageInstalled(context, legacy)) {
            return;
        }
        // PackageInstaller.uninstall shows the system uninstall prompt when the app does not
        // hold DELETE_PACKAGES; fall back to the classic uninstall intents if it is unavailable.
        try {
            if (canSilentlyUninstall(context)) {
                if (trySilentUninstall(context, legacy)) {
                    return;
                }
            }
        } catch (Throwable ignored) {
        }
        try {
            Intent intent = new Intent(Intent.ACTION_UNINSTALL_PACKAGE, android.net.Uri.parse("package:" + legacy));
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            context.startActivity(intent);
            return;
        } catch (Throwable ignored) {
        }
        try {
            Intent intent = new Intent(Intent.ACTION_DELETE, android.net.Uri.parse("package:" + legacy));
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            context.startActivity(intent);
        } catch (Throwable error) {
            try {
                Toast.makeText(context, "Could not open the uninstaller for the old app.", Toast.LENGTH_LONG).show();
            } catch (Throwable ignored) {
            }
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
            File oldDatastore = new File(oldData, "datastore");
            File newDatastore = new File(dataDir, "datastore");
            if (oldDatastore.isDirectory()) {
                copyTree(oldDatastore, newDatastore, false);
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
        File tmp = null;
        try {
            File parent = dst.getParentFile();
            if (parent != null && !parent.exists()) {
                parent.mkdirs();
            }
            tmp = new File(parent, dst.getName() + ".migration-tmp");
            try (InputStream in = new FileInputStream(src);
                 OutputStream out = new FileOutputStream(tmp)) {
                byte[] buffer = new byte[64 * 1024];
                int read;
                while ((read = in.read(buffer)) > 0) {
                    out.write(buffer, 0, read);
                }
                out.flush();
                if (out instanceof FileOutputStream) {
                    try {
                        ((FileOutputStream) out).getFD().sync();
                    } catch (Throwable ignored) {
                    }
                }
            }
            if (dst.exists() || !tmp.renameTo(dst)) {
                tmp.delete();
            }
        } catch (Throwable ignored) {
            if (tmp != null) {
                try {
                    tmp.delete();
                } catch (Throwable ignored2) {
                }
            }
        }
    }
}

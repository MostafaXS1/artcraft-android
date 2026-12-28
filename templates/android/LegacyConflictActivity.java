package com.anything.migration;

import android.app.Activity;
import android.app.AlarmManager;
import android.app.AlertDialog;
import android.app.PendingIntent;
import android.content.ComponentName;
import android.content.Context;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.Process;
import android.os.SystemClock;
import android.provider.Settings;
import android.os.Environment;

/**
 * Transparent launcher trampoline installed in front of every generated app.
 *
 * <p>It runs before the app's own {@code NativeActivity} is created. When the old
 * {@code com.artcraft.<app>} package is still installed it shows the conflict dialog and
 * refuses to load the real app until the user chooses Ignore, Uninstall old app, or Migrate
 * data and uninstall. Only then does it forward the original launch intent to the app
 * activity. The Migrate choice copies the old data on a background thread, asks the system
 * to uninstall the old package, and then kills/relaunches the app in a fresh process so the
 * migrated data is read from the start.</p>
 */
public final class LegacyConflictActivity extends Activity {
    private static final String META_TARGET = "com.anything.migration.TARGET_ACTIVITY";

    private static final int WAIT_NONE = 0;
    private static final int WAIT_LAUNCH = 1;
    private static final int WAIT_RESTART = 2;

    private boolean dispatched;
    private int waitingForUninstallAction = WAIT_NONE;
    private boolean migrating;
    private boolean waitingForStoragePermission;
    private boolean settingsPaused;
    private String pendingLegacy;
    private AlertDialog progressDialog;
    private String targetActivity;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        try {
            targetActivity = resolveTarget();
            if (targetActivity == null) {
                finish();
                return;
            }
            if (!LegacyPackageMigration.isLegacyInstalled(this)) {
                launchTarget();
                return;
            }
            final String legacy = LegacyPackageMigration.legacyPackageName(getPackageName());
            if (legacy == null || LegacyPackageMigration.isIgnored(this, legacy)) {
                launchTarget();
                return;
            }
            showConflictDialog(legacy);
        } catch (Throwable ignored) {
            launchTarget();
        }
    }

    private String resolveTarget() {
        try {
            String value = getPackageManager()
                    .getActivityInfo(getComponentName(), PackageManager.GET_META_DATA)
                    .metaData
                    .getString(META_TARGET);
            if (value == null || value.isEmpty()) {
                return null;
            }
            if (value.startsWith(".")) {
                return getPackageName() + value;
            }
            if (value.indexOf('.') < 0) {
                return getPackageName() + "." + value;
            }
            return value;
        } catch (Throwable ignored) {
            return null;
        }
    }

    private Intent forwardedIntent() {
        Intent source = getIntent();
        Intent target = source != null ? new Intent(source) : new Intent();
        target.setComponent(new ComponentName(this, targetActivity));
        return target;
    }

    private void launchTarget() {
        if (dispatched) {
            return;
        }
        dispatched = true;
        try {
            startActivity(forwardedIntent());
        } catch (Throwable ignored) {
        }
        finish();
        try {
            overridePendingTransition(0, 0);
        } catch (Throwable ignored) {
        }
    }

    private void showConflictDialog(final String legacy) {
        if (isFinishing() || isDestroyed()) {
            return;
        }
        try {
            final String current = getPackageName();
            String appName = current;
            try {
                CharSequence label = getPackageManager().getApplicationLabel(
                        getPackageManager().getApplicationInfo(current, 0));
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
            new AlertDialog.Builder(this)
                    .setTitle("Old " + appName + " app detected")
                    .setMessage(message)
                    .setCancelable(false)
                    .setPositiveButton("Migrate data and uninstall", new DialogInterface.OnClickListener() {
                        @Override
                        public void onClick(DialogInterface dialog, int which) {
                            migrateAndUninstall(legacy);
                        }
                    })
                    .setNeutralButton("Uninstall old app", new DialogInterface.OnClickListener() {
                        @Override
                        public void onClick(DialogInterface dialog, int which) {
                            waitingForUninstallAction = WAIT_LAUNCH;
                            boolean ui = LegacyPackageMigration.openUninstaller(
                                    LegacyConflictActivity.this, legacy);
                            if (!ui) {
                                waitingForUninstallAction = WAIT_NONE;
                                launchTarget();
                            }
                        }
                    })
                    .setNegativeButton("Ignore", new DialogInterface.OnClickListener() {
                        @Override
                        public void onClick(DialogInterface dialog, int which) {
                            LegacyPackageMigration.markIgnored(LegacyConflictActivity.this, legacy);
                            launchTarget();
                        }
                    })
                    .show();
        } catch (Throwable ignored) {
            launchTarget();
        }
    }

    private void migrateAndUninstall(final String legacy) {
        if (migrating) {
            return;
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R && !Environment.isExternalStorageManager()) {
            requestStoragePermission(legacy);
            return;
        }
        startMigration(legacy);
    }

    private void requestStoragePermission(final String legacy) {
        pendingLegacy = legacy;
        settingsPaused = false;
        try {
            new AlertDialog.Builder(this)
                    .setTitle("File access needed")
                    .setMessage("To copy the old app's data, allow \"All files access\" for this app in Settings, then return here to continue.\n\nThe old app is not changed or uninstalled until the copy finishes.")
                    .setCancelable(false)
                    .setPositiveButton("Open settings", new DialogInterface.OnClickListener() {
                        @Override
                        public void onClick(DialogInterface dialog, int which) {
                            waitingForStoragePermission = true;
                            try {
                                Intent intent = new Intent(
                                        Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                                        Uri.parse("package:" + getPackageName()));
                                startActivity(intent);
                            } catch (Throwable ignored) {
                                try {
                                    startActivity(new Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION));
                                } catch (Throwable ignored2) {
                                    waitingForStoragePermission = false;
                                }
                            }
                        }
                    })
                    .setNegativeButton("Cancel", new DialogInterface.OnClickListener() {
                        @Override
                        public void onClick(DialogInterface dialog, int which) {
                            showConflictDialog(legacy);
                        }
                    })
                    .show();
        } catch (Throwable ignored) {
            startMigration(legacy);
        }
    }

    private void startMigration(final String legacy) {
        if (migrating) {
            return;
        }
        migrating = true;
        final Context appContext = getApplicationContext();
        try {
            progressDialog = new AlertDialog.Builder(this)
                    .setTitle("Migrating data")
                    .setMessage("Copying data from the old app\u2026")
                    .setCancelable(false)
                    .show();
        } catch (Throwable ignored) {
        }
        new Thread(new Runnable() {
            @Override
            public void run() {
                final Handler main = new Handler(Looper.getMainLooper());
                final long[] lastUpdate = new long[] {0L};
                LegacyPackageMigration.Progress progress = new LegacyPackageMigration.Progress() {
                    @Override
                    public void onProgress(long files, long bytes) {
                        long now = SystemClock.elapsedRealtime();
                        if (now - lastUpdate[0] < 250L) {
                            return;
                        }
                        lastUpdate[0] = now;
                        final String text = "Copying data from the old app\u2026\n"
                                + files + " files (" + (bytes / (1024L * 1024L)) + " MB)";
                        main.post(new Runnable() {
                            @Override
                            public void run() {
                                try {
                                    if (progressDialog != null) {
                                        progressDialog.setMessage(text);
                                    }
                                } catch (Throwable ignored) {
                                }
                            }
                        });
                    }
                };
                try {
                    LegacyPackageMigration.migrate(appContext, progress);
                } catch (Throwable ignored) {
                }
                new Handler(Looper.getMainLooper()).post(new Runnable() {
                    @Override
                    public void run() {
                        migrating = false;
                        try {
                            if (progressDialog != null) {
                                progressDialog.dismiss();
                            }
                        } catch (Throwable ignored) {
                        }
                        progressDialog = null;
                        if (isFinishing() || isDestroyed()) {
                            return;
                        }
                        waitingForUninstallAction = WAIT_RESTART;
                        boolean ui = LegacyPackageMigration.openUninstaller(
                                LegacyConflictActivity.this, legacy);
                        if (!ui) {
                            waitingForUninstallAction = WAIT_NONE;
                            restartFresh();
                        }
                    }
                });
            }
        }, "legacy-package-migration").start();
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (waitingForStoragePermission) {
            settingsPaused = true;
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (waitingForStoragePermission && settingsPaused) {
            waitingForStoragePermission = false;
            settingsPaused = false;
            String legacy = pendingLegacy;
            pendingLegacy = null;
            if (legacy != null) {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R
                        && Environment.isExternalStorageManager()) {
                    startMigration(legacy);
                } else {
                    showConflictDialog(legacy);
                }
            }
            return;
        }
        if (waitingForUninstallAction == WAIT_NONE) {
            return;
        }
        int action = waitingForUninstallAction;
        waitingForUninstallAction = WAIT_NONE;
        if (action == WAIT_LAUNCH) {
            launchTarget();
            return;
        }
        new Handler(Looper.getMainLooper()).postDelayed(new Runnable() {
            @Override
            public void run() {
                if (!isFinishing() && !isDestroyed()) {
                    restartFresh();
                }
            }
        }, 250);
    }

    /**
     * Kill this process and launch the real app activity again in a fresh process from an
     * alarm, so the data migrated from the old package is loaded at startup.
     */
    private void restartFresh() {
        if (dispatched) {
            return;
        }
        dispatched = true;
        try {
            Intent target = forwardedIntent();
            target.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TASK);
            int flags = PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_CANCEL_CURRENT;
            if (Build.VERSION.SDK_INT >= 23) {
                flags |= PendingIntent.FLAG_IMMUTABLE;
            }
            PendingIntent pending = PendingIntent.getActivity(
                    getApplicationContext(), 0x4c4547, target, flags);
            AlarmManager alarms = (AlarmManager) getSystemService(Context.ALARM_SERVICE);
            if (alarms == null) {
                startActivity(target);
                finish();
                return;
            }
            long triggerAt = SystemClock.elapsedRealtime() + 300L;
            if (Build.VERSION.SDK_INT >= 31 && alarms.canScheduleExactAlarms()) {
                alarms.setExact(AlarmManager.ELAPSED_REALTIME_WAKEUP, triggerAt, pending);
            } else {
                alarms.set(AlarmManager.ELAPSED_REALTIME_WAKEUP, triggerAt, pending);
            }
        } catch (Throwable ignored) {
            try {
                startActivity(forwardedIntent());
            } catch (Throwable ignored2) {
            }
            finish();
            return;
        }
        try {
            finishAndRemoveTask();
        } catch (Throwable ignored) {
        }
        new Handler(Looper.getMainLooper()).postDelayed(new Runnable() {
            @Override
            public void run() {
                Process.killProcess(Process.myPid());
                System.exit(0);
            }
        }, 50L);
    }
}

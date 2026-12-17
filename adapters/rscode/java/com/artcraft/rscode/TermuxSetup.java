package com.artcraft.rscode;

import android.app.Activity;
import android.app.AppOpsManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;
import java.util.Locale;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * The Termux setup checklist behind the Linux Backend Setup modal.
 *
 * <p>Four steps: install Termux (from its pinned GitHub release, verified by SHA-256, through the
 * system {@link PackageInstaller}), allow RSCode to run commands in Termux, run one pasted line
 * inside Termux (storage access + allow-external-apps), and allow RSCode to reach shared
 * storage. This class has no screen of its own: the GPUI modal draws the checklist from
 * {@link #snapshot()} (served inside {@code RSCodeBackend.statusJson}) and drives it through
 * {@link #handleAction(String)}.</p>
 *
 * <p>"In progress" is remembered in {@code SharedPreferences} so the modal comes back on the
 * checklist when Android killed RSCode while the user was in Termux or the settings screens.
 * While they are in Termux a notification reminds them what to paste.</p>
 *
 * ARTCRAFT_RSCODE_TERMUX_SETUP_V1
 */
final class TermuxSetup {

    /** The line the user pastes into Termux. Valid bash on one line. */
    static final String SETUP_COMMAND =
        "termux-setup-storage; mkdir -p ~/.termux && grep -qx 'allow-external-apps=true' "
            + "~/.termux/termux.properties 2>/dev/null || echo 'allow-external-apps=true' "
            + ">> ~/.termux/termux.properties; termux-reload-settings";

    private static final String TAG = "RSCodeTermuxSetup";
    private static final String TERMUX_PACKAGE = "com.termux";
    private static final String RUN_COMMAND_PERMISSION = "com.termux.permission.RUN_COMMAND";
    private static final String FDROID_TERMUX = "https://f-droid.org/packages/com.termux/";
    private static final String USER_AGENT = "RSCode-Android";

    /**
     * Action of the PendingIntent the installer reports its result to. It targets
     * {@link RSCodeRuntimeService} (not exported), so only the system installer holding our
     * PendingIntent can deliver it; a broadcast receiver would be reachable by any app below
     * Android 13.
     */
    static final String ACTION_INSTALL_RESULT = "com.artcraft.rscode.TERMUX_INSTALL_RESULT";

    /**
     * Only this release is ever installed: its APK hashes are pinned below, and nothing the
     * network says about a newer release is trusted.
     */
    private static final String PINNED_TAG = "v0.118.3";
    private static final String RELEASE_URL =
        "https://api.github.com/repos/termux/termux-app/releases/tags/" + PINNED_TAG;
    private static final String PINNED_ARM64 =
        "72fdb596045116bf5ba1b5bdf5b26fddb9acc0bd074ad9f2da9eb0ae85e83a4e";
    private static final String PINNED_UNIVERSAL =
        "7600078440c3c34ef050bc009b00fc3215cb87ec4a449e01a696f74cf4249db2";

    private static final String KEY_ACTIVE = "setup_in_progress";
    private static final String KEY_RC_ASKED = "setup_run_command_asked";
    private static final String KEY_NOTIF_ASKED = "setup_notifications_asked";

    private static final String CHANNEL_ID = "termux_setup";
    private static final int NOTIFICATION_ID = 0x5453;
    private static final int REQ_RUN_COMMAND = 0x5047;
    private static final int REQ_STORAGE = 0x5048;
    private static final int REQ_NOTIFICATIONS = 0x5049;

    /** Package-state reads (AppOps, PackageManager) are cached: the modal polls every ~180 ms. */
    private static final long STATE_CACHE_MS = 400L;

    private enum Phase { IDLE, FETCHING, DOWNLOADING, NEEDS_SOURCES, INSTALLING, FAILED }

    /** What the checklist knows right now. */
    private static final class State {
        boolean installed;
        String version = "";
        boolean permission;
        boolean termuxStorage;
        boolean external;
        boolean checking;
        boolean allFiles;

        boolean stepC() { return external && termuxStorage; }

        boolean complete() { return installed && permission && stepC() && allFiles; }
    }

    /** The Activity the modal talks to; the modal reaches this class only through JNI strings. */
    private static volatile TermuxSetup current;

    private final Activity activity;
    private final TermuxBroker broker;
    private final SharedPreferences prefs;
    private final Handler ui = new Handler(Looper.getMainLooper());

    private volatile boolean released;
    private volatile State cachedState;
    private volatile long cachedStateAt;

    // Installer state, written from worker threads and read by the modal's polling.
    private volatile Phase phase = Phase.IDLE;
    private volatile String installDetail = "";
    private volatile long installingSince;
    private volatile long bytesRead;
    private volatile long bytesTotal;
    private final AtomicBoolean busy = new AtomicBoolean(false);
    /** The PackageInstaller session this class created; results for any other id are ignored. */
    private volatile int sessionId = -1;

    /** Whether the Activity is resumed, and the installer screen waiting for it to be. */
    private volatile boolean resumed;
    private volatile Intent pendingConfirm;
    private final android.app.Application.ActivityLifecycleCallbacks lifecycle =
        new android.app.Application.ActivityLifecycleCallbacks() {
            @Override public void onActivityResumed(Activity a) { if (a == activity) resumed = true; }
            @Override public void onActivityPaused(Activity a) { if (a == activity) resumed = false; }
            @Override public void onActivityCreated(Activity a, android.os.Bundle b) { }
            @Override public void onActivityStarted(Activity a) { }
            @Override public void onActivityStopped(Activity a) { }
            @Override public void onActivitySaveInstanceState(Activity a, android.os.Bundle b) { }
            @Override public void onActivityDestroyed(Activity a) { }
        };

    TermuxSetup(Activity activity, TermuxBroker broker) {
        this.activity = activity;
        this.broker = broker;
        this.prefs = activity.getSharedPreferences(TermuxBroker.PREFS, Activity.MODE_PRIVATE);
        try {
            activity.getApplication().registerActivityLifecycleCallbacks(lifecycle);
        } catch (Throwable error) {
            TermuxBroker.ALogger.w(TAG, "Could not watch the Activity lifecycle", error);
        }
        current = this;
    }

    // ------------------------------------------------------------------ entry points for the modal

    /**
     * Runs one checklist action named by the modal (the {@code termux:} part of a start-install
     * spec). Returns false when {@code spec} is not a Termux action at all.
     */
    static boolean handleAction(String spec) {
        if (spec == null) return false;
        String action;
        if (spec.equals("termux")) {
            action = "install";
        } else if (spec.startsWith("termux:")) {
            action = spec.substring("termux:".length());
        } else {
            return false;
        }
        TermuxSetup setup = current;
        if (setup != null) setup.run(action);
        return true;
    }

    /**
     * The installer's result, delivered by {@link RSCodeRuntimeService} (see
     * {@link #ACTION_INSTALL_RESULT}). Dropped when the Activity that owns the install is gone.
     */
    static void onInstallResult(Intent intent) {
        TermuxSetup setup = current;
        if (setup == null) {
            TermuxBroker.ALogger.w(TAG, "Install result with no Activity to receive it");
            return;
        }
        try {
            setup.handleInstallResult(intent);
        } catch (Throwable error) {
            TermuxBroker.ALogger.w(TAG, "Could not handle the install result", error);
        }
    }

    /** The checklist as JSON for the modal, or null before the Activity has created it. */
    static JSONObject snapshot() {
        TermuxSetup setup = current;
        return setup == null ? null : setup.snapshotJson();
    }

    /** Whether the user is in the middle of the checklist (survives process death). */
    static boolean inProgress() {
        TermuxSetup setup = current;
        return setup != null && setup.isInProgress();
    }

    private void run(String action) {
        ui.post(() -> {
            try {
                if (released) return;
                switch (action) {
                    case "begin": begin(); break;
                    case "install": beginInstall(); break;
                    case "allow": onAllowPermission(); break;
                    case "files": onAllowFiles(); break;
                    case "paste": onCopyAndOpen(); break;
                    case "recheck": broker.probeExternalApps(true); break;
                    case "fdroid": openUrl(FDROID_TERMUX); break;
                    case "later": userClosed(); break;
                    case "never": broker.setNeverAsk(); userClosed(); break;
                    default:
                        TermuxBroker.ALogger.w(TAG, "Unknown Termux action: " + action);
                }
            } catch (Throwable error) {
                TermuxBroker.ALogger.w(TAG, "Checklist action failed: " + action, error);
            }
        });
    }

    /** The user chose Termux in the modal: remember the checklist until it is done or skipped. */
    private void begin() {
        if (state().complete()) {
            prefs.edit().putBoolean(KEY_ACTIVE, false).apply();
            return;
        }
        prefs.edit().putBoolean(KEY_ACTIVE, true).apply();
        askNotificationsOnce();
        State s = state();
        if (s.installed && s.permission && s.allFiles && !s.external) {
            broker.probeExternalApps(false);
        }
    }

    boolean isInProgress() {
        return prefs.getBoolean(KEY_ACTIVE, false);
    }

    /** Termux's RUN_COMMAND permission was requested by the broker while Termux was installed. */
    void noteRunCommandAsked() {
        try {
            if (state().installed) prefs.edit().putBoolean(KEY_RC_ASKED, true).apply();
        } catch (Throwable ignored) {
        }
    }

    /** The allow-external-apps probe or another broker state changed. Any thread. */
    void onStateChanged() {
        cachedState = null;
    }

    /** From the Activity's onResume (via the broker, UI thread). */
    void onResume() {
        try {
            if (released) return;
            resumed = true;
            cachedState = null;
            startPendingConfirm();
            if (phase == Phase.NEEDS_SOURCES && canInstall()) {
                beginInstall();
            } else if (phase == Phase.INSTALLING && !state().installed
                    && System.currentTimeMillis() - installingSince > 90_000L) {
                installFailed("The installation did not finish. Try again.");
            }
            if (isInProgress()) {
                if (!broker.termuxSelected()) {
                    // Left open before the user switched to a container: do not bring it back.
                    prefs.edit().putBoolean(KEY_ACTIVE, false).apply();
                    return;
                }
                State s = state();
                if (s.installed && s.permission && s.allFiles && !s.external) {
                    broker.probeExternalApps(true);
                }
                checkComplete(s);
            }
        } catch (Throwable error) {
            TermuxBroker.ALogger.w(TAG, "Could not resume the Termux checklist", error);
        }
    }

    /** Drops the lifecycle hook; the checklist stays remembered. */
    void release() {
        released = true;
        try {
            activity.getApplication().unregisterActivityLifecycleCallbacks(lifecycle);
        } catch (Throwable ignored) {
        }
        if (current == this) current = null;
    }

    /** The user skipped the checklist: it is no longer "in progress". */
    private void userClosed() {
        prefs.edit().putBoolean(KEY_ACTIVE, false).apply();
        cancelReminder();
    }

    /** Once every step passed the checklist is finished and stops coming back. */
    private void checkComplete(State s) {
        if (!s.complete() || !isInProgress()) return;
        prefs.edit().putBoolean(KEY_ACTIVE, false).apply();
        cancelReminder();
        Thread refresh = new Thread(broker::refreshStatus, "rscode-termux-refresh");
        refresh.setDaemon(true);
        refresh.start();
    }

    // ------------------------------------------------------------------ state

    private JSONObject snapshotJson() {
        try {
            State s = state();
            checkComplete(s);
            JSONObject json = new JSONObject();
            json.put("installed", s.installed);
            json.put("version", s.version);
            json.put("permission", s.permission);
            json.put("termuxStorage", s.termuxStorage);
            json.put("external", s.external);
            json.put("checking", s.checking);
            json.put("allFiles", s.allFiles);
            json.put("complete", s.complete());
            json.put("inProgress", isInProgress());
            json.put("phase", phase.name().toLowerCase(Locale.US));
            json.put("detail", installDetail);
            json.put("bytesRead", bytesRead);
            json.put("bytesTotal", bytesTotal);
            json.put("setupCommand", SETUP_COMMAND);
            return json;
        } catch (Throwable error) {
            TermuxBroker.ALogger.w(TAG, "Could not read the Termux checklist", error);
            return null;
        }
    }

    private State state() {
        State known = cachedState;
        long now = System.currentTimeMillis();
        if (known != null && now - cachedStateAt < STATE_CACHE_MS) {
            // The probe flags change on their own thread; everything else may be a bit stale.
            known.external = broker.isAllowExternalOk();
            known.checking = broker.isCheckingExternalApps();
            return known;
        }
        State s = new State();
        PackageManager pm = activity.getPackageManager();
        try {
            PackageInfo info = pm.getPackageInfo(TERMUX_PACKAGE, 0);
            s.installed = true;
            s.version = info.versionName == null ? "" : info.versionName;
        } catch (PackageManager.NameNotFoundException missing) {
            s.installed = false;
        } catch (Throwable error) {
            s.installed = false;
        }
        s.permission = activity.checkSelfPermission(RUN_COMMAND_PERMISSION)
            == PackageManager.PERMISSION_GRANTED;
        s.termuxStorage = s.installed && termuxHasStorage(pm);
        s.external = broker.isAllowExternalOk();
        s.checking = broker.isCheckingExternalApps();
        s.allFiles = broker.hasAllFilesAccess();
        cachedState = s;
        cachedStateAt = now;
        return s;
    }

    /** Termux targets SDK 28, so termux-setup-storage grants the legacy storage permission. */
    private boolean termuxHasStorage(PackageManager pm) {
        try {
            if (pm.checkPermission(android.Manifest.permission.WRITE_EXTERNAL_STORAGE, TERMUX_PACKAGE)
                    == PackageManager.PERMISSION_GRANTED) {
                return true;
            }
            if (Build.VERSION.SDK_INT >= 33
                    && pm.checkPermission("android.permission.READ_MEDIA_IMAGES", TERMUX_PACKAGE)
                        == PackageManager.PERMISSION_GRANTED) {
                return true;
            }
            if (Build.VERSION.SDK_INT >= 30) {
                AppOpsManager ops = (AppOpsManager) activity.getSystemService(Context.APP_OPS_SERVICE);
                int uid = pm.getApplicationInfo(TERMUX_PACKAGE, 0).uid;
                if (ops != null && ops.unsafeCheckOpNoThrow("android:manage_external_storage", uid,
                        TERMUX_PACKAGE) == AppOpsManager.MODE_ALLOWED) {
                    return true;
                }
            }
        } catch (Throwable error) {
            TermuxBroker.ALogger.w(TAG, "Could not read Termux's storage permission", error);
        }
        return false;
    }

    // ------------------------------------------------------------------ actions

    private void onAllowPermission() {
        if (!state().installed) return;
        boolean asked = prefs.getBoolean(KEY_RC_ASKED, false);
        if (asked && !activity.shouldShowRequestPermissionRationale(RUN_COMMAND_PERMISSION)) {
            // Denied with "don't ask again": only the app's settings can grant it now.
            openAppDetails();
            toast("Open Permissions and allow RSCode to run commands in Termux.");
            return;
        }
        prefs.edit().putBoolean(KEY_RC_ASKED, true).apply();
        activity.requestPermissions(new String[]{RUN_COMMAND_PERMISSION}, REQ_RUN_COMMAND);
    }

    private void onAllowFiles() {
        if (Build.VERSION.SDK_INT < 30) {
            activity.requestPermissions(new String[]{
                android.Manifest.permission.WRITE_EXTERNAL_STORAGE,
                android.Manifest.permission.READ_EXTERNAL_STORAGE}, REQ_STORAGE);
        } else {
            broker.openAllFilesSettings();
        }
    }

    private void onCopyAndOpen() {
        try {
            ClipboardManager clipboard =
                (ClipboardManager) activity.getSystemService(Context.CLIPBOARD_SERVICE);
            if (clipboard != null) {
                clipboard.setPrimaryClip(ClipData.newPlainText("Termux setup", SETUP_COMMAND));
            }
        } catch (Throwable error) {
            TermuxBroker.ALogger.w(TAG, "Could not copy the Termux setup command", error);
        }
        postReminder();
        toast("Command copied. Paste it in Termux and press Enter.");
        try {
            Intent launch = activity.getPackageManager().getLaunchIntentForPackage(TERMUX_PACKAGE);
            if (launch != null) {
                activity.startActivity(launch);
                return;
            }
        } catch (Throwable error) {
            TermuxBroker.ALogger.w(TAG, "Could not open Termux", error);
        }
        openUrl(FDROID_TERMUX);
    }

    private volatile boolean notStartedShowing = false;

    /**
     * A command was handed to Termux but Termux never started it: Termux was not running and the
     * system refused to wake it (Xiaomi/HyperOS "Autostart", other vendors' background limits),
     * or Termux has no storage access yet.
     * Opening Termux once starts it; RSCode re-sends the waiting commands when it is back in front.
     * This is a notice about a command in flight, so it is a plain dialog: the setup modal may be
     * closed when it happens.
     */
    void showTermuxNotStarted() {
        if (notStartedShowing) return;
        notStartedShowing = true;
        ui.post(() -> {
            if (activity.isFinishing() || activity.isDestroyed()) {
                notStartedShowing = false;
                return;
            }
            try {
                new android.app.AlertDialog.Builder(activity)
                    .setTitle("Termux Did Not Start")
                    .setMessage("RSCode sent a command to Termux, but Termux did not start it. "
                        + "Android may not have let RSCode start Termux while it was closed, or Termux "
                        + "may not have storage access yet.\n\nOpen Termux once, then come back: RSCode "
                        + "sends the waiting commands again.\n\nIf it keeps happening, run "
                        + "termux-setup-storage in Termux, and on Xiaomi, Redmi and POCO phones also "
                        + "allow Autostart for Termux in its app settings. You can check Termux's "
                        + "settings in RSCode: Linux Backend Setup.")
                    .setPositiveButton("Open Termux", (dialog, which) -> {
                        try {
                            Intent launch = activity.getPackageManager().getLaunchIntentForPackage(TERMUX_PACKAGE);
                            if (launch != null) activity.startActivity(launch);
                        } catch (Throwable error) {
                            TermuxBroker.ALogger.w(TAG, "Could not open Termux", error);
                        }
                    })
                    .setNegativeButton("Later", null)
                    .setOnDismissListener(dialog -> notStartedShowing = false)
                    .show();
            } catch (Throwable error) {
                notStartedShowing = false;
                TermuxBroker.ALogger.w(TAG, "Could not show the Termux start notice", error);
            }
        });
    }

    private void openAppDetails() {
        try {
            Intent intent = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS);
            intent.setData(Uri.parse("package:" + activity.getPackageName()));
            activity.startActivity(intent);
        } catch (Throwable error) {
            TermuxBroker.ALogger.w(TAG, "Could not open app settings", error);
        }
    }

    private void openUrl(String url) {
        try {
            activity.startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
        } catch (Throwable error) {
            TermuxBroker.ALogger.w(TAG, "Could not open " + url, error);
        }
    }

    private void toast(String message) {
        ui.post(() -> {
            try {
                Toast.makeText(activity, message, Toast.LENGTH_LONG).show();
            } catch (Throwable ignored) {
            }
        });
    }

    // ------------------------------------------------------------------ reminder notification

    private void askNotificationsOnce() {
        try {
            if (Build.VERSION.SDK_INT < 33 || prefs.getBoolean(KEY_NOTIF_ASKED, false)) return;
            State s = state();
            // Never overlap with the RUN_COMMAND prompt; ask when the paste step is next.
            if (!s.installed || !s.permission || s.stepC()) return;
            if (activity.checkSelfPermission("android.permission.POST_NOTIFICATIONS")
                    == PackageManager.PERMISSION_GRANTED) {
                return;
            }
            prefs.edit().putBoolean(KEY_NOTIF_ASKED, true).apply();
            activity.requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"},
                REQ_NOTIFICATIONS);
        } catch (Throwable error) {
            TermuxBroker.ALogger.w(TAG, "Could not ask for notifications", error);
        }
    }

    private void postReminder() {
        try {
            if (Build.VERSION.SDK_INT >= 33
                    && activity.checkSelfPermission("android.permission.POST_NOTIFICATIONS")
                        != PackageManager.PERMISSION_GRANTED) {
                return;
            }
            NotificationManager manager =
                (NotificationManager) activity.getSystemService(Context.NOTIFICATION_SERVICE);
            if (manager == null) return;
            Notification.Builder builder;
            if (Build.VERSION.SDK_INT >= 26) {
                manager.createNotificationChannel(new NotificationChannel(CHANNEL_ID, "Termux setup",
                    NotificationManager.IMPORTANCE_DEFAULT));
                builder = new Notification.Builder(activity, CHANNEL_ID);
            } else {
                builder = new Notification.Builder(activity);
            }
            builder.setSmallIcon(android.R.drawable.stat_sys_download_done)
                .setContentTitle("Paste in Termux and press Enter")
                .setContentText("Then allow storage access and come back to RSCode")
                .setAutoCancel(true);
            Intent launch = activity.getPackageManager()
                .getLaunchIntentForPackage(activity.getPackageName());
            if (launch != null) {
                builder.setContentIntent(PendingIntent.getActivity(activity, 0, launch,
                    PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT));
            }
            manager.notify(NOTIFICATION_ID, builder.build());
        } catch (Throwable error) {
            TermuxBroker.ALogger.w(TAG, "Could not post the Termux reminder", error);
        }
    }

    private void cancelReminder() {
        try {
            NotificationManager manager =
                (NotificationManager) activity.getSystemService(Context.NOTIFICATION_SERVICE);
            if (manager != null) manager.cancel(NOTIFICATION_ID);
        } catch (Throwable ignored) {
        }
    }

    // ------------------------------------------------------------------ installer

    private boolean canInstall() {
        try {
            return activity.getPackageManager().canRequestPackageInstalls();
        } catch (Throwable error) {
            return false;
        }
    }

    /** Asks for the "install unknown apps" right when needed, then runs the download. */
    private void beginInstall() {
        Phase p = phase;
        if (p == Phase.FETCHING || p == Phase.DOWNLOADING || p == Phase.INSTALLING) return;
        if (!canInstall()) {
            setPhase(Phase.NEEDS_SOURCES, "Android needs your OK before RSCode can install Termux. "
                + "Allow 'Install unknown apps' for RSCode on the next screen, then come back.");
            try {
                Intent intent = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                    Uri.parse("package:" + activity.getPackageName()));
                activity.startActivity(intent);
            } catch (Throwable error) {
                TermuxBroker.ALogger.w(TAG, "Could not open the install-sources screen", error);
            }
            return;
        }
        if (!busy.compareAndSet(false, true)) return;
        // Installing Termux means the user is on the checklist, even if the modal was reopened.
        prefs.edit().putBoolean(KEY_ACTIVE, true).apply();
        bytesRead = 0;
        bytesTotal = 0;
        setPhase(Phase.FETCHING, "Checking the Termux release...");
        Thread worker = new Thread(() -> {
            try {
                File apk = ensureApk();
                installApk(apk, expectedHash());
            } catch (Throwable error) {
                TermuxBroker.ALogger.w(TAG, "Termux install failed", error);
                String message = error.getMessage();
                installFailed("Could not install Termux: "
                    + (message == null ? error.getClass().getSimpleName() : message));
            }
        }, "rscode-termux-install");
        worker.setDaemon(true);
        worker.start();
    }

    private void setPhase(Phase next, String detail) {
        phase = next;
        installDetail = detail;
        if (next == Phase.INSTALLING) installingSince = System.currentTimeMillis();
    }

    /** Starts the installer's confirmation screen when RSCode is in the foreground (UI thread). */
    private void startPendingConfirm() {
        Intent confirm = pendingConfirm;
        if (confirm == null || !resumed || released || activity.isFinishing()) return;
        pendingConfirm = null;
        try {
            activity.startActivity(confirm);
        } catch (Throwable error) {
            TermuxBroker.ALogger.w(TAG, "Could not open the installer confirmation", error);
        }
    }

    private void installFailed(String message) {
        pendingConfirm = null;
        sessionId = -1;
        deleteApk();
        busy.set(false);
        setPhase(Phase.FAILED, message);
    }

    private File cacheDir() {
        File dir = new File(activity.getCacheDir(), "termux");
        //noinspection ResultOfMethodCallIgnored
        dir.mkdirs();
        return dir;
    }

    private void deleteApk() {
        File dir = new File(activity.getCacheDir(), "termux");
        //noinspection ResultOfMethodCallIgnored
        new File(dir, "termux.apk").delete();
        //noinspection ResultOfMethodCallIgnored
        new File(dir, "termux.apk.part").delete();
    }

    private static boolean deviceIsArm64() {
        for (String abi : Build.SUPPORTED_ABIS) {
            if ("arm64-v8a".equals(abi)) return true;
        }
        return false;
    }

    /** The pinned SHA-256 of the APK this device installs. */
    private static String expectedHash() {
        return deviceIsArm64() ? PINNED_ARM64 : PINNED_UNIVERSAL;
    }

    /**
     * Returns the pinned release's APK for this device, downloading it unless a cached copy still
     * matches the pinned hash. The download is checked against the pin as it arrives, so a
     * tampered file is never kept.
     */
    private File ensureApk() throws Exception {
        File dir = cacheDir();
        File apk = new File(dir, "termux.apk");
        File part = new File(dir, "termux.apk.part");
        String expected = expectedHash();
        if (apk.isFile()) {
            // A cached file is only trusted after it hashes to the pin again.
            if (apk.length() > 0 && expected.equals(sha256(apk))) return apk;
            //noinspection ResultOfMethodCallIgnored
            apk.delete();
        }
        //noinspection ResultOfMethodCallIgnored
        part.delete();

        JSONObject release = new JSONObject(httpText(RELEASE_URL, "application/vnd.github+json"));
        if (!PINNED_TAG.equals(release.optString("tag_name", ""))) {
            throw new IOException("GitHub returned a different release than the pinned one.");
        }
        JSONArray assets = release.getJSONArray("assets");
        JSONObject apkAsset = findAsset(assets, deviceIsArm64() ? "_arm64-v8a.apk" : "_universal.apk");
        if (apkAsset == null) throw new IOException("No Termux APK for this device in the release.");
        String url = apkAsset.getString("browser_download_url");
        requireAllowedUrl(url);
        long size = apkAsset.optLong("size", -1L);

        setPhase(Phase.DOWNLOADING, "Downloading...");
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        HttpURLConnection connection = openChecked(url, "application/octet-stream");
        try {
            int code = connection.getResponseCode();
            if (code != 200) throw new IOException("Download failed (HTTP " + code + ").");
            long total = connection.getContentLengthLong();
            if (total <= 0) total = size;
            bytesTotal = Math.max(total, 0L);
            long done = 0;
            byte[] buffer = new byte[64 * 1024];
            try (InputStream in = connection.getInputStream();
                 FileOutputStream out = new FileOutputStream(part)) {
                int n;
                while ((n = in.read(buffer)) > 0) {
                    if (released) throw new IOException("Cancelled.");
                    digest.update(buffer, 0, n);
                    out.write(buffer, 0, n);
                    done += n;
                    bytesRead = done;
                }
                out.getFD().sync();
            }
            if (total > 0 && done != total) throw new IOException("The download was cut short.");
        } finally {
            connection.disconnect();
        }
        if (!hex(digest.digest()).equals(expected)) {
            //noinspection ResultOfMethodCallIgnored
            part.delete();
            throw new IOException("The download failed verification (SHA-256 mismatch).");
        }
        if (!part.renameTo(apk)) throw new IOException("Could not store the downloaded APK.");
        return apk;
    }

    private static String sha256(File file) throws Exception {
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        try (InputStream in = new FileInputStream(file)) {
            byte[] buffer = new byte[64 * 1024];
            int n;
            while ((n = in.read(buffer)) > 0) digest.update(buffer, 0, n);
        }
        return hex(digest.digest());
    }

    private static JSONObject findAsset(JSONArray assets, String suffix) {
        for (int i = 0; i < assets.length(); i++) {
            JSONObject asset = assets.optJSONObject(i);
            if (asset != null && asset.optString("name", "").endsWith(suffix)) return asset;
        }
        return null;
    }

    private static String hex(byte[] bytes) {
        StringBuilder out = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) out.append(String.format(Locale.US, "%02x", b));
        return out.toString();
    }

    /** Every URL fetched, including each redirect hop, must be https on a GitHub host. */
    private static void requireAllowedUrl(String url) throws IOException {
        URL parsed = new URL(url);
        String host = parsed.getHost() == null ? "" : parsed.getHost().toLowerCase(Locale.US);
        boolean hostOk = host.equals("github.com") || host.equals("api.github.com")
            || host.endsWith(".githubusercontent.com");
        boolean portOk = parsed.getPort() == -1 || parsed.getPort() == 443;
        if (!"https".equals(parsed.getProtocol()) || !hostOk || !portOk || parsed.getUserInfo() != null) {
            throw new IOException("Refusing to download from " + host + ".");
        }
    }

    /**
     * Opens {@code url} and follows redirects by hand so each hop can be checked (the platform
     * follows them blindly, including to other hosts).
     */
    private static HttpURLConnection openChecked(String url, String accept) throws IOException {
        String current = url;
        for (int hop = 0; hop < 6; hop++) {
            requireAllowedUrl(current);
            HttpURLConnection connection = (HttpURLConnection) new URL(current).openConnection();
            connection.setConnectTimeout(15_000);
            connection.setReadTimeout(30_000);
            connection.setInstanceFollowRedirects(false);
            connection.setRequestProperty("User-Agent", USER_AGENT);
            connection.setRequestProperty("Accept", accept);
            int code = connection.getResponseCode();
            if (code == 301 || code == 302 || code == 303 || code == 307 || code == 308) {
                String location = connection.getHeaderField("Location");
                connection.disconnect();
                if (location == null || location.isEmpty()) throw new IOException("Bad redirect.");
                current = new URL(new URL(current), location).toString();
                continue;
            }
            return connection;
        }
        throw new IOException("Too many redirects.");
    }

    private static String httpText(String url, String accept) throws IOException {
        HttpURLConnection connection = openChecked(url, accept);
        try {
            int code = connection.getResponseCode();
            if (code == 403 || code == 429) {
                throw new IOException("GitHub is limiting requests right now. Try again later or "
                    + "use another source.");
            }
            if (code != 200) throw new IOException("GitHub answered HTTP " + code + ".");
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            try (InputStream in = connection.getInputStream()) {
                byte[] buffer = new byte[8192];
                int n;
                while ((n = in.read(buffer)) > 0) {
                    out.write(buffer, 0, n);
                    if (out.size() > 4 * 1024 * 1024) throw new IOException("The response is too large.");
                }
            }
            return new String(out.toByteArray(), "UTF-8");
        } finally {
            connection.disconnect();
        }
    }

    /**
     * Takes the installer's result (from the PendingIntent we gave the session). Only the
     * session we created counts, and the screen the installer wants shown must belong to a system
     * app, so a forged result cannot make RSCode start an arbitrary activity.
     */
    private void handleInstallResult(Intent intent) {
        int session = intent.getIntExtra(PackageInstaller.EXTRA_SESSION_ID, -1);
        if (session < 0 || session != sessionId) {
            TermuxBroker.ALogger.w(TAG, "Ignoring an install result for session " + session);
            return;
        }
        int status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
        String message = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE);
        switch (status) {
            case PackageInstaller.STATUS_PENDING_USER_ACTION: {
                Intent confirm = safeConfirmIntent(intent.getParcelableExtra(Intent.EXTRA_INTENT));
                if (confirm == null) {
                    installFailed("Android's installer screen could not be verified, so the "
                        + "installation was stopped.");
                    break;
                }
                setPhase(Phase.INSTALLING, "Confirm the installation in Android's installer.");
                // API 29+ restricts background activity starts: start it through the Activity
                // while it is in the foreground, otherwise keep it for onResume().
                pendingConfirm = confirm;
                ui.post(this::startPendingConfirm);
                break;
            }
            case PackageInstaller.STATUS_SUCCESS:
                sessionId = -1;
                deleteApk();
                busy.set(false);
                cachedState = null;
                setPhase(Phase.IDLE, "");
                Thread refresh = new Thread(broker::refreshStatus, "rscode-termux-refresh");
                refresh.setDaemon(true);
                refresh.start();
                break;
            case PackageInstaller.STATUS_FAILURE_ABORTED:
                installFailed("The installation was cancelled.");
                break;
            case PackageInstaller.STATUS_FAILURE_CONFLICT:
                installFailed("Another Termux with a different signature is installed. Uninstall "
                    + "it first, or keep using it and skip this step."
                    + (message == null ? "" : " (" + message + ")"));
                break;
            default:
                installFailed("Install failed: " + (message == null ? "status " + status : message));
                break;
        }
    }

    /**
     * The confirmation screen is started with RSCode's identity, so it must resolve to a system
     * app, and it must not carry URI grants. Returns null when it cannot be vouched for.
     */
    private Intent safeConfirmIntent(Intent confirm) {
        if (confirm == null) return null;
        confirm.setFlags(confirm.getFlags() & ~(Intent.FLAG_GRANT_READ_URI_PERMISSION
            | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
            | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION
            | Intent.FLAG_GRANT_PREFIX_URI_PERMISSION));
        try {
            ResolveInfo info = activity.getPackageManager().resolveActivity(confirm, 0);
            if (info == null || info.activityInfo == null || info.activityInfo.applicationInfo == null) {
                return null;
            }
            boolean system = (info.activityInfo.applicationInfo.flags & ApplicationInfo.FLAG_SYSTEM) != 0;
            return system ? confirm : null;
        } catch (Throwable error) {
            TermuxBroker.ALogger.w(TAG, "Could not resolve the installer screen", error);
            return null;
        }
    }

    /**
     * Streams the APK into a PackageInstaller session, hashing what is actually written. The
     * session is abandoned when the hash is not the pinned one, so nothing but the pinned build
     * is ever committed, even if the cached file changed after it was checked.
     */
    private void installApk(File apk, String expected) throws Exception {
        setPhase(Phase.INSTALLING, "Installing Termux...");
        PackageInstaller installer = activity.getPackageManager().getPackageInstaller();
        PackageInstaller.SessionParams params =
            new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
        params.setAppPackageName(TERMUX_PACKAGE);
        int id = installer.createSession(params);
        sessionId = id;
        PackageInstaller.Session session = installer.openSession(id);
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            try (InputStream in = new FileInputStream(apk);
                 OutputStream out = session.openWrite("termux.apk", 0, apk.length())) {
                byte[] buffer = new byte[64 * 1024];
                int n;
                while ((n = in.read(buffer)) > 0) {
                    digest.update(buffer, 0, n);
                    out.write(buffer, 0, n);
                }
                session.fsync(out);
            }
            if (!hex(digest.digest()).equals(expected)) {
                throw new IOException("The APK changed after it was verified, so it was not installed.");
            }
            // The result goes to RSCodeRuntimeService through our own PendingIntent: the service is
            // not exported, so nothing else can deliver one. It must be mutable so the installer
            // can add its status extras.
            Context app = activity.getApplicationContext();
            Intent result = new Intent(app, RSCodeRuntimeService.class).setAction(ACTION_INSTALL_RESULT);
            int flags = PendingIntent.FLAG_UPDATE_CURRENT;
            if (Build.VERSION.SDK_INT >= 31) flags |= PendingIntent.FLAG_MUTABLE;
            PendingIntent pending = PendingIntent.getService(app, id, result, flags);
            session.commit(pending.getIntentSender());
        } catch (Exception error) {
            try {
                session.abandon();
            } catch (Throwable ignored) {
            }
            throw error;
        } finally {
            session.close();
        }
    }
}

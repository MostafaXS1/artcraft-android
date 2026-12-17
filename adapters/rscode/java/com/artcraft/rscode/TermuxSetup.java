package com.artcraft.rscode;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.AppOpsManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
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
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * A persistent "Set Up Termux" checklist.
 *
 * <p>Four steps: install Termux (from GitHub, verified by SHA-256, through the system
 * {@link PackageInstaller}), allow RSCode to run commands in Termux, run one pasted line inside
 * Termux (storage access + allow-external-apps), and allow RSCode to reach shared storage.
 * The checklist is remembered in {@code SharedPreferences} ("setup_in_progress") while the user
 * works through it, so it comes back when they return from Termux or the Android settings
 * screens. While they are in Termux a notification reminds them what to do.</p>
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
    private static final String RELEASE_URL =
        "https://api.github.com/repos/termux/termux-app/releases/latest";
    private static final String USER_AGENT = "RSCode-Android";

    /** A release whose APK hashes are pinned in the app; the release's own sums must agree. */
    private static final String PINNED_TAG = "v0.118.3";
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

    private static final String MARK_DONE = "✓";
    private static final String MARK_TODO = "•";
    private static final String MARK_WORKING = "…";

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

        String signature() {
            return installed + "|" + version + "|" + permission + "|" + termuxStorage + "|"
                + external + "|" + checking + "|" + allFiles;
        }
    }

    private final Activity activity;
    private final TermuxBroker broker;
    private final SharedPreferences prefs;
    private final Handler ui = new Handler(Looper.getMainLooper());

    // UI-thread state.
    private AlertDialog dialog;
    private LinearLayout content;
    private TextView installDetailView;
    private boolean explicit;
    private boolean autoShown;
    private boolean completionHandled;
    private String lastSignature = "";

    private volatile boolean released;

    // Installer state, written from worker threads.
    private volatile Phase phase = Phase.IDLE;
    private volatile String installDetail = "";
    private volatile long installingSince;
    private final AtomicBoolean busy = new AtomicBoolean(false);
    private BroadcastReceiver installReceiver;

    private final Runnable poll = new Runnable() {
        @Override
        public void run() {
            try {
                if (dialog == null) return;
                if (!lastSignature.equals(state().signature())) render();
            } catch (Throwable error) {
                TermuxBroker.ALogger.w(TAG, "Checklist refresh failed", error);
            }
            if (dialog != null) ui.postDelayed(this, 1500L);
        }
    };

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
    }

    // ------------------------------------------------------------------ entry points

    /** Whether the user is in the middle of the checklist. */
    boolean isInProgress() {
        return prefs.getBoolean(KEY_ACTIVE, false);
    }

    /** Shows the checklist because the user (or the extension) asked for it. Any thread. */
    void show() {
        ui.post(() -> showOnUi(true));
    }

    /** Shows the checklist only when a step is still open; otherwise a toast. Any thread. */
    void showIfNeeded() {
        ui.post(() -> {
            try {
                if (state().complete()) {
                    Toast.makeText(activity, "Termux is ready.", Toast.LENGTH_LONG).show();
                } else {
                    showOnUi(true);
                }
            } catch (Throwable error) {
                TermuxBroker.ALogger.w(TAG, "Could not check Termux setup", error);
            }
        });
    }

    /**
     * The broker noticed something is missing. Shows the checklist unless Termux is not the
     * chosen environment, the user asked not to be bothered, or it was already offered. Any
     * thread.
     */
    void autoPrompt() {
        ui.post(() -> {
            try {
                if (dialog != null) {
                    render();
                    return;
                }
                if (autoShown || !broker.termuxChosen() || broker.isNeverAsk()) return;
                if (state().complete()) return;
                autoShown = true;
                showOnUi(false);
            } catch (Throwable error) {
                TermuxBroker.ALogger.w(TAG, "Could not offer Termux setup", error);
            }
        });
    }

    /** Lets {@link #autoPrompt()} offer the checklist again. */
    void resetAutoPrompt() {
        ui.post(() -> autoShown = false);
    }

    /** The allow-external-apps probe or another broker state changed. Any thread. */
    void onStateChanged() {
        ui.post(() -> {
            if (dialog != null) render();
        });
    }

    /** Termux's RUN_COMMAND permission was requested by the broker while Termux was installed. */
    void noteRunCommandAsked() {
        try {
            if (state().installed) prefs.edit().putBoolean(KEY_RC_ASKED, true).apply();
        } catch (Throwable ignored) {
        }
    }

    /** From the Activity's onResume (UI thread). */
    void onResume() {
        try {
            if (released) return;
            resumed = true;
            startPendingConfirm();
            boolean inProgress = isInProgress();
            if (inProgress && dialog == null && !broker.termuxChosen()) {
                // Left open before the user switched to a container or the Android shell:
                // do not bring it back on every start.
                prefs.edit().putBoolean(KEY_ACTIVE, false).apply();
                return;
            }
            if (!inProgress && dialog == null) return;
            if (phase == Phase.NEEDS_SOURCES && canInstall()) {
                beginInstall();
            } else if (phase == Phase.INSTALLING && !state().installed
                    && System.currentTimeMillis() - installingSince > 90_000L) {
                installFailed("The installation did not finish. Try again.");
            }
            State s = state();
            if (s.installed && s.permission && s.allFiles && !s.external) {
                broker.probeExternalApps(true);
            }
            if (dialog != null) {
                render();
            } else if (inProgress) {
                showOnUi(true);
            }
        } catch (Throwable error) {
            TermuxBroker.ALogger.w(TAG, "Could not resume the Termux checklist", error);
        }
    }

    /** Dismisses the checklist without forgetting it, and drops the install receiver. */
    void release() {
        released = true;
        unregisterInstallReceiver();
        try {
            activity.getApplication().unregisterActivityLifecycleCallbacks(lifecycle);
        } catch (Throwable ignored) {
        }
        ui.post(() -> {
            try {
                ui.removeCallbacks(poll);
                if (dialog != null) dialog.dismiss();
            } catch (Throwable ignored) {
            }
        });
    }

    // ------------------------------------------------------------------ dialog

    private void showOnUi(boolean userRequested) {
        try {
            if (released || activity.isFinishing() || activity.isDestroyed()) return;
            if (userRequested) explicit = true;
            prefs.edit().putBoolean(KEY_ACTIVE, true).apply();
            if (dialog != null && dialog.isShowing()) {
                render();
                return;
            }
            completionHandled = false;
            AlertDialog.Builder builder = new AlertDialog.Builder(activity);
            Context context = builder.getContext();
            ScrollView scroll = new ScrollView(context);
            content = new LinearLayout(context);
            content.setOrientation(LinearLayout.VERTICAL);
            int pad = dp(20);
            content.setPadding(pad, dp(8), pad, dp(8));
            scroll.addView(content, new ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
            builder.setTitle("Set Up Termux")
                .setView(scroll)
                .setNeutralButton("Close", (d, which) -> userClosed())
                .setOnCancelListener(d -> userClosed())
                .setOnDismissListener(d -> onDismissed());
            dialog = builder.create();
            dialog.setCanceledOnTouchOutside(false);
            dialog.show();
            render();
            ui.removeCallbacks(poll);
            ui.postDelayed(poll, 1500L);
            askNotificationsOnce();
        } catch (Throwable error) {
            dialog = null;
            content = null;
            TermuxBroker.ALogger.w(TAG, "Could not show the Termux checklist", error);
        }
    }

    private void onDismissed() {
        ui.removeCallbacks(poll);
        dialog = null;
        content = null;
        installDetailView = null;
    }

    /** The user closed the checklist: it is no longer "in progress". */
    private void userClosed() {
        prefs.edit().putBoolean(KEY_ACTIVE, false).apply();
        cancelReminder();
    }

    private void render() {
        if (dialog == null || content == null) return;
        try {
            State s = state();
            lastSignature = s.signature();
            Context c = content.getContext();
            content.removeAllViews();
            installDetailView = null;
            boolean allDone = s.complete();

            if (allDone) {
                TextView ready = text(c, "Termux is ready.", 18, true);
                ready.setPadding(0, dp(4), 0, dp(8));
                content.addView(ready);
            }

            // a. Install Termux
            boolean installing = phase == Phase.FETCHING || phase == Phase.DOWNLOADING
                || phase == Phase.INSTALLING;
            LinearLayout a = step(c, s.installed ? MARK_DONE : (installing ? MARK_WORKING : MARK_TODO),
                "Install Termux",
                s.installed
                    ? ("Termux " + (s.version.isEmpty() ? "" : s.version + " ") + "is installed.")
                    : "RSCode runs Git, your toolchain and the terminal inside Termux.");
            if (!s.installed) {
                TextView detail = text(c, installDetail, 13, false);
                detail.setVisibility(installDetail.isEmpty() ? View.GONE : View.VISIBLE);
                if (phase == Phase.FAILED) detail.setTextColor(0xFFD32F2F);
                a.addView(detail);
                installDetailView = detail;
                String label = installing ? "Working…"
                    : phase == Phase.NEEDS_SOURCES ? "Allow installs…"
                    : phase == Phase.FAILED ? "Try again" : "Install from GitHub";
                Button install = button(c, label, false, v -> onInstallClick());
                install.setEnabled(!installing);
                a.addView(install);
                a.addView(button(c, "Other sources (F-Droid)", true, v -> openUrl(FDROID_TERMUX)));
            }
            content.addView(a);

            // b. RUN_COMMAND permission
            LinearLayout b = step(c, s.permission ? MARK_DONE : MARK_TODO,
                "Allow RSCode to run commands in Termux",
                s.permission ? "RSCode may run commands in Termux."
                    : s.installed ? "Android asks once for permission to run commands in Termux."
                    : "Available once Termux is installed.");
            if (!s.permission) {
                Button allow = button(c, "Allow", false, v -> onAllowPermission());
                allow.setEnabled(s.installed);
                b.addView(allow);
            }
            content.addView(b);

            // c. One paste in Termux
            boolean c3 = s.stepC();
            LinearLayout cc = step(c, c3 ? MARK_DONE : (s.checking ? MARK_WORKING : MARK_TODO),
                "Set up Termux (one paste)",
                c3 ? "Termux accepts commands from RSCode and can reach your storage."
                    : "Paste it in Termux, press Enter, and allow storage access when Termux "
                        + "asks. Then come back here.");
            if (!c3) {
                TextView status = text(c, "Storage access: " + (s.termuxStorage ? "allowed" : "not yet")
                    + "   Commands from RSCode: " + (s.external ? "allowed"
                        : s.checking ? "checking…" : "not yet"), 13, false);
                cc.addView(status);
                if (!s.allFiles && !s.external) {
                    cc.addView(text(c, "RSCode can only verify this after file access (next step) "
                        + "is allowed.", 13, false));
                }
                TextView command = text(c, SETUP_COMMAND, 12, false);
                command.setTypeface(Typeface.MONOSPACE);
                command.setTextIsSelectable(true);
                command.setBackgroundColor(0x22808080);
                command.setPadding(dp(8), dp(8), dp(8), dp(8));
                LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
                lp.topMargin = dp(6);
                command.setLayoutParams(lp);
                cc.addView(command);
                Button open = button(c, "Copy and Open Termux", false, v -> onCopyAndOpen());
                open.setEnabled(s.installed);
                cc.addView(open);
            }
            content.addView(cc);

            // d. All files access
            LinearLayout d = step(c, s.allFiles ? MARK_DONE : MARK_TODO,
                "Allow RSCode to reach your files",
                s.allFiles ? "RSCode can exchange files with Termux."
                    : "RSCode needs “All files access” to read what Termux writes.");
            if (!s.allFiles) {
                d.addView(button(c, "Allow", false, v -> onAllowFiles()));
            }
            content.addView(d);

            if (!allDone && !explicit) {
                Button never = button(c, "Don’t show again", true, v -> {
                    broker.setNeverAsk();
                    userClosed();
                    if (dialog != null) dialog.dismiss();
                });
                content.addView(never);
            }

            Button neutral = dialog.getButton(AlertDialog.BUTTON_NEUTRAL);
            if (neutral != null) neutral.setText(allDone ? "Done" : "Close");

            if (allDone) handleComplete();
        } catch (Throwable error) {
            TermuxBroker.ALogger.w(TAG, "Could not draw the Termux checklist", error);
        }
    }

    private void handleComplete() {
        if (completionHandled) return;
        completionHandled = true;
        prefs.edit().putBoolean(KEY_ACTIVE, false).apply();
        cancelReminder();
        Thread refresh = new Thread(broker::refreshStatus, "rscode-termux-refresh");
        refresh.setDaemon(true);
        refresh.start();
    }

    // ------------------------------------------------------------------ view helpers

    private int dp(int value) {
        return (int) (value * activity.getResources().getDisplayMetrics().density + 0.5f);
    }

    private TextView text(Context c, String value, int sp, boolean bold) {
        TextView view = new TextView(c);
        view.setText(value);
        view.setTextSize(sp);
        if (bold) view.setTypeface(view.getTypeface(), Typeface.BOLD);
        else if (sp <= 14) view.setAlpha(0.8f);
        return view;
    }

    private LinearLayout step(Context c, String mark, String title, String explanation) {
        LinearLayout row = new LinearLayout(c);
        row.setOrientation(LinearLayout.VERTICAL);
        row.setPadding(0, dp(10), 0, dp(6));
        TextView header = text(c, mark + "  " + title, 16, true);
        row.addView(header);
        TextView body = text(c, explanation, 14, false);
        body.setPadding(dp(22), dp(2), 0, 0);
        row.addView(body);
        return row;
    }

    private Button button(Context c, String label, boolean secondary, View.OnClickListener click) {
        Button b = secondary
            ? new Button(c, null, android.R.attr.borderlessButtonStyle) : new Button(c);
        b.setText(label);
        b.setAllCaps(false);
        b.setOnClickListener(v -> {
            try {
                click.onClick(v);
            } catch (Throwable error) {
                TermuxBroker.ALogger.w(TAG, "Checklist action failed", error);
            }
        });
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.gravity = Gravity.START;
        lp.leftMargin = dp(secondary ? 14 : 18);
        b.setLayoutParams(lp);
        return b;
    }

    // ------------------------------------------------------------------ state

    private State state() {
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
     * system refused to wake it (Xiaomi/HyperOS "Autostart", other vendors' background limits).
     * Opening Termux once starts it; RSCode re-sends the waiting commands when it is back in front.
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
                    .setMessage("RSCode sent a command to Termux, but Android did not let RSCode start "
                        + "Termux while it was closed.\n\nOpen Termux once, then come back: RSCode sends "
                        + "the waiting commands again.\n\nOn Xiaomi, Redmi and POCO phones, also allow "
                        + "Autostart for Termux in its app settings so this does not happen again. "
                        + "If Termux is already open, run \"Android: Set Up Termux\" to check its settings.")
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

    private void onInstallClick() {
        Phase p = phase;
        if (p == Phase.FETCHING || p == Phase.DOWNLOADING || p == Phase.INSTALLING) return;
        beginInstall();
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
        if (!canInstall()) {
            setPhase(Phase.NEEDS_SOURCES, "Android needs your OK before RSCode can install Termux. "
                + "Allow “Install unknown apps” for RSCode on the next screen, then come back.");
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
        setPhase(Phase.FETCHING, "Checking the latest Termux release…");
        Thread worker = new Thread(() -> {
            try {
                File apk = ensureApk();
                installApk(apk);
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
        ui.post(() -> {
            if (dialog != null) render();
        });
    }

    /** Updates the one detail line without rebuilding the checklist. */
    private void setProgress(String detail) {
        installDetail = detail;
        ui.post(() -> {
            if (installDetailView != null) {
                installDetailView.setText(detail);
                installDetailView.setVisibility(View.VISIBLE);
            }
        });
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
        unregisterInstallReceiver();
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

    /** Returns the verified APK, downloading it first when it is not cached. */
    private File ensureApk() throws Exception {
        File dir = cacheDir();
        File apk = new File(dir, "termux.apk");
        File part = new File(dir, "termux.apk.part");
        if (apk.isFile() && apk.length() > 0) return apk; // written only after verification
        //noinspection ResultOfMethodCallIgnored
        part.delete();

        JSONObject release = new JSONObject(httpText(RELEASE_URL, "application/vnd.github+json"));
        String tag = release.optString("tag_name", "");
        JSONArray assets = release.getJSONArray("assets");
        boolean arm64 = false;
        for (String abi : Build.SUPPORTED_ABIS) {
            if ("arm64-v8a".equals(abi)) arm64 = true;
        }
        JSONObject apkAsset = findAsset(assets, arm64 ? "_arm64-v8a.apk" : "_universal.apk");
        boolean pinnedArm64 = arm64 && apkAsset != null;
        if (apkAsset == null) apkAsset = findAsset(assets, "_universal.apk");
        JSONObject sumsAsset = findAsset(assets, "_sha256sums");
        if (apkAsset == null) throw new IOException("No Termux APK for this device in the release.");
        String name = apkAsset.getString("name");
        String url = apkAsset.getString("browser_download_url");
        long size = apkAsset.optLong("size", -1L);
        if (!url.startsWith("https://")) throw new IOException("The download is not served over HTTPS.");

        String expected = null;
        if (sumsAsset != null) {
            String sums = httpText(sumsAsset.getString("browser_download_url"), "application/octet-stream");
            expected = parseSums(sums).get(name);
        }
        if (PINNED_TAG.equals(tag)) {
            String pinned = pinnedArm64 ? PINNED_ARM64 : PINNED_UNIVERSAL;
            if (expected != null && !expected.equals(pinned)) {
                throw new IOException("The release checksum does not match the pinned value.");
            }
            expected = pinned;
        }
        if (expected == null || !expected.matches("[0-9a-f]{64}")) {
            throw new IOException("The APK's SHA-256 could not be verified, so it was not installed.");
        }

        setPhase(Phase.DOWNLOADING, "Downloading…");
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        HttpURLConnection connection = open(url, "application/octet-stream");
        try {
            int code = connection.getResponseCode();
            if (code != 200) throw new IOException("Download failed (HTTP " + code + ").");
            long total = connection.getContentLengthLong();
            if (total <= 0) total = size;
            long done = 0;
            long lastUi = 0;
            byte[] buffer = new byte[64 * 1024];
            try (InputStream in = connection.getInputStream();
                 FileOutputStream out = new FileOutputStream(part)) {
                int n;
                while ((n = in.read(buffer)) > 0) {
                    if (released) throw new IOException("Cancelled.");
                    digest.update(buffer, 0, n);
                    out.write(buffer, 0, n);
                    done += n;
                    long now = System.currentTimeMillis();
                    if (now - lastUi > 250L) {
                        lastUi = now;
                        setProgress(progress(done, total));
                    }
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

    private static String progress(long done, long total) {
        if (total > 0) {
            return String.format(Locale.US, "Downloading %.1f / %.1f MB",
                done / 1048576.0, total / 1048576.0);
        }
        return String.format(Locale.US, "Downloading %.1f MB", done / 1048576.0);
    }

    private static JSONObject findAsset(JSONArray assets, String suffix) {
        for (int i = 0; i < assets.length(); i++) {
            JSONObject asset = assets.optJSONObject(i);
            if (asset != null && asset.optString("name", "").endsWith(suffix)) return asset;
        }
        return null;
    }

    private static Map<String, String> parseSums(String text) {
        Map<String, String> sums = new HashMap<>();
        for (String raw : text.split("\n")) {
            String line = raw.trim();
            if (line.isEmpty()) continue;
            int split = -1;
            for (int i = 0; i < line.length(); i++) {
                if (Character.isWhitespace(line.charAt(i))) {
                    split = i;
                    break;
                }
            }
            if (split <= 0) continue;
            String hash = line.substring(0, split).toLowerCase(Locale.US);
            String file = line.substring(split).trim();
            if (file.startsWith("*")) file = file.substring(1);
            if (file.startsWith("./")) file = file.substring(2);
            sums.put(file, hash);
        }
        return sums;
    }

    private static String hex(byte[] bytes) {
        StringBuilder out = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) out.append(String.format(Locale.US, "%02x", b));
        return out.toString();
    }

    private static HttpURLConnection open(String url, String accept) throws IOException {
        HttpURLConnection connection = (HttpURLConnection) new URL(url).openConnection();
        connection.setConnectTimeout(15_000);
        connection.setReadTimeout(30_000);
        connection.setInstanceFollowRedirects(true);
        connection.setRequestProperty("User-Agent", USER_AGENT);
        connection.setRequestProperty("Accept", accept);
        return connection;
    }

    private static String httpText(String url, String accept) throws IOException {
        HttpURLConnection connection = open(url, accept);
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

    private String resultAction() {
        return activity.getPackageName() + ".TERMUX_INSTALL_RESULT";
    }

    private void registerInstallReceiver() {
        unregisterInstallReceiver();
        final Context app = activity.getApplicationContext();
        BroadcastReceiver receiver = new BroadcastReceiver() {
            @Override
            public void onReceive(Context context, Intent intent) {
                try {
                    handleInstallResult(context, intent);
                } catch (Throwable error) {
                    TermuxBroker.ALogger.w(TAG, "Could not handle the install result", error);
                }
            }
        };
        IntentFilter filter = new IntentFilter(resultAction());
        if (Build.VERSION.SDK_INT >= 33) {
            app.registerReceiver(receiver, filter, Context.RECEIVER_NOT_EXPORTED);
        } else {
            app.registerReceiver(receiver, filter);
        }
        synchronized (this) {
            installReceiver = receiver;
        }
    }

    private void unregisterInstallReceiver() {
        BroadcastReceiver receiver;
        synchronized (this) {
            receiver = installReceiver;
            installReceiver = null;
        }
        if (receiver != null) {
            try {
                activity.getApplicationContext().unregisterReceiver(receiver);
            } catch (Throwable ignored) {
            }
        }
    }

    private void handleInstallResult(Context context, Intent intent) {
        int status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
        String message = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE);
        switch (status) {
            case PackageInstaller.STATUS_PENDING_USER_ACTION: {
                Intent confirm = intent.getParcelableExtra(Intent.EXTRA_INTENT);
                setPhase(Phase.INSTALLING, "Confirm the installation in Android’s installer.");
                if (confirm != null) {
                    // API 29+ restricts background activity starts: start it through the Activity
                    // while it is in the foreground, otherwise keep it for onResume().
                    pendingConfirm = confirm;
                    startPendingConfirm();
                }
                break;
            }
            case PackageInstaller.STATUS_SUCCESS:
                unregisterInstallReceiver();
                deleteApk();
                busy.set(false);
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

    private void installApk(File apk) throws IOException {
        setPhase(Phase.INSTALLING, "Installing Termux…");
        PackageInstaller installer = activity.getPackageManager().getPackageInstaller();
        registerInstallReceiver();
        PackageInstaller.SessionParams params =
            new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
        params.setAppPackageName(TERMUX_PACKAGE);
        int id = installer.createSession(params);
        PackageInstaller.Session session = installer.openSession(id);
        try {
            try (InputStream in = new FileInputStream(apk);
                 OutputStream out = session.openWrite("termux.apk", 0, apk.length())) {
                byte[] buffer = new byte[64 * 1024];
                int n;
                while ((n = in.read(buffer)) > 0) out.write(buffer, 0, n);
                session.fsync(out);
            }
            Intent result = new Intent(resultAction());
            result.setPackage(activity.getPackageName());
            int flags = PendingIntent.FLAG_UPDATE_CURRENT;
            if (Build.VERSION.SDK_INT >= 31) flags |= PendingIntent.FLAG_MUTABLE;
            PendingIntent pending = PendingIntent.getBroadcast(
                activity.getApplicationContext(), id, result, flags);
            session.commit(pending.getIntentSender());
        } catch (IOException | RuntimeException error) {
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

package com.artcraft.launcher;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.ComponentName;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.widget.ProgressBar;
import android.widget.Toast;

import androidx.core.content.ContextCompat;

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
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Updates and installs from GitHub releases.
 *
 * <p>Two update paths:
 * <ul>
 *   <li><b>Self-update</b>: the launcher itself (from storytold/craft-launcher releases tagged
 *       android-v...).
 *   <li><b>App installs</b>: Craft apps (from MostafaXS1/artcraft-android and per-app repos).
 * </ul>
 */
final class Updater {

    /**
     * Stderr logger used instead of the platform logger: diagnostics still reach
     * logcat for on-device debugging, but no platform logger calls (which would
     * expose diagnostic strings in release builds) are shipped.
     */
    private static final class ALogger {
        private static int emit(char level, String tag, String msg, Throwable tr) {
            System.err.format("%c/%s: %s%n", level, tag == null ? "" : tag, msg);
            if (tr != null) {
                tr.printStackTrace(System.err);
            }
            return 0;
        }
        static int w(String tag, String msg) { return emit('W', tag, msg, null); }
        static int w(String tag, String msg, Throwable tr) { return emit('W', tag, msg, tr); }
        static int i(String tag, String msg) { return emit('I', tag, msg, null); }
        static int e(String tag, String msg, Throwable tr) { return emit('E', tag, msg, tr); }
    }
    private static final String TAG = "ArtCraftLauncher";
    /** The repository for launcher self-updates. */
    static final String LAUNCHER_REPO = "MostafaXS1/artcraft-android";
    private static final String LAUNCHER_API = "https://api.github.com/repos/" + LAUNCHER_REPO + "/releases?per_page=20";
    private static final Pattern LAUNCHER_TAG_VERSION = Pattern.compile("^v?(\\d+)\\.(\\d+)\\.(\\d+)(?:-(\\d+))?$");
    private static final Pattern NAME_VERSION = Pattern.compile("^v?(\\d+)\\.(\\d+)\\.(\\d+)(?:-(\\d+))?(?:-android)?");
    private static final String INSTALL_ACTION = "ai.storyteller.artcraftlauncher.APP_INSTALLED";

    private final Activity activity;
    private final File filesDir;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService net = Executors.newSingleThreadExecutor();
    private boolean busy;
    private boolean receiverRegistered;

    /** A newer release: its tag, title, notes and APK. */
    private static final class Release {
        String tag;
        String title;
        String notes;
        String apkUrl;
        long apkSize;
        int[] version;
        String expectedSha256;
    }

    Updater(Activity activity) {
        this.activity = activity;
        this.filesDir = activity.getFilesDir();
    }

    /** Whether the startup check is on (Help > Check for Updates at Startup). */
    boolean checkAtStartup() {
        return prefs().getBoolean("check_updates_startup", true);
    }

    /**
     * Look for a newer launcher release. {@code manual}: the user asked, so say so when there is
     * none or the check fails, and offer a skipped version again.
     */
    void check(boolean manual) {
        if (busy) {
            return;
        }
        busy = true;
        if (manual) {
            toast("Checking for launcher updates…");
        }
        net.execute(() -> {
            Release r = null;
            String error = null;
            try {
                r = newestLauncher();
            } catch (Exception e) {
                ALogger.w(TAG, "launcher update check", e);
                error = e.getMessage();
            }
            final Release found = r;
            final String failed = error;
            main.post(() -> {
                busy = false;
                if (activity.isFinishing()) {
                    return;
                }
                if (failed != null) {
                    if (manual) {
                        toast("Couldn't check for updates: " + failed);
                    }
                } else if (found == null) {
                    if (manual) {
                        toast("ArtCraft Launcher is up to date (" + currentName() + ").");
                    }
                } else if (manual || !found.tag.equals(prefs().getString("skipped", ""))) {
                    offerLauncherUpdate(found);
                }
            });
        });
    }

    // --- Install a Craft app APK ------------------------------------------------------------

    /** Install an app APK from a URL (called via bridge). */
    void installApp(String appId, String apkUrl, String expectedSha256) {
        if (busy) {
            return;
        }
        busy = true;
        toast("Downloading " + appId + "…");
        net.execute(() -> {
            File apk = new File(activity.getCacheDir(), appId + ".apk");
            String error = null;
            try {
                HttpURLConnection c = open(apkUrl);
                long total = c.getContentLengthLong();
                long done = 0;
                MessageDigest md = MessageDigest.getInstance("SHA-256");
                try (InputStream in = c.getInputStream(); OutputStream out = new FileOutputStream(apk)) {
                    byte[] buf = new byte[65536];
                    for (int n; (n = in.read(buf)) > 0; ) {
                        out.write(buf, 0, n);
                        md.update(buf, 0, n);
                        done += n;
                        if (total > 0) {
                            // Progress could be sent via bridge
                        }
                    }
                } finally {
                    c.disconnect();
                }
                if (expectedSha256 != null && !expectedSha256.trim().isEmpty()) {
                    String actualSha256 = bytesToHex(md.digest());
                    if (!actualSha256.equalsIgnoreCase(expectedSha256.trim())) {
                        throw new SecurityException("SHA-256 mismatch for " + appId + ": expected " + expectedSha256 + ", got " + actualSha256);
                    }
                }
            } catch (Exception e) {
                ALogger.w(TAG, "app download " + appId, e);
                error = e.getMessage();
                //noinspection ResultOfMethodCallIgnored
                apk.delete();
            }
            final String failed = error;
            main.post(() -> {
                busy = false;
                if (cancelled != null && cancelled[0]) {
                    return;
                }
                if (failed != null) {
                    toast("Download failed: " + failed);
                    return;
                }
                installApk(apk, appId);
            });
        });
    }

    private void installApk(File apk, String appId) {
        if (!canRequestInstalls()) {
            prefs().edit().putBoolean("awaiting-permission-" + appId, true).apply();
            toast("Allow ArtCraft Launcher to install apps, then come back to finish.");
            activity.startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                    Uri.parse("package:" + activity.getPackageName())));
            return;
        }
        registerReceiver();
        net.execute(() -> {
            try {
                PackageInstaller installer = activity.getPackageManager().getPackageInstaller();
                PackageInstaller.SessionParams params = new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
                params.setSize(apk.length());
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    params.setInstallReason(PackageManager.INSTALL_REASON_USER);
                }
                int id = installer.createSession(params);
                try (PackageInstaller.Session session = installer.openSession(id)) {
                    try (InputStream in = new FileInputStream(apk); OutputStream out = session.openWrite(appId + ".apk", 0, apk.length())) {
                        byte[] buf = new byte[65536];
                        for (int n; (n = in.read(buf)) > 0; ) {
                            out.write(buf, 0, n);
                        }
                        session.fsync(out);
                    }
                    Intent status = new Intent(INSTALL_ACTION).setPackage(activity.getPackageName());
                    // The package installer fills the status extras, so this pending intent must
                    // stay mutable.
                    int flags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 31 ? PendingIntent.FLAG_MUTABLE : 0);
                    session.commit(PendingIntent.getBroadcast(activity, id, status, flags).getIntentSender()); // mobsf-ignore: android_pending_intent_not_immutable
                }
            } catch (Exception e) {
                ALogger.w(TAG, "app install " + appId, e);
                main.post(() -> toast("Install failed: " + e.getMessage()));
            }
        });
    }

    void resumePendingInstalls() {
        // A confirmation dispatched while backgrounded was silently blocked (Android
        // background activity launch rules); dispatch the stored one now that we are back.
        // One already dispatched in the foreground is showing: dispatching again would
        // stack a duplicate prompt for the same session.
        if (pendingConfirmation != null && !pendingConfirmationDispatched && isSystemInstallerIntent(pendingConfirmation)) {
            ALogger.i(TAG, "resumePendingInstalls dispatching stored install confirmation");
            dispatchConfirmation(pendingConfirmation);
        }
        // The launcher asked to install an app while the "install unknown apps" permission was
        // missing: the user may have granted it while away. The bridge request is still open
        // (installApkFile did not answer), so either start the install now and answer with its
        // result, or—back without granting—answer "permission" instead of leaving Rust waiting.
        if (pendingApk != null) {
            boolean granted = canRequestInstalls();
            ALogger.i(TAG, "resumePendingInstalls pending=" + pendingApk + " granted=" + granted);
            if (granted) {
                startAppInstall();
            } else {
                pendingApk = null;
                pendingPkg = null;
                answerBridge(false, "permission");
            }
        }
        File[] apks = activity.getCacheDir().listFiles((dir, name) -> dir != null && name.endsWith(".apk"));
        if (apks == null) return;
        for (File apk : apks) {
            String appId = apk.getName().replace(".apk", "");
            if (prefs().getBoolean("awaiting-permission-" + appId, false)
                    && canRequestInstalls()) {
                prefs().edit().putBoolean("awaiting-permission-" + appId, false).apply();
                installApk(apk, appId);
            }
        }
    }

    // --- Install an app the launcher downloaded ---------------------------------------------

    private static final String APP_INSTALL_ACTION = "ai.storyteller.artcraftlauncher.APP_INSTALL_STATUS";
    private boolean appReceiverRegistered;
    /** The APK the Rust backend handed over, waiting for the permission or the system prompt. */
    private String pendingApk;
    private String pendingPkg;
    /** The bridge request to answer when the install ends; -1 once answered. */
    private long pendingBridgeId = -1;
    /**
     * The system installer's confirmation awaiting the user. Kept so returning to the
     * launcher can re-dispatch it: a confirmation started from the status broadcast while
     * the launcher is backgrounded is silently blocked by Android (background activity
     * launch rules), which would otherwise strand the pending install session.
     */
    private Intent pendingConfirmation;
    /**
     * Whether the stored confirmation was already started while the launcher was in the
     * foreground. A dispatch from the background may have been silently BAL-blocked, so only
     * an undispatched confirmation is re-dispatched on resume—re-dispatching one that is
     * already showing stacks a duplicate prompt for the same session (the prompt "reappears"
     * after the first copy is confirmed).
     */
    private boolean pendingConfirmationDispatched;

    /**
     * Whether this app may request installs. The check only exists on API 26+; before that,
     * installing from unknown sources needs no per-app permission (and calling it there would
     * fail to link, killing the bridge poll thread with an Error the catch block cannot catch).
     */
    private boolean canRequestInstalls() {
        return Build.VERSION.SDK_INT < Build.VERSION_CODES.O
                || activity.getPackageManager().canRequestPackageInstalls();
    }

    /**
     * Installs a downloaded APK and answers the bridge request {@code bridgeId} when the system
     * installer reports its final status. Without the "install unknown apps" permission the
     * Settings page opens and the answer waits: {@link #resumePendingInstalls} starts the install
     * once the user grants it (and answers with its real result), or answers "permission" if
     * they come back without granting it.
     */
    void installApkFile(String packageName, String apkPath, long bridgeId) {
        pendingApk = apkPath;
        pendingPkg = packageName;
        pendingBridgeId = bridgeId;
        ALogger.i(TAG, "installApkFile pkg=" + packageName + " apk=" + apkPath + " bridgeId=" + bridgeId + " canRequest=" + canRequestInstalls());
        if (!canRequestInstalls()) {
            ALogger.i(TAG, "installApkFile: unknown-apps permission missing, opening Settings");
            toast("Allow ArtCraft Launcher to install apps, then come back to finish.");
            activity.startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                    Uri.parse("package:" + activity.getPackageName())));
            return;
        }
        startAppInstall();
    }

    /** Starts the PackageInstaller session for the pending APK, if there is one. */
    private void startAppInstall() {
        final String apkPath = pendingApk;
        final String packageName = pendingPkg;
        pendingApk = null;
        pendingPkg = null;
        if (apkPath == null || !new File(apkPath).isFile()) {
            answerBridge(false, "the downloaded file is gone");
            return;
        }
        ALogger.i(TAG, "install session starting pkg=" + packageName + " apk=" + apkPath);
        // Registered here, synchronously (startAppInstall's callers are on the main thread),
        // before the session is committed below. Posting the registration from the worker
        // thread raced the installer's first status broadcast; a broadcast that arrives
        // before its receiver exists is lost for good—no prompt, and the waiting bridge
        // request only ends on its timeout.
        registerAppReceiver();
        net.execute(() -> {
            try {
                File apk = new File(apkPath);
                PackageInstaller installer = activity.getPackageManager().getPackageInstaller();
                PackageInstaller.SessionParams params = new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
                params.setAppPackageName(packageName);
                params.setSize(apk.length());
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    params.setInstallReason(PackageManager.INSTALL_REASON_USER);
                }
                int id = installer.createSession(params);
                try (PackageInstaller.Session session = installer.openSession(id)) {
                    try (InputStream in = new FileInputStream(apk); OutputStream out = session.openWrite("app.apk", 0, apk.length())) {
                        byte[] buf = new byte[65536];
                        for (int n; (n = in.read(buf)) > 0; ) {
                            out.write(buf, 0, n);
                        }
                        session.fsync(out);
                    }
                    Intent status = new Intent(APP_INSTALL_ACTION).setPackage(activity.getPackageName());
                    // The package installer fills the status extras, so this pending intent must
                    // stay mutable.
                    int flags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 31 ? PendingIntent.FLAG_MUTABLE : 0);
                    session.commit(PendingIntent.getBroadcast(activity, id, status, flags).getIntentSender()); // mobsf-ignore: android_pending_intent_not_immutable
                    ALogger.i(TAG, "install session committed pkg=" + packageName + " session=" + id);
                }
            } catch (Exception e) {
                ALogger.w(TAG, "app install " + packageName, e);
                main.post(() -> answerBridge(false, "failed: " + e.getMessage()));
            }
        });
    }

    /**
     * True only for an explicit intent addressed to a known system package-installer
     * component. The install-status receivers are NOT_EXPORTED and their status
     * PendingIntents are package-targeted at this app, so the confirmation intent in
     * EXTRA_INTENT can only have been supplied by the PackageInstaller session owner;
     * this allowlist keeps it that way even if a future change loosens the receiver.
     */
    private static boolean isSystemInstallerIntent(Intent intent) {
        ComponentName component = intent.getComponent();
        if (component == null) {
            return false;
        }
        String pkg = component.getPackageName();
        return "com.android.packageinstaller".equals(pkg)
                || "com.google.android.packageinstaller".equals(pkg)
                || "com.miui.packageinstaller".equals(pkg)
                || "com.samsung.android.packageinstaller".equals(pkg)
                || "com.hihonor.packageinstaller".equals(pkg)
                || "com.huawei.packageinstaller".equals(pkg)
                || pkg.endsWith(".packageinstaller")
                || pkg.endsWith(".packageviewer");
    }

    /** Rebuilds the validated confirmation as a fresh explicit intent instead of forwarding the received one. */
    private static boolean startInstallerConfirmation(Context context, Intent confirm) {
        Intent safe = new Intent();
        safe.setComponent(confirm.getComponent());
        safe.setAction(confirm.getAction());
        if (confirm.getExtras() != null) {
            safe.putExtras(confirm.getExtras());
        }
        safe.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        try {
            context.startActivity(safe);
            return true;
        } catch (Exception e) {
            // ActivityNotFound for a guessed component, SecurityException from the
            // installer: the confirmation stays stored for the next foreground dispatch.
            ALogger.w(TAG, "install confirmation start failed component=" + safe.getComponent(), e);
            return false;
        }
    }

    /**
     * Starts the stored confirmation, remembering a foreground dispatch so resume does not
     * stack a second prompt for the same session on top of the one already showing. A
     * background dispatch may have been silently BAL-blocked, so it stays undispatched and
     * is retried on the next resume.
     */
    private void dispatchConfirmation(Intent confirm) {
        boolean foreground = activity.hasWindowFocus();
        if (startInstallerConfirmation(activity, confirm) && foreground) {
            pendingConfirmationDispatched = true;
        }
    }

    /**
     * The installer's confirmation intent for a STATUS_PENDING_USER_ACTION broadcast:
     * EXTRA_INTENT when the installer supplies it, otherwise one rebuilt for the system
     * installer's CONFIRM_INSTALL activity from the status extras' session id (some OEM
     * installers send the status without EXTRA_INTENT). The status extras are logged so a
     * rejection can be diagnosed from the app log.
     */
    private static Intent resolveConfirmationIntent(Context context, Intent statusIntent) {
        Bundle extras = statusIntent.getExtras();
        ALogger.i(TAG, "pending user action extras=" + (extras == null ? "null" : extras.keySet().toString())
                + " session=" + statusIntent.getIntExtra(PackageInstaller.EXTRA_SESSION_ID, -1));
        Intent confirm = null;
        if (extras != null) {
            // The key is present on the installers that omit a usable EXTRA_INTENT through
            // the legacy getter (it returns null for this extra on current Android), so ask
            // the Bundle itself, typed, before falling back to the deprecated getter.
            try {
                Object raw = extras.get(Intent.EXTRA_INTENT);
                ALogger.i(TAG, "pending user action EXTRA_INTENT raw="
                        + (raw == null ? "null" : raw.getClass().getName()));
                if (raw instanceof Intent) {
                    confirm = (Intent) raw;
                }
            } catch (Exception e) {
                ALogger.w(TAG, "pending user action extras read failed", e);
            }
            if (confirm == null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                try {
                    confirm = extras.getParcelable(Intent.EXTRA_INTENT, Intent.class);
                } catch (Exception e) {
                    ALogger.w(TAG, "pending user action typed read failed", e);
                }
            }
        }
        if (confirm == null) {
            confirm = statusIntent.getParcelableExtra(Intent.EXTRA_INTENT);
        }
        if (confirm != null) {
            ALogger.i(TAG, "confirmation intent action=" + confirm.getAction()
                    + " data=" + confirm.getData() + " component=" + confirm.getComponent());
            if (confirm.getComponent() == null) {
                // Some installers (MIUI) send an implicit confirmation intent. Resolve it
                // and make it explicit, so the allowlist check in the caller applies to the
                // component that will actually run.
                try {
                    android.content.pm.ResolveInfo info =
                            context.getPackageManager().resolveActivity(confirm, 0);
                    if (info != null) {
                        ComponentName component = new ComponentName(
                                info.activityInfo.packageName, info.activityInfo.name);
                        if (isSystemInstallerIntent(new Intent().setComponent(component))) {
                            confirm.setComponent(component);
                            ALogger.i(TAG, "confirmation implicit resolved component=" + component);
                        }
                    }
                } catch (Exception e) {
                    ALogger.w(TAG, "confirmation resolve failed", e);
                }
            }
            return confirm;
        }
        int sessionId = statusIntent.getIntExtra(PackageInstaller.EXTRA_SESSION_ID, -1);
        if (sessionId < 0) {
            return null;
        }
        try {
            Intent probe = new Intent("android.content.pm.action.CONFIRM_INSTALL");
            for (android.content.pm.ResolveInfo info :
                    context.getPackageManager().queryIntentActivities(probe, 0)) {
                ComponentName component =
                        new ComponentName(info.activityInfo.packageName, info.activityInfo.name);
                if (isSystemInstallerIntent(new Intent().setComponent(component))) {
                    Intent fallback = new Intent("android.content.pm.action.CONFIRM_INSTALL");
                    fallback.setComponent(component);
                    fallback.putExtra(PackageInstaller.EXTRA_SESSION_ID, sessionId);
                    fallback.putExtra("android.content.pm.extra.INSTALLER_PACKAGE_NAME",
                            context.getPackageName());
                    ALogger.i(TAG, "confirmation fallback component=" + component);
                    return fallback;
                }
            }
        } catch (Exception e) {
            ALogger.w(TAG, "confirmation fallback failed", e);
        }
        return null;
    }

    private void registerAppReceiver() {
        if (appReceiverRegistered) {
            return;
        }
        appReceiverRegistered = true;
        ContextCompat.registerReceiver(activity.getApplicationContext(), new BroadcastReceiver() {
            @Override
            public void onReceive(Context context, Intent intent) {
                int status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
                String statusMessage = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE);
                ALogger.i(TAG, "install status received status=" + status + " msg=" + statusMessage);
                if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
                    Intent confirm = resolveConfirmationIntent(context, intent);
                    // Only ever re-dispatch the system installer's own confirmation intent:
                    // explicit, for a package-installer component, never an implicit intent
                    // another app could have supplied through the broadcast.
                    if (confirm != null && isSystemInstallerIntent(confirm)) {
                        ALogger.i(TAG, "install confirmation component=" + confirm.getComponent());
                        pendingConfirmation = confirm;
                        pendingConfirmationDispatched = false;
                        dispatchConfirmation(confirm);
                    } else {
                        ALogger.w(TAG, "install confirmation intent rejected: "
                                + (confirm == null ? "null" : "component=" + confirm.getComponent()
                                        + " action=" + confirm.getAction()));
                    }
                } else if (status == PackageInstaller.STATUS_SUCCESS) {
                    pendingConfirmation = null;
                    pendingConfirmationDispatched = false;
                    answerBridge(true, null);
                } else if (status == PackageInstaller.STATUS_FAILURE_ABORTED) {
                    pendingConfirmation = null;
                    pendingConfirmationDispatched = false;
                    answerBridge(false, "aborted");
                } else {
                    pendingConfirmation = null;
                    pendingConfirmationDispatched = false;
                    String msg = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE);
                    if (isSignatureMismatch(status, msg)) {
                        answerBridge(false, "signature_mismatch");
                    } else {
                        answerBridge(false, "failed: " + (msg == null ? "the installer refused it" : msg));
                    }
                }
            }
        }, new IntentFilter(APP_INSTALL_ACTION), ContextCompat.RECEIVER_NOT_EXPORTED);
    }

    private static boolean isSignatureMismatch(int status, String msg) {
        if (msg != null) {
            String lower = msg.toLowerCase(java.util.Locale.US);
            if (lower.contains("downgrade") || lower.contains("no_matching_abis")) {
                return false;
            }
            if (lower.contains("signatures do not match")
                    || lower.contains("update_incompatible")
                    || lower.contains("inconsistent_certificates")) {
                return true;
            }
        }
        return status == PackageInstaller.STATUS_FAILURE_CONFLICT;
    }

    /** Answers the waiting bridge request, once. */
    private void answerBridge(boolean success, String error) {
        long id = pendingBridgeId;
        pendingBridgeId = -1;
        if (id == -1) {
            return;
        }
        try {
            JSONObject a = new JSONObject().put("id", id).put("success", success);
            if (error != null) {
                a.put("error", error);
            }
            ArtCraftLauncherActivity.writeAnswer(new File(activity.getFilesDir(), "bridge"), a);
        } catch (Exception e) {
            ALogger.e(TAG, "install answer", e);
        }
    }

    // ---- Finding the launcher release -------------------------------------------------------

    private String currentName() {
        try {
            String n = activity.getPackageManager().getPackageInfo(activity.getPackageName(), 0).versionName;
            return n == null ? "" : n.replace("-android", "");
        } catch (Exception e) {
            return "";
        }
    }

    static int[] parse(Pattern p, String s) {
        Matcher m = p.matcher(s == null ? "" : s);
        if (!m.find()) {
            return null;
        }
        int[] v = new int[4];
        for (int i = 0; i < 4; i++) {
            String g = m.group(i + 1);
            v[i] = g == null ? 0 : Integer.parseInt(g);
        }
        return v;
    }

    static int compare(int[] a, int[] b) {
        for (int i = 0; i < 4; i++) {
            if (a[i] != b[i]) {
                return Integer.compare(a[i], b[i]);
            }
        }
        return 0;
    }

    /** The newest launcher release newer than this build, with an APK; null when there is none. */
    private Release newestLauncher() throws IOException, org.json.JSONException {
        int[] current = parse(NAME_VERSION, currentName());
        if (current == null) {
            throw new IOException("unknown installed version");
        }
        JSONArray releases = new JSONArray(new String(get(LAUNCHER_API), StandardCharsets.UTF_8));
        Release best = null;
        for (int i = 0; i < releases.length(); i++) {
            JSONObject rel = releases.getJSONObject(i);
            if (rel.optBoolean("draft")) {
                continue;
            }
            String tag = rel.optString("tag_name");
            int[] v = parse(LAUNCHER_TAG_VERSION, tag);
            if (v == null || compare(v, current) <= 0 || (best != null && compare(v, best.version) <= 0)) {
                continue;
            }
            JSONArray assets = rel.optJSONArray("assets");
            for (int j = 0; assets != null && j < assets.length(); j++) {
                JSONObject a = assets.getJSONObject(j);
                String apkName = a.optString("name");
                if (apkName.equalsIgnoreCase("Artcraft-launcher.apk") || apkName.toLowerCase().contains("launcher")) {
                    Release r = new Release();
                    r.tag = tag;
                    r.title = rel.optString("name", tag);
                    r.notes = rel.optString("body", "");
                    r.apkUrl = a.getString("browser_download_url");
                    r.apkSize = a.optLong("size", -1);
                    r.version = v;
                    Matcher m = Pattern.compile("(?i)([a-f0-9]{64})\\s+" + Pattern.quote(apkName)).matcher(r.notes);
                    if (m.find()) {
                        r.expectedSha256 = m.group(1);
                    }
                    best = r;
                    break;
                }
            }
        }
        return best;
    }

    private HttpURLConnection open(String url) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(15000);
        c.setReadTimeout(30000);
        c.setRequestProperty("User-Agent", "ArtCraft-Launcher/" + currentName());
        c.setRequestProperty("Accept", url.startsWith("https://api.github.com/") ? "application/vnd.github+json" : "application/octet-stream");
        c.setInstanceFollowRedirects(true);
        int code = c.getResponseCode();
        if (code != 200) {
            c.disconnect();
            throw new IOException("GitHub answered " + code);
        }
        return c;
    }

    private byte[] get(String url) throws IOException {
        HttpURLConnection c = open(url);
        try (InputStream in = c.getInputStream()) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[16384];
            for (int n; (n = in.read(buf)) > 0; ) {
                out.write(buf, 0, n);
            }
            return out.toByteArray();
        } finally {
            c.disconnect();
        }
    }

    // ---- Asking -----------------------------------------------------------------------------

    private void offerLauncherUpdate(Release r) {
        String name = r.tag.replaceFirst("^v", "").replace("android-v", "");
        new AlertDialog.Builder(activity, AlertDialog.THEME_DEVICE_DEFAULT_DARK)
                .setTitle("ArtCraft Launcher " + name + " is available")
                .setMessage("You have " + currentName() + ".\n\n" + summary(r.notes) + "\n\nDownload and install it now? Save your work first: the launcher closes to update.")
                .setPositiveButton("Install", (d, w) -> { d.dismiss(); ALogger.i(TAG, "launcher update install accepted (button " + w + ")"); downloadLauncher(r); })
                .setNegativeButton("Later", null)
                .setNeutralButton("Skip This Version", (d, w) -> { d.dismiss(); ALogger.i(TAG, "launcher update skipped (button " + w + ")"); prefs().edit().putString("skipped", r.tag).apply(); })
                .show();
    }

    private SharedPreferences prefs() {
        return activity.getSharedPreferences("updates", Context.MODE_PRIVATE);
    }

    /** The release notes' "New in this build" section (or their start), for the dialog. */
    static String summary(String notes) {
        String s = notes.replace("\r", "");
        int at = s.indexOf("## New in this build");
        if (at >= 0) {
            s = s.substring(s.indexOf('\n', at) + 1);
            int end = s.indexOf("\n## ");
            if (end >= 0) {
                s = s.substring(0, end);
            }
        }
        s = s.replaceAll("\\*\\*|`", "").replaceAll("(?m)^- ", "• ").replaceAll("\\n[ \\t]*(?![•\\n])", " ").trim();
        return s.length() > 900 ? s.substring(0, 900) + "…" : s;
    }

    // ---- Downloading and installing launcher ------------------------------------------------

    private boolean[] cancelled = null;

    private void downloadLauncher(Release r) {
        ProgressBar bar = new ProgressBar(activity, null, android.R.attr.progressBarStyleHorizontal);
        bar.setMax(1000);
        bar.setPadding(48, 24, 48, 0);
        cancelled = new boolean[]{false};
        AlertDialog dialog = new AlertDialog.Builder(activity, AlertDialog.THEME_DEVICE_DEFAULT_DARK)
                .setTitle("Downloading ArtCraft Launcher " + r.tag.replaceFirst("^v", "").replace("android-v", ""))
                .setView(bar)
                .setCancelable(false)
                .setNegativeButton("Cancel", (d, w) -> { d.dismiss(); ALogger.i(TAG, "launcher update download cancelled (button " + w + ")"); cancelled[0] = true; })
                .show();
        busy = true;
        // Keep downloading (and the bridge polling behind it) alive in the background.
        DownloadService.start(activity);
        net.execute(() -> {
            File apk = new File(activity.getCacheDir(), "launcher-update.apk");
            String error = null;
            try {
                HttpURLConnection c = open(r.apkUrl);
                long total = r.apkSize > 0 ? r.apkSize : c.getContentLengthLong();
                long done = 0;
                MessageDigest md = MessageDigest.getInstance("SHA-256");
                try (InputStream in = c.getInputStream(); OutputStream out = new FileOutputStream(apk)) {
                    byte[] buf = new byte[65536];
                    for (int n; (n = in.read(buf)) > 0; ) {
                        if (cancelled[0]) {
                            throw new IOException("cancelled");
                        }
                        out.write(buf, 0, n);
                        md.update(buf, 0, n);
                        done += n;
                        if (total > 0) {
                            final int p = (int) (done * 1000 / total);
                            main.post(() -> bar.setProgress(p));
                        }
                    }
                } finally {
                    c.disconnect();
                }
                if (r.apkSize > 0 && done != r.apkSize) {
                    throw new IOException("the download was incomplete");
                }
                if (r.expectedSha256 != null && !r.expectedSha256.trim().isEmpty()) {
                    String actualSha256 = bytesToHex(md.digest());
                    if (!actualSha256.equalsIgnoreCase(r.expectedSha256.trim())) {
                        throw new SecurityException("SHA-256 mismatch for launcher update: expected " + r.expectedSha256 + ", got " + actualSha256);
                    }
                }
            } catch (Exception e) {
                ALogger.w(TAG, "launcher update download", e);
                error = e.getMessage();
                //noinspection ResultOfMethodCallIgnored
                apk.delete();
            }
            final String failed = error;
            main.post(() -> {
                busy = false;
                dialog.dismiss();
                if (cancelled[0]) {
                    DownloadService.stop(activity);
                    return;
                }
                if (failed != null) {
                    DownloadService.stop(activity);
                    toast("The update couldn't be downloaded: " + failed);
                    return;
                }
                installLauncherApk(apk);
                DownloadService.stop(activity);
            });
        });
    }

    private void installLauncherApk(File apk) {
        if (!canRequestInstalls()) {
            prefs().edit().putBoolean("awaiting-permission-launcher", true).apply();
            toast("Allow ArtCraft Launcher to install apps, then come back to finish the update.");
            activity.startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                    Uri.parse("package:" + activity.getPackageName())));
            return;
        }
        registerReceiver();
        net.execute(() -> {
            try {
                PackageInstaller installer = activity.getPackageManager().getPackageInstaller();
                PackageInstaller.SessionParams params = new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
                params.setAppPackageName(activity.getPackageName());
                params.setSize(apk.length());
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    params.setInstallReason(PackageManager.INSTALL_REASON_USER);
                }
                int id = installer.createSession(params);
                try (PackageInstaller.Session session = installer.openSession(id)) {
                    try (InputStream in = new FileInputStream(apk); OutputStream out = session.openWrite("launcher.apk", 0, apk.length())) {
                        byte[] buf = new byte[65536];
                        for (int n; (n = in.read(buf)) > 0; ) {
                            out.write(buf, 0, n);
                        }
                        session.fsync(out);
                    }
                    Intent status = new Intent(INSTALL_ACTION).setPackage(activity.getPackageName());
                    // The package installer fills the status extras, so this pending intent must
                    // stay mutable.
                    int flags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 31 ? PendingIntent.FLAG_MUTABLE : 0);
                    session.commit(PendingIntent.getBroadcast(activity, id, status, flags).getIntentSender()); // mobsf-ignore: android_pending_intent_not_immutable
                }
            } catch (Exception e) {
                ALogger.w(TAG, "launcher update install", e);
                main.post(() -> toast("The update couldn't be installed: " + e.getMessage()));
            }
        });
    }

    private void registerReceiver() {
        if (receiverRegistered) {
            return;
        }
        receiverRegistered = true;
        ContextCompat.registerReceiver(activity.getApplicationContext(), new BroadcastReceiver() {
            @Override
            public void onReceive(Context context, Intent intent) {
                int status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
                String statusMessage = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE);
                ALogger.i(TAG, "install status received status=" + status + " msg=" + statusMessage);
                if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
                    Intent confirm = resolveConfirmationIntent(context, intent);
                    // Only ever re-dispatch the system installer's own confirmation intent:
                    // explicit, for a package-installer component, never an implicit intent
                    // another app could have supplied through the broadcast.
                    if (confirm != null && isSystemInstallerIntent(confirm)) {
                        ALogger.i(TAG, "install confirmation component=" + confirm.getComponent());
                        pendingConfirmation = confirm;
                        pendingConfirmationDispatched = false;
                        dispatchConfirmation(confirm);
                    } else {
                        ALogger.w(TAG, "install confirmation intent rejected: "
                                + (confirm == null ? "null" : "component=" + confirm.getComponent()
                                        + " action=" + confirm.getAction()));
                    }
                } else if (status != PackageInstaller.STATUS_SUCCESS) {
                    pendingConfirmation = null;
                    pendingConfirmationDispatched = false;
                    String msg = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE);
                    ALogger.w(TAG, "install: " + status + " " + msg);
                    if (status != PackageInstaller.STATUS_FAILURE_ABORTED) {
                        Toast.makeText(context, status == PackageInstaller.STATUS_FAILURE_CONFLICT || status == PackageInstaller.STATUS_FAILURE_INCOMPATIBLE
                                ? "The update is signed with a different key: uninstall and install by hand."
                                : "Install failed" + (msg == null ? "." : ": " + msg), Toast.LENGTH_LONG).show();
                    }
                } else {
                    pendingConfirmation = null;
                    pendingConfirmationDispatched = false;
                }
            }
        }, new IntentFilter(INSTALL_ACTION), ContextCompat.RECEIVER_NOT_EXPORTED);
    }

    private void toast(String text) {
        Toast.makeText(activity, text, Toast.LENGTH_LONG).show();
    }

    private static String bytesToHex(byte[] bytes) {
        StringBuilder sb = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) {
            sb.append(String.format("%02x", b));
        }
        return sb.toString();
    }
}

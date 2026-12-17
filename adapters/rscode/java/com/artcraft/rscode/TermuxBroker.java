package com.artcraft.rscode;

import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.os.Environment;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Comparator;
import java.util.HashSet;
import java.util.Set;

/**
 * Forwards RSCode's tool and terminal requests to Termux.
 *
 * <p>Coiman cannot execute Termux's binaries: they belong to another app. The Rust shell therefore
 * bundles a small shim that writes a request into {@code getCacheDir()/coiman-termux/<token>} and
 * then waits for the result files. This thread turns each request into an official Termux
 * {@code RUN_COMMAND} intent:</p>
 *
 * <pre>
 *   com.termux/com.termux.app.RunCommandService
 *   action  com.termux.RUN_COMMAND
 *   extras  RUN_COMMAND_PATH, ARGUMENTS, WORKDIR, BACKGROUND, RESULT_DIRECTORY
 * </pre>
 *
 * <p>The command itself is a generated {@code run.sh} in shared storage. Termux reads it with
 * {@code bash <script>} (shared storage is mounted noexec, so the script is never executed
 * directly), runs the tool or the interactive {@code script}-wrapped shell, and writes its own
 * result files beside the shim's {@code exit}/{@code out}/{@code err} markers.</p>
 *
 * <p>Everything the two apps exchange lives in {@code /sdcard/Documents/RSCodeTermux}. Termux
 * cannot read an app's own {@code Android/data/<pkg>} directory, so shared storage is the only
 * location both can use. The broker publishes a one-line {@code status} file there; the shim reads
 * it before it starts waiting, which turns a missing Termux install or a missing permission into a
 * readable message in Coiman's terminal instead of a silent timeout.</p>
 *
 * ARTCRAFT_RSCODE_TERMUX_BROKER_V1
 */
final class TermuxBroker {

    /**
     * Stderr logger used instead of the platform logger: diagnostics still reach
     * logcat for on-device debugging, but no platform logger calls (which would
     * expose diagnostic strings in release builds) are shipped.
     */
    static final class ALogger {
        private static int emit(char level, String tag, String msg, Throwable tr) {
            System.err.format("%c/%s: %s%n", level, tag == null ? "" : tag, msg);
            if (tr != null) {
                tr.printStackTrace(System.err);
            }
            return 0;
        }
        static int i(String tag, String msg) { return emit('I', tag, msg, null); }
        static int w(String tag, String msg) { return emit('W', tag, msg, null); }
        static int w(String tag, String msg, Throwable tr) { return emit('W', tag, msg, tr); }
        static int e(String tag, String msg, Throwable tr) { return emit('E', tag, msg, tr); }
    }
    private static final String TAG = "RSCodeTermux";

    private static final String TERMUX_PACKAGE = "com.termux";
    private static final String TERMUX_SERVICE = "com.termux.app.RunCommandService";
    private static final String ACTION_RUN_COMMAND = "com.termux.RUN_COMMAND";
    private static final String TERMUX_BASH = "/data/data/com.termux/files/usr/bin/bash";
    private static final String RUN_COMMAND_PERMISSION = "com.termux.permission.RUN_COMMAND";

    /** The settings the "always ignore" choice is remembered in. */
    static final String PREFS = "coiman_termux";
    private static final String PREF_NEVER_ASK = "never_ask_to_install";
    /** Set once Termux has actually run a probe command for RSCode (allow-external-apps works). */
    private static final String PREF_ALLOW_EXTERNAL_OK = "allow_external_ok";
    /** The one-line Termux setup the checklist asks the user to run (see {@link TermuxSetup}). */
    private static final String TERMUX_SETUP_COMMAND = TermuxSetup.SETUP_COMMAND;
    /** The extension drops this file to open the setup checklist: "show" or "if-needed". */
    private static final String SETUP_TRIGGER_FILE = "rscode-termux-setup";
    /** How long Termux has to create the probe marker file after the intent is sent. */
    private static final long PROBE_WAIT_MS = 6000L;

    private static final String EXTRA_COMMAND_PATH = "com.termux.RUN_COMMAND_PATH";
    private static final String EXTRA_ARGUMENTS = "com.termux.RUN_COMMAND_ARGUMENTS";
    private static final String EXTRA_WORKDIR = "com.termux.RUN_COMMAND_WORKDIR";
    private static final String EXTRA_BACKGROUND = "com.termux.RUN_COMMAND_BACKGROUND";
    private static final String EXTRA_SESSION_ACTION = "com.termux.RUN_COMMAND_SESSION_ACTION";
    private static final String EXTRA_COMMAND_LABEL = "com.termux.RUN_COMMAND_COMMAND_LABEL";
    private static final String EXTRA_RESULT_DIRECTORY = "com.termux.RUN_COMMAND_RESULT_DIRECTORY";
    private static final String EXTRA_RESULT_SINGLE_FILE = "com.termux.RUN_COMMAND_RESULT_SINGLE_FILE";

    /** The request code used for Termux's runtime permission. */
    private static final int REQ_TERMUX_PERMISSION = 0x5047;

    private final Activity activity;
    private final File requestRoot;
    private final File publicRoot;
    private final Set<String> handled = new HashSet<>();
    private volatile String status = "error: RSCode's Termux bridge is starting.";
    private volatile long lastWriteProbeMs = 0L;
    private volatile boolean running = true;
    private volatile boolean started = false;
    private volatile boolean allowExternalOk = false;
    private volatile boolean allowExternalFailed = false;
    private volatile boolean checkingAllowExternal = false;
    private final TermuxSetup setup;
    private volatile boolean storageDialogShowing = false;
    private volatile boolean storageDialogShown = false;
    private final java.util.concurrent.atomic.AtomicBoolean runCommandAsked =
        new java.util.concurrent.atomic.AtomicBoolean(false);
    private Thread thread;

    /** A command handed to Termux whose run.sh has not written scratch/started yet. */
    private static final class Pending {
        final Intent intent;
        final File scratch;
        final String label;
        final long sentAt;
        boolean noticed;
        /** Re-sent once already. run.sh claims its request, so a late first copy cannot run twice. */
        boolean resent;

        Pending(Intent intent, File scratch, String label, long sentAt) {
            this.intent = intent;
            this.scratch = scratch;
            this.label = label;
            this.sentAt = sentAt;
        }
    }

    /** Termux takes well under a second to start a command when it is allowed to run. */
    private static final long NOT_STARTED_NOTICE_MS = 4_000L;
    /** The shim gives up after 45 s without a start marker; explain before it does. */
    private static final long NOT_STARTED_GIVE_UP_MS = 40_000L;
    private final java.util.List<Pending> pending = new java.util.ArrayList<>();

    TermuxBroker(Activity activity) {
        this.activity = activity;
        this.setup = new TermuxSetup(activity, this);
        // The Rust side publishes its requests in getFilesDir()/coiman-termux (android-activity
        // exposes the app's files directory, not its cache directory), so both sides must name
        // the same folder here.
        this.requestRoot = new File(activity.getFilesDir(), "coiman-termux");
        this.publicRoot = new File(Environment.getExternalStorageDirectory(), "Documents/RSCodeTermux");
        this.allowExternalOk = activity.getSharedPreferences(PREFS, Activity.MODE_PRIVATE)
            .getBoolean(PREF_ALLOW_EXTERNAL_OK, false);
        refreshStatus();
    }

    void start() {
        if (thread != null) return;
        // The shared folders must exist before the first request; the Rust side publishes them too,
        // but the broker is the first thing that runs on some cold starts.
        requestRoot.mkdirs();
        publicRoot.mkdirs();
        sweep();
        writeStatus();
        requestPermission();
        started = true;
        thread = new Thread(this::run, "coiman-termux-broker");
        thread.setDaemon(true);
        thread.start();
    }

    /**
     * Called from the Activity's onResume. Returning from Termux after enabling external apps
     * triggers another allow-external-apps probe without user action.
     */
    void onActivityResumed() {
        if (!started) return;
        if (allowExternalFailed) {
            allowExternalFailed = false;
            setup.resetAutoPrompt();
        }
        if (!hasAllFilesAccess()) {
            storageDialogShown = false;
            setup.resetAutoPrompt();
        }
        refreshStatus();
        setup.onResume();
        resendNotStarted();
    }

    /**
     * Back in front (often after the user opened Termux): hand Termux again every command it
     * never started. A command it did start is not repeated: run.sh writes scratch/started first.
     */
    private void resendNotStarted() {
        java.util.List<Pending> again = new java.util.ArrayList<>();
        synchronized (pending) {
            for (Pending entry : pending) {
                if (entry.noticed && !entry.resent && !new File(entry.scratch, "started").exists()) {
                    entry.resent = true;
                    again.add(entry);
                }
            }
        }
        if (again.isEmpty()) return;
        new Thread(() -> {
            for (Pending entry : again) {
                if (new File(entry.scratch, "started").exists()) continue;
                if (sendServiceIntent(entry.intent, 5_000L)) {
                    ALogger.i(TAG, "Sent to Termux again: " + entry.label);
                }
            }
        }, "coiman-termux-resend").start();
    }

    /** Notices commands Termux never started (called from the broker loop). */
    private void checkNotStarted() {
        long now = System.currentTimeMillis();
        boolean notice = false;
        synchronized (pending) {
            java.util.Iterator<Pending> it = pending.iterator();
            while (it.hasNext()) {
                Pending entry = it.next();
                if (new File(entry.scratch, "started").exists() || !entry.scratch.isDirectory()) {
                    it.remove();
                    continue;
                }
                long age = now - entry.sentAt;
                if (age >= NOT_STARTED_GIVE_UP_MS) {
                    it.remove();
                    writeBrokerError(entry.scratch.getPath(), "", "Termux did not start the command. "
                        + "Android did not let RSCode start Termux while it was closed: open Termux once "
                        + "(on Xiaomi, Redmi and POCO phones also allow Autostart for Termux), then try again.");
                } else if (age >= NOT_STARTED_NOTICE_MS && !entry.noticed) {
                    entry.noticed = true;
                    notice = true;
                }
            }
        }
        if (notice) {
            ALogger.w(TAG, "Termux has not started a command it was sent; asking the user to open Termux");
            setup.showTermuxNotStarted();
        }
    }

    /** Whether the allow-external-apps probe has succeeded (persisted). */
    boolean isAllowExternalOk() {
        return allowExternalOk;
    }

    /** Whether an allow-external-apps probe is running right now. */
    boolean isCheckingExternalApps() {
        return checkingAllowExternal;
    }

    /** Starts an allow-external-apps probe (no-op while one runs, or when it already passed). */
    void probeExternalApps(boolean force) {
        maybeProbeExternalApps(force);
    }

    boolean isNeverAsk() {
        return activity.getSharedPreferences(PREFS, Activity.MODE_PRIVATE)
            .getBoolean(PREF_NEVER_ASK, false);
    }

    void setNeverAsk() {
        activity.getSharedPreferences(PREFS, Activity.MODE_PRIVATE).edit()
            .putBoolean(PREF_NEVER_ASK, true).apply();
        ALogger.i(TAG, "not asking about Termux again");
    }

    /** All files access is required to read Termux's scratch files in shared storage. */
    boolean hasAllFilesAccess() {
        if (android.os.Build.VERSION.SDK_INT >= 30) {
            return Environment.isExternalStorageManager();
        }
        return activity.checkSelfPermission(android.Manifest.permission.WRITE_EXTERNAL_STORAGE)
            == PackageManager.PERMISSION_GRANTED;
    }

    /**
     * Asks for Termux's RUN_COMMAND permission.
     *
     * <p>Termux declares it as a runtime ("dangerous") permission, so it is not granted by the
     * install: the app has to ask for it once. Without it the RUN_COMMAND service refuses every
     * command.</p>
     */
    private void requestPermission() {
        if (android.os.Build.VERSION.SDK_INT < 30
                && activity.checkSelfPermission(android.Manifest.permission.WRITE_EXTERNAL_STORAGE)
                    != PackageManager.PERMISSION_GRANTED) {
            activity.runOnUiThread(() -> {
                try {
                    activity.requestPermissions(new String[]{
                        android.Manifest.permission.WRITE_EXTERNAL_STORAGE,
                        android.Manifest.permission.READ_EXTERNAL_STORAGE}, REQ_TERMUX_PERMISSION + 1);
                } catch (Throwable error) {
                    ALogger.w(TAG, "Could not ask for storage permission", error);
                }
            });
        }
        requestRunCommandPermission();
    }

    /** Asked once per launch, and only while Termux is the chosen environment. */
    private void requestRunCommandPermission() {
        if (runCommandAsked.get() || !termuxChosen()
                || activity.checkSelfPermission(RUN_COMMAND_PERMISSION) == PackageManager.PERMISSION_GRANTED
                || !runCommandAsked.compareAndSet(false, true)) {
            return;
        }
        activity.runOnUiThread(() -> {
            try {
                setup.noteRunCommandAsked();
                activity.requestPermissions(new String[]{RUN_COMMAND_PERMISSION}, REQ_TERMUX_PERMISSION);
            } catch (Throwable error) {
                ALogger.w(TAG, "Could not ask for Termux's RUN_COMMAND permission", error);
            }
        });
    }

    /**
     * Removes what a previous app process left behind. A request is only meaningful to the shim
     * that wrote it: that shim is a child of this app, so after a restart every request directory
     * is stale and must not reach Termux. Scratch trees older than a day are stale too.
     */
    private void sweep() {
        File[] requests = requestRoot.listFiles();
        if (requests != null) {
            for (File request : requests) deleteRecursively(request);
        }
        File scratchRoot = new File(publicRoot, "scratch");
        File[] scratch = scratchRoot.listFiles();
        long cutoff = System.currentTimeMillis() - 60L * 60 * 1000;
        if (scratch != null) {
            for (File entry : scratch) {
                if (entry.lastModified() < cutoff) deleteRecursively(entry);
            }
        }
    }

    void stop() {
        running = false;
        if (thread != null) {
            thread.interrupt();
            thread = null;
        }
        setup.release();
    }

    /** One-line state for the Rust side (read by the shim from the shared status file). */
    String status() {
        return status;
    }

    private void run() {
        long lastStatusCheck = 0;
        long lastTriggerCheck = 0;
        long lastPendingCheck = 0;
        while (running) {
            long now = System.currentTimeMillis();
            if (now - lastTriggerCheck > 400) {
                lastTriggerCheck = now;
                checkSetupTrigger();
            }
            if (now - lastStatusCheck > 2000) {
                refreshStatus();
                lastStatusCheck = now;
            }
            if (now - lastPendingCheck > 500) {
                lastPendingCheck = now;
                checkNotStarted();
            }
            try {
                File[] entries = requestRoot.listFiles();
                if (entries != null) {
                    Arrays.sort(entries, Comparator.comparingLong(File::lastModified));
                    for (File entry : entries) {
                        if (!running) break;
                        if (!entry.isDirectory() || entry.getName().startsWith(".")) continue;
                        synchronized (handled) {
                            if (handled.contains(entry.getName())) continue;
                            handled.add(entry.getName());
                        }
                        handle(entry);
                    }
                }
                Thread.sleep(80);
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                break;
            } catch (Throwable error) {
                ALogger.w(TAG, "Termux broker loop failed", error);
                try {
                    Thread.sleep(500);
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    break;
                }
            }
        }
    }

    /**
     * The built-in extension writes files/rscode-termux-setup ("show" or "if-needed") to open the
     * setup checklist. The file is consumed here.
     */
    private void checkSetupTrigger() {
        try {
            File trigger = new File(activity.getFilesDir(), SETUP_TRIGGER_FILE);
            if (!trigger.isFile()) return;
            String mode = read(trigger).toLowerCase(java.util.Locale.US);
            //noinspection ResultOfMethodCallIgnored
            trigger.delete();
            if ("if-needed".equals(mode)) {
                setup.showIfNeeded();
            } else {
                setup.show();
            }
        } catch (Throwable error) {
            ALogger.w(TAG, "Could not read the Termux setup trigger", error);
        }
    }

    private void handle(File request) {
        String scriptContent = "";
        boolean tooLarge = false;
        try {
            File scriptFile = new File(request, "run.sh");
            if (scriptFile.exists()) {
                scriptContent = readScript(scriptFile);
            }
            if (scriptContent.isEmpty()) {
                String scriptTarget = read(new File(request, "script"));
                if (!scriptTarget.isEmpty()) {
                    File targetFile = new File(scriptTarget);
                    scriptContent = targetFile.exists() ? readScript(targetFile) : scriptTarget;
                }
            }
        } catch (IOException tooBig) {
            tooLarge = true;
        }
        String workdir = read(new File(request, "workdir"));
        String label = read(new File(request, "label"));
        String result = read(new File(request, "result"));
        String scratchPath = read(new File(request, "scratch"));
        deleteRecursively(request);
        if (tooLarge) {
            // The shim waits for its scratch error file; a half-read script must never run.
            ALogger.w(TAG, "Ignoring a request with an oversized script: " + request.getName());
            if (!scratchPath.isEmpty()) {
                try (FileOutputStream out = new FileOutputStream(new File(scratchPath, "error"))) {
                    out.write("The command is too long to hand to Termux.".getBytes(StandardCharsets.UTF_8));
                } catch (IOException ignored) {
                }
            }
            return;
        }
        if (scriptContent.isEmpty()) {
            ALogger.w(TAG, "Ignoring a request without a script: " + request.getName());
            return;
        }

        Intent intent = new Intent(ACTION_RUN_COMMAND);
        intent.setClassName(TERMUX_PACKAGE, TERMUX_SERVICE);
        intent.putExtra(EXTRA_COMMAND_PATH, TERMUX_BASH);
        intent.putExtra(EXTRA_ARGUMENTS, new String[]{"-c", scriptContent});
        if (!workdir.isEmpty()) {
            intent.putExtra(EXTRA_WORKDIR, workdir);
        }
        intent.putExtra(EXTRA_BACKGROUND, true);
        // 0 = keep the current Termux session (the background task is not shown as a session).
        intent.putExtra(EXTRA_SESSION_ACTION, "0");
        intent.putExtra(EXTRA_COMMAND_LABEL, label.isEmpty() ? "RSCode" : label);
        // Do not pass EXTRA_RESULT_DIRECTORY: run.sh already streams stdout/stderr/exit directly
        // into scratch/{out,err,exit}, and Termux's asynchronous ResultSender collides with
        // scratch cleanup on FUSE shared storage ("FileUtils Error: Moving err temp file failed").
        Throwable lastError = null;
        for (int attempt = 0; attempt < 120; attempt++) {
            try {
                // RunCommandService is a foreground service (it calls startForeground() itself);
                // startForegroundService() is allowed even when Termux's UID is idle, while plain
                // startService() is refused with BackgroundServiceStartNotAllowedException.
                if (android.os.Build.VERSION.SDK_INT >= 26) {
                    activity.startForegroundService(intent);
                } else {
                    activity.startService(intent);
                }
                lastError = null;
                break;
            } catch (IllegalStateException blocked) {
                // Services cannot start while the app is in the background (the shell-environment
                // probe fires before the first frame): Android 12+ throws
                // Background/ForegroundServiceStartNotAllowedException, older versions a plain
                // IllegalStateException; all are IllegalStateException, and naming the API 31
                // classes would break verification on Android 9-11. Retry until the activity is
                // foreground; the shim waits up to 45s for the start marker.
                lastError = blocked;
                try {
                    Thread.sleep(250);
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    break;
                }
            } catch (Throwable error) {
                lastError = error;
                break;
            }
        }
        if (lastError == null) {
            ALogger.i(TAG, "Sent to Termux: " + (label.isEmpty() ? "command" : label));
            // A sent intent is not a started command: some systems drop it silently (Xiaomi's
            // Autostart refuses to wake a closed Termux). Watch for run.sh's start marker.
            if (!scratchPath.isEmpty()) {
                synchronized (pending) {
                    pending.add(new Pending(intent, new File(scratchPath),
                        label.isEmpty() ? "command" : label, System.currentTimeMillis()));
                }
            }
        } else {
            ALogger.e(TAG, "Could not start Termux's RUN_COMMAND service", lastError);
            writeBrokerError(scratchPath, result, lastError);
        }
    }

    private void writeBrokerError(String scratchPath, String resultPath, Throwable error) {
        writeBrokerError(scratchPath, resultPath, "Termux could not be started: " + error);
    }

    private void writeBrokerError(String scratchPath, String resultPath, String message) {
        File scratch = null;
        if (scratchPath != null && !scratchPath.isEmpty()) {
            scratch = new File(scratchPath);
        }
        if (scratch == null && resultPath != null && !resultPath.isEmpty()) {
            scratch = new File(resultPath).getParentFile();
        }
        if (scratch == null) return;
        try (FileOutputStream out = new FileOutputStream(new File(scratch, "error"))) {
            out.write(message.getBytes(StandardCharsets.UTF_8));
        } catch (IOException ignored) {
        }
    }

    void refreshStatus() {
        String next = computeStatus();
        if (!next.equals(status)) {
            status = next;
            ALogger.i(TAG, "Termux status: " + next);
            writeStatus();
            if (next.startsWith("error: Termux is not installed")) {
                if (termuxChosen()) setup.autoPrompt();
            } else if (next.startsWith("error: RSCode needs 'All files access'")) {
                // Containers need it too: projects live in shared storage. Termux users get the
                // same step inside the setup checklist.
                if (termuxChosen()) setup.autoPrompt(); else maybeShowStorageGuide();
            }
        }
        if (started) requestRunCommandPermission();
        if (started && "ready".equals(status) && termuxChosen()) {
            maybeProbeExternalApps(false);
        }
    }

    /**
     * Whether Termux is the Linux environment ("android.linuxEnvironment"; the android-environment
     * extension mirrors it into files/rscode-environment). Like the shim, anything but a container
     * or the built-in Android shell means Termux. With either of those chosen the Termux setup
     * prompts stay quiet: neither needs Termux at all.
     */
    boolean termuxChosen() {
        String env = read(new File(activity.getFilesDir(), "rscode-environment")).trim();
        return !env.startsWith("container") && !env.equals("android");
    }

    private String computeStatus() {
        PackageManager manager = activity.getPackageManager();
        boolean installed;
        try {
            manager.getPackageInfo(TERMUX_PACKAGE, 0);
            installed = true;
        } catch (PackageManager.NameNotFoundException missing) {
            installed = false;
        }
        if (!installed) {
            return "error: Termux is not installed. Install Termux from F-Droid (or GitHub), open it once, "
                + "then install the terminal helper with: pkg install util-linux";
        }
        if (activity.checkSelfPermission(RUN_COMMAND_PERMISSION) != PackageManager.PERMISSION_GRANTED) {
            return "error: RSCode does not have Termux's RUN_COMMAND permission yet. Grant it "
                + "when Android asks (the request appears the first time the app starts).";
        }
        if (!hasAllFilesAccess()) {
            return "error: RSCode needs 'All files access' to read and write Termux's terminal "
                + "files. Grant it in Android Settings > Apps > RSCode > All files access.";
        }
        if (!publicRoot.isDirectory() && !publicRoot.mkdirs()) {
            return "error: RSCode cannot create " + publicRoot.getAbsolutePath()
                + ". Grant 'All files access' in Android Settings > Apps > RSCode.";
        }
        long now = System.currentTimeMillis();
        if (lastWriteProbeMs == 0L || now - lastWriteProbeMs > 60_000L) {
            File probe = new File(publicRoot, ".write-test");
            try (FileOutputStream out = new FileOutputStream(probe)) {
                out.write(1);
                lastWriteProbeMs = now;
            } catch (IOException error) {
                return "error: RSCode cannot write to " + publicRoot.getAbsolutePath()
                    + ". Grant 'All files access' in Android Settings > Apps > RSCode.";
            } finally {
                //noinspection ResultOfMethodCallIgnored
                probe.delete();
            }
        }
        if (allowExternalFailed) {
            return "error: Termux blocks commands from RSCode (allow-external-apps is off). "
                + "Open Termux and run: " + TERMUX_SETUP_COMMAND;
        }
        return "ready";
    }

    /**
     * Termux refuses commands from other apps unless allow-external-apps=true is set in its
     * private termux.properties; that file cannot be read or written from RSCode's sandbox.
     * Send a tiny probe command and watch for a marker file it writes instead: a marker means
     * Termux accepted and ran the command, a timeout means external apps are still blocked.
     */
    private void maybeProbeExternalApps(boolean force) {
        if (!started || allowExternalOk || checkingAllowExternal) return;
        if (allowExternalFailed && !force) return;
        if (activity.checkSelfPermission(RUN_COMMAND_PERMISSION) != PackageManager.PERMISSION_GRANTED) return;
        boolean installed;
        try {
            activity.getPackageManager().getPackageInfo(TERMUX_PACKAGE, 0);
            installed = true;
        } catch (PackageManager.NameNotFoundException missing) {
            installed = false;
        }
        if (!installed) return;
        if (!publicRoot.isDirectory() && !publicRoot.mkdirs()) return;
        if (activity.getSharedPreferences(PREFS, Activity.MODE_PRIVATE)
                .getBoolean(PREF_ALLOW_EXTERNAL_OK, false)) {
            allowExternalOk = true;
            allowExternalFailed = false;
            return;
        }
        checkingAllowExternal = true;
        Thread probe = new Thread(() -> {
            boolean ok = false;
            File marker = new File(publicRoot,
                ".probe-" + android.os.Process.myPid() + "-" + System.nanoTime());
            try {
                String path = marker.getAbsolutePath().replace("'", "'\\''");
                Intent intent = new Intent(ACTION_RUN_COMMAND);
                intent.setClassName(TERMUX_PACKAGE, TERMUX_SERVICE);
                intent.putExtra(EXTRA_COMMAND_PATH, TERMUX_BASH);
                intent.putExtra(EXTRA_ARGUMENTS, new String[]{"-c", "echo ok > '" + path + "'"});
                intent.putExtra(EXTRA_BACKGROUND, true);
                intent.putExtra(EXTRA_SESSION_ACTION, "0");
                intent.putExtra(EXTRA_COMMAND_LABEL, "RSCode setup check");
                if (sendServiceIntent(intent, 4000L)) {
                    long deadline = System.currentTimeMillis() + PROBE_WAIT_MS;
                    while (running && System.currentTimeMillis() < deadline) {
                        if (marker.isFile()) {
                            ok = true;
                            break;
                        }
                        try {
                            Thread.sleep(100);
                        } catch (InterruptedException interrupted) {
                            Thread.currentThread().interrupt();
                            break;
                        }
                    }
                }
            } catch (Throwable error) {
                ALogger.w(TAG, "allow-external-apps check failed to run", error);
            } finally {
                //noinspection ResultOfMethodCallIgnored
                marker.delete();
            }
            checkingAllowExternal = false;
            if (ok) {
                boolean wasFailed = allowExternalFailed;
                allowExternalOk = true;
                allowExternalFailed = false;
                activity.getSharedPreferences(PREFS, Activity.MODE_PRIVATE).edit()
                    .putBoolean(PREF_ALLOW_EXTERNAL_OK, true).apply();
                ALogger.i(TAG, "Termux allow-external-apps check passed");
                refreshStatus();
                if (wasFailed) toast("Termux is ready for RSCode.");
            } else {
                allowExternalOk = false;
                allowExternalFailed = true;
                ALogger.i(TAG, "Termux allow-external-apps check failed");
                refreshStatus();
                setup.autoPrompt();
            }
            setup.onStateChanged();
        }, "coiman-termux-probe");
        probe.setDaemon(true);
        probe.start();
    }

    /**
     * Starts Termux's RunCommandService, retrying while Android refuses to start a foreground
     * service from a not-yet-foreground app. Returns false when no attempt could start it.
     */
    private boolean sendServiceIntent(Intent intent, long waitMs) {
        long deadline = System.currentTimeMillis() + waitMs;
        for (;;) {
            try {
                if (android.os.Build.VERSION.SDK_INT >= 26) {
                    activity.startForegroundService(intent);
                } else {
                    activity.startService(intent);
                }
                return true;
            } catch (IllegalStateException blocked) {
                // In the background (see handle()): retry until the activity is foreground.
                if (System.currentTimeMillis() >= deadline) return false;
                try {
                    Thread.sleep(250);
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    return false;
                }
            } catch (Throwable error) {
                ALogger.w(TAG, "Could not start Termux's RUN_COMMAND service", error);
                return false;
            }
        }
    }

    /**
     * Prompts for All files access, which Android grants only from the special Settings screen.
     * Termux writes terminal output into shared storage, and without this access the shim's
     * reads are denied by MediaProvider so the terminal never shows output.
     */
    private void maybeShowStorageGuide() {
        if (storageDialogShowing || storageDialogShown) return;
        storageDialogShown = true;
        storageDialogShowing = true;
        activity.runOnUiThread(() -> {
            try {
                new android.app.AlertDialog.Builder(activity)
                        .setTitle("Allow file access for terminal")
                        .setMessage("RSCode needs 'All files access' to exchange terminal input and output with Termux through shared storage.\n\n"
                                + "Tap Open Settings, enable All files access for RSCode, then return here; it will check again automatically.")
                        .setPositiveButton("Open Settings", (dialog, which) -> openAllFilesSettings())
                        .setNegativeButton("Later", null)
                        .setOnDismissListener(dialog -> storageDialogShowing = false)
                        .show();
            } catch (Throwable error) {
                storageDialogShowing = false;
                storageDialogShown = false;
                ALogger.w(TAG, "Could not show All files access guide", error);
            }
        });
    }

    void openAllFilesSettings() {
        if (android.os.Build.VERSION.SDK_INT >= 30) {
            try {
                Intent intent = new Intent(android.provider.Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION);
                intent.setData(android.net.Uri.parse("package:" + activity.getPackageName()));
                activity.startActivity(intent);
                return;
            } catch (Throwable error) {
                ALogger.w(TAG, "Could not open app All files access screen", error);
            }
            try {
                activity.startActivity(new Intent(android.provider.Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION));
                return;
            } catch (Throwable error) {
                ALogger.w(TAG, "Could not open All files access list", error);
            }
        }
        try {
            Intent intent = new Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS);
            intent.setData(android.net.Uri.parse("package:" + activity.getPackageName()));
            activity.startActivity(intent);
        } catch (Throwable error) {
            ALogger.w(TAG, "Could not open app settings", error);
        }
    }

    private void toast(String message) {
        activity.runOnUiThread(() -> {
            try {
                android.widget.Toast.makeText(activity, message, android.widget.Toast.LENGTH_LONG).show();
            } catch (Throwable ignored) {
            }
        });
    }

    private void writeStatus() {
        File file = new File(publicRoot, "status");
        try (FileOutputStream out = new FileOutputStream(file)) {
            out.write(status.getBytes(StandardCharsets.UTF_8));
        } catch (IOException ignored) {
            // If shared storage is not writable the status file cannot carry the explanation; the
            // shim's timeout message covers that case.
        }
    }

    /** Largest generated script handed to Termux. It travels inside the RUN_COMMAND Intent, and
     *  a Binder transaction is limited to about 1 MB. */
    private static final int MAX_SCRIPT_BYTES = 512 * 1024;

    /** Reads a whole script; a script cut short would run half a command. */
    private static String readScript(File file) throws IOException {
        if (file.length() > MAX_SCRIPT_BYTES) throw new IOException("script too large");
        byte[] data = java.nio.file.Files.readAllBytes(file.toPath());
        if (data.length > MAX_SCRIPT_BYTES) throw new IOException("script too large");
        return new String(data, StandardCharsets.UTF_8);
    }

    private static String read(File file) {
        if (!file.isFile()) return "";
        try (FileInputStream input = new FileInputStream(file)) {
            byte[] data = new byte[(int) Math.min(file.length(), 8192)];
            int read = input.read(data);
            return read <= 0 ? "" : new String(data, 0, read, StandardCharsets.UTF_8).trim();
        } catch (IOException error) {
            return "";
        }
    }

    private static void deleteRecursively(File file) {
        File[] children = file.listFiles();
        if (children != null) {
            for (File child : children) deleteRecursively(child);
        }
        //noinspection ResultOfMethodCallIgnored
        file.delete();
    }
}

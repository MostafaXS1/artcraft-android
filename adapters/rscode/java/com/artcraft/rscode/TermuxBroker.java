package com.artcraft.rscode;

import android.app.Activity;
import android.content.Intent;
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
 * <p>A sent intent is not a started command: some systems drop it silently (Xiaomi's Autostart
 * refuses to wake a closed Termux). The generated script claims its request with an atomic
 * {@code mkdir <scratch>/claim} before anything else; the broker watches for that claim, tells the
 * user to open Termux when it does not appear, and hands the command over again once RSCode is back
 * in front. The claim is what keeps a late first copy and the re-sent copy from both running.</p>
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

    /** The settings the "don't show again" choice is remembered in (shared with {@link TermuxSetup}). */
    static final String PREFS = "coiman_termux";
    private static final String PREF_NEVER_ASK = "never_ask_to_install";
    /** Set once Termux has actually run a probe command for RSCode (allow-external-apps works). */
    private static final String PREF_ALLOW_EXTERNAL_OK = "allow_external_ok";
    /** The one-line Termux setup the checklist asks the user to run (see {@link TermuxSetup}). */
    private static final String TERMUX_SETUP_COMMAND = TermuxSetup.SETUP_COMMAND;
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
    private final TermuxSetup setup;
    private volatile String status = "error: RSCode's Termux bridge is starting.";
    private volatile long lastWriteProbeMs = 0L;
    private volatile boolean running = true;
    private volatile boolean started = false;
    private volatile boolean permissionAsked = false;
    private volatile boolean storageAsked = false;
    private volatile boolean allowExternalOk = false;
    private volatile boolean allowExternalFailed = false;
    private final java.util.concurrent.atomic.AtomicBoolean checkingAllowExternal =
        new java.util.concurrent.atomic.AtomicBoolean(false);
    private volatile boolean storageDialogShowing = false;
    private volatile boolean storageDialogShown = false;
    private Thread thread;

    /** A command handed to Termux whose run.sh has not claimed its request yet. */
    private static final class Pending {
        final Intent intent;
        final File scratch;
        final String label;
        /** When the shim published the request (not when the intent finally went out). */
        final long startedAt;
        volatile boolean noticed;
        /** Re-sent once already. run.sh claims its request, so a late first copy cannot run twice. */
        volatile boolean resent;

        Pending(Intent intent, File scratch, String label, long startedAt) {
            this.intent = intent;
            this.scratch = scratch;
            this.label = label;
            this.startedAt = startedAt;
        }
    }

    /** Termux takes well under a second to start a command when it is allowed to run. */
    private static final long NOT_STARTED_NOTICE_MS = 4_000L;
    /** The shim gives up after 45 s without a start marker; explain before it does. */
    private static final long NOT_STARTED_GIVE_UP_MS = 40_000L;
    /** No re-send this long after the request began: too close to the give-up to be of use. */
    private static final long RESEND_LIMIT_MS = 35_000L;
    /** Guarded by itself; entries are removed by whoever notices the command began or ended. */
    private final java.util.List<Pending> pending = new java.util.ArrayList<>();

    private boolean prootMode() {
        return RSCodeBackend.isProotBackend(activity);
    }

    boolean termuxSelected() {
        return "termux".equals(RSCodeBackend.readBackend(activity));
    }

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
    }

    void start() {
        if (thread != null) return;
        // The shared folders must exist before the first request; the Rust side publishes them too,
        // but the broker is the first thing that runs on some cold starts.
        requestRoot.mkdirs();
        publicRoot.mkdirs();
        sweep();
        started = true;
        if (termuxSelected() && !prootMode()) {
            requestPermission();
            refreshStatus(true);
            writeStatus();
        } else if (prootMode()) {
            status = computeStatus();
            writeStatus();
        }
        thread = new Thread(this::run, "coiman-termux-broker");
        thread.setDaemon(true);
        thread.start();
    }

    /** Called when the in-workbench setup selects a backend. */
    void onBackendChanged() {
        if (prootMode()) {
            status = computeStatus();
            writeStatus();
            return;
        }
        if (termuxSelected()) {
            requestRoot.mkdirs();
            publicRoot.mkdirs();
            requestPermission();
            // No dialogs from here: this runs from the setup modal's own choice, whose checklist
            // already has every step a dialog would offer (the "in progress" mark that tells the
            // storage guide to stay away is posted to the UI thread and may not be set yet).
            refreshStatus(false);
            writeStatus();
        }
    }

    /**
     * Called from the Activity's onResume. Coming back from Termux or from a settings screen
     * re-checks every permission and the allow-external-apps probe, and hands Termux again the
     * commands it never started.
     */
    void onActivityResumed() {
        if (!started) return;
        if (allowExternalFailed) {
            // The user may just have enabled external apps in Termux: probe again.
            allowExternalFailed = false;
        }
        if (!hasAllFilesAccess()) storageDialogShown = false;
        setup.onResume();
        if (termuxSelected() && !prootMode()) {
            // File access on shared storage: keep it off the UI thread.
            Thread refresh = new Thread(() -> refreshStatus(true), "coiman-termux-resume");
            refresh.setDaemon(true);
            refresh.start();
        }
        resendNotStarted();
    }

    /**
     * Back in front (often after the user opened Termux): hand Termux again every command it
     * never started. A command it did start is not repeated: run.sh claims its request first.
     */
    private void resendNotStarted() {
        // Everything that touches shared storage happens on this thread, never on the caller's
        // (the UI thread), and never while holding the pending lock.
        Thread resend = new Thread(() -> {
            java.util.List<Pending> candidates;
            synchronized (pending) {
                candidates = new java.util.ArrayList<>(pending);
            }
            for (Pending entry : candidates) {
                if (!entry.noticed || entry.resent) continue;
                // Gone (the shim ended the request), claimed, or too late to matter: no re-send.
                if (!entry.scratch.isDirectory() || commandBegan(entry.scratch)
                        || new File(entry.scratch, "error").exists()
                        || System.currentTimeMillis() - entry.startedAt > RESEND_LIMIT_MS) {
                    continue;
                }
                entry.resent = true;
                if (sendServiceIntent(entry.intent, 5_000L) == null) {
                    ALogger.i(TAG, "Sent to Termux again: " + entry.label);
                }
            }
        }, "coiman-termux-resend");
        resend.setDaemon(true);
        resend.start();
    }

    /** Whether run.sh already claimed (or started) this request. */
    private static boolean commandBegan(File scratch) {
        return new File(scratch, "claim").exists() || new File(scratch, "started").exists();
    }

    private void dropPending(Pending entry) {
        synchronized (pending) {
            pending.remove(entry);
        }
    }

    /** Notices commands Termux never started (called from the broker loop). */
    private void checkNotStarted() {
        java.util.List<Pending> snapshot;
        synchronized (pending) {
            if (pending.isEmpty()) return;
            snapshot = new java.util.ArrayList<>(pending);
        }
        long now = System.currentTimeMillis();
        boolean notice = false;
        for (Pending entry : snapshot) {
            if (commandBegan(entry.scratch) || !entry.scratch.isDirectory()) {
                dropPending(entry);
                continue;
            }
            long age = now - entry.startedAt;
            if (age >= NOT_STARTED_GIVE_UP_MS) {
                dropPending(entry);
                // Give up by taking the claim ourselves: run.sh's own mkdir is the same atomic
                // step, so either we win and a late copy exits, or Termux won and the command
                // is running, in which case the shim must not be told it failed.
                if (new File(entry.scratch, "claim").mkdir()) {
                    writeBrokerError(entry.scratch.getPath(), "", "Termux did not start the command. "
                        + "Android may not have let RSCode start Termux while it was closed, or Termux "
                        + "has no storage access yet: open Termux once and run termux-setup-storage "
                        + "(on Xiaomi, Redmi and POCO phones also allow Autostart for Termux), then try again.");
                }
            } else if (age >= NOT_STARTED_NOTICE_MS && !entry.noticed) {
                entry.noticed = true;
                notice = true;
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
        return checkingAllowExternal.get();
    }

    /** Starts an allow-external-apps probe (no-op while one runs, or when it already passed). */
    void probeExternalApps(boolean force) {
        // Callers include the UI thread, and the checks before the probe touch shared storage.
        if (!started || allowExternalOk || checkingAllowExternal.get()) return;
        Thread starter = new Thread(() -> maybeProbeExternalApps(force), "coiman-termux-probe-start");
        starter.setDaemon(true);
        starter.start();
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
     * command. Before Android 11 the shared-storage access the exchange needs is a runtime
     * permission too, asked for at the same time.</p>
     */
    private synchronized void requestPermission() {
        // One requestPermissions call for everything missing: Android refuses a second request
        // while the first dialog is up, which would count as a denial of the second permission.
        java.util.List<String> wanted = new java.util.ArrayList<>();
        boolean askStorage = android.os.Build.VERSION.SDK_INT < 30 && !storageAsked
            && activity.checkSelfPermission(android.Manifest.permission.WRITE_EXTERNAL_STORAGE)
                != PackageManager.PERMISSION_GRANTED;
        if (askStorage) {
            wanted.add(android.Manifest.permission.WRITE_EXTERNAL_STORAGE);
            wanted.add(android.Manifest.permission.READ_EXTERNAL_STORAGE);
        }
        boolean askRunCommand = !permissionAsked
            && activity.checkSelfPermission(RUN_COMMAND_PERMISSION) != PackageManager.PERMISSION_GRANTED;
        if (askRunCommand) wanted.add(RUN_COMMAND_PERMISSION);
        if (wanted.isEmpty()) return;
        if (askStorage) storageAsked = true;
        if (askRunCommand) permissionAsked = true;
        String[] permissions = wanted.toArray(new String[0]);
        activity.runOnUiThread(() -> {
            try {
                if (askRunCommand) setup.noteRunCommandAsked();
                activity.requestPermissions(permissions, REQ_TERMUX_PERMISSION);
            } catch (Throwable error) {
                ALogger.w(TAG, "Could not ask for permissions", error);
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
                // "<token>.dead.<pid>" is a finished request's folder the shim renamed away (so
                // its claim cannot be taken again) and was killed before it could remove it.
                if (entry.getName().contains(".dead.") || entry.lastModified() < cutoff) {
                    deleteRecursively(entry);
                }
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
        long lastPendingCheck = 0;
        while (running) {
            try {
                long now = System.currentTimeMillis();
                if (now - lastPendingCheck > 500) {
                    lastPendingCheck = now;
                    checkNotStarted();
                }
                boolean proot = prootMode();
                boolean selected = termuxSelected();
                if (!proot && selected) {
                    requestPermission();
                    if (now - lastStatusCheck > 2000) {
                        refreshStatus(true);
                        lastStatusCheck = now;
                    }
                }
                File[] entries = requestRoot.listFiles();
                if (entries != null) {
                    pruneHandled(entries);
                    Arrays.sort(entries, Comparator.comparingLong(File::lastModified));
                    for (File entry : entries) {
                        if (!running) break;
                        if (!entry.isDirectory() || entry.getName().startsWith(".")) continue;
                        synchronized (handled) {
                            if (handled.contains(entry.getName())) continue;
                            handled.add(entry.getName());
                        }
                        if (proot || !selected) {
                            // Explicit Termux profile (or fallback before setup): verify/request on demand.
                            requestPermission();
                            refreshStatus(true);
                        }
                        handle(entry);
                    }
                }
                Thread.sleep(proot ? 120 : 80);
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
     * Forgets handled requests whose folder is gone: tokens are never reused, so only the folders
     * still listed can be seen again. Keeps the set from growing for the life of the process.
     */
    private void pruneHandled(File[] listed) {
        java.util.Set<String> present = new HashSet<>();
        for (File entry : listed) present.add(entry.getName());
        synchronized (handled) {
            handled.retainAll(present);
        }
    }

    private void handle(File request) {
        // The shim published this request just before the broker saw it, and sending can take up to
        // 30 s: time the request from its own folder (renamed into place, so its mtime is the
        // shim's), not from when the intent finally went out. Never later than now.
        long now = System.currentTimeMillis();
        long requestStart = request.lastModified();
        if (requestStart <= 0L || requestStart > now) requestStart = now;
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
            ALogger.w(TAG, "Ignoring a request whose script is unreadable or oversized: " + request.getName());
            if (!scratchPath.isEmpty()) {
                try (FileOutputStream out = new FileOutputStream(new File(scratchPath, "error"))) {
                    out.write("The command could not be read, or is too long to hand to Termux."
                            .getBytes(StandardCharsets.UTF_8));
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
        // The shim waits up to 45s for the start marker, so retrying for 30s is safe.
        Throwable lastError = sendServiceIntent(intent, 30_000L);
        if (lastError == null) {
            ALogger.i(TAG, "Sent to Termux: " + (label.isEmpty() ? "command" : label));
            // A sent intent is not a started command: some systems drop it silently (Xiaomi's
            // Autostart refuses to wake a closed Termux). Watch for run.sh's claim marker.
            if (!scratchPath.isEmpty()) {
                synchronized (pending) {
                    pending.add(new Pending(intent, new File(scratchPath),
                        label.isEmpty() ? "command" : label, requestStart));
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

    /** For callers without a reason to suppress the storage guide (setup, install result). */
    void refreshStatus() {
        refreshStatus(true);
    }

    private void refreshStatus(boolean allowPrompt) {
        String next = computeStatus();
        if (!next.equals(status)) {
            status = next;
            ALogger.i(TAG, "Termux status: " + next);
            writeStatus();
            if (allowPrompt && next.startsWith("error: RSCode needs 'All files access'")
                    && termuxSelected() && !prootMode() && !setup.isInProgress()) {
                // The checklist in the setup modal has this step; without it a plain guide.
                maybeShowStorageGuide();
            }
        }
        setup.onStateChanged();
        if (started && isUsable(status) && termuxSelected() && !prootMode()) {
            maybeProbeExternalApps(false);
        }
    }

    /**
     * "ready", or a warning that does not stop commands. Only an "error:" status makes the shim
     * refuse a command up front, so the allow-external-apps check, which cannot tell a blocked
     * setting from a Termux that simply was not open yet, must stay a warning.
     */
    private static boolean isUsable(String value) {
        return "ready".equals(value) || value.startsWith("warning:");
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
            return "error: Termux is not installed. Choose Termux in RSCode: Linux Backend Setup "
                + "(Command Palette) to install it, or install it from F-Droid and open it once. "
                + "The terminal also needs: pkg install util-linux";
        }
        if (activity.checkSelfPermission(RUN_COMMAND_PERMISSION) != PackageManager.PERMISSION_GRANTED) {
            return "error: RSCode does not have Termux's RUN_COMMAND permission yet. Grant it "
                + "when Android asks, or in RSCode: Linux Backend Setup.";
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
        if (!isUsable(status) || now - lastWriteProbeMs > 60_000L) {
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
        if (allowExternalFailed && !allowExternalOk) {
            return "warning: Termux did not answer RSCode's check. It may not be open yet, "
                + "allow-external-apps may be off, or it may lack storage access; commands are still "
                + "sent. To set it up, open Termux and run: " + TERMUX_SETUP_COMMAND;
        }
        return "ready";
    }

    /**
     * Termux refuses commands from other apps unless allow-external-apps=true is set in its
     * private termux.properties; that file cannot be read or written from RSCode's sandbox.
     * Send a tiny probe command and watch for a marker file it writes instead: a marker means
     * Termux accepted and ran the command. A timeout only means Termux did not answer (not open
     * yet, external apps off, no storage access, intent dropped), so it is a warning, not proof.
     */
    private void maybeProbeExternalApps(boolean force) {
        if (!started || allowExternalOk || checkingAllowExternal.get()) return;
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
        // One probe at a time, decided atomically: callers come from several threads.
        if (!checkingAllowExternal.compareAndSet(false, true)) return;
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
                if (sendServiceIntent(intent, 4000L) == null) {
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
            // The flag stays set until the result is recorded, so the refreshes below cannot start
            // another probe.
            try {
                if (ok) {
                    boolean wasFailed = allowExternalFailed;
                    allowExternalOk = true;
                    allowExternalFailed = false;
                    activity.getSharedPreferences(PREFS, Activity.MODE_PRIVATE).edit()
                        .putBoolean(PREF_ALLOW_EXTERNAL_OK, true).apply();
                    ALogger.i(TAG, "Termux allow-external-apps check passed");
                    refreshStatus(false);
                    if (wasFailed) toast("Termux is ready for RSCode.");
                } else {
                    // A passed check is never undone by a later miss.
                    if (!allowExternalOk) allowExternalFailed = true;
                    ALogger.i(TAG, "Termux did not answer the allow-external-apps check");
                    refreshStatus(false);
                }
                setup.onStateChanged();
            } finally {
                checkingAllowExternal.set(false);
            }
        }, "coiman-termux-probe");
        probe.setDaemon(true);
        probe.start();
    }

    /**
     * Starts Termux's RunCommandService, retrying while Android refuses to start a foreground
     * service from a not-yet-foreground app. Returns null once a start was accepted, otherwise
     * the last error.
     */
    private Throwable sendServiceIntent(Intent intent, long waitMs) {
        long deadline = System.currentTimeMillis() + waitMs;
        for (;;) {
            try {
                // RunCommandService is a foreground service (it calls startForeground() itself);
                // startForegroundService() is allowed even when Termux's UID is idle, while plain
                // startService() is refused with BackgroundServiceStartNotAllowedException.
                android.content.ComponentName service;
                if (android.os.Build.VERSION.SDK_INT >= 26) {
                    service = activity.startForegroundService(intent);
                } else {
                    service = activity.startService(intent);
                }
                // null means no such service: Termux is not installed (or too old) and nothing
                // received the command, which is a failure, not a send.
                if (service == null) {
                    return new IOException("Termux's RUN_COMMAND service was not found.");
                }
                return null;
            } catch (IllegalStateException blocked) {
                // Services cannot start while the app is in the background (the shell-environment
                // probe fires before the first frame): Android 12+ throws
                // Background/ForegroundServiceStartNotAllowedException, older versions a plain
                // IllegalStateException; all are IllegalStateException, and naming the API 31
                // classes would break verification on Android 9-11. Retry until the activity is
                // foreground.
                if (System.currentTimeMillis() >= deadline) return blocked;
                try {
                    Thread.sleep(250);
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    return blocked;
                }
            } catch (Throwable error) {
                ALogger.w(TAG, "Could not start Termux's RUN_COMMAND service", error);
                return error;
            }
        }
    }

    /**
     * Prompts for All files access, which Android grants only from the special Settings screen.
     * Termux writes terminal output into shared storage, and without this access the shim's
     * reads are denied by MediaProvider so the terminal never shows output. Shown once per
     * missing grant, only for users who chose Termux and are not in the setup checklist.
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

package com.artcraft.updater;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * A one-time check for a newer builder release on GitHub.
 *
 * <p>Every APK the builder produces carries the builder's own version. On launch this asks
 * GitHub for the repository's latest release; if that version is newer than the one baked in,
 * the user is told and offered the download. The check is deliberately unobtrusive: it runs on
 * a background thread a few seconds after launch, needs the {@code INTERNET} permission, and
 * never blocks the app. Downloading or choosing "Later" for a version marks it as dealt
 * with, so it is not offered again. Choosing "Remind me in 3 days" instead snoozes that
 * version: the prompt stays away for three days and then returns on a later launch if
 * the version is still the latest.
 *
 * <p>It is installed as a shared class next to the app's Activity (the builder copies it into
 * every launcher's Java tree) so the generated launchers and the per-app adapters can all use
 * it without duplicating the code.
 */
public final class UpdateCheck {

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
        static int i(String tag, String msg) { return emit('I', tag, msg, null); }
    }
    private static final String TAG = "ArtCraftUpdate";

    /** The builder version baked into this APK. */
    private static final String BUILDER_VERSION = "0.7.45";

    /** GitHub's "latest release" endpoint for the builder's repository. */
    private static final String RELEASE_ENDPOINT = "https://api.github.com/repos/MostafaXS1/artcraft-android/releases/latest";

    /** The page a user downloads the newer APK from. */
    private static final String DOWNLOAD_PAGE = "https://github.com/MostafaXS1/artcraft-android/releases/latest";

    private static final String PREFS = "com.artcraft.updater";
    private static final String PREF_NOTIFIED_VERSION = "notified_version";
    private static final String PREF_SNOOZED_VERSION = "snoozed_version";
    private static final String PREF_SNOOZE_UNTIL_MS = "snooze_until_ms";

    /** How long "Remind me in 3 days" puts the prompt away for: three days, in milliseconds. */
    private static final long SNOOZE_MS = 3L * 24L * 60L * 60L * 1000L;

    /** How long after launch the check starts, so it never competes with the app's own startup. */
    private static final long DELAY_MS = 5000L;

    private static final ExecutorService WORKER = Executors.newSingleThreadExecutor();

    private UpdateCheck() {
    }

    /**
     * Start the check for {@code activity}. Safe to call from {@code onCreate}: everything
     * happens off the main thread and the result, if any, is posted back to it.
     */
    public static void start(final Activity activity) {
        if (activity == null) {
            return;
        }
        new Handler(Looper.getMainLooper()).postDelayed(new Runnable() {
            @Override
            public void run() {
                WORKER.execute(new Runnable() {
                    @Override
                    public void run() {
                        check(activity);
                    }
                });
            }
        }, DELAY_MS);
    }

    private static void check(Activity activity) {
        try {
            String latest = fetchLatestVersion();
            if (latest == null || latest.isEmpty()) {
                return;
            }
            if (!isNewer(latest, BUILDER_VERSION)) {
                return;
            }
            if (wasNotified(activity, latest)) {
                return;
            }
            if (isSnoozed(activity, latest)) {
                return;
            }
            activity.runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    showDialog(activity, latest);
                }
            });
        } catch (Throwable error) {
            // A failed check must never disturb the app: no network, a rate limit or a changed
            // API shape all land here.
            ALogger.i(TAG, "Update check skipped: " + error);
        }
    }

    /** The version of the latest GitHub release, or null when it cannot be read. */
    private static String fetchLatestVersion() throws Exception {
        HttpURLConnection connection = (HttpURLConnection) new URL(RELEASE_ENDPOINT).openConnection();
        try {
            connection.setRequestProperty("Accept", "application/vnd.github+json");
            connection.setRequestProperty("User-Agent", "ArtCraft-Android");
            connection.setConnectTimeout(8000);
            connection.setReadTimeout(8000);
            if (connection.getResponseCode() != 200) {
                return null;
            }
            StringBuilder body = new StringBuilder();
            try (InputStream in = connection.getInputStream();
                 BufferedReader reader = new BufferedReader(new InputStreamReader(in, "UTF-8"))) {
                String line;
                while ((line = reader.readLine()) != null) {
                    body.append(line);
                }
            }
            // Releases are tagged "v0.2.0"; the builder's own version has no "v".
            String tag = new JSONObject(body.toString()).optString("tag_name", "");
            return tag.replaceFirst("^v", "").trim();
        } finally {
            connection.disconnect();
        }
    }

    /** True when {@code candidate} is a strictly newer version than {@code current}. */
    private static boolean isNewer(String candidate, String current) {
        int[] left = parseVersion(candidate);
        int[] right = parseVersion(current);
        if (left == null || right == null) {
            return false;
        }
        for (int i = 0; i < 3; i++) {
            if (left[i] != right[i]) {
                return left[i] > right[i];
            }
        }
        return false;
    }

    /** The three numeric components of a version, or null when it is not one. */
    private static int[] parseVersion(String version) {
        String[] parts = version.trim().split("[.\\-+]");
        if (parts.length < 3) {
            return null;
        }
        int[] numbers = new int[3];
        for (int i = 0; i < 3; i++) {
            try {
                numbers[i] = Integer.parseInt(parts[i].trim());
            } catch (NumberFormatException error) {
                return null;
            }
        }
        return numbers;
    }

    private static boolean wasNotified(Activity activity, String version) {
        SharedPreferences prefs = activity.getSharedPreferences(PREFS, Activity.MODE_PRIVATE);
        return version.equals(prefs.getString(PREF_NOTIFIED_VERSION, ""));
    }

    private static void markNotified(Activity activity, String version) {
        SharedPreferences prefs = activity.getSharedPreferences(PREFS, Activity.MODE_PRIVATE);
        prefs.edit()
                .putString(PREF_NOTIFIED_VERSION, version)
                .remove(PREF_SNOOZED_VERSION)
                .remove(PREF_SNOOZE_UNTIL_MS)
                .apply();
    }

    /** True while {@code version} is inside the three days "Remind me in 3 days" asked for. */
    private static boolean isSnoozed(Activity activity, String version) {
        SharedPreferences prefs = activity.getSharedPreferences(PREFS, Activity.MODE_PRIVATE);
        if (!version.equals(prefs.getString(PREF_SNOOZED_VERSION, ""))) {
            return false;
        }
        return System.currentTimeMillis() < prefs.getLong(PREF_SNOOZE_UNTIL_MS, 0L);
    }

    /** Put {@code version} away until three days from now, without marking it as dealt with. */
    private static void snooze(Activity activity, String version) {
        SharedPreferences prefs = activity.getSharedPreferences(PREFS, Activity.MODE_PRIVATE);
        prefs.edit()
                .putString(PREF_SNOOZED_VERSION, version)
                .putLong(PREF_SNOOZE_UNTIL_MS, System.currentTimeMillis() + SNOOZE_MS)
                .apply();
    }

    private static void showDialog(Activity activity, String version) {
        try {
            new AlertDialog.Builder(activity)
                    .setTitle("ArtCraft update available")
                    .setMessage("Version " + version + " is available. Download it to update this app.")
                    .setPositiveButton("Download", new android.content.DialogInterface.OnClickListener() {
                        @Override
                        public void onClick(android.content.DialogInterface dialog, int which) {
                            markNotified(activity, version);
                            openDownloadPage(activity);
                        }
                    })
                    .setNeutralButton("Remind me in 3 days", new android.content.DialogInterface.OnClickListener() {
                        @Override
                        public void onClick(android.content.DialogInterface dialog, int which) {
                            snooze(activity, version);
                        }
                    })
                    .setNegativeButton("Later", new android.content.DialogInterface.OnClickListener() {
                        @Override
                        public void onClick(android.content.DialogInterface dialog, int which) {
                            markNotified(activity, version);
                        }
                    })
                    // Back / tap-outside counts as "Later": it was offered, so it is dealt with.
                    .setOnCancelListener(new android.content.DialogInterface.OnCancelListener() {
                        @Override
                        public void onCancel(android.content.DialogInterface dialog) {
                            markNotified(activity, version);
                        }
                    })
                    .show();
        } catch (Throwable error) {
            ALogger.i(TAG, "Could not show the update dialog: " + error);
        }
    }

    private static void openDownloadPage(Activity activity) {
        try {
            activity.startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(DOWNLOAD_PAGE)));
        } catch (Throwable error) {
            ALogger.i(TAG, "Could not open the release page: " + error);
        }
    }
}

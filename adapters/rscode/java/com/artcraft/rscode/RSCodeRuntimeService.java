package com.artcraft.rscode;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;

/**
 * Foreground service that keeps RSCode's UID in {@code PROCESS_STATE_FOREGROUND_SERVICE}
 * while the IDE session is active.
 *
 * <p>On Android 12+ ({@code targetSdk 35}), leaving an Activity to open a browser (for OAuth
 * login), switching to Termux, or locking the screen moves an app without a foreground service
 * into {@code APP_BACKGROUND}, where Android's NetPolicy/eBPF firewall drops outbound sockets and
 * DNS ({@code EPERM} / {@code no such host}) — even when a local OAuth callback arrives on
 * {@code 127.0.0.1} before returning to the app.</p>
 */
public final class RSCodeRuntimeService extends Service {
    private static final String CHANNEL_ID = "rscode_runtime";
    private static final int NOTIFICATION_ID = 0x52534301;

    static void ensureStarted(Context context) {
        if (context == null) return;
        Context app = context.getApplicationContext();
        try {
            Intent intent = new Intent(app, RSCodeRuntimeService.class);
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                app.startForegroundService(intent);
            } else {
                app.startService(intent);
            }
        } catch (Throwable error) {
            System.err.println("W/RSCodeRuntimeService: Could not start foreground service: " + error);
        }
    }

    static void stop(Context context) {
        if (context == null) return;
        Context app = context.getApplicationContext();
        try {
            app.stopService(new Intent(app, RSCodeRuntimeService.class));
        } catch (Throwable error) {
            System.err.println("W/RSCodeRuntimeService: Could not stop foreground service: " + error);
        }
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        ensureNotificationChannel();
        Notification notification = buildNotification();
        try {
            if (Build.VERSION.SDK_INT >= 34) {
                startForeground(
                    NOTIFICATION_ID,
                    notification,
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
                );
            } else {
                startForeground(NOTIFICATION_ID, notification);
            }
        } catch (Throwable error) {
            System.err.println("W/RSCodeRuntimeService: startForeground failed: " + error);
            stopSelf();
        }
        // The Termux installer reports to this (non-exported) service through a PendingIntent only
        // we hold, so a forged result cannot reach it. The foreground start above has already run
        // for this command, so the startForeground contract holds for it like for any other.
        if (intent != null && TermuxSetup.ACTION_INSTALL_RESULT.equals(intent.getAction())) {
            TermuxSetup.onInstallResult(intent);
        }
        return START_NOT_STICKY;
    }

    @Override
    public void onTaskRemoved(Intent rootIntent) {
        stopForegroundSafe();
        stopSelf();
        super.onTaskRemoved(rootIntent);
    }

    @Override
    public void onDestroy() {
        stopForegroundSafe();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    private void stopForegroundSafe() {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
                stopForeground(STOP_FOREGROUND_REMOVE);
            } else {
                stopForeground(true);
            }
        } catch (Throwable ignored) {
        }
    }

    private void ensureNotificationChannel() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return;
        NotificationManager manager = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (manager == null || manager.getNotificationChannel(CHANNEL_ID) != null) return;
        NotificationChannel channel = new NotificationChannel(
            CHANNEL_ID,
            "RSCode Background Runtime",
            NotificationManager.IMPORTANCE_LOW
        );
        channel.setDescription(
            "Keeps local IDE servers, terminal sessions, and browser sign-in connections active."
        );
        channel.setShowBadge(false);
        manager.createNotificationChannel(channel);
    }

    private Notification buildNotification() {
        Intent launchIntent = new Intent(this, RSCodeActivity.class);
        launchIntent.addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        int pendingFlags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            pendingFlags |= PendingIntent.FLAG_IMMUTABLE;
        }
        PendingIntent contentIntent = PendingIntent.getActivity(this, 0, launchIntent, pendingFlags);

        int smallIcon = getResources().getIdentifier("ic_launcher_foreground", "drawable", getPackageName());
        if (smallIcon == 0) smallIcon = getApplicationInfo().icon;
        if (smallIcon == 0) smallIcon = android.R.drawable.stat_notify_sync;

        Notification.Builder builder = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
            ? new Notification.Builder(this, CHANNEL_ID)
            : new Notification.Builder(this);

        return builder
            .setContentTitle("RSCode runtime active")
            .setContentText("Keeping workspace servers, terminal, and sign-in connections alive")
            .setSmallIcon(smallIcon)
            .setOngoing(true)
            .setContentIntent(contentIntent)
            .build();
    }
}

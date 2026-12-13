package com.artcraft.launcher;

import android.app.Notification;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;

import androidx.core.app.NotificationCompat;
import androidx.core.content.ContextCompat;

/**
 * Keeps app downloads running while the launcher is in the background.
 *
 * <p>The downloads themselves run on Rust threads, but the install hand-off and the progress
 * notifications go through bridge files the Activity polls on its main handler — and that
 * polling used to stop in {@code onPause}. As a foreground service (data-sync type) with a
 * partial wake lock, the process stays important enough that the download threads, the
 * bridge polling and the system-installer hand-off all keep going until the jobs finish.
 * The service is started/stopped from the bridge {@code download-service} file the Rust
 * backend writes when its first download starts and its last one ends.
 */
public final class DownloadService extends Service {
    private static volatile boolean running = false;

    private PowerManager.WakeLock wakeLock;

    public static boolean isRunning() {
        return running;
    }

    public static void start(Context context) {
        try {
            ContextCompat.startForegroundService(context, new Intent(context, DownloadService.class));
        } catch (Exception e) {
            System.err.format("W/ArtCraftLauncher: couldn't start the download service: %s%n", e);
            e.printStackTrace(System.err);
        }
    }

    public static void stop(Context context) {
        context.stopService(new Intent(context, DownloadService.class));
    }

    @Override
    public void onCreate() {
        super.onCreate();
        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        if (pm != null) {
            try {
                wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "ArtCraftLauncher:downloads");
                wakeLock.setReferenceCounted(false);
                // Bounded so a service that somehow outlives its downloads cannot pin the CPU.
                wakeLock.acquire(4L * 60 * 60 * 1000);
            } catch (Exception e) {
                // Never let the wake lock take the service down: startForeground below is
                // what Android is waiting on, and a crash here loops the process.
                System.err.format("W/ArtCraftLauncher: couldn't take the download wake lock: %s%n", e);
                wakeLock = null;
            }
        }
        Notification notification = new NotificationCompat.Builder(this, "downloads")
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle("Downloading apps")
                .setContentText("ArtCraft Launcher is downloading in the background")
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setContentIntent(PendingIntent.getActivity(
                        this,
                        0,
                        new Intent(this, ArtCraftLauncherActivity.class),
                        PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE))
                .build();
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            startForeground(1, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
        } else {
            startForeground(1, notification);
        }
        running = true;
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        running = false;
        if (wakeLock != null && wakeLock.isHeld()) {
            wakeLock.release();
        }
        wakeLock = null;
        stopForeground(STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}

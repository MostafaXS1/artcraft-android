package com.anything.launcher.migration

import android.Manifest
import android.app.Activity
import android.app.AlarmManager
import android.app.AlertDialog
import android.app.PendingIntent
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.Process
import android.os.SystemClock
import android.widget.Toast
import com.anything.launcher.MainActivity

/**
 * Conflict handling for the package rename from `com.artcraft.launcher` to
 * `com.anything.launcher`.
 *
 * Android treats a renamed package as a separate app, so the new launcher installs beside the old
 * one rather than replacing it. The transparent [LegacyConflictActivity] runs before MainActivity,
 * offers to migrate the old data and uninstall it, uninstall it without migrating, or ignore the
 * conflict, and forwards the launcher intent once resolved. Migrating copies data, opens the system
 * uninstaller, then kills and relaunches the process so the migrated data is loaded fresh.
 */
object LegacyPackageConflict {
    private const val DIALOG_PREFS = "com.anything.migration"
    private const val PREF_IGNORED_PACKAGE = "ignored_legacy_package"

    fun legacy(context: Context): String? = LegacyPackageNames.legacy(context.packageName)

    fun isPackageInstalled(context: Context, packageName: String): Boolean =
        try {
            context.packageManager.getPackageInfo(packageName, 0) != null
        } catch (_: Throwable) {
            false
        }

    fun isIgnored(context: Context, legacy: String): Boolean =
        try {
            prefs(context).getString(PREF_IGNORED_PACKAGE, "") == legacy
        } catch (_: Throwable) {
            false
        }

    fun markIgnored(context: Context, legacy: String) {
        try {
            prefs(context).edit().putString(PREF_IGNORED_PACKAGE, legacy).apply()
        } catch (_: Throwable) {
        }
    }

    private fun prefs(context: Context) =
        context.getSharedPreferences(DIALOG_PREFS, Context.MODE_PRIVATE)

    private fun canSilentlyUninstall(context: Context): Boolean =
        try {
            context.checkCallingOrSelfPermission(Manifest.permission.DELETE_PACKAGES) ==
                PackageManager.PERMISSION_GRANTED
        } catch (_: Throwable) {
            false
        }

    private fun trySilentUninstall(context: Context, legacy: String): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.LOLLIPOP) return false
        return try {
            val installer = context.packageManager.packageInstaller ?: return false
            var flags = PendingIntent.FLAG_UPDATE_CURRENT
            if (Build.VERSION.SDK_INT >= 31) {
                flags = flags or PendingIntent.FLAG_MUTABLE
            }
            val status = PendingIntent.getBroadcast(
                context,
                legacy.hashCode(),
                Intent("${context.packageName}.action.LEGACY_UNINSTALL_STATUS").setPackage(context.packageName),
                flags,
            )
            installer.uninstall(legacy, status.intentSender)
            true
        } catch (_: Throwable) {
            false
        }
    }

    /**
     * Ask the system to uninstall the old package. Returns true when a system uninstaller UI was
     * started (the caller should wait for onResume before restarting); false if it was already
     * gone, silently removed, or could not be requested.
     */
    fun openUninstaller(context: Context, legacy: String): Boolean {
        if (!isPackageInstalled(context, legacy)) return false
        if (canSilentlyUninstall(context) && trySilentUninstall(context, legacy)) return false
        val fromActivity = context is Activity
        try {
            val intent = Intent(Intent.ACTION_UNINSTALL_PACKAGE, Uri.parse("package:$legacy"))
            if (!fromActivity) intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            context.startActivity(intent)
            return true
        } catch (_: Throwable) {
        }
        try {
            val intent = Intent(Intent.ACTION_DELETE, Uri.parse("package:$legacy"))
            if (!fromActivity) intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            context.startActivity(intent)
            return true
        } catch (_: Throwable) {
            try {
                Toast.makeText(
                    context.applicationContext,
                    "Could not open the uninstaller for the old app.",
                    Toast.LENGTH_LONG,
                ).show()
            } catch (_: Throwable) {
            }
            return false
        }
    }

    /** Kill this process and relaunch [target] in a fresh process from an alarm. */
    fun restartFresh(context: Context, target: Intent) {
        try {
            val launch = Intent(target).addFlags(
                Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK,
            )
            var flags = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_CANCEL_CURRENT
            if (Build.VERSION.SDK_INT >= 23) {
                flags = flags or PendingIntent.FLAG_IMMUTABLE
            }
            val pending = PendingIntent.getActivity(context.applicationContext, 0x4c4547, launch, flags)
            val alarms = context.getSystemService(Context.ALARM_SERVICE) as? AlarmManager
            if (alarms == null) {
                context.startActivity(launch)
                return
            }
            val triggerAt = SystemClock.elapsedRealtime() + 300L
            if (Build.VERSION.SDK_INT >= 31 && alarms.canScheduleExactAlarms()) {
                alarms.setExact(AlarmManager.ELAPSED_REALTIME_WAKEUP, triggerAt, pending)
            } else {
                alarms.set(AlarmManager.ELAPSED_REALTIME_WAKEUP, triggerAt, pending)
            }
        } catch (_: Throwable) {
            try {
                context.startActivity(
                    Intent(target).setClass(context, MainActivity::class.java)
                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK),
                )
            } catch (_: Throwable) {
            }
            return
        }
        Handler(Looper.getMainLooper()).postDelayed({
            Process.killProcess(Process.myPid())
            System.exit(0)
        }, 50L)
    }
}

/** Transparent launcher entry point that shows the old-package dialog before MainActivity. */
class LegacyConflictActivity : Activity() {
    private companion object {
        const val WAIT_NONE = 0
        const val WAIT_LAUNCH = 1
        const val WAIT_RESTART = 2
    }

    private var dispatched = false
    private var waitingForUninstallAction = WAIT_NONE
    private var migrating = false
    private var progressDialog: AlertDialog? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        try {
            val legacy = LegacyPackageConflict.legacy(this)
            if (legacy != null &&
                LegacyPackageConflict.isPackageInstalled(this, legacy) &&
                !LegacyPackageConflict.isIgnored(this, legacy)
            ) {
                showConflictDialog(legacy)
            } else {
                launchMain()
            }
        } catch (_: Throwable) {
            launchMain()
        }
    }

    private fun forwardedIntent(): Intent =
        (Intent(intent ?: Intent())).setComponent(ComponentName(this, MainActivity::class.java))

    private fun launchMain() {
        if (dispatched) return
        dispatched = true
        try {
            startActivity(forwardedIntent())
        } catch (_: Throwable) {
        }
        finish()
        try {
            overridePendingTransition(0, 0)
        } catch (_: Throwable) {
        }
    }

    private fun showConflictDialog(legacy: String) {
        if (isFinishing || isDestroyed) return
        try {
            val current = packageName
            val appName = try {
                packageManager
                    .getApplicationLabel(packageManager.getApplicationInfo(current, 0))
                    .toString()
            } catch (_: Throwable) {
                current
            }
            val message =
                "The old $appName app ($legacy) is still installed.\n\n" +
                    "Android treats this new app ($current) as a separate app because its package " +
                    "name changed, so it cannot replace the old app automatically.\n\n" +
                    "You can migrate the old app's data and uninstall it, uninstall the old app, " +
                    "or ignore the conflict and keep both apps."
            AlertDialog.Builder(this)
                .setTitle("Old $appName app detected")
                .setMessage(message)
                .setCancelable(false)
                .setPositiveButton("Migrate data and uninstall") { _, _ ->
                    migrateAndUninstall(legacy)
                }
                .setNeutralButton("Uninstall old app") { _, _ ->
                    waitingForUninstallAction = WAIT_LAUNCH
                    val ui = LegacyPackageConflict.openUninstaller(this, legacy)
                    if (!ui) {
                        waitingForUninstallAction = WAIT_NONE
                        launchMain()
                    }
                }
                .setNegativeButton("Ignore") { _, _ ->
                    LegacyPackageConflict.markIgnored(this, legacy)
                    launchMain()
                }
                .show()
        } catch (_: Throwable) {
            launchMain()
        }
    }

    private fun migrateAndUninstall(legacy: String) {
        if (migrating) return
        migrating = true
        val appContext = applicationContext
        try {
            progressDialog = AlertDialog.Builder(this)
                .setTitle("Migrating data")
                .setMessage("Copying data from the old app\u2026")
                .setCancelable(false)
                .show()
        } catch (_: Throwable) {
        }
        Thread({
            try {
                LegacyLauncherDataMigration.migrate(appContext)
            } catch (_: Throwable) {
            }
            Handler(Looper.getMainLooper()).post {
                migrating = false
                try {
                    progressDialog?.dismiss()
                } catch (_: Throwable) {
                }
                progressDialog = null
                if (isFinishing || isDestroyed) return@post
                waitingForUninstallAction = WAIT_RESTART
                val ui = LegacyPackageConflict.openUninstaller(this, legacy)
                if (!ui) {
                    waitingForUninstallAction = WAIT_NONE
                    restartFresh()
                }
            }
        }, "legacy-launcher-migration").start()
    }

    override fun onResume() {
        super.onResume()
        if (waitingForUninstallAction == WAIT_NONE) return
        val action = waitingForUninstallAction
        waitingForUninstallAction = WAIT_NONE
        if (action == WAIT_LAUNCH) {
            launchMain()
            return
        }
        Handler(Looper.getMainLooper()).postDelayed({
            if (!isFinishing && !isDestroyed) {
                restartFresh()
            }
        }, 250L)
    }

    private fun restartFresh() {
        if (dispatched) return
        dispatched = true
        LegacyPackageConflict.restartFresh(applicationContext, forwardedIntent())
        try {
            finishAndRemoveTask()
        } catch (_: Throwable) {
        }
    }
}

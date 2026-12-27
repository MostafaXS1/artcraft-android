package com.anything.launcher.migration

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.widget.Toast

/**
 * Conflict handling for the package rename from `com.artcraft.launcher` to
 * `com.anything.launcher`.
 *
 * Android treats a renamed package as a separate app, so the new launcher installs beside the old
 * one rather than replacing it. If the old launcher is still present this offers to copy its data
 * and uninstall it, to uninstall it without copying, or to ignore the conflict. A privileged build
 * holding `DELETE_PACKAGES` can remove the old package directly.
 */
object LegacyPackageConflict {
    private const val DIALOG_PREFS = "com.anything.migration"
    private const val PREF_IGNORED_PACKAGE = "ignored_legacy_package"

    fun showIfNeeded(activity: Activity) {
        try {
            val legacy = LegacyPackageNames.legacy(activity.packageName) ?: return
            if (legacy == activity.packageName) return
            if (!isPackageInstalled(activity, legacy)) return
            if (isIgnored(activity, legacy)) return

            if (canSilentlyUninstall(activity)) {
                LegacyLauncherDataMigration.migrate(activity)
                if (trySilentUninstall(activity, legacy)) return
            }

            val decor = activity.window?.decorView
            if (decor != null) {
                decor.post { showDialog(activity, legacy) }
            } else {
                showDialog(activity, legacy)
            }
        } catch (_: Throwable) {
            // Conflict handling must never keep the launcher from starting.
        }
    }

    private fun isPackageInstalled(context: Context, packageName: String): Boolean =
        try {
            context.packageManager.getPackageInfo(packageName, 0) != null
        } catch (_: Throwable) {
            false
        }

    private fun isIgnored(context: Context, legacy: String): Boolean =
        try {
            prefs(context).getString(PREF_IGNORED_PACKAGE, "") == legacy
        } catch (_: Throwable) {
            false
        }

    private fun markIgnored(context: Context, legacy: String) {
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

    private fun showDialog(activity: Activity, legacy: String) {
        if (activity.isFinishing || activity.isDestroyed) return
        try {
            val current = activity.packageName
            val appName = try {
                activity.packageManager
                    .getApplicationLabel(activity.packageManager.getApplicationInfo(current, 0))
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
            AlertDialog.Builder(activity)
                .setTitle("Old $appName app detected")
                .setMessage(message)
                .setPositiveButton("Migrate data and uninstall") { _, _ ->
                    migrateAndUninstall(activity, legacy)
                }
                .setNeutralButton("Uninstall old app") { _, _ ->
                    requestUninstall(activity, legacy)
                }
                .setNegativeButton("Ignore") { _, _ ->
                    markIgnored(activity, legacy)
                }
                .setOnCancelListener {
                    markIgnored(activity, legacy)
                }
                .show()
        } catch (_: Throwable) {
        }
    }

    private fun migrateAndUninstall(activity: Activity, legacy: String) {
        val appContext = activity.applicationContext
        try {
            Toast.makeText(appContext, "Copying data from the old app\u2026", Toast.LENGTH_SHORT).show()
        } catch (_: Throwable) {
        }
        Thread({
            try {
                LegacyLauncherDataMigration.migrate(appContext)
            } catch (_: Throwable) {
            }
            Handler(Looper.getMainLooper()).post {
                try {
                    if (isPackageInstalled(appContext, legacy)) {
                        Toast.makeText(
                            appContext,
                            "Old app data copied. Confirm uninstalling the old app.",
                            Toast.LENGTH_LONG,
                        ).show()
                        requestUninstall(appContext, legacy)
                    }
                } catch (_: Throwable) {
                }
            }
        }, "legacy-launcher-migration").start()
    }

    private fun requestUninstall(context: Context, legacy: String) {
        if (!isPackageInstalled(context, legacy)) return
        try {
            if (canSilentlyUninstall(context) && trySilentUninstall(context, legacy)) return
        } catch (_: Throwable) {
        }
        try {
            context.startActivity(
                Intent(Intent.ACTION_UNINSTALL_PACKAGE, Uri.parse("package:$legacy"))
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            )
            return
        } catch (_: Throwable) {
        }
        try {
            context.startActivity(
                Intent(Intent.ACTION_DELETE, Uri.parse("package:$legacy"))
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            )
        } catch (_: Throwable) {
            try {
                Toast.makeText(
                    context,
                    "Could not open the uninstaller for the old app.",
                    Toast.LENGTH_LONG,
                ).show()
            } catch (_: Throwable) {
            }
        }
    }
}

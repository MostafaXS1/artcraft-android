package com.anything.launcher.receivers

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import com.anything.launcher.migration.LegacyInstalledPackages

class InstalledAppReceiver(
    private val packageManager: PackageManager,
) : BroadcastReceiver() {

    override fun onReceive(context: Context, intent: Intent) {
        val packageName =
            intent.data?.let { if (it.scheme == "package") it.schemeSpecificPart else null }
        if (packageName != null) {
            when (intent.action.orEmpty()) {
                Intent.ACTION_PACKAGE_ADDED,
                Intent.ACTION_PACKAGE_REMOVED,
                -> {
                    LegacyInstalledPackages.refreshAfterPackageChange(
                        packageManager = packageManager,
                        changedPackage = packageName,
                    )
                }
            }
        }
    }
}

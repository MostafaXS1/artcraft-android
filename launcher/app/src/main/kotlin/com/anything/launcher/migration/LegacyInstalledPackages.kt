package com.anything.launcher.migration

import android.content.pm.PackageManager
import com.anything.launcher.database.Database
import com.anything.launcher.model.InstalledItem
import com.anything.launcher.utility.common.extension.getPackageInfoCompat
import com.anything.launcher.utility.extension.toInstalledItem

/**
 * Makes the updated `com.anything.<app>` catalog entries recognisable as installed/updatable when
 * the device still has the old `com.artcraft.<app>` package.
 *
 * Android cannot install the renamed package as an in-place update because the package id changed.
 * The launcher therefore keeps the real legacy row plus an alias row under the new package id whose
 * version is deliberately [LEGACY_ALIAS_VERSION_CODE] so the new release is offered as an update
 * regardless of whether its versionCode is higher than the old APK's.
 *
 * Installing the new package creates a real `com.anything.<app>` row and drops the alias. The new
 * app's own LegacyConflictActivity then migrates the old app's data and asks to uninstall it.
 */
object LegacyInstalledPackages {
    const val LEGACY_ALIAS_VERSION_CODE = -1L

    fun withLegacyAliases(installed: List<InstalledItem>): List<InstalledItem> {
        if (installed.isEmpty()) return installed
        val actualPackages = installed.mapTo(mutableSetOf()) { it.packageName }
        val result = installed.toMutableList()
        for (item in installed) {
            if (!LegacyPackageNames.isLegacy(item.packageName)) continue
            val current = LegacyPackageNames.migrate(item.packageName)
            if (current == item.packageName || current in actualPackages) continue
            result += aliasFor(item, current)
        }
        return result
    }

    fun isLegacyAlias(item: InstalledItem?): Boolean =
        item != null &&
            item.versionCode == LEGACY_ALIAS_VERSION_CODE &&
            item.packageName.startsWith(LegacyPackageNames.CURRENT_PREFIX)

    private fun aliasFor(item: InstalledItem, currentPackage: String = LegacyPackageNames.migrate(item.packageName)): InstalledItem =
        item.copy(
            packageName = currentPackage,
            versionCode = LEGACY_ALIAS_VERSION_CODE,
        )

    /**
     * Refreshes the installed rows for a changed package and its legacy/current counterpart after
     * ACTION_PACKAGE_ADDED or ACTION_PACKAGE_REMOVED.
     */
    fun refreshAfterPackageChange(
        packageManager: PackageManager,
        changedPackage: String,
    ) {
        val current = LegacyPackageNames.migrate(changedPackage)
        val legacy = if (LegacyPackageNames.isLegacy(changedPackage)) {
            changedPackage
        } else {
            LegacyPackageNames.legacy(current)
        }
        if (legacy == null || legacy == current) {
            updateRow(packageManager, current)
            if (changedPackage != current) {
                updateRow(packageManager, changedPackage)
            }
            return
        }

        val currentInfo = packageManager.getPackageInfoCompat(current)
        val legacyInfo = packageManager.getPackageInfoCompat(legacy)
        when {
            currentInfo != null -> Database.InstalledAdapter.put(currentInfo.toInstalledItem())
            legacyInfo != null -> Database.InstalledAdapter.put(
                aliasFor(legacyInfo.toInstalledItem(), current),
            )
            else -> Database.InstalledAdapter.delete(current)
        }
        if (legacyInfo != null) {
            Database.InstalledAdapter.put(legacyInfo.toInstalledItem())
        } else {
            Database.InstalledAdapter.delete(legacy)
        }
    }

    private fun updateRow(packageManager: PackageManager, packageName: String) {
        val info = packageManager.getPackageInfoCompat(packageName)
        if (info != null) {
            Database.InstalledAdapter.put(info.toInstalledItem())
        } else {
            Database.InstalledAdapter.delete(packageName)
        }
    }
}

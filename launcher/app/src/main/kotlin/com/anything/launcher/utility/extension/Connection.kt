package com.anything.launcher.utility.extension

import com.anything.launcher.model.InstalledItem
import com.anything.launcher.model.Product
import com.anything.launcher.model.Release
import com.anything.launcher.model.Repository
import com.anything.launcher.model.findSuggested
import com.anything.launcher.service.Connection
import com.anything.launcher.service.DownloadService
import com.anything.launcher.utility.extension.android.Android

private fun List<Release>.pickReleaseForDevice(): Release? {
    if (isEmpty()) return null
    val deviceAbis = Android.platforms
    val compatible = filter {
        it.incompatibilities.isEmpty() &&
            (it.platforms.isEmpty() || it.platforms.any { abi -> abi in deviceAbis })
    }.ifEmpty { this }
    val primary = Android.primaryPlatform
    return compatible.firstOrNull { primary != null && primary in it.platforms }
        ?: compatible.minByOrNull { it.platforms.size }
        ?: compatible.firstOrNull()
}

/** Picks the release matching the device's detected ABI (prefers its primary 64-bit ABI). */
fun Product.selectReleaseForDevice(): Release? =
    selectedReleases.ifEmpty { releases }.pickReleaseForDevice()

/**
 * Picks the best release for an update/install, keeping the installed package's signature
 * and matching the device's detected ABI so split APKs download the correct asset.
 */
fun Product.selectUpdateReleaseForDevice(installedSignature: String?): Release? =
    selectedReleases
        .filter { installedSignature == null || it.signature == installedSignature }
        .pickReleaseForDevice()

fun Connection<DownloadService.Binder, DownloadService>.startUpdate(
    packageName: String,
    installedItem: InstalledItem?,
    products: List<Pair<Product, Repository>>,
) {
    if (binder == null || products.isEmpty()) return

    val (product, repository) = products.findSuggested(installedItem) ?: return
    val selectedRelease = product.selectUpdateReleaseForDevice(installedItem?.signature) ?: return

    requireNotNull(binder).enqueue(
        packageName = packageName,
        name = product.name,
        repository = repository,
        release = selectedRelease,
        isUpdate = installedItem != null,
    )
}

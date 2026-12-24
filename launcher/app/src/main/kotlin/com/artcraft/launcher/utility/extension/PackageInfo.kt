package com.artcraft.launcher.utility.extension

import android.content.pm.PackageInfo
import com.artcraft.launcher.model.InstalledItem
import com.artcraft.launcher.utility.common.extension.calculateHash
import com.artcraft.launcher.utility.common.extension.singleSignature
import com.artcraft.launcher.utility.common.extension.versionCodeCompat

fun PackageInfo.toInstalledItem(): InstalledItem {
    val signatureString = singleSignature?.calculateHash().orEmpty()
    return InstalledItem(
        packageName,
        versionName.orEmpty(),
        versionCodeCompat,
        signatureString,
    )
}

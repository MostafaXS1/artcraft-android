package com.anything.launcher.utility.extension

import android.content.pm.PackageInfo
import com.anything.launcher.model.InstalledItem
import com.anything.launcher.utility.common.extension.calculateHash
import com.anything.launcher.utility.common.extension.singleSignature
import com.anything.launcher.utility.common.extension.versionCodeCompat

fun PackageInfo.toInstalledItem(): InstalledItem {
    val signatureString = singleSignature?.calculateHash().orEmpty()
    return InstalledItem(
        packageName,
        versionName.orEmpty(),
        versionCodeCompat,
        signatureString,
    )
}

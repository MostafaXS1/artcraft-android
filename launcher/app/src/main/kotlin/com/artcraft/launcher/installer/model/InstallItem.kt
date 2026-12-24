package com.artcraft.launcher.installer.model

import com.artcraft.launcher.data.model.PackageName

class InstallItem(
    val packageName: PackageName,
    val installFileName: String,
    val unarchiveId: Int? = null,
)

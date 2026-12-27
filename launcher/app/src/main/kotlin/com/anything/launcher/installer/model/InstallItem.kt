package com.anything.launcher.installer.model

import com.anything.launcher.data.model.PackageName

class InstallItem(
    val packageName: PackageName,
    val installFileName: String,
    val unarchiveId: Int? = null,
)

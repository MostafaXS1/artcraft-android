package com.anything.launcher.installer.installers

import com.anything.launcher.data.model.PackageName
import com.anything.launcher.installer.model.InstallItem
import com.anything.launcher.installer.model.InstallState

interface Installer {

    suspend fun install(installItem: InstallItem): InstallState

    suspend fun uninstall(packageName: PackageName)
}

package com.artcraft.launcher.installer.installers

import com.artcraft.launcher.data.model.PackageName
import com.artcraft.launcher.installer.model.InstallItem
import com.artcraft.launcher.installer.model.InstallState

interface Installer {

    suspend fun install(installItem: InstallItem): InstallState

    suspend fun uninstall(packageName: PackageName)
}

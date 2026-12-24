package com.artcraft.launcher.installer

import android.content.Context
import android.util.Log
import com.artcraft.launcher.data.model.PackageName
import com.artcraft.launcher.database.Database
import com.artcraft.launcher.datastore.SettingsRepository
import com.artcraft.launcher.datastore.get
import com.artcraft.launcher.datastore.model.InstallerType
import com.artcraft.launcher.installer.installers.Installer
import com.artcraft.launcher.installer.installers.LegacyInstaller
import com.artcraft.launcher.installer.installers.root.RootInstaller
import com.artcraft.launcher.installer.installers.session.SessionInstaller
import com.artcraft.launcher.installer.installers.shizuku.ShizukuInstaller
import com.artcraft.launcher.installer.model.InstallItem
import com.artcraft.launcher.installer.model.InstallState
import com.artcraft.launcher.service.SyncService
import com.artcraft.launcher.utility.common.Constants
import com.artcraft.launcher.utility.common.cache.Cache
import com.artcraft.launcher.utility.common.extension.addAndCompute
import com.artcraft.launcher.utility.common.extension.filter
import com.artcraft.launcher.utility.common.extension.notificationManager
import com.artcraft.launcher.utility.common.extension.updateAsMutable
import com.artcraft.launcher.utility.notifications.createInstallNotification
import com.artcraft.launcher.utility.notifications.installNotification
import com.artcraft.launcher.utility.notifications.removeInstallNotification
import com.artcraft.launcher.utility.notifications.updatesAvailableNotification
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.channels.consumeEach
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

class InstallManager(
    private val context: Context,
    private val settingsRepository: SettingsRepository,
) {

    private val installItems = Channel<InstallItem>()
    private val uninstallItems = Channel<PackageName>()

    val state = MutableStateFlow<Map<PackageName, InstallState>>(emptyMap())

    private val skipSignature = settingsRepository.get { ignoreSignature }
    private val installerPreference = settingsRepository.get { installerType }
    private val deleteApkPreference = settingsRepository.get { deleteApkOnInstall }
    private val notificationManager by lazy { context.notificationManager }

    suspend operator fun invoke() = coroutineScope {
        installer()
        uninstaller()
    }

    fun close() {
        uninstallItems.close()
        installItems.close()
    }

    suspend infix fun install(installItem: InstallItem) {
        installItems.send(installItem)
    }

    suspend infix fun uninstall(packageName: PackageName) {
        uninstallItems.send(packageName)
    }

    infix fun remove(packageName: PackageName) {
        updateState { remove(packageName) }
    }

    infix fun setFailed(packageName: PackageName) {
        updateState { put(packageName, InstallState.Failed) }
    }

    private fun CoroutineScope.installer() = launch {
        val currentQueue = mutableSetOf<String>()
        installItems.filter { item ->
            currentQueue.addAndCompute(item.packageName.name) { isAdded ->
                if (isAdded) {
                    updateState { put(item.packageName, InstallState.Pending) }
                }
            }
        }.consumeEach { item ->
            if (state.value.containsKey(item.packageName)) {
                updateState { put(item.packageName, InstallState.Installing) }
                notificationManager?.installNotification(
                    packageName = item.packageName.name,
                    notification = context.createInstallNotification(
                        appName = item.packageName.name,
                        state = InstallState.Installing,
                    ),
                )
                val installer = currentInstaller()

                val result = try {
                    installer.install(item)
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    Log.e(
                        "InstallManager",
                        "Install failed for ${item.packageName.name}",
                        e,
                    )
                    InstallState.Failed
                }
                if (result == InstallState.Installed && installer !is LegacyInstaller) {
                    if (deleteApkPreference.first()) {
                        val apkFile = Cache.getReleaseFile(context, item.installFileName)
                        apkFile.delete()
                    }
                }
                if (result == InstallState.Installed && SyncService.autoUpdating) {
                    val updates = Database.ProductAdapter.getUpdates(skipSignature.first())
                    when {
                        updates.isEmpty() -> {
                            SyncService.autoUpdating = false
                            notificationManager?.cancel(Constants.NOTIFICATION_ID_UPDATES)
                        }
                        updates.map { it.packageName } != SyncService.autoUpdateStartedFor -> {
                            notificationManager?.notify(
                                Constants.NOTIFICATION_ID_UPDATES,
                                updatesAvailableNotification(context, updates),
                            )
                        }
                    }
                }
                notificationManager?.removeInstallNotification(item.packageName.name)
                updateState { put(item.packageName, result) }
                currentQueue.remove(item.packageName.name)
            }
        }
    }

    private fun CoroutineScope.uninstaller() = launch {
        uninstallItems.consumeEach {
            try {
                currentInstaller().uninstall(it)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.e(
                    "InstallManager",
                    "Uninstall failed for ${it.name}",
                    e,
                )
            }
        }
    }

    private suspend fun currentInstaller(): Installer =
        when (installerPreference.first()) {
            InstallerType.LEGACY -> LegacyInstaller(context, settingsRepository)
            InstallerType.SESSION -> SessionInstaller(context)
            InstallerType.SHIZUKU -> ShizukuInstaller(context)
            InstallerType.ROOT -> RootInstaller(context)
        }

    private inline fun updateState(block: MutableMap<PackageName, InstallState>.() -> Unit) {
        state.update { it.updateAsMutable(block) }
    }
}

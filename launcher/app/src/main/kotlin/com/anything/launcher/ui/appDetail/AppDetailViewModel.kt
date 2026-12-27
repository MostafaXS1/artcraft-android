package com.anything.launcher.ui.appDetail

import android.content.Context
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.anything.launcher.BuildConfig
import com.anything.launcher.data.PrivacyRepository
import com.anything.launcher.data.local.model.RBLog
import com.anything.launcher.data.model.toPackageName
import com.anything.launcher.database.Database
import com.anything.launcher.datastore.CustomButtonRepository
import com.anything.launcher.datastore.SettingsRepository
import com.anything.launcher.datastore.model.CustomButton
import com.anything.launcher.datastore.model.InstallerType
import com.anything.launcher.installer.InstallManager
import com.anything.launcher.installer.installers.isShizukuAlive
import com.anything.launcher.installer.installers.isShizukuGranted
import com.anything.launcher.installer.installers.isShizukuInstalled
import com.anything.launcher.installer.installers.isSuiAvailable
import com.anything.launcher.installer.installers.requestPermissionListener
import com.anything.launcher.installer.model.InstallItem
import com.anything.launcher.installer.model.InstallState
import com.anything.launcher.model.InstalledItem
import com.anything.launcher.model.Product
import com.anything.launcher.model.Repository
import com.anything.launcher.utility.common.extension.asStateFlow
import com.anything.launcher.utility.extension.combine
import dagger.hilt.android.lifecycle.HiltViewModel
import javax.inject.Inject
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.mapNotNull
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking

@HiltViewModel
class AppDetailViewModel @Inject constructor(
    private val installer: InstallManager,
    private val settingsRepository: SettingsRepository,
    customButtonRepository: CustomButtonRepository,
    privacyRepository: PrivacyRepository,
    savedStateHandle: SavedStateHandle,
) : ViewModel() {

    val packageName: String = requireNotNull(savedStateHandle[ARG_PACKAGE_NAME])

    private val repoAddress: StateFlow<String?> =
        savedStateHandle.getStateFlow(ARG_REPO_ADDRESS, null)

    val installerState: StateFlow<InstallState?> =
        installer.state.mapNotNull { stateMap ->
            stateMap[packageName.toPackageName()]
        }.asStateFlow(null)

    val customButtons: StateFlow<List<CustomButton>> = customButtonRepository.buttons
        .asStateFlow(emptyList())

    val state =
        combine(
            Database.ProductAdapter.getStream(packageName),
            Database.RepositoryAdapter.getAllStream(),
            Database.InstalledAdapter.getStream(packageName),
            privacyRepository.getRBLogs(packageName),
            privacyRepository.getLatestDownloadStats(packageName),
            repoAddress,
            settingsRepository.data,
        ) { products, repositories, installedItem, rblogs, downloads, suggestedAddress, settings ->
            val idAndRepos = repositories.associateBy { it.id }
            val filteredProducts = products.filter { product ->
                idAndRepos[product.repositoryId] != null
            }
            AppDetailUiState(
                products = filteredProducts,
                repos = repositories,
                rblogs = rblogs,
                downloads = downloads,
                installedItem = installedItem,
                isFavourite = packageName in settings.favouriteApps,
                allowIncompatibleVersions = settings.incompatibleVersions,
                isSelf = packageName == BuildConfig.APPLICATION_ID,
                addressIfUnavailable = suggestedAddress,
            )
        }.asStateFlow(AppDetailUiState())

    fun shizukuState(context: Context): ShizukuState? {
        val isSelected =
            runBlocking { settingsRepository.getInitial().installerType == InstallerType.SHIZUKU }
        if (!isSelected) return null
        val isAlive = isShizukuAlive()
        val isSuiAvailable = isSuiAvailable()
        if (isSuiAvailable) return null

        val isGranted = if (isAlive) {
            if (isShizukuGranted()) {
                true
            } else {
                runBlocking { requestPermissionListener() }
            }
        } else {
            false
        }
        return ShizukuState(
            isNotInstalled = !isShizukuInstalled(context),
            isNotGranted = !isGranted,
            isNotAlive = !isAlive,
        )
    }

    fun setDefaultInstaller() {
        viewModelScope.launch {
            settingsRepository.setInstallerType(InstallerType.Default)
        }
    }

    suspend fun shouldIgnoreSignature(): Boolean {
        return settingsRepository.getInitial().ignoreSignature
    }

    fun setFavouriteState() {
        viewModelScope.launch {
            settingsRepository.toggleFavourites(packageName)
        }
    }

    fun installPackage(packageName: String, fileName: String) {
        viewModelScope.launch {
            val installItem = InstallItem(
                packageName = packageName.toPackageName(),
                installFileName = fileName,
            )
            installer install installItem
        }
    }

    fun uninstallPackage() {
        viewModelScope.launch {
            installer uninstall packageName.toPackageName()
        }
    }

    fun removeQueue() {
        viewModelScope.launch {
            installer remove packageName.toPackageName()
        }
    }

    companion object {
        const val ARG_PACKAGE_NAME = "package_name"
        const val ARG_REPO_ADDRESS = "repo_address"
    }
}

data class ShizukuState(
    val isNotInstalled: Boolean,
    val isNotGranted: Boolean,
    val isNotAlive: Boolean,
) {
    val check: Boolean
        get() = isNotInstalled || isNotAlive || isNotGranted
}

data class AppDetailUiState(
    val products: List<Product> = emptyList(),
    val repos: List<Repository> = emptyList(),
    val rblogs: List<RBLog> = emptyList(),
    val downloads: Long = -1,
    val installedItem: InstalledItem? = null,
    val isSelf: Boolean = false,
    val isFavourite: Boolean = false,
    val allowIncompatibleVersions: Boolean = false,
    val addressIfUnavailable: String? = null,
)

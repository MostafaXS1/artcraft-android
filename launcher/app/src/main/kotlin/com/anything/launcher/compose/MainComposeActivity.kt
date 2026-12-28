package com.anything.launcher.compose

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Scaffold
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.lifecycleScope
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.rememberNavController
import com.anything.launcher.compose.appDetail.navigation.appDetail
import com.anything.launcher.compose.appDetail.navigation.navigateToAppDetail
import com.anything.launcher.compose.appList.navigation.AppList
import com.anything.launcher.compose.appList.navigation.appList
import com.anything.launcher.compose.repoDetail.navigation.navigateToRepoDetail
import com.anything.launcher.compose.repoDetail.navigation.repoDetail
import com.anything.launcher.compose.repoEdit.navigation.navigateToRepoEdit
import com.anything.launcher.compose.repoEdit.navigation.repoEdit
import com.anything.launcher.compose.repoList.navigation.navigateToRepoList
import com.anything.launcher.compose.repoList.navigation.repoList
import com.anything.launcher.compose.settings.navigation.navigateToSettings
import com.anything.launcher.compose.settings.navigation.settings
import com.anything.launcher.compose.theme.ArtcraftTheme
import com.anything.launcher.data.RepoRepository
import com.anything.launcher.datastore.Settings
import com.anything.launcher.datastore.SettingsRepository
import com.anything.launcher.datastore.model.Theme
import com.anything.launcher.model.Repository
import com.anything.launcher.utility.common.requestNotificationPermission
import dagger.hilt.android.AndroidEntryPoint
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import javax.inject.Inject

@AndroidEntryPoint
class MainComposeActivity : ComponentActivity() {

    @Inject
    lateinit var repository: RepoRepository

    @Inject
    lateinit var settingsRepository: SettingsRepository

    private val notificationPermission =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) { }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        lifecycleScope.launch {
            if (repository.repos.first().isEmpty()) {
                Repository.defaultRepositories.forEach {
                    repository.insertRepo(it.address, it.fingerprint, null, null, it.name, it.description)
                }
            }
        }
        enableEdgeToEdge()
        requestNotificationPermission(request = notificationPermission::launch)
        setContent {
            val settings by settingsRepository.data.collectAsStateWithLifecycle(initialValue = Settings())
            val isDarkTheme = when (settings.theme) {
                Theme.DARK, Theme.AMOLED -> true
                Theme.LIGHT -> false
                Theme.SYSTEM, Theme.SYSTEM_BLACK -> isSystemInDarkTheme()
            }
            ArtcraftTheme(darkTheme = isDarkTheme, accentColor = settings.accentColor) {
                val navController = rememberNavController()
                Scaffold(modifier = Modifier.fillMaxSize()) { innerPadding ->
                    NavHost(
                        modifier = Modifier.padding(innerPadding),
                        navController = navController,
                        startDestination = AppList,
                    ) {
                        appList(
                            onAppClick = { packageName ->
                                navController.navigateToAppDetail(packageName)
                            },
                            onNavigateToRepos = { navController.navigateToRepoList() },
                            onNavigateToSettings = { navController.navigateToSettings() },
                        )

                        repoList(
                            onRepoClick = { repoId -> navController.navigateToRepoDetail(repoId) },
                            onBackClick = { navController.popBackStack() },
                        )

                        appDetail(
                            onBackClick = { navController.popBackStack() },
                        )

                        repoDetail(
                            onBackClick = { navController.popBackStack() },
                            onEditClick = { repoId ->
                                navController.navigateToRepoEdit(repoId)
                            },
                        )

                        repoEdit(onBackClick = { navController.popBackStack() })

                        settings(onBackClick = { navController.popBackStack() })
                    }
                }
            }
        }
    }
}

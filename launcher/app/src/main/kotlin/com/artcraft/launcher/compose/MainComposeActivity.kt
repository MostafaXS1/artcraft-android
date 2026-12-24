package com.artcraft.launcher.compose

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Scaffold
import androidx.compose.ui.Modifier
import androidx.lifecycle.lifecycleScope
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.rememberNavController
import com.artcraft.launcher.compose.appDetail.navigation.appDetail
import com.artcraft.launcher.compose.appDetail.navigation.navigateToAppDetail
import com.artcraft.launcher.compose.appList.navigation.AppList
import com.artcraft.launcher.compose.appList.navigation.appList
import com.artcraft.launcher.compose.repoDetail.navigation.navigateToRepoDetail
import com.artcraft.launcher.compose.repoDetail.navigation.repoDetail
import com.artcraft.launcher.compose.repoEdit.navigation.navigateToRepoEdit
import com.artcraft.launcher.compose.repoEdit.navigation.repoEdit
import com.artcraft.launcher.compose.repoList.navigation.navigateToRepoList
import com.artcraft.launcher.compose.repoList.navigation.repoList
import com.artcraft.launcher.compose.settings.navigation.navigateToSettings
import com.artcraft.launcher.compose.settings.navigation.settings
import com.artcraft.launcher.compose.theme.ArtcraftTheme
import com.artcraft.launcher.data.RepoRepository
import com.artcraft.launcher.model.Repository
import com.artcraft.launcher.utility.common.requestNotificationPermission
import dagger.hilt.android.AndroidEntryPoint
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import javax.inject.Inject

@AndroidEntryPoint
class MainComposeActivity : ComponentActivity() {

    @Inject
    lateinit var repository: RepoRepository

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
            ArtcraftTheme {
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

package com.artcraft.launcher.compose.repoList

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.artcraft.launcher.data.RepoRepository
import com.artcraft.launcher.data.model.Repo
import com.artcraft.launcher.utility.common.extension.asStateFlow
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.launch
import javax.inject.Inject

@HiltViewModel
class RepoListViewModel @Inject constructor(
    private val repository: RepoRepository,
) : ViewModel() {

    val stream = repository.repos
        .asStateFlow(emptyList())

    fun toggleRepo(repo: Repo) {
        viewModelScope.launch {
            repository.enableRepository(repo, !repo.enabled)
        }
    }

    fun deleteRepo(repoId: Int) {
        viewModelScope.launch {
            repository.deleteRepo(repoId)
        }
    }
}

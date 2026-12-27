package com.artcraft.launcher.ui.tabsFragment

import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.artcraft.launcher.database.Database
import com.artcraft.launcher.datastore.SettingsRepository
import com.artcraft.launcher.datastore.get
import com.artcraft.launcher.datastore.model.SortOrder
import com.artcraft.launcher.model.ProductItem
import com.artcraft.launcher.ui.tabsFragment.TabsFragment.BackAction
import com.artcraft.launcher.utility.common.extension.asStateFlow
import dagger.hilt.android.lifecycle.HiltViewModel
import javax.inject.Inject
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.catch
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.flatMapLatest
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch

@HiltViewModel
class TabsViewModel @Inject constructor(
    private val settingsRepository: SettingsRepository,
    private val savedStateHandle: SavedStateHandle,
) : ViewModel() {

    data class FilterChip(
        val label: String,
        val section: ProductItem.Section,
        val isArtCraft: Boolean = false,
    )

    val currentSection =
        savedStateHandle.getStateFlow<ProductItem.Section>(STATE_SECTION, ProductItem.Section.All)

    val sortOrder = settingsRepository
        .get { sortOrder }
        .asStateFlow(SortOrder.UPDATED)

    val allowHomeScreenSwiping = settingsRepository
        .get { homeScreenSwiping }
        .asStateFlow(false)

    private val skipSignatureStream = settingsRepository
        .get { ignoreSignature }
        .asStateFlow(false)

    @OptIn(ExperimentalCoroutinesApi::class)
    val updatesCount = skipSignatureStream.flatMapLatest { skip ->
        Database.ProductAdapter
            .getUpdatesStream(skip)
            .map { it.size }
    }.catch { it.printStackTrace() }
        .asStateFlow(0)

    val filterChips = Database.CategoryAdapter.getAllStream()
        .map { categories ->
            buildList {
                add(FilterChip(label = "All", section = ProductItem.Section.All))
                add(
                    FilterChip(
                        label = "ArtCraft",
                        section = ProductItem.Section.Category("Official"),
                        isArtCraft = true,
                    ),
                )
                categories
                    .filter { it != "Official" && it != "Community" && it.isNotBlank() }
                    .distinct()
                    .sorted()
                    .forEach { cat ->
                        add(FilterChip(label = cat, section = ProductItem.Section.Category(cat)))
                    }
            }
        }
        .catch { it.printStackTrace() }
        .asStateFlow(
            listOf(
                FilterChip(label = "All", section = ProductItem.Section.All),
                FilterChip(
                    label = "ArtCraft",
                    section = ProductItem.Section.Category("Official"),
                    isArtCraft = true,
                ),
            ),
        )

    val isSearchActionItemExpanded = MutableStateFlow(false)

    val backAction = combine(
        currentSection,
        isSearchActionItemExpanded,
    ) { currentSection, isSearchActionItemExpanded ->
        when {
            currentSection != ProductItem.Section.All -> BackAction.ProductAll
            isSearchActionItemExpanded -> BackAction.CollapseSearchView
            else -> BackAction.None
        }
    }.asStateFlow(BackAction.None)

    fun setSection(section: ProductItem.Section) {
        savedStateHandle[STATE_SECTION] = section
    }

    fun setSortOrder(sortOrder: SortOrder) {
        viewModelScope.launch {
            settingsRepository.setSortOrder(sortOrder)
        }
    }

    suspend fun resetPrivacyFetchTimestamps() {
        settingsRepository.clearRbLogLastModified()
        settingsRepository.clearDownloadStatsLastModified()
    }

    companion object {
        private const val STATE_SECTION = "section"
    }
}

package com.artcraft.launcher.ui.appList

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.artcraft.launcher.database.CursorOwner.Request.Available
import com.artcraft.launcher.database.CursorOwner.Request.Installed
import com.artcraft.launcher.database.CursorOwner.Request.Updates
import com.artcraft.launcher.database.Database
import com.artcraft.launcher.datastore.SettingsRepository
import com.artcraft.launcher.datastore.get
import com.artcraft.launcher.datastore.model.SortOrder
import com.artcraft.launcher.model.ProductItem
import com.artcraft.launcher.model.ProductItem.Section.All
import com.artcraft.launcher.utility.common.extension.asStateFlow
import dagger.hilt.android.lifecycle.HiltViewModel
import javax.inject.Inject
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.flatMapLatest
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch

@HiltViewModel
class AppListViewModel
@Inject constructor(
    settingsRepository: SettingsRepository,
) : ViewModel() {

    private val skipSignatureStream = settingsRepository
        .get { ignoreSignature }
        .asStateFlow(false)

    private val sortOrderFlow = settingsRepository
        .get { sortOrder }
        .asStateFlow(SortOrder.UPDATED)

    private val sections = MutableStateFlow<ProductItem.Section>(All)

    val state = combine(
        skipSignatureStream,
        sortOrderFlow,
        sections,
    ) { skipSignature, sortOrder, section ->
        AppListState(
            sections = section,
            sortOrder = sortOrder,
            skipSignatureCheck = skipSignature,
        )
    }.asStateFlow(AppListState())

    val reposStream = Database.RepositoryAdapter
        .getAllStream()
        .asStateFlow(emptyList())

    @OptIn(ExperimentalCoroutinesApi::class)
    val showUpdateAllButton = skipSignatureStream.flatMapLatest { skip ->
        Database.ProductAdapter
            .getUpdatesStream(skip)
            .map { it.isNotEmpty() }
    }.asStateFlow(false)

    fun setSection(newSection: ProductItem.Section) {
        viewModelScope.launch {
            sections.emit(newSection)
        }
    }
}

private const val REQUEST_OFFICIAL = 5
private const val REQUEST_COMMUNITY = 6

data class AppListState(
    val sections: ProductItem.Section = All,
    val sortOrder: SortOrder = SortOrder.UPDATED,
    val skipSignatureCheck: Boolean = false,
) {
    fun toRequest(source: AppListFragment.Source, searchQuery: String) = when (source) {
        AppListFragment.Source.OFFICIAL -> Available(
            searchQuery = searchQuery,
            section = ProductItem.Section.Category("Official"),
            order = sortOrder,
            skipSignatureCheck = skipSignatureCheck,
            requestId = REQUEST_OFFICIAL,
        )

        AppListFragment.Source.COMMUNITY -> Available(
            searchQuery = searchQuery,
            section = ProductItem.Section.Category("Community"),
            order = sortOrder,
            skipSignatureCheck = skipSignatureCheck,
            requestId = REQUEST_COMMUNITY,
        )

        AppListFragment.Source.INSTALLED -> Installed(
            searchQuery = searchQuery,
            order = sortOrder,
            skipSignatureCheck = skipSignatureCheck,
        )

        AppListFragment.Source.UPDATES -> Updates(
            searchQuery = searchQuery,
            order = sortOrder,
            skipSignatureCheck = skipSignatureCheck,
        )
    }
}

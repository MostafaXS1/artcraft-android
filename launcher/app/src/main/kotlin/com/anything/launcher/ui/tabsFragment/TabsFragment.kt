package com.anything.launcher.ui.tabsFragment

import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.os.Build
import android.os.Bundle
import android.util.TypedValue
import android.view.Gravity
import android.view.MenuItem
import android.view.View
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.appcompat.widget.SearchView
import androidx.core.content.res.ResourcesCompat
import androidx.core.view.isGone
import androidx.core.view.isVisible
import androidx.fragment.app.Fragment
import androidx.fragment.app.viewModels
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import androidx.viewpager2.adapter.FragmentStateAdapter
import androidx.viewpager2.widget.ViewPager2
import com.anything.launcher.R
import com.anything.launcher.R.string as stringRes
import com.anything.launcher.database.Database
import com.anything.launcher.databinding.TabsToolbarBinding
import com.anything.launcher.datastore.extension.sortOrderName
import com.anything.launcher.datastore.model.SortOrder
import com.anything.launcher.datastore.model.supportedSortOrders
import com.anything.launcher.model.ProductItem
import com.anything.launcher.service.Connection
import com.anything.launcher.service.SyncService
import com.anything.launcher.ui.ScreenFragment
import com.anything.launcher.ui.appList.AppAccentColors
import com.anything.launcher.ui.appList.AppListFragment
import com.anything.launcher.ui.studio.StudioThemeUtils
import com.anything.launcher.utility.common.device.Huawei
import com.anything.launcher.utility.common.extension.dp
import com.anything.launcher.utility.common.extension.getMutatedIcon
import com.anything.launcher.utility.common.sdkAbove
import com.anything.launcher.utility.extension.mainActivity
import com.anything.launcher.widget.FocusSearchView
import dagger.hilt.android.AndroidEntryPoint
import kotlinx.coroutines.launch

@AndroidEntryPoint
class TabsFragment : ScreenFragment() {

    enum class BackAction {
        ProductAll,
        CollapseSearchView,
        None,
    }

    private var _tabsBinding: TabsToolbarBinding? = null
    private val tabsBinding get() = _tabsBinding!!

    private val viewModel: TabsViewModel by viewModels()

    companion object {
        private const val STATE_SEARCH_FOCUSED = "searchFocused"
        private const val STATE_SEARCH_QUERY = "searchQuery"
        private const val STATE_CURRENT_TAB = "currentTab"
    }

    private var favouritesItem: MenuItem? = null
    private var searchMenuItem: MenuItem? = null
    private var sortOrderMenu: Pair<MenuItem, List<MenuItem>>? = null
    private var syncRepositoriesMenuItem: MenuItem? = null
    private var viewPager: ViewPager2? = null
    private var onBackPressedCallback: OnBackPressedCallback? = null

    private var searchQuery = ""
    private var pendingSearchQuery: String? = null
    private var pendingTabSource: AppListFragment.Source? = null
    private var lastChips: List<TabsViewModel.FilterChip> = emptyList()
    private var lastUpdatesCount: Int = 0

    private val syncConnection = Connection(
        serviceClass = SyncService::class.java,
        onBind = { _, _ ->
            viewPager?.let {
                val source = AppListFragment.Source.entries[it.currentItem]
                updateUpdateNotificationBlocker(source)
            }
        },
    )

    private var needSelectUpdates = false

    private val productFragments: Sequence<AppListFragment>
        get() = if (host == null) {
            emptySequence()
        } else {
            childFragmentManager.fragments.asSequence().mapNotNull { it as? AppListFragment }
        }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        _tabsBinding = TabsToolbarBinding.inflate(layoutInflater)
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        syncConnection.bind(requireContext())

        mainActivity.onToolbarCreated(toolbar)
        // Android-Anything header lockup with the green Android-head "A" brand mark.
        toolbar.title = null
        toolbar.navigationIcon = null
        val existingLockup = toolbar.findViewWithTag<View>("brand_lockup")
        if (existingLockup == null) {
            val lockup = StudioThemeUtils.createBrandLockup(toolbar.context).apply {
                tag = "brand_lockup"
                setPadding(4.dp, 0, 8.dp, 0)
            }
            toolbar.addView(lockup)
        }
        toolbar.isFocusable = true

        val searchView = FocusSearchView(toolbar.context).apply {
            maxWidth = Int.MAX_VALUE
            queryHint = getString(stringRes.search)
            setOnQueryTextListener(
                object : SearchView.OnQueryTextListener {
                    override fun onQueryTextSubmit(query: String?): Boolean {
                        clearFocus()
                        return true
                    }

                    override fun onQueryTextChange(newText: String?): Boolean {
                        if (isResumed) {
                            setSearchQuery(newText)
                        }
                        return true
                    }
                },
            )
        }

        toolbar.menu.apply {
            if (!Huawei.isHuaweiEmui) {
                sdkAbove(Build.VERSION_CODES.P) {
                    setGroupDividerEnabled(true)
                }
            }

            searchMenuItem = add(0, R.id.toolbar_search, 0, stringRes.search)
                .setIcon(toolbar.context.getMutatedIcon(R.drawable.ic_search))
                .setActionView(searchView)
                .setShowAsActionFlags(
                    MenuItem.SHOW_AS_ACTION_ALWAYS or MenuItem.SHOW_AS_ACTION_COLLAPSE_ACTION_VIEW,
                )
                .setOnActionExpandListener(
                    object : MenuItem.OnActionExpandListener {
                        override fun onMenuItemActionExpand(item: MenuItem): Boolean {
                            viewModel.isSearchActionItemExpanded.value = true
                            return true
                        }

                        override fun onMenuItemActionCollapse(item: MenuItem): Boolean {
                            viewModel.isSearchActionItemExpanded.value = false
                            return true
                        }
                    },
                )

            syncRepositoriesMenuItem = add(0, R.id.toolbar_sync, 0, stringRes.sync_repositories)
                .setIcon(toolbar.context.getMutatedIcon(R.drawable.ic_sync))
                .setShowAsActionFlags(MenuItem.SHOW_AS_ACTION_ALWAYS)
                .setOnMenuItemClickListener {
                    syncConnection.binder?.sync(SyncService.SyncRequest.MANUAL)
                    true
                }

            sortOrderMenu = addSubMenu(0, 0, 0, stringRes.sorting_order)
                .setIcon(toolbar.context.getMutatedIcon(R.drawable.ic_sort))
                .let { menu ->
                    menu.item.setShowAsActionFlags(MenuItem.SHOW_AS_ACTION_ALWAYS)
                    val menuItems = supportedSortOrders().map { sortOrder ->
                        menu.add(context.sortOrderName(sortOrder))
                            .setOnMenuItemClickListener {
                                viewModel.setSortOrder(sortOrder)
                                true
                            }
                    }
                    menu.setGroupCheckable(0, true, true)
                    Pair(menu.item, menuItems)
                }

            favouritesItem = add(1, 0, 0, stringRes.favourites)
                .setIcon(toolbar.context.getMutatedIcon(R.drawable.ic_favourite_checked))
                .setOnMenuItemClickListener {
                    view.post { mainActivity.navigateFavourites() }
                    true
                }

            add(1, 0, 0, stringRes.repositories)
                .setOnMenuItemClickListener {
                    view.post { mainActivity.navigateRepositories() }
                    true
                }

            add(1, 0, 0, stringRes.settings)
                .setOnMenuItemClickListener {
                    view.post { mainActivity.navigatePreferences() }
                    true
                }
        }

        toolbar.post {
            toolbar.findViewById<View>(R.id.toolbar_sync)?.setOnLongClickListener { v ->
                Toast.makeText(v.context, stringRes.sync_repositories, Toast.LENGTH_SHORT).show()
                Database.RepositoryAdapter.getAll().forEach {
                    if (it.lastModified.isNotEmpty() || it.entityTag.isNotEmpty()) {
                        Database.RepositoryAdapter.put(it.copy(lastModified = "", entityTag = ""))
                    }
                }
                viewLifecycleOwner.lifecycleScope.launch {
                    viewModel.resetPrivacyFetchTimestamps()
                    syncConnection.binder?.sync(SyncService.SyncRequest.FORCE)
                }
                true
            }
        }

        searchQuery = savedInstanceState?.getString(STATE_SEARCH_QUERY).orEmpty()
        setSearchQuery(searchQuery)

        tabsBinding.headerUpdateAll.setOnClickListener { updateAll() }
        tabsBinding.launcherUpdateButton.setOnClickListener {
            mainActivity.availableLauncherUpdate.value?.let(mainActivity::installLauncherUpdate)
        }
        tabsBinding.launcherUpdateDismiss.setOnClickListener {
            mainActivity.dismissLauncherUpdate()
        }

        val toolbarExtra = fragmentBinding.toolbarExtra
        toolbarExtra.removeAllViews()
        toolbarExtra.addView(tabsBinding.root)

        val content = fragmentBinding.fragmentContent
        viewPager = ViewPager2(content.context).apply {
            id = R.id.fragment_pager
            adapter = object : FragmentStateAdapter(this@TabsFragment) {
                override fun getItemCount(): Int = AppListFragment.Source.entries.size
                override fun createFragment(position: Int): Fragment = AppListFragment(
                    source = AppListFragment.Source.entries[position],
                ).also { it.setSearchQuery(searchQuery) }
            }
            content.addView(this)
            registerOnPageChangeCallback(pageChangeCallback)
            offscreenPageLimit = 2
        }

        val initialSource = pendingTabSource
            ?: savedInstanceState?.getString(STATE_CURRENT_TAB)?.let {
                runCatching { AppListFragment.Source.valueOf(it) }.getOrNull()
            }
            ?: AppListFragment.Source.APPS
        pendingTabSource = null
        viewPager?.setCurrentItem(initialSource.ordinal, false)
        updateTabChrome(initialSource)
        mainActivity.onPrimaryTabSelected(initialSource)

        viewLifecycleOwner.lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.CREATED) {
                launch {
                    viewModel.filterChips.collect { chips ->
                        lastChips = chips
                        renderFilterChips(chips, viewModel.currentSection.value)
                    }
                }
                launch {
                    viewModel.sortOrder.collect(::updateOrder)
                }
                launch {
                    viewModel.currentSection.collect { section ->
                        renderFilterChips(lastChips, section)
                        productFragments.filter { it.source.sections }.forEach { it.setSection(section) }
                    }
                }
                launch {
                    viewModel.updatesCount.collect { count ->
                        lastUpdatesCount = count
                        mainActivity.setUpdatesBadgeCount(count)
                        val currentSource = viewPager?.currentItem
                            ?.let { AppListFragment.Source.entries.getOrNull(it) }
                            ?: AppListFragment.Source.APPS
                        if (currentSource == AppListFragment.Source.UPDATES) {
                            updateTabChrome(currentSource)
                        }
                    }
                }
                launch {
                    viewModel.allowHomeScreenSwiping.collect {
                        viewPager?.isUserInputEnabled = it
                    }
                }
                launch {
                    viewModel.backAction.collect {
                        onBackPressedCallback?.isEnabled = it != BackAction.None
                    }
                }
                launch {
                    mainActivity.availableLauncherUpdate.collect { update ->
                        val binding = _tabsBinding ?: return@collect
                        if (update == null) {
                            binding.launcherUpdateBanner.isVisible = false
                        } else {
                            val ctx = requireContext()
                            val accent = StudioThemeUtils.accentColor(ctx)
                            val isDark = StudioThemeUtils.isDarkSurface(ctx)
                            binding.launcherUpdateBanner.isVisible = true
                            binding.launcherUpdateBanner.setBackgroundColor(
                                AppAccentColors.withAlpha(accent, if (isDark) 36 else 22),
                            )
                            binding.launcherUpdateTitle.text = getString(
                                stringRes.launcher_update_available_FORMAT,
                                update.versionLabel,
                            )
                            binding.launcherUpdateButton.backgroundTintList =
                                ColorStateList.valueOf(accent)
                            binding.launcherUpdateDismiss.imageTintList =
                                ColorStateList.valueOf(StudioThemeUtils.textSecondaryColor(ctx))
                        }
                    }
                }
                launch {
                    mainActivity.launcherUpdateDownloading.collect { downloading ->
                        val binding = _tabsBinding ?: return@collect
                        binding.launcherUpdateButton.isEnabled = !downloading
                        binding.launcherUpdateSubtitle.setText(
                            if (downloading) {
                                stringRes.launcher_update_downloading
                            } else {
                                stringRes.launcher_update_banner_subtitle
                            },
                        )
                    }
                }
                launch {
                    SyncService.syncState.collect {
                        when (it) {
                            is SyncService.State.Connecting -> {
                                tabsBinding.syncState.isVisible = true
                                tabsBinding.syncState.isIndeterminate = true
                            }

                            SyncService.State.Finish -> {
                                tabsBinding.syncState.isGone = true
                            }

                            is SyncService.State.Syncing -> {
                                tabsBinding.syncState.isVisible = true
                                tabsBinding.syncState.setProgressCompat(it.progress, true)
                            }
                        }
                    }
                }
            }
        }

        onBackPressedCallback = object : OnBackPressedCallback(enabled = false) {
            override fun handleOnBackPressed() {
                performOnBackPressed()
            }
        }
        onBackPressedCallback?.let {
            mainActivity.onBackPressedDispatcher.addCallback(
                viewLifecycleOwner,
                it,
            )
        }
    }

    private fun renderFilterChips(
        chips: List<TabsViewModel.FilterChip>,
        selected: ProductItem.Section,
    ) {
        val row = tabsBinding.filterChipRow
        val ctx = row.context
        val isDark = StudioThemeUtils.isDarkSurface(ctx)
        val accent = StudioThemeUtils.accentColor(ctx)
        val onAccent = StudioThemeUtils.onAccentColor(ctx)
        val border = StudioThemeUtils.outlineColor(ctx)
        val surface = StudioThemeUtils.surfaceRaisedColor(ctx)
        val textSecondary = StudioThemeUtils.textSecondaryColor(ctx)
        val textPrimary = StudioThemeUtils.textPrimaryColor(ctx)
        val geistMono = ResourcesCompat.getFont(ctx, R.font.geist_mono_variable)

        row.removeAllViews()
        chips.forEachIndexed { index, chip ->
            val isSelected = chip.section == selected
            val chipBg = when {
                isSelected -> accent
                chip.isArtCraft -> AppAccentColors.withAlpha(accent, if (isDark) 32 else 18)
                else -> surface
            }
            val chipStroke = when {
                isSelected -> accent
                chip.isArtCraft -> AppAccentColors.withAlpha(accent, if (isDark) 130 else 110)
                else -> border
            }
            val chipTextColor = when {
                isSelected -> onAccent
                chip.isArtCraft -> accent
                else -> textPrimary
            }

            val tv = TextView(ctx).apply {
                text = chip.label
                typeface = if (isSelected) {
                    Typeface.create(geistMono, Typeface.BOLD)
                } else {
                    geistMono
                }
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f)
                letterSpacing = 0.03f
                setTextColor(if (chipTextColor == Color.TRANSPARENT) textSecondary else chipTextColor)
                setPadding(12.dp, 6.dp, 12.dp, 6.dp)
                background = StudioThemeUtils.makeSharpRect(
                    context = ctx,
                    fillColor = chipBg,
                    strokeColor = chipStroke,
                    strokeWidthDp = 1f,
                    radiusDp = 3f,
                )
                isClickable = true
                isFocusable = true
                setOnClickListener {
                    viewModel.setSection(chip.section)
                }
            }
            val lp = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT,
            ).apply {
                if (index > 0) marginStart = StudioThemeUtils.dpPx(ctx, 6)
            }
            row.addView(tv, lp)
        }
    }

    private fun updateTabChrome(source: AppListFragment.Source) {
        val binding = _tabsBinding ?: return
        when (source) {
            AppListFragment.Source.APPS -> {
                // No top marketing hero text on Apps tab — go straight into filter chips + grid.
                binding.filterScroll.isVisible = true
                binding.tabStatusHeader.isVisible = false
            }

            AppListFragment.Source.UPDATES -> {
                binding.filterScroll.isVisible = false
                binding.tabStatusHeader.isVisible = true
                binding.tabStatusTitle.text = getString(stringRes.updates)
                binding.tabStatusSubtitle.text = if (lastUpdatesCount > 0) {
                    resources.getQuantityString(
                        R.plurals.new_updates_DESC_FORMAT,
                        lastUpdatesCount,
                        lastUpdatesCount,
                    )
                } else {
                    getString(stringRes.no_updates_subtitle)
                }
                binding.headerUpdateAll.isVisible = lastUpdatesCount > 0
                binding.headerUpdateAll.backgroundTintList =
                    ColorStateList.valueOf(StudioThemeUtils.accentColor(requireContext()))
            }

            AppListFragment.Source.INSTALLED -> {
                binding.filterScroll.isVisible = false
                binding.tabStatusHeader.isVisible = true
                binding.tabStatusTitle.text = getString(stringRes.installed)
                binding.tabStatusSubtitle.text = getString(stringRes.installed_apps_subtitle)
                binding.headerUpdateAll.isVisible = false
            }
        }
    }

    override fun onResume() {
        super.onResume()
        viewPager?.currentItem?.let { idx ->
            AppListFragment.Source.entries.getOrNull(idx)?.let { source ->
                mainActivity.onPrimaryTabSelected(source)
            }
        }
        val psq = pendingSearchQuery
        if (psq != null) {
            activateSearch(psq)
            pendingSearchQuery = null
        }
    }

    override fun onDestroyView() {
        super.onDestroyView()
        favouritesItem = null
        searchMenuItem = null
        sortOrderMenu = null
        syncRepositoriesMenuItem = null
        viewPager = null
        syncConnection.unbind(requireContext())
        _tabsBinding = null
        onBackPressedCallback = null
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putBoolean(STATE_SEARCH_FOCUSED, searchMenuItem?.actionView?.hasFocus() == true)
        outState.putString(STATE_SEARCH_QUERY, searchQuery)
        viewPager?.currentItem?.let { idx ->
            AppListFragment.Source.entries.getOrNull(idx)?.let { source ->
                outState.putString(STATE_CURRENT_TAB, source.name)
            }
        }
    }

    override fun onViewStateRestored(savedInstanceState: Bundle?) {
        super.onViewStateRestored(savedInstanceState)
        (searchMenuItem?.actionView as? FocusSearchView)?.allowFocus = true
        if (needSelectUpdates) {
            selectUpdatesInternal(false)
        }
    }

    private fun performOnBackPressed() {
        when (viewModel.backAction.value) {
            BackAction.ProductAll -> {
                viewModel.setSection(ProductItem.Section.All)
            }

            BackAction.CollapseSearchView -> {
                searchMenuItem?.collapseActionView()
            }

            BackAction.None -> Unit
        }
    }

    internal fun selectTab(source: AppListFragment.Source, smooth: Boolean = false) {
        if (view != null && viewPager != null) {
            viewPager?.setCurrentItem(source.ordinal, smooth && viewPager!!.isLaidOut)
            updateTabChrome(source)
            mainActivity.onPrimaryTabSelected(source)
        } else {
            pendingTabSource = source
        }
    }

    internal fun selectUpdates() = selectUpdatesInternal(true)

    internal fun updateAll() {
        lifecycleScope.launch { syncConnection.binder?.updateAllApps() }
    }

    internal fun setSelectedPackage(packageName: String?) {
        productFragments.forEach { it.setSelectedPackage(packageName) }
    }

    private fun updateUpdateNotificationBlocker(activeSource: AppListFragment.Source) {
        val blockerFragment = if (activeSource == AppListFragment.Source.UPDATES) {
            productFragments.find { it.source == activeSource }
        } else {
            null
        }
        syncConnection.binder?.setUpdateNotificationBlocker(blockerFragment)
    }

    private fun selectUpdatesInternal(allowSmooth: Boolean) {
        if (view != null) {
            val vp = viewPager
            needSelectUpdates = false
            vp?.setCurrentItem(
                AppListFragment.Source.UPDATES.ordinal,
                allowSmooth && vp.isLaidOut,
            )
        } else {
            needSelectUpdates = true
        }
    }

    private fun updateOrder(sortOrder: SortOrder) {
        sortOrderMenu?.second?.getOrNull(sortOrder.ordinal)?.isChecked = true
    }

    fun activateSearch(query: String?) {
        if (query.isNullOrBlank()) return
        if (isResumed) {
            val item = searchMenuItem ?: return
            item.expandActionView()
            val sv = item.actionView as? FocusSearchView ?: return
            sv.setQuery(query, true)
        } else {
            pendingSearchQuery = query
        }
    }

    private fun setSearchQuery(query: String?) {
        val newSearchQuery = query.orEmpty()
        searchQuery = newSearchQuery
        productFragments.forEach { it.setSearchQuery(newSearchQuery) }
    }

    private val pageChangeCallback = object : ViewPager2.OnPageChangeCallback() {
        override fun onPageSelected(position: Int) {
            val source = AppListFragment.Source.entries[position]
            updateTabChrome(source)
            mainActivity.onPrimaryTabSelected(source)
            updateUpdateNotificationBlocker(source)
            sortOrderMenu?.first?.apply {
                setShowAsActionFlags(
                    if (resources.configuration.screenWidthDp >= 300) {
                        MenuItem.SHOW_AS_ACTION_ALWAYS
                    } else {
                        0
                    },
                )
            }
            syncRepositoriesMenuItem?.setShowAsActionFlags(MenuItem.SHOW_AS_ACTION_ALWAYS)
        }

        override fun onPageScrollStateChanged(state: Int) {
            val vp = viewPager ?: return
            val source = AppListFragment.Source.entries[vp.currentItem]
            if (state == ViewPager2.SCROLL_STATE_IDLE) {
                updateUpdateNotificationBlocker(source)
            }
        }
    }
}

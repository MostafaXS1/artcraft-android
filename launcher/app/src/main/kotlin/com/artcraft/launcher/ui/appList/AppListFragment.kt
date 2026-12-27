package com.artcraft.launcher.ui.appList

import android.database.Cursor
import android.graphics.Rect
import android.os.Bundle
import android.os.Parcelable
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.core.view.isVisible
import androidx.fragment.app.Fragment
import androidx.fragment.app.viewModels
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import androidx.recyclerview.widget.GridLayoutManager
import androidx.recyclerview.widget.RecyclerView
import com.artcraft.launcher.R.string as stringRes
import com.artcraft.launcher.database.CursorOwner
import com.artcraft.launcher.databinding.RecyclerViewWithFabBinding
import com.artcraft.launcher.model.ProductItem
import com.artcraft.launcher.ui.studio.BlueprintGridDrawable
import com.artcraft.launcher.ui.tabsFragment.TabsFragment
import com.artcraft.launcher.utility.common.Scroller
import com.artcraft.launcher.utility.common.extension.dp
import com.artcraft.launcher.utility.common.extension.systemBarsMargin
import com.artcraft.launcher.utility.common.extension.systemBarsPadding
import com.artcraft.launcher.utility.extension.mainActivity
import com.artcraft.launcher.utility.getParcelableCompat
import com.artcraft.launcher.widget.RecyclerFastScroller
import dagger.hilt.android.AndroidEntryPoint
import kotlinx.coroutines.launch

@AndroidEntryPoint
class AppListFragment() : Fragment(), CursorOwner.Callback {
    companion object {
        private const val STATE_LAYOUT_MANAGER = "layoutManager"

        private const val EXTRA_SOURCE = "source"
        private const val EXTRA_SEARCH_QUERY = "search_query"
    }

    enum class Source(
        val titleResId: Int,
        val sections: Boolean,
        val updateAll: Boolean,
    ) {
        APPS(stringRes.apps, true, false),
        UPDATES(stringRes.updates, false, true),
        INSTALLED(stringRes.installed, false, false),
    }

    constructor(source: Source) : this() {
        arguments = Bundle().apply {
            putString(EXTRA_SOURCE, source.name)
        }
    }

    val source by lazy { Source.valueOf(requireArguments().getString(EXTRA_SOURCE)!!) }

    private val viewModel: AppListViewModel by viewModels()

    private var _binding: RecyclerViewWithFabBinding? = null
    private val binding get() = _binding!!

    private lateinit var recyclerView: RecyclerView
    private lateinit var appListAdapter: AppListAdapter
    private var gridLayoutManager: GridLayoutManager? = null
    private var scroller: Scroller? = null
    private var shortAnimationDuration: Int = 0
    private var layoutManagerState: Parcelable? = null

    private var searchQuery: String = ""

    private class StudioGridItemDecoration(
        private val spanCountProvider: () -> Int,
        private val gapPx: Int,
        private val edgeHPx: Int,
        private val edgeTopPx: Int,
    ) : RecyclerView.ItemDecoration() {
        override fun getItemOffsets(
            outRect: Rect,
            view: View,
            parent: RecyclerView,
            state: RecyclerView.State,
        ) {
            val pos = parent.getChildAdapterPosition(view)
            if (pos == RecyclerView.NO_POSITION) return
            val adapter = parent.adapter as? AppListAdapter
            val viewType = adapter?.getItemEnumViewType(pos)
            if (viewType != AppListAdapter.ViewType.PRODUCT) {
                outRect.set(edgeHPx, edgeTopPx, edgeHPx, edgeTopPx)
                return
            }

            val spans = spanCountProvider().coerceAtLeast(1)
            val col = pos % spans
            val halfGap = gapPx / 2
            outRect.left = if (col == 0) edgeHPx else halfGap
            outRect.right = if (col == spans - 1) edgeHPx else halfGap
            outRect.top = if (pos < spans) edgeTopPx else gapPx
            outRect.bottom = 0
        }
    }

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?,
    ): View {
        _binding = RecyclerViewWithFabBinding.inflate(inflater, container, false)
        shortAnimationDuration = resources.getInteger(android.R.integer.config_shortAnimTime)
        searchQuery = savedInstanceState?.getString(EXTRA_SEARCH_QUERY).orEmpty()

        binding.root.background = BlueprintGridDrawable(requireContext())

        val initialSpans = computeSpanCount(resources.configuration.screenWidthDp)
        val manager = GridLayoutManager(requireContext(), initialSpans)
        gridLayoutManager = manager

        appListAdapter = AppListAdapter(source) { pkg ->
            mainActivity.navigateProduct(pkg)
            setSelectedPackage(mainActivity.selectedPackageName)
        }
        appListAdapter.selectedPackageName = mainActivity.selectedPackageName

        manager.spanSizeLookup = object : GridLayoutManager.SpanSizeLookup() {
            override fun getSpanSize(position: Int): Int {
                return if (appListAdapter.getItemEnumViewType(position) == AppListAdapter.ViewType.PRODUCT) {
                    1
                } else {
                    manager.spanCount
                }
            }
        }

        recyclerView = binding.recyclerView.apply {
            layoutManager = manager
            isMotionEventSplittingEnabled = false
            itemAnimator = null
            clipToPadding = false
            setHasFixedSize(false)
            recycledViewPool.setMaxRecycledViews(AppListAdapter.ViewType.PRODUCT.ordinal, 30)
            adapter = appListAdapter
            addItemDecoration(
                StudioGridItemDecoration(
                    spanCountProvider = { manager.spanCount },
                    gapPx = 10.dp,
                    edgeHPx = 14.dp,
                    edgeTopPx = 12.dp,
                ),
            )
            systemBarsPadding()
            addOnLayoutChangeListener { v, left, _, right, _, _, _, _, _ ->
                val widthDp = ((right - left) / v.resources.displayMetrics.density).toInt()
                if (widthDp > 0) {
                    val targetSpans = computeSpanCount(widthDp)
                    if (manager.spanCount != targetSpans) {
                        manager.spanCount = targetSpans
                        invalidateItemDecorations()
                    }
                }
            }
            RecyclerFastScroller(this)
        }

        with(binding.updateAll) {
            if (source.updateAll) {
                setOnClickListener { (parentFragment as? TabsFragment)?.updateAll() }
                viewLifecycleOwner.lifecycleScope.launch {
                    viewModel.showUpdateAllButton.collect {
                        isVisible = it
                    }
                }
                systemBarsMargin(16.dp)
            }
        }
        return binding.root
    }

    private fun computeSpanCount(widthDp: Int): Int = when {
        widthDp >= 980 -> 3
        widthDp >= 580 -> 2
        else -> 1
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        layoutManagerState = savedInstanceState?.getParcelableCompat(STATE_LAYOUT_MANAGER)
        mainActivity.cursorOwner.attach(
            callback = this,
            request = viewModel.state.value.toRequest(source, searchQuery),
        )
        viewLifecycleOwner.lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                launch {
                    viewModel.reposStream.collect { repos ->
                        appListAdapter.repositories = repos.associateBy { it.id }
                    }
                }
                launch {
                    viewModel.state.collect {
                        mainActivity.cursorOwner.attach(
                            callback = this@AppListFragment,
                            request = it.toRequest(source, searchQuery),
                        )
                    }
                }
            }
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        val managerState = layoutManagerState ?: recyclerView.layoutManager?.onSaveInstanceState()
        if (managerState != null) {
            outState.putParcelable(STATE_LAYOUT_MANAGER, managerState)
        }
        outState.putString(EXTRA_SEARCH_QUERY, searchQuery)
    }

    override fun onDestroyView() {
        super.onDestroyView()
        _binding = null
        gridLayoutManager = null
        scroller = null
        mainActivity.cursorOwner.detach(this)
    }

    override fun onCursorData(request: CursorOwner.Request, cursor: Cursor?) {
        appListAdapter.cursor = cursor
        appListAdapter.emptyText = when {
            cursor == null -> ""
            searchQuery.isNotEmpty() -> {
                getString(stringRes.no_matching_applications_found)
            }

            else -> when (source) {
                Source.APPS -> getString(stringRes.no_applications_available)
                Source.INSTALLED -> getString(stringRes.no_applications_installed)
                Source.UPDATES -> getString(stringRes.all_applications_up_to_date)
            }
        }
        layoutManagerState?.let {
            layoutManagerState = null
            recyclerView.layoutManager?.onRestoreInstanceState(it)
        }
    }

    fun setSearchQuery(newSearchQuery: String) {
        if (view != null) {
            searchQuery = newSearchQuery
            mainActivity.cursorOwner.attach(
                callback = this,
                request = viewModel.state.value.toRequest(source, searchQuery),
            )
        }
    }

    fun setSection(section: ProductItem.Section) {
        viewModel.setSection(section)
    }

    fun setSelectedPackage(packageName: String?) {
        if (::appListAdapter.isInitialized) {
            appListAdapter.selectedPackageName = packageName
        }
    }
}

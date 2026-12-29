package com.anything.launcher

import android.content.Intent
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Parcelable
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.appcompat.widget.Toolbar
import androidx.core.content.res.ResourcesCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.isVisible
import androidx.fragment.app.Fragment
import androidx.fragment.app.commit
import androidx.lifecycle.lifecycleScope
import com.anything.launcher.compose.credits.CreditsFragment
import com.anything.launcher.data.model.toPackageName
import com.anything.launcher.database.CursorOwner
import com.anything.launcher.datastore.SettingsRepository
import com.anything.launcher.datastore.extension.getThemeRes
import com.anything.launcher.datastore.extension.isDarkTheme
import com.anything.launcher.datastore.get
import com.anything.launcher.datastore.model.AccentColor
import com.anything.launcher.datastore.model.Theme
import com.anything.launcher.installer.InstallManager
import com.anything.launcher.installer.model.InstallItem
import com.anything.launcher.ui.appDetail.AppDetailFragment
import com.anything.launcher.ui.appList.AppAccentColors
import com.anything.launcher.ui.appList.AppListFragment
import com.anything.launcher.ui.favourites.FavouritesFragment
import com.anything.launcher.ui.repository.EditRepositoryFragment
import com.anything.launcher.ui.repository.RepositoriesFragment
import com.anything.launcher.ui.repository.RepositoryFragment
import com.anything.launcher.ui.settings.SettingsFragment
import com.anything.launcher.ui.studio.BlueprintGridDrawable
import com.anything.launcher.ui.studio.StudioThemeUtils
import com.anything.launcher.ui.tabsFragment.TabsFragment
import com.anything.launcher.ui.theme.themeOverlayRes
import com.anything.launcher.updater.LauncherUpdateChecker
import com.anything.launcher.utility.common.DeeplinkType
import com.anything.launcher.utility.common.deeplinkType
import com.anything.launcher.utility.common.extension.dp
import com.anything.launcher.utility.common.extension.homeAsUp
import com.anything.launcher.utility.common.extension.inputManager
import com.anything.launcher.utility.common.getInstallPackageName
import com.anything.launcher.utility.common.requestNotificationPermission
import com.anything.launcher.utility.getParcelableArrayListCompat
import dagger.hilt.EntryPoint
import dagger.hilt.InstallIn
import dagger.hilt.android.AndroidEntryPoint
import dagger.hilt.android.EntryPointAccessors
import dagger.hilt.components.SingletonComponent
import javax.inject.Inject
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.parcelize.Parcelize

@AndroidEntryPoint
class MainActivity : AppCompatActivity() {
    companion object {
        private const val STATE_FRAGMENT_STACK = "fragmentStack"
        private const val STATE_SELECTED_PACKAGE = "selectedPackage"
        private const val STATE_ACTIVE_NAV = "activeNav"
        const val ACTION_UPDATES = "${BuildConfig.APPLICATION_ID}.intent.action.UPDATES"
        const val ACTION_INSTALL = "${BuildConfig.APPLICATION_ID}.intent.action.INSTALL"
        const val EXTRA_CACHE_FILE_NAME =
            "${BuildConfig.APPLICATION_ID}.intent.extra.CACHE_FILE_NAME"

        private const val RAIL_BREAKPOINT_DP = 600
        private const val DUAL_PANE_BREAKPOINT_DP = 900
    }

    private enum class NavDestination(
        val labelResId: Int,
        val iconResId: Int,
        val viewId: Int,
    ) {
        APPS(R.string.apps, R.drawable.ic_apps_grid, R.id.nav_apps),
        UPDATES(R.string.updates, R.drawable.ic_updates_nav, R.id.nav_updates),
        FAVOURITES(R.string.favourites, R.drawable.ic_favourite, R.id.nav_favourites),
        INSTALLED(R.string.installed, R.drawable.ic_installed_nav, R.id.nav_installed),
        SETTINGS(R.string.settings, R.drawable.ic_settings_nav, R.id.nav_settings),
    }

    private class NavItemViews(
        val root: FrameLayout,
        val indicator: View,
        val icon: ImageView,
        val label: TextView,
        val badge: TextView,
    )

    private val notificationPermission =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) { }

    @Inject
    lateinit var installer: InstallManager

    @Parcelize
    private class FragmentStackItem(
        val className: String,
        val arguments: Bundle?,
        val savedState: Fragment.SavedState?,
    ) : Parcelable

    lateinit var cursorOwner: CursorOwner
        private set

    private var onBackPressedCallback: OnBackPressedCallback? = null
    private val fragmentStack = mutableListOf<FragmentStackItem>()

    private var useRail: Boolean = false
    private var useDualPane: Boolean = false
    private var activeNav: NavDestination = NavDestination.APPS
    private var updatesBadgeCount: Int = 0
    private val navItemViews = mutableMapOf<NavDestination, NavItemViews>()

    var selectedPackageName: String? = null
        private set

    private var detailPane: FrameLayout? = null
    private var detailDivider: View? = null
    private var detailEmptyPlaceholder: View? = null
    private var navContainer: LinearLayout? = null

    private val _availableLauncherUpdate = MutableStateFlow<LauncherUpdateChecker.AvailableUpdate?>(null)
    val availableLauncherUpdate: StateFlow<LauncherUpdateChecker.AvailableUpdate?> =
        _availableLauncherUpdate.asStateFlow()

    private val _launcherUpdateDownloading = MutableStateFlow(false)
    val launcherUpdateDownloading: StateFlow<Boolean> = _launcherUpdateDownloading.asStateFlow()

    private val currentFragment: Fragment?
        get() {
            supportFragmentManager.executePendingTransactions()
            return supportFragmentManager.findFragmentById(R.id.main_content)
        }

    @EntryPoint
    @InstallIn(SingletonComponent::class)
    interface CustomUserRepositoryInjector {
        fun settingsRepository(): SettingsRepository
    }

    private fun collectChange() {
        val hiltEntryPoint =
            EntryPointAccessors.fromApplication(this, CustomUserRepositoryInjector::class.java)
        val newSettings = hiltEntryPoint.settingsRepository().get {
            Triple(theme, dynamicTheme, accentColor)
        }
        runBlocking {
            val (theme, dynamicTheme, accentColor) = newSettings.first()
            applyTheme(theme, dynamicTheme, accentColor)
        }
        lifecycleScope.launch {
            newSettings.drop(1).collect { (theme, dynamicTheme, accentColor) ->
                applyTheme(theme, dynamicTheme, accentColor)
                recreate()
            }
        }
    }

    private fun applyTheme(theme: Theme, dynamicTheme: Boolean, accentColor: AccentColor) {
        val configuration = resources.configuration
        // Android-Anything keeps its Studio Grid paper/charcoal palette, defaulting to logo green.
        val darkTheme = configuration.isDarkTheme(theme)
        setTheme(configuration.getThemeRes(theme, false))
        accentColor.themeOverlayRes(darkTheme)?.let { overlayRes ->
            this.theme.applyStyle(overlayRes, true)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        collectChange()
        super.onCreate(savedInstanceState)

        val widthDp = resources.configuration.screenWidthDp
        useRail = widthDp >= RAIL_BREAKPOINT_DP
        useDualPane = widthDp >= DUAL_PANE_BREAKPOINT_DP

        selectedPackageName = savedInstanceState?.getString(STATE_SELECTED_PACKAGE)
        activeNav = savedInstanceState?.getString(STATE_ACTIVE_NAV)?.let {
            runCatching { NavDestination.valueOf(it) }.getOrNull()
        } ?: NavDestination.APPS

        val rootView = buildAdaptiveShell()
        addContentView(
            rootView,
            ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT,
            ),
        )

        requestNotificationPermission(request = notificationPermission::launch)

        supportFragmentManager.addFragmentOnAttachListener { _, _ ->
            hideKeyboard()
        }

        if (savedInstanceState == null) {
            cursorOwner = CursorOwner()
            supportFragmentManager.commit {
                add(cursorOwner, CursorOwner::class.java.name)
            }
        } else {
            cursorOwner =
                supportFragmentManager.findFragmentByTag(CursorOwner::class.java.name) as CursorOwner
        }

        savedInstanceState?.getParcelableArrayListCompat<FragmentStackItem>(STATE_FRAGMENT_STACK)
            ?.let { fragmentStack += it }
        if (savedInstanceState == null) {
            replaceFragment(TabsFragment(), null)
            if ((intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) == 0) {
                handleIntent(intent)
            }
        }

        if (useDualPane) {
            val restoredPkg = selectedPackageName
            if (restoredPkg != null) {
                showDetailInPane(restoredPkg, null)
            } else {
                updateDetailPlaceholderVisibility()
            }
        }

        updateNavSelectionUI()

        @Suppress("DEPRECATION")
        if (
            Build.VERSION.SDK_INT >= Build.VERSION_CODES.R &&
            Build.VERSION.SDK_INT < Build.VERSION_CODES.VANILLA_ICE_CREAM
        ) {
            window.statusBarColor = resources.getColor(android.R.color.transparent, theme)
            window.navigationBarColor = resources.getColor(android.R.color.transparent, theme)
            WindowCompat.setDecorFitsSystemWindows(window, false)
        }

        backHandler()
        checkForLauncherUpdate(force = false)
    }

    internal fun checkForLauncherUpdate(
        force: Boolean,
        onResult: ((LauncherUpdateChecker.CheckResult) -> Unit)? = null,
    ) {
        lifecycleScope.launch {
            val result = LauncherUpdateChecker.check(applicationContext, force = force)
            if (result is LauncherUpdateChecker.CheckResult.UpdateAvailable) {
                _availableLauncherUpdate.value = result.update
            } else if (force && result is LauncherUpdateChecker.CheckResult.UpToDate) {
                _availableLauncherUpdate.value = null
            }
            onResult?.invoke(result)
        }
    }

    internal fun dismissLauncherUpdate() {
        val current = _availableLauncherUpdate.value ?: return
        LauncherUpdateChecker.dismiss(applicationContext, current.tagName)
        _availableLauncherUpdate.value = null
    }

    internal fun installLauncherUpdate(update: LauncherUpdateChecker.AvailableUpdate) {
        if (_launcherUpdateDownloading.value) return
        _launcherUpdateDownloading.value = true
        Toast.makeText(this, R.string.launcher_update_downloading, Toast.LENGTH_SHORT).show()
        lifecycleScope.launch {
            try {
                val cacheFileName = LauncherUpdateChecker.downloadApk(applicationContext, update)
                val installItem = InstallItem(
                    packageName = BuildConfig.APPLICATION_ID.toPackageName(),
                    installFileName = cacheFileName,
                )
                installer install installItem
            } catch (t: Throwable) {
                runCatching {
                    startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(update.htmlUrl)))
                }
                Toast.makeText(
                    this@MainActivity,
                    getString(R.string.launcher_update_failed_FORMAT, t.message ?: t.javaClass.simpleName),
                    Toast.LENGTH_LONG,
                ).show()
            } finally {
                _launcherUpdateDownloading.value = false
            }
        }
    }

    private fun buildAdaptiveShell(): View {
        val surface = StudioThemeUtils.surfaceColor(this)
        val border = StudioThemeUtils.outlineColor(this)
        val contentFrame = object : FrameLayout(this) {
            override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
                // Guard ComposeView/Material3 TopAppBar against UNSPECIFIED (Constraints.Infinity)
                // during LinearLayout multi-pass or freeform window measurements.
                val safeW = if (MeasureSpec.getMode(widthMeasureSpec) == MeasureSpec.UNSPECIFIED) {
                    MeasureSpec.makeMeasureSpec(resources.displayMetrics.widthPixels, MeasureSpec.AT_MOST)
                } else {
                    widthMeasureSpec
                }
                val safeH = if (MeasureSpec.getMode(heightMeasureSpec) == MeasureSpec.UNSPECIFIED) {
                    MeasureSpec.makeMeasureSpec(resources.displayMetrics.heightPixels, MeasureSpec.AT_MOST)
                } else {
                    heightMeasureSpec
                }
                super.onMeasure(safeW, safeH)
            }
        }.apply {
            id = R.id.main_content
            background = BlueprintGridDrawable(this@MainActivity)
        }

        val root = LinearLayout(this).apply {
            id = R.id.main_root_container
            orientation = if (useRail) LinearLayout.HORIZONTAL else LinearLayout.VERTICAL
            isBaselineAligned = false
            setBackgroundColor(surface)
        }

        if (useRail) {
            val rail = buildNavBar(isVertical = true).apply {
                id = R.id.main_nav_rail
            }
            navContainer = rail
            root.addView(rail, LinearLayout.LayoutParams(StudioThemeUtils.dpPx(this, 76), ViewGroup.LayoutParams.MATCH_PARENT))
            root.addView(
                View(this).apply { setBackgroundColor(border) },
                LinearLayout.LayoutParams(StudioThemeUtils.dpPx(this, 1), ViewGroup.LayoutParams.MATCH_PARENT),
            )
            root.addView(
                contentFrame,
                LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f),
            )

            if (useDualPane) {
                val divider = View(this).apply { setBackgroundColor(border) }
                detailDivider = divider
                root.addView(divider, LinearLayout.LayoutParams(StudioThemeUtils.dpPx(this, 1), ViewGroup.LayoutParams.MATCH_PARENT))

                val paneContainer = FrameLayout(this).apply {
                    id = R.id.main_content_container
                    setBackgroundColor(surface)
                }
                val emptyState = buildDetailEmptyState()
                detailEmptyPlaceholder = emptyState
                paneContainer.addView(
                    emptyState,
                    FrameLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.MATCH_PARENT,
                    ),
                )
                val pane = FrameLayout(this).apply {
                    id = R.id.main_detail_pane
                    isVisible = false
                }
                detailPane = pane
                paneContainer.addView(
                    pane,
                    FrameLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.MATCH_PARENT,
                    ),
                )
                root.addView(
                    paneContainer,
                    LinearLayout.LayoutParams(StudioThemeUtils.dpPx(this, 380), ViewGroup.LayoutParams.MATCH_PARENT),
                )
            }

            ViewCompat.setOnApplyWindowInsetsListener(rail) { view, insets ->
                val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars())
                val padV = StudioThemeUtils.dpPx(this, 10)
                view.setPadding(bars.left, bars.top + padV, 0, bars.bottom + padV)
                insets
            }
        } else {
            root.addView(
                contentFrame,
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f),
            )
            root.addView(
                View(this).apply { setBackgroundColor(border) },
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, StudioThemeUtils.dpPx(this, 1)),
            )
            val bottomBar = buildNavBar(isVertical = false).apply {
                id = R.id.main_bottom_nav
            }
            navContainer = bottomBar
            root.addView(
                bottomBar,
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT),
            )
            ViewCompat.setOnApplyWindowInsetsListener(bottomBar) { view, insets ->
                val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars())
                view.setPadding(bars.left, 0, bars.right, bars.bottom)
                insets
            }
        }

        return root
    }

    private fun buildNavBar(isVertical: Boolean): LinearLayout {
        val surface = StudioThemeUtils.surfaceColor(this)
        val archivo = ResourcesCompat.getFont(this, R.font.archivo_variable)
        val geistMono = ResourcesCompat.getFont(this, R.font.geist_mono_variable)
        navItemViews.clear()

        return LinearLayout(this).apply {
            orientation = if (isVertical) LinearLayout.VERTICAL else LinearLayout.HORIZONTAL
            gravity = if (isVertical) Gravity.TOP or Gravity.CENTER_HORIZONTAL else Gravity.CENTER_VERTICAL
            setBackgroundColor(surface)
            if (isVertical) {
                setPadding(0, 10.dp, 0, 10.dp)
            }

            NavDestination.entries.forEach { dest ->
                val itemRoot = FrameLayout(this@MainActivity).apply {
                    id = dest.viewId
                    isClickable = true
                    isFocusable = true
                    setOnClickListener { onNavItemClicked(dest) }
                }

                // Overlay indicator bar so it never shifts the centered icon/label off-center.
                val indicator = View(this@MainActivity)
                val indicatorLp = if (isVertical) {
                    FrameLayout.LayoutParams(3.dp, 28.dp).apply {
                        gravity = Gravity.START or Gravity.CENTER_VERTICAL
                    }
                } else {
                    FrameLayout.LayoutParams(32.dp, 2.dp).apply {
                        gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
                    }
                }
                itemRoot.addView(indicator, indicatorLp)

                val iconWrap = FrameLayout(this@MainActivity)
                val icon = ImageView(this@MainActivity).apply {
                    setImageResource(dest.iconResId)
                    scaleType = ImageView.ScaleType.FIT_CENTER
                }
                iconWrap.addView(
                    icon,
                    FrameLayout.LayoutParams(20.dp, 20.dp).apply { gravity = Gravity.CENTER },
                )

                val badge = TextView(this@MainActivity).apply {
                    typeface = Typeface.create(geistMono, Typeface.BOLD)
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 9f)
                    gravity = Gravity.CENTER
                    setPadding(4.dp, 1.dp, 4.dp, 1.dp)
                    minWidth = 15.dp
                    isVisible = false
                }
                iconWrap.addView(
                    badge,
                    FrameLayout.LayoutParams(
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply {
                        gravity = Gravity.TOP or Gravity.END
                    },
                )

                val label = TextView(this@MainActivity).apply {
                    text = getString(dest.labelResId)
                    typeface = Typeface.create(archivo, Typeface.BOLD)
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, if (isVertical) 9.5f else 9.5f)
                    letterSpacing = 0.01f
                    gravity = Gravity.CENTER_HORIZONTAL
                    textAlignment = View.TEXT_ALIGNMENT_CENTER
                    maxLines = 1
                    ellipsize = TextUtils.TruncateAt.END
                    setPadding(0, 4.dp, 0, 0)
                }

                val contentStack = LinearLayout(this@MainActivity).apply {
                    orientation = LinearLayout.VERTICAL
                    gravity = Gravity.CENTER_HORIZONTAL
                    setPadding(
                        2.dp,
                        10.dp,
                        2.dp,
                        if (isVertical) 10.dp else 8.dp,
                    )
                    addView(
                        iconWrap,
                        LinearLayout.LayoutParams(44.dp, 24.dp).apply {
                            gravity = Gravity.CENTER_HORIZONTAL
                        },
                    )
                    addView(
                        label,
                        LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.MATCH_PARENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ),
                    )
                }
                itemRoot.addView(
                    contentStack,
                    FrameLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply {
                        gravity = Gravity.CENTER
                    },
                )

                navItemViews[dest] = NavItemViews(itemRoot, indicator, icon, label, badge)

                val lp = if (isVertical) {
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply { bottomMargin = 4.dp }
                } else {
                    LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
                }
                addView(itemRoot, lp)
            }
        }
    }

    private fun buildDetailEmptyState(): View {
        val archivo = ResourcesCompat.getFont(this, R.font.archivo_variable)
        val geistMono = ResourcesCompat.getFont(this, R.font.geist_mono_variable)
        val accent = StudioThemeUtils.accentColor(this)
        return LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            background = BlueprintGridDrawable(this@MainActivity)
            setPadding(28.dp, 28.dp, 28.dp, 28.dp)

            addView(
                View(this@MainActivity).apply {
                    setBackgroundColor(accent)
                },
                LinearLayout.LayoutParams(36.dp, 3.dp).apply { bottomMargin = 14.dp },
            )
            addView(
                TextView(this@MainActivity).apply {
                    text = getString(R.string.select_app_to_inspect)
                    typeface = Typeface.create(archivo, Typeface.BOLD)
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 17f)
                    letterSpacing = -0.02f
                    gravity = Gravity.CENTER
                    setTextColor(StudioThemeUtils.textPrimaryColor(this@MainActivity))
                },
            )
            addView(
                TextView(this@MainActivity).apply {
                    text = getString(R.string.select_app_to_inspect_desc)
                    typeface = geistMono
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
                    gravity = Gravity.CENTER
                    setTextColor(StudioThemeUtils.textSecondaryColor(this@MainActivity))
                    setPadding(0, 8.dp, 0, 0)
                },
            )
        }
    }

    private fun onNavItemClicked(dest: NavDestination) {
        activeNav = dest
        updateNavSelectionUI()
        when (dest) {
            NavDestination.APPS -> openPrimaryTab(AppListFragment.Source.APPS)
            NavDestination.UPDATES -> openPrimaryTab(AppListFragment.Source.UPDATES)
            NavDestination.INSTALLED -> openPrimaryTab(AppListFragment.Source.INSTALLED)
            NavDestination.FAVOURITES -> {
                if (currentFragment !is FavouritesFragment) {
                    if (currentFragment !is TabsFragment) {
                        fragmentStack.clear()
                        replaceFragment(TabsFragment(), null)
                        supportFragmentManager.executePendingTransactions()
                    }
                    navigateFavourites()
                }
            }
            NavDestination.SETTINGS -> {
                if (currentFragment !is SettingsFragment) {
                    if (currentFragment !is TabsFragment) {
                        fragmentStack.clear()
                        replaceFragment(TabsFragment(), null)
                        supportFragmentManager.executePendingTransactions()
                    }
                    navigatePreferences()
                }
            }
        }
    }

    private fun openPrimaryTab(source: AppListFragment.Source) {
        val frag = currentFragment
        if (frag is TabsFragment) {
            frag.selectTab(source, smooth = false)
        } else {
            fragmentStack.clear()
            val tabs = TabsFragment()
            replaceFragment(tabs, false)
            supportFragmentManager.executePendingTransactions()
            tabs.selectTab(source, smooth = false)
            backHandler()
        }
    }

    internal fun onPrimaryTabSelected(source: AppListFragment.Source) {
        activeNav = when (source) {
            AppListFragment.Source.APPS -> NavDestination.APPS
            AppListFragment.Source.UPDATES -> NavDestination.UPDATES
            AppListFragment.Source.INSTALLED -> NavDestination.INSTALLED
        }
        updateNavSelectionUI()
    }

    internal fun setUpdatesBadgeCount(count: Int) {
        updatesBadgeCount = count
        updateNavSelectionUI()
    }

    private fun updateNavSelectionUI() {
        val isDark = StudioThemeUtils.isDarkSurface(this)
        val accent = StudioThemeUtils.accentColor(this)
        val muted = StudioThemeUtils.textSecondaryColor(this)
        val updColor = StudioThemeUtils.statusUpdateColor(this)

        navItemViews.forEach { (dest, views) ->
            val selected = dest == activeNav
            views.indicator.setBackgroundColor(if (selected) accent else Color.TRANSPARENT)
            views.icon.imageTintList = ColorStateList.valueOf(if (selected) accent else muted)
            views.label.setTextColor(if (selected) accent else muted)
            views.root.setBackgroundColor(
                if (selected) {
                    AppAccentColors.withAlpha(accent, if (isDark) 30 else 18)
                } else {
                    Color.TRANSPARENT
                },
            )

            if (dest == NavDestination.UPDATES && updatesBadgeCount > 0) {
                views.badge.isVisible = true
                views.badge.text = updatesBadgeCount.toString()
                views.badge.setTextColor(if (isDark) Color.BLACK else Color.WHITE)
                views.badge.background = StudioThemeUtils.makeSharpRect(
                    context = this,
                    fillColor = updColor,
                    strokeColor = Color.TRANSPARENT,
                    strokeWidthDp = 0f,
                    radiusDp = 2f,
                )
            } else {
                views.badge.isVisible = false
            }
        }
    }

    internal fun isInDetailPane(fragment: Fragment): Boolean =
        useDualPane && fragment.id == R.id.main_detail_pane

    internal fun clearDetailPane() {
        selectedPackageName = null
        (currentFragment as? TabsFragment)?.setSelectedPackage(null)
        if (useDualPane) {
            supportFragmentManager.findFragmentById(R.id.main_detail_pane)?.let { existing ->
                supportFragmentManager.commit { remove(existing) }
            }
            updateDetailPlaceholderVisibility()
        }
    }

    private fun showDetailInPane(packageName: String, repoAddress: String?) {
        selectedPackageName = packageName
        (currentFragment as? TabsFragment)?.setSelectedPackage(packageName)
        detailPane?.isVisible = true
        detailEmptyPlaceholder?.isVisible = false
        supportFragmentManager.commit {
            setReorderingAllowed(true)
            replace(R.id.main_detail_pane, AppDetailFragment(packageName, repoAddress))
        }
    }

    private fun updateDetailPlaceholderVisibility() {
        val hasDetail = selectedPackageName != null
        detailPane?.isVisible = hasDetail
        detailEmptyPlaceholder?.isVisible = !hasDetail
    }

    override fun onDestroy() {
        super.onDestroy()
        onBackPressedCallback = null
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putParcelableArrayList(STATE_FRAGMENT_STACK, ArrayList(fragmentStack))
        outState.putString(STATE_SELECTED_PACKAGE, selectedPackageName)
        outState.putString(STATE_ACTIVE_NAV, activeNav.name)
    }

    private fun backHandler() {
        if (onBackPressedCallback == null) {
            onBackPressedCallback = object : OnBackPressedCallback(enabled = false) {
                override fun handleOnBackPressed() {
                    hideKeyboard()
                    popFragment()
                }
            }
            onBackPressedDispatcher.addCallback(
                this,
                onBackPressedCallback!!,
            )
        }
        onBackPressedCallback?.isEnabled = fragmentStack.isNotEmpty()
    }

    private fun replaceFragment(fragment: Fragment, open: Boolean?) {
        if (open != null) {
            currentFragment?.view?.translationZ =
                (if (open) Int.MIN_VALUE else Int.MAX_VALUE).toFloat()
        }
        supportFragmentManager.commit {
            if (open != null) {
                setCustomAnimations(
                    if (open) R.animator.slide_in else 0,
                    if (open) R.animator.slide_in_keep else R.animator.slide_out,
                )
            }
            setReorderingAllowed(true)
            replace(R.id.main_content, fragment)
        }
    }

    private fun pushFragment(fragment: Fragment) {
        currentFragment?.let {
            fragmentStack.add(
                FragmentStackItem(
                    it::class.java.name,
                    it.arguments,
                    supportFragmentManager.saveFragmentInstanceState(it),
                ),
            )
        }
        replaceFragment(fragment, true)
        backHandler()
        checkForLauncherUpdate(force = false)
    }

    internal fun checkForLauncherUpdate(
        force: Boolean,
        onResult: ((LauncherUpdateChecker.CheckResult) -> Unit)? = null,
    ) {
        lifecycleScope.launch {
            val result = LauncherUpdateChecker.check(applicationContext, force = force)
            if (result is LauncherUpdateChecker.CheckResult.UpdateAvailable) {
                _availableLauncherUpdate.value = result.update
            } else if (force && result is LauncherUpdateChecker.CheckResult.UpToDate) {
                _availableLauncherUpdate.value = null
            }
            onResult?.invoke(result)
        }
    }

    internal fun dismissLauncherUpdate() {
        val current = _availableLauncherUpdate.value ?: return
        LauncherUpdateChecker.dismiss(applicationContext, current.tagName)
        _availableLauncherUpdate.value = null
    }

    internal fun installLauncherUpdate(update: LauncherUpdateChecker.AvailableUpdate) {
        if (_launcherUpdateDownloading.value) return
        _launcherUpdateDownloading.value = true
        Toast.makeText(this, R.string.launcher_update_downloading, Toast.LENGTH_SHORT).show()
        lifecycleScope.launch {
            try {
                val cacheFileName = LauncherUpdateChecker.downloadApk(applicationContext, update)
                val installItem = InstallItem(
                    packageName = BuildConfig.APPLICATION_ID.toPackageName(),
                    installFileName = cacheFileName,
                )
                installer install installItem
            } catch (t: Throwable) {
                runCatching {
                    startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(update.htmlUrl)))
                }
                Toast.makeText(
                    this@MainActivity,
                    getString(R.string.launcher_update_failed_FORMAT, t.message ?: t.javaClass.simpleName),
                    Toast.LENGTH_LONG,
                ).show()
            } finally {
                _launcherUpdateDownloading.value = false
            }
        }
    }

    private fun popFragment(): Boolean {
        return fragmentStack.isNotEmpty() && run {
            val stackItem = fragmentStack.removeAt(fragmentStack.size - 1)
            val fragment = Class.forName(stackItem.className).newInstance() as Fragment
            stackItem.arguments?.let(fragment::setArguments)
            stackItem.savedState?.let(fragment::setInitialSavedState)
            replaceFragment(fragment, false)
            backHandler()
            true
        }
    }

    private fun hideKeyboard() {
        inputManager?.hideSoftInputFromWindow((currentFocus ?: window.decorView).windowToken, 0)
    }

    internal fun onToolbarCreated(toolbar: Toolbar) {
        if (fragmentStack.isNotEmpty()) {
            toolbar.navigationIcon = toolbar.context.homeAsUp
            toolbar.setNavigationOnClickListener { onBackPressedDispatcher.onBackPressed() }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleIntent(intent)
    }

    private fun handleIntent(intent: Intent?) {
        when (intent?.action) {
            ACTION_UPDATES -> {
                navigateToTabsFragment()
                val tabsFragment = currentFragment as TabsFragment
                tabsFragment.selectUpdates()
                backHandler()
            }

            ACTION_INSTALL -> {
                val packageName = intent.getInstallPackageName
                if (!packageName.isNullOrEmpty()) {
                    navigateProduct(packageName)
                    val cacheFile = intent.getStringExtra(EXTRA_CACHE_FILE_NAME) ?: return
                    val installItem = InstallItem(
                        packageName = packageName.toPackageName(),
                        installFileName = cacheFile,
                    )
                    lifecycleScope.launch { installer install installItem }
                }
            }

            Intent.ACTION_VIEW -> {
                when (val deeplink = intent.deeplinkType()) {
                    is DeeplinkType.AppDetail -> {
                        val fragment = currentFragment
                        if (fragment !is AppDetailFragment) {
                            navigateProduct(deeplink.packageName, deeplink.repoAddress)
                        }
                    }

                    is DeeplinkType.AppSearch -> {
                        doSearchInTabsFragment(deeplink.query)
                    }

                    is DeeplinkType.AddRepository -> {
                        navigateAddRepository(repoAddress = deeplink.address)
                    }

                    null -> {}
                }
            }

            Intent.ACTION_SHOW_APP_INFO -> {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
                    val packageName = intent.getStringExtra(Intent.EXTRA_PACKAGE_NAME)

                    if (packageName != null && currentFragment !is AppDetailFragment) {
                        navigateProduct(packageName)
                    }
                }
            }
        }
    }

    private fun navigateToTabsFragment() {
        if (currentFragment !is TabsFragment) {
            fragmentStack.clear()
            replaceFragment(TabsFragment(), true)
        }
    }

    fun doSearchInTabsFragment(query: String) {
        navigateToTabsFragment()
        val tabsFragment = currentFragment as TabsFragment
        tabsFragment.activateSearch(query)
    }

    fun navigateFavourites() {
        activeNav = NavDestination.FAVOURITES
        updateNavSelectionUI()
        pushFragment(FavouritesFragment())
    }

    fun navigateProduct(packageName: String, repoAddress: String? = null) {
        selectedPackageName = packageName
        if (useDualPane) {
            showDetailInPane(packageName, repoAddress)
        } else {
            pushFragment(AppDetailFragment(packageName, repoAddress))
        }
    }

    fun navigateRepositories() {
        activeNav = NavDestination.SETTINGS
        updateNavSelectionUI()
        pushFragment(RepositoriesFragment())
    }

    fun navigatePreferences() {
        activeNav = NavDestination.SETTINGS
        updateNavSelectionUI()
        pushFragment(SettingsFragment.newInstance())
    }
    fun navigateCredits() = pushFragment(CreditsFragment())
    fun navigateAddRepository(repoAddress: String? = null) =
        pushFragment(EditRepositoryFragment(null, repoAddress))

    fun navigateRepository(repositoryId: Long) =
        pushFragment(RepositoryFragment(repositoryId))

    fun navigateEditRepository(repositoryId: Long) =
        pushFragment(EditRepositoryFragment(repositoryId, null))
}

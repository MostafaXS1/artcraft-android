package com.anything.launcher.compose.settings

import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.core.net.toUri
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.anything.launcher.BuildConfig
import com.anything.launcher.MainActivity
import com.anything.launcher.R
import com.anything.launcher.updater.LauncherUpdateChecker
import com.anything.launcher.compose.components.BackButton
import com.anything.launcher.compose.settings.SettingsViewModel.Companion.cleanUpIntervals
import com.anything.launcher.compose.settings.SettingsViewModel.Companion.localeCodesList
import com.anything.launcher.compose.settings.components.AccentColorSettingItem
import com.anything.launcher.compose.settings.components.ActionSettingItem
import com.anything.launcher.compose.settings.components.CustomButtonsSettingItem
import com.anything.launcher.compose.settings.components.SelectionSettingItem
import com.anything.launcher.compose.settings.components.SettingHeader
import com.anything.launcher.compose.settings.components.SwitchSettingItem
import com.anything.launcher.compose.settings.components.TextInputSettingItem
import com.anything.launcher.compose.settings.components.WarningBanner
import com.anything.launcher.datastore.model.AccentColor
import com.anything.launcher.datastore.model.AutoSync
import com.anything.launcher.datastore.model.InstallerType
import com.anything.launcher.datastore.model.LegacyInstallerComponent
import com.anything.launcher.datastore.model.ProxyType
import com.anything.launcher.datastore.model.Theme
import com.anything.launcher.utility.common.SdkCheck
import com.anything.launcher.utility.common.extension.getPackageInfoCompat
import com.anything.launcher.utility.common.extension.openLink
import com.anything.launcher.utility.common.isIgnoreBatteryEnabled
import com.anything.launcher.utility.common.requestBatteryFreedom
import java.util.*
import kotlin.time.Duration

private const val BACKUP_MIME_TYPE = "application/json"
private const val SETTINGS_BACKUP_NAME = "artcraft_settings"
private const val REPO_BACKUP_NAME = "artcraft_repos"
private const val CUSTOM_BUTTONS_BACKUP_NAME = "custom_buttons"

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(
    viewModel: SettingsViewModel,
    onBackClick: () -> Unit,
    onNavigateToRepos: () -> Unit,
    onNavigateToCredits: () -> Unit,
) {
    val context = LocalContext.current
    val settings by viewModel.settings.collectAsStateWithLifecycle()
    val customButtons by viewModel.customButtons.collectAsStateWithLifecycle()
    val isBackgroundAllowed by viewModel.isBackgroundAllowed.collectAsStateWithLifecycle()

    LaunchedEffect(Unit) {
        viewModel.updateBackgroundAccessState(context.isIgnoreBatteryEnabled())
    }

    val exportSettingsLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.CreateDocument(BACKUP_MIME_TYPE),
    ) { uri -> uri?.let { viewModel.exportSettings(it) } }

    val importSettingsLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.OpenDocument(),
    ) { uri ->
        if (uri != null) {
            viewModel.importSettings(uri)
        } else {
            viewModel.showSnackbar(R.string.file_format_error_DESC)
        }
    }

    val exportReposLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.CreateDocument(BACKUP_MIME_TYPE),
    ) { uri -> uri?.let { viewModel.exportRepos(it) } }

    val importReposLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.OpenDocument(),
    ) { uri ->
        if (uri != null) {
            viewModel.importRepos(uri)
        } else {
            viewModel.showSnackbar(R.string.file_format_error_DESC)
        }
    }

    val exportCustomButtonsLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.CreateDocument(BACKUP_MIME_TYPE),
    ) { uri -> uri?.let { viewModel.exportCustomButtons(it) } }

    val importCustomButtonsLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.OpenDocument(),
    ) { uri ->
        if (uri != null) {
            viewModel.importCustomButtons(uri)
        } else {
            viewModel.showSnackbar(R.string.file_format_error_DESC)
        }
    }

    Scaffold(
        modifier = Modifier.fillMaxSize(),
        topBar = {
            TopAppBar(
                modifier = Modifier.fillMaxWidth(),
                title = { Text(text = stringResource(R.string.settings)) },
                navigationIcon = { BackButton(onBackClick) },
            )
        },
        snackbarHost = { SnackbarHost(viewModel.snackbarHostState) },
    ) { contentPadding ->
        LazyColumn(
            modifier = Modifier
                .fillMaxSize()
                .padding(contentPadding),
        ) {
            if (!isBackgroundAllowed && settings.autoSync != AutoSync.NEVER) {
                item {
                    WarningBanner(
                        title = stringResource(R.string.require_background_access),
                        description = stringResource(R.string.require_background_access_DESC),
                        onClick = {
                            context.requestBatteryFreedom()
                            viewModel.updateBackgroundAccessState(context.isIgnoreBatteryEnabled())
                        },
                    )
                }
            }

            item { SettingHeader(title = stringResource(R.string.prefs_personalization)) }

            item {
                LanguageSetting(
                    selectedLanguage = settings.language,
                    onLanguageSelected = viewModel::setLanguage,
                )
            }

            item {
                ThemeSetting(
                    selectedTheme = settings.theme,
                    onThemeSelected = viewModel::setTheme,
                )
            }

            item {
                AccentColorSettingItem(
                    title = stringResource(R.string.accent_color),
                    dialogTitle = stringResource(R.string.accent_colors),
                    selectedValue = settings.accentColor,
                    values = AccentColor.entries,
                    onValueSelected = viewModel::setAccentColor,
                    valueToString = { accent -> accentColorLabel(accent) },
                )
            }

            item {
                SwitchSettingItem(
                    title = stringResource(R.string.home_screen_swiping),
                    description = stringResource(R.string.home_screen_swiping_DESC),
                    checked = settings.homeScreenSwiping,
                    onCheckedChange = viewModel::setHomeScreenSwiping,
                )
            }

            item { SettingHeader(title = stringResource(R.string.updates)) }

            item {
                SwitchSettingItem(
                    title = stringResource(R.string.auto_update),
                    description = stringResource(R.string.auto_update_apps),
                    checked = settings.autoUpdate,
                    onCheckedChange = viewModel::setAutoUpdate,
                )
            }

            item {
                SwitchSettingItem(
                    title = stringResource(R.string.notify_about_updates),
                    description = stringResource(R.string.notify_about_updates_summary),
                    checked = settings.notifyUpdate,
                    onCheckedChange = viewModel::setNotifyUpdates,
                )
            }

            item {
                SwitchSettingItem(
                    title = stringResource(R.string.unstable_updates),
                    description = stringResource(R.string.unstable_updates_summary),
                    checked = settings.unstableUpdate,
                    onCheckedChange = viewModel::setUnstableUpdates,
                )
            }

            item {
                SwitchSettingItem(
                    title = stringResource(R.string.incompatible_versions),
                    description = stringResource(R.string.incompatible_versions_summary),
                    checked = settings.incompatibleVersions,
                    onCheckedChange = viewModel::setIncompatibleUpdates,
                )
            }

            item {
                SwitchSettingItem(
                    title = stringResource(R.string.ignore_signature),
                    description = stringResource(R.string.ignore_signature_summary),
                    checked = settings.ignoreSignature,
                    onCheckedChange = viewModel::setIgnoreSignature,
                )
            }

            item { SettingHeader(title = stringResource(R.string.sync_repositories)) }

            item {
                AutoSyncSetting(
                    selectedAutoSync = settings.autoSync,
                    onAutoSyncSelected = viewModel::setAutoSync,
                )
            }

            item {
                CleanUpIntervalSetting(
                    selectedInterval = settings.cleanUpInterval,
                    onIntervalSelected = viewModel::setCleanUpInterval,
                )
            }

            if (settings.cleanUpInterval == Duration.INFINITE) {
                item {
                    ActionSettingItem(
                        title = stringResource(R.string.force_clean_up),
                        description = stringResource(R.string.force_clean_up_DESC),
                        onClick = { viewModel.forceCleanup(context) },
                    )
                }
            }

            item { SettingHeader(title = stringResource(R.string.install_types)) }

            item {
                InstallerTypeSetting(
                    selectedInstaller = settings.installerType,
                    onInstallerSelected = { viewModel.setInstaller(context, it) },
                )
            }

            if (settings.installerType == InstallerType.LEGACY) {
                item {
                    LegacyInstallerComponentSetting(
                        selectedComponent = settings.legacyInstallerComponent,
                        onComponentSelected = viewModel::setLegacyInstallerComponent,
                    )
                }
            }

            if (settings.installerType != InstallerType.LEGACY) {
                item {
                    SwitchSettingItem(
                        title = stringResource(R.string.delete_apk_on_install),
                        description = stringResource(R.string.delete_apk_on_install_summary),
                        checked = settings.deleteApkOnInstall,
                        onCheckedChange = viewModel::setDeleteApkOnInstall,
                    )
                }
            }

            item { SettingHeader(title = stringResource(R.string.proxy)) }

            item {
                ProxyTypeSetting(
                    selectedProxyType = settings.proxy.type,
                    onProxyTypeSelected = viewModel::setProxyType,
                )
            }

            if (settings.proxy.type != ProxyType.DIRECT) {
                item {
                    TextInputSettingItem(
                        title = stringResource(R.string.proxy_host),
                        value = settings.proxy.host,
                        onValueChange = viewModel::setProxyHost,
                    )
                }

                item {
                    TextInputSettingItem(
                        title = stringResource(R.string.proxy_port),
                        value = settings.proxy.port.toString(),
                        onValueChange = viewModel::setProxyPort,
                    )
                }
            }

            item { SettingHeader(title = stringResource(R.string.advanced)) }

            item {
                ActionSettingItem(
                    title = stringResource(R.string.manage_repositories),
                    description = stringResource(R.string.manage_repositories_desc),
                    onClick = onNavigateToRepos,
                )
            }

            item { SettingHeader(title = stringResource(R.string.import_export)) }

            item {
                ActionSettingItem(
                    title = stringResource(R.string.import_settings_title),
                    description = stringResource(R.string.import_settings_DESC),
                    onClick = { importSettingsLauncher.launch(arrayOf(BACKUP_MIME_TYPE)) },
                )
            }

            item {
                ActionSettingItem(
                    title = stringResource(R.string.export_settings_title),
                    description = stringResource(R.string.export_settings_DESC),
                    onClick = { exportSettingsLauncher.launch(SETTINGS_BACKUP_NAME) },
                )
            }

            item {
                ActionSettingItem(
                    title = stringResource(R.string.import_repos_title),
                    description = stringResource(R.string.import_repos_DESC),
                    onClick = { importReposLauncher.launch(arrayOf(BACKUP_MIME_TYPE)) },
                )
            }

            item {
                ActionSettingItem(
                    title = stringResource(R.string.export_repos_title),
                    description = stringResource(R.string.export_repos_DESC),
                    onClick = { exportReposLauncher.launch(REPO_BACKUP_NAME) },
                )
            }

            item { SettingHeader(title = stringResource(R.string.custom_buttons_section)) }

            item {
                CustomButtonsSettingItem(
                    buttons = customButtons,
                    onAddButton = viewModel::addCustomButton,
                    onUpdateButton = viewModel::updateCustomButton,
                    onRemoveButton = viewModel::removeCustomButton,
                    onExport = { exportCustomButtonsLauncher.launch(CUSTOM_BUTTONS_BACKUP_NAME) },
                    onImport = { importCustomButtonsLauncher.launch(arrayOf(BACKUP_MIME_TYPE)) },
                )
            }

            item { SettingHeader(title = stringResource(R.string.credits)) }

            item {
                val currentVersion = remember {
                    context.packageManager
                        .getPackageInfoCompat(context.packageName)!!
                        .versionName
                        .orEmpty()
                }
                val hostActivity = context as? MainActivity
                val availableUpdate by (hostActivity?.availableLauncherUpdate
                    ?: remember { kotlinx.coroutines.flow.MutableStateFlow<LauncherUpdateChecker.AvailableUpdate?>(null) })
                    .collectAsStateWithLifecycle()
                val isDownloadingUpdate by (hostActivity?.launcherUpdateDownloading
                    ?: remember { kotlinx.coroutines.flow.MutableStateFlow(false) })
                    .collectAsStateWithLifecycle()
                var isCheckingUpdate by remember { mutableStateOf(false) }

                val description = when {
                    isDownloadingUpdate -> stringResource(R.string.launcher_update_downloading)
                    isCheckingUpdate -> stringResource(R.string.launcher_update_checking)
                    availableUpdate != null -> stringResource(
                        R.string.launcher_update_ready_summary_FORMAT,
                        availableUpdate!!.versionLabel,
                    )
                    else -> stringResource(
                        R.string.launcher_update_current_FORMAT,
                        BuildConfig.BUILDER_VERSION,
                        currentVersion,
                    )
                }

                ActionSettingItem(
                    title = stringResource(R.string.launcher_update_check),
                    description = description,
                    onClick = {
                        val pending = availableUpdate
                        if (pending != null) {
                            hostActivity?.installLauncherUpdate(pending)
                        } else if (!isCheckingUpdate && hostActivity != null) {
                            isCheckingUpdate = true
                            hostActivity.checkForLauncherUpdate(force = true) { result ->
                                isCheckingUpdate = false
                                when (result) {
                                    is LauncherUpdateChecker.CheckResult.UpdateAvailable -> {
                                        hostActivity.installLauncherUpdate(result.update)
                                    }
                                    is LauncherUpdateChecker.CheckResult.UpToDate -> {
                                        viewModel.showSnackbar(
                                            context.getString(
                                                R.string.launcher_update_up_to_date_FORMAT,
                                                result.currentVersion,
                                            ),
                                        )
                                    }
                                    is LauncherUpdateChecker.CheckResult.Failed -> {
                                        viewModel.showSnackbar(
                                            context.getString(
                                                R.string.launcher_update_failed_FORMAT,
                                                result.message,
                                            ),
                                        )
                                    }
                                }
                            }
                        }
                    },
                )
            }

            item {
                val currentVersion = remember {
                    context.packageManager
                        .getPackageInfoCompat(context.packageName)!!
                        .versionName
                        .orEmpty()
                }
                ActionSettingItem(
                    title = stringResource(R.string.credits_and_licenses),
                    description = "${stringResource(R.string.credits_attribution_summary)} · v$currentVersion",
                    onClick = onNavigateToCredits,
                )
            }
        }
    }
}

@Composable
private fun LanguageSetting(
    selectedLanguage: String,
    onLanguageSelected: (String) -> Unit,
) {
    val context = LocalContext.current
    SelectionSettingItem(
        title = stringResource(R.string.prefs_language_title),
        selectedValue = selectedLanguage,
        values = localeCodesList,
        onValueSelected = onLanguageSelected,
        valueToString = { code ->
            context.translateLocale(context.getLocaleOfCode(code))
        },
    )
}

@Composable
private fun ThemeSetting(
    selectedTheme: Theme,
    onThemeSelected: (Theme) -> Unit,
) {
    SelectionSettingItem(
        title = stringResource(R.string.theme),
        dialogTitle = stringResource(R.string.themes),
        selectedValue = selectedTheme,
        values = Theme.entries,
        onValueSelected = onThemeSelected,
        valueToString = { theme ->
            when (theme) {
                Theme.SYSTEM -> stringResource(R.string.system)
                Theme.SYSTEM_BLACK -> "${stringResource(R.string.system)} ${stringResource(R.string.amoled)}"
                Theme.LIGHT -> stringResource(R.string.light)
                Theme.DARK -> stringResource(R.string.dark)
                Theme.AMOLED -> stringResource(R.string.amoled)
            }
        },
    )
}

@Composable
private fun accentColorLabel(accentColor: AccentColor): String = stringResource(
    when (accentColor) {
        AccentColor.GREEN -> R.string.accent_green
        AccentColor.BLUE -> R.string.accent_blue
        AccentColor.VIOLET -> R.string.accent_violet
        AccentColor.TEAL -> R.string.accent_teal
        AccentColor.AMBER -> R.string.accent_amber
        AccentColor.ROSE -> R.string.accent_rose
        AccentColor.CRIMSON -> R.string.accent_crimson
    },
)

@Composable
private fun AutoSyncSetting(
    selectedAutoSync: AutoSync,
    onAutoSyncSelected: (AutoSync) -> Unit,
) {
    SelectionSettingItem(
        title = stringResource(R.string.sync_repositories_automatically),
        selectedValue = selectedAutoSync,
        values = AutoSync.entries,
        onValueSelected = onAutoSyncSelected,
        valueToString = { autoSync ->
            when (autoSync) {
                AutoSync.NEVER -> stringResource(R.string.never)
                AutoSync.WIFI_ONLY -> stringResource(R.string.only_on_wifi)
                AutoSync.WIFI_PLUGGED_IN -> stringResource(R.string.only_on_wifi_with_charging)
                AutoSync.ALWAYS -> stringResource(R.string.always)
            }
        },
    )
}

@Composable
private fun CleanUpIntervalSetting(
    selectedInterval: Duration,
    onIntervalSelected: (Duration) -> Unit,
) {
    SelectionSettingItem(
        title = stringResource(R.string.cleanup_title),
        selectedValue = selectedInterval,
        values = cleanUpIntervals,
        onValueSelected = onIntervalSelected,
        valueToString = { duration -> duration.toDisplayString() },
    )
}

@Composable
private fun InstallerTypeSetting(
    selectedInstaller: InstallerType,
    onInstallerSelected: (InstallerType) -> Unit,
) {
    SelectionSettingItem(
        title = stringResource(R.string.installer),
        selectedValue = selectedInstaller,
        values = InstallerType.entries,
        onValueSelected = onInstallerSelected,
        valueToString = { installer ->
            when (installer) {
                InstallerType.LEGACY -> stringResource(R.string.legacy_installer)
                InstallerType.SESSION -> stringResource(R.string.session_installer)
                InstallerType.SHIZUKU -> stringResource(R.string.shizuku_installer)
                InstallerType.ROOT -> stringResource(R.string.root_installer)
            }
        },
    )
}

@Composable
private fun LegacyInstallerComponentSetting(
    selectedComponent: LegacyInstallerComponent?,
    onComponentSelected: (LegacyInstallerComponent?) -> Unit,
) {
    val context = LocalContext.current
    val installerOptions = remember { context.getInstallerOptions() }

    SelectionSettingItem(
        title = stringResource(R.string.legacyInstallerComponent),
        selectedValue = selectedComponent ?: LegacyInstallerComponent.Unspecified,
        values = installerOptions,
        onValueSelected = onComponentSelected,
        valueToString = { component ->
            when (component) {
                is LegacyInstallerComponent.Component -> {
                    val appLabel = runCatching {
                        val info = context.packageManager.getApplicationInfo(component.clazz, 0)
                        context.packageManager.getApplicationLabel(info).toString()
                    }.getOrElse { component.clazz }
                    "$appLabel (${component.activity})"
                }

                LegacyInstallerComponent.Unspecified -> stringResource(R.string.unspecified)
                LegacyInstallerComponent.AlwaysChoose -> stringResource(R.string.always_choose)
            }
        },
    )
}

@Composable
private fun ProxyTypeSetting(
    selectedProxyType: ProxyType,
    onProxyTypeSelected: (ProxyType) -> Unit,
) {
    SelectionSettingItem(
        title = stringResource(R.string.proxy_type),
        selectedValue = selectedProxyType,
        values = ProxyType.entries,
        onValueSelected = onProxyTypeSelected,
        valueToString = { proxyType ->
            when (proxyType) {
                ProxyType.DIRECT -> stringResource(R.string.no_proxy)
                ProxyType.HTTP -> stringResource(R.string.http_proxy)
                ProxyType.SOCKS -> stringResource(R.string.socks_proxy)
            }
        },
    )
}

@Composable
private fun Duration.toDisplayString(): String {
    if (this == Duration.INFINITE) return stringResource(R.string.never)
    val hours = inWholeHours.toInt()
    return if (hours >= 24) {
        val days = inWholeDays.toInt()
        pluralStringResource(R.plurals.days, days, days)
    } else {
        pluralStringResource(R.plurals.hours, hours, hours)
    }
}

@Suppress("DEPRECATION")
private fun Context.getInstallerOptions(): List<LegacyInstallerComponent> {
    val intent = Intent(Intent.ACTION_INSTALL_PACKAGE).apply {
        setDataAndType("content://".toUri(), "application/vnd.android.package-archive")
    }
    val activities = packageManager.queryIntentActivities(intent, PackageManager.MATCH_DEFAULT_ONLY)
    return listOf(
        LegacyInstallerComponent.Unspecified,
        LegacyInstallerComponent.AlwaysChoose,
    ) + activities.map {
        LegacyInstallerComponent.Component(
            clazz = it.activityInfo.packageName,
            activity = it.activityInfo.name,
        )
    }
}

@Suppress("DEPRECATION")
private fun Context.getLocaleOfCode(localeCode: String): Locale? = when {
    localeCode.isEmpty() -> if (SdkCheck.isNougat) {
        resources.configuration.locales[0]
    } else {
        resources.configuration.locale
    }

    localeCode.contains("-r") -> Locale(localeCode.substring(0, 2), localeCode.substring(4))
    localeCode.contains("_") -> Locale(localeCode.substring(0, 2), localeCode.substring(3))
    localeCode == "system" -> null
    else -> Locale(localeCode)
}

private fun Context.translateLocale(locale: Locale?): String {
    val country = locale?.getDisplayCountry(locale)
    val language = locale?.getDisplayLanguage(locale)
    return if (locale != null) {
        val capitalizedLanguage = language?.replaceFirstChar { it.uppercase(Locale.getDefault()) }
        val countrySuffix = if (country?.isNotEmpty() == true && country.compareTo(
                language.toString(),
                ignoreCase = true,
            ) != 0
        ) {
            "($country)"
        } else {
            ""
        }
        "$capitalizedLanguage$countrySuffix"
    } else {
        getString(R.string.system)
    }
}

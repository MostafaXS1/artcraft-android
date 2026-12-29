package com.anything.launcher.ui.appDetail

import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PermissionGroupInfo
import android.content.pm.PermissionInfo
import android.content.res.ColorStateList
import android.content.res.Resources
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Typeface
import android.net.Uri
import android.os.Parcelable
import android.text.SpannableStringBuilder
import android.text.method.LinkMovementMethod
import android.text.style.RelativeSizeSpan
import android.text.style.ReplacementSpan
import android.text.style.TypefaceSpan
import android.view.Gravity
import android.view.LayoutInflater
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.PopupWindow
import android.widget.TextSwitcher
import android.widget.TextView
import androidx.annotation.DrawableRes
import androidx.annotation.StringRes
import androidx.core.graphics.createBitmap
import androidx.core.content.res.ResourcesCompat
import androidx.core.graphics.drawable.toDrawable
import androidx.core.net.toUri
import androidx.core.text.bold
import androidx.core.text.buildSpannedString
import androidx.core.view.isGone
import androidx.core.view.isVisible
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.LinearLayoutManager.HORIZONTAL
import androidx.recyclerview.widget.RecyclerView
import coil3.load
import com.google.android.material.button.MaterialButton
import com.google.android.material.divider.MaterialDivider
import com.google.android.material.imageview.ShapeableImageView
import com.google.android.material.materialswitch.MaterialSwitch
import com.google.android.material.progressindicator.LinearProgressIndicator
import com.google.android.material.snackbar.Snackbar
import com.anything.launcher.R
import com.anything.launcher.ui.appList.AppAccentColors
import com.anything.launcher.ui.appList.AppIconResources
import com.anything.launcher.ui.studio.StudioThemeUtils
import com.anything.launcher.content.ProductPreferences
import com.anything.launcher.data.local.model.RBLog
import com.anything.launcher.data.local.model.Reproducible
import com.anything.launcher.data.local.model.toReproducible
import com.anything.launcher.datastore.model.CustomButton
import com.anything.launcher.model.InstalledItem
import com.anything.launcher.model.Product
import com.anything.launcher.model.ProductPreference
import com.anything.launcher.model.Release
import com.anything.launcher.model.Repository
import com.anything.launcher.model.findSuggested
import com.anything.launcher.network.DataSize
import com.anything.launcher.network.percentBy
import com.anything.launcher.utility.PackageItemResolver
import com.anything.launcher.utility.common.extension.authentication
import com.anything.launcher.utility.common.extension.copyToClipboard
import com.anything.launcher.utility.common.extension.corneredBackground
import com.anything.launcher.utility.common.extension.dp
import com.anything.launcher.utility.common.extension.dpToPx
import com.anything.launcher.utility.common.extension.getColorFromAttr
import com.anything.launcher.utility.common.extension.getDrawableCompat
import com.anything.launcher.utility.common.extension.getMutatedIcon
import com.anything.launcher.utility.common.extension.inflate
import com.anything.launcher.utility.common.extension.open
import com.anything.launcher.utility.common.extension.setTextSizeScaled
import com.anything.launcher.utility.common.formatDate
import com.anything.launcher.utility.common.nullIfEmpty
import com.anything.launcher.utility.common.sdkName
import com.anything.launcher.utility.extension.android.Android
import com.anything.launcher.utility.extension.resources.TypefaceExtra
import com.anything.launcher.utility.extension.resources.sizeScaled
import com.anything.launcher.utility.text.formatHtml
import com.anything.launcher.widget.StableRecyclerAdapter
import java.util.*
import kotlin.math.PI
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlinx.parcelize.Parcelize
import com.google.android.material.R as MaterialR
import com.anything.launcher.R.drawable as drawableRes
import com.anything.launcher.R.string as stringRes

class AppDetailAdapter(private val callbacks: Callbacks) :
    StableRecyclerAdapter<AppDetailAdapter.ViewType, RecyclerView.ViewHolder>() {

    companion object {
        private const val MAX_RELEASE_ITEMS = 5
        private const val RB_DEFINITION_URL = "https://reproducible-builds.org/docs/definition/"
    }

    interface Callbacks {
        fun onActionClick(action: Action)
        fun onFavouriteClicked()
        fun onPreferenceChanged(preference: ProductPreference)
        fun onPermissionsClick(group: String?, permissions: List<String>)
        fun onScreenshotClick(position: Int)
        fun onVideoClick(url: String)
        fun onReleaseClick(release: Release)
        fun onRequestAddRepository(address: String)
        fun onUriClick(uri: Uri, shouldConfirm: Boolean): Boolean
        fun onCustomButtonClick(url: String)
    }

    enum class Action(@param:StringRes val titleResId: Int, @param:DrawableRes val iconResId: Int) {
        INSTALL(stringRes.install, drawableRes.ic_download),
        UPDATE(stringRes.update, drawableRes.ic_download),
        LAUNCH(stringRes.launch, drawableRes.ic_launch),
        DETAILS(stringRes.details, drawableRes.ic_tune),
        UNINSTALL(stringRes.uninstall, drawableRes.ic_delete),
        CANCEL(stringRes.cancel, drawableRes.ic_cancel),
        SHARE(stringRes.share, drawableRes.ic_share),
        SOURCE(stringRes.source_code, drawableRes.ic_source_code),
    }

    sealed interface Status {
        data object Idle : Status
        data object Pending : Status
        data object Connecting : Status
        data class Downloading(val read: DataSize, val total: DataSize?) : Status
        data object PendingInstall : Status
        data object Installing : Status
    }

    enum class ViewType {
        APP_INFO,
        DOWNLOAD_STATUS,
        INSTALL_BUTTON,
        CUSTOM_BUTTONS,
        SCREENSHOT,
        SWITCH,
        SECTION,
        EXPAND,
        TEXT,
        LINK,
        PERMISSIONS,
        RELEASE,
        METADATA,
        EMPTY,
    }

    private enum class SwitchType(val titleResId: Int) {
        IGNORE_ALL_UPDATES(stringRes.ignore_all_updates),
        IGNORE_THIS_UPDATE(stringRes.ignore_this_update),
    }

    private enum class SectionType(
        val titleResId: Int,
        val colorAttrResId: Int = MaterialR.attr.colorTertiary,
    ) {
        ANTI_FEATURES(stringRes.anti_features, R.attr.colorError),
        CHANGES(stringRes.changes),
        LINKS(stringRes.links),
        DETAILS(stringRes.release_details),
        DONATE(stringRes.donate),
        PERMISSIONS(stringRes.permissions),
        VERSIONS(stringRes.versions),
    }

    internal enum class ExpandType {
        NOTHING, DESCRIPTION, CHANGES,
        LINKS, DONATES, PERMISSIONS, VERSIONS
    }

    private enum class TextType { DESCRIPTION, ANTI_FEATURES, CHANGES }

    private enum class LinkType(
        val iconResId: Int,
        val titleResId: Int,
        val format: ((Context, String) -> String)? = null,
    ) {
        SOURCE(drawableRes.ic_code, stringRes.source_code),
        AUTHOR(drawableRes.ic_person, stringRes.author_website),
        EMAIL(drawableRes.ic_email, stringRes.author_email),
        LICENSE(
            drawableRes.ic_copyright,
            stringRes.license,
            format = { context, text -> context.getString(stringRes.license_FORMAT, text) },
        ),
        TRACKER(drawableRes.ic_bug_report, stringRes.bug_tracker),
        CHANGELOG(drawableRes.ic_history, stringRes.changelog),
        WEB(drawableRes.ic_public, stringRes.project_website),
    }

    private sealed class Item {
        abstract val descriptor: String
        abstract val viewType: ViewType

        class AppInfoItem(
            val repository: Repository,
            val product: Product,
            val downloads: Long,
        ) : Item() {
            override val descriptor: String
                get() = "app_info.${product.name}"

            override val viewType: ViewType
                get() = ViewType.APP_INFO
        }

        data object DownloadStatusItem : Item() {
            override val descriptor: String
                get() = "download_status"
            override val viewType: ViewType
                get() = ViewType.DOWNLOAD_STATUS
        }

        data object InstallButtonItem : Item() {
            override val descriptor: String
                get() = "install_button"
            override val viewType: ViewType
                get() = ViewType.INSTALL_BUTTON
        }

        class ScreenshotItem(
            val screenshots: List<Product.Screenshot>,
            val packageName: String,
            val repository: Repository,
        ) : Item() {
            override val descriptor: String
                get() = "screenshot.${screenshots.size}"
            override val viewType: ViewType
                get() = ViewType.SCREENSHOT
        }

        class CustomButtonsItem(
            val buttons: List<CustomButton>,
            val packageName: String,
            val appName: String,
            val authorName: String,
        ) : Item() {
            override val descriptor: String
                get() = "custom_buttons.${buttons.size}"
            override val viewType: ViewType
                get() = ViewType.CUSTOM_BUTTONS
        }

        class SwitchItem(
            val switchType: SwitchType,
            val packageName: String,
            val versionCode: Long,
        ) : Item() {
            override val descriptor: String
                get() = "switch.${switchType.name}"

            override val viewType: ViewType
                get() = ViewType.SWITCH
        }

        class SectionItem(
            val sectionType: SectionType,
            val expandType: ExpandType,
            val items: List<Item>,
            val collapseCount: Int,
        ) : Item() {
            constructor(sectionType: SectionType) : this(
                sectionType,
                ExpandType.NOTHING,
                emptyList(),
                0,
            )

            override val descriptor: String
                get() = "section.${sectionType.name}"

            override val viewType: ViewType
                get() = ViewType.SECTION
        }

        class ExpandItem(
            val expandType: ExpandType,
            val replace: Boolean,
            val items: List<Item>,
        ) : Item() {
            override val descriptor: String
                get() = "expand.${expandType.name}"

            override val viewType: ViewType
                get() = ViewType.EXPAND
        }

        class TextItem(val textType: TextType, val text: CharSequence) : Item() {
            override val descriptor: String
                get() = "text.${textType.name}"

            override val viewType: ViewType
                get() = ViewType.TEXT
        }

        class MetadataItem(
            val product: Product,
            val release: Release,
            val repository: Repository,
        ) : Item() {
            override val descriptor: String
                get() = "metadata.${product.packageName}"

            override val viewType: ViewType
                get() = ViewType.METADATA
        }

        sealed class LinkItem : Item() {
            override val viewType: ViewType
                get() = ViewType.LINK

            abstract val iconResId: Int
            abstract fun getTitle(context: Context): String
            abstract val uri: Uri?

            val displayLink: String?
                get() = uri?.schemeSpecificPart?.nullIfEmpty()
                    ?.let { if (it.startsWith("//")) null else it } ?: uri?.toString()

            class Typed(
                val linkType: LinkType,
                val text: String,
                override val uri: Uri?,
            ) : LinkItem() {
                override val descriptor: String
                    get() = "link.typed.${linkType.name}"

                override val iconResId: Int
                    get() = linkType.iconResId

                override fun getTitle(context: Context): String {
                    return text.nullIfEmpty()?.let { linkType.format?.invoke(context, it) ?: it }
                        ?: context.getString(linkType.titleResId)
                }
            }

            class Donate(val donate: Product.Donate) : LinkItem() {
                override val descriptor: String
                    get() = "link.donate.$donate"

                override val iconResId: Int
                    get() = when (donate) {
                        is Product.Donate.Regular -> drawableRes.ic_donate
                        is Product.Donate.Bitcoin -> drawableRes.ic_donate_bitcoin
                        is Product.Donate.Litecoin -> drawableRes.ic_donate_litecoin
                        is Product.Donate.Liberapay -> drawableRes.ic_donate_liberapay
                        is Product.Donate.OpenCollective -> drawableRes.ic_donate_opencollective
                    }

                override fun getTitle(context: Context): String = when (donate) {
                    is Product.Donate.Regular -> context.getString(stringRes.website)
                    is Product.Donate.Bitcoin -> "Bitcoin"
                    is Product.Donate.Litecoin -> "Litecoin"
                    is Product.Donate.Liberapay -> "Liberapay"
                    is Product.Donate.OpenCollective -> "Open Collective"
                }

                override val uri: Uri = when (donate) {
                    is Product.Donate.Regular -> donate.url
                    is Product.Donate.Bitcoin -> "bitcoin:${donate.address}"
                    is Product.Donate.Litecoin -> "litecoin:${donate.address}"
                    is Product.Donate.Liberapay -> "https://liberapay.com/${donate.id}"
                    is Product.Donate.OpenCollective -> "https://opencollective.com/${donate.id}"
                }.toUri()
            }
        }

        class PermissionsItem(
            val group: PermissionGroupInfo?,
            val permissions: List<PermissionInfo>,
        ) : Item() {
            override val descriptor: String
                get() = "permissions.${group?.name}" +
                    ".${permissions.joinToString(separator = ".") { it.name }}"

            override val viewType: ViewType
                get() = ViewType.PERMISSIONS
        }

        class ReleaseItem(
            val repository: Repository,
            val release: Release,
            val selectedRepository: Boolean,
            val showSignature: Boolean,
            val reproducible: Reproducible,
        ) : Item() {
            override val descriptor: String
                get() = "release.${repository.id}.${release.identifier}"

            override val viewType: ViewType
                get() = ViewType.RELEASE
        }

        class EmptyItem(val packageName: String, val repoAddress: String?) : Item() {
            override val descriptor: String
                get() = "empty"

            override val viewType: ViewType
                get() = ViewType.EMPTY
        }
    }

    private class Measurement<T : Any> {
        private var density = 0f
        private var scaledDensity = 0f
        private lateinit var metric: T

        fun measure(view: View) {
            View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED)
                .let { view.measure(it, it) }
        }

        @Suppress("DEPRECATION")
        fun invalidate(resources: Resources, callback: () -> T): T {
            val metrics = resources.displayMetrics
            val density = metrics.density
            val scaledDensity = metrics.scaledDensity
            if (this.density != density || this.scaledDensity != scaledDensity) {
                this.density = density
                this.scaledDensity = scaledDensity
                metric = callback()
            }
            return metric
        }
    }

    @Volatile
    private var isFavourite: Boolean = false

    private class AppInfoViewHolder(itemView: View) : RecyclerView.ViewHolder(itemView) {
        val accentBar = itemView.findViewById<View>(R.id.detail_accent_bar)!!
        val headerBody = itemView.findViewById<View>(R.id.detail_header_body)!!
        val eyebrow = itemView.findViewById<TextView>(R.id.detail_eyebrow)!!
        val iconRing = itemView.findViewById<View>(R.id.app_icon_ring)!!
        val releaseInfo = itemView.findViewById<View>(R.id.release_info)!!
        val icon = itemView.findViewById<ShapeableImageView>(R.id.app_icon)!!
        val name = itemView.findViewById<TextView>(R.id.app_name)!!
        val authorName = itemView.findViewById<TextView>(R.id.author_name)!!
        val packageName = itemView.findViewById<TextView>(R.id.package_name)!!
        val textSwitcher = itemView.findViewById<TextSwitcher>(R.id.author_package_name)!!

        init {
            textSwitcher.setInAnimation(itemView.context!!, R.anim.slide_right_fade_in)
            textSwitcher.setOutAnimation(itemView.context!!, R.anim.slide_right_fade_out)
        }

        val version = itemView.findViewById<TextView>(R.id.version)!!
        val size = itemView.findViewById<TextView>(R.id.size)!!
        val downloadsBlockDividier =
            itemView.findViewById<View>(R.id.downloads_block_divider)!!
        val downloadsBlock = itemView.findViewById<LinearLayout>(R.id.downloads_block)!!
        val downloads = itemView.findViewById<TextView>(R.id.downloads)!!

        val favouriteButton = itemView.findViewById<MaterialButton>(R.id.favourite)!!
    }

    private class DownloadStatusViewHolder(itemView: View) : RecyclerView.ViewHolder(itemView) {
        val content = itemView.findViewById<View>(R.id.download_status_content)!!
        val statusText = itemView.findViewById<TextView>(R.id.status)!!
        val progress = itemView.findViewById<LinearProgressIndicator>(R.id.progress)!!
    }

    private class InstallButtonViewHolder(itemView: View) : RecyclerView.ViewHolder(itemView) {
        val button = itemView.findViewById<MaterialButton>(R.id.action)!!
        val incompatibleText = itemView.findViewById<TextView>(R.id.incompatible_text)!!

        val actionTintNormal = button.context.getColorFromAttr(android.R.attr.colorPrimary)
        val actionTintOnNormal = button.context.getColorFromAttr(MaterialR.attr.colorOnPrimary)
        val actionTintCancel = ColorStateList.valueOf(0xFFDC2626.toInt())
        val actionTintOnCancel = ColorStateList.valueOf(Color.WHITE)
        val actionTintDisabled = button.context.getColorFromAttr(MaterialR.attr.colorOutline)
        val actionTintOnDisabled = button.context.getColorFromAttr(android.R.attr.colorBackground)

        init {
            button.height = itemView.resources.sizeScaled(48)
        }
    }

    private class ScreenShotViewHolder(context: Context) :
        RecyclerView.ViewHolder(RecyclerView(context)) {

        val screenshotsRecycler: RecyclerView
            get() = itemView as RecyclerView
    }

    private class CustomButtonsViewHolder(context: Context) :
        RecyclerView.ViewHolder(RecyclerView(context)) {

        val buttonsRecycler: RecyclerView
            get() = itemView as RecyclerView
    }

    private class SwitchViewHolder(itemView: View) : RecyclerView.ViewHolder(itemView) {
        val switch = itemView.findViewById<MaterialSwitch>(R.id.update_state_switch)!!

        val statefulViews: Sequence<View>
            get() = sequenceOf(itemView, switch)
    }

    private class SectionViewHolder(itemView: View) : RecyclerView.ViewHolder(itemView) {
        val title = itemView.findViewById<TextView>(R.id.title)!!
        val icon = itemView.findViewById<ShapeableImageView>(R.id.icon)!!
        val helpIcon = itemView.findViewById<ShapeableImageView>(R.id.help_icon)!!
    }

    private class ExpandViewHolder(itemView: View) : RecyclerView.ViewHolder(itemView) {
        val button = itemView.findViewById<MaterialButton>(R.id.expand_view_button)!!
    }

    private class TextViewHolder(context: Context) :
        RecyclerView.ViewHolder(TextView(context)) {
        val text: TextView
            get() = itemView as TextView

        init {
            with(itemView as TextView) {
                setTextIsSelectable(true)
                typeface = ResourcesCompat.getFont(context, R.font.archivo_variable) ?: Typeface.DEFAULT
                setTextSizeScaled(15)
                16.dp.let { itemView.setPadding(it, it, it, it) }
                movementMethod = LinkMovementMethod()
                layoutParams = RecyclerView.LayoutParams(
                    RecyclerView.LayoutParams.MATCH_PARENT,
                    RecyclerView.LayoutParams.WRAP_CONTENT,
                )
            }
        }
    }

    @SuppressLint("ClickableViewAccessibility")
    private open class OverlappingViewHolder(itemView: View) : RecyclerView.ViewHolder(itemView) {
        init {
            // Block touch events if touched above negative margin
            itemView.setOnTouchListener { _, event ->
                event.action == MotionEvent.ACTION_DOWN && run {
                    val top = (itemView.layoutParams as ViewGroup.MarginLayoutParams).topMargin
                    top < 0 && event.y < -top
                }
            }
        }
    }

    private class LinkViewHolder(itemView: View) : OverlappingViewHolder(itemView) {
        companion object {
            private val measurement = Measurement<Int>()
        }

        val icon = itemView.findViewById<ShapeableImageView>(R.id.icon)!!
        val text = itemView.findViewById<TextView>(R.id.text)!!
        val link = itemView.findViewById<TextView>(R.id.link)!!

        init {
            text.typeface =
                ResourcesCompat.getFont(itemView.context, R.font.archivo_variable) ?: TypefaceExtra.medium
            val margin = measurement.invalidate(itemView.resources) {
                @SuppressLint("SetTextI18n")
                text.text = "measure"
                link.visibility = View.GONE
                measurement.measure(itemView)
                ((itemView.measuredHeight - icon.measuredHeight) / 2f).roundToInt()
            }
            (icon.layoutParams as ViewGroup.MarginLayoutParams).apply {
                topMargin += margin
                bottomMargin += margin
            }
        }
    }

    private class PermissionsViewHolder(itemView: View) : OverlappingViewHolder(itemView) {
        companion object {
            private val measurement = Measurement<Int>()
        }

        val icon = itemView.findViewById<ShapeableImageView>(R.id.icon)!!
        val text = itemView.findViewById<TextView>(R.id.text)!!

        init {
            val margin = measurement.invalidate(itemView.resources) {
                @SuppressLint("SetTextI18n")
                text.text = "measure"
                measurement.measure(itemView)
                ((itemView.measuredHeight - icon.measuredHeight) / 2f).roundToInt()
            }
            (icon.layoutParams as ViewGroup.MarginLayoutParams).apply {
                topMargin += margin
                bottomMargin += margin
            }
        }
    }

    private class ReleaseViewHolder(itemView: View) : RecyclerView.ViewHolder(itemView) {
        val version = itemView.findViewById<TextView>(R.id.version)!!
        val status = itemView.findViewById<TextView>(R.id.installation_status)!!
        val rbBadge = itemView.findViewById<ImageView>(R.id.rb_badge)!!
        val source = itemView.findViewById<TextView>(R.id.source)!!
        val added = itemView.findViewById<TextView>(R.id.added)!!
        val size = itemView.findViewById<TextView>(R.id.size)!!
        val signature = itemView.findViewById<TextView>(R.id.signature)!!
        val compatibility = itemView.findViewById<TextView>(R.id.compatibility)!!
        val sdkVer = itemView.findViewById<TextView>(R.id.sdk_ver)!!

        val statefulViews: Sequence<View>
            get() = sequenceOf(
                itemView,
                version,
                status,
                source,
                added,
                size,
                signature,
                compatibility,
                sdkVer,
            )
    }

    private class MetadataViewHolder(itemView: View) : RecyclerView.ViewHolder(itemView) {
        val version = itemView.findViewById<TextView>(R.id.metadata_version)!!
        val size = itemView.findViewById<TextView>(R.id.metadata_size)!!
        val abis = itemView.findViewById<TextView>(R.id.metadata_abis)!!
        val releaseTag = itemView.findViewById<TextView>(R.id.metadata_release)!!
        val builder = itemView.findViewById<TextView>(R.id.metadata_builder)!!
        val source = itemView.findViewById<TextView>(R.id.metadata_source)!!
        val license = itemView.findViewById<TextView>(R.id.metadata_license)!!
        val hash = itemView.findViewById<TextView>(R.id.metadata_hash)!!
    }

    private class EmptyViewHolder(context: Context) :
        RecyclerView.ViewHolder(LinearLayout(context)) {
        val packageName = TextView(context)
        val repoTitle = TextView(context)
        val repoAddress = TextView(context)
        val copyRepoAddress = MaterialButton(context)

        init {
            with(itemView as LinearLayout) {
                layoutParams = RecyclerView.LayoutParams(
                    RecyclerView.LayoutParams.MATCH_PARENT,
                    RecyclerView.LayoutParams.MATCH_PARENT,
                )
                orientation = LinearLayout.VERTICAL
                gravity = Gravity.CENTER
                setPadding(20.dp, 20.dp, 20.dp, 20.dp)
                val imageView = ImageView(context)
                val bitmap = createBitmap(64.dp.dpToPx.roundToInt(), 32.dp.dpToPx.roundToInt())
                val canvas = Canvas(bitmap)
                val title = TextView(context)
                with(title) {
                    gravity = Gravity.CENTER
                    typeface = ResourcesCompat.getFont(context, R.font.archivo_variable)
                        ?: TypefaceExtra.medium
                    setTextColor(context.getColorFromAttr(MaterialR.attr.colorTertiary))
                    setTextSizeScaled(20)
                    setText(stringRes.application_not_found)
                    setPadding(0, 12.dp, 0, 12.dp)
                }
                with(packageName) {
                    gravity = Gravity.CENTER
                    setTextColor(context.getColorFromAttr(MaterialR.attr.colorOnSurfaceVariant))
                    typeface = Typeface.DEFAULT_BOLD
                    setTextSizeScaled(16)
                    background = context.corneredBackground
                    setPadding(0, 12.dp, 0, 12.dp)
                }
                val waveHeight = 2.dp.dpToPx
                val waveWidth = 12.dp.dpToPx
                with(canvas) {
                    val linePaint = Paint().apply {
                        color = context.getColorFromAttr(MaterialR.attr.colorOutline).defaultColor
                        strokeWidth = 8f
                        strokeCap = Paint.Cap.ROUND
                        strokeJoin = Paint.Join.ROUND
                    }
                    for (x in 12..(width - 12)) {
                        val yValue =
                            (
                                (
                                    sin(x * (2f * PI / waveWidth)) *
                                        (waveHeight / (2)) +
                                        (waveHeight / 2)
                                    ).toFloat() +
                                    (0 - (waveHeight / 2))
                                ) + height / 2
                        drawPoint(x.toFloat(), yValue, linePaint)
                    }
                }
                imageView.load(bitmap)
                with(repoTitle) {
                    gravity = Gravity.CENTER
                    typeface = ResourcesCompat.getFont(context, R.font.archivo_variable)
                        ?: TypefaceExtra.medium
                    setTextColor(context.getColorFromAttr(MaterialR.attr.colorTertiary))
                    setTextSizeScaled(20)
                    setPadding(0, 0, 0, 12.dp)
                }
                with(repoAddress) {
                    gravity = Gravity.CENTER
                    setTextColor(context.getColorFromAttr(MaterialR.attr.colorOnSurfaceVariant))
                    typeface = Typeface.DEFAULT_BOLD
                    setTextSizeScaled(16)
                    background = context.corneredBackground
                    setPadding(0, 12.dp, 0, 12.dp)
                }
                with(copyRepoAddress) {
                    icon = context.open
                    setText(stringRes.add_repository)
                    setBackgroundColor(context.getColor(android.R.color.transparent))
                    setTextColor(context.getColorFromAttr(MaterialR.attr.colorSecondary))
                    iconTint = context.getColorFromAttr(MaterialR.attr.colorSecondary)
                }
                addView(
                    title,
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                )
                addView(
                    packageName,
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                )
                addView(
                    imageView,
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                )
                addView(
                    repoTitle,
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                )
                addView(
                    repoAddress,
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                )
                addView(
                    copyRepoAddress,
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                )
            }
        }
    }

    private val items = mutableListOf<Item>()
    private val expanded = mutableSetOf<ExpandType>()
    private var product: Product? = null
    private var installedItem: InstalledItem? = null
    private var customButtons: List<CustomButton> = emptyList()

    fun setCustomButtons(buttons: List<CustomButton>) {
        if (customButtons != buttons) {
            customButtons = buttons
            val index = items.indexOfFirst { it is Item.CustomButtonsItem }
            if (index >= 0) {
                val currentItem = items[index] as Item.CustomButtonsItem
                items[index] = Item.CustomButtonsItem(
                    buttons = buttons,
                    packageName = currentItem.packageName,
                    appName = currentItem.appName,
                    authorName = currentItem.authorName,
                )
                notifyItemChanged(index)
            }
        }
    }

    fun setProducts(
        context: Context,
        packageName: String,
        suggestedRepo: String? = null,
        products: List<Pair<Product, Repository>>,
        rblogs: List<RBLog>,
        downloads: Long,
        installedItem: InstalledItem?,
        isFavourite: Boolean,
        allowIncompatibleVersion: Boolean,
    ) {
        items.clear()
        val productRepository = products.findSuggested(installedItem) ?: run {
            items += Item.EmptyItem(packageName, suggestedRepo)
            notifyDataSetChanged()
            return
        }

        this.product = productRepository.first
        this.installedItem = installedItem
        this.isFavourite = isFavourite

        items += Item.AppInfoItem(
            productRepository.second,
            productRepository.first,
            downloads,
        )

        items += Item.DownloadStatusItem
        items += Item.InstallButtonItem

        if (customButtons.isNotEmpty()) {
            items += Item.CustomButtonsItem(
                buttons = customButtons,
                packageName = packageName,
                appName = productRepository.first.name,
                authorName = productRepository.first.author.name,
            )
        }

        productRepository.first.displayRelease?.let { release ->
            items += Item.SectionItem(SectionType.DETAILS)
            items += Item.MetadataItem(
                product = productRepository.first,
                release = release,
                repository = productRepository.second,
            )
        }

        if (productRepository.first.screenshots.isNotEmpty()) {
            val screenShotItem = mutableListOf<Item>()
            screenShotItem += Item.ScreenshotItem(
                productRepository.first.screenshots,
                packageName,
                productRepository.second,
            )
            items += screenShotItem
        }

        if (installedItem != null) {
            items.add(
                Item.SwitchItem(
                    SwitchType.IGNORE_ALL_UPDATES,
                    packageName,
                    productRepository.first.versionCode,
                ),
            )
            if (productRepository.first.canUpdate(installedItem)) {
                items.add(
                    Item.SwitchItem(
                        SwitchType.IGNORE_THIS_UPDATE,
                        packageName,
                        productRepository.first.versionCode,
                    ),
                )
            }
        }

        val textViewHolder = TextViewHolder(context)
        val textViewWidthSpec = context.resources.displayMetrics.widthPixels
            .let { View.MeasureSpec.makeMeasureSpec(it, View.MeasureSpec.EXACTLY) }
        val textViewHeightSpec =
            View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED)

        fun CharSequence.lineCropped(maxLines: Int, cropLines: Int): CharSequence? {
            assert(cropLines <= maxLines)
            textViewHolder.text.text = this
            textViewHolder.text.measure(textViewWidthSpec, textViewHeightSpec)
            textViewHolder.text.layout(
                0,
                0,
                textViewHolder.text.measuredWidth,
                textViewHolder.text.measuredHeight,
            )
            val layout = textViewHolder.text.layout
            val cropLineOffset =
                if (layout.lineCount <= maxLines) -1 else layout.getLineEnd(cropLines - 1)
            val paragraphEndIndex = if (cropLineOffset < 0) {
                -1
            } else {
                indexOf("\n\n", cropLineOffset).let { if (it >= 0) it else length }
            }
            val paragraphEndLine = if (paragraphEndIndex < 0) {
                -1
            } else {
                layout.getLineForOffset(paragraphEndIndex).apply { assert(this >= 0) }
            }
            val end = when {
                cropLineOffset < 0 -> -1
                paragraphEndLine >= 0 && paragraphEndLine - (cropLines - 1) <= 3 ->
                    if (paragraphEndIndex < length) paragraphEndIndex else -1

                else -> cropLineOffset
            }
            val length = if (end < 0) {
                -1
            } else {
                asSequence().take(end)
                    .indexOfLast { it != '\n' }.let { if (it >= 0) it + 1 else end }
            }
            return if (length >= 0) subSequence(0, length) else null
        }

        val description = formatHtml(productRepository.first.description) { url ->
            val uri = try {
                url.toUri()
            } catch (_: Exception) {
                null
            }
            if (uri != null) {
                callbacks.onUriClick(uri, true)
            }
        }.apply {
            if (productRepository.first.let { it.summary.isNotEmpty() && it.name != it.summary }) {
                if (isNotEmpty()) {
                    insert(0, "\n\n")
                }
                insert(0, productRepository.first.summary)
                if (isNotEmpty()) {
                    setSpan(
                        TypefaceSpan("sans-serif-medium"),
                        0,
                        productRepository.first.summary.length,
                        SpannableStringBuilder.SPAN_EXCLUSIVE_EXCLUSIVE,
                    )
                }
            }
        }
        if (description.isNotEmpty()) {
            val cropped = if (ExpandType.DESCRIPTION !in expanded) {
                description.lineCropped(
                    12,
                    10,
                )
            } else {
                null
            }
            val item = Item.TextItem(TextType.DESCRIPTION, description)
            if (cropped != null) {
                val croppedItem = Item.TextItem(TextType.DESCRIPTION, cropped)
                items += listOf(
                    croppedItem,
                    Item.ExpandItem(ExpandType.DESCRIPTION, true, listOf(item, croppedItem)),
                )
            } else {
                items += item
            }
        }

        val antiFeatures = productRepository.first.antiFeatures.map {
            when (it) {
                "Ads" -> context.getString(stringRes.has_advertising)
                "ApplicationDebuggable" -> context.getString(stringRes.compiled_for_debugging)
                "DisabledAlgorithm" -> context.getString(stringRes.signed_using_unsafe_algorithm)
                "KnownVuln" -> context.getString(stringRes.has_security_vulnerabilities)
                "NoSourceSince" -> context.getString(stringRes.source_code_no_longer_available)
                "NonFreeAdd" -> context.getString(stringRes.promotes_non_free_software)
                "NonFreeAssets" -> context.getString(stringRes.contains_non_free_media)
                "NonFreeDep" -> context.getString(stringRes.has_non_free_dependencies)
                "NonFreeNet" -> context.getString(stringRes.promotes_non_free_network_services)
                "NSFW" -> context.getString(stringRes.contains_nsfw)
                "Tracking" -> context.getString(stringRes.tracks_or_reports_your_activity)
                "UpstreamNonFree" -> context.getString(stringRes.upstream_source_code_is_not_free)
                // Special tag for apps that include non-free libraries.
                "NonFreeComp" -> context.getString(stringRes.has_non_free_components)
                "TetheredNet" -> context.getString(stringRes.has_tethered_network)
                else -> context.getString(stringRes.unknown_FORMAT, it)
            }
        }.joinToString(separator = "\n") { "\u2022 $it" }
        if (antiFeatures.isNotEmpty()) {
            items += Item.SectionItem(SectionType.ANTI_FEATURES)
            items += Item.TextItem(TextType.ANTI_FEATURES, antiFeatures)
        }

        val changes = formatHtml(productRepository.first.whatsNew) { url ->
            val uri = try {
                url.toUri()
            } catch (_: Exception) {
                null
            }
            if (uri != null) {
                callbacks.onUriClick(uri, true)
            }
        }
        if (changes.isNotEmpty()) {
            items += Item.SectionItem(SectionType.CHANGES)
            val cropped =
                if (ExpandType.CHANGES !in expanded) {
                    changes.lineCropped(12, 10)
                } else {
                    null
                }
            val item = Item.TextItem(TextType.CHANGES, changes)
            if (cropped != null) {
                val croppedItem = Item.TextItem(TextType.CHANGES, cropped)
                items += listOf(
                    croppedItem,
                    Item.ExpandItem(ExpandType.CHANGES, true, listOf(item, croppedItem)),
                )
            } else {
                items += item
            }
        }

        val linkItems = mutableListOf<Item>()
        with(productRepository.first) {
            source.let { link ->
                if (link.isNotEmpty()) {
                    linkItems += Item.LinkItem.Typed(
                        linkType = LinkType.SOURCE,
                        text = "",
                        uri = link.toUri(),
                    )
                }
            }

            if (author.name.isNotEmpty() || author.web.isNotEmpty()) {
                linkItems += Item.LinkItem.Typed(
                    linkType = LinkType.AUTHOR,
                    text = author.name,
                    uri = author.web.nullIfEmpty()?.let(Uri::parse),
                )
            }
            author.email.nullIfEmpty()?.let {
                linkItems += Item.LinkItem.Typed(LinkType.EMAIL, "", "mailto:$it".toUri())
            }
            linkItems += licenses.asSequence().map {
                Item.LinkItem.Typed(
                    linkType = LinkType.LICENSE,
                    text = it,
                    uri = "https://spdx.org/licenses/$it.html".toUri(),
                )
            }
            tracker.nullIfEmpty()
                ?.let { linkItems += Item.LinkItem.Typed(LinkType.TRACKER, "", it.toUri()) }
            changelog.nullIfEmpty()?.let {
                linkItems += Item.LinkItem.Typed(
                    linkType = LinkType.CHANGELOG,
                    text = "",
                    uri = it.toUri(),
                )
            }
            web.nullIfEmpty()
                ?.let { linkItems += Item.LinkItem.Typed(LinkType.WEB, "", it.toUri()) }
        }
        if (linkItems.isNotEmpty()) {
            if (ExpandType.LINKS in expanded) {
                items += Item.SectionItem(
                    sectionType = SectionType.LINKS,
                    expandType = ExpandType.LINKS,
                    items = emptyList(),
                    collapseCount = linkItems.size,
                )
                items += linkItems
            } else {
                items += Item.SectionItem(SectionType.LINKS, ExpandType.LINKS, linkItems, 0)
            }
        }

        val donateItems = productRepository.first.donates.map(Item.LinkItem::Donate)
        if (donateItems.isNotEmpty()) {
            if (ExpandType.DONATES in expanded) {
                items += Item.SectionItem(
                    SectionType.DONATE,
                    ExpandType.DONATES,
                    emptyList(),
                    donateItems.size,
                )
                items += donateItems
            } else {
                items += Item.SectionItem(
                    SectionType.DONATE,
                    ExpandType.DONATES,
                    donateItems,
                    0,
                )
            }
        }

        val release = productRepository.first.displayRelease
        if (release != null) {
            val packageManager = context.packageManager
            val permissions = release.permissions
                .asSequence().mapNotNull {
                    try {
                        packageManager.getPermissionInfo(it, 0)
                    } catch (_: Exception) {
                        null
                    }
                }
                .groupBy(PackageItemResolver::getPermissionGroup)
                .asSequence().map { (group, permissionInfo) ->
                    val permissionGroupInfo = try {
                        group?.let { packageManager.getPermissionGroupInfo(it, 0) }
                    } catch (_: Exception) {
                        null
                    }
                    Pair(permissionGroupInfo, permissionInfo)
                }
                .groupBy({ it.first }, { it.second })
            if (permissions.isNotEmpty()) {
                val permissionsItems = mutableListOf<Item>()
                permissionsItems += permissions.asSequence().filter { it.key != null }
                    .map { Item.PermissionsItem(it.key, it.value.flatten()) }
                permissions.asSequence().find { it.key == null }
                    ?.let {
                        permissionsItems += Item.PermissionsItem(null, it.value.flatten())
                    }
                if (ExpandType.PERMISSIONS in expanded) {
                    items += Item.SectionItem(
                        SectionType.PERMISSIONS,
                        ExpandType.PERMISSIONS,
                        emptyList(),
                        permissionsItems.size,
                    )
                    items += permissionsItems
                } else {
                    items += Item.SectionItem(
                        SectionType.PERMISSIONS,
                        ExpandType.PERMISSIONS,
                        permissionsItems,
                        0,
                    )
                }
            }
        }

        val compatibleReleasePairs = products.asSequence()
            .flatMap { (product, repository) ->
                product.releases.asSequence()
                    .filter { allowIncompatibleVersion || it.incompatibilities.isEmpty() }
                    .map { Pair(it, repository) }
            }

        val versionsWithMultiSignature = compatibleReleasePairs
            .filterNot { release?.signature?.isEmpty() == true }
            .map { (release, _) -> release.versionCode to release.signature }
            .distinct()
            .groupBy { it.first }
            .filter { (_, entry) -> entry.size >= 2 }
            .keys

        val releaseItems = compatibleReleasePairs
            .map { (release, repository) ->
                Item.ReleaseItem(
                    repository = repository,
                    release = release,
                    selectedRepository = repository.id == productRepository.second.id,
                    showSignature = release.versionCode in versionsWithMultiSignature,
                    reproducible = rblogs.find { it.hash == release.hash }.toReproducible(),
                )
            }
            .sortedByDescending { it.release.versionCode }
            .toList()
        if (releaseItems.isNotEmpty()) {
            items += Item.SectionItem(SectionType.VERSIONS)
            if (releaseItems.size > MAX_RELEASE_ITEMS && ExpandType.VERSIONS !in expanded) {
                items += releaseItems.take(MAX_RELEASE_ITEMS)
                items += Item.ExpandItem(
                    ExpandType.VERSIONS,
                    false,
                    releaseItems.takeLast(releaseItems.size - MAX_RELEASE_ITEMS),
                )
            } else {
                items += releaseItems
            }
        }

        this.product = productRepository.first
        this.installedItem = installedItem
        notifyDataSetChanged()
    }

    var action: Action? = null
        set(value) {
            val index = items.indexOf(Item.InstallButtonItem)
            val progressBarIndex = items.indexOf(Item.DownloadStatusItem)
            if (index > 0 && progressBarIndex > 0) {
                notifyItemChanged(index)
                notifyItemChanged(progressBarIndex)
            }
            field = value
        }

    var incompatibilityReason: CharSequence? = null
        set(value) {
            if (field != value) {
                field = value
                val index = items.indexOf(Item.InstallButtonItem)
                if (index > 0) notifyItemChanged(index)
            }
        }

    var status: Status = Status.Idle
        set(value) {
            if (field != value) {
                val index = items.indexOf(Item.DownloadStatusItem)
                if (index > 0) notifyItemChanged(index)
            }
            field = value
        }

    override val viewTypeClass: Class<ViewType>
        get() = ViewType::class.java

    override fun getItemCount(): Int = items.size
    override fun getItemDescriptor(position: Int): String = items[position].descriptor
    override fun getItemEnumViewType(position: Int): ViewType = items[position].viewType

    override fun onCreateViewHolder(
        parent: ViewGroup,
        viewType: ViewType,
    ): RecyclerView.ViewHolder {
        return when (viewType) {
            ViewType.APP_INFO -> AppInfoViewHolder(parent.inflate(R.layout.app_detail_header))
                .apply {
                    favouriteButton.setOnClickListener { callbacks.onFavouriteClicked() }
                }

            ViewType.DOWNLOAD_STATUS -> DownloadStatusViewHolder(
                parent.inflate(R.layout.download_status),
            )

            ViewType.INSTALL_BUTTON -> InstallButtonViewHolder(
                parent.inflate(R.layout.install_button),
            ).apply {
                button.setOnClickListener { action?.let(callbacks::onActionClick) }
            }

            ViewType.SCREENSHOT -> ScreenShotViewHolder(parent.context)
            ViewType.CUSTOM_BUTTONS -> CustomButtonsViewHolder(parent.context)
            ViewType.SWITCH -> SwitchViewHolder(parent.inflate(R.layout.switch_item)).apply {
                itemView.setOnClickListener {
                    val switchItem = items[absoluteAdapterPosition] as Item.SwitchItem
                    val productPreference = when (switchItem.switchType) {
                        SwitchType.IGNORE_ALL_UPDATES -> {
                            ProductPreferences[switchItem.packageName].let {
                                it.copy(
                                    ignoreUpdates = !it.ignoreUpdates,
                                )
                            }
                        }

                        SwitchType.IGNORE_THIS_UPDATE -> {
                            ProductPreferences[switchItem.packageName].let {
                                it.copy(
                                    ignoreVersionCode =
                                        if (it.ignoreVersionCode == switchItem.versionCode) {
                                            0
                                        } else {
                                            switchItem.versionCode
                                        },
                                )
                            }
                        }
                    }
                    ProductPreferences[switchItem.packageName] = productPreference
                    callbacks.onPreferenceChanged(productPreference)
                }
            }

            ViewType.SECTION -> SectionViewHolder(parent.inflate(R.layout.section_item)).apply {
                itemView.setOnClickListener {
                    val position = absoluteAdapterPosition
                    val sectionItem = items[position] as Item.SectionItem
                    if (sectionItem.items.isNotEmpty()) {
                        expanded += sectionItem.expandType
                        items[position] = Item.SectionItem(
                            sectionItem.sectionType,
                            sectionItem.expandType,
                            emptyList(),
                            sectionItem.items.size + sectionItem.collapseCount,
                        )
                        notifyItemChanged(position)
                        items.addAll(position + 1, sectionItem.items)
                        notifyItemRangeInserted(position + 1, sectionItem.items.size)
                    } else if (sectionItem.collapseCount > 0) {
                        expanded -= sectionItem.expandType
                        items[position] = Item.SectionItem(
                            sectionItem.sectionType,
                            sectionItem.expandType,
                            items.subList(position + 1, position + 1 + sectionItem.collapseCount)
                                .toList(),
                            0,
                        )
                        notifyItemChanged(position)
                        repeat(sectionItem.collapseCount) { items.removeAt(position + 1) }
                        notifyItemRangeRemoved(position + 1, sectionItem.collapseCount)
                    }
                }
            }

            ViewType.EXPAND -> ExpandViewHolder(parent.inflate(R.layout.expand_view_button))
                .apply {
                    itemView.setOnClickListener {
                        val position = absoluteAdapterPosition
                        val expandItem = items[position] as Item.ExpandItem
                        if (expandItem.expandType !in expanded) {
                            expanded += expandItem.expandType
                            if (expandItem.replace) {
                                items[position - 1] = expandItem.items[0]
                                notifyItemRangeChanged(position - 1, 2)
                            } else {
                                items.addAll(position, expandItem.items)
                                if (position > 0) {
                                    notifyItemRangeInserted(position, expandItem.items.size)
                                    notifyItemChanged(position + expandItem.items.size)
                                }
                            }
                        } else {
                            expanded -= expandItem.expandType
                            if (expandItem.replace) {
                                items[position - 1] = expandItem.items[1]
                                notifyItemRangeChanged(position - 1, 2)
                            } else {
                                items.removeAll(expandItem.items)
                                if (position > 0) {
                                    notifyItemRangeRemoved(
                                        position - expandItem.items.size,
                                        expandItem.items.size,
                                    )
                                    notifyItemChanged(position - expandItem.items.size)
                                }
                            }
                        }
                    }
                }

            ViewType.TEXT -> TextViewHolder(parent.context)
            ViewType.LINK -> LinkViewHolder(parent.inflate(R.layout.link_item)).apply {
                itemView.setOnClickListener {
                    val linkItem = items[absoluteAdapterPosition] as Item.LinkItem
                    if (linkItem.uri?.let { callbacks.onUriClick(it, false) } != true) {
                        linkItem.displayLink?.let { copyLinkToClipboard(itemView, it) }
                    }
                }
                itemView.setOnLongClickListener {
                    val linkItem = items[absoluteAdapterPosition] as Item.LinkItem
                    linkItem.displayLink?.let { copyLinkToClipboard(itemView, it) }
                    true
                }
            }

            ViewType.PERMISSIONS -> PermissionsViewHolder(parent.inflate(R.layout.permissions_item))
                .apply {
                    itemView.setOnClickListener {
                        val permissionsItem = items[absoluteAdapterPosition] as Item.PermissionsItem
                        callbacks.onPermissionsClick(
                            permissionsItem.group?.name,
                            permissionsItem.permissions.map { it.name },
                        )
                    }
                }

            ViewType.RELEASE -> ReleaseViewHolder(parent.inflate(R.layout.release_item)).apply {
                itemView.setOnClickListener {
                    val releaseItem = items[absoluteAdapterPosition] as Item.ReleaseItem
                    callbacks.onReleaseClick(releaseItem.release)
                }
                itemView.setOnLongClickListener {
                    val releaseItem = items[absoluteAdapterPosition] as Item.ReleaseItem
                    copyLinkToClipboard(
                        itemView,
                        releaseItem.release.getDownloadUrl(releaseItem.repository),
                    )
                    true
                }
            }

            ViewType.METADATA -> MetadataViewHolder(parent.inflate(R.layout.metadata_item))

            ViewType.EMPTY -> EmptyViewHolder(parent.context).apply {
                copyRepoAddress.setOnClickListener {
                    repoAddress.text?.let { link ->
                        callbacks.onRequestAddRepository(link.toString())
                    }
                }
            }
        }
    }

    private fun detailHeaderColors(context: Context, packageName: String): Pair<Int, Int> {
        val isDark = StudioThemeUtils.isDarkSurface(context)
        val fallbackAccent = StudioThemeUtils.accentColor(context)
        val rawAccent = AppAccentColors.colorFor(packageName, fallbackAccent)
        val appAccent = AppAccentColors.readableAccent(rawAccent, isDark)
        val surface = StudioThemeUtils.surfaceColor(context)
        val headerBg = AppAccentColors.blend(surface, appAccent, if (isDark) 0.12f else 0.06f)
        return appAccent to headerBg
    }

    override fun onBindViewHolder(holder: RecyclerView.ViewHolder, position: Int) {
        onBindViewHolder(holder, position, emptyList())
    }

    override fun onBindViewHolder(
        holder: RecyclerView.ViewHolder,
        position: Int,
        payloads: List<Any>,
    ) {
        val context = holder.itemView.context
        val item = items[position]
        when (getItemEnumViewType(position)) {
            ViewType.APP_INFO -> {
                holder as AppInfoViewHolder
                item as Item.AppInfoItem
                var showAuthor = item.product.author.name.isNotEmpty()
                val localIcon = AppIconResources.iconFor(item.product.packageName)
                if (localIcon != 0) {
                    holder.icon.load(localIcon)
                } else {
                    val iconUrl =
                        item.product.item().icon(view = holder.icon, repository = item.repository)
                    holder.icon.load(iconUrl) {
                        authentication(item.repository.authentication)
                    }
                }
                val authorText =
                    if (showAuthor) {
                        buildSpannedString {
                            append("by ")
                            bold { append(item.product.author.name) }
                        }
                    } else {
                        buildSpannedString { bold { append(item.product.packageName) } }
                    }
                holder.authorName.text = authorText
                holder.packageName.text = authorText
                if (item.product.author.name.isNotEmpty()) {
                    holder.icon.setOnClickListener {
                        showAuthor = !showAuthor
                        val newText = if (showAuthor) {
                            buildSpannedString {
                                append("by ")
                                bold { append(item.product.author.name) }
                            }
                        } else {
                            buildSpannedString { bold { append(item.product.packageName) } }
                        }
                        holder.textSwitcher.setText(newText)
                    }
                }
                holder.name.text = item.product.name

                // Style 06 per-app accent header bar, tint, eyebrow, and metadata box (no icon border).
                val isDark = StudioThemeUtils.isDarkSurface(context)
                val (appAccent, headerBg) = detailHeaderColors(context, item.product.packageName)
                val surface = StudioThemeUtils.surfaceColor(context)
                holder.accentBar.setBackgroundColor(appAccent)
                holder.headerBody.setBackgroundColor(headerBg)
                holder.eyebrow.text = if (AppAccentColors.isArtCraft(item.product.packageName)) {
                    context.getString(R.string.artcraft_suite_eyebrow)
                } else {
                    item.product.categories.firstOrNull { it != "Community" && it != "Official" }
                        ?.uppercase()
                        ?: item.product.packageName
                }
                holder.eyebrow.setTextColor(appAccent)
                holder.iconRing.background = null
                holder.releaseInfo.background = StudioThemeUtils.makeSharpRect(
                    context = context,
                    fillColor = surface,
                    strokeColor = StudioThemeUtils.outlineColor(context),
                    strokeWidthDp = 1f,
                    radiusDp = 4f,
                )

                holder.version.apply {
                    text = installedItem?.version ?: product?.version
                    if (product?.canUpdate(installedItem) == true) {
                        val updColor = StudioThemeUtils.statusUpdateColor(context)
                        background = StudioThemeUtils.makeSharpRect(
                            context = context,
                            fillColor = AppAccentColors.withAlpha(updColor, if (isDark) 42 else 28),
                            strokeColor = AppAccentColors.withAlpha(updColor, if (isDark) 130 else 110),
                            strokeWidthDp = 1f,
                            radiusDp = 2f,
                        )
                        setPadding(6.dp, 2.dp, 6.dp, 2.dp)
                        setTextColor(updColor)
                    } else {
                        background = null
                        setPadding(0, 0, 0, 0)
                        setTextColor(StudioThemeUtils.textPrimaryColor(context))
                    }
                }
                holder.size.text = DataSize(product?.displayRelease?.size ?: 0).toString()

                holder.downloadsBlockDividier.isGone = item.downloads < 1
                holder.downloadsBlock.isGone = item.downloads < 1
                holder.downloads.text = item.downloads.toString()
                holder.favouriteButton.isChecked = isFavourite
            }

            ViewType.DOWNLOAD_STATUS -> {
                holder as DownloadStatusViewHolder
                item as Item.DownloadStatusItem
                val status = status
                val (appAccent, headerBg) = detailHeaderColors(context, product?.packageName.orEmpty())
                holder.itemView.setBackgroundColor(headerBg)
                holder.progress.setIndicatorColor(appAccent)
                holder.progress.trackColor = AppAccentColors.withAlpha(
                    appAccent,
                    if (StudioThemeUtils.isDarkSurface(context)) 55 else 38,
                )
                val active = status != Status.Idle
                holder.itemView.layoutParams = (
                    holder.itemView.layoutParams ?: RecyclerView.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    )
                ).apply {
                    height = if (active) ViewGroup.LayoutParams.WRAP_CONTENT else 0
                }
                holder.itemView.isVisible = true
                holder.content.isVisible = active
                holder.statusText.isVisible = active
                holder.progress.isVisible = active
                if (status != Status.Idle) {
                    when (status) {
                        is Status.Pending -> {
                            holder.statusText.setText(stringRes.waiting_to_start_download)
                            holder.progress.isIndeterminate = true
                        }

                        is Status.Connecting -> {
                            holder.statusText.setText(stringRes.connecting)
                            holder.progress.isIndeterminate = true
                        }

                        is Status.Downloading -> {
                            holder.statusText.text = context.getString(
                                stringRes.downloading_FORMAT,
                                if (status.total == null) {
                                    status.read.toString()
                                } else {
                                    "${status.read} / ${status.total}"
                                },
                            )
                            holder.progress.isIndeterminate = status.total == null
                            if (status.total != null) {
                                holder.progress.setProgressCompat(
                                    status.read.value percentBy status.total.value,
                                    true,
                                )
                            }
                        }

                        Status.Installing -> {
                            holder.statusText.setText(stringRes.installing)
                            holder.progress.isIndeterminate = true
                        }

                        Status.PendingInstall -> {
                            holder.statusText.setText(stringRes.waiting_to_start_installation)
                            holder.progress.isIndeterminate = true
                        }

                        Status.Idle -> {}
                    }
                }
            }

            ViewType.INSTALL_BUTTON -> {
                holder as InstallButtonViewHolder
                item as Item.InstallButtonItem
                val (_, headerBg) = detailHeaderColors(context, product?.packageName.orEmpty())
                holder.itemView.setBackgroundColor(headerBg)

                holder.incompatibleText.isVisible = incompatibilityReason != null
                holder.incompatibleText.text = incompatibilityReason ?: ""

                val action = action
                holder.button.apply {
                    isEnabled = action != null
                    if (action != null) {
                        icon = context.getDrawableCompat(action.iconResId)
                        setText(action.titleResId)
                        setTextColor(
                            if (action == Action.CANCEL) {
                                holder.actionTintOnCancel
                            } else {
                                holder.actionTintOnNormal
                            },
                        )
                        backgroundTintList = if (action == Action.CANCEL) {
                            holder.actionTintCancel
                        } else {
                            holder.actionTintNormal
                        }
                        strokeColor = if (action == Action.CANCEL) {
                            holder.actionTintCancel
                        } else {
                            holder.actionTintNormal
                        }
                        iconTint = if (action == Action.CANCEL) {
                            holder.actionTintOnCancel
                        } else {
                            holder.actionTintOnNormal
                        }
                    } else {
                        icon = context.getDrawableCompat(drawableRes.ic_cancel)
                        setText(stringRes.cancel)
                        setTextColor(holder.actionTintOnDisabled)
                        backgroundTintList = holder.actionTintDisabled
                        strokeColor = holder.actionTintDisabled
                        iconTint = holder.actionTintOnDisabled
                    }
                }
            }

            ViewType.SCREENSHOT -> {
                holder as ScreenShotViewHolder
                item as Item.ScreenshotItem
                holder.screenshotsRecycler.run {
                    if (layoutManager == null) {
                        setHasFixedSize(true)
                        isNestedScrollingEnabled = false
                        clipToPadding = false
                        val padding = 8.dp
                        setPadding(padding, padding, padding, padding)
                        layoutManager = LinearLayoutManager(context, HORIZONTAL, false)
                    }
                    adapter = ScreenshotsAdapter(
                        onScreenshotClick = callbacks::onScreenshotClick,
                        onVideoClick = callbacks::onVideoClick,
                        packageName = item.packageName,
                        repository = item.repository,
                        screenshots = item.screenshots,
                    )
                }
            }

            ViewType.CUSTOM_BUTTONS -> {
                holder as CustomButtonsViewHolder
                item as Item.CustomButtonsItem
                holder.buttonsRecycler.run {
                    if (layoutManager == null) {
                        setHasFixedSize(true)
                        isNestedScrollingEnabled = false
                        clipToPadding = false
                        val padding = 8.dp
                        setPadding(padding, 0, padding, padding)
                        layoutManager =
                            LinearLayoutManager(context, HORIZONTAL, false)
                    }
                    if (adapter == null) {
                        adapter = CustomButtonsAdapter(
                            buttons = item.buttons,
                            product = product!!,
                            onButtonClick = { url -> callbacks.onCustomButtonClick(url) },
                        )
                    }
                }
            }

            ViewType.SWITCH -> {
                holder as SwitchViewHolder
                item as Item.SwitchItem
                val (checked, enabled) = when (item.switchType) {
                    SwitchType.IGNORE_ALL_UPDATES -> {
                        val productPreference = ProductPreferences[item.packageName]
                        Pair(productPreference.ignoreUpdates, true)
                    }

                    SwitchType.IGNORE_THIS_UPDATE -> {
                        val productPreference = ProductPreferences[item.packageName]
                        Pair(
                            productPreference.ignoreUpdates ||
                                productPreference.ignoreVersionCode == item.versionCode,
                            !productPreference.ignoreUpdates,
                        )
                    }
                }
                with(holder) {
                    switch.setText(item.switchType.titleResId)
                    switch.isChecked = checked
                    statefulViews.forEach { it.isEnabled = enabled }
                }
            }

            ViewType.SECTION -> {
                holder as SectionViewHolder
                item as Item.SectionItem

                val expandable = item.items.isNotEmpty() || item.collapseCount > 0
                holder.itemView.isEnabled = expandable
                holder.itemView.let {
                    it.setPadding(
                        it.paddingLeft,
                        it.paddingTop,
                        it.paddingRight,
                        if (expandable) it.paddingTop else 0,
                    )
                }
                val color = context.getColorFromAttr(item.sectionType.colorAttrResId)
                holder.title.setTextColor(color)
                holder.title.text = context.getString(item.sectionType.titleResId)

                if (item.sectionType == SectionType.VERSIONS) {
                    holder.helpIcon.isVisible = true
                    holder.helpIcon.imageTintList = color

                    holder.helpIcon.setOnClickListener { anchor ->
                        showRbInfoPopup(anchor)
                    }
                } else {
                    holder.helpIcon.isVisible = false
                    holder.helpIcon.setOnClickListener(null)
                }

                holder.icon.isVisible = expandable
                holder.icon.scaleY = if (item.collapseCount > 0) -1f else 1f
                holder.icon.imageTintList = color
            }

            ViewType.EXPAND -> {
                holder as ExpandViewHolder
                item as Item.ExpandItem
                holder.button.text = if (item.expandType !in expanded) {
                    when (item.expandType) {
                        ExpandType.VERSIONS -> context.getString(stringRes.show_older_versions)
                        else -> context.getString(stringRes.show_more)
                    }
                } else {
                    context.getString(stringRes.show_less)
                }
            }

            ViewType.TEXT -> {
                holder as TextViewHolder
                item as Item.TextItem
                holder.text.text = item.text
            }

            ViewType.LINK -> {
                holder as LinkViewHolder
                item as Item.LinkItem
                val layoutParams = holder.itemView.layoutParams as RecyclerView.LayoutParams
                layoutParams.topMargin =
                    if (position > 0 && items[position - 1] !is Item.LinkItem) {
                        -context.resources.sizeScaled(8)
                    } else {
                        0
                    }
                holder.itemView.isEnabled = item.uri != null
                holder.icon.setImageResource(item.iconResId)
                holder.icon.imageTintList =
                    context.getColorFromAttr(MaterialR.attr.colorSecondary)
                holder.text.text = item.getTitle(context)
                holder.link.isVisible = item.uri != null
                holder.link.text = item.displayLink
            }

            ViewType.PERMISSIONS -> {
                holder as PermissionsViewHolder
                item as Item.PermissionsItem
                val layoutParams = holder.itemView.layoutParams as RecyclerView.LayoutParams
                layoutParams.topMargin =
                    if (position > 0 && items[position - 1] !is Item.PermissionsItem) {
                        -context.resources.sizeScaled(8)
                    } else {
                        0
                    }
                val packageManager = context.packageManager
                holder.icon.setImageDrawable(
                    if (item.group != null && item.group.icon != 0) {
                        item.group.loadUnbadgedIcon(packageManager)
                    } else {
                        null
                    } ?: context.getMutatedIcon(drawableRes.ic_perm_device_information),
                )
                val localCache = PackageItemResolver.LocalCache()
                val labels = item.permissions.map { permission ->
                    val labelFromPackage =
                        PackageItemResolver.loadLabel(context, localCache, permission)
                    val label = labelFromPackage ?: run {
                        val prefixes =
                            listOf("android.permission.", "com.android.browser.permission.")
                        prefixes.find { permission.name.startsWith(it) }?.let { it ->
                            val transform = permission.name.substring(it.length)
                            if (transform.matches("[A-Z_]+".toRegex())) {
                                transform.split("_")
                                    .joinToString(separator = " ") { it.lowercase(Locale.US) }
                            } else {
                                null
                            }
                        }
                    }
                    if (label == null) {
                        Pair(false, permission.name)
                    } else {
                        Pair(
                            true,
                            label.first().uppercaseChar() + label.substring(1, label.length),
                        )
                    }
                }
                val builder = SpannableStringBuilder()
                (
                    labels.asSequence().filter { it.first } + labels.asSequence()
                        .filter { !it.first }
                    ).forEach {
                        if (builder.isNotEmpty()) {
                            builder.append("\n\n")
                            builder.setSpan(
                                RelativeSizeSpan(1f / 3f),
                                builder.length - 2,
                                builder.length,
                                SpannableStringBuilder.SPAN_EXCLUSIVE_EXCLUSIVE,
                            )
                        }
                        builder.append(it.second)
                        if (!it.first) {
                            // Replace dots with spans to enable word wrap
                            it.second.asSequence()
                                .mapIndexedNotNull { index, c -> if (c == '.') index else null }
                                .map { index -> index + builder.length - it.second.length }
                                .forEach { index ->
                                    builder.setSpan(
                                        DotSpan(),
                                        index,
                                        index + 1,
                                        SpannableStringBuilder.SPAN_EXCLUSIVE_EXCLUSIVE,
                                    )
                                }
                        }
                    }
                holder.text.text = builder
            }

            ViewType.RELEASE -> {
                holder as ReleaseViewHolder
                item as Item.ReleaseItem
                val incompatibility = item.release.incompatibilities.firstOrNull()
                val singlePlatform =
                    if (item.release.platforms.size == 1) item.release.platforms.first() else null
                val installed = installedItem?.versionCode == item.release.versionCode &&
                    installedItem?.signature == item.release.signature
                val suggested =
                    incompatibility == null && item.release.selected && item.selectedRepository

                if (suggested) {
                    holder.itemView.apply {
                        background = context.corneredBackground
                        backgroundTintList =
                            holder.itemView.context.getColorFromAttr(MaterialR.attr.colorSurfaceContainerHigh)
                    }
                } else {
                    holder.itemView.background = null
                }
                holder.version.text =
                    "${item.release.version} · ${item.release.versionCode}"

                with(holder.status) {
                    isVisible = installed || suggested
                    setText(
                        when {
                            installed -> stringRes.installed
                            suggested -> stringRes.suggested
                            else -> stringRes.unknown
                        },
                    )
                    background = context.corneredBackground
                    setPadding(15, 15, 15, 15)
                    if (installed) {
                        backgroundTintList =
                            context.getColorFromAttr(MaterialR.attr.colorSecondaryContainer)
                        setTextColor(context.getColorFromAttr(MaterialR.attr.colorOnSecondaryContainer))
                    } else {
                        backgroundTintList =
                            context.getColorFromAttr(MaterialR.attr.colorPrimaryContainer)
                        setTextColor(context.getColorFromAttr(MaterialR.attr.colorOnPrimaryContainer))
                    }
                }

                when (item.reproducible) {
                    Reproducible.TRUE -> {
                        holder.rbBadge.isVisible = true
                        holder.rbBadge.load(R.drawable.ic_verified)
                    }

                    Reproducible.FALSE -> {
                        holder.rbBadge.isVisible = true
                        holder.rbBadge.load(R.drawable.ic_verified_off)
                    }

                    Reproducible.UNKNOWN -> {
                        holder.rbBadge.isVisible = true
                        holder.rbBadge.load(R.drawable.ic_verified_off)
                        holder.rbBadge.imageTintList =
                            context.getColorFromAttr(MaterialR.attr.colorTertiary)
                    }

                    Reproducible.NO_DATA -> holder.rbBadge.isGone = true
                }

                val builderName = product?.author?.name?.takeIf { it.isNotBlank() } ?: item.repository.name
                holder.source.text = "Build: $builderName · ${item.repository.name}"
                holder.added.text = formatDate(item.release.added)
                holder.size.text = DataSize(item.release.size).toString()
                holder.signature.isVisible =
                    item.showSignature && item.release.signature.isNotEmpty()
                if (item.showSignature && item.release.signature.isNotEmpty()) {
                    val bytes =
                        item.release.signature
                            .uppercase(Locale.US)
                            .windowed(2, 2, false)
                    val signature = bytes.joinToString(separator = " ")
                    holder.signature.text = signature
                    holder.signature.setOnClickListener {
                        copyLinkToClipboard(it, signature, stringRes.copied_to_clipboard)
                    }
                }
                with(holder.compatibility) {
                    val abiText = if (item.release.platforms.isNotEmpty()) {
                        "ABIs: ${item.release.platforms.joinToString(", ")}"
                    } else {
                        null
                    }
                    isVisible = incompatibility != null || singlePlatform != null || abiText != null
                    if (incompatibility != null) {
                        setTextColor(context.getColorFromAttr(MaterialR.attr.colorErrorContainer))
                        text = when (incompatibility) {
                            is Release.Incompatibility.MinSdk,
                            is Release.Incompatibility.MaxSdk,
                                -> context.getString(
                                stringRes.incompatible_with_FORMAT,
                                Android.name,
                            )

                            is Release.Incompatibility.Platform -> context.getString(
                                stringRes.incompatible_with_FORMAT,
                                Android.primaryPlatform ?: context.getString(stringRes.unknown),
                            )

                            is Release.Incompatibility.Feature -> context.getString(
                                stringRes.requires_FORMAT,
                                incompatibility.feature,
                            )
                        }
                    } else if (singlePlatform != null) {
                        setTextColor(context.getColorFromAttr(android.R.attr.textColorSecondary))
                        text = context.getString(
                            stringRes.only_compatible_with_FORMAT,
                            singlePlatform,
                        )
                    } else if (abiText != null) {
                        setTextColor(context.getColorFromAttr(android.R.attr.textColorSecondary))
                        text = abiText
                    }
                }
                with(holder.sdkVer) {
                    val targetSdkVersion = sdkName[item.release.targetSdkVersion]
                        ?: context.getString(
                            stringRes.label_unknown_sdk,
                            item.release.targetSdkVersion,
                        )
                    val minSdkVersion = sdkName[item.release.minSdkVersion]
                        ?: context.getString(
                            stringRes.label_unknown_sdk,
                            item.release.minSdkVersion,
                        )
                    text = context.getString(
                        stringRes.label_sdk_version,
                        targetSdkVersion,
                        minSdkVersion,
                    )
                }
                val enabled = status == Status.Idle
                holder.statefulViews.forEach { it.isEnabled = enabled }
            }

            ViewType.METADATA -> {
                holder as MetadataViewHolder
                item as Item.MetadataItem
                val release = item.release
                val product = item.product
                holder.version.text = "${product.version} (${release.versionCode})"
                holder.size.text = DataSize(release.size).toString()
                holder.abis.text = release.platforms.joinToString(", ").ifEmpty { "universal" }
                holder.releaseTag.text = product.releaseTag.ifEmpty { "—" }
                holder.builder.text = product.author.name.ifEmpty { "—" }
                val sourceUrl = product.source.ifEmpty { "—" }
                holder.source.text = sourceUrl
                holder.source.setOnClickListener {
                    if (product.source.isNotEmpty()) {
                        callbacks.onUriClick(product.source.toUri(), true)
                    }
                }
                holder.source.setOnLongClickListener {
                    if (product.source.isNotEmpty()) {
                        copyLinkToClipboard(it, product.source)
                    }
                    product.source.isNotEmpty()
                }
                holder.license.text = product.licenses.joinToString(", ").ifEmpty { "—" }
                holder.hash.text = release.hash.ifEmpty { "—" }
                holder.hash.setOnClickListener {
                    if (release.hash.isNotEmpty()) {
                        copyLinkToClipboard(it, release.hash, stringRes.copied_to_clipboard)
                    }
                }
            }

            ViewType.EMPTY -> {
                holder as EmptyViewHolder
                item as Item.EmptyItem
                holder.packageName.text = item.packageName
                if (item.repoAddress != null) {
                    holder.repoTitle.setText(stringRes.repository_not_found)
                    holder.repoAddress.text = item.repoAddress
                }
            }
        }
    }

    private fun copyLinkToClipboard(
        view: View,
        link: String,
        snackbarText: Int = stringRes.link_copied_to_clipboard,
    ) {
        view.context.copyToClipboard(link)
        Snackbar.make(view, snackbarText, Snackbar.LENGTH_SHORT).show()
    }

    private fun showRbInfoPopup(anchor: View) {
        val content = LayoutInflater.from(anchor.context)
            .inflate(R.layout.popup_rb_info, anchor.rootView as? ViewGroup, false)

        val popup = PopupWindow(
            content,
            ViewGroup.LayoutParams.WRAP_CONTENT,
            ViewGroup.LayoutParams.WRAP_CONTENT,
            true,
        ).apply {
            isOutsideTouchable = true
            setBackgroundDrawable(Color.TRANSPARENT.toDrawable())
        }

        content.findViewById<TextView>(R.id.rb_learn_more).setOnClickListener {
            callbacks.onUriClick(RB_DEFINITION_URL.toUri(), false)
            popup.dismiss()
        }

        popup.showAsDropDown(anchor)
    }

    private class DotSpan : ReplacementSpan() {
        override fun getSize(
            paint: Paint,
            text: CharSequence?,
            start: Int,
            end: Int,
            fm: Paint.FontMetricsInt?,
        ): Int {
            return paint.measureText(".").roundToInt()
        }

        override fun draw(
            canvas: Canvas,
            text: CharSequence?,
            start: Int,
            end: Int,
            x: Float,
            top: Int,
            y: Int,
            bottom: Int,
            paint: Paint,
        ) {
            canvas.drawText(".", x, y.toFloat(), paint)
        }
    }

    @Parcelize
    class SavedState internal constructor(internal val expanded: Set<ExpandType>) : Parcelable

    fun saveState(): SavedState? {
        return if (expanded.isNotEmpty()) {
            SavedState(expanded)
        } else {
            null
        }
    }

    fun restoreState(savedState: SavedState) {
        expanded.clear()
        expanded += savedState.expanded
    }
}

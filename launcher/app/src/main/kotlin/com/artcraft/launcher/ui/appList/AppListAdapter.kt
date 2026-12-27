package com.artcraft.launcher.ui.appList

import android.annotation.SuppressLint
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Color
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.ProgressBar
import android.widget.TextView
import androidx.core.view.isVisible
import androidx.recyclerview.widget.RecyclerView
import coil3.load
import com.artcraft.launcher.R
import com.artcraft.launcher.database.Database
import com.artcraft.launcher.model.ProductItem
import com.artcraft.launcher.model.Repository
import com.artcraft.launcher.network.DataSize
import com.artcraft.launcher.ui.studio.StudioCardDrawable
import com.artcraft.launcher.ui.studio.StudioThemeUtils
import com.artcraft.launcher.utility.common.extension.authentication
import com.artcraft.launcher.utility.common.extension.dp
import com.artcraft.launcher.utility.common.extension.getColorFromAttr
import com.artcraft.launcher.utility.common.extension.inflate
import com.artcraft.launcher.utility.common.extension.setTextSizeScaled
import com.artcraft.launcher.utility.common.log
import com.artcraft.launcher.utility.common.nullIfEmpty
import com.artcraft.launcher.utility.extension.resources.TypefaceExtra
import com.artcraft.launcher.widget.CursorRecyclerAdapter
import com.google.android.material.R as MaterialR
import com.google.android.material.button.MaterialButton
import com.google.android.material.imageview.ShapeableImageView
import kotlin.system.measureTimeMillis

class AppListAdapter(
    private val source: AppListFragment.Source,
    private val onClick: (packageName: String) -> Unit,
) : CursorRecyclerAdapter<AppListAdapter.ViewType, RecyclerView.ViewHolder>() {

    enum class ViewType { PRODUCT, LOADING, EMPTY }

    private inner class ProductViewHolder(itemView: View) : RecyclerView.ViewHolder(itemView) {
        val cardRoot = itemView.findViewById<FrameLayout>(R.id.card_root)!!
        val name = itemView.findViewById<TextView>(R.id.name)!!
        val statusPill = itemView.findViewById<TextView>(R.id.status_pill)!!
        val suiteTag = itemView.findViewById<TextView>(R.id.suite_tag)!!
        val status = itemView.findViewById<TextView>(R.id.status)!!
        val summary = itemView.findViewById<TextView>(R.id.summary)!!
        val icon = itemView.findViewById<ShapeableImageView>(R.id.icon)!!
        val builder = itemView.findViewById<TextView>(R.id.builder)!!
        val action = itemView.findViewById<View>(R.id.action)!!
        val divider = itemView.findViewById<View>(R.id.card_divider)!!

        init {
            val open = View.OnClickListener {
                val pos = absoluteAdapterPosition
                if (pos != RecyclerView.NO_POSITION) {
                    log(measureTimeMillis { onClick(getPackageName(pos)) }, "Bench")
                }
            }
            itemView.setOnClickListener(open)
            action.setOnClickListener(open)
        }
    }

    private class LoadingViewHolder(context: Context) :
        RecyclerView.ViewHolder(FrameLayout(context)) {
        init {
            with(itemView as FrameLayout) {
                addView(
                    ProgressBar(context),
                    FrameLayout.LayoutParams(
                        FrameLayout.LayoutParams.WRAP_CONTENT,
                        FrameLayout.LayoutParams.WRAP_CONTENT,
                    ).apply { gravity = Gravity.CENTER },
                )
                layoutParams = RecyclerView.LayoutParams(
                    RecyclerView.LayoutParams.MATCH_PARENT,
                    RecyclerView.LayoutParams.MATCH_PARENT,
                )
            }
        }
    }

    private class EmptyViewHolder(context: Context) :
        RecyclerView.ViewHolder(TextView(context)) {
        val text: TextView
            get() = itemView as TextView

        init {
            with(itemView as TextView) {
                gravity = Gravity.CENTER
                setPadding(24.dp, 40.dp, 24.dp, 40.dp)
                typeface = TypefaceExtra.light
                setTextColor(StudioThemeUtils.textSecondaryColor(context))
                setTextSizeScaled(16)
                layoutParams = RecyclerView.LayoutParams(
                    RecyclerView.LayoutParams.MATCH_PARENT,
                    RecyclerView.LayoutParams.WRAP_CONTENT,
                )
            }
        }
    }

    companion object {
        private const val PAYLOAD_SELECTION = "selection"
    }

    var repositories: Map<Long, Repository> = emptyMap()
        @SuppressLint("NotifyDataSetChanged")
        set(value) {
            field = value
            notifyDataSetChanged()
        }

    var selectedPackageName: String? = null
        set(value) {
            if (field == value) return
            val oldPkg = field
            field = value
            val count = super.getItemCount()
            if (count <= 0) return
            for (pos in 0 until count) {
                val pkg = getPackageName(pos)
                if (pkg == oldPkg || pkg == value) {
                    notifyItemChanged(pos, PAYLOAD_SELECTION)
                }
            }
        }

    var emptyText: String = ""
        @SuppressLint("NotifyDataSetChanged")
        set(value) {
            if (field != value) {
                field = value
                if (isEmpty) {
                    notifyDataSetChanged()
                }
            }
        }

    override val viewTypeClass: Class<ViewType>
        get() = ViewType::class.java

    private val isEmpty: Boolean
        get() = super.getItemCount() == 0

    override fun getItemCount(): Int = if (isEmpty) 1 else super.getItemCount()
    override fun getItemId(position: Int): Long = if (isEmpty) -1 else super.getItemId(position)

    override fun getItemEnumViewType(position: Int): ViewType {
        return when {
            !isEmpty -> ViewType.PRODUCT
            cursor == null -> ViewType.LOADING
            else -> ViewType.EMPTY
        }
    }

    private fun getPackageName(position: Int): String {
        return Database.ProductAdapter.transformPackageName(moveTo(position.coerceAtLeast(0)))
    }

    private fun getProductItem(position: Int): ProductItem {
        return Database.ProductAdapter.transformItem(moveTo(position.coerceAtLeast(0)))
    }

    override fun onCreateViewHolder(
        parent: ViewGroup,
        viewType: ViewType,
    ): RecyclerView.ViewHolder {
        return when (viewType) {
            ViewType.PRODUCT -> ProductViewHolder(parent.inflate(R.layout.product_item))
            ViewType.LOADING -> LoadingViewHolder(parent.context)
            ViewType.EMPTY -> EmptyViewHolder(parent.context)
        }
    }

    override fun onBindViewHolder(
        holder: RecyclerView.ViewHolder,
        position: Int,
        payloads: MutableList<Any>,
    ) {
        if (payloads.isNotEmpty() && payloads.all { it == PAYLOAD_SELECTION } &&
            holder is ProductViewHolder && getItemEnumViewType(position) == ViewType.PRODUCT
        ) {
            applySelectionStyle(holder, getProductItem(position))
        } else {
            super.onBindViewHolder(holder, position, payloads)
        }
    }

    private fun applySelectionStyle(holder: ProductViewHolder, productItem: ProductItem) {
        val context = holder.itemView.context
        val isDark = StudioThemeUtils.isDarkSurface(context)
        val defaultAccent = StudioThemeUtils.accentColor(context)
        val rawAccent = AppAccentColors.colorFor(productItem.packageName, defaultAccent)
        val appAccent = AppAccentColors.readableAccent(rawAccent, isDark)
        val isSelected = productItem.packageName == selectedPackageName
        val surface = StudioThemeUtils.surfaceColor(context)
        val border = StudioThemeUtils.outlineColor(context)
        val isInstalled = productItem.installedVersion.nullIfEmpty() != null

        holder.cardRoot.background = StudioCardDrawable(
            context = context,
            surfaceColor = surface,
            borderColor = border,
            accentColor = appAccent,
            selected = isSelected,
            isDark = isDark,
        )
        holder.divider.setBackgroundColor(
            if (isSelected) {
                AppAccentColors.withAlpha(appAccent, if (isDark) 70 else 55)
            } else {
                StudioThemeUtils.outlineVariantColor(context)
            },
        )
        if (holder.suiteTag.isVisible) {
            holder.suiteTag.setTextColor(
                if (isSelected) appAccent else StudioThemeUtils.textSecondaryColor(context),
            )
        }
        val actionButton = holder.action as? MaterialButton
        if (actionButton != null) {
            val onAccent = StudioThemeUtils.onAccentColor(context)
            when {
                productItem.canUpdate -> {
                    actionButton.text = context.getString(R.string.update)
                    actionButton.backgroundTintList = ColorStateList.valueOf(defaultAccent)
                    actionButton.strokeColor = ColorStateList.valueOf(defaultAccent)
                    actionButton.setTextColor(onAccent)
                }

                isInstalled -> {
                    actionButton.text = context.getString(R.string.launch)
                    actionButton.backgroundTintList = ColorStateList.valueOf(Color.TRANSPARENT)
                    actionButton.strokeColor = ColorStateList.valueOf(
                        if (isSelected) appAccent else border,
                    )
                    actionButton.setTextColor(
                        if (isSelected) appAccent else StudioThemeUtils.textPrimaryColor(context),
                    )
                }

                else -> {
                    val buttonAccent = if (isSelected) appAccent else defaultAccent
                    actionButton.text = context.getString(R.string.install)
                    actionButton.backgroundTintList = ColorStateList.valueOf(
                        AppAccentColors.withAlpha(buttonAccent, if (isDark) 32 else 18),
                    )
                    actionButton.strokeColor = ColorStateList.valueOf(buttonAccent)
                    actionButton.setTextColor(buttonAccent)
                }
            }
        }
    }

    override fun onBindViewHolder(holder: RecyclerView.ViewHolder, position: Int) {
        when (getItemEnumViewType(position)) {
            ViewType.PRODUCT -> {
                holder as ProductViewHolder
                val productItem = getProductItem(position)
                val context = holder.itemView.context
                val isDark = StudioThemeUtils.isDarkSurface(context)
                val isInstalled = productItem.installedVersion.nullIfEmpty() != null

                holder.name.text = productItem.name
                holder.suiteTag.isVisible = AppAccentColors.isArtCraft(productItem.packageName)
                applySelectionStyle(holder, productItem)

                holder.summary.text = productItem.summary
                holder.summary.isVisible = productItem.summary.isNotEmpty() &&
                    productItem.name != productItem.summary

                val localIcon = AppIconResources.iconFor(productItem.packageName)
                if (localIcon != 0) {
                    holder.icon.load(localIcon)
                } else {
                    val repository = repositories[productItem.repositoryId]
                    if (repository != null) {
                        val iconUrl = productItem.icon(view = holder.icon, repository = repository)
                        holder.icon.load(iconUrl) {
                            authentication(repository.authentication)
                        }
                    }
                }

                // Status pill (UPDATE / INSTALLED)
                when {
                    productItem.canUpdate -> {
                        val updColor = StudioThemeUtils.statusUpdateColor(context)
                        holder.statusPill.isVisible = true
                        holder.statusPill.text = context.getString(R.string.update_badge)
                        holder.statusPill.setTextColor(updColor)
                        holder.statusPill.background = StudioThemeUtils.makeSharpRect(
                            context = context,
                            fillColor = AppAccentColors.withAlpha(updColor, if (isDark) 40 else 28),
                            strokeColor = AppAccentColors.withAlpha(updColor, if (isDark) 130 else 110),
                            strokeWidthDp = 1f,
                            radiusDp = 2f,
                        )
                    }

                    isInstalled -> {
                        val okColor = StudioThemeUtils.statusOkColor(context)
                        holder.statusPill.isVisible = true
                        holder.statusPill.text = context.getString(R.string.installed_badge)
                        holder.statusPill.setTextColor(okColor)
                        holder.statusPill.background = StudioThemeUtils.makeSharpRect(
                            context = context,
                            fillColor = AppAccentColors.withAlpha(okColor, if (isDark) 36 else 24),
                            strokeColor = AppAccentColors.withAlpha(okColor, if (isDark) 120 else 95),
                            strokeWidthDp = 1f,
                            radiusDp = 2f,
                        )
                    }

                    else -> {
                        holder.statusPill.isVisible = false
                    }
                }

                val versionText = if (source == AppListFragment.Source.UPDATES || productItem.canUpdate) {
                    productItem.version
                } else {
                    productItem.installedVersion.nullIfEmpty() ?: productItem.version
                }
                holder.status.text = buildString {
                    append(versionText)
                    if (productItem.releaseTag.isNotBlank()) {
                        append(" (")
                        append(productItem.releaseTag)
                        append(')')
                    }
                    if (productItem.size > 0) {
                        append(" · ")
                        append(DataSize(productItem.size))
                    }
                }
                holder.status.setTextColor(
                    if (productItem.canUpdate) {
                        StudioThemeUtils.statusUpdateColor(context)
                    } else {
                        StudioThemeUtils.textSecondaryColor(context)
                    },
                )

                val builderText = buildString {
                    if (productItem.builder.isNotBlank()) {
                        append("by ")
                        append(productItem.builder)
                    }
                    val repo = productItem.source
                        .removePrefix("https://github.com/")
                        .removePrefix("http://github.com/")
                        .trimEnd('/')
                    if (repo.isNotBlank()) {
                        if (isNotEmpty()) append(" · ")
                        append(repo)
                    }
                }
                holder.builder.text = builderText
                holder.builder.isVisible = builderText.isNotBlank()

                val enabled = productItem.compatible || productItem.installedVersion.isNotEmpty()
                holder.name.isEnabled = enabled
                holder.status.isEnabled = enabled
                holder.summary.isEnabled = enabled
                holder.cardRoot.alpha = if (enabled) 1f else 0.58f
            }

            ViewType.LOADING -> {
                // Do nothing
            }

            ViewType.EMPTY -> {
                holder as EmptyViewHolder
                holder.text.text = emptyText
            }
        }
    }
}

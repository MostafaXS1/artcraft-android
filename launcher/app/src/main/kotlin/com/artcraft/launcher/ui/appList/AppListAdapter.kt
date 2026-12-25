package com.artcraft.launcher.ui.appList

import android.annotation.SuppressLint
import android.content.Context
import android.content.res.ColorStateList
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.ProgressBar
import android.widget.TextView
import androidx.core.view.isVisible
import androidx.recyclerview.widget.RecyclerView
import coil3.load
import com.google.android.material.imageview.ShapeableImageView
import com.artcraft.launcher.R
import com.artcraft.launcher.database.Database
import com.artcraft.launcher.model.ProductItem
import com.artcraft.launcher.model.Repository
import com.artcraft.launcher.network.DataSize
import com.artcraft.launcher.utility.common.extension.authentication
import com.artcraft.launcher.utility.common.extension.corneredBackground
import com.artcraft.launcher.utility.common.extension.dp
import com.artcraft.launcher.utility.common.extension.getColorFromAttr
import com.artcraft.launcher.utility.common.extension.inflate
import com.artcraft.launcher.utility.common.extension.setTextSizeScaled
import com.artcraft.launcher.utility.common.log
import com.artcraft.launcher.utility.common.nullIfEmpty
import com.artcraft.launcher.utility.extension.resources.TypefaceExtra
import com.artcraft.launcher.widget.CursorRecyclerAdapter
import kotlin.system.measureTimeMillis
import com.google.android.material.R as MaterialR

class AppListAdapter(
    private val source: AppListFragment.Source,
    private val onClick: (packageName: String) -> Unit,
) : CursorRecyclerAdapter<AppListAdapter.ViewType, RecyclerView.ViewHolder>() {

    enum class ViewType { PRODUCT, LOADING, EMPTY }

    private inner class ProductViewHolder(itemView: View) : RecyclerView.ViewHolder(itemView) {
        val name = itemView.findViewById<TextView>(R.id.name)!!
        val status = itemView.findViewById<TextView>(R.id.status)!!
        val summary = itemView.findViewById<TextView>(R.id.summary)!!
        val icon = itemView.findViewById<ShapeableImageView>(R.id.icon)!!
        val builder = itemView.findViewById<TextView>(R.id.builder)!!
        val action = itemView.findViewById<View>(R.id.action)!!

        init {
            val open = View.OnClickListener {
                log(measureTimeMillis { onClick(getPackageName(absoluteAdapterPosition)) }, "Bench")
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
                setPadding(20.dp, 20.dp, 20.dp, 20.dp)
                typeface = TypefaceExtra.light
                setTextColor(context.getColorFromAttr(MaterialR.attr.colorTertiary))
                setTextSizeScaled(20)
                layoutParams = RecyclerView.LayoutParams(
                    RecyclerView.LayoutParams.MATCH_PARENT,
                    RecyclerView.LayoutParams.MATCH_PARENT,
                )
            }
        }
    }

    var repositories: Map<Long, Repository> = emptyMap()
        set(value) {
            field = value
            notifyDataSetChanged()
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

    private var updateBackground: ColorStateList? = null
    private var updateForeground: ColorStateList? = null
    private var installedBackground: ColorStateList? = null
    private var installedForeground: ColorStateList? = null
    private var defaultForeground: ColorStateList? = null

    override fun onBindViewHolder(holder: RecyclerView.ViewHolder, position: Int) {
        when (getItemEnumViewType(position)) {
            ViewType.PRODUCT -> {
                holder as ProductViewHolder
                val productItem = getProductItem(position)
                holder.name.text = productItem.name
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
                val versionText = if (source == AppListFragment.Source.UPDATES || productItem.canUpdate) {
                    productItem.version
                } else {
                    productItem.installedVersion.nullIfEmpty() ?: productItem.version
                }
                with(holder.status) {
                    text = buildString {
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
                    background = null
                    setPadding(0, 0, 0, 0)
                    setTextColor(
                        if (productItem.canUpdate) {
                            context.getColorFromAttr(MaterialR.attr.colorTertiary)
                        } else {
                            context.getColorFromAttr(android.R.attr.textColorSecondary)
                        },
                    )
                }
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
                        if (isNotEmpty()) append("  ·  ")
                        append(repo)
                    }
                }
                holder.builder.text = builderText
                holder.builder.isVisible = builderText.isNotBlank()
                val isInstalled = productItem.installedVersion.nullIfEmpty() != null
                val viewContext = holder.itemView.context
                val actionButton =
                    holder.action as? com.google.android.material.button.MaterialButton
                if (actionButton != null) {
                    val isAccentAction = productItem.canUpdate || !isInstalled
                    val accentColor =
                        viewContext.getColorFromAttr(MaterialR.attr.colorTertiary)
                    val outlineColor =
                        viewContext.getColorFromAttr(MaterialR.attr.colorOutline)
                    actionButton.text = when {
                        productItem.canUpdate -> viewContext.getString(R.string.update)
                        isInstalled -> viewContext.getString(R.string.launch)
                        else -> viewContext.getString(R.string.install)
                    }
                    actionButton.strokeColor = if (isAccentAction) accentColor else outlineColor
                    actionButton.setTextColor(
                        if (isAccentAction) {
                            accentColor
                        } else {
                            viewContext.getColorFromAttr(android.R.attr.textColorPrimary)
                        },
                    )
                    actionButton.backgroundTintList =
                        ColorStateList.valueOf(viewContext.getColor(android.R.color.transparent))
                }
                val enabled = productItem.compatible || productItem.installedVersion.isNotEmpty()
                holder.name.isEnabled = enabled
                holder.status.isEnabled = enabled
                holder.summary.isEnabled = enabled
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

package com.anything.launcher.ui.studio

import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.content.ContextCompat
import androidx.core.content.res.ResourcesCompat
import androidx.core.graphics.ColorUtils
import com.anything.launcher.R
import com.anything.launcher.utility.common.extension.dp
import com.anything.launcher.utility.common.extension.getColorFromAttr
import com.google.android.material.R as MaterialR

/**
 * Shared styling helpers for the Android-Anything Studio Grid (Blue) theme (Style 06).
 */
object StudioThemeUtils {

    fun isDarkSurface(context: Context): Boolean {
        val bg = context.getColorFromAttr(android.R.attr.colorBackground).defaultColor
        return ColorUtils.calculateLuminance(bg) < 0.5
    }

    fun accentColor(context: Context): Int =
        context.getColorFromAttr(android.R.attr.colorPrimary).defaultColor

    fun dpPx(context: Context, dp: Int): Int =
        (dp * context.resources.displayMetrics.density).toInt()

    fun onAccentColor(context: Context): Int =
        context.getColorFromAttr(MaterialR.attr.colorOnPrimary).defaultColor

    fun surfaceColor(context: Context): Int =
        context.getColorFromAttr(MaterialR.attr.colorSurface).defaultColor

    fun surfaceRaisedColor(context: Context): Int =
        context.getColorFromAttr(MaterialR.attr.colorSurfaceVariant).defaultColor

    fun outlineColor(context: Context): Int =
        context.getColorFromAttr(MaterialR.attr.colorOutline).defaultColor

    fun outlineVariantColor(context: Context): Int =
        context.getColorFromAttr(MaterialR.attr.colorOutlineVariant).defaultColor

    fun textPrimaryColor(context: Context): Int =
        context.getColorFromAttr(android.R.attr.textColorPrimary).defaultColor

    fun textSecondaryColor(context: Context): Int =
        context.getColorFromAttr(android.R.attr.textColorSecondary).defaultColor

    fun statusUpdateColor(context: Context): Int = ContextCompat.getColor(
        context,
        if (isDarkSurface(context)) R.color.studio_status_update_dark else R.color.studio_status_update_light,
    )

    fun statusOkColor(context: Context): Int = ContextCompat.getColor(
        context,
        if (isDarkSurface(context)) R.color.studio_status_ok_dark else R.color.studio_status_ok_light,
    )

    fun makeSharpRect(
        context: Context,
        fillColor: Int,
        strokeColor: Int = Color.TRANSPARENT,
        strokeWidthDp: Float = 1f,
        radiusDp: Float = 3f,
    ): GradientDrawable = GradientDrawable().apply {
        shape = GradientDrawable.RECTANGLE
        cornerRadius = radiusDp * context.resources.displayMetrics.density
        setColor(fillColor)
        if (strokeColor != Color.TRANSPARENT && strokeWidthDp > 0f) {
            setStroke((strokeWidthDp * context.resources.displayMetrics.density).toInt().coerceAtLeast(1), strokeColor)
        }
    }

    /**
     * Editorial header lockup for Android-Anything: the green Android-head "A" mark beside
     * the product name and mono directory subtitle.
     */
    fun createBrandLockup(context: Context): View {
        val archivo = ResourcesCompat.getFont(context, R.font.archivo_variable)
        val geistMono = ResourcesCompat.getFont(context, R.font.geist_mono_variable)
        val isCompact = context.resources.configuration.screenWidthDp < 420
        val markSize = if (isCompact) 26 else 30
        return LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            addView(
                ImageView(context).apply {
                    setImageResource(R.drawable.ic_brand_mark)
                    contentDescription = null
                    scaleType = ImageView.ScaleType.FIT_CENTER
                    layoutParams = LinearLayout.LayoutParams(
                        dpPx(context, markSize),
                        dpPx(context, markSize),
                    ).apply {
                        marginEnd = dpPx(context, if (isCompact) 8 else 10)
                    }
                },
            )
            addView(
                LinearLayout(context).apply {
                    orientation = LinearLayout.VERTICAL
                    gravity = Gravity.CENTER_VERTICAL
                    addView(
                        TextView(context).apply {
                            text = context.getString(R.string.application_name)
                            setTextSize(TypedValue.COMPLEX_UNIT_SP, if (isCompact) 16f else 19f)
                            typeface = Typeface.create(archivo, Typeface.BOLD)
                            letterSpacing = -0.025f
                            setTextColor(textPrimaryColor(context))
                            maxLines = 1
                        },
                    )
                    addView(
                        TextView(context).apply {
                            text = context.getString(R.string.app_directory_subtitle)
                            setTextSize(TypedValue.COMPLEX_UNIT_SP, if (isCompact) 8.5f else 9.5f)
                            typeface = geistMono
                            letterSpacing = 0.14f
                            setTextColor(accentColor(context))
                            setPadding(0, 1.dp, 0, 0)
                            maxLines = 1
                        },
                    )
                },
            )
        }
    }
}

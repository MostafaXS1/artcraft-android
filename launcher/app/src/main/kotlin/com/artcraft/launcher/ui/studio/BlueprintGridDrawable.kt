package com.artcraft.launcher.ui.studio

import android.content.Context
import android.graphics.Canvas
import android.graphics.ColorFilter
import android.graphics.Paint
import android.graphics.PixelFormat
import android.graphics.drawable.Drawable
import androidx.core.content.ContextCompat
import com.artcraft.launcher.R
import com.artcraft.launcher.utility.common.extension.getColorFromAttr

/**
 * Subtle 28dp drafting/blueprint grid background matching the Style 06 Studio Grid (Blue) theme.
 */
class BlueprintGridDrawable(context: Context) : Drawable() {
    private val backgroundPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = context.getColorFromAttr(android.R.attr.colorBackground).defaultColor
        style = Paint.Style.FILL
    }
    private val linePaint = Paint().apply {
        val gridRes = if (StudioThemeUtils.isDarkSurface(context)) {
            R.color.studio_grid_dark
        } else {
            R.color.studio_grid_light
        }
        color = ContextCompat.getColor(context, gridRes)
        strokeWidth = (1f * context.resources.displayMetrics.density).coerceAtLeast(1f)
        style = Paint.Style.STROKE
    }
    private val cellPx = 28f * context.resources.displayMetrics.density

    override fun draw(canvas: Canvas) {
        val b = bounds
        canvas.drawRect(b, backgroundPaint)
        var x = b.left.toFloat()
        while (x <= b.right) {
            canvas.drawLine(x, b.top.toFloat(), x, b.bottom.toFloat(), linePaint)
            x += cellPx
        }
        var y = b.top.toFloat()
        while (y <= b.bottom) {
            canvas.drawLine(b.left.toFloat(), y, b.right.toFloat(), y, linePaint)
            y += cellPx
        }
    }

    override fun setAlpha(alpha: Int) {
        backgroundPaint.alpha = alpha
        linePaint.alpha = alpha
    }

    override fun setColorFilter(colorFilter: ColorFilter?) {
        backgroundPaint.colorFilter = colorFilter
        linePaint.colorFilter = colorFilter
    }

    @Deprecated("Deprecated in Java")
    override fun getOpacity(): Int = PixelFormat.OPAQUE
}

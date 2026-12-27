package com.anything.launcher.ui.studio

import android.content.Context
import android.graphics.Canvas
import android.graphics.ColorFilter
import android.graphics.Paint
import android.graphics.Path
import android.graphics.PixelFormat
import android.graphics.RectF
import android.graphics.drawable.Drawable
import com.anything.launcher.ui.appList.AppAccentColors

/**
 * Style 01/06 sharp editorial card background:
 * - Default: 4dp radius, flat surface fill, 1dp hairline border.
 * - Selected: app's own accent color border (1.5dp), hard 3dp offset shadow,
 *   3dp left accent bar, and subtle ~9% accent-tinted fill.
 *
 * Reserves the same shadow inset on both states so selecting/deselecting
 * never shifts the card frame by 3dp.
 */
class StudioCardDrawable(
    context: Context,
    private val surfaceColor: Int,
    private val borderColor: Int,
    private val accentColor: Int,
    private val selected: Boolean,
    private val isDark: Boolean,
) : Drawable() {

    private val density = context.resources.displayMetrics.density
    private val radius = 4f * density
    private val shadowOffset = 3f * density
    private val leftBarWidth = 3f * density
    private val strokeWidth = (if (selected) 1.5f else 1f) * density

    private val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
        color = if (selected) {
            AppAccentColors.blend(surfaceColor, accentColor, if (isDark) 0.14f else 0.08f)
        } else {
            surfaceColor
        }
    }

    private val borderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = this@StudioCardDrawable.strokeWidth
        color = if (selected) accentColor else borderColor
    }

    private val shadowPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
        color = accentColor
    }

    private val barPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
        color = accentColor
    }

    private val cardRect = RectF()
    private val shadowRect = RectF()
    private val clipPath = Path()

    override fun draw(canvas: Canvas) {
        val b = bounds
        val inset = strokeWidth / 2f

        cardRect.set(
            b.left + inset,
            b.top + inset,
            b.right - inset - shadowOffset,
            b.bottom - inset - shadowOffset,
        )

        if (selected) {
            shadowRect.set(
                cardRect.left + shadowOffset,
                cardRect.top + shadowOffset,
                cardRect.right + shadowOffset,
                cardRect.bottom + shadowOffset,
            )
            canvas.drawRoundRect(shadowRect, radius, radius, shadowPaint)
        }

        canvas.drawRoundRect(cardRect, radius, radius, fillPaint)

        if (selected) {
            canvas.save()
            clipPath.reset()
            clipPath.addRoundRect(cardRect, radius, radius, Path.Direction.CW)
            canvas.clipPath(clipPath)
            canvas.drawRect(
                cardRect.left,
                cardRect.top,
                cardRect.left + leftBarWidth,
                cardRect.bottom,
                barPaint,
            )
            canvas.restore()
        }

        canvas.drawRoundRect(cardRect, radius, radius, borderPaint)
    }

    override fun setAlpha(alpha: Int) {
        fillPaint.alpha = alpha
        borderPaint.alpha = alpha
        shadowPaint.alpha = alpha
        barPaint.alpha = alpha
    }

    override fun setColorFilter(colorFilter: ColorFilter?) {
        fillPaint.colorFilter = colorFilter
        borderPaint.colorFilter = colorFilter
        shadowPaint.colorFilter = colorFilter
        barPaint.colorFilter = colorFilter
    }

    @Deprecated("Deprecated in Java")
    override fun getOpacity(): Int = PixelFormat.TRANSLUCENT
}

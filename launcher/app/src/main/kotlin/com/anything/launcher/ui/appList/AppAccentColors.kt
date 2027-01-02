package com.anything.launcher.ui.appList

import android.graphics.Color

/**
 * Per-app accent colors and suite membership from fdroid/catalog.json.
 * Used for Style 06 selected card highlights and AppDetail header accents.
 */
object AppAccentColors {
    private val colorMap = mapOf(
        "com.anything.photocraft" to 0xFF2F7BF5.toInt(), // PhotoCraft
        "com.anything.vectorcraft" to 0xFFE8573F.toInt(), // VectorCraft
        "com.anything.filmcraft" to 0xFF8B5CF6.toInt(), // FilmCraft
        "com.anything.lightcraft" to 0xFFF2A516.toInt(), // LightCraft
        "com.anything.pdfcraft" to 0xFFE8204F.toInt(), // PdfCraft
        "com.anything.effectcraft" to 0xFFE0368F.toInt(), // EffectCraft
        "com.anything.designcraft" to 0xFF7BB51C.toInt(), // DesignCraft
        "com.anything.figcraft" to 0xFF02DA96.toInt(), // FigCraft
        "com.anything.wordcraft" to 0xFF3F5FE0.toInt(), // WordCraft
        "com.anything.soundcraft" to 0xFF1FA5C9.toInt(), // SoundCraft
        "com.anything.deckcraft" to 0xFFF07A1E.toInt(), // DeckCraft
        "com.anything.cadcraft" to 0xFF3EA6E8.toInt(), // CadCraft
        "com.anything.gridcraft" to 0xFF1F9D55.toInt(), // GridCraft
        "com.anything.materialcraft" to 0xFF178A9C.toInt(), // MaterialCraft
        "com.anything.texturecraft" to 0xFFC2672B.toInt(), // TextureCraft
        "com.anything.anicraft" to 0xFFDFCA00.toInt(), // AniCraft
        "com.anything.notecraft" to 0xFF9D28FF.toInt(), // NoteCraft
        "com.anything.subcraft" to 0xFFFF861A.toInt(), // SubCraft
        "com.anything.solidcraft" to 0xFF46A1FB.toInt(), // SolidCraft
        "com.anything.bimcraft" to 0xFF569D7E.toInt(), // BIMCraft
        "com.anything.capsulecraft" to 0xFF1AA9FB.toInt(), // CapsuleCraft
        "com.anything.diagramcraft" to 0xFFFFC93E.toInt(), // DiagramCraft
        "com.anything.earthcraft" to 0xFF12D8D0.toInt(), // EarthCraft
        "com.anything.humanmotioncraft" to 0xFFFA7B3D.toInt(), // HumanMotionCraft
        "com.anything.mapcraft" to 0xFFF89028.toInt(), // MapCraft
        "com.anything.paintcraft" to 0xFFFF9219.toInt(), // PaintCraft
        "com.anything.picassosuite" to 0xFF1AAFFF.toInt(), // PicassoSuite
        "com.anything.prowave" to 0xFF1AE6FC.toInt(), // ProWave
        "com.anything.rustgis" to 0xFFF57C00.toInt(), // RustGIS
        "com.artcraft.rustgis" to 0xFFF57C00.toInt(), // RustGIS (legacy package id)
        "org.rustgis.mobile" to 0xFFF57C00.toInt(), // RustGIS (upstream package id)
        "com.anything.launcher" to 0xFF34A853.toInt(), // Android-Anything
        "com.anything.tracedraw" to 0xFF53C6FF.toInt(), // TraceDraw
        "com.anything.transit" to 0xFF4FBAFC.toInt(), // Transit
        "com.anything.coimantablet" to 0xFF2F8CFF.toInt(), // Coiman IDE Tablet
        "com.anything.coimanmobile" to 0xFF2F8CFF.toInt(), // Coiman IDE Mobile
        "com.anything.rscode" to 0xFFF57C00.toInt(), // RSCode
        "com.artcraft.rscode" to 0xFFF57C00.toInt(), // RSCode (legacy package id)
        "app.bramble.keydeck" to 0xFFC2306A.toInt(), // Keydeck
        "app.bramble.values" to 0xFF8E3A8A.toInt(), // Values
        "app.bramble.letters" to 0xFF5A7F3C.toInt(), // Letters
        "io.github.artcraftandroid.procraft" to 0xFFFFA337.toInt(), // ProCraft
        "io.github.artcraftandroid.capcraft" to 0xFF191919.toInt(), // CapCraft
        "app.concat.editor" to 0xFF0568FD.toInt(), // Concat
        "io.github.mohamedref.pdfcraft" to 0xFFF0BD4A.toInt(), // PdfCraft X
        "com.jackharvest.shapecraft" to 0xFF4D85FB.toInt(), // ShapeCraft
        "com.anything.pcbcraft" to 0xFF188A44.toInt(), // PCBCraft
        "com.anything.fieldcraft" to 0xFF266ED7.toInt(), // FieldCraft
        "com.anything.papercraft" to 0xFFEA4C89.toInt(), // PaperCraft
        "com.anything.ferrite" to 0xFFF97316.toInt(), // Ferrite
        "com.anything.pixelcraft" to 0xFF56C9B8.toInt(), // PixelCraft
        "com.anything.clothcraft" to 0xFF1E88E5.toInt(), // ClothCraft
        "com.anything.diacraft" to 0xFF017D8E.toInt(), // DiaCraft
        "com.anything.rustytex" to 0xFFEC7034.toInt(), // rustyteX
        "com.anything.pubcraft" to 0xFF008080.toInt(), // Pubcraft
        "com.anything.calligrakarbon" to 0xFF5C62B0.toInt(), // Karbon
        "com.anything.calligraplan" to 0xFF51A2E8.toInt(), // Calligra Plan
        "com.anything.calligrasheets" to 0xFF3898EC.toInt(), // Calligra Sheets
        "com.anything.calligrastage" to 0xFF36A2B8.toInt(), // Calligra Stage
        "com.anything.calligrawords" to 0xFF619C5E.toInt(), // Calligra Words
        "com.anything.glaxnimate" to 0xFF3250B0.toInt(), // Glaxnimate
        "com.anything.kalzium" to 0xFFAA0000.toInt(), // Kalzium
        "com.anything.kate" to 0xFF279EF7.toInt(), // Kate
        "com.anything.kdenlive" to 0xFF5294E2.toInt(), // Kdenlive
        "com.anything.kstars" to 0xFF3F51B5.toInt(), // KStars
        "com.anything.labplot" to 0xFFB58A4D.toInt(), // LabPlot
        "com.anything.okular" to 0xFF2682BC.toInt(), // Okular
        "com.anything.subtitlecomposer" to 0xFFC97100.toInt(), // Subtitle Composer
    )

    private val artCraftPackages = setOf(
        "com.anything.photocraft",
        "com.anything.vectorcraft",
        "com.anything.filmcraft",
        "com.anything.lightcraft",
        "com.anything.pdfcraft",
        "com.anything.effectcraft",
        "com.anything.designcraft",
        "com.anything.figcraft",
        "com.anything.wordcraft",
        "com.anything.soundcraft",
        "com.anything.deckcraft",
        "com.anything.cadcraft",
        "com.anything.gridcraft",
        "com.anything.materialcraft",
        "com.anything.texturecraft",
        "com.anything.anicraft",
        "com.anything.notecraft",
    )

    fun colorFor(packageName: String, fallback: Int): Int =
        colorMap[packageName] ?: fallback

    fun isArtCraft(packageName: String): Boolean =
        packageName in artCraftPackages

    fun withAlpha(color: Int, alpha: Int): Int =
        Color.argb(alpha.coerceIn(0, 255), Color.red(color), Color.green(color), Color.blue(color))

    fun blend(base: Int, overlay: Int, ratio: Float): Int {
        val t = ratio.coerceIn(0f, 1f)
        val inv = 1f - t
        return Color.rgb(
            (Color.red(base) * inv + Color.red(overlay) * t).toInt(),
            (Color.green(base) * inv + Color.green(overlay) * t).toInt(),
            (Color.blue(base) * inv + Color.blue(overlay) * t).toInt(),
        )
    }

    /**
     * Ensures accent color stays legible on light or dark surfaces by gently blending
     * ultra-dark or ultra-bright colors away from the background polarity.
     */
    fun readableAccent(color: Int, isDarkSurface: Boolean): Int {
        val lum = (0.299 * Color.red(color) + 0.587 * Color.green(color) + 0.114 * Color.blue(color)) / 255.0
        return when {
            isDarkSurface && lum < 0.25 -> blend(color, Color.WHITE, 0.55f)
            !isDarkSurface && lum > 0.78 -> blend(color, Color.BLACK, 0.35f)
            else -> color
        }
    }
}

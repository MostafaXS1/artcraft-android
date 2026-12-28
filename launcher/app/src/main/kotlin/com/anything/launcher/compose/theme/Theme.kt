package com.anything.launcher.compose.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import com.anything.launcher.datastore.model.AccentColor

private fun blend(base: Color, target: Color, fraction: Float): Color = Color(
    red = base.red + (target.red - base.red) * fraction,
    green = base.green + (target.green - base.green) * fraction,
    blue = base.blue + (target.blue - base.blue) * fraction,
    alpha = 1f,
)

private fun parseAccentColor(hex: String): Color {
    val rgb = hex.removePrefix("#").toLong(16)
    return Color(0xFF000000L or rgb)
}

private fun buildLightScheme(accentColor: AccentColor): ColorScheme {
    val accent = parseAccentColor(accentColor.lightHex)
    val primaryContainer = blend(accent, ColorToken.White, 0.78f)
    val onPrimaryContainer = blend(accent, ColorToken.Black, 0.72f)
    val tertiaryContainer = blend(accent, ColorToken.White, 0.80f)
    val fixed = blend(accent, ColorToken.White, 0.78f)
    val onFixed = blend(accent, ColorToken.Black, 0.78f)
    val fixedDim = blend(accent, ColorToken.White, 0.50f)
    val onFixedVariant = blend(accent, ColorToken.Black, 0.55f)
    return lightColorScheme(
        primary = accent,
        onPrimary = ColorToken.White,
        primaryContainer = primaryContainer,
        onPrimaryContainer = onPrimaryContainer,
        secondary = accent,
        onSecondary = ColorToken.White,
        secondaryContainer = primaryContainer,
        onSecondaryContainer = onPrimaryContainer,
        tertiary = blend(accent, ColorToken.Black, 0.20f),
        onTertiary = ColorToken.White,
        tertiaryContainer = tertiaryContainer,
        onTertiaryContainer = onPrimaryContainer,
        error = ColorToken.ErrorLight,
        onError = ColorToken.White,
        errorContainer = ColorToken.ErrorContainerLight,
        onErrorContainer = ColorToken.OnErrorContainerLight,
        background = Paper,
        onBackground = Ink,
        surface = ColorToken.LightSurface,
        onSurface = Ink,
        surfaceVariant = PaperRaised,
        onSurfaceVariant = MutedInk,
        outline = Hairline,
        outlineVariant = HairlineSoft,
        scrim = Ink,
        inverseSurface = CharcoalSurface,
        inverseOnSurface = WarmWhite,
        inversePrimary = blend(accent, ColorToken.White, 0.38f),
        surfaceDim = ColorToken.LightSurfaceDim,
        surfaceBright = ColorToken.White,
        surfaceContainerLowest = ColorToken.LightContainerLowest,
        surfaceContainerLow = ColorToken.LightSurface,
        surfaceContainer = PaperRaised,
        surfaceContainerHigh = ColorToken.LightContainerHigh,
        surfaceContainerHighest = ColorToken.LightContainerHighest,
        primaryFixed = fixed,
        onPrimaryFixed = onFixed,
        primaryFixedDim = fixedDim,
        onPrimaryFixedVariant = onFixedVariant,
        secondaryFixed = fixed,
        onSecondaryFixed = onFixed,
        secondaryFixedDim = fixedDim,
        onSecondaryFixedVariant = onFixedVariant,
        tertiaryFixed = tertiaryContainer,
        onTertiaryFixed = onFixed,
        tertiaryFixedDim = fixedDim,
        onTertiaryFixedVariant = onFixedVariant,
    )
}

private fun buildDarkScheme(accentColor: AccentColor): ColorScheme {
    val lightAccent = parseAccentColor(accentColor.lightHex)
    val accent = parseAccentColor(accentColor.darkHex)
    val onAccent = blend(accent, ColorToken.Black, 0.80f)
    val primaryContainer = blend(accent, CharcoalSurface, 0.74f)
    val onPrimaryContainer = blend(accent, ColorToken.White, 0.72f)
    val fixed = blend(lightAccent, ColorToken.White, 0.78f)
    val onFixed = blend(lightAccent, ColorToken.Black, 0.78f)
    val fixedDim = blend(lightAccent, ColorToken.White, 0.50f)
    val onFixedVariant = blend(lightAccent, ColorToken.Black, 0.55f)
    return darkColorScheme(
        primary = accent,
        onPrimary = onAccent,
        primaryContainer = primaryContainer,
        onPrimaryContainer = onPrimaryContainer,
        secondary = accent,
        onSecondary = onAccent,
        secondaryContainer = primaryContainer,
        onSecondaryContainer = onPrimaryContainer,
        tertiary = blend(accent, ColorToken.White, 0.32f),
        onTertiary = blend(accent, ColorToken.Black, 0.78f),
        tertiaryContainer = blend(accent, CharcoalSurface, 0.70f),
        onTertiaryContainer = blend(accent, ColorToken.White, 0.78f),
        error = ColorToken.ErrorDark,
        onError = ColorToken.OnErrorDark,
        errorContainer = ColorToken.ErrorContainerDark,
        onErrorContainer = ColorToken.OnErrorContainerDark,
        background = Charcoal,
        onBackground = WarmWhite,
        surface = CharcoalSurface,
        onSurface = WarmWhite,
        surfaceVariant = CharcoalSurface,
        onSurfaceVariant = MutedWarm,
        outline = DarkHairline,
        outlineVariant = DarkHairlineSoft,
        scrim = ColorToken.Black,
        inverseSurface = WarmWhite,
        inverseOnSurface = Charcoal,
        inversePrimary = blend(lightAccent, ColorToken.Black, 0.25f),
        surfaceDim = ColorToken.DarkDim,
        surfaceBright = DarkHairline,
        surfaceContainerLowest = ColorToken.DarkLowest,
        surfaceContainerLow = ColorToken.DarkLow,
        surfaceContainer = CharcoalSurface,
        surfaceContainerHigh = CharcoalRaised,
        surfaceContainerHighest = ColorToken.DarkHighest,
        primaryFixed = fixed,
        onPrimaryFixed = onFixed,
        primaryFixedDim = fixedDim,
        onPrimaryFixedVariant = onFixedVariant,
        secondaryFixed = fixed,
        onSecondaryFixed = onFixed,
        secondaryFixedDim = fixedDim,
        onSecondaryFixedVariant = onFixedVariant,
        tertiaryFixed = blend(lightAccent, ColorToken.White, 0.80f),
        onTertiaryFixed = onFixed,
        tertiaryFixedDim = fixedDim,
        onTertiaryFixedVariant = onFixedVariant,
    )
}

private val lightSchemes: Map<AccentColor, ColorScheme> =
    AccentColor.entries.associateWith(::buildLightScheme)

private val darkSchemes: Map<AccentColor, ColorScheme> =
    AccentColor.entries.associateWith(::buildDarkScheme)

private object ColorToken {
    val White = Color(0xFFFFFFFF)
    val Black = Color(0xFF000000)
    val LightSurface = Color(0xFFFBFAF7)
    val LightSurfaceDim = Color(0xFFE4E1DA)
    val LightContainerLowest = Color(0xFFFFFFFF)
    val LightContainerHigh = Color(0xFFEAE7E0)
    val LightContainerHighest = Color(0xFFE2DFD7)
    val ErrorLight = Color(0xFFB3261E)
    val ErrorContainerLight = Color(0xFFF9DEDC)
    val OnErrorContainerLight = Color(0xFF410E0B)
    val ErrorDark = Color(0xFFF2B8B5)
    val OnErrorDark = Color(0xFF601410)
    val ErrorContainerDark = Color(0xFF8C1D18)
    val OnErrorContainerDark = Color(0xFFF9DEDC)
    val DarkDim = Color(0xFF080809)
    val DarkLowest = Color(0xFF080809)
    val DarkLow = Color(0xFF0F1013)
    val DarkHighest = Color(0xFF23252D)
}

@Composable
fun ArtcraftTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    accentColor: AccentColor = AccentColor.GREEN,
    content: @Composable () -> Unit,
) {
    MaterialTheme(
        colorScheme = (if (darkTheme) darkSchemes else lightSchemes).getValue(accentColor),
        typography = Typography,
        content = content,
    )
}

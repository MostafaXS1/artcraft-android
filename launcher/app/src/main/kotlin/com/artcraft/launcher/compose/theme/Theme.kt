package com.artcraft.launcher.compose.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable

private val lightScheme = lightColorScheme(
    primary = Ink,
    onPrimary = Paper,
    primaryContainer = PaperRaised,
    onPrimaryContainer = Ink,
    secondary = MutedInk,
    onSecondary = Paper,
    secondaryContainer = PaperRaised,
    onSecondaryContainer = Ink,
    tertiary = ColorToken.WarmAccent,
    onTertiary = Paper,
    tertiaryContainer = PaperRaised,
    onTertiaryContainer = Ink,
    error = ColorToken.ErrorLight,
    onError = Paper,
    errorContainer = ColorToken.ErrorContainerLight,
    onErrorContainer = ColorToken.OnErrorContainerLight,
    background = Paper,
    onBackground = Ink,
    surface = Paper,
    onSurface = Ink,
    surfaceVariant = PaperRaised,
    onSurfaceVariant = MutedInk,
    outline = Hairline,
    outlineVariant = Hairline,
    scrim = Ink,
    inverseSurface = Ink,
    inverseOnSurface = Paper,
    inversePrimary = Paper,
    surfaceDim = Hairline,
    surfaceBright = Paper,
    surfaceContainerLowest = ColorToken.White,
    surfaceContainerLow = Paper,
    surfaceContainer = PaperRaised,
    surfaceContainerHigh = PaperRaised,
    surfaceContainerHighest = Hairline,
)

private val darkScheme = darkColorScheme(
    primary = WarmWhite,
    onPrimary = Charcoal,
    primaryContainer = CharcoalRaised,
    onPrimaryContainer = WarmWhite,
    secondary = MutedWarm,
    onSecondary = Charcoal,
    secondaryContainer = CharcoalRaised,
    onSecondaryContainer = WarmWhite,
    tertiary = ColorToken.WarmAccentDark,
    onTertiary = Charcoal,
    tertiaryContainer = CharcoalRaised,
    onTertiaryContainer = WarmWhite,
    error = ColorToken.ErrorDark,
    onError = ColorToken.OnErrorDark,
    errorContainer = ColorToken.ErrorContainerDark,
    onErrorContainer = ColorToken.OnErrorContainerDark,
    background = Charcoal,
    onBackground = WarmWhite,
    surface = Charcoal,
    onSurface = WarmWhite,
    surfaceVariant = CharcoalRaised,
    onSurfaceVariant = MutedWarm,
    outline = ColorToken.DarkOutline,
    outlineVariant = DarkHairline,
    scrim = ColorToken.Black,
    inverseSurface = WarmWhite,
    inverseOnSurface = Charcoal,
    inversePrimary = Charcoal,
    surfaceDim = ColorToken.DarkDim,
    surfaceBright = DarkHairline,
    surfaceContainerLowest = ColorToken.DarkLowest,
    surfaceContainerLow = ColorToken.DarkLow,
    surfaceContainer = CharcoalRaised,
    surfaceContainerHigh = ColorToken.DarkRaised,
    surfaceContainerHighest = DarkHairline,
)

private object ColorToken {
    val WarmAccent = androidx.compose.ui.graphics.Color(0xFF7A6A55)
    val WarmAccentDark = androidx.compose.ui.graphics.Color(0xFFB8A68B)
    val White = androidx.compose.ui.graphics.Color(0xFFFFFFFF)
    val Black = androidx.compose.ui.graphics.Color(0xFF000000)
    val ErrorLight = androidx.compose.ui.graphics.Color(0xFFB3261E)
    val ErrorContainerLight = androidx.compose.ui.graphics.Color(0xFFF9DEDC)
    val OnErrorContainerLight = androidx.compose.ui.graphics.Color(0xFF410E0B)
    val ErrorDark = androidx.compose.ui.graphics.Color(0xFFF2B8B5)
    val OnErrorDark = androidx.compose.ui.graphics.Color(0xFF601410)
    val ErrorContainerDark = androidx.compose.ui.graphics.Color(0xFF8C1D18)
    val OnErrorContainerDark = androidx.compose.ui.graphics.Color(0xFFF9DEDC)
    val DarkOutline = androidx.compose.ui.graphics.Color(0xFF3A3A36)
    val DarkDim = androidx.compose.ui.graphics.Color(0xFF0E0E0D)
    val DarkLowest = androidx.compose.ui.graphics.Color(0xFF0B0B0A)
    val DarkLow = androidx.compose.ui.graphics.Color(0xFF161615)
    val DarkRaised = androidx.compose.ui.graphics.Color(0xFF242422)
}

@Composable
fun ArtcraftTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    content: @Composable () -> Unit,
) {
    MaterialTheme(
        colorScheme = if (darkTheme) darkScheme else lightScheme,
        typography = Typography,
        content = content,
    )
}

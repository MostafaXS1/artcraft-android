package com.artcraft.launcher.compose.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable

private val lightScheme = lightColorScheme(
    primary = BurntOrange,
    onPrimary = ColorToken.White,
    primaryContainer = ColorToken.LightPrimaryContainer,
    onPrimaryContainer = ColorToken.LightOnPrimaryContainer,
    secondary = ArtcraftBlue,
    onSecondary = ColorToken.White,
    secondaryContainer = ColorToken.LightSecondaryContainer,
    onSecondaryContainer = ColorToken.LightOnSecondaryContainer,
    tertiary = AccentOrange,
    onTertiary = Ink,
    tertiaryContainer = ColorToken.LightTertiaryContainer,
    onTertiaryContainer = ColorToken.LightOnTertiaryContainer,
    error = ColorToken.ErrorLight,
    onError = ColorToken.White,
    errorContainer = ColorToken.ErrorContainerLight,
    onErrorContainer = ColorToken.OnErrorContainerLight,
    background = Paper,
    onBackground = Ink,
    surface = Paper,
    onSurface = Ink,
    surfaceVariant = PaperRaised,
    onSurfaceVariant = MutedInk,
    outline = Hairline,
    outlineVariant = HairlineSoft,
    scrim = Ink,
    inverseSurface = CharcoalSurface,
    inverseOnSurface = WarmWhite,
    inversePrimary = AccentOrangeDark,
    surfaceDim = ColorToken.LightSurfaceDim,
    surfaceBright = ColorToken.White,
    surfaceContainerLowest = ColorToken.LightContainerLowest,
    surfaceContainerLow = ColorToken.LightContainerLow,
    surfaceContainer = PaperRaised,
    surfaceContainerHigh = ColorToken.LightContainerHigh,
    surfaceContainerHighest = ColorToken.LightContainerHighest,
)

private val darkScheme = darkColorScheme(
    primary = AccentOrangeDark,
    onPrimary = ColorToken.DarkOnPrimary,
    primaryContainer = ColorToken.DarkPrimaryContainer,
    onPrimaryContainer = ColorToken.DarkOnPrimaryContainer,
    secondary = ArtcraftBlueDark,
    onSecondary = ColorToken.DarkOnSecondary,
    secondaryContainer = ColorToken.DarkSecondaryContainer,
    onSecondaryContainer = ColorToken.DarkOnSecondaryContainer,
    tertiary = SoftOrangeDark,
    onTertiary = ColorToken.DarkOnTertiary,
    tertiaryContainer = ColorToken.DarkPrimaryContainer,
    onTertiaryContainer = ColorToken.DarkOnPrimaryContainer,
    error = ColorToken.ErrorDark,
    onError = ColorToken.OnErrorDark,
    errorContainer = ColorToken.ErrorContainerDark,
    onErrorContainer = ColorToken.OnErrorContainerDark,
    background = Charcoal,
    onBackground = WarmWhite,
    surface = Charcoal,
    onSurface = WarmWhite,
    surfaceVariant = CharcoalSurface,
    onSurfaceVariant = MutedWarm,
    outline = DarkHairline,
    outlineVariant = DarkHairlineSoft,
    scrim = ColorToken.Black,
    inverseSurface = WarmWhite,
    inverseOnSurface = Charcoal,
    inversePrimary = BurntOrange,
    surfaceDim = ColorToken.DarkDim,
    surfaceBright = DarkHairline,
    surfaceContainerLowest = ColorToken.DarkLowest,
    surfaceContainerLow = ColorToken.DarkLow,
    surfaceContainer = CharcoalSurface,
    surfaceContainerHigh = CharcoalRaised,
    surfaceContainerHighest = ColorToken.DarkHighest,
)

private object ColorToken {
    val White = androidx.compose.ui.graphics.Color(0xFFFFFFFF)
    val Black = androidx.compose.ui.graphics.Color(0xFF000000)
    val LightPrimaryContainer = androidx.compose.ui.graphics.Color(0xFFFFE3D5)
    val LightOnPrimaryContainer = androidx.compose.ui.graphics.Color(0xFF401400)
    val LightSecondaryContainer = androidx.compose.ui.graphics.Color(0xFFE3EBFF)
    val LightOnSecondaryContainer = androidx.compose.ui.graphics.Color(0xFF10275A)
    val LightTertiaryContainer = androidx.compose.ui.graphics.Color(0xFFFFE9DC)
    val LightOnTertiaryContainer = androidx.compose.ui.graphics.Color(0xFF4A1600)
    val LightSurfaceDim = androidx.compose.ui.graphics.Color(0xFFEAE4DA)
    val LightContainerLowest = androidx.compose.ui.graphics.Color(0xFFFFFEFB)
    val LightContainerLow = androidx.compose.ui.graphics.Color(0xFFFBF8F3)
    val LightContainerHigh = androidx.compose.ui.graphics.Color(0xFFEBE5DB)
    val LightContainerHighest = androidx.compose.ui.graphics.Color(0xFFE4DDD1)
    val ErrorLight = androidx.compose.ui.graphics.Color(0xFFB3261E)
    val ErrorContainerLight = androidx.compose.ui.graphics.Color(0xFFF9DEDC)
    val OnErrorContainerLight = androidx.compose.ui.graphics.Color(0xFF410E0B)
    val ErrorDark = androidx.compose.ui.graphics.Color(0xFFF2B8B5)
    val OnErrorDark = androidx.compose.ui.graphics.Color(0xFF601410)
    val ErrorContainerDark = androidx.compose.ui.graphics.Color(0xFF8C1D18)
    val OnErrorContainerDark = androidx.compose.ui.graphics.Color(0xFFF9DEDC)
    val DarkOnPrimary = androidx.compose.ui.graphics.Color(0xFF1A0E06)
    val DarkPrimaryContainer = androidx.compose.ui.graphics.Color(0xFF4A2110)
    val DarkOnPrimaryContainer = androidx.compose.ui.graphics.Color(0xFFFFDBCA)
    val DarkOnSecondary = androidx.compose.ui.graphics.Color(0xFF0E1B3A)
    val DarkSecondaryContainer = androidx.compose.ui.graphics.Color(0xFF1E2B4D)
    val DarkOnSecondaryContainer = androidx.compose.ui.graphics.Color(0xFFD9E4FF)
    val DarkOnTertiary = androidx.compose.ui.graphics.Color(0xFF3B1000)
    val DarkDim = androidx.compose.ui.graphics.Color(0xFF0E0D0C)
    val DarkLowest = androidx.compose.ui.graphics.Color(0xFF0D0C0B)
    val DarkLow = androidx.compose.ui.graphics.Color(0xFF161514)
    val DarkHighest = androidx.compose.ui.graphics.Color(0xFF2C2925)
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

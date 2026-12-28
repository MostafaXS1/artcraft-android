package com.anything.launcher.ui.theme

import com.anything.launcher.R
import com.anything.launcher.datastore.model.AccentColor

/**
 * Maps a user-selected [AccentColor] to its runtime theme overlay. The default green is baked
 * into the base themes, so it needs no overlay.
 */
fun AccentColor.themeOverlayRes(darkTheme: Boolean): Int? = when (this) {
    AccentColor.GREEN -> null
    AccentColor.BLUE -> if (darkTheme) {
        R.style.ThemeOverlay_Accent_Blue_Dark
    } else {
        R.style.ThemeOverlay_Accent_Blue_Light
    }
    AccentColor.VIOLET -> if (darkTheme) {
        R.style.ThemeOverlay_Accent_Violet_Dark
    } else {
        R.style.ThemeOverlay_Accent_Violet_Light
    }
    AccentColor.TEAL -> if (darkTheme) {
        R.style.ThemeOverlay_Accent_Teal_Dark
    } else {
        R.style.ThemeOverlay_Accent_Teal_Light
    }
    AccentColor.AMBER -> if (darkTheme) {
        R.style.ThemeOverlay_Accent_Amber_Dark
    } else {
        R.style.ThemeOverlay_Accent_Amber_Light
    }
    AccentColor.ROSE -> if (darkTheme) {
        R.style.ThemeOverlay_Accent_Rose_Dark
    } else {
        R.style.ThemeOverlay_Accent_Rose_Light
    }
    AccentColor.CRIMSON -> if (darkTheme) {
        R.style.ThemeOverlay_Accent_Crimson_Dark
    } else {
        R.style.ThemeOverlay_Accent_Crimson_Light
    }
}

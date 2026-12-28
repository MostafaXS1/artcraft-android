package com.anything.launcher.datastore.model

/**
 * User-selectable launcher accent palettes. The default is the Android-Anything logo green.
 *
 * [lightHex] is the canonical swatch shown in Settings; [darkHex] is tuned for dark surfaces.
 */
enum class AccentColor(
    val lightHex: String,
    val darkHex: String,
) {
    GREEN("#34A853", "#34A853"),
    BLUE("#2F5FD0", "#7FA2FF"),
    VIOLET("#7C4DFF", "#B39DFF"),
    TEAL("#00897B", "#4DD0C4"),
    AMBER("#E37400", "#FFB74D"),
    ROSE("#D81B60", "#FF80AB"),
    CRIMSON("#C62828", "#FF8A80"),
}

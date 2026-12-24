package com.artcraft.launcher.ui.appList

import com.artcraft.launcher.R

/** Bundled app icons so the catalog renders instantly and never depends on icon HTTP fetches. */
object AppIconResources {
    fun iconFor(packageName: String): Int = when (packageName) {
        "com.artcraft.anicraft" -> R.drawable.app_icon_com_artcraft_anicraft
        "com.artcraft.bimcraft" -> R.drawable.app_icon_com_artcraft_bimcraft
        "com.artcraft.cadcraft" -> R.drawable.app_icon_com_artcraft_cadcraft
        "com.artcraft.capsulecraft" -> R.drawable.app_icon_com_artcraft_capsulecraft
        "com.artcraft.clothcraft" -> R.drawable.app_icon_com_artcraft_clothcraft
        "com.artcraft.coimanmobile" -> R.drawable.app_icon_com_artcraft_coimanmobile
        "com.artcraft.coimantablet" -> R.drawable.app_icon_com_artcraft_coimantablet
        "com.artcraft.deckcraft" -> R.drawable.app_icon_com_artcraft_deckcraft
        "com.artcraft.designcraft" -> R.drawable.app_icon_com_artcraft_designcraft
        "com.artcraft.diagramcraft" -> R.drawable.app_icon_com_artcraft_diagramcraft
        "com.artcraft.earthcraft" -> R.drawable.app_icon_com_artcraft_earthcraft
        "com.artcraft.effectcraft" -> R.drawable.app_icon_com_artcraft_effectcraft
        "com.artcraft.ferrite" -> R.drawable.app_icon_com_artcraft_ferrite
        "com.artcraft.fieldcraft" -> R.drawable.app_icon_com_artcraft_fieldcraft
        "com.artcraft.figcraft" -> R.drawable.app_icon_com_artcraft_figcraft
        "com.artcraft.filmcraft" -> R.drawable.app_icon_com_artcraft_filmcraft
        "com.artcraft.gridcraft" -> R.drawable.app_icon_com_artcraft_gridcraft
        "com.artcraft.humanmotioncraft" -> R.drawable.app_icon_com_artcraft_humanmotioncraft
        "com.artcraft.launcher" -> R.drawable.app_icon_com_artcraft_launcher
        "com.artcraft.lightcraft" -> R.drawable.app_icon_com_artcraft_lightcraft
        "com.artcraft.mapcraft" -> R.drawable.app_icon_com_artcraft_mapcraft
        "com.artcraft.materialcraft" -> R.drawable.app_icon_com_artcraft_materialcraft
        "com.artcraft.notecraft" -> R.drawable.app_icon_com_artcraft_notecraft
        "com.artcraft.paintcraft" -> R.drawable.app_icon_com_artcraft_paintcraft
        "com.artcraft.papercraft" -> R.drawable.app_icon_com_artcraft_papercraft
        "com.artcraft.pcbcraft" -> R.drawable.app_icon_com_artcraft_pcbcraft
        "com.artcraft.pdfcraft" -> R.drawable.app_icon_com_artcraft_pdfcraft
        "com.artcraft.photocraft" -> R.drawable.app_icon_com_artcraft_photocraft
        "com.artcraft.picassosuite" -> R.drawable.app_icon_com_artcraft_picassosuite
        "com.artcraft.pixelcraft" -> R.drawable.app_icon_com_artcraft_pixelcraft
        "com.artcraft.prowave" -> R.drawable.app_icon_com_artcraft_prowave
        "com.artcraft.rscode" -> R.drawable.app_icon_com_artcraft_rscode
        "com.artcraft.rustgis" -> R.drawable.app_icon_com_artcraft_rustgis
        "com.artcraft.solidcraft" -> R.drawable.app_icon_com_artcraft_solidcraft
        "com.artcraft.soundcraft" -> R.drawable.app_icon_com_artcraft_soundcraft
        "com.artcraft.subcraft" -> R.drawable.app_icon_com_artcraft_subcraft
        "com.artcraft.texturecraft" -> R.drawable.app_icon_com_artcraft_texturecraft
        "com.artcraft.transit" -> R.drawable.app_icon_com_artcraft_transit
        "com.artcraft.vectorcraft" -> R.drawable.app_icon_com_artcraft_vectorcraft
        "com.artcraft.wordcraft" -> R.drawable.app_icon_com_artcraft_wordcraft
        "dev.tracedraw.app" -> R.drawable.app_icon_dev_tracedraw_app
        else -> 0
    }
}

package com.anything.launcher.ui.appList

import com.anything.launcher.R

/** Bundled app icons so the catalog renders instantly and never depends on icon HTTP fetches. */
object AppIconResources {
    fun iconFor(packageName: String): Int = when (packageName) {
        "com.anything.anicraft" -> R.drawable.app_icon_com_artcraft_anicraft
        "com.anything.bimcraft" -> R.drawable.app_icon_com_artcraft_bimcraft
        "com.anything.cadcraft" -> R.drawable.app_icon_com_artcraft_cadcraft
        "com.anything.capsulecraft" -> R.drawable.app_icon_com_artcraft_capsulecraft
        "com.anything.clothcraft" -> R.drawable.app_icon_com_artcraft_clothcraft
        "com.anything.coimanmobile" -> R.drawable.app_icon_com_artcraft_coimanmobile
        "com.anything.coimantablet" -> R.drawable.app_icon_com_artcraft_coimantablet
        "com.anything.deckcraft" -> R.drawable.app_icon_com_artcraft_deckcraft
        "com.anything.designcraft" -> R.drawable.app_icon_com_artcraft_designcraft
        "com.anything.diagramcraft" -> R.drawable.app_icon_com_artcraft_diagramcraft
        "com.anything.diacraft" -> R.drawable.app_icon_com_artcraft_diacraft
        "com.anything.earthcraft" -> R.drawable.app_icon_com_artcraft_earthcraft
        "com.anything.effectcraft" -> R.drawable.app_icon_com_artcraft_effectcraft
        "com.anything.ferrite" -> R.drawable.app_icon_com_artcraft_ferrite
        "com.anything.fieldcraft" -> R.drawable.app_icon_com_artcraft_fieldcraft
        "com.anything.figcraft" -> R.drawable.app_icon_com_artcraft_figcraft
        "com.anything.filmcraft" -> R.drawable.app_icon_com_artcraft_filmcraft
        "com.anything.gridcraft" -> R.drawable.app_icon_com_artcraft_gridcraft
        "com.anything.humanmotioncraft" -> R.drawable.app_icon_com_artcraft_humanmotioncraft
        "com.anything.launcher" -> R.drawable.app_icon_com_artcraft_launcher
        "com.anything.lightcraft" -> R.drawable.app_icon_com_artcraft_lightcraft
        "com.anything.mapcraft" -> R.drawable.app_icon_com_artcraft_mapcraft
        "com.anything.materialcraft" -> R.drawable.app_icon_com_artcraft_materialcraft
        "com.anything.notecraft" -> R.drawable.app_icon_com_artcraft_notecraft
        "com.anything.paintcraft" -> R.drawable.app_icon_com_artcraft_paintcraft
        "com.anything.papercraft" -> R.drawable.app_icon_com_artcraft_papercraft
        "com.anything.pcbcraft" -> R.drawable.app_icon_com_artcraft_pcbcraft
        "com.anything.pdfcraft" -> R.drawable.app_icon_com_artcraft_pdfcraft
        "com.anything.photocraft" -> R.drawable.app_icon_com_artcraft_photocraft
        "com.anything.picassosuite" -> R.drawable.app_icon_com_artcraft_picassosuite
        "com.anything.pixelcraft" -> R.drawable.app_icon_com_artcraft_pixelcraft
        "com.anything.prowave" -> R.drawable.app_icon_com_artcraft_prowave
        "com.anything.rscode" -> R.drawable.app_icon_com_artcraft_rscode
        "com.anything.pubcraft" -> R.drawable.app_icon_com_artcraft_pubcraft
        "com.anything.rustgis" -> R.drawable.app_icon_com_artcraft_rustgis
        "com.anything.rustytex" -> R.drawable.app_icon_com_artcraft_rustytex
        "com.anything.solidcraft" -> R.drawable.app_icon_com_artcraft_solidcraft
        "com.anything.soundcraft" -> R.drawable.app_icon_com_artcraft_soundcraft
        "com.anything.subcraft" -> R.drawable.app_icon_com_artcraft_subcraft
        "com.anything.texturecraft" -> R.drawable.app_icon_com_artcraft_texturecraft
        "com.anything.transit" -> R.drawable.app_icon_com_artcraft_transit
        "com.anything.vectorcraft" -> R.drawable.app_icon_com_artcraft_vectorcraft
        "com.anything.wordcraft" -> R.drawable.app_icon_com_artcraft_wordcraft
        "com.anything.calligrakarbon" -> R.drawable.app_icon_com_artcraft_calligrakarbon
        "com.anything.calligraplan" -> R.drawable.app_icon_com_artcraft_calligraplan
        "com.anything.calligrasheets" -> R.drawable.app_icon_com_artcraft_calligrasheets
        "com.anything.calligrastage" -> R.drawable.app_icon_com_artcraft_calligrastage
        "com.anything.calligrawords" -> R.drawable.app_icon_com_artcraft_calligrawords
        "com.anything.glaxnimate" -> R.drawable.app_icon_com_artcraft_glaxnimate
        "com.anything.kalzium" -> R.drawable.app_icon_com_artcraft_kalzium
        "com.anything.kate" -> R.drawable.app_icon_com_artcraft_kate
        "com.anything.kdenlive" -> R.drawable.app_icon_com_artcraft_kdenlive
        "com.anything.kstars" -> R.drawable.app_icon_com_artcraft_kstars
        "com.anything.labplot" -> R.drawable.app_icon_com_artcraft_labplot
        "com.anything.okular" -> R.drawable.app_icon_com_artcraft_okular
        "com.anything.subtitlecomposer" -> R.drawable.app_icon_com_artcraft_subtitlecomposer
        "com.anything.tracedraw" -> R.drawable.app_icon_dev_tracedraw_app
        else -> 0
    }
}

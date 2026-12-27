package com.anything.launcher.index

import android.util.Xml
import com.anything.launcher.data.encryption.sha256
import com.anything.launcher.data.model.hex
import com.anything.launcher.model.Repository
import com.anything.launcher.model.Repository.Companion.defaultRepository
import org.xmlpull.v1.XmlPullParser
import java.io.File
import java.io.InputStream

/**
 * Direct copy of implementation from https://github.com/NeoApplications/Neo-Store/blob/master/src/main/kotlin/com/machiav3lli/fdroid/data/database/entity/Repository.kt
 * */
object OemRepositoryParser {

    private val paths = arrayOf(
        // Android-Anything specific paths
        "/system/etc/com.anything.launcher",
        "/product/etc/com.anything.launcher",
        "/vendor/etc/com.anything.launcher",
        "/odm/etc/com.anything.launcher",
        "/oem/etc/com.anything.launcher",
        // Legacy ArtCraft package paths (fallback)
        "/system/etc/com.artcraft.launcher",
        "/product/etc/com.artcraft.launcher",
        "/vendor/etc/com.artcraft.launcher",
        "/odm/etc/com.artcraft.launcher",
        "/oem/etc/com.artcraft.launcher",
        // General paths
        "/system/etc/org.fdroid.fdroid",
        "/product/etc/org.fdroid.fdroid",
        "/vendor/etc/org.fdroid.fdroid",
        "/odm/etc/org.fdroid.fdroid",
        "/oem/etc/org.fdroid.fdroid",
    )

    private const val FILE_NAME = "additional_repos.xml"

    fun getSystemDefaultRepos() = paths.flatMap { path ->
        val file = File(path, FILE_NAME)
        if (file.exists()) parse(file.inputStream()) else emptyList()
    }.takeIf { it.isNotEmpty() }

    fun parse(inputStream: InputStream): List<Repository> = with(Xml.newPullParser()) {
        val repoItems = mutableListOf<String>()
        inputStream.use { input ->
            setInput(input, null)
            var isItem = false
            while (next() != XmlPullParser.END_DOCUMENT) {
                when (eventType) {
                    XmlPullParser.START_TAG -> if (name == "item") isItem = true
                    XmlPullParser.TEXT -> if (isItem) repoItems.add(text)
                    XmlPullParser.END_TAG -> isItem = false
                }
            }
        }
        repoItems.chunked(7).mapNotNull { itemsSet -> fromXML(itemsSet) }
    }

    private fun fromXML(xml: List<String>) = runCatching {
        defaultRepository(
            name = xml[0],
            address = xml[1],
            description = xml[2].replace(Regex("\\s+"), " ").trim(),
            version = xml[3].toInt(),
            enabled = xml[4].toInt() > 0,
            fingerprint = xml[6].let {
                if (it.length > 32) {
                    val encoded = it
                        .chunked(2)
                        .mapNotNull { byteStr ->
                            try {
                                byteStr.toInt(16).toByte()
                            } catch (_: NumberFormatException) {
                                null
                            }
                        }
                        .toByteArray()
                    sha256(encoded).hex()
                } else {
                    it
                }
            },
            authentication = "",
        )
    }.getOrNull()
}

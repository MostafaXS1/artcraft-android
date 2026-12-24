package com.artcraft.launcher.utility.common

import android.content.Intent
import com.artcraft.launcher.utility.common.extension.get

fun shareUrl(packageName: String, repoAddress: String) =
    "https://github.com/MostafaXS1/artcraft-android#app-$packageName"

private val httpScheme = arrayOf("http", "https")
private val fdroidRepoScheme = arrayOf("fdroidrepo", "fdroidrepos")

private val supportedExternalHosts = arrayOf(
    "github.com",
)

fun Intent.deeplinkType(): DeeplinkType? {
    val data = data ?: return null

    return when (data.scheme) {
        "package",
        "fdroid.app",
        -> {
            val packageName = data.schemeSpecificPart?.nullIfEmpty()
                ?: invalidDeeplink("Invalid packageName: $data")
            DeeplinkType.AppDetail(packageName)
        }

        in fdroidRepoScheme -> {
            val repoAddress = when (data.scheme) {
                "fdroidrepos" -> {
                    dataString!!.replaceFirst("fdroidrepos", "https")
                }
                "fdroidrepo" -> {
                    dataString!!.replaceFirst("fdroidrepo", "https")
                }
                else -> {
                    invalidDeeplink("No repo address: $data")
                }
            }

            DeeplinkType.AddRepository(repoAddress)
        }

        "market" if data.host == "details" -> {
            val packageName = data["id"]?.nullIfEmpty()
                ?: invalidDeeplink("Invalid packageName: $data")
            DeeplinkType.AppDetail(packageName)
        }

        "market" if data.host == "search" -> {
            val packageName = data["q"]?.nullIfEmpty()
                ?: invalidDeeplink("Invalid query: $data")
            DeeplinkType.AppSearch(packageName)
        }

        in httpScheme -> {
            when (data.host) {
                in supportedExternalHosts -> {
                    val packageName = data.lastPathSegment?.nullIfEmpty()
                        ?: invalidDeeplink("Invalid packageName: $data")
                    DeeplinkType.AppDetail(packageName)
                }

                else -> null
            }
        }
        else -> null
    }
}

val Intent.getInstallPackageName: String?
    get() = if (data?.scheme == "package") data?.schemeSpecificPart?.nullIfEmpty() else null

class InvalidDeeplink(override val message: String?) : IllegalStateException(message)

@Suppress("NOTHING_TO_INLINE")
private inline fun invalidDeeplink(message: String): Nothing = throw InvalidDeeplink(message)

sealed interface DeeplinkType {

    class AddRepository(val address: String) : DeeplinkType

    class AppDetail(val packageName: String, val repoAddress: String? = null) : DeeplinkType

    class AppSearch(val query: String) : DeeplinkType
}

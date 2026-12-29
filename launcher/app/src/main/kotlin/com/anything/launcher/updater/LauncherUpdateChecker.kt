package com.anything.launcher.updater

import android.content.Context
import android.net.Uri
import com.anything.launcher.BuildConfig
import com.anything.launcher.utility.common.cache.Cache
import java.io.File
import java.io.FileOutputStream
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject

object LauncherUpdateChecker {
    const val UPDATE_CACHE_FILE = "launcher-update.apk"

    private const val PREFS_NAME = "launcher_updater"
    private const val KEY_LAST_CHECK_MS = "last_check_ms"
    private const val KEY_DISMISSED_TAG = "dismissed_tag"
    private const val CHECK_INTERVAL_MS = 6L * 60L * 60L * 1000L

    private val client: OkHttpClient by lazy {
        OkHttpClient.Builder()
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(30, TimeUnit.SECONDS)
            .followRedirects(true)
            .build()
    }

    data class AvailableUpdate(
        val tagName: String,
        val versionLabel: String,
        val assetName: String,
        val downloadUrl: String,
        val htmlUrl: String,
        val sizeBytes: Long,
    )

    sealed interface CheckResult {
        data class UpdateAvailable(val update: AvailableUpdate) : CheckResult
        data class UpToDate(val currentVersion: String) : CheckResult
        data class Failed(val message: String) : CheckResult
    }

    fun shouldAutoCheck(context: Context, nowMs: Long = System.currentTimeMillis()): Boolean {
        val last = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getLong(KEY_LAST_CHECK_MS, 0L)
        return nowMs - last >= CHECK_INTERVAL_MS
    }

    fun isDismissed(context: Context, tagName: String): Boolean {
        val dismissed = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getString(KEY_DISMISSED_TAG, null)
        return dismissed == tagName
    }

    fun dismiss(context: Context, tagName: String) {
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .putString(KEY_DISMISSED_TAG, tagName)
            .apply()
    }

    fun isLauncherAsset(name: String): Boolean {
        val lower = name.lowercase()
        return lower == "android-anything-launcher.apk" || lower == "artcraft-launcher.apk"
    }

    private fun parseVersionParts(raw: String): List<Int> {
        val cleaned = raw.trim().removePrefix("v").removePrefix("V")
        if (cleaned.isEmpty()) return emptyList()
        return cleaned.split('.').map { segment ->
            val digits = segment.takeWhile { it.isDigit() }
            digits.toIntOrNull() ?: 0
        }
    }

    fun compareVersions(latest: String, current: String): Int {
        val a = parseVersionParts(latest)
        val b = parseVersionParts(current)
        if (a.isEmpty() || b.isEmpty()) return 0
        val count = maxOf(a.size, b.size)
        for (i in 0 until count) {
            val av = a.getOrElse(i) { 0 }
            val bv = b.getOrElse(i) { 0 }
            if (av != bv) return av.compareTo(bv)
        }
        return 0
    }

    suspend fun check(context: Context, force: Boolean = false): CheckResult =
        withContext(Dispatchers.IO) {
            val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            val now = System.currentTimeMillis()
            if (!force && !shouldAutoCheck(context, now)) {
                return@withContext CheckResult.UpToDate(BuildConfig.BUILDER_VERSION)
            }
            prefs.edit().putLong(KEY_LAST_CHECK_MS, now).apply()

            try {
                val request = Request.Builder()
                    .url(BuildConfig.LAUNCHER_RELEASE_API_URL)
                    .header("Accept", "application/vnd.github+json")
                    .header("User-Agent", "Android-Anything-Launcher/${BuildConfig.VERSION_NAME}")
                    .build()

                client.newCall(request).execute().use { response ->
                    if (!response.isSuccessful) {
                        return@withContext CheckResult.Failed("HTTP ${response.code}")
                    }
                    val body = response.body?.string().orEmpty()
                    if (body.isBlank()) {
                        return@withContext CheckResult.Failed("Empty response")
                    }
                    val json = JSONObject(body)
                    val tagName = json.optString("tag_name").trim()
                    if (tagName.isEmpty()) {
                        return@withContext CheckResult.Failed("Missing release tag")
                    }
                    val htmlUrl = json.optString("html_url")
                        .ifBlank { BuildConfig.LAUNCHER_RELEASE_PAGE_URL }
                    val assets = json.optJSONArray("assets")
                    var matchedAsset: JSONObject? = null
                    if (assets != null) {
                        for (i in 0 until assets.length()) {
                            val item = assets.optJSONObject(i) ?: continue
                            if (isLauncherAsset(item.optString("name"))) {
                                matchedAsset = item
                                break
                            }
                        }
                    }
                    if (matchedAsset == null) {
                        return@withContext CheckResult.UpToDate(BuildConfig.BUILDER_VERSION)
                    }
                    val downloadUrl = matchedAsset.optString("browser_download_url").trim()
                    val assetName = matchedAsset.optString("name").trim()
                    val sizeBytes = matchedAsset.optLong("size", 0L)
                    if (downloadUrl.isEmpty() || !Uri.parse(downloadUrl).scheme.equals("https", true)) {
                        return@withContext CheckResult.Failed("Invalid download URL")
                    }

                    val current = BuildConfig.BUILDER_VERSION
                    if (compareVersions(tagName, current) > 0) {
                        if (!force && isDismissed(context, tagName)) {
                            return@withContext CheckResult.UpToDate(current)
                        }
                        val label = if (tagName.startsWith("v", ignoreCase = true)) tagName else "v$tagName"
                        CheckResult.UpdateAvailable(
                            AvailableUpdate(
                                tagName = tagName,
                                versionLabel = label,
                                assetName = assetName,
                                downloadUrl = downloadUrl,
                                htmlUrl = htmlUrl,
                                sizeBytes = sizeBytes,
                            ),
                        )
                    } else {
                        CheckResult.UpToDate(current)
                    }
                }
            } catch (t: Throwable) {
                CheckResult.Failed(t.message ?: t.javaClass.simpleName)
            }
        }

    suspend fun downloadApk(context: Context, update: AvailableUpdate): String =
        withContext(Dispatchers.IO) {
            val targetFile = Cache.getReleaseFile(context, UPDATE_CACHE_FILE)
            val partFile = File(targetFile.parentFile, "$UPDATE_CACHE_FILE.part")
            val request = Request.Builder()
                .url(update.downloadUrl)
                .header("User-Agent", "Android-Anything-Launcher/${BuildConfig.VERSION_NAME}")
                .build()

            client.newCall(request).execute().use { response ->
                if (!response.isSuccessful) {
                    throw IllegalStateException("Download failed: HTTP ${response.code}")
                }
                val body = response.body ?: throw IllegalStateException("Empty APK response")
                body.byteStream().use { input ->
                    FileOutputStream(partFile).use { output ->
                        val buffer = ByteArray(64 * 1024)
                        while (true) {
                            val read = input.read(buffer)
                            if (read <= 0) break
                            output.write(buffer, 0, read)
                        }
                        output.flush()
                    }
                }
            }
            if (targetFile.exists()) targetFile.delete()
            if (!partFile.renameTo(targetFile)) {
                partFile.copyTo(targetFile, overwrite = true)
                partFile.delete()
            }
            // Refresh world-readable mode via Cache helper for the package installer.
            Cache.getReleaseFile(context, UPDATE_CACHE_FILE)
            UPDATE_CACHE_FILE
        }
}

package com.anything.launcher.content

import android.content.Context
import android.content.SharedPreferences
import androidx.core.content.edit
import com.anything.launcher.database.Database
import com.anything.launcher.migration.LegacyPackageNames
import com.anything.launcher.model.ProductPreference
import com.anything.launcher.utility.common.extension.Json
import com.anything.launcher.utility.common.extension.parseDictionary
import com.anything.launcher.utility.common.extension.writeDictionary
import com.anything.launcher.utility.serialization.productPreference
import com.anything.launcher.utility.serialization.serialize
import java.io.ByteArrayOutputStream
import java.nio.charset.Charset
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.launch

object ProductPreferences {
    private val defaultProductPreference = ProductPreference(false, 0L)
    private lateinit var preferences: SharedPreferences
    private val mutableSubject = MutableSharedFlow<Pair<String, Long?>>(
        extraBufferCapacity = Int.MAX_VALUE,
    )
    private val subject = mutableSubject.asSharedFlow()

    fun init(context: Context, scope: CoroutineScope) {
        preferences = context.getSharedPreferences("product_preferences", Context.MODE_PRIVATE)
        migrateLegacyPackageKeys()
        Database.LockAdapter.putAll(
            preferences.all.keys.mapNotNull { packageName ->
                this[packageName].databaseVersionCode?.let { Pair(packageName, it) }
            },
        )
        scope.launch {
            subject.collect { (packageName, versionCode) ->
                if (versionCode != null) {
                    Database.LockAdapter.put(Pair(packageName, versionCode))
                } else {
                    Database.LockAdapter.delete(packageName)
                }
            }
        }
    }

    private val ProductPreference.databaseVersionCode: Long?
        get() = when {
            ignoreUpdates -> 0L
            ignoreVersionCode > 0L -> ignoreVersionCode
            else -> null
        }

    private fun migrateLegacyPackageKeys() {
        val entries = preferences.all
        val legacyKeys = entries.keys.filter { LegacyPackageNames.isLegacy(it) }
        if (legacyKeys.isEmpty()) return
        preferences.edit {
            for (legacyKey in legacyKeys) {
                val currentKey = LegacyPackageNames.migrate(legacyKey)
                if (!preferences.contains(currentKey)) {
                    val value = entries[legacyKey]
                    if (value is String) putString(currentKey, value)
                }
                remove(legacyKey)
            }
        }
    }

    operator fun get(packageName: String): ProductPreference {
        val key = LegacyPackageNames.migrate(packageName)
        return if (preferences.contains(key)) {
            try {
                Json.factory.createParser(preferences.getString(key, "{}"))
                    .use { it.parseDictionary { productPreference() } }
            } catch (e: Exception) {
                e.printStackTrace()
                defaultProductPreference
            }
        } else {
            defaultProductPreference
        }
    }

    operator fun set(packageName: String, productPreference: ProductPreference) {
        val key = LegacyPackageNames.migrate(packageName)
        val oldProductPreference = this[key]
        preferences.edit {
            putString(
                key,
                ByteArrayOutputStream().apply {
                    Json.factory.createGenerator(this)
                        .use { it.writeDictionary(productPreference::serialize) }
                }.toByteArray().toString(Charset.defaultCharset()),
            )
        }
        if (oldProductPreference.ignoreUpdates != productPreference.ignoreUpdates ||
            oldProductPreference.ignoreVersionCode != productPreference.ignoreVersionCode
        ) {
            mutableSubject.tryEmit(Pair(key, productPreference.databaseVersionCode))
        }
    }
}

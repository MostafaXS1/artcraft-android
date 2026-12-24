package com.artcraft.launcher.database

import android.content.Context
import android.net.Uri
import com.fasterxml.jackson.core.JsonToken
import com.artcraft.launcher.di.ApplicationScope
import com.artcraft.launcher.di.IoDispatcher
import com.artcraft.launcher.model.Repository
import com.artcraft.launcher.utility.common.Exporter
import com.artcraft.launcher.utility.common.extension.Json
import com.artcraft.launcher.utility.common.extension.forEach
import com.artcraft.launcher.utility.common.extension.forEachKey
import com.artcraft.launcher.utility.common.extension.parseDictionary
import com.artcraft.launcher.utility.common.extension.writeArray
import com.artcraft.launcher.utility.common.extension.writeDictionary
import com.artcraft.launcher.utility.serialization.repository
import com.artcraft.launcher.utility.serialization.serialize
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import javax.inject.Inject
import javax.inject.Singleton

@Singleton
class RepositoryExporter @Inject constructor(
    @param:ApplicationContext private val context: Context,
    @param:ApplicationScope private val scope: CoroutineScope,
    @param:IoDispatcher private val ioDispatcher: CoroutineDispatcher,
) : Exporter<List<Repository>> {
    override suspend fun export(item: List<Repository>, target: Uri) {
        scope.launch(ioDispatcher) {
            val stream = context.contentResolver.openOutputStream(target, "wt")
            Json.factory.createGenerator(stream).use { generator ->
                generator.writeDictionary {
                    writeArray("repositories") {
                        item.map {
                            it.copy(
                                id = -1,
                                mirrors = if (it.enabled) it.mirrors else emptyList(),
                                lastModified = "",
                                entityTag = "",
                            )
                        }.forEach { repo ->
                            writeDictionary {
                                repo.serialize(this)
                            }
                        }
                    }
                }
            }
        }
    }

    override suspend fun import(target: Uri): List<Repository> = withContext(ioDispatcher) {
        val list = mutableListOf<Repository>()
        val stream = context.contentResolver.openInputStream(target)
        Json.factory.createParser(stream).use { generator ->
            generator?.parseDictionary {
                forEachKey {
                    if (it.array("repositories")) {
                        forEach(JsonToken.START_OBJECT) {
                            val repo = repository()
                            list.add(repo)
                        }
                    }
                }
            }
        }
        list
    }
}

package com.artcraft.launcher.data.local.model

import androidx.room.Entity
import androidx.room.PrimaryKey
import com.artcraft.launcher.data.model.Authentication
import com.artcraft.launcher.data.model.FilePath
import com.artcraft.launcher.data.model.Fingerprint
import com.artcraft.launcher.data.model.Html
import com.artcraft.launcher.data.model.Repo
import com.artcraft.launcher.data.model.VersionInfo
import com.artcraft.launcher.sync.v2.model.RepoV2

/**
 * `enabled` flag will be kept in datastore and will be updated there only
 * `deleted` is not needed as we will delete all required data when deleting repo or disabling it
 * */
@Entity(tableName = "repository")
data class RepoEntity(
    val address: String,
    val webBaseUrl: String?,
    val fingerprint: Fingerprint,
    val timestamp: Long?,
    @PrimaryKey(autoGenerate = true)
    val id: Int = 0,
)

fun RepoV2.repoEntity(
    id: Int,
    fingerprint: Fingerprint,
) = RepoEntity(
    id = id,
    address = address,
    timestamp = timestamp,
    fingerprint = fingerprint,
    webBaseUrl = webBaseUrl,
)

fun RepoEntity.toRepo(
    name: String,
    description: String,
    icon: String?,
    mirrors: List<String>,
    enabled: Boolean,
    authentication: Authentication?,
) = Repo(
    icon = FilePath(address, icon),
    name = name,
    description = Html(description),
    fingerprint = fingerprint,
    authentication = authentication,
    enabled = enabled,
    address = address,
    versionInfo = timestamp?.let { VersionInfo(timestamp = it, etag = null) },
    mirrors = mirrors,
    id = id,
)

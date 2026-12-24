package com.artcraft.launcher.sync

import com.artcraft.launcher.data.model.Repo

interface Syncable<T> {
    suspend fun sync(repo: Repo, block: (SyncState) -> Unit)
}

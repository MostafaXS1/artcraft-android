package com.anything.launcher.sync

import com.anything.launcher.data.model.Repo

interface Syncable<T> {
    suspend fun sync(repo: Repo, block: (SyncState) -> Unit)
}

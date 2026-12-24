package com.artcraft.launcher.utility.common.extension

import kotlinx.coroutines.CancellationException

@Suppress("NOTHING_TO_INLINE")
inline fun Exception.exceptCancellation() {
    printStackTrace()
    if (this is CancellationException) throw this
}

@Suppress("NOTHING_TO_INLINE")
inline fun Throwable.exceptCancellation() {
    printStackTrace()
    if (this is CancellationException) throw this
}

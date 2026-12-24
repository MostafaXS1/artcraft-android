package com.artcraft.launcher.data.model

import com.artcraft.launcher.network.DataSize

interface DataFile {
    val name: String
    val hash: String
    val size: DataSize
}

package com.anything.launcher.data.model

import com.anything.launcher.network.DataSize

interface DataFile {
    val name: String
    val hash: String
    val size: DataSize
}

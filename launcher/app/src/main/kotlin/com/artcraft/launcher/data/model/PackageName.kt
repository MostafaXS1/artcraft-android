package com.artcraft.launcher.data.model

@JvmInline
value class PackageName(val name: String)

fun String.toPackageName() = PackageName(this)

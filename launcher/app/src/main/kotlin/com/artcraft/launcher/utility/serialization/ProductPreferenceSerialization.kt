package com.artcraft.launcher.utility.serialization

import com.fasterxml.jackson.core.JsonGenerator
import com.fasterxml.jackson.core.JsonParser
import com.artcraft.launcher.model.ProductPreference
import com.artcraft.launcher.utility.common.extension.forEachKey

fun ProductPreference.serialize(generator: JsonGenerator) {
    generator.writeBooleanField("ignoreUpdates", ignoreUpdates)
    generator.writeNumberField("ignoreVersionCode", ignoreVersionCode)
}

fun JsonParser.productPreference(): ProductPreference {
    var ignoreUpdates = false
    var ignoreVersionCode = 0L
    forEachKey {
        when {
            it.boolean("ignoreUpdates") -> ignoreUpdates = valueAsBoolean
            it.number("ignoreVersionCode") -> ignoreVersionCode = valueAsLong
            else -> skipChildren()
        }
    }
    return ProductPreference(ignoreUpdates, ignoreVersionCode)
}

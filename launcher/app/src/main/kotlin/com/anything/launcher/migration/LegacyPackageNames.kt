package com.anything.launcher.migration

import android.content.Context
import android.database.sqlite.SQLiteDatabase
import androidx.sqlite.db.SupportSQLiteDatabase
import java.io.File

/**
 * Package-scheme migration helpers for the Android-Anything rename:
 * `com.artcraft.<app>` (and TraceDraw's old `dev.tracedraw.app`) -> `com.anything.<app>`.
 */
object LegacyPackageNames {
    const val CURRENT_PREFIX = "com.anything."
    const val LEGACY_PREFIX = "com.artcraft."
    const val CURRENT_TRACEDRAW = "com.anything.tracedraw"
    const val LEGACY_TRACEDRAW = "dev.tracedraw.app"
    const val CURRENT_LAUNCHER = "com.anything.launcher"
    const val LEGACY_LAUNCHER = "com.artcraft.launcher"

    fun migrate(packageName: String): String = when {
        packageName == LEGACY_TRACEDRAW -> CURRENT_TRACEDRAW
        packageName.startsWith(LEGACY_PREFIX) -> CURRENT_PREFIX + packageName.removePrefix(LEGACY_PREFIX)
        else -> packageName
    }

    fun legacy(packageName: String): String? = when {
        packageName == CURRENT_TRACEDRAW -> LEGACY_TRACEDRAW
        packageName.startsWith(CURRENT_PREFIX) -> LEGACY_PREFIX + packageName.removePrefix(CURRENT_PREFIX)
        else -> null
    }

    fun isLegacy(packageName: String): Boolean =
        packageName.startsWith(LEGACY_PREFIX) || packageName == LEGACY_TRACEDRAW

    fun migrateAll(packageNames: Set<String>): Set<String> =
        packageNames.mapTo(mutableSetOf()) { migrate(it) }

    private fun sqlMigrate(column: String): String =
        """CASE
            WHEN $column = '$LEGACY_TRACEDRAW' THEN '$CURRENT_TRACEDRAW'
            WHEN $column LIKE '$LEGACY_PREFIX%' THEN '$CURRENT_PREFIX' || substr($column, ${LEGACY_PREFIX.length + 1})
            ELSE $column
        END"""

    /**
     * Rewrites stored package names in the legacy SQLite database (products, categories, installed
     * records, update locks and logs) after the package rename.
     */
    fun migrateLegacyDatabase(db: SQLiteDatabase) {
        for (table in listOf("product", "category", "installed", "lock", "rblog", "download_stats")) {
            val existing = existingColumns(db, table)
            if ("package_name" !in existing) continue
            try {
                db.execSQL(
                    "UPDATE OR REPLACE $table SET package_name = ${sqlMigrate("package_name")} " +
                        "WHERE package_name LIKE '$LEGACY_PREFIX%' OR package_name = '$LEGACY_TRACEDRAW'",
                )
            } catch (_: Throwable) {
                // A legacy database can be partially migrated; keep startup resilient.
            }
        }
        val productColumns = existingColumns(db, "product")
        for (blobColumn in listOf("data", "data_item")) {
            if (blobColumn !in productColumns) continue
            try {
                db.execSQL(
                    """UPDATE product SET $blobColumn = CAST(
                        REPLACE(REPLACE(CAST($blobColumn AS TEXT), '"packageName":"$LEGACY_PREFIX', '"packageName":"$CURRENT_PREFIX'), '"packageName":"$LEGACY_TRACEDRAW"', '"packageName":"$CURRENT_TRACEDRAW"') AS BLOB)
                    """.trimIndent(),
                )
            } catch (_: Throwable) {
            }
        }
    }

    private fun existingColumns(db: SQLiteDatabase, table: String): Set<String> {
        val result = mutableSetOf<String>()
        try {
            db.rawQuery("PRAGMA table_info($table)", null).use { cursor ->
                val nameIndex = cursor.getColumnIndex("name")
                while (cursor.moveToNext()) {
                    if (nameIndex >= 0) result += cursor.getString(nameIndex)
                }
            }
        } catch (_: Throwable) {
        }
        return result
    }

    fun migrateLegacyRoomDatabase(db: SupportSQLiteDatabase) {
        for (table in listOf("app", "installed")) {
            try {
                db.execSQL("UPDATE OR REPLACE $table SET packageName = ${sqlMigrate("packageName")}")
            } catch (_: Throwable) {
            }
        }
    }
}

/**
 * Best-effort copy of the old launcher package's private data (`databases/`, `shared_prefs/`,
 * `datastore/`) into the renamed package. Android normally forbids cross-package access, so this
 * runs only when the old directory is readable (rooted/legacy devices or a restored backup);
 * otherwise the package-name rewrites above still keep any restored data consistent.
 */
object LegacyLauncherDataMigration {
    fun migrate(context: Context) {
        try {
            val current = context.packageName
            if (current != LegacyPackageNames.CURRENT_LAUNCHER) return
            val newDataDir = context.filesDir.parentFile ?: return
            val roots = listOf(
                File("/data/user/0/${LegacyPackageNames.LEGACY_LAUNCHER}"),
                File("/data/data/${LegacyPackageNames.LEGACY_LAUNCHER}"),
            )
            val old = roots.firstOrNull { it.isDirectory && it.canonicalPath != newDataDir.canonicalPath }
                ?: return
            for (sub in listOf("databases", "shared_prefs", "datastore", "files")) {
                val src = File(old, sub)
                if (src.isDirectory) copyTreeIfMissing(src, File(newDataDir, sub))
            }
        } catch (_: Throwable) {
        }
    }

    private fun copyTreeIfMissing(src: File, dst: File) {
        try {
            if (src.isFile) {
                if (!dst.exists()) {
                    dst.parentFile?.mkdirs()
                    src.inputStream().use { input -> dst.outputStream().use { input.copyTo(it) } }
                }
                return
            }
            if (!src.isDirectory) return
            dst.mkdirs()
            src.listFiles()?.forEach { child ->
                copyTreeIfMissing(child, File(dst, child.name))
            }
        } catch (_: Throwable) {
        }
    }
}

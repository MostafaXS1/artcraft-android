package com.anything.launcher.data.local

import android.content.Context
import androidx.room.Database
import androidx.room.Room
import androidx.room.RoomDatabase
import androidx.room.TypeConverters
import androidx.sqlite.db.SupportSQLiteDatabase
import com.anything.launcher.data.local.converters.Converters
import com.anything.launcher.data.local.converters.PermissionConverter
import com.anything.launcher.data.local.dao.AppDao
import com.anything.launcher.data.local.dao.AuthDao
import com.anything.launcher.data.local.dao.IndexDao
import com.anything.launcher.data.local.dao.InstalledDao
import com.anything.launcher.data.local.dao.RepoDao
import com.anything.launcher.data.local.model.AntiFeatureAppRelation
import com.anything.launcher.data.local.model.AntiFeatureEntity
import com.anything.launcher.data.local.model.AntiFeatureRepoRelation
import com.anything.launcher.data.local.model.AppEntity
import com.anything.launcher.data.local.model.AuthenticationEntity
import com.anything.launcher.data.local.model.AuthorEntity
import com.anything.launcher.data.local.model.CategoryAppRelation
import com.anything.launcher.data.local.model.CategoryEntity
import com.anything.launcher.data.local.model.CategoryRepoRelation
import com.anything.launcher.data.local.model.DonateEntity
import com.anything.launcher.data.local.model.GraphicEntity
import com.anything.launcher.data.local.model.InstalledEntity
import com.anything.launcher.data.local.model.LinksEntity
import com.anything.launcher.data.local.model.LocalizedAppDescriptionEntity
import com.anything.launcher.data.local.model.LocalizedAppIconEntity
import com.anything.launcher.data.local.model.LocalizedAppNameEntity
import com.anything.launcher.data.local.model.LocalizedAppSummaryEntity
import com.anything.launcher.data.local.model.LocalizedRepoDescriptionEntity
import com.anything.launcher.data.local.model.LocalizedRepoIconEntity
import com.anything.launcher.data.local.model.LocalizedRepoNameEntity
import com.anything.launcher.data.local.model.MirrorEntity
import com.anything.launcher.data.local.model.RepoEntity
import com.anything.launcher.data.local.model.ScreenshotEntity
import com.anything.launcher.data.local.model.VersionEntity
import com.anything.launcher.migration.LegacyPackageNames

@Database(
    version = 3,
    exportSchema = true,
    entities = [
        AntiFeatureEntity::class,
        AntiFeatureAppRelation::class,
        AntiFeatureRepoRelation::class,
        AuthenticationEntity::class,
        AuthorEntity::class,
        AppEntity::class,
        CategoryEntity::class,
        CategoryAppRelation::class,
        CategoryRepoRelation::class,
        DonateEntity::class,
        GraphicEntity::class,
        InstalledEntity::class,
        LinksEntity::class,
        MirrorEntity::class,
        RepoEntity::class,
        ScreenshotEntity::class,
        VersionEntity::class,
        // Localized Data
        LocalizedAppNameEntity::class,
        LocalizedAppSummaryEntity::class,
        LocalizedAppDescriptionEntity::class,
        LocalizedAppIconEntity::class,
        LocalizedRepoNameEntity::class,
        LocalizedRepoDescriptionEntity::class,
        LocalizedRepoIconEntity::class,
    ],
)
@TypeConverters(
    PermissionConverter::class,
    Converters::class,
)
abstract class ArtcraftDatabase : RoomDatabase() {
    abstract fun appDao(): AppDao
    abstract fun repoDao(): RepoDao
    abstract fun authDao(): AuthDao
    abstract fun indexDao(): IndexDao
    abstract fun installedDao(): InstalledDao
}

fun artcraftDatabase(context: Context): ArtcraftDatabase = Room
    .databaseBuilder(
        context = context,
        klass = ArtcraftDatabase::class.java,
        name = "artcraft_room",
    )
    .fallbackToDestructiveMigration(true)
    .addCallback(
        object : RoomDatabase.Callback() {
            override fun onOpen(db: SupportSQLiteDatabase) {
                super.onOpen(db)
                LegacyPackageNames.migrateLegacyRoomDatabase(db)
                db.query("PRAGMA synchronous = OFF")
                db.query("PRAGMA journal_mode = WAL")
            }
        },
    )
    .build()

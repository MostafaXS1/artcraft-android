package com.artcraft.launcher.data.local

import android.content.Context
import androidx.room.Database
import androidx.room.Room
import androidx.room.RoomDatabase
import androidx.room.TypeConverters
import androidx.sqlite.db.SupportSQLiteDatabase
import com.artcraft.launcher.data.local.converters.Converters
import com.artcraft.launcher.data.local.converters.PermissionConverter
import com.artcraft.launcher.data.local.dao.AppDao
import com.artcraft.launcher.data.local.dao.AuthDao
import com.artcraft.launcher.data.local.dao.IndexDao
import com.artcraft.launcher.data.local.dao.InstalledDao
import com.artcraft.launcher.data.local.dao.RepoDao
import com.artcraft.launcher.data.local.model.AntiFeatureAppRelation
import com.artcraft.launcher.data.local.model.AntiFeatureEntity
import com.artcraft.launcher.data.local.model.AntiFeatureRepoRelation
import com.artcraft.launcher.data.local.model.AppEntity
import com.artcraft.launcher.data.local.model.AuthenticationEntity
import com.artcraft.launcher.data.local.model.AuthorEntity
import com.artcraft.launcher.data.local.model.CategoryAppRelation
import com.artcraft.launcher.data.local.model.CategoryEntity
import com.artcraft.launcher.data.local.model.CategoryRepoRelation
import com.artcraft.launcher.data.local.model.DonateEntity
import com.artcraft.launcher.data.local.model.GraphicEntity
import com.artcraft.launcher.data.local.model.InstalledEntity
import com.artcraft.launcher.data.local.model.LinksEntity
import com.artcraft.launcher.data.local.model.LocalizedAppDescriptionEntity
import com.artcraft.launcher.data.local.model.LocalizedAppIconEntity
import com.artcraft.launcher.data.local.model.LocalizedAppNameEntity
import com.artcraft.launcher.data.local.model.LocalizedAppSummaryEntity
import com.artcraft.launcher.data.local.model.LocalizedRepoDescriptionEntity
import com.artcraft.launcher.data.local.model.LocalizedRepoIconEntity
import com.artcraft.launcher.data.local.model.LocalizedRepoNameEntity
import com.artcraft.launcher.data.local.model.MirrorEntity
import com.artcraft.launcher.data.local.model.RepoEntity
import com.artcraft.launcher.data.local.model.ScreenshotEntity
import com.artcraft.launcher.data.local.model.VersionEntity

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
                db.query("PRAGMA synchronous = OFF")
                db.query("PRAGMA journal_mode = WAL")
            }
        },
    )
    .build()

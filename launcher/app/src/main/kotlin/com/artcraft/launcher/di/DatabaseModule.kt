package com.artcraft.launcher.di

import android.content.Context
import com.artcraft.launcher.data.PrivacyRepository
import com.artcraft.launcher.data.local.ArtcraftDatabase
import com.artcraft.launcher.data.local.dao.AppDao
import com.artcraft.launcher.data.local.dao.AuthDao
import com.artcraft.launcher.data.local.dao.IndexDao
import com.artcraft.launcher.data.local.dao.InstalledDao
import com.artcraft.launcher.data.local.dao.RepoDao
import com.artcraft.launcher.data.local.artcraftDatabase
import com.artcraft.launcher.datastore.SettingsRepository
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.android.qualifiers.ApplicationContext
import dagger.hilt.components.SingletonComponent
import javax.inject.Singleton

@Module
@InstallIn(SingletonComponent::class)
object DatabaseModule {

    @Singleton
    @Provides
    fun provideDatabase(
        @ApplicationContext
        context: Context,
    ): ArtcraftDatabase = artcraftDatabase(context)

    @Singleton
    @Provides
    fun provideAppDao(
        db: ArtcraftDatabase,
    ): AppDao = db.appDao()

    @Singleton
    @Provides
    fun provideRepoDao(
        db: ArtcraftDatabase,
    ): RepoDao = db.repoDao()

    @Singleton
    @Provides
    fun provideAuthDao(
        db: ArtcraftDatabase,
    ): AuthDao = db.authDao()

    @Singleton
    @Provides
    fun provideInstallDao(
        db: ArtcraftDatabase,
    ): InstalledDao = db.installedDao()

    @Singleton
    @Provides
    fun provideIndexDao(
        db: ArtcraftDatabase,
    ): IndexDao = db.indexDao()

    @Singleton
    @Provides
    fun providePrivacyRepository(
        settingsRepository: SettingsRepository,
    ): PrivacyRepository = PrivacyRepository(
        settingsRepo = settingsRepository,
    )
}

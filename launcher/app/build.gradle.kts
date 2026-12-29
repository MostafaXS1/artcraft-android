import com.android.build.gradle.internal.tasks.factory.dependsOn

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.ksp)
    alias(libs.plugins.hilt)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.kotlin.parcelize)
    alias(libs.plugins.compose)
}

fun String.quoted(): String = "\"" + replace("\\", "\\\\").replace("\"", "\\\"") + "\""

fun env(name: String): String? = System.getenv(name)?.takeIf { it.isNotBlank() }

val artcraftFdroidRepoAddress: String =
    providers.gradleProperty("artcraftFdroidRepoAddress")
        .orElse(providers.environmentVariable("ARTCRAFT_FDROID_REPO_URL"))
        .getOrElse("https://raw.githubusercontent.com/MostafaXS1/artcraft-android/fdroid-repo")

val artcraftFdroidRepoFingerprint: String =
    providers.gradleProperty("artcraftFdroidRepoFingerprint")
        .orElse(providers.environmentVariable("ARTCRAFT_FDROID_REPO_FINGERPRINT"))
        .getOrElse("0000000000000000000000000000000000000000000000000000000000000000")

val artcraftReleaseBuild = (System.getenv("RELEASE_BUILD") ?: "0").toIntOrNull()?.coerceAtLeast(0) ?: 0
val artcraftVersionName = "0.15.9" + if (artcraftReleaseBuild > 0) "-$artcraftReleaseBuild" else ""
val artcraftBuilderVersion: String = run {
    val buildCommon = rootProject.file("../lib/build-common.sh")
    if (buildCommon.isFile) {
        val match = Regex("""^BUILDER_VERSION="([^"]+)"""", RegexOption.MULTILINE)
            .find(buildCommon.readText())
        match?.groupValues?.get(1) ?: "0.9.0"
    } else {
        "0.9.0"
    }
}

android {
    namespace = "com.anything.launcher"
    compileSdk {
        version = release(37) {
            minorApiLevel = 1
        }
    }
    buildToolsVersion = "37.0.0"

    defaultConfig {
        applicationId = "com.anything.launcher"
        minSdk = 24
        targetSdk = 35
        versionName = artcraftVersionName
        // Above the old Rust launcher's 200000 + major*10000 + minor*100 + patch*10 formula.
        versionCode = 2_000_009 + artcraftReleaseBuild
        buildConfigField("String", "FDROID_REPO_ADDRESS", artcraftFdroidRepoAddress.quoted())
        buildConfigField("String", "FDROID_REPO_FINGERPRINT", artcraftFdroidRepoFingerprint.quoted())
        buildConfigField("String", "BUILDER_VERSION", artcraftBuilderVersion.quoted())
        buildConfigField(
            "String",
            "LAUNCHER_RELEASE_API_URL",
            "https://api.github.com/repos/MostafaXS1/artcraft-android/releases/latest".quoted(),
        )
        buildConfigField(
            "String",
            "LAUNCHER_RELEASE_PAGE_URL",
            "https://github.com/MostafaXS1/artcraft-android/releases/latest".quoted(),
        )

        testInstrumentationRunner = "com.anything.launcher.TestRunner"
    }

    signingConfigs {
        create("release") {
            enableV1Signing = true
            enableV2Signing = true
            enableV3Signing = true
            enableV4Signing = true
            val keystorePath = env("ARTCRAFT_KEYSTORE") ?: env("RELEASE_KEYSTORE")
            val fallback = rootProject.file("../keys/artcraft-builder.jks")
            val keystore = when {
                !keystorePath.isNullOrBlank() && file(keystorePath).exists() -> file(keystorePath)
                fallback.exists() -> fallback
                else -> null
            }
            if (keystore != null) {
                storeFile = keystore
                val passwordFile = rootProject.file("../keys/.keystore-password")
                val fallbackPassword = if (passwordFile.exists()) passwordFile.readText().trim() else "android"
                val storePass = env("ARTCRAFT_KEYSTORE_PASSWORD")
                    ?: env("RELEASE_KEYSTORE_PASSWORD")
                    ?: env("ARTCRAFT_KEY_PASSWORD")
                    ?: fallbackPassword
                storePassword = storePass
                keyAlias = env("ARTCRAFT_KEY_ALIAS")
                    ?: env("RELEASE_KEY_ALIAS")
                    ?: "artcraftbuilder"
                keyPassword = env("ARTCRAFT_KEY_PASSWORD")
                    ?: env("RELEASE_KEY_PASSWORD")
                    ?: storePass
            }
        }
    }

    androidResources.generateLocaleConfig = true

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard.pro",
            )
            val releaseSigning = signingConfigs.getByName("release")
            val isCi = !System.getenv("CI").isNullOrBlank() || System.getenv("GITHUB_ACTIONS") == "true"
            if (releaseSigning.storeFile != null) {
                signingConfig = releaseSigning
            } else if (isCi) {
                throw GradleException(
                    "Release build in CI requires a signing key (ARTCRAFT_KEYSTORE or keys/artcraft-builder.jks).",
                )
            } else {
                signingConfig = signingConfigs.getByName("debug")
            }
        }
        debug {
            applicationIdSuffix = ".debug"
            versionNameSuffix = ".d"
        }
    }

    packaging {
        resources {
            excludes += listOf(
                "/DebugProbesKt.bin",
                "/kotlin/**.kotlin_builtins",
                "/kotlin/**.kotlin_metadata",
                "/META-INF/**.kotlin_module",
                "/META-INF/**.pro",
                "/META-INF/**.version",
                "/META-INF/{AL2.0,LGPL2.1,LICENSE*}",
                "/META-INF/versions/9/previous-**.bin",
            )
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
        isCoreLibraryDesugaringEnabled = true
    }

    buildFeatures {
        compose = true
        viewBinding = true
        buildConfig = true
    }

    dependenciesInfo {
        includeInApk = false
        includeInBundle = false
    }

    testOptions {
        unitTests {
            isIncludeAndroidResources = true
            isReturnDefaultValues = true
            all {
                it.useJUnitPlatform()
                val processor = Runtime.getRuntime().availableProcessors() / 2
                if (processor > 1) it.maxParallelForks = processor
            }
        }
    }
}

ksp {
    arg("room.schemaLocation", "$projectDir/schemas")
    arg("room.generateKotlin", "true")
}

kotlin {
    compilerOptions {
        optIn.add("kotlin.RequiresOptIn")
    }
}

dependencies {
    implementation(libs.material)
    implementation(libs.core.ktx)
    implementation(libs.activity)
    implementation(libs.appcompat)
    implementation(libs.fragment.ktx)
    implementation(libs.lifecycle.viewModel)
    implementation(libs.recyclerview)
    implementation(libs.sqlite.ktx)

    implementation(libs.image.viewer)
    implementation(libs.bundles.coil)
    implementation(libs.quickie.foss)
    // Required for QuickieFOSS
    coreLibraryDesugaring(libs.desugar.jdk.libs)

    implementation(libs.datastore.core)
    implementation(libs.datastore.proto)

    implementation(libs.kotlin.stdlib)

    implementation(libs.bundles.coroutines)

    implementation(libs.libsu.core)
    implementation(libs.bundles.shizuku)

    implementation(libs.jackson.core)
    implementation(libs.serialization)

    implementation(libs.okhttp)
    implementation(libs.bundles.room)
    ksp(libs.room.compiler)

    implementation(libs.work.ktx)

    implementation(libs.hilt.core)
    implementation(libs.hilt.android)
    implementation(libs.hilt.ext.work)
    ksp(libs.hilt.compiler)
    ksp(libs.hilt.ext.compiler)

    // Compose dependencies
    implementation(platform(libs.compose.bom))
    implementation(libs.bundles.compose)
    debugImplementation(libs.bundles.compose.debug)

    testImplementation(platform(libs.junit.bom))
    testImplementation(libs.bundles.test.unit)
    testImplementation(libs.room.test)
    testImplementation(libs.robolectric)
    testImplementation(libs.arch.core.testing)
    testImplementation(libs.test.core)
    testImplementation(libs.test.core.ktx)
    testImplementation(libs.mockk)
    testImplementation(libs.turbine)
    testImplementation(libs.hilt.test)
    testRuntimeOnly(libs.junit.platform)
    testRuntimeOnly(libs.junit.vintage.engine)
    kspTest(libs.hilt.compiler)
    androidTestImplementation(libs.hilt.test)
    androidTestImplementation(libs.room.test)
    androidTestImplementation(libs.bundles.test.android)
    kspAndroidTest(libs.hilt.compiler)

    debugImplementation(libs.leakcanary)
}

// using a task as a preBuild dependency instead of a function that takes some time insures that it runs
// in /res are (almost) all languages that have a translated string is saved. this is safer and saves some time
task("detectAndroidLocals") {
    val langsList: MutableSet<String> = HashSet()

    // in /res are (almost) all languages that have a translated string is saved. this is safer and saves some time
    fileTree("src/main/res").visit {
        if (this.file.path.endsWith("strings.xml") &&
            this.file.canonicalFile.readText().contains("<string")
        ) {
            var languageCode = this.file.parentFile.name.replace("values-", "")
            languageCode = if (languageCode == "values") "en" else languageCode
            langsList.add(languageCode)
        }
    }
    val langsListString = "{${langsList.sorted().joinToString(",") { "\"${it}\"" }}}"
    android.defaultConfig.buildConfigField("String[]", "DETECTED_LOCALES", langsListString)
}
tasks.preBuild.dependsOn("detectAndroidLocals")

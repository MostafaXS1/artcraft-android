# ArtCraft Launcher

ArtCraft Launcher is the Android app store and updater for the ArtCraft ecosystem:
the official Storytold suite (PhotoCraft, VectorCraft, FilmCraft, …) and community
ports. It is a rebranded native-Android fork of
[Droid-ify](https://github.com/Droid-ify/client) v0.7.8, licensed under
GPL-3.0-or-later. See [CREDITS.md](CREDITS.md), [UPSTREAM.md](UPSTREAM.md) and
`LICENSE`.

## Build

The build is Gradle-only (AGP 9.4, Kotlin 2.4, Android SDK 37.1, JDK 21):

```sh
./gradlew --no-daemon assembleRelease
```

CI builds only this launcher when a commit carries `[ci: launcher]`:

```sh
git commit --allow-empty -m "chore(ci): build launcher [ci: launcher]"
```

The CI job restores the existing ArtCraft keystore from repository secrets, signs
the APK with v1/v2/v3 schemes, validates `com.artcraft.launcher`, and uploads
`Artcraft-launcher.apk` as the `artcraft-launcher-apk` artifact. Configuration for
the custom F-Droid repository and signing key is in
[FDROID_SETUP.md](FDROID_SETUP.md).

## Repository

The launcher is pre-seeded with the **ArtCraft** F-Droid repository generated from
GitHub Release APKs. Metadata/icons live on the `fdroid-repo` branch; APKs stay on
GitHub Releases. Each app publishes separate `arm64-v8a` and `x86_64` APK assets
(RSCode is arm64-only); the repository index groups them under one app and the
launcher downloads the asset matching the device's detected ABI. Run the
**Update F-Droid Repository** workflow or generate locally with:

```sh
python3 scripts/generate_fdroid_repo.py --repo-dir /tmp/artcraft-repo
```

## License

GPL-3.0-or-later. Upstream Droid-ify attribution and all app credits are shown in
Settings → Credits & licenses.

# Upstream base and fork notes

- **Upstream**: [Droid-ify](https://github.com/Droid-ify/client)
- **Pinned tag / commit**: `v0.7.8` / `ff1453ed957f3b2382abce9a7eb9a9db8def3a3a`
- **License**: GPL-3.0-or-later (see `LICENSE` and `NOTICE`)

## Index format used by this fork

Droid-ify v0.7.8's active launcher entry point (`MainActivity` and
`RepositoryUpdater`) syncs **`index-v1.jar`** (containing `index-v1.json`) and
verifies the JAR's signing certificate against the repository fingerprint. The
newer Compose screens in the same upstream snapshot contain an unfinished v2
path, but they are not the active launcher UI or sync path. The generated
repository therefore publishes `index-v1.jar`, `index-v1.json`, icons and a
landing page under the `fdroid-repo` branch. APK downloads are linked directly
to GitHub Release asset URLs; `Release.getDownloadUrl` accepts absolute asset
URLs so the launcher fetches the existing release assets without storing the
~10 GB of APKs in the repository.

## Fork changes

- Rebranded application id `com.artcraft.launcher`, app name **ArtCraft Launcher**,
  identifier/package names and resources; removed Droid-ify branding and default
  third-party repositories.
- Paper/charcoal editorial Compose + XML theme, subjects in the classic XML screens,
  hairline list rows, monospace metadata, and quiet outlined actions.
- Tabs: **Updates**, **Installed**, **Official**, **Community**.
- App detail shows builder, upstream repo, license, version/versionCode, size,
  ABIs, release tag, SHA-256 hash, and release history.
- Pre-seeded only the ArtCraft F-Droid repository (address and fingerprint come
  from `ARTCRAFT_FDROID_REPO_URL` / `ARTCRAFT_FDROID_REPO_FINGERPRINT`).
- Removed the upstream IzzyOnDroid download-statistics/reproducibility workers;
  the repository metadata and credits are self-contained.
- Native Gradle release build (`assembleRelease`) with explicit v1/v2/v3 signing
  in `.github/workflows/build.yml`'s `build-launcher` job.
- Credits screen credits Droid-ify upstream, ArtCraft Android and all app authors,
  with the full GPL-3.0 text bundled.

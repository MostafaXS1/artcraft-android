# Frequently Asked Questions (FAQ)

## What does it mean to be unofficial?

ArtCraft Android is a community-driven, independent open-source initiative. We love the ArtCraft creative suite and want to make these desktop tools accessible on Android devices, but **we are not affiliated with, sponsored by, or endorsed by Storytold or the official ArtCraft project**.

In practice, this means:
- **Upstream Source Code:** The applications run the authentic desktop codebases pulled directly from upstream releases, coupled with our open-source Android runtime adapters (SAF document pickers, soft-keyboard IME, and touch/trackpad handling).
- **Independent Maintenance:** Upstream maintainers do not develop, test, or provide support for Android. All mobile porting work, Android compatibility patches, release packaging, and device-specific fixes are managed independently by our community.
- **Support & Issues:** For questions, bug reports, or feature requests regarding the Android ports, please use our [GitHub Issues](https://github.com/MostafaXS1/artcraft-android/issues) or join the [Artcraft Android Discord](https://discord.gg/J8GhXx8tCD) rather than contacting official ArtCraft / Storytold channels.

## How can we build and port apps so fast?

ArtCraft Android does not rewrite or maintain separate mobile forks of each application. Instead, our automated build harness pulls the exact upstream desktop Rust source code directly from official releases, applies modular Android runtime adapters (GameActivity, Storage Access Framework bridges, and native IME input), and vendors platform compatibility patches (for `winit`, `egui`, etc.). In CI, multi-tier caching (`sccache`, Cargo registry caching, and Gradle cache) allows parallel cross-compilation of all 36 applications in minutes rather than hours.

## Are these stripped-down mobile editions?

No. Every application is the full, unabridged PC desktop application running natively on Android (`aarch64-linux-android`). All desktop tools, rendering pipelines, panels, and format support are preserved.

## How does file storage work on Android?

The ports integrate with Android's Storage Access Framework (SAF). Clicking **File ▸ Open** or **Save** opens Android's native system document picker, giving you direct access to internal storage, SD cards, and connected cloud providers (Google Drive, Nextcloud, OneDrive, etc.).

## How do I add fonts to the apps?

Some apps also let you add fonts directly from inside the app, without using the shared `Fonts` folder or granting all-files access: look for **Add Font File…** and **Add Font Folder…** at the bottom of the **File** menu. Examples include PhotoCraft, VectorCraft, DesignCraft, TraceDraw, FigCraft, and EffectCraft. The font is picked with Android's system picker and registered with the app's own text engine, so you can use it right away.

All apps automatically detect fonts placed in the `Fonts` folder in internal storage (`storage/emulated/0/Fonts`, also seen as `/sdcard/Fonts`). You don't need root — this works on a regular Android device — and fonts added this way are available in every app, with no per-app importing. New fonts are picked up without restarting the app. This only works once the app has been granted "all files access", which the launcher asks for.

1. First, locate and select the font files in your file manager. Supported files are `.ttf`, `.otf`, `.ttc`, and `.otc` fonts.

   ![Selecting font files in a file manager](https://github.com/user-attachments/assets/5cd6f023-680f-484c-9808-9d250ef35f1b)

2. Then copy, or move, them.

   ![Copying or moving the selected fonts](https://github.com/user-attachments/assets/e2401c38-0297-469d-8bc5-a21f68aad378)

3. Open your file explorer, go to internal storage, and locate the `Fonts` folder. Create a folder named `Fonts` there if it doesn't exist yet, and place your fonts in it. You can move individual font files there, or whole folders containing fonts — subfolders are detected too.

   ![The Fonts folder in internal storage](https://github.com/user-attachments/assets/f01555f5-befe-43c0-bc06-7e51ba52e897)

4. Paste the fonts into that folder.

   ![Pasting the fonts into the Fonts folder](https://github.com/user-attachments/assets/24f02e8d-58ec-465c-8417-0e1e806dbc06)

Then open your ArtCraft apps and you'll see them added.

## Do touch gestures, stylus, mouse, and physical keyboards work?

Yes. The runtime adapts input across form factors:
- **Touch & Stylus:** Native two-finger scrolling, pinch zoom, and pen pressure where supported.
- **Mouse & Trackpad:** Full cursor hover states, right-click context menus, smooth trackpad scrolling, and mouse wheel navigation.
- **Keyboards:** Android soft keyboard (IME) with real-time text composition, as well as physical keyboard shortcut chords (`Ctrl`, `Alt`, `Shift`).

## How do I install and update the applications?

The recommended way is through the **ArtCraft Launcher** APK, which lets you browse, install, and update all official and community applications in one place. Alternatively, individual standalone APKs can be downloaded directly from [GitHub Releases](https://github.com/MostafaXS1/artcraft-android/releases/).

## How do I download and install a test build?

Pre-release test builds are CI builds, not the versions in the ArtCraft Launcher or [GitHub Releases](https://github.com/MostafaXS1/artcraft-android/releases/). If we've asked you to test a build, please test that build.

You need a **free GitHub account** for this: GitHub only lets you download CI builds (GitHub calls them "artifacts") while signed in. Create one for free at github.com if you don't have one, and sign in before you start.

1. Open the link we send you to the CI build, while signed in to GitHub.
2. **Scroll down** the page. The artifacts are near the bottom, under the heading **Artifacts** — not at the top. Keep scrolling past the summary and the list of jobs until you reach them.

   <img src="assets/github-scroll-down-to-artifacts.png" alt="GitHub CI build page on a phone, with a big arrow showing to scroll down to the Artifacts section near the bottom of the page" width="320">

3. Find the artifact named for the app you are testing (for example `wordcraft-apk`) and tap the **download icon** (the down arrow) next to its name. The other artifacts are for other apps — ignore those.

   <img src="assets/github-download-app-artifacts.png" alt="GitHub Artifacts list on a phone, with a red box around the list of app artifacts and an arrow pointing to the download icon next to each app" width="320">

4. The download arrives as a zip file. Unzip it (your Files app can usually do this), then open the `.apk` file inside it and install it as normal. You may see a Google Play Protect warning while installing — see the next question.

If the link does not open, or the artifacts are gone or expired, tell us and we will send you a fresh build and link.

## Why does Google Play Protect stop the install and flag the app as unsafe?

Because the APKs come from our GitHub Releases instead of Google Play, from developers Google has not verified. Play Protect treats unverified developers as suspicious by default, so it warns about or blocks the install — not necessarily because it found malware.

We're a small group of independent volunteers who haven't registered with Google, since that would mean paying Google's developer fee and handing over a government ID. Google's no-fee, no-ID option is capped at sharing with 50 devices for testing and personal use, which doesn't work for public releases. Depending on your device, region, and Android version, Google may still let you choose "Install anyway" (once its advanced flow for unverified apps is enabled), and installs over ADB are unaffected by the verification rollout.

If you agree that installing software on your own device shouldn't depend on that, please support the [Keep Android Open petition](https://keepandroidopen.org/).

## Do these apps have malware?

No. We take security very seriously and try to patch every vulnerability found by our automated detection systems. If you have any doubts, feel free to review our source code — it's all open source. We welcome [private vulnerability reports through GitHub](https://github.com/MostafaXS1/artcraft-android/security/advisories/new): if you find something, please report it privately rather than in a public issue, and we'll look into patching it.

## Can my open-source app be added to the launcher?

Yes! If you develop an open-source Rust, egui, or desktop creative application, we can index your APK in the ArtCraft Launcher catalog. Please contact us on our [Discord](https://discord.gg/J8GhXx8tCD) to discuss inclusion.

---

[← Back to README](../README.md)

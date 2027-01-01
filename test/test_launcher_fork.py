#!/usr/bin/env python3
"""Static regression checks for the rebranded native Android-Anything Launcher fork."""

from pathlib import Path
import json
import os
import re
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = ROOT / "launcher"
GRADLE = LAUNCHER / "app" / "build.gradle.kts"
BUILD_WORKFLOW = ROOT / ".github" / "workflows" / "build.yml"
REPO_WORKFLOW = ROOT / ".github" / "workflows" / "update-fdroid-repo.yml"


class TestArtCraftLauncherFork(unittest.TestCase):
    def test_gradle_is_rebranded_and_signed(self):
        text = GRADLE.read_text(encoding="utf-8")
        self.assertIn('namespace = "com.anything.launcher"', text)
        self.assertIn('applicationId = "com.anything.launcher"', text)
        self.assertIn('versionName = artcraftVersionName', text)
        self.assertIn('val artcraftVersionName = "0.15.9"', text)
        self.assertIn("versionCode = 2_000_009", text)
        for prop in ("enableV1Signing = true", "enableV2Signing = true", "enableV3Signing = true"):
            self.assertIn(prop, text)
        self.assertIn("FDROID_REPO_ADDRESS", text)
        self.assertIn("ARTCRAFT_KEYSTORE", text)
        self.assertIn("Release build in CI requires a signing key", text)
        # The old Rust/Cargo launcher is gone.
        self.assertFalse((LAUNCHER / "Cargo.toml").exists())
        self.assertFalse((LAUNCHER / "apps" / "artcraft-launcher-android").exists())

    def test_default_repository_is_only_artcraft(self):
        repo = (LAUNCHER / "app/src/main/kotlin/com/anything/launcher/model/Repository.kt").read_text(encoding="utf-8")
        self.assertIn("BuildConfig.FDROID_REPO_ADDRESS", repo)
        self.assertIn("BuildConfig.FDROID_REPO_FINGERPRINT", repo)
        self.assertIn('name = "Android-Anything"', repo)
        self.assertNotIn("f-droid.org", repo)
        self.assertNotIn("izzysoft", repo.lower())
        self.assertNotIn("guardianproject", repo.lower())
        db_helper = (
            LAUNCHER / "app/src/main/kotlin/com/anything/launcher/database/table/DatabaseHelper.kt"
        ).read_text(encoding="utf-8")
        self.assertNotIn("db.addOemRepositories()", db_helper)

    def test_upstream_branding_is_removed(self):
        pattern = re.compile(r"droid-?ify|com\.looker\.droidify|izzyondroid|guardianproject", re.I)
        allow = re.compile(
            r"license|copying|notice|credits|upstream|acknowledg|attribution|based on|fork of", re.I
        )
        offenders = []
        for path in LAUNCHER.rglob("*"):
            if not path.is_file() or path.suffix.lower() in {".png", ".jar", ".keystore", ".ttf"}:
                continue
            if path.name in {"LICENSE", "GPL-3.0.txt"}:
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for lineno, line in enumerate(content.splitlines(), 1):
                rendered = f"{path.relative_to(ROOT)}:{lineno}:{line}"
                if pattern.search(rendered) and not allow.search(rendered):
                    offenders.append(rendered[:160])
        self.assertEqual(offenders, [])

    def test_launcher_exposes_editorial_navigation_and_credits(self):
        app_list = (LAUNCHER / "app/src/main/kotlin/com/anything/launcher/ui/appList/AppListFragment.kt").read_text()
        for source in ("APPS", "UPDATES", "INSTALLED"):
            self.assertIn(f"{source}(", app_list)
        tabs = (
            LAUNCHER / "app/src/main/kotlin/com/anything/launcher/ui/tabsFragment/TabsFragment.kt"
        ).read_text()
        self.assertIn("setCurrentItem(initialSource.ordinal, false)", tabs)
        settings = (
            LAUNCHER / "app/src/main/kotlin/com/anything/launcher/compose/settings/SettingsScreen.kt"
        ).read_text()
        self.assertIn("onNavigateToRepos", settings)
        self.assertIn("onNavigateToCredits", settings)
        self.assertIn("manage_repositories", settings)
        credits = (LAUNCHER / "app/src/main/kotlin/com/anything/launcher/compose/credits/CreditsScreen.kt").read_text()
        self.assertIn("GPL-3.0-or-later", credits)
        self.assertIn("GPL-3.0.txt", credits)
        self.assertIn("credits_apps.txt", credits)
        self.assertIn("ArtCraft Launcher", (LAUNCHER / "NOTICE").read_text())
        self.assertIn("Droid-ify", (LAUNCHER / "LICENSE").read_text() + (LAUNCHER / "NOTICE").read_text())

    def test_app_detail_shows_transparency_metadata(self):
        detail = (
            LAUNCHER / "app/src/main/kotlin/com/anything/launcher/ui/appDetail/AppDetailAdapter.kt"
        ).read_text()
        layout = (LAUNCHER / "app/src/main/res/layout/metadata_item.xml").read_text()
        for field in ("metadata_version", "metadata_size", "metadata_abis", "metadata_release",
                      "metadata_builder", "metadata_source", "metadata_license", "metadata_hash"):
            self.assertIn(f'@+id/{field}', layout)
            self.assertIn(f"R.id.{field}", detail)
        self.assertIn("release.hash", detail)
        self.assertIn("product.releaseTag", detail)

    def test_build_workflow_expected_apk_counts_for_split_abis(self):
        workflow = BUILD_WORKFLOW.read_text(encoding="utf-8")
        blocks = re.findall(r"python3 - <<'PY'\n(.*?)\n\s*PY", workflow, re.S)
        prepare = textwrap.dedent(blocks[0])
        cases = [
            ("launcher-push", {
                "EVENT_NAME": "push", "GITHUB_REF": "refs/heads/launcher-testing",
                "COMMIT_MSG": "style(launcher): update [ci: launcher]",
                "INPUT_APPS": "", "INPUT_LAUNCHER": "", "INPUT_ARCH": "both",
            }, {"has_apps": "false", "build_launcher": "true", "expected_apks": "1", "abis": "arm64-v8a,x86_64"}),
            ("release-tag", {
                "EVENT_NAME": "push", "GITHUB_REF": "refs/tags/v1.0.0",
                "COMMIT_MSG": "Release v1.0.0",
                "INPUT_APPS": "", "INPUT_LAUNCHER": "", "INPUT_ARCH": "both",
            }, {"has_apps": "true", "build_launcher": "true", "expected_apks": "86", "abis": "arm64-v8a,x86_64"}),
        ]
        for name, env_values, expected in cases:
            with self.subTest(name=name), tempfile.NamedTemporaryFile("w+", delete=False) as out:
                out_path = out.name
            try:
                env = dict(os.environ, GITHUB_OUTPUT=out_path, **env_values)
                result = subprocess.run([os.sys.executable, "-c", prepare], env=env,
                                        capture_output=True, text=True, check=False)
                self.assertEqual(result.returncode, 0, result.stderr)
                values = dict(line.split("=", 1) for line in Path(out_path).read_text().splitlines() if "=" in line)
                for key, value in expected.items():
                    self.assertEqual(values.get(key), value)
            finally:
                Path(out_path).unlink(missing_ok=True)

    def test_launcher_workflow_builds_only_gradle_launcher(self):
        text = BUILD_WORKFLOW.read_text(encoding="utf-8")
        start = text.index("  build-launcher:")
        end = text.index("  bundle:", start)
        job = text[start:end]
        self.assertIn("timeout-minutes: 30", job)
        self.assertIn("distribution: 'temurin'", job)
        self.assertIn("./gradlew --no-daemon assembleRelease", job)
        self.assertIn("gradle/actions/setup-gradle@", job)
        self.assertNotIn("cargo-ndk", job)
        self.assertNotIn("Install Rust toolchain", job)
        self.assertIn("apksigner", job)
        self.assertIn("--min-sdk-version 21", job)
        self.assertIn("Verified using v1 scheme", job)
        self.assertIn("Verified using v2 scheme", job)
        self.assertIn("Verified using v3 scheme", job)
        self.assertIn("name: android-anything-launcher-apk", job)
        self.assertIn("path: ./output/Android-Anything-launcher.apk", job)
        self.assertNotIn("@v4\n", job)
        # Existing launcher-only trigger parsing remains intact.
        self.assertIn('"launcher", "android-anything-launcher", "android_anything_launcher", "artcraft-launcher", "artcraft_launcher"', text)

    def test_fdroid_repo_workflow_contract(self):
        text = REPO_WORKFLOW.read_text(encoding="utf-8")
        for secret in ("FDROID_KEYSTORE_BASE64", "FDROID_KEYSTORE_PASSWORD", "FDROID_KEY_ALIAS", "FDROID_KEY_PASSWORD"):
            self.assertIn(secret, text)
        self.assertIn("scripts/generate_fdroid_repo.py", text)
        self.assertIn("fdroid-repo", text)
        self.assertIn("[skip ci]", text)
        self.assertIn("types: [published]", text)
        self.assertIn("workflow_dispatch", text)
        self.assertIn("ARTCRAFT_FDROID_REPO_URL", text)
        self.assertIn("contents: write", text)
        self.assertIn("permissions:", text)
        self.assertFalse(re.search(r"uses:\s*actions/[\w-]+@v", text))


    def test_build_launcher_script_is_gradle_only(self):
        text = (ROOT / "build-launcher.sh").read_text(encoding="utf-8")
        self.assertIn("./gradlew --no-daemon assembleRelease", text)
        self.assertIn("app/build/outputs/apk/release", text)
        self.assertIn("output/Android-Anything-launcher.apk", text)
        self.assertNotIn("Cargo.toml", text)
        self.assertNotIn("cargo", text.lower())

    def test_launcher_refreshes_placeholder_repository_fingerprint(self):
        database = (
            LAUNCHER / "app/src/main/kotlin/com/anything/launcher/database/Database.kt"
        ).read_text(encoding="utf-8")
        self.assertIn("syncDefaultRepository()", database)
        self.assertIn("BuildConfig.FDROID_REPO_ADDRESS", database)
        self.assertIn("BuildConfig.FDROID_REPO_FINGERPRINT", database)
        self.assertIn("defaultFingerprint.all { it == '0' }", database)
        self.assertIn('lastModified = ""', database)
        self.assertIn('entityTag = ""', database)

    def test_official_and_community_use_distinct_cursor_loaders(self):
        # Both tabs are Available requests; sharing loader id 1 let whichever fragment attached
        # last steal the cursor and left the Official tab stuck on its loading spinner.
        owner = (
            LAUNCHER / "app/src/main/kotlin/com/anything/launcher/database/CursorOwner.kt"
        ).read_text(encoding="utf-8")
        self.assertIn("data class Available(", owner)
        self.assertIn("val requestId: Int = 1", owner)
        self.assertIn(") : Request(requestId)", owner)
        vm = (
            LAUNCHER / "app/src/main/kotlin/com/anything/launcher/ui/appList/AppListViewModel.kt"
        ).read_text(encoding="utf-8")
        self.assertIn("private const val REQUEST_APPS = 1", vm)
        self.assertIn("requestId = REQUEST_APPS", vm)
        self.assertIn("AppListFragment.Source.APPS -> Available(", vm)
        self.assertIn("requestId = REQUEST_APPS", vm)
        self.assertIn("data class Available(", owner)
        self.assertIn("val requestId: Int = 1", owner)

    def test_android_anything_green_visual_identity(self):
        colors = (LAUNCHER / "app/src/main/res/values/colors.xml").read_text()
        self.assertIn("#F2F1EE", colors)
        self.assertIn("#0B0B0C", colors)
        self.assertIn('<color name="md_theme_l_primary">#34A853</color>', colors)
        self.assertIn('<color name="md_theme_d_primary">#34A853</color>', colors)
        self.assertIn('<color name="md_theme_l_tertiary">#2A8642</color>', colors)
        self.assertIn('<color name="md_theme_d_tertiary">#75C48A</color>', colors)
        self.assertNotIn("#2F5FD0", colors)
        self.assertNotIn("#7FA2FF", colors)
        self.assertNotIn("#FF5A1F", colors)
        self.assertNotIn("#FF8A45", colors)
        self.assertNotIn("#B84109", colors)
        accents = (LAUNCHER / "app/src/main/res/values/accent_themes.xml").read_text()
        self.assertIn("ThemeOverlay.Accent.Blue.Light", accents)
        self.assertIn("ThemeOverlay.Accent.Blue.Dark", accents)
        self.assertIn("#2F5FD0", accents)
        styles = (LAUNCHER / "app/src/main/res/values/styles.xml").read_text()
        self.assertIn("@font/archivo_variable", styles)
        layout = (LAUNCHER / "app/src/main/res/layout/product_item.xml").read_text()
        self.assertIn("@font/geist_mono_variable", layout)
        self.assertNotIn("ToolbarSubtitle", styles)
        self.assertTrue((LAUNCHER / "app/src/main/res/font/archivo_variable.ttf").is_file())
        self.assertTrue((LAUNCHER / "app/src/main/res/font/geist_mono_variable.ttf").is_file())
        tabs = (LAUNCHER / "app/src/main/kotlin/com/anything/launcher/ui/tabsFragment/TabsFragment.kt").read_text()
        self.assertNotIn("someonebuild.it", tabs)
        fragment_layout = (LAUNCHER / "app/src/main/res/layout/fragment.xml").read_text()
        self.assertNotIn("subtitleText", fragment_layout)
        tabs_layout = (LAUNCHER / "app/src/main/res/layout/tabs_toolbar.xml").read_text()
        self.assertIn('android:id="@+id/filter_scroll"', tabs_layout)
        self.assertIn('style="@style/PrimaryActionButton"', tabs_layout)
        install_layout = (LAUNCHER / "app/src/main/res/layout/install_button.xml").read_text()
        self.assertIn('style="@style/PrimaryActionButton"', install_layout)

    def test_app_detail_header_divider_matches_plain_view(self):
        # layout uses a plain hairline View; casting it to MaterialDivider crashed every app page.
        adapter = (
            LAUNCHER / "app/src/main/kotlin/com/anything/launcher/ui/appDetail/AppDetailAdapter.kt"
        ).read_text(encoding="utf-8")
        self.assertIn("itemView.findViewById<View>(R.id.downloads_block_divider)!!", adapter)
        self.assertNotIn("findViewById<MaterialDivider>(R.id.downloads_block_divider)", adapter)

    def test_bundled_app_icons_cover_release_catalog(self):
        resources = (
            LAUNCHER / "app/src/main/kotlin/com/anything/launcher/ui/appList/AppIconResources.kt"
        ).read_text(encoding="utf-8")
        entries = re.findall(r'"([^"]+)" -> R\.drawable\.([a-z0-9_]+)', resources)
        self.assertEqual(len(entries), 44)
        drawables = LAUNCHER / "app/src/main/res/drawable-nodpi"
        for package_name, drawable in entries:
            self.assertTrue(package_name)
            self.assertTrue((drawables / f"{drawable}.png").is_file(), drawable)
        list_adapter = (
            LAUNCHER / "app/src/main/kotlin/com/anything/launcher/ui/appList/AppListAdapter.kt"
        ).read_text(encoding="utf-8")
        detail_adapter = (
            LAUNCHER / "app/src/main/kotlin/com/anything/launcher/ui/appDetail/AppDetailAdapter.kt"
        ).read_text(encoding="utf-8")
        self.assertIn("AppIconResources.iconFor(productItem.packageName)", list_adapter)
        self.assertIn("AppIconResources.iconFor(item.product.packageName)", detail_adapter)
        self.assertIn('android:layout_width="56dp"', (LAUNCHER / "app/src/main/res/layout/product_item.xml").read_text())
        self.assertIn('android:layout_width="132dp"', (LAUNCHER / "app/src/main/res/layout/metadata_item.xml").read_text())
        self.assertIn("productItem.canUpdate) {\n                    productItem.version", list_adapter)

    def test_launcher_selects_release_by_detected_architecture(self):
        connection = (
            LAUNCHER / "app/src/main/kotlin/com/anything/launcher/utility/extension/Connection.kt"
        ).read_text(encoding="utf-8")
        self.assertIn("fun Product.selectReleaseForDevice()", connection)
        self.assertIn("fun Product.selectUpdateReleaseForDevice(installedSignature: String?)", connection)
        self.assertIn("val deviceAbis = Android.platforms", connection)
        self.assertIn("it.platforms.any { abi -> abi in deviceAbis }", connection)
        self.assertIn("compatible.firstOrNull { primary != null && primary in it.platforms }", connection)
        self.assertIn("product.selectUpdateReleaseForDevice(installedItem?.signature) ?: return", connection)
        detail_fragment = (
            LAUNCHER / "app/src/main/kotlin/com/anything/launcher/ui/appDetail/AppDetailFragment.kt"
        ).read_text(encoding="utf-8")
        self.assertIn("val selectedRelease = product?.selectReleaseForDevice()", detail_fragment)
        self.assertIn("products.firstOrNull()?.first?.selectReleaseForDevice()", detail_fragment)

    def test_workflows_split_abi_apks_for_releases(self):
        build = BUILD_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("Target ABIs (packaged as separate APKs, never universal)", build)
        self.assertIn("default: 'both'", build)
        self.assertIn("expected_apks", build)
        self.assertIn("expected_apks={expected_apks}", build)
        self.assertIn('for abi in ${EXPECTED_ABIS//,/ }; do', build)
        self.assertIn('selected_app == "rscode" and abi == "x86_64"', build)
        publish = (ROOT / ".github/workflows/publish-release.yml").read_text(encoding="utf-8")
        self.assertIn("expected_artifacts", publish)
        self.assertIn("default: '82'", publish)
        self.assertIn("default: '42'", publish)
        self.assertIn("expected_artifacts = int(os.environ.get", publish)
        self.assertIn("launcher_override", publish)
        self.assertIn('"artcraft-launcher.apk"', publish)

    def test_absolute_github_release_download_urls_are_supported(self):
        release = (LAUNCHER / "app/src/main/kotlin/com/anything/launcher/model/Release.kt").read_text()
        self.assertIn('release.startsWith("https://")', release)
        self.assertIn('release.startsWith("http://")', release)
        self.assertIn("return release", release)


if __name__ == "__main__":
    unittest.main()

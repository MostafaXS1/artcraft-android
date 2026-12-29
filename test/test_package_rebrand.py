#!/usr/bin/env python3
"""Regression tests for the com.anything package rebrand, migration, and keyboard redraw toggle."""

import json
from pathlib import Path
import re
import shutil
import struct
import tempfile
import tomllib
import unittest

ROOT = Path(__file__).resolve().parent.parent


class TestAnythingPackageScheme(unittest.TestCase):
    def test_adapters_use_com_anything_package_ids(self):
        checked = 0
        for cargo in sorted((ROOT / "adapters").glob("*/Cargo.toml")):
            data = tomllib.loads(cargo.read_text())
            package_id = (
                data.get("package", {}).get("metadata", {}).get("android", {}).get("package", "")
            )
            if not package_id:
                continue
            checked += 1
            self.assertTrue(
                package_id.startswith("com.anything."),
                f"{cargo.relative_to(ROOT)} has unexpected package id {package_id}",
            )
            expected_dir = ROOT / "adapters" / cargo.parent.name / "java" / Path(*package_id.split("."))
            self.assertTrue(expected_dir.is_dir(), f"missing Java package tree {expected_dir}")
        self.assertGreaterEqual(checked, 20)

    def test_adapter_java_packages_match_com_anything(self):
        checked = 0
        for java in sorted((ROOT / "adapters").glob("*/java/com/anything/**/*.java")):
            text = java.read_text(encoding="utf-8")
            match = re.search(r"(?m)^package\s+([\w.]+);", text)
            self.assertIsNotNone(match, str(java))
            self.assertTrue(match.group(1).startswith("com.anything."), f"{java}: {match.group(1)}")
            checked += 1
        self.assertGreaterEqual(checked, 25)
        self.assertFalse((ROOT / "adapters/tracedraw/java/dev/tracedraw").exists())

    def test_launcher_package_and_package_migration(self):
        gradle = (ROOT / "launcher/app/build.gradle.kts").read_text()
        self.assertIn('namespace = "com.anything.launcher"', gradle)
        self.assertIn('applicationId = "com.anything.launcher"', gradle)
        manifest = (ROOT / "launcher/app/src/main/AndroidManifest.xml").read_text()
        self.assertIn("com.anything.launcher.intent.action.COPY_ERROR", manifest)
        self.assertIn(".migration.LegacyConflictActivity", manifest)
        migration = (
            ROOT
            / "launcher/app/src/main/kotlin/com/anything/launcher/migration/LegacyPackageNames.kt"
        ).read_text()
        for snippet in (
            'LEGACY_PREFIX = "com.artcraft."',
            'CURRENT_PREFIX = "com.anything."',
            'LEGACY_TRACEDRAW = "dev.tracedraw.app"',
            'CURRENT_TRACEDRAW = "com.anything.tracedraw"',
            "fun migrate(packageName: String)",
            "migrateLegacyDatabase",
            "migrateLegacyRoomDatabase",
            "LegacyLauncherDataMigration",
        ):
            self.assertIn(snippet, migration)
        artcraft = (
            ROOT / "launcher/app/src/main/kotlin/com/anything/launcher/Artcraft.kt"
        ).read_text()
        self.assertIn("LegacyLauncherDataMigration.migrate(this)", artcraft)
        prefs = (
            ROOT
            / "launcher/app/src/main/kotlin/com/anything/launcher/content/ProductPreferences.kt"
        ).read_text()
        self.assertIn("LegacyPackageNames.migrate", prefs)
        settings_repo = (
            ROOT
            / "launcher/app/src/main/kotlin/com/anything/launcher/datastore/PreferenceSettingsRepository.kt"
        ).read_text()
        self.assertIn("LegacyPackageNames.migrateAll", settings_repo)

    def test_launcher_updates_legacy_installed_apps_to_new_package(self):
        base = ROOT / "launcher/app/src/main/kotlin/com/anything/launcher"
        aliases = (base / "migration/LegacyInstalledPackages.kt").read_text()
        for snippet in (
            "LEGACY_ALIAS_VERSION_CODE = -1L",
            "fun withLegacyAliases(",
            "fun isLegacyAlias(",
            "fun refreshAfterPackageChange(",
            "LegacyPackageNames.migrate(",
            "packageName = currentPackage",
            "versionCode = LEGACY_ALIAS_VERSION_CODE",
        ):
            self.assertIn(snippet, aliases)
        self.assertIn(
            "LegacyInstalledPackages.withLegacyAliases",
            (base / "Artcraft.kt").read_text(),
        )
        self.assertIn(
            "LegacyInstalledPackages.refreshAfterPackageChange",
            (base / "receivers/InstalledAppReceiver.kt").read_text(),
        )
        detail = (base / "ui/appDetail/AppDetailFragment.kt").read_text()
        self.assertIn("LegacyInstalledPackages.isLegacyAlias", detail)
        self.assertIn("!installed.isLegacyAlias", detail)
        self.assertIn("!installed.isSystem && !installed.isLegacyAlias", detail)

    def test_generator_defaults_to_com_anything(self):
        gen = (ROOT / "lib/launcher_generator.py").read_text()
        self.assertIn('f"com.anything.{app}"', gen)
        self.assertNotIn('f"com.artcraft.{app}"', gen)
        workflow = (ROOT / ".github/workflows/build.yml").read_text()
        self.assertIn("package: name='com.anything.launcher'", workflow)
        self.assertNotIn("package: name='com.artcraft.launcher'", workflow)
        catalog = json.loads((ROOT / "fdroid/catalog.json").read_text())
        packages = {a.get("id"): a for a in catalog["official_apps"] + catalog["community_apps"]}
        self.assertEqual(packages["coiman-tablet"]["package"], "com.anything.coimantablet")
        self.assertEqual(packages["coiman-mobile"]["package"], "com.anything.coimanmobile")
        self.assertEqual(packages["rscode"]["package"], "com.anything.rscode")
        self.assertEqual(packages["tracedraw"]["package"], "com.anything.tracedraw")
        self.assertEqual(packages["pdfcraftx"]["package"], "io.github.mohamedref.pdfcraft")
        self.assertEqual(packages["pdfcraftx"]["release"]["repo"], "MohamedRef/pdfcraft-android")
        self.assertEqual(packages["rustgis"]["package"], "com.anything.rustgis")
        self.assertEqual(packages["rustgis"]["bundle"], "com.anything.rustgis")
        self.assertEqual(packages["diacraft"]["bundle"], "com.anything.diacraft")
        self.assertEqual(packages["diacraft"]["repo"], "intergrado/diacraft")
        # RustGIS stays a repository-built app; it must not fall back to upstream releases.
        self.assertNotIn("release", packages["rustgis"])

    def test_launcher_accent_colors_cover_the_catalog(self):
        """Every catalog app, including the launcher and RustGIS, has its exact catalog accent."""
        catalog = json.loads((ROOT / "fdroid/catalog.json").read_text())
        accents = (
            ROOT
            / "launcher/app/src/main/kotlin/com/anything/launcher/ui/appList/AppAccentColors.kt"
        ).read_text()
        color_map = dict(re.findall(
            r'"(com\.[^"]+|app\.[^"]+|io\.[^"]+)"\s+to\s+0x([0-9A-Fa-f]{8})\.toInt\(\)',
            accents,
        ))
        apps = catalog["official_apps"] + catalog["community_apps"]
        for app in apps:
            package = app.get("package") or f"com.anything.{app['id']}"
            expected = "FF%02X%02X%02X" % tuple(app["color"])
            self.assertEqual(color_map.get(package), expected, app["id"])
        self.assertIn("com.anything.launcher", color_map)
        self.assertIn("com.anything.rustgis", color_map)
        self.assertEqual(color_map["com.anything.rscode"], "FFF57C00")
        self.assertEqual(color_map["com.anything.rustgis"], "FFF57C00")
        self.assertEqual(color_map["io.github.mohamedref.pdfcraft"], "FFF0BD4A")
        self.assertEqual(color_map["com.anything.diacraft"], "FF017D8E")
        icons = (
            ROOT
            / "launcher/app/src/main/kotlin/com/anything/launcher/ui/appList/AppIconResources.kt"
        ).read_text()
        self.assertIn('"com.anything.launcher" ->', icons)
        self.assertIn('"com.anything.rustgis" ->', icons)
        self.assertIn('"com.anything.diacraft" ->', icons)

    def test_android_anything_brand_logo_and_launcher_icons(self):
        """The final Android-Anything mark (upright A with collinear trapezium, IMG_0237 dome with white eyes, banner palette) is wired as the launcher icon/header."""
        mark = (ROOT / "docs/brand/android-anything-mark.svg").read_text()
        self.assertIn('fill="#34A853"', mark)
        self.assertIn('fill="#FFFFFF"', mark)
        self.assertIn('fill-rule="evenodd"', mark)
        # Circular-arc head bottom at y=340 and upright A body top at y=368 (clean horizontal gap like IMG_0237).
        self.assertIn("256.00,340.00 A 254.17,254.17", mark)
        self.assertIn("272.00,368.00", mark)
        self.assertTrue((ROOT / "docs/brand/android-anything-logo-dark.svg").is_file())
        logo_dark = (ROOT / "docs/brand/android-anything-logo-dark.svg").read_text()
        self.assertIn("256.00,340.00 A 254.17,254.17", logo_dark)
        self.assertIn('fill="#FFFFFF"', logo_dark)
        self.assertIn('fill="#202124"', logo_dark)

        vector = (
            ROOT / "launcher/app/src/main/res/drawable/ic_brand_mark.xml"
        ).read_text()
        self.assertIn("#FF34A853", vector)
        self.assertIn("#FFFFFFFF", vector)
        self.assertIn('android:viewportWidth="1000"', vector)
        self.assertIn('android:fillType="evenOdd"', vector)
        self.assertIn("256.00,340.00 A 254.17,254.17", vector)
        self.assertIn("272.00,368.00", vector)
        background = (
            ROOT / "launcher/app/src/main/res/values/ic_launcher_background.xml"
        ).read_text()
        self.assertIn("#202124", background)
        adaptive = (
            ROOT / "launcher/app/src/main/res/mipmap-anydpi-v26/ic_launcher.xml"
        ).read_text()
        self.assertNotIn("ArtCraft", adaptive)
        self.assertIn("@mipmap/ic_launcher_foreground", adaptive)
        self.assertIn("<monochrome", adaptive)

        studio = (
            ROOT
            / "launcher/app/src/main/kotlin/com/anything/launcher/ui/studio/StudioThemeUtils.kt"
        ).read_text()
        self.assertIn("setImageResource(R.drawable.ic_brand_mark)", studio)
        self.assertIn("LinearLayout.HORIZONTAL", studio)
        tabs = (
            ROOT
            / "launcher/app/src/main/kotlin/com/anything/launcher/ui/tabsFragment/TabsFragment.kt"
        ).read_text()
        self.assertNotIn("no ArtCraft logo mark", tabs)

        def png_size(path):
            data = path.read_bytes()[:24]
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n", path)
            return struct.unpack(">II", data[16:24])

        res = ROOT / "launcher/app/src/main/res"
        self.assertEqual(png_size(res / "mipmap-mdpi/ic_launcher.png"), (48, 48))
        self.assertEqual(png_size(res / "mipmap-hdpi/ic_launcher.png"), (72, 72))
        self.assertEqual(png_size(res / "mipmap-xhdpi/ic_launcher.png"), (96, 96))
        self.assertEqual(png_size(res / "mipmap-xxhdpi/ic_launcher.png"), (144, 144))
        self.assertEqual(png_size(res / "mipmap-xxxhdpi/ic_launcher.png"), (192, 192))
        self.assertEqual(png_size(res / "mipmap-xxxhdpi/ic_launcher_foreground.png"), (432, 432))
        self.assertEqual(png_size(res / "drawable-nodpi/app_icon_com_artcraft_launcher.png"), (192, 192))
        self.assertEqual(png_size(ROOT / "launcher/app/src/main/ic_launcher-playstore.png"), (512, 512))
        self.assertEqual(png_size(ROOT / "fdroid/icons/launcher.png"), (512, 512))
        catalog = json.loads((ROOT / "fdroid/catalog.json").read_text())
        self.assertNotIn("launcher", catalog)

    def test_launcher_accent_defaults_to_logo_green_and_is_configurable(self):
        """Launcher accent defaults to #34A853 and can be changed from Settings."""
        base = ROOT / "launcher/app/src/main/kotlin/com/anything/launcher"
        accent_model = (base / "datastore/model/AccentColor.kt").read_text()
        self.assertIn('GREEN("#34A853", "#34A853")', accent_model)
        for entry in ("BLUE", "VIOLET", "TEAL", "AMBER", "ROSE", "CRIMSON"):
            self.assertIn(f"{entry}(", accent_model)
        self.assertIn(
            "val accentColor: AccentColor = AccentColor.GREEN",
            (base / "datastore/Settings.kt").read_text(),
        )
        repo = (base / "datastore/PreferenceSettingsRepository.kt").read_text()
        self.assertIn('stringPreferencesKey("key_accent_color")', repo)
        self.assertIn("override suspend fun setAccentColor", repo)
        self.assertIn("accentColor = accentColor", repo)
        self.assertIn("fun setAccentColor", (base / "compose/settings/SettingsViewModel.kt").read_text())
        screen = (base / "compose/settings/SettingsScreen.kt").read_text()
        self.assertIn("AccentColorSettingItem(", screen)
        self.assertIn("viewModel::setAccentColor", screen)
        self.assertTrue(
            (base / "compose/settings/components/AccentColorSettingItem.kt").is_file()
        )

        theme = (base / "compose/theme/Theme.kt").read_text()
        self.assertIn("accentColor: AccentColor = AccentColor.GREEN", theme)
        self.assertIn("buildLightScheme", theme)
        self.assertIn("buildDarkScheme", theme)
        colors_kt = (base / "compose/theme/Color.kt").read_text()
        self.assertIn("val AccentGreen = Color(0xFF34A853)", colors_kt)

        main = (base / "MainActivity.kt").read_text()
        self.assertIn("Triple(theme, dynamicTheme, accentColor)", main)
        self.assertIn("configuration.isDarkTheme(theme)", main)
        self.assertIn("themeOverlayRes(darkTheme)", main)
        self.assertIn("applyStyle(overlayRes, true)", main)
        for fragment in ("ui/settings/SettingsFragment.kt", "compose/credits/CreditsFragment.kt"):
            text = (base / fragment).read_text()
            self.assertIn(
                "ArtcraftTheme(darkTheme = isDarkTheme, accentColor = settings.accentColor)",
                text,
                fragment,
            )

        colors = (ROOT / "launcher/app/src/main/res/values/colors.xml").read_text()
        self.assertIn('<color name="md_theme_l_primary">#34A853</color>', colors)
        self.assertIn('<color name="md_theme_d_primary">#34A853</color>', colors)
        self.assertIn('<color name="md_theme_l_primaryContainer">#D2ECD9</color>', colors)
        self.assertIn('<color name="studio_grid_light">#1634A853</color>', colors)
        overlays = (ROOT / "launcher/app/src/main/res/values/accent_themes.xml").read_text()
        for title in ("Blue", "Violet", "Teal", "Amber", "Rose", "Crimson"):
            self.assertIn(f"ThemeOverlay.Accent.{title}.Light", overlays)
            self.assertIn(f"ThemeOverlay.Accent.{title}.Dark", overlays)
        grid = (
            base / "ui/studio/BlueprintGridDrawable.kt"
        ).read_text()
        self.assertIn("StudioThemeUtils.accentColor(context)", grid)

    def test_activity_templates_migrate_old_package_and_have_keyboard_toggle(self):
        for rel in ("templates/android/SafActivity.java", "templates/android/__CLASS__.java"):
            text = (ROOT / rel).read_text()
            # Migration/dialog now lives in the transparent launcher trampoline, not in the
            # NativeActivity onCreate (which would run after the native app starts).
            self.assertNotIn("LegacyPackageMigration.migrate(this)", text, rel)
            self.assertNotIn("LegacyPackageMigration.showConflictDialogIfNeeded(this)", text, rel)
            self.assertIn("KeyboardRedraw.install(this)", text, rel)
            self.assertIn("KeyboardRedraw.updateIme(", text, rel)
            self.assertIn("public int getSafeInsetBottom()", text, rel)
            self.assertIn("KeyboardRedraw.effectiveSafeBottom", text, rel)
            self.assertIn("isKeyboardRedrawEnabled()", text, rel)
            self.assertIn("setKeyboardRedrawEnabled(", text, rel)
            self.assertIn("getImeInsetBottom()", text, rel)
        helper = (ROOT / "templates/android/KeyboardRedraw.java").read_text()
        self.assertIn('getBoolean(PREF_KEY, true)', helper)
        self.assertIn("ArtCraftIme.wake()", helper)
        self.assertIn("WindowInsets.Type.ime()", helper)
        migration = (ROOT / "templates/android/LegacyPackageMigration.java").read_text()
        self.assertIn('return "com.artcraft." + current.substring', migration)
        self.assertIn('return "dev.tracedraw.app"', migration)
        for snippet in (
            "isLegacyInstalled(",
            "openUninstaller(",
            "renameTo(newMedia)",
            "copyExternalTree(",
            "ForkJoinPool",
            "ACTION_UNINSTALL_PACKAGE",
            "ACTION_DELETE",
            "DELETE_PACKAGES",
        ):
            self.assertIn(snippet, migration)
        proxy = (ROOT / "templates/android/LegacyConflictActivity.java").read_text()
        for snippet in (
            "Migrate data and uninstall",
            "Uninstall old app",
            "Ignore",
            "LegacyPackageMigration.migrate(",
            "Process.killProcess",
            "AlarmManager",
            "META_TARGET",
            "File access needed",
            "ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION",
        ):
            self.assertIn(snippet, proxy)
        project = (ROOT / "lib/android_project.py").read_text()
        self.assertIn("def legacy_package_name(", project)
        self.assertIn("REQUEST_DELETE_PACKAGES", project)
        self.assertIn('queries.append({"package": legacy})', project)
        self.assertIn("LegacyConflictActivity", project)
        self.assertIn("TARGET_ACTIVITY", project)
        launcher_migration = (ROOT / "launcher/app/src/main/kotlin/com/anything/launcher/migration/LegacyPackageConflict.kt")
        self.assertTrue(launcher_migration.is_file())
        launcher_migration_text = launcher_migration.read_text()
        for snippet in (
            "LegacyConflictActivity",
            "Migrate data and uninstall",
            "Uninstall old app",
            "Ignore",
            "restartFresh",
            "Process.killProcess",
        ):
            self.assertIn(snippet, launcher_migration_text)
        main_activity = (ROOT / "launcher/app/src/main/kotlin/com/anything/launcher/MainActivity.kt").read_text()
        self.assertNotIn("LegacyPackageConflict.showIfNeeded(this)", main_activity)
        launcher_manifest = (ROOT / "launcher/app/src/main/AndroidManifest.xml").read_text()
        self.assertIn("migration.LegacyConflictActivity", launcher_manifest)

    def test_fieldcraft_prepare_injects_android_egui_winit_bridge(self):
        prepare = (ROOT / "adapters/fieldcraft/prepare.sh").read_text()
        for snippet in (
            "crates/egui-winit/src/android_activity.rs",
            "crates/egui-winit/src/ime.rs",
            r'jni = { version = \"0.22\", default-features = false }',
            r'ndk-context = { version = \"0.1\", default-features = false }',
            "patch_egui_winit_safe_area.py",
            "$SRC_ABS/vendor/egui/crates/egui-winit",
            "with_owned_by",
        ):
            self.assertIn(snippet, prepare)

    def test_shared_keyboard_toggle_ui_and_wiring(self):
        module = (ROOT / "templates/android/android_fullscreen.rs").read_text()
        self.assertIn("Redraw screen when virtual keyboard is open", module)
        self.assertIn("KEYBOARD_REDRAW: AtomicBool = AtomicBool::new(true)", module)
        self.assertIn("set_keyboard_redraw_handler", module)
        script = (ROOT / "lib/fullscreen_toggle.sh").read_text()
        self.assertIn('elif app in ("coiman-tablet", "coiman-mobile"):', script)
        self.assertIn('jni_str!("isKeyboardRedrawEnabled")', script)
        self.assertIn('jni_str!("setKeyboardRedrawEnabled")', script)
        self.assertIn("set_keyboard_redraw_handler", script)
        rscode = (ROOT / "adapters/rscode/prepare.sh").read_text()
        self.assertIn('settings["window.androidKeyboardRedraw"]', rscode)
        self.assertIn('"default": True', rscode)
        self.assertIn("sync_android_keyboard_redraw", rscode)
        self.assertIn("rscode_set_keyboard_redraw", rscode)
        coiman_mobile = (ROOT / "adapters/coiman-mobile/prepare.sh").read_text()
        self.assertIn("init_android_keyboard_redraw", coiman_mobile)
        self.assertIn("set_keyboard_redraw_handler", coiman_mobile)
        build_common = (ROOT / "lib/build-common.sh").read_text()
        self.assertIn("lib/android_compat.py", build_common)

    def test_android_compat_is_idempotent_and_injects_hooks(self):
        import sys

        sys.path.insert(0, str(ROOT / "lib"))
        import android_compat

        src = ROOT / "adapters/anicraft/java"
        with tempfile.TemporaryDirectory() as td:
            android_dir = Path(td)
            shutil.copytree(src, android_dir / "java")
            first = android_compat.patch_android_dir(android_dir, "anicraft")
            self.assertEqual(len(first), 1)
            activity = next((android_dir / "java/com/anything/anicraft").glob("*Activity.java"))
            text = activity.read_text()
            self.assertNotIn("LegacyPackageMigration.migrate(this)", text)
            for snippet in (
                "KeyboardRedraw.install(this)",
                "KeyboardRedraw.updateIme(",
                "public boolean isKeyboardRedrawEnabled()",
                "public void setKeyboardRedrawEnabled(",
                "public int getImeInsetBottom()",
                "public int imeInsetBottom()",
            ):
                self.assertIn(snippet, text)
                self.assertEqual(text.count(snippet), 1, snippet)
            self.assertEqual(text.count("{"), text.count("}"))
            # Safe-bottom rewrite (the fullscreen wire adds this method before compat runs in builds).
            fake = android_dir / "java/com/anything/fake/FakeActivity.java"
            fake.parent.mkdir(parents=True, exist_ok=True)
            fake.write_text(
                "package com.anything.fake;\n"
                "import android.app.Activity;\n"
                "public final class FakeActivity extends Activity {\n"
                "    private int safeInsetBottom = 0;\n"
                "    protected void onCreate(android.os.Bundle b) {\n"
                "        super.onCreate(b);\n"
                "    }\n"
                "    public int getSafeInsetBottom() {\n"
                "        return safeInsetBottom;\n"
                "    }\n"
                "}\n"
            )
            android_compat.patch_android_dir(android_dir, "anicraft")
            fake_text = fake.read_text()
            self.assertIn("KeyboardRedraw.effectiveSafeBottom(this, safeInsetBottom)", fake_text)
            self.assertNotIn("LegacyPackageMigration.migrate(this)", fake_text)
            self.assertIn("KeyboardRedraw.install(this)", fake_text)
            fake.unlink()
            # The helper classes are installed too.
            self.assertTrue((android_dir / "java/com/anything/migration/LegacyPackageMigration.java").is_file())
            self.assertTrue((android_dir / "java/com/anything/migration/LegacyConflictActivity.java").is_file())
            self.assertTrue((android_dir / "java/com/anything/android/KeyboardRedraw.java").is_file())
            second = android_compat.patch_android_dir(android_dir, "anicraft")
            self.assertEqual(second, [])
            self.assertEqual(activity.read_text(), text)

    def test_rscode_keyboard_redraw_setting_flows_to_gpui(self):
        platform = (ROOT / "adapters/rscode/vendor/gpui_android/src/platform.rs").read_text()
        self.assertIn("KEYBOARD_REDRAW: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(true)", platform)
        self.assertIn("pub(crate) fn keyboard_redraw_enabled()", platform)
        self.assertIn("set_keyboard_redraw_enabled", platform)
        bridge = (ROOT / "adapters/rscode/vendor/gpui_android/src/rscode_bridge.rs").read_text()
        self.assertIn("pub fn rscode_set_keyboard_redraw(enabled: bool)", bridge)
        self.assertIn('"setKeyboardRedrawEnabled"', bridge)
        gpui_platform = (ROOT / "adapters/rscode/vendor/gpui_platform/src/gpui_platform.rs").read_text()
        self.assertIn("rscode_set_keyboard_redraw", gpui_platform)
        prepare = (ROOT / "adapters/rscode/prepare.sh").read_text()
        self.assertIn("ANDROID_LEGACY_ARTCRAFT_DIR", prepare)
        self.assertIn("com.artcraft.rscode", prepare)


if __name__ == "__main__":
    unittest.main()

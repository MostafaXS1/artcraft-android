#!/usr/bin/env python3
"""Unit tests for lib/android_project.py."""

import os
from pathlib import Path
import py_compile
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
PROJECT_SCRIPT = ROOT / "lib" / "android_project.py"
sys.path.insert(0, str(ROOT / "lib"))
import android_project


class TestAndroidProject(unittest.TestCase):
    def test_script_exists_and_executable(self):
        self.assertTrue(PROJECT_SCRIPT.is_file(), f"{PROJECT_SCRIPT} does not exist")
        self.assertTrue(os.access(PROJECT_SCRIPT, os.X_OK), f"{PROJECT_SCRIPT} is not executable")

    def test_py_compile_syntax(self):
        compiled = py_compile.compile(str(PROJECT_SCRIPT), doraise=True)
        self.assertIsNotNone(compiled)

    def test_version_code_standard_semver(self):
        # Formula: (2 << 24) | (major << 16) | (minor << 8) | patch
        # 0.2.1 -> (2 << 24) | (0 << 16) | (2 << 8) | 1 = 33554432 | 0 | 512 | 1 = 33554945
        code = android_project.version_code("0.2.1")
        self.assertEqual(code, (2 << 24) | (0 << 16) | (2 << 8) | 1)

        code_1 = android_project.version_code("1.0.0")
        self.assertEqual(code_1, (2 << 24) | (1 << 16) | (0 << 8) | 0)

        code_large = android_project.version_code("0.45.12")
        self.assertEqual(code_large, (2 << 24) | (0 << 16) | (45 << 8) | 12)

    def test_version_code_with_prerelease_and_build_metadata(self):
        # Splits on [.+-] and takes first 3 components
        code = android_project.version_code("0.45.0-rc.4")
        self.assertEqual(code, (2 << 24) | (0 << 16) | (45 << 8) | 0)

        code_meta = android_project.version_code("2.12.5+build.101")
        self.assertEqual(code_meta, (2 << 24) | (2 << 16) | (12 << 8) | 5)

    def test_version_code_with_builder_version(self):
        legacy = android_project.version_code("0.24.6")
        v082 = android_project.version_code("0.24.6", builder_version="0.8.2")
        v083 = android_project.version_code("0.24.6", builder_version="0.8.3")
        v082_next_app = android_project.version_code("0.24.7", builder_version="0.8.2")
        v0899 = android_project.version_code("2.1.0", builder_version="0.8.99")
        v090 = android_project.version_code("0.1.0", builder_version="0.9.0")
        v200 = android_project.version_code("9.99.99", builder_version="2.0.0")

        self.assertEqual(v082, 50_000_000 + 802 * 100_000 + 2_406)
        self.assertGreater(v082, legacy)
        self.assertGreater(v083, v082)
        self.assertGreater(v082_next_app, v082)
        self.assertGreater(v090, v0899)
        self.assertLessEqual(v200, android_project.MAX_ANDROID_VERSION_CODE)

    def test_read_builder_version(self):
        self.assertIsNotNone(android_project.read_builder_version(ROOT))

    def test_version_code_invalid_format(self):
        with self.assertRaises(SystemExit):
            android_project.version_code("invalid")
        with self.assertRaises(SystemExit):
            android_project.version_code("1.0")

    def test_manifest_xml_generation(self):
        meta = {
            "package": "com.anything.testapp",
            "uses_permission": [{"name": "android.permission.INTERNET"}],
            "application": {
                "label": "Test App",
                "theme": "@style/Theme.Artcraft",
                "activity": [
                    {
                        "name": "com.anything.testapp.MainActivity",
                        "exported": True,
                        "intent_filter": [
                            {
                                "actions": ["android.intent.action.MAIN"],
                                "categories": ["android.intent.category.LAUNCHER"],
                            }
                        ],
                    }
                ],
            },
        }
        xml = android_project.manifest_xml(meta)
        self.assertIn('<?xml version="1.0" encoding="utf-8"?>', xml)
        self.assertIn('<manifest xmlns:android="http://schemas.android.com/apk/res/android">', xml)
        self.assertIn('<uses-permission android:name="android.permission.INTERNET" />', xml)
        self.assertIn('android:label="Test App"', xml)
        self.assertIn('android:name="com.anything.testapp.MainActivity"', xml)
        self.assertIn('android:exported="true"', xml)
        self.assertIn('<action android:name="android.intent.action.MAIN" />', xml)
        self.assertIn('<category android:name="android.intent.category.LAUNCHER" />', xml)
        self.assertIn('android:name="android.permission.REQUEST_DELETE_PACKAGES"', xml)
        self.assertIn('<package android:name="com.artcraft.testapp" />', xml)
        # Launcher entry points move to the transparent conflict trampoline so the dialog
        # appears before the real NativeActivity loads.
        self.assertIn('android:name="com.anything.migration.LegacyConflictActivity"', xml)
        self.assertIn('android:name="com.anything.migration.TARGET_ACTIVITY"', xml)
        self.assertIn('android:value="com.anything.testapp.MainActivity"', xml)
        target_line = next(line for line in xml.splitlines() if 'android:name="com.anything.testapp.MainActivity"' in line)
        self.assertIn('android:exported="false"', target_line)
        self.assertEqual(android_project.legacy_package_name("com.anything.wordcraft"), "com.artcraft.wordcraft")
        self.assertEqual(android_project.legacy_package_name("com.anything.tracedraw"), "dev.tracedraw.app")
        self.assertIsNone(android_project.legacy_package_name("org.example.app"))

    def test_manifest_xml_services(self):
        meta = {
            "package": "com.anything.testapp",
            "application": {
                "label": "Test App",
                "service": [
                    {
                        "name": ".RuntimeService",
                        "exported": False,
                        "stop_with_task": True,
                        "foreground_service_type": "specialUse",
                        "property": [
                            {
                                "name": "android.app.PROPERTY_SPECIAL_USE_FGS_SUBTYPE",
                                "value": "Keeps local runtime alive.",
                            }
                        ],
                    },
                    {
                        "name": ".SimpleService",
                        "exported": False,
                    },
                ],
            },
        }
        xml = android_project.manifest_xml(meta)
        self.assertIn(
            '<service android:name=".RuntimeService" android:foregroundServiceType="specialUse" '
            'android:exported="false" android:stopWithTask="true">',
            xml,
        )
        self.assertIn(
            '<property android:name="android.app.PROPERTY_SPECIAL_USE_FGS_SUBTYPE" '
            'android:value="Keeps local runtime alive." />',
            xml,
        )
        self.assertIn('<service android:name=".SimpleService" android:exported="false" />', xml)

    def test_manifest_xml_escaping(self):
        meta = {
            "application": {
                "label": 'Test "App" & Co',
            }
        }
        xml = android_project.manifest_xml(meta)
        self.assertIn('android:label="Test &quot;App&quot; &amp; Co"', xml)

    def test_build_gradle_generation(self):
        gradle = android_project.build_gradle(
            namespace="com.anything.wordcraft",
            min_sdk=26,
            target_sdk=34,
            code=33554945,
            version="0.2.1",
            legacy_packaging=False,
        )
        self.assertIn("namespace 'com.anything.wordcraft'", gradle)
        self.assertIn("minSdk 26", gradle)
        self.assertIn("targetSdk 34", gradle)
        self.assertIn("versionCode 33554945", gradle)
        self.assertIn("versionName '0.2.1'", gradle)
        self.assertIn("com.android.application", gradle)
        self.assertNotIn("useLegacyPackaging = true", gradle)

        # Legacy packaging enabled
        gradle_legacy = android_project.build_gradle(
            namespace="com.anything.ffmpegapp",
            min_sdk=26,
            target_sdk=34,
            code=1,
            version="1.0.0",
            legacy_packaging=True,
        )
        self.assertIn("useLegacyPackaging = true", gradle_legacy)

    def test_abi_splits_build_separate_apks_without_universal(self):
        gradle = android_project.build_gradle(
            namespace="com.anything.wordcraft",
            min_sdk=26,
            target_sdk=34,
            code=33554945,
            version="0.2.1",
            legacy_packaging=False,
            abis=["arm64-v8a", "x86_64"],
        )
        self.assertIn("splits {", gradle)
        self.assertIn("abi {", gradle)
        self.assertIn("enable true", gradle)
        self.assertIn("include 'arm64-v8a', 'x86_64'", gradle)
        self.assertIn("universalApk false", gradle)
        self.assertEqual(android_project.target_abis("both"), ["arm64-v8a", "x86_64"])
        self.assertEqual(android_project.target_abis("arm64-v8a,x86_64", "rscode"), ["arm64-v8a"])
        self.assertEqual(android_project.target_abis("x86_64"), ["x86_64"])

    def test_settings_gradle_and_constants(self):
        settings = android_project.settings_gradle("wordcraft")
        self.assertIn("pluginManagement {", settings)
        self.assertIn("dependencyResolutionManagement {", settings)
        self.assertIn("Theme.Artcraft", android_project.THEMES_XML)
        self.assertIn("android.useAndroidX=true", android_project.GRADLE_PROPERTIES)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Unit tests for the Android-Anything F-Droid repository generator."""

import fnmatch
import importlib.util
import json
import re
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "generate_fdroid_repo.py"

spec = importlib.util.spec_from_file_location("generate_fdroid_repo", SCRIPT)
assert spec and spec.loader
gen = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = gen
spec.loader.exec_module(gen)


class TestFdroidRepoGenerator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = gen.load_catalog(gen.DEFAULT_CATALOG)
        cls.abouts = gen.load_about(gen.DEFAULT_ABOUT)

    def test_catalog_preserves_official_and_community_metadata(self):
        self.assertGreaterEqual(len(self.catalog["official_apps"]), 17)
        self.assertGreaterEqual(len(self.catalog["community_apps"]), 30)
        for section in ("official_apps", "community_apps"):
            for app in self.catalog[section]:
                self.assertTrue(app.get("builder"))
                self.assertTrue(app.get("license"))
                self.assertTrue(app.get("upstream", "").startswith("https://github.com/"))
                self.assertTrue((ROOT / "fdroid" / "icons" / app["image"]).is_file(), app["id"])
        self.assertNotIn("launcher", self.catalog)
        self.assertTrue((ROOT / "fdroid" / "icons" / "launcher.png").is_file())

    def test_catalog_asset_mapping_handles_hyphenated_ids_and_excludes_launcher(self):
        self.assertIsNone(gen.catalog_meta_for_asset(self.catalog, "Android-Anything-launcher.apk"))
        self.assertIsNone(gen.catalog_meta_for_asset(self.catalog, "Artcraft-launcher.apk"))
        self.assertTrue(gen.is_launcher_asset("Android-Anything-launcher.apk"))
        self.assertTrue(gen.is_launcher_asset("Artcraft-launcher.apk"))
        self.assertEqual(gen.catalog_meta_for_asset(self.catalog, "photocraft-0.24.1.apk")[0], "photocraft")
        self.assertEqual(gen.catalog_meta_for_asset(self.catalog, "coiman-tablet-0.11.0.apk")[0], "coiman-tablet")
        self.assertEqual(gen.catalog_meta_for_asset(self.catalog, "photocraft-0.24.1-arm64-v8a.apk")[0], "photocraft")
        self.assertEqual(gen.catalog_meta_for_asset(self.catalog, "photocraft-0.24.1-x86_64.apk")[0], "photocraft")
        self.assertIsNone(gen.catalog_meta_for_asset(self.catalog, "not-in-catalog-1.0.apk"))

    def test_parse_badging_extracts_release_metadata(self):
        badging = "\n".join([
            "package: name='com.anything.launcher' versionCode='2000000' versionName='0.15.0' compileSdkVersion='37'",
            "minSdkVersion:'24'",
            "targetSdkVersion:'35'",
            "uses-permission: name='android.permission.INTERNET'",
            "uses-permission: name='android.permission.READ_MEDIA_IMAGES' maxSdkVersion='32'",
            "native-code: 'arm64-v8a' 'x86_64'",
        ])
        parsed = gen.parse_badging(badging)
        self.assertEqual(parsed["package_name"], "com.anything.launcher")
        self.assertEqual(parsed["version_code"], 2000000)
        self.assertEqual(parsed["version_name"], "0.15.0")
        self.assertEqual(parsed["min_sdk"], 24)
        self.assertEqual(parsed["target_sdk"], 35)
        self.assertEqual(parsed["native_code"], ["arm64-v8a", "x86_64"])
        self.assertEqual(
            parsed["permissions"],
            [
                ["android.permission.INTERNET", None],
                ["android.permission.READ_MEDIA_IMAGES", 32],
            ],
        )

    def test_parse_apksigner_and_keytool_certificates(self):
        apksigner = "Signer #1 certificate SHA-256 digest: aa:bb:cc\n"
        self.assertEqual(gen.parse_apksigner_cert(apksigner), "aabbcc")
        formatted = "AA:" * 31 + "BB"
        self.assertEqual(gen.parse_keytool_fingerprint(f"SHA256: {formatted}"), "AA" * 31 + "BB")

    def test_build_index_points_apks_at_release_assets_and_carries_metadata(self):
        entry = {
            "id": "photocraft",
            "metadata": self.catalog["official_apps"][0],
            "apk": gen.ApkInfo(
                package_name="com.anything.photocraft",
                version_name="0.24.1",
                version_code=241,
                min_sdk=24,
                target_sdk=35,
                max_sdk=0,
                native_code=["arm64-v8a", "x86_64"],
                permissions=[["android.permission.INTERNET", None]],
                signer="ab" * 32,
            ),
            "asset": {
                "name": "photocraft-0.24.1.apk",
                "browser_download_url": "https://github.com/MostafaXS1/artcraft-android/releases/download/v0.8.1/photocraft-0.24.1.apk",
                "updated_at": "2026-12-24T00:00:00Z",
            },
            "sha256": "cd" * 32,
            "size": 12345678,
            "section": "official",
            "about": self.abouts.get("photocraft"),
            "icon_name": "icon.png",
        }
        release = {
            "tag_name": "v0.8.1",
            "published_at": "2026-12-24T00:00:00Z",
            "body": "Release notes",
            "assets": [entry["asset"]],
        }
        data = gen.build_index_data(
            tag="v0.8.1",
            repo_url="https://raw.githubusercontent.com/MostafaXS1/artcraft-android/fdroid-repo",
            github_repo="MostafaXS1/artcraft-android",
            release=release,
            entries=[entry],
            timestamp_ms=1700000000000,
        )
        self.assertEqual(data["repo"]["version"], 20002)
        self.assertEqual(data["repo"]["address"], "https://raw.githubusercontent.com/MostafaXS1/artcraft-android/fdroid-repo")
        app = data["apps"][0]
        self.assertEqual(app["packageName"], "com.anything.photocraft")
        self.assertEqual(app["authorName"], "Storytold")
        self.assertEqual(app["sourceCode"], "https://github.com/storytold/photocraft")
        self.assertEqual(app["license"], "Apache-2.0")
        self.assertEqual(app["suggestedVersionCode"], "241")
        self.assertEqual(app["releaseTag"], "v0.8.1")
        self.assertIn("Official", app["categories"])
        self.assertEqual(app["localized"]["en-US"]["icon"], "icon.png")
        self.assertTrue(app["localized"]["en-US"]["description"])
        pkg = data["packages"]["com.anything.photocraft"][0]
        self.assertEqual(
            pkg["apkName"],
            "https://github.com/MostafaXS1/artcraft-android/releases/download/v0.8.1/photocraft-0.24.1.apk",
        )
        self.assertEqual(pkg["hash"], "cd" * 32)
        self.assertEqual(pkg["hashType"], "sha256")
        self.assertEqual(pkg["signer"], "ab" * 32)
        self.assertEqual(pkg["nativecode"], ["arm64-v8a", "x86_64"])
        self.assertEqual(pkg["uses-permission"], [["android.permission.INTERNET", None]])

    def test_split_abi_assets_group_under_one_app_with_separate_releases(self):
        """arm64-v8a and x86_64 assets share one app record and carry distinct ABI releases."""
        metadata = self.catalog["official_apps"][0]
        entries = []
        for abi, suffix, digest in (("arm64-v8a", "arm64", "11" * 32), ("x86_64", "x86", "22" * 32)):
            entries.append({
                "id": "photocraft",
                "metadata": metadata,
                "apk": gen.ApkInfo(
                    package_name="com.anything.photocraft",
                    version_name="0.24.1",
                    version_code=241,
                    min_sdk=24,
                    target_sdk=35,
                    max_sdk=0,
                    native_code=[abi],
                    permissions=[],
                    signer="ab" * 32,
                ),
                "asset": {
                    "name": f"photocraft-0.24.1-{abi}.apk",
                    "browser_download_url": f"https://github.com/MostafaXS1/artcraft-android/releases/download/v0.8.1/photocraft-0.24.1-{abi}.apk",
                    "updated_at": "2026-12-24T00:00:00Z",
                },
                "sha256": digest,
                "size": 1000 + len(entries),
                "section": "official",
                "icon_name": "icon.png",
                "icon_rel_path": "icons/photocraft.png",
                "about": None,
            })
        release = {
            "tag_name": "v0.8.1",
            "published_at": "2026-12-24T00:00:00Z",
            "body": "Release notes",
            "assets": [entry["asset"] for entry in entries],
        }
        data = gen.build_index_data(
            tag="v0.8.1",
            repo_url="https://raw.githubusercontent.com/MostafaXS1/artcraft-android/fdroid-repo",
            github_repo="MostafaXS1/artcraft-android",
            release=release,
            entries=entries,
            timestamp_ms=1700000000000,
        )
        self.assertEqual(len(data["apps"]), 1)
        packages = data["packages"]["com.anything.photocraft"]
        self.assertEqual(len(packages), 2)
        self.assertEqual([pkg["nativecode"] for pkg in packages], [["arm64-v8a"], ["x86_64"]])
        self.assertEqual({pkg["versionCode"] for pkg in packages}, {241})
        self.assertEqual({pkg["apkName"] for pkg in packages}, {
            entry["asset"]["browser_download_url"] for entry in entries
        })
        self.assertEqual({pkg["hash"] for pkg in packages}, {"11" * 32, "22" * 32})

    def test_write_index_jar_and_landing_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            data = {
                "repo": {"name": "ArtCraft", "address": "https://example.test/repo", "version": 20002},
                "requests": {"install": [], "uninstall": []},
                "apps": [],
                "packages": {},
            }
            jar_path = gen.write_index_jar(
                data, out, keystore=None, storepass=None, keypass=None, alias=None, allow_unsigned=True
            )
            self.assertEqual(jar_path.name, "index-v1.jar")
            with zipfile.ZipFile(jar_path) as jar:
                self.assertIn("index-v1.json", jar.namelist())
                self.assertEqual(json.loads(jar.read("index-v1.json")), data)
            self.assertEqual(json.loads((out / "index-v1.json").read_text()), data)

            entry = {
                "id": "photocraft",
                "metadata": self.catalog["official_apps"][0],
                "apk": gen.ApkInfo("com.anything.photocraft", "0.24.1", 241, 24, 35, 0,
                                   ["arm64-v8a"], [], "ab" * 32),
                "sha256": "cd" * 32,
                "size": 10 * 1024 * 1024,
                "icon_rel_path": "icons/photocraft.png",
            }
            entry_x86 = {
                **entry,
                "apk": gen.ApkInfo("com.anything.photocraft", "0.24.1", 241, 24, 35, 0,
                                   ["x86_64"], [], "ab" * 32),
                "sha256": "ef" * 32,
                "size": 11 * 1024 * 1024,
            }
            gen.write_landing_page(
                out,
                repo_url="https://example.test/repo",
                fingerprint="AB" * 32,
                tag="v0.8.1",
                entries=[entry, entry_x86],
            )
            html = (out / "index.html").read_text()
            self.assertEqual(html.count('<article class="app">'), 1)
            self.assertIn("arm64-v8a, x86_64", html)
            self.assertIn("10.0 MB / 11.0 MB", html)
            self.assertIn("fdroidrepos://example.test/repo?fingerprint=" + "AB" * 32, html)
            self.assertIn("PhotoCraft", html)
            self.assertIn("Storytold", html)
            self.assertIn("GPL-3.0-or-later", html)

    def test_external_release_specs_include_pdfcraftx_and_other_outside_apps(self):
        specs = gen.external_release_specs(self.catalog, set())
        by_id = {app_id: (app, repo, asset) for app_id, app, repo, asset in specs}
        self.assertEqual(
            set(by_id),
            {"keydeck", "values", "letters", "procraft", "capcraft", "concat", "pdfcraftx", "shapecraft",
             "calligrakarbon", "calligraplan", "calligrasheets", "calligrastage", "calligrawords",
             "glaxnimate", "kalzium", "kate", "kdenlive", "kstars", "labplot", "okular", "subtitlecomposer"},
        )
        # RustGIS is built by this repository, so it must never be indexed from upstream.
        self.assertNotIn("rustgis", by_id)
        pdfcraftx, pdfcraftx_repo, pdfcraftx_asset = by_id["pdfcraftx"]
        self.assertEqual(pdfcraftx["package"], "io.github.mohamedref.pdfcraft")
        self.assertEqual(pdfcraftx_repo, "MohamedRef/pdfcraft-android")
        self.assertEqual(pdfcraftx_asset, "pdfcraft-android-*.apk")

    def test_procraft_release_asset_glob_excludes_procraft_pocket(self):
        """Ensure ProCraft's release glob matches main ProCraft APKs and excludes procraft-pocket-*."""
        specs = gen.external_release_specs(self.catalog, set())
        by_id = {app_id: (app, repo, asset) for app_id, app, repo, asset in specs}
        self.assertIn("procraft", by_id)
        procraft_asset = by_id["procraft"][2]
        self.assertEqual(procraft_asset, "procraft-[0-9]*-android-arm64.apk")
        self.assertTrue(fnmatch.fnmatch("procraft-0.0.9-beta-android-arm64.apk", procraft_asset))
        self.assertFalse(fnmatch.fnmatch("procraft-pocket-0.0.1-alpha-android-arm64.apk", procraft_asset))

    def test_pdfcraftx_and_external_catalog_metadata(self):
        community = {app["id"]: app for app in self.catalog["community_apps"]}
        for app_id in ("concat", "keydeck", "values", "letters", "procraft", "capcraft", "shapecraft"):
            self.assertIn(app_id, community)
        pdfcraftx = community["pdfcraftx"]
        self.assertEqual(pdfcraftx["name"], "PdfCraft X")
        self.assertEqual(pdfcraftx["package"], "io.github.mohamedref.pdfcraft")
        self.assertEqual(pdfcraftx["repo"], "MohamedRef/pdfcraft-android")
        self.assertEqual(pdfcraftx["upstream"], "https://github.com/MohamedRef/pdfcraft-android")
        self.assertTrue((ROOT / "fdroid/icons" / pdfcraftx["image"]).is_file())
        self.assertTrue(any(entry.get("id") == "pdfcraftx" for entry in self.abouts.values()))

        diacraft = community["diacraft"]
        self.assertEqual(diacraft["name"], "DiaCraft")
        self.assertEqual(diacraft["bundle"], "com.anything.diacraft")
        self.assertEqual(diacraft["repo"], "intergrado/diacraft")
        self.assertEqual(diacraft["upstream"], "https://github.com/intergrado/diacraft")
        self.assertNotIn("release", diacraft)
        self.assertTrue((ROOT / "fdroid/icons" / diacraft["image"]).is_file())
        self.assertTrue(any(entry.get("id") == "diacraft" for entry in self.abouts.values()))

        rustgis = community["rustgis"]
        self.assertEqual(rustgis["package"], "com.anything.rustgis")
        self.assertNotIn("release", rustgis)
        self.assertEqual(community["rscode"]["color"], [245, 124, 0])
        self.assertEqual(rustgis["color"], [245, 124, 0])

    def test_build_index_preserves_external_source_tag_and_repo(self):
        values_meta = next(a for a in self.catalog["community_apps"] if a["id"] == "values")
        url = "https://github.com/bramble-apps/bramble-office/releases/download/v0.6.8/Values-android.apk"
        entry = {
            "id": "values",
            "metadata": values_meta,
            "apk": gen.ApkInfo(
                package_name="app.bramble.values",
                version_name="0.6.8",
                version_code=608,
                min_sdk=26,
                target_sdk=35,
                max_sdk=0,
                native_code=["arm64-v8a"],
                permissions=[],
                signer="11" * 32,
            ),
            "asset": {
                "name": "Values-android.apk",
                "browser_download_url": url,
                "updated_at": "2026-12-20T00:00:00Z",
            },
            "sha256": "22" * 32,
            "size": 123456,
            "section": "community",
            "icon_name": "icon.png",
            "icon_rel_path": "icons/values.png",
            "about": self.abouts.get("values"),
            "source_repo": "bramble-apps/bramble-office",
            "source_tag": "v0.6.8",
            "source_release": {"tag_name": "v0.6.8", "published_at": "2026-12-20T00:00:00Z", "body": "Bramble 0.6.8"},
        }
        data = gen.build_index_data(
            tag="v0.8.25",
            repo_url="https://raw.githubusercontent.com/MostafaXS1/artcraft-android/fdroid-repo",
            github_repo="MostafaXS1/artcraft-android",
            release={"tag_name": "v0.8.25", "published_at": "2026-12-25T00:00:00Z", "body": "Main release"},
            entries=[entry],
            timestamp_ms=1700000000000,
        )
        self.assertEqual(data["apps"][0]["releaseTag"], "v0.6.8")
        self.assertEqual(data["apps"][0]["localized"]["en-US"]["whatsNew"], "Bramble 0.6.8")
        pkg = data["packages"]["app.bramble.values"][0]
        self.assertEqual(pkg["apkName"], url)
        self.assertEqual(pkg["srcname"], "bramble-apps/bramble-office@v0.6.8")


    def test_kde_android_apps_are_cataloged_with_icons_and_about(self):
        kde_ids = {
            "calligrakarbon", "calligraplan", "calligrasheets", "calligrastage",
            "calligrawords", "glaxnimate", "kalzium", "kate", "kdenlive",
            "kstars", "labplot", "okular", "subtitlecomposer",
        }
        community = {app["id"]: app for app in self.catalog["community_apps"]}
        for app_id in kde_ids:
            self.assertIn(app_id, community)
            app = community[app_id]
            self.assertEqual(app["package"], f"com.anything.{app_id}")
            self.assertEqual(app["repo"], "MostafaXS1/kde-android")
            self.assertEqual(app["upstream"], "https://github.com/MostafaXS1/kde-android")
            self.assertIsNone(app["bundle"])
            self.assertEqual(
                app["release"],
                {"repo": "MostafaXS1/kde-android", "asset": f"{app_id}-*.apk"},
            )
            self.assertTrue((ROOT / "fdroid/icons" / app["image"]).is_file(), app_id)
            self.assertTrue((ROOT / "website/icons" / f"{app_id}.png").is_file(), app_id)
            self.assertTrue(
                (
                    ROOT
                    / "launcher/app/src/main/res/drawable-nodpi"
                    / f"app_icon_com_artcraft_{app_id}.png"
                ).is_file(),
                app_id,
            )
            self.assertTrue(any(entry.get("id") == app_id for entry in self.abouts.values()))

    def test_website_lists_kde_apps_and_has_no_rust_stack_copy(self):
        html = (ROOT / "website/index.html").read_text()
        match = re.search(r"const APPS = (\[.*\]);", html)
        self.assertIsNotNone(match)
        apps = json.loads(match.group(1))
        self.assertEqual(len(apps), 56)
        by_id = {app["id"]: app for app in apps}
        community = {app["id"]: app for app in self.catalog["community_apps"]}
        kde_ids = (
            "calligrakarbon", "calligraplan", "calligrasheets", "calligrastage",
            "calligrawords", "glaxnimate", "kalzium", "kate", "kdenlive",
            "kstars", "labplot", "okular", "subtitlecomposer",
        )
        for app_id in kde_ids:
            self.assertIn(app_id, by_id)
            site_app = by_id[app_id]
            cat_app = community[app_id]
            self.assertEqual(site_app["package"], cat_app["package"])
            self.assertEqual(site_app["repo"], "MostafaXS1/kde-android")
            self.assertEqual(site_app["color"], "#%02X%02X%02X" % tuple(cat_app["color"]))
        for app_id in ("papercraft", "rscode"):
            tagline = by_id[app_id]["tagline"].lower()
            self.assertNotIn("rust", tagline)
            self.assertNotIn("egui", tagline)
        self.assertNotIn("built in rust", match.group(1).lower())
        self.assertNotIn("rebuilt in rust", match.group(1).lower())
        self.assertIn("PRIMARY_RELEASE_REPO", html)
        self.assertIn("KDE_RELEASE_REPO", html)
        self.assertIn("https://github.com/${relRepo}/releases/latest", html)
        self.assertIn("RELEASE_REPOS = [PRIMARY_RELEASE_REPO, KDE_RELEASE_REPO]", html)

    def test_generate_cli_has_usage(self):
        result = __import__("subprocess").run(
            [sys.executable, str(SCRIPT), "--help"],
            capture_output=True,
            text=True,
            shell=False,
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn("--repo-dir", result.stdout)


if __name__ == "__main__":
    unittest.main()

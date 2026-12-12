import unittest
import xml.etree.ElementTree as ET  # nosec B405 - parses only this test's own generated manifest fixture

from lib.android_project import manifest_xml


class AndroidOrientationTest(unittest.TestCase):
    def test_activity_orientation(self):
        for activity, expected in (
            ({"name": ".SubCraftActivity", "orientation": "unspecified"}, "user"),
            ({"name": ".WordCraftActivity", "orientation": "unspecified"}, "user"),
            ({}, "user"),
            ({"orientation": "landscape"}, "landscape"),
        ):
            with self.subTest(activity=activity):
                xml = manifest_xml({"application": {"activity": [activity]}})
                element = ET.fromstring(xml).find("application/activity")  # nosec B314 - parses only this test's own generated fixture
                self.assertEqual(
                    element.get("{http://schemas.android.com/apk/res/android}screenOrientation"),
                    expected,
                )

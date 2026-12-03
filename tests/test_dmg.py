import json
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from support import ROOT

SETTINGS = ROOT / "packaging/macos/dmg_settings.py"
LAYOUT = ROOT / "packaging/macos/dmg-layout.json"
BACKGROUND_SCRIPT = ROOT / "packaging/macos/dmg-background.swift"


def luminance(rgb):
    channels = [value / 255 for value in rgb]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def settings(app="/x/Blanketa.app", background="/x/bg.tiff"):
    return runpy.run_path(str(SETTINGS), init_globals={"defines": {"app": app, "background": background, "layout": str(LAYOUT)}})


class SettingsTest(unittest.TestCase):
    def test_window_shows_the_app_and_the_applications_shortcut(self):
        window = settings()
        self.assertEqual(window["files"], ["/x/Blanketa.app"])
        self.assertEqual(window["symlinks"], {"Aplikace": "/Applications"})
        self.assertEqual(set(window["icon_locations"]), {"Blanketa.app", "Aplikace"})
        self.assertEqual(window["hide_extensions"], ["Blanketa.app"])
        self.assertEqual(window["background"], "/x/bg.tiff")
        self.assertEqual(window["format"], "UDZO")

    def test_window_follows_the_layout(self):
        layout = json.loads(LAYOUT.read_text(encoding="utf-8"))
        window = settings()
        self.assertEqual(window["window_rect"][1], (layout["width"], layout["height"]))
        self.assertEqual(window["icon_size"], layout["icon_size"])
        self.assertEqual(window["icon_locations"], {"Blanketa.app": (layout["app_x"], layout["row_y"]),
                                                    "Aplikace": (layout["shortcut_x"], layout["row_y"])})

    def test_icons_lie_inside_the_window(self):
        window = settings()
        width, height = window["window_rect"][1]
        margin = window["icon_size"] / 2
        for name, (x, y) in window["icon_locations"].items():
            with self.subTest(name):
                self.assertTrue(margin <= x <= width - margin and margin <= y <= height - margin)

    def test_window_has_room_for_the_label_when_finder_adds_its_bars(self):
        self.assertGreaterEqual(settings()["window_rect"][1][1], 480)

    def test_app_comes_before_the_shortcut(self):
        locations = settings()["icon_locations"]
        self.assertLess(locations["Blanketa.app"][0], locations["Aplikace"][0])


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swift"), "the background is drawn by AppKit on macOS")
class BackgroundTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, cls.folder)
        cls.normal, cls.retina = cls.folder / "background.png", cls.folder / "background@2x.png"
        subprocess.run(["swift", str(BACKGROUND_SCRIPT), str(LAYOUT), str(cls.normal), str(cls.retina)], check=True)
        cls.layout = json.loads(LAYOUT.read_text(encoding="utf-8"))

    def pixel(self, x, y):
        bitmap = self.folder / "background.bmp"
        subprocess.run(["sips", "-s", "format", "bmp", str(self.normal), "--out", str(bitmap)], check=True, capture_output=True)
        data = bitmap.read_bytes()
        offset = int.from_bytes(data[10:14], "little")
        width, height = int.from_bytes(data[18:22], "little"), int.from_bytes(data[22:26], "little", signed=True)
        bytes_per_pixel = int.from_bytes(data[28:30], "little") // 8
        row_size = (width * bytes_per_pixel + 3) // 4 * 4
        row = y if height < 0 else abs(height) - 1 - y
        start = offset + row * row_size + x * bytes_per_pixel
        blue, green, red = data[start:start + 3]
        return red, green, blue

    def test_background_has_both_resolutions_of_the_window(self):
        for image, scale in ((self.normal, 1), (self.retina, 2)):
            info = subprocess.run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", str(image)], capture_output=True, text=True, check=True)
            self.assertIn(f"pixelWidth: {self.layout['width'] * scale}", info.stdout)
            self.assertIn(f"pixelHeight: {self.layout['height'] * scale}", info.stdout)
        tiff = self.folder / "background.tiff"
        subprocess.run(["tiffutil", "-cathidpicheck", str(self.normal), str(self.retina), "-out", str(tiff)], check=True, capture_output=True)
        info = subprocess.run(["tiffutil", "-info", str(tiff)], capture_output=True, text=True, check=True)
        self.assertEqual(info.stdout.count("Image Width"), 2)

    def test_labels_read_in_both_appearances(self):
        background = luminance(self.pixel(0, 0))
        self.assertGreaterEqual(1.05 / (background + 0.05), 4, "white labels of the dark appearance")
        self.assertGreaterEqual((background + 0.05) / 0.05, 4, "black labels of the light appearance")

    def test_arrow_points_from_the_app_to_the_shortcut(self):
        layout = self.layout
        between = (layout["app_x"] + layout["shortcut_x"]) // 2
        self.assertGreater(min(self.pixel(between, layout["row_y"])), 200)
        for x in (layout["app_x"], layout["shortcut_x"]):
            with self.subTest(x=x):
                self.assertEqual(self.pixel(x, layout["row_y"]), self.pixel(0, 0))


class BuildScriptTest(unittest.TestCase):
    script = (ROOT / "build.sh").read_text(encoding="utf-8")

    def test_disk_image_is_made_by_dmgbuild_with_the_settings_and_layout(self):
        self.assertIn(".venv/bin/dmgbuild -s packaging/macos/dmg_settings.py", self.script)
        self.assertIn("-D layout=packaging/macos/dmg-layout.json", self.script)
        self.assertNotIn("hdiutil create", self.script)

    def test_missing_dmgbuild_stops_the_build_before_anything_is_built(self):
        self.assertLess(self.script.index("[ -x .venv/bin/dmgbuild ]"), self.script.index("pyinstaller"))

    def test_mac_package_job_installs_the_locked_disk_image_tool(self):
        workflow = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
        self.assertIn("--require-hashes --only-binary :all: -r requirements-mac-package.txt", workflow)
        self.assertIn("dmgbuild==", (ROOT / "requirements-mac-package.txt").read_text(encoding="utf-8"))

import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

from support import ROOT

SETTINGS = ROOT / "packaging/macos/dmg_settings.py"
BACKGROUND_SCRIPT = ROOT / "packaging/macos/dmg-background.swift"


def corner_colour(png):
    data = png.read_bytes()
    position, idat = 8, b""
    while position < len(data):
        length, kind = struct.unpack(">I4s", data[position:position + 8])
        if kind == b"IDAT":
            idat += data[position + 8:position + 8 + length]
        position += 12 + length
    return tuple(zlib.decompress(idat)[1:4])


def luminance(rgb):
    channels = [value / 255 for value in rgb]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def settings(app="/x/Blanketa.app", background="/x/bg.tiff"):
    return runpy.run_path(str(SETTINGS), init_globals={"defines": {"app": app, "background": background}})


class SettingsTest(unittest.TestCase):
    def test_window_shows_the_app_and_the_applications_shortcut(self):
        window = settings()
        self.assertEqual(window["files"], ["/x/Blanketa.app"])
        self.assertEqual(window["symlinks"], {"Aplikace": "/Applications"})
        self.assertEqual(set(window["icon_locations"]), {"Blanketa.app", "Aplikace"})
        self.assertEqual(window["hide_extensions"], ["Blanketa.app"])
        self.assertEqual(window["background"], "/x/bg.tiff")
        self.assertEqual(window["format"], "UDZO")

    def test_icons_lie_inside_the_window(self):
        window = settings()
        width, height = window["window_rect"][1]
        margin = window["icon_size"] / 2
        for name, (x, y) in window["icon_locations"].items():
            with self.subTest(name):
                self.assertTrue(margin <= x <= width - margin and margin <= y <= height - margin)

    def test_window_has_room_for_the_label_when_finder_adds_its_bars(self):
        self.assertGreaterEqual(settings()["window_rect"][1][1], 480)

    def test_app_comes_before_the_shortcut_on_one_row(self):
        locations = settings()["icon_locations"]
        app, shortcut = locations["Blanketa.app"], locations["Aplikace"]
        self.assertEqual(app[1], shortcut[1])
        self.assertLess(app[0], shortcut[0])


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swift"), "the background is drawn by AppKit on macOS")
class BackgroundTest(unittest.TestCase):
    def test_background_has_both_resolutions(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            for scale, name in ((1, "background.png"), (2, "background@2x.png")):
                subprocess.run(["swift", str(BACKGROUND_SCRIPT), str(folder / name), str(scale)], check=True)
            width, height = settings()["window_rect"][1]
            for name, scale in (("background.png", 1), ("background@2x.png", 2)):
                info = subprocess.run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", str(folder / name)],
                                      capture_output=True, text=True, check=True)
                self.assertIn(f"pixelWidth: {width * scale}", info.stdout)
                self.assertIn(f"pixelHeight: {height * scale}", info.stdout)
            tiff = folder / "background.tiff"
            subprocess.run(["tiffutil", "-cathidpicheck", str(folder / "background.png"), str(folder / "background@2x.png"),
                            "-out", str(tiff)], check=True, capture_output=True)
            info = subprocess.run(["tiffutil", "-info", str(tiff)], capture_output=True, text=True, check=True)
            self.assertEqual(info.stdout.count("Image Width"), 2)
            background = luminance(corner_colour(folder / "background.png"))
            self.assertGreaterEqual((1.05) / (background + 0.05), 4, "white labels of the dark appearance")
            self.assertGreaterEqual((background + 0.05) / 0.05, 4, "black labels of the light appearance")


class BuildScriptTest(unittest.TestCase):
    def test_disk_image_is_made_by_dmgbuild_with_the_settings(self):
        script = (ROOT / "build.sh").read_text(encoding="utf-8")
        self.assertIn(".venv/bin/dmgbuild -s packaging/macos/dmg_settings.py", script)
        self.assertNotIn("hdiutil create", script)

    def test_mac_package_job_installs_the_locked_disk_image_tool(self):
        workflow = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
        self.assertIn("--require-hashes --only-binary :all: -r requirements-mac-package.txt", workflow)
        self.assertIn("dmgbuild==", (ROOT / "requirements-mac-package.txt").read_text(encoding="utf-8"))

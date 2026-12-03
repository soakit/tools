from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from scripts import normalize_head_background as module


class NormalizeHeadBackgroundTests(unittest.TestCase):
    def test_replaces_only_border_connected_near_white_pixels(self) -> None:
        image = Image.new("RGB", (12, 12), (254, 254, 254))
        draw = ImageDraw.Draw(image)
        draw.rectangle((3, 3, 8, 8), fill=(120, 20, 15))
        draw.rectangle((5, 5, 6, 6), fill=(254, 254, 254))

        changed = module.replace_border_background(
            image, threshold=8, target=(35, 12, 10)
        )

        self.assertEqual(changed, 1)
        self.assertEqual(image.getpixel((0, 0)), (35, 12, 10))
        self.assertEqual(image.getpixel((11, 11)), (35, 12, 10))
        self.assertEqual(image.getpixel((5, 5)), (254, 254, 254))
        self.assertEqual(image.getpixel((3, 3)), (120, 20, 15))

    def test_writes_a_png_without_changing_dimensions(self) -> None:
        image = Image.new("RGB", (16, 9), (250, 250, 250))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "head.png"
            image.save(path)

            module.normalize_file(path, threshold=8, target=(35, 12, 10))

            with Image.open(path) as result:
                self.assertEqual(result.size, (16, 9))
                self.assertEqual(result.getpixel((0, 0)), (35, 12, 10))

    def test_replaces_any_connected_border_color_with_a_uniform_target(self) -> None:
        image = Image.new("RGB", (12, 12), (88, 91, 95))
        draw = ImageDraw.Draw(image)
        draw.rectangle((3, 3, 8, 8), fill=(120, 20, 15))
        draw.rectangle((5, 5, 6, 6), fill=(88, 91, 95))

        changed = module.replace_connected_border(
            image, threshold=20, target=(157, 156, 150)
        )

        self.assertGreaterEqual(changed, 1)
        self.assertEqual(image.getpixel((0, 0)), (157, 156, 150))
        self.assertEqual(image.getpixel((5, 5)), (88, 91, 95))

    def test_connected_border_scan_handles_already_targeted_corners(self) -> None:
        image = Image.new("RGB", (12, 12), (88, 91, 95))
        draw = ImageDraw.Draw(image)
        target = (157, 156, 150)
        for point in ((0, 0), (11, 0), (0, 11), (11, 11)):
            draw.point(point, fill=target)
        draw.rectangle((3, 3, 8, 8), fill=(120, 20, 15))

        changed = module.replace_connected_border(
            image, threshold=20, target=target
        )

        self.assertGreaterEqual(changed, 1)
        self.assertEqual(image.getpixel((6, 0)), target)
        self.assertEqual(image.getpixel((3, 3)), (120, 20, 15))


if __name__ == "__main__":
    unittest.main()

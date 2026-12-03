from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from scripts import reframe_character_figure as module


class ReframeCharacterFigureTests(unittest.TestCase):
    def test_reframe_adds_vertical_safe_margins(self) -> None:
        image = Image.new("RGB", (768, 1344), (157, 156, 150))
        draw = ImageDraw.Draw(image)
        draw.rectangle((250, 30, 520, 1343), fill=(110, 25, 20))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "figure.png"
            image.save(path)

            changed = module.reframe_file(path)

            with Image.open(path) as result:
                self.assertEqual(result.size, (768, 1344))
                self.assertEqual(result.getpixel((0, 0)), (157, 156, 150))
                self.assertEqual(result.getpixel((0, 1343)), (157, 156, 150))
        self.assertTrue(changed)
        image.close()

    def test_reframe_leaves_safe_image_unchanged(self) -> None:
        image = Image.new("RGB", (768, 1344), (157, 156, 150))
        draw = ImageDraw.Draw(image)
        draw.rectangle((250, 80, 520, 1260), fill=(110, 25, 20))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "figure.png"
            image.save(path)
            before = path.read_bytes()

            changed = module.reframe_file(path)

            self.assertFalse(changed)
            self.assertEqual(path.read_bytes(), before)
        image.close()


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from scripts import apply_bright_flat_style as module


class ApplyBrightFlatStyleTests(unittest.TestCase):
    def test_light_profile_brightens_midtones_and_preserves_shape(self) -> None:
        source = np.full((96, 160, 3), [82, 96, 112], dtype=np.uint8)

        result = module.apply_bright_flat(source, profile="light")

        source_l = cv2.cvtColor(source, cv2.COLOR_RGB2LAB)[:, :, 0].mean()
        result_l = cv2.cvtColor(result, cv2.COLOR_RGB2LAB)[:, :, 0].mean()
        self.assertEqual(result.shape, source.shape)
        self.assertEqual(result.dtype, np.uint8)
        self.assertGreater(result_l, source_l)

    def test_strong_profile_is_brighter_than_light(self) -> None:
        source = np.full((96, 160, 3), [82, 96, 112], dtype=np.uint8)

        light = module.apply_bright_flat(source, profile="light")
        strong = module.apply_bright_flat(source, profile="strong")

        light_l = cv2.cvtColor(light, cv2.COLOR_RGB2LAB)[:, :, 0].mean()
        strong_l = cv2.cvtColor(strong, cv2.COLOR_RGB2LAB)[:, :, 0].mean()
        self.assertGreater(strong_l, light_l)

    def test_apply_files_creates_backup_and_profile_audit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = root / "keyframes" / "52_scene.png"
            image.parent.mkdir(parents=True)
            Image.fromarray(
                np.tile(
                    np.linspace([55, 65, 75], [190, 165, 135], 320, dtype=np.uint8),
                    (180, 1, 1),
                )
            ).save(image)
            (root / "keyframes.csv").write_text(
                "scene_id,name\n52,52_scene\n",
                encoding="utf-8-sig",
            )
            original = image.read_bytes()

            result = module.apply_files(
                root,
                assignments={"52": "strong"},
            )

            self.assertEqual(result["adjusted"], 1)
            record = result["records"][0]
            self.assertEqual(record["profile"], "strong")
            self.assertEqual(Path(record["backup"]).read_bytes(), original)
            self.assertNotEqual(record["source_sha256"], record["output_sha256"])
            audit = json.loads(
                (root / "keyframes" / "qa" / "bright_flat_style.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(audit["records"][0]["profile"], "strong")


if __name__ == "__main__":
    unittest.main()

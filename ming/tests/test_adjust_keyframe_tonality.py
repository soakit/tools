from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from scripts import adjust_keyframe_tonality as module


class AdjustKeyframeTonalityTests(unittest.TestCase):
    def test_tone_lut_preserves_endpoints_and_lifts_midtones(self) -> None:
        lut = module.build_tone_lut(shadow_lift=0.05, contrast=1.04)

        self.assertEqual(int(lut[0]), 0)
        self.assertEqual(int(lut[-1]), 255)
        self.assertGreater(int(lut[64]), 64)
        self.assertGreater(int(lut[128]), 128)
        self.assertTrue(np.all(np.diff(lut.astype(np.int16)) >= 0))

    def test_adjust_image_lifts_shadows_without_clipping_endpoints(self) -> None:
        source = np.array(
            [
                [[0, 0, 0], [64, 64, 64], [128, 128, 128], [192, 192, 192], [255, 255, 255]]
            ],
            dtype=np.uint8,
        )

        adjusted = module.adjust_rgb(
            source,
            shadow_lift=0.05,
            contrast=1.04,
            saturation=1.08,
        )
        lightness = cv2.cvtColor(adjusted, cv2.COLOR_RGB2LAB)[0, :, 0]

        self.assertEqual(int(lightness[0]), 0)
        self.assertEqual(int(lightness[-1]), 255)
        self.assertGreater(int(lightness[1]), 64)
        self.assertGreater(int(lightness[2]), 128)

    def test_adjust_files_creates_backup_and_hash_bound_audit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = root / "keyframes" / "08_scene.png"
            image.parent.mkdir(parents=True)
            Image.fromarray(
                np.tile(
                    np.linspace(16, 220, 320, dtype=np.uint8),
                    (180, 1),
                )
            ).convert("RGB").save(image)
            (root / "keyframes.csv").write_text(
                "scene_id,name\n08,08_scene\n",
                encoding="utf-8-sig",
            )
            original = image.read_bytes()

            result = module.adjust_files(
                root,
                scene_ids=["08"],
                shadow_lift=0.05,
                contrast=1.04,
                saturation=1.08,
            )

            self.assertEqual(result["adjusted"], 1)
            backup = Path(result["records"][0]["backup"])
            self.assertEqual(backup.read_bytes(), original)
            self.assertNotEqual(image.read_bytes(), original)
            audit = json.loads(
                (root / "keyframes" / "qa" / "tone_adjustment.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(audit["records"][0]["scene_id"], "08")
            self.assertNotEqual(
                audit["records"][0]["source_sha256"],
                audit["records"][0]["output_sha256"],
            )


if __name__ == "__main__":
    unittest.main()

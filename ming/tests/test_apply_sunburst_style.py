from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from scripts import apply_sunburst_style as module


class ApplySunburstStyleTests(unittest.TestCase):
    def test_lab_statistics_match_donor_distribution(self) -> None:
        source = np.tile(
            np.linspace([70, 90, 105], [155, 145, 130], 32, dtype=np.uint8),
            (32, 1, 1),
        )
        donor = np.tile(
            np.linspace([40, 80, 105], [210, 165, 130], 32, dtype=np.uint8),
            (32, 1, 1),
        )

        matched = module.match_lab_statistics(source, donor)
        matched_lab = module.rgb_to_lab(matched)
        donor_lab = module.rgb_to_lab(donor)

        self.assertTrue(
            np.allclose(matched_lab.mean(axis=(0, 1)), donor_lab.mean(axis=(0, 1)), atol=2.0)
        )
        self.assertLess(
            np.abs(matched_lab.std(axis=(0, 1)) - donor_lab.std(axis=(0, 1))).max(),
            2.0,
        )

    def test_color_match_preserves_image_shape(self) -> None:
        source = np.tile(np.linspace(40, 210, 64, dtype=np.uint8), (36, 1))[:, :, None]
        source = np.repeat(source, 3, axis=2)
        donor = np.tile(np.linspace([60, 65, 70], [220, 190, 150], 64, dtype=np.uint8), (36, 1, 1))

        result = module.apply_color_match(source, donor, strength=0.25)

        self.assertEqual(result.shape, source.shape)
        self.assertEqual(result.dtype, np.uint8)
        self.assertFalse(np.array_equal(result, source))

    def test_apply_files_creates_backup_and_audit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            donor_dir = root / "donors"
            image = root / "keyframes" / "35_scene.png"
            donor = donor_dir / "35_scene__sunburst01.png"
            image.parent.mkdir(parents=True)
            donor_dir.mkdir()
            Image.fromarray(
                np.tile(np.linspace(40, 210, 320, dtype=np.uint8), (180, 1))
            ).convert("RGB").save(image)
            Image.fromarray(
                np.tile(
                    np.linspace([55, 65, 70], [225, 190, 145], 320, dtype=np.uint8),
                    (180, 1, 1),
                )
            ).save(donor)
            (root / "keyframes.csv").write_text(
                "scene_id,name\n35,35_scene\n",
                encoding="utf-8-sig",
            )
            original = image.read_bytes()

            result = module.apply_files(
                root,
                donor_dirs=[donor_dir],
                scene_ids=["35"],
                donor_suffix="__sunburst01",
                strength=0.25,
            )

            self.assertEqual(result["adjusted"], 1)
            record = result["records"][0]
            self.assertEqual(Path(record["backup"]).read_bytes(), original)
            self.assertNotEqual(record["source_sha256"], record["output_sha256"])
            audit = json.loads(
                (root / "keyframes" / "qa" / "sunburst_style_adjustment.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(audit["records"][0]["scene_id"], "35")
            self.assertEqual(audit["records"][0]["strength"], 0.25)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from scripts import apply_gongbi_finish as module


class ApplyGongbiFinishTests(unittest.TestCase):
    def test_finish_preserves_shape_and_changes_pixels(self) -> None:
        rng = np.random.default_rng(7)
        source = rng.integers(40, 220, size=(72, 128, 3), dtype=np.uint8)

        result = module.apply_gongbi_finish(source)

        self.assertEqual(result.shape, source.shape)
        self.assertEqual(result.dtype, np.uint8)
        self.assertFalse(np.array_equal(result, source))

    def test_apply_files_creates_backup_and_audit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = root / "keyframes" / "35_scene.png"
            image.parent.mkdir(parents=True)
            Image.fromarray(
                np.tile(
                    np.linspace([45, 55, 70], [220, 180, 135], 320, dtype=np.uint8),
                    (180, 1, 1),
                )
            ).save(image)
            (root / "keyframes.csv").write_text(
                "scene_id,name\n35,35_scene\n",
                encoding="utf-8-sig",
            )
            original = image.read_bytes()

            result = module.apply_files(root, scene_ids=["35"])

            self.assertEqual(result["adjusted"], 1)
            record = result["records"][0]
            self.assertEqual(Path(record["backup"]).read_bytes(), original)
            self.assertNotEqual(record["source_sha256"], record["output_sha256"])
            audit = json.loads(
                (root / "keyframes" / "qa" / "gongbi_finish.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(audit["records"][0]["scene_id"], "35")


if __name__ == "__main__":
    unittest.main()

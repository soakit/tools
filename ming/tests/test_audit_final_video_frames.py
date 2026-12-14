from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from scripts import audit_final_video_frames as module


class AuditFinalVideoFramesTests(unittest.TestCase):
    def test_parse_freezedetect_events(self) -> None:
        log = "\n".join(
            [
                "lavfi.freezedetect.freeze_start: 1.5",
                "lavfi.freezedetect.freeze_duration: 0.75",
                "lavfi.freezedetect.freeze_end: 2.25",
                "lavfi.freezedetect.freeze_start: 4",
                "lavfi.freezedetect.freeze_duration: 0.5",
                "lavfi.freezedetect.freeze_end: 4.5",
            ]
        )
        self.assertEqual(
            module.parse_events(log, "freezedetect"),
            [
                {"start_sec": 1.5, "duration_sec": 0.75, "end_sec": 2.25},
                {"start_sec": 4.0, "duration_sec": 0.5, "end_sec": 4.5},
            ],
        )

    def test_map_events_to_shots(self) -> None:
        shots = [
            {"shot_id": "s001", "start_sec": "0", "end_sec": "3"},
            {"shot_id": "s002", "start_sec": "3", "end_sec": "6"},
        ]
        mapped = module.map_events_to_shots(
            [{"start_sec": 2.5, "duration_sec": 1.2, "end_sec": 3.7}],
            shots,
        )
        self.assertEqual(mapped[0]["shot_id"], "s002")

    def test_watermark_calibration_separates_known_pair(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            cleaned_path = root / "cleaned.png"
            watermarked_path = root / "watermarked.png"
            cleaned = np.full((90, 240), 24, dtype=np.uint8)
            watermarked = cleaned.copy()
            watermarked[20:70, 40:200] = 180
            Image.fromarray(cleaned).save(cleaned_path)
            Image.fromarray(watermarked).save(watermarked_path)
            mask = module.load_watermark_mask(watermarked_path, cleaned_path)
            self.assertGreaterEqual(
                module.watermark_score(watermarked, mask),
                module.WATERMARK_THRESHOLD,
            )
            self.assertLess(
                module.watermark_score(cleaned, mask),
                module.WATERMARK_THRESHOLD,
            )


if __name__ == "__main__":
    unittest.main()

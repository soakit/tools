from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import imageio_ffmpeg

from scripts import remove_teleapi_watermarks as module


class RemoveTeleapiWatermarksTests(unittest.TestCase):
    def test_state_hash_and_watermark_removal_are_hash_bound(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "clip.mp4"
            result = subprocess.run(
                [
                    imageio_ffmpeg.get_ffmpeg_exe(),
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=blue:s=640x360:r=24:d=1",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    str(clip),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            original_hash = module._sha256(clip)
            state = root / "state.json"
            state.write_text(
                json.dumps(
                    {
                        "clip": {
                            "provider": "teleapi",
                            "status": "done",
                            "downloaded_sha256": original_hash,
                        }
                    }
                ),
                encoding="utf-8",
            )

            self.assertIn(original_hash, module.teleapi_output_hashes([state]))
            record = module.remove_watermark(
                clip,
                backup_dir=root / "backup",
                region=(500, 280, 100, 50),
            )

            self.assertEqual(record["original_sha256"], original_hash)
            self.assertNotEqual(record["cleaned_sha256"], original_hash)
            self.assertTrue(Path(record["backup"]).is_file())
            self.assertEqual(module._sha256(Path(record["backup"])), original_hash)


if __name__ == "__main__":
    unittest.main()

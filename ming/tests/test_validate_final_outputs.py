from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import imageio_ffmpeg

from scripts import validate_final_outputs as module


def make_output(path: Path) -> None:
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
            "color=c=blue:s=320x180:r=10:d=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-shortest",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode:
        raise AssertionError(result.stderr)


class ValidateFinalOutputsTests(unittest.TestCase):
    def test_valid_final_output_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "episode_A.mp4"
            report_path = root / "assembly_A.json"
            make_output(output)
            report_path.write_text(
                json.dumps(
                    {
                        "status": "complete",
                        "expected_duration_sec": 1.0,
                        "frames": 10,
                        "fps": 10,
                        "api_clips": 1,
                        "local_clips": 0,
                    }
                ),
                encoding="utf-8",
            )

            result = module.validate_final(
                output,
                report_path,
                expected_width=320,
                expected_height=180,
                expected_fps=10,
                expected_duration_sec=1.0,
                duration_tolerance=0.15,
                expected_api_clips=1,
                expected_local_clips=0,
            )

            self.assertTrue(result["ready"])
            self.assertEqual(result["width"], 320)
            self.assertEqual(result["height"], 180)
            self.assertEqual(result["fps"], 10)
            self.assertEqual(result["video_codec"], "h264")
            self.assertEqual(result["audio_codec"], "aac")
            self.assertEqual(len(result["sha256"]), 64)


if __name__ == "__main__":
    unittest.main()

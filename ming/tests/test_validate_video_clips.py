from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import imageio_ffmpeg

from scripts import validate_video_clips as module


def write_manifest(path: Path, rows: list[tuple[str, int]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["name", "prompt", "duration", "size", "ref_image"])
        for name, duration in rows:
            writer.writerow([name, "prompt", duration, "1920x1080", "reference.png"])


def make_video(path: Path, *, duration: float, width: int = 320, height: int = 180) -> None:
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
            f"color=c=blue:s={width}x{height}:r=10:d={duration}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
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


class ValidateVideoClipsTests(unittest.TestCase):
    def test_missing_manifest_clip_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "video_A.csv"
            write_manifest(manifest, [("609_s001", 5)])

            report = module.validate_clips(
                manifest,
                root / "clips",
                expected_width=320,
                expected_height=180,
            )

            self.assertFalse(report["ready"])
            self.assertEqual(report["totals"]["missing"], 1)
            self.assertEqual(report["clips"][0]["status"], "missing")

    def test_valid_clip_is_fully_decoded_and_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clips = root / "clips"
            clips.mkdir()
            manifest = root / "video_A.csv"
            write_manifest(manifest, [("609_s001", 1)])
            make_video(clips / "609_s001.mp4", duration=1.1)

            report = module.validate_clips(
                manifest,
                clips,
                expected_width=320,
                expected_height=180,
                duration_tolerance=0.25,
            )

            self.assertTrue(report["ready"])
            self.assertEqual(report["totals"]["valid"], 1)
            self.assertGreater(report["clips"][0]["bytes"], 0)
            self.assertEqual(len(report["clips"][0]["sha256"]), 64)

    def test_cli_entrypoint_imports_project_modules(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "video_A.csv"
            write_manifest(manifest, [("609_s001", 5)])
            report_path = root / "report.json"
            result = subprocess.run(
                [
                    sys.executable,
                    str(Path("scripts/validate_video_clips.py").resolve()),
                    "--manifest",
                    str(manifest),
                    "--clip-dir",
                    str(root / "clips"),
                    "--report",
                    str(report_path),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )

            self.assertEqual(result.returncode, 2, result.stderr)
            persisted = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(persisted["totals"]["missing"], 1)


if __name__ == "__main__":
    unittest.main()

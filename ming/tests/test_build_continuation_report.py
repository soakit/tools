from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from scripts import build_continuation_report as module


class BuildContinuationReportTests(unittest.TestCase):
    def test_summary_requires_every_episode_and_media_check(self) -> None:
        episodes = [
            {
                "episode": 621,
                "duration_seconds": 482.74,
                "expected_duration_seconds": 482.74,
                "duration_ok": True,
                "media_ok": True,
                "qa_sheet": "reference_381/_621_render_sheet.jpg",
                "storyboard_count": 18,
                "path_exists": True,
                "qa_sheet_exists": True,
            },
            {
                "episode": 622,
                "duration_seconds": 410.1,
                "expected_duration_seconds": 410.06,
                "duration_ok": False,
                "media_ok": False,
                "qa_sheet": "reference_381/_622_render_sheet.jpg",
                "storyboard_count": 15,
                "path_exists": True,
                "qa_sheet_exists": True,
            },
        ]

        summary = module.summarize_episodes(episodes)

        self.assertEqual(summary["episode_count"], 2)
        self.assertFalse(summary["all_media_ok"])
        self.assertFalse(summary["all_duration_ok"])
        self.assertFalse(summary["all_artifacts_present"])
        self.assertFalse(summary["release_ready"])

    def test_summary_totals_storyboards_and_duration(self) -> None:
        episodes = [
            {
                "episode": 621,
                "duration_seconds": 482.74,
                "duration_ok": True,
                "media_ok": True,
                "qa_sheet": "sheet.jpg",
                "storyboard_count": 18,
                "path_exists": True,
                "qa_sheet_exists": True,
            },
            {
                "episode": 622,
                "duration_seconds": 410.06,
                "duration_ok": True,
                "media_ok": True,
                "qa_sheet": "sheet.jpg",
                "storyboard_count": 15,
                "path_exists": True,
                "qa_sheet_exists": True,
            },
        ]

        summary = module.summarize_episodes(episodes)

        self.assertEqual(summary["total_storyboards"], 33)
        self.assertAlmostEqual(summary["total_duration_seconds"], 892.8, places=2)
        self.assertTrue(summary["release_ready"])

    def test_final_qa_sheet_is_1920px_wide(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            frames = []
            for episode in (621, 622):
                path = root / f"_{episode}.jpg"
                Image.new("RGB", (1920, 720), "#445566").save(path)
                frames.append((episode, path))
            output = root / "final.jpg"
            module.compose_qa_contact_sheet(frames, output)
            with Image.open(output) as image:
                self.assertEqual(image.size[0], 1920)
                self.assertEqual(image.format, "JPEG")

    def test_script_can_be_invoked_directly(self) -> None:
        result = subprocess.run(
            [sys.executable, "scripts/build_continuation_report.py", "--help"],
            cwd=Path(__file__).resolve().parents[1],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_board_report_uses_csv_ids_without_rendered_jpegs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "第621集_v3.csv"
            path.write_text(
                "start_sec,end_sec,asset,scene,note\n"
                "0,16,621_board_001.jpg,field,first\n"
                "16,32,621_board_002.jpg,interior,second\n",
                encoding="utf-8",
            )
            with mock.patch.object(module, "EPISODES", (621,)), mock.patch.object(
                module.build_continued_storyboards,
                "storyboard_output_path",
                return_value=path,
            ):
                report = module.board_asset_report()

        self.assertEqual(report["count"], 2)
        self.assertTrue(report["all_present"])
        self.assertTrue(report["all_unique"])
        self.assertTrue(report["all_episode_scoped"])
        self.assertFalse(report["rendered_jpegs_required"])


if __name__ == "__main__":
    unittest.main()

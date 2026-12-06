import json
import tempfile
import unittest
from pathlib import Path


class SyncProgressV3Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from scripts import sync_production_progress_v3 as module

        cls.module = module

    def test_failed_generation_is_reported_as_blocked_api(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "_plan_report.json").write_text(
                json.dumps(
                    {
                        "pipeline_version": 3,
                        "keyframes": 60,
                        "pilot": 3,
                        "video_C": 25,
                        "shots": 75,
                    }
                ),
                encoding="utf-8",
            )
            state = root / "keyframes" / "_generation_state.jsonl"
            state.parent.mkdir(parents=True)
            state.write_text(
                json.dumps(
                    {
                        "status": "failed",
                        "name": "18_scene",
                        "error": "HTTP 502",
                        "retryable": True,
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            report = self.module.sync_progress(
                root,
                updated_at="2026-12-03T20:00:00+08:00",
            )

            self.assertEqual(report["phase"], "blocked_api")
            self.assertEqual(report["keyframes"]["failed"], 1)
            self.assertIn("HTTP 502", report["blocked_reason"])
            self.assertTrue((root / "PROGRESS.json").is_file())
            self.assertTrue((root / "PROGRESS.md").is_file())

    def test_existing_generation_success_is_counted_without_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "_plan_report.json").write_text(
                json.dumps(
                    {
                        "pipeline_version": 3,
                        "keyframes": 60,
                        "pilot": 3,
                        "video_C": 25,
                        "shots": 75,
                    }
                ),
                encoding="utf-8",
            )
            state = root / "keyframes" / "_generation_state.jsonl"
            state.parent.mkdir(parents=True)
            state.write_text(
                json.dumps({"status": "failed", "name": "18_scene", "error": "old failure"})
                + "\n"
                + json.dumps({"status": "success", "name": "18_scene"})
                + "\n",
                encoding="utf-8",
            )
            report = self.module.sync_progress(root)
            self.assertEqual(report["keyframes"]["generated"], 1)
            self.assertEqual(report["keyframes"]["failed"], 0)

    def test_quota_exhaustion_blocks_partial_generation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "_plan_report.json").write_text(
                json.dumps(
                    {
                        "pipeline_version": 3,
                        "keyframes": 60,
                        "pilot": 3,
                        "video_C": 25,
                        "shots": 75,
                    }
                ),
                encoding="utf-8",
            )
            state = root / "keyframes" / "_generation_state.jsonl"
            state.parent.mkdir(parents=True)
            state.write_text(
                json.dumps({"status": "success", "name": "42_scene"})
                + "\n"
                + json.dumps(
                    {
                        "status": "failed",
                        "name": "43_scene",
                        "error": "Muse quota exhausted",
                        "retryable": False,
                        "error_code": "quota_exhausted",
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            report = self.module.sync_progress(root)

            self.assertEqual(report["phase"], "blocked_api")
            self.assertEqual(report["keyframes"]["generated"], 1)
            self.assertEqual(report["keyframes"]["failed"], 1)
            self.assertIn("Muse quota exhausted", report["blocked_reason"])


if __name__ == "__main__":
    unittest.main()

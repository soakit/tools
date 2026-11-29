from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts import sync_production_progress as module


class SyncProductionProgressTests(unittest.TestCase):
    def test_video_state_is_aggregated_and_persisted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            api_dir = root / "video_api" / "A"
            api_dir.mkdir(parents=True)
            (root / "PROGRESS.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "episode": 609,
                        "phase": "awaiting_video_session",
                        "blocked": True,
                        "blocker": "cookie missing",
                        "video_jobs": {"submitted": 0, "done": 0, "failed": 0},
                        "next_actions": ["old action"],
                        "known_issue_413": {
                            "endpoint": "http://127.0.0.1:57321/v1/responses",
                            "root_cause": "historical inline image data URL",
                            "project_api_related": False,
                        },
                    }
                ),
                encoding="utf-8",
            )
            (api_dir / "_video_state.json").write_text(
                json.dumps(
                    {
                        "609_s001": {
                            "task": "609_s001",
                            "job_id": "job-1",
                            "status": "done",
                            "downloaded_video": "video_api/A/609_s001.mp4",
                        },
                        "609_s002": {
                            "task": "609_s002",
                            "job_id": "job-2",
                            "status": "generating",
                        },
                    }
                ),
                encoding="utf-8",
            )

            result = module.sync_progress(
                root,
                updated_at="2026-11-29T13:00:00+08:00",
            )

            self.assertEqual(result["phase"], "video_generation")
            self.assertFalse(result["blocked"])
            self.assertIsNone(result["blocker"])
            self.assertEqual(
                result["video_jobs"],
                {"submitted": 2, "done": 1, "active": 1, "failed": 0},
            )
            persisted = json.loads((root / "PROGRESS.json").read_text(encoding="utf-8"))
            self.assertEqual(persisted["video_jobs"]["done"], 1)
            markdown = (root / "PROGRESS.md").read_text(encoding="utf-8")
            self.assertIn("1/2", markdown)
            self.assertIn("609_s002", markdown)
            self.assertIn("historical inline image data URL", markdown)
            self.assertIn("not project API", markdown)

    def test_completed_assembly_reports_are_persisted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            api_dir = root / "video_api" / "A"
            api_dir.mkdir(parents=True)
            (root / "PROGRESS.json").write_text(
                json.dumps({"schema_version": 1, "episode": 609}),
                encoding="utf-8",
            )
            (root / "video_A.csv").write_text(
                "name,prompt,duration,size,ref_image\nshot,prompt,5,1920x1080,ref.png\n",
                encoding="utf-8",
            )
            (api_dir / "_video_state.json").write_text(
                json.dumps(
                    {
                        "shot": {
                            "task": "shot",
                            "job_id": "job-1",
                            "status": "done",
                        }
                    }
                ),
                encoding="utf-8",
            )
            for version in ("A", "B", "C"):
                assembly_dir = root / "assembly" / version
                assembly_dir.mkdir(parents=True)
                (assembly_dir / "_assembly_report.json").write_text(
                    json.dumps(
                        {
                            "status": "complete",
                            "output": f"final/episode_{version}.mp4",
                            "duration_sec": 460.2,
                            "width": 1920,
                            "height": 1080,
                            "fps": 30,
                            "video_codec": "h264",
                            "audio_codec": "aac",
                        }
                    ),
                    encoding="utf-8",
                )
            final_dir = root / "final"
            final_dir.mkdir()
            (final_dir / "_final_validation.json").write_text(
                json.dumps({"ready": True, "versions": {}}),
                encoding="utf-8",
            )

            result = module.sync_progress(root)

            self.assertEqual(result["phase"], "production_complete")
            self.assertTrue(result["assembly"]["started"])
            self.assertEqual(result["assembly"]["A"]["video_codec"], "h264")
            self.assertEqual(result["assembly"]["C"]["fps"], 30)
            self.assertEqual(result["next_actions"], [])

    def test_blocked_reason_overrides_generation_phase(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "PROGRESS.json").write_text(
                json.dumps({"schema_version": 1, "episode": 609}),
                encoding="utf-8",
            )

            result = module.sync_progress(
                root,
                updated_at="2026-11-29T14:00:00+08:00",
                blocked_reason="video session logged out",
            )

            self.assertEqual(result["phase"], "awaiting_fresh_video_session")
            self.assertTrue(result["blocked"])
            self.assertEqual(result["blocker"], "video session logged out")


if __name__ == "__main__":
    unittest.main()

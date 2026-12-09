from __future__ import annotations

import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts import build_609_v4_issue_repair as module


class IssueRepairManifestTests(unittest.TestCase):
    def test_builds_exactly_ten_targeted_rows_and_preserves_source_metadata(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.csv"
            output = root / "repair.csv"
            rows = [
                {
                    "name": shot_id,
                    "prompt": f"base prompt for {shot_id}",
                    "duration": "10",
                    "size": "1920x1080",
                    "ref_image": "keyframes/scene.png",
                }
                for shot_id in module.ISSUE_ACTIONS
            ]
            with source.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)

            report = module.build_repair_manifest(source, output)

            self.assertEqual(report["count"], 10)
            self.assertEqual(len(report["shot_ids"]), 10)
            with output.open(encoding="utf-8-sig", newline="") as handle:
                repaired = list(csv.DictReader(handle))
            self.assertEqual(len(repaired), 10)
            for row in repaired:
                self.assertIn(
                    module.ISSUE_ACTIONS[row["name"]],
                    row["prompt"],
                )
                self.assertEqual(row["ref_image"], "keyframes/scene.png")

    def test_rejects_missing_repair_shot(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.csv"
            source.write_text(
                "name,prompt\n609_s004,base\n",
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "missing repair shots"):
                module.build_repair_manifest(source, root / "repair.csv")

    def test_replaces_conflicting_old_action_before_appending_repair(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.csv"
            output = root / "repair.csv"
            rows = [
                {
                    "name": shot_id,
                    "prompt": (
                        "base prompt "
                        + (
                            "雪粒横飞，远处烽烟升起，曾铣抬手示意；"
                            "镜头缓慢横移展露边堡纵深。"
                            if shot_id == "609_s008"
                            else ""
                        )
                    ),
                    "duration": "10",
                    "size": "1920x1080",
                    "ref_image": "keyframes/scene.png",
                }
                for shot_id in module.ISSUE_ACTIONS
            ]
            with source.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)

            module.build_repair_manifest(source, output)

            with output.open(encoding="utf-8-sig", newline="") as handle:
                repaired = {
                    row["name"]: row["prompt"] for row in csv.DictReader(handle)
                }
            self.assertNotIn("远处烽烟升起", repaired["609_s008"])
            self.assertIn("绝对不出现烽烟", repaired["609_s008"])


class IssueRepairClipTests(unittest.TestCase):
    def test_verification_accepts_clip_inside_timeline_retime_limit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shots = root / "shots.csv"
            shots.write_text(
                "shot_id,duration_sec\n609_s004,5.0\n",
                encoding="utf-8",
            )
            clip_dir = root / "clips"
            clip_dir.mkdir()
            for shot_id in module.ISSUE_ACTIONS:
                (clip_dir / f"{shot_id}.mp4").write_bytes(b"video")
            (clip_dir / "609_s004.mp4").write_bytes(b"video")
            durations = {
                shot_id: {
                    "format": {
                        "duration": "5.0" if shot_id == "609_s004" else "9.5"
                    }
                }
                for shot_id in module.ISSUE_ACTIONS
            }
            shots.write_text(
                "shot_id,duration_sec\n"
                + "\n".join(
                    f"{shot_id},5.0" for shot_id in sorted(module.ISSUE_ACTIONS)
                )
                + "\n",
                encoding="utf-8",
            )

            report = module.verify_repair_clips(
                root,
                clip_dir,
                media_probe=lambda path: durations[path.stem],
            )

            self.assertTrue(report["ready"])
            self.assertEqual(report["valid"], 10)
            self.assertEqual(report["failures"], [])

    def test_verification_rejects_bad_clip_without_writing_to_pool(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shots = root / "shots.csv"
            shots.write_text(
                "shot_id,duration_sec\n609_s004,5.0\n",
                encoding="utf-8",
            )
            clip_dir = root / "clips"
            clip_dir.mkdir()
            (clip_dir / "609_s004.mp4").write_bytes(b"video")

            report = module.verify_repair_clips(
                root,
                clip_dir,
                shot_ids=["609_s004"],
                media_probe=lambda _: {"format": {"duration": "4.0"}},
            )

            self.assertFalse(report["ready"])
            self.assertTrue(
                any("more than 10% shorter" in value for value in report["failures"])
            )
            self.assertFalse((root / "video_api" / "A" / "609_s004.mp4").exists())

    def test_verification_records_ffprobe_runtime_errors(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shots = root / "shots.csv"
            shots.write_text(
                "shot_id,duration_sec\n609_s004,5.0\n",
                encoding="utf-8",
            )
            clip_dir = root / "clips"
            clip_dir.mkdir()
            (clip_dir / "609_s004.mp4").write_bytes(b"broken")

            def broken_probe(_: Path) -> dict[str, object]:
                raise RuntimeError("moov atom not found")

            report = module.verify_repair_clips(
                root,
                clip_dir,
                shot_ids=["609_s004"],
                media_probe=broken_probe,
            )

            self.assertFalse(report["ready"])
            self.assertTrue(
                any("unreadable duration" in value for value in report["failures"])
            )

    def test_report_is_valid_json(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shots = root / "shots.csv"
            shots.write_text(
                "shot_id,duration_sec\n609_s004,5.0\n",
                encoding="utf-8",
            )
            clip_dir = root / "clips"
            clip_dir.mkdir()
            (clip_dir / "609_s004.mp4").write_bytes(b"video")

            module.verify_repair_clips(
                root,
                clip_dir,
                shot_ids=["609_s004"],
                media_probe=lambda _: {"format": {"duration": "5.0"}},
            )

            report = json.loads(
                (clip_dir / "_clip_verification.json").read_text(encoding="utf-8")
            )
            self.assertTrue(report["ready"])

    def test_merge_state_replaces_only_hash_bound_approved_repairs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip_dir = root / "clips"
            clip_dir.mkdir()
            source_state = {
                "609_s001": {
                    "task": "609_s001",
                    "status": "done",
                    "identity_qa": {"status": "approved", "issues": []},
                }
            }
            repair_state: dict[str, object] = {}
            for shot_id in module.ISSUE_ACTIONS:
                clip = clip_dir / f"{shot_id}.mp4"
                clip.write_bytes(shot_id.encode("ascii"))
                repair_state[shot_id] = {
                    "task": shot_id,
                    "status": "done",
                    "output": str(clip),
                    "downloaded_sha256": hashlib.sha256(
                        shot_id.encode("ascii")
                    ).hexdigest(),
                    "identity_qa": {"status": "approved", "issues": []},
                }
            source_path = root / "source.json"
            repair_path = root / "repair.json"
            output_path = root / "merged.json"
            source_path.write_text(json.dumps(source_state), encoding="utf-8")
            repair_path.write_text(json.dumps(repair_state), encoding="utf-8")

            report = module.merge_repair_state(
                source_path,
                repair_path,
                output_path,
                target_clip_dir=clip_dir,
            )

            merged = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(report["count"], 10)
            self.assertIn("609_s001", merged)
            self.assertEqual(merged["609_s059"]["task"], "609_s059")
            self.assertEqual(
                merged["609_s059"]["output"],
                str(clip_dir / "609_s059.mp4"),
            )

    def test_merge_state_rejects_unapproved_repair(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_path = root / "source.json"
            repair_path = root / "repair.json"
            source_path.write_text("{}", encoding="utf-8")
            repair_path.write_text(
                json.dumps(
                    {
                        "609_s004": {
                            "status": "done",
                            "identity_qa": {
                                "status": "review_required",
                                "issues": ["identity_detection_limited"],
                            },
                        }
                    }
                ),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "not approved"):
                module.merge_repair_state(
                    source_path,
                    repair_path,
                    root / "merged.json",
                )

    def test_merge_state_can_replace_a_targeted_subset(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "609_s004.mp4"
            clip.write_bytes(b"new")
            source_path = root / "source.json"
            repair_path = root / "repair.json"
            output_path = root / "merged.json"
            source_path.write_text(
                json.dumps(
                    {
                        "609_s004": {"task": "609_s004", "status": "old"},
                        "609_s005": {"task": "609_s005", "status": "keep"},
                    }
                ),
                encoding="utf-8",
            )
            repair_path.write_text(
                json.dumps(
                    {
                        "609_s004": {
                            "task": "609_s004",
                            "status": "done",
                            "output": str(clip),
                            "downloaded_sha256": hashlib.sha256(b"new").hexdigest(),
                            "identity_qa": {
                                "status": "approved",
                                "issues": [],
                            },
                        }
                    }
                ),
                encoding="utf-8",
            )

            report = module.merge_repair_state(
                source_path,
                repair_path,
                output_path,
                shot_ids=["609_s004"],
            )

            merged = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(report["replaced"], ["609_s004"])
            self.assertEqual(merged["609_s004"]["status"], "done")
            self.assertEqual(merged["609_s005"]["status"], "keep")


if __name__ == "__main__":
    unittest.main()

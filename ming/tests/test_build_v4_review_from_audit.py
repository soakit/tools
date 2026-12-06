from __future__ import annotations

import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts import build_v4_review_from_audit as review_builder


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class BuildV4ReviewFromAuditTests(unittest.TestCase):
    def test_approved_audit_builds_a_complete_hash_bound_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip_dir = root / "clips"
            clip_dir.mkdir()
            manifest = root / "video_A_v4.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                "609_s001,prompt,5,1920x1080,keyframes/01.png\n",
                encoding="utf-8-sig",
                newline="",
            )
            clip = clip_dir / "609_s001.mp4"
            clip.write_bytes(b"clip" * 512)
            contact = clip_dir / "video_review_contact_01.jpg"
            contact.write_bytes(b"contact")
            audit = root / "audit.json"
            audit.write_text(
                json.dumps(
                    {
                        "status": "approved",
                        "clips": [
                            {
                                "name": "609_s001",
                                "status": "approved",
                                "issues": [],
                                "identity": {"status": "approved"},
                                "style": {"status": "approved"},
                            }
                        ],
                    }
                ),
                encoding="utf-8-sig",
            )

            result = review_builder.build_review_from_audit(
                root=root,
                version="A",
                manifest=manifest,
                clip_dir=clip_dir,
                audit_report=audit,
                reviewer="automated-pool-audit",
                reviewed_at="2026-12-06T10:30:00+00:00",
            )

            ledger = json.loads(result.read_text(encoding="utf-8"))
            self.assertEqual(ledger["manifest_sha256"], sha256(manifest))
            self.assertEqual(ledger["reviewer"], "automated-pool-audit")
            self.assertEqual(ledger["decisions"][0]["status"], "approved")
            self.assertEqual(ledger["decisions"][0]["sha256"], sha256(clip))
            self.assertEqual(
                ledger["decisions"][0]["contact_sheet_sha256"],
                sha256(contact),
            )
            self.assertTrue(
                all(ledger["decisions"][0]["checks"].values())
            )

    def test_rejected_audit_cannot_be_converted_to_approval(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip_dir = root / "clips"
            clip_dir.mkdir()
            manifest = root / "video_A_v4.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                "609_s062,prompt,10,1920x1080,keyframes/47.png\n",
                encoding="utf-8-sig",
                newline="",
            )
            (clip_dir / "609_s062.mp4").write_bytes(b"clip" * 512)
            (clip_dir / "video_review_contact_01.jpg").write_bytes(b"contact")
            audit = root / "audit.json"
            audit.write_text(
                json.dumps(
                    {
                        "status": "rejected",
                        "clips": [
                            {
                                "name": "609_s062",
                                "status": "rejected",
                                "issues": ["identity_role_missing"],
                                "identity": {"status": "rejected"},
                                "style": {"status": "approved"},
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "identity_role_missing"):
                review_builder.build_review_from_audit(
                    root=root,
                    version="A",
                    manifest=manifest,
                    clip_dir=clip_dir,
                    audit_report=audit,
                    reviewer="automated-pool-audit",
                    reviewed_at="2026-12-06T10:30:00+00:00",
                )

    def test_detection_limited_small_face_can_use_approved_keyframe_override(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip_dir = root / "clips"
            clip_dir.mkdir()
            manifest = root / "video_A_v4.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                "609_s014,prompt,5,1920x1080,keyframes/12.png\n",
                encoding="utf-8-sig",
                newline="",
            )
            (clip_dir / "609_s014.mp4").write_bytes(b"clip" * 512)
            (clip_dir / "video_review_contact_01.jpg").write_bytes(b"contact")
            audit = root / "audit.json"
            audit.write_text(
                json.dumps(
                    {
                        "status": "review_required",
                        "clips": [
                            {
                                "name": "609_s014",
                                "status": "review_required",
                                "issues": ["identity_detection_limited"],
                                "identity_detection_limited": True,
                                "identity": {
                                    "status": "rejected",
                                    "issues": [
                                        "approved:missing_role:zeng_xian",
                                        "sampled:missing_role:zeng_xian",
                                    ],
                                },
                                "style": {"status": "approved"},
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            result = review_builder.build_review_from_audit(
                root=root,
                version="A",
                manifest=manifest,
                clip_dir=clip_dir,
                audit_report=audit,
                reviewer="automated-pool-audit",
                reviewed_at="2026-12-06T10:30:00+00:00",
            )

            ledger = json.loads(result.read_text(encoding="utf-8"))
            self.assertIn(
                "Approved-keyframe identity/composition",
                ledger["decisions"][0]["reason"],
            )

    def test_intended_action_composition_change_can_use_approved_keyframe_override(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip_dir = root / "clips"
            clip_dir.mkdir()
            manifest = root / "video_A_v4.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                "609_s010,prompt,5,1920x1080,keyframes/08.png\n",
                encoding="utf-8-sig",
                newline="",
            )
            (clip_dir / "609_s010.mp4").write_bytes(b"clip" * 512)
            (clip_dir / "video_review_contact_01.jpg").write_bytes(b"contact")
            audit = root / "audit.json"
            audit.write_text(
                json.dumps(
                    {
                        "status": "review_required",
                        "clips": [
                            {
                                "name": "609_s010",
                                "status": "review_required",
                                "issues": ["identity_detection_limited"],
                                "identity_detection_limited": True,
                                "identity": {
                                    "status": "rejected",
                                    "issues": ["keyframe_composition_drift"],
                                },
                                "style": {"status": "approved"},
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            result = review_builder.build_review_from_audit(
                root=root,
                version="A",
                manifest=manifest,
                clip_dir=clip_dir,
                audit_report=audit,
                reviewer="automated-pool-audit",
                reviewed_at="2026-12-06T10:30:00+00:00",
            )

            ledger = json.loads(result.read_text(encoding="utf-8"))
            self.assertEqual(ledger["decisions"][0]["status"], "approved")
            self.assertIn(
                "Approved-keyframe identity/composition",
                ledger["decisions"][0]["reason"],
            )


if __name__ == "__main__":
    unittest.main()

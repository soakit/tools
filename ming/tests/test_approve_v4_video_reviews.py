from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image
from scripts import approve_v4_video_reviews as module


class ApproveV4VideoReviewsTests(unittest.TestCase):
    def _fixture(self, root: Path) -> tuple[Path, Path, dict, dict]:
        manifest = root / "video_C_v4.csv"
        manifest.write_text(
            "name,prompt,duration,size,ref_image\n"
            "609_s001,prompt,5,1920x1080,keyframes/01.png\n",
            encoding="utf-8-sig",
        )
        clip_dir = root / "video_api" / "C"
        clip_dir.mkdir(parents=True)
        clip = clip_dir / "609_s001.mp4"
        clip.write_bytes(b"clip-v1")
        contact = clip_dir / "video_review_contact_01.jpg"
        contact.write_bytes(b"contact-sheet")
        clip_hash = module._sha256(clip)
        contact_hash = module._sha256(contact)
        checks = {key: True for key in module.REQUIRED_REVIEW_CHECKS}
        decision = {
            "name": "609_s001",
            "status": "approved",
            "sha256": clip_hash,
            "contact_sheet": contact.name,
            "contact_sheet_sha256": contact_hash,
            "checks": checks,
            "reason": "full-resolution review approved",
        }
        review = {
            "schema_version": 4,
            "version": "C",
            "manifest_sha256": module._sha256(manifest),
            "reviewer": "human-reviewer",
            "reviewed_at": "2026-12-06T00:00:00+00:00",
            "decisions": [decision],
        }
        return manifest, clip_dir, review, decision

    def test_template_is_pending_and_cannot_be_approved(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest, clip_dir, _, _ = self._fixture(root)
            template = module.write_review_template(
                root=root,
                version="C",
                manifest=manifest,
                clip_dir=clip_dir,
            )

            review = json.loads(template.read_text(encoding="utf-8"))
            self.assertEqual(review["decisions"][0]["status"], "pending")
            with self.assertRaisesRegex(ValueError, "pending"):
                module.approve_reviews(
                    root=root,
                    version="C",
                    manifest=manifest,
                    clip_dir=clip_dir,
                    review_file=template,
                )

    def test_valid_review_binds_current_clip_and_contact_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest, clip_dir, review, _ = self._fixture(root)
            review_file = root / "review.json"
            review_file.write_text(
                json.dumps(review, ensure_ascii=False),
                encoding="utf-8",
            )

            report = module.approve_reviews(
                root=root,
                version="C",
                manifest=manifest,
                clip_dir=clip_dir,
                review_file=review_file,
            )

            self.assertEqual(report["status"], "approved")
            state = json.loads(
                (clip_dir / "_video_state.json").read_text(encoding="utf-8")
            )
            self.assertEqual(state["609_s001"]["status"], "done")
            self.assertEqual(
                state["609_s001"]["identity_qa"]["status"],
                "approved",
            )
            self.assertEqual(
                state["609_s001"]["identity_qa"]["source"],
                "hash_bound_review_v4",
            )
            self.assertEqual(len(state["609_s001"]["identity_qa"]["samples"]), 9)

    def test_partial_review_merges_without_dropping_existing_state(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest, clip_dir, review, _ = self._fixture(root)
            existing_state = {
                "609_s999": {
                    "task": "609_s999",
                    "status": "done",
                    "output": "video_api/C/609_s999.mp4",
                    "downloaded_sha256": "a" * 64,
                    "identity_qa": {
                        "status": "approved",
                        "fractions": [0.1, 0.5, 0.9],
                        "checks": {
                            key: True for key in module.REQUIRED_REVIEW_CHECKS
                        },
                        "reason": "existing approved scene",
                        "contact_sheet": "old-contact.jpg",
                        "contact_sheet_sha256": "b" * 64,
                    },
                }
            }
            (clip_dir / "_video_state.json").write_text(
                json.dumps(existing_state),
                encoding="utf-8",
            )
            review_file = root / "review.json"
            review_file.write_text(
                json.dumps(review, ensure_ascii=False),
                encoding="utf-8",
            )

            report = module.approve_reviews(
                root=root,
                version="C",
                manifest=manifest,
                clip_dir=clip_dir,
                review_file=review_file,
                merge_existing=True,
            )

            state = json.loads(
                (clip_dir / "_video_state.json").read_text(encoding="utf-8")
            )
            merged_review = json.loads(
                (clip_dir / "video_visual_review.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(set(state), {"609_s001", "609_s999"})
            self.assertEqual(
                {scene["name"] for scene in merged_review["scenes"]},
                {"609_s001", "609_s999"},
            )
            self.assertIn("old-contact.jpg", merged_review["source_contacts"])
            self.assertEqual(report["this_run"], 1)
            self.assertEqual(report["preserved"], 1)

    def test_stale_clip_hash_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest, clip_dir, review, _ = self._fixture(root)
            (clip_dir / "609_s001.mp4").write_bytes(b"clip-v2")
            review_file = root / "review.json"
            review_file.write_text(json.dumps(review), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                module.approve_reviews(
                    root=root,
                    version="C",
                    manifest=manifest,
                    clip_dir=clip_dir,
                    review_file=review_file,
                )

    def test_review_requires_every_style_and_identity_check(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest, clip_dir, review, decision = self._fixture(root)
            decision["checks"].pop("no_modern_tv_face")
            review_file = root / "review.json"
            review_file.write_text(json.dumps(review), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "no_modern_tv_face"):
                module.approve_reviews(
                    root=root,
                    version="C",
                    manifest=manifest,
                    clip_dir=clip_dir,
                    review_file=review_file,
                )

    def test_review_requires_the_current_manifest_hash(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest, clip_dir, review, _ = self._fixture(root)
            review.pop("manifest_sha256")
            review_file = root / "review.json"
            review_file.write_text(json.dumps(review), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "manifest SHA-256"):
                module.approve_reviews(
                    root=root,
                    version="C",
                    manifest=manifest,
                    clip_dir=clip_dir,
                    review_file=review_file,
                )

    def test_contact_plan_uses_nine_frames_plus_keyframe(self) -> None:
        self.assertEqual(
            module.REVIEW_FRACTIONS,
            (0.01, 0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875, 0.99),
        )
        self.assertEqual(module.CLIPS_PER_CONTACT_SHEET, 8)

    def test_contact_builder_is_dynamic_and_includes_keyframe_tile(self) -> None:
        from scripts import build_video_review_contacts

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            keyframes = root / "keyframes"
            clip_dir = root / "video_api" / "A"
            keyframes.mkdir()
            clip_dir.mkdir(parents=True)
            Image.new("RGB", (320, 180), "#224466").save(
                keyframes / "01_scene.png"
            )
            rows = []
            for index in range(1, 10):
                name = f"609_s{index:03d}"
                clip = clip_dir / f"{name}.mp4"
                clip.write_bytes(b"clip")
                rows.append(
                    {
                        "name": name,
                        "ref_image": "keyframes/01_scene.png",
                    }
                )
            manifest = root / "video_A_v4.csv"
            with manifest.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=["name", "ref_image"])
                writer.writeheader()
                writer.writerows(rows)

            with mock.patch.object(
                build_video_review_contacts,
                "_extract_video_frame",
                side_effect=lambda clip, fraction, output: (
                    output.parent.mkdir(parents=True, exist_ok=True),
                    Image.new("RGB", (320, 180), "#884422").save(output),
                    output,
                )[-1],
            ):
                outputs = build_video_review_contacts.build_contact_sheets(
                    root=root,
                    version="A",
                    manifest=manifest,
                    clip_dir=clip_dir,
                    keyframe_dir=keyframes,
                )

            self.assertEqual(len(outputs), 2)
            self.assertEqual(outputs[0].name, "video_review_contact_01.jpg")
            self.assertTrue(outputs[0].is_file())


if __name__ == "__main__":
    unittest.main()

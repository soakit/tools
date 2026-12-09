from __future__ import annotations

import tempfile
import unittest
import hashlib
from pathlib import Path

from scripts import audit_v4_video_pool as audit
from scripts.generate_videos import VideoTask


def valid_media(duration: str = "10.200000"):
    return lambda _path: {
        "format": {"duration": duration},
        "streams": [
            {
                "codec_type": "video",
                "width": 1920,
                "height": 1080,
                "avg_frame_rate": "30/1",
            }
        ],
    }


class VideoPoolAuditTests(unittest.TestCase):
    def test_style_frames_are_filtered_to_the_current_clip_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "609_s014.mp4"
            clip.write_bytes(b"current")
            current_hash = hashlib.sha256(clip.read_bytes()).hexdigest()[:12]
            current = root / f"609_s014_{current_hash}_0500.jpg"
            stale = root / "609_s014_deadbeef1234_0500.jpg"
            current.write_bytes(b"current frame")
            stale.write_bytes(b"stale frame")

            frames = audit.current_review_frames(
                root,
                clip,
                "609_s014",
            )

            self.assertEqual(frames, [current])

    def test_missing_style_frames_are_extracted_for_the_current_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "609_s069.mp4"
            clip.write_bytes(b"current")
            keyframe = root / "55.png"
            keyframe.write_bytes(b"keyframe")
            task = VideoTask(
                "609_s069",
                "prompt",
                10,
                "1920x1080",
                keyframe,
                clip,
            )
            frame_dir = root / "review_frames"
            current_hash = hashlib.sha256(clip.read_bytes()).hexdigest()[:12]
            calls = []

            def extract(
                actual_clip: Path,
                actual_keyframe: Path,
                actual_dir: Path,
            ) -> list[Path]:
                calls.append((actual_clip, actual_keyframe, actual_dir))
                actual_dir.mkdir(parents=True, exist_ok=True)
                outputs = []
                for index in range(9):
                    output = actual_dir / (
                        f"609_s069_{current_hash}_{index:04d}.jpg"
                    )
                    output.write_bytes(b"frame")
                    outputs.append(output)
                return [actual_keyframe, *outputs]

            frames = audit.ensure_review_frames(
                frame_dir,
                task,
                extractor=extract,
            )

            self.assertEqual(len(frames), 9)
            self.assertEqual(calls, [(clip, keyframe, frame_dir)])

    def test_style_margin_summary_rejects_a_modern_tv_drift(self) -> None:
        result = audit.summarize_style_margins(
            [0.012, -0.004, 0.006],
            minimum_mean=0.015,
        )

        self.assertEqual(result["status"], "rejected")
        self.assertIn("modern_tv_face_style_margin", result["issues"])
        self.assertAlmostEqual(result["mean_margin"], 0.0046666667, places=7)

    def test_style_margin_summary_accepts_uniform_traditional_style(self) -> None:
        result = audit.summarize_style_margins(
            [0.031, 0.028, 0.034],
            minimum_mean=0.015,
        )

        self.assertEqual(result["status"], "approved")
        self.assertEqual(result["issues"], [])

    def test_style_margin_summary_rejects_repeated_modern_style_outliers(
        self,
    ) -> None:
        result = audit.summarize_style_margins(
            [0.009, 0.011, 0.010, 0.012, 0.008, 0.011, 0.010, -0.014, -0.022],
            minimum_mean=0.005,
            maximum_negative_fraction=0.15,
        )

        self.assertEqual(result["status"], "rejected")
        self.assertIn("modern_tv_style_outlier", result["issues"])

    def test_short_clip_is_rejected_before_identity_qa_can_approve_it(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "609_s054.mp4"
            clip.write_bytes(b"video" * 512)
            task = VideoTask(
                "609_s054",
                "prompt",
                10,
                "1920x1080",
                root / "40.png",
                clip,
            )

            report = audit.audit_pool(
                [task],
                lambda _task, _path: self.fail("identity QA must not run"),
                media_probe=valid_media("3.351298"),
            )

            self.assertEqual(report["status"], "rejected")
            self.assertEqual(report["clips"][0]["status"], "rejected")
            self.assertIn("duration", " ".join(report["clips"][0]["issues"]))

    def test_approved_identity_and_long_enough_clip_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "609_s001.mp4"
            clip.write_bytes(b"video" * 512)
            task = VideoTask(
                "609_s001",
                "prompt",
                10,
                "1920x1080",
                root / "01.png",
                clip,
            )

            report = audit.audit_pool(
                [task],
                lambda _task, _path: {
                    "status": "approved",
                    "issues": [],
                    "samples": [],
                },
                media_probe=valid_media(),
            )

            self.assertEqual(report["status"], "approved")
            self.assertEqual(report["summary"]["approved"], 1)

    def test_duplicate_output_hashes_are_rejected_across_shots(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "609_s001.mp4"
            second = root / "609_s002.mp4"
            payload = b"same video payload" * 512
            first.write_bytes(payload)
            second.write_bytes(payload)
            tasks = [
                VideoTask(
                    shot_id,
                    "prompt",
                    10,
                    "1920x1080",
                    root / f"{shot_id}.png",
                    root / f"{shot_id}.mp4",
                )
                for shot_id in ("609_s001", "609_s002")
            ]

            report = audit.audit_pool(
                tasks,
                lambda _task, _path: {
                    "status": "approved",
                    "issues": [],
                    "samples": [],
                },
                media_probe=lambda _path: {
                    "format": {"duration": "10.200000"},
                    "streams": [
                        {
                            "codec_type": "video",
                            "width": 1920,
                            "height": 1080,
                            "avg_frame_rate": "30/1",
                        }
                    ],
                },
            )

            self.assertEqual(report["status"], "rejected")
            self.assertEqual(
                [clip["status"] for clip in report["clips"]],
                ["rejected", "rejected"],
            )
            self.assertIn(
                "duplicate_output_sha256",
                " ".join(report["clips"][0]["issues"]),
            )

    def test_source_resolution_below_requested_contract_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "609_s001.mp4"
            clip.write_bytes(b"video" * 512)
            task = VideoTask(
                "609_s001",
                "prompt",
                10,
                "1920x1080",
                root / "01.png",
                clip,
            )

            report = audit.audit_pool(
                [task],
                lambda _task, _path: self.fail("identity QA must not run"),
                media_probe=lambda _path: {
                    "format": {"duration": "10.200000"},
                    "streams": [
                        {
                            "codec_type": "video",
                            "width": 1248,
                            "height": 704,
                            "avg_frame_rate": "24/1",
                        }
                    ],
                },
            )

            self.assertEqual(report["status"], "rejected")
            self.assertIn(
                "resolution_below_contract:1248x704<1920x1080",
                report["clips"][0]["issues"],
            )

    def test_motionless_clip_is_rejected_before_identity_qa(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "609_s004.mp4"
            clip.write_bytes(b"video" * 512)
            task = VideoTask(
                "609_s004",
                "prompt",
                10,
                "1920x1080",
                root / "03.png",
                clip,
            )

            report = audit.audit_pool(
                [task],
                lambda _task, _path: self.fail("identity QA must not run"),
                media_probe=lambda _path: {
                    "format": {"duration": "10.200000"},
                    "streams": [
                        {
                            "codec_type": "video",
                            "width": 1920,
                            "height": 1080,
                        }
                    ],
                },
                motion_probe=lambda _path: {
                    "mean_diff": 0.3402,
                    "median_diff": 0.3511,
                    "near_static_fraction": 0.95,
                    "longest_near_static_sec": 5.3,
                },
            )

            self.assertEqual(report["status"], "rejected")
            self.assertIn(
                "motion_below_floor:0.3402<1.0000",
                report["clips"][0]["issues"],
            )
            self.assertIn(
                "freeze_too_long:5.300s>0.500s",
                report["clips"][0]["issues"],
            )

    def test_explicit_static_shot_can_skip_motion_gate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "609_s050.mp4"
            clip.write_bytes(b"video" * 512)
            task = VideoTask(
                "609_s050",
                "prompt",
                5,
                "1920x1080",
                root / "35.png",
                clip,
            )

            report = audit.audit_pool(
                [task],
                lambda _task, _path: {
                    "status": "approved",
                    "issues": [],
                    "samples": [],
                },
                media_probe=valid_media("5.100000"),
                motion_probe=lambda _path: {
                    "mean_diff": 0.1,
                    "longest_near_static_sec": 5.0,
                },
                allow_static_shots={"609_s050"},
            )

            self.assertEqual(report["status"], "approved")

    def test_identity_rejection_propagates_its_issues(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "609_s047.mp4"
            clip.write_bytes(b"video" * 512)
            task = VideoTask(
                "609_s047",
                "prompt",
                10,
                "1920x1080",
                root / "47.png",
                clip,
            )

            report = audit.audit_pool(
                [task],
                lambda _task, _path: {
                    "status": "rejected",
                    "issues": ["yan_shifan_missing_cloudy_eye"],
                    "samples": [],
                },
                media_probe=valid_media(),
            )

            self.assertEqual(report["status"], "rejected")
            self.assertIn(
                "yan_shifan_missing_cloudy_eye",
                report["clips"][0]["issues"],
            )

    def test_small_face_detection_limitation_is_review_required(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "609_s014.mp4"
            clip.write_bytes(b"video" * 512)
            task = VideoTask(
                "609_s014",
                "prompt",
                5,
                "1920x1080",
                root / "12.png",
                clip,
            )

            report = audit.audit_pool(
                [task],
                lambda _task, _path: {
                    "status": "rejected",
                    "issues": [
                        "sampled:missing_role:zeng_xian",
                        "approved:missing_role:zeng_xian",
                    ],
                    "samples": [],
                },
                media_probe=valid_media("5.100000"),
            )

            self.assertEqual(report["status"], "review_required")
            self.assertEqual(report["clips"][0]["status"], "review_required")
            self.assertTrue(report["clips"][0]["identity_detection_limited"])

    def test_small_face_limit_still_rejects_modern_style_drift(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "609_s062.mp4"
            clip.write_bytes(b"video" * 512)
            task = VideoTask(
                "609_s062",
                "prompt",
                10,
                "1920x1080",
                root / "47.png",
                clip,
            )

            report = audit.audit_pool(
                [task],
                lambda _task, _path: {
                    "status": "rejected",
                    "issues": [
                        "sampled:missing_role:yan_shifan",
                        "approved:missing_role:yan_shifan",
                    ],
                    "samples": [],
                },
                media_probe=valid_media(),
                style_evaluator=lambda _task, _path: {
                    "status": "rejected",
                    "issues": ["modern_tv_face_style_margin"],
                },
            )

            self.assertEqual(report["status"], "rejected")
            self.assertIn(
                "modern_tv_face_style_margin",
                report["clips"][0]["issues"],
            )

    def test_action_composition_change_is_review_required(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "609_s010.mp4"
            clip.write_bytes(b"video" * 512)
            task = VideoTask(
                "609_s010",
                "prompt",
                5,
                "1920x1080",
                root / "08.png",
                clip,
            )

            report = audit.audit_pool(
                [task],
                lambda _task, _path: {
                    "status": "rejected",
                    "issues": ["keyframe_composition_drift"],
                    "samples": [],
                },
                media_probe=valid_media("5.100000"),
            )

            self.assertEqual(report["clips"][0]["status"], "review_required")
            self.assertTrue(report["clips"][0]["identity_detection_limited"])

    def test_sampled_extra_faces_remain_a_hard_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "609_s075.mp4"
            clip.write_bytes(b"video" * 512)
            task = VideoTask(
                "609_s075",
                "prompt",
                5,
                "1920x1080",
                root / "60.png",
                clip,
            )

            report = audit.audit_pool(
                [task],
                lambda _task, _path: {
                    "status": "rejected",
                    "issues": ["sampled:too_many_faces"],
                    "samples": [],
                },
                media_probe=valid_media("5.100000"),
            )

            self.assertEqual(report["clips"][0]["status"], "rejected")

    def test_isolated_extra_face_sample_is_review_required(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "609_s075.mp4"
            clip.write_bytes(b"video" * 512)
            task = VideoTask(
                "609_s075",
                "prompt",
                10,
                "1920x1080",
                root / "60.png",
                clip,
            )

            report = audit.audit_pool(
                [task],
                lambda _task, _path: {
                    "status": "rejected",
                    "issues": ["sampled:too_many_faces"],
                    "samples": [
                        {"status": "rejected"},
                        {"status": "approved"},
                        {"status": "approved"},
                    ],
                },
                media_probe=valid_media(),
            )

            self.assertEqual(report["clips"][0]["status"], "review_required")

    def test_modern_style_rejection_prevents_pool_approval(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "609_s062.mp4"
            clip.write_bytes(b"video" * 512)
            task = VideoTask(
                "609_s062",
                "prompt",
                10,
                "1920x1080",
                root / "47.png",
                clip,
            )

            report = audit.audit_pool(
                [task],
                lambda _task, _path: {
                    "status": "approved",
                    "issues": [],
                    "samples": [],
                },
                media_probe=valid_media(),
                style_evaluator=lambda _task, _path: {
                    "status": "rejected",
                    "issues": ["modern_tv_face_style_margin"],
                    "mean_margin": 0.007,
                },
            )

            self.assertEqual(report["status"], "rejected")
            self.assertIn(
                "modern_tv_face_style_margin",
                report["clips"][0]["issues"],
            )


if __name__ == "__main__":
    unittest.main()

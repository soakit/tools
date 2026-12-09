import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from PIL import Image


class VideoQaV3Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from scripts import video_qa_v3 as module

        cls.module = module

    def test_v3_samples_seven_frames(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "clip.mp4"
            clip.write_bytes(b"video")
            keyframe = root / "keyframe.png"
            Image.new("RGB", (96, 54), (60, 80, 100)).save(keyframe)
            approved = {"status": "accepted", "issues": [], "matches": []}
            sampled = {"status": "approved", "issues": [], "matches": []}

            with (
                mock.patch.object(
                    self.module.identity_qa,
                    "extract_video_frame",
                    side_effect=lambda path, fraction, output: output,
                ) as extract,
                mock.patch.object(
                    self.module.identity_qa,
                    "evaluate_scene_image",
                    return_value=approved,
                ),
                mock.patch.object(
                    self.module.identity_qa,
                    "evaluate_frame_identity",
                    return_value=sampled,
                ),
                mock.patch.object(
                    self.module,
                    "_frame_similarity",
                    return_value={
                        "distance": 2,
                        "status": "accepted",
                        "issues": [],
                    },
                ),
            ):
                report = self.module.evaluate_video_clip_v3(
                    clip,
                    expected=object(),
                    approved_keyframe=keyframe,
                    identity_manifest=root / "identity.json",
                    model_dir=root / "models",
                    thresholds=object(),
                )

            self.assertEqual(len(report["samples"]), 7)
            self.assertEqual(
                [call.args[1] for call in extract.call_args_list],
                list(self.module.FRAME_FRACTIONS),
            )
            self.assertEqual(report["status"], "approved")

    def test_any_identity_rejection_rejects_clip(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "clip.mp4"
            clip.write_bytes(b"video")
            keyframe = root / "keyframe.png"
            Image.new("RGB", (96, 54), (60, 80, 100)).save(keyframe)
            rejected = {
                "status": "rejected",
                "issues": ["role_swap"],
                "matches": [],
            }
            with (
                mock.patch.object(
                    self.module.identity_qa,
                    "extract_video_frame",
                    side_effect=lambda path, fraction, output: output,
                ),
                mock.patch.object(
                    self.module.identity_qa,
                    "evaluate_scene_image",
                    return_value={"status": "accepted", "issues": []},
                ),
                mock.patch.object(
                    self.module.identity_qa,
                    "evaluate_frame_identity",
                    return_value=rejected,
                ),
                mock.patch.object(
                    self.module,
                    "_frame_similarity",
                    return_value={
                        "distance": 2,
                        "status": "accepted",
                        "issues": [],
                    },
                ),
            ):
                report = self.module.evaluate_video_clip_v3(
                    clip,
                    expected=object(),
                    approved_keyframe=keyframe,
                    identity_manifest=root / "identity.json",
                    model_dir=root / "models",
                    thresholds=object(),
                )
            self.assertEqual(report["status"], "rejected")
            self.assertIn("role_swap", report["issues"])

    def test_large_keyframe_drift_requires_manual_review(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "clip.mp4"
            clip.write_bytes(b"video")
            keyframe = root / "keyframe.png"
            Image.new("RGB", (96, 54), (60, 80, 100)).save(keyframe)
            with (
                mock.patch.object(
                    self.module.identity_qa,
                    "extract_video_frame",
                    side_effect=lambda path, fraction, output: output,
                ),
                mock.patch.object(
                    self.module.identity_qa,
                    "evaluate_scene_image",
                    return_value={"status": "accepted", "issues": []},
                ),
                mock.patch.object(
                    self.module.identity_qa,
                    "evaluate_frame_identity",
                    return_value={"status": "approved", "issues": []},
                ),
                mock.patch.object(
                    self.module,
                    "_frame_similarity",
                    return_value={
                        "distance": 64,
                        "status": "review_required",
                        "issues": ["keyframe_composition_drift"],
                    },
                ),
            ):
                report = self.module.evaluate_video_clip_v3(
                    clip,
                    expected=object(),
                    approved_keyframe=keyframe,
                    identity_manifest=root / "identity.json",
                    model_dir=root / "models",
                    thresholds=object(),
                )
            self.assertEqual(report["status"], "review_required")
            self.assertIn("keyframe_composition_drift", report["issues"])

    def test_detection_limited_missing_role_requires_manual_review(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "clip.mp4"
            clip.write_bytes(b"video")
            keyframe = root / "keyframe.png"
            Image.new("RGB", (96, 54), (60, 80, 100)).save(keyframe)
            with (
                mock.patch.object(
                    self.module.identity_qa,
                    "extract_video_frame",
                    side_effect=lambda path, fraction, output: output,
                ),
                mock.patch.object(
                    self.module.identity_qa,
                    "evaluate_scene_image",
                    return_value={"status": "accepted", "issues": []},
                ),
                mock.patch.object(
                    self.module.identity_qa,
                    "evaluate_frame_identity",
                    return_value={
                        "status": "rejected",
                        "issues": [
                            "sampled:missing_role:zeng_xian",
                            "approved:missing_role:zeng_xian",
                        ],
                    },
                ),
                mock.patch.object(
                    self.module,
                    "_frame_similarity",
                    return_value={
                        "distance": 2,
                        "status": "accepted",
                        "issues": [],
                    },
                ),
            ):
                report = self.module.evaluate_video_clip_v3(
                    clip,
                    expected=object(),
                    approved_keyframe=keyframe,
                    identity_manifest=root / "identity.json",
                    model_dir=root / "models",
                    thresholds=object(),
                )

            self.assertEqual(report["status"], "review_required")
            self.assertIn(
                "approved:missing_role:zeng_xian",
                report["issues"],
            )

    def test_cli_passes_loaded_thresholds_to_evaluation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            thresholds = object()
            argv = [
                "video_qa_v3.py",
                str(root / "clip.mp4"),
                "--approved-keyframe",
                str(root / "keyframe.png"),
                "--identity-manifest",
                str(root / "identity.json"),
                "--scene-casts",
                str(root / "scene_casts.json"),
                "--scene-id",
                "01",
            ]
            with (
                mock.patch.object(self.module.sys, "argv", argv),
                mock.patch.object(
                    self.module.identity_qa,
                    "thresholds_from_report",
                    return_value=thresholds,
                ),
                mock.patch(
                    "scripts.keyframe_qa.load_scene_casts",
                    return_value={"01": {"scene_id": "01"}},
                ),
                mock.patch(
                    "scripts.keyframe_qa._scene_cast_from_dict",
                    return_value=object(),
                ),
                mock.patch.object(
                    self.module,
                    "evaluate_video_clip_v3",
                    return_value={"status": "approved", "issues": []},
                ) as evaluate,
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(self.module.main(), 0)

        self.assertIs(evaluate.call_args.kwargs["thresholds"], thresholds)


if __name__ == "__main__":
    unittest.main()

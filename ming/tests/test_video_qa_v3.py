import tempfile
import unittest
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

    def test_large_keyframe_drift_rejects_clip(self) -> None:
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
                        "status": "rejected",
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
            self.assertEqual(report["status"], "rejected")
            self.assertIn("keyframe_composition_drift", report["issues"])


if __name__ == "__main__":
    unittest.main()

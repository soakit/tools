from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import imageio_ffmpeg

from scripts import validate_final_outputs as module


def make_output(path: Path, *, duration: float = 1.0, fps: int = 10) -> None:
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
            f"color=c=blue:s=320x180:r={fps}:d={duration}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duration}",
            "-shortest",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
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


class ValidateFinalOutputsTests(unittest.TestCase):
    def test_valid_final_output_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "episode_A.mp4"
            report_path = root / "assembly_A.json"
            make_output(output)
            report_path.write_text(
                json.dumps(
                    {
                        "status": "complete",
                        "expected_duration_sec": 1.0,
                        "frames": 10,
                        "fps": 10,
                        "api_clips": 1,
                        "local_clips": 0,
                    }
                ),
                encoding="utf-8",
            )

            result = module.validate_final(
                output,
                report_path,
                expected_width=320,
                expected_height=180,
                expected_fps=10,
                expected_duration_sec=1.0,
                duration_tolerance=0.15,
                expected_api_clips=1,
                expected_local_clips=0,
            )

            self.assertTrue(result["ready"])
            self.assertEqual(result["width"], 320)
            self.assertEqual(result["height"], 180)
            self.assertEqual(result["fps"], 10)
            self.assertEqual(result["video_codec"], "h264")
            self.assertEqual(result["audio_codec"], "aac")
            self.assertEqual(len(result["sha256"]), 64)

    def test_frame_counter_fully_decodes_exact_frame_count(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "episode.mp4"
            make_output(output, duration=1.0, fps=10)
            self.assertEqual(module.count_video_frames(output), 10)


class V2FinalValidationTests(unittest.TestCase):
    def test_versions_option_accepts_comma_separated_values(self) -> None:
        self.assertEqual(
            module.parse_versions(["A,B", "C"]),
            ["A", "B", "C"],
        )
        with self.assertRaisesRegex(ValueError, "duplicate"):
            module.parse_versions(["A,B,A"])

    def test_v4_assembly_version_accepts_a_b_c_report_counts(self) -> None:
        for version, (api, local) in {
            "A": (75, 0),
            "B": (42, 33),
            "C": (25, 50),
        }.items():
            with self.subTest(version=version):
                result = module.validate_report_values(
                    {
                        "pipeline_version": 3,
                        "assembly_version": version,
                        "api_clips": api,
                        "local_clips": local,
                        "frames": 13806,
                        "expected_duration_sec": 460.18,
                        "fps": 30,
                        "width": 1920,
                        "height": 1080,
                        "video_codec": "h264",
                        "audio_codec": "aac",
                        "timeline_duration_adjustments": [],
                        "api_fit": [{} for _ in range(api)],
                        "continuity_summary": {
                            "anchored_boundaries": 16,
                            "anchor_frames": 8,
                        },
                        "timeline_sync": {
                            "max_boundary_error_frames": 0,
                        },
                    },
                    expected_api=api,
                    expected_local=local,
                    expected_frames=13806,
                )
                self.assertTrue(result["ready"])

    def test_v4_report_rejects_moved_boundaries_or_missing_sync_evidence(
        self,
    ) -> None:
        valid = {
            "pipeline_version": 3,
            "assembly_version": "A",
            "api_clips": 75,
            "local_clips": 0,
            "frames": 13806,
            "expected_duration_sec": 460.18,
            "fps": 30,
            "width": 1920,
            "height": 1080,
            "video_codec": "h264",
            "audio_codec": "aac",
            "timeline_duration_adjustments": [],
            "api_fit": [{} for _ in range(75)],
            "continuity_summary": {
                "anchored_boundaries": 16,
                "anchor_frames": 8,
            },
            "timeline_sync": {
                "max_boundary_error_frames": 0,
            },
        }
        for field, invalid, message in (
            (
                "timeline_duration_adjustments",
                [{"shot_id": "609_s001"}],
                "moved timeline",
            ),
            ("timeline_sync", None, "timeline sync"),
            ("continuity_summary", None, "continuity summary"),
        ):
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, message):
                    module.validate_report_values(
                        {**valid, field: invalid},
                        expected_api=75,
                        expected_local=0,
                        expected_frames=13806,
                    )

    def test_v2_final_contract_rejects_frame_or_shot_count_drift(self) -> None:
        self.assertEqual(module.V2_EXPECTED_FRAMES, 13806)
        self.assertAlmostEqual(module.V2_DURATION_SEC, 460.18)
        with self.assertRaisesRegex(ValueError, "unexpected assembly frame count"):
            module.validate_report_values(
                {
                    "expected_duration_sec": 460.18,
                    "api_clips": 25,
                    "local_clips": 50,
                    "frames": 13805,
                },
                expected_api=25,
                expected_local=50,
                expected_frames=13806,
            )

    def test_v2_report_requires_exact_media_contract(self) -> None:
        valid = {
            "pipeline_version": 2,
            "api_clips": 25,
            "local_clips": 50,
            "frames": 13806,
            "expected_duration_sec": 460.18,
            "fps": 30,
            "width": 1920,
            "height": 1080,
            "video_codec": "h264",
            "audio_codec": "aac",
        }
        result = module.validate_report_values(
            valid,
            expected_api=25,
            expected_local=50,
            expected_frames=13806,
        )
        self.assertTrue(result["ready"])
        for field, invalid, message in (
            ("fps", 29, "30 fps"),
            ("width", 1280, "1920x1080"),
            ("height", 720, "1920x1080"),
            ("video_codec", "hevc", "H.264"),
            ("audio_codec", "pcm_s16le", "AAC"),
        ):
            with self.subTest(field=field):
                report = {**valid, field: invalid}
                with self.assertRaisesRegex(ValueError, message):
                    module.validate_report_values(
                        report,
                        expected_api=25,
                        expected_local=50,
                        expected_frames=13806,
                    )

    def test_c_only_validation_requires_exact_frame_count(self) -> None:
        result = module.validate_report_values(
            {
                "api_clips": 25,
                "local_clips": 50,
                "frames": 13806,
                "expected_duration_sec": 460.18,
            },
            expected_api=25,
            expected_local=50,
            expected_frames=13806,
        )
        self.assertTrue(result["ready"])
        with self.assertRaisesRegex(ValueError, "frame count"):
            module.validate_report_values(
                {
                    "api_clips": 25,
                    "local_clips": 50,
                    "frames": 13805,
                    "expected_duration_sec": 460.18,
                },
                expected_api=25,
                expected_local=50,
                expected_frames=13806,
            )

    def test_assembly_counts_must_be_json_integers(self) -> None:
        valid = {
            "api_clips": 25,
            "local_clips": 50,
            "frames": 13806,
            "expected_duration_sec": 460.18,
        }
        for field, invalid in (
            ("api_clips", "25"),
            ("local_clips", 50.0),
            ("frames", True),
        ):
            with self.subTest(field=field):
                report = {**valid, field: invalid}
                with self.assertRaisesRegex(ValueError, "frame count"):
                    module.validate_report_values(
                        report,
                        expected_api=25,
                        expected_local=50,
                        expected_frames=13806,
                    )

    def test_final_validation_checks_decoded_frames(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "episode_C.mp4"
            report_path = root / "assembly.json"
            make_output(output, duration=1.0, fps=10)
            report_path.write_text(
                json.dumps(
                    {
                        "status": "complete",
                        "expected_duration_sec": 1.0,
                        "frames": 10,
                        "fps": 10,
                        "api_clips": 1,
                        "local_clips": 0,
                    }
                ),
                encoding="utf-8",
            )
            result = module.validate_final(
                output,
                report_path,
                expected_width=320,
                expected_height=180,
                expected_fps=10,
                expected_duration_sec=1.0,
                duration_tolerance=0.15,
                expected_api_clips=1,
                expected_local_clips=0,
                expected_frames=10,
            )
            self.assertEqual(result["frames"], 10)

            with self.assertRaisesRegex(ValueError, "frame count"):
                module.validate_final(
                    output,
                    report_path,
                    expected_width=320,
                    expected_height=180,
                    expected_fps=10,
                    expected_duration_sec=1.0,
                    duration_tolerance=0.15,
                    expected_api_clips=1,
                    expected_local_clips=0,
                    expected_frames=11,
                )

    def test_c_output_name_can_be_independent_of_v1_prefix(self) -> None:
        output = module._output_path(
            Path("final"),
            "C",
            "第609集_夏言的死穴",
            {"C": "第609集_夏言的死穴_C_v2.mp4"},
        )
        self.assertEqual(
            output,
            Path("final") / "第609集_夏言的死穴_C_v2.mp4",
        )

    def test_v1_hash_report_must_match_all_expected_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "v1_hash_check.json"
            report.write_text(
                json.dumps(
                    {
                        "ready": True,
                        "versions": {
                            "A": {"sha256": "a" * 64},
                            "B": {"sha256": "b" * 64},
                            "C": {"sha256": "c" * 64},
                        },
                    }
                ),
                encoding="utf-8",
            )
            self.assertTrue(
                module._verify_v1_hashes(
                    report,
                    {"A": "a" * 64, "B": "b" * 64, "C": "c" * 64},
                )
            )
            self.assertFalse(
                module._verify_v1_hashes(
                    report,
                    {"A": "a" * 64, "B": "0" * 64, "C": "c" * 64},
                )
            )

    def test_c_only_output_set_does_not_require_v1_versions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output_dir = root / "final"
            output_dir.mkdir()
            assembly_root = root / "assembly"
            (assembly_root / "C").mkdir(parents=True)
            output = output_dir / "episode_C_v2.mp4"
            make_output(output, duration=1.0, fps=10)
            (assembly_root / "C" / "_assembly_report.json").write_text(
                json.dumps(
                    {
                        "status": "complete",
                        "expected_duration_sec": 1.0,
                        "frames": 10,
                        "fps": 10,
                        "api_clips": 1,
                        "local_clips": 0,
                    }
                ),
                encoding="utf-8",
            )
            hash_report = root / "v1_hash_check.json"
            hash_report.write_text(
                json.dumps(
                    {
                        "ready": True,
                        "versions": {
                            version: {"sha256": sha256}
                            for version, sha256 in module.V1_HASHES.items()
                        },
                    }
                ),
                encoding="utf-8",
            )
            result = module.validate_outputs(
                output_dir=output_dir,
                assembly_root=assembly_root,
                versions={"C": (1, 0)},
                expected_duration_sec=1.0,
                output_names={"C": "episode_C_v2.mp4"},
                expected_frames=10,
                v1_hash_report=hash_report,
                width=320,
                height=180,
                fps=10,
                duration_tolerance=0.15,
            )
            self.assertTrue(result["ready"])
            self.assertEqual(set(result["versions"]), {"C"})
            self.assertTrue(result["v1_hashes_unchanged"])


if __name__ == "__main__":
    unittest.main()

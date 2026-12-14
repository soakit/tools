from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

import imageio_ffmpeg
from PIL import Image, ImageDraw

from scripts import assemble_video as module
from scripts import build_609_quality_v2 as builder
from scripts.validate_final_outputs import count_video_frames


def ffmpeg() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode:
        raise AssertionError(result.stderr)
    return result


def tail_unique_rgb_frames(
    path: Path,
    *,
    start_frame: int,
    width: int,
    height: int,
) -> int:
    result = subprocess.run(
        [
            ffmpeg(),
            "-v",
            "error",
            "-i",
            str(path),
            "-vf",
            f"select='gte(n\\,{start_frame})'",
            "-vsync",
            "0",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "-",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode:
        raise AssertionError(result.stderr.decode("utf-8", errors="replace"))
    frame_size = width * height * 3
    frames = [
        result.stdout[index : index + frame_size]
        for index in range(0, len(result.stdout), frame_size)
    ]
    return len({frame for frame in frames if len(frame) == frame_size})


def extract_rgb_frame(
    path: Path,
    *,
    frame_number: int,
    width: int,
    height: int,
) -> bytes:
    result = subprocess.run(
        [
            ffmpeg(),
            "-v",
            "error",
            "-i",
            str(path),
            "-vf",
            f"select='eq(n\\,{frame_number})'",
            "-vsync",
            "0",
            "-frames:v",
            "1",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "-",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode:
        raise AssertionError(result.stderr.decode("utf-8", errors="replace"))
    frame_size = width * height * 3
    if len(result.stdout) != frame_size:
        raise AssertionError(
            f"expected one {width}x{height} RGB frame, got {len(result.stdout)} bytes"
        )
    return result.stdout


def write_shots(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "shot_id",
                "start_sec",
                "end_sec",
                "duration_sec",
                "asset",
                "local_motion",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)


def save_pattern(path: Path, color: tuple[int, int, int]) -> None:
    image = Image.new("RGB", (320, 180), color)
    draw = ImageDraw.Draw(image)
    draw.rectangle((20, 20, 150, 110), fill=(235, 220, 180))
    draw.ellipse((180, 40, 280, 140), fill=(20, 40, 70))
    image.save(path)


def write_silence(path: Path, seconds: float) -> None:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(32000)
        handle.writeframes(b"\x00\x00" * round(seconds * 32000))


def write_approved_keyframes(root: Path) -> Path:
    keyframes = root / "keyframes"
    keyframes.mkdir()
    scenes = []
    for index in range(1, 61):
        name = f"{index:02d}_scene"
        image = keyframes / f"{name}.png"
        image.write_bytes(f"scene-{index:02d}".encode("ascii"))
        base = root / "v1" / f"{index:02d}.png"
        plan = root / "scene_composites" / "plans" / f"{index:02d}.json"
        report = (
            root / "scene_composites" / "reports" / f"{index:02d}.json"
        )
        for path in (base, plan, report):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(f"{path.name}:{index}".encode("ascii"))
        scenes.append(
            {
                "scene_id": f"{index:02d}",
                "name": name,
                "path": str(image.resolve()),
                "sha256": hashlib.sha256(image.read_bytes()).hexdigest(),
                "keyframe_sha256": hashlib.sha256(
                    image.read_bytes()
                ).hexdigest(),
                "status": "approved",
                "approval_source": "automatic",
                "base_image": str(base.resolve()),
                "base_sha256": hashlib.sha256(base.read_bytes()).hexdigest(),
                "plan": str(plan.resolve()),
                "plan_sha256": hashlib.sha256(plan.read_bytes()).hexdigest(),
                "asset_hashes": {
                    "fixture": {
                        "cache_key": hashlib.sha256(
                            f"cache-{index}".encode("ascii")
                        ).hexdigest(),
                        "asset_sha256": hashlib.sha256(
                            f"asset-{index}".encode("ascii")
                        ).hexdigest(),
                        "cutout_sha256": hashlib.sha256(
                            f"cutout-{index}".encode("ascii")
                        ).hexdigest(),
                        "matte_sha256": hashlib.sha256(
                            f"matte-{index}".encode("ascii")
                        ).hexdigest(),
                        "raw_sha256": hashlib.sha256(
                            f"raw-{index}".encode("ascii")
                        ).hexdigest(),
                    }
                },
                "composite_report": str(report.resolve()),
                "composite_report_sha256": hashlib.sha256(
                    report.read_bytes()
                ).hexdigest(),
            }
        )
    composite_manifest = root / "scene_composites" / "manifest.json"
    composite_manifest.write_text(
        json.dumps({"schema_version": 1, "scenes": []}),
        encoding="utf-8",
    )
    approved = root / "approved_keyframes.json"
    approved.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "identity_manifest_sha256": "a" * 64,
                "composite_manifest_sha256": hashlib.sha256(
                    composite_manifest.read_bytes()
                ).hexdigest(),
                "scenes": scenes,
            }
        ),
        encoding="utf-8",
    )
    return approved


def write_v3_approved_keyframes(root: Path) -> Path:
    keyframes = root / "keyframes"
    qa_dir = keyframes / "qa"
    qa_dir.mkdir(parents=True)
    provenances = []
    scenes = []
    casts = []
    for index in range(1, 61):
        scene_id = f"{index:02d}"
        name = f"{scene_id}_scene"
        image = keyframes / f"{name}.png"
        image.write_bytes(f"v3-scene-{scene_id}".encode("ascii"))
        reference_sha256 = ""
        if scene_id != "08":
            reference_sha256 = hashlib.sha256(
                f"reference-{scene_id}".encode("ascii")
            ).hexdigest()
        prompt_sha256 = hashlib.sha256(
            f"prompt-{scene_id}".encode("ascii")
        ).hexdigest()
        image_sha256 = hashlib.sha256(image.read_bytes()).hexdigest()
        scenes.append(
            {
                "scene_id": scene_id,
                "name": name,
                "path": str(image.resolve()),
                "sha256": image_sha256,
                "reference_sha256": reference_sha256,
                "prompt_sha256": prompt_sha256,
                "status": "approved",
                "approval_source": "automatic",
            }
        )
        provenances.append(
            {
                "scene_id": scene_id,
                "path": str(image),
                "sha256": image_sha256,
                "reference_sha256": reference_sha256,
                "prompt_sha256": prompt_sha256,
                "status": "approved",
            }
        )
        casts.append(
            {
                "scene_id": scene_id,
                "members": [] if scene_id == "08" else ["zeng_xian"],
                "identity_visibility": "hidden" if scene_id == "08" else "lead",
                "allowed_extra_people": "none",
            }
        )

    generation_manifest = qa_dir / "generation_manifest.json"
    generation_manifest.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "status": "complete",
                "scenes": provenances,
            }
        ),
        encoding="utf-8",
    )
    (root / "scene_casts.json").write_text(
        json.dumps({"schema_version": 1, "scenes": casts}),
        encoding="utf-8",
    )
    approved = qa_dir / "approved_keyframes_v3.json"
    approved.write_text(
        json.dumps(
            {
                "schema_version": 3,
                "identity_manifest_sha256": "a" * 64,
                "generation_manifest_sha256": hashlib.sha256(
                    generation_manifest.read_bytes()
                ).hexdigest(),
                "qa_implementation_sha256": "b" * 64,
                "scenes": scenes,
            }
        ),
        encoding="utf-8",
    )
    return approved


class RenderPlanTests(unittest.TestCase):
    def test_bc_versions_default_to_shared_a_api_clips(self) -> None:
        root = Path("productions/609_quality_v1")
        self.assertEqual(module.resolve_api_dir(root), root / "video_api" / "A")
        self.assertEqual(
            module.resolve_api_dir(root, "B"),
            root / "video_api" / "A",
        )
        self.assertEqual(
            module.resolve_api_dir(root, "override", "C"),
            root / "video_api" / "C",
        )

    def test_aligned_a_pool_is_recognized_as_shared_source(self) -> None:
        self.assertTrue(
            module.is_shared_a_pool(Path("video_api") / "A_aligned")
        )
        self.assertTrue(module.is_shared_a_pool(Path("video_api") / "A"))
        self.assertFalse(module.is_shared_a_pool(Path("video_api") / "A_s031_repair"))

    def test_duplicate_api_output_hashes_are_rejected_before_render(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "609_s001.mp4"
            second = root / "609_s002.mp4"
            payload = b"same clip bytes" * 128
            first.write_bytes(payload)
            second.write_bytes(payload)
            plan = [
                {"shot_id": "609_s001", "mode": "api", "source": first},
                {"shot_id": "609_s002", "mode": "api", "source": second},
            ]

            with self.assertRaisesRegex(ValueError, "duplicate API video SHA-256"):
                module.validate_unique_api_sources(plan)

    def test_real_abc_plans_have_expected_api_and_local_counts(self) -> None:
        root = Path("productions/609_quality_v1")
        shots = module.load_shots(root / "shots.csv")
        expected = {"A": (75, 0), "B": (42, 33), "C": (25, 50)}
        for version, (api_count, local_count) in expected.items():
            selected = module.load_selected_api_shots(root / f"video_{version}.csv")
            plan = module.build_render_plan(
                shots,
                selected,
                root / "video_api" / version,
                root / "keyframes",
                fps=30,
            )
            self.assertEqual(sum(item["mode"] == "api" for item in plan), api_count)
            self.assertEqual(sum(item["mode"] == "local" for item in plan), local_count)
            self.assertEqual(sum(item["frames"] for item in plan), math.ceil(460.18 * 30))

    def test_unknown_api_shot_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shots_csv = root / "shots.csv"
            write_shots(
                shots_csv,
                [
                    {
                        "shot_id": "shot_01",
                        "start_sec": "0",
                        "end_sec": "1",
                        "duration_sec": "1",
                        "asset": "keyframes/01.png",
                        "local_motion": "push",
                    }
                ],
            )
            shots = module.load_shots(shots_csv)
            with self.assertRaisesRegex(ValueError, "unknown"):
                module.build_render_plan(
                    shots,
                    {"unknown"},
                    root / "api",
                    root / "keyframes",
                    fps=30,
                )

    def test_moving_local_shots_use_low_amplitude_zoompan(self) -> None:
        for motion in ("push", "pull", "left", "right", "up", "down"):
            expression = module.local_motion_filter(motion, 30, 320, 180)
            self.assertIn("zoompan", expression)
            self.assertIn("320x180", expression)
            self.assertTrue("0.06" in expression or "1.06" in expression)
            self.assertNotIn("3-2*", expression)

    def test_still_local_shot_is_a_true_static_hold(self) -> None:
        expression = module.local_motion_filter("still", 30, 320, 180)

        self.assertNotIn("zoompan", expression)
        self.assertIn("loop=loop=-1:size=1:start=0", expression)
        self.assertIn("trim=duration=1.000000", expression)

    def test_preflight_rejects_short_api_clip_before_assembly(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "609_s054.mp4"
            audio = root / "narration.wav"
            subtitle = root / "episode.srt"
            clip.write_bytes(b"video")
            audio.write_bytes(b"audio")
            subtitle.write_text("1\n00:00:00,000 --> 00:00:01,000\nline\n")
            plan = [
                {
                    "shot_id": "609_s054",
                    "mode": "api",
                    "source": clip,
                    "frames": 300,
                    "duration_sec": 10.0,
                    "local_motion": "push",
                }
            ]

            with mock.patch.object(
                module,
                "probe_media",
                return_value={
                    "format": {"duration": "3.351298"},
                    "streams": [{"codec_type": "video"}],
                },
            ):
                with self.assertRaisesRegex(ValueError, "609_s054.*3\\.351.*10\\.000"):
                    module._preflight(plan, audio, subtitle, fps=30)

    def test_preflight_allows_small_provider_rounding_gap(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "609_s030.mp4"
            audio = root / "narration.wav"
            subtitle = root / "episode.srt"
            clip.write_bytes(b"video")
            audio.write_bytes(b"audio")
            subtitle.write_text("1\n00:00:00,000 --> 00:00:01,000\nline\n")
            plan = [
                {
                    "shot_id": "609_s030",
                    "mode": "api",
                    "source": clip,
                    "frames": 153,
                    "duration_sec": 5.1,
                    "local_motion": "push",
                }
            ]

            with mock.patch.object(
                module,
                "probe_media",
                return_value={
                    "format": {"duration": "5.000000"},
                    "streams": [{"codec_type": "video"}],
                },
            ):
                report = module._preflight(plan, audio, subtitle, fps=30)
            self.assertEqual(report["api"], 1)

    def test_fit_plan_retimes_short_api_clip_without_moving_next_cut(self) -> None:
        plan = [
            {
                "shot_id": "609_s013",
                "mode": "api",
                "source": Path("s013.mp4"),
                "frames": 319,
                "duration_sec": 10.633333,
                "local_motion": "right",
            },
            {
                "shot_id": "609_s014",
                "mode": "api",
                "source": Path("s014.mp4"),
                "frames": 144,
                "duration_sec": 4.8,
                "local_motion": "up",
            },
        ]

        def probe(path: Path) -> dict[str, object]:
            durations = {
                Path("s013.mp4"): "10.000000",
                Path("s014.mp4"): "5.110000",
            }
            return {
                "format": {"duration": durations[path]},
                "streams": [{"codec_type": "video"}],
            }

        fitted, report = module.fit_plan_to_api_durations(
            plan,
            fps=30,
            media_probe=probe,
        )

        self.assertEqual([item["frames"] for item in fitted], [319, 144])
        self.assertAlmostEqual(
            fitted[0]["api_fit"]["retime_factor"],
            10 / 10.633333,
        )
        self.assertEqual(fitted[0]["api_fit"]["added_frames"], 19)
        self.assertEqual(report[0]["added_frames"], 19)
        self.assertEqual(report[0]["shot_id"], "609_s013")

    def test_fit_plan_trims_long_api_clip_to_exact_timeline_frames(self) -> None:
        plan = [
            {
                "shot_id": "609_s001",
                "mode": "api",
                "source": Path("long.mp4"),
                "frames": 150,
                "duration_sec": 5.0,
                "local_motion": "push",
            }
        ]

        fitted, report = module.fit_plan_to_api_durations(
            plan,
            fps=30,
            media_probe=lambda _: {
                "format": {"duration": "6.250000"},
                "streams": [{"codec_type": "video"}],
            },
        )

        self.assertEqual(fitted[0]["frames"], 150)
        self.assertEqual(fitted[0]["api_fit"]["retime_factor"], 1.0)
        self.assertAlmostEqual(fitted[0]["api_fit"]["trimmed_sec"], 1.25)
        self.assertNotIn("added_frames", report[0])

    def test_fit_plan_uses_video_stream_duration_when_container_is_longer(
        self,
    ) -> None:
        plan = [
            {
                "shot_id": "609_s013",
                "mode": "api",
                "source": Path("container-longer.mp4"),
                "frames": 155,
                "duration_sec": 155 / 30,
                "local_motion": "push",
            }
        ]

        fitted, report = module.fit_plan_to_api_durations(
            plan,
            fps=30,
            media_probe=lambda _: {
                "format": {"duration": "5.200000"},
                "streams": [
                    {
                        "codec_type": "video",
                        "duration": "5.000000",
                    }
                ],
            },
        )

        self.assertAlmostEqual(
            fitted[0]["api_fit"]["retime_factor"],
            5.0 / (155 / 30),
        )
        self.assertEqual(fitted[0]["api_fit"]["added_frames"], 5)
        self.assertEqual(report[0]["available_duration_sec"], 5.0)

    def test_probe_media_reports_video_stream_duration(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mismatched.mp4"
            run(
                [
                    ffmpeg(),
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=blue:s=160x90:r=30:d=1",
                    "-f",
                    "lavfi",
                    "-i",
                    "anullsrc=r=48000:cl=mono:d=2",
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                    "-c:v",
                    "libx264",
                    "-c:a",
                    "aac",
                    str(path),
                ]
            )

            media = module.probe_media(path)

            video = next(
                stream
                for stream in media["streams"]
                if stream["codec_type"] == "video"
            )
            self.assertIsNotNone(video.get("duration"))
            self.assertLess(abs(float(video["duration"]) - 1.0), 0.1)

    def test_fit_plan_rejects_short_api_clip_beyond_ten_percent(self) -> None:
        plan = [
            {
                "shot_id": "609_s001",
                "mode": "api",
                "source": Path("short.mp4"),
                "frames": 300,
                "duration_sec": 10.0,
                "local_motion": "push",
            }
        ]

        with self.assertRaisesRegex(ValueError, "more than 10%"):
            module.fit_plan_to_api_durations(
                plan,
                fps=30,
                media_probe=lambda _: {
                    "format": {"duration": "8.0"},
                    "streams": [{"codec_type": "video"}],
                },
            )

    def test_render_contract_changes_when_local_motion_changes(self) -> None:
        base = {
            "mode": "local",
            "frames": 30,
            "local_motion": "still",
        }
        first = module.render_contract_sha256(base, 320, 180, 10)
        second = module.render_contract_sha256(
            {**base, "local_motion": "push"},
            320,
            180,
            10,
        )

        self.assertRegex(first, r"^[0-9a-f]{64}$")
        self.assertNotEqual(first, second)

    def test_api_render_retimes_short_source_without_clone_tail(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.mp4"
            output = root / "rendered.mp4"
            run(
                [
                    ffmpeg(),
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=320x180:rate=60:duration=5",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    str(source),
                ]
            )
            item = {
                "shot_id": "609_s001",
                "mode": "api",
                "source": source,
                "frames": 155,
                "duration_sec": 155 / 30,
                "local_motion": "push",
                "api_fit": {
                    "retime_factor": 5.0 / (155 / 30),
                    "trimmed_sec": 0.0,
                    "added_frames": 5,
                },
            }

            module._render_shot_clip(
                item,
                output,
                width=320,
                height=180,
                fps=30,
                preset="ultrafast",
                crf=28,
            )

            self.assertEqual(count_video_frames(output), 155)
            self.assertGreater(
                tail_unique_rgb_frames(
                    output,
                    start_frame=149,
                    width=320,
                    height=180,
                ),
                3,
            )

    def test_api_retime_factor_changes_rendered_stream(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.mp4"
            normal = root / "normal.mp4"
            retimed = root / "retimed.mp4"
            run(
                [
                    ffmpeg(),
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=320x180:rate=30:duration=5",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    str(source),
                ]
            )
            common = {
                "shot_id": "609_s001",
                "mode": "api",
                "source": source,
                "frames": 155,
                "duration_sec": 155 / 30,
                "local_motion": "push",
            }
            module._render_shot_clip(
                common,
                normal,
                width=320,
                height=180,
                fps=30,
                preset="ultrafast",
                crf=28,
            )
            module._render_shot_clip(
                {
                    **common,
                    "api_fit": {
                        "retime_factor": 0.5,
                        "trimmed_sec": 0.0,
                        "added_frames": 5,
                    },
                },
                retimed,
                width=320,
                height=180,
                fps=30,
                preset="ultrafast",
                crf=28,
            )

            self.assertNotEqual(
                hashlib.sha256(normal.read_bytes()).hexdigest(),
                hashlib.sha256(retimed.read_bytes()).hexdigest(),
            )

    def test_plan_marks_both_sides_of_same_keyframe_boundary(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "01_scene.png"
            second = root / "02_scene.png"
            first.write_bytes(b"first-keyframe")
            second.write_bytes(b"second-keyframe")
            plan, transitions = module.annotate_continuity_anchors(
                [
                    {
                        "shot_id": "609_s001",
                        "asset_source": first,
                    },
                    {
                        "shot_id": "609_s002",
                        "asset_source": first,
                    },
                    {
                        "shot_id": "609_s003",
                        "asset_source": second,
                    },
                ]
            )

            self.assertFalse(plan[0]["anchor_start"])
            self.assertTrue(plan[0]["anchor_end"])
            self.assertTrue(plan[1]["anchor_start"])
            self.assertFalse(plan[1]["anchor_end"])
            self.assertFalse(plan[2]["anchor_start"])
            self.assertEqual(len(transitions), 1)
            self.assertEqual(transitions[0]["from_shot"], "609_s001")
            self.assertEqual(transitions[0]["to_shot"], "609_s002")
            self.assertEqual(transitions[0]["frames"], 8)

    def test_load_api_source_offsets_from_aligned_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            api_dir = Path(directory)
            (api_dir / "_source_provenance.json").write_text(
                json.dumps(
                    {
                        "clips": [
                            {
                                "target_shot": "609_s018",
                                "source_shot": "609_s019",
                                "source_offset_sec": 3.0,
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            offsets = module.load_api_source_offsets(api_dir)

            self.assertEqual(offsets, {"609_s018": 3.0})

    def test_continuity_anchor_makes_boundary_frames_match_keyframe(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            outgoing_source = root / "outgoing.mp4"
            incoming_source = root / "incoming.mp4"
            middle_source = root / "middle.mp4"
            long_source = root / "long.mp4"
            outgoing = root / "outgoing_rendered.mp4"
            incoming = root / "incoming_rendered.mp4"
            middle = root / "middle_rendered.mp4"
            long_rendered = root / "long_rendered.mp4"
            keyframe = root / "anchor.png"
            Image.new("RGB", (320, 180), (128, 128, 128)).save(keyframe)
            for path, color in (
                (outgoing_source, "red"),
                (incoming_source, "blue"),
                (middle_source, "green"),
                (long_source, "yellow"),
            ):
                duration = "10" if path == long_source else "1"
                rate = 24 if path == long_source else 30
                run(
                    [
                        ffmpeg(),
                        "-y",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-f",
                        "lavfi",
                        "-i",
                        f"color=c={color}:s=320x180:r={rate}:d={duration}",
                        "-c:v",
                        "libx264",
                        "-pix_fmt",
                        "yuv420p",
                        str(path),
                    ]
                )
            common = {
                "mode": "api",
                "frames": 30,
                "duration_sec": 1.0,
                "local_motion": "push",
                "anchor_keyframe": keyframe,
                "api_fit": {"retime_factor": 1.0, "trimmed_sec": 0.0},
            }
            module._render_shot_clip(
                {
                    **common,
                    "shot_id": "609_s001",
                    "source": outgoing_source,
                    "anchor_start": False,
                    "anchor_end": True,
                },
                outgoing,
                width=320,
                height=180,
                fps=30,
                preset="ultrafast",
                crf=28,
            )
            module._render_shot_clip(
                {
                    **common,
                    "shot_id": "609_s004",
                    "source": long_source,
                    "frames": 188,
                    "duration_sec": 188 / 30,
                    "anchor_start": False,
                    "anchor_end": True,
                },
                long_rendered,
                width=320,
                height=180,
                fps=30,
                preset="ultrafast",
                crf=28,
            )
            module._render_shot_clip(
                {
                    **common,
                    "shot_id": "609_s003",
                    "source": middle_source,
                    "anchor_start": True,
                    "anchor_end": True,
                },
                middle,
                width=320,
                height=180,
                fps=30,
                preset="ultrafast",
                crf=28,
            )
            module._render_shot_clip(
                {
                    **common,
                    "shot_id": "609_s002",
                    "source": incoming_source,
                    "anchor_start": True,
                    "anchor_end": False,
                },
                incoming,
                width=320,
                height=180,
                fps=30,
                preset="ultrafast",
                crf=28,
            )
            outgoing_tail = extract_rgb_frame(
                outgoing,
                frame_number=29,
                width=320,
                height=180,
            )
            incoming_head = extract_rgb_frame(
                incoming,
                frame_number=0,
                width=320,
                height=180,
            )
            mean_abs_diff = sum(
                abs(first - second)
                for first, second in zip(outgoing_tail, incoming_head, strict=True)
            ) / len(outgoing_tail)

            self.assertLess(mean_abs_diff, 2.0)
            self.assertEqual(count_video_frames(outgoing), 30)
            self.assertEqual(count_video_frames(incoming), 30)
            self.assertEqual(count_video_frames(middle), 30)
            self.assertEqual(count_video_frames(long_rendered), 188)
            anchor_reference = Image.open(keyframe).convert("RGB").tobytes()
            for endpoint in (
                extract_rgb_frame(
                    middle,
                    frame_number=0,
                    width=320,
                    height=180,
                ),
                extract_rgb_frame(
                    middle,
                    frame_number=29,
                    width=320,
                    height=180,
                ),
            ):
                endpoint_diff = sum(
                    abs(first - second)
                    for first, second in zip(
                        endpoint,
                        anchor_reference,
                        strict=True,
                    )
                ) / len(endpoint)
                self.assertLess(endpoint_diff, 2.0)

    def test_v4_assembly_supports_all_three_version_contracts(self) -> None:
        self.assertEqual(module.version_contract("A"), (75, 0))
        self.assertEqual(module.version_contract("B"), (42, 33))
        self.assertEqual(module.version_contract("C"), (25, 50))
        self.assertEqual(
            module.infer_assembly_version(
                Path("video_B_v4.csv"),
                Path("video_api") / "A",
            ),
            "B",
        )

    def test_v4_cli_accepts_explicit_aligned_api_dir(self) -> None:
        root = Path("productions/609_quality_v4")
        aligned = root / "video_api" / "A_aligned"
        with (
            mock.patch.object(
                module.sys,
                "argv",
                [
                    "assemble_video.py",
                    "--root",
                    str(root),
                    "--version",
                    "A",
                    "--api-source-version",
                    "A",
                    "--api-dir",
                    str(aligned),
                    "--video-manifest",
                    str(root / "video_A_v4_aligned.csv"),
                    "--approved-keyframes",
                    str(root / "keyframes" / "qa" / "approved_keyframes_v3.json"),
                    "--identity-state",
                    str(root / "video_api" / "A" / "_video_state.json"),
                    "--audio",
                    "audio.wav",
                    "--subtitle",
                    "captions.srt",
                    "--output",
                    "final.mp4",
                    "--work-dir",
                    "assembly/A",
                    "--force-rerender-shots",
                    "609_s040",
                ],
            ),
            mock.patch.object(
                module,
                "assemble_version",
                return_value={"status": "complete"},
            ) as assemble,
            mock.patch("builtins.print"),
        ):
            self.assertEqual(module.main(), 0)

        self.assertEqual(assemble.call_args.kwargs["api_dir"], aligned)
        self.assertEqual(
            assemble.call_args.kwargs["force_rerender_shots"],
            {"609_s040"},
        )

    def test_v5_cli_uses_shared_a_pool_and_v5_defaults(self) -> None:
        root = Path("productions/609_quality_v5")
        with (
            mock.patch.object(
                module.sys,
                "argv",
                [
                    "assemble_video.py",
                    "--root",
                    str(root),
                    "--version",
                    "B",
                    "--approved-keyframes",
                    str(root / "keyframes" / "qa" / "approved_keyframes_v5.json"),
                    "--identity-state",
                    str(root / "video_api" / "A" / "_video_state.json"),
                    "--audio",
                    "audio.wav",
                    "--subtitle",
                    "captions.srt",
                    "--output",
                    "final.mp4",
                    "--work-dir",
                    "assembly/B",
                ],
            ),
            mock.patch.object(
                module,
                "assemble_version",
                return_value={"status": "complete"},
            ) as assemble,
            mock.patch("builtins.print"),
        ):
            self.assertEqual(module.main(), 0)

        self.assertEqual(
            assemble.call_args.kwargs["api_dir"],
            root / "video_api" / "A",
        )
        self.assertEqual(
            assemble.call_args.kwargs["video_manifest"],
            root / "video_B_v5.csv",
        )

    def test_v5_approval_and_manifest_names_are_versioned_gates(self) -> None:
        self.assertTrue(
            module.is_versioned_gated_contract(
                root=Path("productions/609_quality_v5"),
                video_manifest=None,
                approved_keyframes=Path("approved_keyframes_v5.json"),
            )
        )
        self.assertTrue(
            module.is_versioned_api_contract(
                root=Path("productions/elsewhere"),
                video_manifest=Path("video_A_v5.csv"),
                approved_keyframes=None,
            )
        )
        self.assertEqual(
            module.expected_approval_filename(Path("609_quality_v5")),
            "approved_keyframes_v5.json",
        )

    def test_av_sync_rejects_more_than_one_frame_of_drift(self) -> None:
        accepted = module.validate_av_sync_evidence(
            {
                "video_start_sec": 0.0,
                "audio_start_sec": 0.0,
                "video_duration_sec": 460.2,
                "audio_duration_sec": 460.18,
                "fps": 30,
            }
        )
        self.assertTrue(accepted["synchronized"])
        self.assertAlmostEqual(accepted["duration_delta_sec"], 0.02)

        with self.assertRaisesRegex(ValueError, "A/V duration drift"):
            module.validate_av_sync_evidence(
                {
                    "video_start_sec": 0.0,
                    "audio_start_sec": 0.0,
                    "video_duration_sec": 460.25,
                    "audio_duration_sec": 460.18,
                    "fps": 30,
                }
            )


class V2AssemblyTests(unittest.TestCase):
    def test_v3_approved_keyframes_allow_blank_reference_only_without_cast(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            approved_path = write_v3_approved_keyframes(root)

            approved = module.load_approved_keyframes(approved_path)
            self.assertEqual(approved["08_scene"]["reference_sha256"], "")

            cast_path = root / "scene_casts.json"
            casts = json.loads(cast_path.read_text(encoding="utf-8"))
            casts["scenes"][7]["members"] = ["zeng_xian"]
            cast_path.write_text(json.dumps(casts), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "reference_sha256"):
                module.load_approved_keyframes(approved_path)

    def test_v2_cli_defaults_to_the_c_only_manifest_and_api_pool(self) -> None:
        root = Path("productions/609_quality_v2")
        with (
            mock.patch.object(
                module.sys,
                "argv",
                [
                    "assemble_video.py",
                    "--root",
                    str(root),
                    "--version",
                    "C",
                    "--approved-keyframes",
                    "approved.json",
                    "--identity-state",
                    "state.json",
                    "--audio",
                    "audio.wav",
                    "--subtitle",
                    "captions.srt",
                    "--output",
                    "final.mp4",
                    "--work-dir",
                    "assembly/C",
                ],
            ),
            mock.patch.object(
                module,
                "assemble_version",
                return_value={"status": "complete"},
            ) as assemble,
            mock.patch("builtins.print"),
        ):
            self.assertEqual(module.main(), 0)
        kwargs = assemble.call_args.kwargs
        self.assertEqual(kwargs["video_manifest"], root / "video_C_v2.csv")
        self.assertEqual(kwargs["api_dir"], root / "video_api" / "C")

    def test_v2_cli_rejects_a_non_c_api_pool(self) -> None:
        with (
            mock.patch.object(
                module.sys,
                "argv",
                [
                    "assemble_video.py",
                    "--version",
                    "C",
                    "--api-source-version",
                    "A",
                    "--approved-keyframes",
                    "approved.json",
                    "--identity-state",
                    "state.json",
                    "--audio",
                    "audio.wav",
                    "--subtitle",
                    "captions.srt",
                    "--output",
                    "final.mp4",
                    "--work-dir",
                    "assembly/C",
                ],
            ),
            mock.patch.object(module, "assemble_version") as assemble,
            mock.patch.object(module.sys, "stderr", new_callable=io.StringIO),
        ):
            self.assertEqual(module.main(), 1)
        assemble.assert_not_called()

    def test_real_v2_c_plan_has_25_api_and_50_local_shots(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            builder.write_production(
                root,
                Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                460.18,
            )
            shots = module.load_shots(root / "shots.csv")
            selected = module.load_selected_api_shots(root / "video_C_v2.csv")
            plan = module.build_render_plan(
                shots,
                selected,
                root / "video_api" / "C",
                root / "keyframes",
                fps=30,
            )
        self.assertEqual(sum(item["mode"] == "api" for item in plan), 25)
        self.assertEqual(sum(item["mode"] == "local" for item in plan), 50)
        self.assertEqual(sum(item["frames"] for item in plan), 13806)
        self.assertEqual(module.V2_C_SHOTS, frozenset(builder.EXPECTED_C_SHOTS))

    def test_approved_keyframes_require_exactly_60_fresh_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            approved_path = write_approved_keyframes(root)
            approved = module.load_approved_keyframes(approved_path)
            self.assertEqual(len(approved), 60)
            self.assertEqual(approved["18_scene"]["scene_id"], "18")
            self.assertEqual(
                approved[str((root / "keyframes" / "18_scene.png").resolve())][
                    "scene_id"
                ],
                "18",
            )

            document = json.loads(approved_path.read_text(encoding="utf-8"))
            first = Path(document["scenes"][0]["path"])
            first.write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                module.load_approved_keyframes(approved_path)

    def test_assembly_rejects_schema_v1_approved_keyframes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            approved_path = write_approved_keyframes(root)
            document = json.loads(approved_path.read_text(encoding="utf-8"))
            document["schema_version"] = 1
            approved_path.write_text(json.dumps(document), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "schema_version 2"):
                module.load_approved_keyframes(approved_path)

    def test_assembly_rejects_missing_composite_scene_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            approved_path = write_approved_keyframes(root)
            document = json.loads(approved_path.read_text(encoding="utf-8"))
            document["scenes"][0].pop("plan_sha256")
            approved_path.write_text(json.dumps(document), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "plan_sha256"):
                module.load_approved_keyframes(approved_path)

    def test_assembly_rejects_legacy_or_partial_asset_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            approved_path = write_approved_keyframes(root)
            document = json.loads(approved_path.read_text(encoding="utf-8"))
            complete = document["scenes"][0]["asset_hashes"]["fixture"]
            cases = (
                ("legacy string", "c" * 64, "must be an object"),
                ("empty asset mapping", {}, "nonempty"),
                (
                    "missing cutout_sha256",
                    {
                        key: value
                        for key, value in complete.items()
                        if key != "cutout_sha256"
                    },
                    "cutout_sha256",
                ),
                (
                    "missing raw_sha256",
                    {
                        key: value
                        for key, value in complete.items()
                        if key != "raw_sha256"
                    },
                    "raw_sha256",
                ),
                (
                    "uppercase hash",
                    {
                        **complete,
                        "matte_sha256": "E" * 64,
                    },
                    "lowercase",
                ),
                (
                    "unexpected field",
                    {
                        **complete,
                        "unexpected_sha256": "a" * 64,
                    },
                    "unexpected_sha256",
                ),
            )
            for label, evidence, message in cases:
                with self.subTest(label=label):
                    invalid = json.loads(json.dumps(document))
                    invalid["scenes"][0]["asset_hashes"] = {
                        "fixture": evidence
                    }
                    approved_path.write_text(
                        json.dumps(invalid),
                        encoding="utf-8",
                    )
                    with self.assertRaisesRegex(ValueError, message):
                        module.load_approved_keyframes(approved_path)

    def test_assembly_accepts_complete_asset_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            approved_path = write_approved_keyframes(Path(directory))

            approved = module.load_approved_keyframes(approved_path)

            self.assertEqual(
                set(approved["01_scene"]["asset_hashes"]["fixture"]),
                {
                    "cache_key",
                    "asset_sha256",
                    "cutout_sha256",
                    "matte_sha256",
                    "raw_sha256",
                },
            )

    def test_approved_keyframes_reject_duplicate_output_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            approved_path = write_approved_keyframes(root)
            document = json.loads(approved_path.read_text(encoding="utf-8"))
            first = document["scenes"][0]
            second = document["scenes"][1]
            Path(second["path"]).write_bytes(Path(first["path"]).read_bytes())
            second["sha256"] = first["sha256"]
            second["keyframe_sha256"] = first["keyframe_sha256"]
            approved_path.write_text(json.dumps(document), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "duplicate.*SHA-256"):
                module.load_approved_keyframes(approved_path)

    def test_assembly_rejects_video_without_identity_approval(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_path = root / "_video_state.json"
            state_path.write_text(
                json.dumps(
                    {
                        "609_s060": {
                            "task": "609_s060",
                            "status": "identity_rejected",
                            "identity_qa": {"status": "rejected"},
                        }
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "identity"):
                module.validate_video_identity_state(
                    state_path,
                    {"609_s060"},
                )

    def test_video_identity_state_requires_exact_approved_task_set(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_path = root / "_video_state.json"
            state_path.write_text(
                json.dumps(
                    {
                        "609_s001": {
                            "task": "609_s001",
                            "status": "done",
                            "identity_qa": {"status": "approved"},
                        },
                        "609_s999": {
                            "task": "609_s999",
                            "status": "done",
                            "identity_qa": {"status": "approved"},
                        },
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "task set"):
                module.validate_video_identity_state(
                    state_path,
                    {"609_s001"},
                )

    def test_shared_a_state_can_cover_a_b_or_c_subset(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_path = root / "_video_state.json"
            state_path.write_text(
                json.dumps(
                    {
                        "609_s001": {
                            "task": "609_s001",
                            "status": "done",
                            "identity_qa": {"status": "approved", "issues": []},
                        },
                        "609_s002": {
                            "task": "609_s002",
                            "status": "done",
                            "identity_qa": {"status": "approved", "issues": []},
                        },
                    }
                ),
                encoding="utf-8",
            )

            validated = module.validate_video_identity_state(
                state_path,
                {"609_s001"},
                allow_superset=True,
            )

            self.assertEqual(validated["status"], "approved")
            self.assertEqual(validated["count"], 1)

    def test_identity_approval_with_issues_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_path = root / "_video_state.json"
            state_path.write_text(
                json.dumps(
                    {
                        "609_s001": {
                            "task": "609_s001",
                            "status": "done",
                            "identity_qa": {
                                "status": "approved",
                                "issues": ["secondary_face_changed"],
                            },
                        }
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "identity"):
                module.validate_video_identity_state(
                    state_path,
                    {"609_s001"},
                )

    def test_video_identity_state_rejects_clip_hash_drift(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "609_s001.mp4"
            clip.write_bytes(b"approved clip bytes")
            state_path = root / "_video_state.json"
            state_path.write_text(
                json.dumps(
                    {
                        "609_s001": {
                            "task": "609_s001",
                            "status": "done",
                            "downloaded_sha256": "0" * 64,
                            "identity_qa": {
                                "status": "approved",
                                "issues": [],
                            },
                        }
                    }
                ),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "SHA-256"):
                module.validate_video_identity_state(
                    state_path,
                    {"609_s001"},
                    clip_dir=root,
                )

    def test_pilot_video_samples_must_retain_every_expected_role(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_path = root / "_video_state.json"
            result = {
                "status": "approved",
                "issues": [],
                "samples": [
                    {
                        "fraction": 0.1,
                        "result": {
                            "status": "approved",
                            "issues": [],
                            "expected_roles": [
                                {
                                    "role_id": "zeng_xian",
                                    "prominence": "lead",
                                }
                            ],
                            "sampled_roles": ["zeng_xian"],
                            "approved_roles": ["zeng_xian"],
                        },
                    }
                ],
            }
            state_path.write_text(
                json.dumps(
                    {
                        "609_s018": {
                            "task": "609_s018",
                            "status": "done",
                            "identity_qa": result,
                        }
                    }
                ),
                encoding="utf-8",
            )

            validated = module.validate_video_identity_state(
                state_path,
                {"609_s018"},
                pilot_roles_by_task={
                    "609_s018": frozenset({"zeng_xian"})
                },
            )
            self.assertEqual(validated["status"], "approved")

            result["samples"][0]["result"]["sampled_roles"] = []
            state_path.write_text(
                json.dumps(
                    {
                        "609_s018": {
                            "task": "609_s018",
                            "status": "done",
                            "identity_qa": result,
                        }
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "Pilot scene roles"):
                module.validate_video_identity_state(
                    state_path,
                    {"609_s018"},
                    pilot_roles_by_task={
                        "609_s018": frozenset({"zeng_xian"})
                    },
                )

    def test_v2_api_tasks_must_reference_their_approved_keyframe(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            approved_path = write_approved_keyframes(root)
            approved = module.load_approved_keyframes(approved_path)
            manifest = root / "video_C_v2.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                "609_s001,prompt,5,1920x1080,keyframes/01_scene.png\n",
                encoding="utf-8-sig",
            )
            references = module.load_api_task_references(manifest)
            shots = [
                module.Shot(
                    shot_id="609_s001",
                    start_sec=0,
                    end_sec=1,
                    duration_sec=1,
                    asset="keyframes/01_scene.png",
                    local_motion="push",
                )
            ]

            mapping = module.validate_v2_api_references(
                shots,
                references,
                approved,
                root / "keyframes",
            )
            self.assertEqual(mapping["609_s001"]["scene_id"], "01")

            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                "609_s001,prompt,5,1920x1080,keyframes/02_scene.png\n",
                encoding="utf-8-sig",
            )
            with self.assertRaisesRegex(ValueError, "approved keyframe"):
                module.validate_v2_api_references(
                    shots,
                    module.load_api_task_references(manifest),
                    approved,
                    root / "keyframes",
                )

    def test_v2_assembly_rechecks_the_full_production_gate_first(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            approved_path = root / "keyframes" / "qa" / "approved_keyframes.json"
            identity_state = root / "clips" / "_video_state.json"
            with mock.patch.object(
                builder,
                "require_all_keyframes_approved",
                side_effect=builder.ProductionGateError(
                    "full production gate blocked"
                ),
            ):
                with self.assertRaisesRegex(
                    builder.ProductionGateError,
                    "full production gate blocked",
                ):
                    module.assemble_version(
                        shots_csv=root / "shots.csv",
                        video_manifest=root / "video_C_v2.csv",
                        api_dir=root / "video_api" / "C",
                        keyframe_dir=root / "keyframes",
                        audio_path=root / "narration.wav",
                        subtitle_path=root / "captions.srt",
                        output_path=root / "final.mp4",
                        work_dir=root / "assembly" / "C",
                        approved_keyframes=approved_path,
                        identity_state=identity_state,
                    )
            with self.assertRaisesRegex(ValueError, "approved keyframe gate path"):
                module.assemble_version(
                    shots_csv=root / "shots.csv",
                    video_manifest=root / "video_C_v2.csv",
                    api_dir=root / "video_api" / "C",
                    keyframe_dir=root / "keyframes",
                    audio_path=root / "narration.wav",
                    subtitle_path=root / "captions.srt",
                    output_path=root / "final.mp4",
                    work_dir=root / "assembly" / "C",
                    approved_keyframes=root / "approved_keyframes.json",
                    identity_state=identity_state,
                )

    def test_v2_manifest_cannot_bypass_the_production_gate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(
                ValueError,
                "v2 assembly requires both approved_keyframes and identity_state",
            ):
                module.assemble_version(
                    shots_csv=root / "shots.csv",
                    video_manifest=root / "video_C_v2.csv",
                    api_dir=root / "video_api" / "C",
                    keyframe_dir=root / "keyframes",
                    audio_path=root / "narration.wav",
                    subtitle_path=root / "captions.srt",
                    output_path=root / "final.mp4",
                    work_dir=root / "assembly" / "C",
                )
            v2_root = root / "productions" / "609_quality_v2"
            with self.assertRaisesRegex(
                ValueError,
                "v2 assembly requires both approved_keyframes and identity_state",
            ):
                module.assemble_version(
                    shots_csv=v2_root / "shots.csv",
                    video_manifest=v2_root / "video_C.csv",
                    api_dir=v2_root / "video_api" / "C",
                    keyframe_dir=v2_root / "keyframes",
                    audio_path=v2_root / "narration.wav",
                    subtitle_path=v2_root / "captions.srt",
                    output_path=v2_root / "final.mp4",
                    work_dir=v2_root / "assembly" / "C",
                )

    def test_v2_audio_must_match_the_exact_460_18s_contract(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            audio = Path(directory) / "narration.wav"
            audio.write_bytes(b"fixture")
            with mock.patch.object(
                module,
                "probe_media",
                return_value={"format": {"duration": "460.18"}},
            ):
                self.assertAlmostEqual(
                    module.validate_v2_audio_duration(audio),
                    460.18,
                )
            with mock.patch.object(
                module,
                "probe_media",
                return_value={"format": {"duration": "460.30"}},
            ):
                with self.assertRaisesRegex(ValueError, "460.18s WAV"):
                    module.validate_v2_audio_duration(audio)

    def test_assembly_evidence_verifies_input_and_output_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            assembly_dir = root / "assembly" / "C"
            assembly_dir.mkdir(parents=True)
            inputs = {}
            for name in (
                "shots_csv",
                "video_manifest",
                "approved_keyframes",
                "identity_state",
                "composite_manifest",
            ):
                path = root / f"{name}.txt"
                path.write_text(name, encoding="utf-8")
                inputs[name] = {
                    "path": str(path.resolve()),
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                }
            output = root / "final.mp4"
            output.write_bytes(b"video-output")
            report_path = assembly_dir / "_assembly_report.json"
            report_path.write_text(
                json.dumps(
                    {
                        "pipeline_version": 2,
                        "status": "complete",
                        "frames": 13806,
                        "api_clips": 25,
                        "local_clips": 50,
                        "expected_duration_sec": 460.18,
                        "output": str(output.resolve()),
                        "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
                        "input_evidence": inputs,
                    }
                ),
                encoding="utf-8",
            )

            evidence = module.validate_assembly_evidence(root, "C")
            self.assertTrue(evidence["ready"])

            Path(inputs["identity_state"]["path"]).write_text(
                "changed",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "evidence"):
                module.validate_assembly_evidence(root, "C")

    def test_assembly_evidence_rejects_false_frame_count(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            assembly_dir = root / "assembly" / "C"
            assembly_dir.mkdir(parents=True)
            inputs = {}
            for name in (
                "shots_csv",
                "video_manifest",
                "approved_keyframes",
                "identity_state",
                "composite_manifest",
            ):
                path = root / f"{name}.txt"
                path.write_text(name, encoding="utf-8")
                inputs[name] = {
                    "path": str(path.resolve()),
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                }
            output = root / "final.mp4"
            output.write_bytes(b"video-output")
            report_path = assembly_dir / "_assembly_report.json"
            report_path.write_text(
                json.dumps(
                    {
                        "pipeline_version": 2,
                        "status": "complete",
                        "frames": 13805,
                        "api_clips": 25,
                        "local_clips": 50,
                        "expected_duration_sec": 460.18,
                        "output": str(output.resolve()),
                        "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
                        "input_evidence": inputs,
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "evidence"):
                module.validate_assembly_evidence(root, "C")


class AssemblyIntegrationTests(unittest.TestCase):
    def test_short_api_clip_is_rejected_instead_of_frozen(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keyframes = root / "keyframes"
            api = root / "api"
            work = root / "work"
            keyframes.mkdir()
            api.mkdir()
            save_pattern(keyframes / "01.png", (120, 45, 35))

            shots_csv = root / "shots.csv"
            write_shots(
                shots_csv,
                [
                    {
                        "shot_id": "shot_01",
                        "start_sec": "0",
                        "end_sec": "1.05",
                        "duration_sec": "1.05",
                        "asset": "keyframes/01.png",
                        "local_motion": "push",
                    }
                ],
            )
            manifest = root / "video_A.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                "shot_01,prompt,5,1920x1080,keyframes/01.png\n",
                encoding="utf-8-sig",
            )
            run(
                [
                    ffmpeg(),
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=blue:s=320x180:r=10:d=0.4",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    str(api / "shot_01.mp4"),
                ]
            )
            audio = root / "narration.wav"
            write_silence(audio, 1.05)
            subtitle = root / "captions.srt"
            subtitle.write_text(
                "1\n00:00:00,000 --> 00:00:01,050\nTest caption\n",
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "too short"):
                module.assemble_version(
                    shots_csv=shots_csv,
                    video_manifest=manifest,
                    api_dir=api,
                    keyframe_dir=keyframes,
                    audio_path=audio,
                    subtitle_path=subtitle,
                    output_path=root / "final.mp4",
                    work_dir=work,
                    width=320,
                    height=180,
                    fps=10,
                    preset="ultrafast",
                    crf=30,
                )

    def test_api_clip_is_trimmed_and_mixed_with_local_motion_and_narration(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keyframes = root / "keyframes"
            api = root / "api"
            work = root / "work"
            keyframes.mkdir()
            api.mkdir()
            save_pattern(keyframes / "01.png", (120, 45, 35))
            save_pattern(keyframes / "02.png", (30, 75, 115))

            shots_csv = root / "shots.csv"
            write_shots(
                shots_csv,
                [
                    {
                        "shot_id": "shot_01",
                        "start_sec": "0",
                        "end_sec": "1",
                        "duration_sec": "1",
                        "asset": "keyframes/01.png",
                        "local_motion": "push",
                    },
                    {
                        "shot_id": "shot_02",
                        "start_sec": "1",
                        "end_sec": "2.05",
                        "duration_sec": "1.05",
                        "asset": "keyframes/02.png",
                        "local_motion": "left",
                    },
                ],
            )
            manifest = root / "video_A.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                "shot_01,prompt,5,1920x1080,keyframes/01.png\n",
                encoding="utf-8-sig",
            )
            run(
                [
                    ffmpeg(),
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=blue:s=320x180:r=10:d=2",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:duration=2",
                    "-shortest",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    str(api / "shot_01.mp4"),
                ]
            )
            audio = root / "narration.wav"
            write_silence(audio, 2.05)
            subtitle = root / "captions.srt"
            subtitle.write_text(
                "1\n00:00:00,000 --> 00:00:02,050\nTest caption\n",
                encoding="utf-8",
            )
            output = root / "final.mp4"

            report = module.assemble_version(
                shots_csv=shots_csv,
                video_manifest=manifest,
                api_dir=api,
                keyframe_dir=keyframes,
                audio_path=audio,
                subtitle_path=subtitle,
                output_path=output,
                work_dir=work,
                width=320,
                height=180,
                fps=10,
                preset="ultrafast",
                crf=30,
            )

            self.assertTrue(output.is_file())
            self.assertGreater(output.stat().st_size, 1000)
            self.assertEqual(report["rendered"], 2)
            self.assertEqual(report["expected_duration_sec"], 2.05)
            self.assertEqual(report["video_fps"], 10)
            state = json.loads((work / "_assembly_state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["completed"], 2)
            probe = module.probe_media(output)
            video_streams = [s for s in probe["streams"] if s["codec_type"] == "video"]
            audio_streams = [s for s in probe["streams"] if s["codec_type"] == "audio"]
            self.assertEqual(len(video_streams), 1)
            self.assertEqual(len(audio_streams), 1)
            self.assertEqual(video_streams[0]["width"], 320)
            self.assertEqual(video_streams[0]["height"], 180)
            self.assertEqual(video_streams[0]["fps"], 10)
            self.assertAlmostEqual(float(probe["format"]["duration"]), 2.05, delta=0.15)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import csv
import json
import math
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw

from scripts import assemble_video as module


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

    def test_every_local_motion_builds_a_zoompan_filter(self) -> None:
        for motion in ("push", "pull", "left", "right", "up", "down", "still"):
            expression = module.local_motion_filter(motion, 30, 320, 180)
            self.assertIn("zoompan", expression)
            self.assertIn("320x180", expression)


class AssemblyIntegrationTests(unittest.TestCase):
    def test_short_api_clip_is_extended_to_the_exact_shot_frame_count(self) -> None:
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

            clip_probe = module.probe_media(work / "clips" / "shot_01.mp4")
            self.assertAlmostEqual(
                float(clip_probe["format"]["duration"]),
                1.1,
                delta=0.11,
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

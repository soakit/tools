from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import imageio_ffmpeg
from PIL import Image

import v5ctl as module
from v5ctl import (
    prepare_workspace,
    run_assemble,
    run_validate,
    verify_golden_master,
)


REPO_ROOT = Path(
    os.environ.get("MING_REPO_ROOT", r"D:\workspace\tools\ming")
).resolve()
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, document: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def ffmpeg(*args: str) -> None:
    completed = subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode:
        raise RuntimeError(completed.stderr[-4000:])


def write_golden_manifest(
    root: Path,
    clip: Path,
    *,
    width: int = 320,
) -> Path:
    manifest = root / "golden.json"
    write_json(
        manifest,
        {
            "schema_version": 1,
            "episode_id": "700",
            "status": "operator_approved_golden",
            "selection": {
                "selected_at": "2026-12-08",
                "selected_by": "operator",
                "reason": "operator selected the best-looking release",
            },
            "program": {
                "duration_sec": 1.0,
                "frames": 30,
                "width": width,
                "height": 180,
                "fps": 30,
                "video_codec": "h264",
                "audio_codec": "aac",
            },
            "versions": {
                "A": {
                    "path": clip.name,
                    "bytes": clip.stat().st_size,
                    "sha256": sha256(clip),
                }
            },
        },
    )
    return manifest


def make_golden_clip(path: Path) -> None:
    ffmpeg(
        "-y",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=320x180:r=30:d=1",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=44100:cl=stereo",
        "-shortest",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(path),
    )


class GoldenMasterTests(unittest.TestCase):
    def test_golden_master_verifies_real_media_and_returns_ready_receipt(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "700_A.mp4"
            make_golden_clip(clip)
            manifest = write_golden_manifest(root, clip)

            receipt = verify_golden_master(
                manifest,
                repo_root=root,
                ffprobe_path=shutil.which("ffprobe"),
            )

            self.assertEqual(receipt["status"], "ready")
            self.assertEqual(receipt["episode_id"], "700")
            self.assertEqual(receipt["versions"]["A"]["sha256"], sha256(clip))
            self.assertEqual(receipt["versions"]["A"]["frames"], 30)
            self.assertEqual(receipt["versions"]["A"]["width"], 320)

    def test_golden_master_rejects_tampered_program_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "700_A.mp4"
            make_golden_clip(clip)
            manifest = write_golden_manifest(root, clip)
            clip.write_bytes(clip.read_bytes() + b"tampered")

            with self.assertRaisesRegex(
                ValueError,
                "version A SHA-256 changed",
            ):
                verify_golden_master(
                    manifest,
                    repo_root=root,
                    ffprobe_path=shutil.which("ffprobe"),
                )

    def test_golden_master_rejects_media_contract_drift(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clip = root / "700_A.mp4"
            make_golden_clip(clip)
            manifest = write_golden_manifest(root, clip, width=640)

            with self.assertRaisesRegex(
                ValueError,
                "version A width mismatch: 320 != 640",
            ):
                verify_golden_master(
                    manifest,
                    repo_root=root,
                    ffprobe_path=shutil.which("ffprobe"),
                )


class V5PipelineIntegrationTests(unittest.TestCase):
    def test_three_shot_episode_assembles_and_validates(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "productions" / "700_quality_v4"
            output = root / "productions" / "700_quality_v5"
            keyframes = source / "keyframes"
            qa = keyframes / "qa"
            clips = source / "video_api" / "A_aligned"
            qa.mkdir(parents=True)
            clips.mkdir(parents=True)

            scenes = []
            generation_scenes = []
            for index, name in enumerate(("01_start", "02_face"), 1):
                image = keyframes / f"{name}.png"
                Image.new("RGB", (320, 180), (40 * index, 30, 20)).save(image)
                digest = sha256(image)
                scenes.append(
                    {
                        "scene_id": f"{index:02d}",
                        "name": name,
                        "path": str(image),
                        "sha256": digest,
                        "reference_sha256": "a" * 64,
                        "prompt_sha256": "b" * 64,
                        "status": "approved",
                        "approval_source": "manual",
                    }
                )
                generation_scenes.append(
                    {
                        "scene_id": f"{index:02d}",
                        "path": str(image),
                        "sha256": digest,
                        "reference_sha256": "a" * 64,
                        "prompt_sha256": "b" * 64,
                        "status": "approved",
                    }
                )
            write_json(
                qa / "generation_manifest.json",
                {"schema_version": 1, "status": "complete", "scenes": generation_scenes},
            )
            write_json(
                qa / "approved_keyframes_v3.json",
                {
                    "schema_version": 3,
                    "identity_manifest_sha256": "c" * 64,
                    "generation_manifest_sha256": sha256(
                        qa / "generation_manifest.json"
                    ),
                    "qa_implementation_sha256": "d" * 64,
                    "scenes": scenes,
                },
            )

            shots = []
            state = {}
            clip_colors = ("red", "green", "blue")
            for index in range(1, 4):
                scene_id = "01" if index < 3 else "02"
                name = "01_start" if scene_id == "01" else "02_face"
                shot_id = f"700_s{index:03d}"
                shots.append(
                    {
                        "shot": index,
                        "shot_id": shot_id,
                        "start_sec": str(index - 1),
                        "end_sec": str(index),
                        "duration_sec": "1",
                        "scene_id": scene_id,
                        "scene_title": "scene",
                        "asset": f"keyframes/{name}.png",
                        "segment_text": "",
                        "motion": "still",
                        "local_motion": "still",
                        "video_prompt": "保持构图",
                        "duration_api": "5",
                    }
                )
                clip = clips / f"{shot_id}.mp4"
                ffmpeg(
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    f"color=c={clip_colors[index - 1]}:s=320x180:r=30:d=1.05",
                    "-an",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    str(clip),
                )
                state[shot_id] = {
                    "status": "done",
                    "output": str(clip),
                    "downloaded_video": str(clip),
                    "identity_qa": {"status": "approved", "issues": []},
                }
            write_csv(source / "shots.csv", shots)
            write_json(clips / "_video_state.json", state)
            write_json(
                source / "scene_casts.json",
                {
                    "schema_version": 1,
                    "scenes": [
                        {"scene_id": "01", "members": []},
                        {"scene_id": "02", "members": []},
                    ],
                },
            )

            audio = root / "episode.wav"
            ffmpeg(
                "-y",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=r=44100:cl=stereo",
                "-t",
                "3",
                "-c:a",
                "pcm_s16le",
                str(audio),
            )
            subtitle = root / "episode.srt"
            subtitle.write_text(
                "1\n00:00:00,000 --> 00:00:03,000\n测试\n",
                encoding="utf-8",
            )
            profile = {
                "schema_version": 1,
                "episode_id": "700",
                "episode_title": "集成测试集",
                "repo_root": str(REPO_ROOT),
                "source_root": str(source),
                "output_root": str(output),
                "shots_csv": str(source / "shots.csv"),
                "keyframes": {
                    "approved_manifest": str(qa / "approved_keyframes_v3.json"),
                    "generation_manifest": str(
                        qa / "generation_manifest.json"
                    ),
                    "reuse_mode": "copy",
                },
                "scene_casts": str(source / "scene_casts.json"),
                "videos": {
                    "reuse_from_source": True,
                    "source_clip_dir": str(clips),
                    "source_state_file": str(clips / "_video_state.json"),
                    "reuse_mode": "copy",
                    "provider": "new-api-muse",
                    "base_url": "https://api.freeshengtu.com",
                    "max_concurrent": 1,
                    "poll_interval": 30,
                    "min_submit_interval": 15,
                },
                "versions": {
                    "A": {"api_shots": "all"},
                    "B": {"api_shots": ["700_s001"]},
                    "C": {"api_shots": []},
                },
                "assembly": {
                    "audio": str(audio),
                    "subtitle": str(subtitle),
                    "fps": 30,
                    "width": 320,
                    "height": 180,
                    "preset": "ultrafast",
                    "crf": 28,
                },
            }
            profile_path = root / "profile.json"
            write_json(profile_path, profile)

            plan = prepare_workspace(profile_path)
            self.assertEqual(plan["contract"]["frames"], 90)
            state = json.loads(
                (output / "video_api" / "A" / "_video_state.json").read_text(
                    encoding="utf-8"
                )
            )
            audit_report = {
                "status": "approved",
                "clips": [
                    {
                        "name": shot_id,
                        "status": "approved",
                        "issues": [],
                        "sha256": state[shot_id]["downloaded_sha256"],
                    }
                    for shot_id in sorted(state)
                ],
            }
            receipt = module.evaluate_pool_audit(plan, audit_report)
            write_json(
                module.quality_audit_receipt_path(plan),
                receipt,
            )
            assembled = run_assemble(profile_path)
            self.assertEqual(sorted(assembled["outputs"]), ["A", "B", "C"])
            validation = run_validate(profile_path)
            self.assertTrue(validation["ready"])
            self.assertEqual(
                {
                    version: result["status"]
                    for version, result in validation["versions"].items()
                },
                {"A": "valid", "B": "valid", "C": "valid"},
            )


if __name__ == "__main__":
    unittest.main()

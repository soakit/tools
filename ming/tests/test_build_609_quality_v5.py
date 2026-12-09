from __future__ import annotations

import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from scripts import build_609_quality_v5


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, document: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")


def write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


class Build609QualityV5Tests(unittest.TestCase):
    def test_shot_review_must_match_the_full_v4_timeline(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rows = []
            for index in range(1, 76):
                rows.append(
                    {
                        "shot": index,
                        "shot_id": f"609_s{index:03d}",
                        "start_sec": index - 1,
                        "end_sec": index,
                        "duration_sec": 1,
                        "scene_id": f"{(index - 1) % 60 + 1:02d}",
                        "scene_title": f"scene-{index}",
                        "asset": f"keyframes/{index:02d}.png",
                        "segment_text": "source-only",
                        "motion": "push",
                        "local_motion": "push",
                        "duration_api": 5,
                    }
                )
            source = root / "shots.csv"
            review = root / "v5.csv"
            write_csv(source, rows)
            write_csv(
                review,
                [
                    {
                        field: row[field]
                        for field in build_609_quality_v5.VERSIONED_SHOT_FIELDS
                    }
                    for row in rows
                ],
            )
            self.assertEqual(
                len(build_609_quality_v5.validate_shot_review(source, review)),
                75,
            )
            review_rows = build_609_quality_v5.read_csv(review)
            review_rows[0]["motion"] = "changed v5 motion"
            write_csv(review, review_rows)
            merged = build_609_quality_v5.merge_shot_review(
                build_609_quality_v5.read_csv(source),
                build_609_quality_v5.validate_shot_review(source, review),
            )
            self.assertEqual(merged[0]["motion"], "changed v5 motion")
            self.assertIn("changed v5 motion", merged[0]["video_prompt"])
            rows[0]["start_sec"] = 99
            write_csv(source, rows)
            with self.assertRaisesRegex(ValueError, "shot review mismatch"):
                build_609_quality_v5.validate_shot_review(source, review)

    def test_prepare_reuses_approved_keyframes_and_video_pool(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "v4"
            output = root / "v5"
            keyframes = source / "keyframes"
            qa = keyframes / "qa"
            video_dir = source / "video_api" / "A_aligned"
            keyframes.mkdir(parents=True)
            video_dir.mkdir(parents=True)

            scenes = []
            generation_scenes = []
            for index in range(1, 61):
                image = keyframes / f"{index:02d}_scene.png"
                Image.new("RGB", (32, 18), (index, 1, 2)).save(image)
                digest = sha256(image)
                scenes.append(
                    {
                        "scene_id": f"{index:02d}",
                        "name": image.name,
                        "path": str(image),
                        "sha256": digest,
                        "reference_sha256": "a" * 64,
                        "prompt_sha256": "b" * 64,
                        "status": "approved",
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
            approved = {
                "schema_version": 3,
                "identity_manifest_sha256": "c" * 64,
                "generation_manifest_sha256": sha256(qa / "generation_manifest.json"),
                "qa_implementation_sha256": "d" * 64,
                "scenes": scenes,
            }
            write_json(qa / "approved_keyframes_v3.json", approved)

            shots = []
            review_rows = []
            state = {}
            for index in range(1, 76):
                row = {
                    "shot": index,
                    "shot_id": f"609_s{index:03d}",
                    "start_sec": index - 1,
                    "end_sec": index,
                    "duration_sec": 1,
                    "scene_id": f"{(index - 1) % 60 + 1:02d}",
                    "scene_title": "scene",
                    "asset": f"keyframes/{(index - 1) % 60 + 1:02d}_scene.png",
                    "segment_text": "text",
                    "motion": "push",
                    "local_motion": "push",
                    "video_prompt": "prompt",
                    "duration_api": 5,
                }
                shots.append(row)
                review_rows.append(
                    {
                        field: row[field]
                        for field in build_609_quality_v5.VERSIONED_SHOT_FIELDS
                    }
                )
                clip = video_dir / f"609_s{index:03d}.mp4"
                clip.write_bytes(bytes([index % 256]) * 2048)
                state[clip.stem] = {
                    "task": clip.stem,
                    "status": "done",
                    "identity_qa": {"status": "approved", "issues": []},
                    "output": str(clip),
                }
            write_csv(source / "shots.csv", shots)
            write_json(
                source / "scene_casts.json",
                {
                    "schema_version": 1,
                    "scenes": [
                        {
                            "scene_id": f"{index:02d}",
                            "members": [],
                            "identity_visibility": "hidden",
                            "allowed_extra_people": "none",
                        }
                        for index in range(1, 61)
                    ],
                },
            )
            review = root / "v5_shots_review.csv"
            write_csv(review, review_rows)
            write_json(video_dir / "_video_state.json", state)
            for version in ("A", "B", "C"):
                write_csv(source / f"video_{version}_v4.csv", [{"name": "609_s001"}])

            report = build_609_quality_v5.prepare(
                source_root=source,
                output_root=output,
                shots_review=review,
                video_reuse_mode="copy",
            )
            self.assertEqual(report["keyframes_reused"], 60)
            self.assertEqual(report["keyframes_generated"], 0)
            self.assertEqual(report["video_clips_reused"], 75)
            self.assertTrue(
                (output / "keyframes" / "qa" / "approved_keyframes_v5.json").is_file()
            )
            self.assertTrue((output / "video_A_v5.csv").is_file())
            self.assertEqual(
                len(json.loads((output / "video_api" / "A" / "_video_state.json").read_text())),
                75,
            )


if __name__ == "__main__":
    unittest.main()

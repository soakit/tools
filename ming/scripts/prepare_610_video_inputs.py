from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

from PIL import Image

from scripts import build_610_620_keyframes as base


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
FINALIZATION_LEDGER = (
    REPOSITORY_ROOT
    / "review"
    / "keyframe_review"
    / "state"
    / "finalizations.json"
)
IDENTITY_SOURCE = (
    REPOSITORY_ROOT
    / "productions"
    / "609_quality_v2"
    / "identity"
)
SCENE_CASTS_SOURCE = (
    REPOSITORY_ROOT
    / "productions"
    / "610_keyframes_v5"
    / "scene_casts.json"
)
SHOTS_SOURCE = (
    REPOSITORY_ROOT
    / "productions"
    / "610_keyframes_v5"
    / "shots.csv"
)
DEFAULT_OUTPUT = REPOSITORY_ROOT / "productions" / "610_video_inputs"
LOCAL_MOTIONS = {"push", "pull", "left", "right", "up", "down", "still"}


def atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.part")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def prepare(
    *,
    output_root: Path = DEFAULT_OUTPUT,
    finalization_ledger: Path = FINALIZATION_LEDGER,
    identity_source: Path = IDENTITY_SOURCE,
    scene_casts_source: Path = SCENE_CASTS_SOURCE,
    shots_source: Path = SHOTS_SOURCE,
) -> dict[str, Any]:
    ledger = json.loads(finalization_ledger.read_text(encoding="utf-8"))
    selections = ledger["selections"]
    episode_selections = {
        str(scene_id): value
        for key, value in selections.items()
        if (parts := key.split(":", 1))[0] == "610"
        for scene_id in [parts[1]]
    }
    expected_scene_ids = {f"{index:02d}" for index in range(1, 19)}
    if set(episode_selections) != expected_scene_ids:
        raise ValueError(
            "610 finalization ledger scene set is incomplete: "
            f"{sorted(episode_selections)}"
        )
    output_root.mkdir(parents=True, exist_ok=True)
    shot_rows = {
        str(row["scene_id"]).zfill(2): row
        for row in base.read_csv(shots_source)
    }
    keyframe_dir = output_root / "keyframes"
    keyframe_dir.mkdir(parents=True, exist_ok=True)
    scenes: list[dict[str, Any]] = []
    destination_by_scene: dict[str, Path] = {}
    for scene_id in sorted(episode_selections):
        selection = episode_selections[scene_id]
        source = Path(str(selection["final_path"]))
        destination = keyframe_dir / source.name
        destination_by_scene[scene_id] = destination
        shutil.copy2(source, destination)
        digest = base.sha256_file(destination)
        if digest != str(selection["sha256"]):
            raise ValueError(f"finalized keyframe hash mismatch: {destination}")
        with Image.open(destination) as image:
            image.load()
            if image.size != (1920, 1080):
                raise ValueError(
                    f"finalized keyframe has unexpected size {image.size}: "
                    f"{destination}"
                )
        scenes.append(
            {
                "scene_id": scene_id,
                "name": destination.stem,
                "path": destination.resolve().as_posix(),
                "sha256": digest,
                "reference_sha256": digest,
                "prompt_sha256": hashlib.sha256(
                    str(shot_rows[scene_id]["video_prompt"]).encode("utf-8")
                ).hexdigest(),
                "status": "approved",
                "candidate_id": selection.get("candidate_id"),
                "candidate_source": selection.get("candidate_source"),
                "approved_at": selection.get("finalized_at"),
                "approval_source": "keyframe-review-finalization-ledger",
                "review_operator": selection.get("operator"),
            }
        )

    identity_destination = output_root / "identity"
    for name in (
        "identity_manifest.json",
        "identity_baseline_report.json",
        "pairwise_similarity.json",
    ):
        source = identity_source / name
        if not source.is_file():
            raise FileNotFoundError(f"identity evidence is missing: {source}")
    shutil.copytree(identity_source, identity_destination, dirs_exist_ok=True)
    identity_manifest = identity_destination / "identity_manifest.json"
    identity_hash = hashlib.sha256(identity_manifest.read_bytes()).hexdigest()

    shutil.copy2(scene_casts_source, output_root / "scene_casts.json")
    shot_rows = base.read_csv(shots_source)
    for shot in shot_rows:
        scene_id = str(shot["scene_id"]).zfill(2)
        shot["asset"] = (
            Path("keyframes") / destination_by_scene[scene_id].name
        ).as_posix()
        local_motion = str(shot.get("local_motion") or "").strip().lower()
        fallback_motion = str(shot.get("motion") or "").strip().lower()
        shot["local_motion"] = (
            local_motion
            if local_motion in LOCAL_MOTIONS
            else fallback_motion
            if fallback_motion in LOCAL_MOTIONS
            else "push"
        )
    video_shots = output_root / "shots.csv"
    base.write_csv(video_shots, shot_rows)
    approved_manifest = output_root / "approved_keyframes_v5.json"
    atomic_json(
        approved_manifest,
        {
            "schema_version": 3,
            "approved_at": ledger.get("updated_at"),
            "episode": 610,
            "episode_title": "夏言弃市",
            "status": "complete",
            "source_version": "keyframe-review-finalized",
            "identity_manifest_sha256": identity_hash,
            "scene_count": len(scenes),
            "scenes": scenes,
        },
    )
    generation_manifest = output_root / "generation_manifest.json"
    atomic_json(
        generation_manifest,
        {
            "schema_version": 1,
            "status": "complete",
            "episode": 610,
            "source": "keyframe-review-finalization-ledger",
            "scenes": [
                {
                    "scene_id": scene["scene_id"],
                    "path": scene["path"],
                    "sha256": scene["sha256"],
                    "status": "approved",
                }
                for scene in scenes
            ],
        },
    )
    qa_implementation = REPOSITORY_ROOT / "scripts" / "keyframe_qa_v3.py"
    approved_document = json.loads(
        approved_manifest.read_text(encoding="utf-8")
    )
    approved_document["generation_manifest_sha256"] = base.sha256_file(
        generation_manifest
    )
    approved_document["qa_implementation_sha256"] = base.sha256_file(
        qa_implementation
    )
    atomic_json(approved_manifest, approved_document)
    result = {
        "schema_version": 1,
        "episode": 610,
        "scene_count": len(scenes),
        "approved_manifest": approved_manifest.resolve().as_posix(),
        "generation_manifest": generation_manifest.resolve().as_posix(),
        "identity_root": identity_destination.resolve().as_posix(),
        "identity_manifest_sha256": identity_hash,
        "scene_casts": (output_root / "scene_casts.json").resolve().as_posix(),
        "shots_csv": video_shots.resolve().as_posix(),
    }
    atomic_json(output_root / "video_inputs_report.json", result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Prepare approved 610 keyframes and identity evidence for V5."
    )
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--finalization-ledger",
        type=Path,
        default=FINALIZATION_LEDGER,
    )
    parser.add_argument("--identity-source", type=Path, default=IDENTITY_SOURCE)
    parser.add_argument(
        "--scene-casts",
        type=Path,
        default=SCENE_CASTS_SOURCE,
    )
    parser.add_argument("--shots", type=Path, default=SHOTS_SOURCE)
    args = parser.parse_args()
    result = prepare(
        output_root=args.output_root.resolve(),
        finalization_ledger=args.finalization_ledger.resolve(),
        identity_source=args.identity_source.resolve(),
        scene_casts_source=args.scene_casts.resolve(),
        shots_source=args.shots.resolve(),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any, Mapping

from PIL import Image

from scripts import build_610_620_keyframes as base


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LEDGER = (
    REPOSITORY_ROOT
    / "review"
    / "keyframe_review"
    / "state"
    / "finalizations.json"
)
LOCAL_MOTIONS = {"push", "pull", "left", "right", "up", "down", "still"}


def atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.part")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def _resolve_repo_path(value: str | Path, repo_root: Path) -> Path:
    path = Path(value)
    return path if path.is_absolute() else repo_root / path


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _selection_records_from_ledger(
    *,
    episode: int,
    required_scene_ids: set[str],
    finalization_ledger: Path,
    repo_root: Path,
) -> dict[str, dict[str, Any]]:
    ledger = _load_json(finalization_ledger)
    selections = ledger.get("selections")
    if not isinstance(selections, dict):
        raise ValueError(f"finalization ledger has no selections: {finalization_ledger}")
    records: dict[str, dict[str, Any]] = {}
    prefix = f"{episode}:"
    for key, value in selections.items():
        if not str(key).startswith(prefix) or not isinstance(value, dict):
            continue
        scene_id = str(key)[len(prefix) :].zfill(2)
        final_path = _resolve_repo_path(str(value.get("final_path") or ""), repo_root)
        records[scene_id] = {
            **value,
            "scene_id": scene_id,
            "resolved_final_path": final_path,
            "approval_source": "keyframe-review-finalization-ledger",
        }
    missing = sorted(required_scene_ids - set(records))
    if missing:
        raise ValueError(
            f"{episode} finalization ledger is missing required scenes: {missing}"
        )
    extra = sorted(set(records) - required_scene_ids)
    if extra:
        raise ValueError(
            f"{episode} finalization ledger has scenes absent from shots.csv: {extra}"
        )
    return records


def _selection_records_from_explicit_operator_approval(
    *,
    episode: int,
    required_scene_ids: set[str],
    shots_source: Path,
    approval_source: str,
    approval_operator: str,
) -> dict[str, dict[str, Any]]:
    review_manifest = shots_source.parent / "keyframes" / "qa" / "review_manifest.json"
    document = _load_json(review_manifest)
    scenes = document.get("scenes")
    if not isinstance(scenes, list):
        raise ValueError(f"review manifest has no scenes list: {review_manifest}")
    by_scene: dict[str, dict[str, Any]] = {}
    for scene in scenes:
        if not isinstance(scene, dict):
            continue
        scene_id = str(scene.get("scene_id") or "").zfill(2)
        if scene_id:
            by_scene[scene_id] = scene
    missing = sorted(required_scene_ids - set(by_scene))
    if missing:
        raise ValueError(
            f"{episode} review manifest is missing required scenes: {missing}"
        )
    records: dict[str, dict[str, Any]] = {}
    for scene_id in sorted(required_scene_ids):
        scene = by_scene[scene_id]
        path_value = str(scene.get("path") or "").strip()
        if not path_value:
            raise ValueError(f"{episode}:{scene_id} review manifest has no path")
        final_path = Path(path_value)
        if not final_path.is_file():
            raise FileNotFoundError(
                f"{episode}:{scene_id} keyframe is missing: {final_path}"
            )
        records[scene_id] = {
            "scene_id": scene_id,
            "candidate_id": scene.get("candidate_id"),
            "candidate_source": scene.get("approval_source")
            or "operator-explicit-finalized-keyframes",
            "final_path": final_path.as_posix(),
            "resolved_final_path": final_path,
            "sha256": str(scene.get("sha256") or "").lower(),
            "finalized_at": None,
            "operator": approval_operator,
            "approval_source": approval_source,
            "approval_note": approval_source,
        }
    return records


def prepare(
    *,
    episode: int,
    output_root: Path,
    finalization_ledger: Path = DEFAULT_LEDGER,
    scene_casts_source: Path | None = None,
    shots_source: Path | None = None,
    repo_root: Path = REPOSITORY_ROOT,
    allow_explicit_operator_approval: str = "",
    approval_operator: str = "operator",
) -> dict[str, Any]:
    episode = int(episode)
    if episode <= 0:
        raise ValueError("episode must be positive")
    repo_root = repo_root.resolve()
    if shots_source is None:
        shots_source = repo_root / "productions" / f"{episode}_keyframes_v5" / "shots.csv"
    if scene_casts_source is None:
        scene_casts_source = shots_source.parent / "scene_casts.json"
    shots_source = shots_source.resolve()
    scene_casts_source = scene_casts_source.resolve()
    if not shots_source.is_file():
        raise FileNotFoundError(f"shots CSV is missing: {shots_source}")
    if not scene_casts_source.is_file():
        raise FileNotFoundError(f"scene casts are missing: {scene_casts_source}")

    shot_rows = base.read_csv(shots_source)
    rows_by_scene: dict[str, dict[str, str]] = {}
    required_scene_ids: set[str] = set()
    for row in shot_rows:
        scene_id = str(row.get("scene_id") or "").zfill(2)
        if not scene_id:
            raise ValueError(f"shot row has no scene_id: {row}")
        required_scene_ids.add(scene_id)
        rows_by_scene[scene_id] = row

    selections: dict[str, dict[str, Any]] = {}
    try:
        selections = _selection_records_from_ledger(
            episode=episode,
            required_scene_ids=required_scene_ids,
            finalization_ledger=finalization_ledger,
            repo_root=repo_root,
        )
    except ValueError as ledger_error:
        if not allow_explicit_operator_approval:
            raise
        selections = _selection_records_from_explicit_operator_approval(
            episode=episode,
            required_scene_ids=required_scene_ids,
            shots_source=shots_source,
            approval_source=allow_explicit_operator_approval,
            approval_operator=approval_operator,
        )
        ledger_error_message = str(ledger_error)
    else:
        ledger_error_message = ""

    output_root = output_root.resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    keyframe_dir = output_root / "keyframes"
    keyframe_dir.mkdir(parents=True, exist_ok=True)
    scenes: list[dict[str, Any]] = []
    destination_by_scene: dict[str, Path] = {}
    for scene_id in sorted(selections):
        selection = selections[scene_id]
        source = Path(str(selection["resolved_final_path"]))
        if not source.is_file():
            raise FileNotFoundError(
                f"{episode}:{scene_id} finalized keyframe is missing: {source}"
            )
        destination = keyframe_dir / source.name
        shutil.copy2(source, destination)
        digest = base.sha256_file(destination)
        expected = str(selection.get("sha256") or "").lower()
        if expected != digest:
            raise ValueError(
                f"{episode}:{scene_id} finalized keyframe hash mismatch: {destination}"
            )
        with Image.open(destination) as image:
            image.load()
            if image.size != (1920, 1080):
                raise ValueError(
                    f"{episode}:{scene_id} finalized keyframe has unexpected size "
                    f"{image.size}: {destination}"
                )
        shot = rows_by_scene[scene_id]
        scenes.append(
            {
                "scene_id": scene_id,
                "name": destination.stem,
                "path": destination.as_posix(),
                "sha256": digest,
                "reference_sha256": digest,
                "prompt_sha256": hashlib.sha256(
                    str(shot.get("video_prompt") or "").encode("utf-8")
                ).hexdigest(),
                "status": "approved",
                "candidate_id": selection.get("candidate_id"),
                "candidate_source": selection.get("candidate_source"),
                "approved_at": selection.get("finalized_at"),
                "approval_source": selection.get("approval_source"),
                "approval_note": selection.get("approval_note"),
                "review_operator": selection.get("operator"),
            }
        )
        destination_by_scene[scene_id] = destination

    scene_casts_destination = output_root / "scene_casts.json"
    shutil.copy2(scene_casts_source, scene_casts_destination)
    scene_contracts_source = shots_source.parent / "scene_contracts.json"
    scene_contracts_destination = output_root / "scene_contracts.json"
    if scene_contracts_source.is_file():
        shutil.copy2(scene_contracts_source, scene_contracts_destination)

    prepared_shots: list[dict[str, str]] = []
    for original in shot_rows:
        shot = dict(original)
        scene_id = str(shot.get("scene_id") or "").zfill(2)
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
        prepared_shots.append(shot)
    video_shots = output_root / "shots.csv"
    base.write_csv(video_shots, prepared_shots)

    review_document = _load_json(shots_source.parent / "keyframes" / "qa" / "review_manifest.json")
    approved_manifest = output_root / "approved_keyframes_v5.json"
    atomic_json(
        approved_manifest,
        {
            "schema_version": 3,
            "approved_at": max(
                (
                    str(scene.get("approved_at") or "")
                    for scene in scenes
                    if scene.get("approved_at")
                ),
                default=None,
            ),
            "episode": episode,
            "status": "complete",
            "source_version": (
                "keyframe-review-finalized"
                if not ledger_error_message
                else "operator-explicit-finalized-keyframes"
            ),
            "approval_provenance": {
                "ledger": str(finalization_ledger),
                "ledger_limitation": ledger_error_message,
                "operator_note": (
                    allow_explicit_operator_approval
                    if ledger_error_message
                    else ""
                ),
                "review_manifest": str(
                    shots_source.parent / "keyframes" / "qa" / "review_manifest.json"
                ),
                "review_manifest_status": review_document.get("status"),
            },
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
            "episode": episode,
            "source": (
                "keyframe-review-finalization-ledger"
                if not ledger_error_message
                else "operator-explicit-finalized-keyframes"
            ),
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
    qa_implementation = repo_root / "scripts" / "keyframe_qa_v3.py"
    approved_document = _load_json(approved_manifest)
    approved_document["generation_manifest_sha256"] = base.sha256_file(
        generation_manifest
    )
    approved_document["qa_implementation_sha256"] = base.sha256_file(
        qa_implementation
    )
    atomic_json(approved_manifest, approved_document)

    result = {
        "schema_version": 1,
        "episode": episode,
        "scene_count": len(scenes),
        "shot_count": len(prepared_shots),
        "approval_source": approved_document["source_version"],
        "approval_provenance": approved_document["approval_provenance"],
        "approved_manifest": approved_manifest.as_posix(),
        "generation_manifest": generation_manifest.as_posix(),
        "scene_casts": scene_casts_destination.as_posix(),
        "scene_contracts": (
            scene_contracts_destination.as_posix()
            if scene_contracts_destination.is_file()
            else ""
        ),
        "shots_csv": video_shots.as_posix(),
    }
    atomic_json(output_root / "video_inputs_report.json", result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Prepare review-finalized keyframes and shots for a V5 local-video "
            "production."
        )
    )
    parser.add_argument("--episode", type=int, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--finalization-ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--scene-casts", type=Path)
    parser.add_argument("--shots", type=Path)
    parser.add_argument("--repo-root", type=Path, default=REPOSITORY_ROOT)
    parser.add_argument(
        "--allow-explicit-operator-approval",
        default="",
        help=(
            "Use the current review-manifest keyframes only when the operator "
            "has explicitly designated them as finalized. The exact note is "
            "recorded in the approved manifest."
        ),
    )
    parser.add_argument("--approval-operator", default="operator")
    args = parser.parse_args()
    result = prepare(
        episode=args.episode,
        output_root=args.output_root,
        finalization_ledger=args.finalization_ledger.resolve(),
        scene_casts_source=(
            args.scene_casts.resolve() if args.scene_casts is not None else None
        ),
        shots_source=args.shots.resolve() if args.shots is not None else None,
        repo_root=args.repo_root.resolve(),
        allow_explicit_operator_approval=args.allow_explicit_operator_approval,
        approval_operator=args.approval_operator,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

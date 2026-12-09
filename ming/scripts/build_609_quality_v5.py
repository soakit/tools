from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))
DEFAULT_SOURCE_ROOT = REPOSITORY_ROOT / "productions" / "609_quality_v4"
DEFAULT_OUTPUT_ROOT = REPOSITORY_ROOT / "productions" / "609_quality_v5"
DEFAULT_SHOTS_REVIEW = REPOSITORY_ROOT / "tmp" / "v5_shots_review.csv"
SHOT_COUNT = 75
SCENE_COUNT = 60
VERSIONED_SHOT_FIELDS = (
    "shot",
    "shot_id",
    "start_sec",
    "end_sec",
    "duration_sec",
    "scene_id",
    "scene_title",
    "asset",
    "motion",
    "local_motion",
    "duration_api",
)
STRUCTURAL_SHOT_FIELDS = (
    "shot",
    "shot_id",
    "start_sec",
    "end_sec",
    "duration_sec",
    "scene_id",
    "scene_title",
    "asset",
    "duration_api",
)
VIDEO_PROMPT_SUFFIX = (
    "保持同一人物脸型、服饰、帽子和场景，镜头稳定，动作自然；"
    "不新增人物，不改变构图，不生成文字或水印。"
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_json(path: Path) -> dict[str, Any]:
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError(f"expected a JSON object: {path}")
    return document


def write_json(path: Path, document: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: Iterable[Mapping[str, Any]]) -> None:
    materialized = list(rows)
    if not materialized:
        raise ValueError(f"cannot write an empty CSV: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(materialized[0]))
        writer.writeheader()
        writer.writerows(materialized)


def resolve_source_path(value: str, source_root: Path) -> Path:
    path = Path(value).expanduser()
    candidates = [path] if path.is_absolute() else [
        REPOSITORY_ROOT / path,
        source_root / path,
        source_root / "keyframes" / path,
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise FileNotFoundError(f"approved keyframe is missing: {value}")


def validate_shot_review(
    source_shots_path: Path,
    review_path: Path,
) -> list[dict[str, str]]:
    source_rows = read_csv(source_shots_path)
    review_rows = read_csv(review_path)
    if len(source_rows) != SHOT_COUNT or len(review_rows) != SHOT_COUNT:
        raise ValueError(
            f"shot review requires {SHOT_COUNT} rows, "
            f"found source={len(source_rows)} review={len(review_rows)}"
        )
    if review_rows and any(field not in review_rows[0] for field in VERSIONED_SHOT_FIELDS):
        missing = sorted(set(VERSIONED_SHOT_FIELDS) - set(review_rows[0]))
        raise ValueError(f"shot review is missing fields: {missing}")
    for index, (source, review) in enumerate(
        zip(source_rows, review_rows, strict=True),
        1,
    ):
        for field in STRUCTURAL_SHOT_FIELDS:
            if str(source.get(field, "")) != str(review.get(field, "")):
                raise ValueError(
                    f"shot review mismatch at row {index} field {field}: "
                    f"{review.get(field)!r} != {source.get(field)!r}"
                )
        for field in ("motion", "local_motion"):
            if not str(review.get(field, "")).strip():
                raise ValueError(
                    f"shot review row {index} has an empty {field}"
                )
    shot_ids = [row["shot_id"] for row in review_rows]
    if len(set(shot_ids)) != SHOT_COUNT:
        raise ValueError("shot review shot ids must be unique")
    return review_rows


def merge_shot_review(
    source_rows: list[dict[str, str]],
    review_rows: list[dict[str, str]],
) -> list[dict[str, Any]]:
    source_by_id = {row["shot_id"]: row for row in source_rows}
    merged: list[dict[str, Any]] = []
    for review in review_rows:
        shot_id = review["shot_id"]
        source = source_by_id[shot_id]
        row: dict[str, Any] = {
            **source,
            **{
                field: review[field]
                for field in (
                    "shot",
                    "shot_id",
                    "start_sec",
                    "end_sec",
                    "duration_sec",
                    "scene_id",
                    "scene_title",
                    "asset",
                    "motion",
                    "local_motion",
                    "duration_api",
                )
            },
        }
        row["video_prompt"] = (
            "首帧严格锁定。"
            + str(row["motion"]).strip()
            + VIDEO_PROMPT_SUFFIX
        )
        merged.append(row)
    return merged


def load_approved_scenes(path: Path) -> list[dict[str, Any]]:
    document = read_json(path)
    scenes = document.get("scenes")
    if not isinstance(scenes, list) or len(scenes) != SCENE_COUNT:
        raise ValueError(f"approved keyframes must contain {SCENE_COUNT} scenes")
    scene_ids: set[str] = set()
    validated: list[dict[str, Any]] = []
    for entry in scenes:
        if not isinstance(entry, dict):
            raise ValueError("approved keyframe scene must be an object")
        scene_id = str(entry.get("scene_id") or "").strip()
        if not scene_id or scene_id in scene_ids:
            raise ValueError("approved keyframe scene ids must be unique")
        if entry.get("status") != "approved":
            raise ValueError(f"scene {scene_id} is not approved")
        if not str(entry.get("name") or "").strip():
            raise ValueError(f"scene {scene_id} has no name")
        if not str(entry.get("sha256") or "").strip():
            raise ValueError(f"scene {scene_id} has no SHA-256")
        scene_ids.add(scene_id)
        validated.append(entry)
    return validated


def validate_keyframe(
    source: Path,
    expected_sha256: str,
) -> tuple[int, int]:
    if sha256(source).lower() != expected_sha256.lower():
        raise ValueError(f"approved keyframe SHA-256 mismatch: {source}")
    try:
        from PIL import Image
    except ImportError as error:
        raise RuntimeError("Pillow is required to validate keyframe dimensions") from error
    with Image.open(source) as image:
        image.verify()
    with Image.open(source) as image:
        width, height = image.size
    if width <= 0 or height <= 0:
        raise ValueError(f"invalid keyframe dimensions: {source}")
    return width, height


def place_reusable_file(
    source: Path,
    destination: Path,
    mode: str,
    *,
    replace_existing: bool = False,
) -> str:
    destination.parent.mkdir(parents=True, exist_ok=True)
    replaced = False
    if destination.is_file() and sha256(destination) == sha256(source):
        return "existing-copy"
    if destination.exists() and not replace_existing:
        raise FileExistsError(f"destination differs and will not be overwritten: {destination}")
    if destination.exists():
        backup = (
            destination.parent
            / "_superseded"
            / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            / destination.name
        )
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(destination, backup)
        destination.unlink()
        replaced = True
    if mode == "hardlink":
        try:
            os.link(source, destination)
            return "hardlink"
        except OSError:
            pass
    shutil.copy2(source, destination)
    if sha256(destination) != sha256(source):
        raise RuntimeError(f"copied file hash mismatch: {destination}")
    return "replaced-copy" if replaced else "copy"


def build_reused_keyframes(
    *,
    source_root: Path,
    output_root: Path,
    approved_path: Path,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    approved_document = read_json(approved_path)
    approved_scenes = load_approved_scenes(approved_path)
    ledger: list[dict[str, Any]] = []
    destination_by_scene: dict[str, Path] = {}
    for scene in approved_scenes:
        scene_id = str(scene["scene_id"])
        source = resolve_source_path(str(scene["path"]), source_root)
        width, height = validate_keyframe(source, str(scene["sha256"]))
        destination = output_root / "keyframes" / source.name
        action = place_reusable_file(
            source,
            destination,
            "copy",
            replace_existing=True,
        )
        destination_by_scene[scene_id] = destination
        ledger.append(
            {
                "scene_id": scene_id,
                "name": scene["name"],
                "source": str(source),
                "destination": str(destination),
                "sha256": sha256(destination).lower(),
                "width": width,
                "height": height,
                "decision": "reused",
                "reuse_mode": action,
                "replaced_previous": action == "replaced-copy",
            }
        )

    generation_source = source_root / "keyframes" / "qa" / "generation_manifest.json"
    generation = read_json(generation_source)
    generation_scenes = generation.get("scenes")
    if not isinstance(generation_scenes, list) or len(generation_scenes) != SCENE_COUNT:
        raise ValueError("source generation manifest must contain 60 scenes")
    rewritten_generation: list[dict[str, Any]] = []
    for entry in generation_scenes:
        if not isinstance(entry, dict):
            raise ValueError("generation manifest scene must be an object")
        scene_id = str(entry.get("scene_id") or "").strip()
        destination = destination_by_scene.get(scene_id)
        if destination is None:
            raise ValueError(f"generation manifest scene {scene_id} is not approved")
        rewritten_generation.append(
            {
                **entry,
                "v5_source_path": str(entry.get("path") or ""),
                "path": str(destination),
            }
        )
    generation_v5 = {
        **generation,
        "created_at": utc_now(),
        "source_version": "v4",
        "scenes": rewritten_generation,
    }
    generation_path = output_root / "keyframes" / "qa" / "generation_manifest.json"
    write_json(generation_path, generation_v5)

    rewritten_approved = []
    for scene in approved_scenes:
        scene_id = str(scene["scene_id"])
        rewritten_approved.append(
            {
                **scene,
                "v5_source_path": scene["path"],
                "path": str(destination_by_scene[scene_id]),
            }
        )
    approved_v5 = {
        **approved_document,
        "schema_version": 3,
        "approved_at": utc_now(),
        "source_version": "v4",
        "generation_manifest_sha256": sha256(generation_path),
        "scenes": rewritten_approved,
    }
    approved_v5_path = output_root / "keyframes" / "qa" / "approved_keyframes_v5.json"
    write_json(approved_v5_path, approved_v5)

    summary = {
        "schema_version": 1,
        "created_at": utc_now(),
        "source_approved_path": str(approved_path),
        "source_approved_sha256": sha256(approved_path),
        "approved_keyframes": str(approved_v5_path),
        "approved_keyframes_sha256": sha256(approved_v5_path),
        "generation_manifest": str(generation_path),
        "generation_manifest_sha256": sha256(generation_path),
        "scenes": len(ledger),
        "reused": len(ledger),
        "generated": 0,
        "ledger": ledger,
    }
    ledger_path = output_root / "keyframes" / "qa" / "reuse_ledger.json"
    write_json(ledger_path, summary)
    return ledger, summary


def rewrite_identity_state(
    source_state_path: Path,
    output_root: Path,
    clip_sources: Mapping[str, Path],
    *,
    skip_shots: Iterable[str] = (),
) -> Path:
    state = read_json(source_state_path)
    if len(state) != SHOT_COUNT:
        raise ValueError(f"video identity state must contain {SHOT_COUNT} tasks")
    rewritten: dict[str, Any] = {}
    skipped = {str(value) for value in skip_shots}
    for shot_id, raw_entry in state.items():
        if shot_id in skipped:
            continue
        if not isinstance(raw_entry, dict):
            raise ValueError(f"video identity state entry is not an object: {shot_id}")
        source_clip = clip_sources.get(shot_id)
        if source_clip is None:
            raise ValueError(f"missing reusable video clip for {shot_id}")
        entry = dict(raw_entry)
        entry["output"] = str(output_root / "video_api" / "A" / source_clip.name)
        entry["downloaded_video"] = entry["output"]
        entry["downloaded_sha256"] = sha256(source_clip).lower()
        entry["v4_source_output"] = raw_entry.get("output")
        rewritten[shot_id] = entry
    destination = output_root / "video_api" / "A" / "_video_state.json"
    write_json(destination, rewritten)
    return destination


def seed_assembly_cache(
    *,
    source_root: Path,
    output_root: Path,
    versions: Iterable[str] = ("A", "B", "C"),
    skip_shots: Iterable[str] = (),
) -> dict[str, Any]:
    from scripts import assemble_video

    shots = assemble_video.load_shots(output_root / "shots.csv")
    skipped = {str(value) for value in skip_shots}
    seeded: dict[str, Any] = {}
    for version in versions:
        normalized = version.upper()
        if normalized not in {"A", "B", "C"}:
            raise ValueError(f"unsupported assembly version: {version}")
        video_manifest = output_root / f"video_{normalized}_v5.csv"
        selected = assemble_video.load_selected_api_shots(video_manifest)
        plan = assemble_video.build_render_plan(
            shots,
            selected,
            output_root / "video_api" / "A",
            output_root / "keyframes",
            fps=30,
        )
        plan, transitions = assemble_video.annotate_continuity_anchors(plan)
        plan, api_fit = assemble_video.fit_plan_to_api_durations(plan, fps=30)
        source_work = source_root / "assembly_aligned" / normalized
        output_work = output_root / "assembly" / normalized
        clips_dir = output_work / "clips"
        clips_dir.mkdir(parents=True, exist_ok=True)
        state: dict[str, Any] = {}
        for item in plan:
            shot_id = str(item["shot_id"])
            if shot_id in skipped:
                continue
            source_clip = source_work / "clips" / f"{shot_id}.mp4"
            if not source_clip.is_file() or source_clip.stat().st_size < 1024:
                raise FileNotFoundError(
                    f"approved v4 assembly clip is missing: {source_clip}"
                )
            output_clip = clips_dir / f"{shot_id}.mp4"
            if (
                not output_clip.is_file()
                or sha256(output_clip) != sha256(source_clip)
            ):
                shutil.copy2(source_clip, output_clip)
            source = Path(item["source"]).resolve(strict=False)
            if not source.is_file():
                raise FileNotFoundError(f"assembly source is missing: {source}")
            state[shot_id] = {
                "status": "rendered",
                "mode": item["mode"],
                "source": str(source),
                "source_sha256": sha256(source),
                "render_contract_sha256": assemble_video.render_contract_sha256(
                    item,
                    1920,
                    1080,
                    30,
                ),
                "output": str(output_clip.resolve()),
                "frames": item["frames"],
                "bytes": output_clip.stat().st_size,
                "rendered_at": utc_now(),
                "v5_cache_source": str(source_clip),
            }
        document = {
            "version": f"第609集_夏言的死穴_{normalized}_v5",
            "updated_at": utc_now(),
            "plan": {
                "shots": len(plan),
                "api": sum(item["mode"] == "api" for item in plan),
                "local": sum(item["mode"] == "local" for item in plan),
                "frames": sum(item["frames"] for item in plan),
                "fps": 30,
                "width": 1920,
                "height": 1080,
            },
            "shots": state,
            "completed": len(state),
        }
        write_json(output_work / "_assembly_state.json", document)
        seeded[normalized] = {
            "clips": len(state),
            "api": document["plan"]["api"],
            "local": document["plan"]["local"],
            "continuity_anchors": len(transitions),
            "api_fit": len(api_fit),
        }
    report = {
        "schema_version": 1,
        "created_at": utc_now(),
        "source_root": str(source_root),
        "output_root": str(output_root),
        "versions": seeded,
    }
    write_json(output_root / "assembly" / "_seed_report.json", report)
    return report


def prepare(
    *,
    source_root: Path,
    output_root: Path,
    shots_review: Path,
    video_reuse_mode: str,
    seed_cache: bool = False,
) -> dict[str, Any]:
    source_root = source_root.resolve()
    output_root = output_root.resolve()
    shots_review = shots_review.resolve()
    source_shots = source_root / "shots.csv"
    approved_source = source_root / "keyframes" / "qa" / "approved_keyframes_v3.json"
    source_state = source_root / "video_api" / "A_aligned" / "_video_state.json"
    source_clip_dir = source_root / "video_api" / "A_aligned"
    for required in (source_shots, approved_source, source_state, source_clip_dir):
        if not required.exists():
            raise FileNotFoundError(f"required v4 source is missing: {required}")

    output_root.mkdir(parents=True, exist_ok=True)
    source_shot_rows = read_csv(source_shots)
    review_rows = validate_shot_review(source_shots, shots_review)
    merged_shots = merge_shot_review(source_shot_rows, review_rows)
    write_csv(output_root / "shots.csv", merged_shots)
    for name in ("scene_casts.json", "scene_contracts.json"):
        source = source_root / name
        if source.is_file():
            shutil.copy2(source, output_root / name)
    identity_source = source_root / "identity"
    if identity_source.is_dir():
        shutil.copytree(
            identity_source,
            output_root / "identity",
            dirs_exist_ok=True,
        )

    keyframe_ledger, keyframe_summary = build_reused_keyframes(
        source_root=source_root,
        output_root=output_root,
        approved_path=approved_source,
    )
    changed_scenes = {
        str(entry["scene_id"])
        for entry in keyframe_ledger
        if entry.get("replaced_previous")
    }
    changed_motion_shots = {
        row["shot_id"]
        for index, row in enumerate(merged_shots)
        if (
            row["motion"] != source_shot_rows[index]["motion"]
            or row["local_motion"] != source_shot_rows[index]["local_motion"]
        )
    }
    changed_scenes.update(
        str(row["scene_id"])
        for row in merged_shots
        if row["shot_id"] in changed_motion_shots
    )
    regenerate_shots = {
        str(row["shot_id"])
        for row in merged_shots
        if str(row["scene_id"]) in changed_scenes
    } | changed_motion_shots

    from scripts import build_609_quality_v4 as v4_builder

    scene_casts = read_json(output_root / "scene_casts.json")
    manifest_report = v4_builder.write_video_manifests(
        output_root,
        merged_shots,
        scene_casts,
        filename_suffix="_v5",
    )

    clip_sources: dict[str, Path] = {}
    clip_ledger: list[dict[str, Any]] = []
    for index in range(1, SHOT_COUNT + 1):
        shot_id = f"609_s{index:03d}"
        source = source_clip_dir / f"{shot_id}.mp4"
        if not source.is_file() or source.stat().st_size < 1024:
            raise FileNotFoundError(f"reusable video clip is missing: {source}")
        destination = output_root / "video_api" / "A" / source.name
        if shot_id in regenerate_shots:
            if destination.exists():
                destination.unlink()
            clip_ledger.append(
                {
                    "shot_id": shot_id,
                    "source": str(source),
                    "destination": str(destination),
                    "bytes": 0,
                    "sha256": "",
                    "decision": "regenerate",
                    "reuse_mode": "none",
                    "reason": (
                        "approved keyframe changed"
                        if str(
                            merged_shots[index - 1]["scene_id"]
                        ) in changed_scenes
                        else "v5 motion override"
                    ),
                }
            )
            continue
        action = place_reusable_file(source, destination, video_reuse_mode)
        clip_sources[shot_id] = destination
        clip_ledger.append(
            {
                "shot_id": shot_id,
                "source": str(source),
                "destination": str(destination),
                "bytes": destination.stat().st_size,
                "sha256": sha256(destination),
                "decision": "reused",
                "reuse_mode": action,
            }
        )

    identity_state = rewrite_identity_state(
        source_state,
        output_root,
        clip_sources,
        skip_shots=regenerate_shots,
    )
    video_summary = {
        "schema_version": 1,
        "created_at": utc_now(),
        "source_clip_dir": str(source_clip_dir),
        "source_identity_state": str(source_state),
        "source_identity_state_sha256": sha256(source_state),
        "v5_identity_state": str(identity_state),
        "v5_identity_state_sha256": sha256(identity_state),
        "clips": len(clip_ledger),
        "reused": sum(entry["decision"] == "reused" for entry in clip_ledger),
        "generated": 0,
        "needs_generation": sorted(regenerate_shots),
        "ledger": clip_ledger,
    }
    write_json(output_root / "video_api" / "A" / "_reuse_ledger.json", video_summary)

    report = {
        "schema_version": 1,
        "status": "prepared",
        "created_at": utc_now(),
        "source_root": str(source_root),
        "output_root": str(output_root),
        "shots_review": str(shots_review),
        "shots_review_sha256": sha256(shots_review),
        "shot_count": SHOT_COUNT,
        "scene_count": SCENE_COUNT,
        "shot_overrides": [
            {
                "shot": row["shot"],
                "shot_id": row["shot_id"],
                "motion_source": source_shot_rows[index]["motion"],
                "motion_v5": row["motion"],
                "local_motion_source": source_shot_rows[index]["local_motion"],
                "local_motion_v5": row["local_motion"],
            }
            for index, row in enumerate(merged_shots)
            if (
                row["motion"] != source_shot_rows[index]["motion"]
                or row["local_motion"] != source_shot_rows[index]["local_motion"]
            )
        ],
        "video_manifests": manifest_report,
        "keyframes_reused": len(keyframe_ledger),
        "keyframes_generated": keyframe_summary["generated"],
        "video_clips_reused": sum(
            entry["decision"] == "reused" for entry in clip_ledger
        ),
        "video_clips_generated": 0,
        "changed_scenes": sorted(changed_scenes),
        "regenerate_shots": sorted(regenerate_shots),
        "approved_keyframes": str(
            output_root / "keyframes" / "qa" / "approved_keyframes_v5.json"
        ),
        "identity_state": str(identity_state),
    }
    write_json(output_root / "_plan_report.json", report)
    if seed_cache:
        seed_report = seed_assembly_cache(
            source_root=source_root,
            output_root=output_root,
            skip_shots=regenerate_shots,
        )
        report["assembly_cache"] = seed_report
        write_json(output_root / "_plan_report.json", report)
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Prepare episode 609 V5 from approved V4 assets."
    )
    parser.add_argument("--source-root", type=Path, default=DEFAULT_SOURCE_ROOT)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--shots-review", type=Path, default=DEFAULT_SHOTS_REVIEW)
    parser.add_argument(
        "--video-reuse-mode",
        choices=("hardlink", "copy"),
        default="hardlink",
    )
    parser.add_argument(
        "--seed-assembly-cache",
        action="store_true",
        help="Seed V5 assembly clips from the approved V4 assembly cache.",
    )
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = prepare(
        source_root=args.source_root,
        output_root=args.output_root,
        shots_review=args.shots_review,
        video_reuse_mode=args.video_reuse_mode,
        seed_cache=args.seed_assembly_cache,
    )
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

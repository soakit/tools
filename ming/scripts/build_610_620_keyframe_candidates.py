from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import shutil
from pathlib import Path
from typing import Any, Mapping, Sequence

from PIL import Image, ImageDraw, ImageFont

from scripts import build_610_620_keyframes as base


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PLAN = REPOSITORY_ROOT / "tmp" / "610_620_keyframes_plan.json"
INDEX_ROOT = REPOSITORY_ROOT / "productions" / "610_620_keyframes_v5"
STAGING_ROOT = INDEX_ROOT / "candidate_staging"
EXTRA_MANIFEST = STAGING_ROOT / "candidates_extra.csv"
STATE_FILE = STAGING_ROOT / "generation_state.jsonl"
CANDIDATE_PLAN = REPOSITORY_ROOT / "tmp" / "610_620_keyframe_candidates_plan.json"
CANDIDATE_AUDIT = REPOSITORY_ROOT / "tmp" / "610_620_keyframe_candidates_audit.json"
CANDIDATE_INDEX = INDEX_ROOT / "keyframe_candidates_index.csv"

VARIANTS = {
    2: {
        "provider": "new-api-image",
        "model": "gpt-image-2.6-flare",
        "direction": (
            "候选构图A：更紧凑的中近景，把主角色或核心动作放在视觉中心，"
            "减少无关背景，突出表情、身份和戏剧冲突；保持原剧情动作与人物关系。"
        ),
    },
    3: {
        "provider": "new-api-image",
        "model": "gpt-image-2.6",
        "direction": (
            "候选构图B：更宽阔的横向叙事全景，增加时代建筑、陈设和环境层次，"
            "主角色仍位于明确视觉焦点，身份服饰清楚；保持原剧情动作与人物关系。"
        ),
    },
}


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.part")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def _prompt_with_direction(prompt: str, direction: str) -> str:
    separator = "候选构图约束："
    if separator in prompt:
        prefix = prompt.split(separator, 1)[0]
    else:
        prefix = prompt
    combined = f"{prefix}{separator}{direction}"
    if len(combined) > 1590:
        combined = combined[:1586].rstrip("，。；： ") + "。"
    return combined


def build_candidate_plan(plan_path: Path) -> dict[str, Any]:
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    STAGING_ROOT.mkdir(parents=True, exist_ok=True)
    extra_rows: list[dict[str, Any]] = []
    scenes: list[dict[str, Any]] = []
    for episode in plan["episodes"]:
        episode_number = int(episode["episode"])
        output_root = Path(str(episode["output_root"]))
        manifest_path = output_root / "keyframes_candidates.csv"
        for row in _read_csv(manifest_path):
            base_name = str(row["name"])
            scene_key = f"{episode_number}:{row['scene_id']}:{base_name}"
            scene = {
                "episode": episode_number,
                "scene_id": row["scene_id"],
                "base_name": base_name,
                "source_final": (
                    output_root / "keyframes" / f"{base_name}.png"
                ).resolve().as_posix(),
                "candidates": [],
            }
            for candidate_index in range(1, 4):
                candidate_local_name = f"{base_name}__c{candidate_index:02d}"
                scene["candidates"].append(
                    {
                        "candidate_index": candidate_index,
                        "name": candidate_local_name,
                    }
                )
                if candidate_index == 1:
                    continue
                variant = VARIANTS[candidate_index]
                staging_name = (
                    f"{episode_number}__{base_name}__c{candidate_index:02d}"
                )
                extra_rows.append(
                    {
                        "name": staging_name,
                        "episode": episode_number,
                        "scene_id": row["scene_id"],
                        "base_name": base_name,
                        "candidate_index": candidate_index,
                        "candidate_local_name": candidate_local_name,
                        "prompt": _prompt_with_direction(
                            str(row["prompt"]),
                            str(variant["direction"]),
                        ),
                        "size": str(row["size"]),
                        "negative_prompt": str(row["negative_prompt"]),
                        "ref_images_json": str(row["ref_images_json"]),
                        "ref_images_sha256_json": str(
                            row["ref_images_sha256_json"]
                        ),
                        "ref_kind_json": str(row["ref_kind_json"]),
                        "provider": str(variant["provider"]),
                        "model": str(variant["model"]),
                        "ref_roles_json": str(row["ref_roles_json"]),
                        "cast_json": str(row["cast_json"]),
                        "identity_visibility": str(row["identity_visibility"]),
                        "allowed_extra_people": str(
                            row["allowed_extra_people"]
                        ),
                        "direction": str(variant["direction"]),
                    }
                )
            scenes.append(scene)
    base.write_csv(EXTRA_MANIFEST, extra_rows)
    result = {
        "schema_version": 1,
        "generated_at": base.utc_now(),
        "scene_count": len(scenes),
        "existing_candidate_count": len(scenes),
        "extra_candidate_count": len(extra_rows),
        "target_candidates_per_scene": 3,
        "staging_root": STAGING_ROOT.resolve().as_posix(),
        "extra_manifest": EXTRA_MANIFEST.resolve().as_posix(),
        "state_file": STATE_FILE.resolve().as_posix(),
        "scenes": scenes,
    }
    _atomic_json(CANDIDATE_PLAN, result)
    return result


def _ensure_link(source: Path, destination: Path) -> None:
    if not source.is_file():
        raise FileNotFoundError(f"candidate source is missing: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    source_hash = base.sha256_file(source)
    if destination.exists():
        if base.sha256_file(destination) != source_hash:
            raise FileExistsError(
                f"candidate destination already differs: {destination}"
            )
        return
    try:
        os.link(source, destination)
    except OSError:
        temporary = destination.with_name(f".{destination.name}.part")
        shutil.copyfile(source, temporary)
        if base.sha256_file(temporary) != source_hash:
            temporary.unlink(missing_ok=True)
            raise OSError(f"candidate copy verification failed: {source}")
        temporary.replace(destination)
    if base.sha256_file(destination) != source_hash:
        raise OSError(f"candidate link verification failed: {destination}")


def _font(size: int) -> ImageFont.ImageFont:
    return base.load_font(size)


def write_candidate_contact_pages(
    *,
    episode: int,
    scene_groups: Sequence[Sequence[Mapping[str, Any]]],
    output_dir: Path,
) -> list[str]:
    columns = 3
    scenes_per_page = 8
    tile_width = 400
    tile_height = 225
    gap = 14
    label_height = 30
    pages: list[str] = []
    output_dir.mkdir(parents=True, exist_ok=True)
    for page_index in range(0, len(scene_groups), scenes_per_page):
        page_groups = scene_groups[page_index : page_index + scenes_per_page]
        page_rows = len(page_groups)
        width = columns * tile_width + (columns + 1) * gap
        height = 52 + page_rows * (tile_height + label_height + gap) + gap
        canvas = Image.new("RGB", (width, height), (27, 29, 33))
        draw = ImageDraw.Draw(canvas)
        title_font = _font(24)
        label_font = _font(15)
        page_number = page_index // scenes_per_page + 1
        draw.text(
            (gap, 12),
            f"第{episode}集 关键帧候选 第{page_number}页",
            fill=(242, 232, 208),
            font=title_font,
        )
        for row_index, group in enumerate(page_groups):
            top = 52 + row_index * (tile_height + label_height + gap)
            for column_index, candidate in enumerate(group):
                left = gap + column_index * (tile_width + gap)
                path = Path(str(candidate["path"]))
                draw.rectangle(
                    (
                        left,
                        top,
                        left + tile_width - 1,
                        top + tile_height - 1,
                    ),
                    fill=(40, 43, 48),
                    outline=(165, 145, 95),
                    width=2,
                )
                if path.is_file():
                    with Image.open(path) as image:
                        preview = image.convert("RGB")
                        preview.thumbnail(
                            (tile_width - 6, tile_height - 6),
                            Image.Resampling.LANCZOS,
                        )
                        canvas.paste(
                            preview,
                            (
                                left + (tile_width - preview.width) // 2,
                                top + (tile_height - preview.height) // 2,
                            ),
                        )
                        preview.close()
                draw.text(
                    (left + 3, top + tile_height + 6),
                    str(candidate["name"])[-34:],
                    fill=(232, 232, 226),
                    font=label_font,
                )
        path = output_dir / f"candidate_contact_{page_number:02d}.jpg"
        canvas.save(path, format="JPEG", quality=90)
        canvas.close()
        pages.append(path.resolve().as_posix())
    return pages


def install_candidates(plan_path: Path) -> dict[str, Any]:
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    root_index_rows: list[dict[str, Any]] = []
    episode_summaries: list[dict[str, Any]] = []
    episodes: dict[int, list[dict[str, Any]]] = {}
    for scene in plan["scenes"]:
        episodes.setdefault(int(scene["episode"]), []).append(scene)
    for episode_number in sorted(episodes):
        episode_scenes = episodes[episode_number]
        output_root = (
            REPOSITORY_ROOT / "productions" / f"{episode_number}_keyframes_v5"
        )
        candidates_dir = output_root / "keyframes" / "candidates"
        qa_dir = output_root / "keyframes" / "qa"
        scene_groups: list[list[dict[str, Any]]] = []
        for scene in episode_scenes:
            group: list[dict[str, Any]] = []
            for candidate in scene["candidates"]:
                candidate_index = int(candidate["candidate_index"])
                candidate_name = str(candidate["name"])
                destination = candidates_dir / f"{candidate_name}.png"
                if candidate_index == 1:
                    source = Path(str(scene["source_final"]))
                else:
                    source = (
                        Path(str(plan["staging_root"]))
                        / "images"
                        / f"{episode_number}__{candidate_name}.png"
                    )
                _ensure_link(source, destination)
                record = {
                    "episode": episode_number,
                    "scene_id": scene["scene_id"],
                    "candidate_index": candidate_index,
                    "name": candidate_name,
                    "path": destination.resolve().as_posix(),
                    "source": source.resolve().as_posix(),
                    "sha256": base.sha256_file(destination),
                }
                group.append(record)
                root_index_rows.append(record)
            if len(group) != 3:
                raise ValueError(
                    f"scene {episode_number}:{scene['scene_id']} "
                    f"has {len(group)} candidates"
                )
            scene_groups.append(group)
        pages = write_candidate_contact_pages(
            episode=episode_number,
            scene_groups=scene_groups,
            output_dir=qa_dir / "candidate_contacts",
        )
        episode_manifest = {
            "schema_version": 1,
            "episode": episode_number,
            "candidate_count": sum(len(group) for group in scene_groups),
            "scene_count": len(scene_groups),
            "contact_pages": pages,
            "scenes": [
                {
                    "scene_id": scene["scene_id"],
                    "base_name": scene["base_name"],
                    "candidates": group,
                }
                for scene, group in zip(
                    episode_scenes,
                    scene_groups,
                    strict=True,
                )
            ],
        }
        _atomic_json(qa_dir / "keyframe_candidates_manifest.json", episode_manifest)
        episode_summaries.append(
            {
                "episode": episode_number,
                "scene_count": len(scene_groups),
                "candidate_count": sum(len(group) for group in scene_groups),
                "contact_pages": pages,
            }
        )
    INDEX_ROOT.mkdir(parents=True, exist_ok=True)
    base.write_csv(CANDIDATE_INDEX, root_index_rows)
    result = {
        "schema_version": 1,
        "generated_at": base.utc_now(),
        "scene_count": len(plan["scenes"]),
        "candidate_count": len(root_index_rows),
        "minimum_candidates_per_scene": 3,
        "index": CANDIDATE_INDEX.resolve().as_posix(),
        "episodes": episode_summaries,
    }
    _atomic_json(INDEX_ROOT / "keyframe_candidates_index.json", result)
    return result


def audit_candidates(index_path: Path) -> dict[str, Any]:
    rows = _read_csv(index_path)
    by_scene: dict[tuple[int, str], list[dict[str, str]]] = {}
    for row in rows:
        key = (int(row["episode"]), str(row["scene_id"]))
        by_scene.setdefault(key, []).append(row)
    insufficient = [
        {"episode": key[0], "scene_id": key[1], "count": len(group)}
        for key, group in by_scene.items()
        if len(group) < 3
    ]
    exact_duplicates: dict[str, list[str]] = {}
    by_hash: dict[str, list[str]] = {}
    for row in rows:
        by_hash.setdefault(row["sha256"], []).append(row["name"])
    exact_duplicates = {
        digest: names for digest, names in by_hash.items() if len(names) > 1
    }
    records: list[dict[str, Any]] = []
    for key, group in sorted(by_scene.items()):
        image_records = [base.analyze_image(Path(row["path"])) for row in group]
        near_pairs: list[dict[str, Any]] = []
        for index, first in enumerate(image_records):
            if not first.get("dhash"):
                continue
            for second in image_records[index + 1 :]:
                if not second.get("dhash"):
                    continue
                distance = base.hamming_distance(
                    str(first["dhash"]),
                    str(second["dhash"]),
                )
                if distance <= base.NEAR_DUPLICATE_DISTANCE:
                    near_pairs.append(
                        {
                            "first": first["name"],
                            "second": second["name"],
                            "distance": distance,
                        }
                    )
        records.append(
            {
                "episode": key[0],
                "scene_id": key[1],
                "candidate_count": len(group),
                "near_duplicate_pairs": near_pairs,
                "images": image_records,
            }
        )
    result = {
        "schema_version": 1,
        "generated_at": base.utc_now(),
        "scenes": len(by_scene),
        "candidates": len(rows),
        "insufficient_scene_sets": insufficient,
        "exact_duplicate_groups": exact_duplicates,
        "near_duplicate_scene_sets": sum(
            bool(record["near_duplicate_pairs"]) for record in records
        ),
        "technical_failures": sum(
            image["status"] != "generated_ok"
            for record in records
            for image in record["images"]
        ),
        "scene_records": records,
    }
    _atomic_json(CANDIDATE_AUDIT, result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build at least three keyframe candidates per 610-620 scene."
    )
    parser.add_argument("command", choices=("plan", "install", "audit"))
    parser.add_argument("--plan", type=Path, default=DEFAULT_PLAN)
    args = parser.parse_args()
    if args.command == "plan":
        result = build_candidate_plan(args.plan.resolve())
        print(
            json.dumps(
                {
                    "scenes": result["scene_count"],
                    "extra_candidates": result["extra_candidate_count"],
                    "manifest": result["extra_manifest"],
                    "state_file": result["state_file"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if args.command == "install":
        result = install_candidates(CANDIDATE_PLAN)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    result = audit_candidates(CANDIDATE_INDEX)
    print(
        json.dumps(
            {
                "scenes": result["scenes"],
                "candidates": result["candidates"],
                "insufficient_scene_sets": len(
                    result["insufficient_scene_sets"]
                ),
                "exact_duplicate_groups": len(
                    result["exact_duplicate_groups"]
                ),
                "near_duplicate_scene_sets": result[
                    "near_duplicate_scene_sets"
                ],
                "technical_failures": result["technical_failures"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

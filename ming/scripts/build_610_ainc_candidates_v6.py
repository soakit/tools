from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from PIL import Image, ImageDraw, ImageFont, ImageOps

from scripts import audit_610_620_keyframe_identity as identity_audit
from scripts import build_610_620_keyframes as base


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
EPISODE = 610
BASE_URL = "https://ainc.ccwu.cc"
SOURCE_MANIFEST = (
    REPOSITORY_ROOT
    / "productions"
    / "610_keyframes_v5"
    / "keyframes_candidates.csv"
)
REFERENCE_MANIFEST = (
    REPOSITORY_ROOT
    / "productions"
    / "610_keyframes_v5"
    / "references"
    / "reference_manifest.json"
)
ORIGINAL_CANDIDATE_MANIFEST = (
    REPOSITORY_ROOT
    / "productions"
    / "610_keyframes_v5"
    / "keyframes"
    / "qa"
    / "keyframe_candidates_manifest.json"
)
SIMILARITY_RULE = (
    "本任务必须以唯一输入参考图为人物与画风的最终基准。保持参考图中的"
    "每一个具名人物，不得换脸、减肥、年轻化、改眼型、改鼻型、换发型、"
    "换胡须、换服饰或改变人物比例；不得新增或删除人物。允许调整镜头距离、"
    "人物站位、动作幅度和环境层次，但人物必须一眼看出仍与参考图相同。"
    "参考图只锁定人物身份、服饰、线条和整体二维工笔漫画风格，不复制其"
    "边框、分栏或文字。"
)

VARIANTS = (
    {
        "candidate_index": 4,
        "label": "faithful",
        "direction": (
            "与原稿接近的稳定构图，保持主要人物位置和动作，只细化衣纹、"
            "器物、建筑与光影。"
        ),
    },
    {
        "candidate_index": 5,
        "label": "close",
        "direction": (
            "适度拉近到主要人物，强化表情和人物关系，背景更集中，"
            "所有人脸清楚可辨。"
        ),
    },
    {
        "candidate_index": 6,
        "label": "rich",
        "direction": (
            "增加明代建筑、陈设、空间纵深和环境细节，形成更丰富的场景选择，"
            "人物仍保持参考图中的清晰尺寸和辨识度。"
        ),
    },
)


@dataclass(frozen=True)
class Workspace:
    episode_root: Path
    staging_root: Path
    generation_manifest: Path
    state_file: Path
    plan: Path
    candidates_dir: Path
    qa_dir: Path
    index_csv: Path
    index_json: Path
    audit_json: Path
    identity_json: Path
    contact_dir: Path
    superseded_dir: Path
    repair_manifest: Path
    repair_state: Path
    repair_plan: Path
    identity_board_dir: Path


def default_workspace(repository_root: Path = REPOSITORY_ROOT) -> Workspace:
    episode_root = repository_root / "productions" / f"{EPISODE}_keyframes_v5"
    staging = episode_root / "keyframes" / "candidate_staging_ainc_v6"
    qa_dir = episode_root / "keyframes" / "qa"
    return Workspace(
        episode_root=episode_root,
        staging_root=staging,
        generation_manifest=staging / "candidates.csv",
        state_file=staging / "generation_state.jsonl",
        plan=repository_root / "tmp" / "610_ainc_candidates_v6_plan.json",
        candidates_dir=episode_root / "keyframes" / "candidates_ainc_v6",
        qa_dir=qa_dir,
        index_csv=qa_dir / "ainc_candidates_v6_index.csv",
        index_json=qa_dir / "ainc_candidates_v6_manifest.json",
        audit_json=qa_dir / "ainc_candidates_v6_audit.json",
        identity_json=qa_dir / "ainc_candidates_v6_identity_audit.json",
        contact_dir=qa_dir / "candidate_contacts_ainc_v6",
        superseded_dir=(
            episode_root
            / "keyframes"
            / "_superseded"
            / "candidates_ainc_v6"
        ),
        repair_manifest=staging / "candidates_repair.csv",
        repair_state=staging / "repair_state.jsonl",
        repair_plan=repository_root / "tmp" / "610_ainc_candidates_v6_repair.json",
        identity_board_dir=staging / "identity_boards",
    )


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.part")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def preferred_c02_map(manifest_path: Path) -> dict[str, dict[str, Any]]:
    document = json.loads(manifest_path.read_text(encoding="utf-8"))
    result: dict[str, dict[str, Any]] = {}
    for scene in document["scenes"]:
        candidate = next(
            (
                value
                for value in scene["candidates"]
                if int(value["candidate_index"]) == 2
            ),
            None,
        )
        if candidate is None:
            raise ValueError(f"scene {scene['scene_id']} has no c02 candidate")
        path = Path(str(candidate["path"]))
        if not path.is_file():
            raise FileNotFoundError(f"c02 candidate is missing: {path}")
        digest = base.sha256_file(path)
        if digest != str(candidate["sha256"]):
            raise ValueError(f"c02 candidate hash mismatch: {path}")
        result[str(scene["scene_id"])] = {
            **candidate,
            "path": path.resolve().as_posix(),
            "sha256": digest,
        }
    return result


def candidate_prompt(source_prompt: str, direction: str) -> str:
    prefix = source_prompt.split("参考图只锁定", 1)[0]
    combined = f"{prefix}候选方向：{direction}{SIMILARITY_RULE}"
    if len(combined) > 1590:
        combined = combined[:1586].rstrip("，。；：") + "。"
    return combined


def repair_prompt(
    source_prompt: str,
    direction: str,
    head_roles: Sequence[str],
) -> str:
    prefix = source_prompt.split("参考图只锁定", 1)[0]
    role_text = "、".join(head_roles)
    combined = (
        f"{prefix}候选方向：{direction}"
        "参考图规则：图1是本场优选原稿，用于锁定构图、人物关系、线条和整体画风；"
        f"图2是本场角色头像对照板，人物从左到右、从上到下依次为：{role_text}。"
        "头像板只用于锁定对应角色的解剖级五官、"
        "眼型、鼻型、脸型、年龄、胡须和发型。生成时必须逐一对应这些头像，"
        "不得换脸、借脸、融合角色、增加或删除人物。人物在成图中必须清楚可辨。"
    )
    if len(combined) > 1590:
        combined = combined[:1586].rstrip("，。；：") + "。"
    return combined


def write_identity_board(
    *,
    scene_id: str,
    heads: Sequence[Mapping[str, Any]],
    output_directory: Path,
) -> tuple[Path, str]:
    columns = 3
    rows = max(1, (len(heads) + columns - 1) // columns)
    cell_width = 600
    cell_height = 480
    canvas = Image.new("RGB", (1920, 1080), (34, 31, 27))
    draw = ImageDraw.Draw(canvas)
    for index, head in enumerate(heads):
        column = index % columns
        row = index // columns
        left = 30 + column * 630
        top = 20 + row * 520
        draw.rounded_rectangle(
            (left, top, left + cell_width, top + cell_height),
            radius=18,
            fill=(52, 46, 39),
            outline=(210, 180, 112),
            width=3,
        )
        with Image.open(Path(str(head["path"]))) as opened:
            tile = ImageOps.fit(
                opened.convert("RGB"),
                (cell_width - 24, cell_height - 24),
                Image.Resampling.LANCZOS,
                centering=(0.5, 0.4),
            )
            canvas.paste(tile, (left + 12, top + 12))
            tile.close()
    output_directory.mkdir(parents=True, exist_ok=True)
    path = output_directory / f"{EPISODE}_identity_{scene_id}.png"
    temporary = path.with_name(f".{path.name}.part")
    canvas.save(temporary, format="PNG", optimize=True)
    canvas.close()
    temporary.replace(path)
    return path.resolve(), base.sha256_file(path)


def build_plan(
    *,
    workspace: Workspace,
    source_manifest: Path = SOURCE_MANIFEST,
    candidate_manifest: Path = ORIGINAL_CANDIDATE_MANIFEST,
) -> dict[str, Any]:
    rows = read_csv(source_manifest)
    references = preferred_c02_map(candidate_manifest)
    workspace.staging_root.mkdir(parents=True, exist_ok=True)
    generation_rows: list[dict[str, Any]] = []
    scenes: list[dict[str, Any]] = []
    for row in rows:
        scene_id = str(row["scene_id"])
        reference = references[scene_id]
        candidates: list[dict[str, Any]] = []
        for variant in VARIANTS:
            index = int(variant["candidate_index"])
            local_name = f"{row['name']}__c{index:02d}"
            staging_name = f"{EPISODE}__{row['name']}__c{index:02d}"
            prompt = candidate_prompt(
                str(row["prompt"]),
                str(variant["direction"]),
            )
            generation_rows.append(
                {
                    "name": staging_name,
                    "episode": EPISODE,
                    "scene_id": scene_id,
                    "base_name": str(row["name"]),
                    "candidate_index": index,
                    "candidate_local_name": local_name,
                    "variant_label": str(variant["label"]),
                    "prompt": prompt,
                    "size": "1920*1080",
                    "negative_prompt": str(row["negative_prompt"]),
                    "ref_images_json": json.dumps(
                        [reference["path"]],
                        ensure_ascii=False,
                    ),
                    "ref_images_sha256_json": json.dumps(
                        [reference["sha256"]],
                        ensure_ascii=False,
                    ),
                    "ref_kind_json": json.dumps(
                        {"__preferred_original__": "c02-single-reference"},
                        ensure_ascii=False,
                    ),
                    "provider": "ainc-image",
                    "model": "gpt-image-2.6",
                    "base_url": BASE_URL,
                    "ref_roles_json": str(row["ref_roles_json"]),
                    "cast_json": str(row["cast_json"]),
                    "identity_visibility": str(row["identity_visibility"]),
                    "allowed_extra_people": str(row["allowed_extra_people"]),
                    "reference_path": str(reference["path"]),
                    "reference_sha256": str(reference["sha256"]),
                    "direction": str(variant["direction"]),
                }
            )
            candidates.append(
                {
                    "candidate_index": index,
                    "name": local_name,
                    "staging_name": staging_name,
                    "variant_label": str(variant["label"]),
                    "reference_path": str(reference["path"]),
                    "reference_sha256": str(reference["sha256"]),
                    "prompt_sha256": hashlib.sha256(
                        prompt.encode("utf-8")
                    ).hexdigest(),
                }
            )
        scenes.append(
            {
                "scene_id": scene_id,
                "base_name": str(row["name"]),
                "reference": reference,
                "candidates": candidates,
            }
        )
    base.write_csv(workspace.generation_manifest, generation_rows)
    result = {
        "schema_version": 1,
        "episode": EPISODE,
        "scene_count": len(scenes),
        "candidate_count": len(generation_rows),
        "provider": "ainc-image",
        "model": "gpt-image-2.6",
        "base_url": BASE_URL,
        "manifest": workspace.generation_manifest.resolve().as_posix(),
        "state_file": workspace.state_file.resolve().as_posix(),
        "scenes": scenes,
    }
    atomic_json(workspace.plan, result)
    return result


def build_repair_plan(
    *,
    workspace: Workspace,
    audit_path: Path | None = None,
    reference_manifest: Path = REFERENCE_MANIFEST,
) -> dict[str, Any]:
    identity_path = audit_path or workspace.identity_json
    audit = json.loads(identity_path.read_text(encoding="utf-8"))
    failed = {
        str(record["name"])
        for record in audit["records"]
        if record["status"] == "review_required"
    }
    heads_document = json.loads(
        reference_manifest.read_text(encoding="utf-8")
    )
    heads = {
        (str(requirement["role_id"]), str(requirement["stage_id"])): {
            "path": Path(str(requirement["head"])).resolve().as_posix(),
            "sha256": base.sha256_file(Path(str(requirement["head"]))),
            "display_name": str(
                base.ROLE_DISPLAY.get(
                    str(requirement["role_id"]),
                    str(requirement["role_id"]),
                )
            ),
        }
        for requirement in heads_document["requirements"]
    }
    source_by_name = {
        str(row["candidate_local_name"]): row
        for row in read_csv(workspace.generation_manifest)
    }
    repair_rows: list[dict[str, Any]] = []
    for name in sorted(failed):
        row = source_by_name[name]
        cast = json.loads(str(row["cast_json"]))
        head_records = [
            heads[(str(member["role_id"]), str(member["stage_id"]))]
            for member in cast
        ]
        identity_board, identity_board_sha = write_identity_board(
            scene_id=str(row["scene_id"]),
            heads=head_records,
            output_directory=workspace.identity_board_dir,
        )
        refs = [str(row["reference_path"]), identity_board.as_posix()]
        hashes = [str(row["reference_sha256"]), identity_board_sha]
        repaired = dict(row)
        repaired["prompt"] = repair_prompt(
            str(row["prompt"]),
            str(row.get("direction") or ""),
            [str(head["display_name"]) for head in head_records],
        )
        repaired["ref_images_json"] = json.dumps(refs, ensure_ascii=False)
        repaired["ref_images_sha256_json"] = json.dumps(
            hashes,
            ensure_ascii=False,
        )
        repaired["ref_kind_json"] = json.dumps(
            {
                "preferred_original": "composition-style",
                "identity_board": "single-image-role-order",
            },
            ensure_ascii=False,
        )
        repaired["reference_count"] = len(refs)
        repaired["identity_board_path"] = identity_board.as_posix()
        repaired["identity_board_sha256"] = identity_board_sha
        repaired["repair_reason"] = "identity_similarity"
        repair_rows.append(repaired)
    base.write_csv(workspace.repair_manifest, repair_rows)
    result = {
        "schema_version": 1,
        "episode": EPISODE,
        "source_audit": identity_path.resolve().as_posix(),
        "repair_count": len(repair_rows),
        "manifest": workspace.repair_manifest.resolve().as_posix(),
        "state_file": workspace.repair_state.resolve().as_posix(),
    }
    atomic_json(workspace.repair_plan, result)
    return result


def _archive_existing(path: Path, archive_dir: Path) -> None:
    if not path.is_file():
        return
    archive_dir.mkdir(parents=True, exist_ok=True)
    digest = base.sha256_file(path)[:12]
    archived = archive_dir / f"{path.stem}__{digest}.png"
    if archived.exists():
        if base.sha256_file(archived) != base.sha256_file(path):
            raise FileExistsError(f"archive hash collision: {archived}")
        path.unlink()
        return
    shutil.move(str(path), str(archived))


def install_candidates(*, workspace: Workspace) -> dict[str, Any]:
    plan = json.loads(workspace.plan.read_text(encoding="utf-8"))
    workspace.candidates_dir.mkdir(parents=True, exist_ok=True)
    index_rows: list[dict[str, Any]] = []
    for scene in plan["scenes"]:
        for candidate in scene["candidates"]:
            source = (
                workspace.staging_root
                / "images"
                / f"{candidate['staging_name']}.png"
            )
            destination = (
                workspace.candidates_dir / f"{candidate['name']}.png"
            )
            if not source.is_file():
                raise FileNotFoundError(f"generated image is missing: {source}")
            with Image.open(source) as image:
                image.load()
                if image.size != (1920, 1080):
                    raise ValueError(
                        f"unexpected image size {image.size}: {source}"
                    )
            if destination.exists():
                if base.sha256_file(destination) != base.sha256_file(source):
                    _archive_existing(destination, workspace.superseded_dir)
            temporary = destination.with_name(f".{destination.name}.part")
            shutil.copyfile(source, temporary)
            if base.sha256_file(temporary) != base.sha256_file(source):
                temporary.unlink(missing_ok=True)
                raise OSError(f"copy verification failed: {source}")
            temporary.replace(destination)
            index_rows.append(
                {
                    "episode": EPISODE,
                    "scene_id": str(scene["scene_id"]),
                    "base_name": str(scene["base_name"]),
                    "candidate_index": int(candidate["candidate_index"]),
                    "name": str(candidate["name"]),
                    "variant_label": str(candidate["variant_label"]),
                    "provider": "ainc-image",
                    "model": "gpt-image-2.6",
                    "path": destination.resolve().as_posix(),
                    "sha256": base.sha256_file(destination),
                    "reference_path": str(candidate["reference_path"]),
                    "reference_sha256": str(candidate["reference_sha256"]),
                }
            )
    base.write_csv(workspace.index_csv, index_rows)
    result = {
        "schema_version": 1,
        "episode": EPISODE,
        "scene_count": len(plan["scenes"]),
        "candidate_count": len(index_rows),
        "index_csv": workspace.index_csv.resolve().as_posix(),
        "candidates_dir": workspace.candidates_dir.resolve().as_posix(),
    }
    atomic_json(workspace.index_json, result)
    return result


def _font(size: int) -> ImageFont.ImageFont:
    return base.load_font(size)


def write_contact_pages(
    scene_groups: Sequence[Sequence[Mapping[str, Any]]],
    output_dir: Path,
) -> list[str]:
    columns = 3
    scenes_per_page = 8
    tile_width = 400
    tile_height = 225
    gap = 14
    label_height = 32
    output_dir.mkdir(parents=True, exist_ok=True)
    pages: list[str] = []
    for page_index in range(0, len(scene_groups), scenes_per_page):
        groups = scene_groups[page_index : page_index + scenes_per_page]
        width = columns * tile_width + (columns + 1) * gap
        height = 50 + len(groups) * (tile_height + label_height + gap) + gap
        canvas = Image.new("RGB", (width, height), (27, 29, 33))
        draw = ImageDraw.Draw(canvas)
        title_font = _font(23)
        label_font = _font(14)
        page_number = page_index // scenes_per_page + 1
        draw.text(
            (gap, 11),
            f"第{EPISODE}集 ainc 原稿单参考候选 第{page_number}页",
            fill=(242, 232, 208),
            font=title_font,
        )
        for row_index, group in enumerate(groups):
            top = 50 + row_index * (tile_height + label_height + gap)
            for column_index, candidate in enumerate(group):
                left = gap + column_index * (tile_width + gap)
                draw.rectangle(
                    (
                        left,
                        top,
                        left + tile_width - 1,
                        top + tile_height - 1,
                    ),
                    fill=(40, 43, 48),
                    outline=(150, 135, 95),
                    width=2,
                )
                with Image.open(Path(str(candidate["path"]))) as image:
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
                    (left + 3, top + tile_height + 7),
                    str(candidate["name"])[-40:],
                    fill=(235, 235, 228),
                    font=label_font,
                )
        path = output_dir / f"candidate_ainc_contact_{page_number:02d}.jpg"
        canvas.save(path, format="JPEG", quality=91)
        canvas.close()
        pages.append(path.resolve().as_posix())
    return pages


def audit_candidates(*, workspace: Workspace) -> dict[str, Any]:
    rows = read_csv(workspace.index_csv)
    by_scene: dict[str, list[dict[str, str]]] = {}
    by_hash: dict[str, list[str]] = {}
    for row in rows:
        by_scene.setdefault(str(row["scene_id"]), []).append(row)
        by_hash.setdefault(str(row["sha256"]), []).append(str(row["name"]))
    duplicates = {
        digest: names for digest, names in by_hash.items() if len(names) > 1
    }
    scene_records: list[dict[str, Any]] = []
    groups: list[list[dict[str, Any]]] = []
    for scene_id in sorted(by_scene):
        records = [
            {
                **row,
                **base.analyze_image(Path(row["path"])),
            }
            for row in by_scene[scene_id]
        ]
        groups.append(records)
        scene_records.append(
            {
                "scene_id": scene_id,
                "candidate_count": len(records),
                "candidates": records,
            }
        )
    pages = write_contact_pages(groups, workspace.contact_dir)
    result = {
        "schema_version": 1,
        "episode": EPISODE,
        "scene_count": len(scene_records),
        "candidate_count": len(rows),
        "contact_pages": pages,
        "counts": {
            "technical_failures": sum(
                candidate["status"] != "generated_ok"
                for scene in scene_records
                for candidate in scene["candidates"]
            ),
            "duplicate_groups": len(duplicates),
            "scenes_below_three": sum(
                scene["candidate_count"] < 3 for scene in scene_records
            ),
        },
        "duplicate_groups": duplicates,
        "scenes": scene_records,
    }
    atomic_json(workspace.audit_json, result)
    return result


def audit_identity(
    *,
    workspace: Workspace,
    portrait_root: Path,
) -> dict[str, Any]:
    model_dir = portrait_root / "models"
    detector = identity_audit.identity_qa._onnx_session(
        model_dir / str(identity_audit.identity_qa.YUNET["name"])
    )
    embedder = identity_audit.identity_qa._onnx_session(
        model_dir / str(identity_audit.identity_qa.SFACE["name"])
    )
    records: list[dict[str, Any]] = []
    for row in read_csv(workspace.index_csv):
        reference_faces = identity_audit.embed_faces(
            Path(str(row["reference_path"])),
            detector,
            embedder,
            minimum_score=0.55,
            minimum_area=18 * 18,
        )
        candidate_faces = identity_audit.embed_faces(
            Path(str(row["path"])),
            detector,
            embedder,
            minimum_score=0.55,
            minimum_area=18 * 18,
        )
        similarities = [
            max(
                (
                    identity_audit.identity_qa.cosine_similarity(
                        reference["embedding"],
                        candidate["embedding"],
                    )
                    for candidate in candidate_faces
                ),
                default=0.0,
            )
            for reference in reference_faces
        ]
        accepted_faces = sum(float(value) >= 0.55 for value in similarities)
        coverage = (
            accepted_faces / len(reference_faces) if reference_faces else 0.0
        )
        mean_similarity = (
            sum(similarities) / len(similarities)
            if similarities
            else 0.0
        )
        issues: list[str] = []
        if len(candidate_faces) < len(reference_faces):
            issues.append("face_count_low")
        if coverage < 0.75:
            issues.append("coverage_low")
        if mean_similarity < 0.43:
            issues.append("mean_similarity_low")
        records.append(
            {
                "scene_id": str(row["scene_id"]),
                "name": str(row["name"]),
                "path": str(row["path"]),
                "reference_path": str(row["reference_path"]),
                "reference_face_count": len(reference_faces),
                "candidate_face_count": len(candidate_faces),
                "coverage": round(coverage, 6),
                "mean_similarity": round(mean_similarity, 6),
                "min_similarity": (
                    round(min(similarities), 6) if similarities else None
                ),
                "issues": issues,
                "status": "accepted" if not issues else "review_required",
            }
        )
    result = {
        "schema_version": 1,
        "episode": EPISODE,
        "summary": {
            "candidates": len(records),
            "accepted": sum(record["status"] == "accepted" for record in records),
            "review_required": sum(
                record["status"] == "review_required" for record in records
            ),
            "detected_faces": sum(
                record["candidate_face_count"] for record in records
            ),
            "coverage_floor": 0.75,
            "mean_similarity_floor": 0.43,
        },
        "records": records,
    }
    atomic_json(workspace.identity_json, result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate c04-c06 with ainc-image and c02 single reference."
    )
    parser.add_argument(
        "command",
        choices=("plan", "repair-plan", "install", "audit", "identity-audit"),
    )
    parser.add_argument("--repo-root", type=Path, default=REPOSITORY_ROOT)
    parser.add_argument("--source-manifest", type=Path, default=SOURCE_MANIFEST)
    parser.add_argument(
        "--candidate-manifest",
        type=Path,
        default=ORIGINAL_CANDIDATE_MANIFEST,
    )
    parser.add_argument(
        "--reference-manifest",
        type=Path,
        default=REFERENCE_MANIFEST,
    )
    parser.add_argument("--audit", type=Path)
    args = parser.parse_args()
    workspace = default_workspace(args.repo_root.resolve())
    if args.command == "plan":
        result = build_plan(
            workspace=workspace,
            source_manifest=args.source_manifest.resolve(),
            candidate_manifest=args.candidate_manifest.resolve(),
        )
        print(
            json.dumps(
                {
                    "episode": result["episode"],
                    "scenes": result["scene_count"],
                    "candidates": result["candidate_count"],
                    "provider": result["provider"],
                    "model": result["model"],
                    "base_url": result["base_url"],
                    "manifest": result["manifest"],
                    "state_file": result["state_file"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if args.command == "install":
        result = install_candidates(workspace=workspace)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "repair-plan":
        result = build_repair_plan(
            workspace=workspace,
            audit_path=args.audit,
            reference_manifest=args.reference_manifest.resolve(),
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "identity-audit":
        result = audit_identity(
            workspace=workspace,
            portrait_root=(
                REPOSITORY_ROOT.parents[1] / "ming-dynasty-portrait"
            ),
        )
        print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
        return 0
    result = audit_candidates(workspace=workspace)
    print(
        json.dumps(
            {
                "episode": result["episode"],
                "scenes": result["scene_count"],
                "candidates": result["candidate_count"],
                "contact_pages": result["contact_pages"],
                **result["counts"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

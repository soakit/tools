from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterable, Sequence

from PIL import Image

_IMPORT_ROOT = Path(__file__).resolve().parents[1]
if str(_IMPORT_ROOT) not in sys.path:
    sys.path.insert(0, str(_IMPORT_ROOT))

try:
    from scripts import build_609_quality_v2 as v2
    from scripts.build_609_quality import (
        PRIORITY_C,
        PROMPT_TAIL,
        SCENES,
        STYLE_NEGATIVE,
        STYLE_POSITIVE,
        build_shot_plan,
        requested_api_duration,
    )
except ImportError:  # Direct CLI execution.
    import build_609_quality_v2 as v2  # type: ignore[no-redef]
    from build_609_quality import (  # type: ignore[no-redef]
        PRIORITY_C,
        PROMPT_TAIL,
        SCENES,
        STYLE_NEGATIVE,
        STYLE_POSITIVE,
        build_shot_plan,
        requested_api_duration,
    )


PRODUCTION_ROOT = Path("productions/609_quality_v3")
PILOT_SCENES = ("18", "45", "58")
EXPECTED_SHOT_COUNT = 75
EXPECTED_KEYFRAME_COUNT = 60
EXPECTED_VIDEO_COUNT = 25
EXPECTED_LOCAL_SHOT_COUNT = 50
EXPECTED_DURATION_SEC = 460.18
REFERENCE_SIZE = (1920, 1080)
REFERENCE_BACKGROUND = (31, 34, 38)
MAX_REFERENCE_ROLES = 8
ROLE_LABELS = {
    "yan_song": "严嵩",
    "yan_shifan": "严世蕃",
    "lu_bing": "陆炳",
    "xia_yan": "夏言",
    "zeng_xian": "曾铣",
    "jiajing": "嘉靖帝",
    "chou_luan": "仇鸾",
    "zhang_cong": "张璁",
}
KEYFRAME_FIELDS = [
    "name",
    "scene_id",
    "prompt",
    "size",
    "negative_prompt",
    "ref_image",
    "ref_sha256",
    "ref_images_json",
    "ref_images_sha256_json",
    "provider",
    "ref_roles_json",
    "cast_json",
    "identity_visibility",
    "allowed_extra_people",
]
SHOT_FIELDS = [
    "shot",
    "shot_id",
    "start_sec",
    "end_sec",
    "duration_sec",
    "scene_id",
    "scene_title",
    "asset",
    "segment_text",
    "motion",
    "local_motion",
    "video_prompt",
    "duration_api",
]
VIDEO_FIELDS = ["name", "prompt", "duration", "size", "ref_image"]
IDENTITY_BINDING = (
    "。参考图只用于锁定所列人物的脸型、年龄、五官、发型和服装身份，"
    "必须将其自然重绘进当前场景；参考头像是独立素材，不复制任何参考图的"
    "背景、分栏、拼贴、排列和边框。"
)
PILOT_PROMPT_OVERRIDES = {
    "18": (
        "画面只有曾铣一人，明代边关统帅正面胸像，"
        "脸占画面高度约35%，双眼、鼻子和嘴完整可见，"
        "背后冬日鸟群与雪原，不得是纯风景、侧脸或空镜。"
    ),
    "45": (
        "严世蕃与陆炳两名成年明代官员并肩半身构图，"
        "两人都面向镜头，双眼和完整五官清楚，脸各占画面高度约20%，"
        "夜色锦衣卫值房门前，黑色官帽和圆领官袍，不要侧脸或远景。"
    ),
    "58": (
        "严嵩、严世蕃、陆炳和仇鸾围同一张案桌的半身群像，"
        "四人都面向镜头，脸和双眼清楚，暗室与朱砂线构图，"
        "不得横向排成一排、分栏、拼图或人物设定图。"
    ),
}
PILOT_NEGATIVE_APPENDIX = {
    "18": "纯风景,空镜,无人,海面,海岸,现代船只,side profile,profile,back view,landscape only",
    "45": "侧脸剪影,低头,远景,full body,side profile,profile,back view,头盔,重甲,奇幻战士",
    "58": "横向排成一排,人物队列,远景,full body,side profile,profile,分栏,拼图,人物设定图,角色卡,漫画分格",
}


class ProductionV3Error(RuntimeError):
    pass


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".part",
        dir=path.parent,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary_name, path)
    finally:
        temporary = Path(temporary_name)
        if temporary.exists():
            temporary.unlink()


def _write_csv(
    path: Path,
    rows: Sequence[dict[str, Any]],
    fields: Sequence[str],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fields))
        writer.writeheader()
        writer.writerows(rows)


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _cast_value(cast: Any) -> list[dict[str, Any]]:
    return [
        {
            "role_id": member.role_id,
            "stage_id": member.stage_id,
            "screen_order": member.screen_order,
            "prominence": member.prominence,
        }
        for member in cast.members
    ]


def _reference_roles(scene_id: str) -> tuple[str, ...]:
    cast = v2.CAST_BY_SCENE[scene_id]
    if cast.identity_visibility == "hidden":
        return ()
    return tuple(v2.scene_reference_members(scene_id))


def _reference_key(role_ids: Sequence[str]) -> str:
    return "__".join(role_ids)


def _reference_image(role_ids: Sequence[str]) -> str:
    if not role_ids:
        return ""
    return f"references/{_reference_key(role_ids)}.png"


def _role_reference_images(role_ids: Sequence[str]) -> list[str]:
    return [f"references/roles/{role_id}.png" for role_id in role_ids]


def _identity_binding(role_ids: Sequence[str]) -> str:
    if not role_ids:
        return ""
    mappings = "，".join(
        f"[图{index}]={ROLE_LABELS[role_id]}"
        for index, role_id in enumerate(role_ids, 1)
    )
    return IDENTITY_BINDING + f"身份顺序：{mappings}"


def _keyframe_prompt(scene: Any, role_ids: Sequence[str]) -> str:
    override = PILOT_PROMPT_OVERRIDES.get(scene.scene_id)
    if override:
        prompt = (
            "硬约束："
            + override
            + "front-facing or three-quarter toward camera, both eyes visible, "
            + "no side profile, no character lineup. "
            + STYLE_POSITIVE
            + PROMPT_TAIL
            + _identity_binding(role_ids)
            + "。"
        )
    else:
        prompt = scene.image_prompt.rstrip("。") + _identity_binding(role_ids) + "。"
    if len(prompt) > 500:
        raise ValueError(
            f"v3 keyframe prompt for scene {scene.scene_id} exceeds 500 characters: "
            f"{len(prompt)}"
        )
    return prompt


def _negative_prompt(scene_id: str) -> str:
    appendix = PILOT_NEGATIVE_APPENDIX.get(scene_id, "")
    if not appendix:
        return STYLE_NEGATIVE
    return STYLE_NEGATIVE + "," + appendix


def _scene_requirement(scene: Any) -> dict[str, Any]:
    return {
        "title": scene.title,
        "image_description": scene.image_description,
        "motion": scene.motion,
        "local_motion": scene.local_motion,
    }


def write_production(
    root: Path,
    qa_path: Path,
    srt_path: Path,
    duration: float = EXPECTED_DURATION_SEC,
) -> dict[str, Any]:
    if abs(float(duration) - EXPECTED_DURATION_SEC) > 1e-9:
        raise ValueError(
            f"609 v3 duration must be exactly {EXPECTED_DURATION_SEC:.2f}s"
        )
    shots = build_shot_plan(qa_path, srt_path, duration)
    if len(shots) != EXPECTED_SHOT_COUNT:
        raise ValueError(f"609 v3 requires exactly {EXPECTED_SHOT_COUNT} shots")

    root.mkdir(parents=True, exist_ok=True)
    scene_lookup = {scene.scene_id: scene for scene in SCENES}
    keyframe_rows: list[dict[str, Any]] = []
    contract_rows: list[dict[str, Any]] = []
    for scene in SCENES:
        cast = v2.CAST_BY_SCENE[scene.scene_id]
        role_ids = _reference_roles(scene.scene_id)
        prompt = _keyframe_prompt(scene, role_ids)
        cast_json = json.dumps(
            _cast_value(cast),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        row = {
            "name": f"{scene.scene_id}_{scene.title}",
            "scene_id": scene.scene_id,
            "prompt": prompt,
            "size": "1920*1080",
            "negative_prompt": _negative_prompt(scene.scene_id),
            "ref_image": _reference_image(role_ids),
            "ref_sha256": "",
            "ref_images_json": "[]",
            "ref_images_sha256_json": "[]",
            "provider": "muse2api",
            "ref_roles_json": json.dumps(role_ids, ensure_ascii=False),
            "cast_json": cast_json,
            "identity_visibility": cast.identity_visibility,
            "allowed_extra_people": cast.allowed_extra_people,
        }
        keyframe_rows.append(row)
        contract_rows.append(
            {
                "scene_id": scene.scene_id,
                "title": scene.title,
                "prompt": prompt,
                "negative_prompt": _negative_prompt(scene.scene_id),
                "cast": _cast_value(cast),
                "reference_roles": list(role_ids),
                "reference_image": row["ref_image"],
                "reference_sha256": "",
                "reference_images": _role_reference_images(role_ids),
                "reference_images_sha256": [],
                "generation_provider": "muse2api",
                "identity_visibility": cast.identity_visibility,
                "allowed_extra_people": cast.allowed_extra_people,
                "scene_requirements": _scene_requirement(scene),
                "attempt_policy": {"max_attempts": 3},
            }
        )

    _write_csv(root / "keyframes.csv", keyframe_rows, KEYFRAME_FIELDS)
    _write_csv(
        root / "pilot_keyframes.csv",
        [row for row in keyframe_rows if row["scene_id"] in PILOT_SCENES],
        KEYFRAME_FIELDS,
    )
    _atomic_json(
        root / "scene_contracts.json",
        {"schema_version": 1, "scenes": contract_rows},
    )

    shot_rows: list[dict[str, Any]] = []
    for shot in shots:
        scene = scene_lookup[shot["scene_id"]]
        prompt = (
            "首帧严格锁定。"
            + scene.motion
            + "保持同一人物脸型、服饰、帽子和场景，镜头稳定，动作自然；"
            "不新增人物，不改变构图，不生成文字或水印。"
        )
        shot_rows.append(
            {
                **shot,
                "video_prompt": prompt,
                "duration_api": requested_api_duration(shot["duration_sec"]),
            }
        )
    _write_csv(root / "shots.csv", shot_rows, SHOT_FIELDS)

    selected = set(PRIORITY_C)
    selected_rows = [row for row in shot_rows if int(row["shot"]) in selected]
    if len(selected_rows) != EXPECTED_VIDEO_COUNT:
        raise ValueError("v3 requires exactly 25 C video tasks")
    video_rows = [
        {
            "name": row["shot_id"],
            "prompt": row["video_prompt"],
            "duration": row["duration_api"],
            "size": "1920x1080",
            "ref_image": (
                f"keyframes/{row['scene_id']}_"
                f"{scene_lookup[row['scene_id']].title}.png"
            ),
        }
        for row in selected_rows
    ]
    _write_csv(root / "video_C_v3.csv", video_rows, VIDEO_FIELDS)

    report = {
        "episode": 609,
        "pipeline_version": 3,
        "generation_mode": "muse2api_ordered_multi_reference",
        "keyframes": len(keyframe_rows),
        "pilot": len(PILOT_SCENES),
        "pilot_scenes": list(PILOT_SCENES),
        "video_C": len(video_rows),
        "shots": len(shot_rows),
        "local_shots": len(shot_rows) - len(video_rows),
        "duration": round(sum(float(shot["duration_sec"]) for shot in shot_rows), 3),
        "v1_touched": False,
        "v2_touched": False,
    }
    if report["keyframes"] != EXPECTED_KEYFRAME_COUNT:
        raise AssertionError("v3 keyframe count invariant failed")
    if report["local_shots"] != EXPECTED_LOCAL_SHOT_COUNT:
        raise AssertionError("v3 local shot count invariant failed")
    _atomic_json(root / "_plan_report.json", report)
    return report


def _identity_heads(identity_manifest: Path) -> dict[str, Path]:
    try:
        document = json.loads(identity_manifest.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise ProductionV3Error(
            f"identity manifest cannot be read: {identity_manifest}: {error}"
        ) from error
    roles = document.get("roles") if isinstance(document, dict) else None
    if not isinstance(roles, list):
        raise ProductionV3Error("identity manifest has no roles list")
    base = identity_manifest.resolve(strict=False).parent
    heads: dict[str, Path] = {}
    for entry in roles:
        if not isinstance(entry, dict):
            raise ProductionV3Error("identity role entry must be an object")
        role_id = str(entry.get("role_id") or "").strip()
        value = str(entry.get("canonical_head") or "").strip()
        if not role_id or not value:
            raise ProductionV3Error("identity role entry is incomplete")
        path = Path(value)
        if not path.is_absolute():
            path = base / path
        path = path.resolve(strict=False)
        try:
            path.relative_to(base)
        except ValueError as error:
            raise ProductionV3Error(
                f"canonical head escapes identity directory: {role_id}"
            ) from error
        if not path.is_file():
            raise ProductionV3Error(f"canonical head is missing: {path}")
        heads[role_id] = path
    if len(heads) != len(v2.character_assets.ASSET_ROLE_IDS):
        raise ProductionV3Error("identity manifest must contain exactly 8 roles")
    if set(heads) != set(v2.character_assets.ASSET_ROLE_IDS):
        raise ProductionV3Error("identity manifest role set is incomplete")
    return heads


def _copy_atomic(source: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output.name}.",
        suffix=".part",
        dir=output.parent,
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        shutil.copyfile(source, temporary)
        os.replace(temporary, output)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _paste_head(
    board: Image.Image,
    head_path: Path,
    box: tuple[int, int, int, int],
) -> None:
    with Image.open(head_path) as source:
        source.load()
        image = source.convert("RGBA")
        try:
            if "A" in image.getbands():
                background = Image.new("RGBA", image.size, (*REFERENCE_BACKGROUND, 255))
                background.alpha_composite(image)
                rendered = background.convert("RGB")
                background.close()
            else:
                rendered = image.convert("RGB")
            try:
                side = max(1, int(min(rendered.size) * 0.75))
                crop_left = (rendered.width - side) // 2
                crop_top = max(0, int((rendered.height - side) * 0.15))
                if crop_top + side > rendered.height:
                    crop_top = rendered.height - side
                face = rendered.crop(
                    (
                        crop_left,
                        crop_top,
                        crop_left + side,
                        crop_top + side,
                    )
                )
                try:
                    target_side = max(
                        1,
                        min(box[2] - box[0], box[3] - box[1]),
                    )
                    face = face.resize(
                        (target_side, target_side),
                        Image.Resampling.LANCZOS,
                    )
                    left = box[0] + (box[2] - box[0] - face.width) // 2
                    top = box[1] + (box[3] - box[1] - face.height) // 2
                    board.paste(face, (left, top))
                finally:
                    face.close()
            finally:
                rendered.close()
        finally:
            image.close()


def _write_reference_board(output: Path, role_ids: Sequence[str], heads: dict[str, Path]) -> None:
    if not role_ids:
        raise ValueError("reference board requires at least one role")
    if len(role_ids) > MAX_REFERENCE_ROLES:
        raise ValueError(f"reference board exceeds {MAX_REFERENCE_ROLES} roles")

    output.parent.mkdir(parents=True, exist_ok=True)
    board = Image.new("RGB", REFERENCE_SIZE, REFERENCE_BACKGROUND)
    cell_width = REFERENCE_SIZE[0] // len(role_ids)
    try:
        for index, role_id in enumerate(role_ids):
            _paste_head(
                board,
                heads[role_id],
                (
                    index * cell_width,
                    0,
                    (index + 1) * cell_width,
                    REFERENCE_SIZE[1],
                ),
            )
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{output.name}.",
            suffix=".part",
            dir=output.parent,
        )
        os.close(descriptor)
        temporary = Path(temporary_name)
        try:
            board.save(temporary, format="PNG")
            os.replace(temporary, output)
        finally:
            temporary.unlink(missing_ok=True)
    finally:
        board.close()


def build_reference_boards(root: Path, identity_manifest: Path) -> dict[str, Any]:
    heads = _identity_heads(identity_manifest)
    rows = _read_csv(root / "keyframes.csv")
    contracts_path = root / "scene_contracts.json"
    contracts = json.loads(contracts_path.read_text(encoding="utf-8-sig"))
    by_scene = {
        str(scene["scene_id"]): scene
        for scene in contracts.get("scenes", [])
        if isinstance(scene, dict)
    }
    records: list[dict[str, Any]] = []
    cache: dict[str, dict[str, Any]] = {}
    role_cache: dict[str, dict[str, str]] = {}
    for row in rows:
        scene_id = row["scene_id"]
        role_ids = tuple(json.loads(row["ref_roles_json"]))
        role_references: list[str] = []
        role_reference_hashes: list[str] = []
        for role_id in role_ids:
            if role_id not in role_cache:
                relative = f"references/roles/{role_id}.png"
                destination = root / relative
                _copy_atomic(heads[role_id], destination)
                role_cache[role_id] = {
                    "path": relative,
                    "sha256": _sha256_file(destination),
                }
            role_references.append(role_cache[role_id]["path"])
            role_reference_hashes.append(role_cache[role_id]["sha256"])
        reference = row["ref_image"]
        if not role_ids:
            reference_sha = ""
        else:
            reference_path = root / reference
            if reference not in cache:
                _write_reference_board(reference_path, role_ids, heads)
                reference_sha = _sha256_file(reference_path)
                cache[reference] = {
                    "reference_image": reference,
                    "reference_sha256": reference_sha,
                }
            reference_sha = cache[reference]["reference_sha256"]
        row["ref_sha256"] = reference_sha
        row["ref_images_json"] = json.dumps(
            role_references,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        row["ref_images_sha256_json"] = json.dumps(
            role_reference_hashes,
            separators=(",", ":"),
        )
        row["provider"] = "muse2api"
        contract = by_scene[scene_id]
        contract["reference_image"] = reference
        contract["reference_sha256"] = reference_sha
        contract["reference_images"] = role_references
        contract["reference_images_sha256"] = role_reference_hashes
        contract["generation_provider"] = "muse2api"
        records.append(
            {
                "scene_id": scene_id,
                "role_ids": list(role_ids),
                "reference_image": reference,
                "reference_sha256": reference_sha,
                "reference_images": json.dumps(
                    role_references,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
                "reference_images_sha256": json.dumps(
                    role_reference_hashes,
                    separators=(",", ":"),
                ),
            }
        )

    _write_csv(root / "keyframes.csv", rows, KEYFRAME_FIELDS)
    _write_csv(
        root / "pilot_keyframes.csv",
        [row for row in rows if row["scene_id"] in PILOT_SCENES],
        KEYFRAME_FIELDS,
    )
    _atomic_json(contracts_path, contracts)
    report = {
        "schema_version": 1,
        "status": "generated",
        "identity_manifest": str(identity_manifest),
        "identity_manifest_sha256": _sha256_file(identity_manifest),
        "reference_count": len(cache),
        "role_reference_count": len(role_cache),
        "generation_provider": "muse2api",
        "reference_mode": "ordered_multi_reference",
        "scenes": records,
    }
    _atomic_json(root / "references" / "_reference_manifest.json", report)
    return report


def install_identity(source_manifest: Path, target_dir: Path) -> dict[str, Any]:
    source_dir = source_manifest.resolve(strict=False).parent
    if not source_manifest.is_file():
        raise FileNotFoundError(f"identity manifest is missing: {source_manifest}")
    _identity_heads(source_manifest)
    target_dir.mkdir(parents=True, exist_ok=True)

    copied: list[str] = []
    for name in sorted(
        {
            "identity_manifest.json",
            "identity_baseline_report.json",
            "pairwise_similarity.json",
            "zhang_cong_head_approval.json",
        }
    ):
        source = source_dir / name
        if source.is_file():
            target = target_dir / name
            _copy_atomic(source, target)
            copied.append(target.relative_to(target_dir).as_posix())

    for directory_name in ("canonical_heads", "face_crops", "source_portraits"):
        source_directory = source_dir / directory_name
        if not source_directory.is_dir():
            continue
        for source in sorted(path for path in source_directory.rglob("*") if path.is_file()):
            relative = source.relative_to(source_directory)
            target = target_dir / directory_name / relative
            _copy_atomic(source, target)
            copied.append(target.relative_to(target_dir).as_posix())

    target_manifest = target_dir / "identity_manifest.json"
    report = {
        "schema_version": 1,
        "status": "installed",
        "source_manifest": str(source_manifest),
        "target_manifest": str(target_manifest),
        "identity_manifest_sha256": _sha256_file(target_manifest),
        "copied_files": copied,
    }
    _atomic_json(target_dir / "_install_report.json", report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the 609 quality v3 production plan.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    init_parser = subparsers.add_parser("init")
    init_parser.add_argument("--root", type=Path, default=PRODUCTION_ROOT)
    init_parser.add_argument("--qa", type=Path, default=Path("srts_continued_audio/qa/第609集_夏言的死穴.json"))
    init_parser.add_argument("--srt", type=Path, default=Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"))
    init_parser.add_argument("--duration", type=float, default=EXPECTED_DURATION_SEC)
    references_parser = subparsers.add_parser("references")
    references_parser.add_argument("--root", type=Path, default=PRODUCTION_ROOT)
    references_parser.add_argument(
        "--identity-manifest",
        type=Path,
        default=Path("productions/609_quality_v2/identity/identity_manifest.json"),
    )
    identity_parser = subparsers.add_parser("identity")
    identity_parser.add_argument("--root", type=Path, default=PRODUCTION_ROOT)
    identity_parser.add_argument(
        "--source",
        type=Path,
        default=Path("productions/609_quality_v2/identity/identity_manifest.json"),
    )
    args = parser.parse_args()
    try:
        if args.command == "init":
            report = write_production(args.root, args.qa, args.srt, args.duration)
        elif args.command == "references":
            report = build_reference_boards(args.root, args.identity_manifest)
        else:
            report = install_identity(args.source, args.root / "identity")
    except (OSError, ValueError, ProductionV3Error) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

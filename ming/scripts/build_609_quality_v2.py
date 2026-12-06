from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from PIL import Image

_IMPORT_ROOT = Path(__file__).resolve().parents[1]
if str(_IMPORT_ROOT) not in sys.path:
    sys.path.insert(0, str(_IMPORT_ROOT))

try:
    from scripts import character_assets
except ImportError:  # Direct CLI execution puts scripts/ first on sys.path.
    import character_assets  # type: ignore[no-redef]

try:
    from scripts.portrait_assets import resolve_asset
except ImportError:  # Direct CLI execution puts scripts/ first on sys.path.
    from portrait_assets import resolve_asset  # type: ignore[no-redef]

try:
    from scripts.build_609_quality import (
        PRIORITY_C,
        SCENES,
        SEGMENT_SCENES,
        STYLE_NEGATIVE,
        build_shot_plan,
        requested_api_duration,
    )
except ImportError:  # Direct CLI execution puts scripts/ first on sys.path.
    from build_609_quality import (
        PRIORITY_C,
        SCENES,
        SEGMENT_SCENES,
        STYLE_NEGATIVE,
        build_shot_plan,
        requested_api_duration,
    )


PRODUCTION_ROOT = Path("productions/609_quality_v2")
IDENTITY_PROMPT_SUFFIX = (
    "参考图仅用于保持对应角色身份、脸型、服装与帽子，"
    "reference only, preserve identity, do not copy the reference-sheet layout；"
    "禁止新增人物、重复脸、现代元素、文字和水印。"
)
REFERENCE_SIZE = (1920, 1080)
REFERENCE_BACKGROUND = (31, 34, 38)
REFERENCE_MAX_ROLES = 4
REPOSITORY_ROOT = _IMPORT_ROOT
GLOBAL_HEAD_MANIFEST = resolve_asset("ai_manifests/character_reference_heads.csv")
V1_KEYFRAME_ROOT = Path("productions/609_quality_v1/keyframes")
ZHANG_CONG_GENERATED_HEAD = (
    REPOSITORY_ROOT / "assets" / "character_heads" / "zhang_cong_elder.png"
)
identity_qa: Any | None = None
validate_asset_manifest = character_assets.validate_asset_manifest
PILOT_SCENES = ("18", "45", "58")
PILOT_GATE_PATH = Path("scene_composites/pilot_gate.json")
PILOT_MANIFEST_PATH = Path("scene_composites/pilot_manifest.json")
PILOT_IDENTITY_QA_CONTRACT_VERSION = 1
PILOT_IDENTITY_SOURCE_PATHS = (
    Path("scripts/identity_qa.py"),
    Path("scripts/keyframe_qa.py"),
    Path("scripts/composite_scene_assets.py"),
    Path("scripts/build_609_quality_v2.py"),
)
PRODUCTION_GATE_SCHEMA_VERSION = 1
EXPECTED_SHOT_COUNT = 75
EXPECTED_LOCAL_SHOT_COUNT = 50
EXPECTED_DURATION_SEC = 460.18
EXPECTED_C_SHOTS = (
    "609_s001", "609_s003", "609_s010", "609_s012", "609_s014",
    "609_s015", "609_s021", "609_s023", "609_s024", "609_s028",
    "609_s030", "609_s034", "609_s039", "609_s040", "609_s043",
    "609_s045", "609_s049", "609_s053", "609_s055", "609_s057",
    "609_s058", "609_s060", "609_s063", "609_s072", "609_s075",
)
KEYFRAME_FIELDS = [
    "name",
    "scene_id",
    "base_image",
    "base_sha256",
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
VIDEO_C_FIELDS = ["name", "prompt", "duration", "size", "ref_image"]


@dataclass(frozen=True)
class CastMember:
    role_id: str
    stage_id: str
    screen_order: int
    prominence: str


@dataclass(frozen=True)
class SceneCast:
    members: tuple[CastMember, ...]
    identity_visibility: str
    allowed_extra_people: str


def C(role_id: str, prominence: str = "lead") -> tuple[str, str]:
    return role_id, prominence


def S(
    *members: tuple[str, str],
    visibility: str = "required",
    extras: str = "none",
) -> SceneCast:
    return SceneCast(
        tuple(
            CastMember(
                role_id,
                character_assets.ASSET_STAGE_IDS[role_id],
                index,
                prominence,
            )
            for index, (role_id, prominence) in enumerate(members, 1)
        ),
        visibility,
        extras,
    )


class ProductionGateError(RuntimeError):
    pass


CAST_BY_SCENE = {
    "01": S(C("yan_song"), C("yan_shifan"), C("lu_bing"), extras="crowd"),
    "02": S(C("yan_song", "support"), C("yan_shifan", "support"), C("lu_bing", "support"), visibility="hidden"),
    "03": S(C("xia_yan")),
    "04": S(C("xia_yan"), extras="few"),
    "05": S(C("xia_yan"), C("zeng_xian")),
    "06": S(C("zeng_xian"), extras="few"),
    "07": S(C("zeng_xian"), extras="crowd"),
    "08": S(visibility="hidden", extras="crowd"),
    "09": S(visibility="hidden", extras="many"),
    "10": S(C("zeng_xian"), extras="crowd"),
    "11": S(C("zeng_xian"), extras="crowd"),
    "12": S(C("zeng_xian"), extras="few"),
    "13": S(C("zeng_xian"), extras="many"),
    "14": S(visibility="hidden", extras="many"),
    "15": S(C("zeng_xian"), extras="crowd"),
    "16": S(C("zeng_xian"), extras="crowd"),
    "17": S(C("zeng_xian")),
    "18": S(C("zeng_xian")),
    "19": S(C("zeng_xian")),
    "20": S(C("zeng_xian", "support"), visibility="partial"),
    "21": S(visibility="hidden", extras="few"),
    "22": S(visibility="hidden", extras="few"),
    "23": S(visibility="hidden", extras="many"),
    "24": S(visibility="hidden", extras="crowd"),
    "25": S(C("zeng_xian")),
    "26": S(C("zeng_xian"), extras="crowd"),
    "27": S(C("jiajing")),
    "28": S(C("jiajing", "support"), visibility="partial"),
    "29": S(C("xia_yan"), C("yan_song"), extras="crowd"),
    "30": S(C("xia_yan")),
    "31": S(C("xia_yan")),
    "32": S(C("xia_yan"), C("yan_song")),
    "33": S(C("yan_song"), extras="crowd"),
    "34": S(C("xia_yan"), extras="few"),
    "35": S(C("yan_song")),
    "36": S(C("xia_yan")),
    "37": S(C("jiajing")),
    "38": S(visibility="hidden", extras="few"),
    "39": S(C("yan_song"), extras="few"),
    "40": S(C("yan_song"), extras="few"),
    "41": S(C("yan_song"), C("yan_shifan")),
    "42": S(C("yan_shifan"), C("yan_song")),
    "43": S(C("yan_song"), C("yan_shifan", "support")),
    "44": S(C("yan_shifan"), C("yan_song", "support")),
    "45": S(C("yan_shifan"), C("lu_bing")),
    "46": S(C("yan_shifan"), C("lu_bing")),
    "47": S(C("lu_bing"), C("yan_shifan")),
    "48": S(C("xia_yan"), C("zhang_cong"), extras="crowd"),
    "49": S(C("lu_bing"), C("yan_shifan")),
    "50": S(visibility="hidden"),
    "51": S(C("xia_yan"), C("zeng_xian")),
    "52": S(C("zeng_xian"), extras="few"),
    "53": S(C("lu_bing")),
    "54": S(C("lu_bing"), C("yan_shifan"), C("chou_luan", "support"), visibility="partial"),
    "55": S(C("chou_luan")),
    "56": S(C("zeng_xian"), C("chou_luan")),
    "57": S(C("chou_luan")),
    "58": S(C("yan_song"), C("yan_shifan"), C("lu_bing"), C("chou_luan")),
    "59": S(C("zeng_xian"), C("yan_song"), C("yan_shifan"), C("lu_bing")),
    "60": S(C("xia_yan", "background"), C("zeng_xian", "background"), visibility="hidden"),
}


def scene_reference_members(scene_id: str) -> tuple[str, ...]:
    return tuple(member.role_id for member in CAST_BY_SCENE[scene_id].members)


def reference_key(scene_id: str) -> str:
    members = scene_reference_members(scene_id)
    return members[0] if len(members) == 1 else "__".join(members)


def _expected_reference_keys() -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(reference_key(scene.scene_id) for scene in SCENES if scene.scene_id in CAST_BY_SCENE and CAST_BY_SCENE[scene.scene_id].members)
    )


def _atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8-sig", newline="") as handle:
            handle.write(text)
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _atomic_json(path: Path, value: Any) -> None:
    _atomic_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def _atomic_csv(path: Path, rows: Sequence[dict[str, Any]], fields: Sequence[str]) -> None:
    import io

    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(fields), extrasaction="raise")
    writer.writeheader()
    writer.writerows(rows)
    _atomic_text(path, buffer.getvalue())


def _write_production_csv(path: Path, rows: Sequence[dict[str, Any]], fields: Sequence[str]) -> None:
    _atomic_csv(path, rows, fields)


def _write_reference_pending_manifest(output_dir: Path) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    for reference_key_value in _expected_reference_keys():
        filename = f"{reference_key_value}.png"
        path = output_dir / filename
        record: dict[str, Any] = {
            "reference_key": reference_key_value,
            "path": f"references/{filename}",
            "status": "pending",
            "width": None,
            "height": None,
            "sha256": None,
        }
        if len(reference_key_value.split("__")) == 1:
            stage = character_assets.ASSET_STAGE_IDS[reference_key_value]
            source = resolve_asset(
                Path("assets") / "character_heads" / f"{reference_key_value}_{stage}.png",
                root=REPOSITORY_ROOT,
            )
            if source.is_file():
                with Image.open(source) as image:
                    width, height = image.size
                record["width"] = width
                record["height"] = height
                record["sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
        records.append(record)
    value = {
        "status": "pending",
        "references": records,
    }
    _atomic_json(output_dir / "_reference_manifest.json", value)
    return value


def _identity_entries(identity_manifest: Path) -> dict[str, dict[str, Any]]:
    value = json.loads(identity_manifest.read_text(encoding="utf-8"))
    if isinstance(value, list):
        entries = value
    elif isinstance(value, dict):
        entries = value.get("roles") or value.get("identities") or value.get("entries")
    else:
        entries = None
    if not isinstance(entries, list):
        raise ValueError(f"identity manifest has no role entries: {identity_manifest}")
    result: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("role_id"):
            raise ValueError(f"invalid identity entry in {identity_manifest}")
        result[str(entry["role_id"])] = entry
    return result


def _canonical_head_path(
    role_id: str,
    identity_manifest: Path,
    identities: dict[str, dict[str, Any]],
) -> Path:
    entry = identities.get(role_id)
    value = entry.get("canonical_head") if entry else None
    if not value:
        value = identity_manifest.parent / "canonical_heads" / f"{role_id}.png"
    path = Path(value)
    if not path.is_absolute():
        path = identity_manifest.parent / path
    return path


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _resolve_v1_keyframe(relative_path: Path) -> Path:
    if relative_path.is_absolute():
        return relative_path
    candidates = (
        REPOSITORY_ROOT / relative_path,
        resolve_asset(relative_path, root=REPOSITORY_ROOT),
        Path.cwd() / relative_path,
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve(strict=False)
    return candidates[0].resolve(strict=False)


def _copy_atomic(source: Path, output: Path) -> None:
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output.name}.",
        suffix=".tmp",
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


def build_reference_sheets(identity_manifest: Path, output_dir: Path) -> dict[str, Any]:
    identities = _identity_entries(identity_manifest)
    output_dir.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    expected_keys = _expected_reference_keys()
    missing = [
        role_id
        for key in expected_keys
        for role_id in key.split("__")
        if not _canonical_head_path(role_id, identity_manifest, identities).is_file()
    ]
    if missing:
        raise FileNotFoundError(
            "canonical heads are missing: " + ", ".join(dict.fromkeys(missing))
        )

    for key in expected_keys:
        role_ids = tuple(key.split("__"))
        single = len(role_ids) == 1
        output = output_dir / f"{key}.png"
        if single:
            source = _canonical_head_path(role_ids[0], identity_manifest, identities)
            _copy_atomic(source, output)
            with Image.open(output) as image:
                width, height = image.size
        else:
            if len(role_ids) > REFERENCE_MAX_ROLES:
                raise ValueError(f"reference {key} exceeds {REFERENCE_MAX_ROLES} roles")
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{output.name}.",
                suffix=".tmp",
                dir=output_dir,
            )
            os.close(descriptor)
            temporary = Path(temporary_name)
            try:
                board = Image.new("RGB", REFERENCE_SIZE, REFERENCE_BACKGROUND)
                cell_width = REFERENCE_SIZE[0] // len(role_ids)
                for index, role_id in enumerate(role_ids):
                    source = _canonical_head_path(role_id, identity_manifest, identities)
                    with Image.open(source) as source_image:
                        source_image.load()
                        portrait = source_image.convert("RGB").copy()
                    portrait.thumbnail((cell_width, REFERENCE_SIZE[1]), Image.Resampling.LANCZOS)
                    left = index * cell_width + (cell_width - portrait.width) // 2
                    top = (REFERENCE_SIZE[1] - portrait.height) // 2
                    board.paste(portrait, (left, top))
                    portrait.close()
                board.save(temporary, format="PNG")
                board.close()
                os.replace(temporary, output)
            except BaseException:
                temporary.unlink(missing_ok=True)
                raise
            width, height = REFERENCE_SIZE
        records.append(
            {
                "reference_key": key,
                "role_ids": list(role_ids),
                "path": f"references/{output.name}",
                "width": width,
                "height": height,
                "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            }
        )

    value = {
        "status": "generated",
        "references": records,
    }
    _atomic_json(output_dir / "_reference_manifest.json", value)
    return value


def write_zhang_cong_head_manifest(global_manifest: Path, output: Path) -> Path:
    with global_manifest.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = list(reader.fieldnames or [])
        rows = [row.copy() for row in reader if row.get("name") == "zhang_cong_elder"]
    if len(rows) != 1:
        raise ValueError(
            f"expected exactly one zhang_cong_elder row in {global_manifest}, found {len(rows)}"
        )
    declared_reference = Path(rows[0]["ref_image"])
    reference = resolve_asset(declared_reference, root=REPOSITORY_ROOT)
    if not reference.is_file() and not declared_reference.is_absolute():
        reference = global_manifest.parent / declared_reference
    rows[0]["ref_image"] = os.path.relpath(
        reference.resolve(strict=False),
        output.parent.absolute(),
    ).replace(os.sep, "/")
    _atomic_csv(output, rows, fields)
    return output


def _resolve_identity_module() -> Any:
    global identity_qa
    if identity_qa is None:
        try:
            from scripts import identity_qa as identity_qa_module
        except ImportError:  # Direct CLI execution puts scripts/ first on sys.path.
            import identity_qa as identity_qa_module  # type: ignore[no-redef]

        identity_qa = identity_qa_module
    return identity_qa


def write_zhang_cong_approval(
    head: Path,
    approval: Path,
    *,
    operator: str,
    reason: str,
    approved_at: str | None = None,
) -> dict[str, Any]:
    return _resolve_identity_module().approve_zhang_cong_head(
        head,
        approval,
        operator=operator,
        reason=reason,
        approved_at=approved_at,
    )


def run_identity_command(root: Path, model_dir: Path) -> dict[str, Any]:
    identity_module = _resolve_identity_module()

    baseline = identity_module.build_identity_baseline(
        GLOBAL_HEAD_MANIFEST,
        model_dir,
        root / "identity",
        zhang_cong_head=ZHANG_CONG_GENERATED_HEAD,
        zhang_cong_approval=root / "identity" / "zhang_cong_head_approval.json",
    )
    if baseline.get("status") != "complete":
        raise RuntimeError(
            "identity baseline is not complete: " + str(baseline.get("status"))
        )
    references = build_reference_sheets(
        root / "identity" / "identity_manifest.json",
        root / "references",
    )
    report = {
        "baseline": baseline,
        "references": references,
    }
    _atomic_json(root / "identity" / "_identity_build_report.json", report)
    return report


def _scene_cast_value(cast: SceneCast) -> list[dict[str, Any]]:
    return [
        {
            "role_id": member.role_id,
            "stage_id": member.stage_id,
            "screen_order": member.screen_order,
            "prominence": member.prominence,
        }
        for member in cast.members
    ]


def write_production(
    root: Path,
    qa_path: Path,
    srt_path: Path,
    duration: float = 460.18,
) -> dict[str, Any]:
    if abs(float(duration) - EXPECTED_DURATION_SEC) > 1e-9:
        raise ValueError(
            f"609 v2 production duration must be exactly {EXPECTED_DURATION_SEC:.2f}s"
        )
    shots = build_shot_plan(qa_path, srt_path, duration)
    if len(shots) != EXPECTED_SHOT_COUNT:
        raise ValueError(
            f"609 v2 production requires exactly {EXPECTED_SHOT_COUNT} shots"
        )
    scene_lookup = {scene.scene_id: scene for scene in SCENES}
    root.mkdir(parents=True, exist_ok=True)

    keyframe_rows: list[dict[str, Any]] = []
    for scene in SCENES:
        cast = CAST_BY_SCENE[scene.scene_id]
        base_image = V1_KEYFRAME_ROOT / f"{scene.scene_id}_{scene.title}.png"
        resolved_base = _resolve_v1_keyframe(base_image)
        if not resolved_base.is_file():
            raise FileNotFoundError(f"v1 keyframe is missing: {base_image}")
        keyframe_rows.append(
            {
                "name": f"{scene.scene_id}_{scene.title}",
                "scene_id": scene.scene_id,
                "base_image": base_image.as_posix(),
                "base_sha256": _sha256_file(resolved_base),
                "cast_json": json.dumps(
                    _scene_cast_value(cast),
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
                "identity_visibility": cast.identity_visibility,
                "allowed_extra_people": cast.allowed_extra_people,
            }
        )
    _write_production_csv(root / "keyframes.csv", keyframe_rows, KEYFRAME_FIELDS)

    pilot_rows = [
        row for row in keyframe_rows if row["scene_id"] in PILOT_SCENES
    ]
    _write_production_csv(root / "pilot_keyframes.csv", pilot_rows, KEYFRAME_FIELDS)

    shot_rows: list[dict[str, Any]] = []
    for shot in shots:
        scene = scene_lookup[shot["scene_id"]]
        shot_rows.append(
            {
                **shot,
                "video_prompt": (
                    "首帧严格锁定。"
                    + scene.motion
                    + "保持同一人物脸型、服饰、帽子和场景，镜头稳定，动作自然；"
                    "不新增人物，不改变构图，不生成文字或水印。"
                ),
                "duration_api": requested_api_duration(shot["duration_sec"]),
            }
        )
    _write_production_csv(root / "shots.csv", shot_rows, SHOT_FIELDS)

    selected_ids = set(EXPECTED_C_SHOTS)
    selected_shot_ids = [shot["shot_id"] for shot in shot_rows if shot["shot_id"] in selected_ids]
    if selected_shot_ids != list(EXPECTED_C_SHOTS):
        raise ValueError("PRIORITY_C does not produce the exact expected C-shot sequence")
    c_rows = [
        {
            "name": shot["shot_id"],
            "prompt": shot["video_prompt"],
            "duration": shot["duration_api"],
            "size": "1920x1080",
            "ref_image": (
                f"keyframes/{shot['scene_id']}_"
                f"{scene_lookup[shot['scene_id']].title}.png"
            ),
        }
        for shot in shot_rows
        if shot["shot_id"] in selected_ids
    ]
    _write_production_csv(root / "video_C_v2.csv", c_rows, VIDEO_C_FIELDS)
    if len(c_rows) != len(EXPECTED_C_SHOTS):
        raise ValueError("609 v2 production requires exactly 25 C video tasks")
    if len(shot_rows) - len(c_rows) != EXPECTED_LOCAL_SHOT_COUNT:
        raise ValueError("609 v2 production requires exactly 50 local shots")

    scene_cast_rows = [
        {
            "scene_id": scene.scene_id,
            "title": scene.title,
            "members": _scene_cast_value(CAST_BY_SCENE[scene.scene_id]),
            "identity_visibility": CAST_BY_SCENE[scene.scene_id].identity_visibility,
            "allowed_extra_people": CAST_BY_SCENE[scene.scene_id].allowed_extra_people,
        }
        for scene in SCENES
    ]
    _atomic_json(root / "scene_casts.json", {"scenes": scene_cast_rows})
    write_zhang_cong_head_manifest(
        GLOBAL_HEAD_MANIFEST,
        root / "identity" / "zhang_cong_head.csv",
    )

    report = {
        "episode": 609,
        "pipeline_version": 2,
        "keyframes": len(keyframe_rows),
        "pilot": len(pilot_rows),
        "pilot_scenes": list(PILOT_SCENES),
        "video_C": len(c_rows),
        "shots": len(shot_rows),
        "local_shots": len(shot_rows) - len(c_rows),
        "duration": round(sum(shot["duration_sec"] for shot in shot_rows), 3),
        "v1_touched": False,
    }
    _atomic_json(root / "_plan_report.json", report)
    return report


def _composite_module() -> Any:
    try:
        from scripts import composite_scene_assets
    except ImportError:  # Direct CLI execution.
        import composite_scene_assets  # type: ignore[no-redef]
    return composite_scene_assets


composite_scene_assets = _composite_module()


def _keyframe_qa_module() -> Any:
    try:
        from scripts import keyframe_qa
    except ImportError:  # Direct CLI execution.
        import keyframe_qa  # type: ignore[no-redef]
    return keyframe_qa


def _identity_module() -> Any:
    global identity_qa
    if identity_qa is None:
        try:
            from scripts import identity_qa as module
        except ImportError:  # Direct CLI execution.
            import identity_qa as module  # type: ignore[no-redef]
        identity_qa = module
    return identity_qa


def _load_keyframe_rows(root: Path) -> dict[str, dict[str, str]]:
    manifest = root / "keyframes.csv"
    try:
        with manifest.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames != KEYFRAME_FIELDS:
                raise ValueError(
                    f"keyframe manifest fields are stale: {reader.fieldnames}"
                )
            rows = list(reader)
    except (OSError, csv.Error) as error:
        raise ProductionGateError(f"keyframe manifest is unavailable: {manifest}") from error
    by_scene: dict[str, dict[str, str]] = {}
    for row in rows:
        scene_id = str(row.get("scene_id") or "").strip()
        if not scene_id:
            raise ProductionGateError("keyframe manifest contains an empty scene_id")
        if scene_id in by_scene:
            raise ProductionGateError(
                f"keyframe manifest contains duplicate scene {scene_id}"
            )
        by_scene[scene_id] = row
    if set(by_scene) != {scene.scene_id for scene in SCENES}:
        raise ProductionGateError(
            "keyframe manifest must contain exactly scenes 01 through 60"
        )
    return by_scene


def _relative_to_root(root: Path, path: Path) -> str:
    resolved = path.resolve(strict=False)
    try:
        return resolved.relative_to(root.resolve(strict=False)).as_posix()
    except ValueError:
        return str(resolved)


def _path_within(path: Path, root: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(root.resolve(strict=False))
    except ValueError:
        return False
    return True


def _evidence_path(root: Path, value: Any, label: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ProductionGateError(f"pilot evidence has no {label} path")
    declared = Path(value)
    if declared.is_absolute():
        return declared.resolve(strict=False)
    root_candidate = (root / declared).resolve(strict=False)
    repository_candidate = (REPOSITORY_ROOT / declared).resolve(strict=False)
    library_candidate = resolve_asset(declared, root=root)
    cwd_candidate = (Path.cwd() / declared).resolve(strict=False)
    for candidate in (
        root_candidate,
        repository_candidate,
        library_candidate,
        cwd_candidate,
    ):
        if candidate.exists():
            return candidate
    return root_candidate


def _pilot_identity_evaluator(root: Path) -> Any:
    identity = _identity_module()
    identity_manifest = root / "identity" / "identity_manifest.json"
    if not identity_manifest.is_file():
        raise ProductionGateError(f"identity manifest is missing: {identity_manifest}")
    thresholds = identity.thresholds_from_report(
        root / "identity" / "identity_baseline_report.json"
    )
    identity_manifest_sha256 = _sha256_file(identity_manifest)
    model_dir = Path("tmp/identity_models")

    def evaluate(image: Path, scene: dict[str, Any]) -> dict[str, Any]:
        cast = SceneCast(
            members=tuple(
                CastMember(
                    role_id=str(member["role_id"]),
                    stage_id=str(member["stage_id"]),
                    screen_order=int(member["screen_order"]),
                    prominence=str(member["prominence"]),
                )
                for member in scene["members"]
            ),
            identity_visibility=str(scene["identity_visibility"]),
            allowed_extra_people=str(scene["allowed_extra_people"]),
        )
        result = identity.evaluate_scene_image(
            image,
            cast,
            identity_manifest,
            model_dir,
            thresholds,
        )
        if not isinstance(result, dict):
            raise ValueError("identity evaluator returned a non-object result")
        result["identity_manifest_sha256"] = identity_manifest_sha256
        return result

    return evaluate


def _pilot_identity_evidence(root: Path) -> dict[str, Any]:
    identity = _identity_module()
    identity_manifest = root / "identity" / "identity_manifest.json"
    threshold_report = root / "identity" / "identity_baseline_report.json"
    if not identity_manifest.is_file():
        raise ProductionGateError("pilot identity manifest is missing")
    if not threshold_report.is_file():
        raise ProductionGateError("pilot threshold report is missing")

    implementation_sources: list[dict[str, str]] = []
    for declared_source in PILOT_IDENTITY_SOURCE_PATHS:
        source = Path(declared_source)
        resolved_source = (
            source
            if source.is_absolute()
            else REPOSITORY_ROOT / source
        )
        if not resolved_source.is_file():
            raise ProductionGateError(
                f"pilot identity QA source is missing: {source.as_posix()}"
            )
        implementation_sources.append(
            {
                "path": source.as_posix(),
                "sha256": _sha256_file(resolved_source),
            }
        )
    implementation_sha256 = hashlib.sha256(
        json.dumps(
            {
                "contract_version": PILOT_IDENTITY_QA_CONTRACT_VERSION,
                "sources": implementation_sources,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()

    try:
        thresholds = identity.thresholds_from_report(threshold_report)
        role_min_margins = thresholds.role_min_margins
        canonical_role_margins = (
            None
            if role_min_margins is None
            else {
                role_id: float(role_min_margins[role_id])
                for role_id in sorted(role_min_margins)
            }
        )
        fixed_floors = {
            key: identity.IDENTITY_THRESHOLD_FLOOR[key]
            for key in sorted(identity.IDENTITY_THRESHOLD_FLOOR)
        }
    except Exception as error:
        raise ProductionGateError(
            f"pilot threshold configuration is invalid: {error}"
        ) from error
    return {
        "contract_version": PILOT_IDENTITY_QA_CONTRACT_VERSION,
        "implementation_sources": implementation_sources,
        "implementation_sha256": implementation_sha256,
        "identity_manifest": "identity/identity_manifest.json",
        "identity_manifest_sha256": _sha256_file(identity_manifest),
        "threshold_report": "identity/identity_baseline_report.json",
        "threshold_report_sha256": _sha256_file(threshold_report),
        "canonical_thresholds": {
            "min_cosine": thresholds.min_cosine,
            "min_margin": thresholds.min_margin,
            "min_face_pixels": thresholds.min_face_pixels,
            "detector_score": thresholds.detector_score,
            "role_min_margins": canonical_role_margins,
        },
        "fixed_floors": fixed_floors,
    }


def _validate_pilot_identity_evidence(
    stored: Any,
    current: Mapping[str, Any],
) -> None:
    if (
        not isinstance(stored, Mapping)
        or stored.get("contract_version") != current["contract_version"]
    ):
        raise ProductionGateError("pilot identity QA contract is stale")
    if (
        stored.get("implementation_sources") != current["implementation_sources"]
        or stored.get("implementation_sha256")
        != current["implementation_sha256"]
    ):
        raise ProductionGateError(
            "pilot identity QA implementation evidence is stale"
        )
    if (
        stored.get("identity_manifest") != current["identity_manifest"]
        or stored.get("identity_manifest_sha256")
        != current["identity_manifest_sha256"]
        or stored.get("threshold_report") != current["threshold_report"]
        or stored.get("threshold_report_sha256")
        != current["threshold_report_sha256"]
    ):
        if (
            stored.get("threshold_report") != current["threshold_report"]
            or stored.get("threshold_report_sha256")
            != current["threshold_report_sha256"]
        ):
            raise ProductionGateError(
                "pilot identity QA threshold report evidence is stale"
            )
        raise ProductionGateError("pilot identity manifest evidence is stale")
    if (
        stored.get("canonical_thresholds") != current["canonical_thresholds"]
        or stored.get("fixed_floors") != current["fixed_floors"]
    ):
        raise ProductionGateError(
            "pilot identity QA threshold configuration is stale"
        )
    if dict(stored) != dict(current):
        raise ProductionGateError("pilot identity QA evidence is invalid")


def _detect_base_faces(root: Path, base_image: Path) -> list[Any]:
    identity = _identity_module()
    thresholds = identity.thresholds_from_report(
        root / "identity" / "identity_baseline_report.json"
    )
    model_path = Path("tmp/identity_models") / identity.YUNET["name"]
    identity.ensure_model(
        model_path,
        url=str(identity.YUNET["url"]),
        expected_bytes=int(identity.YUNET["bytes"]),
        expected_sha256=str(identity.YUNET["sha256"]),
    )
    session = identity._onnx_session(model_path)
    with Image.open(base_image) as image:
        image.load()
        return identity.detect_faces(
            image,
            session,
            score_threshold=thresholds.detector_score,
            min_face_pixels=thresholds.min_face_pixels,
        )


def _plan_scene(
    root: Path,
    scene_id: str,
    row: dict[str, str],
    assets: dict[str, dict[str, Any]],
) -> tuple[Path, dict[str, Any]]:
    composite = _composite_module()
    base_image = _resolve_v1_keyframe(Path(row["base_image"]))
    if not base_image.is_file():
        raise ProductionGateError(f"v1 keyframe is missing for scene {scene_id}")
    if _sha256_file(base_image) != row["base_sha256"]:
        raise ProductionGateError(f"v1 keyframe SHA-256 is stale for scene {scene_id}")
    cast = CAST_BY_SCENE[scene_id]
    target_faces = (
        []
        if cast.identity_visibility == "hidden"
        else _detect_base_faces(root, base_image)
    )
    plan = composite.build_scene_plan(
        scene_id,
        base_image,
        cast,
        assets,
        target_faces,
        assets_manifest=root / "character_assets" / "manifest.json",
    )
    plan_path = root / "scene_composites" / "plans" / f"{scene_id}.json"
    return plan_path, composite.write_scene_plan(plan_path, plan)


def _pilot_manifest_document(
    asset_manifest_sha256: str,
    identity_qa_evidence: Mapping[str, Any],
    records: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    composite = _composite_module()
    return {
        "schema_version": PRODUCTION_GATE_SCHEMA_VERSION,
        "composite_algorithm_version": composite.COMPOSITE_ALGORITHM_VERSION,
        "composite_plan_algorithm_version": (
            composite.COMPOSITE_PLAN_ALGORITHM_VERSION
        ),
        "asset_manifest_sha256": asset_manifest_sha256,
        "identity_qa_evidence": dict(identity_qa_evidence),
        "scenes": [dict(record) for record in records],
    }


def _write_composite_manifest_document(
    path: Path,
    document: Mapping[str, Any],
) -> None:
    _atomic_json(path, document)
    _composite_module().validate_composite_manifest(path)


def _pilot_record_from_composite(
    root: Path,
    scene_id: str,
    record: Mapping[str, Any],
) -> dict[str, Any]:
    output = Path(str(record.get("output") or ""))
    plan = Path(str(record.get("plan") or ""))
    qa_report = Path(str(record.get("identity_qa_report") or ""))
    base = Path(str(record.get("base_image") or ""))
    result = {
        "scene_id": scene_id,
        "status": "approved"
        if record.get("status") == "approved"
        else "rejected",
        "output": _relative_to_root(root, output),
        "output_sha256": str(record.get("output_sha256") or ""),
        "plan": _relative_to_root(root, plan),
        "plan_sha256": _sha256_file(plan),
        "qa_report": _relative_to_root(root, qa_report),
        "qa_report_sha256": _sha256_file(qa_report),
        "base_image": _relative_to_root(root, base),
        "base_sha256": str(record.get("base_sha256") or ""),
    }
    _validate_pilot_evidence_record(result, expected_scene_id=scene_id)
    return result


def _run_pilot_scene(root: Path, scene_id: str) -> dict[str, Any]:
    if scene_id not in PILOT_SCENES:
        raise ProductionGateError(f"scene {scene_id} is not a Pilot scene")
    root = root.resolve(strict=False)
    rows = _load_keyframe_rows(root)
    assets = validate_asset_manifest(
        root / "character_assets" / "manifest.json"
    )
    _, plan = _plan_scene(root, scene_id, rows[scene_id], assets)
    composite = _composite_module()
    composite.render_batch(
        root,
        scene_ids=[scene_id],
        after_pilot=False,
    )
    regular_manifest = root / "scene_composites" / "manifest.json"
    regular_document = json.loads(
        regular_manifest.read_text(encoding="utf-8-sig")
    )
    rendered = next(
        record
        for record in regular_document["scenes"]
        if str(record.get("scene_id")) == scene_id
    )

    isolated_manifest = root / PILOT_MANIFEST_PATH
    isolated_document = {
        "schema_version": composite.COMPOSITE_MANIFEST_SCHEMA_VERSION,
        "composite_algorithm_version": composite.COMPOSITE_ALGORITHM_VERSION,
        "assets_manifest_sha256": _sha256_file(
            root / "character_assets" / "manifest.json"
        ),
        "scenes": [rendered],
    }
    _write_composite_manifest_document(isolated_manifest, isolated_document)

    qa_manifest = (
        root
        / "scene_composites"
        / "pilot_qa"
        / scene_id
        / "keyframes.csv"
    )
    qa_row = {
        "name": Path(str(rendered["output"])).stem,
        "scene_id": scene_id,
        "base_image": rows[scene_id]["base_image"],
        "base_sha256": rows[scene_id]["base_sha256"],
        "cast_json": rows[scene_id]["cast_json"],
        "identity_visibility": rows[scene_id]["identity_visibility"],
        "allowed_extra_people": rows[scene_id]["allowed_extra_people"],
    }
    _atomic_csv(qa_manifest, [qa_row], KEYFRAME_FIELDS)
    _keyframe_qa_module().run_qa(
        qa_manifest,
        root / "keyframes",
        root / "keyframes" / "qa" / "pilot" / scene_id,
        allow_incomplete=True,
        write_contact_sheet_image=False,
        scene_casts=root / "scene_casts.json",
        identity_evaluator=_pilot_identity_evaluator(root),
        composite_manifest=isolated_manifest,
        require_composite_evidence=True,
    )
    finalized = composite.validate_composite_manifest(isolated_manifest)[scene_id]
    if finalized.get("plan_sha256") != plan.get("plan_sha256"):
        raise ProductionGateError(
            f"Pilot plan changed during QA for scene {scene_id}"
        )
    return _pilot_record_from_composite(root, scene_id, finalized)


def _validate_sha256(value: Any, label: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(character not in "0123456789abcdef" for character in value)
    ):
        raise ProductionGateError(f"pilot evidence has invalid {label}")
    return value


def _validate_pilot_evidence_record(
    record: Mapping[str, Any],
    *,
    expected_scene_id: str,
) -> None:
    fields = {
        "scene_id",
        "status",
        "output",
        "output_sha256",
        "plan",
        "plan_sha256",
        "qa_report",
        "qa_report_sha256",
        "base_image",
        "base_sha256",
    }
    if not isinstance(record, Mapping) or set(record) != fields:
        raise ProductionGateError("pilot evidence record has invalid fields")
    if record.get("scene_id") != expected_scene_id:
        raise ProductionGateError("pilot evidence scene_id is stale")
    if record.get("status") not in {"approved", "rejected"}:
        raise ProductionGateError("pilot evidence status is invalid")
    for field in ("output", "plan", "qa_report", "base_image"):
        if not isinstance(record.get(field), str) or not record[field].strip():
            raise ProductionGateError(f"pilot evidence has no {field}")
    for field in (
        "output_sha256",
        "plan_sha256",
        "qa_report_sha256",
        "base_sha256",
    ):
        _validate_sha256(record.get(field), field)


def _validate_pilot_evidence_files(
    root: Path,
    records: Sequence[Mapping[str, Any]],
) -> None:
    checks = (
        ("output", "output_sha256", "output"),
        ("plan", "plan_sha256", "plan"),
        ("qa_report", "qa_report_sha256", "QA report"),
        ("base_image", "base_sha256", "base image"),
    )
    for record in records:
        for path_field, hash_field, label in checks:
            path = _evidence_path(root, record[path_field], label)
            if not (
                _path_within(path, root)
                or (
                    path_field == "base_image"
                    and _path_within(path, REPOSITORY_ROOT)
                )
            ):
                raise ProductionGateError(
                    f"pilot {label} is outside the production root "
                    f"for scene {record['scene_id']}"
                )
            if not path.is_file():
                raise ProductionGateError(
                    f"pilot {label} is missing for scene {record['scene_id']}"
                )
            if _sha256_file(path) != record[hash_field]:
                raise ProductionGateError(
                    f"pilot {label} SHA-256 is stale for scene {record['scene_id']}"
                )


def _validate_pilot_manifest(
    root: Path,
    *,
    asset_manifest_sha256: str,
    identity_qa_evidence: Mapping[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    path = root / PILOT_MANIFEST_PATH
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise ProductionGateError("pilot manifest is missing or malformed") from error
    if not isinstance(value, dict):
        raise ProductionGateError("pilot manifest must be an object")
    composite = _composite_module()
    if value.get("schema_version") != PRODUCTION_GATE_SCHEMA_VERSION:
        raise ProductionGateError("pilot manifest schema is stale")
    if value.get("composite_algorithm_version") != composite.COMPOSITE_ALGORITHM_VERSION:
        raise ProductionGateError("pilot manifest composite algorithm is stale")
    if (
        value.get("composite_plan_algorithm_version")
        != composite.COMPOSITE_PLAN_ALGORITHM_VERSION
    ):
        raise ProductionGateError("pilot manifest plan algorithm is stale")
    if value.get("asset_manifest_sha256") != asset_manifest_sha256:
        raise ProductionGateError("pilot manifest asset SHA-256 is stale")
    _validate_pilot_identity_evidence(
        value.get("identity_qa_evidence"),
        identity_qa_evidence,
    )
    scenes = value.get("scenes")
    if not isinstance(scenes, list) or len(scenes) != len(PILOT_SCENES):
        raise ProductionGateError("pilot manifest must contain exactly three scenes")
    records: list[dict[str, Any]] = []
    for expected_scene_id, record in zip(PILOT_SCENES, scenes, strict=True):
        if not isinstance(record, Mapping):
            raise ProductionGateError("pilot manifest scene must be an object")
        normalized = dict(record)
        _validate_pilot_evidence_record(
            normalized,
            expected_scene_id=expected_scene_id,
        )
        records.append(normalized)
    return value, records


def run_pilot_gate(root: Path) -> dict[str, Any]:
    root = root.resolve(strict=False)
    asset_manifest = root / "character_assets" / "manifest.json"
    try:
        assets = validate_asset_manifest(asset_manifest)
    except Exception as error:
        raise ProductionGateError(f"asset manifest is invalid: {error}") from error
    if set(assets) != set(character_assets.ASSET_ROLE_IDS) or any(
        assets[role_id].get("qa_status") != "approved"
        for role_id in character_assets.ASSET_ROLE_IDS
    ):
        raise ProductionGateError("all eight character assets must be approved")

    identity_qa_evidence = _pilot_identity_evidence(root)
    asset_manifest_sha256 = _sha256_file(asset_manifest)
    records: list[dict[str, Any]] = []
    for scene_id in PILOT_SCENES:
        evidence = _run_pilot_scene(root, scene_id)
        if not isinstance(evidence, Mapping):
            raise ProductionGateError(
                f"Pilot evidence for scene {scene_id} is malformed"
            )
        normalized = dict(evidence)
        _validate_pilot_evidence_record(
            normalized,
            expected_scene_id=scene_id,
        )
        records.append(normalized)

    if _pilot_identity_evidence(root) != identity_qa_evidence:
        raise ProductionGateError(
            "pilot identity QA evidence changed while scenes were running"
        )
    _validate_pilot_evidence_files(root, records)
    is_approved = all(record["status"] == "approved" for record in records)
    pilot_document = _pilot_manifest_document(
        asset_manifest_sha256,
        identity_qa_evidence,
        records,
    )
    _atomic_json(root / PILOT_MANIFEST_PATH, pilot_document)
    pilot_manifest_sha256 = _sha256_file(root / PILOT_MANIFEST_PATH)
    gate = {
        "schema_version": PRODUCTION_GATE_SCHEMA_VERSION,
        "status": "approved" if is_approved else "rejected",
        "scene_ids": list(PILOT_SCENES),
        "scenes": records,
        "asset_manifest": "character_assets/manifest.json",
        "asset_manifest_sha256": asset_manifest_sha256,
        "identity_qa_evidence": identity_qa_evidence,
        "pilot_manifest": PILOT_MANIFEST_PATH.as_posix(),
        "pilot_manifest_sha256": pilot_manifest_sha256,
        "composite_algorithm_version": _composite_module().COMPOSITE_ALGORITHM_VERSION,
        "composite_plan_algorithm_version": (
            _composite_module().COMPOSITE_PLAN_ALGORITHM_VERSION
        ),
    }
    _atomic_json(root / PILOT_GATE_PATH, gate)
    return gate


def require_pilot_gate(root: Path) -> dict[str, Any]:
    root = root.resolve(strict=False)
    try:
        gate_path = root / PILOT_GATE_PATH
        gate = json.loads(gate_path.read_text(encoding="utf-8-sig"))
        if not isinstance(gate, dict):
            raise ProductionGateError("pilot gate must be an object")
        if gate.get("schema_version") != PRODUCTION_GATE_SCHEMA_VERSION:
            raise ProductionGateError("pilot gate schema is stale")
        if gate.get("status") != "approved":
            raise ProductionGateError("pilot gate status is not approved")
        if gate.get("scene_ids") != list(PILOT_SCENES):
            raise ProductionGateError("pilot gate scene IDs are not 18,45,58")
        composite = _composite_module()
        if gate.get("composite_algorithm_version") != composite.COMPOSITE_ALGORITHM_VERSION:
            raise ProductionGateError("pilot gate composite algorithm is stale")
        if (
            gate.get("composite_plan_algorithm_version")
            != composite.COMPOSITE_PLAN_ALGORITHM_VERSION
        ):
            raise ProductionGateError("pilot gate plan algorithm is stale")
        if gate.get("asset_manifest") != "character_assets/manifest.json":
            raise ProductionGateError("pilot gate asset manifest path is invalid")
        if gate.get("pilot_manifest") != PILOT_MANIFEST_PATH.as_posix():
            raise ProductionGateError("pilot gate manifest path is invalid")

        asset_manifest = root / "character_assets" / "manifest.json"
        asset_manifest_sha256 = _sha256_file(asset_manifest)
        if gate.get("asset_manifest_sha256") != asset_manifest_sha256:
            raise ProductionGateError("pilot gate asset manifest SHA-256 is stale")
        assets = validate_asset_manifest(asset_manifest)
        if set(assets) != set(character_assets.ASSET_ROLE_IDS) or any(
            assets[role_id].get("qa_status") != "approved"
            for role_id in character_assets.ASSET_ROLE_IDS
        ):
            raise ProductionGateError("all eight character assets must be approved")

        identity_qa_evidence = _pilot_identity_evidence(root)
        _validate_pilot_identity_evidence(
            gate.get("identity_qa_evidence"),
            identity_qa_evidence,
        )
        pilot_manifest_path = root / PILOT_MANIFEST_PATH
        if gate.get("pilot_manifest_sha256") != _sha256_file(pilot_manifest_path):
            raise ProductionGateError("pilot manifest SHA-256 is stale")
        _, manifest_records = _validate_pilot_manifest(
            root,
            asset_manifest_sha256=asset_manifest_sha256,
            identity_qa_evidence=identity_qa_evidence,
        )
        gate_records = gate.get("scenes")
        if not isinstance(gate_records, list) or gate_records != manifest_records:
            raise ProductionGateError("pilot gate and manifest records disagree")
        if any(record.get("status") != "approved" for record in manifest_records):
            raise ProductionGateError("not every Pilot scene is approved")
        _validate_pilot_evidence_files(root, manifest_records)
        return gate
    except ProductionGateError as error:
        message = str(error)
        if message.startswith("pilot gate is not approved"):
            raise
        raise ProductionGateError(f"pilot gate is not approved: {message}") from error
    except Exception as error:
        raise ProductionGateError(
            f"pilot gate is not approved: {error}"
        ) from error


def _full_gate_path(
    root: Path,
    value: Any,
    label: str,
    *,
    allowed_root: Path,
    allow_repository: bool = False,
) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ProductionGateError(f"full keyframe gate has no {label} path")
    declared = Path(value)
    path = (
        declared.resolve(strict=False)
        if declared.is_absolute()
        else (root / declared).resolve(strict=False)
    )
    if not _path_within(path, allowed_root) and not (
        allow_repository and _path_within(path, REPOSITORY_ROOT)
    ):
        raise ProductionGateError(
            f"full keyframe gate {label} is outside its allowed root"
        )
    if not path.is_file():
        raise ProductionGateError(f"full keyframe gate {label} is missing: {path}")
    return path


def _full_gate_sha256(value: Any, label: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(character not in "0123456789abcdef" for character in value.lower())
    ):
        raise ProductionGateError(
            f"full keyframe gate has an invalid {label} SHA-256"
        )
    return value.lower()


def _same_resolved_path(first: Path, second: Path) -> bool:
    return os.path.normcase(str(first.resolve(strict=False))) == os.path.normcase(
        str(second.resolve(strict=False))
    )


def _resolve_gate_path(root: Path, value: Any) -> Path | None:
    if not isinstance(value, str) or not value.strip():
        return None
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = root / path
    return path.resolve(strict=False)


def _validate_pilot_continuity(
    root: Path,
    gate: Mapping[str, Any],
    scenes_by_id: Mapping[str, Mapping[str, Any]],
) -> None:
    if gate.get("status") != "approved":
        raise ProductionGateError("full keyframe gate requires an approved Pilot")
    if gate.get("scene_ids") != list(PILOT_SCENES):
        raise ProductionGateError(
            "full keyframe gate Pilot scenes are not 18,45,58"
        )
    pilot_records = gate.get("scenes")
    if pilot_records is None:
        return
    if not isinstance(pilot_records, list) or len(pilot_records) != len(PILOT_SCENES):
        raise ProductionGateError(
            "full keyframe gate requires exactly three Pilot records"
        )
    for expected_scene_id, record in zip(
        PILOT_SCENES,
        pilot_records,
        strict=True,
    ):
        if not isinstance(record, Mapping):
            raise ProductionGateError(
                f"full keyframe gate has malformed Pilot evidence for {expected_scene_id}"
            )
        if record.get("scene_id") != expected_scene_id:
            raise ProductionGateError(
                "full keyframe gate Pilot scene order is stale"
            )
        final = scenes_by_id[expected_scene_id]
        comparisons = (
            ("output", "path"),
            ("output_sha256", "sha256"),
            ("plan", "plan"),
            ("plan_sha256", "plan_sha256"),
            ("base_image", "base_image"),
            ("base_sha256", "base_sha256"),
        )
        for pilot_field, final_field in comparisons:
            pilot_value = record.get(pilot_field)
            final_value = final.get(final_field)
            if pilot_field.endswith("_sha256"):
                if (
                    not isinstance(pilot_value, str)
                    or str(final_value).lower() != pilot_value.lower()
                ):
                    raise ProductionGateError(
                        f"full keyframe gate Pilot evidence changed for scene "
                        f"{expected_scene_id}: {pilot_field}"
                    )
            elif not (
                isinstance(pilot_value, str)
                and isinstance(final_value, str)
                and (
                    pilot_path := _resolve_gate_path(root, pilot_value)
                ) is not None
                and _same_resolved_path(pilot_path, Path(final_value))
            ):
                raise ProductionGateError(
                    f"full keyframe gate Pilot evidence changed for scene "
                    f"{expected_scene_id}: {pilot_field}"
                )


def require_all_keyframes_approved(root: Path) -> dict[str, Any]:
    root = root.resolve(strict=False)
    approved_path = root / "keyframes" / "qa" / "approved_keyframes.json"
    try:
        document = json.loads(approved_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise ProductionGateError(
            f"full keyframe approval manifest is missing or malformed: {approved_path}"
        ) from error
    if not isinstance(document, dict):
        raise ProductionGateError("full keyframe approval manifest must be an object")
    if document.get("schema_version") != 2:
        raise ProductionGateError(
            "full keyframe approval manifest requires schema_version 2"
        )
    declared_identity_hash = _full_gate_sha256(
        document.get("identity_manifest_sha256"),
        "identity manifest",
    )
    scenes = document.get("scenes")
    if not isinstance(scenes, list) or len(scenes) != len(SCENES):
        raise ProductionGateError(
            "full keyframe approval manifest must contain exactly 60 scenes"
        )

    expected_scene_ids = tuple(scene.scene_id for scene in SCENES)
    normalized: list[dict[str, Any]] = []
    scenes_by_id: dict[str, dict[str, Any]] = {}
    output_paths: set[str] = set()
    output_hashes: set[str] = set()
    base_hashes: set[str] = set()
    plan_hashes: set[str] = set()
    for index, raw_scene in enumerate(scenes, 1):
        if not isinstance(raw_scene, Mapping):
            raise ProductionGateError(
                f"full keyframe approval scene {index} is not an object"
            )
        scene = dict(raw_scene)
        scene_id = str(scene.get("scene_id") or "").strip()
        if scene_id not in expected_scene_ids:
            raise ProductionGateError(
                "full keyframe approval manifest must contain scene IDs 01 through 60"
            )
        if scene_id in scenes_by_id:
            raise ProductionGateError(
                f"full keyframe approval manifest has duplicate scene {scene_id}"
            )
        if scene.get("status") != "approved":
            raise ProductionGateError(
                f"full keyframe approval scene {scene_id} is not approved"
            )

        raw_output = scene.get("path")
        if not isinstance(raw_output, str) or not raw_output.strip():
            raise ProductionGateError(
                f"full keyframe approval scene {scene_id} has no output path"
            )
        output = Path(raw_output).expanduser()
        output = (
            output.resolve(strict=False)
            if output.is_absolute()
            else (root / output).resolve(strict=False)
        )
        output_key = os.path.normcase(str(output))
        output_hash = _full_gate_sha256(
            scene.get("sha256"),
            f"scene {scene_id} output",
        )
        base_hash = _full_gate_sha256(
            scene.get("base_sha256"),
            f"scene {scene_id} base",
        )
        plan_hash = _full_gate_sha256(
            scene.get("plan_sha256"),
            f"scene {scene_id} plan",
        )
        _full_gate_sha256(
            scene.get("composite_report_sha256"),
            f"scene {scene_id} composite report",
        )
        if output_key in output_paths:
            raise ProductionGateError(
                "full keyframe approval manifest requires distinct output paths"
            )
        if output_hash in output_hashes:
            raise ProductionGateError(
                "full keyframe approval manifest requires distinct SHA-256 outputs"
            )
        if base_hash in base_hashes:
            raise ProductionGateError(
                "full keyframe approval manifest requires distinct SHA-256 v1 bases"
            )
        if plan_hash in plan_hashes:
            raise ProductionGateError(
                "full keyframe approval manifest requires distinct SHA-256 plans"
            )
        output_paths.add(output_key)
        output_hashes.add(output_hash)
        base_hashes.add(base_hash)
        plan_hashes.add(plan_hash)
        scene.update(
            {
                "scene_id": scene_id,
                "path": str(output),
                "sha256": output_hash,
                "base_sha256": base_hash,
                "plan_sha256": plan_hash,
            }
        )
        normalized.append(scene)
        scenes_by_id[scene_id] = scene
    if set(scenes_by_id) != set(expected_scene_ids):
        raise ProductionGateError(
            "full keyframe approval manifest must contain scene IDs 01 through 60"
        )

    composite_manifest = root / "scene_composites" / "manifest.json"
    if not composite_manifest.is_file():
        raise ProductionGateError(
            f"full keyframe gate composite manifest is missing: {composite_manifest}"
        )
    declared_composite_hash = _full_gate_sha256(
        document.get("composite_manifest_sha256"),
        "composite manifest",
    )
    if declared_composite_hash != _sha256_file(composite_manifest):
        raise ProductionGateError(
            "full keyframe gate composite manifest SHA-256 is stale"
        )
    try:
        composite_records = composite_scene_assets.validate_composite_manifest(
            composite_manifest
        )
    except Exception as error:
        raise ProductionGateError(
            f"full keyframe gate composite manifest is invalid: {error}"
        ) from error
    if (
        not isinstance(composite_records, Mapping)
        or set(composite_records) != set(expected_scene_ids)
    ):
        raise ProductionGateError(
            "full keyframe gate composite manifest must contain exactly 60 scenes"
        )

    for scene in normalized:
        scene_id = str(scene["scene_id"])
        record = composite_records.get(scene_id)
        if not isinstance(record, Mapping):
            raise ProductionGateError(
                f"full keyframe gate has no composite record for scene {scene_id}"
            )
        if record.get("scene_id") != scene_id or record.get("status") != "approved":
            raise ProductionGateError(
                f"full keyframe gate composite scene {scene_id} is not approved"
            )

        output = _full_gate_path(
            root,
            scene["path"],
            f"scene {scene_id} output",
            allowed_root=root / "keyframes",
        )
        base = _full_gate_path(
            root,
            scene.get("base_image"),
            f"scene {scene_id} base image",
            allowed_root=root,
            allow_repository=True,
        )
        plan = _full_gate_path(
            root,
            scene.get("plan"),
            f"scene {scene_id} plan",
            allowed_root=root / "scene_composites" / "plans",
        )
        report = _full_gate_path(
            root,
            scene.get("composite_report"),
            f"scene {scene_id} composite report",
            allowed_root=root / "scene_composites" / "reports",
        )

        expected_record_paths = (
            ("output", output),
            ("base_image", base),
            ("plan", plan),
            ("composite_report", report),
        )
        for record_field, approved_path in expected_record_paths:
            raw_record_path = record.get(record_field)
            if not isinstance(raw_record_path, str) or not raw_record_path.strip():
                raise ProductionGateError(
                    f"full keyframe gate composite scene {scene_id} has no "
                    f"{record_field}"
                )
            record_path = Path(raw_record_path)
            if not record_path.is_absolute():
                record_path = root / record_path
            if not _same_resolved_path(record_path, approved_path):
                raise ProductionGateError(
                    f"full keyframe gate composite scene {scene_id} does not "
                    f"name its approved {record_field}"
                )

        expected_record_hashes = (
            ("output_sha256", scene["sha256"]),
            ("base_sha256", scene["base_sha256"]),
            ("plan_sha256", scene["plan_sha256"]),
            (
                "composite_report_sha256",
                scene["composite_report_sha256"],
            ),
        )
        for record_field, approved_hash in expected_record_hashes:
            if (
                _full_gate_sha256(
                    record.get(record_field),
                    f"composite scene {scene_id} {record_field}",
                )
                != str(approved_hash).lower()
            ):
                raise ProductionGateError(
                    f"full keyframe gate composite scene {scene_id} has a stale "
                    f"{record_field}"
                )

        disk_hashes = (
            ("output", output, scene["sha256"]),
            ("base image", base, scene["base_sha256"]),
            ("plan", plan, scene["plan_sha256"]),
            (
                "composite report",
                report,
                scene["composite_report_sha256"],
            ),
        )
        for label, path, expected_hash in disk_hashes:
            if _sha256_file(path) != expected_hash:
                raise ProductionGateError(
                    f"full keyframe gate scene {scene_id} {label} SHA-256 "
                    "does not match disk"
                )

    pilot_gate = require_pilot_gate(root)
    identity_evidence = pilot_gate.get("identity_qa_evidence")
    if not isinstance(identity_evidence, Mapping):
        raise ProductionGateError(
            "full keyframe gate Pilot identity manifest evidence is missing"
        )
    pilot_identity_hash = _full_gate_sha256(
        identity_evidence.get("identity_manifest_sha256"),
        "Pilot identity manifest",
    )
    if pilot_identity_hash != declared_identity_hash:
        raise ProductionGateError(
            "full keyframe gate identity manifest changed after Pilot approval"
        )
    _validate_pilot_continuity(root, pilot_gate, scenes_by_id)
    return {
        **document,
        "scenes": normalized,
        "pilot_gate": pilot_gate,
        "composite_manifest": str(composite_manifest),
    }


def _init(args: argparse.Namespace) -> int:
    report = write_production(
        args.root,
        args.qa,
        args.srt,
        args.duration,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def _identity(args: argparse.Namespace) -> int:
    report = run_identity_command(args.root, args.model_dir)
    reference_report = report["references"]
    with (args.root / "keyframes.csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    invalid = [
        row["name"]
        for row in rows
        if row["ref_image"]
        and (
            not (args.root / row["ref_image"]).is_file()
            or Path(row["ref_image"]).parts[:1] != ("references",)
        )
    ]
    if invalid:
        raise FileNotFoundError("invalid generated keyframe references: " + ", ".join(invalid))
    print(json.dumps(reference_report, ensure_ascii=False, indent=2))
    return 0


def _approve_zhang(args: argparse.Namespace) -> int:
    report = write_zhang_cong_approval(
        args.head,
        args.root / "identity" / "zhang_cong_head_approval.json",
        operator=args.operator,
        reason=args.reason,
        approved_at=args.approved_at,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def _pilot(args: argparse.Namespace) -> int:
    report = run_pilot_gate(args.root)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "approved" else 2


def _composite_rest(args: argparse.Namespace) -> int:
    root = args.root.resolve(strict=False)
    require_pilot_gate(root)
    remaining = tuple(
        scene.scene_id
        for scene in SCENES
        if scene.scene_id not in PILOT_SCENES
    )

    def prepare_plans() -> None:
        rows = _load_keyframe_rows(root)
        assets = validate_asset_manifest(
            root / "character_assets" / "manifest.json"
        )
        for scene_id in remaining:
            _plan_scene(root, scene_id, rows[scene_id], assets)

    report = _composite_module().render_batch(
        root,
        scene_ids=remaining,
        after_pilot=True,
        prepare_plans=prepare_plans,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the identity-gated 609 v2 plan.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    init_parser = subparsers.add_parser("init")
    init_parser.add_argument("--root", type=Path, default=PRODUCTION_ROOT)
    init_parser.add_argument(
        "--qa",
        type=Path,
        default=Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
    )
    init_parser.add_argument(
        "--srt",
        type=Path,
        default=Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
    )
    init_parser.add_argument("--duration", type=float, default=460.18)
    init_parser.set_defaults(function=_init)

    identity_parser = subparsers.add_parser("identity")
    identity_parser.add_argument("--root", type=Path, default=PRODUCTION_ROOT)
    identity_parser.add_argument("--model-dir", type=Path, default=Path("tmp/identity_models"))
    identity_parser.set_defaults(function=_identity)

    approve_parser = subparsers.add_parser("approve-zhang")
    approve_parser.add_argument("--root", type=Path, default=PRODUCTION_ROOT)
    approve_parser.add_argument("--head", type=Path, default=ZHANG_CONG_GENERATED_HEAD)
    approve_parser.add_argument("--operator", required=True)
    approve_parser.add_argument("--reason", required=True)
    approve_parser.add_argument("--approved-at", default=None)
    approve_parser.set_defaults(function=_approve_zhang)

    pilot_parser = subparsers.add_parser("pilot")
    pilot_parser.add_argument("--root", type=Path, default=PRODUCTION_ROOT)
    pilot_parser.set_defaults(function=_pilot)

    rest_parser = subparsers.add_parser("composite-rest")
    rest_parser.add_argument("--root", type=Path, default=PRODUCTION_ROOT)
    rest_parser.set_defaults(function=_composite_rest)
    args = parser.parse_args()
    return args.function(args)


if __name__ == "__main__":
    raise SystemExit(main())

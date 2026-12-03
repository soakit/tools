from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

from PIL import Image, UnidentifiedImageError

from scripts import identity_qa
from scripts.generate_images import (
    IMAGE_USER_AGENT,
    MAX_NEGATIVE_PROMPT_CHARS,
    MAX_PROMPT_CHARS,
)


ASSET_ROLE_IDS = (
    "yan_song",
    "yan_shifan",
    "lu_bing",
    "xia_yan",
    "zeng_xian",
    "jiajing",
    "chou_luan",
    "zhang_cong",
)
ASSET_STAGE_IDS: Mapping[str, str] = MappingProxyType(
    {
        "yan_song": "elder",
        "yan_shifan": "prime",
        "lu_bing": "prime",
        "xia_yan": "elder",
        "zeng_xian": "prime",
        "jiajing": "prime",
        "chou_luan": "decline",
        "zhang_cong": "elder",
    }
)
ASSET_OUTPUT_SIZE = (1920, 1080)
ASSET_REQUEST_SIZE = "1920*1080"
NORMALIZATION_VERSION = "center-crop-rgb-v1"
MATTE_VERSION = "edge-flood-alpha-v1"
ASSET_MODEL = "xiadeng-image-1"
ASSET_ENDPOINT = "https://ai01.teleapi.top/draw-api/v1/images/generations"
ASSET_NEGATIVE_PROMPT = (
    "第二个人,重复脸,多人参考板,拼图,分栏,文字,印章,水印,logo,边框,"
    "现代服装,场景道具,背景纹理,复杂背景,身体被裁断"
)

_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
_REJECTED_QA_STATUSES = {"failed", "qa_rejected", "rejected"}
_APPROVAL_FIELDS = (
    "schema_version",
    "role_id",
    "cache_key",
    "canonical_head_sha256",
    "raw_sha256",
    "matte_sha256",
    "cutout_sha256",
    "qa_report_sha256",
    "operator",
    "reason",
    "approved_at",
)
_ENTRY_HASH_FIELDS = (
    "canonical_head_sha256",
    "reference_sha256",
    "prompt_sha256",
    "negative_prompt_sha256",
    "user_agent_sha256",
    "cache_key",
    "raw_sha256",
    "matte_sha256",
    "cutout_sha256",
    "qa_report_sha256",
)


class AssetValidationError(RuntimeError):
    pass


@dataclass(frozen=True)
class CharacterAssetSpec:
    role_id: str
    stage_id: str
    canonical_head: Path
    canonical_head_sha256: str
    prompt: str
    negative_prompt: str
    model: str
    endpoint: str
    requested_size: str
    normalization_version: str
    matte_version: str
    user_agent: str
    reference_count: int


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def asset_cache_key(spec: CharacterAssetSpec) -> str:
    identity = {
        "canonical_head_sha256": spec.canonical_head_sha256,
        "prompt_sha256": _sha256_text(spec.prompt),
        "negative_prompt_sha256": _sha256_text(spec.negative_prompt),
        "model": spec.model,
        "endpoint": spec.endpoint,
        "requested_size": spec.requested_size,
        "normalization_version": spec.normalization_version,
        "matte_version": spec.matte_version,
        "user_agent": spec.user_agent,
    }
    encoded = json.dumps(
        identity,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _load_json_object(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise AssetValidationError(
            f"{label} cannot be decoded: {path}: {error}"
        ) from error
    if not isinstance(value, dict):
        raise AssetValidationError(f"{label} must be a JSON object: {path}")
    return value


def _required_string(
    value: Mapping[str, Any],
    field: str,
    *,
    context: str,
) -> str:
    item = value.get(field)
    if not isinstance(item, str) or not item.strip():
        raise AssetValidationError(f"{context} has no {field}")
    return item.strip()


def _required_sha256(
    value: Mapping[str, Any],
    field: str,
    *,
    context: str,
) -> str:
    digest = _required_string(value, field, context=context)
    if _SHA256_PATTERN.fullmatch(digest) is None:
        raise AssetValidationError(f"{context} has invalid {field}")
    return digest


def _valid_timestamp(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.utcoffset() is not None


def _render_prompt(
    identity_dna: str,
    stage_prompt: str,
    costume: str,
    archetype: str,
) -> str:
    identity_clause = f"身份DNA：{identity_dna}。" if identity_dna else ""
    stage_clause = f"年龄阶段：{stage_prompt}。" if stage_prompt else ""
    costume_clause = f"服装：{costume}。" if costume else ""
    archetype_clause = f"气质：{archetype}。" if archetype else ""
    return (
        "单人明代历史动画半身角色资产，正面或轻微四分之三侧身，"
        "完整包含头、颈、肩和胸部上半段。"
        f"{identity_clause}{stage_clause}{costume_clause}{archetype_clause}"
        "中性纯色低细节背景，边缘清晰便于抠图。"
        "严格保持唯一参考图的身份、脸型、胡须、年龄阶段和服装，"
        "不复制参考图构图。禁止第二人、文字、印章、边框、拼图、"
        "分栏、水印、现代服装和场景道具。"
    )


def _shortened_value(value: str, target_length: int) -> str:
    if target_length <= 0:
        return ""
    if target_length == 1:
        return "…"
    prefix = value[: target_length - 1].rstrip(" ,;，；。")
    if not prefix:
        return "…"
    return f"{prefix}…"


def _fit_prompt(
    identity_dna: str,
    stage_prompt: str,
    costume: str,
    archetype: str,
) -> str:
    values = {
        "identity_dna": identity_dna,
        "stage_prompt": stage_prompt,
        "costume": costume,
        "archetype": archetype,
    }
    prompt = _render_prompt(**values)
    if len(prompt) <= MAX_PROMPT_CHARS:
        return prompt

    for field in ("archetype", "costume", "stage_prompt", "identity_dna"):
        overage = len(prompt) - MAX_PROMPT_CHARS
        if overage <= 0:
            break
        current = values[field]
        if not current:
            continue
        target_length = max(0, len(current) - overage)
        shortened = _shortened_value(current, target_length)
        reduction = len(current) - len(shortened)
        if reduction <= 0:
            shortened = current[:-1]
        values[field] = shortened
        prompt = _render_prompt(**values)

    if len(prompt) > MAX_PROMPT_CHARS:
        raise AssetValidationError(
            "character asset prompt cannot be fitted under the image API limit"
        )
    return prompt


def _identity_roles(identity_manifest: Path) -> tuple[Path, dict[str, dict[str, Any]]]:
    value = _load_json_object(identity_manifest, "identity manifest")
    entries = value.get("roles")
    if not isinstance(entries, list):
        raise AssetValidationError(
            f"identity manifest has no role entries: {identity_manifest}"
        )
    if len(entries) != len(ASSET_ROLE_IDS):
        raise AssetValidationError(
            "identity manifest must have exactly 8 role entries: "
            f"found {len(entries)} in {identity_manifest}"
        )
    identity_dir = identity_manifest.resolve(strict=True).parent
    by_role: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise AssetValidationError(
                f"invalid identity manifest entry in {identity_manifest}"
            )
        role_id = _required_string(
            entry,
            "role_id",
            context="identity manifest entry",
        )
        if role_id in by_role:
            raise AssetValidationError(
                f"identity manifest has duplicate role {role_id}"
            )
        if role_id not in ASSET_ROLE_IDS:
            raise AssetValidationError(f"unknown canonical identity {role_id}")
        by_role[role_id] = entry
    if set(by_role) != set(ASSET_ROLE_IDS):
        raise AssetValidationError(
            "identity manifest does not contain all canonical roles"
        )
    return identity_dir, by_role


def _identity_head(entry: Mapping[str, Any], role_id: str, identity_dir: Path) -> Path:
    value = _required_string(
        entry,
        "canonical_head",
        context=f"identity manifest entry for {role_id}",
    )
    relative = Path(value)
    if relative.is_absolute():
        raise AssetValidationError(
            f"identity manifest path is outside identity directory: {value}"
        )
    resolved = (identity_dir / relative).resolve(strict=False)
    try:
        resolved.relative_to(identity_dir)
    except ValueError as error:
        raise AssetValidationError(
            f"identity manifest path is outside identity directory: {value}"
        ) from error
    if not resolved.is_file():
        raise AssetValidationError(
            f"canonical head is missing for {role_id}: {resolved}"
        )
    expected = _required_sha256(
        entry,
        "canonical_head_sha256",
        context=f"identity manifest entry for {role_id}",
    )
    actual = _file_sha256(resolved)
    if actual != expected:
        raise AssetValidationError(
            f"canonical head SHA-256 mismatch for {role_id}: "
            f"expected {expected}, got {actual}"
        )
    return resolved


def build_character_asset_specs(
    identity_manifest: Path,
    character_bible: Path,
) -> tuple[CharacterAssetSpec, ...]:
    if set(ASSET_ROLE_IDS) != set(identity_qa.CANONICAL_HEAD_SPECS):
        raise AssetValidationError(
            "ASSET_ROLE_IDS must exactly match identity_qa.CANONICAL_HEAD_SPECS"
        )
    identity_dir, roles = _identity_roles(identity_manifest)
    bible = _load_json_object(character_bible, "character bible")
    bible_roles = bible.get("roles")
    if not isinstance(bible_roles, dict):
        raise AssetValidationError("character bible has no roles object")

    specs: list[CharacterAssetSpec] = []
    for role_id in ASSET_ROLE_IDS:
        head = _identity_head(roles[role_id], role_id, identity_dir)
        role_data = bible_roles.get(role_id)
        if not isinstance(role_data, dict):
            raise AssetValidationError(f"character bible has no role {role_id}")
        identity_dna = _required_string(
            role_data,
            "identity_dna",
            context=f"character bible role {role_id}",
        )
        costume = _required_string(
            role_data,
            "costume",
            context=f"character bible role {role_id}",
        )
        archetype = _required_string(
            role_data,
            "archetype",
            context=f"character bible role {role_id}",
        )
        stage_id = ASSET_STAGE_IDS[role_id]
        stages = role_data.get("stages")
        stage = stages.get(stage_id) if isinstance(stages, dict) else None
        if not isinstance(stage, dict):
            raise AssetValidationError(
                f"character bible role {role_id} has no stage {stage_id}"
            )
        stage_prompt = _required_string(
            stage,
            "prompt",
            context=f"character bible role {role_id} stage {stage_id}",
        )
        prompt = _fit_prompt(
            identity_dna,
            stage_prompt,
            costume,
            archetype,
        )
        if len(ASSET_NEGATIVE_PROMPT) > MAX_NEGATIVE_PROMPT_CHARS:
            raise AssetValidationError(
                "character asset negative prompt exceeds the image API limit"
            )
        specs.append(
            CharacterAssetSpec(
                role_id=role_id,
                stage_id=stage_id,
                canonical_head=head,
                canonical_head_sha256=_file_sha256(head),
                prompt=prompt,
                negative_prompt=ASSET_NEGATIVE_PROMPT,
                model=ASSET_MODEL,
                endpoint=ASSET_ENDPOINT,
                requested_size=ASSET_REQUEST_SIZE,
                normalization_version=NORMALIZATION_VERSION,
                matte_version=MATTE_VERSION,
                user_agent=IMAGE_USER_AGENT,
                reference_count=1,
            )
        )
    return tuple(specs)


def _resolve_manifest_path(
    manifest_path: Path,
    value: str,
    *,
    label: str,
    allowed_root: Path | None = None,
    boundary_label: str = "manifest directory",
) -> Path:
    relative = Path(value)
    if relative.is_absolute():
        raise AssetValidationError(f"{label} path must be relative: {value}")
    root = (
        manifest_path.resolve(strict=False).parent
        if allowed_root is None
        else allowed_root.resolve(strict=False)
    )
    resolved = (root / relative).resolve(strict=False)
    try:
        resolved.relative_to(root)
    except ValueError as error:
        raise AssetValidationError(
            f"{label} path is outside {boundary_label}: {value}"
        ) from error
    return resolved


def _verify_hashed_file(
    manifest_path: Path,
    asset: Mapping[str, Any],
    *,
    path_field: str,
    hash_field: str,
    label: str,
    allowed_root: Path | None = None,
    boundary_label: str = "manifest directory",
) -> Path:
    value = _required_string(asset, path_field, context=label)
    path = _resolve_manifest_path(
        manifest_path,
        value,
        label=label,
        allowed_root=allowed_root,
        boundary_label=boundary_label,
    )
    if not path.is_file():
        raise AssetValidationError(f"{label} is missing: {path}")
    expected = _required_sha256(asset, hash_field, context=label)
    actual = _file_sha256(path)
    if actual != expected:
        raise AssetValidationError(
            f"{label} SHA-256 mismatch: expected {expected}, got {actual}"
        )
    return path


def _verify_image(
    path: Path,
    *,
    label: str,
    expected_mode: str | None,
) -> None:
    try:
        with Image.open(path) as image:
            image.load()
            size = image.size
            mode = image.mode
    except (OSError, UnidentifiedImageError, ValueError) as error:
        raise AssetValidationError(
            f"{label} cannot be decoded: {path}: {error}"
        ) from error
    if size != ASSET_OUTPUT_SIZE:
        raise AssetValidationError(
            f"{label} dimensions must be 1920x1080: got {size[0]}x{size[1]}"
        )
    if expected_mode is not None and mode != expected_mode:
        raise AssetValidationError(
            f"{label} mode must be {expected_mode}: got {mode}"
        )


def _validate_qa_report(
    path: Path,
    asset: Mapping[str, Any],
    role_id: str,
) -> None:
    report = _load_json_object(path, "QA report")
    status = report.get("status", report.get("qa_status"))
    if status == "rejected":
        raise AssetValidationError(f"QA report status is rejected for {role_id}")
    if status != "approved":
        raise AssetValidationError(
            f"QA report status must be approved for {role_id}: got {status!r}"
        )
    if report.get("role_id") not in {None, role_id}:
        raise AssetValidationError(f"QA report role_id mismatch for {role_id}")
    issues = report.get("issues")
    if issues not in (None, []):
        raise AssetValidationError(f"QA report is approved with issues for {role_id}")
    bindings = {
        "cache_key": asset["cache_key"],
        "canonical_head_sha256": asset["canonical_head_sha256"],
        "raw_sha256": asset["raw_sha256"],
        "matte_sha256": asset["matte_sha256"],
        "cutout_sha256": asset["cutout_sha256"],
    }
    for field, expected in bindings.items():
        actual = report.get(field)
        if actual is None:
            raise AssetValidationError(
                f"QA report has no {field} binding for {role_id}"
            )
        if actual != expected:
            raise AssetValidationError(
                f"QA report {field} mismatch for {role_id}"
            )


def _approval_path(
    manifest_path: Path,
    asset: Mapping[str, Any],
    role_id: str,
) -> Path:
    declared = asset.get("approval")
    if declared is None:
        declared = asset.get("approval_file")
    if declared is None:
        value = f"approvals/{role_id}.json"
    elif isinstance(declared, str) and declared.strip():
        value = declared.strip()
    else:
        raise AssetValidationError(f"approval path is invalid for {role_id}")
    return _resolve_manifest_path(manifest_path, value, label="approval")


def _validate_approval(
    manifest_path: Path,
    asset: Mapping[str, Any],
    role_id: str,
) -> None:
    path = _approval_path(manifest_path, asset, role_id)
    if not path.is_file():
        raise AssetValidationError(f"approval is missing for {role_id}: {path}")
    expected_file_hash = _required_sha256(
        asset,
        "approval_sha256",
        context=f"asset {role_id}",
    )
    actual_file_hash = _file_sha256(path)
    if actual_file_hash != expected_file_hash:
        raise AssetValidationError(
            f"approval file SHA-256 mismatch for {role_id}: "
            f"expected {expected_file_hash}, got {actual_file_hash}"
        )

    approval = _load_json_object(path, f"approval for {role_id}")
    for field in _APPROVAL_FIELDS:
        if field not in approval:
            raise AssetValidationError(f"approval has no {field} for {role_id}")
    if approval["schema_version"] != 1:
        raise AssetValidationError(f"approval schema_version is invalid for {role_id}")
    if approval["role_id"] != role_id:
        raise AssetValidationError(f"approval role_id mismatch for {role_id}")
    for field in (
        "cache_key",
        "canonical_head_sha256",
        "raw_sha256",
        "matte_sha256",
        "cutout_sha256",
        "qa_report_sha256",
    ):
        actual = approval[field]
        expected = asset[field]
        if actual != expected:
            label = field.replace("_sha256", "").replace("_", " ")
            raise AssetValidationError(
                f"approval {label} SHA-256 mismatch for {role_id}"
            )
    for field in ("operator", "reason"):
        if not isinstance(approval[field], str) or not approval[field].strip():
            raise AssetValidationError(f"approval {field} is required for {role_id}")
    if approval["operator"] != asset["approval_operator"]:
        raise AssetValidationError(f"approval operator mismatch for {role_id}")
    if approval["approved_at"] != asset["approved_at"]:
        raise AssetValidationError(f"approval timestamp mismatch for {role_id}")
    if not _valid_timestamp(approval["approved_at"]):
        raise AssetValidationError(
            f"approval approved_at must include a timezone for {role_id}"
        )


def _validate_asset_entry(
    asset: Mapping[str, Any],
    manifest_path: Path,
    *,
    require_approval: bool,
) -> None:
    if not isinstance(asset, Mapping):
        raise AssetValidationError("asset entry must be an object")
    role_id = _required_string(asset, "role_id", context="asset entry")
    if role_id not in ASSET_ROLE_IDS:
        raise AssetValidationError(f"unknown asset role {role_id}")
    expected_stage = ASSET_STAGE_IDS[role_id]
    if asset.get("stage_id") != expected_stage:
        raise AssetValidationError(
            f"asset {role_id} stage_id must be {expected_stage}"
        )
    reference_count = asset.get("reference_count")
    if (
        isinstance(reference_count, bool)
        or not isinstance(reference_count, int)
        or reference_count != 1
    ):
        raise AssetValidationError(
            f"asset {role_id} reference_count must be exactly 1"
        )
    for field in _ENTRY_HASH_FIELDS:
        _required_sha256(asset, field, context=f"asset {role_id}")
    if asset["reference_sha256"] != asset["canonical_head_sha256"]:
        raise AssetValidationError(
            f"asset {role_id} reference SHA-256 differs from canonical head"
        )

    expected_strings = {
        "model": ASSET_MODEL,
        "endpoint": ASSET_ENDPOINT,
        "requested_size": ASSET_REQUEST_SIZE,
        "normalization_version": NORMALIZATION_VERSION,
        "matte_version": MATTE_VERSION,
        "user_agent": IMAGE_USER_AGENT,
    }
    for field, expected in expected_strings.items():
        if asset.get(field) != expected:
            raise AssetValidationError(
                f"asset {role_id} has unexpected {field}"
            )
    prompt = _required_string(asset, "prompt", context=f"asset {role_id}")
    negative_prompt = _required_string(
        asset,
        "negative_prompt",
        context=f"asset {role_id}",
    )
    for field, expected in (
        ("prompt_sha256", prompt),
        (
            "negative_prompt_sha256",
            negative_prompt,
        ),
        ("user_agent_sha256", IMAGE_USER_AGENT),
    ):
        actual = _sha256_text(expected)
        if asset[field] != actual:
            raise AssetValidationError(
                f"asset {role_id} {field} does not match its source"
            )
    if len(asset["prompt"]) > MAX_PROMPT_CHARS:
        raise AssetValidationError(f"asset {role_id} prompt exceeds the API limit")
    if len(asset["negative_prompt"]) > MAX_NEGATIVE_PROMPT_CHARS:
        raise AssetValidationError(
            f"asset {role_id} negative prompt exceeds the API limit"
        )

    canonical_head = _verify_hashed_file(
        manifest_path,
        asset,
        path_field="canonical_head",
        hash_field="canonical_head_sha256",
        label=f"canonical head for {role_id}",
        allowed_root=manifest_path.resolve(strict=False).parent.parent / "identity",
        boundary_label="canonical identity directory",
    )
    if not canonical_head.is_file():
        raise AssetValidationError(f"canonical head is missing for {role_id}")
    spec = CharacterAssetSpec(
        role_id=role_id,
        stage_id=expected_stage,
        canonical_head=canonical_head,
        canonical_head_sha256=asset["canonical_head_sha256"],
        prompt=asset["prompt"],
        negative_prompt=asset["negative_prompt"],
        model=asset["model"],
        endpoint=asset["endpoint"],
        requested_size=asset["requested_size"],
        normalization_version=asset["normalization_version"],
        matte_version=asset["matte_version"],
        user_agent=asset["user_agent"],
        reference_count=1,
    )
    if asset["cache_key"] != asset_cache_key(spec):
        raise AssetValidationError(f"asset {role_id} cache key is stale")

    raw = _verify_hashed_file(
        manifest_path,
        asset,
        path_field="raw",
        hash_field="raw_sha256",
        label="raw",
    )
    matte = _verify_hashed_file(
        manifest_path,
        asset,
        path_field="matte",
        hash_field="matte_sha256",
        label="matte",
    )
    cutout = _verify_hashed_file(
        manifest_path,
        asset,
        path_field="cutout",
        hash_field="cutout_sha256",
        label="cutout",
    )
    _verify_image(raw, label="raw", expected_mode="RGB")
    _verify_image(matte, label="matte", expected_mode="L")
    _verify_image(cutout, label="cutout", expected_mode="RGBA")

    qa_status = asset.get("qa_status")
    if qa_status in _REJECTED_QA_STATUSES:
        raise AssetValidationError(f"asset {role_id} qa_status is rejected")
    if require_approval and qa_status != "approved":
        raise AssetValidationError(
            f"asset {role_id} qa_status must be approved: got {qa_status!r}"
        )
    qa_value = _required_string(
        asset,
        "qa_report",
        context=f"asset {role_id}",
    )
    qa_path = _resolve_manifest_path(manifest_path, qa_value, label="QA report")
    if not qa_path.is_file():
        raise AssetValidationError(f"QA report is missing for {role_id}: {qa_path}")
    qa_digest = _file_sha256(qa_path)
    if qa_digest != asset["qa_report_sha256"]:
        raise AssetValidationError(
            f"QA report SHA-256 mismatch for {role_id}: "
            f"expected {asset['qa_report_sha256']}, got {qa_digest}"
        )
    _validate_qa_report(qa_path, asset, role_id)

    if require_approval:
        if not _valid_timestamp(asset.get("approved_at")):
            raise AssetValidationError(
                f"asset {role_id} approved_at must include a timezone"
            )
        if not isinstance(asset.get("approval_operator"), str) or not str(
            asset["approval_operator"]
        ).strip():
            raise AssetValidationError(
                f"asset {role_id} approval_operator is required"
            )
        _validate_approval(manifest_path, asset, role_id)


def validate_asset_entry(
    asset: Mapping[str, Any],
    manifest_path: Path,
) -> None:
    _validate_asset_entry(asset, manifest_path, require_approval=True)


def _manifest_assets(
    value: Mapping[str, Any],
    path: Path,
    *,
    require_all: bool = True,
) -> dict[str, dict[str, Any]]:
    if value.get("schema_version") != 1:
        raise AssetValidationError(
            f"asset manifest schema_version must be 1: {path}"
        )
    assets = value.get("assets")
    if not isinstance(assets, list):
        raise AssetValidationError(f"asset manifest has no assets list: {path}")
    if require_all and len(assets) != len(ASSET_ROLE_IDS):
        raise AssetValidationError(
            "asset manifest must contain exactly 8 assets: "
            f"found {len(assets)} in {path}"
        )
    by_role: dict[str, dict[str, Any]] = {}
    for item in assets:
        if not isinstance(item, dict):
            raise AssetValidationError(f"asset manifest contains a non-object: {path}")
        role_id = _required_string(item, "role_id", context="asset manifest entry")
        if role_id not in ASSET_ROLE_IDS:
            raise AssetValidationError(f"asset manifest has unknown role {role_id}")
        if role_id in by_role:
            raise AssetValidationError(f"asset manifest has duplicate role {role_id}")
        by_role[role_id] = item
    if require_all and set(by_role) != set(ASSET_ROLE_IDS):
        raise AssetValidationError("asset manifest does not contain all roles")
    return by_role


def validate_asset_manifest(path: Path) -> dict[str, dict[str, Any]]:
    value = _load_json_object(path, "asset manifest")
    by_role = _manifest_assets(value, path)
    for role_id in ASSET_ROLE_IDS:
        validate_asset_entry(by_role[role_id], path)
    return {role_id: by_role[role_id] for role_id in ASSET_ROLE_IDS}


def load_manifest_entries(path: Path) -> dict[str, dict[str, Any]]:
    """Decode a recovery manifest without requiring all eight complete entries."""
    value = _load_json_object(path, "asset manifest")
    by_role = _manifest_assets(value, path, require_all=False)
    return by_role


def _json_text(value: Any) -> str:
    return f"{json.dumps(value, ensure_ascii=False, indent=2)}\n"


def _atomic_write_bytes(path: Path, value: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _atomic_write_text(path: Path, value: str) -> None:
    _atomic_write_bytes(path, value.encode("utf-8"))


def _atomic_write_json(path: Path, value: Any) -> None:
    _atomic_write_text(path, _json_text(value))


def _write_approval_and_manifest(
    approval_path: Path,
    approval_text: str,
    manifest_path: Path,
    manifest: Mapping[str, Any],
) -> None:
    approval_existed = approval_path.is_file()
    approval_before = approval_path.read_bytes() if approval_existed else None
    try:
        _atomic_write_text(approval_path, approval_text)
        _atomic_write_json(manifest_path, manifest)
    except BaseException:
        if approval_existed and approval_before is not None:
            _atomic_write_bytes(approval_path, approval_before)
        else:
            approval_path.unlink(missing_ok=True)
        raise


def approve_character_asset(
    root: Path,
    role_id: str,
    *,
    operator: str,
    reason: str,
    approved_at: str | None = None,
) -> dict[str, Any]:
    operator = str(operator).strip()
    reason = str(reason).strip()
    approved_at = approved_at or datetime.now(timezone.utc).isoformat()
    if not operator:
        raise AssetValidationError("approval operator is required")
    if not reason:
        raise AssetValidationError("approval reason is required")
    if not _valid_timestamp(approved_at):
        raise AssetValidationError(
            "approval approved_at must include a timezone (ISO-8601)"
        )
    if role_id not in ASSET_ROLE_IDS:
        raise AssetValidationError(f"unknown asset role {role_id}")

    manifest_path = root.resolve(strict=False) / "character_assets" / "manifest.json"
    value = _load_json_object(manifest_path, "asset manifest")
    by_role = _manifest_assets(value, manifest_path)
    target = by_role[role_id]
    _validate_asset_entry(target, manifest_path, require_approval=False)

    approval = {
        "schema_version": 1,
        "role_id": role_id,
        "cache_key": target["cache_key"],
        "canonical_head_sha256": target["canonical_head_sha256"],
        "raw_sha256": target["raw_sha256"],
        "matte_sha256": target["matte_sha256"],
        "cutout_sha256": target["cutout_sha256"],
        "qa_report_sha256": target["qa_report_sha256"],
        "operator": operator,
        "reason": reason,
        "approved_at": approved_at,
    }
    approval_text = _json_text(approval)
    approval_sha256 = hashlib.sha256(approval_text.encode("utf-8")).hexdigest()
    updated = copy.deepcopy(value)
    updated_by_role = _manifest_assets(updated, manifest_path)
    updated_target = updated_by_role[role_id]
    updated_target["qa_status"] = "approved"
    updated_target["approved_at"] = approved_at
    updated_target["approval_operator"] = operator
    updated_target["approval"] = f"approvals/{role_id}.json"
    updated_target["approval_sha256"] = approval_sha256
    approval_path = _resolve_manifest_path(
        manifest_path,
        updated_target["approval"],
        label="approval",
    )
    _write_approval_and_manifest(
        approval_path,
        approval_text,
        manifest_path,
        updated,
    )
    return approval

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from PIL import Image, ImageDraw, ImageFont, ImageStat, UnidentifiedImageError

try:
    from scripts import composite_scene_assets
except ImportError:  # Direct CLI execution.
    import composite_scene_assets  # type: ignore[no-redef]


EXPECTED_KEYFRAME_COUNT = 60
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
IdentityEvaluator = Callable[[Path, dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class QaConfig:
    min_width: int = 1920
    min_height: int = 1080
    min_bytes: int = 256 * 1024
    max_bytes: int = 20 * 1024 * 1024
    aspect_ratio: float = 16 / 9
    aspect_tolerance: float = 0.02
    low_contrast_stddev: float = 8.0
    duplicate_hamming_distance: int = 4


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_stem(value: str, fallback: str) -> str:
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", value).strip(" .")
    return stem or fallback


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _difference_hash(image: Image.Image) -> str:
    sample = image.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    pixels = sample.tobytes()
    value = 0
    bit = 0
    for row in range(8):
        offset = row * 9
        for column in range(8):
            if pixels[offset + column] > pixels[offset + column + 1]:
                value |= 1 << bit
            bit += 1
    return f"{value:016x}"


def _hamming_distance(first: str, second: str) -> int:
    return (int(first, 16) ^ int(second, 16)).bit_count()


def _base_record(path: Path, name: str) -> dict[str, Any]:
    return {
        "name": name,
        "path": str(path),
        "status": "pending",
        "issues": [],
        "width": None,
        "height": None,
        "bytes": None,
        "aspect_ratio": None,
        "sha256": None,
        "dhash": None,
        "luma_mean": None,
        "luma_stddev": None,
        "luma_range": None,
    }


def analyze_image(path: Path, name: str, config: QaConfig = QaConfig()) -> dict[str, Any]:
    record = _base_record(path, name)
    if not path.is_file():
        record["status"] = "missing"
        record["issues"].append("missing")
        return record

    size = path.stat().st_size
    record["bytes"] = size
    if size < config.min_bytes:
        record["issues"].append(f"file_too_small:{size}")
    if size > config.max_bytes:
        record["issues"].append(f"file_too_large:{size}")

    try:
        record["sha256"] = _sha256(path)
        with Image.open(path) as image:
            image.load()
            width, height = image.size
            record["width"] = width
            record["height"] = height
            if width < config.min_width or height < config.min_height:
                record["issues"].append(f"too_small:{width}x{height}")

            ratio = width / height
            record["aspect_ratio"] = round(ratio, 6)
            ratio_error = abs(ratio - config.aspect_ratio) / config.aspect_ratio
            if ratio_error > config.aspect_tolerance:
                record["issues"].append(
                    f"unexpected_aspect_ratio:{ratio:.4f} (error={ratio_error:.2%})"
                )

            record["dhash"] = _difference_hash(image)
            sample = image.convert("L")
            sample.thumbnail((512, 512), Image.Resampling.BILINEAR)
            statistics = ImageStat.Stat(sample)
            low, high = sample.getextrema()
            mean = float(statistics.mean[0])
            stddev = float(statistics.stddev[0])
            record["luma_mean"] = round(mean, 3)
            record["luma_stddev"] = round(stddev, 3)
            record["luma_range"] = [int(low), int(high)]

            if high <= 2 and mean <= 2:
                record["issues"].append("all_black")
            if low >= 253 and mean >= 253:
                record["issues"].append("all_white")
            if stddev < config.low_contrast_stddev:
                record["issues"].append("low_contrast")
    except (UnidentifiedImageError, OSError, ValueError) as error:
        record["status"] = "invalid"
        record["issues"].append(f"decode_error:{error}")
        return record

    record["status"] = "ok" if not record["issues"] else "problem"
    return record


def annotate_near_duplicates(
    records: list[dict[str, Any]], threshold: int
) -> list[dict[str, Any]]:
    pairs: list[dict[str, Any]] = []
    for left_index, left in enumerate(records):
        if not left.get("dhash"):
            continue
        for right in records[left_index + 1 :]:
            if not right.get("dhash"):
                continue
            distance = _hamming_distance(left["dhash"], right["dhash"])
            if distance > threshold:
                continue
            pairs.append(
                {
                    "first": left["name"],
                    "second": right["name"],
                    "distance": distance,
                }
            )
            left["issues"].append(f"near_duplicate:{right['name']} (distance={distance})")
            right["issues"].append(f"near_duplicate:{left['name']} (distance={distance})")
            if left["status"] == "ok":
                left["status"] = "problem"
            if right["status"] == "ok":
                right["status"] = "problem"
    return pairs


def load_manifest_rows(manifest: Path) -> list[dict[str, str]]:
    with manifest.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if "name" not in (reader.fieldnames or []):
            raise ValueError(f"manifest {manifest} has no name column")
        rows = [
            {
                str(key): (value or "").strip()
                for key, value in row.items()
                if key is not None
            }
            for row in reader
        ]
    if not rows:
        raise ValueError(f"manifest {manifest} has no rows")
    names = [row["name"] for row in rows]
    if any(not name for name in names):
        raise ValueError(f"manifest {manifest} contains an empty name")
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise ValueError(f"manifest {manifest} contains duplicate names: {duplicates}")
    return rows


def load_manifest_names(manifest: Path) -> list[str]:
    return [row["name"] for row in load_manifest_rows(manifest)]


def load_scene_casts(path: Path) -> dict[str, dict[str, Any]]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as error:
        raise ValueError(f"scene casts {path} is not valid JSON: {error}") from error
    if not isinstance(value, dict) or not isinstance(value.get("scenes"), list):
        raise ValueError(f"scene casts {path} must contain a scenes list")
    scenes: dict[str, dict[str, Any]] = {}
    for index, raw in enumerate(value["scenes"], 1):
        if not isinstance(raw, dict):
            raise ValueError(f"scene cast entry {index} must be an object")
        scene_id = str(raw.get("scene_id") or "").strip()
        if not scene_id:
            raise ValueError(f"scene cast entry {index} has no scene_id")
        if scene_id in scenes:
            raise ValueError(f"scene casts contain duplicate scene_id {scene_id}")
        visibility = raw.get("identity_visibility")
        if visibility not in {"required", "partial", "hidden"}:
            raise ValueError(
                f"scene {scene_id} has invalid identity_visibility {visibility!r}"
            )
        extra_people = raw.get("allowed_extra_people")
        if extra_people not in {"none", "few", "crowd", "many"}:
            raise ValueError(
                f"scene {scene_id} has invalid allowed_extra_people {extra_people!r}"
            )
        members = raw.get("members")
        if not isinstance(members, list):
            raise ValueError(f"scene {scene_id} members must be a list")
        if any(not isinstance(member, dict) for member in members):
            raise ValueError(f"scene {scene_id} contains a non-object member")
        scenes[scene_id] = {**raw, "scene_id": scene_id}
    return scenes


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".part", dir=path.parent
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


def _append_json_line(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(value, ensure_ascii=False) + "\n")


def _valid_iso_timestamp(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _manual_approval_entries(
    ledger: Path,
    *,
    strict: bool = False,
) -> list[dict[str, Any]]:
    if not ledger.exists():
        return []
    try:
        value = json.loads(ledger.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        if strict:
            raise ValueError(f"manual approval ledger {ledger} is malformed") from error
        return []
    if isinstance(value, dict):
        entries = value.get("approvals")
    else:
        entries = value
    if not isinstance(entries, list) or any(
        not isinstance(entry, dict) for entry in entries
    ):
        if strict:
            raise ValueError(f"manual approval ledger {ledger} is malformed")
        return []
    return entries


def apply_manual_approval(
    ledger: Path,
    *,
    scene_id: str,
    image_sha256: str,
    operator: str,
    reason: str,
    approved_at: str | None = None,
) -> dict[str, Any]:
    scene_id = str(scene_id).strip()
    image_sha256 = str(image_sha256).strip().lower()
    operator = str(operator).strip()
    reason = str(reason).strip()
    approved_at = approved_at or _utc_now()
    if not scene_id:
        raise ValueError("manual approval scene_id is required")
    if not SHA256_PATTERN.fullmatch(image_sha256):
        raise ValueError("manual approval image_sha256 must be 64 lowercase hex")
    if not operator:
        raise ValueError("manual approval operator is required")
    if not reason:
        raise ValueError("manual approval reason is required")
    if not _valid_iso_timestamp(approved_at):
        raise ValueError("manual approval approved_at must be ISO-8601")

    entries = _manual_approval_entries(ledger, strict=True)
    entry = {
        "scene_id": scene_id,
        "image_sha256": image_sha256,
        "operator": operator,
        "reason": reason,
        "approved_at": approved_at,
    }
    entries.append(entry)
    _atomic_json(
        ledger,
        {
            "schema_version": 1,
            "approvals": entries,
        },
    )
    return entry


def manual_approval_is_valid(
    ledger: Path,
    scene_id: str,
    image_sha256: str,
) -> bool:
    scene_id = str(scene_id).strip()
    image_sha256 = str(image_sha256).strip().lower()
    if not scene_id or not SHA256_PATTERN.fullmatch(image_sha256):
        return False
    for entry in reversed(_manual_approval_entries(ledger)):
        if str(entry.get("scene_id") or "").strip() != scene_id:
            continue
        return (
            str(entry.get("image_sha256") or "").strip().lower()
            == image_sha256
            and bool(str(entry.get("operator") or "").strip())
            and bool(str(entry.get("reason") or "").strip())
            and _valid_iso_timestamp(entry.get("approved_at"))
        )
    return False


def combine_image_status(
    *,
    structural_ok: bool,
    identity: dict[str, Any],
    visibility: str,
) -> dict[str, Any]:
    raw_issues = identity.get("issues", [])
    issues = (
        [str(issue) for issue in raw_issues]
        if isinstance(raw_issues, list)
        else ["invalid_identity_issues"]
    )
    if not structural_ok:
        return {"status": "rejected", "issues": ["structural_qa_failed", *issues]}
    status = str(identity.get("status") or "")
    if status == "rejected":
        return {"status": "rejected", "issues": issues}
    if visibility in {"partial", "hidden"} or status == "review_required":
        return {"status": "review_required", "issues": issues}
    if status in {"accepted", "approved"}:
        return {
            "status": "review_required" if issues else "approved",
            "issues": issues,
        }
    return {
        "status": "review_required",
        "issues": [*issues, f"identity_status:{status or 'missing'}"],
    }


def _scene_cast_from_dict(scene: dict[str, Any]) -> Any:
    try:
        from scripts.build_609_quality_v2 import CastMember, SceneCast
    except ImportError:  # Direct CLI execution.
        from build_609_quality_v2 import CastMember, SceneCast

    members = []
    for member in scene.get("members", []):
        if not isinstance(member, dict):
            raise ValueError("scene cast member must be an object")
        members.append(
            CastMember(
                role_id=str(member.get("role_id") or ""),
                stage_id=str(member.get("stage_id") or ""),
                screen_order=int(member.get("screen_order") or 0),
                prominence=str(member.get("prominence") or ""),
            )
        )
    return SceneCast(
        members=tuple(members),
        identity_visibility=str(scene["identity_visibility"]),
        allowed_extra_people=str(scene["allowed_extra_people"]),
    )


def _load_canonical_face_crops(identity_manifest: Path) -> dict[str, str]:
    try:
        value = json.loads(identity_manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    roles = value.get("roles") if isinstance(value, dict) else None
    if not isinstance(roles, list):
        return {}
    base = identity_manifest.resolve(strict=False).parent
    base_resolved = base.resolve(strict=False)
    crops: dict[str, str] = {}
    for entry in roles:
        if not isinstance(entry, dict):
            continue
        role_id = str(entry.get("role_id") or "").strip()
        raw_relative = str(entry.get("face_crop") or "").strip()
        if not role_id or not raw_relative:
            continue
        relative = Path(raw_relative)
        path = relative if relative.is_absolute() else base / relative
        try:
            path.resolve(strict=False).relative_to(base_resolved)
        except ValueError:
            continue
        if path.is_file():
            crops[role_id] = str(path)
    return crops


def _identity_error_issue(error: BaseException) -> str:
    message = " ".join(str(error).split())
    message = re.sub(
        r'(?i)(ref_b64\s*[=:]\s*")[^"]*',
        r"\1[REDACTED]",
        message,
    )
    message = re.sub(
        r"(?i)([a-z][a-z0-9+.-]*:[^\s\"']*;base64,)[A-Za-z0-9+/=]+",
        r"\1[REDACTED]",
        message,
    )
    message = re.sub(
        r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{256,}={0,2}(?![A-Za-z0-9+/=])",
        "[REDACTED]",
        message,
    )
    if len(message) > 500:
        message = message[:497] + "..."
    return f"identity_qa_error:{message or type(error).__name__}"


def _approved_identity_hash(records: list[dict[str, Any]]) -> str | None:
    hashes: set[str] = set()
    for record in records:
        identity = record.get("identity")
        value = identity.get("identity_manifest_sha256") if isinstance(identity, dict) else None
        if not isinstance(value, str) or not SHA256_PATTERN.fullmatch(value.lower()):
            return None
        hashes.add(value.lower())
    return next(iter(hashes)) if len(hashes) == 1 else None


def _approved_asset_hashes(
    assets: Any,
) -> dict[str, dict[str, str]] | None:
    if not isinstance(assets, Mapping):
        return None
    normalized: dict[str, dict[str, str]] = {}
    fields = (
        "cache_key",
        "asset_sha256",
        "cutout_sha256",
        "matte_sha256",
        "raw_sha256",
    )
    for raw_role_id, raw_asset in assets.items():
        role_id = str(raw_role_id).strip()
        if not role_id or not isinstance(raw_asset, Mapping):
            return None
        values: dict[str, str] = {}
        for field in fields:
            value = raw_asset.get(field)
            if not isinstance(value, str) or not SHA256_PATTERN.fullmatch(
                value.lower()
            ):
                return None
            values[field] = value.lower()
        normalized[role_id] = values
    return normalized


def _write_approved_keyframes(
    path: Path,
    records: list[dict[str, Any]],
    *,
    finalized_records: Mapping[str, Mapping[str, Any]] | None,
    composite_manifest_sha256: str | None,
) -> Path | None:
    path.unlink(missing_ok=True)
    if (
        finalized_records is None
        or composite_manifest_sha256 is None
        or not SHA256_PATTERN.fullmatch(composite_manifest_sha256.lower())
        or len(records) != EXPECTED_KEYFRAME_COUNT
        or len(finalized_records) != EXPECTED_KEYFRAME_COUNT
    ):
        return None
    if any(record.get("status") != "approved" for record in records):
        return None
    identity_manifest_sha256 = _approved_identity_hash(records)
    if identity_manifest_sha256 is None:
        return None
    scene_hashes = {
        str(record.get("sha256") or "").lower()
        for record in records
    }
    if (
        len(scene_hashes) != EXPECTED_KEYFRAME_COUNT
        or not all(SHA256_PATTERN.fullmatch(value) for value in scene_hashes)
    ):
        return None
    base_hashes: set[str] = set()
    plan_hashes: set[str] = set()
    report_hashes: set[str] = set()
    scenes = []
    for record in records:
        scene_id = str(record.get("scene_id") or "").strip()
        finalized = finalized_records.get(scene_id)
        if finalized is None or finalized.get("status") != "approved":
            return None
        sha256 = finalized.get("output_sha256")
        if not isinstance(sha256, str) or not SHA256_PATTERN.fullmatch(sha256.lower()):
            return None
        if sha256.lower() != str(record.get("sha256") or "").lower():
            return None
        asset_hashes = _approved_asset_hashes(finalized.get("assets"))
        if asset_hashes is None:
            return None
        evidence_fields = {
            "base_image": str(finalized.get("base_image") or ""),
            "base_sha256": str(finalized.get("base_sha256") or "").lower(),
            "plan": str(finalized.get("plan") or ""),
            "plan_sha256": str(finalized.get("plan_sha256") or "").lower(),
            "composite_report": str(finalized.get("composite_report") or ""),
            "composite_report_sha256": str(
                finalized.get("composite_report_sha256") or ""
            ).lower(),
            "identity_qa_report": str(
                finalized.get("identity_qa_report") or ""
            ),
            "identity_qa_report_sha256": str(
                finalized.get("identity_qa_report_sha256") or ""
            ).lower(),
            "keyframe_sha256": str(
                finalized.get("keyframe_sha256") or ""
            ).lower(),
        }
        if (
            any(
                not evidence_fields[field]
                for field in (
                    "base_image",
                    "plan",
                    "composite_report",
                    "identity_qa_report",
                )
            )
            or any(
                not SHA256_PATTERN.fullmatch(evidence_fields[field])
                for field in (
                    "base_sha256",
                    "plan_sha256",
                    "composite_report_sha256",
                    "identity_qa_report_sha256",
                    "keyframe_sha256",
                )
            )
            or evidence_fields["keyframe_sha256"] != sha256.lower()
        ):
            return None
        if (
            evidence_fields["base_sha256"] in base_hashes
            or evidence_fields["plan_sha256"] in plan_hashes
            or evidence_fields["composite_report_sha256"] in report_hashes
        ):
            return None
        base_hashes.add(evidence_fields["base_sha256"])
        plan_hashes.add(evidence_fields["plan_sha256"])
        report_hashes.add(evidence_fields["composite_report_sha256"])
        scenes.append(
            {
                "scene_id": scene_id,
                "name": str(record.get("name") or ""),
                "path": str(record.get("path") or ""),
                "sha256": sha256.lower(),
                "status": "approved",
                "approval_source": (
                    "manual" if record.get("approval_source") == "manual" else "automatic"
                ),
                **evidence_fields,
                "asset_hashes": asset_hashes,
                "composite_algorithm_version": str(
                    finalized.get("composite_algorithm_version") or ""
                ),
                "base_dimensions": finalized.get("base_dimensions"),
                "target_dimensions": finalized.get("target_dimensions"),
                "transform_count": finalized.get("transform_count"),
                "face_transform_count": finalized.get(
                    "face_transform_count"
                ),
                "target_face_alpha_coverage": finalized.get(
                    "target_face_alpha_coverage"
                ),
                "issues": [],
            }
        )
    _atomic_json(
        path,
        {
            "schema_version": 2,
            "identity_manifest_sha256": identity_manifest_sha256,
            "composite_manifest_sha256": composite_manifest_sha256.lower(),
            "approved_at": _utc_now(),
            "scenes": scenes,
        },
    )
    return path


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "msyh.ttc",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            try:
                return ImageFont.truetype(str(candidate), size=size)
            except OSError:
                pass
    return ImageFont.load_default()


def write_contact_sheet(
    output: Path,
    records: Iterable[dict[str, Any]],
    *,
    columns: int = 6,
    tile_width: int = 320,
    tile_height: int = 180,
    caption_height: int = 32,
) -> Path:
    items = list(records)
    if not items:
        sheet = Image.new("RGB", (tile_width, tile_height + caption_height), (24, 27, 31))
        draw = ImageDraw.Draw(sheet)
        draw.text(
            (12, 12),
            "NO REVIEW ITEMS",
            fill=(235, 238, 242),
            font=_font(16),
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_name(f".{output.name}.{os.getpid()}.part")
        try:
            sheet.save(temporary, format="JPEG", quality=88, optimize=True)
            os.replace(temporary, output)
        finally:
            sheet.close()
            temporary.unlink(missing_ok=True)
        return output

    column_count = max(1, min(columns, len(items)))
    row_count = max(1, math.ceil(len(items) / column_count))
    tile_height_total = tile_height + caption_height
    sheet = Image.new(
        "RGB", (column_count * tile_width, row_count * tile_height_total), (24, 27, 31)
    )
    draw = ImageDraw.Draw(sheet)
    label_font = _font(16)
    status_font = _font(13)

    for index, record in enumerate(items):
        column = index % column_count
        row = index // column_count
        x = column * tile_width
        y = row * tile_height_total
        image_box = (x + 4, y + 4, x + tile_width - 4, y + tile_height - 4)
        draw.rectangle(image_box, fill=(12, 14, 17))

        status = record.get("status")
        border = {
            "ok": (57, 170, 113),
            "approved": (57, 170, 113),
            "problem": (230, 155, 45),
            "review_required": (230, 155, 45),
            "rejected": (210, 62, 54),
            "missing": (210, 62, 54),
            "invalid": (210, 62, 54),
        }.get(status, (120, 120, 120))

        loaded = False
        path = Path(str(record.get("path") or ""))
        if status not in {"missing"} and path.is_file():
            try:
                with Image.open(path) as source:
                    source.load()
                    preview = source.convert("RGB")
                    preview.thumbnail(
                        (tile_width - 8, tile_height - 8),
                        Image.Resampling.LANCZOS,
                    )
                    offset_x = x + (tile_width - preview.width) // 2
                    offset_y = y + (tile_height - preview.height) // 2
                    sheet.paste(preview, (offset_x, offset_y))
                    loaded = True
            except (UnidentifiedImageError, OSError, ValueError):
                loaded = False

        if not loaded:
            message = "MISSING" if status == "missing" else "INVALID"
            bounding = draw.textbbox((0, 0), message, font=status_font)
            text_width = bounding[2] - bounding[0]
            text_height = bounding[3] - bounding[1]
            draw.text(
                (
                    x + (tile_width - text_width) // 2,
                    y + (tile_height - text_height) // 2,
                ),
                message,
                fill=(235, 235, 235),
                font=status_font,
            )

        draw.rectangle(image_box, outline=border, width=3)
        label = f"{index + 1:03d}  {record.get('name', '')}"
        draw.rectangle(
            (x, y + tile_height, x + tile_width, y + tile_height_total),
            fill=(24, 27, 31),
        )
        draw.text((x + 7, y + tile_height + 7), label, fill=(235, 238, 242), font=label_font)

    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.{os.getpid()}.part")
    try:
        sheet.save(temporary, format="JPEG", quality=88, optimize=True)
        os.replace(temporary, output)
    finally:
        sheet.close()
        if temporary.exists():
            temporary.unlink()
    return output


def write_identity_by_role(
    path: Path,
    records: list[dict[str, Any]],
) -> Path:
    grouped: dict[str, list[dict[str, Any]]] = {}
    canonical_seen: set[str] = set()
    for record in records:
        identity = record.get("identity")
        canonical_crops = (
            identity.get("canonical_face_crops")
            if isinstance(identity, dict)
            else None
        )
        if isinstance(canonical_crops, dict):
            for role_id, crop_path in canonical_crops.items():
                role_id = str(role_id)
                if role_id in canonical_seen or not isinstance(crop_path, str):
                    continue
                if Path(crop_path).is_file():
                    canonical_seen.add(role_id)
                    grouped.setdefault(role_id, []).append(
                        {
                            "name": f"{role_id} | canonical",
                            "path": crop_path,
                            "status": "approved",
                            "issues": [],
                        }
                    )
        role_ids: list[str] = []
        if isinstance(identity, dict):
            matches = identity.get("matches")
            if isinstance(matches, list):
                for match in matches:
                    if isinstance(match, dict) and match.get("role_id"):
                        role_id = str(match["role_id"])
                        if role_id not in role_ids:
                            role_ids.append(role_id)
        if not role_ids:
            role_ids = ["unmatched"]
        for role_id in role_ids:
            display = dict(record)
            display["name"] = f"{role_id} | {record.get('name', '')}"
            match_path = None
            if isinstance(identity, dict) and isinstance(identity.get("matches"), list):
                match = next(
                    (
                        item
                        for item in identity["matches"]
                        if isinstance(item, dict)
                        and str(item.get("role_id") or "") == role_id
                    ),
                    None,
                )
                if match:
                    match_path = match.get("aligned_path") or match.get("crop_path")
            if isinstance(match_path, str) and Path(match_path).is_file():
                display["path"] = match_path
            grouped.setdefault(role_id, []).append(display)

    ordered_records = [
        record
        for role_id in sorted(grouped)
        for record in grouped[role_id]
    ]
    return write_contact_sheet(path, ordered_records, columns=4)


def write_review_required_sheet(
    path: Path,
    records: list[dict[str, Any]],
) -> Path:
    return write_contact_sheet(
        path,
        [
            record
            for record in records
            if record.get("status") == "review_required"
        ],
        columns=4,
    )


def _sidecar_path(output_dir: Path, name: str, index: int) -> Path:
    return output_dir / "per_image" / f"{_safe_stem(name, f'image_{index:03d}')}.json"


def run_qa(
    manifest: Path,
    image_dir: Path,
    output_dir: Path,
    *,
    config: QaConfig = QaConfig(),
    allow_incomplete: bool = False,
    write_contact_sheet_image: bool = True,
    scene_casts: Path | None = None,
    identity_evaluator: IdentityEvaluator | None = None,
    approved_path: Path | None = None,
    manual_approvals: Path | None = None,
    composite_manifest: Path | None = None,
    require_composite_evidence: bool = False,
) -> dict[str, Any]:
    rows = load_manifest_rows(manifest)
    names = [row["name"] for row in rows]
    scenes = load_scene_casts(scene_casts) if scene_casts is not None else None
    if scenes is not None and identity_evaluator is None:
        raise ValueError("identity_evaluator is required when scene_casts is provided")
    if scenes is None and (approved_path is not None or manual_approvals is not None):
        raise ValueError("approved_path and manual_approvals require scene_casts")
    if scenes is not None and "scene_id" not in rows[0]:
        raise ValueError("keyframe manifest must contain scene_id for identity QA")
    if composite_manifest is not None and scenes is None:
        raise ValueError("composite_manifest requires scene_casts")
    if require_composite_evidence and composite_manifest is None:
        raise ValueError("require_composite_evidence requires composite_manifest")

    composite_manifest_sha256: str | None = None
    composite_entries: dict[str, dict[str, Any]] | None = None
    if composite_manifest is not None:
        composite_manifest_sha256 = _sha256(composite_manifest)
        try:
            composite_entries = composite_scene_assets.validate_composite_manifest(
                composite_manifest
            )
        except (
            OSError,
            ValueError,
            composite_scene_assets.CompositeError,
        ) as error:
            raise ValueError(f"invalid composite manifest: {error}") from error

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "per_image").mkdir(parents=True, exist_ok=True)
    if scenes is not None:
        approved_path = approved_path or output_dir / "approved_keyframes.json"
        manual_approvals = manual_approvals or output_dir / "manual_approvals.json"
        approved_path.unlink(missing_ok=True)
        if not manual_approvals.exists():
            _atomic_json(
                manual_approvals,
                {
                    "schema_version": 1,
                    "approvals": [],
                },
            )

    records = [analyze_image(image_dir / f"{name}.png", name, config) for name in names]
    duplicate_pairs = annotate_near_duplicates(
        records, config.duplicate_hamming_distance
    )

    if scenes is not None:
        for row, record in zip(rows, records, strict=True):
            image_path = Path(str(record["path"]))
            scene_id = row.get("scene_id", "")
            scene = scenes.get(scene_id)
            structural_status = str(record["status"])
            structural_issues = list(record.get("issues", []))
            composite_issue: str | None = None
            composite_evidence = (
                composite_entries.get(scene_id)
                if composite_entries is not None
                else None
            )
            if composite_entries is not None:
                if composite_evidence is None:
                    composite_issue = "missing_composite_evidence"
                else:
                    image_sha256 = record.get("sha256")
                    if image_sha256 != composite_evidence.get("output_sha256"):
                        composite_issue = "composite_output_sha256_mismatch"
                        if require_composite_evidence:
                            raise ValueError(
                                "composite output SHA-256 mismatch for scene "
                                f"{scene_id}"
                            )
                    record["composite_evidence"] = composite_evidence
                    record["composite_manifest_sha256"] = (
                        composite_manifest_sha256
                    )
                if composite_issue is not None:
                    structural_issues.append(composite_issue)
            structural_ok = (
                structural_status == "ok" and composite_issue is None
            )
            record["scene_id"] = scene_id
            record["structural_status"] = structural_status

            if not structural_ok:
                identity: dict[str, Any] = {
                    "status": "rejected",
                    "issues": [],
                    "matches": [],
                }
            elif scene is None:
                identity = {
                    "status": "rejected",
                    "issues": [f"missing_scene_cast:{scene_id}"],
                    "matches": [],
                }
            else:
                try:
                    evaluated = identity_evaluator(image_path, scene)
                    if not isinstance(evaluated, dict):
                        raise ValueError("identity evaluator returned a non-object result")
                    identity = evaluated
                except Exception as error:
                    identity = {
                        "status": "rejected",
                        "issues": [_identity_error_issue(error)],
                        "matches": [],
                    }

            visibility = (
                str(scene["identity_visibility"])
                if scene is not None
                else "required"
            )
            combined = combine_image_status(
                structural_ok=structural_ok,
                identity=identity,
                visibility=visibility,
            )
            if not structural_ok:
                combined["issues"] = list(
                    dict.fromkeys(
                        [
                            "structural_qa_failed",
                            *structural_issues,
                            *combined.get("issues", []),
                        ]
                    )
                )
            record["identity"] = identity
            record["issues"] = list(dict.fromkeys(combined.get("issues", [])))
            record["status"] = combined["status"]
            record["approval_source"] = None

            image_sha256 = record.get("sha256")
            if (
                record["status"] == "review_required"
                and isinstance(image_sha256, str)
                and manual_approval_is_valid(
                    manual_approvals,
                    scene_id,
                    image_sha256,
                )
            ):
                record["status"] = "approved"
                record["approval_source"] = "manual"
            elif record["status"] == "approved":
                record["approval_source"] = "automatic"

    for index, record in enumerate(records, 1):
        _atomic_json(_sidecar_path(output_dir, record["name"], index), record)

    finalized_records: dict[str, Mapping[str, Any]] | None = None
    if composite_entries is not None and composite_manifest is not None:
        try:
            finalized = composite_scene_assets.finalize_composite_manifest(
                composite_manifest,
                records,
                output_dir,
            )
        except (
            OSError,
            ValueError,
            composite_scene_assets.CompositeError,
        ) as error:
            raise ValueError(f"cannot finalize composite manifest: {error}") from error
        finalized_records = {
            str(scene["scene_id"]): scene
            for scene in finalized.get("scenes", [])
            if isinstance(scene, dict)
        }
        composite_manifest_sha256 = _sha256(composite_manifest)

    if scenes is None:
        valid = sum(record["status"] == "ok" for record in records)
        missing = sum(record["status"] == "missing" for record in records)
        invalid = len(records) - valid
        problems = sum(record["status"] == "problem" for record in records)
        approved = None
        review_required = None
        rejected = None
    else:
        approved = sum(record["status"] == "approved" for record in records)
        review_required = sum(
            record["status"] == "review_required" for record in records
        )
        rejected = sum(record["status"] == "rejected" for record in records)
        missing = sum(record.get("structural_status") == "missing" for record in records)
        valid = approved
        invalid = len(records) - valid
        problems = rejected
    present = len(records) - missing
    generation_complete = missing == 0
    strict_ready = valid == len(records) and not duplicate_pairs
    complete = generation_complete if not allow_incomplete else True

    if write_contact_sheet_image:
        write_contact_sheet(output_dir / "contact_sheet.jpg", records)
        if scenes is not None:
            write_identity_by_role(output_dir / "identity_by_role.jpg", records)
            write_review_required_sheet(
                output_dir / "review_required.jpg",
                records,
            )

    written_approved = (
        _write_approved_keyframes(
            approved_path,
            records,
            finalized_records=finalized_records,
            composite_manifest_sha256=composite_manifest_sha256,
        )
        if approved_path is not None
        else None
    )
    if scenes is not None and written_approved is None:
        strict_ready = False

    summary = {
        "total": len(records),
        "processed": len(records),
        "present": present,
        "valid": valid,
        "invalid": invalid,
        "missing": missing,
        "remaining": 0 if allow_incomplete else missing,
        "problems": problems,
        "duplicates": len(duplicate_pairs),
    }
    if scenes is not None:
        summary.update(
            {
                "approved": approved,
                "review_required": review_required,
                "rejected": rejected,
            }
        )
    report = {
        "timestamp": _utc_now(),
        "manifest": str(manifest),
        "image_dir": str(image_dir),
        "output_dir": str(output_dir),
        "config": asdict(config),
        "complete": complete,
        "generation_complete": generation_complete,
        "strict_ready": strict_ready,
        "identity_gate": scenes is not None,
        "approval_manifest_ready": written_approved is not None,
        "summary": summary,
        "duplicates": duplicate_pairs,
        "images": records,
    }
    if scenes is not None:
        report["approved_path"] = str(approved_path)
        report["manual_approvals"] = str(manual_approvals)
    if composite_manifest is not None:
        report["composite_manifest"] = str(composite_manifest)
        report["composite_manifest_sha256"] = composite_manifest_sha256
        report["composite_evidence_required"] = require_composite_evidence
    _atomic_json(output_dir / "_qa_report.json", report)

    progress = {
        "timestamp": report["timestamp"],
        "counts": summary,
        "generation_complete": generation_complete,
        "strict_ready": strict_ready,
        "approval_manifest_ready": report["approval_manifest_ready"],
        "problem_names": [
            record["name"]
            for record in records
            if (
                record["status"] in {"review_required", "rejected"}
                if scenes is not None
                else record["status"] not in {"ok", "missing"}
            )
        ],
        "missing_names": [
            record["name"] for record in records if record["status"] == "missing"
        ],
        "duplicate_pairs": duplicate_pairs,
    }
    _atomic_json(output_dir / "_qa_progress.json", progress)
    _append_json_line(
        output_dir / "_qa_history.jsonl",
        {
            "timestamp": report["timestamp"],
            "counts": summary,
            "generation_complete": generation_complete,
            "strict_ready": strict_ready,
            "approval_manifest_ready": report["approval_manifest_ready"],
            "duplicates": len(duplicate_pairs),
        },
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Run local QA over generated keyframes.")
    parser.add_argument("command", nargs="?")
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("productions/609_quality_v1/keyframes.csv"),
    )
    parser.add_argument(
        "--image-dir",
        type=Path,
        default=Path("productions/609_quality_v1/keyframes"),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("productions/609_quality_v1/keyframes/qa"),
    )
    parser.add_argument("--allow-incomplete", action="store_true")
    parser.add_argument("--no-contact-sheet", action="store_true")
    parser.add_argument("--min-width", type=int, default=QaConfig.min_width)
    parser.add_argument("--min-height", type=int, default=QaConfig.min_height)
    parser.add_argument("--min-bytes", type=int, default=QaConfig.min_bytes)
    parser.add_argument("--max-bytes", type=int, default=QaConfig.max_bytes)
    parser.add_argument("--aspect-tolerance", type=float, default=QaConfig.aspect_tolerance)
    parser.add_argument(
        "--low-contrast-stddev", type=float, default=QaConfig.low_contrast_stddev
    )
    parser.add_argument(
        "--duplicate-distance",
        type=int,
        default=QaConfig.duplicate_hamming_distance,
    )
    parser.add_argument("--scene-casts", type=Path)
    parser.add_argument("--identity-manifest", type=Path)
    parser.add_argument(
        "--models-dir",
        type=Path,
        default=Path("tmp/identity_models"),
    )
    parser.add_argument("--approved-path", type=Path)
    parser.add_argument("--manual-approvals", type=Path)
    parser.add_argument("--composite-manifest", type=Path)
    parser.add_argument("--require-composite-evidence", action="store_true")
    parser.add_argument("--scene-id", dest="review_scene_id")
    parser.add_argument("--image", type=Path)
    parser.add_argument("--operator")
    parser.add_argument("--reason")
    parser.add_argument("--approved-at")
    parser.add_argument("--ledger", type=Path)
    args = parser.parse_args()

    if args.command == "review":
        ledger = args.ledger or args.manual_approvals
        missing = [
            option
            for option, value in (
                ("--scene-id", args.review_scene_id),
                ("--image", args.image),
                ("--operator", args.operator),
                ("--reason", args.reason),
                ("--ledger", ledger),
            )
            if value is None or value == ""
        ]
        if missing:
            print(
                f"error: review requires {', '.join(missing)}",
                file=sys.stderr,
            )
            return 1
        try:
            image_sha256 = _sha256(args.image)
            entry = apply_manual_approval(
                ledger,
                scene_id=args.review_scene_id,
                image_sha256=image_sha256,
                operator=args.operator,
                reason=args.reason,
                approved_at=args.approved_at,
            )
        except (OSError, ValueError) as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        print(json.dumps(entry, ensure_ascii=False))
        return 0
    if args.command is not None:
        print(f"error: unknown command: {args.command}", file=sys.stderr)
        return 1

    identity_evaluator: IdentityEvaluator | None = None
    if args.scene_casts is not None:
        if args.identity_manifest is None:
            print(
                "error: --identity-manifest is required with --scene-casts",
                file=sys.stderr,
            )
            return 1
        try:
            from scripts import identity_qa
        except ImportError:
            import identity_qa

        threshold_report = (
            args.identity_manifest.parent / "identity_baseline_report.json"
        )
        try:
            identity_thresholds = identity_qa.thresholds_from_report(
                threshold_report
            )
        except (OSError, ValueError, RuntimeError) as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        identity_manifest_sha256 = _sha256(args.identity_manifest)
        canonical_face_crops = _load_canonical_face_crops(args.identity_manifest)
        model_dir = args.models_dir

        def evaluate_identity(
            image: Path,
            scene: dict[str, Any],
        ) -> dict[str, Any]:
            result = identity_qa.evaluate_scene_image(
                image,
                _scene_cast_from_dict(scene),
                args.identity_manifest,
                model_dir,
                identity_thresholds,
            )
            if not isinstance(result, dict):
                raise ValueError("identity evaluator returned a non-object result")
            declared_hash = str(result.get("identity_manifest_sha256") or "")
            if declared_hash and declared_hash.lower() != identity_manifest_sha256:
                raise ValueError("identity evaluator manifest hash mismatch")
            result["identity_manifest_sha256"] = identity_manifest_sha256
            result["canonical_face_crops"] = canonical_face_crops
            return result

        identity_evaluator = evaluate_identity

    config = QaConfig(
        min_width=args.min_width,
        min_height=args.min_height,
        min_bytes=args.min_bytes,
        max_bytes=args.max_bytes,
        aspect_tolerance=args.aspect_tolerance,
        low_contrast_stddev=args.low_contrast_stddev,
        duplicate_hamming_distance=args.duplicate_distance,
    )
    try:
        report = run_qa(
            args.manifest,
            args.image_dir,
            args.output_dir,
            config=config,
            allow_incomplete=args.allow_incomplete,
            write_contact_sheet_image=not args.no_contact_sheet,
            scene_casts=args.scene_casts,
            identity_evaluator=identity_evaluator,
            approved_path=args.approved_path,
            manual_approvals=args.manual_approvals,
            composite_manifest=args.composite_manifest,
            require_composite_evidence=args.require_composite_evidence,
        )
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(
        json.dumps(
            {
                "complete": report["complete"],
                "generation_complete": report["generation_complete"],
                "strict_ready": report["strict_ready"],
                "approval_manifest_ready": report["approval_manifest_ready"],
                "counts": report["summary"],
            },
            ensure_ascii=False,
        )
    )
    if report["identity_gate"]:
        return 0 if report["approval_manifest_ready"] else 2
    if report["strict_ready"]:
        return 0
    return 0 if args.allow_incomplete and report["complete"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

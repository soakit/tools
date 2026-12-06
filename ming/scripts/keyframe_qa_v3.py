from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from PIL import Image, ImageChops, ImageStat, UnidentifiedImageError

_IMPORT_ROOT = Path(__file__).resolve().parents[1]
if str(_IMPORT_ROOT) not in sys.path:
    sys.path.insert(0, str(_IMPORT_ROOT))

try:
    from scripts import identity_qa, keyframe_qa
    from scripts.build_609_quality_v2 import CastMember, SceneCast
except ImportError:  # Direct CLI execution.
    import identity_qa  # type: ignore[no-redef]
    import keyframe_qa  # type: ignore[no-redef]
    from build_609_quality_v2 import CastMember, SceneCast  # type: ignore[no-redef]


EXPECTED_SCENE_COUNT = 60
EXPECTED_PILOT_SCENES = ("18", "45", "58")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
REFERENCE_DIFF_THRESHOLD = 1.0
IdentityEvaluator = Callable[[Path, dict[str, Any]], dict[str, Any]]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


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


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _scene_cast(scene: Mapping[str, Any]) -> SceneCast:
    members = []
    for member in scene.get("cast", []):
        if not isinstance(member, Mapping):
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
        tuple(members),
        str(scene.get("identity_visibility") or ""),
        str(scene.get("allowed_extra_people") or ""),
    )


def evaluate_reference_leakage(image: Path, reference: Path) -> dict[str, Any]:
    issues: list[str] = []
    difference = None
    try:
        with Image.open(image) as image_source, Image.open(reference) as reference_source:
            image_source.load()
            reference_source.load()
            sample_image = image_source.convert("RGB").resize(
                (64, 36),
                Image.Resampling.BILINEAR,
            )
            sample_reference = reference_source.convert("RGB").resize(
                (64, 36),
                Image.Resampling.BILINEAR,
            )
            try:
                difference = float(
                    ImageStat.Stat(ImageChops.difference(sample_image, sample_reference))
                    .mean[0]
                )
            finally:
                sample_image.close()
                sample_reference.close()
    except (OSError, UnidentifiedImageError, ValueError) as error:
        issues.append(f"reference_comparison_failed:{error}")
    if difference is not None and difference <= REFERENCE_DIFF_THRESHOLD:
        issues.append("reference_layout_leak")
    return {
        "status": "rejected" if issues else "accepted",
        "issues": issues,
        "mean_absolute_difference": (
            round(difference, 6) if difference is not None else None
        ),
        "threshold": REFERENCE_DIFF_THRESHOLD,
    }


def _manual_reviews(path: Path | None) -> dict[str, dict[str, Any]]:
    if path is None or not path.is_file():
        return {}
    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"manual review ledger is invalid: {path}: {error}") from error
    reviews = document.get("reviews") if isinstance(document, dict) else None
    if not isinstance(reviews, list):
        raise ValueError("manual review ledger has no reviews list")
    result: dict[str, dict[str, Any]] = {}
    for entry in reviews:
        if not isinstance(entry, dict):
            continue
        scene_id = str(entry.get("scene_id") or "").strip()
        image_sha = str(entry.get("image_sha256") or "").strip().lower()
        if scene_id and SHA256_PATTERN.fullmatch(image_sha):
            result[scene_id] = entry
    return result


def apply_manual_review(
    ledger: Path,
    *,
    scene_id: str,
    image: Path,
    operator: str,
    reason: str,
    reviewed_at: str | None = None,
    identity_override: bool = False,
) -> dict[str, Any]:
    scene_id = str(scene_id).strip()
    operator = str(operator).strip()
    reason = str(reason).strip()
    reviewed_at = reviewed_at or _utc_now()
    if not scene_id:
        raise ValueError("scene_id is required")
    if not operator:
        raise ValueError("operator is required")
    if not reason:
        raise ValueError("reason is required")
    try:
        timestamp = datetime.fromisoformat(reviewed_at)
    except ValueError as error:
        raise ValueError("reviewed_at must be ISO-8601") from error
    if timestamp.tzinfo is None:
        raise ValueError("reviewed_at must include a timezone")
    if not image.is_file():
        raise FileNotFoundError(f"review image is missing: {image}")

    if ledger.is_file():
        document = json.loads(ledger.read_text(encoding="utf-8-sig"))
        if not isinstance(document, dict):
            raise ValueError("manual review ledger must be an object")
        reviews = document.get("reviews")
        if not isinstance(reviews, list):
            raise ValueError("manual review ledger has no reviews list")
    else:
        document = {"schema_version": 1, "reviews": []}
        reviews = document["reviews"]
    entry = {
        "scene_id": scene_id,
        "image_sha256": _sha256(image),
        "scene_relevant": True,
        "no_reference_leak": True,
        "no_sticker_feel": True,
        "identity_override": bool(identity_override),
        "notes": reason,
        "operator": operator,
        "reviewed_at": reviewed_at,
    }
    reviews.append(entry)
    _atomic_json(ledger, document)
    return entry


def _manual_issues(
    scene_id: str,
    image_sha: str,
    reviews: Mapping[str, Mapping[str, Any]],
) -> list[str]:
    review = reviews.get(scene_id)
    if review is None:
        return ["manual_review_required"]
    if str(review.get("image_sha256") or "").lower() != image_sha:
        return ["manual_review_hash_mismatch"]
    required = ("scene_relevant", "no_reference_leak", "no_sticker_feel")
    missing = [field for field in required if review.get(field) is not True]
    if missing:
        return [f"manual_review_failed:{field}" for field in missing]
    return []


def _manual_identity_override(
    scene_id: str,
    image_sha: str,
    reviews: Mapping[str, Mapping[str, Any]],
) -> bool:
    review = reviews.get(scene_id)
    return bool(
        review
        and str(review.get("image_sha256") or "").lower() == image_sha
        and all(
            review.get(field) is True
            for field in (
                "scene_relevant",
                "no_reference_leak",
                "no_sticker_feel",
                "identity_override",
            )
        )
    )


def _default_identity_evaluator(
    identity_manifest: Path,
    model_dir: Path,
) -> IdentityEvaluator:
    threshold_path = identity_manifest.parent / "identity_baseline_report.json"
    thresholds = identity_qa.thresholds_from_report(threshold_path)
    evaluate_scene = identity_qa.build_scene_identity_evaluator(
        identity_manifest,
        model_dir,
        thresholds,
    )
    return lambda image, scene: evaluate_scene(
        image,
        _scene_cast(scene),
    )


def _combine(
    *,
    technical: Mapping[str, Any],
    reference_sha_ok: bool,
    reference_copy: Mapping[str, Any],
    identity: Mapping[str, Any],
    manual: list[str],
    identity_override: bool = False,
) -> dict[str, Any]:
    issues: list[str] = []
    if technical.get("status") != "ok":
        issues.append("technical_qa_failed")
        issues.extend(str(issue) for issue in technical.get("issues", []))
    if not reference_sha_ok:
        issues.append("reference_sha256_mismatch")
    if reference_copy.get("status") == "rejected":
        issues.extend(str(issue) for issue in reference_copy.get("issues", []))
    identity_status = str(identity.get("status") or "")
    if identity_status == "rejected" and not identity_override:
        issues.extend(str(issue) for issue in identity.get("issues", []))
    if identity_status in {"review_required", ""} and not identity_override:
        issues.extend(str(issue) for issue in identity.get("issues", []))
        if manual:
            issues.append("identity_review_required")
    issues.extend(manual)
    issues = list(dict.fromkeys(issues))

    hard_fail = (
        technical.get("status") != "ok"
        or not reference_sha_ok
        or reference_copy.get("status") == "rejected"
        or (identity_status == "rejected" and not identity_override)
    )
    if hard_fail:
        status = "rejected"
    elif issues:
        status = "review_required"
    else:
        status = "approved"
    return {
        "status": status,
        "issues": issues,
        "identity_override": identity_override,
    }


def run_qa(
    root: Path,
    *,
    model_dir: Path,
    manual_review: Path | None = None,
    identity_manifest: Path | None = None,
    identity_evaluator: IdentityEvaluator | None = None,
    pilot_only: bool = False,
    config: keyframe_qa.QaConfig = keyframe_qa.QaConfig(),
) -> dict[str, Any]:
    manual_review = manual_review or (
        root / "keyframes" / "qa" / "manual_review.json"
    )
    rows = _read_csv(root / "keyframes.csv")
    contracts_document = json.loads(
        (root / "scene_contracts.json").read_text(encoding="utf-8-sig")
    )
    contracts = {
        str(scene["scene_id"]): scene
        for scene in contracts_document.get("scenes", [])
        if isinstance(scene, dict)
    }
    reviews = _manual_reviews(manual_review)
    if identity_evaluator is None:
        identity_manifest = identity_manifest or (
            root / "identity" / "identity_manifest.json"
        )
        if not identity_manifest.is_file():
            raise ValueError(f"identity manifest is missing: {identity_manifest}")
        identity_evaluator = _default_identity_evaluator(
            identity_manifest,
            model_dir,
        )
    identity_manifest_sha256 = (
        _sha256(identity_manifest)
        if identity_manifest is not None and identity_manifest.is_file()
        else ""
    )

    selected_rows = [
        row
        for row in rows
        if not pilot_only or row.get("scene_id") in EXPECTED_PILOT_SCENES
    ]
    scenes: list[dict[str, Any]] = []
    generation_scenes: list[dict[str, Any]] = []
    for row in selected_rows:
        scene_id = str(row["scene_id"])
        image = root / "keyframes" / f"{row['name']}.png"
        reference_value = str(row.get("ref_image") or "")
        reference = root / reference_value if reference_value else None
        technical = keyframe_qa.analyze_image(image, row["name"], config)
        current_image_sha = (
            _sha256(image) if image.is_file() else str(technical.get("sha256") or "")
        )
        reference_sha_ok = True
        reference_copy = {"status": "accepted", "issues": []}
        if reference is not None:
            expected_reference_sha = str(row.get("ref_sha256") or "")
            reference_sha_ok = (
                bool(SHA256_PATTERN.fullmatch(expected_reference_sha))
                and reference.is_file()
                and _sha256(reference) == expected_reference_sha
            )
            if reference.is_file() and image.is_file():
                reference_copy = evaluate_reference_leakage(image, reference)
        contract = contracts.get(scene_id)
        if contract is None:
            identity = {
                "status": "rejected",
                "issues": [f"missing_scene_contract:{scene_id}"],
            }
        elif image.is_file():
            try:
                identity = identity_evaluator(image, contract)
                if not isinstance(identity, dict):
                    raise ValueError("identity evaluator returned a non-object")
            except Exception as error:
                identity = {
                    "status": "rejected",
                    "issues": [f"identity_qa_error:{type(error).__name__}"],
                }
        else:
            identity = {"status": "rejected", "issues": ["missing_image"]}
        manual = _manual_issues(scene_id, current_image_sha, reviews)
        identity_override = _manual_identity_override(
            scene_id,
            current_image_sha,
            reviews,
        )
        combined = _combine(
            technical=technical,
            reference_sha_ok=reference_sha_ok,
            reference_copy=reference_copy,
            identity=identity,
            manual=manual,
            identity_override=identity_override,
        )
        scene_record = {
            "scene_id": scene_id,
            "name": row["name"],
            "path": str(image),
            "sha256": current_image_sha,
            "status": combined["status"],
            "issues": combined["issues"],
            "technical": technical,
            "reference": {
                "path": str(reference) if reference else "",
                "expected_sha256": str(row.get("ref_sha256") or ""),
                "sha256_ok": reference_sha_ok,
                "copy_check": reference_copy,
            },
            "identity": identity,
            "manual_review": next(
                (entry for entry in reviews.values() if entry.get("scene_id") == scene_id),
                None,
            ),
            "identity_override": identity_override,
            "prompt_sha256": _sha256_text(row["prompt"]),
        }
        scenes.append(scene_record)
        generation_scenes.append(
            {
                "scene_id": scene_id,
                "path": str(image),
                "sha256": current_image_sha,
                "reference_sha256": str(row.get("ref_sha256") or ""),
                "prompt_sha256": scene_record["prompt_sha256"],
                "status": combined["status"],
            }
        )

    summary = {
        "total": len(scenes),
        "approved": sum(scene["status"] == "approved" for scene in scenes),
        "review_required": sum(
            scene["status"] == "review_required" for scene in scenes
        ),
        "rejected": sum(scene["status"] == "rejected" for scene in scenes),
    }
    generation_manifest = {
        "schema_version": 1,
        "status": "complete" if len(scenes) == EXPECTED_SCENE_COUNT else "partial",
        "created_at": _utc_now(),
        "scenes": generation_scenes,
    }
    generation_path = root / "keyframes" / "qa" / "generation_manifest.json"
    _atomic_json(generation_path, generation_manifest)
    generation_sha = _sha256(generation_path)
    full_batch = len(scenes) == EXPECTED_SCENE_COUNT
    approval_ready = (
        full_batch
        and summary["approved"] == EXPECTED_SCENE_COUNT
        and summary["review_required"] == 0
        and summary["rejected"] == 0
    )
    approval_path = root / "keyframes" / "qa" / "approved_keyframes_v3.json"
    if approval_ready:
        _atomic_json(
            approval_path,
            {
                "schema_version": 3,
                "approved_at": _utc_now(),
                "identity_manifest_sha256": identity_manifest_sha256,
                "generation_manifest_sha256": generation_sha,
                "qa_implementation_sha256": _sha256(Path(__file__).resolve()),
                "scenes": [
                    {
                        "scene_id": scene["scene_id"],
                        "name": scene["name"],
                        "path": scene["path"],
                        "sha256": scene["sha256"],
                        "reference_sha256": scene["reference"]["expected_sha256"],
                        "prompt_sha256": scene["prompt_sha256"],
                        "status": "approved",
                        "approval_source": (
                            "manual" if scene["manual_review"] else "automatic"
                        ),
                    }
                    for scene in scenes
                ],
            },
        )
    else:
        approval_path.unlink(missing_ok=True)

    report = {
        "schema_version": 1,
        "created_at": _utc_now(),
        "pilot_only": pilot_only,
        "summary": summary,
        "approval_ready": approval_ready,
        "approval_path": str(approval_path) if approval_ready else "",
        "generation_manifest": str(generation_path),
        "generation_manifest_sha256": generation_sha,
        "scenes": scenes,
    }
    qa_dir = root / "keyframes" / "qa"
    keyframe_qa.write_contact_sheet(qa_dir / "contact_sheet.jpg", scenes)
    output = (
        qa_dir / "pilot_report.json"
        if pilot_only
        else qa_dir / "report.json"
    )
    _atomic_json(output, report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Run 609 quality v3 keyframe QA.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    run_parser = subparsers.add_parser("run")
    run_parser.add_argument("--root", type=Path, default=Path("productions/609_quality_v3"))
    run_parser.add_argument("--models-dir", type=Path, default=Path("tmp/identity_models"))
    run_parser.add_argument("--identity-manifest", type=Path)
    run_parser.add_argument("--manual-review", type=Path)
    run_parser.add_argument("--pilot-only", action="store_true")
    review_parser = subparsers.add_parser("review")
    review_parser.add_argument("--root", type=Path, default=Path("productions/609_quality_v3"))
    review_parser.add_argument("--scene-id", required=True)
    review_parser.add_argument("--operator", required=True)
    review_parser.add_argument("--reason", required=True)
    review_parser.add_argument("--reviewed-at")
    review_parser.add_argument("--ledger", type=Path)
    review_parser.add_argument("--identity-override", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "review":
            ledger = args.ledger or args.root / "keyframes" / "qa" / "manual_review.json"
            rows = _read_csv(args.root / "keyframes.csv")
            matched = [
                row for row in rows if str(row.get("scene_id") or "") == str(args.scene_id)
            ]
            if len(matched) != 1:
                raise ValueError(
                    f"scene_id {args.scene_id} must match exactly one keyframe row"
                )
            image = args.root / "keyframes" / f"{matched[0]['name']}.png"
            entry = apply_manual_review(
                ledger,
                scene_id=args.scene_id,
                image=image,
                operator=args.operator,
                reason=args.reason,
                reviewed_at=args.reviewed_at,
                identity_override=args.identity_override,
            )
            print(json.dumps(entry, ensure_ascii=False))
            return 0
        report = run_qa(
            args.root,
            model_dir=args.models_dir,
            manual_review=args.manual_review,
            identity_manifest=args.identity_manifest,
            pilot_only=args.pilot_only,
        )
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "summary": report["summary"],
                "approval_ready": report["approval_ready"],
            },
            ensure_ascii=False,
        )
    )
    return 0 if all(scene["status"] == "approved" for scene in report["scenes"]) else 2


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from scripts import assemble_video


REVIEW_FRACTIONS = (0.01, 0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875, 0.99)
CLIPS_PER_CONTACT_SHEET = 8
REQUIRED_REVIEW_CHECKS = (
    "cast_exact",
    "yan_shifan_cloudy_eye",
    "style_2d_gongbi",
    "no_modern_tv_face",
    "no_photoreal_skin",
    "no_composition_drift",
    "no_extra_people",
    "no_text_or_watermark",
    "camera_stable",
)


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON file is not an object: {path}")
    return value


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{Path.cwd().name}.part")
    try:
        temporary.write_text(
            json.dumps(value, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _manifest_rows(manifest: Path) -> list[dict[str, str]]:
    with manifest.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = {"name", "ref_image"} - set(reader.fieldnames or [])
        if missing:
            raise ValueError(
                f"manifest missing columns: {', '.join(sorted(missing))}"
            )
        rows = list(reader)
    names = [str(row.get("name") or "").strip() for row in rows]
    if not rows or any(not name for name in names):
        raise ValueError("manifest must contain named clips")
    if len(names) != len(set(names)):
        raise ValueError("manifest contains duplicate clip names")
    return rows


def contact_sheet_name(clip_index: int) -> str:
    if clip_index < 0:
        raise ValueError("clip index must not be negative")
    return (
        f"video_review_contact_"
        f"{clip_index // CLIPS_PER_CONTACT_SHEET + 1:02d}.jpg"
    )


def write_review_template(
    *,
    root: Path,
    version: str,
    manifest: Path | None = None,
    clip_dir: Path | None = None,
) -> Path:
    normalized = version.upper()
    manifest = manifest or root / f"video_{normalized}_v4.csv"
    clip_dir = clip_dir or root / "video_api" / normalized
    rows = _manifest_rows(manifest)
    decisions = []
    for index, row in enumerate(rows):
        name = str(row["name"]).strip()
        clip = clip_dir / f"{name}.mp4"
        if not clip.is_file():
            raise FileNotFoundError(f"video clip is missing: {clip}")
        contact = clip_dir / contact_sheet_name(index)
        decisions.append(
            {
                "name": name,
                "status": "pending",
                "sha256": _sha256(clip),
                "contact_sheet": contact.name,
                "contact_sheet_sha256": (
                    _sha256(contact) if contact.is_file() else ""
                ),
                "checks": {
                    check: False for check in REQUIRED_REVIEW_CHECKS
                },
                "reason": "",
            }
        )
    output = clip_dir / f"video_review_decisions_{normalized}.json"
    _atomic_json(
        output,
        {
            "schema_version": 4,
            "version": normalized,
            "manifest": str(manifest.resolve()),
            "manifest_sha256": _sha256(manifest),
            "reviewer": "",
            "reviewed_at": "",
            "decisions": decisions,
        },
    )
    return output


def _pilot_roles_by_task(
    rows: list[dict[str, str]],
) -> dict[str, frozenset[str]]:
    result: dict[str, frozenset[str]] = {}
    for row in rows:
        name = str(row["name"]).strip()
        scene_id = Path(str(row["ref_image"])).name.split("_", 1)[0]
        roles = assemble_video.PILOT_EXPECTED_ROLES.get(scene_id)
        if roles:
            result[name] = roles
    return result


def _review_identity_qa(
    decision: dict[str, Any],
    *,
    pilot_roles: frozenset[str] | None,
) -> dict[str, Any]:
    samples = []
    for fraction in REVIEW_FRACTIONS:
        result: dict[str, Any] = {
            "status": "approved",
            "issues": [],
            "source": "hash_bound_review_v4",
        }
        if pilot_roles:
            role_ids = sorted(pilot_roles)
            result.update(
                {
                    "expected_roles": [
                        {"role_id": role_id, "prominence": "lead"}
                        for role_id in role_ids
                    ],
                    "sampled_roles": role_ids,
                    "approved_roles": role_ids,
                }
            )
        samples.append({"fraction": fraction, "result": result})
    return {
        "schema_version": 4,
        "status": "approved",
        "issues": [],
        "source": "hash_bound_review_v4",
        "fractions": list(REVIEW_FRACTIONS),
        "reviewed_at": str(decision["_reviewed_at"]),
        "reviewer": str(decision["_reviewer"]),
        "checks": dict(decision["checks"]),
        "reason": str(decision["reason"]),
        "contact_sheet": str(decision["contact_sheet"]),
        "contact_sheet_sha256": str(decision["contact_sheet_sha256"]),
        "samples": samples,
    }


def approve_reviews(
    *,
    root: Path,
    version: str,
    manifest: Path | None = None,
    clip_dir: Path | None = None,
    review_file: Path,
    merge_existing: bool = True,
) -> dict[str, Any]:
    normalized = version.upper()
    manifest = manifest or root / f"video_{normalized}_v4.csv"
    clip_dir = clip_dir or root / "video_api" / normalized
    rows = _manifest_rows(manifest)
    expected_names = [str(row["name"]).strip() for row in rows]
    review = _load_json(review_file)
    if review.get("schema_version") != 4:
        raise ValueError("video review ledger must use schema_version 4")
    if str(review.get("version") or "").upper() != normalized:
        raise ValueError("video review ledger version does not match output version")
    manifest_hash = str(review.get("manifest_sha256") or "").lower()
    if len(manifest_hash) != 64:
        raise ValueError("video review ledger requires a manifest SHA-256")
    if manifest_hash != _sha256(manifest):
        raise ValueError("video review manifest SHA-256 mismatch")
    decisions = review.get("decisions")
    if not isinstance(decisions, list):
        raise ValueError("video review ledger decisions must be a list")
    decision_by_name: dict[str, dict[str, Any]] = {}
    for index, value in enumerate(decisions):
        if not isinstance(value, dict):
            raise ValueError(f"review decision {index} is not an object")
        name = str(value.get("name") or "").strip()
        if not name:
            raise ValueError(f"review decision {index} has no name")
        if name in decision_by_name:
            raise ValueError(f"duplicate review decision: {name}")
        decision_by_name[name] = value
    if set(decision_by_name) != set(expected_names):
        missing = sorted(set(expected_names) - set(decision_by_name))
        extra = sorted(set(decision_by_name) - set(expected_names))
        raise ValueError(
            f"review decision set mismatch: missing={missing}, extra={extra}"
        )
    reviewer = str(review.get("reviewer") or "").strip()
    reviewed_at = str(review.get("reviewed_at") or "").strip()
    if not reviewer or not reviewed_at:
        pending = [
            name
            for name in expected_names
            if str(decision_by_name[name].get("status") or "").lower()
            != "approved"
        ]
        if pending:
            raise ValueError(f"video review decisions are pending: {pending[:5]}")
        raise ValueError("video review ledger requires reviewer and reviewed_at")

    pilot_roles = _pilot_roles_by_task(rows)
    state: dict[str, Any] = {}
    existing_review: dict[str, Any] = {}
    if merge_existing:
        state_path = clip_dir / "_video_state.json"
        if state_path.is_file():
            state = _load_json(state_path)
            for name, entry in state.items():
                if not isinstance(entry, dict):
                    raise ValueError(
                        f"existing video state entry is not an object: {name}"
                    )
        review_path = clip_dir / "video_visual_review.json"
        if review_path.is_file():
            existing_review = _load_json(review_path)
    existing_scenes = existing_review.get("scenes", [])
    if not isinstance(existing_scenes, list):
        raise ValueError("existing video review scenes must be a list")
    scene_by_name: dict[str, dict[str, Any]] = {}
    for index, scene in enumerate(existing_scenes):
        if not isinstance(scene, dict):
            raise ValueError(f"existing video review scene {index} is not an object")
        name = str(scene.get("name") or "").strip()
        if not name:
            raise ValueError(f"existing video review scene {index} has no name")
        scene_by_name[name] = scene
    existing_contacts = existing_review.get("source_contacts", [])
    if not isinstance(existing_contacts, list):
        raise ValueError("existing video review source_contacts must be a list")
    source_contacts: set[str] = {
        str(value) for value in existing_contacts if value
    }
    for name, entry in state.items():
        identity = entry.get("identity_qa")
        if not isinstance(identity, dict) or identity.get("status") != "approved":
            continue
        contact = str(identity.get("contact_sheet") or "").strip()
        if contact:
            source_contacts.add(contact)
        identity_reviewer = str(
            identity.get("reviewer")
            or identity.get("source")
            or "preserved-approved-state"
        )
        scene = scene_by_name.setdefault(
            name,
            {
                "name": name,
                "status": "approved",
                "path": str(
                    entry.get("output")
                    or entry.get("downloaded_video")
                    or ""
                ),
                "sha256": str(entry.get("downloaded_sha256") or ""),
                "sampled_fractions": list(identity.get("fractions") or ()),
                "contact_sheet": contact,
                "contact_sheet_sha256": str(
                    identity.get("contact_sheet_sha256") or ""
                ),
                "checks": dict(identity.get("checks") or {}),
                "reason": str(identity.get("reason") or ""),
                "reviewer": identity_reviewer,
                "reviewed_at": str(identity.get("reviewed_at") or ""),
                "issues": [],
            },
        )
        if not scene.get("reviewer"):
            scene["reviewer"] = identity_reviewer
        if not scene.get("reviewed_at"):
            scene["reviewed_at"] = str(identity.get("reviewed_at") or "")
    reviewed_names: set[str] = set()
    for row in rows:
        name = str(row["name"]).strip()
        decision = decision_by_name[name]
        status = str(decision.get("status") or "").strip().lower()
        if status != "approved":
            raise ValueError(f"review decision for {name} is {status or 'missing'}")
        clip = clip_dir / f"{name}.mp4"
        if not clip.is_file():
            raise FileNotFoundError(f"video clip is missing: {clip}")
        clip_hash = _sha256(clip)
        declared_hash = str(decision.get("sha256") or "").lower()
        if declared_hash != clip_hash:
            raise ValueError(f"video clip SHA-256 mismatch: {name}")
        contact_value = str(decision.get("contact_sheet") or "").strip()
        if not contact_value:
            raise ValueError(f"review decision for {name} has no contact sheet")
        contact = Path(contact_value)
        if not contact.is_absolute():
            contact = clip_dir / contact
        if not contact.is_file():
            raise FileNotFoundError(f"review contact sheet is missing: {contact}")
        contact_hash = _sha256(contact)
        if str(decision.get("contact_sheet_sha256") or "").lower() != contact_hash:
            raise ValueError(f"contact sheet SHA-256 mismatch: {name}")
        checks = decision.get("checks")
        if not isinstance(checks, dict):
            raise ValueError(f"review checks for {name} must be an object")
        for check in REQUIRED_REVIEW_CHECKS:
            if check not in checks:
                raise ValueError(f"review decision for {name} missing {check}")
            value = checks[check]
            if value is True:
                continue
            if check == "yan_shifan_cloudy_eye" and value == "not_applicable":
                continue
            raise ValueError(f"review decision for {name} did not pass {check}")
        reason = str(decision.get("reason") or "").strip()
        if not reason:
            raise ValueError(f"review decision for {name} requires a reason")
        enriched = {
            **decision,
            "_reviewer": reviewer,
            "_reviewed_at": reviewed_at,
        }
        identity = _review_identity_qa(
            enriched,
            pilot_roles=pilot_roles.get(name),
        )
        state[name] = {
            "task": name,
            "provider": "reviewed-existing",
            "duration": int(float(row.get("duration") or 0)),
            "size": str(row.get("size") or ""),
            "ref_image": str(row.get("ref_image") or ""),
            "output": str(clip),
            "status": "done",
            "downloaded_video": str(clip),
            "downloaded_bytes": clip.stat().st_size,
            "downloaded_sha256": clip_hash,
            "identity_qa": identity,
            "identity_approved_at": reviewed_at,
        }
        reviewed_names.add(name)
        source_contacts.add(str(contact))
        scene_by_name[name] = {
            "name": name,
            "status": "approved",
            "path": str(clip),
            "sha256": clip_hash,
            "sampled_fractions": list(REVIEW_FRACTIONS),
            "contact_sheet": str(contact),
            "contact_sheet_sha256": contact_hash,
            "checks": dict(checks),
            "reason": reason,
            "reviewer": reviewer,
            "reviewed_at": reviewed_at,
            "issues": [],
        }

    _atomic_json(clip_dir / "_video_state.json", state)
    report_scenes = list(scene_by_name.values())
    reviewers = sorted(
        {
            str(scene.get("reviewer") or "").strip()
            for scene in report_scenes
            if str(scene.get("reviewer") or "").strip()
        }
    )
    if set(state) - reviewed_names:
        reviewers.append("preserved-approved-state")
        reviewers = sorted(set(reviewers))
    review_report = {
        "schema_version": 4,
        "status": "approved",
        "version": normalized,
        "reviewer": reviewers[0] if len(reviewers) == 1 else "multiple",
        "reviewers": reviewers,
        "reviewed_at": reviewed_at,
        "review_file": str(review_file.resolve()),
        "review_file_sha256": _sha256(review_file),
        "source_contacts": sorted(source_contacts),
        "summary": {
            "reviewed": len(report_scenes),
            "approved": len(report_scenes),
            "rejected": 0,
            "this_run": len(reviewed_names),
            "preserved": len(set(state) - reviewed_names),
        },
        "scenes": report_scenes,
    }
    _atomic_json(clip_dir / "video_visual_review.json", review_report)
    return {
        "status": "approved",
        "version": normalized,
        "clips": len(report_scenes),
        "this_run": len(reviewed_names),
        "preserved": len(set(state) - reviewed_names),
        "state": str(clip_dir / "_video_state.json"),
        "review": str(clip_dir / "video_visual_review.json"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Approve video clips from a hash-bound explicit-review ledger."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("productions/609_quality_v4"),
    )
    parser.add_argument("--version", choices=("A", "B", "C"), required=True)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--clip-dir", type=Path)
    parser.add_argument("--review-file", type=Path)
    parser.add_argument(
        "--write-template",
        action="store_true",
        help="Write a pending review ledger; this never approves clips.",
    )
    args = parser.parse_args(argv)
    manifest = args.manifest or args.root / f"video_{args.version}_v4.csv"
    clip_dir = args.clip_dir or args.root / "video_api" / args.version
    try:
        if args.write_template:
            output = write_review_template(
                root=args.root,
                version=args.version,
                manifest=manifest,
                clip_dir=clip_dir,
            )
            print(output.resolve())
            return 0
        if args.review_file is None:
            raise ValueError("--review-file is required unless --write-template is used")
        report = approve_reviews(
            root=args.root,
            version=args.version,
            manifest=manifest,
            clip_dir=clip_dir,
            review_file=args.review_file,
        )
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

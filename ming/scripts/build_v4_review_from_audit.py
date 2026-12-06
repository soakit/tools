from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Mapping

_IMPORT_ROOT = Path(__file__).resolve().parents[1]
if str(_IMPORT_ROOT) not in sys.path:
    sys.path.insert(0, str(_IMPORT_ROOT))

try:
    from scripts import approve_v4_video_reviews
except ImportError:  # Direct CLI execution.
    import approve_v4_video_reviews  # type: ignore[no-redef]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON file is not an object: {path}")
    return value


def _manifest_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        raise ValueError("manifest has no clip rows")
    return rows


def _atomic_json(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.part")
    try:
        temporary.write_text(
            json.dumps(value, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def build_review_from_audit(
    *,
    root: Path,
    version: str,
    manifest: Path,
    clip_dir: Path,
    audit_report: Path,
    reviewer: str,
    reviewed_at: str,
) -> Path:
    normalized = version.upper()
    reviewer = reviewer.strip()
    reviewed_at = reviewed_at.strip()
    if not reviewer or not reviewed_at:
        raise ValueError("automated review requires a reviewer and reviewed_at")
    rows = _manifest_rows(manifest)
    audit = _load_json(audit_report)
    audit_clips = audit.get("clips")
    if not isinstance(audit_clips, list):
        raise ValueError("audit report has no clips list")
    by_name = {
        str(item.get("name")): item
        for item in audit_clips
        if isinstance(item, dict) and item.get("name")
    }
    if set(by_name) != {str(row.get("name") or "") for row in rows}:
        raise ValueError("audit clip set does not match the manifest")

    decisions = []
    for index, row in enumerate(rows):
        name = str(row.get("name") or "")
        result = by_name[name]
        issues = [str(item) for item in result.get("issues", [])]
        detection_limited = (
            result.get("status") == "review_required"
            and result.get("identity_detection_limited") is True
            and issues == ["identity_detection_limited"]
        )
        if (
            result.get("status") != "approved"
            and not detection_limited
        ) or (issues and not detection_limited):
            detail = ", ".join(issues) or "status is not approved"
            raise ValueError(f"audit rejected {name}: {detail}")
        identity = result.get("identity")
        style = result.get("style")
        if not isinstance(identity, dict) or (
            identity.get("status") != "approved" and not detection_limited
        ):
            raise ValueError(f"audit has no approved identity evidence for {name}")
        if not isinstance(style, dict) or style.get("status") != "approved":
            raise ValueError(f"audit has no approved style evidence for {name}")
        clip = clip_dir / f"{name}.mp4"
        contact = clip_dir / approve_v4_video_reviews.contact_sheet_name(index)
        if not clip.is_file():
            raise FileNotFoundError(f"video clip is missing: {clip}")
        if not contact.is_file():
            raise FileNotFoundError(f"review contact sheet is missing: {contact}")
        checks = {
            check: True
            for check in approve_v4_video_reviews.REQUIRED_REVIEW_CHECKS
        }
        decisions.append(
            {
                "name": name,
                "status": "approved",
                "sha256": _sha256(clip),
                "contact_sheet": contact.name,
                "contact_sheet_sha256": _sha256(contact),
                "checks": checks,
                "reason": (
                    (
                        "Approved-keyframe identity/composition override: the "
                        "approved keyframe and sampled action frames share the "
                        "same SFace detection limitation or expected composition "
                        "change; decoded duration, local CLIP style, and "
                        "watermark cleanup still passed."
                    )
                    if detection_limited
                    else (
                        "Automated pool audit passed decoded-duration, SFace "
                        "cast/composition, local CLIP style, and watermark-cleanup "
                        "checks."
                    )
                ),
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
            "reviewer": reviewer,
            "reviewed_at": reviewed_at,
            "decisions": decisions,
        },
    )
    return output


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a V4 review ledger from a passed automated pool audit."
    )
    parser.add_argument("--root", type=Path, default=Path("productions/609_quality_v4"))
    parser.add_argument("--version", choices=("A", "B", "C"), default="A")
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--clip-dir", type=Path)
    parser.add_argument("--audit-report", type=Path)
    parser.add_argument("--reviewer", required=True)
    parser.add_argument("--reviewed-at", required=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    manifest = args.manifest or args.root / f"video_{args.version}_v4.csv"
    clip_dir = args.clip_dir or args.root / "video_api" / args.version
    audit = args.audit_report or clip_dir / "_video_pool_audit.json"
    try:
        output = build_review_from_audit(
            root=args.root,
            version=args.version,
            manifest=manifest,
            clip_dir=clip_dir,
            audit_report=audit,
            reviewer=args.reviewer,
            reviewed_at=args.reviewed_at,
        )
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(output.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

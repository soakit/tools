from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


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


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _read_generation_state(path: Path) -> dict[str, Any]:
    latest: dict[str, dict[str, Any]] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict) and entry.get("name"):
                latest[str(entry["name"])] = entry
            elif isinstance(entry, dict) and entry.get("task"):
                latest[str(entry["task"])] = entry
    success = [
        name
        for name, entry in latest.items()
        if entry.get("status") in {"success", "skipped", "replaced"}
    ]
    failed = [
        entry
        for entry in latest.values()
        if entry.get("status") in {"failed", "invalid"}
    ]
    blocking_errors = [
        str(entry.get("error") or "generation failed")
        for entry in failed
        if entry.get("error_code") == "quota_exhausted"
    ]
    return {
        "latest": latest,
        "generated": len(success),
        "failed": len(failed),
        "blocking_errors": blocking_errors,
        "errors": [
            str(entry.get("error") or "generation failed")
            for entry in failed
        ],
    }


def sync_progress(
    root: Path,
    *,
    updated_at: str | None = None,
) -> dict[str, Any]:
    updated_at = updated_at or _utc_now()
    plan = _read_json(root / "_plan_report.json")
    if plan.get("pipeline_version") != 3:
        raise ValueError("v3 progress requires pipeline_version 3")
    generation = _read_generation_state(
        root / "keyframes" / "_generation_state.jsonl"
    )
    pilot = _read_json(root / "keyframes" / "qa" / "pilot_report.json")
    full = _read_json(root / "keyframes" / "qa" / "report.json")
    approved = _read_json(root / "keyframes" / "qa" / "approved_keyframes_v3.json")
    assembly = _read_json(root / "assembly" / "C" / "_assembly_report.json")
    final = _read_json(root / "final" / "_final_validation.json")

    blocked_reason = ""
    if generation["blocking_errors"]:
        blocked_reason = "; ".join(
            dict.fromkeys(generation["blocking_errors"])
        )
        phase = "blocked_api"
    elif generation["failed"] and generation["generated"] == 0:
        blocked_reason = "; ".join(dict.fromkeys(generation["errors"]))
        phase = "blocked_api"
    elif pilot and not all(
        scene.get("status") == "approved"
        for scene in pilot.get("scenes", [])
        if isinstance(scene, dict)
    ):
        phase = "attention_required"
        blocked_reason = "pilot QA has not approved all three scenes"
    elif full and not approved:
        phase = "awaiting_review"
        blocked_reason = "full keyframe QA is incomplete or requires review"
    elif final.get("ready") is True:
        phase = "production_complete"
    elif assembly.get("status") == "complete":
        phase = "assembled"
    elif approved:
        phase = "keyframes_approved"
    else:
        phase = "in_progress"

    report = {
        "schema_version": 3,
        "episode": 609,
        "pipeline_version": 3,
        "updated_at": updated_at,
        "phase": phase,
        "blocked_reason": blocked_reason,
        "timeline": {
            "shots": plan.get("shots"),
            "keyframes": plan.get("keyframes"),
            "pilot": plan.get("pilot"),
            "video_C": plan.get("video_C"),
        },
        "keyframes": {
            "generated": generation["generated"],
            "failed": generation["failed"],
            "pilot_approved": (
                pilot.get("summary", {}).get("approved", 0) if pilot else 0
            ),
            "approved": (
                len(approved.get("scenes", [])) if approved else 0
            ),
        },
        "video": {"ready": False},
        "assembly": {"ready": assembly.get("status") == "complete"},
        "final": {"ready": final.get("ready") is True},
    }
    _atomic_json(root / "PROGRESS.json", report)
    markdown = (
        "# Episode 609 production progress v3\n\n"
        f"- Updated: {updated_at}\n"
        f"- Phase: `{phase}`\n"
        f"- Keyframes generated: {generation['generated']}/{plan.get('keyframes', 60)}\n"
        f"- Keyframe failures: {generation['failed']}\n"
        f"- Pilot approved: {report['keyframes']['pilot_approved']}/3\n"
        f"- Full keyframes approved: {report['keyframes']['approved']}/60\n"
        f"- Blocked reason: {blocked_reason or 'none'}\n"
    )
    (root / "PROGRESS.md").write_text(markdown, encoding="utf-8", newline="\n")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Persist 609 v3 progress.")
    parser.add_argument("--root", type=Path, default=Path("productions/609_quality_v3"))
    parser.add_argument("--updated-at")
    args = parser.parse_args()
    try:
        report = sync_progress(args.root, updated_at=args.updated_at)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

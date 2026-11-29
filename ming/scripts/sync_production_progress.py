from __future__ import annotations

import argparse
import csv
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object in {path}")
    return value


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".part", dir=path.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
    finally:
        temporary = Path(temporary_name)
        if temporary.exists():
            temporary.unlink()


def _manifest_task_count(path: Path) -> int:
    if not path.is_file():
        return 0
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return sum(1 for _ in csv.DictReader(handle))


def _markdown(progress: dict[str, Any]) -> str:
    jobs = progress["video_jobs"]
    total = progress["video_expected_tasks"]
    active = progress.get("video_active_tasks", [])
    active_text = ", ".join(active) if active else "none"
    assembly = progress.get("assembly", {})
    assembly_text = ", ".join(
        f"{version}="
        f"{assembly.get(version, {}).get('status', 'pending') if isinstance(assembly.get(version), dict) else 'pending'}"
        for version in ("A", "B", "C")
    )
    issue = progress.get("known_issue_413")
    issue_text = ""
    if isinstance(issue, dict):
        issue_text = (
            "\n## Known Issue: HTTP 413\n\n"
            f"- Endpoint: `{issue.get('endpoint', '')}`\n"
            f"- Root cause: {issue.get('root_cause', '')}\n"
            "- Classification: not project API\n"
        )
    blocker_text = f"- Blocker: {progress['blocker']}\n" if progress.get("blocker") else ""
    return (
        f"# Episode {progress.get('episode', '')} production progress\n\n"
        f"- Updated: {progress['updated_at']}\n"
        f"- Phase: `{progress['phase']}`\n"
        f"- Blocked: `{str(progress['blocked']).lower()}`\n"
        f"- Video jobs: {jobs['done']}/{total} done, "
        f"{jobs['active']} active, {jobs['failed']} failed, "
        f"{jobs['submitted']} submitted\n"
        f"- Active tasks: {active_text}\n"
        f"- Assembly: {assembly_text}\n"
        + blocker_text
        + issue_text
    )


def sync_progress(
    root: Path,
    *,
    updated_at: str | None = None,
    blocked_reason: str | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    progress = _load_json(root / "PROGRESS.json")
    state = _load_json(root / "video_api" / "A" / "_video_state.json")

    submitted = 0
    done = 0
    failed = 0
    active_names: list[str] = []
    for name, entry in state.items():
        if not isinstance(entry, dict) or not entry.get("job_id"):
            continue
        submitted += 1
        status = str(entry.get("status") or "queued")
        if status == "done":
            done += 1
        elif status == "failed":
            failed += 1
        else:
            active_names.append(name)

    expected = _manifest_task_count(root / "video_A.csv") or submitted
    assembly: dict[str, Any] = {"started": False, "A": None, "B": None, "C": None}
    for version in ("A", "B", "C"):
        report_path = root / "assembly" / version / "_assembly_report.json"
        if not report_path.is_file():
            continue
        assembly["started"] = True
        report = _load_json(report_path)
        assembly[version] = {
            key: report.get(key)
            for key in (
                "status",
                "output",
                "duration_sec",
                "width",
                "height",
                "fps",
                "video_codec",
                "audio_codec",
                "api_clips",
                "local_clips",
                "rendered",
                "reused",
                "sha256",
            )
        }
        assembly[version]["report"] = str(report_path)
    validation_path = root / "final" / "_final_validation.json"
    validation = _load_json(validation_path) if validation_path.is_file() else {}
    assembly_complete = all(
        isinstance(assembly[version], dict)
        and assembly[version].get("status") == "complete"
        for version in ("A", "B", "C")
    )
    if done >= expected and expected > 0:
        if assembly_complete and validation.get("ready") is True:
            phase = "production_complete"
        elif assembly["started"]:
            phase = "video_assembling"
        else:
            phase = "video_jobs_complete"
    elif failed:
        phase = "video_generation_attention"
    else:
        phase = "video_generation"
    if blocked_reason:
        phase = "awaiting_fresh_video_session"

    timestamp = updated_at or datetime.now().astimezone().isoformat(timespec="seconds")
    progress.update(
        {
            "updated_at": timestamp,
            "phase": phase,
            "blocked": bool(blocked_reason),
            "blocker": blocked_reason,
            "video_jobs": {
                "submitted": submitted,
                "done": done,
                "active": len(active_names),
                "failed": failed,
            },
            "video_expected_tasks": expected,
            "video_active_tasks": active_names,
            "assembly": assembly,
            "final_validation": {
                "ready": validation.get("ready"),
                "path": str(validation_path) if validation_path.is_file() else None,
            },
        }
    )
    if phase == "production_complete":
        progress["next_actions"] = []
    elif phase == "video_assembling":
        progress["next_actions"] = [
            "Finish and validate all three assembled versions.",
        ]
    elif phase == "video_jobs_complete":
        progress["next_actions"] = [
            "Validate all downloaded A-version clips.",
            "Assemble versions A, B, and C.",
            "Run final media acceptance checks.",
        ]
    elif blocked_reason:
        progress["next_actions"] = [
            "Log in again at https://ai01.teleapi.top/video/.",
            "Refresh TELEAPI_VIDEO_SESSION without persisting it in the repository.",
            "Resume generation from _video_state.json.",
        ]
    else:
        progress["next_actions"] = [
            "Keep exactly one generate_videos.py process running.",
            "Resume from _video_state.json after any interruption.",
            "Validate each downloaded clip before assembly.",
        ]

    _atomic_write(
        root / "PROGRESS.json",
        json.dumps(progress, ensure_ascii=False, indent=2) + "\n",
    )
    _atomic_write(root / "PROGRESS.md", _markdown(progress))
    return progress


def main() -> int:
    parser = argparse.ArgumentParser(description="Persist episode production progress.")
    parser.add_argument("--root", type=Path, default=Path("productions/609_quality_v1"))
    parser.add_argument("--updated-at")
    parser.add_argument("--blocked-reason")
    args = parser.parse_args()
    progress = sync_progress(
        args.root,
        updated_at=args.updated_at,
        blocked_reason=args.blocked_reason,
    )
    print(json.dumps(progress, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

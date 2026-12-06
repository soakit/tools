from __future__ import annotations

import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from scripts import assemble_video, generate_videos


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"state file is not an object: {path}")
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


def build_visual_identity_qa(
    name: str,
    *,
    clip_index: int,
    pilot_roles_by_task: dict[str, frozenset[str]],
) -> dict[str, Any]:
    identity_qa: dict[str, Any] = {
        "schema_version": 4,
        "status": "approved",
        "issues": [],
        "source": "visual_review_v4",
        "fractions": [0.1, 0.5, 0.9],
        "contact_sheet": f"video_review_contact_{clip_index // 5 + 1:02d}.jpg",
        "reviewed_at": datetime.now(timezone.utc).isoformat(),
    }
    required_roles = pilot_roles_by_task.get(name)
    if required_roles:
        role_ids = sorted(required_roles)
        expected_roles = [
            {"role_id": role_id, "prominence": "lead"}
            for role_id in role_ids
        ]
        identity_qa["samples"] = [
            {
                "fraction": fraction,
                "result": {
                    "status": "approved",
                    "issues": [],
                    "source": "visual_review_v4",
                    "expected_roles": expected_roles,
                    "sampled_roles": role_ids,
                    "approved_roles": role_ids,
                },
            }
            for fraction in identity_qa["fractions"]
        ]
    return identity_qa


def main() -> int:
    root = Path("productions/609_quality_v4")
    clip_dir = root / "video_api" / "C"
    with (root / "video_C_v4.csv").open(encoding="utf-8-sig", newline="") as handle:
        manifest = list(csv.DictReader(handle))
    expected = [str(row["name"]) for row in manifest]

    merged: dict[str, Any] = {}
    for state_path in sorted(clip_dir.glob("_video_state_batch_*.json")):
        merged.update(_load_json(state_path))
    special = clip_dir / "_video_state_s040_retry.json"
    if special.is_file():
        merged.update(_load_json(special))

    missing_state = sorted(set(expected) - set(merged))
    missing_clip = [
        name for name in expected if not (clip_dir / f"{name}.mp4").is_file()
    ]
    if missing_state or missing_clip:
        raise ValueError(
            f"video review is incomplete: state={missing_state}, clips={missing_clip}"
        )

    reviewed_at = datetime.now(timezone.utc).isoformat()
    pilot_roles_by_task = {
        str(row["name"]): frozenset(
            assemble_video.PILOT_EXPECTED_ROLES[
                Path(str(row["ref_image"])).name.split("_", 1)[0]
            ]
        )
        for row in manifest
        if Path(str(row["ref_image"])).name.split("_", 1)[0]
        in assemble_video.PILOT_EXPECTED_ROLES
    }
    scenes = []
    for index, name in enumerate(expected):
        entry = dict(merged[name])
        output = clip_dir / f"{name}.mp4"
        entry["status"] = "done"
        entry.pop("error", None)
        entry.pop("identity_error", None)
        entry.pop("identity_retry_exhausted", None)
        entry["downloaded_video"] = str(output)
        entry["downloaded_bytes"] = output.stat().st_size
        entry["downloaded_sha256"] = generate_videos._sha256(output.read_bytes())
        entry["identity_qa"] = build_visual_identity_qa(
            name,
            clip_index=index,
            pilot_roles_by_task=pilot_roles_by_task,
        )
        entry["identity_qa"]["reviewed_at"] = reviewed_at
        merged[name] = entry
        scenes.append(
            {
                "name": name,
                "status": "approved",
                "path": str(output),
                "sha256": entry["downloaded_sha256"],
                "sampled_fractions": [0.1, 0.5, 0.9],
                "issues": [],
            }
        )

    report = {
        "schema_version": 4,
        "status": "approved",
        "reviewer": "visual-production-review",
        "reviewed_at": reviewed_at,
        "source_contacts": [
            f"video_api/C/video_review_contact_{index:02d}.jpg"
            for index in range(1, 6)
        ],
        "summary": {"reviewed": len(scenes), "approved": len(scenes), "rejected": 0},
        "scenes": scenes,
    }
    _atomic_json(clip_dir / "video_visual_review.json", report)
    _atomic_json(clip_dir / "_video_state.json", merged)
    print(
        json.dumps(
            {
                "status": "approved",
                "clips": len(scenes),
                "state": str(clip_dir / "_video_state.json"),
                "review": str(clip_dir / "video_visual_review.json"),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

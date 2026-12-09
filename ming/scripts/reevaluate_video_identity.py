from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from scripts import generate_videos


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Re-run identity QA for already downloaded video clips."
    )
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--state-file", type=Path, required=True)
    parser.add_argument("--approved-keyframes", type=Path, required=True)
    parser.add_argument("--scene-casts", type=Path)
    parser.add_argument("--identity-manifest", type=Path)
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--shots", nargs="+")
    parser.add_argument("--max-identity-retries", type=int, default=2)
    args = parser.parse_args()

    tasks = generate_videos.load_tasks(args.manifest, args.output_dir)
    if args.shots:
        selected = set(args.shots)
        tasks = [task for task in tasks if task.name in selected]
    tasks = generate_videos._gate_approved_tasks(
        tasks,
        args.approved_keyframes,
    )
    state = generate_videos.read_state(args.state_file)
    evaluator = generate_videos._build_default_identity_evaluator(
        tasks,
        args.approved_keyframes,
        scene_casts_path=args.scene_casts,
        identity_manifest=args.identity_manifest,
        model_dir=args.model_dir,
    )
    report = []
    for task in tasks:
        entry = state.get(task.name)
        if not isinstance(entry, dict):
            raise ValueError(f"missing state entry for {task.name}")
        if not task.output.is_file():
            raise FileNotFoundError(f"downloaded clip is missing: {task.output}")
        result = evaluator(task, task.output)
        action = generate_videos.apply_identity_outcome(
            entry,
            result,
            max_identity_retries=args.max_identity_retries,
        )
        generate_videos.write_state(args.state_file, state)
        report.append(
            {
                "shot": task.name,
                "action": action,
                "status": entry.get("status"),
                "identity_status": (
                    entry.get("identity_qa", {}).get("status")
                    if isinstance(entry.get("identity_qa"), dict)
                    else None
                ),
                "issues": (
                    entry.get("identity_qa", {}).get("issues")
                    if isinstance(entry.get("identity_qa"), dict)
                    else None
                ),
            }
        )
    print(json.dumps({"shots": report}, ensure_ascii=False))
    return 0 if all(item["status"] == "done" for item in report) else 2


if __name__ == "__main__":
    raise SystemExit(main())

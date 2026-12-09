from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Sequence

from PIL import Image, UnidentifiedImageError

_IMPORT_ROOT = Path(__file__).resolve().parents[1]
if str(_IMPORT_ROOT) not in sys.path:
    sys.path.insert(0, str(_IMPORT_ROOT))

try:
    from scripts import identity_qa, keyframe_qa
except ImportError:  # Direct CLI execution.
    import identity_qa  # type: ignore[no-redef]
    import keyframe_qa  # type: ignore[no-redef]


FRAME_FRACTIONS = (0.01, 0.1, 0.25, 0.5, 0.75, 0.9, 0.99)
MAX_KEYFRAME_HAMMING_DISTANCE = 28


def _frame_similarity(frame: Path, keyframe: Path) -> dict[str, Any]:
    try:
        with Image.open(frame) as frame_source, Image.open(keyframe) as keyframe_source:
            frame_source.load()
            keyframe_source.load()
            frame_hash = keyframe_qa._difference_hash(frame_source)
            keyframe_hash = keyframe_qa._difference_hash(keyframe_source)
    except (OSError, UnidentifiedImageError, ValueError) as error:
        return {
            "distance": None,
            "status": "rejected",
            "issues": [f"keyframe_comparison_failed:{error}"],
        }
    distance = keyframe_qa._hamming_distance(frame_hash, keyframe_hash)
    issues = (
        ["keyframe_composition_drift"]
        if distance > MAX_KEYFRAME_HAMMING_DISTANCE
        else []
    )
    return {
        "distance": distance,
        "threshold": MAX_KEYFRAME_HAMMING_DISTANCE,
        "status": "review_required" if issues else "accepted",
        "issues": issues,
    }


def _is_detection_limited_identity(
    status: str,
    issues: Sequence[str],
) -> bool:
    if status != "rejected" or not issues:
        return False
    hard_markers = ("wrong_role", "extra_face", "too_many_faces")
    if any(marker in issue for issue in issues for marker in hard_markers):
        return False
    allowed_markers = (
        "missing_role",
        "role_count_mismatch",
        "role_set_mismatch",
        "role_prominence_mismatch",
    )
    return all(
        any(marker in issue for marker in allowed_markers)
        for issue in issues
    )


def evaluate_video_clip_v3(
    path: Path,
    *,
    expected: Any,
    approved_keyframe: Path,
    identity_manifest: Path,
    model_dir: Path,
    thresholds: Any,
    fractions: Sequence[float] = FRAME_FRACTIONS,
) -> dict[str, Any]:
    if not path.is_file():
        raise identity_qa.IdentityQaError(f"video clip is missing: {path}")
    video_thresholds = (
        replace(
            thresholds,
            review_detector_score=min(
                float(thresholds.review_detector_score),
                0.60,
            ),
        )
        if hasattr(thresholds, "review_detector_score")
        else thresholds
    )
    if identity_manifest.is_file():
        scene_evaluator = identity_qa.build_scene_identity_evaluator(
            identity_manifest,
            model_dir,
            video_thresholds,
            hidden_requires_review=False,
            tiling="auto",
        )
    else:
        scene_evaluator = lambda image, cast: identity_qa.evaluate_scene_image(
            image,
            cast,
            identity_manifest,
            model_dir,
            video_thresholds,
            hidden_requires_review=False,
            tiling=False,
        )
    approved_result = scene_evaluator(approved_keyframe, expected)
    frame_dir = path.parent / "identity_frames_v3"
    samples: list[dict[str, Any]] = []
    issues: list[str] = []
    status = "approved"
    for fraction in fractions:
        frame = frame_dir / f"{path.stem}_{int(fraction * 1000):04d}.png"
        identity_qa.extract_video_frame(path, fraction, frame)
        identity = identity_qa.evaluate_frame_identity(
            frame,
            expected,
            approved_keyframe,
            identity_manifest,
            model_dir,
            thresholds,
            approved_result=approved_result,
            tiling=False,
            scene_evaluator=scene_evaluator,
        )
        similarity = _frame_similarity(frame, approved_keyframe)
        sample_issues = [
            *[str(issue) for issue in identity.get("issues", [])],
            *[str(issue) for issue in similarity.get("issues", [])],
        ]
        sample_status = str(identity.get("status") or "")
        identity_issues = [
            str(issue) for issue in identity.get("issues", [])
        ]
        if _is_detection_limited_identity(
            sample_status,
            identity_issues,
        ):
            sample_status = "review_required"
        if similarity.get("status") == "rejected":
            sample_status = "rejected"
        elif (
            similarity.get("status") == "review_required"
            and sample_status != "rejected"
        ):
            sample_status = "review_required"
        if sample_status == "rejected":
            status = "rejected"
        elif sample_status in {"review_required", ""} and status != "rejected":
            status = "review_required"
        issues.extend(sample_issues)
        samples.append(
            {
                "fraction": fraction,
                "frame": str(frame),
                "status": sample_status,
                "issues": list(dict.fromkeys(sample_issues)),
                "identity": identity,
                "keyframe_similarity": similarity,
            }
        )
    return {
        "schema_version": 3,
        "status": status,
        "issues": list(dict.fromkeys(issues)),
        "fractions": list(fractions),
        "approved_keyframe": str(approved_keyframe),
        "samples": samples,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate a v3 video clip.")
    parser.add_argument("clip", type=Path)
    parser.add_argument("--approved-keyframe", type=Path, required=True)
    parser.add_argument("--identity-manifest", type=Path, required=True)
    parser.add_argument("--scene-casts", type=Path, required=True)
    parser.add_argument("--scene-id", required=True)
    parser.add_argument("--models-dir", type=Path, default=Path("tmp/identity_models"))
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    try:
        try:
            from scripts.keyframe_qa import _scene_cast_from_dict, load_scene_casts
        except ImportError:
            from keyframe_qa import _scene_cast_from_dict, load_scene_casts

        scenes = load_scene_casts(args.scene_casts)
        thresholds = identity_qa.thresholds_from_report(
            args.identity_manifest.parent / "identity_baseline_report.json"
        )
        report = evaluate_video_clip_v3(
            args.clip,
            expected=_scene_cast_from_dict(scenes[args.scene_id]),
            approved_keyframe=args.approved_keyframe,
            identity_manifest=args.identity_manifest,
            model_dir=args.models_dir,
            thresholds=thresholds,
        )
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
    except Exception as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps({"status": report["status"], "issues": report["issues"]}))
    return 0 if report["status"] == "approved" else 2


if __name__ == "__main__":
    raise SystemExit(main())

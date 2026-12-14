from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from PIL import Image

from scripts import identity_qa


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PORTRAIT_ROOT = REPOSITORY_ROOT.parents[1] / "ming-dynasty-portrait"
DEFAULT_PLAN = REPOSITORY_ROOT / "tmp" / "610_620_keyframes_plan.json"
DEFAULT_OUTPUT = REPOSITORY_ROOT / "tmp" / "610_620_keyframe_identity_audit.json"


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.part")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def _face_area(detection: identity_qa.FaceDetection) -> float:
    left, top, right, bottom = detection.bbox
    return max(0.0, right - left) * max(0.0, bottom - top)


def embed_faces(
    path: Path,
    detector: Any,
    embedder: Any,
    *,
    minimum_score: float,
    minimum_area: float,
) -> list[dict[str, Any]]:
    with Image.open(path) as source:
        image = source.convert("RGB")
    try:
        detections = identity_qa.detect_faces(
            image,
            detector,
            score_threshold=minimum_score,
            min_face_pixels=24,
            tiling=True,
        )
        output: list[dict[str, Any]] = []
        for detection in detections:
            if _face_area(detection) < minimum_area:
                continue
            aligned = identity_qa.align_face(image, detection.landmarks)
            try:
                embedding = identity_qa._sface_embedding(aligned, embedder)
            finally:
                aligned.close()
            output.append(
                {
                    "detection": detection,
                    "embedding": embedding,
                }
            )
        return output
    finally:
        image.close()


def build_canonical_embeddings(
    plan: Mapping[str, Any],
    detector: Any,
    embedder: Any,
) -> dict[tuple[str, str], Any]:
    requirements: dict[tuple[str, str], Path] = {}
    for episode in plan["episodes"]:
        root = Path(str(episode["output_root"]))
        path = root / "references" / "reference_manifest.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        for requirement in document["requirements"]:
            key = (str(requirement["role_id"]), str(requirement["stage_id"]))
            requirements[key] = Path(str(requirement["head"]))
    canonical: dict[tuple[str, str], Any] = {}
    for key, path in sorted(requirements.items()):
        faces = embed_faces(
            path,
            detector,
            embedder,
            minimum_score=0.60,
            minimum_area=16 * 16,
        )
        if not faces:
            raise ValueError(f"no canonical face detected for {key}: {path}")
        best = max(faces, key=lambda face: face["detection"].score)
        canonical[key] = best["embedding"]
    return canonical


def match_expected_cast(
    faces: Sequence[Mapping[str, Any]],
    cast: Sequence[Mapping[str, Any]],
    canonical: Mapping[tuple[str, str], Any],
) -> dict[str, Any]:
    if not cast:
        return {"status": "not_required", "issues": [], "matches": []}
    candidates: list[dict[str, Any]] = []
    for expected_index, member in enumerate(cast):
        role_id = str(member["role_id"])
        stage_id = str(member["stage_id"])
        target = canonical[(role_id, stage_id)]
        for face_index, face in enumerate(faces):
            scores = {
                other_key: identity_qa.cosine_similarity(
                    face["embedding"],
                    other_embedding,
                )
                for other_key, other_embedding in canonical.items()
            }
            target_score = float(scores[(role_id, stage_id)])
            other_scores = [
                score
                for (other_role, _), score in scores.items()
                if other_role != role_id
            ]
            margin = target_score - max(other_scores)
            candidates.append(
                {
                    "expected_index": expected_index,
                    "face_index": face_index,
                    "role_id": role_id,
                    "stage_id": stage_id,
                    "prominence": str(member.get("prominence") or ""),
                    "similarity": target_score,
                    "margin": margin,
                    "detector_score": float(face["detection"].score),
                    "bbox": list(face["detection"].bbox),
                }
            )
    candidates.sort(
        key=lambda item: (
            item["similarity"],
            item["margin"],
            item["detector_score"],
        ),
        reverse=True,
    )
    assigned_expected: set[int] = set()
    assigned_faces: set[int] = set()
    matches: list[dict[str, Any]] = []
    for candidate in candidates:
        expected_index = int(candidate["expected_index"])
        face_index = int(candidate["face_index"])
        if expected_index in assigned_expected or face_index in assigned_faces:
            continue
        assigned_expected.add(expected_index)
        assigned_faces.add(face_index)
        matches.append(candidate)
    matches.sort(key=lambda item: item["expected_index"])
    issues: list[str] = []
    missing = [
        str(cast[index]["role_id"])
        for index in range(len(cast))
        if index not in assigned_expected
    ]
    issues.extend(f"missing_role:{role_id}" for role_id in missing)
    for match in matches:
        if match["similarity"] < identity_qa.IDENTITY_THRESHOLD_FLOOR["min_cosine"]:
            issues.append(
                f"identity_below_floor:{match['role_id']}:"
                f"{match['similarity']:.4f}"
            )
        if match["margin"] < identity_qa.IDENTITY_THRESHOLD_FLOOR["min_margin"]:
            issues.append(
                f"identity_margin_low:{match['role_id']}:{match['margin']:.4f}"
            )
    status = "accepted" if not issues else "review_required"
    return {"status": status, "issues": issues, "matches": matches}


def audit(
    *,
    plan_path: Path,
    portrait_root: Path,
    output_path: Path,
) -> dict[str, Any]:
    model_dir = portrait_root / "models"
    detector = identity_qa._onnx_session(
        model_dir / str(identity_qa.YUNET["name"])
    )
    embedder = identity_qa._onnx_session(
        model_dir / str(identity_qa.SFACE["name"])
    )
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    canonical = build_canonical_embeddings(plan, detector, embedder)
    episode_reports: list[dict[str, Any]] = []
    total_accepted = 0
    total_review = 0
    total_faces = 0
    for episode in plan["episodes"]:
        root = Path(str(episode["output_root"]))
        manifest_path = root / "keyframes_candidates.csv"
        import csv

        with manifest_path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        images: list[dict[str, Any]] = []
        for row in rows:
            cast = json.loads(row.get("cast_json") or "[]")
            image_path = root / "keyframes" / f"{row['name']}.png"
            faces = embed_faces(
                image_path,
                detector,
                embedder,
                minimum_score=0.60,
                minimum_area=24 * 24,
            )
            result = match_expected_cast(faces, cast, canonical)
            total_faces += len(faces)
            if result["status"] == "accepted":
                total_accepted += 1
            else:
                total_review += 1
            images.append(
                {
                    "scene_id": row["scene_id"],
                    "name": row["name"],
                    "path": image_path.resolve().as_posix(),
                    "expected_cast": cast,
                    "face_count": len(faces),
                    **result,
                }
            )
        episode_reports.append(
            {
                "episode": int(episode["episode"]),
                "accepted": sum(
                    image["status"] == "accepted" for image in images
                ),
                "review_required": sum(
                    image["status"] == "review_required" for image in images
                ),
                "images": images,
            }
        )
    result = {
        "schema_version": 1,
        "scope": "codex-assisted local SFace evidence; not a human review",
        "thresholds": {
            "minimum_cosine": identity_qa.IDENTITY_THRESHOLD_FLOOR["min_cosine"],
            "minimum_margin": identity_qa.IDENTITY_THRESHOLD_FLOOR["min_margin"],
            "detector_score": 0.60,
            "minimum_face_area": 24 * 24,
        },
        "summary": {
            "scenes": sum(len(episode["images"]) for episode in episode_reports),
            "accepted": total_accepted,
            "review_required": total_review,
            "detected_faces": total_faces,
            "canonical_role_stages": len(canonical),
        },
        "episodes": episode_reports,
    }
    _atomic_json(output_path, result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Audit 610-620 keyframe identity with local YuNet/SFace models."
    )
    parser.add_argument("--plan", type=Path, default=DEFAULT_PLAN)
    parser.add_argument("--portrait-root", type=Path, default=DEFAULT_PORTRAIT_ROOT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    result = audit(
        plan_path=args.plan.resolve(),
        portrait_root=args.portrait_root.resolve(),
        output_path=args.output.resolve(),
    )
    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

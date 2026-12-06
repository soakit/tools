from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from collections import deque
from dataclasses import dataclass
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence, TYPE_CHECKING

import numpy as np
from PIL import Image
import imageio_ffmpeg

try:
    from scripts import portrait_assets
except ImportError:  # Direct CLI execution.
    import portrait_assets  # type: ignore[no-redef]

if TYPE_CHECKING:
    from scripts.build_609_quality_v2 import SceneCast

try:
    from scripts.assemble_video import probe_media
except ImportError:  # Direct CLI execution.
    from assemble_video import probe_media


class IdentityQaError(RuntimeError):
    pass


YUNET = {
    "name": "face_detection_yunet_2023mar.onnx",
    "url": (
        "https://media.githubusercontent.com/media/opencv/opencv_zoo/"
        "f12e12798e8314f7c074a6656816c048dcc95b7a/models/face_detection_yunet/"
        "face_detection_yunet_2023mar.onnx"
    ),
    "bytes": 232589,
    "sha256": (
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
    ),
}
SFACE = {
    "name": "face_recognition_sface_2021dec.onnx",
    "url": (
        "https://media.githubusercontent.com/media/opencv/opencv_zoo/"
        "ba91a3b91d00d76e86540d4013f944bd6b514e39/models/face_recognition_sface/"
        "face_recognition_sface_2021dec.onnx"
    ),
    "bytes": 38696353,
    "sha256": (
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"
    ),
}
IDENTITY_THRESHOLD_FLOOR = {
    "min_cosine": 0.40,
    "min_margin": 0.05,
    "detector_score": 0.85,
}
IDENTITY_REVIEW_FLOOR = {
    "min_cosine": 0.60,
    "min_margin": 0.03,
    "detector_score": 0.80,
}
EXTRA_PEOPLE_LIMITS = {
    "none": 0,
    "few": 4,
    "crowd": 20,
    "many": 10**6,
}
SFACE_REFERENCE_POINTS = np.array(
    [
        [38.2946, 51.6963],
        [73.5318, 51.5014],
        [56.0252, 71.7366],
        [41.5493, 92.3655],
        [70.7299, 92.2041],
    ],
    dtype=np.float64,
)
CANONICAL_HEAD_SPECS = {
    "yan_song": ("yan_song_elder", "elder"),
    "yan_shifan": ("yan_shifan_prime", "prime"),
    "lu_bing": ("lu_bing_prime", "prime"),
    "xia_yan": ("xia_yan_elder", "elder"),
    "zeng_xian": ("zeng_xian_prime", "prime"),
    "jiajing": ("jiajing_prime", "prime"),
    "chou_luan": ("chou_luan_prime", "prime"),
    "zhang_cong": ("zhang_cong_elder", "elder"),
}
CANONICAL_HEAD_ASSET_PATHS = {
    role_id: Path("assets") / "character_heads" / f"{role_id}_{stage_id}.png"
    for role_id, (_, stage_id) in CANONICAL_HEAD_SPECS.items()
    if role_id != "zhang_cong"
}
CANONICAL_HEAD_ASSET_DIMENSIONS = (1312, 736)
ZHANG_CONG_PINNED_SOURCE = {
    "path": Path("character_refs/zhang_cong_portrait.jpg"),
    "bytes": 30996,
    "dimensions": (350, 467),
    "sha256": "8dfb2394d27cd658446cc77e8a6bb98ca163bb6102bf0774e9778746504ddc5a",
}
DETECTOR_SIZE = (640, 640)
DETECTOR_TILE_SIZE = 768
DETECTOR_TILE_OVERLAP = 192
SFACE_INPUT_SIZE = (112, 112)
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


def pinned_source_path() -> Path:
    return portrait_assets.resolve_asset(
        ZHANG_CONG_PINNED_SOURCE["path"],
        root=REPOSITORY_ROOT,
    )


@dataclass(frozen=True)
class FaceDetection:
    bbox: tuple[float, float, float, float]
    landmarks: tuple[tuple[float, float], ...]
    score: float


@dataclass(frozen=True)
class FaceSample:
    embedding: np.ndarray
    detection: FaceDetection
    quality: float


@dataclass(frozen=True)
class IdentityThresholds:
    min_cosine: float = 0.40
    min_margin: float = 0.05
    min_face_pixels: int = 48
    detector_score: float = 0.85
    role_min_margins: Mapping[str, float] | None = None
    review_min_cosine: float = 0.60
    review_min_margin: float = 0.03
    review_detector_score: float = 0.80

    def __post_init__(self) -> None:
        floors = {
            "min_cosine": self.min_cosine,
            "min_margin": self.min_margin,
            "detector_score": self.detector_score,
        }
        for field, value in floors.items():
            floor = IDENTITY_THRESHOLD_FLOOR[field]
            if value < floor:
                raise IdentityQaError(
                    f"{field}={value} is below required fixed floor {floor}"
                )
        review_floors = {
            "review_min_cosine": (self.review_min_cosine, 0.40),
            "review_min_margin": (self.review_min_margin, 0.0),
            "review_detector_score": (self.review_detector_score, 0.60),
        }
        for field, (value, floor) in review_floors.items():
            if not math.isfinite(float(value)) or value < floor or value > 1.0:
                raise IdentityQaError(
                    f"{field}={value} is outside allowed range {floor}..1.0"
                )
        if self.role_min_margins is not None:
            if set(self.role_min_margins) != set(CANONICAL_HEAD_SPECS):
                raise IdentityQaError(
                    "role_min_margins must contain exactly all canonical roles"
                )
            margins: dict[str, float] = {}
            for role_id, value in self.role_min_margins.items():
                margin = float(value)
                if not math.isfinite(margin):
                    raise IdentityQaError(
                        f"role margin for {role_id} must be finite"
                    )
                if margin < IDENTITY_THRESHOLD_FLOOR["min_margin"]:
                    raise IdentityQaError(
                        f"role margin for {role_id}={margin} is below required "
                        f"fixed floor {IDENTITY_THRESHOLD_FLOOR['min_margin']}"
                    )
                margins[role_id] = margin
            object.__setattr__(self, "role_min_margins", margins)

    def margin_for_role(self, role_id: str) -> float:
        if role_id not in CANONICAL_HEAD_SPECS:
            raise IdentityQaError(f"unknown canonical identity {role_id}")
        if self.role_min_margins is None:
            return max(
                IDENTITY_THRESHOLD_FLOOR["min_margin"],
                self.min_margin,
            )
        return float(self.role_min_margins[role_id])


def thresholds_from_report(report_path: Path) -> IdentityThresholds:
    try:
        report = json.loads(report_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise IdentityQaError(
            f"identity threshold report cannot be decoded: {report_path}: {error}"
        ) from error
    thresholds = report.get("thresholds") if isinstance(report, dict) else None
    if not isinstance(thresholds, dict):
        raise IdentityQaError(
            f"identity threshold report has no thresholds object: {report_path}"
        )
    values: dict[str, Any] = {}
    if "min_cosine" in thresholds:
        values["min_cosine"] = thresholds["min_cosine"]
    for field in (
        "review_min_cosine",
        "review_min_margin",
        "review_detector_score",
    ):
        if field in thresholds:
            values[field] = thresholds[field]
    role_margins = thresholds.get("min_margins")
    if isinstance(role_margins, dict):
        values["role_min_margins"] = role_margins
    elif "min_margin" in thresholds:
        values["min_margin"] = thresholds["min_margin"]
    else:
        raise IdentityQaError(
            f"identity threshold report has no margin calibration: {report_path}"
        )
    try:
        return IdentityThresholds(**values)
    except (TypeError, ValueError, IdentityQaError) as error:
        raise IdentityQaError(
            f"identity threshold report is invalid: {report_path}: {error}"
        ) from error


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _verify_model(path: Path, expected_bytes: int, expected_sha256: str) -> None:
    if not path.is_file():
        raise IdentityQaError(f"required model is missing: {path}")
    actual_bytes = path.stat().st_size
    if actual_bytes != expected_bytes:
        raise IdentityQaError(
            f"model byte count mismatch for {path}: expected {expected_bytes}, got {actual_bytes}"
        )
    actual_sha256 = _file_sha256(path)
    if actual_sha256 != expected_sha256:
        raise IdentityQaError(
            f"model SHA-256 mismatch for {path}: expected {expected_sha256}, got {actual_sha256}"
        )


def _download_to_part(path: Path, url: str, part: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name = part.with_name(f".{part.name}.download")
    temporary_name.unlink(missing_ok=True)
    try:
        with urllib.request.urlopen(url) as response, temporary_name.open("wb") as handle:
            while True:
                block = response.read(1024 * 1024)
                if not block:
                    break
                handle.write(block)
            handle.flush()
            os.fsync(handle.fileno())
        if temporary_name.stat().st_size == 0:
            raise IdentityQaError(f"download produced no bytes from {url}")
        os.replace(temporary_name, part)
    except BaseException:
        temporary_name.unlink(missing_ok=True)
        raise


def ensure_model(
    path: Path,
    *,
    url: str,
    expected_bytes: int,
    expected_sha256: str,
) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.parent / f".{path.name}.part"
    try:
        if not path.exists():
            _download_to_part(path, url, part)
            _verify_model(part, expected_bytes, expected_sha256)
            os.replace(part, path)
            _verify_model(path, expected_bytes, expected_sha256)
        else:
            _verify_model(path, expected_bytes, expected_sha256)
        return {
            "path": str(path),
            "bytes": expected_bytes,
            "sha256": expected_sha256,
        }
    except BaseException as error:
        if isinstance(error, IdentityQaError):
            raise
        raise IdentityQaError(f"model download failed for {url}: {error}") from error
    finally:
        part.unlink(missing_ok=True)


def _onnx_session(path: Path) -> Any:
    try:
        import onnxruntime
    except ImportError as error:
        raise IdentityQaError("ONNX Runtime is unavailable") from error
    spec = YUNET if path.name == YUNET["name"] else SFACE
    _verify_model(path, int(spec["bytes"]), str(spec["sha256"]))
    try:
        onnxruntime.set_default_logger_severity(3)
        options = onnxruntime.SessionOptions()
        options.log_severity_level = 3
        session = onnxruntime.InferenceSession(
            str(path),
            providers=["CPUExecutionProvider"],
            sess_options=options,
        )
        if session.get_providers() != ["CPUExecutionProvider"]:
            raise IdentityQaError(
                "CPU-only provider requirement failed: "
                + ",".join(session.get_providers())
            )
        return session
    except BaseException as error:
        raise IdentityQaError(f"ONNX Runtime CPU session failed for {path}: {error}") from error


def letterbox_rgb(
    image: Image.Image,
    size: tuple[int, int] = (640, 640),
) -> tuple[np.ndarray, dict[str, float]]:
    original_width, original_height = image.size
    target_width, target_height = size
    scale = min(target_width / original_width, target_height / original_height)
    resized_width = max(1, int(round(original_width * scale)))
    resized_height = max(1, int(round(original_height * scale)))
    resized = image.convert("RGB").resize((resized_width, resized_height), Image.Resampling.BILINEAR)
    canvas = np.zeros((target_height, target_width, 3), dtype=np.uint8)
    pad_x = (target_width - resized_width) // 2
    pad_y = (target_height - resized_height) // 2
    canvas[
        pad_y : pad_y + resized_height,
        pad_x : pad_x + resized_width,
    ] = np.asarray(resized, dtype=np.uint8)
    return canvas, {
        "scale": scale,
        "pad_x": pad_x,
        "pad_y": pad_y,
        "original_width": original_width,
        "original_height": original_height,
        "resized_width": resized_width,
        "resized_height": resized_height,
    }


def restore_point(point: tuple[float, float], transform: dict[str, float]) -> tuple[float, float]:
    original_width = float(transform.get("original_width", 0.0))
    original_height = float(transform.get("original_height", 0.0))
    resized_width = float(transform.get("resized_width", 0.0))
    resized_height = float(transform.get("resized_height", 0.0))
    if (
        original_width <= 0
        or original_height <= 0
        or resized_width <= 0
        or resized_height <= 0
    ):
        scale = float(transform["scale"])
        if scale <= 0:
            raise ValueError("letterbox scale must be positive")
        scale_x = scale_y = scale
    else:
        scale_x = resized_width / original_width
        scale_y = resized_height / original_height
        if scale_x <= 0 or scale_y <= 0:
            raise ValueError("letterbox scale must be positive")
    return (
        (float(point[0]) - float(transform["pad_x"])) / scale_x,
        (float(point[1]) - float(transform["pad_y"])) / scale_y,
    )


def _clamp(value: np.ndarray, lower: float, upper: float) -> np.ndarray:
    return np.clip(value, lower, upper)


def _detections_overlap(first: FaceDetection, second: FaceDetection) -> float:
    ax1, ay1, ax2, ay2 = first.bbox
    bx1, by1, bx2, by2 = second.bbox
    intersection = max(0.0, min(ax2, bx2) - max(ax1, bx1)) * max(
        0.0, min(ay2, by2) - max(ay1, by1)
    )
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - intersection
    return intersection / union if union > 0 else 0.0


def decode_yunet(
    outputs: dict[str, np.ndarray],
    transform: dict[str, float],
    *,
    score_threshold: float,
    nms_threshold: float,
) -> list[FaceDetection]:
    candidates: list[FaceDetection] = []
    original_width = float(transform["original_width"])
    original_height = float(transform["original_height"])
    for stride in (8, 16, 32):
        cls = np.asarray(outputs[f"cls_{stride}"], dtype=np.float32).reshape(-1)
        obj = np.asarray(outputs[f"obj_{stride}"], dtype=np.float32).reshape(-1)
        boxes = np.asarray(outputs[f"bbox_{stride}"], dtype=np.float32).reshape(-1, 4)
        keypoints = np.asarray(outputs[f"kps_{stride}"], dtype=np.float32).reshape(-1, 10)
        columns = 640 // stride
        for index in np.flatnonzero((cls > 0) & (obj > 0)):
            score = math.sqrt(float(np.clip(cls[index], 0.0, 1.0)) * float(np.clip(obj[index], 0.0, 1.0)))
            if score < score_threshold:
                continue
            row, column = divmod(int(index), columns)
            offsets = boxes[index]
            center_x, center_y = restore_point(
                (
                    (column + float(offsets[0])) * stride,
                    (row + float(offsets[1])) * stride,
                ),
                transform,
            )
            width = math.exp(float(offsets[2])) * stride / float(transform["scale"])
            height = math.exp(float(offsets[3])) * stride / float(transform["scale"])
            left = center_x - width / 2.0
            top = center_y - height / 2.0
            landmarks: list[tuple[float, float]] = []
            for landmark_index in range(5):
                landmarks.append(
                    restore_point(
                        (
                            (float(keypoints[index, landmark_index * 2]) + column) * stride,
                            (float(keypoints[index, landmark_index * 2 + 1]) + row) * stride,
                        ),
                        transform,
                    )
                )
            candidates.append(
                FaceDetection(
                    (
                        max(0.0, left),
                        max(0.0, top),
                        min(original_width, left + width),
                        min(original_height, top + height),
                    ),
                    tuple(landmarks),
                    score,
                )
            )
    candidates.sort(key=lambda face: face.score, reverse=True)
    accepted: list[FaceDetection] = []
    remaining = list(candidates)
    while remaining:
        current = remaining.pop(0)
        if all(_detections_overlap(current, kept) <= nms_threshold for kept in accepted):
            accepted.append(current)
    return accepted


def _umeyama_transform(source: np.ndarray, target: np.ndarray) -> np.ndarray:
    source_mean = source.mean(axis=0)
    target_mean = target.mean(axis=0)
    source_centered = source - source_mean
    target_centered = target - target_mean
    covariance = source_centered.T @ target_centered / source.shape[0]
    left, singular_values, right = np.linalg.svd(covariance)
    diagonal = np.eye(2)
    if np.linalg.det(covariance) < 0:
        diagonal[1, 1] = -1
    rotation = (left @ diagonal @ right).T
    source_variance = np.trace(source_centered.T @ source_centered) / source.shape[0]
    scale = np.sum(singular_values) / source_variance
    transform_rotation = scale * rotation
    translation = target_mean - transform_rotation @ source_mean
    matrix = np.eye(3, dtype=np.float64)
    matrix[:2, :2] = transform_rotation
    matrix[:2, 2] = translation
    return matrix


def align_face(
    image: Image.Image,
    landmarks: tuple[tuple[float, float], ...],
) -> Image.Image:
    if len(landmarks) != 5:
        raise ValueError("YuNet alignment requires exactly five landmarks")
    source = np.asarray(landmarks, dtype=np.float64)
    transform = _umeyama_transform(source, SFACE_REFERENCE_POINTS)
    inverse = np.linalg.inv(transform)
    return image.convert("RGB").transform(
        (112, 112),
        Image.Transform.AFFINE,
        (
            inverse[0, 0],
            inverse[0, 1],
            inverse[0, 2],
            inverse[1, 0],
            inverse[1, 1],
            inverse[1, 2],
        ),
        resample=Image.Resampling.BICUBIC,
    )


def normalize_embedding(vector: np.ndarray) -> np.ndarray:
    values = np.asarray(vector, dtype=np.float32).reshape(-1)
    norm = np.linalg.norm(values)
    if not np.isfinite(norm) or norm <= 0:
        raise IdentityQaError("embedding has invalid norm")
    return values / norm


def cosine_similarity(first: np.ndarray, second: np.ndarray) -> float:
    return float(np.dot(normalize_embedding(first), normalize_embedding(second)))


def calibrate_thresholds(
    *,
    impostor_scores: list[float],
    genuine_scores: list[float],
    canonical_impostor_margins: Mapping[str, float],
) -> dict[str, Any]:
    if not canonical_impostor_margins:
        raise IdentityQaError("canonical impostor margins must not be empty")
    impostor_max = max(impostor_scores)
    genuine_min = min(genuine_scores)
    if genuine_min - impostor_max < 0.10:
        raise IdentityQaError("insufficient identity gap")
    return {
        "min_cosine": max(
            IDENTITY_THRESHOLD_FLOOR["min_cosine"],
            (impostor_max + genuine_min) / 2.0,
        ),
        "min_margins": {
            role_id: max(
                IDENTITY_THRESHOLD_FLOOR["min_margin"],
                float(margin),
            )
            for role_id, margin in canonical_impostor_margins.items()
        },
        "min_margin_source": "canonical_self_minus_best_impostor",
    }


def _best_identity_margin(embedding: np.ndarray, identities: Sequence[str], canonical: dict[str, np.ndarray]) -> float:
    scores = sorted(
        (cosine_similarity(embedding, canonical[role_id]) for role_id in identities),
        reverse=True,
    )
    return scores[0] - scores[1] if len(scores) > 1 else math.inf


def _identity_margin_against_others(
    embedding: np.ndarray,
    role_id: str,
    canonical: dict[str, np.ndarray],
) -> float:
    other_scores = [
        cosine_similarity(embedding, canonical[other_id])
        for other_id in CANONICAL_HEAD_SPECS
        if other_id != role_id
    ]
    if not other_scores:
        return math.inf
    return cosine_similarity(embedding, canonical[role_id]) - max(other_scores)


def _manifest_file_entry(
    entry: dict[str, Any],
    field: str,
    role_id: str,
    identity_dir: Path,
) -> tuple[Path, str]:
    value = entry.get(field)
    if not isinstance(value, str) or not value:
        raise IdentityQaError(f"identity manifest has no {field} for {role_id}")
    path = Path(value)
    if path.is_absolute():
        if entry.get("external_source_approved") is not True:
            raise IdentityQaError(
                f"identity manifest path is outside identity directory: {path}"
            )
        resolved = path.resolve(strict=False)
    else:
        resolved = (identity_dir / path).resolve(strict=False)
        try:
            resolved.relative_to(identity_dir)
        except ValueError:
            raise IdentityQaError(
                f"identity manifest path is outside identity directory: {value}"
            )
    if not resolved.is_file():
        raise IdentityQaError(f"identity artifact is missing for {role_id}: {resolved}")
    digest = entry.get(f"{field}_sha256")
    if not isinstance(digest, str) or len(digest) != 64:
        raise IdentityQaError(f"identity manifest has invalid {field}_sha256 for {role_id}")
    return resolved, digest


def _optimal_assignment(similarity: np.ndarray, eligible: np.ndarray) -> tuple[int, ...]:
    face_count, role_count = similarity.shape
    best_score = -math.inf
    best_assignment: tuple[int, ...] = tuple([-1] * role_count)
    used_faces: set[int] = set()
    assignment: list[int] = [-1] * role_count

    def search(role_index: int, total: float) -> None:
        nonlocal best_score, best_assignment
        if role_index == role_count:
            if total > best_score:
                best_score = total
                best_assignment = tuple(assignment)
            return
        remaining_roles = role_count - role_index
        for face_index in range(face_count):
            if face_index in used_faces or not eligible[face_index, role_index]:
                continue
            used_faces.add(face_index)
            assignment[role_index] = face_index
            search(role_index + 1, total + float(similarity[face_index, role_index]))
            assignment[role_index] = -1
            used_faces.remove(face_index)
        if face_count - len(used_faces) > remaining_roles:
            search(role_index + 1, total)

    search(0, 0.0)
    return best_assignment


def match_expected_roles(
    faces: list[FaceSample],
    expected: "SceneCast",
    canonical: dict[str, np.ndarray],
    thresholds: IdentityThresholds,
    *,
    hidden_requires_review: bool = True,
) -> dict[str, Any]:
    role_members = list(expected.members)
    role_ids = [member.role_id for member in role_members]
    valid_faces = [
        face
        for face in faces
        if face.quality >= thresholds.review_detector_score
        and (face.detection.bbox[2] - face.detection.bbox[0])
        * (face.detection.bbox[3] - face.detection.bbox[1])
        >= thresholds.min_face_pixels**2
    ]
    if expected.identity_visibility == "hidden":
        if hidden_requires_review:
            return {"status": "review_required", "issues": [], "matches": []}
        extra_limit = EXTRA_PEOPLE_LIMITS.get(expected.allowed_extra_people, 0)
        if len(valid_faces) > extra_limit:
            return {
                "status": "rejected",
                "issues": ["too_many_faces"],
                "matches": [],
            }
        return {"status": "accepted", "issues": [], "matches": []}
    duplicate_roles = sorted(
        {role_id for role_id in role_ids if role_ids.count(role_id) > 1}
    )
    if duplicate_roles:
        return {
            "status": "rejected",
            "issues": [
                f"duplicate_expected_role:{role_id}" for role_id in duplicate_roles
            ],
            "matches": [],
        }
    expected_role_ids = {member.role_id for member in role_members}
    missing_canonical = sorted(expected_role_ids - set(canonical))
    if missing_canonical:
        return {
            "status": "rejected",
            "issues": [f"missing_canonical:{role_id}" for role_id in missing_canonical],
            "matches": [],
        }
    if not valid_faces:
        if expected.identity_visibility == "required":
            return {
                "status": "rejected",
                "issues": [
                    f"missing_role:{member.role_id}" for member in role_members
                ],
                "matches": [],
            }
        if expected.identity_visibility == "partial":
            return {
                "status": "review_required",
                "issues": [
                    f"missing_role:{member.role_id}" for member in role_members
                ],
                "matches": [],
            }
        return {
            "status": "review_required",
            "issues": [],
            "matches": [],
        }
    if len(valid_faces) > EXTRA_PEOPLE_LIMITS.get(expected.allowed_extra_people, 0) + len(role_members):
        return {"status": "rejected", "issues": ["too_many_faces"], "matches": []}
    auto_cost = np.full(
        (len(valid_faces), len(role_members)),
        math.inf,
        dtype=np.float64,
    )
    review_cost = np.full_like(auto_cost, math.inf)
    similarity = np.full_like(auto_cost, -math.inf)
    identity_margins = np.full_like(auto_cost, -math.inf)
    for face_index, face in enumerate(valid_faces):
        for role_index, member in enumerate(role_members):
            score = cosine_similarity(face.embedding, canonical[member.role_id])
            margin = _identity_margin_against_others(
                face.embedding,
                member.role_id,
                canonical,
            )
            similarity[face_index, role_index] = score
            identity_margins[face_index, role_index] = margin
            if (
                face.quality >= thresholds.detector_score
                and score >= thresholds.min_cosine
                and margin >= thresholds.margin_for_role(member.role_id)
            ):
                auto_cost[face_index, role_index] = -score
            if (
                score >= thresholds.review_min_cosine
                and margin >= thresholds.review_min_margin
            ):
                review_cost[face_index, role_index] = -score

    auto_assignment = _optimal_assignment(
        similarity,
        np.isfinite(auto_cost),
    )
    review_assignment = _optimal_assignment(
        similarity,
        np.isfinite(review_cost),
    )
    near_assignment = _optimal_assignment(
        similarity,
        np.ones_like(similarity, dtype=bool),
    )
    near_matches: list[dict[str, Any]] = []
    near_missing: list[str] = []
    for role_index, face_index in enumerate(near_assignment):
        member = role_members[role_index]
        if face_index < 0 or face_index >= len(valid_faces):
            near_missing.append(member.role_id)
            continue
        near_matches.append(
            {
                "role_id": member.role_id,
                "prominence": member.prominence,
                "face_index": face_index,
                "similarity": float(similarity[face_index, role_index]),
                "margin": float(identity_margins[face_index, role_index]),
                "detector_score": float(valid_faces[face_index].quality),
            }
        )
    auto_roles = {
        role_members[role_index].role_id
        for role_index, face_index in enumerate(auto_assignment)
        if 0 <= face_index < len(valid_faces)
    }
    review_missing = [
        member.role_id
        for role_index, member in enumerate(role_members)
        if not (0 <= review_assignment[role_index] < len(valid_faces))
    ]
    review_missing_leads = [
        member.role_id
        for role_index, member in enumerate(role_members)
        if member.prominence == "lead"
        and not (0 <= review_assignment[role_index] < len(valid_faces))
    ]
    if expected.identity_visibility == "required" and review_missing:
        return {
            "status": "rejected",
            "issues": [f"missing_role:{role_id}" for role_id in review_missing],
            "matches": [],
            "near_matches": near_matches,
            "near_missing": near_missing,
        }
    if expected.identity_visibility == "partial" and review_missing_leads:
        return {
            "status": "rejected",
            "issues": [f"missing_role:{role_id}" for role_id in review_missing_leads],
            "matches": [],
            "near_matches": near_matches,
            "near_missing": near_missing,
        }

    matches: list[dict[str, Any]] = []
    for role_index, face_index in enumerate(review_assignment):
        if face_index < 0 or face_index >= len(valid_faces):
            continue
        member = role_members[role_index]
        match = {
            "role_id": member.role_id,
            "prominence": member.prominence,
            "face_index": face_index,
            "similarity": float(similarity[face_index, role_index]),
            "margin": float(identity_margins[face_index, role_index]),
            "detector_score": float(valid_faces[face_index].quality),
        }
        if member.role_id not in auto_roles:
            match["review_required"] = True
        matches.append(match)

    issues: list[str] = []
    if expected.identity_visibility == "required":
        status = "accepted" if all(
            match["role_id"] in auto_roles for match in matches
        ) else "review_required"
    elif expected.identity_visibility == "partial":
        issues.extend(f"missing_role:{role_id}" for role_id in review_missing)
        if issues:
            status = "review_required"
        elif all(match["role_id"] in auto_roles for match in matches):
            status = "accepted"
        else:
            status = "review_required"
    else:
        issues.extend(f"missing_role:{role_id}" for role_id in review_missing)
        if issues or any(
            match["role_id"] not in auto_roles for match in matches
        ):
            status = "review_required"
        else:
            status = "accepted"
    return {
        "status": status,
        "issues": issues,
        "matches": matches,
        "near_matches": near_matches,
        "near_missing": near_missing,
    }


def _detect_and_align(
    image: Image.Image,
    session: Any,
    role_id: str,
    thresholds: IdentityThresholds,
    require_single_face: bool = False,
) -> tuple[FaceDetection, dict[str, float]]:
    canvas, transform = letterbox_rgb(image, DETECTOR_SIZE)
    input_name = session.get_inputs()[0].name
    raw_outputs = session.run(
        None,
        {input_name: np.transpose(canvas.astype(np.float32), (2, 0, 1))[None, ...]},
    )
    output_names = [output.name for output in session.get_outputs()]
    detections = decode_yunet(
        dict(zip(output_names, raw_outputs, strict=True)),
        transform,
        score_threshold=thresholds.detector_score,
        nms_threshold=0.3,
    )
    candidate_detections: list[FaceDetection] = []
    for detection in detections:
        width = detection.bbox[2] - detection.bbox[0]
        height = detection.bbox[3] - detection.bbox[1]
        if width * height < thresholds.min_face_pixels**2:
            continue
        expand_x = width * 0.20
        expand_y = height * 0.20
        bounds = (
            detection.bbox[0] - expand_x,
            detection.bbox[1] - expand_y,
            detection.bbox[2] + expand_x,
            detection.bbox[3] + expand_y,
        )
        if all(
            bounds[0] <= point[0] <= bounds[2] and bounds[1] <= point[1] <= bounds[3]
            for point in detection.landmarks
        ):
            candidate_detections.append(detection)
    if not candidate_detections:
        raise IdentityQaError(f"YuNet found no qualifying face for {role_id}")
    if require_single_face and len(candidate_detections) != 1:
        raise IdentityQaError(
            f"YuNet found {len(candidate_detections)} qualifying faces for {role_id}; "
            "one qualifying face required"
        )
    if require_single_face:
        detection = candidate_detections[0]
    else:
        detection = max(candidate_detections, key=_detection_bbox_area)
    return detection, transform


def _detection_bbox_area(detection: FaceDetection) -> float:
    return float(
        (detection.bbox[2] - detection.bbox[0])
        * (detection.bbox[3] - detection.bbox[1])
    )


def _tile_starts(length: int, size: int, overlap: int) -> list[int]:
    if length <= size:
        return [0]
    stride = size - overlap
    starts = list(range(0, length - size + 1, stride))
    final = length - size
    if starts[-1] != final:
        starts.append(final)
    return starts


def _detect_faces_in_region(
    image: Image.Image,
    region: tuple[int, int, int, int],
    session: Any,
    *,
    score_threshold: float,
    min_face_pixels: int,
) -> list[FaceDetection]:
    left, top, right, bottom = region
    crop = image.crop(region)
    try:
        canvas, transform = letterbox_rgb(crop, DETECTOR_SIZE)
        input_name = session.get_inputs()[0].name
        raw_outputs = session.run(
            None,
            {
                input_name: np.transpose(
                    canvas.astype(np.float32),
                    (2, 0, 1),
                )[None, ...]
            },
        )
        output_names = [output.name for output in session.get_outputs()]
        detections = decode_yunet(
            dict(zip(output_names, raw_outputs, strict=True)),
            transform,
            score_threshold=score_threshold,
            nms_threshold=0.3,
        )
    finally:
        crop.close()

    mapped: list[FaceDetection] = []
    for detection in detections:
        width = detection.bbox[2] - detection.bbox[0]
        height = detection.bbox[3] - detection.bbox[1]
        if width * height < min_face_pixels**2:
            continue
        bounds = (
            detection.bbox[0] - width * 0.20,
            detection.bbox[1] - height * 0.20,
            detection.bbox[2] + width * 0.20,
            detection.bbox[3] + height * 0.20,
        )
        if not all(
            bounds[0] <= point[0] <= bounds[2]
            and bounds[1] <= point[1] <= bounds[3]
            for point in detection.landmarks
        ):
            continue
        mapped.append(
            FaceDetection(
                bbox=(
                    detection.bbox[0] + left,
                    detection.bbox[1] + top,
                    detection.bbox[2] + left,
                    detection.bbox[3] + top,
                ),
                landmarks=tuple(
                    (point[0] + left, point[1] + top)
                    for point in detection.landmarks
                ),
                score=detection.score,
            )
        )
    return mapped


def merge_face_detections(
    primary: Sequence[FaceDetection],
    secondary: Sequence[FaceDetection],
) -> list[FaceDetection]:
    merged = list(primary)
    candidates = sorted(
        secondary,
        key=lambda detection: (
            _detection_bbox_area(detection),
            detection.score,
        ),
        reverse=True,
    )
    for candidate in candidates:
        if all(
            _detections_overlap(candidate, existing) <= 0.35
            for existing in merged
        ):
            merged.append(candidate)
    return sorted(
        merged,
        key=lambda detection: (
            detection.bbox[0],
            detection.bbox[1],
        ),
    )


def detect_faces(
    image: Image.Image,
    session: Any,
    *,
    score_threshold: float,
    min_face_pixels: int,
    tiling: bool | str = True,
) -> list[FaceDetection]:
    full_region = (0, 0, image.width, image.height)
    primary = _detect_faces_in_region(
        image,
        full_region,
        session,
        score_threshold=score_threshold,
        min_face_pixels=min_face_pixels,
    )
    if tiling is False or (tiling == "auto" and primary):
        return primary
    tiled: list[FaceDetection] = []
    for top in _tile_starts(
        image.height,
        DETECTOR_TILE_SIZE,
        DETECTOR_TILE_OVERLAP,
    ):
        for left in _tile_starts(
            image.width,
            DETECTOR_TILE_SIZE,
            DETECTOR_TILE_OVERLAP,
        ):
            region = (
                left,
                top,
                min(image.width, left + DETECTOR_TILE_SIZE),
                min(image.height, top + DETECTOR_TILE_SIZE),
            )
            tiled.extend(
                _detect_faces_in_region(
                    image,
                    region,
                    session,
                    score_threshold=score_threshold,
                    min_face_pixels=min_face_pixels,
                )
            )
    return merge_face_detections(primary, tiled)


def _sface_embedding(image: Image.Image, session: Any) -> np.ndarray:
    if image.size != SFACE_INPUT_SIZE:
        raise IdentityQaError(
            f"SFace input must be 112x112, got {image.width}x{image.height}"
        )
    array = np.asarray(image.convert("RGB"), dtype=np.float32)[:, :, ::-1]
    blob = np.transpose(array, (2, 0, 1))[None, ...]
    input_name = session.get_inputs()[0].name
    output = session.run(None, {input_name: blob})[0].reshape(-1)
    return normalize_embedding(output)


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _valid_iso_timestamp(value: Any) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.utcoffset() is not None


def approve_zhang_cong_head(
    head: Path,
    approval: Path,
    *,
    operator: str,
    reason: str,
    approved_at: str | None = None,
) -> dict[str, Any]:
    operator = str(operator).strip()
    reason = str(reason).strip()
    approved_at = approved_at or datetime.now(timezone.utc).isoformat()
    if not operator:
        raise IdentityQaError("Zhang Cong approval operator is required")
    if not reason:
        raise IdentityQaError("Zhang Cong approval reason is required")
    if not _valid_iso_timestamp(approved_at):
        raise IdentityQaError(
            "Zhang Cong approval approved_at must include a timezone (ISO-8601)"
        )
    if not head.is_file():
        raise IdentityQaError(f"Zhang Cong generated head is missing: {head}")
    try:
        with Image.open(head) as image:
            image.load()
            size = image.size
    except BaseException as error:
        raise IdentityQaError(
            f"Zhang Cong generated head cannot be decoded: {error}"
        ) from error
    if size != CANONICAL_HEAD_ASSET_DIMENSIONS:
        raise IdentityQaError(
            "unexpected Zhang Cong generated head dimensions: "
            f"expected {CANONICAL_HEAD_ASSET_DIMENSIONS}, got {size}"
        )
    entry = {
        "schema_version": 1,
        "role_id": "zhang_cong",
        "source_portrait": ZHANG_CONG_PINNED_SOURCE["path"].as_posix(),
        "source_portrait_sha256": ZHANG_CONG_PINNED_SOURCE["sha256"],
        "canonical_head_sha256": _file_sha256(head),
        "canonical_head_dimensions": list(CANONICAL_HEAD_ASSET_DIMENSIONS),
        "operator": operator,
        "reason": reason,
        "approved_at": approved_at,
    }
    _atomic_json(approval, entry)
    return entry


def _read_zhang_cong_approval(approval: Path, head: Path) -> dict[str, Any]:
    try:
        value = json.loads(approval.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise IdentityQaError(
            f"Zhang Cong approval cannot be decoded: {approval}: {error}"
        ) from error
    if not isinstance(value, dict):
        raise IdentityQaError("Zhang Cong approval must be a JSON object")
    if value.get("schema_version") != 1 or value.get("role_id") != "zhang_cong":
        raise IdentityQaError("Zhang Cong approval has invalid schema or role")
    if value.get("source_portrait") != ZHANG_CONG_PINNED_SOURCE["path"].as_posix():
        raise IdentityQaError("Zhang Cong approval has unexpected source portrait")
    if value.get("source_portrait_sha256") != ZHANG_CONG_PINNED_SOURCE["sha256"]:
        raise IdentityQaError("Zhang Cong approval source SHA-256 is invalid")
    if value.get("canonical_head_dimensions") != list(
        CANONICAL_HEAD_ASSET_DIMENSIONS
    ):
        raise IdentityQaError("Zhang Cong approval dimensions are invalid")
    if not str(value.get("operator") or "").strip():
        raise IdentityQaError("Zhang Cong approval operator is required")
    if not str(value.get("reason") or "").strip():
        raise IdentityQaError("Zhang Cong approval reason is required")
    if not _valid_iso_timestamp(value.get("approved_at")):
        raise IdentityQaError(
            "Zhang Cong approval approved_at must include a timezone (ISO-8601)"
        )
    current_digest = _file_sha256(head)
    if value.get("canonical_head_sha256") != current_digest:
        raise IdentityQaError(
            "Zhang Cong approval SHA-256 mismatch: "
            f"expected {value.get('canonical_head_sha256')}, got {current_digest}"
        )
    return value


def _atomic_png(source: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        source.save(temporary, format="PNG")
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _read_source_manifest(
    source_manifest: Path,
    output_identity_dir: Path,
) -> dict[str, Path]:
    with source_manifest.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"name", "ref_image"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise IdentityQaError(
                "source manifest must have name and ref_image: "
                + str(source_manifest)
            )
        rows = list(reader)
    result: dict[str, Path] = {}
    for role_id, (source_name, _) in CANONICAL_HEAD_SPECS.items():
        matching = [row for row in rows if row.get("name") == source_name]
        if len(matching) != 1:
            raise IdentityQaError(
                f"expected exactly one source row for {role_id}, found {len(matching)}"
            )
        value = Path(matching[0]["ref_image"])
        declared_digest = matching[0].get("source_portrait_sha256")
        if declared_digest is not None and (
            not isinstance(declared_digest, str) or len(declared_digest) != 64
        ):
            raise IdentityQaError(f"source manifest has invalid hash for {role_id}")
        if role_id == "zhang_cong":
            if not value.is_absolute() and value != ZHANG_CONG_PINNED_SOURCE["path"]:
                raise IdentityQaError(
                    f"unexpected Zhang Cong source portrait: {value}"
                )
            if value.is_absolute() and value != (
                REPOSITORY_ROOT / ZHANG_CONG_PINNED_SOURCE["path"]
            ).resolve(strict=False):
                raise IdentityQaError(
                    f"unexpected Zhang Cong source portrait: {value}"
                )
        if not value.is_absolute():
            candidates = []
            if value != Path(""):
                candidates.extend(
                    [
                        source_manifest.parent / value,
                        REPOSITORY_ROOT / value,
                        output_identity_dir / value,
                    ]
                )
            fallback_path = CANONICAL_HEAD_ASSET_PATHS.get(role_id)
            if fallback_path is not None:
                fallback = REPOSITORY_ROOT / fallback_path
                if fallback.is_file():
                    candidates.append(fallback)
            existing = next((path for path in candidates if path.is_file()), None)
            if existing is None:
                raise IdentityQaError(f"canonical head is missing for {role_id}: {value}")
            value = existing
        actual_digest = _file_sha256(value)
        if declared_digest is not None and actual_digest != declared_digest:
            raise IdentityQaError(
                f"declared SHA-256 mismatch for {role_id}: expected {declared_digest}, "
                f"got {actual_digest}"
            )
        expected_dimensions = (
            ZHANG_CONG_PINNED_SOURCE["dimensions"]
            if role_id == "zhang_cong"
            else CANONICAL_HEAD_ASSET_DIMENSIONS
        )
        with Image.open(value) as portrait:
            if portrait.size != expected_dimensions:
                raise IdentityQaError(
                    f"unexpected canonical dimensions for {role_id}: "
                    f"expected {expected_dimensions}, got {portrait.size}"
                )
        if role_id == "zhang_cong":
            if value.stat().st_size != ZHANG_CONG_PINNED_SOURCE["bytes"]:
                raise IdentityQaError(
                    "Zhang Cong source portrait byte count mismatch: "
                    f"expected {ZHANG_CONG_PINNED_SOURCE['bytes']}, got {value.stat().st_size}"
                )
            if actual_digest != ZHANG_CONG_PINNED_SOURCE["sha256"]:
                raise IdentityQaError(
                    "Zhang Cong fixed SHA-256 mismatch: "
                    f"expected {ZHANG_CONG_PINNED_SOURCE['sha256']}, got {actual_digest}"
                )
        result[role_id] = value
    return result


def build_identity_baseline(
    source_manifest: Path,
    model_dir: Path,
    output_dir: Path,
    *,
    zhang_cong_head: Path | None = None,
    zhang_cong_approval: Path | None = None,
) -> dict[str, Any]:
    ensure_model(
        model_dir / YUNET["name"],
        url=str(YUNET["url"]),
        expected_bytes=int(YUNET["bytes"]),
        expected_sha256=str(YUNET["sha256"]),
    )
    ensure_model(
        model_dir / SFACE["name"],
        url=str(SFACE["url"]),
        expected_bytes=int(SFACE["bytes"]),
        expected_sha256=str(SFACE["sha256"]),
    )
    sources = _read_source_manifest(source_manifest, output_dir)
    if zhang_cong_head is None or zhang_cong_approval is None:
        raise IdentityQaError(
            "identity baseline requires an approved generated canonical head "
            "for Zhang Cong; the historical portrait cannot be used as canonical"
        )
    canonical_sources = dict(sources)
    if not zhang_cong_head.is_file():
        raise IdentityQaError(
            f"Zhang Cong generated head is missing: {zhang_cong_head}"
        )
    approval = _read_zhang_cong_approval(
        zhang_cong_approval,
        zhang_cong_head,
    )
    canonical_sources["zhang_cong"] = zhang_cong_head
    zhang_approved_at = str(approval["approved_at"])
    canonical_heads = output_dir / "canonical_heads"
    canonical_heads.mkdir(parents=True, exist_ok=True)
    source_portraits = output_dir / "source_portraits"
    source_portraits.mkdir(parents=True, exist_ok=True)
    source_hashes: dict[str, str] = {}
    head_hashes: dict[str, str] = {}
    source_paths: dict[str, Path] = {}
    head_images: dict[str, Image.Image] = {}
    detections: dict[str, FaceDetection] = {}
    transforms: dict[str, dict[str, float]] = {}
    crop_paths: dict[str, Path] = {}
    crop_hashes: dict[str, str] = {}
    try:
        for role_id, source in sources.items():
            if not source.is_file():
                raise IdentityQaError(f"source portrait is missing for {role_id}: {source}")
            source_hashes[role_id] = _file_sha256(source)
            source_size = (
                ZHANG_CONG_PINNED_SOURCE["dimensions"]
                if role_id == "zhang_cong"
                else CANONICAL_HEAD_ASSET_DIMENSIONS
            )
            try:
                with Image.open(source) as source_image:
                    source_image.load()
                    if source_image.size != source_size:
                        raise IdentityQaError(
                            f"unexpected source portrait dimensions for {role_id}: "
                            f"expected {source_size}, got {source_image.size}"
                        )
                canonical_source = canonical_sources[role_id]
                if not canonical_source.is_file():
                    raise IdentityQaError(
                        f"canonical head is missing for {role_id}: {canonical_source}"
                    )
                image = Image.open(canonical_source)
                image.load()
            except BaseException as error:
                if isinstance(error, IdentityQaError):
                    raise
                raise IdentityQaError(
                    f"canonical head cannot be decoded for {role_id}: {error}"
                ) from error
            if image.size != CANONICAL_HEAD_ASSET_DIMENSIONS:
                image.close()
                raise IdentityQaError(
                    f"unexpected canonical dimensions for {role_id}: "
                    f"expected {CANONICAL_HEAD_ASSET_DIMENSIONS}, got {image.size}"
                )
            head_hashes[role_id] = _file_sha256(canonical_source)
            head_images[role_id] = image.copy()
            image.close()
            local_head = (
                canonical_heads
                / f"{role_id}{canonical_source.suffix.lower()}"
            )
            shutil.copyfile(canonical_source, local_head)
            if source.resolve(strict=False) == canonical_source.resolve(
                strict=False
            ):
                source_paths[role_id] = local_head
            else:
                local_source = (
                    source_portraits
                    / f"{role_id}{source.suffix.lower()}"
                )
                shutil.copyfile(source, local_source)
                source_paths[role_id] = local_source
        detection_session = _onnx_session(model_dir / YUNET["name"])
        embedding_session = _onnx_session(model_dir / SFACE["name"])
        output_dir.mkdir(parents=True, exist_ok=True)
        face_crops = output_dir / "face_crops"
        face_crops.mkdir(parents=True, exist_ok=True)
        embeddings: dict[str, np.ndarray] = {}
        crop_embeddings: dict[str, np.ndarray] = {}
        for role_id, image in head_images.items():
            detection, transform = _detect_and_align(
                image,
                detection_session,
                role_id,
                IdentityThresholds(),
                require_single_face=True,
            )
            detections[role_id] = detection
            transforms[role_id] = transform
            aligned = align_face(image, detection.landmarks)
            crop_path = face_crops / f"{role_id}.png"
            _atomic_png(aligned, crop_path)
            crop_paths[role_id] = crop_path
            crop_hashes[role_id] = _file_sha256(crop_path)
            embeddings[role_id] = _sface_embedding(aligned, embedding_session)
            with Image.open(crop_path) as persisted_crop:
                crop_embeddings[role_id] = _sface_embedding(
                    persisted_crop,
                    embedding_session,
                )
            if not np.allclose(
                embeddings[role_id],
                crop_embeddings[role_id],
                rtol=1e-5,
                atol=1e-6,
            ):
                raise IdentityQaError(
                    f"persisted face crop embedding mismatch for {role_id}"
                )
            aligned.close()
        role_ids = list(CANONICAL_HEAD_SPECS)
        matrix = [
            [cosine_similarity(embeddings[first], embeddings[second]) for second in role_ids]
            for first in role_ids
        ]
        genuine_scores = [matrix[index][index] for index in range(len(role_ids))]
        impostor_scores = [
            matrix[first][second]
            for first in range(len(role_ids))
            for second in range(len(role_ids))
            if first != second
        ]
        canonical_impostor_margins = {
            role_id: matrix[index][index]
            - max(
                matrix[index][other]
                for other in range(len(role_ids))
                if other != index
            )
            for index, role_id in enumerate(role_ids)
        }
        thresholds = calibrate_thresholds(
            impostor_scores=impostor_scores,
            genuine_scores=genuine_scores,
            canonical_impostor_margins=canonical_impostor_margins,
        )
        if any(score < thresholds["min_cosine"] for score in genuine_scores):
            raise IdentityQaError("canonical self-similarity is below the calibrated threshold")
        for margin in canonical_impostor_margins.values():
            if margin <= 0:
                raise IdentityQaError("canonical impostor similarity exceeds self-similarity")
        manifest_entries: list[dict[str, Any]] = []
        for role_id in role_ids:
            source_status = (
                "historical_portrait"
                if role_id == "zhang_cong"
                else "existing_stylized_head"
            )
            canonical_path = canonical_heads / (
                f"{role_id}{canonical_sources[role_id].suffix.lower()}"
            )
            manifest_entries.append(
                {
                    "role_id": role_id,
                    "display_name": role_id,
                    "stage_id": CANONICAL_HEAD_SPECS[role_id][1],
                    "source_status": source_status,
                    "source_portrait": os.path.relpath(
                        source_paths[role_id].resolve(strict=False),
                        output_dir.resolve(strict=False),
                    ).replace(os.sep, "/"),
                    "source_sha256": source_hashes[role_id],
                    "source_portrait_sha256": source_hashes[role_id],
                    "canonical_head": os.path.relpath(
                        canonical_path.resolve(strict=False),
                        output_dir.resolve(strict=False),
                    ).replace(os.sep, "/"),
                    "canonical_head_sha256": head_hashes[role_id],
                    "face_crop": str(crop_paths[role_id].relative_to(output_dir)),
                    "face_crop_sha256": crop_hashes[role_id],
                    "approved_at": (
                        zhang_approved_at if role_id == "zhang_cong" else None
                    ),
                }
            )
        manifest_value = {"schema_version": 1, "roles": manifest_entries}
        pairwise_value = {
            "schema_version": 1,
            "roles": role_ids,
            "matrix": matrix,
            "thresholds": thresholds,
        }
        _atomic_json(output_dir / "identity_manifest.json", manifest_value)
        _atomic_json(output_dir / "pairwise_similarity.json", pairwise_value)
        report = {
            "schema_version": 1,
            "status": "complete",
            "onnxruntime_version": _onnxruntime_version(),
            "models": [YUNET, SFACE],
            "output_dimensions": [128],
            "zhang_cong": {
                "source_status": "historical_portrait",
                "approved_at": zhang_approved_at,
                "source_portrait_sha256": source_hashes["zhang_cong"],
                "canonical_head_sha256": head_hashes["zhang_cong"],
            },
            "thresholds": thresholds,
            "roles": [
                {
                    "role_id": role_id,
                    "detection_score": detections[role_id].score,
                    "bbox": list(detections[role_id].bbox),
                    "embedding_dimension": int(embeddings[role_id].shape[0]),
                }
                for role_id in role_ids
            ],
        }
        _atomic_json(output_dir / "identity_baseline_report.json", report)
        return report
    finally:
        for image in head_images.values():
            image.close()


def _onnxruntime_version() -> str:
    import onnxruntime

    return onnxruntime.__version__


def _read_identity_manifest(
    identity_manifest: Path,
    *,
    model_dir: Path,
    require_zhang_approval: bool = True,
) -> tuple[dict[str, dict[str, Any]], dict[str, np.ndarray]]:
    identity_dir = identity_manifest.resolve(strict=True).parent
    try:
        value = json.loads(identity_manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise IdentityQaError(
            f"identity manifest cannot be decoded: {identity_manifest}: {error}"
        ) from error
    entries = value.get("roles") if isinstance(value, dict) else None
    if not isinstance(entries, list):
        raise IdentityQaError(f"identity manifest has no role entries: {identity_manifest}")
    if len(entries) != len(CANONICAL_HEAD_SPECS):
        raise IdentityQaError(
            "identity manifest must have exactly 8 role entries: "
            f"found {len(entries)} in {identity_manifest}"
        )
    canonical: dict[str, np.ndarray] = {}
    seen_roles: set[str] = set()
    validated_crops: list[tuple[str, Path]] = []
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("role_id"), str):
            raise IdentityQaError(f"invalid identity manifest entry in {identity_manifest}")
        role_id = str(entry["role_id"])
        if role_id in seen_roles:
            raise IdentityQaError(f"identity manifest has duplicate role {role_id}")
        seen_roles.add(role_id)
        if role_id not in CANONICAL_HEAD_SPECS:
            raise IdentityQaError(f"unknown canonical identity {role_id}")
        source_path, source_digest = _manifest_file_entry(
            entry,
            "source_portrait",
            role_id,
            identity_dir,
        )
        head_path, head_digest = _manifest_file_entry(
            entry,
            "canonical_head",
            role_id,
            identity_dir,
        )
        crop_path, crop_digest = _manifest_file_entry(
            entry,
            "face_crop",
            role_id,
            identity_dir,
        )
        for label, path, digest in (
            ("source portrait", source_path, source_digest),
            ("canonical head", head_path, head_digest),
            ("face crop", crop_path, crop_digest),
        ):
            actual_digest = _file_sha256(path)
            if actual_digest != digest:
                raise IdentityQaError(
                    f"{label} SHA-256 mismatch for {role_id}: expected {digest}, got {actual_digest}"
                )
        expected_source_size = (
            ZHANG_CONG_PINNED_SOURCE["dimensions"]
            if role_id == "zhang_cong"
            else CANONICAL_HEAD_ASSET_DIMENSIONS
        )
        with Image.open(source_path) as source_image:
            if source_image.size != expected_source_size:
                raise IdentityQaError(
                    f"unexpected source portrait dimensions for {role_id}: "
                    f"expected {expected_source_size}, got {source_image.size}"
                )
        expected_head_size = CANONICAL_HEAD_ASSET_DIMENSIONS
        with Image.open(head_path) as head_image:
            if head_image.size != expected_head_size:
                raise IdentityQaError(
                    f"unexpected canonical head dimensions for {role_id}: "
                    f"expected {expected_head_size}, got {head_image.size}"
                )
        if (
            role_id == "zhang_cong"
            and source_digest != ZHANG_CONG_PINNED_SOURCE["sha256"]
        ):
            raise IdentityQaError(
                "Zhang Cong source portrait SHA-256 mismatch: "
                f"expected {ZHANG_CONG_PINNED_SOURCE['sha256']}, got {source_digest}"
            )
        with Image.open(crop_path) as crop_image:
            if crop_image.size != (112, 112):
                raise IdentityQaError(
                    f"face crop dimensions for {role_id}: expected 112x112, "
                    f"got {crop_image.size[0]}x{crop_image.size[1]}"
                )
        validated_crops.append((role_id, crop_path))
    session = _onnx_session(model_dir / SFACE["name"])
    for role_id, crop_path in validated_crops:
        with Image.open(crop_path) as crop_image:
            canonical[role_id] = _sface_embedding(crop_image, session)
    if set(canonical) != set(CANONICAL_HEAD_SPECS):
        raise IdentityQaError("identity manifest does not contain all canonical roles")
    entries_by_role = {str(entry["role_id"]): entry for entry in entries}
    zhang = entries_by_role["zhang_cong"]
    if require_zhang_approval:
        if zhang.get("approved_at") is None:
            raise IdentityQaError("Zhang Cong canonical head is pending approval")
        if (
            zhang.get("source_status") != "historical_portrait"
            or not _valid_iso_timestamp(zhang.get("approved_at"))
        ):
            raise IdentityQaError("Zhang Cong canonical head is not approved")
    return {role_id: entries_by_role[role_id] for role_id in CANONICAL_HEAD_SPECS}, canonical


def _read_identity_entries(identity_manifest: Path) -> dict[str, dict[str, Any]]:
    """Read manifest metadata so approval can gate detection before model work."""
    try:
        value = json.loads(identity_manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise IdentityQaError(
            f"identity manifest cannot be decoded: {identity_manifest}: {error}"
        ) from error
    entries = value.get("roles") if isinstance(value, dict) else None
    if not isinstance(entries, list) or len(entries) != len(CANONICAL_HEAD_SPECS):
        found = len(entries) if isinstance(entries, list) else "invalid"
        raise IdentityQaError(
            "identity manifest must have exactly 8 role entries: "
            f"found {found} in {identity_manifest}"
        )
    entries_by_role: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("role_id"), str):
            raise IdentityQaError(
                f"invalid identity manifest entry in {identity_manifest}"
            )
        role_id = str(entry["role_id"])
        if role_id in entries_by_role:
            raise IdentityQaError(f"identity manifest has duplicate role {role_id}")
        if role_id not in CANONICAL_HEAD_SPECS:
            raise IdentityQaError(f"unknown canonical identity {role_id}")
        entries_by_role[role_id] = entry
    if set(entries_by_role) != set(CANONICAL_HEAD_SPECS):
        raise IdentityQaError("identity manifest does not contain all canonical roles")
    return entries_by_role


def _require_zhang_approved(
    entries_by_role: dict[str, dict[str, Any]],
) -> None:
    zhang = entries_by_role["zhang_cong"]
    if zhang.get("approved_at") is None:
        raise IdentityQaError("Zhang Cong canonical head is pending approval")
    if (
        zhang.get("source_status") != "historical_portrait"
        or not _valid_iso_timestamp(zhang.get("approved_at"))
    ):
        raise IdentityQaError("Zhang Cong canonical head is not approved")


def _evaluate_scene_image_preloaded(
    image: Path,
    expected: "SceneCast",
    canonical: dict[str, np.ndarray],
    detection_session: Any,
    embedding_session: Any,
    thresholds: IdentityThresholds,
    *,
    hidden_requires_review: bool = True,
    tiling: bool = True,
) -> dict[str, Any]:
    if (
        expected.identity_visibility == "hidden"
        and hidden_requires_review
    ):
        return {"status": "review_required", "issues": [], "matches": []}
    source = Image.open(image)
    try:
        source.load()
        detections = detect_faces(
            source,
            detection_session,
            score_threshold=min(
                thresholds.detector_score,
                thresholds.review_detector_score,
            ),
            min_face_pixels=thresholds.min_face_pixels,
            tiling=tiling,
        )
        faces: list[FaceSample] = []
        for detection in detections:
            width = detection.bbox[2] - detection.bbox[0]
            height = detection.bbox[3] - detection.bbox[1]
            if (
                detection.score < thresholds.review_detector_score
                or width * height < thresholds.min_face_pixels**2
            ):
                continue
            bounds = (
                detection.bbox[0] - width * 0.20,
                detection.bbox[1] - height * 0.20,
                detection.bbox[2] + width * 0.20,
                detection.bbox[3] + height * 0.20,
            )
            if not all(
                bounds[0] <= point[0] <= bounds[2]
                and bounds[1] <= point[1] <= bounds[3]
                for point in detection.landmarks
            ):
                continue
            aligned = align_face(source, detection.landmarks)
            faces.append(
                FaceSample(
                    _sface_embedding(aligned, embedding_session),
                    detection,
                    detection.score,
                )
            )
            aligned.close()
        return match_expected_roles(
            faces,
            expected,
            canonical,
            thresholds,
            hidden_requires_review=hidden_requires_review,
        )
    finally:
        source.close()


def build_scene_identity_evaluator(
    identity_manifest: Path,
    model_dir: Path,
    thresholds: IdentityThresholds,
    *,
    hidden_requires_review: bool = True,
    tiling: bool = True,
) -> Callable[[Path, "SceneCast"], dict[str, Any]]:
    entries_by_role = _read_identity_entries(identity_manifest)
    _require_zhang_approved(entries_by_role)
    _, canonical = _read_identity_manifest(
        identity_manifest,
        model_dir=model_dir,
        require_zhang_approval=False,
    )
    ensure_model(
        model_dir / YUNET["name"],
        url=str(YUNET["url"]),
        expected_bytes=int(YUNET["bytes"]),
        expected_sha256=str(YUNET["sha256"]),
    )
    detection_session = _onnx_session(model_dir / YUNET["name"])
    embedding_session = _onnx_session(model_dir / SFACE["name"])

    def evaluate(image: Path, expected: "SceneCast") -> dict[str, Any]:
        return _evaluate_scene_image_preloaded(
            image,
            expected,
            canonical,
            detection_session,
            embedding_session,
            thresholds,
            hidden_requires_review=hidden_requires_review,
            tiling=tiling,
        )

    return evaluate


def extract_identity_embedding(
    image: Path,
    model_dir: Path,
    thresholds: IdentityThresholds,
    *,
    detector: Any | None = None,
    recognizer: Any | None = None,
) -> dict[str, Any]:
    ensure_model(
        model_dir / YUNET["name"],
        url=str(YUNET["url"]),
        expected_bytes=int(YUNET["bytes"]),
        expected_sha256=str(YUNET["sha256"]),
    )
    ensure_model(
        model_dir / SFACE["name"],
        url=str(SFACE["url"]),
        expected_bytes=int(SFACE["bytes"]),
        expected_sha256=str(SFACE["sha256"]),
    )
    detector = detector or _onnx_session(model_dir / YUNET["name"])
    recognizer = recognizer or _onnx_session(model_dir / SFACE["name"])
    source = Image.open(image)
    try:
        source.load()
        detections = detect_faces(
            source,
            detector,
            score_threshold=thresholds.detector_score,
            min_face_pixels=thresholds.min_face_pixels,
        )
        if not detections:
            raise IdentityQaError(f"YuNet found no qualifying face in {image}")
        primary = max(detections, key=_detection_bbox_area)
        aligned = align_face(source, primary.landmarks)
        try:
            embedding = _sface_embedding(aligned, recognizer)
        finally:
            aligned.close()
        return {
            "embedding": embedding,
            "face_count": len(detections),
            "detection": {
                "score": float(primary.score),
                "bbox": list(primary.bbox),
            },
        }
    finally:
        source.close()


def audit_identity_distinctness(
    heads: Mapping[str, Path],
    model_dir: Path,
    thresholds: IdentityThresholds,
    *,
    max_pair_similarity: float = 0.55,
) -> dict[str, Any]:
    if len(heads) < 2:
        raise ValueError("identity distinctness requires at least two heads")
    if not math.isfinite(max_pair_similarity):
        raise ValueError("max_pair_similarity must be finite")
    ensure_model(
        model_dir / YUNET["name"],
        url=str(YUNET["url"]),
        expected_bytes=int(YUNET["bytes"]),
        expected_sha256=str(YUNET["sha256"]),
    )
    ensure_model(
        model_dir / SFACE["name"],
        url=str(SFACE["url"]),
        expected_bytes=int(SFACE["bytes"]),
        expected_sha256=str(SFACE["sha256"]),
    )
    detector = _onnx_session(model_dir / YUNET["name"])
    recognizer = _onnx_session(model_dir / SFACE["name"])
    extracted: dict[str, dict[str, Any]] = {}
    issues: list[dict[str, Any]] = []
    for role_id, path in sorted(heads.items()):
        try:
            item = extract_identity_embedding(
                path,
                model_dir,
                thresholds,
                detector=detector,
                recognizer=recognizer,
            )
        except IdentityQaError as error:
            issues.append({"roles": [role_id], "issue": str(error)})
            continue
        extracted[role_id] = {
            **item,
            "path": str(path),
            "sha256": _file_sha256(path),
        }
        if int(item.get("face_count") or 0) != 1:
            issues.append(
                {
                    "roles": [role_id],
                    "issue": f"face_count:{item.get('face_count')}",
                }
            )

    pairs: list[dict[str, Any]] = []
    roles = sorted(extracted)
    for index, first in enumerate(roles):
        for second in roles[index + 1 :]:
            pairs.append(
                {
                    "roles": [first, second],
                    "similarity": cosine_similarity(
                        extracted[first]["embedding"],
                        extracted[second]["embedding"],
                    ),
                }
            )
    pairs.sort(key=lambda item: float(item["similarity"]), reverse=True)
    violations = [
        pair
        for pair in pairs
        if float(pair["similarity"]) > max_pair_similarity
    ]
    max_pair = pairs[0] if pairs else None
    return {
        "schema_version": 1,
        "status": (
            "accepted"
            if len(extracted) == len(heads) and not issues and not violations
            else "rejected"
        ),
        "max_pair_similarity": max_pair_similarity,
        "max_pair": max_pair,
        "violations": violations,
        "issues": issues,
        "heads": {
            role_id: {
                key: value
                for key, value in item.items()
                if key != "embedding"
            }
            for role_id, item in extracted.items()
        },
        "matrix": {
            first: {
                second: (
                    1.0
                    if first == second
                    else next(
                        float(pair["similarity"])
                        for pair in pairs
                        if pair["roles"] == sorted([first, second])
                    )
                )
                for second in roles
            }
            for first in roles
        },
    }


def evaluate_scene_image(
    image: Path,
    expected: "SceneCast",
    identity_manifest: Path,
    model_dir: Path,
    thresholds: IdentityThresholds,
    *,
    hidden_requires_review: bool = True,
    tiling: bool = True,
) -> dict[str, Any]:
    if (
        expected.identity_visibility == "hidden"
        and hidden_requires_review
    ):
        return {"status": "review_required", "issues": [], "matches": []}
    evaluator = build_scene_identity_evaluator(
        identity_manifest,
        model_dir,
        thresholds,
        hidden_requires_review=hidden_requires_review,
        tiling=tiling,
    )
    return evaluator(image, expected)


def evaluate_character_asset(
    image: Path,
    role_id: str,
    canonical_head: Path,
    identity_manifest: Path,
    model_dir: Path,
    thresholds: IdentityThresholds,
) -> dict[str, Any]:
    if role_id not in CANONICAL_HEAD_SPECS:
        raise IdentityQaError(f"unknown canonical identity {role_id}")
    ensure_model(
        model_dir / YUNET["name"],
        url=str(YUNET["url"]),
        expected_bytes=int(YUNET["bytes"]),
        expected_sha256=str(YUNET["sha256"]),
    )
    ensure_model(
        model_dir / SFACE["name"],
        url=str(SFACE["url"]),
        expected_bytes=int(SFACE["bytes"]),
        expected_sha256=str(SFACE["sha256"]),
    )
    entries, canonical = _read_identity_manifest(
        identity_manifest,
        model_dir=model_dir,
    )
    expected_head = _manifest_file_entry(
        entries[role_id],
        "canonical_head",
        role_id,
        identity_manifest.resolve(strict=True).parent,
    )[0]
    canonical_head_sha256 = _file_sha256(canonical_head)
    if canonical_head_sha256 != _file_sha256(expected_head):
        return {
            "status": "rejected",
            "issues": ["canonical_head_mismatch"],
            "canonical_head_sha256": canonical_head_sha256,
        }
    source = Image.open(image)
    try:
        source.load()
        detector = _onnx_session(model_dir / YUNET["name"])
        detections = detect_faces(
            source,
            detector,
            score_threshold=thresholds.detector_score,
            min_face_pixels=thresholds.min_face_pixels,
        )
        if len(detections) != 1:
            return {
                "status": "rejected",
                "issues": [f"asset_face_count:{len(detections)}"],
                "detections": [asdict(item) for item in detections],
                "canonical_head_sha256": canonical_head_sha256,
                "output_sha256": _file_sha256(image),
            }
        aligned = align_face(source, detections[0].landmarks)
        recognizer = _onnx_session(model_dir / SFACE["name"])
        embedding = _sface_embedding(aligned, recognizer)
        aligned.close()
        scores = {
            candidate: cosine_similarity(embedding, canonical[candidate])
            for candidate in CANONICAL_HEAD_SPECS
        }
        ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
        target_similarity = scores[role_id]
        second_role, second_similarity = next(
            item for item in ranked if item[0] != role_id
        )
        margin = target_similarity - second_similarity
        required_margin = thresholds.margin_for_role(role_id)
        issues = []
        if ranked[0][0] != role_id:
            issues.append(f"wrong_identity:{ranked[0][0]}")
        if target_similarity < thresholds.min_cosine:
            issues.append("identity_similarity_below_threshold")
        if margin < required_margin:
            issues.append("identity_margin_below_threshold")
        return {
            "status": "rejected" if issues else "accepted",
            "issues": issues,
            "detection": asdict(detections[0]),
            "target": {
                "role_id": role_id,
                "similarity": target_similarity,
                "required_margin": required_margin,
                "margin": margin,
                "second_role": second_role,
                "second_similarity": second_similarity,
            },
            "canonical_head_sha256": canonical_head_sha256,
            "output_sha256": _file_sha256(image),
            "model_sha256": {
                "yunet": YUNET["sha256"],
                "sface": SFACE["sha256"],
            },
        }
    finally:
        source.close()


def extract_video_frame(
    path: Path,
    fraction: float,
    output: Path,
) -> Path:
    if not path.is_file():
        raise IdentityQaError(f"video clip is missing: {path}")
    if not 0.0 < fraction < 1.0:
        raise ValueError("video sample fraction must be between 0 and 1")
    try:
        media = probe_media(path)
        duration = float(media["format"]["duration"])
    except (KeyError, TypeError, ValueError, RuntimeError) as error:
        raise IdentityQaError(
            f"video duration cannot be read for {path}: {error}"
        ) from error
    if not math.isfinite(duration) or duration <= 0:
        raise IdentityQaError(f"video duration is invalid for {path}: {duration}")

    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(
        f".{output.stem}.{os.getpid()}.{fraction:.3f}.part.png"
    )
    temporary.unlink(missing_ok=True)
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{duration * fraction:.6f}",
        "-i",
        str(path),
        "-frames:v",
        "1",
        str(temporary),
    ]
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode:
            raise IdentityQaError(
                f"ffmpeg frame extraction failed for {path}: "
                f"{result.stderr[-4000:]}"
            )
        if not temporary.is_file() or temporary.stat().st_size <= 1024:
            raise IdentityQaError(
                f"extracted video frame is missing or too small: {temporary}"
            )
        with Image.open(temporary) as image:
            image.load()
            if image.width <= 0 or image.height <= 0:
                raise IdentityQaError(
                    f"extracted video frame has invalid dimensions: {temporary}"
                )
        os.replace(temporary, output)
        return output
    except IdentityQaError:
        raise
    except (OSError, ValueError) as error:
        raise IdentityQaError(
            f"video frame extraction failed for {path}: {error}"
        ) from error
    finally:
        temporary.unlink(missing_ok=True)


def _accepted_identity_status(status: Any) -> bool:
    return status in {"accepted", "approved"}


def _result_role_ids(result: dict[str, Any]) -> list[str]:
    matches = result.get("matches")
    if not isinstance(matches, list):
        return []
    role_ids = {
        str(match.get("role_id"))
        for match in matches
        if isinstance(match, dict) and match.get("role_id")
    }
    return sorted(role_ids)


def _result_role_prominence(
    result: dict[str, Any],
    expected: "SceneCast",
) -> dict[str, str]:
    expected_prominence = {
        member.role_id: member.prominence
        for member in expected.members
    }
    prominence: dict[str, str] = {}
    matches = result.get("matches")
    if not isinstance(matches, list):
        return prominence
    for match in matches:
        if not isinstance(match, dict):
            continue
        role_id = str(match.get("role_id") or "")
        if not role_id:
            continue
        value = str(
            match.get("prominence")
            or expected_prominence.get(role_id)
            or ""
        )
        prominence[role_id] = value
    return dict(sorted(prominence.items()))


def _format_role_prominence(value: dict[str, str]) -> str:
    return ",".join(f"{role_id}:{prominence}" for role_id, prominence in value.items())


def _compare_frame_identity(
    sampled: dict[str, Any],
    approved: dict[str, Any],
    expected: "SceneCast",
) -> dict[str, Any]:
    sampled_roles = _result_role_ids(sampled)
    approved_roles = _result_role_ids(approved)
    sampled_prominence = _result_role_prominence(sampled, expected)
    approved_prominence = _result_role_prominence(approved, expected)
    issues: list[str] = []
    if sampled.get("status") == "rejected" or approved.get("status") == "rejected":
        status = "rejected"
    elif not _accepted_identity_status(
        sampled.get("status")
    ) or not _accepted_identity_status(approved.get("status")):
        status = "review_required"
    else:
        status = "approved"
    if len(sampled_roles) != len(approved_roles):
        status = "rejected"
        issues.append(
            f"role_count_mismatch:sampled={len(sampled_roles)}:"
            f"approved={len(approved_roles)}"
        )
    if sampled_roles != approved_roles:
        status = "rejected"
        issues.append(
            "role_set_mismatch:sampled="
            + ",".join(sampled_roles)
            + ":approved="
            + ",".join(approved_roles)
        )
    if sampled_prominence != approved_prominence:
        status = "rejected"
        issues.append(
            "role_prominence_mismatch:sampled="
            + _format_role_prominence(sampled_prominence)
            + ":approved="
            + _format_role_prominence(approved_prominence)
        )
    expected_roles = [
        {
            "role_id": member.role_id,
            "prominence": member.prominence,
        }
        for member in expected.members
    ]
    for source_name, result in (("sampled", sampled), ("approved", approved)):
        for issue in result.get("issues", []):
            issues.append(f"{source_name}:{issue}")
    if status == "approved" and issues:
        status = "review_required"
    return {
        "status": status,
        "issues": list(dict.fromkeys(issues)),
        "expected_roles": expected_roles,
        "sampled_roles": sampled_roles,
        "approved_roles": approved_roles,
        "sampled_role_prominence": sampled_prominence,
        "approved_role_prominence": approved_prominence,
        "sampled": sampled,
        "approved": approved,
    }


def evaluate_frame_identity(
    image: Path,
    expected: "SceneCast",
    approved_keyframe: Path,
    identity_manifest: Path,
    model_dir: Path,
    thresholds: IdentityThresholds,
    *,
    approved_result: dict[str, Any] | None = None,
    tiling: bool = True,
    scene_evaluator: Callable[[Path, "SceneCast"], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    sampled = (
        scene_evaluator(image, expected)
        if scene_evaluator is not None
        else evaluate_scene_image(
            image,
            expected,
            identity_manifest,
            model_dir,
            thresholds,
            hidden_requires_review=False,
            tiling=tiling,
        )
    )
    approved = (
        approved_result
        if approved_result is not None
        else evaluate_scene_image(
            approved_keyframe,
            expected,
            identity_manifest,
            model_dir,
            thresholds,
            hidden_requires_review=False,
        )
    )
    return _compare_frame_identity(sampled, approved, expected)


def evaluate_video_clip(
    path: Path,
    expected: "SceneCast",
    approved_keyframe: Path,
    identity_manifest: Path,
    model_dir: Path,
    thresholds: IdentityThresholds,
) -> dict[str, Any]:
    fractions = (0.1, 0.5, 0.9)
    frame_dir = path.parent / "identity_frames"
    approved_result = evaluate_scene_image(
        approved_keyframe,
        expected,
        identity_manifest,
        model_dir,
        thresholds,
        hidden_requires_review=False,
    )
    samples: list[dict[str, Any]] = []
    issues: list[str] = []
    status = "approved"
    for fraction in fractions:
        output = frame_dir / f"{path.stem}_{int(fraction * 100):03d}.png"
        frame = extract_video_frame(path, fraction, output)
        result = evaluate_frame_identity(
            frame,
            expected,
            approved_keyframe,
            identity_manifest,
            model_dir,
            thresholds,
            approved_result=approved_result,
        )
        samples.append(
            {
                "fraction": fraction,
                "frame": str(frame),
                "result": result,
            }
        )
        for issue in result.get("issues", []):
            issues.append(str(issue))
        result_status = result.get("status")
        if result_status == "rejected":
            status = "rejected"
        elif result_status != "approved" and status != "rejected":
            status = "review_required"
    return {
        "schema_version": 1,
        "status": status,
        "issues": list(dict.fromkeys(issues)),
        "fractions": list(fractions),
        "samples": samples,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify pinned identity models.")
    parser.add_argument("models", nargs="?", const="models", default="models")
    parser.add_argument("--model-dir", type=Path, default=Path("tmp/identity_models"))
    args = parser.parse_args()
    model_dir = args.model_dir
    try:
        report = {
            "yunet": ensure_model(
                model_dir / YUNET["name"],
                url=str(YUNET["url"]),
                expected_bytes=int(YUNET["bytes"]),
                expected_sha256=str(YUNET["sha256"]),
            ),
            "sface": ensure_model(
                model_dir / SFACE["name"],
                url=str(SFACE["url"]),
                expected_bytes=int(SFACE["bytes"]),
                expected_sha256=str(SFACE["sha256"]),
            ),
        }
    except IdentityQaError as error:
        print(f"model verification failed: {error}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

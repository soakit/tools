from __future__ import annotations

import contextlib
import copy
import errno
import hashlib
import io
import json
import math
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter, UnidentifiedImageError

from scripts import character_assets, identity_qa

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None

try:
    import msvcrt
except ImportError:  # pragma: no cover - POSIX
    msvcrt = None

try:
    from scripts.build_609_quality_v2 import CAST_BY_SCENE, SceneCast
except ImportError:  # Direct CLI execution puts scripts/ first on sys.path.
    from build_609_quality_v2 import CAST_BY_SCENE, SceneCast


TARGET_DIMENSIONS = (1920, 1080)
TARGET_ASPECT_RATIO = 16.0 / 9.0
SCENE_PLAN_SCHEMA_VERSION = 4
COMPOSITE_PLAN_ALGORITHM_VERSION = "single-upper-body-similarity-v13"
SOURCE_FACE_EVIDENCE_SCHEMA_VERSION = 1
VALID_IDENTITY_VISIBILITY = frozenset({"required", "partial", "hidden"})
VALID_EXTRA_PEOPLE = frozenset({"none", "few", "crowd", "many"})
VISIBLE_IDENTITY_VISIBILITY = frozenset({"required", "partial"})
DEFAULT_FEATHER_PX = 1.0
DEFAULT_COLOR_MATCH = {"mode": "mean-shift", "max_shift": 0.0}
FACE_COVERAGE_SAFETY_FACTOR = 1.04
BLURRED_BACKGROUND_TREATMENT = {
    "mode": "blur-darken",
    "blur_radius": 20.0,
    "brightness": 0.45,
}
BLURRED_BACKGROUND_SCENE_IDS = frozenset({"29", "39", "50", "58", "59"})
SCENE_ROLE_MINIMUM_SCALES = {
    "03": {"xia_yan": 0.68},
    "16": {"zeng_xian": 0.84},
    "25": {"zeng_xian": 0.76},
    "27": {"jiajing": 0.72},
    "29": {"xia_yan": 0.88, "yan_song": 0.62},
    "30": {"xia_yan": 0.84},
    "32": {"xia_yan": 0.60, "yan_song": 0.56},
    "33": {"yan_song": 0.68},
    "35": {"yan_song": 0.56},
    "36": {"xia_yan": 0.80},
    "37": {"jiajing": 0.80},
    "39": {"yan_song": 0.84},
    "43": {"yan_song": 0.56},
    "48": {"xia_yan": 0.56, "zhang_cong": 0.76},
    "55": {"chou_luan": 0.80},
    "59": {"yan_song": 0.56},
}
SCENE_FRONT_ROLE_IDS = {
    "43": "yan_song",
    "59": "yan_song",
}
COMPOSITE_ALGORITHM_VERSION = "upper-body-similarity-v11"
COMPOSITE_MANIFEST_SCHEMA_VERSION = 1
MIN_TARGET_FACE_ALPHA_COVERAGE = 0.995
COMPOSITE_SCENE_IDS = tuple(f"{index:02d}" for index in range(1, 61))
PILOT_SCENES = ("18", "45", "58")
_COMPOSITE_STATUSES = frozenset({"rendered", "approved", "rejected"})
_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
_PROCESS_BATCH_LOCKS: dict[str, threading.Lock] = {}
_PROCESS_BATCH_LOCKS_GUARD = threading.Lock()
_LOCK_CONTENTION_ERRNOS = frozenset(
    value
    for name in ("EACCES", "EAGAIN", "EDEADLK", "EDEADLOCK")
    if isinstance((value := getattr(errno, name, None)), int)
)
_SLOT_FIELDS = frozenset(
    {
        "role_id",
        "asset_cache_key",
        "asset_sha256",
        "asset_manifest_sha256",
        "qa_report_sha256",
        "source_face_evidence_sha256",
        "source_face_bbox",
        "source_landmarks",
        "target_face_bbox",
        "target_landmarks",
        "scale",
        "minimum_scale",
        "rotation_degrees",
        "translate_x",
        "translate_y",
        "transform_centered",
        "z_index",
        "opacity",
        "feather_px",
        "color_match",
        "coverage_polygons",
    }
)


class CompositeError(RuntimeError):
    pass


class CompositePlanError(CompositeError):
    pass


@dataclass(frozen=True)
class SimilarityTransform:
    matrix: tuple[tuple[float, float, float], ...]
    scale: float
    rotation_degrees: float
    translate_x: float
    translate_y: float

    def apply(self, points: np.ndarray) -> np.ndarray:
        values = np.asarray(points, dtype=np.float64)
        if values.shape[-1:] != (2,):
            raise ValueError("similarity transform points must end in two coordinates")
        matrix = np.asarray(self.matrix, dtype=np.float64)
        if matrix.shape != (3, 3):
            raise ValueError("similarity transform matrix must be 3x3")
        return values @ matrix[:2, :2].T + matrix[:2, 2]


@dataclass(frozen=True)
class _RenderContext:
    production_root: Path
    plan_path: Path
    assets_manifest: Path
    output_path: Path
    layer_dir: Path
    report_path: Path
    plan: dict[str, Any]
    plan_file_sha256: str
    assets: dict[str, dict[str, Any]]
    manifest_sha256: str
    base_path: Path
    base_sha256: str
    base_metadata: dict[str, Any]

    @property
    def scene_id(self) -> str:
        return str(self.plan["scene_id"])


@dataclass(frozen=True)
class _StagedArtifact:
    staged_path: Path
    destination: Path


def _finite_float(value: Any, label: str) -> float:
    if isinstance(value, bool):
        raise CompositePlanError(f"{label} must be numeric")
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise CompositePlanError(f"{label} must be numeric") from error
    if not math.isfinite(number):
        raise CompositePlanError(f"{label} must be finite")
    return number


def _point(value: Any, label: str) -> tuple[float, float]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise CompositePlanError(f"{label} must contain two coordinates")
    if len(value) != 2:
        raise CompositePlanError(f"{label} must contain two coordinates")
    return (
        _finite_float(value[0], f"{label}[0]"),
        _finite_float(value[1], f"{label}[1]"),
    )


def _landmarks(value: Any, label: str) -> tuple[tuple[float, float], ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise CompositePlanError(f"{label} must contain five landmarks")
    if len(value) != 5:
        raise CompositePlanError(f"{label} must contain five landmarks")
    return tuple(_point(point, f"{label}[{index}]") for index, point in enumerate(value))


def _bbox(value: Any, label: str) -> tuple[float, float, float, float]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise CompositePlanError(f"{label} must contain four coordinates")
    if len(value) != 4:
        raise CompositePlanError(f"{label} must contain four coordinates")
    left, top, right, bottom = (
        _finite_float(item, f"{label}[{index}]")
        for index, item in enumerate(value)
    )
    if right <= left or bottom <= top:
        raise CompositePlanError(f"{label} must have positive width and height")
    return left, top, right, bottom


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _plan_digest(plan: Mapping[str, Any]) -> str:
    unsigned = dict(plan)
    unsigned.pop("plan_sha256", None)
    return _sha256_text(_canonical_json(unsigned))


def _json_text(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    ) + "\n"


def _reject_duplicate_keys(
    pairs: Sequence[tuple[str, Any]],
) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise CompositePlanError(f"scenario plan contains duplicate key {key!r}")
        value[key] = item
    return value


def _load_json_object(path: Path, label: str) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8-sig")
        value = json.loads(text, object_pairs_hook=_reject_duplicate_keys)
    except CompositePlanError:
        raise
    except (OSError, json.JSONDecodeError) as error:
        raise CompositePlanError(f"{label} cannot be decoded: {path}: {error}") from error
    if not isinstance(value, dict):
        raise CompositePlanError(f"{label} must be a JSON object: {path}")
    return value


def _normalization_geometry(
    width: int,
    height: int,
) -> tuple[list[int], float, float]:
    if width <= 0 or height <= 0:
        raise CompositePlanError("base image dimensions must be positive")
    if width / height > TARGET_ASPECT_RATIO:
        crop_width = min(width, round(height * TARGET_ASPECT_RATIO))
        crop_height = height
    else:
        crop_width = width
        crop_height = min(height, round(width / TARGET_ASPECT_RATIO))
    crop_width = max(1, crop_width)
    crop_height = max(1, crop_height)
    left = (width - crop_width) // 2
    top = (height - crop_height) // 2
    crop_box = [left, top, left + crop_width, top + crop_height]
    return (
        crop_box,
        TARGET_DIMENSIONS[0] / crop_width,
        TARGET_DIMENSIONS[1] / crop_height,
    )


def _base_image_evidence(path: Path) -> tuple[bytes, list[int], list[int], float, float]:
    try:
        data = path.read_bytes()
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            dimensions = [int(image.width), int(image.height)]
    except (OSError, UnidentifiedImageError, ValueError) as error:
        raise CompositePlanError(f"base image cannot be decoded: {path}: {error}") from error
    crop_box, scale_x, scale_y = _normalization_geometry(*dimensions)
    return data, dimensions, crop_box, scale_x, scale_y


def normalize_base_image(
    path: Path,
) -> tuple[Image.Image, dict[str, Any]]:
    data, dimensions, crop_box, _scale_x, _scale_y = _base_image_evidence(path)
    try:
        with Image.open(io.BytesIO(data)) as source:
            source.load()
            cropped = source.convert("RGB").crop(tuple(crop_box))
            normalized = cropped.resize(
                TARGET_DIMENSIONS,
                Image.Resampling.LANCZOS,
            )
            cropped.close()
    except (OSError, UnidentifiedImageError, ValueError) as error:
        raise CompositePlanError(f"base image cannot be normalized: {path}: {error}") from error
    return normalized, {
        "base_dimensions": dimensions,
        "crop_box": crop_box,
        "target_dimensions": list(TARGET_DIMENSIONS),
    }


def background_treatment_for_scene(scene_id: str) -> dict[str, Any]:
    if scene_id in BLURRED_BACKGROUND_SCENE_IDS:
        return dict(BLURRED_BACKGROUND_TREATMENT)
    return {"mode": "none"}


def apply_background_treatment(
    image: Image.Image,
    treatment: Mapping[str, Any],
) -> Image.Image:
    if image.mode != "RGB":
        raise ValueError(f"background treatment input must be RGB: {image.mode}")
    mode = treatment.get("mode")
    if mode == "none":
        return image.copy()
    if mode != "blur-darken":
        raise ValueError(f"unknown background treatment mode: {mode!r}")
    blur_radius = _finite_float(
        treatment.get("blur_radius"),
        "background blur radius",
    )
    brightness = _finite_float(
        treatment.get("brightness"),
        "background brightness",
    )
    if not 0.0 < blur_radius <= 100.0:
        raise ValueError("background blur radius must be in (0, 100]")
    if not 0.0 < brightness <= 1.0:
        raise ValueError("background brightness must be in (0, 1]")
    blurred = image.filter(ImageFilter.GaussianBlur(radius=blur_radius))
    try:
        return ImageEnhance.Brightness(blurred).enhance(brightness)
    finally:
        blurred.close()


def _map_point(
    point: tuple[float, float],
    crop_box: Sequence[int],
    scale_x: float,
    scale_y: float,
) -> tuple[float, float]:
    return (
        (point[0] - crop_box[0]) * scale_x,
        (point[1] - crop_box[1]) * scale_y,
    )


def _map_bbox(
    bbox: tuple[float, float, float, float],
    crop_box: Sequence[int],
    scale_x: float,
    scale_y: float,
) -> tuple[float, float, float, float]:
    left, top = _map_point((bbox[0], bbox[1]), crop_box, scale_x, scale_y)
    right, bottom = _map_point((bbox[2], bbox[3]), crop_box, scale_x, scale_y)
    return left, top, right, bottom


def _map_detection(
    face: identity_qa.FaceDetection,
    crop_box: Sequence[int],
    scale_x: float,
    scale_y: float,
) -> identity_qa.FaceDetection:
    bbox = _bbox(face.bbox, "target face bbox")
    landmarks = _landmarks(face.landmarks, "target landmarks")
    return identity_qa.FaceDetection(
        bbox=_map_bbox(bbox, crop_box, scale_x, scale_y),
        landmarks=tuple(
            _map_point(point, crop_box, scale_x, scale_y)
            for point in landmarks
        ),
        score=_finite_float(face.score, "target face score"),
    )


def estimate_similarity_transform(
    source_landmarks: Sequence[tuple[float, float]],
    target_landmarks: Sequence[tuple[float, float]],
) -> SimilarityTransform:
    if len(source_landmarks) != 5 or len(target_landmarks) != 5:
        raise ValueError("five source and five target landmarks are required")
    source = np.asarray(source_landmarks, dtype=np.float64)
    target = np.asarray(target_landmarks, dtype=np.float64)
    if source.shape != (5, 2) or target.shape != (5, 2):
        raise ValueError("five source and five target landmarks are required")
    if not np.isfinite(source).all() or not np.isfinite(target).all():
        raise ValueError("landmarks must be finite")
    if float(np.var(source, axis=0).sum()) <= 1e-12:
        raise ValueError("source landmarks must not be degenerate")
    try:
        matrix = identity_qa._umeyama_transform(source, target)
    except (FloatingPointError, ValueError, np.linalg.LinAlgError) as error:
        raise ValueError("similarity transform cannot be estimated") from error
    matrix = np.asarray(matrix, dtype=np.float64)
    if matrix.shape != (3, 3) or not np.isfinite(matrix).all():
        raise ValueError("similarity transform contains invalid values")
    linear = matrix[:2, :2]
    scale = math.sqrt(abs(float(np.linalg.det(linear))))
    rotation = math.degrees(
        math.atan2(float(linear[1, 0]), float(linear[0, 0]))
    )
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("similarity transform has invalid scale")
    singular_values = np.linalg.svd(linear, compute_uv=False)
    if not np.allclose(
        singular_values,
        singular_values[0],
        rtol=1e-8,
        atol=1e-10,
    ):
        raise ValueError("similarity transform is not uniform")
    return SimilarityTransform(
        matrix=tuple(tuple(float(value) for value in row) for row in matrix),
        scale=scale,
        rotation_degrees=rotation,
        translate_x=float(matrix[0, 2]),
        translate_y=float(matrix[1, 2]),
    )


def estimate_face_transform(
    source_landmarks: Sequence[tuple[float, float]],
    target_landmarks: Sequence[tuple[float, float]],
    source_bbox: Sequence[float],
    target_bbox: Sequence[float],
    minimum_scale: float = 0.0,
) -> SimilarityTransform:
    transform = estimate_similarity_transform(
        source_landmarks,
        target_landmarks,
    )
    source = _bbox(source_bbox, "source face bbox")
    target = _bbox(target_bbox, "target face bbox")
    required_scale = max(
        (target[2] - target[0]) / max(source[2] - source[0], 1e-9),
        (target[3] - target[1]) / max(source[3] - source[1], 1e-9),
    ) * face_coverage_safety_factor(target)
    required_scale = max(required_scale, float(minimum_scale))
    if not math.isfinite(required_scale) or required_scale <= 0:
        raise ValueError("face bbox coverage scale is invalid")
    factor = max(1.0, required_scale / transform.scale)
    matrix = np.asarray(transform.matrix, dtype=np.float64).copy()
    target_center = np.asarray(
        (
            (target[0] + target[2]) / 2.0,
            (target[1] + target[3]) / 2.0,
        ),
        dtype=np.float64,
    )
    if factor > 1.0 + 1e-12:
        matrix[:2, :2] *= factor
        matrix[:2, 2] = (
            matrix[:2, 2] * factor
            + (1.0 - factor) * target_center
        )
    candidate_scale = transform.scale * factor
    candidate = SimilarityTransform(
        matrix=tuple(tuple(float(value) for value in row) for row in matrix),
        scale=candidate_scale,
        rotation_degrees=transform.rotation_degrees,
        translate_x=float(matrix[0, 2]),
        translate_y=float(matrix[1, 2]),
    )
    return candidate


def minimum_composite_scale(
    prominence: str,
    *,
    scene_id: str | None = None,
    role_id: str | None = None,
) -> float:
    if scene_id is not None and role_id is not None:
        calibrated = SCENE_ROLE_MINIMUM_SCALES.get(scene_id, {}).get(role_id)
        if calibrated is not None:
            return calibrated
    scales = {
        "lead": 0.62,
        "support": 0.60,
        "background": 0.50,
    }
    try:
        return scales[prominence]
    except KeyError as error:
        raise ValueError(f"unknown prominence: {prominence!r}") from error


def scene_z_indexes(scene_id: str, role_ids: Sequence[str]) -> dict[str, int]:
    order = list(role_ids)
    front = SCENE_FRONT_ROLE_IDS.get(scene_id)
    if front in order:
        order.remove(front)
        order.append(front)
    return {role_id: index + 1 for index, role_id in enumerate(order)}


def effective_minimum_scale(
    prominence: str,
    visibility: str,
    scene_id: str,
    role_id: str,
) -> float:
    if visibility not in VALID_IDENTITY_VISIBILITY:
        raise ValueError(f"identity visibility is invalid: {visibility!r}")
    if visibility == "partial":
        return 0.0
    return minimum_composite_scale(
        prominence,
        scene_id=scene_id,
        role_id=role_id,
    )


def color_match_for_visibility(visibility: str) -> dict[str, Any]:
    if visibility not in VALID_IDENTITY_VISIBILITY:
        raise ValueError(f"identity visibility is invalid: {visibility!r}")
    return {
        "mode": DEFAULT_COLOR_MATCH["mode"],
        "max_shift": 12.0 if visibility == "partial" else 0.0,
    }


def recenter_face_transform(
    transform: SimilarityTransform,
    source_bbox: Sequence[float],
    target_bbox: Sequence[float],
) -> SimilarityTransform:
    source = _bbox(source_bbox, "source face bbox")
    target = _bbox(target_bbox, "target face bbox")
    matrix = np.asarray(transform.matrix, dtype=np.float64).copy()
    target_center = np.asarray(
        (
            (target[0] + target[2]) / 2.0,
            (target[1] + target[3]) / 2.0,
        ),
        dtype=np.float64,
    )

    source_center = (
        matrix[:2, :2]
        @ np.asarray(
            (
                (source[0] + source[2]) / 2.0,
                (source[1] + source[3]) / 2.0,
            ),
            dtype=np.float64,
        )
        + matrix[:2, 2]
    )
    matrix[:2, 2] += target_center - source_center
    candidate = SimilarityTransform(
        matrix=tuple(tuple(float(value) for value in row) for row in matrix),
        scale=transform.scale,
        rotation_degrees=transform.rotation_degrees,
        translate_x=float(matrix[0, 2]),
        translate_y=float(matrix[1, 2]),
    )
    return candidate


def fit_target_face_to_source(
    face: identity_qa.FaceDetection,
    source_bbox: Sequence[float],
) -> tuple[identity_qa.FaceDetection, bool]:
    source = _bbox(source_bbox, "source face bbox")
    target = _bbox(face.bbox, "target face bbox")
    max_width = (source[2] - source[0]) / 1.25
    max_height = (source[3] - source[1]) / 1.25
    target_width = target[2] - target[0]
    target_height = target[3] - target[1]
    scale = min(
        1.0,
        max_width / max(target_width, 1e-9),
        max_height / max(target_height, 1e-9),
    )
    if scale >= 1.0 - 1e-12:
        return face, False
    center = np.asarray(
        (
            (target[0] + target[2]) / 2.0,
            (target[1] + target[3]) / 2.0,
        ),
        dtype=np.float64,
    )
    adjusted_bbox = (
        center[0] + (target[0] - center[0]) * scale,
        center[1] + (target[1] - center[1]) * scale,
        center[0] + (target[2] - center[0]) * scale,
        center[1] + (target[3] - center[1]) * scale,
    )
    adjusted_landmarks = tuple(
        (
            float(center[0] + (point[0] - center[0]) * scale),
            float(center[1] + (point[1] - center[1]) * scale),
        )
        for point in _landmarks(face.landmarks, "target face landmarks")
    )
    return (
        identity_qa.FaceDetection(
            bbox=adjusted_bbox,
            landmarks=adjusted_landmarks,
            score=float(face.score),
        ),
        True,
    )


def assign_target_faces(
    faces: Sequence[identity_qa.FaceDetection],
    cast: SceneCast,
) -> list[identity_qa.FaceDetection]:
    if cast.identity_visibility not in VALID_IDENTITY_VISIBILITY:
        raise CompositePlanError(
            f"unknown identity visibility {cast.identity_visibility!r}"
        )
    if cast.identity_visibility == "hidden":
        return []
    members = sorted(
        (
            member
            for member in cast.members
            if cast.identity_visibility in VISIBLE_IDENTITY_VISIBILITY
        ),
        key=lambda member: member.screen_order,
    )
    if len(faces) < len(members):
        raise CompositePlanError(
            f"target face count mismatch: expected {len(members)}, got {len(faces)}"
        )

    validated: list[tuple[identity_qa.FaceDetection, identity_qa.FaceDetection]] = []
    keys: set[tuple[Any, ...]] = set()
    for index, face in enumerate(faces):
        bbox = _bbox(face.bbox, f"target face {index} bbox")
        landmarks = _landmarks(face.landmarks, f"target face {index} landmarks")
        score = _finite_float(face.score, f"target face {index} score")
        key = (*bbox, *(coordinate for point in landmarks for coordinate in point))
        if key in keys:
            raise CompositePlanError("duplicate target face detection")
        keys.add(key)
        validated.append(
            (
                face,
                identity_qa.FaceDetection(
                    bbox=bbox,
                    landmarks=landmarks,
                    score=score,
                ),
            )
        )
    if len(validated) > len(members):
        validated = sorted(
            validated,
            key=lambda pair: (
                (pair[1].bbox[2] - pair[1].bbox[0])
                * (pair[1].bbox[3] - pair[1].bbox[1]),
                pair[1].score,
            ),
            reverse=True,
        )[: len(members)]
    validated.sort(
        key=lambda pair: (
            (pair[1].bbox[0] + pair[1].bbox[2]) / 2.0,
            pair[1].bbox[1],
        )
    )
    return [original for original, _validated in validated]


def _asset_cache_key(asset: Mapping[str, Any], role_id: str) -> str:
    candidates = [
        value
        for value in (asset.get("asset_cache_key"), asset.get("cache_key"))
        if value is not None
    ]
    if not candidates:
        raise CompositePlanError(f"asset {role_id} has no cache key")
    normalized = [str(value).strip() for value in candidates]
    if any(_SHA256_PATTERN.fullmatch(value) is None for value in normalized):
        raise CompositePlanError(f"asset {role_id} has invalid cache key")
    if len(set(normalized)) != 1:
        raise CompositePlanError(f"asset {role_id} cache keys disagree")
    return normalized[0]


def _asset_digest(asset: Mapping[str, Any], role_id: str) -> str:
    value = asset.get("cutout_sha256")
    if not isinstance(value, str) or _SHA256_PATTERN.fullmatch(value) is None:
        raise CompositePlanError(f"asset {role_id} has no valid cutout SHA-256")
    return value


def _manifest_relative_file(
    manifest_path: Path,
    value: Any,
    label: str,
) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise CompositePlanError(f"{label} path is missing")
    declared = Path(value)
    if declared.is_absolute():
        raise CompositePlanError(f"{label} path must be relative")
    root = manifest_path.resolve(strict=False).parent
    resolved = (root / declared).resolve(strict=False)
    try:
        resolved.relative_to(root)
    except ValueError as error:
        raise CompositePlanError(f"{label} path escapes the manifest directory") from error
    if not resolved.is_file():
        raise CompositePlanError(f"{label} is missing: {resolved}")
    return resolved


def _source_face_evidence_digest(
    role_id: str,
    face_bbox: Sequence[float],
    face_landmarks: Sequence[tuple[float, float]],
) -> str:
    return _sha256_text(
        _canonical_json(
            {
                "schema_version": SOURCE_FACE_EVIDENCE_SCHEMA_VERSION,
                "role_id": role_id,
                "face_bbox": [float(value) for value in face_bbox],
                "face_landmarks": [
                    [float(point[0]), float(point[1])]
                    for point in face_landmarks
                ],
            }
        )
    )


def _load_qa_face_evidence(
    manifest_path: Path,
    asset: Mapping[str, Any],
    role_id: str,
) -> dict[str, Any]:
    qa_path = _manifest_relative_file(
        manifest_path,
        asset.get("qa_report"),
        f"QA evidence for {role_id}",
    )
    try:
        qa_bytes = qa_path.read_bytes()
    except OSError as error:
        raise CompositePlanError(
            f"QA evidence cannot be read for {role_id}: {qa_path}: {error}"
        ) from error
    qa_sha256 = hashlib.sha256(qa_bytes).hexdigest()
    if qa_sha256 != asset.get("qa_report_sha256"):
        raise CompositePlanError(f"QA evidence SHA-256 is stale for {role_id}")
    try:
        report = json.loads(
            qa_bytes.decode("utf-8-sig"),
            object_pairs_hook=_reject_duplicate_keys,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, CompositePlanError) as error:
        raise CompositePlanError(
            f"QA evidence cannot be decoded for {role_id}: {qa_path}: {error}"
        ) from error
    if not isinstance(report, Mapping):
        raise CompositePlanError(f"QA evidence must be an object for {role_id}")
    if report.get("status", report.get("qa_status")) != "approved":
        raise CompositePlanError(f"QA evidence is not approved for {role_id}")
    if report.get("issues") not in (None, []):
        raise CompositePlanError(f"QA evidence has issues for {role_id}")
    if report.get("role_id") not in (None, role_id):
        raise CompositePlanError(f"QA evidence role mismatch for {role_id}")
    if report.get("cutout_sha256") != asset.get("cutout_sha256"):
        raise CompositePlanError(f"QA evidence cutout hash mismatch for {role_id}")

    structure = report.get("structure")
    if not isinstance(structure, Mapping):
        raise CompositePlanError(
            f"QA evidence has no source-face structure for {role_id}"
        )
    if structure.get("status") != "approved":
        raise CompositePlanError(f"QA structure is not approved for {role_id}")
    if structure.get("issues") not in (None, []):
        raise CompositePlanError(f"QA structure has issues for {role_id}")
    if structure.get("cutout_sha256") not in (None, asset.get("cutout_sha256")):
        raise CompositePlanError(
            f"QA structure cutout hash mismatch for {role_id}"
        )
    face_bbox = _bbox(
        structure.get("face_bbox"),
        f"QA source face bbox for {role_id}",
    )
    face_landmarks = _landmarks(
        structure.get("face_landmarks"),
        f"QA source face landmarks for {role_id}",
    )
    return {
        "face_bbox": face_bbox,
        "face_landmarks": face_landmarks,
        "qa_report_sha256": qa_sha256,
        "source_face_evidence_sha256": _source_face_evidence_digest(
            role_id,
            face_bbox,
            face_landmarks,
        ),
    }


def _load_manifest_evidence(
    manifest_path: Path,
) -> tuple[
    dict[str, dict[str, Any]],
    str,
    dict[str, dict[str, Any]],
]:
    try:
        before = manifest_path.read_bytes()
    except OSError as error:
        raise CompositePlanError(
            f"asset manifest cannot be read: {manifest_path}: {error}"
        ) from error
    try:
        assets = character_assets.validate_asset_manifest(manifest_path)
    except (OSError, ValueError, character_assets.AssetValidationError) as error:
        raise CompositePlanError(f"asset manifest validation failed: {error}") from error
    try:
        after = manifest_path.read_bytes()
    except OSError as error:
        raise CompositePlanError(
            f"asset manifest cannot be re-read: {manifest_path}: {error}"
        ) from error
    if before != after:
        raise CompositePlanError("asset manifest changed during validation")
    manifest_sha256 = hashlib.sha256(after).hexdigest()
    evidence = {
        role_id: _load_qa_face_evidence(manifest_path, asset, role_id)
        for role_id, asset in assets.items()
    }
    return assets, manifest_sha256, evidence


def _asset_search_roots(base_image: Path) -> tuple[Path, ...]:
    roots = [Path.cwd(), base_image.resolve(strict=False).parent]
    for parent in base_image.resolve(strict=False).parents:
        roots.extend(
            (
                parent,
                parent / "character_assets",
                parent / "609_quality_v2" / "character_assets",
                parent / "productions" / "609_quality_v2" / "character_assets",
            )
        )
    unique: list[Path] = []
    seen: set[Path] = set()
    for root in roots:
        resolved = root.resolve(strict=False)
        if resolved not in seen:
            seen.add(resolved)
            unique.append(resolved)
    return tuple(unique)


def _alpha_bbox_from_cutout(
    path: Path,
    expected_sha256: str,
    role_id: str,
) -> list[int] | None:
    try:
        data = path.read_bytes()
        actual_sha256 = hashlib.sha256(data).hexdigest()
        if actual_sha256 != expected_sha256:
            return None
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            if image.mode != "RGBA" or image.size != TARGET_DIMENSIONS:
                raise CompositePlanError(
                    f"asset {role_id} cutout must be RGBA "
                    f"{TARGET_DIMENSIONS[0]}x{TARGET_DIMENSIONS[1]}"
                )
            alpha = np.asarray(image.getchannel("A"), dtype=np.uint8)
    except CompositePlanError:
        raise
    except (OSError, UnidentifiedImageError, ValueError) as error:
        raise CompositePlanError(
            f"asset {role_id} cutout cannot be decoded: {path}: {error}"
        ) from error
    visible_y, visible_x = np.nonzero(alpha > 0)
    if visible_x.size == 0:
        raise CompositePlanError(f"asset {role_id} cutout alpha is empty")
    return [
        int(visible_x.min()),
        int(visible_y.min()),
        int(visible_x.max()) + 1,
        int(visible_y.max()) + 1,
    ]


def _resolve_cutout_alpha_bbox(
    asset: Mapping[str, Any],
    role_id: str,
    expected_sha256: str,
    search_roots: Sequence[Path],
) -> list[int]:
    declared_value = asset.get("cutout")
    if declared_value is None:
        raise CompositePlanError(f"asset {role_id} has no cutout evidence")
    if not isinstance(declared_value, str) or not declared_value.strip():
        raise CompositePlanError(f"asset {role_id} has invalid cutout path")
    declared = Path(declared_value)
    if declared.is_absolute():
        raise CompositePlanError(f"asset {role_id} cutout path must be relative")

    candidates: list[Path] = []
    seen: set[Path] = set()
    for root in search_roots:
        resolved_root = root.resolve(strict=False)
        candidate = (resolved_root / declared).resolve(strict=False)
        try:
            candidate.relative_to(resolved_root)
        except ValueError:
            continue
        if candidate not in seen:
            seen.add(candidate)
            candidates.append(candidate)

    found = False
    for candidate in candidates:
        if not candidate.is_file():
            continue
        found = True
        alpha_bbox = _alpha_bbox_from_cutout(
            candidate,
            expected_sha256,
            role_id,
        )
        if alpha_bbox is not None:
            return alpha_bbox
    if found:
        raise CompositePlanError(f"asset {role_id} cutout SHA-256 is stale")
    raise CompositePlanError(f"asset {role_id} cutout is missing")


def _asset_binding(
    role_id: str,
    asset: Mapping[str, Any],
    face_evidence: Mapping[str, Any],
    *,
    manifest_sha256: str,
    search_roots: Sequence[Path],
) -> dict[str, Any]:
    if not isinstance(asset, Mapping):
        raise CompositePlanError(f"asset {role_id} must be an object")
    if asset.get("role_id") != role_id:
        raise CompositePlanError(f"asset role mismatch for {role_id}")
    face_bbox = _bbox(
        face_evidence.get("face_bbox"),
        f"QA source face bbox for {role_id}",
    )
    face_landmarks = _landmarks(
        face_evidence.get("face_landmarks"),
        f"QA source face landmarks for {role_id}",
    )
    asset_sha256 = _asset_digest(asset, role_id)
    resolved_alpha_bbox = _resolve_cutout_alpha_bbox(
        asset,
        role_id,
        asset_sha256,
        search_roots,
    )
    alpha_value = asset.get("alpha_bbox")
    alpha_bbox = (
        _bbox(alpha_value, f"asset {role_id} alpha bbox")
        if alpha_value is not None
        else tuple(float(value) for value in resolved_alpha_bbox)
    )
    if (
        resolved_alpha_bbox is not None
        and not _numeric_equal(alpha_bbox, resolved_alpha_bbox)
    ):
        raise CompositePlanError(
            f"asset {role_id} alpha bbox does not match its cutout"
        )
    return {
        "cache_key": _asset_cache_key(asset, role_id),
        "asset_sha256": asset_sha256,
        "asset_manifest_sha256": manifest_sha256,
        "qa_report_sha256": face_evidence["qa_report_sha256"],
        "source_face_evidence_sha256": face_evidence[
            "source_face_evidence_sha256"
        ],
        "face_bbox": face_bbox,
        "face_landmarks": face_landmarks,
        "alpha_bbox": alpha_bbox,
    }


def _coverage_polygon(
    transform: SimilarityTransform,
    alpha_bbox: Sequence[float],
) -> list[list[float]]:
    left, top, right, bottom = alpha_bbox
    corners = np.asarray(
        [
            [left, top],
            [right, top],
            [right, bottom],
            [left, bottom],
        ],
        dtype=np.float64,
    )
    transformed = transform.apply(corners)
    return [
        [float(point[0]), float(point[1])]
        for point in transformed
    ]


def target_bbox_inside_safe_canvas(
    bbox: Sequence[float],
) -> bool:
    left, top, right, bottom = bbox
    return (
        math.isfinite(float(left))
        and math.isfinite(float(top))
        and math.isfinite(float(right))
        and math.isfinite(float(bottom))
        and left > 0
        and top > 0
        and right < TARGET_DIMENSIONS[0]
        and bottom < TARGET_DIMENSIONS[1]
        and right > left
        and bottom > top
    )


def _point_inside_convex_polygon(
    point: Sequence[float],
    polygon: np.ndarray,
    *,
    tolerance: float = 1e-6,
) -> bool:
    direction = 0
    for index in range(len(polygon)):
        start = polygon[index]
        end = polygon[(index + 1) % len(polygon)]
        edge = end - start
        relative = np.asarray(point, dtype=np.float64) - start
        cross = float(edge[0] * relative[1] - edge[1] * relative[0])
        edge_tolerance = tolerance * max(float(np.linalg.norm(edge)), 1.0)
        if abs(cross) <= edge_tolerance:
            continue
        current = 1 if cross > 0 else -1
        if direction and current != direction:
            return False
        direction = current
    return True


def _face_core_bbox(
    target_bbox: Sequence[float],
) -> tuple[float, float, float, float]:
    left, top, right, bottom = _bbox(target_bbox, "target face bbox")
    face_width = right - left
    face_height = bottom - top
    # Detector boxes include transparent silhouette corners around the face.
    return (
        left + face_width * 0.30,
        top + face_height * 0.20,
        right - face_width * 0.30,
        bottom - face_height * 0.15,
    )


def feather_for_target_face(
    target_bbox: Sequence[float],
) -> float:
    _left, top, _right, bottom = _bbox(target_bbox, "target face bbox")
    if bottom - top < 180.0:
        return 0.0
    return DEFAULT_FEATHER_PX


def face_coverage_safety_factor(
    target_bbox: Sequence[float],
) -> float:
    _left, top, _right, bottom = _bbox(target_bbox, "target face bbox")
    if bottom - top < 180.0:
        return 1.25
    return FACE_COVERAGE_SAFETY_FACTOR


def transform_does_not_cover_target_face(
    transform: SimilarityTransform,
    alpha_bbox: Sequence[float],
    target_bbox: Sequence[float],
) -> bool:
    target = _face_core_bbox(target_bbox)
    polygon = np.asarray(
        _coverage_polygon(transform, alpha_bbox),
        dtype=np.float64,
    )
    target_corners = (
        (target[0], target[1]),
        (target[2], target[1]),
        (target[2], target[3]),
        (target[0], target[3]),
    )
    return not all(
        _point_inside_convex_polygon(point, polygon)
        for point in target_corners
    )


def _cast_record(cast: SceneCast) -> list[dict[str, Any]]:
    return [
        {
            "role_id": member.role_id,
            "stage_id": member.stage_id,
            "screen_order": member.screen_order,
            "prominence": member.prominence,
        }
        for member in sorted(cast.members, key=lambda member: member.screen_order)
    ]


def build_scene_plan(
    scene_id: str,
    base_image: Path,
    cast: SceneCast,
    assets: Mapping[str, Mapping[str, Any]],
    target_faces: Sequence[identity_qa.FaceDetection],
    *,
    assets_manifest: Path | None = None,
) -> dict[str, Any]:
    base_bytes, base_dimensions, crop_box, scale_x, scale_y = _base_image_evidence(
        base_image
    )
    issues: list[str] = []
    background_treatment = (
        {"mode": "none"}
        if cast.identity_visibility == "hidden"
        else background_treatment_for_scene(scene_id)
    )
    if (
        cast.identity_visibility == "required"
        and cast.allowed_extra_people == "none"
    ):
        background_treatment = dict(BLURRED_BACKGROUND_TREATMENT)
    canonical = CAST_BY_SCENE.get(scene_id)
    if canonical is None:
        issues.append(f"unknown_scene:{scene_id}")
    elif _cast_record(cast) != _cast_record(canonical):
        issues.append(f"scene_cast_mismatch:{scene_id}")
    if cast.identity_visibility not in VALID_IDENTITY_VISIBILITY:
        issues.append(f"identity_visibility_invalid:{cast.identity_visibility}")
    if cast.allowed_extra_people not in VALID_EXTRA_PEOPLE:
        issues.append(f"allowed_extra_people_invalid:{cast.allowed_extra_people}")

    manifest_assets: dict[str, dict[str, Any]] = {}
    manifest_sha256: str | None = None
    face_evidence: dict[str, dict[str, Any]] = {}
    if assets_manifest is None:
        issues.append("asset_manifest_required")
    else:
        try:
            (
                manifest_assets,
                manifest_sha256,
                face_evidence,
            ) = _load_manifest_evidence(assets_manifest)
        except CompositePlanError as error:
            issues.append(f"asset_manifest_invalid:{error}")

    visible_members = sorted(
        (
            member
            for member in cast.members
            if cast.identity_visibility in VISIBLE_IDENTITY_VISIBILITY
        ),
        key=lambda member: member.screen_order,
    )
    z_indexes = scene_z_indexes(
        scene_id,
        [member.role_id for member in visible_members],
    )
    mapped_faces: list[identity_qa.FaceDetection] = []
    if cast.identity_visibility in VISIBLE_IDENTITY_VISIBILITY:
        try:
            mapped_faces = [
                _map_detection(face, crop_box, scale_x, scale_y)
                for face in target_faces
            ]
            if (
                cast.identity_visibility == "required"
                and cast.allowed_extra_people == "none"
                and len(mapped_faces) > len(visible_members)
            ):
                background_treatment = dict(BLURRED_BACKGROUND_TREATMENT)
            mapped_faces = assign_target_faces(mapped_faces, cast)
        except CompositePlanError as error:
            issues.append(str(error))
            mapped_faces = []
    elif cast.identity_visibility == "hidden":
        mapped_faces = []

    slots: list[dict[str, Any]] = []
    if len(mapped_faces) == len(visible_members):
        for member, target_face in zip(visible_members, mapped_faces):
            asset = manifest_assets.get(member.role_id)
            if asset is None:
                issues.append(f"missing_asset:{member.role_id}")
                continue
            role_face_evidence = face_evidence.get(member.role_id)
            if role_face_evidence is None or manifest_sha256 is None:
                issues.append(f"missing_source_face_evidence:{member.role_id}")
                continue
            try:
                binding = _asset_binding(
                    member.role_id,
                    asset,
                    role_face_evidence,
                    manifest_sha256=manifest_sha256,
                    search_roots=_asset_search_roots(base_image),
                )
            except CompositePlanError as error:
                issues.append(str(error))
                continue
            source_bbox = binding["face_bbox"]
            source_landmarks = binding["face_landmarks"]
            target_face, target_was_shrunk = fit_target_face_to_source(
                target_face,
                source_bbox,
            )
            if (
                cast.identity_visibility == "required"
                and target_was_shrunk
            ):
                background_treatment = dict(BLURRED_BACKGROUND_TREATMENT)
            target_bbox = _bbox(target_face.bbox, "target face bbox")
            target_landmarks = _landmarks(
                target_face.landmarks,
                "target face landmarks",
            )
            try:
                minimum_scale = effective_minimum_scale(
                    member.prominence,
                    cast.identity_visibility,
                    scene_id,
                    member.role_id,
                )
                transform = estimate_face_transform(
                    source_landmarks,
                    target_landmarks,
                    source_bbox,
                    target_bbox,
                    minimum_scale,
                )
                transform = recenter_face_transform(
                    transform,
                    source_bbox,
                    target_bbox,
                )
            except ValueError as error:
                issues.append(f"similarity_transform_invalid:{member.role_id}:{error}")
                continue
            if assets_manifest is None:
                issues.append("asset_manifest_required")
                continue
            matte_path = _manifest_relative_file(
                assets_manifest,
                asset.get("matte"),
                f"matte for {member.role_id}",
            )
            transform_centered = True
            coverage = _transformed_matte_core_coverage(
                matte_path,
                transform,
                target_bbox,
            )
            if coverage < MIN_TARGET_FACE_ALPHA_COVERAGE:
                issues.append(
                    f"target_face_core_not_covered:{member.role_id}:"
                    f"{coverage:.6f}"
                )

            source_height = source_bbox[3] - source_bbox[1]
            target_height = target_bbox[3] - target_bbox[1]
            if source_height < 1.25 * target_height:
                issues.append(
                    f"source_face_not_1_25x:{member.role_id}:"
                    f"source={source_height:.3f}:target={target_height:.3f}"
                )
            if transform.scale > 1.0 + 1e-9:
                issues.append(f"upscale_forbidden:{member.role_id}")
            if not target_bbox_inside_safe_canvas(target_bbox):
                issues.append(f"target_face_outside_safe_canvas:{member.role_id}")
            if transform_does_not_cover_target_face(
                transform,
                binding["alpha_bbox"],
                target_bbox,
            ):
                issues.append(f"target_face_not_covered:{member.role_id}")

            slots.append(
                {
                    "role_id": member.role_id,
                    "asset_cache_key": binding["cache_key"],
                    "asset_sha256": binding["asset_sha256"],
                    "asset_manifest_sha256": binding["asset_manifest_sha256"],
                    "qa_report_sha256": binding["qa_report_sha256"],
                    "source_face_evidence_sha256": binding[
                        "source_face_evidence_sha256"
                    ],
                    "source_face_bbox": list(source_bbox),
                    "source_landmarks": [list(point) for point in source_landmarks],
                    "source_alpha_bbox": list(binding["alpha_bbox"]),
                    "target_face_bbox": list(target_bbox),
                    "target_landmarks": [list(point) for point in target_landmarks],
                    "target_face_score": float(target_face.score),
                    "scale": float(transform.scale),
                    "minimum_scale": float(minimum_scale),
                    "rotation_degrees": float(transform.rotation_degrees),
                    "translate_x": float(transform.translate_x),
                    "translate_y": float(transform.translate_y),
                    "transform_centered": transform_centered,
                    "transform_matrix": [
                        [float(value) for value in row]
                        for row in transform.matrix
                    ],
                    "z_index": int(z_indexes[member.role_id]),
                    "opacity": 1.0,
                    "feather_px": feather_for_target_face(target_bbox),
                    "color_match": color_match_for_visibility(
                        cast.identity_visibility
                    ),
                    "coverage_polygons": [
                        _coverage_polygon(transform, binding["alpha_bbox"])
                    ],
                }
            )

    if cast.identity_visibility in VISIBLE_IDENTITY_VISIBILITY:
        expected_roles = [member.role_id for member in visible_members]
        slot_roles = [slot["role_id"] for slot in slots]
        if not issues and slot_roles != expected_roles:
            issues.append(
                "slot_cast_mismatch:"
                f"expected={','.join(expected_roles)}:"
                f"got={','.join(slot_roles)}"
            )

    return {
        "schema_version": SCENE_PLAN_SCHEMA_VERSION,
        "algorithm_version": COMPOSITE_PLAN_ALGORITHM_VERSION,
        "scene_id": scene_id,
        "base_image": str(base_image.resolve(strict=False)),
        "base_sha256": hashlib.sha256(base_bytes).hexdigest(),
        "asset_manifest_sha256": manifest_sha256,
        "base_dimensions": base_dimensions,
        "base_crop_box": crop_box,
        "target_dimensions": list(TARGET_DIMENSIONS),
        "background_treatment": background_treatment,
        "identity_visibility": cast.identity_visibility,
        "allowed_extra_people": cast.allowed_extra_people,
        "cast": _cast_record(cast),
        "status": "blocked" if issues else "ready",
        "issues": issues,
        "slots": slots,
    }


def _path_is_v1_output(path: Path) -> bool:
    parts = [part.casefold() for part in path.resolve(strict=False).parts]
    return (
        "productions" in parts
        and "609_quality_v1" in parts
    )


def _path_is_v2_output(path: Path) -> bool:
    parts = [part.casefold() for part in path.resolve(strict=False).parts]
    return any(
        parts[index : index + 2] == ["productions", "609_quality_v2"]
        for index in range(len(parts) - 1)
    )


def _atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _replace_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    os.replace(source, destination)


def _lock_file_handle(handle: Any) -> None:
    if msvcrt is not None:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
            os.fsync(handle.fileno())
        handle.seek(0)
        while True:
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError as error:
                if error.errno not in _LOCK_CONTENTION_ERRNOS:
                    raise CompositeError(
                        f"composite batch lock failed: {error}"
                    ) from error
                time.sleep(0.05)
        return
    if fcntl is not None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        return
    raise CompositeError("file locking is unavailable on this platform")


def _unlock_file_handle(handle: Any) -> None:
    if msvcrt is not None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return
    if fcntl is not None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def _exclusive_batch_lock(root: Path) -> Iterator[None]:
    lock_path = root / "scene_composites" / ".batch.lock"
    lock_key = os.path.normcase(str(lock_path.resolve(strict=False)))
    with _PROCESS_BATCH_LOCKS_GUARD:
        process_lock = _PROCESS_BATCH_LOCKS.setdefault(
            lock_key,
            threading.Lock(),
        )
    with process_lock:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("a+b") as handle:
            _lock_file_handle(handle)
            try:
                yield
            finally:
                _unlock_file_handle(handle)


def _transaction_relative_path(
    root: Path,
    path: Path,
    label: str,
) -> str:
    resolved = path.resolve(strict=False)
    try:
        relative = resolved.relative_to(root.resolve(strict=False))
    except ValueError as error:
        raise CompositeError(
            f"transaction {label} escapes the production root"
        ) from error
    return relative.as_posix()


def _transaction_path(root: Path, value: Any, label: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise CompositeError(f"transaction has no {label} path")
    declared = Path(value)
    if declared.is_absolute():
        raise CompositeError(f"transaction {label} path must be relative")
    resolved = (root / declared).resolve(strict=False)
    try:
        resolved.relative_to(root.resolve(strict=False))
    except ValueError as error:
        raise CompositeError(
            f"transaction {label} path escapes the production root"
        ) from error
    return resolved


def _transaction_entries(
    root: Path,
    journal: Mapping[str, Any],
) -> list[dict[str, Any]]:
    values = journal.get("artifacts")
    if not isinstance(values, list) or not values:
        raise CompositeError("transaction has no artifact evidence")
    entries: list[dict[str, Any]] = []
    for value in values:
        if not isinstance(value, Mapping):
            raise CompositeError("transaction artifact evidence is invalid")
        existed = value.get("existed")
        if not isinstance(existed, bool):
            raise CompositeError("transaction artifact existence flag is invalid")
        entry = {
            "destination": _transaction_path(
                root,
                value.get("destination"),
                "destination",
            ),
            "backup": (
                _transaction_path(root, value.get("backup"), "backup")
                if existed
                else None
            ),
            "existed": existed,
        }
        entries.append(entry)
    return entries


def _rollback_transaction_entries(
    entries: Sequence[Mapping[str, Any]],
) -> None:
    for entry in reversed(entries):
        destination = Path(entry["destination"])
        if bool(entry["existed"]):
            backup = entry.get("backup")
            if not isinstance(backup, Path) or not backup.is_file():
                raise CompositeError(
                    f"transaction backup is missing for {destination}"
                )
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{destination.name}.rollback.",
                suffix=".tmp",
                dir=backup.parent,
            )
            os.close(descriptor)
            temporary = Path(temporary_name)
            try:
                shutil.copy2(backup, temporary)
                destination.parent.mkdir(parents=True, exist_ok=True)
                os.replace(temporary, destination)
            finally:
                temporary.unlink(missing_ok=True)
        else:
            destination.unlink(missing_ok=True)


def _recover_incomplete_transactions(root: Path) -> None:
    transactions_root = root / "scene_composites" / ".transactions"
    if transactions_root.is_dir():
        for transaction_dir in sorted(transactions_root.iterdir()):
            if not transaction_dir.is_dir():
                continue
            journal_path = transaction_dir / "journal.json"
            if not journal_path.is_file():
                continue
            journal = _load_json_object(journal_path, "composite transaction")
            if journal.get("schema_version") != 1:
                raise CompositeError("composite transaction schema is invalid")
            phase = journal.get("phase")
            if phase not in {"prepared", "publishing", "published"}:
                raise CompositeError("composite transaction phase is invalid")
            entries = _transaction_entries(root, journal)
            if phase != "published":
                _rollback_transaction_entries(entries)
            staging_dir = _transaction_path(
                root,
                journal.get("staging_dir"),
                "staging",
            )
            staging_root = (
                root / "scene_composites" / ".staging"
            ).resolve(strict=False)
            try:
                staging_dir.relative_to(staging_root)
            except ValueError as error:
                raise CompositeError(
                    "transaction staging path escapes the staging root"
                ) from error
            shutil.rmtree(transaction_dir, ignore_errors=True)
            shutil.rmtree(staging_dir, ignore_errors=True)
    staging_root = root / "scene_composites" / ".staging"
    if staging_root.is_dir():
        for orphan in sorted(staging_root.iterdir()):
            if orphan.is_dir():
                shutil.rmtree(orphan, ignore_errors=True)


def _publish_staged_artifacts(
    root: Path,
    artifacts: Sequence[_StagedArtifact],
    *,
    staging_dir: Path,
    validator: Callable[[], None] | None = None,
) -> None:
    if not artifacts:
        raise CompositeError("composite publication has no artifacts")
    destinations = [artifact.destination.resolve(strict=False) for artifact in artifacts]
    if len(destinations) != len(set(destinations)):
        raise CompositeError("composite publication has duplicate destinations")
    transaction_id = uuid.uuid4().hex
    transaction_dir = (
        root / "scene_composites" / ".transactions" / transaction_id
    )
    backup_dir = transaction_dir / "backups"
    backup_dir.mkdir(parents=True)
    journal_path = transaction_dir / "journal.json"
    entries: list[dict[str, Any]] = []
    try:
        for index, artifact in enumerate(artifacts):
            if not artifact.staged_path.is_file():
                raise CompositeError(
                    f"staged composite artifact is missing: {artifact.staged_path}"
                )
            destination = artifact.destination.resolve(strict=False)
            _transaction_relative_path(root, destination, "destination")
            existed = destination.is_file()
            backup: Path | None = None
            if existed:
                backup = backup_dir / f"{index:06d}.bin"
                shutil.copy2(destination, backup)
                if _sha256_file(backup) != _sha256_file(destination):
                    raise CompositeError(
                        f"composite backup verification failed for {destination}"
                    )
            entries.append(
                {
                    "destination": destination,
                    "backup": backup,
                    "existed": existed,
                }
            )

        serialized_entries = [
            {
                "destination": _transaction_relative_path(
                    root,
                    Path(entry["destination"]),
                    "destination",
                ),
                "backup": (
                    _transaction_relative_path(
                        root,
                        Path(entry["backup"]),
                        "backup",
                    )
                    if entry["backup"] is not None
                    else None
                ),
                "existed": entry["existed"],
            }
            for entry in entries
        ]
        journal: dict[str, Any] = {
            "schema_version": 1,
            "phase": "prepared",
            "staging_dir": _transaction_relative_path(
                root,
                staging_dir,
                "staging",
            ),
            "artifacts": serialized_entries,
        }
        _atomic_text(journal_path, _json_text(journal))
        journal["phase"] = "publishing"
        _atomic_text(journal_path, _json_text(journal))
        for artifact in artifacts:
            _replace_file(artifact.staged_path, artifact.destination)
        if validator is not None:
            validator()
        journal["phase"] = "published"
        _atomic_text(journal_path, _json_text(journal))
    except BaseException as error:
        try:
            _rollback_transaction_entries(entries)
        except BaseException as rollback_error:
            raise CompositeError(
                f"composite publication rollback failed: {rollback_error}"
            ) from error
        shutil.rmtree(transaction_dir, ignore_errors=True)
        raise
    shutil.rmtree(transaction_dir, ignore_errors=True)


def write_scene_plan(
    path: Path,
    plan: dict[str, Any],
) -> dict[str, Any]:
    if _path_is_v1_output(path):
        raise CompositePlanError("scene plans cannot be written under 609_quality_v1")
    if not _path_is_v2_output(path):
        raise CompositePlanError(
            "scene plans must be written under productions/609_quality_v2"
        )
    value = copy.deepcopy(plan)
    status = value.get("status")
    if status not in {"ready", "blocked"}:
        raise CompositePlanError("scene plan status must be ready or blocked")
    issues = value.get("issues")
    if not isinstance(issues, list) or not all(
        isinstance(issue, str) and issue for issue in issues
    ):
        raise CompositePlanError("scene plan issues must be a list of strings")
    if (status == "ready") == bool(issues):
        raise CompositePlanError("scene plan status and issues disagree")
    value.pop("plan_sha256", None)
    value["plan_sha256"] = _plan_digest(value)
    try:
        text = _json_text(value)
    except (TypeError, ValueError) as error:
        raise CompositePlanError(f"scene plan is not JSON serializable: {error}") from error
    _atomic_text(path, text)
    return value


def _resolve_evidence_path(
    plan_path: Path,
    _assets_manifest: Path,
    value: str,
) -> Path:
    declared = Path(value)
    if ".." in declared.parts or (declared.drive and not declared.is_absolute()):
        raise CompositePlanError(
            "scene plan base_image must be normalized and resolve under "
            "productions/609_quality_v1/keyframes"
        )
    plan_parts = plan_path.resolve(strict=False).parts
    quality_v2_root: Path | None = None
    for index in range(len(plan_parts) - 1):
        if (
            plan_parts[index].casefold() == "productions"
            and plan_parts[index + 1].casefold() == "609_quality_v2"
        ):
            quality_v2_root = Path(*plan_parts[: index + 2])
            break
    if quality_v2_root is None:
        raise CompositePlanError(
            "scene plan path is outside productions/609_quality_v2"
        )
    repository_root = quality_v2_root.parent.parent
    expected_root = (
        quality_v2_root.parent
        / "609_quality_v1"
        / "keyframes"
    ).resolve(strict=False)
    if declared.is_absolute():
        resolved = declared.resolve(strict=False)
    else:
        resolved = (repository_root / declared).resolve(strict=False)
    try:
        resolved.relative_to(expected_root)
    except ValueError as error:
        raise CompositePlanError(
            "scene plan base_image must be normalized and resolve under "
            "productions/609_quality_v1/keyframes"
        ) from error
    return resolved


def _numeric_equal(
    first: Sequence[float],
    second: Sequence[float],
    *,
    tolerance: float = 1e-7,
) -> bool:
    return len(first) == len(second) and all(
        abs(float(left) - float(right)) <= tolerance
        for left, right in zip(first, second)
    )


def _validate_transform(
    slot: Mapping[str, Any],
    source_landmarks: Sequence[tuple[float, float]],
    target_landmarks: Sequence[tuple[float, float]],
    source_bbox: Sequence[float],
    target_bbox: Sequence[float],
    transform_centered: bool,
    minimum_scale: float,
) -> SimilarityTransform:
    try:
        expected = estimate_face_transform(
            source_landmarks,
            target_landmarks,
            source_bbox,
            target_bbox,
            minimum_scale,
        )
        if transform_centered:
            expected = recenter_face_transform(
                expected,
                source_bbox,
                target_bbox,
            )
    except ValueError as error:
        raise CompositePlanError(f"slot transform is invalid: {error}") from error
    actual_values = (
        _finite_float(slot.get("scale"), "slot scale"),
        _finite_float(slot.get("rotation_degrees"), "slot rotation_degrees"),
        _finite_float(slot.get("translate_x"), "slot translate_x"),
        _finite_float(slot.get("translate_y"), "slot translate_y"),
    )
    expected_values = (
        expected.scale,
        expected.rotation_degrees,
        expected.translate_x,
        expected.translate_y,
    )
    if not _numeric_equal(actual_values, expected_values):
        raise CompositePlanError("slot transform does not match its landmarks")
    matrix = slot.get("transform_matrix")
    if matrix is not None:
        try:
            actual_matrix = np.asarray(matrix, dtype=np.float64)
        except (TypeError, ValueError) as error:
            raise CompositePlanError("slot transform_matrix is invalid") from error
        if actual_matrix.shape != (3, 3) or not np.allclose(
            actual_matrix,
            np.asarray(expected.matrix, dtype=np.float64),
            rtol=1e-8,
            atol=1e-8,
        ):
            raise CompositePlanError("slot transform_matrix does not match landmarks")
    return expected


def validate_scene_plan(
    path: Path,
    assets_manifest: Path,
) -> dict[str, Any]:
    plan = _load_json_object(path, "scene plan")
    recorded_hash = plan.get("plan_sha256")
    if (
        not isinstance(recorded_hash, str)
        or _SHA256_PATTERN.fullmatch(recorded_hash) is None
        or recorded_hash != _plan_digest(plan)
    ):
        raise CompositePlanError("scene plan SHA-256 is missing or stale")
    if plan.get("schema_version") != SCENE_PLAN_SCHEMA_VERSION:
        raise CompositePlanError("scene plan schema version is invalid")
    if plan.get("algorithm_version") != COMPOSITE_PLAN_ALGORITHM_VERSION:
        raise CompositePlanError("scene plan algorithm version is stale")
    if plan.get("status") != "ready":
        raise CompositePlanError("scene plan is blocked")
    issues = plan.get("issues")
    if issues != []:
        raise CompositePlanError("ready scene plan must have no issues")

    scene_id = plan.get("scene_id")
    if not isinstance(scene_id, str) or scene_id not in CAST_BY_SCENE:
        raise CompositePlanError(f"scene plan has unknown scene_id {scene_id!r}")
    cast = CAST_BY_SCENE[scene_id]
    if plan.get("identity_visibility") != cast.identity_visibility:
        raise CompositePlanError("scene plan identity visibility is stale")
    if plan.get("allowed_extra_people") != cast.allowed_extra_people:
        raise CompositePlanError("scene plan extra-people allowance is stale")
    if plan.get("cast") != _cast_record(cast):
        raise CompositePlanError("scene plan cast is stale")
    if plan.get("target_dimensions") != list(TARGET_DIMENSIONS):
        raise CompositePlanError("scene plan target dimensions must be 1920x1080")
    treatment = plan.get("background_treatment")
    allowed_treatments = (
        {"mode": "none"},
        BLURRED_BACKGROUND_TREATMENT,
    )
    if treatment not in allowed_treatments:
        raise CompositePlanError("scene plan background treatment is stale")
    if (
        scene_id == "58"
        and treatment != BLURRED_BACKGROUND_TREATMENT
    ):
        raise CompositePlanError("scene plan background treatment is stale")
    if cast.identity_visibility != "required" and treatment != {"mode": "none"}:
        raise CompositePlanError("scene plan background treatment is stale")

    try:
        assets, manifest_sha256, face_evidence = _load_manifest_evidence(
            assets_manifest
        )
    except CompositePlanError as error:
        raise CompositePlanError(f"asset manifest validation failed: {error}") from error
    if plan.get("asset_manifest_sha256") != manifest_sha256:
        raise CompositePlanError("asset manifest SHA-256 is missing or stale")

    base_value = plan.get("base_image")
    if not isinstance(base_value, str) or not base_value.strip():
        raise CompositePlanError("scene plan has no base_image")
    base_path = _resolve_evidence_path(path, assets_manifest, base_value)
    try:
        base_bytes, base_dimensions, crop_box, _scale_x, _scale_y = (
            _base_image_evidence(base_path)
        )
    except CompositePlanError as error:
        raise CompositePlanError(f"scene plan base image is stale: {error}") from error
    if plan.get("base_sha256") != hashlib.sha256(base_bytes).hexdigest():
        raise CompositePlanError("scene plan base SHA-256 is stale")
    if plan.get("base_dimensions") != base_dimensions:
        raise CompositePlanError("scene plan base dimensions are stale")
    if plan.get("base_crop_box") != crop_box:
        raise CompositePlanError("scene plan base crop box is stale")

    slots = plan.get("slots")
    if not isinstance(slots, list):
        raise CompositePlanError("scene plan slots must be a list")
    visible_members = sorted(
        (
            member
            for member in cast.members
            if cast.identity_visibility in VISIBLE_IDENTITY_VISIBILITY
        ),
        key=lambda member: member.screen_order,
    )
    expected_roles = [member.role_id for member in visible_members]
    expected_z_indexes = scene_z_indexes(scene_id, expected_roles)
    actual_roles = [
        slot.get("role_id") if isinstance(slot, Mapping) else None
        for slot in slots
    ]
    if actual_roles != expected_roles:
        raise CompositePlanError(
            "scene plan slots do not match canonical cast: "
            f"expected={expected_roles}, got={actual_roles}"
        )

    for slot, member in zip(slots, visible_members):
        if not isinstance(slot, Mapping):
            raise CompositePlanError("scene plan slot must be an object")
        missing = _SLOT_FIELDS - set(slot)
        if missing:
            raise CompositePlanError(
                f"scene plan slot is missing: {','.join(sorted(missing))}"
            )
        if slot.get("role_id") != member.role_id:
            raise CompositePlanError("scene plan slot role order is stale")
        asset = assets[member.role_id]
        try:
            binding = _asset_binding(
                member.role_id,
                asset,
                face_evidence[member.role_id],
                manifest_sha256=manifest_sha256,
                search_roots=(assets_manifest.resolve(strict=False).parent,),
            )
        except CompositePlanError as error:
            raise CompositePlanError(f"asset evidence is invalid: {error}") from error
        if slot.get("asset_cache_key") != binding["cache_key"]:
            raise CompositePlanError(f"asset cache key mismatch for {member.role_id}")
        if slot.get("asset_sha256") != binding["asset_sha256"]:
            raise CompositePlanError(f"asset SHA-256 mismatch for {member.role_id}")
        if slot.get("asset_manifest_sha256") != binding["asset_manifest_sha256"]:
            raise CompositePlanError(
                f"asset manifest SHA-256 mismatch for {member.role_id}"
            )
        if slot.get("qa_report_sha256") != binding["qa_report_sha256"]:
            raise CompositePlanError(f"QA evidence SHA-256 mismatch for {member.role_id}")
        if (
            slot.get("source_face_evidence_sha256")
            != binding["source_face_evidence_sha256"]
        ):
            raise CompositePlanError(
                f"source face evidence mismatch for {member.role_id}"
            )

        source_bbox = _bbox(
            slot.get("source_face_bbox"),
            "slot source face bbox",
        )
        source_landmarks = _landmarks(
            slot.get("source_landmarks"),
            "slot source landmarks",
        )
        if not _numeric_equal(source_bbox, binding["face_bbox"]):
            raise CompositePlanError(f"source face bbox mismatch for {member.role_id}")
        if not _numeric_equal(
            [coordinate for point in source_landmarks for coordinate in point],
            [
                coordinate
                for point in binding["face_landmarks"]
                for coordinate in point
            ],
        ):
            raise CompositePlanError(f"source landmarks mismatch for {member.role_id}")

        target_bbox = _bbox(
            slot.get("target_face_bbox"),
            "slot target face bbox",
        )
        target_landmarks = _landmarks(
            slot.get("target_landmarks"),
            "slot target landmarks",
        )
        transform_centered = slot.get("transform_centered")
        if not isinstance(transform_centered, bool):
            raise CompositePlanError(
                f"transform_centered is invalid for {member.role_id}"
            )
        expected_minimum_scale = effective_minimum_scale(
            member.prominence,
            cast.identity_visibility,
            scene_id,
            member.role_id,
        )
        if (
            _finite_float(slot.get("minimum_scale"), "slot minimum_scale")
            != expected_minimum_scale
        ):
            raise CompositePlanError(
                f"minimum_scale is invalid for {member.role_id}"
            )
        transform = _validate_transform(
            slot,
            source_landmarks,
            target_landmarks,
            source_bbox,
            target_bbox,
            transform_centered,
            expected_minimum_scale,
        )
        source_height = source_bbox[3] - source_bbox[1]
        target_height = target_bbox[3] - target_bbox[1]
        if source_height < 1.25 * target_height:
            raise CompositePlanError(
                f"source_face_not_1_25x:{member.role_id}"
            )
        if transform.scale > 1.0 + 1e-9:
            raise CompositePlanError(f"upscale_forbidden:{member.role_id}")
        if not target_bbox_inside_safe_canvas(target_bbox):
            raise CompositePlanError(
                f"target_face_outside_safe_canvas:{member.role_id}"
            )

        alpha_bbox = (
            _bbox(slot["source_alpha_bbox"], "slot source alpha bbox")
            if slot.get("source_alpha_bbox") is not None
            else binding["alpha_bbox"]
        )
        if slot.get("source_alpha_bbox") is not None and not _numeric_equal(
            alpha_bbox,
            binding["alpha_bbox"],
        ):
            raise CompositePlanError(f"source alpha bbox mismatch for {member.role_id}")
        if transform_does_not_cover_target_face(
            transform,
            alpha_bbox,
            target_bbox,
        ):
            raise CompositePlanError(f"target_face_not_covered:{member.role_id}")

        polygons = slot.get("coverage_polygons")
        if not isinstance(polygons, list) or len(polygons) != 1:
            raise CompositePlanError(f"coverage polygons are invalid for {member.role_id}")
        expected_polygon = np.asarray(
            _coverage_polygon(transform, alpha_bbox),
            dtype=np.float64,
        )
        try:
            actual_polygon = np.asarray(polygons[0], dtype=np.float64)
        except (TypeError, ValueError) as error:
            raise CompositePlanError(
                f"coverage polygon is invalid for {member.role_id}"
            ) from error
        if actual_polygon.shape != (4, 2) or not np.allclose(
            actual_polygon,
            expected_polygon,
            rtol=1e-8,
            atol=1e-8,
        ):
            raise CompositePlanError(
                f"coverage polygon does not match transform for {member.role_id}"
            )
        if slot.get("z_index") != expected_z_indexes[member.role_id]:
            raise CompositePlanError(f"z-order mismatch for {member.role_id}")
        opacity = _finite_float(slot.get("opacity"), "slot opacity")
        if not 0.0 < opacity <= 1.0:
            raise CompositePlanError(f"opacity is invalid for {member.role_id}")
        feather = _finite_float(slot.get("feather_px"), "slot feather_px")
        if feather < 0.0:
            raise CompositePlanError(f"feather is invalid for {member.role_id}")
        color_match = slot.get("color_match")
        if not isinstance(color_match, Mapping):
            raise CompositePlanError(f"color match is invalid for {member.role_id}")
        if color_match.get("mode") != DEFAULT_COLOR_MATCH["mode"]:
            raise CompositePlanError(f"color match mode is invalid for {member.role_id}")
        expected_color_match = color_match_for_visibility(
            cast.identity_visibility
        )
        if _finite_float(
            color_match.get("max_shift"),
            "color match max_shift",
        ) != expected_color_match["max_shift"]:
            raise CompositePlanError(f"color match limit is invalid for {member.role_id}")

    return plan


def _production_root_from_output(path: Path) -> Path:
    resolved = path.resolve(strict=False)
    parts = resolved.parts
    for index in range(len(parts) - 1):
        if (
            parts[index].casefold() == "productions"
            and parts[index + 1].casefold() == "609_quality_v2"
        ):
            return Path(*parts[: index + 2])
    raise CompositeError(
        "composite output must be under productions/609_quality_v2"
    )


def _path_within(path: Path, root: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(root.resolve(strict=False))
    except ValueError:
        return False
    return True


def _validate_render_paths(
    plan_path: Path,
    assets_manifest: Path,
    output_path: Path,
    layer_dir: Path,
    scene_id: str,
) -> Path:
    if _path_is_v1_output(output_path):
        raise CompositeError("composite output cannot be written under 609_quality_v1")
    root = _production_root_from_output(output_path)
    expected_plan_root = root / "scene_composites" / "plans"
    expected_asset_manifest = root / "character_assets" / "manifest.json"
    expected_layer_dir = root / "scene_composites" / "layers" / scene_id
    if not _path_within(output_path, root / "keyframes"):
        raise CompositeError("composite output must be under keyframes")
    if not _path_within(plan_path, expected_plan_root):
        raise CompositeError("scene plan must be under scene_composites/plans")
    if assets_manifest.resolve(strict=False) != expected_asset_manifest.resolve(
        strict=False
    ):
        raise CompositeError(
            "asset manifest must be character_assets/manifest.json in the "
            "609_quality_v2 root"
        )
    if layer_dir.resolve(strict=False) != expected_layer_dir.resolve(strict=False):
        raise CompositeError(
            f"layer directory must be scene_composites/layers/{scene_id}"
        )
    return root


def _load_composite_asset_images(
    assets_manifest: Path,
    assets: Mapping[str, Mapping[str, Any]],
    slot: Mapping[str, Any],
) -> tuple[Image.Image, Image.Image, dict[str, Any]]:
    role_id = str(slot["role_id"])
    asset = assets.get(role_id)
    if asset is None:
        raise CompositeError(f"approved asset is missing for {role_id}")
    cutout_path = _manifest_relative_file(
        assets_manifest,
        asset.get("cutout"),
        f"cutout for {role_id}",
    )
    matte_path = _manifest_relative_file(
        assets_manifest,
        asset.get("matte"),
        f"matte for {role_id}",
    )
    raw_path = _manifest_relative_file(
        assets_manifest,
        asset.get("raw"),
        f"raw asset for {role_id}",
    )
    expected_cutout_sha256 = _asset_digest(asset, role_id)
    expected_matte_sha256 = asset.get("matte_sha256")
    expected_raw_sha256 = asset.get("raw_sha256")
    for value, label in (
        (expected_matte_sha256, "matte SHA-256"),
        (expected_raw_sha256, "raw SHA-256"),
    ):
        if not isinstance(value, str) or _SHA256_PATTERN.fullmatch(value) is None:
            raise CompositeError(f"asset {role_id} has no valid {label}")
    if _sha256_file(cutout_path) != expected_cutout_sha256:
        raise CompositeError(f"asset {role_id} cutout SHA-256 is stale")
    if _sha256_file(matte_path) != expected_matte_sha256:
        raise CompositeError(f"asset {role_id} matte SHA-256 is stale")
    if _sha256_file(raw_path) != expected_raw_sha256:
        raise CompositeError(f"asset {role_id} raw SHA-256 is stale")
    if slot.get("asset_sha256") != expected_cutout_sha256:
        raise CompositeError(f"asset {role_id} cutout hash disagrees with the plan")
    if slot.get("asset_cache_key") != _asset_cache_key(asset, role_id):
        raise CompositeError(f"asset {role_id} cache key disagrees with the plan")

    try:
        with Image.open(cutout_path) as source:
            source.load()
            if source.mode != "RGBA" or source.size != TARGET_DIMENSIONS:
                raise CompositeError(
                    f"asset {role_id} cutout must be RGBA 1920x1080"
                )
            cutout = source.copy()
        with Image.open(matte_path) as source:
            source.load()
            if source.mode != "L" or source.size != TARGET_DIMENSIONS:
                raise CompositeError(
                    f"asset {role_id} matte must be 8-bit grayscale 1920x1080"
                )
            matte = source.copy()
    except CompositeError:
        raise
    except (OSError, UnidentifiedImageError, ValueError) as error:
        raise CompositeError(f"asset image evidence is invalid for {role_id}: {error}") from error

    cutout_alpha_channel = cutout.getchannel("A")
    cutout_alpha = np.asarray(cutout_alpha_channel, dtype=np.uint8)
    matte_values = np.asarray(matte, dtype=np.uint8)
    matches = np.array_equal(cutout_alpha, matte_values)
    cutout_alpha_channel.close()
    if not matches:
        cutout.close()
        matte.close()
        raise CompositeError(f"asset {role_id} matte does not match cutout alpha")
    evidence = {
        "cache_key": _asset_cache_key(asset, role_id),
        "asset_sha256": expected_cutout_sha256,
        "cutout_sha256": expected_cutout_sha256,
        "matte_sha256": expected_matte_sha256,
        "raw_sha256": expected_raw_sha256,
        "cutout_path": cutout_path,
        "matte_path": matte_path,
        "raw_path": raw_path,
    }
    return cutout, matte, evidence


def _warp_cutout(
    cutout: Image.Image,
    transform: np.ndarray,
    output_size: tuple[int, int],
) -> tuple[Image.Image, Image.Image]:
    matrix = np.asarray(transform, dtype=np.float64)
    if matrix.shape != (3, 3) or not np.isfinite(matrix).all():
        raise CompositeError("cutout transform must be a finite 3x3 matrix")
    try:
        inverse = np.linalg.inv(matrix)
    except np.linalg.LinAlgError as error:
        raise CompositeError("cutout transform is not invertible") from error
    warped = cutout.transform(
        output_size,
        Image.Transform.AFFINE,
        (
            float(inverse[0, 0]),
            float(inverse[0, 1]),
            float(inverse[0, 2]),
            float(inverse[1, 0]),
            float(inverse[1, 1]),
            float(inverse[1, 2]),
        ),
        resample=Image.Resampling.BICUBIC,
        fillcolor=(0, 0, 0, 0),
    )
    return warped, warped.getchannel("A")


def _warp_mask(
    mask: Image.Image,
    transform: np.ndarray,
    output_size: tuple[int, int],
) -> Image.Image:
    matrix = np.asarray(transform, dtype=np.float64)
    if matrix.shape != (3, 3) or not np.isfinite(matrix).all():
        raise CompositeError("mask transform must be a finite 3x3 matrix")
    try:
        inverse = np.linalg.inv(matrix)
    except np.linalg.LinAlgError as error:
        raise CompositeError("mask transform is not invertible") from error
    return mask.transform(
        output_size,
        Image.Transform.AFFINE,
        (
            float(inverse[0, 0]),
            float(inverse[0, 1]),
            float(inverse[0, 2]),
            float(inverse[1, 0]),
            float(inverse[1, 1]),
            float(inverse[1, 2]),
        ),
        resample=Image.Resampling.BICUBIC,
        fillcolor=0,
    )


def _transformed_matte_core_coverage(
    matte_path: Path,
    transform: SimilarityTransform,
    target_bbox: Sequence[float],
) -> float:
    try:
        with Image.open(matte_path) as source:
            source.load()
            matte = source.convert("L")
    except (OSError, UnidentifiedImageError, ValueError) as error:
        raise CompositePlanError(
            f"matte cannot be read for coverage planning: {matte_path}: {error}"
        ) from error
    try:
        warped = _warp_mask(
            matte,
            np.asarray(transform.matrix, dtype=np.float64),
            TARGET_DIMENSIONS,
        )
    finally:
        matte.close()
    try:
        return _target_face_alpha_coverage(warped, target_bbox)
    finally:
        warped.close()


def _local_color_match(
    warped: Image.Image,
    mask: Image.Image,
    target: Image.Image,
    *,
    max_shift: float,
) -> tuple[Image.Image, list[float]]:
    selected = np.asarray(mask, dtype=np.uint8) >= 240
    if not bool(selected.any()):
        raise CompositeError("transformed cutout has no opaque pixels for color matching")
    warped_rgb = warped.convert("RGB")
    target_rgb = target.convert("RGB")
    try:
        warped_values = np.array(warped_rgb, dtype=np.float64, copy=True)
        target_values = np.array(target_rgb, dtype=np.float64, copy=True)
        shift = np.clip(
            target_values[selected].mean(axis=0)
            - warped_values[selected].mean(axis=0),
            -max_shift,
            max_shift,
        )
        adjusted = np.clip(
            warped_values + shift,
            0,
            255,
        ).astype(np.uint8)
    finally:
        warped_rgb.close()
        target_rgb.close()
    adjusted_image = Image.fromarray(adjusted, mode="RGB")
    adjusted_image.putalpha(mask)
    return adjusted_image, [float(value) for value in shift]


def _feather_alpha(mask: Image.Image, feather_px: float) -> Image.Image:
    if feather_px == 0:
        return mask.copy()
    return mask.filter(ImageFilter.GaussianBlur(radius=feather_px))


def _target_face_alpha_coverage(
    alpha: Image.Image,
    target_bbox: Sequence[float],
) -> float:
    left, top, right, bottom = _face_core_bbox(target_bbox)
    x0 = max(
        0,
        min(alpha.width, int(math.ceil(left))),
    )
    y0 = max(
        0,
        min(alpha.height, int(math.ceil(top))),
    )
    x1 = max(
        0,
        min(alpha.width, int(math.floor(right))),
    )
    y1 = max(
        0,
        min(alpha.height, int(math.floor(bottom))),
    )
    if x1 <= x0 or y1 <= y0:
        return 0.0
    values = np.asarray(alpha, dtype=np.uint8)[y0:y1, x0:x1]
    return float(np.count_nonzero(values >= 240) / values.size)


def _create_detection_session() -> Any:
    repository_root = Path(__file__).resolve().parents[1]
    model_path = repository_root / "tmp" / "identity_models" / identity_qa.YUNET["name"]
    if not model_path.is_file():
        raise CompositeError(
            "face detection model is unavailable; composite detection cannot run"
        )
    try:
        return identity_qa._onnx_session(model_path)
    except identity_qa.IdentityQaError as error:
        raise CompositeError(f"face detection session failed: {error}") from error


class _LazyDetectionSession:
    def __init__(self) -> None:
        self._session: Any | None = None

    def __getattr__(self, name: str) -> Any:
        session = self._session
        if session is None:
            session = _create_detection_session()
            self._session = session
        return getattr(session, name)


def _load_detection_session() -> Any:
    return _LazyDetectionSession()


def _detection_record(
    detection: identity_qa.FaceDetection,
) -> dict[str, Any]:
    bbox = _bbox(detection.bbox, "detected face bbox")
    landmarks = _landmarks(detection.landmarks, "detected face landmarks")
    score = _finite_float(detection.score, "detected face score")
    return {
        "bbox": [float(value) for value in bbox],
        "landmarks": [
            [float(point[0]), float(point[1])]
            for point in landmarks
        ],
        "score": score,
    }


def _bbox_intersection_area(
    first: Sequence[float],
    second: Sequence[float],
) -> float:
    left = max(float(first[0]), float(second[0]))
    top = max(float(first[1]), float(second[1]))
    right = min(float(first[2]), float(second[2]))
    bottom = min(float(first[3]), float(second[3]))
    if right <= left or bottom <= top:
        return 0.0
    return (right - left) * (bottom - top)


def _detection_occupies_target(
    detection_bbox: Sequence[float],
    target_bbox: Sequence[float],
) -> bool:
    detection_area = (
        (float(detection_bbox[2]) - float(detection_bbox[0]))
        * (float(detection_bbox[3]) - float(detection_bbox[1]))
    )
    target_area = (
        (float(target_bbox[2]) - float(target_bbox[0]))
        * (float(target_bbox[3]) - float(target_bbox[1]))
    )
    if detection_area <= 0.0 or target_area <= 0.0:
        return False
    intersection = _bbox_intersection_area(detection_bbox, target_bbox)
    return intersection / min(detection_area, target_area) >= 0.25


def _render_face_evidence(
    image: Image.Image,
    plan: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], list[str]]:
    detections = identity_qa.detect_faces(
        image,
        _load_detection_session(),
        score_threshold=identity_qa.IdentityThresholds().detector_score,
        min_face_pixels=identity_qa.IdentityThresholds().min_face_pixels,
    )
    records = sorted(
        (_detection_record(detection) for detection in detections),
        key=lambda item: (item["bbox"][0], item["bbox"][1], item["score"]),
    )
    unmatched_targets = {
        str(slot["role_id"]): _bbox(slot["target_face_bbox"], "target face bbox")
        for slot in plan["slots"]
    }
    target_bboxes = tuple(unmatched_targets.items())
    extras = 0
    residual_roles: set[str] = set()
    for detection in records:
        bbox = detection["bbox"]
        center = ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0)
        candidates = [
            (role_id, target)
            for role_id, target in unmatched_targets.items()
            if target[0] <= center[0] <= target[2]
            and target[1] <= center[1] <= target[3]
        ]
        if not candidates:
            residual_roles.update(
                role_id
                for role_id, target in target_bboxes
                if _detection_occupies_target(bbox, target)
            )
            extras += 1
            continue
        role_id, _target = min(
            candidates,
            key=lambda item: (
                abs((item[1][0] + item[1][2]) / 2.0 - center[0])
                + abs((item[1][1] + item[1][3]) / 2.0 - center[1]),
                item[0],
            ),
        )
        unmatched_targets.pop(role_id)

    if residual_roles:
        raise CompositeError(
            "residual old target face detected at slot: "
            + ",".join(sorted(residual_roles))
        )
    issues = [
        f"expected_target_face_missing:{role_id}"
        for role_id in sorted(unmatched_targets)
    ]
    if extras:
        if plan.get("allowed_extra_people") == "none":
            raise CompositeError(f"extra face detected: {extras}")
        issues.append(f"anonymous_extra_face_count:{extras}")
    return records, issues


def _temporary_png(image: Image.Image, output_path: Path) -> tuple[Path, str]:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output_path.name}.",
        suffix=".tmp",
        dir=output_path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            image.save(handle, format="PNG", compress_level=9)
            handle.flush()
            os.fsync(handle.fileno())
        return temporary, _sha256_file(temporary)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _atomic_png(image: Image.Image, path: Path) -> str:
    temporary, digest = _temporary_png(image, path)
    try:
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return digest


def _validate_rendered_png(path: Path) -> None:
    try:
        with Image.open(path) as image:
            image.load()
            if (
                image.format != "PNG"
                or image.mode != "RGB"
                or image.size != TARGET_DIMENSIONS
            ):
                raise CompositeError(
                    "rendered output must be a 1920x1080 RGB PNG"
                )
    except CompositeError:
        raise
    except (OSError, UnidentifiedImageError, ValueError) as error:
        raise CompositeError(f"rendered output cannot be decoded: {error}") from error


def _composite_file_sha256(path: Path, label: str) -> str:
    try:
        return _sha256_file(path)
    except OSError as error:
        raise CompositeError(f"{label} is missing or unreadable: {path}") from error


def _verify_unchanged(path: Path, expected_sha256: str, label: str) -> None:
    if _composite_file_sha256(path, label) != expected_sha256:
        raise CompositeError(f"{label} changed during rendering")


def _preflight_render_scene(
    plan_path: Path,
    assets_manifest: Path,
    output_path: Path,
    layer_dir: Path,
) -> _RenderContext:
    output_path = output_path.resolve(strict=False)
    plan_path = plan_path.resolve(strict=False)
    assets_manifest = assets_manifest.resolve(strict=False)
    layer_dir = layer_dir.resolve(strict=False)

    if _path_is_v1_output(output_path):
        raise CompositeError("composite output cannot be written under 609_quality_v1")
    production_root = _production_root_from_output(output_path)
    if _path_is_v1_output(layer_dir):
        raise CompositeError("composite layers cannot be under 609_quality_v1")
    plan = validate_scene_plan(plan_path, assets_manifest)
    scene_id = str(plan["scene_id"])
    plan_file_sha256 = _sha256_file(plan_path)
    production_root = _validate_render_paths(
        plan_path,
        assets_manifest,
        output_path,
        layer_dir,
        scene_id,
    )

    assets, manifest_sha256, _face_evidence = _load_manifest_evidence(
        assets_manifest
    )
    if plan.get("asset_manifest_sha256") != manifest_sha256:
        raise CompositeError("asset manifest SHA-256 changed before rendering")

    base_value = plan.get("base_image")
    if not isinstance(base_value, str) or not base_value.strip():
        raise CompositeError("scene plan has no base image")
    base_path = _resolve_evidence_path(plan_path, assets_manifest, base_value)
    base_sha256 = _sha256_file(base_path)
    if base_sha256 != plan.get("base_sha256"):
        raise CompositeError("base image SHA-256 is stale")
    canvas, base_metadata = normalize_base_image(base_path)
    try:
        if canvas.size != TARGET_DIMENSIONS:
            raise CompositeError("normalized base image must be 1920x1080")
    finally:
        canvas.close()

    slots = plan["slots"]
    role_ids = [str(slot["role_id"]) for slot in slots]
    counts = Counter(role_ids)
    duplicates = sorted(role for role, count in counts.items() if count != 1)
    if duplicates:
        raise CompositeError(
            "scene plan must contain each cast member exactly once: "
            + ",".join(duplicates)
        )
    z_indexes = [int(slot["z_index"]) for slot in slots]
    if len(z_indexes) != len(set(z_indexes)):
        raise CompositeError("scene plan has duplicate z-order values")

    for slot in slots:
        cutout, matte, _asset_evidence = _load_composite_asset_images(
            assets_manifest,
            assets,
            slot,
        )
        cutout.close()
        matte.close()

    report_path = (
        production_root
        / "scene_composites"
        / "reports"
        / f"{scene_id}.json"
    )
    if not _path_within(
        report_path,
        production_root / "scene_composites" / "reports",
    ):
        raise CompositeError("composite report path escapes the v2 root")
    if _path_is_v1_output(report_path):
        raise CompositeError("composite report cannot be written under 609_quality_v1")

    return _RenderContext(
        production_root=production_root,
        plan_path=plan_path,
        assets_manifest=assets_manifest,
        output_path=output_path,
        layer_dir=layer_dir,
        report_path=report_path,
        plan=plan,
        plan_file_sha256=plan_file_sha256,
        assets=assets,
        manifest_sha256=manifest_sha256,
        base_path=base_path,
        base_sha256=base_sha256,
        base_metadata=base_metadata,
    )


def _create_staging_dir(root: Path, label: str) -> Path:
    staging_root = root / "scene_composites" / ".staging"
    staging_root.mkdir(parents=True, exist_ok=True)
    return Path(
        tempfile.mkdtemp(
            prefix=f".{label}.",
            dir=staging_root,
        )
    )


def _render_preflighted_scene(
    context: _RenderContext,
    staging_dir: Path,
) -> tuple[dict[str, Any], list[_StagedArtifact]]:
    staging_dir.mkdir(parents=True, exist_ok=True)
    staged_layers = staging_dir / "layers"
    staged_output = staging_dir / "output.png"
    staged_report = staging_dir / "report.json"
    plan = context.plan
    slots = plan["slots"]
    assets_manifest = context.assets_manifest
    assets = context.assets
    scene_id = context.scene_id

    _verify_unchanged(
        context.plan_path,
        context.plan_file_sha256,
        "scene plan",
    )
    _verify_unchanged(
        context.assets_manifest,
        context.manifest_sha256,
        "asset manifest",
    )
    _verify_unchanged(context.base_path, context.base_sha256, "base image")
    canvas, base_metadata = normalize_base_image(context.base_path)
    if base_metadata != context.base_metadata:
        canvas.close()
        raise CompositeError("base image metadata changed after preflight")
    normalized_rgb = canvas
    treated = apply_background_treatment(
        normalized_rgb,
        plan["background_treatment"],
    )
    normalized_rgb.close()
    canvas = treated.convert("RGBA")
    treated.close()
    layer_evidence: list[dict[str, Any]] = []
    asset_records: dict[str, dict[str, Any]] = {}
    color_shifts: dict[str, list[float]] = {}
    coverage_by_role: dict[str, float] = {}
    try:
        for slot in sorted(slots, key=lambda item: int(item["z_index"])):
            role_id = str(slot["role_id"])
            cutout, matte, asset_evidence = _load_composite_asset_images(
                assets_manifest,
                assets,
                slot,
            )
            adjusted: Image.Image | None = None
            feathered: Image.Image | None = None
            final_mask: Image.Image | None = None
            warped: Image.Image | None = None
            warped_mask: Image.Image | None = None
            try:
                transform = _validate_transform(
                    slot,
                    _landmarks(slot["source_landmarks"], "source landmarks"),
                    _landmarks(slot["target_landmarks"], "target landmarks"),
                    slot["source_face_bbox"],
                    slot["target_face_bbox"],
                    slot["transform_centered"],
                    slot["minimum_scale"],
                )
                matrix = np.asarray(transform.matrix, dtype=np.float64)
                warped, warped_mask = _warp_cutout(
                    cutout,
                    matrix,
                    TARGET_DIMENSIONS,
                )
                try:
                    color_match = slot["color_match"]
                    max_shift = _finite_float(
                        color_match.get("max_shift"),
                        "color match max_shift",
                    )
                    adjusted, shift = _local_color_match(
                        warped,
                        warped_mask,
                        canvas,
                        max_shift=max_shift,
                    )
                    feather_px = _finite_float(slot["feather_px"], "feather_px")
                    feathered = _feather_alpha(warped_mask, feather_px)
                    opacity = _finite_float(slot["opacity"], "opacity")
                    alpha_values = np.rint(
                        np.asarray(feathered, dtype=np.float64) * opacity
                    ).astype(np.uint8)
                    final_mask = Image.fromarray(alpha_values, mode="L")
                    adjusted.putalpha(final_mask)
                    coverage = _target_face_alpha_coverage(
                        final_mask,
                        slot["target_face_bbox"],
                    )
                    if coverage < MIN_TARGET_FACE_ALPHA_COVERAGE:
                        raise CompositeError(
                            f"target face alpha coverage is {coverage:.6f} "
                            f"for {role_id}"
                        )
                    color_shifts[role_id] = shift
                    coverage_by_role[role_id] = coverage
                    role_layer_dir = context.layer_dir / role_id
                    layer_path = role_layer_dir / "layer.png"
                    mask_path = role_layer_dir / "mask.png"
                    staged_layer_path = staged_layers / role_id / "layer.png"
                    staged_mask_path = staged_layers / role_id / "mask.png"
                    layer_sha256 = _atomic_png(adjusted, staged_layer_path)
                    mask_sha256 = _atomic_png(final_mask, staged_mask_path)
                    layer_evidence.append(
                        {
                            "role_id": role_id,
                            "z_index": int(slot["z_index"]),
                            "opacity": opacity,
                            "feather_px": feather_px,
                            "color_match": copy.deepcopy(slot["color_match"]),
                            "transform_matrix": [
                                [float(value) for value in row]
                                for row in matrix
                            ],
                            "transform": {
                                "scale": transform.scale,
                                "rotation_degrees": transform.rotation_degrees,
                                "translate_x": transform.translate_x,
                                "translate_y": transform.translate_y,
                            },
                            "coverage_polygons": copy.deepcopy(
                                slot["coverage_polygons"]
                            ),
                            "color_shift": shift,
                            "target_face_alpha_coverage": coverage,
                            "layer": str(layer_path),
                            "layer_sha256": layer_sha256,
                            "mask": str(mask_path),
                            "mask_sha256": mask_sha256,
                        }
                    )
                    asset_records[role_id] = {
                        "cache_key": asset_evidence["cache_key"],
                        "asset_sha256": asset_evidence["asset_sha256"],
                        "cutout_sha256": asset_evidence["cutout_sha256"],
                        "matte_sha256": asset_evidence["matte_sha256"],
                        "raw_sha256": asset_evidence["raw_sha256"],
                    }
                    composited = Image.alpha_composite(canvas, adjusted)
                    canvas.close()
                    canvas = composited
                finally:
                    if warped is not None:
                        warped.close()
                    if warped_mask is not None:
                        warped_mask.close()
                    if adjusted is not None:
                        adjusted.close()
                    if feathered is not None:
                        feathered.close()
                    if final_mask is not None:
                        final_mask.close()
            finally:
                cutout.close()
                matte.close()

        alpha_channel = canvas.getchannel("A")
        alpha_extrema = alpha_channel.getextrema()
        alpha_channel.close()
        if alpha_extrema != (255, 255):
            raise CompositeError("composite output contains transparent pixels")
        final_image = canvas.convert("RGB")
        try:
            detected_faces, geometry_issues = _render_face_evidence(
                final_image,
                plan,
            )
            output_sha256 = _atomic_png(
                final_image,
                staged_output,
            )
            _validate_rendered_png(staged_output)
            minimum_coverage = min(coverage_by_role.values(), default=1.0)
            record: dict[str, Any] = {
                "scene_id": scene_id,
                "status": "rendered",
                "base_image": str(context.base_path.resolve(strict=False)),
                "base_sha256": context.base_sha256,
                "base_dimensions": list(base_metadata["base_dimensions"]),
                "target_dimensions": list(TARGET_DIMENSIONS),
                "background_treatment": copy.deepcopy(
                    plan["background_treatment"]
                ),
                "plan": str(context.plan_path),
                "plan_sha256": str(plan["plan_sha256"]),
                "plan_file_sha256": context.plan_file_sha256,
                "assets_manifest_sha256": context.manifest_sha256,
                "assets": asset_records,
                "composite_algorithm_version": COMPOSITE_ALGORITHM_VERSION,
                "transform_count": len(slots),
                "face_transform_count": len(slots),
                "target_face_alpha_coverage": minimum_coverage,
                "coverage_by_role": coverage_by_role,
                "coverage_polygons": {
                    str(slot["role_id"]): slot["coverage_polygons"]
                    for slot in slots
                },
                "color_shifts": color_shifts,
                "layers": layer_evidence,
                "output": str(context.output_path),
                "output_sha256": output_sha256,
                "output_dimensions": list(TARGET_DIMENSIONS),
                "detected_faces": detected_faces,
                "geometry_issues": geometry_issues,
                "composite_report": str(context.report_path),
            }
            report_document = copy.deepcopy(record)
            report_text = _json_text(report_document)
            record["composite_report_sha256"] = _sha256_text(report_text)

            _verify_unchanged(
                context.plan_path,
                record["plan_file_sha256"],
                "scene plan",
            )
            _verify_unchanged(
                context.assets_manifest,
                context.manifest_sha256,
                "asset manifest",
            )
            _verify_unchanged(
                context.base_path,
                context.base_sha256,
                "base image",
            )
            for role_id, asset_record in record["assets"].items():
                asset = context.assets[role_id]
                _verify_unchanged(
                    _manifest_relative_file(
                        context.assets_manifest,
                        asset.get("cutout"),
                        f"cutout for {role_id}",
                    ),
                    asset_record["cutout_sha256"],
                    f"cutout for {role_id}",
                )
                _verify_unchanged(
                    _manifest_relative_file(
                        context.assets_manifest,
                        asset.get("matte"),
                        f"matte for {role_id}",
                    ),
                    asset_record["matte_sha256"],
                    f"matte for {role_id}",
                )
                _verify_unchanged(
                    _manifest_relative_file(
                        context.assets_manifest,
                        asset.get("raw"),
                        f"raw asset for {role_id}",
                    ),
                    asset_record["raw_sha256"],
                    f"raw asset for {role_id}",
                )
            _atomic_text(staged_report, report_text)
        finally:
            final_image.close()
    finally:
        canvas.close()

    artifacts = [
        _StagedArtifact(staged_output, context.output_path),
    ]
    for role_id in sorted(coverage_by_role):
        artifacts.extend(
            (
                _StagedArtifact(
                    staged_layers / role_id / "layer.png",
                    context.layer_dir / role_id / "layer.png",
                ),
                _StagedArtifact(
                    staged_layers / role_id / "mask.png",
                    context.layer_dir / role_id / "mask.png",
                ),
            )
        )
    artifacts.append(_StagedArtifact(staged_report, context.report_path))
    return record, artifacts


def render_scene(
    plan_path: Path,
    assets_manifest: Path,
    output_path: Path,
    layer_dir: Path,
) -> dict[str, Any]:
    resolved_output = output_path.resolve(strict=False)
    if _path_is_v1_output(resolved_output):
        raise CompositeError("composite output cannot be written under 609_quality_v1")
    production_root = _production_root_from_output(resolved_output)
    with _exclusive_batch_lock(production_root):
        _recover_incomplete_transactions(production_root)
        context = _preflight_render_scene(
            plan_path,
            assets_manifest,
            output_path,
            layer_dir,
        )
        staging_dir = _create_staging_dir(
            production_root,
            context.scene_id,
        )
        try:
            record, artifacts = _render_preflighted_scene(
                context,
                staging_dir,
            )

            def validate_scene() -> None:
                _validate_composite_record(
                    production_root,
                    record,
                    assets_manifest=context.assets_manifest,
                    assets=context.assets,
                )

            _publish_staged_artifacts(
                production_root,
                artifacts,
                staging_dir=staging_dir,
                validator=validate_scene,
            )
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)
    return record


def _record_path(root: Path, value: Any, label: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise CompositeError(f"composite manifest has no {label} path")
    path = Path(value)
    if not path.is_absolute():
        path = root / path
    return path.resolve(strict=False)


def _validate_composite_record(
    root: Path,
    record: Mapping[str, Any],
    *,
    assets_manifest: Path,
    assets: Mapping[str, Mapping[str, Any]],
) -> None:
    scene_id = record.get("scene_id")
    if not isinstance(scene_id, str) or scene_id not in COMPOSITE_SCENE_IDS:
        raise CompositeError(f"composite manifest has unknown scene_id {scene_id!r}")
    if record.get("status") not in _COMPOSITE_STATUSES:
        raise CompositeError(f"composite manifest has invalid status for scene {scene_id}")
    if record.get("composite_algorithm_version") != COMPOSITE_ALGORITHM_VERSION:
        raise CompositeError(
            f"composite algorithm version is stale for scene {scene_id}"
        )
    if record.get("target_dimensions") != list(TARGET_DIMENSIONS):
        raise CompositeError(
            f"composite target dimensions are stale for scene {scene_id}"
        )
    plan_path = _record_path(root, record.get("plan"), "plan")
    base_path = _record_path(root, record.get("base_image"), "base image")
    output_path = _record_path(root, record.get("output"), "output")
    report_path = _record_path(root, record.get("composite_report"), "report")
    expected_report_path = (
        root / "scene_composites" / "reports" / f"{scene_id}.json"
    ).resolve(strict=False)
    if report_path != expected_report_path:
        raise CompositeError(
            f"composite report path is invalid for scene {scene_id}"
        )
    if _path_is_v1_output(output_path):
        raise CompositeError(f"composite output is under 609_quality_v1 for scene {scene_id}")
    if not _path_within(output_path, root):
        raise CompositeError(f"composite output escapes the v2 root for scene {scene_id}")
    if not _path_within(output_path, root / "keyframes"):
        raise CompositeError(f"composite output is outside keyframes for scene {scene_id}")
    if not _path_within(plan_path, root / "scene_composites" / "plans"):
        raise CompositeError(f"composite plan path is invalid for scene {scene_id}")
    plan = validate_scene_plan(plan_path, assets_manifest)
    if plan.get("scene_id") != scene_id:
        raise CompositeError(f"composite plan scene mismatch for {scene_id}")
    if record.get("plan_sha256") != plan.get("plan_sha256"):
        raise CompositeError(f"composite plan SHA-256 mismatch for scene {scene_id}")
    if record.get("background_treatment") != plan.get("background_treatment"):
        raise CompositeError(
            f"composite background treatment is stale for scene {scene_id}"
        )
    if record.get("plan_file_sha256") != _composite_file_sha256(
        plan_path,
        f"plan for scene {scene_id}",
    ):
        raise CompositeError(f"composite plan file SHA-256 mismatch for scene {scene_id}")
    if record.get("assets_manifest_sha256") != _composite_file_sha256(
        assets_manifest,
        "asset manifest",
    ):
        raise CompositeError(f"composite asset manifest hash mismatch for scene {scene_id}")
    if record.get("base_sha256") != _composite_file_sha256(
        base_path,
        f"base image for scene {scene_id}",
    ):
        raise CompositeError(f"composite base SHA-256 mismatch for scene {scene_id}")
    if record.get("base_dimensions") != plan.get("base_dimensions"):
        raise CompositeError(f"composite base dimensions mismatch for scene {scene_id}")
    if record.get("output_sha256") != _composite_file_sha256(
        output_path,
        f"output for scene {scene_id}",
    ):
        raise CompositeError(f"composite output SHA-256 mismatch for scene {scene_id}")
    if record.get("output_dimensions") != list(TARGET_DIMENSIONS):
        raise CompositeError(f"composite output dimensions mismatch for scene {scene_id}")
    _validate_rendered_png(output_path)
    if record.get("composite_report_sha256") != _composite_file_sha256(
        report_path,
        f"report for scene {scene_id}",
    ):
        raise CompositeError(f"composite report SHA-256 mismatch for scene {scene_id}")

    transform_count = record.get("transform_count")
    face_transform_count = record.get("face_transform_count")
    if (
        isinstance(transform_count, bool)
        or not isinstance(transform_count, int)
        or transform_count < 0
        or face_transform_count != transform_count
    ):
        raise CompositeError(f"composite transform evidence is invalid for scene {scene_id}")
    coverage = _finite_float(
        record.get("target_face_alpha_coverage"),
        "target_face_alpha_coverage",
    )
    if coverage < MIN_TARGET_FACE_ALPHA_COVERAGE:
        raise CompositeError(f"composite face coverage is too low for scene {scene_id}")
    geometry_issues = record.get("geometry_issues")
    if not isinstance(geometry_issues, list) or not all(
        isinstance(issue, str) and issue
        for issue in geometry_issues
    ):
        raise CompositeError(f"composite geometry evidence is invalid for scene {scene_id}")
    detected_faces = record.get("detected_faces")
    if not isinstance(detected_faces, list):
        raise CompositeError(f"composite face evidence is invalid for scene {scene_id}")
    for detection in detected_faces:
        if not isinstance(detection, Mapping):
            raise CompositeError(
                f"composite face evidence is invalid for scene {scene_id}"
            )
        _bbox(detection.get("bbox"), "composite detected face bbox")
        _landmarks(
            detection.get("landmarks"),
            "composite detected face landmarks",
        )
        _finite_float(detection.get("score"), "composite detected face score")

    expected_roles = [str(slot["role_id"]) for slot in plan["slots"]]
    if transform_count != len(expected_roles):
        raise CompositeError(f"composite transform count mismatch for scene {scene_id}")
    coverage_by_role = record.get("coverage_by_role")
    if (
        not isinstance(coverage_by_role, Mapping)
        or set(coverage_by_role) != set(expected_roles)
    ):
        raise CompositeError(f"composite coverage roles are stale for scene {scene_id}")
    role_coverages = [
        _finite_float(
            coverage_by_role[role_id],
            f"coverage for {role_id}",
        )
        for role_id in expected_roles
    ]
    if role_coverages:
        if any(value < MIN_TARGET_FACE_ALPHA_COVERAGE for value in role_coverages):
            raise CompositeError(
                f"composite per-role coverage is too low for scene {scene_id}"
            )
        if not math.isclose(
            coverage,
            min(role_coverages),
            rel_tol=0.0,
            abs_tol=1e-12,
        ):
            raise CompositeError(
                f"composite coverage summary mismatch for scene {scene_id}"
            )
    elif coverage != 1.0:
        raise CompositeError(
            f"composite zero-slot coverage must be 1.0 for scene {scene_id}"
        )
    color_shift_records = record.get("color_shifts")
    if (
        not isinstance(color_shift_records, Mapping)
        or set(color_shift_records) != set(expected_roles)
    ):
        raise CompositeError(f"composite color shift roles are stale for scene {scene_id}")
    asset_records = record.get("assets")
    if not isinstance(asset_records, Mapping) or set(asset_records) != set(expected_roles):
        raise CompositeError(f"composite asset set is stale for scene {scene_id}")
    for role_id in expected_roles:
        asset_record = asset_records[role_id]
        if not isinstance(asset_record, Mapping):
            raise CompositeError(f"composite asset evidence is invalid for {role_id}")
        asset = assets[role_id]
        if asset_record.get("cache_key") != _asset_cache_key(asset, role_id):
            raise CompositeError(f"composite asset cache key mismatch for {role_id}")
        if asset_record.get("asset_sha256") != _asset_digest(asset, role_id):
            raise CompositeError(f"composite asset SHA-256 mismatch for {role_id}")
        if asset_record.get("cutout_sha256") != _asset_digest(asset, role_id):
            raise CompositeError(f"composite cutout SHA-256 mismatch for {role_id}")
        if asset_record.get("matte_sha256") != asset.get("matte_sha256"):
            raise CompositeError(f"composite matte SHA-256 mismatch for {role_id}")
        if asset_record.get("raw_sha256") != asset.get("raw_sha256"):
            raise CompositeError(f"composite raw SHA-256 mismatch for {role_id}")

    layers = record.get("layers")
    if not isinstance(layers, list) or len(layers) != len(expected_roles):
        raise CompositeError(f"composite layer evidence is invalid for scene {scene_id}")
    layer_roles: list[str] = []
    slots_by_role = {
        str(slot["role_id"]): slot
        for slot in plan["slots"]
    }
    for layer in layers:
        if not isinstance(layer, Mapping):
            raise CompositeError(f"composite layer evidence is invalid for scene {scene_id}")
        role_id = str(layer.get("role_id"))
        slot = slots_by_role.get(role_id)
        if slot is None:
            raise CompositeError(f"composite layer role is stale for scene {scene_id}")
        layer_roles.append(role_id)
        if layer.get("z_index") != slot.get("z_index"):
            raise CompositeError(f"composite layer z-order mismatch for {role_id}")
        if _finite_float(layer.get("opacity"), "layer opacity") != _finite_float(
            slot.get("opacity"),
            "plan opacity",
        ):
            raise CompositeError(f"composite layer opacity mismatch for {role_id}")
        if _finite_float(
            layer.get("feather_px"),
            "layer feather_px",
        ) != _finite_float(slot.get("feather_px"), "plan feather_px"):
            raise CompositeError(f"composite layer feather mismatch for {role_id}")
        if layer.get("color_match") != slot.get("color_match"):
            raise CompositeError(f"composite layer color match mismatch for {role_id}")
        transform = _validate_transform(
            slot,
            _landmarks(slot["source_landmarks"], "source landmarks"),
            _landmarks(slot["target_landmarks"], "target landmarks"),
            slot["source_face_bbox"],
            slot["target_face_bbox"],
            slot["transform_centered"],
            slot["minimum_scale"],
        )
        try:
            layer_matrix = np.asarray(layer.get("transform_matrix"), dtype=np.float64)
        except (TypeError, ValueError) as error:
            raise CompositeError(
                f"composite layer transform is invalid for {role_id}"
            ) from error
        if layer_matrix.shape != (3, 3) or not np.allclose(
            layer_matrix,
            np.asarray(transform.matrix, dtype=np.float64),
            rtol=1e-8,
            atol=1e-8,
        ):
            raise CompositeError(f"composite layer transform mismatch for {role_id}")
        transform_record = layer.get("transform")
        if not isinstance(transform_record, Mapping) or not _numeric_equal(
            (
                _finite_float(transform_record.get("scale"), "layer scale"),
                _finite_float(
                    transform_record.get("rotation_degrees"),
                    "layer rotation",
                ),
                _finite_float(
                    transform_record.get("translate_x"),
                    "layer translate_x",
                ),
                _finite_float(
                    transform_record.get("translate_y"),
                    "layer translate_y",
                ),
            ),
            (
                transform.scale,
                transform.rotation_degrees,
                transform.translate_x,
                transform.translate_y,
            ),
        ):
            raise CompositeError(f"composite layer transform summary mismatch for {role_id}")
        if layer.get("coverage_polygons") != slot.get("coverage_polygons"):
            raise CompositeError(f"composite layer coverage mismatch for {role_id}")
        color_shift = layer.get("color_shift")
        if (
            not isinstance(color_shift, list)
            or len(color_shift) != 3
            or not all(
                math.isfinite(_finite_float(value, "color shift"))
                for value in color_shift
            )
        ):
            raise CompositeError(f"composite color match is invalid for {role_id}")
        if layer.get("color_shift") != color_shift_records.get(role_id):
            raise CompositeError(f"composite color shift summary mismatch for {role_id}")
        layer_coverage = _finite_float(
            layer.get("target_face_alpha_coverage"),
            "layer target face alpha coverage",
        )
        if layer_coverage < MIN_TARGET_FACE_ALPHA_COVERAGE:
            raise CompositeError(f"composite layer coverage is too low for {role_id}")
        for field in ("layer", "mask"):
            path = _record_path(root, layer.get(field), field)
            digest_field = f"{field}_sha256"
            if not _path_within(path, root / "scene_composites" / "layers" / scene_id):
                raise CompositeError(f"composite layer path escapes scene {scene_id}")
            if layer.get(digest_field) != _composite_file_sha256(
                path,
                f"{field} for {role_id}",
            ):
                raise CompositeError(
                    f"composite {field} SHA-256 mismatch for {role_id}"
                )
    if sorted(layer_roles) != sorted(expected_roles):
        raise CompositeError(f"composite layer cast mismatch for scene {scene_id}")

    report = _load_json_object(report_path, "composite report")
    report_core = dict(record)
    report_core.pop("composite_report_sha256", None)
    mutable_fields = {
        "status",
        "identity_qa_report",
        "identity_qa_report_sha256",
        "keyframe_sha256",
        "issues",
        "approved_keyframe",
    }
    for field in mutable_fields:
        report_core.pop(field, None)
    report_without_status = dict(report)
    report_without_status.pop("status", None)
    if report_without_status != report_core:
        raise CompositeError(f"composite report data mismatch for scene {scene_id}")

    status = str(record["status"])
    if status in {"approved", "rejected"}:
        identity_report_path = _record_path(
            root,
            record.get("identity_qa_report"),
            "identity QA report",
        )
        if not _path_within(identity_report_path, root / "keyframes" / "qa"):
            raise CompositeError(
                f"identity QA report path is invalid for scene {scene_id}"
            )
        if record.get("identity_qa_report_sha256") != _composite_file_sha256(
            identity_report_path,
            f"identity QA report for scene {scene_id}",
        ):
            raise CompositeError(
                f"identity QA report SHA-256 mismatch for scene {scene_id}"
            )
        if record.get("keyframe_sha256") != record.get("output_sha256"):
            raise CompositeError(
                f"composite keyframe SHA-256 mismatch for scene {scene_id}"
            )
        issues = record.get("issues")
        if not isinstance(issues, list) or not all(
            isinstance(issue, str) and issue
            for issue in issues
        ):
            raise CompositeError(
                f"composite QA issues are invalid for scene {scene_id}"
            )
        identity_report = _load_json_object(
            identity_report_path,
            "identity QA report",
        )
        if identity_report.get("scene_id") != scene_id:
            raise CompositeError(
                f"identity QA report scene mismatch for scene {scene_id}"
            )
        if identity_report.get("sha256") != record.get("output_sha256"):
            raise CompositeError(
                f"identity QA keyframe SHA-256 mismatch for scene {scene_id}"
            )
        identity_status = identity_report.get("status")
        if status == "approved":
            if identity_status != "approved" or issues:
                raise CompositeError(
                    f"approved composite has invalid QA evidence for scene {scene_id}"
                )
        elif identity_status not in {
            "rejected",
            "review_required",
            "missing",
            "invalid",
            "problem",
        }:
            raise CompositeError(
                f"rejected composite has invalid QA status for scene {scene_id}"
            )


def validate_composite_manifest(
    path: Path,
) -> dict[str, dict[str, Any]]:
    path = path.resolve(strict=False)
    if (
        path.name not in {"manifest.json", "pilot_manifest.json"}
        or path.parent.name != "scene_composites"
    ):
        raise CompositeError(
            "composite manifest must be scene_composites/manifest.json "
            "or scene_composites/pilot_manifest.json"
        )
    root = path.parent.parent
    value = _load_json_object(path, "composite manifest")
    if value.get("schema_version") != COMPOSITE_MANIFEST_SCHEMA_VERSION:
        raise CompositeError("composite manifest schema version is invalid")
    if value.get("composite_algorithm_version") != COMPOSITE_ALGORITHM_VERSION:
        raise CompositeError("composite manifest algorithm version is stale")
    manifest_sha256 = value.get("assets_manifest_sha256")
    if (
        not isinstance(manifest_sha256, str)
        or _SHA256_PATTERN.fullmatch(manifest_sha256) is None
    ):
        raise CompositeError("composite manifest has no valid asset manifest SHA-256")
    assets_manifest = root / "character_assets" / "manifest.json"
    if manifest_sha256 != _composite_file_sha256(
        assets_manifest,
        "asset manifest",
    ):
        raise CompositeError("composite manifest asset manifest SHA-256 is stale")
    assets, _loaded_manifest_sha256, _face_evidence = _load_manifest_evidence(
        assets_manifest
    )
    scenes = value.get("scenes")
    if not isinstance(scenes, list):
        raise CompositeError("composite manifest scenes must be a list")
    records: dict[str, dict[str, Any]] = {}
    for record in scenes:
        if not isinstance(record, dict):
            raise CompositeError("composite manifest scene must be an object")
        scene_id = record.get("scene_id")
        if scene_id in records:
            raise CompositeError(f"composite manifest has duplicate scene {scene_id}")
        _validate_composite_record(
            root,
            record,
            assets_manifest=assets_manifest,
            assets=assets,
        )
        records[str(scene_id)] = record
    return records


def _qa_report_path(
    qa_dir: Path,
    record: Mapping[str, Any],
    index: int,
) -> Path:
    name = str(record.get("name") or record.get("scene_id") or "")
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" .")
    stem = stem or f"image_{index:03d}"
    return (qa_dir / "per_image" / f"{stem}.json").resolve(strict=False)


def finalize_composite_manifest(
    manifest_path: Path,
    qa_records: Sequence[Mapping[str, Any]],
    qa_dir: Path,
) -> dict[str, Any]:
    manifest_path = manifest_path.resolve(strict=False)
    root = manifest_path.parent.parent
    qa_dir = qa_dir.resolve(strict=False)
    if not _path_within(qa_dir, root / "keyframes" / "qa"):
        raise CompositeError("keyframe QA directory is outside keyframes/qa")
    qa_by_scene: dict[str, tuple[int, Mapping[str, Any]]] = {}
    for index, qa_record in enumerate(qa_records, 1):
        if not isinstance(qa_record, Mapping):
            raise CompositeError(f"keyframe QA record {index} must be an object")
        scene_id = str(qa_record.get("scene_id") or "").strip()
        if not scene_id:
            raise CompositeError(f"keyframe QA record {index} has no scene_id")
        if scene_id in qa_by_scene:
            raise CompositeError(
                f"keyframe QA contains duplicate scene_id {scene_id}"
            )
        qa_by_scene[scene_id] = (index, qa_record)

    with _exclusive_batch_lock(root):
        original_text = manifest_path.read_text(encoding="utf-8-sig")
        document = _load_json_object(manifest_path, "composite manifest")
        records = validate_composite_manifest(manifest_path)
        expected_scene_ids = set(records)
        if set(qa_by_scene) != expected_scene_ids:
            missing = sorted(expected_scene_ids - set(qa_by_scene))
            extra = sorted(set(qa_by_scene) - expected_scene_ids)
            raise CompositeError(
                "keyframe QA scene set does not match the composite manifest: "
                f"missing={missing}, extra={extra}"
            )

        for scene in document["scenes"]:
            scene_id = str(scene["scene_id"])
            index, qa_record = qa_by_scene[scene_id]
            output_path = _record_path(root, scene.get("output"), "output")
            output_sha256 = _sha256_file(output_path)
            if output_sha256 != scene.get("output_sha256"):
                raise CompositeError(
                    f"composite output SHA-256 mismatch for scene {scene_id}"
                )
            qa_sha256 = qa_record.get("sha256")
            if qa_sha256 != output_sha256:
                raise CompositeError(
                    f"keyframe QA SHA-256 mismatch for scene {scene_id}"
                )
            qa_report_path = _qa_report_path(qa_dir, qa_record, index)
            if not _path_within(qa_report_path, qa_dir):
                raise CompositeError(
                    f"identity QA report path escapes its QA directory for scene {scene_id}"
                )
            if not qa_report_path.is_file():
                raise CompositeError(
                    f"identity QA report is missing for scene {scene_id}"
                )
            qa_status = str(qa_record.get("status") or "")
            if qa_status not in {"approved", "rejected", "review_required"}:
                raise CompositeError(
                    f"keyframe QA status is invalid for scene {scene_id}"
                )
            issues = qa_record.get("issues")
            if not isinstance(issues, list) or not all(
                isinstance(issue, str) and issue
                for issue in issues
            ):
                raise CompositeError(
                    f"keyframe QA issues are invalid for scene {scene_id}"
                )
            if qa_status == "approved" and issues:
                raise CompositeError(
                    f"approved keyframe QA report has issues for scene {scene_id}"
                )
            scene["status"] = (
                "approved" if qa_status == "approved" else "rejected"
            )
            scene["identity_qa_report"] = str(qa_report_path)
            scene["identity_qa_report_sha256"] = _sha256_file(qa_report_path)
            scene["keyframe_sha256"] = output_sha256
            scene["issues"] = list(issues)

        _atomic_text(manifest_path, _json_text(document))
        try:
            validate_composite_manifest(manifest_path)
        except BaseException:
            _atomic_text(manifest_path, original_text)
            raise
        return document


def _normalize_scene_ids(scene_ids: Sequence[str]) -> tuple[str, ...]:
    values = tuple(str(scene_id) for scene_id in scene_ids)
    duplicates = sorted(
        scene_id
        for scene_id, count in Counter(values).items()
        if count != 1
    )
    if duplicates:
        raise CompositeError(
            "composite batch contains duplicate scene IDs: "
            + ",".join(duplicates)
        )
    unknown = sorted(set(values) - set(COMPOSITE_SCENE_IDS))
    if unknown:
        raise CompositeError(
            "composite batch contains unknown scene IDs: "
            + ",".join(unknown)
        )
    if not values:
        raise CompositeError("composite batch must contain at least one scene")
    return values


def _validate_scene_catalog() -> None:
    canonical_ids = tuple(sorted(CAST_BY_SCENE))
    if canonical_ids != COMPOSITE_SCENE_IDS:
        raise CompositeError(
            "canonical scene catalog must contain exactly scenes 01 through 60"
        )


def _require_pilot_gate(root: Path) -> Any:
    try:
        from scripts import build_609_quality_v2 as production_builder
    except ImportError as error:
        raise CompositeError("Pilot gate implementation is unavailable") from error
    gate = getattr(production_builder, "require_pilot_gate", None)
    if not callable(gate):
        raise CompositeError("Pilot gate is unavailable; after_pilot fails closed")
    try:
        result = gate(root)
    except Exception as error:
        raise CompositeError(f"Pilot gate is not approved: {error}") from error
    if not isinstance(result, Mapping):
        raise CompositeError("Pilot gate returned invalid evidence")
    gate_scene_ids = result.get("scene_ids")
    if (
        result.get("status") != "approved"
        or not isinstance(gate_scene_ids, Sequence)
        or isinstance(gate_scene_ids, (str, bytes))
        or tuple(str(scene_id) for scene_id in gate_scene_ids) != PILOT_SCENES
    ):
        raise CompositeError("Pilot gate is not approved for scenes 18,45,58")
    return result


def render_batch(
    root: Path,
    *,
    scene_ids: Sequence[str],
    after_pilot: bool,
    prepare_plans: Callable[[], None] | None = None,
) -> dict[str, Any]:
    root = root.resolve(strict=False)
    if _path_is_v1_output(root):
        raise CompositeError("composite batch cannot run under 609_quality_v1")
    if not _path_is_v2_output(root):
        raise CompositeError(
            "composite batch root must be productions/609_quality_v2"
        )
    _validate_scene_catalog()
    normalized_ids = _normalize_scene_ids(scene_ids)
    if prepare_plans is not None:
        if not callable(prepare_plans):
            raise CompositeError("composite batch plan preparer must be callable")
        if not after_pilot:
            raise CompositeError(
                "composite batch plan preparer requires Pilot approval"
            )
    if after_pilot:
        _require_pilot_gate(root)

    with _exclusive_batch_lock(root):
        if after_pilot:
            _require_pilot_gate(root)
        _recover_incomplete_transactions(root)
        if prepare_plans is not None:
            prepare_plans()
        assets_manifest = root / "character_assets" / "manifest.json"
        plans_root = root / "scene_composites" / "plans"
        manifest_path = root / "scene_composites" / "manifest.json"

        existing: dict[str, Any] = {}
        if manifest_path.is_file():
            try:
                current = _load_json_object(manifest_path, "composite manifest")
                validate_composite_manifest(manifest_path)
            except CompositeError:
                if after_pilot:
                    raise
            else:
                existing = {
                    str(record["scene_id"]): record
                    for record in current["scenes"]
                }

        contexts: dict[str, _RenderContext] = {}
        for scene_id in normalized_ids:
            context = _preflight_render_scene(
                plans_root / f"{scene_id}.json",
                assets_manifest,
                root / "keyframes" / f"{scene_id}.png",
                root / "scene_composites" / "layers" / scene_id,
            )
            if context.scene_id != scene_id:
                raise CompositeError(
                    f"scene plan ID mismatch: expected {scene_id}, "
                    f"got {context.scene_id}"
                )
            contexts[scene_id] = context

        staging_dir = _create_staging_dir(root, "batch")
        try:
            rendered: dict[str, Any] = {}
            artifacts: list[_StagedArtifact] = []
            for scene_id in normalized_ids:
                record, scene_artifacts = _render_preflighted_scene(
                    contexts[scene_id],
                    staging_dir / scene_id,
                )
                rendered[scene_id] = record
                artifacts.extend(scene_artifacts)

            merged = dict(existing)
            merged.update(rendered)
            document = {
                "schema_version": COMPOSITE_MANIFEST_SCHEMA_VERSION,
                "composite_algorithm_version": COMPOSITE_ALGORITHM_VERSION,
                "assets_manifest_sha256": _sha256_file(assets_manifest),
                "scenes": [
                    merged[scene_id]
                    for scene_id in sorted(merged)
                ],
            }
            staged_manifest = staging_dir / "manifest.json"
            _atomic_text(staged_manifest, _json_text(document))
            artifacts.append(_StagedArtifact(staged_manifest, manifest_path))
            expected_scene_ids = tuple(sorted(merged))

            def validate_batch() -> None:
                records = validate_composite_manifest(manifest_path)
                if tuple(sorted(records)) != expected_scene_ids:
                    raise CompositeError(
                        "composite manifest scene set changed during publication"
                    )

            _publish_staged_artifacts(
                root,
                artifacts,
                staging_dir=staging_dir,
                validator=validate_batch,
            )
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)

    return document

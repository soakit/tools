from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
import cv2
from PIL import Image, ImageDraw, ImageFilter, ImageOps, UnidentifiedImageError

try:
    from scripts import identity_qa
except ImportError:  # Direct CLI execution.
    import identity_qa  # type: ignore[no-redef]


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_SIZE = (736, 1312)
TARGET_RATIO = OUTPUT_SIZE[0] / OUTPUT_SIZE[1]
CONTENT_SCALE = 0.92
IDENTITY_SIMILARITY_FLOOR = 0.40
NEAR_WHITE_LUMA = 245
NEAR_WHITE_FRACTION = 0.95
MIN_SUBJECT_HEIGHT_RATIO = 0.72
MIN_SUBJECT_COVERAGE = 0.04
MAX_SUBJECT_COVERAGE = 0.72
SUBJECT_RGB_DISTANCE = 28
FaceDetection = identity_qa.FaceDetection


class FigureProductionError(RuntimeError):
    pass


@dataclass(frozen=True)
class FigureTask:
    base_name: str
    prompt: str
    size: str
    negative_prompt: str
    reference: Path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_manifest(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = set(reader.fieldnames or [])
        missing = {"name", "prompt", "size", "negative_prompt"} - fields
        if missing:
            raise FigureProductionError(
                f"manifest {path} is missing columns: {', '.join(sorted(missing))}"
            )
        rows = [
            {
                str(key): (value or "").strip()
                for key, value in row.items()
                if key is not None
            }
            for row in reader
        ]
    if not rows:
        raise FigureProductionError(f"manifest {path} has no rows")
    names = [row["name"] for row in rows]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise FigureProductionError(
            f"manifest {path} has duplicate names: {', '.join(duplicates)}"
        )
    return rows


def build_candidate_rows(
    rows: Sequence[Mapping[str, str]],
    reference_dir: Path,
    *,
    candidate_count: int = 3,
    include_names: Iterable[str] | None = None,
    exclude_names: Iterable[str] | None = None,
    request_size: str | None = None,
) -> list[dict[str, str]]:
    if candidate_count < 1:
        raise ValueError("candidate_count must be positive")
    include = set(include_names) if include_names is not None else None
    exclude = set(exclude_names or ())
    selected = [
        row
        for row in rows
        if (include is None or row["name"] in include)
        and row["name"] not in exclude
    ]
    missing_includes = sorted(include - {row["name"] for row in rows}) if include else []
    if missing_includes:
        raise FigureProductionError(
            "include names are absent from manifest: " + ", ".join(missing_includes)
        )
    planned: list[dict[str, str]] = []
    reference_dir = reference_dir.resolve()
    for index, row in enumerate(selected, 1):
        base_name = row["name"]
        reference = reference_dir / f"{base_name}.png"
        if not reference.is_file():
            raise FigureProductionError(
                f"canonical stage head is missing for {base_name}: {reference}"
            )
        for candidate in range(1, candidate_count + 1):
            planned.append(
                {
                    "name": f"{index:03d}_{base_name}__c{candidate:02d}",
                    "base_name": base_name,
                    "variant": f"c{candidate:02d}",
                    "prompt": row["prompt"],
                    "size": request_size or row["size"],
                    "negative_prompt": row["negative_prompt"],
                    "ref_image": str(reference),
                }
            )
    return planned


def partition_candidate_rows(
    rows: Sequence[Mapping[str, str]],
    partition_count: int,
) -> list[list[dict[str, str]]]:
    if partition_count < 1:
        raise ValueError("partition_count must be positive")
    grouped: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        base_name = str(row.get("base_name") or "").strip()
        if not base_name:
            raise FigureProductionError("candidate row has no base_name")
        grouped.setdefault(base_name, []).append(dict(row))
    partitions: list[list[dict[str, str]]] = [[] for _ in range(partition_count)]
    for index, base_name in enumerate(sorted(grouped)):
        partitions[index % partition_count].extend(grouped[base_name])
    return partitions


def retry_base_names(report: Mapping[str, Any]) -> list[str]:
    unselected = report.get("unselected_bases")
    if not isinstance(unselected, list):
        raise FigureProductionError("retry report has no unselected_bases list")
    names = {
        str(name).strip()
        for name in unselected
        if isinstance(name, str) and name.strip()
    }
    return sorted(names)


def write_candidate_manifest(path: Path, rows: Sequence[Mapping[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "name",
        "base_name",
        "variant",
        "prompt",
        "size",
        "negative_prompt",
        "ref_image",
    ]
    temporary = path.with_name(f".{path.name}.{os.getpid()}.part")
    try:
        with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _center_crop_to_ratio(image: Image.Image) -> tuple[Image.Image, tuple[int, int, int, int]]:
    width, height = image.size
    image_ratio = width / height
    if image_ratio > TARGET_RATIO:
        crop_width = max(1, round(height * TARGET_RATIO))
        left = (width - crop_width) // 2
        box = (left, 0, left + crop_width, height)
    else:
        crop_height = max(1, round(width / TARGET_RATIO))
        top = (height - crop_height) // 2
        box = (0, top, width, top + crop_height)
    return image.crop(box), box


def normalize_figure_image(
    source: Path,
    output: Path,
) -> dict[str, Any]:
    try:
        with Image.open(source) as opened:
            opened.load()
            image = opened.convert("RGBA")
    except (UnidentifiedImageError, OSError, ValueError) as error:
        raise FigureProductionError(
            f"candidate is not a valid image: {source}: {error}"
        ) from error
    try:
        cropped, crop_box = _center_crop_to_ratio(image)
        try:
            resized = cropped.resize(
                OUTPUT_SIZE,
                Image.Resampling.LANCZOS,
            )
        finally:
            cropped.close()
        content_size = (
            max(1, round(OUTPUT_SIZE[0] * CONTENT_SCALE)),
            max(1, round(OUTPUT_SIZE[1] * CONTENT_SCALE)),
        )
        content = resized.resize(content_size, Image.Resampling.LANCZOS)
        values = np.asarray(content, dtype=np.uint8)
        background = tuple(
            int(value) for value in np.median(_border_pixels(values[:, :, :3]), axis=0)
        )
        normalized = Image.new("RGBA", OUTPUT_SIZE, (*background, 255))
        try:
            offset = (
                (OUTPUT_SIZE[0] - content_size[0]) // 2,
                (OUTPUT_SIZE[1] - content_size[1]) // 2,
            )
            normalized.alpha_composite(content, offset)
        finally:
            content.close()
            resized.close()
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_name(f".{output.name}.{os.getpid()}.part")
        try:
            normalized.save(temporary, format="PNG")
            os.replace(temporary, output)
        finally:
            normalized.close()
            temporary.unlink(missing_ok=True)
        metadata = {
            "source": str(source),
            "output": str(output),
            "source_size": list(image.size),
            "crop_box": list(crop_box),
            "target_size": list(OUTPUT_SIZE),
            "content_size": list(content_size),
            "content_offset": list(offset),
            "content_scale": CONTENT_SCALE,
            "canvas_background_rgb": list(background),
            "sha256": _sha256(output),
        }
    finally:
        image.close()
    return metadata


def normalize_figure_background(path: Path) -> dict[str, Any]:
    try:
        with Image.open(path) as opened:
            opened.load()
            rgba = opened.convert("RGBA")
    except (UnidentifiedImageError, OSError, ValueError) as error:
        raise FigureProductionError(
            f"figure background cannot be normalized: {path}: {error}"
        ) from error
    try:
        if rgba.size != OUTPUT_SIZE:
            raise FigureProductionError(
                f"figure background target has wrong size: {path}: {rgba.size}"
            )
        alpha = rgba.getchannel("A")
        rgb = rgba.convert("RGB")
        try:
            values = np.asarray(rgb, dtype=np.uint8)
            target = np.asarray((157, 156, 150), dtype=np.uint8)
            border = _border_pixels(values)
            changed = 0
            if not np.all(border == target):
                background = np.median(border, axis=0)
                candidate = (
                    np.max(
                        np.abs(
                            values.astype(np.int16)
                            - background.astype(np.int16)
                        ),
                        axis=2,
                    )
                    <= 64
                )
                _, labels = cv2.connectedComponents(
                    candidate.astype(np.uint8),
                    connectivity=4,
                )
                border_labels = set(
                    np.concatenate(
                        (
                            labels[0],
                            labels[-1],
                            labels[:, 0],
                            labels[:, -1],
                        )
                    ).tolist()
                )
                border_labels.discard(0)
                background_mask = np.isin(labels, list(border_labels))
                changed = int(
                    np.count_nonzero(
                        background_mask & np.any(values != target, axis=2)
                    )
                )
                if changed and border_labels:
                    result_values = values.copy()
                    result_values[background_mask] = target
                    normalized_rgb = Image.fromarray(result_values, mode="RGB")
                    try:
                        normalized = normalized_rgb.convert("RGBA")
                        try:
                            normalized.putalpha(alpha)
                            temporary = path.with_name(
                                f".{path.name}.{os.getpid()}.part"
                            )
                            try:
                                normalized.save(temporary, format="PNG")
                                os.replace(temporary, path)
                            finally:
                                temporary.unlink(missing_ok=True)
                        finally:
                            normalized.close()
                    finally:
                        normalized_rgb.close()
        finally:
            rgb.close()
            alpha.close()
    finally:
        rgba.close()
    return {
        "path": str(path),
        "changed": bool(changed),
        "pixels": changed,
        "target_rgb": [157, 156, 150],
        "size": list(OUTPUT_SIZE),
        "mode": "RGBA",
        "sha256": _sha256(path),
    }


def _border_pixels(values: np.ndarray) -> np.ndarray:
    height, width, _ = values.shape
    margin = max(2, round(min(width, height) * 0.03))
    return np.concatenate(
        (
            values[:margin].reshape(-1, 3),
            values[-margin:].reshape(-1, 3),
            values[margin:-margin, :margin].reshape(-1, 3),
            values[margin:-margin, -margin:].reshape(-1, 3),
        ),
        axis=0,
    )


def figure_metrics(path: Path) -> dict[str, Any]:
    try:
        with Image.open(path) as opened:
            opened.load()
            if opened.size != OUTPUT_SIZE:
                raise FigureProductionError(
                    f"figure must be {OUTPUT_SIZE[0]}x{OUTPUT_SIZE[1]}: "
                    f"{path} is {opened.size[0]}x{opened.size[1]}"
                )
            if opened.mode != "RGBA":
                raise FigureProductionError(
                    f"figure must be RGBA: {path} is {opened.mode}"
                )
            rgba = opened.copy()
    except (UnidentifiedImageError, OSError, ValueError) as error:
        raise FigureProductionError(f"figure cannot be decoded: {path}: {error}") from error
    try:
        values = np.asarray(rgba, dtype=np.uint8)
    finally:
        rgba.close()
    rgb = values[:, :, :3]
    alpha = values[:, :, 3]
    border = _border_pixels(rgb)
    background = tuple(int(value) for value in np.median(border, axis=0))
    distance = np.max(
        np.abs(rgb.astype(np.int16) - np.asarray(background, dtype=np.int16)),
        axis=2,
    )
    subject = (distance > SUBJECT_RGB_DISTANCE) & (alpha > 0)
    ys, xs = np.nonzero(subject)
    if xs.size:
        bbox = [int(xs.min()), int(ys.min()), int(xs.max() + 1), int(ys.max() + 1)]
        subject_height_ratio = round((bbox[3] - bbox[1]) / OUTPUT_SIZE[1], 6)
        subject_coverage = round(float(subject.mean()), 6)
        top_margin = bbox[1]
        bottom_margin = OUTPUT_SIZE[1] - bbox[3]
    else:
        bbox = None
        subject_height_ratio = 0.0
        subject_coverage = 0.0
        top_margin = OUTPUT_SIZE[1]
        bottom_margin = OUTPUT_SIZE[1]
    luminance = (
        0.2126 * border[:, 0]
        + 0.7152 * border[:, 1]
        + 0.0722 * border[:, 2]
    )
    near_white_fraction = round(
        float(np.count_nonzero(luminance >= NEAR_WHITE_LUMA) / luminance.size),
        6,
    )
    issues: list[str] = []
    if near_white_fraction >= NEAR_WHITE_FRACTION:
        issues.append("near_white_background")
    if bbox is None:
        issues.append("empty_subject")
    else:
        if subject_height_ratio < MIN_SUBJECT_HEIGHT_RATIO:
            issues.append("short_subject")
        if subject_coverage < MIN_SUBJECT_COVERAGE:
            issues.append("subject_too_small")
        if subject_coverage > MAX_SUBJECT_COVERAGE:
            issues.append("subject_background_rectangle")
        if top_margin < 4:
            issues.append("top_edge_contact")
        if bottom_margin < 4:
            issues.append("bottom_edge_contact")
    return {
        "path": str(path),
        "size": list(OUTPUT_SIZE),
        "mode": "RGBA",
        "background_rgb": list(background),
        "near_white_fraction": near_white_fraction,
        "subject_bbox": bbox,
        "subject_height_ratio": subject_height_ratio,
        "subject_coverage": subject_coverage,
        "top_margin": top_margin,
        "bottom_margin": bottom_margin,
        "issues": issues,
        "accepted": not issues,
        "sha256": _sha256(path),
    }


def _context_box(
    bbox: Sequence[float],
    image_size: tuple[int, int],
    padding: float,
) -> tuple[int, int, int, int]:
    if len(bbox) != 4:
        raise ValueError("face bbox must contain four values")
    width = bbox[2] - bbox[0]
    height = bbox[3] - bbox[1]
    if width <= 0 or height <= 0 or padding < 0:
        raise ValueError("face bbox and padding must be positive")
    left = max(0, math.floor(bbox[0] - width * padding))
    top = max(0, math.floor(bbox[1] - height * padding))
    right = min(image_size[0], math.ceil(bbox[2] + width * padding))
    bottom = min(image_size[1], math.ceil(bbox[3] + height * padding))
    if right <= left or bottom <= top:
        raise ValueError("expanded face context is empty")
    return left, top, right, bottom


def composite_face_patch(
    target: Image.Image,
    source: Image.Image,
    source_face: FaceDetection,
    target_face: FaceDetection,
    *,
    padding: float,
    mask_scale: float,
    blur: float,
) -> Image.Image:
    if not 0 < mask_scale <= 1:
        raise ValueError("mask_scale must be in (0, 1]")
    if blur < 0:
        raise ValueError("blur must be non-negative")
    source_box = _context_box(source_face.bbox, source.size, padding)
    target_box = _context_box(target_face.bbox, target.size, padding)
    source_context = source.crop(source_box).convert("RGB")
    target_width = target_box[2] - target_box[0]
    target_height = target_box[3] - target_box[1]
    source_landmarks = np.asarray(source_face.landmarks, dtype=np.float64)
    target_landmarks = np.asarray(target_face.landmarks, dtype=np.float64)
    source_landmarks[:, 0] -= source_box[0]
    source_landmarks[:, 1] -= source_box[1]
    target_landmarks[:, 0] -= target_box[0]
    target_landmarks[:, 1] -= target_box[1]
    transform = identity_qa._umeyama_transform(
        source_landmarks,
        target_landmarks,
    )
    inverse = np.linalg.inv(transform)
    warped = source_context.transform(
        (target_width, target_height),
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
    mask = Image.new("L", (target_width, target_height), 0)
    inset_x = round(target_width * (1.0 - mask_scale) * 0.5)
    inset_y = round(target_height * (1.0 - mask_scale) * 0.5)
    ImageDraw.Draw(mask).ellipse(
        (inset_x, inset_y, target_width - 1 - inset_x, target_height - 1 - inset_y),
        fill=255,
    )
    if blur:
        mask = mask.filter(ImageFilter.GaussianBlur(blur))
    result = target.convert("RGB")
    try:
        result.paste(warped, target_box[:2], mask)
    except BaseException:
        result.close()
        raise
    finally:
        mask.close()
        warped.close()
        source_context.close()
    return result


def select_candidates(
    candidates: Sequence[Mapping[str, Any]],
    *,
    min_similarity: float = IDENTITY_SIMILARITY_FLOOR,
) -> dict[str, dict[str, Any]]:
    if min_similarity < IDENTITY_SIMILARITY_FLOOR:
        raise ValueError(
            f"min_similarity cannot be below the fixed floor "
            f"{IDENTITY_SIMILARITY_FLOOR}"
        )
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for candidate in candidates:
        base_name = str(candidate.get("base_name") or "").strip()
        if not base_name:
            raise FigureProductionError("candidate has no base_name")
        grouped.setdefault(base_name, []).append(candidate)
    selected: dict[str, dict[str, Any]] = {}
    for base_name, group in grouped.items():
        def identity_score(candidate: Mapping[str, Any]) -> float:
            value = candidate.get("identity_similarity")
            if not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                return -math.inf
            return float(value)

        eligible = [
            candidate
            for candidate in group
            if bool(candidate.get("metrics", {}).get("accepted"))
            and identity_score(candidate) >= min_similarity
        ]
        if not eligible:
            continue
        best = max(
            eligible,
            key=lambda candidate: (
                identity_score(candidate),
                float(
                    candidate.get("metrics", {}).get(
                        "subject_height_ratio",
                        0.0,
                    )
                ),
            ),
        )
        selected[base_name] = dict(best)
    return selected


def identity_decision(
    scores: Mapping[str, float],
    *,
    target: str,
    min_similarity: float = IDENTITY_SIMILARITY_FLOOR,
    min_margin: float = 0.05,
) -> dict[str, Any]:
    if target not in scores:
        raise FigureProductionError(f"identity scores do not contain {target}")
    ranked = sorted(
        ((str(role_id), float(score)) for role_id, score in scores.items()),
        key=lambda item: item[1],
        reverse=True,
    )
    target_similarity = float(scores[target])
    excluded_second = {target, ranked[0][0]}
    second_role, second_similarity = next(
        (
            (role_id, score)
            for role_id, score in ranked
            if role_id not in excluded_second
        ),
        (None, -math.inf),
    )
    margin = (
        target_similarity - second_similarity
        if second_role is not None
        else math.inf
    )
    issues: list[str] = []
    if ranked[0][0] != target:
        issues.append(f"wrong_identity:{ranked[0][0]}")
    if target_similarity < min_similarity:
        issues.append("identity_similarity_below_threshold")
    if margin < min_margin:
        issues.append("identity_margin_below_threshold")
    return {
        "target": target,
        "similarity": target_similarity,
        "margin": margin,
        "best_role": ranked[0][0],
        "best_similarity": ranked[0][1],
        "second_role": second_role,
        "second_similarity": second_similarity,
        "issues": issues,
        "accepted": not issues,
    }


def _ensure_identity_models(model_dir: Path) -> None:
    try:
        import onnxruntime

        onnxruntime.set_default_logger_severity(3)
    except ImportError:
        pass
    for spec in (identity_qa.YUNET, identity_qa.SFACE):
        identity_qa.ensure_model(
            model_dir / str(spec["name"]),
            url=str(spec["url"]),
            expected_bytes=int(spec["bytes"]),
            expected_sha256=str(spec["sha256"]),
        )


def _embedding_for_path(
    path: Path,
    *,
    detector: Any,
    recognizer: Any,
    single_face: bool,
) -> tuple[np.ndarray, dict[str, Any]]:
    try:
        with Image.open(path) as opened:
            opened.load()
            image = opened.convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError) as error:
        raise FigureProductionError(f"identity image cannot be decoded: {path}: {error}") from error
    try:
        detection, embedding, detection_count = _embedding_from_image(
            image,
            detector=detector,
            recognizer=recognizer,
            single_face=single_face,
            label=str(path),
        )
        return embedding, {
            "detection": {
                "bbox": list(detection.bbox),
                "landmarks": [list(point) for point in detection.landmarks],
                "score": detection.score,
            },
            "detection_count": detection_count,
        }
    finally:
        image.close()


def _embedding_from_image(
    image: Image.Image,
    *,
    detector: Any,
    recognizer: Any,
    single_face: bool,
    label: str,
) -> tuple[FaceDetection, np.ndarray, int]:
    detections = identity_qa.detect_faces(
        image,
        detector,
        score_threshold=0.35,
        min_face_pixels=32,
    )
    if not detections:
        raise FigureProductionError(f"identity image has no qualifying face: {label}")
    ranked = sorted(
        detections,
        key=lambda item: (
            (item.bbox[2] - item.bbox[0])
            * (item.bbox[3] - item.bbox[1]),
            item.score,
        ),
        reverse=True,
    )
    detection = ranked[0]
    if single_face and len(ranked) > 1:
        largest_area = (
            (detection.bbox[2] - detection.bbox[0])
            * (detection.bbox[3] - detection.bbox[1])
        )
        second_area = (
            (ranked[1].bbox[2] - ranked[1].bbox[0])
            * (ranked[1].bbox[3] - ranked[1].bbox[1])
        )
        if largest_area <= 0 or second_area / largest_area >= 0.35:
            raise FigureProductionError(f"identity image has competing faces: {label}")
    aligned = identity_qa.align_face(image, detection.landmarks)
    try:
        embedding = identity_qa._sface_embedding(aligned, recognizer)
    finally:
        aligned.close()
    return detection, embedding, len(detections)


def build_head_embeddings(
    head_paths: Mapping[str, Path],
    model_dir: Path,
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    _ensure_identity_models(model_dir)
    detector = identity_qa._onnx_session(model_dir / identity_qa.YUNET["name"])
    recognizer = identity_qa._onnx_session(model_dir / identity_qa.SFACE["name"])
    embeddings: dict[str, np.ndarray] = {}
    details: dict[str, Any] = {}
    for name, path in sorted(head_paths.items()):
        embedding, metadata = _embedding_for_path(
            path,
            detector=detector,
            recognizer=recognizer,
            single_face=False,
        )
        embeddings[name] = embedding
        details[name] = {
            **metadata,
            "path": str(path),
            "sha256": _sha256(path),
        }
    return embeddings, {
        "detector": "YuNet multi-scale score>=0.35",
        "recognizer": "SFace cosine",
        "heads": details,
    }


def evaluate_figure_identity(
    figure: Path,
    *,
    target: str,
    head_embeddings: Mapping[str, np.ndarray],
    model_dir: Path,
    min_similarity: float = IDENTITY_SIMILARITY_FLOOR,
    min_margin: float = 0.05,
    allow_competing: bool = False,
) -> dict[str, Any]:
    detector = identity_qa._onnx_session(model_dir / identity_qa.YUNET["name"])
    recognizer = identity_qa._onnx_session(model_dir / identity_qa.SFACE["name"])
    if allow_competing:
        try:
            with Image.open(figure) as opened:
                opened.load()
                image = opened.convert("RGB")
        except (UnidentifiedImageError, OSError, ValueError) as error:
            raise FigureProductionError(
                f"identity image cannot be decoded: {figure}: {error}"
            ) from error
        try:
            detections = identity_qa.detect_faces(
                image,
                detector,
                score_threshold=0.35,
                min_face_pixels=32,
            )
            if not detections:
                raise FigureProductionError(
                    f"identity image has no qualifying face: {figure}"
                )
            best_candidate: dict[str, Any] | None = None
            for detection in detections:
                aligned = identity_qa.align_face(image, detection.landmarks)
                try:
                    embedding = identity_qa._sface_embedding(aligned, recognizer)
                finally:
                    aligned.close()
                scores = _identity_scores(embedding, head_embeddings)
                decision = identity_decision(
                    scores,
                    target=target,
                    min_similarity=min_similarity,
                    min_margin=min_margin,
                )
                candidate = {
                    **decision,
                    "detection": {
                        "bbox": list(detection.bbox),
                        "landmarks": [list(point) for point in detection.landmarks],
                        "score": detection.score,
                    },
                    "detection_count": len(detections),
                }
                if (
                    best_candidate is None
                    or float(candidate["similarity"])
                    > float(best_candidate["similarity"])
                ):
                    best_candidate = candidate
            if best_candidate is None:
                raise FigureProductionError(
                    f"identity image has no usable face: {figure}"
                )
            return best_candidate
        finally:
            image.close()
    embedding, metadata = _embedding_for_path(
        figure,
        detector=detector,
        recognizer=recognizer,
        single_face=not allow_competing,
    )
    scores = {
        role_id: identity_qa.cosine_similarity(embedding, candidate)
        for role_id, candidate in head_embeddings.items()
    }
    decision = identity_decision(
        scores,
        target=target,
        min_similarity=min_similarity,
        min_margin=min_margin,
    )
    return {**decision, **metadata}


def _identity_scores(
    embedding: np.ndarray,
    head_embeddings: Mapping[str, np.ndarray],
) -> dict[str, float]:
    return {
        role_id: identity_qa.cosine_similarity(embedding, candidate)
        for role_id, candidate in head_embeddings.items()
    }


def _save_rgba_like(image: Image.Image, source_alpha: Image.Image, output: Path) -> None:
    rgba = image.convert("RGBA")
    try:
        rgba.putalpha(source_alpha)
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_name(f".{output.name}.{os.getpid()}.part")
        try:
            rgba.save(temporary, format="PNG")
            os.replace(temporary, output)
        finally:
            temporary.unlink(missing_ok=True)
    finally:
        rgba.close()


def lock_face_to_head(
    target_path: Path,
    head_path: Path,
    output_path: Path,
    *,
    target_name: str,
    head_embeddings: Mapping[str, np.ndarray],
    model_dir: Path,
    min_similarity: float = IDENTITY_SIMILARITY_FLOOR,
    min_margin: float = 0.05,
) -> dict[str, Any]:
    detector = identity_qa._onnx_session(model_dir / identity_qa.YUNET["name"])
    recognizer = identity_qa._onnx_session(model_dir / identity_qa.SFACE["name"])
    try:
        with Image.open(target_path) as opened_target:
            opened_target.load()
            target = opened_target.convert("RGBA")
        with Image.open(head_path) as opened_head:
            opened_head.load()
            head = opened_head.convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError) as error:
        raise FigureProductionError(f"face-lock image cannot be decoded: {error}") from error
    try:
        alpha = target.getchannel("A")
        target_rgb = target.convert("RGB")
        try:
            target_face, baseline_embedding, _ = _embedding_from_image(
                target_rgb,
                detector=detector,
                recognizer=recognizer,
                single_face=False,
                label=str(target_path),
            )
            source_face, _, _ = _embedding_from_image(
                head,
                detector=detector,
                recognizer=recognizer,
                single_face=False,
                label=str(head_path),
            )
            baseline_scores = _identity_scores(baseline_embedding, head_embeddings)
            baseline = identity_decision(
                baseline_scores,
                target=target_name,
                min_similarity=min_similarity,
                min_margin=min_margin,
            )
            variants = (
                (0.30, 0.76, 1.5),
                (0.40, 0.84, 2.5),
                (0.50, 0.92, 4.0),
                (0.65, 0.98, 5.0),
            )
            attempts: list[dict[str, Any]] = []
            best_image: Image.Image | None = None
            best_score = -math.inf
            for padding, mask_scale, blur in variants:
                locked = composite_face_patch(
                    target_rgb,
                    head,
                    source_face,
                    target_face,
                    padding=padding,
                    mask_scale=mask_scale,
                    blur=blur,
                )
                try:
                    try:
                        _, embedding, detection_count = _embedding_from_image(
                            locked,
                            detector=detector,
                            recognizer=recognizer,
                            single_face=False,
                            label=f"{target_path} lock {padding}/{mask_scale}/{blur}",
                        )
                    except FigureProductionError as error:
                        attempts.append(
                            {
                                "padding": padding,
                                "mask_scale": mask_scale,
                                "blur": blur,
                                "status": "rejected",
                                "issues": [str(error)],
                                "similarity": None,
                                "margin": None,
                                "accepted": False,
                            }
                        )
                        continue
                    scores = _identity_scores(embedding, head_embeddings)
                    decision = identity_decision(
                        scores,
                        target=target_name,
                        min_similarity=min_similarity,
                        min_margin=min_margin,
                    )
                    attempts.append(
                        {
                            "padding": padding,
                            "mask_scale": mask_scale,
                            "blur": blur,
                            "detection_count": detection_count,
                            **decision,
                        }
                    )
                    score = float(decision["similarity"])
                    if best_image is None or score > best_score:
                        if best_image is not None:
                            best_image.close()
                        best_image = locked.copy()
                        best_score = score
                finally:
                    locked.close()
            if best_image is None:
                raise FigureProductionError(
                    f"face lock produced no usable variant: {target_path}"
                )
            best = max(
                attempts,
                key=lambda attempt: (
                    float(attempt.get("similarity") or -math.inf),
                    float(attempt.get("margin") or -math.inf),
                ),
            )
            baseline_similarity = float(baseline.get("similarity") or -math.inf)
            best_similarity = float(best.get("similarity") or -math.inf)
            improved = best_similarity > baseline_similarity + 0.005
            if improved:
                _save_rgba_like(best_image, alpha, output_path)
            best_image.close()
            return {
                "status": "accepted" if improved and best["accepted"] else "improved" if improved else "rejected",
                "baseline": baseline,
                "attempts": attempts,
                "best": best,
                "improvement": best_similarity - baseline_similarity,
                "output": str(output_path) if improved else str(target_path),
                "output_sha256": _sha256(output_path) if improved else _sha256(target_path),
            }
        finally:
            target_rgb.close()
            alpha.close()
    finally:
        target.close()
        head.close()


def face_lock_is_safe(
    *,
    strict_identity: Mapping[str, Any],
    metrics: Mapping[str, Any],
) -> bool:
    return bool(
        strict_identity.get("accepted")
        and metrics.get("accepted")
    )


def _candidate_result(
    row: Mapping[str, str],
    candidate_path: Path,
    normalized_path: Path,
    *,
    head_embeddings: Mapping[str, np.ndarray],
    model_dir: Path,
    face_lock: bool,
) -> dict[str, Any]:
    normalization = normalize_figure_image(candidate_path, normalized_path)
    metrics = figure_metrics(normalized_path)
    try:
        identity = evaluate_figure_identity(
            normalized_path,
            target=row["base_name"],
            head_embeddings=head_embeddings,
            model_dir=model_dir,
        )
    except FigureProductionError as error:
        identity = {
            "accepted": False,
            "issues": [str(error)],
            "similarity": None,
            "margin": None,
        }
    lock_report = None
    final_normalized = normalized_path
    if face_lock and not identity.get("accepted", False):
        try:
            lock_report = lock_face_to_head(
                normalized_path,
                Path(row["ref_image"]),
                normalized_path.parent / "locked" / f"{row['name']}.png",
                target_name=row["base_name"],
                head_embeddings=head_embeddings,
                model_dir=model_dir,
            )
        except FigureProductionError as error:
            lock_report = {
                "status": "rejected",
                "issues": [str(error)],
                "improvement": 0.0,
            }
        if (
            float(lock_report.get("improvement") or 0.0) > 0.005
            and isinstance(lock_report.get("best"), Mapping)
        ):
            locked_path = Path(str(lock_report["output"]))
            try:
                strict_identity = evaluate_figure_identity(
                    locked_path,
                    target=row["base_name"],
                    head_embeddings=head_embeddings,
                    model_dir=model_dir,
                )
            except FigureProductionError as error:
                strict_identity = {
                    "accepted": False,
                    "issues": [str(error)],
                }
            if face_lock_is_safe(
                strict_identity=strict_identity,
                metrics=metrics,
            ):
                final_normalized = locked_path
                identity = {
                    **strict_identity,
                    "face_lock": True,
                }
            else:
                lock_report = {
                    **lock_report,
                    "status": "rejected_competing_faces",
                    "strict_recheck": strict_identity,
                }
    issues = [*metrics["issues"], *identity.get("issues", [])]
    return {
        "base_name": row["base_name"],
        "candidate": row["name"],
        "source": str(candidate_path),
        "normalized": str(normalized_path),
        "final_normalized": str(final_normalized),
        "normalization": normalization,
        "metrics": metrics,
        "identity": identity,
        "face_lock": lock_report,
        "identity_similarity": identity.get("similarity"),
        "identity_margin": identity.get("margin"),
        "accepted": metrics["accepted"] and identity.get("accepted", False),
        "issues": issues,
        "normalized_sha256": _sha256(normalized_path),
    }


def _find_candidate(work_dir: Path, candidate_name: str) -> Path | None:
    for agent_dir in sorted(work_dir.glob("agent_*")):
        candidate = agent_dir / f"{candidate_name}.png"
        if candidate.is_file():
            return candidate
    candidate = work_dir / "candidate_images" / f"{candidate_name}.png"
    return candidate if candidate.is_file() else None


def _copy_atomic(source: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.{os.getpid()}.part")
    try:
        shutil.copyfile(source, temporary)
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)


def package_candidates(
    *,
    work_dir: Path,
    assets_dir: Path,
    existing_assets_dir: Path,
    model_dir: Path,
    install: bool,
    face_lock: bool = False,
) -> dict[str, Any]:
    plan_path = work_dir / "plan.json"
    manifest_path = work_dir / "all_candidates.csv"
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    rows = read_manifest(manifest_path)
    head_paths = {
        row["base_name"]: Path(row["ref_image"])
        for row in rows
    }
    head_embeddings, identity_metadata = build_head_embeddings(
        head_paths,
        model_dir,
    )
    normalized_dir = work_dir / "normalized"
    normalized_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    missing: list[dict[str, str]] = []
    for row in rows:
        candidate_path = _find_candidate(work_dir, row["name"])
        if candidate_path is None:
            missing.append(
                {
                    "base_name": row["base_name"],
                    "candidate": row["name"],
                }
            )
            continue
        result = _candidate_result(
            row,
            candidate_path,
            normalized_dir / f"{row['name']}.png",
            head_embeddings=head_embeddings,
            model_dir=model_dir,
            face_lock=face_lock,
        )
        results.append(result)
    selected = select_candidates(results)
    required_bases = {row["base_name"] for row in rows}
    unselected = sorted(required_bases - set(selected))
    report = {
        "schema_version": 2,
        "style_contract": "609-620",
        "output_size": list(OUTPUT_SIZE),
        "expected_bases": len(required_bases),
        "candidate_results": len(results),
        "candidates": results,
        "missing_candidates": missing,
        "selected": selected,
        "unselected_bases": unselected,
        "identity": identity_metadata,
        "ready_to_install": not missing and not unselected,
        "installed": False,
    }
    (work_dir / "candidate_results.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    if install and report["ready_to_install"]:
        backup_dir = work_dir / "backup"
        for base_name, selected_candidate in selected.items():
            output = assets_dir / f"{base_name}.png"
            if output.is_file():
                _copy_atomic(output, backup_dir / f"{base_name}.{_sha256(output)}.png")
            _copy_atomic(
                Path(
                    selected_candidate.get("final_normalized")
                    or selected_candidate["normalized"]
                ),
                output,
            )
        for role_name in plan.get("reuse_names", []):
            source = existing_assets_dir / f"{role_name}.png"
            if not source.is_file():
                raise FigureProductionError(
                    f"reusable 609-620 figure is missing: {source}"
                )
            output = assets_dir / f"{role_name}.png"
            if output.is_file():
                _copy_atomic(output, backup_dir / f"{role_name}.{_sha256(output)}.png")
            _copy_atomic(source, output)
        report["installed"] = True
        report["installed_bases"] = sorted(selected)
        report["reused_bases"] = sorted(plan.get("reuse_names", []))
        (work_dir / "candidate_results.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return report


def select_round_winners(
    reports: Sequence[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    winners: dict[str, dict[str, Any]] = {}
    for report in reports:
        selected = report.get("selected")
        if not isinstance(selected, Mapping):
            continue
        for base_name, candidate in selected.items():
            if not isinstance(base_name, str) or not isinstance(candidate, Mapping):
                continue
            value = dict(candidate)
            score = value.get("identity_similarity")
            numeric_score = (
                float(score)
                if isinstance(score, (int, float)) and math.isfinite(float(score))
                else -math.inf
            )
            previous = winners.get(base_name)
            previous_score = (
                float(previous["identity_similarity"])
                if previous
                and isinstance(previous.get("identity_similarity"), (int, float))
                and math.isfinite(float(previous["identity_similarity"]))
                else -math.inf
            )
            if previous is None or numeric_score > previous_score:
                winners[base_name] = value
    return winners


def assemble_rounds(
    *,
    round_dirs: Sequence[Path],
    plan_dir: Path,
    assets_dir: Path,
    existing_assets_dir: Path,
    install: bool,
    report_path: Path,
) -> dict[str, Any]:
    plan = json.loads((plan_dir / "plan.json").read_text(encoding="utf-8"))
    candidate_rows = read_manifest(plan_dir / "all_candidates.csv")
    required_bases = sorted({row["base_name"] for row in candidate_rows})
    reports = [
        json.loads(
            (round_dir / "candidate_results.json").read_text(encoding="utf-8")
        )
        for round_dir in round_dirs
        if (round_dir / "candidate_results.json").is_file()
    ]
    winners = select_round_winners(reports)
    missing_bases = sorted(set(required_bases) - set(winners))
    ready = not missing_bases
    report: dict[str, Any] = {
        "schema_version": 1,
        "style_contract": "609-620",
        "output_size": list(OUTPUT_SIZE),
        "round_dirs": [str(path) for path in round_dirs],
        "required_bases": required_bases,
        "selected": winners,
        "missing_bases": missing_bases,
        "reuse_names": plan.get("reuse_names", []),
        "ready_to_install": ready,
        "installed": False,
    }
    if install and ready:
        backup_dir = report_path.parent / "backup"
        for base_name, selected in winners.items():
            source = Path(
                str(
                    selected.get("final_normalized")
                    or selected.get("normalized")
                    or ""
                )
            )
            if not source.is_file():
                raise FigureProductionError(
                    f"selected normalized image is missing for {base_name}: {source}"
                )
            output = assets_dir / f"{base_name}.png"
            if output.is_file():
                _copy_atomic(output, backup_dir / f"{base_name}.{_sha256(output)}.png")
            _copy_atomic(source, output)
        for role_name in plan.get("reuse_names", []):
            source = existing_assets_dir / f"{role_name}.png"
            if not source.is_file():
                raise FigureProductionError(
                    f"reusable 609-620 figure is missing: {source}"
                )
            output = assets_dir / f"{role_name}.png"
            if output.is_file():
                _copy_atomic(output, backup_dir / f"{role_name}.{_sha256(output)}.png")
            _copy_atomic(source, output)
        report["installed"] = True
        report["installed_bases"] = sorted(winners)
        report["reused_bases"] = sorted(plan.get("reuse_names", []))
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return report


def summarize_identity_audit(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    similarities = [
        float(record["identity"]["similarity"])
        for record in records
        if isinstance(record.get("identity"), Mapping)
        and isinstance(record["identity"].get("similarity"), (int, float))
    ]
    failed = sorted(
        str(record.get("base_name") or "")
        for record in records
        if not (
            bool(record.get("metrics", {}).get("accepted"))
            and bool(record.get("identity", {}).get("accepted"))
        )
    )
    return {
        "figure_count": len(records),
        "accepted_count": len(records) - len(failed),
        "failed_bases": failed,
        "similarity_min": min(similarities) if similarities else None,
        "similarity_median": (
            float(np.median(similarities)) if similarities else None
        ),
        "similarity_max": max(similarities) if similarities else None,
    }


def audit_installed_figures(
    *,
    manifest: Path,
    assets_dir: Path,
    heads_dir: Path,
    model_dir: Path,
) -> dict[str, Any]:
    rows = read_manifest(manifest)
    head_paths = {
        row["name"]: heads_dir / f"{row['name']}.png"
        for row in rows
    }
    missing_heads = sorted(name for name, path in head_paths.items() if not path.is_file())
    if missing_heads:
        raise FigureProductionError(
            "installed audit is missing stage heads: " + ", ".join(missing_heads)
        )
    head_embeddings, identity_metadata = build_head_embeddings(
        head_paths,
        model_dir,
    )
    records: list[dict[str, Any]] = []
    for row in rows:
        base_name = row["name"]
        figure = assets_dir / f"{base_name}.png"
        record: dict[str, Any] = {
            "base_name": base_name,
            "path": str(figure),
        }
        try:
            metrics = figure_metrics(figure)
        except FigureProductionError as error:
            metrics = {"accepted": False, "issues": [str(error)]}
        try:
            identity = evaluate_figure_identity(
                figure,
                target=base_name,
                head_embeddings=head_embeddings,
                model_dir=model_dir,
                allow_competing=True,
            )
        except FigureProductionError as error:
            identity = {"accepted": False, "issues": [str(error)]}
        record["metrics"] = metrics
        record["identity"] = identity
        record["accepted"] = metrics.get("accepted") and identity.get("accepted")
        records.append(record)
    return {
        "schema_version": 1,
        "style_contract": "609-620",
        "output_size": list(OUTPUT_SIZE),
        "identity": identity_metadata,
        "summary": summarize_identity_audit(records),
        "records": records,
    }


def relock_failed_identity(
    *,
    manifest: Path,
    assets_dir: Path,
    heads_dir: Path,
    model_dir: Path,
    base_names: Iterable[str] | None,
) -> dict[str, Any]:
    rows = read_manifest(manifest)
    selected_names = set(base_names or ())
    all_names = {row["name"] for row in rows}
    unknown = sorted(selected_names - all_names)
    if unknown:
        raise FigureProductionError(
            "relock names are absent from manifest: " + ", ".join(unknown)
        )
    head_paths = {
        row["name"]: heads_dir / f"{row['name']}.png"
        for row in rows
        if not selected_names or row["name"] in selected_names
    }
    head_embeddings, _ = build_head_embeddings(head_paths, model_dir)
    results: list[dict[str, Any]] = []
    for base_name in sorted(head_paths):
        figure = assets_dir / f"{base_name}.png"
        try:
            before = evaluate_figure_identity(
                figure,
                target=base_name,
                head_embeddings=head_embeddings,
                model_dir=model_dir,
                allow_competing=True,
            )
        except FigureProductionError as error:
            before = {
                "accepted": False,
                "similarity": None,
                "issues": [str(error)],
            }
        if before.get("accepted"):
            results.append(
                {
                    "base_name": base_name,
                    "status": "already_accepted",
                    "before": before,
                }
            )
            continue
        temporary = assets_dir / f".{base_name}.relock.png"
        try:
            lock_report = lock_face_to_head(
                figure,
                head_paths[base_name],
                temporary,
                target_name=base_name,
                head_embeddings=head_embeddings,
                model_dir=model_dir,
            )
            if (
                lock_report["status"] in {"accepted", "improved"}
                and temporary.is_file()
            ):
                after = evaluate_figure_identity(
                    temporary,
                    target=base_name,
                    head_embeddings=head_embeddings,
                    model_dir=model_dir,
                )
                metrics = figure_metrics(temporary)
                if face_lock_is_safe(
                    strict_identity=after,
                    metrics=metrics,
                ):
                    _copy_atomic(temporary, figure)
                    results.append(
                        {
                            "base_name": base_name,
                            "status": "relocked",
                            "before": before,
                            "after": after,
                            "metrics": metrics,
                        }
                    )
                    continue
            results.append(
                {
                    "base_name": base_name,
                    "status": "rejected",
                    "before": before,
                    "lock": lock_report,
                }
            )
        except FigureProductionError as error:
            results.append(
                {
                    "base_name": base_name,
                    "status": "rejected",
                    "before": before,
                    "issues": [str(error)],
                }
            )
        finally:
            temporary.unlink(missing_ok=True)
    return {
        "schema_version": 1,
        "requested_count": len(head_paths),
        "relocked_count": sum(
            1 for result in results if result["status"] == "relocked"
        ),
        "already_accepted_count": sum(
            1 for result in results if result["status"] == "already_accepted"
        ),
        "rejected_count": sum(
            1 for result in results if result["status"] == "rejected"
        ),
        "results": results,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Produce 1-608 character figures with the 609-620 render contract."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    plan = subparsers.add_parser("plan")
    plan.add_argument("--manifest", type=Path, required=True)
    plan.add_argument("--heads-dir", type=Path, required=True)
    plan.add_argument("--work-dir", type=Path, required=True)
    plan.add_argument("--candidates", type=int, default=3)
    plan.add_argument("--agents", type=int, default=4)
    plan.add_argument("--include", action="append", default=None)
    plan.add_argument("--exclude-from", type=Path, default=None)
    plan.add_argument("--retry-report", type=Path, default=None)
    plan.add_argument("--request-size", default=None)

    metrics = subparsers.add_parser("metrics")
    metrics.add_argument("paths", nargs="+", type=Path)

    package = subparsers.add_parser("package")
    package.add_argument("--work-dir", type=Path, required=True)
    package.add_argument("--assets-dir", type=Path, required=True)
    package.add_argument("--existing-assets-dir", type=Path, required=True)
    package.add_argument("--model-dir", type=Path, default=ROOT / "tmp" / "identity_models")
    package.add_argument("--install", action="store_true")
    package.add_argument("--face-lock", action="store_true")

    assemble = subparsers.add_parser("assemble")
    assemble.add_argument("--round-dir", action="append", type=Path, required=True)
    assemble.add_argument("--plan-dir", type=Path, required=True)
    assemble.add_argument("--assets-dir", type=Path, required=True)
    assemble.add_argument("--existing-assets-dir", type=Path, required=True)
    assemble.add_argument("--report", type=Path, required=True)
    assemble.add_argument("--install", action="store_true")

    background = subparsers.add_parser("normalize-backgrounds")
    background.add_argument("--assets-dir", type=Path, required=True)
    background.add_argument("--report", type=Path, required=True)

    audit = subparsers.add_parser("audit")
    audit.add_argument("--manifest", type=Path, required=True)
    audit.add_argument("--assets-dir", type=Path, required=True)
    audit.add_argument("--heads-dir", type=Path, required=True)
    audit.add_argument("--model-dir", type=Path, default=ROOT / "tmp" / "identity_models")
    audit.add_argument("--report", type=Path, required=True)

    relock = subparsers.add_parser("relock")
    relock.add_argument("--manifest", type=Path, required=True)
    relock.add_argument("--assets-dir", type=Path, required=True)
    relock.add_argument("--heads-dir", type=Path, required=True)
    relock.add_argument("--model-dir", type=Path, default=ROOT / "tmp" / "identity_models")
    relock.add_argument("--base", action="append", default=None)
    relock.add_argument("--report", type=Path, required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "plan":
        rows = read_manifest(args.manifest)
        exclude_names: set[str] = set()
        if args.exclude_from:
            exclude_names = {row["name"] for row in read_manifest(args.exclude_from)}
        include_names = set(args.include or ())
        if args.retry_report:
            retry_report = json.loads(
                args.retry_report.read_text(encoding="utf-8")
            )
            include_names.update(retry_base_names(retry_report))
        planned = build_candidate_rows(
            rows,
            args.heads_dir,
            candidate_count=args.candidates,
            include_names=include_names if include_names else None,
            exclude_names=exclude_names,
            request_size=args.request_size,
        )
        args.work_dir.mkdir(parents=True, exist_ok=True)
        write_candidate_manifest(args.work_dir / "all_candidates.csv", planned)
        partitions = partition_candidate_rows(planned, args.agents)
        partition_plan = []
        for index, partition in enumerate(partitions, 1):
            manifest = args.work_dir / f"agent_{index}.csv"
            output_dir = args.work_dir / f"agent_{index}"
            write_candidate_manifest(manifest, partition)
            partition_plan.append(
                {
                    "agent": index,
                    "tasks": len(partition),
                    "bases": len({row["base_name"] for row in partition}),
                    "manifest": str(manifest.resolve()),
                    "output_dir": str(output_dir.resolve()),
                }
            )
        reuse_names = sorted(
            exclude_names & {row["name"] for row in rows}
        )
        plan_value = {
            "schema_version": 1,
            "style_contract": "609-620",
            "output_size": list(OUTPUT_SIZE),
            "candidate_count": args.candidates,
            "request_size": args.request_size,
            "base_count": len({row["base_name"] for row in planned}),
            "task_count": len(planned),
            "reuse_names": reuse_names,
            "partitions": partition_plan,
        }
        (args.work_dir / "plan.json").write_text(
            json.dumps(plan_value, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(plan_value, ensure_ascii=False))
        return 0
    if args.command == "metrics":
        results = [figure_metrics(path) for path in args.paths]
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0
    if args.command == "package":
        report = package_candidates(
            work_dir=args.work_dir,
            assets_dir=args.assets_dir,
            existing_assets_dir=args.existing_assets_dir,
            model_dir=args.model_dir,
            install=args.install,
            face_lock=args.face_lock,
        )
        print(
            json.dumps(
                {
                    "ready_to_install": report["ready_to_install"],
                    "installed": report["installed"],
                    "expected_bases": report["expected_bases"],
                    "candidate_results": report["candidate_results"],
                    "missing_candidates": len(report["missing_candidates"]),
                    "unselected_bases": report["unselected_bases"],
                },
                ensure_ascii=False,
            )
        )
        return 0 if report["ready_to_install"] else 2
    if args.command == "assemble":
        report = assemble_rounds(
            round_dirs=args.round_dir,
            plan_dir=args.plan_dir,
            assets_dir=args.assets_dir,
            existing_assets_dir=args.existing_assets_dir,
            install=args.install,
            report_path=args.report,
        )
        print(
            json.dumps(
                {
                    "ready_to_install": report["ready_to_install"],
                    "installed": report["installed"],
                    "required_bases": len(report["required_bases"]),
                    "selected_bases": len(report["selected"]),
                    "missing_bases": report["missing_bases"],
                },
                ensure_ascii=False,
            )
        )
        return 0 if report["ready_to_install"] else 2
    if args.command == "normalize-backgrounds":
        paths = sorted(args.assets_dir.glob("*.png"))
        if not paths:
            raise FigureProductionError(
                f"no PNG figures found in {args.assets_dir}"
            )
        results = [normalize_figure_background(path) for path in paths]
        report = {
            "schema_version": 1,
            "target_rgb": [157, 156, 150],
            "figure_count": len(results),
            "changed_count": sum(1 for item in results if item["changed"]),
            "results": results,
        }
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(
            json.dumps(
                {
                    "figure_count": report["figure_count"],
                    "changed_count": report["changed_count"],
                }
            )
        )
        return 0
    if args.command == "audit":
        report = audit_installed_figures(
            manifest=args.manifest,
            assets_dir=args.assets_dir,
            heads_dir=args.heads_dir,
            model_dir=args.model_dir,
        )
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(report["summary"], ensure_ascii=False))
        return 0 if report["summary"]["accepted_count"] == report["summary"]["figure_count"] else 2
    if args.command == "relock":
        report = relock_failed_identity(
            manifest=args.manifest,
            assets_dir=args.assets_dir,
            heads_dir=args.heads_dir,
            model_dir=args.model_dir,
            base_names=args.base,
        )
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(
            json.dumps(
                {
                    "requested_count": report["requested_count"],
                    "relocked_count": report["relocked_count"],
                    "already_accepted_count": report["already_accepted_count"],
                    "rejected_count": report["rejected_count"],
                }
            )
        )
        return 0 if report["rejected_count"] == 0 else 2
    raise AssertionError("unreachable")


if __name__ == "__main__":
    raise SystemExit(main())

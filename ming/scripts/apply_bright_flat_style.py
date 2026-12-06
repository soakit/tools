from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import cv2
import numpy as np
from PIL import Image


PROFILES: dict[str, dict[str, float | int]] = {
    "light": {
        "gamma": 0.92,
        "mean_shift_spatial": 8,
        "mean_shift_color": 24,
        "smoothed_blend": 0.55,
        "lightness_step": 8,
        "chroma_step": 4,
        "posterize_blend": 0.35,
        "edge_strength": 0.14,
    },
    "strong": {
        "gamma": 0.88,
        "mean_shift_spatial": 10,
        "mean_shift_color": 32,
        "smoothed_blend": 0.68,
        "lightness_step": 12,
        "chroma_step": 6,
        "posterize_blend": 0.55,
        "edge_strength": 0.18,
    },
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def apply_bright_flat(rgb: np.ndarray, *, profile: str) -> np.ndarray:
    if rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError("rgb must be an HxWx3 uint8 array")
    parameters = PROFILES.get(profile)
    if parameters is None:
        raise ValueError(f"unknown bright-flat profile: {profile}")
    tones = np.arange(256, dtype=np.float32) / 255.0
    lut = np.rint(
        np.power(tones, float(parameters["gamma"])) * 255.0
    ).astype(np.uint8)
    bright = cv2.LUT(rgb, lut)
    smoothed = cv2.pyrMeanShiftFiltering(
        bright,
        sp=int(parameters["mean_shift_spatial"]),
        sr=int(parameters["mean_shift_color"]),
        maxLevel=1,
    )
    blend = float(parameters["smoothed_blend"])
    base = cv2.addWeighted(bright, 1.0 - blend, smoothed, blend, 0.0)
    lab = cv2.cvtColor(base, cv2.COLOR_RGB2LAB)
    quantized = lab.copy()
    lightness_step = int(parameters["lightness_step"])
    chroma_step = int(parameters["chroma_step"])
    quantized[:, :, 0] = np.clip(
        (quantized[:, :, 0].astype(np.int16) // lightness_step) * lightness_step
        + lightness_step // 2,
        0,
        255,
    )
    quantized[:, :, 1:] = np.clip(
        (quantized[:, :, 1:].astype(np.int16) // chroma_step) * chroma_step
        + chroma_step // 2,
        0,
        255,
    )
    posterized = cv2.cvtColor(quantized, cv2.COLOR_LAB2RGB)
    posterize_blend = float(parameters["posterize_blend"])
    mixed = cv2.addWeighted(
        base,
        1.0 - posterize_blend,
        posterized,
        posterize_blend,
        0.0,
    )
    gray = cv2.cvtColor(smoothed, cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(gray, 45, 110)
    edges = cv2.GaussianBlur(edges, (3, 3), 0).astype(np.float32) / 255.0
    edges = cv2.dilate(edges, np.ones((2, 2), dtype=np.uint8))
    mask = np.clip(
        edges * float(parameters["edge_strength"]),
        0.0,
        1.0,
    )[:, :, None]
    ink = np.array([38.0, 32.0, 27.0], dtype=np.float32)
    adjusted = mixed.astype(np.float32) * (1.0 - mask) + ink * mask
    return np.clip(adjusted, 0.0, 255.0).astype(np.uint8)


def _metrics(rgb: np.ndarray) -> dict[str, float]:
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    residual = gray - cv2.GaussianBlur(gray, (0, 0), 1.2)
    return {
        "lightness_mean": round(float(lab[:, :, 0].mean()), 3),
        "lightness_p10": round(float(np.percentile(lab[:, :, 0], 10)), 3),
        "lightness_p90": round(float(np.percentile(lab[:, :, 0], 90)), 3),
        "high_frequency_stddev": round(float(residual.std()), 3),
    }


def _read_names(root: Path) -> dict[str, str]:
    with (root / "keyframes.csv").open(
        encoding="utf-8-sig",
        newline="",
    ) as handle:
        return {
            str(row["scene_id"]).zfill(2): str(row["name"])
            for row in csv.DictReader(handle)
        }


def _read_audit(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"schema_version": 1, "records": []}
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or not isinstance(value.get("records"), list):
        raise ValueError(f"bright-flat audit is malformed: {path}")
    return value


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".part")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _save_png(image: Image.Image, output: Path) -> None:
    temporary = output.with_name(f".{output.name}.{os.getpid()}.part")
    try:
        image.save(temporary, format="PNG", optimize=True)
        os.replace(temporary, output)
    finally:
        if temporary.exists():
            temporary.unlink()


def apply_files(
    root: Path,
    *,
    assignments: Mapping[str, str],
    backup_dir: Path | None = None,
    audit_path: Path | None = None,
    force: bool = False,
) -> dict[str, Any]:
    normalized = {
        str(scene_id).zfill(2): str(profile)
        for scene_id, profile in assignments.items()
    }
    if not normalized:
        raise ValueError("scene assignments cannot be empty")
    for profile in normalized.values():
        if profile not in PROFILES:
            raise ValueError(f"unknown bright-flat profile: {profile}")
    names = _read_names(root)
    audit_path = audit_path or root / "keyframes" / "qa" / "bright_flat_style.json"
    previous = _read_audit(audit_path)
    previous_by_scene = {
        str(record.get("scene_id")): record
        for record in previous["records"]
        if isinstance(record, dict)
    }
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_dir = backup_dir or root / "keyframes" / "_bright_flat_backups" / timestamp
    records: list[dict[str, Any]] = []
    skipped: list[str] = []
    for scene_id in sorted(normalized):
        profile = normalized[scene_id]
        name = names.get(scene_id)
        if name is None:
            raise ValueError(f"scene {scene_id} is missing from keyframes.csv")
        image_path = root / "keyframes" / f"{name}.png"
        if not image_path.is_file():
            raise FileNotFoundError(f"keyframe is missing: {image_path}")
        source_sha = _sha256(image_path)
        prior = previous_by_scene.get(scene_id)
        if (
            not force
            and prior is not None
            and prior.get("profile") == profile
            and prior.get("output_sha256") == source_sha
        ):
            skipped.append(scene_id)
            continue
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / f"{name}.png"
        if backup.exists():
            if _sha256(backup) != source_sha:
                raise FileExistsError(f"backup collision for scene {scene_id}")
        else:
            backup.write_bytes(image_path.read_bytes())
        with Image.open(image_path) as opened:
            opened.load()
            source_image = opened.convert("RGB")
        try:
            source = np.asarray(source_image)
            adjusted_array = apply_bright_flat(source, profile=profile)
            adjusted = Image.fromarray(adjusted_array, mode="RGB")
            try:
                _save_png(adjusted, image_path)
            finally:
                adjusted.close()
        finally:
            source_image.close()
        record = {
            "scene_id": scene_id,
            "profile": profile,
            "path": str(image_path),
            "backup": str(backup),
            "source_sha256": source_sha,
            "output_sha256": _sha256(image_path),
            "parameters": dict(PROFILES[profile]),
            "before": _metrics(source),
            "after": _metrics(adjusted_array),
            "adjusted_at": _utc_now(),
        }
        previous_by_scene[scene_id] = record
        records.append(record)
    _atomic_json(
        audit_path,
        {
            "schema_version": 1,
            "updated_at": _utc_now(),
            "records": sorted(
                previous_by_scene.values(),
                key=lambda record: str(record.get("scene_id")),
            ),
        },
    )
    return {
        "adjusted": len(records),
        "skipped": skipped,
        "records": records,
        "audit": str(audit_path),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Apply approved bright, low-grain flat-color profiles."
    )
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument(
        "--assignments",
        required=True,
        help="Comma-separated SCENE:PROFILE pairs (light or strong).",
    )
    parser.add_argument("--backup-dir", type=Path)
    parser.add_argument("--audit", type=Path)
    parser.add_argument("--force", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    assignments: dict[str, str] = {}
    for item in args.assignments.split(","):
        scene_id, separator, profile = item.strip().partition(":")
        if not separator or not scene_id or not profile:
            raise ValueError(f"invalid assignment: {item!r}")
        assignments[scene_id] = profile
    result = apply_files(
        args.root,
        assignments=assignments,
        backup_dir=args.backup_dir,
        audit_path=args.audit,
        force=args.force,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

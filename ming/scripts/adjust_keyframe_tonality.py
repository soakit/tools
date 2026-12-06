from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

import cv2
import numpy as np
from PIL import Image


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_tone_lut(*, shadow_lift: float, contrast: float) -> np.ndarray:
    if not 0.0 <= shadow_lift <= 0.2:
        raise ValueError("shadow_lift must be between 0 and 0.2")
    if not 1.0 <= contrast <= 1.2:
        raise ValueError("contrast must be between 1.0 and 1.2")
    values = np.arange(256, dtype=np.float32) / 255.0
    values = values + shadow_lift * np.power(values, 0.35) * np.power(
        1.0 - values,
        1.7,
    )
    values = np.clip(0.5 + (values - 0.5) * contrast, 0.0, 1.0)
    return np.rint(values * 255).astype(np.uint8)


def adjust_rgb(
    rgb: np.ndarray,
    *,
    shadow_lift: float,
    contrast: float,
    saturation: float,
) -> np.ndarray:
    if rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError("rgb must be an HxWx3 uint8 array")
    if not 1.0 <= saturation <= 1.2:
        raise ValueError("saturation must be between 1.0 and 1.2")
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
    lab[:, :, 0] = cv2.LUT(
        lab[:, :, 0],
        build_tone_lut(shadow_lift=shadow_lift, contrast=contrast),
    )
    adjusted = cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)
    hsv = cv2.cvtColor(adjusted, cv2.COLOR_RGB2HSV).astype(np.float32)
    hsv[:, :, 1] = np.clip(hsv[:, :, 1] * saturation, 0.0, 255.0)
    return cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2RGB)


def _metrics(rgb: np.ndarray) -> dict[str, float]:
    lightness = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)[:, :, 0].astype(np.float32)
    saturation = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)[:, :, 1].astype(np.float32)
    return {
        "lightness_mean": round(float(lightness.mean()), 3),
        "lightness_p10": round(float(np.percentile(lightness, 10)), 3),
        "lightness_p90": round(float(np.percentile(lightness, 90)), 3),
        "lightness_stddev": round(float(lightness.std()), 3),
        "saturation_mean": round(float(saturation.mean() / 255.0 * 100.0), 3),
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
        raise ValueError(f"tone audit is malformed: {path}")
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


def adjust_files(
    root: Path,
    *,
    scene_ids: Sequence[str],
    shadow_lift: float = 0.10,
    contrast: float = 1.055,
    saturation: float = 1.09,
    backup_dir: Path | None = None,
    audit_path: Path | None = None,
    force: bool = False,
) -> dict[str, Any]:
    wanted = [str(scene_id).zfill(2) for scene_id in scene_ids]
    if not wanted or len(set(wanted)) != len(wanted):
        raise ValueError("scene_ids must be a non-empty unique list")
    names = _read_names(root)
    audit_path = audit_path or root / "keyframes" / "qa" / "tone_adjustment.json"
    previous = _read_audit(audit_path)
    params = {
        "shadow_lift": shadow_lift,
        "contrast": contrast,
        "saturation": saturation,
    }
    previous_by_scene = {
        str(record.get("scene_id")): record
        for record in previous["records"]
        if isinstance(record, dict)
    }
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_dir = backup_dir or (
        root / "keyframes" / "_tonality_backups" / timestamp
    )
    records: list[dict[str, Any]] = []
    skipped: list[str] = []
    for scene_id in wanted:
        name = names.get(scene_id)
        if name is None:
            raise ValueError(f"scene {scene_id} is missing from keyframes.csv")
        path = root / "keyframes" / f"{name}.png"
        if not path.is_file():
            raise FileNotFoundError(f"keyframe is missing: {path}")
        source_sha = _sha256(path)
        prior = previous_by_scene.get(scene_id)
        if (
            not force
            and prior is not None
            and prior.get("parameters") == params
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
            backup.write_bytes(path.read_bytes())
        with Image.open(path) as opened:
            opened.load()
            source = opened.convert("RGB")
        try:
            original = np.asarray(source)
            adjusted_array = adjust_rgb(
                original,
                shadow_lift=shadow_lift,
                contrast=contrast,
                saturation=saturation,
            )
            adjusted = Image.fromarray(adjusted_array, mode="RGB")
            try:
                _save_png(adjusted, path)
            finally:
                adjusted.close()
        finally:
            source.close()
        record = {
            "scene_id": scene_id,
            "path": str(path),
            "backup": str(backup),
            "source_sha256": source_sha,
            "output_sha256": _sha256(path),
            "parameters": params,
            "before": _metrics(original),
            "after": _metrics(adjusted_array),
            "adjusted_at": _utc_now(),
        }
        previous_by_scene[scene_id] = record
        records.append(record)
    merged = {
        "schema_version": 1,
        "updated_at": _utc_now(),
        "records": sorted(
            previous_by_scene.values(),
            key=lambda record: str(record.get("scene_id")),
        ),
    }
    _atomic_json(audit_path, merged)
    return {
        "adjusted": len(records),
        "skipped": skipped,
        "records": records,
        "audit": str(audit_path),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Apply a conservative tonal lift to selected keyframes."
    )
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--scene-ids", required=True)
    parser.add_argument("--shadow-lift", type=float, default=0.10)
    parser.add_argument("--contrast", type=float, default=1.055)
    parser.add_argument("--saturation", type=float, default=1.09)
    parser.add_argument("--backup-dir", type=Path)
    parser.add_argument("--audit", type=Path)
    parser.add_argument("--force", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    scene_ids = [value.strip() for value in args.scene_ids.split(",") if value.strip()]
    result = adjust_files(
        args.root,
        scene_ids=scene_ids,
        shadow_lift=args.shadow_lift,
        contrast=args.contrast,
        saturation=args.saturation,
        backup_dir=args.backup_dir,
        audit_path=args.audit,
        force=args.force,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

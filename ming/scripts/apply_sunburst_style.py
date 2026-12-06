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


def rgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    if rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError("rgb must be an HxWx3 uint8 array")
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)


def lab_to_rgb(lab: np.ndarray) -> np.ndarray:
    if lab.ndim != 3 or lab.shape[2] != 3:
        raise ValueError("lab must be an HxWx3 array")
    return cv2.cvtColor(
        np.clip(lab, 0.0, 255.0).astype(np.uint8),
        cv2.COLOR_LAB2RGB,
    )


def match_lab_statistics(source: np.ndarray, donor: np.ndarray) -> np.ndarray:
    source_lab = rgb_to_lab(source)
    donor_lab = rgb_to_lab(donor)
    if source_lab.shape != donor_lab.shape:
        raise ValueError("source and donor must have the same dimensions")
    matched = source_lab.copy()
    for channel in range(3):
        source_channel = source_lab[:, :, channel]
        donor_channel = donor_lab[:, :, channel]
        source_std = max(float(source_channel.std()), 1e-6)
        matched[:, :, channel] = (
            (source_channel - float(source_channel.mean()))
            * (float(donor_channel.std()) / source_std)
            + float(donor_channel.mean())
        )
    return lab_to_rgb(matched)


def apply_color_match(
    source: np.ndarray,
    donor: np.ndarray,
    *,
    strength: float,
) -> np.ndarray:
    if not 0.0 <= strength <= 1.0:
        raise ValueError("strength must be between 0 and 1")
    if source.shape != donor.shape:
        donor = cv2.resize(
            donor,
            (source.shape[1], source.shape[0]),
            interpolation=cv2.INTER_AREA,
        )
    matched = match_lab_statistics(source, donor)
    source_lab = rgb_to_lab(source)
    matched_lab = rgb_to_lab(matched)
    blended = source_lab * (1.0 - strength) + matched_lab * strength
    return lab_to_rgb(blended)


def _lab_metrics(rgb: np.ndarray) -> dict[str, list[float]]:
    lab = rgb_to_lab(rgb)
    return {
        "mean": [round(float(value), 3) for value in lab.mean(axis=(0, 1))],
        "stddev": [round(float(value), 3) for value in lab.std(axis=(0, 1))],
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
        raise ValueError(f"sunburst style audit is malformed: {path}")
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


def _find_donor(
    donor_dirs: Sequence[Path],
    scene_id: str,
    suffix: str,
) -> Path:
    matches = [
        path
        for directory in donor_dirs
        for path in directory.glob(f"{scene_id}_*{suffix}.png")
        if path.is_file()
    ]
    unique = {path.resolve(): path for path in matches}
    if len(unique) != 1:
        raise ValueError(
            f"expected exactly one Sunburst donor for scene {scene_id}, found "
            f"{sorted(str(path) for path in unique.values())}"
        )
    return next(iter(unique.values()))


def apply_files(
    root: Path,
    *,
    donor_dirs: Sequence[Path],
    scene_ids: Sequence[str],
    donor_suffix: str,
    strength: float = 0.25,
    backup_dir: Path | None = None,
    audit_path: Path | None = None,
    force: bool = False,
) -> dict[str, Any]:
    wanted = [str(scene_id).zfill(2) for scene_id in scene_ids]
    if not wanted or len(set(wanted)) != len(wanted):
        raise ValueError("scene_ids must be a non-empty unique list")
    if not donor_dirs:
        raise ValueError("at least one donor directory is required")
    names = _read_names(root)
    audit_path = audit_path or (
        root / "keyframes" / "qa" / "sunburst_style_adjustment.json"
    )
    previous = _read_audit(audit_path)
    previous_by_scene = {
        str(record.get("scene_id")): record
        for record in previous["records"]
        if isinstance(record, dict)
    }
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_dir = backup_dir or (
        root / "keyframes" / "_sunburst_style_backups" / timestamp
    )
    records: list[dict[str, Any]] = []
    skipped: list[str] = []
    for scene_id in wanted:
        name = names.get(scene_id)
        if name is None:
            raise ValueError(f"scene {scene_id} is missing from keyframes.csv")
        image_path = root / "keyframes" / f"{name}.png"
        if not image_path.is_file():
            raise FileNotFoundError(f"keyframe is missing: {image_path}")
        donor_path = _find_donor(donor_dirs, scene_id, donor_suffix)
        source_sha = _sha256(image_path)
        donor_sha = _sha256(donor_path)
        prior = previous_by_scene.get(scene_id)
        if (
            not force
            and prior is not None
            and float(prior.get("strength") or -1) == strength
            and prior.get("donor_sha256") == donor_sha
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
        with Image.open(donor_path) as opened:
            opened.load()
            donor_image = opened.convert("RGB")
        try:
            source = np.asarray(source_image)
            donor = np.asarray(donor_image)
            adjusted_array = apply_color_match(
                source,
                donor,
                strength=strength,
            )
            adjusted = Image.fromarray(adjusted_array, mode="RGB")
            try:
                _save_png(adjusted, image_path)
            finally:
                adjusted.close()
        finally:
            source_image.close()
            donor_image.close()
        record = {
            "scene_id": scene_id,
            "path": str(image_path),
            "backup": str(backup),
            "donor": str(donor_path),
            "strength": strength,
            "source_sha256": source_sha,
            "donor_sha256": donor_sha,
            "output_sha256": _sha256(image_path),
            "before": _lab_metrics(source),
            "donor_lab": _lab_metrics(donor),
            "after": _lab_metrics(adjusted_array),
            "adjusted_at": _utc_now(),
        }
        previous_by_scene[scene_id] = record
        records.append(record)
    _atomic_json(
        audit_path,
        {
            "schema_version": 1,
            "updated_at": _utc_now(),
            "strength": strength,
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
        description="Apply a low-strength Sunburst LAB style profile to keyframes."
    )
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--scene-ids", required=True)
    parser.add_argument("--donor-dir", type=Path, action="append", required=True)
    parser.add_argument("--donor-suffix", required=True)
    parser.add_argument("--strength", type=float, default=0.25)
    parser.add_argument("--backup-dir", type=Path)
    parser.add_argument("--audit", type=Path)
    parser.add_argument("--force", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    scene_ids = [value.strip() for value in args.scene_ids.split(",") if value.strip()]
    result = apply_files(
        args.root,
        donor_dirs=args.donor_dir,
        scene_ids=scene_ids,
        donor_suffix=args.donor_suffix,
        strength=args.strength,
        backup_dir=args.backup_dir,
        audit_path=args.audit,
        force=args.force,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

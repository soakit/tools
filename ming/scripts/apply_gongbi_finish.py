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


PARAMETERS = {
    "mean_shift_spatial": 6,
    "mean_shift_color": 18,
    "smoothed_blend": 0.42,
    "edge_low": 48,
    "edge_high": 120,
    "edge_strength": 0.20,
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def apply_gongbi_finish(rgb: np.ndarray) -> np.ndarray:
    if rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError("rgb must be an HxWx3 uint8 array")
    smoothed = cv2.pyrMeanShiftFiltering(
        rgb,
        sp=int(PARAMETERS["mean_shift_spatial"]),
        sr=int(PARAMETERS["mean_shift_color"]),
        maxLevel=1,
    )
    blend = float(PARAMETERS["smoothed_blend"])
    base = cv2.addWeighted(rgb, 1.0 - blend, smoothed, blend, 0.0)
    gray = cv2.cvtColor(smoothed, cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(
        gray,
        int(PARAMETERS["edge_low"]),
        int(PARAMETERS["edge_high"]),
    )
    edges = cv2.GaussianBlur(edges, (3, 3), 0).astype(np.float32) / 255.0
    edges = cv2.dilate(edges, np.ones((2, 2), dtype=np.uint8))
    mask = np.clip(
        edges * float(PARAMETERS["edge_strength"]),
        0.0,
        1.0,
    )[:, :, None]
    ink = np.array([42.0, 35.0, 28.0], dtype=np.float32)
    adjusted = base.astype(np.float32) * (1.0 - mask) + ink * mask
    return np.clip(adjusted, 0.0, 255.0).astype(np.uint8)


def _metrics(rgb: np.ndarray) -> dict[str, float]:
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(gray, 48, 120)
    return {
        "edge_density": round(float(np.count_nonzero(edges) / edges.size), 6),
        "luma_stddev": round(float(gray.std()), 3),
        "mean_rgb": round(float(rgb.mean()), 3),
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
        raise ValueError(f"gongbi finish audit is malformed: {path}")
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
    scene_ids: Sequence[str],
    backup_dir: Path | None = None,
    audit_path: Path | None = None,
    force: bool = False,
) -> dict[str, Any]:
    wanted = [str(scene_id).zfill(2) for scene_id in scene_ids]
    if not wanted or len(set(wanted)) != len(wanted):
        raise ValueError("scene_ids must be a non-empty unique list")
    names = _read_names(root)
    audit_path = audit_path or root / "keyframes" / "qa" / "gongbi_finish.json"
    previous = _read_audit(audit_path)
    previous_by_scene = {
        str(record.get("scene_id")): record
        for record in previous["records"]
        if isinstance(record, dict)
    }
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_dir = backup_dir or root / "keyframes" / "_gongbi_finish_backups" / timestamp
    records: list[dict[str, Any]] = []
    skipped: list[str] = []
    for scene_id in wanted:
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
            and prior.get("parameters") == PARAMETERS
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
            adjusted_array = apply_gongbi_finish(source)
            adjusted = Image.fromarray(adjusted_array, mode="RGB")
            try:
                _save_png(adjusted, image_path)
            finally:
                adjusted.close()
        finally:
            source_image.close()
        record = {
            "scene_id": scene_id,
            "path": str(image_path),
            "backup": str(backup),
            "source_sha256": source_sha,
            "output_sha256": _sha256(image_path),
            "parameters": PARAMETERS,
            "before": _metrics(source),
            "after": _metrics(adjusted_array),
            "finished_at": _utc_now(),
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
        description="Apply the approved balanced gongbi line/flatness finish."
    )
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--scene-ids", required=True)
    parser.add_argument("--backup-dir", type=Path)
    parser.add_argument("--audit", type=Path)
    parser.add_argument("--force", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    scene_ids = [value.strip() for value in args.scene_ids.split(",") if value.strip()]
    result = apply_files(
        args.root,
        scene_ids=scene_ids,
        backup_dir=args.backup_dir,
        audit_path=args.audit,
        force=args.force,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

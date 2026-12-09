from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

try:
    from scripts import build_609_quality_v4
except ImportError:  # Direct CLI execution.
    import build_609_quality_v4  # type: ignore[no-redef]


DEFAULT_ROOT = Path("productions/609_quality_v4")
DEFAULT_SOURCE_DIR = DEFAULT_ROOT / "video_api" / "A"
DEFAULT_OUTPUT_DIR = DEFAULT_ROOT / "video_api" / "A_aligned"
DEFAULT_SCENE_SNAPSHOT = (
    DEFAULT_ROOT / "assembly_aligned" / "_pre_repair_scene_map.json"
)


@dataclass(frozen=True)
class SourceClip:
    source_shot: str
    source_offset_sec: float = 0.0


def _source_map_defaults() -> dict[str, SourceClip]:
    mapping = {
        f"609_s{index:03d}": SourceClip(f"609_s{index:03d}")
        for index in range(1, 76)
    }
    mapping.update(
        {
            "609_s015": SourceClip("609_s017"),
            "609_s016": SourceClip("609_s018"),
            "609_s017": SourceClip("609_s019"),
            "609_s018": SourceClip("609_s019", 3.0),
            "609_s019": SourceClip("609_s020"),
            "609_s020": SourceClip("609_s020", 1.5),
            "609_s037": SourceClip("609_s038"),
            "609_s038": SourceClip("609_s039"),
            "609_s039": SourceClip("609_s040"),
            "609_s040": SourceClip("609_s041"),
            "609_s041": SourceClip("609_s041", 3.0),
            "609_s051": SourceClip("609_s053"),
            "609_s053": SourceClip("609_s054"),
            "609_s054": SourceClip("609_s055"),
        }
    )
    return mapping


A_SOURCE_SHOT_MAP: dict[str, SourceClip] = _source_map_defaults()


def validate_source_scene_alignment(
    source_map: Mapping[str, SourceClip],
    scene_by_shot: Mapping[str, str],
    *,
    source_scene_by_shot: Mapping[str, str] | None = None,
) -> dict[str, str]:
    source_scenes = source_scene_by_shot or scene_by_shot
    validated: dict[str, str] = {}
    for target_shot, source_clip in source_map.items():
        target_scene = str(scene_by_shot.get(target_shot) or "").strip()
        source_scene = str(
            source_scenes.get(source_clip.source_shot) or ""
        ).strip()
        if not target_scene:
            raise ValueError(
                f"aligned target {target_shot} has no source scene"
            )
        if not source_scene:
            raise ValueError(
                f"aligned source {source_clip.source_shot} has no scene"
            )
        if source_scene != target_scene:
            raise ValueError(
                f"aligned source scene mismatch for {target_shot}: "
                f"{source_clip.source_shot} uses scene {source_scene}, "
                f"target requires scene {target_scene}"
            )
        validated[target_shot] = target_scene
    return validated


def read_shot_scene_map(path: Path) -> dict[str, str]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = {"shot_id", "scene_id"} - set(reader.fieldnames or [])
        if missing:
            raise ValueError(
                f"shot manifest {path} is missing {', '.join(sorted(missing))}"
            )
        scenes: dict[str, str] = {}
        for row in reader:
            shot_id = str(row.get("shot_id") or "").strip()
            scene_id = str(row.get("scene_id") or "").strip().zfill(2)
            if not shot_id or not scene_id:
                raise ValueError(f"empty shot/scene mapping in {path}")
            if shot_id in scenes:
                raise ValueError(f"duplicate shot id in {path}: {shot_id}")
            scenes[shot_id] = scene_id
    if not scenes:
        raise ValueError(f"shot manifest has no rows: {path}")
    return scenes


def snapshot_scene_map(shots_path: Path, output_path: Path) -> dict[str, Any]:
    report = {
        "schema_version": 1,
        "source": str(shots_path.resolve()),
        "shots": read_shot_scene_map(shots_path),
    }
    _atomic_json(output_path, report)
    return report


def write_aligned_manifests(root: Path) -> dict[str, Any]:
    shots_path = root / "shots.csv"
    with shots_path.open(encoding="utf-8-sig", newline="") as handle:
        shots = list(csv.DictReader(handle))
    scene_casts_path = root / "scene_casts.json"
    scene_casts = json.loads(scene_casts_path.read_text(encoding="utf-8"))
    report = build_609_quality_v4.write_video_manifests(
        root,
        shots,
        scene_casts,
        filename_suffix="_v4_aligned",
    )
    _atomic_json(root / "assembly_aligned" / "_aligned_manifest_report.json", report)
    return report


def write_target_manifest(
    source_manifest: Path,
    output_manifest: Path,
    *,
    shot_ids: set[str],
) -> dict[str, Any]:
    if not shot_ids:
        raise ValueError("target manifest shot ids cannot be empty")
    with source_manifest.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = list(reader.fieldnames or [])
        rows = [
            row
            for row in reader
            if str(row.get("name") or "").strip() in shot_ids
        ]
    found = {str(row.get("name") or "").strip() for row in rows}
    missing = sorted(shot_ids - found)
    if missing:
        raise ValueError(
            f"target manifest shots are missing: {', '.join(missing)}"
        )
    output_manifest.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_manifest.with_name(
        f".{output_manifest.name}.{os.getpid()}.part.csv"
    )
    try:
        with temporary.open(
            "w",
            encoding="utf-8-sig",
            newline="",
        ) as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temporary, output_manifest)
    finally:
        if temporary.exists():
            temporary.unlink()
    report = {
        "schema_version": 1,
        "source_manifest": str(source_manifest.resolve()),
        "output_manifest": str(output_manifest.resolve()),
        "shot_ids": sorted(shot_ids),
        "count": len(rows),
    }
    _atomic_json(output_manifest.with_suffix(".report.json"), report)
    return report


def build_aligned_identity_state(
    source_state_path: Path,
    provenance_path: Path,
    output_path: Path,
) -> dict[str, Any]:
    source_state = json.loads(source_state_path.read_text(encoding="utf-8"))
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    clips = provenance.get("clips") if isinstance(provenance, dict) else None
    if not isinstance(source_state, dict) or not isinstance(clips, list):
        raise ValueError("aligned identity inputs are malformed")
    aligned: dict[str, Any] = {}
    sources: dict[str, str] = {}
    for clip in clips:
        if not isinstance(clip, dict):
            raise ValueError("aligned provenance clip is not an object")
        target = str(clip.get("target_shot") or "").strip()
        source = str(clip.get("source_shot") or "").strip()
        if not target or not source or target in aligned:
            raise ValueError("aligned provenance has invalid target/source shots")
        entry = source_state.get(source)
        if not isinstance(entry, dict):
            raise ValueError(
                f"aligned identity source state is missing: {source}"
            )
        identity = entry.get("identity_qa")
        if (
            entry.get("status") != "done"
            or not isinstance(identity, dict)
            or identity.get("status") != "approved"
            or identity.get("issues")
        ):
            raise ValueError(
                f"aligned identity source is not approved: {source}"
            )
        copied = json.loads(json.dumps(entry, ensure_ascii=False))
        copied["task"] = target
        copied["aligned_source_shot"] = source
        copied["output"] = str(clip.get("target_path") or "")
        copied["downloaded_video"] = str(clip.get("target_path") or "")
        copied["downloaded_sha256"] = str(clip.get("target_sha256") or "")
        aligned[target] = copied
        sources[target] = source
    _atomic_json(output_path, aligned)
    report = {
        "schema_version": 1,
        "source_state": str(source_state_path.resolve()),
        "provenance": str(provenance_path.resolve()),
        "output_state": str(output_path.resolve()),
        "count": len(aligned),
        "sources": sources,
    }
    _atomic_json(output_path.with_suffix(".report.json"), report)
    return report


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".part",
        dir=target.parent,
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        shutil.copy2(source, temporary)
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            temporary.unlink()


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".part",
        dir=path.parent,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary_name, path)
    finally:
        temporary = Path(temporary_name)
        if temporary.exists():
            temporary.unlink()


def build_aligned_api_pool(
    root: Path,
    *,
    source_dir: Path,
    output_dir: Path,
    source_map: Mapping[str, SourceClip] | None = None,
) -> dict[str, Any]:
    mapping = dict(source_map or A_SOURCE_SHOT_MAP)
    if not mapping:
        raise ValueError("aligned API source map cannot be empty")
    normalized = {str(name): value for name, value in mapping.items()}
    if len(normalized) != len(mapping):
        raise ValueError("aligned API source map contains duplicate target shots")
    clips: list[dict[str, Any]] = []
    source_hashes: dict[str, str] = {}
    for target_shot in sorted(normalized):
        source_clip = normalized[target_shot]
        if not target_shot.startswith("609_s"):
            raise ValueError(f"invalid aligned target shot: {target_shot}")
        if source_clip.source_offset_sec < 0:
            raise ValueError(
                f"negative source offset for {target_shot}: "
                f"{source_clip.source_offset_sec}"
            )
        source_path = source_dir / f"{source_clip.source_shot}.mp4"
        if not source_path.is_file():
            raise FileNotFoundError(
                f"aligned source clip is missing for {target_shot}: {source_path}"
            )
        if source_clip.source_shot not in source_hashes:
            source_hashes[source_clip.source_shot] = _sha256(source_path)
        target_path = output_dir / f"{target_shot}.mp4"
        source_hash = source_hashes[source_clip.source_shot]
        if not target_path.is_file() or _sha256(target_path) != source_hash:
            _atomic_copy(source_path, target_path)
        target_hash = _sha256(target_path)
        if target_hash != source_hash:
            raise ValueError(
                f"aligned target hash mismatch for {target_shot}: "
                f"{target_hash} != {source_hash}"
            )
        clips.append(
            {
                "target_shot": target_shot,
                "source_shot": source_clip.source_shot,
                "source_offset_sec": source_clip.source_offset_sec,
                "source_path": str(source_path.resolve()),
                "target_path": str(target_path.resolve()),
                "source_sha256": source_hash,
                "target_sha256": target_hash,
            }
        )
    report = {
        "schema_version": 1,
        "root": str(root.resolve()),
        "source_dir": str(source_dir.resolve()),
        "output_dir": str(output_dir.resolve()),
        "count": len(clips),
        "clips": clips,
    }
    _atomic_json(output_dir / "_source_provenance.json", report)
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build hash-verified aligned 609 V4 API clips."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    snapshot = subparsers.add_parser("snapshot")
    snapshot.add_argument("--shots", type=Path, default=DEFAULT_ROOT / "shots.csv")
    snapshot.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_SCENE_SNAPSHOT,
    )
    manifests = subparsers.add_parser("manifests")
    manifests.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    targeted = subparsers.add_parser("targeted-manifest")
    targeted.add_argument("--source", type=Path, required=True)
    targeted.add_argument("--output", type=Path, required=True)
    targeted.add_argument("--shot-id", action="append", required=True)
    identity = subparsers.add_parser("identity-state")
    identity.add_argument("--source-state", type=Path, required=True)
    identity.add_argument("--provenance", type=Path, required=True)
    identity.add_argument("--output", type=Path, required=True)
    pool = subparsers.add_parser("pool")
    pool.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    pool.add_argument("--source-dir", type=Path, default=DEFAULT_SOURCE_DIR)
    pool.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    pool.add_argument(
        "--scene-snapshot",
        type=Path,
        default=DEFAULT_SCENE_SNAPSHOT,
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "snapshot":
        report = snapshot_scene_map(args.shots, args.output)
        print(
            json.dumps(
                {
                    "status": "ready",
                    "count": len(report["shots"]),
                    "output": str(args.output),
                },
                ensure_ascii=False,
            )
        )
        return 0
    if args.command == "manifests":
        report = write_aligned_manifests(args.root)
        print(json.dumps(report, ensure_ascii=False))
        return 0
    if args.command == "targeted-manifest":
        report = write_target_manifest(
            args.source,
            args.output,
            shot_ids={str(value) for value in args.shot_id},
        )
        print(json.dumps(report, ensure_ascii=False))
        return 0
    if args.command == "identity-state":
        report = build_aligned_identity_state(
            args.source_state,
            args.provenance,
            args.output,
        )
        print(json.dumps(report, ensure_ascii=False))
        return 0
    if args.command != "pool":
        raise ValueError(f"unknown command: {args.command}")
    source_scene_map = json.loads(
        args.scene_snapshot.read_text(encoding="utf-8")
    )["shots"]
    target_scene_map = read_shot_scene_map(args.root / "shots.csv")
    validate_source_scene_alignment(
        A_SOURCE_SHOT_MAP,
        target_scene_map,
        source_scene_by_shot=source_scene_map,
    )
    report = build_aligned_api_pool(
        args.root,
        source_dir=args.source_dir,
        output_dir=args.output_dir,
    )
    print(
        json.dumps(
            {
                "status": "ready",
                "count": report["count"],
                "provenance": str(
                    args.output_dir / "_source_provenance.json"
                ),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

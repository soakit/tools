from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import imageio_ffmpeg

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from scripts import assemble_video


DEFAULT_REGION = (1660, 980, 240, 90)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.part")
    try:
        temporary.write_text(
            json.dumps(value, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def teleapi_output_hashes(state_paths: Iterable[Path]) -> set[str]:
    hashes: set[str] = set()
    for path in state_paths:
        if not path.is_file():
            continue
        document = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(document, dict):
            continue
        for entry in document.values():
            if not isinstance(entry, dict):
                continue
            if (
                entry.get("provider") == "teleapi"
                and entry.get("status") == "done"
                and isinstance(entry.get("downloaded_sha256"), str)
            ):
                hashes.add(str(entry["downloaded_sha256"]).lower())
    return hashes


def remove_watermark(
    clip: Path,
    *,
    backup_dir: Path,
    region: tuple[int, int, int, int] = DEFAULT_REGION,
) -> dict[str, Any]:
    if not clip.is_file():
        raise FileNotFoundError(clip)
    media = assemble_video.probe_media(clip)
    video = next(
        (
            stream
            for stream in media.get("streams", [])
            if stream.get("codec_type") == "video"
        ),
        None,
    )
    if not isinstance(video, dict):
        raise ValueError(f"video stream is missing: {clip}")
    width = int(video.get("width") or 0)
    height = int(video.get("height") or 0)
    x, y, box_width, box_height = region
    if x <= 0 or y <= 0 or x + box_width >= width or y + box_height >= height:
        raise ValueError(f"watermark region is outside video bounds: {region}")

    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / clip.name
    if backup.exists():
        raise FileExistsError(f"watermark backup already exists: {backup}")
    original_hash = _sha256(clip)
    shutil.copy2(clip, backup)
    if _sha256(backup) != original_hash:
        raise RuntimeError(f"watermark backup verification failed: {backup}")

    temporary = clip.with_name(f".{clip.stem}.{os.getpid()}.clean.mp4")
    temporary.unlink(missing_ok=True)
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(clip),
        "-vf",
        f"delogo=x={x}:y={y}:w={box_width}:h={box_height}",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "copy",
        "-movflags",
        "+faststart",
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
            raise RuntimeError(
                f"watermark removal failed for {clip}: {result.stderr[-4000:]}"
            )
        if not temporary.is_file() or temporary.stat().st_size < 1024:
            raise RuntimeError(f"cleaned video is missing: {temporary}")
        cleaned_hash = _sha256(temporary)
        os.replace(temporary, clip)
    finally:
        temporary.unlink(missing_ok=True)
    return {
        "clip": str(clip),
        "backup": str(backup),
        "original_sha256": original_hash,
        "cleaned_sha256": cleaned_hash,
        "region": list(region),
    }


def clean_teleapi_clips(
    *,
    clip_dir: Path,
    state_paths: Iterable[Path],
    backup_dir: Path,
    report: Path,
    region: tuple[int, int, int, int] = DEFAULT_REGION,
) -> dict[str, Any]:
    hashes = teleapi_output_hashes(state_paths)
    records = []
    skipped = []
    for clip in sorted(clip_dir.glob("*.mp4")):
        current_hash = _sha256(clip)
        if current_hash not in hashes:
            skipped.append(clip.name)
            continue
        records.append(
            remove_watermark(
                clip,
                backup_dir=backup_dir,
                region=region,
            )
        )
    result = {
        "schema_version": 1,
        "status": "complete",
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "teleapi_hash_count": len(hashes),
        "cleaned": len(records),
        "skipped": len(skipped),
        "records": records,
        "skipped_clips": skipped,
    }
    _atomic_json(report, result)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Remove the fixed TeleAPI AI watermark from matching clips."
    )
    parser.add_argument(
        "--clip-dir",
        type=Path,
        default=Path("productions/609_quality_v4/video_api/A"),
    )
    parser.add_argument(
        "--state",
        type=Path,
        action="append",
        help="TeleAPI state file; repeat for sharded states.",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=Path(
            "productions/609_quality_v4/video_api/A/_watermark_originals"
        ),
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=Path(
            "productions/609_quality_v4/video_api/A/_watermark_removal.json"
        ),
    )
    parser.add_argument("--x", type=int, default=DEFAULT_REGION[0])
    parser.add_argument("--y", type=int, default=DEFAULT_REGION[1])
    parser.add_argument("--width", type=int, default=DEFAULT_REGION[2])
    parser.add_argument("--height", type=int, default=DEFAULT_REGION[3])
    args = parser.parse_args(argv)
    states = args.state
    if not states:
        states = sorted(args.clip_dir.glob("_video_state*.json"))
    try:
        result = clean_teleapi_clips(
            clip_dir=args.clip_dir,
            state_paths=states,
            backup_dir=args.backup_dir,
            report=args.report,
            region=(args.x, args.y, args.width, args.height),
        )
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

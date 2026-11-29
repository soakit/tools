from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import imageio_ffmpeg

if __package__:
    from scripts.assemble_video import probe_media
else:
    from assemble_video import probe_media


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_manifest(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"name", "duration"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"manifest missing columns: {', '.join(sorted(missing))}")
        tasks: list[dict[str, Any]] = []
        for line_number, row in enumerate(reader, 2):
            name = (row.get("name") or "").strip()
            try:
                duration = float(row.get("duration") or "")
            except ValueError as error:
                raise ValueError(f"invalid duration at row {line_number}") from error
            if not name:
                raise ValueError(f"empty task name at row {line_number}")
            tasks.append({"name": name, "duration": duration})
    if not tasks:
        raise ValueError(f"manifest contains no tasks: {path}")
    return tasks


def _decode_check(path: Path) -> None:
    result = subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-v",
            "error",
            "-xerror",
            "-i",
            str(path),
            "-map",
            "0:v:0",
            "-f",
            "null",
            "-",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode:
        raise RuntimeError(result.stderr[-4000:] or "ffmpeg decode failed")


def validate_clip(
    task: dict[str, Any],
    clip_dir: Path,
    *,
    expected_width: int,
    expected_height: int,
    duration_tolerance: float,
) -> dict[str, Any]:
    name = str(task["name"])
    path = clip_dir / f"{name}.mp4"
    result: dict[str, Any] = {
        "task": name,
        "path": str(path),
        "expected_duration_sec": task["duration"],
    }
    if not path.is_file() or path.stat().st_size == 0:
        result.update({"status": "missing", "error": "clip is missing or empty"})
        return result
    try:
        media = probe_media(path)
        streams = media.get("streams", [])
        video = [stream for stream in streams if stream.get("codec_type") == "video"]
        if len(video) != 1:
            raise ValueError(f"expected one video stream, found {len(video)}")
        stream = video[0]
        if stream.get("codec_name") != "h264":
            raise ValueError(f"unexpected video codec: {stream.get('codec_name')}")
        width = int(stream.get("width", 0))
        height = int(stream.get("height", 0))
        if (width, height) != (expected_width, expected_height):
            raise ValueError(f"unexpected dimensions: {width}x{height}")
        duration = float(media["format"]["duration"])
        minimum = float(task["duration"]) - duration_tolerance
        if duration < minimum:
            raise ValueError(
                f"clip is too short: {duration:.3f}s < {minimum:.3f}s"
            )
        _decode_check(path)
    except (OSError, RuntimeError, ValueError) as error:
        result.update({"status": "invalid", "error": str(error)})
        return result

    result.update(
        {
            "status": "valid",
            "bytes": path.stat().st_size,
            "duration_sec": duration,
            "width": width,
            "height": height,
            "video_codec": stream.get("codec_name"),
            "sha256": _sha256(path),
        }
    )
    return result


def validate_clips(
    manifest: Path,
    clip_dir: Path,
    *,
    expected_width: int = 1920,
    expected_height: int = 1080,
    duration_tolerance: float = 0.5,
) -> dict[str, Any]:
    tasks = load_manifest(manifest)
    clips = [
        validate_clip(
            task,
            clip_dir,
            expected_width=expected_width,
            expected_height=expected_height,
            duration_tolerance=duration_tolerance,
        )
        for task in tasks
    ]
    missing = sum(item["status"] == "missing" for item in clips)
    invalid = sum(item["status"] == "invalid" for item in clips)
    valid = sum(item["status"] == "valid" for item in clips)
    return {
        "ready": missing == 0 and invalid == 0,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "manifest": str(manifest),
        "clip_dir": str(clip_dir),
        "expected_width": expected_width,
        "expected_height": expected_height,
        "duration_tolerance_sec": duration_tolerance,
        "totals": {
            "tasks": len(tasks),
            "valid": valid,
            "missing": missing,
            "invalid": invalid,
        },
        "clips": clips,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate every downloaded video clip.")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--clip-dir", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--duration-tolerance", type=float, default=0.5)
    args = parser.parse_args()
    try:
        report = validate_clips(
            args.manifest,
            args.clip_dir,
            expected_width=args.width,
            expected_height=args.height,
            duration_tolerance=args.duration_tolerance,
        )
        report_path = args.report or args.clip_dir / "_clip_validation.json"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except (OSError, ValueError) as error:
        print(f"error: {error}")
        return 1
    print(json.dumps(report["totals"], ensure_ascii=False))
    return 0 if report["ready"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

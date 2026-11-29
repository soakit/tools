from __future__ import annotations

import argparse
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

EXPECTED_COUNTS = {"A": (75, 0), "B": (42, 33), "C": (25, 50)}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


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
            "-map",
            "0:a:0",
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


def validate_final(
    output: Path,
    report_path: Path,
    *,
    expected_width: int,
    expected_height: int,
    expected_fps: float,
    expected_duration_sec: float,
    duration_tolerance: float,
    expected_api_clips: int,
    expected_local_clips: int,
) -> dict[str, Any]:
    if not output.is_file() or output.stat().st_size < 1024:
        raise ValueError(f"final output is missing or too small: {output}")
    if not report_path.is_file():
        raise ValueError(f"assembly report is missing: {report_path}")
    assembly = json.loads(report_path.read_text(encoding="utf-8"))
    if assembly.get("status") != "complete":
        raise ValueError(f"assembly report is not complete: {report_path}")
    if int(assembly.get("api_clips", -1)) != expected_api_clips:
        raise ValueError(
            f"unexpected API clip count: {assembly.get('api_clips')} != {expected_api_clips}"
        )
    if int(assembly.get("local_clips", -1)) != expected_local_clips:
        raise ValueError(
            f"unexpected local clip count: {assembly.get('local_clips')} != {expected_local_clips}"
        )

    media = probe_media(output)
    streams = media.get("streams", [])
    videos = [stream for stream in streams if stream.get("codec_type") == "video"]
    audios = [stream for stream in streams if stream.get("codec_type") == "audio"]
    if len(videos) != 1 or len(audios) != 1:
        raise ValueError(
            f"expected one video and one audio stream, found {len(videos)} and {len(audios)}"
        )
    video = videos[0]
    audio = audios[0]
    if video.get("codec_name") != "h264":
        raise ValueError(f"unexpected video codec: {video.get('codec_name')}")
    if audio.get("codec_name") != "aac":
        raise ValueError(f"unexpected audio codec: {audio.get('codec_name')}")
    width = int(video.get("width", 0))
    height = int(video.get("height", 0))
    if (width, height) != (expected_width, expected_height):
        raise ValueError(f"unexpected dimensions: {width}x{height}")
    fps = video.get("fps")
    if fps is None or abs(float(fps) - expected_fps) > 0.01:
        raise ValueError(f"unexpected frame rate: {fps}")
    duration = float(media["format"]["duration"])
    if abs(duration - expected_duration_sec) > duration_tolerance:
        raise ValueError(
            f"unexpected duration: {duration:.3f}s, expected {expected_duration_sec:.3f}s"
        )
    _decode_check(output)

    return {
        "status": "valid",
        "ready": True,
        "output": str(output),
        "assembly_report": str(report_path),
        "bytes": output.stat().st_size,
        "sha256": _sha256(output),
        "duration_sec": duration,
        "width": width,
        "height": height,
        "fps": float(fps),
        "video_codec": video["codec_name"],
        "audio_codec": audio["codec_name"],
        "frames": assembly.get("frames"),
        "api_clips": assembly.get("api_clips"),
        "local_clips": assembly.get("local_clips"),
    }


def validate_set(
    *,
    output_dir: Path,
    assembly_root: Path,
    prefix: str,
    expected_duration_sec: float,
    width: int = 1920,
    height: int = 1080,
    fps: int = 30,
    duration_tolerance: float = 0.25,
) -> dict[str, Any]:
    results: dict[str, Any] = {}
    for version, (api_count, local_count) in EXPECTED_COUNTS.items():
        output = output_dir / f"{prefix}_{version}.mp4"
        report = assembly_root / version / "_assembly_report.json"
        try:
            results[version] = validate_final(
                output,
                report,
                expected_width=width,
                expected_height=height,
                expected_fps=fps,
                expected_duration_sec=expected_duration_sec,
                duration_tolerance=duration_tolerance,
                expected_api_clips=api_count,
                expected_local_clips=local_count,
            )
        except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as error:
            results[version] = {
                "status": "invalid",
                "output": str(output),
                "assembly_report": str(report),
                "error": str(error),
            }
    return {
        "ready": all(item["status"] == "valid" for item in results.values()),
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "expected_duration_sec": expected_duration_sec,
        "width": width,
        "height": height,
        "fps": fps,
        "versions": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate assembled episode outputs.")
    parser.add_argument("--output-dir", type=Path, default=Path("final"))
    parser.add_argument(
        "--assembly-root",
        type=Path,
        default=Path("productions/609_quality_v1/assembly"),
    )
    parser.add_argument("--prefix", required=True)
    parser.add_argument("--duration", type=float, required=True)
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--duration-tolerance", type=float, default=0.25)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    report = validate_set(
        output_dir=args.output_dir,
        assembly_root=args.assembly_root,
        prefix=args.prefix,
        expected_duration_sec=args.duration,
        width=args.width,
        height=args.height,
        fps=args.fps,
        duration_tolerance=args.duration_tolerance,
    )
    report_path = args.report or args.output_dir / "_final_validation.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({"ready": report["ready"], "versions": {
        version: item["status"] for version, item in report["versions"].items()
    }}, ensure_ascii=False))
    return 0 if report["ready"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

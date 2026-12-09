from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import imageio_ffmpeg

if __package__:
    from scripts.assemble_video import probe_media
else:
    from assemble_video import probe_media

EXPECTED_COUNTS = {"A": (75, 0), "B": (42, 33), "C": (25, 50)}
V2_EXPECTED_FRAMES = 13806
V2_DURATION_SEC = 460.18
V1_HASHES = {
    "A": "b1d12cb62c8b95c9063c760cb9edd8a7a0b89b0f31c4e66f7982a794e9ada31b",
    "B": "22c04d50b4073e19caaccabd5f26db30105fba2e9942c04241605f8386ca5723",
    "C": "ed36e46a3d03180837a663db39164b9b250983af5ba16f1c0915d0132649c10d",
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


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


def count_video_frames(path: Path) -> int:
    if not path.is_file():
        raise ValueError(f"video is missing: {path}")
    result = subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-xerror",
            "-i",
            str(path),
            "-map",
            "0:v:0",
            "-an",
            "-c:v",
            "rawvideo",
            "-f",
            "null",
            "-progress",
            "pipe:1",
            "-",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode:
        raise ValueError(result.stderr[-4000:] or f"could not decode video: {path}")
    frames = [
        int(line.partition("=")[2])
        for line in result.stdout.splitlines()
        if line.startswith("frame=") and line.partition("=")[2].isdigit()
    ]
    if not frames:
        raise ValueError(f"could not count video frames: {path}")
    return frames[-1]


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


def validate_report_values(
    report: dict[str, Any],
    *,
    expected_api: int,
    expected_local: int,
    expected_frames: int,
) -> dict[str, Any]:
    if not isinstance(report, dict):
        raise ValueError("assembly report is not an object")

    def count(name: str) -> int:
        value = report.get(name)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(
                f"invalid assembly report frame count field {name}: {value!r}"
            )
        return value

    api_clips = count("api_clips")
    local_clips = count("local_clips")
    frames = count("frames")
    if api_clips != expected_api:
        raise ValueError(
            f"unexpected API clip count: {api_clips} != {expected_api}"
        )
    if local_clips != expected_local:
        raise ValueError(
            f"unexpected local clip count: {local_clips} != {expected_local}"
        )
    if frames != expected_frames:
        raise ValueError(
            f"unexpected assembly frame count: {frames} != {expected_frames}"
        )
    if report.get("pipeline_version") in {2, 3}:
        assembly_version = str(report.get("assembly_version") or "C").upper()
        expected_counts = {
            "A": (75, 0),
            "B": (42, 33),
            "C": (25, 50),
        }.get(assembly_version)
        if expected_counts is None:
            raise ValueError(
                f"unsupported assembly version for final contract: {assembly_version}"
            )
        if (
            (expected_api, expected_local, expected_frames)
            != (*expected_counts, 13806)
        ):
            raise ValueError(
                f"{assembly_version} final contract requires "
                f"{expected_counts[0]} API, {expected_counts[1]} local, "
                "and 13806 frames"
            )
        duration = report.get("expected_duration_sec")
        if (
            isinstance(duration, bool)
            or not isinstance(duration, (int, float))
            or abs(float(duration) - V2_DURATION_SEC) > 0.001
        ):
            raise ValueError("v2 final contract requires exactly 460.18s")
        fps = report.get("fps")
        if (
            isinstance(fps, bool)
            or not isinstance(fps, (int, float))
            or abs(float(fps) - 30) > 0.001
        ):
            raise ValueError("v2 final contract requires exactly 30 fps")
        if report.get("width") != 1920 or report.get("height") != 1080:
            raise ValueError("v2 final contract requires 1920x1080")
        if str(report.get("video_codec") or "").lower() != "h264":
            raise ValueError("v2 final contract requires H.264 video")
        if str(report.get("audio_codec") or "").lower() != "aac":
            raise ValueError("v2 final contract requires AAC audio")
        if report.get("pipeline_version") == 3:
            if report.get("timeline_duration_adjustments") != []:
                raise ValueError(
                    "v4 final contract rejects moved timeline boundaries"
                )
            api_fit = report.get("api_fit")
            if not isinstance(api_fit, list) or len(api_fit) != api_clips:
                raise ValueError(
                    "v4 final contract requires exact API fit evidence"
                )
            continuity = report.get("continuity_summary")
            if (
                not isinstance(continuity, dict)
                or continuity.get("anchored_boundaries") != 16
                or continuity.get("anchor_frames") != 8
            ):
                raise ValueError(
                    "v4 final contract requires complete continuity summary"
                )
            timeline_sync = report.get("timeline_sync")
            if (
                not isinstance(timeline_sync, dict)
                or timeline_sync.get("max_boundary_error_frames") != 0
            ):
                raise ValueError(
                    "v4 final contract requires exact timeline sync evidence"
                )
    return {
        "ready": True,
        "api_clips": api_clips,
        "local_clips": local_clips,
        "frames": frames,
        "expected_duration_sec": report.get("expected_duration_sec"),
    }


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
    expected_frames: int | None = None,
) -> dict[str, Any]:
    if not output.is_file() or output.stat().st_size < 1024:
        raise ValueError(f"final output is missing or too small: {output}")
    if not report_path.is_file():
        raise ValueError(f"assembly report is missing: {report_path}")
    assembly = json.loads(report_path.read_text(encoding="utf-8"))
    if assembly.get("status") != "complete":
        raise ValueError(f"assembly report is not complete: {report_path}")
    report_frames = expected_frames
    if report_frames is None:
        try:
            report_frames = int(assembly.get("frames"))
        except (TypeError, ValueError) as error:
            raise ValueError("assembly report has an invalid frame count") from error
    report_values = validate_report_values(
        assembly,
        expected_api=expected_api_clips,
        expected_local=expected_local_clips,
        expected_frames=report_frames,
    )
    report_duration = report_values["expected_duration_sec"]
    if not isinstance(report_duration, (int, float)):
        raise ValueError("assembly report has an invalid expected duration")
    if abs(float(report_duration) - expected_duration_sec) > duration_tolerance:
        raise ValueError(
            "assembly report expected duration does not match final validation: "
            f"{float(report_duration):.3f}s"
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
    decoded_frames = count_video_frames(output)
    if expected_frames is not None and decoded_frames != expected_frames:
        raise ValueError(
            f"unexpected decoded frame count: {decoded_frames} != {expected_frames}"
        )
    if decoded_frames != report_frames:
        raise ValueError(
            f"decoded frame count does not match assembly: {decoded_frames} != {report_frames}"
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
        "frames": decoded_frames,
        "api_clips": assembly.get("api_clips"),
        "local_clips": assembly.get("local_clips"),
    }


def _output_path(
    output_dir: Path,
    version: str,
    prefix: str | None,
    output_names: dict[str, str] | None,
) -> Path:
    if output_names and version in output_names:
        name = output_names[version]
        if not name or Path(name).name != name or Path(name).is_absolute():
            raise ValueError(f"invalid output filename for version {version}: {name!r}")
        return output_dir / name
    if not prefix:
        raise ValueError(f"no output filename configured for version {version}")
    return output_dir / f"{prefix}_{version}.mp4"


def _verify_v1_hashes(
    report_path: Path,
    expected_hashes: dict[str, str],
) -> bool:
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return False
    if not isinstance(report, dict) or report.get("ready") is not True:
        return False
    versions = report.get("versions")
    if not isinstance(versions, dict):
        return False
    for version, expected in expected_hashes.items():
        item = versions.get(version)
        if not isinstance(item, dict):
            return False
        actual = item.get("sha256")
        if not isinstance(actual, str) or actual.lower() != expected.lower():
            return False
    return True


def validate_outputs(
    *,
    output_dir: Path,
    assembly_root: Path,
    versions: dict[str, tuple[int, int]],
    expected_duration_sec: float,
    prefix: str | None = None,
    output_names: dict[str, str] | None = None,
    expected_frames: int | None = None,
    v1_hash_report: Path | None = None,
    width: int = 1920,
    height: int = 1080,
    fps: int = 30,
    duration_tolerance: float = 0.05,
) -> dict[str, Any]:
    if not versions:
        raise ValueError("at least one output version is required")
    results: dict[str, Any] = {}
    for version, (api_count, local_count) in versions.items():
        output = _output_path(output_dir, version, prefix, output_names)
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
                expected_frames=expected_frames,
            )
        except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as error:
            results[version] = {
                "status": "invalid",
                "output": str(output),
                "assembly_report": str(report),
                "error": str(error),
            }
    v1_hashes_unchanged = (
        _verify_v1_hashes(v1_hash_report, V1_HASHES)
        if v1_hash_report is not None
        else None
    )
    return {
        "ready": (
            v1_hashes_unchanged is not False
            and all(item["status"] == "valid" for item in results.values())
        ),
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "expected_duration_sec": expected_duration_sec,
        "expected_frames": expected_frames,
        "width": width,
        "height": height,
        "fps": fps,
        "v1_hashes_unchanged": v1_hashes_unchanged,
        "versions": results,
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
    return validate_outputs(
        output_dir=output_dir,
        assembly_root=assembly_root,
        versions=dict(EXPECTED_COUNTS),
        expected_duration_sec=expected_duration_sec,
        prefix=prefix,
        width=width,
        height=height,
        fps=fps,
        duration_tolerance=duration_tolerance,
    )


def parse_versions(values: list[str] | None) -> list[str]:
    selected: list[str] = []
    for value in values or []:
        for item in value.split(","):
            version = item.strip().upper()
            if not version:
                continue
            if version not in EXPECTED_COUNTS:
                raise ValueError(f"unknown output version: {version}")
            if version in selected:
                raise ValueError(f"duplicate --versions entries: {version}")
            selected.append(version)
    return selected or list(EXPECTED_COUNTS)


def _version_values(
    values: list[str] | None,
    *,
    option: str,
) -> dict[str, int]:
    parsed: dict[str, int] = {}
    for value in values or []:
        version, separator, raw_number = value.partition("=")
        if not separator or version not in EXPECTED_COUNTS or not raw_number:
            raise ValueError(f"{option} must use VERSION=NUMBER: {value}")
        try:
            number = int(raw_number)
        except ValueError as error:
            raise ValueError(f"{option} must use an integer: {value}") from error
        if number < 0 or version in parsed:
            raise ValueError(f"invalid or duplicate {option}: {value}")
        parsed[version] = number
    return parsed


def _output_names(values: list[str] | None) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for value in values or []:
        version, separator, name = value.partition("=")
        if not separator or version not in EXPECTED_COUNTS or not name:
            raise ValueError(f"--output-name must use VERSION=FILENAME: {value}")
        if version in parsed:
            raise ValueError(f"duplicate --output-name for version {version}")
        parsed[version] = name
    return parsed


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate assembled episode outputs.")
    parser.add_argument("--output-dir", type=Path, default=Path("final"))
    parser.add_argument(
        "--assembly-root",
        type=Path,
        default=Path("productions/609_quality_v1/assembly"),
    )
    parser.add_argument("--prefix")
    parser.add_argument(
        "--versions",
        action="append",
        help="Comma-separated versions to validate; repeatable",
    )
    parser.add_argument(
        "--output-name",
        action="append",
        help="Output filename override in VERSION=FILENAME form",
    )
    parser.add_argument(
        "--expected-api",
        action="append",
        help="API clip count override in VERSION=COUNT form",
    )
    parser.add_argument(
        "--expected-local",
        action="append",
        help="Local clip count override in VERSION=COUNT form",
    )
    parser.add_argument("--expected-frames", type=int)
    parser.add_argument("--v1-hash-report", type=Path)
    parser.add_argument("--duration", type=float, required=True)
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--duration-tolerance", type=float, default=0.05)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    try:
        selected_versions = parse_versions(args.versions)
        output_names = _output_names(args.output_name)
        api_overrides = _version_values(args.expected_api, option="--expected-api")
        local_overrides = _version_values(
            args.expected_local,
            option="--expected-local",
        )
        versions = {
            version: (
                api_overrides.get(version, EXPECTED_COUNTS[version][0]),
                local_overrides.get(version, EXPECTED_COUNTS[version][1]),
            )
            for version in selected_versions
        }
        if not args.prefix and any(
            version not in output_names for version in selected_versions
        ):
            raise ValueError("--prefix is required unless each version has --output-name")
        report = validate_outputs(
            output_dir=args.output_dir,
            assembly_root=args.assembly_root,
            versions=versions,
            expected_duration_sec=args.duration,
            prefix=args.prefix,
            output_names=output_names,
            expected_frames=args.expected_frames,
            v1_hash_report=args.v1_hash_report,
            width=args.width,
            height=args.height,
            fps=args.fps,
            duration_tolerance=args.duration_tolerance,
        )
    except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as error:
        parser.error(str(error))
    report_path = args.report or args.output_dir / "_final_validation.json"
    _atomic_json(report_path, report)
    print(
        json.dumps(
            {
                "ready": report["ready"],
                "versions": {
                    version: item["status"]
                    for version, item in report["versions"].items()
                },
            },
            ensure_ascii=False,
        )
    )
    return 0 if report["ready"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

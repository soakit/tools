from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import imageio_ffmpeg

LOCAL_MOTIONS = {"push", "pull", "left", "right", "up", "down", "still"}


@dataclass(frozen=True)
class Shot:
    shot_id: str
    start_sec: float
    end_sec: float
    duration_sec: float
    asset: str
    local_motion: str


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".part", dir=path.parent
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


def read_state(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"shots": {}, "completed": 0}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"invalid assembly state {path}: {error}") from error
    if not isinstance(state, dict) or not isinstance(state.get("shots"), dict):
        raise ValueError(f"invalid assembly state structure: {path}")
    return state


def load_shots(path: Path) -> list[Shot]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {
            "shot_id",
            "start_sec",
            "end_sec",
            "duration_sec",
            "asset",
            "local_motion",
        }
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"shot manifest missing columns: {', '.join(sorted(missing))}")
        shots: list[Shot] = []
        for line_number, row in enumerate(reader, 2):
            try:
                start = float(row["start_sec"])
                end = float(row["end_sec"])
                duration = float(row["duration_sec"])
            except (TypeError, ValueError) as error:
                raise ValueError(f"invalid time value at row {line_number}") from error
            shot_id = (row.get("shot_id") or "").strip()
            asset = (row.get("asset") or "").strip()
            motion = (row.get("local_motion") or "").strip()
            if not shot_id or not asset or not motion:
                raise ValueError(f"empty required value at row {line_number}")
            if end <= start:
                raise ValueError(f"non-positive shot duration at row {line_number}")
            if motion not in LOCAL_MOTIONS:
                raise ValueError(f"unsupported local motion {motion!r} at row {line_number}")
            shots.append(
                Shot(
                    shot_id=shot_id,
                    start_sec=start,
                    end_sec=end,
                    duration_sec=duration,
                    asset=asset,
                    local_motion=motion,
                )
            )
    if not shots:
        raise ValueError(f"no shots found in {path}")
    if abs(shots[0].start_sec) > 0.001:
        raise ValueError("shot timeline must start at 0")
    for previous, current in zip(shots, shots[1:]):
        if abs(previous.end_sec - current.start_sec) > 0.001:
            raise ValueError(
                f"shot gap from {previous.shot_id} to {current.shot_id}: "
                f"{previous.end_sec} -> {current.start_sec}"
            )
    return shots


def load_selected_api_shots(path: Path) -> set[str]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if "name" not in (reader.fieldnames or []):
            raise ValueError(f"video manifest {path} has no name column")
        names = [(row.get("name") or "").strip() for row in reader]
    if not names or any(not name for name in names):
        raise ValueError(f"video manifest {path} has empty or missing names")
    if len(set(names)) != len(names):
        raise ValueError(f"video manifest {path} contains duplicate shot names")
    return set(names)


def resolve_api_dir(root: Path, version: str = "A", override: str | None = None) -> Path:
    source_version = override or "A"
    return root / "video_api" / source_version


def _asset_path(keyframe_dir: Path, asset: str) -> Path:
    value = Path(asset)
    if value.parts and value.parts[0] == keyframe_dir.name:
        return keyframe_dir.parent / value
    return keyframe_dir / value


def build_render_plan(
    shots: list[Shot],
    selected_api: set[str],
    api_dir: Path,
    keyframe_dir: Path,
    *,
    fps: int,
) -> list[dict[str, Any]]:
    if fps <= 0:
        raise ValueError("fps must be positive")
    shot_ids = {shot.shot_id for shot in shots}
    unknown = selected_api - shot_ids
    if unknown:
        raise ValueError(f"video manifest contains unknown API shots: {sorted(unknown)}")
    plan: list[dict[str, Any]] = []
    for shot in shots:
        start_frame = math.ceil(shot.start_sec * fps)
        end_frame = math.ceil(shot.end_sec * fps)
        frames = max(1, end_frame - start_frame)
        mode = "api" if shot.shot_id in selected_api else "local"
        source = (
            api_dir / f"{shot.shot_id}.mp4"
            if mode == "api"
            else _asset_path(keyframe_dir, shot.asset)
        )
        plan.append(
            {
                "shot_id": shot.shot_id,
                "mode": mode,
                "source": source,
                "start_frame": start_frame,
                "end_frame": end_frame,
                "frames": frames,
                "duration_sec": frames / fps,
                "local_motion": shot.local_motion,
            }
        )
    return plan


def local_motion_filter(
    motion: str,
    frames: int,
    width: int,
    height: int,
    fps: int = 30,
) -> str:
    if motion not in LOCAL_MOTIONS:
        raise ValueError(f"unsupported local motion: {motion}")
    if frames <= 0 or width <= 0 or height <= 0 or fps <= 0:
        raise ValueError("frames, fps, and output dimensions must be positive")
    denominator = max(1, frames - 1)
    progress = f"min(on/{denominator},1)"
    center_x = "(iw-iw/zoom)/2"
    center_y = "(ih-ih/zoom)/2"
    zoom = "1.05"
    x = center_x
    y = center_y
    if motion == "push":
        zoom = f"1+0.06*{progress}"
    elif motion == "pull":
        zoom = f"1.06-0.06*{progress}"
    elif motion == "still":
        zoom = f"1+0.018*{progress}"
    elif motion == "left":
        x = f"(iw-iw/zoom)*(1-{progress})"
    elif motion == "right":
        x = f"(iw-iw/zoom)*{progress}"
    elif motion == "up":
        y = f"(ih-ih/zoom)*(1-{progress})"
    elif motion == "down":
        y = f"(ih-ih/zoom)*{progress}"

    overscan_width = max(width, math.ceil(width * 1.2 / 2) * 2)
    overscan_height = max(height, math.ceil(height * 1.2 / 2) * 2)
    return (
        f"scale={overscan_width}:{overscan_height}:force_original_aspect_ratio=increase,"
        f"crop={overscan_width}:{overscan_height},"
        f"zoompan=z='{zoom}':x='{x}':y='{y}':d={frames}:"
        f"s={width}x{height}:fps={fps},"
        "setsar=1,format=yuv420p"
    )




def probe_media(path: Path) -> dict[str, Any]:
    result = subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    output = result.stderr
    duration_match = re.search(
        r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", output
    )
    if not duration_match:
        raise RuntimeError(f"ffmpeg could not read media duration for {path}: {output[-4000:]}")
    hours, minutes, seconds = duration_match.groups()
    duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)

    streams: list[dict[str, Any]] = []
    video_pattern = re.compile(
        r"Stream #\d+:\d+(?:\[[^\]]+\])?(?:\([^)]+\))?: Video: "
        r"([^,\s]+).*?(\d{2,5})x(\d{2,5})"
    )
    for match in video_pattern.finditer(output):
        codec, width, height = match.groups()
        line_end = output.find("\n", match.start())
        line = output[match.start() : line_end if line_end >= 0 else None]
        fps_match = re.search(r"(\d+(?:\.\d+)?) fps", line)
        streams.append(
            {
                "codec_type": "video",
                "codec_name": codec,
                "width": int(width),
                "height": int(height),
                "fps": float(fps_match.group(1)) if fps_match else None,
            }
        )
    audio_pattern = re.compile(
        r"Stream #\d+:\d+(?:\[[^\]]+\])?(?:\([^)]+\))?: Audio: ([^,\s]+)"
    )
    for match in audio_pattern.finditer(output):
        streams.append({"codec_type": "audio", "codec_name": match.group(1)})
    if not streams:
        raise RuntimeError(f"ffmpeg found no media streams in {path}: {output[-4000:]}")
    return {"streams": streams, "format": {"duration": duration}}


def _run_ffmpeg(command: list[str]) -> None:
    result = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode:
        raise RuntimeError(result.stderr[-8000:])


def _concat_line(path: Path) -> str:
    value = path.resolve().as_posix().replace("'", "'\\''")
    return f"file '{value}'\n"


def _subtitle_filter(path: Path) -> str:
    value = str(path.resolve()).replace("\\", "/")
    value = value.replace("'", "\\'").replace(":", "\\:")
    return f"subtitles=filename='{value}'"


def _render_shot_clip(
    item: dict[str, Any],
    output: Path,
    *,
    width: int,
    height: int,
    fps: int,
    preset: str,
    crf: int,
) -> None:
    frames = int(item["frames"])
    duration = frames / fps
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    command = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    if item["mode"] == "api":
        command.extend(["-t", f"{duration:.6f}", "-i", str(item["source"])])
        video_filter = (
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},fps={fps},"
            f"tpad=stop_mode=clone:stop_duration={duration:.6f},"
            "setsar=1,format=yuv420p"
        )
    else:
        command.extend(["-i", str(item["source"])])
        video_filter = local_motion_filter(
            item["local_motion"], frames, width, height, fps
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.{os.getpid()}.part.mp4")
    command.extend(
        [
            "-vf",
            video_filter,
            "-an",
            "-frames:v",
            str(frames),
            "-c:v",
            "libx264",
            "-preset",
            preset,
            "-crf",
            str(crf),
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps),
            "-movflags",
            "+faststart",
            str(temporary),
        ]
    )
    try:
        _run_ffmpeg(command)
        if not temporary.is_file() or temporary.stat().st_size < 1024:
            raise RuntimeError(f"rendered clip is missing or too small: {temporary}")
        os.replace(temporary, output)
    finally:
        if temporary.exists():
            temporary.unlink()


def _preflight(
    plan: list[dict[str, Any]],
    audio_path: Path,
    subtitle_path: Path,
    fps: int,
) -> dict[str, Any]:
    missing_sources = [
        str(item["source"])
        for item in plan
        if not Path(item["source"]).is_file()
    ]
    if missing_sources:
        shown = "\n".join(missing_sources[:20])
        suffix = "" if len(missing_sources) <= 20 else f"\n... {len(missing_sources) - 20} more"
        raise FileNotFoundError(f"missing assembly sources:\n{shown}{suffix}")
    if not audio_path.is_file():
        raise FileNotFoundError(audio_path)
    if not subtitle_path.is_file():
        raise FileNotFoundError(subtitle_path)
    return {
        "api": sum(item["mode"] == "api" for item in plan),
        "local": sum(item["mode"] == "local" for item in plan),
        "frames": sum(item["frames"] for item in plan),
        "duration_sec": round(sum(item["frames"] for item in plan) / fps, 3),
    }


def assemble_version(
    *,
    shots_csv: Path,
    video_manifest: Path,
    api_dir: Path,
    keyframe_dir: Path,
    audio_path: Path,
    subtitle_path: Path,
    output_path: Path,
    work_dir: Path,
    width: int = 1920,
    height: int = 1080,
    fps: int = 30,
    preset: str = "medium",
    crf: int = 20,
) -> dict[str, Any]:
    shots = load_shots(shots_csv)
    selected_api = load_selected_api_shots(video_manifest)
    plan = build_render_plan(
        shots, selected_api, api_dir, keyframe_dir, fps=fps
    )
    preflight = _preflight(plan, audio_path, subtitle_path, fps)
    clips_dir = work_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    state_path = work_dir / "_assembly_state.json"
    state = read_state(state_path)
    state["version"] = output_path.stem
    state["updated_at"] = _utc_now()
    state["plan"] = {
        "shots": len(plan),
        "api": preflight["api"],
        "local": preflight["local"],
        "frames": preflight["frames"],
        "fps": fps,
        "width": width,
        "height": height,
    }
    _atomic_json(state_path, state)

    rendered = 0
    reused = 0
    source_hashes: dict[Path, str] = {}
    for index, item in enumerate(plan, 1):
        shot_id = str(item["shot_id"])
        output = clips_dir / f"{shot_id}.mp4"
        source = Path(item["source"])
        if source not in source_hashes:
            source_hashes[source] = _sha256(source)
        source_hash = source_hashes[source]
        existing = state["shots"].get(shot_id)
        reusable = (
            isinstance(existing, dict)
            and existing.get("status") == "rendered"
            and existing.get("mode") == item["mode"]
            and existing.get("source_sha256") == source_hash
            and existing.get("frames") == item["frames"]
            and output.is_file()
            and output.stat().st_size >= 1024
        )
        if reusable:
            reused += 1
            continue

        print(
            f"[clip {index}/{len(plan)}] {shot_id} {item['mode']} {item['frames']}f",
            flush=True,
        )
        _render_shot_clip(
            item,
            output,
            width=width,
            height=height,
            fps=fps,
            preset=preset,
            crf=crf,
        )
        rendered += 1
        state["shots"][shot_id] = {
            "status": "rendered",
            "mode": item["mode"],
            "source": str(source),
            "source_sha256": source_hash,
            "output": str(output),
            "frames": item["frames"],
            "bytes": output.stat().st_size,
            "rendered_at": _utc_now(),
        }
        state["completed"] = sum(
            value.get("status") == "rendered" for value in state["shots"].values()
        )
        state["updated_at"] = _utc_now()
        _atomic_json(state_path, state)

    concat_path = work_dir / "concat.txt"
    concat_path.write_text(
        "".join(_concat_line(clips_dir / f"{item['shot_id']}.mp4") for item in plan),
        encoding="utf-8",
        newline="\n",
    )
    total_frames = sum(item["frames"] for item in plan)
    timeline_duration = shots[-1].end_sec
    frame_duration = total_frames / fps
    if frame_duration + (1 / fps) < timeline_duration:
        raise RuntimeError(
            f"assembled frame plan is too short: {frame_duration:.6f}s < {timeline_duration:.6f}s"
        )
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_output = output_path.with_name(f".{output_path.stem}.{os.getpid()}.part.mp4")
    command = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_path),
        "-i",
        str(audio_path),
        "-vf",
        _subtitle_filter(subtitle_path),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "libx264",
        "-preset",
        preset,
        "-crf",
        str(crf),
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps),
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "48000",
        "-t",
        f"{timeline_duration:.6f}",
        "-movflags",
        "+faststart",
        str(temporary_output),
    ]
    try:
        _run_ffmpeg(command)
        os.replace(temporary_output, output_path)
    finally:
        if temporary_output.exists():
            temporary_output.unlink()

    media = probe_media(output_path)
    video_streams = [
        stream for stream in media.get("streams", []) if stream.get("codec_type") == "video"
    ]
    audio_streams = [
        stream for stream in media.get("streams", []) if stream.get("codec_type") == "audio"
    ]
    if len(video_streams) != 1 or len(audio_streams) != 1:
        raise RuntimeError("assembled output must contain exactly one video and one audio stream")
    video_stream = video_streams[0]
    if int(video_stream.get("width", 0)) != width or int(video_stream.get("height", 0)) != height:
        raise RuntimeError(
            f"unexpected output dimensions: {video_stream.get('width')}x{video_stream.get('height')}"
        )

    report = {
        "status": "complete",
        "output": str(output_path),
        "bytes": output_path.stat().st_size,
        "sha256": _sha256(output_path),
        "duration_sec": float(media["format"]["duration"]),
        "expected_duration_sec": round(timeline_duration, 6),
        "frames": total_frames,
        "frame_duration_sec": round(frame_duration, 6),
        "fps": fps,
        "video_fps": video_stream.get("fps"),
        "width": width,
        "height": height,
        "api_clips": preflight["api"],
        "local_clips": preflight["local"],
        "rendered": rendered,
        "reused": reused,
        "video_codec": video_stream.get("codec_name"),
        "audio_codec": audio_streams[0].get("codec_name"),
    }
    state["status"] = "complete"
    state["final"] = report
    state["updated_at"] = _utc_now()
    _atomic_json(state_path, state)
    report_path = work_dir / "_assembly_report.json"
    _atomic_json(report_path, report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Assemble an API/local hybrid episode.")
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("productions/609_quality_v1"),
    )
    parser.add_argument("--version", choices=("A", "B", "C"), required=True)
    parser.add_argument(
        "--api-source-version",
        choices=("A", "B", "C"),
        help="API clip pool to reuse; defaults to A so B/C do not submit duplicate jobs",
    )
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--subtitle", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--preset", default="medium")
    parser.add_argument("--crf", type=int, default=20)
    args = parser.parse_args()
    try:
        report = assemble_version(
            shots_csv=args.root / "shots.csv",
            video_manifest=args.root / f"video_{args.version}.csv",
            api_dir=resolve_api_dir(args.root, args.version, args.api_source_version),
            keyframe_dir=args.root / "keyframes",
            audio_path=args.audio,
            subtitle_path=args.subtitle,
            output_path=args.output,
            work_dir=args.work_dir,
            fps=args.fps,
            preset=args.preset,
            crf=args.crf,
        )
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

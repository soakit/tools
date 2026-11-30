from __future__ import annotations

import argparse
import csv
import subprocess
from pathlib import Path

import imageio_ffmpeg


def render_storyboard_video(
    storyboard_path: Path,
    asset_dir: Path,
    audio_path: Path,
    subtitle_path: Path,
    output_path: Path,
    fps: int,
    preset: str,
    crf: int,
) -> None:
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    with storyboard_path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        headers = next(reader)
        rows = list(reader)
    if headers != ["start_sec", "end_sec", "asset", "scene", "note"]:
        raise ValueError(f"Unexpected storyboard header: {headers}")

    expected_duration = max(float(row[1]) for row in rows)
    filter_parts = []
    for index, row in enumerate(rows):
        start, end, asset = float(row[0]), float(row[1]), row[2]
        source = asset_dir / asset
        if not source.is_file():
            raise FileNotFoundError(source)
        duration = end - start
        if duration <= 0:
            raise ValueError(f"Invalid storyboard duration at row {index + 2}")
        frames = max(1, round(duration * fps))
        filter_parts.append(
            f"[{index}:v]scale=1920:1080,setsar=1,format=yuv420p,"
            f"zoompan=z='min(1.045,1+0.045*on/{frames})':"
            f"x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2':"
            f"d={frames}:s=1920x1080:fps={fps},"
            f"trim=duration={duration:.3f},setpts=PTS-STARTPTS[v{index}];"
        )
    for index in range(len(rows)):
        filter_parts.append(f"[v{index}]")
    escaped_subtitle = str(subtitle_path.resolve()).replace("\\", "/").replace(":", "\\:")
    filter_parts.append(
        f"concat=n={len(rows)}:v=1:a=0,format=yuv420p,"
        f"subtitles=filename='{escaped_subtitle}'[vout]"
    )
    filter_graph = "".join(filter_parts)

    command = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    for row in rows:
        duration = float(row[1]) - float(row[0])
        command.extend(["-loop", "1", "-t", f"{duration:.3f}", "-i", str(asset_dir / row[2])])
    command.extend(
        [
            "-i", str(audio_path),
            "-filter_complex", filter_graph,
            "-map", "[vout]",
            "-map", f"{len(rows)}:a",
            "-c:v", "libx264",
            "-preset", preset,
            "-crf", str(crf),
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "192k",
            "-ar", "48000",
            "-t", f"{expected_duration:.3f}",
            "-movflags", "+faststart",
            str(output_path),
        ]
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    if result.returncode:
        raise RuntimeError(result.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description="Render an image storyboard into a burned-subtitle MP4.")
    parser.add_argument("--storyboard", type=Path, required=True)
    parser.add_argument("--asset-dir", type=Path, default=Path("assets"))
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--subtitle", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--preset", default="veryfast")
    parser.add_argument("--crf", type=int, default=22)
    args = parser.parse_args()
    render_storyboard_video(args.storyboard, args.asset_dir, args.audio, args.subtitle, args.output, args.fps, args.preset, args.crf)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

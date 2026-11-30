from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw
from imageio_ffmpeg import get_ffmpeg_exe

ROOT = Path(__file__).resolve().parents[1]

EPISODES = {
    609: "夏言的死穴",
    610: "夏言弃市",
    611: "隐藏的精英",
    612: "徐阶的隐忍",
    613: "仇鸾覆灭",
    614: "五龙潜渊",
    615: "沈链之勇",
    616: "杨继盛",
    617: "死劾严嵩",
    618: "椒山就义",
    619: "赵文华祭海",
    620: "奇才胡宗宪",
    621: "胡宗宪上任",
    622: "绝世高手俞大猷",
    623: "天下第一幕僚",
    624: "海盗汪直",
    625: "和尚徐海",
    626: "王翠翘",
    627: "徐海入侵",
    628: "徐海覆灭",
    629: "汪直上岸",
    630: "戚继光登场",
}


def episode_paths(episode: int) -> tuple[str, Path, Path, Path, Path, Path]:
    title = EPISODES[episode]
    stem = f"第{episode:03d}集_{title}"
    storyboard = ROOT / "storyboards" / f"第{episode:03d}集_v3.csv"
    audio = ROOT / "srts_continued_audio" / "audio" / f"{stem}.wav"
    subtitle = ROOT / "srts_continued_audio" / "srts" / f"{stem}.srt"
    output = ROOT / "renders" / f"{stem}.mp4"
    qa_sheet = ROOT / "reference_381" / f"_{episode:03d}_render_sheet.jpg"
    return stem, storyboard, audio, subtitle, output, qa_sheet


def expected_duration(storyboard: Path) -> float:
    with storyboard.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))[1:]
    return max(float(row[1]) for row in rows)


def render_episode(episode: int, timeout_seconds: int) -> None:
    stem, storyboard, audio, subtitle, output, _ = episode_paths(episode)
    if not storyboard.is_file():
        raise FileNotFoundError(storyboard)
    if not audio.is_file():
        raise FileNotFoundError(audio)
    if not subtitle.is_file():
        raise FileNotFoundError(subtitle)
    command = [
        sys.executable,
        str(ROOT / "scripts" / "render_storyboard_video.py"),
        "--storyboard", str(storyboard),
        "--asset-dir", str(ROOT / "assets"),
        "--audio", str(audio),
        "--subtitle", str(subtitle),
        "--output", str(output),
        "--fps", "30",
        "--preset", "veryfast",
        "--crf", "22",
    ]
    result = subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", timeout=timeout_seconds)
    if result.returncode:
        log_path = ROOT / "renders" / f"_{episode:03d}_render_error.log"
        log_path.write_text(result.stderr, encoding="utf-8")
        raise RuntimeError(f"render failed for episode {episode}; log: {log_path}")


def probe_duration(path: Path) -> float:
    result = subprocess.run([get_ffmpeg_exe(), "-hide_banner", "-i", str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    match = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", result.stderr)
    if not match:
        raise RuntimeError(f"unable to probe duration: {path}")
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)

def parse_media_output(output: str) -> dict:
    duration_match = re.search(
        r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", output
    )
    if not duration_match:
        raise RuntimeError("ffmpeg output has no media duration")
    hours, minutes, seconds = duration_match.groups()
    duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)

    video_line = next(
        (line for line in output.splitlines() if ": Video: " in line), None
    )
    audio_line = next(
        (line for line in output.splitlines() if ": Audio: " in line), None
    )
    if video_line is None or audio_line is None:
        raise RuntimeError("ffmpeg output must contain video and audio streams")

    video_codec = re.search(r"Video: ([^,\s]+)", video_line)
    dimensions = re.search(r"(\d{2,5})x(\d{2,5})", video_line)
    fps = re.search(r"(\d+(?:\.\d+)?) fps", video_line)
    audio_codec = re.search(r"Audio: ([^,\s]+)", audio_line)
    sample_rate = re.search(r"(\d+) Hz", audio_line)
    if not all((video_codec, dimensions, fps, audio_codec, sample_rate)):
        raise RuntimeError("ffmpeg output lacks required stream details")

    return {
        "duration_seconds": duration,
        "video_codec": video_codec.group(1).lower(),
        "width": int(dimensions.group(1)),
        "height": int(dimensions.group(2)),
        "fps": float(fps.group(1)),
        "audio_codec": audio_codec.group(1).lower(),
        "audio_sample_rate_hz": int(sample_rate.group(1)),
    }

def validate_media(media: dict, expected_duration: float) -> dict:
    delta = round(float(media["duration_seconds"]) - expected_duration, 3)
    checks = {
        "duration_ok": abs(delta) <= 0.2,
        "video_codec_ok": media.get("video_codec") == "h264",
        "video_size_ok": media.get("width") == 1920 and media.get("height") == 1080,
        "fps_ok": abs(float(media.get("fps", 0)) - 30.0) <= 0.01,
        "audio_codec_ok": media.get("audio_codec") == "aac",
        "audio_sample_rate_ok": media.get("audio_sample_rate_hz") == 48000,
    }
    return {
        **media,
        "expected_duration_seconds": expected_duration,
        "duration_delta_seconds": delta,
        **checks,
        "media_ok": all(checks.values()),
    }

def probe_media(path: Path) -> dict:
    result = subprocess.run(
        [get_ffmpeg_exe(), "-hide_banner", "-i", str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return parse_media_output(result.stderr)


def make_qa_sheet(episode: int, expected: float, media: dict, output: Path, qa_sheet: Path) -> Path:
    qa_sheet.parent.mkdir(parents=True, exist_ok=True)
    safe_times = [10.0, 120.0, 240.0, 360.0, max(10.0, expected - 45.0), max(10.0, expected - 25.0)]
    frames = []
    for index, timestamp in enumerate(safe_times):
        frame_path = output.parent / f"_{episode:03d}_qa_{index}.jpg"
        command = [
            get_ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error",
            "-ss", f"{timestamp:.3f}", "-i", str(output),
            "-frames:v", "1", "-vf", "scale=640:360", "-q:v", "3", str(frame_path),
        ]
        subprocess.run(command, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        frames.append(frame_path)

    sheet = Image.new("RGB", (1920, 720), "#202020")
    draw = ImageDraw.Draw(sheet)
    for index, (frame_path, timestamp) in enumerate(zip(frames, safe_times)):
        with Image.open(frame_path) as source:
            image = source.convert("RGB").resize((640, 360), Image.Resampling.LANCZOS)
        x = (index % 3) * 640
        y = (index // 3) * 360
        sheet.paste(image, (x, y))
        draw.rectangle((x + 8, y + 8, x + 216, y + 36), fill="black")
        draw.text((x + 16, y + 15), f"EP {episode} / {timestamp:.0f}s", fill="white")
    sheet.save(qa_sheet, quality=92)
    media_check = ROOT / "reference_381" / f"_{episode:03d}_media_check.json"
    report = {
        "episode": episode,
        **validate_media(media, expected),
        "video": str(output.relative_to(ROOT)),
        "qa_sheet": str(qa_sheet.relative_to(ROOT)),
    }
    media_check.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return qa_sheet


def process_episode(episode: int, skip_render: bool, skip_qa: bool, timeout_seconds: int) -> dict:
    stem, storyboard, _, _, output, qa_sheet = episode_paths(episode)
    expected = expected_duration(storyboard)
    if not skip_render:
        render_episode(episode, timeout_seconds)
    if not output.is_file():
        raise FileNotFoundError(output)
    media = probe_media(output)
    result = {
        "episode": episode,
        "title": stem,
        **validate_media(media, expected),
        "output": str(output.relative_to(ROOT)),
    }
    if not skip_qa:
        sheet_path = make_qa_sheet(episode, expected, media, output, qa_sheet)
        result["qa_sheet"] = str(sheet_path.relative_to(ROOT))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Render and QA continued episodes.")
    parser.add_argument("--from", dest="start_episode", type=int)
    parser.add_argument("--to", dest="end_episode", type=int)
    parser.add_argument("--episodes", nargs="*", type=int)
    parser.add_argument("--skip-render", action="store_true")
    parser.add_argument("--skip-qa", action="store_true")
    parser.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args()
    if args.episodes:
        episodes = args.episodes
    else:
        episodes = list(EPISODES)
        if args.start_episode is not None or args.end_episode is not None:
            start = args.start_episode or min(EPISODES)
            end = args.end_episode or max(EPISODES)
            episodes = [episode for episode in episodes if start <= episode <= end]
    reports = []
    for episode in episodes:
        print(f"[QA] episode {episode}: start", flush=True)
        report = process_episode(episode, args.skip_render, args.skip_qa, args.timeout)
        reports.append(report)
        print("[QA] " + json.dumps(report, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

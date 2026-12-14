from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from scripts import approve_v4_video_reviews, build_video_review_contacts


TILE_WIDTH = 192
TILE_HEIGHT = 108
CLIPS_PER_CONTACT_SHEET = 6
WATERMARK_REGION = (1660, 980, 240, 90)
WATERMARK_THRESHOLD = 0.26


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.part")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def parse_events(log_text: str, detector: str) -> list[dict[str, float]]:
    starts: list[float] = []
    durations: list[float] = []
    ends: list[float] = []
    for line in log_text.splitlines():
        match = re.search(rf"lavfi\.{detector}\.freeze_start:\s*([0-9.]+)", line)
        if match:
            starts.append(float(match.group(1)))
            continue
        match = re.search(rf"lavfi\.{detector}\.freeze_duration:\s*([0-9.]+)", line)
        if match:
            durations.append(float(match.group(1)))
            continue
        match = re.search(rf"lavfi\.{detector}\.freeze_end:\s*([0-9.]+)", line)
        if match:
            ends.append(float(match.group(1)))
    events: list[dict[str, float]] = []
    for index, start in enumerate(starts):
        events.append(
            {
                "start_sec": start,
                "duration_sec": (
                    durations[index]
                    if index < len(durations)
                    else max(0.0, ends[index] - start)
                    if index < len(ends)
                    else 0.0
                ),
                "end_sec": (
                    ends[index]
                    if index < len(ends)
                    else start
                    + (durations[index] if index < len(durations) else 0.0)
                ),
            }
        )
    return events


def map_events_to_shots(
    events: list[dict[str, float]],
    shots: list[dict[str, str]],
) -> list[dict[str, Any]]:
    ranges = [
        (
            str(shot["shot_id"]),
            float(shot["start_sec"]),
            float(shot["end_sec"]),
        )
        for shot in shots
    ]
    mapped: list[dict[str, Any]] = []
    for event in events:
        midpoint = event["start_sec"] + event["duration_sec"] / 2
        shot_id = next(
            (
                candidate
                for candidate, start, end in ranges
                if start <= midpoint < end
            ),
            None,
        )
        mapped.append({**event, "shot_id": shot_id})
    return mapped


def _run_scan(
    *,
    media: Path,
    video_filter: str,
    detector: str,
    log_path: Path,
) -> tuple[list[dict[str, float]], str]:
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-nostats",
        "-loglevel",
        "info",
        "-i",
        str(media),
        "-vf",
        video_filter,
        "-an",
        "-f",
        "null",
        "-",
    ]
    result = subprocess.run(
        command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(result.stderr, encoding="utf-8")
    if result.returncode:
        raise RuntimeError(
            f"{detector} scan failed for {media}: {result.stderr[-4000:]}"
        )
    return parse_events(result.stderr, detector), result.stderr


def watermark_score(frame: np.ndarray, mask: np.ndarray) -> float:
    background = ~mask
    return max(
        0.0,
        (
            float(frame[mask].mean())
            - float(frame[background].mean())
        )
        / 255.0,
    )


def load_watermark_mask(watermarked: Path, cleaned: Path) -> np.ndarray:
    first = np.asarray(Image.open(watermarked).convert("L"), dtype=np.int16)
    second = np.asarray(Image.open(cleaned).convert("L"), dtype=np.int16)
    if first.shape != second.shape:
        raise ValueError("watermark calibration pair dimensions do not match")
    mask = np.abs(first - second) > 20
    if not mask.any():
        raise ValueError("watermark calibration pair produced an empty mask")
    return mask


def scan_watermark_media(
    media: Path,
    *,
    mask: np.ndarray,
    sample_fps: float = 1.0,
) -> dict[str, Any]:
    x, y, width, height = WATERMARK_REGION
    if mask.shape != (height, width):
        raise ValueError(
            f"watermark mask shape {mask.shape} does not match region "
            f"{(height, width)}"
        )
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(media),
        "-vf",
        (
            f"fps={sample_fps},"
            f"crop={width}:{height}:{x}:{y},"
            "format=gray"
        ),
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray",
        "-",
    ]
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    frame_bytes = width * height
    scores: list[float] = []
    assert process.stdout is not None
    while True:
        payload = process.stdout.read(frame_bytes)
        if len(payload) < frame_bytes:
            break
        frame = np.frombuffer(payload, dtype=np.uint8).reshape(height, width)
        scores.append(watermark_score(frame, mask))
    assert process.stderr is not None
    stderr = process.stderr.read()
    returncode = process.wait()
    if returncode:
        raise RuntimeError(
            f"watermark scan failed for {media}: "
            f"{stderr.decode('utf-8', errors='replace')[-4000:]}"
        )
    values = np.asarray(scores, dtype=np.float32)
    if not len(values):
        raise RuntimeError(f"watermark scan produced no frames: {media}")
    return {
        "media": str(media),
        "samples": len(values),
        "min": float(values.min()),
        "p50": float(np.percentile(values, 50)),
        "p95": float(np.percentile(values, 95)),
        "p99": float(np.percentile(values, 99)),
        "max": float(values.max()),
        "above_threshold": int((values >= WATERMARK_THRESHOLD).sum()),
    }


def _draw_tile(
    sheet: Image.Image,
    draw: ImageDraw.ImageDraw,
    source: Path,
    *,
    x: int,
    y: int,
    label: str,
) -> None:
    with Image.open(source) as opened:
        opened.load()
        image = opened.convert("RGB")
    try:
        tile = build_video_review_contacts.ImageOps.fit(
            image,
            (TILE_WIDTH, TILE_HEIGHT),
            method=Image.Resampling.LANCZOS,
        )
        sheet.paste(tile, (x, y))
        tile.close()
    finally:
        image.close()
    draw.rectangle((x, y, x + 150, y + 17), fill=(0, 0, 0))
    draw.text((x + 4, y + 3), label[:28], fill="white")


def build_full_scope_contact_sheets(
    *,
    root: Path,
    version: str,
    shots: list[dict[str, str]],
    clip_dir: Path,
) -> dict[str, Any]:
    frame_dir = clip_dir / f"final_review_frames_{version.lower()}"
    frame_dir.mkdir(parents=True, exist_ok=True)
    sheets: list[dict[str, Any]] = []
    fractions = tuple(approve_v4_video_reviews.REVIEW_FRACTIONS)
    for part, start in enumerate(
        range(0, len(shots), CLIPS_PER_CONTACT_SHEET),
        1,
    ):
        chunk = shots[start : start + CLIPS_PER_CONTACT_SHEET]
        sheet = Image.new("RGB", (1920, 1080), (12, 12, 12))
        draw = ImageDraw.Draw(sheet)
        try:
            for row_index, shot in enumerate(chunk):
                shot_id = str(shot["shot_id"])
                clip = clip_dir / f"{shot_id}.mp4"
                keyframe = root / str(shot["asset"])
                if not clip.is_file():
                    raise FileNotFoundError(f"local clip is missing: {clip}")
                if not keyframe.is_file():
                    raise FileNotFoundError(f"keyframe is missing: {keyframe}")
                samples = build_video_review_contacts.extract_review_samples(
                    clip,
                    keyframe,
                    frame_dir,
                )
                labels = ["KEYFRAME", *[f"{value:.1%}" for value in fractions]]
                for column, (sample, label) in enumerate(
                    zip(samples, labels, strict=True)
                ):
                    _draw_tile(
                        sheet,
                        draw,
                        sample,
                        x=column * TILE_WIDTH,
                        y=row_index * TILE_HEIGHT,
                        label=f"{shot_id} {label}",
                    )
        finally:
            output = clip_dir / f"final_review_contact_{part:02d}.jpg"
            sheet.save(output, quality=90, optimize=True)
            sheet.close()
        sheets.append(
            {
                "path": str(output),
                "sha256": sha256(output),
                "bytes": output.stat().st_size,
            }
        )
    return {
        "clips": len(shots),
        "samples_per_shot": len(fractions),
        "plus_keyframe_per_row": 1,
        "frame_dir": str(frame_dir),
        "sheets": sheets,
    }


def audit(
    *,
    root: Path,
    version: str = "A",
    output_name: str | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    normalized = version.upper()
    plan = read_json(root / "_v5_plan.json")
    shots = read_csv(root / "shots.csv")
    output_name = output_name or str(plan["output_names"][normalized])
    final_path = root / "final" / output_name
    if not final_path.is_file():
        raise FileNotFoundError(f"final video is missing: {final_path}")
    validation = read_json(root / "assembly" / "_final_validation.json")
    version_validation = validation["versions"][normalized]
    if not version_validation.get("ready"):
        raise ValueError(f"final media validation is not ready for {normalized}")

    clip_dir = root / "assembly" / normalized / "clips"
    contacts = build_full_scope_contact_sheets(
        root=root,
        version=normalized,
        shots=shots,
        clip_dir=clip_dir,
    )
    freeze_log = root / "assembly" / normalized / "_freeze_scan_top_final.log"
    black_log = root / "assembly" / normalized / "_black_scan_final.log"
    freeze_events, _ = _run_scan(
        media=final_path,
        video_filter="crop=iw:ih*0.2:0:0,freezedetect=n=0.003:d=0.5",
        detector="freezedetect",
        log_path=freeze_log,
    )
    black_events, _ = _run_scan(
        media=final_path,
        video_filter="blackdetect=d=0.1:pix_th=0.1:pic_th=0.98",
        detector="blackdetect",
        log_path=black_log,
    )
    freeze_mapped = map_events_to_shots(freeze_events, shots)
    black_mapped = map_events_to_shots(black_events, shots)

    template_dir = (
        REPOSITORY_ROOT
        / "productions"
        / "610_video_v5"
        / "assembly"
        / "A"
        / "_watermark_pair"
    )
    watermarked = template_dir / "watermarked.png"
    cleaned = template_dir / "cleaned.png"
    mask = load_watermark_mask(watermarked, cleaned)
    known_watermarked_score = watermark_score(
        np.asarray(Image.open(watermarked).convert("L"), dtype=np.uint8),
        mask,
    )
    known_cleaned_score = watermark_score(
        np.asarray(Image.open(cleaned).convert("L"), dtype=np.uint8),
        mask,
    )
    calibration = {
        "pair": [str(watermarked), str(cleaned)],
        "mask_pixels": int(mask.sum()),
        "threshold": WATERMARK_THRESHOLD,
        "known_watermarked_score": known_watermarked_score,
        "known_cleaned_score": known_cleaned_score,
    }
    if not (
        known_watermarked_score >= WATERMARK_THRESHOLD
        and known_cleaned_score < WATERMARK_THRESHOLD
    ):
        raise ValueError(f"watermark template calibration failed: {calibration}")

    final_watermark = scan_watermark_media(final_path, mask=mask)
    source_scans = [
        scan_watermark_media(
            clip_dir / f"{shot['shot_id']}.mp4",
            mask=mask,
        )
        for shot in shots
    ]
    source_above = sum(item["above_threshold"] for item in source_scans)
    status = (
        "release_ready"
        if not freeze_mapped
        and not black_mapped
        and not final_watermark["above_threshold"]
        and not source_above
        else "rejected"
    )
    return {
        "schema_version": 1,
        "status": status,
        "version": normalized,
        "output": {
            **version_validation,
            "path": str(final_path),
        },
        "contact_sheets": contacts,
        "freeze_scan": {
            "status": "pass" if not freeze_mapped else "fail",
            "region": "top 20 percent",
            "noise": 0.003,
            "minimum_duration_sec": 0.5,
            "events": len(freeze_mapped),
            "mapped_events": freeze_mapped,
            "log": str(freeze_log),
            "log_sha256": sha256(freeze_log),
        },
        "black_scan": {
            "status": "pass" if not black_mapped else "fail",
            "minimum_duration_sec": 0.1,
            "pixel_threshold": 0.1,
            "picture_ratio": 0.98,
            "events": len(black_mapped),
            "mapped_events": black_mapped,
            "log": str(black_log),
            "log_sha256": sha256(black_log),
        },
        "watermark_scan": {
            "status": (
                "pass"
                if not final_watermark["above_threshold"] and not source_above
                else "fail"
            ),
            "calibration": calibration,
            "source": {
                "clips": len(source_scans),
                "samples": sum(item["samples"] for item in source_scans),
                "above_threshold": source_above,
            },
            "final": final_watermark,
            "region": {
                "x": WATERMARK_REGION[0],
                "y": WATERMARK_REGION[1],
                "width": WATERMARK_REGION[2],
                "height": WATERMARK_REGION[3],
            },
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Audit final per-shot keyframes, freeze/black regions, and provider "
            "watermark evidence after V5 media validation."
        )
    )
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--version", default="A")
    parser.add_argument("--output-name")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)
    try:
        report = audit(
            root=args.root,
            version=args.version,
            output_name=args.output_name,
        )
        report_path = (
            args.report
            or args.root.resolve()
            / "assembly"
            / f"_final_media_audit_{args.version.upper()}.json"
        )
        write_json(report_path, report)
        print(json.dumps(report, ensure_ascii=False))
        return 0 if report["status"] == "release_ready" else 2
    except (OSError, ValueError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

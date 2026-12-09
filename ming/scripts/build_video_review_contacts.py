from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageOps

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from scripts import approve_v4_video_reviews, assemble_video


TILE_WIDTH = 192
TILE_HEIGHT = 108
ROW_LABEL_WIDTH = 0


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _manifest_rows(manifest: Path) -> list[dict[str, str]]:
    with manifest.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = {"name", "ref_image"} - set(reader.fieldnames or [])
        if missing:
            raise ValueError(
                f"manifest missing columns: {', '.join(sorted(missing))}"
            )
        rows = list(reader)
    if not rows:
        raise ValueError(f"manifest has no clips: {manifest}")
    return rows


def _resolve_keyframe(root: Path, value: str) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path
    return (root / path).resolve(strict=False)


def _extract_video_frame(
    clip: Path,
    fraction: float,
    output: Path,
) -> Path:
    media = assemble_video.probe_media(clip)
    duration = float(media["format"]["duration"])
    if duration <= 0:
        raise ValueError(f"video duration is invalid: {clip}")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(
        f".{output.stem}.{os.getpid()}.{fraction:.3f}.part{output.suffix}"
    )
    temporary.unlink(missing_ok=True)
    result = subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(clip),
            "-ss",
            f"{duration * fraction:.6f}",
            "-frames:v",
            "1",
            str(temporary),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        if result.returncode:
            raise RuntimeError(
                f"ffmpeg frame extraction failed for {clip}: "
                f"{result.stderr[-4000:]}"
            )
        if not temporary.is_file() or temporary.stat().st_size <= 1024:
            raise RuntimeError(f"extracted review frame is missing: {temporary}")
        with Image.open(temporary) as image:
            image.load()
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    return output


def _extract_samples(
    clip: Path,
    keyframe: Path,
    frame_dir: Path,
) -> list[Path]:
    clip_hash = _sha256(clip)[:12]
    paths: list[Path] = [keyframe]
    for fraction in approve_v4_video_reviews.REVIEW_FRACTIONS:
        output = frame_dir / (
            f"{clip.stem}_{clip_hash}_{int(fraction * 1000):04d}.jpg"
        )
        if not output.is_file():
            _extract_video_frame(clip, fraction, output)
        paths.append(output)
    return paths


def extract_review_samples(
    clip: Path,
    keyframe: Path,
    frame_dir: Path,
) -> list[Path]:
    return _extract_samples(clip, keyframe, frame_dir)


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
        tile = ImageOps.fit(
            image,
            (TILE_WIDTH, TILE_HEIGHT),
            method=Image.Resampling.LANCZOS,
        )
        try:
            sheet.paste(tile, (x, y))
        finally:
            tile.close()
    finally:
        image.close()
    draw.rectangle((x, y, x + 150, y + 17), fill=(0, 0, 0))
    draw.text((x + 4, y + 3), label[:28], fill="white")


def build_contact_sheets(
    *,
    root: Path,
    version: str,
    manifest: Path | None = None,
    clip_dir: Path | None = None,
    keyframe_dir: Path | None = None,
) -> list[Path]:
    normalized = version.upper()
    manifest = manifest or root / f"video_{normalized}_v4.csv"
    clip_dir = clip_dir or root / "video_api" / normalized
    keyframe_dir = keyframe_dir or root / "keyframes"
    frame_dir = clip_dir / f"review_frames_{normalized.lower()}_v4"
    frame_dir.mkdir(parents=True, exist_ok=True)
    rows = _manifest_rows(manifest)
    outputs: list[Path] = []
    per_sheet = approve_v4_video_reviews.CLIPS_PER_CONTACT_SHEET
    for part, start in enumerate(range(0, len(rows), per_sheet)):
        chunk = rows[start : start + per_sheet]
        sheet = Image.new("RGB", (1920, 1080), (12, 12, 12))
        draw = ImageDraw.Draw(sheet)
        try:
            for row_index, row in enumerate(chunk):
                name = str(row["name"]).strip()
                clip = clip_dir / f"{name}.mp4"
                if not clip.is_file():
                    raise FileNotFoundError(f"video clip is missing: {clip}")
                keyframe = _resolve_keyframe(root, str(row["ref_image"]).strip())
                if not keyframe.is_file():
                    raise FileNotFoundError(f"keyframe is missing: {keyframe}")
                samples = _extract_samples(clip, keyframe, frame_dir)
                labels = ["KEYFRAME", *[
                    f"{fraction:.1%}"
                    for fraction in approve_v4_video_reviews.REVIEW_FRACTIONS
                ]]
                for column, (source, label) in enumerate(
                    zip(samples, labels, strict=True)
                ):
                    _draw_tile(
                        sheet,
                        draw,
                        source,
                        x=column * TILE_WIDTH,
                        y=row_index * TILE_HEIGHT,
                        label=f"{name} {label}",
                    )
                draw.rectangle(
                    (
                        0,
                        row_index * TILE_HEIGHT,
                        1920,
                        row_index * TILE_HEIGHT + TILE_HEIGHT - 1,
                    ),
                    outline=(80, 80, 80),
                )
            output = clip_dir / f"video_review_contact_{part + 1:02d}.jpg"
            sheet.save(output, quality=90, optimize=True)
            outputs.append(output)
        finally:
            sheet.close()
    manifest_report = {
        "schema_version": 4,
        "version": normalized,
        "manifest": str(manifest),
        "clip_count": len(rows),
        "fractions": list(approve_v4_video_reviews.REVIEW_FRACTIONS),
        "clips_per_sheet": per_sheet,
        "sheets": [str(path) for path in outputs],
    }
    (clip_dir / f"video_review_contacts_{normalized}.json").write_text(
        json.dumps(manifest_report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return outputs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build nine-frame V4 review sheets for A, B, or C."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("productions/609_quality_v4"),
    )
    parser.add_argument("--version", choices=("A", "B", "C"), required=True)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--clip-dir", type=Path)
    parser.add_argument("--keyframe-dir", type=Path)
    args = parser.parse_args(argv)
    try:
        outputs = build_contact_sheets(
            root=args.root,
            version=args.version,
            manifest=args.manifest,
            clip_dir=args.clip_dir,
            keyframe_dir=args.keyframe_dir,
        )
    except (OSError, ValueError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    for output in outputs:
        print(output.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import csv
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from scripts import identity_qa


def main() -> int:
    root = Path("productions/609_quality_v4")
    clip_dir = root / "video_api" / "C"
    frame_dir = clip_dir / "review_frames_v4"
    frame_dir.mkdir(parents=True, exist_ok=True)
    with (root / "video_C_v4.csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    clips: list[tuple[str, list[Path]]] = []
    for row in rows:
        name = str(row["name"])
        clip = clip_dir / f"{name}.mp4"
        if not clip.is_file():
            raise FileNotFoundError(f"video clip is missing: {clip}")
        frames: list[Path] = []
        for fraction in (0.1, 0.5, 0.9):
            frame = frame_dir / f"{name}_{int(fraction * 100):03d}.jpg"
            if not frame.is_file():
                identity_qa.extract_video_frame(clip, fraction, frame)
            frames.append(frame)
        clips.append((name, frames))
    for part in range(5):
        chunk = clips[part * 5 : (part + 1) * 5]
        sheet = Image.new("RGB", (1920, 1080), (16, 16, 16))
        draw = ImageDraw.Draw(sheet)
        for row_index, (name, frames) in enumerate(chunk):
            for column, frame in enumerate(frames):
                with Image.open(frame) as opened:
                    opened.load()
                    image = opened.convert("RGB")
                try:
                    tile = ImageOps.contain(
                        image,
                        (640, 216),
                        method=Image.Resampling.LANCZOS,
                    )
                    try:
                        x = column * 640
                        y = row_index * 216
                        sheet.paste(tile, (x, y))
                        draw.rectangle((x, y, x + 130, y + 24), fill=(0, 0, 0))
                        draw.text(
                            (x + 5, y + 4),
                            f"{name} {(0.1, 0.5, 0.9)[column]:.0%}",
                            fill="white",
                        )
                    finally:
                        tile.close()
                finally:
                    image.close()
        output = clip_dir / f"video_review_contact_{part + 1:02d}.jpg"
        sheet.save(output, quality=88, optimize=True)
        sheet.close()
        print(output.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

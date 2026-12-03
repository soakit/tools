from __future__ import annotations

import argparse
import os
from pathlib import Path

from PIL import Image

BACKGROUND = (157, 156, 150)
TARGET_SIZE = (768, 1344)
SAFE_TOP = 32
SAFE_BOTTOM = 42


def _foreground_margins(image: Image.Image) -> tuple[int, int]:
    rgb = image.convert("RGB")
    try:
        pixels = rgb.load()
        width, height = rgb.size
        ys: list[int] = []
        for y in range(height):
            for x in range(width):
                red, green, blue = pixels[x, y]
                if (
                    abs(red - BACKGROUND[0])
                    + abs(green - BACKGROUND[1])
                    + abs(blue - BACKGROUND[2])
                    > 105
                ):
                    ys.append(y)
        if not ys:
            return 0, height - 1
        return min(ys), max(ys)
    finally:
        rgb.close()


def reframe_file(path: Path) -> bool:
    with Image.open(path) as source:
        source.load()
        image = source.convert("RGB")
    try:
        top, bottom = _foreground_margins(image)
        height = image.height
        if top > SAFE_TOP and height - 1 - bottom > SAFE_BOTTOM:
            return False

        scale = 0.92
        resized_size = (round(image.width * scale), round(image.height * scale))
        resized = image.resize(resized_size, Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", TARGET_SIZE, BACKGROUND)
        try:
            x = (TARGET_SIZE[0] - resized_size[0]) // 2
            y = (TARGET_SIZE[1] - resized_size[1]) // 2
            canvas.paste(resized, (x, y))
            temporary = path.with_name(f".{path.name}.{os.getpid()}.part")
            try:
                canvas.save(temporary, format="PNG")
                os.replace(temporary, path)
            finally:
                if temporary.exists():
                    temporary.unlink()
        finally:
            canvas.close()
            resized.close()
        return True
    finally:
        image.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Reframe tight full-body figures with uniform safe margins."
    )
    parser.add_argument("paths", nargs="+", type=Path)
    args = parser.parse_args(argv)
    changed = 0
    for raw_path in args.paths:
        paths = sorted(raw_path.glob("*.png")) if raw_path.is_dir() else [raw_path]
        for path in paths:
            if reframe_file(path):
                changed += 1
                print(f"reframed {path}")
    print(f"reframed {changed} image(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

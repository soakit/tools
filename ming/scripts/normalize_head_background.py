from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw


def _is_near_white(
    pixel: tuple[int, ...], threshold: int
) -> bool:
    return all(channel >= 255 - threshold for channel in pixel[:3])


def replace_border_background(
    image: Image.Image,
    *,
    threshold: int = 28,
    target: tuple[int, int, int] = (35, 12, 10),
) -> int:
    return replace_connected_border(
        image,
        threshold=threshold,
        target=target,
        predicate=lambda pixel: _is_near_white(pixel, threshold),
    )


def replace_connected_border(
    image: Image.Image,
    *,
    threshold: int = 28,
    target: tuple[int, int, int] = (35, 12, 10),
    predicate: Callable[[tuple[int, ...]], bool] | None = None,
) -> int:
    if threshold < 0 or threshold > 255:
        raise ValueError("threshold must be between 0 and 255")
    width, height = image.size
    border_points = {
        *((x, 0) for x in range(width)),
        *((x, height - 1) for x in range(width)),
        *((0, y) for y in range(1, height - 1)),
        *((width - 1, y) for y in range(1, height - 1)),
    }
    changed = 0
    for point in sorted(border_points, key=lambda value: (value[1], value[0])):
        pixel = image.getpixel(point)
        if pixel[:3] == target:
            continue
        if predicate is not None and not predicate(pixel):
            continue
        before = pixel[:3]
        ImageDraw.floodfill(image, point, target, thresh=threshold)
        if image.getpixel(point)[:3] == target and before != target:
            changed += 1
    return changed


def normalize_file(
    path: Path,
    *,
    threshold: int = 28,
    target: tuple[int, int, int] = (35, 12, 10),
    all_border_backgrounds: bool = False,
) -> int:
    with Image.open(path) as source:
        source.load()
        image = source.convert("RGB")
    try:
        if all_border_backgrounds:
            changed = replace_connected_border(
                image, threshold=threshold, target=target
            )
        else:
            changed = replace_border_background(
                image, threshold=threshold, target=target
            )
        if not changed:
            return 0
        temporary = path.with_name(f".{path.name}.{os.getpid()}.part")
        try:
            image.save(temporary, format="PNG")
            os.replace(temporary, path)
        finally:
            if temporary.exists():
                temporary.unlink()
        return changed
    finally:
        image.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Replace border-connected near-white areas in portrait PNGs."
    )
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--threshold", type=int, default=28)
    parser.add_argument(
        "--all-border-backgrounds",
        action="store_true",
        help="Replace any border-connected color, not only near-white areas.",
    )
    parser.add_argument(
        "--target",
        default="35,12,10",
        help="Comma-separated RGB replacement color.",
    )
    args = parser.parse_args(argv)
    target = tuple(int(value) for value in args.target.split(","))
    if len(target) != 3 or any(value < 0 or value > 255 for value in target):
        parser.error("--target must be three comma-separated integers from 0 to 255")
    changed = 0
    for raw_path in args.paths:
        for path in sorted(raw_path.glob("*.png")) if raw_path.is_dir() else [raw_path]:
            count = normalize_file(
                path,
                threshold=args.threshold,
                target=target,
                all_border_backgrounds=args.all_border_backgrounds,
            )
            if count:
                changed += 1
                print(f"normalized {path}")
    print(f"normalized {changed} image(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

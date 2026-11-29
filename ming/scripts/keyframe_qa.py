from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from PIL import Image, ImageDraw, ImageFont, ImageStat, UnidentifiedImageError


@dataclass(frozen=True)
class QaConfig:
    min_width: int = 1920
    min_height: int = 1080
    min_bytes: int = 256 * 1024
    max_bytes: int = 20 * 1024 * 1024
    aspect_ratio: float = 16 / 9
    aspect_tolerance: float = 0.02
    low_contrast_stddev: float = 8.0
    duplicate_hamming_distance: int = 4


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_stem(value: str, fallback: str) -> str:
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", value).strip(" .")
    return stem or fallback


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _difference_hash(image: Image.Image) -> str:
    sample = image.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    pixels = sample.tobytes()
    value = 0
    bit = 0
    for row in range(8):
        offset = row * 9
        for column in range(8):
            if pixels[offset + column] > pixels[offset + column + 1]:
                value |= 1 << bit
            bit += 1
    return f"{value:016x}"


def _hamming_distance(first: str, second: str) -> int:
    return (int(first, 16) ^ int(second, 16)).bit_count()


def _base_record(path: Path, name: str) -> dict[str, Any]:
    return {
        "name": name,
        "path": str(path),
        "status": "pending",
        "issues": [],
        "width": None,
        "height": None,
        "bytes": None,
        "aspect_ratio": None,
        "sha256": None,
        "dhash": None,
        "luma_mean": None,
        "luma_stddev": None,
        "luma_range": None,
    }


def analyze_image(path: Path, name: str, config: QaConfig = QaConfig()) -> dict[str, Any]:
    record = _base_record(path, name)
    if not path.is_file():
        record["status"] = "missing"
        record["issues"].append("missing")
        return record

    size = path.stat().st_size
    record["bytes"] = size
    if size < config.min_bytes:
        record["issues"].append(f"file_too_small:{size}")
    if size > config.max_bytes:
        record["issues"].append(f"file_too_large:{size}")

    try:
        record["sha256"] = _sha256(path)
        with Image.open(path) as image:
            image.load()
            width, height = image.size
            record["width"] = width
            record["height"] = height
            if width < config.min_width or height < config.min_height:
                record["issues"].append(f"too_small:{width}x{height}")

            ratio = width / height
            record["aspect_ratio"] = round(ratio, 6)
            ratio_error = abs(ratio - config.aspect_ratio) / config.aspect_ratio
            if ratio_error > config.aspect_tolerance:
                record["issues"].append(
                    f"unexpected_aspect_ratio:{ratio:.4f} (error={ratio_error:.2%})"
                )

            record["dhash"] = _difference_hash(image)
            sample = image.convert("L")
            sample.thumbnail((512, 512), Image.Resampling.BILINEAR)
            statistics = ImageStat.Stat(sample)
            low, high = sample.getextrema()
            mean = float(statistics.mean[0])
            stddev = float(statistics.stddev[0])
            record["luma_mean"] = round(mean, 3)
            record["luma_stddev"] = round(stddev, 3)
            record["luma_range"] = [int(low), int(high)]

            if high <= 2 and mean <= 2:
                record["issues"].append("all_black")
            if low >= 253 and mean >= 253:
                record["issues"].append("all_white")
            if stddev < config.low_contrast_stddev:
                record["issues"].append("low_contrast")
    except (UnidentifiedImageError, OSError, ValueError) as error:
        record["status"] = "invalid"
        record["issues"].append(f"decode_error:{error}")
        return record

    record["status"] = "ok" if not record["issues"] else "problem"
    return record


def annotate_near_duplicates(
    records: list[dict[str, Any]], threshold: int
) -> list[dict[str, Any]]:
    pairs: list[dict[str, Any]] = []
    for left_index, left in enumerate(records):
        if not left.get("dhash"):
            continue
        for right in records[left_index + 1 :]:
            if not right.get("dhash"):
                continue
            distance = _hamming_distance(left["dhash"], right["dhash"])
            if distance > threshold:
                continue
            pairs.append(
                {
                    "first": left["name"],
                    "second": right["name"],
                    "distance": distance,
                }
            )
            left["issues"].append(f"near_duplicate:{right['name']} (distance={distance})")
            right["issues"].append(f"near_duplicate:{left['name']} (distance={distance})")
            if left["status"] == "ok":
                left["status"] = "problem"
            if right["status"] == "ok":
                right["status"] = "problem"
    return pairs


def load_manifest_names(manifest: Path) -> list[str]:
    with manifest.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if "name" not in (reader.fieldnames or []):
            raise ValueError(f"manifest {manifest} has no name column")
        names = [(row.get("name") or "").strip() for row in reader]
    if not names:
        raise ValueError(f"manifest {manifest} has no rows")
    if any(not name for name in names):
        raise ValueError(f"manifest {manifest} contains an empty name")
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise ValueError(f"manifest {manifest} contains duplicate names: {duplicates}")
    return names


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


def _append_json_line(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(value, ensure_ascii=False) + "\n")


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "msyh.ttc",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            try:
                return ImageFont.truetype(str(candidate), size=size)
            except OSError:
                pass
    return ImageFont.load_default()


def write_contact_sheet(
    output: Path,
    records: Iterable[dict[str, Any]],
    *,
    columns: int = 6,
    tile_width: int = 320,
    tile_height: int = 180,
    caption_height: int = 32,
) -> Path:
    items = list(records)
    column_count = max(1, min(columns, len(items)))
    row_count = max(1, math.ceil(len(items) / column_count))
    tile_height_total = tile_height + caption_height
    sheet = Image.new(
        "RGB", (column_count * tile_width, row_count * tile_height_total), (24, 27, 31)
    )
    draw = ImageDraw.Draw(sheet)
    label_font = _font(16)
    status_font = _font(13)

    for index, record in enumerate(items):
        column = index % column_count
        row = index // column_count
        x = column * tile_width
        y = row * tile_height_total
        image_box = (x + 4, y + 4, x + tile_width - 4, y + tile_height - 4)
        draw.rectangle(image_box, fill=(12, 14, 17))

        status = record.get("status")
        border = {
            "ok": (57, 170, 113),
            "problem": (230, 155, 45),
            "missing": (210, 62, 54),
            "invalid": (210, 62, 54),
        }.get(status, (120, 120, 120))

        loaded = False
        path = Path(str(record.get("path") or ""))
        if status not in {"missing"} and path.is_file():
            try:
                with Image.open(path) as source:
                    source.load()
                    preview = source.convert("RGB")
                    preview.thumbnail(
                        (tile_width - 8, tile_height - 8),
                        Image.Resampling.LANCZOS,
                    )
                    offset_x = x + (tile_width - preview.width) // 2
                    offset_y = y + (tile_height - preview.height) // 2
                    sheet.paste(preview, (offset_x, offset_y))
                    loaded = True
            except (UnidentifiedImageError, OSError, ValueError):
                loaded = False

        if not loaded:
            message = "MISSING" if status == "missing" else "INVALID"
            bounding = draw.textbbox((0, 0), message, font=status_font)
            text_width = bounding[2] - bounding[0]
            text_height = bounding[3] - bounding[1]
            draw.text(
                (
                    x + (tile_width - text_width) // 2,
                    y + (tile_height - text_height) // 2,
                ),
                message,
                fill=(235, 235, 235),
                font=status_font,
            )

        draw.rectangle(image_box, outline=border, width=3)
        label = f"{index + 1:03d}  {record.get('name', '')}"
        draw.rectangle(
            (x, y + tile_height, x + tile_width, y + tile_height_total),
            fill=(24, 27, 31),
        )
        draw.text((x + 7, y + tile_height + 7), label, fill=(235, 238, 242), font=label_font)

    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.{os.getpid()}.part")
    try:
        sheet.save(temporary, format="JPEG", quality=88, optimize=True)
        os.replace(temporary, output)
    finally:
        sheet.close()
        if temporary.exists():
            temporary.unlink()
    return output


def _sidecar_path(output_dir: Path, name: str, index: int) -> Path:
    return output_dir / "per_image" / f"{_safe_stem(name, f'image_{index:03d}')}.json"


def run_qa(
    manifest: Path,
    image_dir: Path,
    output_dir: Path,
    *,
    config: QaConfig = QaConfig(),
    allow_incomplete: bool = False,
    write_contact_sheet_image: bool = True,
) -> dict[str, Any]:
    names = load_manifest_names(manifest)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "per_image").mkdir(parents=True, exist_ok=True)

    records = [
        analyze_image(image_dir / f"{name}.png", name, config) for name in names
    ]
    duplicate_pairs = annotate_near_duplicates(
        records, config.duplicate_hamming_distance
    )
    for index, record in enumerate(records, 1):
        _atomic_json(_sidecar_path(output_dir, record["name"], index), record)

    valid = sum(record["status"] == "ok" for record in records)
    missing = sum(record["status"] == "missing" for record in records)
    invalid = len(records) - valid
    present = len(records) - missing
    generation_complete = missing == 0
    strict_ready = valid == len(records) and not duplicate_pairs
    complete = generation_complete if not allow_incomplete else True

    if write_contact_sheet_image:
        write_contact_sheet(output_dir / "contact_sheet.jpg", records)

    summary = {
        "total": len(records),
        "processed": len(records),
        "present": present,
        "valid": valid,
        "invalid": invalid,
        "missing": missing,
        "remaining": 0 if allow_incomplete else missing,
        "problems": sum(record["status"] == "problem" for record in records),
        "duplicates": len(duplicate_pairs),
    }
    report = {
        "timestamp": _utc_now(),
        "manifest": str(manifest),
        "image_dir": str(image_dir),
        "output_dir": str(output_dir),
        "config": asdict(config),
        "complete": complete,
        "generation_complete": generation_complete,
        "strict_ready": strict_ready,
        "summary": summary,
        "duplicates": duplicate_pairs,
        "images": records,
    }
    _atomic_json(output_dir / "_qa_report.json", report)

    progress = {
        "timestamp": report["timestamp"],
        "counts": summary,
        "generation_complete": generation_complete,
        "strict_ready": strict_ready,
        "problem_names": [
            record["name"] for record in records if record["status"] not in {"ok", "missing"}
        ],
        "missing_names": [
            record["name"] for record in records if record["status"] == "missing"
        ],
        "duplicate_pairs": duplicate_pairs,
    }
    _atomic_json(output_dir / "_qa_progress.json", progress)
    _append_json_line(
        output_dir / "_qa_history.jsonl",
        {
            "timestamp": report["timestamp"],
            "counts": summary,
            "generation_complete": generation_complete,
            "strict_ready": strict_ready,
            "duplicates": len(duplicate_pairs),
        },
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Run local QA over generated keyframes.")
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("productions/609_quality_v1/keyframes.csv"),
    )
    parser.add_argument(
        "--image-dir",
        type=Path,
        default=Path("productions/609_quality_v1/keyframes"),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("productions/609_quality_v1/keyframes/qa"),
    )
    parser.add_argument("--allow-incomplete", action="store_true")
    parser.add_argument("--no-contact-sheet", action="store_true")
    parser.add_argument("--min-width", type=int, default=QaConfig.min_width)
    parser.add_argument("--min-height", type=int, default=QaConfig.min_height)
    parser.add_argument("--min-bytes", type=int, default=QaConfig.min_bytes)
    parser.add_argument("--max-bytes", type=int, default=QaConfig.max_bytes)
    parser.add_argument("--aspect-tolerance", type=float, default=QaConfig.aspect_tolerance)
    parser.add_argument(
        "--low-contrast-stddev", type=float, default=QaConfig.low_contrast_stddev
    )
    parser.add_argument(
        "--duplicate-distance",
        type=int,
        default=QaConfig.duplicate_hamming_distance,
    )
    args = parser.parse_args()

    config = QaConfig(
        min_width=args.min_width,
        min_height=args.min_height,
        min_bytes=args.min_bytes,
        max_bytes=args.max_bytes,
        aspect_tolerance=args.aspect_tolerance,
        low_contrast_stddev=args.low_contrast_stddev,
        duplicate_hamming_distance=args.duplicate_distance,
    )
    try:
        report = run_qa(
            args.manifest,
            args.image_dir,
            args.output_dir,
            config=config,
            allow_incomplete=args.allow_incomplete,
            write_contact_sheet_image=not args.no_contact_sheet,
        )
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=os.sys.stderr)
        return 1

    print(
        json.dumps(
            {
                "complete": report["complete"],
                "generation_complete": report["generation_complete"],
                "strict_ready": report["strict_ready"],
                "counts": report["summary"],
            },
            ensure_ascii=False,
        )
    )
    if report["strict_ready"]:
        return 0
    return 0 if args.allow_incomplete and report["complete"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

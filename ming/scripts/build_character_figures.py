from __future__ import annotations

import argparse
import csv
import hashlib
import itertools
import json
import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageOps, ImageStat, UnidentifiedImageError

try:
    from scripts.build_character_manifest import DEFAULT_BIBLE, load_bible
except ModuleNotFoundError:
    from build_character_manifest import DEFAULT_BIBLE, load_bible

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "ai_manifests" / "character_figures_v1.csv"
DEFAULT_SAMPLE_OUTPUT = ROOT / "ai_manifests" / "character_figures_v1_samples.csv"
DEFAULT_REPORT = ROOT / "character_refs" / "_character_figures_v1_report.json"
DEFAULT_OUTPUT_DIR = ROOT / "assets" / "character_figures_v1"
DEFAULT_CONTACT_SHEET = ROOT / "character_refs" / "_character_figures_v1_contact.jpg"
DEFAULT_609_CONTACT = (
    ROOT / "character_refs" / "_character_figures_v1_609_620_contact.jpg"
)
DEFAULT_621_CONTACT = (
    ROOT / "character_refs" / "_character_figures_v1_621_630_contact.jpg"
)
DEFAULT_631_CONTACT = (
    ROOT / "character_refs" / "_character_figures_v1_631_700_contact.jpg"
)
DEFAULT_701_CONTACT = (
    ROOT / "character_refs" / "_character_figures_v1_701_750_contact.jpg"
)
DEFAULT_751_CONTACT = (
    ROOT / "character_refs" / "_character_figures_v1_751_810_contact.jpg"
)
DEFAULT_811_CONTACT = (
    ROOT / "character_refs" / "_character_figures_v1_811_882_contact.jpg"
)
MAX_PROMPT_CHARS = 500
MAX_NEGATIVE_PROMPT_CHARS = 200
NEAR_DUPLICATE_DHASH_DISTANCE = 6
NEAR_DUPLICATE_AHASH_DISTANCE = 4
NEAR_DUPLICATE_RGB_DIMENSION = 64
NEAR_DUPLICATE_RGB_MEAN_DIFF = 10.0
BACKGROUND_SAMPLE_RATIO = 0.03
WHITE_BACKGROUND_LUMA = 245.0
WHITE_BACKGROUND_FRACTION = 0.95
NEUTRAL_BACKGROUND_MAX_CHROMA = 24
NEUTRAL_BACKGROUND_MIN_LUMA = 90.0
NEUTRAL_BACKGROUND_MAX_LUMA = 225.0
SAMPLE_NAMES = (
    "hu_zongxian_prime",
    "wang_cuiqiao_prime",
    "qi_jiguang_prime",
)
FIGURE_NEGATIVE = (
    "bust portrait, cropped body, chibi, modern anime, modern clothing, 3D render, "
    "photorealistic, scenery, white bg, text, watermark, logo, extra people, "
    "duplicate faces, malformed hands, hidden feet"
)


def _clip_words(text: str, max_chars: int) -> str:
    value = " ".join(text.split())
    if len(value) <= max_chars:
        return value
    clipped = value[:max_chars].rsplit(" ", 1)[0].rstrip(" ,;:")
    if "," in clipped:
        clause = clipped.rsplit(",", 1)[0].rstrip(" ,;:")
        if len(clause) >= int(max_chars * 0.65):
            clipped = clause
    dangling = {
        "a", "an", "and", "as", "at", "beneath", "by", "for", "from",
        "in", "of", "on", "or", "over", "the", "to", "under", "when", "with",
    }
    words = clipped.split()
    while words and words[-1].lower() in dangling:
        words.pop()
    while len(words) >= 2 and words[-2].lower() in dangling:
        words = words[:-2]
    clipped = " ".join(words)
    return clipped or value[:max_chars].rstrip(" ,;:")


def compose_figure_prompt(
    data: dict[str, Any], role_id: str, stage_id: str
) -> str:
    role = data["roles"][role_id]
    stage = role["stages"][stage_id]
    latin_name = " ".join(part.capitalize() for part in role_id.split("_"))
    prefix = (
        "Ming historical full-body 2D figure:"
        if role["reference_file"]
        else "Ming full-body 2D figure:"
    )

    def render(identity_budget: int, stage_budget: int, costume_budget: int) -> str:
        return " ".join(
            [
                f"{prefix} {latin_name}.",
                f"Face: {_clip_words(role['identity_dna'], identity_budget)}.",
                f"Age: {_clip_words(stage['prompt'], stage_budget)}.",
                f"Wear: {_clip_words(role['costume'], costume_budget)}.",
                "one person, front 3/4, head-to-boots, feet visible.",
                "Ink-cel flat-gouache caricature.",
                "Flat neutral grey background; no scene geometry, no text.",
            ]
        )

    identity_budget = 140
    stage_budget = 80
    costume_budget = 102
    prompt = render(identity_budget, stage_budget, costume_budget)
    while len(prompt) > MAX_PROMPT_CHARS:
        if identity_budget > 110:
            identity_budget -= 5
        elif stage_budget > 60:
            stage_budget -= 5
        elif costume_budget > 85:
            costume_budget -= 5
        elif identity_budget > 80:
            identity_budget -= 5
        elif stage_budget > 45:
            stage_budget -= 5
        else:
            break
        prompt = render(identity_budget, stage_budget, costume_budget)
    if len(prompt) > MAX_PROMPT_CHARS:
        raise ValueError(
            f"figure prompt exceeds {MAX_PROMPT_CHARS} characters: "
            f"{role_id}_{stage_id} ({len(prompt)})"
        )
    return prompt


def build_rows(data: dict[str, Any]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for role_id, role in data["roles"].items():
        for stage_id in role["stages"]:
            rows.append(
                {
                    "name": f"{role_id}_{stage_id}",
                    "prompt": compose_figure_prompt(data, role_id, stage_id),
                    "size": "9*16",
                    "negative_prompt": FIGURE_NEGATIVE,
                }
            )
    return rows


def write_manifest(rows: list[dict[str, str]], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = ["name", "prompt", "size", "negative_prompt"]
    with output.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def select_episode_rows(
    data: dict[str, Any], rows: list[dict[str, str]], start: int, end: int
) -> list[dict[str, str]]:
    if start > end:
        raise ValueError("episode range start must not exceed end")
    selected: list[dict[str, str]] = []
    for row in rows:
        matches = [
            role_id
            for role_id, role in data["roles"].items()
            if row["name"].startswith(f"{role_id}_")
            and row["name"][len(role_id) + 1 :] in role["stages"]
        ]
        if len(matches) != 1:
            raise ValueError(
                f"cannot resolve one role for figure row {row['name']!r}: {matches}"
            )
        first_episode = data["roles"][matches[0]]["first_episode"]
        if start <= first_episode <= end:
            selected.append(row)
    return selected


def select_sample_rows(
    rows: list[dict[str, str]],
    sample_names: tuple[str, ...] | list[str] = SAMPLE_NAMES,
) -> list[dict[str, str]]:
    by_name = {row["name"]: row for row in rows}
    missing = [name for name in sample_names if name not in by_name]
    if missing:
        raise ValueError(f"sample figures missing from manifest: {', '.join(missing)}")
    return [by_name[name] for name in sample_names]


def _hash_bits(image: Image.Image, *, average: bool) -> str:
    sample = image.convert("L").resize((8, 8), Image.Resampling.LANCZOS)
    pixels = sample.tobytes()
    value = 0
    if average:
        threshold = sum(pixels) / len(pixels)
        for index, pixel in enumerate(pixels):
            if pixel >= threshold:
                value |= 1 << index
    else:
        compare = image.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
        delta_pixels = compare.tobytes()
        bit = 0
        for row in range(8):
            offset = row * 9
            for column in range(8):
                if delta_pixels[offset + column] > delta_pixels[offset + column + 1]:
                    value |= 1 << bit
                bit += 1
    return f"{value:016x}"


def _rgb_mean_difference(first: bytes, second: bytes) -> float:
    if len(first) != len(second):
        raise ValueError("RGB signatures must have identical byte lengths")
    size = (NEAR_DUPLICATE_RGB_DIMENSION, NEAR_DUPLICATE_RGB_DIMENSION)
    first_image = Image.frombytes("RGB", size, first)
    second_image = Image.frombytes("RGB", size, second)
    channel_means = ImageStat.Stat(
        ImageChops.difference(first_image, second_image)
    ).mean
    return sum(channel_means) / len(channel_means)


def _median(values: list[int]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[middle])
    return (ordered[middle - 1] + ordered[middle]) / 2


def _border_pixels(image: Image.Image) -> list[tuple[int, int, int]]:
    width, height = image.size
    margin = max(2, round(min(width, height) * BACKGROUND_SAMPLE_RATIO))
    boxes = (
        (0, 0, width, margin),
        (0, height - margin, width, height),
        (0, margin, margin, height - margin),
        (width - margin, margin, width, height - margin),
    )
    pixels: list[tuple[int, int, int]] = []
    for box in boxes:
        raw = image.crop(box).tobytes()
        pixels.extend(
            (raw[index], raw[index + 1], raw[index + 2])
            for index in range(0, len(raw), 3)
        )
    return pixels


def _foreground_bbox(
    image: Image.Image, background: tuple[int, int, int]
) -> tuple[int, int, int, int]:
    width, height = image.size
    sample_width = max(1, width // 4)
    sample_height = max(1, height // 4)
    sample = image.resize((sample_width, sample_height), Image.Resampling.BILINEAR)
    raw = sample.tobytes()
    coordinates: list[tuple[int, int]] = []
    for index in range(0, len(raw), 3):
        red, green, blue = raw[index], raw[index + 1], raw[index + 2]
        distance_squared = (
            (red - background[0]) ** 2
            + (green - background[1]) ** 2
            + (blue - background[2]) ** 2
        )
        if distance_squared >= 28**2:
            pixel_index = index // 3
            coordinates.append((pixel_index % sample_width, pixel_index // sample_width))
    if not coordinates:
        return (0, 0, width, height)

    left = min(point[0] for point in coordinates)
    top = min(point[1] for point in coordinates)
    right = max(point[0] for point in coordinates) + 1
    bottom = max(point[1] for point in coordinates) + 1
    bbox = (
        round(left * width / sample_width),
        round(top * height / sample_height),
        round(right * width / sample_width),
        round(bottom * height / sample_height),
    )
    bbox_width = bbox[2] - bbox[0]
    bbox_height = bbox[3] - bbox[1]
    if bbox_width * bbox_height >= 0.95 * width * height:
        return (0, 0, width, height)
    return bbox


def _figure_signature(path: Path) -> dict[str, Any]:
    with Image.open(path) as source:
        source.load()
        image = source.convert("RGB")

    width, height = image.size
    border = _border_pixels(image)
    background = tuple(
        round(_median([pixel[channel] for pixel in border])) for channel in range(3)
    )
    luminance = [
        0.2126 * red + 0.7152 * green + 0.0722 * blue
        for red, green, blue in border
    ]
    white_fraction = sum(value >= WHITE_BACKGROUND_LUMA for value in luminance) / len(
        luminance
    )

    bbox = _foreground_bbox(image, background)
    pad_x = max(2, round((bbox[2] - bbox[0]) * 0.05))
    pad_y = max(2, round((bbox[3] - bbox[1]) * 0.05))
    crop = image.crop(
        (
            max(0, bbox[0] - pad_x),
            max(0, bbox[1] - pad_y),
            min(width, bbox[2] + pad_x),
            min(height, bbox[3] + pad_y),
        )
    )
    return {
        "background_rgb": list(background),
        "near_white_fraction": round(white_fraction, 4),
        "foreground_dhash": _hash_bits(crop, average=False),
        "foreground_ahash": _hash_bits(crop, average=True),
        "content_rgb": crop.resize(
            (
                NEAR_DUPLICATE_RGB_DIMENSION,
                NEAR_DUPLICATE_RGB_DIMENSION,
            ),
            Image.Resampling.BILINEAR,
        ).tobytes(),
    }


def _hamming_distance(first: str, second: str) -> int:
    return (int(first, 16) ^ int(second, 16)).bit_count()


def _near_duplicate_pairs(
    signatures: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    pairs: list[dict[str, Any]] = []
    for left_name, right_name in itertools.combinations(sorted(signatures), 2):
        left = signatures[left_name]
        right = signatures[right_name]
        distance = _hamming_distance(
            left["foreground_dhash"], right["foreground_dhash"]
        )
        average_distance = _hamming_distance(
            left["foreground_ahash"], right["foreground_ahash"]
        )
        rgb_mean_difference = _rgb_mean_difference(
            left["content_rgb"], right["content_rgb"]
        )
        if (
            distance <= NEAR_DUPLICATE_DHASH_DISTANCE
            and average_distance <= NEAR_DUPLICATE_AHASH_DISTANCE
            and rgb_mean_difference <= NEAR_DUPLICATE_RGB_MEAN_DIFF
        ):
            pairs.append(
                {
                    "first": left_name,
                    "second": right_name,
                    "dhash_distance": distance,
                    "ahash_distance": average_distance,
                    "rgb_mean_difference": round(rgb_mean_difference, 2),
                }
            )
    return pairs


def _background_audit(
    signatures: dict[str, dict[str, Any]]
) -> tuple[list[int], list[dict[str, Any]]]:
    names = sorted(signatures)
    if not names:
        return [], []
    batch_median = [
        round(_median([signatures[name]["background_rgb"][channel] for name in names]))
        for channel in range(3)
    ]
    outliers: list[dict[str, Any]] = []
    for name in names:
        signature = signatures[name]
        background = signature["background_rgb"]
        distance = math.sqrt(
            sum(
                (background[channel] - batch_median[channel]) ** 2
                for channel in range(3)
            )
        )
        reasons: list[str] = []
        luminance = (
            0.2126 * background[0]
            + 0.7152 * background[1]
            + 0.0722 * background[2]
        )
        chroma = max(background) - min(background)
        if signature["near_white_fraction"] >= WHITE_BACKGROUND_FRACTION:
            reasons.append("near_white_background")
        if (
            chroma > NEUTRAL_BACKGROUND_MAX_CHROMA
            or luminance < NEUTRAL_BACKGROUND_MIN_LUMA
            or luminance > NEUTRAL_BACKGROUND_MAX_LUMA
        ):
            reasons.append("inconsistent_background")
        if reasons:
            outliers.append(
                {
                    "name": name,
                    "reasons": reasons,
                    "background_rgb": background,
                    "distance_from_batch_median": round(distance, 2),
                    "near_white_fraction": signature["near_white_fraction"],
                }
            )
    return batch_median, outliers


def build_report(
    data: dict[str, Any], rows: list[dict[str, str]], output_dir: Path
) -> dict[str, Any]:
    missing_files: list[str] = []
    invalid_files: list[dict[str, Any]] = []
    hashes: dict[str, list[str]] = {}
    signatures: dict[str, dict[str, Any]] = {}
    rendered = 0

    for row in rows:
        name = row["name"]
        path = output_dir / f"{name}.png"
        if not path.is_file():
            missing_files.append(f"{name}.png")
            continue
        try:
            with Image.open(path) as image:
                image.verify()
            with Image.open(path) as image:
                width, height = image.size
        except (UnidentifiedImageError, OSError, ValueError) as error:
            invalid_files.append(
                {"name": name, "reason": f"invalid image: {error}"}
            )
            continue
        if height <= width or width < 512 or height < 512:
            invalid_files.append(
                {
                    "name": name,
                    "reason": f"not a usable portrait figure: {width}x{height}",
                }
            )
            continue
        rendered += 1
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        hashes.setdefault(digest, []).append(name)
        try:
            signatures[name] = _figure_signature(path)
        except (UnidentifiedImageError, OSError, ValueError) as error:
            invalid_files.append(
                {"name": name, "reason": f"invalid image analysis: {error}"}
            )

    duplicate_files = [
        {"name": name, "sha256": digest}
        for digest, names in hashes.items()
        if len(names) > 1
        for name in names
    ]
    near_duplicate_pairs = _near_duplicate_pairs(signatures)
    background_median_rgb, background_outliers = _background_audit(signatures)
    ready = (
        not missing_files
        and not invalid_files
        and not duplicate_files
        and not near_duplicate_pairs
        and not background_outliers
    )
    return {
        "schema_version": data["schema_version"],
        "style": data["style"]["label"],
        "role_count": len(data["roles"]),
        "stage_count": len(rows),
        "expected_figure_count": len(rows),
        "rendered_figure_count": rendered,
        "missing_files": missing_files,
        "invalid_files": invalid_files,
        "duplicate_files": duplicate_files,
        "near_duplicate_pairs": near_duplicate_pairs,
        "background_median_rgb": background_median_rgb,
        "background_outliers": background_outliers,
        "ready": ready,
    }


def build_contact_sheet(
    rows: list[dict[str, str]],
    output_dir: Path,
    output: Path,
    *,
    columns: int = 5,
    thumb_width: int = 260,
    gap: int = 8,
    label_height: int = 24,
) -> Path:
    if not rows:
        raise ValueError("contact sheet requires at least one figure")
    if columns < 1 or thumb_width < 1 or gap < 0 or label_height < 0:
        raise ValueError("contact sheet dimensions must be positive")

    thumb_height = round(thumb_width * 16 / 9)
    cell_height = thumb_height + label_height
    row_count = math.ceil(len(rows) / columns)
    width = columns * thumb_width + (columns - 1) * gap
    height = row_count * cell_height + (row_count - 1) * gap
    canvas = Image.new("RGB", (width, height), "#ddd8cf")
    draw = ImageDraw.Draw(canvas)

    for index, row in enumerate(rows):
        column = index % columns
        grid_row = index // columns
        x = column * (thumb_width + gap)
        y = grid_row * (cell_height + gap)
        path = output_dir / f"{row['name']}.png"
        with Image.open(path) as source:
            tile = ImageOps.fit(
                source.convert("RGB"),
                (thumb_width, thumb_height),
                method=Image.Resampling.LANCZOS,
            )
        canvas.paste(tile, (x, y))
        tile.close()
        draw.text(
            (x + 4, y + thumb_height + 4),
            row["name"],
            fill="#3a3029",
        )

    output.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output, format="JPEG", quality=90, optimize=True)
    canvas.close()
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build the vertical full-body character figure manifests."
    )
    parser.add_argument("--bible", type=Path, default=DEFAULT_BIBLE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--sample-output", type=Path, default=DEFAULT_SAMPLE_OUTPUT)
    parser.add_argument(
        "--sample-name",
        action="append",
        default=None,
        help="Override a sample figure row name; repeat for each sample.",
    )
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--contact-sheet", type=Path, default=DEFAULT_CONTACT_SHEET)
    parser.add_argument(
        "--609-contact", dest="contact_609", type=Path, default=DEFAULT_609_CONTACT
    )
    parser.add_argument(
        "--621-contact", dest="contact_621", type=Path, default=DEFAULT_621_CONTACT
    )
    parser.add_argument(
        "--631-700-contact", dest="contact_631", type=Path, default=DEFAULT_631_CONTACT
    )
    parser.add_argument(
        "--701-750-contact", dest="contact_701", type=Path, default=DEFAULT_701_CONTACT
    )
    parser.add_argument(
        "--751-810-contact", dest="contact_751", type=Path, default=DEFAULT_751_CONTACT
    )
    parser.add_argument(
        "--811-882-contact", dest="contact_811", type=Path, default=DEFAULT_811_CONTACT
    )
    parser.add_argument(
        "--contact-range",
        action="append",
        default=None,
        metavar="START-END:PATH",
        help="Override default contact-sheet ranges; repeat for each sheet.",
    )
    parser.add_argument("--check", action="store_true", help="Validate without writing files")
    args = parser.parse_args(argv)

    contact_ranges: list[tuple[int, int, Path]] | None = None
    if args.contact_range:
        contact_ranges = []
        for value in args.contact_range:
            range_text, separator, path_text = value.partition(":")
            start_text, dash, end_text = range_text.partition("-")
            try:
                start = int(start_text)
                end = int(end_text) if dash else -1
            except ValueError:
                start = -1
                end = -1
            if not separator or not dash or start < 1 or start > end or not path_text:
                parser.error(
                    f"invalid --contact-range {value!r}; expected START-END:PATH"
                )
            contact_ranges.append((start, end, Path(path_text)))

    data = load_bible(args.bible)
    rows = build_rows(data)
    report = build_report(data, rows, args.output_dir)
    contact_sheets: list[Path] = []
    if not args.check:
        write_manifest(rows, args.output)
        write_manifest(
            select_sample_rows(rows, args.sample_name or SAMPLE_NAMES),
            args.sample_output,
        )
        if report["ready"]:
            if contact_ranges is None:
                plans = [
                    (None, args.contact_sheet),
                    ((609, 620), args.contact_609),
                    ((621, 630), args.contact_621),
                    ((631, 700), args.contact_631),
                    ((701, 750), args.contact_701),
                    ((751, 810), args.contact_751),
                    ((811, 882), args.contact_811),
                ]
            else:
                plans = [
                    (None, args.contact_sheet),
                    *(
                        ((start, end), path)
                        for start, end, path in contact_ranges
                    ),
                ]
            for episode_range, path in plans:
                selected = (
                    rows
                    if episode_range is None
                    else select_episode_rows(
                        data, rows, episode_range[0], episode_range[1]
                    )
                )
                contact_sheets.append(
                    build_contact_sheet(selected, args.output_dir, path)
                )
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    print(
        json.dumps(
            {
                "roles": report["role_count"],
                "stages": report["stage_count"],
                "rendered_figures": report["rendered_figure_count"],
                "missing_figures": len(report["missing_files"]),
                "near_duplicate_pairs": len(report["near_duplicate_pairs"]),
                "background_outliers": len(report["background_outliers"]),
                "ready": report["ready"],
                "manifest": None if args.check else str(args.output),
                "sample_manifest": None if args.check else str(args.sample_output),
                "report": None if args.check else str(args.report),
                "contact_sheets": [str(path) for path in contact_sheets],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

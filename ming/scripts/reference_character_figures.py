from __future__ import annotations

import argparse
import csv
import json
import math
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageOps, UnidentifiedImageError

try:
    from scripts import identity_qa
except ImportError:  # Direct CLI execution.
    import identity_qa  # type: ignore[no-redef]

try:
    from scripts.portrait_assets import resolve_asset
except ImportError:  # Direct CLI execution.
    from portrait_assets import resolve_asset  # type: ignore[no-redef]


ROOT = Path(__file__).resolve().parents[1]
STYLE_CONTRACT = "reference-conditioned-no-face-compositing"
IMAGE_PROVIDER = "lyzm-image"
HEAD_SIZE = (1312, 736)
FIGURE_SIZE = (736, 1312)
DEFAULT_SAMPLE_NAMES = (
    "xu_jie_prime",
    "yan_song_elder",
    "hu_zongxian_prime",
    "yang_jisheng_prime",
    "zhu_yuanzhang_monk",
    "ma_huanghou_prime",
    "xu_da_prime",
    "wan_guifei_prime",
)
DEFAULT_FIGURE_BIBLE = ROOT / "character_refs" / "_character_bible_1_608.json"
DEFAULT_PORTRAIT_BIBLE = ROOT / "character_refs" / "_character_bible.json"
DEFAULT_HEAD_MANIFEST = ROOT / "ai_manifests" / "character_heads_1_608.csv"
DEFAULT_FIGURE_MANIFEST = ROOT / "ai_manifests" / "character_figures_1_608.csv"
DEFAULT_MODEL_DIR = ROOT / "tmp" / "identity_models"
DEFAULT_WORK_DIR = ROOT / "tmp" / "reference_rebuild_sample_1_608"


class ReferenceCharacterError(RuntimeError):
    pass


@dataclass(frozen=True)
class ReferenceSpec:
    name: str
    role_id: str
    stage_id: str
    reference_portrait: Path | None


def _load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ReferenceCharacterError(f"cannot read bible {path}: {error}") from error
    if not isinstance(value, dict) or not isinstance(value.get("roles"), dict):
        raise ReferenceCharacterError(f"bible has no roles object: {path}")
    return value


def _resolve_name(name: str, bible: Mapping[str, Any]) -> tuple[str, str]:
    matches = []
    for role_id, role in bible["roles"].items():
        if name.startswith(f"{role_id}_"):
            stage_id = name[len(role_id) + 1 :]
            if stage_id in role["stages"]:
                matches.append((role_id, stage_id))
    if len(matches) != 1:
        raise ReferenceCharacterError(
            f"cannot resolve exactly one role/stage for {name}: {matches}"
        )
    return matches[0]


def resolve_sample_specs(
    names: Sequence[str],
    *,
    figure_bible: Path,
    portrait_bible: Path,
) -> list[ReferenceSpec]:
    figure_data = _load_json(figure_bible)
    portrait_data = _load_json(portrait_bible)
    specs: list[ReferenceSpec] = []
    for name in names:
        role_id, stage_id = _resolve_name(name, figure_data)
        portrait_role = portrait_data["roles"].get(role_id)
        portrait_path = None
        if portrait_role and portrait_role.get("reference_file"):
            portrait_path = resolve_asset(
                str(portrait_role["reference_file"]),
                root=ROOT,
            )
            if not portrait_path.is_file():
                raise ReferenceCharacterError(
                    f"reference portrait is missing for {name}: {portrait_path}"
                )
        specs.append(
            ReferenceSpec(
                name=name,
                role_id=role_id,
                stage_id=stage_id,
                reference_portrait=portrait_path,
            )
        )
    return specs


def build_head_candidates(
    specs: Sequence[ReferenceSpec],
    rows: Mapping[str, Mapping[str, str]],
    *,
    count: int,
) -> list[dict[str, str]]:
    if count < 1:
        raise ValueError("count must be positive")
    output: list[dict[str, str]] = []
    for spec in specs:
        row = rows.get(spec.name)
        if row is None:
            raise ReferenceCharacterError(f"head manifest has no row for {spec.name}")
        for index in range(1, count + 1):
            output.append(
                {
                    "name": f"head_{spec.name}_c{index:02d}",
                    "base_name": spec.name,
                    "variant": f"c{index:02d}",
                    "prompt": str(row["prompt"]),
                    "size": "16*9",
                    "negative_prompt": str(row.get("negative_prompt") or ""),
                    "ref_image": "",
                    "provider": IMAGE_PROVIDER,
                }
            )
    return output


def build_figure_candidates(
    specs: Sequence[ReferenceSpec],
    rows: Mapping[str, Mapping[str, str]],
    *,
    selected_heads: Mapping[str, Path],
    count: int,
) -> list[dict[str, str]]:
    if count < 1:
        raise ValueError("count must be positive")
    output: list[dict[str, str]] = []
    for spec in specs:
        row = rows.get(spec.name)
        if row is None:
            raise ReferenceCharacterError(f"figure manifest has no row for {spec.name}")
        reference = selected_heads.get(spec.name)
        if reference is None or not reference.is_file():
            raise ReferenceCharacterError(
                f"selected canonical head is missing for {spec.name}"
            )
        for index in range(1, count + 1):
            output.append(
                {
                    "name": f"figure_{spec.name}_c{index:02d}",
                    "base_name": spec.name,
                    "variant": f"c{index:02d}",
                    "prompt": str(row["prompt"]),
                    "size": "9*16",
                    "negative_prompt": str(row.get("negative_prompt") or ""),
                    "ref_image": str(reference.resolve()),
                    "provider": IMAGE_PROVIDER,
                }
            )
    return output


def rank_candidates(candidates: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    accepted = [candidate for candidate in candidates if candidate.get("accepted")]
    if not accepted:
        raise ReferenceCharacterError("no accepted candidate")
    return dict(
        max(
            accepted,
            key=lambda candidate: (
                float(candidate.get("identity_similarity") or -math.inf),
                float(candidate.get("face_quality") or -math.inf),
            ),
        )
    )


def read_manifest_rows(path: Path) -> dict[str, dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = set(reader.fieldnames or ())
        missing = {"name", "prompt", "size", "negative_prompt"} - fields
        if missing:
            raise ReferenceCharacterError(
                f"manifest {path} is missing columns: {', '.join(sorted(missing))}"
            )
        rows = {
            str(row["name"]).strip(): {
                str(key): (value or "").strip()
                for key, value in row.items()
                if key is not None
            }
            for row in reader
        }
    if not rows:
        raise ReferenceCharacterError(f"manifest {path} has no rows")
    return rows


def write_candidate_manifest(path: Path, rows: Sequence[Mapping[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "name",
        "base_name",
        "variant",
        "prompt",
        "size",
        "negative_prompt",
        "ref_image",
        "provider",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def partition_rows(
    rows: Sequence[Mapping[str, str]],
    count: int,
) -> list[list[dict[str, str]]]:
    if count < 1:
        raise ValueError("partition count must be positive")
    grouped: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        grouped.setdefault(str(row["base_name"]), []).append(dict(row))
    partitions = [[] for _ in range(count)]
    for index, base_name in enumerate(sorted(grouped)):
        partitions[index % count].extend(grouped[base_name])
    return partitions


def _file_sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _ensure_models(model_dir: Path) -> None:
    try:
        import onnxruntime

        onnxruntime.set_default_logger_severity(3)
    except ImportError:
        pass
    for spec in (identity_qa.YUNET, identity_qa.SFACE):
        identity_qa.ensure_model(
            model_dir / str(spec["name"]),
            url=str(spec["url"]),
            expected_bytes=int(spec["bytes"]),
            expected_sha256=str(spec["sha256"]),
        )


def _detect_embedding(
    image: Image.Image,
    detector: Any,
    recognizer: Any,
    *,
    label: str,
) -> dict[str, Any]:
    detections = identity_qa.detect_faces(
        image,
        detector,
        score_threshold=0.35,
        min_face_pixels=32,
    )
    if not detections:
        raise ReferenceCharacterError(f"no qualifying face detected: {label}")
    ranked = sorted(
        detections,
        key=lambda item: (
            (item.bbox[2] - item.bbox[0]) * (item.bbox[3] - item.bbox[1]),
            item.score,
        ),
        reverse=True,
    )
    primary = ranked[0]
    primary_area = (
        (primary.bbox[2] - primary.bbox[0])
        * (primary.bbox[3] - primary.bbox[1])
    )
    competing = False
    if len(ranked) > 1:
        second = ranked[1]
        second_area = (
            (second.bbox[2] - second.bbox[0])
            * (second.bbox[3] - second.bbox[1])
        )
        competing = primary_area <= 0 or second_area / primary_area >= 0.35
    aligned = identity_qa.align_face(image, primary.landmarks)
    try:
        embedding = identity_qa._sface_embedding(aligned, recognizer)
    finally:
        aligned.close()
    width_ratio = (primary.bbox[2] - primary.bbox[0]) / image.width
    height_ratio = (primary.bbox[3] - primary.bbox[1]) / image.height
    face_quality = min(1.0, max(0.0, width_ratio / 0.30)) * primary.score
    return {
        "embedding": embedding,
        "face_count": len(detections),
        "competing_faces": competing,
        "face_quality": face_quality,
        "detection": {
            "bbox": list(primary.bbox),
            "landmarks": [list(point) for point in primary.landmarks],
            "score": primary.score,
        },
        "width_ratio": width_ratio,
        "height_ratio": height_ratio,
    }


def _normalize_head_image(source: Path, output: Path) -> dict[str, Any]:
    try:
        with Image.open(source) as opened:
            opened.load()
            image = opened.convert("RGBA")
    except (UnidentifiedImageError, OSError, ValueError) as error:
        raise ReferenceCharacterError(f"invalid head candidate {source}: {error}") from error
    try:
        normalized = ImageOps.fit(
            image,
            HEAD_SIZE,
            method=Image.Resampling.LANCZOS,
            centering=(0.5, 0.5),
        )
        try:
            output.parent.mkdir(parents=True, exist_ok=True)
            normalized.save(output, format="PNG")
        finally:
            normalized.close()
    finally:
        image.close()
    return {
        "source": str(source),
        "output": str(output),
        "size": list(HEAD_SIZE),
        "sha256": _file_sha256(output),
    }


def _reference_embedding(
    path: Path,
    detector: Any,
    recognizer: Any,
) -> dict[str, Any]:
    try:
        with Image.open(path) as opened:
            opened.load()
            image = opened.convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError) as error:
        raise ReferenceCharacterError(f"invalid reference image {path}: {error}") from error
    try:
        return _detect_embedding(
            image,
            detector,
            recognizer,
            label=str(path),
        )
    finally:
        image.close()


def _candidate_files(work_dir: Path, kind: str) -> list[Path]:
    return sorted((work_dir / kind).glob("agent_*/*.png"))


def select_heads(
    *,
    work_dir: Path,
    specs: Sequence[ReferenceSpec],
    model_dir: Path,
) -> dict[str, Any]:
    _ensure_models(model_dir)
    detector = identity_qa._onnx_session(model_dir / identity_qa.YUNET["name"])
    recognizer = identity_qa._onnx_session(model_dir / identity_qa.SFACE["name"])
    spec_by_name = {spec.name: spec for spec in specs}
    reference_embeddings = {
        spec.name: _reference_embedding(
            spec.reference_portrait,
            detector,
            recognizer,
        )
        for spec in specs
        if spec.reference_portrait is not None
    }
    results: list[dict[str, Any]] = []
    normalized_dir = work_dir / "heads" / "normalized"
    for source in _candidate_files(work_dir, "heads"):
        base_name = source.stem.rsplit("_c", 1)[0].removeprefix("head_")
        spec = spec_by_name.get(base_name)
        if spec is None:
            continue
        normalized = normalized_dir / source.name
        metadata = _normalize_head_image(source, normalized)
        try:
            with Image.open(normalized) as opened:
                opened.load()
                image = opened.convert("RGB")
            try:
                detected = _detect_embedding(
                    image,
                    detector,
                    recognizer,
                    label=str(normalized),
                )
            finally:
                image.close()
            identity_similarity = None
            if spec.name in reference_embeddings:
                identity_similarity = identity_qa.cosine_similarity(
                    detected["embedding"],
                    reference_embeddings[spec.name]["embedding"],
                )
            accepted = (
                not detected["competing_faces"]
                and detected["width_ratio"] >= 0.10
                and detected["height_ratio"] >= 0.15
            )
            results.append(
                {
                    "name": source.name,
                    "base_name": spec.name,
                    "normalized": str(normalized),
                    "reference_portrait": (
                        str(spec.reference_portrait)
                        if spec.reference_portrait
                        else None
                    ),
                    "identity_similarity": identity_similarity,
                    "face_quality": detected["face_quality"],
                    "face_count": detected["face_count"],
                    "competing_faces": detected["competing_faces"],
                    "detection": detected["detection"],
                    "accepted": accepted,
                    "normalization": metadata,
                }
            )
        except ReferenceCharacterError as error:
            results.append(
                {
                    "name": source.name,
                    "base_name": spec.name,
                    "normalized": str(normalized),
                    "accepted": False,
                    "issues": [str(error)],
                }
            )
    selected: dict[str, dict[str, Any]] = {}
    selected_dir = work_dir / "heads" / "selected"
    selected_dir.mkdir(parents=True, exist_ok=True)
    for spec in specs:
        group = [item for item in results if item["base_name"] == spec.name]
        try:
            winner = rank_candidates(group)
        except ReferenceCharacterError:
            continue
        selected_path = selected_dir / f"{spec.name}.png"
        shutil.copyfile(winner["normalized"], selected_path)
        selected[spec.name] = {
            **winner,
            "selected": str(selected_path),
            "selected_sha256": _file_sha256(selected_path),
        }
    report = {
        "schema_version": 1,
        "style_contract": STYLE_CONTRACT,
        "provider": IMAGE_PROVIDER,
        "requested": len(specs),
        "selected": selected,
        "missing": sorted(spec.name for spec in specs if spec.name not in selected),
        "candidates": results,
    }
    (work_dir / "head_selection.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return report


def select_figures(
    *,
    work_dir: Path,
    specs: Sequence[ReferenceSpec],
    selected_heads: Mapping[str, Path],
    model_dir: Path,
) -> dict[str, Any]:
    try:
        from scripts import produce_609_style_figures as figure_tools
    except ImportError:
        import produce_609_style_figures as figure_tools  # type: ignore[no-redef]

    _ensure_models(model_dir)
    detector = identity_qa._onnx_session(model_dir / identity_qa.YUNET["name"])
    recognizer = identity_qa._onnx_session(model_dir / identity_qa.SFACE["name"])
    spec_by_name = {spec.name: spec for spec in specs}
    references: dict[str, Path] = {}
    for spec in specs:
        reference = selected_heads.get(spec.name)
        if reference is None or not reference.is_file():
            raise ReferenceCharacterError(f"figure reference missing for {spec.name}")
        references[spec.name] = reference
    reference_embeddings = {
        name: _reference_embedding(path, detector, recognizer)
        for name, path in references.items()
    }
    results: list[dict[str, Any]] = []
    normalized_dir = work_dir / "figures" / "normalized"
    for source in _candidate_files(work_dir, "figures"):
        base_name = source.stem.rsplit("_c", 1)[0].removeprefix("figure_")
        spec = spec_by_name.get(base_name)
        if spec is None:
            continue
        normalized = normalized_dir / source.name
        normalization = figure_tools.normalize_figure_image(source, normalized)
        metrics = figure_tools.figure_metrics(normalized)
        try:
            with Image.open(normalized) as opened:
                opened.load()
                image = opened.convert("RGB")
            try:
                detected = _detect_embedding(
                    image,
                    detector,
                    recognizer,
                    label=str(normalized),
                )
            finally:
                image.close()
            identity_similarity = identity_qa.cosine_similarity(
                detected["embedding"],
                reference_embeddings[spec.name]["embedding"],
            )
            competing = detected["competing_faces"]
            accepted = metrics["accepted"] and not competing
            results.append(
                {
                    "name": source.name,
                    "base_name": spec.name,
                    "normalized": str(normalized),
                    "reference": str(references[spec.name]),
                    "identity_similarity": identity_similarity,
                    "face_quality": detected["face_quality"],
                    "face_count": detected["face_count"],
                    "competing_faces": competing,
                    "detection": detected["detection"],
                    "metrics": metrics,
                    "normalization": normalization,
                    "accepted": accepted,
                }
            )
        except ReferenceCharacterError as error:
            results.append(
                {
                    "name": source.name,
                    "base_name": spec.name,
                    "normalized": str(normalized),
                    "metrics": metrics,
                    "accepted": False,
                    "issues": [str(error)],
                }
            )
    selected: dict[str, dict[str, Any]] = {}
    selected_dir = work_dir / "figures" / "selected"
    selected_dir.mkdir(parents=True, exist_ok=True)
    for spec in specs:
        group = [item for item in results if item["base_name"] == spec.name]
        try:
            winner = rank_candidates(group)
        except ReferenceCharacterError:
            continue
        source = Path(winner["normalized"])
        selected_path = selected_dir / f"{spec.name}.png"
        shutil.copyfile(source, selected_path)
        background = figure_tools.normalize_figure_background(selected_path)
        metrics = figure_tools.figure_metrics(selected_path)
        selected[spec.name] = {
            **winner,
            "selected": str(selected_path),
            "selected_sha256": _file_sha256(selected_path),
            "background_normalization": background,
            "final_metrics": metrics,
        }
    report = {
        "schema_version": 1,
        "style_contract": STYLE_CONTRACT,
        "provider": IMAGE_PROVIDER,
        "requested": len(specs),
        "selected": selected,
        "missing": sorted(spec.name for spec in specs if spec.name not in selected),
        "candidates": results,
    }
    (work_dir / "figure_selection.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return report


def _write_contact_sheet(
    output: Path,
    items: Sequence[tuple[str, Path, str]],
    *,
    columns: int,
    tile_size: tuple[int, int],
) -> None:
    if not items:
        raise ReferenceCharacterError("contact sheet has no items")
    tile_width, tile_height = tile_size
    caption_height = 44
    rows = math.ceil(len(items) / columns)
    canvas = Image.new(
        "RGB",
        (
            columns * tile_width,
            rows * (tile_height + caption_height),
        ),
        (30, 32, 35),
    )
    draw = ImageDraw.Draw(canvas)
    try:
        for index, (label, path, status) in enumerate(items):
            column = index % columns
            row = index // columns
            x = column * tile_width
            y = row * (tile_height + caption_height)
            with Image.open(path) as opened:
                opened.load()
                preview = opened.convert("RGB")
            try:
                preview.thumbnail((tile_width, tile_height), Image.Resampling.LANCZOS)
                paste_x = x + (tile_width - preview.width) // 2
                paste_y = y + (tile_height - preview.height) // 2
                canvas.paste(preview, (paste_x, paste_y))
            finally:
                preview.close()
            border = (
                (52, 170, 114)
                if status == "selected"
                else (220, 170, 60)
                if status == "rejected"
                else (110, 120, 135)
            )
            draw.rectangle(
                (x, y, x + tile_width - 1, y + tile_height - 1),
                outline=border,
                width=3,
            )
            draw.text((x + 8, y + tile_height + 8), label, fill=(235, 235, 235))
        output.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(output, format="JPEG", quality=90, optimize=True)
    finally:
        canvas.close()


def write_contact_sheets(
    *,
    work_dir: Path,
    head_report: Mapping[str, Any],
    figure_report: Mapping[str, Any],
) -> dict[str, str]:
    selected_heads = head_report["selected"]
    selected_figures = figure_report["selected"]
    head_items = [
        (
            f"{name}\n{('identity=' + format(item.get('identity_similarity'), '.3f')) if isinstance(item.get('identity_similarity'), (int, float)) else 'description head'}",
            Path(item["selected"]),
            "selected",
        )
        for name, item in selected_heads.items()
    ]
    figure_items = [
        (
            f"{name}\nidentity={item.get('identity_similarity'):.3f}",
            Path(item["selected"]),
            "selected",
        )
        for name, item in selected_figures.items()
    ]
    prefix = work_dir.name
    heads_output = ROOT / "character_refs" / f"_{prefix}_heads_contact.jpg"
    figures_output = ROOT / "character_refs" / f"_{prefix}_figures_contact.jpg"
    head_candidates_output = (
        ROOT / "character_refs" / f"_{prefix}_head_candidates_contact.jpg"
    )
    figure_candidates_output = (
        ROOT / "character_refs" / f"_{prefix}_figure_candidates_contact.jpg"
    )
    head_candidate_items = [
        (
            f"{item['base_name']} {Path(item['name']).stem.rsplit('_', 1)[-1]}\n"
            f"identity={item.get('identity_similarity'):.3f}"
            if isinstance(item.get("identity_similarity"), (int, float))
            else f"{item['base_name']} {Path(item['name']).stem.rsplit('_', 1)[-1]}\ndescription",
            Path(item["normalized"]),
            "selected" if item.get("accepted") else "rejected",
        )
        for item in head_report["candidates"]
    ]
    figure_candidate_items = [
        (
            f"{item['base_name']} {Path(item['name']).stem.rsplit('_', 1)[-1]}\n"
            f"identity={item.get('identity_similarity'):.3f}"
            if isinstance(item.get("identity_similarity"), (int, float))
            else f"{item['base_name']} {Path(item['name']).stem.rsplit('_', 1)[-1]}\nno face",
            Path(item["normalized"]),
            "selected" if item.get("accepted") else "rejected",
        )
        for item in figure_report["candidates"]
    ]
    _write_contact_sheet(
        heads_output,
        head_items,
        columns=4,
        tile_size=(360, 202),
    )
    _write_contact_sheet(
        figures_output,
        figure_items,
        columns=4,
        tile_size=(260, 464),
    )
    _write_contact_sheet(
        head_candidates_output,
        head_candidate_items,
        columns=6,
        tile_size=(260, 146),
    )
    _write_contact_sheet(
        figure_candidates_output,
        figure_candidate_items,
        columns=6,
        tile_size=(180, 321),
    )
    report = {
        "schema_version": 1,
        "style_contract": STYLE_CONTRACT,
        "provider": IMAGE_PROVIDER,
        "face_compositing": False,
        "head_selection": {
            name: {
                "candidate": item["name"],
                "identity_similarity": item.get("identity_similarity"),
                "face_quality": item.get("face_quality"),
                "reference_portrait": item.get("reference_portrait"),
                "selected": item["selected"],
            }
            for name, item in selected_heads.items()
        },
        "figure_selection": {
            name: {
                "candidate": item["name"],
                "identity_similarity": item.get("identity_similarity"),
                "face_quality": item.get("face_quality"),
                "reference": item["reference"],
                "selected": item["selected"],
                "metrics": item.get("final_metrics"),
            }
            for name, item in selected_figures.items()
        },
        "contacts": {
            "heads": str(heads_output),
            "figures": str(figures_output),
            "head_candidates": str(head_candidates_output),
            "figure_candidates": str(figure_candidates_output),
        },
    }
    report_path = ROOT / "character_refs" / f"_{prefix}.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {
        "heads": str(heads_output),
        "figures": str(figures_output),
        "head_candidates": str(head_candidates_output),
        "figure_candidates": str(figure_candidates_output),
        "report": str(report_path),
    }


def _specs_value(specs: Sequence[ReferenceSpec]) -> list[dict[str, Any]]:
    return [
        {
            "name": spec.name,
            "role_id": spec.role_id,
            "stage_id": spec.stage_id,
            "reference_portrait": (
                str(spec.reference_portrait) if spec.reference_portrait else None
            ),
        }
        for spec in specs
    ]


def _load_specs(work_dir: Path) -> list[ReferenceSpec]:
    value = json.loads((work_dir / "plan.json").read_text(encoding="utf-8"))
    return [
        ReferenceSpec(
            name=item["name"],
            role_id=item["role_id"],
            stage_id=item["stage_id"],
            reference_portrait=(
                Path(item["reference_portrait"])
                if item.get("reference_portrait")
                else None
            ),
        )
        for item in value["specs"]
    ]


def plan_heads(
    *,
    work_dir: Path,
    names: Sequence[str],
    figure_bible: Path,
    portrait_bible: Path,
    head_manifest: Path,
    count: int,
    partitions: int,
) -> dict[str, Any]:
    specs = resolve_sample_specs(
        names,
        figure_bible=figure_bible,
        portrait_bible=portrait_bible,
    )
    rows = read_manifest_rows(head_manifest)
    candidates = build_head_candidates(specs, rows, count=count)
    plan = {
        "schema_version": 1,
        "style_contract": STYLE_CONTRACT,
        "provider": IMAGE_PROVIDER,
        "candidate_count": count,
        "head_size": list(HEAD_SIZE),
        "figure_size": list(FIGURE_SIZE),
        "specs": _specs_value(specs),
        "portrait_count": sum(
            1 for spec in specs if spec.reference_portrait is not None
        ),
        "description_count": sum(
            1 for spec in specs if spec.reference_portrait is None
        ),
        "partitions": [],
    }
    for index, partition in enumerate(partition_rows(candidates, partitions), 1):
        path = work_dir / "heads" / f"agent_{index}.csv"
        write_candidate_manifest(path, partition)
        plan["partitions"].append(
            {
                "agent": index,
                "tasks": len(partition),
                "manifest": str(path.resolve()),
                "output_dir": str((work_dir / "heads" / f"agent_{index}").resolve()),
            }
        )
    write_candidate_manifest(work_dir / "heads" / "all_candidates.csv", candidates)
    (work_dir / "plan.json").write_text(
        json.dumps(plan, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return plan


def plan_figures(
    *,
    work_dir: Path,
    figure_manifest: Path,
    count: int,
    partitions: int,
) -> dict[str, Any]:
    specs = _load_specs(work_dir)
    rows = read_manifest_rows(figure_manifest)
    head_report = json.loads(
        (work_dir / "head_selection.json").read_text(encoding="utf-8")
    )
    selected_heads = {
        name: Path(item["selected"])
        for name, item in head_report["selected"].items()
    }
    candidates = build_figure_candidates(
        specs,
        rows,
        selected_heads=selected_heads,
        count=count,
    )
    plan = {
        "schema_version": 1,
        "style_contract": STYLE_CONTRACT,
        "provider": IMAGE_PROVIDER,
        "candidate_count": count,
        "partitions": [],
    }
    for index, partition in enumerate(partition_rows(candidates, partitions), 1):
        path = work_dir / "figures" / f"agent_{index}.csv"
        write_candidate_manifest(path, partition)
        plan["partitions"].append(
            {
                "agent": index,
                "tasks": len(partition),
                "manifest": str(path.resolve()),
                "output_dir": str((work_dir / "figures" / f"agent_{index}").resolve()),
            }
        )
    write_candidate_manifest(work_dir / "figures" / "all_candidates.csv", candidates)
    (work_dir / "figure_plan.json").write_text(
        json.dumps(plan, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return plan


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Reference-conditioned character head and figure sample pipeline."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    heads = subparsers.add_parser("plan-heads")
    heads.add_argument("--work-dir", type=Path, default=DEFAULT_WORK_DIR)
    heads.add_argument("--name", action="append", default=None)
    heads.add_argument("--figure-bible", type=Path, default=DEFAULT_FIGURE_BIBLE)
    heads.add_argument("--portrait-bible", type=Path, default=DEFAULT_PORTRAIT_BIBLE)
    heads.add_argument("--head-manifest", type=Path, default=DEFAULT_HEAD_MANIFEST)
    heads.add_argument("--count", type=int, default=3)
    heads.add_argument("--partitions", type=int, default=4)

    select_heads_parser = subparsers.add_parser("select-heads")
    select_heads_parser.add_argument("--work-dir", type=Path, default=DEFAULT_WORK_DIR)
    select_heads_parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL_DIR)

    figures = subparsers.add_parser("plan-figures")
    figures.add_argument("--work-dir", type=Path, default=DEFAULT_WORK_DIR)
    figures.add_argument("--figure-manifest", type=Path, default=DEFAULT_FIGURE_MANIFEST)
    figures.add_argument("--count", type=int, default=3)
    figures.add_argument("--partitions", type=int, default=4)

    select_figures_parser = subparsers.add_parser("select-figures")
    select_figures_parser.add_argument("--work-dir", type=Path, default=DEFAULT_WORK_DIR)
    select_figures_parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL_DIR)

    contacts = subparsers.add_parser("contact-sheets")
    contacts.add_argument("--work-dir", type=Path, default=DEFAULT_WORK_DIR)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "plan-heads":
        plan = plan_heads(
            work_dir=args.work_dir,
            names=args.name or DEFAULT_SAMPLE_NAMES,
            figure_bible=args.figure_bible,
            portrait_bible=args.portrait_bible,
            head_manifest=args.head_manifest,
            count=args.count,
            partitions=args.partitions,
        )
        print(json.dumps(plan, ensure_ascii=False))
        return 0
    if args.command == "select-heads":
        plan = json.loads(
            (args.work_dir / "plan.json").read_text(encoding="utf-8")
        )
        specs = _load_specs(args.work_dir)
        report = select_heads(
            work_dir=args.work_dir,
            specs=specs,
            model_dir=args.model_dir,
        )
        print(
            json.dumps(
                {
                    "requested": report["requested"],
                    "selected": len(report["selected"]),
                    "missing": report["missing"],
                    "portrait_count": plan["portrait_count"],
                    "description_count": plan["description_count"],
                },
                ensure_ascii=False,
            )
        )
        return 0 if not report["missing"] else 2
    if args.command == "plan-figures":
        plan = plan_figures(
            work_dir=args.work_dir,
            figure_manifest=args.figure_manifest,
            count=args.count,
            partitions=args.partitions,
        )
        print(json.dumps(plan, ensure_ascii=False))
        return 0
    if args.command == "select-figures":
        specs = _load_specs(args.work_dir)
        head_report = json.loads(
            (args.work_dir / "head_selection.json").read_text(encoding="utf-8")
        )
        selected_heads = {
            name: Path(item["selected"])
            for name, item in head_report["selected"].items()
        }
        report = select_figures(
            work_dir=args.work_dir,
            specs=specs,
            selected_heads=selected_heads,
            model_dir=args.model_dir,
        )
        print(
            json.dumps(
                {
                    "requested": report["requested"],
                    "selected": len(report["selected"]),
                    "missing": report["missing"],
                },
                ensure_ascii=False,
            )
        )
        return 0 if not report["missing"] else 2
    if args.command == "contact-sheets":
        head_report = json.loads(
            (args.work_dir / "head_selection.json").read_text(encoding="utf-8")
        )
        figure_report = json.loads(
            (args.work_dir / "figure_selection.json").read_text(encoding="utf-8")
        )
        paths = write_contact_sheets(
            work_dir=args.work_dir,
            head_report=head_report,
            figure_report=figure_report,
        )
        print(json.dumps(paths, ensure_ascii=False))
        return 0
    raise AssertionError("unreachable")


if __name__ == "__main__":
    raise SystemExit(main())

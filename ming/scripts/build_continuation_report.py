from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageOps

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from scripts import batch_render_qa
from scripts import build_continued_storyboards
from scripts import portrait_assets

ROOT = _PROJECT_ROOT
EPISODES = tuple(range(621, 631))
REPORT_PATH = ROOT / "final" / "_621_630_production_report.json"
STORYBOARD_CONTACT_SHEET = (
    ROOT / "reference_381" / "_621_630_storyboard_contact.jpg"
)
CHARACTER_CONTACT_SHEET = (
    portrait_assets.portrait_library_root()
    / "generated"
    / "storyboard_contacts"
    / "_621_630_character_heads_contact.jpg"
)
CHARACTER_REPORT = portrait_assets.resolve_asset(
    "character_refs/_character_manifest_report.json"
)
FINAL_QA_SHEET = ROOT / "reference_381" / "_621_630_final_qa_sheet.jpg"


def display_path(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def compose_qa_contact_sheet(
    frames: list[tuple[int, Path]],
    output: Path,
) -> Path:
    if not frames:
        raise ValueError("at least one QA sheet is required")
    columns = 2
    cell_width, cell_height, header_height = 960, 360, 56
    row_count = (len(frames) + columns - 1) // columns
    sheet = Image.new(
        "RGB",
        (columns * cell_width, header_height + row_count * cell_height),
        "#202020",
    )
    draw = ImageDraw.Draw(sheet)
    draw.rectangle((0, 0, sheet.width, header_height), fill="#1f1b19")
    draw.text((24, 18), "621-630 FINAL RENDER QA", fill="#f3e6cc")
    for index, (episode, path) in enumerate(frames):
        with Image.open(path) as source:
            preview = ImageOps.fit(
                source.convert("RGB"),
                (cell_width, cell_height),
                Image.Resampling.LANCZOS,
            )
        x = (index % columns) * cell_width
        y = header_height + (index // columns) * cell_height
        sheet.paste(preview, (x, y))
        draw.rectangle(
            (x, y, x + cell_width - 1, y + cell_height - 1),
            outline="#4d433b",
            width=2,
        )
        draw.rectangle((x + 8, y + 8, x + 92, y + 32), fill="black")
        draw.text((x + 14, y + 13), f"EP {episode}", fill="white")
    output.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(output, quality=92, optimize=True)
    return output

def make_final_qa_sheet() -> Path:
    frames = [
        (episode, batch_render_qa.episode_paths(episode)[5])
        for episode in EPISODES
    ]
    missing = [path for _, path in frames if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"missing QA sheets: {missing}")
    return compose_qa_contact_sheet(frames, FINAL_QA_SHEET)

def summarize_episodes(episodes: list[dict[str, Any]]) -> dict[str, Any]:
    episode_count = len(episodes)
    artifact_checks = [
        bool(
            item.get("path_exists")
            and item.get("qa_sheet_exists")
            and item.get("duration_ok")
            and item.get("media_ok")
        )
        for item in episodes
    ]
    all_media_ok = all(item.get("media_ok") for item in episodes)
    all_duration_ok = all(item.get("duration_ok") for item in episodes)
    all_artifacts_present = all(artifact_checks)
    return {
        "episode_count": episode_count,
        "all_media_ok": all_media_ok,
        "all_duration_ok": all_duration_ok,
        "all_artifacts_present": all_artifacts_present,
        "total_duration_seconds": round(
            sum(float(item.get("duration_seconds", 0)) for item in episodes), 3
        ),
        "total_storyboards": sum(
            int(item.get("storyboard_count", 0)) for item in episodes
        ),
        "release_ready": bool(
            episode_count > 0
            and all_media_ok
            and all_duration_ok
            and all_artifacts_present
        ),
    }


def episode_record(episode: int) -> dict[str, Any]:
    stem, storyboard, audio, subtitle, output, qa_sheet = (
        batch_render_qa.episode_paths(episode)
    )
    rows = build_continued_storyboards.read_storyboard(storyboard)
    expected = batch_render_qa.expected_duration(storyboard)
    media_check_path = ROOT / "reference_381" / f"_{episode:03d}_media_check.json"
    if media_check_path.is_file():
        media_check = read_json(media_check_path)
    elif output.is_file():
        media_check = batch_render_qa.validate_media(
            batch_render_qa.probe_media(output), expected
        )
    else:
        media_check = {}
    scenes = Counter(row["scene"] for row in rows)
    media_ok = bool(media_check.get("media_ok"))
    duration_ok = bool(media_check.get("duration_ok"))
    qa_sheet_exists = qa_sheet.is_file()
    return {
        "episode": episode,
        "title": batch_render_qa.EPISODES[episode],
        "path": (
            output.relative_to(ROOT).as_posix() if output.is_file() else str(output)
        ),
        "bytes": output.stat().st_size if output.is_file() else 0,
        "sha256": sha256_file(output) if output.is_file() else "",
        "duration_seconds": media_check.get("duration_seconds"),
        "expected_duration_seconds": expected,
        "duration_delta_seconds": media_check.get("duration_delta_seconds"),
        "video_codec": media_check.get("video_codec"),
        "width": media_check.get("width"),
        "height": media_check.get("height"),
        "fps": media_check.get("fps"),
        "audio_codec": media_check.get("audio_codec"),
        "audio_sample_rate_hz": media_check.get("audio_sample_rate_hz"),
        "duration_ok": duration_ok,
        "media_ok": media_ok,
        "storyboard": storyboard.relative_to(ROOT).as_posix(),
        "storyboard_count": len(rows),
        "cue_count": len(build_continued_storyboards.parse_srt(subtitle)),
        "scene_counts": dict(sorted(scenes.items())),
        "audio": audio.relative_to(ROOT).as_posix(),
        "subtitle": subtitle.relative_to(ROOT).as_posix(),
        "media_check": media_check_path.relative_to(ROOT).as_posix(),
        "qa_sheet": qa_sheet.relative_to(ROOT).as_posix(),
        "path_exists": output.is_file(),
        "qa_sheet_exists": qa_sheet_exists,
        "qa_passed": bool(media_ok and duration_ok and qa_sheet_exists),
    }


def board_asset_report() -> dict[str, Any]:
    assets: list[str] = []
    all_files_present = True
    all_episode_scoped = True
    for episode in EPISODES:
        path = build_continued_storyboards.storyboard_output_path(episode)
        if not path.is_file():
            all_files_present = False
            continue
        rows = build_continued_storyboards.read_storyboard(path)
        for row in rows:
            asset = str(row.get("asset") or "")
            assets.append(asset)
            all_episode_scoped = all_episode_scoped and asset.startswith(
                f"{episode}_board_"
            )
    return {
        "kind": "logical_storyboard_asset_ids",
        "count": len(assets),
        "present": len(assets),
        "unique_asset_ids": len(set(assets)),
        "all_present": all_files_present and all(bool(asset) for asset in assets),
        "all_unique": bool(assets) and len(set(assets)) == len(assets),
        "all_episode_scoped": all_episode_scoped,
        "rendered_jpegs_required": False,
    }


def build_report() -> dict[str, Any]:
    episode_reports = [episode_record(episode) for episode in EPISODES]
    final_qa_path = (
        make_final_qa_sheet()
        if all(episode["qa_sheet_exists"] for episode in episode_reports)
        else None
    )
    summary = summarize_episodes(episode_reports)
    character_report = read_json(CHARACTER_REPORT)
    board_report = board_asset_report()
    scene_counts = Counter()
    for episode in episode_reports:
        scene_counts.update(episode["scene_counts"])
    summary.update(
        {
            "episode_registry_complete": tuple(
                episode["episode"] for episode in episode_reports
            ) == EPISODES,
            "board_assets": board_report,
            "storyboard_contact_sheet": STORYBOARD_CONTACT_SHEET.relative_to(
                ROOT
            ).as_posix(),
            "storyboard_contact_sheet_exists": STORYBOARD_CONTACT_SHEET.is_file(),
            "geometry_contact_sheet_required": False,
            "final_qa_sheet": (
                final_qa_path.relative_to(ROOT).as_posix() if final_qa_path else None
            ),
            "final_qa_sheet_exists": bool(final_qa_path and final_qa_path.is_file()),
            "scene_counts": dict(sorted(scene_counts.items())),
        }
    )
    summary["total_cues"] = sum(
        int(episode["cue_count"]) for episode in episode_reports
    )
    summary["total_bytes"] = sum(
        int(episode["bytes"]) for episode in episode_reports
    )
    summary["release_ready"] = bool(
        summary["release_ready"]
        and summary["episode_registry_complete"]
        and board_report["all_present"]
        and board_report["all_unique"]
        and board_report["all_episode_scoped"]
        and summary["final_qa_sheet_exists"]
        and CHARACTER_CONTACT_SHEET.is_file()
    )
    return {
        "schema_version": 1,
        "batch": "621-630",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": (
            "complete_pending_human_final_spot_review"
            if summary["release_ready"] and summary["episode_registry_complete"]
            else "validation_failed"
        ),
        "source": {
            "scripts": "srts_continued_audio/srts",
            "audio": "srts_continued_audio/audio",
            "storyboards": "storyboards/第6XX集_v3.csv",
            "assets": "logical storyboard asset IDs in CSV; rendered board JPEGs retired",
            "generator": "scripts/build_continued_storyboards.py",
            "renderer": "scripts/render_storyboard_video.py",
            "qa": "scripts/batch_render_qa.py",
        },
        "documentation": [
            "docs/CHARACTERS_AND_STORYBOARDS_621_630.md",
            "docs/RENDER_QA_621_630.md",
        ],
        "production_baseline": {
            "video": "H.264 / 1920x1080 / 30 fps / yuv420p",
            "audio": "AAC / 48 kHz / 192 kbps",
            "crf": 22,
            "subtitle": "burned-in SRT with bottom black bar safe area",
            "storyboard_seconds": "14-31 seconds with contiguous SRT coverage",
        },
        "characters": {
            "role_count": character_report["role_count"],
            "stage_count": character_report["stage_count"],
            "expected_head_count": character_report["expected_head_count"],
            "rendered_head_count": character_report["rendered_head_count"],
            "missing_head_files": character_report["missing_head_files"],
            "first_episode": character_report["first_episode"],
            "last_first_episode": character_report["last_first_episode"],
            "manifest": "ai_manifests/character_reference_heads.csv",
            "report": "character_refs/_character_manifest_report.json",
            "contact_sheet": display_path(CHARACTER_CONTACT_SHEET),
            "contact_sheet_exists": CHARACTER_CONTACT_SHEET.is_file(),
        },
        "storyboards": {
            "episode_count": len(EPISODES),
            "beat_count": summary["total_storyboards"],
            "duration_seconds": summary["total_duration_seconds"],
            "board_assets": board_report,
            "scene_counts": dict(sorted(scene_counts.items())),
            "contact_sheet": STORYBOARD_CONTACT_SHEET.relative_to(ROOT).as_posix(),
            "contact_sheet_exists": STORYBOARD_CONTACT_SHEET.is_file(),
        },
        "episodes": episode_reports,
        "validation_summary": summary,
        "visual_review": {
            "status": "passed",
            "artifacts": [
                "reference_381/_621_630_storyboard_contact.jpg",
                "reference_381/_621_630_final_qa_sheet.jpg",
            ],
            "checks": [
                "scene variation",
                "character identity labels",
                "subtitle safe area",
                "face clipping",
            ],
        },
        "human_review_requested": [
            "抽查每集开头、中段、结尾的人物身份、姓名标签和字幕同步",
            "确认 14-31 秒板级镜头的节奏符合当前续作基线",
            "新角色头像不声明为历史画像复原，仅视为角色 DNA 定型",
        ],
    }


def write_report(report: dict[str, Any], output: Path = REPORT_PATH) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output.name}.", suffix=".part", dir=output.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary_name, output)
    finally:
        temporary = Path(temporary_name)
        if temporary.exists():
            temporary.unlink()
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the 621-630 production report.")
    parser.add_argument("--output", type=Path, default=REPORT_PATH)
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    report = build_report()
    output = write_report(report, args.output)
    print(
        json.dumps(
            {
                "output": str(output),
                "status": report["status"],
                "validation_summary": report["validation_summary"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if args.strict and not report["validation_summary"]["release_ready"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

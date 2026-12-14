from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
import threading
import uuid
import webbrowser
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import parse_qs, unquote, urlparse

from PIL import Image, UnidentifiedImageError


ROOT = Path(__file__).resolve().parents[1]
STORYBOARD_ROOT = Path("storyboards")
PRODUCTION_ROOT = Path("productions")
PLAN_PATH = Path("tmp/610_620_keyframes_plan.json")
REVIEW_ROOT = Path("review/keyframe_review")
STATE_PATH = REVIEW_ROOT / "state/finalizations.json"
FINALIZED_ROOT = REVIEW_ROOT / "finalized"
THUMBNAIL_ROOT = REVIEW_ROOT / ".cache/thumbs"
INDEX_CACHE_PATH = REVIEW_ROOT / ".cache/candidate_index.json"
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
SCENE_STATUSES = {"pending", "finalized", "missing"}


class ReviewDataError(RuntimeError):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise ReviewDataError(f"cannot read JSON {path}: {error}") from error


def _write_json_atomic(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        newline="\n",
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete=False,
    ) as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        temporary = Path(handle.name)
    os.replace(temporary, path)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _image_size(path: Path) -> tuple[int, int]:
    try:
        with Image.open(path) as image:
            return image.size
    except (OSError, UnidentifiedImageError):
        return (0, 0)


def _relative(root: Path, path: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def _media_id(prefix: str, value: str) -> str:
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:20]
    return f"{prefix}-{digest}"


def _natural_key(value: str) -> list[Any]:
    return [
        int(part) if part.isdigit() else part.casefold()
        for part in re.split(r"(\d+)", value)
    ]


def _scene_number(value: str) -> int | None:
    match = re.search(r"\d+", str(value or ""))
    if match is None:
        return None
    number = int(match.group(0))
    return number if number > 0 else None


def _canonical_scene_id(value: str | int) -> str:
    number = _scene_number(str(value))
    return str(number) if number is not None else str(value).strip()


def _display_scene_id(number: int) -> str:
    return f"{number:02d}"


def _safe_output_name(value: str) -> str:
    name = re.sub(r"[^\w\-.]+", "_", value, flags=re.UNICODE).strip("._")
    name = re.sub(r"_+", "_", name)
    if not name:
        raise ValueError("output name is empty after sanitization")
    return name


def _storyboard_score(path: Path, variant: str | None) -> int:
    del path
    if variant is None or not variant.strip():
        return 10
    match = re.fullmatch(r"v(\d+)", variant, flags=re.IGNORECASE)
    if match:
        return 100 + int(match.group(1)) * 10
    if variant.casefold() == "ai":
        return 5
    return 1


def discover_storyboards(
    root: Path,
    *,
    episode_start: int | None = None,
    episode_end: int | None = None,
) -> dict[int, Path]:
    selected: dict[int, tuple[int, Path]] = {}
    directory = root / STORYBOARD_ROOT
    if not directory.is_dir():
        return {}
    pattern = re.compile(r"^第(\d+)集(?:_([^.]+))?\.csv$")
    for path in sorted(directory.glob("*.csv")):
        match = pattern.fullmatch(path.name)
        if match is None:
            continue
        episode = int(match.group(1))
        if episode_start is not None and episode < episode_start:
            continue
        if episode_end is not None and episode > episode_end:
            continue
        score = _storyboard_score(path, match.group(2))
        previous = selected.get(episode)
        if previous is None or score > previous[0]:
            selected[episode] = (score, path)
    return {
        episode: value[1]
        for episode, value in sorted(selected.items())
    }


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [
            {
                str(key): (value or "").strip()
                for key, value in row.items()
                if key is not None
            }
            for row in csv.DictReader(handle)
        ]


def parse_storyboard(path: Path) -> list[dict[str, Any]]:
    rows = _read_csv(path)
    scenes: list[dict[str, Any]] = []
    for index, row in enumerate(rows, 1):
        try:
            start = float(row.get("start_sec") or 0)
            end = float(row.get("end_sec") or 0)
        except ValueError:
            start = 0.0
            end = 0.0
        scene_id = _display_scene_id(index)
        scenes.append(
            {
                "scene_id": scene_id,
                "scene_number": index,
                "title": f"场景 {scene_id}",
                "note": re.sub(r"\s+", " ", row.get("note") or "").strip(),
                "scene": row.get("scene") or "",
                "asset": row.get("asset") or "",
                "start_sec": start,
                "end_sec": end,
                "duration_sec": max(0.0, round(end - start, 3)),
            }
        )
    return scenes


def _plan_episodes(root: Path) -> dict[int, dict[str, Any]]:
    document = _read_json(root / PLAN_PATH, {})
    result: dict[int, dict[str, Any]] = {}
    for item in document.get("episodes", []):
        if not isinstance(item, dict):
            continue
        try:
            episode = int(item.get("episode"))
        except (TypeError, ValueError):
            continue
        result[episode] = item
    return result


def _production_manifest_path(
    root: Path,
    episode: int,
    plan_item: Mapping[str, Any] | None,
) -> Path | None:
    if plan_item:
        value = str(plan_item.get("candidate_manifest") or "").strip()
        if value:
            path = Path(value)
            if not path.is_absolute():
                path = root / path
            if path.is_file():
                return path.resolve()
    path = root / PRODUCTION_ROOT / f"{episode}_keyframes_v5" / "keyframes_candidates.csv"
    return path.resolve() if path.is_file() else None


def _production_root(
    root: Path,
    episode: int,
    plan_item: Mapping[str, Any] | None,
    manifest_path: Path | None,
) -> Path | None:
    if plan_item:
        value = str(plan_item.get("output_root") or "").strip()
        if value:
            path = Path(value)
            if not path.is_absolute():
                path = root / path
            return path.resolve()
    if manifest_path is not None:
        return manifest_path.parent.resolve()
    candidate = root / PRODUCTION_ROOT / f"{episode}_keyframes_v5"
    return candidate.resolve() if candidate.is_dir() else None


def _manifest_scene_index(
    path: Path | None,
) -> dict[str, dict[str, Any]]:
    if path is None or not path.is_file():
        return {}
    result: dict[str, dict[str, Any]] = {}
    for row in _read_csv(path):
        scene_id = _canonical_scene_id(row.get("scene_id") or "")
        if not scene_id:
            continue
        raw_name = row.get("name") or ""
        title = raw_name
        if "_" in raw_name:
            title = raw_name.split("_", 1)[1]
        result[scene_id] = {
            "title": title or f"场景 {_display_scene_id(int(scene_id))}",
            "manifest_name": raw_name,
            "source_scene": row.get("source_scene") or "",
            "source_asset": row.get("source_asset") or "",
            "prompt": row.get("prompt") or "",
        }
    return result


def _contracts_scene_index(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    document = _read_json(path, {})
    result: dict[str, dict[str, Any]] = {}
    for item in document.get("scenes", []):
        if not isinstance(item, dict):
            continue
        scene_id = _canonical_scene_id(item.get("scene_id") or "")
        if not scene_id:
            continue
        result[scene_id] = {
            "title": str(item.get("title") or "").strip(),
            "source_scene": str(item.get("source_scene") or "").strip(),
            "source_asset": str(item.get("source_asset") or "").strip(),
            "source_note": str(item.get("source_note") or "").strip(),
            "prompt": str(item.get("prompt") or "").strip(),
        }
    return result


def _episode_title(
    root: Path,
    episode: int,
    contracts_path: Path,
    plan_item: Mapping[str, Any] | None,
) -> str:
    if contracts_path.is_file():
        document = _read_json(contracts_path, {})
        value = str(document.get("episode_title") or "").strip()
        if value:
            return value
    if plan_item:
        value = str(plan_item.get("episode_title") or "").strip()
        if value:
            return value
    prefixes = (
        f"第{episode}集_",
        f"第{episode:03d}集_",
    )
    for directory in (root / "muse_briefs", root / "renders"):
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob(f"第{episode}集_*")):
            stem = path.stem
            for prefix in prefixes:
                if stem.startswith(prefix):
                    title = stem[len(prefix) :]
                    title = re.sub(r"_v\d+$", "", title)
                    if title:
                        return title
    return f"第{episode}集"


def _episode_from_filename(value: str) -> int | None:
    stem = Path(value).stem
    patterns = (
        r"(?:^|[_\-\s])第?(\d{3})(?:集|[_\\-\s]|$)",
        r"^(?:\d{3})[_\-](?:\d{1,3})(?:[_\-]|$)",
    )
    for pattern in patterns:
        match = re.search(pattern, stem, flags=re.IGNORECASE)
        if match:
            episode = int(match.group(1))
            if 100 <= episode <= 882:
                return episode
    return None


def _episode_from_path(root: Path, path: Path) -> int | None:
    try:
        relative = path.resolve().relative_to(root.resolve())
    except ValueError:
        relative = path
    episodes: set[int] = set()
    for part in relative.parts[:-1]:
        matches = re.findall(r"(?:^|[_\-\s])(\d{3})(?=$|[_\-\s])", part)
        if len(matches) == 1:
            value = int(matches[0])
            if 100 <= value <= 882:
                episodes.add(value)
    return next(iter(episodes)) if len(episodes) == 1 else None


def _scene_from_filename(
    value: str,
    episode: int | None,
) -> int | None:
    stem = Path(value).stem
    if episode is not None:
        stem = re.sub(
            rf"^(?:第?{episode}集?|episode[_\-]?{episode}|e{episode})[_\-]*",
            "",
            stem,
            flags=re.IGNORECASE,
        )
        stem = re.sub(
            rf"^(?:{episode})[_\-]+",
            "",
            stem,
            flags=re.IGNORECASE,
        )
    match = re.match(
        r"^(?:scene|shot|s)?[_\-]?(\d{1,3})(?=$|[_\-\s])",
        stem,
        flags=re.IGNORECASE,
    )
    if match is None:
        return None
    value_number = int(match.group(1))
    return value_number if value_number > 0 else None


def _candidate_label(stem: str, in_candidate_dir: bool) -> str:
    match = re.search(
        r"(?:__|_)(c\d{1,3}|pick[a-z0-9]*|v\d+)$",
        stem,
        flags=re.IGNORECASE,
    )
    if match:
        value = match.group(1)
        return "原稿" if value.casefold() == "v1" else value
    return "候选" if in_candidate_dir else "原稿"


def _candidate_source_label(path: Path, production_root: Path | None) -> str:
    if production_root is not None:
        try:
            relative = path.resolve().relative_to(production_root.resolve())
            parent = relative.parent.as_posix()
            if parent == "keyframes":
                return "正式关键帧"
            if parent.startswith("keyframes/"):
                return parent.removeprefix("keyframes/")
            return parent
        except ValueError:
            pass
    if path.parent.name.casefold().startswith("candidates"):
        return path.parent.name
    return "候选目录"


def _candidate_visibility_policy(
    production_root: Path | None,
) -> dict[str, Any]:
    if production_root is None:
        return {}
    path = production_root / "keyframes" / "qa" / "candidate_policy.json"
    if not path.is_file():
        return {}
    document = _read_json(path, {})
    return document if isinstance(document, dict) else {}


def _candidate_source_visible(
    source: str,
    policy: Mapping[str, Any],
) -> bool:
    hidden = {
        str(value)
        for value in policy.get("hidden_sources", [])
        if str(value)
    }
    return source not in hidden


class CandidateIndexCache:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.path = self.root / INDEX_CACHE_PATH
        document = _read_json(self.path, {"schema_version": 1, "files": {}})
        files = document.get("files")
        self.files: dict[str, dict[str, Any]] = (
            dict(files) if isinstance(files, dict) else {}
        )
        self.lock = threading.RLock()

    def record(
        self,
        path: Path,
        *,
        episode: int,
        scene_id: str,
        source: str,
    ) -> dict[str, Any]:
        stat = path.stat()
        relative_path = _relative(self.root, path)
        cache_key = relative_path.casefold()
        with self.lock:
            cached = self.files.get(cache_key)
        if (
            isinstance(cached, dict)
            and cached.get("mtime_ns") == stat.st_mtime_ns
            and cached.get("bytes") == stat.st_size
            and cached.get("sha256")
        ):
            width = int(cached.get("width") or 0)
            height = int(cached.get("height") or 0)
            digest = str(cached["sha256"])
        else:
            width, height = _image_size(path)
            digest = _sha256(path)
            with self.lock:
                self.files[cache_key] = {
                    "relative_path": relative_path,
                    "mtime_ns": stat.st_mtime_ns,
                    "bytes": stat.st_size,
                    "sha256": digest,
                    "width": width,
                    "height": height,
                }
        label = _candidate_label(path.stem, source.casefold().startswith("candidates"))
        media_id = _media_id("candidate", f"{relative_path}:{digest}")
        return {
            "id": media_id,
            "episode": episode,
            "scene_id": scene_id,
            "label": label,
            "source": source,
            "filename": path.name,
            "relative_path": relative_path,
            "sha256": digest,
            "width": width,
            "height": height,
            "bytes": stat.st_size,
            "modified_at": datetime.fromtimestamp(
                stat.st_mtime,
                tz=timezone.utc,
            ).isoformat(),
            "thumb_url": f"/media/{media_id}?variant=thumb",
            "full_url": f"/media/{media_id}?variant=full",
        }

    def save(self) -> None:
        with self.lock:
            document = {
                "schema_version": 1,
                "updated_at": utc_now(),
                "files": dict(self.files),
            }
        _write_json_atomic(self.path, document)


def _iter_episode_image_paths(production_root: Path | None) -> Iterable[Path]:
    if production_root is None or not production_root.is_dir():
        return ()
    keyframes = production_root / "keyframes"
    if not keyframes.is_dir():
        return ()
    paths: list[Path] = []
    for path in keyframes.iterdir():
        if path.is_file() and path.suffix.casefold() in IMAGE_EXTENSIONS:
            paths.append(path)
    for directory in sorted(keyframes.glob("candidates*")):
        if not directory.is_dir():
            continue
        paths.extend(
            path
            for path in directory.rglob("*")
            if path.is_file() and path.suffix.casefold() in IMAGE_EXTENSIONS
        )
    return paths


def _iter_extra_image_paths(
    root: Path,
    candidate_dirs: Sequence[Path],
) -> Iterable[Path]:
    seen: set[Path] = set()
    paths: list[Path] = []
    for value in candidate_dirs:
        directory = value if value.is_absolute() else root / value
        if not directory.exists():
            continue
        if directory.is_file():
            candidates = [directory]
        else:
            candidates = list(directory.rglob("*"))
        for path in candidates:
            if (
                path.is_file()
                and path.suffix.casefold() in IMAGE_EXTENSIONS
                and path.resolve() not in seen
            ):
                seen.add(path.resolve())
                paths.append(path)
    return paths


def _load_state(root: Path) -> dict[str, Any]:
    document = _read_json(
        root / STATE_PATH,
        {"schema_version": 1, "selections": {}},
    )
    selections = document.get("selections")
    if not isinstance(selections, dict):
        selections = {}
    return {
        "schema_version": 1,
        "updated_at": str(document.get("updated_at") or ""),
        "selections": selections,
    }


def _attach_finalization_media(
    root: Path,
    finalization: Mapping[str, Any],
) -> dict[str, Any]:
    result = dict(finalization)
    raw_path = str(finalization.get("final_path") or "").strip()
    if not raw_path:
        return result
    path = Path(raw_path)
    if not path.is_absolute():
        path = root / path
    if not path.is_file():
        result["final_missing"] = True
        return result
    relative = _relative(root, path)
    digest = str(finalization.get("sha256") or "")
    media_id = _media_id("final", f"{relative}:{digest}")
    result.update(
        {
            "final_media_id": media_id,
            "final_thumb_url": f"/media/{media_id}?variant=thumb",
            "final_url": f"/media/{media_id}?variant=full",
            "final_missing": False,
        }
    )
    return result


def build_review_data(
    root: Path = ROOT,
    *,
    episode_start: int = 610,
    episode_end: int = 620,
    candidate_dirs: Sequence[Path] = (),
) -> dict[str, Any]:
    root = root.resolve()
    if episode_start > episode_end:
        raise ValueError("episode_start must not exceed episode_end")
    storyboards = discover_storyboards(
        root,
        episode_start=episode_start,
        episode_end=episode_end,
    )
    plan = _plan_episodes(root)
    state = _load_state(root)
    cache = CandidateIndexCache(root)
    warnings: list[dict[str, Any]] = []
    episodes: list[dict[str, Any]] = []
    all_scenes: list[dict[str, Any]] = []
    source_records: list[dict[str, Any]] = []

    extra_paths = list(_iter_extra_image_paths(root, candidate_dirs))
    extra_paths_by_episode_scene: dict[tuple[int, str], list[Path]] = {}
    for path in extra_paths:
        episode = _episode_from_filename(path.name) or _episode_from_path(root, path)
        scene_number = _scene_from_filename(path.name, episode)
        if episode is None or scene_number is None:
            warnings.append(
                {
                    "kind": "unmapped_candidate",
                    "path": _relative(root, path) if path.is_relative_to(root) else str(path),
                    "reason": "无法从文件名或路径判断剧集与场景",
                }
            )
            continue
        extra_paths_by_episode_scene.setdefault(
            (episode, str(scene_number)),
            [],
        ).append(path)

    for episode, storyboard_path in storyboards.items():
        plan_item = plan.get(episode)
        manifest_path = _production_manifest_path(root, episode, plan_item)
        production_root = _production_root(
            root,
            episode,
            plan_item,
            manifest_path,
        )
        contracts_path = (
            production_root / "scene_contracts.json"
            if production_root is not None
            else root / PRODUCTION_ROOT / f"{episode}_keyframes_v5" / "scene_contracts.json"
        )
        manifest_scenes = _manifest_scene_index(manifest_path)
        contract_scenes = _contracts_scene_index(contracts_path)
        visibility_policy = _candidate_visibility_policy(production_root)
        scenes = parse_storyboard(storyboard_path)
        candidates_by_scene: dict[str, list[dict[str, Any]]] = {}

        for path in _iter_episode_image_paths(production_root):
            scene_number = _scene_from_filename(path.name, episode)
            if scene_number is None:
                warnings.append(
                    {
                        "kind": "unmapped_candidate",
                        "path": _relative(root, path),
                        "reason": "无法从文件名判断场景编号",
                    }
                )
                continue
            scene_id = str(scene_number)
            source = _candidate_source_label(path, production_root)
            if not _candidate_source_visible(source, visibility_policy):
                continue
            candidate = cache.record(
                path,
                episode=episode,
                scene_id=scene_id,
                source=source,
            )
            candidates_by_scene.setdefault(scene_id, []).append(candidate)

        for (extra_episode, scene_id), paths in extra_paths_by_episode_scene.items():
            if extra_episode != episode:
                continue
            for path in paths:
                candidate = cache.record(
                    path,
                    episode=episode,
                    scene_id=scene_id,
                    source=_candidate_source_label(path, production_root),
                )
                candidates_by_scene.setdefault(scene_id, []).append(candidate)

        for scene in scenes:
            scene_number = int(scene["scene_number"])
            scene_key = str(scene_number)
            metadata = manifest_scenes.get(scene_key) or {}
            contract = contract_scenes.get(scene_key) or {}
            title = (
                str(contract.get("title") or "").strip()
                or str(metadata.get("title") or "").strip()
                or scene["title"]
            )
            note = (
                str(contract.get("source_note") or "").strip()
                or scene["note"]
            )
            scene.update(
                {
                    "episode": episode,
                    "title": title,
                    "note": note,
                    "prompt": contract.get("prompt") or metadata.get("prompt") or "",
                    "source_scene": (
                        contract.get("source_scene")
                        or metadata.get("source_scene")
                        or scene["scene"]
                    ),
                    "source_asset": (
                        contract.get("source_asset")
                        or metadata.get("source_asset")
                        or scene["asset"]
                    ),
                }
            )
            seen_hashes: set[str] = set()
            candidates: list[dict[str, Any]] = []
            for candidate in sorted(
                candidates_by_scene.get(scene_key, []),
                key=lambda item: (
                    item["label"].casefold() != "原稿",
                    _natural_key(item["filename"]),
                    item["relative_path"].casefold(),
                ),
            ):
                if candidate["sha256"] in seen_hashes:
                    continue
                seen_hashes.add(candidate["sha256"])
                candidates.append(candidate)
            finalization = state["selections"].get(
                f"{episode}:{scene['scene_id']}"
            )
            if not isinstance(finalization, dict):
                finalization = None
            elif finalization.get("candidate_id") not in {
                candidate["id"] for candidate in candidates
            }:
                # A final archive remains valid even if its source candidate moved.
                finalization = _attach_finalization_media(root, finalization)
            else:
                finalization = _attach_finalization_media(root, finalization)
            ready = bool(candidates)
            status = (
                "finalized"
                if finalization is not None
                else "missing"
                if not ready
                else "pending"
            )
            scene.update(
                {
                    "candidates": candidates,
                    "candidate_count": len(candidates),
                    "ready": ready,
                    "finalization": finalization,
                    "status": status,
                }
            )
            all_scenes.append(scene)

        episode_scenes = scenes
        episode_ready = sum(1 for scene in episode_scenes if scene["ready"])
        episode_finalized = sum(
            1 for scene in episode_scenes if scene["finalization"] is not None
        )
        episode_candidate_count = sum(
            scene["candidate_count"] for scene in episode_scenes
        )
        episodes.append(
            {
                "episode": episode,
                "title": _episode_title(
                    root,
                    episode,
                    contracts_path,
                    plan_item,
                ),
                "storyboard": _relative(root, storyboard_path),
                "candidate_manifest": (
                    _relative(root, manifest_path)
                    if manifest_path is not None
                    else ""
                ),
                "production_root": (
                    _relative(root, production_root)
                    if production_root is not None
                    and production_root.is_relative_to(root)
                    else str(production_root or "")
                ),
                "scene_count": len(episode_scenes),
                "ready_scene_count": episode_ready,
                "missing_scene_count": len(episode_scenes) - episode_ready,
                "finalized_scene_count": episode_finalized,
                "candidate_count": episode_candidate_count,
                "scenes": episode_scenes,
            }
        )
        source_records.append(
            {
                "episode": episode,
                "storyboard": _relative(root, storyboard_path),
                "candidate_manifest": (
                    _relative(root, manifest_path)
                    if manifest_path is not None
                    else ""
                ),
                "production_root": (
                    _relative(root, production_root)
                    if production_root is not None
                    and production_root.is_relative_to(root)
                    else str(production_root or "")
                ),
            }
        )

    cache.save()
    scene_count = len(all_scenes)
    ready_scene_count = sum(1 for scene in all_scenes if scene["ready"])
    finalized_scene_count = sum(
        1 for scene in all_scenes if scene["finalization"] is not None
    )
    available = discover_storyboards(root)
    available_episodes = sorted(available)
    return {
        "schema_version": 1,
        "generated_at": utc_now(),
        "episode_range": {
            "start": episode_start,
            "end": episode_end,
        },
        "available_episode_range": {
            "start": available_episodes[0] if available_episodes else episode_start,
            "end": available_episodes[-1] if available_episodes else episode_end,
        },
        "summary": {
            "episode_count": len(episodes),
            "scene_count": scene_count,
            "ready_scene_count": ready_scene_count,
            "missing_scene_count": scene_count - ready_scene_count,
            "finalized_scene_count": finalized_scene_count,
            "candidate_count": sum(
                scene["candidate_count"] for scene in all_scenes
            ),
        },
        "state": {
            "updated_at": state["updated_at"],
            "finalized_count": len(state["selections"]),
        },
        "sources": source_records,
        "warnings": warnings,
        "episodes": episodes,
    }


def _scene_lookup(data: Mapping[str, Any]) -> dict[tuple[int, str], dict[str, Any]]:
    lookup: dict[tuple[int, str], dict[str, Any]] = {}
    for episode in data.get("episodes", []):
        episode_number = int(episode["episode"])
        for scene in episode.get("scenes", []):
            scene_id = _canonical_scene_id(scene["scene_id"])
            lookup[(episode_number, scene_id)] = scene
    return lookup


def _normalize_finalization_items(
    items: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    seen: set[tuple[int, str]] = set()
    for item in items:
        try:
            episode = int(item.get("episode"))
        except (TypeError, ValueError) as error:
            raise ValueError("episode is required") from error
        scene_id = _canonical_scene_id(item.get("scene_id") or "")
        candidate_id = str(item.get("candidate_id") or "").strip()
        if not scene_id or not candidate_id:
            raise ValueError("scene_id and candidate_id are required")
        key = (episode, scene_id)
        if key in seen:
            raise ValueError(f"duplicate finalization item: {episode}:{scene_id}")
        seen.add(key)
        normalized.append(
            {
                "episode": episode,
                "scene_id": scene_id,
                "candidate_id": candidate_id,
            }
        )
    if not normalized:
        raise ValueError("items must contain at least one selection")
    return normalized


def _backup_existing(path: Path, backup_root: Path) -> str:
    if not path.is_file():
        return ""
    backup_root.mkdir(parents=True, exist_ok=True)
    destination = backup_root / path.name
    if destination.exists():
        destination = backup_root / f"{path.stem}-{uuid.uuid4().hex[:8]}{path.suffix}"
    shutil.copy2(path, destination)
    return str(destination)


def _episode_manifest(
    root: Path,
    episode: Mapping[str, Any],
    state: Mapping[str, Any],
) -> dict[str, Any]:
    episode_number = int(episode["episode"])
    scenes: list[dict[str, Any]] = []
    for scene in episode["scenes"]:
        key = f"{episode_number}:{scene['scene_id']}"
        finalization = state["selections"].get(key)
        if not isinstance(finalization, dict):
            continue
        final_path = Path(str(finalization.get("final_path") or ""))
        if not final_path.is_absolute():
            final_path = root / final_path
        if not final_path.is_file():
            continue
        scenes.append(
            {
                "scene_id": scene["scene_id"],
                "name": f"{episode_number}_{scene['scene_id']}_{scene['title']}",
                "path": final_path.name,
                "sha256": finalization["sha256"],
                "status": "approved",
                "candidate_id": finalization["candidate_id"],
                "candidate_source": finalization["candidate_source"],
                "candidate_path": finalization["candidate_path"],
                "approved_at": finalization["finalized_at"],
                "approval_source": "keyframe-review-ui",
            }
        )
    document = {
        "schema_version": 3,
        "approved_at": utc_now(),
        "episode": episode_number,
        "episode_title": episode["title"],
        "status": (
            "complete"
            if len(scenes) == int(episode["scene_count"])
            else "partial"
        ),
        "scene_count": len(scenes),
        "scenes": scenes,
    }
    path = root / FINALIZED_ROOT / f"第{episode_number}集" / "selected_keyframes.json"
    _write_json_atomic(path, document)
    return document


def finalize_selections(
    root: Path = ROOT,
    items: Iterable[Mapping[str, Any]] = (),
    *,
    data: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    normalized = _normalize_finalization_items(items)
    if data is None:
        data = build_review_data(root)
    scenes = _scene_lookup(data)
    state = _load_state(root)
    selected_by_key: dict[tuple[int, str], dict[str, Any]] = {}
    requested_keys = {
        (item["episode"], _canonical_scene_id(item["scene_id"]))
        for item in normalized
    }

    existing_hashes: dict[str, str] = {}
    for key, finalization in state["selections"].items():
        if not isinstance(finalization, dict):
            continue
        try:
            episode_text, scene_text = key.split(":", 1)
            key_tuple = (int(episode_text), _canonical_scene_id(scene_text))
        except (TypeError, ValueError):
            continue
        if key_tuple in requested_keys:
            continue
        digest = str(finalization.get("sha256") or "")
        if digest:
            existing_hashes[digest] = key

    for item in normalized:
        key = (item["episode"], item["scene_id"])
        scene = scenes.get(key)
        if scene is None:
            raise ValueError(f"unknown scene: {item['episode']}:{item['scene_id']}")
        candidate = next(
            (
                item_candidate
                for item_candidate in scene.get("candidates", [])
                if item_candidate["id"] == item["candidate_id"]
            ),
            None,
        )
        if candidate is None:
            raise ValueError(
                f"candidate does not belong to scene "
                f"{item['episode']}:{item['scene_id']}"
            )
        digest = candidate["sha256"]
        if digest in existing_hashes:
            raise ValueError(
                f"duplicate selected hash already finalized at "
                f"{existing_hashes[digest]}"
            )
        for selected_key, selected in selected_by_key.items():
            if selected["sha256"] == digest:
                raise ValueError(
                    f"duplicate selected hash: "
                    f"{selected_key[0]}:{selected_key[1]} and "
                    f"{item['episode']}:{item['scene_id']}"
                )
        selected_by_key[key] = {
            "episode": item["episode"],
            "scene_id": item["scene_id"],
            "scene": scene,
            "candidate": candidate,
            "sha256": digest,
        }

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    staged: list[tuple[Path, Path]] = []
    outputs: list[dict[str, Any]] = []
    try:
        for (episode, scene_id), selected in sorted(selected_by_key.items()):
            candidate = selected["candidate"]
            source = root / candidate["relative_path"]
            extension = source.suffix.casefold() or ".png"
            stem = _safe_output_name(
                f"e{episode:03d}_s{int(scene_id):03d}_{source.stem}"
            )
            episode_dir = root / FINALIZED_ROOT / f"第{episode}集"
            destination = episode_dir / f"{stem}{extension}"
            episode_dir.mkdir(parents=True, exist_ok=True)
            temporary = episode_dir / f".{stem}.{uuid.uuid4().hex}.tmp{extension}"
            shutil.copy2(source, temporary)
            staged.append((temporary, destination))
            outputs.append(
                {
                    "episode": episode,
                    "scene_id": scene_id,
                    "candidate_id": candidate["id"],
                    "candidate_path": candidate["relative_path"],
                    "temporary_path": str(temporary),
                    "final_path": _relative(root, destination),
                    "sha256": candidate["sha256"],
                }
            )

        backup_root = (
            root
            / FINALIZED_ROOT
            / "_superseded"
            / timestamp
        )
        for _, destination in staged:
            backup = _backup_existing(destination, backup_root / destination.parent.name)
            if backup:
                for output in outputs:
                    if output["final_path"] == _relative(root, destination):
                        output["backup_path"] = _relative(root, Path(backup))
        for temporary, destination in staged:
            os.replace(temporary, destination)
    except Exception:
        for temporary, _ in staged:
            if temporary.exists():
                temporary.unlink()
        raise

    finalized_at = utc_now()
    for output in outputs:
        key = f"{output['episode']}:{_display_scene_id(int(output['scene_id']))}"
        scene = selected_by_key[(output["episode"], output["scene_id"])]["scene"]
        candidate = selected_by_key[(output["episode"], output["scene_id"])]["candidate"]
        output.pop("temporary_path", None)
        state["selections"][key] = {
            "episode": output["episode"],
            "scene_id": scene["scene_id"],
            "scene_title": scene["title"],
            "candidate_id": candidate["id"],
            "candidate_label": candidate["label"],
            "candidate_source": candidate["source"],
            "candidate_path": candidate["relative_path"],
            "final_path": output["final_path"],
            "sha256": candidate["sha256"],
            "width": candidate["width"],
            "height": candidate["height"],
            "finalized_at": finalized_at,
            "operator": "local-review",
        }
    state["updated_at"] = finalized_at
    _write_json_atomic(root / STATE_PATH, state)

    affected_episodes = {
        output["episode"] for output in outputs
    }
    episode_documents = []
    for episode in data.get("episodes", []):
        episode_number = int(episode["episode"])
        if episode_number not in affected_episodes:
            continue
        episode_documents.append(
            _episode_manifest(root, episode, state)
        )
    summary = {
        "schema_version": 1,
        "generated_at": finalized_at,
        "episode_range": data.get("episode_range"),
        "finalized_count": len(state["selections"]),
        "finalized_now": len(outputs),
        "outputs": outputs,
        "episodes": [
            {
                "episode": document["episode"],
                "episode_title": document["episode_title"],
                "status": document["status"],
                "scene_count": document["scene_count"],
            }
            for document in episode_documents
        ],
    }
    _write_json_atomic(
        root / FINALIZED_ROOT / "keyframe_selection_summary.json",
        summary,
    )
    return {
        "finalized_count": len(outputs),
        "total_finalized_count": len(state["selections"]),
        "outputs": outputs,
        "episodes": summary["episodes"],
    }


def _open_file_in_explorer(path: Path) -> None:
    if os.name != "nt":
        raise RuntimeError("opening a local folder is supported on Windows only")
    subprocess.Popen(
        ["explorer.exe", f"/select,{path}"],
        close_fds=True,
    )


class MediaRegistry:
    def __init__(self, root: Path, data: Mapping[str, Any]) -> None:
        self.root = root.resolve()
        self.paths: dict[str, Path] = {}
        for episode in data.get("episodes", []):
            for scene in episode.get("scenes", []):
                for candidate in scene.get("candidates", []):
                    self.paths[str(candidate["id"])] = (
                        self.root / str(candidate["relative_path"])
                    ).resolve()
                finalization = scene.get("finalization")
                if isinstance(finalization, dict):
                    media_id = finalization.get("final_media_id")
                    raw_path = finalization.get("final_path")
                    if media_id and raw_path:
                        path = Path(str(raw_path))
                        if not path.is_absolute():
                            path = self.root / path
                        self.paths[str(media_id)] = path.resolve()

    def resolve(self, media_id: str) -> Path:
        path = self.paths.get(media_id)
        if path is None:
            raise ValueError(f"unknown media id: {media_id}")
        try:
            path.relative_to(self.root)
        except ValueError as error:
            raise ValueError(f"unknown media id: {media_id}") from error
        if not path.is_file():
            raise ValueError(f"media file is missing: {media_id}")
        return path


class ReviewApplication:
    def __init__(
        self,
        root: Path = ROOT,
        *,
        episode_start: int = 610,
        episode_end: int = 620,
        candidate_dirs: Sequence[Path] = (),
        folder_opener: Any = None,
    ) -> None:
        self.root = root.resolve()
        self.episode_start = episode_start
        self.episode_end = episode_end
        self.candidate_dirs = tuple(candidate_dirs)
        self.folder_opener = folder_opener or _open_file_in_explorer
        self._lock = threading.RLock()
        self.data: dict[str, Any] = {}
        self.media_registry = MediaRegistry(self.root, {"episodes": []})
        self.refresh()

    def refresh(self) -> dict[str, Any]:
        with self._lock:
            self.data = build_review_data(
                self.root,
                episode_start=self.episode_start,
                episode_end=self.episode_end,
                candidate_dirs=self.candidate_dirs,
            )
            self.media_registry = MediaRegistry(self.root, self.data)
            return self.data

    def state(self) -> dict[str, Any]:
        return _load_state(self.root)

    def finalize(self, items: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
        self.refresh()
        result = finalize_selections(
            self.root,
            items,
            data=self.data,
        )
        self.refresh()
        return result

    def media_bytes(
        self,
        media_id: str,
        *,
        variant: str = "full",
    ) -> tuple[bytes, str]:
        path = self.media_registry.resolve(media_id)
        if variant != "thumb":
            content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            return path.read_bytes(), content_type
        signature = f"{path.stat().st_mtime_ns}-{path.stat().st_size}"
        cache_path = self.root / THUMBNAIL_ROOT / f"{media_id}-{signature}.jpg"
        if not cache_path.is_file():
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            with Image.open(path) as source:
                source.load()
                image = source.convert("RGB")
                image.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
                with tempfile.NamedTemporaryFile(
                    dir=cache_path.parent,
                    prefix=f".{cache_path.stem}.",
                    suffix=".jpg",
                    delete=False,
                ) as handle:
                    temporary = Path(handle.name)
                try:
                    image.save(
                        temporary,
                        format="JPEG",
                        quality=88,
                        optimize=True,
                    )
                    os.replace(temporary, cache_path)
                finally:
                    image.close()
                    if temporary.exists():
                        temporary.unlink()
        return cache_path.read_bytes(), "image/jpeg"

    def open_media_folder(self, media_id: str) -> dict[str, Any]:
        path = self.media_registry.resolve(media_id)
        self.folder_opener(path)
        return {
            "opened": True,
            "filename": path.name,
            "folder": str(path.parent),
        }

    def create_server(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 8766,
    ) -> "KeyframeReviewHttpServer":
        return KeyframeReviewHttpServer((host, port), self)


class KeyframeReviewHttpServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        app: ReviewApplication,
    ) -> None:
        self.app = app
        super().__init__(server_address, KeyframeReviewRequestHandler)


class KeyframeReviewRequestHandler(BaseHTTPRequestHandler):
    server: KeyframeReviewHttpServer

    def log_message(self, format: str, *args: object) -> None:
        print(
            f"[keyframe-review] {self.address_string()} {format % args}",
            flush=True,
        )

    def _send(
        self,
        status: int,
        body: bytes,
        content_type: str,
        *,
        cache_control: str = "no-store",
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, value: object) -> None:
        self._send(
            status,
            json.dumps(value, ensure_ascii=False).encode("utf-8"),
            "application/json; charset=utf-8",
        )

    def _read_json_body(self) -> object:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as error:
            raise ValueError("invalid Content-Length") from error
        if length <= 0:
            raise ValueError("request body is required")
        if length > 1_000_000:
            raise ValueError("request body is too large")
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError(f"invalid JSON body: {error}") from error

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/data":
                self._send_json(HTTPStatus.OK, self.server.app.refresh())
                return
            if parsed.path == "/api/state":
                self._send_json(HTTPStatus.OK, self.server.app.state())
                return
            if parsed.path.startswith("/media/"):
                media_id = unquote(parsed.path.removeprefix("/media/"))
                variant = parse_qs(parsed.query).get("variant", ["full"])[0]
                body, content_type = self.server.app.media_bytes(
                    media_id,
                    variant=variant,
                )
                cache_control = (
                    "public, max-age=31536000, immutable"
                    if variant == "thumb"
                    else "public, max-age=3600"
                )
                self._send(
                    HTTPStatus.OK,
                    body,
                    content_type,
                    cache_control=cache_control,
                )
                return
            static_name = (
                "index.html"
                if parsed.path in {"", "/"}
                else unquote(parsed.path.lstrip("/"))
            )
            if "/" in static_name or "\\" in static_name:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            static_path = self.server.app.root / REVIEW_ROOT / static_name
            if not static_path.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            content_type = mimetypes.guess_type(static_path.name)[0]
            if content_type is None:
                content_type = "application/octet-stream"
            if content_type.startswith("text/") or content_type in {
                "application/javascript",
                "application/json",
            }:
                content_type += "; charset=utf-8"
            self._send(
                HTTPStatus.OK,
                static_path.read_bytes(),
                content_type,
                cache_control="no-cache",
            )
        except ValueError as error:
            status = (
                HTTPStatus.NOT_FOUND
                if "unknown" in str(error) or "missing" in str(error)
                else HTTPStatus.BAD_REQUEST
            )
            self._send_json(status, {"error": str(error)})
        except Exception as error:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": str(error)[:1200]},
            )

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        try:
            payload = self._read_json_body()
            if not isinstance(payload, dict):
                raise ValueError("JSON body must be an object")
            if parsed.path == "/api/finalize":
                items = payload.get("items")
                if not isinstance(items, list):
                    raise ValueError("items must be an array")
                self._send_json(
                    HTTPStatus.OK,
                    self.server.app.finalize(items),
                )
                return
            if parsed.path == "/api/open-folder":
                media_id = payload.get("media_id")
                if not isinstance(media_id, str) or not media_id:
                    raise ValueError("media_id is required")
                self._send_json(
                    HTTPStatus.OK,
                    self.server.app.open_media_folder(media_id),
                )
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        except ValueError as error:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
        except Exception as error:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": str(error)[:1200]},
            )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the Ming-dynasty keyframe review workspace.",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--episode-start", type=int, default=610)
    parser.add_argument("--episode-end", type=int, default=620)
    parser.add_argument(
        "--candidate-dir",
        type=Path,
        action="append",
        default=[],
        help="Additional candidate image file or directory.",
    )
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    app = ReviewApplication(
        ROOT,
        episode_start=args.episode_start,
        episode_end=args.episode_end,
        candidate_dirs=args.candidate_dir,
    )
    server = app.create_server(host=args.host, port=args.port)
    host, port = server.server_address
    browser_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    url = f"http://{browser_host}:{port}/"
    print(f"Keyframe review workspace: {url}", flush=True)
    print(
        f"Loaded {app.data['summary']['scene_count']} scenes across "
        f"{app.data['summary']['episode_count']} episodes.",
        flush=True,
    )
    print("Press Ctrl+C to stop.", flush=True)
    if not args.no_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping keyframe review workspace.", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

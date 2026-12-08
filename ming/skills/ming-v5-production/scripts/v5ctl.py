from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


SCHEMA_VERSION = 1
REQUIRED_SHOT_FIELDS = (
    "shot",
    "shot_id",
    "start_sec",
    "end_sec",
    "duration_sec",
    "scene_id",
    "scene_title",
    "asset",
    "motion",
    "local_motion",
    "video_prompt",
    "duration_api",
)
STRUCTURAL_SHOT_FIELDS = (
    "shot",
    "shot_id",
    "start_sec",
    "end_sec",
    "duration_sec",
    "scene_id",
    "scene_title",
    "asset",
    "duration_api",
)
REVIEW_OVERRIDE_FIELDS = ("motion", "local_motion", "duration_api")
SHA256_LENGTH = 64
VIDEO_PROMPT_SUFFIX = (
    "保持同一人物脸型、服饰、帽子和场景，镜头稳定，动作自然；"
    "不新增人物，不改变构图，不生成文字或水印。"
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_json(path: Path) -> dict[str, Any]:
    document = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(document, dict):
        raise ValueError(f"expected a JSON object: {path}")
    return document


def write_json(path: Path, document: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    if not rows:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "name,prompt,duration,size,ref_image\n",
            encoding="utf-8",
            newline="",
        )
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def resolve_path(value: str | Path, base: Path) -> Path:
    path = Path(value).expanduser()
    if path.is_absolute():
        return path.resolve(strict=False)
    return (base / path).resolve(strict=False)


def load_profile(path: Path) -> dict[str, Any]:
    profile_path = path.expanduser().resolve(strict=False)
    profile = read_json(profile_path)
    if profile.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(
            f"profile schema_version must be {SCHEMA_VERSION}: {profile_path}"
        )
    for field in (
        "episode_id",
        "output_root",
        "shots_csv",
        "keyframes",
        "versions",
        "assembly",
    ):
        if field not in profile:
            raise ValueError(f"profile is missing required field: {field}")
    if not isinstance(profile["keyframes"], dict):
        raise ValueError("profile.keyframes must be an object")
    if not isinstance(profile["versions"], dict) or not profile["versions"]:
        raise ValueError("profile.versions must be a nonempty object")
    if not isinstance(profile["assembly"], dict):
        raise ValueError("profile.assembly must be an object")
    if not str(profile.get("episode_id") or "").strip():
        raise ValueError("profile.episode_id must be nonempty")
    profile["_profile_path"] = str(profile_path)
    return profile


def _profile_bases(profile: Mapping[str, Any]) -> tuple[Path, Path]:
    profile_path = Path(str(profile["_profile_path"]))
    repo_root = resolve_path(profile.get("repo_root") or profile_path.parent, profile_path.parent)
    return profile_path, repo_root


def _resolve_profile_paths(profile: Mapping[str, Any]) -> dict[str, Path]:
    profile_path, repo_root = _profile_bases(profile)
    keyframes = profile["keyframes"]
    videos = profile.get("videos") or {}
    assembly = profile["assembly"]
    paths = {
        "profile": profile_path,
        "repo_root": repo_root,
        "output_root": resolve_path(str(profile["output_root"]), repo_root),
        "shots_csv": resolve_path(str(profile["shots_csv"]), repo_root),
        "approved_manifest": resolve_path(
            str(keyframes.get("approved_manifest") or ""),
            repo_root,
        ),
        "generation_manifest": resolve_path(
            str(keyframes.get("generation_manifest") or ""),
            repo_root,
        ),
        "audio": resolve_path(str(assembly.get("audio") or ""), repo_root),
        "subtitle": resolve_path(str(assembly.get("subtitle") or ""), repo_root),
    }
    if profile.get("source_root"):
        paths["source_root"] = resolve_path(str(profile["source_root"]), repo_root)
    if profile.get("scene_casts"):
        paths["scene_casts"] = resolve_path(str(profile["scene_casts"]), repo_root)
    if profile.get("identity_root"):
        paths["identity_root"] = resolve_path(
            str(profile["identity_root"]),
            repo_root,
        )
    if videos.get("source_clip_dir"):
        paths["source_clip_dir"] = resolve_path(
            str(videos["source_clip_dir"]),
            repo_root,
        )
    if videos.get("source_state_file"):
        paths["source_state_file"] = resolve_path(
            str(videos["source_state_file"]),
            repo_root,
        )
    return paths


def _validate_sha(value: object, label: str) -> str:
    normalized = str(value or "").strip().lower()
    if len(normalized) != SHA256_LENGTH or any(
        character not in "0123456789abcdef" for character in normalized
    ):
        raise ValueError(f"{label} has an invalid SHA-256")
    return normalized


def _validate_image(path: Path) -> None:
    if not path.is_file():
        raise FileNotFoundError(f"keyframe is missing: {path}")
    try:
        from PIL import Image
    except ImportError as error:
        raise RuntimeError("Pillow is required for keyframe validation") from error
    try:
        with Image.open(path) as image:
            image.verify()
        with Image.open(path) as image:
            if image.width <= 0 or image.height <= 0:
                raise ValueError(f"invalid keyframe dimensions: {path}")
    except Exception as error:
        raise ValueError(f"keyframe is not decodable: {path}: {error}") from error


def _scene_source_path(
    value: object,
    *,
    manifest_path: Path,
    source_root: Path | None,
    repo_root: Path | None,
) -> Path:
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("approved keyframe has an empty path")
    candidates = []
    path = Path(raw).expanduser()
    if path.is_absolute():
        candidates.append(path)
    else:
        candidates.extend(
            [
                manifest_path.parent / path,
                manifest_path.parent.parent / path,
                manifest_path.parent.parent.parent / path,
            ]
        )
        if repo_root is not None:
            candidates.append(repo_root / path)
        if source_root is not None:
            candidates.extend([source_root / path, source_root / "keyframes" / path])
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve(strict=False)
    raise FileNotFoundError(f"approved keyframe path cannot be resolved: {raw}")


def validate_approved_keyframes(
    path: Path,
    *,
    expected_scene_ids: set[str] | None = None,
    source_root: Path | None = None,
    repo_root: Path | None = None,
) -> list[dict[str, Any]]:
    document = read_json(path)
    if document.get("schema_version") not in {2, 3}:
        raise ValueError("approved keyframes require schema_version 2 or 3")
    scenes = document.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        raise ValueError("approved keyframes must contain a nonempty scenes list")
    validated: list[dict[str, Any]] = []
    scene_ids: set[str] = set()
    names: set[str] = set()
    hashes: set[str] = set()
    for index, entry in enumerate(scenes, 1):
        if not isinstance(entry, dict):
            raise ValueError(f"approved scene {index} must be an object")
        scene_id = str(entry.get("scene_id") or "").strip()
        name = str(entry.get("name") or "").strip()
        if not scene_id or scene_id in scene_ids:
            raise ValueError("approved keyframe scene ids must be unique and nonempty")
        if not name or name in names:
            raise ValueError("approved keyframe names must be unique and nonempty")
        if entry.get("status") != "approved":
            raise ValueError(f"approved keyframe {scene_id} is not approved")
        digest = _validate_sha(entry.get("sha256"), f"approved keyframe {scene_id}")
        if digest in hashes:
            raise ValueError("approved keyframe SHA-256 values must be unique")
        source = _scene_source_path(
            entry.get("path"),
            manifest_path=path,
            source_root=source_root,
            repo_root=repo_root,
        )
        if sha256(source).lower() != digest:
            raise ValueError(f"approved keyframe SHA-256 mismatch: {source}")
        _validate_image(source)
        scene_ids.add(scene_id)
        names.add(name)
        hashes.add(digest)
        validated.append({**entry, "_resolved_path": str(source)})
    if expected_scene_ids is not None and not expected_scene_ids <= scene_ids:
        missing = sorted(expected_scene_ids - scene_ids)
        raise ValueError(
            f"approved keyframe scene set is missing required scenes: {missing}"
        )
    return validated


def summarize_shots(
    shots: Sequence[Mapping[str, Any]],
    *,
    fps: int,
) -> dict[str, Any]:
    if not shots:
        raise ValueError("shots.csv is empty")
    if fps <= 0:
        raise ValueError("fps must be positive")
    shot_ids: set[str] = set()
    scene_ids: set[str] = set()
    duration = 0.0
    frames = 0
    previous_end = 0.0
    for index, shot in enumerate(shots, 1):
        shot_id = str(shot.get("shot_id") or "").strip()
        scene_id = str(shot.get("scene_id") or "").strip()
        if not shot_id or shot_id in shot_ids:
            raise ValueError(f"shot_id must be unique and nonempty at row {index}")
        if not scene_id:
            raise ValueError(f"scene_id is empty at row {index}")
        try:
            start = float(shot["start_sec"])
            end = float(shot["end_sec"])
            row_duration = float(shot["duration_sec"])
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"shot timeline is invalid at row {index}") from error
        if abs(start - previous_end) > 0.001:
            raise ValueError(
                f"shot timeline is not contiguous at {shot_id}: "
                f"{previous_end:.3f} -> {start:.3f}"
            )
        if end <= start or row_duration <= 0:
            raise ValueError(f"shot duration must be positive at {shot_id}")
        if abs((end - start) - row_duration) > 0.001:
            raise ValueError(f"shot duration mismatch at {shot_id}")
        shot_ids.add(shot_id)
        scene_ids.add(scene_id)
        duration += row_duration
        start_frame = math.ceil(start * fps - 1e-9)
        end_frame = math.ceil(end * fps - 1e-9)
        frames += end_frame - start_frame
        previous_end = end
    return {
        "shot_count": len(shots),
        "scene_count": len(scene_ids),
        "duration_sec": round(duration, 3),
        "frames": frames,
        "fps": fps,
    }


def _normalize_api_shots(
    value: object,
    *,
    all_shots: list[str],
) -> list[str]:
    if value == "all":
        return list(all_shots)
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("version api_shots must be 'all' or a list of shot ids")
    selected = [str(item).strip() for item in value if str(item).strip()]
    if len(selected) != len(set(selected)):
        raise ValueError("version api_shots must not contain duplicates")
    return selected


def _version_api_shots(
    spec: Mapping[str, Any],
    *,
    all_shots: list[str],
    repo_root: Path,
) -> list[str]:
    manifest_value = str(spec.get("api_manifest") or "").strip()
    if manifest_value:
        manifest_path = resolve_path(manifest_value, repo_root)
        if not manifest_path.is_file():
            raise FileNotFoundError(
                f"version api_manifest is missing: {manifest_path}"
            )
        rows = read_csv(manifest_path)
        return _normalize_api_shots(
            [str(row.get("name") or "").strip() for row in rows],
            all_shots=all_shots,
        )
    return _normalize_api_shots(
        spec.get("api_shots"),
        all_shots=all_shots,
    )


def build_version_rows(
    shots: Sequence[Mapping[str, Any]],
    api_shots: Iterable[str],
    *,
    width: int,
    height: int,
) -> list[dict[str, Any]]:
    selected = {str(value) for value in api_shots}
    rows: list[dict[str, Any]] = []
    for shot in shots:
        shot_id = str(shot.get("shot_id") or "")
        if shot_id not in selected:
            continue
        prompt = str(
            shot.get("video_prompt") or shot.get("motion") or ""
        ).strip()
        if not prompt:
            raise ValueError(f"shot {shot_id} has no video_prompt or motion")
        duration = str(shot.get("duration_api") or "").strip()
        if not duration:
            local_duration = float(shot.get("duration_sec") or 0)
            duration = str(max(5, round(local_duration / 5) * 5))
        asset = str(shot.get("asset") or "").strip()
        if not asset:
            raise ValueError(f"shot {shot_id} has no keyframe asset")
        rows.append(
            {
                "name": shot_id,
                "prompt": prompt,
                "duration": duration,
                "size": f"{width}x{height}",
                "ref_image": asset,
            }
        )
    unknown = selected - {str(row["name"]) for row in rows}
    if unknown:
        raise ValueError(f"unknown version shots: {sorted(unknown)}")
    return rows


def _merge_review(
    source_rows: list[dict[str, str]],
    review_rows: list[dict[str, str]],
) -> list[dict[str, Any]]:
    if len(review_rows) != len(source_rows):
        raise ValueError(
            f"shot review row count mismatch: {len(review_rows)} != {len(source_rows)}"
        )
    merged: list[dict[str, Any]] = []
    for index, (source, review) in enumerate(
        zip(source_rows, review_rows, strict=True),
        1,
    ):
        for field in STRUCTURAL_SHOT_FIELDS:
            if str(source.get(field, "")) != str(review.get(field, "")):
                raise ValueError(
                    f"shot review mismatch at row {index} field {field}"
                )
        row = dict(source)
        motion_changed = (
            "motion" in review
            and str(review["motion"]).strip()
            and str(review["motion"]).strip() != str(source.get("motion", ""))
        )
        for field in REVIEW_OVERRIDE_FIELDS:
            if field in review and str(review[field]).strip():
                row[field] = str(review[field]).strip()
        if motion_changed:
            row["video_prompt"] = (
                "首帧严格锁定。"
                + str(row["motion"]).strip()
                + VIDEO_PROMPT_SUFFIX
            )
        merged.append(row)
    return merged


def _place_file(
    source: Path,
    destination: Path,
    *,
    mode: str,
    replace_existing: bool = False,
) -> str:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if source.resolve(strict=False) == destination.resolve(strict=False):
        return "existing"
    if destination.is_file() and sha256(destination) == sha256(source):
        return "existing-copy"
    replaced = False
    if destination.exists():
        if not replace_existing:
            raise FileExistsError(
                f"destination differs and will not be overwritten: {destination}"
            )
        backup = (
            destination.parent
            / "_superseded"
            / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            / destination.name
        )
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(destination, backup)
        destination.unlink()
        replaced = True
    if mode == "hardlink":
        try:
            os.link(source, destination)
            return "replaced-hardlink" if replaced else "hardlink"
        except OSError:
            pass
    shutil.copy2(source, destination)
    if sha256(destination) != sha256(source):
        raise RuntimeError(f"copied file hash mismatch: {destination}")
    return "replaced-copy" if replaced else "copy"


def _stage_keyframes(
    *,
    scenes: list[dict[str, Any]],
    source_manifest: Path,
    source_generation: Path,
    output_root: Path,
    reuse_mode: str,
    approved_name: str,
) -> tuple[Path, Path, list[dict[str, Any]]]:
    keyframe_root = output_root / "keyframes"
    qa_root = keyframe_root / "qa"
    qa_root.mkdir(parents=True, exist_ok=True)
    destination_by_scene: dict[str, Path] = {}
    ledger = []
    for scene in scenes:
        source = Path(scene["_resolved_path"])
        destination = keyframe_root / source.name
        action = _place_file(
            source,
            destination,
            mode=reuse_mode,
            replace_existing=True,
        )
        destination_by_scene[str(scene["scene_id"])] = destination
        ledger.append(
            {
                "scene_id": str(scene["scene_id"]),
                "source": str(source),
                "destination": str(destination),
                "sha256": sha256(destination),
                "decision": "reused",
                "reuse_mode": action,
            }
        )

    if source_generation.is_file():
        generation_document = read_json(source_generation)
    else:
        generation_document = {
            "schema_version": 1,
            "status": "complete",
            "scenes": [],
        }
    generation_by_scene = {
        str(scene.get("scene_id")): scene
        for scene in generation_document.get("scenes", [])
        if isinstance(scene, dict)
    }
    generation_scenes = []
    for scene in scenes:
        scene_id = str(scene["scene_id"])
        generation_scenes.append(
            {
                **generation_by_scene.get(scene_id, {}),
                "scene_id": scene_id,
                "path": str(destination_by_scene[scene_id]),
                "sha256": sha256(destination_by_scene[scene_id]),
                "status": "approved",
            }
        )
    generation_path = qa_root / "generation_manifest.json"
    write_json(
        generation_path,
        {
            **generation_document,
            "schema_version": 1,
            "status": "complete",
            "v5_created_at": utc_now(),
            "scenes": generation_scenes,
        },
    )

    approved_document = read_json(source_manifest)
    approved_scenes = []
    for scene in scenes:
        scene_id = str(scene["scene_id"])
        destination = destination_by_scene[scene_id]
        approved_scenes.append(
            {
                **{key: value for key, value in scene.items() if not key.startswith("_")},
                "path": str(destination),
                "sha256": sha256(destination),
                "status": "approved",
            }
        )
    approved_path = qa_root / approved_name
    write_json(
        approved_path,
        {
            **approved_document,
            "schema_version": 3,
            "approved_at": utc_now(),
            "source_version": str(approved_document.get("source_version") or "previous"),
            "generation_manifest_sha256": sha256(generation_path),
            "scenes": approved_scenes,
        },
    )
    write_json(
        qa_root / "reuse_ledger.json",
        {
            "schema_version": 1,
            "created_at": utc_now(),
            "source_manifest": str(source_manifest),
            "source_manifest_sha256": sha256(source_manifest),
            "scenes": ledger,
        },
    )
    return approved_path, generation_path, ledger


def _identity_ready(entry: object) -> bool:
    if not isinstance(entry, dict):
        return False
    if entry.get("status") != "done" or entry.get("identity_rejected_at"):
        return False
    qa = entry.get("identity_qa")
    return isinstance(qa, dict) and qa.get("status") == "approved"


def _plan_output_root(plan: Mapping[str, Any]) -> Path:
    if plan.get("output_root"):
        return Path(str(plan["output_root"])).resolve(strict=False)
    state_path = plan.get("identity_state")
    if not state_path:
        raise ValueError("plan has neither output_root nor identity_state")
    return Path(str(state_path)).resolve(strict=False).parent.parent


def quality_audit_receipt_path(plan: Mapping[str, Any]) -> Path:
    return _plan_output_root(plan) / "assembly" / "_video_quality_audit.json"


def evaluate_pool_audit(
    plan: Mapping[str, Any],
    report: Mapping[str, Any],
) -> dict[str, Any]:
    clips = report.get("clips")
    if not isinstance(clips, list) or not clips:
        raise ValueError("pool audit report has no clips")
    state_path = Path(str(plan.get("identity_state") or ""))
    if not state_path.is_file():
        raise ValueError(f"video identity state is missing: {state_path}")
    state = read_json(state_path)
    clip_hashes: dict[str, str] = {}
    state_approved_review_required: list[str] = []
    approved: list[str] = []
    for index, clip in enumerate(clips):
        if not isinstance(clip, dict):
            raise ValueError(f"pool audit clip {index} is not an object")
        name = str(clip.get("name") or "").strip()
        status = str(clip.get("status") or "")
        digest = _validate_sha(clip.get("sha256"), f"pool audit clip {name}")
        if not name:
            raise ValueError(f"pool audit clip {index} has no name")
        entry = state.get(name)
        if not _identity_ready(entry):
            raise ValueError(
                f"pool audit clip {name} has no approved identity state"
            )
        state_digest = str(
            entry.get("downloaded_sha256") or ""
        ).lower()
        if state_digest != digest:
            if status == "review_required":
                raise ValueError(
                    f"pool audit review_required clip {name} lacks a "
                    "matching identity approval hash"
                )
            raise ValueError(
                f"pool audit clip {name} identity state SHA-256 mismatch"
            )
        if status == "approved":
            approved.append(name)
        elif status == "review_required":
            state_approved_review_required.append(name)
        elif status == "rejected":
            issues = clip.get("issues")
            detail = (
                "; ".join(str(issue) for issue in issues)
                if isinstance(issues, list)
                else ""
            )
            raise ValueError(
                f"pool audit rejected {name}"
                + (f": {detail}" if detail else "")
            )
        else:
            raise ValueError(
                f"pool audit clip {name} has invalid status: {status!r}"
            )
        clip_hashes[name] = digest
    manifest_hashes = {}
    for version, value in (plan.get("version_manifests") or {}).items():
        path = Path(str(value))
        if not path.is_file():
            raise ValueError(f"version manifest is missing: {path}")
        manifest_hashes[str(version)] = sha256(path)
    return {
        "schema_version": 1,
        "created_at": utc_now(),
        "status": "release_ready",
        "audit_status": str(report.get("status") or ""),
        "approved": approved,
        "state_approved_review_required": state_approved_review_required,
        "identity_state": str(state_path.resolve(strict=False)),
        "identity_state_sha256": sha256(state_path),
        "version_manifest_sha256": manifest_hashes,
        "clip_sha256": clip_hashes,
    }


def require_quality_audit_receipt(plan: Mapping[str, Any]) -> dict[str, Any]:
    receipt_path = quality_audit_receipt_path(plan)
    if not receipt_path.is_file():
        raise ValueError(f"quality audit receipt is missing: {receipt_path}")
    receipt = read_json(receipt_path)
    if receipt.get("status") != "release_ready":
        raise ValueError("quality audit receipt is not release_ready")
    state_path = Path(str(plan.get("identity_state") or ""))
    if (
        not state_path.is_file()
        or str(receipt.get("identity_state_sha256") or "")
        != sha256(state_path)
    ):
        raise ValueError("quality audit receipt identity state is stale")
    expected_manifests = receipt.get("version_manifest_sha256")
    if not isinstance(expected_manifests, dict):
        raise ValueError("quality audit receipt has no manifest hashes")
    for version, value in (plan.get("version_manifests") or {}).items():
        path = Path(str(value))
        if (
            not path.is_file()
            or expected_manifests.get(str(version)) != sha256(path)
        ):
            raise ValueError(
                f"quality audit receipt is stale for manifest {version}"
            )
    expected_clips = receipt.get("clip_sha256")
    if not isinstance(expected_clips, dict) or not expected_clips:
        raise ValueError("quality audit receipt has no clip hashes")
    output_clip_dir = _plan_output_root(plan) / "video_api" / "A"
    for name, expected in expected_clips.items():
        clip = output_clip_dir / f"{name}.mp4"
        if not clip.is_file() or sha256(clip) != expected:
            raise ValueError(
                f"quality audit receipt is stale for clip {name}"
            )
    return receipt


def _prepare_video_tasks(
    *,
    manifest_rows: Mapping[str, list[dict[str, Any]]],
    total_shot_count: int,
    output_root: Path,
    profile: Mapping[str, Any],
    paths: Mapping[str, Path],
    force_regenerate: set[str],
) -> dict[str, Any]:
    videos = profile.get("videos") or {}
    source_clip_dir = paths.get("source_clip_dir")
    source_state_path = paths.get("source_state_file")
    source_state = (
        read_json(source_state_path)
        if source_state_path is not None and source_state_path.is_file()
        else {}
    )
    output_clip_dir = output_root / "video_api" / "A"
    output_clip_dir.mkdir(parents=True, exist_ok=True)
    output_state_path = output_clip_dir / "_video_state.json"
    output_state = read_json(output_state_path) if output_state_path.is_file() else {}
    rewritten_state: dict[str, Any] = {}
    results: dict[str, Any] = {}
    shot_union: set[str] = set()
    review_required: dict[str, str] = {}
    for version in manifest_rows:
        shot_union.update(row["name"] for row in manifest_rows[version])

    reusable: dict[str, Path] = {}
    for shot_id in sorted(shot_union):
        reused = False
        existing_clip = output_clip_dir / f"{shot_id}.mp4"
        source_clip = (
            source_clip_dir / f"{shot_id}.mp4"
            if source_clip_dir is not None
            else None
        )
        existing_entry = output_state.get(shot_id)
        if (
            shot_id not in force_regenerate
            and existing_clip.is_file()
            and existing_clip.stat().st_size >= 1024
            and isinstance(existing_entry, dict)
            and not _identity_ready(existing_entry)
        ):
            preserved = dict(existing_entry)
            preserved["output"] = str(existing_clip)
            preserved["downloaded_video"] = str(existing_clip)
            preserved["downloaded_sha256"] = sha256(existing_clip)
            rewritten_state[shot_id] = preserved
            review_required[shot_id] = "identity review is not approved"
            results.setdefault("ledger", []).append(
                {
                    "shot_id": shot_id,
                    "decision": "review_required",
                    "source": str(existing_clip),
                    "source_kind": "existing-output",
                    "destination": str(existing_clip),
                    "sha256": sha256(existing_clip),
                    "reason": "identity review is not approved",
                }
            )
            continue
        candidates = [
            (existing_clip, output_state.get(shot_id), "existing-output"),
            (
                source_clip,
                source_state.get(shot_id),
                "source-version",
            ),
        ]
        for candidate_clip, entry, candidate_source in candidates:
            if (
                candidate_clip is None
                or not candidate_clip.is_file()
                or candidate_clip.stat().st_size < 1024
                or not _identity_ready(entry)
                or shot_id in force_regenerate
            ):
                continue
            destination = output_clip_dir / candidate_clip.name
            action = _place_file(
                candidate_clip,
                destination,
                mode=str(videos.get("reuse_mode") or "copy"),
            )
            copied = dict(entry)
            copied["output"] = str(destination)
            copied["downloaded_video"] = str(destination)
            copied["downloaded_sha256"] = sha256(destination)
            if candidate_source != "existing-output":
                copied["v5_source_output"] = entry.get("output")
            rewritten_state[shot_id] = copied
            reusable[shot_id] = destination
            results.setdefault("ledger", []).append(
                {
                    "shot_id": shot_id,
                    "decision": "reused",
                    "source": str(candidate_clip),
                    "source_kind": candidate_source,
                    "destination": str(destination),
                    "reuse_mode": action,
                    "sha256": sha256(destination),
                }
            )
            reused = True
            break
        if not reused:
            results.setdefault("ledger", []).append(
                {
                    "shot_id": shot_id,
                    "decision": "generate",
                    "source": str(source_clip) if source_clip else "",
                    "destination": str(output_clip_dir / f"{shot_id}.mp4"),
                    "reason": (
                        "v5 motion override"
                        if shot_id in force_regenerate
                        else "source clip missing"
                        if source_clip is None or not source_clip.is_file()
                        else "identity state is not approved"
                    ),
                }
            )

    write_json(output_state_path, rewritten_state)
    by_version = {}
    for version, rows in manifest_rows.items():
        selected = [row["name"] for row in rows]
        selected_review = [
            shot_id for shot_id in selected if shot_id in review_required
        ]
        missing = [
            shot_id
            for shot_id in selected
            if shot_id not in reusable and shot_id not in review_required
        ]
        by_version[version] = {
            "api_shots": len(selected),
            "local_shots": total_shot_count - len(selected),
            "reused": sum(shot_id in reusable for shot_id in selected),
            "missing": missing,
            "review_required": selected_review,
        }
    missing_a = by_version.get("A", {}).get("missing", [])
    generate_rows = [
        row for row in manifest_rows.get("A", []) if row["name"] in set(missing_a)
    ]
    generate_path = output_root / "video_A_generate.csv"
    write_csv(generate_path, generate_rows)
    return {
        "versions": by_version,
        "identity_state": str(output_state_path),
        "generate_manifest": str(generate_path),
        "missing_count": len(missing_a),
        "review_required_count": sum(
            len(item["review_required"]) for item in by_version.values()
        ),
        "ledger": results.get("ledger", []),
    }


def _profile_mode(
    *,
    profile: Mapping[str, Any],
    paths: Mapping[str, Path],
    video_report: Mapping[str, Any],
) -> str:
    has_source = "source_root" in paths and paths["source_root"].is_dir()
    any_reused = sum(
        item["reused"] for item in video_report["versions"].values()
    ) > 0
    if has_source and video_report["missing_count"] == 0:
        return "reuse"
    if not has_source:
        return "bootstrap"
    return "hybrid"


def prepare_workspace(profile_path: Path) -> dict[str, Any]:
    profile = load_profile(profile_path)
    paths = _resolve_profile_paths(profile)
    repo_root = paths["repo_root"]
    output_root = paths["output_root"]
    assembly = profile["assembly"]
    fps = int(assembly.get("fps") or 30)
    width = int(assembly.get("width") or 1920)
    height = int(assembly.get("height") or 1080)

    shots_path = paths["shots_csv"]
    if not shots_path.is_file():
        raise FileNotFoundError(f"shots CSV is missing: {shots_path}")
    source_shots = read_csv(shots_path)
    review_path = (
        resolve_path(str(profile["shots_review_csv"]), repo_root)
        if profile.get("shots_review_csv")
        else None
    )
    shots = (
        _merge_review(source_shots, read_csv(review_path))
        if review_path is not None
        else source_shots
    )
    missing_fields = sorted(
        set(REQUIRED_SHOT_FIELDS) - set(shots[0]) if shots else set(REQUIRED_SHOT_FIELDS)
    )
    if missing_fields:
        raise ValueError(f"shots CSV is missing fields: {missing_fields}")
    contract = summarize_shots(shots, fps=fps)
    all_shot_ids = [str(shot["shot_id"]) for shot in shots]
    all_scene_ids = {str(shot["scene_id"]).zfill(2) for shot in shots}
    changed_shots = {
        str(current["shot_id"])
        for source, current in zip(source_shots, shots, strict=True)
        if any(
            str(source.get(field, "")) != str(current.get(field, ""))
            for field in ("motion", "local_motion", "duration_api")
        )
    }

    approved_source = paths["approved_manifest"]
    if not approved_source.is_file():
        raise FileNotFoundError(
            f"approved keyframe manifest is missing: {approved_source}"
        )
    source_root = paths.get("source_root")
    scenes = validate_approved_keyframes(
        approved_source,
        expected_scene_ids=all_scene_ids,
        source_root=source_root,
        repo_root=repo_root,
    )

    output_root.mkdir(parents=True, exist_ok=True)
    _write_shots(output_root / "shots.csv", shots)
    for name in ("scene_casts.json", "scene_contracts.json"):
        candidate = (
            paths.get("scene_casts")
            if name == "scene_casts.json"
            else (source_root / name if source_root is not None else None)
        )
        if candidate is not None and candidate.is_file():
            destination = output_root / name
            if candidate.resolve(strict=False) != destination.resolve(strict=False):
                shutil.copy2(candidate, destination)
    if source_root is not None:
        identity_source = source_root / "identity"
    else:
        identity_source = paths.get("identity_root")
    if identity_source is not None and identity_source.is_dir():
        shutil.copytree(
            identity_source,
            output_root / "identity",
            dirs_exist_ok=True,
        )

    approved_path, generation_path, keyframe_ledger = _stage_keyframes(
        scenes=scenes,
        source_manifest=approved_source,
        source_generation=paths["generation_manifest"],
        output_root=output_root,
        reuse_mode=str(profile["keyframes"].get("reuse_mode") or "copy"),
        approved_name=str(
            profile["keyframes"].get("approved_name")
            or "approved_keyframes_v5.json"
        ),
    )
    changed_scenes = {
        str(entry["scene_id"])
        for entry in keyframe_ledger
        if str(entry.get("reuse_mode") or "").startswith("replaced-")
    }
    changed_shots.update(
        str(row["shot_id"])
        for row in shots
        if str(row["scene_id"]).zfill(2) in changed_scenes
    )

    manifest_rows: dict[str, list[dict[str, Any]]] = {}
    version_specs = profile["versions"]
    if "A" not in version_specs:
        raise ValueError("profile.versions must define version A")
    a_api_shots = _version_api_shots(
        version_specs["A"],
        all_shots=all_shot_ids,
        repo_root=repo_root,
    )
    a_set = set(a_api_shots)
    unknown = a_set - set(all_shot_ids)
    if unknown:
        raise ValueError(f"unknown version shots: {sorted(unknown)}")
    for version, spec in version_specs.items():
        normalized_version = str(version).upper()
        if not isinstance(spec, dict):
            raise ValueError(f"version {version} configuration must be an object")
        selected = _version_api_shots(
            spec,
            all_shots=all_shot_ids,
            repo_root=repo_root,
        )
        unknown = set(selected) - set(all_shot_ids)
        if unknown:
            raise ValueError(f"unknown version shots: {sorted(unknown)}")
        if normalized_version != "A" and not set(selected) <= a_set:
            extra = sorted(set(selected) - a_set)
            raise ValueError(
                f"version {normalized_version} API shots must be a subset of A: {extra}"
            )
        rows = build_version_rows(
            shots,
            selected,
            width=width,
            height=height,
        )
        manifest_rows[normalized_version] = rows
        write_csv(output_root / f"video_{normalized_version}_plan.csv", rows)

    video_report = _prepare_video_tasks(
        manifest_rows=manifest_rows,
        total_shot_count=len(shots),
        output_root=output_root,
        profile=profile,
        paths=paths,
        force_regenerate=changed_shots,
    )
    mode = _profile_mode(profile=profile, paths=paths, video_report=video_report)
    output_names = {
        version: str(
            version_specs[version].get("output_name")
            or f"{profile.get('episode_title') or profile['episode_id']}_{version}_v5.mp4"
        )
        for version in manifest_rows
    }
    report = {
        "schema_version": 1,
        "created_at": utc_now(),
        "mode": mode,
        "episode_id": str(profile["episode_id"]),
        "profile": str(paths["profile"]),
        "source_root": str(source_root) if source_root is not None else "",
        "output_root": str(output_root),
        "contract": contract,
        "approved_keyframes": str(approved_path),
        "generation_manifest": str(generation_path),
        "keyframes_reused": len(keyframe_ledger),
        "video_tasks": video_report["versions"],
        "identity_state": video_report["identity_state"],
        "generate_manifest": video_report["generate_manifest"],
        "missing_video_count": video_report["missing_count"],
        "review_required_video_count": video_report["review_required_count"],
        "video_ledger": video_report["ledger"],
        "changed_shots": sorted(changed_shots),
        "version_manifests": {
            version: str(output_root / f"video_{version}_plan.csv")
            for version in manifest_rows
        },
        "output_names": output_names,
    }
    write_json(output_root / "_v5_plan.json", report)
    return report


def _write_shots(path: Path, shots: Sequence[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(shots[0]))
        writer.writeheader()
        writer.writerows(shots)


def _load_plan(profile_path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    profile = load_profile(profile_path)
    paths = _resolve_profile_paths(profile)
    plan_path = paths["output_root"] / "_v5_plan.json"
    if not plan_path.is_file():
        report = prepare_workspace(profile_path)
        return profile, report
    return profile, read_json(plan_path)


def _run(
    command: list[str],
    *,
    cwd: Path,
    allowed_returncodes: set[int] | None = None,
) -> None:
    print("+ " + subprocess.list2cmdline(command), flush=True)
    completed = subprocess.run(command, cwd=cwd)
    allowed = allowed_returncodes or {0}
    if completed.returncode not in allowed:
        raise RuntimeError(
            f"command failed with exit code {completed.returncode}: "
            + subprocess.list2cmdline(command)
        )


def run_videos(profile_path: Path, *, dry_run: bool = False) -> dict[str, Any]:
    profile, plan = _load_plan(profile_path)
    paths = _resolve_profile_paths(profile)
    output_root = paths["output_root"]
    missing = int(plan.get("missing_video_count") or 0)
    review_required = int(plan.get("review_required_video_count") or 0)
    if missing == 0:
        return {
            "status": "review_required" if review_required else "complete",
            "generated": 0,
            "review_required": review_required,
        }
    videos = profile.get("videos") or {}
    command = [
        sys.executable,
        str(paths["repo_root"] / "scripts" / "generate_videos.py"),
        "--provider",
        str(videos.get("provider") or "new-api-muse"),
        "--manifest",
        str(output_root / "video_A_generate.csv"),
        "--output-dir",
        str(output_root / "video_api" / "A"),
        "--state-file",
        str(output_root / "video_api" / "A" / "_video_state.json"),
        "--approved-keyframes",
        str(plan["approved_keyframes"]),
        "--max-concurrent",
        str(int(videos.get("max_concurrent") or 1)),
        "--poll-interval",
        str(float(videos.get("poll_interval") or 60)),
        "--min-submit-interval",
        str(float(videos.get("min_submit_interval") or 15)),
    ]
    if videos.get("base_url"):
        command.extend(["--base-url", str(videos["base_url"])])
    if dry_run:
        command.append("--dry-run")
    _run(command, cwd=paths["repo_root"])
    updated = prepare_workspace(profile_path)
    return {
        "status": (
            "review_required"
            if updated["review_required_video_count"]
            else "generated"
        ),
        "generated": missing,
        "review_required": updated["review_required_video_count"],
        "remaining_missing": updated["missing_video_count"],
        "dry_run": dry_run,
    }


def run_audit(profile_path: Path) -> dict[str, Any]:
    profile, plan = _load_plan(profile_path)
    paths = _resolve_profile_paths(profile)
    output_root = paths["output_root"]
    clip_dir = output_root / "video_api" / "A"
    audit_report_path = clip_dir / "_video_pool_audit.json"
    videos = profile.get("videos") or {}
    command = [
        sys.executable,
        str(paths["repo_root"] / "scripts" / "audit_v4_video_pool.py"),
        "--root",
        str(output_root),
        "--manifest",
        str(plan["version_manifests"]["A"]),
        "--clip-dir",
        str(clip_dir),
        "--approved-keyframes",
        str(plan["approved_keyframes"]),
        "--models-dir",
        str(paths["repo_root"] / "tmp" / "identity_models"),
        "--output",
        str(audit_report_path),
    ]
    scene_casts = output_root / "scene_casts.json"
    if scene_casts.is_file():
        command.extend(["--scene-casts", str(scene_casts)])
    identity_manifest = output_root / "identity" / "identity_manifest.json"
    if identity_manifest.is_file():
        command.extend(["--identity-manifest", str(identity_manifest)])
    style_model_dir = videos.get("style_model_dir")
    if style_model_dir:
        style_path = resolve_path(str(style_model_dir), paths["repo_root"])
        if not style_path.is_dir():
            raise FileNotFoundError(f"style model directory is missing: {style_path}")
        command.extend(
            [
                "--style-model-dir",
                str(style_path),
                "--review-frame-dir",
                str(clip_dir / "review_frames_quality"),
            ]
        )
    quality = videos.get("quality") or {}
    if not isinstance(quality, dict):
        raise ValueError("profile.videos.quality must be an object")
    if quality.get("min_motion_mean_diff") is not None:
        command.extend(
            [
                "--min-motion-mean-diff",
                str(float(quality["min_motion_mean_diff"])),
            ]
        )
    if quality.get("max_near_static_sec") is not None:
        command.extend(
            [
                "--max-near-static-sec",
                str(float(quality["max_near_static_sec"])),
            ]
        )
    allowed_static = quality.get("allow_static_shots") or []
    if not isinstance(allowed_static, list):
        raise ValueError(
            "profile.videos.quality.allow_static_shots must be a list"
        )
    for shot_id in allowed_static:
        command.extend(["--allow-static-shot", str(shot_id)])
    _run(
        command,
        cwd=paths["repo_root"],
        allowed_returncodes={0, 2},
    )
    if not audit_report_path.is_file():
        raise RuntimeError(
            f"video pool audit did not write a report: {audit_report_path}"
        )
    report = read_json(audit_report_path)
    receipt = evaluate_pool_audit(plan, report)
    receipt["audit_report"] = str(audit_report_path)
    receipt["audit_report_sha256"] = sha256(audit_report_path)
    receipt_path = quality_audit_receipt_path(plan)
    write_json(receipt_path, receipt)
    return {
        **receipt,
        "receipt": str(receipt_path),
    }


def _validate_video_state(plan: Mapping[str, Any]) -> None:
    state_path = Path(str(plan["identity_state"]))
    state = read_json(state_path)
    missing = []
    for version, counts in plan["video_tasks"].items():
        for shot_id in counts["missing"]:
            missing.append(f"{version}:{shot_id}")
    for shot_id, entry in state.items():
        if not _identity_ready(entry):
            missing.append(f"identity:{shot_id}")
    if missing:
        raise ValueError(
            "video generation or identity review is incomplete: "
            + ", ".join(sorted(missing)[:20])
        )


def run_assemble(profile_path: Path) -> dict[str, Any]:
    profile, plan = _load_plan(profile_path)
    paths = _resolve_profile_paths(profile)
    _validate_video_state(plan)
    require_quality_audit_receipt(plan)
    output_root = paths["output_root"]
    assembly = profile["assembly"]
    versions = sorted(plan["version_manifests"])
    results = {}
    for version in versions:
        output_path = output_root / "final" / plan["output_names"][version]
        command = [
            sys.executable,
            str(paths["repo_root"] / "scripts" / "assemble_video.py"),
            "--root",
            str(output_root),
            "--version",
            version,
            "--api-dir",
            str(output_root / "video_api" / "A"),
            "--video-manifest",
            str(output_root / f"video_{version}_plan.csv"),
            "--audio",
            str(paths["audio"]),
            "--subtitle",
            str(paths["subtitle"]),
            "--output",
            str(output_path),
            "--work-dir",
            str(output_root / "assembly" / version),
            "--fps",
            str(int(assembly.get("fps") or 30)),
            "--width",
            str(int(assembly.get("width") or 1920)),
            "--height",
            str(int(assembly.get("height") or 1080)),
            "--preset",
            str(assembly.get("preset") or "medium"),
            "--crf",
            str(int(assembly.get("crf") or 20)),
        ]
        _run(command, cwd=paths["repo_root"])
        results[version] = str(output_path)
    return {"status": "assembled", "outputs": results}


def run_validate(profile_path: Path) -> dict[str, Any]:
    profile, plan = _load_plan(profile_path)
    paths = _resolve_profile_paths(profile)
    output_root = paths["output_root"]
    contract = plan["contract"]
    command = [
        sys.executable,
        str(paths["repo_root"] / "scripts" / "validate_final_outputs.py"),
        "--output-dir",
        str(output_root / "final"),
        "--assembly-root",
        str(output_root / "assembly"),
        "--versions",
        ",".join(sorted(plan["version_manifests"])),
        "--expected-frames",
        str(int(contract["frames"])),
        "--duration",
        str(float(contract["duration_sec"])),
        "--width",
        str(int(profile["assembly"].get("width") or 1920)),
        "--height",
        str(int(profile["assembly"].get("height") or 1080)),
        "--fps",
        str(int(contract["fps"])),
        "--report",
        str(output_root / "assembly" / "_final_validation.json"),
    ]
    for version in sorted(plan["version_manifests"]):
        command.extend(
            [
                "--output-name",
                f"{version}={plan['output_names'][version]}",
                "--expected-api",
                f"{version}={plan['video_tasks'][version]['api_shots']}",
                "--expected-local",
                f"{version}={plan['video_tasks'][version]['local_shots']}",
            ]
        )
    _run(command, cwd=paths["repo_root"])
    return read_json(output_root / "assembly" / "_final_validation.json")


def inspect_profile(profile_path: Path) -> dict[str, Any]:
    profile = load_profile(profile_path)
    paths = _resolve_profile_paths(profile)
    shots_path = paths["shots_csv"]
    shots = read_csv(shots_path) if shots_path.is_file() else []
    contract = (
        summarize_shots(shots, fps=int(profile["assembly"].get("fps") or 30))
        if shots
        else {}
    )
    return {
        "profile": str(paths["profile"]),
        "episode_id": profile["episode_id"],
        "mode": "reuse-capable" if "source_root" in paths else "bootstrap",
        "paths": {key: str(value) for key, value in paths.items()},
        "contract": contract,
        "versions": sorted(str(version).upper() for version in profile["versions"]),
    }


def _probe_media(path: Path, ffprobe_path: str | Path) -> dict[str, Any]:
    completed = subprocess.run(
        [
            str(ffprobe_path),
            "-v",
            "error",
            "-show_entries",
            (
                "format=duration,size:"
                "stream=codec_type,codec_name,width,height,r_frame_rate,nb_frames"
            ),
            "-of",
            "json",
            str(path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode:
        raise RuntimeError(
            f"ffprobe failed for {path}: {completed.stderr[-4000:]}"
        )
    document = json.loads(completed.stdout)
    streams = document.get("streams") or []
    video = next(
        (stream for stream in streams if stream.get("codec_type") == "video"),
        None,
    )
    audio = next(
        (stream for stream in streams if stream.get("codec_type") == "audio"),
        None,
    )
    if video is None:
        raise ValueError(f"media has no video stream: {path}")
    numerator, denominator = str(video.get("r_frame_rate") or "0/1").split(
        "/",
        1,
    )
    fps = float(numerator) / float(denominator)
    return {
        "duration_sec": round(float(document["format"]["duration"]), 6),
        "bytes": int(document["format"]["size"]),
        "frames": int(video["nb_frames"]),
        "width": int(video["width"]),
        "height": int(video["height"]),
        "fps": round(fps, 6),
        "video_codec": str(video.get("codec_name") or "").lower(),
        "audio_codec": str((audio or {}).get("codec_name") or "").lower(),
    }


def verify_golden_master(
    manifest_path: Path,
    *,
    repo_root: Path | None = None,
    ffprobe_path: str | Path | None = None,
    duration_tolerance: float = 0.05,
) -> dict[str, Any]:
    manifest_path = manifest_path.expanduser().resolve(strict=False)
    document = read_json(manifest_path)
    if document.get("schema_version") != 1:
        raise ValueError("golden master manifest schema_version must be 1")
    if document.get("status") != "operator_approved_golden":
        raise ValueError(
            "golden master status must be operator_approved_golden"
        )
    episode_id = str(document.get("episode_id") or "").strip()
    if not episode_id:
        raise ValueError("golden master episode_id must be nonempty")
    selection = document.get("selection")
    if not isinstance(selection, dict):
        raise ValueError("golden master selection must be an object")
    if not str(selection.get("selected_by") or "").strip():
        raise ValueError("golden master selected_by must be nonempty")
    if not str(selection.get("reason") or "").strip():
        raise ValueError("golden master selection reason must be nonempty")

    program = document.get("program")
    versions = document.get("versions")
    if not isinstance(program, dict):
        raise ValueError("golden master program must be an object")
    if not isinstance(versions, dict) or not versions:
        raise ValueError("golden master versions must be a nonempty object")
    required_program = {
        "duration_sec",
        "frames",
        "width",
        "height",
        "fps",
        "video_codec",
        "audio_codec",
    }
    missing_program = sorted(required_program - set(program))
    if missing_program:
        raise ValueError(
            f"golden master program is missing fields: {missing_program}"
        )

    root = (repo_root or Path.cwd()).expanduser().resolve(strict=False)
    if ffprobe_path is None:
        ffprobe_path = shutil.which("ffprobe")
        if ffprobe_path is None:
            try:
                import imageio_ffmpeg

                ffprobe_path = imageio_ffmpeg.get_ffprobe_exe()
            except (ImportError, AttributeError, RuntimeError):
                ffprobe_path = None
    if not ffprobe_path:
        raise FileNotFoundError(
            "ffprobe is required to verify a golden master"
        )
    ffprobe = Path(str(ffprobe_path)).expanduser()
    if not ffprobe.is_file():
        raise FileNotFoundError(f"ffprobe executable is missing: {ffprobe}")

    issues: list[str] = []
    verified: dict[str, dict[str, Any]] = {}
    for raw_version, entry in sorted(versions.items()):
        version = str(raw_version).upper()
        if not isinstance(entry, dict):
            raise ValueError(
                f"golden master version {version} must be an object"
            )
        raw_path = str(entry.get("path") or "").strip()
        if not raw_path:
            raise ValueError(
                f"golden master version {version} path must be nonempty"
            )
        path = Path(raw_path).expanduser()
        if not path.is_absolute():
            path = root / path
        path = path.resolve(strict=False)
        if not path.is_file():
            raise FileNotFoundError(
                f"golden master version {version} is missing: {path}"
            )
        actual_bytes = path.stat().st_size
        expected_bytes = int(entry.get("bytes") or -1)
        if actual_bytes != expected_bytes:
            issues.append(
                f"version {version} byte size changed: "
                f"{actual_bytes} != {expected_bytes}"
            )
        expected_sha = _validate_sha(
            entry.get("sha256"),
            f"golden master version {version}",
        )
        actual_sha = sha256(path)
        if actual_sha != expected_sha:
            issues.append(
                f"version {version} SHA-256 changed: "
                f"{actual_sha} != {expected_sha}"
            )
        media = _probe_media(path, ffprobe)
        for field in ("width", "height", "frames"):
            expected = int(program[field])
            actual = int(media[field])
            if actual != expected:
                issues.append(
                    f"version {version} {field} mismatch: {actual} != {expected}"
                )
        expected_fps = float(program["fps"])
        if abs(float(media["fps"]) - expected_fps) > 0.001:
            issues.append(
                f"version {version} fps mismatch: "
                f"{media['fps']} != {expected_fps}"
            )
        expected_duration = float(program["duration_sec"])
        if (
            abs(float(media["duration_sec"]) - expected_duration)
            > duration_tolerance
        ):
            issues.append(
                f"version {version} duration mismatch: "
                f"{media['duration_sec']} != {expected_duration}"
            )
        for field in ("video_codec", "audio_codec"):
            expected = str(program[field]).lower()
            actual = str(media[field]).lower()
            if actual != expected:
                issues.append(
                    f"version {version} {field} mismatch: "
                    f"{actual!r} != {expected!r}"
                )
        verified[version] = {
            "path": str(path),
            "sha256": actual_sha,
            **media,
        }
    if issues:
        raise ValueError("; ".join(issues))
    return {
        "status": "ready",
        "verified_at": utc_now(),
        "manifest": str(manifest_path),
        "manifest_sha256": sha256(manifest_path),
        "episode_id": episode_id,
        "selection": selection,
        "program": program,
        "versions": verified,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Cross-episode V5 production pipeline controller."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in (
        "inspect",
        "prepare",
        "videos",
        "audit",
        "assemble",
        "validate",
        "run",
    ):
        subparser = subparsers.add_parser(name)
        subparser.add_argument("--profile", type=Path, required=True)
        if name == "videos":
            subparser.add_argument("--dry-run", action="store_true")
    golden = subparsers.add_parser("verify-golden")
    golden.add_argument("--manifest", type=Path, required=True)
    golden.add_argument("--repo-root", type=Path, default=Path.cwd())
    golden.add_argument("--ffprobe")
    golden.add_argument("--output", type=Path)
    golden.add_argument("--duration-tolerance", type=float, default=0.05)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "inspect":
            report = inspect_profile(args.profile)
        elif args.command == "prepare":
            report = prepare_workspace(args.profile)
        elif args.command == "videos":
            report = run_videos(args.profile, dry_run=args.dry_run)
        elif args.command == "audit":
            report = run_audit(args.profile)
        elif args.command == "assemble":
            report = run_assemble(args.profile)
        elif args.command == "validate":
            report = run_validate(args.profile)
        elif args.command == "run":
            steps = [("prepare", prepare_workspace(args.profile))]
            steps.append(("videos", run_videos(args.profile)))
            steps.append(("audit", run_audit(args.profile)))
            steps.append(("assemble", run_assemble(args.profile)))
            steps.append(("validate", run_validate(args.profile)))
            report = {"status": "complete", "steps": dict(steps)}
        elif args.command == "verify-golden":
            report = verify_golden_master(
                args.manifest,
                repo_root=args.repo_root,
                ffprobe_path=args.ffprobe,
                duration_tolerance=args.duration_tolerance,
            )
            if args.output:
                write_json(args.output, report)
        else:
            raise ValueError(f"unsupported command: {args.command}")
        print(json.dumps(report, ensure_ascii=False))
        return 0
    except Exception as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

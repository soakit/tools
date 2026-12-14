from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

import imageio_ffmpeg

LOCAL_MOTIONS = {"push", "pull", "left", "right", "up", "down", "still"}
V2_PIPELINE_VERSION = 2
V3_PIPELINE_VERSION = 3
V2_KEYFRAME_COUNT = 60
V2_SHOT_COUNT = 75
V2_FRAME_COUNT = 13806
V2_DURATION_SEC = 460.18
V2_C_SHOTS = frozenset(
    {
        "609_s001",
        "609_s003",
        "609_s010",
        "609_s012",
        "609_s014",
        "609_s015",
        "609_s021",
        "609_s023",
        "609_s024",
        "609_s028",
        "609_s030",
        "609_s034",
        "609_s039",
        "609_s040",
        "609_s043",
        "609_s045",
        "609_s049",
        "609_s053",
        "609_s055",
        "609_s057",
        "609_s058",
        "609_s060",
        "609_s063",
        "609_s072",
        "609_s075",
    }
)
V2_A_SHOTS = frozenset(f"609_s{index:03d}" for index in range(1, 76))
V2_B_SHOTS = frozenset(
    f"609_s{index:03d}"
    for index in (
        1,
        2,
        4,
        6,
        8,
        10,
        12,
        14,
        15,
        17,
        18,
        19,
        20,
        21,
        22,
        23,
        25,
        27,
        28,
        30,
        33,
        34,
        36,
        38,
        40,
        42,
        43,
        45,
        49,
        50,
        53,
        55,
        57,
        58,
        60,
        63,
        64,
        67,
        69,
        72,
        74,
        75,
    )
)
V2_VERSION_SHOTS = {
    "A": V2_A_SHOTS,
    "B": V2_B_SHOTS,
    "C": V2_C_SHOTS,
}
V2_EXPECTED_COUNTS = {"A": (75, 0), "B": (42, 33), "C": (25, 50)}
# Providers round 5s/10s media independently of the narration timeline. Keep
# the allowance well below a frozen half-second while accepting small rounding.
API_CLIP_DURATION_TOLERANCE_SEC = 0.15
MAX_API_RETIME_SHORTFALL = 0.10
CONTINUITY_ANCHOR_FRAMES = 8
LOCAL_RENDER_CONTRACT_VERSION = 3
PILOT_EXPECTED_ROLES = {
    "18": frozenset({"zeng_xian"}),
    "45": frozenset({"yan_shifan", "lu_bing"}),
    "58": frozenset({"yan_song", "yan_shifan", "lu_bing", "chou_luan"}),
}
SHA256_PATTERN = re.compile(r"[0-9a-fA-F]{64}")
LOWERCASE_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
VERSIONED_GATED_ROOTS = frozenset({"609_quality_v4", "609_quality_v5"})
VERSIONED_APPROVAL_NAMES = frozenset(
    {
        "approved_keyframes_v3.json",
        "approved_keyframes_v4.json",
        "approved_keyframes_v5.json",
    }
)
VERSIONED_API_APPROVAL_NAMES = frozenset(
    {"approved_keyframes_v4.json", "approved_keyframes_v5.json"}
)
VERSIONED_MANIFEST_PATTERN = re.compile(
    r"_v(?:4|5)(?:_[^.]*)?\.csv$",
    re.IGNORECASE,
)
APPROVED_ASSET_EVIDENCE_FIELDS = (
    "cache_key",
    "asset_sha256",
    "cutout_sha256",
    "matte_sha256",
    "raw_sha256",
)


def is_versioned_gated_contract(
    *,
    root: Path,
    video_manifest: Path | None,
    approved_keyframes: Path | None,
) -> bool:
    return (
        root.name.casefold() in VERSIONED_GATED_ROOTS
        or (
            video_manifest is not None
            and VERSIONED_MANIFEST_PATTERN.search(video_manifest.name) is not None
        )
        or (
            approved_keyframes is not None
            and approved_keyframes.name.casefold() in VERSIONED_APPROVAL_NAMES
        )
    )


def is_versioned_api_contract(
    *,
    root: Path,
    video_manifest: Path | None,
    approved_keyframes: Path | None,
) -> bool:
    return (
        root.name.casefold() in VERSIONED_GATED_ROOTS
        or (
            video_manifest is not None
            and VERSIONED_MANIFEST_PATTERN.search(video_manifest.name) is not None
        )
        or (
            approved_keyframes is not None
            and approved_keyframes.name.casefold()
            in VERSIONED_API_APPROVAL_NAMES
        )
    )


def expected_approval_filename(keyframe_root: Path) -> str:
    if keyframe_root.name.casefold() == "609_quality_v5":
        return "approved_keyframes_v5.json"
    return "approved_keyframes_v3.json"


@dataclass(frozen=True)
class Shot:
    shot_id: str
    start_sec: float
    end_sec: float
    duration_sec: float
    asset: str
    local_motion: str


class _ApprovedKeyframeIndex(dict[str, dict[str, Any]]):
    def __init__(self) -> None:
        super().__init__()
        self._by_path: dict[str, dict[str, Any]] = {}
        self.identity_manifest_sha256 = ""
        self.composite_manifest_sha256 = ""
        self.generation_manifest_sha256 = ""
        self.qa_implementation_sha256 = ""

    @staticmethod
    def _path_key(value: str | os.PathLike[str]) -> str:
        return os.path.normcase(
            str(Path(value).expanduser().resolve(strict=False))
        )

    def add(self, scene: dict[str, Any]) -> None:
        name = str(scene["name"])
        path_key = self._path_key(str(scene["path"]))
        dict.__setitem__(self, name, scene)
        self._by_path[path_key] = scene

    def __getitem__(self, key: str) -> dict[str, Any]:
        if dict.__contains__(self, key):
            return dict.__getitem__(self, key)
        return self._by_path[self._path_key(key)]

    def get(
        self,
        key: str,
        default: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        try:
            return self[key]
        except (KeyError, OSError, TypeError, ValueError):
            return default

    def __contains__(self, key: object) -> bool:
        if dict.__contains__(self, key):
            return True
        if not isinstance(key, (str, os.PathLike)):
            return False
        try:
            return self._path_key(key) in self._by_path
        except (OSError, TypeError, ValueError):
            return False


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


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


def _validate_approved_asset_hashes(
    value: Any,
    *,
    scene_id: str,
) -> None:
    if not isinstance(value, Mapping):
        raise ValueError(
            f"approved keyframe {scene_id} has no asset_hashes mapping"
        )
    if not value:
        raise ValueError(
            f"approved keyframe {scene_id} asset_hashes mapping must be nonempty"
        )
    for raw_role_id, raw_evidence in value.items():
        role_id = str(raw_role_id).strip()
        if not role_id:
            raise ValueError(
                f"approved keyframe {scene_id} has an empty asset role"
            )
        if not isinstance(raw_evidence, Mapping):
            raise ValueError(
                f"approved keyframe {scene_id} asset evidence for {role_id} "
                "must be an object"
            )
        if not raw_evidence:
            raise ValueError(
                f"approved keyframe {scene_id} asset evidence for {role_id} "
                "must be nonempty"
            )
        fields = set(raw_evidence)
        expected_fields = set(APPROVED_ASSET_EVIDENCE_FIELDS)
        missing = sorted(expected_fields - fields)
        extra = sorted(str(field) for field in fields - expected_fields)
        if missing or extra:
            details = []
            if missing:
                details.append(f"missing={missing}")
            if extra:
                details.append(f"extra={extra}")
            raise ValueError(
                f"approved keyframe {scene_id} asset evidence fields for "
                f"{role_id} are invalid: {', '.join(details)}"
            )
        for field in APPROVED_ASSET_EVIDENCE_FIELDS:
            field_value = raw_evidence.get(field)
            if (
                not isinstance(field_value, str)
                or LOWERCASE_SHA256_PATTERN.fullmatch(field_value) is None
            ):
                raise ValueError(
                    f"approved keyframe {scene_id} asset {field} for {role_id} "
                    "must be a lowercase 64-hex string"
                )


def _validate_approved_scene_evidence(
    scene: Mapping[str, Any],
    index: int,
) -> None:
    scene_id = str(scene.get("scene_id") or "").strip()
    label = scene_id or f"scene {index}"
    if not scene_id:
        raise ValueError(f"approved keyframe scene {index} has no scene_id")
    if scene.get("status") != "approved":
        raise ValueError(f"approved keyframe {label} is not approved")
    for field in ("base_image", "plan", "composite_report"):
        value = scene.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"approved keyframe {label} has no {field}")
    for field in (
        "base_sha256",
        "plan_sha256",
        "composite_report_sha256",
    ):
        value = scene.get(field)
        if not isinstance(value, str) or SHA256_PATTERN.fullmatch(value) is None:
            raise ValueError(
                f"approved keyframe {label} has an invalid {field}"
            )
    if "asset_hashes" not in scene:
        raise ValueError(f"approved keyframe {label} has no asset_hashes")
    _validate_approved_asset_hashes(
        scene.get("asset_hashes"),
        scene_id=label,
    )
    keyframe_sha256 = scene.get("keyframe_sha256")
    if keyframe_sha256 is not None and (
        not isinstance(keyframe_sha256, str)
        or SHA256_PATTERN.fullmatch(keyframe_sha256) is None
        or keyframe_sha256.lower()
        != str(scene.get("sha256") or "").lower()
    ):
        raise ValueError(
            f"approved keyframe {label} has inconsistent keyframe_sha256"
        )


def _validate_approved_scene_v3(
    scene: Mapping[str, Any],
    index: int,
    *,
    provenance: Mapping[str, Any],
    blank_reference_allowed: bool,
) -> None:
    scene_id = str(scene.get("scene_id") or "").strip()
    label = scene_id or f"scene {index}"
    if not scene_id:
        raise ValueError(f"approved keyframe scene {index} has no scene_id")
    if scene.get("status") != "approved":
        raise ValueError(f"approved keyframe {label} is not approved")
    for field in ("name", "path"):
        value = scene.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"approved keyframe {label} has no {field}")
    for field in ("sha256", "prompt_sha256"):
        value = scene.get(field)
        if not isinstance(value, str) or SHA256_PATTERN.fullmatch(value) is None:
            raise ValueError(
                f"approved keyframe {label} has an invalid {field}"
            )
    reference_sha256 = scene.get("reference_sha256")
    if not isinstance(reference_sha256, str) or (
        reference_sha256
        and SHA256_PATTERN.fullmatch(reference_sha256) is None
    ):
        raise ValueError(
            f"approved keyframe {label} has an invalid reference_sha256"
        )
    if not reference_sha256 and not blank_reference_allowed:
        raise ValueError(
            f"approved keyframe {label} has an invalid reference_sha256"
        )
    expected_reference_sha256 = str(
        provenance.get("reference_sha256") or ""
    )
    if reference_sha256.lower() != expected_reference_sha256.lower():
        raise ValueError(
            f"approved keyframe {label} reference_sha256 does not match "
            "the generation manifest"
        )


def _load_v3_approval_provenance(
    approved_path: Path,
    claimed_sha256: str,
) -> tuple[dict[str, dict[str, Any]], set[str]]:
    generation_path = approved_path.parent / "generation_manifest.json"
    if not generation_path.is_file():
        raise ValueError(
            f"approved keyframes generation manifest is missing: {generation_path}"
        )
    if _sha256(generation_path) != claimed_sha256:
        raise ValueError(
            "approved keyframes generation manifest SHA-256 mismatch"
        )
    try:
        generation = json.loads(generation_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(
            f"invalid generation manifest {generation_path}: {error}"
        ) from error
    generation_scenes = (
        generation.get("scenes") if isinstance(generation, dict) else None
    )
    if (
        not isinstance(generation_scenes, list)
        or len(generation_scenes) != V2_KEYFRAME_COUNT
    ):
        raise ValueError(
            f"generation manifest must contain exactly {V2_KEYFRAME_COUNT} scenes"
        )
    provenance_by_scene: dict[str, dict[str, Any]] = {}
    for entry in generation_scenes:
        if not isinstance(entry, dict):
            raise ValueError("generation manifest scene is not an object")
        scene_id = str(entry.get("scene_id") or "").strip()
        if not scene_id or scene_id in provenance_by_scene:
            raise ValueError(
                "generation manifest scene ids must be unique and nonempty"
            )
        provenance_by_scene[scene_id] = entry

    root = approved_path.parents[2]
    cast_path = root / "scene_casts.json"
    if not cast_path.is_file():
        raise ValueError(f"approved keyframes scene cast is missing: {cast_path}")
    try:
        scene_casts = json.loads(cast_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"invalid scene cast {cast_path}: {error}") from error
    cast_scenes = scene_casts.get("scenes") if isinstance(scene_casts, dict) else None
    if not isinstance(cast_scenes, list):
        raise ValueError(f"scene cast must contain a scenes list: {cast_path}")
    no_reference_scene_ids = {
        str(scene.get("scene_id") or "").strip()
        for scene in cast_scenes
        if isinstance(scene, dict)
        and scene.get("members") == []
        and scene.get("identity_visibility") == "hidden"
    }
    return provenance_by_scene, no_reference_scene_ids


def load_approved_keyframes(path: Path) -> dict[str, dict[str, Any]]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"invalid approved keyframes {path}: {error}") from error
    if not isinstance(document, dict):
        raise ValueError(f"approved keyframes must be an object: {path}")
    schema_version = document.get("schema_version")
    if schema_version not in {2, 3}:
        raise ValueError("approved keyframes require schema_version 2 or 3")
    identity_hash = document.get("identity_manifest_sha256")
    if (
        not isinstance(identity_hash, str)
        or SHA256_PATTERN.fullmatch(identity_hash) is None
    ):
        raise ValueError("approved keyframes has an invalid identity manifest SHA-256")
    if schema_version == 2:
        composite_hash = document.get("composite_manifest_sha256")
        if (
            not isinstance(composite_hash, str)
            or SHA256_PATTERN.fullmatch(composite_hash) is None
        ):
            raise ValueError(
                "approved keyframes has an invalid composite manifest SHA-256"
            )
        generation_hash = ""
        qa_implementation_hash = ""
    else:
        generation_hash = document.get("generation_manifest_sha256")
        if (
            not isinstance(generation_hash, str)
            or SHA256_PATTERN.fullmatch(generation_hash) is None
        ):
            raise ValueError(
                "approved keyframes has an invalid generation manifest SHA-256"
            )
        qa_hash = document.get("qa_implementation_sha256")
        if (
            not isinstance(qa_hash, str)
            or SHA256_PATTERN.fullmatch(qa_hash) is None
        ):
            raise ValueError(
                "approved keyframes has an invalid QA implementation SHA-256"
            )
        composite_hash = ""
        qa_implementation_hash = qa_hash.lower()
    scenes = document.get("scenes")
    if not isinstance(scenes, list) or len(scenes) != V2_KEYFRAME_COUNT:
        raise ValueError(
            f"approved keyframes must contain exactly {V2_KEYFRAME_COUNT} scenes"
        )

    provenance_by_scene: dict[str, dict[str, Any]] = {}
    no_reference_scene_ids: set[str] = set()
    if schema_version == 3:
        provenance_by_scene, no_reference_scene_ids = (
            _load_v3_approval_provenance(path, generation_hash)
        )

    approved = _ApprovedKeyframeIndex()
    scene_ids: set[str] = set()
    names: set[str] = set()
    paths: set[str] = set()
    keyframe_hashes: set[str] = set()
    for index, raw_scene in enumerate(scenes, 1):
        if not isinstance(raw_scene, dict):
            raise ValueError(f"approved keyframe scene {index} is not an object")
        if schema_version == 2:
            _validate_approved_scene_evidence(raw_scene, index)
        else:
            scene_id = str(raw_scene.get("scene_id") or "").strip()
            provenance = provenance_by_scene.get(scene_id)
            if provenance is None:
                raise ValueError(
                    f"approved keyframe {scene_id or index} is missing from "
                    "the generation manifest"
                )
            _validate_approved_scene_v3(
                raw_scene,
                index,
                provenance=provenance,
                blank_reference_allowed=scene_id in no_reference_scene_ids,
            )
        scene_id = str(raw_scene.get("scene_id") or "").strip()
        name = str(raw_scene.get("name") or "").strip()
        raw_path = str(raw_scene.get("path") or "").strip()
        approved_hash = str(raw_scene.get("sha256") or "").strip().lower()
        if not scene_id or not name or not raw_path:
            raise ValueError(f"approved keyframe scene {index} is missing required fields")
        if not re.fullmatch(r"[0-9a-f]{64}", approved_hash):
            raise ValueError(f"approved keyframe {name} has an invalid SHA-256")

        scene_path = Path(raw_path).expanduser()
        if not scene_path.is_absolute() and not scene_path.is_file():
            relative_to_manifest = path.parent / scene_path
            if relative_to_manifest.is_file():
                scene_path = relative_to_manifest
        scene_path = scene_path.resolve(strict=False)
        if not scene_path.is_file():
            raise ValueError(f"approved keyframe file is missing: {scene_path}")
        if _sha256(scene_path).lower() != approved_hash:
            raise ValueError(f"approved keyframe SHA-256 mismatch: {name}")
        if approved_hash in keyframe_hashes:
            raise ValueError(
                f"duplicate approved keyframe SHA-256: {approved_hash}"
            )

        path_key = _ApprovedKeyframeIndex._path_key(scene_path)
        if scene_id in scene_ids:
            raise ValueError(f"duplicate approved keyframe scene id: {scene_id}")
        if name in names:
            raise ValueError(f"duplicate approved keyframe name: {name}")
        if path_key in paths:
            raise ValueError(f"duplicate approved keyframe path: {scene_path}")
        scene_ids.add(scene_id)
        names.add(name)
        paths.add(path_key)
        keyframe_hashes.add(approved_hash)
        approved.add(
            {
                **raw_scene,
                "scene_id": scene_id,
                "name": name,
                "path": str(scene_path),
                "sha256": approved_hash,
                "status": "approved",
            }
        )
    approved.identity_manifest_sha256 = identity_hash.lower()
    approved.composite_manifest_sha256 = composite_hash.lower()
    approved.generation_manifest_sha256 = generation_hash.lower()
    approved.qa_implementation_sha256 = qa_implementation_hash
    return approved


def validate_video_identity_state(
    path: Path,
    expected_names: set[str],
    *,
    pilot_roles_by_task: Mapping[str, frozenset[str]] | None = None,
    allow_superset: bool = False,
    clip_dir: Path | None = None,
) -> dict[str, Any]:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"invalid video identity state {path}: {error}") from error
    if not isinstance(state, dict):
        raise ValueError(f"invalid video identity state structure: {path}")
    expected = set(expected_names)
    present = set(state)
    missing = sorted(expected - present)
    extra = sorted(present - expected)
    if missing or (extra and not allow_superset):
        raise ValueError(
            "video identity state task set mismatch: "
            f"missing={missing}, extra={extra}"
        )

    for name in sorted(expected):
        entry = state.get(name)
        if not isinstance(entry, dict):
            raise ValueError(f"video identity state for {name} is not an object")
        if entry.get("task") != name:
            raise ValueError(f"video identity state task set has a mismatched task: {name}")
        if entry.get("status") != "done":
            raise ValueError(
                f"video identity state for {name} is not done: {entry.get('status')}"
            )
        identity = entry.get("identity_qa")
        if (
            not isinstance(identity, dict)
            or identity.get("status") != "approved"
            or identity.get("issues")
        ):
            raise ValueError(f"video identity state for {name} is not identity-approved")
        if clip_dir is not None:
            clip = clip_dir / f"{name}.mp4"
            if not clip.is_file():
                raise ValueError(
                    f"video clip for identity-approved task is missing: {clip}"
                )
            declared_sha256 = str(
                entry.get("downloaded_sha256") or ""
            ).lower()
            if LOWERCASE_SHA256_PATTERN.fullmatch(declared_sha256) is None:
                raise ValueError(
                    f"video identity state for {name} lacks a lowercase "
                    "downloaded SHA-256"
                )
            actual_sha256 = _sha256(clip)
            if actual_sha256 != declared_sha256:
                raise ValueError(
                    f"video identity state SHA-256 mismatch for {name}: "
                    f"{declared_sha256} != {actual_sha256}"
                )
        if pilot_roles_by_task is not None and name in pilot_roles_by_task:
            expected_roles = pilot_roles_by_task[name]
            samples = identity.get("samples")
            if not isinstance(samples, list) or not samples:
                raise ValueError(
                    f"Pilot scene roles have no video samples for task {name}"
                )
            for sample_index, sample in enumerate(samples, 1):
                result = sample.get("result") if isinstance(sample, dict) else None
                if not isinstance(result, dict):
                    raise ValueError(
                        f"Pilot scene roles sample {sample_index} is invalid for "
                        f"video task {name}"
                    )
                if result.get("status") != "approved" or result.get("issues"):
                    raise ValueError(
                        f"Pilot scene roles sample {sample_index} is not approved "
                        f"for video task {name}"
                    )
                expected_roles_payload = result.get("expected_roles")
                if not isinstance(expected_roles_payload, list):
                    raise ValueError(
                        f"Pilot scene roles sample {sample_index} is missing "
                        f"for video task {name}"
                    )
                declared_roles = {
                    str(role.get("role_id") or "")
                    for role in expected_roles_payload
                    if isinstance(role, dict)
                }
                if (
                    len(expected_roles_payload) != len(declared_roles)
                    or declared_roles != set(expected_roles)
                ):
                    raise ValueError(
                        f"Pilot scene roles changed for video task {name}"
                    )
                for field in ("sampled_roles", "approved_roles"):
                    role_ids = result.get(field)
                    if (
                        not isinstance(role_ids, list)
                        or any(not isinstance(role_id, str) for role_id in role_ids)
                        or len(set(role_ids)) != len(role_ids)
                        or set(role_ids) != set(expected_roles)
                    ):
                        raise ValueError(
                            f"Pilot scene roles sample {sample_index} has stale "
                            f"{field} for video task {name}"
                        )

    return {
        "status": "approved",
        "count": len(expected),
        "tasks": sorted(expected),
    }


def read_state(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"shots": {}, "completed": 0}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"invalid assembly state {path}: {error}") from error
    if not isinstance(state, dict) or not isinstance(state.get("shots"), dict):
        raise ValueError(f"invalid assembly state structure: {path}")
    return state


def load_shots(path: Path) -> list[Shot]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {
            "shot_id",
            "start_sec",
            "end_sec",
            "duration_sec",
            "asset",
            "local_motion",
        }
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"shot manifest missing columns: {', '.join(sorted(missing))}")
        shots: list[Shot] = []
        for line_number, row in enumerate(reader, 2):
            try:
                start = float(row["start_sec"])
                end = float(row["end_sec"])
                duration = float(row["duration_sec"])
            except (TypeError, ValueError) as error:
                raise ValueError(f"invalid time value at row {line_number}") from error
            shot_id = (row.get("shot_id") or "").strip()
            asset = (row.get("asset") or "").strip()
            motion = (row.get("local_motion") or "").strip()
            if not shot_id or not asset or not motion:
                raise ValueError(f"empty required value at row {line_number}")
            if end <= start:
                raise ValueError(f"non-positive shot duration at row {line_number}")
            if motion not in LOCAL_MOTIONS:
                raise ValueError(f"unsupported local motion {motion!r} at row {line_number}")
            shots.append(
                Shot(
                    shot_id=shot_id,
                    start_sec=start,
                    end_sec=end,
                    duration_sec=duration,
                    asset=asset,
                    local_motion=motion,
                )
            )
    if not shots:
        raise ValueError(f"no shots found in {path}")
    if abs(shots[0].start_sec) > 0.001:
        raise ValueError("shot timeline must start at 0")
    for previous, current in zip(shots, shots[1:]):
        if abs(previous.end_sec - current.start_sec) > 0.001:
            raise ValueError(
                f"shot gap from {previous.shot_id} to {current.shot_id}: "
                f"{previous.end_sec} -> {current.start_sec}"
            )
    return shots


def load_selected_api_shots(path: Path) -> set[str]:
    return set(load_api_task_references(path))


def load_api_task_references(
    path: Path,
    *,
    allow_empty: bool = False,
) -> dict[str, Path]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = {"name", "ref_image"} - set(reader.fieldnames or [])
        if missing:
            raise ValueError(
                f"video manifest {path} missing columns: "
                + ", ".join(sorted(missing))
            )
        rows = list(reader)
    if not rows and not allow_empty:
        raise ValueError(f"video manifest {path} has empty or missing names")
    names = [(row.get("name") or "").strip() for row in rows]
    if any(not name for name in names):
        raise ValueError(f"video manifest {path} has empty or missing names")
    if len(set(names)) != len(names):
        raise ValueError(f"video manifest {path} contains duplicate shot names")
    references: dict[str, Path] = {}
    for row, name in zip(rows, names, strict=True):
        raw_reference = (row.get("ref_image") or "").strip()
        if not raw_reference:
            raise ValueError(f"video manifest {path} has an empty reference for {name}")
        reference = Path(raw_reference).expanduser()
        if not reference.is_absolute():
            reference = path.parent / reference
        references[name] = reference.resolve(strict=False)
    return references


def load_api_source_offsets(api_dir: Path) -> dict[str, float]:
    provenance_path = api_dir / "_source_provenance.json"
    if not provenance_path.is_file():
        return {}
    try:
        document = json.loads(provenance_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(
            f"invalid aligned API provenance {provenance_path}: {error}"
        ) from error
    clips = document.get("clips") if isinstance(document, dict) else None
    if not isinstance(clips, list):
        raise ValueError(
            f"aligned API provenance has no clips list: {provenance_path}"
        )
    offsets: dict[str, float] = {}
    for entry in clips:
        if not isinstance(entry, dict):
            raise ValueError("aligned API provenance clip is not an object")
        shot_id = str(entry.get("target_shot") or "").strip()
        if not shot_id or shot_id in offsets:
            raise ValueError(
                "aligned API provenance target shots must be unique and nonempty"
            )
        try:
            offset = float(entry.get("source_offset_sec", 0.0))
        except (TypeError, ValueError) as error:
            raise ValueError(
                f"invalid source offset for aligned shot {shot_id}"
            ) from error
        if offset < 0:
            raise ValueError(
                f"negative source offset for aligned shot {shot_id}: {offset}"
            )
        offsets[shot_id] = offset
    return offsets


def resolve_api_dir(root: Path, version: str = "A", override: str | None = None) -> Path:
    source_version = override or "A"
    return root / "video_api" / source_version


def is_shared_a_pool(path: Path) -> bool:
    return path.name.casefold() in {"a", "a_aligned"}


def version_contract(version: str) -> tuple[int, int]:
    normalized = str(version).upper()
    try:
        return V2_EXPECTED_COUNTS[normalized]
    except KeyError as error:
        raise ValueError(f"unsupported assembly version: {version}") from error


def infer_assembly_version(video_manifest: Path, api_dir: Path) -> str:
    manifest_match = re.search(
        r"(?:^|_)video_([abc])(?:_|$)",
        video_manifest.stem.lower(),
    )
    if manifest_match:
        return manifest_match.group(1).upper()
    pool = api_dir.name.upper()
    if pool in V2_EXPECTED_COUNTS:
        return pool
    return "C"


def render_contract_sha256(
    item: Mapping[str, Any],
    width: int,
    height: int,
    fps: int,
) -> str:
    mode = str(item["mode"])
    frames = int(item["frames"])
    motion = str(item.get("local_motion") or "")
    filter_expression = (
        local_motion_filter(motion, frames, width, height, fps)
        if mode == "local"
        else f"api-cfr-{fps}:tpad-clone"
    )
    payload = {
        "contract_version": LOCAL_RENDER_CONTRACT_VERSION,
        "mode": mode,
        "frames": frames,
        "local_motion": motion,
        "width": width,
        "height": height,
        "fps": fps,
        "filter": filter_expression,
        "api_fit": item.get("api_fit"),
        "source_offset_sec": item.get("source_offset_sec", 0.0),
        "anchor_start": bool(item.get("anchor_start")),
        "anchor_end": bool(item.get("anchor_end")),
        "anchor_keyframe": (
            str(item["anchor_keyframe"])
            if item.get("anchor_keyframe") is not None
            else ""
        ),
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def validate_av_sync_evidence(evidence: Mapping[str, Any]) -> dict[str, Any]:
    try:
        video_start = float(evidence["video_start_sec"])
        audio_start = float(evidence["audio_start_sec"])
        video_duration = float(evidence["video_duration_sec"])
        audio_duration = float(evidence["audio_duration_sec"])
        fps = int(evidence["fps"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("A/V sync evidence is incomplete or invalid") from error
    if fps <= 0:
        raise ValueError("A/V sync fps must be positive")
    max_delta = 1.0 / fps + 1e-6
    start_delta = abs(video_start - audio_start)
    duration_delta = abs(video_duration - audio_duration)
    if start_delta > 1e-6:
        raise ValueError(
            f"A/V start drift exceeds tolerance: {start_delta:.6f}s"
        )
    if duration_delta > max_delta:
        raise ValueError(
            f"A/V duration drift exceeds one frame: {duration_delta:.6f}s"
        )
    return {
        "synchronized": True,
        "video_start_sec": video_start,
        "audio_start_sec": audio_start,
        "video_duration_sec": video_duration,
        "audio_duration_sec": audio_duration,
        "start_delta_sec": round(start_delta, 6),
        "duration_delta_sec": round(duration_delta, 6),
        "max_delta_sec": round(max_delta, 6),
        "fps": fps,
    }


def _asset_path(keyframe_dir: Path, asset: str) -> Path:
    value = Path(asset)
    if value.parts and value.parts[0] == keyframe_dir.name:
        return keyframe_dir.parent / value
    return keyframe_dir / value


def validate_v2_api_references(
    shots: list[Shot],
    task_references: Mapping[str, Path],
    approved: Mapping[str, dict[str, Any]],
    keyframe_dir: Path,
) -> dict[str, dict[str, Any]]:
    shots_by_id: dict[str, Shot] = {}
    for shot in shots:
        if shot.shot_id in shots_by_id:
            raise ValueError(f"duplicate shot id: {shot.shot_id}")
        shots_by_id[shot.shot_id] = shot

    selected = set(task_references)
    unknown = selected - set(shots_by_id)
    if unknown:
        raise ValueError(f"video manifest contains unknown API shots: {sorted(unknown)}")

    approved_by_task: dict[str, dict[str, Any]] = {}
    for task_name, raw_reference in task_references.items():
        shot = shots_by_id[task_name]
        expected_reference = _asset_path(keyframe_dir, shot.asset).resolve(
            strict=False
        )
        task_reference = raw_reference.resolve(strict=False)
        if os.path.normcase(str(task_reference)) != os.path.normcase(
            str(expected_reference)
        ):
            raise ValueError(
                f"video task {task_name} does not use its approved keyframe"
            )
        scene = approved.get(str(task_reference))
        if scene is None:
            raise ValueError(
                f"video task {task_name} does not use an approved keyframe"
            )
        approved_by_task[task_name] = scene
    return approved_by_task


def build_render_plan(
    shots: list[Shot],
    selected_api: set[str],
    api_dir: Path,
    keyframe_dir: Path,
    *,
    fps: int,
    source_offsets: Mapping[str, float] | None = None,
) -> list[dict[str, Any]]:
    if fps <= 0:
        raise ValueError("fps must be positive")
    shot_ids = {shot.shot_id for shot in shots}
    unknown = selected_api - shot_ids
    if unknown:
        raise ValueError(f"video manifest contains unknown API shots: {sorted(unknown)}")
    plan: list[dict[str, Any]] = []
    for shot in shots:
        start_frame = math.ceil(shot.start_sec * fps)
        end_frame = math.ceil(shot.end_sec * fps)
        frames = max(1, end_frame - start_frame)
        mode = "api" if shot.shot_id in selected_api else "local"
        source = (
            api_dir / f"{shot.shot_id}.mp4"
            if mode == "api"
            else _asset_path(keyframe_dir, shot.asset)
        )
        asset_source = _asset_path(keyframe_dir, shot.asset).resolve(strict=False)
        plan.append(
            {
                "shot_id": shot.shot_id,
                "mode": mode,
                "source": source,
                "asset_source": asset_source,
                "start_frame": start_frame,
                "end_frame": end_frame,
                "frames": frames,
                "duration_sec": frames / fps,
                "local_motion": shot.local_motion,
                "source_offset_sec": (
                    float((source_offsets or {}).get(shot.shot_id, 0.0))
                    if mode == "api"
                    else 0.0
                ),
            }
        )
    return plan


def validate_unique_api_sources(plan: list[dict[str, Any]]) -> None:
    names_by_hash: dict[str, list[str]] = {}
    hash_by_path: dict[Path, str] = {}
    for item in plan:
        if item.get("mode") != "api":
            continue
        source = Path(item["source"]).resolve(strict=False)
        digest = hash_by_path.get(source)
        if digest is None:
            digest = _sha256(source)
            hash_by_path[source] = digest
        names_by_hash.setdefault(digest, []).append(
            str(item["shot_id"])
        )
    for digest, names in names_by_hash.items():
        if len(names) > 1:
            raise ValueError(
                "duplicate API video SHA-256 across shots: "
                + ", ".join(sorted(names))
                + f" ({digest})"
            )


def annotate_continuity_anchors(
    plan: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    annotated = [dict(item) for item in plan]
    for item in annotated:
        item["anchor_start"] = False
        item["anchor_end"] = False
        item.pop("anchor_keyframe", None)
    transitions: list[dict[str, Any]] = []
    for current, following in zip(annotated, annotated[1:]):
        current_asset = Path(current["asset_source"]).resolve(strict=False)
        following_asset = Path(following["asset_source"]).resolve(strict=False)
        if os.path.normcase(str(current_asset)) != os.path.normcase(
            str(following_asset)
        ):
            continue
        if not current_asset.is_file():
            raise FileNotFoundError(
                f"continuity keyframe is missing: {current_asset}"
            )
        current["anchor_end"] = True
        current["anchor_keyframe"] = current_asset
        following["anchor_start"] = True
        following["anchor_keyframe"] = current_asset
        transitions.append(
            {
                "from_shot": str(current["shot_id"]),
                "to_shot": str(following["shot_id"]),
                "keyframe": str(current_asset),
                "keyframe_sha256": _sha256(current_asset),
                "frames": CONTINUITY_ANCHOR_FRAMES,
            }
        )
    return annotated, transitions


def timeline_sync_report(
    shots: list[Shot],
    plan: list[dict[str, Any]],
    *,
    fps: int,
) -> dict[str, Any]:
    if len(shots) != len(plan):
        raise ValueError("timeline sync requires one plan item per shot")
    errors: list[dict[str, Any]] = []
    for shot, item in zip(shots, plan, strict=True):
        expected_start = math.ceil(shot.start_sec * fps)
        actual_start = int(item["start_frame"])
        error_frames = abs(actual_start - expected_start)
        errors.append(
            {
                "shot_id": shot.shot_id,
                "expected_start_frame": expected_start,
                "actual_start_frame": actual_start,
                "error_frames": error_frames,
            }
        )
    expected_end = math.ceil(shots[-1].end_sec * fps)
    actual_end = int(plan[-1]["end_frame"])
    max_boundary_error = max(
        [item["error_frames"] for item in errors]
        + [abs(actual_end - expected_end)]
    )
    if max_boundary_error > 1:
        raise ValueError(
            f"timeline boundary drift exceeds one frame: {max_boundary_error}"
        )
    return {
        "shots": len(plan),
        "fps": fps,
        "max_boundary_error_frames": max_boundary_error,
        "expected_end_frame": expected_end,
        "actual_end_frame": actual_end,
        "shots_detail": errors,
    }


def fit_plan_to_api_durations(
    plan: list[dict[str, Any]],
    *,
    fps: int,
    media_probe: Callable[[Path], Mapping[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if fps <= 0:
        raise ValueError("fps must be positive")
    if media_probe is None:
        media_probe = probe_media
    fitted = [dict(item) for item in plan]
    reports: list[dict[str, Any]] = []
    media_by_source: dict[Path, Mapping[str, Any]] = {}
    start_frame = 0
    for item in fitted:
        frames = int(item["frames"])
        if frames <= 0:
            raise ValueError(
                f"timeline fitting produced a non-positive shot: "
                f"{item['shot_id']}"
            )
        item["start_frame"] = start_frame
        item["end_frame"] = start_frame + frames
        item["duration_sec"] = frames / fps
        start_frame += frames
        if item["mode"] != "api":
            continue
        source = Path(item["source"])
        if source not in media_by_source:
            media_by_source[source] = media_probe(source)
        raw_duration = media_by_source[source].get("format", {}).get("duration")
        try:
            source_duration = float(raw_duration)
        except (TypeError, ValueError) as error:
            raise ValueError(
                f"API clip {item['shot_id']} has unreadable media duration"
            ) from error
        streams = media_by_source[source].get("streams")
        if isinstance(streams, list):
            video_durations = []
            for stream in streams:
                if not isinstance(stream, Mapping):
                    continue
                if stream.get("codec_type") != "video":
                    continue
                try:
                    value = float(stream.get("duration"))
                except (TypeError, ValueError):
                    continue
                if value > 0:
                    video_durations.append(value)
            if video_durations:
                source_duration = min(
                    source_duration,
                    min(video_durations),
                )
        source_offset = float(item.get("source_offset_sec", 0.0))
        available_duration = source_duration - source_offset
        if available_duration <= 0:
            raise ValueError(
                f"API clip {item['shot_id']} source offset "
                f"{source_offset:.3f}s leaves no media"
            )
        target_duration = frames / fps
        if available_duration + 1e-6 >= target_duration:
            fit = {
                "retime_factor": 1.0,
                "trimmed_sec": round(
                    available_duration - target_duration,
                    6,
                ),
            }
        else:
            shortfall = (target_duration - available_duration) / target_duration
            if shortfall > MAX_API_RETIME_SHORTFALL + 1e-9:
                raise ValueError(
                    f"API clip {item['shot_id']} is too short and more than "
                    f"{MAX_API_RETIME_SHORTFALL:.0%} short: "
                    f"{available_duration:.3f}s < {target_duration:.3f}s"
                )
            fit = {
                "retime_factor": round(
                    available_duration / target_duration,
                    12,
                ),
                "trimmed_sec": 0.0,
                "added_frames": frames - math.floor(available_duration * fps),
            }
        item["api_fit"] = fit
        reports.append(
            {
                "shot_id": item["shot_id"],
                "source_duration_sec": source_duration,
                "source_offset_sec": source_offset,
                "available_duration_sec": round(available_duration, 6),
                "target_duration_sec": round(target_duration, 6),
                "frames": frames,
                **fit,
            }
        )
    return fitted, reports


def local_motion_filter(
    motion: str,
    frames: int,
    width: int,
    height: int,
    fps: int = 30,
) -> str:
    if motion not in LOCAL_MOTIONS:
        raise ValueError(f"unsupported local motion: {motion}")
    if frames <= 0 or width <= 0 or height <= 0 or fps <= 0:
        raise ValueError("frames, fps, and output dimensions must be positive")
    denominator = max(1, frames - 1)
    linear = f"min(max(on/{denominator},0),1)"
    progress = linear
    center_x = "(iw-iw/zoom)/2"
    center_y = "(ih-ih/zoom)/2"
    zoom = "1.06"
    x = center_x
    y = center_y
    if motion == "still":
        return (
            "loop=loop=-1:size=1:start=0,"
            f"fps={fps},trim=duration={frames / fps:.6f},"
            "setpts=PTS-STARTPTS,"
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},"
            "setsar=1,format=yuv420p"
        )
    if motion == "push":
        zoom = f"1+0.06*{progress}"
        x = f"(iw-iw/zoom)*(0.35+0.3*{progress})"
    elif motion == "pull":
        zoom = f"1.06-0.06*{progress}"
        x = f"(iw-iw/zoom)*(0.65-0.3*{progress})"
    elif motion == "left":
        x = f"(iw-iw/zoom)*(1-{progress})"
    elif motion == "right":
        x = f"(iw-iw/zoom)*{progress}"
    elif motion == "up":
        y = f"(ih-ih/zoom)*(1-{progress})"
    elif motion == "down":
        y = f"(ih-ih/zoom)*{progress}"

    overscan_width = max(width, math.ceil(width * 1.08 / 2) * 2)
    overscan_height = max(height, math.ceil(height * 1.08 / 2) * 2)
    return (
        f"scale={overscan_width}:{overscan_height}:force_original_aspect_ratio=increase,"
        f"crop={overscan_width}:{overscan_height},"
        f"zoompan=z='{zoom}':x='{x}':y='{y}':d={frames}:"
        f"s={width}x{height}:fps={fps},"
        "setsar=1,format=yuv420p"
    )




def probe_media(path: Path) -> dict[str, Any]:
    result = subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    output = result.stderr
    duration_match = re.search(
        r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", output
    )
    if not duration_match:
        raise RuntimeError(f"ffmpeg could not read media duration for {path}: {output[-4000:]}")
    hours, minutes, seconds = duration_match.groups()
    duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)

    streams: list[dict[str, Any]] = []
    video_pattern = re.compile(
        r"Stream #\d+:\d+(?:\[[^\]]+\])?(?:\([^)]+\))?: Video: "
        r"([^,\s]+).*?(\d{2,5})x(\d{2,5})"
    )
    for match in video_pattern.finditer(output):
        codec, width, height = match.groups()
        line_end = output.find("\n", match.start())
        line = output[match.start() : line_end if line_end >= 0 else None]
        fps_match = re.search(r"(\d+(?:\.\d+)?) fps", line)
        streams.append(
            {
                "codec_type": "video",
                "codec_name": codec,
                "width": int(width),
                "height": int(height),
                "fps": float(fps_match.group(1)) if fps_match else None,
            }
        )
    audio_pattern = re.compile(
        r"Stream #\d+:\d+(?:\[[^\]]+\])?(?:\([^)]+\))?: Audio: ([^,\s]+)"
    )
    for match in audio_pattern.finditer(output):
        streams.append({"codec_type": "audio", "codec_name": match.group(1)})
    if not streams:
        raise RuntimeError(f"ffmpeg found no media streams in {path}: {output[-4000:]}")
    try:
        timing_document = probe_stream_timings(path)
    except RuntimeError:
        timing_streams = []
    else:
        timing_streams = timing_document.get("streams")
        if not isinstance(timing_streams, list):
            timing_streams = []
    timing_by_type: dict[str, list[Mapping[str, Any]]] = {}
    for timing in timing_streams:
        if isinstance(timing, Mapping):
            timing_by_type.setdefault(
                str(timing.get("codec_type") or ""),
                [],
            ).append(timing)
    for stream in streams:
        candidates = timing_by_type.get(str(stream["codec_type"]), [])
        if not candidates:
            continue
        timing = candidates.pop(0)
        for field, caster in (
            ("duration", float),
            ("start_time", float),
            ("nb_frames", int),
        ):
            value = timing.get(field)
            if value in {None, ""}:
                continue
            try:
                stream[field] = caster(value)
            except (TypeError, ValueError):
                continue
    return {"streams": streams, "format": {"duration": duration}}


def probe_stream_timings(path: Path) -> dict[str, Any]:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("ffprobe is required for final A/V synchronization QA")
    result = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            (
                "format=start_time,duration:"
                "stream=index,codec_type,start_time,duration,nb_frames"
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
    if result.returncode != 0:
        raise RuntimeError(
            f"ffprobe could not read A/V timing for {path}: "
            f"{result.stderr[-4000:]}"
        )
    try:
        value = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"ffprobe returned invalid JSON for {path}") from error
    if not isinstance(value, dict):
        raise RuntimeError(f"ffprobe returned invalid timing data for {path}")
    return value


def _run_ffmpeg(command: list[str]) -> None:
    result = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode:
        raise RuntimeError(result.stderr[-8000:])


def _concat_line(path: Path) -> str:
    value = path.resolve().as_posix().replace("'", "'\\''")
    return f"file '{value}'\n"


def _subtitle_filter(path: Path) -> str:
    value = str(path.resolve()).replace("\\", "/")
    value = value.replace("'", "\\'").replace(":", "\\:")
    return f"subtitles=filename='{value}'"


def _render_shot_clip(
    item: dict[str, Any],
    output: Path,
    *,
    width: int,
    height: int,
    fps: int,
    preset: str,
    crf: int,
) -> None:
    frames = int(item["frames"])
    duration = frames / fps
    anchor_keyframe = item.get("anchor_keyframe")
    anchor_start = bool(item.get("anchor_start"))
    anchor_end = bool(item.get("anchor_end"))
    anchor_duration = CONTINUITY_ANCHOR_FRAMES / fps
    anchor_fade_duration = max(
        1,
        CONTINUITY_ANCHOR_FRAMES - 1,
    ) / fps
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    command = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    if item["mode"] == "api":
        source_offset = float(item.get("source_offset_sec", 0.0))
        command.extend(
            [
                "-ss",
                f"{source_offset:.6f}",
                "-t",
                f"{duration:.6f}",
                "-i",
                str(item["source"]),
            ]
        )
        retime_factor = float(item.get("api_fit", {}).get("retime_factor", 1.0))
        if retime_factor <= 0:
            raise ValueError(f"invalid retime factor for {item['shot_id']}")
        if abs(retime_factor - 1.0) > 1e-9:
            timing_filter = (
                f"setpts=PTS/{retime_factor:.12f},"
                f"fps={fps},"
                f"trim=duration={duration:.6f},"
                "setpts=PTS-STARTPTS,"
            )
        else:
            timing_filter = (
                f"trim=duration={duration:.6f},"
                "setpts=PTS-STARTPTS,"
                f"fps={fps},"
            )
        video_filter = (
            timing_filter
            +
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},"
            f"tpad=stop_mode=clone:stop_duration={1 / fps:.6f},"
            "setsar=1,format=yuv420p"
        )
    else:
        command.extend(["-i", str(item["source"])])
        video_filter = local_motion_filter(
            item["local_motion"], frames, width, height, fps
        )
    if (anchor_start or anchor_end) and anchor_keyframe is None:
        raise ValueError(f"{item['shot_id']} has an anchor without a keyframe")
    filter_option: list[str]
    if anchor_start or anchor_end:
        anchor_path = Path(str(anchor_keyframe))
        if not anchor_path.is_file():
            raise FileNotFoundError(
                f"continuity anchor keyframe is missing: {anchor_path}"
            )
        command.extend(["-loop", "1", "-i", str(anchor_path)])
        anchor_base = ",".join(
            [
                f"scale={width}:{height}:force_original_aspect_ratio=increase",
                f"crop={width}:{height}",
                f"fps={fps}",
                f"trim=duration={duration:.6f}",
                "setpts=PTS-STARTPTS",
                "format=rgba",
            ]
        )
        fade_out = (
            f"fade=t=out:st=0:d={anchor_fade_duration:.6f}:alpha=1"
        )
        fade_in = (
            "fade=t=in:st="
            f"{duration - anchor_duration:.6f}:"
            f"d={anchor_fade_duration:.6f}:alpha=1"
        )
        if anchor_start and anchor_end:
            filter_complex = (
                f"[0:v]{video_filter}[base];"
                f"[1:v]{anchor_base},split=2[anchor_in][anchor_out];"
                f"[anchor_in]{fade_out}[anchor_start];"
                f"[anchor_out]{fade_in}[anchor_end];"
                "[base][anchor_start]overlay=format=auto:shortest=0[started];"
                "[started][anchor_end]overlay=format=auto:shortest=0,"
                "format=yuv420p[video]"
            )
        else:
            fade_filter = fade_out if anchor_start else fade_in
            filter_complex = (
                f"[0:v]{video_filter}[base];"
                f"[1:v]{anchor_base},{fade_filter}[anchor];"
                "[base][anchor]overlay=format=auto:shortest=0,"
                "format=yuv420p[video]"
            )
        filter_option = ["-filter_complex", filter_complex, "-map", "[video]"]
    else:
        filter_option = ["-vf", video_filter]
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.{os.getpid()}.part.mp4")
    command.extend(
        [
            *filter_option,
            "-an",
            "-frames:v",
            str(frames),
            "-c:v",
            "libx264",
            "-preset",
            preset,
            "-crf",
            str(crf),
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps),
            "-movflags",
            "+faststart",
            str(temporary),
        ]
    )
    try:
        _run_ffmpeg(command)
        if not temporary.is_file() or temporary.stat().st_size < 1024:
            raise RuntimeError(f"rendered clip is missing or too small: {temporary}")
        os.replace(temporary, output)
    finally:
        if temporary.exists():
            temporary.unlink()


def _preflight(
    plan: list[dict[str, Any]],
    audio_path: Path,
    subtitle_path: Path,
    fps: int,
) -> dict[str, Any]:
    missing_sources = [
        str(item["source"])
        for item in plan
        if not Path(item["source"]).is_file()
    ]
    if missing_sources:
        shown = "\n".join(missing_sources[:20])
        suffix = "" if len(missing_sources) <= 20 else f"\n... {len(missing_sources) - 20} more"
        raise FileNotFoundError(f"missing assembly sources:\n{shown}{suffix}")
    if not audio_path.is_file():
        raise FileNotFoundError(audio_path)
    if not subtitle_path.is_file():
        raise FileNotFoundError(subtitle_path)
    for item in plan:
        if item["mode"] != "api":
            continue
        source = Path(item["source"])
        media = probe_media(source)
        raw_duration = media.get("format", {}).get("duration")
        try:
            duration = float(raw_duration)
        except (TypeError, ValueError) as error:
            raise ValueError(
                f"API clip {item['shot_id']} has unreadable media duration: {source}"
            ) from error
        required = float(item["duration_sec"])
        available = duration - float(item.get("source_offset_sec", 0.0))
        maximum_required = available * (1 + MAX_API_RETIME_SHORTFALL)
        if required > maximum_required + 1e-9:
            raise ValueError(
                f"API clip {item['shot_id']} is too short: "
                f"{available:.3f}s cannot fill {required:.3f}s "
                f"(more than {MAX_API_RETIME_SHORTFALL:.0%})"
            )
    return {
        "api": sum(item["mode"] == "api" for item in plan),
        "local": sum(item["mode"] == "local" for item in plan),
        "frames": sum(item["frames"] for item in plan),
        "duration_sec": round(sum(item["frames"] for item in plan) / fps, 3),
    }


def validate_v2_audio_duration(path: Path) -> float:
    if not path.is_file():
        raise ValueError(f"v2 assembly narration WAV is missing: {path}")
    media = probe_media(path)
    raw_duration = media.get("format", {}).get("duration")
    try:
        duration = float(raw_duration)
    except (TypeError, ValueError) as error:
        raise ValueError(
            f"v2 assembly could not read narration duration: {path}"
        ) from error
    if abs(duration - V2_DURATION_SEC) > 0.05:
        raise ValueError(
            "v2 assembly requires the existing 460.18s WAV, "
            f"found {duration:.3f}s"
        )
    return duration


def _input_evidence(paths: dict[str, Path]) -> dict[str, dict[str, str]]:
    evidence: dict[str, dict[str, str]] = {}
    for name, path in paths.items():
        resolved = path.expanduser().resolve(strict=False)
        if not resolved.is_file():
            raise FileNotFoundError(f"missing assembly input evidence: {resolved}")
        evidence[name] = {
            "path": str(resolved),
            "sha256": _sha256(resolved),
        }
    return evidence


def validate_assembly_evidence(root: Path, version: str) -> dict[str, Any]:
    normalized_version = version.upper()
    expected_counts = V2_EXPECTED_COUNTS.get(normalized_version)
    if expected_counts is None:
        raise ValueError(f"assembly evidence has no v2 contract for version {version}")
    report_path = root / "assembly" / normalized_version / "_assembly_report.json"
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"assembly evidence report is invalid: {error}") from error
    if not isinstance(report, dict):
        raise ValueError(f"assembly evidence report is not an object: {report_path}")

    def require(condition: bool, message: str) -> None:
        if not condition:
            raise ValueError(f"assembly evidence mismatch: {message}")

    pipeline_version = report.get("pipeline_version")
    require(
        pipeline_version in {V2_PIPELINE_VERSION, V3_PIPELINE_VERSION},
        "pipeline version",
    )
    require(report.get("status") == "complete", "status")
    require(report.get("frames") == V2_FRAME_COUNT, "frame count")
    expected_api, expected_local = expected_counts
    require(report.get("api_clips") == expected_api, "API clip count")
    require(report.get("local_clips") == expected_local, "local clip count")
    expected_duration = report.get("expected_duration_sec")
    require(
        isinstance(expected_duration, (int, float))
        and abs(float(expected_duration) - V2_DURATION_SEC) <= 0.001,
        "expected duration",
    )

    output = Path(str(report.get("output") or "")).expanduser().resolve(strict=False)
    require(output.is_file(), "output file is missing")
    require(
        report.get("sha256") == _sha256(output),
        "output SHA-256",
    )

    inputs = report.get("input_evidence")
    required_inputs = {
        "shots_csv",
        "video_manifest",
        "approved_keyframes",
        "identity_state",
        (
            "generation_manifest"
            if pipeline_version == V3_PIPELINE_VERSION
            else "composite_manifest"
        ),
    }
    require(
        isinstance(inputs, dict) and set(inputs) == required_inputs,
        "input evidence set",
    )
    for name in sorted(required_inputs):
        item = inputs.get(name)
        require(
            isinstance(item, dict)
            and isinstance(item.get("path"), str)
            and isinstance(item.get("sha256"), str),
            f"input evidence for {name}",
        )
        input_path = Path(item["path"]).expanduser().resolve(strict=False)
        require(input_path.is_file(), f"input evidence file is missing: {name}")
        require(
            item["sha256"] == _sha256(input_path),
            f"input evidence SHA-256: {name}",
        )

    return {
        **report,
        "ready": True,
        "report": str(report_path),
    }


def assemble_version(
    *,
    shots_csv: Path,
    video_manifest: Path | None = None,
    api_dir: Path,
    keyframe_dir: Path,
    audio_path: Path,
    subtitle_path: Path,
    output_path: Path,
    work_dir: Path,
    width: int = 1920,
    height: int = 1080,
    fps: int = 30,
    preset: str = "medium",
    crf: int = 20,
    approved_keyframes: Path | None = None,
    identity_state: Path | None = None,
    force_rerender_shots: set[str] | None = None,
) -> dict[str, Any]:
    forced_shots = {str(value) for value in (force_rerender_shots or set())}
    requested_gated = (
        approved_keyframes is not None
        or identity_state is not None
        or video_manifest is None
        or video_manifest.name.casefold() in {"video_c_v2.csv", "video_c_v3.csv"}
        or keyframe_dir.parent.name.casefold() in {"609_quality_v2", "609_quality_v3"}
    )
    if requested_gated and (
        approved_keyframes is None or identity_state is None
    ):
        gate_label = (
            "v3"
            if keyframe_dir.parent.name.casefold() == "609_quality_v3"
            or (
                video_manifest is not None
                and video_manifest.name.casefold() == "video_c_v3.csv"
            )
            else "v2"
        )
        raise ValueError(
            f"{gate_label} assembly requires both approved_keyframes and identity_state"
        )
    gated = approved_keyframes is not None and identity_state is not None
    uses_generation_manifest = (
        keyframe_dir.parent.name.casefold()
        in {"609_quality_v3", "609_quality_v4", "609_quality_v5"}
        or (
            video_manifest is not None
            and (
                video_manifest.name.casefold() == "video_c_v3.csv"
                or VERSIONED_MANIFEST_PATTERN.search(video_manifest.name)
                is not None
            )
        )
        or (
            approved_keyframes is not None
            and approved_keyframes.name.casefold()
            in VERSIONED_APPROVAL_NAMES
        )
    )
    if video_manifest is None:
        video_manifest = shots_csv.parent / (
            "video_C_v3.csv" if uses_generation_manifest else "video_C_v2.csv"
        )
    assembly_version = infer_assembly_version(video_manifest, api_dir)
    expected_api_count, expected_local_count = version_contract(assembly_version)
    expected_api_shots = V2_VERSION_SHOTS[assembly_version]
    if gated:
        expected_approved_path = (
            keyframe_dir.parent
            / "keyframes"
            / "qa"
            / (
                expected_approval_filename(keyframe_dir.parent)
                if uses_generation_manifest
                else "approved_keyframes.json"
            )
        ).resolve(strict=False)
        if (
            approved_keyframes.resolve(strict=False)
            != expected_approved_path
        ):
            raise ValueError(
                "assembly approved keyframe gate path is invalid"
            )
        if not uses_generation_manifest:
            try:
                from scripts import build_609_quality_v2 as production_builder
            except ImportError:  # Direct CLI execution.
                import build_609_quality_v2 as production_builder  # type: ignore[no-redef]
            production_builder.require_all_keyframes_approved(keyframe_dir.parent)
    shots = load_shots(shots_csv)
    task_references = load_api_task_references(
        video_manifest,
        allow_empty=not gated,
    )
    selected_api = set(task_references)
    input_evidence: dict[str, dict[str, str]] | None = None
    assembly_pipeline_version = (
        V3_PIPELINE_VERSION if uses_generation_manifest else V2_PIPELINE_VERSION
    )
    if gated:
        approved = load_approved_keyframes(approved_keyframes)
        approved_by_task = validate_v2_api_references(
            shots,
            task_references,
            approved,
            keyframe_dir,
        )
        if uses_generation_manifest:
            generation_manifest = (
                keyframe_dir.parent
                / "keyframes"
                / "qa"
                / "generation_manifest.json"
            )
            if not generation_manifest.is_file():
                raise ValueError(
                    f"v3 assembly requires generation manifest: {generation_manifest}"
                )
            if _sha256(generation_manifest) != approved.generation_manifest_sha256:
                raise ValueError(
                    "generation manifest changed after keyframe approval"
                )
            qa_source = Path(__file__).with_name("keyframe_qa_v3.py")
            if (
                not qa_source.is_file()
                or _sha256(qa_source) != approved.qa_implementation_sha256
            ):
                raise ValueError(
                    "keyframe QA implementation changed after approval"
                )
            evidence_paths = {
                "shots_csv": shots_csv,
                "video_manifest": video_manifest,
                "approved_keyframes": approved_keyframes,
                "identity_state": identity_state,
                "generation_manifest": generation_manifest,
            }
        else:
            composite_manifest = (
                keyframe_dir.parent / "scene_composites" / "manifest.json"
            )
            if not composite_manifest.is_file():
                raise ValueError(
                    f"v2 assembly requires composite manifest: {composite_manifest}"
                )
            if (
                _sha256(composite_manifest)
                != approved.composite_manifest_sha256
            ):
                raise ValueError(
                    "composite manifest changed after keyframe approval"
                )
            evidence_paths = {
                "shots_csv": shots_csv,
                "video_manifest": video_manifest,
                "approved_keyframes": approved_keyframes,
                "identity_state": identity_state,
                "composite_manifest": composite_manifest,
            }
        if selected_api != expected_api_shots:
            missing = sorted(expected_api_shots - selected_api)
            extra = sorted(selected_api - expected_api_shots)
            raise ValueError(
                f"{assembly_version} API shot task set mismatch: "
                f"missing={missing}, extra={extra}"
            )
        pilot_roles_by_task = {}
        for task_name, scene in approved_by_task.items():
            scene_id = str(scene.get("scene_id") or "")
            if scene_id in PILOT_EXPECTED_ROLES:
                pilot_roles_by_task[task_name] = PILOT_EXPECTED_ROLES[scene_id]
        identity = validate_video_identity_state(
            identity_state,
            set(expected_api_shots),
            pilot_roles_by_task=pilot_roles_by_task,
            allow_superset=(
                assembly_version in {"B", "C"}
                and is_shared_a_pool(api_dir)
            ),
            clip_dir=api_dir,
        )
        rewritten_shots: list[Shot] = []
        for shot in shots:
            if shot.shot_id in selected_api:
                rewritten_shots.append(shot)
                continue
            source = _asset_path(keyframe_dir, shot.asset).resolve(strict=False)
            scene = approved.get(str(source))
            if scene is None:
                raise ValueError(
                    f"local shot {shot.shot_id} does not use an approved keyframe"
                )
            rewritten_shots.append(replace(shot, asset=str(scene["path"])))
        shots = rewritten_shots
        input_evidence = _input_evidence(evidence_paths)

    source_offsets = load_api_source_offsets(api_dir)
    plan = build_render_plan(
        shots,
        selected_api,
        api_dir,
        keyframe_dir,
        fps=fps,
        source_offsets=source_offsets,
    )
    validate_unique_api_sources(plan)
    plan, continuity_transitions = annotate_continuity_anchors(plan)
    plan, api_fit = fit_plan_to_api_durations(
        plan,
        fps=fps,
    )
    timeline_sync = timeline_sync_report(shots, plan, fps=fps)
    preflight = _preflight(plan, audio_path, subtitle_path, fps)
    if gated:
        validate_v2_audio_duration(audio_path)
        if len(plan) != V2_SHOT_COUNT:
            raise ValueError(
                f"v2 assembly requires exactly {V2_SHOT_COUNT} shots, found {len(plan)}"
            )
        if (
            preflight["api"] != expected_api_count
            or preflight["local"] != expected_local_count
        ):
            raise ValueError(
                f"{assembly_version} assembly requires {expected_api_count} API "
                f"and {expected_local_count} local shots, found "
                f"{preflight['api']} and {preflight['local']}"
            )
        if preflight["frames"] != V2_FRAME_COUNT:
            raise ValueError(
                f"v2 assembly requires {V2_FRAME_COUNT} frames, "
                f"found {preflight['frames']}"
            )
        if abs(shots[-1].end_sec - V2_DURATION_SEC) > 0.001:
            raise ValueError(
                f"v2 assembly requires {V2_DURATION_SEC:.2f}s, "
                f"found {shots[-1].end_sec:.2f}s"
            )
    clips_dir = work_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    state_path = work_dir / "_assembly_state.json"
    state = read_state(state_path)
    state["version"] = output_path.stem
    state["updated_at"] = _utc_now()
    state["plan"] = {
        "shots": len(plan),
        "api": preflight["api"],
        "local": preflight["local"],
        "frames": preflight["frames"],
        "fps": fps,
        "width": width,
        "height": height,
    }
    _atomic_json(state_path, state)

    rendered = 0
    reused = 0
    source_hashes: dict[Path, str] = {}
    for index, item in enumerate(plan, 1):
        shot_id = str(item["shot_id"])
        output = clips_dir / f"{shot_id}.mp4"
        source = Path(item["source"])
        if source not in source_hashes:
            source_hashes[source] = _sha256(source)
        source_hash = source_hashes[source]
        contract_hash = render_contract_sha256(item, width, height, fps)
        existing = state["shots"].get(shot_id)
        reusable = (
            isinstance(existing, dict)
            and shot_id not in forced_shots
            and existing.get("status") == "rendered"
            and existing.get("mode") == item["mode"]
            and existing.get("source_sha256") == source_hash
            and existing.get("render_contract_sha256") == contract_hash
            and existing.get("frames") == item["frames"]
            and output.is_file()
            and output.stat().st_size >= 1024
        )
        if reusable:
            reused += 1
            continue

        print(
            f"[clip {index}/{len(plan)}] {shot_id} {item['mode']} {item['frames']}f",
            flush=True,
        )
        _render_shot_clip(
            item,
            output,
            width=width,
            height=height,
            fps=fps,
            preset=preset,
            crf=crf,
        )
        rendered += 1
        state["shots"][shot_id] = {
            "status": "rendered",
            "mode": item["mode"],
            "source": str(source),
            "source_sha256": source_hash,
            "render_contract_sha256": contract_hash,
            "output": str(output),
            "frames": item["frames"],
            "bytes": output.stat().st_size,
            "rendered_at": _utc_now(),
        }
        state["completed"] = sum(
            value.get("status") == "rendered" for value in state["shots"].values()
        )
        state["updated_at"] = _utc_now()
        _atomic_json(state_path, state)

    concat_path = work_dir / "concat.txt"
    concat_path.write_text(
        "".join(_concat_line(clips_dir / f"{item['shot_id']}.mp4") for item in plan),
        encoding="utf-8",
        newline="\n",
    )
    total_frames = sum(item["frames"] for item in plan)
    timeline_duration = shots[-1].end_sec
    frame_duration = total_frames / fps
    if frame_duration + (1 / fps) < timeline_duration:
        raise RuntimeError(
            f"assembled frame plan is too short: {frame_duration:.6f}s < {timeline_duration:.6f}s"
        )
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_output = output_path.with_name(f".{output_path.stem}.{os.getpid()}.part.mp4")
    command = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_path),
        "-i",
        str(audio_path),
        "-vf",
        _subtitle_filter(subtitle_path),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "libx264",
        "-preset",
        preset,
        "-crf",
        str(crf),
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps),
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "48000",
        "-t",
        f"{timeline_duration:.6f}",
        "-movflags",
        "+faststart",
        str(temporary_output),
    ]
    try:
        _run_ffmpeg(command)
        os.replace(temporary_output, output_path)
    finally:
        if temporary_output.exists():
            temporary_output.unlink()

    media = probe_media(output_path)
    video_streams = [
        stream for stream in media.get("streams", []) if stream.get("codec_type") == "video"
    ]
    audio_streams = [
        stream for stream in media.get("streams", []) if stream.get("codec_type") == "audio"
    ]
    if len(video_streams) != 1 or len(audio_streams) != 1:
        raise RuntimeError("assembled output must contain exactly one video and one audio stream")
    video_stream = video_streams[0]
    if int(video_stream.get("width", 0)) != width or int(video_stream.get("height", 0)) != height:
        raise RuntimeError(
            f"unexpected output dimensions: {video_stream.get('width')}x{video_stream.get('height')}"
        )
    timings = probe_stream_timings(output_path)
    timing_streams = timings.get("streams")
    if not isinstance(timing_streams, list):
        raise RuntimeError("ffprobe output has no stream timing list")
    timing_by_type = {
        str(stream.get("codec_type")): stream
        for stream in timing_streams
        if isinstance(stream, dict)
    }
    video_timing = timing_by_type.get("video")
    audio_timing = timing_by_type.get("audio")
    if not isinstance(video_timing, dict) or not isinstance(audio_timing, dict):
        raise RuntimeError("ffprobe did not report both video and audio timing")
    av_sync = validate_av_sync_evidence(
        {
            "video_start_sec": video_timing.get("start_time", 0),
            "audio_start_sec": audio_timing.get("start_time", 0),
            "video_duration_sec": video_timing.get(
                "duration",
                timings.get("format", {}).get("duration"),
            ),
            "audio_duration_sec": audio_timing.get(
                "duration",
                timings.get("format", {}).get("duration"),
            ),
            "fps": fps,
        }
    )

    report = {
        "status": "complete",
        "assembly_version": assembly_version,
        "output": str(output_path),
        "bytes": output_path.stat().st_size,
        "sha256": _sha256(output_path),
        "duration_sec": float(media["format"]["duration"]),
        "expected_duration_sec": round(timeline_duration, 6),
        "frames": total_frames,
        "frame_duration_sec": round(frame_duration, 6),
        "fps": fps,
        "video_fps": video_stream.get("fps"),
        "width": width,
        "height": height,
        "api_clips": preflight["api"],
        "local_clips": preflight["local"],
        "rendered": rendered,
        "reused": reused,
        "video_codec": video_stream.get("codec_name"),
        "audio_codec": audio_streams[0].get("codec_name"),
        "av_sync": av_sync,
        "timeline_duration_adjustments": [],
        "api_fit": api_fit,
        "continuity_transitions": continuity_transitions,
        "continuity_summary": {
            "anchored_boundaries": len(continuity_transitions),
            "anchor_frames": CONTINUITY_ANCHOR_FRAMES,
        },
        "timeline_sync": timeline_sync,
    }
    if gated:
        report.update(
            {
                "pipeline_version": assembly_pipeline_version,
                "input_evidence": input_evidence,
                "identity_state": identity,
            }
        )
    state["status"] = "complete"
    state["final"] = report
    state["updated_at"] = _utc_now()
    _atomic_json(state_path, state)
    report_path = work_dir / "_assembly_report.json"
    _atomic_json(report_path, report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Assemble an API/local hybrid episode.")
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("productions/609_quality_v1"),
    )
    parser.add_argument("--version", choices=("A", "B", "C"), required=True)
    parser.add_argument(
        "--api-source-version",
        choices=("A", "B", "C"),
        help="API clip pool to reuse; defaults to A so B/C do not submit duplicate jobs",
    )
    parser.add_argument(
        "--api-dir",
        type=Path,
        help="Explicit API clip directory; overrides the source-version pool path",
    )
    parser.add_argument(
        "--force-rerender-shots",
        help="Comma-separated shot ids whose cached clips must be regenerated",
    )
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--subtitle", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--video-manifest", type=Path)
    parser.add_argument("--approved-keyframes", type=Path)
    parser.add_argument("--identity-state", type=Path)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--preset", default="medium")
    parser.add_argument("--crf", type=int, default=20)
    args = parser.parse_args()
    try:
        gated_requested = (
            args.approved_keyframes is not None or args.identity_state is not None
        )
        uses_generation_manifest = (
            args.root.name.casefold() == "609_quality_v3"
            or (
                args.video_manifest is not None
                and args.video_manifest.name.casefold() == "video_c_v3.csv"
            )
            or (
                args.approved_keyframes is not None
                and args.approved_keyframes.name.casefold()
                == "approved_keyframes_v3.json"
            )
            or is_versioned_gated_contract(
                root=args.root,
                video_manifest=args.video_manifest,
                approved_keyframes=args.approved_keyframes,
            )
        )
        api_source_version = args.api_source_version
        requested_manifest = args.video_manifest
        is_versioned = is_versioned_api_contract(
            root=args.root,
            video_manifest=requested_manifest,
            approved_keyframes=args.approved_keyframes,
        )
        if gated_requested:
            if (
                not is_versioned
                and api_source_version is not None
                and api_source_version != "C"
            ):
                raise ValueError(
                    "legacy gated assembly must use the C API clip pool"
                )
            api_source_version = api_source_version or (
                "A" if is_versioned else "C"
            )
        if is_versioned and api_source_version not in {"A", "B", "C"}:
            raise ValueError("versioned API source must be A, B, or C")
        versioned_suffix = (
            "v5" if args.root.name.casefold() == "609_quality_v5" else "v4"
        )
        video_manifest = args.video_manifest or (
            args.root
            / (
                f"video_{args.version}_{versioned_suffix}.csv"
                if is_versioned
                else "video_C_v3.csv"
                if uses_generation_manifest
                else "video_C_v2.csv"
                if gated_requested
                else f"video_{args.version}.csv"
            )
        )
        report = assemble_version(
            shots_csv=args.root / "shots.csv",
            video_manifest=video_manifest,
            api_dir=(
                args.api_dir
                if args.api_dir is not None
                else resolve_api_dir(
                    args.root,
                    args.version,
                    api_source_version,
                )
            ),
            keyframe_dir=args.root / "keyframes",
            audio_path=args.audio,
            subtitle_path=args.subtitle,
            output_path=args.output,
            work_dir=args.work_dir,
            width=args.width,
            height=args.height,
            fps=args.fps,
            preset=args.preset,
            crf=args.crf,
            approved_keyframes=args.approved_keyframes,
            identity_state=args.identity_state,
            force_rerender_shots={
                value.strip()
                for value in (args.force_rerender_shots or "").split(",")
                if value.strip()
            },
        )
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

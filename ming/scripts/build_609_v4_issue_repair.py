from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from scripts.assemble_video import MAX_API_RETIME_SHORTFALL, probe_media


DEFAULT_ROOT = Path("productions/609_quality_v4")
DEFAULT_SOURCE_MANIFEST = DEFAULT_ROOT / "video_A_v4_aligned.csv"
DEFAULT_OUTPUT_MANIFEST = DEFAULT_ROOT / "video_A_v4_issue_repair.csv"
DEFAULT_CLIP_DIR = DEFAULT_ROOT / "video_api" / "A_issue_repair_20261207"
DEFAULT_BACKUP_DIR = DEFAULT_ROOT / "video_api" / "_pre_issue_repair_20261207"


ISSUE_ACTIONS: dict[str, str] = {
    "609_s004": (
        "动作修复约束：夏言严格沿用首帧和正式头像中的清瘦长脸、眼形、鼻梁、"
        "颧骨、灰黑长须与年长神态；只做抬眸和胡须轻微浮动，黑纱帽与暗红首辅袍"
        "保持一致；禁止换脸、脸部融化、写实照片化、三维化、现代影视脸和画风漂移。"
    ),
    "609_s005": (
        "动作修复约束：镜头一开始就明确聚焦夏言一人，夏言面朝镜头或三分之二侧身，"
        "在春日宫院的玉兰石阶上稳步走近，脸部清楚；不再出现严嵩、严世蕃、其他"
        "官员或密室密谋画面，画面语义必须直接对应“先说说这夏言”。"
    ),
    "609_s008": (
        "动作修复约束：雪后边堡与群山保持清楚，只有军旗随风和曾铣抬手示意；"
        "远处绝对不出现烽烟、黑烟、火光、敌军或战斗，城墙、垛口和远山保持完整。"
    ),
    "609_s011": (
        "动作修复约束：蒙古骑兵沿开阔雪原持续横向奔跑，始终留在城墙外侧；城墙"
        "只出现在远景，并与所有马匹隔开至少半幅画面的纵深。骑兵不得靠近、穿过、"
        "跨过、飞越城墙或城门，不得跳墙，不得出现马匹踩墙和空间断裂。"
    ),
    "609_s012": (
        "动作修复约束：曾铣必须身穿深蓝战袍与旧甲、戴黑帽，清楚站在军阵中央；"
        "同一营地内有至少三十名同样穿战袍的明军从两侧快速列队集结，队形密集，"
        "不得穿便衣、不得只有零星几名士兵、不得现代造型。"
    ),
    "609_s042": (
        "动作修复约束：夏言从画面左侧持续向画面右侧奔跑，身体、头和视线始终朝右，"
        "摄影机稳定侧向跟随；画面只出现夏言一人，不得新增任何其他人物，"
        "夏言不得转身、倒退、向左跑或突然消失。"
    ),
    "609_s053": (
        "动作修复约束：以严嵩三分之四背影和侧脸拍摄，他从画面左侧向右侧正常奔跑；"
        "双腿交替、双脚着地、肘部自然弯曲、双手抱紧诏书，脸和身体比例保持稳定；"
        "禁止漂浮、滑行、瞬移、肢体扭曲、鬼畜抽帧和面部融化。"
    ),
    "609_s059": (
        "动作修复约束：采用侧后方头肩近景，严嵩背向镜头并清楚露出右耳，严世蕃从后方"
        "靠近，嘴唇对准严嵩耳廓低语；两人不正面相对，画面不出现唇对唇、贴脸或亲吻；"
        "严嵩不转头，动作克制，脸和手保持稳定。"
    ),
    "609_s064": (
        "动作修复约束：画面重点只放在指向边关的手指和地图，手指始终保持五指完整、"
        "关节自然，不变成写实手或三维手；若画面出现人物脸，必须完全保持首帧的明代"
        "工笔二维五官与细墨线风格，不得在中途换脸或切换成写实、摄影、三维质感。"
    ),
    "609_s075": (
        "动作修复约束：采用中远景和完全固定机位，骑手骑马从左向右缓慢行走，人与马"
        "始终完整留在画面内；马有且只有四条清楚分开的腿，头、颈、躯干和尾巴比例正常，"
        "骑手稳稳坐在鞍上；禁止多腿、断腿、人马穿模、悬浮、瞬移和怪异变形。"
    ),
}

PROMPT_REPLACEMENTS: dict[str, tuple[tuple[str, str], ...]] = {
    "609_s008": (
        (
            "雪粒横飞，远处烽烟升起，曾铣抬手示意；镜头缓慢横移展露边堡纵深。",
            "雪粒轻飘，曾铣抬手示意；镜头缓慢横移展露边堡纵深。",
        ),
    ),
    "609_s042": (
        (
            "夏言大步疾行，侍从几乎追赶不上，宫灯光影从脸上掠过；镜头快速侧跟。",
            "夏言大步疾行，宫灯光影从脸上掠过；镜头稳定侧向跟随。",
        ),
    ),
    "609_s059": (
        (
            "严世蕃贴近低语，手指缓慢画圈，严嵩眼神由迟疑转为狠厉；镜头缓慢下压。",
            "侧后方头肩近景中，严嵩背向镜头露出右耳，严世蕃从后方靠近，嘴唇对准严嵩耳廓低语；镜头静止。",
        ),
    ),
    "609_s075": (
        (
            "快马从前景疾驰而出，诏令在鞍侧晃动，远处两人剪影被云影覆盖；镜头追随。",
            "中远景中，一名骑手骑马从左向右沿宫道缓慢行走，诏令在鞍侧轻晃，远处两人剪影被云影覆盖；镜头完全固定。",
        ),
    ),
}


def read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
        return list(reader.fieldnames or []), rows


def build_repair_manifest(
    source_manifest: Path,
    output_manifest: Path,
    *,
    actions: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    selected_actions = dict(actions or ISSUE_ACTIONS)
    if len(selected_actions) != 10:
        raise ValueError("609 issue repair requires exactly ten target shots")
    fields, source_rows = read_csv(source_manifest)
    if "name" not in fields or "prompt" not in fields:
        raise ValueError("source video manifest must contain name and prompt")
    by_name = {
        str(row.get("name") or "").strip(): row
        for row in source_rows
        if str(row.get("name") or "").strip()
    }
    missing = sorted(set(selected_actions) - set(by_name))
    if missing:
        raise ValueError(
            "source video manifest is missing repair shots: " + ", ".join(missing)
        )
    rows: list[dict[str, str]] = []
    for shot_id in sorted(selected_actions):
        row = dict(by_name[shot_id])
        addition = selected_actions[shot_id]
        prompt = str(row.get("prompt") or "").strip()
        for old_value, new_value in PROMPT_REPLACEMENTS.get(shot_id, ()):
            prompt = prompt.replace(old_value, new_value)
        if addition not in prompt:
            prompt = f"{prompt}{addition}".strip()
        if len(prompt) > 1600:
            raise ValueError(
                f"repair prompt for {shot_id} exceeds 1600 characters: "
                f"{len(prompt)}"
            )
        row["prompt"] = prompt
        rows.append(row)
    _atomic_csv(output_manifest, fields, rows)
    report = {
        "schema_version": 1,
        "source_manifest": str(source_manifest.resolve()),
        "output_manifest": str(output_manifest.resolve()),
        "count": len(rows),
        "shot_ids": sorted(selected_actions),
        "issues": {
            shot_id: {"action": action}
            for shot_id, action in sorted(selected_actions.items())
        },
    }
    _atomic_json(output_manifest.with_suffix(".report.json"), report)
    return report


def verify_repair_clips(
    root: Path,
    clip_dir: Path,
    *,
    shot_ids: Sequence[str] | None = None,
    media_probe=probe_media,
) -> dict[str, Any]:
    targets = sorted(shot_ids or ISSUE_ACTIONS)
    targets_by_shot = _read_target_durations(root / "shots.csv")
    clips: list[dict[str, Any]] = []
    failures: list[str] = []
    for shot_id in targets:
        clip = clip_dir / f"{shot_id}.mp4"
        target = targets_by_shot.get(shot_id)
        if not clip.is_file():
            failures.append(f"{shot_id}: missing clip")
            continue
        if target is None:
            failures.append(f"{shot_id}: missing timeline shot")
            continue
        try:
            media = media_probe(clip)
            duration = float(media["format"]["duration"])
        except (KeyError, OSError, RuntimeError, TypeError, ValueError) as error:
            failures.append(f"{shot_id}: unreadable duration: {error}")
            continue
        if duration + 1e-6 < target * (1 - MAX_API_RETIME_SHORTFALL):
            failures.append(
                f"{shot_id}: {duration:.3f}s is more than "
                f"{MAX_API_RETIME_SHORTFALL:.0%} shorter than {target:.3f}s"
            )
            continue
        clips.append(
            {
                "shot_id": shot_id,
                "path": str(clip.resolve()),
                "duration_sec": round(duration, 6),
                "target_duration_sec": round(target, 6),
                "trimmed_sec": round(max(0.0, duration - target), 6),
                "retime_factor": round(min(1.0, duration / target), 12),
            }
        )
    report = {
        "schema_version": 1,
        "clip_dir": str(clip_dir.resolve()),
        "ready": not failures,
        "expected": len(targets),
        "valid": len(clips),
        "failures": failures,
        "clips": clips,
    }
    _atomic_json(clip_dir / "_clip_verification.json", report)
    return report


def apply_repair_clips(
    root: Path,
    clip_dir: Path,
    backup_dir: Path,
    *,
    shot_ids: Sequence[str] | None = None,
    media_probe=probe_media,
) -> dict[str, Any]:
    selected = sorted(shot_ids or ISSUE_ACTIONS)
    unknown = sorted(set(selected) - set(ISSUE_ACTIONS))
    if unknown:
        raise ValueError(f"unknown repair shots: {', '.join(unknown)}")
    verification = verify_repair_clips(
        root,
        clip_dir,
        shot_ids=selected,
        media_probe=media_probe,
    )
    if not verification["ready"]:
        raise ValueError(
            "repair clips are not ready: " + "; ".join(verification["failures"])
        )
    api_dir = root / "video_api" / "A"
    aligned_dir = root / "video_api" / "A_aligned"
    applied: list[dict[str, str]] = []
    for shot_id in selected:
        source = clip_dir / f"{shot_id}.mp4"
        for target_dir in (api_dir, aligned_dir):
            target = target_dir / f"{shot_id}.mp4"
            backup = backup_dir / target_dir.name / target.name
            if target.is_file():
                _atomic_copy(target, backup)
            _atomic_copy(source, target)
            applied.append(
                {
                    "shot_id": shot_id,
                    "source": str(source.resolve()),
                    "target": str(target.resolve()),
                    "backup": str(backup.resolve()) if backup.is_file() else "",
                }
            )
    report = {
        "schema_version": 1,
        "clip_dir": str(clip_dir.resolve()),
        "backup_dir": str(backup_dir.resolve()),
        "count": len(applied),
        "applied": applied,
        "verification": verification,
    }
    _atomic_json(backup_dir / "_apply_report.json", report)
    return report


def merge_repair_state(
    source_state_path: Path,
    repair_state_path: Path,
    output_path: Path,
    *,
    target_clip_dir: Path | None = None,
    shot_ids: Sequence[str] | None = None,
) -> dict[str, Any]:
    source_state = json.loads(source_state_path.read_text(encoding="utf-8"))
    repair_state = json.loads(repair_state_path.read_text(encoding="utf-8"))
    if not isinstance(source_state, dict) or not isinstance(repair_state, dict):
        raise ValueError("repair identity states must be JSON objects")
    merged = json.loads(json.dumps(source_state))
    selected = sorted(shot_ids or ISSUE_ACTIONS)
    unknown = sorted(set(selected) - set(ISSUE_ACTIONS))
    if unknown:
        raise ValueError(f"unknown repair shots: {', '.join(unknown)}")
    replaced: list[str] = []
    for shot_id in selected:
        entry = repair_state.get(shot_id)
        if not isinstance(entry, dict) or entry.get("status") != "done":
            raise ValueError(f"repair identity state is not done for {shot_id}")
        identity = entry.get("identity_qa")
        if (
            not isinstance(identity, dict)
            or identity.get("status") != "approved"
            or identity.get("issues")
        ):
            raise ValueError(f"repair identity state is not approved for {shot_id}")
        clip = Path(str(entry.get("output") or ""))
        declared_hash = str(entry.get("downloaded_sha256") or "").lower()
        if not clip.is_file() or len(declared_hash) != 64:
            raise ValueError(f"repair state has no hash-bound clip for {shot_id}")
        if _sha256(clip) != declared_hash:
            raise ValueError(f"repair clip hash changed for {shot_id}")
        merged_entry = json.loads(json.dumps(entry))
        if target_clip_dir is not None:
            target_clip = target_clip_dir / f"{shot_id}.mp4"
            merged_entry["output"] = str(target_clip)
            merged_entry["downloaded_video"] = str(target_clip)
            if target_clip.is_file() and _sha256(target_clip) != declared_hash:
                raise ValueError(f"target clip hash mismatch for {shot_id}")
        merged[shot_id] = merged_entry
        replaced.append(shot_id)
    _atomic_json(output_path, merged)
    report = {
        "schema_version": 1,
        "source_state": str(source_state_path.resolve()),
        "repair_state": str(repair_state_path.resolve()),
        "output_state": str(output_path.resolve()),
        "target_clip_dir": (
            str(target_clip_dir.resolve()) if target_clip_dir is not None else ""
        ),
        "replaced": replaced,
        "count": len(replaced),
    }
    _atomic_json(output_path.with_suffix(".report.json"), report)
    return report


def _read_target_durations(path: Path) -> dict[str, float]:
    _, rows = read_csv(path)
    durations: dict[str, float] = {}
    for row in rows:
        shot_id = str(row.get("shot_id") or "").strip()
        raw_value = row.get("duration_sec")
        if not shot_id or raw_value in {None, ""}:
            continue
        durations[shot_id] = float(raw_value)
    return durations


def _atomic_copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".part",
        dir=target.parent,
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        shutil.copy2(source, temporary)
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            temporary.unlink()


def _sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_csv(
    path: Path,
    fields: Sequence[str],
    rows: Sequence[Mapping[str, str]],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".part",
        dir=path.parent,
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(fields))
            writer.writeheader()
            writer.writerows(
                {field: row.get(field, "") for field in fields} for row in rows
            )
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".part",
        dir=path.parent,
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build and apply the ten targeted 609 V4 review repairs."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    manifest = subparsers.add_parser("manifest")
    manifest.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    manifest.add_argument(
        "--source-manifest",
        type=Path,
        default=DEFAULT_SOURCE_MANIFEST,
    )
    manifest.add_argument(
        "--output-manifest",
        type=Path,
        default=DEFAULT_OUTPUT_MANIFEST,
    )
    verify = subparsers.add_parser("verify")
    verify.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    verify.add_argument("--clip-dir", type=Path, default=DEFAULT_CLIP_DIR)
    apply = subparsers.add_parser("apply")
    apply.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    apply.add_argument("--clip-dir", type=Path, default=DEFAULT_CLIP_DIR)
    apply.add_argument("--backup-dir", type=Path, default=DEFAULT_BACKUP_DIR)
    apply.add_argument("--shot-id", action="append")
    merge = subparsers.add_parser("merge-state")
    merge.add_argument("--source-state", type=Path, required=True)
    merge.add_argument("--repair-state", type=Path, required=True)
    merge.add_argument("--output-state", type=Path, required=True)
    merge.add_argument("--target-clip-dir", type=Path)
    merge.add_argument("--shot-id", action="append")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "manifest":
        report = build_repair_manifest(
            args.source_manifest,
            args.output_manifest,
        )
    elif args.command == "verify":
        report = verify_repair_clips(args.root, args.clip_dir)
        if not report["ready"]:
            print(json.dumps(report, ensure_ascii=False))
            return 2
    elif args.command == "merge-state":
        report = merge_repair_state(
            args.source_state,
            args.repair_state,
            args.output_state,
            target_clip_dir=args.target_clip_dir,
            shot_ids=args.shot_id,
        )
    else:
        report = apply_repair_clips(
            args.root,
            args.clip_dir,
            args.backup_dir,
            shot_ids=args.shot_id,
        )
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

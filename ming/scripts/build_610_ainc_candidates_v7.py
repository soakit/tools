from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

from scripts import build_610_620_keyframes as base
from scripts import build_610_ainc_candidates_v6 as v6


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
EPISODE = 610
SOURCE_MANIFEST = v6.SOURCE_MANIFEST
ORIGINAL_CANDIDATE_MANIFEST = v6.ORIGINAL_CANDIDATE_MANIFEST
REFERENCE_MANIFEST = v6.REFERENCE_MANIFEST
SCENE_CONTRACTS = (
    REPOSITORY_ROOT
    / "productions"
    / "610_keyframes_v5"
    / "scene_contracts.json"
)
V6_CANDIDATE_DIR = (
    REPOSITORY_ROOT
    / "productions"
    / "610_keyframes_v5"
    / "keyframes"
    / "candidates_ainc_v6"
)

VARIANTS = (
    {
        "candidate_index": 4,
        "label": "faithful-final",
        "direction": (
            "严格贴近图1定稿构图和人物站位，使用图2补充清晰五官与服饰细节，"
            "只优化线条、色块、建筑陈设和光影，不改变人物身份。"
        ),
    },
    {
        "candidate_index": 5,
        "label": "relationship-close",
        "direction": (
            "强化本场核心人物关系和表情，镜头略拉近，但所有具名人物完整可见；"
            "严格对照图2和图3的人物五官、脸型、胡须和服饰。"
        ),
    },
    {
        "candidate_index": 6,
        "label": "scene-rich",
        "direction": (
            "增加明代建筑、陈设、空间纵深和环境细节，形成更丰富的场景选择；"
            "人物尺寸保持清楚可辨，不增加或删除人物。"
        ),
    },
)


def workspace() -> v6.Workspace:
    episode_root = REPOSITORY_ROOT / "productions" / f"{EPISODE}_keyframes_v5"
    staging = episode_root / "keyframes" / "candidate_staging_ainc_v7"
    qa_dir = episode_root / "keyframes" / "qa"
    return v6.Workspace(
        episode_root=episode_root,
        staging_root=staging,
        generation_manifest=staging / "candidates.csv",
        state_file=staging / "generation_state.jsonl",
        plan=REPOSITORY_ROOT / "tmp" / "610_ainc_candidates_v7_plan.json",
        candidates_dir=episode_root / "keyframes" / "candidates_ainc_v7",
        qa_dir=qa_dir,
        index_csv=qa_dir / "ainc_candidates_v7_index.csv",
        index_json=qa_dir / "ainc_candidates_v7_manifest.json",
        audit_json=qa_dir / "ainc_candidates_v7_audit.json",
        identity_json=qa_dir / "ainc_candidates_v7_identity_audit.json",
        contact_dir=qa_dir / "candidate_contacts_ainc_v7",
        superseded_dir=(
            episode_root
            / "keyframes"
            / "_superseded"
            / "candidates_ainc_v7"
        ),
        repair_manifest=staging / "unused_repair.csv",
        repair_state=staging / "unused_repair_state.jsonl",
        repair_plan=REPOSITORY_ROOT / "tmp" / "610_ainc_candidates_v7_repair.json",
        identity_board_dir=staging / "identity_boards",
    )


def _draft_map(manifest_path: Path) -> dict[str, dict[str, Any]]:
    document = json.loads(manifest_path.read_text(encoding="utf-8"))
    result: dict[str, dict[str, Any]] = {}
    for scene in document["scenes"]:
        by_index = {
            int(candidate["candidate_index"]): candidate
            for candidate in scene["candidates"]
        }
        for index in (1, 2):
            candidate = by_index[index]
            path = Path(str(candidate["path"]))
            digest = base.sha256_file(path)
            if digest != str(candidate["sha256"]):
                raise ValueError(f"c0{index} hash mismatch: {path}")
            result.setdefault(str(scene["scene_id"]), {})[
                f"c0{index}"
            ] = {
                "path": path.resolve().as_posix(),
                "sha256": digest,
            }
    return result


def _head_map() -> dict[tuple[str, str], dict[str, Any]]:
    document = json.loads(REFERENCE_MANIFEST.read_text(encoding="utf-8"))
    result: dict[tuple[str, str], dict[str, Any]] = {}
    for requirement in document["requirements"]:
        path = Path(str(requirement["head"]))
        result[
            (str(requirement["role_id"]), str(requirement["stage_id"]))
        ] = {
            "path": path.resolve().as_posix(),
            "sha256": base.sha256_file(path),
            "display_name": str(
                base.ROLE_DISPLAY.get(
                    str(requirement["role_id"]),
                    str(requirement["role_id"]),
                )
            ),
        }
    return result


def optimized_prompt(
    source_prompt: str,
    scene_description: str,
    direction: str,
    role_names: list[str],
) -> str:
    content = source_prompt.split("参考图只锁定", 1)[0]
    combined = (
        f"{content}正式场景描述优先级最高：{scene_description[:260]}。"
        f"候选方向：{direction}"
        "参考图规则：图1是本场关键帧定稿，锁定整体构图、动作、人物关系和画风；"
        "图2是本场优选定稿，锁定最清晰的脸型、五官比例、年龄、胡须和服饰；"
        f"图3是角色头像对照板，人物顺序为：{'、'.join(role_names)}。"
        "三张参考图冲突时，身份以图2和图3对应头像为准，整体构图以图1为准。"
        "不得换脸、借脸、融合角色、增加或删除人物；所有具名人物必须清楚可辨。"
    )
    if len(combined) > 1590:
        combined = combined[:1586].rstrip("，。；：") + "。"
    return combined


def build_plan(
    *,
    output: v6.Workspace | None = None,
    source_manifest: Path = SOURCE_MANIFEST,
    candidate_manifest: Path = ORIGINAL_CANDIDATE_MANIFEST,
    scene_contracts: Path = SCENE_CONTRACTS,
) -> dict[str, Any]:
    target = output or workspace()
    rows = v6.read_csv(source_manifest)
    drafts = _draft_map(candidate_manifest)
    heads = _head_map()
    contracts_document = json.loads(
        scene_contracts.read_text(encoding="utf-8")
    )
    contracts = {
        str(scene["scene_id"]): scene
        for scene in contracts_document["scenes"]
    }
    target.staging_root.mkdir(parents=True, exist_ok=True)
    generation_rows: list[dict[str, Any]] = []
    scenes: list[dict[str, Any]] = []
    for row in rows:
        scene_id = str(row["scene_id"])
        cast = json.loads(str(row["cast_json"]))
        cast = sorted(
            cast,
            key=lambda member: (
                0 if str(member.get("prominence")) == "lead" else 1,
                int(member.get("screen_order") or 999),
            ),
        )
        head_records = [
            heads[(str(member["role_id"]), str(member["stage_id"]))]
            for member in cast
        ]
        board_path, board_sha = v6.write_identity_board(
            scene_id=scene_id,
            heads=head_records,
            output_directory=target.identity_board_dir,
        )
        refs = [
            drafts[scene_id]["c01"]["path"],
            drafts[scene_id]["c02"]["path"],
            board_path.as_posix(),
        ]
        hashes = [
            drafts[scene_id]["c01"]["sha256"],
            drafts[scene_id]["c02"]["sha256"],
            board_sha,
        ]
        description = str(
            contracts[scene_id]["scene_requirements"]["image_description"]
        )
        role_names = [str(record["display_name"]) for record in head_records]
        candidates: list[dict[str, Any]] = []
        for variant in VARIANTS:
            index = int(variant["candidate_index"])
            local_name = f"{row['name']}__c{index:02d}"
            staging_name = f"{EPISODE}__{row['name']}__c{index:02d}"
            prompt = optimized_prompt(
                str(row["prompt"]),
                description,
                str(variant["direction"]),
                role_names,
            )
            generation_rows.append(
                {
                    "name": staging_name,
                    "episode": EPISODE,
                    "scene_id": scene_id,
                    "base_name": str(row["name"]),
                    "candidate_index": index,
                    "candidate_local_name": local_name,
                    "variant_label": str(variant["label"]),
                    "prompt": prompt,
                    "size": "1920*1080",
                    "negative_prompt": str(row["negative_prompt"]),
                    "ref_images_json": json.dumps(refs, ensure_ascii=False),
                    "ref_images_sha256_json": json.dumps(
                        hashes,
                        ensure_ascii=False,
                    ),
                    "ref_kind_json": json.dumps(
                        {
                            "c01": "composition-final",
                            "c02": "clean-identity-final",
                            "identity_board": "all-cast-heads",
                        },
                        ensure_ascii=False,
                    ),
                    "provider": "ainc-image",
                    "model": "gpt-image-2.6",
                    "base_url": v6.BASE_URL,
                    "ref_roles_json": str(row["ref_roles_json"]),
                    "cast_json": str(row["cast_json"]),
                    "identity_visibility": str(row["identity_visibility"]),
                    "allowed_extra_people": str(row["allowed_extra_people"]),
                    "scene_description": description,
                    "identity_board_path": board_path.as_posix(),
                    "identity_board_sha256": board_sha,
                    "direction": str(variant["direction"]),
                }
            )
            candidates.append(
                {
                    "candidate_index": index,
                    "name": local_name,
                    "staging_name": staging_name,
                    "variant_label": str(variant["label"]),
                    "reference_path": drafts[scene_id]["c02"]["path"],
                    "reference_sha256": drafts[scene_id]["c02"]["sha256"],
                    "prompt_sha256": hashlib.sha256(
                        prompt.encode("utf-8")
                    ).hexdigest(),
                }
            )
        scenes.append(
            {
                "scene_id": scene_id,
                "base_name": str(row["name"]),
                "reference_path": drafts[scene_id]["c02"]["path"],
                "reference_sha256": drafts[scene_id]["c02"]["sha256"],
                "identity_board_path": board_path.as_posix(),
                "identity_board_sha256": board_sha,
                "candidates": candidates,
            }
        )
    base.write_csv(target.generation_manifest, generation_rows)
    result = {
        "schema_version": 1,
        "episode": EPISODE,
        "scene_count": len(scenes),
        "candidate_count": len(generation_rows),
        "provider": "ainc-image",
        "model": "gpt-image-2.6",
        "base_url": v6.BASE_URL,
        "manifest": target.generation_manifest.resolve().as_posix(),
        "state_file": target.state_file.resolve().as_posix(),
        "scenes": scenes,
    }
    v6.atomic_json(target.plan, result)
    return result


def _identity_score(
    *,
    candidate: Path,
    reference: Path,
    detector: Any,
    embedder: Any,
) -> dict[str, Any]:
    reference_faces = v6.identity_audit.embed_faces(
        reference,
        detector,
        embedder,
        minimum_score=0.55,
        minimum_area=18 * 18,
    )
    candidate_faces = v6.identity_audit.embed_faces(
        candidate,
        detector,
        embedder,
        minimum_score=0.55,
        minimum_area=18 * 18,
    )
    similarities = [
        max(
            (
                v6.identity_audit.identity_qa.cosine_similarity(
                    reference_face["embedding"],
                    candidate_face["embedding"],
                )
                for candidate_face in candidate_faces
            ),
            default=0.0,
        )
        for reference_face in reference_faces
    ]
    coverage = (
        sum(value >= 0.55 for value in similarities) / len(similarities)
        if similarities
        else 0.0
    )
    mean = sum(similarities) / len(similarities) if similarities else 0.0
    minimum = min(similarities, default=0.0)
    missing = max(0, len(reference_faces) - len(candidate_faces))
    return {
        "path": candidate.resolve().as_posix(),
        "sha256": base.sha256_file(candidate),
        "face_count": len(candidate_faces),
        "reference_face_count": len(reference_faces),
        "coverage": round(coverage, 6),
        "mean_similarity": round(mean, 6),
        "min_similarity": round(minimum, 6),
        "score": round(coverage * 2 + mean - 0.2 * missing, 6),
    }


def select_best(
    *,
    target: v6.Workspace | None = None,
    portrait_root: Path,
) -> dict[str, Any]:
    output = target or workspace()
    model_dir = portrait_root / "models"
    detector = v6.identity_audit.identity_qa._onnx_session(
        model_dir / str(v6.identity_audit.identity_qa.YUNET["name"])
    )
    embedder = v6.identity_audit.identity_qa._onnx_session(
        model_dir / str(v6.identity_audit.identity_qa.SFACE["name"])
    )
    rows = v6.read_csv(output.index_csv)
    selected_rows: list[dict[str, Any]] = []
    report: list[dict[str, Any]] = []
    for row in rows:
        v7_path = Path(str(row["path"]))
        v6_path = V6_CANDIDATE_DIR / v7_path.name
        versions = [v7_path]
        if v6_path.is_file():
            versions.append(v6_path)
        evidence = [
            {
                "version": "v7" if path == v7_path else "v6",
                **_identity_score(
                    candidate=path,
                    reference=Path(str(row["reference_path"])),
                    detector=detector,
                    embedder=embedder,
                ),
            }
            for path in versions
        ]
        evidence.sort(
            key=lambda item: (
                float(item["score"]),
                float(item["mean_similarity"]),
                float(item["min_similarity"]),
            ),
            reverse=True,
        )
        best = evidence[0]
        if Path(str(best["path"])) != v7_path:
            backup_dir = (
                REPOSITORY_ROOT
                / "productions"
                / "610_keyframes_v5"
                / "keyframes"
                / "_superseded"
                / "candidates_ainc_v7_selection"
            )
            backup_dir.mkdir(parents=True, exist_ok=True)
            backup = backup_dir / (
                f"{v7_path.stem}__{base.sha256_file(v7_path)[:12]}.png"
            )
            if not backup.exists():
                shutil.copy2(v7_path, backup)
            temporary = v7_path.with_name(f".{v7_path.name}.part")
            shutil.copy2(Path(str(best["path"])), temporary)
            temporary.replace(v7_path)
        updated = {
            **row,
            "sha256": base.sha256_file(v7_path),
            "selected_version": str(best["version"]),
            "selection_evidence": json.dumps(evidence, ensure_ascii=False),
        }
        selected_rows.append(updated)
        report.append(
            {
                "name": str(row["name"]),
                "selected": best,
                "considered": evidence,
            }
        )
    base.write_csv(output.index_csv, selected_rows)
    result = {
        "schema_version": 1,
        "episode": EPISODE,
        "candidates": len(selected_rows),
        "selected_v6": sum(
            row["selected_version"] == "v6" for row in selected_rows
        ),
        "selected_v7": sum(
            row["selected_version"] == "v7" for row in selected_rows
        ),
        "records": report,
    }
    v6.atomic_json(
        output.qa_dir / "ainc_candidates_v7_selection.json",
        result,
    )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Optimized ainc keyframe candidates from finals and scene descriptions."
    )
    parser.add_argument(
        "command",
        choices=("plan", "install", "audit", "identity-audit", "select-best"),
    )
    parser.add_argument("--repo-root", type=Path, default=REPOSITORY_ROOT)
    parser.add_argument("--source-manifest", type=Path, default=SOURCE_MANIFEST)
    parser.add_argument(
        "--candidate-manifest",
        type=Path,
        default=ORIGINAL_CANDIDATE_MANIFEST,
    )
    parser.add_argument("--scene-contracts", type=Path, default=SCENE_CONTRACTS)
    args = parser.parse_args()
    target = workspace()
    if args.command == "plan":
        result = build_plan(
            output=target,
            source_manifest=args.source_manifest.resolve(),
            candidate_manifest=args.candidate_manifest.resolve(),
            scene_contracts=args.scene_contracts.resolve(),
        )
        print(
            json.dumps(
                {
                    "episode": result["episode"],
                    "scenes": result["scene_count"],
                    "candidates": result["candidate_count"],
                    "provider": result["provider"],
                    "model": result["model"],
                    "manifest": result["manifest"],
                    "state_file": result["state_file"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if args.command == "install":
        print(
            json.dumps(
                v6.install_candidates(workspace=target),
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if args.command == "identity-audit":
        result = v6.audit_identity(
            workspace=target,
            portrait_root=(
                REPOSITORY_ROOT.parents[1] / "ming-dynasty-portrait"
            ),
        )
        print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
        return 0
    if args.command == "select-best":
        result = select_best(
            target=target,
            portrait_root=(
                REPOSITORY_ROOT.parents[1] / "ming-dynasty-portrait"
            ),
        )
        print(
            json.dumps(
                {
                    "candidates": result["candidates"],
                    "selected_v6": result["selected_v6"],
                    "selected_v7": result["selected_v7"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    result = v6.audit_candidates(workspace=target)
    print(
        json.dumps(
            {
                "episode": result["episode"],
                "scenes": result["scene_count"],
                "candidates": result["candidate_count"],
                "contact_pages": result["contact_pages"],
                **result["counts"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

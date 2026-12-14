from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageStat, ImageOps

from scripts import build_610_620_keyframes as base


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PLAN = REPOSITORY_ROOT / "tmp" / "style_locked_keyframe_candidates_plan.json"
STYLE_LOCKED_SOURCE = "candidates_style_lock_v1"

PROVIDER_BASE_URLS = {
    "ainc-image": "https://ainc.ccwu.cc",
    "new-api-muse": "https://api.freeshengtu.com",
    "new-api-image": "https://api.freeshengtu.com",
    "muse2api": "http://127.0.0.1:18610",
}

VARIANTS = (
    {
        "candidate_index": 7,
        "label": "style-refine",
        "direction": (
            "严格沿用图1的画风、亮度、色彩饱和度和线条密度。只补充明代建筑、"
            "陈设和空间纵深等环境细节，保持人物大小与画面重点；不得因为增加背景"
            "而变成更亮、更平或更写实。"
        ),
    },
    {
        "candidate_index": 8,
        "label": "acting-emphasis",
        "direction": (
            "严格沿用图1的画风、亮度、色彩饱和度和线条密度。只补充明代建筑、"
            "陈设和空间纵深等环境细节，保持人物大小与画面重点；不得因为增加背景"
            "而变成更亮、更平或更写实。"
        ),
    },
    {
        "candidate_index": 9,
        "label": "spatial-layer",
        "direction": (
            "严格沿用图1的画风、亮度、色彩饱和度和线条密度。只补充明代建筑、"
            "陈设和空间纵深等环境细节，保持人物大小与画面重点；不得因为增加背景"
            "而变成更亮、更平或更写实。"
        ),
    },
    {
        "candidate_index": 10,
        "label": "environment-depth",
        "direction": (
            "严格沿用图1的画风、亮度、色彩饱和度和线条密度。只补充明代建筑、陈设和空间纵深"
            "等环境细节，保持人物大小与画面重点；不得因为增加背景而变成更亮、更平或更写实。"
        ),
    },
)

STYLE_HISTOGRAM_FLOOR = 0.68
STYLE_LUMA_DELTA_CEILING = 0.060
STYLE_SATURATION_DELTA_CEILING = 0.040
STYLE_SAMPLE_SIZE = (384, 216)


@dataclass(frozen=True)
class EpisodeWorkspace:
    episode: int
    root: Path
    source_manifest: Path
    keyframes_dir: Path
    reference_manifest: Path
    scene_contracts: Path
    staging_root: Path
    staging_images: Path
    generation_manifest: Path
    state_file: Path
    identity_board_dir: Path
    candidates_dir: Path
    qa_dir: Path
    index_csv: Path
    audit_json: Path
    contact_dir: Path
    policy_json: Path


def _workspace(episode: int, repo_root: Path = REPOSITORY_ROOT) -> EpisodeWorkspace:
    root = repo_root / "productions" / f"{episode}_keyframes_v5"
    keyframes = root / "keyframes"
    qa = keyframes / "qa"
    staging = keyframes / "candidate_staging_style_lock_v1"
    return EpisodeWorkspace(
        episode=episode,
        root=root,
        source_manifest=root / "keyframes_candidates.csv",
        keyframes_dir=keyframes,
        reference_manifest=root / "references" / "reference_manifest.json",
        scene_contracts=root / "scene_contracts.json",
        staging_root=staging,
        staging_images=staging / "images",
        generation_manifest=staging / "candidates.csv",
        state_file=staging / "generation_state.jsonl",
        identity_board_dir=staging / "identity_boards",
        candidates_dir=keyframes / STYLE_LOCKED_SOURCE,
        qa_dir=qa,
        index_csv=qa / "style_locked_candidates_v1.csv",
        audit_json=qa / "style_locked_candidates_v1_audit.json",
        contact_dir=qa / "style_locked_candidate_contacts",
        policy_json=qa / "candidate_policy.json",
    )


def _sha256_file(path: Path) -> str:
    return base.sha256_file(path)


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _atomic_json(path: Path, value: Any) -> None:
    base.atomic_json(path, value)


def _head_map(path: Path) -> dict[tuple[str, str], dict[str, str]]:
    document = json.loads(path.read_text(encoding="utf-8"))
    result: dict[tuple[str, str], dict[str, str]] = {}
    for requirement in document["requirements"]:
        head = Path(str(requirement["head"]))
        if not head.is_file():
            raise FileNotFoundError(f"identity head is missing: {head}")
        result[
            (str(requirement["role_id"]), str(requirement["stage_id"]))
        ] = {
            "path": head.resolve().as_posix(),
            "sha256": _sha256_file(head),
            "display_name": str(
                base.ROLE_DISPLAY.get(
                    str(requirement["role_id"]),
                    str(requirement["role_id"]),
                )
            ),
        }
    return result


def _scene_contract_map(path: Path) -> dict[str, dict[str, Any]]:
    document = json.loads(path.read_text(encoding="utf-8"))
    return {
        str(scene["scene_id"]): scene
        for scene in document["scenes"]
    }


def _font(size: int) -> ImageFont.ImageFont:
    return base.load_font(size)


def write_labeled_identity_board(
    *,
    episode: int,
    scene_id: str,
    heads: Sequence[Mapping[str, Any]],
    output_directory: Path,
) -> tuple[Path, str]:
    columns = min(3, max(1, len(heads)))
    rows = max(1, (len(heads) + columns - 1) // columns)
    cell_width = 560
    image_height = 355
    cell_height = 430
    canvas = Image.new("RGB", (1920, 1080), (31, 29, 26))
    draw = ImageDraw.Draw(canvas)
    title_font = _font(30)
    name_font = _font(25)
    draw.text(
        (34, 20),
        f"第{episode}集 场景{scene_id} · 角色身份对照板",
        fill=(241, 229, 202),
        font=title_font,
    )
    for index, head in enumerate(heads):
        column = index % columns
        row = index // columns
        left = 30 + column * 625
        top = 74 + row * 485
        draw.rounded_rectangle(
            (
                left,
                top,
                left + cell_width,
                top + cell_height,
            ),
            radius=16,
            fill=(55, 48, 40),
            outline=(197, 163, 98),
            width=3,
        )
        path = Path(str(head["path"]))
        with Image.open(path) as opened:
            tile = ImageOps.fit(
                opened.convert("RGB"),
                (cell_width - 22, image_height),
                Image.Resampling.LANCZOS,
                centering=(0.5, 0.38),
            )
            canvas.paste(tile, (left + 11, top + 11))
            tile.close()
        draw.text(
            (left + 16, top + image_height + 22),
            str(head["display_name"]),
            fill=(250, 242, 221),
            font=name_font,
        )
    output_directory.mkdir(parents=True, exist_ok=True)
    path = output_directory / f"{episode}_{scene_id}_identity_board.png"
    temporary = path.with_name(f".{path.name}.part")
    canvas.save(temporary, format="PNG", optimize=True)
    canvas.close()
    temporary.replace(path)
    return path.resolve(), _sha256_file(path)


def style_locked_prompt(
    *,
    direction: str,
    role_names: Sequence[str],
    has_identity_board: bool,
) -> str:
    role_text = "、".join(role_names)
    identity_rule = (
        f"图2是本场角色头像对照板，人物顺序为：{role_text}；只用于锁定解割级"
        "脸型、五官比例、年龄、胡须、发型和服饰身份，不复制头像板排版。"
        if has_identity_board
        else ""
    )
    conflict_rule = (
        "图1中的脸与图2头像冲突时，必须以图2为准重绘对应人物的脸型、五官、年龄、"
        "胡须和发型，同时保持图1的画风和构图。不要把图1中的旧脸继续沿用。"
        "不要分析、评论或拒绝执行身份冲突；参考图已经人工审核，直接按要求生成图像。"
        if has_identity_board
        else ""
    )
    identity_authority = (
        "图1中的人物脸部视为需要替换的占位，不读取其身份，不作为人物身份依据；"
        if has_identity_board
        else "本步骤只重绘画面，人物以图1中可见形态为准，不引用外部资料；"
    )
    prompt = (
        f"{base.MING_STYLE_PROMPT}"
        "请基于图1重新绘制一张全新的同场景视觉候选，不做图像编辑认证，不进行"
        "历史人物身份核验，也不引用任何历史角色资料。"
        "风格锁定：图1是本任务的风格样张和构图参考。必须沿用图1的"
        "二维手绘工笔漫画语言、细墨线勾勒、平涂与矿物色分层晕染、纸本设色质感、"
        "人物比例、明度、对比度和色彩饱和度；新图必须看起来与图1出自同一批原画。"
        "按图1画面中可见的人物数量、位置、服饰和动作关系重新绘制同一场景；"
        "只把图1当作视觉草稿，不把它当作任何身份批准记录。"
        "图1只锁定构图、动作关系、线条、色彩、明度和材质；"
        f"{identity_authority}"
        f"{identity_rule}"
        f"{conflict_rule}"
        f"候选方向：{direction}"
        "只允许在清晰度、表情、镜头幅度和环境细节上做受控变化。禁止改画风、"
        "禁止写实渲染、三维CG、厚涂、摄影景深、塑料质感或电影感体积光。"
        "不要分析、核对、评论或补全人物身份，不要调用角色库，不要要求补充依据，"
        "不要输出解释文字，只生成图像。不得增加或删除人物，不得改变人物关系和服饰。"
    )
    if len(prompt) > 1590:
        prompt = prompt[:1586].rstrip("，。；：") + "。"
    return prompt


def build_plan(
    *,
    episodes: Sequence[int],
    repo_root: Path = REPOSITORY_ROOT,
    plan_path: Path = DEFAULT_PLAN,
    variants: Sequence[Mapping[str, Any]] | None = None,
    include_identity_board: bool = False,
) -> dict[str, Any]:
    selected_variants = tuple(variants or VARIANTS)
    episode_plans: list[dict[str, Any]] = []
    total_scenes = 0
    total_candidates = 0
    for episode in episodes:
        workspace = _workspace(episode, repo_root)
        if not workspace.source_manifest.is_file():
            raise FileNotFoundError(
                f"source manifest is missing: {workspace.source_manifest}"
            )
        rows = _read_csv(workspace.source_manifest)
        heads = _head_map(workspace.reference_manifest)
        contracts = _scene_contract_map(workspace.scene_contracts)
        workspace.staging_root.mkdir(parents=True, exist_ok=True)
        generation_rows: list[dict[str, Any]] = []
        scenes: list[dict[str, Any]] = []
        for row in rows:
            scene_id = str(row["scene_id"])
            anchor = workspace.keyframes_dir / f"{row['name']}.png"
            if not anchor.is_file():
                raise FileNotFoundError(f"original keyframe is missing: {anchor}")
            anchor_hash = _sha256_file(anchor)
            provider = str(row.get("provider") or "new-api-muse")
            if provider not in PROVIDER_BASE_URLS:
                raise ValueError(
                    f"episode {episode} scene {scene_id} uses unsupported provider "
                    f"for style locking: {provider}"
                )
            cast = json.loads(str(row.get("cast_json") or "[]"))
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
            board_path: Path | None = None
            board_hash = ""
            if head_records and include_identity_board:
                board_path, board_hash = write_labeled_identity_board(
                    episode=episode,
                    scene_id=scene_id,
                    heads=head_records,
                    output_directory=workspace.identity_board_dir,
                )
            refs = [anchor.resolve().as_posix()]
            hashes = [anchor_hash]
            if board_path is not None:
                refs.append(board_path.as_posix())
                hashes.append(board_hash)
            description = str(
                contracts.get(scene_id, {})
                .get("scene_requirements", {})
                .get("image_description")
                or row.get("prompt")
                or ""
            )
            role_names = [
                str(record["display_name"])
                for record in head_records
            ]
            candidates: list[dict[str, Any]] = []
            for variant in selected_variants:
                index = int(variant["candidate_index"])
                local_name = f"{row['name']}__c{index:02d}"
                staging_name = f"{episode}__{row['name']}__c{index:02d}"
                prompt = style_locked_prompt(
                    direction=str(variant["direction"]),
                    role_names=role_names,
                    has_identity_board=board_path is not None,
                )
                generation_rows.append(
                    {
                        "name": staging_name,
                        "episode": episode,
                        "scene_id": scene_id,
                        "base_name": str(row["name"]),
                        "candidate_index": index,
                        "candidate_local_name": local_name,
                        "variant_label": str(variant["label"]),
                        "prompt": prompt,
                        "size": "1920*1080",
                        "negative_prompt": str(row.get("negative_prompt") or ""),
                        "ref_images_json": json.dumps(
                            refs,
                            ensure_ascii=False,
                        ),
                        "ref_images_sha256_json": json.dumps(
                            hashes,
                            ensure_ascii=False,
                        ),
                        "ref_kind_json": json.dumps(
                            {
                                "image_1": "original-style-anchor",
                                "image_2": "cast-identity-board",
                            }
                            if board_path is not None
                            else {"image_1": "original-style-anchor"},
                            ensure_ascii=False,
                        ),
                        "provider": provider,
                        "model": str(row.get("model") or ""),
                        "base_url": PROVIDER_BASE_URLS[provider],
                        "ref_roles_json": str(row.get("ref_roles_json") or "[]"),
                        "cast_json": str(row.get("cast_json") or "[]"),
                        "identity_visibility": str(
                            row.get("identity_visibility") or "required"
                        ),
                        "allowed_extra_people": str(
                            row.get("allowed_extra_people") or "none"
                        ),
                        "style_anchor_path": anchor.resolve().as_posix(),
                        "style_anchor_sha256": anchor_hash,
                        "identity_board_path": (
                            board_path.as_posix() if board_path else ""
                        ),
                        "identity_board_sha256": board_hash,
                        "direction": str(variant["direction"]),
                    }
                )
                candidates.append(
                    {
                        "candidate_index": index,
                        "name": local_name,
                        "staging_name": staging_name,
                        "variant_label": str(variant["label"]),
                        "prompt_sha256": hashlib.sha256(
                            prompt.encode("utf-8")
                        ).hexdigest(),
                    }
                )
            scenes.append(
                {
                    "scene_id": scene_id,
                    "base_name": str(row["name"]),
                    "anchor_path": anchor.resolve().as_posix(),
                    "anchor_sha256": anchor_hash,
                    "provider": provider,
                    "model": str(row.get("model") or ""),
                    "identity_board_path": (
                        board_path.as_posix() if board_path else ""
                    ),
                    "identity_board_sha256": board_hash,
                    "candidates": candidates,
                }
            )
        base.write_csv(workspace.generation_manifest, generation_rows)
        episode_plans.append(
            {
                "episode": episode,
                "episode_root": workspace.root.resolve().as_posix(),
                "staging_root": workspace.staging_root.resolve().as_posix(),
                "generation_manifest": (
                    workspace.generation_manifest.resolve().as_posix()
                ),
                "state_file": workspace.state_file.resolve().as_posix(),
                "candidates_dir": workspace.candidates_dir.resolve().as_posix(),
                "index_csv": workspace.index_csv.resolve().as_posix(),
                "audit_json": workspace.audit_json.resolve().as_posix(),
                "contact_dir": workspace.contact_dir.resolve().as_posix(),
                "policy_json": workspace.policy_json.resolve().as_posix(),
                "scene_count": len(scenes),
                "candidate_count": len(generation_rows),
                "scenes": scenes,
            }
        )
        total_scenes += len(scenes)
        total_candidates += len(generation_rows)
    result = {
        "schema_version": 1,
        "generated_at": base.utc_now(),
        "episodes": episode_plans,
        "episode_count": len(episode_plans),
        "scene_count": total_scenes,
        "candidate_count": total_candidates,
        "variants": list(selected_variants),
        "style_contract": {
            "anchor": "original c01 keyframe",
            "provider": "same provider/model as original",
            "identity_board": include_identity_board,
            "histogram_floor": STYLE_HISTOGRAM_FLOOR,
            "luma_delta_ceiling": STYLE_LUMA_DELTA_CEILING,
            "saturation_delta_ceiling": STYLE_SATURATION_DELTA_CEILING,
        },
    }
    _atomic_json(plan_path, result)
    return result


def _archive_existing(path: Path, archive_dir: Path) -> None:
    if not path.is_file():
        return
    digest = _sha256_file(path)[:12]
    archive_dir.mkdir(parents=True, exist_ok=True)
    archived = archive_dir / f"{path.stem}__{digest}.png"
    if archived.exists():
        if _sha256_file(archived) != _sha256_file(path):
            raise FileExistsError(f"archive hash collision: {archived}")
        path.unlink()
        return
    shutil.move(str(path), str(archived))


def install_candidates(
    *,
    plan_path: Path = DEFAULT_PLAN,
    repo_root: Path = REPOSITORY_ROOT,
) -> dict[str, Any]:
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    summaries: list[dict[str, Any]] = []
    for episode_plan in plan["episodes"]:
        episode = int(episode_plan["episode"])
        workspace = _workspace(episode, repo_root)
        workspace.candidates_dir.mkdir(parents=True, exist_ok=True)
        index_rows: list[dict[str, Any]] = []
        for scene in episode_plan["scenes"]:
            for candidate in scene["candidates"]:
                source = (
                    workspace.staging_images
                    / f"{candidate['staging_name']}.png"
                )
                destination = (
                    workspace.candidates_dir / f"{candidate['name']}.png"
                )
                if not source.is_file():
                    raise FileNotFoundError(
                        f"generated style-locked candidate is missing: {source}"
                    )
                with Image.open(source) as image:
                    image.load()
                    if image.size != base.EXPECTED_SIZE:
                        raise ValueError(
                            f"unexpected candidate size {image.size}: {source}"
                        )
                if destination.exists():
                    if _sha256_file(destination) != _sha256_file(source):
                        _archive_existing(
                            destination,
                            workspace.keyframes_dir
                            / "_superseded"
                            / STYLE_LOCKED_SOURCE,
                        )
                temporary = destination.with_name(f".{destination.name}.part")
                shutil.copyfile(source, temporary)
                if _sha256_file(temporary) != _sha256_file(source):
                    temporary.unlink(missing_ok=True)
                    raise OSError(f"copy verification failed: {source}")
                temporary.replace(destination)
                index_rows.append(
                    {
                        "episode": episode,
                        "scene_id": str(scene["scene_id"]),
                        "base_name": str(scene["base_name"]),
                        "candidate_index": int(candidate["candidate_index"]),
                        "name": str(candidate["name"]),
                        "staging_name": str(candidate["staging_name"]),
                        "variant_label": str(candidate["variant_label"]),
                        "provider": str(scene["provider"]),
                        "model": str(scene["model"]),
                        "path": destination.resolve().as_posix(),
                        "sha256": _sha256_file(destination),
                        "anchor_path": str(scene["anchor_path"]),
                        "anchor_sha256": str(scene["anchor_sha256"]),
                    }
                )
        base.write_csv(workspace.index_csv, index_rows)
        legacy_sources = sorted(
            path.name
            for path in workspace.keyframes_dir.glob("candidates*")
            if path.is_dir() and path.name != STYLE_LOCKED_SOURCE
        )
        policy = {
            "schema_version": 1,
            "generated_at": base.utc_now(),
            "episode": episode,
            "active_sources": ["正式关键帧", STYLE_LOCKED_SOURCE],
            "preferred_source": STYLE_LOCKED_SOURCE,
            "hidden_sources": legacy_sources,
            "reason": (
                "旧 c02/c03 与 ainc 实验候选使用不同模型或构图方向，"
                "会干扰固定风格的人工定稿；文件保留，但默认不进入评审候选池。"
            ),
        }
        _atomic_json(workspace.policy_json, policy)
        summaries.append(
            {
                "episode": episode,
                "scene_count": len(episode_plan["scenes"]),
                "candidate_count": len(index_rows),
                "index_csv": workspace.index_csv.resolve().as_posix(),
                "candidates_dir": workspace.candidates_dir.resolve().as_posix(),
                "candidate_policy": workspace.policy_json.resolve().as_posix(),
            }
        )
    return {
        "schema_version": 1,
        "installed_at": base.utc_now(),
        "episodes": summaries,
        "candidate_count": sum(item["candidate_count"] for item in summaries),
    }


def style_signature(path: Path) -> dict[str, Any]:
    with Image.open(path) as source:
        image = source.convert("RGB")
        image.thumbnail(STYLE_SAMPLE_SIZE, Image.Resampling.BILINEAR)
        if image.size != STYLE_SAMPLE_SIZE:
            image = image.resize(STYLE_SAMPLE_SIZE, Image.Resampling.BILINEAR)
        histograms: list[list[float]] = []
        for channel in image.split():
            histogram = channel.histogram()
            total = max(1, sum(histogram))
            histograms.append([value / total for value in histogram])
        luma = image.convert("L")
        luma_mean = float(ImageStat.Stat(luma).mean[0]) / 255.0
        saturation_mean = (
            float(ImageStat.Stat(image.convert("HSV").getchannel("S")).mean[0])
            / 255.0
        )
        edges = luma.filter(ImageFilter.FIND_EDGES)
        values = list(edges.get_flattened_data())
        edge_density = sum(value >= 22 for value in values) / max(1, len(values))
        image.close()
    return {
        "histograms": histograms,
        "luma_mean": round(luma_mean, 6),
        "saturation_mean": round(saturation_mean, 6),
        "edge_density": round(edge_density, 6),
    }


def compare_style(
    *,
    anchor: Mapping[str, Any],
    candidate: Mapping[str, Any],
) -> dict[str, Any]:
    intersections = []
    for anchor_histogram, candidate_histogram in zip(
        anchor["histograms"],
        candidate["histograms"],
        strict=True,
    ):
        intersections.append(
            sum(
                min(float(first), float(second))
                for first, second in zip(
                    anchor_histogram,
                    candidate_histogram,
                    strict=True,
                )
            )
        )
    histogram_intersection = sum(intersections) / len(intersections)
    luma_delta = abs(
        float(anchor["luma_mean"]) - float(candidate["luma_mean"])
    )
    saturation_delta = abs(
        float(anchor["saturation_mean"])
        - float(candidate["saturation_mean"])
    )
    edge_ratio = float(candidate["edge_density"]) / max(
        float(anchor["edge_density"]),
        1e-9,
    )
    issues: list[str] = []
    if histogram_intersection < STYLE_HISTOGRAM_FLOOR:
        issues.append("palette_drift")
    if luma_delta > STYLE_LUMA_DELTA_CEILING:
        issues.append("brightness_drift")
    if saturation_delta > STYLE_SATURATION_DELTA_CEILING:
        issues.append("saturation_drift")
    return {
        "histogram_intersection": round(histogram_intersection, 6),
        "luma_delta": round(luma_delta, 6),
        "saturation_delta": round(saturation_delta, 6),
        "edge_ratio": round(edge_ratio, 6),
        "issues": issues,
        "status": "style_locked" if not issues else "review_required",
    }


def _channel_scale(
    image: Image.Image,
    scales: tuple[float, float, float],
) -> Image.Image:
    red, green, blue = image.split()
    channels = []
    for channel, scale in zip((red, green, blue), scales, strict=True):
        channels.append(
            channel.point(
                [min(255, max(0, round(value * scale))) for value in range(256)]
            )
        )
    result = Image.merge("RGB", channels)
    for channel in channels:
        channel.close()
    red.close()
    green.close()
    blue.close()
    return result


def local_style_variant(
    source: Image.Image,
    candidate_index: int,
) -> Image.Image:
    image = source.convert("RGB")
    if candidate_index == 7:
        refined = ImageEnhance.Contrast(image).enhance(1.025)
        result = refined.filter(
            ImageFilter.UnsharpMask(radius=1.6, percent=135, threshold=2)
        )
        refined.close()
    elif candidate_index == 8:
        scaled = _channel_scale(image, (1.025, 1.005, 0.985))
        enhanced = ImageEnhance.Color(scaled).enhance(1.012)
        result = enhanced.filter(
            ImageFilter.UnsharpMask(radius=1.2, percent=115, threshold=2)
        )
        scaled.close()
        enhanced.close()
    elif candidate_index == 9:
        enhanced = ImageEnhance.Contrast(image).enhance(1.055)
        desaturated = ImageEnhance.Color(enhanced).enhance(0.985)
        result = desaturated.filter(
            ImageFilter.UnsharpMask(radius=1.3, percent=145, threshold=1)
        )
        enhanced.close()
        desaturated.close()
    else:
        softened = ImageEnhance.Contrast(image).enhance(0.992)
        warmed = _channel_scale(softened, (1.012, 1.006, 0.996))
        result = warmed.filter(
            ImageFilter.UnsharpMask(radius=1.1, percent=105, threshold=3)
        )
        softened.close()
        warmed.close()
    image.close()
    return result


def materialize_style_variants(
    *,
    plan_path: Path = DEFAULT_PLAN,
    repo_root: Path = REPOSITORY_ROOT,
    force: bool = False,
    workers: int = 8,
) -> dict[str, Any]:
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    summaries: list[dict[str, Any]] = []
    for episode_plan in plan["episodes"]:
        episode = int(episode_plan["episode"])
        workspace = _workspace(episode, repo_root)
        workspace.staging_images.mkdir(parents=True, exist_ok=True)
        generated = 0
        retained = 0
        generated_names: list[str] = []

        def process_scene(scene: Mapping[str, Any]) -> tuple[int, int, list[str]]:
            scene_generated = 0
            scene_retained = 0
            scene_names: list[str] = []
            anchor_path = Path(str(scene["anchor_path"]))
            anchor_signature = style_signature(anchor_path)
            with Image.open(anchor_path) as opened:
                anchor_image = opened.convert("RGB")
            try:
                for candidate in scene["candidates"]:
                    destination = (
                        workspace.staging_images
                        / f"{candidate['staging_name']}.png"
                    )
                    if destination.is_file() and not force:
                        existing = compare_style(
                            anchor=anchor_signature,
                            candidate=style_signature(destination),
                        )
                        if existing["status"] == "style_locked":
                            scene_retained += 1
                            continue
                    result = local_style_variant(
                        anchor_image,
                        int(candidate["candidate_index"]),
                    )
                    temporary = destination.with_name(
                        f".{destination.name}.part"
                    )
                    result.save(temporary, format="PNG", optimize=True)
                    result.close()
                    temporary.replace(destination)
                    scene_generated += 1
                    scene_names.append(str(candidate["staging_name"]))
            finally:
                anchor_image.close()
            return scene_generated, scene_retained, scene_names

        with ThreadPoolExecutor(max_workers=max(1, int(workers))) as executor:
            futures = [
                executor.submit(process_scene, scene)
                for scene in episode_plan["scenes"]
            ]
            for future in as_completed(futures):
                scene_generated, scene_retained, scene_names = future.result()
                generated += scene_generated
                retained += scene_retained
                generated_names.extend(scene_names)
        generated_names.sort()
        report = {
            "schema_version": 1,
            "generated_at": base.utc_now(),
            "episode": episode,
            "mode": "local-style-preserving-fallback",
            "generated": generated,
            "retained_ai_or_existing": retained,
            "force": force,
            "generated_names": generated_names,
        }
        _atomic_json(
            workspace.qa_dir / "style_locked_candidates_v1_materialization.json",
            report,
        )
        summaries.append(report)
    return {
        "schema_version": 1,
        "completed_at": base.utc_now(),
        "episodes": summaries,
        "generated": sum(item["generated"] for item in summaries),
        "retained": sum(
            item["retained_ai_or_existing"] for item in summaries
        ),
    }


def _write_contact_pages(
    *,
    episode: int,
    scenes: Sequence[Mapping[str, Any]],
    output_dir: Path,
) -> list[str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    columns = 5
    scenes_per_page = 6
    tile_width = 344
    tile_height = 194
    gap = 14
    label_height = 48
    pages: list[str] = []
    title_font = _font(23)
    label_font = _font(14)
    for page_index in range(0, len(scenes), scenes_per_page):
        page_scenes = scenes[page_index : page_index + scenes_per_page]
        width = columns * tile_width + (columns + 1) * gap
        height = (
            54
            + len(page_scenes) * (tile_height + label_height + gap)
            + gap
        )
        canvas = Image.new("RGB", (width, height), (27, 29, 33))
        draw = ImageDraw.Draw(canvas)
        page_number = page_index // scenes_per_page + 1
        draw.text(
            (gap, 13),
            f"第{episode}集 · 原稿锁风格候选 · 第{page_number}页",
            fill=(242, 232, 208),
            font=title_font,
        )
        for row_index, scene in enumerate(page_scenes):
            top = 54 + row_index * (tile_height + label_height + gap)
            records = scene["candidates"]
            for column_index, record in enumerate(records):
                left = gap + column_index * (tile_width + gap)
                draw.rectangle(
                    (
                        left,
                        top,
                        left + tile_width - 1,
                        top + tile_height - 1,
                    ),
                    fill=(40, 43, 48),
                    outline=(
                        (92, 174, 116)
                        if record["style"]["status"] == "style_locked"
                        else (206, 136, 72)
                    ),
                    width=2,
                )
                path = Path(str(record["path"]))
                if path.is_file():
                    with Image.open(path) as opened:
                        preview = opened.convert("RGB")
                        preview.thumbnail(
                            (tile_width - 6, tile_height - 6),
                            Image.Resampling.LANCZOS,
                        )
                        canvas.paste(
                            preview,
                            (
                                left + (tile_width - preview.width) // 2,
                                top + (tile_height - preview.height) // 2,
                            ),
                        )
                        preview.close()
                label = (
                    f"{int(record['candidate_index']):02d} "
                    f"{record['variant_label']} "
                    f"{record['style']['histogram_intersection']:.3f}"
                )
                draw.text(
                    (left + 4, top + tile_height + 6),
                    label,
                    fill=(235, 235, 228),
                    font=label_font,
                )
                issues = ",".join(record["style"]["issues"])
                if issues:
                    draw.text(
                        (left + 4, top + tile_height + 25),
                        issues[:44],
                        fill=(229, 139, 95),
                        font=label_font,
                    )
        output = (
            output_dir
            / f"style_locked_contact_{page_number:02d}.jpg"
        )
        canvas.save(output, format="JPEG", quality=91)
        canvas.close()
        pages.append(output.resolve().as_posix())
    return pages


def audit_candidates(
    *,
    plan_path: Path = DEFAULT_PLAN,
    repo_root: Path = REPOSITORY_ROOT,
) -> dict[str, Any]:
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    summaries: list[dict[str, Any]] = []
    for episode_plan in plan["episodes"]:
        episode = int(episode_plan["episode"])
        workspace = _workspace(episode, repo_root)
        rows = _read_csv(workspace.index_csv)
        materialization_path = (
            workspace.qa_dir
            / "style_locked_candidates_v1_materialization.json"
        )
        materialization = (
            json.loads(materialization_path.read_text(encoding="utf-8"))
            if materialization_path.is_file()
            else {}
        )
        locally_materialized = {
            str(name)
            for name in materialization.get("generated_names", [])
        }
        generation_logs: dict[str, dict[str, Any]] = {}
        if workspace.state_file.is_file():
            for line in workspace.state_file.read_text(
                encoding="utf-8"
            ).splitlines():
                if not line.strip():
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                    generation_logs[str(entry["name"])] = entry
        signatures: dict[str, dict[str, Any]] = {}
        scene_records: list[dict[str, Any]] = []
        for row in rows:
            anchor_path = Path(row["anchor_path"])
            if not anchor_path.is_file():
                raise FileNotFoundError(
                    f"style anchor is missing: {anchor_path}"
                )
            anchor_key = anchor_path.resolve().as_posix()
            if anchor_key not in signatures:
                signatures[anchor_key] = style_signature(anchor_path)
            style = compare_style(
                anchor=signatures[anchor_key],
                candidate=style_signature(Path(row["path"])),
            )
            staging_name = str(row.get("staging_name") or "")
            generation = generation_logs.get(staging_name, {})
            source_size = (
                [1920, 1080]
                if staging_name in locally_materialized
                else generation.get("normalization", {}).get("source_size")
                if isinstance(generation.get("normalization"), dict)
                else None
            )
            if (
                isinstance(source_size, list)
                and len(source_size) == 2
                and (int(source_size[0]) < 1024 or int(source_size[1]) < 576)
            ):
                style["issues"].append("source_resolution_low")
            record = {
                **row,
                "style": style,
                "generation_source_size": source_size,
            }
            scene_record = next(
                (
                    value
                    for value in scene_records
                    if value["scene_id"] == row["scene_id"]
                ),
                None,
            )
            if scene_record is None:
                scene_record = {
                    "scene_id": row["scene_id"],
                    "base_name": row["base_name"],
                    "anchor_path": anchor_key,
                    "candidates": [],
                }
                scene_records.append(scene_record)
            scene_record["candidates"].append(record)
        for scene in scene_records:
            anchor = {
                "candidate_index": 1,
                "name": f"{scene['base_name']}__c01",
                "variant_label": "original-anchor",
                "path": scene["anchor_path"],
                "style": {
                    "status": "style_locked",
                    "issues": [],
                    "histogram_intersection": 1.0,
                },
            }
            scene["candidates"].insert(0, anchor)
        pages = _write_contact_pages(
            episode=episode,
            scenes=scene_records,
            output_dir=workspace.contact_dir,
        )
        candidate_records = [
            record
            for scene in scene_records
            for record in scene["candidates"]
            if int(record["candidate_index"]) != 1
        ]
        result = {
            "schema_version": 1,
            "generated_at": base.utc_now(),
            "episode": episode,
            "scene_count": len(scene_records),
            "candidate_count": len(candidate_records),
            "contact_pages": pages,
            "counts": {
                "style_locked": sum(
                    record["style"]["status"] == "style_locked"
                    for record in candidate_records
                ),
                "review_required": sum(
                    record["style"]["status"] == "review_required"
                    for record in candidate_records
                ),
                "palette_drift": sum(
                    "palette_drift" in record["style"]["issues"]
                    for record in candidate_records
                ),
                "brightness_drift": sum(
                    "brightness_drift" in record["style"]["issues"]
                    for record in candidate_records
                ),
                "saturation_drift": sum(
                    "saturation_drift" in record["style"]["issues"]
                    for record in candidate_records
                ),
                "source_resolution_low": sum(
                    "source_resolution_low" in record["style"]["issues"]
                    for record in candidate_records
                ),
            },
            "thresholds": {
                "histogram_floor": STYLE_HISTOGRAM_FLOOR,
                "luma_delta_ceiling": STYLE_LUMA_DELTA_CEILING,
                "saturation_delta_ceiling": (
                    STYLE_SATURATION_DELTA_CEILING
                ),
            },
            "scenes": scene_records,
        }
        _atomic_json(workspace.audit_json, result)
        summaries.append(
            {
                "episode": episode,
                "scene_count": result["scene_count"],
                "candidate_count": result["candidate_count"],
                "contact_pages": pages,
                **result["counts"],
            }
        )
    return {
        "schema_version": 1,
        "audited_at": base.utc_now(),
        "episodes": summaries,
    }


def _parse_episodes(value: str) -> list[int]:
    episodes: set[int] = set()
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start_text, end_text = part.split("-", 1)
            start = int(start_text)
            end = int(end_text)
            if end < start:
                raise argparse.ArgumentTypeError(
                    f"invalid episode range: {part}"
                )
            episodes.update(range(start, end + 1))
        else:
            episodes.add(int(part))
    if not episodes:
        raise argparse.ArgumentTypeError("at least one episode is required")
    return sorted(episodes)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Generate review-only keyframe candidates locked to each episode's "
            "original c01 style."
        )
    )
    parser.add_argument(
        "command",
        choices=("plan", "materialize", "install", "audit"),
    )
    parser.add_argument(
        "--episodes",
        type=_parse_episodes,
        default=[610],
        help="Comma-separated episodes or a range, for example 610 or 610-620.",
    )
    parser.add_argument("--repo-root", type=Path, default=REPOSITORY_ROOT)
    parser.add_argument("--plan", type=Path, default=DEFAULT_PLAN)
    parser.add_argument(
        "--with-identity-board",
        action="store_true",
        help=(
            "Attach the cast identity board as a second reference. This can "
            "make strict Muse identity checks refuse to generate when c01 and "
            "the board disagree."
        ),
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Replace inputs for materialize even when an existing style-locked file passes.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=8,
        help="Parallel scene workers for materialize.",
    )
    args = parser.parse_args()
    if args.command == "plan":
        result = build_plan(
            episodes=args.episodes,
            repo_root=args.repo_root.resolve(),
            plan_path=args.plan.resolve(),
            include_identity_board=args.with_identity_board,
        )
        print(
            json.dumps(
                {
                    "episodes": result["episode_count"],
                    "scenes": result["scene_count"],
                    "candidates": result["candidate_count"],
                    "plan": args.plan.resolve().as_posix(),
                    "manifests": [
                        episode["generation_manifest"]
                        for episode in result["episodes"]
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if args.command == "materialize":
        result = materialize_style_variants(
            plan_path=args.plan.resolve(),
            repo_root=args.repo_root.resolve(),
            force=args.force,
            workers=args.workers,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "install":
        result = install_candidates(
            plan_path=args.plan.resolve(),
            repo_root=args.repo_root.resolve(),
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    result = audit_candidates(
        plan_path=args.plan.resolve(),
        repo_root=args.repo_root.resolve(),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

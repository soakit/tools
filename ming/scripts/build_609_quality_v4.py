from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from PIL import Image, ImageDraw, ImageOps

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

try:
    from scripts import (
        build_609_quality as base_609,
        identity_qa,
        keyframe_qa,
        keyframe_qa_v3,
        portrait_assets,
    )
except ImportError:  # Direct CLI execution.
    import build_609_quality as base_609  # type: ignore[no-redef]
    import identity_qa  # type: ignore[no-redef]
    import keyframe_qa  # type: ignore[no-redef]
    import keyframe_qa_v3  # type: ignore[no-redef]
    import portrait_assets  # type: ignore[no-redef]


DEFAULT_SOURCE_ROOT = Path("productions/609_quality_v3")
DEFAULT_ROOT = Path("productions/609_quality_v4")
DEFAULT_PORTRAIT_ROOT = portrait_assets.portrait_library_root()
DEFAULT_NEW_HEADS = DEFAULT_PORTRAIT_ROOT / "assets" / "character_heads"
DEFAULT_NEW_HALVES = (
    DEFAULT_PORTRAIT_ROOT
    / "generated"
    / "identity_bootstrap_v2"
    / "selected_anchors_v2"
)
DEFAULT_NEW_FIGURES = DEFAULT_PORTRAIT_ROOT / "assets" / "character_figures_v1"
DEFAULT_LEGACY_FIGURES = Path("assets/character_figures_v1")
DEFAULT_ZHANG_CONG_PORTRAIT = (
    DEFAULT_PORTRAIT_ROOT / "character_refs" / "zhang_cong_portrait.jpg"
)
CANDIDATE_COUNT = 3
CANDIDATE_RENDERS = (
    ("new-api-image", "gpt-image-2.6-flare"),
    ("new-api-image", "gpt-image-2.6"),
    ("new-api-muse", "muse-image"),
)
MING_GONGBI_STYLE_PROMPT = (
    "整体采用的明代工笔漫画。二维手绘工笔漫画，细墨线勾勒，平涂与矿物色"
    "分层晕染，纸本设色质感，人物比例成人化，衣冠考究；全片统一二维绘制。"
)
MING_GONGBI_STYLE_NEGATIVE = (
    "三维CG,塑料质感,摄影景深,照片颗粒,写实皮肤,厚涂3D,游戏建模,"
    "赛璐珞动画混搭,画风漂移"
)
VIDEO_PROMPT_MAX_CHARS = 500
VIDEO_STYLE_LOCK = (
    "首帧严格锁定；保持明代工笔漫画、二维手绘、细墨线和平涂矿物色；"
    "禁止照片写实、三维CG、现代影视脸、换脸换装、新增人物、文字与水印；"
    "动作自然，镜头稳定。"
)
VIDEO_ROLE_LOCKS = {
    "xia_yan": (
        "夏言身份锁定：保持首帧清瘦长脸、灰黑长须、眼形、鼻梁、颧骨、"
        "黑纱帽与暗红首辅袍；不得年轻化、换脸或替换成其他官员。"
    ),
    "zeng_xian": (
        "曾铣身份锁定：保持首帧瘦长方脸、短须、黑色官帽、深蓝官袍与旧甲；"
        "不得年轻化、换脸或替换成普通士兵。"
    ),
    "yan_shifan": (
        "严世蕃身份锁定：保持首帧肥胖圆脸、浓眉短须和服饰；"
        "标志性浑浊独眼的位置与浑浊质感始终不变，不得恢复双眼、年轻化"
        "或替换为演员脸。"
    ),
    "lu_bing": (
        "陆炳身份锁定：保持首帧脸型、胡须、官帽、飞鱼服与绣春刀细节，"
        "不得替换为现代人物或其他官员。"
    ),
}
QUALITY_RETRY_INVARIANT = (
    "画面必须清晰，主体五官、手部、衣纹与建筑边缘细节明确，"
    "不得整体虚焦、涂抹或低清。"
)
STYLE_REPAIR_IDENTITY_INVARIANT = (
    "身份一致性：每名所列角色必须清楚可辨并与参考为同一人，不得换脸、"
    "混脸或互换身份；构图服从场景语义，远景和象征构图不强制放大所有人物。"
)
LEGACY_STYLE_PREFIXES = (
    (
        "高级明代历史漫画，二维赛璐珞与工笔融合，手绘墨线，平涂矿物色，"
        "朱砂红、青玉、赭石与暗钴蓝，成人比例，电影式透视，衣冠考究，纸纹轻。"
    ),
)
IDENTITY_LOCK_PROMPTS = {
    "yan_song": (
        "严嵩身份锁定：必须与同一剧集前面出现过的严嵩完全一致，年长男性，"
        "窄长脸、深眼窝、长须、黑纱帽、深色官袍；不得把脸替换成其他官员，"
        "不得混入严世蕃、陆炳或普通群演的五官。"
    ),
    "xia_yan": (
        "夏言身份锁定：必须与同一剧集前面出现过的夏言完全一致，年长文官，"
        "清瘦长脸、灰黑须、黑纱帽、暗红首辅袍；不得年轻化，不得替换成普通"
        "青年官员，也不得混入严嵩或曾铣的五官。"
    ),
    "zeng_xian": (
        "曾铣身份锁定：必须与同一剧集前面出现过的曾铣完全一致，成人武将，"
        "瘦长方脸、短须、黑色官帽、深蓝官袍与旧甲；不得替换成普通士兵，"
        "不得年轻化成路人脸，也不得混入严嵩或夏言的五官。"
    ),
}
SCENE_STYLE_REPAIR_PROMPTS = {
    "13": (
        "战马与人物轮廓必须由清晰墨线勾出，冲击动作使用二维漫画分层的平涂色块"
        "和明确方向线表现，不使用运动模糊、摄影景深、体积光或半写实厚涂。"
    ),
    "32": (
        "双人身份与画风硬约束：夏言必须年长、清瘦长脸、灰黑须、黑纱帽、"
        "暗红首辅袍；严嵩必须完全沿用参考图的年长五官、胡须和袍色；"
        "不得把两人服饰或脸部互换。所有人物使用清晰墨线和二维平涂色块，"
        "不使用照片光影、体积光或三维材质。夏言卷轴握持自然，手指完整，"
        "手腕与衣袖结构清楚。"
    ),
    "35": (
        "二维平涂阴影硬约束：阴影必须由二维平涂色块形成，不得使用真实摄影光影、"
        "体积光、景深虚化或三维皮肤；严嵩必须是同集前面出现过的年长窄长脸、"
        "深眼窝、长须、黑纱帽和深色官袍，嘴角只保留极轻冷笑。"
        "只呈现严嵩一人胸部以上，脸部占画面高度至少一半，"
        "不要出现手部、桌面或中景群像。"
    ),
    "39": (
        "二维朝堂硬约束：内侍、诏书、衣袖、官员和烛台都用清晰墨线勾边，"
        "面容与袍服使用二维平涂色块；烛影变化只用二维明暗色块表现，"
        "不使用体积光、柔和写实阴影或浅景深。跪接者必须是前面镜头中的严嵩。"
    ),
    "52": (
        "全景身份硬约束：全景中仍必须清楚保留曾铣的五官与标志性帽须，"
        "不要用普通士兵脸替代；人物、城墙、营帐与士兵都用清晰墨线和"
        "二维平涂矿物色表现，不使用半写实数码厚涂、体积光或摄影景深。"
    ),
    "60": (
        "二维夜景硬约束：全画面使用清晰墨线、平涂色块和矿物色，不使用摄影体积光、"
        "景深或三维CG质感。人物只作为远景剪影，必须位于城墙下方而不是墙顶；"
        "快马与密封诏令处于前景，道路从画面下方连续穿过城门延伸向远方。"
    ),
}
SCENE_STYLE_REPAIR_NEGATIVES = {
    "13": "运动模糊,摄影景深,体积光,半写实厚涂,电影感光晕",
    "32": "照片光影,体积光,三维材质,服饰互换,年轻夏言,普通官员脸",
    "35": "照片光影,体积光,景深虚化,三维皮肤,游戏概念图,半写实厚涂,年轻脸,胖脸,中景,半身,手部",
    "39": "体积光,柔和写实阴影,浅景深,三维材质,照片质感,模糊,错脸",
    "52": "普通士兵替代,半写实数码厚涂,体积光,摄影景深,错帽,错须",
    "60": "摄影体积光,景深,三维CG,城墙顶站立,人物正脸特写,道路断头,封死城门",
}
GROUP_IDENTITY_INVARIANT = (
    "群像身份硬约束：每张脸完整无遮挡并朝向镜头，脸部占画面高度至少16%；"
    "参考图按角色逐一对应，严禁借脸、融脸或互换身份。"
)
RETRY_FACE_INVARIANT = (
    "身份重绘硬约束：每名要求识别的角色都必须有清晰可辨的正脸或四分之三正脸，"
    "不得由路人面孔替代；主角色脸部无遮挡并占画面高度至少12%，"
    "分屏或远景中也要独立呈现完整脸部。"
)
EXPECTED_SCENES = 60
REFERENCE_KINDS = ("head", "half", "full")
VIDEO_MANIFESTS_REQUIRING_APPROVAL = {
    "video_a_v4.csv",
    "video_b_v4.csv",
    "video_c_v2.csv",
    "video_c_v3.csv",
    "video_c_v4.csv",
}

ROLE_STAGE = {
    "yan_song": "elder",
    "yan_shifan": "prime",
    "lu_bing": "prime",
    "xia_yan": "elder",
    "zeng_xian": "prime",
    "jiajing": "prime",
    "chou_luan": "decline",
    "zhang_cong": "elder",
}

ROLE_HEAD_STEM = {
    "yan_song": "yan_song_elder",
    "yan_shifan": "yan_shifan_prime",
    "lu_bing": "lu_bing_prime",
    "xia_yan": "xia_yan_elder",
    "zeng_xian": "zeng_xian_prime",
    "jiajing": "jiajing_prime",
    "chou_luan": "chou_luan_prime",
    "zhang_cong": "zhang_cong_elder",
}

ROLE_FIGURE_STEM = {
    "yan_song": "yan_song_elder",
    "yan_shifan": "yan_shifan_prime",
    "lu_bing": "lu_bing_prime",
    "xia_yan": "xia_yan_elder",
    "zeng_xian": "zeng_xian_prime",
    "jiajing": "jiajing_prime",
    "chou_luan": "chou_luan_prime",
    "zhang_cong": "zhang_cong_elder",
}

ROLE_DISPLAY_NAME = {
    "yan_song": "严嵩",
    "yan_shifan": "严世蕃",
    "lu_bing": "陆炳",
    "xia_yan": "夏言",
    "zeng_xian": "曾铣",
    "jiajing": "嘉靖帝",
    "chou_luan": "仇鸾",
    "zhang_cong": "张璁",
}

REFERENCE_KIND_LABEL = {
    "head": "头图裁切",
    "half": "半身图",
    "full": "全身图",
}

FULL_BODY_CUES = (
    "全身",
    "沿石阶",
    "稳步前行",
    "策马",
    "骑马",
    "骑手",
    "骑阵",
    "马匹",
    "冲锋",
    "疾驰",
    "奔跑",
    "奔向",
    "下马",
    "跪下",
    "跪着",
    "倒地",
    "衣摆",
    "衣袍",
    "披风",
    "队列",
    "军阵",
    "列阵",
    "战场",
    "围攻",
    "追逐",
    "逃奔",
    "逃亡",
    "步出",
    "步入",
    "走入",
    "走进",
    "站在",
    "站在城",
    "登上",
)

HEAD_CUES = (
    "特写",
    "面部近景",
    "胸像",
    "脸占",
    "半身特写",
    "情绪近景",
)

_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def _merge_prompt_terms(value: str, required: str, separator: str = ",") -> str:
    terms = [term.strip() for term in value.split(separator) if term.strip()]
    for term in required.split(separator):
        normalized = term.strip()
        if normalized and normalized not in terms:
            terms.append(normalized)
    return separator.join(terms)


def apply_style_contract(
    scene_id: str,
    prompt: str,
    negative_prompt: str,
) -> tuple[str, str]:
    scene_text = str(prompt or "").strip()
    if scene_text.startswith(MING_GONGBI_STYLE_PROMPT):
        scene_text = scene_text[len(MING_GONGBI_STYLE_PROMPT) :].lstrip()
    elif scene_text.startswith("整体采用的明代工笔漫画"):
        sentence_end = scene_text.find("。")
        if 0 <= sentence_end < 80:
            scene_text = scene_text[sentence_end + 1 :].lstrip()
    if scene_text.startswith("高级明代历史漫画"):
        marker = "纸纹轻。"
        marker_index = scene_text.find(marker)
        if 0 <= marker_index <= len(LEGACY_STYLE_PREFIXES[0]):
            scene_text = scene_text[marker_index + len(marker) :].lstrip()
        else:
            sentence_end = scene_text.find("。")
            if 0 <= sentence_end <= len(LEGACY_STYLE_PREFIXES[0]):
                scene_text = scene_text[sentence_end + 1 :].lstrip()
    if str(scene_id).zfill(2) == "60":
        camera_rule = (
            "道路必须连续、清晰地从近景穿过城门延伸向远方，"
            "快马所在宫道不得在中途消失，"
            "道路两侧边界与地面透视保持完整，不得在城墙处形成断头或封死空间。"
        )
        if camera_rule not in scene_text:
            scene_text = f"{scene_text}{camera_rule}"
    normalized_scene_id = str(scene_id).zfill(2)
    scene_style_prompt = SCENE_STYLE_REPAIR_PROMPTS.get(normalized_scene_id)
    if scene_style_prompt and scene_style_prompt not in scene_text:
        scene_text = f"{scene_text}{scene_style_prompt}"
    negative = _merge_prompt_terms(
        str(negative_prompt or "").strip(),
        MING_GONGBI_STYLE_NEGATIVE,
    )
    if str(scene_id).zfill(2) == "60":
        negative = _merge_prompt_terms(
            negative,
            "断头路,道路断口,封死城门,空间错位,悬浮建筑",
        )
    scene_negative = SCENE_STYLE_REPAIR_NEGATIVES.get(normalized_scene_id)
    if scene_negative:
        negative = _merge_prompt_terms(negative, scene_negative)
    return f"{MING_GONGBI_STYLE_PROMPT}{scene_text}", negative


def apply_identity_contract(prompt: str, role_ids: Sequence[str]) -> str:
    result = str(prompt or "").strip()
    for role_id in role_ids:
        invariant = IDENTITY_LOCK_PROMPTS.get(str(role_id))
        if invariant and invariant not in result:
            result = f"{result} {invariant}".strip()
    return result


def apply_video_contract(prompt: str, role_ids: Sequence[str]) -> str:
    result = str(prompt or "").strip()
    additions = [VIDEO_STYLE_LOCK]
    additions.extend(
        VIDEO_ROLE_LOCKS[role_id]
        for role_id in role_ids
        if role_id in VIDEO_ROLE_LOCKS
    )
    for invariant in additions:
        if invariant not in result:
            result = f"{result}{invariant}".strip()
    if len(result) > VIDEO_PROMPT_MAX_CHARS:
        raise ValueError(
            f"v4 video prompt exceeds {VIDEO_PROMPT_MAX_CHARS} characters: "
            f"{len(result)}"
        )
    return result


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


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _write_csv(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    if not rows:
        raise ValueError("cannot write an empty CSV")
    fieldnames: list[str] = []
    for row in rows:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.part")
    try:
        with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            for row in rows:
                writer.writerow({key: row.get(key, "") for key in fieldnames})
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def classify_reference_kind(text: str) -> str:
    normalized = " ".join(str(text or "").split())
    if any(cue in normalized for cue in FULL_BODY_CUES):
        return "full"
    if any(cue in normalized for cue in HEAD_CUES):
        return "head"
    return "half"


def classify_scene_reference_kind(text: str, cast_size: int) -> str:
    kind = classify_reference_kind(text)
    if cast_size > 1 and kind == "half":
        return "head"
    return kind


def build_candidate_rows(
    scenes: Sequence[Mapping[str, Any]],
    *,
    candidate_count: int = CANDIDATE_COUNT,
) -> list[dict[str, Any]]:
    if candidate_count != CANDIDATE_COUNT:
        raise ValueError(f"v4 requires exactly {CANDIDATE_COUNT} candidates")
    rows: list[dict[str, Any]] = []
    for scene in scenes:
        base = dict(scene)
        base_name = str(base["name"])
        for candidate_index in range(1, candidate_count + 1):
            row = dict(base)
            row["name"] = f"{base_name}__c{candidate_index:02d}"
            row["candidate_index"] = candidate_index
            row["provider"], row["model"] = CANDIDATE_RENDERS[candidate_index - 1]
            rows.append(row)
    return rows


def _candidate_status(candidate: Mapping[str, Any]) -> int:
    technical = str(candidate.get("technical_status") or "")
    identity = str(candidate.get("identity_status") or "")
    reference = str(candidate.get("reference_status") or "accepted")
    if technical != "ok" or reference != "accepted":
        return 0
    if identity in {"approved", "accepted"}:
        return 3
    if identity in {"review_required", "hidden"}:
        return 2
    return 0


def _candidate_score(candidate: Mapping[str, Any]) -> tuple[float, float, float, int]:
    return (
        float(candidate.get("identity_score") or 0.0),
        float(candidate.get("identity_margin") or 0.0),
        float(candidate.get("visual_score") or 0.0),
        int(candidate.get("candidate_index") or 0),
    )


def select_best_candidate(
    candidates: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    if not candidates:
        raise ValueError("candidate selection requires at least one candidate")
    ranked = sorted(
        candidates,
        key=lambda item: (_candidate_status(item), _candidate_score(item)),
        reverse=True,
    )
    selected = dict(ranked[0])
    selected["usable"] = _candidate_status(selected) > 0
    return selected


def requires_approved_keyframes(manifest: Path) -> bool:
    return manifest.name.lower() in VIDEO_MANIFESTS_REQUIRING_APPROVAL


def selection_artifact_prefix(candidate_subdir: Path) -> str:
    name = candidate_subdir.name.lower()
    if "round3" in name:
        return "candidate_round3"
    if "pilot" in name:
        return "pilot_candidate"
    if "style_repair" in name:
        return "candidate_style_repair"
    return "candidate"


def selection_scene_ids(candidate_subdir: Path) -> set[str] | None:
    return (
        set(keyframe_qa_v3.EXPECTED_PILOT_SCENES)
        if "pilot" in candidate_subdir.name.lower()
        else None
    )


def _save_png(image: Image.Image, output: Path) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.{os.getpid()}.part")
    try:
        image.save(temporary, format="PNG")
        os.replace(temporary, output)
    finally:
        if temporary.exists():
            temporary.unlink()
    return output


def _canonical_head(source: Path, output: Path) -> Path:
    with Image.open(source) as opened:
        opened.load()
        image = opened.convert("RGB")
    try:
        normalized = ImageOps.fit(
            image,
            identity_qa.CANONICAL_HEAD_ASSET_DIMENSIONS,
            method=Image.Resampling.LANCZOS,
        )
        try:
            return _save_png(normalized, output)
        finally:
            normalized.close()
    finally:
        image.close()


def _face_focus_reference(
    source: Path,
    output: Path,
    model_dir: Path,
) -> Path:
    if output.is_file():
        return output
    _ensure_models(model_dir)
    detector = identity_qa._onnx_session(model_dir / identity_qa.YUNET["name"])
    with Image.open(source) as opened:
        opened.load()
        image = opened.convert("RGB")
    try:
        detections = identity_qa.detect_faces(
            image,
            detector,
            score_threshold=0.80,
            min_face_pixels=32,
        )
        if not detections:
            raise ValueError(f"head reference contains no detectable face: {source}")
        bbox = max(
            detections,
            key=lambda detection: (
                detection.bbox[2] - detection.bbox[0]
            )
            * (detection.bbox[3] - detection.bbox[1]),
        ).bbox
        left, top, right, bottom = bbox
        width = max(1.0, right - left)
        height = max(1.0, bottom - top)
        center_x = (left + right) / 2.0
        center_y = (top + bottom) / 2.0
        side = max(width * 1.9, height * 1.7)
        crop_left = max(0, round(center_x - side / 2.0))
        crop_top = max(0, round(center_y - side * 0.44))
        crop_right = min(image.width, round(crop_left + side))
        crop_bottom = min(image.height, round(crop_top + side))
        if crop_right - crop_left < side:
            crop_left = max(0, crop_right - round(side))
        if crop_bottom - crop_top < side:
            crop_top = max(0, crop_bottom - round(side))
        cropped = image.crop((crop_left, crop_top, crop_right, crop_bottom))
        try:
            normalized = ImageOps.fit(
                cropped,
                (768, 768),
                method=Image.Resampling.LANCZOS,
            )
            try:
                return _save_png(normalized, output)
            finally:
                normalized.close()
        finally:
            cropped.close()
    finally:
        image.close()


def _resolve_figure(
    role_id: str,
    new_figures: Path,
    legacy_figures: Path,
) -> Path:
    stem = ROLE_FIGURE_STEM[role_id]
    for directory in (new_figures, legacy_figures):
        candidate = directory / f"{stem}.png"
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"full-body figure is missing for {role_id}: {stem}.png")


def _resolve_role_asset(
    role_id: str,
    root: Path,
    *,
    kind: str,
) -> Path:
    stems = ROLE_HEAD_STEM if kind in {"head", "half"} else ROLE_FIGURE_STEM
    path = root / f"{stems[role_id]}.png"
    if path.is_file():
        return path
    raise FileNotFoundError(f"{kind}-body character asset is missing: {path}")


def _materialize_character_references(
    root: Path,
    *,
    new_heads: Path,
    new_halves: Path,
    new_figures: Path,
    legacy_figures: Path,
) -> tuple[dict[str, dict[str, Path]], dict[str, Any]]:
    references_by_kind: dict[str, dict[str, Path]] = {
        kind: {} for kind in REFERENCE_KINDS
    }
    entries: list[dict[str, Any]] = []
    for role_id in ROLE_STAGE:
        sources = {
            "head": _resolve_role_asset(role_id, new_heads, kind="head"),
            "half": _resolve_role_asset(role_id, new_halves, kind="half"),
            "full": _resolve_figure(
                role_id,
                new_figures,
                legacy_figures,
            ),
        }
        for kind, source in sources.items():
            digest = _sha256(source)
            references_by_kind[kind][role_id] = source
            entries.append(
                {
                    "role_id": role_id,
                    "kind": kind,
                    "source": str(source),
                    "source_sha256": digest,
                    "output": str(source),
                    "sha256": digest,
                }
            )
    manifest = {
        "schema_version": 1,
        "portrait_source": str(new_heads.parent.parent),
        "sources": {
            "head": str(new_heads),
            "half": str(new_halves),
            "full": str(new_figures),
            "legacy_full": str(legacy_figures),
        },
        "selection_policy": {
            "head": "approved head composition for close and emotional shots",
            "half": "approved head-through-waist anchor for medium shots",
            "full": "approved full-body figure for locomotion, costume, and staging",
        },
        "entries": entries,
    }
    _atomic_json(root / "references" / "reference_manifest.json", manifest)
    return references_by_kind, manifest


def _reference_note(
    cast: Sequence[Mapping[str, Any]],
    kinds: Mapping[str, str],
) -> str:
    labels = []
    for index, member in enumerate(cast, 1):
        role_id = str(member.get("role_id") or "")
        kind = REFERENCE_KIND_LABEL[kinds[role_id]]
        labels.append(
            f"[图{index}]={ROLE_DISPLAY_NAME[role_id]}（{kind}）"
        )
    if not labels:
        return ""
    return (
        "参考图景别与用途："
        + "，".join(labels)
        + "。只参考身份、年龄、五官、发型、服装与体型；"
        "不得复制参考图背景、灰色底、站姿、分栏、拼贴或边框。"
    )


def _make_reference_board(
    references: Sequence[Path],
    output: Path,
) -> Path | None:
    if not references:
        return None
    tile_width, tile_height = 640, 360
    columns = 2 if len(references) > 1 else 1
    rows = math.ceil(len(references) / columns)
    board = Image.new(
        "RGB",
        (tile_width * columns, tile_height * rows),
        (39, 39, 37),
    )
    try:
        for index, reference in enumerate(references):
            with Image.open(reference) as opened:
                opened.load()
                image = opened.convert("RGB")
            try:
                contained = ImageOps.contain(
                    image,
                    (tile_width, tile_height),
                    method=Image.Resampling.LANCZOS,
                )
                try:
                    x = (index % columns) * tile_width
                    y = (index // columns) * tile_height
                    x += (tile_width - contained.width) // 2
                    y += (tile_height - contained.height) // 2
                    board.paste(contained, (x, y))
                finally:
                    contained.close()
            finally:
                image.close()
        return _save_png(board, output)
    finally:
        board.close()


def _ensure_models(model_dir: Path) -> None:
    for spec in (identity_qa.YUNET, identity_qa.SFACE):
        identity_qa.ensure_model(
            model_dir / str(spec["name"]),
            url=str(spec["url"]),
            expected_bytes=int(spec["bytes"]),
            expected_sha256=str(spec["sha256"]),
        )


def _face_crop(
    canonical_head: Path,
    output: Path,
    model_dir: Path,
) -> Path:
    _ensure_models(model_dir)
    detector = identity_qa._onnx_session(model_dir / identity_qa.YUNET["name"])
    with Image.open(canonical_head) as opened:
        opened.load()
        image = opened.copy()
    try:
        detections = identity_qa.detect_faces(
            image,
            detector,
            score_threshold=identity_qa.IDENTITY_REVIEW_FLOOR["detector_score"],
            min_face_pixels=identity_qa.IdentityThresholds().min_face_pixels,
        )
        if len(detections) != 1:
            raise ValueError(
                f"new canonical head must contain one face: {canonical_head}; "
                f"found {len(detections)}"
            )
        aligned = identity_qa.align_face(image, detections[0].landmarks)
        try:
            return _save_png(aligned, output)
        finally:
            aligned.close()
    finally:
        image.close()


def _build_identity_assets(
    root: Path,
    head_root: Path,
    model_dir: Path,
) -> dict[str, Any]:
    identity_dir = root / "identity"
    canonical_dir = identity_dir / "canonical_heads"
    source_dir = identity_dir / "source_portraits"
    crop_dir = identity_dir / "face_crops"
    entries: list[dict[str, Any]] = []
    embeddings: dict[str, Any] = {}
    embedding_session = None
    _ensure_models(model_dir)
    embedding_session = identity_qa._onnx_session(
        model_dir / identity_qa.SFACE["name"]
    )
    for role_id in ROLE_STAGE:
        source = _resolve_role_asset(role_id, head_root, kind="head")
        canonical = _canonical_head(source, canonical_dir / f"{role_id}.png")
        if role_id == "zhang_cong":
            source_record = DEFAULT_ZHANG_CONG_PORTRAIT
        else:
            source_record = _canonical_head(source, source_dir / f"{role_id}.png")
        crop = _face_crop(canonical, crop_dir / f"{role_id}.png", model_dir)
        with Image.open(crop) as crop_image:
            embeddings[role_id] = identity_qa._sface_embedding(
                crop_image,
                embedding_session,
            )
        entries.append(
            {
                "role_id": role_id,
                "display_name": ROLE_DISPLAY_NAME[role_id],
                "stage_id": ROLE_STAGE[role_id],
                "source_status": (
                    "historical_portrait"
                    if role_id == "zhang_cong"
                    else "existing_stylized_head"
                ),
                "source_portrait": _manifest_reference_path(
                    identity_dir,
                    source_record,
                ),
                "source_sha256": _sha256(source_record),
                "source_portrait_sha256": _sha256(source_record),
                "external_source_approved": role_id == "zhang_cong",
                "canonical_head": canonical.relative_to(identity_dir).as_posix(),
                "canonical_head_sha256": _sha256(canonical),
                "face_crop": crop.relative_to(identity_dir).as_posix(),
                "face_crop_sha256": _sha256(crop),
                "approved_at": _utc_now() if role_id == "zhang_cong" else None,
            }
        )
    role_ids = list(ROLE_STAGE)
    matrix = [
        [
            identity_qa.cosine_similarity(embeddings[first], embeddings[second])
            for second in role_ids
        ]
        for first in role_ids
    ]
    impostor_scores = [
        matrix[first][second]
        for first in range(len(role_ids))
        for second in range(len(role_ids))
        if first != second
    ]
    genuine_scores = [1.0 for _ in role_ids]
    margins = {
        role_id: 1.0
        - max(
            matrix[index][other]
            for other in range(len(role_ids))
            if other != index
        )
        for index, role_id in enumerate(role_ids)
    }
    thresholds = identity_qa.calibrate_thresholds(
        impostor_scores=impostor_scores,
        genuine_scores=genuine_scores,
        canonical_impostor_margins=margins,
    )
    thresholds.update(
        {
            "review_min_cosine": 0.40,
            "review_min_margin": 0.005,
            "review_detector_score": 0.80,
        }
    )
    _atomic_json(
        identity_dir / "identity_manifest.json",
        {"schema_version": 1, "roles": entries},
    )
    _atomic_json(
        identity_dir / "pairwise_similarity.json",
        {
            "schema_version": 1,
            "roles": role_ids,
            "matrix": matrix,
            "thresholds": thresholds,
        },
    )
    report = {
        "schema_version": 1,
        "status": "complete",
        "generated_at": _utc_now(),
        "source": str(head_root),
        "thresholds": thresholds,
        "roles": role_ids,
        "max_impostor_similarity": max(impostor_scores),
    }
    _atomic_json(identity_dir / "identity_baseline_report.json", report)
    return report


def _scene_cast(scene: Mapping[str, Any]) -> list[dict[str, Any]]:
    cast = []
    for member in scene.get("cast", []):
        if not isinstance(member, Mapping):
            continue
        cast.append(
            {
                "role_id": str(member.get("role_id") or ""),
                "stage_id": str(member.get("stage_id") or ""),
                "screen_order": int(member.get("screen_order") or 0),
                "prominence": str(member.get("prominence") or ""),
            }
        )
    return sorted(cast, key=lambda member: member["screen_order"])


def _manifest_reference_path(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def build_keyframe_rows(
    root: Path,
    scenes: Sequence[Mapping[str, Any]],
    references_by_kind: Mapping[str, Mapping[str, Path]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    keyframe_rows: list[dict[str, Any]] = []
    scene_casts: list[dict[str, Any]] = []
    for scene in scenes:
        cast = _scene_cast(scene)
        requirements = scene.get("scene_requirements", {})
        description = str(
            requirements.get("image_description")
            if isinstance(requirements, Mapping)
            else scene.get("prompt")
        ) or str(scene.get("prompt") or "")
        kind = classify_scene_reference_kind(description, len(cast))
        kinds = {member["role_id"]: kind for member in cast}
        references = [
            references_by_kind[kinds[member["role_id"]]][member["role_id"]]
            for member in cast
        ]
        board = _make_reference_board(
            references,
            root / "references" / "boards" / f"{scene['scene_id']}.png",
        )
        prompt, negative_prompt = apply_style_contract(
            str(scene["scene_id"]),
            str(scene.get("prompt") or ""),
            str(scene.get("negative_prompt") or ""),
        )
        if len(cast) >= 3 and GROUP_IDENTITY_INVARIANT not in prompt:
            prompt = f"{prompt} {GROUP_IDENTITY_INVARIANT}".strip()
        note = _reference_note(cast, kinds)
        if note and note not in prompt:
            prompt = f"{prompt} {note}".strip()
        prompt = apply_identity_contract(
            prompt,
            [member["role_id"] for member in cast],
        )
        row = {
            "name": f"{scene['scene_id']}_{scene['title']}",
            "scene_id": scene["scene_id"],
            "prompt": prompt,
            "size": "1920*1080",
            "negative_prompt": negative_prompt,
            "ref_image": (
                board.relative_to(root).as_posix() if board is not None else ""
            ),
            "ref_sha256": _sha256(board) if board is not None else "",
            "ref_images_json": json.dumps(
                [_manifest_reference_path(root, path) for path in references],
                ensure_ascii=False,
            ),
            "ref_images_sha256_json": json.dumps(
                [_sha256(path) for path in references],
                ensure_ascii=False,
            ),
            "ref_kind_json": json.dumps(
                kinds,
                ensure_ascii=False,
                sort_keys=True,
            ),
            "provider": "new-api-image",
            "model": "gpt-image-2.6-flare",
            "ref_roles_json": json.dumps(
                [member["role_id"] for member in cast],
                ensure_ascii=False,
            ),
            "cast_json": json.dumps(cast, ensure_ascii=False),
            "identity_visibility": str(scene.get("identity_visibility") or ""),
            "allowed_extra_people": str(scene.get("allowed_extra_people") or ""),
        }
        keyframe_rows.append(row)
        scene_casts.append(
            {
                "scene_id": scene["scene_id"],
                "members": cast,
                "identity_visibility": row["identity_visibility"],
                "allowed_extra_people": row["allowed_extra_people"],
            }
        )
    return keyframe_rows, scene_casts


def _scene_cast_lookup(
    scene_casts: Mapping[str, Any],
) -> dict[str, Mapping[str, Any]]:
    if isinstance(scene_casts.get("scenes"), list):
        return {
            str(scene["scene_id"]): scene
            for scene in scene_casts["scenes"]
            if isinstance(scene, Mapping) and scene.get("scene_id") is not None
        }
    return {
        str(scene_id): scene
        for scene_id, scene in scene_casts.items()
        if isinstance(scene, Mapping)
    }


def _scene_role_ids(scene: Mapping[str, Any]) -> list[str]:
    members = scene.get("members")
    if not isinstance(members, list):
        return []
    role_ids: list[str] = []
    for member in members:
        if isinstance(member, Mapping):
            role_id = str(member.get("role_id") or "")
        else:
            role_id = str(member)
        if role_id and role_id not in role_ids:
            role_ids.append(role_id)
    return role_ids


def write_video_manifests(
    root: Path,
    shots: Sequence[Mapping[str, Any]],
    scene_casts: Mapping[str, Any],
    *,
    filename_suffix: str = "_v4",
) -> dict[str, Any]:
    if not filename_suffix or not filename_suffix.startswith("_"):
        raise ValueError("video manifest filename suffix must start with '_'")
    priorities = {
        "A": set(base_609.PRIORITY_A),
        "B": set(base_609.PRIORITY_B),
        "C": set(base_609.PRIORITY_C),
    }
    expected_counts = {"A": 75, "B": 42, "C": 25}
    cast_by_scene = _scene_cast_lookup(scene_casts)
    rows_by_shot = {int(row["shot"]): row for row in shots}
    if sorted(rows_by_shot) != list(range(1, 76)):
        raise ValueError("v4 video manifests require shots 1 through 75")

    counts: dict[str, int] = {}
    for version, selected in priorities.items():
        rows: list[dict[str, Any]] = []
        for shot_number in sorted(selected):
            shot = rows_by_shot[shot_number]
            scene_id = str(shot["scene_id"]).zfill(2)
            cast = cast_by_scene.get(scene_id, {})
            role_ids = _scene_role_ids(cast)
            raw_prompt = str(
                shot.get("video_prompt") or shot.get("prompt") or ""
            ).strip()
            prompt = apply_video_contract(raw_prompt, role_ids)
            rows.append(
                {
                    "name": str(shot["shot_id"]),
                    "prompt": prompt,
                    "duration": str(
                        shot.get("duration_api")
                        or base_609.requested_api_duration(
                            float(shot["duration_sec"])
                        )
                    ),
                    "size": "1920x1080",
                    "ref_image": str(shot["asset"]),
                }
            )
        if len(rows) != expected_counts[version]:
            raise ValueError(
                f"v4 {version} requires {expected_counts[version]} video rows, "
                f"found {len(rows)}"
            )
        _write_csv(root / f"video_{version}{filename_suffix}.csv", rows)
        counts[version] = len(rows)
    return {
        "status": "ready",
        "counts": counts,
        "manifests": {
            version: f"video_{version}{filename_suffix}.csv"
            for version in priorities
        },
    }


def prepare_production(
    root: Path,
    *,
    source_root: Path,
    new_heads: Path,
    new_halves: Path,
    new_figures: Path,
    legacy_figures: Path,
    model_dir: Path,
) -> dict[str, Any]:
    if root.exists() and any(root.iterdir()):
        raise ValueError(f"v4 production root is not empty: {root}")
    root.mkdir(parents=True, exist_ok=True)
    contracts_document = _read_json(source_root / "scene_contracts.json")
    scenes = contracts_document.get("scenes")
    if not isinstance(scenes, list) or len(scenes) != EXPECTED_SCENES:
        raise ValueError(
            f"source scene contracts must contain {EXPECTED_SCENES} scenes"
        )
    identity_report = _build_identity_assets(root, new_heads, model_dir)
    references_by_kind, reference_manifest = _materialize_character_references(
        root,
        new_heads=new_heads,
        new_halves=new_halves,
        new_figures=new_figures,
        legacy_figures=legacy_figures,
    )

    keyframe_rows, scene_casts = build_keyframe_rows(
        root,
        scenes,
        references_by_kind,
    )

    candidate_rows = build_candidate_rows(keyframe_rows)
    shots = _read_csv(source_root / "shots.csv")
    _write_csv(root / "keyframes.csv", keyframe_rows)
    _write_csv(root / "keyframes_candidates.csv", candidate_rows)
    _write_csv(root / "shots.csv", shots)
    _atomic_json(
        root / "scene_contracts.json",
        {
            **contracts_document,
            "pipeline_version": 4,
            "reference_selection": (
                "per-scene head, half-body, or full-body reference from the "
                "new character assets"
            ),
        },
    )
    _atomic_json(
        root / "scene_casts.json",
        {"schema_version": 1, "scenes": scene_casts},
    )
    video_report = write_video_manifests(root, shots, {"scenes": scene_casts})
    report = {
        "schema_version": 4,
        "episode": 609,
        "pipeline_version": 4,
        "created_at": _utc_now(),
        "source_root": str(source_root),
        "portrait_heads": str(new_heads),
        "portrait_halves": str(new_halves),
        "portrait_figures": str(new_figures),
        "reference_manifest": "references/reference_manifest.json",
        "reference_snapshot_sha256": hashlib.sha256(
            json.dumps(
                reference_manifest,
                ensure_ascii=False,
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest(),
        "new_figures": str(new_figures),
        "keyframes": len(keyframe_rows),
        "candidates": len(candidate_rows),
        "candidate_count_per_keyframe": CANDIDATE_COUNT,
        "video_tasks": video_report["counts"]["C"],
        "video_tasks_by_version": video_report["counts"],
        "identity": identity_report,
        "reference_kinds": {
            row["scene_id"]: json.loads(row["ref_kind_json"])
            for row in keyframe_rows
        },
    }
    _atomic_json(root / "_plan_report.json", report)
    return report


def repair_production_references(
    root: Path,
    *,
    source_root: Path,
    new_heads: Path,
    new_halves: Path,
    new_figures: Path,
    legacy_figures: Path,
    model_dir: Path,
) -> dict[str, Any]:
    if not root.is_dir():
        raise FileNotFoundError(f"v4 production root is missing: {root}")
    contracts_document = _read_json(source_root / "scene_contracts.json")
    scenes = contracts_document.get("scenes")
    if not isinstance(scenes, list) or len(scenes) != EXPECTED_SCENES:
        raise ValueError(
            f"source scene contracts must contain {EXPECTED_SCENES} scenes"
        )
    identity_report = _build_identity_assets(root, new_heads, model_dir)
    references_by_kind, reference_manifest = _materialize_character_references(
        root,
        new_heads=new_heads,
        new_halves=new_halves,
        new_figures=new_figures,
        legacy_figures=legacy_figures,
    )
    keyframe_rows, scene_casts = build_keyframe_rows(
        root,
        scenes,
        references_by_kind,
    )
    candidate_rows = build_candidate_rows(keyframe_rows)
    pilot_scene_ids = set(keyframe_qa_v3.EXPECTED_PILOT_SCENES)
    pilot_rows = [
        row for row in candidate_rows if str(row["scene_id"]) in pilot_scene_ids
    ]
    _write_csv(root / "keyframes.csv", keyframe_rows)
    _write_csv(root / "keyframes_candidates.csv", candidate_rows)
    _write_csv(root / "keyframes_pilot_candidates.csv", pilot_rows)
    video_report = write_video_manifests(
        root,
        _read_csv(root / "shots.csv"),
        {"scenes": scene_casts},
    )
    _atomic_json(
        root / "scene_contracts.json",
        {
            **contracts_document,
            "pipeline_version": 4,
            "reference_selection": (
                "per-scene head, half-body, or full-body reference from the "
                "new character assets"
            ),
        },
    )
    _atomic_json(
        root / "scene_casts.json",
        {"schema_version": 1, "scenes": scene_casts},
    )
    report_path = root / "_plan_report.json"
    report = _read_json(report_path) if report_path.is_file() else {}
    report.update(
        {
            "schema_version": 4,
            "episode": 609,
            "pipeline_version": 4,
            "source_root": str(source_root),
            "portrait_heads": str(new_heads),
            "portrait_halves": str(new_halves),
            "portrait_figures": str(new_figures),
            "reference_manifest": "references/reference_manifest.json",
            "reference_snapshot_sha256": hashlib.sha256(
                json.dumps(
                    reference_manifest,
                    ensure_ascii=False,
                    sort_keys=True,
                ).encode("utf-8")
            ).hexdigest(),
            "new_figures": str(new_figures),
            "keyframes": len(keyframe_rows),
            "candidates": len(candidate_rows),
            "candidate_count_per_keyframe": CANDIDATE_COUNT,
            "video_tasks": video_report["counts"]["C"],
            "video_tasks_by_version": video_report["counts"],
            "identity": identity_report,
            "reference_kinds": {
                row["scene_id"]: json.loads(row["ref_kind_json"])
                for row in keyframe_rows
            },
            "references_repaired_at": _utc_now(),
        }
    )
    _atomic_json(report_path, report)
    return {
        "status": "repaired",
        "root": str(root),
        "keyframes": len(keyframe_rows),
        "candidates": len(candidate_rows),
        "reference_entries": len(reference_manifest["entries"]),
        "report": str(report_path),
    }


def _identity_metric(identity: Mapping[str, Any]) -> tuple[float, float]:
    matches = identity.get("matches")
    if not isinstance(matches, list) or not matches:
        matches = identity.get("near_matches")
    if not isinstance(matches, list) or not matches:
        return 0.0, 0.0
    similarities = [
        float(match["similarity"])
        for match in matches
        if isinstance(match, Mapping)
        and isinstance(match.get("similarity"), (int, float))
    ]
    margins = [
        float(match["margin"])
        for match in matches
        if isinstance(match, Mapping)
        and isinstance(match.get("margin"), (int, float))
    ]
    if not similarities:
        return 0.0, 0.0
    return min(similarities), min(margins or [0.0])


def evaluate_candidate(
    candidate: Path,
    name: str,
    *,
    contract: Mapping[str, Any],
    reference_board: Path | None,
    identity_evaluator: Callable[[Path, dict[str, Any]], dict[str, Any]],
    candidate_index: int,
) -> dict[str, Any]:
    technical = keyframe_qa.analyze_image(candidate, name)
    reference_check = (
        keyframe_qa_v3.evaluate_reference_leakage(candidate, reference_board)
        if author_candidate(candidate, reference_board)
        else {"status": "accepted", "issues": []}
    )
    if str(contract.get("identity_visibility") or "") == "hidden":
        identity = {"status": "hidden", "issues": [], "matches": []}
    elif candidate.is_file():
        try:
            identity = identity_evaluator(candidate, dict(contract))
        except Exception as error:
            identity = {
                "status": "rejected",
                "issues": [f"identity_qa_error:{type(error).__name__}"],
                "matches": [],
            }
    else:
        identity = {"status": "rejected", "issues": ["missing_image"], "matches": []}
    identity_score, identity_margin = _identity_metric(identity)
    visual_score = float(technical.get("luma_stddev") or 0.0)
    visual_score += min(float(technical.get("bytes") or 0.0) / 1_000_000.0, 4.0)
    return {
        "name": name,
        "path": str(candidate),
        "candidate_index": candidate_index,
        "sha256": str(technical.get("sha256") or ""),
        "technical_status": str(technical.get("status") or ""),
        "technical_issues": list(technical.get("issues") or []),
        "identity_status": str(identity.get("status") or ""),
        "identity_issues": list(identity.get("issues") or []),
        "identity": identity,
        "identity_score": identity_score,
        "identity_margin": identity_margin,
        "reference_status": str(reference_check.get("status") or ""),
        "reference_issues": list(reference_check.get("issues") or []),
        "visual_score": visual_score,
    }


def author_candidate(candidate: Path, reference_board: Path | None) -> bool:
    return candidate.is_file() and reference_board is not None and reference_board.is_file()


def _copy_selected(candidate: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.{os.getpid()}.part")
    try:
        shutil.copyfile(candidate, temporary)
        os.replace(temporary, output)
    finally:
        if temporary.exists():
            temporary.unlink()


def resolve_selected_path(root: Path, selected_path: Path) -> Path:
    if selected_path.is_absolute() or selected_path.is_file():
        return selected_path
    return root / selected_path


def _scene_by_id(root: Path) -> dict[str, dict[str, Any]]:
    document = _read_json(root / "scene_contracts.json")
    return {
        str(scene["scene_id"]): scene
        for scene in document.get("scenes", [])
        if isinstance(scene, dict)
    }


def _selection_contact_sheet(
    output: Path,
    records: Sequence[Mapping[str, Any]],
) -> None:
    tile_width, tile_height = 480, 290
    rows = len(records)
    columns = CANDIDATE_COUNT
    sheet = Image.new(
        "RGB",
        (tile_width * columns, tile_height * rows),
        (24, 24, 24),
    )
    draw = ImageDraw.Draw(sheet)
    try:
        for row_index, record in enumerate(records):
            selected_index = int(record.get("selected_candidate_index") or 0)
            for column, candidate in enumerate(record.get("candidates", [])):
                path = Path(str(candidate.get("path") or ""))
                x = column * tile_width
                y = row_index * tile_height
                if path.is_file():
                    with Image.open(path) as opened:
                        opened.load()
                        image = opened.convert("RGB")
                    try:
                        preview = ImageOps.contain(
                            image,
                            (tile_width - 8, tile_height - 32),
                            method=Image.Resampling.LANCZOS,
                        )
                        try:
                            sheet.paste(preview, (x + 4, y + 4))
                        finally:
                            preview.close()
                    finally:
                        image.close()
                label = (
                    f"{record['scene_id']} cand {candidate.get('candidate_index')} "
                    f"{candidate.get('identity_status')} "
                    f"I={float(candidate.get('identity_score') or 0):.3f} "
                    f"M={float(candidate.get('identity_margin') or 0):.3f}"
                )
                color = (120, 255, 120) if column + 1 == selected_index else (220, 220, 220)
                draw.text((x + 8, y + tile_height - 24), label, fill=color)
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_name(f".{output.name}.{os.getpid()}.part")
        try:
            sheet.save(temporary, format="JPEG", quality=90)
            os.replace(temporary, output)
        finally:
            if temporary.exists():
                temporary.unlink()
    finally:
        sheet.close()


def select_candidates(
    root: Path,
    *,
    model_dir: Path,
    identity_evaluator: Callable[[Path, dict[str, Any]], dict[str, Any]] | None = None,
    candidate_subdir: Path = Path("keyframes/candidates"),
    scene_ids: set[str] | None = None,
) -> dict[str, Any]:
    rows = _read_csv(root / "keyframes.csv")
    contracts = _scene_by_id(root)
    if identity_evaluator is None:
        identity_evaluator = keyframe_qa_v3._default_identity_evaluator(
            root / "identity" / "identity_manifest.json",
            model_dir,
        )
    records: list[dict[str, Any]] = []
    missing: list[str] = []
    artifact_prefix = selection_artifact_prefix(candidate_subdir)
    selected_scene_ids = selection_scene_ids(candidate_subdir)
    for row in rows:
        scene_id = str(row["scene_id"])
        if selected_scene_ids is not None and scene_id not in selected_scene_ids:
            continue
        if scene_ids is not None and scene_id not in scene_ids:
            continue
        contract = contracts.get(scene_id)
        if contract is None:
            raise ValueError(f"scene contract is missing for {scene_id}")
        reference_board = (
            root / str(row["ref_image"]) if str(row.get("ref_image") or "") else None
        )
        candidates = []
        for candidate_index in range(1, CANDIDATE_COUNT + 1):
            name = f"{row['name']}__c{candidate_index:02d}"
            path = root / candidate_subdir / f"{name}.png"
            candidates.append(
                evaluate_candidate(
                    path,
                    name,
                    contract=contract,
                    reference_board=reference_board,
                    identity_evaluator=identity_evaluator,
                    candidate_index=candidate_index,
                )
            )
        selected = select_best_candidate(candidates)
        if not selected["usable"]:
            missing.append(scene_id)
        selected_path = Path(str(selected["path"]))
        output = root / "keyframes" / f"{row['name']}.png"
        if selected_path.is_file():
            _copy_selected(selected_path, output)
        record = {
            "scene_id": scene_id,
            "name": row["name"],
            "selected_candidate_index": int(selected["candidate_index"]),
            "selected_name": selected["name"],
            "selected_path": str(output),
            "selected_sha256": (
                _sha256(output) if output.is_file() else ""
            ),
            "usable": bool(selected["usable"]),
            "candidates": candidates,
        }
        records.append(record)
    selection_path = (
        root / "keyframes" / "qa" / f"{artifact_prefix}_selection.json"
    )
    summary = {
        "total": len(records),
        "usable": sum(record["usable"] for record in records),
        "blocked": len(missing),
        "blocked_scene_ids": missing,
    }
    _atomic_json(
        selection_path,
        {
            "schema_version": 4,
            "created_at": _utc_now(),
            "candidate_count": CANDIDATE_COUNT,
            "summary": summary,
            "scenes": records,
        },
    )
    for sheet_index in range(0, len(records), 5):
        _selection_contact_sheet(
            root
            / "keyframes"
            / "qa"
            / f"{artifact_prefix}_contact_{sheet_index // 5 + 1:02d}.jpg",
            records[sheet_index : sheet_index + 5],
        )
    return {
        "summary": summary,
        "report": str(selection_path),
    }


def apply_visual_choices(
    root: Path,
    choices_path: Path,
    *,
    candidate_subdir: Path = Path("keyframes/candidates"),
) -> dict[str, Any]:
    artifact_prefix = selection_artifact_prefix(candidate_subdir)
    selection_path = (
        root / "keyframes" / "qa" / f"{artifact_prefix}_selection.json"
    )
    if not selection_path.is_file():
        raise FileNotFoundError(
            f"candidate selection report is missing: {selection_path}"
        )
    document = _read_json(selection_path)
    choices_document = _read_json(choices_path)
    choices = choices_document.get("scenes")
    if not isinstance(choices, list) or not choices:
        raise ValueError("visual choices must contain a non-empty scenes array")
    records = document.get("scenes")
    if not isinstance(records, list):
        raise ValueError("candidate selection report has no scenes array")
    by_scene = {
        str(record.get("scene_id")): record
        for record in records
        if isinstance(record, dict)
    }
    changed: list[dict[str, Any]] = []
    for choice in choices:
        if not isinstance(choice, Mapping):
            raise ValueError("visual choice entries must be objects")
        scene_id = str(choice.get("scene_id") or "").strip()
        if not scene_id or scene_id not in by_scene:
            raise ValueError(f"unknown scene in visual choices: {scene_id!r}")
        record = by_scene[scene_id]
        candidate_index = int(choice.get("candidate_index") or 0)
        candidates = record.get("candidates")
        if not isinstance(candidates, list):
            raise ValueError(f"selection record has no candidates for scene {scene_id}")
        candidate = next(
            (
                item
                for item in candidates
                if isinstance(item, Mapping)
                and int(item.get("candidate_index") or 0) == candidate_index
            ),
            None,
        )
        if candidate is None:
            raise ValueError(
                f"candidate {candidate_index} is missing for scene {scene_id}"
            )
        identity_override = bool(choice.get("identity_override"))
        reviewer = str(choices_document.get("reviewer") or "").strip()
        reason = str(choice.get("reason") or "").strip()
        if _candidate_status(candidate) <= 0 and not identity_override:
            raise ValueError(
                f"candidate {candidate_index} for scene {scene_id} is not usable"
            )
        if identity_override:
            if (
                str(candidate.get("technical_status") or "") != "ok"
                or str(candidate.get("reference_status") or "accepted")
                != "accepted"
                or not reviewer
                or not reason
            ):
                raise ValueError(
                    f"candidate {candidate_index} for scene {scene_id} cannot "
                    "receive an identity override"
                )
        candidate_path = Path(str(candidate.get("path") or ""))
        if not candidate_path.is_file():
            raise FileNotFoundError(
                f"candidate {candidate_index} for scene {scene_id} is missing: "
                f"{candidate_path}"
            )
        selected_path = resolve_selected_path(
            root,
            Path(str(record.get("selected_path") or "")),
        )
        _copy_selected(candidate_path, selected_path)
        record["selected_candidate_index"] = candidate_index
        record["selected_name"] = str(candidate.get("name") or "")
        record["selected_path"] = str(selected_path)
        record["selected_sha256"] = _sha256(selected_path)
        record["usable"] = True
        record["selection_source"] = "visual_review"
        record["identity_override"] = identity_override
        record["visual_review"] = {
            "reviewer": reviewer,
            "reason": reason,
            "identity_override": identity_override,
            "reviewed_at": _utc_now(),
        }
        changed.append(
            {
                "scene_id": scene_id,
                "candidate_index": candidate_index,
                "selected_path": str(selected_path),
            }
        )
    document["visual_review_applied_at"] = _utc_now()
    document["visual_review_source"] = str(choices_path)
    _atomic_json(selection_path, document)
    for sheet_index in range(0, len(records), 5):
        _selection_contact_sheet(
            root
            / "keyframes"
            / "qa"
            / f"{artifact_prefix}_contact_{sheet_index // 5 + 1:02d}.jpg",
            records[sheet_index : sheet_index + 5],
        )
    return {
        "status": "applied",
        "changed": changed,
        "report": str(selection_path),
    }


def build_retry_candidates(
    root: Path,
    *,
    source_root: Path,
    scene_ids: Sequence[str],
    kind: str = "head",
    candidate_index: int = CANDIDATE_COUNT,
    provider: str = "new-api-muse",
    model: str = "muse-image",
    model_dir: Path = Path("tmp/identity_models"),
) -> dict[str, Any]:
    if kind not in REFERENCE_KINDS:
        raise ValueError(f"unknown reference kind: {kind}")
    if not 1 <= candidate_index <= CANDIDATE_COUNT:
        raise ValueError(f"candidate index must be 1..{CANDIDATE_COUNT}")
    wanted = {str(scene_id) for scene_id in scene_ids}
    if not wanted:
        raise ValueError("retry scene list cannot be empty")
    contracts = _scene_by_id(root)
    source_contracts = _read_json(source_root / "scene_contracts.json")
    source_by_scene = {
        str(scene["scene_id"]): scene
        for scene in source_contracts.get("scenes", [])
        if isinstance(scene, Mapping)
    }
    reference_manifest = _read_json(root / "references" / "reference_manifest.json")
    sources = {
        (str(entry["kind"]), str(entry["role_id"])): Path(str(entry["source"]))
        for entry in reference_manifest.get("entries", [])
        if isinstance(entry, Mapping)
    }
    base_rows = {
        str(row["scene_id"]): row for row in _read_csv(root / "keyframes.csv")
    }
    missing = sorted(wanted - set(base_rows))
    if missing:
        raise ValueError(f"retry scenes are missing from keyframes.csv: {missing}")
    rows: list[dict[str, Any]] = []
    for scene_id in sorted(wanted):
        scene = source_by_scene.get(scene_id)
        if scene is None:
            raise ValueError(f"source scene contract is missing: {scene_id}")
        cast = _scene_cast(scene)
        kinds = {member["role_id"]: kind for member in cast}
        references = []
        for member in cast:
            reference = sources[(kind, member["role_id"])]
            if kind == "head":
                reference = _face_focus_reference(
                    reference,
                    root
                    / "references"
                    / "face_focus"
                    / f"{member['role_id']}.png",
                    model_dir,
                )
            references.append(reference)
        board = _make_reference_board(
            references,
            root / "references" / "boards_retry" / f"{scene_id}_{kind}.png",
        )
        prompt, negative_prompt = apply_style_contract(
            scene_id,
            str(scene.get("prompt") or ""),
            str(scene.get("negative_prompt") or ""),
        )
        if len(cast) >= 3 and GROUP_IDENTITY_INVARIANT not in prompt:
            prompt = f"{prompt} {GROUP_IDENTITY_INVARIANT}".strip()
        if RETRY_FACE_INVARIANT not in prompt:
            prompt = f"{prompt} {RETRY_FACE_INVARIANT}".strip()
        prompt = prompt.replace(
            "16:9横构图",
            "横向电影构图，由后处理统一裁切",
        )
        note = _reference_note(cast, kinds)
        if note and note not in prompt:
            prompt = f"{prompt} {note}".strip()
        prompt = apply_identity_contract(
            prompt,
            [member["role_id"] for member in cast],
        )
        row = dict(base_rows[scene_id])
        row.update(
            {
                "name": (
                    f"{base_rows[scene_id]['name']}"
                    f"__c{candidate_index:02d}"
                ),
                "candidate_index": candidate_index,
                "prompt": prompt,
                "negative_prompt": negative_prompt,
                "ref_image": (
                    board.relative_to(root).as_posix()
                    if board is not None
                    else ""
                ),
                "ref_sha256": _sha256(board) if board is not None else "",
                "ref_images_json": json.dumps(
                    [_manifest_reference_path(root, path) for path in references],
                    ensure_ascii=False,
                ),
                "ref_images_sha256_json": json.dumps(
                    [_sha256(path) for path in references],
                    ensure_ascii=False,
                ),
                "ref_kind_json": json.dumps(
                    kinds,
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                "provider": provider,
                "model": model,
            }
        )
        rows.append(row)
        if contracts.get(scene_id) is None:
            raise ValueError(f"v4 scene contract is missing: {scene_id}")
    report_path = root / "keyframes_candidates_retry.csv"
    _write_csv(report_path, rows)
    return {
        "schema_version": 1,
        "scene_ids": sorted(wanted),
        "candidate_index": candidate_index,
        "kind": kind,
        "provider": provider,
        "model": model,
        "count": len(rows),
        "report": str(report_path),
    }


def build_style_repair_candidates(
    root: Path,
    scene_ids: Sequence[str],
) -> dict[str, Any]:
    wanted = sorted({str(scene_id).zfill(2) for scene_id in scene_ids})
    if not wanted:
        raise ValueError("style repair scene list cannot be empty")
    source = root / "keyframes_candidates.csv"
    rows = _read_csv(source)
    by_scene = {row["scene_id"]: row for row in rows}
    missing = [scene_id for scene_id in wanted if scene_id not in by_scene]
    if missing:
        raise ValueError(
            f"style repair scenes are missing from {source}: {missing}"
        )
    repaired: list[dict[str, Any]] = []
    for row in rows:
        scene_id = str(row["scene_id"]).zfill(2)
        if scene_id not in wanted:
            continue
        raw_cast = row.get("cast_json") or "[]"
        try:
            cast = json.loads(raw_cast)
        except json.JSONDecodeError as error:
            raise ValueError(
                f"scene {scene_id} has invalid cast_json"
            ) from error
        role_ids = [
            str(member.get("role_id") or "")
            for member in cast
            if isinstance(member, Mapping)
        ]
        prompt, negative_prompt = apply_style_contract(
            scene_id,
            str(row.get("prompt") or ""),
            str(row.get("negative_prompt") or ""),
        )
        if str(row.get("identity_visibility") or "") != "hidden":
            prompt = apply_identity_contract(prompt, role_ids)
        if str(row.get("provider") or "") == "new-api-muse":
            prompt = prompt.replace(
                "16:9横构图",
                "横向电影构图，由后处理统一裁切",
            )
        if (
            str(row.get("identity_visibility") or "") != "hidden"
            and STYLE_REPAIR_IDENTITY_INVARIANT not in prompt
        ):
            prompt = f"{prompt} {STYLE_REPAIR_IDENTITY_INVARIANT}".strip()
        if QUALITY_RETRY_INVARIANT not in prompt:
            prompt = f"{prompt} {QUALITY_RETRY_INVARIANT}".strip()
        updated = dict(row)
        updated["prompt"] = prompt
        updated["negative_prompt"] = _merge_prompt_terms(
            negative_prompt,
            "模糊,整体虚焦,涂抹,低清",
        )
        repaired.append(updated)
    if not repaired:
        raise ValueError("style repair manifest would be empty")
    output = root / "keyframes_candidates_style_repair.csv"
    _write_csv(output, repaired)
    report = {
        "schema_version": 1,
        "scene_ids": wanted,
        "count": len(repaired),
        "style_contract": MING_GONGBI_STYLE_PROMPT,
        "negative_contract": MING_GONGBI_STYLE_NEGATIVE,
        "report": str(output),
    }
    _atomic_json(
        root / "keyframes_candidates_style_repair.report.json",
        report,
    )
    return report


def initialize(args: argparse.Namespace) -> dict[str, Any]:
    return prepare_production(
        args.root,
        source_root=args.source_root,
        new_heads=args.new_heads,
        new_halves=args.new_halves,
        new_figures=args.new_figures,
        legacy_figures=args.legacy_figures,
        model_dir=args.models_dir,
    )


def repair_references(args: argparse.Namespace) -> dict[str, Any]:
    return repair_production_references(
        args.root,
        source_root=args.source_root,
        new_heads=args.new_heads,
        new_halves=args.new_halves,
        new_figures=args.new_figures,
        legacy_figures=args.legacy_figures,
        model_dir=args.models_dir,
    )


def choose_candidates(args: argparse.Namespace) -> dict[str, Any]:
    return apply_visual_choices(
        args.root,
        args.choices,
        candidate_subdir=args.candidate_subdir,
    )


def select_from_args(args: argparse.Namespace) -> dict[str, Any]:
    scene_ids = (
        {
            value.strip().zfill(2)
            for value in args.scene_ids.split(",")
            if value.strip()
        }
        if args.scene_ids
        else None
    )
    return select_candidates(
        args.root,
        model_dir=args.models_dir,
        candidate_subdir=args.candidate_subdir,
        scene_ids=scene_ids,
    )


def retry_candidates(args: argparse.Namespace) -> dict[str, Any]:
    scene_ids = [value.strip() for value in args.scene_ids.split(",") if value.strip()]
    return build_retry_candidates(
        args.root,
        source_root=args.source_root,
        scene_ids=scene_ids,
        kind=args.kind,
        candidate_index=args.candidate_index,
        provider=args.provider,
        model=args.model,
        model_dir=args.models_dir,
    )


def style_repair_candidates(args: argparse.Namespace) -> dict[str, Any]:
    scene_ids = [value.strip() for value in args.scene_ids.split(",") if value.strip()]
    return build_style_repair_candidates(args.root, scene_ids)


def rebuild_video_manifest_files(args: argparse.Namespace) -> dict[str, Any]:
    return write_video_manifests(
        args.root,
        _read_csv(args.root / "shots.csv"),
        _read_json(args.root / "scene_casts.json"),
    )


def refresh_timeline(
    root: Path,
    *,
    qa_path: Path,
    srt_path: Path,
    duration: float,
) -> dict[str, Any]:
    shots = base_609.build_shot_plan(qa_path, srt_path, duration)
    scene_lookup = {scene.scene_id: scene for scene in base_609.SCENES}
    enriched: list[dict[str, Any]] = []
    for shot in shots:
        scene = scene_lookup[str(shot["scene_id"])]
        enriched.append(
            {
                **shot,
                "video_prompt": base_609.make_video_prompt(scene),
                "duration_api": base_609.requested_api_duration(
                    float(shot["duration_sec"])
                ),
            }
        )
    _write_csv(root / "shots.csv", enriched)
    report = write_video_manifests(
        root,
        enriched,
        _read_json(root / "scene_casts.json"),
    )
    report.update(
        {
            "shots": len(enriched),
            "duration": round(
                sum(float(shot["duration_sec"]) for shot in enriched),
                3,
            ),
            "timeline_refreshed_at": _utc_now(),
        }
    )
    return report


def refresh_timeline_from_args(args: argparse.Namespace) -> dict[str, Any]:
    return refresh_timeline(
        args.root,
        qa_path=args.qa,
        srt_path=args.srt,
        duration=args.duration,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build and select 609 quality v4.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    init_parser = subparsers.add_parser("init")
    init_parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    init_parser.add_argument("--source-root", type=Path, default=DEFAULT_SOURCE_ROOT)
    init_parser.add_argument("--new-heads", type=Path, default=DEFAULT_NEW_HEADS)
    init_parser.add_argument("--new-halves", type=Path, default=DEFAULT_NEW_HALVES)
    init_parser.add_argument("--new-figures", type=Path, default=DEFAULT_NEW_FIGURES)
    init_parser.add_argument("--legacy-figures", type=Path, default=DEFAULT_LEGACY_FIGURES)
    init_parser.add_argument("--models-dir", type=Path, default=Path("tmp/identity_models"))
    repair_parser = subparsers.add_parser("repair-references")
    repair_parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    repair_parser.add_argument("--source-root", type=Path, default=DEFAULT_SOURCE_ROOT)
    repair_parser.add_argument("--new-heads", type=Path, default=DEFAULT_NEW_HEADS)
    repair_parser.add_argument("--new-halves", type=Path, default=DEFAULT_NEW_HALVES)
    repair_parser.add_argument("--new-figures", type=Path, default=DEFAULT_NEW_FIGURES)
    repair_parser.add_argument("--legacy-figures", type=Path, default=DEFAULT_LEGACY_FIGURES)
    repair_parser.add_argument("--models-dir", type=Path, default=Path("tmp/identity_models"))
    select_parser = subparsers.add_parser("select")
    select_parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    select_parser.add_argument("--models-dir", type=Path, default=Path("tmp/identity_models"))
    select_parser.add_argument(
        "--candidate-subdir",
        type=Path,
        default=Path("keyframes/candidates"),
    )
    select_parser.add_argument("--scene-ids")
    choose_parser = subparsers.add_parser("choose")
    choose_parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    choose_parser.add_argument("--choices", type=Path, required=True)
    choose_parser.add_argument(
        "--candidate-subdir",
        type=Path,
        default=Path("keyframes/candidates"),
    )
    retry_parser = subparsers.add_parser("retry")
    retry_parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    retry_parser.add_argument("--source-root", type=Path, default=DEFAULT_SOURCE_ROOT)
    retry_parser.add_argument("--scene-ids", required=True)
    retry_parser.add_argument("--kind", choices=REFERENCE_KINDS, default="head")
    retry_parser.add_argument(
        "--candidate-index",
        type=int,
        default=CANDIDATE_COUNT,
    )
    retry_parser.add_argument("--provider", default="new-api-muse")
    retry_parser.add_argument("--model", default="muse-image")
    retry_parser.add_argument(
        "--models-dir",
        type=Path,
        default=Path("tmp/identity_models"),
    )
    style_repair_parser = subparsers.add_parser("style-repair")
    style_repair_parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    style_repair_parser.add_argument("--scene-ids", required=True)
    video_parser = subparsers.add_parser("video-manifests")
    video_parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    timeline_parser = subparsers.add_parser("timeline")
    timeline_parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    timeline_parser.add_argument(
        "--qa",
        type=Path,
        default=Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
    )
    timeline_parser.add_argument(
        "--srt",
        type=Path,
        default=Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
    )
    timeline_parser.add_argument("--duration", type=float, default=460.18)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "init":
            result = initialize(args)
        elif args.command == "repair-references":
            result = repair_references(args)
        elif args.command == "select":
            result = select_from_args(args)
        elif args.command == "choose":
            result = choose_candidates(args)
        elif args.command == "retry":
            result = retry_candidates(args)
        elif args.command == "style-repair":
            result = style_repair_candidates(args)
        elif args.command == "video-manifests":
            result = rebuild_video_manifest_files(args)
        elif args.command == "timeline":
            result = refresh_timeline_from_args(args)
        else:
            raise ValueError(f"unknown command: {args.command}")
    except (OSError, ValueError, identity_qa.IdentityQaError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

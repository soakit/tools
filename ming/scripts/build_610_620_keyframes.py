from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from PIL import Image, ImageDraw, ImageFont, ImageStat, UnidentifiedImageError


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PORTRAIT_ROOT = REPOSITORY_ROOT.parents[1] / "ming-dynasty-portrait"
EPISODES = tuple(range(610, 621))
MING_STYLE_PROMPT = (
    "整体采用明代工笔漫画。二维手绘工笔漫画，细墨线勾勒，平涂与矿物色"
    "分层晕染，纸本设色质感，人物比例成人化，衣冠考究；全片统一二维绘制。"
)
MING_STYLE_NEGATIVE = (
    "三维CG,塑料质感,摄影景深,照片颗粒,写实皮肤,厚涂3D,游戏建模,"
    "赛璐珞动画混搭,画风漂移,现代物件,字幕,文字,伪文字,乱码,水印,logo,"
    "边框,分栏,拼贴,重复人脸,角色互换,服装替换,畸形手,裁切手脚"
)
EXPECTED_SIZE = (1920, 1080)
MIN_IMAGE_BYTES = 256 * 1024
MIN_LUMA_STDDEV = 8.0
NEAR_DUPLICATE_DISTANCE = 4
MAX_MUSE_REFERENCES = 10

ROLE_DISPLAY: dict[str, str] = {
    "yan_song": "严嵩",
    "yan_shifan": "严世蕃",
    "lu_bing": "陆炳",
    "xia_yan": "夏言",
    "zeng_xian": "曾铣",
    "jiajing": "嘉靖帝",
    "zhang_cong": "张璁",
    "xu_jie": "徐阶",
    "gao_gong": "高拱",
    "zhang_juzheng": "张居正",
    "yang_bo": "杨博",
    "shen_lian": "沈炼",
    "yang_jisheng": "杨继盛",
    "zhao_wenhua": "赵文华",
    "zhang_jing": "张经",
    "li_tianchong": "李天宠",
    "hu_zongxian": "胡宗宪",
    "chou_luan": "仇鸾",
}

ROLE_ALIASES: dict[str, tuple[str, ...]] = {
    "yan_song": ("严嵩", "严老狐狸", "严老爹", "严首辅", "严阁老"),
    "yan_shifan": ("严世蕃", "大才子", "独眼儿子"),
    "lu_bing": ("陆炳", "陆都督", "第一锦衣卫"),
    "xia_yan": ("夏言", "夏首辅"),
    "zeng_xian": ("曾铣",),
    "jiajing": ("嘉靖", "皇帝", "龙椅上那位"),
    "zhang_cong": ("张璁",),
    "xu_jie": ("徐阶", "徐尚书", "徐老师", "徐次辅"),
    "gao_gong": ("高拱",),
    "zhang_juzheng": ("张居正", "张太岳"),
    "yang_bo": ("杨博",),
    "shen_lian": ("沈炼", "沈链"),
    "yang_jisheng": ("杨继盛", "杨椒山", "椒山", "杨父"),
    "zhao_wenhua": ("赵文华", "赵侍郎"),
    "zhang_jing": ("张经", "张总督"),
    "li_tianchong": ("李天宠",),
    "hu_zongxian": ("胡宗宪", "胡御史", "胡巡按"),
    "chou_luan": ("仇鸾", "仇先生", "仇兄"),
}

DEFAULT_CAST_RANGES: dict[int, tuple[tuple[int, int, tuple[str, ...]], ...]] = {
    610: (
        (1, 1, ("yan_song", "yan_shifan", "lu_bing", "chou_luan")),
        (2, 9, ("xia_yan", "yan_song", "jiajing")),
        (10, 10, ("yan_song", "yan_shifan")),
        (11, 13, ("chou_luan", "zeng_xian")),
        (14, 16, ("xia_yan", "jiajing")),
        (17, 18, ("xia_yan", "zeng_xian", "chou_luan")),
    ),
    611: (
        (1, 10, ("xu_jie",)),
        (11, 13, ("gao_gong", "xu_jie")),
        (14, 20, ("xu_jie", "zhang_juzheng")),
        (21, 21, ("xu_jie",)),
    ),
    612: (
        (1, 23, ("xu_jie", "yan_song")),
    ),
    613: (
        (1, 18, ("chou_luan",)),
        (19, 19, ("chou_luan", "xu_jie")),
    ),
    614: (
        (1, 12, ("yan_song", "xu_jie", "yan_shifan")),
        (13, 15, ("yang_bo",)),
        (16, 17, ("zhang_juzheng", "xu_jie")),
        (18, 20, ("gao_gong",)),
        (21, 21, ("lu_bing",)),
    ),
    615: (
        (1, 9, ("lu_bing",)),
        (10, 23, ("lu_bing", "shen_lian")),
        (24, 26, ("shen_lian",)),
    ),
    616: (
        (1, 5, ("lu_bing", "yan_song", "xu_jie")),
        (6, 20, ("yang_jisheng",)),
    ),
    617: (
        (1, 23, ("yang_jisheng",)),
    ),
    618: (
        (1, 33, ("yang_jisheng",)),
    ),
    619: (
        (1, 15, ("zhang_jing", "zhao_wenhua")),
        (16, 21, ("zhang_jing",)),
    ),
    620: (
        (1, 2, ("zhao_wenhua", "zhang_jing")),
        (3, 14, ("hu_zongxian",)),
        (15, 22, ("hu_zongxian", "zhao_wenhua", "zhang_jing")),
    ),
}

STORYBOARDS: dict[int, str] = {
    610: "第610集_v2.csv",
    **{episode: f"第{episode}集_v3.csv" for episode in range(611, 621)},
}

FALLBACK_ASSET_NAMES: dict[tuple[str, str], str] = {
    ("yan_song", "elder"): "yan_song_elder.png",
    ("yan_shifan", "prime"): "yan_shifan_prime.png",
    ("yan_shifan", "fall"): "yan_shifan_fall.png",
    ("lu_bing", "prime"): "lu_bing_prime.png",
    ("xia_yan", "elder"): "xia_yan_elder.png",
    ("zeng_xian", "prime"): "zeng_xian_prime.png",
    ("jiajing", "prime"): "jiajing_prime.png",
    ("zhang_cong", "elder"): "zhang_cong_elder.png",
    ("chou_luan", "prime"): "chou_luan_prime.png",
    ("chou_luan", "decline"): "chou_luan_prime.png",
}

ACTION_HINTS = (
    "上书",
    "密谋",
    "冷笑",
    "怒",
    "死",
    "弹劾",
    "处决",
    "哭泣",
    "诀别",
    "写",
    "跪",
    "站",
    "走",
    "追",
    "战场",
    "拷",
    "牢",
    "奏疏",
    "下令",
    "出狱",
    "复仇",
)
META_PREFIXES = (
    "书接上回",
    "上回书说到",
    "且说",
    "要知道",
    "正是",
    "且听下回分解",
    "您要问了",
    "咱们今儿",
)
CONTENT_SAFE_SCENE_DESCRIPTIONS: dict[tuple[int, int], str] = {
    (618, 5): "昏暗诏狱中，杨继盛被狱卒扶到草席旁，穿灰褐色粗布囚衣，神情清醒；油灯微光映出他坚定的眼神，画面只表现沉静与忍耐。",
    (618, 6): "深夜牢房，看守点亮一盏油灯并靠近牢门；杨继盛穿灰褐色粗布囚衣，端坐在草席上，神情平静，墙上只有人物和灯影。",
    (618, 7): "油灯照进牢房，杨继盛端坐草席，手中安静地理着一条布带；看守提灯站在门外震惊凝视，画面克制、庄重，不展示身体细节。",
    (618, 8): "杨继盛坐在昏暗牢房中，双手安静地收拢布带，表情镇定而专注；暖黄灯光勾出面部与衣褶，画面用意志感代替任何身体细节。",
    (618, 9): "单人牢房中，杨继盛挺直身体坐在草席上，布带和油灯放在一旁，光线照亮坚毅眼神；以静态构图表现无声勇气。",
    (618, 10): "杨继盛穿灰褐色粗布囚衣，坐在牢中沉思，背景以水墨剪影和古代英雄意象作历史对照；姿态端正，画面庄重、无身体细节。",
    (618, 11): "油灯下，清洁布带摆在草席边，杨继盛穿灰褐色粗布囚衣，低头沉思，面部沉着；强调精神与忍耐，不表现身体细节。",
    (618, 12): "牢门外，看守双手提灯、身体僵硬，透过铁栏看向镇定的杨继盛；杨穿灰褐色粗布囚衣，端坐在草席上，光线与阴影表现震撼。",
    (618, 13): "杨继盛穿灰褐色粗布囚衣，坐在昏黄灯光中，平静地抬眼看颤抖的看守，示意灯光保持稳定；画面只用光影表现气氛。",
    (618, 14): "囚室中，杨继盛穿灰褐色粗布囚衣，疲惫却挺直上身，油灯与布带放在一旁；背景以空白卷轴和水墨光晕象征其坚韧。",
    (618, 26): "昏暗牢房中，杨继盛端坐草席，破旧衣袍以布带缠裹、神情平静望向对面空位；身旁空白奏疏与明代油灯为画面中心，前景深墨负空间，以托付与等待表现即将到来的死亡，画面克制、不展示身体细节。",
    (618, 32): "昏暗牢房中，杨继盛端坐铁栏旁，面部与握拳的手为画面主体，空白奏疏与油灯置于前景；以凝视表现领悟政治斗争的最终秘诀，画面庄重克制。",
}
INCOMPLETE_TITLE_SUFFIXES = (
    "不",
    "的",
    "是",
    "在",
    "把",
    "被",
    "向",
    "从",
    "而",
    "但",
    "可",
    "这",
    "那",
    "其",
    "所",
    "与",
    "和",
    "将",
    "把",
)


@dataclass(frozen=True)
class StoryboardRow:
    index: int
    start_sec: float
    end_sec: float
    asset: str
    scene: str
    note: str


@dataclass(frozen=True)
class CharacterAssets:
    role_id: str
    stage_id: str
    display_name: str
    head: Path
    figure: Path
    source: str
    head_sha256: str
    figure_sha256: str


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_json(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def atomic_json(path: Path, value: Any) -> None:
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


def write_csv(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    if not rows:
        raise ValueError(f"cannot write empty CSV: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(rows[0])
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".part",
        dir=path.parent,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temporary_name, path)
    finally:
        temporary = Path(temporary_name)
        if temporary.exists():
            temporary.unlink()


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [
            {
                str(key): (value or "").strip()
                for key, value in row.items()
                if key is not None
            }
            for row in csv.DictReader(handle)
        ]


def parse_srt(path: Path) -> list[tuple[float, float, str]]:
    text = path.read_text(encoding="utf-8-sig")
    cues: list[tuple[float, float, str]] = []
    pattern = re.compile(
        r"(\d{2}):(\d{2}):(\d{2}),(\d{3})\s*-->\s*"
        r"(\d{2}):(\d{2}):(\d{2}),(\d{3})"
    )
    for block in re.split(r"\r?\n\r?\n", text):
        lines = [line.rstrip() for line in block.splitlines() if line.strip()]
        if len(lines) < 3:
            continue
        match = pattern.search(lines[1])
        if match is None:
            continue
        values = [int(value) for value in match.groups()]
        start = values[0] * 3600 + values[1] * 60 + values[2] + values[3] / 1000
        end = values[4] * 3600 + values[5] * 60 + values[6] + values[7] / 1000
        cues.append((start, end, "".join(lines[2:])))
    return cues


def notes_for_srt_rows(
    rows: Sequence[Mapping[str, str]],
    cues: Sequence[tuple[float, float, str]],
) -> list[str]:
    notes: list[str] = []
    for row in rows:
        start = float(row["start_sec"])
        end = float(row["end_sec"])
        notes.append(
            "".join(
                text
                for cue_start, cue_end, text in cues
                if cue_end > start and cue_start < end
            )
        )
    return notes


def load_storyboard(path: Path, srt_path: Path | None = None) -> list[StoryboardRow]:
    rows = read_csv(path)
    if not rows:
        raise ValueError(f"storyboard is empty: {path}")
    required = {"start_sec", "end_sec", "asset", "scene"}
    missing = required - set(rows[0])
    if missing:
        raise ValueError(f"storyboard {path} missing columns: {sorted(missing)}")
    notes = [row.get("note", "") for row in rows]
    if not any(notes) and srt_path is not None and srt_path.is_file():
        notes = notes_for_srt_rows(rows, parse_srt(srt_path))
    output: list[StoryboardRow] = []
    for index, (row, note) in enumerate(zip(rows, notes, strict=True), 1):
        start = float(row["start_sec"])
        end = float(row["end_sec"])
        if end <= start:
            raise ValueError(f"storyboard row {index} has non-positive duration")
        output.append(
            StoryboardRow(
                index=index,
                start_sec=start,
                end_sec=end,
                asset=row["asset"],
                scene=row["scene"],
                note=re.sub(r"\s+", "", note),
            )
        )
    return output


def normalize_timeline(rows: Sequence[StoryboardRow]) -> list[dict[str, float]]:
    normalized: list[dict[str, float]] = []
    previous_end = 0.0
    for row in rows:
        end = round(row.end_sec, 3)
        if end <= previous_end:
            raise ValueError("storyboard end times are not strictly increasing")
        normalized.append(
            {
                "start_sec": previous_end,
                "end_sec": end,
                "duration_sec": round(end - previous_end, 3),
            }
        )
        previous_end = end
    return normalized


def safe_title(value: str) -> str:
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", value).strip(" ._")
    title = re.sub(r"_+", "_", title)
    if not title:
        raise ValueError("scene title is empty after sanitization")
    return title


def safe_output_name(value: str) -> str:
    name = re.sub(r"[^\w\-.]+", "_", value, flags=re.UNICODE).strip("._")
    if not name:
        raise ValueError("output name is empty after sanitization")
    return name


def derive_title(note: str, scene: str, index: int) -> str:
    normalized = re.sub(r"[“”\"'《》]", "", note)
    clauses = [
        clause.strip()
        for clause in re.split(r"[，。！？；：,.!?;:—]+", normalized)
        if clause.strip()
    ]
    candidates: list[tuple[int, int, str]] = []
    for position, clause in enumerate(clauses):
        clause = re.sub(r"^(可是|可|然而|但|于是|所以|结果|这时|此时)", "", clause)
        clause = re.sub(r"^(书接上回|上回书说到|且说|要知道|正是)", "", clause)
        clause = clause.strip()
        length = len(clause)
        if not (3 <= length <= 12):
            continue
        if any(clause.startswith(prefix) for prefix in META_PREFIXES):
            continue
        if clause.startswith(("的", "了", "着", "是")):
            continue
        if clause.endswith(INCOMPLETE_TITLE_SUFFIXES):
            continue
        score = 0
        if any(alias in clause for aliases in ROLE_ALIASES.values() for alias in aliases):
            score += 5
        if any(hint in clause for hint in ACTION_HINTS):
            score += 4
        if position < 4:
            score += 2
        score -= abs(length - 7)
        candidates.append((score, position, clause))
    if candidates:
        best = max(candidates, key=lambda item: (item[0], -item[1]))[2]
        return safe_title(best[:10])
    scene_map = {
        "palace": "宫阙",
        "interior": "内景",
        "field": "外景",
    }
    return f"{index:02d}_{scene_map.get(scene, '场景')}"


def compact_description(note: str, limit: int = 135) -> str:
    cleaned = re.sub(r"[“”\"']", "", note)
    cleaned = cleaned.replace("书接上回。", "").replace("上回书说到，", "")
    chunks = [
        chunk.strip()
        for chunk in re.split(r"(?<=[。！？])", cleaned)
        if chunk.strip()
    ]
    selected: list[str] = []
    size = 0
    for chunk in chunks:
        if chunk.startswith(("要知道", "正是", "且听")):
            continue
        if size + len(chunk) > limit and selected:
            break
        selected.append(chunk)
        size += len(chunk)
        if size >= limit * 0.72:
            break
    result = "".join(selected) or cleaned
    return result[:limit].rstrip("，。；： ") + "。"


def content_safe_description(episode: int, scene_index: int, note: str) -> str:
    override = CONTENT_SAFE_SCENE_DESCRIPTIONS.get((episode, scene_index))
    return override or compact_description(note)


def stage_for(role_id: str, episode: int, scene_index: int) -> str:
    if role_id == "yan_song":
        return "elder"
    if role_id == "yan_shifan":
        return "prime"
    if role_id in {"lu_bing", "zeng_xian", "jiajing", "yang_bo", "yang_jisheng"}:
        return "prime"
    if role_id == "xia_yan":
        return "elder"
    if role_id == "zhang_cong":
        return "elder"
    if role_id == "xu_jie":
        return "young" if episode == 611 and scene_index == 3 else "prime"
    if role_id == "gao_gong":
        return "young" if episode <= 613 else "prime"
    if role_id == "zhang_juzheng":
        return "young"
    if role_id == "shen_lian":
        return "exile" if episode == 615 and scene_index >= 21 else "prime"
    if role_id in {"zhao_wenhua", "zhang_jing", "li_tianchong", "hu_zongxian"}:
        return "prime"
    if role_id == "chou_luan":
        return "decline"
    raise KeyError(f"unknown role stage mapping: {role_id}")


def default_roles(episode: int, scene_index: int) -> tuple[str, ...]:
    for start, end, roles in DEFAULT_CAST_RANGES.get(episode, ()):
        if start <= scene_index <= end:
            return roles
    return ()


def character_is_mentioned(note: str, role_id: str) -> bool:
    if role_id == "jiajing":
        note = re.sub(
            r"嘉靖(?:元|[零〇一二三四五六七八九十百千0-9]+)年",
            "",
            note,
        )
    return any(alias in note for alias in ROLE_ALIASES[role_id])


def infer_cast(note: str, episode: int, scene_index: int) -> list[dict[str, Any]]:
    detected: list[str] = []
    for role_id in ROLE_ALIASES:
        if character_is_mentioned(note, role_id):
            detected.append(role_id)
    for role_id in default_roles(episode, scene_index):
        if role_id not in detected:
            detected.append(role_id)
    members: list[dict[str, Any]] = []
    for order, role_id in enumerate(detected, 1):
        members.append(
            {
                "role_id": role_id,
                "stage_id": stage_for(role_id, episode, scene_index),
                "screen_order": order,
                "prominence": "lead" if order == 1 else "support",
            }
        )
    return members


def allowed_extra_people(note: str) -> str:
    if any(term in note for term in ("满朝文武", "百官", "众人", "群臣")):
        return "crowd"
    if any(term in note for term in ("所有人", "百姓", "士兵", "军士", "新科进士")):
        return "many"
    if any(term in note for term in ("两个", "几位", "几个", "一名", "一人")):
        return "few"
    return "none"


def load_finalized_assets(portrait_root: Path) -> dict[tuple[str, str, str], dict[str, Any]]:
    path = portrait_root / "review" / "head_review" / "state" / "finalizations.json"
    if not path.is_file():
        raise FileNotFoundError(f"finalization ledger is missing: {path}")
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    assets: dict[tuple[str, str, str], dict[str, Any]] = {}
    for entry in value.get("assets", {}).values():
        if not isinstance(entry, dict) or entry.get("library_id") != "609_882":
            continue
        role_id = str(entry.get("role_id") or "")
        stage_id = str(entry.get("stage_id") or "")
        kind = str(entry.get("kind") or "")
        finalized = Path(str(entry.get("finalized_path") or ""))
        if not role_id or not stage_id or kind not in {"head", "figure"}:
            continue
        if not finalized.is_absolute():
            finalized = portrait_root / finalized
        key = (role_id, stage_id, kind)
        assets[key] = {**entry, "path": finalized.resolve(strict=False)}
    return assets


def resolve_character_assets(
    portrait_root: Path,
    finalized: Mapping[tuple[str, str, str], Mapping[str, Any]],
    role_id: str,
    stage_id: str,
) -> CharacterAssets:
    selected: dict[str, Path] = {}
    sources: list[str] = []
    for kind, directory in (
        ("head", portrait_root / "assets" / "character_heads"),
        ("figure", portrait_root / "assets" / "character_figures_v1"),
    ):
        entry = finalized.get((role_id, stage_id, kind))
        if entry is not None:
            path = Path(entry["path"])
            expected = str(entry.get("sha256") or "").lower()
            if not path.is_file():
                raise FileNotFoundError(f"finalized {kind} is missing: {path}")
            actual = sha256_file(path)
            if expected and actual != expected:
                raise ValueError(
                    f"finalized {kind} SHA-256 mismatch for {role_id}/{stage_id}: "
                    f"{actual} != {expected}"
                )
            selected[kind] = path
            sources.append(f"finalized:{kind}")
            continue
        filename = FALLBACK_ASSET_NAMES.get((role_id, stage_id))
        if filename is None:
            raise FileNotFoundError(
                f"no {kind} asset rule for {role_id}/{stage_id}; "
                "the character must be finalized before keyframe generation"
            )
        path = directory / filename
        if not path.is_file():
            raise FileNotFoundError(f"fallback {kind} is missing: {path}")
        selected[kind] = path
        sources.append(f"legacy-approved:{kind}")
    return CharacterAssets(
        role_id=role_id,
        stage_id=stage_id,
        display_name=ROLE_DISPLAY[role_id],
        head=selected["head"],
        figure=selected["figure"],
        source="+".join(sources),
        head_sha256=sha256_file(selected["head"]),
        figure_sha256=sha256_file(selected["figure"]),
    )


def reference_bundle(
    cast: Sequence[Mapping[str, Any]],
    assets: Mapping[tuple[str, str], CharacterAssets],
) -> tuple[list[Path], list[str], dict[str, str]]:
    paths: list[Path] = []
    labels: list[str] = []
    kinds: dict[str, str] = {}
    include_heads = len(cast) <= 2
    for member in cast:
        role_id = str(member["role_id"])
        stage_id = str(member["stage_id"])
        asset = assets[(role_id, stage_id)]
        if include_heads:
            paths.append(asset.head)
            labels.append(f"[图{len(paths)}]={asset.display_name}定稿头图")
        paths.append(asset.figure)
        labels.append(f"[图{len(paths)}]={asset.display_name}定稿全身图")
        kinds[role_id] = "head+full" if include_heads else "full"
    if len(paths) > MAX_MUSE_REFERENCES:
        raise ValueError(f"scene has {len(paths)} references, above {MAX_MUSE_REFERENCES}")
    return paths, labels, kinds


def build_prompt(
    *,
    cast: Sequence[Mapping[str, Any]],
    reference_labels: Sequence[str],
    visual_description: str,
    note: str,
    identity_visibility: str,
    extra_people: str,
) -> str:
    names = "、".join(ROLE_DISPLAY[str(member["role_id"])] for member in cast)
    cast_rule = (
        f"具名人物按参考图依次为：{names}。保持每人的脸型、年龄、发型、"
        "胡须、服饰等级和体型，不得换脸、借脸或互换身份。"
        if cast
        else "不新增可识别的具名历史人物；只画剧情需要的无名人物。"
    )
    visibility_rule = {
        "required": "具名人物脸部清楚可辨，至少为四分之三正脸。",
        "partial": "具名人物可以侧脸或远景，但身份轮廓必须可辨。",
        "hidden": "具名人物只作为远景、背影或剪影，不强行展示正脸。",
    }[identity_visibility]
    extra_rule = {
        "none": "不出现额外人物。",
        "few": "只允许少量无名背景人物。",
        "crowd": "允许无名群臣或随从形成秩序清楚的背景层次。",
        "many": "允许较多无名士兵、百姓或人群，但不得抢主体。",
    }[extra_people]
    prompt = (
        f"{MING_STYLE_PROMPT}"
        f"画面内容：{visual_description}"
        f"叙事依据：{note[:170]}"
        "16:9横构图，前中后景清楚，主体五官、手部和衣纹完整，"
        "所有纸卷、旗帜、牌匾和奏疏保持空白，绝对不生成文字或符号。"
        f"参考图只锁定人物身份和服饰，不复制参考图背景、分栏或边框。"
        f"{cast_rule}{visibility_rule}{extra_rule}"
    )
    if reference_labels:
        prompt += "参考顺序：" + "；".join(reference_labels) + "。"
    if len(prompt) > 1600:
        prompt = prompt[:1596].rstrip("，。；： ") + "。"
    return prompt


def episode_title(muse_briefs: Path, episode: int) -> str:
    matches = sorted(muse_briefs.glob(f"第{episode}集_*.md"))
    if not matches:
        return f"第{episode}集"
    return matches[0].stem.split("_", 1)[-1]


def build_episode(
    *,
    episode: int,
    repo_root: Path,
    portrait_root: Path,
    productions_root: Path,
    finalized: Mapping[tuple[str, str, str], Mapping[str, Any]],
) -> dict[str, Any]:
    output_root = productions_root / f"{episode}_keyframes_v5"
    storyboard_path = repo_root / "storyboards" / STORYBOARDS[episode]
    srt_path = repo_root / "subtitles" / f"第{episode}集.srt"
    rows = load_storyboard(storyboard_path, srt_path)
    normalized = normalize_timeline(rows)
    keyframes_dir = output_root / "keyframes"
    qa_dir = keyframes_dir / "qa"
    keyframes_dir.mkdir(parents=True, exist_ok=True)
    qa_dir.mkdir(parents=True, exist_ok=True)

    used_assets: dict[tuple[str, str], CharacterAssets] = {}
    scenes: list[dict[str, Any]] = []
    scene_casts: list[dict[str, Any]] = []
    candidate_rows: list[dict[str, Any]] = []
    shots: list[dict[str, Any]] = []

    for row, timing in zip(rows, normalized, strict=True):
        scene_id = f"{row.index:02d}"
        title = derive_title(row.note, row.scene, row.index)
        cast = infer_cast(row.note, episode, row.index)
        for member in cast:
            key = (str(member["role_id"]), str(member["stage_id"]))
            if key not in used_assets:
                used_assets[key] = resolve_character_assets(
                    portrait_root,
                    finalized,
                    *key,
                )
        references, labels, kinds = reference_bundle(cast, used_assets)
        visibility = "required" if cast else "hidden"
        extra_people = allowed_extra_people(row.note)
        description = content_safe_description(episode, row.index, row.note)
        prompt_note = (
            description
            if (episode, row.index) in CONTENT_SAFE_SCENE_DESCRIPTIONS
            else row.note
        )
        prompt = build_prompt(
            cast=cast,
            reference_labels=labels,
            visual_description=description,
            note=prompt_note,
            identity_visibility=visibility,
            extra_people=extra_people,
        )
        image_name = safe_output_name(f"{scene_id}_{title}")
        image_path = keyframes_dir / f"{image_name}.png"
        ref_values = [path.resolve().as_posix() for path in references]
        ref_hashes = [sha256_file(path) for path in references]
        candidate_rows.append(
            {
                "name": image_name,
                "scene_id": scene_id,
                "prompt": prompt,
                "size": "1920*1080",
                "negative_prompt": MING_STYLE_NEGATIVE,
                "ref_images_json": json.dumps(ref_values, ensure_ascii=False),
                "ref_images_sha256_json": json.dumps(ref_hashes, ensure_ascii=False),
                "ref_kind_json": json.dumps(kinds, ensure_ascii=False, sort_keys=True),
                "provider": "new-api-muse",
                "model": "muse-image",
                "ref_roles_json": json.dumps(
                    [member["role_id"] for member in cast],
                    ensure_ascii=False,
                ),
                "cast_json": json.dumps(cast, ensure_ascii=False),
                "identity_visibility": visibility,
                "allowed_extra_people": extra_people,
                "source_scene": row.scene,
                "source_asset": row.asset,
            }
        )
        scenes.append(
            {
                "scene_id": scene_id,
                "title": title,
                "source_scene": row.scene,
                "source_asset": row.asset,
                "source_note": row.note,
                "prompt": prompt,
                "negative_prompt": MING_STYLE_NEGATIVE,
                "cast": cast,
                "identity_visibility": visibility,
                "allowed_extra_people": extra_people,
                "scene_requirements": {
                    "image_description": description,
                    "reference_paths": ref_values,
                    "reference_sha256": ref_hashes,
                },
            }
        )
        scene_casts.append(
            {
                "scene_id": scene_id,
                "members": cast,
                "identity_visibility": visibility,
                "allowed_extra_people": extra_people,
            }
        )
        duration = float(timing["duration_sec"])
        shots.append(
            {
                "shot": row.index,
                "shot_id": f"{episode}_s{row.index:03d}",
                "start_sec": timing["start_sec"],
                "end_sec": timing["end_sec"],
                "duration_sec": timing["duration_sec"],
                "scene_id": scene_id,
                "scene_title": title,
                "asset": f"keyframes/{image_name}.png",
                "segment_text": row.note,
                "motion": "push" if row.index % 3 else "pull",
                "local_motion": "人物动作自然，衣摆与烛火轻动，镜头稳定。",
                "video_prompt": (
                    "首帧严格锁定；保持明代工笔漫画、二维手绘、细墨线和平涂矿物色；"
                    "人物动作自然，构图稳定，不新增人物、不生成文字或水印。"
                ),
                "duration_api": "5" if duration < 5 else "10",
            }
        )

    reference_manifest = {
        "schema_version": 1,
        "generated_at": utc_now(),
        "episode": episode,
        "requirements": [
            {
                "role_id": asset.role_id,
                "stage_id": asset.stage_id,
                "display_name": asset.display_name,
                "source": asset.source,
                "head": asset.head.resolve().as_posix(),
                "head_sha256": asset.head_sha256,
                "figure": asset.figure.resolve().as_posix(),
                "figure_sha256": asset.figure_sha256,
            }
            for _, asset in sorted(used_assets.items())
        ],
    }
    write_csv(output_root / "keyframes_candidates.csv", candidate_rows)
    write_csv(output_root / "shots.csv", shots)
    atomic_json(
        output_root / "scene_casts.json",
        {"schema_version": 1, "scenes": scene_casts},
    )
    atomic_json(
        output_root / "scene_contracts.json",
        {
            "schema_version": 1,
            "episode": episode,
            "episode_title": episode_title(repo_root / "muse_briefs", episode),
            "scenes": scenes,
        },
    )
    atomic_json(output_root / "references" / "reference_manifest.json", reference_manifest)
    return {
        "episode": episode,
        "episode_title": episode_title(repo_root / "muse_briefs", episode),
        "output_root": output_root.resolve().as_posix(),
        "storyboard": storyboard_path.resolve().as_posix(),
        "scene_count": len(scenes),
        "duration_sec": round(float(shots[-1]["end_sec"]), 3),
        "references": len(reference_manifest["requirements"]),
        "candidate_manifest": (output_root / "keyframes_candidates.csv")
        .resolve()
        .as_posix(),
        "state_file": (qa_dir / "generation_state.jsonl").resolve().as_posix(),
    }


def plan_all(
    *,
    repo_root: Path,
    portrait_root: Path,
    productions_root: Path,
) -> dict[str, Any]:
    finalized = load_finalized_assets(portrait_root)
    episodes = [
        build_episode(
            episode=episode,
            repo_root=repo_root,
            portrait_root=portrait_root,
            productions_root=productions_root,
            finalized=finalized,
        )
        for episode in EPISODES
    ]
    result = {
        "schema_version": 1,
        "generated_at": utc_now(),
        "episode_range": [610, 620],
        "total_scenes": sum(item["scene_count"] for item in episodes),
        "portrait_root": portrait_root.resolve().as_posix(),
        "finalization_ledger": (
            portrait_root
            / "review"
            / "head_review"
            / "state"
            / "finalizations.json"
        ).resolve().as_posix(),
        "episodes": episodes,
    }
    atomic_json(repo_root / "tmp" / "610_620_keyframes_plan.json", result)
    return result


def difference_hash(image: Image.Image) -> str:
    sample = image.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    pixels = sample.tobytes()
    value = 0
    bit = 0
    for row in range(8):
        offset = row * 9
        for column in range(8):
            if pixels[offset + column] > pixels[offset + column + 1]:
                value |= 1 << bit
            bit += 1
    return f"{value:016x}"


def hamming_distance(first: str, second: str) -> int:
    return (int(first, 16) ^ int(second, 16)).bit_count()


def analyze_image(path: Path) -> dict[str, Any]:
    issues: list[str] = []
    record: dict[str, Any] = {
        "path": path.resolve().as_posix(),
        "name": path.stem,
        "status": "rejected",
        "issues": issues,
    }
    if not path.is_file():
        issues.append("missing")
        return record
    size = path.stat().st_size
    record["bytes"] = size
    if size < MIN_IMAGE_BYTES:
        issues.append(f"file_too_small:{size}")
    try:
        with Image.open(path) as image:
            image.load()
            record["width"], record["height"] = image.size
            if image.size != EXPECTED_SIZE:
                issues.append(f"unexpected_size:{image.width}x{image.height}")
            record["dhash"] = difference_hash(image)
            sample = image.convert("L")
            sample.thumbnail((512, 512), Image.Resampling.BILINEAR)
            stats = ImageStat.Stat(sample)
            record["luma_mean"] = round(float(stats.mean[0]), 3)
            record["luma_stddev"] = round(float(stats.stddev[0]), 3)
            low, high = sample.getextrema()
            record["luma_range"] = [low, high]
            if high <= 2 and stats.mean[0] <= 2:
                issues.append("all_black")
            if low >= 253 and stats.mean[0] >= 253:
                issues.append("all_white")
            if stats.stddev[0] < MIN_LUMA_STDDEV:
                issues.append("low_contrast")
    except (UnidentifiedImageError, OSError, ValueError) as error:
        record["status"] = "rejected"
        issues.append(f"decode_error:{error}")
        return record
    record["sha256"] = sha256_file(path)
    record["status"] = "generated_ok" if not issues else "rejected"
    return record


def load_font(size: int) -> ImageFont.ImageFont:
    candidates = (
        Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "msyh.ttc",
        Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "simhei.ttf",
    )
    for path in candidates:
        if path.is_file():
            return ImageFont.truetype(str(path), size=size)
    return ImageFont.load_default()


def write_contact_sheet(
    output: Path,
    episode: int,
    records: Sequence[Mapping[str, Any]],
) -> None:
    columns = 4
    tile_width = 480
    tile_height = 270
    gap = 18
    label_height = 42
    rows = math.ceil(len(records) / columns)
    width = columns * tile_width + (columns + 1) * gap
    height = rows * (tile_height + label_height + gap) + gap + 54
    canvas = Image.new("RGB", (width, height), (28, 30, 34))
    draw = ImageDraw.Draw(canvas)
    title_font = load_font(28)
    label_font = load_font(18)
    draw.text((gap, 12), f"第{episode}集 关键帧总览", fill=(240, 230, 205), font=title_font)
    for index, record in enumerate(records):
        row = index // columns
        column = index % columns
        left = gap + column * (tile_width + gap)
        top = 54 + gap + row * (tile_height + label_height + gap)
        status = str(record.get("status") or "")
        border = (80, 160, 100) if status == "generated_ok" else (190, 75, 65)
        draw.rectangle(
            (left, top, left + tile_width - 1, top + tile_height - 1),
            fill=(42, 45, 50),
            outline=border,
            width=3,
        )
        path = Path(str(record["path"]))
        if path.is_file():
            with Image.open(path) as image:
                preview = image.convert("RGB")
                preview.thumbnail((tile_width - 8, tile_height - 8), Image.Resampling.LANCZOS)
                preview_left = left + (tile_width - preview.width) // 2
                preview_top = top + (tile_height - preview.height) // 2
                canvas.paste(preview, (preview_left, preview_top))
                preview.close()
        name = str(record["name"])
        draw.text(
            (left + 4, top + tile_height + 8),
            name[:28],
            fill=(235, 235, 230),
            font=label_font,
        )
        if record.get("issues"):
            issue = ",".join(str(value) for value in record["issues"])
            draw.text(
                (left + 4, top + tile_height + 27),
                issue[:46],
                fill=(230, 120, 105),
                font=label_font,
            )
    output.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output, format="JPEG", quality=90)
    canvas.close()


def audit_episode(production: Mapping[str, Any]) -> dict[str, Any]:
    output_root = Path(str(production["output_root"]))
    manifest_path = output_root / "keyframes_candidates.csv"
    rows = read_csv(manifest_path)
    records = [analyze_image(output_root / "keyframes" / f"{row['name']}.png") for row in rows]
    duplicate_pairs: list[dict[str, Any]] = []
    for left_index, left in enumerate(records):
        if not left.get("dhash"):
            continue
        for right in records[left_index + 1 :]:
            if not right.get("dhash"):
                continue
            distance = hamming_distance(str(left["dhash"]), str(right["dhash"]))
            if distance <= NEAR_DUPLICATE_DISTANCE:
                duplicate_pairs.append(
                    {
                        "first": left["name"],
                        "second": right["name"],
                        "distance": distance,
                    }
                )
                left["issues"].append(f"near_duplicate:{right['name']}")
                right["issues"].append(f"near_duplicate:{left['name']}")
                if left["status"] == "generated_ok":
                    left["status"] = "review_required"
                if right["status"] == "generated_ok":
                    right["status"] = "review_required"
    qa_dir = output_root / "keyframes" / "qa"
    qa_dir.mkdir(parents=True, exist_ok=True)
    write_contact_sheet(qa_dir / "contact_sheet.jpg", int(production["episode"]), records)
    generated_manifest = {
        "schema_version": 1,
        "status": "complete",
        "created_at": utc_now(),
        "episode": production["episode"],
        "scenes": [
            {
                "scene_id": row["scene_id"],
                "name": row["name"],
                "path": record["path"],
                "sha256": record.get("sha256"),
                "prompt_sha256": hashlib.sha256(
                    row["prompt"].encode("utf-8")
                ).hexdigest(),
                "reference_sha256": sha256_json(
                    json.loads(row["ref_images_sha256_json"])
                ),
                "status": (
                    "generated"
                    if record["status"] in {"generated_ok", "review_required"}
                    else "rejected"
                ),
            }
            for row, record in zip(rows, records, strict=True)
        ],
    }
    atomic_json(qa_dir / "generation_manifest.json", generated_manifest)
    review_manifest = {
        "schema_version": 3,
        "approved_at": None,
        "status": "review_required",
        "episode": production["episode"],
        "scenes": [
            {
                "scene_id": row["scene_id"],
                "name": row["name"],
                "path": record["path"],
                "sha256": record.get("sha256"),
                "prompt_sha256": hashlib.sha256(
                    row["prompt"].encode("utf-8")
                ).hexdigest(),
                "reference_sha256": sha256_json(
                    json.loads(row["ref_images_sha256_json"])
                ),
                "status": record["status"],
                "approval_source": None,
            }
            for row, record in zip(rows, records, strict=True)
        ],
    }
    atomic_json(qa_dir / "review_manifest.json", review_manifest)
    report = {
        "schema_version": 1,
        "generated_at": utc_now(),
        "episode": production["episode"],
        "manifest": manifest_path.resolve().as_posix(),
        "contact_sheet": (qa_dir / "contact_sheet.jpg").resolve().as_posix(),
        "counts": {
            "total": len(records),
            "generated_ok": sum(
                record["status"] == "generated_ok" for record in records
            ),
            "review_required": sum(
                record["status"] == "review_required" for record in records
            ),
            "rejected": sum(record["status"] == "rejected" for record in records),
            "near_duplicate_pairs": len(duplicate_pairs),
        },
        "duplicate_pairs": duplicate_pairs,
        "images": records,
    }
    atomic_json(qa_dir / "_qa_report.json", report)
    return report


def audit_all(
    *,
    repo_root: Path,
    plan_path: Path,
) -> dict[str, Any]:
    plan = json.loads(plan_path.read_text(encoding="utf-8-sig"))
    reports = [audit_episode(production) for production in plan["episodes"]]
    all_images: list[dict[str, Any]] = []
    for report in reports:
        for image in report["images"]:
            all_images.append({"episode": report["episode"], **image})
    exact_duplicates: dict[str, list[str]] = {}
    by_sha: dict[str, list[str]] = {}
    for image in all_images:
        digest = str(image.get("sha256") or "")
        if digest:
            by_sha.setdefault(digest, []).append(str(image["name"]))
    exact_duplicates = {
        digest: names for digest, names in by_sha.items() if len(names) > 1
    }
    cross_episode_near_duplicates: list[dict[str, Any]] = []
    for index, first in enumerate(all_images):
        if not first.get("dhash"):
            continue
        for second in all_images[index + 1 :]:
            if first["episode"] == second["episode"] or not second.get("dhash"):
                continue
            distance = hamming_distance(str(first["dhash"]), str(second["dhash"]))
            if distance <= NEAR_DUPLICATE_DISTANCE:
                cross_episode_near_duplicates.append(
                    {
                        "first_episode": first["episode"],
                        "first": first["name"],
                        "second_episode": second["episode"],
                        "second": second["name"],
                        "distance": distance,
                    }
                )
    result = {
        "schema_version": 1,
        "generated_at": utc_now(),
        "episode_range": [610, 620],
        "totals": {
            "scenes": sum(report["counts"]["total"] for report in reports),
            "generated_ok": sum(
                report["counts"]["generated_ok"] for report in reports
            ),
            "review_required": sum(
                report["counts"]["review_required"] for report in reports
            ),
            "rejected": sum(report["counts"]["rejected"] for report in reports),
            "near_duplicate_pairs": sum(
                report["counts"]["near_duplicate_pairs"] for report in reports
            ),
            "exact_duplicate_groups": len(exact_duplicates),
            "cross_episode_near_duplicate_pairs": len(
                cross_episode_near_duplicates
            ),
        },
        "exact_duplicates": exact_duplicates,
        "cross_episode_near_duplicates": cross_episode_near_duplicates,
        "episodes": reports,
    }
    atomic_json(repo_root / "tmp" / "610_620_keyframes_audit.json", result)
    index_rows: list[dict[str, Any]] = []
    for production in plan["episodes"]:
        episode = int(production["episode"])
        root = Path(str(production["output_root"]))
        rows = read_csv(root / "keyframes_candidates.csv")
        qa_report = json.loads(
            (root / "keyframes" / "qa" / "_qa_report.json").read_text(
                encoding="utf-8"
            )
        )
        records = {
            str(record["name"]): record for record in qa_report["images"]
        }
        for row in rows:
            record = records[row["name"]]
            index_rows.append(
                {
                    "episode": episode,
                    "scene_id": row["scene_id"],
                    "title": row["name"].split("_", 1)[-1],
                    "path": record["path"],
                    "sha256": record.get("sha256") or "",
                    "status": record["status"],
                    "contact_sheet": qa_report["contact_sheet"],
                }
            )
    index_root = repo_root / "productions" / "610_620_keyframes_v5"
    write_csv(index_root / "keyframe_index.csv", index_rows)
    atomic_json(
        index_root / "index.json",
        {
            "schema_version": 1,
            "episode_range": [610, 620],
            "totals": result["totals"],
            "episodes": [
                {
                    "episode": report["episode"],
                    "contact_sheet": report["contact_sheet"],
                    "counts": report["counts"],
                }
                for report in reports
            ],
        },
    )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build and audit 610-620 keyframe production manifests."
    )
    parser.add_argument("command", choices=("plan", "audit"))
    parser.add_argument("--repo-root", type=Path, default=REPOSITORY_ROOT)
    parser.add_argument("--portrait-root", type=Path, default=DEFAULT_PORTRAIT_ROOT)
    parser.add_argument(
        "--productions-root",
        type=Path,
        default=REPOSITORY_ROOT / "productions",
    )
    parser.add_argument(
        "--plan",
        type=Path,
        default=REPOSITORY_ROOT / "tmp" / "610_620_keyframes_plan.json",
    )
    args = parser.parse_args()
    if args.command == "plan":
        result = plan_all(
            repo_root=args.repo_root.resolve(),
            portrait_root=args.portrait_root.resolve(),
            productions_root=args.productions_root.resolve(),
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    result = audit_all(
        repo_root=args.repo_root.resolve(),
        plan_path=args.plan.resolve(),
    )
    print(json.dumps(result["totals"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

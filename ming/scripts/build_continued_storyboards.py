from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from PIL import Image, ImageDraw, ImageFont, ImageOps

try:
    from scripts.portrait_assets import (
        portrait_library_root,
        resolve_asset,
    )
except ImportError:  # Direct CLI execution.
    from portrait_assets import (  # type: ignore[no-redef]
        portrait_library_root,
        resolve_asset,
    )

ROOT = Path(__file__).resolve().parents[1]
BIBLE_PATH = resolve_asset("character_refs/_character_bible.json")
HEAD_DIR = resolve_asset("assets/character_heads")
ASSET_DIR = ROOT / "assets"
MIN_GROUP_SECONDS = 14.0
MAX_GROUP_SECONDS = 30.0
IMAGE_MAX_PROMPT = 500
IMAGE_MAX_NEGATIVE = 200
STORYBOARD_FIELDS = ["start_sec", "end_sec", "asset", "scene", "note"]

EPISODES = {
    621: "胡宗宪上任",
    622: "绝世高手俞大猷",
    623: "天下第一幕僚",
    624: "海盗汪直",
    625: "和尚徐海",
    626: "王翠翘",
    627: "徐海入侵",
    628: "徐海覆灭",
    629: "汪直上岸",
    630: "戚继光登场",
}

EPISODE_CORE_CAST = {
    621: ["hu_zongxian", "zhang_jing", "zhao_wenhua", "jiajing"],
    622: ["yu_dayou", "hu_zongxian", "jiajing"],
    623: ["xu_wei", "yu_dayou", "hu_zongxian"],
    624: ["wang_zhi", "xu_weixue", "xu_hai", "hu_zongxian"],
    625: ["xu_hai", "xu_qianxue", "wang_zhi"],
    626: ["wang_cuiqiao", "xu_hai", "luo_longwen", "chen_dong", "ma_ye", "xu_wei"],
    627: ["xu_hai", "wang_cuiqiao", "chen_dong", "ma_ye", "yu_dayou", "hu_zongxian", "mao_haifeng"],
    628: ["xu_hai", "xia_zheng", "chen_dong", "ma_ye", "xu_hong", "hu_zongxian", "yu_dayou", "wang_cuiqiao"],
    629: ["wang_zhi", "mao_haifeng", "wang_bengu", "xia_zheng", "hu_zongxian"],
    630: ["qi_jiguang", "yu_dayou", "mao_haifeng", "wang_bengu", "wang_zhi", "hu_zongxian", "xu_wei"],
}

ROLE_ALIASES = {
    "yu_dayou": ["俞大猷", "俞大侠"],
    "xu_wei": ["徐渭", "徐文长", "徐师爷", "文长", "青藤"],
    "wang_zhi": ["汪直", "王直", "汪老板", "老船主", "五峰"],
    "xu_weixue": ["徐惟学"],
    "xu_hai": ["徐海", "普静", "徐明山"],
    "xu_qianxue": ["徐乾学"],
    "wang_cuiqiao": ["王翠翘", "翠翘"],
    "luo_longwen": ["罗龙文"],
    "chen_dong": ["陈东"],
    "ma_ye": ["麻叶"],
    "xu_hong": ["徐洪"],
    "xia_zheng": ["夏正"],
    "mao_haifeng": ["毛海峰"],
    "wang_bengu": ["王本固", "王御史"],
    "qi_jiguang": ["戚继光"],
    "hu_zongxian": ["胡宗宪", "胡总督", "胡梅林", "胡大人"],
    "zhang_jing": ["张经", "张总督"],
    "li_tianchong": ["李天宠"],
    "zhao_wenhua": ["赵文华", "赵侍郎"],
    "yan_song": ["严嵩"],
    "jiajing": ["嘉靖帝", "嘉靖皇帝", "皇帝"],
}

STYLE_POSITIVE = (
    "Ming dynasty 2D historical animation storyboard, flat cut-paper shapes, "
    "hand-inked tapered contours, mineral gouache blocks, adult caricature, "
    "cinematic 16:9 staging, historically informed costume, clear foreground, "
    "middle ground and background, bottom subtitle-safe black bar, no text"
)
STYLE_NEGATIVE = (
    "3D render, photorealistic, modern anime, chibi, glossy giant eyes, identical round faces, "
    "text, captions, watermark, logo, malformed hands, duplicate faces"
)

SCENE_KEYWORDS = {
    "prison": ["牢", "刑", "入狱", "镣铐", "问罪", "处死", "问斩", "首级", "罪名"],
    "coast": ["海", "船", "港", "岛", "水军", "舰队", "波涛", "岸边", "上岸", "江面"],
    "temple": ["和尚", "少林", "寺庙", "撞钟", "念经", "僧人"],
    "field": ["战", "军", "兵", "倭", "攻", "刀", "枪", "炮", "城墙", "边", "杀", "阵"],
    "palace": ["皇帝", "朝廷", "嘉靖", "内阁", "朝堂", "御", "圣旨", "官"],
}

# Keep location matching compound so character names do not trigger coastal scenes.
SCENE_KEYWORDS["coast"] = [
    "\u6d77\u6218",
    "\u6d77\u4e0a",
    "\u6d77\u9762",
    "\u6d77\u8fb9",
    "\u6d77\u5cb8",
    "\u6d77\u6e2f",
    "\u6d77\u5c9b",
    "\u6e21\u6d77",
    "\u51fa\u6d77",
    "\u5165\u6d77",
    "\u8239",
    "\u6e2f",
    "\u5c9b",
    "\u6c34\u519b",
    "\u6c34\u5e08",
    "\u8230\u961f",
    "\u6218\u8239",
    "\u8239\u53ea",
    "\u8239\u961f",
    "\u6ce2\u6d9b",
    "\u5cb8\u8fb9",
    "\u4e0a\u5cb8",
    "\u6c5f\u9762",
]
SCENE_KEYWORDS["palace"] = [
    "\u7687\u5e1d",
    "\u671d\u5ef7",
    "\u5609\u9756",
    "\u5185\u9601",
    "\u671d\u5802",
    "\u5fa1",
    "\u5723\u65e8",
    "\u5bab\u6bbf",
    "\u5927\u6bbf",
    "\u91d1\u92ee\u6bbf",
    "\u5348\u95e8",
]
SCENE_LABELS = {

    "palace": "宫廷",
    "interior": "室内",
    "field": "战地",
    "coast": "海港",
    "prison": "牢狱",
    "temple": "寺院",
    "city": "街市",
}

ROBE_COLORS = {
    "palace": (126, 42, 38),
    "interior": (48, 76, 104),
    "field": (48, 86, 66),
    "coast": (42, 88, 105),
    "prison": (78, 62, 52),
    "temple": (108, 74, 50),
    "city": (83, 67, 98),
}


@dataclass(frozen=True)
class SrtCue:
    start: float
    end: float
    text: str


def storyboard_output_path(episode: int) -> Path:
    return ROOT / "storyboards" / f"第{episode:03d}集_v3.csv"


def manifest_output_path(episode: int) -> Path:
    return ROOT / "ai_manifests" / f"第{episode:03d}集_manifest.csv"


def storyboard_paths(episode: int) -> dict[str, Path]:
    title = EPISODES[episode]
    stem = f"第{episode:03d}集_{title}"
    return {
        "storyboard": storyboard_output_path(episode),
        "manifest": manifest_output_path(episode),
        "srt": ROOT / "srts_continued_audio" / "srts" / f"{stem}.srt",
        "qa": ROOT / "srts_continued_audio" / "qa" / f"{stem}.json",
        "audio": ROOT / "srts_continued_audio" / "audio" / f"{stem}.wav",
    }


def load_character_bible(path: Path = BIBLE_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _srt_seconds(value: str) -> float:
    match = re.fullmatch(r"(\d+):(\d+):(\d+)(?:,(\d+))?", value.strip())
    if not match:
        raise ValueError(f"invalid SRT time: {value!r}")
    hours, minutes, seconds, millis = match.groups()
    return (
        int(hours) * 3600
        + int(minutes) * 60
        + int(seconds)
        + int(millis or "0") / 1000.0
    )


def parse_srt(path: Path) -> list[SrtCue]:
    content = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    cues: list[SrtCue] = []
    for block in re.split(r"\n{2,}", content.strip()):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if len(lines) < 3 or "-->" not in lines[1]:
            continue
        start_value, end_value = [part.strip() for part in lines[1].split("-->", 1)]
        cues.append(
            SrtCue(
                _srt_seconds(start_value),
                _srt_seconds(end_value),
                "".join(lines[2:]),
            )
        )
    if not cues:
        raise ValueError(f"no cues found in {path}")
    return cues


def _normalized(value: str) -> str:
    return re.sub(
        r"[\s，。！？；：、“”‘’《》〈〉—…,.!?;:'\"()（）\-]",
        "",
        value,
    )


def group_cues(cues: list[SrtCue]) -> list[list[SrtCue]]:
    groups: list[list[SrtCue]] = []
    index = 0
    while index < len(cues):
        group_start = cues[index].start
        group = [cues[index]]
        index += 1
        while index < len(cues):
            current_end = group[-1].end
            current_duration = current_end - group_start
            next_duration = cues[index].end - group_start
            if current_duration >= MIN_GROUP_SECONDS and (
                current_duration >= MAX_GROUP_SECONDS or next_duration > MAX_GROUP_SECONDS
            ):
                break
            group.append(cues[index])
            index += 1
        groups.append(group)
    if len(groups) > 1:
        tail = groups[-1]
        previous = groups[-2]
        while len(previous) > 1:
            tail_duration = tail[-1].end - tail[0].start
            if tail_duration >= MIN_GROUP_SECONDS:
                break
            previous_duration = previous[-2].end - previous[0].start
            if previous_duration < MIN_GROUP_SECONDS:
                break
            tail.insert(0, previous.pop())
        tail_duration = tail[-1].end - tail[0].start
        if tail_duration < MIN_GROUP_SECONDS:
            previous.extend(groups.pop())
    return groups


def scene_for_text(text: str) -> str:
    for scene, keywords in SCENE_KEYWORDS.items():
        if any(keyword in text for keyword in keywords):
            return scene
    if any(keyword in text for keyword in ["街", "酒", "市", "客栈", "城"]):
        return "city"
    return "interior"


def roles_for_text(text: str) -> list[str]:
    found: list[str] = []
    for role_id, aliases in ROLE_ALIASES.items():
        if any(alias in text for alias in aliases):
            found.append(role_id)
    if "jiajing" not in found and re.search(
        r"嘉靖(?!\d|[一二三四五六七八九十百千零〇]+年)", text
    ):
        found.insert(0, "jiajing")
    return found


def build_storyboard(episode: int) -> list[dict[str, Any]]:
    paths = storyboard_paths(episode)
    cues = parse_srt(paths["srt"])
    groups = group_cues(cues)
    rows: list[dict[str, Any]] = []
    for index, group in enumerate(groups, 1):
        next_start = groups[index][0].start if index < len(groups) else group[-1].end
        start = 0.0 if index == 1 else group[0].start
        note = " ".join(cue.text for cue in group)
        rows.append(
            {
                "start_sec": round(start, 3),
                "end_sec": round(next_start, 3),
                "duration": round(next_start - start, 3),
                "asset": f"{episode}_board_{index:03d}.jpg",
                "scene": scene_for_text(note),
                "note": note,
            }
        )
    return rows


def write_storyboard(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=STORYBOARD_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row[field] for field in STORYBOARD_FIELDS})


def read_storyboard(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != STORYBOARD_FIELDS:
            raise ValueError(f"unexpected storyboard header: {reader.fieldnames}")
        return [
            {
                **row,
                "start_sec": float(row["start_sec"]),
                "end_sec": float(row["end_sec"]),
                "duration": round(float(row["end_sec"]) - float(row["start_sec"]), 3),
            }
            for row in reader
        ]


def _clip(text: str, limit: int) -> str:
    value = " ".join(text.split())
    if len(value) <= limit:
        return value
    return value[:limit].rsplit(" ", 1)[0].rstrip(" ,;:") + "..."


def image_prompt(row: dict[str, Any], bible: dict[str, Any]) -> str:
    roles = roles_for_text(row["note"])
    cast = ", ".join(role.replace("_", " ") for role in roles[:3]) or "Ming narrator tableau"
    scene = SCENE_LABELS[row["scene"]]
    prompt = (
        f"{STYLE_POSITIVE}. Scene: {scene}. Cast: {cast}. "
        f"Beat: {_clip(row['note'], 150)}"
    )
    if len(prompt) > IMAGE_MAX_PROMPT:
        prompt = prompt[: IMAGE_MAX_PROMPT - 3].rstrip(" ,;:") + "..."
    return prompt


def build_image_manifest() -> list[dict[str, str]]:
    bible = load_character_bible()
    rows: list[dict[str, str]] = []
    for episode in EPISODES:
        for row in build_storyboard(episode):
            rows.append(
                {
                    "name": Path(row["asset"]).stem,
                    "prompt": image_prompt(row, bible),
                    "size": "1920*1080",
                    "negative_prompt": STYLE_NEGATIVE,
                }
            )
    return rows


def write_image_manifest(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["name", "prompt", "size", "negative_prompt"],
        )
        writer.writeheader()
        writer.writerows(rows)


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = [
        Path("C:/Windows/Fonts/msyhbd.ttc" if bold else "C:/Windows/Fonts/msyh.ttc"),
        Path("C:/Windows/Fonts/simhei.ttf"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return ImageFont.truetype(str(candidate), size)
    return ImageFont.load_default(size=size)


def _text_center(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    size: int,
    fill: tuple[int, int, int],
    *,
    bold: bool = False,
) -> None:
    font = _font(size, bold)
    box = draw.textbbox((0, 0), text, font=font)
    draw.text(
        (x - (box[2] - box[0]) / 2, y - (box[3] - box[1]) / 2 - box[1]),
        text,
        font=font,
        fill=fill,
    )


def _paper_background(seed: int) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    rng = random.Random(seed)
    image = Image.new("RGB", (1920, 1080), "#e8dcc4")
    draw = ImageDraw.Draw(image)
    for y in range(1080):
        tone = int(18 * y / 1080)
        draw.line((0, y, 1920, y), fill=(232 - tone, 220 - tone, 196 - tone))
    for _ in range(7000):
        x, y = rng.randrange(1920), rng.randrange(1080)
        shade = rng.choice([(216, 203, 178), (244, 236, 218), (199, 184, 157)])
        draw.point((x, y), fill=shade)
    return image, draw


def _draw_palace(draw: ImageDraw.ImageDraw, offset: int) -> None:
    draw.rectangle((0, 0, 1920, 790), fill=(224, 173, 66))
    draw.polygon(
        [(40, 220), (1880, 220), (1740, 45), (180, 45)],
        fill=(42, 34, 29),
        outline=(81, 27, 23),
    )
    draw.rectangle((110 - offset, 220, 1810 - offset, 790), fill=(176, 48, 42), outline=(91, 25, 22), width=8)
    for x in range(160 - offset, 1700, 230):
        draw.rectangle((x, 285, x + 112, 765), fill=(139, 35, 34), outline=(83, 22, 21), width=6)
        draw.rectangle((x + 24, 338, x + 88, 580), fill=(219, 166, 78), outline=(83, 22, 21), width=3)
    draw.rectangle((0, 790, 1920, 950), fill=(112, 91, 70))
    for x in range(-100, 2020, 180):
        draw.line((x, 790, x + 220, 950), fill=(151, 122, 88), width=4)


def _draw_interior(draw: ImageDraw.ImageDraw, offset: int) -> None:
    draw.rectangle((0, 0, 1920, 790), fill=(218, 201, 170))
    draw.rectangle((90, 90, 1830, 750), fill=(233, 221, 196), outline=(67, 43, 31), width=10)
    for x in range(170 - offset, 1800, 220):
        draw.rectangle((x, 90, x + 104, 750), fill=(114, 76, 54), outline=(65, 39, 29), width=5)
        draw.rectangle((x + 22, 125, x + 82, 705), fill=(185, 164, 127), outline=(78, 52, 38), width=3)
    draw.rectangle((690, 180, 1230, 520), fill=(242, 232, 210), outline=(80, 49, 34), width=10)
    draw.rectangle((760, 720, 1160, 880), fill=(91, 53, 37), outline=(49, 31, 23), width=8)
    draw.rectangle((0, 790, 1920, 950), fill=(104, 69, 53))


def _draw_field(draw: ImageDraw.ImageDraw, offset: int) -> None:
    draw.rectangle((0, 0, 1920, 520), fill=(161, 203, 190))
    draw.rectangle((0, 520, 1920, 800), fill=(117, 160, 112))
    for x in range(-180 - offset, 2200, 360):
        draw.ellipse((x, 350, x + 540, 620), fill=(83, 129, 92))
    draw.rectangle((0, 800, 1920, 950), fill=(98, 116, 74))
    draw.rectangle((1270, 420, 1740, 790), fill=(132, 119, 96), outline=(55, 49, 40), width=9)
    for x in range(1300, 1720, 80):
        draw.rectangle((x, 420, x + 35, 490), fill=(162, 145, 112))
    draw.line((0, 700, 1920, 700), fill=(205, 190, 152), width=20)


def _draw_coast(draw: ImageDraw.ImageDraw, offset: int) -> None:
    draw.rectangle((0, 0, 1920, 510), fill=(128, 188, 207))
    draw.rectangle((0, 510, 1920, 950), fill=(39, 105, 139))
    for y, color in [(570, (217, 233, 222)), (650, (103, 163, 180)), (750, (213, 228, 214)), (850, (76, 139, 161))]:
        points = []
        for x in range(-100, 2040, 80):
            points.append((x, y + int(math.sin((x + offset) / 95) * 14)))
        points.extend([(1920, 950), (0, 950)])
        draw.polygon(points, fill=color)
    draw.polygon([(1100, 520), (1320, 290), (1500, 520)], fill=(156, 67, 43), outline=(62, 33, 27))
    draw.line((1310, 315, 1310, 660), fill=(57, 42, 34), width=12)
    draw.polygon([(1310, 365), (1600, 470), (1310, 520)], fill=(235, 215, 172), outline=(57, 42, 34))
    draw.rectangle((0, 800, 420, 950), fill=(173, 146, 101))


def _draw_prison(draw: ImageDraw.ImageDraw, offset: int) -> None:
    draw.rectangle((0, 0, 1920, 950), fill=(64, 57, 52))
    for y in range(0, 800, 90):
        for x in range(-40 - offset, 1940, 150):
            draw.rectangle((x, y, x + 145, y + 86), fill=(84 + (x // 150) % 3 * 6, 72, 62), outline=(43, 39, 36), width=2)
    for x in range(220 - offset, 1800, 270):
        draw.line((x, 40, x, 850), fill=(35, 32, 30), width=18)
    draw.rectangle((0, 790, 1920, 950), fill=(35, 31, 28))
    draw.ellipse((90 - offset, 120, 250 - offset, 330), fill=(213, 145, 54), outline=(64, 37, 23), width=8)


def _draw_temple(draw: ImageDraw.ImageDraw, offset: int) -> None:
    draw.rectangle((0, 0, 1920, 470), fill=(184, 177, 148))
    draw.rectangle((0, 470, 1920, 950), fill=(113, 104, 80))
    draw.polygon([(180, 390), (1740, 390), (1510, 160), (400, 160)], fill=(92, 42, 34), outline=(44, 29, 25))
    draw.rectangle((260 - offset, 390, 1660 - offset, 820), fill=(125, 47, 38), outline=(44, 29, 25), width=9)
    for x in range(340 - offset, 1550, 220):
        draw.rectangle((x, 455, x + 100, 820), fill=(56, 35, 29), outline=(30, 25, 23), width=5)
    draw.ellipse((780, 520, 1140, 880), fill=(66, 45, 33), outline=(28, 24, 22), width=10)
    draw.rectangle((930, 500, 990, 900), fill=(46, 36, 29))


def _draw_city(draw: ImageDraw.ImageDraw, offset: int) -> None:
    draw.rectangle((0, 0, 1920, 470), fill=(194, 191, 175))
    draw.rectangle((0, 470, 1920, 950), fill=(151, 119, 89))
    for x in range(-200 - offset, 2100, 340):
        draw.rectangle((x, 300, x + 285, 770), fill=(225, 213, 190), outline=(77, 57, 44), width=7)
        draw.polygon([(x - 35, 300), (x + 320, 300), (x + 245, 210), (x + 35, 210)], fill=(81, 49, 41))
        draw.rectangle((x + 80, 380, x + 205, 770), fill=(113, 69, 49))
    draw.rectangle((0, 820, 1920, 950), fill=(101, 85, 70))


def _draw_scene(draw: ImageDraw.ImageDraw, scene: str, offset: int) -> None:
    {
        "palace": _draw_palace,
        "interior": _draw_interior,
        "field": _draw_field,
        "coast": _draw_coast,
        "prison": _draw_prison,
        "temple": _draw_temple,
        "city": _draw_city,
    }[scene](draw, offset)


def _head_path(role_id: str) -> Path:
    return resolve_asset(
        Path("assets") / "character_heads" / f"{role_id}_prime.png",
        root=ROOT,
    )


def _head_for_role(role_id: str) -> Path:
    direct = _head_path(role_id)
    if direct.is_file():
        return direct
    head_roots = (
        HEAD_DIR,
        portrait_library_root() / "assets" / "character_heads",
    )
    candidates = sorted(
        {
            path
            for head_root in head_roots
            for path in head_root.glob(f"{role_id}_*.png")
        }
    )
    if not candidates:
        raise FileNotFoundError(f"no character head found for {role_id}")
    return candidates[0]


def _paste_actor(
    image: Image.Image,
    role_id: str,
    display_name: str,
    center_x: int,
    base_y: int,
    scale: float,
    robe_color: tuple[int, int, int],
    facing: int,
) -> None:
    draw = ImageDraw.Draw(image)
    width = int(480 * scale)
    height = int(610 * scale)
    body_top = base_y - int(290 * scale)
    draw.polygon(
        [
            (center_x - int(230 * scale), base_y),
            (center_x - int(155 * scale), body_top),
            (center_x + int(155 * scale), body_top),
            (center_x + int(230 * scale), base_y),
        ],
        fill=robe_color,
        outline=(38, 31, 27),
    )
    draw.rectangle(
        (
            center_x - int(78 * scale),
            body_top,
            center_x + int(78 * scale),
            body_top + int(105 * scale),
        ),
        fill=(238, 221, 194),
        outline=(38, 31, 27),
        width=max(3, int(5 * scale)),
    )
    head_size = int(420 * scale)
    head_left = center_x - head_size // 2 + facing * int(12 * scale)
    head_top = body_top - int(270 * scale)
    with Image.open(_head_for_role(role_id)) as source:
        portrait = ImageOps.fit(
            source.convert("RGB"),
            (head_size, head_size),
            method=Image.Resampling.LANCZOS,
            centering=(0.5, 0.42),
        )
    mask = Image.new("L", (head_size, head_size), 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.ellipse((8, 8, head_size - 8, head_size - 8), fill=255)
    outline = Image.new("RGBA", (head_size, head_size), (0, 0, 0, 0))
    outline_draw = ImageDraw.Draw(outline)
    outline_draw.ellipse((6, 6, head_size - 6, head_size - 6), outline=(31, 26, 23, 255), width=max(5, int(8 * scale)))
    image.paste(portrait, (head_left, head_top), mask)
    image.alpha_composite(outline, (head_left, head_top))
    label_width = int(210 * scale)
    label_y = base_y + int(15 * scale)
    draw.rounded_rectangle(
        (
            center_x - label_width // 2,
            label_y,
            center_x + label_width // 2,
            label_y + int(54 * scale),
        ),
        radius=9,
        fill=(242, 233, 214),
        outline=(40, 34, 29),
        width=3,
    )
    _text_center(
        draw,
        center_x,
        label_y + int(27 * scale),
        display_name,
        max(18, int(25 * scale)),
        (37, 32, 29),
        bold=True,
    )
    draw.line(
        (
            center_x + int(18 * scale),
            body_top + int(20 * scale),
            center_x + facing * int(124 * scale),
            body_top + facing * int(15 * scale),
        ),
        fill=(42, 35, 30),
        width=max(3, int(5 * scale)),
    )


def render_board(
    episode: int,
    row: dict[str, Any],
    output: Path,
    *,
    bible: dict[str, Any] | None = None,
) -> Path:
    bible = bible or load_character_bible()
    seed_text = f"{episode}:{row['asset']}:{row['note']}"
    seed = int(hashlib.sha256(seed_text.encode("utf-8")).hexdigest()[:12], 16)
    image, draw = _paper_background(seed)
    image = image.convert("RGBA")
    draw = ImageDraw.Draw(image)
    _draw_scene(draw, row["scene"], seed % 180)
    draw.rectangle((0, 0, 1920, 104), fill=(31, 27, 25, 226))
    draw.rectangle((0, 920, 1920, 1080), fill=(22, 20, 19, 255))
    episode_title = f"第{episode:03d}集 · {EPISODES[episode]}"
    draw.text((48, 27), episode_title, font=_font(32, True), fill=(241, 230, 207))
    draw.text(
        (1540, 29),
        f"{row['start_sec']:06.2f}s / {row['asset']}",
        font=_font(23),
        fill=(222, 206, 178),
    )
    found_roles = roles_for_text(row["note"])
    if not found_roles:
        core = EPISODE_CORE_CAST[episode]
        found_roles = [core[(seed // 17) % len(core)]]
    for role_id in EPISODE_CORE_CAST[episode]:
        if role_id not in found_roles and len(found_roles) < 2:
            if any(role_id == item for item in EPISODE_CORE_CAST[episode]):
                found_roles.append(role_id)
    found_roles = [role for role in found_roles if role in bible["roles"]][:2]
    if len(found_roles) == 1:
        _paste_actor(
            image,
            found_roles[0],
            bible["roles"][found_roles[0]]["display_name"],
            970,
            850,
            1.08,
            ROBE_COLORS[row["scene"]],
            1,
        )
    elif len(found_roles) >= 2:
        _paste_actor(
            image,
            found_roles[0],
            bible["roles"][found_roles[0]]["display_name"],
            650,
            850,
            0.93,
            ROBE_COLORS[row["scene"]],
            1,
        )
        _paste_actor(
            image,
            found_roles[1],
            bible["roles"][found_roles[1]]["display_name"],
            1280,
            850,
            0.93,
            ROBE_COLORS[row["scene"]],
            -1,
        )
    scene_label = SCENE_LABELS[row["scene"]]
    draw.rectangle((50, 128, 256, 182), fill=(39, 33, 29, 226), outline=(202, 166, 102), width=3)
    _text_center(draw, 153, 155, scene_label, 25, (240, 225, 196), bold=True)
    draw.rectangle((0, 938, 1920, 966), fill=(54, 45, 38))
    total_duration = row.get("progress_end") or build_storyboard(episode)[-1]["end_sec"]
    progress = int(1920 * row["end_sec"] / max(1.0, total_duration))
    draw.rectangle((0, 938, progress, 944), fill=(178, 53, 44))
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".tmp.jpg")
    image.convert("RGB").save(temporary, format="JPEG", quality=92, optimize=True)
    temporary.replace(output)
    return output


def render_all_boards(episodes: Iterable[int] = EPISODES) -> list[Path]:
    bible = load_character_bible()
    outputs: list[Path] = []
    for episode in episodes:
        rows = build_storyboard(episode)
        total = rows[-1]["end_sec"]
        for row in rows:
            row["progress_end"] = total
            outputs.append(render_board(episode, row, ASSET_DIR / row["asset"], bible=bible))
    return outputs


def make_character_contact_sheet(output: Path) -> Path:
    bible = load_character_bible()
    role_ids = [
        role_id
        for role_id, role in bible["roles"].items()
        if role["first_episode"] >= 621
    ]
    columns = 5
    cell_width, cell_height = 384, 292
    rows = math.ceil(len(role_ids) / columns)
    sheet = Image.new("RGB", (columns * cell_width, 78 + rows * cell_height), "#d8cbb1")
    draw = ImageDraw.Draw(sheet)
    draw.rectangle((0, 0, sheet.width, 78), fill=(41, 35, 30))
    _text_center(draw, sheet.width // 2, 39, "621-630 角色定型头像", 34, (243, 230, 204), bold=True)
    for index, role_id in enumerate(role_ids):
        role = bible["roles"][role_id]
        x = (index % columns) * cell_width
        y = 78 + (index // columns) * cell_height
        with Image.open(_head_for_role(role_id)) as source:
            portrait = ImageOps.fit(source.convert("RGB"), (cell_width - 16, 220), Image.Resampling.LANCZOS)
        sheet.paste(portrait, (x + 8, y + 8))
        draw.rectangle((x, y, x + cell_width - 1, y + cell_height - 1), outline=(55, 46, 39), width=2)
        _text_center(draw, x + cell_width // 2, y + 251, role["display_name"], 25, (36, 30, 27), bold=True)
        _text_center(draw, x + cell_width // 2, y + 278, f"首次 {role['first_episode']} 集", 18, (92, 76, 62))
    output.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(output, quality=94)
    return output

def select_storyboard_contact_rows(
    episodes: Iterable[int],
    per_episode: int = 2,
) -> list[dict[str, Any]]:
    if per_episode <= 0:
        raise ValueError("per_episode must be positive")
    selected: list[dict[str, Any]] = []
    for episode in episodes:
        rows = build_storyboard(episode)
        chosen: list[dict[str, Any]] = []
        seen_scenes: set[str] = set()
        for row in rows:
            if row["scene"] in seen_scenes:
                continue
            chosen.append({**row, "episode": episode})
            seen_scenes.add(row["scene"])
            if len(chosen) == per_episode:
                break
        if len(chosen) < per_episode:
            chosen_assets = {row["asset"] for row in chosen}
            for index in range(per_episode - len(chosen)):
                row = rows[min(len(rows) - 1, (index + 1) * len(rows) // per_episode)]
                if row["asset"] not in chosen_assets:
                    chosen.append({**row, "episode": episode})
                    chosen_assets.add(row["asset"])
        selected.extend(chosen)
    return selected

def make_storyboard_contact_sheet(
    output: Path,
    episodes: Iterable[int] = EPISODES,
    per_episode: int = 2,
) -> Path:
    selected = select_storyboard_contact_rows(episodes, per_episode)
    columns = 5
    cell_width, image_height, caption_height = 384, 216, 30
    header_height = 70
    row_count = math.ceil(len(selected) / columns)
    sheet = Image.new(
        "RGB",
        (columns * cell_width, header_height + row_count * (image_height + caption_height)),
        "#d8cbb1",
    )
    draw = ImageDraw.Draw(sheet)
    draw.rectangle((0, 0, sheet.width, header_height), fill=(41, 35, 30))
    _text_center(draw, sheet.width // 2, header_height // 2, "621-630 分镜代表帧", 30, (243, 230, 204), bold=True)
    for index, row in enumerate(selected):
        x = (index % columns) * cell_width
        y = header_height + (index // columns) * (image_height + caption_height)
        with Image.open(ASSET_DIR / row["asset"]) as source:
            preview = ImageOps.fit(
                source.convert("RGB"),
                (cell_width, image_height),
                Image.Resampling.LANCZOS,
            )
        sheet.paste(preview, (x, y))
        draw.rectangle((x, y, x + cell_width - 1, y + image_height + caption_height - 1), outline=(55, 46, 39), width=2)
        caption_y = y + image_height + caption_height // 2
        caption = f"{row['episode']} | {row['scene']} | {Path(row['asset']).stem}"
        _text_center(draw, x + cell_width // 2, caption_y, caption, 15, (36, 30, 27), bold=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(output, quality=92, optimize=True)
    return output


def write_all() -> dict[str, Any]:
    bible = load_character_bible()
    results = []
    total_boards = 0
    for episode in EPISODES:
        rows = build_storyboard(episode)
        write_storyboard(storyboard_output_path(episode), rows)
        manifest = []
        for row in rows:
            manifest.append(
                {
                    "name": Path(row["asset"]).stem,
                    "prompt": image_prompt(row, bible),
                    "size": "1920*1080",
                    "negative_prompt": STYLE_NEGATIVE,
                }
            )
        write_image_manifest(manifest_output_path(episode), manifest)
        total_boards += len(rows)
        results.append(
            {
                "episode": episode,
                "title": EPISODES[episode],
                "storyboard": str(storyboard_output_path(episode)),
                "assets": len(rows),
                "duration": rows[-1]["end_sec"],
            }
        )
    return {
        "episodes": results,
        "episode_count": len(results),
        "board_count": total_boards,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build 621+ storyboards from aligned SRT cues.")
    parser.add_argument("--from", dest="start_episode", type=int, default=621)
    parser.add_argument("--to", dest="end_episode", type=int, default=630)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--render-boards", action="store_true")
    parser.add_argument("--contact-sheet", action="store_true")
    parser.add_argument("--board-contact-sheet", action="store_true")
    args = parser.parse_args()
    selected = [
        episode
        for episode in EPISODES
        if args.start_episode <= episode <= args.end_episode
    ]
    if args.write:
        result = write_all()
    else:
        result = {
            "episodes": [
                {
                    "episode": episode,
                    "boards": len(build_storyboard(episode)),
                    "duration": build_storyboard(episode)[-1]["end_sec"],
                }
                for episode in selected
            ]
        }
    if args.render_boards:
        result["rendered_boards"] = len(render_all_boards(selected))
    if args.contact_sheet:
        output = (
            portrait_library_root()
            / "generated"
            / "storyboard_contacts"
            / "_621_630_character_heads_contact.jpg"
        )
        result["character_contact_sheet"] = str(make_character_contact_sheet(output))
    if args.board_contact_sheet:
        output = ROOT / "reference_381" / f"_{args.start_episode:03d}_{args.end_episode:03d}_storyboard_contact.jpg"
        result["storyboard_contact_sheet"] = str(
            make_storyboard_contact_sheet(output, selected, 2)
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

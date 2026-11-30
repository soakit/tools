from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIR = ROOT / "srts_continued"
OUTPUT_DIR = ROOT / "muse_briefs"
FILENAME_RE = re.compile(r"^第(?P<episode>\d{3})集_(?P<title>.+?)\.txt$")
CHARACTERS_PER_SECOND = 3.86


@dataclass(frozen=True)
class Episode:
    episode: int
    title: str
    source_path: Path
    body: str


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", "", text)


def estimate_seconds(characters: int) -> int:
    return math.ceil(characters / CHARACTERS_PER_SECOND)


def format_duration(seconds: int) -> str:
    return f"{seconds // 60}:{seconds % 60:02d}"


def load_episodes() -> list[Episode]:
    episodes: list[Episode] = []
    for path in sorted(SOURCE_DIR.glob("*.txt")):
        match = FILENAME_RE.match(path.name)
        if not match:
            raise ValueError(f"Unexpected filename: {path.name}")
        body = path.read_text(encoding="utf-8-sig").strip()
        episodes.append(
            Episode(
                episode=int(match.group("episode")),
                title=match.group("title"),
                source_path=path,
                body=body,
            )
        )
    return episodes


def render_brief(episode: Episode) -> str:
    characters = len(normalize_text(episode.body))
    seconds = estimate_seconds(characters)
    minutes = round(seconds / 60, 1)
    return f"""# 第{episode.episode}集《{episode.title}》制作简报

- 源文稿：`{episode.source_path.relative_to(ROOT).as_posix()}`
- 正文字数：{characters} 个汉字/字符
- 预计旁白时长：约 {format_duration(seconds)}（{minutes} 分钟）
- 建议叙事节拍：{max(1, seconds // 30)} 个

## 正文

{episode.body}

## 制作要求

1. 中文男声旁白，保持原稿说书语气，语速控制在 3.8–4.0 字/秒。
2. 每 15–30 秒规划一个叙事节拍；人物首次出场加姓名条，地名首次出场配地图。
3. 画面使用历史讲评风格，优先地图、人物关系图、事件时间线、古籍/水墨质感素材。
4. 字幕 2–8 秒断句，每行不超过 18 个汉字，与旁白逐句对齐。
5. 不改写史实，不改错人名、地名、官职，不生成真人肖像，不使用现代元素。

## 交付物

- [ ] `audio/第{episode.episode}集.wav`
- [ ] `storyboards/第{episode.episode}集.csv`
- [ ] `subtitles/第{episode.episode}集.srt`
- [ ] `renders/第{episode.episode}集.mp4`
- [ ] `final/第{episode.episode}集.mp4`
- [ ] 封面图与发布文案

## 验收标准

- 集号、标题、文件名一致。
- 正文无漏读，无错读，无截头截尾。
- 人名、地名、官职正确。
- 字幕无乱码、无重叠、无超长行。
- 成片 1080p、16:9、H.264+AAC。
- 实际时长与估算偏差不超过 20%。
"""


def main() -> None:
    episodes = load_episodes()
    OUTPUT_DIR.mkdir(exist_ok=True)
    manifest = []

    for episode in episodes:
        characters = len(normalize_text(episode.body))
        seconds = estimate_seconds(characters)
        output_path = OUTPUT_DIR / f"第{episode.episode}集_{episode.title}.md"
        output_path.write_text(render_brief(episode), encoding="utf-8", newline="\n")
        manifest.append(
            {
                "episode": episode.episode,
                "title": episode.title,
                "source": episode.source_path.name,
                "brief": output_path.name,
                "characters": characters,
                "estimated_seconds": seconds,
                "estimated_minutes": round(seconds / 60, 1),
            }
        )

    manifest_path = OUTPUT_DIR / "_manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "baseline_episode": 608,
                "characters_per_second": CHARACTERS_PER_SECOND,
                "episode_count": len(manifest),
                "total_characters": sum(item["characters"] for item in manifest),
                "total_estimated_minutes": round(
                    sum(item["estimated_seconds"] for item in manifest) / 60, 1
                ),
                "episodes": manifest,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )

    print(f"Generated {len(manifest)} briefs in {OUTPUT_DIR}")
    print(f"Total: {sum(item['characters'] for item in manifest)} chars")
    print(f"Estimated: {sum(item['estimated_seconds'] for item in manifest) / 60:.1f} minutes")


if __name__ == "__main__":
    main()

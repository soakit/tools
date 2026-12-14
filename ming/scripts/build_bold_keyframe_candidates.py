from __future__ import annotations

"""Bold keyframe candidates (v3).

Fixes two defects of the style-lock v1 pool:
1. v1 fed each scene its own keyframe as image 1 and instructed the model to
   redraw the same composition with only controlled changes; its four
   variant directions were identical copy-paste text, and the pool was
   materialized by a local sharpen filter. Result: near-identical tweaks.
2. v1 anchored style on each scene's own (possibly wrong-style) keyframe,
   so a wrong-style episode (618 scenes 02-33: bright flat colour vs the
   dark gongbi sample in scene 01) got locked into the wrong rendering
   style, with no episode-level style gate.

v3 fixes the two remaining failure classes observed in the 618 02-33 run:
3. Identity-anchor conflict: some roles (yan_song elder in 618) have no
   finalized head/figure, so plan-time refs fell back to legacy assets. The
   legacy head AND figure (middle-aged, black beard, plain winged hat)
   contradict the approved elder appearance (gaunt face, sparse grey beard,
   tall black-gold hat); feeding them made the provider refuse with
   text-only A1/A2/A3 adjudication replies. It also (correctly) rejects any
   prompt claim about the sample's tiny background figure - do not cite it
   as an elder anchor. v3 therefore omits BOTH legacy refs for such roles,
   states the approved appearance and costume in text, and builds identity
   labels from the surviving refs so image numbering can never misalign
   (an earlier build omitted only the head but kept head-position labels,
   mislabelling the next character). Anchor resolution is recorded per row
   in `identity_sources` / `anchor_note`; no finalized asset or approval
   is fabricated.
4. Graphic scene descriptions: scenes 26 and 32 carried corpse/blood/mutilation
   tokens from the raw storyboard note, causing provider safe-staging
   refusals. v3 routes descriptions through
   `base.content_safe_description` (618 overrides for 26/32 included) and
   strips remaining graphic tokens as a backstop.

v2 contract:
- The episode style sample (default scene 01, human-confirmed correct)
  is image 1 for every scene. It locks ONLY rendering style: dark gongbi
  line language, mineral flat wash, aged paper texture, adult proportions,
  saturation band and line density. Its people/scene/composition must NOT
  be copied.
- Identity references lock who is who. Nothing locks composition.
- Each variant gets a genuinely different camera/blocking direction.
- Gates: saturation band + edge density vs sample (brightness alone is
  not a hard gate across scenes), pairwise dhash diversity, 1920x1080,
  AI generation only (no local filter materialization).

v5 saturation evidence (2026-12-13): sample01 saturation_mean=0.424; candidates median delta 0.095 below sample, 127/128 lower. Prompt strengthened to demand equal mineral saturation (no darkening/desaturation); hard gate 0.13 unchanged.
"""
import argparse
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from PIL import Image, ImageDraw

from scripts import build_610_620_keyframes as base
from scripts import build_style_locked_keyframe_candidates as style_lock
from scripts import generate_images

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PLAN = REPOSITORY_ROOT / "tmp" / "bold_keyframe_candidates_plan.json"
SOURCE = "candidates_bold_v1"
STAGING_NAME = "candidate_staging_bold_v1"

SAT_DELTA_MAX = 0.13
EDGE_RATIO_MIN = 0.40
EDGE_RATIO_MAX = 2.40
MIN_PAIRWISE_DHASH = 8
# A bold candidate must differ from the scene's existing (possibly
# wrong-style) formal keyframe, not merely re-render it with a filter.
# dhash distance 0 was observed for the legacy style-lock pool (c07 vs
# formal 02); bold scene-02 candidates measured 26-43. 12 sits safely
# between 'same composition, local tweak' and 'new composition'.
# v4 fidelity contract: distance vs the formal original is RECORDED, never
# gated. The formal frame locks content, so a faithful candidate may share
# its composition; forcing dhash>=12 pushed content away (operator feedback
# 2026-12-13). 0 = record-only.
MIN_DHASH_VS_FORMAL = 0

FORMAL_CONTENT_RULE = (
    "图2=本场正式原稿，只作内容视觉参考：人物服装、场景地点与关键道具须与图2及场景卡一致；"
    "图2的明亮平涂画风是错误示范，禁止沿用图2的明亮平涂画风，必须按图1暗调工笔重绘。"
    "人物服装、场景地点、关键道具与人物相对关系以场景卡为第一真值，图2只作印证，冲突时以场景卡为准；"
    "身份参考图中的官服常服不得带入狱中场景。"
)

STYLE_SAMPLE_RULE = (
    "图1是全集风格样张（本集第01镜定稿），只锁定绘制语言，不锁定人物、场景和构图。"
    "必须沿用图1的暗调工笔语言：低明度深色背景与大面积暗部、细墨线勾勒与排线、"
    "平涂与矿物色分层晕染、纸本设色质感、成人比例、与图1同等强度的矿物色饱和（不压暗、不降饱和，朱砂、赭石、石青须达图1的浓艳程度）与强明暗对比、"
    "烛火般的局部暖光；新图必须看起来与图1出自同一批原画。"
    "禁止改成明亮平涂、浅色天空背景、粗黑描边、低对比均匀照明或粉彩低饱和。"
    "禁止复制图1的人物、站位、场景与构图骨架，本镜构图按候选方向重新设计。"
)

BOLD_VARIANTS = (
    {
        "candidate_index": 11,
        "label": "closeup-confrontation",
        "direction": (
            "候选方向（特写对峙）：镜头大幅推近，具名主角的面部与手部成为画面主体，"
            "采用过肩或低角度构图制造压迫感，背景退为简略的深色墨层，只保留关键道具；"
            "只变镜头距离、角度与遮挡，不改变人物、服装、道具与彼此相对关系。"
        ),
    },
    {
        "candidate_index": 12,
        "label": "wide-environment",
        "direction": (
            "候选方向（大景别环境叙事）：镜头大幅拉远并升高，仍置于本场场景卡的地点空间内，"
            "以该空间的建筑、街道或牢房结构形成纵深引导线，人物虽小但身份服饰可辨，"
            "前景可设置框景或遮挡物；只变景别与空间透视，不更换地点、不改变人物服装与相对关系。"
        ),
    },
    {
        "candidate_index": 13,
        "label": "profile-duel",
        "direction": (
            "候选方向（侧面双人对峙）：两名核心人物分列画面左右，以侧面或四分之三侧面相对，"
            "中间以关键道具或光线为视觉轴，两侧用明暗与色彩作对照，镜头平视略带张力；"
            "若本场只有一名具名人物，改为该人物与场景卡指定的关键道具或空间要素对峙。"
            "只变镜头与画面左右布局，不改变人物身份、服装、道具与相对关系。"
        ),
    },
    {
        "candidate_index": 14,
        "label": "symbolic-staging",
        "direction": (
            "候选方向（象征性场面调度）：以场景卡指定的本场关键物件为画面中心（奏疏、灯火、铁栏、布带等），"
            "人物围绕物件形成环抱或对望关系，前景大面积留白或深墨负空间，"
            "叙事靠物件与光影推进；只变构图骨架与负空间布局，不更换关键物件、不改变人物服装与相对关系。"
        ),
    },
)

EXTRA_NEGATIVE = "明亮平涂,浅色天空背景,粗黑描边,粗线条,低对比均匀照明,粉彩低饱和,现代动画平涂,赛璐珞"


@dataclass(frozen=True)
class BoldWorkspace:
    episode: int
    root: Path
    keyframes_dir: Path
    qa_dir: Path
    staging_root: Path
    staging_images: Path
    generation_manifest: Path
    subset_manifest: Path
    state_file: Path
    candidates_dir: Path
    index_csv: Path
    audit_json: Path
    contact_dir: Path
    policy_json: Path


def _workspace(episode: int, repo_root: Path = REPOSITORY_ROOT) -> BoldWorkspace:
    root = repo_root / "productions" / f"{episode}_keyframes_v5"
    keyframes = root / "keyframes"
    qa = keyframes / "qa"
    staging = keyframes / STAGING_NAME
    return BoldWorkspace(
        episode=episode,
        root=root,
        keyframes_dir=keyframes,
        qa_dir=qa,
        staging_root=staging,
        staging_images=staging / "images",
        generation_manifest=staging / "candidates.csv",
        subset_manifest=staging / "candidates_subset.csv",
        state_file=staging / "generation_state.jsonl",
        candidates_dir=keyframes / SOURCE,
        index_csv=qa / "bold_candidates_v1.csv",
        audit_json=qa / "bold_candidates_v1_audit.json",
        contact_dir=qa / "bold_candidate_contacts",
        policy_json=qa / "candidate_policy.json",
    )


def _sha256_file(path: Path) -> str:
    return base.sha256_file(path)


def _read_csv(path: Path) -> list[dict[str, str]]:
    import csv as _csv
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(_csv.DictReader(handle))


def _parse_scenes(value: str | None) -> set[str] | None:
    if not value:
        return None
    result: set[str] = set()
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start_text, end_text = part.split("-", 1)
            for number in range(int(start_text), int(end_text) + 1):
                result.add(f"{number:02d}")
        else:
            result.add(f"{int(part):02d}")
    return result or None


def _parse_episodes(value: str) -> list[int]:
    result: list[int] = []
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start_text, end_text = part.split("-", 1)
            result.extend(range(int(start_text), int(end_text) + 1))
        else:
            result.append(int(part))
    return result


def _identity_labels(
    cast: Sequence[Mapping[str, Any]],
    kept_refs: Sequence[str] | None = None,
    identity_refs: Sequence[str] | None = None,
) -> list[str]:
    """Labels aligned 1:1 with the reference images actually sent.

    When kept_refs/identity_refs are given, labels derive from which original
    refs survived, so omitting a conflict ref cannot shift numbering and
    mislabel the next character. Legacy survivors are labelled as costume
    references, not finalized assets.
    """
    slots: list[tuple[str, str, str, str]] = []
    include_heads = len(cast) <= 2
    for member in cast:
        role_id = str(member["role_id"])
        stage_id = str(member.get("stage_id") or "")
        name = str(base.ROLE_DISPLAY.get(role_id, role_id))
        if include_heads:
            slots.append((name, "head", role_id, stage_id))
        slots.append((name, "figure", role_id, stage_id))
    if kept_refs is None or identity_refs is None:
        return [
            f"{name}定稿{'头图' if kind == 'head' else '全身图'}"
            for name, kind, _role, _stage in slots
        ]
    kept_set = set(kept_refs)
    labels: list[str] = []
    for (name, kind, role_id, stage_id), ref in zip(slots, identity_refs):
        if ref not in kept_set:
            continue
        kind_cn = "头图" if kind == "head" else "全身图"
        if (role_id, stage_id) in LEGACY_HEAD_CONFLICTS:
            labels.append(f"{name}旧版{kind_cn}（仅服饰体型参考）")
        else:
            labels.append(f"{name}定稿{kind_cn}")
    return labels


# Graphic tokens stripped from descriptions before prompting (backstop on top
# of base.content_safe_description overrides).
GRAPHIC_TOKENS = (
    "尸首", "尸体", "血淋淋", "遍体鳞伤", "残肢", "血迹", "血肉", "肠子", "内脏",
)

# Roles whose legacy (non-finalized) head contradicts the episode style
# sample face. For these, the head ref is omitted and the sample becomes the
# face anchor; the figure ref is kept for costume/body only. Keyed by
# (role_id, stage_id). Extend only with evidence recorded in anchor_note.
LEGACY_HEAD_CONFLICTS: dict[tuple[str, str], str] = {
    ("yan_song", "elder"): (
        "人物身份以严嵩定稿外形为准：瘦长脸、稀疏灰须、高黑金帽；"
        "严嵩无定稿参考图，不按任何旧版面孔作画，服饰按高黑金帽、深色圆领袍绘制"
    ),
}


def safe_description(episode: int, scene_id: str, description: str) -> str:
    """Scene description via the shared content-safe overrides, graphic-free.

    Also strips garment wording that contradicts the scene card (for example
    tidy-robe phrases inside prison scenes), so the description never fights
    the prisoner-clothes rule.
    """
    try:
        index = int(scene_id)
    except (TypeError, ValueError):
        index = 0
    text = base.content_safe_description(episode, index, description)
    for token in GRAPHIC_TOKENS:
        text = text.replace(token, "")
    text = _strip_contradictory_garment_terms(text)
    return " ".join(text.split())


def resolve_identity_refs(
    *,
    cast: Sequence[Mapping[str, Any]],
    identity_refs: Sequence[str],
    episode: int,
) -> tuple[list[str], list[str], list[dict[str, Any]]]:
    """Apply the identity-anchor rule to plan-time reference images.

    Returns (kept_refs, anchor_notes, identity_sources). Refs keep the order
    produced by reference_bundle: per cast member, head then figure when the
    cast has <= 2 members, figure only otherwise. A (role, stage) listed in
    LEGACY_HEAD_CONFLICTS loses its head ref; its figure ref is kept and the
    sample-face rule is recorded so the prompt can declare it explicitly.
    """
    kept: list[str] = []
    notes: list[str] = []
    sources: list[dict[str, Any]] = []
    include_heads = len(cast) <= 2
    cursor = 0
    for member in cast:
        role_id = str(member.get("role_id") or "")
        stage_id = str(member.get("stage_id") or "")
        conflict_note = LEGACY_HEAD_CONFLICTS.get((role_id, stage_id))
        if include_heads:
            head_ref = identity_refs[cursor] if cursor < len(identity_refs) else ""
            cursor += 1
            if conflict_note and head_ref:
                notes.append(conflict_note)
                sources.append(
                    {
                        "role_id": role_id,
                        "stage_id": stage_id,
                        "kind": "head",
                        "path": "OMITTED: " + head_ref,
                        "anchor": "episode-style-sample",
                        "note": conflict_note,
                    }
                )
            elif head_ref:
                kept.append(head_ref)
                sources.append(
                    {"role_id": role_id, "stage_id": stage_id, "kind": "head", "path": head_ref, "anchor": "reference"}
                )
        figure_ref = identity_refs[cursor] if cursor < len(identity_refs) else ""
        cursor += 1
        if conflict_note and figure_ref:
            # Legacy figure shows the same wrong-aged face as the legacy head;
            # sending it re-triggers provider identity adjudication. Drop it
            # too - appearance/costume are stated in text via anchor_note.
            sources.append(
                {
                    "role_id": role_id,
                    "stage_id": stage_id,
                    "kind": "figure",
                    "path": "OMITTED: " + figure_ref,
                    "anchor": "text-description",
                    "note": conflict_note,
                }
            )
            figure_ref = ""
        if conflict_note and not include_heads and conflict_note not in notes:
            notes.append(conflict_note)
        if figure_ref:
            kept.append(figure_ref)
            sources.append(
                {
                    "role_id": role_id,
                    "stage_id": stage_id,
                    "kind": "figure",
                    "path": figure_ref,
                    "anchor": "episode-style-sample-face" if conflict_note else "reference",
                }
            )
    return kept, notes, sources


PRISON_TERMS = ("诏狱", "牢房", "囚室", "狱中", "单人牢", "草席", "铁栏", "牢门")
# 618 prison-narrative range (episode-scoped; other episodes rely on terms).
PRISON_SCENE_RANGES_618 = frozenset({4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 24, 26, 28, 32})


def is_prison_scene(episode: int, scene_id: str, description: str) -> bool:
    text = str(description or "")
    if any(term in text for term in PRISON_TERMS):
        return True
    if episode == 618:
        try:
            return int(scene_id) in PRISON_SCENE_RANGES_618
        except (TypeError, ValueError):
            return False
    return False


PRISON_CARD = (
    "地点=诏狱牢房，潮湿阴暗，有铁栏与草席、油灯微光；"
    "杨继盛必须穿粗布囚衣：灰褐色粗布囚服、衣襟磨损带补丁、简单布带束腰，头发散乱；"
    "严禁官服常服、品级补子、官帽朝服入狱中镜头；"
    "身份参考图的官服只锁脸，不锁此场服装"
)

# Episode-scoped per-scene content cards (618). Wording is grounded in each
# scene contract image_description and the formal original (image 2): every
# card fixes location, cast costumes and key props for that scene. Operator
# feedback 2026-12-13: cards must state the original-draft content explicitly;
# a generic "follow image 2" card let the model invent palace halls and
# official dress inside prison scenes.
SCENE_CARDS_618: dict[str, str] = {
    "02": "地点=诏狱牢房内景，潮湿阴暗，有铁栏与草席、油灯微光；杨继盛穿灰褐色粗布囚衣、布带束腰、头发散乱，狱卒双手托着一只盛蛇胆的小托盘站在他面前，他抬手推拒；严禁官服常服、品级补子、官帽朝服；关键道具=蛇胆托盘、草席、油灯",
    "03": "地点=诏狱牢房内景，潮湿阴暗，有铁栏与草席、油灯微光；杨继盛穿灰褐色粗布囚衣、布带束腰、头发散乱，虚弱地半躺倚在草席与墙角之间，神情疲惫但清醒；严禁官服常服、品级补子、官帽朝服；关键道具=草席、油灯、铁栏",
    "15": "地点=诏狱牢房内景，潮湿阴暗，有铁栏与草席、油灯微光；杨继盛穿灰褐色粗布囚衣、布带束腰、头发散乱，端坐在草席上；画面内只有杨继盛一人；严禁把杨继盛画成官服常服；关键道具=草席、油灯、铁栏",
    "16": "地点=严嵩府邸内室（严嵩府），书案与文书陈设；严嵩穿深色圆领官袍、戴高黑金帽，在书案后疾书下令，神情狠厉；刑部侍郎王学益一侧侍立领命；关键道具=空白奏疏、笔、书案、烛火",
    "17": "地点=严嵩府邸内室（严嵩府），书案与文书陈设；严嵩穿深色圆领官袍、戴高黑金帽，拍案大怒；下属官员垂首侍立；关键道具=空白文书、书案、烛火",
    "18": "地点=皇宫内殿（嘉靖帝处理奏疏的殿内），御案与陈设庄重；嘉靖帝穿常服在御案后批阅空白奏疏，严嵩在殿下候旨；关键道具=空白奏疏、御案、烛火",
    "19": "地点=严嵩府邸内室（严嵩府），书案与文书陈设；严嵩穿深色圆领官袍、戴高黑金帽，展看赵文华送来的奏疏；赵文华一侧侍立；关键道具=空白奏疏、书案、烛火",
    "20": "地点=严嵩府邸内室（严嵩府），书案与文书陈设；严嵩穿深色圆领官袍、戴高黑金帽，提笔在空白奏疏末尾添注；关键道具=空白奏疏、毛笔、书案、烛火；奏疏保持空白，不生成任何文字",
    "21": "地点=严嵩府邸内室（严嵩府），书案与文书陈设；严嵩穿深色圆领官袍、戴高黑金帽，搁笔后露满意之色，案上奏疏封好待发；关键道具=空白奏疏、毛笔、书案、烛火；奏疏保持空白，不生成任何文字",
    "22": "地点=皇宫内殿（嘉靖帝西苑住所/殿内），御案与陈设；嘉靖帝穿常服在御案前愤怒批示，御案上放着空白奏疏；关键道具=空白奏疏、御案、烛火；奏疏保持空白，不生成任何文字",
    "23": "地点=杨家简陋内室（民居陋室），仅有木桌、油灯与纸笔；杨继盛之妻（素衣民妇发式）伏在桌前写奏疏，不画水墨剪影、不画户外场景；她是本场唯一人物，不与杨继盛同框；关键道具=空白奏疏、笔、油灯、木桌",
    "25": "地点=诏狱牢房内景，潮湿阴暗，有铁栏与草席、油灯微光；杨继盛穿灰褐色粗布囚衣、布带束腰、头发散乱、形容枯槁，端坐在草席上望向牢门方向；严禁官服常服、品级补子、官帽朝服；关键道具=草席、油灯、铁栏",
    "27": "地点=诏狱牢房内景，潮湿阴暗，有铁栏与草席、油灯微光；杨继盛穿灰褐色粗布囚衣、布带束腰、头发散乱，倚墙轻笑；王世贞（青衫文士）隔着铁栏掩面哭泣；两人隔栏相对，不画户外或宫殿；关键道具=铁栏、油灯、草席",
    "29": "地点=诏狱牢房内景，潮湿阴暗，有铁栏与草席、油灯微光；杨继盛穿灰褐色粗布囚衣、布带束腰、头发散乱，端坐在草席上仰首赋诗，手边是空白纸卷；严禁官服常服、品级补子、官帽朝服；关键道具=空白纸卷、草席、油灯；纸卷保持空白，不生成任何文字",
    "30": "地点=诏狱牢房内景，潮湿阴暗，有铁栏与草席、油灯微光；杨继盛穿灰褐色粗布囚衣、布带束腰、头发散乱，端坐在草席上，神情无惧；画面内只有杨继盛一人，不画分屏剪影；关键道具=草席、油灯、铁栏",
    "31": "地点=诏狱牢房内景，潮湿阴暗，有铁栏与草席、油灯微光；杨继盛穿灰褐色粗布囚衣、布带束腰、头发散乱，卧坐草席；画面内只有杨继盛一人；关键道具=草席、油灯、铁栏",
    "33": "地点=诏狱牢房外廊与铁栏内景；杨继盛穿灰褐色粗布囚衣、布带束腰、头发散乱，端坐铁栏内；徐阶（朝服文官）立于铁栏外沉思望向杨继盛；两人隔栏相对；关键道具=铁栏、油灯、草席",
}

# Contradictory garment wording that must never reach the model for prison
# scenes (it fights the prisoner-clothes card). Applied to every scene.
CONTRA_DICTORY_GARMENT_TERMS = ("衣袍完整", "衣袍整齐", "衣袍干净", "服饰整齐")


def _strip_contradictory_garment_terms(text: str) -> str:
    cleaned = text
    for bad in CONTRA_DICTORY_GARMENT_TERMS:
        cleaned = cleaned.replace(bad, "")
    return cleaned


def scene_card(episode: int, scene_id: str, description: str) -> str:
    """Structured content anchors placed ahead of variant direction text.

    The card is the first content truth in the prompt: it fixes location,
    costumes and key props per scene (episode 618 cards above), while the
    formal original (image 2) only corroborates them visually. The sample
    (image 1) locks rendering style only.
    """
    key = str(scene_id).strip().lstrip("0") or "0"
    padded = key.zfill(2)
    if episode == 618 and padded in SCENE_CARDS_618:
        return "场景卡：" + SCENE_CARDS_618[padded] + "。"
    if is_prison_scene(episode, scene_id, description):
        return "场景卡：" + PRISON_CARD + "。"
    return (
        "场景卡：地点与场景按画面内容与图2原稿，不得擅自换成宫殿大殿或宽阔空间；"
        "人物服装与关键道具按图2原稿，不得擅自更换；"
        "画面内人物以画面内容为准，不新增无关人物。"
    )


def bold_prompt(
    *,
    description: str,
    direction: str,
    cast: Sequence[Mapping[str, Any]],
    identity_labels: Sequence[str],
    anchor_notes: Sequence[str] = (),
    has_formal_anchor: bool = False,
    scene_card: str = "",
) -> str:
    names = "、".join(
        str(base.ROLE_DISPLAY.get(str(m["role_id"]), str(m["role_id"]))) for m in cast
    )
    offset = 3 if has_formal_anchor else 2
    if cast and identity_labels:
        numbered = "；".join(
            f"图{index + offset}={label}" for index, label in enumerate(identity_labels)
        )
        identity_rule = (
            f"{numbered}。身份参考只锁定脸型、五官比例、年龄、胡须与发型，"
            "不锁定服装（服装以图2原稿与场景卡为准），不复制参考图背景、分栏或边框。"
            f"具名人物依次为：{names}，不得换脸、借脸或互换身份。"
        )
    elif cast:
        identity_rule = f"具名人物为：{names}，保持身份与服饰等级。"
    else:
        identity_rule = "不新增可识别的具名历史人物，只画剧情需要的无名人物。"
    anchor_rule = "".join(f"{note}。" for note in anchor_notes if str(note).strip())
    desc = " ".join(str(description or "").split())[:240]
    formal_rule = FORMAL_CONTENT_RULE if has_formal_anchor else ""
    card_rule = f"{scene_card}" if scene_card else ""
    prompt = (
        f"{base.MING_STYLE_PROMPT}"
        f"{STYLE_SAMPLE_RULE}"
        f"{formal_rule}"
        f"{card_rule}"
        f"画面内容：{desc}"
        f"{direction}"
        f"{anchor_rule}"
        f"{identity_rule}"
        "16:9横构图，主体五官、手部和衣纹完整，所有纸卷、旗帜、"
        "牌匾和奏疏保持空白，绝对不生成文字或符号。"
        "禁止写实渲染、三维CG、厚涂、摄影景深、塑料质感或电影体积光。"
        "不要输出解释文字，只生成图像。不得擅自增加具名人物，不得改变人物身份关系。"
    )
    if len(prompt) > 1590:
        prompt = prompt[:1586].rstrip("，。；： ") + "。"
    return prompt


def build_plan(
    *,
    episodes: Sequence[int],
    scenes: set[str] | None = None,
    sample_scene: str = "01",
    repo_root: Path = REPOSITORY_ROOT,
    plan_path: Path = DEFAULT_PLAN,
) -> dict[str, Any]:
    episode_plans: list[dict[str, Any]] = []
    total_scenes = 0
    total_candidates = 0
    for episode in episodes:
        workspace = _workspace(episode, repo_root)
        source_manifest = workspace.root / "keyframes_candidates.csv"
        contracts_path = workspace.root / "scene_contracts.json"
        if not source_manifest.is_file():
            raise FileNotFoundError(f"source manifest is missing: {source_manifest}")
        rows = _read_csv(source_manifest)
        contracts: dict[str, dict[str, Any]] = {}
        if contracts_path.is_file():
            document = json.loads(contracts_path.read_text(encoding="utf-8"))
            contracts = {str(s["scene_id"]): s for s in document.get("scenes", [])}
        sample_row = next(
            (r for r in rows if str(r["scene_id"]) == str(sample_scene)), None
        )
        if sample_row is None:
            raise ValueError(f"episode {episode} has no sample scene {sample_scene}")
        sample_path = (workspace.keyframes_dir / f"{sample_row['name']}.png").resolve()
        if not sample_path.is_file():
            raise FileNotFoundError(f"style sample is missing: {sample_path}")
        sample_hash = _sha256_file(sample_path)
        workspace.staging_root.mkdir(parents=True, exist_ok=True)
        workspace.staging_images.mkdir(parents=True, exist_ok=True)
        generation_rows: list[dict[str, Any]] = []
        scene_plans: list[dict[str, Any]] = []
        for row in rows:
            scene_id = str(row["scene_id"])
            if scenes is not None and scene_id not in scenes:
                continue
            identity_refs = json.loads(str(row.get("ref_images_json") or "[]"))
            cast_for_refs = json.loads(str(row.get("cast_json") or "[]"))
            kept_refs, anchor_notes, identity_sources = resolve_identity_refs(
                cast=cast_for_refs,
                identity_refs=[str(x) for x in identity_refs],
                episode=episode,
            )
            formal_path = (workspace.keyframes_dir / f"{row['name']}.png").resolve()
            has_formal = formal_path.is_file() and scene_id != str(sample_scene)
            refs = [sample_path.as_posix()] + ([formal_path.as_posix()] if has_formal else []) + kept_refs
            if len(refs) > 10:
                raise ValueError(f"scene {scene_id} has {len(refs)} refs, above muse limit")
            for ref in refs:
                if not Path(ref).is_file():
                    raise FileNotFoundError(f"reference image is missing: {ref}")
            hashes = [_sha256_file(Path(x)) for x in refs]
            cast = json.loads(str(row.get("cast_json") or "[]"))
            contract = contracts.get(scene_id, {})
            description = safe_description(
                episode,
                scene_id,
                str(
                    contract.get("scene_requirements", {}).get("image_description")
                    or contract.get("prompt")
                    or row.get("prompt")
                    or row.get("name")
                    or ""
                ),
            )
            labels = _identity_labels(
                cast, kept_refs=kept_refs, identity_refs=identity_refs
            )
            card_text = scene_card(episode, scene_id, description)
            negative = str(row.get("negative_prompt") or base.MING_STYLE_NEGATIVE)
            if EXTRA_NEGATIVE not in negative:
                negative = f"{negative},{EXTRA_NEGATIVE}" if negative else EXTRA_NEGATIVE
            provider = str(row.get("provider") or "new-api-muse")
            model = str(row.get("model") or "muse-image")
            candidates: list[dict[str, Any]] = []
            for variant in BOLD_VARIANTS:
                index = int(variant["candidate_index"])
                staging_name = f"{episode}__{row['name']}__c{index:02d}"
                prompt = bold_prompt(
                    description=description,
                    direction=str(variant["direction"]),
                    cast=cast,
                    identity_labels=labels,
                    anchor_notes=anchor_notes,
                    has_formal_anchor=has_formal,
                    scene_card=card_text,
                )
                generate_images.validate_image_request(
                    prompt, negative, "1920*1080", provider=provider, model=model
                )
                generation_rows.append(
                    {
                        "name": staging_name,
                        "episode": episode,
                        "scene_id": scene_id,
                        "base_name": str(row["name"]),
                        "candidate_index": index,
                        "candidate_local_name": f"{row['name']}__c{index:02d}",
                        "variant_label": str(variant["label"]),
                        "prompt": prompt,
                        "size": "1920*1080",
                        "negative_prompt": negative,
                        "ref_images_json": json.dumps(refs, ensure_ascii=False),
                        "ref_images_sha256_json": json.dumps(hashes, ensure_ascii=False),
                        "ref_kind_json": json.dumps(
                            {
                                "image_1": "episode-style-sample",
                                "image_2": "formal-original-content-anchor" if has_formal else None,
                                "identity": labels,
                            },
                            ensure_ascii=False,
                        ),
                        "provider": provider,
                        "model": model,
                        "cast_json": str(row.get("cast_json") or "[]"),
                        "direction": str(variant["direction"]),
                        "sample_path": sample_path.as_posix(),
                        "sample_sha256": sample_hash,
                        "identity_sources_json": json.dumps(
                            identity_sources, ensure_ascii=False
                        ),
                        "anchor_note": "；".join(anchor_notes),
                        "description": description,
                        "scene_card": card_text,
                        "formal_anchor_path": formal_path.as_posix() if has_formal else "",
                        "formal_anchor_sha256": _sha256_file(formal_path) if has_formal else "",
                    }
                )
                candidates.append(
                    {
                        "candidate_index": index,
                        "name": f"{row['name']}__c{index:02d}",
                        "staging_name": staging_name,
                        "variant_label": str(variant["label"]),
                    }
                )
            scene_plans.append(
                {
                    "scene_id": scene_id,
                    "base_name": str(row["name"]),
                    "provider": provider,
                    "model": model,
                    "sample_path": sample_path.as_posix(),
                    "sample_sha256": sample_hash,
                    "formal_anchor_path": formal_path.as_posix() if has_formal else "",
                    "candidates": candidates,
                }
            )
        if not generation_rows:
            raise ValueError(f"episode {episode} produced no candidate rows")
        base.write_csv(workspace.generation_manifest, generation_rows)
        episode_plans.append(
            {
                "episode": episode,
                "episode_root": workspace.root.resolve().as_posix(),
                "staging_root": workspace.staging_root.resolve().as_posix(),
                "staging_images": workspace.staging_images.resolve().as_posix(),
                "generation_manifest": workspace.generation_manifest.resolve().as_posix(),
                "state_file": workspace.state_file.resolve().as_posix(),
                "candidates_dir": workspace.candidates_dir.resolve().as_posix(),
                "index_csv": workspace.index_csv.resolve().as_posix(),
                "audit_json": workspace.audit_json.resolve().as_posix(),
                "scene_count": len(scene_plans),
                "candidate_count": len(generation_rows),
                "scenes": scene_plans,
            }
        )
        total_scenes += len(scene_plans)
        total_candidates += len(generation_rows)
    result = {
        "schema_version": 1,
        "generated_at": base.utc_now(),
        "episodes": episode_plans,
        "episode_count": len(episode_plans),
        "scene_count": total_scenes,
        "candidate_count": total_candidates,
        "variants": list(BOLD_VARIANTS),
        "style_contract": {
            "sample_scene": str(sample_scene),
            "sat_delta_max": SAT_DELTA_MAX,
            "edge_ratio_range": [EDGE_RATIO_MIN, EDGE_RATIO_MAX],
            "min_pairwise_dhash": MIN_PAIRWISE_DHASH,
            "min_dhash_vs_formal": MIN_DHASH_VS_FORMAL,
            "legacy_head_conflicts": [
                {"role_id": role, "stage_id": stage, "note": note}
                for (role, stage), note in sorted(LEGACY_HEAD_CONFLICTS.items())
            ],
        },
    }
    base.atomic_json(plan_path, result)
    return result


def _load_plan(plan_path: Path) -> dict[str, Any]:
    return json.loads(plan_path.read_text(encoding="utf-8"))


def generate_candidates(
    *,
    plan_path: Path = DEFAULT_PLAN,
    repo_root: Path = REPOSITORY_ROOT,
    scenes: set[str] | None = None,
    workers: int = 3,
    overwrite: bool = False,
) -> dict[str, Any]:
    plan = _load_plan(plan_path)
    summaries: list[dict[str, Any]] = []
    for episode_plan in plan["episodes"]:
        episode = int(episode_plan["episode"])
        workspace = _workspace(episode, repo_root)
        manifest = Path(str(episode_plan["generation_manifest"]))
        rows = _read_csv(manifest)
        if scenes is not None:
            rows = [r for r in rows if str(r["scene_id"]) in scenes]
            if not rows:
                raise ValueError(f"no rows for scenes {sorted(scenes)} in episode {episode}")
            manifest = workspace.subset_manifest
            base.write_csv(manifest, rows)
        workspace.staging_images.mkdir(parents=True, exist_ok=True)
        results = generate_images.run_batch_concurrent(
            manifest,
            workspace.staging_images,
            max_concurrent=max(1, int(workers)),
            dry_run=False,
            overwrite=overwrite,
            state_file=workspace.state_file,
        )
        counts: dict[str, int] = {}
        for item in results:
            status = str(item.get("status") or "unknown")
            counts[status] = counts.get(status, 0) + 1
        summaries.append(
            {"episode": episode, "requested": len(rows), "status_counts": counts}
        )
    return {"schema_version": 1, "episodes": summaries}


def _dhash_of(path: Path) -> str:
    with Image.open(path) as image:
        image.load()
        return base.difference_hash(image)


def style_gate(
    *,
    sample: Mapping[str, Any],
    candidate: Mapping[str, Any],
    dhash_vs_formal: int | None = None,
) -> dict[str, Any]:
    sat_delta = abs(float(sample["saturation_mean"]) - float(candidate["saturation_mean"]))
    edge_ratio = float(candidate["edge_density"]) / max(float(sample["edge_density"]), 1e-9)
    luma_delta = abs(float(sample["luma_mean"]) - float(candidate["luma_mean"]))
    histogram = style_lock.compare_style(anchor=sample, candidate=candidate)
    issues: list[str] = []
    if sat_delta > SAT_DELTA_MAX:
        issues.append("saturation_drift")
    if edge_ratio < EDGE_RATIO_MIN or edge_ratio > EDGE_RATIO_MAX:
        issues.append("edge_density_drift")
    soft: list[str] = []
    if luma_delta > 0.25:
        soft.append("brightness_review")
    result = {
        "saturation_delta": round(sat_delta, 6),
        "edge_ratio": round(edge_ratio, 6),
        "luma_delta": round(luma_delta, 6),
        "histogram_intersection": histogram["histogram_intersection"],
        "issues": issues,
        "soft_issues": soft,
        "status": "style_locked" if not issues else "review_required",
    }
    if dhash_vs_formal is not None:
        # v4: recorded for the fidelity report, never a hard gate.
        result["dhash_vs_formal"] = int(dhash_vs_formal)
        if MIN_DHASH_VS_FORMAL > 0 and int(dhash_vs_formal) < MIN_DHASH_VS_FORMAL:
            result["issues"] = list(result["issues"]) + ["too_close_to_formal"]
            result["status"] = "review_required"
    return result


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
    label_height = 52
    pages: list[str] = []
    title_font = base.load_font(23)
    label_font = base.load_font(14)
    for page_index in range(0, len(scenes), scenes_per_page):
        page_scenes = scenes[page_index : page_index + scenes_per_page]
        width = columns * tile_width + (columns + 1) * gap
        height = 54 + len(page_scenes) * (tile_height + label_height + gap) + gap
        canvas = Image.new("RGB", (width, height), (27, 29, 33))
        draw = ImageDraw.Draw(canvas)
        page_number = page_index // scenes_per_page + 1
        draw.text(
            (gap, 13),
            f"Episode {episode} bold candidates p.{page_number}",
            fill=(242, 232, 208),
            font=title_font,
        )
        for row_index, scene in enumerate(page_scenes):
            top = 54 + row_index * (tile_height + label_height + gap)
            for column_index, record in enumerate(scene["candidates"]):
                left = gap + column_index * (tile_width + gap)
                status = str(record.get("style", {}).get("status") or "")
                border = (92, 174, 116) if status == "style_locked" else (206, 136, 72)
                if int(record.get("candidate_index") or 0) == 1:
                    border = (96, 140, 210)
                draw.rectangle(
                    (left, top, left + tile_width - 1, top + tile_height - 1),
                    fill=(40, 43, 48),
                    outline=border,
                    width=2,
                )
                path = Path(str(record.get("path") or ""))
                if path.is_file():
                    with Image.open(path) as opened:
                        preview = opened.convert("RGB")
                        preview.thumbnail(
                            (tile_width - 6, tile_height - 6), Image.Resampling.LANCZOS
                        )
                        canvas.paste(
                            preview,
                            (
                                left + (tile_width - preview.width) // 2,
                                top + (tile_height - preview.height) // 2,
                            ),
                        )
                        preview.close()
                style = record.get("style", {})
                label = (
                    f"{int(record.get('candidate_index') or 0):02d} "
                    f"{record.get('variant_label')} "
                    f"satD{float(style.get('saturation_delta') or 0):.3f} "
                    f"edge{float(style.get('edge_ratio') or 0):.2f}"
                )
                draw.text((left + 4, top + tile_height + 6), label, fill=(235, 235, 228), font=label_font)
                issues = ",".join(style.get("issues") or [])
                extra = f" dmin={record.get('min_pairwise_dhash')}" if record.get("min_pairwise_dhash") is not None else ""
                draw.text(
                    (left + 4, top + tile_height + 27),
                    (issues + extra)[:52],
                    fill=(229, 139, 95) if issues else (150, 160, 150),
                    font=label_font,
                )
        output = output_dir / f"bold_contact_{page_number:02d}.jpg"
        canvas.save(output, format="JPEG", quality=91)
        canvas.close()
        pages.append(output.resolve().as_posix())
    return pages


def audit_candidates(
    *,
    plan_path: Path = DEFAULT_PLAN,
    repo_root: Path = REPOSITORY_ROOT,
) -> dict[str, Any]:
    plan = _load_plan(plan_path)
    summaries: list[dict[str, Any]] = []
    for episode_plan in plan["episodes"]:
        episode = int(episode_plan["episode"])
        workspace = _workspace(episode, repo_root)
        sample_path = Path(str(episode_plan["scenes"][0]["sample_path"]))
        sample_sig = style_lock.style_signature(sample_path)
        scene_records: list[dict[str, Any]] = []
        for scene in episode_plan["scenes"]:
            formal_path = workspace.keyframes_dir / f"{scene['base_name']}.png"
            formal_dhash: str | None = None
            formal_sig: dict[str, Any] | None = None
            if formal_path.is_file():
                formal_dhash = _dhash_of(formal_path)
                formal_sig = style_lock.style_signature(formal_path)
            hashes: dict[str, str] = {}
            records: list[dict[str, Any]] = []
            records.append(
                {
                    "candidate_index": 1,
                    "name": f"{scene['base_name']}__c01",
                    "variant_label": "episode-style-sample",
                    "path": sample_path.resolve().as_posix(),
                    "sha256": str(scene.get("sample_sha256") or ""),
                    "formal_path": formal_path.resolve().as_posix() if formal_path.is_file() else "",
                    "formal_dhash": formal_dhash,
                    "style": {
                        "status": "style_locked",
                        "issues": [],
                        "saturation_delta": 0.0,
                        "edge_ratio": 1.0,
                        "luma_delta": 0.0,
                        "histogram_intersection": 1.0,
                        "soft_issues": [],
                    },
                }
            )
            for candidate in scene["candidates"]:
                staging_path = workspace.staging_images / f"{candidate['staging_name']}.png"
                record: dict[str, Any] = {
                    "episode": episode,
                    "scene_id": str(scene["scene_id"]),
                    "base_name": str(scene["base_name"]),
                    "candidate_index": int(candidate["candidate_index"]),
                    "name": str(candidate["name"]),
                    "staging_name": str(candidate["staging_name"]),
                    "variant_label": str(candidate["variant_label"]),
                    "provider": str(scene.get("provider") or ""),
                    "model": str(scene.get("model") or ""),
                    "path": staging_path.resolve().as_posix(),
                    "sample_path": sample_path.resolve().as_posix(),
                    "sample_sha256": str(scene.get("sample_sha256") or ""),
                }
                if not staging_path.is_file():
                    record["style"] = {
                        "status": "review_required",
                        "issues": ["missing"],
                        "saturation_delta": 0.0,
                        "edge_ratio": 0.0,
                        "luma_delta": 0.0,
                        "histogram_intersection": 0.0,
                        "soft_issues": [],
                    }
                    records.append(record)
                    continue
                with Image.open(staging_path) as image:
                    image.load()
                    size_ok = image.size == base.EXPECTED_SIZE
                _dist = (
                    base.hamming_distance(_dhash_of(staging_path), formal_dhash)
                    if formal_dhash is not None
                    else None
                )
                gate = style_gate(
                    sample=sample_sig,
                    candidate=style_lock.style_signature(staging_path),
                    dhash_vs_formal=_dist,
                )
                if not size_ok:
                    gate["issues"] = list(gate["issues"]) + ["unexpected_size"]
                    gate["status"] = "review_required"
                record["sha256"] = _sha256_file(staging_path)
                record["style"] = gate
                record["dhash"] = _dhash_of(staging_path)
                hashes[str(candidate["staging_name"])] = record["dhash"]
                if formal_dhash is not None:
                    record["dhash_vs_formal"] = base.hamming_distance(str(record["dhash"]), formal_dhash)
                if formal_sig is not None:
                    record["formal_saturation_mean"] = formal_sig["saturation_mean"]
                    record["formal_luma_mean"] = formal_sig["luma_mean"]
                records.append(record)
            names = list(hashes)
            for record in records[1:]:
                distances = [
                    base.hamming_distance(str(record.get("dhash") or "0000000000000000"), hashes[other])
                    for other in names
                    if other != str(record.get("staging_name"))
                ]
                record["min_pairwise_dhash"] = min(distances) if distances else None
                if record["min_pairwise_dhash"] is not None and record["min_pairwise_dhash"] < MIN_PAIRWISE_DHASH:
                    record["style"]["issues"] = list(record["style"]["issues"]) + ["low_diversity"]
                    record["style"]["status"] = "review_required"
            scene_records.append(
                {
                    "scene_id": str(scene["scene_id"]),
                    "base_name": str(scene["base_name"]),
                    "sample_path": sample_path.resolve().as_posix(),
                    "candidates": records,
                }
            )
        pages = _write_contact_pages(
            episode=episode, scenes=scene_records, output_dir=workspace.contact_dir
        )
        flat = [r for s in scene_records for r in s["candidates"][1:]]
        result = {
            "schema_version": 1,
            "generated_at": base.utc_now(),
            "episode": episode,
            "scene_count": len(scene_records),
            "candidate_count": len(flat),
            "contact_pages": pages,
            "thresholds": {
                "sat_delta_max": SAT_DELTA_MAX,
                "edge_ratio_range": [EDGE_RATIO_MIN, EDGE_RATIO_MAX],
                "min_pairwise_dhash": MIN_PAIRWISE_DHASH,
                "min_dhash_vs_formal": MIN_DHASH_VS_FORMAL,
            },
            "counts": {
                "style_locked": sum(1 for r in flat if r["style"]["status"] == "style_locked"),
                "review_required": sum(1 for r in flat if r["style"]["status"] != "style_locked"),
                "missing": sum(1 for r in flat if "missing" in r["style"]["issues"]),
                "saturation_drift": sum(1 for r in flat if "saturation_drift" in r["style"]["issues"]),
                "edge_density_drift": sum(1 for r in flat if "edge_density_drift" in r["style"]["issues"]),
                "low_diversity": sum(1 for r in flat if "low_diversity" in r["style"]["issues"]),
                "too_close_to_formal": sum(1 for r in flat if "too_close_to_formal" in r["style"]["issues"]),
                "brightness_review": sum(1 for r in flat if "brightness_review" in r["style"].get("soft_issues", [])),
            },
            "scenes": scene_records,
        }
        base.atomic_json(workspace.audit_json, result)
        summaries.append(
            {
                "episode": episode,
                "scene_count": result["scene_count"],
                "candidate_count": result["candidate_count"],
                "contact_pages": pages,
                **result["counts"],
                "audit_json": workspace.audit_json.resolve().as_posix(),
            }
        )
    return {"schema_version": 1, "audited_at": base.utc_now(), "episodes": summaries}


def install_candidates(
    *,
    plan_path: Path = DEFAULT_PLAN,
    repo_root: Path = REPOSITORY_ROOT,
) -> dict[str, Any]:
    plan = _load_plan(plan_path)
    summaries: list[dict[str, Any]] = []
    for episode_plan in plan["episodes"]:
        episode = int(episode_plan["episode"])
        workspace = _workspace(episode, repo_root)
        if not workspace.audit_json.is_file():
            audit_candidates(plan_path=plan_path, repo_root=repo_root)
        audit = json.loads(workspace.audit_json.read_text(encoding="utf-8"))
        workspace.candidates_dir.mkdir(parents=True, exist_ok=True)
        index_rows: list[dict[str, Any]] = []
        for scene in audit["scenes"]:
            for record in scene["candidates"][1:]:
                if str(record["style"]["status"]) != "style_locked":
                    continue
                source = Path(str(record["path"]))
                if not source.is_file():
                    continue
                destination = workspace.candidates_dir / f"{record['name']}.png"
                if destination.exists() and _sha256_file(destination) != _sha256_file(source):
                    style_lock._archive_existing(
                        destination,
                        workspace.keyframes_dir / "_superseded" / SOURCE,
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
                        "scene_id": str(record["scene_id"]),
                        "base_name": str(record["base_name"]),
                        "candidate_index": int(record["candidate_index"]),
                        "name": str(record["name"]),
                        "staging_name": str(record["staging_name"]),
                        "variant_label": str(record["variant_label"]),
                        "provider": str(record.get("provider") or ""),
                        "model": str(record.get("model") or ""),
                        "path": destination.resolve().as_posix(),
                        "sha256": _sha256_file(destination),
                        "sample_path": str(record.get("sample_path") or ""),
                        "sample_sha256": str(record.get("sample_sha256") or ""),
                        "saturation_delta": record["style"].get("saturation_delta"),
                        "edge_ratio": record["style"].get("edge_ratio"),
                        "luma_delta": record["style"].get("luma_delta"),
                        "dhash": record.get("dhash"),
                        "min_pairwise_dhash": record.get("min_pairwise_dhash"),
                    }
                )
        if index_rows:
            base.write_csv(workspace.index_csv, index_rows)
        legacy = sorted(
            path.name
            for path in workspace.keyframes_dir.glob("candidates*")
            if path.is_dir() and path.name != SOURCE
        )
        policy = {
            "schema_version": 1,
            "generated_at": base.utc_now(),
            "episode": episode,
            "active_sources": ["正式关键帧", SOURCE],
            "preferred_source": SOURCE,
            "hidden_sources": legacy,
            "reason": (
                "bold v1: episode style sample locks rendering only, four bold "
                "compositions per scene pass saturation/edge/diversity gates; "
                "legacy style_lock_v1 was a local-filter pool and stays hidden."
            ),
        }
        base.atomic_json(workspace.policy_json, policy)
        summaries.append(
            {
                "episode": episode,
                "installed": len(index_rows),
                "index_csv": workspace.index_csv.resolve().as_posix() if index_rows else "",
                "candidates_dir": workspace.candidates_dir.resolve().as_posix(),
                "candidate_policy": workspace.policy_json.resolve().as_posix(),
            }
        )
    return {
        "schema_version": 1,
        "installed_at": base.utc_now(),
        "episodes": summaries,
        "installed_total": sum(item["installed"] for item in summaries),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Bold keyframe candidates v1")
    parser.add_argument("command", choices=("plan", "generate", "audit", "install"))
    parser.add_argument("--episodes", type=_parse_episodes, default=[618])
    parser.add_argument("--scenes", default=None, help="e.g. 02 or 02-33 or 02,05")
    parser.add_argument("--sample-scene", default="01")
    parser.add_argument("--plan", type=Path, default=DEFAULT_PLAN)
    parser.add_argument("--repo-root", type=Path, default=REPOSITORY_ROOT)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    repo_root = args.repo_root.resolve()
    plan_path = args.plan.resolve()
    scenes = _parse_scenes(args.scenes)
    if args.command == "plan":
        result = build_plan(
            episodes=args.episodes,
            scenes=scenes,
            sample_scene=args.sample_scene,
            repo_root=repo_root,
            plan_path=plan_path,
        )
        print(json.dumps({
            "episodes": result["episode_count"],
            "scenes": result["scene_count"],
            "candidates": result["candidate_count"],
            "plan": plan_path.as_posix(),
            "manifests": [e["generation_manifest"] for e in result["episodes"]],
        }, ensure_ascii=False, indent=2))
        return 0
    if args.command == "generate":
        result = generate_candidates(
            plan_path=plan_path, repo_root=repo_root, scenes=scenes,
            workers=args.workers, overwrite=args.overwrite,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "audit":
        result = audit_candidates(plan_path=plan_path, repo_root=repo_root)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    result = install_candidates(plan_path=plan_path, repo_root=repo_root)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

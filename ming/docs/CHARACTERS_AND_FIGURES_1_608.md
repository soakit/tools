# 1-608 集人物图像

本批将人物制作范围从 `609-882` 向前扩展到 `1-608`，使用 608 集完整字幕、83 个内容章节和现有 `609-882` 角色资产，生成前中期明代主要人物的身份头像与全身人物图。

## 范围与口径

- 字幕来源：`srts/`，覆盖 `1-608` 全部集数；`123`、`210` 为带标题的文件名，不是缺集。
- 角色口径：实际参与剧情或推动叙事的命名角色；排除泛称、官职称呼和只被顺带提及的人物。
- 阶段口径：只有年龄、身份、服装或处境发生明确变化时才拆分阶段。
- 历史区间：`1-74`、`75-190`、`191-338`、`339-518`、`519-608`。
- 首次出现：在角色所属历史区间内扫描标准化姓名与别名；跨区间同名词不提前角色首次登场。
- 复用：与 `609-882` 已通过校验且阶段完全一致的 14 张头像和 14 张全身图直接复用。

## 产物

- 角色圣经：`character_refs/_character_bible_1_608.json`
- 头像清单：`ai_manifests/character_heads_1_608.csv`
- 全身图清单：`ai_manifests/character_figures_1_608.csv`
- 头像目录：`assets/character_heads_1_608/`
- 全身图目录：`assets/character_figures_v1_1_608/`
- 头像元数据：`character_refs/_character_heads_1_608_metadata.json`
- 全身图元数据：`character_refs/_character_figures_1_608_metadata.json`
- 全身图 QA：`character_refs/_character_figures_1_608_report.json`
- 总报告：`character_refs/_characters_1_608_report.json`

## 数量

| 项目 | 数量 |
|---|---:|
| 角色 | 127 |
| 角色阶段 | 143 |
| 复用头像 | 14 |
| 复用全身图 | 14 |
| 新生成头像 | 129 |
| 新生成全身图 | 129 |

## 图像规范

- 头像：统一使用 16:9 横向身份锚点，深朱砂背景。
- 全身图：统一使用 9:16 纵向构图，人物从头到脚完整可见。
- 背景：全身图边界连通背景统一归一为中性灰 `157,156,150`。
- 风格：二维明代历史动画、手绘墨线、平面水粉、成人讽刺比例。
- 安全：生成与检查全程只读写磁盘，不在模型会话中内联图片、base64、data URL 或截图。

## 复现

```powershell
py -3 scripts/build_pre609_character_bible.py
py -3 scripts/build_character_manifest.py `
  --bible character_refs/_character_bible_1_608.json `
  --output ai_manifests/character_heads_1_608.csv `
  --report character_refs/_character_heads_1_608_report.json `
  --heads-dir assets/character_heads_1_608
py -3 scripts/build_character_figures.py `
  --bible character_refs/_character_bible_1_608.json `
  --output ai_manifests/character_figures_1_608.csv `
  --sample-output ai_manifests/character_figures_1_608_samples.csv `
  --report character_refs/_character_figures_1_608_report.json `
  --output-dir assets/character_figures_v1_1_608 `
  --sample-name zhu_yuanzhang_emperor `
  --sample-name zhu_di_prince `
  --sample-name wang_shouren_general `
  --contact-range "1-74:character_refs/_character_figures_1_608_001_074_contact.jpg" `
  --contact-range "75-190:character_refs/_character_figures_1_608_075_190_contact.jpg" `
  --contact-range "191-338:character_refs/_character_figures_1_608_191_338_contact.jpg" `
  --contact-range "339-518:character_refs/_character_figures_1_608_339_518_contact.jpg" `
  --contact-range "519-608:character_refs/_character_figures_1_608_519_608_contact.jpg"
```

生成命令使用 `scripts/generate_images.py`，头像尺寸为 `16*9`，全身图尺寸为 `9*16`。批处理清单、状态和日志位于：

- `ai_manifests/character_heads_1_608_batches/`
- `ai_manifests/character_figures_1_608_batches/`
- `assets/character_heads_1_608/_state_*.jsonl`
- `assets/character_figures_v1_1_608/_state_*.jsonl`

## 验收

```powershell
py -3 scripts/generate_images.py `
  --manifest ai_manifests/character_heads_1_608.csv `
  --output-dir assets/character_heads_1_608 `
  --validate-only
py -3 scripts/generate_images.py `
  --manifest ai_manifests/character_figures_1_608.csv `
  --output-dir assets/character_figures_v1_1_608 `
  --validate-only
py -3 -m unittest discover -s tests
```

当前验收结果：

- 头像：`143/143` 可解码，SHA-256 全部唯一，近白背景异常 `0`。
- 全身图：`143/143` 为 `736x1312 RGBA`，SHA-256 全部唯一，重复 `0`，近重复对 `0`，背景异常 `0`。
- 全身图 QA：`ready: true`，背景统一为 `157,156,150`。

## 609-620 风格契约返工

`1-608` 的 129 个非复用阶段已按 `609-620` 契约重新生成：

- 正向词、负向词和 `9*16` 构图直接复用 `character_figures_v1.csv` 的 609-620 模板。
- 每个阶段使用同名定型头像作为身份参考。
- 候选先做 `736x1312 RGBA`、背景、整身构图、SFace 身份分和身份差筛选。
- 未达标脸区使用定型头像做局部相似变换融合，只有身份分明确提高且结构检查通过才采用。
- 复用阶段与生成阶段统一做边缘连通背景归一，避免纯白、米色和矩形背景残留。

可复现流程：

```powershell
py -3 scripts/produce_609_style_figures.py plan `
  --manifest ai_manifests/character_figures_1_608.csv `
  --heads-dir assets/character_heads_1_608 `
  --work-dir tmp/609_style_round1_1_608 `
  --candidates 1 --agents 8 `
  --exclude-from ai_manifests/character_figures_v1.csv

py -3 scripts/generate_images.py `
  --manifest tmp/609_style_round1_1_608/agent_1.csv `
  --output-dir tmp/609_style_round1_1_608/agent_1 `
  --state-file tmp/609_style_round1_1_608/agent_1_state.jsonl `
  --retries 6 --timeout 180 --min-interval 3 --max-consecutive-failures 5

py -3 scripts/produce_609_style_figures.py package `
  --work-dir tmp/609_style_round1_1_608 `
  --assets-dir assets/character_figures_v1_1_608 `
  --existing-assets-dir assets/character_figures_v1 `
  --model-dir tmp/identity_models --face-lock

py -3 scripts/produce_609_style_figures.py normalize-backgrounds `
  --assets-dir assets/character_figures_v1_1_608 `
  --report character_refs/_character_figures_1_608_background_normalization.json

py -3 scripts/produce_609_style_figures.py audit `
  --manifest ai_manifests/character_figures_1_608.csv `
  --assets-dir assets/character_figures_v1_1_608 `
  --heads-dir assets/character_heads_1_608 `
  --model-dir tmp/identity_models `
  --report character_refs/_character_visual_consistency_1_608.json
```

最终身份验收：`143/143` 通过，最低 SFace `0.4617`，中位 `0.8933`，低于 `0.40` 的图 `0`。

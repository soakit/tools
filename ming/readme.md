# 大明王朝

根据著名历史作品《明朝那些事儿》改编的国产历史动画。从朱元璋出生讲起，到崇祯皇帝自缢、明朝灭亡，以史料为基础，以年代和具体人物为主线，以动画评书的形式，对明朝十七帝及王公权贵、小人物的命运进行全景展示，尤其侧重官场政治、战争、帝王心术，并加入对当时政治经济制度、人伦道德的演义。

| 项目 | 信息 |
|------|------|
| 导演 | 王建、王玉 |
| 编剧 | 赵璐 |
| 类型 | 动画 / 历史 |
| 制片国家/地区 | 中国大陆 |
| 语言 | 汉语普通话 |
| 首播 | 2009（中国大陆） |
| 单集片长 | 约 12 分钟 |

## 观看链接

- [豆瓣 · 大明王朝](https://movie.douban.com/subject/35083148/)
- [哔哩哔哩 · 大明王朝 第八季](https://www.bilibili.com/bangumi/play/ss44424)（全 60 话，2023，已完结）
- [哔哩哔哩 · 大明王朝 第九季](https://www.bilibili.com/bangumi/play/ss44425)（全 60 话，2023，已完结）
- [哔哩哔哩 · 608集 ](https://www.bilibili.com/video/BV1Bp411Z71q/?spm_id_from=333.337.search-card.all.click)

B 站可搜索「大明王朝」查看完整系列，各季分集上线。

## 609 V4 关键帧规范

609 集的关键帧生成、候选筛选、定向修图和人工验收统一遵循
[609 关键帧视觉风格与修复规范](docs/609_KEYFRAME_STYLE_GUIDE.md)。

核心风格锁定为“整体采用的明代工笔漫画”：二维手绘细墨线、明亮干净的
矿物色平涂、轻纸纹和低颗粒；明确拒绝写实三维、厚涂、沙粒感、柔焦和
画风漂移。人物身份与道路、城门等空间结构优先于自动排名。

- 生产流程：[609 Quality V4 Production Runbook](docs/609_QUALITY_VIDEO_PIPELINE_V4.md)
- 60 帧最终总览：`productions/609_quality_v4/keyframes/qa/all60_contact_final.jpg`
- 用户最终选择记录：`productions/609_quality_v4/keyframes/qa/user_final_c03_summary.json`
- 视频池硬门禁：`scripts/audit_v4_video_pool.py`
- 审核账本生成：`scripts/build_v4_review_from_audit.py`
- A/B/C 重制结果与修复报告：[609_QUALITY_REPAIR_REPORT_20261206.md](docs/609_QUALITY_REPAIR_REPORT_20261206.md)
- 用户复看 10 项问题修复与最终成品：[609_QUALITY_V4_REVIEW_REPAIR_REPORT_20261207.md](docs/609_QUALITY_V4_REVIEW_REPAIR_REPORT_20261207.md)
- 二次复看三镜修复与 `_v4_reviewfix2` 成品：[609_QUALITY_V4_REVIEW_REPAIR_ROUND3_20261208.md](docs/609_QUALITY_V4_REVIEW_REPAIR_ROUND3_20261208.md)
- 413 与协议错误恢复：[HANDOFF_609_413_RECOVERY.md](docs/HANDOFF_609_413_RECOVERY.md)

## 609 V5 A/B/C

609 V5 以 V4 时间轴和已批准素材为基础。最终质量修复重新生成了 46 个
低分辨率或质量问题镜头，并额外替换冻结的 `s069`；完整 75 镜 A/B/C 成品
均通过无静态豁免的视频池审计、质量收据和最终媒体验证。

- 生产说明：[609 Quality V5 Production Runbook](docs/609_QUALITY_VIDEO_PIPELINE_V5.md)
- 交付报告：[609 V5 A/B/C Report](docs/609_QUALITY_V5_REPORT_20261208.md)
- 追加抽帧复核：[609 V5 Frame Review](docs/609_QUALITY_V5_FRAME_REVIEW_20261208.md)
- V5 生产目录：`productions/609_quality_v5`
- V5 关键帧批准清单：`productions/609_quality_v5/keyframes/qa/approved_keyframes_v5.json`
- V5 成片目录：`productions/609_quality_v5/final`
- V5 视频池质量审计：`productions/609_quality_v5/video_api/A/_video_pool_audit.json`
- 图片供应商：AINC `gpt-image-2.6`，批处理并发 4
- V5 修复重生成：TeleAPI；历史 V4 复用片段仍保留 freeshengtu/本地缓存来源

## 关键帧审片工作台

610–620 集关键帧可在本地审片工作台中按集筛选、检索、选图、放大复核和批量定稿。
同风格候选统一以每场原稿 `c01` 为唯一画风锚点，使用与原稿相同的模型生成
`c07-c10`；旧 `c02-c06` 风格实验图保留但默认从候选池隐藏。规则与运行方式见
[原稿锁风格关键帧候选规范](docs/STYLE_LOCKED_KEYFRAME_CANDIDATES.md)。
候选图会自动从各集 `keyframes/candidates*` 目录并入；定稿记录包含来源与 SHA-256。

```powershell
py -3 scripts\keyframe_review_app.py --port 8766
```

- 页面：`http://127.0.0.1:8766/`
- 使用说明：[docs/KEYFRAME_REVIEW_WORKBENCH.md](docs/KEYFRAME_REVIEW_WORKBENCH.md)
- 前端目录：`review/keyframe_review/`
- 定稿台账：`review/keyframe_review/state/finalizations.json`

## 人物资产依赖边界

人物身份、参考图、正式头像与全身图、风格资产、人物代码、测试和人物规范统一由
`D:\workspace\ming-dynasty-portrait` 管理。

本仓库只负责基于这些人物资产做动作派生、分镜编排、镜头组织、渲染和成片制作。
必须只读引用人物库中已批准的正式资产，不得在本仓库复制一套可编辑的人物圣经、身份
卡、风格板或正式人物图，也不得把候选图直接用于正式编排。

引用必须是带明确审批记录且 SHA-256 匹配的定稿。定稿不存在、状态不明确或哈希不一致
时必须停止当前角色或镜头的生产；禁止回退到本仓库旧副本、候选图、生成中间态、备份
或隔离文件。

完整契约以人物库文档为准：

```text
D:\workspace\ming-dynasty-portrait\docs\PROJECT_RESPONSIBILITIES.md
```

如需迁移人物库位置，使用 `MING_DYNASTY_PORTRAIT_ROOT` 指定根目录。

## 项目结构

```
ming/
├── readme.md                      本说明
├── 明朝那些事儿 (全7册).epub        原著电子书（标题生成的章节来源）
│
├── scripts/                       处理脚本（按功能分类）
│   ├── merge_srts.py              字幕合并：SenseVoice + Whisper 逐句择优
│   ├── fix_srt_final.py           文本修正：500+ 条专名/术语替换规则（被 merge_srts 引用）
│   ├── fix_srt_whisper.py         Whisper 专属修正：系统性 ASR 误识别（如 徐杰→徐阶）
│   └── gen_titles.py              标题生成：基于 epub 章节为各集匹配简短标题
│
├── data/                          生成的数据与缓存
│   ├── _episode_titles_clean.json  清洗后的集标题（merge_srts 用于输出文件名）
│   ├── episode_titles.json         gen_titles 直接输出的集标题
│   ├── _merge_borrowed.json        merge_srts 借鉴 Whisper 的句段调试日志
│   └── _chapters.json              从 epub 抽取的章节正文缓存
│
├── docs/                          文档
│   └── WHISPER_NOTES.md           Whisper 字幕修正工作笔记
│
├── srts/                          SenseVoice 识别字幕（原始）
├── srts_whisper_large-v3/         Whisper large-v3 识别字幕（原始）
├── srts_merged/                   合并优化后的最终字幕（输出）
└── srts_continued/                AI 基于原著续写的后续集文本
```

> 脚本统一用 `__file__` 定位项目根，因此在任意目录下执行均可。

## 脚本说明

### 1. 字幕合并 — `scripts/merge_srts.py`

在 `srts/`（SenseVoice）与 `srts_whisper_large-v3/`（Whisper large-v3）两套 AI 识别结果基础上，逐句择优并修复文本错误，得到更优版本。

#### 两套原始字幕的特点

| 来源 | 优点 | 缺点 |
|------|------|------|
| `srts/`（SenseVoice） | 时间轴稳定、断句细致、专有名词（人名/年号/官职/地名）识别准确、无幻觉 | 个别句子漏识别、少量同音错字 |
| `srts_whisper_large-v3/`（Whisper） | 句意更完整、语气词齐全 | **专有名词系统性错误**（如 谭渊→台渊、朱能→朱囊、耿炳文→钢饼纹、刘瑾→刘锦），且约 62% 的集存在严重幻觉（30 秒长条、重复"请不吝点赞订阅"广告段、整段标点拼接） |

#### 合并策略

1. **基底采用 SenseVoice**：时间轴与结构稳定，专名可靠。
2. **句级择优借鉴 Whisper**：仅当某段 Whisper 满足以下全部条件时，才用其文本替换对应 SenseVoice 段（仍保留 SenseVoice 时间轴）：
   - 该段无广告幻觉（"请不吝点赞订阅"等）、非 30 秒长条、无连续重复、无标点幻觉；
   - 该段未被合并成一对多（避免借鉴被 Whisper 拼接的超长段）；
   - Whisper 归一化文本**包含** SenseVoice 归一化文本为子串（仅补全句尾/语气词），防止 Whisper 把 SenseVoice 中正确的人名替换成错误人名。
3. **统一文本修复**：调用 `fix_srt_final.py` 的替换规则，纠正两套识别共同的残留错误（人名错形、官职误识、年号错字等）。

#### 运行方式

```powershell
python scripts/merge_srts.py
```

- 输入：`srts/`、`srts_whisper_large-v3/`、`data/_episode_titles_clean.json`
- 输出：`srts_merged/`（608 集，约 108,000 段）、`data/_merge_borrowed.json`（借鉴日志）
- 文本修复规则：`scripts/fix_srt_final.py`

### 2. 文本修正 — `scripts/fix_srt_final.py`

合并后字幕的综合文本修正，提供字面替换规则（`build_replacements()`）与正则规则（`REGEX_RULES`）。既被 `merge_srts.py` 在合并流程中调用，也可独立运行直接修正某个字幕目录。

```powershell
# 独立运行：默认修正 srts_merged/（若不存在则修正 srts/）
python scripts/fix_srt_final.py
```

已修复的典型错误（节选）：

- 人名：正通飞→郑通飞、宅鸾/翟伦→翟鸾、刘锦→刘瑾（排除"刘锦绣"等）
- 官职：夏首府/张首府→夏首辅/张首辅、都督挥斧→都督挥使
- 军事：援军→元军（仅元末/北元语境，如第 7-8 集；明中期"等待援军"保留）
- 大量历史专名见 `fix_srt_final.py` 词表

### 3. Whisper 专属修正 — `scripts/fix_srt_whisper.py`

针对 `srts_whisper_large-v3/` 的 Whisper 系统性 ASR 误识别做单独修正（如 徐杰→徐阶、阎松→严嵩、夏严→夏言、宏都→洪都、汉林→翰林 等）。详见 `docs/WHISPER_NOTES.md`。

```powershell
python scripts/fix_srt_whisper.py
```

### 4. 标题生成 — `scripts/gen_titles.py`

基于 epub 章节内容，用 5-gram 重叠 + 单调 DP 将每集字幕映射到对应章节，取章节标题（去"第X章"前缀）为该集标题；同章多集加序号。

```powershell
python scripts/gen_titles.py
```

- 输入：`明朝那些事儿 (全7册).epub`、`srts_whisper_large-v3/`
- 输出：`data/episode_titles.json`

## AI 生图

用 `scripts/generate_images.py` 调用 `xiadeng-image-1`。API Key 保存在 `.env.local`，该文件已加入 `.gitignore`。

```powershell
# 单图
py -3 scripts/generate_images.py --prompt "扁平二维历史动画：明代宫殿，两名官员，无文字，无真人肖像" --size "1920*1080" --output assets/generated/example.png

# 批量：准备 manifest.csv，字段为 name,prompt,size
py -3 scripts/generate_images.py --manifest manifest.csv --output-dir assets/generated
```

支持的尺寸：`1*1`、`9*16`、`16*9`、`2K`、`2048*2048`、`2048*1080`、`1920*1080`、`4K`、`4096*4096`、`3840*2160`、`2160*3840`。接口没有模型列表，不要尝试拉取模型。

## 字幕（srts/）

`srts/` 下存放各集 SRT 字幕文件，命名格式为 `第XXX集.srt`。

**这些字幕由 AI 语音识别自动生成**（使用 [SenseVoice](https://github.com/FunAudioLLM/SenseVoice) 模型，详见仓库内 [`get-media-srt`](../get-media-srt/) 工具），并非官方字幕。可能存在识别错误、断句不当或与画面不同步等问题，仅供学习参考。

生成方式示例：

```powershell
cd ..\get-media-srt
py -3.11 transcribe_to_srt.py "mp3"
```


### 5. 后续视频制作简报 — `scripts/gen_muse_briefs.py`

基于 `srts_continued/` 的 609–882 集文稿，逐集生成 Muse/人工制作简报到 `muse_briefs/`，并输出 `_manifest.json` 汇总字数、预计时长和批次信息。Meta Muse 负责任务协调、资料检索和进度跟踪；视频生成本身仍走本地 TTS、分镜、剪辑流水线。详见 `docs/MUSE_PRODUCTION_GUIDE.md` 与 `docs/MUSE_PROMPT_TEMPLATE.md`。

```powershell
py -3 scripts/gen_muse_briefs.py
```
## 局限

仍是 AI 自动识别字幕，非人工官方校对；专有名词已大幅修正，但偶发的断句不当或漏句难以完全避免，仅供学习参考。



## 611-620 批量渲染与验收

本批采用已验收的扁平二维剪纸板级基线，先完成稳定批产；AI 生图保留为后续风格增强。

```powershell
# 渲染并生成时长/编码/抽帧 QA
py -3 scripts/batch_render_qa.py --from 611 --to 620

# 只重新生成抽帧与媒体记录
py -3 scripts/batch_render_qa.py --episodes 611 612 613 --skip-render
```

- 成片：`renders/第611集_隐藏的精英.mp4` 至 `renders/第620集_奇才胡宗宪.mp4`
- QA：`reference_381/_6XX_render_sheet.jpg`、`reference_381/_6XX_media_check.json`
- 批产汇总：`final/_611_620_production_report.json`
- 风格基线：`reference_381/_style_baseline.json`
- AI 生图结果：长中文提示词易超时，且当前输出偏写实暗色，未用于本批；后续用英文短提示词串行重试并按剪纸风格预筛。

## 621-630 人物图与分镜

本批续接历史画像锚点与固定角色 DNA 路线，新增 15 个角色定型头像，并根据对齐 SRT 生成 10 集、181 个连续分镜节拍。

```powershell
py -3 scripts\build_character_manifest.py
py -3 scripts\build_continued_storyboards.py --write
py -3 scripts\batch_render_qa.py --from 621 --to 630
py -3 scripts\build_continuation_report.py --strict
```

- 渲染与 QA：`docs/RENDER_QA_621_630.md`
- 最终 QA 总览：`reference_381/_621_630_final_qa_sheet.jpg`
- 生产报告：`final/_621_630_production_report.json`

- 角色拼版：`character_refs/_621_630_character_heads_contact.jpg`
- 分镜表：`storyboards/第621集_v3.csv` 至 `storyboards/第630集_v3.csv`
- 分镜素材：仅保留 CSV 中的逻辑 `asset` ID；几何分镜 JPEG 已废弃，不再作为交付或发布门槛
- 详细说明：`docs/CHARACTERS_AND_STORYBOARDS_621_630.md`

## 全人物网络参考图

头像和全身图生成前，所有角色都必须先取得并落盘网络参考图。当前 249 个唯一角色、278 个阶段已全部接入 `ref_image`。

```powershell
py -3 scripts\collect_character_references.py --proxy http://127.0.0.1:10808
```

- 参考图：`character_refs/web_source/`
- 馆藏/Commons 首选图：`character_refs/preferred_refs/`
- 总清单：`character_refs/web_source/_character_reference_manifest.json`
- 首选来源清单：`character_refs/preferred_refs/_manifest.json`
- 验收报告：`character_refs/web_source/_character_reference_report.json`
- 人物造型总表：`character_refs/人物造型参考总表.xlsx`、`character_refs/人物造型参考总表.csv`
- 来源与权利规则：`docs/CHARACTER_REFERENCE_SOURCE_POLICY.md`

# 610-620 集关键帧生产记录

## 交付范围

2026-12-09 已生成 610-620 集全部关键帧，共 247 张。每张均为
`1920x1080` PNG，SHA-256 全量唯一，跨集无精确重复或近重复图。

| 集数 | 标题 | 场景数 | 输出目录 |
| ---: | --- | ---: | --- |
| 610 | 夏言弃市 | 18 | `productions/610_keyframes_v5/keyframes/` |
| 611 | 隐藏的精英 | 21 | `productions/611_keyframes_v5/keyframes/` |
| 612 | 徐阶的隐忍 | 23 | `productions/612_keyframes_v5/keyframes/` |
| 613 | 仇鸾覆灭 | 19 | `productions/613_keyframes_v5/keyframes/` |
| 614 | 五龙潜渊 | 21 | `productions/614_keyframes_v5/keyframes/` |
| 615 | 沈链之勇 | 26 | `productions/615_keyframes_v5/keyframes/` |
| 616 | 杨继盛 | 20 | `productions/616_keyframes_v5/keyframes/` |
| 617 | 死劾严嵩 | 23 | `productions/617_keyframes_v5/keyframes/` |
| 618 | 椒山就义 | 33 | `productions/618_keyframes_v5/keyframes/` |
| 619 | 赵文华祭海 | 21 | `productions/619_keyframes_v5/keyframes/` |
| 620 | 奇才胡宗宪 | 22 | `productions/620_keyframes_v5/keyframes/` |

总盘占用约 781.1 MiB。

## 每场三候选

2026-12-09 追加完成每场至少三张候选。247 个场景共 741 张候选：

- `c01`：先前已生成的 247 张关键帧，原样保留。
- `c02`：更紧凑的情绪中近景，突出主角色、表情和戏剧冲突。
- `c03`：更宽阔的横向叙事全景，强调时代环境、陈设和空间层次。

新增候选使用两个 GPT Image 模型承担不同构图方向；首轮少量已成功生成的
Muse 候选也保留在对应场景中。候选目录：

```text
productions/<episode>_keyframes_v5/keyframes/candidates/
```

候选总索引：

```text
productions/610_620_keyframes_v5/keyframe_candidates_index.csv
productions/610_620_keyframes_v5/keyframe_candidates_index.json
```

每集候选联系表：

```text
productions/<episode>_keyframes_v5/keyframes/qa/candidate_contacts/
```

候选审计结果：

```json
{
  "scenes": 247,
  "candidates": 741,
  "insufficient_scene_sets": 0,
  "exact_duplicate_groups": 0,
  "near_duplicate_scene_sets": 0,
  "technical_failures": 0
}
```

机器报告：

```text
tmp/610_620_keyframe_candidates_audit.json
tmp/610_620_keyframe_candidates_plan.json
```

## 人物资产

脚本读取人物库权威定稿账本：

```text
D:\workspace\ming-dynasty-portrait\review\head_review\state\finalizations.json
```

610-620 实际使用了 21 个角色/阶段组合。新定稿角色复用
`finalized_heads/` 与 `finalized_figures/`；610 及少量延续角色继续复用
人物库 `assets/character_heads/` 与 `assets/character_figures_v1/` 中的先前正式资产。
每个使用资产的路径和 SHA-256 均写入各集：

```text
productions/<episode>_keyframes_v5/references/reference_manifest.json
```

人物阶段处理包括：

- 徐阶在 611 集闪回场景使用青年阶段，其余使用中年阶段。
- 高拱在 611、613 集使用青年阶段，614 以后使用执政阶段。
- 沈炼在 615 集前 20 场使用直谏阶段，第 21 场起转换为流放阶段。
- 618 集杨继盛牢狱段落改用非血腥的画面契约：以端坐、灯光、布带和
  看守反应表现意志，不展示身体创伤细节。

## 生产与校验

每集保留可续跑的清单与状态：

- `keyframes_candidates.csv`：逐场提示词、参考图、参考哈希和角色阶段。
- `keyframes/qa/generation_state.jsonl`：实际生成/失败/跳过记录。
- `keyframes/qa/generation_manifest.json`：最终图像、提示词和参考哈希绑定。
- `keyframes/qa/contact_sheet.jpg`：本集联系表。
- `keyframes/qa/_qa_report.json`：尺寸、字节数、亮度和近重复审计。
- `shots.csv`：V5 所需的连续时间轴镜头表。

全量技术审计结果：

```json
{
  "scenes": 247,
  "generated_ok": 247,
  "review_required": 0,
  "rejected": 0,
  "near_duplicate_pairs": 0,
  "exact_duplicate_groups": 0,
  "cross_episode_near_duplicate_pairs": 0
}
```

全量索引：

```text
productions/610_620_keyframes_v5/keyframe_index.csv
productions/610_620_keyframes_v5/index.json
tmp/610_620_keyframes_audit.json
```

## 身份审计边界

本地 YuNet + SFace 身份证据审计已执行，报告位于：

```text
tmp/610_620_keyframe_identity_audit.json
productions/610_620_keyframes_v5/identity_review_queue.csv
```

结果：

- 扫描 247 张关键帧，检测到 742 张人脸。
- 严格阈值下 34 张自动通过。
- 213 张进入身份复核队列；问题以身份边际不足、相似度低于固定下限和
  多角色场景漏脸为主。

该统计是 Codex 辅助的本地模型证据，不是人工视觉审核，也不是 V5
`approved_keyframes_v5.json`。本线程的 413 会话审计为 `critical`，因此没有
继续把图片以内联方式送入模型上下文。需要人工定稿时，应按
`identity_review_queue.csv` 逐项复核并在状态文件中记录真实复核人、哈希、
联系表与结论，不能把自动结果冒充人工批准。

## 复现

重新构建清单：

```powershell
py -3 -m scripts.build_610_620_keyframes plan
```

补生成某一集缺失镜头：

```powershell
py -3 -m scripts.generate_images `
  --manifest productions\618_keyframes_v5\keyframes_candidates.csv `
  --output-dir productions\618_keyframes_v5\keyframes `
  --state-file productions\618_keyframes_v5\keyframes\qa\generation_state.jsonl `
  --provider new-api-image `
  --model gpt-image-2.6-flare `
  --size 1920*1080 `
  --max-concurrent 2 `
  --min-interval 15 `
  --retries 4
```

重新跑全量技术审计：

```powershell
py -3 -m scripts.build_610_620_keyframes audit
```

重建三候选清单并安装：

```powershell
py -3 -m scripts.build_610_620_keyframe_candidates plan
py -3 -m scripts.build_610_620_keyframe_candidates install
py -3 -m scripts.build_610_620_keyframe_candidates audit
```

重新跑本地身份证据审计：

```powershell
py -3 -m scripts.audit_610_620_keyframe_identity
```

测试：

```powershell
py -3 -m unittest tests.test_build_610_620_keyframes -v
py -3 -m unittest tests.test_build_610_620_keyframe_candidates -v
```

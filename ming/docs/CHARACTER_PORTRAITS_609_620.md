# 609-620 角色定型头像

## 范围

本批覆盖当前已经完成分镜的 `609-620` 集。角色圣经已预留批次边界，后续分镜进入生产时按相同流程继续扩展。

- 角色：17
- 年龄/状态：22
- 定型头像：22
- 画布：`1312x736` RGBA PNG
- 角色圣经：`character_refs/_character_bible.json`
- 生成清单：`ai_manifests/character_reference_heads.csv`
- 校验报告：`character_refs/_character_manifest_report.json`
- 人工复核拼版：`character_refs/_609_620_character_heads_contact.jpg`

## 角色与状态

| 角色 | 首次出现 | 定型状态 |
|---|---:|---|
| 严嵩 | 609 | 老年 |
| 严世蕃 | 609 | 专横、末路 |
| 陆炳 | 609 | 壮年 |
| 夏言 | 609 | 老年 |
| 曾铣 | 609 | 壮年 |
| 仇鸾 | 609 | 专权、失势 |
| 嘉靖帝 | 609 | 御极 |
| 徐阶 | 611 | 青年、中年、老年 |
| 高拱 | 611 | 青年 |
| 张居正 | 611 | 青年 |
| 杨博 | 611 | 壮年 |
| 沈炼 | 615 | 直谏、流放 |
| 杨继盛 | 616 | 壮年 |
| 赵文华 | 619 | 壮年 |
| 张经 | 619 | 总督 |
| 李天宠 | 619 | 巡抚 |
| 胡宗宪 | 620 | 壮年 |

## 历史画像锚点

以下角色使用已归档的公有领域历史画像作为身份依据。其余角色在 `_character_bible.json` 中明确标记为“画像未取得”或“无可靠画像”，只使用冻结的英文身份 DNA，不能把生成结果描述成史料复原。

| 角色 | 本地锚点 | 来源 |
|---|---|---|
| 徐阶 | `character_refs/xu_jie_portrait.jpg` | https://upload.wikimedia.org/wikipedia/commons/f/f8/%E5%BE%90%E9%9A%8E_%28cropped%29.jpg |
| 严嵩 | `character_refs/yan_song_portrait.jpg` | https://upload.wikimedia.org/wikipedia/commons/b/bf/Yansong2.jpg |
| 杨继盛 | `character_refs/yang_jisheng_portrait.jpg` | https://upload.wikimedia.org/wikipedia/commons/4/43/Yang_Jisheng.jpg |
| 胡宗宪 | `character_refs/hu_zongxian_portrait.jpg` | https://upload.wikimedia.org/wikipedia/commons/8/8e/%E8%83%A1%E5%AE%97%E6%86%B2.jpg |

## 生成路线

1. `reference_status` 决定是否有历史画像锚点。
2. `identity_dna` 冻结脸型、眉眼、鼻口、胡须、体型和标志性特征。
3. `stages` 只调整年龄、毛发、皮肤状态、服装和情绪，不改变骨相。
4. 每个定型头像使用独立短提示词，避开模型 500 字符限制。
5. 批量生成默认跳过已存在的合法图片，失败时可用同一清单续跑。

重新生成清单与报告：

```powershell
py -3 scripts/build_character_manifest.py
```

检查全部文件：

```powershell
py -3 scripts/generate_images.py `
  --manifest ai_manifests\character_reference_heads.csv `
  --output-dir assets\character_heads `
  --validate-only
```

只补缺失图片：

```powershell
py -3 scripts/generate_images.py `
  --manifest ai_manifests\character_reference_heads.csv `
  --output-dir assets\character_heads `
  --state-file assets\character_heads\_generation_state.jsonl
```

## 验收

- 17 个角色、22 个阶段的清单完整且名称唯一。
- 所有中文角色名通过汉字校验。
- 每条正向提示词不超过 500 字符，负向提示词不超过 200 字符。
- 22 张头像均为合法 `1312x736` PNG。
- 报告中的 `missing_head_files` 为空。
- 拼版人工检查确认角色可区分，严世蕃保留“独眼、短颈、肥壮”的历史辨识锚点。

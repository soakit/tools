# 621-630 人物图与分镜

## 交付范围

本批续接 `609-620` 的“历史画像锚点 + 角色 DNA + 定型头像”路线，完成 `621-630` 的人物定型与分镜时间轴。几何分镜板已废弃，不再作为素材或验收对象。

- 新增角色：15
- 角色圣经累计：32 个角色、37 个年龄/状态
- 新增定型头像：15 张
- 全量定型头像：37 张，均为 `1312x736` PNG
- 分镜：10 集、181 个节拍
- 分镜时长覆盖：`4923.12` 秒
- 角色拼版：`character_refs/_621_630_character_heads_contact.jpg`

主要文件：

- `character_refs/_character_bible.json`
- `character_refs/_character_manifest_report.json`
- `ai_manifests/character_reference_heads.csv`
- `ai_manifests/第621集_manifest.csv` 至 `ai_manifests/第630集_manifest.csv`
- `storyboards/第621集_v3.csv` 至 `storyboards/第630集_v3.csv`

## 新增角色

| 角色 | 角色 ID | 首次出现 | 定型阶段 | 画像状态 |
|---|---|---:|---|---|
| 俞大猷 | `yu_dayou` | 622 | 名将 | 本批未取得可靠自由画像 |
| 徐渭 | `xu_wei` | 623 | 幕僚 | 本批未取得可靠自由画像 |
| 汪直 | `wang_zhi` | 624 | 海商 | 本批未取得可靠自由画像 |
| 徐惟学 | `xu_weixue` | 624 | 合伙人 | 本批未取得可靠自由画像 |
| 徐海 | `xu_hai` | 624 | 海寇 | 本批未取得可靠自由画像 |
| 徐乾学 | `xu_qianxue` | 625 | 叔父 | 本批未取得可靠自由画像 |
| 王翠翘 | `wang_cuiqiao` | 626 | 夫人 | 本批未取得可靠自由画像 |
| 罗龙文 | `luo_longwen` | 626 | 细作 | 本批未取得可靠自由画像 |
| 陈东 | `chen_dong` | 626 | 首领 | 本批未取得可靠自由画像 |
| 麻叶 | `ma_ye` | 626 | 首领 | 本批未取得可靠自由画像 |
| 毛海峰 | `mao_haifeng` | 627 | 岑港守将 | 本批未取得可靠自由画像 |
| 徐洪 | `xu_hong` | 628 | 人质 | 本批未取得可靠自由画像 |
| 夏正 | `xia_zheng` | 628 | 使者 | 本批未取得可靠自由画像 |
| 王本固 | `wang_bengu` | 629 | 巡按 | 本批未取得可靠自由画像 |
| 戚继光 | `qi_jiguang` | 630 | 参将 | 本批未取得可靠自由画像 |

其中毛海峰在 627 集正文中首次被提及，因此 `first_episode` 取 627，而不是他正式出场的 629 集；徐海在 624 集末尾已被点名，因此首次出现取 624。

上述 15 个角色均未把生成图标记为史料复原。可靠自由画像未取得时，身份只由冻结的英文 `identity_dna`、年龄状态和服饰规则约束。

## 分镜统计

| 集数 | 标题 | 节拍数 | 覆盖时长 |
|---:|---|---:|---:|
| 621 | 胡宗宪上任 | 18 | 482.74s |
| 622 | 绝世高手俞大猷 | 15 | 410.06s |
| 623 | 天下第一幕僚 | 20 | 548.34s |
| 624 | 海盗汪直 | 18 | 487.10s |
| 625 | 和尚徐海 | 14 | 376.26s |
| 626 | 王翠翘 | 14 | 385.38s |
| 627 | 徐海入侵 | 19 | 497.94s |
| 628 | 徐海覆灭 | 26 | 715.10s |
| 629 | 汪直上岸 | 15 | 416.54s |
| 630 | 戚继光登场 | 22 | 603.66s |

分镜由对齐后的 SRT 字幕节拍聚合，不用文稿长度估算时间。时间轴首镜从 `0.000` 开始，相邻镜头首尾相接，最后一镜结束时间等于 SRT 结束时间。目标镜头长度为约 15-30 秒，过短的集尾会从上一镜头回收字幕组，而不是拼成超长镜头。

CSV 表头固定为：

```csv
start_sec,end_sec,asset,scene,note
```

`scene` 会从字幕内容识别为 `palace`、`interior`、`field`、`coast`、`prison`、`temple` 或 `city`。

## 重新生成

生成角色清单和头像：

```powershell
py -3 scripts\build_character_manifest.py
py -3 scripts\generate_images.py `
  --manifest ai_manifests\character_reference_heads.csv `
  --output-dir assets\character_heads `
  --state-file assets\character_heads\_generation_state.jsonl
```

生成分镜 CSV 和 AI 图片清单：

```powershell
py -3 scripts\build_continued_storyboards.py --write
```

生成角色拼版：

```powershell
py -3 scripts\build_continued_storyboards.py --contact-sheet
```

检查头像：

```powershell
py -3 scripts\generate_images.py `
  --manifest ai_manifests\character_reference_heads.csv `
  --output-dir assets\character_heads `
  --validate-only
```

## 验收

- 32 个角色名称均为有效汉字，37 个状态名唯一。
- 15 个新增角色均有定型头像。
- 37 张头像全部通过 PNG 校验，报告中的 `missing_head_files` 为空。
- 每条头像提示词不超过 500 字符，负向提示词不超过 200 字符。
- 621-630 共 10 个分镜 CSV、181 个唯一素材名。
- 所有分镜时间轴无重叠、无空档，并保留全部 SRT 字幕文本。
- 发布验收只校验 CSV 中的逻辑 `asset` ID；不要求磁盘上存在已删除的 `board_*.jpg`。
- `scripts/batch_render_qa.py` 已注册 621-630，可直接烧录字幕并渲染视频。

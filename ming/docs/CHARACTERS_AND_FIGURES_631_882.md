# 631-882 角色与人物图

## 范围

本批次覆盖 `631-882` 共 252 集，并延续 `609-882` 的角色圣经。

- 角色：136
- 年龄/状态阶段：148
- 角色圣经：`character_refs/_character_bible.json`
- 头像清单：`ai_manifests/character_reference_heads.csv`
- 全身图清单：`ai_manifests/character_figures_v1.csv`
- 人物图修订清单：`ai_manifests/character_figures_v1_revisions.csv`
- 头像目录：`assets/character_heads`
- 全身图目录：`assets/character_figures_v1`
- 头像报告：`character_refs/_character_manifest_report.json`
- 全身图报告：`character_refs/_character_figures_v1_report.json`

角色名为“罗龙文”，不是“罗网文”。

## 角色可信度

徐阶、严嵩、杨继盛、胡宗宪使用已归档的历史肖像作为身份锚点。其余后续角色使用冻结的英文身份 DNA、服装、年龄和情绪描述生成，目的是保证同一角色跨集可辨认，不把生成图当作史料复原。

罗龙文的头像和全身图提示词均锁定明代交领、素灰出行袍和暗朱砂或中性灰背景。徐海锁定僧衣交领外罩暗红札甲，避免现代立领、纯白背景和通用海盗造型。

## 生成批次

头像与全身图各自拆成四组，生成脚本会跳过已存在且尺寸合法的图片。

| 批次 | 任务数 | 头像清单 | 全身图清单 |
|---|---:|---|---|
| 01 | 28 | `assets/character_heads/_batches_631_882/heads_01.csv` | `assets/character_figures_v1/_batches_631_882/figures_01.csv` |
| 02 | 28 | `assets/character_heads/_batches_631_882/heads_02.csv` | `assets/character_figures_v1/_batches_631_882/figures_02.csv` |
| 03 | 28 | `assets/character_heads/_batches_631_882/heads_03.csv` | `assets/character_figures_v1/_batches_631_882/figures_03.csv` |
| 04 | 27 | `assets/character_heads/_batches_631_882/heads_04.csv` | `assets/character_figures_v1/_batches_631_882/figures_04.csv` |

低并发生成示例：

```powershell
py -3 scripts/generate_images.py `
  --manifest assets/character_heads/_batches_631_882/heads_01.csv `
  --output-dir assets/character_heads `
  --state-file assets/character_heads/_batches_631_882/heads_01_state.jsonl `
  --retries 6 --timeout 300 --min-interval 3 --max-consecutive-failures 2
```

全身图只需替换清单、输出目录和状态文件。服务出现连续 502 时保持一到两路并发，重跑同一命令即可续传。

徐海与罗龙文的既有全身图人工复核后需要重做，使用以下命令覆盖这两张，不影响其余图片：

```powershell
py -3 scripts/generate_images.py `
  --manifest ai_manifests/character_figures_v1_revisions.csv `
  --output-dir assets/character_figures_v1 `
  --state-file assets/character_figures_v1/_revisions_state.jsonl `
  --overwrite --retries 6 --timeout 300 --max-consecutive-failures 2
```

## 413 防护

图片生成请求和响应只经项目脚本直接落盘，不在会话中贴截图、base64、data URL 或图片预览。检查图片时运行元数据脚本：

```powershell
py -3 "$env:USERPROFILE\.codex\skills\prevent-codex-413\scripts\image_metadata.py" `
  assets\character_heads --recursive `
  --output character_refs\_character_heads_metadata.json
```

头像目录保留了前序 `609-620` 的 `zhang_cong_elder.png`，因此目录元数据审计为 149 张；本批 `631-882` 清单及签收仍以 148 张为准，前序头像不做删除。

API 响应读取中断和图片下载中断都会转成可重试错误。`IncompleteRead`、连接被远端关闭、超时和 5xx 不应让生成进程直接退出。

## 重建与验收

```powershell
py -3 scripts/build_character_manifest.py
py -3 scripts/build_character_figures.py
py -3 -m unittest discover -s tests
```

全身图报告必须满足：

- `missing_files` 为空
- `invalid_files` 为空
- `duplicate_files` 为空
- `near_duplicate_pairs` 为空
- `background_outliers` 为空
- `ready` 为 `true`

接触表分页为 `609-620`、`621-630`、`631-700`、`701-750`、`751-810`、`811-882`，另有一张 148 张全量接触表。接触表只用于人工总览，不替代逐文件尺寸、哈希、背景和近重复检测。

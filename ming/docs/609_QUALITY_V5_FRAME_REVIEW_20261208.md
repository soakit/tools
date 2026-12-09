# 第609集 V5 最终抽帧复核

日期：2026-12-08

## 结论

最终 A/B/C 媒体结构和时间轴正常，但仍有两类需要继续处理的问题：

1. 47 个通过 TeleAPI 重新生成的镜头带有固定水印。该集合与质量修复候选
   集合完全一致；A 成片命中 47 镜，B 成片命中 27 镜，C 成片命中 11 镜。
2. B/C 的本地关键帧镜头存在真实冻结。A 没有任何 `freezedetect` 或
   `blackdetect` 事件；B 有 4 个本地镜头、合计约 5.3 秒冻结，C 有
   9 个本地镜头、合计约 16.6 秒冻结，其中 `s038` 连续冻结 5.133 秒，
   `s050` 连续冻结 2.4 秒。

`s069` 本身在 A/B 中没有冻结，A 中与 assembly segment 的 midpoint SSIM
为 0.9996；但 A/B 的 `s069` 仍带有上述 TeleAPI 水印。C 的 `s069`
使用本地关键帧，没有水印，但属于低速/静止版本。

## 抽帧范围

- A/B/C 每镜抽取 9 个时间点，共 2025 个抽帧。
- 每个镜头中点另存全分辨率帧并生成联系表。
- 额外为 `s069` 生成 A/B/C 九帧联系表。
- 对全片执行顶部 80% 区域的 `freezedetect` 和 `blackdetect`。
- 解析全部 113 条字幕 cues，并检查底部字幕区域边缘密度。
- 用 V4 原始 TeleAPI 水印与已清洗同名帧求交，生成 7740 像素的固定水印
  模板；在干净对照与问题样本之间得到明确分数间隔：
  - 最低水印命中：`s018 = 0.297`
  - 最高非命中：`s053 = 0.215`
  - 判定阈值：`0.26`

## 水印确认

命中镜头正好是质量修复 manifest 中的 46 镜加 `s069`：

```text
s001 s002 s004 s005 s006 s007 s008 s009 s010 s011
s012 s013 s015 s016 s017 s018 s019 s020 s021 s022
s024 s025 s027 s028 s029 s030 s032 s033 s034 s035
s036 s041 s042 s051 s054 s055 s056 s059 s064 s065
s066 s067 s068 s069 s070 s071 s075
```

A 池源片与 A 成片中点抽帧均再次命中同一组 47 镜。因此不是单帧误报，
也不是字幕造成的假阳性。

## 冻结清单

A：无冻结、无黑帧、无异常场景边界。

B：

| 镜头 | 最长冻结 | 累计冻结 |
| --- | ---: | ---: |
| `s003` | 0.800s | 0.800s |
| `s009` | 0.933s | 1.733s |
| `s013` | 1.100s | 1.933s |
| `s052` | 0.833s | 0.833s |

C：

| 镜头 | 最长冻结 | 累计冻结 |
| --- | ---: | ---: |
| `s008` | 0.800s | 0.800s |
| `s009` | 0.933s | 1.733s |
| `s013` | 1.100s | 1.933s |
| `s022` | 1.200s | 1.200s |
| `s033` | 0.867s | 0.867s |
| `s038` | 5.133s | 5.133s |
| `s050` | 2.400s | 2.400s |
| `s052` | 0.833s | 0.833s |
| `s064` | 0.933s | 1.733s |

## 已通过项

- A/B/C 均为 13806 帧、1920x1080、30fps。
- A/B/C 所有预期场景边界均检测到变化，没有漏切。
- A/B/C 均无黑帧事件。
- 113 条字幕 cue 在底部区域均有可检测文本边缘，未发现整片字幕丢失。
- `s069` 的 A/B 抽帧没有冻结；A 的最终镜头与 assembly segment 一致。
- 三份成片的帧级抽帧和联系表均成功解码。

## 建议修复

水印：

1. 对 47 个 Watermarked API 源片使用固定区域 delogo，先建立新的备份目录。
2. 清理后更新所有 clip SHA-256、identity review binding 和 contact sheet。
3. 重新跑完整 A 池审计，不使用旧水印样本或旧 hash。
4. 重新组装 A/B/C，并再次跑最终验证。

B/C 冻结：

1. C 的 `s038`、`s050` 必须优先处理：当前整镜冻结，和分镜动作语义不符。
2. B/C 其余冻结镜头可增加局部运动，或把这些镜头移回 API 池。
3. 修复后重新运行 `s003/s008/s009/s013/s022/s033/s038/s050/s052/s064`
   的 `freezedetect`，阈值仍使用连续静止 `0.8s`。

## 证据

- 汇总：
  `tmp/v5_frame_review_20261208/_frame_review_summary.json`
- 详细帧级报告：
  `tmp/v5_frame_review_20261208/_frame_review_audit.json`
- 水印确认：
  `tmp/v5_frame_review_20261208/_watermark_confirmation.json`
- A 成片水印确认：
  `tmp/v5_frame_review_20261208/_final_A_watermark_confirmation.json`
- 图片元数据：
  `tmp/v5_frame_review_20261208/_image_metadata.json`
- A/B/C 镜头联系表：
  `tmp/v5_frame_review_20261208/A_shot_contact.jpg`
  `tmp/v5_frame_review_20261208/B_shot_contact.jpg`
  `tmp/v5_frame_review_20261208/C_shot_contact.jpg`
- 水印区域联系表：
  `tmp/v5_frame_review_20261208/A_watermark_region_contact.jpg`
  `tmp/v5_frame_review_20261208/B_watermark_region_contact.jpg`
  `tmp/v5_frame_review_20261208/C_watermark_region_contact.jpg`
- `s069` 九帧联系表：
  `tmp/v5_frame_review_20261208/A_s069_contact.jpg`
  `tmp/v5_frame_review_20261208/B_s069_contact.jpg`
  `tmp/v5_frame_review_20261208/C_s069_contact.jpg`

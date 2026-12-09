# 第609集 V5 A/B/C 质量修复与交付报告

日期：2026-12-08

## 结论

初版 V5 的“3 个镜头变化、其余全部复用”结论不成立。A 池独立审核发现
低分辨率源、跨镜头重复字节、冻结片段和身份检测局限。修复后重新生成了
46 个质量候选，并额外替换冻结的 `s069`；最终 A/B/C 使用同一套 75 镜
时间轴和当前哈希质量收据。

追加抽帧复核后，当前版本仍不能视为最终质量通过：47 个 TeleAPI 重生成
镜头检测到固定水印，B/C 还存在本地镜头冻结。详细清单见
`docs/609_QUALITY_V5_FRAME_REVIEW_20261208.md`。

最终版本：

| 版本 | API | 本地 | 帧数 | 字节数 | SHA-256 |
| --- | ---: | ---: | ---: | ---: | --- |
| A | 75 | 0 | 13806 | 302671586 | `7e9a5d5c31ab0cfacf9bdfe36837193fb431cc416d204680c9ddc9ecea65b079` |
| B | 42 | 33 | 13806 | 252165423 | `583c69bc7be30f2e461b8944d3554792c8ac988341217be5e8fd2012b9ee8653` |
| C | 25 | 50 | 13806 | 219743677 | `d8ebcd8187396bd775f086baffd265d717bf721ec9e360f1032c75bbcaf951e2` |

最终路径：

```text
productions/609_quality_v5/final/第609集_夏言的死穴_A_v5.mp4
productions/609_quality_v5/final/第609集_夏言的死穴_B_v5.mp4
productions/609_quality_v5/final/第609集_夏言的死穴_C_v5.mp4
```

## 初版问题

1. 46 个 A 池镜头没有原生 1920x1080 视频流，无法满足 1080p 成片质量合同。
2. 四组不同镜头复用了相同视频字节：
   - `s017 = s018`
   - `s019 = s020`
   - `s040 = s041`
   - `s054 = s055`
3. 五个片段存在冻结或过长近静止：
   - `s004`
   - `s022`
   - `s041`
   - `s066`
   - `s069`
4. `s011`、`s018`、`s067` 需要风格重试。
5. 62 个片段命中身份检测局限。自动检测不能把这些结果直接批量升级为
   通过，必须有与当前 clip hash 绑定的明确复核。
6. `s069` 初次修复时被误设为静态镜头豁免，但其分镜合同明确要求人物抬头、
   镣铐移动、影子扫面和镜头推近。旧片最长近静止 2.5 秒，因此豁免撤销。

## 修复

46 个修复候选为：

```text
s001 s002 s004 s005 s006 s007 s008 s009 s010 s011
s012 s013 s015 s016 s017 s018 s019 s020 s021 s022
s024 s025 s027 s028 s029 s030 s032 s033 s034 s035
s036 s041 s042 s051 s054 s055 s056 s059 s064 s065
s066 s067 s068 s070 s071 s075
```

这些候选全部以 1920x1080 源生成，四组重复镜头被拆成不同动作提示，冻结
镜头重新生成。46 个候选的 contact sheet、hash-bound 决策、池审计和复制
账本保存在：

```text
productions/609_quality_v5/video_api/A/quality_repair_20261208
```

### s069 最终处理

原任务 `3cb8d398f3` 长时间停在 `generating 50`，但任务仍可恢复。最终
用原 manifest、输出目录、state 文件和 provider 继续轮询，任务完成并下载：

- 旧 SHA-256：`860f67390ae98b186dab6205663ef14aafd621455e05a30b601d9ca5e04dca08`
- 新 SHA-256：`7c5d819ad07428676f46acd7bbe7dd525f01a08b2f7abc4d7616786610530fb9`
- 旧最长近静止：2.5 秒
- 新最长近静止：0.0 秒
- 新 mean frame difference：3.8916
- 10% 帧仇鸾相似度：0.5827，margin 0.1411
- 10/50/90% 关键帧距离：4 / 13 / 15，阈值 28
- 九帧 CLIP 风格：全部为正 margin

证据：

```text
productions/609_quality_v5/video_api/A/quality_repair_20261208/s069_resume
productions/609_quality_v5/video_api/A_pre_s069_replace_20261208/609_s069.mp4
```

## 最终 A 池审计

最终审计不使用任何静态镜头豁免：

- checked：75
- duplicate hash groups：0
- source below 1080p：0
- motion/freeze rejected：0
- style rejected：0
- rejected：0
- review_required：62
- approved automatically：13

62 个 `review_required` 全部为身份检测局限，并在 video state 中具有与
当前 clip hash 匹配的明确复核。A 池报告：

```text
productions/609_quality_v5/video_api/A/_video_pool_audit.json
```

审计过程中还修复了 review-frame 缓存问题：替换镜头后，九帧风格样本必须
按新 clip hash 重新提取；缺帧不能再被误判为风格失败。

## 时间轴与媒体验证

最终三个版本保持：

- 1920x1080、30fps、H.264/AAC
- 13806 帧，容器时长约 460.20 秒
- 75 个镜头边界误差 0 帧
- 16 个同关键帧相邻切点各锚定 8 帧
- A/B/C API/本地计数分别为 75/0、42/33、25/50

最终质量收据：

```text
productions/609_quality_v5/assembly/_video_quality_audit.json
```

最终独立验证：

```text
productions/609_quality_v5/assembly/_final_validation_ABC_v5.json
```

## 备份与证据

- 原始 A 池：
  `productions/609_quality_v5/video_api/A_pre_quality_repair_20261208`
- 原始成片：
  `productions/609_quality_v5/final_pre_quality_repair_20261208`
- `s069` 修复前成片：
  `productions/609_quality_v5/final_pre_s069_replace_20261208`
- `s069` 替换前片段：
  `productions/609_quality_v5/video_api/A_pre_s069_replace_20261208`

## 自动化验证

- `py -3 -m unittest discover -s tests -q`：511 项通过。
- `py -3 -m compileall -q scripts tests`：通过。
- `git diff --check`：通过，仅有仓库既有 LF/CRLF 提示。
- `ming-v5-production` skill tests：22 项通过。
- skill-creator `quick_validate.py`：`Skill is valid!`
- `_final_validation_ABC_v5.json`：`ready: true`，A/B/C 全部 `valid`。

## 本地 413 边界

本次会话的图片回传被本地 Codex++ 413 防护外置，并出现过
`reasoning_content must be passed back` 网关错误。生产图片和视频接口正常，
媒体全程直接落盘。复核没有伪装成人工视觉复核：`s069` 记录为
`codex-evidence-review-20261208`，保留 contact sheet、hash、动作、身份、
风格和构图指标，并明确记录视觉回传限制。

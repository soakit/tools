# 第 609 集 A/B/C 重制与问题修复报告

日期：2026-12-06

## 交付结论

三版均已基于当前 60 张已批准关键帧重新组装并通过独立解码门禁：

| 版本 | Muse/API | 本地运镜 | 帧数 | 时长 | 文件 |
| --- | ---: | ---: | ---: | ---: | --- |
| A | 75 | 0 | 13806 | 460.20s | `productions/609_quality_v4/final/第609集_夏言的死穴_A_v4.mp4` |
| B | 42 | 33 | 13806 | 460.20s | `productions/609_quality_v4/final/第609集_夏言的死穴_B_v4.mp4` |
| C | 25 | 50 | 13806 | 460.20s | `productions/609_quality_v4/final/第609集_夏言的死穴_C_v4.mp4` |

三版均为 1920x1080、30fps、H.264 视频和 AAC 48kHz 音频。A/B/C
音视频起点均为 0；视频 460.20s，音频 460.18s，差值 0.02s，小于一帧。
独立门禁报告：

```text
productions/609_quality_v4/assembly/_final_validation_ABC.json
ready: true
valid versions: A, B, C
```

## 根因与修复

### 1. 静态图呼吸式晃动

旧版把 `still` 也送进 `zoompan`，每镜头仍有 1.8% 的持续缩放；普通本地
运动则使用线性 6% 缩放和 20% overscan，容易产生视觉呼吸和微抖。

现行实现：

- `still` 是真正的单帧长持，不使用 `zoompan`；
- 推、拉、摇、移降为 2.5% 小幅运动并使用 smoothstep 缓动；
- overscan 从 20% 降为 8%；
- 渲染契约哈希变化会让旧本地片段自动失效。

实测 B/C 的全部本地 `still` 镜头逐帧最大平均像素变化为 0.018–0.048
（0–255 标度），属于编码噪声。报告：
`productions/609_quality_v4/assembly/_static_hold_validation.json`。

### 2. 人物身份、独眼与现代写实脸

旧 C 成片生成于 06:10，早于后续关键帧替换和 A 池修复，不能代表当前素材。
本轮 A/B/C 全部从同一个 A 视频池取 API 片段，因此同一个动作不会在三个版本
中产生三张不同的脸。

新增视频池门禁：

- 严世蕃场景继续在提示词中锁定肥胖圆脸、浓眉短须和永久浑浊独眼；
- SFace 检查角色集合、身份相似度、额外人物和构图；
- 本地 ONNX CLIP 对比明代工笔二维风格与照片写实/现代影视/3D 风格；
- `s047`、`s062`、`s075` 因额外脸或现代风格异常做了第二轮定向重生成；
- 75 段最终视频池硬失败为 0；最低传统工笔风格余量为 0.01824，负向风格帧
  比例为 0。

首帧自身无法检测小脸、动作导致预期构图变化等情况会记录为
`review_required`，不会静默通过。自动审核账本把这类情况显式绑定到已批准
关键帧，并继续要求独立风格门禁通过：

```text
productions/609_quality_v4/video_api/A/video_review_decisions_A.json
productions/609_quality_v4/video_api/A/video_visual_review.json
productions/609_quality_v4/video_api/A/_video_state.json
```

### 3. 画面与声音不同步

旧 A 池中发现：

- `609_s054` 只有 3.351s，而镜头需要 10s；
- `609_s072` 只有 6.297s，而镜头需要 10s。

旧组装会冻结末帧补齐，造成画面动作停止但旁白继续。这两段已重生成到
10.278s。现在组装会：

- 对明显过短 API 片段直接拒绝；
- 允许供应商 5s/10s 编码的亚秒舍入差；
- 把无法避免的少量舍入差移动到下一镜头切点，保持总帧数不变；
- 将每次切点调整写入 `timeline_duration_adjustments`。

A/B/C 分别有 11/4/3 次亚秒切点调整，没有冻结补帧。

## 关键帧与审核状态

- 当前关键帧：60/60 已批准。
- A 池：75/75 `done`，75/75 身份审核账本通过。
- 视频评审视觉联系表：10 张，覆盖全部 75 段。
- 第二轮重生成的 `s047`、`s062`、`s075` 已重新提取评审帧、清理固定水印
  并重新通过风格门禁。

## 自动化验证

相关门禁测试新鲜运行：71/71 通过。

```text
tests.test_assemble_video
tests.test_audit_v4_video_pool
tests.test_build_v4_review_from_audit
tests.test_approve_v4_video_reviews
tests.test_validate_final_outputs
tests.test_remove_teleapi_watermarks
```

`python -m compileall -q scripts tests` 通过；`git diff --check` 无空白错误。

## 输出哈希

| 版本 | SHA-256 |
| --- | --- |
| A | `6fe00decc51ea7b28312700413ef4fb2e97f8e38b0628697e1a2d90da0822f27` |
| B | `36c2cc9d58bf50a2840fd62f3f0cb5d532b314c2e6a4ab69cebaca3b5378d22d` |
| C | `79b3958431f37fec44d6732630bb3db59632ae696c01605892eccad909aa02a7` |

## 413 / 400 协议问题

`413 Payload Too Large` 与
`The reasoning_content in the thinking mode must be passed back to the API`
均来自 Codex++ 本地 Responses 代理和上游 `deepseek-flash` Chat Completions
的转换/重放问题，不是 Muse 视频 API 错误。

会话载荷审计为 `critical`；恢复步骤和限制记录在
[`HANDOFF_609_413_RECOVERY.md`](HANDOFF_609_413_RECOVERY.md)。

## 已知的全仓测试边界问题

全量 `unittest discover` 当前为 448 项：444 通过，4 项失败。四项均与本轮
视频流水线无关，属于既有的人物库路径权威测试：仓库本地 `scripts/identity_qa.py`
遮蔽了外部 `D:\workspace\ming-dynasty-portrait\scripts\identity_qa.py`，而测试
仍期望外部模块文件路径。Muse、视频组装、审核、同步和最终解码相关测试全部通过。

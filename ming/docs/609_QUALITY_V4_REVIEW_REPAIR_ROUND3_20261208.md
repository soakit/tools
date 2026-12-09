# 第 609 集 V4 复看二次修复（reviewfix2）

日期：2026-12-08

## 修复结论

本轮只处理用户再次指出的 3 个镜头，并且先从首帧修复：

| 用户问题 | 镜头 | 首帧修复 | 视频修复 |
| --- | --- | --- | --- |
| 夏言脸仍不像头图 | `609_s004` / scene 03 | 使用正式头像参考重新生成夏言正面胸像；SFace 相似度 0.706、身份余量 0.247 | 使用新 keyframe 重生成 10 秒视频，只做抬眸、胡须和袖口微动 |
| “春风得意”与字幕不对应 | `609_s005` / scene 04 | 改为夏言单人正面三分之二半身介绍构图；SFace 相似度 0.823、身份余量 0.302 | 去掉严嵩、严世蕃、密室和其他官员，只保留夏言在春日宫院走近 |
| 马不能跨越城墙 | `609_s011` / scene 09 | 改为开阔雪原横向骑兵，城墙只在远景并与马匹隔开至少半幅画面纵深 | 骑兵持续在城外雪原横向奔跑，禁止靠近、跳跃或穿越城墙 |

三张关键帧候选均生成 3 个版本，共 9 张候选。最终三景均选择 `c03`：

```text
productions/609_quality_v4/keyframes/qa/candidate_round3_selection.json
productions/609_quality_v4/keyframes/qa/candidate_round3_contact_01.jpg
```

旧关键帧备份：

```text
productions/609_quality_v4/keyframes/_pre_round3_20261208/
```

当前 60 张关键帧重新通过 QA：

```text
approved: 60
review_required: 0
rejected: 0
```

## 视频门禁

三镜新视频位于：

```text
productions/609_quality_v4/video_api/A_issue_repair_round4_20261208/
```

结果：

- 3/3 可解码且时长达标。
- 3/3 传统二维工笔风格门禁通过。
- 3/3 本地语义门禁为正：
  - `s004`: +0.029209
  - `s005`: +0.053150
  - `s011`: +0.037018
- `s004/s005` 因动作导致 SFace 采样受限，走已有批准的 keyframe identity override。
- `s011` 身份门禁直接通过。

评审证据：

```text
productions/609_quality_v4/video_api/A_issue_repair_round4_20261208/_video_pool_audit.json
productions/609_quality_v4/video_api/A_issue_repair_round4_20261208/video_review_contact_01.jpg
productions/609_quality_v4/video_api/A_issue_repair_round4_20261208/video_visual_review.json
productions/609_quality_v4/video_api/A_issue_repair_round4_20261208/_semantic_audit.json
```

旧 3 段视频备份：

```text
productions/609_quality_v4/video_api/_pre_reviewfix2_20261208/
```

## 最终成片

| 版本 | 文件 | 字节数 | 帧数 | SHA-256 |
| --- | --- | ---: | ---: | --- |
| A | `第609集_夏言的死穴_A_v4_reviewfix2.mp4` | 393433590 | 13806 | `3921dac7dcf9615c3f65daf4fc5da56f707f89e6cff0146f19a95f859b6ab3e1` |
| B | `第609集_夏言的死穴_B_v4_reviewfix2.mp4` | 302617657 | 13806 | `534a0a98726a2cad322eb18c4201707bf28e73c9dbaab4c45e43495931edb676` |
| C | `第609集_夏言的死穴_C_v4_reviewfix2.mp4` | 258242065 | 13806 | `f4f9a476c7d39bdc60317c44865d7812dd7cf35d97893d19f8e3621dbe52623b` |

三版都满足：

- 1920x1080、30fps、H.264 + AAC 48kHz。
- 13806 帧、460.20 秒。
- A/B/C 分别 75/42/25 个 API 镜头，0/33/50 个本地镜头。
- 75 个镜头边界误差 0 帧。
- 移动切点 0 次。
- 16 个同关键帧切点保留 8 帧首尾锚定。

独立解码门禁：

```text
productions/609_quality_v4/assembly_aligned/_final_validation_ABC_reviewfix2.json
ready: true
versions: A=valid, B=valid, C=valid
```

## 测试状态

本轮相关测试：

```text
python -m unittest tests.test_build_609_quality \
  tests.test_build_609_quality_v4 \
  tests.test_build_609_v4_issue_repair \
  tests.test_audit_609_v4_issue_semantics \
  tests.test_assemble_video \
  tests.test_validate_final_outputs -q

Ran 116 tests
OK
```

`python -m compileall -q scripts tests` 与 `git diff --check` 通过。

全量测试当前为 495 项，491 通过、4 项失败。四项失败均来自并行进行的 V5
工作对 `scripts/generate_images.py` 行为及其测试契约的修改，不属于本轮
keyframe/video/assembly 代码；本轮没有覆盖或回退这些并行改动。

## 413 / 400

本轮生成过程没有出现新的项目视频 API 413。历史 413 与
`reasoning_content` 400 仍属于 Codex++ 本地代理问题，不是 Muse 视频接口。

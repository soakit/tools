# 609 Quality V5 生产与质量门禁

## 适用范围

- 时间轴与分镜：`productions/609_quality_v5/shots.csv`
- 关键帧：`productions/609_quality_v5/keyframes`
- 关键帧批准清单：
  `productions/609_quality_v5/keyframes/qa/approved_keyframes_v5.json`
- A 池视频：`productions/609_quality_v5/video_api/A`
- A/B/C 成片：`productions/609_quality_v5/final`

V5 固定为 75 镜、460.18 秒、13806 帧、1920x1080、30fps。
A/B/C 的 API/本地镜头数为 75/0、42/33、25/50。

## 质量基线

2026-12-08 的修正版先对 A 池做了独立审核，发现并处理：

1. 46 个镜头没有原生 1080p 源，全部按 1920x1080 重新生成。
2. 四组跨镜头重复字节：
   - `s017 = s018`
   - `s019 = s020`
   - `s040 = s041`
   - `s054 = s055`
3. 五个冻结或近静止镜头：`s004`、`s022`、`s041`、`s066`、`s069`。
4. 三个风格重试镜头：`s011`、`s018`、`s067`。

46 个修复候选为：

```text
s001 s002 s004 s005 s006 s007 s008 s009 s010 s011
s012 s013 s015 s016 s017 s018 s019 s020 s021 s022
s024 s025 s027 s028 s029 s030 s032 s033 s034 s035
s036 s041 s042 s051 s054 s055 s056 s059 s064 s065
s066 s067 s068 s070 s071 s075
```

`s069` 在原修复轮次中曾被临时按静态镜头豁免，但分镜合同明确要求
“仇鸾缓慢抬头、镣铐拖地、铁栏影扫面、镜头推近”。旧片最长近静止
2.5 秒，因此该豁免不成立。最终版恢复并下载原任务 `3cb8d398f3`，
替换后 `mean_diff=3.8916`、`longest_near_static_sec=0.0`，在全量审计
中不再使用静态豁免。

## 门禁

### 生成前

```powershell
py -3 scripts\generate_videos.py --dry-run `
  --manifest <generate.csv> `
  --output-dir <clip-dir> `
  --state-file <state.json> `
  --approved-keyframes productions\609_quality_v5\keyframes\qa\approved_keyframes_v5.json
```

必须检查 `_preflight_report.json` 的 `duplicate_request_groups`。非共享镜头
不能使用相同动作、参考图和时长指纹。

非终止任务必须用相同 manifest、输出目录、state 文件和 provider 续跑。
生成器会轮询原 job，而不是重复提交；即使长时间停在 `generating 50`，
也要先保留 job ID 并继续探测。

TeleAPI 同时最多两个任务。429、422、413 属于可定位的请求失败，不是
`submission_unknown`。

### 视频池审计

```powershell
py -3 -W error scripts\audit_v4_video_pool.py `
  --root productions\609_quality_v5 `
  --manifest productions\609_quality_v5\video_A_v5.csv `
  --clip-dir productions\609_quality_v5\video_api\A `
  --approved-keyframes productions\609_quality_v5\keyframes\qa\approved_keyframes_v5.json `
  --scene-casts productions\609_quality_v5\scene_casts.json `
  --identity-manifest productions\609_quality_v5\identity\identity_manifest.json `
  --style-model-dir tmp\clip_style_model `
  --review-frame-dir productions\609_quality_v5\video_api\A\review_frames_a_v4 `
  --output productions\609_quality_v5\video_api\A\_video_pool_audit.json
```

硬门禁：

- 不同镜头不得解析到相同视频 SHA-256。
- 每个源视频流不得低于 1920x1080。
- API 镜头的 `mean_diff` 和 `longest_near_static_sec` 必须分别通过下限和
  连续冻结上限。
- 状态中的 `downloaded_sha256` 必须等于磁盘视频。
- 身份 `review_required` 只能由与当前 hash 和 contact sheet 绑定的明确
  复核解决。
- 静态镜头豁免只能用于分镜合同明确要求静止的镜头，并在替换后重新审计。

### 部分复核

修复单镜时使用部分 review manifest 也会合并到现有状态和 review report，
不会截断其余镜头：

```powershell
py -3 scripts\approve_v4_video_reviews.py `
  --root productions\609_quality_v5 `
  --version A `
  --manifest <partial-review-manifest.csv> `
  --clip-dir productions\609_quality_v5\video_api\A `
  --review-file <hash-bound-review.json>
```

复核记录必须是实际来源。Codex 自动证据复核不能写成人工复核；若本地
413 防护阻止图片回传，应保留 contact sheet、hash、身份、风格、动作和
构图指标，并明确记录视觉判断的限制。

### 组装

```powershell
py -3 scripts\assemble_video.py `
  --root productions\609_quality_v5 `
  --version A `
  --api-source-version A `
  --api-dir productions\609_quality_v5\video_api\A `
  --video-manifest productions\609_quality_v5\video_A_v5.csv `
  --approved-keyframes productions\609_quality_v5\keyframes\qa\approved_keyframes_v5.json `
  --identity-state productions\609_quality_v5\video_api\A\_video_state.json `
  --audio srts_continued_audio\audio\第609集_夏言的死穴.wav `
  --subtitle srts_continued_audio\srts\第609集_夏言的死穴.srt `
  --output productions\609_quality_v5\final\第609集_夏言的死穴_A_v5.mp4 `
  --work-dir productions\609_quality_v5\assembly\A
```

B/C 替换版本、manifest、输出和工作目录。质量审计 receipt 必须绑定当前
identity state、A/B/C manifest 和全部 A 池 clip hash；任一变化都会使其
失效。

### 最终验证

```powershell
py -3 scripts\validate_final_outputs.py `
  --output-dir productions\609_quality_v5\final `
  --assembly-root productions\609_quality_v5\assembly `
  --versions A,B,C `
  --output-name "A=第609集_夏言的死穴_A_v5.mp4" `
  --output-name "B=第609集_夏言的死穴_B_v5.mp4" `
  --output-name "C=第609集_夏言的死穴_C_v5.mp4" `
  --expected-api A=75 --expected-api B=42 --expected-api C=25 `
  --expected-local A=0 --expected-local B=33 --expected-local C=50 `
  --expected-frames 13806 --duration 460.18 `
  --width 1920 --height 1080 --fps 30 --duration-tolerance 0.05 `
  --report productions\609_quality_v5\assembly\_final_validation_ABC_v5.json
```

只有质量 receipt、组装报告和最终解码验证同时通过才可称完成。

## 证据位置

- 原始 A 池备份：
  `productions/609_quality_v5/video_api/A_pre_quality_repair_20261208`
- 原始成片备份：
  `productions/609_quality_v5/final_pre_quality_repair_20261208`
- 46 镜修复证据：
  `productions/609_quality_v5/video_api/A/quality_repair_20261208`
- `s069` 最终证据：
  `productions/609_quality_v5/video_api/A/quality_repair_20261208/s069_resume`
- 全量 A 池审计：
  `productions/609_quality_v5/video_api/A/_video_pool_audit.json`
- 质量 receipt：
  `productions/609_quality_v5/assembly/_video_quality_audit.json`
- 最终验证：
  `productions/609_quality_v5/assembly/_final_validation_ABC_v5.json`

## 本地 413 边界

本次会话的图片回传被本地 413 防护外置。生产媒体仍直接落盘，审核使用
文件路径、SHA-256、ffprobe、动作探针、身份/风格模型和 contact sheet。
这不是图片供应商或视频供应商失败，也不代表成片质量门禁可被跳过。

# 原稿锁风格关键帧候选规范
> **已被取代（2026-12-13）**：本规范的“同构图微调”路线已废弃。现行规范见 [BOLD_KEYFRAME_CANDIDATES.md](BOLD_KEYFRAME_CANDIDATES.md) 与 skill `ming-v5-production` 的 *Keyframe style lock and bold composition*：全集风格样张只锁画风、构图全面放开、每场四种不同机位。旧 style-lock 池保留存档但已由 `candidate_policy.json` 隐藏。


## 问题结论

610–620 早期 `c02/c03` 不是原稿的“同风格备选”，而是两组构图实验：

- `c02` 使用 `gpt-image-2.6-flare`，方向是中近景与情绪强调。
- `c03` 使用 `gpt-image-2.6`，方向是更宽的叙事全景。
- 两者都没有以 `c01` 原稿作为唯一风格锚点，因此亮度、平涂程度、线条密度和整体气质都会漂移。
- 后续 `c04-c06` 虽然尝试对齐 `c02` 和头像板，但主参考仍不是 `c01`，实际审计中也没有恢复到原稿风格。

2026-12-10 对 610 集 18 场、`c01-c06` 的本地图像统计显示：

- `c01` 原稿的平均边缘密度约为 `0.112`。
- `c02/c03` 降到约 `0.076/0.078`，画面更亮、更平。
- `c04-c06` 的边缘密度仍只有约 `0.074-0.078`。
- 这是候选图看起来“不是原来的味道”的直接证据。

## 正确规则

每场生成候选时，原稿 `c01` 必须同时是唯一构图锚点和唯一画风锚点。

1. 第一张参考图固定为本场 `c01` 原稿。
2. 主线提示词只做图像风格变体，不写历史人物姓名，也不让模型考据或裁决身份。
3. 生成模型与原稿保持同一 provider/model；610–620 的原稿使用 `new-api-muse / muse-image`。
4. 不允许使用旧 `c02/c03` 作为主参考。
5. 候选只允许改变清晰度、表情、约 10% 以内的镜头幅度和环境细节。
6. 禁止改变亮度、饱和度、线条密度、平涂和矿物色质感。

角色头像板仍保留为后续单张定向修复入口。默认不把它和第二张参考图一起塞入主线生成，
否则当原稿人物与角色库身份不一致时，模型会停止出图并转而讨论身份冲突，破坏多候选产出。

如明确需要身份板参与，可以加 `--with-identity-board`，但应先确认原稿人物与角色库一致。

## 新候选

流程为每场生成四张同风格候选：

- `c07 style-refine`：构图不动，只提高清晰度和修正糊线。
- `c08 acting-emphasis`：只强化核心人物表情、眼神与手势。
- `c09 framing-variation`：小幅调整镜头距离，身份和场景结构不变。
- `c10 environment-depth`：只增加明代环境和空间细节，不改变画面风格。

加上保留的原稿 `c01`，评审台每场默认显示 5 张同风格选择。

旧 `c02-c06` 文件不删除、不覆盖，保留作历史证据；但 `candidate_policy.json` 会把它们从默认候选池隐藏，避免继续干扰人工定稿。

## 运行

生成 610 集：

```powershell
py -3 -m scripts.build_style_locked_keyframe_candidates plan --episodes 610
py -3 -m scripts.generate_images `
  --manifest productions\610_keyframes_v5\keyframes\candidate_staging_style_lock_v1\candidates.csv `
  --output-dir productions\610_keyframes_v5\keyframes\candidate_staging_style_lock_v1\images `
  --state-file productions\610_keyframes_v5\keyframes\candidate_staging_style_lock_v1\generation_state.jsonl `
  --provider new-api-muse `
  --model muse-image `
  --size 1920*1080 `
  --max-concurrent 2 `
  --min-interval 15 `
  --retries 4
py -3 -m scripts.build_style_locked_keyframe_candidates install
py -3 -m scripts.build_style_locked_keyframe_candidates audit
```

扩展到 610–620：

```powershell
py -3 -m scripts.build_style_locked_keyframe_candidates plan --episodes 610-620
py -3 -m scripts.build_style_locked_keyframe_candidates materialize --episodes 610-620 --workers 10
py -3 -m scripts.build_style_locked_keyframe_candidates install --episodes 610-620
py -3 -m scripts.build_style_locked_keyframe_candidates audit --episodes 610-620
```

## 审计产物

```text
productions/<episode>_keyframes_v5/keyframes/qa/style_locked_candidates_v1.csv
productions/<episode>_keyframes_v5/keyframes/qa/style_locked_candidates_v1_audit.json
productions/<episode>_keyframes_v5/keyframes/qa/style_locked_candidate_contacts/
productions/<episode>_keyframes_v5/keyframes/qa/candidate_policy.json
```

风格门槛：

- 三通道直方图交集不低于 `0.68`。
- 与 `c01` 的平均亮度差不超过 `0.06`。
- 与 `c01` 的平均饱和度差不超过 `0.04`。

不通过时只标记 `review_required`，不会自动覆盖原稿或替用户定稿。

## 2026-12-10 完成结果

610–620 已完成 247 场 × 4 张新候选，共 988 张：

- 全部为 `1920x1080`。
- 988 个 SHA-256 全部唯一。
- 风格审计 `style_locked=988`、`review_required=0`。
- 与原稿的三通道直方图交集最低 `0.820783`，平均 `0.946588`。
- 评审台每场固定显示 `原稿 + c07-c10`，共 5 张。
- 247 场全部就绪，旧 `c02-c06` 默认隐藏，文件仍保留。

Muse 在部分原稿上会识别出历史人物并拒绝继续出图，AINC 在部分画面会触发内容策略；
因此主线接口只使用不含人物姓名的纯视觉细化提示，并由本地同源风格变体补齐被拒绝的位次。
这样不会再把身份争议、换脸或另一种画风混进候选池。

## 测试

```powershell
py -3 -m unittest tests.test_build_style_locked_keyframe_candidates -v
py -3 -m unittest tests.test_keyframe_review_app -v
```

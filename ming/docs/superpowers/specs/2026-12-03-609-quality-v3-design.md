# 第 609 集 Quality V3 直接生成设计

## 目标

建立独立的 `productions/609_quality_v3` 生产目录，用 Muse2API `muse-image`
多参考模式直接生成 60 张完整关键帧。v3 不把 v1 底图或人物 cutout 合成为
最终关键帧，只使用已批准的 canonical head 作为逐角色参考图。

图生视频继续使用 Muse2API。只有当前哈希已批准的关键帧可以提交视频任务；视频下载后必须先通过人物身份、人物集合、构图和场景连续性检查，再进入组装。

## 固定合同

- 集数：609。
- 时间轴：75 个镜头，460.18 秒。
- 关键帧：60 张独立画面。
- C 版 API 视频：25 个镜头。
- 本地运镜镜头：50 个。
- 最终媒体：1920x1080、30fps、13806 帧、H.264/AAC。
- 生图模型：Muse2API `muse-image`。
- 生图地址：`http://127.0.0.1:18610/v1/images/generations`。
- New API 备用通道：provider `new-api-muse`，地址
  `https://api.freeshengtu.com`，使用独立 `NEW_API_MUSE_KEY`；16:9 请求
  `1792x1024` 后归一化为 `1920x1080`。
- 图生视频服务：Muse2API。
- 图片 Key 只从未跟踪的本地配置或当前进程读取，不进入代码、日志、报告、命令输出或 Git。

## 不可破坏的约束

- v1 和 v2 运行产物只读，不修改、不覆盖。
- v3 最终关键帧不得以 v1 关键帧作为 `ref_image`。
- v3 最终关键帧不得由人物 cutout 本地贴图生成。
- 多人场景只把当前场景需要的角色放入参考图列表，按 `screen_order` 排列。
- 逐角色参考图只提供人物身份，不得把参考图背景、分栏、拼贴或排列布局复制到最终画面。
- `review_required` 与 `rejected` 关键帧不得提交视频。
- 每个失败候选、请求哈希、参考图哈希、提示词哈希和 QA 报告必须保留。
- 任何模型、提示词、参考图或 QA 实现变化都会使旧批准失效。

## 数据流

```text
v2 canonical identity + scene catalog
  -> v3 scene contracts
  -> ordered per-character refs plus one QA-only identity board per scene
  -> muse-image with ordered images[] references
  -> technical + reference + identity + semantic QA
  -> approved_keyframes_v3.json
  -> Muse2API image-to-video
  -> video identity and continuity QA
  -> C assembly
  -> final hard validation
```

## 场景合同

`scene_contracts.json` 的每项至少包含：

- `scene_id`
- `title`
- `prompt`
- `negative_prompt`
- `cast`: `role_id`、`stage_id`、`screen_order`、`prominence`
- `reference_roles`: 按 `screen_order` 排列的实际参考角色
- `reference_image`
- `reference_sha256`
- `identity_visibility`
- `allowed_extra_people`
- `scene_requirements`: 地点、时代、服装、道具、动作、镜头
- `attempt_policy`: 最多 3 次。

`hidden` 场景不生成人物参考图。`required` 和 `partial` 场景只引用实际要求锁定的角色。

## 参考板

- 单角色参考图直接复制对应 canonical head，保持字节稳定。
- 多角色参考板为 1920x1080 PNG，使用中性深灰背景，无文字、编号、边框和水印。
- 参考板只保留给 QA 做布局泄漏检查，不发送给生图模型。
- 每个角色另存为 `references/roles/<role_id>.png`，按 `screen_order` 放入
  Muse2API `images` 数组；第 N 张对应提示词中的 `[图N]`。
- 参考头像只用于身份条件，不作为最终图片拼接素材。
- 提示词必须逐项声明 `[图1] = 角色`，并明确禁止复制任何参考图的背景、分栏、
  拼贴、排列和边框。

## 关键帧生成

每张关键帧使用以下请求身份：

- manifest 名称。
- prompt SHA-256。
- negative prompt SHA-256。
- 参考图 SHA-256。
- 有序多参考图 SHA-256 列表。
- 请求尺寸 `1920*1080`。
- provider、模型和生图实现版本。

请求失败使用有限网络重试。QA 失败必须创建新的逻辑尝试，不能静默复用同一失败图。单个场景最多 3 个逻辑候选。

## 关键帧 QA

### 技术 QA

- 图片可解码。
- 严格 1920x1080。
- 非黑屏、白屏或低对比度。
- 不是其他场景的近似重复图。
- 不是参考板近似复制。

### 人物 QA

- 使用冻结 YuNet/SFace。
- 高置信匹配自动通过；检测分 0.80 以上、余弦 0.60 以上且角色 margin
  至少 0.03 的边界候选进入 `review_required`，由人工复核决定。
- 错误角色、margin 不足和真实缺脸仍是硬拒绝，不能靠人工复核绕过。
- 必需角色全部出现。
- 不出现错人、重复主角脸、未声明的额外主角脸。
- 每个角色满足绝对相似度和角色 margin。

### 场景与融合 QA

- 地点、时代、服装、道具、动作和镜头符合场景合同。
- 无文字、水印、拼图边框、参考板分栏泄露。
- 无明显贴图硬边、色温断层、光源方向冲突、悬浮人物或纸纹不一致。
- 不确定项写入 `review_required`，审核必须绑定当前图片 SHA-256。

### 批准清单

`approved_keyframes_v3.json` 使用 schema 3，至少记录：

- 全局：schema、identity manifest hash、generation manifest hash、QA implementation hash、批准时间。
- 每场景：scene id、path、name、sha256、reference sha256、prompt sha256、identity report hash、approval source。

批准文件只在 60 个唯一场景全部通过且输入哈希当前有效时写出。

## 视频生成

- `video_C_v3.csv` 的每行只能引用 approved v3 关键帧。
- 提交前验证全部 25 个任务的批准路径、哈希、提示词、时长和尺寸。
- Muse2API 以批准关键帧作为首帧参考。
- 下载后抽取 0%、10%、25%、50%、75%、90%、100% 帧。
- 检查人物身份、人物集合、构图连续性、场景一致性和明显闪烁。
- 失败只重试该任务，最多 2 次。

## 组装与最终验收

- 组装只接受 25 个通过视频 QA 的 API 片段和 50 个基于批准关键帧的本地片段。
- 最终视频必须严格满足 460.18 秒、1920x1080、30fps、13806 帧、H.264/AAC。
- 完整解码无错误。
- v1/v2 原有文件哈希不变。

## 失败恢复

- 覆盖任何已有候选前必须先做字节级备份；备份 SHA-256 校验失败时禁止覆盖。
- QA 拒绝场景的批量替换必须经过人工确认，不得仅凭自动门禁直接覆盖正式图。
- 网络错误：指数退避，不创建新的逻辑候选。
- 413：立即停止整批，不重放；参考图 data URL 总量必须低于 800k 字符。
- Muse 额度耗尽：立即停止整批，记录 `quota_exhausted`；额度恢复或新增账号后
  从同一状态文件续跑，不得重复提交同一额度错误。
- 身份缺失：先修逐角色参考头像或角色绑定。
- 场景错误：修 prompt、动作、镜头或道具约束。
- 参考板泄露：修参考板布局或提示词后重新生成。
- 贴图感：更换生图策略或参考图组织方式。
- 三次失败：标记 `blocked`，保留证据，不降低阈值。

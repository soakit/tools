# 第 609 集角色一致性 v2 设计

## 摘要

本设计解决第 609 集 v1 中跨场景人物明显不是同一个人的问题。v2 不再依赖纯文本身份描述，而是先冻结每个主要角色的 canonical identity，再用单张角色参考板条件生成关键帧，经过身份 QA 后才能提交 C 版动作镜头。

产物写入 `productions/609_quality_v2`，不覆盖、不修改 `productions/609_quality_v1`。

## 已确认决策

- 采用方案 A：角色参考板条件生图。
- 严嵩、严世蕃、陆炳、夏言、曾铣、嘉靖、仇鸾的现有定妆头像冻结为 canonical identity；这些头像是 v2 的身份锚点，不把它们冒充为史料复原。
- 张璁补一张公有领域历史画像，并冻结其风格化定妆头像；这是 v2 唯一新增的 canonical identity。
- v2 只交付 C 版：25 个 API 动作镜头，50 个基于已批准关键帧的本地运镜镜头。
- 继续复用现有旁白 WAV、SRT 和 460.18 秒时间轴。
- 视频提交保持最多 2 个并发任务、60 秒轮询，并新增提交间隔限制。
- 图片、base64、截图和预览永不进入模型会话、仓库日志或状态文件。
- 视频 cookie 只通过进程环境变量传入。

## 问题证据

- `scripts/generate_images.py` 的 v1 请求只包含 `model`、`prompt` 和 `size`。
- `scripts/build_609_quality.py` 的 60 个关键帧由文本提示词独立生成。
- `scripts/generate_videos.py` 虽然把关键帧作为 `ref_image` 提交，但视频模型继承的是错误或不稳定的源身份。
- v1 keyframe QA 只检查尺寸、对比度、哈希和近重复，没有人物身份检查。
- 同一关键帧可能服务多个镜头，不同关键帧之间没有共享人物参考，跨场景换人无法被现有流程发现。

## 目标

1. 60 张关键帧全部通过结构 QA 和身份 QA。
2. 同一角色在所有可见场景中使用同一 canonical identity。
3. 预期角色缺失、身份误配、额外人物和关键帧身份漂移必须在视频提交前被发现。
4. C 版 25 个 API 镜头在首、中、尾采样帧中保持角色身份。
5. 最终视频严格覆盖 460.18 秒，1920x1080、30fps、H.264/AAC。
6. 中断后可从持久化状态恢复，不重复提交已完成任务。
7. v1 和现有其他制作目录保持不变。

## 非目标

- 不重新生成旁白或字幕。
- 不重做 A 版和 B 版。
- 不承诺提升视频模型本身的摄影质量。
- 不为龙套、士兵、侍从建立长期 canonical identity。
- 不把生成定妆图描述为史料复原。
- 不引入进入聊天上下文的图片审查流程。

## 角色身份模型

### 主角集合

v2 为第 609 集冻结以下角色：

| role_id | 角色 | 第 609 集阶段 | canonical 来源 |
|---|---|---|---|
| `yan_song` | 严嵩 | `elder` | `assets/character_heads/yan_song_elder.png` |
| `yan_shifan` | 严世蕃 | `prime` | `assets/character_heads/yan_shifan_prime.png` |
| `lu_bing` | 陆炳 | `prime` | `assets/character_heads/lu_bing_prime.png` |
| `xia_yan` | 夏言 | `elder` | `assets/character_heads/xia_yan_elder.png` |
| `zeng_xian` | 曾铣 | `prime` | `assets/character_heads/zeng_xian_prime.png` |
| `jiajing` | 嘉靖帝 | `prime` | `assets/character_heads/jiajing_prime.png` |
| `chou_luan` | 仇鸾 | `decline` | `assets/character_heads/chou_luan_decline.png` |
| `zhang_cong` | 张璁 | `elder` | 从公有领域历史画像生成并冻结 |

`PROGRESS` 和 `identity_manifest.json` 必须区分“史料画像来源”和“风格化 canonical identity”。第 609 集现有角色中，只有严嵩有已确认的历史画像来源 `character_refs/yan_song_portrait.jpg`；严世蕃、陆炳、夏言、曾铣、嘉靖、仇鸾使用现有风格化头像作为身份锚点，张璁使用本方案新增的公有领域画像来源。历史画像只作为身份依据，不直接作为动画画风参考。

角色定义仍以全局 `character_refs/_character_bible.json` 为唯一事实源。v2 仅在该文件中补充张璁的角色、阶段和画像来源，不把角色描述复制到生产脚本；生成或修改其他角色的全局身份不在本次范围内。

### Canonical identity 包

在 v2 内保存不可变副本：

```text
productions/609_quality_v2/identity/
  canonical_heads/
  face_crops/
  identity_manifest.json
  identity_baseline_report.json
  pairwise_similarity.json
```

`identity_manifest.json` 每项至少包含：

- `role_id`
- `display_name`
- `stage_id`
- `source_status`
- `source_portrait`
- `source_sha256`
- `canonical_head`
- `canonical_head_sha256`
- `face_crop`
- `face_crop_sha256`
- `approved_at`

`source_status` 只允许 `historical_portrait` 或 `existing_stylized_head`；`historical_portrait` 必须有可验证的来源文件和 `source_sha256`，`existing_stylized_head` 不得伪造历史来源字段。

生成任何场景参考板前，必须先验证：

- 8 张 canonical head 均存在、可解码且哈希已冻结。
- 8 张人脸均能在 canonical head 中被检测到。
- 任意两个 canonical identity 的匹配分数低于同一角色自匹配分数。
- `pairwise_similarity.json` 记录完整矩阵和最终阈值。

### 张璁资产

张璁只在场景 48 的一次闪回中出现。使用 Wikimedia Commons 的公有领域画像：

`https://commons.wikimedia.org/wiki/File:Zhang_Cong_(cropped).jpg`

固定原图为 350x467、30996 bytes、SHA-256 `8dfb2394d27cd658446cc77e8a6bb98ca163bb6102bf0774e9778746504ddc5a`，Commons 页面标注为 Public domain。先在全局角色圣经和 Wikimedia manifest 中登记，再通过一次带 `ref_image` 的风格化头像生成得到 `assets/character_heads/zhang_cong_elder.png`。

保留来源页面、许可证、原始 URL、原始文件 SHA-256、生成提示词、参考图 SHA-256、生成图和 canonical head 哈希。生成头像必须人工确认五官轮廓与历史画像一致，之后才允许进入参考板；不得把生成图标注成历史照片。

## 场景阵容

### 结构化 cast

`Scene` 增加以下结构，不再从中文描述中猜角色：

- `cast`: 按画面顺序排列的 `CastMember`。
- `identity_visibility`: `required`、`partial` 或 `hidden`。
- `allowed_extra_people`: 场景允许的匿名群演数量级别。

`CastMember` 至少包含：

- `role_id`
- `stage_id`
- `screen_order`
- `prominence`

测试必须断言：

- 60 个场景全部在 `CAST_BY_SCENE` 中有显式条目，包括空阵容。
- 每个 `role_id` 存在于 canonical identity 清单。
- 每个可见主角都有参考板和身份 QA 预期。
- 符合情节的群像、背影、剪影和局部画面被标记为 `partial` 或 `hidden`，不会伪造人脸通过率。

### 第 609 集身份可见性

- 场景 02 只露手和衣袖，身份 QA 为 `hidden`。
- 场景 08、09、14、21、22、23、24、38 没有需要锁定的主角人脸。
- 场景 36 只锁定夏言，殿门不生成嘉靖本人。
- 场景 47 只锁定陆炳和严世蕃，墙上夏言为阴影。
- 场景 50 为地图和手部概念镜头，不把曾铣列为人脸预期。
- 场景 54 严格锁定陆炳和严世蕃；牢内囚徒允许为 `partial`。
- 场景 58 使用四人格分区构图，分别锁定严嵩、严世蕃、陆炳和仇鸾。
- 场景 59 使用左右对照构图，锁定曾铣与三名权臣。
- 场景 60 远处人物为剪影，不做自动人脸判定，但参考板仍需保持服装和轮廓连续。

所有最终映射以代码中的显式常量为准，并由测试锁死。

## 参考板

### 生成方式

参考板由本地 PIL 合成，不调用生图 API。

- 单主角场景优先直接使用 canonical head。
- 多主角场景使用一张 1920x1080 的中性背景角色板。
- 角色板按 `screen_order` 从左到右排列，最多四人。
- 每个分区只放对应角色的头肩或人脸裁切，不添加姓名、文字、编号、水印或场景元素。
- 背景使用中性深灰，避免模型把参考板布局误认为目标构图。
- 允许不同角色板复用同一 canonical 图源。

### Prompt 约束

每个关键帧 prompt 明确包含：

- 当前叙事、构图、动作、服装和时代。
- 参考图的左到右角色顺序。
- `reference only, preserve identity, do not copy the reference-sheet layout` 约束。
- 禁止新增人物、重复脸、现代元素、文字和水印。

现有 500 字符上限保持不变。超长身份描述必须移到参考板和结构化 manifest，不能靠堆叠 prompt。

## 图片 API 扩展

### 请求协议

`scripts/generate_images.py` 增加可选 `ref_image`：

- manifest 相对路径相对于 manifest 所在目录解析。
- 本地图压缩为最长边 1536 的 JPEG。
- HTTP payload 的 `ref_b64` 使用裸 base64 字符串，不带 data URL 前缀；这与公开生图页的 `refB64=du.split(",")[1]` 行为一致。
- 参考图 base64 字符数不得超过 8 MiB 的既有上限；超过时先继续压缩，仍超限则提交前失败。
- 日志只记录参考图路径、原尺寸、压缩尺寸、JPEG 字节数、base64 字符数和 SHA-256，不记录图片内容。
- 任何日志、异常和报告不得包含 base64 内容。

实现必须先把 `ref_b64` 作为小样本门禁验证。公开生图页已证明该字段存在，但正式 API 文档未展示；端到端验证失败时停止，不生成 60 张。

### 幂等性

已有输出只有在以下全部相同时才可跳过：

- manifest name
- prompt SHA-256
- negative prompt SHA-256
- 图片尺寸
- 参考图 SHA-256
- 输出文件有效

prompt 或参考图改变后不得静默复用旧图。状态文件必须能区分 `success`、`failed`、`skipped` 和 `replaced`。

## 关键帧生图流程

### 阶段 0：协议门禁

只生成 3 张 pilot：

- 场景 18：单人近景，曾铣。
- 场景 45：双人，严世蕃和陆炳。
- 场景 58：四人，严嵩、严世蕃、陆炳和仇鸾。

Pilot 通过条件：

- API 实际接受 `ref_b64`。
- 关键人物面部与 canonical identity 匹配。
- 多人角色板没有把参考板网格复制进成图。
- 人脸数量、构图和剧情角色正确。
- 输出尺寸为 1920x1080。

Pilot 任一条件失败时停止，先查明协议或参考板问题。不得自动继续 60 张。

### 阶段 1：批量关键帧

Pilot 通过后，按 manifest 顺序单 worker 生成全部 60 张：

- 默认提交间隔至少 15 秒。
- 网络重试使用现有指数退避。
- 连续可重试失败达到上限时停止。
- 每张完成后原子写入状态。
- 允许用户查看进度，但禁止在会话中内联图片。

### 阶段 2：关键帧 QA

保留 v1 的尺寸、大小、16:9、黑屏、白屏、低对比度和近重复检查，并增加：

- 人脸检测框数量。
- 最小可见人脸尺寸。
- 每个检测框的 canonical identity embedding。
- 预期角色覆盖。
- 最佳角色和第二候选身份的 margin。
- 关键角色误配。
- 非预期额外清晰人脸。
- canonical identity 版本与参考板哈希。

每个场景状态为：

- `approved`: 所有自动门禁通过。
- `review_required`: 自动结果不确定或身份可见性为 `partial`。
- `rejected`: 缺脸、错人、额外脸、结构失败或参考图不一致。

`approved_keyframes.json` 是视频流程唯一允许读取的关键帧清单。任何 `review_required` 或 `rejected` 场景都不得提交视频。

Pilot 产生的正负样本用于校准身份阈值。阈值、模型版本、模型哈希和校准样本必须写入 `identity_baseline_report.json`。禁止在未记录的情况下临时放宽阈值。

## 人脸 QA 实现

### 模型

固定使用 ONNX Runtime 的 CPU provider，模型文件放在 `.gitignore` 已覆盖的 `tmp/identity_models/`，不提交二进制。实现不得在运行时自动切换到“等价模型”；模型缺失、哈希不匹配或 ONNX Runtime 不可用时直接失败。

YuNet 人脸检测模型：

- 文件名：`face_detection_yunet_2023mar.onnx`
- 固定下载地址：`https://media.githubusercontent.com/media/opencv/opencv_zoo/f12e12798e8314f7c074a6656816c048dcc95b7a/models/face_detection_yunet/face_detection_yunet_2023mar.onnx`
- 文件大小：232589 bytes
- SHA-256：`8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`
- 输入：`1x3x640x640` FP32；输出包含 stride 8、16、32 的类别、目标、边框和 5 个关键点。
- 许可证：MIT，许可证原文固定在 `https://raw.githubusercontent.com/opencv/opencv_zoo/bfac311b2b30de4648307d9939d2f9e33e012007/models/face_detection_yunet/LICENSE`

SFace 人脸身份 embedding 模型：

- 文件名：`face_recognition_sface_2021dec.onnx`
- 固定下载地址：`https://media.githubusercontent.com/media/opencv/opencv_zoo/ba91a3b91d00d76e86540d4013f944bd6b514e39/models/face_recognition_sface/face_recognition_sface_2021dec.onnx`
- 文件大小：38696353 bytes
- SHA-256：`0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79`
- 输入：112x112 对齐后的 BGR 图像，按 NCHW FP32 `blobFromImage` 默认规则转换（不额外减均值或缩放）；输出 embedding 做 L2 归一化后用余弦相似度比较。
- 许可证：Apache-2.0，许可证原文固定在 `https://raw.githubusercontent.com/opencv/opencv_zoo/703a132e32f528ed6fb6c5f3741c00d3becdc1d4/models/face_recognition_sface/LICENSE`

YuNet 使用 640x640 letterbox 后做确定性解码和 NMS；SFace 使用 YuNet 的 5 个关键点对齐到固定的 `(38.2946, 51.6963) / (73.5318, 51.5014) / (56.0252, 71.7366) / (41.5493, 92.3655) / (70.7299, 92.2041)` 目标点，再进行 112x112 裁切。两段预处理、坐标还原和模型输出解析都必须在本地单元测试中用确定性 fixture 覆盖，不能依赖 CI 下载模型。

模型依赖封装在 `scripts/identity_qa.py` 的接口后面。单元测试注入确定性 fake detector，不要求 CI 下载模型。

### 匹配

对每个需要身份锁定的场景：

1. 检测所有人脸及关键点。
2. 排除过小、严重遮挡和低于清晰度阈值的框。
3. 对人脸做统一对齐并提取 embedding。
4. 使用最大总相似度分配预期角色和人脸，避免贪婪匹配。
5. 每个 expected role 必须满足绝对阈值、最佳角色一致性和候选 margin。
6. 任何 `required` 角色缺失或匹配给其他 canonical identity 时拒绝该帧。

场景中的额外匿名群演只能在 `allowed_extra_people` 范围内存在。出现清晰但未声明的近景人物视为额外人物错误。

### 人工复核

自动生成以下联系表，但不内联到模型会话：

- `keyframes/qa/contact_sheet.jpg`
- `keyframes/qa/identity_by_role.jpg`
- `keyframes/qa/review_required.jpg`

只有 `review_required` 项需要人工检查。人工批准必须写入带操作者、时间、图像 SHA-256 和理由的状态项，不能只改图片文件。

## C 版视频流程

### 清单

`video_C_v2.csv` 保持 25 个动作、冲突或转折镜头。每一行只允许引用 `approved_keyframes.json` 中的关键帧。

提交前验证：

- 25 个任务名称唯一。
- 时长属于 API 支持的 5/10/15/20/30 秒。
- prompt 不超过 500 字符。
- 尺寸为 1920x1080。
- 参考关键帧存在、已批准且哈希一致。
- 所有任务在任何提交前完成整体 preflight。

### 频率和恢复

- 最多 2 个并发任务。
- 每 60 秒轮询一次。
- 新任务提交之间至少间隔 15 秒。
- 状态在提交、状态变化、下载和失败时原子落盘。
- prompt、关键帧或时长变化后不得复用旧 job。

### 视频身份 QA

下载成功后，对每个包含可见主角的 C 版片段抽取约 10%、50% 和 90% 的帧：

- 检测人脸。
- 与 canonical identity 比较。
- 与批准关键帧比较角色数量。
- 发现错人、换脸、重复脸或不合理新增人物时拒绝该片段。

失败片段只重试任务自身，不重新提交通过项。外部服务连续失败时不静默改成其他版本，也不降低身份阈值；制作状态标记为 blocked，并保留证据。

## 组装和验收

### 输入

- `productions/609_quality_v2/shots.csv`
- `productions/609_quality_v2/keyframes/`
- `productions/609_quality_v2/video_C_v2.csv`
- `productions/609_quality_v2/video_api/C/`
- 现有 460.18 秒 WAV
- 现有 SRT

### 输出

```text
productions/609_quality_v2/final/第609集_夏言的死穴_C_v2.mp4
productions/609_quality_v2/final/_final_validation.json
```

### 硬性验收

- 75 个时间轴镜头无空隙覆盖 460.18 秒；30fps 编码为 13806 帧，实际容器时长允许 0.05 秒以内的帧取整误差。
- 25 个 API 镜头，50 个本地镜头。
- 每张 API 镜头关键帧来自审批清单。
- 1920x1080。
- 30fps。
- 13806 帧。
- H.264 视频和 AAC 音频。
- 完整解码无错误。
- 视频身份 QA 全部通过。
- 关键帧身份 QA 全部通过。
- v1 文件哈希不变。

## 文件边界

预计新增或修改：

- `character_refs/_character_bible.json`
- `character_refs/_wikimedia_manifest.json`
- `character_refs/zhang_cong_portrait.jpg`
- `assets/character_heads/zhang_cong_elder.png`（运行时生成，不提交）
- `ai_manifests/character_reference_heads.csv`
- `scripts/build_609_quality_v2.py`
- `scripts/identity_qa.py`
- `scripts/generate_images.py`
- `scripts/generate_videos.py`
- `scripts/keyframe_qa.py`
- `scripts/assemble_video.py`
- `scripts/validate_final_outputs.py`
- `tests/test_build_609_quality_v2.py`
- `tests/test_identity_qa.py`
- `tests/test_generate_images.py`
- `tests/test_generate_videos.py`
- `tests/test_keyframe_qa.py`
- `tests/test_assemble_video.py`
- `tests/test_validate_final_outputs.py`
- `docs/609_QUALITY_VIDEO_PIPELINE_V2.md`

运行产物只进入 `productions/609_quality_v2`。cookie、下载模型、API base64、视频和关键帧二进制不提交。

## TDD 顺序

1. 先为 manifest `ref_image`、payload `ref_b64`、参考图哈希幂等性和日志脱敏写失败测试。
2. 先为 60 场景显式 cast、18 种以上参考板组合、8 个 canonical identity 写失败测试。
3. 先为缺脸、错人、多人匹配、额外人物、partial/hidden 场景写 identity QA 失败测试。
4. 先为 25 个 C 版 API 镜头、50 个本地镜头、审批清单门禁和 v2 目录隔离写失败测试。
5. 先为视频首中尾身份采样、任务幂等性和提交频率写失败测试。
6. 最小实现使测试转绿，再重构共享图片压缩与状态代码。
7. 运行所有相关测试，再执行 3 张 pilot。
8. Pilot 通过后执行关键帧、关键帧 QA、25 个视频任务、视频身份 QA、组装和最终验收。

## 错误处理

- 参考图缺失、无效或哈希变化：提交前失败。
- API 将 `ref_b64` 忽略或拒绝：pilot 失败，停止批量。
- 关键帧结构 QA 失败：替换该帧。
- 关键帧身份 QA 失败：替换该帧，不复用失败帧。
- 视频提交缺少审批关键帧：预检失败，零提交。
- 视频状态不确定：恢复时优先查询已有 job，禁止立即新建。
- 下载或解码失败：只重试该任务。
- cookie 无效：暂停视频阶段，fetch `/video/api/me` 验证新 cookie 后恢复。
- 输出时长或流信息不符：最终验收失败，不发布。

## 安全和会话约束

- 不在聊天中内联图片、截图、base64、data URL 或图片预览。
- 不把 cookie 写入 `.env`、仓库、状态文件和日志。
- 不在异常文本中回显 Authorization、Cookie 或图片 payload。
- 所有 HTTP 图片参考从本地文件读取并在进程内编码。
- 联系表只写磁盘并报告路径。

## 完成定义

只有同时满足以下条件才算完成：

- 设计规格已通过用户审阅。
- 实施计划已建立并按 TDD 完成。
- 60 张关键帧全部处于 `approved`。
- 25 个 C 版 API 片段全部通过视频身份 QA。
- 50 个本地片段全部来自已批准关键帧。
- 最终视频通过完整解码和全部硬性验收。
- `PROGRESS.json`、`PROGRESS.md`、QA 报告和最终验证报告已落盘。
- v1 未被修改。

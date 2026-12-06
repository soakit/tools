# 609 A/B/C 重制交接单（413 恢复）

## 目标

修复第 609 集 C 版的三类问题，并基于当前已替换、已批准的关键帧重新生成 A/B/C
三版：

1. 静态画面不应出现高频晃动或呼吸抖动。
2. 同一角色跨镜头身份必须一致；严世蕃的浑浊独眼必须始终存在。视频中不得出现
   现代影视、照片写实或三维风格的人脸。
3. 画面与声音必须同起点、同时长结束，成片音画偏差不得超过一帧。

合同配比固定为：

| 版本 | Muse/API 视频 | 本地运镜 |
| --- | ---: | ---: |
| A | 75 | 0 |
| B | 42 | 33 |
| C | 25 | 50 |

成片合同为 460.18 秒、1920x1080、30fps、13806 帧、H.264/AAC。

## 当前阻塞：本地模型代理 413

- 失败端点：`http://127.0.0.1:57321/v1/responses`
- 上游：供应商 `deepseek-flash` / `chatCompletions`
- 项目 Muse/API 是否参与该失败请求：否
- 分类：Codex 本地协议代理重放会话内联图片导致的 transport failure
- 审计命令：

```powershell
py -3 "$env:USERPROFILE\.codex\skills\prevent-codex-413\scripts\audit_session_payloads.py" `
  --days 3 --latest 20 --fail-on-risk `
  --output .\tmp\413-session-audit.json
```

- 审计结果：20/20 会话为 `critical`，输出文件为上列 `tmp/413-session-audit.json`
- 关联协议错误：
  `The reasoning_content in the thinking mode must be passed back to the API`
  是 Codex++ Responses-to-Chat-Completions 转换缺陷，不是 Muse 或图片生成失败。
- 处理：不要继续在当前污染线程中图片预览、截图、附件或同请求重试。使用不继承
  对话图片历史的新线程，从本文件、清单、状态和报告继续。

## 已确认状态

- 工作目录：`D:\workspace\tools\ming`
- 分支：`codex/609-quality-v3`
- 生产目录：`productions/609_quality_v4`
- 60 张关键帧已哈希绑定批准：
  `productions/609_quality_v4/keyframes/qa/approved_keyframes_v3.json`
- 用户最终选择的六张 c03 已写入：
  `productions/609_quality_v4/keyframes/qa/user_final_c03_summary.json`
- A/B/C 清单元数据已建立：
  - `productions/609_quality_v4/video_A_v4.csv`：75 行
  - `productions/609_quality_v4/video_B_v4.csv`：42 行
  - `productions/609_quality_v4/video_C_v4.csv`：25 行
- A 共享视频池当前磁盘上已有 `609_s001.mp4` 到 `609_s075.mp4` 共 75 个 MP4。
- A 池尚无统一的 `video_api/A/video_visual_review.json`，因此 75 个片段还没有
  完成哈希绑定的逐段人工验收。
- 现有 C 成片：
  `productions/609_quality_v4/final/第609集_夏言的死穴_C_v4.mp4`
  生成于 2026-12-06 06:10，早于后续 17:49 才完成的多个 A 池修复片段，不能作为
  本轮最终交付。
- 当前无 A/B 成片。
- 现有 `assembly/C/_final_validation.json` 只能证明旧 C 成片的容器和帧数合同，
  不能证明本轮关键帧、视频池、音画同步和视觉问题已经修复。

## 工作区保留状态

不得回滚或覆盖现有未提交改动。工作区已有 v4 视频评审、组装、验证和文档改动：

- `scripts/approve_v4_video_reviews.py`
- `scripts/assemble_video.py`
- `scripts/build_609_quality_v4.py`
- `scripts/build_video_review_contacts.py`
- `scripts/generate_videos.py`
- `scripts/validate_final_outputs.py`
- 对应 `tests/`
- `docs/609_QUALITY_VIDEO_PIPELINE_V4.md`

另有本次 413 交接文件。忽略与本任务无关的 `.bak`、临时 JSON 和既有未跟踪文件。

## 下一步

1. 在新线程中先跑相关单元测试，确认当前未提交实现可用：

```powershell
py -W error -m unittest `
  tests.test_approve_v4_video_reviews `
  tests.test_assemble_video `
  tests.test_build_609_quality_v4 `
  tests.test_generate_videos `
  tests.test_validate_final_outputs -v
```

2. 仅用 ffprobe、哈希、JSON 和文件元数据检查 75 个 A 池片段，确认可解码、时长、
   分辨率、帧率和实际媒体流。不要将抽帧或联系表直接贴进对话。
3. 用 `scripts/build_video_review_contacts.py --version A` 生成磁盘评审表，并由
   `scripts/approve_v4_video_reviews.py --version A` 形成完整哈希绑定验收。重点检查：
   严世蕃永久浑浊独眼、全片二代工笔脸、无现代影视脸、无换脸、无构图漂移、
   无新增人物、无水印、镜头稳定。
4. 对不合格片段只重生成对应 shot；不得重提已通过片段。
5. 重跑 C 版并新增 B/A 版本。C 的 50 个本地镜头必须对 `still` 使用真正静止帧；
   其他运镜使用低幅度缓动推拉摇移。禁止每帧随机或高频缩放偏移。
6. 运行独立最终解码与音画同步门禁，要求 A/B/C 全部精确为 75/0、42/33、25/50，
   均 13806 帧，音视频起点为零，结束偏差不超过一帧。
7. 输出最终指标、失败修复记录、测试结果和三个成片的绝对路径。

## 禁止事项

- 不要通过 `view_image`、截图或附件把图片带进新线程。
- 不要重试触发 413 的本地代理请求体。
- 不要用旧 C 成片冒充本轮重制结果。
- 不要用低分辨率局部抖动、随机 crop 或偶数帧重复掩盖静态图问题。
- 不要在视觉验收缺失时仅依赖人脸自动分数宣称完成。

# 第 609 集 V4 A/B/C 复看问题修复报告

日期：2026-12-07

> 后续二次复看修复见
> [`609_QUALITY_V4_REVIEW_REPAIR_ROUND3_20261208.md`](609_QUALITY_V4_REVIEW_REPAIR_ROUND3_20261208.md)。
> 最新交付版本为 `_v4_reviewfix2`。

## 交付结论

用户复看后提出的 10 个镜头问题已全部落实到独立的修复清单，并生成新的
`_v4_reviewfix` A/B/C 成片。三版均通过全片解码、帧数、时长、音视频起点、
时间轴边界和同关键帧转场门禁。

| 版本 | 文件 | 字节数 | 帧数 | 时长 | SHA-256 |
| --- | --- | ---: | ---: | ---: | --- |
| A | `productions/609_quality_v4/final/第609集_夏言的死穴_A_v4_reviewfix.mp4` | 425253853 | 13806 | 460.20s | `cab8a0e4a8b8902bb3c9138ac8c6f709800bae07a670a99be93fa84d1e68c250` |
| B | `productions/609_quality_v4/final/第609集_夏言的死穴_B_v4_reviewfix.mp4` | 325474730 | 13806 | 460.20s | `1997036553cf9d13b4f7e60ea0e3dcef182730d495c706c63986cd2f7329fa2d` |
| C | `productions/609_quality_v4/final/第609集_夏言的死穴_C_v4_reviewfix.mp4` | 259623035 | 13806 | 460.20s | `1b1cf91a4f686e8bad9ae4d9d93dcf5b1ece9e5bd077d575a3f9be902256a482` |

独立门禁：

```text
productions/609_quality_v4/assembly_aligned/_final_validation_ABC_reviewfix.json
ready: true
valid versions: A, B, C
```

三版视频均为 H.264、1920x1080、30fps，音频为 AAC 48kHz。A/B/C
分别保持 75/42/25 个 API 镜头和 0/33/50 个本地镜头；75 个镜头起点误差
为 0 帧，16 个同关键帧相邻切点均保留首尾 8 帧锚定。

## 十个复看问题

| 序号 | 用户反馈 | 镜头 | 修复动作 |
| ---: | --- | --- | --- |
| 1 | “要那夏言夏首辅的命”脸风格变了 | `609_s004` / scene 03 | 锁定夏言首帧脸型、五官、灰须、黑纱帽与首辅袍，限制为抬眸和胡须微动，重生成 10 秒 API 片段 |
| 2 | “春风得意”画面与字幕没对上 | `609_s005` / scene 04 | 重写为夏言单人沿玉兰石阶向右前行，不再出现严嵩父子或密室，直接对应“先说说这夏言” |
| 3 | “镇守陕西三边”远处不该有烽烟 | `609_s008` / scene 07 | 删除旧提示中的“远处烽烟升起”，明确禁止烽烟、火光、敌军和战斗 |
| 4 | “来抢东西的”马越过城墙 | `609_s011` / scene 09 | 限定骑兵始终在城墙外侧雪原，禁止穿过、跨越或飞越城墙 |
| 5 | “下令全军出击”没穿战袍、兵少 | `609_s012` / scene 10 | 锁定曾铣深蓝战袍与旧甲，并要求至少三十名穿战袍的明军密集集结 |
| 6 | “西苑见皇帝”没有继续向右跑 | `609_s042` / scene 34 | 删除旧侍从冲突，画面只出现夏言，身体、头和视线持续朝右 |
| 7 | “撒腿就往家跑”视频诡异 | `609_s053` / scene 40 | 改为三分之四背影，限制步态、手部、比例和面部稳定，禁止漂浮、滑行与肢体扭曲 |
| 8 | “夏言必死无疑”应凑近耳朵而非嘴 | `609_s059` / scene 44 | 改为侧后方头肩近景：严嵩露出右耳，严世蕃从后方对准耳廓低语，禁止嘴贴脸或亲吻 |
| 9 | “总算找到了夏言的死穴”脸和手风格变了 | `609_s064` / scene 50 | 锁定五指完整、关节自然与首帧工笔二维风格，禁止写实手、三维手和中途换脸 |
| 10 | “且听下回分解”人和马很奇怪 | `609_s075` / scene 60 | 改为中远景、固定机位、慢步向右；要求四条腿清楚、骑手完整坐姿并禁止穿模变形 |

修复清单与逐段证据：

```text
productions/609_quality_v4/video_A_v4_issue_repair.csv
productions/609_quality_v4/video_api/A_issue_repair_20261207/
productions/609_quality_v4/video_api/A_issue_repair_20261207/_clip_verification.json
productions/609_quality_v4/video_api/A_issue_repair_20261207/_video_pool_audit.json
productions/609_quality_v4/video_api/A_issue_repair_20261207/video_review_decisions_A.json
productions/609_quality_v4/video_api/A_issue_repair_20261207/video_visual_review.json
productions/609_quality_v4/video_api/A_issue_repair_20261207/_semantic_audit.json
```

10 段修复视频全部可解码，时长允许 10% 以内的轻度慢放补齐。A/B/C
分别有 10/4/3 个 API 镜头需要自动重定时，最低重定时因子为 0.94044；
本次没有冻结末帧，也没有把切点移动到下一镜头。

## 视觉复核记录

10 段新视频均通过本地 CLIP 的传统二维工笔风格门禁。语义门禁中 8/10
明确偏向修复目标；`s059` 和 `s075` 属于构图相近导致的低置信度结果，
两段均已针对歧义重做第三版，最终采用更简单的构图：

- `s059`：侧后方头肩，严嵩露出右耳，严嵩与严世蕃不正面对视。
- `s075`：固定机位、中远景、完整全身、慢步向右。

这两段仍建议作为用户最终复看的重点。完整九帧评审图：

```text
productions/609_quality_v4/video_api/A_issue_repair_20261207/video_review_contact_01.jpg
productions/609_quality_v4/video_api/A_issue_repair_20261207/video_review_contact_02.jpg
```

## 时间轴和转场证据

| 版本 | API | 本地 | 帧数 | 边界最大误差 | 移动切点 | 锚定边界 | 重定时镜头 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 75 | 0 | 13806 | 0 | 0 | 16 | 10 |
| B | 42 | 33 | 13806 | 0 | 0 | 16 | 4 |
| C | 25 | 50 | 13806 | 0 | 0 | 16 | 3 |

每版组装报告：

```text
productions/609_quality_v4/assembly_aligned/A/_assembly_report.json
productions/609_quality_v4/assembly_aligned/B/_assembly_report.json
productions/609_quality_v4/assembly_aligned/C/_assembly_report.json
```

## 回退路径

被替换的 10 段原始 A/A_aligned 视频均保存在：

```text
productions/609_quality_v4/video_api/_pre_issue_repair_20261207/
```

旧版成片 `_v4.mp4` 和首轮 `_v4_aligned.mp4` 均未覆盖：

```text
productions/609_quality_v4/final/第609集_夏言的死穴_A_v4_aligned.mp4
productions/609_quality_v4/final/第609集_夏言的死穴_B_v4_aligned.mp4
productions/609_quality_v4/final/第609集_夏言的死穴_C_v4_aligned.mp4
```

## 自动化验证

全量回归：

```text
python -m unittest discover -s tests -q
Ran 485 tests
OK
```

另外通过：

```text
python -m compileall -q scripts tests
git diff --check
```

全片独立解码：

```text
python scripts/validate_final_outputs.py ...
{"ready": true, "versions": {"A": "valid", "B": "valid", "C": "valid"}}
```

## 413 / 400 分类

本轮遇到的：

```text
413 Payload Too Large
The reasoning_content in the thinking mode must be passed back to the API
```

均来自 Codex++ 本地 Responses 代理及上游 `deepseek-flash`
Chat Completions 转换，不是 Muse/New API 视频生成接口错误。会话审计：

```text
tmp/413-session-audit.json
incident_kind: local_model_proxy
risk: critical
```

修复过程没有把截图、base64 或评审大图重新灌入模型上下文；视频和图片均直接
落盘，并通过清单、哈希、JSON 报告和本地帧采样继续。项目视频 API 的实际失败
仅有两次提示词内部冲突和一次 4 KB 损坏下载，均已定位并重跑成功。

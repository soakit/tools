# 621-630 渲染与 QA

## 交付

- 视频：`renders/第621集_胡宗宪上任.mp4` 至 `renders/第630集_戚继光登场.mp4`
- 单集 QA：`reference_381/_621_render_sheet.jpg` 至 `reference_381/_630_render_sheet.jpg`
- 单集媒体报告：`reference_381/_621_media_check.json` 至 `_630_media_check.json`
- 最终 QA 总览：`reference_381/_621_630_final_qa_sheet.jpg`
- 生产报告：`final/_621_630_production_report.json`
- 历史分镜代表帧（仅供追溯，不是发布门槛）：`reference_381/_621_630_storyboard_contact.jpg`

## 固定规格

- 视频：H.264、1920x1080、30 fps、yuv420p
- 音频：AAC、48 kHz、192 kbps
- 编码：CRF 22、`veryfast`
- 字幕：SRT 烧录，底部黑色字幕安全区
- 时长：以最后一拍分镜的 `end_sec` 为准，允许误差 0.2 秒

## 场景分类修正

海港场景不再用单字 `海` 匹配，改为 `海战`、`海上`、`海港`、`海岛`、`水军`、`舰队` 等明确场景词，避免“徐海”人名被误判。宫廷场景移除泛化单字 `官`，保留皇帝、朝廷、宫殿、圣旨等明确词。

重新生成分镜后共 181 拍，覆盖 4923.12 秒。所有 CSV 均保持统一表头：

```csv
start_sec,end_sec,asset,scene,note
```

## 重建命令

```powershell
py -3 scripts\build_continued_storyboards.py --write
py -3 scripts\batch_render_qa.py --from 621 --to 630
py -3 scripts\build_continuation_report.py --strict
```

## 验收口径

- 10 集视频均存在且时长误差在 0.2 秒以内。
- 每集包含 H.264 1080p 视频流、AAC 48 kHz 音频流和 30 fps。
- 每集均生成六帧渲染抽检图。
- 181 条分镜逻辑 `asset` ID 均唯一且带正确集数前缀；不依赖已废弃的几何分镜 JPEG。
- 37 张角色定型头像无缺失，新增角色不声明为历史画像复原。
- 最终报告仅在视频、媒体检查、QA 图、角色拼版和分镜拼版全部通过时进入 `release_ready`。

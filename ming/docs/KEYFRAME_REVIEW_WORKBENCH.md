# 关键帧审片定稿工作台

本工具用于按剧集和分镜场景审阅关键帧候选，并把人工选中的结果复制归档。默认范围为
610–620 集，可通过命令行参数扩展。

## 启动

```powershell
py -3 scripts\keyframe_review_app.py --port 8766
```

浏览器访问：

```text
http://127.0.0.1:8766/
```

服务仅监听 `127.0.0.1`。参考页使用 8765，本工作台默认使用 8766，两者可以同时运行。

## 筛选与选择

- 左侧可输入起止剧集、点击单集快捷按钮、检索场景文本或按状态筛选。
- 点击关键帧画面即把它加入当前场景草稿；底部会显示待定稿数量。
- 点击画面右上角放大镜可查看原图、尺寸、来源、场景时长与 SHA-256。
- 放大视图中可用左右方向键切换候选，按 `Enter` 选入草稿，按 `Esc` 关闭。
- 首屏筛选、检索与草稿保存在浏览器本地存储中，刷新页面不会丢失。

## 自动发现规则

工作台优先读取：

```text
productions/<episode>_keyframes_v5/keyframes/
productions/<episode>_keyframes_v5/keyframes/candidates*/
```

关键帧文件名需要能让程序识别场景编号，例如：

```text
01_殿前对峙.png
01_殿前对峙__c02.png
611_001_殿前对峙__pickA.png
```

多集共用目录中的文件名建议包含三位剧集号。无法关联的文件会显示在页面警告中，但不会影响其他场景。

还可以为临时目录追加扫描路径：

```powershell
py -3 scripts\keyframe_review_app.py `
  --port 8766 `
  --candidate-dir path\to\candidate-folder
```

## 定稿输出

点击“定稿此场”或底部“批量提交定稿”后，工作台会：

1. 检查候选确实属于所提交的场景。
2. 阻止同一 SHA-256 被定稿到两个场景。
3. 把选中图复制到 `review/keyframe_review/finalized/第XXX集/`。
4. 覆盖旧归档前先备份到 `review/keyframe_review/finalized/_superseded/`。
5. 写入哈希绑定的 `selected_keyframes.json` 和总台账。

主要记录：

```text
review/keyframe_review/state/finalizations.json
review/keyframe_review/finalized/keyframe_selection_summary.json
review/keyframe_review/finalized/第XXX集/selected_keyframes.json
```

定稿操作不会修改原始候选图或生产清单。

## 验证

```powershell
py -3 -m unittest tests.test_keyframe_review_app -v
node --test tests/test_keyframe_review_ui.mjs
node --check review\keyframe_review\app.mjs
node --check review\keyframe_review\core.mjs
```

浏览器联调需要确认：

- 610–620 集计数正确显示为 11 集、247 个场景。
- 单集筛选与场景检索结果正确。
- 选图后底部待定稿数量增加，刷新后草稿仍存在。
- 放大弹窗可以打开、切换并关闭。
- 390 像素宽度下筛选抽屉可用，页面没有横向溢出。

## 注意事项

- 首次扫描需要对关键帧计算尺寸与 SHA-256，247 张图约需数十秒；之后使用
  `review/keyframe_review/.cache/candidate_index.json`，正常刷新约 0.2 秒。
- 新增或替换候选图后点击左侧“刷新”，文件修改时间和大小变化会自动触发重新索引。
- 只有用户点击定稿按钮才会写入正式选择记录；单纯浏览和选草稿不会修改服务端台账。

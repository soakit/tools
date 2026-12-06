# 人物图资产库

本文件只记录编排项目如何消费外部人物库。人物职责、资产所有权和变更流程的权威定义位于：

```text
D:\workspace\ming-dynasty-portrait\docs\PROJECT_RESPONSIBILITIES.md
D:\workspace\ming-dynasty-portrait\docs\TOOLS_CHARACTER_MIGRATION_20261206.md
```

编排项目只能消费人物库中的定稿。定稿必须同时具有明确批准记录、稳定角色/阶段标识
和匹配的 SHA-256；缺失或校验失败必须失败关闭，禁止回退到本项目中的旧副本、候选图、
中间产物、备份或隔离文件。

## 权威位置

人物图的权威目录是：

```text
D:\workspace\ming-dynasty-portrait
```

本仓库不保存可用于生产的人物定稿副本。历史文档和清单中的 `assets/...`、
`character_refs/...` 路径表示逻辑资源键，读取时按以下顺序解析：

1. 从外部人物图库解析相同相对路径；
2. 校验审批记录和 SHA-256；
3. 任一校验失败即停止，不回退到本项目中的同名文件。

如果需要移动外部库，设置环境变量：

```powershell
$env:MING_DYNASTY_PORTRAIT_ROOT = 'E:\path\to\ming-dynasty-portrait'
```

解析实现位于 `scripts/portrait_assets.py`。人物清单、全身图、身份 QA、身份重建、
故事板、参考图表和 609 v2/v4 管线都已接入该解析规则。

## 2026-12-06 职责迁移

人物资料、人物专用代码与测试、人物文档和人物生成成果已迁出本仓：

- 人物参考、manifest、模型和正式资产路径现在只由外部人物库提供；
- 本仓保留 `scripts/portrait_assets.py` 作为路径适配器；
- 纯人物模块通过 `scripts/_character_library_bridge.py` 直接加载人物库实现；
- 依赖动画生成或路径适配的桥接脚本/测试保留在本仓，但通过人物库加载人物实现；
- 非定稿历史资产保存在人物库
  `generated/migration_from_tools/`，不得进入编排；
- 冲突版本保存在
  `D:\workspace\ming-dynasty-portrait_quarantine\20261206_tools_character_migration`。

迁移共处理 995 个初始文件/版本：814 个唯一版本归入人物库或迁移归档，
134 个同哈希副本和 47 个冲突版本进入隔离区；另有 26 个测试后重新生成的人物身份
中间文件移入人物库迁移归档。

迁移后验证：人物库 304 项测试通过，本仓 378 项测试通过。

## 2026-12-06 去重清理

按 SHA-256 全文件内容比对，共从本项目移出 1,160 个外部库已有文件，总计
617.18 MB。首轮移出 1,088 个：

| 项目目录 | 文件数 |
| --- | ---: |
| `assets` | 243 |
| `character_refs` | 730 |
| `productions` | 108 |
| `tmp` | 7 |

备份保留原相对路径：

```text
D:\workspace\ming-dynasty-portrait_quarantine\20261206_project_exact_duplicate_cleanup
```

首轮逐文件记录位于该目录。随后外部库继续新增内容，增量扫描又隔离了 71 个文件
（43.96 MB），记录位于：

```text
D:\workspace\ming-dynasty-portrait_quarantine\20261206_project_exact_duplicate_cleanup_pass2
```

旧版 v4 身份构建曾再复制 1 张张璁画像；该复制入口已改为直接读取外部权威画像，
测试中再次出现的副本也已单独隔离到：

```text
D:\workspace\ming-dynasty-portrait_quarantine\20261206_project_exact_duplicate_cleanup_recreated
```

逐文件记录包括：

- `manifest.csv`：项目路径、隔离路径、SHA-256 和外部库对应文件；
- `manifest_before_move.csv`：移动前快照；
- `manifest.json`：机器可读汇总。

清理后复核结果：

- 隔离区文件存在：1,160 / 1,160；
- 隔离区 SHA-256 一致：1,160 / 1,160；
- 项目源位置残留：0；
- 项目与外部库剩余内容完全重复：0；
- `python -m unittest discover -s tests`：570 项全部通过。

# 610 集 ainc 优化候选 V7

V7 在 V6 基础上优化人物与场景一致性：

- 图1：本场 `c01` 关键帧定稿，锁定整体构图和人物关系。
- 图2：本场 `c02` 优选定稿，锁定清晰五官、胡须、年龄和服饰。
- 图3：本场角色头像对照板，按角色顺序锁定解剖级身份特征。
- 提示词直接合并 `scene_contracts.json` 的正式场景描述。

每场生成三张：

- `c04 faithful-final`：定稿保真。
- `c05 relationship-close`：人物关系与表情强化。
- `c06 scene-rich`：更丰富的环境和空间层次。

```powershell
py -3 -m scripts.build_610_ainc_candidates_v7 plan
py -3 -m scripts.build_610_ainc_candidates_v7 install
py -3 -m scripts.build_610_ainc_candidates_v7 audit
py -3 -m scripts.build_610_ainc_candidates_v7 identity-audit
py -3 -m scripts.build_610_ainc_candidates_v7 select-best
py -3 -m scripts.build_610_ainc_candidates_v7 audit
py -3 -m scripts.build_610_ainc_candidates_v7 identity-audit
```

## 2026-12-10 实际结果

- 首场对照中，定稿版人脸均值从 V6 的 0.480 提升到 0.537。
- 完整生成 18 场 × 3 张，共 54 张优化候选。
- V6 与 V7 逐位置择优：30 张保留 V6 版本，24 张采用 V7 版本。
- 最终 54 张全部 `1920x1080`，技术失败 0、精确重复 0、每场少于三张 0。
- 人脸平均余弦由 V6 的 0.5607 提升到 0.5805，中位数 0.5792。
- 29 张达到严格自动阈值，25 张保留人工目审；不冒充全部通过。
- V6 候选目录和旧审核文件已删除；工作台现在每场显示旧 `c01-c03`
  与优化 `c04-c06`，共 6 张，全集 108 张。

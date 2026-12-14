# 大胆关键帧候选规范（画风锁死，构图放开）

## 结论

候选图反复“微调原图”，根源是生成合同错了：旧 style-lock v1 把每场自己的
关键帧喂作图1并要求“同构图 redraw”，四个变体方向文案逐字相同，候选池还由
本地锐化滤镜物化。结果必然是近重复微调。618 集还有第二重错误：02-33 的定稿
关键帧整体漂到明亮平涂，与 01 的暗调工笔样张不是同一种画风，按场锚定等于把
错误画风锁死。

现行规范（v3，`scripts/build_bold_keyframe_candidates.py`）：

1. 每集定一张人工确认的正确效果图为全集风格样张（默认第 01 镜）。每场候选的
   图1固定为该样张，只锁绘制语言：工笔线条、矿物色平涂、纸本设色、成人比例、
   饱和度带、线条密度、明暗对比。样张的人物、场景、站位、构图禁止复制。
2. 身份参考图只锁“是谁”。没有任何参考图锁构图。
3. 每场四个变体必须是四种真实不同的机位/调度：特写对峙（c11）、大景别环境
   叙事（c12）、侧面双人对峙（c13）、象征性场面调度（c14），方向文案互不相同，
   且明说与定稿关键帧的构图差异。
4. 画风漂移的场次整段重生成（如 618 的 02-33），不得用漂移帧作自身风格锚点。
5. 身份锚卫生：角色若只有与样张面孔冲突的旧版（非定稿）头图（如严嵩晚年定稿
   缺失、旧图为中年黑须），头图与全身图一并省略（同为错误年龄面孔），提示词以文字明示定稿外形与服饰（如瘦长脸、稀疏灰须、高黑金帽、深色圆领袍），身份标签按实际发送的参考图逐一对齐，锚点来源写入清单 `identity_sources_json` / `anchor_note`。禁止伪造
   定稿资产或审批来绕过模型拒答。
6. 内容安全描述：尸首、血、残肢等词在提示前剥离（`618` 的 26/32 镜有专门的
   安全改写），叙事靠姿态、道具、光影与负空间表达。模型返回“请选 A1/A2/A3”
   类文本拒答视为提示缺陷，修正描述后重跑，不当作可重试噪声。
7. 禁止本地滤镜物化候选；候选必须真实 AI 生成。续跑同一 `generate` 命令，已
   成功且提示哈希未变的行跳过，改提示只重跑受影响行。

## 安装门槛

- 1920×1080、可解码、SHA-256 唯一；
- 与样张饱和度差 ≤ 0.13、边缘密度比 0.40–2.40（亮度只作软提示）；
- 场内两两 dhash ≥ 8，与定稿关键帧 dhash ≥ 12（防同构图微调）；
- 只有 `style_locked` 行进入 `candidates_bold_v1/` 并成为评审台首选池；
  缺陷旧池保留文件、由 `candidate_policy.json` 隐藏，不删除。

## 运行

```powershell
py -3 -m scripts.build_bold_keyframe_candidates plan --episodes 618 --scenes 02-33
py -3 -m scripts.build_bold_keyframe_candidates generate --episodes 618 --scenes 02-33 --workers 3
py -3 -m scripts.build_bold_keyframe_candidates audit
py -3 -m scripts.build_bold_keyframe_candidates install
```

## 测试

```powershell
py -3 -m unittest tests.test_build_bold_keyframe_candidates -v
```

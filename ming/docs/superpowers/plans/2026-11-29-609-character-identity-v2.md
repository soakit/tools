# 第609集角色身份一致性 v2 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 实现并执行只交付 C 版的第609集身份一致性 v2 管线，先生成 60 张经身份 QA 批准的关键帧，再生成 25 个 API 动作镜头并与 50 个本地运镜镜头组装成严格覆盖 460.18 秒的最终视频。

**Architecture:** 以 8 个 canonical identity 为唯一人物事实源，用固定的 YuNet/SFace ONNX 模型建立身份基线。60 个场景使用显式 cast 和本地合成的参考板生成关键帧，只有完整通过结构 QA 与身份 QA 的 `approved_keyframes.json` 才能进入视频预检。C 版仅提交 25 个动作、冲突或转折镜头，视频下载后再做首中尾身份采样，最后复用原 WAV/SRT 组装并执行 C-only 硬性验收。

**Tech Stack:** Python 3.14, `unittest`, Pillow, NumPy, ONNX Runtime 1.26.0, `urllib`, imageio-ffmpeg/FFmpeg, CSV/JSON, PowerShell.

**Spec:** `docs/superpowers/specs/2026-11-29-609-character-identity-v2-design.md`

## Global Constraints

- v2 只交付 C 版：75 个时间轴镜头中，25 个 API 镜头、50 个本地运镜镜头。
- 时间轴固定覆盖 460.18 秒；30fps 编码为 13806 帧，容器时长误差不得超过 0.05 秒。
- 输出必须是 1920x1080、30fps、H.264/AAC，视频完整解码无错误。
- 画面资产固定为 60 张独立关键帧，禁止用轻微缩放副本冒充不同场景。
- 首轮只生成场景 18、45、58 三张 pilot；任一 pilot 失败必须停止批量。
- 场景 18 锁定曾铣单人；场景 45 锁定严世蕃和陆炳；场景 58 锁定严嵩、严世蕃、陆炳和仇鸾。
- 8 个 canonical identity 固定为 `yan_song`、`yan_shifan`、`lu_bing`、`xia_yan`、`zeng_xian`、`jiajing`、`chou_luan`、`zhang_cong`。
- 前七人的 canonical 身份锚点是现有 `assets/character_heads/{role}_{stage}.png` 风格化头像；只有严嵩另有 `character_refs/yan_song_portrait.jpg` 历史画像来源。
- 张璁原图固定为 350x467、30996 bytes、SHA-256 `8dfb2394d27cd658446cc77e8a6bb98ca163bb6102bf0774e9778746504ddc5a`。
- 图片 API 的参考图字段固定为裸 base64 字符串 `ref_b64`，不得带 `data:` URL 前缀。
- 参考图最长边压缩到 1536 的 JPEG；HTTP payload 中的 base64 字符数不得超过 8 MiB。
- 任何图片、截图、base64、data URL 或图片预览都不得进入大模型会话、仓库日志、状态文件或异常文本。
- `TELEAPI_VIDEO_SESSION` 只允许通过进程环境变量注入，不得读取 `.env.video.local`，不得写入仓库、状态或日志。
- 视频阶段最多并发 2 个任务，每 60 秒轮询一次，新任务提交间隔至少 15 秒。
- 视频状态必须在提交意图、任务 ID、状态变化、下载、身份 QA 和失败时原子落盘。
- 任何关键帧身份 QA 为 `review_required` 或 `rejected` 时，不得提交视频。
- 模型文件只放在被 `.gitignore` 覆盖的 `tmp/identity_models/`，不得提交二进制。
- YuNet 固定为 `face_detection_yunet_2023mar.onnx`，232589 bytes，SHA-256 `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`，MIT。
- SFace 固定为 `face_recognition_sface_2021dec.onnx`，38696353 bytes，SHA-256 `0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79`，Apache-2.0。
- 不得降低身份阈值、静默替换模型或把外部服务失败改成其他本地质检规则。
- `productions/609_quality_v1` 不得修改；其 A/B/C SHA-256 分别为 `b1d12cb62c8b95c9063c760cb9edd8a7a0b89b0f31c4e66f7982a794e9ada31b`、`22c04d50b4073e19caaccabd5f26db30105fba2e9942c04241605f8386ca5723`、`ed36e46a3d03180837a663db39164b9b250983af5ba16f1c0915d0132649c10d`。
- 生产产物只写入 `productions/609_quality_v2`，该目录已被 `.gitignore` 覆盖。
- 工作树已有用户和其他任务修改；每个提交只暂存该任务明确列出的文件，禁止 `git add -A`。
- 所有自动化测试使用 `py -m unittest ... -v`。

---

## File Structure

**图片与视频协议**

- Modify: `scripts/generate_images.py`: manifest 相对参考图、裸 base64、幂等状态、脱敏日志。
- Modify: `tests/test_generate_images.py`: 协议、哈希复用、替换状态与脱敏测试。
- Modify: `scripts/generate_videos.py`: 环境变量 cookie、批准清单门禁、提交间隔、身份状态恢复、视频身份 QA 接线。
- Modify: `tests/test_generate_videos.py`: cookie、频率、幂等、恢复、门禁和重试测试。

**人物与场景事实源**

- Modify: `character_refs/_character_bible.json`: 增加张璁。
- Modify: `character_refs/_wikimedia_manifest.json`: 增加张璁来源、许可与固定哈希。
- Create: `character_refs/zhang_cong_portrait.jpg`: 固定公有领域原图，不进入会话。
- Modify: `ai_manifests/character_reference_heads.csv`: 增加张璁风格化头像生成项。
- Create: `scripts/build_609_quality_v2.py`: v2 cast、参考板、关键帧 manifest、pilot、C manifest、生产报告。
- Create: `tests/test_build_609_quality_v2.py`: 60 场景、8 身份、参考组合、pilot、C-only 合同测试。

**身份 QA**

- Create: `scripts/identity_qa.py`: 模型校验、YuNet 检测、SFace embedding、canonical baseline、场景/视频身份评估。
- Create: `tests/test_identity_qa.py`: 确定性预处理、解码、匹配、阈值、模型校验测试。
- Modify: `scripts/keyframe_qa.py`: 结构 QA 与身份 QA 合并、批准清单、人工复核账本。
- Modify: `tests/test_keyframe_qa.py`: required/partial/hidden、额外人物、哈希失效和批准门禁测试。

**组装与验收**

- Modify: `scripts/assemble_video.py`: v2 自定义 manifest、批准关键帧与视频身份报告门禁、C-only 入口。
- Modify: `tests/test_assemble_video.py`: v2 25/50 计划及门禁测试。
- Modify: `scripts/validate_final_outputs.py`: 任意版本集合、13806 帧和 0.05 秒容差。
- Modify: `tests/test_validate_final_outputs.py`: C-only 与帧数验收测试。
- Modify: `scripts/sync_production_progress.py`: v2 C-only 进度语义。
- Modify: `tests/test_sync_production_progress.py`: v2 进度测试。

**文档与运行产物**

- Create: `docs/609_QUALITY_VIDEO_PIPELINE_V2.md`: 实际运行、恢复和人工复核手册。
- Runtime only: `productions/609_quality_v2/identity/`
- Runtime only: `productions/609_quality_v2/references/`
- Runtime only: `productions/609_quality_v2/keyframes/`
- Runtime only: `productions/609_quality_v2/video_api/C/`
- Runtime only: `productions/609_quality_v2/assembly/C/`
- Runtime only: `productions/609_quality_v2/final/`
- Runtime only: `productions/609_quality_v2/PROGRESS.json`
- Runtime only: `productions/609_quality_v2/PROGRESS.md`

---

### Task 1: 图片参考协议与幂等生成

**Files:**
- Modify: `scripts/generate_images.py:70-182`
- Modify: `scripts/generate_images.py:282-477`
- Modify: `tests/test_generate_images.py`

**Interfaces:**
- Consumes: Pillow `Image`、现有 `save_generation()`、现有 JSONL 状态文件。
- Produces: `prepare_reference_base64(path: Path, *, max_b64_chars: int = MAX_REFERENCE_B64_CHARS) -> tuple[str, dict[str, Any]]`
- Produces: `GenerationTask(..., ref_image: Path | None = None)`
- Produces: `image_task_identity(task: GenerationTask) -> dict[str, str]`
- Produces: `_latest_generation_log(state_file: Path) -> dict[str, dict[str, Any]]`
- Produces: `_can_reuse_image(task: GenerationTask, logged: dict[str, Any] | None) -> bool`
- Produces: `_redact_generation_diagnostic(value: str) -> str`
- Produces: `_success_entry(task: GenerationTask, width: int, height: int, attempts: int, reference_metadata: dict[str, Any] | None = None) -> dict[str, Any]`
- Produces payload keys: `model`, `prompt`, `size`, optional `negative_prompt`, optional `ref_b64`.

- [ ] **Step 1: 写参考路径、裸 base64 与脱敏失败测试**

以下方法加入已有 `GenerateImageTests` 类：

```python
def test_manifest_resolves_reference_relative_to_manifest(self) -> None:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        references = root / "references"
        references.mkdir()
        (references / "head.png").write_bytes(png_bytes())
        manifest = root / "keyframes.csv"
        manifest.write_text(
            "name,prompt,size,ref_image\n"
            "scene_18,prompt,1920*1080,references/head.png\n",
            encoding="utf-8-sig",
        )
        task = image_module.load_tasks(manifest, root / "generated")[0]
        self.assertEqual(task.ref_image, references / "head.png")


def test_request_payload_uses_bare_base64_without_data_url(self) -> None:
    sample_b64 = base64.b64encode(b"reference-test").decode("ascii")
    response = MemoryResponse(
        json.dumps({"data": [{"b64_json": base64.b64encode(png_bytes()).decode("ascii")}]}).encode()
    )
    with mock.patch.object(image_module, "_api_key", return_value="test-key"), mock.patch.object(
        image_module.urllib.request, "urlopen", return_value=response
    ) as urlopen:
        image_module._request_result(
            "prompt",
            "1920*1080",
            1,
            negative_prompt="",
            ref_b64=sample_b64,
        )
    payload = json.loads(urlopen.call_args.args[0].data.decode("utf-8"))
    self.assertEqual(payload["ref_b64"], sample_b64)
    self.assertNotIn("data:", payload["ref_b64"])
    self.assertNotIn(",", sample_b64)


def test_reference_hash_or_prompt_change_disables_reuse(self) -> None:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        reference = root / "reference.png"
        reference.write_bytes(png_bytes())
        output = root / "scene.png"
        output.write_bytes(png_bytes())
        task = image_module.GenerationTask(
            "scene",
            "prompt",
            "1920*1080",
            output,
            negative_prompt="negative",
            ref_image=reference,
        )
        logged = {
            "status": "success",
            **image_module.image_task_identity(task),
            "width": 384,
            "height": 216,
        }
        self.assertTrue(image_module._can_reuse_image(task, logged))
        reference.write_bytes(png_bytes((320, 320)))
        self.assertFalse(image_module._can_reuse_image(task, logged))
        task = image_module.GenerationTask(
            "scene",
            "changed prompt",
            "1920*1080",
            output,
            negative_prompt="negative",
            ref_image=reference,
        )
        self.assertFalse(image_module._can_reuse_image(task, logged))


def test_state_log_never_contains_reference_base64_or_data_url(self) -> None:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        output = root / "image.png"
        output.write_bytes(png_bytes())
        reference = root / "reference.png"
        reference.write_bytes(png_bytes())
        task = image_module.GenerationTask(
            "scene",
            "prompt",
            "1920*1080",
            output,
            ref_image=reference,
        )
        entry = image_module._success_entry(task, 384, 216, 1)
        serialized = json.dumps(entry)
        self.assertNotIn("ref_b64", serialized)
        self.assertNotIn("data:image", serialized)
        self.assertEqual(len(entry["reference_sha256"]), 64)


def test_generation_error_redacts_reference_payload(self) -> None:
    payload = base64.b64encode(b"reference-test" * 64).decode("ascii")
    message = f'HTTP 400 {{"ref_b64":"{payload}"}}'
    redacted = image_module._redact_generation_diagnostic(message)
    self.assertNotIn(payload, redacted)
    self.assertIn("[REDACTED]", redacted)
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `py -m unittest tests.test_generate_images.GenerateImageTests.test_manifest_resolves_reference_relative_to_manifest tests.test_generate_images.GenerateImageTests.test_request_payload_uses_bare_base64_without_data_url tests.test_generate_images.GenerateImageTests.test_reference_hash_or_prompt_change_disables_reuse tests.test_generate_images.GenerateImageTests.test_state_log_never_contains_reference_base64_or_data_url tests.test_generate_images.GenerateImageTests.test_generation_error_redacts_reference_payload -v`

Expected: FAIL，提示 `ref_image`、`_request_result.ref_b64`、`image_task_identity` 或 `_can_reuse_image` 尚不存在。

- [ ] **Step 3: 实现参考图压缩、裸 base64、任务身份和状态读取**

```python
MAX_REFERENCE_B64_CHARS = 8 * 1024 * 1024
REFERENCE_MAX_EDGE = 1536


@dataclass(frozen=True)
class GenerationTask:
    name: str
    prompt: str
    size: str
    output: Path
    negative_prompt: str = ""
    ref_image: Path | None = None


def prepare_reference_base64(
    path: Path,
    *,
    max_b64_chars: int = MAX_REFERENCE_B64_CHARS,
) -> tuple[str, dict[str, Any]]:
    if not path.is_file():
        raise GenerationError(f"missing reference image: {path}", retryable=False)
    with Image.open(path) as source:
        source.load()
        image = ImageOps.exif_transpose(source)
        if image.mode != "RGB":
            image = image.convert("RGB")
        original_size = image.size
        image.thumbnail((REFERENCE_MAX_EDGE, REFERENCE_MAX_EDGE), Image.Resampling.LANCZOS)
        for edge_limit in (1536, 1280, 1024, 768):
            if max(image.size) > edge_limit:
                image.thumbnail((edge_limit, edge_limit), Image.Resampling.LANCZOS)
            for quality in (88, 82, 75, 68, 60):
                buffer = io.BytesIO()
                image.save(buffer, format="JPEG", quality=quality, optimize=True)
                encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
                if len(encoded) <= max_b64_chars:
                    return encoded, {
                        "original_width": original_size[0],
                        "original_height": original_size[1],
                        "width": image.width,
                        "height": image.height,
                        "jpeg_bytes": len(buffer.getvalue()),
                        "base64_chars": len(encoded),
                        "quality": quality,
                        "compressed_sha256": hashlib.sha256(buffer.getvalue()).hexdigest(),
                    }
    raise GenerationError(
        f"reference base64 exceeds the 8 MiB limit after compression: {len(encoded)} characters",
        retryable=False,
    )


def image_task_identity(task: GenerationTask) -> dict[str, str]:
    reference_sha256 = (
        hashlib.sha256(task.ref_image.read_bytes()).hexdigest()
        if task.ref_image and task.ref_image.is_file()
        else ""
    )
    return {
        "prompt_sha256": hashlib.sha256(task.prompt.encode("utf-8")).hexdigest(),
        "negative_prompt_sha256": hashlib.sha256(
            task.negative_prompt.encode("utf-8")
        ).hexdigest(),
        "size": task.size,
        "reference_sha256": reference_sha256,
    }


def _redact_generation_diagnostic(value: str) -> str:
    value = re.sub(
        r'(?i)(ref_b64\s*[=:]\s*")[^"]*',
        r"\1[REDACTED]",
        value,
    )
    value = re.sub(
        r"(?i)[a-z][a-z0-9+.-]*:[^\s\"']*;base64,[A-Za-z0-9+/=]+",
        "[REDACTED_EMBEDDED_IMAGE]",
        value,
    )
    value = re.sub(
        r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{256,}={0,2}(?![A-Za-z0-9+/=])",
        "[REDACTED]",
        value,
    )
    return value[:1000]
```

`_request_result()` 只在 `ref_b64` 非空时加入 `payload["ref_b64"]`。`generate_image()` 在首次请求前调用一次 `prepare_reference_base64()`，把编码和 metadata 放到返回值的 `_generation.reference`，后续重试复用同一编码。`load_tasks()` 把非空相对 `ref_image` 解析为 `manifest.parent / ref_image`，空值保持 `None`。

在 `scripts/generate_images.py` 顶部增加 `ImageOps` 导入，并给直接生成 CLI 增加 `--ref-image PATH`；manifest 路径和直接 CLI 路径必须共用同一编码与幂等逻辑。

实现 `_latest_generation_log()` 时只保留每个 name 的最后一条 JSONL；`_can_reuse_image()` 必须同时比较 `status in {"success", "replaced"}`、`prompt_sha256`、`negative_prompt_sha256`、`size`、`reference_sha256`、当前输出可解码且尺寸有效。状态不匹配时不得跳过。

- [ ] **Step 4: 实现 `success`、`skipped`、`replaced`、`failed` 状态**

`run_batch()` 只有在 `_can_reuse_image()` 为真时才写 `skipped`；`skipped` 记录也必须带 `image_task_identity(task)`，不能只是裸路径。已有文件无效、来源哈希变化、prompt 变化或 `overwrite=True` 时重新生成；成功覆盖已有文件写 `replaced`，新建文件写 `success`。`_success_entry()` 接收 `result["_generation"].get("reference")` 并把以下内容写进 JSONL：

```python
{
    **image_task_identity(task),
    "reference": reference_metadata,
}
```

失败记录只写路径、哈希和经 `_redact_generation_diagnostic()` 处理的错误，不得写 `ref_b64`、`data:image`、Authorization 或 API key。`_error_body()`、重试打印和异常文本都必须先经过该函数；无法安全识别的超长编码按 base64 处理并截断到 1000 字符。

- [ ] **Step 5: 运行图片模块全量测试**

Run: `py -m unittest tests.test_generate_images -v`

Expected: PASS，原有图片生成、下载、normalize、dry-run 和 validate-only 测试全部保持通过。

- [ ] **Step 6: 提交图片协议**

```powershell
git add scripts/generate_images.py tests/test_generate_images.py
git commit -m "feat: add identity references to image generation"
```

---

### Task 2: 张璁全局身份来源

**Files:**
- Modify: `character_refs/_character_bible.json`
- Modify: `character_refs/_wikimedia_manifest.json`
- Create: `character_refs/zhang_cong_portrait.jpg`
- Modify: `ai_manifests/character_reference_heads.csv`
- Create: `tests/test_build_609_quality_v2.py`

**Interfaces:**
- Consumes: Wikimedia Commons `File:Zhang_Cong_(cropped).jpg`。
- Produces: 全局角色键 `roles.zhang_cong`。
- Produces: Wikimedia manifest 项 `role=zhang_cong`，含来源页、原图 URL、许可、尺寸、字节数和 SHA-256。
- Produces: 头像 manifest 项 `zhang_cong_elder`，引用 `character_refs/zhang_cong_portrait.jpg`。

- [ ] **Step 1: 写固定来源和全局角色失败测试**

```python
import json
import unittest
from pathlib import Path

from PIL import Image


class Build609QualityV2Tests(unittest.TestCase):
    def test_zhang_cong_global_source_is_pinned(self) -> None:
        root = Path(".")
        bible = json.loads(
            (root / "character_refs/_character_bible.json").read_text(encoding="utf-8")
        )
        wikimedia = json.loads(
            (root / "character_refs/_wikimedia_manifest.json").read_text(encoding="utf-8")
        )
        role = bible["roles"]["zhang_cong"]
        self.assertEqual(role["first_episode"], 609)
        self.assertEqual(role["reference_file"], "character_refs/zhang_cong_portrait.jpg")
        self.assertIn("elder", role["stages"])
        item = next(entry for entry in wikimedia if entry["role"] == "zhang_cong")
        self.assertEqual(item["license"], "Public domain via Wikimedia Commons")
        self.assertEqual(item["width"], 350)
        self.assertEqual(item["height"], 467)
        self.assertEqual(item["bytes"], 30996)
        self.assertEqual(
            item["sha256"],
            "8dfb2394d27cd658446cc77e8a6bb98ca163bb6102bf0774e9778746504ddc5a",
        )
        with Image.open(root / role["reference_file"]) as portrait:
            self.assertEqual(portrait.size, (350, 467))
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `py -m unittest tests.test_build_609_quality_v2.Build609QualityV2Tests.test_zhang_cong_global_source_is_pinned -v`

Expected: FAIL，提示 `zhang_cong` 或原图不存在。

- [ ] **Step 3: 下载并校验固定原图**

```powershell
curl.exe -L --fail --silent --show-error `
  "https://upload.wikimedia.org/wikipedia/commons/f/fb/Zhang_Cong_%28cropped%29.jpg" `
  -o "character_refs/zhang_cong_portrait.jpg"
py -c "from pathlib import Path; import hashlib; p=Path('character_refs/zhang_cong_portrait.jpg'); assert p.stat().st_size==30996; assert hashlib.sha256(p.read_bytes()).hexdigest()=='8dfb2394d27cd658446cc77e8a6bb98ca163bb6102bf0774e9778746504ddc5a'; print(p.stat().st_size)"
```

Expected: 输出 `30996`，不打印图片内容。

- [ ] **Step 4: 扩充角色圣经和 Wikimedia manifest**

`zhang_cong` 的角色条目使用以下固定事实：

```json
{
  "display_name": "张璁",
  "first_episode": 609,
  "reference_status": "confirmed portrait",
  "reference_file": "character_refs/zhang_cong_portrait.jpg",
  "reference_url": "https://upload.wikimedia.org/wikipedia/commons/f/fb/Zhang_Cong_%28cropped%29.jpg",
  "identity_dna": "清瘦长脸，高额，细直眉，窄长眼，鼻梁挺直，薄唇，神情严峻而克制",
  "costume": "黑色明代纱帽，深青或暗红官袍，简素圆领，腰间窄革带",
  "archetype": "以礼法压人的资深阁臣，冷静强势",
  "stages": {
    "elder": {
      "label": "老年",
      "age": "late 60s",
      "prompt": "late 60s, sparse grey moustache and narrow grey beard, austere senior minister"
    }
  }
}
```

Wikimedia manifest 条目增加：

```json
{
  "role": "zhang_cong",
  "title": "zhang_cong historical portrait",
  "description_url": "https://commons.wikimedia.org/wiki/File:Zhang_Cong_(cropped).jpg",
  "image_url": "https://upload.wikimedia.org/wikipedia/commons/f/fb/Zhang_Cong_%28cropped%29.jpg",
  "license": "Public domain via Wikimedia Commons",
  "local_file": "character_refs/zhang_cong_portrait.jpg",
  "width": 350,
  "height": 467,
  "bytes": 30996,
  "sha256": "8dfb2394d27cd658446cc77e8a6bb98ca163bb6102bf0774e9778746504ddc5a"
}
```

在 `ai_manifests/character_reference_heads.csv` 增加 `zhang_cong_elder` 行，并把表头扩展为 `name,prompt,size,negative_prompt,ref_image`；其他行的 `ref_image` 留空，`zhang_cong_elder` 的值为 `character_refs/zhang_cong_portrait.jpg`。Prompt 必须明确 `reference only, preserve facial anatomy`，禁止复制原画纸张、文字、印章和构图。生成目标为 `assets/character_heads/zhang_cong_elder.png`，该生成图不入库。

- [ ] **Step 5: 运行来源测试**

Run: `py -m unittest tests.test_build_609_quality_v2.Build609QualityV2Tests.test_zhang_cong_global_source_is_pinned -v`

Expected: PASS。

- [ ] **Step 6: 提交全局身份来源**

```powershell
git add character_refs/_character_bible.json character_refs/_wikimedia_manifest.json character_refs/zhang_cong_portrait.jpg ai_manifests/character_reference_heads.csv tests/test_build_609_quality_v2.py
git commit -m "data: add pinned Zhang Cong identity source"
```

---

### Task 3: v2 显式 cast、参考板、60 场景与 pilot manifest

**Files:**
- Create: `scripts/build_609_quality_v2.py`
- Modify: `tests/test_build_609_quality_v2.py`

**Interfaces:**
- Consumes: `scripts.build_609_quality.SCENES`, `SEGMENT_SCENES`, `PRIORITY_C`, `STYLE_NEGATIVE`, `build_shot_plan()`, `requested_api_duration()`.
- Produces: `PRODUCTION_ROOT: Path`
- Produces: `ROLE_STAGE: dict[str, str]`
- Produces: `SceneCast(members: tuple[CastMember, ...], identity_visibility: str, allowed_extra_people: str)`
- Produces: `CAST_BY_SCENE: dict[str, SceneCast]`，必须恰好包含 `01` 到 `60`。
- Produces: `PILOT_SCENES: tuple[str, str, str] == ("18", "45", "58")`
- Produces: `scene_reference_members(scene_id: str) -> tuple[str, ...]`
- Produces: `build_reference_sheets(identity_manifest: Path, output_dir: Path) -> dict[str, Any]`
- Produces: `write_zhang_cong_head_manifest(global_manifest: Path, output: Path) -> Path`
- Produces: `write_production(root: Path, qa_path: Path, srt_path: Path, duration: float = 460.18) -> dict[str, Any]`
- Produces: `_atomic_json(path: Path, value: Any) -> None`

- [ ] **Step 1: 写 60 场景、20 种组合和关键例外测试**

以下方法加入 Task 2 已创建的 `Build609QualityV2Tests` 类：

```python
import csv
import hashlib
import tempfile

from PIL import Image


class Build609QualityV2Tests(unittest.TestCase):
    def test_cast_map_explicitly_covers_all_60_scenes(self) -> None:
        expected = {f"{index:02d}" for index in range(1, 61)}
        self.assertEqual(set(module.CAST_BY_SCENE), expected)
        self.assertTrue(
            all(
                isinstance(value, module.SceneCast)
                for value in module.CAST_BY_SCENE.values()
            )
        )

    def test_reference_sheet_combinations_are_not_fake_variants(self) -> None:
        combinations = {
            module.scene_reference_members(scene_id)
            for scene_id in module.CAST_BY_SCENE
        }
        self.assertGreaterEqual(len(combinations), 18)
        self.assertIn(("zeng_xian",), combinations)
        self.assertIn(("yan_shifan", "lu_bing"), combinations)
        self.assertIn(
            ("yan_song", "yan_shifan", "lu_bing", "chou_luan"),
            combinations,
        )

    def test_identity_visibility_exceptions_are_locked(self) -> None:
        hidden = {
            "02",
            "08",
            "09",
            "14",
            "21",
            "22",
            "23",
            "24",
            "38",
            "50",
            "60",
        }
        for scene_id in hidden:
            self.assertNotEqual(
                module.CAST_BY_SCENE[scene_id].identity_visibility,
                "required",
            )
        self.assertEqual(
            [member.role_id for member in module.CAST_BY_SCENE["36"].members],
            ["xia_yan"],
        )
        self.assertEqual(
            [member.role_id for member in module.CAST_BY_SCENE["47"].members],
            ["lu_bing", "yan_shifan"],
        )
        self.assertEqual(
            [member.role_id for member in module.CAST_BY_SCENE["58"].members],
            ["yan_song", "yan_shifan", "lu_bing", "chou_luan"],
        )
        self.assertEqual(
            [member.role_id for member in module.CAST_BY_SCENE["59"].members],
            ["zeng_xian", "yan_song", "yan_shifan", "lu_bing"],
        )

    def test_pilot_manifest_contains_only_three_required_scenes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            report = module.write_production(
                Path(directory),
                Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                460.18,
            )
            with (Path(directory) / "pilot_keyframes.csv").open(
                encoding="utf-8-sig", newline=""
            ) as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(
                [row["scene_id"] for row in rows],
                ["18", "45", "58"],
            )
            self.assertEqual(report["keyframes"], 60)
            self.assertEqual(
                module.PRODUCTION_ROOT,
                Path("productions/609_quality_v2"),
            )
            self.assertNotIn("609_quality_v1", json.dumps(report))

    def test_zhang_cong_head_manifest_resolves_global_portrait(self) -> None:
        from scripts import generate_images as image_module

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module.write_production(
                root,
                Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                460.18,
            )
            task = image_module.load_tasks(
                root / "identity" / "zhang_cong_head.csv",
                root / "generated",
            )[0]
            self.assertEqual(task.name, "zhang_cong_elder")
            self.assertEqual(
                task.ref_image.resolve(),
                Path("character_refs/zhang_cong_portrait.jpg").resolve(),
            )
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `py -m unittest tests.test_build_609_quality_v2.Build609QualityV2Tests.test_cast_map_explicitly_covers_all_60_scenes tests.test_build_609_quality_v2.Build609QualityV2Tests.test_reference_sheet_combinations_are_not_fake_variants tests.test_build_609_quality_v2.Build609QualityV2Tests.test_identity_visibility_exceptions_are_locked tests.test_build_609_quality_v2.Build609QualityV2Tests.test_pilot_manifest_contains_only_three_required_scenes tests.test_build_609_quality_v2.Build609QualityV2Tests.test_zhang_cong_head_manifest_resolves_global_portrait -v`

Expected: FAIL，提示 `scripts.build_609_quality_v2` 不存在。

- [ ] **Step 3: 建立精确的 cast 常量和例外规则**

```python
ROLE_STAGE = {
    "yan_song": "elder",
    "yan_shifan": "prime",
    "lu_bing": "prime",
    "xia_yan": "elder",
    "zeng_xian": "prime",
    "jiajing": "prime",
    "chou_luan": "decline",
    "zhang_cong": "elder",
}


@dataclass(frozen=True)
class CastMember:
    role_id: str
    stage_id: str
    screen_order: int
    prominence: str


@dataclass(frozen=True)
class SceneCast:
    members: tuple[CastMember, ...]
    identity_visibility: str
    allowed_extra_people: str


def C(role_id: str, prominence: str = "lead") -> tuple[str, str]:
    return role_id, prominence


def S(
    *members: tuple[str, str],
    visibility: str = "required",
    extras: str = "none",
) -> SceneCast:
    return SceneCast(
        tuple(
            CastMember(role_id, ROLE_STAGE[role_id], index, prominence)
            for index, (role_id, prominence) in enumerate(members, 1)
        ),
        visibility,
        extras,
    )


CAST_BY_SCENE = {
    "01": S(C("yan_song"), C("yan_shifan"), C("lu_bing"), extras="crowd"),
    "02": S(C("yan_song", "support"), C("yan_shifan", "support"), C("lu_bing", "support"), visibility="hidden"),
    "03": S(C("xia_yan")),
    "04": S(C("xia_yan"), extras="few"),
    "05": S(C("xia_yan"), C("zeng_xian")),
    "06": S(C("zeng_xian"), extras="few"),
    "07": S(C("zeng_xian"), extras="crowd"),
    "08": S(visibility="hidden", extras="crowd"),
    "09": S(visibility="hidden", extras="many"),
    "10": S(C("zeng_xian"), extras="crowd"),
    "11": S(C("zeng_xian"), extras="crowd"),
    "12": S(C("zeng_xian"), extras="few"),
    "13": S(C("zeng_xian"), extras="many"),
    "14": S(visibility="hidden", extras="many"),
    "15": S(C("zeng_xian"), extras="crowd"),
    "16": S(C("zeng_xian"), extras="crowd"),
    "17": S(C("zeng_xian")),
    "18": S(C("zeng_xian")),
    "19": S(C("zeng_xian")),
    "20": S(C("zeng_xian", "support"), visibility="partial"),
    "21": S(visibility="hidden", extras="few"),
    "22": S(visibility="hidden", extras="few"),
    "23": S(visibility="hidden", extras="many"),
    "24": S(visibility="hidden", extras="crowd"),
    "25": S(C("zeng_xian")),
    "26": S(C("zeng_xian"), extras="crowd"),
    "27": S(C("jiajing")),
    "28": S(C("jiajing", "support"), visibility="partial"),
    "29": S(C("xia_yan"), C("yan_song"), extras="crowd"),
    "30": S(C("xia_yan")),
    "31": S(C("xia_yan")),
    "32": S(C("xia_yan"), C("yan_song")),
    "33": S(C("yan_song"), extras="crowd"),
    "34": S(C("xia_yan"), extras="few"),
    "35": S(C("yan_song")),
    "36": S(C("xia_yan")),
    "37": S(C("jiajing")),
    "38": S(visibility="hidden", extras="few"),
    "39": S(C("yan_song"), extras="few"),
    "40": S(C("yan_song"), extras="few"),
    "41": S(C("yan_song"), C("yan_shifan")),
    "42": S(C("yan_shifan"), C("yan_song")),
    "43": S(C("yan_song"), C("yan_shifan", "support")),
    "44": S(C("yan_shifan"), C("yan_song", "support")),
    "45": S(C("yan_shifan"), C("lu_bing")),
    "46": S(C("yan_shifan"), C("lu_bing")),
    "47": S(C("lu_bing"), C("yan_shifan")),
    "48": S(C("xia_yan"), C("zhang_cong"), extras="crowd"),
    "49": S(C("lu_bing"), C("yan_shifan")),
    "50": S(visibility="hidden"),
    "51": S(C("xia_yan"), C("zeng_xian")),
    "52": S(C("zeng_xian"), extras="few"),
    "53": S(C("lu_bing")),
    "54": S(C("lu_bing"), C("yan_shifan"), C("chou_luan", "support"), visibility="partial"),
    "55": S(C("chou_luan")),
    "56": S(C("zeng_xian"), C("chou_luan")),
    "57": S(C("chou_luan")),
    "58": S(C("yan_song"), C("yan_shifan"), C("lu_bing"), C("chou_luan")),
    "59": S(C("zeng_xian"), C("yan_song"), C("yan_shifan"), C("lu_bing")),
    "60": S(C("xia_yan", "background"), C("zeng_xian", "background"), visibility="hidden"),
}
```

`scene_reference_members()` 返回 cast 的 `screen_order` 顺序。单主角色场景直接使用 canonical head；多角色场景使用本地 1920x1080 中性背景参考板。场景 02 保留三张服装参考但 `identity_visibility=hidden`；场景 08、09、14、21、22、23、24、38、50 不生成人脸参考板；场景 60 保留夏言、曾铣两人的服装和轮廓参考板但自动人脸 QA 隐藏。

- [ ] **Step 4: 实现本地参考板合成**

参考板约束：

```python
REFERENCE_SIZE = (1920, 1080)
REFERENCE_BACKGROUND = (31, 34, 38)
REFERENCE_MAX_ROLES = 4


def scene_reference_members(scene_id: str) -> tuple[str, ...]:
    return tuple(member.role_id for member in CAST_BY_SCENE[scene_id].members)


def reference_key(scene_id: str) -> str:
    members = scene_reference_members(scene_id)
    return "single" if len(members) == 1 else "__".join(members)
```

单角色参考把 `identity/canonical_heads/{role_id}.png` 字节级复制为 `references/{role_id}.png`。多角色参考按 `screen_order` 从左到右均分宽度，只放头肩或面部裁切，不添加姓名、编号、文字、水印、场景元素。背景固定中性深灰，禁止出现参考板网格线。不同场景可复用同一组合文件。空 cast 的 `ref_image` 必须为空；非空 cast 的 `ref_image` 固定写成 `references/{reference_key}.png`，其中单角色 `reference_key` 为角色 ID，多角色按 `screen_order` 用 `__` 连接。

`build_reference_sheets()` 不读取或修改场景图片，只读取身份 manifest 和固定的 `CAST_BY_SCENE`。它为每个非空 cast 生成或复用参考图，并在 `references/_reference_manifest.json` 中记录 `reference_key`、按顺序排列的 `role_ids`、`path`、`width=1920`、`height=1080` 和 `sha256`。无主角脸的场景不生成参考图；场景 02、60 仍生成服装/轮廓参考图。输出先写同目录临时文件，再用 `os.replace()` 原子替换。

- [ ] **Step 5: 生成 60 场景、pilot、v2 shot 与 C manifest**

`write_production()` 必须原子写出：

```text
scene_casts.json
keyframes.csv
pilot_keyframes.csv
shots.csv
video_C_v2.csv
_plan_report.json
references/_reference_manifest.json
identity/zhang_cong_head.csv
```

`write_production()` 先写入 `keyframes.csv` 的确定性 `ref_image` 路径和 `references/_reference_manifest.json` 的待生成清单，但不能在身份包存在前伪造参考图。实际参考图由 Task 4 的 `identity` 命令在 canonical baseline 完成后调用 `build_reference_sheets()` 生成；生成后必须校验 `keyframes.csv` 中每个非空 `ref_image` 都存在且位于 `references/` 下。

`write_zhang_cong_head_manifest()` 只保留 `zhang_cong_elder` 一行，并把 `ref_image` 重写为相对于 `identity/` 清单所在目录的可解析路径；测试必须验证 `load_tasks()` 最终指向仓库的 `character_refs/zhang_cong_portrait.jpg`，不能指向 production 目录下的不存在路径。

`_plan_report.json` 至少写出：

```json
{
  "pipeline_version": 2,
  "keyframes": 60,
  "pilot": 3,
  "video_C": 25,
  "shots": 75,
  "duration": 460.18,
  "v1_touched": false
}
```

`keyframes.csv` 字段固定为：

```text
name,prompt,size,negative_prompt,ref_image,scene_id,cast_json,identity_visibility,allowed_extra_people
```

Prompt 增加固定身份约束：

```python
IDENTITY_PROMPT_SUFFIX = (
    "参考图仅用于保持对应角色身份、脸型、服装与帽子，"
    "reference only, preserve identity, do not copy the reference-sheet layout；"
    "禁止新增人物、重复脸、现代元素、文字和水印。"
)
```

`pilot_keyframes.csv` 只包含：

```text
18_得意之患
45_同盟陆炳
58_收网布局
```

`video_C_v2.csv` 只允许以下 25 个 shot：

```python
EXPECTED_C_SHOTS = (
    "609_s001", "609_s003", "609_s010", "609_s012", "609_s014",
    "609_s015", "609_s021", "609_s023", "609_s024", "609_s028",
    "609_s030", "609_s034", "609_s039", "609_s040", "609_s043",
    "609_s045", "609_s049", "609_s053", "609_s055", "609_s057",
    "609_s058", "609_s060", "609_s063", "609_s072", "609_s075",
)
```

每个 C manifest 行的 `ref_image` 必须指向 `keyframes/{name}.png`，不得指向参考板或 v1 目录。

- [ ] **Step 6: 运行 v2 builder 全量测试**

Run: `py -m unittest tests.test_build_609_quality_v2 -v`

Expected: PASS；断言 60 场景、20 种 cast 组合、3 个 pilot、25 个 C 任务、75 个 shot、460.18 秒、v1 路径未写入。

- [ ] **Step 7: 提交 v2 builder**

```powershell
git add scripts/build_609_quality_v2.py tests/test_build_609_quality_v2.py
git commit -m "feat: define identity-gated 609 quality v2 production"
```

---

### Task 4: YuNet/SFace 身份基线与场景匹配

**Files:**
- Create: `scripts/identity_qa.py`
- Create: `tests/test_identity_qa.py`
- Modify: `scripts/build_609_quality_v2.py`
- Modify: `tests/test_build_609_quality_v2.py`

**Interfaces:**
- Consumes: 固定模型 URL、字节数、SHA-256、canonical head 文件和 `scene_casts.json`。
- Consumes: `scripts.build_609_quality_v2.SceneCast` 和 `CastMember`，不得在 `identity_qa.py` 复制出第二套 cast 类型。
- Produces: `ensure_model(path: Path, *, url: str, expected_bytes: int, expected_sha256: str) -> dict[str, Any]`
- Produces: `FaceDetection(bbox: tuple[float, float, float, float], landmarks: tuple[tuple[float, float], ...], score: float)`
- Produces: `FaceSample(embedding: np.ndarray, detection: FaceDetection, quality: float)`
- Produces: `IdentityThresholds(min_cosine: float = 0.40, min_margin: float = 0.05, min_face_pixels: int = 48, detector_score: float = 0.85)`
- Produces: `letterbox_rgb(image: Image.Image, size: tuple[int, int] = (640, 640)) -> tuple[np.ndarray, dict[str, float]]`
- Produces: `restore_point(point: tuple[float, float], transform: dict[str, float]) -> tuple[float, float]`
- Produces: `decode_yunet(outputs: dict[str, np.ndarray], transform: dict[str, float], *, score_threshold: float, nms_threshold: float) -> list[FaceDetection]`
- Produces: `align_face(image: Image.Image, landmarks: tuple[tuple[float, float], ...]) -> Image.Image`
- Produces: `normalize_embedding(vector: np.ndarray) -> np.ndarray`
- Produces: `cosine_similarity(first: np.ndarray, second: np.ndarray) -> float`
- Produces: `calibrate_thresholds(*, impostor_scores: list[float], genuine_scores: list[float], canonical_impostor_margins: list[float]) -> dict[str, float]`
- Produces: `match_expected_roles(faces: list[FaceSample], expected: SceneCast, canonical: dict[str, np.ndarray], thresholds: IdentityThresholds) -> dict[str, Any]`
- Produces: `build_identity_baseline(source_manifest: Path, model_dir: Path, output_dir: Path) -> dict[str, Any]`
- Produces: `evaluate_scene_image(image: Path, expected: SceneCast, identity_manifest: Path, model_dir: Path, thresholds: IdentityThresholds) -> dict[str, Any]`
- Produces: `build_609_quality_v2.py identity`，在 baseline 完成后调用 `scripts.build_609_quality_v2.build_reference_sheets()`。

- [ ] **Step 1: 写确定性预处理、解码、匹配和模型哈希测试**

```python
from scripts.build_609_quality_v2 import CastMember, SceneCast


def synthetic_yunet_outputs_for_test() -> dict[str, np.ndarray]:
    outputs: dict[str, np.ndarray] = {}
    for stride, count in ((8, 6400), (16, 1600), (32, 400)):
        outputs[f"cls_{stride}"] = np.zeros((1, count, 1), dtype=np.float32)
        outputs[f"obj_{stride}"] = np.zeros((1, count, 1), dtype=np.float32)
        outputs[f"bbox_{stride}"] = np.zeros((1, count, 4), dtype=np.float32)
        outputs[f"kps_{stride}"] = np.zeros((1, count, 10), dtype=np.float32)
    row, column, stride = 18, 22, 8
    index = row * (640 // stride) + column
    outputs["cls_8"][0, index, 0] = 1.0
    outputs["obj_8"][0, index, 0] = 1.0
    outputs["bbox_8"][0, index] = np.array(
        [0.0, 0.0, np.log(5.0), np.log(6.0)],
        dtype=np.float32,
    )
    outputs["kps_8"][0, index] = np.array(
        [0.2, 0.3, 0.4, 0.3, 0.5, 0.5, 0.35, 0.7, 0.65, 0.7],
        dtype=np.float32,
    )
    return outputs


def face_box(left: float, top: float) -> module.FaceDetection:
    return module.FaceDetection(
        bbox=(left, top, left + 40, top + 48),
        landmarks=(
            (left + 10, top + 12),
            (left + 30, top + 12),
            (left + 20, top + 24),
            (left + 12, top + 36),
            (left + 28, top + 36),
        ),
        score=0.99,
    )


class IdentityQaTests(unittest.TestCase):
    def test_letterbox_maps_points_back_to_original_image(self) -> None:
        image = Image.new("RGB", (1920, 1080), "white")
        _, transform = module.letterbox_rgb(image)
        restored = module.restore_point(
            ((transform["pad_x"] + 100 * transform["scale"]),
             (transform["pad_y"] + 50 * transform["scale"])),
            transform,
        )
        self.assertAlmostEqual(restored[0], 100, places=4)
        self.assertAlmostEqual(restored[1], 50, places=4)

    def test_synthetic_yunet_decode_returns_expected_box_and_landmarks(self) -> None:
        outputs = synthetic_yunet_outputs_for_test()
        faces = module.decode_yunet(
            outputs,
            {"scale": 1.0, "pad_x": 0.0, "pad_y": 0.0, "original_width": 640.0, "original_height": 640.0},
            score_threshold=0.8,
            nms_threshold=0.3,
        )
        self.assertEqual(len(faces), 1)
        self.assertAlmostEqual(faces[0].bbox[0], 156.0, places=2)
        self.assertAlmostEqual(faces[0].bbox[1], 120.0, places=2)
        self.assertEqual(len(faces[0].landmarks), 5)

    def test_role_matching_rejects_swap_instead_of_reusing_one_face(self) -> None:
        canonical = {
            "yan_song": np.array([1.0, 0.0, 0.0]),
            "yan_shifan": np.array([0.0, 1.0, 0.0]),
        }
        faces = [
            module.FaceSample(np.array([0.0, 1.0, 0.0]), face_box(10, 10), 0.99),
        ]
        expected = SceneCast(
            (
                CastMember("yan_song", "elder", 1, "lead"),
                CastMember("yan_shifan", "prime", 2, "lead"),
            ),
            "required",
            "none",
        )
        result = module.match_expected_roles(
            faces,
            expected,
            canonical,
            module.IdentityThresholds(min_cosine=0.40, min_margin=0.05, min_face_pixels=32),
        )
        self.assertEqual(result["status"], "rejected")
        self.assertIn("missing_role:yan_song", result["issues"])

    def test_model_checksum_mismatch_fails_without_using_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.onnx"
            path.write_bytes(b"wrong")
            with self.assertRaisesRegex(module.IdentityQaError, "SHA-256"):
                module.ensure_model(
                    path,
                    url="https://example.invalid/model.onnx",
                    expected_bytes=5,
                    expected_sha256="0" * 64,
                )

    def test_threshold_calibration_requires_positive_gap(self) -> None:
        report = module.calibrate_thresholds(
            impostor_scores=[0.12, 0.24],
            genuine_scores=[0.58, 0.71],
            canonical_impostor_margins=[0.08, 0.11],
        )
        self.assertAlmostEqual(report["min_cosine"], 0.41)
        self.assertAlmostEqual(report["min_margin"], 0.11)
        with self.assertRaisesRegex(module.IdentityQaError, "insufficient identity gap"):
            module.calibrate_thresholds(
                impostor_scores=[0.50],
                genuine_scores=[0.54],
                canonical_impostor_margins=[0.02],
            )
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `py -m unittest tests.test_identity_qa -v`

Expected: FAIL，提示 `scripts.identity_qa` 不存在。

- [ ] **Step 3: 实现固定模型校验与实时下载**

```python
YUNET = {
    "name": "face_detection_yunet_2023mar.onnx",
    "url": "https://media.githubusercontent.com/media/opencv/opencv_zoo/f12e12798e8314f7c074a6656816c048dcc95b7a/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
    "bytes": 232589,
    "sha256": "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
}
SFACE = {
    "name": "face_recognition_sface_2021dec.onnx",
    "url": "https://media.githubusercontent.com/media/opencv/opencv_zoo/ba91a3b91d00d76e86540d4013f944bd6b514e39/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
    "bytes": 38696353,
    "sha256": "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
}
```

`ensure_model()` 先校验现有文件；缺失时下载到 `.{name}.part`，每轮重新下载或续传后都校验精确字节数和 SHA-256，成功后 `os.replace()`。网络中途断开不得留下正式文件名。模型缺失、校验失败、ONNX Runtime 不可用均直接抛出 `IdentityQaError`，不得切换模型。

- [ ] **Step 4: 实现 YuNet CPU 推理和确定性后处理**

输入固定为 `1x3x640x640` FP32 RGB，值为 0 到 255，不额外减均值或缩放。Letterbox 使用等比缩放、居中补零，并记录 `scale/pad_x/pad_y/original_width/original_height`。模型输出固定为：

```text
cls_8, cls_16, cls_32
obj_8, obj_16, obj_32
bbox_8, bbox_16, bbox_32
kps_8, kps_16, kps_32
```

每个 stride 按 OpenCV YuNet 规则解码：

```python
score = sqrt(clamp(cls_score, 0, 1) * clamp(obj_score, 0, 1))
cx = (column + bbox[0]) * stride
cy = (row + bbox[1]) * stride
width = exp(bbox[2]) * stride
height = exp(bbox[3]) * stride
landmark_x = (kps[2 * index] + column) * stride
landmark_y = (kps[2 * index + 1] + row) * stride
```

映射回原图时执行 `(point - pad) / scale`，并把 bbox 裁切到图像边界。NMS 使用 IoU，默认 `score_threshold=0.85`、`nms_threshold=0.3`。最终只保留面积至少 `min_face_pixels**2`、关键点位于 bbox 扩展 20% 范围内的检测。

- [ ] **Step 5: 实现五点对齐和 SFace embedding**

源关键点顺序固定为右眼、左眼、鼻尖、右嘴角、左嘴角，目标点固定为：

```python
SFACE_REFERENCE_POINTS = np.array(
    [
        [38.2946, 51.6963],
        [73.5318, 51.5014],
        [56.0252, 71.7366],
        [41.5493, 92.3655],
        [70.7299, 92.2041],
    ],
    dtype=np.float64,
)
```

用 Umeyama similarity transform 求源点到目标点的旋转、缩放和平移，不使用 OpenCV。PIL 对目标 112x112 使用逆仿射采样。SFace 输入是 `1x3x112x112` FP32 BGR，不额外减均值或缩放：

```python
array = np.asarray(aligned.convert("RGB"), dtype=np.float32)[:, :, ::-1]
blob = np.transpose(array, (2, 0, 1))[None, ...]
embedding = session.run(None, {input_name: blob})[0].reshape(-1)
embedding = embedding / np.linalg.norm(embedding)
```

只允许 CPUExecutionProvider。报告记录 ONNX Runtime 版本、模型路径、字节数、SHA-256 和输出维度。

- [ ] **Step 6: 实现全局最大权重角色分配**

角色数不超过 4，人脸数通常不超过 20。对 expected roles 与 detected faces 的候选对生成最大权重分配，不能按检测顺序贪心。每个角色必须满足：

```python
best_similarity >= thresholds.min_cosine
(best_similarity - second_best_identity) >= thresholds.min_margin
```

`required` 场景任何 required role 缺失、错配或同一角色被重复占用时返回 `rejected`。`partial` 场景允许背景角色缺失，但 required lead 错配仍然 `rejected`；其余不确定结果返回 `review_required`。`hidden` 场景不做自动人脸判定，只校验槽位结构并返回 `review_required` 或人工批准。额外清晰人脸数超过 `EXTRA_PEOPLE_LIMITS` 时返回 `rejected`：

```python
EXTRA_PEOPLE_LIMITS = {
    "none": 0,
    "few": 4,
    "crowd": 20,
    "many": 10**6,
}
```

- [ ] **Step 7: 建立 8 人 canonical baseline**

`build_identity_baseline()` 执行：

1. 验证 8 个 canonical head 均可解码且哈希与 manifest 一致。
2. 用 YuNet 在每张 canonical head 中检测恰好一个主脸。
3. 保存最大的 112x112 aligned face crop 到 `identity/face_crops/{role_id}.png`。
4. 对每张 canonical head 和 face crop 各求 embedding。
5. 写出完整 8x8 cosine matrix。
6. 验证每个 identity 自身 cosine 为 1.0，最大 impostor cosine 明确低于所有同角色自匹配。
7. 用 canonical pairwise 的 impostor/margin 建立初始下界，但不降低模型安全下限 `min_cosine=0.40`、`min_margin=0.05`。
8. 写出 `identity_baseline_report.json` 与 `pairwise_similarity.json`。

`calibrate_thresholds()` 的公式固定为：

```python
impostor_max = max(impostor_scores)
genuine_min = min(genuine_scores)
if genuine_min - impostor_max < 0.10:
    raise IdentityQaError("insufficient identity gap")
min_cosine = max(0.40, (impostor_max + genuine_min) / 2.0)
min_margin = max(0.05, max(canonical_impostor_margins))
```

`identity_manifest.json` 每项至少含规格要求的 `role_id`、`display_name`、`stage_id`、`source_status`、`source_portrait`、`source_sha256`、`canonical_head`、`canonical_head_sha256`、`face_crop`、`face_crop_sha256`、`approved_at`。

- [ ] **Step 8: 运行身份 QA 单元测试**

Run: `py -m unittest tests.test_identity_qa -v`

Expected: PASS；单元测试不下载模型，不依赖图片预览，使用确定性 fixture 和 fake embeddings。

- [ ] **Step 9: 接入 identity 子命令和参考板落盘**

`scripts/build_609_quality_v2.py identity` 采用以下顺序，任一步失败都不得写出参考板清单：

```python
def run_identity_command(root: Path, model_dir: Path) -> dict[str, Any]:
    source_manifest = Path("ai_manifests/character_reference_heads.csv")
    baseline = identity_qa.build_identity_baseline(
        source_manifest,
        model_dir,
        root / "identity",
    )
    references = build_reference_sheets(
        root / "identity" / "identity_manifest.json",
        root / "references",
    )
    report = {
        "baseline": baseline,
        "references": references,
    }
    _atomic_json(root / "identity" / "_identity_build_report.json", report)
    return report
```

`build_reference_sheets()` 读取的 manifest 中，`canonical_head` 路径相对于 `identity_manifest.json` 所在目录解析。接入测试必须创建 8 个最小可解码 PNG、临时 source manifest 和临时 root，断言每个非空 cast 的 `references/_reference_manifest.json` 项都存在、图片为 1920x1080，且无 cast 的场景不产生参考图：

以下方法继续加入同一个 `Build609QualityV2Tests` 类：

```python
from unittest import mock


class Build609QualityV2Tests(unittest.TestCase):
    def test_identity_command_writes_only_referenced_boards(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            identity_dir = root / "identity"
            heads = identity_dir / "canonical_heads"
            heads.mkdir(parents=True)
            rows = []
            for role_id in module.ROLE_STAGE:
                head = heads / f"{role_id}.png"
                Image.new("RGB", (512, 512), (40, 40, 40)).save(head)
                rows.append(
                    {
                        "role_id": role_id,
                        "display_name": role_id,
                        "stage_id": module.ROLE_STAGE[role_id],
                        "source_status": "existing_stylized_head",
                        "source_portrait": "",
                        "source_sha256": "",
                        "canonical_head": f"canonical_heads/{role_id}.png",
                        "canonical_head_sha256": hashlib.sha256(
                            head.read_bytes()
                        ).hexdigest(),
                        "face_crop": f"face_crops/{role_id}.png",
                        "face_crop_sha256": "",
                        "approved_at": "2026-11-29T20:00:00+08:00",
                    }
                )
            (identity_dir / "identity_manifest.json").write_text(
                json.dumps({"schema_version": 1, "roles": rows}),
                encoding="utf-8",
            )
            with mock.patch.object(
                module.identity_qa,
                "build_identity_baseline",
                return_value={"status": "complete"},
            ):
                report = module.run_identity_command(root, Path("models"))
            manifest = json.loads(
                (root / "references" / "_reference_manifest.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(
                report["references"]["reference_count"],
                len(manifest["references"]),
            )
            self.assertGreaterEqual(
                report["references"]["reference_count"],
                18,
            )
            self.assertFalse((root / "references" / "08.png").exists())
            for item in manifest["references"]:
                self.assertFalse(item["role_ids"] == [])
                self.assertEqual(item["width"], 1920)
                self.assertEqual(item["height"], 1080)
```

该测试使用磁盘图片和像素统计，不得把生成图片输出到会话。

- [ ] **Step 10: 运行 identity 接入测试**

Run: `py -m unittest tests.test_build_609_quality_v2.Build609QualityV2Tests.test_identity_command_writes_only_referenced_boards -v`

Expected: PASS，参考板数量至少 18，所有 cast 非空项可解析，空 cast 不生成图片。

- [ ] **Step 11: 下载并验证真实模型**

Run: `py scripts/identity_qa.py models --model-dir tmp/identity_models`

Expected: 两个模型字节数与 SHA-256 均匹配；若不匹配命令返回非零，后续步骤停止。

- [ ] **Step 12: 提交身份 QA 核心与参考板接入**

```powershell
git add scripts/identity_qa.py scripts/build_609_quality_v2.py tests/test_identity_qa.py tests/test_build_609_quality_v2.py
git commit -m "feat: add pinned face identity QA"
```

---

### Task 5: 关键帧 QA、人工复核与批准门禁

**Files:**
- Modify: `scripts/keyframe_qa.py:19-399`
- Modify: `tests/test_keyframe_qa.py`

**Interfaces:**
- Consumes: 现有结构 QA 和 `identity_qa.evaluate_scene_image()` 的输出。
- Produces: `IdentityEvaluator = Callable[[Path, dict[str, Any]], dict[str, Any]]`
- Produces: `run_qa(..., scene_casts: Path | None = None, identity_evaluator: IdentityEvaluator | None = None, approved_path: Path | None = None, manual_approvals: Path | None = None) -> dict[str, Any]`
- Produces: `write_identity_by_role(path: Path, records: list[dict[str, Any]]) -> Path`
- Produces: `write_review_required_sheet(path: Path, records: list[dict[str, Any]]) -> Path`
- Produces: `apply_manual_approval(...) -> dict[str, Any]`
- Produces: `manual_approval_is_valid(ledger: Path, scene_id: str, image_sha256: str) -> bool`
- Produces: `approved_keyframes.json`

- [ ] **Step 1: 写 required、partial、hidden、额外人物和人工哈希测试**

```python
def identity_result(status: str, issues: list[str] | None = None) -> dict:
    return {
        "status": status,
        "issues": issues or [],
        "face_count": 1,
        "matches": [],
        "identity_manifest_sha256": "a" * 64,
    }


def write_scene_manifest(path: Path, scene_by_name: dict[str, str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["name", "prompt", "size", "ref_image", "scene_id"],
        )
        writer.writeheader()
        for name, scene_id in scene_by_name.items():
            writer.writerow(
                {
                    "name": name,
                    "prompt": "prompt",
                    "size": "1920*1080",
                    "ref_image": f"references/{scene_id}.png",
                    "scene_id": scene_id,
                }
            )


def write_scene_casts(path: Path, scene_by_name: dict[str, str]) -> None:
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "scenes": [
                    {
                        "scene_id": scene_id,
                        "identity_visibility": "required",
                        "allowed_extra_people": "none",
                        "members": [
                            {
                                "role_id": "zeng_xian",
                                "stage_id": "prime",
                                "screen_order": 1,
                                "prominence": "lead",
                            }
                        ],
                    }
                    for scene_id in scene_by_name.values()
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


class IdentityGateTests(unittest.TestCase):
    def test_identity_rejection_blocks_approved_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "keyframes.csv"
            images = root / "keyframes"
            output = root / "qa"
            images.mkdir()
            write_scene_manifest(manifest, {"scene_18": "18"})
            write_scene_casts(root / "scene_casts.json", {"scene_18": "18"})
            save_pattern(images / "scene_18.png", 18)
            report = qa.run_qa(
                manifest,
                images,
                output,
                config=test_config(),
                scene_casts=root / "scene_casts.json",
                identity_evaluator=lambda path, scene: identity_result(
                    "rejected", ["wrong_identity:zeng_xian"]
                ),
                approved_path=output / "approved_keyframes.json",
            )
            self.assertEqual(report["images"][0]["status"], "rejected")
            self.assertFalse((output / "approved_keyframes.json").exists())

    def test_partial_scene_requires_manual_approval_with_matching_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / "scene_54.png"
            save_pattern(image, 54)
            sha = qa._sha256(image)
            ledger = root / "manual_approvals.json"
            qa.apply_manual_approval(
                ledger,
                scene_id="54",
                image_sha256=sha,
                operator="operator",
                reason="囚徒为允许的局部剪影，陆炳与严世蕃已匹配",
                approved_at="2026-11-29T20:00:00+08:00",
            )
            self.assertTrue(qa.manual_approval_is_valid(ledger, "54", sha))
            save_pattern(image, 55)
            self.assertFalse(qa.manual_approval_is_valid(ledger, "54", qa._sha256(image)))

    def test_unsignposted_prominent_extra_face_is_rejected(self) -> None:
        result = qa.combine_image_status(
            structural_ok=True,
            identity=identity_result(
                "rejected",
                ["unexpected_prominent_face:count=1:allowed=0"],
            ),
            visibility="required",
        )
        self.assertEqual(result["status"], "rejected")
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `py -m unittest tests.test_keyframe_qa.IdentityGateTests -v`

Expected: FAIL，提示 scene cast、identity evaluator、人工批准或批准清单接口不存在。

- [ ] **Step 3: 合并结构 QA 和身份 QA 状态**

固定组合规则：

```python
def combine_image_status(
    *,
    structural_ok: bool,
    identity: dict[str, Any],
    visibility: str,
) -> dict[str, Any]:
    issues = list(identity.get("issues", []))
    if not structural_ok:
        return {"status": "rejected", "issues": ["structural_qa_failed", *issues]}
    if identity["status"] == "rejected":
        return {"status": "rejected", "issues": issues}
    if visibility in {"partial", "hidden"} or identity["status"] == "review_required":
        return {"status": "review_required", "issues": issues}
    return {"status": "approved", "issues": []}
```

结构 QA 原先的尺寸、文件大小、16:9、黑屏、白屏、低对比度、哈希和近重复检查全部保留。身份记录增加 `identity` 字段，不得删除原结构字段。

- [ ] **Step 4: 写出三张 QA 联系表和人工批准账本**

继续写：

```text
keyframes/qa/contact_sheet.jpg
keyframes/qa/identity_by_role.jpg
keyframes/qa/review_required.jpg
keyframes/qa/manual_approvals.json
keyframes/qa/approved_keyframes.json
```

`identity_by_role.jpg` 按 role_id 分组 canonical crop 和每个场景检测到的 aligned face。`review_required.jpg` 只放 `review_required` 图片。只有 `review_required` 可由人工批准；`rejected` 必须先重新生成。人工批准必须记录 `operator`、`approved_at`、`image_sha256`、`reason` 和场景 ID，图片哈希改变后自动失效。

`approved_keyframes.json` 结构固定为：

```json
{
  "schema_version": 1,
  "identity_manifest_sha256": "64-hex",
  "approved_at": "ISO-8601",
  "scenes": [
    {
      "scene_id": "18",
      "name": "18_得意之患",
      "path": "productions/609_quality_v2/keyframes/18_得意之患.png",
      "sha256": "64-hex",
      "status": "approved",
      "approval_source": "automatic"
    }
  ]
}
```

只有 60 个场景全部为 `approved` 时写出该文件。任何缺失、`review_required` 或 `rejected` 都不得写出。

- [ ] **Step 5: 实现 CLI 门禁和人工复核子命令**

```powershell
py scripts/keyframe_qa.py `
  --manifest productions/609_quality_v2/keyframes.csv `
  --image-dir productions/609_quality_v2/keyframes `
  --output-dir productions/609_quality_v2/keyframes/qa `
  --scene-casts productions/609_quality_v2/scene_casts.json `
  --identity-manifest productions/609_quality_v2/identity/identity_manifest.json `
  --models-dir tmp/identity_models `
  --approved-path productions/609_quality_v2/keyframes/qa/approved_keyframes.json

py scripts/keyframe_qa.py review `
  --scene-id 54 `
  --image productions/609_quality_v2/keyframes/54_狱中奇策.png `
  --operator "<operator>" `
  --reason "<review reason>" `
  --ledger productions/609_quality_v2/keyframes/qa/manual_approvals.json
```

CLI 返回 0 仅当 `approved_keyframes.json` 已写出且 60 项有效；否则返回 2。

- [ ] **Step 6: 运行关键帧 QA 全量测试**

Run: `py -m unittest tests.test_keyframe_qa -v`

Expected: PASS，原结构 QA 测试和新增身份门禁测试全部通过。

- [ ] **Step 7: 提交关键帧门禁**

```powershell
git add scripts/keyframe_qa.py tests/test_keyframe_qa.py
git commit -m "feat: gate keyframes on character identity"
```

---

### Task 6: C 版视频清单、批准关键帧门禁、cookie 与低频提交

**Files:**
- Modify: `scripts/generate_videos.py:25-249`
- Modify: `scripts/generate_videos.py:256-703`
- Modify: `tests/test_generate_videos.py`

**Interfaces:**
- Consumes: `video_C_v2.csv`、`approved_keyframes.json`、进程环境变量 `TELEAPI_VIDEO_SESSION`。
- Produces: `VideoTask(..., approved_keyframe_sha256: str = "")`
- Produces: `video_task_identity(task: VideoTask) -> dict[str, Any]`
- Produces: `validate_approved_reference(task: VideoTask, approved: dict[str, Any]) -> str`
- Produces: `verify_session(*, timeout: float = 60.0) -> dict[str, Any]`
- Produces: `_respect_submit_interval(last_submit_finished: float, minimum: float) -> None`
- Produces: `run_batch(..., approved_keyframes: Path | None = None, min_submit_interval: float = 15.0, identity_evaluator: Callable[[VideoTask, Path], dict[str, Any]] | None = None) -> list[dict[str, Any]]`

- [ ] **Step 1: 写 cookie、提交间隔、哈希门禁和恢复测试**

```python
class VideoIdentityGateTests(unittest.TestCase):
    def test_video_cookie_never_reads_env_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".env.video.local").write_text(
                "TELEAPI_VIDEO_SESSION=must-not-load\n",
                encoding="utf-8",
            )
            with contextlib.chdir(root), mock.patch.dict(
                video_module.os.environ, {}, clear=True
            ):
                with self.assertRaisesRegex(video_module.VideoGenerationError, "TELEAPI_VIDEO_SESSION"):
                    video_module.session_cookie()

    def test_new_video_submissions_are_at_least_15_seconds_apart(self) -> None:
        with mock.patch.object(video_module.time, "monotonic", side_effect=[101.0, 101.0]), mock.patch.object(
            video_module.time, "sleep"
        ) as sleep:
            video_module._respect_submit_interval(90.0, 15.0)
        sleep.assert_called_once_with(4.0)

    def test_changed_reference_hash_does_not_reuse_existing_job(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old_ref = root / "old.jpg"
            new_ref = root / "new.jpg"
            old_ref.write_bytes(jpeg_bytes((768, 432)))
            new_ref.write_bytes(jpeg_bytes((800, 450)))
            task = video_module.VideoTask(
                "609_s060",
                "prompt",
                5,
                "1920x1080",
                new_ref,
                root / "out.mp4",
                approved_keyframe_sha256="a" * 64,
            )
            state = {
                "609_s060": {
                    "job_id": "old-job",
                    "status": "queued",
                    "prompt_sha256": video_module._sha256(task.prompt.encode()),
                    "reference_sha256": video_module._sha256(old_ref.read_bytes()),
                    "approved_keyframe_sha256": "b" * 64,
                    "duration": 5,
                    "size": "1920x1080",
                }
            }
            with mock.patch.object(video_module, "submit_task") as submit:
                with self.assertRaisesRegex(video_module.VideoGenerationError, "reference changed"):
                    video_module._submit_one(task, state, root / "state.json", 1)
            submit.assert_not_called()

    def test_unapproved_reference_fails_before_any_submit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "keyframe.png"
            reference.write_bytes(jpeg_bytes())
            manifest = root / "video_C_v2.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                "609_s060,prompt,5,1920x1080,keyframe.png\n",
                encoding="utf-8-sig",
            )
            approved = root / "approved_keyframes.json"
            approved.write_text(
                json.dumps({"schema_version": 1, "scenes": []}),
                encoding="utf-8",
            )
            with mock.patch.object(
                video_module, "_submit_one", side_effect=AssertionError("must not submit")
            ):
                with self.assertRaisesRegex(video_module.VideoGenerationError, "not approved"):
                    video_module.run_batch(
                        manifest,
                        root / "clips",
                        approved_keyframes=approved,
                    )

    def test_queued_job_is_queried_instead_of_resubmitted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference.jpg"
            reference.write_bytes(jpeg_bytes())
            task = video_module.VideoTask(
                "609_s060",
                "prompt",
                5,
                "1920x1080",
                reference,
                root / "out.mp4",
                approved_keyframe_sha256="a" * 64,
            )
            state = {
                task.name: {
                    "task": task.name,
                    "job_id": "existing-job",
                    "status": "queued",
                    **video_module.video_task_identity(task),
                }
            }
            with mock.patch.object(video_module, "submit_task") as submit:
                entry = video_module._submit_one(task, state, root / "state.json", 1)
            self.assertEqual(entry["job_id"], "existing-job")
            submit.assert_not_called()
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `py -m unittest tests.test_generate_videos.VideoIdentityGateTests -v`

Expected: FAIL，提示 cookie 仍读 `.env.video.local`、缺少批准清单门禁、提交间隔或视频任务身份。

- [ ] **Step 3: 只从进程环境读取 video cookie**

```python
def _session_cookie() -> str:
    value = os.environ.get("TELEAPI_VIDEO_SESSION", "").strip()
    if value.startswith("video_session="):
        value = value.partition("=")[2]
    if not value:
        raise VideoGenerationError(
            "Set TELEAPI_VIDEO_SESSION in the process environment",
            retryable=False,
        )
    if "\r" in value or "\n" in value:
        raise VideoGenerationError(
            "video session cookie contains invalid newlines",
            retryable=False,
        )
    return value
```

删除 `.env.video.local` 读取分支。`_request_json()` 所有日志和异常都经 `_redact_diagnostic()` 删除 `TELEAPI_VIDEO_SESSION` 值、`Cookie:`、`Authorization:`、`ref_image` data URL 和 `ref_b64`。

- [ ] **Step 4: 验证批准关键帧和完整任务身份**

`validate_approved_reference()` 用 `task.ref_image.resolve()` 匹配 `approved_keyframes.json` 的 path，要求：

```python
scene["status"] == "approved"
scene["sha256"] == _sha256(task.ref_image.read_bytes())
scene["name"] == task.ref_image.stem
```

验证成功后返回批准清单中的 SHA-256，`run_batch()` 使用 `dataclasses.replace()` 把这个值写入每个 `VideoTask.approved_keyframe_sha256`。后续状态恢复只使用任务对象中的这一份哈希。

`video_task_identity()` 返回：

```python
{
    "prompt_sha256": _sha256(task.prompt.encode("utf-8")),
    "reference_sha256": _sha256(task.ref_image.read_bytes()),
    "approved_keyframe_sha256": task.approved_keyframe_sha256,
    "duration": task.duration,
    "size": task.size,
}
```

传入 `approved_keyframes` 时，`run_batch()` 必须在调用任何 `_submit_one()` 之前完成全部 25 个任务的批准清单、路径、SHA-256、名称、duration、size 和 prompt 预检；任一任务失败时报告零提交，不把前面的任务提交出去。没有传 `approved_keyframes` 的旧 v1 入口保持原行为，但 v2 CLI 必须强制传入。

`_submit_one()` 必须先校验已有状态的身份，再决定复用 job。prompt、参考图、批准哈希、duration 或 size 任一变化且旧任务存在时，抛 `reference changed` 或 `task identity changed`，不得复用旧 job。

- [ ] **Step 5: 实现提交意图、15 秒间隔和低恢复频率**

每轮新提交前执行：

```python
def _respect_submit_interval(last_submit_finished: float, minimum: float) -> None:
    if last_submit_finished <= 0:
        return
    remaining = minimum - (time.monotonic() - last_submit_finished)
    if remaining > 0:
        time.sleep(remaining)
```

`run_batch()` 默认固定 `max_concurrent=2`、`poll_interval=60.0`、`min_submit_interval=15.0`。提交前原子写 `status=submitting` 和 `submit_intent_at`；拿到 job id 后写 `queued`。重启时：

- 有 `job_id` 且非终态：只查询现有 job。
- `submit_intent` 没有 `job_id`：标记 `submission_unknown` 并停止该任务，不自动重复提交。
- `identity_rejected`、`failed`、`invalid`：允许只重试该任务本身。

所有状态变化、下载、身份 QA 和错误均原子写 `_video_state.json`。

- [ ] **Step 6: 实现 cookie 探测和 CLI 参数**

```python
SESSION_CHECK_URL = "https://ai01.teleapi.top/video/api/me"
```

`verify_session()` 以现有 UA、Origin、Referer 和 Cookie 调用该 URL，只保存 `logged_in`、HTTP 状态和时间，不保存响应中的身份字段。CLI 增加：

```text
--approved-keyframes PATH
--min-submit-interval 15
--check-session
```

`--check-session` 不要求 manifest 或 output-dir。旧的 dry-run 仍不得读取 cookie。

- [ ] **Step 7: 运行视频模块现有和新增测试**

Run: `py -m unittest tests.test_generate_videos -v`

Expected: PASS；并发始终不超过 2，默认轮询 60 秒，新提交间隔 15 秒，状态原子替换和 poster 容错保持通过。

- [ ] **Step 8: 提交视频门禁和频率**

```powershell
git add scripts/generate_videos.py tests/test_generate_videos.py
git commit -m "feat: gate and throttle identity-safe video jobs"
```

---

### Task 7: 视频首中尾身份 QA 与单任务重试

**Files:**
- Modify: `scripts/identity_qa.py`
- Modify: `scripts/generate_videos.py:543-703`
- Modify: `tests/test_identity_qa.py`
- Modify: `tests/test_generate_videos.py`

**Interfaces:**
- Consumes: 下载完成的 MP4、对应 `SceneCast`、批准关键帧和 canonical baseline。
- Produces: `extract_video_frame(path: Path, fraction: float, output: Path) -> Path`
- Produces: `evaluate_frame_identity(image: Path, expected: SceneCast, approved_keyframe: Path, identity_manifest: Path, model_dir: Path, thresholds: IdentityThresholds) -> dict[str, Any]`
- Produces: `evaluate_video_clip(path: Path, expected: SceneCast, approved_keyframe: Path, identity_manifest: Path, model_dir: Path, thresholds: IdentityThresholds) -> dict[str, Any]`
- Produces: `apply_identity_outcome(entry: dict[str, Any], result: dict[str, Any], *, max_identity_retries: int = 2) -> str`
- Produces: `run_batch(..., identity_evaluator=..., max_identity_retries: int = 2)`

- [ ] **Step 1: 写首中尾采样、换脸拒绝和单任务重试测试**

```python
from scripts.build_609_quality_v2 import CastMember, SceneCast
from scripts import generate_videos as video_module
from scripts import identity_qa as module


def expected_scene() -> SceneCast:
    return SceneCast(
        (CastMember("zeng_xian", "prime", 1, "lead"),),
        "required",
        "none",
    )


class IdentityQaVideoTests(unittest.TestCase):
    def test_video_identity_uses_ten_fifty_ninety_percent_frames(self) -> None:
        with mock.patch.object(
            module,
            "extract_video_frame",
            side_effect=lambda path, fraction, output: output,
        ) as extract, mock.patch.object(
            module,
            "evaluate_frame_identity",
            return_value={"status": "approved", "issues": []},
        ):
            report = module.evaluate_video_clip(
                Path("clip.mp4"),
                expected_scene(),
                Path("approved.png"),
                Path("identity.json"),
                Path("models"),
                module.IdentityThresholds(),
            )
        self.assertEqual(
            [call.args[1] for call in extract.call_args_list],
            [0.1, 0.5, 0.9],
        )
        self.assertEqual(report["status"], "approved")


class VideoIdentityRetryTests(unittest.TestCase):
    def test_video_swap_rejects_clip_and_retry_is_per_task(self) -> None:
        retry_entry = {
            "task": "609_s060",
            "job_id": "old-job",
            "status": "identity_checking",
            "identity_retry_count": 0,
        }
        approved_entry = {
            "task": "609_s001",
            "job_id": "job-609_s001",
            "status": "done",
            "identity_retry_count": 0,
        }
        action = video_module.apply_identity_outcome(
            retry_entry,
            {"status": "rejected", "issues": ["role_swap"]},
            max_identity_retries=2,
        )
        self.assertEqual(action, "retry")
        self.assertEqual(retry_entry["status"], "identity_rejected")
        self.assertEqual(retry_entry["identity_retry_count"], 1)
        self.assertEqual(approved_entry["job_id"], "job-609_s001")
        self.assertEqual(approved_entry["status"], "done")

        action = video_module.apply_identity_outcome(
            retry_entry,
            {"status": "approved", "issues": []},
            max_identity_retries=2,
        )
        self.assertEqual(action, "done")
        self.assertEqual(retry_entry["status"], "done")
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `py -m unittest tests.test_identity_qa.IdentityQaVideoTests.test_video_identity_uses_ten_fifty_ninety_percent_frames tests.test_generate_videos.VideoIdentityRetryTests.test_video_swap_rejects_clip_and_retry_is_per_task -v`

Expected: FAIL，提示视频采样或身份重试接口不存在。

- [ ] **Step 3: 用 FFmpeg 抽取 10%、50%、90% 帧**

`extract_video_frame()` 先通过 `probe_media()` 读取 duration，然后执行：

```python
ffmpeg -y -hide_banner -loglevel error \
  -ss <duration * fraction> -i <clip> \
  -frames:v 1 <temporary.png>
```

帧文件只写 `video_api/C/identity_frames/`，不进入会话。输出 PNG 必须可解码且大于 1024 bytes。

- [ ] **Step 4: 合并三帧身份结论**

每帧执行 canonical 身份匹配，并与批准关键帧的角色数量、角色集合和主次关系比较。三帧全部 approved 才是 `approved`；任一 wrong role、换脸、重复脸、required role 缺失或不合理新增人物为 `rejected`；仅采样框不确定为 `review_required`，不得进入组装。`identity_visibility=hidden` 的镜头跳过 required-role 匹配，但仍检查清晰额外人脸是否超过 `allowed_extra_people`；0 张或范围内的人脸可自动 approved，检测不确定才 review_required。

- [ ] **Step 5: 将身份 QA 状态接入视频状态机**

下载成功后写入 `status=identity_checking`，再执行 evaluator：

- `approved`: 写 `status=done` 和 `identity_qa`。
- `rejected` 或 `review_required`: 写 `status=identity_rejected`、`identity_qa` 和 `identity_retry_count += 1`。
- 未达到 `max_identity_retries=2` 时只重新提交该任务，且使用新 job；旧 job 不再复用。
- 已批准的其他任务不重新提交。

所有失败和重试记录保留 `job_history`，状态文件不得包含视频 data URL、cookie 或帧图片 base64。

- [ ] **Step 6: 运行视频相关全量测试**

Run: `py -m unittest tests.test_identity_qa tests.test_generate_videos -v`

Expected: PASS。

- [ ] **Step 7: 提交视频身份 QA**

```powershell
git add scripts/identity_qa.py scripts/generate_videos.py tests/test_identity_qa.py tests/test_generate_videos.py
git commit -m "feat: verify character identity in generated clips"
```

---

### Task 8: C-only 组装与最终硬性验收

**Files:**
- Modify: `scripts/assemble_video.py:127-189`
- Modify: `scripts/assemble_video.py:370-638`
- Modify: `scripts/validate_final_outputs.py`
- Modify: `tests/test_assemble_video.py`
- Modify: `tests/test_validate_final_outputs.py`

**Interfaces:**
- Consumes: v2 `shots.csv`、`video_C_v2.csv`、`approved_keyframes.json`、`video_api/C/_video_state.json`、WAV、SRT。
- Produces: `load_approved_keyframes(path: Path) -> dict[str, dict[str, Any]]`
- Produces: `validate_video_identity_state(path: Path, expected_names: set[str]) -> dict[str, Any]`
- Produces: `validate_assembly_evidence(root: Path, version: str) -> dict[str, Any]`
- Produces: `assemble_version(..., video_manifest: Path | None = None, approved_keyframes: Path | None = None, identity_state: Path | None = None) -> dict[str, Any]`
- Produces: `validate_final(..., expected_frames: int | None = None) -> dict[str, Any]`
- Produces: `validate_outputs(*, output_dir: Path, assembly_root: Path, versions: dict[str, tuple[int, int]], expected_duration_sec: float, prefix: str | None = None, output_names: dict[str, str] | None = None, expected_frames: int | None = None, v1_hash_report: Path | None = None, width: int = 1920, height: int = 1080, fps: int = 30, duration_tolerance: float = 0.05) -> dict[str, Any]`
- Produces: `validate_report_values(report: dict[str, Any], *, expected_api: int, expected_local: int, expected_frames: int) -> dict[str, Any]`
- Produces: `count_video_frames(path: Path) -> int`
- Produces: `_output_path(output_dir: Path, version: str, prefix: str | None, output_names: dict[str, str] | None) -> Path`
- Produces: `_verify_v1_hashes(report_path: Path, expected_hashes: dict[str, str]) -> bool`

- [ ] **Step 1: 写 v2 25/50、批准哈希、视频身份状态和 13806 帧测试**

```python
from scripts import build_609_quality_v2 as builder


class V2AssemblyTests(unittest.TestCase):
    def test_real_v2_c_plan_has_25_api_and_50_local_shots(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            builder.write_production(
                root,
                Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                460.18,
            )
            shots = module.load_shots(root / "shots.csv")
            selected = module.load_selected_api_shots(root / "video_C_v2.csv")
            plan = module.build_render_plan(
                shots,
                selected,
                root / "video_api" / "C",
                root / "keyframes",
                fps=30,
            )
        self.assertEqual(sum(item["mode"] == "api" for item in plan), 25)
        self.assertEqual(sum(item["mode"] == "local" for item in plan), 50)
        self.assertEqual(sum(item["frames"] for item in plan), 13806)

    def test_assembly_rejects_video_without_identity_approval(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_path = root / "_video_state.json"
            state_path.write_text(
                json.dumps(
                    {
                        "609_s060": {
                            "status": "identity_rejected",
                            "identity_qa": {"status": "rejected"},
                        }
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "identity"):
                module.validate_video_identity_state(state_path, {"609_s060"})


class V2FinalValidationTests(unittest.TestCase):
    def test_c_only_validation_requires_exact_frame_count(self) -> None:
        result = module.validate_report_values(
            {
                "api_clips": 25,
                "local_clips": 50,
                "frames": 13806,
                "expected_duration_sec": 460.18,
            },
            expected_api=25,
            expected_local=50,
            expected_frames=13806,
        )
        self.assertTrue(result["ready"])
        with self.assertRaisesRegex(ValueError, "frame count"):
            module.validate_report_values(
                {
                    "api_clips": 25,
                    "local_clips": 50,
                    "frames": 13805,
                    "expected_duration_sec": 460.18,
                },
                expected_api=25,
                expected_local=50,
                expected_frames=13806,
            )

    def test_c_output_name_can_be_independent_of_v1_prefix(self) -> None:
        output = module._output_path(
            Path("final"),
            "C",
            "第609集_夏言的死穴",
            {"C": "第609集_夏言的死穴_C_v2.mp4"},
        )
        self.assertEqual(output, Path("final") / "第609集_夏言的死穴_C_v2.mp4")

    def test_v1_hash_report_must_match_all_expected_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "v1_hash_check.json"
            report.write_text(
                json.dumps(
                    {
                        "ready": True,
                        "versions": {
                            "A": {"sha256": "a" * 64},
                            "B": {"sha256": "b" * 64},
                            "C": {"sha256": "c" * 64},
                        },
                    }
                ),
                encoding="utf-8",
            )
            self.assertTrue(
                module._verify_v1_hashes(
                    report,
                    {"A": "a" * 64, "B": "b" * 64, "C": "c" * 64},
                )
            )
            self.assertFalse(
                module._verify_v1_hashes(
                    report,
                    {"A": "a" * 64, "B": "0" * 64, "C": "c" * 64},
                )
            )
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `py -m unittest tests.test_assemble_video.V2AssemblyTests tests.test_validate_final_outputs.V2FinalValidationTests -v`

Expected: FAIL，提示 v2 evidence 或帧数验收接口不存在。

- [ ] **Step 3: 增加 v2 组装显式入口**

CLI 增加：

```text
--video-manifest PATH
--approved-keyframes PATH
--identity-state PATH
```

不指定这些参数时，保持 v1 原有 A/B/C 行为。v2 命令必须明确传入：

```powershell
py scripts/assemble_video.py `
  --root productions/609_quality_v2 `
  --version C `
  --api-source-version C `
  --video-manifest productions/609_quality_v2/video_C_v2.csv `
  --approved-keyframes productions/609_quality_v2/keyframes/qa/approved_keyframes.json `
  --identity-state productions/609_quality_v2/video_api/C/_video_state.json `
  --audio srts_continued_audio/audio/第609集_夏言的死穴.wav `
  --subtitle srts_continued_audio/srts/第609集_夏言的死穴.srt `
  --output productions/609_quality_v2/final/第609集_夏言的死穴_C_v2.mp4 `
  --work-dir productions/609_quality_v2/assembly/C `
  --fps 30
```

组装预检必须先确认：

- 60 个批准场景均存在且哈希一致。
- 25 个 API 名称严格等于 `EXPECTED_C_SHOTS`。
- 每个 API task 的 `_video_state.json` 状态为 `done` 且 `identity_qa.status=approved`。
- 50 个本地 shot 的 asset 都来自批准关键帧。

`assemble_version()` 只在 `approved_keyframes` 和 `identity_state` 同时传入时启用 v2 门禁。它先调用 `load_approved_keyframes()` 建立按 `path` 和 `name` 双索引，验证 60 项均为 approved 且 SHA-256 与文件一致；再调用 `validate_video_identity_state()` 验证 25 个 API 名称、`done` 状态和 `identity_qa.status=approved`；最后逐个重写本地 shot 的 asset 为批准清单中的路径。`validate_assembly_evidence()` 检查 `_assembly_report.json` 的状态、帧数、25/50 计数和输入证据哈希，缺失或多余的任务都拒绝。

- [ ] **Step 4: 实现帧数和 0.05 秒最终验收**

```python
def count_video_frames(path: Path) -> int:
    result = subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-hide_banner",
            "-i",
            str(path),
            "-map",
            "0:v:0",
            "-c:v",
            "rawvideo",
            "-f",
            "null",
            "-progress",
            "pipe:1",
            "-",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode:
        raise ValueError(result.stderr[-4000:])
    frames = [
        int(line.partition("=")[2])
        for line in result.stdout.splitlines()
        if line.startswith("frame=")
    ]
    if not frames:
        raise ValueError(f"could not count video frames: {path}")
    return frames[-1]
```

`validate_final()` 在现有媒体检查后调用 `count_video_frames()`；若传入 `expected_frames`，实际解码帧数必须严格相等，并从 assembly report 读取 `api_clips=25`、`local_clips=50` 和计划帧数，再用 `validate_report_values()` 校验三者一致。最终检查固定为 `1920x1080`、30fps、13806 帧、H.264/AAC、`abs(duration - 460.18) <= 0.05`、完整解码无错误、C-only `25/50`。v1 文件哈希验证只读取和比较，不重写。

`_output_path()` 的规则固定为：优先使用 `output_names[version]`，否则使用 `f"{prefix}_{version}.mp4"`；v2 C 版必须传 `output_names={"C": "第609集_夏言的死穴_C_v2.mp4"}`。`_verify_v1_hashes()` 读取 Step 2 的 `v1_hash_check.json`，要求 `ready=true` 且 A/B/C 三个 SHA-256 全部匹配固定值；最终 C-only 报告写入 `v1_hashes_unchanged=true`。

最终验收 CLI 增加可重复参数 `--versions C`、`--output-name C=文件名`、`--expected-api C=25`、`--expected-local C=50`、`--expected-frames 13806` 和 `--v1-hash-report PATH`。省略 `--versions` 时保持 v1 的 A/B/C 默认集合；省略 `--output-name` 时继续使用 `--prefix`。

固定常量必须写在 `validate_final_outputs.py`：

```python
V1_HASHES = {
    "A": "b1d12cb62c8b95c9063c760cb9edd8a7a0b89b0f31c4e66f7982a794e9ada31b",
    "B": "22c04d50b4073e19caaccabd5f26db30105fba2e9942c04241605f8386ca5723",
    "C": "ed36e46a3d03180837a663db39164b9b250983af5ba16f1c0915d0132649c10d",
}
```

- [ ] **Step 5: 写出 C-only 最终验收报告**

`_final_validation.json` 不再强制包含 A/B，而是：

```json
{
  "ready": true,
  "versions": {
    "C": {
      "status": "valid",
      "output": "productions/609_quality_v2/final/第609集_夏言的死穴_C_v2.mp4",
      "sha256": "64-hex",
      "frames": 13806,
      "api_clips": 25,
      "local_clips": 50,
      "duration_sec": 460.2
    }
  },
  "v1_hashes_unchanged": true
}
```

- [ ] **Step 6: 运行组装与最终验收测试**

Run: `py -m unittest tests.test_assemble_video tests.test_validate_final_outputs -v`

Expected: PASS；v1 原有测试和 v2 新增测试同时通过。

- [ ] **Step 7: 提交 C-only 验收**

```powershell
git add scripts/assemble_video.py scripts/validate_final_outputs.py tests/test_assemble_video.py tests/test_validate_final_outputs.py
git commit -m "feat: assemble and validate C-only identity v2"
```

---

### Task 9: v2 进度落盘与运行手册

**Files:**
- Modify: `scripts/sync_production_progress.py`
- Modify: `tests/test_sync_production_progress.py`
- Create: `docs/609_QUALITY_VIDEO_PIPELINE_V2.md`

**Interfaces:**
- Consumes: `keyframes/qa/_qa_report.json`、`approved_keyframes.json`、`video_api/C/_video_state.json`、`assembly/C/_assembly_report.json`、`final/_final_validation.json`。
- Produces: `sync_progress(..., versions: tuple[str, ...] | None = None) -> dict[str, Any]`
- Produces: v2 `PROGRESS.json` 和 `PROGRESS.md`，默认只统计 C。

- [ ] **Step 1: 写 v2 C-only 进度测试**

以下方法加入已有 `SyncProductionProgressTests` 类：

```python
def write_v2_progress_fixture(root: Path, *, done: int, total: int) -> None:
    from scripts.build_609_quality_v2 import EXPECTED_C_SHOTS

    if total != len(EXPECTED_C_SHOTS):
        raise ValueError("v2 progress fixture must use the 25-shot C contract")
    root.mkdir(parents=True, exist_ok=True)
    (root / "video_C_v2.csv").write_text(
        "name,prompt,duration,size,ref_image\n"
        + "".join(
            f"{name},prompt,5,1920x1080,keyframes/{name}.png\n"
            for name in EXPECTED_C_SHOTS
        ),
        encoding="utf-8-sig",
    )
    (root / "keyframes").mkdir()
    (root / "keyframes" / "qa").mkdir()
    (root / "keyframes" / "qa" / "approved_keyframes.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "scenes": [
                    {"scene_id": f"{index:02d}", "status": "approved"}
                    for index in range(1, 61)
                ],
            }
        ),
        encoding="utf-8",
    )
    api = root / "video_api" / "C"
    api.mkdir(parents=True)
    state = {}
    for index, name in enumerate(EXPECTED_C_SHOTS):
        completed = index < done
        state[name] = {
            "task": name,
            "job_id": f"job-{index + 1:03d}",
            "status": "done" if completed else "queued",
            "identity_qa": {
                "status": "approved" if completed else "pending"
            },
        }
    (api / "_video_state.json").write_text(
        json.dumps(state),
        encoding="utf-8",
    )


class SyncProductionProgressTests(unittest.TestCase):
    def test_v2_progress_uses_approved_keyframes_and_c_only_state(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_v2_progress_fixture(root, done=7, total=25)
            progress = module.sync_progress(
                root,
                versions=("C",),
                updated_at="2026-11-29T21:00:00+08:00",
            )
            self.assertEqual(progress["pipeline_version"], 2)
            self.assertEqual(progress["keyframes"]["approved"], 60)
            self.assertEqual(progress["video_jobs"]["done"], 7)
            self.assertEqual(progress["video_expected_tasks"], 25)
            self.assertNotIn("A", progress["assembly"])
            self.assertNotIn("B", progress["assembly"])
            markdown = (root / "PROGRESS.md").read_text(encoding="utf-8")
            self.assertIn("C: 25 API + 50 local", markdown)
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `py -m unittest tests.test_sync_production_progress.SyncProductionProgressTests.test_v2_progress_uses_approved_keyframes_and_c_only_state -v`

Expected: FAIL，提示 `versions` 参数不存在。

- [ ] **Step 3: 实现 v2 自动识别和状态汇总**

当 root 存在 `video_C_v2.csv` 时自动使用 C-only 规则：

```python
if versions is None:
    versions = ("C",) if (root / "video_C_v2.csv").exists() else ("A", "B", "C")
video_manifest = root / "video_C_v2.csv"
video_state = root / "video_api" / "C" / "_video_state.json"
approved = root / "keyframes" / "qa" / "approved_keyframes.json"
```

进度至少记录：

```json
{
  "pipeline_version": 2,
  "identity_roles": 8,
  "keyframes": {"expected": 60, "approved": 60},
  "video_jobs": {"submitted": 0, "done": 0, "active": 0, "failed": 0},
  "video_expected_tasks": 25,
  "assembly": {"C": null},
  "timeline": {"shots": 75, "api": 25, "local": 50, "duration_sec": 460.18},
  "final_validation": {"ready": false}
}
```

状态值只使用 `pending`、`in_progress`、`awaiting_review`、`blocked_auth`、`attention_required`、`production_complete`。不记录 cookie，不写图片内容。

- [ ] **Step 4: 写 v2 运行手册**

`docs/609_QUALITY_VIDEO_PIPELINE_V2.md` 必须包含以下章节和精确命令：

```text
1. 环境与模型固定版本
2. 张璁来源与 canonical head 人工确认
3. 8 人身份基线
4. 3 张 pilot
5. 60 张关键帧
6. 关键帧 QA 与人工批准
7. C 版 25 个视频任务
8. cookie 环境变量与中断恢复
9. 首中尾视频身份 QA
10. C-only 组装和最终验收
11. 失败恢复矩阵
12. 安全规则：禁止图片、base64、data URL、截图进入会话
```

手册中的 cookie 命令必须只引用 `$env:TELEAPI_VIDEO_SESSION`，不得出现任何真实 cookie 值。

- [ ] **Step 5: 运行进度测试**

Run: `py -m unittest tests.test_sync_production_progress -v`

Expected: PASS，v1 A/B/C 测试和 v2 C-only 测试都通过。

- [ ] **Step 6: 提交进度与文档**

```powershell
git add scripts/sync_production_progress.py tests/test_sync_production_progress.py docs/609_QUALITY_VIDEO_PIPELINE_V2.md
git commit -m "docs: add identity v2 production runbook"
```

---

### Task 10: 执行 v2 生产并交付 C 版

**Files:**
- Runtime: `productions/609_quality_v2/identity/`
- Runtime: `productions/609_quality_v2/references/`
- Runtime: `productions/609_quality_v2/keyframes/`
- Runtime: `productions/609_quality_v2/video_api/C/`
- Runtime: `productions/609_quality_v2/assembly/C/`
- Runtime: `productions/609_quality_v2/final/`

**Interfaces:**
- Consumes: Task 1-9 已完成且全部测试通过。
- Produces: 8 人身份包、60 张 approved 关键帧、25 个 approved API 视频、50 个本地运镜片段、最终 C 版 MP4 和完整报告。

- [ ] **Step 1: 运行全部相关单元测试**

Run:

```powershell
py -m unittest `
  tests.test_generate_images `
  tests.test_generate_videos `
  tests.test_build_609_quality_v2 `
  tests.test_identity_qa `
  tests.test_keyframe_qa `
  tests.test_assemble_video `
  tests.test_validate_final_outputs `
  tests.test_sync_production_progress -v
```

Expected: PASS。任一失败停止，不进入 API 阶段。

- [ ] **Step 2: 验证模型、输入音频和 v1 哈希**

```powershell
py scripts/identity_qa.py models --model-dir tmp/identity_models
py scripts/validate_final_outputs.py `
  --output-dir productions/609_quality_v1/final `
  --assembly-root productions/609_quality_v1/assembly `
  --prefix 第609集_夏言的死穴 `
  --duration 460.18 `
  --report productions/609_quality_v2/v1_hash_check.json
```

Expected: 模型校验通过；v1 三个文件哈希与固定值一致。

- [ ] **Step 3: 初始化 v2 manifest、场景 cast 与参考清单**

```powershell
py scripts/build_609_quality_v2.py init `
  --root productions/609_quality_v2 `
  --qa srts_continued_audio/qa/第609集_夏言的死穴.json `
  --srt srts_continued_audio/srts/第609集_夏言的死穴.srt `
  --duration 460.18
```

Expected: `_plan_report.json` 显示 `keyframes=60`、`pilot=3`、`video_C=25`、`shots=75`、`duration=460.18`；`keyframes.csv` 的参考路径已固定，实际参考板尚未生成；不调用视频 API。

- [ ] **Step 4: 生成并人工确认张璁 canonical head**

```powershell
if (-not $env:TELEAPI_DRAW_API_KEY) { throw "TELEAPI_DRAW_API_KEY is required" }
py scripts/generate_images.py `
  --manifest productions/609_quality_v2/identity/zhang_cong_head.csv `
  --output-dir assets/character_heads `
  --state-file assets/character_heads/_generation_state.jsonl `
  --min-interval 15
```

Expected: 只在 `zhang_cong_elder` 缺失或身份变化时生成；生成完成后操作员在本机确认五官轮廓与历史画像一致。确认后重新运行：

```powershell
py scripts/build_609_quality_v2.py identity `
  --root productions/609_quality_v2 `
  --model-dir tmp/identity_models
```

Expected: 8 个 canonical head、8 个 face crop、完整 8x8 similarity matrix、`identity_baseline_report.json` 全部写出。同时 `references/_reference_manifest.json` 与所有非空 cast 的参考图必须写出，`keyframes.csv` 中每个非空 `ref_image` 都必须存在。

- [ ] **Step 5: 执行三张 pilot 并停点验收**

```powershell
py scripts/generate_images.py `
  --manifest productions/609_quality_v2/pilot_keyframes.csv `
  --output-dir productions/609_quality_v2/keyframes `
  --state-file productions/609_quality_v2/keyframes/_generation_state.jsonl `
  --min-interval 15

py scripts/keyframe_qa.py `
  --manifest productions/609_quality_v2/pilot_keyframes.csv `
  --image-dir productions/609_quality_v2/keyframes `
  --output-dir productions/609_quality_v2/keyframes/qa_pilot `
  --scene-casts productions/609_quality_v2/scene_casts.json `
  --identity-manifest productions/609_quality_v2/identity/identity_manifest.json `
  --models-dir tmp/identity_models

$pilot = Get-Content -Raw `
  productions/609_quality_v2/keyframes/qa_pilot/_qa_report.json |
  ConvertFrom-Json
if (($pilot.images | Where-Object { $_.status -ne "approved" }).Count -gt 0) {
  throw "pilot keyframe QA failed; stop batch generation"
}
```

Expected: 三张全部输出尺寸 1920x1080；API 接受 `ref_b64`；required 角色匹配；参考板布局没有被复制进成图；人脸数与剧情一致。

任一条件失败时必须停止：

- API 拒绝或忽略 `ref_b64`。
- 场景 18 的曾铣身份不匹配。
- 场景 45 的严世蕃或陆炳缺失、错配。
- 场景 58 四人缺失、错配或出现第五张清晰主角脸。
- 参考板网格、分区或排版被复制进目标图。
- 输出不是 1920x1080。

修复问题后只能重新跑三张 pilot，不得直接放行 60 张。

- [ ] **Step 6: 生成全部 60 张关键帧**

```powershell
py scripts/generate_images.py `
  --manifest productions/609_quality_v2/keyframes.csv `
  --output-dir productions/609_quality_v2/keyframes `
  --state-file productions/609_quality_v2/keyframes/_generation_state.jsonl `
  --min-interval 15
```

Expected: 60 张图片全部存在，且状态为 `success`、`replaced` 或基于相同身份的 `skipped`。不得出现 prompt 或参考图变化后的静默 `skipped`。

- [ ] **Step 7: 运行关键帧身份 QA**

```powershell
py scripts/keyframe_qa.py `
  --manifest productions/609_quality_v2/keyframes.csv `
  --image-dir productions/609_quality_v2/keyframes `
  --output-dir productions/609_quality_v2/keyframes/qa `
  --scene-casts productions/609_quality_v2/scene_casts.json `
  --identity-manifest productions/609_quality_v2/identity/identity_manifest.json `
  --models-dir tmp/identity_models `
  --approved-path productions/609_quality_v2/keyframes/qa/approved_keyframes.json
```

Expected: `approved_keyframes.json` 包含 60 项。只有 `review_required` 可在本机人工审核后写入 `manual_approvals.json`；`rejected` 必须重新生成对应场景并重跑 QA。

- [ ] **Step 8: 预检 C 版 25 个视频任务**

```powershell
py scripts/generate_videos.py `
  --manifest productions/609_quality_v2/video_C_v2.csv `
  --output-dir productions/609_quality_v2/video_api/C `
  --approved-keyframes productions/609_quality_v2/keyframes/qa/approved_keyframes.json `
  --preflight
```

Expected: `tasks=25`、所有参考图来自 approved 清单、尺寸 1920x1080、duration 只使用 5/10/15/20/30 秒、prompt 不超过 500 字符。此步骤不读取 cookie。

- [ ] **Step 9: 在当前进程环境中重验 cookie**

调用方先从外部把最新会话注入当前进程，不在命令行参数、脚本、文件或日志中出现其值：

```powershell
if (-not $env:TELEAPI_VIDEO_SESSION) {
  throw "TELEAPI_VIDEO_SESSION is not set in the current process"
}
py scripts/generate_videos.py --check-session
```

Expected: `logged_in=true`。如果为 false、401、超时或响应不确定，视频阶段进入 `blocked_auth`，不提交新任务。

- [ ] **Step 10: 执行 C 版 25 个视频任务**

```powershell
py scripts/generate_videos.py `
  --manifest productions/609_quality_v2/video_C_v2.csv `
  --output-dir productions/609_quality_v2/video_api/C `
  --state-file productions/609_quality_v2/video_api/C/_video_state.json `
  --approved-keyframes productions/609_quality_v2/keyframes/qa/approved_keyframes.json `
  --max-concurrent 2 `
  --poll-interval 60 `
  --min-submit-interval 15 `
  --job-timeout 7200
```

Expected: 最多 2 个 active job，轮询间隔 60 秒，新提交间隔至少 15 秒。每个下载视频都经过首中尾身份 QA，最终 25 个任务均为 `done` 且 `identity_qa.status=approved`。

中断恢复只重新运行同一命令。已有 job id 只查询；`submission_unknown` 必须人工核对服务端后才可改成明确状态。

- [ ] **Step 11: 组装 C 版最终视频**

```powershell
py scripts/assemble_video.py `
  --root productions/609_quality_v2 `
  --version C `
  --api-source-version C `
  --video-manifest productions/609_quality_v2/video_C_v2.csv `
  --approved-keyframes productions/609_quality_v2/keyframes/qa/approved_keyframes.json `
  --identity-state productions/609_quality_v2/video_api/C/_video_state.json `
  --audio srts_continued_audio/audio/第609集_夏言的死穴.wav `
  --subtitle srts_continued_audio/srts/第609集_夏言的死穴.srt `
  --output productions/609_quality_v2/final/第609集_夏言的死穴_C_v2.mp4 `
  --work-dir productions/609_quality_v2/assembly/C `
  --fps 30
```

Expected: 75 个片段全部组装完成，25 API + 50 local，13806 帧，容器时长 460.20 秒，相对 460.18 秒误差 0.02 秒。

- [ ] **Step 12: 执行最终硬性验收**

```powershell
py scripts/validate_final_outputs.py `
  --output-dir productions/609_quality_v2/final `
  --assembly-root productions/609_quality_v2/assembly `
  --versions C `
  --output-name C=第609集_夏言的死穴_C_v2.mp4 `
  --expected-api C=25 `
  --expected-local C=50 `
  --expected-frames 13806 `
  --duration 460.18 `
  --duration-tolerance 0.05 `
  --v1-hash-report productions/609_quality_v2/v1_hash_check.json `
  --report productions/609_quality_v2/final/_final_validation.json
```

Expected: `ready=true`；1920x1080、30fps、H.264/AAC、13806 帧、完整解码、25/50、v1 哈希不变。

- [ ] **Step 13: 落盘进度并给出交付摘要**

```powershell
py scripts/sync_production_progress.py `
  --root productions/609_quality_v2 `
  --versions C
```

Expected: `PROGRESS.json` 和 `PROGRESS.md` 显示：

```text
identity roles: 8/8
keyframes approved: 60/60
video jobs: 25/25 done, 0 failed
assembly: C complete, 25 API + 50 local
final validation: ready
phase: production_complete
```

最终报告只提供文件路径、哈希、媒体参数、QA 汇总和失败历史，不在会话中展示图片。

---

## 规格覆盖自审

**1. Spec coverage**

- 60 张关键帧与 3 张 pilot：Task 3、5、10。
- 8 个 canonical identity、张璁来源和身份包：Task 2、3、4、10。
- 显式 cast、partial/hidden 和 18 种以上参考组合：Task 3。
- canonical baseline 完成后生成参考板，并将张璁只生成任务隔离：Task 3、4、10。
- 图片 `ref_b64`、裸 base64、8 MiB、幂等和脱敏：Task 1。
- YuNet/SFace 固定模型、五点对齐、CPU、本地 fixture 和完整 pairwise matrix：Task 4。
- 身份 QA、人工复核、批准清单门禁：Task 5。
- C 版 25 个 API 镜头、批准清单预检、cookie 仅环境变量、低频与恢复：Task 6。
- 视频首中尾身份 QA 和单任务重试：Task 7。
- C-only 25/50、13806 帧、0.05 秒、完整解码和 v1 不变：Task 8。
- 安全、进度、文档和最终执行：Task 9、10。

**2. Placeholder scan**

- 不使用占位标记、未定义接口或含糊的跨任务转述。
- 所有测试步骤给出实际测试名、命令和预期结果。
- 所有运行时密钥只引用 `$env:TELEAPI_VIDEO_SESSION`，不包含真实值。
- 所有生成图片只写磁盘，不进入会话。

**3. Type consistency**

- 图片参考统一使用 `ref_image` 和 `ref_b64`。
- 人物场景统一使用 `SceneCast`、`CastMember`、`role_id`、`stage_id`、`screen_order`、`prominence`。
- 关键帧批准统一使用 `approved_keyframes.json` 和 `sha256`。
- 视频任务身份统一由 `video_task_identity()` 生成，恢复逻辑比较同一组键。
- C 版任务集合统一由 `EXPECTED_C_SHOTS` 和 `video_C_v2.csv` 锁定。
- C 版最终文件名由 `output_names["C"]` 锁定，v1 哈希证据由 `v1_hash_report` 锁定。

---

## 执行交接

执行本计划时，必须先读取本计划和规格：

```text
docs/superpowers/specs/2026-11-29-609-character-identity-v2-design.md
docs/superpowers/plans/2026-11-29-609-character-identity-v2.md
```

推荐按任务逐次提交，并在 Task 3、Task 5、Task 10 Step 5 设置人工检查点。任何 API、模型哈希、身份匹配或最终媒体失败都不得通过降低阈值或切换版本绕过。

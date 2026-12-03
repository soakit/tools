from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import http.client
import io
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageOps, UnidentifiedImageError

try:
    from scripts.teleapi_credentials import load_draw_api_key
except ImportError:  # Direct CLI execution puts scripts/ first on sys.path.
    from teleapi_credentials import load_draw_api_key  # type: ignore[no-redef]

API_URL = "https://ai01.teleapi.top/draw-api/v1/images/generations"
MODEL = "xiadeng-image-1"
MAX_PROMPT_CHARS = 500
MAX_NEGATIVE_PROMPT_CHARS = 200
ALLOWED_SIZES = {
    "1*1",
    "9*16",
    "16*9",
    "2K",
    "2048*2048",
    "2048*1080",
    "1920*1080",
    "4K",
    "4096*4096",
    "3840*2160",
    "2160*3840",
}
EXPLICIT_PIXEL_SIZES = {
    value: tuple(int(part) for part in value.split("*"))
    for value in ALLOWED_SIZES
    if "*" in value and all(int(part) >= 128 for part in value.split("*"))
}
RETRYABLE_HTTP_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 520, 522, 524}
MAX_REFERENCE_B64_CHARS = 8 * 1024 * 1024
REFERENCE_MAX_EDGE = 1536
IMAGE_USER_AGENT = "Ming609Production/2.0 (Windows NT 10.0; Win64; x64)"
MIN_IMAGE_REQUEST_INTERVAL = 15.0
MAX_CHARACTER_NETWORK_ATTEMPTS = 3
REFERENCE_BACKGROUND_RGB = (31, 34, 38)


class GenerationError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        retryable: bool = True,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.retry_after = retry_after


class RequestPacer:
    def __init__(
        self,
        min_interval: float = MIN_IMAGE_REQUEST_INTERVAL,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.min_interval = min_interval
        self.clock = clock
        self.sleep = time.sleep if sleep is None else sleep
        self._last_finished: float | None = None
        self._lock = threading.Lock()

    def remaining_delay(self) -> float:
        with self._lock:
            if self._last_finished is None:
                return 0.0
            return max(
                0.0,
                self.min_interval - (self.clock() - self._last_finished),
            )

    def before_request(self) -> None:
        remaining = self.remaining_delay()
        if remaining > 0:
            self.sleep(remaining)

    def after_response(self) -> None:
        with self._lock:
            self._last_finished = self.clock()

    @property
    def last_finished(self) -> float | None:
        return self._last_finished

    def wait_before_retry(self, minimum_delay: float) -> None:
        delay = max(minimum_delay, self.remaining_delay())
        self.sleep(delay)
        with self._lock:
            self._last_finished = None


def validate_image_request(
    prompt: str,
    negative_prompt: str = "",
    size: str = "1920*1080",
) -> None:
    if not prompt.strip():
        raise ValueError("prompt must not be empty")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise ValueError(
            f"prompt exceeds the model 500-character limit: {len(prompt)} characters"
        )
    if len(negative_prompt) > MAX_NEGATIVE_PROMPT_CHARS:
        raise ValueError(
            "negative prompt exceeds the model 200-character limit: "
            f"{len(negative_prompt)} characters"
        )
    if size not in ALLOWED_SIZES:
        allowed = ", ".join(sorted(ALLOWED_SIZES))
        raise ValueError(f"Unsupported size {size!r}; allowed: {allowed}")



@dataclass(frozen=True)
class GenerationTask:
    name: str
    prompt: str
    size: str
    output: Path
    negative_prompt: str = ""
    ref_image: Path | None = None


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def prepare_reference_base64(
    path: Path,
    *,
    max_b64_chars: int = MAX_REFERENCE_B64_CHARS,
) -> tuple[str, dict[str, Any]]:
    if not path.is_file():
        raise GenerationError(f"missing reference image: {path}", retryable=False)
    try:
        with Image.open(path) as source:
            source.load()
            image = ImageOps.exif_transpose(source)
    except (UnidentifiedImageError, OSError, ValueError) as error:
        raise GenerationError(
            f"invalid reference image {path}: {error}", retryable=False
        ) from error
    original_size = image.size
    original_mode = image.mode
    alpha = image.getchannel("A") if "A" in image.getbands() else None
    opaque_pixel_count = (
        sum(value > 0 for value in alpha.get_flattened_data())
        if alpha
        else image.width * image.height
    )
    transparent_pixel_count = image.width * image.height - opaque_pixel_count
    if image.mode != "RGB":
        background = Image.new("RGB", image.size, REFERENCE_BACKGROUND_RGB)
        if "A" in image.getbands():
            background.paste(image.convert("RGBA"), mask=image.getchannel("A"))
        else:
            background.paste(image.convert("RGB"))
        image = background
    try:
        image.thumbnail((REFERENCE_MAX_EDGE, REFERENCE_MAX_EDGE), Image.Resampling.LANCZOS)
        encoded = ""
        for edge_limit in (1536, 1280, 1024, 768, 512, 384, 256, 128, 96, 64, 32, 16):
            if max(image.size) > edge_limit:
                image.thumbnail((edge_limit, edge_limit), Image.Resampling.LANCZOS)
            for quality in (88, 82, 75, 68, 60, 50, 40, 30, 20, 10, 5, 1):
                buffer = io.BytesIO()
                image.save(buffer, format="JPEG", quality=quality, optimize=True)
                encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
                if len(encoded) <= max_b64_chars:
                    return encoded, {
                        "original_width": original_size[0],
                        "original_height": original_size[1],
                        "width": image.width,
                        "height": image.height,
                        "alpha_composite_rgb": list(REFERENCE_BACKGROUND_RGB),
                        "original_mode": original_mode,
                        "opaque_pixel_count": opaque_pixel_count,
                        "transparent_pixel_count": transparent_pixel_count,
                        "jpeg_bytes": len(buffer.getvalue()),
                        "base64_chars": len(encoded),
                        "quality": quality,
                        "compressed_sha256": _sha256_bytes(buffer.getvalue()),
                    }
    finally:
        image.close()
    raise GenerationError(
        f"reference base64 exceeds the requested cap after compression: "
        f"{len(encoded)} characters",
        retryable=False,
    )


def image_task_identity(task: GenerationTask) -> dict[str, str]:
    reference_sha256 = (
        _file_sha256(task.ref_image)
        if task.ref_image and task.ref_image.is_file()
        else ""
    )
    return {
        "prompt_sha256": _sha256_bytes(task.prompt.encode("utf-8")),
        "negative_prompt_sha256": _sha256_bytes(task.negative_prompt.encode("utf-8")),
        "size": task.size,
        "reference_sha256": reference_sha256,
    }


def _latest_generation_log(state_file: Path) -> dict[str, dict[str, Any]]:
    logs: dict[str, dict[str, Any]] = {}
    if not state_file.is_file():
        return logs
    with state_file.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                print(
                    f"warning: ignoring invalid state JSON at {state_file}:{line_number}",
                    file=sys.stderr,
                    flush=True,
                )
                continue
            if not isinstance(entry, dict):
                continue
            name = entry.get("name")
            if isinstance(name, str):
                logs[name] = entry
    return logs


def _latest_reusable_generation_log(
    state_file: Path,
) -> dict[str, dict[str, Any]]:
    logs: dict[str, dict[str, Any]] = {}
    if not state_file.is_file():
        return logs
    with state_file.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                print(
                    f"warning: ignoring invalid state JSON at {state_file}:{line_number}",
                    file=sys.stderr,
                    flush=True,
                )
                continue
            if (
                isinstance(entry, dict)
                and isinstance(entry.get("name"), str)
                and entry.get("status") in {"success", "replaced", "skipped"}
            ):
                logs[str(entry["name"])] = entry
    return logs


def _skipped_log(name: str, task: GenerationTask, width: int, height: int) -> dict[str, Any]:
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "status": "skipped",
        "name": name,
        "output": str(task.output),
        "width": width,
        "height": height,
        **image_task_identity(task),
    }


def _can_reuse_image(task: GenerationTask, logged: dict[str, Any] | None) -> bool:
    if not logged or logged.get("status") not in {"success", "replaced", "skipped"}:
        return False
    identity = image_task_identity(task)
    for key, value in identity.items():
        if logged.get(key) != value:
            return False
    if not task.output.is_file():
        return False
    try:
        width, height = validate_image_file(task.output)
    except GenerationError:
        return False
    expected_size = EXPLICIT_PIXEL_SIZES.get(task.size)
    if expected_size is not None and (width, height) != expected_size:
        return False
    return (
        logged.get("width") == width
        and logged.get("height") == height
        and logged.get("sha256", _file_sha256(task.output)) == _file_sha256(task.output)
    )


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


def _api_key() -> str:
    return load_draw_api_key()


def _error_body(error: urllib.error.HTTPError) -> str:
    try:
        body = error.read(400).decode("utf-8", errors="replace").strip()
    except Exception:
        return ""
    return _redact_generation_diagnostic(re.sub(r"\s+", " ", body))


def _request_result(
    prompt: str,
    size: str,
    timeout: float,
    negative_prompt: str = "",
    ref_b64: str = "",
) -> dict[str, Any]:
    payload = {
        "model": MODEL,
        "prompt": prompt,
        "size": size,
        "n": 1,
        "response_format": "url",
    }
    if negative_prompt:
        payload["negative_prompt"] = negative_prompt
    if ref_b64:
        payload["ref_b64"] = ref_b64
    request = urllib.request.Request(
        API_URL,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {_api_key()}",
            "Content-Type": "application/json",
            "User-Agent": IMAGE_USER_AGENT,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        body_text = _error_body(error)
        detail = f"HTTP {error.code}"
        if body_text:
            detail += f": {body_text}"
        retry_after: float | None = None
        raw_retry_after = error.headers.get("Retry-After") if error.headers else None
        if raw_retry_after:
            try:
                candidate = float(raw_retry_after)
            except ValueError:
                candidate = 0.0
            if candidate > 0:
                retry_after = candidate
        raise GenerationError(
            detail,
            retryable=error.code in RETRYABLE_HTTP_STATUS,
            retry_after=retry_after,
        ) from error
    except http.client.HTTPException as error:
        raise GenerationError(
            f"API response was interrupted: {error}", retryable=True
        ) from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise GenerationError(f"network request failed: {error}", retryable=True) from error

    try:
        result = json.loads(body)
    except json.JSONDecodeError as error:
        raise GenerationError(
            f"API returned invalid JSON: {body[:200]!r}", retryable=True
        ) from error
    if not isinstance(result, dict) or not isinstance(result.get("data"), list) or not result["data"]:
        raise GenerationError(f"API response has no data: {body[:200]!r}", retryable=True)
    first = result["data"][0]
    if not isinstance(first, dict) or not (first.get("url") or first.get("b64_json")):
        raise GenerationError(
            "API response contains neither url nor b64_json", retryable=True
        )
    return result


def generate_image(
    prompt: str,
    size: str,
    timeout: float = 240.0,
    retries: int = MAX_CHARACTER_NETWORK_ATTEMPTS - 1,
    backoff_base: float = 30.0,
    backoff_max: float = 120.0,
    negative_prompt: str = "",
    ref_image: Path | None = None,
    pacer: RequestPacer | None = None,
) -> dict[str, Any]:
    validate_image_request(prompt, negative_prompt, size)
    if retries < 0:
        raise ValueError("retries must be non-negative")
    last_error: GenerationError | None = None
    reference = None
    pacer = pacer or RequestPacer(min_interval=MIN_IMAGE_REQUEST_INTERVAL)
    if ref_image is not None:
        reference_b64, reference = prepare_reference_base64(ref_image)
    try:
        for attempt in range(retries + 1):
            pacer.before_request()
            try:
                try:
                    result = _request_result(
                        prompt,
                        size,
                        timeout,
                        negative_prompt,
                        ref_b64=reference_b64 if ref_image is not None else "",
                    )
                finally:
                    pacer.after_response()
                result["_generation"] = {
                    "attempts": attempt + 1,
                    "finished_at": datetime.now(timezone.utc).isoformat(),
                    "reference": reference,
                }
                return result
            except GenerationError as error:
                last_error = error
                if not error.retryable or attempt >= retries:
                    raise
                delay = min(backoff_max, backoff_base * (2**attempt))
                print(
                    f"[retry] attempt {attempt + 1}/{retries + 1} failed: "
                    f"{_redact_generation_diagnostic(str(error))}; sleeping {delay:.1f}s",
                    file=sys.stderr,
                    flush=True,
                )
                pacer.wait_before_retry(max(error.retry_after or 0.0, delay))
                continue
    finally:
        if ref_image is not None:
            del reference_b64
    raise last_error or GenerationError("image generation failed")


def _download_bytes(
    url: str,
    *,
    timeout: float,
    retries: int,
) -> bytes:
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as response:
                data = response.read()
            if len(data) < 128:
                raise GenerationError(f"downloaded image is too small: {len(data)} bytes")
            return data
        except (
            urllib.error.URLError,
            http.client.HTTPException,
            TimeoutError,
            OSError,
            GenerationError,
        ) as error:
            last_error = error
            if attempt < retries:
                delay = min(30.0, 2.0 * (2**attempt))
                print(
                    f"[retry] image download attempt {attempt + 1}/{retries + 1} failed: "
                    f"{error}; sleeping {delay:.1f}s",
                    file=sys.stderr,
                    flush=True,
                )
                time.sleep(delay)
    raise GenerationError(f"image download failed after {retries + 1} attempts: {last_error}")


def _normalized_image(raw: bytes) -> Image.Image:
    try:
        with Image.open(io.BytesIO(raw)) as source:
            source.load()
            if source.width < 128 or source.height < 128:
                raise GenerationError(
                    f"generated image is too small: {source.width}x{source.height}"
                )
            if source.mode not in {"RGB", "RGBA"}:
                return source.convert("RGB")
            return source.copy()
    except (UnidentifiedImageError, OSError, ValueError) as error:
        raise GenerationError(f"generated payload is not a valid image: {error}") from error


def _center_crop_to_size(
    image: Image.Image,
    target_size: tuple[int, int],
) -> tuple[Image.Image, dict[str, Any]]:
    target_width, target_height = target_size
    if target_width <= 0 or target_height <= 0:
        raise ValueError("target image dimensions must be positive")
    source_width, source_height = image.size
    target_ratio = target_width / target_height
    source_ratio = source_width / source_height
    if source_ratio > target_ratio:
        crop_width = max(1, int(round(source_height * target_ratio)))
        crop_height = source_height
        left = (source_width - crop_width) // 2
        top = 0
    else:
        crop_width = source_width
        crop_height = max(1, int(round(source_width / target_ratio)))
        left = 0
        top = (source_height - crop_height) // 2
    crop_box = (left, top, left + crop_width, top + crop_height)
    cropped = image.crop(crop_box)
    try:
        normalized = cropped.resize(
            target_size,
            Image.Resampling.LANCZOS,
        )
    finally:
        cropped.close()
    return normalized, {
        "source_size": [source_width, source_height],
        "crop_box": list(crop_box),
        "target_size": [target_width, target_height],
    }


def validate_image_file(path: Path) -> tuple[int, int]:
    if not path.is_file() or path.stat().st_size < 128:
        raise GenerationError(f"missing or empty image: {path}")
    try:
        with Image.open(path) as image:
            image.verify()
        with Image.open(path) as image:
            width, height = image.size
    except (UnidentifiedImageError, OSError, ValueError) as error:
        raise GenerationError(f"invalid image file {path}: {error}") from error
    if width < 128 or height < 128:
        raise GenerationError(f"image file is too small: {path} ({width}x{height})")
    return width, height


def save_generation(
    result: dict[str, Any],
    output: Path,
    *,
    requested_size: str | None = None,
    download_timeout: float = 180.0,
    download_retries: int = 3,
) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    item = result["data"][0]
    if item.get("b64_json"):
        try:
            raw = base64.b64decode(item["b64_json"], validate=True)
        except (ValueError, TypeError) as error:
            raise GenerationError(f"invalid b64_json image payload: {error}") from error
    elif item.get("url"):
        raw = _download_bytes(
            item["url"], timeout=download_timeout, retries=download_retries
        )
    else:
        raise GenerationError("API response contains neither url nor b64_json")

    image = _normalized_image(raw)
    target_size = EXPLICIT_PIXEL_SIZES.get(requested_size or "")
    if target_size is not None and image.size != target_size:
        normalized, normalization = _center_crop_to_size(image, target_size)
        image.close()
        image = normalized
        result.setdefault("_generation", {})["normalization"] = normalization
    elif target_size is not None:
        result.setdefault("_generation", {})["normalization"] = {
            "source_size": list(image.size),
            "crop_box": [0, 0, image.width, image.height],
            "target_size": list(target_size),
        }
    temporary = output.with_name(f".{output.name}.{os.getpid()}.{time.time_ns()}.part")
    try:
        image.save(temporary, format="PNG")
        validate_image_file(temporary)
        os.replace(temporary, output)
    finally:
        image.close()
        if temporary.exists():
            temporary.unlink()
    return output


def _safe_name(value: str, fallback: str) -> str:
    safe = re.sub(r"[^\w\-.]+", "_", value, flags=re.UNICODE).strip("._")
    return safe or fallback


def load_tasks(manifest: Path, output_dir: Path) -> list[GenerationTask]:
    with manifest.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = set(reader.fieldnames or [])
        missing = {"name", "prompt", "size"} - fields
        if missing:
            raise ValueError(
                f"manifest {manifest} missing columns: {', '.join(sorted(missing))}"
            )
        tasks: list[GenerationTask] = []
        for index, row in enumerate(reader, 1):
            prompt = (row.get("prompt") or "").strip()
            size = (row.get("size") or "1920*1080").strip()
            negative_prompt = (row.get("negative_prompt") or "").strip()
            if not prompt:
                raise ValueError(f"manifest row {index} has an empty prompt")
            try:
                validate_image_request(prompt, negative_prompt, size)
            except ValueError as error:
                raise ValueError(f"manifest row {index}: {error}") from error
            name = _safe_name((row.get("name") or "").strip(), f"image_{index:03d}")
            reference_value = (row.get("ref_image") or "").strip()
            reference = (
                manifest.parent / reference_value
                if reference_value
                else None
            )
            tasks.append(
                GenerationTask(
                    name=name,
                    prompt=prompt,
                    size=size,
                    output=output_dir / f"{name}.png",
                    negative_prompt=negative_prompt,
                    ref_image=reference,
                )
            )
    return tasks


def _write_log(state_file: Path, entry: dict[str, Any]) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    with state_file.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _success_entry(
    task: GenerationTask,
    width: int,
    height: int,
    attempts: int,
    reference_metadata: dict[str, Any] | None = None,
    normalization_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "status": "success",
        "name": task.name,
        "output": str(task.output),
        "size": task.size,
        "width": width,
        "height": height,
        "attempts": attempts,
        "bytes": task.output.stat().st_size,
        "sha256": hashlib.sha256(task.output.read_bytes()).hexdigest(),
        **image_task_identity(task),
        "reference": reference_metadata,
        "normalization": normalization_metadata,
    }


def run_batch(
    manifest: Path,
    output_dir: Path,
    *,
    dry_run: bool,
    overwrite: bool = False,
    validate_only: bool = False,
    retries: int = MAX_CHARACTER_NETWORK_ATTEMPTS - 1,
    timeout: float = 240.0,
    backoff_base: float = 30.0,
    backoff_max: float = 120.0,
    min_interval: float = MIN_IMAGE_REQUEST_INTERVAL,
    max_consecutive_failures: int = 3,
    state_file: Path | None = None,
) -> list[dict[str, Any]]:
    tasks = load_tasks(manifest, output_dir)
    if dry_run:
        return [
            {
                "status": "planned",
                "name": task.name,
                "output": str(task.output),
                "size": task.size,
                "prompt": task.prompt,
            }
            for task in tasks
        ]
    if validate_only:
        report = []
        for task in tasks:
            try:
                width, height = validate_image_file(task.output)
                report.append(
                    {
                        "status": "valid",
                        "name": task.name,
                        "output": str(task.output),
                        "width": width,
                        "height": height,
                    }
                )
            except GenerationError as error:
                report.append(
                    {
                        "status": "invalid",
                        "name": task.name,
                        "output": str(task.output),
                        "error": str(error),
                    }
                )
        return report

    state_file = state_file or output_dir / "_generation_state.jsonl"
    results: list[dict[str, Any]] = []
    latest_logs = _latest_generation_log(state_file)
    reusable_logs = _latest_reusable_generation_log(state_file)
    consecutive_failures = 0
    pacer = RequestPacer(min_interval=min_interval)
    for index, task in enumerate(tasks, 1):
        if not overwrite:
            # Files created before identity state existed keep their verbatim skip behavior.
            if task.output.is_file() and not state_file.is_file():
                width, height = validate_image_file(task.output)
                expected_size = EXPLICIT_PIXEL_SIZES.get(task.size)
                if expected_size is None or (width, height) == expected_size:
                    skipped = _skipped_log(task.name, task, width, height)
                    results.append(
                        {
                            **skipped,
                        }
                    )
                    _write_log(state_file, skipped)
                    print(
                        f"[{index}/{len(tasks)}] skip existing {task.output}",
                        flush=True,
                    )
                    continue
                print(
                    f"[{index}/{len(tasks)}] replace noncanonical existing "
                    f"{task.output} ({width}x{height})",
                    file=sys.stderr,
                    flush=True,
                )
            logged = latest_logs.get(task.name)
            reusable_logged = reusable_logs.get(task.name)
            if _can_reuse_image(task, reusable_logged):
                width, height = validate_image_file(task.output)
                skipped = _skipped_log(task.name, task, width, height)
                results.append(
                    {
                        **skipped,
                    }
                )
                _write_log(state_file, skipped)
                print(f"[{index}/{len(tasks)}] skip existing {task.output}", flush=True)
                continue
            if reusable_logged and task.output.is_file():
                print(
                    f"[{index}/{len(tasks)}] replace existing {task.output}",
                    file=sys.stderr,
                    flush=True,
                )
            elif task.output.is_file():
                print(
                    f"[{index}/{len(tasks)}] replace invalid existing file {task.output}",
                    file=sys.stderr,
                    flush=True,
                )

        finished_at = pacer.last_finished
        if finished_at is not None:
            elapsed = time.monotonic() - finished_at
            if elapsed < min_interval:
                time.sleep(min_interval - elapsed)
        try:
            result = generate_image(
                task.prompt,
                task.size,
                timeout=timeout,
                retries=retries,
                backoff_base=backoff_base,
                backoff_max=backoff_max,
                negative_prompt=task.negative_prompt,
                ref_image=task.ref_image,
                pacer=pacer,
            )
            save_generation(result, task.output, requested_size=task.size)
            width, height = validate_image_file(task.output)
            attempts = int(result.get("_generation", {}).get("attempts", 1))
            entry = _success_entry(
                task,
                width,
                height,
                attempts,
                result.get("_generation", {}).get("reference"),
                result.get("_generation", {}).get("normalization"),
            )
            if latest_logs.get(task.name):
                entry["status"] = "replaced"
            results.append(
                {
                    "status": entry["status"],
                    "name": task.name,
                    "output": str(task.output),
                    "width": width,
                    "height": height,
                    "attempts": attempts,
                }
            )
            _write_log(state_file, entry)
            consecutive_failures = 0
            print(
                f"[{index}/{len(tasks)}] generated {task.output} ({width}x{height})",
                flush=True,
            )
        except (GenerationError, RuntimeError, ValueError) as error:
            consecutive_failures += 1
            retryable = getattr(error, "retryable", False)
            identity = image_task_identity(task)
            entry = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "status": "failed",
                "name": task.name,
                "output": str(task.output),
                "size": task.size,
                "retryable": retryable,
                "error": _redact_generation_diagnostic(str(error)),
                **identity,
            }
            _write_log(state_file, entry)
            results.append(entry)
            print(
                f"[{index}/{len(tasks)}] failed {task.name}: "
                f"{_redact_generation_diagnostic(str(error))}",
                file=sys.stderr,
                flush=True,
            )
            if retryable and consecutive_failures >= max_consecutive_failures:
                print(
                    f"[stop] {consecutive_failures} retryable failures in a row; "
                    "rerun the same manifest after the service recovers",
                    file=sys.stderr,
                    flush=True,
                )
                break
        finally:
            last_request_finished = time.monotonic()
    return results


def _add_generation_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--retries", type=int, default=MAX_CHARACTER_NETWORK_ATTEMPTS - 1)
    parser.add_argument("--timeout", type=float, default=240.0)
    parser.add_argument("--backoff-base", type=float, default=30.0)
    parser.add_argument("--backoff-max", type=float, default=120.0)
    parser.add_argument("--min-interval", type=float, default=MIN_IMAGE_REQUEST_INTERVAL)
    parser.add_argument("--max-consecutive-failures", type=int, default=3)
    parser.add_argument("--overwrite", action="store_true")


def _direct_generation_result(args: argparse.Namespace) -> dict[str, Any]:
    return generate_image(
        args.prompt,
        args.size,
        timeout=args.timeout,
        retries=args.retries,
        backoff_base=args.backoff_base,
        backoff_max=args.backoff_max,
        negative_prompt=args.negative_prompt,
        ref_image=args.ref_image,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate images with xiadeng-image-1.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--prompt")
    source.add_argument("--manifest", type=Path)
    parser.add_argument("--size", default="1920*1080")
    parser.add_argument("--negative-prompt", default="")
    parser.add_argument("--ref-image", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--output-dir", type=Path, default=Path("assets/generated"))
    parser.add_argument("--state-file", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--validate-only", action="store_true")
    _add_generation_options(parser)
    args = parser.parse_args()

    try:
        if args.manifest:
            outputs = run_batch(
                args.manifest,
                args.output_dir,
                dry_run=args.dry_run,
                overwrite=args.overwrite,
                validate_only=args.validate_only,
                retries=args.retries,
                timeout=args.timeout,
                backoff_base=args.backoff_base,
                backoff_max=args.backoff_max,
                min_interval=args.min_interval,
                max_consecutive_failures=args.max_consecutive_failures,
                state_file=args.state_file,
            )
            if args.dry_run or args.validate_only:
                for item in outputs:
                    print(json.dumps(item, ensure_ascii=False))
            failed = [item for item in outputs if item["status"] in {"failed", "invalid"}]
            return 2 if failed else 0

        output = args.output or args.output_dir / "image_001.png"
        state_file = args.state_file or output.parent / "_generation_state.jsonl"
        direct_task = GenerationTask(
            "direct",
            args.prompt,
            args.size,
            output,
            negative_prompt=args.negative_prompt,
            ref_image=args.ref_image,
        )
        if output.is_file() and not args.overwrite:
            if not state_file.is_file():
                width, height = validate_image_file(output)
                _write_log(state_file, _skipped_log("direct", direct_task, width, height))
                print(f"skip existing: {output} ({width}x{height})")
                return 0
            logged = _latest_generation_log(state_file).get("direct")
            if _can_reuse_image(direct_task, logged):
                width, height = validate_image_file(output)
                _write_log(state_file, _skipped_log("direct", direct_task, width, height))
                print(f"skip existing: {output} ({width}x{height})")
                return 0
            if output.is_file():
                print(f"replace existing: {output}", file=sys.stderr, flush=True)
        if args.dry_run:
            print(f"{output}\t{args.size}\t{args.prompt}")
            return 0
        result = _direct_generation_result(args)
        save_generation(result, output, requested_size=args.size)
        width, height = validate_image_file(output)
        entry = _success_entry(
                direct_task,
                width,
                height,
                int(result.get("_generation", {}).get("attempts", 1)),
                result.get("_generation", {}).get("reference"),
                result.get("_generation", {}).get("normalization"),
        )
        if _latest_generation_log(state_file).get("direct") is not None:
            entry["status"] = "replaced"
        _write_log(state_file, entry)
        print(f"{output} ({width}x{height})")
        return 0
    except (GenerationError, RuntimeError, ValueError, OSError) as error:
        print(f"error: {_redact_generation_diagnostic(str(error))}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

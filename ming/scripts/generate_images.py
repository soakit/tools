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
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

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
RETRYABLE_HTTP_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 520, 522, 524}


class GenerationError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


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


def _api_key() -> str:
    value = os.environ.get("TELEAPI_DRAW_API_KEY", "")
    if not value:
        env_file = Path(".env.local")
        if env_file.exists():
            for line in env_file.read_text(encoding="utf-8-sig").splitlines():
                if line.startswith("TELEAPI_DRAW_API_KEY="):
                    value = line.partition("=")[2].strip().strip('"').strip("'")
                    break
    if not value:
        raise RuntimeError("Set TELEAPI_DRAW_API_KEY or create .env.local")
    return value


def _error_body(error: urllib.error.HTTPError) -> str:
    try:
        body = error.read(400).decode("utf-8", errors="replace").strip()
    except Exception:
        return ""
    return re.sub(r"\s+", " ", body)


def _request_result(
    prompt: str,
    size: str,
    timeout: float,
    negative_prompt: str = "",
) -> dict[str, Any]:
    payload = {"model": MODEL, "prompt": prompt, "size": size}
    if negative_prompt:
        payload["negative_prompt"] = negative_prompt
    request = urllib.request.Request(
        API_URL,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {_api_key()}",
            "Content-Type": "application/json",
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
        raise GenerationError(
            detail, retryable=error.code in RETRYABLE_HTTP_STATUS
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
    retries: int = 5,
    backoff_base: float = 4.0,
    backoff_max: float = 60.0,
    negative_prompt: str = "",
) -> dict[str, Any]:
    validate_image_request(prompt, negative_prompt, size)
    if retries < 0:
        raise ValueError("retries must be non-negative")
    last_error: GenerationError | None = None
    for attempt in range(retries + 1):
        try:
            result = _request_result(prompt, size, timeout, negative_prompt)
            result["_generation"] = {
                "attempts": attempt + 1,
                "finished_at": datetime.now(timezone.utc).isoformat(),
            }
            return result
        except GenerationError as error:
            last_error = error
            if not error.retryable or attempt >= retries:
                raise
            delay = min(backoff_max, backoff_base * (2**attempt))
            print(
                f"[retry] attempt {attempt + 1}/{retries + 1} failed: {error}; "
                f"sleeping {delay:.1f}s",
                file=sys.stderr,
                flush=True,
            )
            time.sleep(delay)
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
            tasks.append(
                GenerationTask(
                    name=name,
                    prompt=prompt,
                    size=size,
                    output=output_dir / f"{name}.png",
                    negative_prompt=negative_prompt,
                )
            )
    return tasks


def _write_log(state_file: Path, entry: dict[str, Any]) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    with state_file.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _success_entry(task: GenerationTask, width: int, height: int, attempts: int) -> dict[str, Any]:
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
        "prompt_sha256": hashlib.sha256(task.prompt.encode("utf-8")).hexdigest(),
    }


def run_batch(
    manifest: Path,
    output_dir: Path,
    *,
    dry_run: bool,
    overwrite: bool = False,
    validate_only: bool = False,
    retries: int = 5,
    timeout: float = 240.0,
    backoff_base: float = 4.0,
    backoff_max: float = 60.0,
    min_interval: float = 2.0,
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
    consecutive_failures = 0
    last_request_finished = 0.0
    for index, task in enumerate(tasks, 1):
        if task.output.is_file() and not overwrite:
            try:
                width, height = validate_image_file(task.output)
                result = {
                    "status": "skipped",
                    "name": task.name,
                    "output": str(task.output),
                    "width": width,
                    "height": height,
                }
                results.append(result)
                print(f"[{index}/{len(tasks)}] skip existing {task.output}", flush=True)
                continue
            except GenerationError:
                print(
                    f"[{index}/{len(tasks)}] replace invalid existing file {task.output}",
                    file=sys.stderr,
                    flush=True,
                )

        elapsed = time.monotonic() - last_request_finished
        if last_request_finished and elapsed < min_interval:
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
            )
            save_generation(result, task.output)
            width, height = validate_image_file(task.output)
            attempts = int(result.get("_generation", {}).get("attempts", 1))
            entry = _success_entry(task, width, height, attempts)
            _write_log(state_file, entry)
            results.append(
                {
                    "status": "success",
                    "name": task.name,
                    "output": str(task.output),
                    "width": width,
                    "height": height,
                    "attempts": attempts,
                }
            )
            consecutive_failures = 0
            print(
                f"[{index}/{len(tasks)}] generated {task.output} ({width}x{height})",
                flush=True,
            )
        except (GenerationError, RuntimeError, ValueError) as error:
            consecutive_failures += 1
            retryable = getattr(error, "retryable", False)
            entry = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "status": "failed",
                "name": task.name,
                "output": str(task.output),
                "size": task.size,
                "retryable": retryable,
                "error": str(error),
                "prompt_sha256": hashlib.sha256(task.prompt.encode("utf-8")).hexdigest(),
            }
            _write_log(state_file, entry)
            results.append(entry)
            print(
                f"[{index}/{len(tasks)}] failed {task.name}: {error}",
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
    parser.add_argument("--retries", type=int, default=5)
    parser.add_argument("--timeout", type=float, default=240.0)
    parser.add_argument("--backoff-base", type=float, default=4.0)
    parser.add_argument("--backoff-max", type=float, default=60.0)
    parser.add_argument("--min-interval", type=float, default=2.0)
    parser.add_argument("--max-consecutive-failures", type=int, default=3)
    parser.add_argument("--overwrite", action="store_true")


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate images with xiadeng-image-1.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--prompt")
    source.add_argument("--manifest", type=Path)
    parser.add_argument("--size", default="1920*1080")
    parser.add_argument("--negative-prompt", default="")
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
        if output.is_file() and not args.overwrite:
            width, height = validate_image_file(output)
            print(f"skip existing: {output} ({width}x{height})")
            return 0
        if args.dry_run:
            print(f"{output}\t{args.size}\t{args.prompt}")
            return 0
        result = generate_image(
            args.prompt,
            args.size,
            timeout=args.timeout,
            retries=args.retries,
            backoff_base=args.backoff_base,
            backoff_max=args.backoff_max,
            negative_prompt=args.negative_prompt,
        )
        save_generation(result, output)
        width, height = validate_image_file(output)
        state_file = args.state_file or output.parent / "_generation_state.jsonl"
        _write_log(
            state_file,
            _success_entry(
                GenerationTask("direct", args.prompt, args.size, output),
                width,
                height,
                int(result.get("_generation", {}).get("attempts", 1)),
            ),
        )
        print(f"{output} ({width}x{height})")
        return 0
    except (GenerationError, RuntimeError, ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError

try:
    from scripts.generate_videos import prepare_reference_data_url
except ModuleNotFoundError:
    from generate_videos import prepare_reference_data_url

try:
    from scripts.portrait_assets import resolve_workspace_asset
except ModuleNotFoundError:
    from portrait_assets import resolve_workspace_asset  # type: ignore[no-redef]


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BASE_URL = "http://127.0.0.1:18610"
DEFAULT_MUSE_HOME = Path(r"D:\workspace\muse2api")
OUTPUT_SIZE = (736, 1312)
MAX_PROMPT_CHARS = 1600
RETRYABLE_HTTP_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 520, 522, 524}


class ReferenceFigureError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True)
class ReferenceFigureTask:
    name: str
    prompt: str
    negative_prompt: str
    head_path: Path
    output: Path


def reference_prompt(prompt: str) -> str:
    value = " ".join(prompt.split())
    identity = (
        " Use [image1] as the only identity reference. Keep the same adult face, "
        "facial proportions, eyes, nose, jaw, age and grooming. Draw one single "
        "full-body person, standing front 3/4, complete head and feet with clear "
        "margins, flat neutral grey background, no text, no collage and no extra people."
    )
    if len(value) + len(identity) > MAX_PROMPT_CHARS:
        value = value[: MAX_PROMPT_CHARS - len(identity)].rstrip(" ,;:")
    return value + identity


def load_tasks(
    manifest: Path,
    heads_dir: Path,
    output_dir: Path,
) -> list[ReferenceFigureTask]:
    with manifest.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = set(reader.fieldnames or [])
        missing_fields = {"name", "prompt", "size"} - fields
        if missing_fields:
            raise ValueError(
                f"manifest {manifest} missing columns: "
                f"{', '.join(sorted(missing_fields))}"
            )
        tasks: list[ReferenceFigureTask] = []
        seen: set[str] = set()
        for index, row in enumerate(reader, 1):
            name = (row.get("name") or "").strip()
            prompt = (row.get("prompt") or "").strip()
            if not name or not prompt:
                raise ValueError(f"manifest row {index} has empty name or prompt")
            if name in seen:
                raise ValueError(f"manifest contains duplicate name: {name}")
            seen.add(name)
            head_path = resolve_workspace_asset(
                heads_dir / f"{name}.png",
                root=ROOT,
            )
            if not head_path.is_file():
                raise ValueError(f"missing reference head for {name}: {head_path}")
            tasks.append(
                ReferenceFigureTask(
                    name=name,
                    prompt=prompt,
                    negative_prompt=(row.get("negative_prompt") or "").strip(),
                    head_path=head_path,
                    output=output_dir / f"{name}.png",
                )
            )
    if not tasks:
        raise ValueError(f"manifest {manifest} has no rows")
    return tasks


def _load_api_key(muse_home: Path) -> str:
    value = os.environ.get("MUSE2API_KEY", "").strip()
    if value:
        return value
    env_path = muse_home / ".env"
    if env_path.is_file():
        prefix = "MUSE2API_KEY="
        for line in env_path.read_text(encoding="utf-8-sig").splitlines():
            if line.startswith(prefix):
                return line[len(prefix) :].strip().strip('"').strip("'")
    raise ReferenceFigureError(
        "set MUSE2API_KEY or provide --muse-home containing .env",
        retryable=False,
    )


def _request_muse(
    prompt: str,
    head_path: Path,
    *,
    api_key: str,
    base_url: str,
    timeout: float,
) -> dict[str, Any]:
    reference, _ = prepare_reference_data_url(
        head_path, max_data_url_bytes=8 * 1024 * 1024
    )
    payload = {
        "model": "muse-image",
        "prompt": prompt,
        "size": "9:16",
        "images": [reference],
        "response_format": "url",
        "timeout": max(1, min(600, round(timeout))),
    }
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/v1/images/generations",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as error:
        detail = error.read(400).decode("utf-8", errors="replace").strip()
        message = f"HTTP {error.code}"
        if detail:
            message += f": {detail}"
        raise ReferenceFigureError(
            message, retryable=error.code in RETRYABLE_HTTP_STATUS
        ) from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise ReferenceFigureError(
            f"muse image request failed: {error}", retryable=True
        ) from error
    try:
        result = json.loads(body)
    except json.JSONDecodeError as error:
        raise ReferenceFigureError(
            f"muse image returned invalid JSON: {body[:200]!r}",
            retryable=True,
        ) from error
    data = result.get("data") if isinstance(result, dict) else None
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        raise ReferenceFigureError(
            f"muse image response has no data[0]: {body[:200]!r}",
            retryable=True,
        )
    if not data[0].get("url") and not data[0].get("b64_json"):
        raise ReferenceFigureError(
            "muse image response contains neither url nor b64_json"
        )
    return result


def _download_media(url: str, *, base_url: str, timeout: float) -> bytes:
    resolved = url
    if url.startswith("/"):
        resolved = base_url.rstrip("/") + url
    try:
        with urllib.request.urlopen(resolved, timeout=timeout) as response:
            data = response.read()
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise ReferenceFigureError(
            f"muse media download failed: {error}", retryable=True
        ) from error
    if len(data) < 128:
        raise ReferenceFigureError(f"muse media is too small: {len(data)} bytes")
    return data


def _save_normalized(raw: bytes, output: Path) -> tuple[int, int]:
    try:
        with Image.open(io.BytesIO(raw)) as source:
            source.load()
            normalized = ImageOps.fit(
                source.convert("RGB"),
                OUTPUT_SIZE,
                method=Image.Resampling.LANCZOS,
                centering=(0.5, 0.5),
            )
    except (UnidentifiedImageError, OSError, ValueError) as error:
        raise ReferenceFigureError(
            f"muse media is not a valid image: {error}"
        ) from error
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.{os.getpid()}.part")
    try:
        normalized.save(temporary, format="PNG")
        os.replace(temporary, output)
    finally:
        normalized.close()
        if temporary.exists():
            temporary.unlink()
    return OUTPUT_SIZE


def append_state(path: Path, entry: dict[str, Any]) -> None:
    safe = {key: value for key, value in entry.items() if key != "api_key"}
    safe.setdefault("timestamp", datetime.now(timezone.utc).isoformat())
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(safe, ensure_ascii=False) + "\n")


def run_task(
    task: ReferenceFigureTask,
    *,
    api_key: str,
    base_url: str,
    timeout: float,
    retries: int,
) -> None:
    last_error: ReferenceFigureError | None = None
    prompt = reference_prompt(task.prompt)
    for attempt in range(retries + 1):
        try:
            result = _request_muse(
                prompt,
                task.head_path,
                api_key=api_key,
                base_url=base_url,
                timeout=timeout,
            )
            first = result["data"][0]
            if first.get("b64_json"):
                import base64

                raw = base64.b64decode(first["b64_json"], validate=True)
            else:
                raw = _download_media(
                    str(first["url"]), base_url=base_url, timeout=timeout
                )
            width, height = _save_normalized(raw, task.output)
            append_state(
                task.output.parent / "_reference_generation_state.jsonl",
                {
                    "status": "success",
                    "name": task.name,
                    "attempts": attempt + 1,
                    "output": str(task.output),
                    "width": width,
                    "height": height,
                    "bytes": task.output.stat().st_size,
                    "sha256": hashlib.sha256(task.output.read_bytes()).hexdigest(),
                    "head_sha256": hashlib.sha256(
                        task.head_path.read_bytes()
                    ).hexdigest(),
                },
            )
            return
        except ReferenceFigureError as error:
            last_error = error
            append_state(
                task.output.parent / "_reference_generation_state.jsonl",
                {
                    "status": "failed",
                    "name": task.name,
                    "attempts": attempt + 1,
                    "retryable": error.retryable,
                    "error": str(error),
                },
            )
            if not error.retryable or attempt >= retries:
                raise
            time.sleep(min(30, 2 ** (attempt + 1)))
    raise last_error or ReferenceFigureError("reference figure generation failed")


def _valid_existing(path: Path) -> bool:
    try:
        with Image.open(path) as image:
            image.verify()
        return True
    except (UnidentifiedImageError, OSError, ValueError):
        return False


def run_batch(
    tasks: list[ReferenceFigureTask],
    *,
    api_key: str,
    base_url: str,
    timeout: float,
    retries: int,
    overwrite: bool,
) -> None:
    for index, task in enumerate(tasks, 1):
        if task.output.is_file() and not overwrite and _valid_existing(task.output):
            print(f"[{index}/{len(tasks)}] skip existing {task.output}", flush=True)
            continue
        print(f"[{index}/{len(tasks)}] generate {task.name}", flush=True)
        run_task(
            task,
            api_key=api_key,
            base_url=base_url,
            timeout=timeout,
            retries=retries,
        )
        print(f"[{index}/{len(tasks)}] saved {task.output}", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate full-body figures from canonical head references."
    )
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--heads-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--muse-home", type=Path, default=DEFAULT_MUSE_HOME)
    parser.add_argument("--timeout", type=float, default=600.0)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)

    tasks = load_tasks(args.manifest, args.heads_dir, args.output_dir)
    run_batch(
        tasks,
        api_key=_load_api_key(args.muse_home),
        base_url=args.base_url,
        timeout=args.timeout,
        retries=args.retries,
        overwrite=args.overwrite,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import argparse
import base64
import csv
import ctypes
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import winreg

from PIL import Image, ImageOps, UnidentifiedImageError

SUBMIT_URL = "https://ai01.teleapi.top/video/api/submit"
STATUS_URL = "https://ai01.teleapi.top/video/api/job/{job_id}"
PUBLIC_ORIGIN = "https://ai01.teleapi.top"
MAX_PROMPT_CHARS = 500
MAX_REFERENCE_DATA_URL_BYTES = 8 * 1024 * 1024
REFERENCE_MAX_EDGE = 1536
ALLOWED_DURATIONS = {5, 10, 15, 20, 30}
ALLOWED_SIZES = {
    "1920x1080",
    "1080x1920",
    "1280x720",
    "720x1280",
    "3840x2160",
}
RETRYABLE_HTTP_STATUS = {401, 408, 409, 425, 429, 500, 502, 503, 504, 520, 522, 524}
TERMINAL_STATUSES = {"done", "failed"}
POSTER_DOWNLOAD_TIMEOUT = 30.0
BROWSER_EXECUTABLE_CANDIDATES = (
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
)


class VideoGenerationError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True)
class VideoTask:
    name: str
    prompt: str
    duration: int
    size: str
    ref_image: Path
    output: Path


class _VSFixedFileInfo(ctypes.Structure):
    _fields_ = (
        ("dwSignature", wintypes.DWORD),
        ("dwStrucVersion", wintypes.DWORD),
        ("dwFileVersionMS", wintypes.DWORD),
        ("dwFileVersionLS", wintypes.DWORD),
        ("dwProductVersionMS", wintypes.DWORD),
        ("dwProductVersionLS", wintypes.DWORD),
        ("dwFileFlagsMask", wintypes.DWORD),
        ("dwFileFlags", wintypes.DWORD),
        ("dwFileOS", wintypes.DWORD),
        ("dwFileType", wintypes.DWORD),
        ("dwFileSubtype", wintypes.DWORD),
        ("dwFileDateMS", wintypes.DWORD),
        ("dwFileDateLS", wintypes.DWORD),
    )


def _windows_file_version(path: Path) -> str | None:
    if os.name != "nt" or not path.is_file():
        return None
    version_api = ctypes.WinDLL("version", use_last_error=True)
    size = version_api.GetFileVersionInfoSizeW(str(path), None)
    if not size:
        return None
    buffer = ctypes.create_string_buffer(size)
    if not version_api.GetFileVersionInfoW(str(path), 0, size, buffer):
        return None
    value = ctypes.c_void_p()
    value_length = wintypes.UINT()
    if not version_api.VerQueryValueW(
        buffer,
        "\\",
        ctypes.byref(value),
        ctypes.byref(value_length),
    ):
        return None
    info = ctypes.cast(value, ctypes.POINTER(_VSFixedFileInfo)).contents
    version_ms = info.dwProductVersionMS or info.dwFileVersionMS
    version_ls = info.dwProductVersionLS or info.dwFileVersionLS
    return (
        f"{version_ms >> 16}.{version_ms & 0xFFFF}."
        f"{version_ls >> 16}.{version_ls & 0xFFFF}"
    )


def _registry_chrome_version() -> str | None:
    if os.name != "nt":
        return None
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Google\Chrome\BLBeacon",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "version")
    except OSError:
        return None
    return str(value) if value else None


def installed_browser_version() -> str | None:
    for executable in BROWSER_EXECUTABLE_CANDIDATES:
        version = _windows_file_version(executable)
        if version:
            return version
    return _registry_chrome_version()


def browser_user_agent(version: str | None = None) -> str:
    version = (
        version
        or os.environ.get("TELEAPI_BROWSER_VERSION", "").strip()
        or installed_browser_version()
    )
    match = re.match(r"\s*(\d+)(?:\.|$)", version or "")
    if not match:
        raise VideoGenerationError(
            "cannot detect Chrome/Edge version; set TELEAPI_BROWSER_VERSION",
            retryable=False,
        )
    major = int(match.group(1))
    return (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
"AppleWebKit/537.36 (KHTML, like Gecko) "
        f"Chrome/{major}.0.0.0 Safari/537.36"
    )


def validate_video_request(prompt: str, duration: int, size: str) -> None:
    if not prompt.strip():
        raise ValueError("prompt must not be empty")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise ValueError(
            f"prompt exceeds the model 500-character limit: {len(prompt)} characters"
        )
    if duration not in ALLOWED_DURATIONS:
        allowed = ", ".join(str(value) for value in sorted(ALLOWED_DURATIONS))
        raise ValueError(f"Unsupported duration {duration!r}; allowed seconds: {allowed}")
    if size not in ALLOWED_SIZES:
        allowed = ", ".join(sorted(ALLOWED_SIZES))
        raise ValueError(f"Unsupported size {size!r}; allowed: {allowed}")


def _session_cookie() -> str:
    value = os.environ.get("TELEAPI_VIDEO_SESSION", "").strip()
    if not value:
        env_file = Path(".env.video.local")
        if env_file.exists():
            for line in env_file.read_text(encoding="utf-8-sig").splitlines():
                if line.startswith("TELEAPI_VIDEO_SESSION="):
                    value = line.partition("=")[2].strip().strip('"').strip("'")
                    break
    if value.startswith("video_session="):
        value = value.partition("=")[2]
    if not value:
        raise VideoGenerationError(
            "Set TELEAPI_VIDEO_SESSION or create .env.video.local",
            retryable=False,
        )
    if "\r" in value or "\n" in value:
        raise VideoGenerationError("video session cookie contains invalid newlines", retryable=False)
    return value


def session_cookie() -> str:
    return _session_cookie()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def prepare_reference_data_url(
    path: Path,
    *,
    max_data_url_bytes: int = MAX_REFERENCE_DATA_URL_BYTES,
) -> tuple[str, dict[str, Any]]:
    if not path.is_file():
        raise VideoGenerationError(f"missing reference image: {path}", retryable=False)
    try:
        with Image.open(path) as source:
            source.load()
            image = ImageOps.exif_transpose(source)
            if image.mode != "RGB":
                image = image.convert("RGB")
            original_size = image.size
            image.thumbnail((REFERENCE_MAX_EDGE, REFERENCE_MAX_EDGE), Image.Resampling.LANCZOS)
            attempts: list[tuple[int, int]] = []
            raw = b""
            for edge_limit in (REFERENCE_MAX_EDGE, 1280, 1024, 768):
                if max(image.size) > edge_limit:
                    image.thumbnail((edge_limit, edge_limit), Image.Resampling.LANCZOS)
                for quality in (88, 82, 75, 68, 60):
                    buffer = io.BytesIO()
                    image.save(buffer, format="JPEG", quality=quality, optimize=True)
                    candidate = buffer.getvalue()
                    attempts.append((quality, len(candidate)))
                    raw = candidate
                    encoded = base64.b64encode(candidate).decode("ascii")
                    data_url = f"data:image/jpeg;base64,{encoded}"
                    if len(data_url.encode("ascii")) <= max_data_url_bytes:
                        metadata = {
                            "original_width": original_size[0],
                            "original_height": original_size[1],
                            "width": image.width,
                            "height": image.height,
                            "jpeg_bytes": len(candidate),
                            "bytes": len(data_url.encode("ascii")),
                            "quality": quality,
                            "sha256": _sha256(candidate),
                        }
                        return data_url, metadata
            raise VideoGenerationError(
                f"reference image data URL exceeds the 8 MB limit after compression: "
                f"{len(data_url.encode('ascii'))} bytes; attempts={attempts}",
                retryable=False,
            )
    except VideoGenerationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as error:
        raise VideoGenerationError(
            f"invalid reference image {path}: {error}", retryable=False
        ) from error


def _safe_name(value: str, fallback: str) -> str:
    safe = re.sub(r"[^\w\-.]+", "_", value, flags=re.UNICODE).strip("._")
    return safe or fallback


def load_tasks(manifest: Path, output_dir: Path) -> list[VideoTask]:
    with manifest.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = set(reader.fieldnames or [])
        missing = {"name", "prompt", "duration", "size", "ref_image"} - fields
        if missing:
            raise ValueError(
                f"manifest {manifest} missing columns: {', '.join(sorted(missing))}"
            )
        tasks: list[VideoTask] = []
        for index, row in enumerate(reader, 1):
            prompt = (row.get("prompt") or "").strip()
            size = (row.get("size") or "1920x1080").strip()
            ref_value = (row.get("ref_image") or "").strip()
            try:
                duration = int((row.get("duration") or "0").strip())
                validate_video_request(prompt, duration, size)
            except ValueError as error:
                raise ValueError(f"manifest row {index}: {error}") from error
            if not ref_value:
                raise ValueError(f"manifest row {index} has an empty ref_image")
            ref_image = Path(ref_value)
            if not ref_image.is_absolute():
                ref_image = manifest.parent / ref_image
            name = _safe_name((row.get("name") or "").strip(), f"video_{index:03d}")
            tasks.append(
                VideoTask(
                    name=name,
                    prompt=prompt,
                    duration=duration,
                    size=size,
                    ref_image=ref_image,
                    output=output_dir / f"{name}.mp4",
                )
            )
    return tasks


def _read_json_response(response: urllib.response.addinfourl) -> dict[str, Any]:
    body = response.read().decode("utf-8", errors="replace")
    try:
        result = json.loads(body)
    except json.JSONDecodeError as error:
        raise VideoGenerationError(
            f"video API returned invalid JSON: {body[:300]!r}", retryable=True
        ) from error
    if not isinstance(result, dict):
        raise VideoGenerationError(
            f"video API response is not an object: {body[:300]!r}", retryable=True
        )
    return result


def _request_json(
    url: str,
    *,
    method: str,
    payload: dict[str, Any] | None,
    timeout: float,
) -> dict[str, Any]:
    headers = {
        "Accept": "*/*",
        "Content-Type": "application/json",
        "Cookie": f"video_session={_session_cookie()}",
        "Origin": PUBLIC_ORIGIN,
        "Referer": f"{PUBLIC_ORIGIN}/video/",
        "User-Agent": browser_user_agent(),
    }
    body = None
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return _read_json_response(response)
    except urllib.error.HTTPError as error:
        try:
            detail_body = error.read(600).decode("utf-8", errors="replace").strip()
        except Exception:
            detail_body = ""
        detail = f"HTTP {error.code}"
        if detail_body:
            detail += f": {re.sub(r'\\s+', ' ', detail_body)}"
        raise VideoGenerationError(
            detail, retryable=error.code in RETRYABLE_HTTP_STATUS
        ) from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise VideoGenerationError(f"video API request failed: {error}", retryable=True) from error


def job_id_from_response(response: dict[str, Any]) -> str:
    candidates = (
        response.get("id"),
        response.get("job_id"),
        response.get("jobId"),
    )
    data = response.get("data")
    if isinstance(data, dict):
        candidates = candidates + (data.get("id"), data.get("job_id"), data.get("jobId"))
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    raise VideoGenerationError(
        f"video API response does not contain a job id: {json.dumps(response, ensure_ascii=False)[:300]}",
        retryable=False,
    )


def submit_task(task: VideoTask, *, timeout: float = 120.0) -> tuple[str, dict[str, Any]]:
    validate_video_request(task.prompt, task.duration, task.size)
    data_url, metadata = prepare_reference_data_url(task.ref_image)
    payload = {
        "prompt": task.prompt,
        "duration": task.duration,
        "size": task.size,
        "ref_image": data_url,
    }
    response = _request_json(SUBMIT_URL, method="POST", payload=payload, timeout=timeout)
    return job_id_from_response(response), metadata


def preflight_tasks(tasks: list[VideoTask]) -> dict[str, Any]:
    references: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    for task in tasks:
        validate_video_request(task.prompt, task.duration, task.size)
        key = str(task.ref_image.resolve())
        if key in references:
            continue
        try:
            _, metadata = prepare_reference_data_url(task.ref_image)
        except VideoGenerationError as error:
            errors.append(f"{task.ref_image}: {error}")
            continue
        references[key] = {"path": str(task.ref_image), **metadata}
    if errors:
        raise VideoGenerationError(
            "reference preflight failed: " + "; ".join(errors), retryable=False
        )
    return {
        "tasks": len(tasks),
        "unique_references": len(references),
        "references": list(references.values()),
    }


def get_job(job_id: str, *, timeout: float = 60.0) -> dict[str, Any]:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", job_id):
        raise VideoGenerationError("invalid video job id", retryable=False)
    return _request_json(
        STATUS_URL.format(job_id=job_id),
        method="GET",
        payload=None,
        timeout=timeout,
    )


def output_urls(job: dict[str, Any]) -> dict[str, str]:
    if job.get("status") != "done":
        return {}
    result: dict[str, str] = {}
    for key in ("video", "poster"):
        value = job.get(key)
        if isinstance(value, str) and value.strip():
            value = value.strip()
            result[key] = (
                value if value.startswith("https://") else PUBLIC_ORIGIN + "/" + value.lstrip("/")
            )
    return result


def write_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.part")
    temporary.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    for attempt in range(20):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(min(0.05 * (attempt + 1), 0.5))


def read_state(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise VideoGenerationError(f"invalid video state file {path}: {error}", retryable=False) from error
    if not isinstance(result, dict):
        raise VideoGenerationError(f"video state file is not an object: {path}", retryable=False)
    return result


def _download(url: str, output: Path, *, timeout: float = 600.0) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.{os.getpid()}.part")
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "*/*",
            "User-Agent": "Mozilla/5.0 compatible video producer",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            with temporary.open("wb") as handle:
                while chunk := response.read(1024 * 1024):
                    handle.write(chunk)
        if temporary.stat().st_size < 4096:
            raise VideoGenerationError(
                f"downloaded video is too small: {temporary.stat().st_size} bytes",
                retryable=True,
            )
        os.replace(temporary, output)
        return output
    except VideoGenerationError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise VideoGenerationError(f"video download failed: {error}", retryable=True) from error
    finally:
        if temporary.exists():
            temporary.unlink()


def _task_identity(task: VideoTask) -> dict[str, str]:
    return {
        "prompt_sha256": _sha256(task.prompt.encode("utf-8")),
        "reference_sha256": _sha256(task.ref_image.read_bytes())
        if task.ref_image.is_file()
        else "",
    }


def _submit_one(task: VideoTask, state: dict[str, Any], state_path: Path, timeout: float) -> dict[str, Any]:
    existing = state.get(task.name)
    if existing and existing.get("job_id") and existing.get("status") not in {"failed", "invalid"}:
        return existing
    identity = _task_identity(task)
    if existing and existing.get("prompt_sha256") not in {None, identity["prompt_sha256"]}:
        raise VideoGenerationError(
            f"task {task.name} prompt changed after submission; use a new state file",
            retryable=False,
        )
    job_id, reference_metadata = submit_task(task, timeout=timeout)
    entry = {
        "task": task.name,
        "job_id": job_id,
        "status": "queued",
        "duration": task.duration,
        "size": task.size,
        "ref_image": str(task.ref_image),
        "output": str(task.output),
        **identity,
        "reference": reference_metadata,
        "submitted_at": datetime.now(timezone.utc).isoformat(),
    }
    state[task.name] = entry
    write_state(state_path, state)
    return entry


def preflight_manifest(
    manifest: Path,
    output_dir: Path,
    *,
    report_path: Path | None = None,
) -> dict[str, Any]:
    tasks = load_tasks(manifest, output_dir)
    report = preflight_tasks(tasks)
    report.update(
        {
            "manifest": str(manifest),
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    write_state(report_path or output_dir / "_preflight_report.json", report)
    return report


def run_batch(
    manifest: Path,
    output_dir: Path,
    *,
    dry_run: bool = False,
    state_file: Path | None = None,
    poll: bool = True,
    submit_only: bool = False,
    max_concurrent: int = 2,
    poll_interval: float = 60.0,
    job_timeout: float = 7200.0,
    request_timeout: float = 120.0,
) -> list[dict[str, Any]]:
    if max_concurrent < 1:
        raise ValueError("max_concurrent must be at least 1")
    tasks = load_tasks(manifest, output_dir)
    if dry_run:
        return [
            {
                "status": "planned",
                "name": task.name,
                "output": str(task.output),
                "duration": task.duration,
                "size": task.size,
                "ref_image": str(task.ref_image),
                "prompt_chars": len(task.prompt),
            }
            for task in tasks
        ]
    preflight = preflight_manifest(manifest, output_dir)
    print(
        f"[preflight] {preflight['tasks']} tasks, "
        f"{preflight['unique_references']} unique references validated",
        flush=True,
    )
    state_path = state_file or output_dir / "_video_state.json"
    state = read_state(state_path)
    task_by_name = {task.name: task for task in tasks}
    started = time.monotonic()
    next_task_index = 0
    last_submit_error = ""

    def active_names() -> list[str]:
        return [
            task.name
            for task in tasks
            if state.get(task.name, {}).get("job_id")
            and state.get(task.name, {}).get("status") not in TERMINAL_STATUSES
        ]

    while True:
        while next_task_index < len(tasks) and len(active_names()) < max_concurrent:
            task = tasks[next_task_index]
            try:
                entry = _submit_one(task, state, state_path, request_timeout)
            except VideoGenerationError as error:
                last_submit_error = str(error)
                if not error.retryable:
                    state[task.name] = {
                        "task": task.name,
                        "status": "failed",
                        "error": str(error),
                    }
                    write_state(state_path, state)
                    next_task_index += 1
                    print(f"[submit] {task.name} failed: {error}", file=sys.stderr, flush=True)
                    continue
                print(f"[submit] {task.name} temporary error: {error}", file=sys.stderr, flush=True)
                break
            next_task_index += 1
            last_submit_error = ""
            print(
                f"[submit {next_task_index}/{len(tasks)}] {task.name} -> {entry['job_id']}",
                flush=True,
            )

        if submit_only or not poll:
            return [state[task.name] for task in tasks if task.name in state]

        running = active_names()
        if next_task_index >= len(tasks) and not running:
            break
        if time.monotonic() - started > job_timeout:
            detail = f"; last submit error: {last_submit_error}" if last_submit_error else ""
            raise VideoGenerationError(
                f"video jobs did not finish within {job_timeout:.0f} seconds{detail}",
                retryable=True,
            )
        if not running:
            time.sleep(poll_interval)
            continue

        for name in running:
            task = task_by_name[name]
            entry = state[name]
            job_id = entry["job_id"]
            try:
                job = get_job(job_id, timeout=request_timeout)
            except VideoGenerationError as error:
                if error.retryable:
                    print(f"[poll] {name} temporary error: {error}", file=sys.stderr, flush=True)
                    continue
                entry["status"] = "failed"
                entry["error"] = str(error)
                write_state(state_path, state)
                print(f"[poll] {name} failed: {error}", flush=True)
                continue
            status = str(job.get("status") or "queued")
            entry["status"] = status
            entry["progress"] = job.get("progress")
            entry["progress_note"] = job.get("progress_note", "")
            entry["job"] = job
            entry["polled_at"] = datetime.now(timezone.utc).isoformat()
            if status == "done":
                urls = output_urls(job)
                if "video" not in urls:
                    entry["status"] = "failed"
                    entry["error"] = "done job contains no video URL"
                else:
                    try:
                        _download(urls["video"], task.output)
                    except VideoGenerationError as error:
                        entry["status"] = "download_pending"
                        entry["download_error"] = str(error)
                        print(
                            f"[download] {name} will retry: {error}",
                            file=sys.stderr,
                            flush=True,
                        )
                    else:
                        entry.pop("download_error", None)
                        entry["downloaded_video"] = str(task.output)
                        entry["downloaded_bytes"] = task.output.stat().st_size
                        entry["downloaded_sha256"] = _sha256(task.output.read_bytes())
                        if "poster" in urls:
                            poster = task.output.with_suffix(".poster.jpg")
                            try:
                                _download(
                                    urls["poster"],
                                    poster,
                                    timeout=POSTER_DOWNLOAD_TIMEOUT,
                                )
                                entry["downloaded_poster"] = str(poster)
                                entry.pop("poster_error", None)
                            except VideoGenerationError as error:
                                entry["poster_error"] = str(error)
                                print(
                                    f"[poster] {name} skipped: {error}",
                                    file=sys.stderr,
                                    flush=True,
                                )
            elif status == "failed":
                entry["error"] = job.get("error") or "video job failed"
            write_state(state_path, state)
            print(
                f"[poll] {name} {entry['status']} {entry.get('progress', '')}",
                flush=True,
            )
        time.sleep(poll_interval)

    return [state[task.name] for task in tasks]


def main() -> int:
    parser = argparse.ArgumentParser(description="Submit and poll TeleAPI video jobs.")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--state-file", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--submit-only", action="store_true")
    parser.add_argument("--max-concurrent", type=int, default=2)
    parser.add_argument("--poll-interval", type=float, default=60.0)
    parser.add_argument("--job-timeout", type=float, default=7200.0)
    parser.add_argument("--request-timeout", type=float, default=120.0)
    args = parser.parse_args()
    try:
        if args.preflight:
            report = preflight_manifest(args.manifest, args.output_dir)
            print(json.dumps(report, ensure_ascii=False))
            return 0
        report = run_batch(
            args.manifest,
            args.output_dir,
            dry_run=args.dry_run,
            state_file=args.state_file,
            submit_only=args.submit_only,
            max_concurrent=args.max_concurrent,
            poll_interval=args.poll_interval,
            job_timeout=args.job_timeout,
            request_timeout=args.request_timeout,
        )
        if args.dry_run:
            for item in report:
                print(json.dumps(item, ensure_ascii=False))
        failed = [item for item in report if item.get("status") == "failed"]
        print(
            json.dumps(
                {
                    "total": len(report),
                    "done": sum(item.get("status") == "done" for item in report),
                    "failed": len(failed),
                },
                ensure_ascii=False,
            )
        )
        return 2 if failed else 0
    except (VideoGenerationError, ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

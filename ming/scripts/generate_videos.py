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
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping
import winreg

from PIL import Image, ImageOps, UnidentifiedImageError

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from scripts.teleapi_credentials import (
    CredentialError,
    load_muse2api_key,
    load_new_api_muse_key,
    load_video_session,
)

DEFAULT_VIDEO_PROVIDER = "new-api-muse"
MUSE2API_BASE_URL = "http://127.0.0.1:18610"
NEW_API_MUSE_BASE_URL = "https://api.freeshengtu.com"
MUSE2API_MODEL = "muse-video"
VIDEO_MANIFESTS_REQUIRING_APPROVAL = {
    "video_a_v4.csv",
    "video_b_v4.csv",
    "video_a_v5.csv",
    "video_b_v5.csv",
    "video_c_v2.csv",
    "video_c_v3.csv",
    "video_c_v4.csv",
    "video_c_v5.csv",
}
MUSE2API_ALLOWED_DURATIONS = {5, 10}
SUBMIT_URL = "https://ai01.teleapi.top/video/api/submit"
STATUS_URL = "https://ai01.teleapi.top/video/api/job/{job_id}"
SESSION_CHECK_URL = "https://ai01.teleapi.top/video/api/me"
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
RETRYABLE_TASK_STATUSES = {"identity_rejected", "failed", "invalid"}
BLOCKED_TASK_STATUSES = {
    "identity_blocked",
    "identity_mismatch",
    "submission_unknown",
}
TERMINAL_STATUSES = {"done", *RETRYABLE_TASK_STATUSES, *BLOCKED_TASK_STATUSES}
POSTER_DOWNLOAD_TIMEOUT = 30.0
MIN_SUBMIT_INTERVAL = 15.0
BROWSER_EXECUTABLE_CANDIDATES = (
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
)
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SHA256_PATTERN = re.compile(r"[0-9a-fA-F]{64}")
LOWERCASE_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
APPROVED_ASSET_EVIDENCE_FIELDS = (
    "cache_key",
    "asset_sha256",
    "cutout_sha256",
    "matte_sha256",
    "raw_sha256",
)


class VideoGenerationError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


class _SessionCookieCache:
    """Process-memory redaction source for the most recent DPAPI cookie."""

    cookie: str = ""


class _Muse2ApiKeyCache:
    value: str = ""


_session_cookie_cache = _SessionCookieCache()
_muse2api_key_cache = _Muse2ApiKeyCache()
_new_api_muse_key_cache = _Muse2ApiKeyCache()


@dataclass(frozen=True)
class VideoTask:
    name: str
    prompt: str
    duration: int
    size: str
    ref_image: Path
    output: Path
    approved_keyframe_sha256: str = ""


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
    try:
        value = load_video_session()
    except CredentialError as error:
        raise VideoGenerationError(str(error), retryable=False) from error
    _session_cookie_cache.cookie = value
    if "\r" in value or "\n" in value:
        raise VideoGenerationError("video session cookie contains invalid newlines", retryable=False)
    return value


def session_cookie() -> str:
    return _session_cookie()


def _muse2api_api_key() -> str:
    try:
        value = load_muse2api_key()
    except CredentialError as error:
        raise VideoGenerationError(str(error), retryable=False) from error
    _muse2api_key_cache.value = value
    if "\r" in value or "\n" in value:
        raise VideoGenerationError(
            "muse2api API key contains invalid newlines",
            retryable=False,
        )
    return value


def _new_api_muse_api_key() -> str:
    try:
        value = load_new_api_muse_key()
    except CredentialError as error:
        raise VideoGenerationError(str(error), retryable=False) from error
    _new_api_muse_key_cache.value = value
    if "\r" in value or "\n" in value:
        raise VideoGenerationError(
            "new-api-muse API key contains invalid newlines",
            retryable=False,
        )
    return value


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _redact_diagnostic(value: Any) -> str:
    text = str(value)
    configured = _session_cookie_cache.cookie
    secrets = {
        configured,
        configured.partition("=")[2],
        _muse2api_key_cache.value,
        _new_api_muse_key_cache.value,
    }
    for secret in sorted(secrets, key=len, reverse=True):
        if secret:
            text = text.replace(secret, "[REDACTED]")
    text = re.sub(
        r"(?i)(Cookie\s*:\s*)[^\r\n]*",
        r"\1[REDACTED]",
        text,
    )
    text = re.sub(
        r"(?i)(Authorization\s*:\s*)[^\r\n]*",
        r"\1[REDACTED]",
        text,
    )
    text = re.sub(
        r"(?i)(video_session\s*=\s*)[^\s,;}]+",
        r"\1[REDACTED]",
        text,
    )
    text = re.sub(
        r"(?i)([\"']?ref_image[\"']?\s*[:=]\s*)"
        r"(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\s,}]+)",
        r"\1[REDACTED]",
        text,
    )
    text = re.sub(
        r"(?i)([\"']?ref_b64[\"']?\s*[:=]\s*)"
        r"(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\s,}]+)",
        r"\1[REDACTED]",
        text,
    )
    text = re.sub(
        r"(?i)(data:[^;\s]+;base64,)[A-Za-z0-9+/=]+",
        "[REDACTED]",
        text,
    )
    text = text.replace("[image omitted]", "[REDACTED]")
    text = re.sub(
        r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{256,}={0,2}(?![A-Za-z0-9+/=])",
        "[REDACTED]",
        text,
    )
    return text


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
            _redact_diagnostic(
                f"video API returned invalid JSON: {body[:300]!r}"
            ),
            retryable=True,
        ) from error
    if not isinstance(result, dict):
        raise VideoGenerationError(
            _redact_diagnostic(
                f"video API response is not an object: {body[:300]!r}"
            ),
            retryable=True,
        )
    return result


def _request_headers() -> dict[str, str]:
    return {
        "Accept": "*/*",
        "Content-Type": "application/json",
        "Cookie": f"video_session={_session_cookie()}",
        "Origin": PUBLIC_ORIGIN,
        "Referer": f"{PUBLIC_ORIGIN}/video/",
        "User-Agent": browser_user_agent(),
    }


def _request_json(
    url: str,
    *,
    method: str,
    payload: dict[str, Any] | None,
    timeout: float,
) -> dict[str, Any]:
    headers = _request_headers()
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
            _redact_diagnostic(detail),
            retryable=error.code in RETRYABLE_HTTP_STATUS,
        ) from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise VideoGenerationError(
            _redact_diagnostic(f"video API request failed: {error}"),
            retryable=True,
        ) from error


def _muse2api_request_json(
    path: str,
    *,
    base_url: str = MUSE2API_BASE_URL,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout: float = 120.0,
    api_key: str | None = None,
    label: str = "muse2api",
) -> dict[str, Any]:
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {api_key or _muse2api_api_key()}",
        "User-Agent": "Mozilla/5.0 compatible video producer",
    }
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        base_url.rstrip("/") + path,
        data=body,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return _read_json_response(response)
    except urllib.error.HTTPError as error:
        try:
            body_text = error.read(600).decode("utf-8", errors="replace").strip()
        except Exception:
            body_text = ""
        detail = f"{label} HTTP {error.code}"
        if body_text:
            detail += f": {re.sub(r'\s+', ' ', body_text)}"
        raise VideoGenerationError(
            _redact_diagnostic(detail),
            retryable=error.code in {
                408,
                425,
                429,
                500,
                502,
                503,
                504,
            },
        ) from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise VideoGenerationError(
            _redact_diagnostic(f"{label} request failed: {error}"),
            retryable=True,
        ) from error


def _verify_teleapi_session(*, timeout: float = 60.0) -> dict[str, Any]:
    checked_at = datetime.now(timezone.utc).isoformat()
    request = urllib.request.Request(
        SESSION_CHECK_URL,
        headers=_request_headers(),
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 200))
    except urllib.error.HTTPError as error:
        status = int(error.code)
        error.close()
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise VideoGenerationError(
            _redact_diagnostic(f"video session check failed: {error}"),
            retryable=True,
        ) from error
    return {
        "logged_in": 200 <= status < 300,
        "http_status": status,
        "checked_at": checked_at,
    }


def verify_session(
    *,
    provider: str = "teleapi",
    base_url: str = MUSE2API_BASE_URL,
    timeout: float = 60.0,
) -> dict[str, Any]:
    if provider == "teleapi":
        return _verify_teleapi_session(timeout=timeout)
    if provider not in {"muse2api", "new-api-muse"}:
        raise ValueError(f"unknown video provider: {provider}")
    checked_at = datetime.now(timezone.utc).isoformat()
    response = _muse2api_request_json(
        "/v1/models",
        base_url=base_url,
        timeout=timeout,
        api_key=(
            _new_api_muse_api_key()
            if provider == "new-api-muse"
            else _muse2api_api_key()
        ),
        label=provider,
    )
    models = response.get("data")
    model_ids = {
        item.get("id")
        for item in models
        if isinstance(item, dict)
    } if isinstance(models, list) else set()
    return {
        "provider": provider,
        "logged_in": "muse-video" in model_ids,
        "http_status": 200,
        "checked_at": checked_at,
    }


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
        _redact_diagnostic(
            "video API response does not contain a job id: "
            f"{json.dumps(response, ensure_ascii=False)[:300]}"
        ),
        retryable=False,
    )


def _submit_teleapi_task(
    task: VideoTask,
    *,
    timeout: float = 120.0,
) -> tuple[str, dict[str, Any]]:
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


def submit_task(
    task: VideoTask,
    *,
    provider: str = "teleapi",
    base_url: str = MUSE2API_BASE_URL,
    timeout: float = 120.0,
) -> tuple[str, dict[str, Any]]:
    if provider == "teleapi":
        return _submit_teleapi_task(task, timeout=timeout)
    if provider not in {"muse2api", "new-api-muse"}:
        raise ValueError(f"unknown video provider: {provider}")
    validate_video_request(task.prompt, task.duration, task.size)
    if task.duration not in MUSE2API_ALLOWED_DURATIONS:
        raise ValueError("muse2api duration must be 5 or 10 seconds")
    data_url, metadata = prepare_reference_data_url(task.ref_image)
    payload = {
        "model": MUSE2API_MODEL,
        "prompt": task.prompt,
        "duration": task.duration,
        "size": task.size if provider == "new-api-muse" else "16:9",
    }
    if provider == "new-api-muse":
        payload["image"] = data_url
    else:
        payload["image_url"] = data_url
        payload["timeout"] = 900
    response = _muse2api_request_json(
        "/v1/videos",
        base_url=base_url,
        method="POST",
        payload=payload,
        timeout=timeout,
        api_key=(
            _new_api_muse_api_key()
            if provider == "new-api-muse"
            else _muse2api_api_key()
        ),
        label=provider,
    )
    return job_id_from_response(response), metadata


def _load_approved_keyframes(path: Path) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise VideoGenerationError(
            f"invalid approved keyframes file {path}: {error}",
            retryable=False,
        ) from error
    if not isinstance(document, dict):
        raise VideoGenerationError(
            f"approved keyframes file is not an object: {path}",
            retryable=False,
        )
    schema_version = document.get("schema_version")
    if schema_version not in {2, 3}:
        raise VideoGenerationError(
            "approved keyframes require schema_version 2 or 3",
            retryable=False,
        )
    required_hashes = (
        ("identity_manifest_sha256", "composite_manifest_sha256")
        if schema_version == 2
        else (
            "identity_manifest_sha256",
            "generation_manifest_sha256",
            "qa_implementation_sha256",
        )
    )
    for field in required_hashes:
        value = document.get(field)
        if (
            not isinstance(value, str)
            or SHA256_PATTERN.fullmatch(value) is None
        ):
            raise VideoGenerationError(
                f"approved keyframes has an invalid {field}",
                retryable=False,
            )
    scenes = document.get("scenes")
    if not isinstance(scenes, list):
        raise VideoGenerationError(
            f"approved keyframes file has no scenes list: {path}",
            retryable=False,
        )
    if not all(isinstance(scene, dict) for scene in scenes):
        raise VideoGenerationError(
            f"approved keyframes file contains a non-object scene: {path}",
            retryable=False,
        )
    if schema_version == 3:
        if not scenes:
            raise VideoGenerationError(
                f"approved keyframes file must contain nonempty scenes: {path}",
                retryable=False,
            )
        scene_ids = [str(scene.get("scene_id") or "").strip() for scene in scenes]
        names = [str(scene.get("name") or "").strip() for scene in scenes]
        paths = [
            os.path.normcase(
                str(Path(str(scene.get("path") or "")).expanduser().resolve(strict=False))
            )
            for scene in scenes
        ]
        hashes = [str(scene.get("sha256") or "").lower() for scene in scenes]
        for label, values in (
            ("scene-id", scene_ids),
            ("name", names),
            ("path", paths),
            ("keyframe SHA-256", hashes),
        ):
            duplicates = sorted(
                value for value in set(values) if values.count(value) > 1
            )
            if duplicates:
                raise VideoGenerationError(
                    f"approved keyframes contain duplicate {label}: {duplicates[:3]}",
                    retryable=False,
                )
    for index, scene in enumerate(scenes, 1):
        if schema_version == 2:
            _validate_approved_scene_evidence(scene, index)
        else:
            _validate_approved_scene_v3(scene, index)
    return document


def _validate_approved_scene_v3(
    scene: Mapping[str, Any],
    index: int,
) -> None:
    scene_id = str(scene.get("scene_id") or "").strip()
    label = scene_id or f"scene {index}"
    if not scene_id:
        raise VideoGenerationError(
            f"approved keyframe scene {index} has no scene_id",
            retryable=False,
        )
    if scene.get("status") != "approved":
        raise VideoGenerationError(
            f"approved keyframe {label} is not approved",
            retryable=False,
        )
    for field in ("name", "path"):
        value = scene.get(field)
        if not isinstance(value, str) or not value.strip():
            raise VideoGenerationError(
                f"approved keyframe {label} has no {field}",
                retryable=False,
            )
    for field in ("sha256", "reference_sha256", "prompt_sha256"):
        value = scene.get(field)
        if field == "reference_sha256" and value == "":
            continue
        if (
            not isinstance(value, str)
            or SHA256_PATTERN.fullmatch(value.lower()) is None
        ):
            raise VideoGenerationError(
                f"approved keyframe {label} has an invalid {field}",
                retryable=False,
            )


def _validate_approved_asset_hashes(
    value: Any,
    *,
    scene_id: str,
) -> None:
    if not isinstance(value, Mapping):
        raise VideoGenerationError(
            f"approved keyframe {scene_id} has no asset_hashes mapping",
            retryable=False,
        )
    if not value:
        raise VideoGenerationError(
            f"approved keyframe {scene_id} asset_hashes mapping must be nonempty",
            retryable=False,
        )
    for raw_role_id, raw_evidence in value.items():
        role_id = str(raw_role_id).strip()
        if not role_id:
            raise VideoGenerationError(
                f"approved keyframe {scene_id} has an empty asset role",
                retryable=False,
            )
        if not isinstance(raw_evidence, Mapping):
            raise VideoGenerationError(
                f"approved keyframe {scene_id} asset evidence for {role_id} "
                "must be an object",
                retryable=False,
            )
        if not raw_evidence:
            raise VideoGenerationError(
                f"approved keyframe {scene_id} asset evidence for {role_id} "
                "must be nonempty",
                retryable=False,
            )
        fields = set(raw_evidence)
        expected_fields = set(APPROVED_ASSET_EVIDENCE_FIELDS)
        missing = sorted(expected_fields - fields)
        extra = sorted(str(field) for field in fields - expected_fields)
        if missing or extra:
            details = []
            if missing:
                details.append(f"missing={missing}")
            if extra:
                details.append(f"extra={extra}")
            raise VideoGenerationError(
                f"approved keyframe {scene_id} asset evidence fields for "
                f"{role_id} are invalid: {', '.join(details)}",
                retryable=False,
            )
        for field in APPROVED_ASSET_EVIDENCE_FIELDS:
            field_value = raw_evidence.get(field)
            if (
                not isinstance(field_value, str)
                or LOWERCASE_SHA256_PATTERN.fullmatch(field_value) is None
            ):
                raise VideoGenerationError(
                    f"approved keyframe {scene_id} asset {field} for {role_id} "
                    "must be a lowercase 64-hex string",
                    retryable=False,
                )


def _validate_approved_scene_evidence(
    scene: Mapping[str, Any],
    index: int,
) -> None:
    scene_id = str(scene.get("scene_id") or "").strip()
    label = scene_id or f"scene {index}"
    if not scene_id:
        raise VideoGenerationError(
            f"approved keyframe scene {index} has no scene_id",
            retryable=False,
        )
    if scene.get("status") != "approved":
        raise VideoGenerationError(
            f"approved keyframe {label} is not approved",
            retryable=False,
        )
    for field in ("base_image", "plan", "composite_report"):
        value = scene.get(field)
        if not isinstance(value, str) or not value.strip():
            raise VideoGenerationError(
                f"approved keyframe {label} has no {field}",
                retryable=False,
            )
    for field in (
        "base_sha256",
        "plan_sha256",
        "composite_report_sha256",
    ):
        value = scene.get(field)
        if not isinstance(value, str) or SHA256_PATTERN.fullmatch(value) is None:
            raise VideoGenerationError(
                f"approved keyframe {label} has an invalid {field}",
                retryable=False,
            )
    if "asset_hashes" not in scene:
        raise VideoGenerationError(
            f"approved keyframe {label} has no asset_hashes",
            retryable=False,
        )
    _validate_approved_asset_hashes(
        scene.get("asset_hashes"),
        scene_id=label,
    )
    keyframe_sha256 = scene.get("keyframe_sha256")
    if keyframe_sha256 is not None and (
        not isinstance(keyframe_sha256, str)
        or SHA256_PATTERN.fullmatch(keyframe_sha256) is None
        or keyframe_sha256.lower()
        != str(scene.get("sha256") or "").lower()
    ):
        raise VideoGenerationError(
            f"approved keyframe {label} has inconsistent keyframe_sha256",
            retryable=False,
        )


def _same_path(first: Path, second: Path) -> bool:
    return os.path.normcase(str(first)) == os.path.normcase(str(second))


def validate_approved_reference(
    task: VideoTask,
    approved: dict[str, Any],
) -> str:
    scenes = approved.get("scenes")
    if not isinstance(scenes, list):
        raise VideoGenerationError(
            "approved keyframes document has no scenes list",
            retryable=False,
        )
    reference = task.ref_image.resolve()
    matches: list[dict[str, Any]] = []
    for scene in scenes:
        if not isinstance(scene, dict):
            continue
        raw_path = scene.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            continue
        try:
            scene_path = Path(raw_path).expanduser().resolve()
        except OSError:
            continue
        if _same_path(scene_path, reference):
            matches.append(scene)
    if not matches:
        raise VideoGenerationError(
            f"reference is not approved: {task.ref_image.name}",
            retryable=False,
        )
    if len(matches) != 1:
        raise VideoGenerationError(
            f"approved reference is ambiguous: {task.ref_image.name}",
            retryable=False,
        )
    scene = matches[0]
    if scene.get("status") != "approved":
        raise VideoGenerationError(
            f"reference is not approved: {task.ref_image.name}",
            retryable=False,
        )
    if scene.get("name") != task.ref_image.stem:
        raise VideoGenerationError(
            f"approved reference name changed: {task.ref_image.stem}",
            retryable=False,
        )
    if not task.ref_image.is_file():
        raise VideoGenerationError(
            f"missing reference image: {task.ref_image}",
            retryable=False,
        )
    actual = _sha256(task.ref_image.read_bytes())
    approved_sha256 = scene.get("sha256")
    if (
        not isinstance(approved_sha256, str)
        or not re.fullmatch(r"[0-9a-fA-F]{64}", approved_sha256)
        or approved_sha256.lower() != actual
    ):
        raise VideoGenerationError(
            f"approved reference changed: {task.ref_image.name}",
            retryable=False,
        )
    if task.duration not in ALLOWED_DURATIONS:
        raise VideoGenerationError(
            f"approved duration is invalid: {task.duration}",
            retryable=False,
        )
    if task.size != "1920x1080":
        raise VideoGenerationError(
            f"approved size is invalid: {task.size}",
            retryable=False,
        )
    validate_video_request(task.prompt, task.duration, task.size)
    return actual


def _gate_approved_tasks(
    tasks: list[VideoTask],
    approved_keyframes: Path,
) -> list[VideoTask]:
    approved = _load_approved_keyframes(approved_keyframes)
    use_v3_evaluator = approved.get("schema_version") == 3
    if use_v3_evaluator:
        try:
            from scripts import video_qa_v3
        except ImportError:  # Direct CLI execution.
            import video_qa_v3  # type: ignore[no-redef]
    gated: list[VideoTask] = []
    errors: list[str] = []
    for task in tasks:
        try:
            approved_sha256 = validate_approved_reference(task, approved)
        except (VideoGenerationError, ValueError) as error:
            errors.append(f"{task.name}: {error}")
            continue
        gated.append(
            replace(
                task,
                approved_keyframe_sha256=approved_sha256,
            )
        )
    if errors:
        raise VideoGenerationError(
            "approved-keyframe preflight failed with zero submissions: "
            + "; ".join(errors),
            retryable=False,
        )
    return gated


def _validate_unique_task_names(tasks: list[VideoTask]) -> None:
    names = [task.name for task in tasks]
    duplicates = sorted(
        name for name in set(names) if names.count(name) > 1
    )
    if duplicates:
        raise VideoGenerationError(
            "video manifest contains duplicate task names: "
            + ", ".join(duplicates),
            retryable=False,
        )


def _require_approved_keyframes(
    manifest: Path,
    approved_keyframes: Path | None,
) -> None:
    if (
        manifest.name.lower()
        in VIDEO_MANIFESTS_REQUIRING_APPROVAL
        and approved_keyframes is None
    ):
        raise VideoGenerationError(
            f"{manifest.name} requires an approved keyframes list",
            retryable=False,
        )


def preflight_tasks(tasks: list[VideoTask]) -> dict[str, Any]:
    references: dict[str, dict[str, Any]] = {}
    reference_hashes: dict[str, str] = {}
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
        reference_hashes[key] = _sha256(task.ref_image.read_bytes())
    if errors:
        raise VideoGenerationError(
            "reference preflight failed: " + "; ".join(errors), retryable=False
        )
    duplicate_groups: dict[
        tuple[str, str, int, str],
        list[str],
    ] = {}
    for task in tasks:
        key = str(task.ref_image.resolve())
        fingerprint = (
            _sha256(task.prompt.encode("utf-8")),
            reference_hashes[key],
            task.duration,
            task.size,
        )
        duplicate_groups.setdefault(fingerprint, []).append(task.name)
    duplicate_requests = [
        {
            "shots": sorted(names),
            "prompt_sha256": prompt_sha256,
            "reference_sha256": reference_sha256,
            "duration": duration,
            "size": size,
        }
        for (
            prompt_sha256,
            reference_sha256,
            duration,
            size,
        ), names in duplicate_groups.items()
        if len(names) > 1
    ]
    duplicate_requests.sort(key=lambda item: item["shots"])
    return {
        "tasks": len(tasks),
        "unique_references": len(references),
        "references": list(references.values()),
        "duplicate_request_groups": duplicate_requests,
    }


def _get_teleapi_job(
    job_id: str,
    *,
    timeout: float = 60.0,
) -> dict[str, Any]:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", job_id):
        raise VideoGenerationError("invalid video job id", retryable=False)
    return _request_json(
        STATUS_URL.format(job_id=job_id),
        method="GET",
        payload=None,
        timeout=timeout,
    )


def _muse2api_get_job(
    job_id: str,
    *,
    base_url: str = MUSE2API_BASE_URL,
    timeout: float = 60.0,
    api_key: str | None = None,
    label: str = "muse2api",
) -> dict[str, Any]:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", job_id):
        raise VideoGenerationError("invalid video job id", retryable=False)
    job = _muse2api_request_json(
        f"/v1/videos/{job_id}",
        base_url=base_url,
        timeout=timeout,
        api_key=api_key,
        label=label,
    )
    status = str(job.get("status") or "queued").lower()
    normalized = {
        "queued": "queued",
        "processing": "generating",
        "completed": "done",
        "done": "done",
        "succeeded": "done",
        "failed": "failed",
        "cancelled": "failed",
    }.get(status, status)
    return {**job, "status": normalized}


def get_job(
    job_id: str,
    *,
    provider: str = "teleapi",
    base_url: str = MUSE2API_BASE_URL,
    timeout: float = 60.0,
) -> dict[str, Any]:
    if provider == "teleapi":
        return _get_teleapi_job(job_id, timeout=timeout)
    if provider in {"muse2api", "new-api-muse"}:
        return _muse2api_get_job(
            job_id,
            base_url=base_url,
            timeout=timeout,
            api_key=(
                _new_api_muse_api_key()
                if provider == "new-api-muse"
                else _muse2api_api_key()
            ),
            label=provider,
        )
    raise ValueError(f"unknown video provider: {provider}")


def _teleapi_output_urls(job: dict[str, Any]) -> dict[str, str]:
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


def _muse2api_output_urls(job: dict[str, Any]) -> dict[str, str]:
    if str(job.get("status") or "").lower() not in {
        "completed",
        "done",
        "succeeded",
    }:
        return {}
    candidates: list[Any] = [job.get("url")]
    for field in ("result", "video"):
        value = job.get(field)
        if isinstance(value, dict):
            candidates.append(value.get("url"))
    for value in candidates:
        if isinstance(value, str) and value.strip():
            return {"video": value.strip()}
    return {}


def output_urls(
    job: dict[str, Any],
    *,
    provider: str = "teleapi",
    base_url: str = MUSE2API_BASE_URL,
) -> dict[str, str]:
    if provider == "teleapi":
        return _teleapi_output_urls(job)
    if provider == "muse2api":
        return _muse2api_output_urls(job)
    if provider == "new-api-muse":
        if str(job.get("status") or "").lower() not in {
            "completed",
            "done",
            "succeeded",
        }:
            return {}
        job_id = str(job.get("id") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]+", job_id):
            return {}
        return {
            "video": f"{base_url.rstrip('/')}/v1/videos/{job_id}/content"
        }
    raise ValueError(f"unknown video provider: {provider}")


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


def _download(
    url: str,
    output: Path,
    *,
    timeout: float = 600.0,
    headers: Mapping[str, str] | None = None,
) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.{os.getpid()}.part")
    request_headers = {
            "Accept": "*/*",
            "User-Agent": "Mozilla/5.0 compatible video producer",
    }
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(url, headers=request_headers)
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


def video_task_identity(
    task: VideoTask,
    *,
    provider: str = "teleapi",
) -> dict[str, Any]:
    if not task.ref_image.is_file():
        raise VideoGenerationError(
            f"missing reference image: {task.ref_image}",
            retryable=False,
        )
    return {
        "provider": provider,
        "prompt_sha256": _sha256(task.prompt.encode("utf-8")),
        "reference_sha256": _sha256(task.ref_image.read_bytes()),
        "approved_keyframe_sha256": task.approved_keyframe_sha256,
        "duration": task.duration,
        "size": task.size,
    }


def _task_identity(
    task: VideoTask,
    *,
    provider: str = "teleapi",
) -> dict[str, Any]:
    return video_task_identity(task, provider=provider)


def _validate_existing_task_identity(
    task: VideoTask,
    existing: dict[str, Any],
    identity: dict[str, Any],
) -> None:
    comparisons = (
        ("provider", "provider changed"),
        ("reference_sha256", "reference changed"),
        ("prompt_sha256", "prompt changed"),
        ("approved_keyframe_sha256", "approved keyframe changed"),
        ("duration", "duration changed"),
        ("size", "size changed"),
    )
    for key, message in comparisons:
        previous = existing.get(key)
        if previous not in {None, ""} and previous != identity[key]:
            raise VideoGenerationError(
                f"task {task.name} {message} after submission; "
                "use a new state file",
                retryable=False,
            )
    if task.approved_keyframe_sha256:
        missing = [key for key in identity if existing.get(key) in {None, ""}]
        if missing:
            raise VideoGenerationError(
                f"task {task.name} task identity changed: state lacks "
                + ", ".join(missing),
                retryable=False,
            )


def _respect_submit_interval(
    last_submit_finished: float,
    minimum: float,
) -> None:
    if last_submit_finished <= 0:
        return
    remaining = minimum - (time.monotonic() - last_submit_finished)
    if remaining > 0:
        time.sleep(remaining)


def _submit_clock_from_state(state: dict[str, Any]) -> float:
    timestamps: list[datetime] = []
    for entry in state.values():
        if not isinstance(entry, dict):
            continue
        raw = entry.get("submit_intent_at")
        if not isinstance(raw, str) or not raw:
            continue
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        timestamps.append(parsed.astimezone(timezone.utc))
    if not timestamps:
        return 0.0
    elapsed = max(
        0.0,
        (datetime.now(timezone.utc) - max(timestamps)).total_seconds(),
    )
    return time.monotonic() - elapsed


def _task_state_fields(
    task: VideoTask,
    identity: dict[str, Any],
    *,
    provider: str = "teleapi",
) -> dict[str, Any]:
    return {
        "task": task.name,
        "provider": provider,
        "duration": task.duration,
        "size": task.size,
        "ref_image": str(task.ref_image),
        "output": str(task.output),
        **identity,
    }


def _mark_submission_unknown(
    entry: dict[str, Any],
    state: dict[str, Any],
    state_path: Path,
    message: str,
) -> dict[str, Any]:
    entry = dict(entry)
    entry["status"] = "submission_unknown"
    entry["error"] = message
    state[str(entry["task"])] = entry
    write_state(state_path, state)
    return entry


def _is_definitive_submit_rejection(error: BaseException) -> bool:
    match = re.search(r"\bHTTP\s+(\d{3})\b", str(error))
    if match is None:
        return False
    status = int(match.group(1))
    return status in {400, 401, 403, 404, 409, 413, 422, 429}


def _submit_one(
    task: VideoTask,
    state: dict[str, Any],
    state_path: Path,
    timeout: float,
    *,
    provider: str = "teleapi",
    base_url: str = MUSE2API_BASE_URL,
) -> dict[str, Any]:
    identity = video_task_identity(task, provider=provider)
    existing = state.get(task.name)
    if existing is not None and not isinstance(existing, dict):
        raise VideoGenerationError(
            f"task {task.name} state is not an object",
            retryable=False,
        )
    if existing:
        _validate_existing_task_identity(task, existing, identity)
        status = str(existing.get("status") or "")
        if existing.get("job_id"):
            if status not in RETRYABLE_TASK_STATUSES:
                return existing
        elif status in BLOCKED_TASK_STATUSES:
            return existing
        elif status == "submitting" or existing.get("submit_intent_at"):
            return _mark_submission_unknown(
                existing,
                state,
                state_path,
                "previous submission intent has no job id; "
                "verify the upstream service manually before retrying",
            )
        elif status not in RETRYABLE_TASK_STATUSES:
            return _mark_submission_unknown(
                existing,
                state,
                state_path,
                "non-terminal task state has no job id; "
                "verify the upstream service manually before retrying",
            )

    intent = dict(existing) if existing else {}
    for stale in (
        "download_error",
        "downloaded_bytes",
        "downloaded_poster",
        "downloaded_sha256",
        "downloaded_video",
        "error",
        "job",
        "job_id",
        "polled_at",
        "poster_error",
        "progress",
        "progress_note",
        "submit_error",
        "submitted_at",
    ):
        intent.pop(stale, None)
    intent.update(_task_state_fields(task, identity, provider=provider))
    intent["status"] = "submitting"
    intent["submit_intent_at"] = datetime.now(timezone.utc).isoformat()
    state[task.name] = intent
    write_state(state_path, state)

    try:
        job_id, reference_metadata = submit_task(
            task,
            provider=provider,
            base_url=base_url,
            timeout=timeout,
        )
    except VideoGenerationError as error:
        diagnostic = _redact_diagnostic(error)
        intent["submit_error"] = diagnostic
        if _is_definitive_submit_rejection(error):
            intent["status"] = "failed"
            intent["error"] = diagnostic
            intent.pop("submit_intent_at", None)
            state[task.name] = intent
            write_state(state_path, state)
        else:
            _mark_submission_unknown(
                intent,
                state,
                state_path,
                "submission outcome is unknown after the submit request failed: "
                + diagnostic,
            )
        raise

    entry = dict(intent)
    entry["job_id"] = job_id
    entry["status"] = "queued"
    entry["reference"] = reference_metadata
    entry["submitted_at"] = datetime.now(timezone.utc).isoformat()
    entry.pop("submit_error", None)
    state[task.name] = entry
    write_state(state_path, state)
    return entry


def preflight_manifest(
    manifest: Path,
    output_dir: Path,
    *,
    report_path: Path | None = None,
    approved_keyframes: Path | None = None,
) -> dict[str, Any]:
    _require_approved_keyframes(manifest, approved_keyframes)
    tasks = load_tasks(manifest, output_dir)
    _validate_unique_task_names(tasks)
    if approved_keyframes is not None:
        tasks = _gate_approved_tasks(tasks, approved_keyframes)
    report = preflight_tasks(tasks)
    report.update(
        {
            "manifest": str(manifest),
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    if approved_keyframes is not None:
        report["approved_keyframes"] = str(approved_keyframes)
    write_state(report_path or output_dir / "_preflight_report.json", report)
    return report


def _safe_job_record(job: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key in (
        "id",
        "status",
        "progress",
        "progress_note",
        "video",
        "poster",
        "error",
    ):
        if key not in job:
            continue
        value = job[key]
        result[key] = (
            _redact_diagnostic(value)
            if isinstance(value, str)
            else value
        )
    return result


def _safe_identity_result(value: Any, *, depth: int = 0) -> Any:
    if depth > 8:
        return "[TRUNCATED]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _redact_diagnostic(value)
    if isinstance(value, list):
        return [
            _safe_identity_result(item, depth=depth + 1)
            for item in value[:100]
        ]
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for raw_key, item in list(value.items())[:100]:
            key = _redact_diagnostic(raw_key)
            lowered = key.lower()
            if any(
                marker in lowered
                for marker in ("authorization", "base64", "cookie", "data_url")
            ):
                result[key] = "[REDACTED]"
            else:
                result[key] = _safe_identity_result(
                    item,
                    depth=depth + 1,
                )
        return result
    return _redact_diagnostic(value)


def _archive_current_job(entry: dict[str, Any], reason: str) -> None:
    job_id = entry.get("job_id")
    if not isinstance(job_id, str) or not job_id:
        return
    history = entry.get("job_history")
    if not isinstance(history, list):
        history = []
    if any(
        isinstance(item, dict) and item.get("job_id") == job_id
        for item in history
    ):
        entry["job_history"] = history
        return
    snapshot: dict[str, Any] = {"job_id": job_id}
    for key in (
        "status",
        "submitted_at",
        "polled_at",
        "downloaded_video",
        "downloaded_bytes",
        "downloaded_sha256",
        "error",
        "identity_qa",
        "identity_error",
        "identity_retry_count",
        "identity_retry_exhausted",
    ):
        if key in entry:
            value = entry[key]
            snapshot[key] = (
                _safe_identity_result(value)
                if key == "identity_qa"
                else _redact_diagnostic(value)
                if isinstance(value, str)
                else value
            )
    snapshot["archive_reason"] = reason
    history.append(snapshot)
    entry["job_history"] = history


def apply_identity_outcome(
    entry: dict[str, Any],
    result: dict[str, Any],
    *,
    max_identity_retries: int = 2,
) -> str:
    if max_identity_retries < 0:
        raise ValueError("max_identity_retries must not be negative")
    if not isinstance(result, dict):
        raise VideoGenerationError(
            "identity evaluator returned a non-object result",
            retryable=False,
        )
    safe_result = _safe_identity_result(result)
    entry["identity_qa"] = safe_result
    status = str(result.get("status") or "")
    if status in {"accepted", "approved"} and result.get("issues"):
        status = "review_required"
    if status in {"accepted", "approved"}:
        entry["status"] = "done"
        entry.pop("error", None)
        entry.pop("identity_error", None)
        entry.pop("identity_retry_exhausted", None)
        entry["identity_approved_at"] = datetime.now(timezone.utc).isoformat()
        return "done"
    if status not in {"rejected", "review_required"}:
        entry["status"] = "identity_blocked"
        safe_status = _redact_diagnostic(status)[:200] or "missing"
        entry["error"] = f"invalid identity QA status: {safe_status}"
        entry["identity_retry_exhausted"] = True
        _archive_current_job(entry, "invalid_identity_result")
        return "blocked"

    if status == "review_required":
        _archive_current_job(entry, "identity_review_required")
        entry["status"] = "identity_blocked"
        entry["error"] = "identity QA requires manual review"
        entry.pop("identity_retry_exhausted", None)
        return "blocked"

    _archive_current_job(entry, f"identity_{status}")
    count = int(entry.get("identity_retry_count") or 0) + 1
    entry["identity_retry_count"] = count
    entry["identity_rejected_at"] = datetime.now(timezone.utc).isoformat()
    if count <= max_identity_retries:
        entry["status"] = "identity_rejected"
        entry.pop("identity_retry_exhausted", None)
        return "retry"
    entry["status"] = "identity_blocked"
    entry["identity_retry_exhausted"] = True
    entry["error"] = (
        f"identity QA failed after {max_identity_retries} retries"
    )
    return "blocked"


def _run_identity_evaluation(
    task: VideoTask,
    entry: dict[str, Any],
    state: dict[str, Any],
    state_path: Path,
    identity_evaluator: Callable[[VideoTask, Path], dict[str, Any]],
    *,
    max_identity_retries: int,
    skip_identity_qa: bool = False,
) -> str:
    if skip_identity_qa:
        entry["status"] = "done"
        entry["identity_qa"] = {
            "status": "manual_review_required",
            "issues": [],
        }
        entry["identity_qa_deferred_at"] = datetime.now(timezone.utc).isoformat()
        write_state(state_path, state)
        print(f"[identity] {task.name} deferred for visual review")
        return "done"
    entry["status"] = "identity_checking"
    entry.pop("error", None)
    entry.pop("identity_error", None)
    entry.pop("identity_retry_exhausted", None)
    write_state(state_path, state)
    try:
        result = identity_evaluator(task, task.output)
    except Exception as error:
        diagnostic = _redact_diagnostic(error)
        entry["status"] = "identity_blocked"
        entry["identity_qa"] = {
            "status": "blocked",
            "issues": [diagnostic],
        }
        entry["identity_error"] = diagnostic
        entry["identity_retry_exhausted"] = True
        _archive_current_job(entry, "identity_evaluator_error")
        write_state(state_path, state)
        print(
            f"[identity] {task.name} blocked: {diagnostic}",
            file=sys.stderr,
            flush=True,
        )
        return "blocked"
    action = apply_identity_outcome(
        entry,
        result,
        max_identity_retries=max_identity_retries,
    )
    write_state(state_path, state)
    print(f"[identity] {task.name} {action}", flush=True)
    return action


def _identity_thresholds(
    report_path: Path,
) -> Any:
    try:
        from scripts import identity_qa
    except ImportError:  # Direct CLI execution.
        import identity_qa  # type: ignore[no-redef]

    if report_path.is_file():
        try:
            return identity_qa.thresholds_from_report(report_path)
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass
    return identity_qa.IdentityThresholds()


def _approved_scene_ids_for_tasks(
    tasks: list[VideoTask],
    approved: dict[str, Any],
) -> dict[str, str]:
    approved_by_path: dict[str, dict[str, Any]] = {}
    for scene in approved.get("scenes", []):
        if not isinstance(scene, dict):
            continue
        raw_path = scene.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            continue
        try:
            scene_path = Path(raw_path).expanduser().resolve(strict=False)
        except OSError:
            continue
        key = os.path.normcase(str(scene_path))
        if key in approved_by_path:
            raise VideoGenerationError(
                f"approved keyframe path is ambiguous: {raw_path}",
                retryable=False,
            )
        approved_by_path[key] = scene

    mapping: dict[str, str] = {}
    for task in tasks:
        key = os.path.normcase(str(task.ref_image.resolve(strict=False)))
        scene = approved_by_path.get(key)
        if scene is None:
            raise VideoGenerationError(
                f"identity QA has no approved scene for task {task.name}",
                retryable=False,
            )
        approved_sha256 = scene.get("sha256")
        if (
            not isinstance(approved_sha256, str)
            or not task.approved_keyframe_sha256
            or approved_sha256.lower() != task.approved_keyframe_sha256.lower()
        ):
            raise VideoGenerationError(
                f"identity QA approved hash changed for task {task.name}",
                retryable=False,
            )
        scene_id = str(scene.get("scene_id") or "").strip()
        if not scene_id:
            raise VideoGenerationError(
                f"identity QA has no scene id for task {task.name}",
                retryable=False,
            )
        mapping[task.name] = scene_id
    return mapping


def _build_default_identity_evaluator(
    tasks: list[VideoTask],
    approved_keyframes: Path,
    *,
    scene_casts_path: Path | None = None,
    identity_manifest: Path | None = None,
    model_dir: Path | None = None,
) -> Callable[[VideoTask, Path], dict[str, Any]]:
    try:
        from scripts import identity_qa
        from scripts.keyframe_qa import _scene_cast_from_dict, load_scene_casts
    except ImportError:  # Direct CLI execution.
        import identity_qa  # type: ignore[no-redef]
        from keyframe_qa import _scene_cast_from_dict, load_scene_casts  # type: ignore[no-redef]

    production_root = approved_keyframes.resolve(strict=False).parent.parent.parent
    scene_casts_path = scene_casts_path or production_root / "scene_casts.json"
    identity_manifest = (
        identity_manifest
        or production_root / "identity" / "identity_manifest.json"
    )
    model_dir = model_dir or REPOSITORY_ROOT / "tmp" / "identity_models"
    baseline_report = identity_manifest.parent / "identity_baseline_report.json"
    for label, path in (
        ("scene casts", scene_casts_path),
        ("identity manifest", identity_manifest),
    ):
        if not path.is_file():
            raise VideoGenerationError(
                f"identity QA requires {label}: {path}",
                retryable=False,
            )

    approved = _load_approved_keyframes(approved_keyframes)
    use_v3_evaluator = approved.get("schema_version") == 3
    if use_v3_evaluator:
        try:
            from scripts import video_qa_v3
        except ImportError:  # Direct CLI execution.
            import video_qa_v3  # type: ignore[no-redef]
    expected_identity_hash = approved.get("identity_manifest_sha256")
    actual_identity_hash = _sha256(identity_manifest.read_bytes())
    if (
        not isinstance(expected_identity_hash, str)
        or expected_identity_hash.lower() != actual_identity_hash
    ):
        raise VideoGenerationError(
            "identity manifest changed after keyframe approval",
            retryable=False,
        )

    scenes = load_scene_casts(scene_casts_path)
    scene_id_by_task = _approved_scene_ids_for_tasks(tasks, approved)
    for task in tasks:
        scene_id = scene_id_by_task[task.name]
        if not scene_id or scene_id not in scenes:
            raise VideoGenerationError(
                f"identity QA has no SceneCast for task {task.name}",
                retryable=False,
            )

    for spec in (identity_qa.YUNET, identity_qa.SFACE):
        identity_qa.ensure_model(
            model_dir / str(spec["name"]),
            url=str(spec["url"]),
            expected_bytes=int(spec["bytes"]),
            expected_sha256=str(spec["sha256"]),
        )
    thresholds = _identity_thresholds(baseline_report)

    def evaluator(task: VideoTask, clip: Path) -> dict[str, Any]:
        expected = _scene_cast_from_dict(scenes[scene_id_by_task[task.name]])
        if use_v3_evaluator:
            return video_qa_v3.evaluate_video_clip_v3(
                clip,
                expected=expected,
                approved_keyframe=task.ref_image,
                identity_manifest=identity_manifest,
                model_dir=model_dir,
                thresholds=thresholds,
                fractions=(0.1, 0.5, 0.9),
            )
        return identity_qa.evaluate_video_clip(
            clip,
            expected,
            task.ref_image,
            identity_manifest,
            model_dir,
            thresholds,
        )

    return evaluator


def validate_provider_concurrency(provider: str, max_concurrent: int) -> None:
    if max_concurrent < 1:
        raise ValueError("max_concurrent must be at least 1")
    if provider in {"muse2api", "new-api-muse"} and max_concurrent != 1:
        raise ValueError(f"{provider} supports exactly one active video task")
    if provider == "teleapi" and max_concurrent > 2:
        raise ValueError("teleapi supports at most two active video tasks")


def run_batch(
    manifest: Path,
    output_dir: Path,
    *,
    provider: str = "teleapi",
    base_url: str = MUSE2API_BASE_URL,
    dry_run: bool = False,
    approved_keyframes: Path | None = None,
    state_file: Path | None = None,
    poll: bool = True,
    submit_only: bool = False,
    max_concurrent: int = 1,
    poll_interval: float = 60.0,
    min_submit_interval: float = MIN_SUBMIT_INTERVAL,
    job_timeout: float = 7200.0,
    request_timeout: float = 120.0,
    identity_evaluator: Callable[[VideoTask, Path], dict[str, Any]] | None = None,
    max_identity_retries: int = 2,
    scene_casts_path: Path | None = None,
    identity_manifest: Path | None = None,
    identity_model_dir: Path | None = None,
    skip_identity_qa: bool = False,
) -> list[dict[str, Any]]:
    _require_approved_keyframes(manifest, approved_keyframes)
    if provider not in {"muse2api", "new-api-muse", "teleapi"}:
        raise ValueError(f"unknown video provider: {provider}")
    validate_provider_concurrency(provider, max_concurrent)
    if min_submit_interval < 0:
        raise ValueError("min_submit_interval must not be negative")
    if max_identity_retries < 0:
        raise ValueError("max_identity_retries must not be negative")
    tasks = load_tasks(manifest, output_dir)
    _validate_unique_task_names(tasks)
    if approved_keyframes is not None:
        tasks = _gate_approved_tasks(tasks, approved_keyframes)
    if dry_run:
        return [
            {
                "status": "planned",
                "name": task.name,
                "provider": provider,
                "output": str(task.output),
                "duration": task.duration,
                "size": task.size,
                "ref_image": str(task.ref_image),
                "prompt_chars": len(task.prompt),
            }
            for task in tasks
        ]
    report = preflight_tasks(tasks)
    report.update(
        {
            "manifest": str(manifest),
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    if approved_keyframes is not None:
        report["approved_keyframes"] = str(approved_keyframes)
    write_state(output_dir / "_preflight_report.json", report)
    preflight = report
    print(
        f"[preflight] {preflight['tasks']} tasks, "
        f"{preflight['unique_references']} unique references validated",
        flush=True,
    )
    if identity_evaluator is None and approved_keyframes is not None:
        identity_evaluator = _build_default_identity_evaluator(
            tasks,
            approved_keyframes,
            scene_casts_path=scene_casts_path,
            identity_manifest=identity_manifest,
            model_dir=identity_model_dir,
        )
    state_path = state_file or output_dir / "_video_state.json"
    state = read_state(state_path)
    task_by_name = {task.name: task for task in tasks}
    started = time.monotonic()
    last_submit_finished = _submit_clock_from_state(state)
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
            existing = state.get(task.name)
            reusable = isinstance(existing, dict) and (
                (
                    bool(existing.get("job_id"))
                    and existing.get("status") not in RETRYABLE_TASK_STATUSES
                )
                or (
                    not existing.get("job_id")
                    and existing.get("status") in BLOCKED_TASK_STATUSES
                )
            )
            if not reusable:
                _respect_submit_interval(
                    last_submit_finished,
                    min_submit_interval,
                )
            before_intent = (
                existing.get("submit_intent_at")
                if isinstance(existing, dict)
                else None
            )
            try:
                entry = _submit_one(
                    task,
                    state,
                    state_path,
                    request_timeout,
                    provider=provider,
                    base_url=base_url,
                )
            except VideoGenerationError as error:
                last_submit_error = _redact_diagnostic(error)
                current = state.get(task.name)
                if isinstance(current, dict):
                    if current.get("status") != "submission_unknown":
                        current["error"] = last_submit_error
                        if not error.retryable:
                            current["status"] = (
                                "identity_mismatch"
                                if current.get("job_id")
                                else "failed"
                            )
                        write_state(state_path, state)
                else:
                    state[task.name] = {
                        **_task_state_fields(
                            task,
                            video_task_identity(task, provider=provider),
                            provider=provider,
                        ),
                        "status": "failed",
                        "error": last_submit_error,
                    }
                    write_state(state_path, state)
                after_intent = (
                    state.get(task.name, {}).get("submit_intent_at")
                    if isinstance(state.get(task.name), dict)
                    else None
                )
                if after_intent != before_intent:
                    last_submit_finished = time.monotonic()
                if not error.retryable:
                    next_task_index += 1
                    print(
                        f"[submit] {task.name} failed: {last_submit_error}",
                        file=sys.stderr,
                        flush=True,
                    )
                    continue
                print(
                    f"[submit] {task.name} temporary error: {last_submit_error}",
                    file=sys.stderr,
                    flush=True,
                )
                break
            after_intent = entry.get("submit_intent_at")
            if after_intent != before_intent:
                last_submit_finished = time.monotonic()
            next_task_index += 1
            last_submit_error = ""
            if entry.get("job_id"):
                print(
                    f"[submit {next_task_index}/{len(tasks)}] "
                    f"{task.name} -> {entry['job_id']}",
                    flush=True,
                )
            else:
                print(
                    f"[submit {next_task_index}/{len(tasks)}] "
                    f"{task.name} {entry.get('status', 'blocked')}",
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

        identity_retry_requested = False
        for name in running:
            task = task_by_name[name]
            entry = state[name]
            job_id = entry["job_id"]
            try:
                job = get_job(
                    job_id,
                    provider=provider,
                    base_url=base_url,
                    timeout=request_timeout,
                )
            except VideoGenerationError as error:
                if error.retryable:
                    diagnostic = _redact_diagnostic(error)
                    print(
                        f"[poll] {name} temporary error: {diagnostic}",
                        file=sys.stderr,
                        flush=True,
                    )
                    continue
                entry["status"] = "submission_unknown"
                entry["error"] = _redact_diagnostic(error)
                write_state(state_path, state)
                print(f"[poll] {name} failed: {entry['error']}", flush=True)
                continue
            safe_job = _safe_job_record(job)
            status = str(safe_job.get("status") or "queued")
            entry["status"] = status
            entry["progress"] = safe_job.get("progress")
            entry["progress_note"] = safe_job.get("progress_note", "")
            entry["job"] = safe_job
            entry["polled_at"] = datetime.now(timezone.utc).isoformat()
            if status == "done":
                urls = output_urls(
                    safe_job,
                    provider=provider,
                    base_url=base_url,
                )
                if "video" not in urls:
                    entry["status"] = "failed"
                    entry["error"] = "done job contains no video URL"
                else:
                    try:
                        _download(
                            urls["video"],
                            task.output,
                            headers=(
                                {
                                    "Authorization": (
                                        "Bearer " + _new_api_muse_api_key()
                                    )
                                }
                                if provider == "new-api-muse"
                                else None
                            ),
                        )
                    except VideoGenerationError as error:
                        entry["status"] = "download_pending"
                        entry["download_error"] = _redact_diagnostic(error)
                        print(
                            f"[download] {name} will retry: "
                            f"{entry['download_error']}",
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
                                entry["poster_error"] = _redact_diagnostic(error)
                                print(
                                    f"[poster] {name} skipped: "
                                    f"{entry['poster_error']}",
                                    file=sys.stderr,
                                    flush=True,
                                )
                        if identity_evaluator is not None:
                            action = _run_identity_evaluation(
                                task,
                                entry,
                                state,
                                state_path,
                                identity_evaluator,
                                max_identity_retries=max_identity_retries,
                                skip_identity_qa=skip_identity_qa,
                            )
                            if action == "retry":
                                identity_retry_requested = True
                                next_task_index = 0
            elif status == "failed":
                entry["error"] = _redact_diagnostic(
                    job.get("error") or "video job failed"
                )
            write_state(state_path, state)
            print(
                f"[poll] {name} {entry['status']} {entry.get('progress', '')}",
                flush=True,
            )
        if identity_retry_requested:
            continue
        time.sleep(poll_interval)

    return [state[task.name] for task in tasks]


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Submit and poll video jobs.")
    parser.add_argument(
        "--provider",
        choices=("muse2api", "new-api-muse", "teleapi"),
        default=DEFAULT_VIDEO_PROVIDER,
    )
    parser.add_argument("--base-url")
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--state-file", type=Path)
    parser.add_argument("--approved-keyframes", type=Path)
    parser.add_argument("--check-session", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--submit-only", action="store_true")
    parser.add_argument("--skip-identity-qa", action="store_true")
    parser.add_argument("--max-concurrent", type=int, default=1)
    parser.add_argument("--poll-interval", type=float, default=60.0)
    parser.add_argument(
        "--min-submit-interval",
        type=float,
        default=MIN_SUBMIT_INTERVAL,
    )
    parser.add_argument("--job-timeout", type=float, default=7200.0)
    parser.add_argument("--request-timeout", type=float, default=120.0)
    return parser.parse_args(argv)


def main() -> int:
    args = _parse_args()
    try:
        base_url = args.base_url or (
            NEW_API_MUSE_BASE_URL
            if args.provider == "new-api-muse"
            else MUSE2API_BASE_URL
        )
        if args.check_session:
            result = verify_session(
                provider=args.provider,
                base_url=base_url,
                timeout=args.request_timeout,
            )
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["logged_in"] else 2
        if args.manifest is None:
            raise ValueError("--manifest is required unless --check-session is used")
        if args.output_dir is None:
            raise ValueError("--output-dir is required unless --check-session is used")
        if (
            args.manifest.name.lower()
            in VIDEO_MANIFESTS_REQUIRING_APPROVAL
            and args.approved_keyframes is None
        ):
            raise ValueError(
                f"--approved-keyframes is required for {args.manifest.name}"
            )
        if args.preflight:
            report = preflight_manifest(
                args.manifest,
                args.output_dir,
                approved_keyframes=args.approved_keyframes,
            )
            print(json.dumps(report, ensure_ascii=False))
            return 0
        report = run_batch(
            args.manifest,
            args.output_dir,
            provider=args.provider,
            base_url=base_url,
            dry_run=args.dry_run,
            approved_keyframes=args.approved_keyframes,
            state_file=args.state_file,
            submit_only=args.submit_only,
            max_concurrent=args.max_concurrent,
            poll_interval=args.poll_interval,
            min_submit_interval=args.min_submit_interval,
            job_timeout=args.job_timeout,
            request_timeout=args.request_timeout,
            skip_identity_qa=args.skip_identity_qa,
        )
        if args.dry_run:
            for item in report:
                print(json.dumps(item, ensure_ascii=False))
        failed = [
            item
            for item in report
            if item.get("status")
            in {*RETRYABLE_TASK_STATUSES, *BLOCKED_TASK_STATUSES}
        ]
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
        print(f"error: {_redact_diagnostic(error)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

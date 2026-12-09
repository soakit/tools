from __future__ import annotations

import json
import os
from pathlib import Path

import win32crypt


DEFAULT_CREDENTIAL_BUNDLE = Path(
    r"C:\Users\Administrator\.codex\secrets\ming-609-teleapi"
)


class CredentialError(RuntimeError):
    pass


def _metadata(bundle_dir: Path) -> dict[str, object]:
    path = bundle_dir / "metadata.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise CredentialError(
            f"credential metadata is unavailable: {path}"
        ) from error
    if not isinstance(value, dict):
        raise CredentialError(f"credential metadata is invalid: {path}")
    return value


def load_dpapi_secret(bundle_dir: Path, secret_field: str) -> str:
    metadata = _metadata(bundle_dir)
    raw_relative = metadata.get(secret_field)
    if not isinstance(raw_relative, str) or not raw_relative:
        raise CredentialError(
            f"credential metadata has no {secret_field}: {bundle_dir}"
        )
    relative = Path(raw_relative)
    if relative.is_absolute():
        raise CredentialError("credential path is outside credential bundle")
    path = (bundle_dir / relative).resolve(strict=False)
    try:
        path.relative_to(bundle_dir.resolve(strict=True))
    except (OSError, ValueError) as error:
        raise CredentialError(
            "credential path is outside credential bundle"
        ) from error
    try:
        encrypted = bytes.fromhex(path.read_text(encoding="ascii").strip())
        _, plaintext = win32crypt.CryptUnprotectData(
            encrypted,
            None,
            None,
            None,
            0,
        )
        value = plaintext.decode("utf-16le").strip()
    except Exception as error:
        raise CredentialError(
            f"Windows DPAPI could not decrypt {path.name}"
        ) from error
    if not value:
        raise CredentialError(f"decrypted credential is empty: {path.name}")
    return value


def load_draw_api_key(
    bundle_dir: Path = DEFAULT_CREDENTIAL_BUNDLE,
) -> str:
    return load_dpapi_secret(bundle_dir, "draw_file")


def load_video_session(
    bundle_dir: Path = DEFAULT_CREDENTIAL_BUNDLE,
) -> str:
    return load_dpapi_secret(bundle_dir, "video_file")


def load_muse2api_key(
    bundle_dir: Path = DEFAULT_CREDENTIAL_BUNDLE,
) -> str:
    environment_value = os.environ.get("MUSE2API_KEY", "").strip()
    if environment_value:
        return environment_value
    return load_dpapi_secret(bundle_dir, "muse2api_key")


def load_new_api_muse_key(
    bundle_dir: Path = DEFAULT_CREDENTIAL_BUNDLE,
) -> str:
    environment_value = os.environ.get("NEW_API_MUSE_KEY", "").strip()
    if environment_value:
        return environment_value
    return load_dpapi_secret(bundle_dir, "new_api_muse_key")


def load_ainc_image_key(
    bundle_dir: Path = DEFAULT_CREDENTIAL_BUNDLE,
) -> str:
    environment_value = os.environ.get("AINC_IMAGE_KEY", "").strip()
    if environment_value:
        return environment_value
    return load_dpapi_secret(bundle_dir, "ainc_image_key")


def load_lyzm_image_key(
    bundle_dir: Path = DEFAULT_CREDENTIAL_BUNDLE,
) -> str:
    environment_value = os.environ.get("LYZM_IMAGE_KEY", "").strip()
    if environment_value:
        return environment_value
    return load_dpapi_secret(bundle_dir, "lyzm_image_key")

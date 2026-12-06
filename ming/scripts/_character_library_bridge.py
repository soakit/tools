"""Load authoritative character modules from the portrait library."""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType
from typing import Any


TOOLS_ROOT = Path(__file__).resolve().parents[1]
PORTRAIT_LIBRARY_ENV = "MING_DYNASTY_PORTRAIT_ROOT"
DEFAULT_PORTRAIT_LIBRARY = (
    TOOLS_ROOT.parents[1] / "ming-dynasty-portrait"
)
_CACHE: dict[str, ModuleType] = {}


def portrait_scripts_root() -> Path:
    override = os.environ.get(PORTRAIT_LIBRARY_ENV)
    root = Path(override).expanduser() if override else DEFAULT_PORTRAIT_LIBRARY
    if not root.is_absolute():
        root = Path.cwd() / root
    return (root / "scripts").resolve(strict=False)


def load_character_module(name: str) -> ModuleType:
    cached = _CACHE.get(name)
    if cached is not None:
        return cached
    path = portrait_scripts_root() / f"{name}.py"
    if not path.is_file():
        raise ModuleNotFoundError(
            f"character module {name!r} is missing from the portrait library: {path}"
        )
    qualified = f"_ming_dynasty_portrait_scripts.{name}"
    spec = importlib.util.spec_from_file_location(qualified, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot create module spec for {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[qualified] = module
    spec.loader.exec_module(module)
    _CACHE[name] = module
    return module


def populate_character_module(namespace: dict[str, Any], name: str) -> None:
    module = load_character_module(name)
    for key, value in vars(module).items():
        if not key.startswith("__"):
            namespace[key] = value
    namespace["__file__"] = module.__file__
    namespace["__wrapped_character_module__"] = module

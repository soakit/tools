"""Character-library-aware Python package for the choreography project."""

from __future__ import annotations

import os
import sys
from pathlib import Path


TOOLS_ROOT = Path(__file__).resolve().parents[1]
PORTRAIT_LIBRARY_ENV = "MING_DYNASTY_PORTRAIT_ROOT"
DEFAULT_PORTRAIT_LIBRARY = (
    TOOLS_ROOT.parents[1] / "ming-dynasty-portrait"
)


def _portrait_scripts_directory() -> Path:
    override = os.environ.get(PORTRAIT_LIBRARY_ENV)
    root = Path(override).expanduser() if override else DEFAULT_PORTRAIT_LIBRARY
    if not root.is_absolute():
        root = Path.cwd() / root
    return (root / "scripts").resolve(strict=False)


PORTRAIT_SCRIPTS = _portrait_scripts_directory()
if PORTRAIT_SCRIPTS.is_dir():
    scripts_path = str(PORTRAIT_SCRIPTS)
    if scripts_path not in __path__:
        __path__.append(scripts_path)
    if scripts_path not in sys.path:
        sys.path.append(scripts_path)

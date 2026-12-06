from __future__ import annotations

import os
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
PORTRAIT_LIBRARY_ENV = "MING_DYNASTY_PORTRAIT_ROOT"
DEFAULT_PORTRAIT_LIBRARY = (
    REPOSITORY_ROOT.parents[1] / "ming-dynasty-portrait"
)
DRAFT_PATH_PARTS = {
    "generated",
    "candidates",
    "selected_candidates",
    "tmp",
    "_sync_backups",
    "backups",
    "quarantine",
}


def portrait_library_root() -> Path:
    """Return the canonical external character-image library."""
    override = os.environ.get(PORTRAIT_LIBRARY_ENV)
    root = Path(override).expanduser() if override else DEFAULT_PORTRAIT_LIBRARY
    if not root.is_absolute():
        root = Path.cwd() / root
    return root.resolve(strict=False)


def asset_candidates(
    value: str | Path,
    *,
    root: str | Path = REPOSITORY_ROOT,
    library_root: str | Path | None = None,
) -> tuple[Path, Path | None]:
    """Return the local diagnostic and canonical library paths for an asset."""
    path = Path(value).expanduser()
    if path.is_absolute():
        return path.resolve(strict=False), None
    local = (Path(root).expanduser() / path).resolve(strict=False)
    library = (
        Path(library_root).expanduser()
        if library_root is not None
        else portrait_library_root()
    )
    external = (library / path).resolve(strict=False)
    return local, external


def resolve_asset(
    value: str | Path,
    *,
    root: str | Path = REPOSITORY_ROOT,
    library_root: str | Path | None = None,
) -> Path:
    """Resolve a character asset from the canonical portrait library.

    Local copies are retained only as diagnostic paths for actionable error
    messages. They are never selected for production use.
    """
    local, external = asset_candidates(
        value,
        root=root,
        library_root=library_root,
    )
    if external is None:
        return local
    return external


def resolve_existing_asset(
    value: str | Path,
    *,
    root: str | Path = REPOSITORY_ROOT,
    library_root: str | Path | None = None,
) -> Path:
    path = resolve_asset(value, root=root, library_root=library_root)
    if not path.is_file():
        raise FileNotFoundError(f"character asset is missing: {path}")
    parts = {part.lower() for part in path.parts}
    forbidden = parts & DRAFT_PATH_PARTS
    if forbidden:
        raise PermissionError(
            "character asset is not finalized: "
            f"{path} (forbidden path components: {sorted(forbidden)})"
        )
    return path


def resolve_workspace_asset(
    value: str | Path,
    *,
    root: str | Path = REPOSITORY_ROOT,
    library_root: str | Path | None = None,
) -> Path:
    """Resolve an absolute workspace path while still allowing the library."""
    path = Path(value).expanduser()
    if not path.is_absolute():
        return resolve_asset(path, root=root, library_root=library_root)
    try:
        relative = path.resolve(strict=False).relative_to(
            Path(root).resolve(strict=False)
        )
    except ValueError:
        local, external = asset_candidates(
            path,
            root=root,
            library_root=library_root,
        )
        return external or local
    return resolve_asset(relative, root=root, library_root=library_root)

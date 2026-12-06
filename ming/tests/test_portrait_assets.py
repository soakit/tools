from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import portrait_assets as module


class PortraitAssetResolutionTests(unittest.TestCase):
    def test_external_final_asset_wins_over_local_copy(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local = root / "character_refs" / "portrait.jpg"
            external = root / "library" / "character_refs" / "portrait.jpg"
            local.parent.mkdir(parents=True)
            external.parent.mkdir(parents=True)
            local.write_bytes(b"local")
            external.write_bytes(b"external")

            resolved = module.resolve_asset(
                "character_refs/portrait.jpg",
                root=root,
                library_root=root / "library",
            )

        self.assertEqual(resolved, external.resolve())

    def test_external_asset_is_resolved_when_no_local_copy_exists(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            external = root / "library" / "assets" / "heads" / "role.png"
            external.parent.mkdir(parents=True)
            external.write_bytes(b"external")

            resolved = module.resolve_asset(
                "assets/heads/role.png",
                root=root,
                library_root=root / "library",
            )

        self.assertEqual(resolved, external.resolve())

    def test_missing_asset_returns_the_external_candidate_for_actionable_errors(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            resolved = module.resolve_asset(
                "character_refs/missing.jpg",
                root=root,
                library_root=root / "library",
            )

        self.assertEqual(
            resolved,
            (root / "library" / "character_refs" / "missing.jpg").resolve(),
        )

    def test_environment_can_override_the_external_library(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            library = Path(directory) / "portrait-library"
            with mock.patch.dict(
                module.os.environ,
                {module.PORTRAIT_LIBRARY_ENV: str(library)},
            ):
                self.assertEqual(
                    module.portrait_library_root(),
                    library.resolve(),
                )

    def test_absolute_workspace_path_is_remapped_even_when_local_file_exists(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local = root / "assets" / "heads" / "role.png"
            external = root / "library" / "assets" / "heads" / "role.png"
            local.parent.mkdir(parents=True)
            external.parent.mkdir(parents=True)
            local.write_bytes(b"draft")
            external.write_bytes(b"external")

            resolved = module.resolve_workspace_asset(
                root / "assets" / "heads" / "role.png",
                root=root,
                library_root=root / "library",
            )

        self.assertEqual(resolved, external.resolve())

    def test_existing_asset_rejects_candidate_directory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            candidate = root / "library" / "generated" / "heads" / "role.png"
            candidate.parent.mkdir(parents=True)
            candidate.write_bytes(b"draft")

            with self.assertRaisesRegex(PermissionError, "not finalized"):
                module.resolve_existing_asset(
                    "generated/heads/role.png",
                    root=root,
                    library_root=root / "library",
                )


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import unittest
from pathlib import Path

from scripts import character_assets
from scripts import identity_qa
from scripts import portrait_assets


class CharacterLibraryBridgeTests(unittest.TestCase):
    def test_character_assets_load_from_the_portrait_library(self) -> None:
        portrait_scripts = (
            portrait_assets.portrait_library_root() / "scripts"
        ).resolve()
        path = Path(character_assets.__file__).resolve()
        self.assertEqual(path.parent, portrait_scripts)

    def test_identity_qa_remains_in_the_choreography_project(self) -> None:
        path = Path(identity_qa.__file__).resolve()
        self.assertEqual(
            path.parent,
            (Path(__file__).resolve().parents[1] / "scripts").resolve(),
        )

    def test_consumer_asset_adapter_remains_in_the_choreography_project(self) -> None:
        path = Path(portrait_assets.__file__).resolve()
        self.assertNotIn(
            portrait_assets.portrait_library_root().resolve(),
            path.parents,
        )
        self.assertEqual(path.name, "portrait_assets.py")


if __name__ == "__main__":
    unittest.main()

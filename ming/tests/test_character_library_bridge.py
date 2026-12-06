from __future__ import annotations

import unittest
from pathlib import Path

from scripts import character_assets
from scripts import identity_qa
from scripts import portrait_assets


class CharacterLibraryBridgeTests(unittest.TestCase):
    def test_character_implementations_load_from_the_portrait_library(self) -> None:
        portrait_scripts = (
            portrait_assets.portrait_library_root() / "scripts"
        ).resolve()
        for module in (identity_qa, character_assets):
            path = Path(module.__file__).resolve()
            self.assertEqual(path.parent, portrait_scripts)

    def test_consumer_asset_adapter_remains_in_the_choreography_project(self) -> None:
        path = Path(portrait_assets.__file__).resolve()
        self.assertNotIn(
            portrait_assets.portrait_library_root().resolve(),
            path.parents,
        )
        self.assertEqual(path.name, "portrait_assets.py")


if __name__ == "__main__":
    unittest.main()

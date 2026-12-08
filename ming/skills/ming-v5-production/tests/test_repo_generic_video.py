from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(
    os.environ.get("MING_REPO_ROOT", r"D:\workspace\tools\ming")
).resolve()
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import generate_videos


class GenericVideoGenerationTests(unittest.TestCase):
    def test_variable_approved_scene_count_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "approved_keyframes_v5.json"
            document = {
                "schema_version": 3,
                "identity_manifest_sha256": "a" * 64,
                "generation_manifest_sha256": "b" * 64,
                "qa_implementation_sha256": "c" * 64,
                "scenes": [
                    {
                        "scene_id": "01",
                        "name": "01_start",
                        "path": str(Path(directory) / "01_start.png"),
                        "sha256": "1" * 64,
                        "reference_sha256": "2" * 64,
                        "prompt_sha256": "3" * 64,
                        "status": "approved",
                    },
                    {
                        "scene_id": "02",
                        "name": "02_face",
                        "path": str(Path(directory) / "02_face.png"),
                        "sha256": "4" * 64,
                        "reference_sha256": "5" * 64,
                        "prompt_sha256": "6" * 64,
                        "status": "approved",
                    },
                ],
            }
            path.write_text(json.dumps(document), encoding="utf-8")
            loaded = generate_videos._load_approved_keyframes(path)
            self.assertEqual(len(loaded["scenes"]), 2)


if __name__ == "__main__":
    unittest.main()

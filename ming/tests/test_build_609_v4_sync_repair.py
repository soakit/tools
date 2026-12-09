from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts import build_609_v4_sync_repair as module


class AlignedApiPoolTests(unittest.TestCase):
    def test_script_can_run_directly_without_package_context(self) -> None:
        script = Path("scripts/build_609_v4_sync_repair.py").resolve()
        result = subprocess.run(
            [sys.executable, str(script), "--help"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_aligned_pool_records_source_and_target_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            (source / "609_s001.mp4").write_bytes(b"first-source")
            (source / "609_s002.mp4").write_bytes(b"second-source")

            report = module.build_aligned_api_pool(
                root,
                source_dir=source,
                output_dir=root / "aligned",
                source_map={
                    "609_s001": module.SourceClip("609_s001", 0.0),
                    "609_s002": module.SourceClip("609_s001", 0.5),
                },
            )

            aligned = root / "aligned"
            provenance = aligned / "_source_provenance.json"
            self.assertTrue((aligned / "609_s001.mp4").is_file())
            self.assertTrue((aligned / "609_s002.mp4").is_file())
            self.assertTrue(provenance.is_file())
            self.assertEqual(len(report["clips"]), 2)
            self.assertEqual(report["clips"][1]["source_shot"], "609_s001")
            self.assertEqual(report["clips"][1]["source_offset_sec"], 0.5)
            self.assertEqual(
                report["clips"][1]["source_sha256"],
                hashlib.sha256(b"first-source").hexdigest(),
            )
            self.assertEqual(
                report["clips"][1]["target_sha256"],
                hashlib.sha256(b"first-source").hexdigest(),
            )

    def test_aligned_pool_rejects_missing_source_clip(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()

            with self.assertRaisesRegex(FileNotFoundError, "609_s001"):
                module.build_aligned_api_pool(
                    root,
                    source_dir=source,
                    output_dir=root / "aligned",
                    source_map={
                        "609_s001": module.SourceClip("609_s001", 0.0),
                    },
                )

    def test_corrected_mapping_reuses_short_asset_safely(self) -> None:
        self.assertEqual(
            module.A_SOURCE_SHOT_MAP["609_s051"].source_shot,
            "609_s053",
        )
        self.assertEqual(
            module.A_SOURCE_SHOT_MAP["609_s018"].source_offset_sec,
            3.0,
        )

    def test_aligned_pool_rejects_source_from_a_different_scene(self) -> None:
        source_map = {
            "609_s051": module.SourceClip("609_s052", 0.0),
        }
        scenes = {
            "609_s051": "39",
            "609_s052": "39",
        }

        validated = module.validate_source_scene_alignment(
            source_map,
            scenes,
        )
        self.assertEqual(validated["609_s051"], "39")

        scenes["609_s052"] = "49"
        with self.assertRaisesRegex(ValueError, "scene mismatch"):
            module.validate_source_scene_alignment(source_map, scenes)

    def test_snapshot_scene_map_preserves_original_shot_semantics(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shots = root / "shots.csv"
            shots.write_text(
                "shot_id,scene_id\n609_s001,01\n609_s002,03\n",
                encoding="utf-8",
            )
            report_path = root / "scene_map.json"

            result = module.snapshot_scene_map(shots, report_path)

            self.assertEqual(result["shots"], {"609_s001": "01", "609_s002": "03"})
            self.assertEqual(
                json.loads(report_path.read_text(encoding="utf-8")),
                result,
            )

    def test_target_manifest_keeps_only_requested_shots(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.csv"
            output = root / "target.csv"
            source.write_text(
                "name,prompt,duration,size,ref_image\n"
                "609_s031,prompt-a,10,1920x1080,keyframes/a.png\n"
                "609_s032,prompt-b,5,1920x1080,keyframes/b.png\n",
                encoding="utf-8",
            )

            report = module.write_target_manifest(
                source,
                output,
                shot_ids={"609_s031"},
            )

            self.assertEqual(report["count"], 1)
            self.assertIn("609_s031", output.read_text(encoding="utf-8"))
            self.assertNotIn("609_s032", output.read_text(encoding="utf-8"))

    def test_aligned_identity_state_follows_source_clip_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_state = root / "state.json"
            source_state.write_text(
                json.dumps(
                    {
                        "609_s019": {
                            "task": "609_s019",
                            "status": "done",
                            "identity_qa": {"status": "approved", "issues": []},
                        },
                        "609_s020": {
                            "task": "609_s020",
                            "status": "done",
                            "identity_qa": {"status": "approved", "issues": []},
                        },
                    }
                ),
                encoding="utf-8",
            )
            provenance = root / "provenance.json"
            provenance.write_text(
                json.dumps(
                    {
                        "clips": [
                            {
                                "target_shot": "609_s019",
                                "source_shot": "609_s020",
                                "source_sha256": "a" * 64,
                                "target_sha256": "a" * 64,
                            },
                            {
                                "target_shot": "609_s020",
                                "source_shot": "609_s020",
                                "source_sha256": "a" * 64,
                                "target_sha256": "a" * 64,
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            output = root / "aligned_state.json"

            report = module.build_aligned_identity_state(
                source_state,
                provenance,
                output,
            )

            state = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(state["609_s019"]["task"], "609_s019")
            self.assertEqual(
                report["sources"]["609_s019"],
                "609_s020",
            )


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from scripts import prepare_review_finalized_video_inputs as module


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def write_shots(path: Path, scene_ids: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write("scene_id,video_prompt,motion,local_motion\n")
        for scene_id in scene_ids:
            handle.write(
                f"{scene_id},prompt for {scene_id},pull,人物动作自然\n"
            )


class PrepareReviewFinalizedVideoInputsTests(unittest.TestCase):
    def test_prepare_uses_hash_bound_ledger_finalization(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            keyframe = root / "final" / "scene_01.png"
            keyframe.parent.mkdir()
            Image.new("RGB", (1920, 1080), "#24384f").save(keyframe)
            digest = module.base.sha256_file(keyframe)
            ledger = root / "finalizations.json"
            write_json(
                ledger,
                {
                    "updated_at": "2026-12-10T00:00:00+00:00",
                    "selections": {
                        "611:01": {
                            "final_path": keyframe.as_posix(),
                            "sha256": digest,
                            "candidate_id": "candidate-01",
                            "candidate_source": "candidates",
                            "finalized_at": "2026-12-10T00:00:00+00:00",
                            "operator": "test-reviewer",
                        }
                    },
                },
            )
            source = root / "source"
            shots = source / "shots.csv"
            write_shots(shots, ["01"])
            scene_casts = source / "scene_casts.json"
            write_json(scene_casts, {"schema_version": 1, "scenes": []})
            write_json(
                source / "scene_contracts.json",
                {"schema_version": 1, "scenes": []},
            )
            write_json(
                source / "keyframes" / "qa" / "review_manifest.json",
                {"status": "review_required", "scenes": []},
            )

            result = module.prepare(
                episode=611,
                output_root=root / "output",
                finalization_ledger=ledger,
                shots_source=shots,
                scene_casts_source=scene_casts,
                repo_root=module.REPOSITORY_ROOT,
            )

            manifest = json.loads(
                Path(result["approved_manifest"]).read_text(encoding="utf-8")
            )
            self.assertEqual(manifest["source_version"], "keyframe-review-finalized")
            self.assertEqual(manifest["scenes"][0]["sha256"], digest)
            self.assertEqual(
                manifest["scenes"][0]["approval_source"],
                "keyframe-review-finalization-ledger",
            )
            prepared_shots = module.base.read_csv(Path(result["shots_csv"]))
            self.assertEqual(prepared_shots[0]["local_motion"], "pull")
            self.assertEqual(
                prepared_shots[0]["asset"],
                "keyframes/scene_01.png",
            )

    def test_explicit_operator_approval_records_limitation_for_unledgered_scene(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            keyframe = source / "keyframes" / "scene_01.png"
            keyframe.parent.mkdir(parents=True)
            Image.new("RGB", (1920, 1080), "#6a3424").save(keyframe)
            digest = module.base.sha256_file(keyframe)
            shots = source / "shots.csv"
            write_shots(shots, ["01"])
            scene_casts = source / "scene_casts.json"
            write_json(scene_casts, {"schema_version": 1, "scenes": []})
            write_json(
                source / "keyframes" / "qa" / "review_manifest.json",
                {
                    "status": "review_required",
                    "scenes": [
                        {
                            "scene_id": "01",
                            "path": keyframe.as_posix(),
                            "sha256": digest,
                            "status": "generated_ok",
                        }
                    ],
                },
            )
            ledger = root / "finalizations.json"
            write_json(ledger, {"updated_at": None, "selections": {}})

            result = module.prepare(
                episode=615,
                output_root=root / "output",
                finalization_ledger=ledger,
                shots_source=shots,
                scene_casts_source=scene_casts,
                repo_root=module.REPOSITORY_ROOT,
                allow_explicit_operator_approval=(
                    "Operator explicitly designated the current keyframes as final."
                ),
                approval_operator="operator",
            )

            manifest = json.loads(
                Path(result["approved_manifest"]).read_text(encoding="utf-8")
            )
            self.assertEqual(
                manifest["source_version"],
                "operator-explicit-finalized-keyframes",
            )
            self.assertIn("missing required scenes", manifest["approval_provenance"]["ledger_limitation"])
            self.assertEqual(
                manifest["approval_provenance"]["operator_note"],
                "Operator explicitly designated the current keyframes as final.",
            )
            self.assertEqual(manifest["scenes"][0]["sha256"], digest)
            self.assertEqual(manifest["scenes"][0]["review_operator"], "operator")

    def test_unledgered_scene_requires_explicit_operator_approval(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            shots = source / "shots.csv"
            write_shots(shots, ["01"])
            scene_casts = source / "scene_casts.json"
            write_json(scene_casts, {"schema_version": 1, "scenes": []})
            ledger = root / "finalizations.json"
            write_json(ledger, {"updated_at": None, "selections": {}})

            with self.assertRaisesRegex(ValueError, "missing required scenes"):
                module.prepare(
                    episode=615,
                    output_root=root / "output",
                    finalization_ledger=ledger,
                    shots_source=shots,
                    scene_casts_source=scene_casts,
                    repo_root=module.REPOSITORY_ROOT,
                )


if __name__ == "__main__":
    unittest.main()

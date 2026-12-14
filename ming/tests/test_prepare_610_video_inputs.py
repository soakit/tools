from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from scripts import prepare_610_video_inputs as module


class Prepare610VideoInputsTests(unittest.TestCase):
    def test_prepare_copies_only_approved_episode_frames(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            finals = root / "finals"
            finals.mkdir()
            selections = {}
            for index in range(1, 19):
                scene_id = f"{index:02d}"
                path = finals / f"scene_{scene_id}.png"
                Image.new("RGB", (1920, 1080), (50 + index, 40, 30)).save(path)
                selections[f"610:{scene_id}"] = {
                    "final_path": path.as_posix(),
                    "sha256": module.base.sha256_file(path),
                    "candidate_label": "原稿",
                    "candidate_id": f"candidate-{scene_id}",
                    "candidate_source": "正式关键帧",
                    "finalized_at": "2026-12-10T00:00:00+00:00",
                    "operator": "test",
                }
            ledger = root / "finalizations.json"
            ledger.write_text(
                json.dumps({"updated_at": "2026-12-10T00:00:00+00:00", "selections": selections}),
                encoding="utf-8",
            )
            identity = root / "identity"
            identity.mkdir()
            for name in (
                "identity_manifest.json",
                "identity_baseline_report.json",
                "pairwise_similarity.json",
            ):
                (identity / name).write_text("{}", encoding="utf-8")
            scene_casts = root / "scene_casts.json"
            scene_casts.write_text('{"schema_version":1,"scenes":[]}', encoding="utf-8")
            shots = root / "shots.csv"
            with shots.open("w", encoding="utf-8", newline="") as handle:
                handle.write("scene_id,video_prompt,local_motion\n")
                for index in range(1, 19):
                    handle.write(f"{index:02d},prompt {index},motion\n")
            result = module.prepare(
                output_root=root / "output",
                finalization_ledger=ledger,
                identity_source=identity,
                scene_casts_source=scene_casts,
                shots_source=shots,
            )
            self.assertEqual(result["scene_count"], 18)
            manifest = json.loads(
                Path(result["approved_manifest"]).read_text(encoding="utf-8")
            )
            self.assertEqual(len(manifest["scenes"]), 18)
            self.assertEqual(manifest["scenes"][0]["scene_id"], "01")
            self.assertEqual(
                manifest["scenes"][0]["reference_sha256"],
                manifest["scenes"][0]["sha256"],
            )
            video_shots = module.base.read_csv(Path(result["shots_csv"]))
            self.assertTrue(
                video_shots[0]["asset"].startswith("keyframes/scene_01")
            )
            self.assertEqual(video_shots[0]["local_motion"], "push")
            self.assertEqual(len(manifest["generation_manifest_sha256"]), 64)
            self.assertEqual(len(manifest["qa_implementation_sha256"]), 64)


if __name__ == "__main__":
    unittest.main()

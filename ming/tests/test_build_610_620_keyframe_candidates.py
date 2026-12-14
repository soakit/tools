from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts import build_610_620_keyframe_candidates as module


class Build610620KeyframeCandidateTests(unittest.TestCase):
    def test_prompt_direction_replaces_old_candidate_direction(self) -> None:
        prompt = "基础场景。候选构图约束：旧方向。"
        result = module._prompt_with_direction(prompt, "新的中近景方向")
        self.assertEqual(
            result,
            "基础场景。候选构图约束：新的中近景方向",
        )

    def test_candidate_plan_always_has_two_extra_rows_per_scene(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            episode_root = root / "610_keyframes_v5"
            (episode_root / "keyframes").mkdir(parents=True)
            manifest = episode_root / "keyframes_candidates.csv"
            manifest.write_text(
                "name,scene_id,prompt,size,negative_prompt,ref_images_json,"
                "ref_images_sha256_json,ref_kind_json,provider,model,"
                "ref_roles_json,cast_json,identity_visibility,"
                "allowed_extra_people\n"
                "01_测试,01,基础场景,1920*1080,负面,[] ,[],{},"
                "new-api-muse,muse-image,[],[] ,required,none\n",
                encoding="utf-8",
            )
            final = episode_root / "keyframes" / "01_测试.png"
            final.parent.mkdir(parents=True, exist_ok=True)
            final.write_bytes(b"test")
            plan_path = root / "plan.json"
            plan_path.write_text(
                json.dumps(
                    {
                        "episodes": [
                            {
                                "episode": 610,
                                "output_root": episode_root.as_posix(),
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            old_manifest = module.EXTRA_MANIFEST
            old_staging = module.STAGING_ROOT
            old_candidate_plan = module.CANDIDATE_PLAN
            try:
                module.STAGING_ROOT = root / "staging"
                module.EXTRA_MANIFEST = module.STAGING_ROOT / "extra.csv"
                module.CANDIDATE_PLAN = root / "candidates.json"
                result = module.build_candidate_plan(plan_path)
            finally:
                module.EXTRA_MANIFEST = old_manifest
                module.STAGING_ROOT = old_staging
                module.CANDIDATE_PLAN = old_candidate_plan
            self.assertEqual(result["scene_count"], 1)
            self.assertEqual(result["extra_candidate_count"], 2)
            self.assertEqual(len(result["scenes"][0]["candidates"]), 3)

    def test_variant_models_are_distinct(self) -> None:
        self.assertNotEqual(
            (module.VARIANTS[2]["provider"], module.VARIANTS[2]["model"]),
            (module.VARIANTS[3]["provider"], module.VARIANTS[3]["model"]),
        )


if __name__ == "__main__":
    unittest.main()

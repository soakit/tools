from __future__ import annotations

import unittest
from pathlib import Path

from scripts import build_609_quality as module


class Build609QualityTests(unittest.TestCase):
    def test_episode_has_reference_scale_shot_count(self) -> None:
        self.assertGreaterEqual(len(module.SEGMENT_SCENES), 70)
        self.assertLessEqual(len(module.SEGMENT_SCENES), 90)

    def test_every_segment_maps_to_a_declared_scene(self) -> None:
        scene_ids = {scene.scene_id for scene in module.SCENES}
        self.assertTrue(set(module.SEGMENT_SCENES).issubset(scene_ids))

    def test_every_generated_keyframe_is_used_by_the_timeline(self) -> None:
        self.assertEqual(set(module.SEGMENT_SCENES), {scene.scene_id for scene in module.SCENES})

    def test_scene_mapping_matches_late_episode_narrative_beats(self) -> None:
        qa = Path("srts_continued_audio/qa/第609集_夏言的死穴.json")
        srt = Path("srts_continued_audio/srts/第609集_夏言的死穴.srt")
        shots = module.build_shot_plan(qa, srt, 460.18)
        self.assertEqual(
            [shots[index]["scene_id"] for index in (19, 20, 21, 22, 23)],
            ["18", "19", "20", "20", "21"],
        )
        self.assertEqual(shots[45]["scene_id"], "27")
        self.assertEqual(shots[46]["scene_id"], "37")
        self.assertEqual(
            [shots[index]["scene_id"] for index in (66, 67, 68, 69)],
            ["53", "54", "55", "56"],
        )
        self.assertEqual(
            [shots[index]["scene_id"] for index in (71, 72, 73, 74)],
            ["57", "58", "59", "60"],
        )

    def test_every_image_prompt_stays_within_image_model_limits(self) -> None:
        for scene in module.SCENES:
            self.assertLessEqual(len(scene.image_prompt), 500, scene.scene_id)
            self.assertLessEqual(len(module.STYLE_NEGATIVE), 200, scene.scene_id)

    def test_keyframe_prompts_use_the_production_gongbi_style_contract(self) -> None:
        self.assertTrue(module.STYLE_POSITIVE.startswith("整体采用的明代工笔漫画"))
        self.assertIn("全片统一二维绘制", module.STYLE_POSITIVE)
        self.assertNotIn("赛璐珞与工笔融合", module.STYLE_POSITIVE)
        self.assertIn("三维CG", module.STYLE_NEGATIVE)

    def test_every_video_prompt_stays_within_video_model_limit(self) -> None:
        for scene in module.SCENES:
            prompt = module.make_video_prompt(scene)
            self.assertLessEqual(len(prompt), 500, scene.scene_id)

    def test_abc_priorities_have_distinct_scope(self) -> None:
        self.assertEqual(len(module.PRIORITY_A), 75)
        self.assertGreaterEqual(len(module.PRIORITY_B), 30)
        self.assertLessEqual(len(module.PRIORITY_B), 45)
        self.assertGreaterEqual(len(module.PRIORITY_C), 15)
        self.assertLessEqual(len(module.PRIORITY_C), 25)

    def test_timeline_covers_audio_once_without_gaps(self) -> None:
        qa = Path("srts_continued_audio/qa/第609集_夏言的死穴.json")
        srt = Path("srts_continued_audio/srts/第609集_夏言的死穴.srt")
        shots = module.build_shot_plan(qa, srt, 460.18)
        self.assertEqual(len(shots), 75)
        self.assertAlmostEqual(shots[0]["start_sec"], 0.0, places=3)
        self.assertAlmostEqual(shots[-1]["end_sec"], 460.18, places=3)
        for previous, current in zip(shots, shots[1:]):
            self.assertAlmostEqual(previous["end_sec"], current["start_sec"], places=3)
        self.assertAlmostEqual(
            sum(shot["duration_sec"] for shot in shots), 460.18, places=2
        )


if __name__ == "__main__":
    unittest.main()

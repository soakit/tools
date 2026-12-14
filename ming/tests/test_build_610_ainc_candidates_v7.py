from __future__ import annotations

import unittest

from scripts import build_610_ainc_candidates_v7 as module


class Build610AincCandidatesV7Tests(unittest.TestCase):
    def test_optimized_prompt_uses_scene_description_and_three_references(self) -> None:
        prompt = module.optimized_prompt(
            "基础提示词。参考图只锁定人物身份。",
            "夏言在皇帝面前陈述加强军备。",
            "强化人物关系。",
            ["夏言", "嘉靖帝"],
        )
        self.assertIn("正式场景描述优先级最高", prompt)
        self.assertIn("夏言在皇帝面前陈述加强军备", prompt)
        self.assertIn("图1是本场关键帧定稿", prompt)
        self.assertIn("图2是本场优选定稿", prompt)
        self.assertIn("图3是角色头像对照板", prompt)
        self.assertIn("夏言、嘉靖帝", prompt)

    def test_variants_cover_faithful_relationship_and_rich_scene(self) -> None:
        self.assertEqual(
            [variant["label"] for variant in module.VARIANTS],
            ["faithful-final", "relationship-close", "scene-rich"],
        )


if __name__ == "__main__":
    unittest.main()

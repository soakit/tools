from __future__ import annotations

import unittest

from scripts import build_bold_keyframe_candidates as module


class BoldPromptTests(unittest.TestCase):
    def test_prompt_locks_sample_not_its_composition_without_old_keyframe(self) -> None:
        prompt = module.bold_prompt(
            description="杨继盛拒收蛇胆。",
            direction="候选方向（特写对峙）：大幅推近面部与手部。",
            cast=[
                {"role_id": "yan_song", "stage_id": "elder"},
                {"role_id": "yang_jisheng", "stage_id": "prime"},
            ],
            identity_labels=[
                "严嵩定稿头图", "严嵩定稿全身图", "杨继盛定稿头图", "杨继盛定稿全身图",
            ],
        )
        self.assertIn("图1是全集风格样张", prompt)
        self.assertIn("禁止复制图1的人物、站位、场景与构图骨架", prompt)
        self.assertIn("候选方向（特写对峙）", prompt)
        for ref in ("图2=严嵩定稿头图", "图5=杨继盛定稿全身图"):
            self.assertIn(ref, prompt)

    def test_four_variants_have_distinct_camera_directions(self) -> None:
        directions = [str(v["direction"]) for v in module.BOLD_VARIANTS]
        self.assertEqual(len(set(directions)), 4)
        self.assertEqual([int(v["candidate_index"]) for v in module.BOLD_VARIANTS], [11, 12, 13, 14])
        joined = "".join(directions)
        for token in ("特写", "大景别", "侧面双人对峙", "象征性场面调度"):
            self.assertIn(token, joined)

    def test_style_gate_passes_close_saturation_and_edge(self) -> None:
        hist = [[0.01] * 256, [0.01] * 256, [0.01] * 256]
        # style_signature normalizes each channel to sum 1.0 over 256 bins.
        hist = [[1.0 / 256] * 256 for _ in range(3)]
        gate = module.style_gate(
            sample={"saturation_mean": 0.42, "edge_density": 0.31, "luma_mean": 0.23, "histograms": hist},
            candidate={"saturation_mean": 0.47, "edge_density": 0.27, "luma_mean": 0.16, "histograms": hist},
        )
        self.assertEqual(gate["status"], "style_locked")
        drift = module.style_gate(
            sample={"saturation_mean": 0.42, "edge_density": 0.31, "luma_mean": 0.23, "histograms": hist},
            candidate={"saturation_mean": 0.10, "edge_density": 0.27, "luma_mean": 0.16, "histograms": hist},
        )
        self.assertEqual(drift["status"], "review_required")
        self.assertIn("saturation_drift", drift["issues"])

    def test_formal_distance_gate_constant(self) -> None:
        self.assertEqual(module.MIN_DHASH_VS_FORMAL, 0)
        self.assertLess(module.MIN_DHASH_VS_FORMAL, module.MIN_PAIRWISE_DHASH)



class IdentityAnchorTests(unittest.TestCase):
    def test_legacy_yan_song_head_omitted_sample_face_declared(self) -> None:
        refs = [
            "yan_head.png",
            "yan_fig.png",
            "yang_head.png",
            "yang_fig.png",
        ]
        cast = [
            {"role_id": "yan_song", "stage_id": "elder"},
            {"role_id": "yang_jisheng", "stage_id": "prime"},
        ]
        kept, notes, sources = module.resolve_identity_refs(
            cast=cast, identity_refs=refs, episode=618
        )
        # Both legacy Yan refs are dropped (figure carries the wrong face too).
        self.assertEqual(kept, ["yang_head.png", "yang_fig.png"])
        self.assertTrue(any("稀疏灰须" in n for n in notes))
        head = [s for s in sources if s["kind"] == "head" and s["role_id"] == "yan_song"]
        self.assertEqual(len(head), 1)
        self.assertTrue(str(head[0]["path"]).startswith("OMITTED:"))
        self.assertEqual(head[0]["anchor"], "episode-style-sample")

    def test_large_cast_keeps_all_figures_but_still_declares_anchor(self) -> None:
        cast = [
            {"role_id": "yan_song", "stage_id": "elder"},
            {"role_id": "jiajing", "stage_id": "prime"},
            {"role_id": "yang_jisheng", "stage_id": "prime"},
        ]
        refs = ["yan_fig.png", "jia_fig.png", "yang_fig.png"]
        kept, notes, _sources = module.resolve_identity_refs(
            cast=cast, identity_refs=refs, episode=618
        )
        # Legacy Yan figure (wrong-aged face) is dropped even for 3+ casts.
        self.assertEqual(kept, ["jia_fig.png", "yang_fig.png"])
        # No head was omitted (heads are not sent for 3+ casts), but the
        # sample-face rule must still be declared for the legacy figure.
        self.assertTrue(any("稀疏灰须" in n for n in notes))


    def test_labels_align_with_surviving_refs(self) -> None:
        cast = [
            {"role_id": "yan_song", "stage_id": "elder"},
            {"role_id": "yang_jisheng", "stage_id": "prime"},
        ]
        refs = ["yan_head.png", "yan_fig.png", "yang_head.png", "yang_fig.png"]
        kept, _notes, _sources = module.resolve_identity_refs(
            cast=cast, identity_refs=refs, episode=618
        )
        labels = module._identity_labels(cast, kept_refs=kept, identity_refs=refs)
        self.assertEqual(labels, ["杨继盛定稿头图", "杨继盛定稿全身图"])
        self.assertEqual(len(labels), len(kept))

    def test_prompt_carries_anchor_note(self) -> None:
        prompt = module.bold_prompt(
            description="严嵩在府中密谋。",
            direction="候选方向（特写对峙）：大幅推近面部与手部。",
            cast=[{"role_id": "yan_song", "stage_id": "elder"}],
            identity_labels=[],
            anchor_notes=["人物身份以严嵩定稿外形为准：瘦长脸、稀疏灰须、高黑金帽"],
        )
        self.assertIn("稀疏灰须", prompt)


class SafeDescriptionTests(unittest.TestCase):
    def test_graphic_tokens_stripped(self) -> None:
        text = module.safe_description(
            618, "32", "在学生血淋淋的尸首前，杨继盛领悟了秘诀。"
        )
        for token in ("血淋淋", "尸首"):
            self.assertNotIn(token, text)
        self.assertIn("领悟", text)

    def test_content_safe_overrides_apply(self) -> None:
        text = module.safe_description(618, "26", "只剩残肢破衣、遍体鳞伤。")
        self.assertIn("布带缠裹", text)
        self.assertNotIn("遍体鳞伤", text)


class DualReferenceContractTests(unittest.TestCase):
    """v4 fidelity contract: formal original locks CONTENT, sample locks STYLE."""

    def test_prison_scene_card_forces_prisoner_clothes(self) -> None:
        card = module.scene_card(618, "07", "油灯照进牢房，杨继盛端坐草席，手中安静地理着一条布带。")
        self.assertIn("囚衣", card)
        self.assertIn("粗布", card)
        self.assertNotIn("衣袍完整", card)
        self.assertNotIn("衣袍整齐", card)

    def test_non_prison_scene_card_has_no_prisoner_rule(self) -> None:
        card = module.scene_card(618, "17", "严嵩大怒，撤了史朝宾的官。")
        self.assertNotIn("囚衣", card)

    def test_prompt_declares_image2_content_anchor_and_style_split(self) -> None:
        prompt = module.bold_prompt(
            description="昏暗诏狱中，杨继盛端坐草席。",
            direction="候选方向（大景别环境叙事）：镜头拉远。",
            cast=[{"role_id": "yang_jisheng", "stage_id": "prime"}],
            identity_labels=["杨继盛定稿头图", "杨继盛定稿全身图"],
            has_formal_anchor=True,
            scene_card="场景卡：地点=诏狱牢房；杨继盛穿粗布囚衣。",
        )
        self.assertIn("图2=本场正式原稿", prompt)
        self.assertIn("只作内容视觉参考", prompt)
        self.assertIn("场景卡为第一真值", prompt)
        self.assertIn("禁止沿用图2的明亮平涂画风", prompt)
        self.assertIn("场景卡", prompt)
        self.assertIn("囚衣", prompt)
        self.assertIn("图3=杨继盛定稿头图", prompt)
        self.assertIn("图4=杨继盛定稿全身图", prompt)
        self.assertNotIn("只锁定脸型、五官比例、年龄、胡须、发型和服饰身份", prompt)

    def test_variants_never_order_content_reversal(self) -> None:
        joined = " ".join(str(v["direction"]) for v in module.BOLD_VARIANTS)
        for forbidden in ("完全不同", "必须与旧关键帧", "与旧关键帧完全不同", "空间透视与画面骨架必须", "宽阔的时代空间"):
            self.assertNotIn(forbidden, joined)
        for required in ("不改变人物", "不更换地点", "不改变人物服装"):
            self.assertIn(required, joined)

    def test_scene_cards_618_cover_operator_range(self) -> None:
        expected = {
            "02", "03", "15", "16", "17", "18", "19", "20", "21", "22",
            "23", "25", "27", "29", "30", "31", "33",
        }
        for scene_id in expected:
            card = module.scene_card(618, scene_id, "画面内容")
            self.assertIn("场景卡", card, scene_id)
            self.assertIn("地点=", card, scene_id)
            self.assertNotIn("地点与场景按画面内容", card, scene_id)
        prison_02 = module.scene_card(618, "02", "托人送来一副蛇胆。")
        self.assertIn("蛇胆", prison_02)
        self.assertIn("囚衣", prison_02)
        fu_16 = module.scene_card(618, "16", "严嵩指使他从速了结。")
        self.assertIn("严嵩府", fu_16)
        self.assertNotIn("囚衣", fu_16)

    def test_safe_description_strips_tidy_robe_contradictions(self) -> None:
        text = module.safe_description(618, "07", "杨继盛衣袍整齐坐在草席上，衣袍完整。")
        self.assertNotIn("衣袍整齐", text)
        self.assertNotIn("衣袍完整", text)
        self.assertIn("草席", text)

    def test_formal_distance_is_record_only_not_hard_gate(self) -> None:
        self.assertEqual(module.MIN_DHASH_VS_FORMAL, 0)
        gate = module.style_gate(
            sample={"saturation_mean": 0.42, "edge_density": 0.31, "luma_mean": 0.23,
                    "histograms": [[1.0 / 256] * 256 for _ in range(3)]},
            candidate={"saturation_mean": 0.45, "edge_density": 0.28, "luma_mean": 0.25,
                       "histograms": [[1.0 / 256] * 256 for _ in range(3)]},
            dhash_vs_formal=3,
        )
        self.assertEqual(gate["status"], "style_locked")
        self.assertNotIn("too_close_to_formal", gate["issues"])
        self.assertEqual(gate["dhash_vs_formal"], 3)
if __name__ == "__main__":
    unittest.main()
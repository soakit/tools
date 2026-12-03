from __future__ import annotations

import re
import copy
import tempfile
import unittest
from pathlib import Path

from scripts import build_character_manifest as manifest_module

EXPECTED_DISPLAY_NAMES = {
    "徐阶",
    "严嵩",
    "杨继盛",
    "胡宗宪",
    "严世蕃",
    "张居正",
    "张经",
    "李天宠",
    "俞大猷",
    "徐渭",
    "汪直",
    "徐海",
    "王翠翘",
    "毛海峰",
    "王本固",
    "戚继光",
}

NEW_ROLE_FIRST_EPISODES = {
    "yu_dayou": 622,
    "xu_wei": 623,
    "wang_zhi": 624,
    "xu_weixue": 624,
    "xu_hai": 624,
    "xu_qianxue": 625,
    "wang_cuiqiao": 626,
    "luo_longwen": 626,
    "chen_dong": 626,
    "ma_ye": 626,
    "xu_hong": 628,
    "xia_zheng": 628,
    "mao_haifeng": 627,
    "wang_bengu": 629,
    "qi_jiguang": 630,
}


class CharacterManifestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bible = manifest_module.load_bible()

    def test_bible_covers_core_roles_and_stages(self) -> None:
        self.assertGreaterEqual(len(self.bible["roles"]), 100)
        rows = manifest_module.build_rows(self.bible)
        self.assertGreaterEqual(len(rows), len(self.bible["roles"]))
        self.assertEqual(len({row["name"] for row in rows}), len(rows))

    def test_bible_covers_the_609_882_batch(self) -> None:
        episodes = {role["first_episode"] for role in self.bible["roles"].values()}
        self.assertEqual(min(episodes), 609)
        self.assertEqual(max(episodes), 882)
        self.assertEqual(self.bible["batch"]["start_episode"], 609)
        self.assertEqual(self.bible["batch"]["end_episode"], 882)

    def test_bible_validation_uses_declared_batch_start(self) -> None:
        bible = copy.deepcopy(self.bible)
        bible["batch"]["start_episode"] = 1
        bible["roles"]["xia_yan"]["first_episode"] = 548

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for role in bible["roles"].values():
                reference = role["reference_file"]
                if reference:
                    source = manifest_module.ROOT / reference
                    target = root / reference
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(source.read_bytes())

            manifest_module.validate_bible(bible, root)

    def test_late_ming_arc_has_locked_character_anchors(self) -> None:
        expected_roles = {
            "hai_rui",
            "zhang_juzheng",
            "li_rusong",
            "yi_sun_sin",
            "nurhaci",
            "sun_chengzong",
            "yuan_chonghuan",
            "wei_zhongxian",
            "li_zicheng",
            "zhang_xianzhong",
            "sun_chuanting",
        }

        self.assertTrue(expected_roles.issubset(self.bible["roles"]))
        self.assertEqual(self.bible["roles"]["yuan_chonghuan"]["first_episode"], 822)
        self.assertEqual(self.bible["roles"]["wei_zhongxian"]["first_episode"], 827)
        self.assertEqual(self.bible["roles"]["li_zicheng"]["first_episode"], 865)

    def test_new_roles_have_locked_first_episodes(self) -> None:
        actual = {
            role_id: self.bible["roles"][role_id]["first_episode"]
            for role_id in NEW_ROLE_FIRST_EPISODES
        }
        self.assertEqual(actual, NEW_ROLE_FIRST_EPISODES)

    def test_new_roles_do_not_claim_unverified_portraits(self) -> None:
        for role_id in NEW_ROLE_FIRST_EPISODES:
            role = self.bible["roles"][role_id]
            self.assertNotEqual(role["reference_status"], "confirmed portrait")
            self.assertEqual(role["reference_file"], "")

    def test_anchor_roles_keep_reliable_historical_portraits(self) -> None:
        expected = {"xu_jie", "yan_song", "yang_jisheng", "hu_zongxian"}
        for role_id in expected:
            role = self.bible["roles"][role_id]
            self.assertEqual(role["reference_status"], "confirmed portrait")
            self.assertTrue(role["reference_file"])

    def test_all_character_stages_have_generated_head_images(self) -> None:
        report = manifest_module.build_report(
            self.bible, manifest_module.build_rows(self.bible)
        )
        self.assertEqual(report["missing_head_files"], [])

    def test_head_report_can_use_an_isolated_output_directory(self) -> None:
        rows = manifest_module.build_rows(self.bible)
        with tempfile.TemporaryDirectory() as directory:
            heads_dir = Path(directory)
            (heads_dir / f"{rows[0]['name']}.png").write_bytes(b"placeholder")

            report = manifest_module.build_report(
                self.bible, rows, heads_dir=heads_dir
            )

        self.assertEqual(report["rendered_head_count"], 1)
        self.assertIn(f"{rows[0]['name']}.png", report["rendered_head_files"])
        self.assertEqual(
            len(report["missing_head_files"]), report["expected_head_count"] - 1
        )

    def test_display_names_are_valid_chinese(self) -> None:
        names = {role["display_name"] for role in self.bible["roles"].values()}
        self.assertTrue(EXPECTED_DISPLAY_NAMES.issubset(names))
        self.assertFalse(any("\ufffd" in name for name in names))
        self.assertTrue(all(re.fullmatch(r"[\u4e00-\u9fff]+", name) for name in names))

    def test_yan_shifan_keeps_historical_blind_eye_anchor(self) -> None:
        role = self.bible["roles"]["yan_shifan"]
        self.assertIn("one blind clouded eye", role["identity_dna"])
        self.assertIn("short-necked", role["identity_dna"])

    def test_young_xu_jie_has_black_beard_not_white_beard(self) -> None:
        prompt = manifest_module.compose_head_prompt(self.bible, "xu_jie", "young")
        self.assertIn("black moustache", prompt)
        self.assertNotIn("white beard", prompt)

    def test_prompts_reject_identical_round_faces(self) -> None:
        prompt = manifest_module.compose_head_prompt(self.bible, "yang_jisheng", "prime")
        self.assertIn("adult caricature", prompt)
        self.assertIn("broad full oval", prompt)

    def test_portrait_prompts_lock_a_dark_cinnabar_background(self) -> None:
        row = manifest_module.build_rows(self.bible)[0]

        self.assertIn("flat very dark cinnabar ground", row["prompt"])
        self.assertIn("white background", row["negative_prompt"])
        self.assertIn("pale background", row["negative_prompt"])

    def test_problem_heads_keep_historical_costume_details(self) -> None:
        xu_hai = manifest_module.compose_head_prompt(self.bible, "xu_hai", "prime")
        luo_longwen = manifest_module.compose_head_prompt(
            self.bible, "luo_longwen", "prime"
        )

        self.assertIn("Buddhist monk robe", xu_hai)
        self.assertIn("crossed collar", xu_hai)
        self.assertIn("dark red lamellar armor", xu_hai)
        self.assertNotIn("beneath dark.", xu_hai)
        self.assertIn("Ming crossed-collar travelling robe", luo_longwen)
        self.assertNotIn("and discreet.", luo_longwen)

    def test_head_prompt_sections_do_not_end_with_dangling_fragments(self) -> None:
        dangling = {
            "a",
            "an",
            "and",
            "as",
            "at",
            "beneath",
            "by",
            "dark",
            "deep",
            "for",
            "from",
            "in",
            "of",
            "on",
            "or",
            "over",
            "plain",
            "the",
            "to",
            "under",
            "when",
            "with",
        }
        for row in manifest_module.build_rows(self.bible):
            for marker, next_marker in (
                ("Face: ", " Age:"),
                ("Age: ", " Costume:"),
                ("Costume: ", " Style:"),
            ):
                section = row["prompt"].split(marker, 1)[1].split(next_marker, 1)[0]
                last_word = section.rstrip(".!?").rsplit(" ", 1)[-1].lower()
                self.assertNotIn(last_word, dangling, f"{row['name']}: {section}")

    def test_every_portrait_prompt_fits_configured_model_limits(self) -> None:
        for row in manifest_module.build_rows(self.bible):
            self.assertLessEqual(len(row["prompt"]), 500, row["name"])
            self.assertLessEqual(len(row["negative_prompt"]), 200, row["name"])


if __name__ == "__main__":
    unittest.main()

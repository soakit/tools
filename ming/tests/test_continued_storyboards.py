from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

from scripts import build_continued_storyboards as module

EXPECTED_EPISODES = set(range(621, 631))
FIRST_NAMED_EPISODE = {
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
    "mao_haifeng": 627,
    "xia_zheng": 628,
    "xu_hong": 628,
    "wang_bengu": 629,
    "qi_jiguang": 630,
}


class ContinuedStoryboardTests(unittest.TestCase):
    def test_episode_registry_covers_621_630(self) -> None:
        self.assertEqual(set(module.EPISODES), EXPECTED_EPISODES)

    def test_grouping_covers_every_cue_without_overlap(self) -> None:
        srt = module.storyboard_paths(621)["srt"]
        cues = module.parse_srt(srt)
        rows = module.build_storyboard(621)
        self.assertEqual(rows[0]["start_sec"], 0.0)
        self.assertAlmostEqual(rows[-1]["end_sec"], cues[-1].end, places=3)
        for previous, current in zip(rows, rows[1:]):
            self.assertEqual(previous["end_sec"], current["start_sec"])
        joined = module._normalized(" ".join(row["note"] for row in rows))
        expected = module._normalized(" ".join(cue.text for cue in cues))
        self.assertEqual(joined, expected)
        self.assertTrue(all(14 <= row["duration"] <= 31 for row in rows))

    def test_each_episode_uses_unique_board_assets(self) -> None:
        for episode in EXPECTED_EPISODES:
            rows = module.build_storyboard(episode)
            assets = [row["asset"] for row in rows]
            self.assertEqual(len(assets), len(set(assets)))
            self.assertTrue(all(asset.startswith(f"{episode}_board_") for asset in assets))

    def test_all_board_durations_stay_near_the_15_to_30_second_target(self) -> None:
        for episode in EXPECTED_EPISODES:
            for row in module.build_storyboard(episode):
                self.assertGreaterEqual(row["duration"], 14.5, row["asset"])
                self.assertLessEqual(row["duration"], 31.1, row["asset"])

    def test_jiajing_era_year_is_not_mistaken_for_the_emperor(self) -> None:
        self.assertNotIn("jiajing", module.roles_for_text("嘉靖三十四年五月"))
        self.assertIn("jiajing", module.roles_for_text("嘉靖生气，当即下旨"))

    def test_character_name_does_not_trigger_coast_scene(self) -> None:
        self.assertEqual(module.scene_for_text("徐海与陈东商议"), "interior")

    def test_official_troops_do_not_trigger_palace_scene(self) -> None:
        self.assertEqual(module.scene_for_text("官兵追到城门口"), "field")

    def test_generic_official_word_does_not_trigger_palace_scene(self) -> None:
        self.assertEqual(module.scene_for_text("他说起官职变迁"), "interior")

    def test_named_roles_keep_the_first_episode_in_the_bible(self) -> None:
        bible = module.load_character_bible()
        actual = {}
        for episode in sorted(EXPECTED_EPISODES):
            for row in module.build_storyboard(episode):
                for role_id in module.roles_for_text(row["note"]):
                    actual.setdefault(role_id, episode)
        for role_id, episode in FIRST_NAMED_EPISODE.items():
            self.assertEqual(actual.get(role_id), episode, role_id)
            self.assertEqual(bible["roles"][role_id]["first_episode"], episode)

    def test_generated_storyboards_exist_and_have_exact_header(self) -> None:
        for episode in EXPECTED_EPISODES:
            path = module.storyboard_output_path(episode)
            self.assertTrue(path.is_file(), path)
            with path.open(encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                self.assertEqual(
                    reader.fieldnames,
                    ["start_sec", "end_sec", "asset", "scene", "note"],
                )

    def test_generated_storyboards_match_current_scene_classification(self) -> None:
        for episode in EXPECTED_EPISODES:
            generated = module.read_storyboard(module.storyboard_output_path(episode))
            expected = module.build_storyboard(episode)
            self.assertEqual(
                [(row["asset"], row["scene"]) for row in generated],
                [(row["asset"], row["scene"]) for row in expected],
            )

    def test_image_manifest_prompts_fit_model_limits(self) -> None:
        rows = module.build_image_manifest()
        self.assertGreaterEqual(len(rows), 170)
        for row in rows:
            self.assertLessEqual(len(row["prompt"]), 500, row["name"])
            self.assertLessEqual(len(row["negative_prompt"]), 200, row["name"])

    def test_writer_is_stable_and_round_trips(self) -> None:
        rows = module.build_storyboard(621)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "storyboard.csv"
            module.write_storyboard(path, rows)
            loaded = module.read_storyboard(path)
        self.assertEqual(len(loaded), len(rows))
        self.assertEqual(loaded[0]["asset"], rows[0]["asset"])
        self.assertEqual(loaded[-1]["end_sec"], rows[-1]["end_sec"])

    def test_contact_sheet_selects_distinct_scenes_per_episode(self) -> None:
        selected = module.select_storyboard_contact_rows(EXPECTED_EPISODES, 2)
        self.assertEqual(len(selected), len(EXPECTED_EPISODES) * 2)
        for episode in EXPECTED_EPISODES:
            rows = [row for row in selected if row["episode"] == episode]
            self.assertEqual(len(rows), 2)
            self.assertEqual(len({row["scene"] for row in rows}), 2)

if __name__ == "__main__":
    unittest.main()

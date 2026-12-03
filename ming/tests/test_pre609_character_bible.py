from __future__ import annotations

import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import build_pre609_character_bible as bible_module


class Pre609CharacterBibleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bible = bible_module.build_bible()

    def test_bible_has_broad_coverage_of_all_five_historical_arcs(self) -> None:
        self.assertGreaterEqual(len(self.bible["roles"]), 110)
        first_episodes = {
            role["first_episode"] for role in self.bible["roles"].values()
        }
        for start, end in bible_module.BATCH_RANGES:
            self.assertTrue(
                any(start <= episode <= end for episode in first_episodes),
                f"no role starts in {start}-{end}",
            )

    def test_batch_and_role_episodes_stay_inside_one_to_608(self) -> None:
        self.assertEqual(self.bible["batch"]["start_episode"], 1)
        self.assertEqual(self.bible["batch"]["end_episode"], 608)
        for role_id, role in self.bible["roles"].items():
            self.assertGreaterEqual(role["first_episode"], 1, role_id)
            self.assertLessEqual(role["first_episode"], 608, role_id)

    def test_role_ids_display_names_and_stages_are_unique_and_valid(self) -> None:
        names = [role["display_name"] for role in self.bible["roles"].values()]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(
            all(re.fullmatch(r"[\u4e00-\u9fff]+", name) for name in names)
        )
        for role_id, role in self.bible["roles"].items():
            self.assertTrue(role["stages"], role_id)
            self.assertTrue(all(stage["prompt"] for stage in role["stages"].values()))

    def test_expected_arc_anchors_are_present(self) -> None:
        expected = {
            "zhu_yuanzhang",
            "chen_youliang",
            "zhang_shicheng",
            "zhu_di",
            "zhu_yunwen",
            "zheng_he",
            "zhu_qizhen",
            "yu_qian",
            "wang_zhen",
            "zhu_houzhao",
            "wang_shouren",
            "liu_jin",
            "zhu_houcong",
            "zhang_cong",
            "xia_yan",
        }
        self.assertTrue(expected.issubset(self.bible["roles"]))

    def test_first_episode_uses_earliest_alias_occurrence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "第003集.srt").write_text(
                "1\n00:00:00,000 --> 00:00:01,000\n朱元璋\n",
                encoding="utf-8",
            )
            (root / "第010集.srt").write_text(
                "1\n00:00:00,000 --> 00:00:01,000\n朱重八\n",
                encoding="utf-8",
            )

            episode = bible_module.discover_first_episode(
                root, ("朱元璋", "朱重八"), fallback=20
            )

        self.assertEqual(episode, 3)

    def test_first_episode_falls_back_when_no_alias_is_found(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "第003集.srt").write_text(
                "1\n00:00:00,000 --> 00:00:01,000\n某位大臣\n",
                encoding="utf-8",
            )

            episode = bible_module.discover_first_episode(
                root, ("不存在的人",), fallback=42
            )

        self.assertEqual(episode, 42)

    def test_script_runs_directly_from_the_project_root(self) -> None:
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [
                sys.executable,
                str(root / "scripts" / "build_pre609_character_bible.py"),
                "--help",
            ],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("1-608", result.stdout)

    def test_alias_discovery_does_not_cross_historical_arcs(self) -> None:
        test_role = bible_module.role_spec(
            "检测角色",
            100,
            "long face",
            "blue robe",
            "test role",
            bible_module.stage("壮年", "mid 30s", "mid 30s, calm gaze"),
            aliases=("检测别名",),
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "第010集.srt").write_text(
                "1\n00:00:00,000 --> 00:00:01,000\n检测别名\n",
                encoding="utf-8",
            )
            (root / "第120集.srt").write_text(
                "1\n00:00:00,000 --> 00:00:01,000\n检测别名\n",
                encoding="utf-8",
            )
            with mock.patch.dict(
                bible_module.ROLE_SPECS, {"test_role": test_role}, clear=True
            ):
                bible = bible_module.build_bible(srt_dir=root)

        self.assertEqual(bible["roles"]["test_role"]["first_episode"], 120)


if __name__ == "__main__":
    unittest.main()

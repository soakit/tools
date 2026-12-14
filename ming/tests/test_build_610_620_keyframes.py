from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from scripts import build_610_620_keyframes as module


def write_storyboard(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=("start_sec", "end_sec", "asset", "scene", "note"),
        )
        writer.writeheader()
        writer.writerows(rows)


def write_png(path: Path, *, color: tuple[int, int, int], size=(1920, 1080)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", size, color)
    draw = ImageDraw.Draw(image)
    draw.rectangle((200, 200, 1700, 800), fill=(235, 225, 200))
    draw.ellipse((750, 330, 1170, 750), fill=(80, 100, 120))
    noise = Image.effect_noise(size, 28).convert("RGB")
    image = Image.blend(image, noise, 0.22)
    noise.close()
    image.save(path)
    image.close()


class Build610620KeyframesTests(unittest.TestCase):
    def test_parse_srt_and_attach_notes_to_storyboard_rows(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            srt = root / "episode.srt"
            srt.write_text(
                "1\n00:00:00,000 --> 00:00:04,000\n第一句话。\n\n"
                "2\n00:00:04,000 --> 00:00:08,000\n第二句话。\n",
                encoding="utf-8",
            )
            storyboard = root / "board.csv"
            write_storyboard(
                storyboard,
                [
                    {
                        "start_sec": "0",
                        "end_sec": "4",
                        "asset": "a.jpg",
                        "scene": "palace",
                        "note": "",
                    },
                    {
                        "start_sec": "4",
                        "end_sec": "8",
                        "asset": "b.jpg",
                        "scene": "interior",
                        "note": "",
                    },
                ],
            )
            rows = module.load_storyboard(storyboard, srt)
            self.assertEqual([row.note for row in rows], ["第一句话。", "第二句话。"])

    def test_normalize_timeline_fills_storyboard_gaps(self) -> None:
        rows = [
            module.StoryboardRow(1, 0.0, 5.0, "a", "palace", ""),
            module.StoryboardRow(2, 5.5, 9.0, "b", "interior", ""),
        ]
        timing = module.normalize_timeline(rows)
        self.assertEqual(timing[1]["start_sec"], 5.0)
        self.assertEqual(timing[1]["duration_sec"], 4.0)
        self.assertAlmostEqual(timing[-1]["end_sec"], 9.0)

    def test_cast_inference_uses_names_and_episode_context(self) -> None:
        cast = module.infer_cast(
            "徐阶和二十年前的张璁对峙，徐阶差点死在牢里。",
            611,
            3,
        )
        by_role = {member["role_id"]: member for member in cast}
        self.assertEqual(by_role["xu_jie"]["stage_id"], "young")
        self.assertIn("zhang_cong", by_role)

        cast = module.infer_cast("他一个人去营中劝退哗变士兵。", 620, 10)
        self.assertEqual(cast[0]["role_id"], "hu_zongxian")

    def test_shen_lian_changes_to_exile_stage(self) -> None:
        self.assertEqual(module.stage_for("shen_lian", 615, 20), "prime")
        self.assertEqual(module.stage_for("shen_lian", 615, 21), "exile")

    def test_graphic_prison_scenes_use_non_gory_description(self) -> None:
        description = module.content_safe_description(
            618,
            7,
            "他拿着碎碗片刮腿上的腐肉，血肉模糊。",
        )
        self.assertIn("布带", description)
        self.assertNotIn("碎陶", description)
        self.assertNotIn("腐肉", description)
        self.assertNotIn("血肉", description)

    def test_era_year_does_not_add_jiajing_as_visible_character(self) -> None:
        cast = module.infer_cast("嘉靖三十三年，胡宗宪到达浙江。", 620, 3)
        self.assertEqual([member["role_id"] for member in cast], ["hu_zongxian"])

    def test_title_is_deterministic_and_safe(self) -> None:
        title = module.derive_title(
            "书接上回。杨继盛上疏死劾严嵩，被处以廷杖一百。",
            "interior",
            1,
        )
        self.assertTrue(title)
        self.assertLessEqual(len(title), 10)
        self.assertNotIn("/", title)
        self.assertEqual(
            module.safe_output_name("11_徐阶还在藏着、掖着"),
            "11_徐阶还在藏着_掖着",
        )

    def test_reference_bundle_uses_head_and_figure_for_close_scene(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            head = root / "head.png"
            figure = root / "figure.png"
            write_png(head, color=(40, 40, 40), size=(1792, 1024))
            write_png(figure, color=(50, 50, 50), size=(736, 1312))
            asset = module.CharacterAssets(
                role_id="yang_jisheng",
                stage_id="prime",
                display_name="杨继盛",
                head=head,
                figure=figure,
                source="test",
                head_sha256=module.sha256_file(head),
                figure_sha256=module.sha256_file(figure),
            )
            paths, labels, kinds = module.reference_bundle(
                [
                    {
                        "role_id": "yang_jisheng",
                        "stage_id": "prime",
                        "screen_order": 1,
                        "prominence": "lead",
                    }
                ],
                {("yang_jisheng", "prime"): asset},
            )
            self.assertEqual(paths, [head, figure])
            self.assertEqual(kinds["yang_jisheng"], "head+full")
            self.assertEqual(len(labels), 2)

    def test_analyze_image_audits_size_and_hash(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "frame.png"
            write_png(path, color=(25, 25, 25))
            record = module.analyze_image(path)
            self.assertEqual(record["width"], 1920)
            self.assertEqual(record["height"], 1080)
            self.assertEqual(record["status"], "generated_ok")
            self.assertEqual(record["sha256"], module.sha256_file(path))

    def test_plan_writes_contiguous_shots_and_reference_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "repo"
            portrait = root / "portrait"
            storyboards = repo / "storyboards"
            write_storyboard(
                storyboards / "第610集_v2.csv",
                [
                    {
                        "start_sec": "0",
                        "end_sec": "5",
                        "asset": "a.jpg",
                        "scene": "palace",
                        "note": "",
                    },
                    {
                        "start_sec": "5.5",
                        "end_sec": "10",
                        "asset": "b.jpg",
                        "scene": "interior",
                        "note": "",
                    },
                ],
            )
            (repo / "subtitles").mkdir(parents=True)
            (repo / "subtitles" / "第610集.srt").write_text(
                "1\n00:00:00,000 --> 00:00:05,000\n夏言走进大殿。\n\n"
                "2\n00:00:05,000 --> 00:00:10,000\n严嵩低头不语。\n",
                encoding="utf-8",
            )
            heads = portrait / "assets" / "character_heads"
            figures = portrait / "assets" / "character_figures_v1"
            for name in (
                "xia_yan_elder",
                "yan_song_elder",
                "yan_shifan_prime",
                "lu_bing_prime",
                "chou_luan_prime",
                "jiajing_prime",
            ):
                write_png(heads / f"{name}.png", color=(30, 30, 30), size=(1792, 1024))
                write_png(figures / f"{name}.png", color=(45, 45, 45), size=(736, 1312))
            (repo / "muse_briefs").mkdir()
            (repo / "muse_briefs" / "第610集_夏言弃市.md").write_text("x", encoding="utf-8")
            output = repo / "productions" / "610_keyframes_v5"
            result = module.build_episode(
                episode=610,
                repo_root=repo,
                portrait_root=portrait,
                productions_root=repo / "productions",
                finalized={},
            )
            shots = module.read_csv(output / "shots.csv")
            self.assertEqual(result["scene_count"], 2)
            self.assertEqual(float(shots[1]["start_sec"]), float(shots[0]["end_sec"]))
            reference_manifest = json.loads(
                (output / "references" / "reference_manifest.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(len(reference_manifest["requirements"]), 6)


if __name__ == "__main__":
    unittest.main()

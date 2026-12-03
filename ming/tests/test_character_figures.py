from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

from scripts import build_character_figures as figure_module
from scripts import generate_images as image_module
from scripts.build_character_manifest import load_bible


def png_bytes(size: tuple[int, int], shade: int) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", size, (shade, shade, shade)).save(output, format="PNG")
    return output.getvalue()


def patterned_png_bytes(
    size: tuple[int, int] = (512, 910),
    *,
    background: int = 160,
    offset: int = 0,
    body_color: tuple[int, int, int] = (45, 62, 90),
) -> bytes:
    output = io.BytesIO()
    image = Image.new("RGB", size, (background, background - 2, background - 8))
    draw = ImageDraw.Draw(image)
    center = size[0] // 2 + offset
    draw.ellipse(
        (center - 42, 70, center + 42, 170),
        fill=(205, 170, 145),
        outline=(25, 25, 25),
        width=5,
    )
    draw.polygon(
        [
            (center - 90, 875),
            (center - 55, 205),
            (center + 55, 205),
            (center + 90, 875),
        ],
        fill=body_color,
        outline=(20, 20, 20),
    )
    image.save(output, format="PNG")
    return output.getvalue()


class CharacterFigureManifestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bible = load_bible()

    def test_figure_prompts_do_not_end_sections_with_dangling_clauses(self) -> None:
        hu = figure_module.compose_figure_prompt(
            self.bible, "hu_zongxian", "prime"
        )
        wang = figure_module.compose_figure_prompt(
            self.bible, "wang_cuiqiao", "prime"
        )
        qi = figure_module.compose_figure_prompt(
            self.bible, "qi_jiguang", "prime"
        )

        self.assertNotIn("official or.", hu)
        self.assertNotIn("belt when.", hu)
        self.assertNotIn("narrow embroidered.", wang)
        self.assertNotIn("refined.", wang)
        self.assertNotIn("and a dark.", wang)
        self.assertNotIn("commander's.", qi)
        self.assertIn("armor", qi)
        self.assertIn("robe", wang)

    def test_report_rejects_non_portrait_and_duplicate_figures(self) -> None:
        rows = figure_module.build_rows(self.bible)
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory)
            for index, row in enumerate(rows):
                size = (960, 540) if index == 0 else (512, 910)
                (output_dir / f"{row['name']}.png").write_bytes(
                    png_bytes(size, index + 1)
                )
            duplicate = (output_dir / f"{rows[1]['name']}.png").read_bytes()
            (output_dir / f"{rows[2]['name']}.png").write_bytes(duplicate)

            report = figure_module.build_report(self.bible, rows, output_dir)

            self.assertFalse(report["ready"])
            self.assertEqual(report["invalid_files"][0]["name"], rows[0]["name"])
            self.assertEqual(
                {item["name"] for item in report["duplicate_files"]},
                {rows[1]["name"], rows[2]["name"]},
            )

    def test_report_detects_near_duplicate_silhouettes(self) -> None:
        rows = [{"name": "first"}, {"name": "second"}]
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory)
            (output_dir / "first.png").write_bytes(
                patterned_png_bytes(offset=-2)
            )
            (output_dir / "second.png").write_bytes(
                patterned_png_bytes(offset=2)
            )

            report = figure_module.build_report(self.bible, rows, output_dir)

            self.assertEqual(report["duplicate_files"], [])
            self.assertEqual(len(report["near_duplicate_pairs"]), 1)
            self.assertFalse(report["ready"])

    def test_report_distinguishes_same_silhouette_by_color(self) -> None:
        rows = [{"name": "blue"}, {"name": "red"}]
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory)
            (output_dir / "blue.png").write_bytes(
                patterned_png_bytes(body_color=(40, 70, 150))
            )
            (output_dir / "red.png").write_bytes(
                patterned_png_bytes(body_color=(170, 45, 35))
            )

            report = figure_module.build_report(self.bible, rows, output_dir)

            self.assertEqual(report["duplicate_files"], [])
            self.assertEqual(report["near_duplicate_pairs"], [])
            self.assertTrue(report["ready"])

    def test_report_flags_white_and_inconsistent_backgrounds(self) -> None:
        rows = [{"name": "grey_one"}, {"name": "grey_two"}, {"name": "white"}]
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory)
            (output_dir / "grey_one.png").write_bytes(
                patterned_png_bytes(background=158, offset=-3)
            )
            (output_dir / "grey_two.png").write_bytes(
                patterned_png_bytes(background=162, offset=3)
            )
            (output_dir / "white.png").write_bytes(
                patterned_png_bytes(background=254, offset=0)
            )

            report = figure_module.build_report(self.bible, rows, output_dir)

            self.assertEqual(
                [item["name"] for item in report["background_outliers"]],
                ["white"],
            )
            self.assertIn(
                "near_white_background",
                report["background_outliers"][0]["reasons"],
            )
            self.assertFalse(report["ready"])

    def test_report_accepts_neutral_grey_range_used_by_609_620_assets(self) -> None:
        rows = [{"name": "dark_grey"}, {"name": "light_grey"}]
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory)
            (output_dir / "dark_grey.png").write_bytes(
                patterned_png_bytes(background=132, offset=-4)
            )
            (output_dir / "light_grey.png").write_bytes(
                patterned_png_bytes(background=214, offset=4)
            )

            report = figure_module.build_report(self.bible, rows, output_dir)

        self.assertEqual(report["background_outliers"], [])
        self.assertTrue(report["ready"])

    def test_contact_sheet_renders_every_figure_tile(self) -> None:
        rows = [
            {"name": f"figure_{index}"}
            for index in range(4)
        ]
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory)
            for index, row in enumerate(rows):
                (output_dir / f"{row['name']}.png").write_bytes(
                    png_bytes((90, 160), index + 1)
                )
            output = output_dir / "contact.jpg"

            figure_module.build_contact_sheet(
                rows,
                output_dir,
                output,
                columns=3,
                thumb_width=120,
                gap=8,
                label_height=24,
            )

            with Image.open(output) as image:
                self.assertEqual(image.format, "JPEG")
                self.assertEqual(image.size, (376, 482))

    def test_script_runs_directly_from_the_project_root(self) -> None:
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [
                sys.executable,
                str(root / "scripts" / "build_character_figures.py"),
                "--help",
            ],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("full-body", result.stdout)

    def test_cli_writes_full_sample_and_report_artifacts(self) -> None:
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory)
            full_manifest = output_dir / "figures.csv"
            sample_manifest = output_dir / "figures_samples.csv"
            report_path = output_dir / "figures_report.json"

            exit_code = figure_module.main(
                [
                    "--bible",
                    str(root / "character_refs" / "_character_bible.json"),
                    "--output",
                    str(full_manifest),
                    "--sample-output",
                    str(sample_manifest),
                    "--report",
                    str(report_path),
                    "--output-dir",
                    str(output_dir / "figures"),
                ]
            )

            self.assertEqual(exit_code, 0)
            expected_count = len(figure_module.build_rows(self.bible))
            self.assertEqual(
                len(image_module.load_tasks(full_manifest, output_dir / "figures")),
                expected_count,
            )
            self.assertEqual(
                len(image_module.load_tasks(sample_manifest, output_dir / "figures")),
                3,
            )
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(
                report["missing_files"],
                [f"{row['name']}.png" for row in figure_module.build_rows(self.bible)],
            )

    def test_ready_report_builds_episode_contact_sheets(self) -> None:
        root = Path(__file__).resolve().parents[1]
        captured: list[tuple[list[dict[str, str]], Path]] = []
        original_build_report = figure_module.build_report

        def ready_report(*args: object, **kwargs: object) -> dict[str, object]:
            return {**original_build_report(*args, **kwargs), "ready": True}

        def record_contact(
            rows: list[dict[str, str]], output_dir: Path, output: Path, **kwargs: object
        ) -> Path:
            captured.append((rows, output))
            return output

        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory)
            with mock.patch.object(
                figure_module, "build_report", side_effect=ready_report
            ), mock.patch.object(
                figure_module, "build_contact_sheet", side_effect=record_contact
            ):
                exit_code = figure_module.main(
                    [
                        "--bible",
                        str(root / "character_refs" / "_character_bible.json"),
                        "--output",
                        str(output_dir / "figures.csv"),
                        "--sample-output",
                        str(output_dir / "figures_samples.csv"),
                        "--report",
                        str(output_dir / "figures_report.json"),
                        "--output-dir",
                        str(output_dir / "figures"),
                    ]
                )

        self.assertEqual(exit_code, 0)
        self.assertEqual(
            [path.name for _, path in captured],
            [
                "_character_figures_v1_contact.jpg",
                "_character_figures_v1_609_620_contact.jpg",
                "_character_figures_v1_621_630_contact.jpg",
                "_character_figures_v1_631_700_contact.jpg",
                "_character_figures_v1_701_750_contact.jpg",
                "_character_figures_v1_751_810_contact.jpg",
                "_character_figures_v1_811_882_contact.jpg",
            ],
        )
        for (rows, _), (start, end) in zip(
            captured[3:],
            [(631, 700), (701, 750), (751, 810), (811, 882)],
        ):
            expected = figure_module.select_episode_rows(
                self.bible, figure_module.build_rows(self.bible), start, end
            )
            self.assertEqual(rows, expected)

    def test_ready_report_accepts_custom_contact_ranges(self) -> None:
        root = Path(__file__).resolve().parents[1]
        captured: list[tuple[list[dict[str, str]], Path]] = []
        original_build_report = figure_module.build_report

        def ready_report(*args: object, **kwargs: object) -> dict[str, object]:
            return {**original_build_report(*args, **kwargs), "ready": True}

        def record_contact(
            rows: list[dict[str, str]], output_dir: Path, output: Path, **kwargs: object
        ) -> Path:
            captured.append((rows, output))
            return output

        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory)
            custom_contact = output_dir / "custom-contact.jpg"
            full_contact = output_dir / "full-contact.jpg"
            with mock.patch.object(
                figure_module, "build_report", side_effect=ready_report
            ), mock.patch.object(
                figure_module, "build_contact_sheet", side_effect=record_contact
            ):
                exit_code = figure_module.main(
                    [
                        "--bible",
                        str(root / "character_refs" / "_character_bible.json"),
                        "--output",
                        str(output_dir / "figures.csv"),
                        "--sample-output",
                        str(output_dir / "figures_samples.csv"),
                        "--report",
                        str(output_dir / "figures_report.json"),
                        "--output-dir",
                        str(output_dir / "figures"),
                        "--contact-sheet",
                        str(full_contact),
                        "--contact-range",
                        f"609-620:{custom_contact}",
                    ]
                )

        self.assertEqual(exit_code, 0)
        self.assertEqual(
            [path for _, path in captured], [full_contact, custom_contact]
        )

    def test_figure_manifest_is_accepted_by_generation_pipeline(self) -> None:
        rows = figure_module.build_rows(self.bible)
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "figures.csv"
            figure_module.write_manifest(rows, manifest)

            tasks = image_module.load_tasks(manifest, Path(directory) / "figures")
            expected_count = len(rows)

            self.assertEqual(len(tasks), expected_count)
            self.assertEqual(tasks[0].size, "9*16")
            self.assertEqual(tasks[0].output.name, "xu_jie_young.png")

    def test_sample_rows_cover_anchor_woman_and_armor(self) -> None:
        rows = figure_module.build_rows(self.bible)

        sample = figure_module.select_sample_rows(rows)

        self.assertEqual(
            [row["name"] for row in sample],
            [
                "hu_zongxian_prime",
                "wang_cuiqiao_prime",
                "qi_jiguang_prime",
            ],
        )

    def test_sample_rows_accept_a_custom_batch(self) -> None:
        bible = figure_module.load_bible(
            Path("character_refs/_character_bible_1_608.json")
        )
        rows = figure_module.build_rows(bible)

        sample = figure_module.select_sample_rows(
            rows,
            [
                "zhu_yuanzhang_emperor",
                "zhu_di_prince",
                "wang_shouren_general",
            ],
        )

        self.assertEqual(
            [row["name"] for row in sample],
            [
                "zhu_yuanzhang_emperor",
                "zhu_di_prince",
                "wang_shouren_general",
            ],
        )

    def test_episode_selection_handles_stage_ids_with_underscores(self) -> None:
        bible = figure_module.load_bible(
            Path("character_refs/_character_bible_1_608.json")
        )
        rows = figure_module.build_rows(bible)

        selected = figure_module.select_episode_rows(bible, rows, 191, 338)

        self.assertIn(
            "zhu_qizhen_young_emperor",
            {row["name"] for row in selected},
        )

    def test_every_role_stage_has_a_vertical_full_body_figure(self) -> None:
        rows = figure_module.build_rows(self.bible)

        self.assertGreaterEqual(len(rows), 100)
        self.assertEqual(len({row["name"] for row in rows}), len(rows))
        self.assertTrue(all(row["size"] == "9*16" for row in rows))

    def test_figure_prompt_locks_full_body_composition_and_identity(self) -> None:
        prompt = figure_module.compose_figure_prompt(
            self.bible, "hu_zongxian", "prime"
        )

        self.assertIn("full-body", prompt)
        self.assertIn("head-to-boots", prompt)
        self.assertIn("feet visible", prompt)
        self.assertIn("one person", prompt)
        self.assertIn("no scene geometry", prompt)
        self.assertIn("white bg", figure_module.FIGURE_NEGATIVE)
        self.assertIn("narrow vertical face", prompt)
        self.assertIn("black Ming gauze cap", prompt)
        self.assertIn("early 40s", prompt)
        self.assertNotIn("bust portrait", prompt)
        self.assertNotIn("dark cinnabar ground", prompt)
        self.assertLessEqual(len(prompt), 500)

    def test_figure_prompt_reuses_the_609_620_style_contract(self) -> None:
        prompt = figure_module.compose_figure_prompt(
            self.bible, "hu_zongxian", "prime"
        )

        self.assertTrue(
            prompt.startswith("Ming historical full-body 2D figure: Hu Zongxian.")
        )
        self.assertIn("Face:", prompt)
        self.assertIn("Age:", prompt)
        self.assertIn("Wear:", prompt)
        self.assertIn(
            "one person, front 3/4, head-to-boots, feet visible.",
            prompt,
        )
        self.assertIn("Ink-cel flat-gouache caricature.", prompt)
        self.assertIn(
            "Flat neutral grey background; no scene geometry, no text.",
            prompt,
        )
        self.assertNotIn("381-inspired", prompt)

    def test_problem_figures_lock_historical_collars_and_backgrounds(self) -> None:
        luo = figure_module.compose_figure_prompt(
            self.bible, "luo_longwen", "prime"
        )
        xu_hai = figure_module.compose_figure_prompt(
            self.bible, "xu_hai", "prime"
        )

        self.assertIn("Ming crossed-collar", luo)
        self.assertIn("Flat neutral grey background", luo)
        self.assertIn("Buddhist monk robe", xu_hai)
        self.assertIn("crossed collar", xu_hai)
        self.assertIn("lamellar armor", xu_hai)
        self.assertIn("white bg", figure_module.FIGURE_NEGATIVE)


if __name__ == "__main__":
    unittest.main()

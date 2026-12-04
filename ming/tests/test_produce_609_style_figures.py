from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from scripts import produce_609_style_figures as module


def write_manifest(path: Path, rows: list[dict[str, str]]) -> None:
    fieldnames = list(rows[0]) if rows else [
        "name",
        "prompt",
        "size",
        "negative_prompt",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def figure_bytes(
    path: Path,
    *,
    size: tuple[int, int] = (768, 1344),
    background: tuple[int, int, int] = (150, 149, 144),
) -> None:
    image = Image.new("RGB", size, background)
    draw = ImageDraw.Draw(image)
    width, height = size
    draw.ellipse(
        (
            round(width * 0.40),
            round(height * 0.08),
            round(width * 0.60),
            round(height * 0.24),
        ),
        fill=(198, 154, 122),
    )
    draw.polygon(
        (
            (round(width * 0.34), round(height * 0.88)),
            (round(width * 0.39), round(height * 0.23)),
            (round(width * 0.61), round(height * 0.23)),
            (round(width * 0.66), round(height * 0.88)),
        ),
        fill=(48, 78, 104),
    )
    image.save(path)
    image.close()


class CandidatePlanTests(unittest.TestCase):
    def test_plan_preserves_609_prompt_and_uses_stage_head_reference(self) -> None:
        rows = [
            {
                "name": "zhu_yuanzhang_monk",
                "prompt": (
                    "Ming full-body 2D figure: Zhu Yuanzhang. Face: test. "
                    "Age: test. Wear: test. one person, front 3/4, "
                    "head-to-boots, feet visible. Ink-cel flat-gouache "
                    "caricature. Flat neutral grey background; no scene "
                    "geometry, no text."
                ),
                "size": "9*16",
                "negative_prompt": "white bg, extra people",
            }
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            heads = root / "heads"
            heads.mkdir()
            (heads / "zhu_yuanzhang_monk.png").write_bytes(b"head")

            planned = module.build_candidate_rows(
                rows,
                heads,
                candidate_count=2,
                include_names={"zhu_yuanzhang_monk"},
            )

        self.assertEqual(len(planned), 2)
        self.assertEqual(
            [row["name"] for row in planned],
            [
                "001_zhu_yuanzhang_monk__c01",
                "001_zhu_yuanzhang_monk__c02",
            ],
        )
        for row in planned:
            self.assertEqual(row["base_name"], "zhu_yuanzhang_monk")
            self.assertEqual(row["prompt"], rows[0]["prompt"])
            self.assertEqual(row["negative_prompt"], rows[0]["negative_prompt"])
            self.assertEqual(row["size"], "9*16")
            self.assertEqual(
                Path(row["ref_image"]),
                (heads / "zhu_yuanzhang_monk.png").resolve(),
            )

    def test_plan_excludes_existing_609_stage_reuse_names(self) -> None:
        rows = [
            {
                "name": name,
                "prompt": "prompt",
                "size": "9*16",
                "negative_prompt": "",
            }
            for name in ("reuse_prime", "new_prime")
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            heads = root / "heads"
            heads.mkdir()
            for name in ("reuse_prime", "new_prime"):
                (heads / f"{name}.png").write_bytes(b"head")

            planned = module.build_candidate_rows(
                rows,
                heads,
                candidate_count=1,
                exclude_names={"reuse_prime"},
            )

        self.assertEqual([row["base_name"] for row in planned], ["new_prime"])

    def test_plan_can_request_high_resolution_source_canvas(self) -> None:
        rows = [
            {
                "name": "new_prime",
                "prompt": "prompt",
                "size": "9*16",
                "negative_prompt": "",
            }
        ]
        with tempfile.TemporaryDirectory() as directory:
            heads = Path(directory)
            (heads / "new_prime.png").write_bytes(b"head")

            planned = module.build_candidate_rows(
                rows,
                heads,
                candidate_count=1,
                request_size="2160*3840",
            )

        self.assertEqual(planned[0]["size"], "2160*3840")

    def test_partition_plan_keeps_each_base_in_one_agent(self) -> None:
        rows = [
            {
                "name": f"{index:03d}_role_{index}__c{cohort:02d}",
                "base_name": f"role_{index}",
                "variant": f"c{cohort:02d}",
                "prompt": f"prompt {index}",
                "size": "9*16",
                "negative_prompt": "",
                "ref_image": f"head_{index}.png",
            }
            for index in range(1, 6)
            for cohort in (1, 2)
        ]

        partitions = module.partition_candidate_rows(rows, 2)

        self.assertEqual(len(partitions), 2)
        flattened = [row for part in partitions for row in part]
        self.assertCountEqual(flattened, rows)
        bases = [
            {row["base_name"] for row in part}
            for part in partitions
        ]
        self.assertFalse(bases[0] & bases[1])

    def test_retry_report_resolves_only_unselected_bases(self) -> None:
        names = module.retry_base_names(
            {
                "unselected_bases": ["wan_guifei_prime", "xu_da_prime"],
                "selected": {"zhu_yuanzhang_monk": {"candidate": "ok"}},
            }
        )

        self.assertEqual(names, ["wan_guifei_prime", "xu_da_prime"])


class FigureNormalizationTests(unittest.TestCase):
    def test_normalize_is_exact_609_canvas_rgba(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.png"
            output = root / "normalized.png"
            figure_bytes(source)

            metadata = module.normalize_figure_image(source, output)

            with Image.open(output) as image:
                self.assertEqual(image.size, (736, 1312))
                self.assertEqual(image.mode, "RGBA")
                self.assertEqual(image.getpixel((0, 0))[:3], (150, 149, 144))
        self.assertEqual(metadata["source_size"], [768, 1344])
        self.assertEqual(metadata["target_size"], [736, 1312])

    def test_normalize_adds_safe_margins_without_cropping_the_body(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.png"
            output = root / "normalized.png"
            image = Image.new("RGB", (768, 1344), (150, 149, 144))
            draw = ImageDraw.Draw(image)
            draw.rectangle((260, 0, 500, 1343), fill=(48, 78, 104))
            image.save(source)
            image.close()

            metadata = module.normalize_figure_image(source, output)
            metrics = module.figure_metrics(output)

        self.assertTrue(metrics["accepted"], metrics["issues"])
        self.assertGreaterEqual(metrics["top_margin"], 4)
        self.assertGreaterEqual(metrics["bottom_margin"], 4)
        self.assertGreaterEqual(metrics["subject_height_ratio"], 0.88)
        self.assertEqual(metadata["content_scale"], 0.92)

    def test_metrics_reject_white_background(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            image_path = Path(directory) / "white.png"
            image = Image.new("RGBA", (736, 1312), (255, 255, 255, 255))
            image.save(image_path)
            image.close()

            metrics = module.figure_metrics(image_path)

        self.assertIn("near_white_background", metrics["issues"])
        self.assertFalse(metrics["accepted"])

    def test_metrics_reject_subject_touching_bottom_edge(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            image_path = Path(directory) / "cropped.png"
            image = Image.new("RGBA", (736, 1312), (150, 149, 144, 255))
            draw = ImageDraw.Draw(image)
            draw.rectangle((240, 180, 500, 1311), fill=(48, 78, 104, 255))
            image.save(image_path)
            image.close()

            metrics = module.figure_metrics(image_path)

        self.assertIn("bottom_edge_contact", metrics["issues"])
        self.assertFalse(metrics["accepted"])

    def test_normalize_background_recolors_connected_canvas_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "figure.png"
            image = Image.new("RGBA", (736, 1312), (231, 222, 203, 255))
            draw = ImageDraw.Draw(image)
            draw.rectangle((230, 180, 500, 1100), fill=(48, 78, 104, 255))
            draw.ellipse((300, 250, 430, 390), fill=(231, 222, 203, 255))
            image.save(path)
            image.close()

            metadata = module.normalize_figure_background(path)
            first_sha256 = metadata["sha256"]
            second = module.normalize_figure_background(path)

            with Image.open(path) as result:
                self.assertEqual(result.mode, "RGBA")
                self.assertEqual(result.size, (736, 1312))
                self.assertEqual(result.getpixel((0, 0)), (157, 156, 150, 255))
                self.assertEqual(result.getpixel((350, 300))[:3], (231, 222, 203))
        self.assertTrue(metadata["changed"])
        self.assertFalse(second["changed"])
        self.assertEqual(second["sha256"], first_sha256)


class FaceLockTests(unittest.TestCase):
    def test_face_patch_changes_face_but_preserves_background(self) -> None:
        source = Image.new("RGB", (180, 120), (150, 149, 144))
        source_draw = ImageDraw.Draw(source)
        source_draw.ellipse((55, 25, 125, 95), fill=(210, 170, 140))
        source_draw.ellipse((72, 48, 82, 58), fill=(20, 20, 20))
        source_draw.ellipse((98, 48, 108, 58), fill=(20, 20, 20))

        target = Image.new("RGB", (240, 160), (145, 144, 139))
        target_draw = ImageDraw.Draw(target)
        target_draw.ellipse((95, 45, 145, 105), fill=(120, 95, 80))
        target_draw.rectangle((98, 95, 142, 155), fill=(40, 60, 90))
        source_face = module.FaceDetection(
            bbox=(55.0, 25.0, 125.0, 95.0),
            landmarks=(
                (70.0, 55.0),
                (110.0, 55.0),
                (90.0, 72.0),
                (75.0, 87.0),
                (105.0, 87.0),
            ),
            score=0.99,
        )
        target_face = module.FaceDetection(
            bbox=(95.0, 45.0, 145.0, 105.0),
            landmarks=(
                (108.0, 65.0),
                (132.0, 65.0),
                (120.0, 77.0),
                (111.0, 88.0),
                (129.0, 88.0),
            ),
            score=0.99,
        )

        result = module.composite_face_patch(
            target,
            source,
            source_face,
            target_face,
            padding=0.4,
            mask_scale=0.9,
            blur=2.0,
        )
        try:
            self.assertNotEqual(result.getpixel((120, 75)), target.getpixel((120, 75)))
            self.assertEqual(result.getpixel((10, 10)), target.getpixel((10, 10)))
        finally:
            result.close()
            target.close()
            source.close()

    def test_face_lock_requires_strict_identity_and_structure_recheck(self) -> None:
        self.assertTrue(
            module.face_lock_is_safe(
                strict_identity={"accepted": True},
                metrics={"accepted": True},
            )
        )
        self.assertFalse(
            module.face_lock_is_safe(
                strict_identity={"accepted": False},
                metrics={"accepted": True},
            )
        )
        self.assertFalse(
            module.face_lock_is_safe(
                strict_identity={"accepted": True},
                metrics={"accepted": False},
            )
        )


class CandidateSelectionTests(unittest.TestCase):
    def test_selection_uses_identity_then_quality_and_rejects_below_floor(self) -> None:
        candidates = [
            {
                "base_name": "role_prime",
                "candidate": "role_prime__c01",
                "identity_similarity": 0.52,
                "metrics": {"accepted": True, "subject_height_ratio": 0.82},
            },
            {
                "base_name": "role_prime",
                "candidate": "role_prime__c02",
                "identity_similarity": 0.61,
                "metrics": {"accepted": True, "subject_height_ratio": 0.79},
            },
            {
                "base_name": "role_elder",
                "candidate": "role_elder__c01",
                "identity_similarity": 0.39,
                "metrics": {"accepted": True, "subject_height_ratio": 0.88},
            },
        ]

        selected = module.select_candidates(candidates, min_similarity=0.40)

        self.assertEqual(selected["role_prime"]["candidate"], "role_prime__c02")
        self.assertNotIn("role_elder", selected)

    def test_selection_ignores_candidates_without_identity_score(self) -> None:
        selected = module.select_candidates(
            [
                {
                    "base_name": "role_prime",
                    "candidate": "role_prime__c01",
                    "identity_similarity": None,
                    "metrics": {"accepted": True},
                }
            ]
        )

        self.assertEqual(selected, {})

    def test_identity_decision_requires_target_first_and_floor(self) -> None:
        accepted = module.identity_decision(
            {
                "role_prime": 0.58,
                "role_elder": 0.51,
                "other_prime": 0.20,
            },
            target="role_prime",
            min_similarity=0.40,
            min_margin=0.05,
        )
        wrong = module.identity_decision(
            {
                "role_prime": 0.46,
                "role_elder": 0.61,
                "other_prime": 0.20,
            },
            target="role_prime",
            min_similarity=0.40,
            min_margin=0.05,
        )
        low = module.identity_decision(
            {
                "role_prime": 0.39,
                "other_prime": 0.20,
            },
            target="role_prime",
            min_similarity=0.40,
            min_margin=0.05,
        )

        self.assertTrue(accepted["accepted"])
        self.assertEqual(accepted["second_role"], "role_elder")
        self.assertIn("wrong_identity:role_elder", wrong["issues"])
        self.assertEqual(wrong["second_role"], "other_prime")
        self.assertIn("identity_similarity_below_threshold", low["issues"])

    def test_round_winners_choose_highest_accepted_similarity(self) -> None:
        winners = module.select_round_winners(
            [
                {
                    "selected": {
                        "role_a": {
                            "base_name": "role_a",
                            "identity_similarity": 0.45,
                        },
                        "role_b": {
                            "base_name": "role_b",
                            "identity_similarity": None,
                        },
                    }
                },
                {
                    "selected": {
                        "role_a": {
                            "base_name": "role_a",
                            "identity_similarity": 0.57,
                        }
                    }
                },
            ]
        )

        self.assertEqual(winners["role_a"]["identity_similarity"], 0.57)
        self.assertEqual(winners["role_b"]["identity_similarity"], None)

    def test_assemble_rounds_refuses_partial_install(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            round_a = root / "round_a"
            round_a.mkdir()
            normalized = round_a / "role_a.png"
            figure_bytes(normalized)
            (round_a / "candidate_results.json").write_text(
                json.dumps(
                    {
                        "selected": {
                            "role_a": {
                                "base_name": "role_a",
                                "identity_similarity": 0.5,
                                "normalized": str(normalized),
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            plan_dir = root / "plan"
            plan_dir.mkdir()
            (plan_dir / "plan.json").write_text(
                json.dumps({"reuse_names": []}),
                encoding="utf-8",
            )
            write_manifest(
                plan_dir / "all_candidates.csv",
                [
                    {
                        "name": "001_role_a__c01",
                        "base_name": "role_a",
                        "variant": "c01",
                        "prompt": "prompt",
                        "size": "9*16",
                        "negative_prompt": "",
                        "ref_image": "head.png",
                    },
                    {
                        "name": "002_role_b__c01",
                        "base_name": "role_b",
                        "variant": "c01",
                        "prompt": "prompt",
                        "size": "9*16",
                        "negative_prompt": "",
                        "ref_image": "head.png",
                    },
                ],
            )
            assets = root / "assets"
            assets.mkdir()

            report = module.assemble_rounds(
                round_dirs=[round_a],
                plan_dir=plan_dir,
                assets_dir=assets,
                existing_assets_dir=root / "existing",
                install=True,
                report_path=root / "combined.json",
            )

        self.assertFalse(report["ready_to_install"])
        self.assertEqual(report["missing_bases"], ["role_b"])
        self.assertFalse((assets / "role_a.png").exists())

    def test_identity_audit_summary_counts_only_accepted_figures(self) -> None:
        summary = module.summarize_identity_audit(
            [
                {
                    "base_name": "role_a",
                    "metrics": {"accepted": True},
                    "identity": {"accepted": True, "similarity": 0.55},
                },
                {
                    "base_name": "role_b",
                    "metrics": {"accepted": False},
                    "identity": {"accepted": True, "similarity": 0.48},
                },
                {
                    "base_name": "role_c",
                    "metrics": {"accepted": True},
                    "identity": {"accepted": False, "similarity": 0.31},
                },
            ]
        )

        self.assertEqual(summary["figure_count"], 3)
        self.assertEqual(summary["accepted_count"], 1)
        self.assertEqual(summary["failed_bases"], ["role_b", "role_c"])
        self.assertAlmostEqual(summary["similarity_min"], 0.31)


if __name__ == "__main__":
    unittest.main()

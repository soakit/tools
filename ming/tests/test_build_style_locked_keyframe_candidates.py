from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from scripts import build_style_locked_keyframe_candidates as module


def write_line_art(path: Path, *, flat: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (1920, 1080), (226, 211, 176))
    if not flat:
        draw = ImageDraw.Draw(image)
        for x in range(0, 1920, 80):
            draw.line((x, 0, 1920 - x, 1080), fill=(42, 36, 31), width=9)
        for y in range(100, 1080, 120):
            draw.rectangle(
                (120, y, 1800, y + 38),
                fill=(146, 54, 42),
                outline=(35, 30, 27),
                width=5,
            )
    image.save(path, format="PNG")
    image.close()


def write_textured_line_art(path: Path) -> None:
    gradient = Image.linear_gradient("L").resize(
        (1920, 1080),
        Image.Resampling.BILINEAR,
    )
    image = ImageOps.colorize(
        gradient,
        black=(58, 47, 39),
        mid=(164, 103, 65),
        white=(236, 221, 187),
    )
    draw = ImageDraw.Draw(image)
    for x in range(0, 1920, 90):
        draw.line(
            (x, 0, 1920 - x, 1080),
            fill=(48, 38, 31),
            width=5,
        )
    noise = Image.effect_noise((1920, 1080), 9).convert("RGB")
    image = Image.blend(image, noise, 0.08)
    image.save(path, format="PNG")
    noise.close()
    gradient.close()
    image.close()


def write_source_row(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = (
        "name",
        "scene_id",
        "prompt",
        "negative_prompt",
        "provider",
        "model",
        "ref_roles_json",
        "cast_json",
        "identity_visibility",
        "allowed_extra_people",
    )
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerow(
            {
                "name": "01_测试场景",
                "scene_id": "01",
                "prompt": (
                    "整体采用明代工笔漫画。画面内容：夏言在殿中陈词。"
                    "参考图只锁定人物身份和服饰，不复制参考图背景。"
                ),
                "negative_prompt": "三维CG,写实皮肤,厚涂",
                "provider": "new-api-muse",
                "model": "muse-image",
                "ref_roles_json": '["xia_yan"]',
                "cast_json": json.dumps(
                    [
                        {
                            "role_id": "xia_yan",
                            "stage_id": "elder",
                            "screen_order": 1,
                            "prominence": "lead",
                        }
                    ],
                    ensure_ascii=False,
                ),
                "identity_visibility": "required",
                "allowed_extra_people": "none",
            }
        )


class StyleLockedCandidatePlanTests(unittest.TestCase):
    def test_plan_uses_only_original_as_style_anchor_and_keeps_provider(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            episode_root = root / "productions" / "610_keyframes_v5"
            write_source_row(episode_root / "keyframes_candidates.csv")
            write_line_art(
                episode_root / "keyframes" / "01_测试场景.png"
            )
            head_path = root / "head.png"
            write_line_art(head_path)
            reference_manifest = episode_root / "references" / "reference_manifest.json"
            reference_manifest.parent.mkdir(parents=True)
            reference_manifest.write_text(
                json.dumps(
                    {
                        "requirements": [
                            {
                                "role_id": "xia_yan",
                                "stage_id": "elder",
                                "head": head_path.as_posix(),
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            (episode_root / "scene_contracts.json").write_text(
                json.dumps(
                    {
                        "scenes": [
                            {
                                "scene_id": "01",
                                "scene_requirements": {
                                    "image_description": "夏言在殿中据理力争。"
                                },
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            plan_path = root / "plan.json"

            result = module.build_plan(
                episodes=[610],
                repo_root=root,
                plan_path=plan_path,
            )

            self.assertEqual(result["scene_count"], 1)
            self.assertEqual(result["candidate_count"], 4)
            rows = module._read_csv(
                episode_root / "keyframes" / "candidate_staging_style_lock_v1"
                / "candidates.csv"
            )
            self.assertEqual(
                [int(row["candidate_index"]) for row in rows],
                [7, 8, 9, 10],
            )
            for row in rows:
                refs = json.loads(row["ref_images_json"])
                self.assertEqual(
                    Path(refs[0]),
                    (episode_root / "keyframes" / "01_测试场景.png").resolve(),
                )
                self.assertEqual(row["provider"], "new-api-muse")
                self.assertEqual(row["model"], "muse-image")
                self.assertIn("风格样张和构图参考", row["prompt"])
                self.assertNotIn("参考图只锁定人物身份", row["prompt"])

    def test_style_compare_accepts_original_and_rejects_bright_flat_copy(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            anchor_path = root / "anchor.png"
            flat_path = root / "flat.png"
            write_line_art(anchor_path)
            write_line_art(flat_path, flat=True)
            anchor = module.style_signature(anchor_path)
            same = module.compare_style(
                anchor=anchor,
                candidate=module.style_signature(anchor_path),
            )
            flat = module.compare_style(
                anchor=anchor,
                candidate=module.style_signature(flat_path),
            )

            self.assertEqual(same["status"], "style_locked")
            self.assertEqual(flat["status"], "review_required")
            self.assertIn("palette_drift", flat["issues"])

    def test_local_fallbacks_remain_inside_style_gate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            anchor_path = root / "anchor.png"
            write_textured_line_art(anchor_path)
            anchor = module.style_signature(anchor_path)
            with Image.open(anchor_path) as opened:
                source = opened.convert("RGB")
                for index in (7, 8, 9, 10):
                    variant = module.local_style_variant(source, index)
                    output = root / f"c{index:02d}.png"
                    variant.save(output)
                    variant.close()
                    comparison = module.compare_style(
                        anchor=anchor,
                        candidate=module.style_signature(output),
                    )
                    self.assertEqual(comparison["status"], "style_locked")
                source.close()


if __name__ == "__main__":
    unittest.main()

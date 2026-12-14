from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from scripts import build_610_ainc_candidates_v6 as module


def source_row() -> dict[str, str]:
    return {
        "name": "01_测试场景",
        "scene_id": "01",
        "prompt": "基础提示词。参考图只锁定人物身份。",
        "size": "1920*1080",
        "negative_prompt": "文字,水印",
        "ref_images_json": "[]",
        "ref_images_sha256_json": "[]",
        "ref_kind_json": "{}",
        "provider": "ainc-image",
        "model": "gpt-image-2.6",
        "ref_roles_json": "[]",
        "cast_json": "[]",
        "identity_visibility": "hidden",
        "allowed_extra_people": "none",
    }


class Build610AincCandidatesV6Tests(unittest.TestCase):
    def test_prompt_keeps_single_reference_identity_rule(self) -> None:
        prompt = module.candidate_prompt(
            "基础提示词。参考图只锁定人物身份。",
            "提高场景丰富度。",
        )
        self.assertIn("唯一输入参考图", prompt)
        self.assertIn("不得换脸", prompt)
        self.assertIn("提高场景丰富度", prompt)

    def test_plan_has_three_ainc_candidates_with_c02_only(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            reference = root / "c02.png"
            Image.new("RGB", (1920, 1080), (90, 70, 50)).save(reference)
            source = root / "source.csv"
            with source.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=source_row().keys())
                writer.writeheader()
                writer.writerow(source_row())
            manifest = root / "candidates.json"
            manifest.write_text(
                json.dumps(
                    {
                        "scenes": [
                            {
                                "scene_id": "01",
                                "candidates": [
                                    {
                                        "candidate_index": 2,
                                        "path": reference.as_posix(),
                                        "sha256": module.base.sha256_file(reference),
                                    }
                                ],
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            workspace = module.default_workspace(root)
            result = module.build_plan(
                workspace=workspace,
                source_manifest=source,
                candidate_manifest=manifest,
            )
            rows = module.read_csv(workspace.generation_manifest)
            self.assertEqual(result["candidate_count"], 3)
            self.assertEqual(
                [int(row["candidate_index"]) for row in rows],
                [4, 5, 6],
            )
            for row in rows:
                self.assertEqual(row["provider"], "ainc-image")
                self.assertEqual(row["model"], "gpt-image-2.6")
                self.assertEqual(row["base_url"], module.BASE_URL)
                self.assertEqual(
                    json.loads(row["ref_images_json"]),
                    [reference.resolve().as_posix()],
                )

    def test_repair_prompt_adds_head_identity_references(self) -> None:
        prompt = module.repair_prompt(
            "基础提示词。参考图只锁定人物身份。",
            "人物近景。",
            ["夏言", "严嵩"],
        )
        self.assertIn("图2是本场角色头像对照板", prompt)
        self.assertIn("夏言、严嵩", prompt)
        self.assertIn("解剖级五官", prompt)
        self.assertIn("人物近景", prompt)

    def test_identity_board_is_a_single_reference_image(self) -> None:
        from pathlib import Path
        import tempfile

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            heads = []
            for index, role in enumerate(("夏言", "严嵩")):
                path = root / f"{index}.png"
                Image.new("RGB", (1792, 1024), (80 + index * 20, 70, 60)).save(path)
                heads.append({"path": path, "display_name": role})
            board, digest = module.write_identity_board(
                scene_id="01",
                heads=heads,
                output_directory=root / "boards",
            )
            self.assertTrue(board.is_file())
            self.assertEqual(len(digest), 64)
            with Image.open(board) as image:
                self.assertEqual(image.size, (1920, 1080))


if __name__ == "__main__":
    unittest.main()

import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image


QA_PATH = Path("srts_continued_audio/qa/第609集_夏言的死穴.json")
SRT_PATH = Path("srts_continued_audio/srts/第609集_夏言的死穴.srt")


def read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def write_identity_fixture(root: Path) -> Path:
    identity = root / "identity"
    heads = identity / "canonical_heads"
    heads.mkdir(parents=True)
    roles = [
        ("yan_song", "elder"),
        ("yan_shifan", "prime"),
        ("lu_bing", "prime"),
        ("xia_yan", "elder"),
        ("zeng_xian", "prime"),
        ("jiajing", "prime"),
        ("chou_luan", "decline"),
        ("zhang_cong", "elder"),
    ]
    entries = []
    for index, (role_id, stage_id) in enumerate(roles, 1):
        image = Image.new("RGB", (640, 720), (20 + index, 60, 90))
        image.save(heads / f"{role_id}.png")
        entries.append(
            {
                "role_id": role_id,
                "stage_id": stage_id,
                "canonical_head": f"canonical_heads/{role_id}.png",
            }
        )
    path = identity / "identity_manifest.json"
    path.write_text(
        json.dumps({"schema_version": 1, "roles": entries}),
        encoding="utf-8",
    )
    return path


class Build609QualityV3Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from scripts import build_609_quality_v3 as module

        cls.module = module

    def test_plan_uses_reference_images_not_v1_base_images(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report = self.module.write_production(root, QA_PATH, SRT_PATH, 460.18)
            fields, rows = read_csv(root / "keyframes.csv")

            self.assertEqual(report["pipeline_version"], 3)
            self.assertEqual(
                report["generation_mode"],
                "muse2api_ordered_multi_reference",
            )
            self.assertEqual(report["keyframes"], 60)
            self.assertEqual(len(rows), 60)
            self.assertIn("ref_image", fields)
            self.assertIn("ref_images_json", fields)
            self.assertIn("ref_images_sha256_json", fields)
            self.assertIn("provider", fields)
            self.assertIn("ref_roles_json", fields)
            self.assertNotIn("base_image", fields)
            self.assertNotIn("base_sha256", fields)
            self.assertTrue(rows[0]["ref_image"].startswith("references/"))
            self.assertEqual(rows[0]["provider"], "muse2api")
            self.assertNotIn("609_quality_v1", json.dumps(report))

    def test_pilot_is_single_double_and_four_person(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.module.write_production(root, QA_PATH, SRT_PATH, 460.18)
            _, rows = read_csv(root / "pilot_keyframes.csv")

            self.assertEqual(
                [row["scene_id"] for row in rows],
                ["18", "45", "58"],
            )
            self.assertEqual(
                [len(json.loads(row["cast_json"])) for row in rows],
                [1, 2, 4],
            )
            self.assertTrue(all("[图1]" in row["prompt"] for row in rows))
            self.assertTrue(all("[图4]" in rows[2]["prompt"] for _ in [0]))
            self.assertIn("严世蕃", rows[1]["prompt"])
            self.assertIn("仇鸾", rows[2]["prompt"])
            self.assertTrue(all("不复制任何参考图" in row["prompt"] for row in rows))

    def test_video_c_manifest_points_to_approved_keyframe_paths(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report = self.module.write_production(root, QA_PATH, SRT_PATH, 460.18)
            _, rows = read_csv(root / "video_C_v3.csv")

            self.assertEqual(report["video_C"], 25)
            self.assertEqual(len(rows), 25)
            self.assertTrue(
                all(row["ref_image"].startswith("keyframes/") for row in rows)
            )
            self.assertTrue(
                all("reference" not in row["ref_image"] for row in rows)
            )

    def test_multi_character_board_preserves_screen_order(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            identity_manifest = write_identity_fixture(root)
            self.module.write_production(root, QA_PATH, SRT_PATH, 460.18)
            report = self.module.build_reference_boards(root, identity_manifest)

            scene = next(
                item for item in report["scenes"] if item["scene_id"] == "58"
            )
            self.assertEqual(
                scene["role_ids"],
                ["yan_song", "yan_shifan", "lu_bing", "chou_luan"],
            )
            self.assertEqual(
                json.loads(scene["reference_images"]),
                [
                    "references/roles/yan_song.png",
                    "references/roles/yan_shifan.png",
                    "references/roles/lu_bing.png",
                    "references/roles/chou_luan.png",
                ],
            )
            self.assertTrue(
                all((root / path).is_file() for path in json.loads(scene["reference_images"]))
            )
            self.assertTrue((root / scene["reference_image"]).is_file())
            with Image.open(root / scene["reference_image"]) as image:
                self.assertEqual(image.size, (1920, 1080))

    def test_hidden_scene_has_no_identity_reference(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            identity_manifest = write_identity_fixture(root)
            self.module.write_production(root, QA_PATH, SRT_PATH, 460.18)
            report = self.module.build_reference_boards(root, identity_manifest)

            scene = next(
                item for item in report["scenes"] if item["scene_id"] == "08"
            )
            self.assertEqual(scene["role_ids"], [])
            self.assertEqual(scene["reference_image"], "")
            self.assertEqual(scene["reference_sha256"], "")
            self.assertEqual(scene["reference_images"], "[]")
            self.assertEqual(scene["reference_images_sha256"], "[]")

    def test_single_role_reference_uses_face_focused_rgb_board(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            identity_manifest = write_identity_fixture(root)
            self.module.write_production(root, QA_PATH, SRT_PATH, 460.18)
            report = self.module.build_reference_boards(root, identity_manifest)
            scene = next(
                item for item in report["scenes"] if item["scene_id"] == "18"
            )
            source = root / "identity" / "canonical_heads" / "zeng_xian.png"
            reference = root / scene["reference_image"]
            self.assertNotEqual(
                hashlib.sha256(reference.read_bytes()).hexdigest(),
                hashlib.sha256(source.read_bytes()).hexdigest(),
            )
            with Image.open(reference) as image:
                self.assertEqual(image.size, (1920, 1080))
                self.assertEqual(image.mode, "RGB")

    def test_scene_contracts_bind_prompt_and_reference_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            identity_manifest = write_identity_fixture(root)
            self.module.write_production(root, QA_PATH, SRT_PATH, 460.18)
            report = self.module.build_reference_boards(root, identity_manifest)
            document = json.loads(
                (root / "scene_contracts.json").read_text(encoding="utf-8")
            )
            by_scene = {str(item["scene_id"]): item for item in document["scenes"]}

            scene = by_scene["45"]
            self.assertEqual(
                scene["reference_roles"],
                ["yan_shifan", "lu_bing"],
            )
            self.assertEqual(
                scene["reference_images"],
                [
                    "references/roles/yan_shifan.png",
                    "references/roles/lu_bing.png",
                ],
            )
            self.assertEqual(len(scene["reference_sha256"]), 64)
            self.assertEqual(len(scene["reference_images_sha256"][0]), 64)
            self.assertEqual(
                scene["reference_sha256"],
                next(
                    item["reference_sha256"]
                    for item in report["scenes"]
                    if item["scene_id"] == "45"
                ),
            )

    def test_pilot_prompts_lock_observed_failure_modes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.module.write_production(root, QA_PATH, SRT_PATH, 460.18)
            _, rows = read_csv(root / "pilot_keyframes.csv")
            by_scene = {row["scene_id"]: row for row in rows}

            self.assertIn("不得是纯风景", by_scene["18"]["prompt"])
            self.assertIn("两人都面向镜头", by_scene["45"]["prompt"])
            self.assertIn("分栏", by_scene["58"]["prompt"])
            self.assertIn("脸占画面高度约35%", by_scene["18"]["prompt"])
            self.assertIn("脸各占画面高度约20%", by_scene["45"]["prompt"])
            self.assertIn("不得横向排成一排", by_scene["58"]["prompt"])
            self.assertIn("side profile", by_scene["18"]["negative_prompt"])
            self.assertIn("人物设定图", by_scene["58"]["negative_prompt"])

    def test_identity_install_copies_current_manifest_and_heads(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = write_identity_fixture(root / "source")
            report = self.module.install_identity(source, root / "production" / "identity")
            target = root / "production" / "identity"

            self.assertTrue((target / "identity_manifest.json").is_file())
            self.assertTrue(
                (target / "canonical_heads" / "zeng_xian.png").is_file()
            )
            self.assertEqual(len(report["identity_manifest_sha256"]), 64)


if __name__ == "__main__":
    unittest.main()

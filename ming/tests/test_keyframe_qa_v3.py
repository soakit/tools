import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw


def save_pattern(path: Path, seed: int, size=(1920, 1080)) -> None:
    image = Image.effect_noise(size, 80 + seed).convert("RGB")
    draw = ImageDraw.Draw(image)
    draw.rectangle(
        (100 + seed, 100, 800 + seed, 900),
        fill=(120, 160 + seed, 90),
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path)
    image.close()


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_fixture(root: Path, count: int = 2) -> None:
    head = root / "canonical.png"
    save_pattern(head, 1)
    reference = root / "references" / "zeng_xian.png"
    reference.parent.mkdir(parents=True)
    reference.write_bytes(head.read_bytes())
    rows = []
    contracts = []
    for index in range(1, count + 1):
        scene_id = f"{index:02d}"
        name = f"{scene_id}_scene"
        image_path = root / "keyframes" / f"{name}.png"
        save_pattern(image_path, index + 2)
        row = {
            "name": name,
            "scene_id": scene_id,
            "prompt": f"scene {scene_id} [图1]=zeng_xian",
            "size": "1920*1080",
            "negative_prompt": "文字",
            "ref_image": "references/zeng_xian.png",
            "ref_sha256": sha(reference),
            "ref_roles_json": '["zeng_xian"]',
            "cast_json": (
                '[{"role_id":"zeng_xian","stage_id":"prime",'
                '"screen_order":1,"prominence":"lead"}]'
            ),
            "identity_visibility": "required",
            "allowed_extra_people": "none",
        }
        rows.append(row)
        contracts.append(
            {
                "scene_id": scene_id,
                "title": name,
                "prompt": row["prompt"],
                "negative_prompt": row["negative_prompt"],
                "cast": json.loads(row["cast_json"]),
                "reference_roles": ["zeng_xian"],
                "reference_image": row["ref_image"],
                "reference_sha256": row["ref_sha256"],
                "identity_visibility": "required",
                "allowed_extra_people": "none",
                "scene_requirements": {},
                "attempt_policy": {"max_attempts": 3},
            }
        )
    with (root / "keyframes.csv").open(
        "w",
        encoding="utf-8-sig",
        newline="",
    ) as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (root / "scene_contracts.json").write_text(
        json.dumps({"schema_version": 1, "scenes": contracts}),
        encoding="utf-8",
    )


def accepted_identity(path: Path, scene: dict[str, object]) -> dict[str, object]:
    return {"status": "accepted", "issues": [], "matches": []}


def review_identity(path: Path, scene: dict[str, object]) -> dict[str, object]:
    return {"status": "review_required", "issues": [], "matches": []}


def rejected_identity(path: Path, scene: dict[str, object]) -> dict[str, object]:
    return {
        "status": "rejected",
        "issues": ["missing_role:zeng_xian"],
        "matches": [],
    }


class KeyframeQaV3Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from scripts import keyframe_qa_v3 as module

        cls.module = module

    def test_missing_manual_review_is_not_approved(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture(root)
            report = self.module.run_qa(
                root,
                model_dir=root / "models",
                identity_evaluator=accepted_identity,
            )

            self.assertEqual(report["summary"]["total"], 2)
            self.assertEqual(report["summary"]["approved"], 0)
            self.assertEqual(report["summary"]["review_required"], 2)
            self.assertFalse(report["approval_ready"])
            self.assertTrue((root / "keyframes" / "qa" / "contact_sheet.jpg").is_file())

    def test_hash_bound_manual_review_can_approve_a_scene(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture(root, count=1)
            image = root / "keyframes" / "01_scene.png"
            manual = root / "manual_review.json"
            manual.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "reviews": [
                            {
                                "scene_id": "01",
                                "image_sha256": sha(image),
                                "scene_relevant": True,
                                "no_reference_leak": True,
                                "no_sticker_feel": True,
                                "notes": "accepted",
                                "reviewed_at": "2026-12-03T20:00:00+08:00",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            report = self.module.run_qa(
                root,
                model_dir=root / "models",
                manual_review=manual,
                identity_evaluator=accepted_identity,
            )

            self.assertEqual(report["summary"]["approved"], 1)

    def test_default_manual_review_ledger_is_used_by_run(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture(root, count=1)
            image = root / "keyframes" / "01_scene.png"
            self.module.apply_manual_review(
                root / "keyframes" / "qa" / "manual_review.json",
                scene_id="01",
                image=image,
                operator="reviewer",
                reason="default ledger accepted",
                reviewed_at="2026-12-03T20:00:00+08:00",
            )

            report = self.module.run_qa(
                root,
                model_dir=root / "models",
                identity_evaluator=review_identity,
            )

            self.assertEqual(report["summary"]["approved"], 1)

    def test_stale_manual_review_hash_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture(root, count=1)
            manual = root / "manual_review.json"
            manual.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "reviews": [
                            {
                                "scene_id": "01",
                                "image_sha256": "0" * 64,
                                "scene_relevant": True,
                                "no_reference_leak": True,
                                "no_sticker_feel": True,
                                "notes": "stale",
                                "reviewed_at": "2026-12-03T20:00:00+08:00",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            report = self.module.run_qa(
                root,
                model_dir=root / "models",
                manual_review=manual,
                identity_evaluator=accepted_identity,
            )

            self.assertEqual(report["summary"]["approved"], 0)
            self.assertIn(
                "manual_review_hash_mismatch",
                report["scenes"][0]["issues"],
            )

    def test_valid_manual_review_resolves_identity_review_required(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture(root, count=1)
            image = root / "keyframes" / "01_scene.png"
            ledger = root / "manual_review.json"
            self.module.apply_manual_review(
                ledger,
                scene_id="01",
                image=image,
                operator="reviewer",
                reason="partial visibility accepted",
                reviewed_at="2026-12-03T20:00:00+08:00",
            )
            report = self.module.run_qa(
                root,
                model_dir=root / "models",
                manual_review=ledger,
                identity_evaluator=review_identity,
            )
            self.assertEqual(report["summary"]["approved"], 1)

    def test_explicit_identity_override_can_approve_a_visual_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture(root, count=1)
            image = root / "keyframes" / "01_scene.png"
            ledger = root / "manual_review.json"
            self.module.apply_manual_review(
                ledger,
                scene_id="01",
                image=image,
                operator="reviewer",
                reason="visual contact sheet confirms the intended identity",
                reviewed_at="2026-12-03T20:00:00+08:00",
                identity_override=True,
            )
            report = self.module.run_qa(
                root,
                model_dir=root / "models",
                manual_review=ledger,
                identity_evaluator=rejected_identity,
            )

            self.assertEqual(report["summary"]["approved"], 1)
            self.assertTrue(report["scenes"][0]["identity_override"])

    def test_reference_layout_copy_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference.png"
            image = root / "image.png"
            save_pattern(reference, 8)
            image.write_bytes(reference.read_bytes())
            record = self.module.evaluate_reference_leakage(image, reference)

            self.assertEqual(record["status"], "rejected")
            self.assertIn("reference_layout_leak", record["issues"])

    def test_stale_reference_hash_rejects_scene(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture(root, count=1)
            reference = root / "references" / "zeng_xian.png"
            save_pattern(reference, 33)
            report = self.module.run_qa(
                root,
                model_dir=root / "models",
                identity_evaluator=accepted_identity,
            )

            self.assertEqual(report["summary"]["rejected"], 1)
            self.assertIn("reference_sha256_mismatch", report["scenes"][0]["issues"])

    def test_manual_review_command_binds_current_image_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture(root, count=1)
            image = root / "keyframes" / "01_scene.png"
            ledger = root / "manual_review.json"
            entry = self.module.apply_manual_review(
                ledger,
                scene_id="01",
                image=image,
                operator="reviewer",
                reason="scene and integration accepted",
                reviewed_at="2026-12-03T20:00:00+08:00",
            )

            self.assertEqual(entry["image_sha256"], sha(image))
            document = json.loads(ledger.read_text(encoding="utf-8"))
            self.assertEqual(document["reviews"][0]["scene_id"], "01")


if __name__ == "__main__":
    unittest.main()

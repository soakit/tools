from __future__ import annotations

import csv
import hashlib
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PIL import Image, ImageDraw

from scripts import keyframe_qa as qa


def write_manifest(path: Path, names: list[str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["name", "prompt", "size"])
        writer.writeheader()
        for name in names:
            writer.writerow({"name": name, "prompt": "prompt", "size": "1920*1080"})


def write_scene_manifest(path: Path, scene_by_name: dict[str, str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["name", "prompt", "size", "ref_image", "scene_id"],
        )
        writer.writeheader()
        for name, scene_id in scene_by_name.items():
            writer.writerow(
                {
                    "name": name,
                    "prompt": "prompt",
                    "size": "1920*1080",
                    "ref_image": f"references/{scene_id}.png",
                    "scene_id": scene_id,
                }
            )


def write_scene_casts(
    path: Path,
    scenes: list[dict[str, object]],
) -> None:
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "scenes": scenes,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def identity_result(
    status: str,
    issues: list[str] | None = None,
    *,
    role_id: str = "zeng_xian",
) -> dict[str, object]:
    return {
        "status": status,
        "issues": issues or [],
        "face_count": 1,
        "matches": [
            {
                "role_id": role_id,
                "face_index": 0,
                "similarity": 0.91,
                "margin": 0.16,
            }
        ],
        "identity_manifest_sha256": "a" * 64,
    }


def scene_cast(
    scene_id: str,
    *,
    visibility: str = "required",
    allowed_extra_people: str = "none",
) -> dict[str, object]:
    return {
        "scene_id": scene_id,
        "identity_visibility": visibility,
        "allowed_extra_people": allowed_extra_people,
        "members": [
            {
                "role_id": "zeng_xian",
                "stage_id": "prime",
                "screen_order": 1,
                "prominence": "lead",
            }
        ],
    }


def save_pattern(path: Path, seed: int, size: tuple[int, int] = (320, 180)) -> None:
    width, height = size
    raw = bytes(
        (x * 3 + y * 5 + seed * 29 + ((x // 17 + y // 13) % 2) * 71) % 256
        for y in range(height)
        for x in range(width)
        for _ in range(3)
    )
    image = Image.frombytes("RGB", size, raw)
    draw = ImageDraw.Draw(image)
    draw.rectangle((20 + seed % 80, 25, 110 + seed % 90, 95), fill=(220, 55, 35))
    image.save(path, format="PNG")


def test_config() -> qa.QaConfig:
    return qa.QaConfig(
        min_width=64,
        min_height=36,
        min_bytes=128,
        max_bytes=20 * 1024 * 1024,
        aspect_tolerance=0.02,
        low_contrast_stddev=8.0,
        duplicate_hamming_distance=4,
    )


def v2_keyframe_fixture(
    root: Path,
    scene_ids: tuple[str, ...],
) -> SimpleNamespace:
    manifest = root / "keyframes.csv"
    images = root / "keyframes"
    output = images / "qa"
    images.mkdir(parents=True, exist_ok=True)
    scene_by_name = {f"scene_{scene_id}": scene_id for scene_id in scene_ids}
    write_scene_manifest(manifest, scene_by_name)
    write_scene_casts(
        root / "scene_casts.json",
        [scene_cast(scene_id) for scene_id in scene_ids],
    )

    entries: dict[str, dict[str, object]] = {}
    composite_records = []
    for index, scene_id in enumerate(scene_ids, 1):
        image = images / f"scene_{scene_id}.png"
        canvas = Image.new(
            "RGB",
            (1920, 1080),
            (40 + index, 70 + index % 80, 100 + index % 90),
        )
        draw = ImageDraw.Draw(canvas)
        draw.rectangle(
            (120 + index * 3, 140, 900 + index * 2, 820),
            fill=(16, 16, 16),
        )
        canvas.save(image)
        canvas.close()

        base = root / "v1" / f"{scene_id}.png"
        plan = root / "scene_composites" / "plans" / f"{scene_id}.json"
        report = root / "scene_composites" / "reports" / f"{scene_id}.json"
        base.parent.mkdir(parents=True, exist_ok=True)
        plan.parent.mkdir(parents=True, exist_ok=True)
        report.parent.mkdir(parents=True, exist_ok=True)
        Image.new(
            "RGB",
            (1920, 1080),
            (60 + index, 90 + index, 120 + index),
        ).save(base)
        plan.write_text(
            json.dumps({"scene_id": scene_id, "fixture": index}),
            encoding="utf-8",
        )
        report_record = {
            "scene_id": scene_id,
            "status": "rendered",
            "fixture": index,
        }
        report.write_text(json.dumps(report_record), encoding="utf-8")
        record = {
            "scene_id": scene_id,
            "status": "rendered",
            "base_image": str(base.relative_to(root)),
            "base_sha256": qa._sha256(base),
            "base_dimensions": [1920, 1080],
            "target_dimensions": [1920, 1080],
            "plan": str(plan.relative_to(root)),
            "plan_sha256": qa._sha256(plan),
            "assets": {
                "zeng_xian": {
                    "cache_key": "a" * 64,
                    "asset_sha256": "d" * 64,
                    "cutout_sha256": "d" * 64,
                    "matte_sha256": "b" * 64,
                    "raw_sha256": "e" * 64,
                }
            },
            "composite_algorithm_version": "upper-body-similarity-v11",
            "transform_count": 1,
            "face_transform_count": 1,
            "target_face_alpha_coverage": 1.0,
            "output": str(image.relative_to(root)),
            "output_sha256": qa._sha256(image),
            "output_dimensions": [1920, 1080],
            "composite_report": str(report.relative_to(root)),
            "composite_report_sha256": qa._sha256(report),
        }
        composite_records.append(record)
        entries[scene_id] = record

    composite_manifest = root / "scene_composites" / "manifest.json"
    composite_manifest.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "composite_algorithm_version": "upper-body-similarity-v11",
                "assets_manifest_sha256": "c" * 64,
                "scenes": composite_records,
            }
        ),
        encoding="utf-8",
    )
    return SimpleNamespace(
        manifest=manifest,
        images=images,
        output=output,
        scene_casts=root / "scene_casts.json",
        composite_manifest=composite_manifest,
        entries=entries,
    )


class AnalyzeImageTests(unittest.TestCase):
    def test_decodable_image_reports_dimensions_hash_and_contrast(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scene.png"
            save_pattern(path, 1)
            record = qa.analyze_image(path, "scene_01", test_config())
            self.assertEqual(record["status"], "ok")
            self.assertEqual(record["width"], 320)
            self.assertEqual(record["height"], 180)
            self.assertEqual(record["bytes"], path.stat().st_size)
            self.assertEqual(len(record["sha256"]), 64)
            self.assertEqual(len(record["dhash"]), 16)
            self.assertGreater(record["luma_stddev"], 8.0)
            self.assertEqual(record["issues"], [])

    def test_flat_black_white_and_low_contrast_images_are_flagged(self) -> None:
        cases = {
            "black": (0, 0, 0, "all_black"),
            "white": (255, 255, 255, "all_white"),
            "gray": (127, 127, 127, "low_contrast"),
        }
        with tempfile.TemporaryDirectory() as directory:
            for name, (red, green, blue, issue) in cases.items():
                path = Path(directory) / f"{name}.png"
                Image.new("RGB", (320, 180), (red, green, blue)).save(path)
                record = qa.analyze_image(path, name, test_config())
                self.assertIn(issue, record["issues"], name)

    def test_missing_and_corrupt_images_are_reported_without_raising(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            missing = qa.analyze_image(Path(directory) / "missing.png", "missing", test_config())
            self.assertEqual(missing["status"], "missing")
            self.assertIn("missing", missing["issues"])

            corrupt_path = Path(directory) / "corrupt.png"
            corrupt_path.write_bytes(b"not an image")
            corrupt = qa.analyze_image(corrupt_path, "corrupt", test_config())
            self.assertEqual(corrupt["status"], "invalid")
            self.assertTrue(any(issue.startswith("decode_error:") for issue in corrupt["issues"]))


class NearDuplicateTests(unittest.TestCase):
    def test_resized_copy_is_detected_as_near_duplicate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "first.png"
            second = Path(directory) / "second.png"
            save_pattern(first, 7)
            with Image.open(first) as image:
                image.resize((286, 161), Image.Resampling.LANCZOS).resize(
                    (320, 180), Image.Resampling.LANCZOS
                ).save(second)
            records = [
                qa.analyze_image(first, "first", test_config()),
                qa.analyze_image(second, "second", test_config()),
            ]
            qa.annotate_near_duplicates(records, threshold=4)
            self.assertTrue(any(issue.startswith("near_duplicate:") for issue in records[1]["issues"]))


class RunQaTests(unittest.TestCase):
    def test_incomplete_batch_writes_progress_per_image_json_and_contact_sheet(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "keyframes.csv"
            images = root / "keyframes"
            output = root / "qa"
            images.mkdir()
            write_manifest(manifest, ["scene_01", "scene_02", "scene_03"])
            save_pattern(images / "scene_01.png", 1)
            save_pattern(images / "scene_03.png", 3)

            report = qa.run_qa(
                manifest,
                images,
                output,
                config=test_config(),
                allow_incomplete=True,
            )

            self.assertTrue(report["complete"])
            self.assertFalse(report["strict_ready"])
            self.assertEqual(report["summary"]["total"], 3)
            self.assertEqual(report["summary"]["valid"], 2)
            self.assertEqual(report["summary"]["missing"], 1)
            self.assertTrue((output / "contact_sheet.jpg").is_file())
            self.assertTrue((output / "_qa_report.json").is_file())
            self.assertTrue((output / "_qa_progress.json").is_file())
            self.assertTrue((output / "per_image" / "scene_01.json").is_file())
            progress = json.loads((output / "_qa_progress.json").read_text(encoding="utf-8"))
            self.assertEqual(progress["counts"]["processed"], 3)
            self.assertEqual(progress["counts"]["remaining"], 0)
            self.assertEqual(progress["strict_ready"], False)
            with Image.open(output / "contact_sheet.jpg") as sheet:
                self.assertEqual(sheet.format, "JPEG")
                self.assertGreater(sheet.width, 0)
                self.assertGreater(sheet.height, 0)

    def test_all_valid_distinct_images_make_strict_batch_ready(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "keyframes.csv"
            images = root / "keyframes"
            output = root / "qa"
            images.mkdir()
            names = [f"scene_{index:02d}" for index in range(1, 7)]
            write_manifest(manifest, names)
            for index, name in enumerate(names, 1):
                save_pattern(images / f"{name}.png", index)

            report = qa.run_qa(manifest, images, output, config=test_config())

            self.assertTrue(report["complete"])
            self.assertTrue(report["strict_ready"])
            self.assertEqual(report["summary"]["invalid"], 0)
            self.assertEqual(report["summary"]["missing"], 0)
            self.assertEqual(report["duplicates"], [])
            history = (output / "_qa_history.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(history), 1)
            self.assertTrue(json.loads(history[0])["strict_ready"])

    def test_strict_mode_rejects_incomplete_batch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "keyframes.csv"
            images = root / "keyframes"
            images.mkdir()
            write_manifest(manifest, ["scene_01", "scene_02"])
            save_pattern(images / "scene_01.png", 1)

            report = qa.run_qa(
                manifest,
                images,
                root / "qa",
                config=test_config(),
                allow_incomplete=False,
            )

            self.assertFalse(report["complete"])
            self.assertFalse(report["strict_ready"])
            self.assertEqual(report["summary"]["remaining"], 1)


class SceneCastTests(unittest.TestCase):
    def test_scene_cast_loader_accepts_utf8_bom(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scene_casts.json"
            path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "scenes": [scene_cast("18")],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8-sig",
            )

            scenes = qa.load_scene_casts(path)

            self.assertEqual(set(scenes), {"18"})


class IdentityGateTests(unittest.TestCase):
    def test_identity_rejection_blocks_approved_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "keyframes.csv"
            images = root / "keyframes"
            output = root / "qa"
            images.mkdir()
            write_scene_manifest(manifest, {"scene_18": "18"})
            write_scene_casts(root / "scene_casts.json", [scene_cast("18")])
            save_pattern(images / "scene_18.png", 18)
            report = qa.run_qa(
                manifest,
                images,
                output,
                config=test_config(),
                scene_casts=root / "scene_casts.json",
                identity_evaluator=lambda path, scene: identity_result(
                    "rejected", ["wrong_identity:zeng_xian"]
                ),
                approved_path=output / "approved_keyframes.json",
            )
            self.assertEqual(report["images"][0]["status"], "rejected")
            self.assertFalse((output / "approved_keyframes.json").exists())

    def test_partial_scene_requires_manual_approval_with_matching_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "keyframes.csv"
            images = root / "keyframes"
            output = root / "qa"
            images.mkdir()
            write_scene_manifest(manifest, {"scene_54": "54"})
            write_scene_casts(
                root / "scene_casts.json",
                [scene_cast("54", visibility="partial")],
            )
            save_pattern(images / "scene_54.png", 54)
            report = qa.run_qa(
                manifest,
                images,
                output,
                config=test_config(),
                scene_casts=root / "scene_casts.json",
                identity_evaluator=lambda path, scene: identity_result("accepted"),
                approved_path=output / "approved_keyframes.json",
                manual_approvals=output / "manual_approvals.json",
            )
            self.assertEqual(report["images"][0]["status"], "review_required")
            self.assertTrue((output / "identity_by_role.jpg").is_file())
            self.assertTrue((output / "review_required.jpg").is_file())

            image = images / "scene_54.png"
            sha = qa._sha256(image)
            ledger = output / "manual_approvals.json"
            qa.apply_manual_approval(
                ledger,
                scene_id="54",
                image_sha256=sha,
                operator="operator",
                reason="allowed partial cast",
                approved_at="2026-11-29T20:00:00+08:00",
            )
            self.assertTrue(qa.manual_approval_is_valid(ledger, "54", sha))
            save_pattern(image, 55)
            self.assertFalse(qa.manual_approval_is_valid(ledger, "54", qa._sha256(image)))

    def test_malformed_manual_ledger_is_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / "scene_54.png"
            save_pattern(image, 54)
            ledger = root / "manual_approvals.json"
            ledger.write_text("{not-json", encoding="utf-8")
            with self.assertRaises(ValueError):
                qa.apply_manual_approval(
                    ledger,
                    scene_id="54",
                    image_sha256=qa._sha256(image),
                    operator="operator",
                    reason="review complete",
                    approved_at="2026-11-29T20:00:00+08:00",
                )
            self.assertEqual(ledger.read_text(encoding="utf-8"), "{not-json")

    def test_review_cli_records_hash_bound_approval(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / "scene_54.png"
            ledger = root / "manual_approvals.json"
            save_pattern(image, 54)
            argv = [
                "keyframe_qa.py",
                "review",
                "--scene-id",
                "54",
                "--image",
                str(image),
                "--operator",
                "operator",
                "--reason",
                "review complete",
                "--ledger",
                str(ledger),
                "--approved-at",
                "2026-11-29T20:00:00+08:00",
            ]
            output = io.StringIO()
            with mock.patch.object(sys, "argv", argv), redirect_stdout(output):
                self.assertEqual(qa.main(), 0)
            entry = json.loads(output.getvalue())
            self.assertEqual(entry["scene_id"], "54")
            self.assertTrue(
                qa.manual_approval_is_valid(ledger, "54", qa._sha256(image))
            )

    def test_hidden_scene_never_auto_approves(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "keyframes.csv"
            images = root / "keyframes"
            output = root / "qa"
            images.mkdir()
            write_scene_manifest(manifest, {"scene_01": "01"})
            write_scene_casts(
                root / "scene_casts.json",
                [scene_cast("01", visibility="hidden")],
            )
            save_pattern(images / "scene_01.png", 1)
            report = qa.run_qa(
                manifest,
                images,
                output,
                config=test_config(),
                scene_casts=root / "scene_casts.json",
                identity_evaluator=lambda path, scene: identity_result("accepted"),
                approved_path=output / "approved_keyframes.json",
            )
            self.assertEqual(report["images"][0]["status"], "review_required")
            self.assertFalse((output / "approved_keyframes.json").exists())

    def test_identity_error_diagnostic_is_redacted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "keyframes.csv"
            images = root / "keyframes"
            output = root / "qa"
            images.mkdir()
            write_scene_manifest(manifest, {"scene_01": "01"})
            write_scene_casts(root / "scene_casts.json", [scene_cast("01")])
            save_pattern(images / "scene_01.png", 1)
            payload = "a" * 512

            def failing_evaluator(path: Path, scene: dict[str, object]) -> dict[str, object]:
                raise RuntimeError(f'{{"ref_b64":"{payload}"}}')

            report = qa.run_qa(
                manifest,
                images,
                output,
                config=test_config(),
                scene_casts=root / "scene_casts.json",
                identity_evaluator=failing_evaluator,
                approved_path=output / "approved_keyframes.json",
            )
            message = report["images"][0]["issues"][0]
            self.assertNotIn(payload, message)
            self.assertIn("[REDACTED]", message)

    def test_unsignposted_prominent_extra_face_is_rejected(self) -> None:
        result = qa.combine_image_status(
            structural_ok=True,
            identity=identity_result(
                "rejected",
                ["unexpected_prominent_face:count=1:allowed=0"],
            ),
            visibility="required",
        )
        self.assertEqual(result["status"], "rejected")

    def test_accepted_identity_with_issue_requires_review(self) -> None:
        result = qa.combine_image_status(
            structural_ok=True,
            identity=identity_result("accepted", ["ambiguous_face"]),
            visibility="required",
        )
        self.assertEqual(result["status"], "review_required")

    def test_structural_failure_cannot_be_manually_approved(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "keyframes.csv"
            images = root / "keyframes"
            output = root / "qa"
            images.mkdir()
            write_scene_manifest(manifest, {"scene_01": "01"})
            write_scene_casts(root / "scene_casts.json", [scene_cast("01")])
            save_pattern(images / "scene_01.png", 1, size=(32, 18))
            ledger = output / "manual_approvals.json"
            report = qa.run_qa(
                manifest,
                images,
                output,
                config=test_config(),
                scene_casts=root / "scene_casts.json",
                identity_evaluator=lambda path, scene: identity_result("accepted"),
                approved_path=output / "approved_keyframes.json",
                manual_approvals=ledger,
            )
            sha = qa._sha256(images / "scene_01.png")
            qa.apply_manual_approval(
                ledger,
                scene_id="01",
                image_sha256=sha,
                operator="operator",
                reason="must not override structural failure",
                approved_at="2026-11-29T20:00:00+08:00",
            )
            report = qa.run_qa(
                manifest,
                images,
                output,
                config=test_config(),
                scene_casts=root / "scene_casts.json",
                identity_evaluator=lambda path, scene: identity_result("accepted"),
                approved_path=output / "approved_keyframes.json",
                manual_approvals=ledger,
            )
            self.assertEqual(report["images"][0]["status"], "rejected")
            self.assertFalse((output / "approved_keyframes.json").exists())

    def test_sixty_identity_approvals_without_composite_do_not_write_schema_v1(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "keyframes.csv"
            images = root / "keyframes"
            output = root / "qa"
            images.mkdir()
            scene_by_name = {
                f"scene_{index:02d}": f"{index:02d}" for index in range(1, 61)
            }
            write_scene_manifest(manifest, scene_by_name)
            write_scene_casts(
                root / "scene_casts.json",
                [scene_cast(scene_id) for scene_id in scene_by_name.values()],
            )
            for seed, name in enumerate(scene_by_name, 1):
                save_pattern(images / f"{name}.png", seed)
            report = qa.run_qa(
                manifest,
                images,
                output,
                config=replace(test_config(), duplicate_hamming_distance=-1),
                scene_casts=root / "scene_casts.json",
                identity_evaluator=lambda path, scene: identity_result("accepted"),
                approved_path=output / "approved_keyframes.json",
            )
            self.assertEqual(report["summary"]["approved"], 60)
            self.assertFalse(report["strict_ready"])
            self.assertFalse((output / "approved_keyframes.json").exists())
            progress = json.loads(
                (output / "_qa_progress.json").read_text(encoding="utf-8")
            )
            self.assertEqual(progress["problem_names"], [])

    def test_v2_approval_binds_composite_manifest_and_all_scene_evidence(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = v2_keyframe_fixture(
                root,
                tuple(f"{index:02d}" for index in range(1, 61)),
            )
            with mock.patch(
                "scripts.composite_scene_assets.validate_composite_manifest",
                return_value=fixture.entries,
            ):
                report = qa.run_qa(
                    fixture.manifest,
                    fixture.images,
                    fixture.output,
                    config=replace(
                        test_config(),
                        duplicate_hamming_distance=-1,
                    ),
                    scene_casts=fixture.scene_casts,
                    identity_evaluator=lambda path, scene: identity_result(
                        "accepted"
                    ),
                    approved_path=fixture.output / "approved_keyframes.json",
                    composite_manifest=fixture.composite_manifest,
                    require_composite_evidence=True,
                )
            self.assertEqual(
                report["summary"]["approved"],
                60,
                [
                    {
                        "name": image["name"],
                        "status": image["status"],
                        "issues": image["issues"],
                    }
                    for image in report["images"]
                    if image["status"] != "approved"
                ],
            )
            self.assertTrue(report["strict_ready"])
            self.assertTrue(report["approval_manifest_ready"])
            approved = json.loads(
                (fixture.output / "approved_keyframes.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(approved["schema_version"], 2)
            self.assertEqual(
                approved["composite_manifest_sha256"],
                hashlib.sha256(
                    fixture.composite_manifest.read_bytes()
                ).hexdigest(),
            )
            finalized = json.loads(
                fixture.composite_manifest.read_text(encoding="utf-8")
            )
            self.assertTrue(
                all(scene["status"] == "approved" for scene in finalized["scenes"])
            )
            self.assertTrue(
                all(scene["base_sha256"] for scene in approved["scenes"])
            )
            self.assertTrue(
                all(scene["plan_sha256"] for scene in approved["scenes"])
            )
            self.assertTrue(
                all(
                    scene["asset_hashes"]["zeng_xian"]["matte_sha256"]
                    == "b" * 64
                    for scene in approved["scenes"]
                )
            )
            self.assertTrue(
                all(
                    scene["composite_report_sha256"]
                    for scene in approved["scenes"]
                )
            )

    def test_v2_approval_rejects_duplicate_composite_source_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = v2_keyframe_fixture(
                root,
                tuple(f"{index:02d}" for index in range(1, 61)),
            )
            document = json.loads(
                fixture.composite_manifest.read_text(encoding="utf-8")
            )
            duplicate_base = fixture.entries["01"]["base_sha256"]
            fixture.entries["02"]["base_sha256"] = duplicate_base
            document["scenes"][1]["base_sha256"] = duplicate_base
            fixture.composite_manifest.write_text(
                json.dumps(document),
                encoding="utf-8",
            )
            with mock.patch(
                "scripts.composite_scene_assets.validate_composite_manifest",
                return_value=fixture.entries,
            ):
                report = qa.run_qa(
                    fixture.manifest,
                    fixture.images,
                    fixture.output,
                    config=replace(
                        test_config(),
                        duplicate_hamming_distance=-1,
                    ),
                    scene_casts=fixture.scene_casts,
                    identity_evaluator=lambda path, scene: identity_result(
                        "approved"
                    ),
                    approved_path=fixture.output / "approved_keyframes.json",
                    composite_manifest=fixture.composite_manifest,
                    require_composite_evidence=True,
                )
            self.assertFalse(report["approval_manifest_ready"])
            self.assertFalse(
                (fixture.output / "approved_keyframes.json").exists()
            )

    def test_stale_composite_output_hash_rejects_keyframe(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = v2_keyframe_fixture(Path(directory), ("18",))
            fixture.images.joinpath("scene_18.png").write_bytes(b"changed")
            with mock.patch(
                "scripts.composite_scene_assets.validate_composite_manifest",
                return_value=fixture.entries,
            ):
                with self.assertRaisesRegex(
                    ValueError,
                    "composite output SHA-256",
                ):
                    qa.run_qa(
                        fixture.manifest,
                        fixture.images,
                        fixture.output,
                        scene_casts=fixture.scene_casts,
                        identity_evaluator=lambda path, scene: identity_result(
                            "accepted"
                        ),
                        composite_manifest=fixture.composite_manifest,
                        require_composite_evidence=True,
                    )
            self.assertFalse(
                (fixture.output / "_qa_report.json").exists()
            )
            self.assertFalse(
                (fixture.output / "approved_keyframes.json").exists()
            )

    def test_missing_composite_evidence_rejects_keyframe(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = v2_keyframe_fixture(Path(directory), ("18",))
            with mock.patch(
                "scripts.composite_scene_assets.validate_composite_manifest",
                side_effect=[{}, fixture.entries, fixture.entries],
            ):
                report = qa.run_qa(
                    fixture.manifest,
                    fixture.images,
                    fixture.output,
                    scene_casts=fixture.scene_casts,
                    identity_evaluator=lambda path, scene: identity_result(
                        "accepted"
                    ),
                    approved_path=fixture.output / "approved_keyframes.json",
                    composite_manifest=fixture.composite_manifest,
                    require_composite_evidence=True,
                )
            self.assertEqual(report["images"][0]["status"], "rejected")
            self.assertIn(
                "missing_composite_evidence",
                report["images"][0]["issues"],
            )
            self.assertFalse(
                (fixture.output / "approved_keyframes.json").exists()
            )


if __name__ == "__main__":
    unittest.main()

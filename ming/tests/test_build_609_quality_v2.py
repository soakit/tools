import csv
import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from PIL import Image

from scripts import character_assets
from scripts import build_609_quality_v2 as module
from scripts import identity_qa
from scripts import generate_images as image_module
from scripts import generate_videos as video_module
from scripts import portrait_assets


def image_module_load_task(manifest: Path):
    return image_module.load_tasks(manifest, manifest.parent / "generated")[0]


def write_pilot_scene_evidence(
    root: Path,
    scene_id: str,
    status: str,
) -> dict[str, object]:
    output = root / "keyframes" / f"scene_{scene_id}.png"
    plan = root / "scene_composites" / "plans" / f"{scene_id}.json"
    qa_report = root / "scene_composites" / "pilot_qa" / f"{scene_id}.json"
    base = root / "v1" / f"{scene_id}.png"
    output.parent.mkdir(parents=True, exist_ok=True)
    Image.new(
        "RGB",
        (1920, 1080),
        (60 + int(scene_id), 90, 120),
    ).save(output)
    base.parent.mkdir(parents=True, exist_ok=True)
    Image.new(
        "RGB",
        (1920, 1080),
        (180, 170 - int(scene_id), 150),
    ).save(base)
    for path in (plan, qa_report):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"{path.name}:{scene_id}:{status}".encode("utf-8"))
    return {
        "scene_id": scene_id,
        "status": status,
        "output": str(output.relative_to(root)),
        "output_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
        "plan": str(plan.relative_to(root)),
        "plan_sha256": hashlib.sha256(plan.read_bytes()).hexdigest(),
        "qa_report": str(qa_report.relative_to(root)),
        "qa_report_sha256": hashlib.sha256(qa_report.read_bytes()).hexdigest(),
        "base_image": str(base.relative_to(root)),
        "base_sha256": hashlib.sha256(base.read_bytes()).hexdigest(),
    }


def write_pilot_identity_thresholds(root: Path) -> Path:
    path = root / "identity" / "identity_baseline_report.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    identity_manifest = root / "identity" / "identity_manifest.json"
    if not identity_manifest.exists():
        identity_manifest.write_text(
            json.dumps({"schema_version": 1, "identities": []}),
            encoding="utf-8",
        )
    path.write_text(
        json.dumps(
            {
                "thresholds": {
                    "min_cosine": 0.91,
                    "min_margins": {
                        role_id: 0.31
                        for role_id in character_assets.ASSET_ROLE_IDS
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    return path


class Build609QualityV2Tests(unittest.TestCase):
    def test_cast_map_explicitly_covers_all_60_scenes(self) -> None:
        expected = {f"{index:02d}" for index in range(1, 61)}
        self.assertEqual(set(module.CAST_BY_SCENE), expected)
        self.assertTrue(
            all(
                isinstance(value, module.SceneCast)
                for value in module.CAST_BY_SCENE.values()
            )
        )

    def test_reference_sheet_combinations_are_not_fake_variants(self) -> None:
        combinations = {
            module.scene_reference_members(scene_id)
            for scene_id in module.CAST_BY_SCENE
        }
        self.assertGreaterEqual(len(combinations), 18)
        self.assertIn(("zeng_xian",), combinations)
        self.assertIn(("yan_shifan", "lu_bing"), combinations)
        self.assertIn(
            ("yan_song", "yan_shifan", "lu_bing", "chou_luan"),
            combinations,
        )

    def test_identity_visibility_exceptions_are_locked(self) -> None:
        hidden = {
            "02",
            "08",
            "09",
            "14",
            "21",
            "22",
            "23",
            "24",
            "38",
            "50",
            "60",
        }
        for scene_id in hidden:
            self.assertNotEqual(
                module.CAST_BY_SCENE[scene_id].identity_visibility,
                "required",
            )
        self.assertEqual(
            [member.role_id for member in module.CAST_BY_SCENE["36"].members],
            ["xia_yan"],
        )
        self.assertEqual(
            [member.role_id for member in module.CAST_BY_SCENE["47"].members],
            ["lu_bing", "yan_shifan"],
        )
        self.assertEqual(
            [member.role_id for member in module.CAST_BY_SCENE["58"].members],
            ["yan_song", "yan_shifan", "lu_bing", "chou_luan"],
        )
        self.assertEqual(
            [member.role_id for member in module.CAST_BY_SCENE["59"].members],
            ["zeng_xian", "yan_song", "yan_shifan", "lu_bing"],
        )

    def test_pilot_manifest_contains_only_three_required_scenes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            report = module.write_production(
                Path(directory),
                Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                460.18,
            )
            with (Path(directory) / "pilot_keyframes.csv").open(
                encoding="utf-8-sig", newline=""
            ) as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(
                [row["scene_id"] for row in rows],
                ["18", "45", "58"],
            )
            self.assertEqual(report["keyframes"], 60)
            self.assertEqual(
                module.PRODUCTION_ROOT,
                Path("productions/609_quality_v2"),
            )
            self.assertNotIn("609_quality_v1", json.dumps(report))

    def test_keyframes_are_hash_bound_v1_composition_plans(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module.write_production(
                root,
                Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                460.18,
            )
            with (root / "keyframes.csv").open(
                encoding="utf-8-sig",
                newline="",
            ) as handle:
                reader = csv.DictReader(handle)
                rows = list(reader)

            self.assertEqual(reader.fieldnames, module.KEYFRAME_FIELDS)
            self.assertEqual(
                module.KEYFRAME_FIELDS,
                [
                    "name",
                    "scene_id",
                    "base_image",
                    "base_sha256",
                    "cast_json",
                    "identity_visibility",
                    "allowed_extra_people",
                ],
            )
            self.assertEqual(len(rows), 60)
            for row in rows:
                base = Path(row["base_image"])
                self.assertEqual(
                    base.parts[:3],
                    ("productions", "609_quality_v1", "keyframes"),
                )
                self.assertEqual(
                    hashlib.sha256(base.read_bytes()).hexdigest(),
                    row["base_sha256"],
                )
                self.assertNotIn(
                    "prompt",
                    row,
                )
                self.assertNotIn("ref_image", row)
                for member in json.loads(row["cast_json"]):
                    self.assertEqual(
                        member["stage_id"],
                        character_assets.ASSET_STAGE_IDS[member["role_id"]],
                    )
            self.assertFalse((root / "references").exists())

    def test_failed_pilot_keeps_other_57_outputs_absent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module.write_production(
                root,
                Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                460.18,
            )
            asset_manifest = root / "character_assets" / "manifest.json"
            asset_manifest.parent.mkdir()
            asset_manifest.write_text(
                json.dumps({"schema_version": 1, "assets": []}),
                encoding="utf-8",
            )
            write_pilot_identity_thresholds(root)
            with mock.patch.object(
                module,
                "_run_pilot_scene",
                side_effect=lambda _root, scene_id: write_pilot_scene_evidence(
                    _root,
                    scene_id,
                    "rejected" if scene_id == "45" else "approved",
                ),
            ), mock.patch.object(
                module,
                "validate_asset_manifest",
                return_value={
                    role_id: {"qa_status": "approved"}
                    for role_id in character_assets.ASSET_ROLE_IDS
                },
            ):
                report = module.run_pilot_gate(root)
            self.assertEqual(report["status"], "rejected")
            output_scenes = {
                path.stem.removeprefix("scene_")
                for path in (root / "keyframes").glob("*.png")
            }
            self.assertEqual(output_scenes, {"18", "45", "58"})
            with self.assertRaisesRegex(
                module.ProductionGateError,
                "pilot gate is not approved",
            ):
                module.require_pilot_gate(root)
            with self.assertRaisesRegex(
                module.ProductionGateError,
                "pilot gate is not approved",
            ):
                module._composite_rest(mock.Mock(root=root))
            self.assertFalse(
                (root / "scene_composites" / "plans" / "01.json").exists()
            )
            self.assertFalse((root / "keyframes" / "scene_01.png").exists())

    def test_pilot_cli_returns_nonzero_for_rejected_gate(self) -> None:
        with mock.patch.object(
            module,
            "run_pilot_gate",
            return_value={"status": "rejected"},
        ), mock.patch("builtins.print"):
            self.assertEqual(
                module._pilot(mock.Mock(root=Path("production"))),
                2,
            )

    def test_approved_joint_pilot_allows_full_scene_batch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "productions" / "609_quality_v2"
            module.write_production(
                root,
                Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                460.18,
            )
            asset_manifest = root / "character_assets" / "manifest.json"
            asset_manifest.parent.mkdir()
            asset_manifest.write_text(
                json.dumps({"schema_version": 1, "assets": []}),
                encoding="utf-8",
            )
            write_pilot_identity_thresholds(root)
            approved_assets = {
                role_id: {"qa_status": "approved"}
                for role_id in character_assets.ASSET_ROLE_IDS
            }
            with mock.patch.object(
                module,
                "_run_pilot_scene",
                side_effect=lambda _root, scene_id: write_pilot_scene_evidence(
                    _root,
                    scene_id,
                    "approved",
                ),
            ), mock.patch.object(
                module,
                "validate_asset_manifest",
                return_value=approved_assets,
            ):
                report = module.run_pilot_gate(root)
                self.assertEqual(report["status"], "approved")
                self.assertEqual(
                    module.require_pilot_gate(root)["status"],
                    "approved",
                )

            remaining = tuple(
                scene.scene_id
                for scene in module.SCENES
                if scene.scene_id not in module.PILOT_SCENES
            )
            planned: list[str] = []

            def write_plan(
                plan_root: Path,
                scene_id: str,
                _row: dict[str, str],
                _assets: dict[str, dict[str, object]],
            ) -> tuple[Path, dict[str, str]]:
                planned.append(scene_id)
                path = (
                    plan_root
                    / "scene_composites"
                    / "plans"
                    / f"{scene_id}.json"
                )
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(
                    json.dumps({"scene_id": scene_id}),
                    encoding="utf-8",
                )
                return path, {
                    "plan_sha256": hashlib.sha256(path.read_bytes()).hexdigest()
                }

            composite = module._composite_module()

            def render_remaining(
                _root: Path,
                *,
                scene_ids: tuple[str, ...],
                after_pilot: bool,
                prepare_plans: object,
            ) -> dict[str, object]:
                self.assertEqual(tuple(scene_ids), remaining)
                self.assertTrue(after_pilot)
                self.assertTrue(callable(prepare_plans))
                prepare_plans()
                pilot_manifest = json.loads(
                    (root / module.PILOT_MANIFEST_PATH).read_text(
                        encoding="utf-8-sig"
                    )
                )
                return {
                    "scenes": [
                        *pilot_manifest["scenes"],
                        *({"scene_id": scene_id} for scene_id in scene_ids),
                    ]
                }

            with mock.patch.object(
                module,
                "_plan_scene",
                side_effect=write_plan,
            ), mock.patch.object(
                module,
                "validate_asset_manifest",
                return_value=approved_assets,
            ), mock.patch.object(
                composite,
                "render_batch",
                side_effect=render_remaining,
            ), mock.patch("builtins.print") as printed:
                self.assertEqual(
                    module._composite_rest(mock.Mock(root=root)),
                    0,
                )

            self.assertEqual(tuple(planned), remaining)
            batch_report = json.loads(printed.call_args.args[0])
            scene_ids = {
                str(record["scene_id"])
                for record in batch_report["scenes"]
            }
            self.assertEqual(
                scene_ids,
                {f"{index:02d}" for index in range(1, 61)},
            )
            self.assertEqual(len(batch_report["scenes"]), 60)
            self.assertTrue(
                all(
                    (
                        root
                        / "scene_composites"
                        / "plans"
                        / f"{scene_id}.json"
                    ).is_file()
                    for scene_id in remaining
                )
            )

    def test_composite_rest_rechecks_gate_before_writing_remaining_plans(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "productions" / "609_quality_v2"
            module.write_production(
                root,
                Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                460.18,
            )
            asset_manifest = root / "character_assets" / "manifest.json"
            asset_manifest.parent.mkdir()
            asset_manifest.write_text(
                json.dumps({"schema_version": 1, "assets": []}),
                encoding="utf-8",
            )
            approved_assets = {
                role_id: {"qa_status": "approved"}
                for role_id in character_assets.ASSET_ROLE_IDS
            }

            def write_plan(
                plan_root: Path,
                scene_id: str,
                _row: dict[str, str],
                _assets: dict[str, dict[str, object]],
            ) -> tuple[Path, dict[str, str]]:
                path = (
                    plan_root
                    / "scene_composites"
                    / "plans"
                    / f"{scene_id}.json"
                )
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(
                    json.dumps({"scene_id": scene_id}),
                    encoding="utf-8",
                )
                return path, {
                    "plan_sha256": hashlib.sha256(path.read_bytes()).hexdigest()
                }

            approved_gate = {
                "status": "approved",
                "scene_ids": list(module.PILOT_SCENES),
            }
            composite = module._composite_module()
            with mock.patch.object(
                module,
                "validate_asset_manifest",
                return_value=approved_assets,
            ), mock.patch.object(
                module,
                "require_pilot_gate",
                side_effect=[
                    approved_gate,
                    approved_gate,
                    module.ProductionGateError("gate revoked"),
                ],
            ) as pilot_gate, mock.patch.object(
                module,
                "_plan_scene",
                side_effect=write_plan,
            ) as plan_scene, mock.patch.object(
                composite,
                "_recover_incomplete_transactions",
            ) as recover_transactions:
                with self.assertRaisesRegex(
                    composite.CompositeError,
                    "Pilot gate",
                ):
                    module._composite_rest(mock.Mock(root=root))

            self.assertEqual(pilot_gate.call_count, 3)
            plan_scene.assert_not_called()
            recover_transactions.assert_not_called()
            plans_root = root / "scene_composites" / "plans"
            self.assertFalse(
                plans_root.exists()
                and any(path.is_file() for path in plans_root.iterdir())
            )
            outputs_root = root / "keyframes"
            self.assertFalse(
                outputs_root.exists()
                and any(outputs_root.glob("*.png"))
            )

    def test_pilot_gate_rejects_identity_implementation_source_drift(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module.write_production(
                root,
                Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                460.18,
            )
            asset_manifest = root / "character_assets" / "manifest.json"
            asset_manifest.parent.mkdir()
            asset_manifest.write_text(
                json.dumps({"schema_version": 1, "assets": []}),
                encoding="utf-8",
            )
            write_pilot_identity_thresholds(root)
            source = Path(directory) / "identity_qa_contract.py"
            source.write_text("CONTRACT = 1\n", encoding="utf-8")
            approved_assets = {
                role_id: {"qa_status": "approved"}
                for role_id in character_assets.ASSET_ROLE_IDS
            }

            with mock.patch.object(
                module,
                "PILOT_IDENTITY_SOURCE_PATHS",
                (source,),
            ), mock.patch.object(
                module,
                "_run_pilot_scene",
                side_effect=lambda _root, scene_id: write_pilot_scene_evidence(
                    _root,
                    scene_id,
                    "approved",
                ),
            ), mock.patch.object(
                module,
                "validate_asset_manifest",
                return_value=approved_assets,
            ):
                gate = module.run_pilot_gate(root)
                source.write_text("CONTRACT = 2\n", encoding="utf-8")
                with self.assertRaisesRegex(
                    module.ProductionGateError,
                    "identity QA implementation",
                ):
                    module.require_pilot_gate(root)

            self.assertEqual(gate["status"], "approved")
            self.assertEqual(
                gate["identity_qa_evidence"]["contract_version"],
                module.PILOT_IDENTITY_QA_CONTRACT_VERSION,
            )
            pilot_manifest = json.loads(
                (root / module.PILOT_MANIFEST_PATH).read_text(
                    encoding="utf-8-sig"
                )
            )
            self.assertEqual(
                pilot_manifest["identity_qa_evidence"],
                gate["identity_qa_evidence"],
            )

    def test_pilot_gate_rejects_threshold_report_and_value_drift(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module.write_production(
                root,
                Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                460.18,
            )
            asset_manifest = root / "character_assets" / "manifest.json"
            asset_manifest.parent.mkdir()
            asset_manifest.write_text(
                json.dumps({"schema_version": 1, "assets": []}),
                encoding="utf-8",
            )
            threshold_report = write_pilot_identity_thresholds(root)
            approved_assets = {
                role_id: {"qa_status": "approved"}
                for role_id in character_assets.ASSET_ROLE_IDS
            }
            with mock.patch.object(
                module,
                "_run_pilot_scene",
                side_effect=lambda _root, scene_id: write_pilot_scene_evidence(
                    _root,
                    scene_id,
                    "approved",
                ),
            ), mock.patch.object(
                module,
                "validate_asset_manifest",
                return_value=approved_assets,
            ):
                gate = module.run_pilot_gate(root)

            original_report = threshold_report.read_bytes()
            threshold_report.write_bytes(original_report + b"\n")
            with mock.patch.object(
                module,
                "validate_asset_manifest",
                return_value=approved_assets,
            ):
                with self.assertRaisesRegex(
                    module.ProductionGateError,
                    "threshold report",
                ):
                    module.require_pilot_gate(root)

            threshold_report.write_bytes(original_report)
            current_thresholds = identity_qa.thresholds_from_report(threshold_report)
            drifted_thresholds = identity_qa.IdentityThresholds(
                min_cosine=current_thresholds.min_cosine + 0.01,
                min_margin=current_thresholds.min_margin,
                min_face_pixels=current_thresholds.min_face_pixels,
                detector_score=current_thresholds.detector_score,
                role_min_margins=current_thresholds.role_min_margins,
            )
            with mock.patch.object(
                module,
                "validate_asset_manifest",
                return_value=approved_assets,
            ), mock.patch.object(
                module.identity_qa,
                "thresholds_from_report",
                return_value=drifted_thresholds,
            ):
                with self.assertRaisesRegex(
                    module.ProductionGateError,
                    "threshold configuration",
                ):
                    module.require_pilot_gate(root)

            gate_path = root / module.PILOT_GATE_PATH
            tampered_gate = copy.deepcopy(gate)
            tampered_gate["identity_qa_evidence"]["contract_version"] = "tampered"
            gate_path.write_text(json.dumps(tampered_gate), encoding="utf-8")
            with mock.patch.object(
                module,
                "validate_asset_manifest",
                return_value=approved_assets,
            ):
                with self.assertRaisesRegex(
                    module.ProductionGateError,
                    "identity QA contract",
                ):
                    module.require_pilot_gate(root)

    def test_pilot_gate_rejects_missing_or_changed_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module.write_production(
                root,
                Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                460.18,
            )
            asset_manifest = root / "character_assets" / "manifest.json"
            asset_manifest.parent.mkdir()
            asset_manifest.write_text(
                json.dumps({"schema_version": 1, "assets": []}),
                encoding="utf-8",
            )
            write_pilot_identity_thresholds(root)
            with mock.patch.object(
                module,
                "_run_pilot_scene",
                side_effect=lambda _root, scene_id: write_pilot_scene_evidence(
                    _root,
                    scene_id,
                    "approved",
                ),
            ), mock.patch.object(
                module,
                "validate_asset_manifest",
                return_value={
                    role_id: {"qa_status": "approved"}
                    for role_id in character_assets.ASSET_ROLE_IDS
                },
            ):
                report = module.run_pilot_gate(root)

            evidence_paths = [
                root / report["scenes"][0]["output"],
                root / report["scenes"][0]["plan"],
                root / report["scenes"][0]["qa_report"],
                root / report["scenes"][0]["base_image"],
                asset_manifest,
                root / module.PILOT_MANIFEST_PATH,
            ]
            gate_path = root / module.PILOT_GATE_PATH
            original_gate_bytes = gate_path.read_bytes()
            approved_assets = {
                role_id: {"qa_status": "approved"}
                for role_id in character_assets.ASSET_ROLE_IDS
            }
            with mock.patch.object(
                module,
                "validate_asset_manifest",
                return_value=approved_assets,
            ):
                for path in evidence_paths:
                    with self.subTest(path=path.name, change="tampered"):
                        original = path.read_bytes()
                        path.write_bytes(original + b"tampered")
                        try:
                            with self.assertRaises(module.ProductionGateError):
                                module.require_pilot_gate(root)
                        finally:
                            path.write_bytes(original)
                    with self.subTest(path=path.name, change="missing"):
                        original = path.read_bytes()
                        path.unlink()
                        try:
                            with self.assertRaises(module.ProductionGateError):
                                module.require_pilot_gate(root)
                        finally:
                            path.write_bytes(original)

                original_gate = json.loads(
                    original_gate_bytes.decode("utf-8-sig")
                )
                stale_gate = copy.deepcopy(original_gate)
                stale_gate["composite_algorithm_version"] = "stale"
                gate_path.write_text(json.dumps(stale_gate), encoding="utf-8")
                with self.assertRaises(module.ProductionGateError):
                    module.require_pilot_gate(root)

                gate_path.write_bytes(b"{")
                with self.assertRaises(module.ProductionGateError):
                    module.require_pilot_gate(root)

                gate_path.write_bytes(original_gate_bytes)
                final_manifest = root / "scene_composites" / "manifest.json"
                final_manifest.write_text(
                    json.dumps({"scenes": [{"scene_id": "01"}]}),
                    encoding="utf-8",
                )
                self.assertEqual(
                    module.require_pilot_gate(root)["status"],
                    "approved",
                )

    def test_run_pilot_gate_does_not_approve_missing_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module.write_production(
                root,
                Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                460.18,
            )
            asset_manifest = root / "character_assets" / "manifest.json"
            asset_manifest.parent.mkdir()
            asset_manifest.write_text(
                json.dumps({"schema_version": 1, "assets": []}),
                encoding="utf-8",
            )
            write_pilot_identity_thresholds(root)

            def missing_output(
                evidence_root: Path,
                scene_id: str,
            ) -> dict[str, object]:
                evidence = write_pilot_scene_evidence(
                    evidence_root,
                    scene_id,
                    "approved",
                )
                if scene_id == "18":
                    (evidence_root / str(evidence["output"])).unlink()
                return evidence

            with mock.patch.object(
                module,
                "_run_pilot_scene",
                side_effect=missing_output,
            ), mock.patch.object(
                module,
                "validate_asset_manifest",
                return_value={
                    role_id: {"qa_status": "approved"}
                    for role_id in character_assets.ASSET_ROLE_IDS
                },
            ):
                with self.assertRaisesRegex(
                    module.ProductionGateError,
                    "output is missing",
                ):
                    module.run_pilot_gate(root)
            self.assertFalse((root / module.PILOT_GATE_PATH).exists())

    def test_run_pilot_gate_rejects_evidence_outside_production_root(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base_root = Path(directory)
            root = base_root / "production"
            outside = base_root / "outside.png"
            Image.new("RGB", (1920, 1080), (80, 90, 100)).save(outside)
            module.write_production(
                root,
                Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                460.18,
            )
            asset_manifest = root / "character_assets" / "manifest.json"
            asset_manifest.parent.mkdir()
            asset_manifest.write_text(
                json.dumps({"schema_version": 1, "assets": []}),
                encoding="utf-8",
            )
            write_pilot_identity_thresholds(root)

            def escaped_output(
                evidence_root: Path,
                scene_id: str,
            ) -> dict[str, object]:
                evidence = write_pilot_scene_evidence(
                    evidence_root,
                    scene_id,
                    "approved",
                )
                if scene_id == "18":
                    evidence["output"] = str(outside)
                    evidence["output_sha256"] = hashlib.sha256(
                        outside.read_bytes()
                    ).hexdigest()
                return evidence

            with mock.patch.object(
                module,
                "_run_pilot_scene",
                side_effect=escaped_output,
            ), mock.patch.object(
                module,
                "validate_asset_manifest",
                return_value={
                    role_id: {"qa_status": "approved"}
                    for role_id in character_assets.ASSET_ROLE_IDS
                },
            ):
                with self.assertRaisesRegex(
                    module.ProductionGateError,
                    "outside the production root",
                ):
                    module.run_pilot_gate(root)
            self.assertFalse((root / module.PILOT_GATE_PATH).exists())

    def test_c_manifest_references_approved_scene_keyframes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module.write_production(
                root,
                Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                460.18,
            )
            with (root / "shots.csv").open(
                encoding="utf-8-sig", newline=""
            ) as handle:
                shots = {row["shot_id"]: row for row in csv.DictReader(handle)}
            with (root / "keyframes.csv").open(
                encoding="utf-8-sig", newline=""
            ) as handle:
                scene_names = {
                    row["scene_id"]: row["name"]
                    for row in csv.DictReader(handle)
                }
            with (root / "video_C_v2.csv").open(
                encoding="utf-8-sig", newline=""
            ) as handle:
                c_rows = list(csv.DictReader(handle))

            self.assertEqual(
                [row["name"] for row in c_rows],
                list(module.EXPECTED_C_SHOTS),
            )
            for row in c_rows:
                scene_id = shots[row["name"]]["scene_id"]
                self.assertEqual(
                    row["ref_image"],
                    f"keyframes/{scene_names[scene_id]}.png",
                )
            self.assertEqual(
                {shots[row["name"]]["scene_id"] for row in c_rows},
                {
                    "01", "02", "08", "10", "12", "15", "19",
                    "20", "21", "23", "24", "27", "33", "35",
                    "36", "38", "40", "41", "43", "45", "48",
                    "57", "60",
                },
            )
            self.assertEqual(
                len({row["ref_image"] for row in c_rows}),
                23,
            )

    def test_write_production_locks_the_exact_timeline_contract(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report = module.write_production(
                root,
                Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                460.18,
            )
            self.assertEqual(report["keyframes"], 60)
            self.assertEqual(report["shots"], 75)
            self.assertEqual(report["video_C"], 25)
            self.assertEqual(report["local_shots"], 50)
            self.assertEqual(report["duration"], 460.18)
            manifest = (root / "video_C_v2.csv").read_text(
                encoding="utf-8-sig"
            )
            self.assertEqual(manifest.count("609_s"), 25)
            self.assertNotIn("quality_v1/keyframes", manifest)

            with self.assertRaisesRegex(ValueError, "460.18"):
                module.write_production(
                    root / "drifted",
                    Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                    Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                    460.17,
                )

    def test_c_manifest_maps_to_approved_scene_paths_and_ids(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module.write_production(
                root,
                Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                460.18,
            )
            with (root / "shots.csv").open(
                encoding="utf-8-sig", newline=""
            ) as handle:
                shot_scene_ids = {
                    row["shot_id"]: row["scene_id"]
                    for row in csv.DictReader(handle)
                }
            with (root / "keyframes.csv").open(
                encoding="utf-8-sig", newline=""
            ) as handle:
                keyframes = list(csv.DictReader(handle))

            approved_scenes = []
            for row in keyframes:
                image_path = root / "keyframes" / f"{row['name']}.png"
                image_path.parent.mkdir(parents=True, exist_ok=True)
                image_path.write_bytes(row["scene_id"].encode("ascii"))
                image_sha256 = hashlib.sha256(
                    image_path.read_bytes()
                ).hexdigest()
                approved_scenes.append(
                    {
                        "scene_id": row["scene_id"],
                        "name": row["name"],
                        "path": str(image_path.resolve()),
                        "sha256": image_sha256,
                        "keyframe_sha256": image_sha256,
                        "status": "approved",
                        "approval_source": "automatic",
                        "base_image": str(image_path.resolve()),
                        "base_sha256": image_sha256,
                        "plan": str(image_path.resolve()),
                        "plan_sha256": image_sha256,
                        "asset_hashes": {
                            "fixture": {
                                "cache_key": "b" * 64,
                                "asset_sha256": "c" * 64,
                                "cutout_sha256": "c" * 64,
                                "matte_sha256": "d" * 64,
                                "raw_sha256": "e" * 64,
                            }
                        },
                        "composite_report": str(image_path.resolve()),
                        "composite_report_sha256": image_sha256,
                    }
                )
            approved = {
                "schema_version": 2,
                "identity_manifest_sha256": "a" * 64,
                "composite_manifest_sha256": "f" * 64,
                "scenes": approved_scenes,
            }
            approved_path = root / "approved_keyframes.json"
            approved_path.write_text(
                json.dumps(approved),
                encoding="utf-8",
            )

            tasks = video_module.load_tasks(
                root / "video_C_v2.csv",
                root / "clips",
            )
            gated = video_module._gate_approved_tasks(tasks, approved_path)
            scene_ids = video_module._approved_scene_ids_for_tasks(
                gated,
                approved,
            )

            self.assertEqual(
                [task.name for task in gated],
                list(module.EXPECTED_C_SHOTS),
            )
            self.assertEqual(
                scene_ids,
                {
                    name: shot_scene_ids[name]
                    for name in module.EXPECTED_C_SHOTS
                },
            )

    def test_all_60_keyframes_require_distinct_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scenes = []
            asset_records = {}
            for index in range(1, 61):
                scene_id = f"{index:02d}"
                image = root / "keyframes" / f"scene_{scene_id}.png"
                base = root / "v1" / f"scene_{scene_id}.png"
                plan = (
                    root
                    / "scene_composites"
                    / "plans"
                    / f"{scene_id}.json"
                )
                report = (
                    root
                    / "scene_composites"
                    / "reports"
                    / f"{scene_id}.json"
                )
                for path in (image, base, plan, report):
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(f"{path.name}:{index}".encode("utf-8"))
                image_sha256 = hashlib.sha256(image.read_bytes()).hexdigest()
                base_sha256 = hashlib.sha256(base.read_bytes()).hexdigest()
                plan_sha256 = hashlib.sha256(plan.read_bytes()).hexdigest()
                report_sha256 = hashlib.sha256(report.read_bytes()).hexdigest()
                scenes.append(
                    {
                        "scene_id": scene_id,
                        "path": str(image.resolve()),
                        "sha256": image_sha256,
                        "status": "approved",
                        "base_image": str(base.resolve()),
                        "base_sha256": base_sha256,
                        "plan": str(plan.resolve()),
                        "plan_sha256": plan_sha256,
                        "composite_report": str(report.resolve()),
                        "composite_report_sha256": report_sha256,
                    }
                )
                asset_records[scene_id] = {
                    "scene_id": scene_id,
                    "status": "approved",
                    "output": str(image.relative_to(root)),
                    "output_sha256": image_sha256,
                    "base_image": str(base.relative_to(root)),
                    "base_sha256": base_sha256,
                    "plan": str(plan.relative_to(root)),
                    "plan_sha256": plan_sha256,
                    "composite_report": str(report.relative_to(root)),
                    "composite_report_sha256": report_sha256,
                }
            composite_manifest = root / "scene_composites" / "manifest.json"
            composite_manifest.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "scenes": list(asset_records.values()),
                    }
                ),
                encoding="utf-8",
            )
            approved = {
                "schema_version": 2,
                "identity_manifest_sha256": "a" * 64,
                "composite_manifest_sha256": hashlib.sha256(
                    composite_manifest.read_bytes()
                ).hexdigest(),
                "scenes": scenes,
            }
            path = root / "keyframes" / "qa" / "approved_keyframes.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(approved), encoding="utf-8")
            pilot_records = [
                {
                    "scene_id": scene["scene_id"],
                    "output": (
                        f"keyframes/scene_{scene['scene_id']}.png"
                    ),
                    "output_sha256": scene["sha256"],
                    "plan": (
                        f"scene_composites/plans/{scene['scene_id']}.json"
                    ),
                    "plan_sha256": scene["plan_sha256"],
                    "base_image": f"v1/scene_{scene['scene_id']}.png",
                    "base_sha256": scene["base_sha256"],
                }
                for scene in scenes
                if scene["scene_id"] in module.PILOT_SCENES
            ]

            with mock.patch.object(
                module,
                "require_pilot_gate",
                return_value={
                    "status": "approved",
                    "scene_ids": ["18", "45", "58"],
                    "scenes": pilot_records,
                    "identity_qa_evidence": {
                        "identity_manifest_sha256": "a" * 64
                    },
                },
            ), mock.patch.object(
                module.composite_scene_assets,
                "validate_composite_manifest",
                return_value=asset_records,
            ):
                self.assertEqual(
                    len(module.require_all_keyframes_approved(root)["scenes"]),
                    60,
                )
                approved.pop("identity_manifest_sha256")
                path.write_text(json.dumps(approved), encoding="utf-8")
                with self.assertRaisesRegex(
                    module.ProductionGateError,
                    "identity manifest",
                ):
                    module.require_all_keyframes_approved(root)
                approved["identity_manifest_sha256"] = "a" * 64
                approved["identity_manifest_sha256"] = "b" * 64
                path.write_text(json.dumps(approved), encoding="utf-8")
                with self.assertRaisesRegex(
                    module.ProductionGateError,
                    "identity manifest",
                ):
                    module.require_all_keyframes_approved(root)
                approved["identity_manifest_sha256"] = "a" * 64
                approved["scenes"][59]["sha256"] = approved["scenes"][58][
                    "sha256"
                ]
                path.write_text(json.dumps(approved), encoding="utf-8")
                with self.assertRaisesRegex(
                    module.ProductionGateError,
                    "distinct SHA-256",
                ):
                    module.require_all_keyframes_approved(root)

    def test_unique_single_role_reference_keys_do_not_collide(self) -> None:
        single_scene_keys = {
            member.role_id: module.reference_key(scene_id)
            for scene_id in module.CAST_BY_SCENE
            for member in module.CAST_BY_SCENE[scene_id].members
            if len(module.CAST_BY_SCENE[scene_id].members) == 1
        }
        self.assertEqual(
            single_scene_keys,
            {
                role_id: role_id
                for role_id in single_scene_keys
            },
        )

    def test_write_production_does_not_emit_reference_boards(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module.write_production(
                root,
                Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                460.18,
            )
            with (root / "keyframes.csv").open(
                encoding="utf-8-sig", newline=""
            ) as handle:
                keyframes = list(csv.DictReader(handle))
            single_keyframes = {
                json.loads(row["cast_json"])[0]["role_id"]: row
                for row in keyframes
                if len(json.loads(row["cast_json"])) == 1
            }
            self.assertEqual(
                set(single_keyframes),
                {"xia_yan", "zeng_xian", "jiajing", "yan_song", "lu_bing", "chou_luan"},
            )
            self.assertFalse((root / "references").exists())
            self.assertTrue(
                all("ref_image" not in keyframe for keyframe in keyframes)
            )

    def test_generated_single_role_references_use_exact_keys(self) -> None:
        roles = (
            "yan_song",
            "yan_shifan",
            "lu_bing",
            "xia_yan",
            "zeng_xian",
            "jiajing",
            "chou_luan",
        )
        reused_board = None
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            identity_dir = root / "identity"
            heads = identity_dir / "canonical_heads"
            heads.mkdir(parents=True)
            for role_id in roles:
                Image.new("RGB", (350, 467), "white").save(
                    heads / f"{role_id}.png"
                )
            Image.new("RGB", (350, 467), "white").save(heads / "zhang_cong.png")
            manifest = identity_dir / "identity_manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        "roles": [
                            {
                                "role_id": role_id,
                                "canonical_head": f"canonical_heads/{role_id}.png",
                            }
                            for role_id in roles
                        ]
                    }
                ),
                encoding="utf-8",
            )
            output_dir = root / "references"
            output_dir.mkdir()

            generated = module.build_reference_sheets(manifest, output_dir)
            records = {
                record["reference_key"]: record
                for record in generated["references"]
            }
            for role_id in (
                "xia_yan",
                "zeng_xian",
                "jiajing",
                "yan_song",
                "lu_bing",
                "chou_luan",
            ):
                output = output_dir / f"{role_id}.png"
                source = heads / f"{role_id}.png"
                self.assertTrue(output.is_file())
                self.assertEqual(output.read_bytes(), source.read_bytes())
                self.assertEqual(records[role_id]["path"], f"references/{role_id}.png")
                self.assertFalse(
                    (
                        output_dir
                        / (
                            f"{role_id}_"
                            f"{character_assets.ASSET_STAGE_IDS[role_id]}.png"
                        )
                    ).exists()
                )
                self.assertNotIn("reused_from", records[role_id])
            self.assertNotIn("reused_from", records["yan_shifan__yan_song"])

    def test_zhang_cong_head_manifest_resolves_global_portrait(self) -> None:
        from scripts import generate_images as image_module

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module.write_production(
                root,
                Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                460.18,
            )
            task = image_module.load_tasks(
                root / "identity" / "zhang_cong_head.csv",
                root / "generated",
            )[0]
            self.assertEqual(task.name, "zhang_cong_elder")
            self.assertEqual(
                task.ref_image.resolve(),
                identity_qa.pinned_source_path().resolve(),
            )

    def test_zhang_cong_global_source_is_pinned(self) -> None:
        root = Path(".")
        bible = json.loads(
            portrait_assets.resolve_asset(
                "character_refs/_character_bible.json",
                root=root,
            ).read_text(encoding="utf-8")
        )
        wikimedia = json.loads(
            portrait_assets.resolve_asset(
                "character_refs/_wikimedia_manifest.json",
                root=root,
            ).read_text(encoding="utf-8")
        )
        role = bible["roles"]["zhang_cong"]
        self.assertEqual(
            role,
            {
                "display_name": "张璁",
                "first_episode": 609,
                "reference_status": "confirmed portrait",
                "reference_file": "character_refs/zhang_cong_portrait.jpg",
                "reference_url": "https://upload.wikimedia.org/wikipedia/commons/f/fb/"
                "Zhang_Cong_%28cropped%29.jpg",
                "identity_dna": "清瘦长脸，高额，细直眉，窄长眼，鼻梁挺直，薄唇，神情严峻而克制",
                "costume": "黑色明代纱帽，深青或暗红官袍，简素圆领，腰间窄革带",
                "archetype": "以礼法压人的资深阁臣，冷静强势",
                "stages": {
                    "elder": {
                        "label": "老年",
                        "age": "late 60s",
                        "prompt": "late 60s, sparse grey moustache and narrow grey beard, "
                        "austere senior minister",
                    }
                },
            },
        )
        self.assertEqual(role["first_episode"], 609)
        self.assertEqual(role["reference_file"], "character_refs/zhang_cong_portrait.jpg")
        self.assertIn("elder", role["stages"])
        item = next(entry for entry in wikimedia if entry["role"] == "zhang_cong")
        self.assertEqual(item["license"], "Public domain via Wikimedia Commons")
        self.assertEqual(item["width"], 350)
        self.assertEqual(item["height"], 467)
        self.assertEqual(item["bytes"], 30996)
        self.assertEqual(
            item["sha256"],
            "8dfb2394d27cd658446cc77e8a6bb98ca163bb6102bf0774e9778746504ddc5a",
        )
        portrait_path = portrait_assets.resolve_asset(
            role["reference_file"],
            root=root,
        )
        with Image.open(portrait_path) as portrait:
            self.assertEqual(portrait.size, (350, 467))
        portrait_bytes = portrait_path.read_bytes()
        self.assertEqual(len(portrait_bytes), 30996)
        self.assertEqual(
            hashlib.sha256(portrait_bytes).hexdigest(),
            "8dfb2394d27cd658446cc77e8a6bb98ca163bb6102bf0774e9778746504ddc5a",
        )
        self.assertEqual(item["bytes"], len(portrait_bytes))
        self.assertEqual(item["sha256"], hashlib.sha256(portrait_bytes).hexdigest())

    def test_head_manifest_preserves_global_manifest_hash(self) -> None:
        global_manifest = portrait_assets.resolve_asset(
            "ai_manifests/character_reference_heads.csv"
        )
        bytes_before = global_manifest.read_bytes()
        hash_before = hashlib.sha256(
            bytes_before.replace(b"\r\n", b"\n")
        ).hexdigest()
        self.assertEqual(len(hash_before), 64)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "identity" / "zhang_cong_head.csv"
            module.write_zhang_cong_head_manifest(global_manifest, output)
            hash_after = hashlib.sha256(
                global_manifest.read_bytes().replace(b"\r\n", b"\n")
            ).hexdigest()
            task = image_module_load_task(output)
            self.assertEqual(global_manifest.read_bytes(), bytes_before)
            self.assertEqual(hash_after, hash_before)
            self.assertEqual(
                task.ref_image.resolve(),
                identity_qa.pinned_source_path().resolve(),
            )

    def test_head_manifest_preserves_source_bound_generation_prompt(self) -> None:
        global_manifest = portrait_assets.resolve_asset(
            "ai_manifests/character_reference_heads.csv"
        )
        with tempfile.TemporaryDirectory() as directory:
            output = (
                Path(directory)
                / "identity"
                / "zhang_cong_head.csv"
            )

            module.write_zhang_cong_head_manifest(global_manifest, output)
            task = image_module_load_task(output)

            self.assertIn("reference only", task.prompt.lower())
            self.assertIn("preserve facial anatomy", task.prompt.lower())
            self.assertIn("do not copy", task.prompt.lower())
            self.assertIn("composition", task.negative_prompt.lower())

    def test_head_manifest_reference_survives_directory_alias(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = (
                root
                / "worktrees"
                / "wt"
                / "ming"
                / "character_refs"
                / "zhang_cong_portrait.jpg"
            )
            source.parent.mkdir(parents=True)
            shutil.copyfile(
                identity_qa.pinned_source_path(),
                source,
            )
            global_manifest = root / "global.csv"
            with global_manifest.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=(
                        "name",
                        "prompt",
                        "size",
                        "negative_prompt",
                        "ref_image",
                    ),
                )
                writer.writeheader()
                writer.writerow(
                    {
                        "name": "zhang_cong_elder",
                        "prompt": "placeholder",
                        "size": "16*9",
                        "negative_prompt": "",
                        "ref_image": str(source),
                    }
                )

            physical_production = root / "ming" / "productions"
            physical_production.mkdir(parents=True)
            aliased_production = (
                root
                / "worktrees"
                / "wt"
                / "ming"
                / "productions"
            )
            os.symlink(
                physical_production,
                aliased_production,
                target_is_directory=True,
            )
            output = (
                aliased_production
                / "609_quality_v2"
                / "identity"
                / "zhang_cong_head.csv"
            )

            module.write_zhang_cong_head_manifest(global_manifest, output)
            task = image_module_load_task(output)

            self.assertEqual(task.ref_image.resolve(), source.resolve())

    def test_identity_command_writes_only_referenced_boards(self) -> None:
        module.identity_qa = identity_qa
        try:
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                identity_dir = root / "identity"
                heads = identity_dir / "canonical_heads"
                heads.mkdir(parents=True)
                rows = []
                for role_id in character_assets.ASSET_STAGE_IDS:
                    head = heads / f"{role_id}.png"
                    Image.new("RGB", (512, 512), (40, 40, 40)).save(head)
                    rows.append(
                        {
                            "role_id": role_id,
                            "display_name": role_id,
                            "stage_id": character_assets.ASSET_STAGE_IDS[role_id],
                            "source_status": "existing_stylized_head",
                            "source_portrait": "",
                            "source_sha256": "",
                            "source_portrait_sha256": "",
                            "canonical_head": f"canonical_heads/{role_id}.png",
                            "canonical_head_sha256": hashlib.sha256(
                                head.read_bytes()
                            ).hexdigest(),
                            "face_crop": f"face_crops/{role_id}.png",
                            "face_crop_sha256": "",
                            "approved_at": "2026-11-29T20:00:00+08:00",
                        }
                    )
                (identity_dir / "identity_manifest.json").write_text(
                    json.dumps({"schema_version": 1, "roles": rows}),
                    encoding="utf-8",
                )
                with mock.patch.object(
                    module.identity_qa,
                    "build_identity_baseline",
                    return_value={"status": "complete"},
                ):
                    report = module.run_identity_command(root, Path("models"))
                manifest = json.loads(
                    (root / "references" / "_reference_manifest.json").read_text(
                        encoding="utf-8-sig"
                    )
                )
                self.assertEqual(
                    len(report["references"]["references"]),
                    len(manifest["references"]),
                )
                self.assertGreaterEqual(
                    len(report["references"]["references"]),
                    18,
                )
                self.assertFalse((root / "references" / "08.png").exists())
                for item in manifest["references"]:
                    self.assertFalse(item["role_ids"] == [])
                    self.assertTrue((root / item["path"]).is_file())
                    with Image.open(root / item["path"]) as image:
                        if len(item["role_ids"]) == 1:
                            source = heads / f"{item['role_ids'][0]}.png"
                            with Image.open(source) as source_image:
                                self.assertEqual(image.size, source_image.size)
                        else:
                            self.assertEqual(item["width"], 1920)
                            self.assertEqual(item["height"], 1080)
                            self.assertEqual(image.size, (1920, 1080))
                self.assertEqual(
                    hashlib.sha256((root / item["path"]).read_bytes()).hexdigest(),
                    item["sha256"],
                )
        finally:
            module.identity_qa = None

    def test_identity_command_lazily_resolves_identity_qa(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            original = module.identity_qa
            module.identity_qa = None
            try:
                with (
                    mock.patch.object(
                        identity_qa,
                        "build_identity_baseline",
                        return_value={"status": "complete"},
                    ) as baseline,
                    mock.patch.object(
                        module,
                        "build_reference_sheets",
                        return_value={"references": []},
                    ) as references,
                    mock.patch.object(module, "_atomic_json") as atomic_json,
                ):
                    report = module.run_identity_command(
                        Path(directory), Path("models")
                    )
                baseline.assert_called_once_with(
                    module.GLOBAL_HEAD_MANIFEST,
                    Path("models"),
                    Path(directory) / "identity",
                    zhang_cong_head=(
                        module.REPOSITORY_ROOT
                        / "assets"
                        / "character_heads"
                        / "zhang_cong_elder.png"
                    ),
                    zhang_cong_approval=(
                        Path(directory)
                        / "identity"
                        / "zhang_cong_head_approval.json"
                    ),
                )
                references.assert_called_once_with(
                    Path(directory) / "identity" / "identity_manifest.json",
                    Path(directory) / "references",
                )
                self.assertEqual(report["baseline"], {"status": "complete"})
                self.assertEqual(report["references"], {"references": []})
                atomic_json.assert_called_once()
            finally:
                module.identity_qa = original

    def test_zhang_cong_approval_records_generated_head_hash(self) -> None:
        original = module.identity_qa
        module.identity_qa = identity_qa
        try:
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                head = root / "zhang_cong_elder.png"
                approval = root / "zhang_cong_head_approval.json"
                Image.new("RGB", (1312, 736), (90, 70, 50)).save(head)

                report = module.write_zhang_cong_approval(
                    head,
                    approval,
                    operator="identity-reviewer",
                    reason="features match the pinned historical portrait",
                    approved_at="2026-11-29T22:00:00+08:00",
                )

                persisted = json.loads(approval.read_text(encoding="utf-8"))
                self.assertEqual(persisted, report)
                self.assertEqual(
                    persisted["canonical_head_sha256"],
                    hashlib.sha256(head.read_bytes()).hexdigest(),
                )
                self.assertEqual(
                    persisted["source_portrait_sha256"],
                    identity_qa.ZHANG_CONG_PINNED_SOURCE["sha256"],
                )
        finally:
            module.identity_qa = original

    def test_approve_zhang_cli_resolves_sibling_module_in_direct_execution(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            head = root / "zhang_cong_elder.png"
            Image.new("RGB", (1312, 736), (90, 70, 50)).save(head)
            production = root / "production"

            result = subprocess.run(
                [
                    sys.executable,
                    str(Path("scripts/build_609_quality_v2.py").resolve()),
                    "approve-zhang",
                    "--root",
                    str(production),
                    "--head",
                    str(head),
                    "--operator",
                    "identity-reviewer",
                    "--reason",
                    "features match the pinned historical portrait",
                    "--approved-at",
                    "2026-11-29T22:00:00+08:00",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            approval = (
                production / "identity" / "zhang_cong_head_approval.json"
            )
            persisted = json.loads(approval.read_text(encoding="utf-8"))
            self.assertEqual(
                persisted["canonical_head_sha256"],
                hashlib.sha256(head.read_bytes()).hexdigest(),
            )
            self.assertEqual(
                persisted["source_portrait_sha256"],
                identity_qa.ZHANG_CONG_PINNED_SOURCE["sha256"],
            )

    def test_identity_command_blocks_pending_baseline_before_references(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            try:
                module.identity_qa = identity_qa
                with mock.patch.object(
                    module.identity_qa,
                    "build_identity_baseline",
                    return_value={
                        "status": "runtime_pending",
                        "roles": [
                            {
                                "role_id": "zhang_cong",
                                "source_status": "runtime_pending",
                            }
                        ],
                    },
                ):
                    with self.assertRaisesRegex(
                        RuntimeError,
                        "identity baseline is not complete",
                    ):
                        module.run_identity_command(root, Path("models"))
                self.assertFalse(
                    (root / "identity" / "identity_manifest.json").exists()
                )
                self.assertFalse(
                    (root / "references" / "_reference_manifest.json").exists()
                )
                self.assertFalse(
                    (root / "identity" / "_identity_build_report.json").exists()
                )
            finally:
                module.identity_qa = None

    def test_write_production_preserves_global_manifest_hash(self) -> None:
        global_manifest = portrait_assets.resolve_asset(
            "ai_manifests/character_reference_heads.csv"
        )
        hash_before = hashlib.sha256(global_manifest.read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            module.write_production(
                Path(directory),
                Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                460.18,
            )
            self.assertEqual(
                hashlib.sha256(global_manifest.read_bytes()).hexdigest(),
                hash_before,
            )

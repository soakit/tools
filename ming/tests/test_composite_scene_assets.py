from __future__ import annotations

import copy
import errno
import hashlib
import importlib.util
import json
import math
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw

from scripts import character_assets
from scripts import composite_scene_assets as module
from scripts import identity_qa
from scripts.build_609_quality_v2 import C, S, CAST_BY_SCENE
from scripts.portrait_assets import portrait_library_root


_CHARACTER_TEST_HELPER = (
    portrait_library_root() / "tests" / "test_character_assets.py"
)
_CHARACTER_TEST_SPEC = importlib.util.spec_from_file_location(
    "portrait_test_character_assets",
    _CHARACTER_TEST_HELPER,
)
if _CHARACTER_TEST_SPEC is None or _CHARACTER_TEST_SPEC.loader is None:
    raise ImportError(
        f"cannot load character test helper: {_CHARACTER_TEST_HELPER}"
    )
_CHARACTER_TEST_MODULE = importlib.util.module_from_spec(_CHARACTER_TEST_SPEC)
_CHARACTER_TEST_SPEC.loader.exec_module(_CHARACTER_TEST_MODULE)
write_valid_manifest = _CHARACTER_TEST_MODULE.write_valid_manifest


def detection(
    left: float,
    top: float,
    width: float,
    height: float,
) -> identity_qa.FaceDetection:
    return identity_qa.FaceDetection(
        bbox=(left, top, left + width, top + height),
        landmarks=(
            (left + width * 0.25, top + height * 0.25),
            (left + width * 0.75, top + height * 0.25),
            (left + width * 0.50, top + height * 0.50),
            (left + width * 0.30, top + height * 0.75),
            (left + width * 0.70, top + height * 0.75),
        ),
        score=0.99,
    )


def detection_from_bbox(
    bbox: tuple[float, float, float, float],
) -> identity_qa.FaceDetection:
    left, top, right, bottom = bbox
    return detection(left, top, right - left, bottom - top)


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def artifact_snapshot(production_root: Path) -> dict[str, str | None]:
    roots = (
        production_root / "scene_composites" / "layers",
        production_root / "scene_composites" / "reports",
        production_root / "keyframes",
    )
    paths = [production_root / "scene_composites" / "manifest.json"]
    for root in roots:
        if root.is_dir():
            paths.extend(path for path in root.rglob("*") if path.is_file())
    return {
        path.relative_to(production_root).as_posix(): (
            file_sha256(path) if path.is_file() else None
        )
        for path in paths
    }


def write_plan_context(root: Path) -> tuple[
    Path,
    Path,
    dict[str, object],
    dict[str, dict[str, object]],
]:
    manifest, manifest_value = write_valid_manifest(root)
    source_bbox = [400, 100, 1200, 900]
    source_landmarks = [
        [600, 300],
        [1000, 300],
        [800, 500],
        [640, 700],
        [960, 700],
    ]
    for entry in manifest_value["assets"]:
        rewrite_source_face_evidence(
            manifest,
            manifest_value,
            str(entry["role_id"]),
            source_bbox,
            source_landmarks,
        )
    rewrite_cutout_alpha(
        manifest,
        manifest_value,
        "zeng_xian",
        (300, 80, 1400, 1000),
    )
    manifest.write_text(json.dumps(manifest_value), encoding="utf-8")
    assets = character_assets.validate_asset_manifest(manifest)

    base = root / "productions" / "609_quality_v1" / "keyframes" / "18.png"
    base.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (1920, 1080), (180, 170, 150)).save(base)
    plan = module.build_scene_plan(
        "18",
        base,
        CAST_BY_SCENE["18"],
        assets,
        [detection(700, 200, 320, 320)],
        assets_manifest=manifest,
    )
    plan_path = root / "productions" / "609_quality_v2" / "scene_composites" / "plans" / "18.json"
    plan = module.write_scene_plan(plan_path, plan)
    return plan_path, manifest, plan, assets


def rewrite_cutout_alpha(
    manifest_path: Path,
    manifest_value: dict[str, object],
    role_id: str,
    bbox: tuple[int, int, int, int],
) -> None:
    assets = manifest_value["assets"]
    if not isinstance(assets, list):
        raise AssertionError("test manifest assets must be a list")
    entry = next(
        item
        for item in assets
        if isinstance(item, dict) and item.get("role_id") == role_id
    )
    cutout_path = manifest_path.parent / str(entry["cutout"])
    with Image.open(cutout_path) as image:
        cutout = image.convert("RGBA")
    mask = Image.new("L", cutout.size, 0)
    ImageDraw.Draw(mask).rectangle(
        (bbox[0], bbox[1], bbox[2] - 1, bbox[3] - 1),
        fill=255,
    )
    cutout.putalpha(mask)
    cutout.save(cutout_path)
    mask.close()
    cutout.close()

    cutout_digest = file_sha256(cutout_path)
    entry["cutout_sha256"] = cutout_digest

    qa_path = manifest_path.parent / str(entry["qa_report"])
    qa_report = json.loads(qa_path.read_text(encoding="utf-8"))
    qa_report["cutout_sha256"] = cutout_digest
    structure = qa_report.get("structure")
    if isinstance(structure, dict):
        structure["cutout_sha256"] = cutout_digest
    qa_path.write_text(json.dumps(qa_report), encoding="utf-8")
    entry["qa_report_sha256"] = file_sha256(qa_path)

    approval_path = manifest_path.parent / str(entry["approval"])
    approval = json.loads(approval_path.read_text(encoding="utf-8"))
    approval["cutout_sha256"] = cutout_digest
    approval["qa_report_sha256"] = entry["qa_report_sha256"]
    approval_path.write_text(json.dumps(approval), encoding="utf-8")
    entry["approval_sha256"] = file_sha256(approval_path)


def perturb_matte_alpha(
    manifest_path: Path,
    manifest_value: dict[str, object],
    role_id: str,
) -> None:
    assets = manifest_value["assets"]
    if not isinstance(assets, list):
        raise AssertionError("test manifest assets must be a list")
    entry = next(
        item
        for item in assets
        if isinstance(item, dict) and item.get("role_id") == role_id
    )
    cutout_path = manifest_path.parent / str(entry["cutout"])
    matte_path = manifest_path.parent / str(entry["matte"])
    with Image.open(cutout_path) as image:
        matte = image.convert("RGBA").getchannel("A")
    matte.putpixel((0, 0), 255 if matte.getpixel((0, 0)) == 0 else 0)
    matte.save(matte_path)
    matte.close()

    matte_digest = file_sha256(matte_path)
    entry["matte_sha256"] = matte_digest
    qa_path = manifest_path.parent / str(entry["qa_report"])
    qa_report = json.loads(qa_path.read_text(encoding="utf-8"))
    qa_report["matte_sha256"] = matte_digest
    qa_path.write_text(json.dumps(qa_report), encoding="utf-8")
    entry["qa_report_sha256"] = file_sha256(qa_path)

    approval_path = manifest_path.parent / str(entry["approval"])
    approval = json.loads(approval_path.read_text(encoding="utf-8"))
    approval["matte_sha256"] = matte_digest
    approval["qa_report_sha256"] = entry["qa_report_sha256"]
    approval_path.write_text(json.dumps(approval), encoding="utf-8")
    entry["approval_sha256"] = file_sha256(approval_path)


def rewrite_source_face_evidence(
    manifest_path: Path,
    manifest_value: dict[str, object],
    role_id: str,
    bbox: list[float],
    landmarks: list[list[float]],
) -> None:
    assets = manifest_value["assets"]
    if not isinstance(assets, list):
        raise AssertionError("test manifest assets must be a list")
    entry = next(
        item
        for item in assets
        if isinstance(item, dict) and item.get("role_id") == role_id
    )
    entry.pop("face_bbox", None)
    entry.pop("face_landmarks", None)

    qa_path = manifest_path.parent / str(entry["qa_report"])
    qa_report = json.loads(qa_path.read_text(encoding="utf-8"))
    qa_report["structure"] = {
        "status": "approved",
        "issues": [],
        "face_bbox": list(bbox),
        "face_landmarks": [list(point) for point in landmarks],
        "cutout_sha256": entry["cutout_sha256"],
    }
    qa_path.write_text(json.dumps(qa_report), encoding="utf-8")
    entry["qa_report_sha256"] = file_sha256(qa_path)

    approval_path = manifest_path.parent / str(entry["approval"])
    approval = json.loads(approval_path.read_text(encoding="utf-8"))
    approval["qa_report_sha256"] = entry["qa_report_sha256"]
    approval_path.write_text(json.dumps(approval), encoding="utf-8")
    entry["approval_sha256"] = file_sha256(approval_path)


def clear_cutout_alpha(
    manifest_path: Path,
    manifest_value: dict[str, object],
    role_id: str,
) -> None:
    assets = manifest_value["assets"]
    if not isinstance(assets, list):
        raise AssertionError("test manifest assets must be a list")
    entry = next(
        item
        for item in assets
        if isinstance(item, dict) and item.get("role_id") == role_id
    )
    cutout_path = manifest_path.parent / str(entry["cutout"])
    with Image.open(cutout_path) as image:
        cutout = image.convert("RGBA")
    cutout.putalpha(Image.new("L", cutout.size, 0))
    cutout.save(cutout_path)
    cutout.close()

    cutout_digest = file_sha256(cutout_path)
    entry["cutout_sha256"] = cutout_digest
    qa_path = manifest_path.parent / str(entry["qa_report"])
    qa_report = json.loads(qa_path.read_text(encoding="utf-8"))
    qa_report["cutout_sha256"] = cutout_digest
    structure = qa_report.get("structure")
    if isinstance(structure, dict):
        structure["cutout_sha256"] = cutout_digest
    qa_path.write_text(json.dumps(qa_report), encoding="utf-8")
    entry["qa_report_sha256"] = file_sha256(qa_path)

    approval_path = manifest_path.parent / str(entry["approval"])
    approval = json.loads(approval_path.read_text(encoding="utf-8"))
    approval["cutout_sha256"] = cutout_digest
    approval["qa_report_sha256"] = entry["qa_report_sha256"]
    approval_path.write_text(json.dumps(approval), encoding="utf-8")
    entry["approval_sha256"] = file_sha256(approval_path)


class CompositePlanTests(unittest.TestCase):
    def test_similarity_transform_is_uniform_scale_rotation_translation(self) -> None:
        source = np.array(
            [[10, 20], [100, 25], [50, 90], [20, 150], [140, 140]],
            dtype=np.float64,
        )
        angle = math.radians(17)
        rotation = np.array(
            [[math.cos(angle), -math.sin(angle)], [math.sin(angle), math.cos(angle)]]
        )
        target = 0.8 * source @ rotation.T + np.array([125.0, 48.0])
        transform = module.estimate_similarity_transform(
            tuple(map(tuple, source)),
            tuple(map(tuple, target)),
        )
        predicted = transform.apply(source)
        np.testing.assert_allclose(predicted, target, atol=1e-8)
        self.assertAlmostEqual(transform.scale, 0.8, places=8)
        self.assertAlmostEqual(transform.rotation_degrees, 17.0, places=8)

    def test_face_transform_keeps_position_when_bbox_covers_face_core(self) -> None:
        source_bbox = [200.0, 100.0, 800.0, 800.0]
        target_bbox = [700.0, 100.0, 1100.0, 500.0]
        transform = module.estimate_face_transform(
            [
                (300.0, 250.0),
                (700.0, 250.0),
                (500.0, 450.0),
                (360.0, 650.0),
                (640.0, 650.0),
            ],
            [
                (760.0, 220.0),
                (940.0, 220.0),
                (850.0, 300.0),
                (790.0, 380.0),
                (910.0, 380.0),
            ],
            source_bbox,
            target_bbox,
        )

        self.assertFalse(
            module.transform_does_not_cover_target_face(
                transform,
                source_bbox,
                target_bbox,
            )
        )

    def test_prominence_sets_minimum_composite_face_scale(self) -> None:
        self.assertEqual(module.minimum_composite_scale("lead"), 0.62)
        self.assertEqual(module.minimum_composite_scale("support"), 0.60)
        self.assertEqual(module.minimum_composite_scale("background"), 0.50)
        self.assertEqual(
            module.minimum_composite_scale(
                "lead",
                scene_id="29",
                role_id="xia_yan",
            ),
            0.88,
        )
        self.assertEqual(
            module.minimum_composite_scale(
                "lead",
                scene_id="29",
                role_id="yan_song",
            ),
            0.62,
        )
        with self.assertRaisesRegex(ValueError, "prominence"):
            module.minimum_composite_scale("unknown")

    def test_partial_face_uses_target_native_scale_and_limited_color_match(
        self,
    ) -> None:
        self.assertEqual(
            module.effective_minimum_scale(
                "support",
                "partial",
                "20",
                "zeng_xian",
            ),
            0.0,
        )
        self.assertEqual(
            module.color_match_for_visibility("partial"),
            {"mode": "mean-shift", "max_shift": 12.0},
        )
        self.assertEqual(
            module.color_match_for_visibility("required"),
            {"mode": "mean-shift", "max_shift": 0.0},
        )

    def test_target_face_shrinks_when_source_cannot_cover_one_point_two_five(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _plan_path, manifest, plan, _assets = write_plan_context(root)
            manifest_value = json.loads(manifest.read_text(encoding="utf-8"))
            rewrite_source_face_evidence(
                manifest,
                manifest_value,
                "zeng_xian",
                [500, 100, 900, 600],
                [
                    [550, 250],
                    [850, 230],
                    [700, 350],
                    [620, 470],
                    [860, 440],
                ],
            )
            manifest.write_text(json.dumps(manifest_value), encoding="utf-8")
            assets = character_assets.validate_asset_manifest(manifest)
            plan = module.build_scene_plan(
                "18",
                Path(plan["base_image"]),
                S(C("zeng_xian")),
                assets,
                [detection(700, 150, 420, 420)],
                assets_manifest=manifest,
            )
            self.assertEqual(plan["status"], "ready", plan["issues"])
            slot = plan["slots"][0]
            source_height = (
                slot["source_face_bbox"][3] - slot["source_face_bbox"][1]
            )
            source_width = (
                slot["source_face_bbox"][2] - slot["source_face_bbox"][0]
            )
            target_height = (
                slot["target_face_bbox"][3] - slot["target_face_bbox"][1]
            )
            target_width = (
                slot["target_face_bbox"][2] - slot["target_face_bbox"][0]
            )
            self.assertGreaterEqual(source_height, 1.25 * target_height)
            self.assertGreaterEqual(source_width, 1.25 * target_width)
            self.assertAlmostEqual(source_width, 1.25 * target_width)
            matrix = np.asarray(slot["transform_matrix"], dtype=np.float64)
            source_center = np.asarray(
                (
                    (slot["source_face_bbox"][0] + slot["source_face_bbox"][2])
                    / 2.0,
                    (slot["source_face_bbox"][1] + slot["source_face_bbox"][3])
                    / 2.0,
                    1.0,
                )
            )
            target_center = np.asarray(
                (
                    (slot["target_face_bbox"][0] + slot["target_face_bbox"][2])
                    / 2.0,
                    (slot["target_face_bbox"][1] + slot["target_face_bbox"][3])
                    / 2.0,
                )
            )
            np.testing.assert_allclose(
                (matrix @ source_center)[:2],
                target_center,
                atol=1e-6,
            )

    def test_plans_use_final_1920x1080_coordinates(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _plan_path, manifest, _saved_plan, assets = write_plan_context(root)
            base = root / "unnormalized.png"
            Image.new("RGB", (2624, 1472), "white").save(base)
            plan = module.build_scene_plan(
                "18",
                base,
                S(C("zeng_xian")),
                assets,
                [detection(700, 150, 350, 350)],
                assets_manifest=manifest,
            )
            self.assertEqual(plan["target_dimensions"], [1920, 1080])
            self.assertEqual(plan["base_dimensions"], [2624, 1472])
            slot = plan["slots"][0]
            self.assertTrue(
                all(
                    0 <= value <= 1920
                    for point in slot["target_landmarks"]
                    for value in point[::2]
                )
            )

    def test_assignments_sort_cast_and_faces_without_reusing_detections(self) -> None:
        left = detection(100, 100, 200, 220)
        right = detection(800, 90, 190, 210)
        small_extra = detection(500, 500, 30, 40)
        assigned = module.assign_target_faces(
            [small_extra, right, left],
            CAST_BY_SCENE["45"],
        )
        self.assertEqual(assigned, [left, right])

        with self.assertRaisesRegex(module.CompositePlanError, "face count"):
            module.assign_target_faces([left], CAST_BY_SCENE["45"])
        with self.assertRaisesRegex(module.CompositePlanError, "duplicate"):
            module.assign_target_faces(
                [left, detection_from_bbox(left.bbox)],
                CAST_BY_SCENE["45"],
            )

    def test_target_face_is_shrunk_when_source_cannot_cover_1_25x(self) -> None:
        target = detection(500, 100, 900, 900)
        adjusted, changed = module.fit_target_face_to_source(
            target,
            [400, 100, 1200, 900],
        )

        self.assertTrue(changed)
        self.assertLessEqual(adjusted.bbox[3] - adjusted.bbox[1], 640.0)
        self.assertAlmostEqual(
            (adjusted.bbox[0] + adjusted.bbox[2]) / 2.0,
            (target.bbox[0] + target.bbox[2]) / 2.0,
        )

    def test_small_target_faces_do_not_receive_extra_feather(self) -> None:
        self.assertEqual(
            module.feather_for_target_face([900, 100, 1000, 220]),
            0.0,
        )
        self.assertEqual(
            module.feather_for_target_face([700, 100, 1050, 500]),
            module.DEFAULT_FEATHER_PX,
        )

    def test_small_target_faces_receive_larger_coverage_margin(self) -> None:
        self.assertEqual(
            module.face_coverage_safety_factor([900, 100, 1000, 220]),
            1.25,
        )
        self.assertEqual(
            module.face_coverage_safety_factor([700, 100, 1050, 500]),
            module.FACE_COVERAGE_SAFETY_FACTOR,
        )

    def test_extra_faces_without_extra_people_trigger_background_blur(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _plan_path, manifest, plan, assets = write_plan_context(root)
            built = module.build_scene_plan(
                "45",
                Path(plan["base_image"]),
                CAST_BY_SCENE["45"],
                assets,
                [
                    detection(100, 120, 220, 240),
                    detection(800, 100, 220, 240),
                    detection(1200, 500, 60, 70),
                ],
                assets_manifest=manifest,
            )

        self.assertEqual(
            built["background_treatment"],
            module.background_treatment_for_scene("58"),
        )

    def test_no_extra_people_scene_uses_blurred_background(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            _plan_path, _manifest, built, _assets = write_plan_context(
                Path(directory)
            )

        self.assertEqual(
            built["background_treatment"],
            module.background_treatment_for_scene("58"),
        )

    def test_hidden_scene_does_not_receive_background_blur(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _plan_path, manifest, initial, assets = write_plan_context(root)
            built = module.build_scene_plan(
                "60",
                Path(initial["base_image"]),
                CAST_BY_SCENE["60"],
                assets,
                [],
                assets_manifest=manifest,
            )

        self.assertEqual(built["background_treatment"], {"mode": "none"})
        self.assertEqual(built["slots"], [])

    def test_calibrated_scene_promotes_foreground_face_layer(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _plan_path, manifest, initial, assets = write_plan_context(root)
            built = module.build_scene_plan(
                "43",
                Path(initial["base_image"]),
                CAST_BY_SCENE["43"],
                assets,
                [
                    detection(700, 200, 320, 320),
                    detection(1500, 180, 180, 220),
                ],
                assets_manifest=manifest,
            )

        self.assertEqual(built["status"], "ready", built["issues"])
        z_indexes = {
            slot["role_id"]: slot["z_index"]
            for slot in built["slots"]
        }
        self.assertGreater(z_indexes["yan_song"], z_indexes["yan_shifan"])

    def test_hidden_cast_has_no_target_face_slots(self) -> None:
        face = detection(100, 100, 200, 220)
        self.assertEqual(
            module.assign_target_faces([face], CAST_BY_SCENE["02"]),
            [],
        )

    def test_normalization_center_crops_and_resizes_without_touching_v1(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory) / "base.png"
            Image.new("RGB", (2000, 1000), "white").save(base)
            before = file_sha256(base)

            normalized, metadata = module.normalize_base_image(base)
            try:
                self.assertEqual(normalized.size, (1920, 1080))
            finally:
                normalized.close()

            self.assertEqual(metadata["base_dimensions"], [2000, 1000])
            self.assertEqual(metadata["crop_box"], [111, 0, 1889, 1000])
            self.assertEqual(metadata["target_dimensions"], [1920, 1080])
            self.assertEqual(file_sha256(base), before)

    def test_ready_plan_contains_complete_hash_bound_slot_contract(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            _plan_path, manifest, plan, assets = write_plan_context(Path(directory))
            manifest_sha256 = file_sha256(manifest)

        self.assertEqual(plan["status"], "ready")
        self.assertEqual(plan["scene_id"], "18")
        self.assertEqual(plan["identity_visibility"], "required")
        self.assertEqual(plan["allowed_extra_people"], "none")
        self.assertEqual(plan["target_dimensions"], [1920, 1080])
        self.assertEqual(plan["asset_manifest_sha256"], manifest_sha256)
        self.assertEqual(len(plan["slots"]), 1)
        slot = plan["slots"][0]
        self.assertEqual(
            set(
                (
                    "role_id",
                    "asset_cache_key",
                    "asset_sha256",
                    "asset_manifest_sha256",
                    "qa_report_sha256",
                    "source_face_evidence_sha256",
                    "source_face_bbox",
                    "source_landmarks",
                    "target_face_bbox",
                    "target_landmarks",
                    "scale",
                    "minimum_scale",
                    "rotation_degrees",
                    "translate_x",
                    "translate_y",
                    "transform_centered",
                    "z_index",
                    "opacity",
                    "feather_px",
                    "color_match",
                    "coverage_polygons",
                )
            )
            - set(slot),
            set(),
        )
        self.assertEqual(slot["asset_cache_key"], assets["zeng_xian"]["cache_key"])
        self.assertEqual(
            slot["asset_sha256"],
            assets["zeng_xian"]["cutout_sha256"],
        )
        self.assertEqual(slot["asset_manifest_sha256"], manifest_sha256)
        self.assertEqual(
            slot["qa_report_sha256"],
            assets["zeng_xian"]["qa_report_sha256"],
        )
        self.assertRegex(slot["source_face_evidence_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(slot["z_index"], 1)
        self.assertEqual(slot["opacity"], 1.0)
        self.assertEqual(slot["feather_px"], 1.0)
        self.assertEqual(slot["color_match"]["mode"], "mean-shift")
        self.assertEqual(slot["color_match"]["max_shift"], 0.0)
        self.assertLessEqual(slot["scale"], 1.0)
        self.assertEqual(len(slot["coverage_polygons"]), 1)
        self.assertEqual(len(slot["coverage_polygons"][0]), 4)

    def test_coverage_polygon_is_transformed_cutout_alpha_bbox(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            _plan_path, _manifest, plan, _assets = write_plan_context(Path(directory))
        slot = plan["slots"][0]
        source = slot["source_landmarks"]
        target = slot["target_landmarks"]
        transform = module.estimate_face_transform(
            source,
            target,
            slot["source_face_bbox"],
            slot["target_face_bbox"],
            slot["minimum_scale"],
        )
        if slot["transform_centered"]:
            transform = module.recenter_face_transform(
                transform,
                slot["source_face_bbox"],
                slot["target_face_bbox"],
            )
        left, top, right, bottom = slot["source_alpha_bbox"]
        expected = transform.apply(
            np.asarray(
                [
                    [left, top],
                    [right, top],
                    [right, bottom],
                    [left, bottom],
                ],
                dtype=np.float64,
            )
        )
        np.testing.assert_allclose(slot["coverage_polygons"][0], expected)

    def test_build_derives_alpha_bbox_from_hash_bound_manifest_cutout(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest, manifest_value = write_valid_manifest(root)
            source_bbox = [400, 100, 1200, 900]
            source_landmarks = [
                [600, 300],
                [1000, 300],
                [800, 500],
                [640, 700],
                [960, 700],
            ]
            for entry in manifest_value["assets"]:
                rewrite_source_face_evidence(
                    manifest,
                    manifest_value,
                    str(entry["role_id"]),
                    source_bbox,
                    source_landmarks,
                )
            alpha_bbox = (300, 80, 1400, 1000)
            rewrite_cutout_alpha(
                manifest,
                manifest_value,
                "zeng_xian",
                alpha_bbox,
            )
            manifest.write_text(json.dumps(manifest_value), encoding="utf-8")
            assets = character_assets.validate_asset_manifest(manifest)

            base = (
                root
                / "productions"
                / "609_quality_v1"
                / "keyframes"
                / "18.png"
            )
            base.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (1920, 1080), (180, 170, 150)).save(base)
            plan = module.build_scene_plan(
                "18",
                base,
                CAST_BY_SCENE["18"],
                assets,
                [detection(700, 200, 320, 320)],
                assets_manifest=manifest,
            )
            manifest_sha256 = file_sha256(manifest)

        self.assertEqual(plan["status"], "ready", plan["issues"])
        self.assertEqual(plan["asset_manifest_sha256"], manifest_sha256)
        slot = plan["slots"][0]
        self.assertEqual(slot["source_alpha_bbox"], list(alpha_bbox))
        self.assertEqual(
            slot["qa_report_sha256"],
            assets["zeng_xian"]["qa_report_sha256"],
        )
        transform = module.estimate_face_transform(
            slot["source_landmarks"],
            slot["target_landmarks"],
            slot["source_face_bbox"],
            slot["target_face_bbox"],
            slot["minimum_scale"],
        )
        if slot["transform_centered"]:
            transform = module.recenter_face_transform(
                transform,
                slot["source_face_bbox"],
                slot["target_face_bbox"],
            )
        expected = transform.apply(
            np.asarray(
                [
                    [alpha_bbox[0], alpha_bbox[1]],
                    [alpha_bbox[2], alpha_bbox[1]],
                    [alpha_bbox[2], alpha_bbox[3]],
                    [alpha_bbox[0], alpha_bbox[3]],
                ],
                dtype=np.float64,
            )
        )
        np.testing.assert_allclose(slot["coverage_polygons"][0], expected)

    def test_source_face_evidence_comes_from_hash_bound_qa_not_manifest_fields(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _plan_path, manifest, saved_plan, _assets = write_plan_context(root)
            manifest_value = json.loads(manifest.read_text(encoding="utf-8"))
            entry = next(
                item
                for item in manifest_value["assets"]
                if item["role_id"] == "zeng_xian"
            )
            entry["face_bbox"] = [100, 100, 1820, 1000]
            entry["face_landmarks"] = [
                [200, 200],
                [1700, 200],
                [950, 500],
                [300, 900],
                [1600, 900],
            ]
            manifest.write_text(json.dumps(manifest_value), encoding="utf-8")
            forged_assets = character_assets.validate_asset_manifest(manifest)
            plan = module.build_scene_plan(
                "18",
                Path(saved_plan["base_image"]),
                CAST_BY_SCENE["18"],
                forged_assets,
                [detection(700, 200, 320, 320)],
                assets_manifest=manifest,
            )
            manifest_sha256 = file_sha256(manifest)

        self.assertEqual(plan["status"], "ready", plan["issues"])
        slot = plan["slots"][0]
        self.assertEqual(slot["source_face_bbox"], [400, 100, 1200, 900])
        self.assertEqual(
            slot["source_landmarks"],
            [
                [600, 300],
                [1000, 300],
                [800, 500],
                [640, 700],
                [960, 700],
            ],
        )
        self.assertEqual(slot["asset_manifest_sha256"], manifest_sha256)

    def test_visible_plan_without_manifest_never_uses_full_canvas_fallback(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = root / "base.png"
            Image.new("RGB", (1920, 1080), "white").save(base)
            assets = {
                "zeng_xian": {
                    "role_id": "zeng_xian",
                    "asset_sha256": "a" * 64,
                    "asset_cache_key": "b" * 64,
                    "face_bbox": [400, 100, 1200, 900],
                    "face_landmarks": [
                        [600, 300],
                        [1000, 300],
                        [800, 500],
                        [640, 700],
                        [960, 700],
                    ],
                }
            }
            plan = module.build_scene_plan(
                "18",
                base,
                CAST_BY_SCENE["18"],
                assets,
                [detection(700, 200, 320, 320)],
            )

        self.assertEqual(plan["status"], "blocked")
        self.assertIn("asset_manifest_required", plan["issues"])
        self.assertEqual(plan["slots"], [])

    def test_cutout_without_nonempty_alpha_blocks_plan(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _plan_path, manifest, saved_plan, _assets = write_plan_context(root)
            manifest_value = json.loads(manifest.read_text(encoding="utf-8"))
            clear_cutout_alpha(
                manifest,
                manifest_value,
                "zeng_xian",
            )
            manifest.write_text(json.dumps(manifest_value), encoding="utf-8")
            assets = character_assets.validate_asset_manifest(manifest)
            plan = module.build_scene_plan(
                "18",
                Path(saved_plan["base_image"]),
                CAST_BY_SCENE["18"],
                assets,
                [detection(700, 200, 320, 320)],
                assets_manifest=manifest,
            )

        self.assertEqual(plan["status"], "blocked")
        self.assertTrue(
            any("cutout alpha is empty" in issue for issue in plan["issues"])
        )
        self.assertEqual(plan["slots"], [])

    def test_plan_rejects_upscale_unsafe_target_and_uncovered_face(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _plan_path, manifest, _plan, assets = write_plan_context(root)
            base = Path(_plan["base_image"])
            cast = CAST_BY_SCENE["18"]
            base_manifest_value = json.loads(manifest.read_text(encoding="utf-8"))

            upscale_manifest_value = copy.deepcopy(base_manifest_value)
            rewrite_source_face_evidence(
                manifest,
                upscale_manifest_value,
                "zeng_xian",
                [400, 100, 1200, 900],
                [
                    [760, 450],
                    [840, 450],
                    [800, 500],
                    [770, 550],
                    [830, 550],
                ],
            )
            manifest.write_text(
                json.dumps(upscale_manifest_value),
                encoding="utf-8",
            )
            upscale_assets = character_assets.validate_asset_manifest(manifest)
            upscale = module.build_scene_plan(
                "18",
                base,
                cast,
                upscale_assets,
                [detection(610, 200, 500, 500)],
                assets_manifest=manifest,
            )
            self.assertEqual(upscale["status"], "blocked")
            self.assertTrue(
                any(issue.startswith("upscale_forbidden") for issue in upscale["issues"])
            )

            unsafe = module.build_scene_plan(
                "18",
                base,
                cast,
                assets,
                [detection(1900, 200, 100, 100)],
                assets_manifest=manifest,
            )
            self.assertEqual(unsafe["status"], "blocked")
            self.assertIn(
                "target_face_outside_safe_canvas:zeng_xian",
                unsafe["issues"],
            )

            uncovered_manifest_value = copy.deepcopy(base_manifest_value)
            rewrite_source_face_evidence(
                manifest,
                uncovered_manifest_value,
                "zeng_xian",
                [400, 100, 1200, 900],
                [
                    [600, 300],
                    [1000, 300],
                    [800, 500],
                    [640, 700],
                    [960, 700],
                ],
            )
            rewrite_cutout_alpha(
                manifest,
                uncovered_manifest_value,
                "zeng_xian",
                (700, 450, 900, 500),
            )
            manifest.write_text(
                json.dumps(uncovered_manifest_value),
                encoding="utf-8",
            )
            uncovered_assets = character_assets.validate_asset_manifest(manifest)
            uncovered = module.build_scene_plan(
                "18",
                base,
                cast,
                uncovered_assets,
                [detection(700, 200, 320, 320)],
                assets_manifest=manifest,
            )
            self.assertEqual(uncovered["status"], "blocked")
            self.assertIn("target_face_not_covered:zeng_xian", uncovered["issues"])

    def test_build_rejects_noncanonical_scene_cast(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _plan_path, manifest, plan, assets = write_plan_context(root)
            wrong = module.build_scene_plan(
                "45",
                Path(plan["base_image"]),
                S(C("zeng_xian")),
                assets,
                [],
                assets_manifest=manifest,
            )
        self.assertEqual(wrong["status"], "blocked")
        self.assertIn("scene_cast_mismatch:45", wrong["issues"])

    def test_equivalent_cast_from_duplicate_module_instance_is_not_mismatch(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _plan_path, manifest, plan, assets = write_plan_context(root)
            equivalent_cast = SimpleNamespace(
                members=(
                    SimpleNamespace(
                        role_id="zeng_xian",
                        stage_id="prime",
                        screen_order=1,
                        prominence="lead",
                    ),
                ),
                identity_visibility="required",
                allowed_extra_people="none",
            )
            built = module.build_scene_plan(
                "18",
                Path(plan["base_image"]),
                equivalent_cast,
                assets,
                [detection(700, 200, 320, 320)],
                assets_manifest=manifest,
            )

        self.assertEqual(built["status"], "ready")
        self.assertNotIn("scene_cast_mismatch:18", built["issues"])

    def test_validate_scene_plan_accepts_ready_plan_and_binds_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            plan_path, manifest, plan, _assets = write_plan_context(Path(directory))
            validated = module.validate_scene_plan(plan_path, manifest)

        self.assertEqual(validated["scene_id"], "18")
        self.assertEqual(validated["plan_sha256"], plan["plan_sha256"])

    def test_validate_scene_plan_rejects_absolute_base_image_outside_v1_keyframes(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan_path, manifest, plan, _assets = write_plan_context(root)
            outside = root / "outside-18.png"
            shutil.copyfile(Path(plan["base_image"]), outside)
            changed = copy.deepcopy(plan)
            changed["base_image"] = str(outside.resolve())
            module.write_scene_plan(plan_path, changed)

            with self.assertRaisesRegex(
                module.CompositePlanError,
                "base_image.*609_quality_v1/keyframes",
            ):
                module.validate_scene_plan(plan_path, manifest)

    def test_validate_scene_plan_rejects_base_image_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan_path, manifest, plan, _assets = write_plan_context(root)
            outside = root / "productions" / "609_quality_v1" / "outside-18.png"
            shutil.copyfile(Path(plan["base_image"]), outside)
            changed = copy.deepcopy(plan)
            changed["base_image"] = outside.relative_to(root).as_posix()
            changed["base_image"] = changed["base_image"].replace(
                "609_quality_v1/",
                "609_quality_v1/keyframes/../",
                1,
            )
            module.write_scene_plan(plan_path, changed)

            with self.assertRaisesRegex(
                module.CompositePlanError,
                "base_image.*normalized",
            ):
                module.validate_scene_plan(plan_path, manifest)

    def test_validate_scene_plan_rejects_sibling_base_image_directory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan_path, manifest, plan, _assets = write_plan_context(root)
            sibling = (
                root
                / "productions"
                / "609_quality_v1"
                / "keyframes_sibling"
                / "18.png"
            )
            sibling.parent.mkdir(parents=True)
            shutil.copyfile(Path(plan["base_image"]), sibling)
            changed = copy.deepcopy(plan)
            changed["base_image"] = sibling.relative_to(root).as_posix()
            module.write_scene_plan(plan_path, changed)

            with self.assertRaisesRegex(
                module.CompositePlanError,
                "base_image.*609_quality_v1/keyframes",
            ):
                module.validate_scene_plan(plan_path, manifest)

    def test_validate_scene_plan_accepts_v1_base_image_relative_and_absolute_paths(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan_path, manifest, plan, _assets = write_plan_context(root)
            base = Path(plan["base_image"]).resolve()

            for value in (
                base.relative_to(root.resolve()).as_posix(),
                str(base),
            ):
                with self.subTest(value=value):
                    changed = copy.deepcopy(plan)
                    changed["base_image"] = value
                    module.write_scene_plan(plan_path, changed)
                    validated = module.validate_scene_plan(plan_path, manifest)
                    self.assertEqual(validated["base_image"], value)

    def test_validate_scene_plan_rejects_plan_hash_asset_and_base_tampering(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan_path, manifest, plan, _assets = write_plan_context(root)

            tampered = json.loads(plan_path.read_text(encoding="utf-8"))
            tampered["allowed_extra_people"] = "crowd"
            plan_path.write_text(json.dumps(tampered), encoding="utf-8")
            with self.assertRaisesRegex(module.CompositePlanError, "plan SHA-256"):
                module.validate_scene_plan(plan_path, manifest)

            tampered = json.loads(json.dumps(plan))
            tampered["slots"][0]["asset_cache_key"] = "f" * 64
            module.write_scene_plan(plan_path, tampered)
            with self.assertRaisesRegex(module.CompositePlanError, "asset"):
                module.validate_scene_plan(plan_path, manifest)

            module.write_scene_plan(plan_path, plan)
            Image.new("RGB", (1920, 1080), (1, 2, 3)).save(
                Path(plan["base_image"])
            )
            with self.assertRaisesRegex(module.CompositePlanError, "base SHA-256"):
                module.validate_scene_plan(plan_path, manifest)

    def test_validate_scene_plan_rejects_missing_manifest_and_base(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan_path, manifest, plan, _assets = write_plan_context(root)
            with self.assertRaisesRegex(module.CompositePlanError, "asset manifest"):
                module.validate_scene_plan(plan_path, root / "missing-manifest.json")

            Path(plan["base_image"]).unlink()
            with self.assertRaisesRegex(module.CompositePlanError, "base image is stale"):
                module.validate_scene_plan(plan_path, manifest)

    def test_scene_plan_writer_refuses_v1_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            target = (
                Path(directory)
                / "productions"
                / "609_quality_v1"
                / "scene_composites"
                / "18.json"
            )
            with self.assertRaisesRegex(module.CompositePlanError, "609_quality_v1"):
                module.write_scene_plan(
                    target,
                    {
                        "status": "blocked",
                        "issues": ["not allowed"],
                    },
                )
            self.assertFalse(target.exists())

    def test_scene_plan_writer_requires_v2_production_output_root(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "scene_plans" / "18.json"
            with self.assertRaisesRegex(
                module.CompositePlanError,
                "productions/609_quality_v2",
            ):
                module.write_scene_plan(
                    target,
                    {
                        "status": "blocked",
                        "issues": ["outside approved output root"],
                    },
                )
            self.assertFalse(target.exists())

    def test_rotated_coverage_checks_target_corners_against_polygon(self) -> None:
        angle = math.radians(45)
        transform = module.SimilarityTransform(
            matrix=(
                (math.cos(angle), -math.sin(angle), 0.0),
                (math.sin(angle), math.cos(angle), 0.0),
                (0.0, 0.0, 1.0),
            ),
            scale=1.0,
            rotation_degrees=45.0,
            translate_x=0.0,
            translate_y=0.0,
        )

        self.assertTrue(
            module.transform_does_not_cover_target_face(
                transform,
                (0.0, 0.0, 100.0, 100.0),
                # Inside the transformed diamond's axis-aligned bounds, but
                # the face core crosses its upper-left edge.
                (-100.0, 40.0, -60.0, 80.0),
            )
        )

    def test_target_face_coverage_ignores_transparent_silhouette_corners(
        self,
    ) -> None:
        transform = module.SimilarityTransform(
            matrix=(
                (1.0, 0.0, 0.0),
                (0.0, 1.0, 0.0),
                (0.0, 0.0, 1.0),
            ),
            scale=1.0,
            rotation_degrees=0.0,
            translate_x=0.0,
            translate_y=0.0,
        )

        self.assertFalse(
            module.transform_does_not_cover_target_face(
                transform,
                (100.0, 100.0, 500.0, 500.0),
                (80.0, 200.0, 300.0, 500.0),
            )
        )

    def test_plan_scales_face_to_cover_target_bbox_when_landmarks_undersize(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _plan_path, manifest, _plan, _assets = write_plan_context(root)
            manifest_value = json.loads(manifest.read_text(encoding="utf-8"))
            rewrite_source_face_evidence(
                manifest,
                manifest_value,
                "zeng_xian",
                [600, 290, 1200, 790],
                [
                    [700, 350],
                    [1100, 350],
                    [900, 500],
                    [760, 700],
                    [1040, 700],
                ],
            )
            manifest.write_text(json.dumps(manifest_value), encoding="utf-8")
            assets = character_assets.validate_asset_manifest(manifest)
            built = module.build_scene_plan(
                "18",
                root
                / "productions"
                / "609_quality_v1"
                / "keyframes"
                / "18.png",
                CAST_BY_SCENE["18"],
                assets,
                [detection(760, 350, 400, 400)],
                assets_manifest=manifest,
            )

        self.assertEqual(built["status"], "ready")
        self.assertGreaterEqual(built["slots"][0]["scale"], 0.832)

    def test_validate_scene_plan_rejects_blocked_and_stale_asset_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan_path, manifest, plan, _assets = write_plan_context(root)
            manifest_value = json.loads(manifest.read_text(encoding="utf-8"))
            rewrite_source_face_evidence(
                manifest,
                manifest_value,
                "zeng_xian",
                [410, 100, 1200, 900],
                [
                    [600, 300],
                    [1000, 300],
                    [800, 500],
                    [640, 700],
                    [960, 700],
                ],
            )
            manifest.write_text(json.dumps(manifest_value), encoding="utf-8")
            with self.assertRaisesRegex(
                module.CompositePlanError,
                "asset manifest SHA-256",
            ):
                module.validate_scene_plan(plan_path, manifest)

            blocked = json.loads(json.dumps(plan))
            blocked["status"] = "blocked"
            blocked["issues"] = ["fixture blocked"]
            module.write_scene_plan(plan_path, blocked)
            with self.assertRaisesRegex(module.CompositePlanError, "blocked"):
                module.validate_scene_plan(plan_path, manifest)


def write_render_manifest(
    production_root: Path,
) -> tuple[Path, dict[str, object], dict[str, dict[str, object]]]:
    manifest, manifest_value = write_valid_manifest(production_root)
    source_bbox = [400, 100, 1200, 900]
    source_landmarks = [
        [600, 300],
        [1000, 300],
        [800, 500],
        [640, 700],
        [960, 700],
    ]
    for entry in manifest_value["assets"]:
        rewrite_source_face_evidence(
            manifest,
            manifest_value,
            str(entry["role_id"]),
            source_bbox,
            source_landmarks,
        )
    manifest.write_text(json.dumps(manifest_value), encoding="utf-8")
    assets = character_assets.validate_asset_manifest(manifest)
    return manifest, manifest_value, assets


def write_render_scene_context(
    production_root: Path,
    *,
    manifest: Path,
    assets: dict[str, dict[str, object]],
    scene_id: str = "18",
    role_id: str = "zeng_xian",
    plan_status: str = "ready",
) -> SimpleNamespace:
    repository_root = production_root.parent.parent
    base = (
        repository_root
        / "productions"
        / "609_quality_v1"
        / "keyframes"
        / f"{scene_id}.png"
    )
    base.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (1920, 1080), (210, 205, 190)).save(base)
    target = detection(700, 200, 320, 320)
    plan = module.build_scene_plan(
        scene_id,
        base,
        CAST_BY_SCENE[scene_id],
        assets,
        [target],
        assets_manifest=manifest,
    )
    if plan_status == "blocked":
        plan["status"] = "blocked"
        plan["issues"] = ["fixture blocked"]
    plan_path = (
        production_root / "scene_composites" / "plans" / f"{scene_id}.json"
    )
    plan = module.write_scene_plan(plan_path, plan)
    output_path = production_root / "keyframes" / f"{scene_id}.png"
    layer_dir = production_root / "scene_composites" / "layers" / scene_id
    return SimpleNamespace(
        production_root=production_root,
        plan_path=plan_path,
        plan=plan,
        asset_manifest=manifest,
        assets=assets,
        output_path=output_path,
        layer_dir=layer_dir,
        report_path=(
            production_root
            / "scene_composites"
            / "reports"
            / f"{scene_id}.json"
        ),
        manifest_path=production_root / "scene_composites" / "manifest.json",
        role_id=role_id,
        target_detection=target,
    )


def write_render_context(
    production_root: Path,
    *,
    plan_status: str = "ready",
    scene_id: str = "18",
    role_id: str = "zeng_xian",
    asset_manifest: Path | None = None,
    assets: dict[str, dict[str, object]] | None = None,
) -> SimpleNamespace:
    if asset_manifest is None:
        manifest, _manifest_value, validated_assets = write_render_manifest(
            production_root
        )
    else:
        manifest = asset_manifest
        validated_assets = (
            assets
            if assets is not None
            else character_assets.validate_asset_manifest(manifest)
        )
    return write_render_scene_context(
        production_root,
        manifest=manifest,
        assets=validated_assets,
        scene_id=scene_id,
        role_id=role_id,
        plan_status=plan_status,
    )


class CompositeRenderTests(unittest.TestCase):
    def test_background_treatment_blurs_and_darkens_entire_scene(self) -> None:
        raw = Image.new("RGB", (101, 101), (0, 0, 0))
        ImageDraw.Draw(raw).rectangle((45, 45, 55, 55), fill=(255, 255, 255))
        treatment = module.background_treatment_for_scene("58")
        treated = module.apply_background_treatment(raw, treatment)
        try:
            self.assertEqual(treated.size, (101, 101))
            self.assertEqual(treated.mode, "RGB")
            self.assertGreater(treated.getpixel((40, 50))[0], 0)
            self.assertLess(treated.getpixel((50, 50))[0], 128)
            self.assertEqual(
                module.background_treatment_for_scene("18"),
                {"mode": "none"},
            )
            self.assertEqual(
                module.background_treatment_for_scene("50"),
                treatment,
            )
            self.assertEqual(
                module.background_treatment_for_scene("59"),
                treatment,
            )
            self.assertEqual(
                module.background_treatment_for_scene("29"),
                treatment,
            )
            self.assertEqual(
                module.background_treatment_for_scene("39"),
                treatment,
            )
        finally:
            raw.close()
            treated.close()

    def test_target_face_coverage_uses_opaque_face_core_not_silhouette_corners(
        self,
    ) -> None:
        alpha = Image.new("L", (400, 400), 0)
        ImageDraw.Draw(alpha).ellipse((20, 20, 380, 380), fill=255)
        try:
            coverage = module._target_face_alpha_coverage(
                alpha,
                [20, 20, 380, 380],
            )
        finally:
            alpha.close()

        self.assertGreaterEqual(
            coverage,
            module.MIN_TARGET_FACE_ALPHA_COVERAGE,
        )

    @staticmethod
    def _write_keyframe_qa(
        production_root: Path,
        record: dict[str, object],
        *,
        status: str = "approved",
        issues: list[str] | None = None,
    ) -> tuple[Path, dict[str, object]]:
        qa_dir = production_root / "keyframes" / "qa"
        report_path = (
            qa_dir / "per_image" / f"scene_{record['scene_id']}.json"
        )
        report_path.parent.mkdir(parents=True, exist_ok=True)
        qa_record = {
            "scene_id": record["scene_id"],
            "name": f"scene_{record['scene_id']}",
            "path": record["output"],
            "sha256": record["output_sha256"],
            "status": status,
            "issues": issues or [],
            "approval_source": "automatic" if status == "approved" else None,
        }
        report_path.write_text(json.dumps(qa_record), encoding="utf-8")
        return qa_dir, qa_record

    def test_same_inputs_produce_same_pixel_hash_and_whole_body_moves_once(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            fixture = write_render_context(production_root)
            output_a = production_root / "keyframes" / "a.png"
            output_b = production_root / "keyframes" / "b.png"
            with mock.patch.object(
                module,
                "_load_detection_session",
                return_value=object(),
            ), mock.patch.object(
                module.identity_qa,
                "detect_faces",
                return_value=[fixture.target_detection],
            ), mock.patch.object(
                module,
                "_warp_cutout",
                wraps=module._warp_cutout,
            ) as warp_cutout:
                first = module.render_scene(
                    fixture.plan_path,
                    fixture.asset_manifest,
                    output_a,
                    fixture.layer_dir,
                )
                second = module.render_scene(
                    fixture.plan_path,
                    fixture.asset_manifest,
                    output_b,
                    fixture.layer_dir,
                )

            self.assertEqual(warp_cutout.call_count, 2)
            self.assertEqual(first["output_sha256"], second["output_sha256"])
            self.assertEqual(first["transform_count"], 1)
            self.assertEqual(first["face_transform_count"], 1)
            self.assertGreater(first["target_face_alpha_coverage"], 0.995)
            self.assertEqual(first["status"], "rendered")
            self.assertEqual(
                first["composite_algorithm_version"],
                "upper-body-similarity-v11",
            )
            self.assertEqual(
                first["assets"]["zeng_xian"]["matte_sha256"],
                fixture.assets["zeng_xian"]["matte_sha256"],
            )
            layer_record = first["layers"][0]
            plan_slot = fixture.plan["slots"][0]
            self.assertEqual(layer_record["z_index"], plan_slot["z_index"])
            self.assertEqual(layer_record["opacity"], plan_slot["opacity"])
            self.assertEqual(layer_record["feather_px"], plan_slot["feather_px"])
            self.assertEqual(
                layer_record["coverage_polygons"],
                plan_slot["coverage_polygons"],
            )
            self.assertEqual(
                layer_record["transform_matrix"],
                plan_slot["transform_matrix"],
            )
            self.assertIn("color_shift", layer_record)
            for output_path, record in ((output_a, first), (output_b, second)):
                self.assertEqual(record["output_sha256"], file_sha256(output_path))
                with Image.open(output_path) as image:
                    self.assertEqual(image.size, (1920, 1080))
                    self.assertEqual(image.mode, "RGB")
                    self.assertEqual(image.format, "PNG")

            mask_path = fixture.layer_dir / "zeng_xian" / "mask.png"
            with Image.open(mask_path) as mask:
                alpha = mask.convert("L")
                layer_bbox = alpha.getbbox()
                alpha.close()
            expected_polygon = fixture.plan["slots"][0]["coverage_polygons"][0]
            expected_bbox = (
                min(point[0] for point in expected_polygon),
                min(point[1] for point in expected_polygon),
                max(point[0] for point in expected_polygon),
                max(point[1] for point in expected_polygon),
            )
            expected_bbox = (
                max(0, expected_bbox[0]),
                max(0, expected_bbox[1]),
                min(1920, expected_bbox[2]),
                min(1080, expected_bbox[3]),
            )
            self.assertIsNotNone(layer_bbox)
            for actual, expected in zip(layer_bbox, expected_bbox):
                self.assertAlmostEqual(actual, expected, delta=4.0)

    def test_blocked_plan_writes_zero_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            fixture = write_render_context(
                production_root,
                plan_status="blocked",
            )
            with self.assertRaisesRegex(module.CompositeError, "plan is blocked"):
                module.render_scene(
                    fixture.plan_path,
                    fixture.asset_manifest,
                    fixture.output_path,
                    fixture.layer_dir,
                )
            self.assertFalse(fixture.output_path.exists())
            self.assertFalse(fixture.report_path.exists())

    def test_pilot_batch_replaces_a_stale_existing_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            fixture = write_render_context(production_root)
            fixture.manifest_path.write_text(
                json.dumps(
                    {
                        "schema_version": module.COMPOSITE_MANIFEST_SCHEMA_VERSION,
                        "composite_algorithm_version": "stale-version",
                        "assets_manifest_sha256": file_sha256(
                            fixture.asset_manifest
                        ),
                        "scenes": [],
                    }
                ),
                encoding="utf-8",
            )
            with mock.patch.object(
                module,
                "_load_detection_session",
                return_value=object(),
            ), mock.patch.object(
                module.identity_qa,
                "detect_faces",
                return_value=[fixture.target_detection],
            ):
                record = module.render_batch(
                    production_root,
                    scene_ids=["18"],
                    after_pilot=False,
                )

            self.assertEqual(
                record["composite_algorithm_version"],
                module.COMPOSITE_ALGORITHM_VERSION,
            )
            self.assertEqual(
                tuple(module.validate_composite_manifest(fixture.manifest_path)),
                ("18",),
            )

    def test_hidden_scene_renders_with_zero_transforms_and_no_layers(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            fixture = write_render_context(
                production_root,
                scene_id="08",
            )
            with mock.patch.object(
                module,
                "_load_detection_session",
                return_value=object(),
            ), mock.patch.object(
                module.identity_qa,
                "detect_faces",
                return_value=[],
            ):
                record = module.render_scene(
                    fixture.plan_path,
                    fixture.asset_manifest,
                    fixture.output_path,
                    fixture.layer_dir,
                )

            self.assertEqual(record["status"], "rendered")
            self.assertEqual(record["transform_count"], 0)
            self.assertEqual(record["face_transform_count"], 0)
            self.assertEqual(record["target_face_alpha_coverage"], 1.0)
            self.assertEqual(record["layers"], [])
            self.assertTrue(fixture.output_path.is_file())
            self.assertFalse(fixture.layer_dir.exists())

    def test_stale_cutout_hash_writes_zero_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            fixture = write_render_context(production_root)
            cutout = (
                fixture.asset_manifest.parent
                / fixture.assets["zeng_xian"]["cutout"]
            )
            Image.new("RGBA", (1920, 1080), (1, 2, 3, 255)).save(cutout)
            with self.assertRaisesRegex(module.CompositeError, "SHA-256"):
                module.render_scene(
                    fixture.plan_path,
                    fixture.asset_manifest,
                    fixture.output_path,
                    fixture.layer_dir,
                )
            self.assertFalse(fixture.output_path.exists())
            self.assertFalse(fixture.report_path.exists())

    def test_v1_output_root_is_rejected_before_writing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            fixture = write_render_context(production_root)
            v1_output = (
                Path(directory)
                / "productions"
                / "609_quality_v1"
                / "keyframes"
                / "v2-attempt.png"
            )
            with self.assertRaisesRegex(module.CompositeError, "609_quality_v1"):
                module.render_scene(
                    fixture.plan_path,
                    fixture.asset_manifest,
                    v1_output,
                    fixture.layer_dir,
                )
            self.assertFalse(v1_output.exists())

    def test_old_face_residual_in_zero_extra_scene_fails_without_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            fixture = write_render_context(production_root)
            residual = detection(100, 100, 180, 200)
            with mock.patch.object(
                module,
                "_load_detection_session",
                return_value=object(),
            ), mock.patch.object(
                module.identity_qa,
                "detect_faces",
                return_value=[fixture.target_detection, residual],
            ):
                with self.assertRaisesRegex(module.CompositeError, "extra face"):
                    module.render_scene(
                        fixture.plan_path,
                        fixture.asset_manifest,
                        fixture.output_path,
                        fixture.layer_dir,
                    )
            self.assertFalse(fixture.output_path.exists())
            self.assertFalse(fixture.report_path.exists())

    def test_old_target_residual_fails_when_anonymous_extras_are_allowed(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            fixture = write_render_context(
                production_root,
                scene_id="04",
                role_id="xia_yan",
            )
            residual = detection(760, 220, 260, 280)
            with mock.patch.object(
                module,
                "_load_detection_session",
                return_value=object(),
            ), mock.patch.object(
                module.identity_qa,
                "detect_faces",
                return_value=[fixture.target_detection, residual],
            ):
                with self.assertRaisesRegex(
                    module.CompositeError,
                    "residual old target",
                ):
                    module.render_scene(
                        fixture.plan_path,
                        fixture.asset_manifest,
                        fixture.output_path,
                        fixture.layer_dir,
                    )
            self.assertFalse(fixture.output_path.exists())
            self.assertFalse(fixture.report_path.exists())

    def test_anonymous_extra_remains_allowed_in_an_allowed_extra_scene(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            fixture = write_render_context(
                production_root,
                scene_id="04",
                role_id="xia_yan",
            )
            anonymous = detection(1300, 300, 120, 150)
            with mock.patch.object(
                module,
                "_load_detection_session",
                return_value=object(),
            ), mock.patch.object(
                module.identity_qa,
                "detect_faces",
                return_value=[fixture.target_detection, anonymous],
            ):
                record = module.render_scene(
                    fixture.plan_path,
                    fixture.asset_manifest,
                    fixture.output_path,
                    fixture.layer_dir,
                )
            self.assertEqual(record["status"], "rendered")
            self.assertTrue(
                any(
                    "anonymous_extra_face" in issue
                    for issue in record["geometry_issues"]
                )
            )
            self.assertTrue(fixture.output_path.is_file())

    def test_fake_detector_does_not_initialize_onnx_session(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            fixture = write_render_context(production_root)
            with mock.patch.object(
                module.identity_qa,
                "detect_faces",
                return_value=[fixture.target_detection],
            ), mock.patch.object(
                module.identity_qa,
                "_onnx_session",
                side_effect=AssertionError("ONNX session must not load"),
            ):
                record = module.render_scene(
                    fixture.plan_path,
                    fixture.asset_manifest,
                    fixture.output_path,
                    fixture.layer_dir,
                )
            self.assertEqual(record["status"], "rendered")
            self.assertTrue(fixture.output_path.is_file())

    def test_batch_manifest_is_deterministic_and_revalidates_output_hashes(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            fixture = write_render_context(production_root)
            with mock.patch.object(
                module,
                "_load_detection_session",
                return_value=object(),
            ), mock.patch.object(
                module.identity_qa,
                "detect_faces",
                return_value=[fixture.target_detection],
            ):
                first = module.render_batch(
                    production_root,
                    scene_ids=["18"],
                    after_pilot=False,
                )
                first_manifest_sha256 = file_sha256(fixture.manifest_path)
                first_output_sha256 = file_sha256(fixture.output_path)
                second = module.render_batch(
                    production_root,
                    scene_ids=["18"],
                    after_pilot=False,
                )

            self.assertEqual(first, second)
            self.assertEqual(
                first_manifest_sha256,
                file_sha256(fixture.manifest_path),
            )
            self.assertEqual(first_output_sha256, file_sha256(fixture.output_path))
            self.assertEqual(first["schema_version"], 1)
            self.assertEqual(
                first["composite_algorithm_version"],
                "upper-body-similarity-v11",
            )
            records = module.validate_composite_manifest(fixture.manifest_path)
            self.assertEqual(tuple(records), ("18",))
            self.assertEqual(records["18"]["status"], "rendered")
            self.assertEqual(
                records["18"]["composite_report_sha256"],
                file_sha256(fixture.report_path),
            )

            Image.new("RGB", (1920, 1080), (9, 8, 7)).save(fixture.output_path)
            with self.assertRaisesRegex(module.CompositeError, "output SHA-256"):
                module.validate_composite_manifest(fixture.manifest_path)

    def test_finalize_manifest_binds_qa_status_and_integrity_evidence(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            fixture = write_render_context(production_root)
            with mock.patch.object(
                module,
                "_load_detection_session",
                return_value=object(),
            ), mock.patch.object(
                module.identity_qa,
                "detect_faces",
                return_value=[fixture.target_detection],
            ):
                rendered = module.render_batch(
                    production_root,
                    scene_ids=["18"],
                    after_pilot=False,
                )
            record = rendered["scenes"][0]
            qa_dir, qa_record = self._write_keyframe_qa(
                production_root,
                record,
            )
            qa_report = qa_dir / "per_image" / "scene_18.json"

            finalized = module.finalize_composite_manifest(
                fixture.manifest_path,
                [qa_record],
                qa_dir,
            )

            scene = finalized["scenes"][0]
            self.assertEqual(scene["status"], "approved")
            self.assertEqual(scene["keyframe_sha256"], scene["output_sha256"])
            self.assertEqual(
                scene["identity_qa_report_sha256"],
                file_sha256(qa_report),
            )
            self.assertEqual(scene["identity_qa_report"], str(qa_report.resolve()))
            self.assertEqual(scene["issues"], [])
            self.assertEqual(scene["base_sha256"], record["base_sha256"])
            self.assertEqual(scene["plan_sha256"], record["plan_sha256"])
            self.assertEqual(scene["assets"], record["assets"])
            self.assertEqual(
                scene["composite_report_sha256"],
                record["composite_report_sha256"],
            )
            persisted = module.validate_composite_manifest(
                fixture.manifest_path
            )
            self.assertEqual(persisted["18"]["status"], "approved")

    def test_finalize_manifest_maps_review_required_to_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            fixture = write_render_context(production_root)
            with mock.patch.object(
                module,
                "_load_detection_session",
                return_value=object(),
            ), mock.patch.object(
                module.identity_qa,
                "detect_faces",
                return_value=[fixture.target_detection],
            ):
                rendered = module.render_batch(
                    production_root,
                    scene_ids=["18"],
                    after_pilot=False,
                )
            record = rendered["scenes"][0]
            qa_dir, qa_record = self._write_keyframe_qa(
                production_root,
                record,
                status="review_required",
                issues=["manual_review_required"],
            )

            finalized = module.finalize_composite_manifest(
                fixture.manifest_path,
                [qa_record],
                qa_dir,
            )

            self.assertEqual(finalized["scenes"][0]["status"], "rejected")
            self.assertEqual(
                finalized["scenes"][0]["issues"],
                ["manual_review_required"],
            )

    def test_finalize_manifest_rechecks_output_hash_without_partial_write(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            fixture = write_render_context(production_root)
            with mock.patch.object(
                module,
                "_load_detection_session",
                return_value=object(),
            ), mock.patch.object(
                module.identity_qa,
                "detect_faces",
                return_value=[fixture.target_detection],
            ):
                rendered = module.render_batch(
                    production_root,
                    scene_ids=["18"],
                    after_pilot=False,
                )
            record = rendered["scenes"][0]
            qa_dir, qa_record = self._write_keyframe_qa(
                production_root,
                record,
            )
            trusted = fixture.manifest_path.read_bytes()
            Image.new("RGB", (1920, 1080), (9, 8, 7)).save(
                fixture.output_path
            )

            with self.assertRaisesRegex(
                module.CompositeError,
                "output SHA-256",
            ):
                module.finalize_composite_manifest(
                    fixture.manifest_path,
                    [qa_record],
                    qa_dir,
                )

            self.assertEqual(fixture.manifest_path.read_bytes(), trusted)

    def test_manifest_rejects_noncanonical_composite_report_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            fixture = write_render_context(production_root)
            with mock.patch.object(
                module,
                "_load_detection_session",
                return_value=object(),
            ), mock.patch.object(
                module.identity_qa,
                "detect_faces",
                return_value=[fixture.target_detection],
            ):
                module.render_batch(
                    production_root,
                    scene_ids=["18"],
                    after_pilot=False,
                )

            document = json.loads(fixture.manifest_path.read_text(encoding="utf-8"))
            alternate_report = (
                production_root
                / "scene_composites"
                / "reports"
                / "alternate.json"
            )
            alternate_report.write_bytes(fixture.report_path.read_bytes())
            document["scenes"][0]["composite_report"] = str(alternate_report)
            fixture.manifest_path.write_text(json.dumps(document), encoding="utf-8")

            with self.assertRaisesRegex(
                module.CompositeError,
                "composite report path",
            ):
                module.validate_composite_manifest(fixture.manifest_path)

    def test_batch_rejects_duplicate_unknown_and_unlocked_scene_ids(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            write_render_context(production_root)
            with self.assertRaisesRegex(module.CompositeError, "duplicate"):
                module.render_batch(
                    production_root,
                    scene_ids=["18", "18"],
                    after_pilot=False,
                )
            with self.assertRaisesRegex(module.CompositeError, "unknown scene"):
                module.render_batch(
                    production_root,
                    scene_ids=["61"],
                    after_pilot=False,
                )
            self.assertFalse(
                (production_root / "scene_composites" / "manifest.json").exists()
            )

            with mock.patch.object(
                module,
                "_require_pilot_gate",
                side_effect=module.CompositeError("Pilot gate is not approved"),
            ), mock.patch.object(module, "render_scene") as render_scene:
                with self.assertRaisesRegex(module.CompositeError, "Pilot gate"):
                    module.render_batch(
                        production_root,
                        scene_ids=["18"],
                        after_pilot=True,
                    )
            render_scene.assert_not_called()
            self.assertFalse(
                (production_root / "scene_composites" / "manifest.json").exists()
            )

    def test_batch_refuses_plan_preparer_without_pilot_gate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            write_render_context(production_root)
            prepare_plans = mock.Mock()
            with self.assertRaisesRegex(
                module.CompositeError,
                "requires Pilot approval",
            ):
                module.render_batch(
                    production_root,
                    scene_ids=["18"],
                    after_pilot=False,
                    prepare_plans=prepare_plans,
                )
            prepare_plans.assert_not_called()
            self.assertFalse(
                (production_root / "scene_composites" / "manifest.json").exists()
            )

    def test_batch_preflights_all_scene_inputs_before_any_artifact_write(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            manifest, manifest_value, _assets = write_render_manifest(
                production_root
            )
            perturb_matte_alpha(manifest, manifest_value, "jiajing")
            manifest.write_text(json.dumps(manifest_value), encoding="utf-8")
            assets = character_assets.validate_asset_manifest(manifest)
            first = write_render_context(
                production_root,
                scene_id="18",
                role_id="zeng_xian",
                asset_manifest=manifest,
                assets=assets,
            )
            later = write_render_context(
                production_root,
                scene_id="27",
                role_id="jiajing",
                asset_manifest=manifest,
                assets=assets,
            )
            before = artifact_snapshot(production_root)
            with self.assertRaisesRegex(
                module.CompositeError,
                "matte does not match cutout alpha",
            ):
                module.render_batch(
                    production_root,
                    scene_ids=["18", "27"],
                    after_pilot=False,
                )
            self.assertEqual(artifact_snapshot(production_root), before)
            self.assertFalse(first.output_path.exists())
            self.assertFalse(later.output_path.exists())
            self.assertFalse(first.report_path.exists())
            self.assertFalse(later.report_path.exists())
            self.assertFalse(first.layer_dir.exists())
            self.assertFalse(later.layer_dir.exists())
            self.assertFalse(first.manifest_path.exists())

    def test_publication_failure_restores_all_trusted_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            fixture = write_render_context(production_root)
            with mock.patch.object(
                module,
                "_load_detection_session",
                return_value=object(),
            ), mock.patch.object(
                module.identity_qa,
                "detect_faces",
                return_value=[fixture.target_detection],
            ):
                module.render_batch(
                    production_root,
                    scene_ids=["18"],
                    after_pilot=False,
                )
            trusted = artifact_snapshot(production_root)
            original_plan = copy.deepcopy(fixture.plan)
            original_replace = module._replace_file

            for fail_at in range(1, 5):
                with self.subTest(fail_at=fail_at):
                    changed = copy.deepcopy(original_plan)
                    changed["slots"][0]["opacity"] = 0.94 + fail_at / 100.0
                    module.write_scene_plan(fixture.plan_path, changed)
                    calls = 0

                    def fail_publication(source: Path, destination: Path) -> None:
                        nonlocal calls
                        calls += 1
                        if calls == fail_at:
                            raise SystemExit(f"injected publication failure {fail_at}")
                        original_replace(source, destination)

                    with mock.patch.object(
                        module,
                        "_load_detection_session",
                        return_value=object(),
                    ), mock.patch.object(
                        module.identity_qa,
                        "detect_faces",
                        return_value=[fixture.target_detection],
                    ), mock.patch.object(
                        module,
                        "_replace_file",
                        side_effect=fail_publication,
                    ):
                        with self.assertRaisesRegex(
                            SystemExit,
                            "injected publication failure",
                        ):
                            module.render_scene(
                                fixture.plan_path,
                                fixture.asset_manifest,
                                fixture.output_path,
                                fixture.layer_dir,
                            )

                    self.assertEqual(artifact_snapshot(production_root), trusted)
                    module.write_scene_plan(fixture.plan_path, original_plan)
                    records = module.validate_composite_manifest(
                        fixture.manifest_path
                    )
                    self.assertEqual(tuple(records), ("18",))
                    self.assertEqual(records["18"]["status"], "rendered")

            calls = 0

            def fail_manifest(source: Path, destination: Path) -> None:
                nonlocal calls
                calls += 1
                if calls == 5:
                    raise SystemExit("injected manifest publication failure")
                original_replace(source, destination)

            with mock.patch.object(
                module,
                "_load_detection_session",
                return_value=object(),
            ), mock.patch.object(
                module.identity_qa,
                "detect_faces",
                return_value=[fixture.target_detection],
            ), mock.patch.object(
                module,
                "_replace_file",
                side_effect=fail_manifest,
            ):
                with self.assertRaisesRegex(
                    SystemExit,
                    "injected manifest publication failure",
                ):
                    module.render_batch(
                        production_root,
                        scene_ids=["18"],
                        after_pilot=False,
                    )
            self.assertEqual(artifact_snapshot(production_root), trusted)
            module.validate_composite_manifest(fixture.manifest_path)

    def test_incomplete_publication_recovers_after_process_crash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            output_path = production_root / "keyframes" / "18.png"
            manifest_path = (
                production_root / "scene_composites" / "manifest.json"
            )
            output_path.parent.mkdir(parents=True)
            manifest_path.parent.mkdir(parents=True)
            output_path.write_bytes(b"trusted-output")
            manifest_path.write_bytes(b"trusted-manifest")
            staging_dir = (
                production_root / "scene_composites" / ".staging" / "crash"
            )
            staged_output = staging_dir / "output.png"
            staged_manifest = staging_dir / "manifest.json"
            staged_output.parent.mkdir(parents=True)
            staged_output.write_bytes(b"new-output")
            staged_manifest.write_bytes(b"new-manifest")

            script = textwrap.dedent(
                f"""
                import os
                from pathlib import Path
                from scripts import composite_scene_assets as module

                root = Path({str(production_root)!r})
                output_path = Path({str(output_path)!r})
                manifest_path = Path({str(manifest_path)!r})
                staging_dir = Path({str(staging_dir)!r})
                staged_output = Path({str(staged_output)!r})
                staged_manifest = Path({str(staged_manifest)!r})
                original_replace = module._replace_file

                def crash_after_output(source, destination):
                    original_replace(source, destination)
                    if Path(destination) == output_path:
                        os._exit(17)

                module._replace_file = crash_after_output
                module._publish_staged_artifacts(
                    root,
                    [
                        module._StagedArtifact(staged_output, output_path),
                        module._StagedArtifact(staged_manifest, manifest_path),
                    ],
                    staging_dir=staging_dir,
                )
                """
            )
            result = subprocess.run(
                [sys.executable, "-c", script],
                cwd=Path(__file__).resolve().parents[1],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(result.returncode, 17, result.stderr)
            self.assertEqual(output_path.read_bytes(), b"new-output")
            self.assertEqual(manifest_path.read_bytes(), b"trusted-manifest")

            module._recover_incomplete_transactions(production_root)
            self.assertEqual(output_path.read_bytes(), b"trusted-output")
            self.assertEqual(manifest_path.read_bytes(), b"trusted-manifest")
            self.assertFalse(staging_dir.exists())
            transactions = (
                production_root / "scene_composites" / ".transactions"
            )
            self.assertFalse(
                transactions.exists() and any(transactions.iterdir())
            )

    def test_batch_lock_excludes_a_second_process(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            started = production_root / "lock-started"
            acquired = production_root / "lock-acquired"
            script = textwrap.dedent(
                f"""
                from pathlib import Path
                from scripts import composite_scene_assets as module

                root = Path({str(production_root)!r})
                started = Path({str(started)!r})
                acquired = Path({str(acquired)!r})
                started.write_text("started", encoding="utf-8")
                with module._exclusive_batch_lock(root):
                    acquired.write_text("acquired", encoding="utf-8")
                """
            )
            process: subprocess.Popen[str] | None = None
            try:
                with module._exclusive_batch_lock(production_root):
                    process = subprocess.Popen(
                        [sys.executable, "-c", script],
                        cwd=Path(__file__).resolve().parents[1],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                    )
                    deadline = time.monotonic() + 10
                    while not started.exists() and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertTrue(started.exists())
                    time.sleep(0.25)
                    self.assertFalse(acquired.exists())
                stdout, stderr = process.communicate(timeout=10)
                self.assertEqual(process.returncode, 0, stderr or stdout)
                self.assertTrue(acquired.is_file())
            finally:
                if process is not None and process.poll() is None:
                    process.kill()
                    process.wait(timeout=10)

    def test_windows_file_lock_retries_until_exclusive_lock_is_available(
        self,
    ) -> None:
        class FakeMsvcrt:
            LK_LOCK = 1
            LK_NBLCK = 2
            calls: list[tuple[int, int]] = []

            @classmethod
            def locking(cls, _fd: int, mode: int, count: int) -> None:
                cls.calls.append((mode, count))
                if mode == cls.LK_LOCK:
                    return
                if len(cls.calls) < 4:
                    raise OSError(errno.EACCES, "lock is currently held")

        with tempfile.TemporaryDirectory() as directory:
            lock_path = Path(directory) / "batch.lock"
            lock_path.write_bytes(b"\0")
            with lock_path.open("a+b") as handle, mock.patch.object(
                module,
                "msvcrt",
                FakeMsvcrt,
            ), mock.patch.object(time, "sleep") as sleep:
                module._lock_file_handle(handle)

        self.assertEqual(
            FakeMsvcrt.calls,
            [(FakeMsvcrt.LK_NBLCK, 1)] * 4,
        )
        self.assertEqual(sleep.call_count, 3)

    def test_concurrent_batches_serialize_manifest_read_merge_and_write(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            manifest, _manifest_value, assets = write_render_manifest(
                production_root
            )
            first = write_render_context(
                production_root,
                scene_id="18",
                role_id="zeng_xian",
                asset_manifest=manifest,
                assets=assets,
            )
            second = write_render_context(
                production_root,
                scene_id="27",
                role_id="jiajing",
                asset_manifest=manifest,
                assets=assets,
            )

            first_entered = threading.Event()
            second_attempted = threading.Event()
            second_entered = threading.Event()
            interleaved = threading.Event()
            release_first = threading.Event()
            state_lock = threading.Lock()
            active = 0
            original_render = module._render_preflighted_scene

            def controlled_render(context: object, stage_dir: Path) -> object:
                nonlocal active
                plan = getattr(context, "plan")
                scene_id = str(plan["scene_id"])
                with state_lock:
                    active += 1
                    if active > 1:
                        interleaved.set()
                try:
                    if scene_id == "18":
                        first_entered.set()
                        if not release_first.wait(timeout=10):
                            raise AssertionError("timed out waiting to release batch one")
                    else:
                        second_entered.set()
                    return original_render(context, stage_dir)
                finally:
                    with state_lock:
                        active -= 1

            def run_second_batch() -> dict[str, object]:
                second_attempted.set()
                return module.render_batch(
                    production_root,
                    scene_ids=["27"],
                    after_pilot=False,
                )

            with mock.patch.object(
                module,
                "_load_detection_session",
                return_value=object(),
            ), mock.patch.object(
                module.identity_qa,
                "detect_faces",
                side_effect=[[first.target_detection], [second.target_detection]],
            ), mock.patch.object(
                module,
                "_render_preflighted_scene",
                side_effect=controlled_render,
            ), ThreadPoolExecutor(max_workers=2) as executor:
                first_future = executor.submit(
                    module.render_batch,
                    production_root,
                    scene_ids=["18"],
                    after_pilot=False,
                )
                self.assertTrue(first_entered.wait(timeout=10))
                second_future = executor.submit(run_second_batch)
                self.assertTrue(second_attempted.wait(timeout=10))
                self.assertFalse(second_entered.wait(timeout=0.25))
                self.assertFalse(interleaved.is_set())
                release_first.set()
                first_future.result(timeout=30)
                second_future.result(timeout=30)

            records = module.validate_composite_manifest(first.manifest_path)
            self.assertEqual(tuple(records), ("18", "27"))
            self.assertEqual(records["18"]["status"], "rendered")
            self.assertEqual(records["27"]["status"], "rendered")

    def test_missing_composite_output_is_a_composite_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            fixture = write_render_context(production_root)
            with mock.patch.object(
                module,
                "_load_detection_session",
                return_value=object(),
            ), mock.patch.object(
                module.identity_qa,
                "detect_faces",
                return_value=[fixture.target_detection],
            ):
                module.render_batch(
                    production_root,
                    scene_ids=["18"],
                    after_pilot=False,
                )
            fixture.output_path.unlink()
            with self.assertRaisesRegex(module.CompositeError, "output"):
                module.validate_composite_manifest(fixture.manifest_path)

    def test_rejected_pilot_gate_blocks_batch_before_scene_rendering(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            write_render_context(production_root)
            with mock.patch(
                "scripts.build_609_quality_v2.require_pilot_gate",
                create=True,
                return_value={
                    "status": "rejected",
                    "scene_ids": ["18", "45", "58"],
                },
            ), mock.patch.object(module, "render_scene") as render_scene:
                with self.assertRaisesRegex(module.CompositeError, "Pilot gate"):
                    module.render_batch(
                        production_root,
                        scene_ids=["18"],
                        after_pilot=True,
                    )
            render_scene.assert_not_called()
            self.assertFalse(
                (production_root / "scene_composites" / "manifest.json").exists()
            )

    def test_missing_pilot_gate_writes_no_remaining_scene_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            fixture = write_render_context(
                production_root,
                scene_id="19",
            )
            before = artifact_snapshot(production_root)

            with self.assertRaisesRegex(module.CompositeError, "Pilot gate"):
                module.render_batch(
                    production_root,
                    scene_ids=["19"],
                    after_pilot=True,
                )

            self.assertEqual(artifact_snapshot(production_root), before)
            self.assertFalse(fixture.output_path.exists())
            self.assertFalse(fixture.report_path.exists())
            self.assertFalse(fixture.layer_dir.exists())

    def test_pilot_manifest_path_is_valid_composite_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            fixture = write_render_context(production_root)
            with mock.patch.object(
                module,
                "_load_detection_session",
                return_value=object(),
            ), mock.patch.object(
                module.identity_qa,
                "detect_faces",
                return_value=[fixture.target_detection],
            ):
                module.render_batch(
                    production_root,
                    scene_ids=["18"],
                    after_pilot=False,
                )

            pilot_manifest = (
                production_root
                / "scene_composites"
                / "pilot_manifest.json"
            )
            pilot_manifest.write_bytes(fixture.manifest_path.read_bytes())
            records = module.validate_composite_manifest(pilot_manifest)
            self.assertEqual(set(records), {"18"})

    def test_batch_requires_the_exact_canonical_sixty_scene_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            production_root = (
                Path(directory) / "productions" / "609_quality_v2"
            )
            write_render_context(production_root)
            with mock.patch.object(
                module,
                "CAST_BY_SCENE",
                {"18": CAST_BY_SCENE["18"]},
            ), mock.patch.object(module, "render_scene") as render_scene:
                with self.assertRaisesRegex(module.CompositeError, "scene catalog"):
                    module.render_batch(
                        production_root,
                        scene_ids=["18"],
                        after_pilot=False,
                    )
            render_scene.assert_not_called()


if __name__ == "__main__":
    unittest.main()

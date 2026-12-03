from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw

from scripts import identity_qa as module
from scripts import build_609_quality_v2 as builder
from scripts.build_609_quality_v2 import CastMember, SceneCast


def expected_video_scene() -> SceneCast:
    return SceneCast(
        (CastMember("zeng_xian", "prime", 1, "lead"),),
        "required",
        "none",
    )


def synthetic_yunet_outputs_for_test() -> dict[str, np.ndarray]:
    outputs: dict[str, np.ndarray] = {}
    for stride, count in ((8, 6400), (16, 1600), (32, 400)):
        outputs[f"cls_{stride}"] = np.zeros((1, count, 1), dtype=np.float32)
        outputs[f"obj_{stride}"] = np.zeros((1, count, 1), dtype=np.float32)
        outputs[f"bbox_{stride}"] = np.zeros((1, count, 4), dtype=np.float32)
        outputs[f"kps_{stride}"] = np.zeros((1, count, 10), dtype=np.float32)
    row, column, stride = 18, 22, 8
    index = row * (640 // stride) + column
    outputs["cls_8"][0, index, 0] = 1.0
    outputs["obj_8"][0, index, 0] = 1.0
    outputs["bbox_8"][0, index] = np.array(
        [0.0, 0.0, np.log(5.0), np.log(6.0)],
        dtype=np.float32,
    )
    outputs["kps_8"][0, index] = np.array(
        [0.2, 0.3, 0.4, 0.3, 0.5, 0.5, 0.35, 0.7, 0.65, 0.7],
        dtype=np.float32,
    )
    return outputs


def face_box(left: float, top: float) -> module.FaceDetection:
    return module.FaceDetection(
        bbox=(left, top, left + 40, top + 48),
        landmarks=(
            (left + 10, top + 12),
            (left + 30, top + 12),
            (left + 20, top + 24),
            (left + 12, top + 36),
            (left + 28, top + 36),
        ),
        score=0.99,
    )


def valid_manifest(identity_dir: Path) -> tuple[Path, Path]:
    heads = identity_dir / "canonical_heads"
    crops = identity_dir / "face_crops"
    source_portraits = identity_dir / "source_portraits"
    heads.mkdir(parents=True, exist_ok=True)
    crops.mkdir(parents=True, exist_ok=True)
    source_portraits.mkdir(parents=True, exist_ok=True)
    rows = []
    for role_id, stage_id in module.CANONICAL_HEAD_SPECS.items():
        head = heads / f"{role_id}.png"
        crop = crops / f"{role_id}.png"
        Image.new(
            "RGB",
            module.CANONICAL_HEAD_ASSET_DIMENSIONS,
            (40, 40, 40),
        ).save(head)
        if role_id == "zhang_cong":
            source_portrait = source_portraits / "zhang_cong.jpg"
            shutil.copyfile(
                module.REPOSITORY_ROOT / module.ZHANG_CONG_PINNED_SOURCE["path"],
                source_portrait,
            )
            source_path = source_portrait
            source_status = "historical_portrait"
        else:
            source_path = head
            source_status = "existing_stylized_head"
        Image.new("RGB", (112, 112), (50, 50, 50)).save(crop)
        head_hash = hashlib.sha256(head.read_bytes()).hexdigest()
        source_hash = hashlib.sha256(source_path.read_bytes()).hexdigest()
        crop_hash = hashlib.sha256(crop.read_bytes()).hexdigest()
        rows.append(
            {
                "role_id": role_id,
                "display_name": role_id,
                "stage_id": stage_id,
                "source_status": source_status,
                "source_portrait": (
                    f"source_portraits/{source_path.name}"
                    if role_id == "zhang_cong"
                    else f"canonical_heads/{role_id}.png"
                ),
                "source_portrait_sha256": source_hash,
                "source_sha256": source_hash,
                "canonical_head": f"canonical_heads/{role_id}.png",
                "canonical_head_sha256": head_hash,
                "face_crop": f"face_crops/{role_id}.png",
                "face_crop_sha256": crop_hash,
                "approved_at": "2026-11-29T20:00:00+08:00",
            }
        )
    manifest_path = identity_dir / "identity_manifest.json"
    manifest_path.write_text(
        json.dumps({"schema_version": 1, "roles": rows}, indent=2),
        encoding="utf-8",
    )
    return manifest_path, identity_dir


def approved_zhang_cong_head(root: Path) -> tuple[Path, Path]:
    head = root / "zhang_cong_elder.png"
    approval = root / "zhang_cong_head_approval.json"
    Image.new(
        "RGB",
        module.CANONICAL_HEAD_ASSET_DIMENSIONS,
        (90, 70, 50),
    ).save(head)
    module.approve_zhang_cong_head(
        head,
        approval,
        operator="identity-reviewer",
        reason="approved after local visual inspection",
        approved_at="2026-11-29T22:00:00+08:00",
    )
    return head, approval


class IdentityQaTests(unittest.TestCase):
    def test_letterbox_maps_points_back_to_original_image(self) -> None:
        image = Image.new("RGB", (1920, 1080), "white")
        _, transform = module.letterbox_rgb(image)
        restored = module.restore_point(
            (
                transform["pad_x"] + 100 * transform["scale"],
                transform["pad_y"] + 50 * transform["scale"],
            ),
            transform,
        )
        self.assertAlmostEqual(restored[0], 100, places=4)
        self.assertAlmostEqual(restored[1], 50, places=4)

    def test_synthetic_yunet_decode_returns_expected_box_and_landmarks(self) -> None:
        outputs = synthetic_yunet_outputs_for_test()
        faces = module.decode_yunet(
            outputs,
            {
                "scale": 1.0,
                "pad_x": 0.0,
                "pad_y": 0.0,
                "original_width": 640.0,
                "original_height": 640.0,
            },
            score_threshold=0.8,
            nms_threshold=0.3,
        )
        self.assertEqual(len(faces), 1)
        self.assertAlmostEqual(faces[0].bbox[0], 156.0, places=2)
        self.assertAlmostEqual(faces[0].bbox[1], 120.0, places=2)
        self.assertEqual(len(faces[0].landmarks), 5)

    def test_merge_prefers_full_frame_and_keeps_tile_only_small_face(self) -> None:
        full_face = face_box(600, 180)
        tile_duplicate = module.FaceDetection(
            bbox=(
                full_face.bbox[0] + 2,
                full_face.bbox[1] - 1,
                full_face.bbox[2] + 3,
                full_face.bbox[3] + 2,
            ),
            landmarks=full_face.landmarks,
            score=0.99,
        )
        small_tile_face = face_box(1500, 720)

        merged = module.merge_face_detections(
            [full_face],
            [tile_duplicate, small_tile_face],
        )

        self.assertEqual(merged, [full_face, small_tile_face])

    def test_face_detection_combines_full_frame_and_overlapping_tiles(self) -> None:
        image = Image.new("RGB", (1920, 1080), "white")
        full_face = face_box(600, 180)
        small_face = face_box(1500, 720)
        regions: list[tuple[int, int, int, int]] = []

        def detect_region(
            _image: Image.Image,
            region: tuple[int, int, int, int],
            _session: object,
            *,
            score_threshold: float,
            min_face_pixels: int,
        ) -> list[module.FaceDetection]:
            self.assertEqual(score_threshold, 0.85)
            self.assertEqual(min_face_pixels, 48)
            regions.append(region)
            if region == (0, 0, 1920, 1080):
                return [full_face]
            if region[0] <= 1500 < region[2] and region[1] <= 720 < region[3]:
                return [small_face]
            return []

        with mock.patch.object(
            module,
            "_detect_faces_in_region",
            side_effect=detect_region,
        ):
            faces = module.detect_faces(
                image,
                mock.Mock(),
                score_threshold=0.85,
                min_face_pixels=48,
            )

        self.assertEqual(len(regions), 7)
        self.assertEqual(regions[0], (0, 0, 1920, 1080))
        self.assertIn(small_face, faces)
        self.assertIn(full_face, faces)

    def test_alignment_uses_exact_similarity_transform(self) -> None:
        source = np.array(
            [
                [10.0, 20.0],
                [100.0, 25.0],
                [50.0, 90.0],
                [20.0, 150.0],
                [140.0, 140.0],
            ],
            dtype=np.float64,
        )
        rotation = np.array([[0.8, -0.6], [0.6, 0.8]], dtype=np.float64)
        expected_rotation = rotation * 1.3
        expected_translation = np.array([13.0, -7.0], dtype=np.float64)
        target = source @ expected_rotation.T + expected_translation

        transform = module._umeyama_transform(source, target)
        predicted = source @ transform[:2, :2].T + transform[:2, 2]

        np.testing.assert_allclose(predicted, target, atol=1e-9)

    def test_sface_embedding_rejects_non_aligned_dimensions(self) -> None:
        with self.assertRaisesRegex(
            module.IdentityQaError,
            "SFace input must be 112x112, got 1312x736",
        ):
            module._sface_embedding(
                Image.new("RGB", module.CANONICAL_HEAD_ASSET_DIMENSIONS),
                mock.Mock(),
            )

    def test_align_face_transforms_output_pixels_from_source_landmarks(self) -> None:
        source = np.array(
            [
                [20.0, 24.0],
                [80.0, 24.0],
                [50.0, 64.0],
                [32.0, 96.0],
                [68.0, 96.0],
            ],
            dtype=np.float64,
        )
        transform = module._umeyama_transform(source, module.SFACE_REFERENCE_POINTS)
        predicted = source @ transform[:2, :2].T + transform[:2, 2]
        np.testing.assert_allclose(predicted, module.SFACE_REFERENCE_POINTS, atol=5.0)
        image = Image.new("RGB", (128, 128), (0, 0, 0))
        draw = ImageDraw.Draw(image)
        for point in source:
            draw.ellipse(
                (point[0] - 1.0, point[1] - 1.0, point[0] + 1.0, point[1] + 1.0),
                fill=(255, 255, 255),
            )
        aligned = module.align_face(image, tuple(map(tuple, source)))
        values = np.asarray(aligned)
        marker_coordinates = np.column_stack(
            np.nonzero(values.sum(axis=-1) >= 255)
        )[:, ::-1].astype(np.float64)
        self.assertGreater(len(marker_coordinates), 0)
        for target_point in module.SFACE_REFERENCE_POINTS:
            x, y = (int(round(float(value))) for value in target_point)
            nearest_distance = np.min(
                np.linalg.norm(marker_coordinates - np.array((x, y)), axis=1)
            )
            self.assertLessEqual(nearest_distance, 5.0)

    def test_role_matching_rejects_swap_instead_of_reusing_one_face(self) -> None:
        canonical = {
            role_id: np.eye(8, dtype=np.float32)[index]
            for index, role_id in enumerate(module.CANONICAL_HEAD_SPECS)
        }
        faces = [
            module.FaceSample(np.eye(8, dtype=np.float32)[1], face_box(10, 10), 0.99),
        ]
        expected = SceneCast(
            (
                CastMember("yan_song", "elder", 1, "lead"),
                CastMember("yan_shifan", "prime", 2, "lead"),
            ),
            "required",
            "none",
        )
        result = module.match_expected_roles(
            faces,
            expected,
            canonical,
            module.IdentityThresholds(min_cosine=0.40, min_margin=0.05, min_face_pixels=32),
        )
        self.assertEqual(result["status"], "rejected")
        self.assertIn("missing_role:yan_song", result["issues"])

    def test_margin_is_role_specific_not_global_best_minus_second(self) -> None:
        canonical = {
            role_id: np.eye(8, dtype=np.float32)[index]
            for index, role_id in enumerate(module.CANONICAL_HEAD_SPECS)
        }
        face_embedding = (
            0.58 * canonical["jiajing"] + 0.42 * canonical["yan_song"]
        )
        face = module.FaceSample(face_embedding, face_box(10, 10), 0.99)
        expected = SceneCast(
            (CastMember("yan_song", "elder", 1, "lead"),),
            "required",
            "none",
        )
        result = module.match_expected_roles(
            [face],
            expected,
            canonical,
            module.IdentityThresholds(
                min_cosine=0.40,
                min_margin=0.05,
                min_face_pixels=32,
            ),
        )
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["issues"], ["missing_role:yan_song"])
        self.assertEqual(result["matches"], [])

    def test_role_specific_margin_overrides_global_fallback(self) -> None:
        canonical = {
            role_id: np.eye(8, dtype=np.float32)[index]
            for index, role_id in enumerate(module.CANONICAL_HEAD_SPECS)
        }
        face_embedding = (
            0.54 * canonical["yan_song"] + 0.46 * canonical["jiajing"]
        )
        face = module.FaceSample(face_embedding, face_box(10, 10), 0.99)
        expected = SceneCast(
            (CastMember("yan_song", "elder", 1, "lead"),),
            "required",
            "none",
        )
        result = module.match_expected_roles(
            [face],
            expected,
            canonical,
            module.IdentityThresholds(
                min_cosine=0.40,
                min_margin=0.35,
                min_face_pixels=32,
                role_min_margins={
                    role_id: 0.08 for role_id in module.CANONICAL_HEAD_SPECS
                },
            ),
        )

        self.assertEqual(result["status"], "accepted")
        self.assertEqual(result["matches"][0]["role_id"], "yan_song")

    def test_character_asset_requires_one_face_and_role_specific_margin(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            identity_dir = root / "identity"
            head_dir = identity_dir / "canonical_heads"
            head_dir.mkdir(parents=True)
            crop_dir = identity_dir / "face_crops"
            crop_dir.mkdir(parents=True)
            source_dir = identity_dir / "source_portraits"
            source_dir.mkdir(parents=True)
            model_dir = root / "models"
            model_dir.mkdir()
            entries = {}
            for index, role_id in enumerate(module.CANONICAL_HEAD_SPECS):
                head = head_dir / f"{role_id}.png"
                Image.new(
                    "RGBA",
                    module.CANONICAL_HEAD_ASSET_DIMENSIONS,
                    (20 + index, 30 + index, 40 + index, 255),
                ).save(head)
                entries[role_id] = {
                    "role_id": role_id,
                    "canonical_head": f"canonical_heads/{role_id}.png",
                    "canonical_head_sha256": hashlib.sha256(
                        head.read_bytes()
                    ).hexdigest(),
                }
                crop = crop_dir / f"{role_id}.png"
                Image.new("RGB", (112, 112), (50, 50, 50)).save(crop)
                if role_id == "zhang_cong":
                    source_path = source_dir / "zhang_cong.jpg"
                    shutil.copyfile(
                        module.REPOSITORY_ROOT
                        / module.ZHANG_CONG_PINNED_SOURCE["path"],
                        source_path,
                    )
                    source_value = f"source_portraits/{source_path.name}"
                    source_hash = hashlib.sha256(source_path.read_bytes()).hexdigest()
                    source_status = "historical_portrait"
                else:
                    source_value = f"canonical_heads/{role_id}.png"
                    source_hash = entries[role_id]["canonical_head_sha256"]
                    source_status = "existing_stylized_head"
                entries[role_id].update(
                    {
                        "source_status": source_status,
                        "source_portrait": source_value,
                        "source_portrait_sha256": source_hash,
                        "face_crop": f"face_crops/{role_id}.png",
                        "face_crop_sha256": hashlib.sha256(
                            crop.read_bytes()
                        ).hexdigest(),
                        "approved_at": "2026-11-29T20:00:00+08:00",
                    }
                )
            identity_manifest = identity_dir / "identity_manifest.json"
            identity_manifest.write_text(
                json.dumps({"schema_version": 1, "roles": list(entries.values())}),
                encoding="utf-8",
            )
            asset = root / "asset.png"
            Image.new("RGB", (1920, 1080), (100, 80, 60)).save(asset)
            canonical = {
                role_id: np.eye(8, dtype=np.float32)[index]
                for index, role_id in enumerate(module.CANONICAL_HEAD_SPECS)
            }
            face = face_box(600, 100)
            thresholds = module.IdentityThresholds(
                role_min_margins={
                    role_id: 0.05 for role_id in module.CANONICAL_HEAD_SPECS
                }
            )
            calls: list[tuple[mock.Mock, mock.Mock]] = []

            def evaluate(
                detections: list[module.FaceSample],
            ) -> dict[str, object]:
                with mock.patch.object(
                    module,
                    "detect_faces",
                    return_value=detections,
                ) as detect, mock.patch.object(
                    module,
                    "_sface_embedding",
                    return_value=canonical["zeng_xian"],
                ), mock.patch.object(
                    module,
                    "_read_identity_manifest",
                    return_value=(entries, canonical),
                ), mock.patch.object(
                    module,
                    "ensure_model",
                ) as ensure_model, mock.patch.object(
                    module,
                    "_onnx_session",
                    return_value=mock.Mock(),
                ):
                    report = module.evaluate_character_asset(
                        asset,
                        "zeng_xian",
                        head_dir / "zeng_xian.png",
                        identity_manifest,
                        model_dir,
                        thresholds,
                    )
                    calls.append((detect, ensure_model))
                    return report

            accepted = evaluate([face])
            self.assertEqual(accepted["status"], "accepted")
            self.assertEqual(accepted["target"]["role_id"], "zeng_xian")
            detect, ensure_model = calls[0]
            detect.assert_called_once()
            ensure_model.assert_has_calls(
                [
                    mock.call(
                        model_dir / module.YUNET["name"],
                        url=str(module.YUNET["url"]),
                        expected_bytes=int(module.YUNET["bytes"]),
                        expected_sha256=str(module.YUNET["sha256"]),
                    ),
                    mock.call(
                        model_dir / module.SFACE["name"],
                        url=str(module.SFACE["url"]),
                        expected_bytes=int(module.SFACE["bytes"]),
                        expected_sha256=str(module.SFACE["sha256"]),
                    ),
                ]
            )
            rejected = evaluate(
                [
                    face,
                    face_box(100, 100),
                ]
            )
            self.assertEqual(rejected["status"], "rejected")
            self.assertIn("asset_face_count:2", rejected["issues"])
            self.assertEqual(calls[-1][0].call_count, 1)

    def test_character_asset_rejects_wrong_or_missing_sface_before_session(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            identity_manifest, identity_dir = valid_manifest(root / "identity")
            head = identity_dir / "canonical_heads" / "zeng_xian.png"
            asset = root / "asset.png"
            Image.new("RGB", (1920, 1080), (100, 80, 60)).save(asset)
            thresholds = module.IdentityThresholds(
                role_min_margins={
                    role_id: 0.05 for role_id in module.CANONICAL_HEAD_SPECS
                }
            )
            real_ensure_model = module.ensure_model

            for label, sface_bytes in (
                ("wrong", b"wrong SFACE"),
                ("missing", None),
            ):
                with self.subTest(label=label):
                    model_dir = root / label / "models"
                    model_dir.mkdir(parents=True)
                    if sface_bytes is not None:
                        (model_dir / module.SFACE["name"]).write_bytes(sface_bytes)

                    def ensure_without_yunet_download(
                        path: Path,
                        **kwargs: object,
                    ) -> object:
                        if Path(path).name == module.YUNET["name"]:
                            return None
                        return real_ensure_model(path, **kwargs)

                    with mock.patch.object(
                        module,
                        "ensure_model",
                        side_effect=ensure_without_yunet_download,
                    ) as ensure_model, mock.patch.object(
                        module,
                        "_download_to_part",
                        side_effect=module.IdentityQaError("offline model fixture"),
                    ) as download, mock.patch.object(
                        module,
                        "_onnx_session",
                        side_effect=AssertionError(
                            "session opened before model verification"
                        ),
                    ) as onnx_session, mock.patch.object(
                        module,
                        "detect_faces",
                    ) as detect:
                        with self.assertRaises(module.IdentityQaError):
                            module.evaluate_character_asset(
                                asset,
                                "zeng_xian",
                                head,
                                identity_manifest,
                                model_dir,
                                thresholds,
                            )

                    self.assertEqual(ensure_model.call_count, 2)
                    self.assertEqual(
                        ensure_model.call_args_list[1],
                        mock.call(
                            model_dir / module.SFACE["name"],
                            url=str(module.SFACE["url"]),
                            expected_bytes=int(module.SFACE["bytes"]),
                            expected_sha256=str(module.SFACE["sha256"]),
                        ),
                    )
                    if sface_bytes is None:
                        download.assert_called_once()
                        self.assertEqual(
                            download.call_args.args[0],
                            model_dir / module.SFACE["name"],
                        )
                        self.assertEqual(
                            download.call_args.args[1],
                            str(module.SFACE["url"]),
                        )
                    else:
                        download.assert_not_called()
                    onnx_session.assert_not_called()
                    detect.assert_not_called()

    def test_visibility_and_zero_face_semantics_do_not_raise(self) -> None:
        canonical = {
            role_id: np.eye(8, dtype=np.float32)[index]
            for index, role_id in enumerate(module.CANONICAL_HEAD_SPECS)
        }
        thresholds = module.IdentityThresholds(
            min_cosine=0.40,
            min_margin=0.05,
            min_face_pixels=32,
        )
        hidden = SceneCast(
            (CastMember("yan_song", "elder", 1, "lead"),),
            "hidden",
            "none",
        )
        required = SceneCast(
            (CastMember("yan_song", "elder", 1, "lead"),),
            "required",
            "none",
        )
        partial = SceneCast(
            (CastMember("yan_song", "elder", 1, "support"),),
            "partial",
            "none",
        )
        self.assertEqual(
            module.match_expected_roles([], hidden, canonical, thresholds),
            {"status": "review_required", "issues": [], "matches": []},
        )
        self.assertEqual(
            module.match_expected_roles([], required, canonical, thresholds),
            {
                "status": "rejected",
                "issues": ["missing_role:yan_song"],
                "matches": [],
            },
        )
        self.assertEqual(
            module.match_expected_roles([], partial, canonical, thresholds),
            {
                "status": "review_required",
                "issues": ["missing_role:yan_song"],
                "matches": [],
            },
        )
        extra = SceneCast(
            (CastMember("yan_song", "elder", 1, "lead"),),
            "required",
            "none",
        )
        result = module.match_expected_roles(
            [
                module.FaceSample(canonical["yan_song"], face_box(10, 10), 0.99),
                module.FaceSample(canonical["yan_shifan"], face_box(80, 80), 0.99),
            ],
            extra,
            canonical,
            thresholds,
        )
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["issues"], ["too_many_faces"])

    def test_identity_thresholds_reject_values_below_fixed_floors(self) -> None:
        with self.assertRaisesRegex(module.IdentityQaError, "below required fixed floor"):
            module.IdentityThresholds(min_cosine=0.39)
        with self.assertRaisesRegex(module.IdentityQaError, "below required fixed floor"):
            module.IdentityThresholds(min_margin=0.04)
        with self.assertRaisesRegex(module.IdentityQaError, "below required fixed floor"):
            module.IdentityThresholds(detector_score=0.84)

    def test_zhang_cong_approval_is_bound_to_generated_head_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            head = root / "zhang_cong_elder.png"
            approval = root / "zhang_cong_head_approval.json"
            Image.new(
                "RGB",
                module.CANONICAL_HEAD_ASSET_DIMENSIONS,
                (40, 40, 40),
            ).save(head)

            entry = module.approve_zhang_cong_head(
                head,
                approval,
                operator="identity-reviewer",
                reason="features match the pinned historical portrait",
                approved_at="2026-11-29T22:00:00+08:00",
            )
            self.assertEqual(entry["role_id"], "zhang_cong")
            self.assertEqual(
                entry["canonical_head_sha256"],
                hashlib.sha256(head.read_bytes()).hexdigest(),
            )
            self.assertEqual(
                module._read_zhang_cong_approval(approval, head),
                entry,
            )

            Image.new(
                "RGB",
                module.CANONICAL_HEAD_ASSET_DIMENSIONS,
                (41, 41, 41),
            ).save(head)
            with self.assertRaisesRegex(
                module.IdentityQaError,
                "Zhang Cong approval SHA-256 mismatch",
            ):
                module._read_zhang_cong_approval(approval, head)

    def test_zhang_cong_approval_requires_timezone_aware_timestamp(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            head = root / "zhang_cong_elder.png"
            Image.new(
                "RGB",
                module.CANONICAL_HEAD_ASSET_DIMENSIONS,
                (40, 40, 40),
            ).save(head)

            with self.assertRaisesRegex(
                module.IdentityQaError,
                "approved_at must include a timezone",
            ):
                module.approve_zhang_cong_head(
                    head,
                    root / "zhang_cong_head_approval.json",
                    operator="identity-reviewer",
                    reason="features match the pinned historical portrait",
                    approved_at="2026-11-29T22:00:00",
                )

    def test_identity_command_blocks_zhang_cong_runtime_pending_head(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest, _ = valid_manifest(Path(directory) / "identity")
            value = json.loads(manifest.read_text(encoding="utf-8"))
            value["roles"][7]["source_status"] = "existing_stylized_head"
            value["roles"][7]["approved_at"] = "2026-11-29T20:00:00+08:00"
            manifest.write_text(json.dumps(value), encoding="utf-8")
            expected = SceneCast(
                (CastMember("zhang_cong", "elder", 1, "lead"),),
                "required",
                "none",
            )
            with self.assertRaisesRegex(
                module.IdentityQaError,
                "Zhang Cong canonical head is not approved",
            ):
                module.evaluate_scene_image(
                    Path("unused.png"),
                    expected,
                    manifest,
                    Path("models"),
                module.IdentityThresholds(),
            )

    def test_explicitly_approved_zhang_cong_evaluation_is_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest, _ = valid_manifest(Path(directory) / "identity")
            scene = Path(directory) / "scene.png"
            Image.new("RGB", (96, 120), "white").save(scene)
            detection = face_box(10, 10)
            expected = SceneCast(
                (CastMember("zhang_cong", "elder", 1, "lead"),),
                "required",
                "none",
            )
            with (
                mock.patch.object(module, "ensure_model"),
                mock.patch.object(module, "_onnx_session"),
                mock.patch.object(module, "decode_yunet", return_value=[detection]),
                mock.patch.object(
                    module,
                    "_sface_embedding",
                    return_value=np.array([1.0, 0.0], dtype=np.float32),
                ),
            ):
                result = module.evaluate_scene_image(
                    scene,
                    expected,
                    manifest,
                    Path("unused-model-dir"),
                    module.IdentityThresholds(
                        min_cosine=0.90,
                        min_margin=0.05,
                        min_face_pixels=32,
                    ),
                )
            self.assertEqual(result["status"], "rejected")
            self.assertEqual(result["issues"], ["missing_role:zhang_cong"])

    def test_pending_zhang_cong_blocks_before_detection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest, _ = valid_manifest(Path(directory) / "identity")
            value = json.loads(manifest.read_text(encoding="utf-8"))
            value["roles"][-1]["approved_at"] = None
            manifest.write_text(json.dumps(value), encoding="utf-8")
            with mock.patch.object(
                module,
                "_onnx_session",
                side_effect=AssertionError("models loaded before approval gate"),
            ):
                with self.assertRaisesRegex(
                    module.IdentityQaError,
                    "Zhang Cong canonical head is pending approval",
                ):
                    module.evaluate_scene_image(
                        Path("unused.png"),
                        SceneCast(
                            (CastMember("zhang_cong", "elder", 1, "lead"),),
                            "required",
                            "none",
                        ),
                        manifest,
                        Path("models"),
                        module.IdentityThresholds(),
                    )

    def test_evaluate_closes_image_when_detection_session_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest, _ = valid_manifest(Path(directory) / "identity")
            scene = Path(directory) / "scene.png"
            Image.new("RGB", (96, 120), "white").save(scene)
            opened: list[Image.Image] = []
            close_calls: list[bool] = []
            real_open = Image.open

            def tracked_open(path, *args, **kwargs):
                if Path(path) == scene:
                    image = Image.new("RGB", (96, 120), "white")
                    opened.append(image)
                    real_close = image.close

                    def tracked_close():
                        close_calls.append(True)
                        real_close()

                    image.close = tracked_close
                    return image
                return real_open(path, *args, **kwargs)

            def session_factory(path: Path):
                if Path(path).name == module.SFACE["name"]:
                    return mock.Mock()
                raise module.IdentityQaError("detection session unavailable")

            with (
                mock.patch.object(module.Image, "open", side_effect=tracked_open),
                mock.patch.object(module, "ensure_model") as ensure_model,
                mock.patch.object(module, "_onnx_session", side_effect=session_factory),
                mock.patch.object(
                    module,
                    "_sface_embedding",
                    return_value=np.zeros(128, dtype=np.float32),
                ),
            ):
                with self.assertRaisesRegex(
                    module.IdentityQaError,
                    "detection session unavailable",
                ):
                    module.evaluate_scene_image(
                        scene,
                        SceneCast(
                            (CastMember("yan_song", "elder", 1, "lead"),),
                            "required",
                            "none",
                        ),
                        manifest,
                        Path("unused-model-dir"),
                        module.IdentityThresholds(),
                    )
            self.assertEqual(len(opened), 1)
            self.assertEqual(close_calls, [True])
            model_dir = Path("unused-model-dir")
            self.assertEqual(
                ensure_model.mock_calls,
                [
                    mock.call(
                        model_dir / module.YUNET["name"],
                        url=str(module.YUNET["url"]),
                        expected_bytes=int(module.YUNET["bytes"]),
                        expected_sha256=str(module.YUNET["sha256"]),
                    ),
                ],
            )

    def test_full_canonical_margin_rejects_near_match_to_absent_role(self) -> None:
        canonical = {
            role_id: np.eye(8, dtype=np.float32)[index]
            for index, role_id in enumerate(module.CANONICAL_HEAD_SPECS)
        }
        near_role = 0.51 * canonical["yan_song"] + 0.49 * canonical["jiajing"]
        face = module.FaceSample(
            near_role,
            face_box(10, 10),
            0.99,
        )
        expected = SceneCast(
            (CastMember("yan_song", "elder", 1, "lead"),),
            "required",
            "none",
        )
        result = module.match_expected_roles(
            [face],
            expected,
            canonical,
            module.IdentityThresholds(
                min_cosine=0.40,
                min_margin=0.05,
                min_face_pixels=32,
            ),
        )
        self.assertEqual(result["status"], "rejected")
        self.assertIn("missing_role:yan_song", result["issues"])

    def test_duplicate_expected_role_ids_are_rejected_before_matching(self) -> None:
        canonical = {
            role_id: np.eye(8, dtype=np.float32)[index]
            for index, role_id in enumerate(module.CANONICAL_HEAD_SPECS)
        }
        expected = SceneCast(
            (
                CastMember("xia_yan", "elder", 1, "lead"),
                CastMember("xia_yan", "elder", 2, "support"),
            ),
            "required",
            "none",
        )
        result = module.match_expected_roles(
            [module.FaceSample(np.array([1.0, 0.0]), face_box(10, 10), 0.99)],
            expected,
            canonical,
            module.IdentityThresholds(min_cosine=0.40, min_margin=0.05, min_face_pixels=32),
        )
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["issues"], ["duplicate_expected_role:xia_yan"])

    def test_cpu_session_requires_exact_provider_list(self) -> None:
        session = mock.Mock()
        session.get_providers.return_value = ["CPUExecutionProvider", "Fallback"]
        with mock.patch.object(module, "_verify_model"), mock.patch(
            "onnxruntime.InferenceSession",
            return_value=session,
        ):
            with self.assertRaisesRegex(module.IdentityQaError, "CPU-only provider requirement"):
                module._onnx_session(Path(module.SFACE["name"]))

    def test_failed_part_download_is_removed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.onnx"
            part = path.parent / f".{path.name}.part"
            part.write_bytes(b"bad")
            with mock.patch.object(
                module,
                "_download_to_part",
                side_effect=module.IdentityQaError("verified .part mismatch"),
            ):
                with self.assertRaisesRegex(module.IdentityQaError, "verified .part mismatch"):
                    module.ensure_model(
                        path,
                        url="https://example.invalid/model.onnx",
                        expected_bytes=4,
                        expected_sha256="0" * 64,
                    )
            self.assertFalse(part.exists())

    def test_evaluate_scene_image_keeps_source_open_through_pipeline(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest, _ = valid_manifest(Path(directory) / "identity")
            scene = Path(directory) / "scene.png"
            Image.new("RGB", (96, 120), "white").save(scene)
            detection = face_box(10, 10)
            expected = SceneCast(
                (CastMember("yan_song", "elder", 1, "lead"),),
                "required",
                "none",
            )
            embedding = np.array([1.0, 0.0], dtype=np.float32)
            with (
                mock.patch.object(module, "ensure_model"),
                mock.patch.object(module, "_onnx_session"),
                mock.patch.object(module, "decode_yunet", return_value=[detection]),
                mock.patch.object(
                    module,
                    "_sface_embedding",
                    side_effect=lambda _image, _session: embedding.copy(),
                ),
            ):
                result = module.evaluate_scene_image(
                    scene,
                    expected,
                    manifest,
                    Path("unused-model-dir"),
                    module.IdentityThresholds(
                        min_cosine=0.90,
                        min_margin=0.05,
                        min_face_pixels=32,
                    ),
                )
            self.assertEqual(result["status"], "rejected")

    def test_scene_filters_invalid_detections_before_alignment(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest, _ = valid_manifest(Path(directory) / "identity")
            scene = Path(directory) / "scene.png"
            Image.new("RGB", (96, 120), "white").save(scene)
            detections = [
                module.FaceDetection(face_box(0, 0).bbox, face_box(0, 0).landmarks, 0.10),
                module.FaceDetection((0, 0, 5, 5), face_box(0, 0).landmarks, 0.99),
                module.FaceDetection(
                    face_box(40, 40).bbox,
                    ((100, 100),) * 5,
                    0.99,
                ),
            ]
            valid = face_box(10, 10)

            def align(_image, landmarks):
                if landmarks != valid.landmarks:
                    raise AssertionError("invalid detection was aligned")
                return Image.new("RGB", (112, 112), "black")

            with (
                mock.patch.object(module, "ensure_model"),
                mock.patch.object(module, "_onnx_session"),
                mock.patch.object(module, "decode_yunet", return_value=detections),
                mock.patch.object(module, "align_face", side_effect=align) as align_face,
                mock.patch.object(
                    module,
                    "_sface_embedding",
                    side_effect=lambda image, _session: (
                        (_ for _ in ()).throw(
                            AssertionError("invalid detections reached embedding")
                        )
                        if image.size != (112, 112)
                        or image.getpixel((0, 0)) != (50, 50, 50)
                        else np.zeros(128, dtype=np.float32)
                    ),
                ),
            ):
                result = module.evaluate_scene_image(
                        scene,
                        SceneCast(
                            (CastMember("yan_song", "elder", 1, "lead"),),
                            "required",
                            "none",
                        ),
                        manifest,
                        Path("unused-model-dir"),
                        module.IdentityThresholds(
                            min_cosine=0.40,
                            min_margin=0.05,
                            min_face_pixels=32,
                        ),
                    )
                self.assertEqual(result["status"], "rejected")
            self.assertEqual(result["issues"], ["missing_role:yan_song"])
            self.assertEqual(result["matches"], [])
            self.assertEqual(align_face.call_count, 0)

    def test_scene_evaluation_uses_shared_multiscale_detector(self) -> None:
        class Session:
            pass

        with tempfile.TemporaryDirectory() as directory:
            scene = Path(directory) / "scene.png"
            Image.new("RGB", (1920, 1080), "white").save(scene)
            expected = SceneCast(
                (CastMember("yan_song", "elder", 1, "lead"),),
                "required",
                "none",
            )
            with (
                mock.patch.object(module, "_read_identity_entries", return_value={}),
                mock.patch.object(module, "_require_zhang_approved"),
                mock.patch.object(
                    module,
                    "_read_identity_manifest",
                    return_value=({}, {}),
                ),
                mock.patch.object(module, "ensure_model"),
                mock.patch.object(module, "_onnx_session", return_value=Session()),
                mock.patch.object(
                    module,
                    "detect_faces",
                    return_value=[face_box(10, 10)],
                ) as detect,
                mock.patch.object(
                    module,
                    "_sface_embedding",
                    return_value=np.ones(8, dtype=np.float32),
                ),
                mock.patch.object(
                    module,
                    "match_expected_roles",
                    return_value={"status": "accepted", "issues": [], "matches": []},
                ),
            ):
                result = module.evaluate_scene_image(
                    scene,
                    expected,
                    Path("identity.json"),
                    Path("models"),
                    module.IdentityThresholds(min_face_pixels=32),
                )

        detect.assert_called_once()
        self.assertEqual(result["status"], "accepted")

    def test_baseline_requires_default_threshold_exact_dimensions_and_one_face(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest_path = root / "source.csv"
            heads = root / "heads"
            heads.mkdir()
            lines = ["name,ref_image,source_portrait_sha256"]
            paths: dict[str, Path] = {}
            for role_id, (source_name, _) in module.CANONICAL_HEAD_SPECS.items():
                path = heads / f"{role_id}.png"
                Image.new("RGB", (1312, 736), (40, 40, 40)).save(path)
                paths[role_id] = path
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                source_ref = (
                    "character_refs/zhang_cong_portrait.jpg"
                    if role_id == "zhang_cong"
                    else f"heads/{role_id}.png"
                )
                if role_id == "zhang_cong":
                    digest = module.ZHANG_CONG_PINNED_SOURCE["sha256"]
                lines.append(f"{source_name},{source_ref},{digest}")
            manifest_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            model_dir = root / "models"
            model_dir.mkdir()
            for name in (module.YUNET["name"], module.SFACE["name"]):
                (model_dir / name).write_bytes(b"fake model")
            output_dir = root / "identity"
            approved_head, approval = approved_zhang_cong_head(root)
            detection = face_box(10, 10)
            transforms = {
                role_id: {
                    "scale": 1.0,
                    "pad_x": 0.0,
                    "pad_y": 0.0,
                    "original_width": 1312.0,
                    "original_height": 736.0,
                }
                for role_id in module.CANONICAL_HEAD_SPECS
            }

            def large_face(left: float, top: float) -> module.FaceDetection:
                return module.FaceDetection(
                    bbox=(left, top, left + 80, top + 96),
                    landmarks=(
                        (left + 20, top + 24),
                        (left + 60, top + 24),
                        (left + 40, top + 48),
                        (left + 24, top + 72),
                        (left + 56, top + 72),
                    ),
                    score=0.99,
                )

            direct_multi = [large_face(40, 40), large_face(160, 160)]
            fake_detection_session = mock.Mock()
            fake_detection_session.get_inputs.return_value = [mock.Mock(name="input")]
            fake_detection_session.get_outputs.return_value = [mock.Mock(name="output")]
            fake_detection_session.run.return_value = [object()]
            with (
                mock.patch.object(module, "decode_yunet", return_value=direct_multi),
            ):
                with self.assertRaisesRegex(module.IdentityQaError, "one qualifying face"):
                    module._detect_and_align(
                        Image.new("RGB", (1312, 736), "white"),
                        fake_detection_session,
                        "yan_song",
                        module.IdentityThresholds(min_face_pixels=32),
                        require_single_face=True,
                    )

            seen_thresholds: list[float] = []

            def decode(_outputs, _transform, score_threshold, nms_threshold):
                if score_threshold != module.IdentityThresholds().detector_score:
                    raise AssertionError("baseline lowered the detector threshold")
                if nms_threshold != 0.3:
                    raise AssertionError("baseline changed the NMS threshold")
                seen_thresholds.append(score_threshold)
                return [
                    large_face(40, 40),
                    large_face(160, 160),
                ]

            with (
                mock.patch.object(module, "ensure_model"),
                mock.patch.object(module, "_onnx_session"),
                mock.patch.object(
                    module,
                    "decode_yunet",
                    side_effect=decode,
                ),
                mock.patch.object(
                    module,
                    "_sface_embedding",
                    side_effect=lambda _image, _session: np.array(
                        [1.0, 0.0], dtype=np.float32
                    ),
                ),
            ):
                with self.assertRaisesRegex(module.IdentityQaError, "one qualifying face"):
                    module.build_identity_baseline(
                        manifest_path,
                        model_dir,
                        output_dir,
                        zhang_cong_head=approved_head,
                        zhang_cong_approval=approval,
                    )
                self.assertEqual(seen_thresholds, [0.85])

                paths["yan_song"] = heads / "wrong-size.png"
                Image.new("RGB", (350, 467), "white").save(paths["yan_song"])
                lines[1] = (
                    f"yan_song_elder,heads/wrong-size.png,"
                    f"{hashlib.sha256(paths['yan_song'].read_bytes()).hexdigest()}"
                )
                manifest_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
                with self.assertRaisesRegex(
                    module.IdentityQaError,
                    "unexpected canonical dimensions for yan_song",
                ):
                    module.build_identity_baseline(
                        manifest_path,
                        model_dir,
                        output_dir,
                        zhang_cong_head=approved_head,
                        zhang_cong_approval=approval,
                    )

    def test_baseline_rejects_source_hash_mismatches(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest_path = root / "source.csv"
            heads = root / "heads"
            heads.mkdir()
            lines = ["name,ref_image,source_portrait_sha256"]
            for role_id, (source_name, _) in module.CANONICAL_HEAD_SPECS.items():
                path = heads / f"{role_id}.png"
                Image.new("RGB", (1312, 736), (40, 40, 40)).save(path)
                digest = "0" * 64 if role_id == "yan_song" else hashlib.sha256(path.read_bytes()).hexdigest()
                lines.append(f"{source_name},heads/{role_id}.png,{digest}")
            manifest_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            model_dir = root / "models"
            model_dir.mkdir()
            for name in (module.YUNET["name"], module.SFACE["name"]):
                (model_dir / name).write_bytes(b"fake model")
            with mock.patch.object(module, "ensure_model"):
                with self.assertRaisesRegex(module.IdentityQaError, "declared SHA-256 mismatch for yan_song"):
                    module.build_identity_baseline(manifest_path, model_dir, root / "identity")

    def test_baseline_uses_approved_generated_zhang_cong_canonical_head(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_dir = root / "source_heads"
            source_dir.mkdir()
            sources: dict[str, Path] = {}
            for index, role_id in enumerate(module.CANONICAL_HEAD_SPECS):
                source = source_dir / f"{role_id}.png"
                Image.new(
                    "RGB",
                    module.CANONICAL_HEAD_ASSET_DIMENSIONS,
                    (40 + index, 40, 40),
                ).save(source)
                sources[role_id] = source
            sources["zhang_cong"] = (
                module.REPOSITORY_ROOT / module.ZHANG_CONG_PINNED_SOURCE["path"]
            )

            generated = root / "zhang_cong_elder.png"
            Image.new(
                "RGB",
                module.CANONICAL_HEAD_ASSET_DIMENSIONS,
                (90, 70, 50),
            ).save(generated)
            approval = root / "zhang_cong_head_approval.json"
            module.approve_zhang_cong_head(
                generated,
                approval,
                operator="identity-reviewer",
                reason="approved after local visual inspection",
                approved_at="2026-11-29T22:00:00+08:00",
            )

            model_dir = root / "models"
            model_dir.mkdir()
            output_dir = root / "identity"
            detection = face_box(10, 10)
            transform = {
                "scale": 1.0,
                "pad_x": 0.0,
                "pad_y": 0.0,
                "original_width": float(module.CANONICAL_HEAD_ASSET_DIMENSIONS[0]),
                "original_height": float(module.CANONICAL_HEAD_ASSET_DIMENSIONS[1]),
            }
            identity_vectors = np.eye(8, dtype=np.float32)
            embedding_calls = 0

            def embed(_image: Image.Image, _session) -> np.ndarray:
                nonlocal embedding_calls
                vector = identity_vectors[embedding_calls // 2]
                embedding_calls += 1
                return vector

            with (
                mock.patch.object(
                    module,
                    "_read_source_manifest",
                    return_value=sources,
                ),
                mock.patch.object(module, "ensure_model"),
                mock.patch.object(module, "_onnx_session"),
                mock.patch.object(
                    module,
                    "_detect_and_align",
                    return_value=(detection, transform),
                ),
                mock.patch.object(
                    module,
                    "_sface_embedding",
                    side_effect=embed,
                ),
            ):
                report = module.build_identity_baseline(
                    root / "unused.csv",
                    model_dir,
                    output_dir,
                    zhang_cong_head=generated,
                    zhang_cong_approval=approval,
                )

            self.assertEqual(report["status"], "complete")
            pairwise = json.loads(
                (output_dir / "pairwise_similarity.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(pairwise["thresholds"], report["thresholds"])
            manifest = json.loads(
                (output_dir / "identity_manifest.json").read_text(
                    encoding="utf-8"
                )
            )
            zhang = next(
                entry
                for entry in manifest["roles"]
                if entry["role_id"] == "zhang_cong"
            )
            self.assertEqual(zhang["source_status"], "historical_portrait")
            self.assertEqual(
                zhang["source_sha256"],
                module.ZHANG_CONG_PINNED_SOURCE["sha256"],
            )
            self.assertEqual(
                zhang["canonical_head_sha256"],
                hashlib.sha256(generated.read_bytes()).hexdigest(),
            )
            self.assertEqual(
                zhang["approved_at"],
                "2026-11-29T22:00:00+08:00",
            )
            self.assertNotEqual(
                zhang["source_portrait"],
                zhang["canonical_head"],
            )
            with Image.open(output_dir / zhang["source_portrait"]) as source_image:
                self.assertEqual(
                    source_image.size,
                    module.ZHANG_CONG_PINNED_SOURCE["dimensions"],
                )
            with Image.open(output_dir / zhang["canonical_head"]) as head_image:
                self.assertEqual(
                    head_image.size,
                    module.CANONICAL_HEAD_ASSET_DIMENSIONS,
                )
            with (
                mock.patch.object(module, "_onnx_session"),
                mock.patch.object(
                    module,
                    "_sface_embedding",
                    side_effect=lambda _image, _session: np.eye(
                        8,
                        dtype=np.float32,
                    )[0],
                ),
            ):
                entries, canonical = module._read_identity_manifest(
                    output_dir / "identity_manifest.json",
                    model_dir=model_dir,
                )
            self.assertEqual(
                entries["zhang_cong"]["source_status"],
                "historical_portrait",
            )
            self.assertEqual(set(canonical), set(module.CANONICAL_HEAD_SPECS))

    def test_baseline_rejects_pending_zhang_cong_without_staging_history(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sources: dict[str, Path] = {}
            for role_id in module.CANONICAL_HEAD_SPECS:
                if role_id == "zhang_cong":
                    continue
                source = root / f"{role_id}.png"
                Image.new(
                    "RGB",
                    module.CANONICAL_HEAD_ASSET_DIMENSIONS,
                    (40, 40, 40),
                ).save(source)
                sources[role_id] = source
            sources["zhang_cong"] = (
                module.REPOSITORY_ROOT / module.ZHANG_CONG_PINNED_SOURCE["path"]
            )
            model_dir = root / "models"
            model_dir.mkdir()
            output_dir = root / "identity"

            with (
                mock.patch.object(
                    module,
                    "_read_source_manifest",
                    return_value=sources,
                ),
                mock.patch.object(module, "ensure_model"),
            ):
                with self.assertRaisesRegex(
                    module.IdentityQaError,
                    "requires an approved generated canonical head",
                ):
                    module.build_identity_baseline(
                        root / "unused.csv",
                        model_dir,
                        output_dir,
                    )
            self.assertFalse((output_dir / "identity_manifest.json").exists())
            self.assertFalse(
                (output_dir / "canonical_heads" / "zhang_cong.jpg").exists()
            )

    def test_manifest_rejects_missing_entries_bad_paths_wrong_hash_and_dimensions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest, identity_dir = valid_manifest(Path(directory) / "identity")
            valid_json = manifest.read_text(encoding="utf-8")
            role_ids = [row["role_id"] for row in json.loads(valid_json)["roles"]]
            outside = Path(directory) / "outside.png"
            Image.new("RGB", (112, 112), "black").save(outside)
            Image.new("RGB", (111, 112), "black").save(identity_dir / "bad_crop.png")
            bad_crop_hash = hashlib.sha256(
                (identity_dir / "bad_crop.png").read_bytes()
            ).hexdigest()
            cases = [
                ("missing entry", lambda value: value["roles"].pop()),
                ("traversal path", lambda value: value["roles"][0].__setitem__(
                    "canonical_head", "../outside.png"
                )),
                ("wrong head hash", lambda value: value["roles"][0].__setitem__(
                    "canonical_head_sha256", "1" * 64
                )),
                ("wrong source hash", lambda value: value["roles"][1].__setitem__(
                    "source_portrait_sha256", "2" * 64
                )),
                ("wrong crop hash", lambda value: value["roles"][2].__setitem__(
                    "face_crop_sha256", "3" * 64
                )),
                ("wrong crop dimensions", lambda value: value["roles"][role_ids.index("zeng_xian")].__setitem__(
                    "face_crop_sha256", bad_crop_hash
                )),
            ]
            for expected_message, mutate in cases:
                value = json.loads(valid_json)
                mutate(value)
                if expected_message == "wrong crop dimensions":
                    value["roles"][role_ids.index("zeng_xian")]["face_crop"] = "bad_crop.png"
                manifest.write_text(json.dumps(value), encoding="utf-8")
                with self.assertRaisesRegex(
                    module.IdentityQaError,
                    {
                        "missing entry": "exactly 8 role entries",
                        "traversal path": "outside identity directory",
                        "wrong head hash": "canonical head SHA-256 mismatch for yan_song",
                        "wrong source hash": "source portrait SHA-256 mismatch for yan_shifan",
                        "wrong crop hash": "face crop SHA-256 mismatch for lu_bing",
                        "wrong crop dimensions": "face crop dimensions",
                    }[expected_message],
                ):
                    module._read_identity_manifest(manifest, model_dir=Path("unused"))

    def test_model_checksum_mismatch_fails_without_using_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.onnx"
            path.write_bytes(b"wrong")
            with self.assertRaisesRegex(module.IdentityQaError, "SHA-256"):
                module.ensure_model(
                    path,
                    url="https://example.invalid/model.onnx",
                    expected_bytes=5,
                    expected_sha256="0" * 64,
                )

    def test_threshold_calibration_requires_positive_gap(self) -> None:
        report = module.calibrate_thresholds(
            impostor_scores=[0.12, 0.24],
            genuine_scores=[0.58, 0.71],
            canonical_impostor_margins={
                "yan_song": 0.08,
                "yan_shifan": 0.11,
            },
        )
        self.assertAlmostEqual(report["min_cosine"], 0.41)
        self.assertEqual(
            report["min_margins"],
            {
                "yan_song": 0.08,
                "yan_shifan": 0.11,
            },
        )
        self.assertNotIn("min_margin", report)
        with self.assertRaisesRegex(module.IdentityQaError, "insufficient identity gap"):
            module.calibrate_thresholds(
                impostor_scores=[0.50],
                genuine_scores=[0.54],
                canonical_impostor_margins={"yan_song": 0.02},
            )

    def test_thresholds_from_report_use_calibrated_role_margins(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            report_path = Path(directory) / "identity_baseline_report.json"
            margins = {
                role_id: 0.10 + index / 100
                for index, role_id in enumerate(module.CANONICAL_HEAD_SPECS)
            }
            report_path.write_text(
                json.dumps(
                    {
                        "thresholds": {
                            "min_cosine": 0.86,
                            "min_margins": margins,
                        }
                    }
                ),
                encoding="utf-8",
            )

            thresholds = module.thresholds_from_report(report_path)

            self.assertAlmostEqual(thresholds.min_cosine, 0.86)
            self.assertEqual(dict(thresholds.role_min_margins or {}), margins)

    def test_baseline_feeds_only_aligned_112px_faces_to_sface(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sources = {}
            for role_id in module.CANONICAL_HEAD_SPECS:
                if role_id == "zhang_cong":
                    continue
                source = root / f"{role_id}.png"
                Image.new(
                    "RGB",
                    module.CANONICAL_HEAD_ASSET_DIMENSIONS,
                    (40, 40, 40),
                ).save(source)
                sources[role_id] = source
            sources["zhang_cong"] = (
                module.REPOSITORY_ROOT / module.ZHANG_CONG_PINNED_SOURCE["path"]
            )
            approved_head, approval = approved_zhang_cong_head(root)
            model_dir = root / "models"
            model_dir.mkdir()
            output_dir = root / "identity"
            detection = face_box(10, 10)
            transform = {
                "scale": 1.0,
                "pad_x": 0.0,
                "pad_y": 0.0,
                "original_width": float(module.CANONICAL_HEAD_ASSET_DIMENSIONS[0]),
                "original_height": float(module.CANONICAL_HEAD_ASSET_DIMENSIONS[1]),
            }
            embedded_sizes: list[tuple[int, int]] = []
            identity_vectors = np.eye(8, dtype=np.float32)

            def embed(image: Image.Image, _session) -> np.ndarray:
                embedded_sizes.append(image.size)
                if image.size != (112, 112):
                    raise AssertionError(f"SFace received {image.size}, expected 112x112")
                vector_index = (len(embedded_sizes) - 1) // 2
                return identity_vectors[vector_index]

            with (
                mock.patch.object(
                    module,
                    "_read_source_manifest",
                    return_value=sources,
                ),
                mock.patch.object(module, "ensure_model"),
                mock.patch.object(module, "_onnx_session"),
                mock.patch.object(
                    module,
                    "_detect_and_align",
                    return_value=(detection, transform),
                ),
                mock.patch.object(
                    module,
                    "_sface_embedding",
                    side_effect=embed,
                ),
            ):
                module.build_identity_baseline(
                    root / "unused.csv",
                    model_dir,
                    output_dir,
                    zhang_cong_head=approved_head,
                    zhang_cong_approval=approval,
                )

            self.assertEqual(embedded_sizes, [(112, 112)] * 16)
            matrix = json.loads(
                (output_dir / "pairwise_similarity.json").read_text(
                    encoding="utf-8"
                )
            )["matrix"]
            self.assertEqual(len(matrix), 8)
            self.assertTrue(all(len(row) == 8 for row in matrix))
            self.assertTrue(
                all(abs(matrix[index][index] - 1.0) < 1e-6 for index in range(8))
            )

    @mock.patch.object(module, "_download_to_part")
    @mock.patch.object(module, "_verify_model")
    def test_baseline_requires_decodable_hashed_heads_and_writes_full_matrix(
        self,
        _verify_model,
        download,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_manifest = root / "source.csv"
            (root / "heads").mkdir()
            for index, role_id in enumerate(module.CANONICAL_HEAD_SPECS):
                Image.new(
                    "RGB",
                    module.CANONICAL_HEAD_ASSET_DIMENSIONS,
                    (40 + index * 20, 40 + index, 40 + index * 2),
                ).save(root / f"heads/{role_id}.png")
            lines = ["name,ref_image,source_portrait_sha256"]
            for role_id, (source_name, _) in module.CANONICAL_HEAD_SPECS.items():
                source_ref = (
                    "character_refs/zhang_cong_portrait.jpg"
                    if role_id == "zhang_cong"
                    else f"heads/{role_id}.png"
                )
                existing_path = (
                    module.REPOSITORY_ROOT / module.ZHANG_CONG_PINNED_SOURCE["path"]
                    if role_id == "zhang_cong"
                    else root / f"heads/{role_id}.png"
                )
                lines.append(
                    f"{source_name},{source_ref},"
                    f"{hashlib.sha256(existing_path.read_bytes()).hexdigest()}"
                )
            source_manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
            output_dir = root / "identity"
            approved_head, approval = approved_zhang_cong_head(root)
            model_dir = root / "models"
            model_dir.mkdir()
            for name in (module.YUNET["name"], module.SFACE["name"]):
                (model_dir / name).write_bytes(b"fake model")
            with mock.patch.dict(
                module.ZHANG_CONG_PINNED_SOURCE,
                {"path": Path("heads/missing.png")},
            ):
                with self.assertRaisesRegex(module.IdentityQaError, "zhang_cong"):
                    module.build_identity_baseline(
                        source_manifest,
                        model_dir,
                        output_dir,
                    )
            self.assertFalse((output_dir / "identity_baseline_report.json").exists())

            zhang_cong_path = root / "heads/zhang_cong.png"
            head_path = root / "heads/yan_song.png"
            head_hash = hashlib.sha256(head_path.read_bytes()).hexdigest()
            lines = ["name,ref_image,source_portrait_sha256"]
            for role_id, (source_name, _) in module.CANONICAL_HEAD_SPECS.items():
                source_path = (
                    root / "character_refs/zhang_cong_portrait.jpg"
                    if role_id == "zhang_cong"
                    else root / f"heads/{role_id}.png"
                )
                source_ref = (
                    "character_refs/zhang_cong_portrait.jpg"
                    if role_id == "zhang_cong"
                    else f"heads/{role_id}.png"
                )
                digest = module.ZHANG_CONG_PINNED_SOURCE["sha256"]
                if role_id != "zhang_cong":
                    digest = hashlib.sha256(source_path.read_bytes()).hexdigest()
                lines.append(f"{source_name},{source_ref},{digest}")
            source_manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
            (root / "character_refs").mkdir()
            shutil.copyfile(
                module.REPOSITORY_ROOT / module.ZHANG_CONG_PINNED_SOURCE["path"],
                root / "character_refs/zhang_cong_portrait.jpg",
            )
            detection = face_box(20, 30)

            class FakeSession:
                def __init__(self) -> None:
                    self.run_calls = 0

                def run(self, _outputs, _inputs):
                    self.run_calls += 1
                    return (np.array([[1.0, 0.0, 0.0]], dtype=np.float32),)

            session = FakeSession()
            transforms = {
                role_id: {
                    "scale": 1.0,
                    "pad_x": 0.0,
                    "pad_y": 0.0,
                    "original_width": 96.0,
                    "original_height": 120.0,
                }
                for role_id in module.CANONICAL_HEAD_SPECS
            }
            identity_vectors = np.eye(8, dtype=np.float32)
            embedding_sequence = iter(
                [
                    vector.copy()
                    for vector in identity_vectors
                    for _ in range(2)
                ]
            )
            with (
                mock.patch.object(module, "_onnx_session", return_value=session),
                mock.patch.object(
                    module,
                    "_detect_and_align",
                    side_effect=lambda _image, _session, _role_id, _thresholds, **_kwargs: (
                        detection,
                        transforms[_role_id],
                    ),
                ) as detect,
                mock.patch.object(
                    module,
                    "_sface_embedding",
                    side_effect=lambda _image, _session: next(embedding_sequence),
                ) as embed,
            ):
                report = module.build_identity_baseline(
                    source_manifest,
                    model_dir,
                    output_dir,
                    zhang_cong_head=approved_head,
                    zhang_cong_approval=approval,
                )
            self.assertEqual(report["status"], "complete")
            self.assertEqual(len(report["roles"]), 8)
            matrix_value = json.loads(
                (output_dir / "pairwise_similarity.json").read_text(encoding="utf-8")
            )
            self.assertIn("yan_song", matrix_value["roles"])
            self.assertIn("zhang_cong", matrix_value["roles"])
            self.assertEqual(len(matrix_value["matrix"]), 8)
            self.assertAlmostEqual(matrix_value["matrix"][0][0], 1.0)
            entries = json.loads(
                (output_dir / "identity_manifest.json").read_text(encoding="utf-8")
            )["roles"]
            self.assertEqual(
                {entry["canonical_head"] for entry in entries},
                {
                    f"canonical_heads/{role_id}.png"
                    for role_id in module.CANONICAL_HEAD_SPECS
                },
            )
            for entry in entries:
                expected_path = output_dir / entry["face_crop"]
                with Image.open(expected_path) as image:
                    self.assertEqual(image.size, (112, 112))
                self.assertEqual(len(entry["face_crop_sha256"]), 64)
            self.assertEqual(
                entries[0]["canonical_head_sha256"],
                head_hash,
            )
            self.assertEqual(
                entries[-1]["canonical_head_sha256"],
                hashlib.sha256(approved_head.read_bytes()).hexdigest(),
            )
            self.assertEqual(
                entries[-1]["source_status"],
                "historical_portrait",
            )
            self.assertEqual(
                entries[-1]["source_sha256"],
                module.ZHANG_CONG_PINNED_SOURCE["sha256"],
            )
            self.assertEqual(
                entries[-1]["approved_at"],
                "2026-11-29T22:00:00+08:00",
            )
            self.assertEqual(detect.call_count, 8)
            self.assertEqual(embed.call_count, 16)
            self.assertTrue(
                (output_dir / "identity_baseline_report.json").is_file()
            )
            baseline_report = json.loads(
                (output_dir / "identity_baseline_report.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(baseline_report["status"], "complete")
            self.assertEqual(
                baseline_report["zhang_cong"]["source_status"],
                "historical_portrait",
            )
            self.assertEqual(
                baseline_report["zhang_cong"]["approved_at"],
                "2026-11-29T22:00:00+08:00",
            )
            download.assert_not_called()

    def test_source_manifest_accepts_production_header_without_hash_column(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest_path = root / "character_reference_heads.csv"
            (root / "heads").mkdir()
            (root / "character_refs").mkdir()
            shutil.copyfile(
                module.REPOSITORY_ROOT / module.ZHANG_CONG_PINNED_SOURCE["path"],
                root / "character_refs/zhang_cong_portrait.jpg",
            )
            for role_id, (source_name, _) in module.CANONICAL_HEAD_SPECS.items():
                if role_id != "zhang_cong":
                    Image.new(
                        "RGB",
                        module.CANONICAL_HEAD_ASSET_DIMENSIONS,
                        (40, 40, 40),
                    ).save(root / f"heads/{role_id}.png")
            lines = ["name,prompt,size,negative_prompt,ref_image"]
            for role_id, (source_name, _) in module.CANONICAL_HEAD_SPECS.items():
                source_ref = (
                    "character_refs/zhang_cong_portrait.jpg"
                    if role_id == "zhang_cong"
                    else f"heads/{role_id}.png"
                )
                lines.append(f"{source_name},unused,16*9,unused,{source_ref}")
            manifest_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            sources = module._read_source_manifest(manifest_path, root / "identity")
            self.assertEqual(set(sources), set(module.CANONICAL_HEAD_SPECS))
            self.assertEqual(
                module._file_sha256(sources["zhang_cong"]),
                module.ZHANG_CONG_PINNED_SOURCE["sha256"],
            )

    def test_zhang_cong_fixed_sha256_is_enforced_independently(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest_path = root / "source.csv"
            (root / "heads").mkdir()
            (root / "character_refs").mkdir()
            wrong_source = root / "character_refs/zhang_cong_portrait.jpg"
            Image.new("RGB", (350, 467), "white").save(wrong_source, format="JPEG")
            payload = bytearray(wrong_source.read_bytes())
            if len(payload) > module.ZHANG_CONG_PINNED_SOURCE["bytes"]:
                payload = payload[: module.ZHANG_CONG_PINNED_SOURCE["bytes"]]
            payload.extend(
                b"\0" * (module.ZHANG_CONG_PINNED_SOURCE["bytes"] - len(payload))
            )
            wrong_source.write_bytes(payload)
            with Image.open(wrong_source) as source_image:
                self.assertEqual(
                    source_image.size,
                    module.ZHANG_CONG_PINNED_SOURCE["dimensions"],
                )
            self.assertEqual(
                wrong_source.stat().st_size,
                module.ZHANG_CONG_PINNED_SOURCE["bytes"],
            )
            lines = ["name,prompt,size,negative_prompt,ref_image"]
            for role_id, (source_name, _) in module.CANONICAL_HEAD_SPECS.items():
                source_ref = (
                    "character_refs/zhang_cong_portrait.jpg"
                    if role_id == "zhang_cong"
                    else f"heads/{role_id}.png"
                )
                if role_id != "zhang_cong":
                    Image.new(
                        "RGB",
                        module.CANONICAL_HEAD_ASSET_DIMENSIONS,
                        (40, 40, 40),
                    ).save(root / source_ref)
                lines.append(f"{source_name},unused,16*9,unused,{source_ref}")
            manifest_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(
                module.IdentityQaError,
                "Zhang Cong fixed SHA-256 mismatch",
            ):
                module._read_source_manifest(manifest_path, root / "identity")


class IdentityQaVideoTests(unittest.TestCase):
    def test_video_identity_uses_ten_fifty_ninety_percent_frames(self) -> None:
        approved_calls: list[Path] = []

        def evaluate_image(
            image: Path,
            expected: SceneCast,
            identity_manifest: Path,
            model_dir: Path,
            thresholds: module.IdentityThresholds,
            **kwargs,
        ) -> dict[str, object]:
            if image == Path("approved.png"):
                approved_calls.append(image)
            return {
                "status": "accepted",
                "issues": [],
                "matches": [{"role_id": "zeng_xian", "prominence": "lead"}],
            }

        with mock.patch.object(
            module,
            "extract_video_frame",
            side_effect=lambda path, fraction, output: output,
        ) as extract, mock.patch.object(
            module,
            "evaluate_scene_image",
            side_effect=evaluate_image,
        ):
            report = module.evaluate_video_clip(
                Path("clip.mp4"),
                expected_video_scene(),
                Path("approved.png"),
                Path("identity.json"),
                Path("models"),
                module.IdentityThresholds(),
            )
        self.assertEqual(
            [call.args[1] for call in extract.call_args_list],
            [0.1, 0.5, 0.9],
        )
        self.assertEqual(approved_calls, [Path("approved.png")])
        self.assertEqual(report["status"], "approved")

    def test_any_rejected_video_frame_rejects_the_clip(self) -> None:
        frame_results = iter(
            [
                {"status": "approved", "issues": []},
                {"status": "rejected", "issues": ["role_swap"]},
                {"status": "approved", "issues": []},
            ]
        )
        with mock.patch.object(
            module,
            "extract_video_frame",
            side_effect=lambda path, fraction, output: output,
        ), mock.patch.object(
            module,
            "evaluate_scene_image",
            return_value={
                "status": "accepted",
                "issues": [],
                "matches": [{"role_id": "zeng_xian", "prominence": "lead"}],
            },
        ), mock.patch.object(
            module,
            "evaluate_frame_identity",
            side_effect=lambda *args, **kwargs: next(frame_results),
        ):
            report = module.evaluate_video_clip(
                Path("clip.mp4"),
                expected_video_scene(),
                Path("approved.png"),
                Path("identity.json"),
                Path("models"),
                module.IdentityThresholds(),
            )
        self.assertEqual(report["status"], "rejected")
        self.assertIn("role_swap", report["issues"])

    def test_video_role_set_must_match_approved_keyframe(self) -> None:
        sampled = {
            "status": "accepted",
            "issues": [],
            "matches": [{"role_id": "zeng_xian"}],
        }
        approved = {
            "status": "accepted",
            "issues": [],
            "matches": [{"role_id": "jiajing"}],
        }
        with mock.patch.object(
            module,
            "evaluate_scene_image",
            side_effect=[sampled, approved],
        ):
            result = module.evaluate_frame_identity(
                Path("frame.png"),
                expected_video_scene(),
                Path("approved.png"),
                Path("identity.json"),
                Path("models"),
                module.IdentityThresholds(),
            )
        self.assertEqual(result["status"], "rejected")
        self.assertTrue(
            any(issue.startswith("role_set_mismatch") for issue in result["issues"])
        )

    def test_video_role_prominence_must_match_approved_keyframe(self) -> None:
        sampled = {
            "status": "accepted",
            "issues": [],
            "matches": [{"role_id": "zeng_xian", "prominence": "lead"}],
        }
        approved = {
            "status": "accepted",
            "issues": [],
            "matches": [{"role_id": "zeng_xian", "prominence": "support"}],
        }
        with mock.patch.object(
            module,
            "evaluate_scene_image",
            side_effect=[sampled, approved],
        ):
            result = module.evaluate_frame_identity(
                Path("frame.png"),
                expected_video_scene(),
                Path("approved.png"),
                Path("identity.json"),
                Path("models"),
                module.IdentityThresholds(),
            )
        self.assertEqual(result["status"], "rejected")
        self.assertTrue(
            any(
                issue.startswith("role_prominence_mismatch")
                for issue in result["issues"]
            )
        )
        self.assertEqual(
            result["sampled_role_prominence"],
            {"zeng_xian": "lead"},
        )
        self.assertEqual(
            result["approved_role_prominence"],
            {"zeng_xian": "support"},
        )

    def test_accepted_identity_with_issue_requires_review(self) -> None:
        sampled = {
            "status": "accepted",
            "issues": ["low_confidence"],
            "matches": [{"role_id": "zeng_xian", "prominence": "lead"}],
        }
        approved = {
            "status": "accepted",
            "issues": [],
            "matches": [{"role_id": "zeng_xian", "prominence": "lead"}],
        }
        with mock.patch.object(
            module,
            "evaluate_scene_image",
            side_effect=[sampled, approved],
        ):
            result = module.evaluate_frame_identity(
                Path("frame.png"),
                expected_video_scene(),
                Path("approved.png"),
                Path("identity.json"),
                Path("models"),
                module.IdentityThresholds(),
            )
        self.assertEqual(result["status"], "review_required")
        self.assertIn("sampled:low_confidence", result["issues"])

    def test_hidden_video_with_no_faces_does_not_request_review(self) -> None:
        canonical = {
            role_id: np.eye(8, dtype=np.float32)[index]
            for index, role_id in enumerate(module.CANONICAL_HEAD_SPECS)
        }
        hidden = SceneCast(
            (CastMember("zeng_xian", "prime", 1, "lead"),),
            "hidden",
            "few",
        )
        result = module.match_expected_roles(
            [],
            hidden,
            canonical,
            module.IdentityThresholds(
                min_cosine=0.40,
                min_margin=0.05,
                min_face_pixels=32,
            ),
            hidden_requires_review=False,
        )
        self.assertEqual(result["status"], "accepted")

    def test_hidden_scene_evaluation_approves_without_detected_faces(self) -> None:
        class Session:
            def get_inputs(self):
                return [mock.Mock(name="input")]

            def run(self, *_args, **_kwargs):
                return []

            def get_outputs(self):
                return []

        with tempfile.TemporaryDirectory() as directory:
            scene = Path(directory) / "scene.png"
            Image.new("RGB", (96, 120), "white").save(scene)
            hidden = SceneCast((), "hidden", "crowd")
            with (
                mock.patch.object(module, "_read_identity_entries", return_value={}),
                mock.patch.object(module, "_require_zhang_approved"),
                mock.patch.object(
                    module,
                    "_read_identity_manifest",
                    return_value=({}, {}),
                ),
                mock.patch.object(module, "ensure_model"),
                mock.patch.object(module, "_onnx_session", return_value=Session()),
                mock.patch.object(module, "decode_yunet", return_value=[]),
            ):
                result = module.evaluate_scene_image(
                    scene,
                    hidden,
                    Path("identity.json"),
                    Path("models"),
                    module.IdentityThresholds(),
                    hidden_requires_review=False,
                )
        self.assertEqual(result["status"], "accepted")

    def test_hidden_scene_evaluation_rejects_extra_faces(self) -> None:
        class Session:
            def get_inputs(self):
                return [mock.Mock(name="input")]

            def run(self, *_args, **_kwargs):
                return []

            def get_outputs(self):
                return []

        with tempfile.TemporaryDirectory() as directory:
            scene = Path(directory) / "scene.png"
            Image.new("RGB", (96, 120), "white").save(scene)
            hidden = SceneCast((), "hidden", "none")
            with (
                mock.patch.object(module, "_read_identity_entries", return_value={}),
                mock.patch.object(module, "_require_zhang_approved"),
                mock.patch.object(
                    module,
                    "_read_identity_manifest",
                    return_value=({}, {}),
                ),
                mock.patch.object(module, "ensure_model"),
                mock.patch.object(module, "_onnx_session", return_value=Session()),
                mock.patch.object(
                    module,
                    "decode_yunet",
                    return_value=[face_box(10, 10)],
                ),
                mock.patch.object(
                    module,
                    "_sface_embedding",
                    return_value=np.zeros(128, dtype=np.float32),
                ),
            ):
                result = module.evaluate_scene_image(
                    scene,
                    hidden,
                    Path("identity.json"),
                    Path("models"),
                    module.IdentityThresholds(min_face_pixels=32),
                    hidden_requires_review=False,
                )
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["issues"], ["too_many_faces"])

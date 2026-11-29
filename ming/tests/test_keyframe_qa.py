from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from scripts import keyframe_qa as qa


def write_manifest(path: Path, names: list[str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["name", "prompt", "size"])
        writer.writeheader()
        for name in names:
            writer.writerow({"name": name, "prompt": "prompt", "size": "1920*1080"})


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


if __name__ == "__main__":
    unittest.main()

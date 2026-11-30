from __future__ import annotations

import http.client
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from scripts import generate_images as image_module
from scripts.generate_images import GenerationError, generate_image, save_generation, validate_image_file


class MemoryResponse(io.BytesIO):
    def __enter__(self) -> "MemoryResponse":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


class IncompleteReadResponse(MemoryResponse):
    def read(self, *args: object, **kwargs: object) -> bytes:
        raise http.client.IncompleteRead(b"partial response", 109_505)


def png_bytes(size: tuple[int, int] = (384, 216)) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", size, "#b23a31").save(output, format="PNG")
    return output.getvalue()


class GenerateImageTests(unittest.TestCase):
    def test_prompt_at_model_limit_is_accepted(self) -> None:
        image_module.validate_image_request("x" * 500, "n" * 200)

    def test_prompt_over_model_limit_is_rejected_before_request(self) -> None:
        with mock.patch.object(image_module, "_request_result") as request:
            with self.assertRaisesRegex(ValueError, "500-character"):
                generate_image("x" * 501, "16*9")
        request.assert_not_called()

    def test_negative_prompt_over_model_limit_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "200-character"):
            image_module.validate_image_request("prompt", "n" * 201)

    def test_manifest_rejects_prompt_over_model_limit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "manifest.csv"
            manifest.write_text(
                "name,prompt,size\nscene," + "x" * 501 + ",16*9\n",
                encoding="utf-8-sig",
            )
            with self.assertRaisesRegex(ValueError, "500-character"):
                image_module.load_tasks(manifest, Path(directory) / "generated")

    def test_retry_then_success_records_attempt_count(self) -> None:
        expected = {"data": [{"b64_json": "ignored"}]}
        with mock.patch.object(
            image_module,
            "_request_result",
            side_effect=[GenerationError("temporary"), expected],
        ), mock.patch.object(image_module.time, "sleep"):
            result = generate_image("prompt", "16*9", retries=1, backoff_base=0)
        self.assertEqual(result["_generation"]["attempts"], 2)

    def test_non_retryable_error_is_not_retried(self) -> None:
        with mock.patch.object(
            image_module,
            "_request_result",
            side_effect=GenerationError("bad prompt", retryable=False),
        ) as request:
            with self.assertRaises(GenerationError):
                generate_image("prompt", "16*9", retries=5)
        self.assertEqual(request.call_count, 1)

    def test_incomplete_api_response_is_retryable_generation_error(self) -> None:
        response = IncompleteReadResponse()
        with mock.patch.object(image_module, "_api_key", return_value="test-key"), \
                mock.patch.object(
                    image_module.urllib.request,
                    "urlopen",
                    return_value=response,
                ), \
                self.assertRaises(GenerationError) as raised:
            image_module._request_result("prompt", "16*9", timeout=1)
        self.assertTrue(raised.exception.retryable)
        self.assertIn("IncompleteRead", str(raised.exception))

    def test_incomplete_image_download_is_retried(self) -> None:
        image_data = png_bytes()
        with mock.patch.object(
            image_module.urllib.request,
            "urlopen",
            side_effect=[IncompleteReadResponse(), MemoryResponse(image_data)],
        ), mock.patch.object(image_module.time, "sleep"):
            downloaded = image_module._download_bytes(
                "https://example.test/image.png",
                timeout=1,
                retries=1,
            )
        self.assertEqual(downloaded, image_data)

    def test_save_generation_downloads_and_normalizes_to_png(self) -> None:
        response = MemoryResponse(png_bytes())
        result = {"data": [{"url": "https://example.test/image.jpg"}]}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "portrait.png"
            with mock.patch.object(image_module.urllib.request, "urlopen", return_value=response):
                save_generation(result, output)
            self.assertEqual(validate_image_file(output), (384, 216))
            with Image.open(output) as image:
                self.assertEqual(image.format, "PNG")

    def test_save_generation_accepts_base64_payload(self) -> None:
        import base64

        result = {"data": [{"b64_json": base64.b64encode(png_bytes((320, 320))).decode("ascii")}]}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "portrait.png"
            save_generation(result, output)
            self.assertEqual(validate_image_file(output), (320, 320))

    def test_manifest_dry_run_does_not_require_api_key(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "manifest.csv"
            manifest.write_text(
                "name,prompt,size\nscene 01,test prompt,1920*1080\n",
                encoding="utf-8-sig",
            )
            output_dir = Path(directory) / "generated"
            report = image_module.run_batch(
                manifest, output_dir, dry_run=True, min_interval=0
            )
            self.assertEqual(report[0]["status"], "planned")
            self.assertEqual(report[0]["output"], str(output_dir / "scene_01.png"))
            self.assertFalse((output_dir / "scene_01.png").exists())

    def test_existing_valid_image_is_skipped_and_copied_verbatim(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "manifest.csv"
            manifest.write_text(
                "name,prompt,size\nhead,test prompt,16*9\n", encoding="utf-8-sig"
            )
            output_dir = Path(directory) / "generated"
            output_dir.mkdir()
            (output_dir / "head.png").write_bytes(png_bytes())
            with mock.patch.object(
                image_module, "generate_image", side_effect=AssertionError("must not request")
            ):
                report = image_module.run_batch(
                    manifest, output_dir, dry_run=False, min_interval=0
                )
            self.assertEqual(report[0]["status"], "skipped")
            self.assertEqual(validate_image_file(output_dir / "head.png"), (384, 216))

    def test_validate_only_reports_missing_images(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "manifest.csv"
            manifest.write_text(
                "name,prompt,size\nmissing,test prompt,16*9\n", encoding="utf-8-sig"
            )
            report = image_module.run_batch(
                manifest,
                Path(directory) / "generated",
                dry_run=False,
                validate_only=True,
            )
            self.assertEqual(report[0]["status"], "invalid")
            self.assertIn("missing", report[0]["error"])

    def test_malformed_manifest_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "manifest.csv"
            manifest.write_text("name,prompt\nscene,test\n", encoding="utf-8-sig")
            with self.assertRaisesRegex(ValueError, "missing columns"):
                image_module.load_tasks(manifest, Path(directory) / "generated")

    def test_success_log_contains_hash_and_dimensions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "image.png"
            output.write_bytes(png_bytes())
            entry = image_module._success_entry(
                image_module.GenerationTask("image", "prompt", "16*9", output),
                384,
                216,
                1,
            )
            self.assertEqual(entry["width"], 384)
            self.assertEqual(len(entry["sha256"]), 64)
            json.dumps(entry)


if __name__ == "__main__":
    unittest.main()

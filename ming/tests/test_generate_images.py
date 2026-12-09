from __future__ import annotations

import base64
from contextlib import redirect_stderr
import hashlib
import http.client
import io
import json
import random
import subprocess
import sys
import tempfile
import unittest
import urllib.error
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
    def test_direct_script_cli_imports_local_package(self) -> None:
        result = subprocess.run(
            [sys.executable, "scripts/generate_images.py", "--help"],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_prompt_at_model_limit_is_accepted(self) -> None:
        image_module.validate_image_request(
            "x" * 500,
            "n" * 200,
            provider="teleapi",
        )

    def test_image_identity_rejects_a_missing_reference_instead_of_omitting_it(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            task = image_module.GenerationTask(
                name="missing-reference",
                prompt="Ming portrait prompt",
                size="1920*1080",
                output=root / "output.png",
                ref_images=(root / "missing.png",),
            )

            with self.assertRaisesRegex(
                GenerationError,
                "missing reference image",
            ):
                image_module.image_task_identity(task)

    def test_lyzm_provider_uses_gpt_image_2_6_generation_contract(self) -> None:
        response = MemoryResponse(
            json.dumps(
                {
                    "data": [
                        {
                            "b64_json": base64.b64encode(png_bytes()).decode("ascii")
                        }
                    ]
                }
            ).encode("utf-8")
        )
        with mock.patch.object(
            image_module,
            "_api_key",
            return_value="lyzm-test-key",
        ) as api_key, mock.patch.object(
            image_module.urllib.request,
            "urlopen",
            return_value=response,
        ) as urlopen:
            image_module._request_result(
                "Ming portrait prompt",
                "9*16",
                30.0,
                negative_prompt="no text",
                provider="lyzm-image",
            )

        api_key.assert_called_once_with("lyzm-image")
        request = urlopen.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(
            request.full_url,
            "https://llm.lyzm.xyz/v1/images/generations",
        )
        self.assertEqual(payload["model"], "gpt-image-2.6")
        self.assertEqual(payload["size"], "1024x1536")
        self.assertEqual(payload["response_format"], "b64_json")
        self.assertIn("no text", payload["prompt"])
        self.assertNotIn("negative_prompt", payload)

    def test_lyzm_provider_loads_its_own_api_key(self) -> None:
        with mock.patch.object(
            image_module,
            "load_lyzm_image_key",
            return_value="lyzm-dpapi-key",
        ) as load:
            self.assertEqual(
                image_module._api_key("lyzm-image"),
                "lyzm-dpapi-key",
            )
        load.assert_called_once_with()

    def test_lyzm_reference_request_uses_images_array(self) -> None:
        response = MemoryResponse(
            json.dumps(
                {
                    "data": [
                        {
                            "b64_json": base64.b64encode(png_bytes()).decode("ascii")
                        }
                    ]
                }
            ).encode("utf-8")
        )
        references = [
            "[image omitted]",
        ]
        with mock.patch.object(
            image_module,
            "_api_key",
            return_value="lyzm-test-key",
        ), mock.patch.object(
            image_module.urllib.request,
            "urlopen",
            return_value=response,
        ) as urlopen:
            image_module._request_result(
                "Ming full-body prompt",
                "9*16",
                30.0,
                provider="lyzm-image",
                ref_data_urls=references,
            )

        request = urlopen.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["images"], references)
        self.assertNotIn("ref_b64", payload)
        self.assertNotIn("image", payload)

    def test_lyzm_reference_body_over_guard_is_rejected_before_network(self) -> None:
        with mock.patch.object(
            image_module,
            "_api_key",
            return_value="lyzm-test-key",
        ), mock.patch.object(
            image_module.urllib.request,
            "urlopen",
        ) as urlopen:
            with self.assertRaisesRegex(
                GenerationError,
                "LYZM image request body exceeds",
            ):
                image_module._request_result(
                    "Ming full-body prompt",
                    "9*16",
                    30.0,
                    provider="lyzm-image",
                    ref_data_urls=["x" * 1_000_001],
                )

        urlopen.assert_not_called()

    def test_lyzm_generate_image_prepares_reference_as_data_urls(self) -> None:
        references = ["[image omitted]"]
        with tempfile.TemporaryDirectory() as directory:
            reference = Path(directory) / "head.png"
            reference.write_bytes(png_bytes())
            with mock.patch.object(
                image_module,
                "prepare_muse_reference_data_urls",
                return_value=(references, [{"index": 0}]),
            ) as prepare, mock.patch.object(
                image_module,
                "_request_result",
                return_value={
                    "data": [{"b64_json": base64.b64encode(png_bytes()).decode("ascii")}]
                },
            ) as request:
                image_module.generate_image(
                    "Ming full-body prompt",
                    "9*16",
                    retries=0,
                    ref_image=reference,
                    provider="lyzm-image",
                    pacer=image_module.RequestPacer(min_interval=0),
                )

        prepare.assert_called_once_with((reference,))
        request.assert_called_once()
        self.assertEqual(
            request.call_args.kwargs["ref_data_urls"],
            references,
        )
        self.assertEqual(request.call_args.kwargs["ref_b64"], "")

    def test_request_uses_standard_single_image_url_response_fields(self) -> None:
        response = MemoryResponse(
            json.dumps(
                {
                    "created": 1,
                    "data": [{"url": "https://example.invalid/image.png"}],
                }
            ).encode("utf-8")
        )
        with mock.patch.object(
            image_module.urllib.request,
            "urlopen",
            return_value=response,
        ) as open_url:
            image_module._request_result(
                "prompt",
                "1*1",
                30.0,
                provider="teleapi",
            )
        request = open_url.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["n"], 1)
        self.assertEqual(payload["response_format"], "url")

    def test_prompt_over_model_limit_is_rejected_before_request(self) -> None:
        with mock.patch.object(image_module, "_request_result") as request:
            with self.assertRaisesRegex(ValueError, "500-character"):
                generate_image("x" * 501, "16*9", provider="teleapi")
        request.assert_not_called()

    def test_negative_prompt_over_model_limit_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "200-character"):
            image_module.validate_image_request(
                "prompt",
                "n" * 201,
                provider="teleapi",
            )

    def test_new_api_muse_accepts_its_long_prompt_limits(self) -> None:
        image_module.validate_image_request(
            "p" * 1000,
            "n" * 800,
            "16*9",
            provider="new-api-muse",
        )

    def test_api_key_never_reads_env_or_env_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".env.local").write_text(
                "TELEAPI_DRAW_API_KEY=must-not-load\n",
                encoding="utf-8",
            )
            with mock.patch.dict(image_module.os.environ, {}, clear=True), \
                    mock.patch.object(
                        image_module,
                        "load_ainc_image_key",
                        return_value="dpapi-key",
                    ):
                self.assertEqual(image_module._api_key(), "dpapi-key")

    def test_ainc_provider_uses_dedicated_key_and_gpt_image_contract(self) -> None:
        response = MemoryResponse(
            json.dumps(
                {
                    "data": [
                        {
                            "b64_json": base64.b64encode(png_bytes()).decode(
                                "ascii"
                            )
                        }
                    ]
                }
            ).encode("utf-8")
        )
        references = ["[image omitted]"]
        with mock.patch.object(
            image_module,
            "_api_key",
            return_value="ainc-test-key",
        ) as api_key, mock.patch.object(
            image_module.urllib.request,
            "urlopen",
            return_value=response,
        ) as urlopen:
            image_module._request_result(
                "Ming portrait prompt",
                "1920*1080",
                30.0,
                negative_prompt="no text",
                provider="ainc-image",
                ref_data_urls=references,
            )

        api_key.assert_called_once_with("ainc-image")
        request = urlopen.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(
            request.full_url,
            "https://ainc.ccwu.cc/v1/images/generations",
        )
        self.assertEqual(payload["model"], "gpt-image-2.6")
        self.assertEqual(payload["size"], "1792x1024")
        self.assertEqual(payload["response_format"], "b64_json")
        self.assertEqual(payload["images"], references)

    def test_ainc_provider_loads_its_dedicated_dpapi_key(self) -> None:
        with mock.patch.object(
            image_module,
            "load_ainc_image_key",
            return_value="ainc-dpapi-key",
        ) as load:
            self.assertEqual(
                image_module._api_key("ainc-image"),
                "ainc-dpapi-key",
            )
        load.assert_called_once_with()

    def test_image_request_uses_fixed_user_agent(self) -> None:
        response = MemoryResponse(
            json.dumps({"data": [{"url": "https://example.test/result.png"}]}).encode()
        )
        with mock.patch.object(image_module, "_api_key", return_value="test-key"), \
                mock.patch.object(
                    image_module.urllib.request,
                    "urlopen",
                    return_value=response,
                ) as urlopen:
            image_module._request_result("prompt", "1920*1080", timeout=1)
        request = urlopen.call_args.args[0]
        self.assertEqual(
            request.get_header("User-agent"),
            image_module.IMAGE_USER_AGENT,
        )

    def test_request_pacer_waits_until_fifteen_seconds_after_previous_response(self) -> None:
        now = [100.0]
        pacer = image_module.RequestPacer(
            min_interval=15.0,
            clock=lambda: now[0],
            sleep=mock.Mock(),
        )
        pacer.before_request()
        pacer.after_response()
        now[0] = 101.0
        pacer.before_request()
        pacer.sleep.assert_called_once_with(14.0)

    def test_retry_after_is_honored_and_character_budget_is_three_attempts(self) -> None:
        errors = [
            GenerationError("rate limited", retryable=True, retry_after=90.0),
            GenerationError("temporary", retryable=True),
            GenerationError("still temporary", retryable=True),
        ]
        with mock.patch.object(
            image_module,
            "_request_result",
            side_effect=errors,
        ) as request, mock.patch.object(image_module.time, "sleep") as sleep:
            with self.assertRaises(GenerationError):
                generate_image("prompt", "1920*1080", retries=2, backoff_base=30)
        self.assertEqual(request.call_count, 3)
        self.assertEqual(
            [call.args[0] for call in sleep.call_args_list],
            [90.0, 60.0],
        )

    def test_rgba_reference_is_composited_on_neutral_background(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "head.png"
            image = Image.new("RGBA", (160, 90), (0, 0, 0, 0))
            image.paste((255, 0, 0, 255), (40, 20, 120, 70))
            image.save(source)
            _, metadata = image_module.prepare_reference_base64(source)
        self.assertEqual(metadata["alpha_composite_rgb"], [31, 34, 38])
        self.assertEqual(metadata["opaque_pixel_count"], 50 * 80)
        self.assertEqual(metadata["transparent_pixel_count"], 160 * 90 - 50 * 80)

    def test_manifest_rejects_prompt_over_model_limit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "manifest.csv"
            manifest.write_text(
                "name,prompt,size,provider\nscene," + "x" * 501 + ",16*9,teleapi\n",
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

    def test_save_generation_center_crops_explicit_pixel_size(self) -> None:
        result = {
            "data": [
                {
                    "b64_json": base64.b64encode(png_bytes((400, 200))).decode(
                        "ascii"
                    )
                }
            ]
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "scene.png"

            save_generation(result, output, requested_size="1920*1080")

            self.assertEqual(validate_image_file(output), (1920, 1080))
            normalization = result["_generation"]["normalization"]
            self.assertEqual(normalization["source_size"], [400, 200])
            self.assertEqual(normalization["target_size"], [1920, 1080])
            self.assertEqual(normalization["crop_box"], [22, 0, 378, 200])

    def test_overwrite_backs_up_existing_bytes_before_replacement(self) -> None:
        original = png_bytes((320, 320))
        result = {
            "data": [
                {
                    "b64_json": base64.b64encode(
                        png_bytes((1920, 1080))
                    ).decode("ascii")
                }
            ]
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "scene.png"
            output.write_bytes(original)

            save_generation(result, output, requested_size="1920*1080")

            backup = Path(result["_generation"]["backup"])
            self.assertEqual(backup.read_bytes(), original)
            self.assertNotEqual(output.read_bytes(), original)
            self.assertEqual(validate_image_file(output), (1920, 1080))
            backups = list((output.parent / "_generation_backups").rglob("*.png"))
            self.assertEqual(backups, [backup])

    def test_backup_failure_prevents_existing_image_overwrite(self) -> None:
        original = png_bytes((320, 320))
        result = {
            "data": [
                {
                    "b64_json": base64.b64encode(
                        png_bytes((1920, 1080))
                    ).decode("ascii")
                }
            ]
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "scene.png"
            output.write_bytes(original)
            with mock.patch.object(
                image_module,
                "_backup_existing_output",
                side_effect=OSError("backup unavailable"),
            ):
                with self.assertRaisesRegex(OSError, "backup unavailable"):
                    save_generation(result, output, requested_size="1920*1080")

            self.assertEqual(output.read_bytes(), original)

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

    def test_concurrent_manifest_uses_configured_worker_count(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "manifest.csv"
            manifest.write_text(
                "name,prompt,size\n"
                "a,prompt,1920*1080\n"
                "b,prompt,1920*1080\n"
                "c,prompt,1920*1080\n"
                "d,prompt,1920*1080\n",
                encoding="utf-8-sig",
            )
            with mock.patch.object(
                image_module,
                "generate_image",
                return_value={
                    "data": [{"url": "https://example.invalid/result.png"}],
                    "_generation": {"attempts": 1},
                },
            ) as generate, mock.patch.object(
                image_module,
                "save_generation",
            ), mock.patch.object(
                image_module,
                "validate_image_file",
                return_value=(1920, 1080),
            ), mock.patch.object(
                image_module,
                "image_task_identity",
                return_value={
                    "provider": "ainc-image",
                    "model": "gpt-image-2.6",
                    "prompt_sha256": "a" * 64,
                    "negative_prompt_sha256": "b" * 64,
                    "size": "1920*1080",
                    "reference_sha256": "",
                    "reference_images_sha256_json": "[]",
                },
            ), mock.patch.object(
                image_module,
                "_success_entry",
                side_effect=lambda task, *args, **kwargs: {
                    "status": "success",
                    "name": task.name,
                    "output": str(task.output),
                },
            ):
                results = image_module.run_batch_concurrent(
                    manifest,
                    root / "outputs",
                    max_concurrent=4,
                    dry_run=False,
                    overwrite=True,
                    max_consecutive_failures=3,
                )

        self.assertEqual(generate.call_count, 4)
        self.assertEqual(
            [item["status"] for item in results],
            ["success"] * 4,
        )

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

    def test_existing_wrong_size_is_regenerated_for_explicit_pixel_request(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "manifest.csv"
            manifest.write_text(
                "name,prompt,size\nscene,test prompt,1920*1080\n",
                encoding="utf-8-sig",
            )
            output_dir = root / "generated"
            output_dir.mkdir()
            output = output_dir / "scene.png"
            output.write_bytes(png_bytes((384, 216)))
            generated = {
                "data": [
                    {
                        "b64_json": base64.b64encode(
                            png_bytes((400, 200))
                        ).decode("ascii")
                    }
                ]
            }

            with mock.patch.object(
                image_module,
                "generate_image",
                return_value=generated,
            ) as generate:
                report = image_module.run_batch(
                    manifest,
                    output_dir,
                    dry_run=False,
                    min_interval=0,
                )

            generate.assert_called_once()
            self.assertEqual(report[0]["status"], "success")
            self.assertEqual(validate_image_file(output), (1920, 1080))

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

    def test_manifest_resolves_reference_relative_to_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            references = root / "references"
            references.mkdir()
            (references / "head.png").write_bytes(png_bytes())
            manifest = root / "keyframes.csv"
            manifest.write_text(
                "name,prompt,size,ref_image\n"
                "scene_18,prompt,1920*1080,references/head.png\n",
                encoding="utf-8-sig",
            )
            task = image_module.load_tasks(manifest, root / "generated")[0]
            self.assertEqual(task.ref_image, references / "head.png")

    def test_manifest_resolves_ordered_muse_references_and_provider(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            references = root / "references"
            references.mkdir()
            first = references / "zeng_xian.png"
            second = references / "yan_shifan.png"
            first.write_bytes(png_bytes())
            second.write_bytes(png_bytes((320, 320)))
            manifest = root / "keyframes.csv"
            manifest.write_text(
                "name,prompt,size,ref_image,ref_images_json,provider\n"
                'scene,"prompt",1920*1080,"references/board.png",'
                '"[""references/zeng_xian.png"",""references/yan_shifan.png""]",'
                "muse2api\n",
                encoding="utf-8-sig",
            )
            task = image_module.load_tasks(manifest, root / "generated")[0]

            self.assertEqual(task.provider, "muse2api")
            self.assertEqual(
                task.reference_paths(),
                (first, second),
            )

    def test_request_payload_uses_bare_base64_without_data_url(self) -> None:
        sample_b64 = base64.b64encode(b"reference-test").decode("ascii")
        response = MemoryResponse(
            json.dumps(
                {"data": [{"b64_json": base64.b64encode(png_bytes()).decode("ascii")}]}
            ).encode()
        )
        with mock.patch.object(
            image_module, "_api_key", return_value="test-key"
        ), mock.patch.object(
            image_module.urllib.request, "urlopen", return_value=response
        ) as urlopen:
            image_module._request_result(
                "prompt",
                "1920*1080",
                1,
                negative_prompt="",
                ref_b64=sample_b64,
                provider="teleapi",
            )
        payload = json.loads(urlopen.call_args.args[0].data.decode("utf-8"))
        self.assertEqual(payload["ref_b64"], sample_b64)
        self.assertNotIn("data:", payload["ref_b64"])
        self.assertNotIn(",", sample_b64)

    def test_muse_multi_reference_request_uses_images_array_without_ref_b64(self) -> None:
        response = MemoryResponse(
            json.dumps(
                {"data": [{"url": "https://example.invalid/image.png"}]}
            ).encode("utf-8")
        )
        references = [
            "data:image/jpeg;base64,Zmlyc3Q=",
            "data:image/jpeg;base64,c2Vjb25k",
        ]
        with mock.patch.object(
            image_module, "_api_key", return_value="muse-test-key"
        ), mock.patch.object(
            image_module.urllib.request,
            "urlopen",
            return_value=response,
        ) as urlopen:
            image_module._request_result(
                "prompt",
                "1920*1080",
                30.0,
                negative_prompt="no text",
                provider="muse2api",
                base_url="http://127.0.0.1:18610",
                ref_data_urls=references,
            )

        request = urlopen.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(
            request.full_url,
            "http://127.0.0.1:18610/v1/images/generations",
        )
        self.assertEqual(request.get_header("Authorization"), "Bearer muse-test-key")
        self.assertEqual(payload["model"], "muse-image")
        self.assertEqual(payload["size"], "16:9")
        self.assertEqual(payload["images"], references)
        self.assertNotIn("ref_b64", payload)
        self.assertNotIn("reference_image", payload)

    def test_new_api_muse_uses_its_own_provider_and_base_url(self) -> None:
        response = MemoryResponse(
            json.dumps(
                {
                    "data": [
                        {
                            "url": "https://cdn.example.invalid/image.webp",
                        }
                    ]
                }
            ).encode("utf-8")
        )
        references = [
            "[image omitted]",
            "[image omitted]",
        ]
        with mock.patch.object(
            image_module,
            "_api_key",
            return_value="new-api-key",
        ) as api_key, mock.patch.object(
            image_module.urllib.request,
            "urlopen",
            return_value=response,
        ) as urlopen:
            result = image_module._request_result(
                "prompt",
                "1920*1080",
                30.0,
                provider="new-api-muse",
                ref_data_urls=references,
            )

        api_key.assert_called_once_with("new-api-muse")
        request = urlopen.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(
            request.full_url,
            "https://api.freeshengtu.com/v1/images/generations",
        )
        self.assertEqual(request.get_header("User-agent"), image_module.IMAGE_USER_AGENT)
        self.assertEqual(payload["model"], "muse-image")
        self.assertEqual(payload["size"], "1792x1024")
        self.assertEqual(payload["images"], references)
        self.assertNotIn("timeout", payload)
        self.assertEqual(
            result["data"][0]["url"],
            "https://cdn.example.invalid/image.webp",
        )

    def test_new_api_gpt_image_uses_selected_model_and_references(self) -> None:
        response = MemoryResponse(
            json.dumps(
                {
                    "data": [
                        {
                            "url": "https://cdn.example.invalid/flare.webp",
                        }
                    ]
                }
            ).encode("utf-8")
        )
        references = [
            "[image omitted]",
            "[image omitted]",
        ]
        with mock.patch.object(
            image_module,
            "_api_key",
            return_value="new-api-key",
        ) as api_key, mock.patch.object(
            image_module.urllib.request,
            "urlopen",
            return_value=response,
        ) as urlopen:
            result = image_module._request_result(
                "prompt",
                "1792*1024",
                30.0,
                negative_prompt="no copied identity",
                provider="new-api-image",
                model="gpt-image-2.6-flare",
                ref_data_urls=references,
            )

        api_key.assert_called_once_with("new-api-image")
        request = urlopen.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(
            request.full_url,
            "https://api.freeshengtu.com/v1/images/generations",
        )
        self.assertEqual(payload["model"], "gpt-image-2.6-flare")
        self.assertEqual(payload["size"], "1792x1024")
        self.assertEqual(payload["response_format"], "b64_json")
        self.assertEqual(payload["images"], references)
        self.assertIn("no copied identity", payload["prompt"])
        self.assertNotIn("timeout", payload)
        self.assertEqual(
            result["data"][0]["url"],
            "https://cdn.example.invalid/flare.webp",
        )

    def test_new_api_gpt_image_maps_exact_609_figure_size(self) -> None:
        response = MemoryResponse(
            json.dumps(
                {
                    "data": [
                        {
                            "b64_json": base64.b64encode(png_bytes()).decode(
                                "ascii"
                            )
                        }
                    ]
                }
            ).encode("utf-8")
        )
        with mock.patch.object(
            image_module,
            "_api_key",
            return_value="new-api-key",
        ), mock.patch.object(
            image_module.urllib.request,
            "urlopen",
            return_value=response,
        ) as urlopen:
            image_module._request_result(
                "prompt",
                "736*1312",
                30.0,
                provider="new-api-image",
                model="gpt-image-2.6-flare",
            )

        payload = json.loads(urlopen.call_args.args[0].data.decode("utf-8"))
        self.assertEqual(payload["size"], "1024x1792")
        self.assertEqual(
            image_module.EXPLICIT_PIXEL_SIZES["736*1312"],
            (736, 1312),
        )

    def test_new_api_gpt_image_rejects_an_unknown_model_before_request(self) -> None:
        with mock.patch.object(
            image_module.urllib.request,
            "urlopen",
        ) as urlopen:
            with self.assertRaises(ValueError):
                image_module._request_result(
                    "prompt",
                    "1792*1024",
                    30.0,
                    provider="new-api-image",
                    model="gpt-image-does-not-exist",
                )

        urlopen.assert_not_called()

    def test_manifest_model_column_is_kept_on_generation_task(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "heads.csv"
            manifest.write_text(
                "name,prompt,size,provider,model\n"
                "head,prompt,1792*1024,new-api-image,gpt-image-2.6-sunburst\n",
                encoding="utf-8-sig",
            )

            tasks = image_module.load_tasks(manifest, root / "generated")

        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0].provider, "new-api-image")
        self.assertEqual(tasks[0].model, "gpt-image-2.6-sunburst")

    def test_new_api_delivery_failure_400_is_retryable(self) -> None:
        error = urllib.error.HTTPError(
            image_module.NEW_API_MUSE_BASE_URL,
            400,
            "Bad Request",
            {},
            io.BytesIO(
                json.dumps(
                    {
                        "error": {
                            "code": "image_generation_failed",
                            "message": "Image generation or delivery failed",
                            "type": "invalid_request_error",
                        }
                    }
                ).encode("utf-8")
            ),
        )
        with mock.patch.object(
            image_module.urllib.request,
            "urlopen",
            side_effect=error,
        ):
            with self.assertRaises(GenerationError) as raised:
                image_module._request_result(
                    "prompt",
                    "1920*1080",
                    1,
                    provider="new-api-muse",
                )

        self.assertTrue(raised.exception.retryable)
        self.assertEqual(
            raised.exception.code,
            "image_generation_failed",
        )

    def test_muse_reference_budget_prevents_413_sized_data_url_payload(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first.png"
            second = root / "second.png"
            first.write_bytes(png_bytes((900, 900)))
            second.write_bytes(png_bytes((900, 900)))

            data_urls, metadata = image_module.prepare_muse_reference_data_urls(
                (first, second),
                max_total_data_url_chars=120_000,
            )

            self.assertEqual(len(data_urls), 2)
            self.assertLessEqual(sum(len(value) for value in data_urls), 120_000)
            self.assertTrue(all(value.startswith("data:image/jpeg;base64,") for value in data_urls))
            self.assertEqual([item["index"] for item in metadata], [0, 1])
            self.assertNotIn("Zmlyc3Q=", json.dumps(metadata))

    def test_http_413_is_nonretryable_and_reports_the_transport_limit(self) -> None:
        error = urllib.error.HTTPError(
            image_module.API_URL,
            413,
            "Payload Too Large",
            {},
            io.BytesIO(b'{"error":"request body too large"}'),
        )
        with mock.patch.object(
            image_module.urllib.request,
            "urlopen",
            side_effect=error,
        ):
            with self.assertRaises(GenerationError) as raised:
                image_module._request_result(
                    "prompt",
                    "1920*1080",
                    1,
                    provider="muse2api",
                )

        self.assertFalse(raised.exception.retryable)
        self.assertEqual(raised.exception.status_code, 413)
        self.assertIn("client_max_body_size", str(raised.exception))

    def test_manifest_batch_stops_after_first_413_instead_of_replaying_it(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "keyframes.csv"
            manifest.write_text(
                "name,prompt,size,provider\n"
                "first,prompt,1920*1080,muse2api\n"
                "second,prompt,1920*1080,muse2api\n",
                encoding="utf-8-sig",
            )
            with mock.patch.object(
                image_module,
                "generate_image",
                side_effect=GenerationError(
                    "HTTP 413: request body rejected",
                    retryable=False,
                    status_code=413,
                ),
            ) as generate:
                report = image_module.run_batch(
                    manifest,
                    root / "generated",
                    dry_run=False,
                    min_interval=0,
                    state_file=root / "state.jsonl",
                )

            self.assertEqual(generate.call_count, 1)
            self.assertEqual(report[0]["status"], "failed")
            self.assertEqual(len(report), 1)

    def test_provider_override_is_persisted_in_success_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "keyframes.csv"
            manifest.write_text(
                "name,prompt,size,provider\n"
                "scene,prompt,1920*1080,muse2api\n",
                encoding="utf-8-sig",
            )
            generated = {
                "data": [
                    {
                        "b64_json": base64.b64encode(
                            png_bytes((1920, 1080))
                        ).decode("ascii")
                    }
                ]
            }
            state_file = root / "state.jsonl"
            with mock.patch.object(
                image_module,
                "generate_image",
                return_value=generated,
            ) as generate:
                report = image_module.run_batch(
                    manifest,
                    root / "generated",
                    dry_run=False,
                    min_interval=0,
                    provider="new-api-muse",
                    state_file=state_file,
                )

            self.assertEqual(report[0]["status"], "success")
            self.assertEqual(
                generate.call_args.kwargs["provider"],
                "new-api-muse",
            )
            entry = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(entry["provider"], "new-api-muse")
            self.assertEqual(entry["model"], "muse-image")

    def test_quota_exhausted_502_is_nonretryable_and_classified(self) -> None:
        error = urllib.error.HTTPError(
            image_module.MUSE2API_BASE_URL,
            502,
            "Bad Gateway",
            {},
            io.BytesIO(
                json.dumps(
                    {
                        "error": {
                            "message": "Muse：已达用量上限。你的每周总使用量将重置。",
                            "code": 502,
                        }
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
            ),
        )
        with mock.patch.object(
            image_module.urllib.request,
            "urlopen",
            side_effect=error,
        ):
            with self.assertRaises(GenerationError) as raised:
                image_module._request_result(
                    "prompt",
                    "1920*1080",
                    1,
                    provider="muse2api",
                )

        self.assertFalse(raised.exception.retryable)
        self.assertEqual(raised.exception.code, "quota_exhausted")

    def test_new_api_subscription_quota_403_is_nonretryable_and_classified(
        self,
    ) -> None:
        error = urllib.error.HTTPError(
            image_module.NEW_API_MUSE_BASE_URL,
            403,
            "Forbidden",
            {},
            io.BytesIO(
                json.dumps(
                    {
                        "error": {
                            "code": "insufficient_user_quota",
                            "message": (
                                "subscription quota insufficient, "
                                "need=500000"
                            ),
                            "type": "invalid_request_error",
                        }
                    }
                ).encode("utf-8")
            ),
        )
        with mock.patch.object(
            image_module.urllib.request,
            "urlopen",
            side_effect=error,
        ):
            with self.assertRaises(GenerationError) as raised:
                image_module._request_result(
                    "prompt",
                    "1920*1080",
                    1,
                    provider="new-api-muse",
                )

        self.assertFalse(raised.exception.retryable)
        self.assertEqual(raised.exception.status_code, 403)
        self.assertEqual(raised.exception.code, "quota_exhausted")

    def test_manifest_batch_stops_after_quota_exhaustion(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "keyframes.csv"
            manifest.write_text(
                "name,prompt,size,provider\n"
                "first,prompt,1920*1080,muse2api\n"
                "second,prompt,1920*1080,muse2api\n",
                encoding="utf-8-sig",
            )
            with mock.patch.object(
                image_module,
                "generate_image",
                side_effect=GenerationError(
                    "Muse quota exhausted",
                    retryable=False,
                    code="quota_exhausted",
                ),
            ) as generate:
                report = image_module.run_batch(
                    manifest,
                    root / "generated",
                    dry_run=False,
                    min_interval=0,
                    state_file=root / "state.jsonl",
                )

            self.assertEqual(generate.call_count, 1)
            self.assertEqual(report[0]["status"], "failed")
            self.assertEqual(report[0]["error_code"], "quota_exhausted")

    def test_muse_batch_downloads_relative_media_url_from_base_url(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "keyframes.csv"
            manifest.write_text(
                "name,prompt,size,provider\n"
                "scene,prompt,1920*1080,muse2api\n",
                encoding="utf-8-sig",
            )
            api_response = MemoryResponse(
                json.dumps(
                    {
                        "data": [
                            {
                                "url": "/v1/media/result.webp",
                                "kind": "image",
                            }
                        ]
                    }
                ).encode("utf-8")
            )
            image_response = MemoryResponse(png_bytes((1920, 1080)))
            with mock.patch.object(
                image_module,
                "_api_key",
                return_value="muse-test-key",
            ), mock.patch.object(
                image_module.urllib.request,
                "urlopen",
                side_effect=[api_response, image_response],
            ) as urlopen:
                report = image_module.run_batch(
                    manifest,
                    root / "generated",
                    dry_run=False,
                    retries=0,
                    min_interval=0,
                    provider="muse2api",
                    base_url="http://127.0.0.1:18610",
                    state_file=root / "state.jsonl",
                )

            self.assertEqual(report[0]["status"], "success")
            self.assertEqual(
                urlopen.call_args_list[1].args[0],
                "http://127.0.0.1:18610/v1/media/result.webp",
            )
            self.assertEqual(
                validate_image_file(root / "generated" / "scene.png"),
                (1920, 1080),
            )

    def test_reference_hash_or_prompt_change_disables_reuse(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference.png"
            reference.write_bytes(png_bytes())
            output = root / "scene.png"
            output.write_bytes(png_bytes((1920, 1080)))
            task = image_module.GenerationTask(
                "scene",
                "prompt",
                "1920*1080",
                output,
                negative_prompt="negative",
                ref_image=reference,
            )
            logged = {
                "status": "success",
                **image_module.image_task_identity(task),
                "width": 1920,
                "height": 1080,
            }
            self.assertTrue(image_module._can_reuse_image(task, logged))
            reference.write_bytes(png_bytes((320, 320)))
            self.assertFalse(image_module._can_reuse_image(task, logged))
            task = image_module.GenerationTask(
                "scene",
                "changed prompt",
                "1920*1080",
                output,
                negative_prompt="negative",
                ref_image=reference,
            )
            self.assertFalse(image_module._can_reuse_image(task, logged))

    def test_state_log_never_contains_reference_base64_or_data_url(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "image.png"
            output.write_bytes(png_bytes())
            reference = root / "reference.png"
            reference.write_bytes(png_bytes())
            task = image_module.GenerationTask(
                "scene",
                "prompt",
                "1920*1080",
                output,
                ref_image=reference,
            )
            entry = image_module._success_entry(task, 384, 216, 1)
            serialized = json.dumps(entry)
            self.assertNotIn("ref_b64", serialized)
            self.assertNotIn("data:image", serialized)
            self.assertEqual(len(entry["reference_sha256"]), 64)

    def test_generation_error_redacts_reference_payload(self) -> None:
        payload = base64.b64encode(b"reference-test" * 64).decode("ascii")
        message = f'HTTP 400 {{"ref_b64":"{payload}"}}'
        redacted = image_module._redact_generation_diagnostic(message)
        self.assertNotIn(payload, redacted)
        self.assertIn("[REDACTED]", redacted)

    def test_reference_is_compressed_without_embedding_payload_in_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            reference = Path(directory) / "large.png"
            reference.write_bytes(png_bytes((2200, 1000)))
            encoded, metadata = image_module.prepare_reference_base64(reference)
        self.assertLessEqual(max(metadata["width"], metadata["height"]), 1536)
        self.assertLessEqual(metadata["width"] / metadata["height"], 2.3)
        self.assertEqual(metadata["original_width"], 2200)
        self.assertEqual(len(metadata["compressed_sha256"]), 64)
        self.assertNotIn(b"reference", base64.b64decode(encoded))

    def test_reference_compression_continues_past_max_edge_when_optional_cap_exceeded(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "noisy.png"
            pixels = random.Random(609).randbytes(1536 * 1536)
            Image.frombytes("L", (1536, 1536), pixels).save(source, format="PNG")
            probe = io.BytesIO()
            with Image.open(source) as image:
                image.save(probe, format="JPEG", quality=60, optimize=True)
            optional_cap = 1024
            encoded, metadata = image_module.prepare_reference_base64(
                source,
                max_b64_chars=optional_cap,
            )
        self.assertLessEqual(len(encoded), optional_cap)
        self.assertLess(max(metadata["width"], metadata["height"]), 1536)
        self.assertLessEqual(metadata["quality"], 60)

    def test_direct_cli_error_is_redacted(self) -> None:
        diagnostic = "A" * 300
        stderr = io.StringIO()
        argv = [
            "generate_images.py",
            "--prompt",
            "prompt",
            "--output",
            "unused.png",
        ]
        with redirect_stderr(stderr), mock.patch.object(
            image_module,
            "_direct_generation_result",
            side_effect=RuntimeError(f'provider rejected ref_b64="{diagnostic}"'),
        ), mock.patch.object(image_module.sys, "argv", argv):
            exit_code = image_module.main()
        self.assertEqual(exit_code, 1)
        output = stderr.getvalue()
        self.assertNotIn(diagnostic, output)
        self.assertIn("[REDACTED]", output)

    def test_state_identity_gates_reuse_and_replacement(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference.png"
            reference.write_bytes(png_bytes())
            manifest = root / "manifest.csv"
            manifest.write_text(
                "name,prompt,size,ref_image\nhead,prompt,16*9,reference.png\n",
                encoding="utf-8-sig",
            )
            output_dir = root / "generated"
            output_dir.mkdir()
            output = output_dir / "head.png"
            output.write_bytes(png_bytes())
            state_file = root / "state.jsonl"
            task = image_module.GenerationTask(
                "head", "prompt", "16*9", output, ref_image=reference
            )
            image_module._write_log(
                state_file,
                {
                    "status": "success",
                    "name": "head",
                    "output": str(output),
                    **image_module.image_task_identity(task),
                    "sha256": image_module._file_sha256(output),
                    "width": 384,
                    "height": 216,
                },
            )
            with mock.patch.object(
                image_module, "generate_image", side_effect=AssertionError("must not request")
            ):
                report = image_module.run_batch(
                    manifest,
                    output_dir,
                    dry_run=False,
                    min_interval=0,
                    state_file=state_file,
                )
            self.assertEqual(report[0]["status"], "skipped")
            skipped = json.loads(state_file.read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual(skipped["status"], "skipped")
            self.assertEqual(
                skipped["prompt_sha256"],
                image_module.image_task_identity(task)["prompt_sha256"],
            )

            changed_manifest = root / "changed.csv"
            changed_manifest.write_text(
                "name,prompt,size,ref_image\nhead,changed,16*9,reference.png\n",
                encoding="utf-8-sig",
            )
            generated = {"data": [{"b64_json": base64.b64encode(png_bytes()).decode("ascii")}]}
            with mock.patch.object(
                image_module, "generate_image", return_value=generated
            ):
                report = image_module.run_batch(
                    changed_manifest,
                    output_dir,
                    dry_run=False,
                    min_interval=0,
                    state_file=state_file,
                )
            self.assertEqual(report[0]["status"], "replaced")
            replaced = json.loads(state_file.read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual(replaced["status"], "replaced")

    def test_skipped_log_with_matching_identity_is_reusable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "scene.png"
            output.write_bytes(png_bytes((384, 216)))
            task = image_module.GenerationTask(
                "scene",
                "prompt",
                "384*216",
                output,
                "negative",
            )
            logged = {
                "status": "skipped",
                "name": task.name,
                "output": str(task.output),
                "width": 384,
                "height": 216,
                "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
                **image_module.image_task_identity(task),
            }
            self.assertTrue(image_module._can_reuse_image(task, logged))

    def test_latest_reusable_log_ignores_later_network_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / "state.jsonl"
            state.write_text(
                json.dumps({"status": "success", "name": "scene"})
                + "\n"
                + json.dumps({"status": "failed", "name": "scene", "error": "HTTP 502"})
                + "\n",
                encoding="utf-8",
            )
            logged = image_module._latest_reusable_generation_log(state).get("scene")
            self.assertEqual(logged["status"], "success")

    def test_direct_generation_uses_compressed_reference_and_records_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference.png"
            reference.write_bytes(png_bytes((1800, 900)))
            output = root / "generated" / "direct.png"
            state_file = root / "state.jsonl"
            argv = [
                "generate_images.py",
                "--prompt",
                "prompt",
                "--ref-image",
                str(reference),
                "--output",
                str(output),
                "--state-file",
                str(state_file),
                "--provider",
                "teleapi",
            ]
            def direct_response() -> MemoryResponse:
                return MemoryResponse(
                    json.dumps(
                        {"data": [{"b64_json": base64.b64encode(png_bytes()).decode("ascii")}]}
                    ).encode()
                )

            with mock.patch.object(image_module, "_api_key", return_value="test-key"), \
                    mock.patch.object(
                        image_module.urllib.request,
                        "urlopen",
                        side_effect=lambda *_args, **_kwargs: direct_response(),
                    ) as urlopen, \
                    mock.patch.object(image_module.sys, "argv", argv):
                exit_code = image_module.main()
            self.assertEqual(exit_code, 0)
            payload = json.loads(urlopen.call_args.args[0].data.decode("utf-8"))
            self.assertIn("ref_b64", payload)
            self.assertNotIn("data:", payload["ref_b64"])
            self.assertEqual(urlopen.call_count, 1)
            entry = json.loads(state_file.read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual(entry["status"], "success")
            self.assertEqual(len(entry["reference_sha256"]), 64)

            with mock.patch.object(image_module, "_api_key", return_value="test-key"), \
                    mock.patch.object(
                        image_module.urllib.request,
                        "urlopen",
                        return_value=direct_response(),
                    ) as reuse_urlopen, \
                    mock.patch.object(image_module.sys, "argv", argv):
                image_module.main()
            self.assertEqual(reuse_urlopen.call_count, 0)
            self.assertEqual(
                json.loads(state_file.read_text(encoding="utf-8").splitlines()[-1])["status"],
                "skipped",
            )

            reference.write_bytes(png_bytes((1400, 700)))
            with mock.patch.object(image_module, "_api_key", return_value="test-key"), \
                    mock.patch.object(
                        image_module.urllib.request,
                        "urlopen",
                        return_value=direct_response(),
                    ) as changed_urlopen, \
                    mock.patch.object(image_module.sys, "argv", argv):
                image_module.main()
            self.assertEqual(changed_urlopen.call_count, 1)
            self.assertEqual(
                json.loads(state_file.read_text(encoding="utf-8").splitlines()[-1])["status"],
                "replaced",
            )

    def test_direct_valid_output_without_state_is_migrated_as_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "legacy.png"
            output.write_bytes(png_bytes())
            state_file = root / "state.jsonl"
            argv = [
                "generate_images.py",
                "--prompt",
                "prompt",
                "--output",
                str(output),
                "--state-file",
                str(state_file),
            ]
            with mock.patch.object(
                image_module,
                "_direct_generation_result",
                side_effect=AssertionError("must not request"),
            ), mock.patch.object(image_module.sys, "argv", argv):
                exit_code = image_module.main()
            self.assertEqual(exit_code, 0)
            entry = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(entry["status"], "skipped")
            self.assertEqual(entry["prompt_sha256"], image_module._sha256_bytes(b"prompt"))


if __name__ == "__main__":
    unittest.main()

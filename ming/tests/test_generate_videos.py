from __future__ import annotations

import io
import json
import tempfile
import urllib.error
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from scripts import generate_videos as video_module


def jpeg_bytes(size: tuple[int, int] = (768, 432)) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", size, "#38536f").save(output, format="JPEG", quality=90)
    return output.getvalue()


class GenerateVideoTests(unittest.TestCase):
    def test_prompt_at_model_limit_is_accepted(self) -> None:
        video_module.validate_video_request("x" * 500, 5, "1920x1080")

    def test_prompt_over_model_limit_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "500-character"):
            video_module.validate_video_request("x" * 501, 5, "1920x1080")

    def test_unsupported_duration_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "Unsupported duration"):
            video_module.validate_video_request("prompt", 7, "1920x1080")

    def test_unsupported_size_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "Unsupported size"):
            video_module.validate_video_request("prompt", 5, "1024x768")

    def test_reference_image_is_downscaled_and_encoded_below_cap(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "reference.png"
            Image.new("RGB", (2400, 1350), "#8c4a31").save(path)
            data_url, metadata = video_module.prepare_reference_data_url(path)
        self.assertTrue(data_url.startswith("data:image/"))
        self.assertLessEqual(metadata["bytes"], video_module.MAX_REFERENCE_DATA_URL_BYTES)
        self.assertLessEqual(max(metadata["width"], metadata["height"]), 1536)

    def test_browser_user_agent_uses_installed_major_version(self) -> None:
        user_agent = video_module.browser_user_agent("157.0.8103.79")
        self.assertIn("Chrome/157.0.0.0", user_agent)
        self.assertNotIn("Chrome/158", user_agent)

    def test_batch_polling_defaults_to_low_frequency(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with mock.patch.object(video_module, "run_batch", return_value=[]) as run:
                with mock.patch.object(
                    video_module.sys,
                    "argv",
                    [
                        "generate_videos.py",
                        "--manifest",
                        str(root / "video.csv"),
                        "--output-dir",
                        str(root / "clips"),
                    ],
                ):
                    self.assertEqual(video_module.main(), 0)
            self.assertEqual(run.call_args.kwargs["poll_interval"], 60.0)

    def test_reference_image_cap_failure_is_explicit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "reference.png"
            path.write_bytes(jpeg_bytes((1200, 675)))
            with self.assertRaisesRegex(video_module.VideoGenerationError, "8 MB"):
                video_module.prepare_reference_data_url(path, max_data_url_bytes=128)

    def test_manifest_rejects_invalid_duration_before_submission(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference.jpg"
            reference.write_bytes(jpeg_bytes())
            manifest = root / "video.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                f"shot,test prompt,7,1920x1080,{reference}\n",
                encoding="utf-8-sig",
            )
            with self.assertRaisesRegex(ValueError, "Unsupported duration"):
                video_module.load_tasks(manifest, root / "clips")

    def test_unauthorized_response_is_retryable(self) -> None:
        error = urllib.error.HTTPError(
            "https://example.invalid", 401, "Unauthorized", {}, io.BytesIO(b'{"error":"login"}')
        )
        with mock.patch.object(video_module, "_session_cookie", return_value="x"), mock.patch.object(
            video_module.urllib.request, "urlopen", side_effect=error
        ):
            with self.assertRaises(video_module.VideoGenerationError) as raised:
                video_module._request_json(
                    "https://example.invalid",
                    method="GET",
                    payload=None,
                    timeout=1,
                )
        self.assertTrue(raised.exception.retryable)

    def test_submit_response_extracts_job_id(self) -> None:
        job_id = video_module.job_id_from_response({"id": "abc123"})
        self.assertEqual(job_id, "abc123")

    def test_completed_job_builds_public_urls(self) -> None:
        result = video_module.output_urls(
            {"status": "done", "video": "/video/vid/abc123.mp4", "poster": "/video/poster/abc123.jpg"}
        )
        self.assertEqual(result["video"], "https://ai01.teleapi.top/video/vid/abc123.mp4")
        self.assertEqual(result["poster"], "https://ai01.teleapi.top/video/poster/abc123.jpg")

    def test_incomplete_job_has_no_output_urls(self) -> None:
        self.assertEqual(video_module.output_urls({"status": "generating"}), {})

    def test_dry_run_never_requires_cookie(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference.jpg"
            reference.write_bytes(jpeg_bytes())
            manifest = root / "video.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                f"shot,test prompt,5,1920x1080,{reference}\n",
                encoding="utf-8-sig",
            )
            with mock.patch.object(
                video_module, "session_cookie", side_effect=AssertionError("cookie read")
            ):
                report = video_module.run_batch(
                    manifest, root / "clips", dry_run=True, state_file=root / "state.json"
                )
            self.assertEqual(report[0]["status"], "planned")
            self.assertFalse((root / "clips").exists())

    def test_state_file_is_valid_json_after_update(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state_file = Path(directory) / "state.json"
            video_module.write_state(state_file, {"shot": {"job_id": "abc"}})
            self.assertEqual(json.loads(state_file.read_text(encoding="utf-8"))["shot"]["job_id"], "abc")

    def test_state_replace_retries_windows_sharing_violation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state_file = Path(directory) / "state.json"
            real_replace = video_module.os.replace
            replace_calls = 0

            def flaky_replace(source, target):
                nonlocal replace_calls
                replace_calls += 1
                if replace_calls == 1:
                    raise PermissionError("sharing violation")
                return real_replace(source, target)

            with mock.patch.object(
                video_module.os,
                "replace",
                side_effect=flaky_replace,
            ) as replace, mock.patch.object(video_module.time, "sleep"):
                video_module.write_state(state_file, {"shot": {"job_id": "abc"}})
            self.assertEqual(replace.call_count, 2)
            self.assertEqual(json.loads(state_file.read_text(encoding="utf-8"))["shot"]["job_id"], "abc")

    def test_preflight_reports_each_unique_reference_once(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first.jpg"
            second = root / "second.jpg"
            first.write_bytes(jpeg_bytes())
            second.write_bytes(jpeg_bytes((800, 450)))
            tasks = [
                video_module.VideoTask("shot_01", "prompt", 5, "1920x1080", first, root / "a.mp4"),
                video_module.VideoTask("shot_02", "prompt", 10, "1920x1080", first, root / "b.mp4"),
                video_module.VideoTask("shot_03", "prompt", 5, "1920x1080", second, root / "c.mp4"),
            ]
            report = video_module.preflight_tasks(tasks)
            self.assertEqual(report["tasks"], 3)
            self.assertEqual(report["unique_references"], 2)
            self.assertTrue(all(item["bytes"] > 0 for item in report["references"]))

    def test_preflight_manifest_persists_report_without_cookie(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference.jpg"
            reference.write_bytes(jpeg_bytes())
            manifest = root / "video.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                f"shot_01,test prompt,5,1920x1080,{reference}\n"
                f"shot_02,test prompt,10,1920x1080,{reference}\n",
                encoding="utf-8-sig",
            )
            report_path = root / "clips" / "_preflight_report.json"
            with mock.patch.object(
                video_module, "_session_cookie", side_effect=AssertionError("must not read cookie")
            ):
                report = video_module.preflight_manifest(
                    manifest, root / "clips", report_path=report_path
                )
            self.assertEqual(report["tasks"], 2)
            self.assertEqual(report["unique_references"], 1)
            persisted = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(persisted["manifest"], str(manifest))

    def test_run_batch_rejects_missing_reference_before_any_submit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference.jpg"
            reference.write_bytes(jpeg_bytes())
            missing = root / "missing.jpg"
            manifest = root / "video.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                f"shot_01,test prompt,5,1920x1080,{reference}\n"
                f"shot_02,test prompt,5,1920x1080,{missing}\n",
                encoding="utf-8-sig",
            )
            with mock.patch.object(
                video_module, "_submit_one", side_effect=AssertionError("must preflight all refs")
            ), mock.patch.object(
                video_module, "_session_cookie", side_effect=AssertionError("must not read cookie")
            ):
                with self.assertRaisesRegex(video_module.VideoGenerationError, "missing"):
                    video_module.run_batch(manifest, root / "clips")

    def test_poster_download_failure_does_not_block_completed_video(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference.jpg"
            reference.write_bytes(jpeg_bytes())
            manifest = root / "video.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                f"shot_01,test prompt,5,1920x1080,{reference}\n",
                encoding="utf-8-sig",
            )
            output_dir = root / "clips"
            state_file = output_dir / "_video_state.json"
            video_module.write_state(
                state_file,
                {"shot_01": {"task": "shot_01", "job_id": "job-1", "status": "queued"}},
            )

            def fake_download(url, output, **kwargs):
                if url.endswith(".jpg"):
                    raise video_module.VideoGenerationError("poster timeout", retryable=True)
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_bytes(b"video" * 1024)
                return output

            with mock.patch.object(
                video_module,
                "get_job",
                return_value={
                    "status": "done",
                    "video": "/video/vid/job-1.mp4",
                    "poster": "/video/poster/job-1.jpg",
                },
            ), mock.patch.object(video_module, "_download", side_effect=fake_download):
                report = video_module.run_batch(
                    manifest,
                    output_dir,
                    poll_interval=0,
                )

            self.assertEqual(report[0]["status"], "done")
            self.assertEqual(report[0]["downloaded_bytes"], 5120)
            self.assertEqual(report[0]["poster_error"], "poster timeout")

    def test_video_download_transient_failure_is_retried(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference.jpg"
            reference.write_bytes(jpeg_bytes())
            manifest = root / "video.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                f"shot_01,test prompt,5,1920x1080,{reference}\n",
                encoding="utf-8-sig",
            )
            output_dir = root / "clips"
            state_file = output_dir / "_video_state.json"
            video_module.write_state(
                state_file,
                {"shot_01": {"task": "shot_01", "job_id": "job-1", "status": "queued"}},
            )
            video_attempts = 0

            def fake_download(url, output, **kwargs):
                nonlocal video_attempts
                if url.endswith(".mp4"):
                    video_attempts += 1
                    if video_attempts == 1:
                        raise video_module.VideoGenerationError(
                            "temporary download failure",
                            retryable=True,
                        )
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_bytes(b"media" * 1024)
                return output

            with mock.patch.object(
                video_module,
                "get_job",
                return_value={
                    "status": "done",
                    "video": "/video/vid/job-1.mp4",
                    "poster": "/video/poster/job-1.jpg",
                },
            ), mock.patch.object(
                video_module, "_download", side_effect=fake_download
            ), mock.patch.object(video_module.time, "sleep"):
                report = video_module.run_batch(
                    manifest,
                    output_dir,
                    poll_interval=0,
                )

            self.assertEqual(report[0]["status"], "done")
            self.assertEqual(video_attempts, 2)

    def test_run_batch_respects_upstream_concurrency_limit(self) -> None:

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference.jpg"
            reference.write_bytes(jpeg_bytes())
            manifest = root / "video.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                f"shot_01,test prompt,5,1920x1080,{reference}\n"
                f"shot_02,test prompt,5,1920x1080,{reference}\n"
                f"shot_03,test prompt,5,1920x1080,{reference}\n",
                encoding="utf-8-sig",
            )
            submitted: list[str] = []
            concurrency_violations: list[str] = []

            def fake_submit(task, state, state_path, timeout):
                active = sum(
                    bool(entry.get("job_id"))
                    and entry.get("status") not in video_module.TERMINAL_STATUSES
                    for entry in state.values()
                )
                if active >= 2:
                    concurrency_violations.append(task.name)
                entry = {
                    "task": task.name,
                    "job_id": f"job-{task.name}",
                    "status": "queued",
                }
                state[task.name] = entry
                video_module.write_state(state_path, state)
                submitted.append(task.name)
                return entry

            with mock.patch.object(video_module, "_submit_one", side_effect=fake_submit), mock.patch.object(
                video_module,
                "get_job",
                return_value={"status": "failed", "error": "test"},
            ), mock.patch.object(video_module.time, "sleep"):
                report = video_module.run_batch(
                    manifest,
                    root / "clips",
                    poll_interval=0,
                    max_concurrent=2,
                )

            self.assertEqual(submitted, ["shot_01", "shot_02", "shot_03"])
            self.assertEqual(concurrency_violations, [])
            self.assertEqual([item["status"] for item in report], ["failed", "failed", "failed"])


if __name__ == "__main__":
    unittest.main()

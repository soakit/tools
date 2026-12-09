from __future__ import annotations

import contextlib
import io
import json
import tempfile
import urllib.error
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from PIL import Image

from scripts import generate_videos as video_module
from scripts.teleapi_credentials import CredentialError


def jpeg_bytes(size: tuple[int, int] = (768, 432)) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", size, "#38536f").save(output, format="JPEG", quality=90)
    return output.getvalue()


def approved_scene(path: Path) -> dict[str, object]:
    return {
        "scene_id": path.stem,
        "name": path.stem,
        "path": str(path),
        "sha256": video_module._sha256(path.read_bytes()),
        "keyframe_sha256": video_module._sha256(path.read_bytes()),
        "status": "approved",
        "approval_source": "automatic",
        "base_image": str(path),
        "base_sha256": "a" * 64,
        "plan": str(path),
        "plan_sha256": "b" * 64,
        "asset_hashes": {
            "zeng_xian": {
                "cache_key": "c" * 64,
                "asset_sha256": "d" * 64,
                "cutout_sha256": "d" * 64,
                "matte_sha256": "e" * 64,
                "raw_sha256": "f" * 64,
            }
        },
        "composite_report": str(path),
        "composite_report_sha256": "f" * 64,
    }


def approved_document(scenes: list[dict[str, object]]) -> dict[str, object]:
    return {
        "schema_version": 2,
        "identity_manifest_sha256": "a" * 64,
        "composite_manifest_sha256": "b" * 64,
        "scenes": scenes,
    }


def write_video_manifest(root: Path, names: list[str]) -> Path:
    reference = root / "reference.jpg"
    reference.write_bytes(jpeg_bytes())
    manifest = root / "video.csv"
    rows = ["name,prompt,duration,size,ref_image"]
    rows.extend(
        f"{name},prompt,5,1920x1080,{reference}"
        for name in names
    )
    manifest.write_text("\n".join(rows) + "\n", encoding="utf-8-sig")
    return manifest


class GenerateVideoTests(unittest.TestCase):
    def test_resume_never_mixes_provider_state(self) -> None:
        entry = {
            "task": "shot",
            "provider": "teleapi",
            "job_id": "old-job",
            "status": "queued",
            "prompt_sha256": "a" * 64,
            "reference_sha256": "b" * 64,
            "duration": 5,
            "size": "1920x1080",
        }
        with self.assertRaisesRegex(
            video_module.VideoGenerationError,
            "provider changed",
        ):
            video_module._validate_existing_task_identity(
                video_module.VideoTask(
                    "shot",
                    "prompt",
                    5,
                    "1920x1080",
                    Path("reference.png"),
                    Path("out.mp4"),
                ),
                entry,
                {
                    "provider": "muse2api",
                    "prompt_sha256": "a" * 64,
                    "reference_sha256": "b" * 64,
                    "approved_keyframe_sha256": "",
                    "duration": 5,
                    "size": "1920x1080",
                },
            )

    def test_muse_provider_defaults_to_one_concurrent_job(self) -> None:
        args = video_module._parse_args([])
        self.assertEqual(args.provider, "new-api-muse")
        self.assertEqual(args.max_concurrent, 1)

    def test_teleapi_concurrency_above_two_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "at most two"):
            video_module.validate_provider_concurrency("teleapi", 3)
        video_module.validate_provider_concurrency("teleapi", 2)

    def test_freeshengtu_muse_is_default_provider(self) -> None:
        self.assertEqual(video_module.DEFAULT_VIDEO_PROVIDER, "new-api-muse")

    def test_muse_submit_uses_first_frame_data_url(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "scene.png"
            Image.new("RGB", (1920, 1080), "gray").save(reference)
            task = video_module.VideoTask(
                "shot",
                "prompt",
                5,
                "1920x1080",
                reference,
                root / "out.mp4",
            )
            with mock.patch.object(
                video_module,
                "_muse2api_request_json",
                return_value={"id": "task-1", "status": "queued"},
            ) as request:
                job_id, metadata = video_module.submit_task(
                    task,
                    provider="muse2api",
                )

        payload = request.call_args.kwargs["payload"]
        self.assertEqual(job_id, "task-1")
        self.assertEqual(payload["model"], "muse-video")
        self.assertEqual(payload["duration"], 5)
        self.assertEqual(payload["size"], "16:9")
        self.assertTrue(
            payload["image_url"].startswith("data:" + "image/")
        )
        self.assertNotIn(payload["image_url"], json.dumps(metadata))

    def test_preflight_reports_duplicate_request_groups(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "scene.png"
            Image.new("RGB", (1920, 1080), "gray").save(reference)
            tasks = [
                video_module.VideoTask(
                    name,
                    "same prompt",
                    5,
                    "1920x1080",
                    reference,
                    root / f"{name}.mp4",
                )
                for name in ("shot_01", "shot_02")
            ]

            report = video_module.preflight_tasks(tasks)

            self.assertEqual(
                report["duplicate_request_groups"],
                [
                    {
                        "shots": ["shot_01", "shot_02"],
                        "prompt_sha256": video_module._sha256(
                            b"same prompt"
                        ),
                        "reference_sha256": video_module._sha256(
                            reference.read_bytes()
                        ),
                        "duration": 5,
                        "size": "1920x1080",
                    }
                ],
            )

    def test_muse_completed_job_extracts_media_url(self) -> None:
        urls = video_module.output_urls(
            {
                "status": "completed",
                "result": {
                    "url": "http://127.0.0.1:18610/v1/media/video.mp4"
                },
            },
            provider="muse2api",
        )
        self.assertEqual(
            urls["video"],
            "http://127.0.0.1:18610/v1/media/video.mp4",
        )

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

    def test_video_cookie_comes_from_dpapi_not_environment(self) -> None:
        with mock.patch.dict(
            video_module.os.environ,
            {"TELEAPI_VIDEO_SESSION": "must-not-use"},
            clear=True,
        ), mock.patch.object(
            video_module,
            "load_video_session",
            return_value="dpapi-cookie",
        ) as load:
            self.assertEqual(video_module.session_cookie(), "dpapi-cookie")
        load.assert_called_once_with()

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
            "https://example.invalid",
            401,
            "Unauthorized",
            {},
            io.BytesIO(b'{"error":"login"}'),
        )
        try:
            with mock.patch.object(
                video_module, "_session_cookie", return_value="x"
            ), mock.patch.object(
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
        finally:
            error.close()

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

            def fake_submit(task, state, state_path, timeout, **_kwargs):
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


class VideoIdentityGateTests(unittest.TestCase):
    def test_video_cookie_never_reads_env_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".env.video.local").write_text(
                "TELEAPI_VIDEO_SESSION=must-not-load\n",
                encoding="utf-8",
            )
            with contextlib.chdir(root), mock.patch.dict(
                video_module.os.environ, {}, clear=True
            ), mock.patch.object(
                video_module,
                "load_video_session",
                side_effect=CredentialError(
                    "credential metadata has no video_file"
                ),
            ):
                with self.assertRaisesRegex(
                    video_module.VideoGenerationError,
                    "video_file",
                ):
                    video_module.session_cookie()

    def test_new_video_submissions_are_at_least_15_seconds_apart(self) -> None:
        with mock.patch.object(
            video_module.time,
            "monotonic",
            side_effect=[101.0, 101.0],
        ), mock.patch.object(video_module.time, "sleep") as sleep:
            video_module._respect_submit_interval(90.0, 15.0)
        sleep.assert_called_once_with(4.0)

    def test_changed_reference_hash_does_not_reuse_existing_job(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old_ref = root / "old.jpg"
            new_ref = root / "new.jpg"
            old_ref.write_bytes(jpeg_bytes((768, 432)))
            new_ref.write_bytes(jpeg_bytes((800, 450)))
            task = video_module.VideoTask(
                "609_s060",
                "prompt",
                5,
                "1920x1080",
                new_ref,
                root / "out.mp4",
                approved_keyframe_sha256="a" * 64,
            )
            state = {
                "609_s060": {
                    "job_id": "old-job",
                    "status": "queued",
                    "prompt_sha256": video_module._sha256(task.prompt.encode()),
                    "reference_sha256": video_module._sha256(old_ref.read_bytes()),
                    "approved_keyframe_sha256": "b" * 64,
                    "duration": 5,
                    "size": "1920x1080",
                }
            }
            with mock.patch.object(video_module, "submit_task") as submit:
                with self.assertRaisesRegex(
                    video_module.VideoGenerationError,
                    "reference changed",
                ):
                    video_module._submit_one(task, state, root / "state.json", 1)
            submit.assert_not_called()

    def test_unapproved_reference_fails_before_any_submit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "keyframe.png"
            reference.write_bytes(jpeg_bytes())
            manifest = root / "video_C_v2.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                "609_s060,prompt,5,1920x1080,keyframe.png\n",
                encoding="utf-8-sig",
            )
            approved = root / "approved_keyframes.json"
            approved.write_text(
                json.dumps(approved_document([])),
                encoding="utf-8",
            )
            with mock.patch.object(
                video_module,
                "_submit_one",
                side_effect=AssertionError("must not submit"),
            ):
                with self.assertRaisesRegex(
                    video_module.VideoGenerationError,
                    "not approved",
                ):
                    video_module.run_batch(
                        manifest,
                        root / "clips",
                        approved_keyframes=approved,
                    )

    def test_one_unapproved_reference_prevents_all_submissions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            approved_reference = root / "approved.png"
            unapproved_reference = root / "unapproved.png"
            approved_reference.write_bytes(jpeg_bytes())
            unapproved_reference.write_bytes(jpeg_bytes((800, 450)))
            manifest = root / "video_C_v2.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                "609_s059,prompt,5,1920x1080,approved.png\n"
                "609_s060,prompt,5,1920x1080,unapproved.png\n",
                encoding="utf-8-sig",
            )
            approved = root / "approved_keyframes.json"
            approved.write_text(
                json.dumps(
                    approved_document([approved_scene(approved_reference)])
                ),
                encoding="utf-8",
            )
            with mock.patch.object(video_module, "_submit_one") as submit:
                with self.assertRaisesRegex(
                    video_module.VideoGenerationError,
                    "zero submissions",
                ):
                    video_module.run_batch(
                        manifest,
                        root / "clips",
                        approved_keyframes=approved,
                    )
            submit.assert_not_called()

    def test_video_c_v2_rejects_schema_v1_approved_keyframes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "scene.png"
            reference.write_bytes(jpeg_bytes())
            manifest = root / "video_C_v2.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                "609_s060,prompt,5,1920x1080,scene.png\n",
                encoding="utf-8-sig",
            )
            approved = root / "approved_keyframes.json"
            approved.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "scenes": [approved_scene(reference)],
                    }
                ),
                encoding="utf-8",
            )
            with mock.patch.object(video_module, "_submit_one") as submit:
                with self.assertRaisesRegex(
                    video_module.VideoGenerationError,
                    "schema_version 2",
                ):
                    video_module.run_batch(
                        manifest,
                        root / "clips",
                        approved_keyframes=approved,
                    )
            submit.assert_not_called()

    def test_video_gate_rejects_missing_composite_scene_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "scene.png"
            reference.write_bytes(jpeg_bytes())
            manifest = root / "video_C_v2.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                "609_s060,prompt,5,1920x1080,scene.png\n",
                encoding="utf-8-sig",
            )
            scene = approved_scene(reference)
            scene.pop("asset_hashes")
            approved = root / "approved_keyframes.json"
            approved.write_text(
                json.dumps(approved_document([scene])),
                encoding="utf-8",
            )
            with mock.patch.object(video_module, "_submit_one") as submit:
                with self.assertRaisesRegex(
                    video_module.VideoGenerationError,
                    "asset_hashes",
                ):
                    video_module.run_batch(
                        manifest,
                        root / "clips",
                        approved_keyframes=approved,
                    )
            submit.assert_not_called()

    def test_video_gate_rejects_legacy_or_partial_asset_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "scene.png"
            reference.write_bytes(jpeg_bytes())
            manifest = root / "video_C_v2.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                "609_s060,prompt,5,1920x1080,scene.png\n",
                encoding="utf-8-sig",
            )
            approved = root / "approved_keyframes.json"
            complete = {
                "cache_key": "c" * 64,
                "asset_sha256": "d" * 64,
                "cutout_sha256": "d" * 64,
                "matte_sha256": "e" * 64,
                "raw_sha256": "f" * 64,
            }
            cases = (
                ("legacy string", "c" * 64, "must be an object"),
                ("empty asset mapping", {}, "nonempty"),
                (
                    "missing cutout_sha256",
                    {
                        key: value
                        for key, value in complete.items()
                        if key != "cutout_sha256"
                    },
                    "cutout_sha256",
                ),
                (
                    "missing raw_sha256",
                    {
                        key: value
                        for key, value in complete.items()
                        if key != "raw_sha256"
                    },
                    "raw_sha256",
                ),
                (
                    "uppercase hash",
                    {
                        **complete,
                        "matte_sha256": "E" * 64,
                    },
                    "lowercase",
                ),
                (
                    "unexpected field",
                    {
                        **complete,
                        "unexpected_sha256": "a" * 64,
                    },
                    "unexpected_sha256",
                ),
            )
            with mock.patch.object(video_module, "_submit_one") as submit:
                for label, evidence, message in cases:
                    with self.subTest(label=label):
                        scene = approved_scene(reference)
                        scene["asset_hashes"] = {"zeng_xian": evidence}
                        approved.write_text(
                            json.dumps(approved_document([scene])),
                            encoding="utf-8",
                        )
                        with self.assertRaisesRegex(
                            video_module.VideoGenerationError,
                            message,
                        ):
                            video_module.run_batch(
                                manifest,
                                root / "clips",
                                approved_keyframes=approved,
                            )
            submit.assert_not_called()

    def test_video_gate_accepts_complete_asset_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            reference = Path(directory) / "scene.png"
            reference.write_bytes(jpeg_bytes())
            approved_path = reference.parent / "approved_keyframes.json"
            scene = approved_scene(reference)
            approved_path.write_text(
                json.dumps(approved_document([scene])),
                encoding="utf-8",
            )

            approved = video_module._load_approved_keyframes(approved_path)

            self.assertEqual(
                approved["scenes"][0]["asset_hashes"],
                scene["asset_hashes"],
            )

    def test_queued_job_is_queried_instead_of_resubmitted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference.jpg"
            reference.write_bytes(jpeg_bytes())
            task = video_module.VideoTask(
                "609_s060",
                "prompt",
                5,
                "1920x1080",
                reference,
                root / "out.mp4",
                approved_keyframe_sha256="a" * 64,
            )
            state = {
                task.name: {
                    "task": task.name,
                    "job_id": "existing-job",
                    "status": "queued",
                    **video_module.video_task_identity(task),
                }
            }
            with mock.patch.object(video_module, "submit_task") as submit:
                entry = video_module._submit_one(
                    task,
                    state,
                    root / "state.json",
                    1,
                )
            self.assertEqual(entry["job_id"], "existing-job")
            submit.assert_not_called()

    def test_failed_task_retries_without_resubmitting_done_tasks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first_ref = root / "first.jpg"
            second_ref = root / "second.jpg"
            first_ref.write_bytes(jpeg_bytes())
            second_ref.write_bytes(jpeg_bytes((800, 450)))
            manifest = root / "video.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                "609_s059,prompt,5,1920x1080,first.jpg\n"
                "609_s060,prompt,5,1920x1080,second.jpg\n",
                encoding="utf-8-sig",
            )
            output_dir = root / "clips"
            tasks = video_module.load_tasks(manifest, output_dir)
            state_file = output_dir / "_video_state.json"
            video_module.write_state(
                state_file,
                {
                    tasks[0].name: {
                        "task": tasks[0].name,
                        "job_id": "done-job",
                        "status": "done",
                        **video_module.video_task_identity(tasks[0]),
                    },
                    tasks[1].name: {
                        "task": tasks[1].name,
                        "job_id": "failed-job",
                        "status": "failed",
                        **video_module.video_task_identity(tasks[1]),
                    },
                },
            )
            with mock.patch.object(
                video_module,
                "submit_task",
                return_value=("retry-job", {}),
            ) as submit:
                report = video_module.run_batch(
                    manifest,
                    output_dir,
                    poll=False,
                )
            submit.assert_called_once()
            self.assertEqual(submit.call_args.args[0].name, tasks[1].name)
            self.assertEqual(report[0]["job_id"], "done-job")
            self.assertEqual(report[1]["job_id"], "retry-job")

    def test_v2_state_without_identity_is_not_reused(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference.jpg"
            reference.write_bytes(jpeg_bytes())
            task = video_module.VideoTask(
                "609_s060",
                "prompt",
                5,
                "1920x1080",
                reference,
                root / "out.mp4",
                approved_keyframe_sha256="a" * 64,
            )
            state = {
                task.name: {
                    "task": task.name,
                    "job_id": "legacy-job",
                    "status": "queued",
                }
            }
            with mock.patch.object(video_module, "submit_task") as submit:
                with self.assertRaisesRegex(
                    video_module.VideoGenerationError,
                    "task identity changed",
                ):
                    video_module._submit_one(
                        task,
                        state,
                        root / "state.json",
                        1,
                    )
            submit.assert_not_called()

    def test_submit_intent_without_job_is_not_resubmitted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference.jpg"
            reference.write_bytes(jpeg_bytes())
            task = video_module.VideoTask(
                "609_s060",
                "prompt",
                5,
                "1920x1080",
                reference,
                root / "out.mp4",
                approved_keyframe_sha256="a" * 64,
            )
            state = {
                task.name: {
                    "task": task.name,
                    "status": "submitting",
                    "submit_intent_at": "2026-11-29T20:00:00+00:00",
                    **video_module.video_task_identity(task),
                }
            }
            with mock.patch.object(video_module, "submit_task") as submit:
                entry = video_module._submit_one(
                    task,
                    state,
                    root / "state.json",
                    1,
                )
            self.assertEqual(entry["status"], "submission_unknown")
            submit.assert_not_called()
            persisted = json.loads(
                (root / "state.json").read_text(encoding="utf-8")
            )
            self.assertEqual(
                persisted[task.name]["status"],
                "submission_unknown",
            )

    def test_definitive_http_429_rejection_can_be_retried(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference.jpg"
            reference.write_bytes(jpeg_bytes())
            task = video_module.VideoTask(
                "609_s002",
                "prompt",
                5,
                "1920x1080",
                reference,
                root / "out.mp4",
                approved_keyframe_sha256="a" * 64,
            )
            state: dict[str, object] = {}
            with mock.patch.object(
                video_module,
                "submit_task",
                side_effect=video_module.VideoGenerationError(
                    "HTTP 429: too many active jobs",
                    retryable=True,
                ),
            ):
                with self.assertRaisesRegex(
                    video_module.VideoGenerationError,
                    "HTTP 429",
                ):
                    video_module._submit_one(
                        task,
                        state,
                        root / "state.json",
                        1,
                    )
            entry = state[task.name]
            self.assertEqual(entry["status"], "failed")
            self.assertNotIn("submit_intent_at", entry)

    def test_session_check_returns_no_identity_fields(self) -> None:
        response_body = json.dumps(
            {
                "id": "user-id",
                "email": "private@example.invalid",
                "name": "Private User",
            }
        ).encode()

        class Response:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return response_body

        with mock.patch.dict(
            video_module.os.environ,
            {"TELEAPI_VIDEO_SESSION": "temporary-test-cookie"},
            clear=True,
        ), mock.patch.object(
            video_module,
            "browser_user_agent",
            return_value="test-agent",
        ), mock.patch.object(
            video_module.urllib.request,
            "urlopen",
            return_value=Response(),
        ):
            result = video_module.verify_session(timeout=1)

        self.assertTrue(result["logged_in"])
        self.assertEqual(result["http_status"], 200)
        self.assertEqual(
            set(result),
            {"logged_in", "http_status", "checked_at"},
        )
        self.assertNotIn("private@example.invalid", json.dumps(result))
        self.assertNotIn("user-id", json.dumps(result))

    def test_check_session_cli_does_not_require_manifest_or_output_dir(self) -> None:
        with mock.patch.object(
            video_module.sys,
            "argv",
            ["generate_videos.py", "--check-session"],
        ), mock.patch.object(
            video_module,
            "verify_session",
            return_value={
                "logged_in": True,
                "http_status": 200,
                "checked_at": "2026-11-29T20:00:00+00:00",
            },
        ):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(video_module.main(), 0)
        self.assertTrue(json.loads(output.getvalue())["logged_in"])

    def test_v2_cli_requires_approved_keyframes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with mock.patch.object(
                video_module.sys,
                "argv",
                [
                    "generate_videos.py",
                    "--manifest",
                    str(root / "video_C_v2.csv"),
                    "--output-dir",
                    str(root / "clips"),
                    "--dry-run",
                ],
            ):
                error = io.StringIO()
                with redirect_stderr(error):
                    self.assertEqual(video_module.main(), 1)
        self.assertIn("approved-keyframes", error.getvalue())

    def test_v4_cli_requires_approved_keyframes(self) -> None:
        for version in ("A", "B", "C"):
            with self.subTest(version=version):
                with tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    with mock.patch.object(
                        video_module.sys,
                        "argv",
                        [
                            "generate_videos.py",
                            "--manifest",
                            str(root / f"video_{version}_v4.csv"),
                            "--output-dir",
                            str(root / "clips"),
                            "--dry-run",
                        ],
                    ):
                        error = io.StringIO()
                        with redirect_stderr(error):
                            self.assertEqual(video_module.main(), 1)
                self.assertIn("approved-keyframes", error.getvalue())

    def test_v2_run_batch_requires_approved_keyframes_before_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "video_C_v2.csv"
            with self.assertRaisesRegex(
                video_module.VideoGenerationError,
                "approved keyframes",
            ):
                video_module.run_batch(
                    manifest,
                    root / "clips",
                    dry_run=True,
                )

    def test_cli_treats_invalid_or_identity_rejected_job_as_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "video.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n",
                encoding="utf-8-sig",
            )
            for status in ("invalid", "identity_rejected"):
                with self.subTest(status=status):
                    with mock.patch.object(
                        video_module.sys,
                        "argv",
                        [
                            "generate_videos.py",
                            "--manifest",
                            str(manifest),
                            "--output-dir",
                            str(root / "clips"),
                        ],
                    ), mock.patch.object(
                        video_module,
                        "run_batch",
                        return_value=[{"status": status}],
                    ):
                        output = io.StringIO()
                        with redirect_stdout(output):
                            self.assertEqual(video_module.main(), 2)

    def test_poll_failure_does_not_retain_sensitive_progress_note(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference.jpg"
            reference.write_bytes(jpeg_bytes())
            manifest = root / "video.csv"
            manifest.write_text(
                "name,prompt,duration,size,ref_image\n"
                "609_s060,prompt,5,1920x1080,reference.jpg\n",
                encoding="utf-8-sig",
            )
            output_dir = root / "clips"
            task = video_module.load_tasks(manifest, output_dir)[0]
            state_file = output_dir / "_video_state.json"
            video_module.write_state(
                state_file,
                {
                    task.name: {
                        "task": task.name,
                        "job_id": "existing-job",
                        "status": "queued",
                        **video_module.video_task_identity(task),
                    }
                },
            )
            sensitive = (
                'Cookie: video_session=secret-cookie ref_image: [image omitted] '
                'ref_b64="BBBB" ' + "Q" * 512
            )
            with mock.patch.object(
                video_module,
                "get_job",
                side_effect=[
                    {
                        "status": "generating",
                        "progress": 25,
                        "progress_note": sensitive,
                    },
                    video_module.VideoGenerationError(
                        "poll stopped",
                        retryable=False,
                    ),
                ],
            ), mock.patch.object(video_module.time, "sleep"):
                video_module.run_batch(
                    manifest,
                    output_dir,
                    poll_interval=0,
                )
            persisted = state_file.read_text(encoding="utf-8")
        self.assertNotIn("secret-cookie", persisted)
        self.assertNotIn("[image omitted]", persisted)
        self.assertNotIn("BBBB", persisted)
        self.assertNotIn("Q" * 512, persisted)

    def test_request_diagnostics_remove_auth_and_image_payloads(self) -> None:
        sensitive = (
            'Cookie: video_session=secret-cookie Authorization: Bearer token '
            'ref_image: data:image/jpeg;base64,AAAA ref_b64="BBBB" '
            + "Q" * 512
        )
        diagnostic = video_module._redact_diagnostic(sensitive)
        self.assertNotIn("secret-cookie", diagnostic)
        self.assertNotIn("Bearer token", diagnostic)
        self.assertNotIn("data:image/jpeg;base64,AAAA", diagnostic)
        self.assertNotIn("BBBB", diagnostic)
        self.assertNotIn("Q" * 512, diagnostic)
        plain_cookie = video_module._redact_diagnostic(
            "video_session=plain-secret-cookie"
        )
        self.assertNotIn("plain-secret-cookie", plain_cookie)


class VideoIdentityRetryTests(unittest.TestCase):
    def test_video_swap_rejects_clip_and_retry_is_per_task(self) -> None:
        retry_entry = {
            "task": "609_s060",
            "job_id": "old-job",
            "status": "identity_checking",
            "identity_retry_count": 0,
        }
        approved_entry = {
            "task": "609_s001",
            "job_id": "job-609_s001",
            "status": "done",
            "identity_retry_count": 0,
        }
        action = video_module.apply_identity_outcome(
            retry_entry,
            {"status": "rejected", "issues": ["role_swap"]},
            max_identity_retries=2,
        )
        self.assertEqual(action, "retry")
        self.assertEqual(retry_entry["status"], "identity_rejected")
        self.assertEqual(retry_entry["identity_retry_count"], 1)
        self.assertEqual(approved_entry["job_id"], "job-609_s001")
        self.assertEqual(approved_entry["status"], "done")

        action = video_module.apply_identity_outcome(
            retry_entry,
            {"status": "approved", "issues": []},
            max_identity_retries=2,
        )
        self.assertEqual(action, "done")
        self.assertEqual(retry_entry["status"], "done")

    def test_accepted_identity_with_issue_goes_to_manual_review(self) -> None:
        entry = {
            "task": "609_s060",
            "job_id": "old-job",
            "status": "identity_checking",
            "identity_retry_count": 0,
        }
        action = video_module.apply_identity_outcome(
            entry,
            {
                "status": "approved",
                "issues": ["uncertain_match"],
            },
            max_identity_retries=2,
        )
        self.assertEqual(action, "blocked")
        self.assertEqual(entry["status"], "identity_blocked")
        self.assertIn("manual review", entry["error"])
        self.assertEqual(entry["identity_retry_count"], 0)

    def test_review_required_is_held_for_manual_review_not_retried(
        self,
    ) -> None:
        entry = {
            "task": "609_s011",
            "job_id": "review-job",
            "status": "identity_checking",
            "identity_retry_count": 0,
        }

        action = video_module.apply_identity_outcome(
            entry,
            {
                "status": "review_required",
                "issues": ["keyframe_composition_drift"],
            },
            max_identity_retries=2,
        )

        self.assertEqual(action, "blocked")
        self.assertEqual(entry["status"], "identity_blocked")
        self.assertIn("manual review", entry["error"])
        self.assertEqual(entry["identity_retry_count"], 0)

    def test_default_identity_mapping_uses_approved_keyframe_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "approved-scene.png"
            reference.write_bytes(jpeg_bytes())
            digest = video_module._sha256(reference.read_bytes())
            task = video_module.VideoTask(
                "609_s001",
                "prompt",
                5,
                "1920x1080",
                reference,
                root / "clip.mp4",
                approved_keyframe_sha256=digest,
            )
            mapping = video_module._approved_scene_ids_for_tasks(
                [task],
                {
                    "scenes": [
                        {
                            "name": "01_朝堂对峙",
                            "scene_id": "01",
                            "path": str(reference),
                            "sha256": digest,
                        }
                    ]
                },
            )
        self.assertEqual(mapping, {"609_s001": "01"})

    def test_batch_retries_only_identity_rejected_task(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inline_image_header = "data:" + "image/png;base64,"
            manifest = write_video_manifest(
                root,
                ["609_s059", "609_s060"],
            )
            output_dir = root / "clips"
            tasks = video_module.load_tasks(manifest, output_dir)
            state_file = output_dir / "_video_state.json"
            video_module.write_state(
                state_file,
                {
                    tasks[0].name: {
                        "task": tasks[0].name,
                        "job_id": "done-job",
                        "status": "done",
                        **video_module.video_task_identity(tasks[0]),
                    },
                    tasks[1].name: {
                        "task": tasks[1].name,
                        "job_id": "old-job",
                        "status": "queued",
                        **video_module.video_task_identity(tasks[1]),
                    },
                },
            )
            outcomes = iter(
                [
                    {
                        "status": "rejected",
                        "issues": ["role_swap"],
                        "frame_base64": "A" * 512,
                    },
                    {
                        "status": "approved",
                        "issues": [],
                        "frame_data": inline_image_header + "B" * 300,
                    },
                ]
            )
            checking_statuses: list[str] = []

            def evaluate(task, _clip):
                persisted = json.loads(state_file.read_text(encoding="utf-8"))
                checking_statuses.append(persisted[task.name]["status"])
                return next(outcomes)

            def fake_download(_url, output, **_kwargs):
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_bytes(b"video" * 1024)
                return output

            with (
                mock.patch.object(
                    video_module,
                    "get_job",
                    return_value={
                        "status": "done",
                        "video": "/video/vid/finished.mp4",
                    },
                ),
                mock.patch.object(
                    video_module,
                    "_download",
                    side_effect=fake_download,
                ),
                mock.patch.object(
                    video_module,
                    "submit_task",
                    return_value=("retry-job", {}),
                ) as submit,
                mock.patch.object(video_module.time, "sleep"),
            ):
                report = video_module.run_batch(
                    manifest,
                    output_dir,
                    identity_evaluator=evaluate,
                    max_identity_retries=2,
                    min_submit_interval=0,
                    poll_interval=0,
                )

            persisted = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(
                [item["status"] for item in report],
                ["done", "done"],
            )
            self.assertEqual(checking_statuses, ["identity_checking"] * 2)
            submit.assert_called_once()
            self.assertEqual(submit.call_args.args[0].name, tasks[1].name)
            self.assertEqual(persisted[tasks[1].name]["job_id"], "retry-job")
            self.assertEqual(
                [
                    item["job_id"]
                    for item in persisted[tasks[1].name]["job_history"]
                ],
                ["old-job"],
            )
            serialized = state_file.read_text(encoding="utf-8")
            self.assertNotIn("A" * 512, serialized)
            self.assertNotIn("data:image/png;base64", serialized)

    def test_identity_retry_limit_blocks_task(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = write_video_manifest(root, ["609_s060"])
            output_dir = root / "clips"
            task = video_module.load_tasks(manifest, output_dir)[0]
            state_file = output_dir / "_video_state.json"
            video_module.write_state(
                state_file,
                {
                    task.name: {
                        "task": task.name,
                        "job_id": "old-job",
                        "status": "queued",
                        **video_module.video_task_identity(task),
                    }
                },
            )

            def fake_download(_url, output, **_kwargs):
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_bytes(b"video" * 1024)
                return output

            with (
                mock.patch.object(
                    video_module,
                    "get_job",
                    return_value={
                        "status": "done",
                        "video": "/video/vid/finished.mp4",
                    },
                ),
                mock.patch.object(
                    video_module,
                    "_download",
                    side_effect=fake_download,
                ),
                mock.patch.object(
                    video_module,
                    "submit_task",
                    side_effect=[
                        ("retry-one", {}),
                        ("retry-two", {}),
                    ],
                ) as submit,
                mock.patch.object(video_module.time, "sleep"),
            ):
                report = video_module.run_batch(
                    manifest,
                    output_dir,
                    identity_evaluator=lambda _task, _clip: {
                        "status": "rejected",
                        "issues": ["role_swap"],
                    },
                    max_identity_retries=2,
                    min_submit_interval=0,
                    poll_interval=0,
                )

            persisted = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(report[0]["status"], "identity_blocked")
            self.assertEqual(persisted[task.name]["identity_retry_count"], 3)
            self.assertTrue(persisted[task.name]["identity_retry_exhausted"])
            self.assertEqual(submit.call_count, 2)
            self.assertEqual(
                [
                    item["job_id"]
                    for item in persisted[task.name]["job_history"]
                ],
                ["old-job", "retry-one", "retry-two"],
            )

    def test_identity_evaluator_exception_blocks_without_resubmission(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = write_video_manifest(root, ["609_s060"])
            output_dir = root / "clips"
            task = video_module.load_tasks(manifest, output_dir)[0]
            state_file = output_dir / "_video_state.json"
            video_module.write_state(
                state_file,
                {
                    task.name: {
                        "task": task.name,
                        "job_id": "old-job",
                        "status": "queued",
                        **video_module.video_task_identity(task),
                    }
                },
            )

            def fake_download(_url, output, **_kwargs):
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_bytes(b"video" * 1024)
                return output

            sensitive = (
                "identity evaluator failed Cookie: video_session=secret-cookie "
                'ref_b64="' + "Q" * 512 + '" [image omitted]'
            )
            with (
                mock.patch.object(
                    video_module,
                    "get_job",
                    return_value={
                        "status": "done",
                        "video": "/video/vid/finished.mp4",
                    },
                ),
                mock.patch.object(
                    video_module,
                    "_download",
                    side_effect=fake_download,
                ),
                mock.patch.object(
                    video_module,
                    "submit_task",
                ) as submit,
                mock.patch.object(video_module.time, "sleep"),
            ):
                report = video_module.run_batch(
                    manifest,
                    output_dir,
                    identity_evaluator=mock.Mock(
                        side_effect=RuntimeError(sensitive)
                    ),
                    max_identity_retries=2,
                    min_submit_interval=0,
                    poll_interval=0,
                )

            persisted = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(report[0]["status"], "identity_blocked")
            self.assertTrue(persisted[task.name]["identity_retry_exhausted"])
            submit.assert_not_called()
            serialized = state_file.read_text(encoding="utf-8")
            self.assertNotIn("secret-cookie", serialized)
            self.assertNotIn("Q" * 512, serialized)
            self.assertNotIn("[image omitted]", serialized)


if __name__ == "__main__":
    unittest.main()

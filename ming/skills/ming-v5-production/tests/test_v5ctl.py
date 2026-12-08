from __future__ import annotations

import csv
import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from PIL import Image

import v5ctl as module
from v5ctl import (
    build_version_rows,
    load_profile,
    prepare_workspace,
    read_csv,
    summarize_shots,
    validate_approved_keyframes,
)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, document: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def make_fixture(root: Path, *, with_source: bool) -> tuple[Path, dict[str, object]]:
    episode = "610"
    source = root / "productions" / f"{episode}_quality_v4"
    output = root / "productions" / f"{episode}_quality_v5"
    source.mkdir(parents=True)
    keyframes = source / "keyframes"
    qa = keyframes / "qa"
    qa.mkdir(parents=True)
    scenes = []
    generation_scenes = []
    for index, name in enumerate(("01_start", "02_face"), 1):
        image = keyframes / f"{name}.png"
        Image.new("RGB", (32, 18), (index, 2, 3)).save(image)
        scenes.append(
            {
                "scene_id": f"{index:02d}",
                "name": name,
                "path": str(image),
                "sha256": sha256(image),
                "reference_sha256": "a" * 64,
                "prompt_sha256": "b" * 64,
                "status": "approved",
                "approval_source": "manual",
            }
        )
        generation_scenes.append(
            {
                "scene_id": f"{index:02d}",
                "path": str(image),
                "sha256": sha256(image),
                "reference_sha256": "a" * 64,
                "prompt_sha256": "b" * 64,
                "status": "approved",
            }
        )
    write_json(
        qa / "generation_manifest.json",
        {"schema_version": 1, "status": "complete", "scenes": generation_scenes},
    )
    write_json(
        qa / "approved_keyframes_v3.json",
        {
            "schema_version": 3,
            "approved_at": "2026-12-08T00:00:00+00:00",
            "identity_manifest_sha256": "c" * 64,
            "generation_manifest_sha256": sha256(qa / "generation_manifest.json"),
            "qa_implementation_sha256": "d" * 64,
            "scenes": scenes,
        },
    )
    rows = [
        {
            "shot": 1,
            "shot_id": f"{episode}_s001",
            "start_sec": "0",
            "end_sec": "2.5",
            "duration_sec": "2.5",
            "scene_id": "01",
            "scene_title": "开端",
            "asset": "keyframes/01_start.png",
            "segment_text": "第一句",
            "motion": "镜头缓推",
            "local_motion": "push",
            "video_prompt": "首帧锁定，镜头缓推",
            "duration_api": "5",
        },
        {
            "shot": 2,
            "shot_id": f"{episode}_s002",
            "start_sec": "2.5",
            "end_sec": "5",
            "duration_sec": "2.5",
            "scene_id": "01",
            "scene_title": "开端",
            "asset": "keyframes/01_start.png",
            "segment_text": "第二句",
            "motion": "人物抬眼",
            "local_motion": "still",
            "video_prompt": "人物抬眼",
            "duration_api": "5",
        },
        {
            "shot": 3,
            "shot_id": f"{episode}_s003",
            "start_sec": "5",
            "end_sec": "7",
            "duration_sec": "2",
            "scene_id": "02",
            "scene_title": "特写",
            "asset": "keyframes/02_face.png",
            "segment_text": "第三句",
            "motion": "镜头轻拉",
            "local_motion": "pull",
            "video_prompt": "镜头轻拉",
            "duration_api": "5",
        },
    ]
    write_csv(source / "shots.csv", rows)
    write_json(
        source / "scene_casts.json",
        {
            "schema_version": 1,
            "scenes": [
                {"scene_id": "01", "members": []},
                {"scene_id": "02", "members": []},
            ],
        },
    )
    if with_source:
        clips = source / "video_api" / "A_aligned"
        clips.mkdir(parents=True)
        state = {}
        for row in rows:
            clip = clips / f"{row['shot_id']}.mp4"
            clip.write_bytes((row["shot_id"] + "-clip").encode("utf-8") * 200)
            state[row["shot_id"]] = {
                "status": "done",
                "output": str(clip),
                "identity_qa": {"status": "approved", "issues": []},
            }
        write_json(clips / "_video_state.json", state)
    profile = {
        "schema_version": 1,
        "episode_id": episode,
        "episode_title": "测试集",
        "repo_root": str(root),
        "source_root": str(source) if with_source else "",
        "output_root": str(output),
        "shots_csv": str(source / "shots.csv"),
        "keyframes": {
            "approved_manifest": str(qa / "approved_keyframes_v3.json"),
            "generation_manifest": str(qa / "generation_manifest.json"),
            "reuse_mode": "copy",
        },
        "scene_casts": str(source / "scene_casts.json"),
        "videos": {
            "reuse_from_source": with_source,
            "source_clip_dir": str(source / "video_api" / "A_aligned"),
            "source_state_file": str(
                source / "video_api" / "A_aligned" / "_video_state.json"
            ),
            "reuse_mode": "copy",
            "provider": "new-api-muse",
            "base_url": "https://api.freeshengtu.com",
            "max_concurrent": 1,
            "poll_interval": 30,
            "min_submit_interval": 15,
        },
        "versions": {
            "A": {"api_shots": "all"},
            "B": {"api_shots": [f"{episode}_s001", f"{episode}_s003"]},
            "C": {"api_shots": []},
        },
        "assembly": {
            "audio": str(root / "episode.wav"),
            "subtitle": str(root / "episode.srt"),
            "fps": 30,
            "width": 1920,
            "height": 1080,
            "preset": "medium",
            "crf": 20,
        },
    }
    profile_path = root / "profile.json"
    write_json(profile_path, profile)
    return profile_path, profile


class V5CtlTests(unittest.TestCase):
    def test_pool_audit_review_required_requires_matching_state_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_path = root / "_video_state.json"
            clip_path = root / "610_s001.mp4"
            clip_path.write_bytes(b"approved clip")
            digest = sha256(clip_path)
            write_json(
                state_path,
                {
                    "610_s001": {
                        "task": "610_s001",
                        "status": "done",
                        "downloaded_sha256": digest,
                        "identity_qa": {
                            "status": "approved",
                            "issues": [],
                        },
                    }
                },
            )
            manifest_path = root / "video_A_plan.csv"
            manifest_path.write_text(
                "name,prompt,duration,size,ref_image\n",
                encoding="utf-8",
            )
            plan = {
                "identity_state": str(state_path),
                "version_manifests": {"A": str(manifest_path)},
            }
            report = {
                "status": "review_required",
                "clips": [
                    {
                        "name": "610_s001",
                        "status": "review_required",
                        "sha256": digest,
                        "issues": ["identity_detection_limited"],
                    }
                ],
            }

            receipt = module.evaluate_pool_audit(plan, report)

            self.assertEqual(receipt["status"], "release_ready")
            self.assertEqual(
                receipt["state_approved_review_required"],
                ["610_s001"],
            )

            write_json(
                state_path,
                {
                    "610_s001": {
                        "task": "610_s001",
                        "status": "done",
                        "downloaded_sha256": "0" * 64,
                        "identity_qa": {
                            "status": "approved",
                            "issues": [],
                        },
                    }
                },
            )
            with self.assertRaisesRegex(ValueError, "matching identity approval"):
                module.evaluate_pool_audit(plan, report)

    def test_assemble_requires_current_quality_audit_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output_root = root / "productions" / "610_quality_v5"
            output_root.mkdir(parents=True)
            state_path = output_root / "_video_state.json"
            state_path.write_text("{}\n", encoding="utf-8")
            plan = {
                "identity_state": str(state_path),
                "version_manifests": {
                    "A": str(output_root / "video_A_plan.csv")
                },
            }
            write_json(output_root / "_v5_plan.json", plan)

            with self.assertRaisesRegex(
                ValueError,
                "quality audit receipt is missing",
            ):
                module.require_quality_audit_receipt(plan)

    def test_quality_audit_receipt_is_invalidated_by_manifest_change(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output_root = root / "productions" / "610_quality_v5"
            clip_dir = output_root / "video_api" / "A"
            receipt_dir = output_root / "assembly"
            clip_dir.mkdir(parents=True)
            receipt_dir.mkdir(parents=True)
            state_path = clip_dir / "_video_state.json"
            write_json(state_path, {})
            manifest_path = output_root / "video_A_plan.csv"
            manifest_path.write_text(
                "name,prompt,duration,size,ref_image\n"
                "610_s001,prompt,5,1920x1080,ref.png\n",
                encoding="utf-8",
            )
            clip = clip_dir / "610_s001.mp4"
            clip.write_bytes(b"clip" * 512)
            plan = {
                "output_root": str(output_root),
                "identity_state": str(state_path),
                "version_manifests": {"A": str(manifest_path)},
            }
            write_json(
                receipt_dir / "_video_quality_audit.json",
                {
                    "status": "release_ready",
                    "identity_state_sha256": sha256(state_path),
                    "version_manifest_sha256": {"A": sha256(manifest_path)},
                    "clip_sha256": {"610_s001": sha256(clip)},
                },
            )
            module.require_quality_audit_receipt(plan)

            with manifest_path.open("a", encoding="utf-8") as handle:
                handle.write("610_s002,prompt,5,1920x1080,ref.png\n")
            with self.assertRaisesRegex(ValueError, "stale for manifest A"):
                module.require_quality_audit_receipt(plan)

    def test_cli_exposes_audit_stage(self) -> None:
        args = module.build_parser().parse_args(
            ["audit", "--profile", "profile.json"]
        )

        self.assertEqual(args.command, "audit")

    def test_cli_exposes_verify_golden_stage(self) -> None:
        args = module.build_parser().parse_args(
            ["verify-golden", "--manifest", "golden.json"]
        )

        self.assertEqual(args.command, "verify-golden")
        self.assertEqual(args.manifest, Path("golden.json"))

    def test_run_chain_audits_before_assembly(self) -> None:
        output = io.StringIO()
        with (
            mock.patch.object(module, "prepare_workspace", return_value={"ok": True}),
            mock.patch.object(module, "run_videos", return_value={"ok": True}),
            mock.patch.object(module, "run_audit", return_value={"ok": True}),
            mock.patch.object(module, "run_assemble", return_value={"ok": True}),
            mock.patch.object(module, "run_validate", return_value={"ok": True}),
            redirect_stdout(output),
        ):
            self.assertEqual(
                module.main(["run", "--profile", "profile.json"]),
                0,
            )

        report = json.loads(output.getvalue())
        self.assertEqual(
            list(report["steps"]),
            ["prepare", "videos", "audit", "assemble", "validate"],
        )

    def test_timeline_summary_is_not_bound_to_609_counts(self) -> None:
        shots = [
            {
                "shot_id": "610_s001",
                "scene_id": "01",
                "start_sec": "0",
                "end_sec": "2.5",
                "duration_sec": "2.5",
            },
            {
                "shot_id": "610_s002",
                "scene_id": "01",
                "start_sec": "2.5",
                "end_sec": "5",
                "duration_sec": "2.5",
            },
            {
                "shot_id": "610_s003",
                "scene_id": "02",
                "start_sec": "5",
                "end_sec": "7",
                "duration_sec": "2",
            },
        ]
        self.assertEqual(
            summarize_shots(shots, fps=30),
            {
                "shot_count": 3,
                "scene_count": 2,
                "duration_sec": 7.0,
                "frames": 210,
                "fps": 30,
            },
        )

    def test_frame_contract_uses_per_shot_ceiling_boundaries(self) -> None:
        shots = [
            {
                "shot_id": "610_s001",
                "scene_id": "01",
                "start_sec": "0",
                "end_sec": "1.01",
                "duration_sec": "1.01",
            },
            {
                "shot_id": "610_s002",
                "scene_id": "01",
                "start_sec": "1.01",
                "end_sec": "2.01",
                "duration_sec": "1",
            },
        ]
        self.assertEqual(summarize_shots(shots, fps=30)["frames"], 61)

    def test_version_rows_support_explicit_shot_sets(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            profile_path, _ = make_fixture(Path(directory), with_source=True)
            profile = load_profile(profile_path)
            shots = [
                {
                    "shot_id": "610_s001",
                    "duration_api": "5",
                    "video_prompt": "动作一",
                    "asset": "keyframes/01_start.png",
                },
                {
                    "shot_id": "610_s002",
                    "duration_api": "5",
                    "video_prompt": "动作二",
                    "asset": "keyframes/01_start.png",
                },
            ]
            rows = build_version_rows(shots, ["610_s002"], width=1920, height=1080)
            self.assertEqual([row["name"] for row in rows], ["610_s002"])
            self.assertEqual(rows[0]["prompt"], "动作二")
            self.assertEqual(rows[0]["size"], "1920x1080")
            self.assertEqual(profile["episode_id"], "610")

    def test_approved_keyframes_allow_any_scene_count(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            profile_path, _ = make_fixture(Path(directory), with_source=True)
            profile = load_profile(profile_path)
            scenes = validate_approved_keyframes(
                Path(profile["keyframes"]["approved_manifest"]),
                expected_scene_ids={"01", "02"},
            )
            self.assertEqual([scene["scene_id"] for scene in scenes], ["01", "02"])

    def test_unused_approved_scenes_are_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            profile_path, profile = make_fixture(Path(directory), with_source=True)
            manifest = Path(profile["keyframes"]["approved_manifest"])
            document = json.loads(manifest.read_text(encoding="utf-8"))
            image = manifest.parent.parent / "03_extra.png"
            Image.new("RGB", (32, 18), (4, 5, 6)).save(image)
            document["scenes"].append(
                {
                    "scene_id": "03",
                    "name": "03_extra",
                    "path": str(image),
                    "sha256": sha256(image),
                    "reference_sha256": "7" * 64,
                    "prompt_sha256": "8" * 64,
                    "status": "approved",
                    "approval_source": "manual",
                }
            )
            write_json(manifest, document)
            report = prepare_workspace(profile_path)
            self.assertEqual(report["keyframes_reused"], 3)
            self.assertTrue(
                (Path(report["output_root"]) / "keyframes" / "03_extra.png").is_file()
            )

    def test_relative_approved_paths_resolve_from_repo_root(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            profile_path, profile = make_fixture(root, with_source=True)
            manifest = Path(profile["keyframes"]["approved_manifest"])
            document = json.loads(manifest.read_text(encoding="utf-8"))
            for scene in document["scenes"]:
                scene["path"] = (
                    Path(scene["path"]).relative_to(root).as_posix()
                )
            write_json(manifest, document)
            report = prepare_workspace(profile_path)
            self.assertEqual(report["keyframes_reused"], 2)

    def test_prepare_reuses_previous_keyframes_and_video_clips(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            profile_path, _ = make_fixture(Path(directory), with_source=True)
            report = prepare_workspace(profile_path)
            output = Path(report["output_root"])
            self.assertEqual(report["contract"]["shot_count"], 3)
            self.assertEqual(report["video_tasks"]["A"]["reused"], 3)
            self.assertEqual(report["video_tasks"]["A"]["missing"], [])
            self.assertEqual(
                len(json.loads((output / "keyframes/qa/approved_keyframes_v5.json").read_text())["scenes"]),
                2,
            )
            with (output / "video_A_plan.csv").open(encoding="utf-8") as handle:
                self.assertEqual(len(list(csv.DictReader(handle))), 3)
            self.assertTrue((output / "video_api/A/610_s003.mp4").is_file())
            self.assertEqual(
                json.loads((output / "video_api/A/_video_state.json").read_text())[
                    "610_s003"
                ]["status"],
                "done",
            )

    def test_prepare_bootstrap_mode_plans_missing_video_generation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            profile_path, profile = make_fixture(Path(directory), with_source=False)
            identity_root = Path(directory) / "identity"
            write_json(
                identity_root / "identity_manifest.json",
                {"schema_version": 1, "roles": []},
            )
            write_json(
                identity_root / "identity_baseline_report.json",
                {"schema_version": 1, "thresholds": {}},
            )
            profile["identity_root"] = str(identity_root)
            write_json(profile_path, profile)
            report = prepare_workspace(profile_path)
            self.assertEqual(report["mode"], "bootstrap")
            self.assertEqual(
                report["video_tasks"]["A"]["missing"],
                ["610_s001", "610_s002", "610_s003"],
            )
            self.assertEqual(report["video_tasks"]["A"]["reused"], 0)
            self.assertTrue(
                (
                    Path(report["output_root"])
                    / "identity"
                    / "identity_manifest.json"
                ).is_file()
            )

    def test_rerun_prepare_reuses_newly_generated_output_state(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            profile_path, _ = make_fixture(Path(directory), with_source=False)
            first = prepare_workspace(profile_path)
            output = Path(first["output_root"])
            clip_dir = output / "video_api" / "A"
            state = {}
            for shot_id in ("610_s001", "610_s002", "610_s003"):
                clip = clip_dir / f"{shot_id}.mp4"
                clip.write_bytes((shot_id + "-generated").encode("utf-8") * 200)
                state[shot_id] = {
                    "status": "done",
                    "output": str(clip),
                    "downloaded_video": str(clip),
                    "identity_qa": {"status": "approved", "issues": []},
                }
            write_json(clip_dir / "_video_state.json", state)

            second = prepare_workspace(profile_path)
            self.assertEqual(second["video_tasks"]["A"]["missing"], [])
            self.assertEqual(second["video_tasks"]["A"]["reused"], 3)
            self.assertEqual(second["mode"], "bootstrap")

    def test_review_required_output_is_not_replanned_as_missing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            profile_path, _ = make_fixture(Path(directory), with_source=False)
            first = prepare_workspace(profile_path)
            output = Path(first["output_root"])
            clip_dir = output / "video_api" / "A"
            state = {}
            for shot_id in ("610_s001", "610_s002", "610_s003"):
                clip = clip_dir / f"{shot_id}.mp4"
                clip.write_bytes((shot_id + "-generated").encode("utf-8") * 200)
                state[shot_id] = {
                    "status": "done",
                    "output": str(clip),
                    "identity_qa": {
                        "status": (
                            "review_required"
                            if shot_id == "610_s003"
                            else "approved"
                        ),
                        "issues": [],
                    },
                    "review_required_evidence": (
                        {"audit_report": str(output / "audit.json")}
                        if shot_id == "610_s003"
                        else {}
                    ),
                }
            write_json(clip_dir / "_video_state.json", state)

            second = prepare_workspace(profile_path)
            self.assertEqual(second["video_tasks"]["A"]["missing"], [])
            self.assertEqual(
                second["video_tasks"]["A"]["review_required"],
                ["610_s003"],
            )
            saved = json.loads(
                (clip_dir / "_video_state.json").read_text(encoding="utf-8")
            )
            self.assertIn("review_required_evidence", saved["610_s003"])

    def test_changed_motion_forces_video_regeneration(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            profile_path, profile = make_fixture(root, with_source=True)
            shots_path = Path(profile["shots_csv"])
            review_rows = read_csv(shots_path)
            review_rows[1]["motion"] = "人物突然回首"
            review_rows[1]["local_motion"] = "push"
            review_path = root / "v5_shots_review.csv"
            write_csv(review_path, review_rows)
            profile["shots_review_csv"] = str(review_path)
            write_json(profile_path, profile)

            report = prepare_workspace(profile_path)
            self.assertEqual(
                report["video_tasks"]["A"]["missing"],
                ["610_s002"],
            )
            merged = read_csv(Path(report["output_root"]) / "shots.csv")
            self.assertIn("人物突然回首", merged[1]["video_prompt"])

    def test_version_counts_include_all_local_shots(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            profile_path, profile = make_fixture(Path(directory), with_source=True)
            profile["versions"] = {
                "A": {"api_shots": ["610_s001", "610_s002"]},
                "B": {"api_shots": ["610_s001"]},
                "C": {"api_shots": []},
            }
            write_json(profile_path, profile)
            report = prepare_workspace(profile_path)
            self.assertEqual(report["video_tasks"]["A"]["local_shots"], 1)
            self.assertEqual(report["video_tasks"]["B"]["local_shots"], 2)
            self.assertEqual(report["video_tasks"]["C"]["local_shots"], 3)

    def test_version_can_inherit_previous_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            profile_path, profile = make_fixture(root, with_source=True)
            inherited = root / "video_B_v4.csv"
            write_csv(
                inherited,
                [
                    {"name": "610_s001"},
                    {"name": "610_s003"},
                ],
            )
            profile["versions"]["B"] = {"api_manifest": str(inherited)}
            write_json(profile_path, profile)
            report = prepare_workspace(profile_path)
            with (Path(report["output_root"]) / "video_B_plan.csv").open(
                encoding="utf-8"
            ) as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual([row["name"] for row in rows], ["610_s001", "610_s003"])

    def test_changed_approved_keyframe_is_superseded_on_rerun(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            profile_path, profile = make_fixture(root, with_source=True)
            first = prepare_workspace(profile_path)
            source_manifest = Path(profile["keyframes"]["approved_manifest"])
            source_image = source_manifest.parent.parent / "01_start.png"
            Image.new("RGB", (32, 18), (99, 98, 97)).save(source_image)
            document = json.loads(source_manifest.read_text(encoding="utf-8"))
            document["scenes"][0]["sha256"] = sha256(source_image)
            write_json(source_manifest, document)

            second = prepare_workspace(profile_path)
            output_image = Path(second["output_root"]) / "keyframes" / "01_start.png"
            self.assertEqual(sha256(output_image), sha256(source_image))
            superseded = list(
                (Path(second["output_root"]) / "keyframes" / "_superseded").glob(
                    "*/01_start.png"
                )
            )
            self.assertEqual(len(superseded), 1)
            self.assertEqual(
                second["video_tasks"]["A"]["missing"],
                ["610_s001", "610_s002"],
            )
            self.assertEqual(first["keyframes_reused"], 2)

    def test_unknown_version_shot_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            profile_path, profile = make_fixture(root, with_source=True)
            profile["versions"]["B"]["api_shots"] = ["610_s999"]
            write_json(profile_path, profile)
            with self.assertRaisesRegex(ValueError, "unknown version shots"):
                prepare_workspace(profile_path)


if __name__ == "__main__":
    unittest.main()

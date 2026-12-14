from __future__ import annotations

import csv
import hashlib
import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image

from scripts import keyframe_review_app


def write_storyboard(
    path: Path,
    rows: list[dict[str, str]],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=("start_sec", "end_sec", "asset", "scene", "note"),
        )
        writer.writeheader()
        writer.writerows(rows)


def write_candidate_manifest(
    path: Path,
    rows: list[dict[str, str]],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = ("name", "scene_id", "source_scene", "source_asset")
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fieldnames})


def write_png(
    path: Path,
    color: tuple[int, int, int],
    size: tuple[int, int] = (320, 180),
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, format="PNG")


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


class KeyframeReviewFixture:
    def __init__(self, root: Path) -> None:
        self.root = root
        write_storyboard(
            root / "storyboards/第610集.csv",
            [
                {
                    "start_sec": "0",
                    "end_sec": "10",
                    "asset": "old.jpg",
                    "scene": "palace",
                    "note": "旧版分镜",
                }
            ],
        )
        write_storyboard(
            root / "storyboards/第610集_v2.csv",
            [
                {
                    "start_sec": "0",
                    "end_sec": "12",
                    "asset": "610_v2_01.jpg",
                    "scene": "palace",
                    "note": "夏言与严嵩在殿中对峙。",
                },
                {
                    "start_sec": "12",
                    "end_sec": "24",
                    "asset": "610_v2_02.jpg",
                    "scene": "interior",
                    "note": "徐阶独坐灯下，强忍心中怒气。",
                },
                {
                    "start_sec": "24",
                    "end_sec": "36",
                    "asset": "610_v2_03.jpg",
                    "scene": "field",
                    "note": "边关将士在风雪中等待。",
                },
            ],
        )
        write_storyboard(
            root / "storyboards/第611集_v3.csv",
            [
                {
                    "start_sec": "0",
                    "end_sec": "20",
                    "asset": "611_board_001.jpg",
                    "scene": "palace",
                    "note": "徐阶得知夏言死讯。",
                },
                {
                    "start_sec": "20",
                    "end_sec": "40",
                    "asset": "611_board_002.jpg",
                    "scene": "interior",
                    "note": "他选择继续隐忍。",
                },
            ],
        )
        write_candidate_manifest(
            root / "productions/610_keyframes_v5/keyframes_candidates.csv",
            [
                {
                    "name": "01_殿前对峙",
                    "scene_id": "01",
                    "source_scene": "palace",
                    "source_asset": "610_v2_01.jpg",
                },
                {
                    "name": "02_灯下隐忍",
                    "scene_id": "02",
                    "source_scene": "interior",
                    "source_asset": "610_v2_02.jpg",
                },
                {
                    "name": "03_风雪候命",
                    "scene_id": "03",
                    "source_scene": "field",
                    "source_asset": "610_v2_03.jpg",
                },
            ],
        )
        write_candidate_manifest(
            root / "productions/611_keyframes_v5/keyframes_candidates.csv",
            [
                {
                    "name": "01_死讯传来",
                    "scene_id": "01",
                    "source_scene": "palace",
                    "source_asset": "611_board_001.jpg",
                },
                {
                    "name": "02_继续隐忍",
                    "scene_id": "02",
                    "source_scene": "interior",
                    "source_asset": "611_board_002.jpg",
                },
            ],
        )
        write_png(
            root
            / "productions/610_keyframes_v5/keyframes/01_殿前对峙.png",
            (130, 42, 39),
        )
        write_png(
            root
            / "productions/610_keyframes_v5/keyframes/candidates/"
            "01_殿前对峙__c02.png",
            (62, 73, 112),
        )
        write_png(
            root
            / "productions/610_keyframes_v5/keyframes/02_灯下隐忍.png",
            (45, 91, 86),
        )
        write_png(
            root
            / "productions/611_keyframes_v5/keyframes/01_死讯传来.png",
            (132, 103, 46),
        )
        write_png(
            root
            / "productions/611_keyframes_v5/keyframes/02_继续隐忍.png",
            (73, 57, 109),
        )


class KeyframeReviewDataTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        KeyframeReviewFixture(self.root)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_uses_latest_storyboard_and_candidate_manifest_metadata(self) -> None:
        data = keyframe_review_app.build_review_data(
            self.root,
            episode_start=610,
            episode_end=620,
        )

        episodes = {episode["episode"]: episode for episode in data["episodes"]}
        self.assertEqual(set(episodes), {610, 611})
        self.assertEqual(episodes[610]["scene_count"], 3)
        self.assertEqual(episodes[610]["storyboard"], "storyboards/第610集_v2.csv")
        self.assertEqual(episodes[610]["scenes"][0]["title"], "殿前对峙")
        self.assertEqual(episodes[610]["scenes"][0]["note"], "夏言与严嵩在殿中对峙。")
        self.assertEqual(data["summary"]["scene_count"], 5)

    def test_discovers_direct_and_suffixed_candidates(self) -> None:
        data = keyframe_review_app.build_review_data(
            self.root,
            episode_start=610,
            episode_end=610,
        )

        first = data["episodes"][0]["scenes"][0]
        self.assertEqual(len(first["candidates"]), 2)
        self.assertEqual(
            [candidate["label"] for candidate in first["candidates"]],
            ["原稿", "c02"],
        )
        self.assertTrue(all(candidate["thumb_url"] for candidate in first["candidates"]))
        self.assertTrue(first["ready"])

    def test_keeps_scene_visible_when_candidate_has_not_been_generated(self) -> None:
        data = keyframe_review_app.build_review_data(
            self.root,
            episode_start=610,
            episode_end=610,
        )

        third = data["episodes"][0]["scenes"][2]
        self.assertEqual(third["title"], "风雪候命")
        self.assertEqual(third["candidates"], [])
        self.assertFalse(third["ready"])
        self.assertEqual(third["status"], "missing")

    def test_deduplicates_identical_candidate_bytes(self) -> None:
        duplicate = (
            self.root
            / "productions/610_keyframes_v5/keyframes/candidates/"
            "01_殿前对峙__c03.png"
        )
        duplicate.write_bytes(
            (
                self.root
                / "productions/610_keyframes_v5/keyframes/01_殿前对峙.png"
            ).read_bytes()
        )

        data = keyframe_review_app.build_review_data(
            self.root,
            episode_start=610,
            episode_end=610,
        )

        first = data["episodes"][0]["scenes"][0]
        self.assertEqual(len(first["candidates"]), 2)
        self.assertEqual(
            len({candidate["sha256"] for candidate in first["candidates"]}),
            2,
        )

    def test_candidate_policy_hides_legacy_style_experiments(self) -> None:
        production = self.root / "productions/610_keyframes_v5"
        write_png(
            production
            / "keyframes/candidates_style_lock_v1/"
            "01_娈垮墠瀵瑰硻__c07.png",
            (140, 35, 42),
        )
        write_json(
            production / "keyframes/qa/candidate_policy.json",
            {
                "schema_version": 1,
                "hidden_sources": ["candidates"],
            },
        )

        data = keyframe_review_app.build_review_data(
            self.root,
            episode_start=610,
            episode_end=610,
        )

        first = data["episodes"][0]["scenes"][0]
        self.assertEqual(
            [candidate["source"] for candidate in first["candidates"]],
            ["正式关键帧", "candidates_style_lock_v1"],
        )
        self.assertEqual(
            [candidate["label"] for candidate in first["candidates"]],
            ["原稿", "c07"],
        )

    def test_filters_episode_range_and_reports_status_counts(self) -> None:
        data = keyframe_review_app.build_review_data(
            self.root,
            episode_start=611,
            episode_end=611,
        )

        self.assertEqual(
            [episode["episode"] for episode in data["episodes"]],
            [611],
        )
        self.assertEqual(data["summary"]["ready_scene_count"], 2)
        self.assertEqual(data["summary"]["missing_scene_count"], 0)


class KeyframeFinalizationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        KeyframeReviewFixture(self.root)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_finalizes_selected_candidate_with_hash_bound_manifest(self) -> None:
        data = keyframe_review_app.build_review_data(
            self.root,
            episode_start=610,
            episode_end=610,
        )
        scene = data["episodes"][0]["scenes"][0]
        candidate = scene["candidates"][1]

        result = keyframe_review_app.finalize_selections(
            self.root,
            [
                {
                    "episode": 610,
                    "scene_id": scene["scene_id"],
                    "candidate_id": candidate["id"],
                }
            ],
            data=data,
        )

        self.assertEqual(result["finalized_count"], 1)
        final_path = self.root / result["outputs"][0]["final_path"]
        self.assertTrue(final_path.is_file())
        self.assertEqual(
            hashlib.sha256(final_path.read_bytes()).hexdigest(),
            candidate["sha256"],
        )
        ledger = json.loads(
            (
                self.root
                / "review/keyframe_review/state/finalizations.json"
            ).read_text(encoding="utf-8")
        )
        self.assertEqual(
            ledger["selections"]["610:01"]["candidate_id"],
            candidate["id"],
        )
        manifest = json.loads(
            (
                self.root
                / "review/keyframe_review/finalized/第610集/"
                "selected_keyframes.json"
            ).read_text(encoding="utf-8")
        )
        self.assertEqual(manifest["scenes"][0]["sha256"], candidate["sha256"])
        self.assertEqual(manifest["scenes"][0]["status"], "approved")

    def test_blocks_duplicate_pixels_across_scenes(self) -> None:
        data = keyframe_review_app.build_review_data(
            self.root,
            episode_start=610,
            episode_end=610,
        )
        first = data["episodes"][0]["scenes"][0]
        second = data["episodes"][0]["scenes"][1]
        second_path = (
            self.root
            / "productions/610_keyframes_v5/keyframes/02_灯下隐忍.png"
        )
        second_path.write_bytes(
            (
                self.root
                / "productions/610_keyframes_v5/keyframes/01_殿前对峙.png"
            ).read_bytes()
        )
        data = keyframe_review_app.build_review_data(
            self.root,
            episode_start=610,
            episode_end=610,
        )
        first = data["episodes"][0]["scenes"][0]
        second = data["episodes"][0]["scenes"][1]

        with self.assertRaisesRegex(ValueError, "duplicate selected hash"):
            keyframe_review_app.finalize_selections(
                self.root,
                [
                    {
                        "episode": 610,
                        "scene_id": first["scene_id"],
                        "candidate_id": first["candidates"][0]["id"],
                    },
                    {
                        "episode": 610,
                        "scene_id": second["scene_id"],
                        "candidate_id": second["candidates"][0]["id"],
                    },
                ],
                data=data,
            )
        self.assertFalse(
            (
                self.root
                / "review/keyframe_review/state/finalizations.json"
            ).exists()
        )

    def test_rejects_candidate_that_belongs_to_another_scene(self) -> None:
        data = keyframe_review_app.build_review_data(
            self.root,
            episode_start=610,
            episode_end=610,
        )
        first = data["episodes"][0]["scenes"][0]
        second = data["episodes"][0]["scenes"][1]

        with self.assertRaisesRegex(ValueError, "candidate does not belong"):
            keyframe_review_app.finalize_selections(
                self.root,
                [
                    {
                        "episode": 610,
                        "scene_id": first["scene_id"],
                        "candidate_id": second["candidates"][0]["id"],
                    }
                ],
                data=data,
            )


class KeyframeReviewHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        KeyframeReviewFixture(self.root)
        self.app = keyframe_review_app.ReviewApplication(self.root)
        self.server = self.app.create_server(host="127.0.0.1", port=0)
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            daemon=True,
        )
        self.thread.start()
        host, port = self.server.server_address
        self.base_url = f"http://{host}:{port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.temporary.cleanup()

    def request_json(
        self,
        path: str,
        *,
        method: str = "GET",
        body: object | None = None,
    ) -> tuple[int, object]:
        headers = {}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            self.base_url + path,
            data=payload,
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read().decode("utf-8"))

    def test_http_returns_review_data_and_finalizes_candidate(self) -> None:
        status, data = self.request_json("/api/data")
        self.assertEqual(status, 200)
        scene = data["episodes"][0]["scenes"][0]
        candidate = scene["candidates"][0]

        status, result = self.request_json(
            "/api/finalize",
            method="POST",
            body={
                "items": [
                    {
                        "episode": 610,
                        "scene_id": scene["scene_id"],
                        "candidate_id": candidate["id"],
                    }
                ]
            },
        )

        self.assertEqual(status, 200)
        self.assertEqual(result["finalized_count"], 1)
        status, refreshed = self.request_json("/api/data")
        self.assertEqual(status, 200)
        self.assertEqual(
            refreshed["episodes"][0]["scenes"][0]["finalization"]["candidate_id"],
            candidate["id"],
        )

    def test_media_endpoint_serves_bounded_thumbnail(self) -> None:
        _, data = self.request_json("/api/data")
        candidate = data["episodes"][0]["scenes"][0]["candidates"][0]

        with urllib.request.urlopen(
            self.base_url + candidate["thumb_url"],
            timeout=10,
        ) as response:
            content = response.read()
            content_type = response.headers["Content-Type"]
            cache_control = response.headers["Cache-Control"]

        self.assertEqual(content_type, "image/jpeg")
        self.assertIn("max-age", cache_control)
        with Image.open(io.BytesIO(content)) as image:
            self.assertLessEqual(max(image.size), 1280)

    def test_invalid_finalization_payload_returns_400(self) -> None:
        status, result = self.request_json(
            "/api/finalize",
            method="POST",
            body={"items": []},
        )

        self.assertEqual(status, 400)
        self.assertIn("error", result)


if __name__ == "__main__":
    unittest.main()

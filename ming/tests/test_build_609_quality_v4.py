from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from scripts import build_609_quality_v4


class ReferenceSelectionTests(unittest.TestCase):
    def test_style_contract_replaces_the_legacy_hybrid_prefix(self) -> None:
        prompt, negative_prompt = build_609_quality_v4.apply_style_contract(
            "06",
            (
                "高级明代历史漫画，二维赛璐珞与工笔融合，手绘墨线，"
                "平涂矿物色，朱砂红、青玉、赭石与暗钴蓝。曾铣站在城楼。"
            ),
            "现代物件,3D渲染,写实照片",
        )

        self.assertTrue(prompt.startswith("整体采用的明代工笔漫画"))
        self.assertNotIn("赛璐珞", prompt)
        self.assertIn("曾铣站在城楼", prompt)
        self.assertIn("写实照片", negative_prompt)
        self.assertIn("三维CG", negative_prompt)

    def test_scene_60_style_contract_requires_a_continuous_camera_road(self) -> None:
        prompt, negative_prompt = build_609_quality_v4.apply_style_contract(
            "60",
            "夜色宫道上，一封密封诏令被快马送向远方。",
            "现代物件,3D渲染",
        )

        self.assertIn("道路必须连续", prompt)
        self.assertIn("穿过城门", prompt)
        self.assertIn("断头路", negative_prompt)
        self.assertIn("道路断口", negative_prompt)

    def test_scene_60_repair_keeps_distant_character_silhouettes(self) -> None:
        prompt, negative_prompt = build_609_quality_v4.apply_style_contract(
            "60",
            "夜色宫道，两名角色在远处城墙下。",
            "现代物件",
        )

        self.assertIn("人物只作为远景剪影", prompt)
        self.assertIn("城墙下方", prompt)
        self.assertIn("城墙顶站立", negative_prompt)
        self.assertIn("摄影体积光", negative_prompt)

    def test_yan_song_identity_contract_prevents_face_substitution(self) -> None:
        prompt = build_609_quality_v4.apply_identity_contract(
            "严嵩坐在阴影里，半张脸渐露。",
            ["yan_song"],
        )

        self.assertIn("与同一剧集前面出现过的严嵩完全一致", prompt)
        self.assertIn("窄长脸、深眼窝、长须", prompt)
        self.assertIn("不得混入严世蕃", prompt)

    def test_xia_yan_identity_contract_prevents_youthful_substitution(self) -> None:
        prompt = build_609_quality_v4.apply_identity_contract(
            "夏言从案前走过。",
            ["xia_yan"],
        )

        self.assertIn("与同一剧集前面出现过的夏言完全一致", prompt)
        self.assertIn("年长文官", prompt)
        self.assertIn("不得年轻化", prompt)

    def test_zeng_xian_identity_contract_preserves_signature_features(self) -> None:
        prompt = build_609_quality_v4.apply_identity_contract(
            "曾铣站在城墙上。",
            ["zeng_xian"],
        )

        self.assertIn("与同一剧集前面出现过的曾铣完全一致", prompt)
        self.assertIn("瘦长方脸、短须", prompt)
        self.assertIn("黑色官帽、深蓝官袍与旧甲", prompt)

    def test_style_repair_manifest_keeps_only_requested_scene_candidates(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest = root / "keyframes_candidates.csv"
            rows = [
                {
                    "name": "06_scene__c01",
                    "scene_id": "06",
                    "prompt": "整体采用的明代工笔漫画。场景六。",
                    "negative_prompt": "现代物件",
                    "cast_json": json.dumps([{"role_id": "zeng_xian"}]),
                    "identity_visibility": "required",
                },
                {
                    "name": "07_scene__c01",
                    "scene_id": "07",
                    "prompt": "整体采用的明代工笔漫画。场景七。",
                    "negative_prompt": "现代物件",
                    "cast_json": "[]",
                    "identity_visibility": "hidden",
                },
            ]
            with manifest.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)

            report = build_609_quality_v4.build_style_repair_candidates(
                root,
                ["06"],
            )

            self.assertEqual(report["scene_ids"], ["06"])
            self.assertEqual(report["count"], 1)
            with (root / "keyframes_candidates_style_repair.csv").open(
                encoding="utf-8-sig",
                newline="",
            ) as handle:
                repaired = list(csv.DictReader(handle))
            self.assertEqual([row["name"] for row in repaired], ["06_scene__c01"])
            self.assertIn(
                "构图服从场景语义",
                repaired[0]["prompt"],
            )
            self.assertIn("不得整体虚焦", repaired[0]["prompt"])
            self.assertIn("低清", repaired[0]["negative_prompt"])

    def test_style_repair_keeps_hidden_scenes_from_forcing_visible_faces(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            row = {
                "name": "60_scene__c01",
                "scene_id": "60",
                "prompt": "整体采用的明代工笔漫画。夜色宫道。",
                "negative_prompt": "现代物件",
                "cast_json": "[]",
                "identity_visibility": "hidden",
            }
            with (root / "keyframes_candidates.csv").open(
                "w",
                encoding="utf-8-sig",
                newline="",
            ) as handle:
                writer = csv.DictWriter(handle, fieldnames=list(row))
                writer.writeheader()
                writer.writerow(row)

            build_609_quality_v4.build_style_repair_candidates(root, ["60"])

            with (root / "keyframes_candidates_style_repair.csv").open(
                encoding="utf-8-sig",
                newline="",
            ) as handle:
                repaired = next(csv.DictReader(handle))
            self.assertNotIn("构图服从场景语义", repaired["prompt"])
            self.assertIn("道路必须连续", repaired["prompt"])

    def test_style_repair_does_not_force_far_symbolic_faces_to_twelve_percent(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            row = {
                "name": "51_scene__c01",
                "scene_id": "51",
                "prompt": "整体采用的明代工笔漫画。象征性远景。",
                "negative_prompt": "现代物件",
                "cast_json": json.dumps(
                    [{"role_id": "xia_yan"}, {"role_id": "zeng_xian"}]
                ),
                "identity_visibility": "required",
            }
            with (root / "keyframes_candidates.csv").open(
                "w",
                encoding="utf-8-sig",
                newline="",
            ) as handle:
                writer = csv.DictWriter(handle, fieldnames=list(row))
                writer.writeheader()
                writer.writerow(row)

            build_609_quality_v4.build_style_repair_candidates(root, ["51"])

            with (root / "keyframes_candidates_style_repair.csv").open(
                encoding="utf-8-sig",
                newline="",
            ) as handle:
                repaired = next(csv.DictReader(handle))
            self.assertNotIn(
                "脸部无遮挡并占画面高度至少12%",
                repaired["prompt"],
            )
            self.assertIn("构图服从场景语义", repaired["prompt"])

    def test_muse_style_repair_uses_postprocessed_landscape_framing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            row = {
                "name": "08_scene__c03",
                "scene_id": "08",
                "prompt": "整体采用的明代工笔漫画。16:9横构图，前中后景清楚。",
                "negative_prompt": "现代物件",
                "cast_json": "[]",
                "identity_visibility": "hidden",
                "provider": "new-api-muse",
                "model": "muse-image",
            }
            with (root / "keyframes_candidates.csv").open(
                "w",
                encoding="utf-8-sig",
                newline="",
            ) as handle:
                writer = csv.DictWriter(handle, fieldnames=list(row))
                writer.writeheader()
                writer.writerow(row)

            build_609_quality_v4.build_style_repair_candidates(root, ["08"])

            with (root / "keyframes_candidates_style_repair.csv").open(
                encoding="utf-8-sig",
                newline="",
            ) as handle:
                repaired = next(csv.DictReader(handle))
            self.assertNotIn("16:9横构图", repaired["prompt"])
            self.assertIn("横向电影构图，由后处理统一裁切", repaired["prompt"])

    def test_scene_13_repair_uses_graphic_two_dimensional_action(self) -> None:
        prompt, negative_prompt = build_609_quality_v4.apply_style_contract(
            "13",
            "明军与蒙古骑兵在雪谷遭遇。",
            "现代物件",
        )

        self.assertIn("战马与人物轮廓必须由清晰墨线勾出", prompt)
        self.assertIn("不使用运动模糊", prompt)
        self.assertIn("运动模糊", negative_prompt)
        self.assertIn("体积光", negative_prompt)

    def test_scene_35_repair_uses_flat_graphic_shadow_and_identity(self) -> None:
        prompt, negative_prompt = build_609_quality_v4.apply_style_contract(
            "35",
            "严嵩坐在阴影里。",
            "现代物件",
        )

        self.assertIn("阴影必须由二维平涂色块形成", prompt)
        self.assertIn("不得使用真实摄影光影", prompt)
        self.assertIn("三维皮肤", negative_prompt)

    def test_scene_35_repair_uses_a_tight_face_only_closeup(self) -> None:
        prompt, negative_prompt = build_609_quality_v4.apply_style_contract(
            "35",
            "严嵩坐在阴影里。",
            "现代物件",
        )

        self.assertIn("只呈现严嵩一人胸部以上", prompt)
        self.assertIn("脸部占画面高度至少一半", prompt)
        self.assertIn("不要出现手部", prompt)
        self.assertIn("中景", negative_prompt)

    def test_scene_32_repair_locks_both_costumes_and_faces(self) -> None:
        prompt, negative_prompt = build_609_quality_v4.apply_style_contract(
            "32",
            "夏言从严嵩面前走过。",
            "现代物件",
        )

        self.assertIn("不得把两人服饰或脸部互换", prompt)
        self.assertIn("不使用照片光影", prompt)
        self.assertIn("服饰互换", negative_prompt)

    def test_scene_32_repair_requires_a_clean_scroll_hand(self) -> None:
        prompt, _ = build_609_quality_v4.apply_style_contract(
            "32",
            "夏言抱卷走过。",
            "现代物件",
        )

        self.assertIn("卷轴握持自然", prompt)
        self.assertIn("手指完整", prompt)

    def test_scene_39_repair_uses_flat_courtroom_shading(self) -> None:
        prompt, negative_prompt = build_609_quality_v4.apply_style_contract(
            "39",
            "内侍向严嵩递交诏书。",
            "现代物件",
        )

        self.assertIn("烛影变化只用二维明暗色块表现", prompt)
        self.assertIn("不使用体积光", prompt)
        self.assertIn("柔和写实阴影", negative_prompt)

    def test_scene_52_repair_keeps_zeng_xian_distinct_at_full_shot(self) -> None:
        prompt, negative_prompt = build_609_quality_v4.apply_style_contract(
            "52",
            "曾铣独自站在边关城墙。",
            "现代物件",
        )

        self.assertIn("全景中仍必须清楚保留曾铣的五官与标志性帽须", prompt)
        self.assertIn("普通士兵替代", negative_prompt)
        self.assertIn("半写实数码厚涂", negative_prompt)

    def test_role_stems_follow_the_approved_portrait_workspace(self) -> None:
        self.assertEqual(
            build_609_quality_v4.ROLE_HEAD_STEM["xia_yan"],
            "xia_yan_elder",
        )
        self.assertEqual(
            build_609_quality_v4.ROLE_HEAD_STEM["zhang_cong"],
            "zhang_cong_elder",
        )
        self.assertEqual(
            build_609_quality_v4.ROLE_FIGURE_STEM["xia_yan"],
            "xia_yan_elder",
        )
        self.assertEqual(
            build_609_quality_v4.DEFAULT_NEW_HEADS,
            Path(r"D:\workspace\ming-dynasty-portrait\assets\character_heads"),
        )

    def test_classify_reference_kind_uses_shot_framing_and_action(self) -> None:
        self.assertEqual(
            build_609_quality_v4.classify_reference_kind(
                "曾铣半身特写，脸占画面高度约35%，情绪近景。"
            ),
            "head",
        )
        self.assertEqual(
            build_609_quality_v4.classify_reference_kind(
                "夏言与曾铣在值房对坐，双人中景，衣冠清楚。"
            ),
            "half",
        )
        self.assertEqual(
            build_609_quality_v4.classify_reference_kind(
                "曾铣沿石阶稳步前行，衣摆与披风飞扬，全身动作镜头。"
            ),
            "full",
        )

    def test_multi_person_medium_shots_prefer_head_references_for_faces(
        self,
    ) -> None:
        self.assertEqual(
            build_609_quality_v4.classify_scene_reference_kind(
                "两名官员并肩半身构图，双眼和五官清楚。",
                2,
            ),
            "head",
        )
        self.assertEqual(
            build_609_quality_v4.classify_scene_reference_kind(
                "夏言沿着石阶稳步前行，衣摆与披风飞扬，全身动作镜头。",
                2,
            ),
            "full",
        )

    def test_candidate_rows_generate_three_distinct_output_names(self) -> None:
        scene = {
            "name": "01_三人密谋",
            "scene_id": "01",
            "prompt": "双人中景",
            "size": "1920*1080",
        }
        rows = build_609_quality_v4.build_candidate_rows([scene])

        self.assertEqual(len(rows), 3)
        self.assertEqual(
            [row["name"] for row in rows],
            [
                "01_三人密谋__c01",
                "01_三人密谋__c02",
                "01_三人密谋__c03",
            ],
        )
        self.assertTrue(all(row["scene_id"] == "01" for row in rows))
        self.assertEqual(
            [(row["provider"], row["model"]) for row in rows],
            [
                ("new-api-image", "gpt-image-2.6-flare"),
                ("new-api-image", "gpt-image-2.6"),
                ("new-api-muse", "muse-image"),
            ],
        )


class CandidateRankingTests(unittest.TestCase):
    def test_visual_choice_resolves_a_root_relative_report_path(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temporary:
            relative_root = Path(temporary).relative_to(Path.cwd()) / "production"
            report_path = relative_root / "keyframes" / "18_scene.png"
            report_path.parent.mkdir(parents=True)
            Image.new("RGB", (8, 8), "#ffffff").save(report_path)

            resolved = build_609_quality_v4.resolve_selected_path(
                relative_root,
                report_path,
            )

            self.assertEqual(resolved, report_path)
            self.assertFalse(
                (
                    relative_root
                    / relative_root
                    / "keyframes"
                    / "18_scene.png"
                ).exists()
            )

    def test_best_usable_candidate_beats_higher_scoring_rejected_candidate(self) -> None:
        candidates = [
            {
                "name": "scene__c01",
                "path": "c01.png",
                "technical_status": "ok",
                "identity_status": "approved",
                "identity_score": 0.81,
                "identity_margin": 0.12,
            },
            {
                "name": "scene__c02",
                "path": "c02.png",
                "technical_status": "ok",
                "identity_status": "rejected",
                "identity_score": 0.99,
                "identity_margin": 0.40,
            },
            {
                "name": "scene__c03",
                "path": "c03.png",
                "technical_status": "ok",
                "identity_status": "review_required",
                "identity_score": 0.88,
                "identity_margin": 0.14,
            },
        ]

        selected = build_609_quality_v4.select_best_candidate(candidates)

        self.assertEqual(selected["name"], "scene__c01")
        self.assertTrue(selected["usable"])

    def test_review_candidate_is_preferred_over_rejected_candidate(self) -> None:
        candidates = [
            {
                "name": "scene__c01",
                "path": "c01.png",
                "technical_status": "ok",
                "identity_status": "rejected",
                "identity_score": 0.99,
                "identity_margin": 0.40,
            },
            {
                "name": "scene__c02",
                "path": "c02.png",
                "technical_status": "ok",
                "identity_status": "review_required",
                "identity_score": 0.72,
                "identity_margin": 0.06,
            },
        ]

        selected = build_609_quality_v4.select_best_candidate(candidates)

        self.assertEqual(selected["name"], "scene__c02")
        self.assertTrue(selected["usable"])

    def test_visual_choice_can_replace_the_automatic_selected_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            candidate_root = root / "keyframes" / "candidates_pilot"
            candidate_root.mkdir(parents=True)
            automatic = candidate_root / "18_scene__c01.png"
            preferred = candidate_root / "18_scene__c02.png"
            Image.new("RGB", (64, 36), "#aa2222").save(automatic)
            Image.new("RGB", (64, 36), "#22aa22").save(preferred)
            output = root / "keyframes" / "18_scene.png"
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(automatic.read_bytes())
            selection_path = (
                root / "keyframes" / "qa" / "pilot_candidate_selection.json"
            )
            selection_path.parent.mkdir(parents=True)
            selection_path.write_text(
                json.dumps(
                    {
                        "schema_version": 4,
                        "summary": {"total": 1, "usable": 1, "blocked": 0},
                        "scenes": [
                            {
                                "scene_id": "18",
                                "name": "18_scene",
                                "selected_candidate_index": 1,
                                "selected_name": "18_scene__c01",
                                "selected_path": str(output),
                                "usable": True,
                                "candidates": [
                                    {
                                        "name": "18_scene__c01",
                                        "path": str(automatic),
                                        "candidate_index": 1,
                                        "technical_status": "ok",
                                        "identity_status": "approved",
                                        "reference_status": "accepted",
                                    },
                                    {
                                        "name": "18_scene__c02",
                                        "path": str(preferred),
                                        "candidate_index": 2,
                                        "technical_status": "ok",
                                        "identity_status": "approved",
                                        "reference_status": "accepted",
                                    },
                                ],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            choices = root / "choices.json"
            choices.write_text(
                json.dumps(
                    {
                        "reviewer": "visual-reviewer",
                        "scenes": [
                            {
                                "scene_id": "18",
                                "candidate_index": 2,
                                "reason": "better action and composition",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            result = build_609_quality_v4.apply_visual_choices(
                root,
                choices,
                candidate_subdir=Path("keyframes/candidates_pilot"),
            )

            self.assertEqual(result["changed"][0]["candidate_index"], 2)
            self.assertEqual(output.read_bytes(), preferred.read_bytes())
            report = json.loads(selection_path.read_text(encoding="utf-8"))
            self.assertEqual(
                report["scenes"][0]["selection_source"],
                "visual_review",
            )

    def test_visual_choice_can_explicitly_override_identity_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            candidate_root = root / "keyframes" / "candidates_pilot"
            candidate_root.mkdir(parents=True)
            automatic = candidate_root / "18_scene__c01.png"
            preferred = candidate_root / "18_scene__c02.png"
            Image.new("RGB", (64, 36), "#aa2222").save(automatic)
            Image.new("RGB", (64, 36), "#22aa22").save(preferred)
            output = root / "keyframes" / "18_scene.png"
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(automatic.read_bytes())
            selection_path = (
                root / "keyframes" / "qa" / "pilot_candidate_selection.json"
            )
            selection_path.parent.mkdir(parents=True)
            selection_path.write_text(
                json.dumps(
                    {
                        "schema_version": 4,
                        "summary": {"total": 1, "usable": 1, "blocked": 0},
                        "scenes": [
                            {
                                "scene_id": "18",
                                "name": "18_scene",
                                "selected_candidate_index": 1,
                                "selected_name": "18_scene__c01",
                                "selected_path": str(output),
                                "usable": True,
                                "candidates": [
                                    {
                                        "name": "18_scene__c01",
                                        "path": str(automatic),
                                        "candidate_index": 1,
                                        "technical_status": "ok",
                                        "identity_status": "approved",
                                        "reference_status": "accepted",
                                    },
                                    {
                                        "name": "18_scene__c02",
                                        "path": str(preferred),
                                        "candidate_index": 2,
                                        "technical_status": "ok",
                                        "identity_status": "rejected",
                                        "reference_status": "accepted",
                                    },
                                ],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            choices = root / "choices.json"
            choices.write_text(
                json.dumps(
                    {
                        "reviewer": "visual-reviewer",
                        "scenes": [
                            {
                                "scene_id": "18",
                                "candidate_index": 2,
                                "identity_override": True,
                                "reason": "full-resolution visual review confirms identity",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            result = build_609_quality_v4.apply_visual_choices(
                root,
                choices,
                candidate_subdir=Path("keyframes/candidates_pilot"),
            )

            self.assertEqual(result["changed"][0]["candidate_index"], 2)
            report = json.loads(selection_path.read_text(encoding="utf-8"))
            self.assertTrue(report["scenes"][0]["identity_override"])


class VideoManifestTests(unittest.TestCase):
    def test_video_manifest_writer_supports_aligned_suffix(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            shots = [
                {
                    "shot": index,
                    "shot_id": f"609_s{index:03d}",
                    "scene_id": "01",
                    "asset": "keyframes/01_scene.png",
                    "segment_text": "narration",
                    "video_prompt": "narration",
                    "duration_sec": 6.0,
                    "duration_api": 10,
                }
                for index in range(1, 76)
            ]

            report = build_609_quality_v4.write_video_manifests(
                root,
                shots,
                {"scenes": []},
                filename_suffix="_v4_aligned",
            )

            self.assertEqual(report["counts"], {"A": 75, "B": 42, "C": 25})
            for version in ("A", "B", "C"):
                self.assertTrue(
                    (root / f"video_{version}_v4_aligned.csv").is_file()
                )

    def test_timeline_refresh_uses_corrected_narrative_scene_mapping(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            scene_casts = json.loads(
                Path("productions/609_quality_v4/scene_casts.json").read_text(
                    encoding="utf-8"
                )
            )
            (root / "scene_casts.json").write_text(
                json.dumps(scene_casts, ensure_ascii=False),
                encoding="utf-8",
            )

            report = build_609_quality_v4.refresh_timeline(
                root,
                qa_path=Path("srts_continued_audio/qa/第609集_夏言的死穴.json"),
                srt_path=Path("srts_continued_audio/srts/第609集_夏言的死穴.srt"),
                duration=460.18,
            )

            with (root / "shots.csv").open(
                encoding="utf-8-sig",
                newline="",
            ) as handle:
                shots = list(csv.DictReader(handle))
            self.assertEqual(len(shots), 75)
            self.assertEqual(shots[19]["scene_id"], "18")
            self.assertEqual(shots[66]["scene_id"], "53")
            self.assertEqual(report["counts"], {"A": 75, "B": 42, "C": 25})

    def test_video_contract_locks_style_and_yan_shifan_cloudy_eye(self) -> None:
        prompt = build_609_quality_v4.apply_video_contract(
            "严世蕃缓缓转目冷笑。",
            ["yan_shifan", "lu_bing"],
        )

        self.assertLessEqual(len(prompt), 500)
        self.assertIn("二维手绘", prompt)
        self.assertIn("平涂矿物色", prompt)
        self.assertIn("禁止照片写实", prompt)
        self.assertIn("现代影视脸", prompt)
        self.assertIn("浑浊独眼", prompt)
        self.assertIn("不得恢复双眼", prompt)
        self.assertIn("陆炳身份锁定", prompt)

    def test_v4_writes_a_b_c_manifests_with_exact_shot_counts(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            shots = [
                {
                    "shot": index,
                    "shot_id": f"609_s{index:03d}",
                    "scene_id": "01" if index == 1 else "03",
                    "asset": (
                        "keyframes/01_三人密谋.png"
                        if index == 1
                        else "keyframes/03_目标夏言.png"
                    ),
                    "video_prompt": f"镜头 {index} 的动作。",
                    "duration_api": "5",
                }
                for index in range(1, 76)
            ]
            scene_casts = {
                "01": {
                    "scene_id": "01",
                    "members": [
                        {"role_id": "yan_shifan"},
                        {"role_id": "lu_bing"},
                    ],
                },
                "03": {
                    "scene_id": "03",
                    "members": [{"role_id": "xia_yan"}],
                },
            }

            report = build_609_quality_v4.write_video_manifests(
                root,
                shots,
                scene_casts,
            )

            expected = {"A": 75, "B": 42, "C": 25}
            self.assertEqual(report["counts"], expected)
            for version, count in expected.items():
                with (root / f"video_{version}_v4.csv").open(
                    encoding="utf-8-sig",
                    newline="",
                ) as handle:
                    rows = list(csv.DictReader(handle))
                self.assertEqual(len(rows), count)
                self.assertEqual(
                    list(rows[0]),
                    ["name", "prompt", "duration", "size", "ref_image"],
                )
                self.assertTrue(all(len(row["prompt"]) <= 500 for row in rows))

            with (root / "video_A_v4.csv").open(
                encoding="utf-8-sig",
                newline="",
            ) as handle:
                first = next(csv.DictReader(handle))
            self.assertEqual(first["name"], "609_s001")
            self.assertEqual(first["ref_image"], "keyframes/01_三人密谋.png")
            self.assertIn("浑浊独眼", first["prompt"])

    def test_v4_video_manifest_requires_approved_keyframes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            manifest = Path(temporary) / "video_C_v4.csv"
            manifest.write_text("name,prompt,duration,size,ref_image\n", encoding="utf-8")

            self.assertTrue(
                build_609_quality_v4.requires_approved_keyframes(manifest)
            )
            for version in ("A", "B"):
                self.assertTrue(
                    build_609_quality_v4.requires_approved_keyframes(
                        Path(temporary) / f"video_{version}_v4.csv"
                    )
                )

    def test_select_cli_accepts_pilot_candidate_directory(self) -> None:
        parser = build_609_quality_v4.build_parser()
        args = parser.parse_args(
            [
                "select",
                "--candidate-subdir",
                "keyframes/candidates_pilot",
            ]
        )

        self.assertEqual(
            args.candidate_subdir,
            Path("keyframes/candidates_pilot"),
        )

    def test_style_repair_cli_accepts_comma_separated_scene_ids(self) -> None:
        parser = build_609_quality_v4.build_parser()
        args = parser.parse_args(
            [
                "style-repair",
                "--scene-ids",
                "06,08,10,13,20,32,35,39,40,47,51,52,60",
            ]
        )

        self.assertEqual(args.command, "style-repair")
        self.assertEqual(args.scene_ids.count(","), 12)

    def test_select_cli_can_limit_a_style_repair_selection(self) -> None:
        parser = build_609_quality_v4.build_parser()
        args = parser.parse_args(
            [
                "select",
                "--candidate-subdir",
                "keyframes/candidates_style_repair",
                "--scene-ids",
                "06,08,10",
            ]
        )

        self.assertEqual(args.scene_ids, "06,08,10")

    def test_pilot_selection_uses_separate_artifact_names(self) -> None:
        self.assertEqual(
            build_609_quality_v4.selection_artifact_prefix(
                Path("keyframes/candidates_pilot")
            ),
            "pilot_candidate",
        )
        self.assertEqual(
            build_609_quality_v4.selection_artifact_prefix(
                Path("keyframes/candidates")
            ),
            "candidate",
        )
        self.assertEqual(
            build_609_quality_v4.selection_artifact_prefix(
                Path("keyframes/candidates_style_repair")
            ),
            "candidate_style_repair",
        )
        self.assertEqual(
            build_609_quality_v4.selection_artifact_prefix(
                Path("keyframes/candidates_round3")
            ),
            "candidate_round3",
        )

    def test_pilot_selection_only_reads_pilot_scenes(self) -> None:
        self.assertEqual(
            build_609_quality_v4.selection_scene_ids(
                Path("keyframes/candidates_pilot")
            ),
            {"18", "45", "58"},
        )
        self.assertIsNone(
            build_609_quality_v4.selection_scene_ids(
                Path("keyframes/candidates")
            )
        )


if __name__ == "__main__":
    unittest.main()

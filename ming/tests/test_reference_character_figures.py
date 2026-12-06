from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts import reference_character_figures as module


def write_bible(path: Path, *, references: dict[str, str] | None = None) -> None:
    references = references or {}
    value = {
        "roles": {
            "role_a": {
                "display_name": "角色甲",
                "first_episode": 1,
                "reference_file": references.get("role_a", ""),
                "reference_url": "",
                "identity_dna": "long narrow face",
                "costume": "dark official robe",
                "archetype": "strategist",
                "stages": {
                    "prime": {
                        "label": "壮年",
                        "age": "mid 40s",
                        "prompt": "mid 40s, calm gaze",
                    }
                },
            },
            "role_b": {
                "display_name": "角色乙",
                "first_episode": 2,
                "reference_file": "",
                "reference_url": "",
                "identity_dna": "round face",
                "costume": "red palace robe",
                "archetype": "empress",
                "stages": {
                    "prime": {
                        "label": "皇后",
                        "age": "late 20s",
                        "prompt": "late 20s, composed gaze",
                    }
                },
            },
        }
    }
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


class ReferenceCharacterSpecTests(unittest.TestCase):
    def test_resolves_portrait_and_description_only_paths(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            portrait = root / "portrait.jpg"
            portrait.write_bytes(b"portrait")
            source_bible = root / "source.json"
            local_bible = root / "local.json"
            write_bible(
                source_bible,
                references={"role_a": str(portrait)},
            )
            write_bible(local_bible)

            specs = module.resolve_sample_specs(
                ["role_a_prime", "role_b_prime"],
                figure_bible=local_bible,
                portrait_bible=source_bible,
            )

        self.assertEqual(specs[0].reference_portrait, portrait.resolve())
        self.assertIsNone(specs[1].reference_portrait)
        self.assertEqual(specs[0].role_id, "role_a")
        self.assertEqual(specs[1].role_id, "role_b")

    def test_head_candidates_are_text_only_for_style_unity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            portrait = root / "portrait.jpg"
            portrait.write_bytes(b"portrait")
            specs = [
                module.ReferenceSpec(
                    name="role_a_prime",
                    role_id="role_a",
                    stage_id="prime",
                    reference_portrait=portrait,
                ),
                module.ReferenceSpec(
                    name="role_b_prime",
                    role_id="role_b",
                    stage_id="prime",
                    reference_portrait=None,
                ),
            ]
            rows = {
                "role_a_prime": {
                    "prompt": "head prompt a",
                    "negative_prompt": "negative",
                },
                "role_b_prime": {
                    "prompt": "head prompt b",
                    "negative_prompt": "negative",
                },
            }

            candidates = module.build_head_candidates(specs, rows, count=2)

        self.assertEqual(len(candidates), 4)
        self.assertEqual(candidates[0]["ref_image"], "")
        self.assertEqual(candidates[2]["ref_image"], "")
        self.assertEqual(candidates[0]["size"], "16*9")
        self.assertEqual(candidates[0]["provider"], "lyzm-image")
        self.assertEqual(
            candidates[0]["name"],
            "head_role_a_prime_c01",
        )

    def test_figure_candidates_always_use_selected_head(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            portrait = root / "portrait.jpg"
            head = root / "role_b_prime.png"
            portrait.write_bytes(b"portrait")
            head.write_bytes(b"head")
            specs = [
                module.ReferenceSpec(
                    name="role_a_prime",
                    role_id="role_a",
                    stage_id="prime",
                    reference_portrait=portrait,
                ),
                module.ReferenceSpec(
                    name="role_b_prime",
                    role_id="role_b",
                    stage_id="prime",
                    reference_portrait=None,
                ),
            ]
            rows = {
                "role_a_prime": {
                    "prompt": "figure prompt a",
                    "negative_prompt": "negative",
                },
                "role_b_prime": {
                    "prompt": "figure prompt b",
                    "negative_prompt": "negative",
                },
            }

            candidates = module.build_figure_candidates(
                specs,
                rows,
                selected_heads={
                    "role_a_prime": head,
                    "role_b_prime": head,
                },
                count=1,
            )

        self.assertEqual(candidates[0]["ref_image"], str(head.resolve()))
        self.assertEqual(candidates[1]["ref_image"], str(head.resolve()))
        self.assertEqual(candidates[0]["size"], "9*16")
        self.assertEqual(candidates[0]["provider"], "lyzm-image")

    def test_selection_ranks_identity_then_face_quality(self) -> None:
        best = module.rank_candidates(
            [
                {
                    "name": "a",
                    "accepted": True,
                    "identity_similarity": 0.43,
                    "face_quality": 0.9,
                },
                {
                    "name": "b",
                    "accepted": True,
                    "identity_similarity": 0.51,
                    "face_quality": 0.7,
                },
                {
                    "name": "c",
                    "accepted": False,
                    "identity_similarity": 0.99,
                    "face_quality": 1.0,
                },
            ]
        )

        self.assertEqual(best["name"], "b")


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import unittest

import numpy as np

from scripts import audit_609_v4_issue_semantics as module


class SemanticMarginTests(unittest.TestCase):
    def test_positive_prompt_wins(self) -> None:
        image = np.asarray([1.0, 0.0], dtype=np.float32)
        positive = np.asarray([0.8, 0.2], dtype=np.float32)
        negative = np.asarray([0.2, 0.8], dtype=np.float32)

        self.assertGreater(
            module.semantic_margin(image, positive, negative),
            0,
        )

    def test_negative_prompt_wins(self) -> None:
        image = np.asarray([0.0, 1.0], dtype=np.float32)
        positive = np.asarray([0.8, 0.2], dtype=np.float32)
        negative = np.asarray([0.2, 0.8], dtype=np.float32)

        self.assertLess(
            module.semantic_margin(image, positive, negative),
            0,
        )

    def test_every_review_issue_has_a_semantic_pair(self) -> None:
        self.assertEqual(
            set(module.SEMANTIC_PAIRS),
            {
                "609_s004",
                "609_s005",
                "609_s008",
                "609_s011",
                "609_s012",
                "609_s042",
                "609_s053",
                "609_s059",
                "609_s064",
                "609_s075",
            },
        )


if __name__ == "__main__":
    unittest.main()

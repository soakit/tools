from __future__ import annotations

import unittest

from scripts import approve_v4_video_reviews as module


class ApproveV4VideoReviewsTests(unittest.TestCase):
    def test_pilot_visual_approval_preserves_required_role_samples(self) -> None:
        identity_qa = module.build_visual_identity_qa(
            "609_s021",
            clip_index=6,
            pilot_roles_by_task={
                "609_s021": frozenset({"zeng_xian"}),
            },
        )

        self.assertEqual(identity_qa["status"], "approved")
        self.assertEqual(len(identity_qa["samples"]), 3)
        for sample in identity_qa["samples"]:
            result = sample["result"]
            self.assertEqual(result["status"], "approved")
            self.assertEqual(result["sampled_roles"], ["zeng_xian"])
            self.assertEqual(result["approved_roles"], ["zeng_xian"])
            self.assertEqual(
                [role["role_id"] for role in result["expected_roles"]],
                ["zeng_xian"],
            )


if __name__ == "__main__":
    unittest.main()

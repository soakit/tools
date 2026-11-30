from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path


def load_generator():
    script = Path(__file__).resolve().parents[1] / "scripts" / "generate_continued_srts.py"
    spec = importlib.util.spec_from_file_location("generate_continued_srts", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


generator = load_generator()


class SubtitleSplitTests(unittest.TestCase):
    def test_punctuation_is_never_a_standalone_chunk(self):
        chunks = generator.split_subtitle_chunks("把锦衣卫指挥使陆炳也给拽到了一条船上。")
        self.assertEqual(chunks, ["把锦衣卫指挥使陆炳也给拽到了一条船。", "上。"])

    def test_chunks_do_not_exceed_the_width_limit(self):
        text = "一二三四五六七八九十一二三四五六七八九十一二三四五六七八九十。"
        for chunk in generator.split_subtitle_chunks(text):
            self.assertLessEqual(len(chunk), generator.MAX_SUBTITLE_CHARS)

    def test_timed_cues_preserve_segment_duration_and_order(self):
        start = 1.0
        duration = 6.0
        cues = generator.make_cues("一二三四五六七八九十一二三四五六七八九十。", start, duration)
        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0][0], start)
        self.assertAlmostEqual(cues[-1][1], start + duration, places=12)
        for (_, first_end, _), (second_start, _, _) in zip(cues, cues[1:]):
            self.assertAlmostEqual(first_end, second_start, places=12)


if __name__ == "__main__":
    unittest.main()

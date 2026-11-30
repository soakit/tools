from __future__ import annotations

import unittest
from pathlib import Path

from scripts import batch_render_qa as module


class BatchRenderQATests(unittest.TestCase):
    def test_registry_covers_621_630(self) -> None:
        self.assertTrue(set(range(621, 631)).issubset(module.EPISODES))

    def test_episode_paths_follow_v3_storyboard_convention(self) -> None:
        stem, storyboard, audio, subtitle, output, qa_sheet = module.episode_paths(621)
        self.assertEqual(stem, "第621集_胡宗宪上任")
        self.assertEqual(storyboard.name, "第621集_v3.csv")
        self.assertEqual(audio.suffix, ".wav")
        self.assertEqual(subtitle.suffix, ".srt")
        self.assertEqual(output.suffix, ".mp4")
        self.assertEqual(qa_sheet.parent.name, "reference_381")

    def test_new_episode_inputs_exist(self) -> None:
        for episode in range(621, 631):
            _, storyboard, audio, subtitle, _, _ = module.episode_paths(episode)
            self.assertTrue(storyboard.is_file(), storyboard)
            self.assertTrue(audio.is_file(), audio)
            self.assertTrue(subtitle.is_file(), subtitle)

    def test_probe_parser_reads_required_final_streams(self) -> None:
        output = """
  Duration: 00:08:02.74, start: 0.000000, bitrate: 500 kb/s
  Stream #0:0: Video: h264 (High), yuv420p, 1920x1080, 30 fps, 30 tbr
  Stream #0:1: Audio: aac (LC), 48000 Hz, stereo, fltp, 192 kb/s
"""
        media = module.parse_media_output(output)
        self.assertEqual(media["video_codec"], "h264")
        self.assertEqual((media["width"], media["height"]), (1920, 1080))
        self.assertEqual(media["fps"], 30.0)
        self.assertEqual(media["audio_codec"], "aac")
        self.assertEqual(media["audio_sample_rate_hz"], 48000)
        self.assertAlmostEqual(media["duration_seconds"], 482.74, places=2)

    def test_media_validation_requires_full_hd_h264_and_aac_48k(self) -> None:
        media = {
            "duration_seconds": 482.74,
            "video_codec": "h264",
            "width": 1920,
            "height": 1080,
            "fps": 30.0,
            "audio_codec": "aac",
            "audio_sample_rate_hz": 48000,
        }
        report = module.validate_media(media, 482.74)
        self.assertTrue(report["media_ok"])
        self.assertGreaterEqual(report["duration_delta_seconds"], 0.0)


if __name__ == "__main__":
    unittest.main()

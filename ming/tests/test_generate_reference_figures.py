from __future__ import annotations

import csv
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from scripts import generate_reference_figures as module


def png_bytes(size: tuple[int, int] = (512, 910)) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", size, (157, 156, 150)).save(output, format="PNG")
    return output.getvalue()


class GenerateReferenceFigureTests(unittest.TestCase):
    def test_load_tasks_resolves_head_and_output_paths(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "figures.csv"
            manifest.write_text(
                "name,prompt,size,negative_prompt\n"
                'zhu_yuanzhang_emperor,"full body",9*16,modern\n',
                encoding="utf-8-sig",
            )
            heads = root / "heads"
            heads.mkdir()
            (heads / "zhu_yuanzhang_emperor.png").write_bytes(png_bytes())

            tasks = module.load_tasks(manifest, heads, root / "out")

        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0].name, "zhu_yuanzhang_emperor")
        self.assertEqual(tasks[0].head_path.name, "zhu_yuanzhang_emperor.png")
        self.assertEqual(tasks[0].output.name, "zhu_yuanzhang_emperor.png")

    def test_missing_head_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "figures.csv"
            manifest.write_text(
                "name,prompt,size,negative_prompt\n"
                'missing_role,"full body",9*16,\n',
                encoding="utf-8-sig",
            )
            (root / "heads").mkdir()

            with self.assertRaisesRegex(ValueError, "missing reference head"):
                module.load_tasks(manifest, root / "heads", root / "out")

    def test_reference_prompt_locks_identity_and_full_body(self) -> None:
        prompt = module.reference_prompt("Base prompt.")

        self.assertIn("same adult face", prompt)
        self.assertIn("facial proportions", prompt)
        self.assertIn("single full-body person", prompt)
        self.assertIn("complete head and feet", prompt)

    def test_run_task_writes_normalized_png(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            head = root / "head.png"
            head.write_bytes(png_bytes((1344, 768)))
            output = root / "figure.png"
            task = module.ReferenceFigureTask(
                name="test_role",
                prompt="full body",
                negative_prompt="",
                head_path=head,
                output=output,
            )

            with mock.patch.object(
                module,
                "_request_muse",
                return_value={"data": [{"url": "/v1/media/test.webp"}]},
            ), mock.patch.object(
                module, "_download_media", return_value=png_bytes((1152, 2048))
            ):
                module.run_task(
                    task,
                    api_key="test-key",
                    base_url="http://127.0.0.1:18610",
                    timeout=10,
                    retries=0,
                )

            with Image.open(output) as image:
                self.assertEqual(image.format, "PNG")
                self.assertEqual(image.size, module.OUTPUT_SIZE)

    def test_state_log_records_success_without_prompt_secret(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state.jsonl"
            module.append_state(
                state,
                {
                    "status": "success",
                    "name": "test",
                    "api_key": "should-not-be-written",
                },
            )
            entry = json.loads(state.read_text(encoding="utf-8").strip())

        self.assertNotIn("api_key", entry)
        self.assertEqual(entry["name"], "test")


if __name__ == "__main__":
    unittest.main()

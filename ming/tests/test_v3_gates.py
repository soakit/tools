import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_keyframe(path: Path, index: int = 1) -> None:
    image = Image.new("RGB", (32, 18), (90 + index, 60, 30))
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path)
    image.close()


def write_schema3(path: Path, root: Path, count: int = 60) -> None:
    scenes = []
    generation_scenes = []
    casts = []
    for index in range(1, count + 1):
        scene_id = f"{index:02d}"
        name = f"{scene_id}_scene"
        image = root / "keyframes" / f"{name}.png"
        write_keyframe(image, index)
        scene = {
            "scene_id": scene_id,
            "name": name,
            "path": str(image),
            "sha256": sha(image),
            "reference_sha256": "a" * 64,
            "prompt_sha256": "b" * 64,
            "status": "approved",
            "approval_source": "manual",
        }
        scenes.append(scene)
        generation_scenes.append(dict(scene))
        casts.append(
            {
                "scene_id": scene_id,
                "members": ["zeng_xian"],
                "identity_visibility": "lead",
                "allowed_extra_people": "none",
            }
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    generation_manifest = path.parent / "generation_manifest.json"
    generation_manifest.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "status": "complete",
                "scenes": generation_scenes,
            }
        ),
        encoding="utf-8",
    )
    (root / "scene_casts.json").write_text(
        json.dumps({"schema_version": 1, "scenes": casts}),
        encoding="utf-8",
    )
    path.write_text(
        json.dumps(
            {
                "schema_version": 3,
                "approved_at": "2026-12-03T20:00:00+08:00",
                "identity_manifest_sha256": "e" * 64,
                "generation_manifest_sha256": sha(generation_manifest),
                "qa_implementation_sha256": "d" * 64,
                "scenes": scenes,
            }
        ),
        encoding="utf-8",
    )


class V3GateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from scripts import assemble_video
        from scripts import generate_videos

        cls.assemble_video = assemble_video
        cls.generate_videos = generate_videos

    def test_video_loader_accepts_schema3_without_composite_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            approved = root / "approved.json"
            write_schema3(approved, root)
            document = self.generate_videos._load_approved_keyframes(approved)
            self.assertEqual(document["schema_version"], 3)

    def test_video_loader_accepts_non_sixty_scene_count(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            approved = root / "approved.json"
            write_schema3(approved, root, count=59)
            document = self.generate_videos._load_approved_keyframes(approved)
            self.assertEqual(len(document["scenes"]), 59)

    def test_video_loader_rejects_schema3_without_scenes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            approved = root / "approved.json"
            write_schema3(approved, root, count=0)
            with self.assertRaisesRegex(
                self.generate_videos.VideoGenerationError,
                "nonempty scenes",
            ):
                self.generate_videos._load_approved_keyframes(approved)

    def test_video_loader_rejects_duplicate_schema3_scene_ids(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            approved = root / "approved.json"
            write_schema3(approved, root)
            document = json.loads(approved.read_text(encoding="utf-8"))
            document["scenes"][1]["scene_id"] = document["scenes"][0]["scene_id"]
            approved.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(
                self.generate_videos.VideoGenerationError,
                "duplicate",
            ):
                self.generate_videos._load_approved_keyframes(approved)

    def test_video_c_v3_requires_approved_keyframes(self) -> None:
        with self.assertRaisesRegex(
            self.generate_videos.VideoGenerationError,
            "approved",
        ):
            self.generate_videos._require_approved_keyframes(
                Path("video_C_v3.csv"),
                None,
            )

    def test_assembly_loader_accepts_schema3_without_composite_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            approved = root / "keyframes" / "qa" / "approved.json"
            write_schema3(approved, root)
            loaded = self.assemble_video.load_approved_keyframes(approved)
            self.assertEqual(len(loaded), 60)
            self.assertEqual(
                loaded.generation_manifest_sha256,
                sha(approved.parent / "generation_manifest.json"),
            )
            self.assertEqual(loaded.composite_manifest_sha256, "")


if __name__ == "__main__":
    unittest.main()

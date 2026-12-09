from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any, Mapping


SEMANTIC_PAIRS: dict[str, tuple[str, str]] = {
    "609_s004": (
        "a close-up portrait of the same adult Ming dynasty official with a stable illustrated face",
        "a distorted changing face or photorealistic modern television face",
    ),
    "609_s005": (
        "one Ming dynasty official walking proudly in a spring palace courtyard",
        "two officials plotting in a dark indoor room",
    ),
    "609_s008": (
        "a snowy Ming dynasty border fortress and mountain landscape with clear sky",
        "a distant wildfire with thick black smoke on a battlefield",
    ),
    "609_s011": (
        "Mongol cavalry riding on snow outside a city wall",
        "horses jumping over or crossing through a city wall",
    ),
    "609_s012": (
        "many armored Ming dynasty soldiers assembling in a dense military formation",
        "a few unarmored men standing in an empty camp",
    ),
    "609_s042": (
        "one Ming dynasty official running toward the right side of the frame",
        "an official standing still or running toward the left side of the frame",
    ),
    "609_s053": (
        "an old Ming dynasty official running naturally while carrying a rolled document",
        "a distorted floating body with melting face or broken legs",
    ),
    "609_s059": (
        "one man leaning close and whispering into another man's ear",
        "two men kissing on the mouth or pressing their faces together",
    ),
    "609_s064": (
        "one illustrated hand with five natural fingers pointing at a map",
        "a photorealistic deformed hand with missing or extra fingers",
    ),
    "609_s075": (
        "a rider sitting correctly on a healthy horse galloping in side profile",
        "a deformed horse with extra legs or a rider fused into the horse",
    ),
}


def semantic_margin(
    image_embedding: Any,
    positive_embedding: Any,
    negative_embedding: Any,
) -> float:
    return float(image_embedding @ positive_embedding) - float(
        image_embedding @ negative_embedding
    )


def audit_semantics(
    clip_dir: Path,
    frame_dir: Path,
    model_dir: Path,
    *,
    pairs: Mapping[str, tuple[str, str]] | None = None,
) -> dict[str, Any]:
    try:
        import numpy as np
        import onnxruntime
        from PIL import Image
        from tokenizers import Tokenizer
    except ImportError as error:
        raise RuntimeError(
            "semantic audit requires numpy, onnxruntime, Pillow, and tokenizers"
        ) from error

    selected_pairs = dict(pairs or SEMANTIC_PAIRS)
    tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
    tokenizer.enable_padding(
        length=77,
        pad_id=tokenizer.token_to_id("<|endoftext|>"),
        pad_token="<|endoftext|>",
    )
    tokenizer.enable_truncation(max_length=77)
    text_session = onnxruntime.InferenceSession(
        str(model_dir / "onnx" / "text_model_quantized.onnx"),
        providers=["CPUExecutionProvider"],
    )
    vision_session = onnxruntime.InferenceSession(
        str(model_dir / "onnx" / "vision_model_quantized.onnx"),
        providers=["CPUExecutionProvider"],
    )

    def unit(value: Any) -> Any:
        vector = np.asarray(value, dtype=np.float32)
        return vector / (float(np.linalg.norm(vector)) + 1e-9)

    def text_embedding(prompt: str) -> Any:
        encoded = tokenizer.encode(prompt)
        input_ids = np.asarray([encoded.ids], dtype=np.int64)
        return unit(text_session.run(None, {"input_ids": input_ids})[0][0])

    def image_embedding(path: Path) -> Any:
        with Image.open(path) as source:
            image = source.convert("RGB")
        width, height = image.size
        scale = 224 / min(width, height)
        image = image.resize(
            (round(width * scale), round(height * scale)),
            Image.Resampling.BICUBIC,
        )
        width, height = image.size
        left = (width - 224) // 2
        top = (height - 224) // 2
        image = image.crop((left, top, left + 224, top + 224))
        pixels = np.asarray(image, dtype=np.float32) / 255.0
        pixels = (
            pixels
            - np.asarray(
                [0.48145466, 0.4578275, 0.40821073],
                dtype=np.float32,
            )
        ) / np.asarray(
            [0.26862954, 0.26130258, 0.27577711],
            dtype=np.float32,
        )
        return unit(
            vision_session.run(
                None,
                {"pixel_values": np.transpose(pixels, (2, 0, 1))[None]},
            )[0][0]
        )

    clips: list[dict[str, Any]] = []
    for shot_id, (positive_prompt, negative_prompt) in sorted(selected_pairs.items()):
        clip = clip_dir / f"{shot_id}.mp4"
        frames = sorted(frame_dir.glob(f"{shot_id}_*.jpg"))
        if not clip.is_file():
            clips.append(
                {
                    "shot_id": shot_id,
                    "status": "missing_clip",
                    "path": str(clip),
                }
            )
            continue
        if not frames:
            clips.append(
                {
                    "shot_id": shot_id,
                    "status": "missing_frames",
                    "path": str(clip),
                }
            )
            continue
        positive = text_embedding(positive_prompt)
        negative = text_embedding(negative_prompt)
        margins = [
            semantic_margin(image_embedding(frame), positive, negative)
            for frame in frames
        ]
        mean_margin = sum(margins) / len(margins)
        clips.append(
            {
                "shot_id": shot_id,
                "status": "positive" if mean_margin > 0 else "negative",
                "positive_prompt": positive_prompt,
                "negative_prompt": negative_prompt,
                "frames": len(frames),
                "mean_margin": round(mean_margin, 8),
                "minimum_margin": round(min(margins), 8),
                "maximum_margin": round(max(margins), 8),
                "frame_margins": [round(value, 8) for value in margins],
            }
        )
    ready = all(item["status"] == "positive" for item in clips)
    report = {
        "schema_version": 1,
        "ready": ready,
        "clip_dir": str(clip_dir.resolve()),
        "frame_dir": str(frame_dir.resolve()),
        "checked": len(clips),
        "positive": sum(item["status"] == "positive" for item in clips),
        "clips": clips,
    }
    output = clip_dir / "_semantic_audit.json"
    temporary = output.with_name(f".{output.name}.{os.getpid()}.part")
    temporary.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, output)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Score the ten V4 review repairs against local CLIP prompts."
    )
    parser.add_argument("--clip-dir", type=Path, required=True)
    parser.add_argument("--frame-dir", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    report = audit_semantics(
        args.clip_dir,
        args.frame_dir,
        args.model_dir,
    )
    print(
        json.dumps(
            {
                "ready": report["ready"],
                "checked": report["checked"],
                "positive": report["positive"],
            },
            ensure_ascii=False,
        )
    )
    return 0 if report["ready"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

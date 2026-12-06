from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

_IMPORT_ROOT = Path(__file__).resolve().parents[1]
if str(_IMPORT_ROOT) not in sys.path:
    sys.path.insert(0, str(_IMPORT_ROOT))

try:
    from scripts import assemble_video, generate_videos
except ImportError:  # Direct CLI execution.
    import assemble_video  # type: ignore[no-redef]
    import generate_videos  # type: ignore[no-redef]


MediaProbe = Callable[[Path], Mapping[str, Any]]
IdentityEvaluator = Callable[[generate_videos.VideoTask, Path], Mapping[str, Any]]
StyleEvaluator = Callable[[generate_videos.VideoTask, Path], Mapping[str, Any]]
MIN_STYLE_MARGIN = 0.005
MAX_NEGATIVE_STYLE_FRACTION = 0.15
STYLE_POSITIVE_PROMPT = (
    "Ming dynasty gongbi comic, two-dimensional hand-painted illustration, "
    "fine ink outlines, flat mineral colors, traditional Chinese historical art"
)
STYLE_NEGATIVE_PROMPT = (
    "photorealistic modern television drama, live-action photograph, 3D CGI, "
    "video game render, plastic skin"
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def current_review_frames(
    frame_dir: Path,
    clip: Path,
    name: str,
) -> list[Path]:
    clip_hash = _sha256(clip)[:12]
    return sorted(frame_dir.glob(f"{name}_{clip_hash}_*.jpg"))


def classify_identity_issues(
    status: str,
    issues: Sequence[str],
    *,
    samples: Sequence[Mapping[str, Any]] = (),
) -> tuple[bool, list[str]]:
    values = [str(item) for item in issues]
    if status == "approved" and not values:
        return False, []
    if not values:
        values = [f"identity_status:{status or 'missing'}"]
    hard_markers = ("wrong_role", "extra_face")
    hard_issues = [
        value
        for value in values
        if any(marker in value for marker in hard_markers)
    ]
    isolated_extra_face = (
        values == ["sampled:too_many_faces"]
        and any(
            isinstance(sample, Mapping)
            and sample.get("status") == "approved"
            for sample in samples
        )
    )
    if (
        "sampled:too_many_faces" in values
        and "approved:too_many_faces" not in values
        and not isolated_extra_face
    ):
        hard_issues.append("sampled:too_many_faces")
    detection_only = all(
        (
            "missing_role" in value
            or "role_count_mismatch" in value
            or "role_set_mismatch" in value
            or "role_prominence_mismatch" in value
            or "keyframe_composition_drift" in value
            or (
                "too_many_faces" in value
                and "approved:too_many_faces" in values
            )
            or value.startswith("identity_status:review_required")
            or isolated_extra_face
        )
        for value in values
    )
    if detection_only and not hard_issues:
        return True, ["identity_detection_limited"]
    return False, values


def summarize_style_margins(
    margins: Sequence[float],
    *,
    minimum_mean: float = MIN_STYLE_MARGIN,
    maximum_negative_fraction: float = MAX_NEGATIVE_STYLE_FRACTION,
) -> dict[str, Any]:
    values = [float(value) for value in margins]
    if not values:
        return {
            "status": "rejected",
            "issues": ["style_samples_missing"],
            "mean_margin": None,
            "minimum_margin": None,
            "samples": 0,
        }
    mean_margin = sum(values) / len(values)
    minimum_margin = min(values)
    negative_fraction = sum(value < 0 for value in values) / len(values)
    issues = []
    if mean_margin < minimum_mean:
        issues.append("modern_tv_face_style_margin")
    if negative_fraction > maximum_negative_fraction:
        issues.append("modern_tv_style_outlier")
    return {
        "status": "approved" if not issues else "rejected",
        "issues": issues,
        "mean_margin": mean_margin,
        "minimum_margin": minimum_margin,
        "negative_fraction": negative_fraction,
        "samples": len(values),
    }


def _unit_vector(value: Any) -> Any:
    import numpy as np

    vector = np.asarray(value, dtype=np.float32)
    return vector / (float(np.linalg.norm(vector)) + 1e-9)


def build_clip_style_evaluator(
    model_dir: Path,
    frame_dir: Path,
    *,
    minimum_mean: float = MIN_STYLE_MARGIN,
    maximum_negative_fraction: float = MAX_NEGATIVE_STYLE_FRACTION,
) -> StyleEvaluator:
    try:
        import numpy as np
        import onnxruntime
        from PIL import Image
        from tokenizers import Tokenizer
    except ImportError as error:
        raise RuntimeError(
            "local style QA requires numpy, onnxruntime, Pillow, and tokenizers"
        ) from error

    tokenizer_path = model_dir / "tokenizer.json"
    text_model_path = model_dir / "onnx" / "text_model_quantized.onnx"
    vision_model_path = model_dir / "onnx" / "vision_model_quantized.onnx"
    for path in (tokenizer_path, text_model_path, vision_model_path):
        if not path.is_file():
            raise FileNotFoundError(f"local style model is missing: {path}")

    tokenizer = Tokenizer.from_file(str(tokenizer_path))
    tokenizer.enable_padding(
        length=77,
        pad_id=tokenizer.token_to_id("<|endoftext|>"),
        pad_token="<|endoftext|>",
    )
    tokenizer.enable_truncation(max_length=77)
    text_session = onnxruntime.InferenceSession(
        str(text_model_path),
        providers=["CPUExecutionProvider"],
    )
    vision_session = onnxruntime.InferenceSession(
        str(vision_model_path),
        providers=["CPUExecutionProvider"],
    )

    def text_embedding(prompt: str) -> Any:
        encoded = tokenizer.encode(prompt)
        input_ids = np.asarray([encoded.ids], dtype=np.int64)
        return _unit_vector(
            text_session.run(None, {"input_ids": input_ids})[0][0]
        )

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
        return _unit_vector(
            vision_session.run(
                None,
                {"pixel_values": np.transpose(pixels, (2, 0, 1))[None]},
            )[0][0]
        )

    positive = text_embedding(STYLE_POSITIVE_PROMPT)
    negative = text_embedding(STYLE_NEGATIVE_PROMPT)

    def evaluate(
        task: generate_videos.VideoTask,
        _clip: Path,
    ) -> dict[str, Any]:
        frames = current_review_frames(frame_dir, _clip, task.name)
        margins = []
        samples = []
        for frame in frames:
            embedding = image_embedding(frame)
            positive_similarity = float(embedding @ positive)
            negative_similarity = float(embedding @ negative)
            margin = positive_similarity - negative_similarity
            margins.append(margin)
            samples.append(
                {
                    "frame": str(frame),
                    "positive_similarity": positive_similarity,
                    "negative_similarity": negative_similarity,
                    "margin": margin,
                }
            )
        result = summarize_style_margins(
            margins,
            minimum_mean=minimum_mean,
            maximum_negative_fraction=maximum_negative_fraction,
        )
        result["samples"] = samples
        result["positive_prompt"] = STYLE_POSITIVE_PROMPT
        result["negative_prompt"] = STYLE_NEGATIVE_PROMPT
        return result

    return evaluate


def _clip_duration(media: Mapping[str, Any]) -> float:
    raw_value = media.get("format", {}).get("duration")
    try:
        return float(raw_value)
    except (TypeError, ValueError) as error:
        raise ValueError("media duration is unreadable") from error


def audit_pool(
    tasks: Sequence[generate_videos.VideoTask],
    identity_evaluator: IdentityEvaluator,
    *,
    media_probe: MediaProbe = assemble_video.probe_media,
    style_evaluator: StyleEvaluator | None = None,
) -> dict[str, Any]:
    clips: list[dict[str, Any]] = []
    for task in tasks:
        issues: list[str] = []
        identity_detection_limited = False
        media: dict[str, Any] = {}
        identity: dict[str, Any] = {}
        style: dict[str, Any] = {}
        duration: float | None = None
        clip = task.output
        if not clip.is_file() or clip.stat().st_size < 1024:
            issues.append("media_missing_or_too_small")
        else:
            try:
                media = dict(media_probe(clip))
                streams = media.get("streams")
                if not isinstance(streams, list) or not any(
                    isinstance(stream, Mapping)
                    and stream.get("codec_type") == "video"
                    for stream in streams
                ):
                    issues.append("video_stream_missing")
                duration = _clip_duration(media)
                required = float(task.duration)
                if (
                    duration + assemble_video.API_CLIP_DURATION_TOLERANCE_SEC
                    < required
                ):
                    issues.append(
                        f"duration_too_short:{duration:.3f}<{required:.3f}"
                    )
            except (OSError, ValueError) as error:
                issues.append(f"media_decode_failed:{error}")

        if not issues:
            try:
                identity = dict(identity_evaluator(task, clip))
            except Exception as error:  # The report must retain per-clip failures.
                issues.append(
                    f"identity_qa_error:{type(error).__name__}:{error}"
                )
            else:
                result_status = str(identity.get("status") or "")
                if result_status != "approved":
                    identity_issues = identity.get("issues")
                    values = (
                        [str(item) for item in identity_issues]
                        if isinstance(identity_issues, list)
                        else []
                    )
                    identity_detection_limited, classified = (
                        classify_identity_issues(
                            result_status,
                            values,
                            samples=(
                                identity.get("samples", [])
                                if isinstance(identity.get("samples"), list)
                                else []
                            ),
                        )
                    )
                    issues.extend(classified)

        media_issues = [
            issue
            for issue in issues
            if issue != "identity_detection_limited"
        ]
        if not media_issues and style_evaluator is not None:
            try:
                style = dict(style_evaluator(task, clip))
            except Exception as error:  # The report must retain per-clip failures.
                issues.append(f"style_qa_error:{type(error).__name__}:{error}")
            else:
                result_status = str(style.get("status") or "")
                if result_status != "approved":
                    style_issues = style.get("issues")
                    if isinstance(style_issues, list):
                        issues.extend(str(item) for item in style_issues)
                    if not issues:
                        issues.append(
                            f"style_status:{result_status or 'missing'}"
                        )

        if not issues:
            status = "approved"
        elif identity_detection_limited and not any(
            issue != "identity_detection_limited" for issue in issues
        ):
            status = "review_required"
        else:
            status = "rejected"
        clips.append(
            {
                "name": task.name,
                "status": status,
                "path": str(clip),
                "duration_sec": duration,
                "required_duration_sec": task.duration,
                "issues": list(dict.fromkeys(issues)),
                "identity_detection_limited": identity_detection_limited,
                "media": {
                    "format": media.get("format"),
                    "streams": media.get("streams"),
                },
                "identity": identity,
                "style": style,
            }
        )

    rejected = sum(clip["status"] == "rejected" for clip in clips)
    review_required = sum(
        clip["status"] == "review_required" for clip in clips
    )
    status = (
        "rejected"
        if rejected
        else "review_required"
        if review_required
        else "approved"
    )
    return {
        "schema_version": 1,
        "status": status,
        "summary": {
            "checked": len(clips),
            "approved": len(clips) - rejected - review_required,
            "rejected": rejected,
            "review_required": review_required,
        },
        "clips": clips,
    }


def _atomic_json(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.part")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Audit a 609 V4 video pool before assembly."
    )
    parser.add_argument("--root", type=Path, default=Path("productions/609_quality_v4"))
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--clip-dir", type=Path)
    parser.add_argument("--approved-keyframes", type=Path)
    parser.add_argument("--scene-casts", type=Path)
    parser.add_argument("--identity-manifest", type=Path)
    parser.add_argument("--models-dir", type=Path, default=Path("tmp/identity_models"))
    parser.add_argument("--style-model-dir", type=Path)
    parser.add_argument("--review-frame-dir", type=Path)
    parser.add_argument("--output", type=Path)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    manifest = args.manifest or args.root / "video_A_v4.csv"
    clip_dir = args.clip_dir or args.root / "video_api" / "A"
    approved_keyframes = (
        args.approved_keyframes
        or args.root / "keyframes" / "qa" / "approved_keyframes_v3.json"
    )
    output = args.output or clip_dir / "_video_pool_audit.json"
    try:
        tasks = generate_videos._gate_approved_tasks(
            generate_videos.load_tasks(manifest, clip_dir),
            approved_keyframes,
        )
        evaluator = generate_videos._build_default_identity_evaluator(
            tasks,
            approved_keyframes,
            scene_casts_path=args.scene_casts,
            identity_manifest=args.identity_manifest,
            model_dir=args.models_dir,
        )
        style_evaluator = None
        if args.style_model_dir is not None:
            style_evaluator = build_clip_style_evaluator(
                args.style_model_dir,
                args.review_frame_dir or clip_dir / f"review_frames_{manifest.stem}",
            )
        report = audit_pool(
            tasks,
            evaluator,
            style_evaluator=style_evaluator,
        )
        _atomic_json(output, report)
    except Exception as error:
        print(f"error: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print(json.dumps({**report["summary"], "report": str(output)}, ensure_ascii=False))
    return 0 if report["status"] == "approved" else 2


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import imageio_ffmpeg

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
MotionProbe = Callable[[Path], Mapping[str, Any]]
MIN_STYLE_MARGIN = 0.005
MAX_NEGATIVE_STYLE_FRACTION = 0.15
MIN_MOTION_MEAN_DIFF = 1.0
MAX_NEAR_STATIC_SECONDS = 0.5
MOTION_SAMPLE_FPS = 2
MOTION_SAMPLE_WIDTH = 96
MOTION_SAMPLE_HEIGHT = 54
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


def ensure_review_frames(
    frame_dir: Path,
    task: generate_videos.VideoTask,
    extractor: Callable[[Path, Path, Path], Sequence[Path]] | None = None,
) -> list[Path]:
    frames = current_review_frames(frame_dir, task.output, task.name)
    if len(frames) == 9:
        return frames
    if extractor is None:
        from scripts import build_video_review_contacts

        extractor = build_video_review_contacts.extract_review_samples
    extractor(task.output, task.ref_image, frame_dir)
    return current_review_frames(frame_dir, task.output, task.name)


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
        frames = ensure_review_frames(frame_dir, task)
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


def _parse_size(value: object) -> tuple[int, int]:
    match = re.fullmatch(r"\s*(\d+)x(\d+)\s*", str(value or ""))
    if match is None:
        raise ValueError(f"invalid requested video size: {value!r}")
    width, height = (int(part) for part in match.groups())
    if width <= 0 or height <= 0:
        raise ValueError(f"invalid requested video size: {value!r}")
    return width, height


def probe_motion(path: Path) -> dict[str, Any]:
    try:
        import numpy as np
    except ImportError as error:
        raise RuntimeError("motion QA requires numpy") from error
    completed = subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-v",
            "error",
            "-i",
            str(path),
            "-vf",
            (
                f"fps={MOTION_SAMPLE_FPS},"
                f"scale={MOTION_SAMPLE_WIDTH}:{MOTION_SAMPLE_HEIGHT},"
                "format=gray"
            ),
            "-f",
            "rawvideo",
            "-",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if completed.returncode:
        raise ValueError(
            "motion probe failed: "
            + completed.stderr.decode("utf-8", errors="replace")[-1000:]
        )
    frame_size = MOTION_SAMPLE_WIDTH * MOTION_SAMPLE_HEIGHT
    raw = np.frombuffer(completed.stdout, dtype=np.uint8)
    if len(raw) < frame_size * 2 or len(raw) % frame_size:
        raise ValueError("motion probe produced too few decoded frames")
    frames = raw.reshape((-1, MOTION_SAMPLE_HEIGHT, MOTION_SAMPLE_WIDTH))
    differences = np.abs(
        np.diff(frames.astype(np.int16), axis=0)
    ).mean(axis=(1, 2))
    near_static = differences < MIN_MOTION_MEAN_DIFF
    streak = 0
    longest = 0
    for value in near_static:
        streak = streak + 1 if value else 0
        longest = max(longest, streak)
    return {
        "frames": len(frames),
        "mean_diff": round(float(differences.mean()), 4),
        "median_diff": round(float(np.median(differences)), 4),
        "p10_diff": round(float(np.percentile(differences, 10)), 4),
        "near_static_fraction": round(float(near_static.mean()), 4),
        "longest_near_static_sec": round(
            longest / MOTION_SAMPLE_FPS,
            3,
        ),
    }


def audit_pool(
    tasks: Sequence[generate_videos.VideoTask],
    identity_evaluator: IdentityEvaluator,
    *,
    media_probe: MediaProbe = assemble_video.probe_media,
    style_evaluator: StyleEvaluator | None = None,
    motion_probe: MotionProbe | None = None,
    min_motion_mean_diff: float = MIN_MOTION_MEAN_DIFF,
    max_near_static_seconds: float = MAX_NEAR_STATIC_SECONDS,
    allow_static_shots: set[str] | None = None,
) -> dict[str, Any]:
    if min_motion_mean_diff < 0:
        raise ValueError("min_motion_mean_diff must not be negative")
    if max_near_static_seconds < 0:
        raise ValueError("max_near_static_seconds must not be negative")
    allowed_static = set(allow_static_shots or ())
    output_hashes: dict[str, str] = {}
    names_by_hash: dict[str, list[str]] = {}
    for task in tasks:
        clip = task.output
        if not clip.is_file() or clip.stat().st_size < 1024:
            continue
        digest = _sha256(clip)
        output_hashes[task.name] = digest
        names_by_hash.setdefault(digest, []).append(task.name)

    clips: list[dict[str, Any]] = []
    for task in tasks:
        issues: list[str] = []
        identity_detection_limited = False
        media: dict[str, Any] = {}
        identity: dict[str, Any] = {}
        style: dict[str, Any] = {}
        motion: dict[str, Any] = {}
        duration: float | None = None
        clip = task.output
        digest = output_hashes.get(task.name)
        duplicate_names = sorted(
            name
            for name in names_by_hash.get(digest or "", [])
            if name != task.name
        )
        if not clip.is_file() or clip.stat().st_size < 1024:
            issues.append("media_missing_or_too_small")
        else:
            if duplicate_names and digest is not None:
                issues.append(
                    "duplicate_output_sha256:"
                    + ",".join(duplicate_names)
                    + f":{digest}"
                )
            try:
                media = dict(media_probe(clip))
                streams = media.get("streams")
                video_stream = next(
                    (
                        stream
                        for stream in streams
                        if isinstance(stream, Mapping)
                        and stream.get("codec_type") == "video"
                    ),
                    None,
                ) if isinstance(streams, list) else None
                if video_stream is None:
                    issues.append("video_stream_missing")
                else:
                    try:
                        actual_width = int(video_stream.get("width"))
                        actual_height = int(video_stream.get("height"))
                        required_width, required_height = _parse_size(task.size)
                    except (TypeError, ValueError):
                        issues.append("source_resolution_missing")
                    else:
                        if (
                            actual_width < required_width
                            or actual_height < required_height
                        ):
                            issues.append(
                                "resolution_below_contract:"
                                f"{actual_width}x{actual_height}<"
                                f"{required_width}x{required_height}"
                            )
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

        if (
            not issues
            and motion_probe is not None
            and task.name not in allowed_static
        ):
            try:
                motion = dict(motion_probe(clip))
            except Exception as error:
                issues.append(
                    f"motion_probe_error:{type(error).__name__}:{error}"
                )
            else:
                try:
                    mean_diff = float(motion["mean_diff"])
                    longest_static = float(
                        motion["longest_near_static_sec"]
                    )
                except (KeyError, TypeError, ValueError):
                    issues.append("motion_metrics_invalid")
                else:
                    if mean_diff < min_motion_mean_diff:
                        issues.append(
                            "motion_below_floor:"
                            f"{mean_diff:.4f}<{min_motion_mean_diff:.4f}"
                        )
                    if longest_static > max_near_static_seconds:
                        issues.append(
                            "freeze_too_long:"
                            f"{longest_static:.3f}s>"
                            f"{max_near_static_seconds:.3f}s"
                        )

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
                "sha256": digest,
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
                "motion": motion,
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
        description="Audit an approved video pool before assembly."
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
    parser.add_argument(
        "--min-motion-mean-diff",
        type=float,
        default=MIN_MOTION_MEAN_DIFF,
    )
    parser.add_argument(
        "--max-near-static-sec",
        type=float,
        default=MAX_NEAR_STATIC_SECONDS,
    )
    parser.add_argument(
        "--allow-static-shot",
        action="append",
        default=[],
    )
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
            motion_probe=probe_motion,
            style_evaluator=style_evaluator,
            min_motion_mean_diff=args.min_motion_mean_diff,
            max_near_static_seconds=args.max_near_static_sec,
            allow_static_shots=set(args.allow_static_shot),
        )
        _atomic_json(output, report)
    except Exception as error:
        print(f"error: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print(json.dumps({**report["summary"], "report": str(output)}, ensure_ascii=False))
    return 0 if report["status"] == "approved" else 2


if __name__ == "__main__":
    raise SystemExit(main())

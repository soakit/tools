from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BASE_DIR = ROOT / "srts_continued_audio"
DEFAULT_AUDIO_DIR = BASE_DIR / "audio"
DEFAULT_QA_DIR = BASE_DIR / "qa"
DEFAULT_TEXT_DIR = ROOT / "srts_continued"
DEFAULT_OUTPUT_DIR = BASE_DIR / "srts"
SEGMENT_GAP_SECONDS = 0.3
MAX_SUBTITLE_CHARS = 18
CHARS_PER_SECOND = 3.86
CLAUSE_RE = re.compile(r"[^，。！？；：…]+[，。！？；：…]*")


def format_timestamp(seconds: float) -> str:
    total_ms = max(0, round(seconds * 1000))
    hours, remainder = divmod(total_ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def split_subtitle_chunks(text: str) -> list[str]:
    clauses = [match.group(0) for match in CLAUSE_RE.finditer(text) if match.group(0)]
    if not clauses:
        return [text] if text else []

    chunks: list[str] = []
    buffer = ""
    for clause in clauses:
        punctuation_match = re.search(r"[，。！？；：…]+$", clause)
        punctuation = punctuation_match.group(0) if punctuation_match else ""
        body = clause[: -len(punctuation)] if punctuation else clause
        if not body:
            continue
        if len(clause) > MAX_SUBTITLE_CHARS:
            if buffer:
                chunks.append(buffer)
                buffer = ""
            body_limit = max(1, MAX_SUBTITLE_CHARS - len(punctuation))
            pieces = [body[i : i + body_limit] for i in range(0, len(body), body_limit)]
            chunks.extend(piece + punctuation for piece in pieces)
            continue
        if len(buffer) + len(clause) <= MAX_SUBTITLE_CHARS:
            buffer += clause
        else:
            chunks.append(buffer)
            buffer = clause
    if buffer:
        chunks.append(buffer)
    return chunks


def make_cues(text: str, start: float, duration: float) -> list[tuple[float, float, str]]:
    chunks = split_subtitle_chunks(text)
    if not chunks:
        return []
    if len(chunks) == 1:
        return [(start, start + duration, chunks[0])]

    total_seconds = sum(len(chunk) / CHARS_PER_SECOND for chunk in chunks)
    segment_start = start
    elapsed_seconds = 0.0
    cues = []
    for chunk in chunks:
        cue_start = segment_start + duration * elapsed_seconds / total_seconds
        elapsed_seconds += len(chunk) / CHARS_PER_SECOND
        cue_end = segment_start + duration * elapsed_seconds / total_seconds
        cues.append((cue_start, cue_end, chunk))
    return cues


def load_text_stem_map(text_dir: Path) -> dict[str, Path]:
    return {path.stem: path for path in sorted(text_dir.glob("*.txt"))}


def write_srt(cues: list[tuple[float, float, str]], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as output:
        for index, (start, end, text) in enumerate(cues, start=1):
            output.write(f"{index}\n{format_timestamp(start)} --> {format_timestamp(end)}\n{text}\n\n")


def generate_all(audio_dir: Path, qa_dir: Path, text_dir: Path, output_dir: Path, force: bool) -> int:
    audio_by_stem = {path.stem: path for path in sorted(audio_dir.glob("*.wav"))}
    qa_by_stem = {path.stem: path for path in sorted(qa_dir.glob("*.json"))}
    text_by_stem = load_text_stem_map(text_dir)
    stems = sorted(set(audio_by_stem) | set(qa_by_stem) | set(text_by_stem))
    missing_audio = sorted(stem for stem in stems if stem not in audio_by_stem)
    missing_qa = sorted(stem for stem in stems if stem not in qa_by_stem)
    missing_text = sorted(stem for stem in stems if stem not in text_by_stem)

    if missing_audio or missing_qa or missing_text:
        report = {"status": "incomplete", "missing_audio": missing_audio, "missing_qa": missing_qa, "missing_text": missing_text}
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif force:
        print("Regenerating all subtitles.")
    else:
        print("All source sets are complete.")

    generated = 0
    for stem in stems:
        if stem not in audio_by_stem or stem not in qa_by_stem:
            continue
        output_path = output_dir / f"{stem}.srt"
        if output_path.exists() and not force:
            continue

        qa = json.loads(qa_by_stem[stem].read_text(encoding="utf-8-sig"))
        rows = qa["results"]
        expected_gap = SEGMENT_GAP_SECONDS * (len(rows) - 1)
        row_duration = sum(float(row["duration"]) for row in rows)
        actual_duration = float(qa["duration"])
        if abs(row_duration + expected_gap - actual_duration) > 0.002:
            raise ValueError(
                f"Invalid timeline model for {stem}: rows={row_duration:.3f}, "
                f"expected={row_duration + expected_gap:.3f}, actual={actual_duration:.3f}"
            )

        cursor = 0.0
        cues = []
        for row in rows:
            duration = float(row["duration"])
            cues.extend(make_cues(row["text"], cursor, duration))
            cursor += duration + SEGMENT_GAP_SECONDS
        cues[-1] = (cues[-1][0], actual_duration, cues[-1][2])
        write_srt(cues, output_path)
        generated += 1

    manifest = {
        "status": "completed" if not (missing_audio or missing_qa or missing_text) else "incomplete",
        "generated": generated,
        "audio_count": len(audio_by_stem),
        "qa_count": len(qa_by_stem),
        "text_count": len(text_by_stem),
        "missing_audio": missing_audio,
        "missing_qa": missing_qa,
        "missing_text": missing_text,
        "segment_gap_seconds": SEGMENT_GAP_SECONDS,
        "max_subtitle_chars": MAX_SUBTITLE_CHARS,
    }
    (output_dir / "_generation_report.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    print(f"Generated {generated} SRT files in {output_dir}")
    if missing_audio:
        print(f"Missing audio: {', '.join(missing_audio)}")
    return 0 if not missing_audio else 2


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate subtitles from TTS QA duration manifests.")
    parser.add_argument("--audio-dir", type=Path, default=DEFAULT_AUDIO_DIR)
    parser.add_argument("--qa-dir", type=Path, default=DEFAULT_QA_DIR)
    parser.add_argument("--text-dir", type=Path, default=DEFAULT_TEXT_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    return generate_all(args.audio_dir, args.qa_dir, args.text_dir, args.output_dir, args.force)


if __name__ == "__main__":
    raise SystemExit(main())

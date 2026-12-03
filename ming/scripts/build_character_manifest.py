from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BIBLE = ROOT / "character_refs" / "_character_bible.json"
DEFAULT_OUTPUT = ROOT / "ai_manifests" / "character_reference_heads.csv"
DEFAULT_REPORT = ROOT / "character_refs" / "_character_manifest_report.json"
DEFAULT_HEAD_DIR = ROOT / "assets" / "character_heads"
MAX_PROMPT_CHARS = 500
MAX_NEGATIVE_PROMPT_CHARS = 200
DANGLING_WORDS = {
    "a",
    "an",
    "and",
    "as",
    "at",
    "beneath",
    "by",
    "dark",
    "deep",
    "for",
    "from",
    "in",
    "of",
    "on",
    "or",
    "over",
    "plain",
    "the",
    "to",
    "under",
    "when",
    "with",
}
PORTRAIT_NEGATIVE = (
    "chibi, kawaii, child proportions, modern anime, 3D render, photorealistic, "
    "plastic skin, white background, pale background, text, watermark, logo, "
    "extra people, duplicate faces, malformed hands"
)
REQUIRED_ROLE_FIELDS = {
    "display_name",
    "first_episode",
    "reference_status",
    "reference_file",
    "reference_url",
    "identity_dna",
    "costume",
    "archetype",
    "stages",
}
REQUIRED_STAGE_FIELDS = {"label", "age", "prompt"}


def load_bible(path: Path = DEFAULT_BIBLE) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    validate_bible(data, path.parent.parent)
    return data


def validate_bible(data: dict[str, Any], root: Path = ROOT) -> None:
    errors: list[str] = []
    if data.get("schema_version") != 2:
        errors.append("schema_version must be 2")
    style = data.get("style")
    if not isinstance(style, dict) or not style.get("positive") or not style.get("negative"):
        errors.append("style.positive and style.negative are required")
    roles = data.get("roles")
    if not isinstance(roles, dict) or not roles:
        errors.append("roles must be a non-empty object")
        roles = {}
    batch = data.get("batch")
    batch_start = batch.get("start_episode") if isinstance(batch, dict) else None
    if not isinstance(batch_start, int):
        errors.append("batch.start_episode must be an integer")
        batch_start = 1
    seen_names: dict[str, str] = {}
    for role_id, role in roles.items():
        prefix = f"roles.{role_id}"
        missing = REQUIRED_ROLE_FIELDS - role.keys()
        if missing:
            errors.append(f"{prefix} missing fields: {', '.join(sorted(missing))}")
            continue
        first_episode = role["first_episode"]
        if not isinstance(first_episode, int) or first_episode < batch_start:
            errors.append(
                f"{prefix}.first_episode must be an integer >= {batch_start}"
            )
        display_name = role["display_name"]
        if display_name in seen_names:
            errors.append(
                f"duplicate display_name {display_name!r}: "
                f"{seen_names[display_name]} and {role_id}"
            )
        seen_names[display_name] = role_id
        reference_file = role["reference_file"]
        if reference_file and not (root / reference_file).is_file():
            errors.append(f"{prefix}.reference_file does not exist: {reference_file}")
        stages = role["stages"]
        if not isinstance(stages, dict) or not stages:
            errors.append(f"{prefix}.stages must be a non-empty object")
            continue
        for stage_id, stage in stages.items():
            stage_missing = REQUIRED_STAGE_FIELDS - stage.keys()
            if stage_missing:
                errors.append(
                    f"{prefix}.stages.{stage_id} missing fields: "
                    f"{', '.join(sorted(stage_missing))}"
                )
    if errors:
        raise ValueError("invalid character bible:\n- " + "\n- ".join(errors))


def _sentence(text: str) -> str:
    value = text.strip()
    return value if value.endswith((".", "!", "?")) else value + "."


def _clip_words(text: str, max_chars: int) -> str:
    value = " ".join(text.split())
    if len(value) <= max_chars:
        return value

    clauses = [clause.strip() for clause in value.split(",")]
    if len(clauses) > 1:
        kept: list[str] = []
        for clause in clauses:
            candidate = ", ".join([*kept, clause])
            if len(candidate) > max_chars:
                break
            kept.append(clause)
        if kept:
            return ", ".join(kept).rstrip(" ,;:")

    clipped = value[:max_chars].rsplit(" ", 1)[0].rstrip(" ,;:")
    words = clipped.split()
    while words and words[-1].lower().strip(" ,;:") in DANGLING_WORDS:
        words.pop()
    return " ".join(words) or value[:max_chars].rstrip(" ,;:")


def compose_head_prompt(data: dict[str, Any], role_id: str, stage_id: str) -> str:
    role = data["roles"][role_id]
    stage = role["stages"][stage_id]
    latin_name = " ".join(part.capitalize() for part in role_id.split("_"))

    def render(
        identity_budget: int, stage_budget: int, costume_budget: int
    ) -> str:
        sections = [
            f"Ming historical 2D animation bust portrait of {latin_name}.",
            f"Face: {_sentence(_clip_words(role['identity_dna'], identity_budget))}",
            f"Age: {_sentence(_clip_words(stage['prompt'], stage_budget))}",
            f"Costume: {_sentence(_clip_words(role['costume'], costume_budget))}",
            "Style: ink-cel lines, flat gouache, aged paper, adult caricature.",
            "Composition: centered bust, flat very dark cinnabar ground, one person, no text.",
        ]
        return " ".join(sections)

    identity_budget = 145
    stage_budget = 80
    costume_budget = 92
    prompt = render(identity_budget, stage_budget, costume_budget)
    while len(prompt) > MAX_PROMPT_CHARS:
        if identity_budget > 110:
            identity_budget -= 5
        elif stage_budget > 65:
            stage_budget -= 5
        elif costume_budget > 75:
            costume_budget -= 5
        else:
            break
        prompt = render(identity_budget, stage_budget, costume_budget)
    if len(prompt) > MAX_PROMPT_CHARS:
        raise ValueError(
            f"portrait prompt exceeds {MAX_PROMPT_CHARS} characters: "
            f"{role_id}_{stage_id} ({len(prompt)})"
        )
    return prompt


def build_rows(data: dict[str, Any]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for role_id, role in data["roles"].items():
        for stage_id in role["stages"]:
            rows.append(
                {
                    "name": f"{role_id}_{stage_id}",
                    "prompt": compose_head_prompt(data, role_id, stage_id),
                    "size": "16*9",
                    "negative_prompt": PORTRAIT_NEGATIVE,
                }
            )
    return rows


def write_manifest(rows: list[dict[str, str]], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = ["name", "prompt", "size", "negative_prompt"]
    with output.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def build_report(
    data: dict[str, Any],
    rows: list[dict[str, str]],
    *,
    heads_dir: Path = DEFAULT_HEAD_DIR,
) -> dict[str, Any]:
    referenced = [
        role_id
        for role_id, role in data["roles"].items()
        if role["reference_file"]
    ]
    expected_head_files = [f"{row['name']}.png" for row in rows]
    rendered_head_files = [
        name
        for name in expected_head_files
        if (heads_dir / name).is_file()
    ]
    missing_head_files = [
        name for name in expected_head_files if name not in rendered_head_files
    ]
    return {
        "schema_version": data["schema_version"],
        "style": data["style"]["label"],
        "batch": data.get("batch"),
        "role_count": len(data["roles"]),
        "stage_count": len(rows),
        "first_episode": min(role["first_episode"] for role in data["roles"].values()),
        "last_first_episode": max(
            role["first_episode"] for role in data["roles"].values()
        ),
        "roles": list(data["roles"]),
        "confirmed_reference_roles": referenced,
        "expected_head_count": len(expected_head_files),
        "rendered_head_count": len(rendered_head_files),
        "rendered_head_files": rendered_head_files,
        "missing_head_files": missing_head_files,
        "missing_entries": [
            role_id
            for role_id, role in data["roles"].items()
            if any(
                not (heads_dir / f"{role_id}_{stage_id}.png").is_file()
                for stage_id in role["stages"]
            )
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate the character bible and build its image manifest."
    )
    parser.add_argument("--bible", type=Path, default=DEFAULT_BIBLE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--heads-dir", type=Path, default=DEFAULT_HEAD_DIR)
    parser.add_argument("--check", action="store_true", help="Validate without writing files")
    args = parser.parse_args()

    data = load_bible(args.bible)
    rows = build_rows(data)
    report = build_report(data, rows, heads_dir=args.heads_dir)
    if not args.check:
        write_manifest(rows, args.output)
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    print(
        json.dumps(
            {
                "roles": report["role_count"],
                "stages": report["stage_count"],
                "rendered_heads": report["rendered_head_count"],
                "missing_heads": len(report["missing_head_files"]),
                "manifest": None if args.check else str(args.output),
                "report": None if args.check else str(args.report),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

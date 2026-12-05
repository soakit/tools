from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any, Sequence


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = (
    ROOT / "productions" / "609_quality_v3" / "identity_rebuild"
)
STYLE_EXEMPLAR = "assets/character_heads/hu_zongxian_prime.png"
DEFAULT_REBUILD_ROLES = (
    "yan_song",
    "zhang_cong",
    "jiajing",
    "xia_yan",
    "zeng_xian",
    "lu_bing",
)
NEGATIVE_SUFFIX = (
    "multiple people, duplicate faces, collage, text, watermark, logo, "
    "modern clothing"
)
ROLE_SPECS: dict[str, dict[str, str]] = {
    "yan_song": {
        "prompt": (
            "Use [image1] as the exact historical identity reference for Yan "
            "Song. Preserve the source portrait's exact facial geometry: long "
            "gaunt face, hollow temples, narrow jaw, high thin brows, narrow "
            "eyes, long nose, downturned mouth, beard pattern and headwear "
            "relationships. Change only the rendering medium to 609 animation: "
            "dense tapered ink contours, flat-gouache fill, restrained Ming "
            "mineral palette, subtle paper grain, adult caricature. Replace the "
            "paper background with a flat dark neutral background. Centered "
            "front bust, one person, no text."
        ),
        "negative": (
            "young, round face, broad jaw, thick brows, heavy beard, "
            "yellow robe, armor"
        ),
        "source": "character_refs/yan_song_portrait.jpg",
        "reference": "character_refs/yan_song_headref.jpg",
    },
    "zhang_cong": {
        "prompt": (
            "Use [image1] as the exact historical identity reference for Zhang "
            "Cong. Preserve the source portrait's exact facial geometry: high "
            "broad forehead, long face with compact chin, thick straight brows, "
            "wider-set narrow eyes, full cheekbones, straight medium nose, "
            "firm mouth, moustache and beard pattern, and official headwear. "
            "Change only the rendering medium to 609 animation: dense tapered "
            "ink contours, flat-gouache fill, restrained Ming mineral palette, "
            "subtle paper grain, adult caricature. Replace the paper background "
            "with a flat dark neutral background. Centered front bust, one "
            "person, no text."
        ),
        "negative": (
            "gaunt cheeks, pointed chin, long beard, red robe, "
            "imperial robe, armor"
        ),
        "source": "character_refs/zhang_cong_portrait.jpg",
        "reference": "character_refs/zhang_cong_headref.jpg",
    },
    "jiajing": {
        "prompt": (
            "Use [image1] as the exact official historical identity reference "
            "for Emperor Jiajing. Preserve the source portrait's exact facial "
            "geometry: narrow oval face, high forehead, softly tapered lower "
            "face, level narrow eyes, straight medium nose, thin moustache and "
            "short pointed goatee, plus the imperial cap and robe relationship. "
            "Change only the rendering medium to 609 animation: dense tapered "
            "ink contours, flat-gouache fill, restrained Ming mineral palette, "
            "subtle paper grain, adult caricature. Replace the palace "
            "background with a flat dark neutral background. Centered front "
            "bust, one person, no text."
        ),
        "negative": (
            "square jaw, thick brows, full beard, official robe, armor"
        ),
        "source": "character_refs/jiajing_portrait.jpg",
        "reference": "character_refs/jiajing_headref.jpg",
    },
    "xia_yan": {
        "prompt": (
            "Ming historical 2D animation identity bust portrait of Xia Yan. "
            "Structured identity card: long dignified rectangular face, strong "
            "brow ridge, direct deep-set eyes, prominent straight nose, square "
            "chin, trim iron-grey moustache and narrow grey beard, rigid upright "
            "neck. Black gauze cap and dark-red senior-official robe. He must "
            "not resemble Yan Song's hollow gaunt face or Zhang Cong's compact "
            "chin. Centered front bust, one person, plain dark neutral "
            "background. Ink-cel lines and flat gouache, adult caricature, no "
            "text."
        ),
        "negative": (
            "Yan Song, Zhang Cong, hollow temples, pointed chin, "
            "narrow slanted eyes, blue robe, imperial robe"
        ),
        "reference": "",
    },
    "zeng_xian": {
        "prompt": (
            "Ming historical 2D animation identity bust portrait of Zeng Xian. "
            "Structured identity card: lean rectangular face, straight stern "
            "brows, wide-set clear eyes, high nose bridge, tightly closed mouth, "
            "short black moustache and compact goatee, sun-weathered tan skin, "
            "frontier discipline. Black gauze cap and dark-blue "
            "official-military robe with plain leather belt. He must not resemble "
            "Lu Bing's broad square face or Qiu Luan's soft heavy jowls. "
            "Centered front bust, one person, plain dark neutral background. "
            "Ink-cel lines and flat gouache, adult caricature, no text."
        ),
        "negative": (
            "Lu Bing, Qiu Luan, broad square face, heavy brows, small eyes, "
            "thick moustache, brocade, imperial robe, red robe"
        ),
        "reference": "",
    },
    "lu_bing": {
        "prompt": (
            "Ming historical 2D animation identity bust portrait of Lu Bing. "
            "Structured identity card: strong square face, severe chiseled jaw, "
            "flat cheekbones, heavy straight brows, deep-set small watchful "
            "eyes, broad nose, trimmed moustache, clean chin and disciplined "
            "dangerous bearing. Black embroidered Jinyiwei cap and dark brocade "
            "uniform with narrow metal belt. He must not resemble Qiu Luan's "
            "soft smug jowls or Zeng Xian's lean wide-set-eyed frontier face. "
            "Centered front bust, one person, plain dark neutral background. "
            "Ink-cel lines and flat gouache, adult caricature, no text."
        ),
        "negative": (
            "Qiu Luan, Zeng Xian, soft jowls, smug half-lidded eyes, "
            "lean diamond face, long beard, official robe, imperial robe"
        ),
        "reference": "",
    },
    "chou_luan": {
        "prompt": (
            "Ming historical 2D animation identity bust portrait of Qiu Luan. "
            "Structured identity card: broad round-cornered face with soft heavy "
            "sagging jowls, short broad forehead, short thick slanting brows, "
            "small half-lidded self-satisfied eyes with slightly uneven eyelids, "
            "short broad flat nose, full pouty lips curled in contempt, thick "
            "black moustache and clean chin. Both eyes are clear and sighted. "
            "Short powerful neck, black gauze cap and dark-red military robe "
            "with broad leather belt. He must not resemble Lu Bing's severe "
            "chiseled jaw or Yan Shifan's obese blind-eyed face. Centered front "
            "bust, one person, plain dark neutral background. Ink-cel lines and "
            "flat gouache, adult caricature, no text."
        ),
        "negative": (
            "Lu Bing, Yan Shifan, chiseled severe jaw, deep-set watchful eyes, "
            "blind eye, extreme obesity, gold robe, Jinyiwei brocade"
        ),
        "reference": "",
    },
    "yan_shifan": {
        "prompt": (
            "Ming historical 2D animation identity bust portrait of Yan Shifan. "
            "Structured identity card: extremely broad corpulent round face, "
            "short thick neck, heavy fleshy cheeks, one clouded blind eye and one "
            "narrow cunning eye, short thick brows, broad flat nose, cruel "
            "curling lips and sparse black moustache. Black gauze cap and dark "
            "gold-trimmed robe with jade belt. He must not resemble Qiu Luan's "
            "sighted soft-jowled face, Lu Bing's disciplined square face, or Yan "
            "Song's extremely gaunt face. Centered front bust, one person, plain "
            "dark neutral background. Ink-cel lines and flat gouache, adult "
            "caricature, no text."
        ),
        "negative": (
            "Yan Song, Qiu Luan, Lu Bing, lean angular face, long nose, "
            "symmetrical clear eyes, red official robe, imperial yellow robe, armor"
        ),
        "reference": "",
    },
}


def _manifest_reference(relative: str) -> str:
    if not relative:
        return ""
    path = ROOT / relative
    if not path.is_file():
        raise FileNotFoundError(f"historical reference is missing: {path}")
    return str(path.resolve())


def write_plan(
    output_dir: Path,
    *,
    count: int = 4,
    roles: Sequence[str] | None = None,
    provider: str = "new-api-muse",
    model: str = "",
    size: str = "16*9",
) -> dict[str, Any]:
    if count < 1:
        raise ValueError("count must be positive")
    selected_roles = tuple(roles) if roles else DEFAULT_REBUILD_ROLES
    unknown_roles = [role_id for role_id in selected_roles if role_id not in ROLE_SPECS]
    if unknown_roles:
        raise ValueError(
            "unknown identity rebuild roles: " + ", ".join(unknown_roles)
        )
    if not selected_roles:
        raise ValueError("at least one identity rebuild role is required")
    output_dir.mkdir(parents=True, exist_ok=True)
    fields = [
        "name",
        "prompt",
        "size",
        "negative_prompt",
        "ref_image",
        "ref_images_json",
        "provider",
        "model",
    ]
    rows: list[dict[str, str]] = []
    sources: dict[str, dict[str, Any]] = {}
    for role_id in selected_roles:
        spec = ROLE_SPECS[role_id]
        historical_reference = _manifest_reference(spec["reference"])
        style_reference = (
            None
            if historical_reference
            else _manifest_reference(STYLE_EXEMPLAR)
        )
        reference_paths = (
            [historical_reference]
            if historical_reference
            else [str(style_reference)]
        )
        prompt = spec["prompt"].rstrip()
        if style_reference:
            prompt += (
                " Use [image1] only for the established 609 ink-cel line "
                "weight, flat-gouache texture, restrained palette, and bust "
                "composition; do not copy its facial identity."
            )
        sources[role_id] = {
            "historical_source": spec.get("source") or None,
            "reference_crop": spec["reference"] or None,
            "style_reference": style_reference,
            "provider": provider,
            "model": model or None,
            "mode": (
                "historical_reference"
                if historical_reference
                else "imaginative_distinctive_design"
            ),
        }
        for index in range(1, count + 1):
            rows.append(
                {
                    "name": f"{role_id}_c{index:02d}",
                    "prompt": prompt,
                    "size": size,
                    "negative_prompt": (
                        spec["negative"] + ", " + NEGATIVE_SUFFIX
                    ),
                    "ref_image": reference_paths[0],
                    "ref_images_json": json.dumps(reference_paths),
                    "provider": provider,
                    "model": model,
                }
            )
    manifest = output_dir / "heads_manifest.csv"
    with manifest.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    (output_dir / "sources.json").write_text(
        json.dumps(sources, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {
        "output_dir": str(output_dir),
        "manifest": str(manifest),
        "roles": len(selected_roles),
        "candidates": len(rows),
        "count_per_role": count,
        "sources": sources,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Plan six differentiated canonical identity-head candidates."
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--count", type=int, default=4)
    parser.add_argument("--role", action="append")
    parser.add_argument("--provider", default="new-api-muse")
    parser.add_argument("--model", default="")
    parser.add_argument("--size", default="16*9")
    args = parser.parse_args()
    print(
        json.dumps(
            write_plan(
                args.output_dir,
                count=args.count,
                roles=tuple(args.role) if args.role else None,
                provider=args.provider,
                model=args.model,
                size=args.size,
            ),
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

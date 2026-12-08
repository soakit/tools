# Golden Master Regression

## Purpose

Use a golden master when an operator has identified the best-looking release.
The golden master is the visual reference for later repairs. It prevents a
technically cleaner render from being promoted when it regresses identity,
composition, motion, style, or continuity.

An automated audit can block release. Passing automation cannot override an
operator's explicit quality preference.

## Project baseline

The operator selected this directory as the best-quality 609 V5 release:

```text
productions/609_quality_v5/final_pre_quality_repair_20261208
```

The machine-readable pin is:

```text
skills/ming-v5-production/assets/golden.609-v5-best.json
```

It fixes all three files by size and SHA-256 and fixes the shared media
contract at 1920x1080, 30fps, 13806 frames, 460.2 seconds, H.264/AAC.

Do not treat a directory with a later timestamp or a higher technical score as
the golden master. Only an explicit operator promotion changes the baseline.

## Verify the baseline

Run from the episode repository:

```powershell
py -3 "$SKILL_DIR\scripts\v5ctl.py" verify-golden `
  --manifest "$SKILL_DIR\assets\golden.609-v5-best.json" `
  --repo-root D:\workspace\tools\ming `
  --output tmp\golden_609_v5_verification.json
```

The command fails if any file is missing, changed in size or SHA-256, or drifts
from the pinned duration, frame count, dimensions, frame rate, or codecs.

## Regression protocol

1. Verify the golden master before changing an approved production.
2. Keep the golden-master directory read-only.
3. Build the candidate in a new output directory.
4. Extract nine frames per shot from the candidate and the matching golden
   shots. Produce contact sheets without changing source media.
5. Compare identity, role prominence, composition, action semantics, style,
   camera motion, scene continuity, text, and watermark evidence.
6. Run the technical, identity, motion, freeze, and final-frame audits.
7. Mark the candidate `release_ready` only when every technical gate passes and
   the operator confirms that it does not regress the golden master.

Use automated metrics as evidence, not as a substitute for the operator's
quality decision. Record the compared frame paths, contact-sheet hashes,
candidate hash, verdict, reviewer identity, and reason.

## Promote a new baseline

Promotion requires an explicit operator decision. After approval:

1. Copy or move the accepted files into a new immutable baseline directory.
2. Compute the new sizes and SHA-256 values from disk.
3. Update `assets/golden.609-v5-best.json` in the same change.
4. Run `verify-golden`.
5. Preserve the previous baseline and its verification receipt.

Never edit only the manifest hash to bless a modified file. A hash mismatch is
evidence that the media changed and requires a new reviewed promotion.

# Cross-Episode V5 Runbook

## Contents

- Stage model
- Reuse mode
- Bootstrap mode
- Video generation and review
- Assembly and validation
- Keyframe style lock and bold candidates
- Recovery
- Security
- Golden-master verification

## Stage model

`inspect`: Resolve paths and summarize the timeline without mutation.

`prepare`: Validate approvals and shots, stage keyframes, create A/B/C plans, copy reusable clips, and write `_v5_plan.json`.

`videos`: Generate only missing A-pool shots. Resume from the existing state file.

`audit`: Run decoded media, duplicate-output, resolution, motion, identity-state hash, and optional identity/style QA.

`assemble`: Verify every required clip and identity state, then build configured versions.

`validate`: Decode final files and verify counts, frames, dimensions, codecs, duration, A/V start, and assembly evidence.

`run`: Execute prepare, videos, audit, assemble, and validate sequentially. Use explicit stages when human review may be required.

## Reuse mode

Use when a previous production version exists. Point the profile at:

- the previous shots table
- the previous approved keyframe manifest
- the previous A/A_aligned clip pool and state
- previous version manifests or explicit API shot sets

`prepare` must report only intentional regeneration. A typical V5 upgrade reuses most shots and regenerates changed keyframes or motion overrides.

Verify:

- `mode` equals `reuse` or `hybrid`
- reused, missing, and review-required counts sum to each version's API count
- `review_required` clips remain in state and are not resubmitted as missing
- regenerated shots correspond exactly to changed scenes or motion overrides

## Bootstrap mode

Use when no previous quality version exists.

1. Build `shots.csv` from the approved storyboard.
2. Produce keyframe candidates.
3. Run keyframe QA and obtain a human-reviewed approved manifest.
4. Set `identity_root` to a directory containing `identity_manifest.json` and `identity_baseline_report.json`, and provide `scene_casts.json`.
5. Define A, B, and C API shot sets.
6. Run `inspect` and `prepare`.

Missing API clips are expected in bootstrap mode. `video_A_generate.csv` becomes the generation queue.

Do not proceed with a made-up approval. An unapproved image is not a V5 input.

## Video generation and review

Dry-run first:

```powershell
py -3 "$SKILL_DIR\scripts\v5ctl.py" videos --profile <profile.json> --dry-run
```

Real generation:

```powershell
py -3 "$SKILL_DIR\scripts\v5ctl.py" videos --profile <profile.json>
```

Inspect `<output_root>\video_api\A\_video_state.json`.

Every required A shot must be:

- `status: done`
- not marked with `identity_rejected_at`
- `identity_qa.status: approved`

For `review_required`, preserve:

- the hash-bound audit JSON
- contact sheets or sampled frames
- the explicit operator decision, reviewer identity, and reviewed clip hash

Only continue when the state entry contains final approved identity evidence.
If Codex performs the visual review under an operator request, record that
accurately as a Codex-assisted review rather than describing it as human.
For a partial repair manifest, approve with merge semantics so existing state
and review scenes for unrelated shots remain intact.

Run the independent audit after generation and after any prepare that changed the reused pool:

```powershell
py -3 "$SKILL_DIR\scripts\v5ctl.py" audit --profile <profile.json>
```

Require:

- no two A shots resolve to the same video SHA-256
- every source video meets the configured assembly width and height
- every expected-motion API shot clears the configured motion floor and freeze limit
- state `downloaded_sha256` matches the actual clip
- every `review_required` clip has a matching hash-bound approval already present in state
- every style score uses nine review frames keyed by the current clip hash
- every regenerated provider clip is checked against the known provider
  watermark template

The audit writes `<output_root>\video_api\A\_video_pool_audit.json` and `<output_root>\assembly\_video_quality_audit.json`. Assembly rejects a missing or stale receipt.

When replacing one clip, rerun the complete A-pool audit without carrying over
an old `allow_static_shots` exception. A replacement must pass on its own
metrics. Static exemptions are valid only when the shot contract explicitly
specifies a hold with no expected motion.

For a new clip hash, stale review frames are invalid. Extract missing
hash-keyed review frames before style scoring; do not report
`style_samples_missing` as a content rejection when extraction can repair the
evidence cache.

## Assembly and validation

Assembly runs the repository renderer with explicit manifest and API paths. The V5 controller performs the cross-episode approval and identity checks before invoking it, avoiding episode-specific shot lists in the renderer.

Validation must inspect actual disk media:

```powershell
py -3 "$SKILL_DIR\scripts\v5ctl.py" validate --profile <profile.json>
```

Read `<output_root>\assembly\_final_validation.json`. Require every configured version to be valid.

After technical validation, run a final per-shot frame audit on A/B/C:

- extract nine samples per shot and keep a version-level contact sheet
- run `freezedetect` and `blackdetect` over each full program
- map every freeze event back to its shot
- run the same freeze policy on local-keyframe B/C shots
- scan source clips and final bottom-right crops with a calibrated
  known-provider watermark template

A technical-valid file is not release-ready if a regenerated API clip still
contains the provider watermark or a local-keyframe shot is frozen for longer
than the motion contract allows.

## Golden-master verification

When an operator has named a best version, verify its pin before any repair:

```powershell
py -3 "$SKILL_DIR\scripts\v5ctl.py" verify-golden `
  --manifest "$SKILL_DIR\assets\golden.609-v5-best.json" `
  --repo-root D:\workspace\tools\ming `
  --output tmp\golden_609_v5_verification.json
```

The receipt must report `status: ready`. Treat any missing file, byte-size
change, SHA-256 change, or media-contract drift as a failed baseline.

Use the golden master as a read-only comparison source:

- extract the same nine sample points per shot from the candidate
- compare identity, role prominence, composition, action semantics, style,
  camera motion, continuity, text, and watermark
- bind every contact sheet and verdict to the candidate hash
- require explicit operator approval for promotion

Automated gates are release blockers. They are not authority to overrule an
operator-selected golden master. Conversely, visual preference cannot waive a
technical, identity, freeze, duplicate, resolution, or watermark failure.

If the operator selects a new best version, create a new immutable baseline,
recompute size and SHA-256 from disk, update the golden manifest, run
`verify-golden`, and preserve the previous baseline and receipt.

## Keyframe style lock and bold candidates

Apply this section whenever keyframes are generated or repaired. It is the
operational form of the style-lock contract in `SKILL.md`.

Canonical commands (from `D:\workspace\tools\ming`):

```powershell
py -3 -m scripts.build_bold_keyframe_candidates plan --episodes 618 --scenes 02-33
py -3 -m scripts.build_bold_keyframe_candidates generate --episodes 618 --scenes 02-33 --workers 3
py -3 -m scripts.build_bold_keyframe_candidates audit
py -3 -m scripts.build_bold_keyframe_candidates install
```

Contract:

1. Pick the episode style sample first: one human-confirmed
   correct-effect keyframe (default scene 01). Confirm it visually/technically
   before using it as image 1 for the whole episode. If the sample itself is
   wrong, stop and fix the sample decision with the operator; do not lock a
   wrong style harder.
2. Measure drift of existing formal keyframes vs the sample (saturation
   mean, edge density, luma). A contiguous range that drifts together is a
   wrong-style range: regenerate it bold. Do not use those frames as style
   anchors for anything.
3. Reference stack per candidate: image 1 = episode style sample (style
   only, composition explicitly not copied); subsequent images = identity
   head/figure refs for the scene cast (identity only). Nothing in the stack
   may instruct "keep this composition".
4. Variants: at least four genuinely different directions per scene
   (close-up confrontation / wide-environment / profile duel / symbolic
   staging in the canonical script, indices c11-c14). Direction text must
   differ per variant and must state how blocking/camera differs from the
   formal keyframe.
5. Content-safe descriptions: run scene descriptions through the safe
   rewrite (graphic tokens removed: corpses, blood, mutilation) before
   prompting. Keep narrative meaning via posture, props, light, and
   negative space. Treat provider text-only refusals that propose a safer
   staging as prompt-fix signals: apply the safer staging directly.
6. Identity anchors: if the provider reports a head/figure conflict for a
   character whose assets are legacy (non-finalized), check the finalized
   ledger first. If no finalized asset exists, omit the conflicting head
   ref, state the approved elder appearance in text, and
   subordinate the figure ("figure for costume/body only"). Record
   `identity_sources` and the anchor note in the generation manifest. Never
   create a fake finalized asset or approval to unblock generation.
7. Resume semantics: rerun the same `generate` command after interruption.
   Completed images with matching prompt hashes are skipped; changed
   prompts regenerate only affected rows and back up replaced files. Do not
   edit the state file by hand.
8. Audit before install: 1920x1080, saturation delta <= 0.13 vs sample,
   edge ratio 0.40-2.40, pairwise dhash >= 8, dhash vs formal >= 12, unique
   SHA-256. `install` copies only `style_locked` rows to
   `candidates_bold_v1/`, writes `bold_candidates_v1.csv`, contact pages,
   and `candidate_policy.json` hiding defective legacy pools.
9. Present contact sheets to the operator for selection. Bold candidates
   are choices, not approvals: a promoted candidate still needs the normal
   hash-bound approval ledger before V5 `prepare` consumes it. Promoting a
   candidate invalidates dependent shots exactly like any keyframe change.

Worked example (618, scenes 02-33): scene 01 is the dark gongbi style
sample; formal scenes 02-33 drifted to bright flat colour. The bold pool
(c11-c14 per scene) was therefore regenerated from the scene-01 sample as
image 1 with four distinct directions per scene and installed as the
preferred candidate source, while the legacy same-composition style-lock
pool stayed on disk but hidden by policy.

## Recovery

Resume by rerunning the first incomplete stage:

```powershell
prepare -> videos -> assemble -> validate
```

If an approved keyframe changes:

- rerun `prepare`
- verify the previous output frame is under `keyframes\_superseded`
- verify all shots in that scene are marked missing
- rerun `videos`

If a video submission is `submission_unknown`, do not blindly resubmit. Follow the repository state and provider checks, preserve job evidence, then resume.

If video state is `queued`, `generating`, or another nonterminal status, rerun
the identical generation command and state file. Generation resumes by polling
the existing job. A provider can stay at `generating 50` for hours and then
finish; replacing it too early burns another slot and can hide the usable
result.

Definitive HTTP rejections such as `413 Payload Too Large`, `422`, or provider
concurrency `429` are not `submission_unknown`; they may be corrected and
retried after the local state is updated. TeleAPI permits at most two active
video jobs.

If audit fails:

- duplicate output: regenerate the later shot with a distinct action or camera beat
- source below contract: regenerate at the required source size or explicitly change the output contract
- frozen or motionless: regenerate; do not accept the clip merely because identity passed
- identity review required: preserve the contact sheet and sampled frames, then record an explicit hash-bound decision

Use `longest_near_static_sec`, not only mean frame difference, to diagnose a
freeze. A clip can have a healthy global mean while containing a multi-second
motionless interval.

If a clip replaces an earlier approved clip:

1. back up the exact old clip and verify its SHA-256
2. verify the replacement SHA-256 after copying
3. approve through a hash-bound partial review with merge semantics
4. rerun the complete pool audit with no inherited exemptions
5. rebuild every version that uses the changed A-pool clip

If a provider watermark is found:

1. preserve the current clip under a new cleanup backup directory
2. remove the fixed watermark from the source clip, not only from the final
   program
3. recompute source SHA-256 and rebind identity/style review evidence
4. rerun the complete pool audit and recreate the quality receipt
5. reassemble every affected version
6. rescan source and final frames with the calibrated watermark template

If inline image transport is blocked by a local 413 guard, keep the contact
sheet and hashes on disk, use identity/style/motion/composition evidence, and
record the review source and limitation accurately. Do not call an
evidence-limited Codex review a human or purely visual review.

If validation fails:

- do not relabel the output as complete
- inspect the assembly report and validation report
- rerun `audit` after any clip, identity-state, or version-manifest change
- fix the first upstream contract violation
- rerun only the affected stages

## Security

- Keep API keys in environment variables or DPAPI.
- Keep secrets out of profile, CSV, JSON, logs, prompts, and filenames.
- Do not inline image data in chat or model payloads during recovery.
- Diagnose from file paths, SHA-256, ffprobe, JSON, and disk metadata.

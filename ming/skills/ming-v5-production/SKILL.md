---
name: ming-v5-production
description: Use when Codex needs to create, prepare, resume, audit, golden-master verify, validate, or repair a V5 production, including style-locked bold keyframe candidate generation with an episode style sample, for any episode in D:\workspace\tools\ming, including operator-selected best-version regressions, reuse of approved keyframes or clips, changed scenes, missing shots, duplicate or frozen video, A/B/C assembly, and final-media gates.
---

# Ming V5 Production

Orchestrate one V5 production contract across any episode. Keep episode IDs, shot and scene counts, timelines, manifests, audio, subtitles, and A/B/C API/local splits in a profile. Reuse approved upstream assets when present; otherwise bootstrap from approved keyframes and shots.

This project copy lives at `skills/ming-v5-production`. The 609 V5 operator
golden master is pinned in `assets/golden.609-v5-best.json`.

## Resolve the skill directory

Resolve `SKILL_DIR` as the directory containing this `SKILL.md`. Run commands from the episode repository, normally `D:\workspace\tools\ming`.

```powershell
py -3 "$SKILL_DIR\scripts\v5ctl.py" <command> --profile <profile.json>
```

## Choose the input path

Use a reuse profile when a previous quality version already has:

- `shots.csv`
- an approved keyframe manifest
- a generation manifest
- an approved video state file
- A/B/C video manifests or explicit API shot lists

Start from [profile.reuse-example.json](assets/profile.reuse-example.json).

Use a bootstrap profile when no previous quality version exists. Bootstrap still requires:

- a normalized `shots.csv`
- a human-reviewed approved keyframe manifest
- scene casts and identity evidence when video identity QA is required
- explicit A/B/C API shot sets

Start from [profile.bootstrap-example.json](assets/profile.bootstrap-example.json). Never fabricate an approval manifest. If keyframes or identity evidence are not approved, generate and review them first, then resume V5.

Read [profile-contract.md](references/profile-contract.md) before constructing a profile or changing its schema. Read [runbook.md](references/runbook.md) for stage behavior, credentials, recovery, and evidence expectations.
Read [golden-master.md](references/golden-master.md) before replacing or
promoting a version that an operator has identified as the best release.

## Keyframe style lock and bold composition (hard contract)

This contract applies whenever keyframe candidates are generated or repaired for
any episode, before any video stage. The canonical implementation is
`scripts/build_bold_keyframe_candidates.py` (`plan -> generate -> audit ->
install`); see `references/runbook.md` for commands and thresholds.

- Designate one human-confirmed correct-effect keyframe per episode as the
  episode style sample (default scene 01). Image 1 is that sample for every
  candidate in the episode. It locks ONLY rendering language: gongbi line
  work, mineral flat wash, aged-paper texture, adult proportions, saturation
  band, edge density, and lighting contrast. Its people, scene, blocking, and
  composition must NOT be copied.
- Never anchor style on a scene's own existing keyframe when that frame may
  be wrong-style. First measure episode-level drift against the sample
  (saturation, edge density, luma). If a scene range drifts (for example
  bright flat colour against a dark gongbi sample), the sample is the sole
  style anchor and that range is regenerated as bold candidates. A
  wrong-style scene must never propagate its style to its own candidates.
- Identity references lock who is who. Nothing locks composition. Every
  candidate gets a genuinely different camera/blocking direction (for
  example close-up confrontation, wide-environment narration, profile duel,
  symbolic staging with a central prop and negative space). Four
  near-identical tweaks of one composition are a defect, not a choice set.
- Forbidden candidate construction: feeding a scene its own keyframe as the
  main reference with a "redraw the same composition with minor changes"
  instruction; identical variant-direction text across candidates;
  materializing candidates with local sharpen/filter passes instead of real
  AI generation; removing diversity failures from the audit to force a pass.
- Install gates: 1920x1080, decodable, unique SHA-256, saturation delta vs
  sample <= 0.13, edge-density ratio 0.40-2.40 vs sample, pairwise dhash
  >= 8 within a scene, dhash vs the formal keyframe >= 12. Brightness is a
  soft review signal across scenes, not a hard gate.
- Identity-anchor hygiene: if a character has only legacy (non-finalized)
  references that conflict with the approved sample appearance (for example
  a middle-aged black-beard figure against an elderly grey-beard sample
  face), omit the conflicting head reference, state the approved appearance in text and subordinate
  the figure to costume/body only, and record the anchor source in the manifest.
  Never fabricate a finalized asset, approval, or identity decision to
  silence a provider refusal.
- Content-safe scene descriptions: strip graphic tokens (corpses, blood,
  mutilation) before prompting and convey the narrative through posture,
  props, light, and negative space. A provider refusal of this class is a
  prompt defect to fix, not retryable noise.
- Preserve legacy candidate pools on disk as history. Hide defective pools
  (same-composition style-lock tweaks, wrong-style anchors) through
  `candidate_policy.json`; never delete or overwrite them silently.

## Workflow

1. When an operator names a best version, verify its golden-master pin before
   changing any production asset:

```powershell
py -3 "$SKILL_DIR\scripts\v5ctl.py" verify-golden `
  --manifest "$SKILL_DIR\assets\golden.609-v5-best.json" `
  --repo-root D:\workspace\tools\ming `
  --output tmp\golden_609_v5_verification.json
```

   Preserve the verified golden-master directory. A later timestamp, fewer
   repairs, or a higher automated score does not replace it.
2. Inspect the target episode and classify it as `reuse`, `hybrid`, or `bootstrap`.
   If keyframes need generation or repair, apply the keyframe style-lock
   contract above before any video stage.
3. Create a profile under `tmp` or another episode-local configuration directory.
4. Run inspection and preflight:

```powershell
py -3 "$SKILL_DIR\scripts\v5ctl.py" inspect --profile <profile.json>
py -3 "$SKILL_DIR\scripts\v5ctl.py" prepare --profile <profile.json>
```

5. Read `<output_root>\_v5_plan.json`. Confirm:
   - shot count and duration match the episode timeline
   - scene count covers every shot and may retain approved unused scenes
   - A/B/C API and local counts are intentional
   - `missing` contains only shots that truly need generation
   - `review_required` contains existing clips awaiting a human identity decision
   - changed keyframes or motion overrides forced their dependent shots to regenerate
6. Dry-run missing video jobs:

```powershell
py -3 "$SKILL_DIR\scripts\v5ctl.py" videos --profile <profile.json> --dry-run
```

   Read `<output_root>\video_api\A\_preflight_report.json`. For every entry in
   `duplicate_request_groups`, either give the later shot a distinct action or
   declare an intentional shared master before real submission.

7. Run real video generation, poll, and built-in identity QA:

```powershell
py -3 "$SKILL_DIR\scripts\v5ctl.py" videos --profile <profile.json>
```

   If a state entry is nonterminal, rerun the same manifest, output directory,
   state file, and provider. The generator must poll the existing job instead
   of submitting a replacement. A job can remain at `generating 50` for a long
   time and later finish, so preserve the job ID and resume it before spending
   another generation slot.
8. If any clip is `review_required`, preserve the automated evidence and obtain an explicit operator decision. Record the actual reviewer identity, approved hash, contact sheet, checks, and reason in the video state before continuing. Never label an automated review as human.
   When repairing one shot with a partial review manifest, merge the decision
   into the existing state and review report. Do not truncate unrelated
   approved clips.
9. Run the independent video-pool audit:

```powershell
py -3 "$SKILL_DIR\scripts\v5ctl.py" audit --profile <profile.json>
```

   The audit must reject duplicate clip bytes, source media below the assembly resolution, frozen or motionless API clips, and stale identity-state hashes. Review-required identity results may continue only when an existing approval hash matches the exact clip and a release receipt is written.
   Do not carry forward a static-shot exemption from an earlier audit merely
   because the shot was easier to pass that way. Re-audit a replaced clip with
   no exemption and require its actual motion metrics to pass.
   When a clip hash changes, its nine style/review frames must match the new
   hash. The audit extracts missing frames from disk before style scoring; a
   cache miss must never be mistaken for a style failure.
10. Assemble all configured versions:

```powershell
py -3 "$SKILL_DIR\scripts\v5ctl.py" assemble --profile <profile.json>
```

11. Validate real output media, report evidence, frame count, A/V start, duration, and version counts:

```powershell
py -3 "$SKILL_DIR\scripts\v5ctl.py" validate --profile <profile.json>
```

12. Run a final per-shot frame audit on every assembled version:
   - extract nine samples per shot and build a contact sheet
   - scan the full top-frame region with `freezedetect` and `blackdetect`
   - compare a calibrated known-provider watermark template against both
     source clips and final-frame crops
   - apply the freeze gate to B/C local-keyframe shots; local origin is not a
     freeze exemption

13. Compare the candidate with the operator golden master:
    - extract matching frame sets and contact sheets
    - check identity, composition, action, style, camera motion, continuity,
      text, and watermark
    - treat technical pass as necessary but not sufficient
    - promote only after an explicit operator quality decision

14. Report final paths and verification results. Do not claim completion from
    a plan or dry run.

`run` executes prepare, videos, audit, assemble, and validate in order. Prefer explicit stages when a generation or review step may pause for a human.

## Hard gates

- Keep V5 output in its own directory. Treat the previous version as read-only.
- Require every keyframe scene to be approved, hash-matched, and decodable.
- Require an episode style sample (human-confirmed) as image 1 for every
  generated/repaired candidate; it locks rendering style only, never
  composition, blocking, or scene content.
- Reject same-composition candidate tweaks: require distinct camera/blocking
  directions per variant, pairwise dhash >= 8, and dhash >= 12 vs the formal
  keyframe before install.
- Reject locally filter-materialized candidates and any candidate anchored
  on a wrong-style scene keyframe; generation must be real AI generation
  passing the saturation/edge gates vs the episode sample.
- On identity-reference conflicts, resolve by the documented anchor rule
  (omit conflicting legacy head, sample face wins); never invent approval
  or ask the provider to adjudicate identity.
- Require an operator golden master to verify against its pinned SHA-256, size,
  duration, frame count, dimensions, frame rate, and codecs before reuse.
- Never replace an operator-approved golden master merely because a newer
  automated audit passes. A technically valid candidate must also pass the
  explicit visual-regression review.
- Change a golden-master pin only through explicit operator promotion. Preserve
  the previous pin, files, and verification receipt.
- Require a keyframe change to invalidate every shot that references the changed scene.
- Require a `motion`, `local_motion`, or `duration_api` override to invalidate the corresponding video shot.
- Require B/C API shot sets to be subsets of A.
- Before submission, inspect repeated prompt/reference/duration fingerprints. If they are not an intentional shared master, give each shot a distinct action or camera beat.
- Reuse a video clip only when its state is `done`, identity QA is `approved`, and the destination can be verified.
- Require every identity-approved clip's actual SHA-256 to match the state file's `downloaded_sha256`.
- Reject two distinct API shots that resolve to the same video SHA-256.
- Require each API source stream to meet the configured output width and height.
- Reject motionless or frozen API clips before identity QA unless the shot is explicitly exempted.
- Exempt a motion gate only for a contract-defined static hold. A high mean
  frame difference does not excuse a long frozen interval: inspect
  `longest_near_static_sec` as a separate hard gate.
- Never bulk-convert `review_required` into `approved`; only a separate hash-bound review ledger may resolve it.
- Merge partial hash-bound reviews into existing state. A one-shot repair must
  not erase approvals or evidence for other clips.
- Bind style/review frames to the current clip hash and extract missing frames
  before scoring; stale frames are not evidence.
- Require a current quality-audit receipt whose identity-state, manifest, and clip hashes all match before assembly.
- Never store credentials in a profile, manifest, report, log, or final metadata.
- Never send images as inline chat payloads during production recovery. Use file paths, hashes, ffprobe, and disk evidence.
- When local image transport is blocked, record an evidence-based Codex review
  with its limitations and contact-sheet hash. Never relabel it as a human or
  purely visual review.
- Do not treat a contact-sheet review, style score, or technical media
  validation as watermark proof. Calibrate against a known provider-watermarked
  and cleaned pair, then scan both source clips and final-frame crops.
- Apply freeze detection to B/C local-keyframe shots. A held local shot must be
  repaired or explicitly justified by the shot contract.
- Preserve prior raw or approved assets. On changed approved keyframes, archive the old V5 frame beneath `keyframes\_superseded` before replacement.

## Output contract

The skill writes:

- `<output_root>\shots.csv`
- `<output_root>\keyframes\qa\approved_keyframes_v5.json`
- `<output_root>\keyframes\qa\generation_manifest.json`
- `<output_root>\keyframes\qa\reuse_ledger.json`
- `<output_root>\video_A/B/C_plan.csv`
- `<output_root>\video_A_generate.csv`
- `<output_root>\video_api\A\_video_state.json`
- `<output_root>\video_api\A\_video_pool_audit.json`
- `<output_root>\assembly\_video_quality_audit.json`
- `<output_root>\_v5_plan.json`
- `<output_root>\assembly\<version>\_assembly_report.json`
- `<output_root>\final\<episode_title>_<version>_v5.mp4`
- `<output_root>\assembly\_final_validation.json`
- optional `tmp\<episode>_v5_golden_master_verification.json`

- `productions/<episode>_keyframes_v5/keyframes/candidates_bold_v1\__c11.png` to `__c14.png` (bold candidates, when generated)
- `productions/<episode>_keyframes_v5/keyframes/qa\bold_candidates_v1.csv`
- `productions/<episode>_keyframes_v5/keyframes/qa\bold_candidates_v1_audit.json`
- `productions/<episode>_keyframes_v5/keyframes/qa\bold_candidate_contacts\`
- `productions/<episode>_keyframes_v5/keyframes/qa\candidate_policy.json`

Use deterministic filenames from the profile. If the operator requests custom final names, set each version's `output_name` in the profile before assembly.

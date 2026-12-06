# 609 Quality V4 Production Runbook

Canonical visual and repair decisions are defined in
[609 关键帧视觉风格与修复规范](609_KEYFRAME_STYLE_GUIDE.md). That guide is
binding whenever its requirements are stricter than this runbook.

## Scope

V4 is the candidate-selection and per-clip video-QA revision of episode 609.
It keeps the v3 timeline and video gates while replacing every keyframe with
the best of three independently generated candidates.

Fixed contract:

- 75 timeline shots.
- 60 independent keyframes.
- 180 keyframe candidates.
- 25 Muse2API image-to-video shots.
- 50 local motion shots.
- 460.18 seconds, 1920x1080, 30fps, 13806 frames.
- H.264 video and AAC audio.

## Approved Character Sources

The current approved portrait library is:

```text
D:\workspace\ming-dynasty-portrait
```

V4 refuses to infer character assets from old v1-v3 keyframes. It uses:

| Work | Source |
| --- | --- |
| Head and close emotional shots | `assets/character_heads/<role_stem>.png` |
| Medium and two-person shots | `generated/identity_bootstrap_v2/selected_anchors_v2/<role_stem>.png` |
| Full-body, locomotion, costume, and staging shots | `assets/character_figures_v1/<role_stem>.png` |

The approved stems are documented in
`D:\workspace\ming-dynasty-portrait\docs\IDENTITY_FIGURE_APPROVAL_2026-12-05.md`.
The v4 planner writes every selected source and SHA-256 into
`references/reference_manifest.json`.

`selected_anchors_v2` contains the approved head-through-waist anchors. It is
the half-body source; the full-body figures are not used for medium shots and
the head images are not stretched into full-body references.

## Keyframe Style Contract

Every keyframe prompt is normalized by
`scripts/build_609_quality_v4.py` before generation. The required production
style is:

```text
整体采用的明代工笔漫画
```

The generated prompt uses hand-painted gongbi comic language, fine ink
outlines, mineral-color washes, paper-based coloration, adult proportions, and
one unified two-dimensional visual treatment. Photoreal, 3D, plastic, or
camera-depth rendering is rejected through both the positive prompt and the
negative prompt. Yan Song scenes also carry a cross-shot identity lock.

The approved interpretation of this contract is brighter and flatter than a
generic ink painting:

- keep the whole image clean and luminous, with readable midtones;
- use fine, continuous ink contours and clear flat mineral-color blocks;
- preserve only a light paper texture, never sand-like grain;
- reject muddy grey casts, soft focus, volumetric shading, and 3D material;
- keep night scenes low-key only where faces, costumes, roads, and gates remain
  clearly legible.

Generation or reference-conditioned targeted editing is always the primary
repair path. LUTs, colour transfer, sharpening, and flatness filters are
fallback micro-adjustments, not the preferred visual finish.

### User-approved 609 selections

The following six c03 selections are final for episode 609. They must not be
silently replaced:

Table paths are relative to `productions/609_quality_v4`.

| Scene | Final source | Operation |
| --- | --- | --- |
| 20 | `keyframes/candidates/20_河套地图__c03.png` | exact user selection |
| 35 | `keyframes/candidates_style_repair/35_暗处冷笑__c03.png` | exact user selection |
| 39 | `keyframes/candidates_style_repair/39_诏书骤降__c03.png` | exact user selection |
| 47 | `keyframes/candidates_repaired/47_不敢叫板__c03_sharpened.png` | clarity restoration |
| 52 | `keyframes/candidates/52_无隙可乘__c03.png` | exact user selection |
| 60 | `keyframes/candidates_repaired/60_下回悬念__c03_road_fixed.png` | continuous-road repair |

The hash-bound sources are
`keyframes/qa/user_final_c03_summary.json`,
`keyframes/qa/user_final_c03_selections.json`, and
`keyframes/qa/final_keyframe_summary.json`. The final 60-frame visual overview
is `keyframes/qa/all60_contact_final.jpg`.

For clarity or composition defects, use reference-conditioned
`/v1/images/edits` while requiring the composition, people, action, costume, and
props to remain unchanged. Scene 47 established the clarity-restoration path;
scene 60 established the continuous-road-through-an-open-gate repair path.
After any targeted edit, compare the result at full resolution and regenerate
the all-60 contact sheet before requesting approval.

After changing a face, board, or style contract, repair the manifests without
deleting existing candidates:

```powershell
py -3 scripts\build_609_quality_v4.py repair-references
```

Build a targeted style-repair candidate manifest when only selected scenes
need to be generated again:

```powershell
py -3 scripts\build_609_quality_v4.py style-repair `
  --scene-ids "06,08,10,13,20,32,35,39,40,47,51,52,60"
```

This writes `keyframes_candidates_style_repair.csv`. The command preserves all
three candidate models, adds the style and identity invariants, adds a
sharpness requirement, and gives scene 60 an explicit continuous-road and
through-gate perspective constraint.

After the repair candidates finish, rank and copy only the repaired scenes:

```powershell
py -3 scripts\build_609_quality_v4.py select `
  --candidate-subdir keyframes/candidates_style_repair `
  --scene-ids "06,08,10,13,20,32,35,39,40,47,51,52,60"
```

This writes `candidate_style_repair_selection.json` and
`candidate_style_repair_contact_*.jpg` without overwriting the original
60-scene selection report.

When a complex composition causes SFace to miss a visually verified face, a
visual choice may set `identity_override: true`. The choice must include a
non-empty reviewer and reason, and the candidate must still pass technical and
reference-leakage checks. The override is hash-bound in the selection report
and must also be recorded by `keyframe_qa_v3.py review --identity-override`.

`keyframe_qa_v3.py run` automatically reads
`keyframes/qa/manual_review.json` when `--manual-review` is omitted. This keeps
the review, run, and approval commands on the same hash-bound ledger.

Scene-specific repair rules are applied before generation:

- scenes 13 and 47 reject motion blur and volumetric/3D action rendering;
- scenes 32 and 35 lock the required faces, costumes, and graphic shadow;
- scene 52 keeps Zeng Xian recognizable in a full shot;
- scene 60 requires a continuous road through the gate and distant silhouettes
  below the wall. A verified `40__c03` production frame may be supplied as a
  style-only anchor; its characters and composition must not be copied.

For a narrow luminance mismatch against the rest of the episode, use the
deterministic tonal adjustment instead of regenerating the image:

```powershell
py -3 scripts\adjust_keyframe_tonality.py `
  --root productions\609_quality_v4 `
  --scene-ids "08,20,35,39,47,52,60"
```

The default curve lifts shadows while preserving black and white endpoints,
adds slight midtone contrast, and compensates saturation. Each original image
is copied to `keyframes/_tonality_backups/<UTC timestamp>/`, and before/after
metrics plus hashes are written to `keyframes/qa/tone_adjustment.json`.

For experimental cross-scene style harmonization,
`gpt-image-2.6-sunburst` may be used only as a style-profile donor, never as a
replacement image. Its generation endpoint does not reliably preserve faces or
composition in edit mode. The user-approved c03 images remain the final
authority even if an automatic style pass reports favourable aggregate
metrics. The production safe path is:

1. Generate a Sunburst variant from the current keyframe.
2. Keep the original pixels and geometry.
3. Transfer only a low-strength LAB color/lightness profile from the Sunburst
   donor.
4. Back up the original and record source, donor, and output hashes.

```powershell
py -3 scripts\apply_sunburst_style.py `
  --root productions\609_quality_v4 `
  --scene-ids "03,04,09,14,17,22,27,33,35,45,46,47,53,54,55,57,60" `
  --donor-dir productions\609_quality_v4\keyframes\candidates_sunburst_style `
  --donor-suffix __sunburststyle01 `
  --strength 0.25
```

The default strength is 25%. Use 10% for scenes where a warm or cool cast is
visible. Backups live under `keyframes/_sunburst_style_backups/`; the hash-bound
audit is `keyframes/qa/sunburst_style_adjustment.json`.

After color harmonization, a conservative line/flatness finish may be applied
without changing any geometry. This is an optional diagnostic fallback, not a
required step:

```powershell
py -3 scripts\apply_gongbi_finish.py `
  --root productions\609_quality_v4 `
  --scene-ids "20,35,39,47,52,60"
```

This uses edge-preserving mean shift to reduce volume shading, overlays a
low-opacity ink contour derived from the same image, and keeps the original
composition and identity pixel-aligned. Backups are stored under
`keyframes/_gongbi_finish_backups/`; hashes and before/after metrics are written
to `keyframes/qa/gongbi_finish.json`.

If the result is still too dark or retains sand-like texture, the preferred
fix is still a targeted reference-conditioned edit. The local bright flat-color
pass below is only a deterministic fallback:

```powershell
py -3 scripts\apply_bright_flat_style.py `
  --root productions\609_quality_v4 `
  --assignments "20:light,35:light,39:light,47:light,52:strong,60:light"
```

The `light` profile lifts midtones, applies edge-preserving mean shift, merges
LAB color steps, and adds fine ink contours. `strong` uses a stronger lift and
flatter palette. Both preserve geometry and identity. Backups are written under
`keyframes/_bright_flat_backups/`; the audit is
`keyframes/qa/bright_flat_style.json`.

## 1. Initialize or Repair

Initialize a new production:

```powershell
py -3 scripts\build_609_quality_v4.py init
```

Repair references and regenerate the planner manifests without deleting
generated candidate images:

```powershell
py -3 scripts\build_609_quality_v4.py repair-references
```

Expected after either command:

- 60 rows in `keyframes.csv`.
- 180 rows in `keyframes_candidates.csv`.
- 9 pilot candidate rows.
- 24 external character-source entries.
- No missing reference file in any of the 180 rows.

The repair command rebuilds identity assets from the current approved head
library. It does not treat a missing reference as an empty hash.

## 2. Generate the Pilot

```powershell
py -3 -W error scripts\generate_images.py `
  --manifest productions\609_quality_v4\keyframes_pilot_candidates.csv `
  --output-dir productions\609_quality_v4\keyframes\candidates_pilot `
  --state-file productions\609_quality_v4\keyframes\candidates_pilot\_generation_state.jsonl `
  --min-interval 15 `
  --timeout 300 `
  --max-consecutive-failures 2
```

The pilot covers scenes 18, 45, and 58 with three candidates each. All three
scenes must pass technical, reference-leakage, and identity QA before the
remaining keyframes may be generated.

Candidate models are fixed and intentionally diverse:

| Candidate | Provider | Model |
| --- | --- | --- |
| `c01` | `new-api-image` | `gpt-image-2.6-flare` |
| `c02` | `new-api-image` | `gpt-image-2.6` |
| `c03` | `new-api-muse` | `muse-image` |

The provider and model are part of the generation identity, so changing a
candidate model forces a fresh request instead of reusing a previous image.

## 3. Select the Best Pilot Candidate

```powershell
py -3 scripts\build_609_quality_v4.py select `
  --root productions\609_quality_v4 `
  --candidate-subdir keyframes/candidates_pilot
```

Selection rejects missing, technically invalid, identity-rejected, and
reference-leaking candidates. Among usable candidates it ranks identity
similarity, identity margin, visual quality, and then candidate order on a
deterministic tie.

Pilot artifacts:

```text
keyframes/qa/pilot_candidate_selection.json
keyframes/qa/pilot_candidate_contact_*.jpg
```

When visual scene relevance overrides the deterministic ranking, write a
choices JSON with `scene_id`, `candidate_index`, and `reason` entries and
apply it:

```powershell
py -3 scripts\build_609_quality_v4.py choose `
  --choices productions\609_quality_v4\keyframes\qa\visual_choices.json `
  --candidate-subdir keyframes/candidates_pilot
```

Rejected or reference-leaking candidates cannot be selected by visual
override.

## 4. Review and Approve the Pilot

```powershell
py -3 scripts\keyframe_qa_v3.py run `
  --root productions\609_quality_v4 `
  --pilot-only
```

Visual review must inspect the current pilot contact sheet for scene relevance,
character action, face integration, and absence of sticker/cutout artifacts.
Approval is hash-bound:

```powershell
py -3 scripts\keyframe_qa_v3.py review `
  --root productions\609_quality_v4 `
  --scene-id 18 `
  --operator local-reviewer `
  --reason "pilot scene relevance, identity, and integration approved"
```

Repeat for scenes 45 and 58. If a selected image is replaced, prior approval
becomes stale automatically.

## 5. Generate All 180 Keyframe Candidates

```powershell
py -3 -W error scripts\generate_images.py `
  --manifest productions\609_quality_v4\keyframes_candidates.csv `
  --output-dir productions\609_quality_v4\keyframes\candidates `
  --state-file productions\609_quality_v4\keyframes\candidates\_generation_state.jsonl `
  --min-interval 15 `
  --timeout 300 `
  --max-consecutive-failures 2
```

Then select one candidate per scene:

```powershell
py -3 scripts\build_609_quality_v4.py select `
  --root productions\609_quality_v4 `
  --candidate-subdir keyframes/candidates
```

Every failed candidate remains on disk and in the selection report. A blocked
scene must not be replaced with an old v1-v3 keyframe.

## 6. Approve All 60 Keyframes

```powershell
py -3 scripts\keyframe_qa_v3.py run `
  --root productions\609_quality_v4
```

The approval file is written only when all 60 current hashes pass:

```text
keyframes/qa/approved_keyframes_v3.json
```

The v4 video manifest requires this approval file.

## 7. Generate and QA Every Muse Video

Preflight:

```powershell
py -3 scripts\generate_videos.py `
  --provider muse2api `
  --manifest productions\609_quality_v4\video_C_v4.csv `
  --output-dir productions\609_quality_v4\video_api\C `
  --approved-keyframes productions\609_quality_v4\keyframes\qa\approved_keyframes_v3.json `
  --preflight
```

Generate:

```powershell
py -3 scripts\generate_videos.py `
  --provider muse2api `
  --manifest productions\609_quality_v4\video_C_v4.csv `
  --output-dir productions\609_quality_v4\video_api\C `
  --state-file productions\609_quality_v4\video_api\C\_video_state.json `
  --approved-keyframes productions\609_quality_v4\keyframes\qa\approved_keyframes_v3.json `
  --max-concurrent 1 `
  --poll-interval 60 `
  --min-submit-interval 15 `
  --job-timeout 7200
```

After all downloads, build three-frame contact sheets at 10%, 50%, and 90%:

```powershell
py -3 scripts\build_video_review_contacts.py
```

Review every clip for the expected cast, face continuity, action continuity,
scene continuity, new people, text, and watermarks. After that visual review,
merge the per-batch state and hash-bind every approved clip:

```powershell
py -3 scripts\approve_v4_video_reviews.py
```

This writes:

- `video_api/C/video_visual_review.json` with 25 clip hashes and outcomes.
- `video_api/C/_video_state.json` with pilot role evidence at all three review
  positions.

Failed clips are regenerated independently; approved clips are never
resubmitted. Automatic SFace results remain supporting evidence for
style-heavy video, not a replacement for visual review.

## 8. Assemble and Validate

```powershell
py -3 scripts\assemble_video.py `
  --root productions\609_quality_v4 `
  --version C `
  --video-manifest productions\609_quality_v4\video_C_v4.csv `
  --approved-keyframes productions\609_quality_v4\keyframes\qa\approved_keyframes_v3.json `
  --identity-state productions\609_quality_v4\video_api\C\_video_state.json `
  --audio srts_continued_audio\audio\第609集_夏言的死穴.wav `
  --subtitle srts_continued_audio\srts\第609集_夏言的死穴.srt `
  --output productions\609_quality_v4\final\第609集_夏言的死穴_C_v4.mp4 `
  --work-dir productions\609_quality_v4\assembly\C `
  --fps 30
```

Run the independent final decoder and contract gate:

```powershell
py -3 scripts\validate_final_outputs.py `
  --output-dir productions\609_quality_v4\final `
  --assembly-root productions\609_quality_v4\assembly `
  --versions C `
  --output-name "C=第609集_夏言的死穴_C_v4.mp4" `
  --expected-api C=25 `
  --expected-local C=50 `
  --expected-frames 13806 `
  --duration 460.18 `
  --width 1920 `
  --height 1080 `
  --fps 30 `
  --duration-tolerance 0.05 `
  --report productions\609_quality_v4\assembly\C\_final_validation.json
```

The episode is complete only when all 25 API clips are visually approved, all
60 keyframes remain current, and this decoder gate returns
`ready: true` with version `C` valid.

Scenes with no character members and `identity_visibility=hidden` legitimately
have an empty `reference_sha256`. Assembly accepts that state only when the
hash-bound generation manifest also records an empty reference and
`scene_casts.json` confirms the scene has no members. Character scenes still
require a valid reference hash.

## HTTP 413 Classification

A `413 Payload Too Large` from
`http://127.0.0.1:<port>/v1/responses` is a Codex local-proxy replay failure.
It is not an image or Muse video API failure. Do not retry the same model
request with inline images. Persist progress to the files above and continue
with a clean thread or compact resume from the saved manifests and reports.

A project image API 413, by contrast, must stop the batch immediately. V4
rejects missing references before submission and never continues replaying a
rejected request body.

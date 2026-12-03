# 609 Quality V3 Production Runbook

## Scope

V3 produces episode 609 under `productions/609_quality_v3` without modifying v1 or v2 runtime artifacts.

Keyframes are generated directly by `xiadeng-image-1` with a scene-specific identity reference board. The final keyframe is never a local character-cutout composite.

Image-to-video uses Muse2API. Only schema-3 approved keyframes may be submitted.

## Fixed Contract

- 75 timeline shots.
- 60 independent keyframes.
- 25 Muse2API C shots.
- 50 local motion shots.
- 460.18 seconds.
- 1920x1080, 30fps, 13806 frames.
- H.264 video and AAC audio.

## Credentials

The image key comes from the DPAPI bundle:

```text
C:\Users\Administrator\.codex\secrets\ming-609-teleapi
```

The Muse2API key and video session use the same bundle. Never place credential values in command arguments, Git, logs, reports, or conversation output.

## 1. Initialize

```powershell
py scripts/build_609_quality_v3.py init --root productions/609_quality_v3
py scripts/build_609_quality_v3.py identity `
  --root productions/609_quality_v3 `
  --source productions/609_quality_v2/identity/identity_manifest.json
py scripts/build_609_quality_v3.py references `
  --root productions/609_quality_v3 `
  --identity-manifest productions/609_quality_v2/identity/identity_manifest.json
```

Expected:

- 60 keyframe rows.
- Pilot scenes 18, 45, and 58.
- 25 C video tasks.
- 18 distinct scene reference boards.
- No v1 keyframe is referenced by `keyframes.csv`.

## 2. Image Service Gate

Before pilot generation, verify the direct image endpoint with a minimal request.

Any status other than 2xx is a hard stop. A `502` from the image endpoint is an upstream service blocker, not a prompt or reference-image problem.

## 3. Generate the Joint Pilot

```powershell
py scripts/generate_images.py `
  --manifest productions/609_quality_v3/pilot_keyframes.csv `
  --output-dir productions/609_quality_v3/keyframes `
  --state-file productions/609_quality_v3/keyframes/_generation_state.jsonl `
  --min-interval 15 `
  --timeout 300
```

The pilot covers:

- Scene 18: one character.
- Scene 45: two characters.
- Scene 58: four characters.

Do not generate the remaining scenes if any pilot fails.

## 4. Run Pilot Keyframe QA

```powershell
py scripts/keyframe_qa_v3.py run `
  --root productions/609_quality_v3 `
  --pilot-only
```

Expected reports:

```text
keyframes/qa/pilot_report.json
keyframes/qa/contact_sheet.jpg
```

Automatic checks cover:

- 1920x1080 and image integrity.
- Reference SHA-256.
- Reference-layout copying.
- Required identity presence.
- Wrong person and extra prominent face.

Visual review must inspect the local contact sheet on disk for:

- Scene relevance.
- Character-action correctness.
- No sticker/cutout look.
- No copied reference-board layout.

Approve one scene only after reviewing its current image:

```powershell
py scripts/keyframe_qa_v3.py review `
  --root productions/609_quality_v3 `
  --scene-id 18 `
  --operator local-reviewer `
  --reason "scene relevance, identity, and integration approved"
```

Review scenes 45 and 58 separately with the same command.

Any image change invalidates the manual review hash.

## 5. Generate and QA All 60 Keyframes

Only after all three pilots are approved:

```powershell
py scripts/generate_images.py `
  --manifest productions/609_quality_v3/keyframes.csv `
  --output-dir productions/609_quality_v3/keyframes `
  --state-file productions/609_quality_v3/keyframes/_generation_state.jsonl `
  --min-interval 15 `
  --timeout 300

py scripts/keyframe_qa_v3.py run `
  --root productions/609_quality_v3 `
  --manual-review productions/609_quality_v3/keyframes/qa/manual_review.json
```

Approval file:

```text
keyframes/qa/approved_keyframes_v3.json
```

It is schema version 3 and is written only when all 60 current keyframes are approved.

## 6. Generate Muse2API Video

Preflight:

```powershell
py scripts/generate_videos.py `
  --provider muse2api `
  --manifest productions/609_quality_v3/video_C_v3.csv `
  --output-dir productions/609_quality_v3/video_api/C `
  --approved-keyframes productions/609_quality_v3/keyframes/qa/approved_keyframes_v3.json `
  --preflight
```

Check the session:

```powershell
py scripts/generate_videos.py --provider muse2api --check-session
```

Submit:

```powershell
py scripts/generate_videos.py `
  --provider muse2api `
  --manifest productions/609_quality_v3/video_C_v3.csv `
  --output-dir productions/609_quality_v3/video_api/C `
  --state-file productions/609_quality_v3/video_api/C/_video_state.json `
  --approved-keyframes productions/609_quality_v3/keyframes/qa/approved_keyframes_v3.json `
  --max-concurrent 1 `
  --poll-interval 60 `
  --min-submit-interval 15 `
  --job-timeout 7200
```

Every downloaded clip is sampled at seven positions and checked for identity and keyframe composition drift. Failed tasks retry independently.

## 7. Assemble and Validate

```powershell
py scripts/assemble_video.py `
  --root productions/609_quality_v3 `
  --version C `
  --video-manifest productions/609_quality_v3/video_C_v3.csv `
  --approved-keyframes productions/609_quality_v3/keyframes/qa/approved_keyframes_v3.json `
  --identity-state productions/609_quality_v3/video_api/C/_video_state.json `
  --work-dir productions/609_quality_v3/assembly/C `
  --fps 30
```

Then run the final output validator with the v3 final file and assembly report.

## 8. Progress

```powershell
py scripts/sync_production_progress_v3.py `
  --root productions/609_quality_v3
```

`blocked_api` means the image endpoint has not produced a successful image and requires external recovery.

## Failure Rules

- `502` from the image endpoint: stop and rerun the service gate later.
- Missing or wrong character: repair the scene reference board or prompt.
- Reference-board layout leak: regenerate with a corrected reference organization.
- Scene/action mismatch: revise the scene contract.
- Sticker-like integration: do not pass manual review; regenerate.
- Stale approval hash: discard approval and re-QA.
- Video identity or composition failure: retry only that clip.

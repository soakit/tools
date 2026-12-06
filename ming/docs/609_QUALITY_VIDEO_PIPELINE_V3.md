# 609 Quality V3 Production Runbook

## Scope

V3 produces episode 609 under `productions/609_quality_v3` without modifying v1 or v2 runtime artifacts.

Keyframes are generated directly by Muse2API `muse-image` in ordered
multi-reference mode. Each cast member is sent as a separate reference image
in `screen_order`; the combined identity board is retained only for QA
leakage checks and is never sent to the image model.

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

V3 image and video keys come from the same DPAPI bundle:

```text
C:\Users\Administrator\.codex\secrets\ming-609-teleapi
```

Never place credential values in command arguments, Git, logs, reports, or
conversation output. V3 image generation uses `load_muse2api_key()`.

The credential bundle keeps the existing and New API channels separate:

| Channel | Environment | DPAPI loader | Base URL |
| --- | --- | --- | --- |
| Existing Muse2API | `MUSE2API_KEY` | `load_muse2api_key()` | `http://127.0.0.1:18610` |
| New API Muse | `NEW_API_MUSE_KEY` | `load_new_api_muse_key()` | `https://api.freeshengtu.com` |
| LYZM image | `LYZM_IMAGE_KEY` | `load_lyzm_image_key()` | `https://llm.lyzm.xyz` |

Both Muse channels expose `muse-image` and `muse-video`. The existing channel remains
the default. Select the isolated New API channel directly with:

```powershell
py scripts/generate_images.py `
  --manifest productions/609_quality_v3/keyframes.csv `
  --output-dir productions/609_quality_v3/keyframes `
  --state-file productions/609_quality_v3/keyframes/_generation_state.jsonl `
  --provider new-api-muse
```

The provider loads `load_new_api_muse_key()` and uses
`https://api.freeshengtu.com` automatically. It maps 16:9 requests to the
OpenAI-compatible `1792x1024` size and the normalizer crops to exact
`1920x1080`. The effective provider is written into the generation state so
local Muse2API and New API outputs never share a false reuse identity.

The LYZM channel is separate from the Muse channels. It exposes
`gpt-image-2`, `gpt-image-2.5`, and `gpt-image-2.6` through
`https://llm.lyzm.xyz/v1/images/generations`; it is registered as an additional
image channel and does not replace either Muse default.

The same New API account also exposes `gpt-image-2.6`,
`gpt-image-2.6-flare`, and `gpt-image-2.6-sunburst`. Select them through the
`new-api-image` provider:

```powershell
py scripts/generate_images.py `
  --manifest productions/609_quality_v3/identity_rebuild/flare/heads_manifest.csv `
  --output-dir productions/609_quality_v3/identity_rebuild/flare/candidates `
  --state-file productions/609_quality_v3/identity_rebuild/flare/_generation_state.jsonl `
  --provider new-api-image `
  --model gpt-image-2.6-flare
```

`new-api-image` reuses `load_new_api_muse_key()`, requests `1792x1024` for
16:9 work, accepts ordered `images` references, and requests `b64_json` so a
restricted media URL cannot break the download step. The selected production
model is `gpt-image-2.6-flare`: it preserved the 609 ink-cel/flat-gouache
style while giving the strongest facial separation in the eight-person pilot.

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
- 8 ordered per-character reference snapshots under `references/roles/`.
- No v1 keyframe is referenced by `keyframes.csv`.

## 2. Image Service Gate

Before pilot generation, verify the local Muse2API listener and model:

```powershell
$museKey = py -3 -c `
  "from scripts.teleapi_credentials import load_muse2api_key; print(load_muse2api_key())"
$models = Invoke-RestMethod `
  -Uri http://127.0.0.1:18610/v1/models `
  -Headers @{ Authorization = "Bearer $museKey" }
$models.data.id
Remove-Variable museKey
```

`muse-image` must be present. Any status other than 2xx is a hard stop. A `502`
from the image endpoint is an upstream service blocker, not a prompt or
reference-image problem.

## 3. Generate the Joint Pilot

```powershell
py scripts/generate_images.py `
  --manifest productions/609_quality_v3/pilot_keyframes.csv `
  --output-dir productions/609_quality_v3/keyframes `
  --state-file productions/609_quality_v3/keyframes/_generation_state.jsonl `
  --provider muse2api `
  --base-url http://127.0.0.1:18610 `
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
- Two-tier identity review: high-confidence matches auto-pass; confident
  borderlines with detector score at least 0.80, cosine at least 0.60 and a
  positive role margin become `review_required`. Wrong roles, insufficient
  margins and genuinely missing faces remain hard failures.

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
  --provider muse2api `
  --base-url http://127.0.0.1:18610 `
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

- Before replacing any existing keyframe, `save_generation` creates a
  byte-verified backup under
  `keyframes/_generation_backups/<UTC timestamp>_<PID>/`. If the backup cannot
  be created or verified, the overwrite is aborted and the original stays in
  place.
- Batch replacement of QA-rejected scenes requires explicit human approval.
  Generate candidates without `--overwrite` where practical, review them, and
  only then replace the approved scene.
- `413`: stop immediately; do not replay the manifest. Inline references are
  budgeted below 800k data-URL characters and the batch stops after the first
  413. Use the direct listener above. If a reverse proxy cannot be avoided,
  raise its `client_max_body_size` above 1 MiB.
- Muse quota exhaustion: stop the batch immediately, record
  `error_code=quota_exhausted`, and resume from the same state file after the
  account quota resets or another account is added. Do not retry the same
  quota error.
- `502` from the image endpoint: stop and rerun the service gate later.
- Missing reference snapshot: rerun the `references` command from step 1.
- Missing or wrong character: repair the scene reference board or prompt.
- Reference-board layout leak: regenerate with a corrected reference organization.
- Scene/action mismatch: revise the scene contract.
- Sticker-like integration: do not pass manual review; regenerate.
- Stale approval hash: discard approval and re-QA.
- Video identity or composition failure: retry only that clip.

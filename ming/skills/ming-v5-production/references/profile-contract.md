# V5 Profile Contract

## Contents

- Top-level fields
- Keyframe fields
- Video fields
- Version fields
- Assembly fields
- Invariants

## Top-level fields

`schema_version`: Must be `1`.

`episode_id`: Episode number or stable episode identifier. It is evidence only; the runner does not infer counts from it.

`episode_title`: Human-facing title used for default final filenames.

`repo_root`: Repository root used to resolve relative paths.

`source_root`: Previous production root. Leave empty in bootstrap mode.

`output_root`: New V5 production root. Must not be the source root.

`shots_csv`: Source storyboard rows. Required columns are `shot`, `shot_id`, `start_sec`, `end_sec`, `duration_sec`, `scene_id`, `scene_title`, `asset`, `motion`, `local_motion`, `video_prompt`, and `duration_api`.

`shots_review_csv`: Optional V5 review table. It must have the same row count and identical structural fields. It may override `motion`, `local_motion`, and `duration_api`.

`scene_casts`: Optional scene cast file copied into the output.

`identity_root`: Optional identity directory copied into `<output_root>\identity`. It must contain `identity_manifest.json` and the baseline report required by video identity QA. Reuse mode can inherit `<source_root>\identity` when this field is absent.

## Keyframe fields

`approved_manifest`: Approved keyframe JSON, schema 2 or 3. Each scene needs a unique `scene_id`, unique `name`, unique SHA-256, approved status, resolvable path, and decodable image.

`generation_manifest`: Source generation manifest. If absent, the runner creates a V5 generation manifest from approved scenes.

`reuse_mode`: `hardlink` or `copy`.

`approved_name`: Output approval filename. Defaults to `approved_keyframes_v5.json`.

Approved scenes may include scenes unused by the current shot table. Every scene referenced by a shot must exist in the approved manifest.

Relative keyframe paths may be resolved from:

1. the manifest directory and its ancestors
2. `repo_root`
3. `source_root`
4. `source_root\keyframes`

## Video fields

`reuse_from_source`: Boolean intent flag. Actual reuse still requires a readable clip and approved identity evidence.

`source_clip_dir`: Previous API clip pool, commonly `video_api\A_aligned`.

`source_state_file`: Previous `_video_state.json`.

`reuse_mode`: `hardlink` or `copy`.

`provider`: Video provider. The current supported values are `new-api-muse`, `muse2api`, and `teleapi`.

`base_url`: Optional provider base URL.

`max_concurrent`: Provider concurrency. `new-api-muse` requires `1`.
`teleapi` allows at most `2`.

`poll_interval`: Polling interval in seconds.

`min_submit_interval`: Minimum interval between submissions. Use at least `15` for the current provider.

`style_model_dir`: Optional local CLIP-style model directory for the independent video-pool audit.

`quality`: Optional quality-audit settings:

- `min_motion_mean_diff`: Minimum mean frame difference for an expected-motion API clip. Default `1.0`.
- `max_near_static_sec`: Maximum continuous near-static duration. Default `0.5`.
- `allow_static_shots`: Explicit shot IDs exempted from the motion gate. Keep empty unless the shot contract explicitly requires a static hold. Never add a shot merely to hide a freeze; a replacement clip must be audited again without the old exemption.

Credentials are loaded by the repository scripts from environment variables or Windows DPAPI. Do not put credentials in the profile.

## Version fields

Each key in `versions` produces one output version. `A` is required. Use uppercase version keys.

Use one selection form per version:

```json
{
  "api_manifest": "productions/610_quality_v4/video_B_v4.csv"
}
```

or:

```json
{
  "api_shots": ["610_s001", "610_s004"]
}
```

`api_shots: "all"` selects every shot for version A.

An `api_manifest` supplies shot names from its `name` column. Other columns are ignored because V5 rebuilds prompts, durations, sizes, and references from `shots.csv`.

Version B and C shot sets must be subsets of version A. Local shots are all shots outside that version's API set.

`output_name` optionally sets the final filename for that version.

## Assembly fields

`audio`: Narration WAV path.

`subtitle`: Subtitle SRT path.

`fps`: Integer frame rate, normally `30`.

`width` and `height`: Output dimensions, normally `1920` and `1080`.

`preset`: ffmpeg preset, normally `medium`.

`crf`: H.264 quality value, normally `20`.

## Invariants

- `output_root` must differ from `source_root`.
- Shot IDs must be unique.
- Timeline starts at zero and is contiguous within `0.001` seconds.
- A shot's `end_sec - start_sec` must equal `duration_sec`.
- Frames use per-shot ceiling boundaries, matching assembly behavior.
- Keyframe SHA-256 values must match actual file bytes.
- B/C API selections cannot introduce shots absent from A.
- Changed approved scenes invalidate all dependent shots.
- Motion overrides invalidate their shots.
- Every identity-approved clip hash must match the video state.
- The audit receipt must match the current video state, version manifests, and all A-pool clip hashes.

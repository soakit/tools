# 609 Quality Video Pipeline

This document describes the reproducible A/B/C video pipeline used for episode 609. Runtime media and credentials stay outside Git.

## Inputs

- Episode timeline: `productions/609_quality_v1/shots.csv`
- Keyframe manifest: `productions/609_quality_v1/keyframes.csv`
- Video manifests: `productions/609_quality_v1/video_A.csv`, `video_B.csv`, and `video_C.csv`
- Narration audio: `srts_continued_audio/audio/第609集_夏言的死穴.wav`
- Subtitle: `srts_continued_audio/srts/第609集_夏言的死穴.srt`
- Video session cookie: inject through `TELEAPI_VIDEO_SESSION`; never commit it

## Production Flow

1. Validate keyframes before submitting video jobs.
2. Preflight every prompt, duration, size, and unique reference image.
3. Submit A-version jobs with at most two concurrent jobs.
4. Poll at most once every 60 seconds and persist state after every transition.
5. Validate every downloaded clip by decoding the complete media stream.
6. Assemble A/B/C with 30 fps, 1920x1080, H.264 video, and AAC audio.
7. Validate each final file by decoding the complete output and checking stream metadata, duration, codecs, dimensions, and API/local clip counts.

## Commands

```powershell
# Submit and poll A-version jobs. The cookie is process-scoped only.
$env:TELEAPI_VIDEO_SESSION = '<session>'
py -3 scripts/generate_videos.py `
  --manifest productions/609_quality_v1/video_A.csv `
  --output-dir productions/609_quality_v1/video_api/A `
  --max-concurrent 2 `
  --poll-interval 60 `
  --job-timeout 21600

# Validate all downloaded A-version clips.
py -3 scripts/validate_video_clips.py `
  --manifest productions/609_quality_v1/video_A.csv `
  --clip-dir productions/609_quality_v1/video_api/A `
  --report productions/609_quality_v1/video_api/A/_clip_validation.json

# Assemble one version. B and C reuse A API clips when --api-source-version A is set.
py -3 scripts/assemble_video.py `
  --root productions/609_quality_v1 `
  --version A `
  --audio srts_continued_audio/audio/第609集_夏言的死穴.wav `
  --subtitle srts_continued_audio/srts/第609集_夏言的死穴.srt `
  --output productions/609_quality_v1/final/第609集_夏言的死穴_A.mp4 `
  --work-dir productions/609_quality_v1/assembly/A `
  --preset medium `
  --crf 20

# Validate all three assembled versions.
py -3 scripts/validate_final_outputs.py `
  --output-dir productions/609_quality_v1/final `
  --assembly-root productions/609_quality_v1/assembly `
  --prefix 第609集_夏言的死穴 `
  --duration 460.18 `
  --report productions/609_quality_v1/final/_final_validation.json

# Refresh persisted production progress.
py -3 scripts/sync_production_progress.py --root productions/609_quality_v1
```

## Accepted Scope

- A: 75 API clips and 0 local clips
- B: 42 API clips and 33 local clips
- C: 25 API clips and 50 local clips
- Timeline duration: 460.18 seconds
- Final frame count: 13806 frames at 30 fps

Downloaded video, keyframes, assembled clips, final MP4 files, logs, and credentials are intentionally excluded from Git.

## Recovery Rules

- Keep exactly one generator process running.
- Resume from `_video_state.json`; completed jobs must not be submitted again.
- Retry transient downloads without discarding a completed upstream job.
- Treat repeated upstream generation failures as task-specific and retry only the failed shots after a low-frequency delay.
- Never inline image data URLs, base64, screenshots, or image previews in model conversations.

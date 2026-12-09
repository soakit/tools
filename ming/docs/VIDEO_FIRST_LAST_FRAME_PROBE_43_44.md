# First/Last Frame Video Probe: Keyframes 43 and 44

Date: 2026-12-07

## Question

Can the current `muse-video` channel accept keyframe 43 as the first frame and
keyframe 44 as the last frame?

## Inputs

| Role | Keyframe | SHA-256 |
| --- | --- | --- |
| First frame | `productions/609_quality_v4/keyframes/43_难以下手.png` | `aabc288509cfac2eef6d4b4f0f95f3eb7ca4bfd09388b59d5cdbc1eb4956a683` |
| Last frame | `productions/609_quality_v4/keyframes/44_一策定杀.png` | `98f0b1e1e3612a34ab7a6623cad04e4bc7a7ee12ab12c78abd98e1ccda078a1e` |

Both files are approved scene keyframes. They were compressed to the existing
video reference envelope: 1536x864 JPEG, quality 88, encoded as data URLs.

## API Result

Provider: `new-api-muse`

Endpoint: `POST https://api.freeshengtu.com/v1/videos`

The gateway rejected these attempts with HTTP 400 before any video job was
created:

- `metadata.image_tail`
- top-level `image_tail`
- top-level `end_image`
- top-level `last_frame`
- top-level `last_frame_image`
- top-level `tail_image`
- top-level `image_end`
- top-level `end_frame`
- top-level `last_image`

The accepted payload uses the standard `image` field for the first frame and an
`images` array for the ordered two-frame contract:

```json
{
  "model": "muse-video",
  "prompt": "从首帧自然过渡到尾帧……",
  "duration": 5,
  "size": "1920x1080",
  "image": "<43 data URL>",
  "images": [
    "<43 data URL>",
    "<44 data URL>"
  ]
}
```

Accepted job: `task_wXUaJAS2wiV8cU94evJbkv7W6pWas7yy`

## Output

- Video: `productions/609_quality_v4/frame_lock_probe_43_44/609_frame_lock_43_44.mp4`
- Duration: 5.0 seconds
- Decoded video: H.264, 1248x704, 24 fps
- Audio: AAC
- SHA-256: `91d5e9f2e7ca9e5a86aceb919a9b24e0c7f6a803376bf5704ea2b27c9b6687c1`
- Endpoint contact sheet: `productions/609_quality_v4/frame_lock_probe_43_44/43_44_endpoint_contact.jpg`
- Nine-frame sequence sheet: `productions/609_quality_v4/frame_lock_probe_43_44/43_44_sequence_contact.jpg`
- Machine-readable report: `productions/609_quality_v4/frame_lock_probe_43_44/_probe_report.json`

## Endpoint Comparison

The existing video keyframe gate uses a dHash threshold of 28.

| Comparison | dHash distance | Pixel mean absolute difference |
| --- | ---: | ---: |
| Output first frame vs keyframe 43 | 9 | 25.64 |
| Output first frame vs keyframe 44 | 31 | 36.17 |
| Output last frame vs keyframe 44 | 22 | 35.86 |
| Output last frame vs keyframe 43 | 26 | 36.83 |
| Keyframe 43 vs keyframe 44 | 30 | not measured |

## Verdict

- `images: [43, 44]` is accepted and does condition both ends of the video.
- The first frame closely follows keyframe 43.
- The last frame follows keyframe 44's scene, cast arrangement, pose, and action
  direction, and passes the current dHash continuity threshold.
- The last frame is not pixel-identical to keyframe 44. The map artwork,
  framing, character spacing, and costume details differ.
- Therefore this is a usable first/last-frame condition, not a strict final-frame
  lock. Pixel-identical endpoints still require an assembly-layer anchor.
- The returned video is 1248x704 at 24 fps despite the requested
  `1920x1080`. Production therefore still needs the existing normalization and
  exact-timeline fit before assembly.

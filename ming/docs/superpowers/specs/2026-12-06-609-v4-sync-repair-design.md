# 609 V4 A/B/C Timeline and Transition Repair Design

## Status

This specification is the implementation authority for repairing episode 609
V4 after the first A/B/C assembly.

## Goal

Produce three new aligned A/B/C outputs that:

1. use every approved keyframe for the narration beat it actually depicts;
2. keep every video shot on the exact subtitle/audio timeline;
3. never compensate for a short provider clip by moving the next cut;
4. visually anchor adjacent shots that reuse one keyframe at both sides of the
   cut, so the next shot does not jump back to the keyframe's opening pose.

The existing `_v4.mp4` outputs remain untouched. New outputs use `_v4_aligned`.

## Evidence and Root Causes

The current 75-shot timeline is gap-free and starts at zero, but semantic scene
selection is wrong in several contiguous narrative ranges:

- segment 15 uses scene 13 although it begins the pursuit and return;
- segments 16-21 are broadly one scene behind the narrative;
- segment 31 uses scene 24 when the narration explicitly begins writing a
  proclamation;
- segments 34-39 are one scene behind the imperial approval, cabinet review,
  Xia Yan support, and Yan Song snub sequence;
- segment 51 uses scene 49 when the narration introduces the imperial edict;
- segments 53-56 are one scene behind Yan Song's run home and the father-son
  plotting sequence.

The current assembler also probes provider clip duration and assigns any missing
frames to the next shot. A produced clip may therefore run to its actual end at
an earlier subtitle time, while the following visual starts later than its
narration. This creates the reported "video ends, then falls back to a
keyframe/next scene" effect.

Finally, 12 existing adjacency groups share one keyframe. Independent provider
clips each start from that keyframe, so a cut between them rewinds the action to
the same opening pose.

## Non-Goals

- Do not regenerate keyframes.
- Do not add or change approved character identities.
- Do not submit new video API jobs when an approved clip for the required scene
  already exists in the A pool.
- Do not alter the narration audio or subtitle text.
- Do not overwrite the existing V4 outputs or approved source pool.

## Semantic Timeline Contract

`scripts/build_609_quality.py` owns a single 75-entry `SEGMENT_SCENES` tuple.
It maps one QA narration segment to one approved scene.

The corrected mapping has these binding beats:

| Shot | Narration beat | Scene |
| --- | --- | --- |
| `609_s015` | pursuit and victorious return | 15 |
| `609_s016` | soldiers wonder; Zeng Xian smiles | 16 |
| `609_s017` | birds are especially noisy | 17 |
| `609_s018` | birds are startled by Mongol cavalry | 17 |
| `609_s019` | pride becomes Zeng Xian's weakness | 18 |
| `609_s020` | victory prompts a memorial | 18 |
| `609_s021` | propose recovering the Ordos | 19 |
| `609_s031` | border suffering finally makes Zeng Xian act | 24 |
| `609_s032` | Zeng Xian writes the proclamation | 25 |
| `609_s034` | emperor considers the proposal | 27 |
| `609_s035` | approval reaches the cabinet | 28 |
| `609_s036` | cabinet reviews the proposal | 29 |
| `609_s037` | Xia Yan writes another memorial | 31 |
| `609_s038` | Xia Yan ignores Yan Song | 32 |
| `609_s039` | Yan Song normally follows Xia Yan | 33 |
| `609_s051` | emperor suddenly issues an edict | 39 |
| `609_s053` | Yan Song reads it and runs home | 40 |
| `609_s054` | he seeks his son to plan | 41 |
| `609_s055` | Yan Shifan calls for impeachment | 41 |
| `609_s056` | Yan Song hesitates to proceed | 42 |

Scenes 13, 14, 30, and 49 remain valid approved art but are intentionally unused by
this 75-segment cut because their beats are represented more precisely by
adjacent scenes. Tests must assert the exact unused set rather than requiring
that every approved keyframe appears in the timeline.

## Existing Clip Reuse Contract

Every corrected scene already has an approved clip in the A pool. A repair map
reuses those clips under the corrected shot names:

| Corrected shots | Source A shots |
| --- | --- |
| `609_s015`-`609_s021` | `609_s016`, `609_s018`, `609_s019`, `609_s019`, `609_s020`, `609_s021`, `609_s023` |
| `609_s031` | `609_s032` |
| `609_s034`-`609_s039` | `609_s035`, `609_s036`, `609_s037`, `609_s038`, `609_s039`, `609_s040` |
| `609_s051` | `609_s053` |
| `609_s053`-`609_s056` | `609_s054`, `609_s055`, `609_s056`, `609_s057` |

When one source clip feeds multiple consecutive shots, those shots use
different source offsets where possible so the second shot is not an exact
restart of the first.

The aligned clip pool is a new directory. Source clips are copied or hard-linked
without modifying the existing pool. A JSON provenance report records source
shot, source SHA-256, target SHA-256, source offset, and reason.

The assembly verifier requires every target API shot to have a source mapping
or an unchanged same-shot mapping. Missing, unapproved, hash-mismatched, or
stale source clips fail closed.

## Exact Timeline Fit

The video timeline is authoritative. Provider duration no longer redistributes
frames between shots.

For each API shot:

- compute the exact frame count from subtitle-derived start/end times;
- use available source frames when the source is long enough, trimming excess;
- when the source is short by no more than 10%, slow playback just enough to
  fill the required frames;
- when the source is short by more than 10%, fail and identify the clip for
  regeneration;
- never clone-pad beyond one frame of codec rounding;
- never move the following shot's boundary.

The report records `source_duration_sec`, `target_duration_sec`,
`retime_factor`, `trimmed_sec`, and `added_frames` for every API shot.

## Continuity Anchoring

Adjacent shots that reuse the same approved keyframe are marked as a continuity
group. If a shot is inside such a group:

- its first 8 frames converge from the keyframe into the source action;
- its last 8 frames converge from the source action back to the keyframe;
- the outgoing last frame and incoming first frame therefore match the same
  approved still instead of unrelated generated poses;
- shot duration and narration timing do not change.

The anchor is a short overlay/ramp, not a long freeze and not a timeline
extension. A hard cut remains allowed at intentional scene changes.

The assembly report records every anchored boundary and its frame count.

## Output and Evidence

New production artifacts:

```text
productions/609_quality_v4/video_api/A_aligned/
productions/609_quality_v4/video_A_v4_aligned.csv
productions/609_quality_v4/video_B_v4_aligned.csv
productions/609_quality_v4/video_C_v4_aligned.csv
productions/609_quality_v4/assembly_aligned/{A,B,C}/
productions/609_quality_v4/final/第609集_夏言的死穴_{A,B,C}_v4_aligned.mp4
```

New evidence:

```text
productions/609_quality_v4/assembly_aligned/timeline_sync_audit.json
productions/609_quality_v4/assembly_aligned/continuity_transitions.json
productions/609_quality_v4/assembly_aligned/_final_validation_ABC.json
docs/609_QUALITY_V4_SYNC_REPAIR_REPORT.md
```

## Acceptance Criteria

- `SEGMENT_SCENES` contains 75 entries, covers audio from 0 to 460.18 seconds,
  and matches the binding semantic beats above.
- A has 75 API and 0 local shots; B has 42 API and 33 local shots; C has 25 API
  and 50 local shots.
- Each version has exactly 13806 video frames and one AAC 48kHz audio stream.
- Every shot begins within one frame of its subtitle/QA-derived boundary.
- No `timeline_duration_adjustments` move content into the next shot.
- Every short API shot within the 10% limit is fitted without a frozen tail.
- Every same-keyframe adjacency has an 8-frame endpoint anchor on both sides.
- Every decoded output passes the independent validator.
- No old V4 artifact is overwritten.

## Testing Strategy

- Unit tests use hand-derived literal scene mappings, not the production tuple
  as both expected and actual.
- Duration tests use explicit fake provider durations and fixed target frame
  counts.
- Filter tests assert observable dimensions, duration, frame count, and endpoint
  similarity from real FFmpeg output.
- Assembly tests verify report entries and rejection paths.
- Final QA probes all generated MP4s, counts decoded frames, samples continuity
  joints, and validates A/V timing.

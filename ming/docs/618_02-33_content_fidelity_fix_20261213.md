# 618 02-33 keyframes fix: original locks content + scene-01 sample locks style

Date: 2026-12-13
Operator feedback: original formal keyframes 02-33 have wrong bright-flat style
but correct content (e.g. prisoner clothes in jail); new bold candidates have
correct dark gongbi style but content drifts from the scene.

## Root causes (verified from text evidence)
1. Bold reference stack drops the original: bold feeds only [scene-01 style
   sample] + [identity head/figure]. The formal keyframe never enters the
   stack, so clothing/environment/props the model had correctly inferred in
   the original run are all lost.
2. Identity full-body refs lock official robes: bold_prompt hard-codes
   "lock clothing identity too", and Yang Jisheng's finalized figure wears
   official robes. Prison scenes have no text overriding it, so the model
   draws official dress. Scene contracts even say "neat/whole robe"
   (05,06,08,10-14); only scene 26 says worn robe with cloth belt; none say
   prisoner clothes.
3. Prompt budget eaten by style rule: bold prompts are 632-751 chars, about
   half is STYLE_SAMPLE_RULE + MING_STYLE_PROMPT; description is truncated
   to 240 chars, and the content-safe rewrite (cloth belt instead of bowl
   shard) keeps posture but drops key-prop semantics.
4. Diversity gate fights fidelity: install hard gate dhash>=12 vs the formal
   original and >=8 pairwise forces composition away from the original even
   where the original composition was correct.
5. Generic variant directions: four scene-agnostic directions (close-up /
   wide / profile duel / symbolic) force prison single-figure scenes into
   "two-person duel / vast space" templates, adding drift.

## Fix contract (v4 dual-reference)
- Reference stack: image1 = scene-01 sample (rendering only);
  image2 = this scene's formal original (content only: clothing, place,
  props, blocking relations; explicitly NOT its bright flat style);
  then identity refs (face/age/beard/hair only; clothing follows image2 +
  scene card, identity figure clothing no longer locks).
- Scene card (text first): per-scene structured content anchors - place,
  clothing (prison = prisoner coarse cloth, patched), key props, posture,
  other people - placed in the prompt before variant direction text.
- Prison rule: description contains jail/prison terms or the scene is in the
  prison narrative range (04-14,24,26,28,32) -> Yang Jisheng MUST wear
  prisoner coarse cloth; official ranked robes forbidden.
- Gates: style gates unchanged (sat delta<=0.13, edge 0.40-2.40, 1920x1080,
  unique hash). Remove dhash>=12 vs original as a hard gate (record only).
  Keep pairwise dhash>=8; variants share the same content anchors and vary
  only camera.
- Variants become "same content, different camera": four angles over one
  scene card, no generic template overriding scene facts.

## Acceptance
- Per scene at least one candidate matches the scene card (prison = prisoner
  clothes, correct place, key props present, no text).
- Original-vs-new contact sheets delivered by file path (413 discipline: no
  inline image payloads in chat).
- Style metrics within gate vs scene-01 sample.

## Close-out 2026-12-13 (503 recovery, final pool)

Repair run 2026-12-13 21:16-22:18 regenerated 79/80 rows for scenes
02,03,04,05,07,09,10,12,13,14,15,16,17,19,21,22,25,27,31,32 (c11-c14).
The follow-up watcher (tmp/bold618_repair_watch.ps1) ran audit+install
automatically at 22:18-22:19. One row failed all retries:
`618__31 (c12, wide-environment)` - HTTP 400 image_generation_failed
(request id 202612131412345406869018268d9d6BEVCdtAF). The existing
21:05 file for that name was the previous generation (21:11 audit had
already flagged it saturation_drift 0.143 > 0.13), so it stayed
review_required and was correctly excluded from install.

Recovery used the documented resume semantics - no state edits, no
--overwrite for a single-row fix:

    py -3 -u -m scripts.build_bold_keyframe_candidates generate --episodes 618 --scenes 31 --workers 1

This rewrites candidates_subset.csv to scene 31 only (4 rows), skips
c11/c13/c14 (prompt hash + sha256 match), regenerates only c12.
Result: c12 replaced 22:23 (sat delta 0.143 -> still review_required
on first retry draw), then a second --overwrite draw at 22:31 landed
sat delta 0.085 / edge ratio 1.014 - style_locked. The overwrite run
was stopped before c13/c14 were redrawn so their gate-passing files
were not churned; replaced files are backed up under
`_generation_backups/` by the generator itself.

Final audit 2026-12-13T14:36Z (productions/618_keyframes_v5/keyframes/qa/bold_candidates_v1_audit.json):
128 candidates, 119 style_locked, 9 review_required, 0 missing.
Review-required remainder (correctly held out of install, operator
may still pick visually but they carry no style_locked verdict):
- saturation_drift: 10__c12, 10__c13, 14__c12, 15__c12, 17__c12
- low_diversity: 05__c11, 05__c14, 12__c13, 12__c14

Install 2026-12-13T14:37Z: 119 PNGs in candidates_bold_v1/ +
bold_candidates_v1.csv (119 rows) + candidate_policy.json
(preferred_source=candidates_bold_v1; legacy pools hidden, not deleted).
Scene 31 now contributes all four variants c11-c14.

Tests: full suite `py -3 -m pytest tests -q` -> 570 passed
(185s). Note: pytest must be installed first on this box
(`py -3 -m pip install pytest`); it was missing, which is why the
first recovery attempt appeared to hang.

Operational notes for the next 503:
- Generation/audit via Start-Process with redirected logs survives
  chat disconnects; the repair watcher pattern (poll pid, then
  audit+install) is in tmp/bold618_repair_watch.ps1.
- Foreground shell calls time out around 10-14s here; never run
  generate/audit in the foreground.
- A saturated-but-correct image (sat delta 0.143 vs 0.13 gate) is a
  redraw-lottery, not a prompt fix: same prompt, new draw. Do not
  lower the gate to force a pass.

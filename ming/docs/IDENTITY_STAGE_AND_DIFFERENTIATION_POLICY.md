# Identity, Stage, Expression, and Differentiation Policy

## Purpose

Character identity is a stable asset. Age, social role, costume, posture, and
expression are presentation states. They must not be treated as unrelated
people, and they must not be used as an excuse to redraw the face freely.

This policy applies to character heads, full-body figures, reference boards,
keyframes, and video QA.

## Core Model

Every character uses these separate concepts:

- `identity_id`: permanent character identifier.
- `identity_invariants`: facial geometry that must remain recognizable across
  every stage.
- `stage_id`: a materially different age or social-role phase.
- `stage_overrides`: age, hair, facial hair, body, costume, injuries, and other
  changes that are expected within that phase.
- `presentation`: expression, emotion, gesture, pose, lighting, and scene
  context.

An expression change alone is never a new stage asset. Anger, fear, exhaustion,
arrogance, imprisonment, or political downfall are expressed in the scene
prompt using the same approved identity head.

Examples:

- Qiu Luan before and after losing power uses one identity head. The fall is
  expressed through sweat, sleepless eyes, posture, and the scene.
- Yan Shifan in power and in disgrace uses one identity head. The fall changes
  grooming, clothing condition, posture, and expression, not facial identity.
- Young monk, rebel commander, emperor, and elderly emperor can be separate
  stages when age and social presentation materially change.

## Stage Lineage

Materially different stages must form a lineage rather than four unrelated
portraits.

1. Establish a master identity anchor.
2. Generate the nearest adjacent stage from the master and previous stage.
3. Preserve invariant geometry.
4. Apply age and status changes through `stage_overrides`.
5. Check both identity continuity and stage plausibility.

For Zhu Yuanzhang, a workable lineage is:

- `young_monk`: younger face, shaved head, coarse robe, lean build.
- `rebel_prime`: same eye spacing, brow ridge, nose, mouth, and ear shape;
  weathered skin, short beard, red turban or armor.
- `emperor_prime`: same underlying geometry; fuller face and imperial costume.
- `emperor_elder`: same geometry; deeper creases, grey beard, age-related
  changes.

Invariant traits should include face outline, interpupillary distance, eye
shape, brow ridge, nose bridge and length, mouth width, chin shape, and ear
shape. Age may change soft tissue, skin, hair, and body weight without changing
the underlying person.

## Reference-Based Heads

When a reliable portrait exists, generation must be a style conversion rather
than free invention:

- Preserve the source portrait's facial geometry.
- Change only rendering medium, palette, line treatment, background, and
  approved costume normalization.
- Require the target character to rank first against the set of historical
  references.
- Inspect the source portrait and generated head side by side.

Current reliable-reference identities for 609:

- Yan Song: `character_refs/yan_song_portrait.jpg`
- Zhang Cong: `character_refs/zhang_cong_portrait.jpg`
- Jiajing: `character_refs/jiajing_portrait.jpg`

Search-result images marked as unverified metadata do not automatically count
as reliable identity references.

## No-Reference Identity Cards

When no reliable portrait exists, each character requires a structured identity
card. A short prose description such as "square face, thick brows, beard" is
not sufficient because it collapses many characters into the same template.

Each card records:

- face silhouette and jaw
- forehead and cheekbones
- eyebrow shape and spacing
- eye size, spacing, eyelids, and gaze
- nose bridge, length, tip, and wings
- mouth width, lip volume, and corners
- chin and facial-hair pattern
- skin tone, age, and weathering
- build, neck, shoulders, and habitual posture
- costume silhouette and identity cues
- three nearest visual conflicts
- explicit features that those conflicting characters reserve for themselves

The generated head must satisfy the positive card and avoid the negative
identity anchors.

## Current 609 No-Reference Cards

### Yan Shifan

- Extremely broad, fleshy round face with a short thick neck.
- Heavy cheeks and an obese build.
- One clouded blind eye; the other eye narrow and cunning.
- Short thick brows, broad nose, cruel curling lips, sparse moustache.
- Must not become Qiu Luan's sighted, broad-jawed military face or Lu Bing's
  disciplined square face.

### Lu Bing

- Strong square face with a severe jaw.
- Heavy straight brows and deep-set watchful eyes.
- Broad nose, trimmed moustache, controlled military severity.
- Must not become Qiu Luan's soft-jowled, smug face or Zeng Xian's lean,
  wide-set-eyed face.

### Xia Yan

- Long dignified rectangular face with a strong brow ridge.
- Direct eyes, prominent nose, trim grey moustache and narrow grey beard.
- Rigid upright posture and senior civil-official bearing.
- Must not become Yan Song's hollow, extremely gaunt face or Zhang Cong's
  compact-chinned face.

### Zeng Xian

- Lean rectangular face with a clear frontier bearing.
- Straight stern brows, wide-set clear eyes, high nose bridge, tight mouth.
- Short black moustache and compact goatee, sun-weathered skin.
- Must not become Lu Bing's broad square face or Qiu Luan's soft heavy jowls.

### Qiu Luan

- Broad round-cornered face with soft, heavy, sagging jowls.
- Short broad forehead, small half-lidded smug eyes with slightly uneven
  eyelids, short thick slanting brows.
- Short broad flat nose, full pouty lips, thick black moustache, clean chin.
- Short powerful neck and arrogant military posture; not extremely obese.
- Both eyes are sighted.
- Must not copy Yan Shifan's blind eye and obesity, Lu Bing's chiseled severe
  jaw and deep-set watchful eyes, or Zeng Xian's lean long face.

## Relationship-Aware Similarity

Blood or other close relationships do not create an automatic similarity
exception.

A related pair may exceed the unrelated threshold only when the identity card
explicitly documents:

- the relationship
- shared facial traits
- mandatory differentiating traits
- visual evidence that each person is still individually identifiable

For example, Yan Song and Yan Shifan may share broad historical-period cues, but
their current designs must keep Yan Song long and gaunt and Yan Shifan broad,
obese, and one-eyed. Similarity without those checks is a failure, not an
exception.

## Review and Gate Order

1. Generate and review heads.
2. Human approves one identity head per character.
3. Generate full-body figures from the approved heads.
4. Human reviews the corresponding figures.
5. Only then update canonical production assets and downstream scenes.

Working defaults:

- single detectable face for a head
- same-person adjacent stage similarity `>= 0.60`
- same-person distant stage similarity `>= 0.50`
- unrelated character similarity `<= 0.55`
- full-body figure to approved head top-1 with similarity `>= 0.60`
- related-character similarity requires the documented relationship check

Thresholds are calibrated against human-approved examples. Relative identity
ranking and trait conformity take precedence over one global cosine score.

## Prohibited Technique

Do not cut, warp, feather, or paste a face patch from a head image onto a
full-body figure. Such composites have visible dark halos, incorrect
perspective, mismatched line work, and disconnected jaw/neck anatomy.

Identity must be achieved during generation using ordered reference images,
clear structural descriptions, and human review.

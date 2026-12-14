const STATUS_VALUES = new Set([
  "all",
  "ready",
  "pending",
  "draft",
  "finalized",
  "missing",
]);

function numeric(value, fallback) {
  const result = Number(value);
  return Number.isFinite(result) ? result : fallback;
}

export function sceneKey(episode, sceneId) {
  return `${Number(episode)}:${String(sceneId)}`;
}

export function normalizeReviewFilters(saved, data) {
  const range = data?.episode_range ?? { start: 610, end: 620 };
  const minimum = numeric(range.start, 610);
  const maximum = numeric(range.end, 620);
  let startEpisode = Math.min(
    maximum,
    Math.max(minimum, numeric(saved?.startEpisode, minimum)),
  );
  let endEpisode = Math.min(
    maximum,
    Math.max(minimum, numeric(saved?.endEpisode, maximum)),
  );
  if (startEpisode > endEpisode) {
    [startEpisode, endEpisode] = [endEpisode, startEpisode];
  }
  return {
    startEpisode,
    endEpisode,
    query: typeof saved?.query === "string" ? saved.query : "",
    status: STATUS_VALUES.has(saved?.status) ? saved.status : "all",
  };
}

export function selectedCandidateFor(scene, drafts) {
  const draftId = drafts?.get(sceneKey(scene.episode, scene.scene_id));
  const draft = scene?.candidates?.find((candidate) => candidate.id === draftId);
  if (draft) {
    return draft;
  }
  const finalized = scene?.candidates?.find(
    (candidate) => candidate.id === scene?.finalization?.candidate_id,
  );
  return finalized ?? null;
}

export function sceneReviewState(scene, drafts) {
  const hasDraft = Boolean(
    scene?.candidates?.some(
      (candidate) =>
        candidate.id === drafts?.get(sceneKey(scene.episode, scene.scene_id)),
    ),
  );
  if (hasDraft) {
    return "draft";
  }
  if (scene?.finalization) {
    return "finalized";
  }
  if (scene?.candidates?.length) {
    return "ready";
  }
  return "missing";
}

function sceneMatchesQuery(scene, episode, query) {
  const needle = query.trim().toLocaleLowerCase("zh-CN");
  if (!needle) {
    return true;
  }
  const values = [
    episode.title,
    scene.scene_id,
    scene.title,
    scene.note,
    scene.prompt,
    scene.scene,
    scene.source_scene,
    scene.asset,
    scene.source_asset,
    ...(scene.candidates ?? []).flatMap((candidate) => [
      candidate.filename,
      candidate.label,
      candidate.source,
    ]),
  ];
  return values.some((value) =>
    String(value ?? "")
      .toLocaleLowerCase("zh-CN")
      .includes(needle),
  );
}

function matchesStatus(scene, status, drafts) {
  if (status === "all") {
    return true;
  }
  const state = sceneReviewState(scene, drafts);
  if (status === "pending") {
    return state === "ready";
  }
  if (status === "ready") {
    return state === "ready" || state === "draft";
  }
  return state === status;
}

export function filterReviewEpisodes(data, filters, drafts = new Map()) {
  const query = String(filters?.query ?? "");
  const status = STATUS_VALUES.has(filters?.status) ? filters.status : "all";
  const start = numeric(filters?.startEpisode, data?.episode_range?.start ?? 610);
  const end = numeric(filters?.endEpisode, data?.episode_range?.end ?? 620);
  const output = [];
  for (const episode of data?.episodes ?? []) {
    if (episode.episode < start || episode.episode > end) {
      continue;
    }
    const scenes = (episode.scenes ?? []).filter(
      (scene) =>
        sceneMatchesQuery(scene, episode, query) &&
        matchesStatus(scene, status, drafts),
    );
    if (!scenes.length) {
      continue;
    }
    output.push({
      ...episode,
      scenes,
      scene_count: scenes.length,
    });
  }
  return output;
}

export function countSceneStates(data, drafts = new Map()) {
  const counts = {
    all: 0,
    ready: 0,
    pending: 0,
    draft: 0,
    finalized: 0,
    missing: 0,
  };
  for (const episode of data?.episodes ?? []) {
    for (const scene of episode.scenes ?? []) {
      counts.all += 1;
      const state = sceneReviewState(scene, drafts);
      if (state === "ready") {
        counts.ready += 1;
        counts.pending += 1;
      } else if (state === "draft") {
        counts.ready += 1;
        counts.draft += 1;
      } else {
        counts[state] += 1;
      }
    }
  }
  return counts;
}

export function candidateById(scene, candidateId) {
  return (
    scene?.candidates?.find((candidate) => candidate.id === candidateId) ?? null
  );
}

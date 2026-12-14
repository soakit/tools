import assert from "node:assert/strict";
import { test } from "node:test";

import {
  countSceneStates,
  filterReviewEpisodes,
  normalizeReviewFilters,
  sceneKey,
  selectedCandidateFor,
} from "../review/keyframe_review/core.mjs";

const data = {
  episode_range: { start: 610, end: 620 },
  episodes: [
    {
      episode: 610,
      title: "夏言弃市",
      scene_count: 2,
      scenes: [
        {
          episode: 610,
          scene_id: "01",
          title: "殿前对峙",
          note: "夏言与严嵩在殿中对峙",
          candidates: [
            { id: "610-01-a", label: "原稿" },
            { id: "610-01-b", label: "c02" },
          ],
          finalization: null,
          status: "pending",
        },
        {
          episode: 610,
          scene_id: "02",
          title: "灯下隐忍",
          note: "徐阶独自忍耐",
          candidates: [],
          finalization: null,
          status: "missing",
        },
      ],
    },
    {
      episode: 611,
      title: "隐藏的精英",
      scene_count: 1,
      scenes: [
        {
          episode: 611,
          scene_id: "01",
          title: "死讯传来",
          note: "徐阶得知夏言死讯",
          candidates: [{ id: "611-01-a", label: "原稿" }],
          finalization: { candidate_id: "611-01-a" },
          status: "finalized",
        },
      ],
    },
  ],
};

test("normalizes saved filters into the available episode range", () => {
  const filters = normalizeReviewFilters(
    {
      startEpisode: 600,
      endEpisode: 620,
      query: "  徐阶  ",
      status: "draft",
    },
    data,
  );

  assert.deepEqual(filters, {
    startEpisode: 610,
    endEpisode: 620,
    query: "  徐阶  ",
    status: "draft",
  });
});

test("filters episodes by range, search text, status, and drafts", () => {
  const drafts = new Map([["610:01", "610-01-b"]]);
  const result = filterReviewEpisodes(data, {
    startEpisode: 610,
    endEpisode: 610,
    query: "殿前",
    status: "draft",
  }, drafts);

  assert.equal(result.length, 1);
  assert.equal(result[0].episode, 610);
  assert.deepEqual(
    result[0].scenes.map((scene) => scene.scene_id),
    ["01"],
  );
});

test("counts scene states with local drafts treated separately", () => {
  const drafts = new Map([["610:01", "610-01-b"]]);
  const counts = countSceneStates(data, drafts);

  assert.deepEqual(counts, {
    all: 3,
    ready: 1,
    pending: 0,
    draft: 1,
    finalized: 1,
    missing: 1,
  });
});

test("resolves a draft selection before a previous finalization", () => {
  const scene = data.episodes[1].scenes[0];
  const drafts = new Map([[sceneKey(611, "01"), "611-01-a"]]);

  assert.equal(selectedCandidateFor(scene, drafts).id, "611-01-a");
  assert.equal(sceneKey(611, "01"), "611:01");
});

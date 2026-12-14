import {
  candidateById,
  countSceneStates,
  filterReviewEpisodes,
  normalizeReviewFilters,
  sceneKey,
  sceneReviewState,
  selectedCandidateFor,
} from "./core.mjs";

const DRAFT_KEY = "ming-keyframe-review-drafts-v1";
const FILTER_KEY = "ming-keyframe-review-filters-v1";
const STATUS_LABELS = {
  all: "全部场景",
  ready: "可定稿",
  draft: "已选草稿",
  finalized: "已定稿",
  missing: "等待生成",
};

const state = {
  data: null,
  filters: {
    startEpisode: 610,
    endEpisode: 620,
    query: "",
    status: "all",
  },
  drafts: loadDrafts(),
  modal: null,
  rangeTimer: null,
  searchTimer: null,
  notesExpanded: false,
};

const elements = {
  topbarRange: document.querySelector("#topbar-range"),
  progressText: document.querySelector("#header-progress-text"),
  progressRing: document.querySelector("#header-progress-ring"),
  progressPercent: document.querySelector("#header-progress-percent"),
  mobileFilterToggle: document.querySelector("#mobile-filter-toggle"),
  mobileFilterCount: document.querySelector("#mobile-filter-count"),
  filterPanel: document.querySelector("#filter-panel"),
  resetFilters: document.querySelector("#reset-filters"),
  resetEpisodeRange: document.querySelector("#reset-episode-range"),
  episodeStart: document.querySelector("#episode-start"),
  episodeEnd: document.querySelector("#episode-end"),
  rangePresets: document.querySelector("#range-presets"),
  episodeRangeNote: document.querySelector("#episode-range-note"),
  search: document.querySelector("#scene-search"),
  clearSearch: document.querySelector("#clear-search"),
  statusFilters: document.querySelector("#status-filters"),
  sourceList: document.querySelector("#source-list"),
  refreshData: document.querySelector("#refresh-data"),
  heroStats: document.querySelector("#hero-stats"),
  resultTitle: document.querySelector("#result-title"),
  resultSubtitle: document.querySelector("#result-subtitle"),
  expandVisible: document.querySelector("#expand-visible"),
  clearDrafts: document.querySelector("#clear-drafts"),
  warningBanner: document.querySelector("#warning-banner"),
  episodeList: document.querySelector("#episode-list"),
  dock: document.querySelector("#selection-dock"),
  dockSelected: document.querySelector("#dock-selected-count"),
  dockFinalized: document.querySelector("#dock-finalized-count"),
  clearDock: document.querySelector("#clear-dock"),
  bulkFinalize: document.querySelector("#bulk-finalize"),
  modal: document.querySelector("#image-modal"),
  modalImage: document.querySelector("#modal-candidate-image"),
  modalTitle: document.querySelector("#modal-title"),
  modalRole: document.querySelector("#modal-role"),
  modalDescription: document.querySelector("#modal-description"),
  modalMeta: document.querySelector("#modal-meta"),
  modalPosition: document.querySelector("#modal-candidate-position"),
  modalPrevious: document.querySelector("#modal-previous"),
  modalNext: document.querySelector("#modal-next"),
  modalSelect: document.querySelector("#modal-select"),
  modalOpenFolder: document.querySelector("#modal-open-folder"),
  modalOpenFull: document.querySelector("#modal-open-full"),
  toastStack: document.querySelector("#toast-stack"),
};

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function loadDrafts() {
  try {
    const value = JSON.parse(localStorage.getItem(DRAFT_KEY) || "{}");
    return new Map(Object.entries(value));
  } catch {
    return new Map();
  }
}

function loadSavedFilters() {
  try {
    const value = JSON.parse(localStorage.getItem(FILTER_KEY) || "null");
    return value && typeof value === "object" ? value : null;
  } catch {
    return null;
  }
}

function saveDrafts() {
  localStorage.setItem(
    DRAFT_KEY,
    JSON.stringify(Object.fromEntries(state.drafts)),
  );
}

function saveFilters() {
  localStorage.setItem(FILTER_KEY, JSON.stringify(state.filters));
}

function allScenes() {
  return (state.data?.episodes ?? []).flatMap((episode) =>
    episode.scenes.map((scene) => ({ episode, scene })),
  );
}

function sceneContext(episodeNumber, sceneId) {
  const episode = (state.data?.episodes ?? []).find(
    (item) => item.episode === Number(episodeNumber),
  );
  const scene = episode?.scenes.find(
    (item) => String(item.scene_id) === String(sceneId),
  );
  return episode && scene ? { episode, scene } : null;
}

function currentFilteredEpisodes() {
  return filterReviewEpisodes(state.data ?? { episodes: [] }, state.filters, state.drafts);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: options.body ? { "Content-Type": "application/json" } : undefined,
    ...options,
  });
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok) {
    throw new Error(payload?.error || `请求失败（HTTP ${response.status}）`);
  }
  return payload;
}

async function loadData({ quiet = false } = {}) {
  if (!quiet) {
    elements.resultTitle.textContent = "正在载入关键帧…";
    elements.resultSubtitle.textContent = "读取分镜、候选目录与定稿台账。";
  }
  const data = await api("/api/data");
  state.data = data;
  const restored = normalizeReviewFilters(loadSavedFilters(), data);
  state.filters = restored;
  elements.search.value = restored.query;
  elements.clearSearch.hidden = !restored.query;
  pruneDrafts();
  configureRangeInputs();
  renderAll();
}

function pruneDrafts() {
  let changed = false;
  for (const [key, candidateId] of [...state.drafts.entries()]) {
    const [episodeText, sceneId] = key.split(":", 2);
    const context = sceneContext(episodeText, sceneId);
    if (!context || !candidateById(context.scene, candidateId)) {
      state.drafts.delete(key);
      changed = true;
    }
  }
  if (changed) {
    saveDrafts();
  }
}

function configureRangeInputs() {
  const range = state.data.episode_range;
  for (const input of [elements.episodeStart, elements.episodeEnd]) {
    input.min = String(range.start);
    input.max = String(range.end);
  }
}

function renderAll() {
  renderProgress();
  renderHeroStats();
  renderFilterControls();
  renderRangePresets();
  renderStatusCounts();
  renderSources();
  renderWarnings();
  renderEpisodes();
  renderDock();
  renderResultHeading();
  updateMobileFilterLabel();
}

function renderProgress() {
  const summary = state.data.summary;
  const finalized = summary.finalized_scene_count;
  const total = summary.scene_count;
  const percent = total ? Math.round((finalized / total) * 100) : 0;
  elements.progressText.textContent = `${finalized} / ${total}`;
  elements.progressPercent.textContent = `${percent}%`;
  elements.progressRing.style.setProperty("--progress", `${percent * 3.6}deg`);
  elements.progressRing.setAttribute("aria-valuenow", String(percent));
}

function renderHeroStats() {
  const summary = state.data.summary;
  const cards = [
    ["SCENES", summary.scene_count, "分镜场景"],
    ["CANDIDATES", summary.candidate_count, "关键帧候选"],
    ["READY", summary.ready_scene_count, "已有画面"],
    ["FINALIZED", summary.finalized_scene_count, "已归档定稿"],
  ];
  elements.heroStats.innerHTML = cards
    .map(
      ([label, value, caption]) => `
        <div class="hero-stat">
          <small>${escapeHtml(label)}</small>
          <strong>${Number(value).toLocaleString("zh-CN")}</strong>
          <span>${escapeHtml(caption)}</span>
        </div>
      `,
    )
    .join("");
}

function renderFilterControls() {
  elements.episodeStart.value = String(state.filters.startEpisode);
  elements.episodeEnd.value = String(state.filters.endEpisode);
  elements.search.value = state.filters.query;
  elements.clearSearch.hidden = !state.filters.query;
  for (const button of elements.statusFilters.querySelectorAll("[data-status]")) {
    button.classList.toggle(
      "active",
      button.dataset.status === state.filters.status,
    );
  }
  elements.episodeRangeNote.textContent =
    state.filters.startEpisode === state.filters.endEpisode
      ? `当前仅显示第 ${state.filters.startEpisode} 集`
      : `当前显示第 ${state.filters.startEpisode}–${state.filters.endEpisode} 集`;
  elements.topbarRange.textContent =
    state.filters.startEpisode === state.filters.endEpisode
      ? `第 ${state.filters.startEpisode} 集`
      : `${state.filters.startEpisode}–${state.filters.endEpisode} 集`;
}

function renderRangePresets() {
  const range = state.data.episode_range;
  const episodes = state.data.episodes.map((episode) => episode.episode);
  const activeAll =
    state.filters.startEpisode === range.start &&
    state.filters.endEpisode === range.end;
  const buttons = [
    `<button class="${activeAll ? "active" : ""}" type="button" data-range-start="${range.start}" data-range-end="${range.end}">全部</button>`,
    ...episodes.map((episode) => {
      const active =
        state.filters.startEpisode === episode &&
        state.filters.endEpisode === episode;
      return `<button class="${active ? "active" : ""}" type="button" data-range-start="${episode}" data-range-end="${episode}">${episode}</button>`;
    }),
  ];
  elements.rangePresets.innerHTML = buttons.join("");
}

function renderStatusCounts() {
  const counts = countSceneStates(state.data, state.drafts);
  for (const [key, value] of Object.entries(counts)) {
    const element = document.querySelector(`#status-count-${key}`);
    if (element) {
      element.textContent = String(value);
    }
  }
}

function renderSources() {
  const sources = state.data.sources ?? [];
  if (!sources.length) {
    elements.sourceList.innerHTML = "<p>未发现 610–620 集分镜。</p>";
    return;
  }
  elements.sourceList.innerHTML = sources
    .map(
      (source) => `
        <div class="source-item" title="${escapeHtml(source.production_root || source.storyboard)}">
          <strong>第 ${source.episode} 集</strong>
          <span>${escapeHtml(source.storyboard)}</span>
          <span>${escapeHtml(source.production_root || source.candidate_manifest || "无生产目录")}</span>
        </div>
      `,
    )
    .join("");
}

function renderWarnings() {
  const warnings = state.data.warnings ?? [];
  elements.warningBanner.hidden = warnings.length === 0;
  if (warnings.length) {
    elements.warningBanner.textContent = `有 ${warnings.length} 个候选文件无法自动关联到场景，请检查文件名是否包含剧集和场景编号。`;
  }
}

function renderResultHeading() {
  const filtered = currentFilteredEpisodes();
  const sceneCount = filtered.reduce(
    (total, episode) => total + episode.scenes.length,
    0,
  );
  const rangeLabel =
    state.filters.startEpisode === state.filters.endEpisode
      ? `第 ${state.filters.startEpisode} 集`
      : `第 ${state.filters.startEpisode}–${state.filters.endEpisode} 集`;
  elements.resultTitle.textContent = `${rangeLabel} · ${sceneCount} 个场景`;
  const statusLabel = STATUS_LABELS[state.filters.status] || "全部场景";
  const queryLabel = state.filters.query.trim()
    ? ` · 检索“${state.filters.query.trim()}”`
    : "";
  elements.resultSubtitle.textContent = `${statusLabel}${queryLabel} · 点击画面选入草稿`;
}

function updateMobileFilterLabel() {
  elements.mobileFilterCount.textContent =
    state.filters.startEpisode === state.filters.endEpisode
      ? `第 ${state.filters.startEpisode} 集`
      : `${state.filters.startEpisode}–${state.filters.endEpisode} 集`;
}

function renderEpisodes() {
  const episodes = currentFilteredEpisodes();
  elements.episodeList.classList.toggle("notes-expanded", state.notesExpanded);
  if (!episodes.length) {
    elements.episodeList.innerHTML = `
      <div class="empty-state">
        <div>
          <div class="loading-mark"><span>空</span></div>
          <p>当前筛选下没有场景。可以重置剧集范围或状态筛选。</p>
        </div>
      </div>
    `;
    return;
  }
  elements.episodeList.innerHTML = episodes
    .map((episode) => renderEpisode(episode))
    .join("");
}

function renderEpisode(episode) {
  const draftCount = episode.scenes.filter(
    (scene) => sceneReviewState(scene, state.drafts) === "draft",
  ).length;
  const finalizedCount = episode.scenes.filter(
    (scene) => scene.finalization,
  ).length;
  return `
    <section class="episode-section" id="episode-${episode.episode}">
      <header class="episode-header">
        <div class="episode-heading">
          <span class="episode-number">${episode.episode}</span>
          <div>
            <h3>${escapeHtml(episode.title)}</h3>
            <p>${escapeHtml(episode.storyboard)}</p>
          </div>
        </div>
        <div class="episode-actions">
          <div class="episode-counts">
            <span><b>${episode.scenes.length}</b> 场</span>
            <span><b>${draftCount}</b> 草稿</span>
            <span><b>${finalizedCount}</b> 已定稿</span>
          </div>
          <button class="episode-jump" type="button" data-jump-episode="${episode.episode}">
            定位本集
          </button>
        </div>
      </header>
      <div class="scene-grid">
        ${episode.scenes.map((scene) => renderSceneCard(episode, scene)).join("")}
      </div>
    </section>
  `;
}

function renderSceneCard(episode, scene) {
  const key = sceneKey(episode.episode, scene.scene_id);
  const draftId = state.drafts.get(key);
  const selected = selectedCandidateFor(scene, state.drafts);
  const selectedId = selected?.id ?? "";
  const status = sceneReviewState(scene, state.drafts);
  const statusLabel = STATUS_LABELS[status] || status;
  const candidateCount = scene.candidates.length;
  const columns = Math.min(2, Math.max(1, candidateCount));
  return `
    <article
      class="scene-card ${selected ? "has-selection" : ""} ${scene.finalization ? "is-finalized" : ""}"
      data-scene-key="${escapeHtml(key)}"
      data-episode="${episode.episode}"
      data-scene-id="${escapeHtml(scene.scene_id)}"
    >
      <div class="scene-card-head">
        <div>
          <div class="scene-sequence">
            <b>镜头 ${escapeHtml(scene.scene_id)}</b>
            <span>${formatDuration(scene.duration_sec)}</span>
          </div>
          <h4 title="${escapeHtml(scene.title)}">${escapeHtml(scene.title)}</h4>
          <p class="scene-note">${escapeHtml(scene.note || "暂无分镜说明")}</p>
        </div>
        <span class="state-badge ${escapeHtml(status)}">${escapeHtml(statusLabel)}</span>
      </div>
      ${
        candidateCount
          ? `<div class="candidate-grid" style="--columns:${columns}">
              ${scene.candidates
                .map((candidate) =>
                  renderCandidateButton(
                    episode,
                    scene,
                    candidate,
                    selectedId,
                    draftId,
                  ),
                )
                .join("")}
            </div>`
          : `<div class="candidate-missing">
              <div>
                <span>等待关键帧</span>
                <small>候选图落盘后刷新即可自动入列</small>
              </div>
            </div>`
      }
      <footer class="scene-card-foot">
        <div class="scene-meta-line">
          <span>${escapeHtml(scene.source_scene || scene.scene || "场景")}</span>
          <span>${candidateCount} 个候选</span>
        </div>
        <div class="scene-foot-actions">
          <button
            class="scene-mini-action"
            type="button"
            data-open-scene="${escapeHtml(key)}"
          >放大</button>
          <button
            class="scene-mini-action primary"
            type="button"
            data-finalize-scene="${escapeHtml(key)}"
            ${selected ? "" : "disabled"}
          >${scene.finalization && !draftId ? "已定稿" : "定稿此场"}</button>
        </div>
      </footer>
    </article>
  `;
}

function renderCandidateButton(
  episode,
  scene,
  candidate,
  selectedId,
  draftId,
) {
  const selected = candidate.id === selectedId;
  const finalized = scene.finalization?.candidate_id === candidate.id;
  const sourceTitle = `${candidate.label} · ${candidate.source} · ${candidate.filename}`;
  return `
    <div class="candidate-shell">
      <button
        class="candidate-button ${selected ? "selected" : ""} ${finalized ? "is-finalized" : ""}"
        type="button"
        data-select-candidate
        data-episode="${episode.episode}"
        data-scene-id="${escapeHtml(scene.scene_id)}"
        data-candidate-id="${escapeHtml(candidate.id)}"
        title="${escapeHtml(sourceTitle)}"
        aria-pressed="${selected ? "true" : "false"}"
      >
        <img
          src="${escapeHtml(candidate.thumb_url)}"
          alt="${escapeHtml(`${episode.episode} 集 ${scene.scene_id} 场 ${candidate.label}`)}"
          loading="lazy"
          decoding="async"
        />
        <span class="candidate-caption">
          <span class="candidate-label">${escapeHtml(candidate.label)}</span>
          <span class="selected-mark">${finalized && !draftId ? "定" : "✓"}</span>
        </span>
      </button>
      <button
        class="candidate-zoom"
        type="button"
        aria-label="放大查看"
        data-zoom-candidate
        data-episode="${episode.episode}"
        data-scene-id="${escapeHtml(scene.scene_id)}"
        data-candidate-id="${escapeHtml(candidate.id)}"
      ></button>
    </div>
  `;
}

function refreshSceneCard(sceneKeyValue) {
  const current = elements.episodeList.querySelector(
    `[data-scene-key="${cssEscape(sceneKeyValue)}"]`,
  );
  const [episodeText, sceneId] = sceneKeyValue.split(":", 2);
  const context = sceneContext(episodeText, sceneId);
  if (!current || !context) {
    return;
  }
  const template = document.createElement("template");
  template.innerHTML = renderSceneCard(context.episode, context.scene).trim();
  current.replaceWith(template.content.firstElementChild);
}

function cssEscape(value) {
  if (window.CSS?.escape) {
    return CSS.escape(value);
  }
  return String(value).replace(/["\\]/g, "\\$&");
}

function setDraft(episodeNumber, sceneId, candidateId) {
  const context = sceneContext(episodeNumber, sceneId);
  const candidate = candidateById(context?.scene, candidateId);
  if (!context || !candidate) {
    return;
  }
  const key = sceneKey(context.episode.episode, context.scene.scene_id);
  if (context.scene.finalization?.candidate_id === candidateId) {
    state.drafts.delete(key);
  } else {
    state.drafts.set(key, candidateId);
  }
  saveDrafts();
  renderStatusCounts();
  renderDock();
  renderResultHeading();
  if (state.filters.status === "all") {
    refreshSceneCard(key);
  } else {
    renderEpisodes();
    renderResultHeading();
  }
  announce(
    context.scene.finalization?.candidate_id === candidateId
      ? `「${context.scene.title}」保持当前定稿。`
      : `已选「${context.scene.title}」的 ${candidate.label} 为定稿候选。`,
  );
}

function renderDock() {
  const selectedCount = state.drafts.size;
  const finalizedCount = state.data.summary.finalized_scene_count;
  elements.dockSelected.textContent = String(selectedCount);
  elements.dockFinalized.textContent = String(finalizedCount);
  elements.dock.hidden = selectedCount === 0;
  elements.bulkFinalize.disabled = selectedCount === 0;
  elements.clearDrafts.disabled = selectedCount === 0;
}

function selectedDraftItems() {
  const items = [];
  for (const [key, candidateId] of state.drafts.entries()) {
    const [episodeText, sceneId] = key.split(":", 2);
    const episode = Number(episodeText);
    if (!Number.isFinite(episode)) {
      continue;
    }
    items.push({
      episode,
      scene_id: sceneId,
      candidate_id: candidateId,
    });
  }
  return items;
}

async function finalizeItems(items) {
  if (!items.length) {
    announce("请先选择关键帧候选。", "error");
    return;
  }
  const message =
    items.length === 1
      ? "确认将当前关键帧定稿并归档？"
      : `确认批量定稿 ${items.length} 个关键帧场景？`;
  if (!window.confirm(message)) {
    return;
  }
  elements.bulkFinalize.disabled = true;
  const originalText = elements.bulkFinalize.textContent;
  elements.bulkFinalize.textContent = "归档中…";
  try {
    const result = await api("/api/finalize", {
      method: "POST",
      body: JSON.stringify({ items }),
    });
    for (const item of items) {
      state.drafts.delete(sceneKey(item.episode, item.scene_id));
    }
    saveDrafts();
    await loadData({ quiet: true });
    announce(
      `已定稿 ${result.finalized_count} 场关键帧，累计归档 ${result.total_finalized_count} 场。`,
      "success",
    );
  } catch (error) {
    announce(`定稿失败：${error.message}`, "error");
  } finally {
    elements.bulkFinalize.textContent = originalText;
    renderDock();
  }
}

function finalizeScene(key) {
  const [episodeText, sceneId] = key.split(":", 2);
  const context = sceneContext(episodeText, sceneId);
  if (!context) {
    return;
  }
  const selected = selectedCandidateFor(context.scene, state.drafts);
  if (!selected) {
    announce("这个场景还没有选中的关键帧。", "error");
    return;
  }
  if (
    context.scene.finalization?.candidate_id === selected.id &&
    !state.drafts.has(key)
  ) {
    announce("这个场景已经是当前候选定稿。");
    return;
  }
  finalizeItems([
    {
      episode: context.episode.episode,
      scene_id: context.scene.scene_id,
      candidate_id: selected.id,
    },
  ]);
}

function openModal(episodeNumber, sceneId, candidateId) {
  const context = sceneContext(episodeNumber, sceneId);
  if (!context || !candidateById(context.scene, candidateId)) {
    return;
  }
  state.modal = {
    episode: context.episode,
    scene: context.scene,
    candidateId,
  };
  renderModal();
  elements.modal.hidden = false;
  document.body.style.overflow = "hidden";
  document.querySelector(".modal-close")?.focus();
}

function renderModal() {
  if (!state.modal) {
    return;
  }
  const { episode, scene } = state.modal;
  const candidates = scene.candidates;
  let index = candidates.findIndex(
    (candidate) => candidate.id === state.modal.candidateId,
  );
  if (index < 0) {
    index = 0;
  }
  const candidate = candidates[index];
  state.modal.candidateId = candidate.id;
  elements.modalImage.src = candidate.full_url;
  elements.modalImage.alt = `${episode.episode} 集 ${scene.scene_id} 场 ${candidate.label}`;
  elements.modalTitle.textContent = scene.title;
  elements.modalRole.textContent =
    `第 ${episode.episode} 集 · 镜头 ${scene.scene_id} · ${episode.title}`;
  elements.modalDescription.textContent = scene.note || "暂无分镜说明。";
  elements.modalPosition.textContent = `${index + 1} / ${candidates.length}`;
  elements.modalPrevious.disabled = candidates.length <= 1;
  elements.modalNext.disabled = candidates.length <= 1;
  elements.modalMeta.innerHTML = `
    <dt>候选版本</dt><dd>${escapeHtml(candidate.label)}</dd>
    <dt>候选来源</dt><dd>${escapeHtml(candidate.source)}</dd>
    <dt>文件名</dt><dd>${escapeHtml(candidate.filename)}</dd>
    <dt>画面尺寸</dt><dd>${candidate.width} × ${candidate.height}</dd>
    <dt>文件大小</dt><dd>${formatBytes(candidate.bytes)}</dd>
    <dt>场景时长</dt><dd>${formatDuration(scene.duration_sec)}</dd>
    <dt>场景环境</dt><dd>${escapeHtml(scene.source_scene || scene.scene || "未记录")}</dd>
    <dt>SHA-256</dt><dd>${escapeHtml(candidate.sha256)}</dd>
  `;
  elements.modalOpenFull.href = candidate.full_url;
  const selected = selectedCandidateFor(scene, state.drafts);
  elements.modalSelect.textContent =
    selected?.id === candidate.id ? "保持当前选择" : "选为定稿候选";
}

function cycleModalCandidate(direction) {
  if (!state.modal) {
    return;
  }
  const candidates = state.modal.scene.candidates;
  const current = candidates.findIndex(
    (candidate) => candidate.id === state.modal.candidateId,
  );
  const nextIndex =
    (current + direction + candidates.length) % candidates.length;
  state.modal.candidateId = candidates[nextIndex].id;
  renderModal();
}

function closeModal() {
  state.modal = null;
  elements.modal.hidden = true;
  document.body.style.overflow = "";
}

async function openFolder(candidateId) {
  if (!candidateId) {
    return;
  }
  try {
    const result = await api("/api/open-folder", {
      method: "POST",
      body: JSON.stringify({ media_id: candidateId }),
    });
    announce(`已在资源管理器中定位：${result.filename}`, "success");
  } catch (error) {
    announce(`打开文件夹失败：${error.message}`, "error");
  }
}

function applyRange(startValue, endValue, { render = true } = {}) {
  const range = state.data.episode_range;
  let start = Number(startValue);
  let end = Number(endValue);
  if (!Number.isFinite(start)) {
    start = range.start;
  }
  if (!Number.isFinite(end)) {
    end = range.end;
  }
  start = Math.min(range.end, Math.max(range.start, Math.round(start)));
  end = Math.min(range.end, Math.max(range.start, Math.round(end)));
  if (start > end) {
    [start, end] = [end, start];
  }
  state.filters.startEpisode = start;
  state.filters.endEpisode = end;
  saveFilters();
  if (render) {
    renderFilterControls();
    renderRangePresets();
    renderStatusCounts();
    renderResultHeading();
    renderEpisodes();
    updateMobileFilterLabel();
  }
}

function resetFilters() {
  state.filters = {
    startEpisode: state.data.episode_range.start,
    endEpisode: state.data.episode_range.end,
    query: "",
    status: "all",
  };
  saveFilters();
  renderAll();
}

function announce(message, type = "") {
  const toast = document.createElement("div");
  toast.className = `toast ${type}`.trim();
  toast.textContent = message;
  elements.toastStack.append(toast);
  setTimeout(() => {
    toast.style.opacity = "0";
    toast.style.transform = "translateY(-6px)";
    setTimeout(() => toast.remove(), 220);
  }, 4200);
}

function formatBytes(value) {
  const bytes = Number(value || 0);
  if (bytes < 1024 * 1024) {
    return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDuration(value) {
  const seconds = Math.max(0, Math.round(Number(value || 0)));
  const minutes = Math.floor(seconds / 60);
  const remainder = seconds % 60;
  return minutes
    ? `${minutes}:${String(remainder).padStart(2, "0")}`
    : `${remainder} 秒`;
}

function handleDocumentClick(event) {
  const candidate = event.target.closest("[data-select-candidate]");
  if (candidate && !event.target.closest("[data-zoom-candidate]")) {
    setDraft(
      Number(candidate.dataset.episode),
      candidate.dataset.sceneId,
      candidate.dataset.candidateId,
    );
    return;
  }
  const zoom = event.target.closest("[data-zoom-candidate]");
  if (zoom) {
    event.preventDefault();
    event.stopPropagation();
    openModal(
      Number(zoom.dataset.episode),
      zoom.dataset.sceneId,
      zoom.dataset.candidateId,
    );
    return;
  }
  const openScene = event.target.closest("[data-open-scene]");
  if (openScene) {
    const [episodeText, sceneId] = openScene.dataset.openScene.split(":", 2);
    const context = sceneContext(episodeText, sceneId);
    const selected = context
      ? selectedCandidateFor(context.scene, state.drafts)
      : null;
    if (selected) {
      openModal(Number(episodeText), sceneId, selected.id);
    }
    return;
  }
  const finalize = event.target.closest("[data-finalize-scene]");
  if (finalize) {
    finalizeScene(finalize.dataset.finalizeScene);
    return;
  }
  const rangePreset = event.target.closest("[data-range-start]");
  if (rangePreset) {
    applyRange(
      rangePreset.dataset.rangeStart,
      rangePreset.dataset.rangeEnd,
    );
    return;
  }
  const status = event.target.closest("[data-status]");
  if (status) {
    state.filters.status = status.dataset.status;
    saveFilters();
    renderStatusCounts();
    renderResultHeading();
    renderEpisodes();
    renderFilterControls();
    return;
  }
  const jump = event.target.closest("[data-jump-episode]");
  if (jump) {
    document
      .querySelector(`#episode-${jump.dataset.jumpEpisode}`)
      ?.scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }
  if (event.target.closest("[data-close-modal]")) {
    closeModal();
  }
}

function handleKeydown(event) {
  if (
    event.key === "/" &&
    document.activeElement !== elements.search &&
    !(document.activeElement instanceof HTMLInputElement)
  ) {
    event.preventDefault();
    elements.search.focus();
    return;
  }
  if (event.key === "Escape") {
    if (!elements.modal.hidden) {
      closeModal();
    }
    elements.filterPanel.classList.remove("open");
    elements.mobileFilterToggle.setAttribute("aria-expanded", "false");
    return;
  }
  if (!elements.modal.hidden && state.modal) {
    if (event.key === "ArrowLeft") {
      event.preventDefault();
      cycleModalCandidate(-1);
    } else if (event.key === "ArrowRight") {
      event.preventDefault();
      cycleModalCandidate(1);
    } else if (event.key === "Enter") {
      event.preventDefault();
      setDraft(
        state.modal.episode.episode,
        state.modal.scene.scene_id,
        state.modal.candidateId,
      );
      closeModal();
    }
  }
  const zoom = event.target.closest?.("[data-zoom-candidate]");
  if (zoom && (event.key === "Enter" || event.key === " ")) {
    event.preventDefault();
    openModal(
      Number(zoom.dataset.episode),
      zoom.dataset.sceneId,
      zoom.dataset.candidateId,
    );
  }
}

document.addEventListener("click", handleDocumentClick);
document.addEventListener("keydown", handleKeydown);
document.addEventListener(
  "error",
  (event) => {
    if (event.target instanceof HTMLImageElement) {
      event.target.style.opacity = "0.18";
      event.target.alt = "图片载入失败";
    }
  },
  true,
);

elements.resetFilters.addEventListener("click", resetFilters);
elements.resetEpisodeRange.addEventListener("click", () => {
  applyRange(
    state.data.episode_range.start,
    state.data.episode_range.end,
  );
});

function scheduleRange() {
  clearTimeout(state.rangeTimer);
  state.rangeTimer = setTimeout(() => {
    applyRange(elements.episodeStart.value, elements.episodeEnd.value);
  }, 320);
}

elements.episodeStart.addEventListener("input", scheduleRange);
elements.episodeEnd.addEventListener("input", scheduleRange);

elements.search.addEventListener("input", () => {
  clearTimeout(state.searchTimer);
  state.searchTimer = setTimeout(() => {
    state.filters.query = elements.search.value;
    saveFilters();
    elements.clearSearch.hidden = !state.filters.query;
    renderResultHeading();
    renderEpisodes();
  }, 120);
});

elements.clearSearch.addEventListener("click", () => {
  elements.search.value = "";
  state.filters.query = "";
  saveFilters();
  elements.clearSearch.hidden = true;
  elements.search.focus();
  renderResultHeading();
  renderEpisodes();
});

elements.clearDrafts.addEventListener("click", () => {
  state.drafts.clear();
  saveDrafts();
  renderAll();
});

elements.clearDock.addEventListener("click", () => {
  state.drafts.clear();
  saveDrafts();
  renderAll();
});

elements.bulkFinalize.addEventListener("click", () => {
  finalizeItems(selectedDraftItems()).catch((error) =>
    announce(error.message, "error"),
  );
});

elements.expandVisible.addEventListener("click", () => {
  state.notesExpanded = !state.notesExpanded;
  elements.expandVisible.textContent = state.notesExpanded
    ? "收起镜头说明"
    : "展开全部镜头";
  elements.episodeList.classList.toggle("notes-expanded", state.notesExpanded);
});

elements.refreshData.addEventListener("click", async () => {
  elements.refreshData.disabled = true;
  elements.refreshData.textContent = "刷新中…";
  try {
    await loadData({ quiet: true });
    announce("已重新扫描分镜、候选目录与定稿台账。", "success");
  } catch (error) {
    announce(`刷新失败：${error.message}`, "error");
  } finally {
    elements.refreshData.disabled = false;
    elements.refreshData.textContent = "刷新";
  }
});

elements.mobileFilterToggle.addEventListener("click", () => {
  const open = elements.filterPanel.classList.toggle("open");
  elements.mobileFilterToggle.setAttribute("aria-expanded", String(open));
});

elements.modalPrevious.addEventListener("click", () => cycleModalCandidate(-1));
elements.modalNext.addEventListener("click", () => cycleModalCandidate(1));
elements.modalSelect.addEventListener("click", () => {
  if (!state.modal) {
    return;
  }
  setDraft(
    state.modal.episode.episode,
    state.modal.scene.scene_id,
    state.modal.candidateId,
  );
  closeModal();
});
elements.modalOpenFolder.addEventListener("click", () => {
  if (state.modal) {
    openFolder(state.modal.candidateId);
  }
});

window.addEventListener("storage", (event) => {
  if (event.key === DRAFT_KEY) {
    state.drafts = loadDrafts();
    pruneDrafts();
    renderAll();
  }
});

loadData().catch((error) => {
  elements.episodeList.innerHTML = `
    <div class="empty-state">
      <div>
        <div class="loading-mark"><span>!</span></div>
        <p>载入失败：${escapeHtml(error.message)}</p>
      </div>
    </div>
  `;
  announce(`载入失败：${error.message}`, "error");
});

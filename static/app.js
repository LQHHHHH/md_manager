const state = {
  config: null,
  q: "",
  tag: null,
  docs: [],
  groups: [],
  groupCollapsed: {},
  selectedId: null,
  currentContent: "",
  editedContent: "",
  dirty: false,
  viewMode: "preview",
  focusMode: false,
  headerCollapsed: false,
  sectionCollapsed: {},
  resizeHandler: null,
};

const els = {
  pathInput: document.getElementById("pathInput"),
  savePath: document.getElementById("savePath"),
  rescan: document.getElementById("rescan"),
  status: document.getElementById("status"),
  tagList: document.getElementById("tagList"),
  searchInput: document.getElementById("searchInput"),
  docList: document.getElementById("docList"),
  preview: document.getElementById("preview"),
  autoTagToggle: document.getElementById("autoTagToggle"),
  aiKey: document.getElementById("aiKey"),
  aiModel: document.getElementById("aiModel"),
  aiBaseUrl: document.getElementById("aiBaseUrl"),
  aiEnable: document.getElementById("aiEnable"),
  aiAuto: document.getElementById("aiAuto"),
  aiOnlyUnclassified: document.getElementById("aiOnlyUnclassified"),
  saveAi: document.getElementById("saveAi"),
  aiClassifyAll: document.getElementById("aiClassifyAll"),
  aiProgressBar: document.getElementById("aiProgressBar"),
  aiProgressText: document.getElementById("aiProgressText"),
  themeSelect: document.getElementById("themeSelect"),
};

function setStatus(msg, isError = false) {
  els.status.textContent = msg;
  els.status.style.color = isError ? "#ff8c8c" : "#9fb0c3";
}

function escapeHtml(value) {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ error: res.statusText }));
    throw new Error(err.error || res.statusText);
  }
  return res.json();
}

function loadGroupCollapsed() {
  try {
    const raw = localStorage.getItem("mdvault.groupCollapsed");
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {};
  }
}

function saveGroupCollapsed() {
  try {
    localStorage.setItem("mdvault.groupCollapsed", JSON.stringify(state.groupCollapsed));
  } catch {
    // ignore
  }
}

function loadHeaderCollapsed() {
  try {
    const raw = localStorage.getItem("mdvault.headerCollapsed");
    return raw === "true";
  } catch {
    return false;
  }
}

function saveHeaderCollapsed() {
  try {
    localStorage.setItem("mdvault.headerCollapsed", state.headerCollapsed ? "true" : "false");
  } catch {
    // ignore
  }
}

function loadTheme() {
  try {
    return localStorage.getItem("mdvault.theme") || "dark";
  } catch {
    return "dark";
  }
}

function applyTheme(theme) {
  document.body.setAttribute("data-theme", theme);
  if (els.themeSelect) {
    els.themeSelect.value = theme;
  }
  try {
    localStorage.setItem("mdvault.theme", theme);
  } catch {
    // ignore
  }
}

function loadSectionCollapsed() {
  try {
    const raw = localStorage.getItem("mdvault.sectionCollapsed");
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {};
  }
}

function saveSectionCollapsed() {
  try {
    localStorage.setItem(
      "mdvault.sectionCollapsed",
      JSON.stringify(state.sectionCollapsed)
    );
  } catch {
    // ignore
  }
}

function parsePaths() {
  return els.pathInput.value
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
}

async function loadConfig() {
  state.config = await api("/api/config");
  const rootPaths =
    state.config.root_paths && state.config.root_paths.length
      ? state.config.root_paths
      : state.config.root_path
      ? [state.config.root_path]
      : [];
  els.pathInput.value = rootPaths.join("\n");
  els.autoTagToggle.checked = state.config.auto_tag?.enabled ?? true;
  const aiCfg = state.config.ai || {};
  els.aiKey.value = aiCfg.api_key || "";
  els.aiModel.value = aiCfg.model || "deepseek-ai/DeepSeek-V3";
  els.aiBaseUrl.value = aiCfg.base_url || "https://api.siliconflow.cn/v1";
  els.aiEnable.checked = aiCfg.enabled ?? false;
  els.aiAuto.checked = aiCfg.auto_on_scan ?? false;
  els.aiOnlyUnclassified.checked = true;
  setAiProgress({ status: "idle", total: 0, processed: 0 });
  state.groupCollapsed = loadGroupCollapsed();
  state.headerCollapsed = loadHeaderCollapsed();
  state.sectionCollapsed = loadSectionCollapsed();
  applyTheme(loadTheme());

  if (rootPaths.length) {
    await loadTags();
    await loadDocs();
  } else {
    setStatus("Set one or more folder paths to start scanning.");
  }
}

function setAiProgress(status) {
  const total = status.total || 0;
  const processed = status.processed || 0;
  const percent = total ? Math.min(100, Math.round((processed / total) * 100)) : 0;
  if (els.aiProgressBar) {
    els.aiProgressBar.style.width = `${percent}%`;
  }
  if (els.aiProgressText) {
    if (status.status === "running") {
      els.aiProgressText.textContent = `AI progress: ${processed}/${total} (${percent}%)`;
    } else if (status.status === "done") {
      els.aiProgressText.textContent = `AI done. ${status.classified || 0} classified, ${status.failed || 0} failed.`;
    } else {
      els.aiProgressText.textContent = "";
    }
  }
}

async function loadTags() {
  const tags = await api("/api/tags");
  renderTags(tags);
}

async function loadDocs() {
  const params = new URLSearchParams();
  if (state.q) params.set("q", state.q);
  if (state.tag) params.set("tag", state.tag);
  params.set("limit", "2000");
  const groups = await api(`/api/docs_grouped?${params.toString()}`);
  state.groups = groups;
  state.docs = groups.flatMap((group) => group.docs || []);
  renderGrouped(state.groups);
}

function renderTags(tags) {
  els.tagList.innerHTML = "";
  const allItem = document.createElement("div");
  allItem.className = `tag-item ${state.tag ? "" : "active"}`;
  allItem.innerHTML = `<span>All</span><span class="tag-count">${tags.reduce(
    (sum, t) => sum + t.count,
    0
  )}</span>`;
  allItem.addEventListener("click", () => {
    state.tag = null;
    loadDocs();
    renderTags(tags);
  });
  els.tagList.appendChild(allItem);

  tags.forEach((tag) => {
    const item = document.createElement("div");
    item.className = `tag-item ${state.tag === tag.tag ? "active" : ""}`;
    item.innerHTML = `<span>${escapeHtml(tag.tag)}</span><span class="tag-count">${tag.count}</span>`;
    item.addEventListener("click", () => {
      state.tag = tag.tag;
      loadDocs();
      renderTags(tags);
    });
    els.tagList.appendChild(item);
  });
}

function renderDocs(docs) {
  els.docList.innerHTML = "";
  docs.forEach((doc) => {
    const card = document.createElement("div");
    card.className = `doc-card ${state.selectedId === doc.id ? "active" : ""}`;
    const snippet = doc.snippet ? `<div class="doc-snippet">${doc.snippet}</div>` : "";
    const category = doc.category
      ? `<div class="doc-category">${escapeHtml(doc.category)}${
          doc.category_code ? ` (${escapeHtml(doc.category_code)})` : ""
        }</div>`
      : "";
    card.innerHTML = `
      <div class="doc-title">${escapeHtml(doc.title || "(Untitled)")}</div>
      <div class="doc-path">${escapeHtml(doc.path)}</div>
      ${category}
      ${snippet}
    `;
    card.addEventListener("click", () => selectDoc(doc.id));
    els.docList.appendChild(card);
  });

  if (!docs.length) {
    els.docList.innerHTML = `<div class="status">No documents found.</div>`;
  }
}

function renderGrouped(groups) {
  els.docList.innerHTML = "";
  groups.forEach((group) => {
    const wrapper = document.createElement("div");
    wrapper.className = "group";
    const header = document.createElement("div");
    header.className = "group-header";
    const label = group.category
      ? `${group.category}${group.category_code ? ` (${group.category_code})` : ""}`
      : "Uncategorized";
    header.innerHTML = `<span>${escapeHtml(label)}</span><span class="group-count">${group.count}</span>`;
    const list = document.createElement("div");
    list.className = "group-list";
    const key = `${group.category || "Uncategorized"}||${group.category_code || ""}`;
    const collapsed =
      key in state.groupCollapsed ? Boolean(state.groupCollapsed[key]) : true;
    list.classList.toggle("collapsed", collapsed);
    header.classList.toggle("collapsed", collapsed);
    group.docs.forEach((doc) => {
      const card = document.createElement("div");
      card.className = `doc-card ${state.selectedId === doc.id ? "active" : ""}`;
      const snippet = doc.snippet ? `<div class="doc-snippet">${doc.snippet}</div>` : "";
      card.innerHTML = `
        <div class="doc-title">${escapeHtml(doc.title || "(Untitled)")}</div>
        <div class="doc-path">${escapeHtml(doc.path)}</div>
        ${snippet}
      `;
      card.addEventListener("click", () => selectDoc(doc.id));
      list.appendChild(card);
    });

    header.addEventListener("click", () => {
      const next = !list.classList.contains("collapsed");
      list.classList.toggle("collapsed", next);
      header.classList.toggle("collapsed", next);
      state.groupCollapsed[key] = next;
      saveGroupCollapsed();
    });

    wrapper.appendChild(header);
    wrapper.appendChild(list);
    els.docList.appendChild(wrapper);
  });

  if (!groups.length) {
    els.docList.innerHTML = `<div class="status">No documents found.</div>`;
  }
}

async function selectDoc(id) {
  state.selectedId = id;
  const doc = await api(`/api/doc/${id}`);
  state.currentContent = doc.content || "";
  state.editedContent = state.currentContent;
  state.dirty = false;
  renderDoc(doc);
  if (state.groups && state.groups.length) {
    renderGrouped(state.groups);
  } else {
    renderDocs(state.docs);
  }
}

function applyViewMode() {
  els.preview.classList.remove("view-preview", "view-edit", "view-split");
  els.preview.classList.add(`view-${state.viewMode}`);
  document.body.classList.toggle("focus-mode", state.focusMode);

  const buttons = els.preview.querySelectorAll("[data-view]");
  buttons.forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === state.viewMode);
  });

  const saveStatus = els.preview.querySelector("#saveStatus");
  if (saveStatus) {
    saveStatus.textContent = state.dirty ? "Unsaved" : "Saved";
  }
}

async function renderMarkdownPreview(content) {
  const res = await api("/api/render", {
    method: "POST",
    body: JSON.stringify({ content }),
  });
  const previewPane = els.preview.querySelector(".preview-pane");
  if (previewPane) {
    previewPane.innerHTML = res.content_html;
    const editor = document.getElementById("editor");
    if (state.viewMode === "split" && editor) {
      syncScroll(editor, previewPane, true);
    }
  }
}

let previewTimer = null;
function schedulePreviewUpdate() {
  if (state.viewMode === "edit") {
    return;
  }
  clearTimeout(previewTimer);
  previewTimer = setTimeout(() => {
    renderMarkdownPreview(state.editedContent);
  }, 300);
}

function renderDoc(doc) {
  const tagsHtml = doc.tags
    .map(({ tag, source }) => {
      const tagClass = source === "auto" ? "auto" : source === "ai" ? "ai" : "";
      return `
      <span class="tag-pill ${tagClass}">
        ${escapeHtml(tag)}
        <button data-tag="${escapeHtml(tag)}" title="Remove">✕</button>
      </span>
    `;
    })
    .join("");

  const categoryHtml = doc.category
    ? `<div class="category-pill">Category: ${escapeHtml(doc.category)}${
        doc.category_code ? ` (${escapeHtml(doc.category_code)})` : ""
      }</div>`
    : "";

  els.preview.innerHTML = `
    <div class="preview-toolbar">
      <div class="preview-actions">
        <button data-view="preview">Preview</button>
        <button data-view="edit">Edit</button>
        <button data-view="split">Split</button>
      </div>
      <div class="preview-actions">
        <span id="saveStatus" class="save-status">Saved</span>
        <button id="saveButton" class="primary">Save</button>
        <button id="aiClassify" class="ghost">AI Classify</button>
        <button id="headerToggle" class="ghost">Collapse</button>
        <button id="focusToggle" class="ghost">Focus</button>
      </div>
    </div>
    <div class="preview-header">
      <h1>${escapeHtml(doc.title || "(Untitled)")}</h1>
      <div class="meta">${escapeHtml(doc.path)}</div>
      ${categoryHtml}
      <div class="tag-row">${tagsHtml}</div>
      <div class="add-tag">
        <input id="newTagInput" type="text" placeholder="Add tag" />
        <button id="addTagButton">Add</button>
      </div>
    </div>
    <div class="editor-preview">
      <div class="editor-pane">
        <textarea id="editor" class="editor"></textarea>
      </div>
      <div class="preview-pane">${doc.content_html}</div>
    </div>
  `;

  const editor = document.getElementById("editor");
  editor.value = state.editedContent;
  editor.addEventListener("input", (event) => {
    state.editedContent = event.target.value;
    state.dirty = state.editedContent !== state.currentContent;
    applyViewMode();
    schedulePreviewUpdate();
  });

  const addBtn = document.getElementById("addTagButton");
  const tagInput = document.getElementById("newTagInput");
  addBtn.addEventListener("click", () => addTag(doc.id, tagInput.value));
  tagInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      addTag(doc.id, tagInput.value);
    }
  });

  els.preview.querySelectorAll(".tag-pill button").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const tag = btn.getAttribute("data-tag");
      await api(`/api/doc/${doc.id}/tags/${encodeURIComponent(tag)}`, {
        method: "DELETE",
      });
      await loadTags();
      await selectDoc(doc.id);
    });
  });

  els.preview.querySelectorAll("[data-view]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.viewMode = btn.dataset.view;
      applyViewMode();
      schedulePreviewUpdate();
    });
  });

  const saveButton = document.getElementById("saveButton");
  saveButton.addEventListener("click", () => saveDoc(doc.id));

  const aiClassify = document.getElementById("aiClassify");
  aiClassify.addEventListener("click", async () => {
    if (state.dirty) {
      setStatus("Save changes before AI classify.", true);
      return;
    }
    try {
      setStatus("Classifying with AI...", false);
      const res = await api(`/api/ai/classify/${doc.id}`, { method: "POST" });
      state.currentContent = res.content || "";
      state.editedContent = state.currentContent;
      state.dirty = false;
      renderDoc(res);
      await loadTags();
      await loadDocs();
      setStatus("AI classification updated.");
    } catch (err) {
      setStatus(err.message, true);
    }
  });

  const focusToggle = document.getElementById("focusToggle");
  focusToggle.addEventListener("click", () => {
    state.focusMode = !state.focusMode;
    applyViewMode();
  });

  const headerToggle = document.getElementById("headerToggle");
  headerToggle.addEventListener("click", () => {
    state.headerCollapsed = !state.headerCollapsed;
    applyHeaderState();
    saveHeaderCollapsed();
  });

  setupSplitLayout();
  setupScrollSync();
  applyViewMode();
  applyHeaderState();
}

function setupSplitLayout() {
  const editorPreview = els.preview.querySelector(".editor-preview");
  const editor = document.getElementById("editor");
  const previewPane = els.preview.querySelector(".preview-pane");
  if (!editorPreview || !editor || !previewPane) return;

  const updateHeight = () => {
    const rect = editorPreview.getBoundingClientRect();
    const available = window.innerHeight - rect.top - 24;
    const height = Math.max(320, available);
    editorPreview.style.height = `${height}px`;
  };

  updateHeight();
  if (state.resizeHandler) {
    window.removeEventListener("resize", state.resizeHandler);
  }
  state.resizeHandler = updateHeight;
  window.addEventListener("resize", state.resizeHandler);
}

function syncScroll(editor, previewPane, fromEditor) {
  const source = fromEditor ? editor : previewPane;
  const target = fromEditor ? previewPane : editor;
  const sourceMax = source.scrollHeight - source.clientHeight;
  const targetMax = target.scrollHeight - target.clientHeight;
  if (sourceMax <= 0 || targetMax <= 0) {
    target.scrollTop = 0;
    return;
  }
  const ratio = source.scrollTop / sourceMax;
  target.scrollTop = ratio * targetMax;
}

function setupScrollSync() {
  const editor = document.getElementById("editor");
  const previewPane = els.preview.querySelector(".preview-pane");
  if (!editor || !previewPane) return;
  let syncing = false;

  editor.addEventListener("scroll", () => {
    if (state.viewMode !== "split" || syncing) return;
    syncing = true;
    syncScroll(editor, previewPane, true);
    syncing = false;
  });

  previewPane.addEventListener("scroll", () => {
    if (state.viewMode !== "split" || syncing) return;
    syncing = true;
    syncScroll(editor, previewPane, false);
    syncing = false;
  });
}

function applyHeaderState() {
  els.preview.classList.toggle("header-collapsed", state.headerCollapsed);
  const headerToggle = document.getElementById("headerToggle");
  if (headerToggle) {
    headerToggle.textContent = state.headerCollapsed ? "Expand" : "Collapse";
  }
  setupSplitLayout();
}

async function addTag(docId, tag) {
  if (!tag || !tag.trim()) return;
  await api(`/api/doc/${docId}/tags`, {
    method: "POST",
    body: JSON.stringify({ tag }),
  });
  await loadTags();
  await selectDoc(docId);
}

async function saveDoc(docId) {
  if (!state.dirty) return;
  try {
    setStatus("Saving...", false);
    const res = await api(`/api/doc/${docId}`, {
      method: "PUT",
      body: JSON.stringify({ content: state.editedContent }),
    });
    state.currentContent = res.content || "";
    state.editedContent = state.currentContent;
    state.dirty = false;
    renderDoc(res);
    await loadTags();
    await loadDocs();
    setStatus("Saved.");
  } catch (err) {
    setStatus(err.message, true);
  }
}

let searchTimer = null;
function setupSearch() {
  els.searchInput.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.q = els.searchInput.value.trim();
      loadDocs();
    }, 300);
  });
}

function setupButtons() {
  els.savePath.addEventListener("click", async () => {
    const paths = parsePaths();
    if (!paths.length) {
      setStatus("Please enter at least one valid folder path.", true);
      return;
    }
    try {
      setStatus("Scanning...", false);
      const res = await api("/api/config", {
        method: "POST",
        body: JSON.stringify({
          root_paths: paths,
          auto_tag: { enabled: els.autoTagToggle.checked },
        }),
      });
      state.config = res.config;
      setStatus(
        `Scan complete. New: ${res.scan.new}, Updated: ${res.scan.updated}, Removed: ${res.scan.removed}`
      );
      await loadTags();
      await loadDocs();
    } catch (err) {
      setStatus(err.message, true);
    }
  });

  els.rescan.addEventListener("click", async () => {
    try {
      setStatus("Rescanning...", false);
      const res = await api("/api/rescan", { method: "POST" });
      setStatus(
        `Rescan complete. New: ${res.new}, Updated: ${res.updated}, Removed: ${res.removed}`
      );
      await loadTags();
      await loadDocs();
    } catch (err) {
      setStatus(err.message, true);
    }
  });

  els.saveAi.addEventListener("click", async () => {
    try {
      const payload = {
        api_key: els.aiKey.value.trim(),
        model: els.aiModel.value.trim(),
        base_url: els.aiBaseUrl.value.trim(),
        enabled: els.aiEnable.checked,
        auto_on_scan: els.aiAuto.checked,
      };
      const res = await api("/api/ai/config", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      state.config.ai = res;
      setStatus("AI settings saved.");
    } catch (err) {
      setStatus(err.message, true);
    }
  });

  els.aiClassifyAll.addEventListener("click", async () => {
    if (!els.aiEnable.checked) {
      setStatus("Enable AI first.", true);
      return;
    }
    try {
      setStatus("AI classifying all documents...", false);
      const force = !els.aiOnlyUnclassified.checked;
      const res = await api("/api/ai/classify_all", {
        method: "POST",
        body: JSON.stringify({ force }),
      });
      setAiProgress(res);
      const timer = setInterval(async () => {
        try {
          const status = await api("/api/ai/classify_all/status");
          setAiProgress(status);
          if (status.status !== "running") {
            clearInterval(timer);
            await loadTags();
            await loadDocs();
          }
        } catch (err) {
          clearInterval(timer);
          setStatus(err.message, true);
        }
      }, 1200);
    } catch (err) {
      setStatus(err.message, true);
    }
  });

  if (els.themeSelect) {
    els.themeSelect.addEventListener("change", () => {
      applyTheme(els.themeSelect.value);
    });
  }

  document.querySelectorAll(".section-toggle").forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = btn.dataset.toggle;
      const section = document.querySelector(`.section[data-section="${key}"]`);
      if (!section) return;
      const collapsed = !section.classList.contains("collapsed");
      section.classList.toggle("collapsed", collapsed);
      state.sectionCollapsed[key] = collapsed;
      btn.textContent = collapsed ? "Show" : "Hide";
      saveSectionCollapsed();
    });
  });
}

async function init() {
  setupButtons();
  setupSearch();
  await loadConfig();

  document.querySelectorAll(".section[data-section]").forEach((section) => {
    const key = section.dataset.section;
    const collapsed = Boolean(state.sectionCollapsed[key]);
    section.classList.toggle("collapsed", collapsed);
    const btn = section.querySelector(".section-toggle");
    if (btn) {
      btn.textContent = collapsed ? "Show" : "Hide";
    }
  });
}

init().catch((err) => setStatus(err.message, true));

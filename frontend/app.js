const state = {
  brand: "hyundai",
  source: "navigation",
  models: [],
  displayAudioResources: null,
  selectedModel: "",
  selectedDownloadUrl: "",
  lastCompletedCount: 0,
  pollTimer: null,
};

const els = {
  appVersion: document.getElementById("app-version"),
  disclaimerModal: document.getElementById("disclaimer-modal"),
  disclaimerCheckbox: document.getElementById("disclaimer-checkbox"),
  disclaimerAcceptBtn: document.getElementById("disclaimer-accept-btn"),
  noticesBtn: document.getElementById("notices-btn"),
  noticesModal: document.getElementById("notices-modal"),
  noticesCloseBtn: document.getElementById("notices-close-btn"),
  noticesBody: document.getElementById("notices-body"),
  vinBtn: document.getElementById("vin-btn"),
  vinModal: document.getElementById("vin-modal"),
  vinCloseBtn: document.getElementById("vin-close-btn"),
  vinForm: document.getElementById("vin-form"),
  vinInput: document.getElementById("vin-input"),
  vinSubmitBtn: document.getElementById("vin-submit-btn"),
  vinResult: document.getElementById("vin-result"),
  imageModal: document.getElementById("image-modal"),
  imageModalTitle: document.getElementById("image-modal-title"),
  imageModalImg: document.getElementById("image-modal-img"),
  imageModalCloseBtn: document.getElementById("image-modal-close-btn"),
  chooseDirBtn: document.getElementById("choose-dir-btn"),
  healthPill: document.getElementById("health-pill"),
  regionPill: document.getElementById("region-pill"),
  tabBtns: document.querySelectorAll(".tab-btn"),
  sourceBtns: document.querySelectorAll(".source-btn"),
  displayAudioBanner: document.getElementById("display-audio-banner"),
  daResourcesBtn: document.getElementById("da-resources-btn"),
  daResourcesPanel: document.getElementById("da-resources-panel"),
  daResourcesModal: document.getElementById("da-resources-modal"),
  daResourcesModalTitle: document.getElementById("da-resources-modal-title"),
  daResourcesCloseBtn: document.getElementById("da-resources-close-btn"),
  daResourcesModalBody: document.getElementById("da-resources-modal-body"),
  modelsTableWrap: document.getElementById("models-table-wrap"),
  filterForm: document.getElementById("filter-form"),
  regionSelect: document.getElementById("region-select"),
  loadModelsBtn: document.getElementById("load-models-btn"),
  modelSearch: document.getElementById("model-search"),
  modelsCount: document.getElementById("models-count"),
  modelsError: document.getElementById("models-error"),
  modelsTbody: document.getElementById("models-tbody"),
  modelPreview: document.getElementById("model-preview"),
  downloadForm: document.getElementById("download-form"),
  downloadError: document.getElementById("download-error"),
  dlModel: document.getElementById("dl-model"),
  dlSubdir: document.getElementById("dl-subdir"),
  dlConcurrency: document.getElementById("dl-concurrency"),
  dlCode: document.getElementById("dl-code"),
  dlVersion: document.getElementById("dl-version"),
  startDlBtn: document.getElementById("start-dl-btn"),
  jobsCount: document.getElementById("jobs-count"),
  jobsList: document.getElementById("jobs-list"),
  filesList: document.getElementById("files-list"),
  refreshFilesBtn: document.getElementById("refresh-files-btn"),
};

function formatBytes(bytes) {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let val = bytes;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val.toFixed(idx === 0 ? 0 : 2)} ${units[idx]}`;
}

function escapeHtml(str) {
  return String(str)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

async function fetchHealth() {
  try {
    const res = await fetch("/api/health");
    const data = await res.json();
    if (data.version && els.appVersion) {
      els.appVersion.textContent = `v${data.version}`;
    }
    if (data.browser_lifecycle && !window._desktopEventSource) {
      window._desktopEventSource = new EventSource("/api/desktop/events");
    }
    if (data.status === "ok") {
      els.healthPill.textContent = `Ready • ${data.download_dir}`;
      els.healthPill.className = "pill pill-ok";
    } else {
      els.healthPill.textContent = "Backend degraded";
      els.healthPill.className = "pill pill-warn";
    }
  } catch {
    els.healthPill.textContent = "Backend unreachable";
    els.healthPill.className = "pill pill-warn";
  }
}

async function loadModels(event) {
  if (event) event.preventDefault();
  const region = els.regionSelect.value;

  els.loadModelsBtn.disabled = true;
  els.loadModelsBtn.textContent = "Loading...";
  els.modelsError.classList.add("hidden");
  if (els.modelsTableWrap) els.modelsTableWrap.classList.remove("hidden");
  if (els.daResourcesPanel) els.daResourcesPanel.classList.add("hidden");
  els.modelsTbody.innerHTML =
    '<tr><td colspan="4" class="empty-cell">Fetching models from Hyundai servers...</td></tr>';

  try {
    const endpoint =
      state.source === "display_audio" ? "/api/display-audio/models" : "/api/models";
    const res = await fetch(
      `${endpoint}?brand=${encodeURIComponent(state.brand)}&region=${encodeURIComponent(region)}`
    );
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "Failed to load models");
    }
    state.models = data.models || [];
    state.displayAudioResources = state.source === "display_audio" ? (data.resources || null) : null;
    els.regionPill.textContent =
      region === "AUTO" ? `GeoIP → ${data.region}` : `Region: ${data.region}`;
    els.regionPill.className = "pill pill-ok";
    renderModels();
  } catch (err) {
    if (els.modelsTableWrap) els.modelsTableWrap.classList.remove("hidden");
    if (els.daResourcesPanel) els.daResourcesPanel.classList.add("hidden");
    els.modelsError.textContent = err.message;
    els.modelsError.classList.remove("hidden");
    els.modelsTbody.innerHTML =
      '<tr><td colspan="4" class="empty-cell">Could not load models. Try selecting a specific region.</td></tr>';
  } finally {
    els.loadModelsBtn.disabled = false;
    els.loadModelsBtn.textContent = "Refresh";
  }
}

function openImageModal(src, title) {
  if (!els.imageModal || !els.imageModalImg || !src) return;
  els.imageModalTitle.textContent = title || "Preview";
  els.imageModalImg.src = src;
  els.imageModalImg.alt = title || "Preview";
  els.imageModal.classList.remove("hidden");
}

function closeImageModal() {
  if (!els.imageModal) return;
  els.imageModal.classList.add("hidden");
  if (els.imageModalImg) els.imageModalImg.src = "";
}

if (els.imageModalCloseBtn && els.imageModal) {
  els.imageModalCloseBtn.addEventListener("click", closeImageModal);
  els.imageModal.addEventListener("click", (e) => {
    if (e.target === els.imageModal) closeImageModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (!els.imageModal.classList.contains("hidden")) closeImageModal();
      if (els.daResourcesModal && !els.daResourcesModal.classList.contains("hidden")) {
        els.daResourcesModal.classList.add("hidden");
      }
    }
  });
}

function renderModelPreview(model) {
  if (!els.modelPreview) return;
  if (!model || (!model.image_url && !model.platform_image_url)) {
    els.modelPreview.classList.add("hidden");
    els.modelPreview.innerHTML = "";
    return;
  }

  const carImg = model.image_url
    ? `<img class="model-preview-car" src="${escapeHtml(model.image_url)}" alt="${escapeHtml(model.name)}" title="Click to view full size" data-full-src="${escapeHtml(model.image_url)}" data-full-title="${escapeHtml(model.name)}" onerror="this.remove()" />`
    : "";
  const pfmImg = model.platform_image_url
    ? `<img class="model-preview-pfm" src="${escapeHtml(model.platform_image_url)}" alt="Head unit" title="Click to view full size" data-full-src="${escapeHtml(model.platform_image_url)}" data-full-title="${escapeHtml(model.name)} — Head Unit" onerror="this.remove()" />`
    : "";

  const metaLine = [model.years, model.generation, model.model].filter(Boolean).join(" • ");
  els.modelPreview.innerHTML = `
    <div class="model-preview-media">
      ${carImg}
      ${pfmImg}
    </div>
    <div class="model-preview-info">
      <strong>${escapeHtml(model.name)}</strong>
      ${metaLine ? `<div class="muted">${escapeHtml(metaLine)}</div>` : ""}
      <div class="muted">${escapeHtml(model.version || model.model)}</div>
    </div>
  `;
  els.modelPreview.querySelectorAll("img[data-full-src]").forEach((img) => {
    img.addEventListener("click", () => {
      openImageModal(
        img.getAttribute("data-full-src"),
        img.getAttribute("data-full-title")
      );
    });
  });
  els.modelPreview.classList.remove("hidden");
}

function selectModel(modelId, code, downloadUrl) {
  state.selectedModel = modelId;
  state.selectedDownloadUrl = downloadUrl || "";
  els.dlModel.value = modelId;
  els.dlCode.value = code || "";
  els.dlSubdir.value = `${state.brand}_${modelId}`;
  const matched = state.models.find((m) => m.model === modelId) || null;
  renderModelPreview(matched);
  renderModels();
}

function matchGlob(value, pattern) {
  const escaped = pattern
    .replace(/[.+^${}()|[\]\\]/g, "\\$&")
    .replaceAll("*", ".*")
    .replaceAll("?", ".");
  return new RegExp(`^${escaped}$`, "i").test(value);
}

function matchesSwIdx(model, query) {
  if (!query || !Array.isArray(model.sw_ver_idxs)) return false;
  return model.sw_ver_idxs.some((pattern) => matchGlob(query, pattern));
}

function renderDisplayAudioResources(container, resources, { closeModal = false } = {}) {
  if (!container || !resources) return;
  const official = resources.official_portals || [];
  const community = resources.community_resources || [];
  const publicRegions = resources.public_regions || [];

  const renderCards = (items, badgeClass) =>
    items
      .map(
        (item) => `
        <a class="da-res-card" href="${escapeHtml(item.url)}" target="_blank" rel="noreferrer">
          <div class="da-res-card-head">
            <span class="da-res-card-title">${escapeHtml(item.title)} ↗</span>
            <span class="badge ${badgeClass}">${escapeHtml(item.badge)}</span>
          </div>
          <div class="da-res-card-desc">${escapeHtml(item.description)}</div>
        </a>
      `
      )
      .join("");

  const regLabel = escapeHtml(resources.region || "Regional");
  container.innerHTML = `
    <p class="da-res-summary">${escapeHtml(resources.summary || "")}</p>
    ${
      official.length
        ? `<div class="da-res-section">
             <h3>Official Portals &amp; Service / TSB Resources (${regLabel})</h3>
             <div class="da-res-grid">${renderCards(official, "badge-running")}</div>
           </div>`
        : ""
    }
    ${
      community.length
        ? `<div class="da-res-section">
             <h3>Regional Communities &amp; D2V Guides (${regLabel})</h3>
             <div class="da-res-grid">${renderCards(community, "badge-queued")}</div>
           </div>`
        : ""
    }
    ${
      publicRegions.length
        ? `<div class="da-res-section">
             <h3>Official Public Display Audio Catalogs (Direct Download in App)</h3>
             <div class="da-res-regions">
               ${publicRegions
                 .map(
                   (r) => `
                   <button type="button" class="da-res-region-btn" data-switch-region="${escapeHtml(r.code)}">
                     <strong>Switch to ${escapeHtml(r.label)} →</strong>
                     <span>${escapeHtml(r.note)}</span>
                   </button>
                 `
                 )
                 .join("")}
             </div>
             ${
               resources.cross_region_warning
                 ? `<p class="da-res-warning"><strong>Cross-region caution:</strong> ${escapeHtml(resources.cross_region_warning)}</p>`
                 : ""
             }
           </div>`
        : ""
    }
  `;

  container.querySelectorAll(".da-res-region-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetRegion = btn.getAttribute("data-switch-region");
      if (!targetRegion) return;
      if (closeModal && els.daResourcesModal) {
        els.daResourcesModal.classList.add("hidden");
      }
      els.regionSelect.value = targetRegion;
      loadModels();
    });
  });
}

function renderModels() {
  const rawQuery = els.modelSearch.value.trim();
  const query = rawQuery.toLowerCase();
  const filtered = state.models.filter((m) => {
    if (!query) return true;
    return (
      m.model.toLowerCase().includes(query) ||
      m.name.toLowerCase().includes(query) ||
      m.version.toLowerCase().includes(query) ||
      (m.years && m.years.toLowerCase().includes(query)) ||
      (m.generation && m.generation.toLowerCase().includes(query)) ||
      matchesSwIdx(m, rawQuery)
    );
  });

  els.modelsCount.textContent = `${filtered.length} models`;
  const showResourcesInline =
    state.source === "display_audio" &&
    state.models.length === 0 &&
    !rawQuery &&
    Boolean(state.displayAudioResources);

  if (showResourcesInline && els.daResourcesPanel && els.modelsTableWrap) {
    els.modelsTableWrap.classList.add("hidden");
    els.daResourcesPanel.classList.remove("hidden");
    renderDisplayAudioResources(els.daResourcesPanel, state.displayAudioResources);
    return;
  }

  if (els.modelsTableWrap) els.modelsTableWrap.classList.remove("hidden");
  if (els.daResourcesPanel) els.daResourcesPanel.classList.add("hidden");

  if (!filtered.length) {
    const msg =
      state.source === "display_audio" && !rawQuery
        ? "No public Display Audio packages published for this brand/region (try US, CA, AU, or KR)."
        : "No matching models found.";
    els.modelsTbody.innerHTML =
      `<tr><td colspan="4" class="empty-cell">${msg}</td></tr>`;
    return;
  }

  els.modelsTbody.innerHTML = filtered
    .map((m) => {
      const isSelected = m.model === state.selectedModel;
      const isSwMatch = rawQuery.length >= 4 && matchesSwIdx(m, rawQuery);
      return `
        <tr class="${isSelected ? "selected" : ""}" data-model="${escapeHtml(m.model)}" data-code="${escapeHtml(m.download_code || "")}" data-url="${escapeHtml(m.download_url || "")}">
          <td>
            <strong>${escapeHtml(m.name)}</strong>
            ${state.source === "display_audio" || m.source === "display_audio" ? '<span class="badge badge-cancelled" style="margin-left: 0.35rem;">No Nav • FAT32</span>' : ""}
            ${m.dvs ? `<span class="badge badge-queued" style="margin-left: 0.35rem;">${escapeHtml(m.dvs)}</span>` : ""}
            ${isSwMatch ? '<span class="badge badge-completed" style="margin-left: 0.35rem;">SW Match</span>' : ""}
          </td>
          <td>${escapeHtml(m.years || "—")}</td>
          <td><code>${escapeHtml(m.version || "—")}</code></td>
          <td class="col-action">
            <div class="action-group">
              <button type="button" class="btn btn-small quick-dl-btn btn-accent" data-model="${escapeHtml(m.model)}" data-code="${escapeHtml(m.download_code || "")}" data-url="${escapeHtml(m.download_url || "")}">
                Download
              </button>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");

  els.modelsTbody.querySelectorAll("tr[data-model]").forEach((row) => {
    row.addEventListener("click", (e) => {
      if (e.target.closest("button")) return;
      selectModel(
        row.getAttribute("data-model"),
        row.getAttribute("data-code"),
        row.getAttribute("data-url")
      );
    });
  });

  els.modelsTbody.querySelectorAll(".quick-dl-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const modelId = btn.getAttribute("data-model") || "";
      const code = btn.getAttribute("data-code") || "";
      const dlUrl = btn.getAttribute("data-url") || "";
      selectModel(modelId, code, dlUrl);
      await triggerDownload({
        brand: state.brand,
        region: els.regionSelect.value,
        model: modelId,
        subdir: `${state.brand}_${modelId}`,
        concurrency: Number(els.dlConcurrency.value) || 6,
        download_code: code || null,
        download_url: dlUrl || null,
        source: state.source,
        version: null,
      });
    });
  });
}

async function triggerDownload(payload) {
  els.downloadError.classList.add("hidden");
  els.startDlBtn.disabled = true;
  try {
    const res = await fetch("/api/downloads", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "Failed to start download");
    }
    await fetchJobs();
  } catch (err) {
    els.downloadError.textContent = err.message;
    els.downloadError.classList.remove("hidden");
  } finally {
    els.startDlBtn.disabled = false;
  }
}

async function startDownload(event) {
  event.preventDefault();
  const model = els.dlModel.value.trim();
  if (!model) return;
  await triggerDownload({
    brand: state.brand,
    region: els.regionSelect.value,
    model,
    subdir: els.dlSubdir.value.trim() || null,
    concurrency: Number(els.dlConcurrency.value) || 6,
    download_code: els.dlCode.value.trim() || null,
    download_url: state.selectedDownloadUrl || null,
    source: state.source,
    version: els.dlVersion.value.trim() || null,
  });
}

async function fetchJobs() {
  try {
    const res = await fetch("/api/downloads");
    const data = await res.json();
    const jobs = data.jobs || [];
    renderJobs(jobs);

    const completedCount = jobs.filter((j) => j.status === "completed").length;
    if (completedCount !== state.lastCompletedCount) {
      state.lastCompletedCount = completedCount;
      fetchFiles();
    }

    const hasActive = jobs.some((j) => j.status === "running" || j.status === "queued");
    schedulePoll(hasActive ? 1200 : 4000);
  } catch {
    schedulePoll(4000);
  }
}

function schedulePoll(ms) {
  if (state.pollTimer) clearTimeout(state.pollTimer);
  state.pollTimer = setTimeout(fetchJobs, ms);
}

function renderJobs(jobs) {
  const activeCount = jobs.filter((j) => j.status === "running" || j.status === "queued").length;
  els.jobsCount.textContent = `${activeCount} active`;

  if (!jobs.length) {
    els.jobsList.innerHTML = '<p class="muted">No downloads started yet.</p>';
    return;
  }

  els.jobsList.innerHTML = jobs
    .map((job) => {
      const active = job.status === "running" || job.status === "queued";
      const logsText = (job.logs || []).slice(-18).join("\n");
      return `
        <div class="job-card">
          <div class="job-head">
            <div>
              <strong>${escapeHtml(job.brand.toUpperCase())}</strong> • <code>${escapeHtml(job.model)}</code>
              ${job.source === "display_audio" ? '<span class="badge badge-cancelled">No Nav • FAT32</span>' : ""}
              <span class="badge badge-${escapeHtml(job.status)}">${escapeHtml(job.status)}</span>
            </div>
            <button type="button" class="btn btn-small ${active ? "btn-danger" : ""} job-action-btn" data-id="${escapeHtml(job.id)}">
              ${active ? "Cancel" : "Remove"}
            </button>
          </div>
          <div class="muted" style="font-size: 0.78rem;">
            Target: <code>${escapeHtml(job.output_dir)}</code> • <strong>${Number(job.progress || 0).toFixed(1)}%</strong>
          </div>
          <div class="progress-bar">
            <div class="progress-fill" style="width: ${Math.min(100, Number(job.progress || 0))}%"></div>
          </div>
          ${
            logsText
              ? `<details class="job-logs-details" ${active || job.status === "failed" ? "open" : ""}>
                   <summary>Logs (${(job.logs || []).length})</summary>
                   <pre class="job-logs">${escapeHtml(logsText)}</pre>
                 </details>`
              : ""
          }
        </div>
      `;
    })
    .join("");

  els.jobsList.querySelectorAll(".job-action-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.getAttribute("data-id");
      await fetch(`/api/downloads/${encodeURIComponent(id)}`, { method: "DELETE" });
      await fetchJobs();
      await fetchFiles();
    });
  });
}

async function fetchFiles() {
  try {
    const res = await fetch("/api/files");
    const data = await res.json();
    const entries = data.entries || [];
    if (!entries.length) {
      els.filesList.innerHTML = '<p class="muted">No files downloaded yet.</p>';
      return;
    }
    els.filesList.innerHTML = entries
      .map(
        (entry) => `
        <div class="file-row">
          <div class="file-meta">
            <span>${entry.is_dir ? "📁" : "📄"}</span>
            <strong class="file-name" title="${escapeHtml(entry.name)}">${escapeHtml(entry.name)}</strong>
            ${entry.has_ver ? '<span class="badge badge-completed">Nav • exFAT</span>' : (entry.is_dir ? '<span class="badge badge-cancelled">No Nav • FAT32</span>' : "")}
          </div>
          <div class="file-actions">
            <span class="muted">${formatBytes(entry.size_bytes)}</span>
            <button type="button" class="btn btn-small btn-danger delete-file-btn" data-name="${escapeHtml(entry.name)}">Delete</button>
          </div>
        </div>
      `
      )
      .join("");

    els.filesList.querySelectorAll(".delete-file-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const name = btn.getAttribute("data-name");
        if (!confirm(`Delete "${name}" from downloads?`)) return;
        await fetch(`/api/files/${encodeURIComponent(name)}`, { method: "DELETE" });
        await fetchFiles();
      });
    });
  } catch {
    els.filesList.innerHTML = '<p class="muted">Unable to list downloaded files.</p>';
  }
}

els.tabBtns.forEach((btn) => {
  btn.addEventListener("click", () => {
    const brand = btn.getAttribute("data-brand");
    if (!brand || brand === state.brand) return;
    state.brand = brand;
    state.selectedModel = "";
    state.selectedDownloadUrl = "";
    els.tabBtns.forEach((b) => b.classList.toggle("active", b === btn));
    loadModels();
  });
});

els.sourceBtns.forEach((btn) => {
  btn.addEventListener("click", () => {
    const source = btn.getAttribute("data-source");
    if (!source || source === state.source) return;
    state.source = source;
    state.selectedModel = "";
    state.selectedDownloadUrl = "";
    els.sourceBtns.forEach((b) => b.classList.toggle("active", b === btn));
    if (els.displayAudioBanner) {
      els.displayAudioBanner.classList.toggle("hidden", source !== "display_audio");
    }
    loadModels();
  });
});

els.regionSelect.addEventListener("change", () => loadModels());
els.filterForm.addEventListener("submit", loadModels);
els.modelSearch.addEventListener("input", renderModels);
els.downloadForm.addEventListener("submit", startDownload);
els.refreshFilesBtn.addEventListener("click", fetchFiles);

function initDesktopBridge() {
  if (window.pywebview && window.pywebview.api && els.chooseDirBtn) {
    els.chooseDirBtn.classList.remove("hidden");
  }
}

if (els.chooseDirBtn) {
  els.chooseDirBtn.addEventListener("click", async () => {
    if (!window.pywebview || !window.pywebview.api) return;
    const chosen = await window.pywebview.api.choose_download_dir();
    if (chosen) {
      await fetchHealth();
      await fetchFiles();
    }
  });
}

if (els.disclaimerCheckbox && els.disclaimerAcceptBtn && els.disclaimerModal) {
  els.disclaimerCheckbox.addEventListener("change", () => {
    els.disclaimerAcceptBtn.disabled = !els.disclaimerCheckbox.checked;
  });
  els.disclaimerAcceptBtn.addEventListener("click", () => {
    if (!els.disclaimerCheckbox.checked) return;
    els.disclaimerModal.classList.add("hidden");
  });
}

async function openNoticesModal() {
  if (!els.noticesModal || !els.noticesBody) return;
  els.noticesModal.classList.remove("hidden");
  els.noticesBody.innerHTML = '<p class="muted">Loading official release notes...</p>';
  try {
    const region = els.regionSelect.value;
    const res = await fetch(
      `/api/notices?brand=${encodeURIComponent(state.brand)}&region=${encodeURIComponent(region)}`
    );
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "Failed to load release notes");
    }
    const notices = data.notices || [];
    if (!notices.length) {
      els.noticesBody.innerHTML = '<p class="muted">No release notes available for this brand/region.</p>';
      return;
    }
    els.noticesBody.innerHTML = notices
      .map(
        (n) => `
        <div class="notice-item">
          <div>
            <strong>${escapeHtml(n.title)}</strong>
            <div class="muted" style="font-size: 0.78rem;">${escapeHtml(n.pub_date)}</div>
          </div>
          ${n.notice_url ? `<a href="${escapeHtml(n.notice_url)}" target="_blank" rel="noreferrer">Open →</a>` : ""}
        </div>
      `
      )
      .join("");
  } catch (err) {
    els.noticesBody.innerHTML = `<div class="alert alert-error">${escapeHtml(err.message)}</div>`;
  }
}

if (els.daResourcesBtn && els.daResourcesModal && els.daResourcesCloseBtn && els.daResourcesModalBody) {
  els.daResourcesBtn.addEventListener("click", async () => {
    els.daResourcesModal.classList.remove("hidden");
    els.daResourcesModalBody.innerHTML = '<p class="muted">Loading Display Audio resources...</p>';
    try {
      const region = els.regionSelect.value || "EU";
      const res = await fetch(
        `/api/display-audio/resources?brand=${encodeURIComponent(state.brand)}&region=${encodeURIComponent(region)}`
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed to load resources");
      if (els.daResourcesModalTitle) {
        els.daResourcesModalTitle.textContent = `Display Audio Resources — ${data.region} (${String(data.brand || "").toUpperCase()})`;
      }
      renderDisplayAudioResources(els.daResourcesModalBody, data, { closeModal: true });
    } catch (err) {
      els.daResourcesModalBody.innerHTML = `<div class="alert alert-error">${escapeHtml(err.message)}</div>`;
    }
  });
  els.daResourcesCloseBtn.addEventListener("click", () => els.daResourcesModal.classList.add("hidden"));
  els.daResourcesModal.addEventListener("click", (e) => {
    if (e.target === els.daResourcesModal) els.daResourcesModal.classList.add("hidden");
  });
}

if (els.noticesBtn && els.noticesModal && els.noticesCloseBtn) {
  els.noticesBtn.addEventListener("click", openNoticesModal);
  els.noticesCloseBtn.addEventListener("click", () => els.noticesModal.classList.add("hidden"));
  els.noticesModal.addEventListener("click", (e) => {
    if (e.target === els.noticesModal) els.noticesModal.classList.add("hidden");
  });
}

if (els.vinBtn && els.vinModal && els.vinCloseBtn && els.vinForm) {
  els.vinBtn.addEventListener("click", () => {
    els.vinModal.classList.remove("hidden");
    els.vinInput.focus();
  });
  els.vinCloseBtn.addEventListener("click", () => els.vinModal.classList.add("hidden"));
  els.vinModal.addEventListener("click", (e) => {
    if (e.target === els.vinModal) els.vinModal.classList.add("hidden");
  });
  els.vinForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const vin = els.vinInput.value.trim().toUpperCase();
    if (!vin) return;
    els.vinSubmitBtn.disabled = true;
    els.vinSubmitBtn.textContent = "Checking...";
    els.vinResult.innerHTML = '<p class="muted">Querying official portal...</p>';
    try {
      const region = els.regionSelect.value;
      const res = await fetch(
        `/api/search/vin?vin=${encodeURIComponent(vin)}&brand=${encodeURIComponent(state.brand)}&region=${encodeURIComponent(region)}`
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "VIN lookup failed");
      if (!data.found || !data.models.length) {
        els.vinResult.innerHTML = `<div class="alert alert-info">${escapeHtml(data.message)} (${escapeHtml(data.region)})</div>`;
        return;
      }
      els.vinResult.innerHTML = data.models
        .map(
          (m) => `
          <div class="notice-item">
            <div>
              <strong>${escapeHtml(m.name)}</strong>
              <div class="muted" style="font-size: 0.78rem;">${escapeHtml(m.platform || m.source)} • <code>${escapeHtml(m.version || "—")}</code></div>
            </div>
            ${
              m.download_url
                ? `<button type="button" class="btn btn-small btn-accent vin-dl-btn" data-model="${escapeHtml(m.model)}" data-url="${escapeHtml(m.download_url)}">Download</button>`
                : `<button type="button" class="btn btn-small vin-select-btn" data-query="${escapeHtml(m.version || m.name || m.model || "")}">Find in List</button>`
            }
          </div>
        `
        )
        .join("");

      els.vinResult.querySelectorAll(".vin-dl-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const modelId = btn.getAttribute("data-model") || vin;
          const dlUrl = btn.getAttribute("data-url") || "";
          els.vinModal.classList.add("hidden");
          await triggerDownload({
            brand: state.brand,
            region: data.region,
            model: modelId,
            subdir: `${state.brand}_${modelId}`,
            concurrency: Number(els.dlConcurrency.value) || 6,
            download_code: null,
            download_url: dlUrl,
            source: "display_audio",
            version: null,
          });
        });
      });

      els.vinResult.querySelectorAll(".vin-select-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const query = btn.getAttribute("data-query") || "";
          els.vinModal.classList.add("hidden");
          els.modelSearch.value = query;
          if (state.source !== "navigation") {
            state.source = "navigation";
            els.sourceBtns.forEach((b) =>
              b.classList.toggle("active", b.getAttribute("data-source") === "navigation")
            );
            if (els.displayAudioBanner) {
              els.displayAudioBanner.classList.add("hidden");
            }
            await loadModels();
          } else {
            renderModels();
          }
        });
      });
    } catch (err) {
      els.vinResult.innerHTML = `<div class="alert alert-error">${escapeHtml(err.message)}</div>`;
    } finally {
      els.vinSubmitBtn.disabled = false;
      els.vinSubmitBtn.textContent = "Check VIN";
    }
  });
}

window.addEventListener("pywebviewready", initDesktopBridge);
initDesktopBridge();

fetchHealth();
loadModels();
fetchJobs();
fetchFiles();

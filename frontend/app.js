const state = {
  models: [],
  jobsPollTimer: null,
};

const els = {
  healthPill: document.getElementById("health-pill"),
  filterForm: document.getElementById("filter-form"),
  brandSelect: document.getElementById("brand-select"),
  regionSelect: document.getElementById("region-select"),
  loadModelsBtn: document.getElementById("load-models-btn"),
  modelSearch: document.getElementById("model-search"),
  modelsCount: document.getElementById("models-count"),
  modelsError: document.getElementById("models-error"),
  modelsTbody: document.getElementById("models-tbody"),
  downloadForm: document.getElementById("download-form"),
  dlModel: document.getElementById("dl-model"),
  dlSubdir: document.getElementById("dl-subdir"),
  dlConcurrency: document.getElementById("dl-concurrency"),
  dlCode: document.getElementById("dl-code"),
  dlVersion: document.getElementById("dl-version"),
  startDlBtn: document.getElementById("start-dl-btn"),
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
    if (data.status === "ok") {
      els.healthPill.textContent = `Native Python ready • ${data.download_dir}`;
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
  const brand = els.brandSelect.value;
  const region = els.regionSelect.value;

  els.loadModelsBtn.disabled = true;
  els.loadModelsBtn.textContent = "Loading...";
  els.modelsError.classList.add("hidden");

  try {
    const res = await fetch(
      `/api/models?brand=${encodeURIComponent(brand)}&region=${encodeURIComponent(region)}`
    );
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "Failed to load models");
    }
    state.models = data.models || [];
    renderModels();
  } catch (err) {
    els.modelsError.textContent = err.message;
    els.modelsError.classList.remove("hidden");
  } finally {
    els.loadModelsBtn.disabled = false;
    els.loadModelsBtn.textContent = "Load Models";
  }
}

function renderModels() {
  const query = els.modelSearch.value.trim().toLowerCase();
  const filtered = state.models.filter((m) => {
    if (!query) return true;
    return (
      m.model.toLowerCase().includes(query) ||
      m.name.toLowerCase().includes(query) ||
      m.version.toLowerCase().includes(query)
    );
  });

  els.modelsCount.textContent = `${filtered.length} models`;
  if (!filtered.length) {
    els.modelsTbody.innerHTML =
      '<tr><td colspan="4" class="empty-cell">No matching models found.</td></tr>';
    return;
  }

  els.modelsTbody.innerHTML = filtered
    .map(
      (m) => `
      <tr>
        <td><code>${escapeHtml(m.model)}</code></td>
        <td>${escapeHtml(m.name)}</td>
        <td>${escapeHtml(m.version || "—")}</td>
        <td class="col-action">
          <button type="button" class="btn btn-small btn-primary select-model-btn" data-model="${escapeHtml(m.model)}" data-code="${escapeHtml(m.download_code || "")}">
            Select
          </button>
        </td>
      </tr>
    `
    )
    .join("");

  document.querySelectorAll(".select-model-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const modelId = btn.getAttribute("data-model") || "";
      const code = btn.getAttribute("data-code") || "";
      els.dlModel.value = modelId;
      if (els.dlCode) els.dlCode.value = code;
      if (!els.dlSubdir.value.trim()) {
        els.dlSubdir.value = `${els.brandSelect.value}_${modelId}`;
      }
      els.dlModel.focus();
    });
  });
}

async function startDownload(event) {
  event.preventDefault();
  const model = els.dlModel.value.trim();
  if (!model) return;

  els.startDlBtn.disabled = true;
  try {
    const payload = {
      brand: els.brandSelect.value,
      region: els.regionSelect.value,
      model,
      subdir: els.dlSubdir.value.trim() || null,
      concurrency: Number(els.dlConcurrency.value) || 4,
      download_code: els.dlCode ? (els.dlCode.value.trim() || null) : null,
      version: els.dlVersion.value.trim() || null,
    };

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
    alert(err.message);
  } finally {
    els.startDlBtn.disabled = false;
  }
}

async function fetchJobs() {
  try {
    const res = await fetch("/api/downloads");
    const data = await res.json();
    renderJobs(data.jobs || []);
  } catch {
    // Ignore transient polling errors
  }
}

function renderJobs(jobs) {
  if (!jobs.length) {
    els.jobsList.innerHTML = '<p class="muted">No downloads started yet.</p>';
    return;
  }

  els.jobsList.innerHTML = jobs
    .map((job) => {
      const active = job.status === "running" || job.status === "queued";
      const logsText = (job.logs || []).slice(-12).join("\n");
      return `
        <div class="job-card">
          <div class="job-head">
            <div>
              <strong>${escapeHtml(job.brand.toUpperCase())}</strong> • <code>${escapeHtml(job.model)}</code>
              <span class="badge badge-${escapeHtml(job.status)}">${escapeHtml(job.status)}</span>
            </div>
            <button type="button" class="btn btn-small ${active ? "btn-danger" : ""} job-action-btn" data-id="${escapeHtml(job.id)}">
              ${active ? "Cancel" : "Remove"}
            </button>
          </div>
          <div class="muted" style="font-size: 0.8rem;">
            Target: <code>${escapeHtml(job.output_dir)}</code> (${Number(job.progress || 0).toFixed(1)}%)
          </div>
          <div class="progress-bar">
            <div class="progress-fill" style="width: ${Math.min(100, Number(job.progress || 0))}%"></div>
          </div>
          ${logsText ? `<pre class="job-logs">${escapeHtml(logsText)}</pre>` : ""}
        </div>
      `;
    })
    .join("");

  document.querySelectorAll(".job-action-btn").forEach((btn) => {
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
          <span>${entry.is_dir ? "📁" : "📄"} <strong>${escapeHtml(entry.name)}</strong></span>
          <span class="muted">${formatBytes(entry.size_bytes)}</span>
        </div>
      `
      )
      .join("");
  } catch {
    els.filesList.innerHTML = '<p class="muted">Unable to list downloaded files.</p>';
  }
}

els.filterForm.addEventListener("submit", loadModels);
els.modelSearch.addEventListener("input", renderModels);
els.downloadForm.addEventListener("submit", startDownload);
els.refreshFilesBtn.addEventListener("click", fetchFiles);

fetchHealth();
fetchJobs();
fetchFiles();
state.jobsPollTimer = setInterval(() => {
  fetchJobs();
}, 2000);

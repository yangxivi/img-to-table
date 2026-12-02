const $ = (id) => document.getElementById(id);

const state = {
  files: [],          // 待识别的 File 列表
  originalUrls: [],   // 每个文件对应的原图 objectURL
  batches: [],        // 批量识别结果
  activeBatch: 0,     // 当前展示的结果索引
  result: null,       // 当前展示的单张结果（指向 batches[activeBatch]）
  rows: [],
  cells: [],
};

let toastTimer = null;

function toast(message, kind = "") {
  const el = $("toast");
  el.textContent = message;
  el.className = "toast" + (kind ? " " + kind : "");
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 4200);
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  let data = {};
  try { data = await response.json(); } catch (_) { /* empty body */ }
  if (!response.ok) {
    throw new Error(data.detail || data.error || `请求失败（HTTP ${response.status}）`);
  }
  return data;
}

async function refreshConfig() {
  try {
    const config = await api("/api/config");
    const statusEl = $("engineStatus");
    statusEl.textContent = config.configured
      ? (config.source === "env" ? "密钥已就绪 · 环境变量" : "密钥已就绪 · 设置页")
      : "未配置密钥 · 点击右上角设置";
    statusEl.classList.toggle("ready", config.configured);
    $("configStatus").textContent = config.hint;
  } catch (error) {
    $("engineStatus").textContent = "配置状态读取失败";
  }
}

function renderQueue() {
  const panel = $("queuePanel");
  panel.hidden = state.files.length === 0;
  $("queueTitle").textContent = `待识别图片（${state.files.length}）`;
  const list = $("queueList");
  list.innerHTML = "";
  state.files.forEach((file, index) => {
    const item = document.createElement("div");
    item.className = "queue-item";
    const name = document.createElement("span");
    name.className = "name";
    name.textContent = file.name;
    const stateLabel = document.createElement("span");
    stateLabel.className = "state";
    stateLabel.textContent = `${(file.size / 1024 / 1024).toFixed(2)} MB`;
    const remove = document.createElement("button");
    remove.className = "remove";
    remove.textContent = "×";
    remove.title = "移除";
    remove.addEventListener("click", () => {
      URL.revokeObjectURL(state.originalUrls[index]);
      state.files.splice(index, 1);
      state.originalUrls.splice(index, 1);
      renderQueue();
      updatePreview();
      $("recognizeBtn").disabled = state.files.length === 0;
    });
    item.append(name, stateLabel, remove);
    list.appendChild(item);
  });
}

function updatePreview(index = 0) {
  if (!state.files.length) {
    $("previewWrap").hidden = true;
    $("previewEmpty").hidden = false;
    return;
  }
  $("previewImg").src = state.originalUrls[Math.min(index, state.originalUrls.length - 1)];
  $("previewCaption").textContent = `原图（${Math.min(index + 1, state.files.length)} / ${state.files.length}）`;
  $("previewWrap").hidden = false;
  $("previewEmpty").hidden = true;
}

function setFiles(fileList) {
  const incoming = Array.from(fileList || []);
  if (!incoming.length) return;
  for (const file of incoming) {
    if (!file.type.startsWith("image/")) {
      toast(`跳过非图片文件：${file.name}`, "error");
      continue;
    }
    if (file.size > 12 * 1024 * 1024) {
      toast(`跳过超过 12MB 的图片：${file.name}`, "error");
      continue;
    }
    if (state.files.some((item) => item.name === file.name && item.size === file.size)) continue;
    state.files.push(file);
    state.originalUrls.push(URL.createObjectURL(file));
  }
  renderQueue();
  updatePreview();
  $("recognizeBtn").disabled = state.files.length === 0;
  $("resultCard").hidden = true;
  state.showProcessed = false;
}

function columnLabel(index) {
  let label = "";
  let value = index + 1;
  while (value > 0) {
    const remainder = (value - 1) % 26;
    label = String.fromCharCode(65 + remainder) + label;
    value = Math.floor((value - 1) / 26);
  }
  return label;
}

async function recognize() {
  if (!state.files.length) return;
  const button = $("recognizeBtn");
  button.disabled = true;
  button.textContent = "识别中…";
  $("progress").hidden = false;
  $("progressFill").style.width = "6%";
  $("progressText").textContent = `共 ${state.files.length} 张，正在校正几何形变…`;

  const form = new FormData();
  state.files.forEach((file) => form.append("files", file));
  form.append("mode", $("modeSelect").value);

  try {
    const data = await api("/api/recognize-batch", { method: "POST", body: form });
    state.batches = data.results;
    state.activeBatch = state.batches.findIndex((item) => item.ok);
    if (state.activeBatch < 0) state.activeBatch = 0;

    const queueLabels = document.querySelectorAll("#queueList .state");
    state.batches.forEach((item, index) => {
      if (queueLabels[index]) {
        queueLabels[index].textContent = item.ok ? "已识别" : "失败";
        queueLabels[index].className = "state " + (item.ok ? "ok" : "fail");
        queueLabels[index].title = item.ok ? "" : (item.error || "");
      }
    });

    renderBatchTabs();
    showBatch(0);
    $("resultCard").hidden = false;
    $("resultCard").scrollIntoView({ behavior: "smooth", block: "start" });
    $("step2").className = "step done";
    $("step3").className = "step active";
    toast(`批量识别完成：${data.succeeded} / ${data.total} 张成功`, "success");
  } catch (error) {
    toast(error.message, "error");
    if (/密钥|配置|鉴权/.test(error.message)) openSettings();
  } finally {
    $("progress").hidden = true;
    button.disabled = false;
    button.textContent = "开始识别";
  }
}

function renderBatchTabs() {
  const container = $("batchTabs");
  container.innerHTML = "";
  const isBatch = state.batches.length > 1;
  container.hidden = !isBatch;
  $("batchXlsxBtn").hidden = !isBatch;
  $("batchCsvBtn").hidden = !isBatch;
  $("csvBtn").hidden = isBatch;
  $("xlsxBtn").hidden = isBatch;
  if (!isBatch) return;

  state.batches.forEach((item, index) => {
    const tab = document.createElement("button");
    tab.className = "batch-tab" + (index === state.activeBatch ? " active" : "") + (item.ok ? "" : " failed");
    tab.textContent = `${index + 1}. ${item.filename}${item.ok ? "" : "（失败）"}`;
    tab.title = item.filename;
    tab.addEventListener("click", () => showBatch(index));
    container.appendChild(tab);
  });

  const summary = $("batchSummary");
  summary.hidden = false;
  const succeeded = state.batches.filter((item) => item.ok);
  const totalCells = succeeded.reduce((sum, item) => sum + item.stats.filled, 0);
  const corrected = succeeded.reduce((sum, item) => sum + item.stats.corrections, 0);
  const low = succeeded.reduce((sum, item) => sum + item.stats.low_confidence, 0);
  summary.textContent = `批量识别 ${state.batches.length} 张：成功 ${succeeded.length} 张，失败 ${state.batches.length - succeeded.length} 张 · 共识别 ${totalCells} 个单元格 · 自动纠正 ${corrected} 处 · ${low} 格待核对`;
}

function showBatch(index) {
  state.activeBatch = index;
  const item = state.batches[index];
  document.querySelectorAll("#batchTabs .batch-tab").forEach((tab, tabIndex) => {
    tab.classList.toggle("active", tabIndex === index);
  });

  if (!item.ok) {
    $("resultTable").innerHTML = "";
    toast(item.error || "该图片识别失败", "error");
    updatePreview(index);
    return;
  }
  state.result = item;
  state.rows = item.rows.map((row) => row.slice());
  state.cells = item.cells;
  renderResult();
  updatePreview(index);
  $("toggleProcessed").hidden = !item.preview_url;
  $("toggleProcessed").textContent = "查看校正图";
}

function addStat(title, value, sub, kind) {
  const card = document.createElement("div");
  card.className = "stat";
  const label = document.createElement("div");
  label.className = "stat-title";
  label.textContent = title;
  const number = document.createElement("div");
  number.className = "stat-value" + (kind ? " " + kind : "");
  number.textContent = value;
  const note = document.createElement("div");
  note.className = "stat-sub";
  note.textContent = sub;
  card.append(label, number, note);
  $("stats").appendChild(card);
}

function renderResult() {
  const result = state.result;
  const stats = result.stats;
  $("stats").innerHTML = "";
  $("accuracyPanel").hidden = true;
  addStat("表格规模", `${stats.rows} × ${stats.cols}`, "行 × 列");
  addStat("已识别单元格", String(stats.filled), `共 ${stats.cells} 格`);
  addStat(
    "规则校验通过率",
    (stats.rule_pass_rate * 100).toFixed(1) + "%",
    stats.rule_pass_rate >= 0.95 ? "达到目标" : "建议人工核对",
    stats.rule_pass_rate >= 0.95 ? "good" : "warn",
  );
  addStat(
    "自动纠正",
    String(stats.corrections),
    stats.low_confidence ? `${stats.low_confidence} 格待核对` : "未发现待核对项",
    stats.low_confidence ? "warn" : "good",
  );

  $("confidenceNote").textContent =
    `${result.engine} · ${result.confidence_note} 日志 ${result.log_id || "-"}`;
  $("engineTag").textContent = "引擎：" + result.engine;
  $("toggleProcessed").hidden = !result.preview_url;
  $("toggleProcessed").textContent = "查看校正图";
  renderTable();
  renderCorrections();
}

function renderTable() {
  const table = $("resultTable");
  table.innerHTML = "";
  const colCount = state.rows[0] ? state.rows[0].length : 0;

  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");
  const corner = document.createElement("th");
  corner.textContent = "#";
  headRow.appendChild(corner);
  for (let col = 0; col < colCount; col += 1) {
    const th = document.createElement("th");
    th.textContent = columnLabel(col);
    headRow.appendChild(th);
  }
  thead.appendChild(headRow);
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  state.cells.forEach((row, rowIndex) => {
    const tr = document.createElement("tr");
    tr.dataset.row = String(rowIndex);
    const rowHeader = document.createElement("th");
    rowHeader.textContent = String(rowIndex + 1);
    tr.appendChild(rowHeader);

    row.forEach((cell, colIndex) => {
      const td = document.createElement("td");
      td.dataset.row = String(rowIndex);
      td.dataset.col = String(colIndex);
      const low = cell.confidence !== null && cell.confidence < 0.95;
      if (low) td.classList.add("low");
      if (cell.corrected) {
        td.classList.add("fixed-row");
        td.title = cell.note || "已自动纠正";
      }
      if (!cell.value) td.classList.add("empty");

      const inner = document.createElement("div");
      inner.className = "cell-inner";
      const dot = document.createElement("i");
      dot.className = "dot " + (cell.corrected ? "fixed" : low ? "warn" : "ok");
      if (!cell.value) dot.className = "dot";
      const value = document.createElement("span");
      value.className = "val";
      value.contentEditable = "true";
      value.spellcheck = false;
      value.textContent = cell.value;
      value.addEventListener("input", () => {
        state.rows[rowIndex][colIndex] = value.textContent;
        cell.value = value.textContent;
        td.classList.toggle("empty", !value.textContent);
      });

      inner.append(dot, value);
      td.appendChild(inner);
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  applyFilter();
}

function applyFilter() {
  const enabled = $("lowOnly").checked;
  document.querySelectorAll("#resultTable tbody tr").forEach((tr) => {
    if (!enabled) {
      tr.hidden = false;
      return;
    }
    const index = Number(tr.dataset.row);
    tr.hidden = !state.cells[index].some(
      (cell) => cell.confidence !== null && cell.confidence < 0.95,
    );
  });
}

function renderCorrections() {
  const items = state.result.corrections || [];
  $("correctionBox").hidden = items.length === 0;
  $("correctionSummary").textContent = `查看自动纠正明细（${items.length} 处）`;
  const box = $("correctionList");
  box.innerHTML = "";
  items.slice(0, 100).forEach((item) => {
    const line = document.createElement("div");
    line.textContent = `第 ${item.row + 1} 行 / 第 ${item.col + 1} 列：${item.from} → ${item.to}（${item.reason}）`;
    box.appendChild(line);
  });
}

async function exportTable(format) {
  try {
    const response = await fetch("/api/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rows: state.rows, format }),
    });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.detail || "导出失败");
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = format === "xlsx" ? "table.xlsx" : "table.csv";
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast("导出成功", "success");
  } catch (error) {
    toast(error.message, "error");
  }
}

async function exportBatch(format) {
  const tables = state.batches
    .filter((item) => item.ok)
    .map((item, index) => ({
      name: (item.filename || `表格${index + 1}`).replace(/\.[^.]+$/, ""),
      rows: item.rows,
    }));
  if (!tables.length) {
    toast("没有可导出的表格", "error");
    return;
  }
  try {
    const response = await fetch("/api/export-batch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tables, format }),
    });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.detail || "汇总导出失败");
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = format === "xlsx" ? "tables_batch.xlsx" : "tables_batch.csv";
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast(`已汇总导出 ${tables.length} 张表格`, "success");
  } catch (error) {
    toast(error.message, "error");
  }
}

async function verifyAccuracy(file) {
  const form = new FormData();
  form.append("file", file);
  form.append("rows", JSON.stringify(state.rows));
  try {
    const data = await api("/api/compare", { method: "POST", body: form });
    const panel = $("accuracyPanel");
    panel.hidden = false;
    panel.className = "notice accuracy " + (data.target_met ? "pass" : "fail");
    panel.textContent =
      `实测单元格准确率 ${(data.cell_accuracy * 100).toFixed(2)}% · ` +
      `字符准确率 ${(data.char_accuracy * 100).toFixed(2)}% · ` +
      `对照 ${data.comparable} 格，${data.mismatches.length} 格不一致 · ` +
      (data.target_met ? "已达到 95% 目标" : "未达到 95% 目标，请核对高亮单元格");
    toast(data.target_met ? "准确率已达到 95% 目标" : "准确率未达标，请核对高亮单元格",
      data.target_met ? "success" : "error");
  } catch (error) {
    toast(error.message, "error");
  }
}

async function copyTable() {
  const text = state.rows
    .map((row) => row.map((value) => String(value).replace(/\t/g, " ")).join("\t"))
    .join("\n");
  try {
    await navigator.clipboard.writeText(text);
    toast("表格已复制到剪贴板，可直接粘贴到 Excel / WPS", "success");
  } catch (_) {
    const area = document.createElement("textarea");
    area.value = text;
    document.body.appendChild(area);
    area.select();
    document.execCommand("copy");
    area.remove();
    toast("表格已复制", "success");
  }
}

function openSettings() {
  $("settingsModal").hidden = false;
  refreshConfig();
  setTimeout(() => $("apiKey").focus(), 40);
}

function closeSettings() {
  $("settingsModal").hidden = true;
}

async function saveSettings() {
  try {
    await api("/api/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        api_key: $("apiKey").value.trim(),
        secret_key: $("secretKey").value.trim(),
      }),
    });
    $("apiKey").value = "";
    $("secretKey").value = "";
    closeSettings();
    refreshConfig();
    toast("密钥已保存到服务端", "success");
  } catch (error) {
    toast(error.message, "error");
  }
}

function init() {
  refreshConfig();
  const dropzone = $("dropzone");
  dropzone.addEventListener("click", () => $("fileInput").click());
  dropzone.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      $("fileInput").click();
    }
  });
  dropzone.addEventListener("dragover", (event) => {
    event.preventDefault();
    dropzone.classList.add("dragover");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
  dropzone.addEventListener("drop", (event) => {
    event.preventDefault();
    dropzone.classList.remove("dragover");
    setFiles(event.dataTransfer.files);
  });
  $("fileInput").addEventListener("change", (event) => {
    setFiles(event.target.files);
    event.target.value = "";
  });

  $("recognizeBtn").addEventListener("click", recognize);
  $("clearQueue").addEventListener("click", () => {
    state.originalUrls.forEach((url) => URL.revokeObjectURL(url));
    state.files = [];
    state.originalUrls = [];
    state.batches = [];
    renderQueue();
    updatePreview();
    $("recognizeBtn").disabled = true;
    $("resultCard").hidden = true;
  });
  $("lowOnly").addEventListener("change", applyFilter);
  $("verifyBtn").addEventListener("click", () => $("truthInput").click());
  $("truthInput").addEventListener("change", (event) => {
    if (event.target.files[0]) verifyAccuracy(event.target.files[0]);
    event.target.value = "";
  });
  $("copyBtn").addEventListener("click", copyTable);
  $("csvBtn").addEventListener("click", () => exportTable("csv"));
  $("xlsxBtn").addEventListener("click", () => exportTable("xlsx"));
  $("batchCsvBtn").addEventListener("click", () => exportBatch("csv"));
  $("batchXlsxBtn").addEventListener("click", () => exportBatch("xlsx"));
  $("toggleProcessed").addEventListener("click", () => {
    const showProcessed = !state.showProcessed;
    state.showProcessed = showProcessed;
    $("previewImg").src = showProcessed ? state.result.preview_url : state.originalUrl;
    $("previewCaption").textContent = showProcessed ? "预处理校正后（送 OCR 的图像）" : "原图";
    $("toggleProcessed").textContent = showProcessed ? "查看原图" : "查看校正图";
    $("uploadCard").scrollIntoView({ behavior: "smooth", block: "start" });
  });

  $("settingsBtn").addEventListener("click", openSettings);
  $("closeSettings").addEventListener("click", closeSettings);
  $("cancelSettings").addEventListener("click", closeSettings);
  $("saveSettings").addEventListener("click", saveSettings);
  $("settingsModal").addEventListener("click", (event) => {
    if (event.target === $("settingsModal")) closeSettings();
  });
}

init();

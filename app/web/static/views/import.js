/* Casebook 视图 · import(首页「导入离线工况」弹窗)

流程:选文件(浏览器 `<input type="file">` 原始字节上传)或填本机绝对路径(JSON)
→ `POST /api/import/preview` 预览解析(不写库) → 核对预览信息 → 「确认导入」
→ `POST /api/import/commit`(上传方式把同一份文件连同 preview_id 再传一次,
服务端重算 sha256 与预览收据比对;预览后文件被改会得到 409) → 刷新工况列表并载入。

读写 state:本模块不直接改 state;载入新工况走 shell 的 `refreshCases` / `loadCase`。
依赖由 import 明说;错误包络 `{ok:false,error:{code,message,details}}` 在本模块内解析,
不把对象直接拼进提示文案。
*/
import { esc, sourceLabel, writeInit } from "../lib/core.js";
import { loadCase, refreshCases } from "./shell.js";

const IMPORT_SEVERITY_TEXT = { ok: "可分析", warning: "有提示", error: "未收敛", empty: "空数据" };

let importPickedFile = null; // 最近一次预览所用的 File 对象(确认导入时原样重传)
let importLastPreview = null; // 最近一次预览返回
let importBusy = false;

function importEl(id) {
  return document.getElementById(id);
}

function setImportNotice(text) {
  const box = importEl("importNotice");
  if (!box) return;
  if (!text) {
    box.classList.add("hidden");
    box.textContent = "";
    return;
  }
  box.textContent = text;
  box.classList.remove("hidden");
}

function setImportMsg(text) {
  const el = importEl("importMsg");
  if (el) el.textContent = text || "";
}

async function parseImportResponse(res) {
  const data = await res.json().catch(() => ({}));
  if (res.ok && data.ok !== false) return data;
  const err = data && typeof data.error === "object" ? data.error : null;
  const base = err ? err.message : data.error || data.message || `请求失败:HTTP ${res.status}`;
  const errs = err && err.details && Array.isArray(err.details.errors) ? err.details.errors : [];
  const extra = errs.length ? `(${errs.slice(0, 3).join(";")}${errs.length > 3 ? "…" : ""})` : "";
  throw new Error(`${base}${extra}`);
}

async function postImportJson(path, body) {
  const res = await fetch(
    path,
    writeInit({
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  );
  return parseImportResponse(res);
}

function importUploadHeaders(extra = {}) {
  return {
    "Content-Type": "application/octet-stream",
    "X-Casebook-Filename": encodeURIComponent(importPickedFile.name),
    ...extra,
  };
}

function renderImportPreview(pv) {
  const box = importEl("importPreview");
  if (!box) return;
  const c = pv.counts || {};
  const conv = pv.convergence || {};
  const sevClass = { ok: "ok", warning: "warn", error: "err", empty: "warn" }[conv.severity] || "idle";
  const sevText = IMPORT_SEVERITY_TEXT[conv.severity] || "待确认";
  const reasons = (conv.reasons || []).map((r) => `<li>${esc(r)}</li>`).join("");
  const warnings = pv.warnings || [];
  const gaps = pv.gaps || [];
  const suggest = pv.suggested_inherit_from || [];
  const kv = (k, v) => `<div class="kv"><span>${k}</span><span>${v}</span></div>`;
  box.innerHTML = `
    <section class="card">
      <h3>${esc(pv.case_name || "未命名工况")}
        <span class="badge idle">${esc(sourceLabel(pv.source_kind))}</span>
        <span class="badge ${sevClass}">${sevText}</span></h3>
      ${kv("流股 / 设备", `${c.streams ?? 0} / ${c.blocks ?? 0}`)}
      ${kv("连接 / 组分", `${c.connections ?? 0} / ${c.components ?? 0}`)}
      ${kv("流股组成行", `${c.stream_components ?? 0}`)}
      ${kv("文件哈希", `<code title="${esc(pv.file_sha256 || "")}">${esc((pv.file_sha256 || "").slice(0, 12))}…</code>`)}
      ${kv("缺失项", `${pv.gaps_count ?? 0} 项`)}
    </section>
    <section class="card">
      <h3>收敛判定</h3>
      <div class="muted">${conv.converged ? "可用于统计对比" : "不建议做定量结论(数据仍可查看与导出)"}</div>
      ${reasons ? `<ul class="import-list">${reasons}</ul>` : ""}
      ${
        warnings.length
          ? `<details class="import-details"><summary>告警 ${warnings.length} 条</summary><ul class="import-list">${warnings
              .slice(0, 30)
              .map((w) => `<li>${esc(w)}</li>`)
              .join("")}</ul></details>`
          : ""
      }
      ${
        gaps.length
          ? `<details class="import-details"><summary>缺失项示例 ${gaps.length} 条</summary><ul class="import-list">${gaps
              .slice(0, 10)
              .map((g) => `<li><code>${esc(JSON.stringify(g))}</code></li>`)
              .join("")}</ul></details>`
          : ""
      }
      ${
        suggest.length
          ? `<div class="pipe-notice warn">库内有拓扑相同的其他来源工况(#${suggest
              .slice(0, 3)
              .map((s) => `${esc(s.case_id)} ${esc(s.source_kind || "")}`)
              .join("、")}),可按需勾选「沿用同名模型 p_v」;不会自动合并其他人工参数。</div>`
          : ""
      }
    </section>`;
  box.classList.remove("hidden");
}

function resetImportPreview() {
  importLastPreview = null;
  const box = importEl("importPreview");
  if (box) {
    box.innerHTML = "";
    box.classList.add("hidden");
  }
  const commitBtn = importEl("importCommitBtn");
  if (commitBtn) commitBtn.classList.add("hidden");
  setImportNotice("");
}

function importPickedPath() {
  const input = importEl("importPath");
  return input ? input.value.trim() : "";
}

export function openImport() {
  const modal = importEl("importModal");
  if (!modal) return;
  importPickedFile = null;
  resetImportPreview();
  setImportMsg("");
  modal.classList.remove("hidden");
  const fileInput = importEl("importFile");
  if (fileInput) fileInput.focus();
}

export function closeImport() {
  const modal = importEl("importModal");
  if (modal) modal.classList.add("hidden");
  importPickedFile = null;
  resetImportPreview();
  setImportMsg("");
}

async function runImportPreview() {
  if (importBusy) return;
  const fileInput = importEl("importFile");
  const file = fileInput && fileInput.files && fileInput.files[0];
  const path = importPickedPath();
  if (!file && !path) {
    setImportNotice("请选择文件,或填写本机文件的绝对路径");
    return;
  }
  importBusy = true;
  resetImportPreview();
  setImportMsg("正在解析…");
  try {
    if (file) {
      importPickedFile = file;
      const res = await fetch(
        "/api/import/preview",
        writeInit({ method: "POST", headers: importUploadHeaders(), body: file }),
      );
      importLastPreview = await parseImportResponse(res);
    } else {
      importPickedFile = null;
      importLastPreview = await postImportJson("/api/import/preview", { path });
    }
    renderImportPreview(importLastPreview);
    const commitBtn = importEl("importCommitBtn");
    if (commitBtn) commitBtn.classList.remove("hidden");
    setImportMsg("预览完成,尚未入库");
  } catch (err) {
    setImportNotice(`预览失败:${err.message}`);
    setImportMsg("");
  } finally {
    importBusy = false;
  }
}

async function runImportCommit() {
  if (importBusy) return;
  if (!importLastPreview || !importLastPreview.preview_id) {
    setImportNotice("请先预览解析,再确认导入");
    return;
  }
  const inheritBox = importEl("importInheritPv");
  const inherit = inheritBox ? inheritBox.checked : true;
  importBusy = true;
  setImportMsg("正在导入…");
  try {
    let result;
    if (importPickedFile) {
      const res = await fetch(
        "/api/import/commit",
        writeInit({
          method: "POST",
          headers: importUploadHeaders({
            "X-Casebook-Preview-Id": importLastPreview.preview_id,
            "X-Casebook-Inherit-Pv": inherit ? "1" : "0",
          }),
          body: importPickedFile,
        }),
      );
      result = await parseImportResponse(res);
    } else {
      result = await postImportJson("/api/import/commit", {
        path: importPickedPath(),
        preview_id: importLastPreview.preview_id,
        inherit_pv: inherit,
      });
    }
    const caseId = result.case_id;
    closeImport();
    await refreshCases(caseId);
    if (caseId) await loadCase(caseId);
  } catch (err) {
    setImportNotice(`导入失败:${err.message}`);
    setImportMsg("");
  } finally {
    importBusy = false;
  }
}

export function initImport() {
  const modal = importEl("importModal");
  const openBtn = importEl("importBtn");
  if (!modal || !openBtn) return;
  openBtn.addEventListener("click", openImport);
  const closeBtn = importEl("importClose");
  if (closeBtn) closeBtn.addEventListener("click", closeImport);
  modal.addEventListener("click", (e) => {
    if (e.target === modal) closeImport();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !modal.classList.contains("hidden")) closeImport();
  });
  const fileInput = importEl("importFile");
  if (fileInput) {
    fileInput.addEventListener("change", () => {
      const pathInput = importEl("importPath");
      if (fileInput.files && fileInput.files[0] && pathInput) pathInput.value = "";
      resetImportPreview();
      setImportMsg("");
    });
  }
  const pathInput = importEl("importPath");
  if (pathInput) {
    pathInput.addEventListener("input", () => {
      if (pathInput.value.trim()) {
        if (fileInput) fileInput.value = "";
        resetImportPreview();
        setImportMsg("");
      }
    });
  }
  const previewBtn = importEl("importPreviewBtn");
  if (previewBtn) previewBtn.addEventListener("click", runImportPreview);
  const commitBtn = importEl("importCommitBtn");
  if (commitBtn) commitBtn.addEventListener("click", runImportCommit);
}
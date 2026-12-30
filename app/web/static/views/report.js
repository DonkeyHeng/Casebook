/* 衡算报告页:勾选设备、渲染章节、保存工段边界、导出 Word。*/

import { api, apiPost } from "../lib/core.js";
import { isCurrentEpoch, state } from "../lib/store.js";
import { inShell, saveFromUrl } from "../download.js";


/* ------------------------------------------------------------ 衡算报告页 */

/* 勾选状态:null = 默认全部设备;Set = 用户显式勾选的子集(允许空集,空集就是不导出任何设备)。
   早先空集合既表示「全部」又表示「清空」,导出的台数和提示对不上;现在用 null/Set 区分。 */
state.report = { data: null, picked: null, filter: "", busy: false,
                 removed: new Set(), caseId: null, revision: "", loaded: false,
                 auto: true, dirty: false };  // removed: 本次人工删掉的工段

export function reportNotice(text, kind = "") {
  const el = document.getElementById("reportNotice");
  if (!el) return;
  if (!text) { el.classList.add("hidden"); el.textContent = ""; return; }
  el.classList.remove("hidden");
  el.classList.toggle("warn", kind === "warn");
  el.textContent = text;
}

export function reportPickedDevices() {
  return state.blocks || [];
}

/* 实际生效的勾选集合:未显式勾选时等于全部设备。 */
function reportEffectivePicked(blocks) {
  if (state.report.picked) return new Set(state.report.picked);
  return new Set((blocks || []).map((b) => b.name));
}

export function reportSelectedCount() {
  const blocks = reportPickedDevices();
  return state.report.picked ? state.report.picked.size : blocks.length;
}

const REPORT_TYPE_LABELS = {
  column: "塔", tower: "塔", radfrac: "塔", pump: "泵", turbine: "涡轮机",
  heat: "换热器", exchanger: "换热器", heater: "加热器",
  compr: "压缩机", compressor: "压缩机", sep: "分离器", separator: "分离器",
  reactor: "反应器", vessel: "容器", valve: "阀门",
};

function reportTypeLabel(type) {
  const raw = String(type || "").trim();
  if (!raw) return "";
  const key = raw.toLowerCase().replace(/[\s_-]+/g, "");
  if (REPORT_TYPE_LABELS[key]) return REPORT_TYPE_LABELS[key];
  if (/column|tower|radfrac/i.test(raw)) return "塔";
  if (/pump/i.test(raw)) return "泵";
  if (/heat|exchanger/i.test(raw)) return "换热器";
  if (/turbine/i.test(raw)) return "涡轮机";
  if (/compr/i.test(raw)) return "压缩机";
  return raw;
}

/* 按家族批量勾/取消:只维护一套「设备名集合」,家族按钮只是快捷方式 */
export function reportToggleFamily(key) {
  const blocks = reportPickedDevices();
  const members = blocks
    .filter((b) => (b.family || "") === key)
    .map((b) => b.name);
  if (!members.length) return;
  const picked = reportEffectivePicked(blocks);
  const allOn = members.every((n) => picked.has(n));
  members.forEach((n) => (allOn ? picked.delete(n) : picked.add(n)));
  state.report.picked = picked;
  renderReportPick();
}

/* 全选是一个三态开关:全部已选 -> 全部取消;部分选中或未选 -> 全部选中。
   未显式勾选(null)时生效集合就是全部设备,因此同样按「全部已选」处理。 */
export function reportTogglePickAll() {
  const blocks = reportPickedDevices();
  if (!blocks.length) return;
  const picked = reportEffectivePicked(blocks);
  const allOn = blocks.every((b) => picked.has(b.name));
  state.report.picked = allOn ? new Set() : new Set(blocks.map((b) => b.name));
  renderReportPick();
}

function renderReportPickHint() {
  const hint = document.getElementById("reportPickHint");
  if (!hint) return;
  const blocks = reportPickedDevices();
  if (!blocks.length) { hint.textContent = "当前工况没有设备"; return; }
  const picked = state.report.picked;
  if (!picked) {
    hint.textContent = `默认:全部 ${blocks.length} 台设备(逐设备表导出全部)`;
  } else if (!picked.size) {
    hint.textContent = "未勾选任何设备(逐设备表不会输出;点「全选」重新勾选全部设备)";
  } else if (picked.size === blocks.length) {
    hint.textContent = `已勾选全部 ${blocks.length} 台设备`;
  } else {
    hint.textContent = `已勾选 ${picked.size} 台(逐设备表仅出这些)`;
  }
}

/* 「全选」按钮跟随实际勾选状态:全部选中高亮,部分选中 aria-pressed=mixed。
   逐设备复选框变化不重建列表,但这里必须同步按钮,否则三态停留在旧值。 */
function syncReportPickAll(effective) {
  const allBtn = document.getElementById("reportPickAll");
  if (!allBtn) return;
  const blocks = reportPickedDevices();
  const picked = effective || reportEffectivePicked(blocks);
  const onCount = blocks.filter((b) => picked.has(b.name)).length;
  const allOn = blocks.length > 0 && onCount === blocks.length;
  allBtn.classList.toggle("primary", allOn);
  allBtn.setAttribute("aria-pressed", allOn ? "true" : onCount > 0 ? "mixed" : "false");
  allBtn.disabled = !blocks.length;
  allBtn.title = !blocks.length ? "当前工况没有设备"
    : allOn ? "取消勾选全部设备" : "勾选当前工况的全部设备";
}

function renderReportFamilies() {
  const famBox = document.getElementById("reportFamilies");
  if (!famBox) return;
  const blocks = reportPickedDevices();
  const picked = state.report.picked;
  famBox.innerHTML = "";
  (state.families || []).forEach((fam) => {
    const members = blocks.filter((b) => (b.family || "") === fam.key);
    if (!members.length) return;
    const effective = reportEffectivePicked(blocks);
    const on = members.filter((b) => effective.has(b.name)).length;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn" + (on === members.length ? " primary" : "");
    btn.dataset.family = fam.key;
    btn.setAttribute("aria-pressed", on === members.length ? "true" : "false");
    btn.textContent = `${fam.label} ${on}/${members.length}`;
    btn.title = on === members.length ? "再点一次取消这一族的勾选" : "勾选这一族的全部设备";
    btn.addEventListener("click", () => reportToggleFamily(fam.key));
    famBox.appendChild(btn);
  });
  return picked;
}

export function renderReportPick() {
  const famBox = document.getElementById("reportFamilies");
  const listBox = document.getElementById("reportBlocks");
  if (!famBox || !listBox) return;
  const active = document.activeElement;
  const focusFam = active && active.dataset ? active.dataset.family : null;
  const focusPick = active && active.dataset ? active.dataset.pickName : null;

  const blocks = reportPickedDevices();
  const names = new Set(blocks.map((b) => b.name));
  if (state.report.picked) {
    state.report.picked = new Set([...state.report.picked].filter((n) => names.has(n)));
  }
  const effective = reportEffectivePicked(blocks);

  renderReportFamilies();

  const keyword = (state.report.filter || "").trim().toLowerCase();
  const shown = blocks.filter((b) => !keyword
    || String(b.name).toLowerCase().includes(keyword)
    || String(b.type || "").toLowerCase().includes(keyword)
    || reportTypeLabel(b.type).toLowerCase().includes(keyword));

  listBox.innerHTML = "";
  shown.forEach((b) => {
    const label = document.createElement("label");
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = effective.has(b.name);
    box.dataset.pickName = b.name;
    box.addEventListener("change", () => {
      // 从「默认全部」切到显式集合时先把全部设备物化,否则取消勾选会被误当成「默认全部」
      const next = reportEffectivePicked(reportPickedDevices());
      if (box.checked) next.add(b.name);
      else next.delete(b.name);
      state.report.picked = next;
      // 只更新家族计数、提示与全选按钮,不重建列表:当前复选框保持焦点
      renderReportFamilies();
      renderReportPickHint();
      syncReportPickAll(next);
    });
    const name = document.createElement("span");
    name.textContent = b.name;
    const ty = document.createElement("span");
    ty.className = "ty";
    ty.textContent = reportTypeLabel(b.type);
    if (b.type) ty.title = `设备类型:${b.type}`;
    label.appendChild(box);
    label.appendChild(name);
    label.appendChild(ty);
    listBox.appendChild(label);
  });
  if (!shown.length) {
    const empty = document.createElement("div");
    empty.className = "muted";
    empty.textContent = blocks.length ? "无匹配设备" : "当前工况没有设备";
    listBox.appendChild(empty);
  }

  renderReportPickHint();

  syncReportPickAll(effective);

  // 整块重建后把焦点还回原按钮/复选框
  if (focusFam) {
    const btn = (famBox.children || []).find((c) => c.dataset && c.dataset.family === focusFam);
    if (btn && typeof btn.focus === "function") btn.focus();
  }
  if (focusPick) {
    (listBox.children || []).forEach((label) => {
      const input = label.children && label.children[0];
      if (input && input.dataset && input.dataset.pickName === focusPick
          && typeof input.focus === "function") input.focus();
    });
  }
}

/* 界面上的 textarea 是边界流股的唯一真相:手改过的内容原样提交 */
export function reportCollectSections() {
  const parts = {};
  document.querySelectorAll("#reportSections .report-section").forEach((row) => {
    const key = row.dataset.key;
    if (!key) return;
    const label = row.querySelector(".report-label");
    const inBox = row.querySelector(".report-in");
    const outBox = row.querySelector(".report-out");
    parts[key] = {
      label: label ? label.value.trim() : "",
      in: inBox ? inBox.value.trim() : "",
      out: outBox ? outBox.value.trim() : "",
    };
  });
  return { parts, deleted: [...state.report.removed] };
}

function reportSectionHintText() {
  const draft = state.report.auto !== false;
  let text = draft ? "草稿 · 当前为自动草稿(未人工确认)" : "已确认 · 已载入人工确认的工段划分";
  if (state.report.dirty) text += " · 有未保存修改";
  return text;
}

function reportUpdateSectionHint() {
  const hint = document.getElementById("reportSectionHint");
  if (!hint) return;
  hint.textContent = reportSectionHintText();
  hint.classList.toggle("is-draft", state.report.auto !== false);
  hint.classList.toggle("is-dirty", !!state.report.dirty);
}

export function reportRenderSections(payload) {
  const box = document.getElementById("reportSections");
  const hint = document.getElementById("reportSectionHint");
  if (!box) return;
  const parts = (payload && payload.merged) || {};
  const keys = Object.keys(parts);
  if (payload && payload.deleted && payload.deleted.length) {
    reportNotice(`已删除工段:${payload.deleted.join("、")}(已写入本机配置)`);
  }
  if (typeof (payload && payload.auto) === "boolean") state.report.auto = payload.auto;

  // 重绘前记住焦点(工段标题/进界/出界),保存后整块重建不丢正在编辑的位置
  const active = document.activeElement && document.activeElement.closest
    ? document.activeElement.closest("#reportSections .report-section") : null;
  const focusKey = active ? active.dataset.key : null;
  const focused = document.activeElement;
  const focusCls = focused && focused.className
    ? String(focused.className).split(/\s+/)
      .find((c) => c === "report-label" || c === "report-in" || c === "report-out") : null;

  box.innerHTML = "";
  if (!keys.length) {
    const empty = document.createElement("div");
    empty.className = "report-empty-warn";
    empty.setAttribute("role", "status");
    empty.textContent = "未生成任何工段:设备位号缺段号。请先核对设备命名。";
    box.appendChild(empty);
    if (hint) {
      // 下方空态已经给出原因与处理办法;这里只保留状态,避免同一句话出现两次。
      hint.textContent = state.report.auto !== false ? "草稿 · 未生成任何工段" : "已确认 · 未生成任何工段";
      hint.classList.toggle("is-draft", state.report.auto !== false);
      hint.classList.remove("is-dirty");
    }
    return;
  }

  const markDirty = () => {
    if (state.report.dirty) return;
    state.report.dirty = true;
    reportUpdateSectionHint();
  };

  keys.forEach((key) => {
    const info = parts[key] || {};
    const row = document.createElement("div");
    row.className = "report-section";
    row.dataset.key = key;

    const head = document.createElement("div");
    head.className = "report-section-head";
    const input = document.createElement("input");
    input.className = "report-label";
    input.value = info.label || key;
    input.title = "工段标题:用于报告小节标题";
    input.setAttribute("aria-label", `工段 ${key} 的标题`);
    input.addEventListener("input", markDirty);
    const chip = document.createElement("span");
    chip.className = "report-chip";
    chip.textContent = `${(info.in || []).length} 进 / ${(info.out || []).length} 出`;
    head.appendChild(input);
    head.appendChild(chip);

    const del = document.createElement("button");
    del.type = "button";
    del.className = "report-del";
    del.textContent = "删除此工段";
    del.title = "移除本工段;保存后不再由草稿恢复";
    del.setAttribute("aria-label", `删除工段 ${info.label || key}`);
    del.addEventListener("click", () => {
      state.report.removed.add(key);
      state.report.dirty = true;
      row.remove();
      const left = box.querySelectorAll(".report-section").length;
      reportNotice(left
        ? `已删除工段「${key}」,剩余 ${left} 个;请点「保存工段边界」。`
        : "工段已全部删除:保存后仅出全流程表;「重置为草稿」可恢复。");
      if (hint) hint.textContent = `已删除 ${state.report.removed.size} 个工段(未保存)`;
    });
    head.appendChild(del);

    const fields = document.createElement("div");
    fields.className = "report-fields";
    [["in", "进界流股(逗号 / 空格分隔)"], ["out", "出界流股(逗号 / 空格分隔)"]].forEach(([field, text]) => {
      const label = document.createElement("label");
      label.textContent = text;
      const area = document.createElement("textarea");
      area.className = field === "in" ? "report-in" : "report-out";
      area.value = (info[field] || []).join(", ");
      area.spellcheck = false;
      area.setAttribute("aria-label", `工段 ${info.label || key} 的${field === "in" ? "进界" : "出界"}流股`);
      area.addEventListener("input", markDirty);
      label.appendChild(area);
      fields.appendChild(label);
    });

    row.appendChild(head);
    row.appendChild(fields);
    box.appendChild(row);
  });
  reportUpdateSectionHint();

  if (focusKey && focusCls) {
    const row = (box.children || []).find((c) => c.dataset && c.dataset.key === focusKey);
    const target = row && typeof row.querySelector === "function"
      ? row.querySelector(`.${focusCls}`) : null;
    if (target && typeof target.focus === "function") target.focus();
  }
}

async function loadReportSections(caseId, epoch) {
  try {
    const payload = await api(`/api/cases/${caseId}/sections`);
    if (!isCurrentEpoch(epoch) || !state.current || state.current.id !== caseId) return false;
    state.report.data = payload;
    state.report.caseId = caseId;
    state.report.revision = payload.revision || "";
    state.report.loaded = true;
    state.report.dirty = false;
    state.report.removed = new Set();
    reportRenderSections(payload);
    if (payload.error) reportNotice(payload.error, "warn");
    return true;
  } catch (err) {
    if (!isCurrentEpoch(epoch) || !state.current || state.current.id !== caseId) return false;
    state.report.loaded = false;
    reportNotice(`无法读取工段边界:${err.message}`, "warn");
    return false;
  }
}

export async function renderReport() {
  const c = state.current;
  const epoch = state.epoch;
  reportNotice("");
  // 换工况/重新进入报告页:勾选、删改与修订号全部按当前工况重来
  state.report.picked = null;
  state.report.removed = new Set();
  state.report.filter = "";
  state.report.dirty = false;
  const filter = document.getElementById("reportFilter");
  if (filter) filter.value = "";
  if (!c) {
    state.report.caseId = null;
    state.report.loaded = false;
    state.report.revision = "";
    state.report.data = null;
    renderReportPick();
    reportRenderSections({ merged: {}, auto: true });
    const hint = document.getElementById("reportSectionHint");
    if (hint) hint.textContent = "无工况:请先在左上读取工况,或载入示例。";
    reportNotice("无工况:请先在左上读取工况,或载入示例。", "warn");
    return;
  }
  const caseId = c.id;
  state.report.caseId = caseId;
  state.report.loaded = false;
  state.report.revision = "";
  state.report.data = null;
  renderReportPick();
  const loadingHint = document.getElementById("reportSectionHint");
  if (loadingHint) loadingHint.textContent = `正在载入工况 #${caseId} 的工段边界…`;
  await loadReportSections(caseId, epoch);
}

export async function saveReportSections() {
  const c = state.current;
  const epoch = state.epoch;
  if (!c) { reportNotice("无工况", "warn"); return; }
  if (state.report.busy) return;
  const caseId = c.id;
  if (state.report.caseId !== caseId || !state.report.loaded) {
    reportNotice("工段边界尚未载入完成,暂不能保存。", "warn");
    return;
  }
  const btn = document.getElementById("reportSave");
  if (btn) btn.disabled = true;
  state.report.busy = true;
  const revision = state.report.revision;
  try {
    const body = { ...reportCollectSections(), revision };
    const payload = await apiPost(`/api/cases/${caseId}/sections`, body);
    if (!isCurrentEpoch(epoch) || !state.current || state.current.id !== caseId) return;
    if (!payload.ok) {
      reportNotice(`未保存:${(payload.errors || []).join(";")}`, "warn");
      return;
    }
    const fresh = await api(`/api/cases/${caseId}/sections`);
    if (!isCurrentEpoch(epoch) || !state.current || state.current.id !== caseId) return;
    state.report.data = fresh;
    state.report.revision = fresh.revision || "";
    state.report.loaded = true;
    state.report.removed = new Set();
    state.report.dirty = false;
    reportRenderSections(fresh);
    reportNotice(`已保存工段边界(工况 #${caseId})`);
  } catch (err) {
    if (!isCurrentEpoch(epoch) || !state.current || state.current.id !== caseId) return;
    if (err && err.status === 409) {
      reportNotice("工段边界已在别处更新,已重新载入最新版本;未保存的修改已丢弃,请核对后重新编辑并保存。", "warn");
      await loadReportSections(caseId, epoch);
    } else {
      reportNotice(`未保存:${err.message}`, "warn");
    }
  } finally {
    state.report.busy = false;
    if (btn) btn.disabled = false;
  }
}

/* kind: mass 物料册 / energy 能量册。两个按钮共用这一个下载函数 */
export async function downloadReport(kind) {
  const c = state.current;
  if (!c) { reportNotice("无工况", "warn"); return; }
  const picked = state.report.picked;
  const query = new URLSearchParams({ kind });
  let scope;
  if (!picked) {
    scope = `全部 ${(state.blocks || []).length} 台设备`;
  } else if (!picked.size) {
    reportNotice("未勾选任何设备:请先勾选至少一台设备,或点「全选」重新勾选全部。", "warn");
    return;
  } else {
    query.set("blocks", [...picked].join(","));
    scope = `已勾选的 ${picked.size} 台设备`;
  }
  const url = `/api/cases/${c.id}/balance-report.docx?${query}`;
  const label = kind === "energy" ? "能量衡算册" : "物料衡算册";
  if (inShell()) {
    // 桌面壳没有下载栏:主进程存进 data/exports/ 并打开文件夹
    reportNotice(`正在生成${label}(${scope})…`);
    let result;
    try {
      result = await saveFromUrl(url);
    } catch (err) {
      result = { ok: false, error: err.message };
    }
    if (!result || result.ok === false) {
      reportNotice(`导出失败:${(result && result.error) || "未知原因"}`, "warn");
    } else {
      reportNotice(`${label}已生成(${scope}),已保存到 ${result.path || "data/exports/"}。`);
    }
    return;
  }
  // 浏览器:直接用地址栏下载,文件名走 Content-Disposition,和「导出 Excel」一致
  window.location.href = url;
  reportNotice(`正在生成${label}(${scope}),请留意浏览器下载栏。`);
}

export function bindReportPage() {
  const save = document.getElementById("reportSave");
  if (save) save.addEventListener("click", () => saveReportSections());

  const inheritBtn = document.getElementById("reportInherit");
  if (inheritBtn) {
    inheritBtn.addEventListener("click", async () => {
      const c = state.current;
      if (!c) {
        reportNotice("无工况", "warn");
        return;
      }
      if (state.report.busy) return;
      const epoch = state.epoch;
      const caseId = c.id;
      inheritBtn.disabled = true;
      state.report.busy = true;
      try {
        const payload = await apiPost(`/api/cases/${caseId}/sections/inherit`, null);
        if (!isCurrentEpoch(epoch) || !state.current || state.current.id !== caseId) return;
        const fresh = await api(`/api/cases/${caseId}/sections`);
        if (!isCurrentEpoch(epoch) || !state.current || state.current.id !== caseId) return;
        state.report.data = fresh;
        state.report.caseId = caseId;
        state.report.revision = fresh.revision || "";
        state.report.loaded = true;
        state.report.dirty = false;
        state.report.removed = new Set();
        reportRenderSections(fresh);
        const how = payload.match ? "(同模型旧版本)" : "";
        reportNotice(
          `已沿用工况 #${payload.from_case}${how} 的 ${(payload.zones || []).length} 个工段;请核对后保存`
        );
      } catch (err) {
        if (!isCurrentEpoch(epoch) || !state.current || state.current.id !== caseId) return;
        reportNotice(`沿用失败:${err.message}`, "warn");
      } finally {
        state.report.busy = false;
        inheritBtn.disabled = false;
      }
    });
  }

  const reset = document.getElementById("reportReset");
  if (reset) {
    reset.addEventListener("click", () => {
      if (state.report.busy) return;
      const payload = state.report.data || { merged: {}, auto: true };
      state.report.removed = new Set();
      state.report.auto = true;
      state.report.dirty = true;
      reportRenderSections({ merged: payload.draft || {}, auto: true });
      reportNotice("已恢复为自动草稿(删除的工段已还原),未保存");
    });
  }

  const exportMenu = document.getElementById("reportExportMenu");
  const dlMass = document.getElementById("reportDownloadMass");
  if (dlMass) dlMass.addEventListener("click", () => {
    if (exportMenu) exportMenu.open = false;
    downloadReport("mass");
  });
  const dlEnergy = document.getElementById("reportDownloadEnergy");
  if (dlEnergy) dlEnergy.addEventListener("click", () => {
    if (exportMenu) exportMenu.open = false;
    downloadReport("energy");
  });
  if (exportMenu) {
    document.addEventListener("click", (e) => {
      if (exportMenu.open && !exportMenu.contains(e.target)) exportMenu.open = false;
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && exportMenu.open) {
        exportMenu.open = false;
        const summary = exportMenu.querySelector("summary");
        if (summary) summary.focus();
      }
    });
  }

  const filter = document.getElementById("reportFilter");
  if (filter) {
    filter.addEventListener("input", () => {
      state.report.filter = filter.value;
      renderReportPick();
    });
  }

  const all = document.getElementById("reportPickAll");
  if (all) {
    all.addEventListener("click", () => reportTogglePickAll());
  }
}

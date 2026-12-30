/* 管道页主面板:参数条绑定、表格渲染、状态提示、跳转定位与页签入口(常量/单元格/弹窗子模块见 pipe-base / pipe-cells / pipe-modal)。 */

import { PIPE_CODE_TEXT, PIPE_COLUMNS, PIPE_DEBOUNCE_MS, PIPE_DEFAULT_PARAMS, PIPE_MATERIAL_FALLBACK, PIPE_PARAM_FIELDS, pipeFetch, pipeQuery, pipeState } from "./pipe-base.js";
import { pipeCellHtml, pipeColLabel, pipeFindingMap, pipeOptionsDrift, pipeStreamIndex, pipeVisibleRows } from "./pipe-cells.js";
import { addPipeClassRow, closePipeClass, collectPipeClass, gradeOptionsHtml, openPipeClass, pipeClassAutoOpened, showPipeClassError } from "./pipe-modal.js";
import { api, esc, fmt } from "../lib/core.js";
import { isCurrentEpoch, state } from "../lib/store.js";
import { goToStandards } from "./standards.js";
import { saveFromUrl } from "../download.js";

/* 切工况时由 shell.loadCase 调用:停掉上一条工况还没完成的读参数/重算/保存。 */
export function cancelPipeWork() {
  clearTimeout(pipeState.timer);
  pipeState.timer = null;
  if (pipeState.abort) { pipeState.abort.abort(); pipeState.abort = null; }
  pipeState.seq += 1;
  pipeState.loadSeq += 1;
  pipeState.saveSeq += 1;
  pipeState.settingsLoading = false;
  pipeState.settingsCaseId = null;
  pipeState.caseId = null;
  pipeState.data = null;
  pipeState.lastQuery = null;
  pipeState.drift = null;
  pipeState.status = "idle";
  pipeState.error = "";
}

function readPipeParamsFromDom() {
  const params = pipeState.params;
  const bad = [];
  PIPE_PARAM_FIELDS.forEach(({ id, key, min, int, optional }) => {
    const el = document.getElementById(id);
    if (!el) return;
    const raw = el.value.trim();
    if (raw === "") {
      if (optional) {
        params[key] = null;
        el.classList.remove("invalid");
        return;
      }
      params[key] = PIPE_DEFAULT_PARAMS[key];
      el.value = String(PIPE_DEFAULT_PARAMS[key]);
      el.classList.remove("invalid");
      return;
    }
    let v = Number(raw);
    if (int) v = Math.round(v);
    const invalid = !Number.isFinite(v) || v < min;
    el.classList.toggle("invalid", invalid);
    if (invalid) { bad.push(key); return; }
    params[key] = v;
  });
  const mat = document.getElementById("ppMaterial");
  if (mat && mat.value) params.material = mat.value;
  const ptype = document.getElementById("ppPipeType");
  if (ptype) params.pipe_type = ptype.value === "welded" ? "welded" : "auto";
  const wf = document.getElementById("ppWeldFactor");
  if (wf) {
    const raw = wf.value.trim();
    params.weld_joint_factor = raw === "" ? null : Number(raw);
  }
  const tm = document.getElementById("ppTestMedium");
  if (tm) {
    const v = tm.value;
    params.test_medium = v === "pneumatic" || v === "hydraulic" ? v : "auto";
  }
  const ok = document.getElementById("ppPneumaticOk");
  if (ok) params.pneumatic_ok = Boolean(ok.checked);
  const corr = document.getElementById("ppPneumaticCorr");
  if (corr) params.pneumatic_corr = Boolean(corr.checked);
  return bad;
}

function applyPipeParamsToDom() {
  PIPE_PARAM_FIELDS.forEach(({ id, key }) => {
    const el = document.getElementById(id);
    if (!el) return;
    const v = pipeState.params[key];
    el.value = v === null || v === undefined ? "" : String(v);
    el.classList.remove("invalid");
  });
  const mat = document.getElementById("ppMaterial");
  if (mat) mat.value = pipeState.params.material;
  const ptype = document.getElementById("ppPipeType");
  if (ptype) ptype.value = pipeState.params.pipe_type || "auto";
  const wf = document.getElementById("ppWeldFactor");
  if (wf) {
    const v = pipeState.params.weld_joint_factor;
    wf.value = v === null || v === undefined ? "" : String(v);
  }
  const tm = document.getElementById("ppTestMedium");
  if (tm) tm.value = pipeState.params.test_medium || "auto";
  const ok = document.getElementById("ppPneumaticOk");
  if (ok) ok.checked = Boolean(pipeState.params.pneumatic_ok);
  const corr = document.getElementById("ppPneumaticCorr");
  if (corr) corr.checked = Boolean(pipeState.params.pneumatic_corr);
  const unit = document.getElementById("ppUnit");
  if (unit) unit.value = pipeState.view.unit;
}

function fillPipeSelects(tables) {
  const mat = document.getElementById("ppMaterial");
  if (mat) {
    const stress = (tables && tables.stress) || {};
    const groups = stress.groups || [];
    const grades = stress.grades || [];
    const showAll = !!document.getElementById("ppAllGrades")?.checked;
    if (groups.length) {
      mat.innerHTML = gradeOptionsHtml(grades, null, groups, {
        current: pipeState.params.material,
        showAll,
      });
      if (pipeState.params.material) mat.value = pipeState.params.material;
    } else {
      const list = grades.length ? grades : PIPE_MATERIAL_FALLBACK;
      const suffix = grades.length ? "" : "(候选,未核对)";
      mat.innerHTML = list.map((g) => `<option value="${esc(g)}">${esc(g)}${suffix}</option>`).join("");
      if (list.includes(pipeState.params.material)) mat.value = pipeState.params.material;
    }
  }
  // 管道等级表只是**可选的覆盖**:没配就全部按上面选的默认材质,不要让人以为漏了什么
  const hint = document.getElementById("pipeClassHint");
  if (hint) {
    const pc = (tables && tables.piping_class) || {};
    hint.textContent = pc.configured
      ? `等级表 ${pc.rule_count} 条`
      : "等级表:未配置(全部按默认管材)";
  }
}

export function initPipePanel() {
  applyPipeParamsToDom();
  fillPipeSelects(null);
  bindPipeEvents();
}

function bindPipeEvents() {
  const form = document.getElementById("pipeParams");
  if (!form || form.dataset.bound === "1") return;
  form.dataset.bound = "1";

  form.addEventListener("submit", (e) => {
    e.preventDefault();                 // 回车不该刷新页面
    onPipeParamInput({ type: "submit" });
  });
  PIPE_PARAM_FIELDS.forEach(({ id }) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.addEventListener("input", onPipeParamInput);
    el.addEventListener("change", onPipeParamInput);
  });
  const mat = document.getElementById("ppMaterial");
  if (mat) mat.addEventListener("change", onPipeParamInput);
  ["ppPipeType", "ppWeldFactor"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("change", onPipeParamInput);
  });
  const allGrades = document.getElementById("ppAllGrades");
  if (allGrades) allGrades.addEventListener("change", () => fillPipeSelects(pipeState.tables));

  const unit = document.getElementById("ppUnit");
  if (unit) unit.addEventListener("change", (e) => {
    pipeState.view.unit = e.target.value;   // 只换显示,不重算
    drawPipeTable();
  });
  const showCalc = document.getElementById("ppShowCalc");
  if (showCalc) showCalc.addEventListener("change", (e) => {
    pipeState.view.showCalc = e.target.checked;
    drawPipeTable();
  });
  const onlyBad = document.getElementById("ppOnlyBad");
  if (onlyBad) onlyBad.addEventListener("change", (e) => {
    pipeState.view.onlyBad = e.target.checked;
    drawPipeTable();
  });
  const filter = document.getElementById("ppFilter");
  if (filter) filter.addEventListener("input", (e) => {
    pipeState.view.filter = e.target.value; // 纯前端筛选,不请求
    drawPipeTable();
  });

  const reset = document.getElementById("pipeReset");
  if (reset) reset.addEventListener("click", () => {
    pipeState.params = { ...PIPE_DEFAULT_PARAMS };
    applyPipeParamsToDom();
    savePipeParamsWithPreview();
  });
  const recalc = document.getElementById("pipeRecalc");
  if (recalc) recalc.addEventListener("click", () => {
    if (!readPipeParamsFromDom().length) runPipeCalc({ force: true });
  });

  // 导出:这张表单独出 Word(.docx)/ 整份 AI 包
  const expDoc = document.getElementById("pipeExportDocx");
  if (expDoc) expDoc.addEventListener("click", async () => {
    const c = state.current;
    if (!c) return;
    const url = `/api/cases/${c.id}/pipes.docx`;
    if (await saveFromUrl(url)) return;   // 桌面壳:主进程落盘
    window.location.href = url;
  });
  const expAi = document.getElementById("pipeExportAi");
  if (expAi) expAi.addEventListener("click", async () => {
    const c = state.current;
    if (!c) return;
    const url = `/api/cases/${c.id}/export.ai.zip`;
    if (await saveFromUrl(url)) return;
    window.location.href = url;
  });

  // ---- 管道等级表(可选覆盖) ----
  const open = document.getElementById("pipeClassOpen");
  if (open) open.addEventListener("click", openPipeClass);
  const close = document.getElementById("pipeClassClose");
  if (close) close.addEventListener("click", closePipeClass);
  const cancel = document.getElementById("pipeClassCancel");
  if (cancel) cancel.addEventListener("click", closePipeClass);
  const add = document.getElementById("pipeClassAdd");
  if (add) add.addEventListener("click", () => addPipeClassRow({}));
  const save = document.getElementById("pipeClassSave");
  if (save) save.addEventListener("click", savePipeClass);
  const clear = document.getElementById("pipeClassClear");
  if (clear) clear.addEventListener("click", clearPipeClass);

  // ---- 导出计算书:直接给 docs/ 里那本 Word 说明书 ----
  const calcDoc = document.getElementById("pipeCalcDoc");
  if (calcDoc) calcDoc.addEventListener("click", async () => {
    const url = "/api/manuals/pipe.docx";
    if (await saveFromUrl(url)) return;   // 桌面壳:主进程落盘
    window.location.href = url;
  });

  // ---- 标准表:已统一到首页「标准表」模块,这里不再有导入入口。
  // 表变了(在首页导入完)让本页清缓存重算;缺表时只提示去首页,不在这里另开一套导入。
  window.addEventListener("casebook:pipe-standards-changed", () => {
    pipeState.tables = null;
    pipeState.data = null;
    pipeState.status = "idle";
    loadPipeTableStatus().then(() => {
      if (state.current) runPipeCalc({ force: true });
      else renderPipes();
    });
  });
}

async function savePipeClass() {
  const payload = collectPipeClass();
  const res = await fetch("/api/piping-classes", {
    method: "POST",
    headers: { "X-Casebook-Client": "1", "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok || !body.ok) {
    showPipeClassError("保存失败:" + ((body.errors || []).join(";") || `HTTP ${res.status}`));
    return;
  }
  closePipeClass();
  pipeState.tables = null;         // 状态变了,重新拉一次
  if (state.current) loadPipeTableStatus().then(() => runPipeCalc({ force: true }));
}

async function clearPipeClass() {
  const res = await fetch("/api/piping-classes", { method: "DELETE", headers: { "X-Casebook-Client": "1" } });
  const body = await res.json().catch(() => ({}));
  if (!res.ok || !body.ok) {
    showPipeClassError("清除失败:" + ((body.errors || []).join(";") || `HTTP ${res.status}`));
    return;
  }
  closePipeClass();
  pipeState.tables = null;
  if (state.current) loadPipeTableStatus().then(() => runPipeCalc({ force: true }));
}

function onPipeParamInput(evt) {
  // 参数还在按当前工况回填时,不接受输入(否则用户刚改的值会被回填覆盖)
  if (pipeState.settingsLoading) return;
  const bad = readPipeParamsFromDom();
  if (bad.length) {
    pipeState.status = "invalid";
    pipeState.error = "参数错误(标红单元格):修正后自动重算。";
    renderPipeNotice();
    return;
  }
  clearTimeout(pipeState.timer);
  const immediate = evt && (evt.type === "change" || evt.type === "submit");
  if (immediate) {
    savePipeParamsWithPreview();
    return;
  }
  pipeState.timer = setTimeout(() => runPipeCalc({ force: true }), PIPE_DEBOUNCE_MS);
}

async function savePipeParamsWithPreview() {
  const c = state.current;
  if (!c || pipeState.settingsLoading) return;
  const epoch = state.epoch;
  const caseId = c.id;
  const token = ++pipeState.saveSeq;
  const stillCurrent = () => token === pipeState.saveSeq
    && isCurrentEpoch(epoch)
    && !!state.current && state.current.id === caseId;
  const body = {
    options: {
      velocity: {
        liquid: pipeState.params.liquid,
        gas: pipeState.params.gas,
        two: pipeState.params.two,
        pump_inlet: pipeState.params.pump_inlet,
      },
      pressure_factor: pipeState.params.factor,
      pressure_add_mpa: 0.15,
      pressure_floor_mpa: pipeState.params.floor,
      max_dn: pipeState.params.max_dn,
      material: pipeState.params.material,
      pipe_type: pipeState.params.pipe_type || "auto",
      weld_joint_factor: pipeState.params.weld_joint_factor,
      static_head_m: pipeState.params.static_head || 0,
      design_pressure_override_mpa: pipeState.params.design_pressure,
    },
  };
  try {
    const res = await fetch(`/api/cases/${caseId}/pipe-settings`, {
      method: "POST",
      headers: { "X-Casebook-Client": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ ...body, dry_run: true }),
    });
    const preview = await res.json().catch(() => ({}));
    // 切走工况后,预演结果/确认框都不再作数
    if (!stillCurrent()) return;
    if (!res.ok) {
      pipeState.error = preview.error || `参数预演失败:HTTP ${res.status}`;
      pipeState.status = "invalid";
      renderPipeNotice();
      return;
    }
    const impact = preview.impact || {};
    const freeze = preview.freeze || {};
    let text = `影响泵:${impact.pumps_changed || 0} / ${impact.pumps_total || 0} 台`;
    if (impact.max_delta_head_m) text += `;设计扬程最大变化 ${impact.max_delta_head_m} m`;
    if (freeze.count) text += `\n${freeze.count} 条管段为人工选 DN,不随参数变更`;
    text += "\n\n保存参数并重算?";
    if (!window.confirm(text)) {
      if (!stillCurrent()) return;
      await restorePipeParams(caseId);
      return;
    }
    // 确认框是同步的,但保险起见再核一次:旧工况的参数不能写进新工况
    if (!stillCurrent()) return;
    const save = await fetch(`/api/cases/${caseId}/pipe-settings`, {
      method: "POST",
      headers: { "X-Casebook-Client": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ ...body, dry_run: false }),
    });
    const saved = await save.json().catch(() => ({}));
    if (!stillCurrent()) return;
    if (!save.ok) {
      pipeState.error = saved.error || `保存参数失败:HTTP ${save.status}`;
      pipeState.status = "invalid";
      renderPipeNotice();
      return;
    }
    pipeState.savedParams = { ...pipeState.params };
    runPipeCalc({ force: true });
  } catch (err) {
    if (!stillCurrent()) return;
    pipeState.error = `保存参数失败:${err.message}`;
    pipeState.status = "invalid";
    renderPipeNotice();
  }
}

async function loadPipeSettings(caseId, epoch = state.epoch, token = pipeState.loadSeq) {
  let loaded;
  try {
    const got = await api(`/api/cases/${caseId}/pipe-settings`);
    const opt = (got && got.options) || {};
    const v = opt.velocity || {};
    loaded = {
      liquid: Number.isFinite(v.liquid) ? v.liquid : PIPE_DEFAULT_PARAMS.liquid,
      gas: Number.isFinite(v.gas) ? v.gas : PIPE_DEFAULT_PARAMS.gas,
      two: Number.isFinite(v.two) ? v.two : PIPE_DEFAULT_PARAMS.two,
      pump_inlet: Number.isFinite(v.pump_inlet) ? v.pump_inlet : PIPE_DEFAULT_PARAMS.pump_inlet,
      factor: Number.isFinite(opt.pressure_factor) ? opt.pressure_factor : PIPE_DEFAULT_PARAMS.factor,
      floor: Number.isFinite(opt.pressure_floor_mpa)
        ? opt.pressure_floor_mpa : PIPE_DEFAULT_PARAMS.floor,
      // 最大管径不再开放:固定按内置 DN1000(仅超出上限时给提示,不截断选档)。
      // 旧存档可能存有 600:统一按默认覆盖,避免旧工况产生大量超限提示。
      max_dn: PIPE_DEFAULT_PARAMS.max_dn,
      material: opt.material || PIPE_DEFAULT_PARAMS.material,
      pipe_type: opt.pipe_type === "welded" ? "welded" : "auto",
      weld_joint_factor: Number.isFinite(opt.weld_joint_factor)
        ? opt.weld_joint_factor : null,
      static_head: Number.isFinite(opt.static_head_m) ? opt.static_head_m : 0,
      design_pressure: Number.isFinite(opt.design_pressure_override_mpa)
        ? opt.design_pressure_override_mpa : null,
      test_medium: ["hydraulic", "pneumatic"].includes(opt.test_medium)
        ? opt.test_medium : "auto",
      test_temp: Number.isFinite(opt.test_temp_c) ? opt.test_temp_c : PIPE_DEFAULT_PARAMS.test_temp,
      pneumatic_ok: opt.pneumatic_ok === true,
      pneumatic_corr: opt.pneumatic_temp_correction === true,
      test_pressure: Number.isFinite(opt.test_pressure_override_mpa)
        ? opt.test_pressure_override_mpa : null,
    };
  } catch (err) {
    loaded = { ...PIPE_DEFAULT_PARAMS };
  }
  // 响应回来时工况/代际已经变了:整份丢弃,不覆盖当前参数
  if (token !== pipeState.loadSeq || !isCurrentEpoch(epoch)
      || !state.current || state.current.id !== caseId) return false;
  pipeState.params = loaded;
  pipeState.savedParams = { ...loaded };
  applyPipeParamsToDom();
  return true;
}

async function restorePipeParams(caseId) {
  const epoch = state.epoch;
  const token = ++pipeState.loadSeq;
  const applied = await loadPipeSettings(caseId, epoch, token);
  if (applied) runPipeCalc({ force: true });
}

async function runPipeCalc({ force = false } = {}) {
  const c = state.current;
  clearTimeout(pipeState.timer);
  if (!c) { pipeState.status = "idle"; pipeState.data = null; renderPipes(); return; }
  const epoch = state.epoch;

  const qs = pipeQuery(pipeState.params);
  if (!force && pipeState.status === "ok" && pipeState.caseId === c.id
      && pipeState.lastQuery === qs) return;

  if (pipeState.abort) pipeState.abort.abort();   // 掐掉上一枪,别让慢响应盖掉新结果
  const seq = ++pipeState.seq;
  const abort = new AbortController();
  pipeState.abort = abort;
  pipeState.status = "loading";
  renderPipeNotice();            // 只更新状态条,旧表先留着,避免整页闪白
  renderPipeStatus();

  let out;
  try {
    out = await pipeFetch(`/api/cases/${c.id}/pipes?${qs}`, abort.signal);
  } catch (err) {
    if (err.name === "AbortError" || seq !== pipeState.seq || !isCurrentEpoch(epoch)) return;
    if (!state.current || state.current.id !== c.id) return;
    pipeState.status = "error";
    pipeState.error = `无法连接后台服务:${err.message}(服务可能已关闭,请重启后重试)`;
    renderPipes();
    return;
  }
  if (seq !== pipeState.seq || !isCurrentEpoch(epoch)) return;
  if (!state.current || state.current.id !== c.id) return;

  if (out.body && out.body.tables) pipeState.tables = out.body.tables;

  if (out.status === 409) {
    pipeState.status = "not-ready";
    pipeState.error = out.body.error || "标准表未录入,无法计算管道表。";
    pipeState.setup = out.body.setup || null;
    pipeState.data = null;
    renderPipes();
    return;
  }
  if (!out.ok) {
    pipeState.status = "error";
    pipeState.error = out.body.error || `请求失败:${out.status}`;
    pipeState.data = null;
    renderPipes();
    return;
  }

  pipeState.data = out.body;
  pipeState.status = "ok";
  pipeState.caseId = c.id;
  pipeState.lastQuery = qs;
  pipeState.drift = pipeOptionsDrift(pipeState.params, out.body.options);
  renderPipes();
}

async function savePipeLineInput(inp) {
  const data = pipeState.data;
  const line = data && data.pump_lines && data.pump_lines[inp.dataset.stream];
  const c = state.current;
  if (!line || !c) return;
  const epoch = state.epoch;
  const caseId = c.id;
  const raw = inp.value.trim();
  const value = raw === "" ? null : Number(raw);
  if (raw !== "" && !Number.isFinite(value)) {
    inp.classList.add("invalid");
    return;
  }
  inp.classList.remove("invalid");
  const run = line.run || {};
  const body = {
    l_m: run.l_m ?? null,
    zeta_sum: run.zeta_sum ?? null,
    fittings_json: run.fittings_json ?? null,
    lambda_method: run.lambda_method ?? null,
    lambda_manual: run.lambda_manual ?? null,
    dz_m: run.dz_m ?? null,
    dn_override: run.dn_override ?? null,
    od_override_mm: run.od_override_mm ?? null,
    wall_override_mm: run.wall_override_mm ?? null,
    mu_cp: run.mu_cp ?? null,
    note: run.note ?? null,
    version: line.version || 0,
  };
  body[inp.dataset.field] = value;
  try {
    const res = await fetch(
      `/api/cases/${caseId}/lines/${encodeURIComponent(inp.dataset.stream)}`,
      {
        method: "POST",
        headers: { "X-Casebook-Client": "1", "Content-Type": "application/json" },
        body: JSON.stringify(body),
      },
    );
    const out = await res.json().catch(() => ({}));
    if (!isCurrentEpoch(epoch) || !state.current || state.current.id !== caseId) return;
    if (!res.ok) {
      window.alert(out.error || `保存失败:HTTP ${res.status}`);
      return;
    }
    runPipeCalc({ force: true });
  } catch (err) {
    if (!isCurrentEpoch(epoch) || !state.current || state.current.id !== caseId) return;
    window.alert(`保存失败:${err.message}`);
  }
}

function drawPipeTable() {
  const data = pipeState.data;
  const thead = document.querySelector("#pipeTable thead");
  const tbody = document.querySelector("#pipeTable tbody");
  const wrap = document.getElementById("pipeTableWrap");
  if (!thead || !tbody) return 0;

  if (!data) {
    thead.innerHTML = "";
    tbody.innerHTML = "";
    document.getElementById("pipeScrollHint")?.classList.add("hidden");
    return 0;
  }

  const cols = PIPE_COLUMNS.filter((c) => c.group !== "calc" || pipeState.view.showCalc);
  thead.innerHTML = `<tr>${cols.map((c) => `<th scope="col" class="${
    [c.num ? "num" : "", c.cls || "", c.mono ? "mono" : ""].filter(Boolean).join(" ")
  }">${esc(pipeColLabel(c))}</th>`).join("")}</tr>`;

  const hits = pipeFindingMap();
  const ctx = { streams: pipeStreamIndex(), hits };
  const rows = pipeVisibleRows(hits);

  tbody.innerHTML = rows.map((row) => {
    const list = hits.get(row.stream) || [];
    // 行背景只跟校验发现走:壁厚未录入时 rows[].warnings 每行都有,拿它染色会全表黄
    const rowCls = list.some((f) => f.level === "error") ? "row-err"
      : list.length ? "row-warn" : "";
    return `<tr class="${rowCls}" data-stream="${esc(row.stream)}">${
      cols.map((c) => pipeCellHtml(row, c, ctx)).join("")}</tr>`;
  }).join("");

  tbody.querySelectorAll(".pipe-chip").forEach((b) => {
    b.addEventListener("click", () => highlightPipeRow(b.dataset.stream));
  });
  tbody.querySelectorAll(".pipe-line-input").forEach((inp) => {
    inp.addEventListener("change", () => savePipeLineInput(inp));
    inp.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); inp.blur(); }
    });
  });

  renderPipeCount(rows.length);
  const hint = document.getElementById("pipeScrollHint");
  if (hint) hint.classList.toggle("hidden", !(wrap && wrap.scrollWidth > wrap.clientWidth + 1));
  return rows.length;
}

function highlightPipeRow(stream) {
  const tbody = document.querySelector("#pipeTable tbody");
  if (!tbody) return;
  tbody.querySelectorAll("tr.pipe-row-hl").forEach((tr) => tr.classList.remove("pipe-row-hl"));
  const tr = [...tbody.rows].find((x) => x.dataset.stream === stream);
  if (!tr) return;                       // 已被筛选隐藏:不强制跳转,避免无响应观感
  tr.classList.add("pipe-row-hl");
  tr.scrollIntoView({ block: "center" });
}

export function gotoPipeStream(stream) {
  const jump = () => highlightPipeRow(stream);
  if (state.page === "pipes") {
    jump();
    return;
  }
  location.hash = "pipes";
  setTimeout(jump, 600);
}

window.addEventListener("casebook:pipe-jump", (e) => {
  if (e && e.detail) gotoPipeStream(String(e.detail));
});

function renderPipeCount(shown) {
  const el = document.getElementById("pipeCount");
  const d = pipeState.data;
  if (!el) return;
  if (!d) { el.textContent = ""; return; }
  const s = d.summary || {};
  const v = (d.validation && d.validation.summary) || {};
  const text = `${shown} / ${(d.rows || []).length} 行`
    + (s.missing ? ` · 未选型 ${s.missing}` : "")
    + (v.error ? ` · 错误 ${v.error}` : "")
    + (v.warn ? ` · 警告 ${v.warn}` : "");
  const findings = Number(v.error || 0) + Number(v.warn || 0);
  el.textContent = text;
  if (findings <= 0) return;
  const link = document.createElement("button");
  link.type = "button";
  link.className = "inline-link pipe-findings-link";
  link.id = "pipeFindingsLink";
  link.textContent = "查看校验明细 ↓";
  link.addEventListener("click", () => {
    const card = document.getElementById("pipeFindings");
    if (!card) return;
    card.classList.remove("hidden");
    if (typeof card.scrollIntoView === "function") card.scrollIntoView({ block: "nearest" });
    const title = document.getElementById("pipeFindingsTitle");
    if (title) { title.setAttribute("tabindex", "-1"); title.focus({ preventScroll: true }); }
  });
  el.appendChild(link);
}

function renderPipeMissing() {
  const card = document.getElementById("pipeMissing");
  if (!card) return;
  const list = (pipeState.data && pipeState.data.missing) || [];
  if (!list.length) { card.classList.add("hidden"); return; }
  const idx = pipeStreamIndex();
  document.getElementById("pipeMissingTitle").textContent = `未选型的流股(${list.length})`;
  document.getElementById("pipeMissingBody").innerHTML = `<ul class="pipe-missing">${
    list.map((m) => {
      const s = idx.get(m.stream) || {};
      return `<li><b>${esc(m.stream)}</b> <span class="muted">${esc(m.reason)}</span>`
        + ` <span class="muted">Q=${fmt(s.vol_flow_m3h, 2)} m³/h</span></li>`;
    }).join("")}</ul>`;
  card.classList.remove("hidden");
}

function renderPipeFindings() {
  const card = document.getElementById("pipeFindings");
  if (!card) return;
  const v = pipeState.data && pipeState.data.validation;
  const items = (v && v.findings) || [];
  if (!items.length) { card.classList.add("hidden"); return; }

  const groups = new Map();
  items.forEach((f) => {
    if (!groups.has(f.code)) groups.set(f.code, []);
    groups.get(f.code).push(f);
  });
  document.getElementById("pipeFindingsTitle").textContent =
    `校验发现(${items.length} 条:错误 ${v.summary.error} · 警告 ${v.summary.warn})`;
  document.getElementById("pipeFindingsBody").innerHTML = [...groups.entries()].map(
    ([code, list]) => `
    <div class="pipe-finding-group">
      <h4><span class="badge ${list[0].level === "error" ? "err" : "warn"}">${esc(code)}</span>
        ${esc(PIPE_CODE_TEXT[code] || "")} · ${list.length} 条</h4>
      <ul>${list.map((f) => `<li><a href="#" class="inline-link" data-stream="${esc(f.stream)}"
        >${esc(f.stream)}</a> ${esc(f.message)}</li>`).join("")}</ul>
    </div>`).join("");

  document.querySelectorAll("#pipeFindingsBody a[data-stream]").forEach((a) => {
    a.addEventListener("click", (e) => { e.preventDefault(); highlightPipeRow(a.dataset.stream); });
  });
  card.classList.remove("hidden");
}

function renderPipeNotice() {
  const el = document.getElementById("pipeNotice");
  if (!el) return;
  let cls = "";
  let text = "";
  // 「正在重算」不再插一条横幅:快速改参数时会一闪而过,体验差。
  // 计算中改由参数条右侧的 #pipeStatus 表示(见 renderPipeStatus)。
  if (pipeState.status === "invalid") {
    cls = "warn"; text = pipeState.error;
  } else if (pipeState.status === "error") {
    cls = "err"; text = pipeState.error;
  } else if (pipeState.status === "ok" && pipeState.drift) {
    cls = "warn";
    text = `服务端口径不一致:${pipeState.drift.map(([k, a, b]) => `${k} ${a} → ${b}`).join("、")}`;
  }
  if (!text) { el.className = "pipe-notice hidden"; el.innerHTML = ""; return; }
  el.className = `pipe-notice ${cls}`;
  el.innerHTML = `<span>${esc(text)}</span>`;
}

let pipeStatusTimer = null;

let pipeStatusClear = null;

function renderPipeStatus() {
  const el = document.getElementById("pipeStatus");
  if (!el) return;
  clearTimeout(pipeStatusTimer);
  clearTimeout(pipeStatusClear);
  el.className = "pipe-status";
  el.textContent = "";
  if (pipeState.status === "loading") {
    pipeStatusTimer = setTimeout(() => {
      if (pipeState.status !== "loading") return;
      el.textContent = "更新中…";
      el.className = "pipe-status busy";
    }, 400);
    return;
  }
  if (pipeState.status === "ok") {
    el.textContent = "已更新";
    el.className = "pipe-status ok";
    pipeStatusClear = setTimeout(() => {
      el.textContent = "";
      el.className = "pipe-status";
    }, 1600);
  }
}

function renderPipeTablesHint() {
  const el = document.getElementById("pipeTablesHint");
  if (!el) return;
  const t2 = pipeState.tables && pipeState.tables.od_to_walls;
  if (!pipeState.data || !t2 || t2.loaded) { el.classList.add("hidden"); return; }
  el.className = "pipe-notice warn";
  el.innerHTML = "<span><b>标准壁厚序列(T2)未录入</b>:壁厚列显示「—」,备注逐行标注;"
    + "DN、等级号、设计压力不受影响。"
    + "补法:<b>首页 › 标准表</b>导入 GB/T 17395-2024 表 1、表 4 的 CSV"
    + "(<code>t1-17395-table1.csv</code> / <code>t4-17395-table4.csv</code>);"
    + "导入后立即生效,本页自动重算。</span>"
    + '<span class="pipe-setup-cta"><button type="button" class="btn small" data-goto-std="pipe">去首页 › 标准表</button></span>';
}

function pipeBlockedHtml(message, tables, setup) {
  const t = tables || {};
  const t1 = t.dn_to_od || {};
  const t2 = t.od_to_walls || {};
  const t3 = t.stress || {};
  const line = (label, obj, extra) => {
    const ok = Boolean(obj && obj.loaded);
    return `<li><span class="badge ${ok ? "ok" : "err"}">${ok ? "已录" : "未录"}</span> `
      + `${label}<span class="muted">${extra || ""}</span></li>`;
  };
  const guide = setup ? `<div class="pipe-setup">
      <h4>怎么补上</h4>
      <p class="muted">${esc(setup.why)}</p>
      <table class="pipe-setup-files">
        <thead><tr><th>文件(放到 <code>${esc(setup.dir)}</code> 下)</th><th>来自哪张表 / 必需列</th></tr></thead>
        <tbody>${(setup.files || []).map((f) => `<tr>
          <td><code>${esc(f.name)}</code><br><span class="muted">${esc(f.from)}</span></td>
          <td>${esc(f.columns)}</td>
        </tr>`).join("")}</tbody>
      </table>
      <ol class="pipe-setup-steps">${(setup.steps || []).map((s) => `<li>${esc(s)}</li>`).join("")}</ol>
      <p class="muted">表格页码、分页结构与数据校验方法见 <code>${esc(setup.doc)}</code>${
        setup.prompt ? `;需 AI 辅助抄录时,使用 <code>${esc(setup.prompt)}</code> 中的提示词` : ""
      }。</p>
    </div>` : "";
  return `<div class="pipe-blocked">
    <h3>管道表无法计算:标准表未录全</h3>
    <p class="muted">${esc(message)}</p>
    <ul class="pipe-table-status">
      ${line("DN → 外径(T1)", t1, t1.loaded ? ` ${t1.count} 档;${(t1.verified || []).length} 档已核对` : "")}
      ${line("外径 → 标准壁厚(T2)", t2, t2.loaded ? ` ${t2.count} 个外径` : "")}
      ${line("许用应力(T3)", t3, t3.loaded ? ` ${t3.count} 个温度点,牌号 ${(t3.grades || []).join("、")}` : "")}
    </ul>
    <p class="muted">标准表未录全:不显示任何估算管径,仅列已录规格。</p>
    <p class="pipe-setup-cta">
      <button type="button" class="btn primary" data-goto-std="pipe">去首页 › 标准表</button>
      <span class="muted">标准表:首页统一导入(管路 3 张、换热 2 张)。<br>导入后立即生效,无需重启服务。</span>
    </p>
    ${guide}
  </div>`;
}

async function loadPipeTableStatus() {
  if (pipeState.tables || pipeState.tablesLoading) return;
  pipeState.tablesLoading = true;
  try { pipeState.tables = await api("/api/pipe-tables"); } catch (err) { /* 老服务没这接口,忽略 */ }
  pipeState.tablesLoading = false;
  if (!state.current) renderPipes();
}

export function renderPipes() {
  const empty = document.getElementById("pipeEmpty");
  const c = state.current;
  if (!empty) return;

  // #pipes/class 可直接打开等级表弹窗(方便把配置页加入书签)
  if (!pipeClassAutoOpened && location.hash.endsWith("/class")) {
    pipeClassAutoOpened = true;
    openPipeClass();
  }
  // #pipes/standards:标准表导入已挪到首页,深链改为跳首页那个模块(等本页画完再切)
  if (location.hash.endsWith("/standards")) {
    setTimeout(() => goToStandards("pipe"), 0);
  }

  const hideExtras = () => {
    ["pipeMissing", "pipeFindings", "pipeTablesHint"].forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.classList.add("hidden");
    });
  };

  if (!c) {
    pipeState.data = null; pipeState.caseId = null; pipeState.status = "idle";
    renderPipeNotice();
    drawPipeTable();
    document.getElementById("pipeCount").textContent = "";
    hideExtras();
    empty.innerHTML = "无工况:先读取工况,本表按流股生成。";
    empty.classList.remove("hidden");
    loadPipeTableStatus();
    return;
  }

  if (pipeState.caseId !== c.id) {
    pipeState.data = null; pipeState.lastQuery = null;
    if (pipeState.status === "ok") pipeState.status = "idle";
  }
  // 参数按模型存一套:换工况先把它取回来,别拿上一份模型的流速去算这一份
  if (pipeState.settingsCaseId !== c.id) {
    pipeState.settingsCaseId = c.id;
    pipeState.status = "loading";
    pipeState.settingsLoading = true;
    const epoch = state.epoch;
    const token = ++pipeState.loadSeq;
    loadPipeSettings(c.id, epoch, token).then((applied) => {
      if (!applied || token !== pipeState.loadSeq) return;
      pipeState.settingsLoading = false;
      runPipeCalc({ force: true });
    });
    renderPipeNotice();
    return;
  }
  if (pipeState.status === "idle") { runPipeCalc(); return; }   // 算完会再回来渲染

  fillPipeSelects(pipeState.tables);
  renderPipeNotice();
  renderPipeStatus();

  if (pipeState.status === "not-ready") {
    drawPipeTable();
    hideExtras();
    empty.innerHTML = pipeBlockedHtml(pipeState.error, pipeState.tables, pipeState.setup);
    empty.classList.remove("hidden");
    document.getElementById("pipeCount").textContent = "";
    return;
  }
  if (pipeState.status === "error") {
    drawPipeTable();
    empty.innerHTML = esc(pipeState.error)
      + "<br><br>后台服务可能未启动,请重启后重试。";
    empty.classList.remove("hidden");
    return;
  }

  empty.classList.add("hidden");
  drawPipeTable();
  renderPipeTablesHint();
  renderPipeMissing();
  renderPipeFindings();
}

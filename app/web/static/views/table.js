/* Casebook 视图 · table

数据页表格：流股表 / 设备表 / 对比表 / 家族页签 / 泵列与 p_v 存盘。

读写 state：streams、blocks、tab、family、families、compare、impact、
pumpSpec、filter；只读 current / cases。跨页刷新统一走
renderTable() / scheduleTableRender()。

依赖由 import 明说；本文件不含内联脚本与全局隐式耦合。
*/

import { closeDataDrawers } from "./pump.js";
import { hideEmpty, showEmpty } from "../lib/empty-state.js";
import { npshWhy, pumpNpsh, pvSourceText } from "../lib/pump-npsh.js";
import { api, esc, fmt, fmtDelta, fmtVisc, writeInit } from "../lib/core.js";
import { isCurrentEpoch, state } from "../lib/store.js";
import { badge, balanceBadge, blockBadge, renderBanner, withBusy } from "../lib/ui.js";



const heatSummary = { caseId: null, map: null, loadingCase: null, errorCase: null };

/* 对比请求票据:切换页签或再次发起对比后,旧请求的响应不能再覆盖当前表格 */
let compareSeq = 0;

async function ensureHeatSummary() {
  const caseId = state.current?.id;
  if (!caseId || state.family !== "heat") return;
  if (heatSummary.caseId === caseId && heatSummary.map) return;
  // 按工况记录请求:切到另一个工况时旧请求不能占用 loading,否则新工况会一直停在「读取中」。
  if (heatSummary.loadingCase === caseId) return;
  const epoch = state.epoch;
  heatSummary.loadingCase = caseId;
  try {
    const payload = await api(`/api/cases/${caseId}/heat`);
    if (!isCurrentEpoch(epoch) || state.current?.id !== caseId) return;
    const rows = payload.rows || [];
    const map = {};
    for (const row of rows) {
      map[row.block] = {
        verdict: row.case.verdict,
        area: row.case.provenance.area,
        utility: row.case.provenance.utility,
        utilitySource: row.case.utility ? row.case.utility.source : null,
        areaReq: row.case.area ? row.case.area.required_m2 : null,
        warnings: row.case.warnings || [],
      };
    }
    heatSummary.caseId = caseId;
    heatSummary.map = map;
    heatSummary.errorCase = null;
  } catch {
    if (!isCurrentEpoch(epoch) || state.current?.id !== caseId) return;
    // 失败也是终态:记录为当前工况的空结果,不再每帧重试,界面显示「读取失败」。
    heatSummary.caseId = caseId;
    heatSummary.map = {};
    heatSummary.errorCase = caseId;
  } finally {
    if (heatSummary.loadingCase === caseId) heatSummary.loadingCase = null;
    if (isCurrentEpoch(epoch)) scheduleTableRender();
  }
}

const HEAT_VERDICT = {
  blocked: ["已拦截", "err"],
  unknown: ["缺数据", "warn"],
  reference: ["参考", "warn"],
  pass: ["简捷通过", "ok"],
};

function heatBadgeFor(row) {
  const caseId = state.current?.id;
  const info = heatSummary.caseId === caseId ? heatSummary.map?.[row.name] : null;
  if (!info) {
    return `<span class="muted">${heatSummary.errorCase === caseId ? "读取失败" : "读取中…"}</span>`;
  }
  const [text, cls] = HEAT_VERDICT[info.verdict] || ["未判定", "warn"];
  const parts = [];
  if (info.area === "aspen") parts.push("Aspen简捷");
  else if (info.area === "manual") parts.push("人工面积");
  else if (info.area === "edr") parts.push("EDR校核");
  else if (info.areaReq) parts.push("需求面积估算");
  else parts.push("缺面积");
  if (row.type === "Heater" || row.type === "HeaterX") {
    if (info.utilitySource === "aspen") parts.push("公用工程实测");
    else if (info.utilitySource === "preset") parts.push("公用工程预设");
    else if (info.utilitySource === "manual") parts.push("公用工程人工");
    else parts.push("缺公用工程温度");
  }
  const tip = `判定 ${info.verdict};面积来源 ${info.area};公用工程 ${info.utility}`;
  return `<span class="badge ${cls}" title="${esc(tip)}">${esc(text)}</span>`
    + `<span class="hx-src">${esc(parts.join(" · "))}</span>`;
}

export const COMPARE_FIELDS = [
  { key: "temperature_c", label: "温度 ℃", digits: 2 },
  { key: "pressure_bar", label: "压力 bar", digits: 3 },
  { key: "mass_flow_kgh", label: "流量 kg/h", digits: 1 },
  { key: "vap_frac", label: "汽化率", digits: 3 },
];

/* 设备对比字段。⚠️ 必须与 server.py 的 block_fields 一致:
   接口加了而这里不加,界面就看不到;接口不加而这里加,值永远是空。 */
export const BLOCK_COMPARE_FIELDS = [
  { key: "duty_kw", label: "热负荷 kW", digits: 2 },
  { key: "power_kw", label: "功率 kW", digits: 2 },
  { key: "nstage", label: "级数", digits: 0 },
  { key: "top_temp_c", label: "顶温 ℃", digits: 1 },
  { key: "bottom_temp_c", label: "底温 ℃", digits: 1 },
  { key: "dh_kw", label: "ΔH kW", digits: 2 },
  { key: "head_m", label: "扬程 m", digits: 2 },
  { key: "flow_m3h", label: "流量 m³/h", digits: 2 },
];

export const COLUMN_TYPE = /RadFrac|Absorber/;

/* 设备页按家族出列:同一张表,列随家族变。
   目的很直接:泵页不该出现"级数""热负荷",塔页也不该出现"功率"。
   键必须与 app/design/block_family.py 的 FAMILIES 一致。 */
export const BLOCK_COLS = {
  name:    { key: "name", label: "设备", cls: "name" },
  type:    { key: "type", label: "类型" },
  status:  { key: "status", label: "状态", status: true },
  duty:    { key: "duty_kw", label: "热负荷 kW", num: true, digits: 2 },
  power:   { key: "power_kw", label: "功率 kW", num: true, digits: 2 },
  // 焓平衡自检:ΔH = Σ出 − Σ入(流股能量流),参照 = 热负荷 / 轴功率 / 0(绝热)
  dh:      { key: "dh_kw", label: "ΔH kW", num: true, digits: 2 },
  ref:     { key: "ref_kw", label: "参照 kW", num: true, digits: 2 },
  balance: { key: "balance_state", label: "焓平衡", balance: true },
  area:    { key: "area_m2", label: "面积 m²", num: true, digits: 2 },
  hx:      { key: "hx", label: "状态 / 来源", cls: "hx-cell" },
  nstage:  { key: "nstage", label: "级数", num: true, digits: 0 },
  top:     { key: "top_temp_c", label: "顶温 ℃", num: true, digits: 1 },
  bottom:  { key: "bottom_temp_c", label: "底温 ℃", num: true, digits: 1 },
  note:    { key: "balance_note", label: "平衡说明", cls: "msg" },
  message: { key: "message", label: "说明", cls: "msg" },
  // 设备进出温度:取自连接流股的实测温度(不读块上的 B_TEMP —— 换热器没有、反应器是标志位)
  inT:     { key: "inlet_temp_c", label: "进口 ℃", num: true, digits: 1 },
  outT:    { key: "outlet_temp_c", label: "出口 ℃", num: true, digits: 1 },
  coldIn:  { key: "cold_in_temp_c", label: "冷侧进 ℃", num: true, digits: 1 },
  coldOut: { key: "cold_out_temp_c", label: "冷侧出 ℃", num: true, digits: 1 },
  vapOut:  { key: "outlet_vap_frac", label: "出口汽化率", num: true, digits: 3 },
  // 塔的两块负荷:冷凝为负值(放出热量),原样显示
  cond:    { key: "cond_duty_kw", label: "冷凝器 kW", num: true, digits: 2 },
  reb:     { key: "reb_duty_kw", label: "再沸器 kW", num: true, digits: 2 },
  // 泵专用:tips 的内容来自 /api/pump-spec,不在这里写死
  flow:    { key: "flow_m3h", label: "流量 m³/h", num: true, digits: 2, scaled: true, unit: "m³/h" },
  head:    { key: "head_m", label: "扬程 m", num: true, digits: 2, scaled: true, unit: "m" },
  eff:     { key: "pump_eff", label: "效率 %", num: true, digits: 1, percent: true },
  motor:   { key: "motor_suggested_kw", label: "建议电机 kW", num: true, digits: 1, tip: "motor" },
  npsh:    { key: "npsh", label: "NPSHₐ m", num: true, digits: 2, npsh: true, tip: "npsh" },
  // p_v:读取工况时自动取 Aspen 进口流股的泡点压力;空着才需手填(见 docs/aspen-field-map.md §13.2)
  pv:      { key: "pv_bar", label: "p_v bar", num: true, pvInput: true },
  // 粘度:进口流股 MUMX(混合物粘度),泵设计里算 Re 与 Σhf 用;模型没挂 MUMX 时为空
  visc:    { key: "mu_cp", label: "粘度 cP", num: true, visc: true },
  // 入口 / 出口压力:取连接流股 Pressure(实测),Compr / Valve 的主目标量;老工况由接口现算
  pIn:     { key: "inlet_pressure_bar", label: "入口压力 bar", num: true, digits: 3 },
  pOut:    { key: "outlet_pressure_bar", label: "出口压力 bar", num: true, digits: 3 },
  // 混合分流的进出流股名:后端按连接关系给出,[data-stream] 点击走流股组分抽屉
  inS:     { key: "in_streams", label: "进口流股", chips: true },
  outS:    { key: "out_streams", label: "出口流股", chips: true },
};

/* 塔页保持原样(用户对塔页满意):只去掉"类型"和"功率"两个恒定/无关列 */
export const FAMILY_COLS = {
  // 塔:只有级数与顶/底温是逐塔独有的;热负荷(塔是冷凝+再沸两块)、面积、ΔH 在塔上是恒定空列
  column: ["name", "status", "nstage", "top", "bottom", "cond", "reb", "message"],
  // 换热:面积=HX_AREAC/AREAC2/AREAP;冷/热侧进出口温度来自连接流股
  heat:   ["name", "type", "status", "duty", "area", "hx", "inT", "outT", "coldIn", "coldOut",
           "dh", "ref", "balance", "note", "message"],
  // 分离:出口温度 + 出口汽化率(Flash/Decanter 最该看的量)
  flash:  ["name", "type", "status", "duty", "outT", "vapOut", "dh", "ref", "balance", "message"],
  react:  ["name", "type", "status", "duty", "outT", "message"],
  // 泵页:流量/扬程/效率/轴功率/建议电机/粘度/p_v/NPSHₐ;级数和热负荷在这里没有意义
  // 注意 head 列显示的是"压升扬程"(Aspen HEAD_CAL),不含位压头与管路阻力
  pump:   ["name", "status", "flow", "head", "eff", "power", "motor", "visc", "pv", "npsh", "message"],
  // 涡轮机:只关心流量/扬程/回收功率;NPSHₐ、选型电机对透平没有意义
  turbine: ["name", "type", "status", "flow", "head", "power", "message"],
  move:   ["name", "type", "status", "power", "pIn", "pOut", "inT", "outT", "dh", "ref", "balance", "message"],
  mix:    ["name", "type", "status", "inS", "outS", "outT", "message"],
  other:  ["name", "type", "status", "message"],
};

/* /api/block-families 不通时的兜底:只有显示名。
   分页签靠后端下发的 row.family,所以兜底不影响归类,只影响页签文字与顺序。 */
export const FAMILY_FALLBACK = [
  { key: "column", label: "塔" }, { key: "heat", label: "换热" },
  { key: "flash", label: "分离" }, { key: "react", label: "反应" },
  { key: "pump", label: "泵" }, { key: "turbine", label: "涡轮机" },
  { key: "move", label: "流体输送" },
  { key: "mix", label: "混合分流" }, { key: "other", label: "其他" },
];

/* ------------------------------------------------------------ 工具 */


/* ------------------------------------------------------------ 表格 */

/* ------------------------------------------------------------ 设备家族 */

export function blockFamilyOf(row) {
  return row.family || "other";
}

export function familyCounts() {
  const seen = new Map();
  state.blocks.forEach((b) => {
    const key = blockFamilyOf(b);
    seen.set(key, (seen.get(key) || 0) + 1);
  });
  return seen;
}

/* 默认页签:有塔落塔,否则第一个非空。
   换工况后 state.family 被清空,靠这里重新挑 —— 曾经因为只在 setTab 里重置,
   换工况会停在旧家族显示 0 行。 */
export function ensureFamily() {
  const seen = familyCounts();
  if (state.family && seen.get(state.family)) return;
  const first = state.families.find((f) => seen.get(f.key));
  state.family = seen.get("column") ? "column" : (first ? first.key : "column");
}

/* 换设备类型 = 换了一批设备,旧的详情(塔剖面/泵参数/组成)不再对应任何一行。
   不收起来的话,切到换热页还挂着塔的剖面,看着像"这些数属于换热器"。 */
export function setFamily(key) {
  state.family = key;
  closeDataDrawers();
  state.column = null;
  renderTable();
  resetTableScroll();
}

export function renderFamilyBar() {
  const box = document.getElementById("blockFamilies");
  if (!box) return;
  const seen = familyCounts();
  const items = state.families.filter((f) => seen.get(f.key));
  box.innerHTML = items.map((f) =>
    `<button type="button" data-family="${esc(f.key)}"
       aria-pressed="${f.key === state.family}"
       class="${f.key === state.family ? "active" : ""}">${esc(f.label)}<b>${seen.get(f.key)}</b></button>`
  ).join("");
  box.querySelectorAll("button").forEach((b) =>
    b.addEventListener("click", () => setFamily(b.dataset.family)));
  renderHeatTypeBar();
}

/* ------------------------------------------------------------ 换热通道筛选 */
/* 换热家族里混着两类设备:HeatX(工艺-工艺,有 Aspen 面积)与 Heater(工艺-公用工程,
   只有需求面积)。列表默认全显示,这里给一个三档开关,方便分开核对。 */
const HEAT_TYPE_TABS = [
  { key: "all", label: "全部" },
  { key: "heatx", label: "HeatX" },
  { key: "heater", label: "Heater" },
];

function heatTypeOf(row) {
  const type = String(row?.type || "");
  if (type === "HeatX" || type === "MHeatX") return "heatx";
  if (type === "Heater" || type === "HeaterX") return "heater";
  return null;
}

function setHeatType(key) {
  if (state.heatType === key) return;
  state.heatType = key;
  renderHeatTypeBar();
  renderTable();
}

function renderHeatTypeBar() {
  const box = document.getElementById("heatTypeBar");
  if (!box) return;
  const show = state.tab === "blocks" && state.family === "heat";
  box.classList.toggle("hidden", !show);
  // 换热参数条与通道页签同一显隐条件:切走即收起,避免说明书按钮留在别的家族页
  document.getElementById("heatBar")?.classList.toggle("hidden", !show);
  if (!show) return;
  const rows = state.blocks.filter((r) => blockFamilyOf(r) === "heat");
  const counts = { all: rows.length, heatx: 0, heater: 0 };
  rows.forEach((r) => {
    const kind = heatTypeOf(r);
    if (kind) counts[kind] += 1;
  });
  box.innerHTML = HEAT_TYPE_TABS.map((t) =>
    `<button type="button" data-heat-type="${t.key}"
       aria-pressed="${t.key === state.heatType}"
       class="${t.key === state.heatType ? "active" : ""}">${esc(t.label)}<b>${counts[t.key]}</b></button>`
  ).join("");
  box.querySelectorAll("button").forEach((b) =>
    b.addEventListener("click", () => setHeatType(b.dataset.heatType)));
}

export function blockColumns() {
  const keys = FAMILY_COLS[state.family] || FAMILY_COLS.other;
  return keys.map((k) => BLOCK_COLS[k]).filter(Boolean);
}

export async function loadFamilies() {
  try {
    const list = await api("/api/block-families");
    if (Array.isArray(list) && list.length) state.families = list;
  } catch (err) {
    // 老版本服务没有这个接口:页签照样能用(归类是后端随行下发的 family)
    state.families = FAMILY_FALLBACK;
  }
  if (!state.families.length) state.families = FAMILY_FALLBACK;
}

/* ------------------------------------------------------------ 泵口径 */

/* 重力加速度、电机效率、档位表、公式说明均由后端下发,JS 不复制常量。
   取不到时 NPSHₐ 显示「—」,不以假定值替代。 */
export async function loadPumpSpec() {
  try {
    state.pumpSpec = await api("/api/pump-spec");
  } catch (err) {
    state.pumpSpec = null;
  }
}

/* p_v 逐台保存:输入停下来 0.5 s 再发,避免边打字边打接口 */
export const pvTimers = new Map();

export function clearPvTimers() {
  for (const entry of pvTimers.values()) clearTimeout(entry.timer);
  pvTimers.clear();
}

/* 退出前把还在 500ms 防抖窗口里的 p_v 立即发出;调用方再等已开始的写请求收尾。 */
export function flushPvSaves() {
  const entries = [...pvTimers.entries()];
  pvTimers.clear();
  for (const [block, entry] of entries) {
    clearTimeout(entry.timer);
    savePv(block, entry.text, { epoch: entry.epoch, caseId: entry.caseId });
  }
}

export function schedulePvSave(block, text) {
  const prev = pvTimers.get(block);
  if (prev) clearTimeout(prev.timer);
  const epoch = state.epoch;
  const caseId = state.current ? state.current.id : null;
  if (caseId === null) return;
  const entry = { timer: null, text, epoch, caseId };
  entry.timer = setTimeout(() => {
    if (pvTimers.get(block) !== entry) return;
    pvTimers.delete(block);
    savePv(block, entry.text, { epoch, caseId });
  }, 500);
  pvTimers.set(block, entry);
}

export async function savePv(block, text, ticket = null) {
  const epoch = ticket ? ticket.epoch : state.epoch;
  const caseId = ticket ? ticket.caseId : (state.current ? state.current.id : null);
  if (caseId === null || !isCurrentEpoch(epoch)) return;
  if (!state.current || state.current.id !== caseId) return;
  const row = state.blocks.find((b) => b.name === block);
  if (!row) return;
  const trimmed = String(text).trim();
  const pv = trimmed === "" ? null : Number(trimmed);
  if (pv !== null && Number.isNaN(pv)) return;
  try {
    const res = await fetch(
      `/api/cases/${caseId}/pumps/${encodeURIComponent(block)}/pv`,
      writeInit({
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pv_bar: pv }),
      }),
    );
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    // 响应回来时工况已经切走:不能把旧工况的读数写进新工况的表格
    if (!isCurrentEpoch(epoch) || !state.current || state.current.id !== caseId) return;
    row.pv_bar = pv;
    row.pv_source = pv === null ? null : "manual";
    updateNpshCell(block);
  } catch (err) {
    if (!isCurrentEpoch(epoch) || !state.current || state.current.id !== caseId) return;
    // 保存失败标红,避免误认为已写入。
    const tr = [...document.querySelectorAll("#table tbody tr")]
      .find((el) => el.dataset.block === block);
    const input = tr && tr.querySelector("input[data-pv]");
    if (input) {
      input.classList.add("pv-bad");
      input.title = `保存失败:${err.message}`;
    }
  }
}

/* 只刷新这一行的 NPSHₐ 格子,不整表重绘(否则输入框会失焦) */
export function updateNpshCell(block) {
  const row = state.blocks.find((b) => b.name === block);
  if (!row) return;
  for (const tr of document.querySelectorAll("#table tbody tr")) {
    if (tr.dataset.block !== block) continue;
    const td = tr.querySelector("td[data-npsh]");
    if (!td) return;
    const v = pumpNpsh(row);
    td.textContent = fmt(v, 2);
    td.title = v === null ? npshWhy(row) : (state.pumpSpec ? state.pumpSpec.npsh_rule : "");
    return;
  }
}

/* 沿用 p_v:同模型同位号为同一液体,重读后无需重填。
   限同模型更早工况,仅手动触发,不自动继承。 */
export async function inheritPv() {
  if (!state.current) return;
  const msg = document.getElementById("pumpInheritMsg");
  if (!confirm("按位号继承同模型更早工况的 p_v?\n\n仅填空格,已有值不覆盖。")) return;
  try {
    const res = await fetch(`/api/cases/${state.current.id}/pumps/inherit-pv`, writeInit({ method: "POST" }));
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    state.blocks = await api(`/api/cases/${state.current.id}/blocks`);
    renderTable();
    if (msg) {
      const how = data.match ? "(同模型旧版本)" : "";
      msg.textContent = `已沿用 #${data.source_case_id}(${data.source_read_at})${how}:${data.copied} 台;跳过 ${data.skipped} 台(已填或不存在)`;
    }
  } catch (err) {
    if (msg) msg.textContent = `沿用失败:${err.message}`;
  }
}

export function renderPumpBar() {
  const bar = document.getElementById("pumpBar");
  if (!bar) return;
  const show = state.tab === "blocks" && state.family === "pump";
  bar.classList.toggle("hidden", !show);
  if (!show) closePvHelp();
}

/* 收起「?」指南(切页 / 切家族时同步收起,避免返回后仍展开)。 */
export function closePvHelp() {
  const help = document.getElementById("pvHelp");
  const body = document.getElementById("pvHelpBody");
  const btn = document.getElementById("pvHelpBtn");
  if (body) body.classList.remove("show");
  if (btn) btn.setAttribute("aria-expanded", "false");
  if (help) delete help.dataset.pinned;
}

/* 参数条只改"显示",不写库:余量乘到流量/扬程上 */
export function readPumpBar() {
  const sel = document.getElementById("pumpMargin");
  if (!sel) return;
  const wrap = document.getElementById("pumpMarginCustomWrap");
  if (sel.value === "custom") {
    wrap.classList.remove("hidden");
    const v = Number(document.getElementById("pumpMarginCustom").value);
    state.pump.margin = v > 0 && v <= 5 ? v : 1;
  } else {
    wrap.classList.add("hidden");
    state.pump.margin = Number(sel.value) || 1;
  }
  scheduleTableRender();   // 自定义余量是逐键输入的,合并到一帧
}

export function rowsForTab() {
  let rows = state.tab === "streams" ? state.streams : state.blocks;
  // 设备页按家族筛;名称搜索只对流股页生效 —— 否则在流股页打过的关键词,
  // 切到设备页会"看不见地"把行筛掉。
  if (state.tab === "blocks") rows = rows.filter((r) => blockFamilyOf(r) === state.family);
  // 换热家族再按通道细分;选「全部」时不受影响
  if (state.tab === "blocks" && state.family === "heat" && state.heatType !== "all") {
    rows = rows.filter((r) => heatTypeOf(r) === state.heatType);
  }
  const q = state.filter.trim().toLowerCase();
  if (q) rows = rows.filter((r) => String(r.name).toLowerCase().includes(q));

  if (state.tab === "blocks") {
    const rank = (s) => (s === 1 ? 0 : s === 2 ? 1 : 2);
    rows = [...rows].sort((a, b) => rank(a.status) - rank(b.status)
      || String(a.name).localeCompare(String(b.name)));
  }
  return rows;
}

export function renderStreams() {
  const rows = rowsForTab();
  const hits = impactMap();
  const cols = [
    { key: "name", label: "流股", cls: "name" },
    // 报错设备碰过的流股在这里标出来:数据不可用 / 仅告警(点徽标跳到那台设备)
    // 没有受影响的流股时不占一列全「—」,把宽度还给数值列。
    ...(hits.size ? [{ key: "impact", label: "受影响", impact: true }] : []),
    { key: "temperature_c", label: "温度 ℃", num: true, digits: 2 },
    { key: "pressure_bar", label: "压力 bar", num: true, digits: 3 },
    { key: "mass_flow_kgh", label: "质量流量 kg/h", num: true, digits: 1 },
    { key: "mole_flow_kmolh", label: "摩尔流量 kmol/h", num: true, digits: 2 },
    { key: "vap_frac", label: "汽化率", num: true, digits: 3 },
    { key: "vol_flow_m3h", label: "体积流量 m³/h", num: true, digits: 1 },
    // 焓(第 1 步新增):能量流 kW = HMX_FLOW,可直接相加做 ΔH;质量/摩尔焓按单位集换算
    { key: "enthalpy_kjkg", label: "质量焓 kJ/kg", num: true, digits: 1 },
    { key: "enthalpy_kjkmol", label: "摩尔焓 kJ/kmol", num: true, digits: 1 },
    { key: "enthalpy_flow_kw", label: "能量流 kW", num: true, digits: 1 },
  ];
  const thead = document.querySelector("#table thead");
  const tbody = document.querySelector("#table tbody");
  thead.innerHTML = `<tr>${cols.map((c) => `<th scope="col" class="${c.num ? "num" : ""}">${esc(c.label)}</th>`).join("")}</tr>`;
  tbody.innerHTML = rows.map((row) => {
    const hit = hits.get(row.name);
    const rowCls = hit ? (hit.severity === "error" ? " row-err" : " row-warn") : "";
    return `<tr class="${rowCls.trim()}">${cols.map((c) => {
      if (c.impact) return `<td>${impactChip(hit)}</td>`;
      if (c.key === "name") {
        // 流股名可点:按需看这条流股的组分(18 组分很贵,不能全量读)
        return `<td class="name"><a href="#" class="stream-link" data-stream="${esc(row.name)}"
                   title="看这条流股的组分">${esc(row.name)}</a></td>`;
      }
      const value = c.num ? fmt(row[c.key], c.digits) : esc(row[c.key] ?? "");
      return `<td class="${c.cls || ""} ${c.num ? "num" : ""}">${value}</td>`;
    }).join("")}</tr>`;
  }).join("");

  // 流股名的点击统一由 #table tbody 上的事件委托处理(见 bindEvents),
  // 每次重绘都重绑的话,120 行就是 120 个监听器
  let count = `${rows.length} 行`;
  const sm = state.impact && state.impact.summary;
  if (sm && sm.error) count += ` · ${sm.error} 条受报错影响`;
  else if (sm && sm.warning) count += ` · ${sm.warning} 条仅告警`;
  document.getElementById("count").textContent = count;
}

export function renderBlocks() {
  ensureFamily();
  renderFamilyBar();
  ensureHeatSummary();
  renderPumpBar();
  const cols = blockColumns();
  const rows = rowsForTab();
  const thead = document.querySelector("#table thead");
  const tbody = document.querySelector("#table tbody");
  const spec = state.pumpSpec;
  const margin = state.pump.margin || 1;
  // 表头:带余量的列把 ×1.10 写进标题;建议电机/NPSHₐ 的算法挂 title,来源是 /api/pump-spec
  thead.innerHTML = `<tr>${cols.map((c) => {
    const label = c.scaled && margin !== 1 ? `${c.label} ×${margin}` : c.label;
    const tip = c.tip === "motor" ? (spec ? spec.motor_rule : "")
      : c.tip === "npsh" ? (spec ? spec.npsh_rule : "") : "";
    return `<th scope="col" class="${c.num ? "num" : ""}"${tip ? ` title="${esc(tip)}"` : ""}>${esc(label)}</th>`;
  }).join("")}</tr>`;
  tbody.innerHTML = rows.map((row) => {
    const isColumn = COLUMN_TYPE.test(row.type || "");
    // 用后端下发的 family 判,不只看 type:位号 K 开头的透平 type 也是 "Pump",
    // 但它在「涡轮机」页签里,不该弹泵参数卡
    const isPump = row.family === "pump";
    const isHeat = row.family === "heat";
    return `<tr data-block="${esc(row.name)}">${cols.map((c) => {
      if (c.status) return `<td>${blockBadge(row.status)}</td>`;
      if (c.balance) return `<td>${balanceBadge(row.balance_state)}</td>`;
      if (c.key === "hx") return `<td class="hx-cell">${heatBadgeFor(row)}</td>`;
      if (c.chips) {
        const list = Array.isArray(row[c.key]) ? row[c.key] : [];
        return `<td><span class="mix-streams">${list.length
          ? list.map((s) => `<a href="#" class="stream-link stream-chip" data-stream="${esc(s)}"
              title="查看 ${esc(s)} 的组分">${esc(s)}</a>`).join("")
          : '<span class="muted">—</span>'}</span></td>`;
      }
      if (c.key === "name" && isPump) {
        return `<td class="name"><a href="#" class="pump-link" data-block="${esc(row.name)}">${esc(row.name)}</a></td>`;
      }
      if (c.key === "name" && isHeat) {
        return `<td class="name"><a href="#" class="heat-link" data-block="${esc(row.name)}">${esc(row.name)}</a></td>`;
      }
      if (c.key === "name" && isColumn) {
        return `<td class="name"><a href="#" class="col-link" data-block="${esc(row.name)}">${esc(row.name)}</a></td>`;
      }
      if (c.percent) {
        const v = row[c.key] === null || row[c.key] === undefined ? null : row[c.key] * 100;
        return `<td class="num">${fmt(v, c.digits)}</td>`;
      }
      if (c.npsh) {
        const v = pumpNpsh(row);
        const why = v === null ? npshWhy(row) : (spec ? spec.npsh_rule : "");
        return `<td class="num" data-npsh="1"${why ? ` title="${esc(why)}"` : ""}>${fmt(v, c.digits)}</td>`;
      }
      if (c.visc) {
        const v = row[c.key];
        const why = v === null || v === undefined
          ? "模型没给出进口流股粘度:物性组加 MUMX(cP)并重跑,再重读工况"
          : "进口流股 MUMX(混合物粘度);泵设计里算 Re 与 Σhf 用它";
        return `<td class="num" title="${esc(why)}">${fmtVisc(v)}</td>`;
      }
      if (c.pvInput) {
        const pv = row[c.key];
        // 显示保留 3 位(与参数卡一致),避免 1.04824999… 这种长尾把格子撑爆
        const val = pv === null || pv === undefined ? "" : fmt(pv, 3);
        return `<td class="pv-cell"><input class="pv-input" type="number" step="0.001" min="0"
                   value="${val}" data-pv="${esc(row.name)}"
                   title="饱和蒸气压 bar:读取工况时自动取 Aspen 进口流股泡点压力;此处填值覆盖读数。补法:物性组加 PBUB(bar),步骤见首页「Aspen 物性组」"></td>`;
      }
      if (c.scaled) {
        const raw = row[c.key];
        const v = raw === null || raw === undefined ? null : raw * margin;
        let tip = raw === null || raw === undefined ? ""
          : `原值 ${fmt(raw, c.digits)} ${c.unit || ""}`;
        // 扬程多给一条自检:压升反算的扬程应该和 HEAD_CAL 吻合,差得多就说明口径有问题
        if (c.key === "head_m" && raw !== null && raw !== undefined
            && row.dp_bar !== null && row.dp_bar !== undefined && row.rho_kgm3 && spec) {
          const hCheck = (row.dp_bar * 1e5) / (row.rho_kgm3 * spec.g);
          tip = `HEAD_CAL = ${fmt(raw, 2)} m;压升 ${fmt(row.dp_bar, 2)} bar 反算 = ${fmt(hCheck, 2)} m`;
        }
        return `<td class="num"${tip ? ` title="${esc(tip)}"` : ""}>${fmt(v, c.digits)}</td>`;
      }
      const raw = row[c.key];
      const emptyMsg = c.cls === "msg" && (raw === null || raw === undefined || raw === "");
      const value = c.num ? fmt(raw, c.digits)
        : emptyMsg ? '<span class="muted">—</span>' : esc(raw ?? "");
      // 说明 / 平衡说明这两列允许换行,完整原文仍挂 title
      // (此前仅 balance_note 带完整说明;「说明」列为截断的 Aspen 原始报错)
      const tipText = c.cls === "msg" ? row[c.key] : null;
      const title = tipText ? ` title="${esc(tipText)}"` : "";
      return `<td class="${c.cls || ""} ${c.num ? "num" : ""}"${title}>${value}</td>`;
    }).join("")}</tr>`;
  }).join("");

  // 塔名 / 泵名的点击同样走 #table tbody 上的事件委托(见 bindEvents)
  // 台账摘要:统计当前家族的焓平衡四态(表格只显示这一个家族,不能拿全量数字糊弄)
  const bs = { ok: 0, bad: 0, no_data: 0, skip: 0 };
  rows.forEach((b) => {
    if (b.balance_state && bs[b.balance_state] !== undefined) bs[b.balance_state] += 1;
  });
  let count = `${rows.length} 行`;
  // 后端版本比静态文件旧(改了 Python 没重启)时,行里没有 family,会全落到「其他」。
  // 与其让人对着一个只有「其他」的页面猜,不如把原因写在计数行上。
  if (state.blocks.length && state.blocks.every((b) => !b.family)) {
    count += " · 后端未更新,请重启服务";
  }
  const parts = [];
  if (bs.ok) parts.push(`通过 ${bs.ok}`);
  if (bs.bad) parts.push(`超差 ${bs.bad}`);
  if (bs.no_data) parts.push(`无法校验 ${bs.no_data}`);
  if (bs.skip) parts.push(`不校验 ${bs.skip}`);
  if (parts.length) count += ` · 焓平衡 ${parts.join(" / ")}`;
  document.getElementById("count").textContent = count;
}



/* ------------------------------------------------------------ 报错波及范围 */

/* 流股名 → {severity, blocks[]};没有报错/告警设备时就是空 Map */
export function impactMap() {
  const map = new Map();
  const rows = (state.impact && state.impact.streams) || [];
  rows.forEach((s) => map.set(s.stream, s));
  return map;
}

/* "受影响"那一格的徽标:点了直接跳到流程页并聚焦到出问题的设备 */
export function impactChip(item) {
  if (!item) return '<span class="muted">—</span>';
  const first = item.blocks[0];
  const names = item.blocks.map((b) =>
    `${b.block}(${b.direction === "in" ? "进" : "出"})`).join("、");
  const isErr = item.severity === "error";
  return `<a class="badge ${isErr ? "err" : "warn"} impact-chip"
     href="#flow/${encodeURIComponent(first.block)}"
     title="${esc(`${isErr ? "数据不可用" : "仅告警,可用但需注明"}:受 ${names} 影响`)}"
     >${isErr ? "不可用" : "告警"}</a>`;
}

/* 对比表头分两层:上层一列一组标 field,下层才是 A / B / Δ,
   左侧固定列跨两行。单看 12 个「温度 A / 压力 A …」无法快速分组。 */
function compareHeadHtml(fixed, fields) {
  const left = fixed.map((h, i) =>
    `<th scope="col" rowspan="2" class="${i === 0 ? "cmp-name" : ""}">${esc(h)}</th>`).join("");
  const groups = fields.map((f) =>
    `<th scope="colgroup" colspan="3" class="cmp-group">${esc(f.label)}</th>`).join("");
  const subs = fields.map((f) =>
    `<th scope="col" class="num cmp-sub" aria-label="${esc(f.label)} A">A</th>`
    + `<th scope="col" class="num cmp-sub" aria-label="${esc(f.label)} B">B</th>`
    + `<th scope="col" class="num cmp-sub" aria-label="${esc(f.label)} Δ">Δ</th>`).join("");
  return `<tr class="cmp-groups">${left}${groups}</tr><tr class="cmp-subrow">${subs}</tr>`;
}

export function renderCompare() {
  const thead = document.querySelector("#table thead");
  const tbody = document.querySelector("#table tbody");
  const data = state.compare.data;
  // 摘要与表格同源同帧更新:任何入口直接重画表格也不会留下旧口径的摘要
  updateCompareSummary();
  if (!data) {
    thead.innerHTML = "";
    tbody.innerHTML = "";
    document.getElementById("count").textContent = "";
    return;
  }

  if (state.compare.scope === "blocks") {
    renderCompareBlocks(thead, tbody, data);
    return;
  }

  const head = compareHeadHtml(["流股"], COMPARE_FIELDS);
  thead.innerHTML = head;

  // 对比数据是接口给的;缺字段时只显示「—」,不抛 TypeError 让整块表格空白
  const q = String(state.filter || "").trim().toLowerCase();
  const only = state.compare.only;
  const rows = (data.streams || []).filter((r) =>
    (!q || String(r.name || "").toLowerCase().includes(q))
    && (only !== "a" || (r.base && !r.other))
    && (only !== "b" || (r.other && !r.base)));

  tbody.innerHTML = rows.map((r) => {
    const cells = [`<td class="name">${esc(r.name)}</td>`];
    const delta = r.delta || {};
    COMPARE_FIELDS.forEach((f) => {
      const a = r.base ? r.base[f.key] : null;
      const b = r.other ? r.other[f.key] : null;
      const d = delta[f.key] ?? null;
      const cls = d === null || d === undefined || d === 0 ? "" : "changed";
      cells.push(`<td class="num">${fmt(a, f.digits)}</td>`);
      cells.push(`<td class="num">${fmt(b, f.digits)}</td>`);
      cells.push(`<td class="num ${cls}">${fmtDelta(d, f.digits)}</td>`);
    });
    return `<tr>${cells.join("")}</tr>`;
  }).join("");

  const s = data.summary || {};
  const onlyA = (s.only_base || []).length;
  const onlyB = (s.only_other || []).length;
  document.getElementById("count").textContent =
    `${rows.length} 行 · 共同 ${s.common ?? "—"} · 有变化 ${s.changed ?? "—"}`
    + (onlyA ? ` · 仅 A ${onlyA}` : "")
    + (onlyB ? ` · 仅 B ${onlyB}` : "");
}

/* 设备对比:负荷/功率/级数/顶底温/ΔH 各出一组 A/B/Δ;状态与焓平衡各一列(变了就显示 A → B) */
export function renderCompareBlocks(thead, tbody, data) {
  thead.innerHTML = compareHeadHtml(["设备", "类型", "状态", "焓平衡"], BLOCK_COMPARE_FIELDS);

  const q = String(state.filter || "").trim().toLowerCase();
  const only = state.compare.only;
  const rows = (data.blocks || []).filter((r) =>
    (!q || String(r.name || "").toLowerCase().includes(q))
    && (only !== "a" || (r.base && !r.other))
    && (only !== "b" || (r.other && !r.base)));

  /* 判定不能相减,只能并排:一致就只显示一个徽标,变了才 A → B */
  const pairCell = (a, b, render) => {
    if ((a === null || a === undefined) && (b === null || b === undefined)) {
      return '<td class="muted">—</td>';
    }
    if (a !== b) {
      return `<td>${a === null || a === undefined ? "—" : render(a)}
        <span class="muted">→</span>
        ${b === null || b === undefined ? "—" : render(b)}</td>`;
    }
    return `<td>${render(b)}</td>`;
  };

  tbody.innerHTML = rows.map((r) => {
    const sa = r.status ? r.status.base : null;
    const sb = r.status ? r.status.other : null;
    const ba = r.balance ? r.balance.base : null;
    const bb = r.balance ? r.balance.other : null;

    const cells = [
      `<td class="name cmp-name">${esc(r.name)}</td>`,
      `<td>${esc(r.type || "")}</td>`,
      pairCell(sa, sb, blockBadge),
      pairCell(ba, bb, balanceBadge),
    ];
    const delta = r.delta || {};
    BLOCK_COMPARE_FIELDS.forEach((f) => {
      const a = r.base ? r.base[f.key] : null;
      const b = r.other ? r.other[f.key] : null;
      const d = delta[f.key] ?? null;
      const cls = d === null || d === undefined || d === 0 ? "" : "changed";
      cells.push(`<td class="num">${fmt(a, f.digits)}</td>`);
      cells.push(`<td class="num">${fmt(b, f.digits)}</td>`);
      cells.push(`<td class="num ${cls}">${fmtDelta(d, f.digits)}</td>`);
    });
    return `<tr>${cells.join("")}</tr>`;
  }).join("");

  const s = data.summary || {};
  const onlyA = (s.block_only_base || []).length;
  const onlyB = (s.block_only_other || []).length;
  document.getElementById("count").textContent =
    `${rows.length} 行 · 共同 ${s.block_common ?? "—"} · 有变化 ${s.block_changed ?? "—"}`
    + (onlyA ? ` · 仅 A ${onlyA}` : "")
    + (onlyB ? ` · 仅 B ${onlyB}` : "");
}

/* 分类导出:Excel 全家族可用;Word 初算简表只在泵 / 换热家族显示。 */
function syncFamilyExportButtons(tab = state.tab) {
  const isBlocks = tab === "blocks";
  const exportBtn = document.getElementById("exportFamily");
  if (exportBtn) {
    exportBtn.classList.toggle("hidden", !isBlocks);
    exportBtn.disabled = !state.current;
  }
  const wordBtn = document.getElementById("exportFamilyWord");
  if (wordBtn) {
    const showWord = isBlocks && (state.family === "pump" || state.family === "heat");
    wordBtn.classList.toggle("hidden", !showWord);
    wordBtn.disabled = !state.current;
  }
}

export function renderTable() {
  // 泵参数条只在「设备 → 泵」显示:切到流股 / 对比页必须跟着收,
  // 否则停留在泵页时那行说明会一直挂在别的页面上。
  renderPumpBar();
  syncFamilyExportButtons();
  if (state.tab === "streams") renderStreams();
  else if (state.tab === "blocks") renderBlocks();
  else renderCompare();
  syncTableEmpty();
  syncTableScrollHints();
}

/* 一帧只重画一次:筛选框与余量输入都是逐键触发的,直接 renderTable() 的话
   打一个 5 字的词要重绘 5 遍(120 行 × 11 列 ≈ 1300 个单元格)。
   合并到下一帧后,连续按键只留下最后状态,与"看得见的延迟"没有区别。 */
export let tableRenderFrame = 0;
export function scheduleTableRender() {
  if (tableRenderFrame) return;
  tableRenderFrame = requestAnimationFrame(() => {
    tableRenderFrame = 0;
    renderTable();
  });
}

/* 表格渲染后决定 #empty 是否显示。
   此前无条件 add("hidden"),空工况引导一并隐藏;空库进入流股页只剩表头与「0 行」,
   无后续操作入口。 */
export function syncTableEmpty() {
  const el = document.getElementById("empty");
  if (!el) return;
  const rows = document.querySelectorAll("#table tbody tr").length;
  if (rows) { hideEmpty(); return; }
  if (!state.current) { showEmpty(); return; }   // 空库:复用引导文案与「载入示例」入口
  if (state.tab === "compare" && !state.compare.data) {
    showTableHint("还没有对比结果。点右上角 ⇄ 选择基础工况与对比工况。");
    return;
  }
  if (state.tab === "compare") {
    showTableHint("这两个工况没有可对比的行。");
    return;
  }
  if (state.tab === "blocks") {
    showTableHint("这个设备类型下没有可显示的行。换一个类型页签,或清空左上角的筛选。");
    return;
  }
  showTableHint("没有匹配的行。清空左上角的筛选再试。");
}

/* 有工况但这一屏没有行:这不是"没有工况",别复用 showEmpty 的错误语义 */
export function showTableHint(text) {
  const el = document.getElementById("empty");
  if (!el) return;
  state.emptyText = "";
  state.emptyIsError = false;
  el.textContent = text;
  el.classList.remove("hidden");
}


/* ------------------------------------------------------------ 对比 */

export function fillCompareSelects() {
  const base = document.getElementById("baseSelect");
  const other = document.getElementById("otherSelect");
  // 记住用户已经选的那两个,只在失效时才回退到最新两条
  const wantBase = base.value;
  const wantOther = other.value;
  const opts = state.cases.map((c) => {
    const short = `#${c.id} · ${c.read_at}`;
    const long = `工况 #${c.id} · ${c.read_at}${c.model_name ? " · " + c.model_name : ""}`;
    return `<option value="${c.id}" title="${esc(long)}">${esc(short)}</option>`;
  }).join("");
  base.innerHTML = opts;
  other.innerHTML = opts;
  if (state.cases.length >= 2) {
    const ids = state.cases.map((c) => String(c.id));
    base.value = ids.includes(wantBase) ? wantBase : ids[0];
    other.value = ids.includes(wantOther) ? wantOther : ids[1];
  }
}

export async function runCompare() {
  const baseSel = document.getElementById("baseSelect");
  const otherSel = document.getElementById("otherSelect");
  const baseId = Number(baseSel.value);
  const otherId = Number(otherSel.value);
  if (!baseId || !otherId) return;
  for (const sel of [baseSel, otherSel]) {
    sel.title = (sel.options && sel.options[sel.selectedIndex] && sel.options[sel.selectedIndex].title) || "";
  }
  const seq = ++compareSeq;
  const epoch = state.epoch;
  state.compare.only = null;
  if (state.cases.length < 2) {
    // 先清空上一次结果(renderCompare 会重置摘要),再写本次提示,避免提示被清掉
    state.compare.data = null;
    renderCompare();
    const el = document.getElementById("compareSummary");
    el.textContent = "需至少两个工况方可对比。";
    el.classList.add("is-error");
    el.classList.remove("hidden");
    syncTableEmpty();
    return;
  }
  updateCompareSummary();
  const summary = document.getElementById("compareSummary");
  summary.innerHTML = '<span class="compare-chip">正在对比…</span>';
  // updateCompareSummary 在无旧结果时会加 hidden;本次状态提示必须重新显示
  summary.classList.remove("hidden", "is-error");
  let next;
  try {
    next = await withBusy("tableWrap",
      () => api(`/api/compare?base=${baseId}&other=${otherId}`));
  } catch (err) {
    if (seq !== compareSeq || !isCurrentEpoch(epoch)) return;
    // 保留上次结果(清空易被误读为无数据),摘要中注明本次失败。
    const el = document.getElementById("compareSummary");
    el.textContent =
      `对比失败:${err.message}`
      + (state.compare.data ? "(表格仍为上次对比结果)" : "");
    el.classList.add("is-error");
    el.classList.remove("hidden");
    syncTableEmpty();
    return;
  }
  if (seq !== compareSeq || !isCurrentEpoch(epoch)) return;
  state.compare.data = next;
  updateCompareSummary();
  renderCompare();
  syncTableEmpty();
}

/* 顶部摘要随 流股 / 设备 切换,避免设备表仍显示流股口径。 */
export function updateCompareSummary() {
  const el = document.getElementById("compareSummary");
  const data = state.compare.data;
  if (!data) { el.innerHTML = ""; el.classList.add("hidden"); el.classList.remove("is-error"); return; }
  const s = data.summary || {};
  const blocks = state.compare.scope === "blocks";
  const label = blocks ? "设备" : "流股";
  const unit = blocks ? "个" : "条";
  const common = blocks ? s.block_common : s.common;
  const changed = blocks ? s.block_changed : s.changed;
  const onlyA = (blocks ? s.block_only_base : s.only_base) || [];
  const onlyB = (blocks ? s.block_only_other : s.only_other) || [];
  // 摘要不再截断前 5 个:名字是用户判断「少的是哪些」的唯一线索,整行允许换行
  const names = (arr) => arr.map((n) => esc(n)).join("、");
  const only = state.compare.only === "a" || state.compare.only === "b" ? state.compare.only : null;
  const filterChip = (side, count, arr) => {
    const on = only === side;
    return `<button type="button" class="compare-chip compare-filter${on ? " active" : ""}"`
      + ` data-only="${side}" aria-pressed="${on ? "true" : "false"}"`
      + ` title="${on ? "点击恢复显示全部" : "点击只显示该侧独有的" + label}">`
      + `仅 ${side.toUpperCase()} <b>${count}</b> <span class="compare-names">${names(arr)}</span></button>`;
  };
  const chips = [];
  if (common === 0) {
    chips.push(`<span class="compare-zero">这两个工况没有共同的${label},下表只列出 A / B 各自独有的项。</span>`);
  } else {
    chips.push(`<span class="compare-chip">共同${label} <b>${esc(common ?? "—")}</b> ${unit}</span>`);
  }
  chips.push(`<span class="compare-chip">有变化 <b>${esc(changed ?? "—")}</b></span>`);
  if (onlyA.length) chips.push(filterChip("a", onlyA.length, onlyA));
  if (onlyB.length) chips.push(filterChip("b", onlyB.length, onlyB));
  el.innerHTML = chips.join("");
  el.classList.remove("hidden");
  el.classList.remove("is-error");
}

export function setCompareScope(scope) {
  state.compare.scope = scope === "blocks" ? "blocks" : "streams";
  // 「仅 A / 仅 B」只属于上一次对比的当前口径;切到设备表后必须清除,否则表格会被旧过滤条件藏列
  state.compare.only = null;
  document.querySelectorAll("#compareScope button").forEach((b) => {
    const on = b.dataset.scope === state.compare.scope;
    b.classList.toggle("active", on);
    b.setAttribute("aria-pressed", on ? "true" : "false");
  });
  updateCompareSummary();
  renderCompare();
  resetTableScroll();
}

/* ------------------------------------------------------------ 页签 */

/* 三个页签共用滚动容器 #tableWrap:换内容须复位到顶部,
   否则沿用上页签位置,新表从中间开始显示。 */
export function resetTableScroll() {
  const wrap = document.getElementById("tableWrap");
  if (wrap) { wrap.scrollTop = 0; wrap.scrollLeft = 0; }
  syncTableScrollHints();
}

/* 表格比容器宽时提示还能横向滚动;两张可横向滚的表共用一套逻辑 */
export function syncTableScrollHints() {
  for (const [wrapId, hintId] of [["tableWrap", "tableScrollHint"], ["pipeTableWrap", "pipeScrollHint"]]) {
    const wrap = document.getElementById(wrapId);
    const hint = document.getElementById(hintId);
    if (!wrap || !hint) continue;
    const overflow = Number(wrap.scrollWidth || 0) > Number(wrap.clientWidth || 0) + 1;
    hint.classList.toggle("hidden", !overflow);
  }
}

export function setTab(tab) {
  state.tab = tab;
  if (tab !== "compare") compareSeq += 1;
  renderPumpBar();      // 离开泵页立刻收掉参数条,不等表格重绘
  syncToolbar(tab);
  closeDataDrawers();   // 三个抽屉一并关闭(此前遗漏泵参数)
  renderBanner();
  if (tab === "compare") {
    // 对比页隐藏筛选框:须清空,否则仍会静默过滤对比行。
    state.filter = "";
    document.getElementById("filter").value = "";
    fillCompareSelects();
    runCompare();
  } else {
    renderTable();
  }
  resetTableScroll();
}

/* 对比入口:工具栏右侧图标;进入对比页后同一行替换为两个下拉框。
   行高固定,切换页签时内容不跳动。
   左侧位置按页签切换为「流股 / 设备」开关或「类型页签」,三者统一管理,
   避免隐藏控件仍生效。 */
export function syncToolbar(tab) {
  const isCompare = tab === "compare";
  const isBlocks = tab === "blocks";
  document.getElementById("compareHint").classList.toggle("hidden", isCompare);
  document.getElementById("compareControls").classList.toggle("hidden", !isCompare);
  document.getElementById("compareScope").classList.toggle("hidden", !isCompare);
  // 设备页也放开搜索框(2026-11-15):79 台泵里找一台,不放开只能翻页
  document.getElementById("filter").classList.toggle("hidden", isCompare);
  document.getElementById("blockFamilies").classList.toggle("hidden", !isBlocks);
  // 换热通道开关仅在「设备 → 换热」页签显示:切走即收起,避免残留无效筛选
  if (isBlocks) renderHeatTypeBar();
  else {
    document.getElementById("heatTypeBar").classList.toggle("hidden", true);
    document.getElementById("heatBar")?.classList.toggle("hidden", true);
  }
  document.getElementById("count").classList.toggle("hidden", isCompare);
  syncFamilyExportButtons(tab);
}

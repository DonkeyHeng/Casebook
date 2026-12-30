/* Casebook 视图 · heat

换热器 L1 抽屉:左列只读结果(每项带来源),右列人工决定(管/壳分配、
污垢档、裕量、F、公用工程预设)。判定只到「参考」,界面不出现「合格」。

**溯源是硬要求**:面积、公用工程、U、LMTD 四项分别标 aspen / manual /
preset / assumed / computed,假设值不得显示成校核值。
*/

import { saveFromUrl } from "../download.js";
import { closeDataDrawers, focusIntoDrawer, markDrawerOpened } from "./pump.js";
import { api, apiDelete, apiPost, esc, fmt } from "../lib/core.js";
import { state } from "../lib/store.js";
import { tipHide, tipShow } from "../lib/tip.js";

const cache = { caseId: null, rows: null, config: null };
let currentRow = null;
/* L2 标准行筛选/展开状态:切设备自动重置;后端返回全量判定行,本地过滤不重发请求。 */
const L2_COLLAPSED_COUNT = 8;
const l2StdFilter = { block: null, expanded: false, passes: "", length: "", verdict: "" };
let lastL2Detail = null;
let configTab = "fouling";

const VERDICT_TEXT = {
  blocked: ["拦截", "err"],
  unknown: ["缺数据", "warn"],
  reference: ["参考", "warn"],
  pass: ["通过", "ok"],
  fail: ["不合格", "err"],
};

export function heatCaseName(row) {
  return row?.case?.block || row?.block || "";
}

// 标题口径:仅有需求面积而无公称面积时写「需求面积(估算)」,不写「缺面积」。
function heatSourceText(row) {
  const area = (row.case && row.case.area) || {};
  let areaText;
  if (area.source === "aspen") areaText = "Aspen简捷";
  else if (area.source === "manual") areaText = "人工面积";
  else if (area.source === "edr") areaText = "EDR校核";
  else areaText = area.required_m2 ? "需求面积(估算)" : "缺面积";
  const utility = row.case && row.case.utility;
  const utilText = !utility
    ? "无公用工程"
    : utility.source === "aspen"
      ? "公用工程实测"
      : utility.source === "preset"
        ? "公用工程预设"
        : utility.source === "manual"
          ? "公用工程人工"
          : "缺公用工程温度";
  return `管壳式初步估算 · 面积来源 ${areaText} · ${utilText}`;
}

function verdictBadge(verdict) {
  const [text, cls] = VERDICT_TEXT[verdict] || ["未判定", "warn"];
  return `<span class="badge ${cls}" title="此处仅为初步估算参考;正式合格判定需导入 EDR 严格核算">${text}</span>`;
}

function srcTag(source) {
  const labels = {
    aspen: "Aspen",
    manual: "人工",
    preset: "预设",
    assumed: "经验假设",
    computed: "自算",
    none: "无",
    edr: "EDR",
    builtin: "内置",
    rule: "规则",
    user: "用户",
  };
  return `<span class="muted">${esc(labels[source] || source || "未取得")}</span>`;
}

async function loadHeat(force = false) {
  if (!state.current?.id) throw new Error("未载入工况");
  if (!force && cache.caseId === state.current?.id && cache.rows) return cache;
  const [payload, config] = await Promise.all([
    api(`/api/cases/${state.current?.id}/heat`),
    cache.config ? Promise.resolve(cache.config) : api("/api/heat-config"),
  ]);
  cache.caseId = state.current?.id;
  cache.rows = payload.rows || [];
  cache.config = config;
  return cache;
}

function optionList(rows, selected) {
  return rows
    .map(([key, label]) => `<option value="${esc(key)}"${key === selected ? " selected" : ""}>${esc(label)}</option>`)
    .join("");
}

function foulingOptions(table, selected) {
  const blank = `<option value=""${selected ? "" : " selected"}>— 不选 —</option>`;
  const items = Object.entries(table || {})
    .map(([key, row]) => [key, `${row.label || key}(${fmt(row.value, 6)})`]);
  return blank + optionList(items, selected);
}

function renderHeatTable(row) {
  const c = row.case;
  const kv = (label, value, source, tip = "") =>
    `<tr><td class="name">${esc(label)}</td><td class="num">${value}</td>`
    + `<td class="msg"${tip ? ` title="${esc(tip)}"` : ""}>${source}</td></tr>`;

  const hot = c.hot || c.sides?.hot || c.sides?.process || {};
  const cold = c.cold || c.sides?.cold || c.sides?.utility || {};
  const area = c.area || {};
  const u = c.u || {};
  const lmtd = c.lmtd || {};

  const isHeatX = c.kind === "HeatX";
  const proc = c.sides?.process || hot;
  const util = c.sides?.utility || {};
  // 公用工程非物料流股:Aspen 仅在 \Data\Utilities\<U> 提供温度。
  // 判据:工艺侧有流股名;公用工程侧 stream 为空且带 utility_id。
  const utilLabel = util.utility_id ? `(${esc(util.utility_id)})` : "";
  // 公用工程焓差:显热侧反推 cp、冷凝侧取潜热;旧快照没有这两列 → null
  const dh = (util.enth_in_kjkg != null && util.enth_out_kjkg != null)
    ? Math.abs(util.enth_in_kjkg - util.enth_out_kjkg)
    : null;
  const utilSource = util.source === "aspen"
    ? `Aspen 公用工程${util.utility_id ? ` ${esc(util.utility_id)}` : ""}`
    : util.source === "preset" ? "预设档"
      : util.source === "manual" ? "人工" : "无";

  const rows = [
    kv("热负荷 kW", fmt(c.duty_kw, 2), "Aspen"),
  ];
  if (isHeatX) {
    rows.push(
      kv(`热侧温度 ℃${hot.stream ? `(流股 ${esc(hot.stream)})` : ""}`,
        `${fmt(hot.t_in_c, 1)} → ${fmt(hot.t_out_c, 1)}`, "流股读数"),
      kv(`冷侧温度 ℃${cold.stream ? `(流股 ${esc(cold.stream)})` : ""}`,
        `${fmt(cold.t_in_c, 1)} → ${fmt(cold.t_out_c, 1)}`, "流股读数"),
    );
  } else {
    rows.push(
      kv(`工艺侧温度 ℃${proc.stream ? `(流股 ${esc(proc.stream)})` : ""}`,
        `${fmt(proc.t_in_c, 1)} → ${fmt(proc.t_out_c, 1)}`, "流股读数"),
      kv(`公用工程侧温度 ℃${utilLabel}`,
        `${fmt(util.t_in_c, 1)} → ${fmt(util.t_out_c, 1)}`, utilSource,
        "公用工程侧非物料流股:Aspen 仅提供 Utilities 下进出口温度"),
      kv("公用工程介质",
        `${util.utility_id || "—"} · ${util.medium || util.fluid || "—"}`,
        "Aspen UTILITY_TYPE",
        "STEAM / WATER / ELECTRICITY / GENERAL,由公用工程节点给出"),
      kv("公用工程焓差 kJ/kg", dh == null ? "—" : `${fmt(dh, 1)}${util.isothermal ? " · 冷凝潜热" : ""}`,
        "Aspen UTL_ENTH", "显热侧用 Δh/ΔT 反推 cp;等温蒸汽用 Δh 作潜热"),
    );
  }
  rows.push(kv("ΔTm(自算) ℃", fmt(lmtd.self_c, 2), srcTag(lmtd.source), "逆流;未做 F 修正时按 F=1"));
  if (isHeatX) {
    // 这 6 项是 HeatX 专属节点(HX_DTLM/面积/HX_UAVD/HX_UA),Heater 在 Aspen 里没有,
    // 硬显示只会是一排"—"。
    rows.push(
      kv("ΔTm(Aspen) ℃", fmt(lmtd.aspen_c, 2), "Aspen HX_DTLM", "是否含 F 未验证"),
      kv("F 修正", fmt(lmtd.f, 3), lmtd.source === "computed" ? "未修正" : "Aspen"),
      kv("面积 m²", fmt(area.used_m2, 2), srcTag(area.source),
        area.source === "aspen" ? "Aspen 简捷面积:按设定传热系数推算,未经 EDR 严格核算" : ""),
      kv("U 反算 W/(m²·K)", fmt(u.back_calc_wm2k, 1), "计算 Q/(A·ΔTm)"),
      kv("U(Aspen 设计) W/(m²·K)", fmt(u.aspen_wm2k, 1), "Aspen HX_UAVD",
        "来源:换热器设计中的传热系数设定值"),
      kv("UA W/K", fmt(u.ua_wk, 1), "Aspen HX_UA"),
    );
  }
  rows.push(
    kv("需求面积 A_req m²", fmt(area.required_m2, 2), "计算",
      `U=${fmt(u.aspen_wm2k || u.assumed_wm2k, 0)};裕量 ${fmt(area.margin, 2)}`),
    kv("设计压力(管/壳) bar", `${fmt(c.design?.tube?.p_design_bar, 2)} / ${fmt(c.design?.shell?.p_design_bar, 2)}`, "规则"),
    kv("设计温度(管/壳) ℃", `${fmt(c.design?.tube?.t_design_c, 1)} / ${fmt(c.design?.shell?.t_design_c, 1)}`, "规则"),
    kv("允许压降(管/壳) bar", `${fmt(c.design?.tube?.dp_allow_bar, 2)} / ${fmt(c.design?.shell?.dp_allow_bar, 2)}`, "规则"),
    kv("污垢热阻(管/壳) m²·K/W", `${fmt(c.fouling?.tube, 6)} / ${fmt(c.fouling?.shell, 6)}`,
      c.fouling?.tube_key || c.fouling?.shell_key ? "查表" : "未选"),
  );
  if (isHeatX) {
    rows.push(kv("公用工程", c.utility ? `${c.utility.t_in_c} → ${c.utility.t_out_c} ℃` : "—",
      c.utility ? srcTag(c.utility.source) : "无"));
  }
  rows.push(
    kv("型号编码", row.model_code?.code || row.model_code?.code_partial || "—",
      row.model_code?.code ? "完整" : "缺项占位"),
    kv("判定", verdictBadge(c.verdict), c.verdict_note || ""),
  );

  document.querySelector("#heatTable thead").innerHTML =
    '<tr><th scope="col">参数</th><th scope="col" class="num">值</th><th scope="col">来源</th></tr>';
  document.querySelector("#heatTable tbody").innerHTML = rows.join("");

  const blockers = c.blockers || [];
  const warnings = c.warnings || [];
  document.getElementById("heatBlockers").innerHTML = [
    ...blockers.map((b, i) => `<p class="heat-block">⛔ ${esc(c.blocker_text?.[i] || b)}</p>`),
    ...warnings.map((w, i) => `<p class="heat-warn">⚠ ${esc(c.warning_text?.[i] || w)}</p>`),
  ].join("") || '<p class="muted">无拦截项与假设项。</p>';
}

function renderHeatForm(row) {
  const c = row.case;
  const stored = row.design_row || {};
  const cfg = cache.config || {};
  const fouling = cfg.fouling?.data || {};
  const presets = cfg["utility-presets"]?.data || {};
  const kind = c.kind;
  const tubeOptions = kind === "HeatX"
    ? [["hot", "热侧走管程"], ["cold", "冷侧走管程"]]
    : [["process", "工艺侧走管程"], ["utility", "公用工程走管程"]];
  const presetItems = Object.entries(presets).map(([key, p]) => [key, `${p.label || key}(${p.t_in_c}/${p.t_out_c} ℃)`]);

  const manual = stored.utility_mode === "manual";
  const util = c.utility || {};
  const utilHasAspenT = util.source === "aspen" && util.t_in_c != null && util.t_out_c != null;
  const utilPhIn = utilHasAspenT
    ? (util.builtin_key ? `源表 ${fmt(util.t_in_c, 1)}(匹配 ${util.builtin_key})` : `Aspen ${fmt(util.t_in_c, 1)}(留空采用)`)
    : "进口(手填)";
  const utilPhOut = utilHasAspenT
    ? (util.builtin_key ? `源表 ${fmt(util.t_out_c, 1)}(匹配 ${util.builtin_key})` : `Aspen ${fmt(util.t_out_c, 1)}(留空采用)`)
    : "出口(手填)";
  const utilLines = [];
  if (utilHasAspenT) {
    utilLines.push("Aspen 已读到公用工程温度,手填温度不生效(优先级:Aspen > 手填 > 预设)");
  } else {
    utilLines.push("温度优先级:Aspen > 手填 > 预设");
  }
  if (util.builtin_key) {
    utilLines.push(`已匹配内置公用工程源表 ${util.builtin_key}(${util.builtin_name}),温度按源表 ${fmt(util.t_in_c, 1)}→${fmt(util.t_out_c, 1)} ℃`);
  }
  if (util.p_source === "manual") {
    utilLines.push(`当前公用工程压力 ${fmt(util.p_op_bar, 3)} bar(绝)来自手填;清空压力框并保存可恢复自动规则`);
  } else if (util.p_source === "builtin") {
    utilLines.push(`压力自动采用内置源表标称值 ${fmt(util.p_op_bar, 4)} bar(绝),当前生效压力已用于壳/管设计压力与允许压降`);
  } else if (util.p_source === "preset") {
    utilLines.push(`压力采用预设值 ${fmt(util.p_op_bar, 3)} bar(绝)`);
  } else {
    utilLines.push("压力留空(源表未给压力或未匹配内置源表,不自动填入);请按管网资料手填绝对压力 bar");
  }
  utilLines.push("缺公用工程压力时不判「简捷通过」。面积裕量同时计入需求面积与规格面积判据。");
  const form = `
    <div class="pump-block-head"><span class="pump-block-title">人工决定</span></div>
    <label class="heat-field">管程侧
      <select id="heatTube">${optionList(tubeOptions, c.tube_fluid)}</select>
    </label>
    <p class="muted heat-note">管程侧当前为程序建议,尚未人工确认,判定上限为「参考」;确认管程侧并保存后可判「简捷通过」。</p>
    <label class="heat-field">管程污垢档
      <select id="heatFoulTube">${foulingOptions(fouling, stored.fouling_tube_key)}</select>
    </label>
    <label class="heat-field">壳程污垢档
      <select id="heatFoulShell">${foulingOptions(fouling, stored.fouling_shell_key)}</select>
    </label>
    <label class="heat-field">面积裕量
      <input id="heatMargin" type="number" step="0.05" min="0" max="1" value="${esc(stored.margin ?? 0.30)}">
    </label>
    <label class="heat-field">F 修正(空=未修正)
      <input id="heatF" type="number" step="0.01" min="0.4" max="1" value="${stored.f_correction == null ? "" : esc(stored.f_correction)}">
    </label>
    ${kind === "HeatX" ? "" : `
      <label class="heat-field">公用工程预设
        <select id="heatPreset">${optionList([["", "— 按 Aspen / 不预设 —"], ...presetItems], stored.utility_key)}</select>
      </label>
      <label class="heat-field">公用工程手填温度 ℃
        <input id="heatUtilIn" type="number" step="0.1" placeholder="${esc(utilPhIn)}" value="${manual ? esc(stored.utility_t_in_c) : ""}">
      </label>
      <label class="heat-field">出口温度 ℃
        <input id="heatUtilOut" type="number" step="0.1" placeholder="${esc(utilPhOut)}" value="${manual ? esc(stored.utility_t_out_c) : ""}">
      </label>
      <label class="heat-field">公用工程操作压力 bar(绝)
        <input id="heatUtilP" type="number" step="0.1" min="0.01" max="1000" placeholder="" value="${stored.utility_p_op_bar == null ? "" : esc(stored.utility_p_op_bar)}">
      </label>`}
    <p class="muted heat-note">${kind === "HeatX" ? "面积裕量同时计入需求面积与规格面积判据。" : utilLines.join("<br>")}</p>
    <button id="heatSave" class="btn primary" type="button">保存这台</button>
    <button id="heatWord" class="btn" type="button" title="导出 Word:15 列详细选型台账;初算简表用设备页工具条「导出 Word」">导出 Word 一览表</button>
    <button id="heatExport" class="btn" type="button" title="按冷热侧/压降/污垢/几何分组的 EDR 录入清单">导出 EDR 清单</button>
    <p id="heatSaveMsg" class="muted"></p>
  `;
  document.getElementById("heatForm").innerHTML = form;
  document.getElementById("heatConfigBtn").onclick = openConfigEditor;
  document.getElementById("heatSave").addEventListener("click", () => saveHeat(row));
  document.getElementById("heatWord").addEventListener("click", async () => {
    const url = `/api/cases/${state.current?.id}/heat.docx`;
    const msg = document.getElementById("heatSaveMsg");
    const saved = await saveFromUrl(url);
    if (saved) {
      if (saved.ok !== false && msg) msg.textContent = "换热器一览表已保存到 data/exports/";
      return;
    }
    window.location.href = url;
    if (msg) msg.textContent = "正在生成换热器一览表,请留意浏览器下载栏";
  });
  document.getElementById("heatExport").addEventListener("click", async () => {
    const url = `/api/cases/${state.current?.id}/heat-edr.xlsx`;
    const msg = document.getElementById("heatSaveMsg");
    const saved = await saveFromUrl(url);
    if (saved) {
      if (saved.ok !== false && msg) msg.textContent = "EDR 清单已保存到 data/exports/";
      return;
    }
    window.location.href = url;
    if (msg) msg.textContent = "正在生成 EDR 清单,请留意浏览器下载栏";
  });
}

async function saveHeat(row) {
  const msg = document.getElementById("heatSaveMsg");
  const cfg = cache.config || {};
  const fouling = cfg.fouling?.data || {};
  const values = { tube_fluid: document.getElementById("heatTube").value };

  const tubeKey = document.getElementById("heatFoulTube").value;
  const shellKey = document.getElementById("heatFoulShell").value;
  values.fouling_tube_key = tubeKey || null;
  values.fouling_shell_key = shellKey || null;
  values.fouling_tube = tubeKey ? Number(fouling[tubeKey]?.value) : null;
  values.fouling_shell = shellKey ? Number(fouling[shellKey]?.value) : null;

  const margin = document.getElementById("heatMargin").value;
  values.margin = margin === "" ? null : Number(margin);
  const f = document.getElementById("heatF").value;
  values.f_correction = f === "" ? null : Number(f);

  if (row.case.kind !== "HeatX") {
    const preset = document.getElementById("heatPreset").value;
    values.utility_key = preset || null;
    const tIn = document.getElementById("heatUtilIn").value;
    const tOut = document.getElementById("heatUtilOut").value;
    if (tIn !== "" && tOut !== "") {
      values.utility_mode = "manual";
      values.utility_t_in_c = Number(tIn);
      values.utility_t_out_c = Number(tOut);
      values.utility_phase = Math.abs(Number(tIn) - Number(tOut)) <= 1 ? "condensing" : "liquid";
    } else {
      values.utility_mode = preset ? "preset" : "none";
      values.utility_t_in_c = null;
      values.utility_t_out_c = null;
      values.utility_phase = null;
    }
    const utilP = document.getElementById("heatUtilP").value;
    values.utility_p_op_bar = utilP === "" ? null : Number(utilP);
  }

  try {
    await apiPost(`/api/cases/${state.current?.id}/heat/${encodeURIComponent(row.block)}/design`, values);
    msg.textContent = "已保存,正在刷新…";
    cache.rows = null;
    await refresh(state.blocks.find((b) => b.name === row.block));
  } catch (err) {
    msg.textContent = `保存失败:${err.message}`;
  }
}

async function refresh(blockRow) {
  const data = await loadHeat(true);
  const row = data.rows.find((r) => r.block === blockRow?.name) || data.rows[0];
  if (!row) return;
  openHeat(row.block);
}

export async function openHeat(block) {
  ["columnPanel", "compPanel", "pumpPanel"].forEach((id) =>
    document.getElementById(id)?.classList.add("hidden"));
  const panel = document.getElementById("heatPanel");
  panel.classList.remove("hidden");
  markDrawerOpened();
  focusIntoDrawer(panel);
  document.getElementById("heatTitle").textContent = `换热器选型 · ${block}`;
  document.getElementById("heatHint").textContent = "正在读取初步估算…";

  try {
    const data = await loadHeat();
    const row = data.rows.find((r) => r.block === block);
    if (!row) {
      document.getElementById("heatHint").textContent = `${block}:不在换热设备清单`;
      return;
    }
    document.getElementById("heatHint").textContent = heatSourceText(row);
    currentRow = row;
    renderHeatTable(row);
    renderHeatForm(row);
    renderL2Loading();
    loadDetail(block).then((detail) => {
      if (currentRow?.block === block) renderL2(detail);
    }).catch((err) => {
      document.getElementById("heatL2").innerHTML =
        `<div class="pump-block-head"><span class="pump-block-title">几何初选</span></div>
         <p class="heat-warn">⚠ 读取几何初选失败:${esc(err.message)}</p>`;
    });
  } catch (err) {
    document.getElementById("heatHint").textContent = `读取失败:${err.message}`;
  }
}

function loadDetail(block, force = false) {
  const base = `/api/cases/${state.current?.id}/heat/${encodeURIComponent(block)}`;
  return api(force ? `${base}?refresh=1` : base);
}

function renderL2Loading() {
  tipHide();
  document.getElementById("heatL2").innerHTML =
    `<div class="pump-block-head"><span class="pump-block-title">标准规格初选</span></div>
     <p class="muted">正在读取物性并匹配标准规格…</p>`;
}

const L2_VERDICT = {
  pass: ["简捷通过", "ok"],
  reference: ["参考", "warn"],
  fail: ["未通过", "err"],
  unknown: ["缺数据", "warn"],
  blocked: ["已拦截", "err"],
};

// 判定依据分段。后端的 reasons 带 level:fail 是否决项,cap 是「结论封顶」
// (假设输入、关联式超范围),info 是提示,unknown/block 是缺数据与拦截的说明。
const TIP_GROUPS = [
  ["fail", "未通过原因", "is-bad"],
  ["cap", "结论封顶", "is-cap"],
  ["info", "其它提示", ""],
  ["unknown", "缺失项", ""],
  ["block", "说明", ""],
];

function verdictReasons(c) {
  if (Array.isArray(c?.reasons) && c.reasons.length) return c.reasons;
  // 老缓存(接口升级前的响应)只有 notes:退回纯文本,不带实值
  return (c?.notes || []).map((text) => ({ level: "", text, detail: "" }));
}

function tipItem(r, cls) {
  return `<div class="vt-item ${cls}"><span class="vt-label">${esc(r.text)}</span>${
    r.detail ? `<span class="vt-val">${esc(r.detail)}</span>` : ""}</div>`;
}

// 气泡正文:标题(结论 + 标准行) → 分段原因。数值一律取后端 detail,
// 前端不自己从 checks 重算,避免页面与导出两套口径。
function verdictTip(c) {
  if (!c) return "";
  const head = L2_VERDICT[c.verdict]?.[0] || "未判定";
  const key = c.std_row_key ? `<span class="vt-key">${esc(c.std_row_key)}</span>` : "";
  const items = verdictReasons(c);
  const groups = TIP_GROUPS.map(([level, label, cls]) => {
    const rows = items.filter((r) => r.level === level);
    if (!rows.length) return "";
    return `<div class="vt-group">${label}</div>${rows.map((r) => tipItem(r, cls)).join("")}`;
  }).join("");
  // pass 的结论放末行;没有 level 的老缓存文本直接列在末尾
  const rest = items
    .filter((r) => r.level === "ok" || !TIP_GROUPS.some(([level]) => level === r.level))
    .map((r) => tipItem(r, "is-ok"))
    .join("");
  return `<div class="vt-head">${esc(head)}${key}</div>${groups}${rest}`;
}

function l2Badge(c, tipIndex = -1) {
  const verdict = typeof c === "string" ? c : c?.verdict;
  const [text, cls] = L2_VERDICT[verdict] || ["未判定", "warn"];
  if (tipIndex < 0) return `<span class="badge ${cls}">${text}</span>`;
  return `<span class="badge ${cls} has-tip" tabindex="0" data-verdict-tip="${tipIndex}"
    aria-label="${esc(text)},悬停或聚焦查看判定依据">${text}</span>`;
}

const GAP_GROUPS = [
  ["block", "算不出膜系数", "err"],
  ["warn", "能算但要提示", "warn"],
  ["info", "本期未读(不是模型里没有)", "muted"],
];

// 一条缺口的一行文字:补法与后端 prop_gaps 同一份,前端不再自己编补法。
function gapLine(gap) {
  return `${gap.side ? `${gap.side}:` : ""}${gap.text} —— ${gap.fix}`;
}

function renderGapBanner(props) {
  const gaps = props?.gaps || [];
  if (!gaps.length) return "";
  const sum = props.gap_summary || {};
  const groups = GAP_GROUPS.map(([level, label, cls]) => {
    const items = gaps.filter((g) => g.level === level);
    if (!items.length) return "";
    return `<li class="badge ${cls}">${label} ${items.length}</li>
      <ul class="heat-assume">${items.map((g) => `<li>${esc(gapLine(g))}</li>`).join("")}</ul>`;
  }).join("");
  return `<div class="heat-warn" id="heatGapBanner">
    <b>物性缺口 ${gaps.length} 条(拦截 ${sum.blocking || 0} · 提示 ${sum.warnings || 0})</b>;
    逐条补法见下,「复制补齐清单」可直接发给物性组。
    <ul class="heat-assume">${groups}</ul>
    <button class="btn small" type="button" id="heatGapCopy">复制补齐清单</button>
  </div>`;
}

async function copyGapList(gaps) {
  const msg = document.getElementById("heatL2Msg");
  const text = (gaps || []).map((g, i) => `${i + 1}. ${gapLine(g)}`).join("\n");
  try {
    await navigator.clipboard.writeText(text);
    if (msg) msg.textContent = `已复制 ${gaps.length} 条补齐清单`;
  } catch (err) {
    if (msg) msg.textContent = `复制失败(浏览器不允许剪贴板):${err.message}`;
  }
}

function renderL2(detail) {
  const el = document.getElementById("heatL2");
  tipHide();   // 重绘会换掉锚点节点,先收起上一版气泡
  lastL2Detail = detail;
  if (detail?.block && l2StdFilter.block !== detail.block) {
    l2StdFilter.block = detail.block;
    l2StdFilter.expanded = false;
    l2StdFilter.passes = "";
    l2StdFilter.length = "";
    l2StdFilter.verdict = "";
  }
  const l2 = detail?.l2 || {};
  const props = detail?.props || {};
  const std = detail?.std_state || {};
  const banners = [];

  if (std.state && std.state !== "ok") {
    banners.push(`<p class="heat-warn">⚠ 标准表:${esc(std.label || std.state)};${
      esc(std.reason || "")} · 已跳过规格圆整,仅给 A_req 与经验范围。</p>`);
  }
  if (props.source === "unavailable" && props.note) {
    banners.push(`<p class="heat-warn">⚠ 物性不可用:${esc(props.note).replace(/\n/g, "<br>")}</p>`);
  }
  if (props.gaps?.length) {
    banners.push(renderGapBanner(props));
  } else if (props.missing?.length) {
    // 老响应没有 gaps(缓存里的旧页面):退回一行短名,不显示半截清单
    banners.push(`<p class="muted">物性缺失:${esc(props.missing.join("、"))}。
      传热系数需物性齐备,当前仅给几何与面积。<br>
      补法:物性组加 CPMX(摩尔基)或 CPMASS(质量基)与 KMX;步骤见首页「Aspen 物性组」。返回本页点「重新读物性」。</p>`);
  }
  const utilSide = detail?.row?.case?.sides?.utility;
  const utilProps = props.sides?.utility;
  const utilHasProps = !!(utilProps && utilProps.cp_jkgk && utilProps.k_wmk && utilProps.mu_cp);
  if (utilSide && !utilSide.stream) {
    if (!utilSide.utility_id) {
      banners.push(`<p class="muted"><b>未关联公用工程</b>(公用工程 ID 为空):缺冷/热侧温度,LMTD 与需求面积无法计算。<br>
        补法:在 Aspen 配置公用工程,或在右侧「公用工程」面板选择预设。</p>`);
    } else if (utilHasProps) {
      const srcText = utilProps.source?.cp === "utility_dh"
        ? "cp 由 Δh/ΔT 反推,λ/μ 取内置水物性表"
        : "λ/μ/cp 取内置水物性表(按温度插值)";
      banners.push(`<p class="muted">公用工程侧(${esc(utilSide.utility_id)})不是物料流股:${srcText}。<br>
        物性来自模型焓差或内置表,不是 Aspen 三项实测,结论封顶「参考」;等温饱和蒸汽按冷凝式估膜系数。</p>`);
    } else {
      banners.push(`<p class="muted">公用工程侧(${esc(utilSide.utility_id)})非物料流股:Aspen 只在 Utilities 下给进出口温度与焓差。<br>
        当前缺物性(介质不是水/蒸汽,或缺进出口温度),算不出膜系数,判定止于「缺数据」。<br>
        水/蒸汽公用工程请重读一次工况以读取进出口焓;较早读取的数据未包含这两项。</p>`);
    }
  }
  const assumptions = l2.assumptions || [];
  if (assumptions.length) {
    banners.push(`<p class="muted">以下 ${assumptions.length} 条为程序假设,未经人工确认;
      结论上限为「参考」,不出「合格」:</p>
      <ul class="heat-assume">${assumptions.map((a) => `<li>${esc(a)}</li>`).join("")}</ul>`);
  }

  // 每行的判定依据先攒成数组,innerHTML 落地后再按序号绑悬停;
  // 气泡正文取自后端 reasons(带实值),老缓存只有 notes 时退回纯文本。
  const tips = [];
  const selKey = detail?.selected?.std_row_key || detail?.manual?.std_row_key;
  const allStd = (l2.candidates || []).filter((c) => c.std_row_key);
  const passOptions = [...new Set(allStd.map((c) => Number(c.tube_passes)).filter(Number.isFinite))]
    .sort((a, b) => a - b);
  const lengthOptions = [...new Set(allStd.map((c) => Number(c.tube_length_mm)).filter(Number.isFinite))]
    .sort((a, b) => a - b);
  const isFiltering = !!(l2StdFilter.passes || l2StdFilter.length || l2StdFilter.verdict);
  const filteredStd = allStd.filter((c) =>
    (!l2StdFilter.passes || String(c.tube_passes) === String(l2StdFilter.passes))
    && (!l2StdFilter.length || String(c.tube_length_mm) === String(l2StdFilter.length))
    && (!l2StdFilter.verdict || c.verdict === l2StdFilter.verdict));
  const showAllStd = isFiltering || l2StdFilter.expanded;
  const visibleStd = showAllStd ? filteredStd : filteredStd.slice(0, L2_COLLAPSED_COUNT);

  const optFor = (cur, value, label) =>
    `<option value="${esc(value)}"${String(value) === String(cur) ? " selected" : ""}>${esc(label)}</option>`;
  const verdictOptions = ["pass", "reference", "fail", "unknown", "blocked"]
    .filter((k) => allStd.some((c) => c.verdict === k))
    .map((k) => [k, allStd.find((c) => c.verdict === k)?.verdict_text || (VERDICT_TEXT[k] || [k])[0]]);

  const stdRowsHtml = visibleStd.map((c) => {
    const key = c.std_row_key || "—";
    const picked = c.std_row_key && c.std_row_key === selKey;
    tips.push(verdictTip(c));
    return `<tr${picked ? ' class="is-picked"' : ""}>
      <td class="name">${esc(key)}</td>
      <td class="num">${fmt(c.area_std_m2, 1)}</td>
      <td class="num">${fmt(c.area_ratio, 2)}</td>
      <td class="num">${fmt(c.u_dirty_wm2k, 0)}</td>
      <td class="num">${fmt(c.tube?.dp_bar, 2)}/${fmt(c.shell?.dp_bar, 2)}</td>
      <td>${l2Badge(c, tips.length - 1)}</td>
      <td><button class="btn small" type="button" data-pick="${esc(key)}">采用</button></td>
    </tr>`;
  }).join("");

  const stdBarHtml = allStd.length
    ? `<div class="l2-std-bar">
        <label>管程<select id="l2FilterPasses"><option value="">全部管程</option>
          ${passOptions.map((p) => optFor(l2StdFilter.passes, p, `${p} 管程`)).join("")}</select></label>
        <label>管长<select id="l2FilterLen"><option value="">全部管长</option>
          ${lengthOptions.map((v) => optFor(l2StdFilter.length, v, `${fmt(v, 0)} mm`)).join("")}</select></label>
        <label>判定<select id="l2FilterVerdict"><option value="">全部判定</option>
          ${verdictOptions.map(([k, label]) => optFor(l2StdFilter.verdict, k, label)).join("")}</select></label>
        <button id="l2ToggleAll" class="link-btn" type="button" ${isFiltering ? "disabled" : ""}
          title="${isFiltering ? "筛选时显示全部命中行;清空筛选条件后可收起" : "展开全部判定行或收起为前 8 条"}">${
            l2StdFilter.expanded ? "收起为前 8 条" : `展开全部(${allStd.length})`
          }</button>
        <span class="muted l2-std-count">${
          isFiltering
            ? `筛选命中 ${filteredStd.length} / ${allStd.length} 条`
            : (l2StdFilter.expanded ? `已展开全部 ${visibleStd.length} 条` : `共判定 ${allStd.length} 条,显示前 ${visibleStd.length} 条`)
        }</span>
      </div>`
    : "";

  const stdTableHtml = stdRowsHtml
    ? `${stdBarHtml}<div class="table-wrap small${showAllStd ? " l2-std-scroll" : ""}"><table>
      <thead><tr><th scope="col">标准行</th><th scope="col" class="num">标准面积 m²</th>
      <th scope="col" class="num" title="面积比 = 标准公称面积 / L1含裕量需求面积;L2按自算U另核面积">面积比</th>
      <th scope="col" class="num">U 计算</th>
      <th scope="col" class="num">Δp 管/壳 bar</th>
      <th scope="col" title="悬停或聚焦徽标查看判定依据(实值 / 允许值)">判定</th><th></th></tr></thead>
      <tbody>${stdRowsHtml}</tbody></table></div>`
    : (allStd.length ? `${stdBarHtml}<p class="muted">没有符合当前筛选条件的标准行。</p>` : "");

  const estimate = l2.estimate;
  const estimateHtml = estimate?.cases?.length
    ? `<table class="table-wrap small"><thead><tr><th scope="col">管径 mm</th><th scope="col">管长 mm</th>
        <th scope="col">管数范围</th><th scope="col">壳径估算 mm</th></tr></thead><tbody>
        ${estimate.cases.map((x) => `<tr><td>φ${fmt(x.tube_od_mm, 0)}</td>
          <td>${x.lengths_mm.map((v) => fmt(v, 0)).join(" / ")}</td>
          <td>${x.count_min} ~ ${x.count_max}</td>
          <td>${fmt(estimate.shell_mm?.[String(x.tube_od_mm)] ?? estimate.shell_mm?.[String(Number(x.tube_od_mm))], 0)}</td></tr>`).join("")}
        </tbody></table>
        <p class="muted">经验范围:仅供参考数量级,非标准规格,不写入型号。</p>`
    : "";

  const manual = detail?.manual;
  let manualTip = -1;
  if (manual?.verdict) {
    tips.push(verdictTip(manual));
    manualTip = tips.length - 1;
  }
  const chosen = manual || detail?.selected;
  let chosenTip = -1;
  if (!manual && chosen?.verdict) {
    tips.push(verdictTip(chosen));
    chosenTip = tips.length - 1;
  }
  const chosenBadgeTip = manual ? manualTip : chosenTip;
  const manualHtml = chosen
    ? `<p class="muted">${manual ? "人工覆盖" : "已采用标准行"}:壳径 ${fmt(chosen.shell_id_mm, 0)} mm、φ${fmt(chosen.tube_od_mm, 0)}×${fmt(chosen.tube_wall_mm, 1)}、
       长 ${fmt(chosen.tube_length_mm, 0)} mm,${fmt(chosen.tube_count, 0)} 根,${fmt(chosen.tube_passes, 0)} 管程
       ${chosenBadgeTip >= 0 ? `· ${l2Badge(chosen, chosenBadgeTip)}` : ""}
       <button id="heatClearGeom" class="btn small" type="button">清除几何</button></p>`
    : "";

  // 键格式说明取首个标准行作示例,避免用户从键值反推字段。
  const sample = (l2.candidates || []).find((c) => c.std_row_key) || null;
  const wall = sample?.tube_wall_mm == null ? "" : `×${sample.tube_wall_mm}`;
  // 无候选行(缺面积)时不显示,避免引用空表。
  const keyHelp = sample
    ? `<p class="muted heat-key">键格式:公称直径 | 管子外径 | 管心距 | 管程 | 管长(mm)。<br>
      示例 <span class="heat-key-code">${esc(sample.std_row_key)}</span> = DN${fmt(sample.dn_mm, 0)} 壳体、φ${fmt(sample.tube_od_mm, 0)}${wall} 管、管心距 ${fmt(sample.tube_pitch_mm, 0)} mm、${fmt(sample.tube_passes, 0)} 管程、管长 ${fmt(sample.tube_length_mm, 0)} mm;标准面积 ${fmt(sample.area_std_m2, 1)} m²(已扣除两端管板)。<br>
      标准行为厂家可制造的离散规格,按面积就近选取。</p>`
    : "";

  el.innerHTML = `
    <div class="pump-block-head"><span class="pump-block-title">标准规格初选</span>
      <span class="muted">${esc(l2.verdict_text || "")}</span></div>
    ${banners.join("")}
    ${stdTableHtml}
    ${keyHelp}
    ${estimateHtml}
    ${manualHtml}
    ${manualGeomFormHtml(detail)}
    <p class="muted heat-note">共判定 ${l2.total_judged ?? allStd.length} 条标准行。排序:判定等级优先,同级按面积需求比(标准面积 ÷ 含裕量需求面积)趋近 1 优先。<br>
      「简捷通过」仅基于 Darcy-Kern 单相粗算(未含两相分段与流致振动校核);压降或允许压降缺失不判通过;<br>
      终版设计须导入 EDR 复核。</p>
    <div class="muted">标准系列表:${esc(std.label || std.state || "未加载")}${std.rows ? ` · ${std.rows} 条记录` : ""}
      ${std.version ? ` (${esc(std.version)})` : ""}</div>
    ${std.state === "ok" ? "" : `<p class="muted heat-std-cta"><span>标准表未导入:仅给需求面积与经验范围,无法排列标准规格。<br>
      导入入口:首页 › 标准表(换热 2 张)。</span>
      <button class="btn small" type="button" data-goto-std="hx">去首页 › 标准表</button></p>`}
    <div class="heat-l2-actions">
      <button id="heatPropsRefresh" class="btn" type="button">重新读物性</button>
    </div>
    <p id="heatL2Msg" class="muted"></p>
  `;

  el.querySelectorAll("[data-pick]").forEach((btn) => {
    btn.addEventListener("click", () => pickGeometry(btn.dataset.pick, l2));
  });
  const bindStdFilter = (id, field) => {
    const sel = document.getElementById(id);
    if (!sel) return;
    sel.addEventListener("change", () => {
      l2StdFilter[field] = sel.value || "";
      if (lastL2Detail) renderL2(lastL2Detail);
    });
  };
  bindStdFilter("l2FilterPasses", "passes");
  bindStdFilter("l2FilterLen", "length");
  bindStdFilter("l2FilterVerdict", "verdict");
  const toggleAll = document.getElementById("l2ToggleAll");
  if (toggleAll) {
    toggleAll.addEventListener("click", () => {
      l2StdFilter.expanded = !l2StdFilter.expanded;
      if (lastL2Detail) renderL2(lastL2Detail);
    });
  }
  const mgArea = document.getElementById("mgArea");
  if (mgArea) {
    mgArea.addEventListener("input", () => { mgArea.dataset.auto = "0"; });
  }
  ["mgTubeOd", "mgLength", "mgCount"].forEach((id) => {
    const inp = document.getElementById(id);
    if (!inp) return;
    inp.addEventListener("input", () => {
      if (!mgArea || mgArea.dataset.auto === "0") return;
      const next = estimateTubeAreaText(
        document.getElementById("mgTubeOd")?.value,
        document.getElementById("mgLength")?.value,
        document.getElementById("mgCount")?.value,
      );
      mgArea.value = next;
    });
  });
  const mgSave = document.getElementById("heatManualSave");
  if (mgSave) mgSave.addEventListener("click", () => saveManualGeometry());
  el.querySelectorAll("[data-verdict-tip]").forEach((node) => {
    const html = tips[Number(node.dataset.verdictTip)];
    if (!html) return;
    node.addEventListener("pointerenter", () => tipShow(node, html));
    node.addEventListener("pointerleave", tipHide);
    node.addEventListener("focus", () => tipShow(node, html));
    node.addEventListener("blur", tipHide);
  });
  const clear = document.getElementById("heatClearGeom");
  if (clear) clear.addEventListener("click", clearGeometry);
  const copy = document.getElementById("heatGapCopy");
  if (copy) copy.addEventListener("click", () => copyGapList(props.gaps));
  document.getElementById("heatPropsRefresh").addEventListener("click", async () => {
    document.getElementById("heatL2Msg").textContent = "正在重新读物性…";
    try {
      const next = await loadDetail(currentRow.block, true);
      renderL2(next);
    } catch (err) {
      document.getElementById("heatL2Msg").textContent = `读物性失败:${err.message}`;
    }
  });
}

async function pickGeometry(key, l2) {
  const item = (l2.candidates || []).find((c) => c.std_row_key === key);
  if (!item) return;
  const values = {
    geom_source: "standard",
    std_row_key: key,
    geom_shell_id_mm: item.shell_id_mm,
    geom_shell_od_mm: item.shell_od_mm,
    geom_tube_od_mm: item.tube_od_mm,
    geom_tube_wall_mm: item.tube_wall_mm,
    geom_tube_length_mm: item.tube_length_mm,
    geom_tube_passes: item.tube_passes,
    geom_tube_pitch_mm: item.tube_pitch_mm,
    geom_tube_count: item.tube_count,
    geom_arrangement: item.arrangement,
    geom_baffle_spacing_mm: item.baffle_mm,
    area_nominal_m2: item.area_std_m2,
  };
  try {
    await apiPost(`/api/cases/${state.current?.id}/heat/${encodeURIComponent(currentRow.block)}/design`, values);
    const detail = await loadDetail(currentRow.block);
    renderL2(detail);
    await refreshLeftTable();
  } catch (err) {
    document.getElementById("heatL2Msg").textContent = `采用失败:${err.message}`;
  }
}

/* 公称面积估算:π·d_o·(L − 60 mm 管板)·n,与后端 manual_candidate 兜底口径一致 */
function estimateTubeAreaText(od, lengthMm, count) {
  const a = Number(od);
  const l = Number(lengthMm);
  const n = Number(count);
  if (!(a > 0 && l > 60 && n > 0)) return "";
  return String(Math.round(Math.PI * (a / 1000) * ((l - 60) / 1000) * n * 100) / 100);
}

function manualGeomFormHtml(detail) {
  const src = detail?.manual || detail?.l2?.selected || detail?.l2?.recommended || {};
  const num = (v) => (v === null || v === undefined || Number.isNaN(Number(v)) ? "" : String(v));
  const od = num(src.tube_od_mm);
  const len = num(src.tube_length_mm);
  const cnt = num(src.tube_count);
  const arr = src.arrangement || "triangular";
  const isManual = detail?.manual != null;
  const field = (id, label, key, val, step, ph = "") =>
    `<label>${label}<input id="${id}" data-mg="${key}" type="number" step="${step}" value="${esc(val)}" placeholder="${esc(ph)}"></label>`;
  return `<details id="heatManualBox" class="l2-manual-box"${isManual ? " open" : ""}>
    <summary>自定义尺寸(非标准规格)——手填尺寸参数,同样做校核</summary>
    <div class="l2-manual-grid">
      ${field("mgShellId", "壳内径 mm", "shell_id_mm", num(src.shell_id_mm), "1")}
      ${field("mgTubeOd", "管外径 mm", "tube_od_mm", od, "0.5")}
      ${field("mgWall", "管壁厚 mm", "tube_wall_mm", num(src.tube_wall_mm) || "2.5", "0.1")}
      ${field("mgLength", "管长 mm", "tube_length_mm", len, "100")}
      ${field("mgPasses", "管程数", "tube_passes", num(src.tube_passes) || "1", "1")}
      ${field("mgCount", "管根数", "tube_count", cnt, "1")}
      ${field("mgPitch", "管心距 mm(选填)", "tube_pitch_mm", num(src.tube_pitch_mm), "0.5", "默认1.25×外径")}
      ${field("mgBaffle", "折流板间距 mm(选填)", "baffle_mm", num(src.baffle_mm), "10", "默认按壳内径取")}
      <label>排列方式<select id="mgArr" data-mg="arrangement">
        <option value="triangular"${arr === "triangular" ? " selected" : ""}>正三角形</option>
        <option value="square"${arr === "square" ? " selected" : ""}>正方形</option>
        <option value="rotated_square"${arr === "rotated_square" ? " selected" : ""}>转角正方形</option>
      </select></label>
      ${field("mgArea", "公称面积 m²(选填)", "area_nominal_m2",
        detail?.manual?.area_std_m2 != null
          ? num(Math.round(detail.manual.area_std_m2 * 100) / 100)
          : estimateTubeAreaText(od, len, cnt), "0.1", "留空按管外表面积估算")}
    </div>
    <div class="l2-manual-actions">
      <button id="heatManualSave" class="btn small" type="button">保存并校核自定义尺寸</button>
      <span class="muted">按单壳程计算;结果标记「人工指定尺寸」,判定上限为「参考」,并用于型号编码与导出。</span>
    </div>
  </details>`;
}

async function saveManualGeometry() {
  const msg = document.getElementById("heatL2Msg");
  const readNum = (id) => {
    const raw = String(document.getElementById(id)?.value ?? "").trim();
    if (raw === "") return null;
    const n = Number(raw);
    return Number.isFinite(n) ? n : NaN;
  };
  const v = {
    shell: readNum("mgShellId"), od: readNum("mgTubeOd"), wall: readNum("mgWall"),
    len: readNum("mgLength"), passes: readNum("mgPasses"), count: readNum("mgCount"),
    pitch: readNum("mgPitch"), baffle: readNum("mgBaffle"), area: readNum("mgArea"),
  };
  const required = [
    ["壳内径", v.shell], ["管外径", v.od], ["管壁厚", v.wall],
    ["管长", v.len], ["管程数", v.passes], ["管根数", v.count],
  ];
  for (const [label, val] of required) {
    if (!(val > 0)) {
      if (msg) msg.textContent = `请填写有效的${label}(大于 0 的数字)`;
      return;
    }
  }
  if (!Number.isInteger(v.passes) || !Number.isInteger(v.count)) {
    if (msg) msg.textContent = "管程数与管根数必须是整数";
    return;
  }
  if (2 * v.wall >= v.od) {
    if (msg) msg.textContent = "管壁厚过大:须满足 2×壁厚 < 管外径(保证管内径大于 0)";
    return;
  }
  if (v.pitch !== null && v.pitch <= v.od) {
    if (msg) msg.textContent = "管心距须大于管外径,或留空按默认估算";
    return;
  }
  if ((v.baffle !== null && v.baffle <= 0) || (v.area !== null && v.area <= 0)) {
    if (msg) msg.textContent = "折流板间距与公称面积须大于 0,或留空自动估算";
    return;
  }
  const values = {
    geom_source: "manual",
    std_row_key: null,
    geom_shell_id_mm: v.shell,
    geom_tube_od_mm: v.od,
    geom_tube_wall_mm: v.wall,
    geom_tube_length_mm: v.len,
    geom_tube_passes: v.passes,
    geom_tube_count: v.count,
    geom_tube_pitch_mm: v.pitch,
    geom_arrangement: document.getElementById("mgArr")?.value || "triangular",
    geom_baffle_spacing_mm: v.baffle,
    area_nominal_m2: v.area,
  };
  try {
    if (msg) msg.textContent = "正在保存并校核自定义尺寸…";
    await apiPost(`/api/cases/${state.current?.id}/heat/${encodeURIComponent(currentRow.block)}/design`, values);
    renderL2(await loadDetail(currentRow.block));
    await refreshLeftTable();
  } catch (err) {
    const el = document.getElementById("heatL2Msg");
    if (el) el.textContent = `保存自定义尺寸失败:${err.message}`;
  }
}

async function refreshLeftTable() {
  try {
    cache.rows = null;
    const data = await loadHeat(true);
    const row = data.rows.find((r) => r.block === currentRow?.block);
    if (!row) return;
    currentRow = row;
    renderHeatTable(row);
    const hint = document.getElementById("heatHint");
    if (hint) hint.textContent = heatSourceText(row);
  } catch (_) {
    // 左侧列表刷新失败不影响已经保存成功的 L2 几何结果
  }
}

async function clearGeometry() {
  const values = {
    geom_source: null,
    std_row_key: null,
    area_nominal_m2: null,
    geom_shell_id_mm: null,
    geom_shell_od_mm: null,
    geom_tube_od_mm: null,
    geom_tube_wall_mm: null,
    geom_tube_length_mm: null,
    geom_tube_passes: null,
    geom_tube_pitch_mm: null,
    geom_tube_count: null,
    geom_arrangement: null,
    geom_baffle_spacing_mm: null,
  };
  try {
    await apiPost(`/api/cases/${state.current?.id}/heat/${encodeURIComponent(currentRow.block)}/design`, values);
    renderL2(await loadDetail(currentRow.block));
    await refreshLeftTable();
  } catch (err) {
    document.getElementById("heatL2Msg").textContent = `清除失败:${err.message}`;
  }
}


/* --------------------------------------------------------- 默认参数库 */

const CONFIG_TABS = {
  fouling: {
    label: "污垢热阻",
    hint: "单位 m²·K/W;仅改数值,不改键名。",
    fields: [["value", "热阻 m²·K/W", "number"]],
  },
  "u-reference": {
    label: "经验 U 区间",
    hint: "单位 W/(m²·K);U 取值须在下限与上限之间。",
    fields: [
      ["min", "U 下限", "number"],
      ["default", "U 取值", "number"],
      ["max", "U 上限", "number"],
    ],
  },
  "utility-presets": {
    label: "公用工程预设",
    hint: "单位 ℃;相态决定温差是否按恒温相变(温差为 0)处理。",
    fields: [
      ["label", "名称", "text"],
      ["t_in_c", "进口 ℃", "number"],
      ["t_out_c", "出口 ℃", "number"],
      ["phase", "相态", "phase"],
    ],
  },
};

const PHASES = [
  ["condensing", "冷凝(等温)"],
  ["boiling", "沸腾(等温)"],
  ["liquid", "液相升温"],
  ["gas", "气相降温"],
];

function configModal() {
  return document.getElementById("heatConfigPanel");
}

function closeConfigEditor() {
  configModal()?.classList.add("hidden");
}

function renderConfigEditor(message = "") {
  const cfg = cache.config || {};
  const tab = CONFIG_TABS[configTab];
  const block = cfg[configTab] || { data: {}, source: "builtin" };
  const rows = Object.entries(block.data || {});
  const source = block.source === "user" ? "用户覆盖" : "内置默认";
  const cells = rows.map(([key, row]) => {
    const inputs = tab.fields.map(([field, label, type]) => {
      const value = row[field];
      if (type === "phase") {
        const opts = PHASES.map(([k, v]) =>
          `<option value="${k}"${k === value ? " selected" : ""}>${v}</option>`).join("");
        return `<td><label class="heat-cfg-label">${label}</label><select data-key="${esc(key)}" data-field="${field}">${opts}</select></td>`;
      }
      return `<td><label class="heat-cfg-label">${label}</label>`
        + `<input data-key="${esc(key)}" data-field="${field}" type="${type}"`
        + `${type === "number" ? ' step="any"' : ""} value="${esc(value)}"></td>`;
    }).join("");
    return `<tr><td class="name">${esc(key)}</td>${inputs}</tr>`;
  }).join("");
  const tabs = Object.entries(CONFIG_TABS).map(([key, item]) =>
    `<button type="button" class="heat-cfg-tab${key === configTab ? " active" : ""}" data-tab="${key}">${item.label}</button>`).join("");

  configModal().innerHTML = `
    <div class="heat-config-card" role="document">
      <header class="heat-config-head">
        <div>
          <h3>参数预设(默认参数库)</h3>
          <p class="muted">当前「${tab.label}」:${source}。保存写入 data/config,仅覆盖本页。</p>
        </div>
        <button type="button" class="close" id="heatConfigClose" title="关闭" aria-label="关闭换热配置"><svg class="ico"><use href="#i-close"/></svg></button>
      </header>
      <div class="heat-cfg-tabs">${tabs}</div>
      <p class="muted heat-note">${tab.hint}</p>
      <div class="table-wrap small heat-cfg-wrap">
        <table class="heat-cfg-table"><thead><tr><th>键</th>${tab.fields.map(([, l]) => `<th>${l}</th>`).join("")}</tr></thead>
        <tbody>${cells || '<tr><td colspan="9" class="muted">当前配置无条目</td></tr>'}</tbody></table>
      </div>
      <p id="heatConfigMsg" class="muted">${esc(message)}</p>
      <div class="heat-config-actions">
        <button type="button" class="btn primary" id="heatConfigSave">保存本页</button>
        <button type="button" class="btn" id="heatConfigReset">恢复本页内置默认</button>
      </div>
    </div>`;
  configModal().classList.remove("hidden");
  document.getElementById("heatConfigClose").addEventListener("click", closeConfigEditor);
  configModal().addEventListener("click", (event) => {
    if (event.target === configModal()) closeConfigEditor();
  });
  configModal().querySelectorAll(".heat-cfg-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      configTab = btn.dataset.tab;
      renderConfigEditor();
    });
  });
  document.getElementById("heatConfigSave").addEventListener("click", saveConfigTab);
  document.getElementById("heatConfigReset").addEventListener("click", resetConfigTab);
}

function collectConfig() {
  const block = cache.config?.[configTab];
  const tab = CONFIG_TABS[configTab];
  if (!block) throw new Error("配置未载入");
  const data = {};
  for (const [key, row] of Object.entries(block.data || {})) {
    const next = { ...row };
    for (const [field, , type] of tab.fields) {
      const input = configModal().querySelector(`[data-key="${CSS.escape(key)}"][data-field="${field}"]`);
      if (!input) continue;
      if (type === "number") {
        if (input.value.trim() === "") throw new Error(`${key}.${field} 不能为空`);
        next[field] = Number(input.value);
      } else {
        next[field] = input.value;
      }
    }
    data[key] = next;
  }
  return data;
}

async function refreshConfigAfter(message) {
  cache.config = await api("/api/heat-config");
  if (currentRow) renderHeatForm(currentRow);
  renderConfigEditor(message);
}

async function saveConfigTab() {
  const msg = document.getElementById("heatConfigMsg");
  try {
    const data = collectConfig();
    await apiPost("/api/heat-config", { name: configTab, data });
    await refreshConfigAfter(`已保存 ${CONFIG_TABS[configTab].label}`);
  } catch (err) {
    msg.textContent = `保存失败:${err.message}`;
  }
}

async function resetConfigTab() {
  const msg = document.getElementById("heatConfigMsg");
  try {
    await apiDelete(`/api/heat-config?name=${encodeURIComponent(configTab)}`);
    await refreshConfigAfter(`已恢复 ${CONFIG_TABS[configTab].label} 的内置默认`);
  } catch (err) {
    msg.textContent = `恢复失败:${err.message}`;
  }
}

function openConfigEditor() {
  if (!cache.config) {
    api("/api/heat-config").then((cfg) => {
      cache.config = cfg;
      renderConfigEditor();
    }).catch((err) => {
      configModal().innerHTML = `<div class="heat-config-card"><p>读取配置失败:${esc(err.message)}</p></div>`;
      configModal().classList.remove("hidden");
    });
  } else {
    renderConfigEditor();
  }
}

export function clearHeatCache({ closeDrawers = true } = {}) {
  cache.caseId = null;
  cache.rows = null;
  if (closeDrawers) closeDataDrawers({ restore: true });
}

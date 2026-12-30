/* Casebook 视图 · 厂商曲线库选泵面板(兼容中联泵业官网选型数据 CSV / XLSX)

只依赖 download.js、lib/core 与 lib/store(单向 import,不反向 import pump.js)。
支持导入:
  * 中联泵业官网导出的选型数据 CSV / XLSX(12 列性能点表,含单点规格与 2~3 点曲线);
  * 通用单曲线 CSV(模板格式)。
匹配后点「填入台账」只就地回填上方表单并注明来源(中联数据注明「选型来自中联泵业官网」),
是否写库由用户点「保存台账」确认。
*/

import { saveFromUrl } from "../download.js";
import { api, apiDelete, apiPost, esc, fmt } from "../lib/core.js";
import { state } from "../lib/store.js";

const VERDICT = {
  ok: ["优选", "ok"],
  reference: ["参考", "warn"],
  fail: ["不适用", "err"],
};

function vBadge(verdict) {
  const [text, cls] = VERDICT[verdict] || ["未判定", "warn"];
  return `<span class="badge ${cls}">${text}</span>`;
}

function readFileB64(file) {
  return file.arrayBuffer().then((buf) => {
    const bytes = new Uint8Array(buf);
    let bin = "";
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
    }
    return btoa(bin);
  });
}

function isZlMatch(data) {
  return Boolean(data && data.source_kind === "zhonglian");
}

function statusText(st) {
  if (!st || !st.available) {
    return "本地曲线库为空:可直接导入中联泵业官网选型表(CSV / XLSX)或通用曲线 CSV,导入后按当前泵工作点自动匹配。";
  }
  const src = st.source_kind === "zhonglian" ? "中联泵业官网数据" : esc(st.source_name || "curve-catalog.csv");
  const skip = st.skipped_count ? ` · 跳过/合并 ${st.skipped_count} 行` : "";
  const when = st.builtin
    ? "内置预置(未导入时默认使用,可导入自定义表替换或清空)"
    : `导入于 ${esc(st.imported_at || "—")}`;
  return `数据源:${src} · ${st.curve_count} 组型号规格 / ${st.row_count} 行原始数据${skip} · ${when}`;
}

function matchHtml(data) {
  if (!data) return '<p class="muted">正在匹配…</p>';
  if (!data.available) return '<p class="muted">导入中联选型表(CSV / XLSX)或曲线 CSV 后,这里会按当前泵的设计扬程与有效 NPSHₐ 自动匹配。</p>';
  const isZl = isZlMatch(data);
  const d = data.duty || {};
  const headNote = data.basis?.head_used_note
    ? `<br><span class="muted">${esc(data.basis.head_used_note)}</span>` : "";
  const headLine = `<p class="pump-design-note">目标点:Q = ${fmt(d.flow_m3h, 2)} m³/h · 计算扬程 ${fmt(d.design_head_m, 2)} m ×(1+裕量 ${fmt(d.head_margin, 2)}) = ${fmt(d.target_head_m, 2)} m · 有效 NPSHₐ = ${fmt(d.npsh_a_m, 2)} m(余量要求 ${fmt(d.npsh_margin_m, 2)} m)${headNote}</p>`;
  const srcBanner = isZl
    ? '<p class="pump-design-note"><b>选型来源:中联泵业官网</b>(本地导入样本数据;填入台账自动在备注注明来源)。单点规格按标称流量窗口匹配;悬停判定徽标查看校核与风险说明。</p>'
    : "";
  const list = data.candidates || [];
  if (!data.ok) {
    return `${headLine}${srcBanner}<p class="pump-design-note">${esc(data.note || "无法匹配")}</p>`;
  }
  if (!list.length) {
    return `${headLine}${srcBanner}<p class="pump-design-note">${esc(data.note || "流量未落在样本区间内")}</p>`;
  }
  const rows = list.map((c, i) => {
    const fillBtn = c.verdict !== "fail"
      ? `<button class="link-btn" type="button" data-cat-fill="${i}">填入台账</button>`
      : '<span class="muted">—</span>';
    const linkBtn = c.source_url && /^https?:\/\//i.test(c.source_url)
      ? `<button class="link-btn cat-link-btn" type="button" data-cat-url="${esc(c.source_url)}" title="打开厂商官网详情页">官网↗</button>`
      : "";
    const rpmText = c.rpm != null ? `${Number(c.rpm)} rpm · ` : "";
    const modeText = c.point_mode === "single" ? "单点" : "曲线";
    const subText = c.series ? `${esc(c.series)} · ${rpmText}${modeText}` : `${rpmText}${modeText}规格`;
    const title = (c.reasons || []).join("；");
    return `<tr data-cat-key="${esc(c.key || "")}">
      <td class="name" title="${esc(c.label || c.model_no || "")}"><div class="cat-name-line"><span class="cat-model-no">${esc(c.model_no || c.label)}</span><span class="muted cat-series-inline">${subText}</span>${linkBtn}</div></td>
      <td class="num" title="样本/曲线扬程 ${fmt(c.head_curve_m, 1)} m">${fmt(c.head_curve_m, 1)}</td>
      <td class="num">${fmt(c.head_surplus_pct, 1)}</td>
      <td class="num">${fmt(c.eff_pct, 1)}</td>
      <td class="num">${fmt(c.npshr_m, 2)}</td>
      <td class="num">${fmt(c.shaft_kw, 2)}</td>
      <td class="num" title="${esc(c.motor_source || "")}">${fmt(c.motor_kw_suggested, 1)}</td>
      <td title="${esc(title)}">${vBadge(c.verdict)}</td>
      <td>${fillBtn}</td>
    </tr>`;
  }).join("");
  const summary = data.note
    ? `<p class="pump-design-note">${esc(data.note)}</p>`
    : "";
  return `${headLine}${srcBanner}
    <div class="table-wrap pump-catalog-wrap"><table class="pump-catalog-table">
      <thead><tr><th scope="col">型号 / 系列</th><th scope="col">扬程 m</th><th scope="col">富余 %</th>
        <th scope="col">效率 %</th><th scope="col">NPSHᵣ m</th><th scope="col">轴功率 kW</th>
        <th scope="col">配套电机 kW</th><th scope="col">判定</th><th scope="col">操作</th></tr></thead>
      <tbody>${rows}</tbody></table></div>${summary}`;
}

export function renderPumpCatalogPanel(row, { onFill } = {}) {
  const box = document.getElementById("pumpCatalogBox");
  if (!box || !row) return;
  let lastMatch = null;

  box.innerHTML = `
    <div class="pump-block-head" title="选型库按当前本地工况库保存;不自动上传任何数据,不随公开仓库分发商业型谱">
      <span class="pump-block-title">厂商曲线库选型</span>
      <button class="link-btn" id="pumpCatTplBtn" type="button">下载 CSV 模板</button>
    </div>
    <p class="pump-design-note" id="pumpCatStatus">正在读取选型库状态…</p>
    <div class="pump-design-actions pump-cat-toolbar">
      <label>手工流量 m³/h <input class="pump-design-input" id="pumpCatFlow" type="number" step="any" min="0" placeholder="默认泵流量"></label>
      <label>设计扬程 m <input class="pump-design-input" id="pumpCatHead" type="number" step="any" min="0" placeholder="默认设计扬程"></label>
      <label>扬程裕量 <input class="pump-design-input" id="pumpCatHm" type="number" step="0.05" min="0" max="0.5" value="0.10"></label>
      <button class="link-btn" id="pumpCatMatchBtn" type="button">重新匹配</button>
      <button class="link-btn" id="pumpCatImportBtn" type="button">导入 CSV / XLSX</button>
      <input id="pumpCatFile" type="file" accept=".csv,.xlsx,text/csv" class="hidden">
      <button class="link-btn" id="pumpCatClearBtn" type="button">清空曲线库</button>
      <span class="muted" id="pumpCatMsg"></span>
    </div>
    <div id="pumpCatResults"><p class="muted">正在匹配…</p></div>`;

  const msg = () => document.getElementById("pumpCatMsg");
  const say = (text) => {
    const el = msg();
    if (el) el.textContent = text;
  };

  const runMatch = async () => {
    const params = new URLSearchParams();
    const fv = document.getElementById("pumpCatFlow")?.value;
    const hv = document.getElementById("pumpCatHead")?.value;
    const hm = document.getElementById("pumpCatHm")?.value;
    if (fv !== undefined && fv !== "") params.set("flow_m3h", fv);
    if (hv !== undefined && hv !== "") params.set("design_head_m", hv);
    if (hm !== undefined && hm !== "") params.set("head_margin", hm);
    if (!params.has("limit")) params.set("limit", "8");
    const qs = params.toString();
    const url = `/api/cases/${state.current?.id}/pumps/${encodeURIComponent(row.name)}/catalog-match${qs ? `?${qs}` : ""}`;
    const data = await api(url);
    lastMatch = data;
    const target = document.getElementById("pumpCatResults");
    if (!target) return;
    target.innerHTML = matchHtml(data);
    target.querySelectorAll("[data-cat-url]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const u = btn.dataset.catUrl;
        if (u && typeof window !== "undefined" && typeof window.open === "function") window.open(u);
      });
    });
    target.querySelectorAll("[data-cat-fill]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = lastMatch?.candidates?.[Number(btn.dataset.catFill)];
        if (!item || typeof onFill !== "function") return;
        const isZl = isZlMatch(lastMatch);
        const note = isZl
          ? `选型来自中联泵业官网${item.series ? `(${item.series})` : ""}；样本点 Q=${item.sample_flow_m3h} m³/h、H=${item.head_curve_m} m、效率 ${item.eff_pct ?? "—"}%、轴功率 ${item.shaft_kw ?? "—"} kW`
          : `曲线库匹配:${item.label || item.model_no},曲线效率 ${item.eff_pct ?? "—"}%`;
        const patch = {
          model_no: item.model_no,
          note: note.slice(0, 190),
        };
        if (isZl) {
          const pname = item.series || item.product_type;
          if (pname) patch.pump_name = pname;
        }
        if (item.npshr_m != null) patch.npshr_m = item.npshr_m;
        if (item.motor_kw_suggested != null) patch.motor_kw = item.motor_kw_suggested;
        onFill(patch);
        say(isZl
          ? `已填入 ${item.model_no}(选型来自中联泵业),核对上方台账后点「保存台账」入库`
          : `已填入 ${item.label || item.model_no},核对上方台账后点「保存台账」入库`);
      });
    });
  };

  const refreshAll = async () => {
    const st = await api("/api/pump-catalog");
    const stEl = document.getElementById("pumpCatStatus");
    if (stEl) stEl.textContent = statusText(st);
    await runMatch();
  };

  document.getElementById("pumpCatTplBtn")?.addEventListener("click", async () => {
    const url = "/api/pump-catalog-template";
    say("正在生成 CSV 模板…");
    try {
      const saved = await saveFromUrl(url);
      if (saved) {
        if (saved.ok !== false) say("模板已保存到 data/exports/(文件夹已打开)");
        else say(`模板下载失败:${saved.error || "未知原因"}`);
        return;
      }
      window.location.href = url;
      say("已开始下载模板,请留意浏览器下载栏");
    } catch (err) {
      say(`模板下载失败:${err?.message || err}`);
    }
  });
  document.getElementById("pumpCatMatchBtn")?.addEventListener("click", () => {
    runMatch().catch((err) => say(`匹配失败:${err?.message || err}`));
  });
  document.getElementById("pumpCatImportBtn")?.addEventListener("click", () => {
    document.getElementById("pumpCatFile")?.click();
  });
  document.getElementById("pumpCatFile")?.addEventListener("change", async (e) => {
    const file = e.target.files && e.target.files[0];
    if (!file) return;
    say(`正在解析并导入 ${file.name}…`);
    try {
      const b64 = await readFileB64(file);
      const st = await apiPost("/api/pump-catalog", { file_b64: b64, filename: file.name });
      const skip = st.skipped_count ? `,跳过/合并 ${st.skipped_count} 行` : "";
      say(`导入成功:${st.curve_count} 组型号规格(原始 ${st.row_count} 行${skip})`);
      await refreshAll();
    } catch (err) {
      say(`导入失败:${err?.message || err}`);
    } finally {
      e.target.value = "";
    }
  });
  document.getElementById("pumpCatClearBtn")?.addEventListener("click", async () => {
    const ask = typeof window !== "undefined" && typeof window.confirm === "function"
      ? window.confirm("确定清空当前工况库里的厂商选型库吗?(不影响已保存台账)")
      : true;
    if (!ask) return;
    try {
      await apiDelete("/api/pump-catalog");
      say("选型库已清空");
      await refreshAll();
    } catch (err) {
      say(`清空失败:${err?.message || err}`);
    }
  });

  Promise.resolve().then(refreshAll).catch((err) => {
    say(`选型库不可用:${err?.message || err}`);
  });
}

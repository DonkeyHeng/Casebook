/* 管道页单元格格式化、可见行筛选与结果映射纯逻辑。 */

import { PIPE_PHASE_TEXT, PIPE_PRESSURE_UNITS, pipeState } from "./pipe-base.js";
import { esc, fmt } from "../lib/core.js";
import { state } from "../lib/store.js";

export function pipeOptionsDrift(sent, got) {
  if (!got) return null;
  const v = got.velocity || {};
  const pairs = [
    ["液相", sent.liquid, v.liquid], ["气相", sent.gas, v.gas],
    ["两相", sent.two, v.two], ["泵入口", sent.pump_inlet, v.pump_inlet],
    ["系数", sent.factor, got.pressure_factor], ["下限", sent.floor, got.pressure_floor_mpa],
    ["DN 上限", sent.max_dn, got.max_dn],
  ];
  const diff = pairs.filter(([, a, b]) => b !== undefined && Math.abs(Number(a) - Number(b)) > 1e-9);
  return diff.length ? diff : null;
}

export function pipeStreamIndex() {
  const map = new Map();
  (state.streams || []).forEach((s) => map.set(s.name, s));
  return map;
}

export function pipeFindingMap() {
  const map = new Map();
  const v = pipeState.data && pipeState.data.validation;
  ((v && v.findings) || []).forEach((f) => {
    if (!map.has(f.stream)) map.set(f.stream, []);
    map.get(f.stream).push(f);
  });
  return map;
}

export function pipeVelocity(row) {
  if (!row.od_mm || !row.wall_mm || !row.vol_flow_m3h) return null;
  const id = row.od_mm - 2 * row.wall_mm;
  if (id <= 0) return null;
  const area = Math.PI * Math.pow(id / 1000, 2) / 4;
  return (row.vol_flow_m3h / 3600) / area;
}

export function pipePressure(valueMpa) {
  if (valueMpa === null || valueMpa === undefined) return "—";
  const u = PIPE_PRESSURE_UNITS[pipeState.view.unit] || PIPE_PRESSURE_UNITS.kpa;
  return fmt(valueMpa * u.factor, u.digits);
}

export function pipeUnitLabel() {
  return (PIPE_PRESSURE_UNITS[pipeState.view.unit] || PIPE_PRESSURE_UNITS.kpa).label;
}

export function pipeColLabel(col) {
  if (col.key === "pressure" || col.key === "design_pressure_mpa"
      || col.key === "test_pressure_mpa") {
    return `${col.label} ${pipeUnitLabel()}`;
  }
  return col.label;
}

export function pipePressureTitle(row) {
  const bits = [];
  if (row.vacuum) bits.push("真空流股:内压按最小标准壁厚,外压 0.1 MPa 另行校核");
  if (row.gauge_pressure_mpa !== null && row.gauge_pressure_mpa !== undefined) {
    bits.push(`表压 ${pipePressure(row.gauge_pressure_mpa)} ${pipeUnitLabel()}`);
  }
  if (row.design_pressure_mpa !== null && row.design_pressure_mpa !== undefined) {
    bits.push(`设计 ${pipePressure(row.design_pressure_mpa)} ${pipeUnitLabel()}`);
    if (Math.abs(row.design_pressure_mpa - pipeState.params.floor) < 1e-9) {
      bits.push(`已钳制至下限 ${fmt(pipeState.params.floor, 2)} MPa`);
    }
  }
  if (row.test_note) bits.push(row.test_note);
  return bits.join(";");
}

export function pipeFindingChips(list) {
  if (!list.length) return '<span class="muted">—</span>';
  return list.map((f) => `<span class="badge ${f.level === "error" ? "err" : "warn"} pipe-chip"`
    + ` data-stream="${esc(f.stream)}" title="${esc(f.code + " " + f.message)}"`
    + `>${esc(f.code)}</span>`).join(" ");
}

export function pipeLine(row) {
  return (pipeState.data && pipeState.data.pump_lines
    && pipeState.data.pump_lines[row.stream]) || null;
}

export function pipeLineInput(row, field, value, placeholder = "") {
  const shown = value === null || value === undefined ? "" : value;
  return `<input class="pipe-line-input" type="number" step="any" inputmode="decimal"
    data-stream="${esc(row.stream)}" data-field="${field}"
    value="${esc(shown)}" placeholder="${esc(placeholder)}"
    aria-label="${esc(field)}">`;
}

export function pipeCellValue(row, col, ctx) {
  const s = ctx.streams.get(row.stream) || {};
  const line = pipeLine(row);
  switch (col.key) {
    case "stream": return esc(row.stream);
    case "temperature": return fmt(s.temperature_c, 2);
    case "pressure": return pipePressure(
      s.pressure_bar === undefined || s.pressure_bar === null ? null : s.pressure_bar / 10,
    );
    case "phase": {
      const text = PIPE_PHASE_TEXT[row.phase] || "—";
      const tip = row.phase === "two" ? "气液共存:需专项核算" : "";
      return `<span class="badge idle" title="${tip}">${text}</span>`;
    }
    case "vol_flow": return fmt(row.vol_flow_m3h, 2);
    case "velocity": return fmt(pipeVelocity(row), 2);
    case "dn": {
      if (!line) {
        if (row.dn !== null && row.dn !== undefined) return `DN${row.dn}`;
        if (row.spec_source === "custom" && row.od_mm) return `Φ${fmt(row.od_mm, 1)}`;
        return "—";
      }
      const manual = line.dn_source === "manual" || line.dn_source === "custom";
      const text = line.dn !== null && line.dn !== undefined
        ? `DN${line.dn}`
        : (line.dn_source === "custom" && line.od_mm ? `Φ${fmt(line.od_mm, 1)}` : "—");
      const label = line.dn_source === "custom" ? "自定义" : "人工";
      return `${text}${manual ? ` <span class="badge warn" title="${label}规格:已冻结,不随管道页参数变化">${label}</span>` : ""}`;
    }
    case "pump_side": {
      if (!line) return '<span class="muted">—</span>';
      const side = line.role === "discharge" ? "排出" : "吸入";
      return `<span title="${esc(line.pump || "")}">${side}<span class="muted"> · ${esc(line.pump || "")}</span></span>`;
    }
    case "line_l":
      return line
        ? pipeLineInput(row, "l_m", line.run && line.run.l_m, "未填")
        : '<span class="muted">—</span>';
    case "line_zeta":
      return line
        ? pipeLineInput(row, "zeta_sum", line.run && line.run.zeta_sum, "未填")
        : '<span class="muted">—</span>';
    case "line_mu":
      return line
        ? pipeLineInput(row, "mu_cp", line.run && line.run.mu_cp, fmt(line.mu_cp, 4))
        : '<span class="muted">—</span>';
    case "line_hf": {
      if (!line) return '<span class="muted">—</span>';
      if (line.hf_m === null || line.hf_m === undefined) {
        return `<span class="muted" title="${esc((line.missing || []).join("、"))}">缺 ${
          esc((line.missing || []).slice(0, 2).join("、"))}</span>`;
      }
      return `<span title="u=${fmt(line.u_ms, 2)} m/s · Re=${fmt(line.re, 0)} · λ=${fmt(line.lam, 4)}">${fmt(line.hf_m, 3)}</span>`;
    }
    case "material": return esc(row.material || "—");
    case "type": {
      const t = row.pipe_type || "无缝";
      const phi = Number.isFinite(row.weld_joint_factor) ? ` · φ=${fmt(row.weld_joint_factor, 2)}` : "";
      return esc(t) + (t === "焊接" ? `<span class="muted">${phi}</span>` : "");
    }
    case "grade_code": return row.grade_code
      ? `<span class="mono" title="压力代号 + 顺序号 + 材质代号,规则见 docs/pipe-class-codes.md">${esc(row.grade_code)}</span>`
      : '<span class="badge idle">待确认</span>';
    case "findings": return pipeFindingChips(ctx.hits.get(row.stream) || []);
    case "warnings": {
      const list = row.warnings || [];
      if (!list.length) return '<span class="muted">—</span>';
      return `<span title="${esc(list.join("\n"))}">${esc(list[0])}` +
        (list.length > 1 ? ` <span class="muted">+${list.length - 1}</span>` : "") + "</span>";
    }
    case "design_pressure_mpa": return pipePressure(row.design_pressure_mpa);
    case "calc_pressure_mpa": return pipePressure(row.calc_pressure_mpa);
    case "test_pressure_mpa": return pipePressure(row.test_pressure_mpa);
    case "test_pressure_ratio": return fmt(row.test_pressure_ratio, 2);
    default:
      return col.num ? fmt(row[col.key], col.digits ?? 2) : esc(row[col.key] ?? "—");
  }
}

export function pipeCellHtml(row, col, ctx) {
  const list = (ctx.hits.get(row.stream) || []).filter((f) => f.field === col.key);
  const overDn = col.key === "dn" && row.dn !== null && row.dn !== undefined
    && row.dn > pipeState.params.max_dn;
  const hit = list.some((f) => f.level === "error") ? "hit-err"
    : (list.length || overDn) ? "hit-warn" : "";
  const titles = list.map((f) => `${f.code} ${f.message}`);
  if (overDn) titles.push(`DN${row.dn} 超出本期上限 DN${pipeState.params.max_dn},需专项确认`);
  if (col.key === "pressure" || col.key === "design_pressure_mpa") {
    const t = pipePressureTitle(row);
    if (t) titles.push(t);
  }
  if (col.key === "test_pressure_mpa" && row.test_note) titles.push(row.test_note);
  const cls = [col.cls || "", col.num ? "num" : "", col.mono ? "mono" : "", hit]
    .filter(Boolean).join(" ");
  const title = titles.length ? ` title="${esc(titles.join("\n"))}"` : "";
  return `<td class="${cls}"${title}>${pipeCellValue(row, col, ctx)}</td>`;
}

export function pipeVisibleRows(hits) {
  const q = pipeState.view.filter.trim().toLowerCase();
  return ((pipeState.data && pipeState.data.rows) || []).filter((row) => {
    if (q && !String(row.stream).toLowerCase().includes(q)) return false;
    if (!pipeState.view.onlyBad) return true;
    const list = hits.get(row.stream) || [];
    const overDn = row.dn !== null && row.dn !== undefined && row.dn > pipeState.params.max_dn;
    return list.length > 0 || overDn;
  });
}

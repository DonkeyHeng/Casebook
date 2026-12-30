/* 管道等级表弹窗的打开/关闭、焦点恢复、行增删与校验。 */

import { PIPE_CLASS_GRADES } from "./pipe-base.js";
import { api, esc } from "../lib/core.js";

export const modalFocus = { trigger: null };

export function focusIntoModal(modal) {
  if (!modal) return;
  modalFocus.trigger = document.activeElement;
  const first = modal.querySelector("input:not([type=hidden]), select, textarea")
    || modal.querySelector("button, [href]");
  if (first) first.focus();
}

export function restoreModalFocus() {
  const t = modalFocus.trigger;
  modalFocus.trigger = null;
  if (t && typeof t.focus === "function") t.focus();
}

export let pipeClassAutoOpened = false;

export let pipeClassGroups = [];

export function openPipeClass() {
  const modal = document.getElementById("pipeClassModal");
  if (!modal) return;
  modal.classList.remove("hidden");
  showPipeClassError("");
  focusIntoModal(modal);
  document.addEventListener("keydown", pipeClassEsc);
  api("/api/piping-classes").then((data) => {
    const grades = (data && data.grades) || PIPE_CLASS_GRADES;
    const codes = (data && data.material_codes) || {};
    pipeClassGroups = (data && data.groups) || [];
    const defaultSel = document.getElementById("pipeClassDefault");
    if (defaultSel) {
      const defGrade = (data && data.default && data.default.grade) || "";
      defaultSel.innerHTML = '<option value="">(不指定,走页面上的默认管材)</option>'
        + gradeOptionsHtml(grades, codes, pipeClassGroups, { current: defGrade });
      defaultSel.value = defGrade;
    }
    const tbody = document.querySelector("#pipeClassTable tbody");
    if (tbody) tbody.innerHTML = "";
    ((data && data.rules) || []).forEach((rule) => addPipeClassRow(rule, grades, codes));
    if (!((data && data.rules) || []).length) addPipeClassRow({}, grades, codes);
  }).catch((err) => showPipeClassError(`无法读取当前配置:${err.message}`));
}

export function closePipeClass() {
  const modal = document.getElementById("pipeClassModal");
  if (modal) modal.classList.add("hidden");
  document.removeEventListener("keydown", pipeClassEsc);
  restoreModalFocus();
}

export function pipeClassEsc(e) {
  if (e.key === "Escape") closePipeClass();
}

export function showPipeClassError(text) {
  const el = document.getElementById("pipeClassError");
  if (!el) return;
  if (!text) { el.classList.add("hidden"); el.textContent = ""; return; }
  el.classList.remove("hidden");
  el.textContent = text;
}

export function gradeLabel(grade, codes) {
  const info = (codes || {})[grade];
  if (!info) return grade;
  // 只有"推断"和"待定"才加注:常规牌号的类别是查表来的,加代号只会把窄窗口里的下拉撑爆
  if (info.source === "prefix" && info.code) return `${grade} · ${info.code}(推断)`;
  if (!info.code || info.source === "unknown") return `${grade}(类别待定)`;
  return grade;
}

export function gradeOptionsHtml(grades, codes, groups, { current = "", showAll = false } = {}) {
  const opt = (g) =>
    `<option value="${esc(g)}"${g === current ? " selected" : ""}>${esc(gradeLabel(g, codes))}</option>`;
  if (!groups || !groups.length) return (grades || []).map(opt).join("");
  const visible = groups.filter((g) => showAll || g.steel);
  const listed = visible.flatMap((g) => g.grades);
  let html = "";
  if (current && !listed.includes(current)) {
    html += `<optgroup label="当前选择">${opt(current)}</optgroup>`;
  }
  return html + visible
    .map((g) => `<optgroup label="${esc(g.label)}">${g.grades.map(opt).join("")}</optgroup>`)
    .join("");
}

export function addPipeClassRow(rule, grades, codes, groups) {
  const tbody = document.querySelector("#pipeClassTable tbody");
  if (!tbody) return;
  const list = grades || PIPE_CLASS_GRADES;
  const tr = document.createElement("tr");
  tr.innerHTML = `
    <td><input class="pc-prefix" placeholder="如 CW,CWR" value="${esc((rule.stream_prefix || []).join(","))}"></td>
    <td><input class="pc-medium" placeholder="如 PL" value="${esc((rule.medium || []).join(","))}"></td>
    <td><select class="pc-grade">${gradeOptionsHtml(list, codes, groups || pipeClassGroups, {
      current: rule.grade || "",
    })}</select></td>
    <td><input class="pc-c2" type="number" step="0.1" min="0" max="20" value="${rule.corrosion_mm ?? 0}"></td>
    <td><input class="pc-note" placeholder="可选" value="${esc(rule.note || "")}"></td>
    <td><button class="btn pc-del" type="button" title="删除本行" aria-label="删除本行"><svg class="ico"><use href="#i-close"/></svg></button></td>`;
  tr.querySelector(".pc-del").addEventListener("click", () => tr.remove());
  tbody.appendChild(tr);
}

export function collectPipeClass() {
  const rows = [...document.querySelectorAll("#pipeClassTable tbody tr")];
  const rules = rows.map((tr) => {
    const split = (sel) => (tr.querySelector(sel).value || "")
      .split(/[,,\s]+/).map((s) => s.trim()).filter(Boolean);
    return {
      stream_prefix: split(".pc-prefix"),
      medium: split(".pc-medium").map((s) => s.toUpperCase()),
      grade: tr.querySelector(".pc-grade").value,
      corrosion_mm: Number(tr.querySelector(".pc-c2").value || 0),
      note: tr.querySelector(".pc-note").value.trim(),
    };
  }).filter((r) => r.stream_prefix.length || r.medium.length);
  const defaultGrade = document.getElementById("pipeClassDefault").value;
  return { rules, default: defaultGrade ? { grade: defaultGrade, corrosion_mm: 0 } : null };
}

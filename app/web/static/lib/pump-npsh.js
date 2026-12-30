/* 泵的 NPSHₐ 展示口径:与后端 app/design/pump.py、app/values.py 的两相阈值保持一致。
   放在 lib 层供设备表与泵详情共用,避免 table.js ↔ pump.js 循环依赖。 */
import { state } from "./store.js";

const TWO_PHASE_VAP_EPS = 1e-4;   // 与 app/values.py 同一常量

export function pumpNpsh(row) {
  const spec = state.pumpSpec;
  const pv = row.pv_bar;
  if (!spec || pv === null || pv === undefined || Number.isNaN(Number(pv))) return null;
  const vap = row.pump_vap_frac;
  if (vap !== null && vap !== undefined && vap > TWO_PHASE_VAP_EPS) return null;
  if (row.p_in_bar === null || row.p_in_bar === undefined) return null;
  if (!row.rho_kgm3) return null;
  const value = ((row.p_in_bar - Number(pv)) * 1e5) / (row.rho_kgm3 * spec.g);
  return Math.abs(value) < 0.005 ? 0 : value;   // 显示 2 位小数,小于半位就归零
}

/* p_v 来源:读取工况时取 Aspen 泡点压力(aspen);用户改过就是 manual */
export function pvSourceText(row) {
  if (row.pv_bar === null || row.pv_bar === undefined) return "—";
  if (row.pv_source === "aspen") return "Aspen 泡点压力";
  if (row.pv_source === "manual") return "手填";
  return "旧工况未标注";
}

/* 「—」的成因写入悬浮提示,避免用户自行猜测。 */
export function npshWhy(row) {
  if (!state.pumpSpec) return "泵口径常量不可用(后端为旧版本)";
  const vap = row.pump_vap_frac;
  if (vap !== null && vap !== undefined && vap > TWO_PHASE_VAP_EPS) {
    return "进口两相:不计算 NPSHₐ";
  }
  if (row.pv_bar === null || row.pv_bar === undefined) {
    return "缺 p_v:模型未输出泡点压力。补法:新建物性组 Donkey,加 PL、PBUB(bar)、MUMX(cP),在报告选项中选入,重置并运行,再重读工况;或直接在本格手填。";
  }
  return "缺进口压力或密度";
}

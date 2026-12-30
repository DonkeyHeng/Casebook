/* 管道页常量、共享状态 pipeState 与查询/请求助手(无 DOM 副作用)。 */

export const PIPE_DEFAULT_PARAMS = {
  liquid: 1.5, gas: 15, two: 8, pump_inlet: 0.8,
  factor: 1.15, floor: 1.0, max_dn: 1000, material: "S30408",
  pipe_type: "auto", weld_joint_factor: null, static_head: 0, design_pressure: null,
  /* GB 50235-2010 8.6 试压:默认液压、20 ℃、气压未确认、气压不乘温度修正 */
  test_medium: "auto", test_temp: 20, pneumatic_ok: false, pneumatic_corr: false,
  test_pressure: null,
};

export const PIPE_VELOCITY_RANGE = {
  liquid: [1.0, 2.5], gas: [10, 25], two: [5, 10], pump_inlet: [0.5, 1.0],
};

export const PIPE_MATERIAL_FALLBACK = ["S30408", "S31603", "20#", "Q345B"];

export const PIPE_PRESSURE_UNITS = {
  kpa: { label: "kPa", factor: 1000, digits: 2 },
  mpa: { label: "MPa", factor: 1, digits: 3 },
  bar: { label: "bar", factor: 10, digits: 3 },
};

export const PIPE_PHASE_TEXT = { liquid: "液体", gas: "气体", two: "气液共存" };

export const PIPE_CODE_TEXT = {
  V1: "编号口径与 DN 不一致", V2: "实际流速超推荐区间", V3: "所需壁厚超过标准壁厚",
  V4: "等级号压力不足", V5: "两相按单相流速选型", V6: "真空流股(L1E/PN10配级)",
  V7: "超出材料使用温度", V8: "泵出口按泵入口流速", V9: "高温未加保温代号",
  V10: "非标准流水号", V11: "真空 DN≥150 外压失稳需复核", V12: "大口径两相分层流风险",
  V13: "高压不锈钢升 R1E", V15: "缺/非法操作压力", V16: "外压计算温度超 300 ℃",
  V17: "焊接管焊缝系数待确认", V18: "无许用应力,试压未修正",
  V19: "气压超 P_d 0.6 MPa 未确认", V20: "脆性材料严禁气压",
  V21: "试压超屈服,已降压", V22: "试压最低点超常温 PN",
};

export const PIPE_COLUMNS = [
  { key: "stream", label: "流股", cls: "sticky-col pipe-name" },
  { key: "temperature", label: "温度 ℃", num: true, digits: 2 },
  { key: "pressure", label: "压力", num: true },
  { key: "phase", label: "状态" },
  { key: "vol_flow", label: "体积流量 m³/h", num: true, digits: 4 },
  { key: "velocity", label: "流速 m/s", num: true, digits: 2 },
  { key: "dn", label: "公称直径", num: true, cls: "pipe-answer" },
  { key: "pump_side", label: "泵段", group: "calc" },
  { key: "line_l", label: "管长 L m", num: true, group: "calc" },
  { key: "line_zeta", label: "Σζ", num: true, group: "calc" },
  { key: "line_mu", label: "μ cP", num: true, digits: 4, group: "calc" },
  { key: "line_hf", label: "Σhf m", num: true, digits: 3, group: "calc" },
  { key: "wall_mm", label: "壁厚 mm", num: true, digits: 1 },
  { key: "material", label: "管材" },
  { key: "type", label: "类型" },
  { key: "grade_code", label: "等级号", mono: true },
  { key: "findings", label: "校验", cls: "pipe-chips" },
  { key: "warnings", label: "备注" },
  { key: "od_mm", label: "管外径 mm", num: true, digits: 1, group: "calc" },
  { key: "design_pressure_mpa", label: "设计压力", num: true, group: "calc" },
  { key: "calc_pressure_mpa", label: "计算压力（含液柱）", num: true, group: "calc" },
  { key: "design_temp_c", label: "设计温度 ℃", num: true, digits: 2, group: "calc" },
  { key: "stress_mpa", label: "许用应力 MPa", num: true, digits: 1, group: "calc" },
  { key: "t_calc_mm", label: "计算厚度 mm", num: true, digits: 2, group: "calc" },
  { key: "t_required_mm", label: "加裕量后 mm", num: true, digits: 2, group: "calc" },
  { key: "min_wall_mm", label: "最小壁厚下限 mm", num: true, digits: 1, group: "calc" },
  { key: "test_pressure_mpa", label: "试验压力", num: true, group: "calc" },
  { key: "test_pressure_ratio", label: "温度修正比", num: true, digits: 2, group: "calc" },
];

export const PIPE_DEBOUNCE_MS = 350;

export const pipeState = {
  caseId: null,          // 这份结果是哪份工况算的
  settingsCaseId: null,  // 参数已经从库里按模型取过了吗
  params: { ...PIPE_DEFAULT_PARAMS },
  savedParams: { ...PIPE_DEFAULT_PARAMS },
  view: { unit: "mpa", showCalc: false, onlyBad: false, filter: "" },
  data: null,            // 接口返回体
  status: "idle",        // idle / loading / ok / invalid / not-ready / error
  error: "",
  tables: null,          // 三张标准表录入状态
  setup: null,           // 表没录时后端给的补录说明(要哪两份标准、放哪、什么格式)
  tablesLoading: false,
  seq: 0,                // 只认最后一次请求
  loadSeq: 0,            // 参数读取的代际(切工况后旧响应丢弃)
  saveSeq: 0,            // 参数保存的代际(切工况后旧确认/写入作废)
  settingsLoading: false,
  timer: null,
  abort: null,
  lastQuery: null,
  drift: null,
};

export function pipeQuery(params) {
  const q = new URLSearchParams();
  ["liquid", "gas", "two", "pump_inlet", "factor", "floor", "max_dn"].forEach((k) => {
    if (Number.isFinite(params[k])) q.set(k, String(params[k]));
  });
  if (params.material) q.set("material", params.material);
  if (params.pipe_type === "welded") q.set("pipe_type", "welded");
  if (Number.isFinite(params.weld_joint_factor)) {
    q.set("weld_joint_factor", String(params.weld_joint_factor));
  }
  if (Number.isFinite(params.static_head) && params.static_head > 0) {
    q.set("static_head", String(params.static_head));
  }
  if (Number.isFinite(params.design_pressure)) {
    q.set("design_pressure", String(params.design_pressure));
  }
  if (params.test_medium && params.test_medium !== "auto") {
    q.set("test_medium", params.test_medium);
  }
  if (Number.isFinite(params.test_temp)) q.set("test_temp", String(params.test_temp));
  // 两个开关必须显式下发 0/1:不带参数时服务端会沿用已存值,取消勾选就取消不掉
  q.set("pneumatic_ok", params.pneumatic_ok ? "1" : "0");
  q.set("pneumatic_corr", params.pneumatic_corr ? "1" : "0");
  if (Number.isFinite(params.test_pressure)) {
    q.set("test_pressure", String(params.test_pressure));
  }
  return q.toString();
}

export async function pipeFetch(path, signal) {
  const res = await fetch(path, { signal });
  const body = await res.json().catch(() => ({}));
  return { ok: res.ok, status: res.status, body };
}

export const PIPE_PARAM_FIELDS = [
  { id: "ppLiquid", key: "liquid", min: 0.05 },
  { id: "ppGas", key: "gas", min: 0.5 },
  { id: "ppTwo", key: "two", min: 0.5 },
  { id: "ppPumpInlet", key: "pump_inlet", min: 0.05 },
  { id: "ppFactor", key: "factor", min: 1 },
  { id: "ppFloor", key: "floor", min: 0 },
  { id: "ppStaticHead", key: "static_head", min: 0, optional: true },
  { id: "ppDesignPressure", key: "design_pressure", min: 0.01, optional: true },
  { id: "ppTestTemp", key: "test_temp", min: 0 },
  { id: "ppTestPressure", key: "test_pressure", min: 0.01, optional: true },
];

export const PIPE_CLASS_GRADES = ["20#", "Q345A", "Q345B", "S30408", "S31603"];

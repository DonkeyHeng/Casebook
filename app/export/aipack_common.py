"""AI 分析包共用的字段说明、状态文案与单位表常量。"""

from __future__ import annotations

SEVERITY_TEXT = {"ok": "收敛", "warning": "有告警", "error": "有错误", "empty": "没有结果"}


STATUS_TEXT = {0: "正常", 1: "错误", 2: "告警"}


# 状态码含义来自实测(docs/aspen-field-map.md 第 6 节),不是查文档猜的。
# 2026-11-01 修正:PER_ERROR 在"全干净"和"有报错"的模型里都是 1,没有区分度。
CODE_NOTES = {
    "RSTAT": "运行状态。实测一直是 0,对报错不敏感",
    "CVSTAT": "收敛块状态。0=正常,**非 0 才是真出错**",
    "CSSTAT": "计算状态。实测恒为 2,**不代表失败**",
    "UOSSTAT": "单元操作状态。0=正常;1=有模块状态非零(**含告警**)",
    "PPSTAT": "实测恒为 2,**不代表失败**",
    "SENSSTAT": "灵敏度分析状态。实测多为 2 或 0,不代表失败",
    "ITSTAT": "迭代次数(实测多为 4)",
    "PER_ERROR": "**不能当出错计数**:全干净的模型和真有报错的模型都出现 1,仅记录",
}


UNITS = {
    "temperature": "℃",
    "pressure": "bar",
    "mass_flow": "kg/h",
    "mole_flow": "kmol/h",
    "volume_flow": "m³/h",
    "power": "kW",
    "area": "m²",
    "vap_frac": "无量纲 0–1",
}


PACK_VERSION = 3  # 3:泵两侧管段(NPSHa修正 / 吸入排出 DN 与 Σhf);读包脚本按版本判列


BALANCE_TEXT = {
    "ok": "通过",
    "bad": "超差",
    "no_data": "无法校验",
    "skip": "不校验",
}


PUMP_HEADERS = [
    "设备",
    "状态",
    "流量m³/h",
    "扬程m",
    "效率%",
    "轴功率kW",
    "建议电机kW",
    "电机功率口径",
    "进口压力bar",
    "出口压力bar",
    "压升bar",
    "密度kg/m³",
    "粘度cP",
    "进口汽化率",
    "p_v bar",
    "NPSHa m",
    "NPSHa修正 m",
    "吸入DN",
    "吸入Σhf m",
    "排出DN",
    "排出Σhf m",
    "Σhf合计 m",
    "提示原文",
    # 以下追加列与 Excel 泵表的 EXTRA_HEADERS 同源同序
    "进口温度℃",
    "设计扬程m",
    "选型扬程m",
    "NPSH基准",
    "NPSH判定",
    "已选型号",
    "泵名称",
    "台数",
    "主体材质",
    "配套电机kW",
    "NPSHr m",
    "NPSH余量 m",
    "调节阀压降bar",
    "设备压降bar",
    "电机核对",
    "综合核对",
    "综合核对说明",
    "选型备注",
]


#: 换热器 CSV 用英文字段名:这份文件是给 AI/脚本直接读的,不跟界面中文列名绑定。
HEAT_HEADERS = [
    "block",
    "type",
    "service_name",
    "model_code",
    "area_nominal_m2",
    "area_m2",
    "area_required_m2",
    "area_source",
    "tube_count",
    "tube_length_m",
    "tube_od_mm",
    "tube_passes",
    "shell_id_mm",
    "shell_material",
    "tube_material",
    "qty",
    "std_code",
    "u_back_calc_wm2k",
    "u_design_wm2k",
    "u_source",
    "utility_source",
    "utility_t_in_c",
    "utility_t_out_c",
    "tube_fluid",
    "design_p_tube_bar",
    "design_p_shell_bar",
    "design_t_tube_c",
    "design_t_shell_c",
    "fouling_tube",
    "fouling_shell",
    "lmtd_self_c",
    "lmtd_aspen_c",
    "f_factor",
    "verdict",
    "missing",
    "blockers",
    "warnings",
    "source_note",
]


HX_SELECTION_PROMPT = """# 换热器选型提示词(L1)

你拿到的是 Casebook 从 Aspen 工况快照与人工输入拼出的换热器 L1 结果表
`heat_exchangers.csv`。请只在这个范围内回答,不要假装做过 EDR rating。

## 数据边界

- `verdict` 只有 `reference` / `blocked` / `unknown`(Phase 1 不产出 pass/fail)。
  `reference` 是"可参考的简捷结果",不是"合格"。
- `area_source = aspen` 表示面积来自 Aspen 简捷设计里假设的 U 推算,不是 rating 结果。
- `utility_source = aspen` 才是公用工程节点实测温度;`preset` / `manual` 是界面预设或手填。
- 空单元格是"未取得",不是 0;不要用 0 代替,也不要自行补假设值。
- `blocked` 行先解释 `blockers` 里的边界原因;`unknown` 行先列出缺哪些字段。

## 回答格式

1. 先按 `verdict` 分组,给出每台一句话结论(参考 / 缺数据 / 已拦截)。
2. 给出面积、U、ΔTm、公用工程的来源,并明确指出哪些是假设值。
3. 需要补的数据列成清单(对应 `missing` 与 `blockers`),不要编数值。
4. 明确写出"下一步需要 EDR rating 才能给合格结论"。
"""

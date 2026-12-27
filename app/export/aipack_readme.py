"""AI 分析包 README、字段口径与换热器选型提示正文构建器。"""

from __future__ import annotations

import time

from .aipack_common import (
    CODE_NOTES,
    PACK_VERSION,
    SEVERITY_TEXT,
    STATUS_TEXT,
)
from .aipack_csv import (
    _json,  # noqa: F401
    has_pumps,
)


def _md_bytes(text: str) -> bytes:
    return text.encode("utf-8")


def _cell(text) -> str:
    """Markdown 表格里的单元格:竖线会破表,换行会破表。"""
    return str(text if text is not None else "").replace("|", "\\|").replace("\n", " ")


def _readme_units(w, blocks) -> None:
    """README - _readme_units"""
    w("## 3. 单位约定")
    w("")
    w("所有数值已经换算到固定单位,不要按原始单位理解:")
    w("")
    w("| 量 | 单位 | 列名 |")
    w("| --- | --- | --- |")
    w("| 温度 | ℃ | `温度℃` / `顶温℃` / `底温℃` |")
    w("| 压力 | bar | `压力bar` |")
    w("| 质量流量 | kg/h | `质量流量kg/h` |")
    w("| 摩尔流量 | kmol/h | `摩尔流量kmol/h` |")
    w("| 体积流量 | m³/h | `体积流量m³/h` |")
    w("| 热负荷 / 功率 | kW | `热负荷kW` / `功率kW` |")
    w("| 换热面积 | m² | `换热面积m²` |")
    w("| 汽化率 | 无量纲 0–1 | `汽化率` |")
    w("| 质量焓 | kJ/kg | `质量焓kJ/kg`(`HMX_MASS` 的 `MIXED`) |")
    w("| 摩尔焓 | kJ/kmol | `摩尔焓kJ/kmol`(`HMX` 的 `MIXED`) |")
    w("| 能量流(m·h) | kW | `能量流kW`(`HMX_FLOW` 的 `MIXED`),**可直接相加** |")
    w("")
    w("为什么必须换算:Aspen 的单位跟着模型的单位集走(本机 `METCBAR`),")
    w("同一个「热负荷」在不同模块可能给 `cal/sec`,泵却给 `kW`,直接并排会误判。")
    w("原始值与原始单位同时保留在 `streams.csv` / `blocks.csv` 的最后一列(JSON),可逐条核对。")
    w("单位不认识时该数值**留空**,程序不猜。")
    w("")
    w("> 塔剖面里的 `液流量(模型单位)` / `气流量(模型单位)` 是 Aspen 的原始数值,")
    w("> 没有统一换算(不同单位集下含义不同),使用时以相对变化为主。")
    w("")


def _readme_fields(w, blocks, composition, connections) -> None:
    """README - _readme_fields"""
    w("## 4. 字段含义")
    w("")
    w("### 4.1 `streams.csv` —— 流股")
    w("")
    w("| 列 | 含义 |")
    w("| --- | --- |")
    w("| 流股 | Aspen 里的流股 ID(用户自己起的名字) |")
    w("| 温度℃ | 出口温度(`RES_TEMP`) |")
    w("| 压力bar | 出口压力(`RES_PRES`) |")
    w("| 质量流量kg/h | `RES_MASSFLOW` |")
    w("| 摩尔流量kmol/h | `RES_MOLEFLOW` |")
    w("| 汽化率 | `RES_VFRAC`,0=全液相,1=全气相 |")
    w("| 体积流量m³/h | `RES_VOLFLOW` |")
    w("| 质量焓kJ/kg | 焓按质量算(`HMX_MASS` 的子节点 `MIXED`),含 Aspen 的任意参考态 |")
    w("| 摩尔焓kJ/kmol | 焓按摩尔算(`HMX` 的子节点 `MIXED`) |")
    w("| 能量流kW | **m·h**,`HMX_FLOW` 的子节点 `MIXED`;做焓平衡就用它:ΔH = Σ出 − Σ入 |")
    w("| 原始数据 | 原始值与单位,JSON |")
    w("")
    w("### 4.2 `blocks.csv` —— 单元设备")
    w("")
    w("| 列 | 含义 |")
    w("| --- | --- |")
    w("| 设备 | 模块名 |")
    w("| 类型 | `Heater` / `Pump` / `RadFrac` / `HeatX` / `Mixer` … |")
    w("| 状态码 / 状态 | 模块自身状态:`0`=正常、`1`=错误、`2`=告警 |")
    w("| 热负荷kW | 按 `QCALC` → `QNET` → `HX_DUTY` 取第一个有值的字段 |")
    w("| 功率kW | 泵/压缩机轴功率(`BRAKE_POWER` / `ELEC_POWER`) |")
    w("| 换热面积m² | `HX_AREAC` |")
    w("| 理论级数 | 塔的 `NSTAGE`(输入) |")
    w("| 顶温℃ / 底温℃ | 塔的第一级 / 最后一级温度 |")
    w("| ΔH kW | 焓平衡:ΔH = Σ出 − Σ入(流股 `能量流kW`)。正=放热/失焓,负=吸热/得焓 |")
    w(
        "| 参照kW | 对照值:`热负荷kW`(Heater/Flash2)、`功率kW`(泵/压缩机)、`0`(绝热设备)、"
        "换热器按冷侧 `HX_DUTY` |"
    )
    w("| 焓平衡 | `通过` / `超差` / `无法校验`(缺流股焓值或参照值)/ `不校验`(塔、反应器) |")
    w("| 平衡说明 | 差值、容差、比值等人话;超差时先看这一列 |")
    w("| 提示原文 | Aspen 的 `BLKMSG` 原文(英文),空=没报错 |")
    w("")
    w("### 4.2.1 焓平衡判定的口径")
    w("")
    w("| 设备 | 参照 | 判据 |")
    w("| --- | --- | --- |")
    w("| Heater / Flash2 | `热负荷kW` | \\|ΔH − 热负荷\\| ≤ max(1% × 热负荷, 0.5 kW) |")
    w("| HeatX | `HX_DUTY` | 只校验**冷侧**:ΔH_cold = HX_DUTY(整体 ΔH 恒为 0) |")
    w("| Pump / Compr | `功率kW` | 按 ΔH / 功率 ∈ [0.85, 1.05](差的是效率,实测压缩机 0.95) |")
    w("| Mixer / FSplit / Valve | 0 | \\|ΔH\\| ≤ max(0.5% × 最大焓流, 0.5 kW) |")
    w("| RadFrac / 反应器 | — | 不校验:进出口焓差不等于设备热负荷 |")
    w("")
    w("> 流股焓用的是 `HMX_FLOW`(已经是 m·h,单位 MW)。Aspen 焓有任意参考态,")
    w("> 绝对值不能跨设备相加;`ΔH = Σ出 − Σ入` 才是可比的量。")
    w("")
    if has_pumps(blocks):
        w("### 4.2.2 `pumps.csv` —— 泵参数")
        w("")
        w("只有 `Pump` 块有这张表。**哪几列是算的,表里写清楚了**:")
        w("")
        w("| 列 | 含义 |")
        w("| --- | --- |")
        w("| 设备 / 状态 | 模块名与自身状态(`0`=正常、`1`=错误、`2`=告警) |")
        w("| 流量m³/h | 泵块 `VFLOW`,Aspen 原值 |")
        w("| 扬程m | 泵块 `HEAD_CAL`,Aspen 原值;**反向工况为负** |")
        w("| 效率% | 泵块 `CEFF` × 100 |")
        w("| 轴功率kW | `BRAKE_POWER`,Aspen 原值(反向工况为负) |")
        w(
            "| 建议电机kW | **算的**:设计扬程口径轴功率优先(两侧管段齐全且非两相),"
            "否则回退 Aspen 轴功率(ELEC_POWER ×0.95);"
            "基准功率 ÷ 传动效率(直联 1.0)× 分段裕量后向上取标准档位;"
            "分段裕量 <22 kW 1.25、22–55 kW 1.15、>55 kW 1.10;功率 ≤ 0 或反向工况留空 |"
        )
        w("| 电机功率口径 | 写明建议电机依据的是「设计扬程口径」还是「Aspen压升口径」及缺项原因 |")
        w("| 进口压力bar / 出口压力bar | 取自泵的**进口 / 出口流股**,不是泵块的 `IN_PRES` |")
        w(
            "| 压升bar | 泵块 `IN_PRES`。⚠️ 名字叫 IN_PRES,实测是**压升**:"
            "`压升 ÷ (ρ·g)` 与 `扬程m` 吻合 |"
        )
        w("| 密度kg/m³ | `RHO_LIQ`(摩尔密度)× `MW_LIQ` |")
        w("| 粘度cP | 进口流股 `STRM_UPP\\MUMX`(混合物粘度);模型没挂 MUMX 时留空 |")
        w("| 进口汽化率 | 进口流股的汽化率;> 0 视为两相,不给 NPSHa |")
        w("| p_v bar | 进口流股的泡点压力(读取工况时取 Aspen 值);读不到时可由用户手填 |")
        w(
            "| NPSHa m | **算的**:进口静压项 `(进口压力 − p_v)×10⁵ ÷ (ρ·g)`。"
            "**空 = 没算,不等于「不会汽蚀」** |"
        )
        w(
            "| NPSHa修正 m / NPSH基准 | 按 NPSH 基准取有效值用于三态判定:默认 `flange` 泵口法兰基准"
            "(进口静压项 + 入口速度头 u²/(2g),不重复扣吸入管段),或 `surface` 上游液面基准"
            "(液面压力项 − 吸入 ΔZ − 吸入 Σhf) |"
        )
        w(
            "| 设计扬程m / 选型扬程m | 压升 + 两侧 ΔZ + 两侧 Σhf + 调节阀/设备压降水头;"
            "选型扬程 = ceil(1.1×H) |"
        )
        w(
            "| 已选型号 / 台数 / 主体材质 / 配套电机kW | 人工台账已保存的决定(未填留空),"
            "非程序推荐自动改写 |"
        )
        w(
            "| 电机核对 / 综合核对 / 综合核对说明 | 配套电机与轴功率基准及建议档位核对,"
            "以及型号/NPSH/电机的综合判定 |"
        )
        w("")
    w("### 4.3 `column_profiles.csv` —— 塔逐板剖面")
    w("")
    w("每行是一块理论板:`级` 从 1 开始,**级 1 是塔顶**。")
    w("覆盖所有 `RadFrac` / `Absorber` 模块;其它设备没有逐板数据。")
    w("")
    w("### 4.4 `metrics.csv` —— 精简指标")
    w("")
    w("单张表,`类别` 列区分五类:概览 / 状态码 / 判定理由 / 异常模块 / 撕裂流。")
    w("想快速看结论就只读这张表。")
    w("")
    if connections:
        w("### 4.5 `connections.csv` —— 设备与流股的连接关系")
        w("")
        w("| 列 | 含义 |")
        w("| --- | --- |")
        w("| 设备 | 模块名 |")
        w("| 方向 | `进` = 该流股流入这个模块,`出` = 从它流出 |")
        w("| 流股 | 流股 ID |")
        w("| 分侧 | `cold` / `hot`(换热器冷/热侧),其余为空 |")
        w("| 端口 | 塔的进料端口号(来自 `IN_STRMID` 的元素名),其余为空 |")
        w("| 进料板 | 塔的进料位置(来自 `Input` 的 `FEED_STAGE`) |")
        w(
            "| 来源 | `stream`=流股侧 SOURCE/DESTINATION;`strmid`=设备 IN/OUT_STRMID;"
            "`hx`=换热器分侧字段;`feed_stage`=进料板映射 |"
        )
        w("")
        w("> 主流股的连接来自流股侧的 `SOURCE` / `DESTINATION`(值是模块名):")
        w("> 实测设备侧 `IN_STRMID` 只有塔上有,其余设备没有这个字段。")
        w("> 边界流股(没有上游 = 进料,没有下游 = 产品)不会出现在 `connections.csv` 里。")
        w("")
    if composition["rows"]:
        w("### 4.6 `composition.csv` —— 流股组成")
        w("")
        w("| 列 | 含义 |")
        w("| --- | --- |")
        w("| 流股 | 流股 ID |")
        w("| 组分 | 组分 ID(Aspen 里定义的名称) |")
        w("| 液相摩尔分数x | 该组分在液相中的摩尔分数,同一流股内合计 ≈ 1 |")
        w("| 气相摩尔分数y | 该组分在气相中的摩尔分数,同一流股内合计 ≈ 1 |")
        w("")
        w(
            f"本包覆盖 **{len(composition['streams'])} 条流股**:"
            + "、".join(f"`{s}`" for s in composition["streams"])
            + "。"
        )
        w("")
        w("> 组成是**按需读**的:只有在网页上点开过的流股才在这里,")
        w("> 不是全部流股。纯液相流股的 y 列可能整列为 0 或空,不代表缺数据。")
        w("")


def _readme(
    case,
    columns,
    stage_counts,
    reasons,
    codes,
    tears,
    blocks,
    composition,
    connections,
    metrics_count: int,
) -> str:
    severity = case["severity"] or ""
    severity_text = SEVERITY_TEXT.get(severity, severity or "未知")
    converged = bool(case["converged"])
    generated = time.strftime("%Y-%m-%d %H:%M:%S")

    problem_blocks = [b for b in blocks if b["status"] in (1, 2)]

    out: list[str] = []
    w = out.append

    w("# Casebook · AI 分析包")
    w("")
    w("> 本文件是整个数据包的使用说明,给 AI 和人读都行。")
    w("> 数据来自一次 **Aspen Plus 模拟运行**的读数,只做**分析**,不含任何修改模型的建议。")
    w("")
    w("| 项 | 值 |")
    w("| --- | --- |")
    w(f"| 模型 | `{_cell(case['model_name'] or case['model_path'])}` |")
    w(f"| 工况编号 | #{case['id']}(本机工况库) |")
    w(f"| 采集时间 | {_cell(case['read_at'])} |")
    w(
        f"| 规模 | {case['stream_count']} 条流股 / {case['block_count']} 个设备 "
        f"/ {len(columns)} 座塔 |"
    )
    w(f"| 收敛判定 | **{severity_text}**(converged = {'true' if converged else 'false'}) |")
    w(f"| 分析包生成 | {generated} |")
    w("")

    # --- 1 ---
    w("## 1. 先读这一节:这份数据能不能用")
    w("")
    if severity == "empty":
        w("**这份工况没有任何结果** —— 读取时 Aspen 里的模型还没有运行过(或结果为空)。")
        w("")
        w("> 数据包里的数值列基本全是空的,先别拿它做分析。")
        w("> 请先在 Aspen 里 Run 一次,再重新读取一次工况。")
        w("")
    elif converged:
        w("这次运行**没有报错**,流股与设备结果可以用于定量分析。")
    elif severity == "warning":
        w("这次运行**有告警**(模块本身没有报错)。")
        if problem_blocks:
            w("")
            w("涉及的模块:`" + "`、`".join(b["name"] for b in problem_blocks) + "`")
        w("")
        w("> 数值可用,但引用时请说明告警项;本工具仍把它标为不可用于统计对比")
        w("> (converged = false),因为告警往往意味着该模块的结果需要更谨慎地对待。")
    else:
        w(f"这次运行**{severity_text}**。")
        if problem_blocks:
            w("")
            w("Aspen 报告了下列问题:`" + "`、`".join(b["name"] for b in problem_blocks) + "`")
        w("")
        w("> **给 AI 的结论:不要用这份数据做定量结论(比值、收率、能耗对比、优化判断)。**")
        w("> 有问题的塔/模块读到的数值是迭代中途值,不是收敛解;")
        w("> 其余流股可作定性参考,但引用时要说明工况未收敛。")
    w("")

    # --- 2 ---
    w("## 2. 文件清单")
    w("")
    w("| 文件 | 内容 | 规模 |")
    w("| --- | --- | --- |")
    w("| `README.md` | 本文件:说明 + 数据字典 + 运行状态 | — |")
    w(f"| `metrics.csv` | 精简指标(概览 / 状态码 / 异常清单) | {metrics_count} 行 |")
    w(f"| `streams.csv` | 流股完整数据 | {case['stream_count']} 行 |")
    w(f"| `blocks.csv` | 设备完整数据 | {case['block_count']} 行 |")
    if connections:
        w(f"| `connections.csv` | 设备 ↔ 流股连接关系(拓扑) | {len(connections)} 行 |")
    if columns:
        w(f"| `column_profiles.csv` | 塔逐板剖面 | {sum(stage_counts)} 行 |")
    if composition["rows"]:
        w(f"| `composition.csv` | 已读流股的逐组分摩尔分数 | {len(composition['rows'])} 行 |")
    if has_pumps(blocks):
        w("| `pumps.csv` | 泵参数(流量/扬程/效率/轴功率/电机/p_v/NPSHₐ) | — |")
        w("| `pump_prompt.md` | 泵选型提示词:与 `pumps.csv` 一起给 AI | — |")
    w("| `case.json` | 机器可读元数据(同样的信息,便于程序解析) | — |")
    w("")
    w("CSV 一律 **UTF-8 带 BOM、逗号分隔、首行是列名**。")
    w("")

    # --- 3 ---
    _readme_units(w, blocks)
    _readme_fields(w, blocks, composition, connections)
    w("## 5. 这次运行的状态(读自 Aspen 运行状态页)")
    w("")
    w("| 状态码 | 值 | 实测含义 |")
    w("| --- | --- | --- |")
    for key, note in CODE_NOTES.items():
        if key in codes:
            w(f"| `{key}` | {_cell(codes.get(key))} | {note} |")
    w("")
    w("> `CSSTAT` / `PPSTAT` / `SENSSTAT` 实测恒为 2,**不代表失败**,不要据此判错。")
    w("> 判定收敛要看 `CVSTAT` / `UOSSTAT` / `PER_ERROR` **再加上**逐模块的 `BLKSTAT`。")
    w("")

    w("### 5.1 有问题的模块")
    w("")
    if problem_blocks:
        w("| 模块 | 类型 | 状态 | Aspen 原文(BLKMSG) |")
        w("| --- | --- | --- | --- |")
        for b in problem_blocks:
            w(
                f"| {_cell(b['name'])} | {_cell(b['type'] or '-')} | "
                f"{STATUS_TEXT.get(b['status'], '')} | {_cell(b['message'] or '')} |"
            )
    else:
        w("无(所有模块 `BLKSTAT` 都是 0)。")
    w("")
    if case["errtxt"]:
        w("Aspen 运行状态页里的原始提示文本:")
        w("")
        w("```")
        w(str(case["errtxt"]).strip())
        w("```")
        w("")

    w("### 5.2 撕裂流误差")
    w("")
    if tears:
        w("| 撕裂流 | 变量 | 误差 | 容差 | 是否超标 |")
        w("| --- | --- | --- | --- | --- |")
        for t in tears:
            err, tol = t.get("error"), t.get("tolerance")
            over = isinstance(err, (int, float)) and tol and err > tol
            w(
                f"| {_cell(t.get('stream'))} | {_cell(t.get('variable'))} | "
                f"{_cell(err)} | {_cell(tol)} | {'**是**' if over else '否'} |"
            )
        w("")
        w("> 注意:**撕裂流误差小 ≠ 流程可用**。实测见过撕裂流全在 1e-14~1e-6,")
        w("> 但塔仍然报「干涸」「组分平衡方程不收敛」。判定必须两条腿走路。")
    else:
        w("本次运行没有撕裂流(模型里没有闭环回路或没有撕裂流定义)。")
    w("")

    # --- 6 ---
    w("## 6. 数据约定与已知限制")
    w("")
    w("- **空值 = 读不到**,不是 0。Aspen 树里找不到节点时,程序读出来是空,")
    w("  表示「这个模型没有这个字段」或「该字段不可读」,不要当 0 参与计算。")
    unit_gaps = _json(case["unit_gaps_json"], {}) if "unit_gaps_json" in case else {}
    if unit_gaps.get("count"):
        w(
            f"- **本次有 {unit_gaps['count']} 个字段因为单位不认识被留空**"
            f"(原始单位:{'、'.join(f'`{u}`' for u in unit_gaps.get('units') or []) or '空'})。"
        )
        w("  这类空值不是模型的问题,是工具的换算表没覆盖 —— 用的时候请换回原始数据列自己算。")
    w("- **组成(各组分摩尔分数)是按需读的**。18 组分 × 2 相 × 每条流股的调用量是")
    w("  基础字段的 6 倍(121 条流股从 9 s 变成 41 s),所以默认不读。")
    if composition["rows"]:
        w(f"- 本工况已经读过 {len(composition['streams'])} 条流股的组成,见 `composition.csv`;")
        w("  其余流股没有组成数据(缺失 ≠ 为零)。")
    else:
        w("- 本工况**没有读过任何流股的组成**。需要时在网页上点流股名(单条约 0.3 秒),")
        w("  或在命令行用 `python -m app.cli --read --composition` 全量重读一次(约 41 s)。")
    w("- **流程拓扑不在包内**:只有流股和设备列表,没有「谁连到谁」的连接关系。")
    w("- **能量流(热流/功流)未覆盖**:两个测试模型全是物流,字段形态还没实测,不臆造。")
    w("- 设备状态码来自 `Output\\BLKSTAT`,错误原文来自 `Output\\BLKMSG`;")
    w("  Aspen 的 `.sum` 文件里那句完整结论(如「The following blocks were completed with errors」)")
    w("  在数据树里**没有**对应节点,所以本包只有逐模块原文。")
    w("")

    # --- 7 ---
    w("## 7. 给 AI 的说明")
    w("")
    w("1. 先看第 1 节,确认数据能不能支持定量分析;不确定时把限定条件写进结论里。")
    w("2. 不要臆造本包没有的字段(例如组分、连接关系、公用工程消耗)。缺失就是缺失。")
    w("3. 引用数值时请带上列名与流股/设备名,便于人工回查 CSV。")
    w("4. 本包**不含**修复、调参、改模型一类的建议 —— 那是建模者自己的判断,不是本工具的职责。")
    w("")
    w("---")
    w("")
    w(f"由 Casebook 生成 · 数据包格式版本 {PACK_VERSION} · {generated}")
    return "\n".join(out) + "\n"

"""Aspen 读取器字段映射与路径常量(纯数据,不碰 COM)。"""

from __future__ import annotations

from collections.abc import Callable

# (输出键, Aspen 字段, 量纲)
STREAM_FIELDS = [
    ("temperature_c", "RES_TEMP", "temperature"),
    ("pressure_bar", "RES_PRES", "pressure"),
    ("mass_flow_kgh", "RES_MASSFLOW", "mass_flow"),
    ("mole_flow_kmolh", "RES_MOLEFLOW", "mole_flow"),
    ("vap_frac", "RES_VFRAC", "fraction"),
    ("vol_flow_m3h", "RES_VOLFLOW", "volume_flow"),
]


# 流股焓。实测(2026-11-01,见 data/probe_topology.txt):
#   * `\Data\Streams\<流>\Output\HMX` 是**目录**,值在 `HMX\MIXED`(J/kmol);
#     直接读 `HMX` 拿到的是 `1` 这种标志位,所以必须先解析到叶子。
#   * `HMX_MASS\MIXED` = J/kg、`HMX_FLOW\MIXED` = MW(现成的 m·h,可直接相加)。
#   * `ENTH_CYCLE` / `L1_ENTH` / `LIQ_ENTH` 这些是自定义/分相/统计量,不能当流股焓。
# 三个量纲都按 UnitString 换算,不假设单位集(MET 与 ENG 都验证过)。
ENTHALPY_FIELDS = (
    ("enthalpy_kjkg", "HMX_MASS", "enthalpy"),
    ("enthalpy_kjkmol", "HMX", "enthalpy_molar"),
    ("enthalpy_flow_kw", "HMX_FLOW", "energy_flow"),
)


# 设备上的标量结果字段(不同设备类型用不同字段)
BLOCK_DUTY_FIELDS = ("QCALC", "QNET", "HX_DUTY")  # cal/sec


BLOCK_POWER_FIELDS = ("BRAKE_POWER", "ELEC_POWER")  # kW


BLOCK_AREA_FIELDS = ("HX_AREAC", "HX_AREAC2", "HX_AREAP")  # sqm;实测前者常空,后两个有值


# HeatX 的 L1 常用输出(实测 2026-11-23, V15, Shortcut 模式):
#   HX_UA   cal/sec-K     -> W/K
#   HX_DTLM °C            (Aspen 自己算的对数平均温差;含不含 F 未验证)
#   HX_FMTD 无量纲         F 修正系数(Shortcut 单壳程恒 1.0)
#   HX_UAVD cal/sec-cm²-K -> W/(m²·K)(实测恒 850,是设计假设 U,不是 rating 结果)
# 取不到就是 None,绝不补 0 —— 面积来源判定要靠"有没有值"。
HEATX_BLOCK_FIELDS = (
    ("ua_wk", "HX_UA", "ua"),
    ("hx_dtlm_c", "HX_DTLM", "temperature"),
    ("hx_f_factor", "HX_FMTD", "fraction"),
    ("hx_u_design_wm2k", "HX_UAVD", "u_value"),
)


HEATX_BLOCK_TYPES = ("HeatX", "MHeatX")


# Heater / HeaterX 的公用工程引用(Input 侧的 UTILITY_ID,文本,如 'MS')
UTILITY_BLOCK_TYPES = ("Heater", "HeaterX")


# 塔的冷凝器 / 再沸器负荷(实测 2026-11-14:1 个塔一对,单位 cal/sec,冷凝为负)
BLOCK_TOWER_DUTY_FIELDS = (("cond_duty_kw", ("COND_DUTY",)), ("reb_duty_kw", ("REB_DUTY",)))


# 泵块上的标量结果(输出键, Aspen 字段, 量纲)。单位认不出来时 head_m / rho_kgm3
# 会是 None —— 所以 unit_gaps 要拿这张表一起查,别让它静默变空。
PUMP_BLOCK_FIELDS = (
    ("head_m", "HEAD_CAL", "length"),
    ("flow_m3h", "VFLOW", "volume_flow"),
    ("dp_bar", "IN_PRES", "pressure"),
    ("rho_kgm3", "RHO_LIQ", "molar_density"),
)


RUN_STATUS_FIELDS = (
    "RSTAT",
    "CVSTAT",
    "CSSTAT",
    "UOSSTAT",
    "PPSTAT",
    "SENSSTAT",
    "ITSTAT",
    "PER_ERROR",
)


Progress = Callable[[int, int, str], None]


PhaseHook = Callable[[str], None]


# 组分属性挂在哪个父节点下:实测(2026-11-15,case49)`\Data\Components` 的直接子节点是
# Aspen 的**分组**(Assay/Blend、Attr-Comps、Comp-Lists、Henry-Comps、Pseudocomponents …),
# 不是组分本身。所以按候选父路径逐个试,哪个能 find 到 `<父>\<组分>` 就用哪个,都不中就留空。
_COMPONENT_PARENTS = (
    r"\Data\Components\Attr-Comps",
    r"\Data\Components\Comp-Lists",
    r"\Data\Components\Pseudocomponents",
    r"\Data\Components\Input",
    r"\Data\Components\Comp-Groups",
    r"\Data\Components",
)


# 字段名比较前统一成"小写、去掉空格/下划线/连字符/斜杠",所以下面写成哪种写法都能命中
_CAS_FIELDS = {"cas", "casno", "casnumber", "casnum", "casregistrynumber"}


_DBNAME_FIELDS = {"dbname1", "dbname", "databankname"}


UTILITY_ROOT = r"\Data\Utilities"


# 公用工程侧温度/流量(Output 标量)。UTL_DUTY 是标志位(实测读回 1 cal/sec),禁止参与计算。
UTILITY_FIELDS = (
    ("t_in_c", "UTL_IN_TEMP", "temperature"),
    ("t_out_c", "UTL_OUT_TEMP", "temperature"),
    ("t_bubble_c", "UTL_B_TEMP", "temperature"),
    ("mass_flow_kgh", "UTL_TRATE", "mass_flow"),
    # 单位质量焓(实测 V15 给 cal/gm = kcal/kg)。有它才能反推显热 cp、
    # 取冷凝潜热 —— 公用工程没有物料流股,这三项是唯一的物性线索。
    ("enth_in_kjkg", "UTL_ENTH_IN", "enthalpy"),
    ("enth_out_kjkg", "UTL_ENTH_OUT", "enthalpy"),
)


# 公用工程类型代码的候选位置(不同版本落点不一致)
UTILITY_TYPE_PATHS = (
    r"Output\UTILITY_TYPE",
    r"Input\UTILITY_TYPE",
    r"Input\UTL_TYPE",
)


# 温度差小于这个值就当等温(℃)。饱和蒸汽冷凝、制冷剂蒸发都落在这里。
UTILITY_ISOTHERMAL_DT = 1.0


# 流股上"有结果才会有值"的字段
STREAM_VALUE_KEYS = (
    "temperature_c",
    "pressure_bar",
    "mass_flow_kgh",
    "mole_flow_kmolh",
    "vap_frac",
    "vol_flow_m3h",
)


# 低于这个覆盖率就当"模型没有结果"(实测未运行的模型是 0%)
EMPTY_COVERAGE = 0.1


# 进口流股 p_v(蒸气压)的读取路径。同一属性在不同版本下**叶子层数不一样**:
#   * 2026-11-14(V12.1):`STRM_UPP\PBUB\MIXED\TOTAL`,泵进口流股都有值;
#   * 2026-11-18(V11):写成 `STRM_UPP\PBUB\MIXED\LIQUID`,泵进口流股都有值,
#     少了 TOTAL 这一层 —— 只按 TOTAL 取值会逐台返回 None(泵页 p_v 整列变空)。
# 所以容器路径也列进来,取值统一交给 `_lower_leaf` 按 TOTAL → MIXED → LIQUID 下钻,
# 两种布局都能读到,也不用为一个版本再加一条硬编码路径。
# ⚠️ 不要读 `Output\PL`:它是**目录节点**(值恒为 1,还带单位,极像读数);
#   真正的分压在 `PL\MIXED\LIQUID\<组分>`,没有混合物总压叶子 —— 下钻到组分名
#   时认不出,自动返回 None,不会把标志位当读数。
#   最后仍用 app/values.py 的 sanitize_pv_bar 挡住 0/负值。
PV_STREAM_PATHS = (
    r"STRM_UPP\PBUB\MIXED\TOTAL",
    r"PBUB\MIXED\TOTAL",
    r"STRM_UPP\PBUB\MIXED\LIQUID",  # V11 实测布局
    r"PBUB\MIXED\LIQUID",
    r"STRM_UPP\PBUB",
    r"PBUB",
    r"STRM_UPP\PL\MIXED\TOTAL",
)


# 进口流股粘度的候选路径。实测(2026-11-15):用户把 VISC 挂进物性集后,结果出现在
# **Output\STRM_UPP\VISC** —— 和 p_v 的 PBUB 同在一个 STRM_UPP 容器里(那是 Aspen
# 放"物性集结果"的地方)。第一版漏了 STRM_UPP 前缀,所以模型算出来了也读不到。
VISC_STREAM_PATHS = (
    # **首选 MUMX**:Aspen 里"混合物粘度"的属性名是 MUMX(VISC 只是纯组分方法名)。
    # 实测(2026-11-24,V15 全流程)真实结构是 `MUMX\MIXED\{VAPOR|LIQUID}` ——
    # 相态在 MIXED **后面**;液相流股给 LIQUID,气相流股给 VAPOR,另一支为空。
    r"STRM_UPP\MUMX\MIXED\TOTAL",
    r"STRM_UPP\MUMX\MIXED\VAPOR",
    r"STRM_UPP\MUMX\MIXED\LIQUID",
    r"STRM_UPP\MUMX\MIXED",
    r"STRM_UPP\MUMX",
    r"STRM_UPP\VISC\MIXED\TOTAL",
    r"STRM_UPP\VISC\MIXED",
    r"STRM_UPP\VISC\LIQUID\MIXED",
    r"STRM_UPP\VISC\MIXED\LIQUID",
    r"STRM_UPP\VISC\VAPOR\MIXED",
    r"STRM_UPP\VISCOSITY\MIXED",
    r"STRM_UPP\VISCOSITY\LIQUID\MIXED",
    r"STRM_UPP\MU\MIXED",
    r"STRM_UPP\VISC",
    r"STRM_UPP\VISCOSITY",
    r"VISCOSITY\MIXED",
    r"VISCOSITY",
    r"VISC\MIXED",
    r"VISC",
    r"MU_LIQ",
    r"MU_VAP",
    r"LIQUID-VISC",
)


# 目录里再往下找时优先看的子节点名:Aspen 的 TOTAL 就是"混合物总物性",
# MIXED 是混合相,LIQUID / LIQ 是液相,VAPOR / VAP / GAS 是气相。
# 顺序有讲究 —— 单相液相流股优先取液相值,气相流股接着往下试 VAPOR。
# 粘度(MUMX)、比热(CPMX)、热导(KMX)共用这一套下钻规则,见 `_lower_leaf`。
_DESCEND_NAMES = ("total", "mixed", "liquid", "liq", "vapor", "vap", "gas")


# 一次最多下钻几层:Output\STRM_UPP\VISC\MIXED\TOTAL 是 4 层,再留 1 层余量
_DESCEND_MAX_DEPTH = 5


# ---------------------------------------------------------------- 换热器物性(Phase 2)
#
# 为什么按"候选名扫描"而不是写死一条路径:
#   * `CP`(定压比热)与导热系数只有在 Aspen 的**物性集**里勾上才会出现在
#     `Output\STRM_UPP` 下,节点名就是物性集条目的名字,用户可能写成
#     CP / CPMASS / THK / KMX / KTH …… 版本间也不一致;
#   * 实测(2026-11-24,V15 全流程,`STRM_UPP` 节点探针)结构是
#     `CPMX\MIXED\{VAPOR|LIQUID}`、`KMX\MIXED\{VAPOR|LIQUID}` —— 相态在 MIXED 后面,
#     且气相流股只有 VAPOR 有值;`CPMX` 单位是 `cal/mol-K`(摩尔基),
#     `KMX` 是 `kcal-m/hr-sqm-K`。所以候选路径按这个实测结构写,单位另做换算。
#   * 认不出的单位一律留 None 并计入 `unit_gaps`,不拿常见值顶替。
CP_STREAM_NODES = (
    # CPMX 才是"混合物"热容;裸 CP 在部分物性集里给的是纯组分值,排在后面
    "STRM_UPP\\CPMX\\MIXED\\VAPOR",
    "STRM_UPP\\CPMX\\MIXED\\LIQUID",
    "STRM_UPP\\CPMX\\MIXED\\TOTAL",
    "STRM_UPP\\CPMX\\MIXED",
    "STRM_UPP\\CPMX",
    "STRM_UPP\\CP\\MIXED\\VAPOR",
    "STRM_UPP\\CP\\MIXED\\LIQUID",
    "STRM_UPP\\CP\\MIXED\\TOTAL",
    "STRM_UPP\\CP\\MIXED",
    "STRM_UPP\\CPMASS\\MIXED\\TOTAL",
    "STRM_UPP\\CPMASS\\MIXED",
    "STRM_UPP\\CPMASS",
    "STRM_UPP\\CP\\LIQUID\\MIXED",
    "STRM_UPP\\CP",
    "CPMASS",
    "CP\\MIXED\\TOTAL",
    "CP",
)


K_STREAM_NODES = (
    # **KMX 是流股混合物热导的节点名**;THK 是物性方法名,不是 Output 下的结果节点
    # (2026-11-24 用户确认:模型里根本没有 THK)。KMX 放最前,免得每次空走 THK 分支。
    "STRM_UPP\\KMX\\MIXED\\VAPOR",
    "STRM_UPP\\KMX\\MIXED\\LIQUID",
    "STRM_UPP\\KMX\\MIXED\\TOTAL",
    "STRM_UPP\\KMX\\MIXED",
    "STRM_UPP\\KMX",
    "STRM_UPP\\KTH\\MIXED\\TOTAL",
    "STRM_UPP\\KTH",
    "STRM_UPP\\KVMX\\MIXED",
    "STRM_UPP\\LAMBDA\\MIXED",
    "STRM_UPP\\THK\\MIXED\\TOTAL",
    "STRM_UPP\\THK\\MIXED",
    "STRM_UPP\\THK\\LIQUID\\MIXED",
    "STRM_UPP\\THK",
    "THK",
    "KMX",
    "KTH",
)


# 扫描 STRM_UPP 子项时用的关键字(兜住用户自定义物性集名)
_CP_SCAN_KEYS = ("CP", "HEATCAP", "CPMASS")


_K_SCAN_KEYS = ("THK", "KMX", "KTH", "KVMX", "LAMBDA", "COND")

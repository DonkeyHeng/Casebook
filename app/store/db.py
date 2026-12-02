"""本地工况库(SQLite)。

一张 `cases` 表存"某次读取"的快照(模型/时间/收敛状态),
`streams` / `blocks` / `stream_components` 存明细,全部用 `case_id` 挂在快照下。

设计要点:
  * 每次读取都新增一条 `cases`,不覆盖 —— 方便做多工况对比(二期)
  * 明细表存**已归一的数值**(℃/bar/kg·h⁻¹/kW),原始值和单位存在 `raw_json` 里备查
  * `converged=0` 的工况照样入库,但应用层应禁止其进入统计对比
"""

from __future__ import annotations

import json
import os
import sqlite3
import time


def _now() -> str:
    """本地时间戳(只用于"什么时候填的"这种展示,不参与任何计算)。"""
    return time.strftime("%Y-%m-%d %H:%M:%S")


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS cases (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    model_path    TEXT NOT NULL,
    model_name    TEXT,
    model_hash    TEXT,          -- 模型文件内容 sha256;老库补列后是 NULL,按文件名兜底
    read_at       TEXT NOT NULL,
    run_id        TEXT,
    run_date      TEXT,
    run_user      TEXT,
    aspen_version TEXT,
    severity      TEXT,          -- ok / warning / error
    converged     INTEGER,       -- 1 才能进统计对比
    reasons_json  TEXT,          -- 判定理由(列表)
    errtxt        TEXT,          -- Aspen 原始提示文本
    status_json   TEXT,          -- RSTAT/CVSTAT/... 原始码
    tear_json     TEXT,          -- 撕裂流误差
    block_errors  TEXT,          -- 报错模块名(JSON 列表)
    block_warnings TEXT,         -- 告警模块名(JSON 列表)
    unit_gaps     INTEGER,       -- 有原始值但单位不认识、被迫留空的字段数
    unit_gaps_json TEXT,         -- 上述字段的明细(JSON:单位清单 + 前 20 条样本)
    stream_count  INTEGER,
    block_count   INTEGER,
    elapsed_sec   REAL
);

CREATE TABLE IF NOT EXISTS streams (
    case_id        INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    name           TEXT    NOT NULL,
    temperature_c  REAL,
    pressure_bar   REAL,
    mass_flow_kgh  REAL,
    mole_flow_kmolh REAL,
    vap_frac       REAL,
    vol_flow_m3h   REAL,
    enthalpy_kjkg   REAL,   -- 质量焓(HMX_MASS 的 MIXED 子节点)
    enthalpy_kjkmol REAL,   -- 摩尔焓(HMX 的 MIXED 子节点)
    enthalpy_flow_kw REAL,  -- 能量流 m·h(HMX_FLOW 的 MIXED 子节点),可直接相加做 ΔH
    raw_json       TEXT,
    PRIMARY KEY (case_id, name)
);

-- 设备 ↔ 流股的连接关系(第 1 步:拓扑)
-- 主来源是流股侧的 SOURCE / DESTINATION;设备 IN_STRMID 只在塔上存在,
-- 换热器另有分侧字段(COLDIN/COLDOUT/HOTIN/HOTOUT),合并成 side。
CREATE TABLE IF NOT EXISTS connections (
    case_id   INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    block     TEXT    NOT NULL,
    direction TEXT    NOT NULL,          -- in / out
    stream    TEXT    NOT NULL,
    side      TEXT    DEFAULT '',        -- cold / hot(换热器分侧),其余为空
    port      TEXT    DEFAULT '',        -- 端口号(塔的 IN_STRMID 元素名)
    stage     INTEGER,                   -- 塔进料板号(来自 Input 的 FEED_STAGE)
    source    TEXT,                      -- stream / strmid / hx / feed_stage
    seq       INTEGER,
    PRIMARY KEY (case_id, block, direction, stream)
);

CREATE TABLE IF NOT EXISTS stream_components (
    case_id   INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    stream    TEXT    NOT NULL,
    component TEXT    NOT NULL,
    x_liq     REAL,
    y_vap     REAL,
    -- 该组分在该流股里的质量流量 kg/h(来自 Aspen Output 下的 MASSFLOW3/<组分>)。
    -- 老库补列后是 NULL:重读一次工况或单独读一次组成才有值,报告里留空不补 0
    mass_flow_kgh REAL,
    PRIMARY KEY (case_id, stream, component)
);

-- 组分字典(模型级,一工况一套):CAS 号是跨模型对齐组分的稳定键。
-- 老库建库时这张表还不存在,CREATE TABLE IF NOT EXISTS 会直接补上;
-- 历史工况里 cas / dbname 是 NULL(当初没读过),重读一次 Aspen 才有值。
CREATE TABLE IF NOT EXISTS components (
    case_id   INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    component TEXT    NOT NULL,
    -- 饱和蒸气压/汽蚀余量都按组分算,CAS 用来查中文名、做跨工况对齐
    cas       TEXT,
    -- Aspen 数据库名(如 ACROLEIN / 1,3-PROPANEDIOL),人工核对中文名时对照用
    dbname    TEXT,
    PRIMARY KEY (case_id, component)
);

-- 手填的组分 CAS(按模型挂,不按工况):
-- 重读工况会整份重建 components 表,写那里会被冲掉;组分本质上是"模型"的属性。
CREATE TABLE IF NOT EXISTS component_cas (
    model_name TEXT    NOT NULL,
    component  TEXT    NOT NULL,
    cas        TEXT    NOT NULL,
    updated_at TEXT,
    PRIMARY KEY (model_name, component)
);

-- 手动给的"设计扬程"修正项(按模型+位号):位压头 ΔZ 与管路阻力 Σhf,单位 m。
-- Aspen 的泵扬程只有压升那一部分,这两项是几何/管路信息,只能人来填。
-- l_m(管长)与 zeta_json(管件数量 + 手填 Σζ)是算 Σhf 的人填输入,一并持久化,
-- 免得刷新页面后管件数量丢失、Σζ 却还留着(两处口径会对不上)。
-- 缺项一律 NULL:程序不替用户补 0,也不给默认数量。
CREATE TABLE IF NOT EXISTS pump_design (
    model_name TEXT    NOT NULL,
    block      TEXT    NOT NULL,
    dz_m       REAL,
    hf_m       REAL,
    l_m        REAL,
    zeta_json  TEXT,
    -- 拓扑认不出唯一流股时人工指定的那一条(空 = 仍按连接关系自动认)
    suction_stream   TEXT,
    discharge_stream TEXT,
    updated_at TEXT,
    PRIMARY KEY (model_name, block)
);

-- 泵选型台账(按模型身份 + 位号)。只存**人工决定**的字段。
-- 流量 / 扬程 / 选型扬程 / NPSHₐ / 三态判定一律按当前工况实时算,不落库:
-- 数值以工况为准,不从外部 Excel 导入、不做反推(见 docs/pump-selection-plan.md §7)。
CREATE TABLE IF NOT EXISTS pump_selection (
    model_key  TEXT    NOT NULL,   -- model_identity.key_of():内容哈希优先,文件名兜底
    block      TEXT    NOT NULL,
    model_no   TEXT,               -- 型号
    pump_name  TEXT,               -- 名称
    qty        INTEGER,            -- 台数
    material   TEXT,               -- 材质
    motor_kw   REAL,               -- 配套电机 kW(人工决定,不等于程序建议值)
    npshr_m    REAL,               -- NPSHᵣ m;暂缓,空着就是「无法判定」
    margin_m   REAL,               -- 汽蚀余量 m,§6.3 建议 0.5~1.0
    note       TEXT,
    updated_at TEXT,
    PRIMARY KEY (model_key, block)
);

-- 管段记录(按模型 + 流股):泵两侧的吸入 / 排出管路与管道页共用这一份。
-- 只存**输入**(管长 / Σζ / 管件 / λ 口径 / 标高差 / 人工管径 / 手填粘度),
-- Σhf 与 NPSHₐ 每次按当前工况实时算,不落库(见 docs/_internal/pump-line-sync-plan-draft.md D5)。
CREATE TABLE IF NOT EXISTS pipe_run (
    model_key       TEXT    NOT NULL,
    stream          TEXT    NOT NULL,
    l_m             REAL,
    zeta_sum        REAL,
    fittings_json   TEXT,            -- {"el90":2,...}
    lambda_method   TEXT,            -- colebrook / gu / manual
    lambda_manual   REAL,
    dz_m            REAL,            -- 沿流向的标高差(终点 − 起点)
    dn_override     INTEGER,         -- 人工选定 DN;NULL = 跟随管道页自动选型
    od_override_mm  REAL,            -- DN 不在标准系列时的自定义外径
    wall_override_mm REAL,
    mu_cp           REAL,            -- 手填粘度;工况有读数时以读数优先
    note            TEXT,
    version         INTEGER NOT NULL DEFAULT 0,  -- 乐观锁,每次写入 +1
    updated_at      TEXT,
    PRIMARY KEY (model_key, stream)
);

-- 管道页选型参数(按模型一套):泵面板与管道页读同一套,避免一处用默认值、
-- 一处用界面参数,算出两个不同的 DN(旧实现就踩过这个坑)。
CREATE TABLE IF NOT EXISTS pipe_setting (
    model_key    TEXT PRIMARY KEY,
    options_json TEXT NOT NULL,
    updated_at   TEXT
);

CREATE TABLE IF NOT EXISTS blocks (
    case_id       INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    name          TEXT    NOT NULL,
    type          TEXT,
    duty_kw       REAL,
    power_kw      REAL,
    area_m2       REAL,
    nstage        INTEGER,
    top_temp_c    REAL,
    bottom_temp_c REAL,
    status        INTEGER,
    message       TEXT,
    -- 泵参数(第二期):来自泵块 Output,见 docs/aspen-field-map.md §13。
    -- 只有 Pump 块才有值;其余设备这些列是 NULL,不是 0。
    head_m        REAL,   -- HEAD_CAL,扬程 m(负数=反向工况)
    flow_m3h      REAL,   -- VFLOW,体积流量 m³/h
    pump_eff      REAL,   -- CEFF,泵效率 0~1
    p_in_bar      REAL,   -- 进口流股压力 bar(NPSHₐ 用的就是它)
    p_out_bar     REAL,   -- 出口流股压力 bar
    dp_bar        REAL,   -- ⚠️ 来自 ASPEN 的 IN_PRES:实测是**压升 ΔP**,不是进口压力
    rho_kgm3      REAL,   -- RHO_LIQ × MW_LIQ,质量密度 kg/m³
    pump_vap_frac REAL,   -- 进口汽化率;>0 视为两相,NPSHₐ 不计算
    power_source  TEXT,   -- BRAKE_POWER / ELEC_POWER;电功率回退时先 ×0.95 折回轴功率再选档
    motor_kw      REAL,   -- 建议电机功率(轴功率 ÷ 传动效率 × 默认裕量 后取的档位值)
    pv_bar        REAL,   -- 饱和蒸气压 bar:读工况时自动取进口流股泡点压力,取不到可由用户手填
    pv_source     TEXT,   -- p_v 来源:aspen(进口流股泡点压力)/ manual(用户手填)
    -- 设备进出口流股温度(所有设备通用;数据来自 connections + streams,不读块上的 B_TEMP):
    -- 换热器另有冷侧。塔用 top_temp_c / bottom_temp_c(逐级数组),不用这两列。
    inlet_temp_c      REAL,
    outlet_temp_c     REAL,
    cold_in_temp_c    REAL,
    cold_out_temp_c   REAL,
    outlet_vap_frac   REAL,   -- 出口流股汽化率(分离页用)
    cond_duty_kw      REAL,   -- 塔:冷凝器负荷 kW(COND_DUTY,放出为负)
    reb_duty_kw       REAL,   -- 塔:再沸器负荷 kW(REB_DUTY)
    dh_kw         REAL,   -- 焓平衡:ΔH = Σ出 − Σ入(流股能量流)
    ref_kw        REAL,   -- 对照值:热负荷 / 轴功率 / 0(绝热)
    ref_kind      TEXT,   -- duty / power / zero / hx_cold
    balance_state TEXT,   -- ok 通过 / bad 超差 / no_data 无法校验 / skip 不校验
    balance_note  TEXT,   -- 人话说明(含差值、容差、比值)
    -- 换热器(第三期, L1):HeatX 的 Aspen 输出与 Heater 的公用工程引用。
    -- 只有换热类设备才有值,其余设备 NULL;读不到也是 NULL,不补 0。
    ua_wk             REAL,  -- HX_UA, W/K
    hx_dtlm_c         REAL,  -- HX_DTLM,℃(是否含 F 修正未验证,按 Aspen 原值存)
    hx_f_factor       REAL,  -- HX_FMTD,无量纲
    hx_u_design_wm2k  REAL,  -- HX_UAVD,设计假设 U。实测恒 850,不得当 rating 结果
    util_id           TEXT,  -- Heater 的 Input 侧 UTILITY_ID(如 MS / LWAT)
    util_type         TEXT,  -- steam / water / electricity / fuel / air / unknown
    util_medium       TEXT,  -- Aspen 原始类型码(STEAM / WATER / ELECTRICITY / GENERAL / FUEL)
    util_t_in_c       REAL,  -- 公用工程进口温度;读不到 NULL(实测 LS / HS)
    util_t_out_c      REAL,  -- 公用工程出口温度
    util_enth_in_kjkg REAL,  -- UTL_ENTH_IN,单位质量焓 kJ/kg(显热反推 cp、冷凝取潜热)
    util_enth_out_kjkg REAL, -- UTL_ENTH_OUT
    util_mass_flow_kgh REAL, -- UTL_TRATE,kg/h(公用工程侧质量流量)
    util_isothermal   INTEGER, -- 1 等温相变 / 0 显热 / NULL 温度不全或非流体
    util_source       TEXT,  -- aspen(节点读到) / missing(引用但无温度) / undefined(无引用)
    raw_json      TEXT,
    PRIMARY KEY (case_id, name)
);

CREATE TABLE IF NOT EXISTS column_stages (
    case_id       INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    block         TEXT    NOT NULL,
    stage         INTEGER NOT NULL,
    temperature_c REAL,
    pressure_bar  REAL,
    liq_flow      REAL,
    vap_flow      REAL,
    duty_kw       REAL,
    PRIMARY KEY (case_id, block, stage)
);

-- 换热器设计输入(按模型身份 + 位号)。只存人工决定 / 覆盖 / 溯源声明;
-- 面积、LMTD、U、几何候选、压降与判定一律实时算,不落库。
-- 单位:压力 bar、温度 ℃、面积 m²、污垢 m²·K/W、U W/(m²·K)、几何长度 mm、裕量小数。
CREATE TABLE IF NOT EXISTS hx_design (
    model_key          TEXT NOT NULL,
    block              TEXT NOT NULL,

    utility_id         TEXT,
    utility_mode       TEXT,   -- none / aspen / preset / manual
    utility_key        TEXT,
    utility_t_in_c     REAL,
    utility_t_out_c    REAL,
    utility_phase      TEXT,   -- liquid / vapor / condensing / boiling / unknown
    tube_fluid         TEXT,   -- hot / cold / process / utility
    tube_fluid_source  TEXT,   -- user / rule

    p_design_tube_bar  REAL,
    p_design_shell_bar REAL,
    t_design_tube_c    REAL,
    t_design_shell_c   REAL,
    dp_allow_tube_bar  REAL,
    dp_allow_shell_bar REAL,
    t_design_offset_c  REAL,

    fouling_tube       REAL,
    fouling_shell      REAL,
    fouling_tube_key   TEXT,
    fouling_shell_key  TEXT,
    u_assumed          REAL,
    u_ref_key          TEXT,
    margin             REAL,
    f_correction       REAL,

    area_source        TEXT,   -- aspen / manual / edr / none
    area_manual_m2     REAL,
    area_nominal_m2    REAL,

    geom_tube_od_mm      REAL,
    geom_tube_wall_mm    REAL,
    geom_tube_length_mm  REAL,
    geom_tube_passes     INTEGER,
    geom_tube_pitch_mm   REAL,
    geom_tube_count      INTEGER,
    geom_arrangement     TEXT,
    geom_shell_od_mm     REAL,
    geom_shell_id_mm     REAL,
    geom_baffle_type     TEXT,
    geom_baffle_spacing_mm REAL,
    geom_baffle_cut      REAL,
    geom_baffle_orient   TEXT,
    geom_source          TEXT,
    std_row_key          TEXT,

    nozzle_tube_in_mm    REAL,
    nozzle_tube_out_mm   REAL,
    nozzle_shell_in_mm   REAL,
    nozzle_shell_out_mm  REAL,

    head_code          TEXT,
    shell_code         TEXT,
    rear_code          TEXT,
    bundle_grade       TEXT,
    note               TEXT,
    version            INTEGER NOT NULL DEFAULT 0,
    updated_at         TEXT,
    PRIMARY KEY (model_key, block)
);

-- 选型台账:只存人工确认的结果与材质/台数,不存计算值。
CREATE TABLE IF NOT EXISTS hx_selection (
    model_key      TEXT NOT NULL,
    block          TEXT NOT NULL,
    model_no       TEXT,
    service_name   TEXT,
    qty            INTEGER,
    shell_material TEXT,
    tube_material  TEXT,
    std_code       TEXT,
    note           TEXT,
    updated_at     TEXT,
    PRIMARY KEY (model_key, block)
);

-- 物性缓存(Phase 2 才写,Phase 1 先建表,避免以后重建)。
CREATE TABLE IF NOT EXISTS hx_props (
    case_id     INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    stream      TEXT NOT NULL,
    mu_cp       REAL,
    cp_jkgk     REAL,
    k_wmk       REAL,
    source      TEXT,
    unit_gaps   TEXT,
    updated_at  TEXT,
    PRIMARY KEY (case_id, stream)
);

CREATE INDEX IF NOT EXISTS idx_streams_case ON streams(case_id);
CREATE INDEX IF NOT EXISTS idx_blocks_case  ON blocks(case_id);
CREATE INDEX IF NOT EXISTS idx_stages_case  ON column_stages(case_id);
CREATE INDEX IF NOT EXISTS idx_conn_case   ON connections(case_id);
CREATE INDEX IF NOT EXISTS idx_conn_block  ON connections(case_id, block);
"""


def open_db(path: str) -> sqlite3.Connection:
    """打开(必要时创建)工况库。"""
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    init_schema(conn)
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    _migrate(conn)
    conn.commit()


# 老库升级:CREATE TABLE IF NOT EXISTS 不会给已有表加列,只能逐个补
_ADDED_COLUMNS = (
    ("unit_gaps", "INTEGER"),
    ("unit_gaps_json", "TEXT"),
    # 模型身份加固:老库补列后是 NULL,key_of() 会退回文件名,历史数据不失效
    ("model_hash", "TEXT"),
)

# streams 表后加的列(焓)
_STREAM_ADDED_COLUMNS = (
    ("enthalpy_kjkg", "REAL"),
    ("enthalpy_kjkmol", "REAL"),
    ("enthalpy_flow_kw", "REAL"),
    # Aspen 节点属性 6 的可读类型(MATERIAL / HEAT / WORK),§19.1。
    # 老库是 NULL:选型侧按保守的名字 + 空结果判据退化,不误删物料流股。
    ("stream_type", "TEXT"),
)

# stream_components 表后加的列(组分质量流量,物料平衡表用)
_COMPONENT_ADDED_COLUMNS = (("mass_flow_kgh", "REAL"),)

# blocks 表后加的列(焓平衡自检 + 第二期泵参数)
_BLOCK_ADDED_COLUMNS = (
    ("dh_kw", "REAL"),
    ("ref_kw", "REAL"),
    ("ref_kind", "TEXT"),
    ("balance_state", "TEXT"),
    ("balance_note", "TEXT"),
    # 泵参数:老库补列后历史工况是 NULL,重新读一次才有值
    ("head_m", "REAL"),
    ("flow_m3h", "REAL"),
    ("pump_eff", "REAL"),
    ("p_in_bar", "REAL"),
    ("p_out_bar", "REAL"),
    ("dp_bar", "REAL"),
    ("rho_kgm3", "REAL"),
    ("pump_vap_frac", "REAL"),
    ("power_source", "TEXT"),
    ("motor_kw", "REAL"),
    # 饱和蒸气压 bar:读取工况时自动取进口流股的泡点压力(Aspen 现算值);
    # 读不到才留空,页面可逐台手填 —— 程序自己不做估算
    ("pv_bar", "REAL"),
    # 来源标记:aspen / manual。老库补列后是 NULL(历史工况没有这个信息)
    ("pv_source", "TEXT"),
    # 设备进出口温度 / 冷侧温度 / 出口汽化率:老库补列后 NULL,
    # 可以用 repair_cases 从已存的流股 + 连接关系离线回填,不必回 Aspen
    ("inlet_temp_c", "REAL"),
    ("outlet_temp_c", "REAL"),
    ("cold_in_temp_c", "REAL"),
    ("cold_out_temp_c", "REAL"),
    ("outlet_vap_frac", "REAL"),
    # 塔的冷凝器 / 再沸器负荷:老库补列后 NULL,重读工况才有值
    ("cond_duty_kw", "REAL"),
    # 泵进口流股粘度 cP:算 Re 用。模型物性集里没挂 VISC 时读不到(NULL),页面手填
    ("mu_cp", "REAL"),
    ("reb_duty_kw", "REAL"),
    # 换热器 L1:HeatX 的 UA/DTLM/F/U 与 Heater 的公用工程。老库补列后 NULL,
    # 重读工况才有值(这些量拿不到离线回填,只能回 Aspen)
    ("ua_wk", "REAL"),
    ("hx_dtlm_c", "REAL"),
    ("hx_f_factor", "REAL"),
    ("hx_u_design_wm2k", "REAL"),
    ("util_id", "TEXT"),
    ("util_type", "TEXT"),
    ("util_medium", "TEXT"),
    ("util_t_in_c", "REAL"),
    ("util_t_out_c", "REAL"),
    ("util_enth_in_kjkg", "REAL"),
    ("util_enth_out_kjkg", "REAL"),
    ("util_mass_flow_kgh", "REAL"),
    ("util_isothermal", "INTEGER"),
    ("util_source", "TEXT"),
)

# pump_design 表后加的列(管路阻力半自动的人填输入)。
# 老库补列后历史记录是 NULL,页面按"没填过"显示,不回算、不猜值。
_PUMP_DESIGN_ADDED_COLUMNS = (
    ("l_m", "REAL"),
    ("zeta_json", "TEXT"),
    # 旧单一 Σhf 拆分归属:suction / discharge / total。空 = 还没选过,
    # 界面据此决定是否弹迁移向导(见 D7 / D14)。
    ("legacy_split", "TEXT"),
    ("legacy_total_hf", "REAL"),
    ("suction_stream", "TEXT"),
    ("discharge_stream", "TEXT"),
)

# hx_props 表后加的列:单位缺口(JSON 数组,如 ["cp:cal/mol-K"])。
# 存它才能让缓存命中时也说清"λ 单位认不出",不必等下一次现读。
_HX_PROPS_ADDED_COLUMNS = (("unit_gaps", "TEXT"),)


def _migrate(conn: sqlite3.Connection) -> None:
    have = {row["name"] for row in conn.execute("PRAGMA table_info(cases)")}
    for name, ddl in _ADDED_COLUMNS:
        if name not in have:
            conn.execute(f"ALTER TABLE cases ADD COLUMN {name} {ddl}")
    have_stream = {row["name"] for row in conn.execute("PRAGMA table_info(streams)")}
    for name, ddl in _STREAM_ADDED_COLUMNS:
        if name not in have_stream:
            conn.execute(f"ALTER TABLE streams ADD COLUMN {name} {ddl}")
    have_comp = {row["name"] for row in conn.execute("PRAGMA table_info(stream_components)")}
    for name, ddl in _COMPONENT_ADDED_COLUMNS:
        if name not in have_comp:
            conn.execute(f"ALTER TABLE stream_components ADD COLUMN {name} {ddl}")
    have_block = {row["name"] for row in conn.execute("PRAGMA table_info(blocks)")}
    for name, ddl in _BLOCK_ADDED_COLUMNS:
        if name not in have_block:
            conn.execute(f"ALTER TABLE blocks ADD COLUMN {name} {ddl}")
    have_pump_design = {row["name"] for row in conn.execute("PRAGMA table_info(pump_design)")}
    for name, ddl in _PUMP_DESIGN_ADDED_COLUMNS:
        if name not in have_pump_design:
            conn.execute(f"ALTER TABLE pump_design ADD COLUMN {name} {ddl}")
    have_hx_props = {row["name"] for row in conn.execute("PRAGMA table_info(hx_props)")}
    for name, ddl in _HX_PROPS_ADDED_COLUMNS:
        if name not in have_hx_props:
            conn.execute(f"ALTER TABLE hx_props ADD COLUMN {name} {ddl}")


# ---------------------------------------------------------------- 写入


def save_case(conn: sqlite3.Connection, case: dict) -> int:
    """把 read_case() 的结果整份入库,返回 case_id。"""
    conv = case.get("convergence", {})
    model = case.get("model", {})
    run = conv.get("run", {})
    stats = case.get("stats", {})
    gaps = case.get("unit_gaps") or {}

    # 局部导入:model_identity 只做本地文件读取,与 store 层没有循环依赖
    from app.design import model_identity

    cur = conn.execute(
        """
        INSERT INTO cases (model_path, model_name, model_hash, read_at, run_id,
                           run_date, run_user, aspen_version, severity, converged,
                           reasons_json, errtxt, status_json, tear_json,
                           block_errors, block_warnings, unit_gaps, unit_gaps_json,
                           stream_count, block_count, elapsed_sec)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            model.get("path"),
            model.get("name"),
            model_identity.hash_file(model.get("path")),
            model.get("read_at"),
            run.get("RUNID"),
            run.get("ITDATE"),
            run.get("USER"),
            run.get("VERNO"),
            conv.get("severity"),
            1 if conv.get("converged") else 0,
            json.dumps(conv.get("reasons", []), ensure_ascii=False),
            conv.get("errtxt"),
            json.dumps(conv.get("codes", {}), ensure_ascii=False),
            json.dumps(conv.get("tears", []), ensure_ascii=False),
            json.dumps(conv.get("block_errors", []), ensure_ascii=False),
            json.dumps(conv.get("block_warnings", []), ensure_ascii=False),
            gaps.get("count"),
            json.dumps(gaps, ensure_ascii=False),
            stats.get("stream_count"),
            stats.get("block_count"),
            stats.get("elapsed_sec"),
        ),
    )
    case_id = int(cur.lastrowid)

    conn.executemany(
        """
        INSERT INTO streams (
            case_id, name, temperature_c, pressure_bar, mass_flow_kgh,
            mole_flow_kmolh, vap_frac, vol_flow_m3h,
            enthalpy_kjkg, enthalpy_kjkmol, enthalpy_flow_kw, stream_type, raw_json
        )
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        [
            (
                case_id,
                s.get("name"),
                s.get("temperature_c"),
                s.get("pressure_bar"),
                s.get("mass_flow_kgh"),
                s.get("mole_flow_kmolh"),
                s.get("vap_frac"),
                s.get("vol_flow_m3h"),
                s.get("enthalpy_kjkg"),
                s.get("enthalpy_kjkmol"),
                s.get("enthalpy_flow_kw"),
                s.get("stream_type") or None,
                json.dumps(s.get("raw", {}), ensure_ascii=False),
            )
            for s in case.get("streams", [])
        ],
    )

    conn_rows = [
        (
            case_id,
            c.get("block"),
            c.get("direction"),
            c.get("stream"),
            c.get("side") or "",
            c.get("port") or "",
            c.get("stage"),
            c.get("source"),
            c.get("seq"),
        )
        for c in case.get("connections", [])
    ]
    if conn_rows:
        conn.executemany(
            """
            INSERT OR REPLACE INTO connections
                (case_id, block, direction, stream, side, port, stage, source, seq)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            conn_rows,
        )

    comp_rows = []
    for stream in case.get("streams", []):
        for comp in stream.get("composition") or []:
            comp_rows.append(
                (
                    case_id,
                    stream["name"],
                    comp["component"],
                    comp.get("x_liq"),
                    comp.get("y_vap"),
                    comp.get("mass_flow_kgh"),
                )
            )
    if comp_rows:
        conn.executemany(
            """
            INSERT INTO stream_components
                (case_id, stream, component, x_liq, y_vap, mass_flow_kgh)
            VALUES (?,?,?,?,?,?)
            """,
            comp_rows,
        )

    meta_rows = [
        (case_id, m.get("component"), m.get("cas"), m.get("dbname"))
        for m in (case.get("component_meta") or [])
        if m.get("component")
    ]
    # 组分字典是模型级、每次读取都是完整一份:先清后插,避免上一次的残留变成幽灵行
    conn.execute("DELETE FROM components WHERE case_id = ?", (case_id,))
    if meta_rows:
        conn.executemany(
            """
            INSERT OR REPLACE INTO components (case_id, component, cas, dbname)
            VALUES (?,?,?,?)
            """,
            meta_rows,
        )

    conn.executemany(
        """
        INSERT INTO blocks (case_id, name, type, duty_kw, power_kw, area_m2, nstage,
                            top_temp_c, bottom_temp_c, status, message,
                            head_m, flow_m3h, pump_eff, p_in_bar, p_out_bar, dp_bar,
                            rho_kgm3, pump_vap_frac, mu_cp, motor_kw, pv_bar, pv_source,
                            inlet_temp_c, outlet_temp_c, cold_in_temp_c, cold_out_temp_c,
                            outlet_vap_frac, cond_duty_kw, reb_duty_kw,
                            dh_kw, ref_kw, ref_kind, balance_state, balance_note, raw_json,
                            power_source,
                            ua_wk, hx_dtlm_c, hx_f_factor, hx_u_design_wm2k,
                            util_id, util_type, util_medium, util_t_in_c, util_t_out_c,
                            util_enth_in_kjkg, util_enth_out_kjkg, util_mass_flow_kgh,
                            util_isothermal, util_source)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,
                ?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        [
            (
                case_id,
                b.get("name"),
                b.get("type"),
                b.get("duty_kw"),
                b.get("power_kw"),
                b.get("area_m2"),
                b.get("nstage"),
                b.get("top_temp_c"),
                b.get("bottom_temp_c"),
                b.get("status"),
                b.get("message"),
                b.get("head_m"),
                b.get("flow_m3h"),
                b.get("pump_eff"),
                b.get("p_in_bar"),
                b.get("p_out_bar"),
                b.get("dp_bar"),
                b.get("rho_kgm3"),
                b.get("pump_vap_frac"),
                b.get("mu_cp"),
                b.get("motor_kw"),
                b.get("pv_bar"),
                b.get("pv_source"),
                b.get("inlet_temp_c"),
                b.get("outlet_temp_c"),
                b.get("cold_in_temp_c"),
                b.get("cold_out_temp_c"),
                b.get("outlet_vap_frac"),
                b.get("cond_duty_kw"),
                b.get("reb_duty_kw"),
                (b.get("balance") or {}).get("dh_kw"),
                (b.get("balance") or {}).get("ref_kw"),
                (b.get("balance") or {}).get("ref_kind"),
                (b.get("balance") or {}).get("balance_state"),
                (b.get("balance") or {}).get("balance_note"),
                json.dumps(b.get("raw", {}), ensure_ascii=False),
                b.get("power_source"),
                b.get("ua_wk"),
                b.get("hx_dtlm_c"),
                b.get("hx_f_factor"),
                b.get("hx_u_design_wm2k"),
                b.get("util_id"),
                b.get("util_type"),
                b.get("util_medium"),
                b.get("util_t_in_c"),
                b.get("util_t_out_c"),
                b.get("util_enth_in_kjkg"),
                b.get("util_enth_out_kjkg"),
                b.get("util_mass_flow_kgh"),
                b.get("util_isothermal"),
                b.get("util_source"),
            )
            for b in case.get("blocks", [])
        ],
    )

    stage_rows = []
    for col in case.get("columns", []):
        for st in col.get("stages", []):
            stage_rows.append(
                (
                    case_id,
                    col["block"],
                    st.get("stage"),
                    st.get("temperature_c"),
                    st.get("pressure_bar"),
                    st.get("liq_flow"),
                    st.get("vap_flow"),
                    st.get("duty_kw"),
                )
            )
    if stage_rows:
        conn.executemany(
            """
            INSERT INTO column_stages (case_id, block, stage, temperature_c, pressure_bar,
                                       liq_flow, vap_flow, duty_kw)
            VALUES (?,?,?,?,?,?,?,?)
            """,
            stage_rows,
        )

    conn.commit()
    return case_id


def inherit_pump_pv(conn: sqlite3.Connection, case_id: int) -> dict | None:
    """把**同一模型**更早工况里填过的 p_v 按位号搬到当前工况。

    只填空着的行(用户已经手填的不覆盖)。同模型按「同内容哈希 → 同文件路径」逐档
    找(见 `model_case_candidates`),找到第一份**确实填过 p_v** 的工况就停 ——
    模型每保存一版哈希就变,只认同哈希会让「改完再读」沿用不到。
    不跨模型搬:不同模型里同一个位号未必是同一种液体(同名但不同路径也不搬)。
    返回 {source_case_id, source_read_at, match, copied, skipped};
    没有可沿用的返回 source_case_id=None。
    """
    exists = conn.execute("SELECT id FROM cases WHERE id=?", (case_id,)).fetchone()
    if exists is None:
        return None
    source = None
    for candidate in model_case_candidates(conn, case_id):
        filled = conn.execute(
            "SELECT COUNT(*) AS n FROM blocks WHERE case_id=? AND pv_bar IS NOT NULL",
            (candidate["case_id"],),
        ).fetchone()["n"]
        if filled:
            source = candidate
            break
    if source is None:
        return {
            "source_case_id": None,
            "source_read_at": None,
            "match": None,
            "copied": 0,
            "skipped": 0,
        }

    rows = conn.execute(
        "SELECT name, pv_bar, pv_source FROM blocks WHERE case_id=? AND pv_bar IS NOT NULL",
        (source["case_id"],),
    ).fetchall()
    copied = skipped = 0
    for row in rows:
        cur = conn.execute(
            "UPDATE blocks SET pv_bar=?, pv_source=? WHERE case_id=? AND name=? AND pv_bar IS NULL",
            (row["pv_bar"], row["pv_source"], case_id, row["name"]),
        )
        if cur.rowcount:
            copied += 1
        else:
            skipped += 1
    conn.commit()
    return {
        "source_case_id": source["case_id"],
        "source_read_at": source["read_at"],
        "match": source["match"],
        "copied": copied,
        "skipped": skipped,
    }


# ---------------------------------------------------------------- 查询


def set_pump_pv(
    conn: sqlite3.Connection, case_id: int, block: str, pv_bar, source: str | None = "manual"
) -> bool:
    """写入一台泵的饱和蒸气压(bar)与来源。传 None 表示清空(来源一并清空)。

    口径:p_v 优先取 Aspen 进口流股的泡点压力(见 docs/aspen-field-map.md §13.2);
    这里只处理**手填补位**——Aspen 没给出读数、或用户要改用厂家实测值时才写,
    来源记为 manual,页面参数卡上会标出来。重新读取工况会用 Aspen 的值覆盖手填值。
    NPSHₐ 直接拿它与 Aspen 的进口压力相减,所以两者必须同基准。
    返回是否真的更新到了行(设备名写错时返回 False,不静默成功)。
    """
    src = source if pv_bar is not None else None
    cur = conn.execute(
        "UPDATE blocks SET pv_bar=?, pv_source=? WHERE case_id=? AND name=?",
        (pv_bar, src, case_id, block),
    )
    conn.commit()
    return cur.rowcount > 0


def list_cases(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT id, read_at, model_name, severity, converged, stream_count, block_count "
        "FROM cases ORDER BY id DESC"
    ).fetchall()


def get_case(conn: sqlite3.Connection, case_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()


def latest_case(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM cases ORDER BY id DESC LIMIT 1").fetchone()


def read_streams(conn: sqlite3.Connection, case_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM streams WHERE case_id = ? ORDER BY name", (case_id,)
    ).fetchall()


def read_blocks(conn: sqlite3.Connection, case_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM blocks WHERE case_id = ? ORDER BY name", (case_id,)
    ).fetchall()


def read_connections(conn: sqlite3.Connection, case_id: int) -> list[sqlite3.Row]:
    """某个工况的设备 ↔ 流股连接关系(按写入顺序)。"""
    return conn.execute(
        "SELECT block, direction, stream, side, port, stage, source, seq "
        "FROM connections WHERE case_id = ? ORDER BY seq, block, direction, stream",
        (case_id,),
    ).fetchall()


def read_column_stages(conn: sqlite3.Connection, case_id: int, block: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM column_stages WHERE case_id = ? AND block = ? ORDER BY stage",
        (case_id, block),
    ).fetchall()


def balance_summary(conn: sqlite3.Connection, case_id: int) -> dict:
    """某个工况的焓平衡四态台数(给首页仪表盘用)。"""
    counts = {"ok": 0, "bad": 0, "no_data": 0, "skip": 0}
    for row in conn.execute(
        "SELECT balance_state, COUNT(*) AS n FROM blocks WHERE case_id = ? GROUP BY balance_state",
        (case_id,),
    ):
        key = row["balance_state"]
        if key in counts:
            counts[key] = row["n"]
    return counts


def list_columns(conn: sqlite3.Connection, case_id: int) -> list[sqlite3.Row]:
    """某个工况里存了剖面的塔。"""
    return conn.execute(
        "SELECT block, COUNT(*) AS stage_count FROM column_stages "
        "WHERE case_id = ? GROUP BY block ORDER BY block",
        (case_id,),
    ).fetchall()


# ---------------------------------------------------------------- 流股组成(按需读)


def read_stream_composition(
    conn: sqlite3.Connection, case_id: int, stream: str
) -> list[sqlite3.Row]:
    """某条流股已存的组成;没读过返回空列表(不区分"0 组分")。"""
    return conn.execute(
        "SELECT component, x_liq, y_vap, mass_flow_kgh FROM stream_components "
        "WHERE case_id = ? AND stream = ? ORDER BY component",
        (case_id, stream),
    ).fetchall()


def save_stream_composition(
    conn: sqlite3.Connection, case_id: int, stream: str, rows: list[dict]
) -> int:
    """把一条流股的组成整条替换进工况库,返回写入条数。

    只有"点开看过"的流股才会走到这里 —— 组成默认不读,全量读会让耗时从 9 s 涨到 41 s。

    先删旧记录再插入,并且同一个事务:只做 INSERT OR REPLACE 时,若这次读出的
    组分比上次少(fill_composition.py --force 重读就是这样),多出来的旧组分
    会留在库里,页面和 AI 导出会把新旧两版混在一起。空列表也要清 —— 那表示
    "这次确实没有组分",不是"别动库里那份"。
    """
    try:
        conn.execute(
            "DELETE FROM stream_components WHERE case_id = ? AND stream = ?",
            (case_id, stream),
        )
        if rows:
            conn.executemany(
                """
                INSERT INTO stream_components
                    (case_id, stream, component, x_liq, y_vap, mass_flow_kgh)
                VALUES (?,?,?,?,?,?)
                """,
                [
                    (
                        case_id,
                        stream,
                        r["component"],
                        r.get("x_liq"),
                        r.get("y_vap"),
                        r.get("mass_flow_kgh"),
                    )
                    for r in rows
                ],
            )
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        raise
    return len(rows)


def list_composed_streams(conn: sqlite3.Connection, case_id: int) -> list[str]:
    """这个工况里已经读过组成的流股名。"""
    return [
        r["stream"]
        for r in conn.execute(
            "SELECT DISTINCT stream FROM stream_components WHERE case_id = ? ORDER BY stream",
            (case_id,),
        )
    ]


def read_all_composition(conn: sqlite3.Connection, case_id: int) -> list[sqlite3.Row]:
    """整个工况已存的组成(按流股、组分排序),给 AI 分析包用。"""
    return conn.execute(
        "SELECT stream, component, x_liq, y_vap, mass_flow_kgh FROM stream_components "
        "WHERE case_id = ? ORDER BY stream, component",
        (case_id,),
    ).fetchall()


def read_components(conn: sqlite3.Connection, case_id: int) -> list[sqlite3.Row]:
    """这个工况已存的组分字典;没读过返回空列表(调用方据此决定要不要去 Aspen 现读)。"""
    return conn.execute(
        "SELECT component, cas, dbname FROM components WHERE case_id = ? ORDER BY component",
        (case_id,),
    ).fetchall()


def save_components(conn: sqlite3.Connection, case_id: int, rows: list[dict]) -> int:
    """整份替换组分字典,返回写入条数。

    和组成一样整份替换:同一份模型重新读过之后,组分可能变少,
    留着旧行会让页面显示出上一版模型的组分。
    """
    try:
        conn.execute("DELETE FROM components WHERE case_id = ?", (case_id,))
        if rows:
            conn.executemany(
                """
                INSERT OR REPLACE INTO components (case_id, component, cas, dbname)
                VALUES (?,?,?,?)
                """,
                [
                    (case_id, r.get("component"), r.get("cas"), r.get("dbname"))
                    for r in rows
                    if r.get("component")
                ],
            )
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        raise
    return len(rows)


def read_component_cas(conn: sqlite3.Connection, model_name: str) -> dict[str, str]:
    """这个模型手填过的组分 CAS:{组分 → CAS};没填过返回空 dict。"""
    name = str(model_name or "").strip()
    if not name:
        return {}
    return {
        r["component"]: r["cas"]
        for r in conn.execute(
            "SELECT component, cas FROM component_cas WHERE model_name = ? ORDER BY component",
            (name,),
        )
    }


def save_component_cas(
    conn: sqlite3.Connection, model_name: str, component: str, cas: str | None
) -> bool:
    """写一条手填 CAS;cas 为空表示清除。返回是否写到了东西。"""
    name = str(model_name or "").strip()
    comp = str(component or "").strip()
    if not name or not comp:
        return False
    if not cas:
        cur = conn.execute(
            "DELETE FROM component_cas WHERE model_name = ? AND component = ?", (name, comp)
        )
        conn.commit()
        return cur.rowcount > 0
    conn.execute(
        """
        INSERT INTO component_cas (model_name, component, cas, updated_at)
        VALUES (?,?,?,?)
        ON CONFLICT(model_name, component)
        DO UPDATE SET cas = excluded.cas, updated_at = excluded.updated_at
        """,
        (name, comp, str(cas), _now()),
    )
    conn.commit()
    return True


def previous_case_same_model(conn: sqlite3.Connection, case_id: int) -> int | None:
    """同一模型里更早的一个工况 id;没有返回 None。

    按模型身份键匹配(内容哈希优先、老工况退回文件名),与
    `model_identity.key_of()` 口径一致 —— 别只改这一处。
    """
    from app.design import model_identity

    target = conn.execute(
        "SELECT model_hash, model_name FROM cases WHERE id = ?", (case_id,)
    ).fetchone()
    if target is None:
        return None
    key = model_identity.key_of(target["model_hash"], target["model_name"])
    if not key:
        return None
    row = conn.execute(
        """
        SELECT id FROM cases
        WHERE id < ?
          AND (CASE WHEN model_hash IS NOT NULL AND model_hash <> ''
                    THEN 'sha256:' || model_hash
                    ELSE COALESCE(model_name, '') END) = ?
        ORDER BY id DESC LIMIT 1
        """,
        (case_id, key),
    ).fetchone()
    return int(row["id"]) if row else None


def read_pump_design(conn: sqlite3.Connection, model_name: str, block: str) -> dict | None:
    """某台泵手填的设计参数;没填过返回 None。

    zeta_json 原样透传(不解析):库里万一存了坏 JSON,也不能让 ΔZ / Σhf 一起读不出来。
    """
    row = conn.execute(
        "SELECT dz_m, hf_m, l_m, zeta_json FROM pump_design WHERE model_name = ? AND block = ?",
        (str(model_name or "").strip(), str(block or "").strip()),
    ).fetchone()
    if row is None:
        return None
    return {
        "dz_m": row["dz_m"],
        "hf_m": row["hf_m"],
        "l_m": row["l_m"],
        "zeta_json": row["zeta_json"],
    }


def save_pump_design(
    conn: sqlite3.Connection,
    model_name: str,
    block: str,
    dz_m,
    hf_m,
    l_m=None,
    zeta_json: str | None = None,
) -> bool:
    """写一台泵的手填设计参数;所有项都空表示清除。返回是否写到东西。

    zeta_json 是 API 层校验过的 JSON 文本,库层只存不解析,也不补默认值。
    新增参数放在末尾且可缺省,老调用点 `save_pump_design(c, m, b, dz, hf)` 语义不变。
    """
    name = str(model_name or "").strip()
    key = str(block or "").strip()
    if not name or not key:
        return False
    if all(v is None for v in (dz_m, hf_m, l_m, zeta_json)):
        cur = conn.execute(
            "DELETE FROM pump_design WHERE model_name = ? AND block = ?", (name, key)
        )
        conn.commit()
        return cur.rowcount > 0
    conn.execute(
        """
        INSERT INTO pump_design
            (model_name, block, dz_m, hf_m, l_m, zeta_json, updated_at)
        VALUES (?,?,?,?,?,?,?)
        ON CONFLICT(model_name, block)
        DO UPDATE SET dz_m = excluded.dz_m, hf_m = excluded.hf_m,
                      l_m = excluded.l_m, zeta_json = excluded.zeta_json,
                      updated_at = excluded.updated_at
        """,
        (name, key, dz_m, hf_m, l_m, zeta_json, _now()),
    )
    conn.commit()
    return True


# ---------------------------------------------------------------- 选型台账

SELECTION_FIELDS = (
    "model_no",
    "pump_name",
    "qty",
    "material",
    "motor_kw",
    "npshr_m",
    "margin_m",
    "note",
)


def model_key(conn: sqlite3.Connection, case_id: int) -> str:
    """这个工况的模型身份键;没这个工况返回空串。

    所有「按模型挂」的读写都走这里,别再各自从 cases 里直接取 model_name,
    否则身份口径又会出现只改一处的分叉。
    """
    from app.design import model_identity

    row = conn.execute(
        "SELECT model_hash, model_name FROM cases WHERE id = ?", (case_id,)
    ).fetchone()
    if row is None:
        return ""
    return model_identity.key_of(row["model_hash"], row["model_name"])


def read_pump_selection(conn: sqlite3.Connection, key: str, block: str) -> dict | None:
    """某台泵手填的选型结果;没填过返回 None。"""
    key = str(key or "").strip()
    name = str(block or "").strip()
    if not key or not name:
        return None
    row = conn.execute(
        f"SELECT {', '.join(SELECTION_FIELDS)} FROM pump_selection "
        "WHERE model_key = ? AND block = ?",
        (key, name),
    ).fetchone()
    return dict(row) if row is not None else None


def save_pump_selection(conn: sqlite3.Connection, key: str, block: str, values: dict) -> bool:
    """写一台泵的选型结果;所有字段都空表示清除。返回是否写到东西。

    values 已由 API 层校验,这里只做持久化:不补默认值、不算任何数值。
    只更新传进来的字段,没传的保留原值(支持只改一个字段)。
    """
    key = str(key or "").strip()
    name = str(block or "").strip()
    if not key or not name:
        return False
    fields = [f for f in SELECTION_FIELDS if f in values]
    vals = [values[f] for f in fields]
    if not vals or all(v is None or v == "" for v in vals):
        cur = conn.execute(
            "DELETE FROM pump_selection WHERE model_key = ? AND block = ?", (key, name)
        )
        conn.commit()
        return cur.rowcount > 0
    cols = ", ".join(("model_key", "block", *fields, "updated_at"))
    marks = ", ".join("?" for _ in range(len(fields) + 3))
    updates = ", ".join(f"{f} = excluded.{f}" for f in fields)
    conn.execute(
        f"""
        INSERT INTO pump_selection ({cols}) VALUES ({marks})
        ON CONFLICT(model_key, block)
        DO UPDATE SET {updates}, updated_at = excluded.updated_at
        """,
        (key, name, *vals, _now()),
    )
    conn.commit()
    return True


def read_cas_map(
    conn: sqlite3.Connection, case_id: int, model_name: str | None = None
) -> dict[str, str]:
    """组分 → CAS 的合并视图:Aspen / 模型文件读到的优先,读不到才用手填的。

    手填只补空缺 —— 读得到的时候以模型为准,免得手误覆盖真实读数。
    手填表按**模型身份键**取(hash 优先、老工况退回文件名);第三参数只作
    库里查不到该工况时的兜底,调用方不必再自己拼 model_name。
    """
    out = {
        r["component"]: r["cas"]
        for r in conn.execute(
            "SELECT component, cas FROM components WHERE case_id = ? AND cas IS NOT NULL",
            (case_id,),
        )
    }
    key = model_key(conn, case_id) or str(model_name or "").strip()
    if key:
        for comp, cas in read_component_cas(conn, key).items():
            out.setdefault(comp, cas)
    return out


def delete_case(conn: sqlite3.Connection, case_id: int) -> dict:
    """删掉一个工况及其全部明细,返回各表删除的行数。

    明细表显式删除,不依赖 `ON DELETE CASCADE`(外键 pragma 在不同连接上未必生效)。
    """
    counts: dict[str, int] = {}
    for table in (
        "components",
        "connections",
        "stream_components",
        "column_stages",
        "blocks",
        "streams",
    ):
        cur = conn.execute(f"DELETE FROM {table} WHERE case_id = ?", (case_id,))
        counts[table] = cur.rowcount
    conn.execute("DELETE FROM cases WHERE id = ?", (case_id,))
    conn.commit()
    return counts


# ------------------------------------------------ 同模型旧版本兜底(2026-11-19)
#
# 身份键 = 模型文件内容 sha256。模型每保存一次内容就换一版,哈希随之改变,
# 于是「改完再读」会被当成另一个模型:pump_selection / pump_design /
# component_cas 全部查不到(行还在库里),p_v 与工段边界也沿用不到。
# 下面只提供**候选**,由调用方决定是否采用,并在界面上标出来源 ——
# 不悄悄换键,也不跨模型搬数值(不同模型里同一个位号未必是同一种液体)。


def model_case_candidates(conn: sqlite3.Connection, case_id: int) -> list[dict]:
    """比当前工况更早的**同一份模型文件**的工况,按可信度分两档排序。

    档位(`match`):
      * `same-version` —— 身份键完全相同(同一内容哈希 / 都退回文件名);
      * `same-path`    —— 同一份模型文件(路径相同)、内容已变(保存过)。

    **不按文件名匹配**:同名不同路径可能是别人发来的另一份模型,拿它的手填值
    会串库 —— 这正是当初把身份从文件名升级成内容哈希要解决的问题。模型只是
    被移动 / 改名而内容没动时,哈希不变,仍会落在 `same-version` 档。

    档内按工况 id 倒序(最近的在前)。返回 [{case_id, read_at, match}]。
    """
    from app.design import model_identity

    target = conn.execute(
        "SELECT id, model_path, model_name, model_hash FROM cases WHERE id = ?", (case_id,)
    ).fetchone()
    if target is None:
        return []
    target_key = model_identity.key_of(target["model_hash"], target["model_name"])
    path = str(target["model_path"] or "").strip()

    tiers: dict[str, list[dict]] = {"same-version": [], "same-path": []}
    for row in conn.execute(
        "SELECT id, model_path, model_name, model_hash, read_at FROM cases WHERE id < ?",
        (case_id,),
    ):
        if target_key and model_identity.key_of(row["model_hash"], row["model_name"]) == target_key:
            tier = "same-version"
        elif path and str(row["model_path"] or "").strip() == path:
            tier = "same-path"
        else:
            continue
        tiers[tier].append({"case_id": int(row["id"]), "read_at": row["read_at"], "match": tier})

    out: list[dict] = []
    for tier in ("same-version", "same-path"):
        out.extend(sorted(tiers[tier], key=lambda entry: entry["case_id"], reverse=True))
    return out


def previous_model_case(conn: sqlite3.Connection, case_id: int) -> dict | None:
    """同模型更早的一个工况(宽松:哈希变了也认,只要路径 / 名字对得上)。

    返回 {case_id, read_at, match};没有返回 None。只给「沿用」类操作做候选,
    真正写不写由用户点按钮决定。
    """
    candidates = model_case_candidates(conn, case_id)
    return candidates[0] if candidates else None


def find_pump_selection(conn: sqlite3.Connection, case_id: int, block: str) -> dict:
    """读一台泵的选型台账:当前身份键优先,没有就借同模型旧版本。

    返回 `{"row", "key", "via", "source"}`,其中
      * `via="current"`    —— 当前键下就有,`source=None`;
      * `via="same-model"` —— 借的同模型旧版本,`source={case_id, read_at, match}`;
      * `via="none"`       —— 哪里都没有,`row=None`(界面显示空表,不编值)。
    """
    key = model_key(conn, case_id)
    row = read_pump_selection(conn, key, block)
    if row is not None:
        return {"row": row, "key": key, "via": "current", "source": None}
    for candidate in model_case_candidates(conn, case_id):
        sibling_key = model_key(conn, candidate["case_id"])
        if not sibling_key or sibling_key == key:
            continue
        row = read_pump_selection(conn, sibling_key, block)
        if row is not None:
            return {"row": row, "key": sibling_key, "via": "same-model", "source": candidate}
    return {"row": None, "key": key, "via": "none", "source": None}


def find_pump_design(conn: sqlite3.Connection, case_id: int, block: str) -> dict:
    """读一台泵的设计扬程参数;兜底口径与 `find_pump_selection` 相同。"""
    key = model_key(conn, case_id)
    row = read_pump_design(conn, key, block)
    if row is not None:
        return {"row": row, "key": key, "via": "current", "source": None}
    for candidate in model_case_candidates(conn, case_id):
        sibling_key = model_key(conn, candidate["case_id"])
        if not sibling_key or sibling_key == key:
            continue
        row = read_pump_design(conn, sibling_key, block)
        if row is not None:
            return {"row": row, "key": sibling_key, "via": "same-model", "source": candidate}
    return {"row": None, "key": key, "via": "none", "source": None}


# ---------------------------------------------------------------- 管段记录(泵 ↔ 管道页共享)
#
# 一份记录 = 一条流股(一根管子),两侧泵引用同一行。只存输入,Σhf 实时算。
# 字段与 `app/design/pump_line.py` 的 `run` 参数一一对应;API 层负责校验,
# 这里只做持久化与乐观锁。


class VersionConflict(RuntimeError):
    """提交的版本号与库里的不一致(有人在别处改过)。"""

    def __init__(self, current: int):
        self.current_version = int(current)
        super().__init__("pipe_run 版本冲突")


RUN_NUM_FIELDS = (
    "l_m",
    "zeta_sum",
    "lambda_manual",
    "dz_m",
    "dn_override",
    "od_override_mm",
    "wall_override_mm",
    "mu_cp",
)
RUN_INPUT_FIELDS = (*RUN_NUM_FIELDS, "lambda_method", "fittings_json", "note")


def _run_row(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    data = {k: row[k] for k in (*RUN_INPUT_FIELDS, "version", "updated_at")}
    raw = data.get("fittings_json")
    try:
        data["fittings"] = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        data["fittings"] = {}  # 坏 JSON 只影响管件数量,不让整行读不出来
    return data


def read_pipe_run(conn: sqlite3.Connection, key: str, stream: str) -> dict | None:
    """读一条管段记录(当前身份键);没有返回 None。"""
    key = str(key or "").strip()
    name = str(stream or "").strip()
    if not key or not name:
        return None
    row = conn.execute(
        f"SELECT {', '.join((*RUN_INPUT_FIELDS, 'version', 'updated_at'))} "
        "FROM pipe_run WHERE model_key = ? AND stream = ?",
        (key, name),
    ).fetchone()
    return _run_row(row)


def save_pipe_run(
    conn: sqlite3.Connection,
    key: str,
    stream: str,
    values: dict,
    expected_version: int = 0,
) -> tuple[bool, int]:
    """写一条管段记录,返回 `(是否写入, 新版本号)`;全空即删行。

    `expected_version` 是客户端读到的版本:与库里不一致就抛 `VersionConflict`,
    不静默覆盖(两个页面都能写同一行,这是唯一的冲突出口)。
    """
    key = str(key or "").strip()
    name = str(stream or "").strip()
    if not key or not name:
        return False, 0

    row = conn.execute(
        "SELECT version FROM pipe_run WHERE model_key = ? AND stream = ?", (key, name)
    ).fetchone()
    current = int(row["version"]) if row is not None else 0
    if int(expected_version or 0) != current:
        raise VersionConflict(current)

    vals = {k: values.get(k) for k in RUN_INPUT_FIELDS}
    empty = (
        not vals.get("fittings_json")
        and not vals.get("note")
        and all(vals.get(k) is None for k in RUN_NUM_FIELDS)
        and not vals.get("lambda_method")
    )
    if empty:
        if row is not None:
            conn.execute("DELETE FROM pipe_run WHERE model_key = ? AND stream = ?", (key, name))
            conn.commit()
        return False, 0

    next_version = current + 1
    cols = ", ".join(("model_key", "stream", *RUN_INPUT_FIELDS, "version", "updated_at"))
    marks = ", ".join("?" for _ in range(len(RUN_INPUT_FIELDS) + 4))
    updates = ", ".join(f"{f} = excluded.{f}" for f in RUN_INPUT_FIELDS)
    conn.execute(
        f"""
        INSERT INTO pipe_run ({cols}) VALUES ({marks})
        ON CONFLICT(model_key, stream)
        DO UPDATE SET {updates}, version = excluded.version, updated_at = excluded.updated_at
        """,
        (
            key,
            name,
            *(vals.get(f) for f in RUN_INPUT_FIELDS),
            next_version,
            _now(),
        ),
    )
    conn.commit()
    return True, next_version


def find_pipe_run(conn: sqlite3.Connection, case_id: int, stream: str) -> dict:
    """读一条管段记录:当前身份键优先,没有就借同模型旧版本(口径同台账)。"""
    key = model_key(conn, case_id)
    row = read_pipe_run(conn, key, stream)
    if row is not None:
        return {"row": row, "key": key, "via": "current", "source": None}
    for candidate in model_case_candidates(conn, case_id):
        sibling_key = model_key(conn, candidate["case_id"])
        if not sibling_key or sibling_key == key:
            continue
        row = read_pipe_run(conn, sibling_key, stream)
        if row is not None:
            return {"row": row, "key": sibling_key, "via": "same-model", "source": candidate}
    return {"row": None, "key": key, "via": "none", "source": None}


def pipe_runs_for(conn: sqlite3.Connection, case_id: int, streams) -> tuple[dict, dict]:
    """一次取多条流股的管段记录(给泵两侧与导出用)。

    返回 `({stream: 行}, {stream: 来源})`;来源与 `find_pipe_run` 同口径,
    只在确实借了旧版本时才有值。
    """
    rows: dict[str, dict] = {}
    sources: dict[str, dict] = {}
    for stream in {str(s) for s in streams or [] if s}:
        found = find_pipe_run(conn, case_id, stream)
        if found["row"] is not None:
            rows[stream] = found["row"]
            if found["source"]:
                sources[stream] = found["source"]
    return rows, sources


def read_pipe_options(conn: sqlite3.Connection, key: str) -> dict | None:
    """该模型的管道页参数;没存过返回 None(调用方用内置默认值)。"""
    key = str(key or "").strip()
    if not key:
        return None
    row = conn.execute(
        "SELECT options_json FROM pipe_setting WHERE model_key = ?", (key,)
    ).fetchone()
    if row is None:
        return None
    try:
        data = json.loads(row["options_json"])
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def save_pipe_options(conn: sqlite3.Connection, key: str, options: dict) -> bool:
    """存该模型的管道页参数;整份替换(None / 空对象 = 删除,回到默认)。"""
    key = str(key or "").strip()
    if not key:
        return False
    if not options:
        cur = conn.execute("DELETE FROM pipe_setting WHERE model_key = ?", (key,))
        conn.commit()
        return cur.rowcount > 0
    conn.execute(
        """
        INSERT INTO pipe_setting (model_key, options_json, updated_at)
        VALUES (?,?,?)
        ON CONFLICT(model_key)
        DO UPDATE SET options_json = excluded.options_json, updated_at = excluded.updated_at
        """,
        (key, json.dumps(options, ensure_ascii=False, separators=(",", ":")), _now()),
    )
    conn.commit()
    return True


def read_pump_stream_pick(conn: sqlite3.Connection, key: str, block: str) -> dict:
    """这台泵人工指定的吸入 / 排出流股(空值 = 仍按拓扑自动认)。"""
    key = str(key or "").strip()
    name = str(block or "").strip()
    if not key or not name:
        return {"suction": None, "discharge": None}
    row = conn.execute(
        "SELECT suction_stream, discharge_stream FROM pump_design "
        "WHERE model_name = ? AND block = ?",
        (key, name),
    ).fetchone()
    if row is None:
        return {"suction": None, "discharge": None}
    return {"suction": row["suction_stream"], "discharge": row["discharge_stream"]}


def save_pump_stream_pick(
    conn: sqlite3.Connection,
    key: str,
    block: str,
    suction=None,
    discharge=None,
) -> bool:
    """存人工指定的流股;只写这一项,不动 L / Σζ / 台账。"""
    key = str(key or "").strip()
    name = str(block or "").strip()
    if not key or not name:
        return False
    conn.execute(
        """
        INSERT INTO pump_design (model_name, block, suction_stream, discharge_stream, updated_at)
        VALUES (?,?,?,?,?)
        ON CONFLICT(model_name, block)
        DO UPDATE SET suction_stream = excluded.suction_stream,
                      discharge_stream = excluded.discharge_stream,
                      updated_at = excluded.updated_at
        """,
        (key, name, suction, discharge, _now()),
    )
    conn.commit()
    return True


def read_pump_design_legacy(conn: sqlite3.Connection, key: str, block: str) -> dict | None:
    """旧 `pump_design` 行(含迁移决策字段),只给迁移向导读。"""
    key = str(key or "").strip()
    name = str(block or "").strip()
    if not key or not name:
        return None
    row = conn.execute(
        "SELECT dz_m, hf_m, l_m, zeta_json, legacy_split, legacy_total_hf "
        "FROM pump_design WHERE model_name = ? AND block = ?",
        (key, name),
    ).fetchone()
    return dict(row) if row is not None else None


def save_legacy_split(
    conn: sqlite3.Connection,
    key: str,
    block: str,
    split: str,
    total_hf=None,
) -> bool:
    """记下旧 Σhf 的归属(suction / discharge / total),下次不再问。"""
    key = str(key or "").strip()
    name = str(block or "").strip()
    if not key or not name or split not in ("suction", "discharge", "total"):
        return False
    conn.execute(
        """
        INSERT INTO pump_design (model_name, block, legacy_split, legacy_total_hf, updated_at)
        VALUES (?,?,?,?,?)
        ON CONFLICT(model_name, block)
        DO UPDATE SET legacy_split = excluded.legacy_split,
                      legacy_total_hf = excluded.legacy_total_hf,
                      updated_at = excluded.updated_at
        """,
        (key, name, split, total_hf, _now()),
    )
    conn.commit()
    return True


# ---------------------------------------------------------------- 换热器(L1/L2)

_HX_DESIGN_COLUMNS = (
    "utility_id",
    "utility_mode",
    "utility_key",
    "utility_t_in_c",
    "utility_t_out_c",
    "utility_phase",
    "tube_fluid",
    "tube_fluid_source",
    "p_design_tube_bar",
    "p_design_shell_bar",
    "t_design_tube_c",
    "t_design_shell_c",
    "dp_allow_tube_bar",
    "dp_allow_shell_bar",
    "t_design_offset_c",
    "fouling_tube",
    "fouling_shell",
    "fouling_tube_key",
    "fouling_shell_key",
    "u_assumed",
    "u_ref_key",
    "margin",
    "f_correction",
    "area_source",
    "area_manual_m2",
    "area_nominal_m2",
    "geom_tube_od_mm",
    "geom_tube_wall_mm",
    "geom_tube_length_mm",
    "geom_tube_passes",
    "geom_tube_pitch_mm",
    "geom_tube_count",
    "geom_arrangement",
    "geom_shell_od_mm",
    "geom_shell_id_mm",
    "geom_baffle_type",
    "geom_baffle_spacing_mm",
    "geom_baffle_cut",
    "geom_baffle_orient",
    "geom_source",
    "std_row_key",
    "nozzle_tube_in_mm",
    "nozzle_tube_out_mm",
    "nozzle_shell_in_mm",
    "nozzle_shell_out_mm",
    "head_code",
    "shell_code",
    "rear_code",
    "bundle_grade",
    "note",
)
_HX_SELECTION_COLUMNS = (
    "model_no",
    "service_name",
    "qty",
    "shell_material",
    "tube_material",
    "std_code",
    "note",
)


def save_hx_design(conn: sqlite3.Connection, model_key: str, block: str, values: dict) -> bool:
    """写一台设备的换热器设计输入(upsert,version 自增)。

    只写 `_HX_DESIGN_COLUMNS` 里的列;未知键直接忽略,避免拼 SQL 注入。
    values 为空也允许写,但至少要有一列,否则返回 False。
    """
    clean = {k: values[k] for k in _HX_DESIGN_COLUMNS if k in values}
    if not model_key or not block or not clean:
        return False
    clean["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    columns = ["model_key", "block", *clean.keys(), "version"]
    placeholders = ",".join("?" for _ in columns)
    updates = ",".join(f"{k}=excluded.{k}" for k in clean)
    sql = (
        f"INSERT INTO hx_design ({','.join(columns)}) VALUES ({placeholders}) "
        f"ON CONFLICT(model_key, block) DO UPDATE SET {updates}, "
        "version=hx_design.version+1"
    )
    conn.execute(sql, [model_key, block, *clean.values(), 0])
    conn.commit()
    return True


def read_hx_design(conn: sqlite3.Connection, model_key: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM hx_design WHERE model_key=? ORDER BY block", (model_key,)
    ).fetchall()


def get_hx_design(conn: sqlite3.Connection, model_key: str, block: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM hx_design WHERE model_key=? AND block=?", (model_key, block)
    ).fetchone()
    return dict(row) if row else None


def save_hx_selection(conn: sqlite3.Connection, model_key: str, block: str, values: dict) -> bool:
    """写选型台账(upsert)。"""
    clean = {k: values[k] for k in _HX_SELECTION_COLUMNS if k in values}
    if not model_key or not block or not clean:
        return False
    clean["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    columns = ["model_key", "block", *clean.keys()]
    placeholders = ",".join("?" for _ in columns)
    updates = ",".join(f"{k}=excluded.{k}" for k in clean)
    sql = (
        f"INSERT INTO hx_selection ({','.join(columns)}) VALUES ({placeholders}) "
        f"ON CONFLICT(model_key, block) DO UPDATE SET {updates}"
    )
    conn.execute(sql, [model_key, block, *clean.values()])
    conn.commit()
    return True


def read_hx_selection(conn: sqlite3.Connection, model_key: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM hx_selection WHERE model_key=? ORDER BY block", (model_key,)
    ).fetchall()


def save_hx_props(conn: sqlite3.Connection, case_id: int, stream: str, values: dict) -> bool:
    """写一条物性缓存(Phase 2 用)。`unit_gaps` 传列表,入库存 JSON。"""
    clean = {k: values[k] for k in ("mu_cp", "cp_jkgk", "k_wmk", "source") if k in values}
    if "unit_gaps" in values:
        clean["unit_gaps"] = json.dumps(list(values["unit_gaps"] or []), ensure_ascii=False)
    if not case_id or not stream or not clean:
        return False
    clean["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    columns = ["case_id", "stream", *clean.keys()]
    placeholders = ",".join("?" for _ in columns)
    updates = ",".join(f"{k}=excluded.{k}" for k in clean)
    sql = (
        f"INSERT INTO hx_props ({','.join(columns)}) VALUES ({placeholders}) "
        f"ON CONFLICT(case_id, stream) DO UPDATE SET {updates}"
    )
    conn.execute(sql, [case_id, stream, *clean.values()])
    conn.commit()
    return True


def read_hx_props(conn: sqlite3.Connection, case_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM hx_props WHERE case_id=? ORDER BY stream", (case_id,)
    ).fetchall()


def find_component_cas(conn: sqlite3.Connection, case_id: int) -> dict:
    """手填组分 CAS:当前键优先,缺的组分再从同模型旧版本补。

    多个旧版本各填过几组分时会合并(就近优先),**已有值不覆盖**。
    返回 `{"rows", "via", "source", "sources"}`;`sources` 列出实际借到的工况。
    """
    key = model_key(conn, case_id)
    rows = dict(read_component_cas(conn, key))
    sources: list[dict] = []
    seen = {key} if key else set()
    for candidate in model_case_candidates(conn, case_id):
        sibling_key = model_key(conn, candidate["case_id"])
        if not sibling_key or sibling_key in seen:
            continue
        seen.add(sibling_key)
        borrowed = 0
        for comp, cas in read_component_cas(conn, sibling_key).items():
            if comp not in rows:
                rows[comp] = cas
                borrowed += 1
        if borrowed:
            sources.append({**candidate, "borrowed": borrowed})
    via = "same-model" if sources else ("current" if rows else "none")
    return {"rows": rows, "via": via, "source": sources[0] if sources else None, "sources": sources}

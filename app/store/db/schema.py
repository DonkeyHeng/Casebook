"""SQLite 建表、版本迁移与连接入口;列升级规则只集中在这里。"""

from __future__ import annotations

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
    elapsed_sec   REAL,
    source_kind  TEXT NOT NULL DEFAULT 'aspen_com',
    source_json   TEXT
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
    npsh_basis TEXT,               -- NULL/flange = 泵口法兰基准;surface = 上游液面压力基准
    p_surface_bar REAL,            -- surface 基准的上游液面/容器压力 bar(绝压)
    cv_dp_bar    REAL,             -- 调节阀设计压降 bar(人工输入,换算水头计入设计扬程)
    equip_dp_bar REAL,             -- 沿途其他设备压降 bar(人工输入,换算水头计入设计扬程)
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
    utility_p_op_bar   REAL,   -- 公用工程侧操作压力 bar(绝压,人工输入或预设可选 p_bar)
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
-- 厂商泵选型库(本机用户导入全局一份整体替换;内置中联官网表存 datasets/pump/,未导入时只读回退)。
CREATE TABLE IF NOT EXISTS pump_catalog_meta (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    source_name   TEXT NOT NULL,
    imported_at   TEXT NOT NULL,
    row_count     INTEGER NOT NULL,
    curve_count   INTEGER NOT NULL,
    source_kind   TEXT,                -- zhonglian(中联泵业官网表) / generic(通用曲线)
    skipped_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS pump_catalog_point (
    curve_key  TEXT NOT NULL,
    seq        INTEGER NOT NULL,
    model_no   TEXT NOT NULL,
    rpm        REAL,
    flow_m3h   REAL NOT NULL,
    head_m     REAL NOT NULL,
    eff        REAL,
    npshr_m    REAL,
    shaft_kw   REAL,                   -- 厂商样本轴功率(可选)
    motor_kw   REAL,                   -- 厂商样本配套电机功率(可选)
    product_type TEXT,                 -- 产品类型(如 自平衡多级泵)
    series     TEXT,                   -- 产品系列
    source_url TEXT,                   -- 官网详情链接
    PRIMARY KEY (curve_key, seq)
);
CREATE INDEX IF NOT EXISTS idx_pump_catalog_model ON pump_catalog_point(model_no, rpm);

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


_ADDED_COLUMNS = (
    ("unit_gaps", "INTEGER"),
    ("unit_gaps_json", "TEXT"),
    # 模型身份加固:老库补列后是 NULL,key_of() 会退回文件名,历史数据不失效
    ("model_hash", "TEXT"),
    ("source_kind", "TEXT NOT NULL DEFAULT 'aspen_com'"),
    ("source_json", "TEXT"),
)


_STREAM_ADDED_COLUMNS = (
    ("enthalpy_kjkg", "REAL"),
    ("enthalpy_kjkmol", "REAL"),
    ("enthalpy_flow_kw", "REAL"),
    # Aspen 节点属性 6 的可读类型(MATERIAL / HEAT / WORK),§19.1。
    # 老库是 NULL:选型侧按保守的名字 + 空结果判据退化,不误删物料流股。
    ("stream_type", "TEXT"),
)


_COMPONENT_ADDED_COLUMNS = (("mass_flow_kgh", "REAL"),)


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


_HX_PROPS_ADDED_COLUMNS = (("unit_gaps", "TEXT"),)

_HX_DESIGN_ADDED_COLUMNS = (("utility_p_op_bar", "REAL"),)

_PUMP_SELECTION_ADDED_COLUMNS = (
    ("npsh_basis", "TEXT"),
    ("p_surface_bar", "REAL"),
    ("cv_dp_bar", "REAL"),
    ("equip_dp_bar", "REAL"),
)
_PUMP_CATALOG_META_ADDED_COLUMNS = (
    ("source_kind", "TEXT"),
    ("skipped_count", "INTEGER NOT NULL DEFAULT 0"),
)
_PUMP_CATALOG_POINT_ADDED_COLUMNS = (
    ("shaft_kw", "REAL"),
    ("motor_kw", "REAL"),
    ("product_type", "TEXT"),
    ("series", "TEXT"),
    ("source_url", "TEXT"),
)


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
    have_hx_design = {row["name"] for row in conn.execute("PRAGMA table_info(hx_design)")}
    for name, ddl in _HX_DESIGN_ADDED_COLUMNS:
        if name not in have_hx_design:
            conn.execute(f"ALTER TABLE hx_design ADD COLUMN {name} {ddl}")
    have_pump_selection = {row["name"] for row in conn.execute("PRAGMA table_info(pump_selection)")}
    for name, ddl in _PUMP_SELECTION_ADDED_COLUMNS:
        if name not in have_pump_selection:
            conn.execute(f"ALTER TABLE pump_selection ADD COLUMN {name} {ddl}")
    have_pcm = {row["name"] for row in conn.execute("PRAGMA table_info(pump_catalog_meta)")}
    for name, ddl in _PUMP_CATALOG_META_ADDED_COLUMNS:
        if name not in have_pcm:
            conn.execute(f"ALTER TABLE pump_catalog_meta ADD COLUMN {name} {ddl}")
    have_pcp = {row["name"] for row in conn.execute("PRAGMA table_info(pump_catalog_point)")}
    for name, ddl in _PUMP_CATALOG_POINT_ADDED_COLUMNS:
        if name not in have_pcp:
            conn.execute(f"ALTER TABLE pump_catalog_point ADD COLUMN {name} {ddl}")

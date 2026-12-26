"""管道标准表加载与可变快照状态(兼容原 pipe.data 导入路径)。

纯常量、纯 CSV 校验与纯壁厚规则已拆到 std_tables / std_csv / std_rules;
所有读写全局路径、指针、快照的函数仍在本模块,保持外部对模块属性的重绑定语义。
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from app import paths

from .std_csv import (
    _canonical_std_text,  # noqa: F401
    _check_std_sizes,  # noqa: F401
    _check_std_stress,  # noqa: F401
    _is_missing_cell,  # noqa: F401
    _merge_rows,  # noqa: F401
    _norm_csv_text,  # noqa: F401
    _parse_size,  # noqa: F401
    _parse_std_number,  # noqa: F401
    _read_csv,  # noqa: F401
    _row_number,  # noqa: F401
    _same_path,  # noqa: F401
    _std_csv_rows,  # noqa: F401
    _validate_std_text,  # noqa: F401
)
from .std_rules import (
    _category_sort_key,  # noqa: F401
    _pick_rule,  # noqa: F401
    _ratio,  # noqa: F401
    looks_like_grade,
    material_code_for,
    min_wall_for_negative_deviation,
    minimum_wall,
    negative_deviation,
    plate_negative_deviation,
    project_grade,
    std_file_spec,
    welded_wall_series,
)
from .std_tables import (
    _GRADE_SHAPE,  # noqa: F401
    _IA_WALLS,  # noqa: F401
    _IA_WALLS_DN1000,  # noqa: F401
    _INF,  # noqa: F401
    _MISSING_CELL_TOKENS,  # noqa: F401
    _OD_RANGE_MM,  # noqa: F401
    _STD_DELIMITERS,  # noqa: F401
    _STRESS_RANGE_MPA,  # noqa: F401
    _WALL_RANGE_MM,  # noqa: F401
    CAST_IRON_CATEGORY,
    CAVITATION_ABS_KPA_RANGE,
    CAVITATION_PRESSURE_RISE_MPA,
    CAVITATION_TEMP_RANGE_C,
    CAVITATION_VELOCITY_MS,
    COLD_INSULATION_BELOW_C,
    DEEP_VACUUM_ABS_KPA,
    DEEP_VACUUM_HOT_TEMP_C,
    DEFAULT_WALL_TOL_GRADE,
    DESIGN_TEMP_MARGIN_C,
    DESIGN_TEMP_MARGIN_RANGE_C,
    DISALLOWED_DN,
    DN1000_STD_INNER_MM,
    DN1000_TOL_MAX_MM,
    DN_OD_VERIFIED,
    DN_TO_OD,
    GRADE_ALIASES,
    GRADE_CATEGORY,
    HEAT_RESISTANT_GRADE_RULES,
    HIGH_TEMP_NOTE_C,
    HP_SS_CORROSION_MM,
    HP_SS_FORCE_CODE,
    HP_SS_GRADES,
    HP_SS_MIN_WALL_MM,
    HP_SS_NEG_DEV_FACTOR,
    HP_SS_PRESSURE_BAND_MPA,
    HP_SS_STRESS_S30408,
    HP_SS_WELD_FACTOR,
    INSULATION_CODES,
    INSULATION_ON_TEMP_C,
    LEGACY_NONMATERIAL_NAME_PATTERN,
    LOW_TEMP_NOTE_C,
    MATERIAL_CODE_BY_GRADE,
    MATERIAL_CODE_RULES,
    MATERIAL_CODES,
    MATERIAL_STREAM_TYPES,
    MAX_DN,
    MAX_STD_FILE_BYTES,
    MIN_DN_PROCESS,
    MIN_WALL_BY_DN,
    OVERSIZE_TOLERANCE,
    PIPING_CLASS_MEDIA,
    PLATE_NEG_DEV_TABLE,
    PN_CODES,
    SETUP_GUIDE,
    STD_FILES,
    STRATIFIED_FLOW_MIN_DN,
    STREAM_NO_PATTERN,
    TEST_BRITTLE_MATERIAL_CODES,
    TEST_BURIED_MIN_MPA,
    TEST_FACTOR,
    TEST_MEDIA,
    TEST_PNEUMATIC_MAX_PD_MPA,
    TEST_PNEUMATIC_TEMP_CORRECTION,
    TEST_RATIO_CAP,
    TEST_TEMP_C,
    TEST_THICK_WALL_RATIO,
    TEST_VACUUM_MPA,
    TEST_WATER_DENSITY,
    VACUUM_ABS_KPA,
    VACUUM_BUCKLING_E_BY_MATERIAL,
    VACUUM_BUCKLING_E_MPA,
    VACUUM_BUCKLING_NU,
    VACUUM_BUCKLING_SF,
    VACUUM_BUCKLING_TEMP_LIMIT_C,
    VACUUM_EXTERNAL_MIN_DN,
    VACUUM_EXTERNAL_P_MPA,
    VACUUM_HOT_MIN_DN,
    VACUUM_HOT_MIN_WALL_MM,
    VACUUM_HOT_TEMP_C,
    VACUUM_PN_CODE,
    VACUUM_STIFFENER_MIN_DN,
    WALL_TOLERANCE_T8,
    WALL_TOLERANCE_T9,
    WELDED_DN1000_MIN_WALL_MM,
    WELDED_WALL_SERIES,
    WELDED_WALL_SERIES_BY_OD,
    Y_MAX_TEMP_AUSTENITIC_C,
    Y_MAX_TEMP_FERRITIC_C,
    Y_VALUE,
    ZERO_FLOW_M3H,
)

__all__ = [
    "ALLOWABLE_STRESS",
    "BUILTIN_DIR",
    "CAST_IRON_CATEGORY",
    "CAVITATION_ABS_KPA_RANGE",
    "CAVITATION_PRESSURE_RISE_MPA",
    "CAVITATION_TEMP_RANGE_C",
    "CAVITATION_VELOCITY_MS",
    "COLD_INSULATION_BELOW_C",
    "DEEP_VACUUM_ABS_KPA",
    "DEEP_VACUUM_HOT_TEMP_C",
    "DEFAULT_WALL_TOL_GRADE",
    "DESIGN_TEMP_MARGIN_C",
    "DESIGN_TEMP_MARGIN_RANGE_C",
    "DISALLOWED_DN",
    "DN1000_STD_INNER_MM",
    "DN1000_TOL_MAX_MM",
    "DN_OD_VERIFIED",
    "DN_TO_OD",
    "GRADE_ALIASES",
    "GRADE_CATEGORY",
    "HEAT_RESISTANT_GRADE_RULES",
    "HIGH_TEMP_NOTE_C",
    "HP_SS_CORROSION_MM",
    "HP_SS_FORCE_CODE",
    "HP_SS_GRADES",
    "HP_SS_MIN_WALL_MM",
    "HP_SS_NEG_DEV_FACTOR",
    "HP_SS_PRESSURE_BAND_MPA",
    "HP_SS_STRESS_S30408",
    "HP_SS_WELD_FACTOR",
    "INSULATION_CODES",
    "INSULATION_ON_TEMP_C",
    "LEGACY_NONMATERIAL_NAME_PATTERN",
    "LOW_TEMP_NOTE_C",
    "MATERIAL_CODES",
    "MATERIAL_CODE_BY_GRADE",
    "MATERIAL_CODE_RULES",
    "MATERIAL_STREAM_TYPES",
    "MAX_DN",
    "MAX_STD_FILE_BYTES",
    "MECHANICAL_PROPS",
    "MIN_DN_PROCESS",
    "MIN_WALL_BY_DN",
    "OD_TO_WALLS",
    "OD_TO_WALLS_SST",
    "OVERSIZE_TOLERANCE",
    "PIPING_CLASS_DEFAULT",
    "PIPING_CLASS_MEDIA",
    "PIPING_CLASS_PATH",
    "PIPING_CLASS_RULES",
    "PLATE_NEG_DEV_TABLE",
    "PN_CODES",
    "SETUP_GUIDE",
    "STD_FILES",
    "STRATIFIED_FLOW_MIN_DN",
    "STREAM_NO_PATTERN",
    "STRESS_ROWS",
    "StandardsSnapshot",
    "TEMPLATE_DIR",
    "TEST_BRITTLE_MATERIAL_CODES",
    "TEST_BURIED_MIN_MPA",
    "TEST_FACTOR",
    "TEST_MEDIA",
    "TEST_PNEUMATIC_MAX_PD_MPA",
    "TEST_PNEUMATIC_TEMP_CORRECTION",
    "TEST_RATIO_CAP",
    "TEST_TEMP_C",
    "TEST_THICK_WALL_RATIO",
    "TEST_VACUUM_MPA",
    "TEST_WATER_DENSITY",
    "VACUUM_ABS_KPA",
    "VACUUM_BUCKLING_E_BY_MATERIAL",
    "VACUUM_BUCKLING_E_MPA",
    "VACUUM_BUCKLING_NU",
    "VACUUM_BUCKLING_SF",
    "VACUUM_BUCKLING_TEMP_LIMIT_C",
    "VACUUM_EXTERNAL_MIN_DN",
    "VACUUM_EXTERNAL_P_MPA",
    "VACUUM_HOT_MIN_DN",
    "VACUUM_HOT_MIN_WALL_MM",
    "VACUUM_HOT_TEMP_C",
    "VACUUM_PN_CODE",
    "VACUUM_STIFFENER_MIN_DN",
    "WALL_TOLERANCE_T8",
    "WALL_TOLERANCE_T9",
    "WELDED_DN1000_MIN_WALL_MM",
    "WELDED_WALL_SERIES",
    "WELDED_WALL_SERIES_BY_OD",
    "Y_MAX_TEMP_AUSTENITIC_C",
    "Y_MAX_TEMP_FERRITIC_C",
    "Y_VALUE",
    "ZERO_FLOW_M3H",
    "grade_groups",
    "import_standards",
    "is_template_text",
    "looks_like_grade",
    "material_code_for",
    "mechanical_of",
    "min_wall_for_negative_deviation",
    "minimum_wall",
    "negative_deviation",
    "piping_class_grades",
    "piping_class_status",
    "plate_negative_deviation",
    "project_grade",
    "reload_piping_classes",
    "reload_standards",
    "resolve_piping_class",
    "save_piping_classes",
    "setup_guide",
    "source_dirs",
    "standards_status",
    "std_file_spec",
    "tables_snapshot",
    "template_preview",
    "template_texts",
    "validate_piping_classes",
    "welded_wall_series",
    "yield_strength",
]

#: 内置精简参数表(只含数值,不含标准原文);打包时 `tools/build_exe.py` 会一起收进只读资源根。
BUILTIN_DIR = paths.resource_root() / "datasets" / "pipe"


_CURATED_DIR = paths.data_dir("preview", "std", "docx")


#: 只含表头与 2 行虚构数值的格式模板(随仓库分发、不含任何真实标准数据)。
#: 页面「下载 CSV 模板」与填写提示词都读这里;exe 打包时
#: `tools/build_exe.py` 会把这个目录一起塞进只读资源根。
TEMPLATE_DIR = paths.resource_root() / "samples" / "pipe-standards-template"


# 标准表改成"版本化目录 + 原子切换":
#   data/preview/std/versions/<时间戳>/   每个版本一整套 CSV
#   data/preview/std/current.txt          当前生效的是哪个版本(一行)
# 导入时先在 versions/ 里拼一份完整目录、试加载通过,再改指针 —— 不再逐个
# CSV 覆盖到老位置,不会出现"新的壁厚表配旧的许用应力表"。
# 没有指针时退回老位置 docx/,已有安装不用迁移。
_STD_ROOT = paths.data_dir("preview", "std")


_LEGACY_DIR = _CURATED_DIR


_VERSIONS_DIR = _STD_ROOT / "versions"


_POINTER_PATH = _STD_ROOT / "current.txt"


#: 导入与计算共用一把锁:导入过程中不许有另一次导入,也不许读到半套表
_STANDARDS_LOCK = threading.RLock()


@dataclass(frozen=True)
class StandardsSnapshot:
    """三张表的**一次性**快照 —— 计算侧只认这个,不零散地读模块变量。"""

    od_to_walls: dict[float, tuple[float, ...]]
    od_to_walls_sst: dict[float, tuple[float, ...]]
    stress: dict[str, dict[float, float]]
    source: str = ""
    #: 表 B.1 的常温力学性能(试压屈服校核用);空表示这份快照没带
    mech: dict[str, dict[str, float]] = field(default_factory=dict)


def _read_pointer() -> str:
    try:
        return _POINTER_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _write_pointer(name: str) -> None:
    """原子切换版本:写临时文件再 os.replace(同目录、同盘)。"""
    _STD_ROOT.mkdir(parents=True, exist_ok=True)
    tmp = _POINTER_PATH.with_name(_POINTER_PATH.name + ".tmp")
    tmp.write_text(name + "\n", encoding="utf-8")
    os.replace(tmp, _POINTER_PATH)


def _resolve_active_dir() -> Path:
    """当前生效的标准表目录:有版本指针用版本目录,否则退回 docx/。"""
    name = _read_pointer()
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return _LEGACY_DIR
    candidate = _VERSIONS_DIR / name
    return candidate if candidate.is_dir() else _LEGACY_DIR


def _refresh_active_dir() -> None:
    global _CURATED_DIR
    _CURATED_DIR = _resolve_active_dir()


def source_dirs(dir_: Path | str | list | tuple | None = None) -> list[Path]:
    """要读的标准表目录,按加载顺序排:内置在前、用户在后。

    显式传一个目录(导入试加载、自测)时只返回它 —— 调用方要的是"这张表本身",
    不能把内置表混进去,否则合成表用例会被真实数据兜住、掩盖错误。
    """
    if dir_ is not None:
        if isinstance(dir_, (list, tuple)):
            return [Path(d) for d in dir_]
        return [Path(dir_)]
    dirs: list[Path] = []
    if BUILTIN_DIR.is_dir():
        dirs.append(BUILTIN_DIR)
    active = _resolve_active_dir()
    if active.is_dir() and not any(_same_path(active, d) for d in dirs):
        dirs.append(active)
    return dirs


def _label_of(base: Path) -> str:
    """目录 → 页面/日志里看得懂的名字。"""
    if _same_path(base, BUILTIN_DIR):
        return "datasets/pipe(内置)"
    try:
        return base.relative_to(paths.app_root()).as_posix()
    except ValueError:
        return str(base)


def _sources_label(dirs: list[Path] | tuple[Path, ...]) -> str:
    labels = list(dict.fromkeys(_label_of(d) for d in dirs))
    return " + ".join(labels) if labels else "(无)"


def _fill_staging(staging: Path, base: Path, accepted: dict[str, str]) -> None:
    """拼出"导入后长什么样":给了新内容的用新的,没给的从当前版本复制。"""
    for spec in STD_FILES:
        name = spec["name"]
        if name in accepted:
            (staging / name).write_text(accepted[name].lstrip("\ufeff"), encoding="utf-8-sig")
        elif (base / name).is_file():
            shutil.copy2(base / name, staging / name)


def _check_staged(staging: Path, accepted: dict[str, str]) -> list[str]:
    """照真实逻辑把 staging 试加载一遍;返回错误列表(空 = 通过)。"""
    errors: list[str] = []
    od, sst = _load_od_to_walls(staging)
    stress = _stress_from_rows(_read_csv(staging / "t3-20801-tableB1.csv"))
    if "t1-17395-table1.csv" in accepted and not od:
        errors.append("表 1 一个外径都没读出来:检查 D_mm / S_mm 两列的值")
    if "t4-17395-table4.csv" in accepted and not sst:
        errors.append("表 4 一个外径都没读出来:检查 D_mm / S_mm 两列的值")
    if "t3-20801-tableB1.csv" in accepted and not stress:
        errors.append(
            "表 B.1 一行许用应力都没读出来:检查「许用应力_<温度>」列是不是数值,"
            "以及「牌号」列抄的是不是材料牌号(不是尺寸或标准号)"
        )
    return errors


#: 表 B.1 里每个本项目牌号**取哪一行**(同一牌号有多个标准/尺寸档时)
_STRESS_PICK = {
    "20#": ("GB/T 8163", "20"),  # 流体输送用无缝钢管
    "Q345A": ("GB/T 8163", "Q345A"),
    "Q345B": ("GB/T 6479", "Q345B"),  # 三个尺寸档取各温度下的最小值
    "S30408": ("GB/T 14976", "06Cr19Ni10(304)"),
    "S31603": ("GB/T 14976", "022Cr17Ni12Mo2(316L)"),
}


#: 录进来的表 B.1 每行原始数据(留着给"计算书"标注来源)
STRESS_ROWS: list[dict] = []


#: 表 B.1 每个本项目牌号的常温力学性能:`{牌号: {"rm": Rm, "rel": ReL/Rp0.2}}`(MPa)。
#: 只用于 GB 50235 试压屈服校核(8.6.4-5-3),不参与壁厚计算。
MECHANICAL_PROPS: dict[str, dict[str, float]] = {}


def setup_guide() -> dict:
    """标准表没录时给使用者的操作说明(深拷贝,避免调用方改到常量)。"""
    return json.loads(json.dumps(SETUP_GUIDE, ensure_ascii=False))


def _load_od_to_walls(
    dir_: Path | str | list | tuple | None = None,
) -> tuple[dict[float, tuple[float, ...]], dict[float, tuple[float, ...]]]:
    """表 1(碳钢/普通钢管)与表 4(不锈钢管)→ {外径: 标准壁厚序列}。

    默认按「内置 → 用户」两级读,同一 (外径, 壁厚) 自动去重;`dir_` 给单个目录时
    只读那一个(导入试加载用),给目录列表时按顺序合并。
    """
    carbon: dict[float, list[float]] = {}
    sst: dict[float, list[float]] = {}
    for base in source_dirs(dir_):
        for row in _read_csv(base / "t1-17395-table1.csv"):
            d = _parse_size(row.get("D_mm"))
            s = _parse_size(row.get("S_mm"))
            if d and s:
                carbon.setdefault(d, []).append(s)
        for row in _read_csv(base / "t4-17395-table4.csv"):
            d = _parse_size(row.get("D_mm"))
            s = _parse_size(row.get("S_mm"))
            if d and s:
                sst.setdefault(d, []).append(s)
    return (
        {d: tuple(sorted(set(v))) for d, v in carbon.items()},
        {d: tuple(sorted(set(v))) for d, v in sst.items()},
    )


def _mech_from_rows(rows: list[dict]) -> dict[str, dict[str, float]]:
    """表 B.1 的 `Rm(MPa)` / `ReL/Rp0.2(MPa)` → {本项目牌号: {"rm", "rel"}}(不碰模块状态)。

    取行规则与 `_stress_from_rows` 完全一致(`_STRESS_PICK` 预置牌号优先,其余
    牌号先 `project_grade()` 归一),同一牌号多行时取各值的最小值(保守)。
    铸铁 5 行(HT200/HT250/HT300/HT350/KTH300-06)的 ReL 列是 ``—``:
    只收 `rm`,不给 `rel` —— 调用方按"未校核"处理,不替它猜屈服强度。
    """
    out: dict[str, dict[str, float]] = {}

    def collect(name: str, matched: list[dict]) -> None:
        rms = [v for r in matched if (v := _row_number(r.get("Rm(MPa)"))) is not None and v > 0]
        rels = [
            v for r in matched if (v := _row_number(r.get("ReL/Rp0.2(MPa)"))) is not None and v > 0
        ]
        entry = out.setdefault(name, {})
        if rms:
            entry["rm"] = min(rms)
        if rels:
            entry["rel"] = min(rels)

    for grade, (std, mark) in _STRESS_PICK.items():
        target = mark.replace(" ", "")
        matched = [
            r
            for r in rows
            if (r.get("标准") or "").strip() == std
            and (mark in ("", "*") or str(r.get("牌号", "")).replace(" ", "").startswith(target))
        ]
        if matched:
            collect(grade, matched)

    grouped: dict[str, list[dict]] = {}
    for r in rows:
        raw_grade = str(r.get("牌号") or "").strip()
        if not raw_grade or not looks_like_grade(raw_grade):
            continue
        name = project_grade(raw_grade)
        if name in out:
            continue
        grouped.setdefault(name, []).append(r)
    for name, matched in grouped.items():
        collect(name, matched)
    return {k: v for k, v in out.items() if v}


def mechanical_of(grade: str) -> dict[str, float]:
    """牌号 → 常温力学性能 `{"rm", "rel"}`(缺项就是缺项,不补值)。"""
    return dict(MECHANICAL_PROPS.get(str(grade or "").strip()) or {})


def yield_strength(grade: str) -> float | None:
    """牌号 → 常温屈服强度 `ReL/Rp0.2` MPa;表里没录(`—`)返回 None。"""
    return mechanical_of(grade).get("rel")


def _stress_from_rows(rows: list[dict]) -> dict[str, dict[float, float]]:
    """表 B.1 的行 → {本项目牌号: {温度: 许用应力 MPa}}(不碰模块状态)。

    两组来源:
    * `_STRESS_PICK` 里的预置牌号:按固定「标准 + 牌号」取行(Q345B 三个尺寸档取
      各温度最小值),保证放开全表后历史工况的结论不变;
    * 其余牌号:表里录了什么就收什么,同一牌号多行(多尺寸档 / 多标准)同样取最小值。
      牌号先经 `project_grade()` 归一到项目叫法,避免 06Cr19Ni10(304) 与 S30408
      变成两种材料。
    """
    temps = {}
    for key in rows[0].keys() if rows else []:
        m = re.fullmatch(r"许用应力_(\d+)", key or "")
        if m:
            temps[int(m.group(1))] = key
    temps = dict(sorted(temps.items()))
    if not temps:
        return {}

    def table_of(matched: list[dict]) -> dict[float, float]:
        table: dict[float, float] = {}
        for t, col in temps.items():
            vals = []
            for r in matched:
                raw = (r.get(col) or "").strip()
                if raw:
                    try:
                        vals.append(float(raw))
                    except ValueError:
                        pass
            if vals:
                # 多行并存时取保守值(最小),与 Q345B 原来的口径一致
                table[float(t)] = min(vals)
        return table

    out: dict[str, dict[float, float]] = {}

    # ① 预置牌号:固定取行规则优先(牌号比对忽略空格,全表写法带「(304)」前的空格)
    for grade, (std, mark) in _STRESS_PICK.items():
        target = mark.replace(" ", "")
        matched = [
            r
            for r in rows
            if r.get("标准") == std
            and (mark in ("", "*") or str(r.get("牌号", "")).replace(" ", "").startswith(target))
        ]
        if not matched:
            continue
        table = table_of(matched)
        if table:
            out[grade] = table

    # ② 其余牌号:表里有什么收什么,已被 ① 收过的跳过
    grouped: dict[str, list[dict]] = {}
    for r in rows:
        raw_grade = str(r.get("牌号") or "").strip()
        if not raw_grade:
            continue
        if not looks_like_grade(raw_grade):
            continue
        name = project_grade(raw_grade)
        if name in out:
            continue
        grouped.setdefault(name, []).append(r)
    for name, matched in grouped.items():
        table = table_of(matched)
        if table:
            out[name] = table
    return out


def _load_stress(
    dir_: Path | str | list | tuple | None = None,
) -> dict[str, dict[float, float]]:
    """表 B.1 → {本项目牌号: {温度: 许用应力 MPa}};同时刷新力学性能表。

    默认「内置 → 用户」两级,按 `(标准, 牌号)` 判重:用户补录的同名行覆盖内置行,
    其余行追加。显式传单个目录时只读那一个。
    """
    global STRESS_ROWS, MECHANICAL_PROPS
    rows = _merge_rows(source_dirs(dir_), "t3-20801-tableB1.csv", ("标准", "牌号"))
    STRESS_ROWS = rows
    MECHANICAL_PROPS = _mech_from_rows(rows)
    _refresh_grade_category(rows)
    return _stress_from_rows(rows)


def _refresh_grade_category(rows: list[dict]) -> None:
    """记录「牌号 → 母材类别」。同键多行时优先取有类别的(铸铁行是「—」)。"""
    GRADE_CATEGORY.clear()
    for row in rows:
        grade = project_grade(row.get("牌号"))
        if not grade:
            continue
        cat = (row.get("母材类别") or "").strip() or CAST_IRON_CATEGORY
        if GRADE_CATEGORY.get(grade) in (None, CAST_IRON_CATEGORY):
            GRADE_CATEGORY[grade] = cat
    # 预置牌号里有的不是表里的写法(20# 取的是「GB/T 8163 + 20」那一行),
    # 按 _STRESS_PICK 回查来源行补类别,否则下拉里会漏掉这些默认材质
    for preset, (std, mark) in _STRESS_PICK.items():
        if GRADE_CATEGORY.get(preset) not in (None, CAST_IRON_CATEGORY):
            continue
        for row in rows:
            if (row.get("标准") or "").strip() != std:
                continue
            if (row.get("牌号") or "").strip() != mark:
                continue
            GRADE_CATEGORY[preset] = (row.get("母材类别") or "").strip() or CAST_IRON_CATEGORY
            break


def grade_groups() -> list[dict]:
    """表 B.1 的牌号按母材类别分组,给前端下拉做 optgroup。

    `steel=False` 的是铸铁/非钢管(表 B.1 里「母材类别」为空或「—」的那几行),
    前端默认折叠,勾「显示全部牌号」才展开。
    """
    order: list[str] = []
    for cat in GRADE_CATEGORY.values():
        if cat not in order:
            order.append(cat)
    order.sort(key=_category_sort_key)
    groups = []
    for cat in order:
        grades = sorted(g for g, c in GRADE_CATEGORY.items() if c == cat and g in ALLOWABLE_STRESS)
        if not grades:
            continue
        groups.append(
            {
                "label": "铸铁/非钢管" if cat == CAST_IRON_CATEGORY else cat,
                "category": cat,
                "steel": cat != CAST_IRON_CATEGORY,
                "grades": grades,
            }
        )
    return groups


OD_TO_WALLS: dict[float, tuple[float, ...]]


OD_TO_WALLS_SST: dict[float, tuple[float, ...]]


OD_TO_WALLS, OD_TO_WALLS_SST = _load_od_to_walls()


ALLOWABLE_STRESS: dict[str, dict[float, float]] = _load_stress()


_CURRENT_SNAPSHOT = StandardsSnapshot(
    OD_TO_WALLS, OD_TO_WALLS_SST, ALLOWABLE_STRESS, _sources_label(source_dirs()), MECHANICAL_PROPS
)


def tables_snapshot() -> StandardsSnapshot:
    """取当前这一套三张表(同一次加载的结果)。"""
    with _STANDARDS_LOCK:
        return _CURRENT_SNAPSHOT


def _apply_snapshot(snap: StandardsSnapshot) -> None:
    """一次性替换三张表、力学性能表与快照。调用方必须持 _STANDARDS_LOCK。"""
    global OD_TO_WALLS, OD_TO_WALLS_SST, ALLOWABLE_STRESS, MECHANICAL_PROPS, _CURRENT_SNAPSHOT
    OD_TO_WALLS = snap.od_to_walls
    OD_TO_WALLS_SST = snap.od_to_walls_sst
    ALLOWABLE_STRESS = snap.stress
    MECHANICAL_PROPS = snap.mech
    _CURRENT_SNAPSHOT = snap


_ROOT = paths.app_root()


def _dir_label(base: Path) -> str:
    return _label_of(base)


def standards_status(dir_: Path | None = None) -> dict:
    """三个 CSV 现在有没有、多少行、什么时候放进来的(只看文件,不看加载结果)。

    默认按「用户覆盖优先、内置兜底」找文件:`source` 标明这一行来自本机导入还是内置表。
    """
    bases = [_resolve_active_dir(), BUILTIN_DIR] if dir_ is None else [Path(dir_)]
    files = []
    used: list[Path] = []
    for spec in STD_FILES:
        path = next(
            (base / spec["name"] for base in bases if (base / spec["name"]).is_file()), None
        )
        item = {
            "name": spec["name"],
            "label": spec["label"],
            "from": spec["from"],
            "columns": list(spec["columns"]),
            "exists": False,
            "rows": 0,
            "bytes": 0,
            "mtime": None,
            "source": "none",
        }
        if path is not None:
            st = path.stat()
            used.append(path.parent)
            item.update(
                {
                    "exists": True,
                    "rows": len(_read_csv(path)),
                    "bytes": st.st_size,
                    "mtime": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)),
                    "source": "builtin" if _same_path(path.parent, BUILTIN_DIR) else "user",
                }
            )
        files.append(item)
    where = _sources_label(used) if used else _sources_label(bases)
    return {"dir": where, "files": files}


def template_texts() -> dict[str, str]:
    """三份模板的归一化文本;读不到的那份不出现在结果里(不回退、不造)。"""
    out: dict[str, str] = {}
    for spec in STD_FILES:
        path = TEMPLATE_DIR / spec["name"]
        try:
            out[spec["name"]] = _norm_csv_text(path.read_text(encoding="utf-8-sig"))
        except OSError:
            continue
    return out


def is_template_text(text) -> bool:
    """是不是原封不动的那份示例模板。"""
    norm = _norm_csv_text(text)
    if not norm:
        return False
    return any(norm == t for t in template_texts().values())


def template_preview() -> dict:
    """填写提示词要用的示例:表头 + 示例行 + 导入门槛。"""
    files = []
    for spec in STD_FILES:
        path = TEMPLATE_DIR / spec["name"]
        rows = _read_csv(path)
        headers = list(rows[0].keys()) if rows else list(spec["columns"])
        files.append(
            {
                "name": spec["name"],
                "label": spec["label"],
                "from": spec["from"],
                "columns": list(spec["columns"]),
                "need": spec["need"],
                "headers": headers,
                "rows": [[str(r.get(h) or "") for h in headers] for r in rows],
            }
        )
    return {
        "dir": "samples/pipe-standards-template",
        "exists": all((TEMPLATE_DIR / s["name"]).is_file() for s in STD_FILES),
        "files": files,
        "note": (
            "示例数值为虚构,仅示列名与写法。表 1 / 表 4 至少 10 行、表 B.1 至少 1 行才能导入;"
            "模板原样导入会被拒绝。"
        ),
    }


def reload_standards(dir_: Path | str | list | tuple | None = None) -> dict:
    """重新读三个 CSV,并**一次性**替换模块里的三张表 —— 导入后立即生效,不用重启。

    默认读「内置 + 用户覆盖」两级;显式传目录时只读那一个(自测/试加载)。
    """
    bases = source_dirs(dir_)
    with _STANDARDS_LOCK:
        old = _CURRENT_SNAPSHOT
    try:
        od, sst = _load_od_to_walls(bases)
        stress = _load_stress(bases)
    except Exception:
        with _STANDARDS_LOCK:  # 读坏了保留旧的,别把页面打空
            _apply_snapshot(old)
        raise
    label = _sources_label(bases)
    snap = StandardsSnapshot(od, sst, stress, label, MECHANICAL_PROPS)
    with _STANDARDS_LOCK:
        _apply_snapshot(snap)
    return {
        "od_to_walls": len(od),
        "od_to_walls_sst": len(sst),
        "stress_grades": sorted(stress),
        "source": label,
    }


def import_standards(
    payload, *, target_dir: Path | str | None = None, reload: bool = True
) -> tuple[bool, list[str], dict]:
    """把页面选中的 CSV 写进标准表目录,并(默认)立即重新加载。

    `payload` 形如 `{"files": {"t1-17395-table1.csv": "<CSV 文本>", ...}}`,
    返回 `(是否写入, 错误列表, 当前文件状态)`。只要有一个文件不合格就整单不写。
    `target_dir` / `reload` 是给自测用的:导入到临时目录、不碰运行中的表。
    """
    base = Path(target_dir) if target_dir else _CURATED_DIR
    data = payload if isinstance(payload, dict) else {}
    files = data.get("files")
    if not isinstance(files, dict) or not files:
        return False, ["没有收到文件:先选要导入的 CSV 再点导入"], standards_status(base)

    errors: list[str] = []
    warnings: list[str] = []
    accepted: dict[str, str] = {}
    for name, text in files.items():
        spec = std_file_spec(str(name))
        if spec is None:
            errors.append(
                f"不认识的文件名 {name!r};只收 " + "、".join(s["name"] for s in STD_FILES)
            )
            continue
        if is_template_text(text):
            # 模板是给人对列名用的,数值是编的;真导进去会算出一张看着像真的假表
            errors.append(
                f"{name}:这是随项目分发的格式模板(示例数值),不是标准表原文 —— "
                "按模板的列名填入真实数据后再导入"
            )
            continue
        errs, info = _validate_std_text(spec, text)
        if errs:
            errors.extend(f"{name}:{e}" for e in errs)
            continue
        warnings.extend(f"{name}:{w}" for w in info.get("warnings", []))
        accepted[spec["name"]] = _canonical_std_text(text)
    if errors:
        return False, errors, standards_status(base)

    # 自测走 target_dir:直接写那个临时目录,不建版本、不动指针
    if target_dir is not None:
        ok, errs, status = _import_into_dir(base, accepted, reload=reload)
        status["warnings"] = warnings
        return ok, errs, status

    # 正式路径:先在 versions/ 下组装**完整**目录,试加载通过后原子切换指针。
    # 此前逐文件覆盖生效目录:后续文件失败时前者已生效,页面会得到新壁厚表
    # 配旧许用应力表。
    stamp = time.strftime("%Y%m%d-%H%M%S")
    staging = _VERSIONS_DIR / stamp
    seq = 1
    while staging.exists():
        seq += 1
        staging = _VERSIONS_DIR / f"{stamp}-{seq}"
    try:
        staging.mkdir(parents=True)
        _fill_staging(staging, base, accepted)
        errors = _check_staged(staging, accepted)
    except OSError as exc:
        shutil.rmtree(staging, ignore_errors=True)
        return False, [f"写入失败:{exc}"], standards_status(base)
    if errors:
        shutil.rmtree(staging, ignore_errors=True)
        return False, errors, standards_status(base)

    previous = _read_pointer()
    try:
        _write_pointer(staging.name)
        _refresh_active_dir()
        if reload:
            reload_standards()
    except Exception as exc:
        # 指针切过去之后读不起来 → 退回上一个版本,别让页面拿到空表
        try:
            if previous:
                _write_pointer(previous)
            else:
                _POINTER_PATH.unlink(missing_ok=True)
        except OSError:
            pass
        _refresh_active_dir()
        shutil.rmtree(staging, ignore_errors=True)
        return False, [f"导入后加载失败,已回退:{exc}"], standards_status()
    status = standards_status()
    status["warnings"] = warnings
    return True, [], status


def _import_into_dir(
    base: Path, accepted: dict[str, str], *, reload: bool
) -> tuple[bool, list[str], dict]:
    """自测路径:直接写进指定目录(不建版本、不动指针)。"""
    staging = base.parent / f".std-import-{os.getpid()}-{time.time_ns()}"
    try:
        base.mkdir(parents=True, exist_ok=True)
        staging.mkdir()
        try:
            _fill_staging(staging, base, accepted)
            errors = _check_staged(staging, accepted)
            if errors:
                return False, errors, standards_status(base)
            for name in accepted:
                (staging / name).replace(base / name)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    except OSError as exc:
        return False, [f"写入失败:{exc}"], standards_status(base)
    if reload:
        reload_standards(base)
    return True, [], standards_status(base)


_CONFIG_DIR = paths.data_dir("config")


#: 规则列表(按顺序匹配,先命中先用)
PIPING_CLASS_RULES: list[dict] = []


#: 兜底等级(可为 None,表示"没匹配就退回全局默认材质")
PIPING_CLASS_DEFAULT: dict | None = None


def _load_piping_classes() -> tuple[list[dict], dict | None]:
    path = _CONFIG_DIR / "piping-classes.json"
    if not path.is_file():
        return [], None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], None  # 配置写坏了当没配,不要因此让整个选型挂掉
    rules = [r for r in (data.get("rules") or []) if isinstance(r, dict)]
    default = data.get("default") if isinstance(data.get("default"), dict) else None
    return rules, default


PIPING_CLASS_RULES, PIPING_CLASS_DEFAULT = _load_piping_classes()


def resolve_piping_class(
    stream: str, medium: str, rules: list[dict] | None = None, default: dict | None = None
) -> dict:
    """按「流股名前缀 + 介质代号」查管道等级。

    返回 `{grade, corrosion_mm, note, source}`:
    `source="rule"` 命中某条规则、`"default"` 落兜底、`"none"` 都没命中
    (由调用方决定是标"待人工指定"还是退回全局默认材质)。
    """
    use_rules = PIPING_CLASS_RULES if rules is None else rules
    use_default = PIPING_CLASS_DEFAULT if default is None else default
    name = str(stream or "").upper()
    for rule in use_rules:
        prefixes = rule.get("stream_prefix") or []
        media = rule.get("medium") or []
        if prefixes and not any(name.startswith(str(p).upper()) for p in prefixes):
            continue
        if media and medium not in media:
            continue
        return {
            "grade": rule.get("grade"),
            "corrosion_mm": rule.get("corrosion_mm"),
            "note": rule.get("note", ""),
            "source": "rule",
        }
    if use_default:
        return {
            "grade": use_default.get("grade"),
            "corrosion_mm": use_default.get("corrosion_mm"),
            "note": use_default.get("note", ""),
            "source": "default",
        }
    return {"grade": None, "corrosion_mm": None, "note": "", "source": "none"}


def piping_class_status() -> dict:
    """管道等级表的配置状态 —— 给页面/接口显示"现在是配了表还是全按默认"。

    默认口径:**不填表就全部按页面上的默认材质**(默认 S30408),不会因为"没配"而少算或报错。
    """
    return {
        "configured": bool(PIPING_CLASS_RULES),
        "rule_count": len(PIPING_CLASS_RULES),
        "has_default": PIPING_CLASS_DEFAULT is not None,
        "default_grade": (PIPING_CLASS_DEFAULT or {}).get("grade"),
        "note": "" if PIPING_CLASS_RULES else "未配置管道等级表:全部流股按页面上的默认材质计算",
    }


PIPING_CLASS_PATH = _CONFIG_DIR / "piping-classes.json"


def piping_class_grades() -> tuple[str, ...]:
    """等级表与管材下拉可选的牌号。

    以**已录入的表 B.1** 为准:录了什么牌号就能选什么牌号(含 06Cr19Ni10(304)
    这类完整写法,已归一成 S30408)。表没录时退回 5 个预置牌号,保证空环境下页面
    仍可用;此时页面的标准表状态会明确显示"未录入",不会让人以为表已经生效。
    """
    grades = tuple(sorted(ALLOWABLE_STRESS))
    return grades or tuple(sorted(MATERIAL_CODE_BY_GRADE))


def reload_piping_classes() -> None:
    """重新读配置文件 —— 页面保存后调用,生效不用重启服务。"""
    global PIPING_CLASS_RULES, PIPING_CLASS_DEFAULT
    PIPING_CLASS_RULES, PIPING_CLASS_DEFAULT = _load_piping_classes()


def validate_piping_classes(payload) -> tuple[dict, list[str]]:
    """清洗用户提交的等级表,返回 (清洗后, 错误列表)。

    只做**结构与取值**校验:牌号必须在许用应力表里、腐蚀裕量是非负数、
    前缀/介质至少给一个 —— 至于"这个介质该不该用这个材质"不在这里判断。
    """
    errors: list[str] = []
    grades_ok = piping_class_grades()
    data = payload if isinstance(payload, dict) else {}
    raw_rules = data.get("rules") or []
    if not isinstance(raw_rules, list):
        return {"rules": [], "default": None}, ["rules 必须是数组"]

    def _list(value) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            return []
        return [str(v).strip().upper() for v in value if str(v).strip()]

    rules: list[dict] = []
    for i, raw in enumerate(raw_rules, 1):
        if not isinstance(raw, dict):
            errors.append(f"第 {i} 条不是对象")
            continue
        prefixes = _list(raw.get("stream_prefix"))
        media = _list(raw.get("medium"))
        grade = str(raw.get("grade") or "").strip()
        if not prefixes and not media:
            errors.append(f"第 {i} 条:前缀和介质至少填一个")
            continue
        if grade not in grades_ok:
            errors.append(
                f"第 {i} 条:牌号 {grade!r} 不在已录入的表 B.1 里(可用 {'/'.join(grades_ok)})"
            )
            continue
        bad_media = [m for m in media if m not in PIPING_CLASS_MEDIA]
        if bad_media:
            errors.append(
                f"第 {i} 条:介质代号 {bad_media} 不认识(可用 {'/'.join(PIPING_CLASS_MEDIA)})"
            )
            continue
        c2 = raw.get("corrosion_mm")
        try:
            c2 = 0.0 if c2 in (None, "") else float(c2)
        except (TypeError, ValueError):
            errors.append(f"第 {i} 条:腐蚀裕量必须是数字")
            continue
        # NaN 能同时骗过 c2 < 0 和 c2 > 20 两个比较,得单独挡
        if not math.isfinite(c2) or c2 < 0 or c2 > 20:
            errors.append(f"第 {i} 条:腐蚀裕量要在 0–20 mm 之间")
            continue
        rule = {"grade": grade, "corrosion_mm": c2}
        if prefixes:
            rule["stream_prefix"] = prefixes
        if media:
            rule["medium"] = media
        note = str(raw.get("note") or "").strip()
        if note:
            rule["note"] = note[:80]
        rules.append(rule)

    default = None
    raw_default = data.get("default")
    if isinstance(raw_default, dict) and str(raw_default.get("grade") or "").strip():
        grade = str(raw_default.get("grade")).strip()
        if grade not in grades_ok:
            errors.append(f"兜底牌号 {grade!r} 不在已录入的表 B.1 里(可用 {'/'.join(grades_ok)})")
        else:
            try:
                c2 = float(raw_default.get("corrosion_mm") or 0.0)
            except (TypeError, ValueError):
                c2 = 0.0
            if not math.isfinite(c2):
                # min/max 对 NaN 不起作用,NaN 会被原样带进配置
                c2 = 0.0
            default = {"grade": grade, "corrosion_mm": max(0.0, min(c2, 20.0))}
    return {"rules": rules, "default": default}, errors


def save_piping_classes(payload) -> tuple[bool, list[str]]:
    """校验 → 写文件 → 重新加载。返回 (是否写入, 错误列表)。"""
    if not isinstance(payload, dict):
        return False, ["请求体必须是 JSON 对象"]
    if "rules" not in payload and "default" not in payload:
        # "没收到内容"不等于"你要清空":删配置文件必须显式提交空表,
        # 否则一个缺 body 或字段拼错的请求就能把等级表清掉。
        return False, [
            '请求体里没有 rules / default;清空等级表请显式提交 {"rules": [], "default": null}'
        ]
    cleaned, errors = validate_piping_classes(payload)
    if errors:
        return False, errors
    _CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if not cleaned["rules"] and not cleaned["default"]:
        # 空表 = 清除配置,回到"全部按默认材质"(已由上面的显式字段校验把关)
        try:
            PIPING_CLASS_PATH.unlink(missing_ok=True)
        except OSError as exc:
            return False, [f"删除配置失败:{exc}"]
        reload_piping_classes()
        return True, []
    payload_out = {"_说明": "由管道页的「等级表」按钮生成;删掉本文件等于回到默认材质", **cleaned}
    try:
        PIPING_CLASS_PATH.write_text(
            json.dumps(payload_out, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError as exc:
        return False, [f"写入配置失败:{exc}"]
    reload_piping_classes()
    return True, []


_refresh_active_dir()

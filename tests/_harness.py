"""断言与公共辅助:用例只管写判定,失败信息在这里统一成一句人话。

为什么要有这一层
----------------
原来的用例全在一个文件里,自己维护 PASSED / FAILED 两个列表。这里保留同样的
"一条一条记"的口径,但**失败立刻抛 AssertionError** —— pytest 认这个,失败会
指向具体那一行,不用自己猜是哪条没过。
"""

from __future__ import annotations

import atexit
import shutil
import tempfile
from pathlib import Path

# 仓库根:用例要从这里找 samples/、data/ 这些路径。tools/ 与 tests/ 都直接挂在
# 仓库根下,所以两处算出来的根目录是同一个。
REPO_ROOT = Path(__file__).resolve().parents[1]

PASSED: list[str] = []
FAILED: list[tuple[str, str]] = []


def scratch_dir(label: str = "test") -> Path:
    """创建系统临时目录并登记退出时清理;测试绝不往仓库 data/ 或根目录写临时文件。"""
    path = Path(tempfile.mkdtemp(prefix=f"casebook-{label}-"))
    atexit.register(shutil.rmtree, str(path), True)
    return path


SKIPPED: list[str] = []


def check(label: str, cond: bool, detail: str = "") -> None:
    """断言一条;不通过就抛 AssertionError(消息里带标签与细节)。

    label 必须是字符串:历史上部分用例写成 `check(cond, label)`,非空标签被当成
    条件求值而恒真,形成假绿灯;这里直接拦截参数顺序写反。
    """
    if not isinstance(label, str):
        raise AssertionError(
            f"check() 第一个参数 label 必须是字符串,收到 {type(label).__name__}:{label!r};"
            "请确认按 check(label, cond) 传参"
        )
    if cond:
        PASSED.append(label)
        return
    FAILED.append((label, detail))
    raise AssertionError(f"{label}" + (f" — {detail}" if detail else ""))


def skip(label: str, reason: str = "") -> None:
    """记一条本机条件不具备、没跑的用例。

    常见于显式用空目录 / 合成表验证“缺表降级”的分支:内置表已在 `datasets/`,
    但那些用例要的是“这张表本身为空”的行为,不能拿内置数据兜底 —— 必须留痕并
    计入跳过条数,不能悄悄当通过。
    """
    SKIPPED.append(label + (f" — {reason}" if reason else ""))
    print(f"  ~ 跳过:{label}" + (f"({reason})" if reason else ""))


def frontend_js() -> str:
    """前端全部 JS 拼接后的文本。

    前端已按页面拆成多个 ES Module(app.js + views/*.js + lib/*.js + download.js)。
    "前端字段必须与接口同一组"这类断言不该关心实现落在哪个文件 —— 统一扫全部,
    以后再拆文件也不会让这类断言悄悄失效。
    """
    root = REPO_ROOT / "app" / "web" / "static"
    return "\n".join(path.read_text(encoding="utf-8") for path in sorted(root.rglob("*.js")))


def check_eq(label: str, got, want) -> None:
    check(label, got == want, f"期望 {want!r},实际 {got!r}")


def check_close(label: str, got, want: float, tol: float = 1e-6) -> None:
    ok = got is not None and abs(float(got) - want) <= tol
    check(label, ok, f"期望 {want!r} ±{tol},实际 {got!r}")


def _streams(**h) -> list[dict]:
    return [{"name": k, "enthalpy_flow_kw": v} for k, v in h.items()]


def _blocks(*rows) -> list[dict]:
    return [dict(r) for r in rows]


def _conns(*rows) -> list[dict]:
    return [{"block": b, "direction": d, "stream": s, "side": side} for b, d, s, side in rows]


def _mb_streams(*rows) -> list[dict]:
    """(名字, 质量流量 kg/h[, 摩尔流量, 温度, 压力]) → streams 表。缺的不补 0。"""
    out = []
    for row in rows:
        name, mass = row[0], row[1]
        out.append(
            {
                "name": name,
                "mass_flow_kgh": mass,
                "mole_flow_kmolh": row[2] if len(row) > 2 else None,
                "temperature_c": row[3] if len(row) > 3 else None,
                "pressure_bar": row[4] if len(row) > 4 else None,
            }
        )
    return out


def _mb_blocks(*rows) -> list[dict]:
    return [{"name": name, "type": btype} for name, btype in rows]


def _mb_conns(*rows) -> list[dict]:
    """(设备, in/out, 流股[, side]) → connections 表。"""
    out = []
    for row in rows:
        out.append(
            {
                "block": row[0],
                "direction": row[1],
                "stream": row[2],
                "side": row[3] if len(row) > 3 else None,
            }
        )
    return out


def _energy(eid, state, dh=None, ref=None, kind="", note="") -> dict:
    """balance.compute() 结果的形状(报告只认这份,不重算)。"""
    return {
        eid: {
            "dh_kw": dh,
            "ref_kw": ref,
            "ref_kind": kind,
            "balance_state": state,
            "balance_note": note,
        }
    }


# 注意:这是**测试用的合成表**,不是标准值。真实表要等 GB/T 17395 表 1/表 4
# 与 GB/T 20801.1 表 B.1 录入(见 docs/_internal/prompt-vision-extract.md)。
SYNTH_TABLES = {
    "dn_to_od": {15: 22.0, 25: 32.0, 50: 57.0, 100: 108.0, 600: 610.0},
    "od_to_walls": {
        22.0: (2.0, 2.5),
        32.0: (2.5, 3.0),
        57.0: (3.0, 3.5),
        108.0: (4.0, 4.5),
        610.0: (6.0, 8.0),
    },
    "stress": {"S30408": {20: 137.0, 100: 130.0, 200: 118.0, 300: 106.0, 400: 95.0}},
}

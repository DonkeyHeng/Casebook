"""Aspen COM 节点底层取值助手(只读 Value/单位换算调用)。"""

from __future__ import annotations

import re

from . import units


def _unit_of(node) -> str:
    """UnitString 有时是属性、有时是方法,两种都要兼容。"""
    if node is None:
        return ""
    try:
        u = node.UnitString
        return str(u() if callable(u) else u)
    except Exception:
        return ""


def fetch(session, path: str) -> tuple[object, str]:
    """返回 (值, 单位);节点不存在返回 (None, '')。"""
    node = session.find(path)
    if node is None:
        return None, ""
    try:
        value = node.Value
    except Exception:
        value = None
    return value, _unit_of(node)


def fetch_converted(session, path: str, quantity: str):
    """取值并按量纲换算;单位不认识时返回 None(宁缺勿错)。"""
    value, unit = fetch(session, path)
    if value is None:
        return None, None
    return units.convert(quantity, value, unit), unit


def child_names(node) -> list[str]:
    if node is None:
        return []
    out = []
    try:
        els = node.Elements
        for i in range(els.Count):
            try:
                out.append(str(els.Item(i).Name))
            except Exception:
                pass
    except Exception:
        pass
    return out


def _looks_index(text: str) -> bool:
    return bool(re.fullmatch(r"\d+(\.\d+)?", str(text or "").strip()))


def element_pairs(session, path: str) -> list[tuple[str, object]]:
    """读数组节点的 (元素名, 元素值)。节点不存在或不是数组返回 []。"""
    node = session.find(path)
    if node is None:
        return []
    pairs = []
    try:
        els = node.Elements
        for i in range(int(els.Count)):
            try:
                el = els.Item(i)
            except Exception:
                continue
            try:
                name = str(el.Name)
            except Exception:
                name = ""
            try:
                value = el.Value
            except Exception:
                value = None
            pairs.append((name, value))
    except Exception:
        return []
    return pairs


def _squash(text: str) -> str:
    return re.sub(r"[\s_\-/]", "", str(text or "")).lower()

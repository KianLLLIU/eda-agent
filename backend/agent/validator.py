# -*- coding: utf-8 -*-
"""设计 JSON 校验与规范化

LLM 输出不可完全信任，这里做一次「工程化兜底」：
  - 校验元件编号唯一、符号存在、引脚号合法
  - 过滤无效连接、修正常见错误
  - 未通过则抛出带说明的异常，供上层反馈给用户重试
"""

from __future__ import annotations

from ..kicad_gen.symbols import get_symbol


class DesignError(Exception):
    pass


def validate_design(design: dict) -> dict:
    """校验并返回规范化后的设计 JSON"""
    if not isinstance(design, dict):
        raise DesignError("设计结果不是 JSON 对象")

    components = design.get("components") or []
    nets = design.get("nets") or []

    if not components:
        raise DesignError("元件清单为空，无法生成电路")

    # 1. 校验元件
    refs = set()
    for c in components:
        ref = c.get("ref")
        if not ref:
            raise DesignError("存在缺少 ref 的元件")
        if ref in refs:
            raise DesignError(f"元件编号重复: {ref}")
        refs.add(ref)
        lib = c.get("lib", "")
        symbol = c.get("symbol", "")
        lib_id = f"{lib}:{symbol}"
        sym = get_symbol(lib_id)
        if sym is None:
            raise DesignError(f"未知符号: {lib_id}（元件 {ref}）")
        c["lib_id"] = lib_id  # 冗余字段，方便后续

    # 2. 校验网络
    valid_pins = {}
    for c in components:
        sym = get_symbol(c["lib_id"])
        valid_pins[c["ref"]] = {str(p[0]) for p in sym["pins"]}

    cleaned_nets = []
    seen_nets = set()
    used_pins = {}
    for net in nets:
        name = (net.get("name") or "").strip().upper().replace(" ", "_")
        if not name or name in seen_nets:
            continue
        seen_nets.add(name)
        conns = []
        for conn in net.get("connections", []):
            ref = conn.get("ref")
            pin = str(conn.get("pin", ""))
            if ref not in valid_pins:
                continue
            if pin not in valid_pins[ref]:
                raise DesignError(
                    f"引脚无效: {ref}.{pin}（元件 {ref} 没有该引脚；"
                    f"合法引脚: {', '.join(sorted(valid_pins[ref], key=lambda x: (len(x), x)))}）")
            key = (ref, pin)
            # 同一个引脚出现在两个网络里 = 短路，必须拦下来
            if key in used_pins and used_pins[key] != name:
                raise DesignError(
                    f"引脚 {ref}.{pin} 同时属于网络 {used_pins[key]} 与 {name}，会造成短路；"
                    f"请从其中一个网络移除该引脚，不要删除整个元件")
            used_pins[key] = name
            conns.append({"ref": ref, "pin": pin})
        if conns:
            cleaned_nets.append({"name": name, "connections": conns})

    design["nets"] = cleaned_nets

    # 3. 校验分组，未分组元件自动归入「其他」
    grouped = set()
    for g in design.get("groups", []):
        for r in g.get("refs", []):
            grouped.add(r)
    leftover = [r for r in refs if r not in grouped]
    if leftover:
        design.setdefault("groups", []).append({"name": "其他", "refs": leftover})

    return design


def sanitize_design(design: dict) -> tuple[dict, list[str]]:
    """容错净化：自纠仍失败时，尽量保住用户点名芯片与设计结构。

    只做两类安全修复：
      1. 删除指向不存在元件 / 不存在引脚的连接；
      2. 同一引脚跨网时保留首次出现，删除后续重复连接。

    返回 (净化后的设计, 修复说明列表)。与 validate_design 不同，本函数
    **不抛异常**，用于避免整板降级到模板导致用户点名芯片全部丢失。
    """
    import copy

    d = copy.deepcopy(design)
    fixes: list[str] = []
    comps = {c.get("ref"): c for c in d.get("components", []) or []}
    valid_pins = {}
    for ref, c in comps.items():
        sym = get_symbol("%s:%s" % (c.get("lib", ""), c.get("symbol", "")))
        valid_pins[ref] = {str(p[0]) for p in sym["pins"]} if sym else set()

    used = {}
    cleaned = []
    for net in d.get("nets", []) or []:
        name = (net.get("name") or "").strip().upper().replace(" ", "_")
        if not name:
            continue
        conns = []
        for conn in net.get("connections", []) or []:
            ref, pin = conn.get("ref"), str(conn.get("pin", ""))
            if ref not in valid_pins:
                fixes.append("删除网络 %s 中指向不存在元件 %s 的连接" % (name, ref))
                continue
            if pin not in valid_pins[ref]:
                fixes.append("删除网络 %s 中 %s.%s（非法引脚）" % (name, ref, pin))
                continue
            key = (ref, pin)
            if key in used and used[key] != name:
                fixes.append("从网络 %s 移除跨网短路引脚 %s.%s（保留 %s）"
                             % (name, ref, pin, used[key]))
                continue
            used[key] = name
            conns.append({"ref": ref, "pin": pin})
        if conns:
            cleaned.append({"name": name, "connections": conns})
    d["nets"] = cleaned

    wired = {c["ref"] for n in cleaned for c in n["connections"]}
    for g in d.get("groups", []) or []:
        g["refs"] = [r for r in g.get("refs", []) if r in wired]
    d["groups"] = [g for g in d.get("groups", []) if g.get("refs")]
    return d, fixes

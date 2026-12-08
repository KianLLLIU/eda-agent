# -*- coding: utf-8 -*-
"""智能布局引擎（v2.2.0）

借鉴 KiCadRoutingTools（MIT）的「功能分组 + 模拟退火 + 线长代价」思路，
但完全自研、零第三方依赖，直接吃本项目的 design JSON。

解决 v2.1.0 的布局痛点：
  1. 原理图：列宽全局取最宽元件 → 窄元件被撑出巨缝。改为**变宽列**。
  2. 元件顺序照抄 JSON → 强连通元件隔很远。改为按**网表亲和度**排序。
  3. PCB：行式排版不考虑连线 → 飞线乱、交叉多。改为**模拟退火**优化
     HPWL（半周长线长）+ 重叠 + 组连续性 + 越界。

所有随机过程带 seed，同样输入必得同样布局（可复现、可回归）。
"""

from __future__ import annotations

import math
import random

GRID_SCHEMATIC = 1.27
GRID_PCB = 0.635


def _snap(v, grid):
    return round(round(v / grid) * grid, 4)


# ---------------------------------------------------------------- 网表亲和度

def affinity_graph(design):
    """构建元件亲和图：ref -> {other_ref: weight}。

    连接越多的两个元件权重越大；电源/地网络降权（否则所有元件都会被
    VCC 拉到一起）。返回值是无向图的邻接表。
    """
    aff = {}
    for c in design.get("components", []) or []:
        aff.setdefault(c.get("ref"), {})
    for net in design.get("nets", []) or []:
        name = (net.get("name") or "").upper()
        # 电源网络权重要低，否则干扰信号流的局部聚类
        w = 0.25 if any(k in name for k in ("VCC", "GND", "3V3", "5V", "+")) else 1.0
        pins = {c.get("ref") for c in net.get("connections", []) if c.get("ref") in aff}
        # 一个网络有 n 个引脚时产生 n*(n-1)/2 条边；大网络降权避免主导
        if len(pins) > 1:
            w = w * 2.0 / max(1, len(pins) - 1)
            for a in pins:
                for b in pins:
                    if a != b:
                        aff[a][b] = aff[a].get(b, 0.0) + w
    return aff


def order_refs(refs, aff):
    """按网表亲和度给元件排序：从连接最多的出发，每次挑与已排序列最相关的。"""
    remaining = list(refs)
    if not remaining:
        return []
    order = []
    # 起点：总亲和度最高
    cur = max(remaining, key=lambda r: (sum(aff.get(r, {}).values()), r))
    remaining.remove(cur)
    order.append(cur)
    while remaining:
        placed = set(order)
        nxt = max(
            remaining,
            key=lambda r: (sum(aff.get(r, {}).get(p, 0.0) for p in placed),
                           sum(aff.get(r, {}).values()), r),
        )
        remaining.remove(nxt)
        order.append(nxt)
    return order


def order_groups(group_order, members, aff):
    """按跨组连接强度重排模块：连得紧的模块排相邻。"""
    if len(group_order) <= 1:
        return list(group_order)
    remaining = list(group_order)
    strength = {}
    for i, a in enumerate(group_order):
        for b in group_order[i + 1:]:
            s = sum(aff.get(x, {}).get(y, 0.0)
                    for x in members.get(a, []) for y in members.get(b, []))
            strength[(a, b)] = strength[(b, a)] = s
    first = max(remaining,
                key=lambda g: (sum(strength.get((g, o), 0.0) for o in remaining if o != g), g))
    remaining.remove(first)
    result = [first]
    while remaining:
        nxt = max(remaining,
                  key=lambda g: (sum(strength.get((g, p), 0.0) for p in result), g))
        remaining.remove(nxt)
        result.append(nxt)
    return result


# ---------------------------------------------------------------- 信号流语义排序
# v3.9.1：真实工程原理图按「接口/电源 → 传感采集 → 信号处理 → 驱动 → 声光指示」
# 的信号流向组织模块，而不是按连接数贪心。组名关键词优先，成员符号投票兜底；
# 全部无法识别时退回旧的亲和度排序（不改变无语义设计的既有行为）。
ROLE_RULES = [
    # (角色序, 组名关键词, 成员符号/值关键词)
    (0, ("接口", "电源", "供电", "输入", "端子", "connect", "power", "input"),
        ("conn_", "header", "terminal", "usb", "barrel", "电源座")),
    (1, ("采集", "传感", "检测", "取样", "感应", "sensor"),
        ("sensor", "mq-", "dht", "ds18", "hcsr", "ldr", "光敏", "红外", "超声")),
    (2, ("比较", "处理", "放大", "控制", "主控", "逻辑", "运放", "基准", "最小系统"),
        ("comparator", "opamp", "mcu", "atmega", "stm32", "ne555", "cd4017",
         "lm393", "lm358", "timer", "logic", "晶振", "crystal")),
    (3, ("驱动", "开关", "功放", "电机"),
        ("q_npn", "q_pnp", "mosfet", "relay", "uln", "l9110", "drv", "a4988",
         "三极管", "s8050", "s9013")),
    (4, ("报警", "指示", "显示", "声光", "灯", "输出", "人机"),
        ("led", "buzzer", "speaker", "oled", "lcd", "数码管", "蜂鸣")),
]


def _group_role(gname, refs, comp_by_ref):
    """组 → 信号流角色序号（0 接口/电源 … 4 指示，5 未识别）。"""
    name = str(gname or "").lower()
    for role, name_kw, _sym_kw in ROLE_RULES:
        if any(k in name for k in name_kw):
            return role
    votes = {}
    for r in refs:
        c = comp_by_ref.get(r) or {}
        sym = ("%s:%s" % (c.get("lib", ""), c.get("symbol", ""))).lower()
        val = str(c.get("value", "")).lower()
        for role, _name_kw, sym_kw in ROLE_RULES:
            if any(k in sym for k in sym_kw) or any(k in val for k in sym_kw):
                votes[role] = votes.get(role, 0) + 1
                break
    return max(votes, key=lambda k: (votes[k], -k)) if votes else 5


def signal_flow_group_order(group_order, members, comp_by_ref, aff):
    """按信号流方向排列模块：接口/电源 → 传感 → 处理 → 驱动 → 指示。

    同角色内仍按跨组亲和度贪心（连得紧的相邻）；全部组都无法识别语义时
    退回 order_groups 的纯亲和度排序，保持无语义设计的既有行为。
    """
    if len(group_order) <= 1:
        return list(group_order)
    roles = {g: _group_role(g, members.get(g, []), comp_by_ref) for g in group_order}
    if all(r == 5 for r in roles.values()):
        return order_groups(group_order, members, aff)
    by_role = {}
    for g in group_order:
        by_role.setdefault(roles[g], []).append(g)
    result = []
    for role in sorted(by_role):
        subset = by_role[role]
        if len(subset) == 1:
            result.extend(subset)
        else:
            sub_members = {g: members[g] for g in subset}
            result.extend(order_groups(subset, sub_members, aff))
    return result


# ---------------------------------------------------------------- 原理图布局

def layout_schematic(design, cells, max_cols=4, x_origin=22.0, y_origin=40.0,
                     row_gap=5.0, group_pad_x=7.0, group_pad_top=11.0,
                     group_pad_bottom=7.0, group_gap=20.0, slot_gap=10.0):
    """变宽列 + 亲和度排序的原理图布局。

    返回 (positions, group_order, members, group_boxes, bounds)。
    cells: ref -> (cell_w, cell_h)。
    """
    aff = affinity_graph(design)
    comp_by_ref = {c["ref"]: c for c in design.get("components", []) or []}

    # 分组（兼容旧结构 + 重名处理）
    members, ref_to_group, group_order = {}, {}, []
    for g in design.get("groups", []) or []:
        name = g.get("name") or "模块"
        refs = [r for r in (g.get("refs") or []) if r in comp_by_ref]
        if not refs:
            continue
        if name in members:
            name = "%s %d" % (name, group_order.count(name) + 1)
        group_order.append(name)
        members[name] = refs
        for r in refs:
            ref_to_group[r] = name
    rest = [r for r in comp_by_ref if r not in ref_to_group]
    if rest:
        group_order.append("其他")
        members["其他"] = rest
    if not group_order and comp_by_ref:
        group_order, members = ["电路"], {"电路": list(comp_by_ref)}
    # v3.9.1：模块按信号流方向排（接口/电源 → 传感 → 处理 → 驱动 → 指示），
    # 无语义组名时退回亲和度排序
    group_order = signal_flow_group_order(group_order, members, comp_by_ref, aff)

    # 每组内按亲和度排序 → 切成变宽列网格
    positions, group_boxes = {}, {}
    y_cursor = y_origin
    max_right = x_origin

    for gname in group_order:
        refs = order_refs(members[gname], aff)
        cols = min(len(refs), max(1, max_cols))
        rows = math.ceil(len(refs) / cols)
        matrix = [refs[i * cols:(i + 1) * cols] for i in range(rows)]

        # 每列宽度 = 该列最宽元件 + 间隙（关键改进：不再全局统一）
        col_w = []
        for j in range(cols):
            widths = [cells[r][0] for row in matrix if j < len(row) for r in [row[j]]]
            col_w.append((max(widths) if widths else 12.0) + slot_gap)
        x_offsets = [x_origin]
        for w in col_w[:-1]:
            x_offsets.append(x_offsets[-1] + w)

        cy = y_cursor
        for i, row in enumerate(matrix):
            row_h = max(cells[r][1] for r in row)
            for j, r in enumerate(row):
                # 元件在自己的变宽列里居中
                cx = x_offsets[j] + (col_w[j] - slot_gap) / 2.0
                positions[r] = (_snap(cx, GRID_SCHEMATIC),
                                _snap(cy + row_h / 2.0, GRID_SCHEMATIC))
            cy += row_h + row_gap
        total_h = cy - row_gap - y_cursor
        box_w = sum(col_w) - slot_gap
        group_boxes[gname] = (
            _snap(x_origin - group_pad_x, GRID_SCHEMATIC),
            _snap(y_cursor - group_pad_top, GRID_SCHEMATIC),
            _snap(x_origin + box_w + group_pad_x, GRID_SCHEMATIC),
            _snap(y_cursor + total_h + group_pad_bottom, GRID_SCHEMATIC),
        )
        max_right = max(max_right, x_origin + box_w + group_pad_x)
        y_cursor = y_cursor + total_h + group_gap

    bounds = (0.0, 0.0, _snap(max_right + 14.0, GRID_SCHEMATIC),
              _snap(y_cursor + 16.0, GRID_SCHEMATIC))
    return positions, group_order, members, group_boxes, bounds


# ---------------------------------------------------------------- PCB 布局

def _hpwl(nets, centers):
    """半周长线长（Half-Perimeter Wire Length），布线布局的标准代价。"""
    total = 0.0
    for net in nets:
        pts = [centers[c["ref"]] for c in net.get("connections", [])
               if c.get("ref") in centers]
        if len(pts) < 2:
            continue
        total += (max(p[0] for p in pts) - min(p[0] for p in pts)
                  + max(p[1] for p in pts) - min(p[1] for p in pts))
    return total


def _overlap_area(a, b):
    ox = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    oy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return ox * oy


def layout_pcb(design, items, seed=42, iterations=2200, target_w=None, target_h=None):
    """模拟退火 PCB 布局。

    items: [{ref, w, h, rot, ...}]（w/h 已是旋转后的 courtyard 尺寸）
    返回 (positions, metrics)。positions: ref -> (x, y)。
    """
    rng = random.Random(seed)
    refs = [it["ref"] for it in items]
    by_ref = {it["ref"]: it for it in items}
    if not refs:
        return {}, {}

    nets = design.get("nets", []) or []
    aff = affinity_graph(design)

    # ---- v3.9.1 分区式初始布局：按信号流角色把模块排成从左到右的条带 ----
    # 真实工程的板子是有方向性的：接口/端子靠一侧，传感器靠近采样口，
    # 处理级居中，输出/指示在另一侧。旧初始布局（亲和度一行多列）没有
    # 方向性，退火又没有锚定，结果就是元件位置随机、飞线乱。
    comp_by_ref = {c.get("ref"): c for c in design.get("components", []) or []}
    member_map = {}
    for g in design.get("groups", []) or []:
        name = g.get("name") or "模块"
        refs_g = [r for r in (g.get("refs") or []) if r in by_ref]
        if refs_g:
            member_map.setdefault(name, [])
            for r in refs_g:
                if r not in member_map[name]:
                    member_map[name].append(r)
    rest = [r for r in refs if r not in {x for rs in member_map.values() for x in rs}]
    if rest:
        member_map["其他"] = rest
    group_seq = signal_flow_group_order(
        list(member_map.keys()), member_map, comp_by_ref, aff)

    STRIP_GAP = 5.0       # 条带间通道（布线 + 视觉留白）
    pos = {}
    x_cursor = 0.0
    strip_centers = {}
    for gname in group_seq:
        refs_g = [r for r in member_map[gname] if r in by_ref]
        if not refs_g:
            continue
        cols_g = max(1, int(math.ceil(math.sqrt(len(refs_g)))))
        pitch_g = max(max(by_ref[r]["w"], by_ref[r]["h"]) + 2.0 for r in refs_g)
        rows_g = int(math.ceil(len(refs_g) / cols_g))
        strip_x0 = x_cursor
        for i, r in enumerate(order_refs(refs_g, aff)):
            # 行相对条带垂直中心对称展开，各条带高度不齐时组质心仍在 y≈0，
            # 全板不会出现「一角堆满、对角全空」的失衡布局
            ly = (i // cols_g - (rows_g - 1) / 2.0) * pitch_g
            pos[r] = (_snap(strip_x0 + pitch_g * (i % cols_g), GRID_PCB),
                      _snap(ly, GRID_PCB))
        strip_w = cols_g * pitch_g
        strip_centers[gname] = (strip_x0 + strip_w / 2.0, 0.0)
        x_cursor += strip_w + STRIP_GAP
    # 未被分组覆盖的元件（防御：member_map 已含"其他"，理论上不会到这里）
    for r in refs:
        if r not in pos:
            pos[r] = (_snap(x_cursor, GRID_PCB), 0.0)

    # 中心化：后续越界惩罚以原点为中心，才好套用 target_w / target_h
    mx = sum(x for x, _ in pos.values()) / len(pos)
    my = sum(y for _, y in pos.values()) / len(pos)
    pos = {r: (_snap(x - mx, GRID_PCB), _snap(y - my, GRID_PCB))
           for r, (x, y) in pos.items()}
    anchors = {g: (strip_centers[g][0] - mx, strip_centers[g][1] - my)
               for g in group_seq if g in strip_centers}
    anchor_members = {g: [r for r in member_map[g] if r in pos] for g in anchors}

    def boxes(p):
        return {r: (p[r][0] - by_ref[r]["w"] / 2, p[r][1] - by_ref[r]["h"] / 2,
                    p[r][0] + by_ref[r]["w"] / 2, p[r][1] + by_ref[r]["h"] / 2)
                for r in refs}

    def cost(p):
        centers = dict(p)
        c = _hpwl(nets, centers)
        bxs = boxes(p)
        # 重叠（硬惩罚）
        ov = 0.0
        for i, a in enumerate(refs):
            for b in refs[i + 1:]:
                ov += _overlap_area(bxs[a], bxs[b])
        c += 12.0 * ov
        # 组连续性：同组元件质心应尽量聚在一起
        for g in design.get("groups", []) or []:
            gr = [r for r in (g.get("refs") or []) if r in p]
            if len(gr) > 1:
                gx = sum(p[r][0] for r in gr) / len(gr)
                gy = sum(p[r][1] for r in gr) / len(gr)
                c += 0.35 * sum(abs(p[r][0] - gx) + abs(p[r][1] - gy) for r in gr)
        # v3.9.1 组锚定：把每个模块的质心拉向信号流条带的初始位置，
        # 防止 HPWL 把整个组拉到别的分区、破坏「接口靠边 → 传感 → 处理 →
        # 输出」的工程方向性。权重按组内元件数放大，小元件组同样守得住。
        for g, refs_g in anchor_members.items():
            if len(refs_g) < 1:
                continue
            gx = sum(p[r][0] for r in refs_g) / len(refs_g)
            gy = sum(p[r][1] for r in refs_g) / len(refs_g)
            c += 1.5 * len(refs_g) * (abs(gx - anchors[g][0])
                                      + abs(gy - anchors[g][1]))
        # 越界惩罚（有目标尺寸时）
        if target_w and target_h:
            for r in refs:
                x, y = p[r]
                c += 8.0 * (max(0.0, abs(x) - target_w / 2) + max(0.0, abs(y) - target_h / 2))
        return c

    cur = dict(pos)
    cur_c = cost(cur)
    best, best_c = dict(cur), cur_c
    n = len(refs)
    pitch = max(max(by_ref[r]["w"], by_ref[r]["h"]) + 2.0 for r in refs)

    for it in range(iterations):
        # 线性降温
        t = 3.0 * (1.0 - it / max(1, iterations)) + 0.02
        cand = dict(cur)
        if n >= 2 and rng.random() < 0.12:
            # 交换两个元件（帮助跳出局部最优）
            a, b = rng.sample(refs, 2)
            cand[a], cand[b] = cur[b], cur[a]
        else:
            r = rng.choice(refs)
            # 步长取 pitch/3：分区锚定下允许跨带移动，但不会一步飞穿两个条带
            dx = _snap(rng.uniform(-pitch / 3, pitch / 3), GRID_PCB)
            dy = _snap(rng.uniform(-pitch / 3, pitch / 3), GRID_PCB)
            cand[r] = (_snap(cur[r][0] + dx, GRID_PCB),
                       _snap(cur[r][1] + dy, GRID_PCB))
        new_c = cost(cand)
        if new_c < cur_c or rng.random() < math.exp(min(0.0, (cur_c - new_c) / t)):
            cur, cur_c = cand, new_c
            if cur_c < best_c:
                best, best_c = dict(cur), cur_c

    # ---- 严格分离后处理：模拟退火允许软重叠换取更低线长，这里把仍然
    #      重叠的元件沿最小分离轴推开，直到 courtyard 完全不重叠。----
    gap = 1.2  # v3.9.1：封装间距 0.6→1.2mm，给布线和丝印留出可读空间
    pos = dict(best)
    for _ in range(150):
        moved = False
        for i, a in enumerate(refs):
            for b in refs[i + 1:]:
                ax, ay = pos[a]
                bx, by = pos[b]
                dx_need = (by_ref[a]["w"] + by_ref[b]["w"]) / 2 + gap - abs(ax - bx)
                dy_need = (by_ref[a]["h"] + by_ref[b]["h"]) / 2 + gap - abs(ay - by)
                if dx_need > 0 and dy_need > 0:
                    # 沿重叠较小的轴推开
                    if dx_need < dy_need:
                        sign = 1.0 if ax <= bx else -1.0
                        shift = dx_need / 2 + 0.05
                        pos[a] = (ax - sign * shift, ay)
                        pos[b] = (bx + sign * shift, by)
                    else:
                        sign = 1.0 if ay <= by else -1.0
                        shift = dy_need / 2 + 0.05
                        pos[a] = (ax, ay - sign * shift)
                        pos[b] = (bx, by + sign * shift)
                    moved = True
        if not moved:
            break

    # 归一化到正坐标
    min_x = min(x for x, _ in pos.values())
    min_y = min(y for _, y in pos.values())
    out = {r: (_snap(pos[r][0] - min_x, GRID_PCB),
               _snap(pos[r][1] - min_y, GRID_PCB)) for r in refs}

    bxs = {r: (out[r][0] - by_ref[r]["w"] / 2, out[r][1] - by_ref[r]["h"] / 2,
               out[r][0] + by_ref[r]["w"] / 2, out[r][1] + by_ref[r]["h"] / 2)
           for r in refs}
    overlaps = sum(1 for i, a in enumerate(refs) for b in refs[i + 1:]
                   if _overlap_area(bxs[a], bxs[b]) > 0.01)
    metrics = {
        "algorithm": "simulated-annealing-zoned",
        "seed": seed,
        "iterations": iterations,
        "hpwl": round(_hpwl(nets, out), 2),
        "overlaps": overlaps,
        "cost": round(best_c, 2),
        "group_flow": group_seq,
    }
    return out, metrics

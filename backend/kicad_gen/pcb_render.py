# -*- coding: utf-8 -*-
"""布线后的 .kicad_pcb → 真实工程图样式的铜层走线 SVG（v3.9.2）

用户诉求：最终呈现的工程图像要有真实电路板的样子——铜走线（正交 + 45°）、
焊盘、过孔、粗细分级、板框，而不是元件卡片示意。

实现：
  · 复用 footprints.parse 解析 .kicad_pcb 的 S-expression
  · 提取 segment（铜走线）/ via（过孔）/ footprint（pad + 丝印）/ gr_line（板框）
  · 顶层铜画正红、底层铜画暗青（双面板可分辨），线宽用文件里的真实值
    （freerouting 已按电源/信号分级），焊盘按真实形状与尺寸绘制
  · 没布到的网络画浅色虚线飞线，如实呈现「还没布完」，绝不假装连通
  · 输出自包含 SVG（标题栏 + 统计 + 图例），供前端展示与工程包归档
"""

from __future__ import annotations

import html
import math

from . import footprints as fplib

# 配色（红层工程图风格）
C_TOP = "#C0392B"        # 顶层铜
C_BOTTOM = "#2E6E8E"     # 底层铜
C_PAD_TOP = "#B03024"
C_PAD_BOTTOM = "#275E7A"
C_BOARD = "#FFFFFF"
C_EDGE = "#4A4A4A"       # 板框
C_SILK = "#9A9A9A"       # 丝印轮廓
C_RAT = "#C9A0A0"        # 未布线飞线
C_TEXT = "#3A3A3A"

POWER_PAT = ("GND", "VCC", "VDD", "5V", "3V3", "12V", "VIN", "VBAT", "VBUS")


def _kids(node, name):
    return [c for c in node[1:] if isinstance(c, list) and c and c[0] == name]


def _kid(node, name):
    ks = _kids(node, name)
    return ks[0] if ks else None


def _f(node, idx, default=0.0):
    """取 node[idx] 的浮点值（node[0] 是标签名）"""
    if node is None or len(node) <= idx:
        return float(default)
    try:
        return float(str(node[idx]))
    except (TypeError, ValueError):
        return float(default)


def _s(node, idx, default=""):
    if node is None or len(node) <= idx:
        return default
    return str(node[idx])


def _at_xy(node):
    """(at x y [rot]) → (x, y, rot)"""
    if node is None:
        return 0.0, 0.0, 0.0
    rot = _f(node, 3, 0.0) if len(node) > 3 else 0.0
    return _f(node, 1), _f(node, 2), rot


def _rot_apply(fx, fy, fr, px, py):
    """KiCad 文件坐标系（y 向下）下的 footprint 旋转，pad 局部 → 世界坐标"""
    r = math.radians(fr)
    return (fx + px * math.cos(r) + py * math.sin(r),
            fy - px * math.sin(r) + py * math.cos(r))


def _parse_pcb(text):
    """提取 nets / segments / vias / footprints / edge lines / silk lines"""
    root = fplib.parse(text)
    nets, segs, vias, fps, edges, silks = {}, [], [], [], [], []
    for node in root[1:]:
        if not isinstance(node, list) or not node:
            continue
        tag = str(node[0])
        if tag == "net":
            name = _s(node, 2) if len(node) > 2 else ""
            nets[int(_f(node, 1))] = name
        elif tag == "segment":
            st, en = _kid(node, "start"), _kid(node, "end")
            if st is None or en is None:
                continue
            layer = _s(_kid(node, "layer"), 1, "F.Cu")
            segs.append({
                "x1": _f(st, 1), "y1": _f(st, 2),
                "x2": _f(en, 1), "y2": _f(en, 2),
                "w": _f(_kid(node, "width"), 1, 0.25),
                "layer": layer, "net": int(_f(_kid(node, "net"), 1, -1)),
            })
        elif tag == "via":
            at = _kid(node, "at")
            if at is None:
                continue
            vias.append({
                "x": _f(at, 1), "y": _f(at, 2),
                "size": _f(_kid(node, "size"), 1, 0.6),
                "drill": _f(_kid(node, "drill"), 1, 0.3),
                "layer": _s(_kid(node, "layers"), 1, "F.Cu"),
            })
        elif tag == "footprint":
            fps.append(node)
        elif tag == "gr_line":
            layer = _s(_kid(node, "layer"), 1, "")
            st, en = _kid(node, "start"), _kid(node, "end")
            if st is None or en is None:
                continue
            seg = {"x1": _f(st, 1), "y1": _f(st, 2),
                   "x2": _f(en, 1), "y2": _f(en, 2),
                   "w": _f(_kid(node, "width"), 1, 0.15)}
            (edges if "Edge.Cuts" in layer else silks).append(seg)
        elif tag == "gr_rect":
            layer = _s(_kid(node, "layer"), 1, "")
            st, en = _kid(node, "start"), _kid(node, "end")
            if st is None or en is None:
                continue
            x1, y1, x2, y2 = _f(st, 1), _f(st, 2), _f(en, 1), _f(en, 2)
            w = _f(_kid(node, "width"), 1, 0.15)
            for a, b in (((x1, y1), (x2, y1)), ((x2, y1), (x2, y2)),
                         ((x2, y2), (x1, y2)), ((x1, y2), (x1, y1))):
                seg = {"x1": a[0], "y1": a[1], "x2": b[0], "y2": b[1], "w": w}
                (edges if "Edge.Cuts" in layer else silks).append(seg)
    return nets, segs, vias, fps, edges, silks


def _footprint_data(node):
    """footprint → ref, value, at, pads[{x,y,w,h,shape,layer,net}], silk lines"""
    fx, fy, fr = _at_xy(_kid(node, "at"))
    ref, value = "", ""
    for t in _kids(node, "fp_text") + _kids(node, "property"):
        kind = _s(t, 1)
        if kind == "reference":
            ref = _s(t, 2)
        elif kind == "value":
            value = _s(t, 2)
    pads, silks = [], []
    for p in _kids(node, "pad"):
        px, py, _ = _at_xy(_kid(p, "at"))
        sz = _kid(p, "size")
        pw, ph = _f(sz, 1, 0.6), _f(sz, 2, 0.6)
        wx, wy = _rot_apply(fx, fy, fr, px, py)
        layers_node = _kid(p, "layers") or []
        layer_names = " ".join(str(x) for x in layers_node[1:])
        layer = "B.Cu" if "B.Cu" in layer_names else "F.Cu"
        shape = _s(p, 3, "rect").lower()
        net_name = _s(_kid(p, "net"), 2, "")
        pads.append({"x": wx, "y": wy, "w": pw, "h": ph,
                     "shape": shape, "layer": layer, "net": net_name})
    for g in _kids(node, "fp_line") + _kids(node, "fp_rect"):
        layer = _s(_kid(g, "layer"), 1, "")
        if "SilkS" not in layer and "Fab" not in layer:
            continue
        st, en = _kid(g, "start"), _kid(g, "end")
        if st is None or en is None:
            continue
        x1, y1 = _rot_apply(fx, fy, fr, _f(st, 1), _f(st, 2))
        x2, y2 = _rot_apply(fx, fy, fr, _f(en, 1), _f(en, 2))
        silks.append({"x1": x1, "y1": y1, "x2": x2, "y2": y2})
    return {"ref": ref, "value": value, "x": fx, "y": fy, "rot": fr,
            "pads": pads, "silks": silks}


def render_pcb_svg(pcb_text, title=None):
    """布线后的 .kicad_pcb → 自包含铜层走线 SVG 字符串"""
    nets, segs, vias, fp_nodes, edges, silk_global = _parse_pcb(pcb_text)
    fps = [_footprint_data(n) for n in fp_nodes]

    # ---- 全图坐标范围（板框优先，pad 兜底）----
    xs, ys = [], []
    for e in edges:
        xs += [e["x1"], e["x2"]]
        ys += [e["y1"], e["y2"]]
    for fp in fps:
        for p in fp["pads"]:
            xs.append(p["x"])
            ys.append(p["y"])
    if not xs:
        xs, ys = [0.0, 10.0], [0.0, 10.0]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    PAD_X, PAD_TOP, PAD_BOTTOM = 6.0, 14.5, 8.0  # 顶部留标题栏+统计行
    W = max((x1 - x0) + 2 * PAD_X, 60.0)
    H = max((y1 - y0) + PAD_TOP + PAD_BOTTOM, 40.0)

    def X(v):
        return round(v - x0 + PAD_X, 2)

    def Y(v):
        return round(v - y0 + PAD_TOP, 2)

    parts = []

    # 标题栏
    title_text = html.escape(title or "PCB 铜层走线图")
    routed_nets = {nets.get(s["net"]) for s in segs if s["net"] > 0}
    pad_nets = {p["net"] for fp in fps for p in fp["pads"] if p["net"]}
    cover = (len(routed_nets & pad_nets) / len(pad_nets) * 100) if pad_nets else 0.0
    total_len = sum(
        math.hypot(s["x2"] - s["x1"], s["y2"] - s["y1"]) for s in segs)
    parts.append(
        f'<g class="titlebar">'
        f'<rect x="0" y="0" width="{round(W,2)}" height="9" fill="#1A1A1A"/>'
        f'<text x="3" y="6.2" fill="#FFFFFF" font-size="4.2" font-weight="bold">{title_text}</text>'
        f'<text x="3" y="12.2" fill="#666" font-size="2.5">'
        f'{len(segs)} 段走线 · {len(vias)} 过孔 · 双层 · 信号覆盖 {cover:.0f}% · '
        f'总长 {total_len / 10:.1f} cm</text>'
        f'</g>'
    )

    # 板底与板框
    parts.append(f'<rect x="{X(x0)}" y="{Y(y0)}" width="{round(x1 - x0, 2)}" '
                 f'height="{round(y1 - y0, 2)}" fill="{C_BOARD}" '
                 f'stroke="{C_EDGE}" stroke-width="0.25"/>')

    # 全局丝印（板外标题等）
    for e in silk_global:
        parts.append(f'<line x1="{X(e["x1"])}" y1="{Y(e["y1"])}" x2="{X(e["x2"])}" '
                     f'y2="{Y(e["y2"])}" stroke="{C_SILK}" stroke-width="{e["w"]}"/>')

    # 封装丝印轮廓
    silk_parts = []
    for fp in fps:
        for l in fp["silks"]:
            silk_parts.append(f'<line x1="{X(l["x1"])}" y1="{Y(l["y1"])}" '
                              f'x2="{X(l["x2"])}" y2="{Y(l["y2"])}" '
                              f'stroke="{C_SILK}" stroke-width="0.12"/>')
    if silk_parts:
        parts.append('<g class="silk">' + "".join(silk_parts) + "</g>")

    # 底层铜（先画，顶层覆盖其上）
    bottom = [s for s in segs if "B.Cu" in s["layer"]]
    top = [s for s in segs if "B.Cu" not in s["layer"]]
    for group, color in ((bottom, C_BOTTOM), (top, C_TOP)):
        if not group:
            continue
        lines = []
        for s in group:
            lines.append(f'<line x1="{X(s["x1"])}" y1="{Y(s["y1"])}" '
                         f'x2="{X(s["x2"])}" y2="{Y(s["y2"])}" '
                         f'stroke="{color}" stroke-width="{max(0.12, s["w"])}" '
                         f'stroke-linecap="round" data-net="{nets.get(s["net"], "")}"/>')
        parts.append(f'<g class="copper">{"".join(lines)}</g>')

    # 过孔
    for v in vias:
        r = v["size"] / 2
        drill = v["drill"] / 2
        parts.append(
            f'<g class="via"><circle cx="{X(v["x"])}" cy="{Y(v["y"])}" r="{round(r, 3)}" '
            f'fill="none" stroke="{C_TOP}" stroke-width="0.12"/>'
            f'<circle cx="{X(v["x"])}" cy="{Y(v["y"])}" r="{round(drill, 3)}" '
            f'fill="#FFFFFF"/></g>'
        )

    # 未布线网络的飞线（如实呈现，不假装连通）
    net_pads = {}
    for fp in fps:
        for p in fp["pads"]:
            if p["net"]:
                net_pads.setdefault(p["net"], []).append((p["x"], p["y"]))
    wired = set(routed_nets) | set()
    rat_parts = []
    for name, pts in net_pads.items():
        if name in wired or len(pts) < 2:
            continue
        for a, b in zip(pts, pts[1:]):
            rat_parts.append(f'<line x1="{X(a[0])}" y1="{Y(a[1])}" '
                             f'x2="{X(b[0])}" y2="{Y(b[1])}" stroke="{C_RAT}" '
                             f'stroke-width="0.15" stroke-dasharray="0.8 0.5"/>')
    if rat_parts:
        parts.append('<g class="ratlines">' + "".join(rat_parts) + "</g>")

    # 焊盘（走线之上）；无网络的大焊盘按安装孔样式画（白心 + 灰环）
    for fp in fps:
        for p in fp["pads"]:
            cx, cy = X(p["x"]), Y(p["y"])
            if not p["net"] and max(p["w"], p["h"]) >= 2.5:
                r = round(max(p["w"], p["h"]) / 2, 3)
                drill = round(r * 0.55, 3)
                parts.append(
                    f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" '
                    f'stroke="#8A8A8A" stroke-width="0.3"/>'
                    f'<circle cx="{cx}" cy="{cy}" r="{drill}" fill="#FFFFFF" '
                    f'stroke="#B5B5B5" stroke-width="0.1"/>')
                continue
            color = C_PAD_TOP if p["layer"] == "F.Cu" else C_PAD_BOTTOM
            if p["shape"] == "circle":
                parts.append(f'<circle cx="{cx}" cy="{cy}" '
                             f'r="{round(p["w"] / 2, 3)}" fill="{color}"/>')
            else:
                rx = round(p["w"] / 2, 3) if p["shape"] in ("oval", "roundrect") else 0
                parts.append(f'<rect x="{round(cx - p["w"] / 2, 3)}" '
                             f'y="{round(cy - p["h"] / 2, 3)}" '
                             f'width="{round(p["w"], 3)}" height="{round(p["h"], 3)}" '
                             f'rx="{rx}" fill="{color}"/>')

    # 封装位号
    refs = []
    for fp in fps:
        if not fp["ref"]:
            continue
        refs.append(f'<text x="{X(fp["x"])}" y="{Y(fp["y"])}" font-size="1.6" '
                    f'font-weight="bold" fill="{C_TEXT}" text-anchor="middle">'
                    f'{html.escape(fp["ref"])}</text>')
    if refs:
        parts.append('<g class="refs">' + "".join(refs) + "</g>")

    # 图例（单行文本，避免小字号中文被浏览器放大后互相重叠）
    fy = round(H - 2.2, 2)
    parts.append(
        f'<g class="legend">'
        f'<text x="2.5" y="{fy}" font-size="2.8" fill="#555">'
        f'■ 红线 顶层铜　■ 蓝线 底层铜　┄ 粉虚线 飞线（电源走整地层）　○ 过孔</text>'
        f'</g>'
    )

    css = ("text{font-family:'Segoe UI','Microsoft YaHei',sans-serif;}"
           ".copper line,.ratlines line{stroke-linecap:round;}")
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" '
           f'viewBox="0 0 {round(W, 2)} {round(H, 2)}" width="980" '
           f'class="pcb-render"><style>{css}</style>{"".join(parts)}</svg>')
    return svg

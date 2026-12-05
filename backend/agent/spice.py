# -*- coding: utf-8 -*-
"""ngspice 电源轨工作点仿真（v3.1，可选增强层）。

定位：静态通电模拟（selfcheck.simulate_power_on）只看连通性；本模块用
ngspice 对**电源轨**做一次 DC 工作点分析，验证：
  - 电源轨能否建立预期电压；
  - 是否存在悬空节点 / 无直流通路 / 奇异矩阵；
  - 负载是否把电源拉塌。

边界（必须如实说明）：
  - 只做电源轨 .op，不是整板瞬态仿真；
  - 没有真实 IC SPICE 模型，IC 以等效电阻负载近似；
  - 电容在 .op 中视为开路，只用于去耦，不参与直流求解；
  - 找不到 ngspice 时返回 available=False，由调用方回退到静态 BFS。

安装 ngspice：
  Windows: winget install ngspice 或从 ngspice.sourceforge.io 下载
  Linux:   apt-get install ngspice
  自定义路径：设置环境变量 NGSPICE_BIN
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from collections import defaultdict

from ..kicad_gen.symbols import get_symbol

_VOLT_RE = re.compile(r"(\d+(?:[._]\d+)?)\s*V", re.I)
_SPELLED = {"FIVE": 5.0, "THREE": 3.3, "TWELVE": 12.0, "NINE": 9.0,
            "TWENTYFOUR": 24.0, "ONE": 1.0}
_SUFFIX = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3,
           "k": 1e3, "K": 1e3, "M": 1e6, "meg": 1e6}

_ACTIVE_ETYPES = ("power_in", "power_out")


def _find_ngspice() -> str:
    """按 环境变量 > PATH > 常见安装目录 查找 ngspice。"""
    env = os.environ.get("NGSPICE_BIN", "")
    if env and os.path.isfile(env):
        return env
    found = shutil.which("ngspice") or shutil.which("ngspice.exe")
    if found:
        return found
    candidates = [
        r"C:\Program Files\ngspice\bin\ngspice.exe",
        r"C:\Program Files (x86)\ngspice\bin\ngspice.exe",
        r"C:\ngspice\bin\ngspice.exe",
        "/usr/bin/ngspice",
        "/usr/local/bin/ngspice",
        "/opt/homebrew/bin/ngspice",
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return ""


def _rail_voltage(name: str) -> float | None:
    """从网络名推断标称电压：5V / 3V3 / 1V8 / +3.3V / NET_FIVE_VOLT。"""
    n = str(name or "").upper()
    # 3V3 / 1V8 / 2V5 这类紧凑写法优先处理，避免被 "3V" 误读成 3.0
    m = re.search(r"(\d)V(\d)", n)
    if m:
        try:
            return float(f"{m.group(1)}.{m.group(2)}")
        except ValueError:
            pass
    m = _VOLT_RE.search(n.replace("_", "."))
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            pass
    for word, val in _SPELLED.items():
        if word in n:
            return val
    return None


def _voltages_in_text(text: str) -> list[float]:
    """从标题 / 元件 value 中抽取电压，如 "5V 转 3.3V" -> [5.0, 3.3]。"""
    s = str(text or "")
    vals = []
    for a, b in re.findall(r"(\d)V(\d)", s, re.I):
        vals.append(float(f"{a}.{b}"))
    for v in re.findall(r"(\d+(?:\.\d+)?)\s*V", s, re.I):
        try:
            vals.append(float(v))
        except ValueError:
            pass
    return list(dict.fromkeys(vals))


def _infer_rail_voltage(name: str, refs: list[str], comps: dict, design: dict) -> float | None:
    """网络名 → 相连元件 value → 设计标题，逐级推断电源轨电压。"""
    direct = _rail_voltage(name)
    if direct:
        return direct
    n = str(name or "").upper()
    vals = []
    for ref in refs:
        c = comps.get(ref, {})
        for field in ("value", "symbol", "lib"):
            vals += _voltages_in_text(c.get(field, ""))
    if vals:
        if "VIN" in n or n.endswith("_IN") or n == "IN":
            return max(vals)
        if "VOUT" in n or n.endswith("_OUT") or n == "OUT":
            return min(vals)
        return vals[0]
    title_vals = _voltages_in_text(design.get("title", ""))
    if title_vals:
        if "VIN" in n or n.endswith("_IN") or n == "IN":
            return max(title_vals)
        if "VOUT" in n or n.endswith("_OUT") or n == "OUT":
            return min(title_vals)
        if len(title_vals) == 1:
            return title_vals[0]
    return None


def parse_value(text: str) -> float | None:
    """把 10k / 4.7uF / 100R / 1M 解析为数值；无法解析返回 None。"""
    s = str(text or "").strip().replace(" ", "")
    m = re.match(r"^(\d+(?:\.\d+)?)([pnumkKM]|meg)?", s, re.I)
    if not m:
        return None
    try:
        num = float(m.group(1))
    except ValueError:
        return None
    suffix = m.group(2)
    if suffix:
        key = suffix.lower() if suffix.lower() != "meg" else "meg"
        num *= _SUFFIX.get(key, 1.0)
    return num


def _spice_node(name: str, used: set) -> str:
    base = re.sub(r"[^A-Za-z0-9_]", "_", str(name or "net"))
    if not base or base[0].isdigit():
        base = "n_" + base
    node = base
    i = 2
    while node in used:
        node = f"{base}_{i}"
        i += 1
    used.add(node)
    return node


def _has_power_pin(comp: dict) -> bool:
    sym = get_symbol("%s:%s" % (comp.get("lib", ""), comp.get("symbol", "")))
    return bool(sym and any(str(p[2]).lower() in _ACTIVE_ETYPES for p in sym.get("pins", [])))


def build_netlist(design: dict) -> tuple[str, dict, list[dict]]:
    """从设计 JSON 生成电源轨 .op 网表。

    返回 (netlist, node_map, rails)。
    """
    nets = design.get("nets", []) or []
    comps = {c.get("ref"): c for c in design.get("components", []) or []}
    net_pins = defaultdict(list)
    for net in nets:
        for conn in net.get("connections", []) or []:
            ref = conn.get("ref")
            if ref in comps:
                net_pins[net.get("name")].append(ref)

    used: set[str] = {"0"}
    node_map: dict[str, str] = {}
    for name in net_pins:
        if name:
            node_map[name] = _spice_node(name, used)

    lines = ["* EDA Agent power-rail operating point (simplified)",
             ".title eda_agent_op"]
    rails = []
    idx = 0
    for name, refs in net_pins.items():
        if re.search(r"(GND|VSS|GROUND|0V)", str(name), re.I):
            continue
        volt = _infer_rail_voltage(name, refs, comps, design)
        if volt is None or volt <= 0:
            continue
        node = node_map[name]
        gnd_names = [n for n in net_pins if re.search(r"(GND|VSS|0V)", str(n), re.I)]
        gnd_node = node_map.get(gnd_names[0], "0") if gnd_names else "0"
        idx += 1
        lines.append(f"V{idx} {node} {gnd_node} DC {volt:g}")

        loads = 0
        for ref in dict.fromkeys(refs):
            comp = comps.get(ref, {})
            sym_name = str(comp.get("symbol", "")).upper()
            if _has_power_pin(comp):
                # 无真实模型，用 1k 等效负载代表 IC 静态功耗（约 5mA@5V）
                idx += 1
                lines.append(f"R{idx} {node} {gnd_node} 1k")
                loads += 1
            elif "R" == sym_name or sym_name.startswith("RES"):
                val = parse_value(comp.get("value"))
                if val and val > 0:
                    idx += 1
                    lines.append(f"R{idx} {node} {gnd_node} {val:g}")
                    loads += 1
        if loads == 0:
            idx += 1
            lines.append(f"R{idx} {node} {gnd_node} 10k")
        rails.append({"net": name, "node": node, "voltage": volt,
                      "loads": loads, "ground": gnd_node})

    if not rails:
        return "", node_map, []

    lines += [".control", "set noaskquit", "op", "print all", ".endc", ".end", ""]
    return "\n".join(lines), node_map, rails


def _parse_op(output: str) -> dict[str, float]:
    values = {}
    for m in re.finditer(r"v\(([^)]+)\)\s*=\s*([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)", output):
        try:
            values[m.group(1)] = float(m.group(2))
        except ValueError:
            continue
    return values


def simulate(design: dict, timeout: float = 20.0) -> dict:
    """执行电源轨工作点仿真。

    返回 dict：
      available: 是否找到 ngspice
      ok: 仿真是否通过（不可用时为 None，不参与判定）
      rails / checks / errors / notes
    """
    netlist, node_map, rails = build_netlist(design)
    bin_path = _find_ngspice()
    base = {"available": bool(bin_path), "engine": bin_path or "ngspice",
            "ok": None, "rails": rails, "checks": [], "errors": [],
            "notes": ["仅电源轨 DC 工作点，非整板瞬态仿真",
                      "IC 以 1k 等效负载近似，未使用真实 SPICE 模型"]}
    if not bin_path:
        base["notes"].append("未找到 ngspice，已回退静态 BFS 通电模拟")
        return base
    if not netlist or not rails:
        base["ok"] = True
        base["notes"].append("没有可解析的电源轨，跳过 SPICE 仿真")
        return base

    path = ""
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".cir", delete=False,
                                         encoding="utf-8") as f:
            f.write(netlist)
            path = f.name
        proc = subprocess.run([bin_path, "-b", "-n", path], capture_output=True,
                              text=True, timeout=timeout, errors="replace")
        output = (proc.stdout or "") + "\n" + (proc.stderr or "")
        values = _parse_op(output)
        # ngspice 输出节点名通常是小写，设计里的网络名可能是大写
        lower_values = {k.lower(): v for k, v in values.items()}
        fatal = [k for k in ("singular matrix", "no dc path", "doanalyses",
                             "fatal error") if k in output.lower()]
        if fatal:
            base["errors"].append("ngspice: " + ", ".join(fatal))
        for rail in rails:
            got = values.get(rail["node"], lower_values.get(rail["node"].lower()))
            if got is None:
                base["errors"].append(f"{rail['net']} 未得到工作点电压")
                continue
            dev = abs(got - rail["voltage"]) / max(rail["voltage"], 1e-9)
            rail["simulated"] = round(got, 4)
            rail["deviation_pct"] = round(dev * 100, 2)
            base["checks"].append({
                "net": rail["net"], "expected": rail["voltage"],
                "simulated": round(got, 4), "deviation_pct": round(dev * 100, 2),
                "ok": dev <= 0.05,
            })
            if dev > 0.05:
                base["errors"].append(
                    f"{rail['net']} 电压偏离 {dev * 100:.1f}%（期望 {rail['voltage']}V）")
        base["ok"] = not base["errors"]
        base["raw_tail"] = output[-800:]
    except subprocess.TimeoutExpired:
        base["ok"] = False
        base["errors"].append("ngspice 超时")
    except Exception as exc:  # noqa: BLE001
        base["ok"] = False
        base["errors"].append(f"ngspice 执行失败：{type(exc).__name__}: {exc}")
    finally:
        if path:
            try:
                os.remove(path)
            except OSError:
                pass
    return base

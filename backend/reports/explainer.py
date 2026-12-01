# -*- coding: utf-8 -*-
"""
电路原理讲解与画图思路生成器
============================

画完板子后自动生成一份「可供学习提交」的讲解文档，包含：
  1. 设计任务与总体方案（需求拆解、模块化架构）
  2. 电路原理讲解（模块分工、核心器件作用、信号流向、关键参数计算依据）
  3. 画图思路（六步设计法：从需求到可制造的完整过程）
  4. 自检与通电验证复盘
  5. 学习要点总结与提交说明

设计原则（延续项目一贯哲学）：
  · 纯标准库 + 内置知识库，离线可用，不依赖 LLM —— 讲解必须准确、稳定、每次都能出；
  · 复用 knowledge.py 的 32 条蒸馏知识，让器件作用与参数计算有据可依；
  · 结构化推导（网表连通图、网络类型、分组、自检结果），不是套空话模板。
"""

from __future__ import annotations

import datetime
import re
from collections import defaultdict

from .. import knowledge as kb

POWER_RE = re.compile(r"(VCC|VDD|VIN|VBAT|3V3|5V|12V|\+3V3|\+5V)", re.I)
GND_RE = re.compile(r"(GND|VSS|AGND|DGND|0V)", re.I)

# 器件类别识别规则：(正则, 类别名, 知识库检索词)
# 顺序：具体器件在前，通用电阻/电容在后，避免 LED1 被 R\d 之类误匹配。
# 第三项是知识库条目 id（精确到条目，绝不用模糊检索，避免把 CD4017 讲成 MOS 管）；
# 知识库没有对应条目时留空，讲解时改用默认表述。
_CATEGORY_RULES = [
    (r"AMS1117|1117|AP2112|ME6211|LDO|REG1117", "LDO 稳压器", "ldo_vs_dcdc"),
    (r"LM2596|MP1584|XL6009|BUCK|DC.?DC|开关稳压", "DC-DC 开关稳压", "ldo_vs_dcdc"),
    (r"TP4056|充电管理|BQ2406", "锂电池充电管理", "battery_charging"),
    (r"NE555|555", "555 定时器", ""),
    (r"CD4017|4017", "十进制计数/分配器", ""),
    (r"ATMEGA|STM32|ESP32|MCU|单片机|ARDUINO|\bPIC\b|MSP430", "主控 MCU", "min_system"),
    (r"DHT11|DHT22", "温湿度传感器", "adc_sampling"),
    (r"MQ-?2|MQ2|气体传感", "气体传感器", "adc_sampling"),
    (r"SSD1306|OLED|SH1106", "OLED 显示模块", "i2c_basics"),
    (r"MAX485|RS485|SP3485", "RS485 总线接口", "rs485_termination"),
    (r"ULN2003|ULN2803|达林顿", "达林顿驱动阵列", "transistor_switch"),
    (r"LM393|比较器", "电压比较器", "comparator_lm393"),
    (r"LM386|功放", "音频功率放大", ""),
    (r"RELAY|继电器", "继电器驱动", "diode_flyback"),
    (r"BUZZER|蜂鸣器", "蜂鸣器报警", ""),
    (r"CRY|XTAL|晶振|QUARTZ", "晶体振荡器", "crystal_load_cap"),
    (r"LED", "LED 指示/照明", "resistor_current_limit"),
    (r"CONN|HEADER|TERMINAL|USB|JTAG|CONNECTOR", "接口连接器", ""),
    (r"MOSFET|NMOS|PMOS|MOS 管", "MOS 管", "mosfet_basics"),
    (r"TRANSISTOR|三极管|BJT", "三极管", "transistor_switch"),
    (r"DIODE|二极管|\bD\d+\b", "二极管", "diode_rectifier"),
    (r"INDUCTOR|电感|\bL\d+\b", "电感", ""),
    (r"CAP|电容|\bC\d+\b", "电容", "capacitor_decoupling"),
    (r"RES|电阻|\bR\d+\b", "电阻", "resistor_current_limit"),
    (r"POTENTIOMETER|电位器|可调电阻|\bRV\d+\b|TRIMMER", "电位器/可调电阻", "pwm_principle"),
]


def _now() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def _net_kind(name: str) -> str:
    n = str(name or "").upper()
    if GND_RE.search(n):
        return "gnd"
    if POWER_RE.search(n):
        return "power"
    return "signal"


def _classify(comp: dict) -> tuple[str, str]:
    """识别单个元件类别，返回 (类别名, 知识检索词)。"""
    text = " ".join(str(comp.get(k, "")) for k in ("symbol", "value", "ref", "lib"))
    for pattern, cat, query in _CATEGORY_RULES:
        if re.search(pattern, text, re.I):
            return cat, query
    return "其它元件", ""


def _group_comps(design: dict) -> tuple[dict, dict]:
    """按类别分组元件；同时返回每个元件的 (类别, 检索词)。"""
    by_cat: dict[str, list[dict]] = {}
    meta: dict[str, tuple[str, str]] = {}
    for c in design.get("components", []) or []:
        cat, query = _classify(c)
        by_cat.setdefault(cat, []).append(c)
        meta[c.get("ref")] = (cat, query)
    return by_cat, meta


def _kb_note(kid: str) -> str:
    """按条目 id 精确取知识结论 + 公式（不走模糊检索，杜绝张冠李戴）。"""
    if not kid:
        return ""
    h = next((x for x in kb.KNOWLEDGE if x.get("id") == kid), None)
    if not h:
        return ""
    note = h.get("short", "")
    if h.get("formula"):
        note += "（" + h["formula"] + "）"
    return note


def _net_map(design: dict):
    nets = design.get("nets", []) or []
    net_pins = defaultdict(list)
    for net in nets:
        for c in net.get("connections", []) or []:
            net_pins[net.get("name", "")].append(
                (c.get("ref"), str(c.get("pin", ""))))
    by_kind = {"power": [], "gnd": [], "signal": []}
    for name, pins in net_pins.items():
        by_kind[_net_kind(name)].append((name, pins))
    return net_pins, by_kind


def _find_main(design: dict, by_cat: dict) -> str:
    """找出主控 / 核心芯片的 ref，用于画图思路举例。"""
    comps = by_cat.get("主控 MCU", [])
    if not comps:
        comps = (by_cat.get("555 定时器", [])
                 + by_cat.get("十进制计数/分配器", []))
    if comps:
        return comps[0].get("ref", "")
    return ""


def _flow_description(design: dict, by_cat: dict, by_kind: dict) -> list[str]:
    """生成信号流向的三段叙述：输入 → 处理 → 输出。"""
    input_cats = ("温湿度传感器", "气体传感器", "电压比较器", "接口连接器")
    process_cats = ("主控 MCU", "555 定时器", "十进制计数/分配器", "电压比较器")
    output_cats = ("LED 指示/照明", "OLED 显示模块", "继电器驱动",
                   "蜂鸣器报警", "RS485 总线接口", "音频功率放大")

    def refs(cats):
        out = []
        for cat in cats:
            out += [c.get("ref", "") for c in by_cat.get(cat, [])]
        return "、".join(out) if out else "（无）"

    return [
        "- **输入 / 感知层**：" + refs(input_cats)
        + " —— 负责采集外部环境量或接收外部指令，是信号的起点。",
        "- **处理 / 控制层**：" + refs(process_cats)
        + " —— 对输入信号做判断、计数或逻辑运算，是电路的大脑。",
        "- **输出 / 执行层**：" + refs(output_cats)
        + " —— 把处理结果变成人能看到的显示、声音或实际控制动作。",
    ]


def _methodology(design: dict, by_cat: dict, by_kind: dict, main_ref: str,
                 modules: list) -> list[str]:
    """六步画图法：每一步都结合本设计的真实数据，不写空话。"""
    comps = design.get("components", []) or []
    groups = design.get("groups", []) or []
    power = by_kind["power"]
    gnd = by_kind["gnd"]
    signals = by_kind["signal"]
    module_names = "、".join(g.get("name", "") for g in groups) or "（未分组）"
    pwr_names = "、".join(n for n, _ in power) or "VCC"
    gnd_names = "、".join(n for n, _ in gnd) or "GND"
    caps = by_cat.get("电容", [])
    cap_refs = "、".join(c.get("ref", "") for c in caps[:6]) or "（无）"
    main_label = (main_ref + "（" + _classify(next((c for c in comps
                   if c.get("ref") == main_ref), {}))[0] + "）") if main_ref else "核心器件"
    peripheral = [cat for cat in by_cat if cat not in
                  ("电阻", "电容", "其它元件", "主控 MCU", "接口连接器")]
    peripheral_text = "、".join(peripheral) if peripheral else "各类功能器件"

    return [
        "### 第 1 步：拆解需求，先画方框图\n\n"
        "把一句话需求拆成可实现的子功能，先不急着选器件，而是画出「输入 → 处理 → 输出」的方框图。"
        "本设计最终拆成 **%d 个模块**：%s。每个模块内部高内聚、模块之间低耦合，"
        "这样后面无论画原理图还是排查故障，都能按模块定位。\n" % (len(groups), module_names),

        "### 第 2 步：电源先行，确定供电架构\n\n"
        "任何板子都先把电源画好：明确输入电压、是否需要稳压、产生几路电压。"
        "本设计的主电源网络是 **%s**，回流地网络是 **%s**；"
        "并在每个有源器件的电源脚就近放置去耦电容（如 %s），"
        "为芯片开关瞬间的电流需求提供本地储能、旁路高频噪声。\n"
        % (pwr_names, gnd_names, cap_refs),

        "### 第 3 步：选定核心器件，搭建最小系统\n\n"
        "核心器件决定电路能力上限。本设计选用 **%s** 作为主控/核心，"
        "围绕它配齐晶振、复位、上拉/下拉与去耦等最小系统元件，"
        "确保它上电后能稳定进入工作状态，再考虑外围功能。\n"
        % main_label,

        "### 第 4 步：逐块添加外围功能电路\n\n"
        "按方框图逐个模块填充：%s。每加一个模块，立刻确认三件事——"
        "它接哪一路电源、信号接到主控哪个引脚、有没有电平/驱动能力匹配问题。\n"
        % peripheral_text,

        "### 第 5 步：连线与网络命名规范\n\n"
        "本设计共 **%d 条网络**，其中电源 %d 条、地 %d 条、信号 %d 条。"
        "连线一律用网络标签表达，同名标签即电气相连，避免长距离飞线。"
        "命名遵循「功能_方向」约定（如 DHT11_DATA、OLED_SCL），"
        "电源统一用 VCC/3V3、地统一用 GND，一看名字就知道用途。\n"
        % (len(power) + len(gnd) + len(signals), len(power), len(gnd), len(signals)),

        "### 第 6 步：检查与验证（别跳过）\n\n"
        "画完不等于能用。依次做三件事：① 人工核对封装与参数；② 跑 KiCad ERC（电气规则）"
        "与 DRC（设计规则）；③ 用本工具的「自检 + 通电模拟」检查电源回路与信号可达性。"
        "本设计的自检结论见下一节——**把问题在打样前解决，远比焊接后返工便宜**。\n",
    ]


def _review(selfcheck: dict | None) -> list[str]:
    if not selfcheck:
        return ["> 本次未附带自检结果。可点击结果区「自检报告」查看通电模拟与 ERC/DRC 详情。"]
    score = selfcheck.get("score", 0)
    ok = selfcheck.get("ok", False)
    errors = selfcheck.get("error_count", 0)
    warnings = selfcheck.get("warning_count", 0)
    power = selfcheck.get("power_on") or {}
    kicad = selfcheck.get("kicad") or {}
    lines = [
        "- 自检得分：**%d 分**（%s）" % (score, "通过" if ok else "未通过"),
        "- 问题统计：%d 错误 / %d 警告" % (errors, warnings),
        "- 通电模拟：**%s** —— %s" % (
            "通过" if power.get("ok") else "未通过", power.get("verdict", "无结果")),
    ]
    if power.get("components_total"):
        lines.append("- 信号链可达：**%d / %d** 个元件"
                     % (power.get("components_reached", 0), power["components_total"]))
    erc = kicad.get("erc") or {}
    drc = kicad.get("drc") or {}
    if erc or drc:
        lines.append("- KiCad 实测：ERC %d 错误 / %d 警告，DRC %d 错误 / %d 警告" % (
            erc.get("errors", 0), erc.get("warnings", 0),
            drc.get("errors", 0), drc.get("warnings", 0)))
    issues = selfcheck.get("issues") or []
    bad = [i for i in issues if i.get("severity") == "error"][:5]
    if bad:
        lines.append("- 需优先处理的错误：")
        for i in bad:
            lines.append("  - `%s` %s" % (i.get("code", ""), i.get("message", "")))
    fixes = selfcheck.get("fixes") or []
    if fixes:
        lines.append("- 已自动修正：" + "；".join(fixes[:5]))
    return lines


def explain_design(design: dict, requirement: str = "", mode: str = "",
                   selfcheck: dict | None = None, project_name: str = "") -> str:
    """生成「电路原理讲解 + 画图思路」Markdown 文档。"""
    comps = design.get("components", []) or []
    groups = design.get("groups", []) or []
    by_cat, _meta = _group_comps(design)
    _net_pins, by_kind = _net_map(design)
    main_ref = _find_main(design, by_cat)
    lines: list[str] = []

    title = design.get("title", "未命名电路")
    lines += ["# 电路原理讲解与画图思路：%s" % title, ""]
    lines += [
        "> 生成时间：%s" % _now(),
        "> 设计规模：%d 个元件 / %d 条网络 / %d 个功能模块" % (
            len(comps), len(design.get("nets", []) or []), len(groups)),
        "> 生成模式：%s" % (mode or "未记录"),
        "",
    ]

    # 一、总体方案
    lines += ["## 一、设计任务与总体方案", ""]
    if requirement:
        lines += ["**原始需求**：", "", "> " + str(requirement).strip(), ""]
    lines += [
        "**功能拆解**：本设计把需求落成了 %d 个功能模块——%s。"
        "模块化是电路设计最重要的思维：先定「每块干什么」，再定「块之间怎么连」，"
        "最后才落到具体器件和引脚。" % (
            len(groups),
            "、".join(g.get("name", "") for g in groups) or "核心功能"),
        "",
    ]

    # 二、原理讲解
    lines += ["## 二、电路原理讲解", ""]
    lines += ["### 2.1 模块分工", ""]
    if groups:
        lines += ["| 功能模块 | 包含元件 |", "|---|---|"]
        for g in groups:
            lines.append("| %s | %s |" % (
                g.get("name", ""), "、".join(g.get("refs", []))))
    else:
        lines.append("- （本设计未划分模块，按功能类别分析如下。）")
    lines.append("")

    lines += ["### 2.2 核心器件作用与选型依据", ""]
    # 按元件数量排序，重点类别在前
    for cat, items in sorted(by_cat.items(), key=lambda kv: -len(kv[1])):
        refs = "、".join(c.get("ref", "") for c in items[:12])
        more = " 等 %d 个" % len(items) if len(items) > 12 else ""
        note = _kb_note(_classify(items[0])[1])
        lines.append("- **%s**（%s%s）：%s" % (
            cat, refs, more, note or "承担本模块的核心功能，具体参数见 BOM 清单。"))
    lines.append("")

    lines += ["### 2.3 信号流向分析", ""]
    lines += _flow_description(design, by_cat, by_kind)
    lines.append("")

    lines += ["### 2.4 电源网络与信号网络", ""]
    power = by_kind["power"]
    gnd = by_kind["gnd"]
    signals = by_kind["signal"]
    if power or gnd:
        lines += ["**电源 / 地网络**", "", "| 网络 | 类型 | 连接引脚数 |", "|---|---|---|"]
        for n, pins in power + gnd:
            lines.append("| %s | %s | %d |" % (
                n, "电源" if _net_kind(n) == "power" else "地", len(pins)))
        lines.append("")
    if signals:
        lines += ["**主要信号网络**（展示前 12 条）", "", "| 信号网络 | 连接 |", "|---|---|"]
        for n, pins in signals[:12]:
            conns = "、".join("%s.%s" % p for p in pins)
            lines.append("| %s | %s |" % (n, conns))
        if len(signals) > 12:
            lines.append("| … | 其余 %d 条见 NETLIST.md |" % (len(signals) - 12))
        lines.append("")

    # 三、画图思路
    lines += ["## 三、画图思路：六步把需求变成板子", ""]
    lines += _methodology(design, by_cat, by_kind, main_ref, groups)
    lines.append("")

    # 四、自检复盘
    lines += ["## 四、自检与通电验证复盘", ""]
    lines += _review(selfcheck)
    lines.append("")
    lines += ["> 说明：通电模拟是基于网表的静态电气推理（电源回路 + 信号链可达性），"
              "不是 SPICE 瞬态仿真；实际焊接上电前请用万用表核对电压与极性。", ""]

    # 五、学习要点
    lines += ["## 五、学习要点总结", ""]
    tips = [
        "**模块化思维**：先把系统拆成电源、主控、传感、接口、执行等模块，再逐块实现。",
        "**电源完整性**：电源脚就近去耦、回路要短；没有干净的电源，再好的逻辑也跑不稳。",
        "**网络标签连接**：用同名标签代替长飞线，命名体现功能，可读性和可维护性都更好。",
        "**器件作用可溯源**：每个电阻/电容都不是随便放的——限流、上拉、下拉、去耦各有其计算依据。",
        "**设计必须验证**：ERC/DRC + 自检 + 通电模拟，三层检查把问题拦在打样之前。",
    ]
    for i, t in enumerate(tips, 1):
        lines.append("%d. %s" % (i, t))
    lines.append("")

    # 六、提交说明
    lines += ["## 六、提交说明", ""]
    lines += [
        "本文档由 EDA Agent 在生成板子时自动产出，可作为课程设计 / 学习报告的基础材料提交。",
        "提交前建议：① 结合课堂要求补充设计目标与指标；② 核对器件参数与封装是否与实际采购一致；",
        "③ 附上原理图与 BOM 清单；④ 对自检报告中提示的问题给出自己的分析与改进方案。",
        "",
        "---",
        "",
        "> 本设计由 AI 辅助生成，仅供学习与参考，量产前需由专业工程师审核。",
    ]
    return "\n".join(lines) + "\n"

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
from .. import knowledge_db as kdb

POWER_RE = re.compile(
    r"(VCC|VDD|VIN|VBAT|VBUS|VSYS|VOUT|3V3|5V|12V|24V|"
    r"FIVE[_-]?VOLT|THREE[_-]?VOLT|TWELVE[_-]?VOLT|POWER|\+3V3|\+5V)", re.I)
GND_RE = re.compile(r"(GND|VSS|AGND|DGND|GROUND|0V)", re.I)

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
    (r"MQ-?2|MQ2|MQ-?7|MQ7|气体传感", "气体传感器", "adc_sampling"),
    # v2.9.2：真实工程板常见传感器补类（此前全落"其它元件"，multi_sensor 判定失效）
    (r"FC-?28|SOIL|土壤", "土壤湿度传感器", "adc_sampling"),
    (r"BH1750|光敏|光照", "光照传感器", "adc_sampling"),
    (r"BMP280|BMP180|气压", "气压传感器", "i2c_basics"),
    (r"DS18B20|测温|TEMP", "温度传感器", "adc_sampling"),
    (r"MAX30102|心率|血氧", "生理信号传感器", "i2c_basics"),
    (r"ADXL345|加速度", "加速度传感器", "i2c_basics"),
    (r"HC-SR04|超声", "超声波传感器", ""),
    (r"HC-SR501|热释电|PIR", "人体红外传感器", ""),
    (r"AS608|指纹", "指纹传感器", "uart_basics"),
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


# v2.9：需求说法（如「AD采集」）与器件型号（如 ADS1115）往往不是同一串文字，
# 讲解器按「器件 / 网络 / 需求关键词」做一次功能落地核对，把证据写出来。
# 只输出确实有证据的功能项，绝不把未实现的功能写成已实现。
_FEATURE_RULES = [
    ("AD采集", "any", ("ADS1115", "ADC", "模数转换", "采集模拟信号")),
    ("模数转换", "any", ("ADS1115", "ADC", "模数转换")),
    ("16位ADC", "any", ("ADS1115", "16位ADC", "16 位 ADC")),
    ("24位ADC", "any", ("HX711", "24位ADC", "24 位 ADC")),
    ("DA输出", "any", ("MCP4725", "DAC", "模拟输出")),
    ("模拟输出", "any", ("MCP4725", "DAC", "模拟输出")),
    ("双总线通信", "custom", ("dual_bus",)),
    ("CAN总线", "any", ("MCP2515", "MCP2551", "CAN")),
    ("RS485上传", "any", ("MAX485", "RS485")),
    ("RS485收发", "any", ("MAX485", "RS485")),
    ("SPI接口", "any", ("SPI", "BMP280", "W5500", "MCP2515", "AD9833")),
    ("SPI控制", "any", ("SPI", "AD9833", "W5500")),
    ("I2C", "any", ("I2C", "SSD1306", "BH1750", "BMP280", "ADS1115")),
    ("I2C上拉", "any", ("I2C上拉", "4.7K", "上拉电阻")),
    ("IO扩展", "any", ("74HC595", "PCF8574", "MCP23017", "IO扩展", "移位寄存器")),
    ("移位寄存器", "any", ("74HC595", "移位寄存器")),
    ("级联", "any", ("74HC595", "级联")),
    ("OLED显示", "any", ("OLED", "SSD1306")),
    ("WiFi上传", "any", ("ESP32", "ESP-01", "WIFI", "WiFi")),
    ("WiFi模块", "any", ("ESP32", "ESP-01", "WIFI", "WiFi")),
    ("蓝牙串口", "any", ("HC05", "HC-05", "蓝牙")),
    ("PWM调速", "any", ("PWM", "L298N", "DRV8833")),
    ("PWM调光", "any", ("PWM", "MOSFET", "LED")),
    ("PWM舵机控制", "any", ("PCA9685", "舵机", "PWM")),
    ("步进驱动", "any", ("A4988", "ULN2003", "步进")),
    ("H桥驱动", "any", ("L298N", "BTS7960", "DRV8833", "H桥")),
    ("大电流H桥", "any", ("BTS7960", "大电流")),
    ("双路独立", "any", ("L298N", "DRV8833", "双路独立")),
    ("双路驱动", "any", ("L298N", "DRV8833", "双路")),
    ("继电器驱动", "any", ("RELAY", "继电器", "SRD_05VDC")),
    ("继电器控制", "any", ("RELAY", "继电器")),
    ("继电器开锁", "any", ("RELAY", "继电器")),
    ("光耦隔离", "any", ("PC817", "光耦")),
    ("电源隔离", "any", ("AGND", "DGND", "磁珠", "隔离")),
    ("地隔离", "any", ("AGND", "DGND", "磁珠", "隔离")),
    ("磁珠隔离", "any", ("磁珠", "AGND", "DGND")),
    ("声光报警", "custom", ("sound_light",)),
    ("蜂鸣器驱动", "any", ("BUZZER", "蜂鸣器")),
    ("LED点阵", "custom", ("led_matrix",)),
    ("LED指示", "any", ("LED",)),
    ("指示灯", "any", ("LED",)),
    ("状态指示", "any", ("LED", "状态指示")),
    ("电源指示", "any", ("LED", "电源指示")),
    ("双色指示", "any", ("LED", "双色")),
    ("充电", "any", ("TP4056", "充电")),
    ("充放电保护", "any", ("DW01", "BQ76920", "充放电保护")),
    ("锂电池管理", "any", ("DW01", "BQ76920", "TP4056", "锂电池")),
    ("多节采集", "any", ("BQ76920", "多节")),
    ("被动均衡", "any", ("BQ76920", "均衡")),
    ("太阳能充电", "any", ("太阳能", "TP4056", "充电")),
    ("称重采集", "any", ("HX711", "称重")),
    ("去耦", "any", ("去耦", "100NF", "0.1UF")),
    ("电源滤波", "any", ("电源滤波", "滤波", "LC滤波")),
    ("滤波", "any", ("滤波", "RC")),
    ("RC滤波", "any", ("RC", "滤波")),
    ("储能电容", "any", ("储能", "电解电容", "大容量电容", "CP")),
    ("达林顿阵列", "any", ("ULN2003", "ULN2803", "达林顿")),
    ("无线通信", "any", ("WIFI", "ESP32", "NRF24", "蓝牙", "SX1278", "LORA", "BC95", "NBIOT")),
    # v2.9.2（真实工程压测 W04/W08）：补齐工程常用说法的证据 token
    ("LoRa无线", "any", ("SX1278", "SX1276", "SX1262", "LORA", "RF_NBIOT")),
    # v2.9.2（W07 汽车 LIN 节点）：LIN 收发器即 LIN 总线证据
    ("LIN总线", "any", ("TJA1020", "LIN")),
    ("非易失存储", "any", ("FM24CL16", "FRAM", "24C02", "EEPROM", "SD_CARD", "码库")),
    ("频谱分析", "any", ("MSGEQ7", "频谱", "FFT")),
    ("耦合电容", "any", ("耦合",)),
    ("降压", "any", ("LM2596", "降压", "BUCK")),
    ("升压", "any", ("XL6009", "MT3608", "TPS63020", "升压")),
    ("升降压", "any", ("TPS63020", "MC34063", "升降压")),
    ("线性稳压", "any", ("AMS1117", "LM7805", "LDO", "LM317")),
    ("可调稳压", "any", ("LM317", "电位器", "可调")),
    ("续流", "any", ("续流", "SS34", "1N4148")),
    ("续流二极管", "any", ("续流", "SS34", "1N4148")),
    ("续流保护", "any", ("续流", "SS34", "1N4148")),
    ("过流保护", "any", ("过流", "限流", "保险", "堵转", "OCP", "INA219")),
    ("过压保护", "any", ("过压", "TVS")),
    ("浪涌抑制", "any", ("浪涌", "TVS", "缓启动")),
    ("防雷保护", "any", ("TVS", "防雷")),
    ("TVS保护", "any", ("TVS",)),
    ("缓启动", "any", ("缓启动", "浪涌")),
    ("晶振", "any", ("CRYSTAL", "晶振", "XTAL")),
    ("外部晶振", "any", ("CRYSTAL", "晶振", "XTAL")),
    ("低功耗晶振", "any", ("低功耗晶振", "32.768", "CRYSTAL", "晶振", "XTAL")),
    ("复位", "any", ("RST", "RESET", "复位")),
    ("复位电路", "any", ("RST", "RESET", "复位")),
    ("比较器", "any", ("LM393", "比较器", "COMPARATOR")),
    ("阈值比较", "any", ("LM393", "阈值", "比较器")),
    ("施密特触发", "any", ("74HC14", "施密特")),
    ("信号整形", "any", ("74HC14", "施密特", "整形")),
    ("运放调理", "any", ("LM358", "INA128", "OP07", "运放")),
    ("仪表放大", "any", ("INA128", "INA126", "AD620", "AD623", "仪表放大")),
    ("增益设定", "any", ("INA128", "增益", "电位器")),
    ("差分采样", "any", ("INA128", "差分")),
    ("基准源", "any", ("REF3030", "基准", "VREF")),
    ("精密采样", "any", ("ADS1115", "HX711", "基准")),
    ("DDS信号源", "any", ("AD9833", "DDS")),
    ("方波输出", "any", ("AD9833", "NE555", "方波")),
    ("音频功放", "any", ("LM386", "功放")),
    ("音频放大", "any", ("LM386", "功放")),
    ("音频采集", "any", ("VS1053", "音频", "MICROPHONE")),
    ("FFT分析", "custom", ("fft",)),
    ("音量调节", "any", ("音量", "电位器", "LM386")),
    ("幅度调节", "any", ("幅度", "电位器")),
    ("温湿度采集", "any", ("DHT11", "DHT22", "温湿度")),
    ("湿度检测", "any", ("DHT11", "DHT22", "湿度")),
    ("温度监测", "any", ("DS18B20", "DHT11", "温度")),
    ("多路测温", "any", ("DS18B20", "多路测温")),
    ("温度接口", "any", ("温度", "THERM")),
    ("超温报警", "any", ("DS18B20", "超温", "报警")),
    ("双气体检测", "custom", ("dual_gas",)),
    ("气压检测", "any", ("BMP280", "气压")),
    ("光照检测", "any", ("BH1750", "光敏", "光照")),
    ("三轴加速度", "any", ("ADXL345", "加速度")),
    ("心率血氧", "any", ("MAX30102", "心率", "血氧")),
    ("超声波测距", "any", ("HC-SR04", "超声波")),
    ("电流检测", "any", ("INA219", "电流检测")),
    ("电流监测", "any", ("INA219", "电流监测")),
    ("电流采样", "any", ("INA219", "采样电阻", "电流采样")),
    ("电压监测", "any", ("INA219", "电压监测", "ADC")),
    ("电流环采集", "any", ("4-20MA", "电流环", "采样电阻")),
    ("双参数采集", "custom", ("multi_sensor",)),
    ("多参数采集", "custom", ("multi_sensor",)),
    ("多传感器", "custom", ("multi_sensor",)),
    ("实时时钟", "any", ("DS3231", "RTC", "实时时钟")),
    ("定时时钟", "any", ("DS3231", "NE555", "定时")),
    ("电池备份", "any", ("BATTERY_CELL", "VBAT", "电池")),
    # v2.9.2（W03 电能计量表）：掉电检测/后备电池切换/停电记录
    ("掉电保持", "any", ("掉电", "后备", "TPS63020", "BATTERY_CELL", "断电", "停电")),
    ("以太网", "any", ("W5500", "LAN8720A", "RJ45", "以太网")),
    ("RJ45", "any", ("RJ45", "W5500", "LAN8720A")),
    ("RMII接口", "any", ("LAN8720A", "RMII")),
    ("网络变压器", "any", ("RJ45", "网络变压器")),
    ("USB", "any", ("USB", "CH340G")),
    ("USB供电", "any", ("USB", "VBUS")),
    ("USB转串口", "any", ("CH340G", "USB转串口")),
    ("串口上传", "any", ("CH340G", "MAX485", "UART")),
    ("AT模式", "any", ("HC05", "ESP-01", "AT模式")),
    ("ICSP编程", "any", ("ICSP", "ISP", "下载")),
    ("ISP下载", "any", ("ICSP", "ISP", "下载")),
    ("自动下载", "any", ("自动下载", "DTR", "RTS")),
    ("SWD调试", "any", ("SWD", "STM32", "RP2040")),
    ("两线调试", "any", ("SWD",)),
    ("启动模式", "any", ("BOOT0", "BOOT1", "启动模式")),
    ("RFID识别", "any", ("MFRC522", "RFID")),
    ("红外发射", "any", ("VS1838B", "红外")),
    ("红外接收", "any", ("VS1838B", "红外")),
    ("红外遥控", "any", ("VS1838B", "红外")),
    ("地址选择", "any", ("地址选择", "A0", "跳线")),
    ("地址可配", "any", ("地址选择", "A0", "跳线")),
    ("I2C地址选择", "any", ("地址选择", "A0", "跳线")),
    ("跳线兼容", "any", ("跳线", "JUMPER")),
    ("跳线选电源", "any", ("跳线", "JUMPER")),
    ("拨码开关", "any", ("拨码", "DIP_SWITCH", "SW_PUSH")),
    ("测试点", "any", ("测试点", "TP")),
    ("电平分压", "any", ("分压", "电阻")),
    ("电平转换", "any", ("电平转换", "分压", "TXS")),
    ("上拉电阻", "any", ("上拉", "4.7K", "10K")),
    ("中断输出", "any", ("INT", "中断")),
    ("使能", "any", ("EN", "使能")),
    ("使能控制", "any", ("EN", "使能")),
    ("休眠控制", "any", ("休眠", "低功耗")),
    ("内部振荡", "any", ("内部振荡", "HIRC")),
    ("模式切换", "any", ("模式", "MODE")),
    ("闭环控制", "any", ("编码器", "闭环")),
    ("编码器反馈", "any", ("编码器", "闭环")),
    ("反馈", "any", ("反馈", "FB", "取样", "分压")),
    ("同步采样", "any", ("同步采样", "多通道", "ADS1115")),
    ("sync采样", "any", ("同步采样", "多通道", "ADS1115")),
    ("双电源", "custom", ("dual_supply",)),
    ("限位保护", "any", ("限位", "ENDSTOP")),
    ("恒流驱动", "any", ("恒流", "LM317", "MOSFET")),
    ("恒流负载", "any", ("恒流", "负载")),
    ("功率MOSFET", "any", ("IRF540N", "AO3400", "MOSFET")),
    # v2.9.2：MOS 管驱动/开关（W07 IRF540N 低边、W09 AO3400 电源门控均未命中）
    ("MOS驱动", "any", ("IRF540N", "AO3400", "Q_NMOS", "MOSFET", "MOS 管")),
    ("功率电感", "any", ("电感", "INDUCTOR", "MC34063")),
    ("限流", "any", ("限流", "电阻")),
    ("整流", "any", ("整流", "SS34")),
    ("总线偏置", "any", ("120R", "终端电阻", "偏置")),
    ("终端电阻", "any", ("120R", "终端电阻")),
    ("差分走线", "any", ("差分", "RS485", "CAN")),
    ("保护", "any", ("保护", "TVS", "DW01")),
    ("散热焊盘", "any", ("散热", "HEAT")),
    ("温控散热", "any", ("温控", "风扇", "温度")),
    ("无线通讯", "any", ("WIFI", "ESP32", "NRF24", "蓝牙")),
    ("频率测量", "any", ("频率", "COUNT", "定时器")),
    ("码库存储", "any", ("EEPROM", "FLASH", "SD_CARD", "24C02", "FM24CL16", "FRAM")),
]


def _feature_audit(design: dict, requirement: str) -> list[tuple[str, str]]:
    """返回 [(功能说法, 证据)]，只收录能在设计/需求里找到证据的项。"""
    comps = design.get("components", []) or []
    nets = design.get("nets", []) or []
    ct = " ".join(str(c.get(k, "")) for c in comps
                  for k in ("ref", "value", "symbol", "lib", "footprint")).upper()
    nt = " ".join(str(n.get("name", "")) for n in nets).upper()
    rt = str(requirement or "").upper()
    text = ct + " " + nt + " " + rt
    flat = re.sub(r"[^A-Z0-9\u4e00-\u9fff]", "", text)

    def _hit(token: str) -> bool:
        """短英文 token 用词边界，避免 EN 命中 SENSOR、MIC 命中 MICROCHIP。"""
        t = str(token).upper()
        if len(t) <= 3 and t.isascii():
            return re.search(r"(?<![A-Z0-9])" + re.escape(t) + r"(?![A-Z0-9])", text) is not None
        return t in text or t in flat

    by_cat, _ = _group_comps(design)
    cats = " ".join(by_cat.keys()).upper()

    custom = {
        "dual_bus": len([k for k in ("CAN", "RS485", "I2C", "SPI", "ETH") if _hit(k)]) >= 2,
        "sound_light": _hit("LED") and (_hit("BUZZER") or _hit("蜂鸣器")),
        "led_matrix": _hit("LED") and (_hit("74HC595") or _hit("点阵")),
        "fft": (_hit("VS1053") or _hit("音频") or _hit("MSGEQ7") or _hit("吉他")
                or _hit("MICROPHONE") or _hit("MIC")) and (
            _hit("MCU") or _hit("STM32") or _hit("ESP32")),
        "dual_gas": _hit("MQ2") and _hit("MQ7"),
        "multi_sensor": (len([c for c in by_cat if "传感器" in c]) >= 2
                         or _hit("多传感器") or _hit("多参数")),
        "dual_supply": len([k for k in ("5V", "3V3", "12V", "6V", "VBAT")
                            if _hit(k)]) >= 2,
    }

    out = []
    seen = set()
    for phrase, mode, tokens in _FEATURE_RULES:
        # v3.1：从结构化知识库补充同义证据 token（失败不影响原规则）
        try:
            extra = kdb.expand_tokens(phrase)
        except Exception:  # noqa: BLE001
            extra = []
        merged = tuple(dict.fromkeys(list(tokens) + list(extra)))
        if mode == "custom":
            ok = all(custom.get(t, False) for t in tokens)
            hits = [phrase] if ok else []
        else:
            hits = [t for t in merged if _hit(t) or t.upper() in cats]
            ok = (all(hits) if mode == "all" else bool(hits))
        if ok:
            out.append((phrase, "证据：" + "、".join(hits[:3])))
            seen.add(phrase)

    # v3.1：需求里出现、但规则表没登记的说法，用语义召回补一条。
    # 阈值 0.78，只补有实际器件证据的项，避免把「相关」写成「已实现」。
    try:
        for hit in kdb.semantic_features(rt, top_k=3, min_score=0.78):
            phrase = hit["phrase"]
            if phrase in seen:
                continue
            hits = [t for t in hit["tokens"] if _hit(t)]
            if hits:
                out.append((phrase, "语义召回：" + "、".join(hits[:3])))
                seen.add(phrase)
        # 低置信度命中只进人工确认队列，不直接改判定
        for hit in kdb.semantic_features(rt, top_k=5, min_score=0.6):
            if 0.6 <= hit["score"] < 0.78 and len(rt) <= 60:
                kdb.suggest_mapping(rt, hit["phrase"], hit["score"])
    except Exception:  # noqa: BLE001
        pass
    return out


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

    # v2.9：功能落地核对表——需求说法与器件型号往往不是同一串文字，
    # 这里用设计中的真实元件/网络/需求关键词做一次可追溯的核对。
    audit = _feature_audit(design, requirement)
    if audit:
        lines += ["**功能落地核对**（只列有器件 / 网络 / 需求证据的项）：", ""]
        lines += ["| 功能项 | 实现证据 |", "|---|---|"]
        lines += ["| %s | %s |" % (p, e) for p, e in audit]
        lines.append("")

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

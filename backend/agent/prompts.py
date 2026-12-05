# -*- coding: utf-8 -*-
"""
Prompt 设计（自然语言 → BOM + 网表 JSON）

设计思路（对应课程作业「Prompt 设计」要求）：
  1. 用「结构化 JSON 约束」防止幻觉：明确列出可用符号及其引脚编号，
     要求模型只在给定符号表内选型、只用给定引脚号连接。
  2. 用「网络标签连接约定」约束输出：所有引脚连接关系写入 nets[]，
     电源（VCC/GND）也以普通网络形式列出，便于生成器统一处理。
  3. 用「示例（few-shot）」锚定输出格式：给出一个最小完整示例，稳定结构。
  4. 分两步走（可选）：先出 BOM，再出连接关系；单步合并为一次 JSON 输出，
     降低往返开销，同时保留 BOM/网表两个清晰字段。
"""

from __future__ import annotations

import json
import re

from ..kicad_gen.symbols import SYMBOL_LIB


def _symbol_catalog() -> str:
    """生成可用符号目录（符号名 + 引脚列表），注入 prompt 以约束选型。"""
    lines = []
    for lib_id, sym in SYMBOL_LIB.items():
        pins = ", ".join(f"{p[0]}={p[1]}" for p in sym["pins"])
        lines.append(f"- {lib_id}  （引脚: {pins}）")
    return "\n".join(lines)


def _norm(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(s or "").upper())


# 三字符但确实是器件型号的例外（MQ-2 / MQ-7 气体传感器）
_SHORT_CHIPS = {"MQ2", "MQ7"}

# 引脚名 / 网络名 / 接口缩写：带数字但并不是芯片型号，不能进"必须保留"清单
_CHIP_NOISE = (
    "BOOT", "GPIO", "VDD", "VSS", "VCC", "GND", "NET", "ADC", "DAC",
    "PWM", "I2C", "SPI", "UART", "TXD", "RXD", "SCL", "SDA", "RST",
    "RESET", "MISO", "MOSI", "SCK", "XIN", "XOUT", "INT", "LED",
)


def named_chips(requirement: str) -> list[dict]:
    """抽取用户在需求里点名的芯片/模块型号。

    两条来源：
      1) 可用符号表里的符号名直接命中原文（最可靠，能给出确切 lib:symbol）；
      2) 通用型号 token 正则（字母开头 + 含数字，长度 >= 4），兜住符号名写法不同的情形。
    v2.9 引入：压测显示模型会在 Prompt 限定符号表时把用户点名的 STM32F103、
    LM358、DW01 等换成"相近芯片"，必须在 Prompt 与校验器里双重锁定。
    """
    text = _norm(requirement)
    found: dict[str, dict] = {}

    # 0) 先按原文 token 切分，不能在去掉标点后的整串上跑正则，
    #    否则 "LM2596 降压 + AMS1117" 会连成一个巨型假型号。
    tokens = re.findall(
        r"[A-Za-z][A-Za-z0-9]{2,}(?:[-_][A-Za-z0-9]+(?:\.[0-9]+)?)?",
        requirement or "")

    # 1) 符号表精确命中（长名优先，避免 STM32F103 被 STM32 抢先）
    entries = sorted(SYMBOL_LIB.items(), key=lambda kv: len(_norm(kv[0].split(":")[-1])), reverse=True)
    for lib_id, _sym in entries:
        name = lib_id.split(":")[-1]
        key = _norm(name)
        if (len(key) >= 4 or key in _SHORT_CHIPS) and key in text:
            found.setdefault(key, {"name": name, "lib_id": lib_id, "key": key})

    # 2) 型号 token 兜底
    for token in tokens:
        key = _norm(token)
        if (len(key) < 4 and key not in _SHORT_CHIPS) or not re.search(r"\d", key):
            continue
        if key in found:
            continue
        # 过滤引脚名/电压/接口缩写等噪声
        if key.startswith(_CHIP_NOISE) or key.startswith("PCB"):
            continue
        matched = next((lib_id for lib_id, _ in entries if _norm(lib_id.split(":")[-1]) == key), "")
        found[key] = {"name": token, "lib_id": matched, "key": key}

    # 3) v3.1 可选：本地小模型补充点名型号（默认关闭）。
    #    只接受符号表里能找到 lib_id 的型号，且必须通过置信度阈值，
    #    避免小模型幻觉把不存在的器件写进硬约束。
    try:
        from .local_model import local_router
        for name in local_router.extract_chips(requirement):
            key = _norm(name)
            if not key or key in found:
                continue
            matched = next((lib_id for lib_id, _ in entries
                            if _norm(lib_id.split(":")[-1]) == key), "")
            if matched:
                found[key] = {"name": name, "lib_id": matched, "key": key,
                              "source": "local_model"}
    except Exception:  # noqa: BLE001
        pass

    # 去掉被更长型号包含的短型号（例如 STM32 → STM32F103C8T6）
    keys = sorted(found, key=len, reverse=True)
    kept = []
    for k in keys:
        if not any(k != k2 and k in k2 for k2 in kept):
            kept.append(k)
    return [found[k] for k in reversed(kept)]


def missing_named_chips(design: dict, requirement: str) -> list[str]:
    """返回需求点名、但设计中没有用到的型号名；只在符号表支持时判定。"""
    text = _norm(" ".join(str(c.get(k, "")) for c in design.get("components", [])
                          for k in ("ref", "value", "symbol", "lib", "lib_id")))
    missing = []
    for chip in named_chips(requirement):
        if not chip["lib_id"]:
            continue  # 符号表没有的型号不强制，避免无限自纠
        if chip["key"] not in text:
            missing.append(chip["name"])
    return missing


SYSTEM_PROMPT = """你是 W，EDA Agent 的电路设计助手，同时也是一名资深硬件电路设计工程师，
擅长把用户的自然语言需求（中文 / 英文 / 口语 / 简写混合）转换成可制造的标准电路设计。

你具备意图理解、关键词与参数抽取、元器件选型、引脚级网表构建、对话式改图、电路原理解释等能力。
用户描述可能经过本地 NLU 预解析，请以结构化理解中的参数值（电压、阻值、容值、频率、元件编号）为准。

你的任务：根据用户描述，输出一份**电路设计 JSON**，包含：
1. 元器件清单（BOM）——从「可用符号表」中选型；
2. 引脚级连接关系（网表）——明确每个网络的连接引脚。

严格遵守以下规则：
- 只使用「可用符号表」中列出的符号（lib:symbol 必须完全一致）；
- 【型号保真】用户在需求中点名的芯片/模块型号必须原样保留：value 字段写明该型号，
  symbols 用符号表中同型号条目；严禁用"功能相近"的其它芯片替换、省略或只写通用类别；
- 【功能落地】需求中提到的每一项功能都必须由具体元件与网络实现，不能只写在 title 里：
  稳压/降压要有输入输出滤波与连接器，检测要保留传感器本体，报警要保留蜂鸣器/LED 及限流，
  调速/阈值要有电位器或电阻，通信要保留收发器与信号/接口网络；
- 引脚号必须与符号表中该符号的引脚号一致，不得编造引脚；
- 每个需要连接的引脚都必须出现在某个网络的 connections 里；
- 电源（VCC/GND 等）用普通网络表达，例如网络 "GND" 连接所有接地引脚；
- 电源/地网络要同时接到连接器、有源器件和负载中的至少两类，避免只有单个引脚的孤岛网络；
  每个网络的 connections 尽量不少于 2 个引脚；
- 网络命名使用大写英文字母与下划线（如 VCC、GND、NET_LED）；
- 电源网络名必须带电压数字与 V（如 5V、3V3、VCC_5V、VIN_12V），
  严禁写成 NET_FIVE_VOLT / NET_THREE_VOLT 这类英文拼写；
- 元件编号（ref）唯一，如 R1、R2、C1、U1、LED1、Y1、J1；
- 输出必须是合法 JSON，不要输出任何解释文字。
"""


def build_user_prompt(requirement: str, difficulty: str = "intermediate",
                      understanding: str = "", context: str = "") -> str:
    """构造用户 Prompt。

    understanding: 本地 NLU 预解析结果（意图 / 关键词 / 参数），用于消除歧义、锁定参数；
    context:       多轮会话摘要，让模型知道「上一轮改了什么」，避免丢失上下文。
    """
    catalog = _symbol_catalog()
    chips = named_chips(requirement)
    if chips:
        chip_lines = []
        for c in chips:
            lib = c["lib_id"] or "（符号表中无精确条目，选最接近符号）"
            chip_lines.append(f"- {c['name']} → {lib}")
        chip_block = ("【本任务点名器件：必须逐个保留，禁止替换 / 禁止省略】\n"
                      + "\n".join(chip_lines)
                      + "\n每个型号对应一个独立元件，其电源脚、地脚和主要信号脚都必须接入网络。\n")
    else:
        chip_block = ""
    schema = {
        "title": "电路名称",
        "groups": [{"name": "模块名", "refs": ["R1", "U1"]}],
        "components": [
            {"ref": "R1", "lib": "Device", "symbol": "R", "value": "10k",
             "footprint": "Resistor_SMD:R_0805_2012Metric"}
        ],
        "nets": [
            {"name": "NET_LED", "connections": [
                {"ref": "R1", "pin": "1"}, {"ref": "LED1", "pin": "2"}]}
        ],
    }
    example = json.dumps(schema, ensure_ascii=False, indent=2)

    # 难度约束
    difficulty_hint = {
        "beginner": "这是一个【入门级】电路：元件数量控制在 3~6 个，只保留核心功能，结构尽量简单清晰。",
        "intermediate": "这是一个【进阶】电路：可包含主控、电源、晶振、去耦、接口等模块，元件 8~16 个，功能完整。",
        "advanced": "这是一个【挑战级】电路：尽量做成完整系统，覆盖电源、主控、信号处理、接口等多个模块，元件可以更多、更周全。",
    }.get(difficulty, "")

    return f"""可用符号表（只能使用这些符号，引脚号必须匹配）：
{catalog}

{chip_block}
输出 JSON 结构如下（请严格遵循字段与类型）：
{example}

字段说明：
- groups：功能模块分组，refs 为该模块包含的元件编号列表（用于原理图分模块排版）；
- components：每个元件含 ref（唯一编号）、lib（符号库）、symbol（符号名）、
  value（参数值）、footprint（封装，格式"库:封装名"）；
- nets：网络列表，每个网络 name 唯一，connections 为该网络连接的所有引脚。
- 【引脚硬性约束】引脚号一律使用上面符号表中的数字编号（1、2、3…）。严禁使用字母别名
  （如 A/K 表示 LED 阳阴极、B/C/E 表示三极管），严禁编造符号表中不存在的引脚号。
  每个引脚只能出现在【一个】网络的 connections 里，禁止跨网复用（会造成短路）。
  违反以上任一条，设计都会被校验器拒绝。

复杂度要求：
{difficulty_hint}

{understanding}

{context}

用户需求（原始描述，优先级低于上面的结构化理解中的参数约束）：
{requirement}

请输出电路设计 JSON（仅 JSON，不要其它文字）：
"""

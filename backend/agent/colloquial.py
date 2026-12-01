# -*- coding: utf-8 -*-
"""
口语化需求推理层（Colloquial Intent Reasoner）
============================================

解决"用户不用专业术语说话，助手也能听懂要什么板子"的问题。

用户说的是生活场景，不是元器件清单：
  · "晚上起夜怕黑"      → 人体感应夜灯（PIR + LED + 5V）
  · "手机随手充电"      → USB 充电 / 无线充电底座
  · "花盆老忘浇水"      → 土壤湿度采集 + 提醒
  · "家里没人灯还亮着"  → 人体感应开关 / 光控灯

本模块把「生活语言」翻译成「电路需求」：功能、器件、供电、接口、推断说明。
输出可直接喂给 NLU 的 keywords/entities 与 RequirementProfile，让跨轮档案
在用户从未说过专业词的情况下也能累积出完整需求并主动出图。

设计原则：纯标准库、离线可用、规则可解释（每条命中都给出"我为什么这么推断"）。
"""

from __future__ import annotations

import re

# 场景规则：(场景 id, 触发词 tuple, 推断结果 dict)
# 结果字段：
#   function 功能词 / components 建议器件 / interface 接口 / voltage 建议供电
#   why 一句推断说明 / confidence 0~1 / template 建议模板 id（可选）
SCENES = [
    {
        "id": "night_light",
        "triggers": ("起夜", "怕黑", "夜里", "晚上看不见", "床头灯", "夜灯",
                     "走廊灯", "地脚灯", "半夜开灯", "摸黑"),
        "function": "人体感应夜灯",
        "components": ["人体感应传感器", "LED", "限流电阻"],
        "interface": "",
        "voltage": "5V",
        "template": "ldr_light_switch",
        "why": "夜里需要自动亮起的照明 → 人体感应 + LED 的自动夜灯",
        "confidence": 0.9,
    },
    {
        "id": "auto_light",
        "triggers": ("没人灯还亮", "忘关灯", "人走灯灭", "来人亮灯", "自动开关灯",
                     "感应开关", "楼道灯", "车库灯"),
        "function": "人体感应开关",
        "components": ["人体感应传感器", "继电器", "LED"],
        "interface": "",
        "voltage": "220V 转 5V",
        "template": "relay_driver",
        "why": "想让人来灯亮、人走灯灭 → 人体感应 + 继电器驱动",
        "confidence": 0.85,
    },
    {
        "id": "plant_water",
        "triggers": ("忘浇水", "浇水提醒", "花盆", "土壤湿度", "植物缺水", "花草", "养花"),
        "function": "土壤湿度监测提醒",
        "components": ["湿度传感器", "比较器", "蜂鸣器", "LED"],
        "interface": "",
        "voltage": "3.3V",
        "template": "dht11_sensor",
        "why": "植物缺水需要提醒 → 湿度采集 + 阈值比较 + 声光提示",
        "confidence": 0.85,
    },
    {
        "id": "phone_charge",
        "triggers": ("手机没电", "随手充电", "充电底座", " desk 充电", "桌上充电", "充不满"),
        "function": "USB 充电底座",
        "components": ["USB 接口", "充电管理芯片", "LED"],
        "interface": "USB",
        "voltage": "5V",
        "template": "tp4056_charger",
        "why": "想随时给手机补电 → USB 输入 + 充电管理 + 状态指示",
        "confidence": 0.8,
    },
    {
        "id": "temp_alarm",
        "triggers": ("太热了", "温度高报警", "过热提醒", "发烧报警", "温度计",
                     "室温监测", "测温", "冷热"),
        "function": "温度监测报警",
        "components": ["温度传感器", "比较器", "蜂鸣器", "LED"],
        "interface": "",
        "voltage": "5V",
        "template": "ds18b20_sensor",
        "why": "温度超过阈值要提醒 → 温度采集 + 比较器 + 声光报警",
        "confidence": 0.8,
    },
    {
        "id": "smoke_alarm",
        "triggers": ("煤气", "烟雾报警", "着火提醒", "漏气", "火灾", "烟味", "厨房安全"),
        "function": "烟雾气体报警",
        "components": ["MQ-2 气体传感器", "比较器", "蜂鸣器", "LED"],
        "interface": "",
        "voltage": "5V",
        "template": "mq2_gas_alarm",
        "why": "燃气/烟雾泄漏要报警 → MQ-2 + 阈值比较 + 蜂鸣器",
        "confidence": 0.9,
    },
    {
        "id": "auto_water",
        "triggers": ("自动浇水", "水泵控制", "抽水", "鱼缸换水", "水位自动"),
        "function": "水位自动灌溉",
        "components": ["水位传感器", "三极管", "继电器", "水泵接口"],
        "interface": "",
        "voltage": "5V/12V",
        "template": "",
        "why": "要自动控制水泵 → 水位检测 + 三极管/继电器驱动",
        "confidence": 0.8,
    },
    {
        "id": "blink_fun",
        "triggers": ("闪一闪", "一闪一闪", "跑马灯", "流水", "彩灯", "灯带", "氛围灯"),
        "function": "流水灯/闪烁灯",
        "components": ["LED", "限流电阻", "定时器"],
        "interface": "",
        "voltage": "5V",
        "template": "led_blink",
        "why": "想让灯依次亮灭 → 定时器/计数器 + LED 限流",
        "confidence": 0.85,
    },
    {
        "id": "battery_power",
        "triggers": ("断电不停", "停电也能用", "便携供电", "户外用电", "移动电源", "电池供电"),
        "function": "锂电池供电备份",
        "components": ["锂电池", "充电管理芯片", "LDO 稳压器"],
        "interface": "",
        "voltage": "3.7V 转 3.3V/5V",
        "template": "tp4056_charger",
        "why": "需要断电继续工作 → 锂电 + 充电管理 + 稳压输出",
        "confidence": 0.8,
    },
    {
        "id": "remote_control",
        "triggers": ("远程控制", "手机控制", "wifi 控制", "蓝牙控制", "远程开关", "联网控制"),
        "function": "无线遥控开关",
        "components": ["无线模块", "单片机", "继电器"],
        "interface": "UART",
        "voltage": "3.3V",
        "template": "",
        "why": "想远程操控设备 → 无线通信模块 + 主控 + 继电器",
        "confidence": 0.75,
    },
    {
        "id": "display_info",
        "triggers": ("显示数值", "看数据", "屏幕上显示", "小屏幕", "显示屏", " OLED"),
        "function": "数据显示",
        "components": ["OLED 显示屏", "单片机"],
        "interface": "I2C",
        "voltage": "3.3V",
        "template": "",
        "why": "想把数据看得见 → OLED 显示 + I2C 接口",
        "confidence": 0.7,
    },
    {
        "id": "button_control",
        "triggers": ("按键控制", "按一下", "按钮开关", "手动切换", "一键", "开关控制"),
        "function": "按键控制",
        "components": ["按键", "上拉电阻", "LED"],
        "interface": "",
        "voltage": "5V",
        "template": "led_blink",
        "why": "想手动控制 → 按键 + 上拉 + 被控负载",
        "confidence": 0.7,
    },
]

# 生活化「想要/需要/做个」的表达 → 视为设计意图的信号（即便没有专业词）
_WANT_PATTERNS = (
    r"想(要|做|搞|弄|有|让)", r"需要(一个|个|搞|做|能)", r"帮我(做|搞|弄|画|设计)",
    r"能不能(做|搞|弄)", r"有没有办法", r"做个", r"弄个", r"搞个", r"我希望", r"我打算",
)


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def infer(text: str) -> list[dict]:
    """从生活化描述推断电路需求。返回命中的场景列表（可多个，按置信度降序）。"""
    norm = _norm(text)
    if not norm:
        return []
    hits = []
    for scene in SCENES:
        matched = [w for w in scene["triggers"] if _norm(w) in norm]
        if matched:
            hits.append({**scene, "matched": matched})
    hits.sort(key=lambda x: -x["confidence"])
    return hits


def wants_design(text: str) -> bool:
    """判断话语里是否含有「想要某个东西」的意图（即便没有专业词）。"""
    norm = _norm(text)
    return any(re.search(p, norm) for p in _WANT_PATTERNS)


def to_keywords(text: str) -> list[dict]:
    """把推断出的场景转成 NLU 兼容的关键词列表（供 profile.absorb 累积）。"""
    out = []
    for scene in infer(text):
        out.append({"term": scene["function"], "category": "功能", "weight": 6,
                    "source": "colloquial", "why": scene["why"]})
        for comp in scene["components"]:
            out.append({"term": comp, "category": "元件", "weight": 4,
                        "source": "colloquial", "why": scene["why"]})
        if scene["interface"]:
            out.append({"term": scene["interface"], "category": "接口", "weight": 3,
                        "source": "colloquial", "why": scene["why"]})
    return out


def to_entities(text: str) -> dict:
    """把推断出的供电转成 NLU 兼容的 entities 片段。"""
    volts = []
    for scene in infer(text):
        v = scene["voltage"]
        # 只取能直接用于 nlu 电压抽取的值；"220V 转 5V" 这类保留原文由 LLM 处理
        if v and v not in volts:
            volts.append(v)
    return {"voltage": volts}


def summary(text: str) -> str:
    """生成一句「我从你的话里推断出…」的解释，供前端需求理解卡显示。"""
    hits = infer(text)
    if not hits:
        return ""
    top = hits[0]
    extra = "；另外还提到 " + "、".join(h["function"] for h in hits[1:]) if len(hits) > 1 else ""
    return "你说的是「%s」→ 我推断你需要：**%s**（%s）%s" % (
        top["matched"][0], top["function"], top["why"], extra)


def to_requirement(text: str) -> str:
    """把口语需求扩写成一段可喂给生成器的专业需求描述。"""
    hits = infer(text)
    if not hits:
        return text
    parts = []
    for scene in hits[:2]:
        seg = "设计一个%s，使用 %s" % (scene["function"], "、".join(scene["components"]))
        if scene["voltage"]:
            seg += "，采用 %s 供电" % scene["voltage"]
        if scene["interface"]:
            seg += "，通过 %s 接口" % scene["interface"]
        parts.append(seg)
    return "；".join(parts) + "。原始描述：" + text

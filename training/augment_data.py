# -*- coding: utf-8 -*-
"""v3.7 样本增强：意图 9 类补齐 + 功能样本补到 500+，统一功能词表。

做法（程序化标注，gold 由构造确定，比二次蒸馏干净）：
  1. 原始真实样本全量保留，仅把 classify_features 的 gold 过一遍词表归一；
  2. 意图合成：9 类（generate/revise/status/help/knowledge/export/reset/
     template/library），每类补到 train ≥ 70 条；句式模板池参数化填充，
     **train 与 eval 用两套互不重叠的句式池**，防止模板泄漏导致虚高；
  3. 功能合成：从统一词表的「功能→片段」池抽取 3~6 个规范功能词，
     按主题域分组采样串成需求文本，gold 即抽取的功能词（文中出现顺序）。

用法：
    python training/augment_data.py \
        --src training/data/distill_train.jsonl \
        --eval-src training/data/distill_eval.jsonl \
        --seed 37
输出（就地更新，原文件备份为 *.v34.bak）：
    training/data/distill_train.jsonl / distill_eval.jsonl / stats.json
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import random
import re
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from backend.features import load_vocab, canon_feature  # noqa: E402

INTENT_LABELS = ["generate", "revise", "status", "help", "knowledge",
                 "export", "reset", "template", "library"]

SYSTEM = {
    "extract_chips": "你是电路需求解析器。只输出 JSON：{\"chips\":[\"型号\", ...]}，不要解释，不要编造需求中未出现的型号。",
    "classify_features": "你是电路功能解析器。只输出 JSON：{\"features\":[\"功能\", ...]}，功能用简短中文名词，不要解释。",
    "classify_intent": "你是对话意图分类器。只输出 JSON：{\"intent\":\"generate|revise|status|help|knowledge|export|reset|template|library\"}，不要解释。",
}

# ---------------------------------------------------------------- 参数池
CHIPS = ["LM2596", "AMS1117-3.3", "TP4056", "STM32F103C8T6", "NE555",
         "LM358", "ESP32-WROOM-32", "XL4015", "MP1584EN", "CH340G",
         "ATmega328P", "LM7805", "MC34063", "LM317", "DS18B20", "HC-05"]
VOLTS = ["3.3", "5", "9", "12", "24"]
COMPS = ["R3", "R7", "C5", "C12", "L1", "D2", "Q1", "U2", "FB1", "R10"]
VALS = ["10k", "4.7k", "100k", "1k", "100uF", "22uH", "SS34", "1N5819"]
FILENAMES = ["psu_v2", "sensor_board", "mcu_min_sys", "motor_driver", "led_dimmer"]

# ------------------------------------------------- 意图句式池（train / eval 隔离）
_INTENT_TRAIN: dict[str, list[str]] = {
    "generate": [
        "设计一个{volt}V 转{volt2}V 的稳压电源板，输出电流 1A 以上。",
        "帮我画一个用{chip}的锂电池充电板的原理图。",
        "我要做一个{dom}板子，芯片用{chip}。",
        "用{chip}搭一个最小系统，带串口下载电路。",
        "新建一个{dom}的设计，电源部分用{chip}。",
        "帮忙设计一个{volt}V 输入的 LED 恒流驱动电路。",
        "画一张{dom}的原理图，要求两路输出。",
        "做一个带{chip}的温湿度采集卡。",
        "帮我用{chip}设计一个升压模块，{volt}V 升到{volt2}V。",
        "我想做{dom}，主控选{chip}，帮我出原理图。",
        "设计一块{dom}，供电{volt}V，需要原理图和讲解。",
        "用{chip}做一个信号发生器，输出 1kHz 方波。",
    ],
    "revise": [
        "把{comp}的阻值改成{val}。",
        "{comp}换成{chip2}试试。",
        "输出电压改成{volt}V。",
        "给设计加一个过流保护。",
        "把刚才那个电路里的{comp}删掉。",
        "电源部分重新画一下，改用{chip}。",
        "{comp}的封装换成 0805。",
        "把充电电流调小一点，改成 500mA。",
        "反馈分压电阻重新算一下，目标{volt}V。",
        "把这个设计里的电解电容容量加大。",
        "主控换成{chip2}，引脚分配跟着调整。",
        "刚才的图里{comp}好像接反了，帮我改。",
    ],
    "status": [
        "现在生成到哪一步了？",
        "查一下任务状态。",
        "设计好了没？",
        "进度怎么样了？",
        "那个任务还在跑吗？",
        "看看当前任务进行到哪一步。",
        "刚提交的设计完成了吗？",
        "任务队列里还有几个？",
        "帮我看看状态。",
        "上次那个生成任务什么进度？",
        "跑到哪个阶段了？",
        "还没出结果吗？查一下进度。",
        "任务{file}现在到哪一步了？",
        "查一下{file}的设计状态。",
        "{dom}那个任务好了没？",
        "{dom}的设计跑到哪了？",
        "第{v}批任务完成了吗？",
        "{file}还在生成吗？看看进度。",
    ],
    "help": [
        "你能做什么？",
        "怎么导出报告？",
        "有哪些模板可以用？",
        "支持哪些芯片？",
        "怎么用这个系统？",
        "说明一下你的功能。",
        "这个工具能帮我干什么？",
        "报告能导出什么格式？",
        "怎么开始一个新设计？",
        "指令列表发我看看。",
        "我不太会用，教一下。",
        "能讲讲工作流程吗？",
        "{dom}的设计要怎么开始？",
        "导出{file}的报告怎么操作？",
        "用{chip}做设计有什么要求？",
        "{dom}的原理图能画吗？告诉我步骤。",
        "怎么把{file}导出成 PDF？",
        "{chip}的资料你这里有吗？怎么查？",
    ],
    "knowledge": [
        "电容的耐压怎么选？",
        "{chip}的供电范围是多少？",
        "什么是续流二极管？",
        "0805 封装尺寸多大？",
        "上拉电阻一般取多大合适？",
        "LDO 和开关电源有什么区别？",
        "磁珠和电感有什么不同？",
        "{chip}的最大输出电流是多少？",
        "自恢复保险丝怎么选型？",
        "PCB 布局时晶振要注意什么？",
        "三极管和 MOS 管做开关怎么选？",
        "运放单电源和双电源供电的区别？",
        "{chip}的工作电压范围是多少？",
        "{chip}典型的应用电路长什么样？",
        "电感量选大了会怎么样？",
    ],
    "export": [
        "导出这份设计的报告。",
        "生成 PDF 报告。",
        "把原理图导出成 PNG。",
        "导出 BOM 表。",
        "把当前设计导出，我要交作业。",
        "输出报告文件，格式用 PDF。",
        "原理图截一张图给我。",
        "导出讲解文档。",
        "把这份设计打包导出。",
        "生成带讲解的报告。",
        "导出 netlist。",
        "报告里加上芯片清单再导出。",
        "把{file}导出成报告。",
        "生成{dom}的 PDF 讲解。",
        "{file}这个设计导出 BOM。",
        "帮我导出{dom}的原理图图片。",
        "把{dom}的设计报告打出来。",
        "{file}导出，我要交作业。",
    ],
    "reset": [
        "清空会话。",
        "重新开始。",
        "reset",
        "清除上下文，从头再来。",
        "把之前的对话都忘掉。",
        "重置一下。",
        "清掉历史记录。",
        "我们重新开始一个新任务。",
        "上下文太乱了，清空。",
        "恢复初始状态。",
        "把会话重置。",
        "清空当前对话重新来。",
        "把{file}的会话上下文清空。",
        "{dom}这个任务不要了，重置。",
        "刚才的设计作废，清空重来。",
        "清空会话，{dom}重新设计。",
    ],
    "template": [
        "有没有单片机最小系统模板？",
        "用开关电源模板。",
        "列出所有模板。",
        "模板库里有哪些？",
        "加载 555 闪烁灯模板。",
        "直接套用稳压电源模板。",
        "模板中心打开看看。",
        "有没有 STM32 的模板？",
        "用模板快速建一个充电板。",
        "看看内置模板列表。",
        "调出 LED 呼吸灯模板。",
        "有没有现成的模板可用？",
        "有没有{dom}相关的模板？",
        "加载{chip}最小系统模板。",
        "用{dom}模板快速开始。",
        "{chip}有没有官方模板？",
        "模板里带{dom}的有哪些？",
        "帮我套一个{dom}的模板。",
    ],
    "library": [
        "我的符号库里有哪些元件？",
        "加载{chip}的符号。",
        "库里有{chip}吗？",
        "把这个芯片加进元件库。",
        "打开元件库管理。",
        "元件库怎么搜索？",
        "给库里加一个新封装。",
        "看看符号库列表。",
        "{chip}在库里能找到吗？",
        "库里缺一个继电器符号。",
        "元件库导入 KiCad 格式行吗？",
        "帮我查一下库里{chip}的封装。",
    ],
}

_INTENT_EVAL: dict[str, list[str]] = {
    "generate": [
        "帮我做一个{volt}V 供电的蜂鸣器报警电路。",
        "用{chip}设计一个恒温控制板。",
        "画个{dom}的图，主芯片{chip}。",
        "来一个 USB 转 串口下载器的设计。",
    ],
    "revise": [
        "把{comp}改成{val}。",
        "输出电容换两个 470uF 并联。",
        "这版把蓝牙去掉。",
        "指示灯改成双色 LED。",
    ],
    "status": [
        "进度如何？",
        "任务跑到哪了？",
        "查一下刚才的设计状态。",
        "好了吗？我等着呢。",
    ],
    "help": [
        " help",
        "你会哪些操作？",
        "支持的导出格式说一下。",
        "新手怎么上手？",
    ],
    "knowledge": [
        "TVS 管怎么选？",
        "铺铜有什么作用？",
        "{chip}的工作温度范围？",
        "为什么续流二极管要用肖特基？",
    ],
    "export": [
        "导出一下。",
        "给我一份 PDF。",
        "BOM 导出来。",
        "把讲解导成 Word。",
    ],
    "reset": [
        "清一下屏。",
        "新开会话。",
        "把上下文清掉。",
        "从头开始。",
    ],
    "template": [
        "有充电板模板吗？",
        "列一下模板。",
        "套用最小系统模板。",
        "模板区都有啥？",
    ],
    "library": [
        "搜一下库里的{chip}。",
        "符号库打开。",
        "库里有没有 MOS 管符号？",
        "加个按钮的封装进库。",
    ],
}

_INTENT_SPEC = {
    "generate": ["chip", "chip2", "volt", "volt2", "dom"],
    "revise": ["comp", "val", "chip", "chip2", "volt"],
    "knowledge": ["chip"],
    "library": ["chip"],
}
DOMS = ["稳压电源", "数据采集", "电机驱动", "温湿度记录仪", "心率监测",
        "超声波测距", "LED 调光", "继电器控制", "时钟显示", "气体报警"]

# ------------------------------------------------- 功能片段池（canonical → 片段）
# 每个规范功能词 2 个片段，主题域分组：pwr/sig/com/sen/ctl/dig
FEATURE_PHRASES: dict[str, dict] = {
    # --- 电源 ---
    "线性稳压": {"dom": "pwr", "p": ["用 AMS1117-{v} 做{v}V 线性稳压", "主稳压用 LM7805 线性稳压"]},
    "降压": {"dom": "pwr", "p": ["用 LM2596 把 {v}V 降到 {v2}V", "先经 MP1584 降压到 {v}V"]},
    "升压": {"dom": "pwr", "p": ["用 MT3608 从 {v}V 升压到 {v2}V", "经 XL4015 升压输出 {v2}V"]},
    "升降压": {"dom": "pwr", "p": ["用 MC34063 做升降压，适应 {v}~{v2}V 输入", "主电源用升降压拓扑稳住 {v2}V"]},
    "整流": {"dom": "pwr", "p": ["市电经整流桥整流", "输入用 KBP307 整流"]},
    "滤波": {"dom": "pwr", "p": ["输入输出都配电解加陶瓷滤波", "每级电源加 100uF 电解滤波"]},
    "去耦": {"dom": "pwr", "p": ["每颗芯片电源脚就近放 100nF 去耦", "去耦电容靠近 IC 摆放"]},
    "耦合电容": {"dom": "sig", "p": ["音频信号用 10uF 电容耦合", "交流通路经耦合电容隔直"]},
    "储能电容": {"dom": "pwr", "p": ["配 47uH 电感做储能", "储能电感选一体成型电感"]},
    "基准源": {"dom": "sig", "p": ["用 TL431 做基准源", "ADC 参考用精密基准 TL431"]},
    "充电管理": {"dom": "pwr", "p": ["用 TP4056 做充电管理，1A 恒流恒压", "充电管理芯片带涓流补电"]},
    "太阳能充电": {"dom": "pwr", "p": ["太阳能板经 CN3065 充电", "光伏输入做太阳能充电管理"]},
    "电池保护": {"dom": "pwr", "p": ["电池侧加 DW01 保护板", "带过充过放保护的锂电池管理"]},
    "过流保护": {"dom": "pwr", "p": ["输入串 PTC 自恢复保险丝做过流保护", "加 2A 自恢复保险丝"]},
    "限流": {"dom": "pwr", "p": ["LED 支路限流电阻按 20mA 计算", "输出限流 500mA"]},
    "浪涌抑制": {"dom": "pwr", "p": ["输入端加 TVS 做浪涌抑制", "压敏电阻加 GDT 防浪涌"]},
    "过温保护": {"dom": "pwr", "p": ["功率器件贴 NTC 做过温保护", "温度超限自动关断"]},
    "续流保护": {"dom": "pwr", "p": ["感性负载并 SS34 续流二极管", "继电器线圈加续流二极管"]},
    "电气隔离": {"dom": "pwr", "p": ["强弱电之间光耦加 DC-DC 电气隔离", "隔离电源给冷地侧供电"]},
    "地隔离": {"dom": "pwr", "p": ["模拟地数字地磁珠单点连接", "地隔离用 0 欧电阻单点接地"]},
    "双电源": {"dom": "pwr", "p": ["USB 和电池双电源自动切换", "跳线可选 USB 或电池供电"]},
    "反馈": {"dom": "pwr", "p": ["反馈分压电阻按 {v}V 计算", "FB 脚分压反馈调输出"]},
    "电压监测": {"dom": "pwr", "p": ["分压采样监测电池电压", "ADC 实时监测输入电压"]},
    "电流监测": {"dom": "pwr", "p": ["低侧采样电阻做电流监测", "INA199 监测负载电流"]},
    "缓启动": {"dom": "pwr", "p": ["软启动电路缓上电", "电源使能脚配缓启动"]},
    "过压保护": {"dom": "pwr", "p": ["输出过压时 MOS 断开", "加过压保护比较器"]},
    # --- 信号链 ---
    "AD采集": {"dom": "sig", "p": ["16 位 ADC 采集传感器信号", "STM32 内置 ADC 12 位采集"]},
    "DA输出": {"dom": "sig", "p": ["PWM 加 RC 做 DA 输出", "MCP4725 输出模拟电压"]},
    "运放调理": {"dom": "sig", "p": ["LM358 做运放调理放大", "小信号先经运放调理再进 ADC"]},
    "仪表放大": {"dom": "sig", "p": ["AD623 做仪表放大", "桥式传感器经仪表放大器放大"]},
    "阈值比较": {"dom": "sig", "p": ["LM393 做阈值比较输出告警", "比较器设定上下限阈值"]},
    "电平分压": {"dom": "sig", "p": ["两个电阻把 {v}V 信号分压到 ADC 量程", "电平分压后进 MCU"]},
    "电平转换": {"dom": "sig", "p": ["TXS0108E 做 3.3V/5V 电平转换", "串口线加电平转换"]},
    "上拉电阻": {"dom": "sig", "p": ["I2C 总线 4.7k 上拉电阻", "按键脚内部上拉使能"]},
    "信号发生": {"dom": "sig", "p": ["NE555 产生方波信号", "电位器可调输出频率"]},
    "频谱分析": {"dom": "sig", "p": ["采集数据做 FFT 频谱分析", "频谱分析找出谐波分量"]},
    "频率测量": {"dom": "sig", "p": ["定时器捕获做频率测量", "测频范围 1Hz~1MHz"]},
    # --- 通信 ---
    "I2C": {"dom": "com", "p": ["传感器走 I2C 总线", "挂 I2C 接口的 OLED 和传感器"]},
    "SPI接口": {"dom": "com", "p": ["Flash 用 SPI 接口读写", "SPI 接口连 TFT 屏"]},
    "USB串口": {"dom": "com", "p": ["CH340 做 USB 转串口下载", "板载 USB 串口调试"]},
    "UART串口": {"dom": "com", "p": ["预留 UART 串口调试口", "数据经串口上传上位机"]},
    "RS485": {"dom": "com", "p": ["MAX485 做 RS485 总线通信", "RS485 半双工带终端电阻"]},
    "CAN总线": {"dom": "com", "p": ["TJA1050 收发器挂 CAN 总线", "CAN 总线 250kbps"]},
    "以太网": {"dom": "com", "p": ["W5500 做以太网通信", "RJ45 带网络变压器"]},
    "无线通信": {"dom": "com", "p": ["ESP8266 做 WiFi 无线通信", "WiFi 上传数据到服务器"]},
    "蓝牙": {"dom": "com", "p": ["HC-05 蓝牙串口模块透传", "手机经蓝牙连接配置"]},
    "4-20mA电流环": {"dom": "com", "p": ["变送输出 4-20mA 电流环", "工业标准电流环接口"]},
    "LIN总线": {"dom": "com", "p": ["车身节点挂 LIN 总线", "LIN 总线 19.2kbps"]},
    "红外遥控": {"dom": "com", "p": ["VS1838B 接收红外遥控信号", "红外发射管发射控制码"]},
    "RFID识别": {"dom": "com", "p": ["RC522 做 RFID 刷卡识别", "RFID 模块读卡号"]},
    "单总线": {"dom": "com", "p": ["DS18B20 走单总线测温", "单总线挂多颗温度计"]},
    # --- 传感 ---
    "温度监测": {"dom": "sen", "p": ["NTC 分压做温度监测", "DS18B20 数字温度计"]},
    "温湿度采集": {"dom": "sen", "p": ["DHT11 做温湿度采集", "SHT30 温湿度传感器 I2C 接口"]},
    "气压检测": {"dom": "sen", "p": ["BMP280 检测大气压", "气压检测辅助海拔估算"]},
    "光照采集": {"dom": "sen", "p": ["BH1750 采集光照强度", "光敏电阻分压测光"]},
    "三轴加速度": {"dom": "sen", "p": ["ADXL345 测三轴加速度", "计步用三轴加速度计"]},
    "超声波测距": {"dom": "sen", "p": ["HC-SR04 超声波测距", "超声波模块量程 2~400cm"]},
    "心率血氧": {"dom": "sen", "p": ["MAX30102 测心率血氧", "指夹式心率血氧模块"]},
    "心电采集": {"dom": "sen", "p": ["AD8232 做心电采集", "单导联心电前端"]},
    "多传感器": {"dom": "sen", "p": ["温湿度气压多传感器融合", "多路传感器轮询采集"]},
    "指纹识别": {"dom": "sen", "p": ["AS608 做指纹识别开锁", "指纹模块 UART 接口"]},
    "称重采集": {"dom": "sen", "p": ["HX711 接称重传感器", "称重数据去皮校准"]},
    "中断输出": {"dom": "sen", "p": ["传感器 INT 脚中断输出", "超阈值触发中断"]},
    # --- 控制/驱动/显示 ---
    "继电器控制": {"dom": "ctl", "p": ["5V 继电器控制负载通断", "继电器加三极管驱动"]},
    "蜂鸣器驱动": {"dom": "ctl", "p": ["有源蜂鸣器经三极管驱动", "蜂鸣器报警提示"]},
    "声光报警": {"dom": "ctl", "p": ["超限触发声光报警", "LED 闪烁加蜂鸣器响"]},
    "达林顿阵列": {"dom": "ctl", "p": ["ULN2003 达林顿阵列驱动步进", "达林顿阵列拉灌电流"]},
    "功率驱动": {"dom": "ctl", "p": ["AO3400 做 MOS 功率驱动", "大电流负载用 MOS 开关"]},
    "电机驱动": {"dom": "ctl", "p": ["L9110S 驱动直流电机正反转", "H 桥驱动电机 PWM 调速"]},
    "恒流驱动": {"dom": "ctl", "p": ["LED 恒流驱动 350mA", "恒流源驱动激光二极管"]},
    "LED指示": {"dom": "ctl", "p": ["电源 LED 指示灯带限流电阻", "双色 LED 指示状态"]},
    "状态指示": {"dom": "ctl", "p": ["通信状态收发指示灯", "心跳灯状态指示"]},
    "OLED显示": {"dom": "ctl", "p": ["0.96 寸 OLED 显示读数", "I2C OLED 屏显菜单"]},
    "音频功放": {"dom": "ctl", "p": ["LM386 做音频功放", "喇叭 0.5W 功放输出"]},
    "IO扩展": {"dom": "ctl", "p": ["PCF8574 做 IO 扩展", "IO 不够用就挂扩展芯片"]},
    # --- 数字/杂项 ---
    "非易失存储": {"dom": "dig", "p": ["AT24C02 掉电保存配置", "数据写入 EEPROM 非易失存储"]},
    "实时时钟": {"dom": "dig", "p": ["DS1302 提供实时时钟", "RTC 带纽扣电池走时"]},
    "晶振": {"dom": "dig", "p": ["8MHz 外部晶振起振", "晶振负载电容 22pF"]},
    "休眠控制": {"dom": "dig", "p": ["空闲时进深度休眠省电", "低功耗模式定时唤醒"]},
    "复位电路": {"dom": "dig", "p": ["RC 复位电路加按键", "上电复位 + 手动复位键"]},
    "调试下载": {"dom": "dig", "p": ["SWD 两线调试下载", "预留 ISP 下载口"]},
    "跳线配置": {"dom": "dig", "p": ["跳线选择 I2C 地址", "拨码开关做模式配置"]},
    "拨码开关": {"dom": "dig", "p": ["4 位拨码开关设地址", "拨码开关选工作模式"]},
    "按键输入": {"dom": "dig", "p": ["两个轻触按键做菜单操作", "按键去抖 10ms"]},
    "模式切换": {"dom": "dig", "p": ["长按按键切换工作模式", "自动/手动模式切换"]},
    "限位保护": {"dom": "ctl", "p": ["行程开关做限位保护", "到位后电机自动停"]},
    "级联": {"dom": "dig", "p": ["两片 74HC595 级联扩展", "移位寄存器级联"]},
    "测试点": {"dom": "dig", "p": ["关键网络留测试点", "预留 4 个测试点焊盘"]},
    "使能控制": {"dom": "ctl", "p": ["电源使能脚可控开关", "EN 脚做使能控制"]},
    "十进制计数": {"dom": "dig", "p": ["CD4017 做十进制计数", "计数器循环输出 10 路"]},
    "光耦隔离": {"dom": "sig", "p": ["控制信号经光耦隔离", "PC817 隔离输入信号"]},
    # --- v3.8 新增规范词：片段直接用真实语料里的器件写法（不是同义改写）---
    "码库存储": {"dom": "dig", "p": ["24C02 EEPROM 保存标定参数", "数据写入 EEPROM 非易失存储",
                                 "SD_Card 存储历史数据", "FM24CL16 FRAM 通过 I2C 连接主控",
                                 "USB 串口可配置码库"]},
    "电池备份": {"dom": "pwr", "p": ["Backup 电池座接 VBAT 引脚保持走时", "后备电池配合掉电检测切换",
                                 "RTC 配 CR2032 纽扣电池备份"]},
    "移位寄存器": {"dom": "dig", "p": ["74HC595 移位寄存器级联驱动", "用 74HC164 做串行转并行移位"]},
    "LED点阵": {"dom": "dig", "p": ["8×8 LED 点阵由两片 595 分别控制行和列", "LED 点阵行列扫描显示"]},
    "PWM调光": {"dom": "ctl", "p": ["LED 亮度由 PWM 占空比调节", "MOS 管做 PWM 恒流调光"]},
    "音量调节": {"dom": "sig", "p": ["音量电位器调输出幅度", "LM386 增益由电位器设定"]},
    "恒流负载": {"dom": "pwr", "p": ["多个并联 IRF540N MOSFET 做恒流负载", "LM358 比较 DAC 设定值控制恒流"]},
    "温控散热": {"dom": "pwr", "p": ["功率器件加散热片和风扇温控", "NTC 检测温度超限启动风扇"]},
    "施密特触发": {"dom": "sig", "p": ["74HC14 施密特触发做输入整形", "信号经施密特触发器整形后送 MCU"]},
    "信号整形": {"dom": "sig", "p": ["输入信号经整形后进入比较器", "波形整形成方波再测量"]},
    "电源好信号": {"dom": "pwr", "p": ["PG 电源好信号接 MCU 输入", "各路电源好信号 LED 指示"]},
    "终端电阻": {"dom": "com", "p": ["RS485 总线两端加 120 欧终端电阻", "CAN 总线终端电阻 120 欧"]},
    "地址选择": {"dom": "dig", "p": ["拨码开关做 I2C 地址选择", "A0/A1 引脚设不同器件地址"]},
}

DOM_BY_GROUP = collections.defaultdict(list)
for _w, _meta in FEATURE_PHRASES.items():
    DOM_BY_GROUP[_meta["dom"]].append(_w)

# 主题域 → 板卡描述（合成需求文本的开头）
DOM_HEADS = {
    "pwr": ["电源管理板", "供电模块", "充放电管理板"],
    "sig": ["信号调理板", "模拟前端", "采集前端"],
    "com": ["通信模块", "联网数据终端", "总线接口板"],
    "sen": ["环境监测板", "传感采集节点", "多功能检测仪"],
    "ctl": ["执行控制板", "驱动控制板", "智能开关板"],
    "dig": ["数字逻辑板", "配置管理板", "控制主板"],
}
LEADS = ["设计一个{dom}。", "做一个{dom}，要求如下：", "帮我画{dom}的原理图。",
         "需要一块{dom}，具体功能：", "来一版{dom}的设计。"]
GLUES = ["{seg}", "需要{seg}", "要{seg}", "带{seg}", "支持{seg}", "加上{seg}",
         "{seg}，另外", "{seg}；同时"]
TAILS = ["", "电源部分留裕量。", "元件用常见封装。", "方便后期打样调试。", ""]
# eval 专用句式（与 train 池隔离，防模板泄漏虚高）
LEADS_EVAL = ["给{dom}出一版原理图。", "{dom}帮我设计一下：", "画一个{dom}，功能有：",
              "{dom}的电路这样搭。"]
GLUES_EVAL = ["其中{seg}", "{seg}这块", "还要求{seg}", "并且{seg}", "{seg}"]
TAILS_EVAL = ["", "布局尽量紧凑。", "成本控制住。", ""]


def fill(template: str, rng: random.Random) -> str:
    while "{" in template:
        keys = set()
        i = template.find("{")
        while i >= 0:
            j = template.find("}", i)
            if j < 0:
                break
            keys.add(template[i + 1:j])
            i = template.find("{", j + 1)
        if not keys:
            break
        for k in keys:
            v = {"chip": lambda: rng.choice(CHIPS),
                 "chip2": lambda: rng.choice(CHIPS),
                 "volt": lambda: rng.choice(VOLTS),
                 "volt2": lambda: rng.choice(VOLTS),
                 "comp": lambda: rng.choice(COMPS),
                 "val": lambda: rng.choice(VALS),
                 "file": lambda: rng.choice(FILENAMES),
                 "dom": lambda: rng.choice(DOMS),
                 "v": lambda: rng.choice(VOLTS),
                 "v2": lambda: rng.choice(VOLTS)}[k]()
            template = template.replace("{" + k + "}", v, 1)
    return template


def row(task: str, user: str, gold_obj: dict) -> dict:
    return {"task": task, "source": "synth-v3.7",
            "messages": [{"role": "system", "content": SYSTEM[task]},
                         {"role": "user", "content": user},
                         {"role": "assistant", "content": json.dumps(gold_obj, ensure_ascii=False)}]}


def synth_intent(label: str, pool: dict[str, list[str]], n: int, rng: random.Random,
                 seen: set) -> list[dict]:
    out = []
    tries = 0
    while len(out) < n and tries < n * 30:
        tries += 1
        text = fill(rng.choice(pool[label]), rng).strip()
        if len(text) < 3 or text in seen:
            continue
        seen.add(text)
        out.append(row("classify_intent", text, {"intent": label}))
    return out


def synth_features(n: int, rng: random.Random, seen: set,
                   eval_pool: bool = False) -> list[dict]:
    groups = list(DOM_BY_GROUP)
    leads, glues, tails = ((LEADS_EVAL, GLUES_EVAL, TAILS_EVAL) if eval_pool
                           else (LEADS, GLUES, TAILS))
    out = []
    tries = 0
    while len(out) < n and tries < n * 40:
        tries += 1
        main = rng.choice(groups)
        k_main = rng.randint(2, 4)
        k_cross = rng.randint(0, 2)
        words = [rng.choice(DOM_BY_GROUP[main]) for _ in range(k_main)]
        others = [g for g in groups if g != main]
        words += [rng.choice(DOM_BY_GROUP[rng.choice(others)]) for _ in range(k_cross)]
        words = list(dict.fromkeys(words))
        segs = []
        for w in words:
            meta = FEATURE_PHRASES[w]
            seg = fill(rng.choice(meta["p"]), rng)
            glue = rng.choice(glues)
            segs.append(glue.format(seg=seg))
        text = fill(rng.choice(leads), rng) + "；".join(segs) + "。" + rng.choice(tails)
        text = text.replace("。。", "。")
        if len(text) < 20 or text in seen:
            continue
        seen.add(text)
        out.append(row("classify_features", text, {"features": words}))
    return out


def synth_generate_long(n: int, rng: random.Random, seen: set) -> list[dict]:
    """长句多器件 generate 合成（v3.7 补漏）。

    v3.7 评估发现 generate 误判集中在 100~140 字多器件长需求——
    短句模板覆盖不到这个形态。这里用功能片段池拼长需求，开头
    「设计/做一个」锁定 generate 语义，gold 即 generate。
    """
    groups = list(DOM_BY_GROUP)
    leads = ["设计一个{dom}，要求比较完整。",
             "帮我画一个{dom}的原理图，功能多一点。",
             "做一个{dom}，具体如下：",
             "需要设计{dom}，{v}V 供电。",
             "来一块{dom}，尽量实用。",
             # 对抗变体：新建需求里故意含「加/需要/换」等修改类措辞，
             # 教模型区分「新建设计里加配置」vs「对已有设计的修改」
             "设计一个{dom}，{v}V 供电，别用现成模板。",
             "帮我从零设计一块{dom}。",
             "做一个全新的{dom}，规格如下："]
    glues_long = ["{seg}", "需要{seg}", "加上{seg}", "再配{seg}", "换成{chip2}实现{seg}",
                  "顺带加{seg}", "记得配{seg}"]
    out = []
    tries = 0
    while len(out) < n and tries < n * 40:
        tries += 1
        picked = []
        for _ in range(rng.randint(3, 5)):
            g = rng.choice(groups)
            w = rng.choice(DOM_BY_GROUP[g])
            if w not in picked:
                picked.append(w)
        segs = []
        for w in picked:
            seg = fill(rng.choice(FEATURE_PHRASES[w]["p"]), rng)
            segs.append(rng.choice(glues_long).format(seg=seg, chip2=rng.choice(CHIPS)))
        chips = rng.sample(CHIPS, rng.randint(1, 2))
        text = (fill(rng.choice(leads), rng) + "；".join(segs)
                + "，%s 负责%s。" % (chips[0], rng.choice(["主控", "核心处理", "整体调度"]))
                + ("数据经 %s 上传。" % chips[1] if len(chips) > 1 else ""))
        text = text.replace("；；", "；").replace("。。", "。")
        if len(text) < 60 or text in seen:
            continue
        seen.add(text)
        out.append(row("classify_intent", text, {"intent": "generate"}))
    return out


def build_real_skeleton(real_rows: list[dict]) -> dict:
    """从 v3.4 真实功能样本提取句式骨架（v3.8）。

    v3.7 的合成样本是「画一个{dom}，功能有：其中…；并且…」短模板，
    平均 60 字；真实样本是 100~300 字完整设计段落，模型在合成卷上
    0.945、真实卷上 0.538 就是分布错配。这里从真实语料抽：

      - opens：段落开头句（前 1~2 句，含芯片/电压/目标板）
      - mids：句中芯片/元件/功能描述片段
      - tails：结尾要求（引出/测试点/封装/布局）

    生成时用真实参数池填槽，长度天然贴近真实。
    """
    opens, mids, tails = [], [], []
    for r in real_rows:
        if r.get("task") != "classify_features":
            continue
        text = r["messages"][-2]["content"].strip()
        sents = [s for s in re.split(r"[。；\n]+", text) if s.strip()]
        if not sents:
            continue
        opens.append(sents[0][:120])
        mids += [s[:120] for s in sents[1:-1] if 12 <= len(s) <= 120]
        if len(sents) > 1:
            tails.append(sents[-1][:120])
    # 去掉纯编号/标点片段
    mids = [s for s in mids if len(re.findall(r"[\u4e00-\u9fa5]{2,}", s)) >= 2]
    return {"opens": opens or ["设计一个{dom}。"],
            "mids": mids or ["用{chip}实现。"],
            "tails": tails or ["留出测试点。"]}


def synth_features_real(n: int, rng: random.Random, seen: set, skeleton: dict,
                        vocab: dict) -> list[dict]:
    """v3.8：基于真实句式骨架的功能词合成，gold 过词表归一。"""
    groups = list(DOM_BY_GROUP)
    out = []
    tries = 0
    while len(out) < n and tries < n * 60:
        tries += 1
        main = rng.choice(groups)
        words = [rng.choice(DOM_BY_GROUP[main]) for _ in range(rng.randint(2, 4))]
        others = [g for g in groups if g != main]
        words += [rng.choice(DOM_BY_GROUP[rng.choice(others)]) for _ in range(rng.randint(0, 2))]
        words = list(dict.fromkeys(words))
        if not words:
            continue
        gold = [canon_feature(w, vocab) for w in words]
        gold = list(dict.fromkeys(x for x in gold if x))

        # 开头：真实开头句 + 拼接功能片段（替换一部分参数槽）
        text = fill(rng.choice(skeleton["opens"]), rng)
        segs = []
        for w in words:
            meta = FEATURE_PHRASES.get(w)
            if not meta:
                continue
            segs.append(fill(rng.choice(meta["p"]), rng))
        if segs:
            text += "具体功能上，" + "；".join(segs) + "。"
        # 中段：抽 1~2 条真实句中片段，增加真实语料的密度
        if skeleton["mids"] and rng.random() < 0.85:
            text += fill(rng.choice(skeleton["mids"]), rng) + "。"
        if skeleton["tails"] and rng.random() < 0.7:
            text += fill(rng.choice(skeleton["tails"]), rng) + "。"
        text = re.sub(r"。{2,}", "。", text).strip()
        if len(text) < 70 or text in seen:
            continue
        seen.add(text)
        out.append(row("classify_features", text, {"features": gold}))
    return out


def augment_real_paraphrase(real_rows: list[dict], n: int, rng: random.Random,
                            seen: set) -> list[dict]:
    """真实样本器件级改写增强（v3.8 第二轮）：保留真实句式与 gold，
    只把文中器件型号换成同类器件——教模型「24C02 / EEPROM / FRAM 都是码库存储」
    这类概念映射。gold 不变，属于弱监督增强，不改变语义。
    """
    swaps = {
        "EEPROM": ["EEPROM", "24C02", "24C64", "AT24C512"],
        "24C02": ["24C02", "24C64", "EEPROM"],
        "SD_Card": ["SD_Card", "TF 卡", "SD 卡"],
        "SSD1306": ["SSD1306", "OLED 屏", "0.96 寸 OLED"],
        "OLED": ["OLED", "OLED 屏", "SSD1306"],
        "AMS1117": ["AMS1117", "AMS1117-3.3", "AP2112K"],
        "LM2596": ["LM2596", "MP1584", "XL4015"],
        "STM32F103": ["STM32F103", "STM32F407", "ATmega328P"],
        "MAX485": ["MAX485", "MAX3485", "SP3485"],
        "74HC595": ["74HC595", "74HC164", "74HC594"],
    }
    out = []
    pool = [r for r in real_rows if r.get("task") == "classify_features"
            and len(r["messages"][-2]["content"]) >= 60]
    if not pool:
        return out
    tries = 0
    while len(out) < n and tries < n * 20:
        tries += 1
        r = rng.choice(pool)
        text = r["messages"][-2]["content"]
        changed = text
        for old, cands in swaps.items():
            if old in changed:
                changed = changed.replace(old, rng.choice(cands))
        if changed == text or changed in seen:
            continue
        seen.add(changed)
        out.append({"task": "classify_features", "source": "real-paraphrase",
                    "messages": [r["messages"][0],
                                 {"role": "user", "content": changed},
                                 r["messages"][-1]]})
    return out


def canon_jsonl(rows: list[dict], vocab: dict) -> tuple[list[dict], int]:
    changed = 0
    for r in rows:
        if r.get("task") != "classify_features":
            continue
        gold_text = r["messages"][-1]["content"]
        obj = json.loads(gold_text[gold_text.find("{"):gold_text.rfind("}") + 1])
        feats = [canon_feature(x, vocab) for x in obj.get("features", [])]
        feats = list(dict.fromkeys(x for x in feats if x))
        if feats != obj.get("features"):
            changed += 1
        r["messages"][-1]["content"] = json.dumps({"features": feats}, ensure_ascii=False)
    return rows, changed


def stats(rows: list[dict]) -> dict:
    by = collections.Counter(r.get("task") for r in rows)
    intent = collections.Counter()
    for r in rows:
        if r.get("task") == "classify_intent":
            g = r["messages"][-1]["content"]
            intent[json.loads(g[g.find("{"):g.rfind("}") + 1]).get("intent", "")] += 1
    return {"samples": len(rows), "by_task": dict(by), "by_intent": dict(intent)}


def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    data_dir = os.path.join(here, "data")
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=os.path.join(data_dir, "distill_train.jsonl"))
    ap.add_argument("--eval-src", default=os.path.join(data_dir, "distill_eval.jsonl"))
    ap.add_argument("--intent-min", type=int, default=70)
    ap.add_argument("--features-target", type=int, default=500)
    ap.add_argument("--features-paraphrase", type=int, default=200,
                    help="v3.8 真实样本器件级改写增强条数（gold 不变，教概念映射）")
    ap.add_argument("--intent-eval-per", type=int, default=8)
    ap.add_argument("--features-eval", type=int, default=30)
    ap.add_argument("--generate-long", type=int, default=80)
    ap.add_argument("--features-eval-real", type=int, default=10,
                    help="v3.8 真实骨架合成 eval 条数（默认 10，gate 只看真实原始集）")
    ap.add_argument("--skeleton-src", default=os.path.join(data_dir, "distill_train.v34.bak.jsonl"),
                    help="真实句式骨架来源（默认 v3.4 原始训练集）")
    ap.add_argument("--seed", type=int, default=37)
    args = ap.parse_args()

    rng = random.Random(args.seed)
    vocab = load_vocab()

    train = [json.loads(l) for l in open(args.src, encoding="utf-8") if l.strip()]
    ev = [json.loads(l) for l in open(args.eval_src, encoding="utf-8") if l.strip()]

    # 防御性去泄漏：同一 (task, text) 同时出现在 train 与 eval 才算泄漏
    # （同文本不同 task 是蒸馏时三任务共用 user 的正常现象，不算泄漏）。
    eval_keys = {(r.get("task"), r["messages"][-2]["content"]) for r in ev}
    seen_train: set[tuple] = set()
    dedup = []
    dropped = 0
    for r in train:
        key = (r.get("task"), r["messages"][-2]["content"])
        if key in eval_keys or key in seen_train:
            dropped += 1
            continue
        seen_train.add(key)
        dedup.append(r)
    print("去泄漏：train 删除同任务重复/泄漏样本 %d 条（剩 %d）" % (dropped, len(dedup)))
    train = dedup

    train, c1 = canon_jsonl(train, vocab)
    ev, c2 = canon_jsonl(ev, vocab)
    print("canon 归一：train 改写 %d 条，eval 改写 %d 条" % (c1, c2))

    # 意图均衡补齐（train）
    have = collections.Counter()
    for r in train:
        if r.get("task") == "classify_intent":
            g = r["messages"][-1]["content"]
            have[json.loads(g[g.find("{"):g.rfind("}") + 1]).get("intent", "")] += 1
    seen_t = {r["messages"][-2]["content"] for r in train}
    add_t = []
    for label in INTENT_LABELS:
        need = max(0, args.intent_min - have.get(label, 0))
        got = synth_intent(label, _INTENT_TRAIN, need, rng, seen_t)
        add_t += got
        print("  intent %-9s 现有 %3d → 补 %3d" % (label, have.get(label, 0), len(got)))

    # 功能补齐（train）—— v3.8：真实句式骨架合成，避免模板分布错配
    n_feat = sum(1 for r in train if r.get("task") == "classify_features")
    need_f = max(0, args.features_target - n_feat)
    if os.path.isfile(args.skeleton_src):
        real_rows = [json.loads(l) for l in open(args.skeleton_src, encoding="utf-8") if l.strip()]
        skeleton = build_real_skeleton(real_rows)
        got_f = synth_features_real(need_f, rng, seen_t, skeleton, vocab)
        print("  features 现有 %3d → 补 %3d（真实句式骨架：opens %d / mids %d / tails %d）"
              % (n_feat, len(got_f), len(skeleton["opens"]), len(skeleton["mids"]),
                 len(skeleton["tails"])))
    else:
        got_f = synth_features(need_f, rng, seen_t)
        print("  features 现有 %3d → 补 %3d（模板池，骨架文件缺失）" % (n_feat, len(got_f)))

    # v3.8 第二轮：真实样本器件级改写（保留真实句式与 gold，教「器件名→概念」映射）
    real_paraphrase = []
    if args.features_paraphrase:
        real_src = args.skeleton_src if os.path.isfile(args.skeleton_src) else args.src
        if os.path.isfile(real_src):
            real_rows = [json.loads(l) for l in open(real_src, encoding="utf-8") if l.strip()]
            real_paraphrase = augment_real_paraphrase(
                real_rows, args.features_paraphrase, rng, seen_t)
            print("  features 真实改写 +%d（器件级替换，gold 不变）" % len(real_paraphrase))

    # v3.7 补漏：长句多器件 generate（评估发现该形态误判集中）
    n_gen = sum(1 for r in train if r.get("task") == "classify_intent"
                and '"generate"' in r["messages"][-1]["content"])
    add_gen = synth_generate_long(args.generate_long, rng, seen_t)
    print("  generate 长句 现有 %3d → 补 %3d" % (n_gen, len(add_gen)))
    for r in add_gen:
        add_t.append(r)

    # 合成 eval（句式池与 train 隔离）
    seen_e = {r["messages"][-2]["content"] for r in ev}
    add_e = []
    for label in INTENT_LABELS:
        add_e += synth_intent(label, _INTENT_EVAL, args.intent_eval_per, rng, seen_e)
    # v3.8：合成 eval 只留少量做「泛化观察」，gate 固定用原始真实集
    add_e += synth_features_real(args.features_eval_real, rng, seen_e, skeleton, vocab) \
        if os.path.isfile(args.skeleton_src) else \
        synth_features(args.features_eval, rng, seen_e, eval_pool=True)
    # 泄漏检查按 (task, text)；文本级交叉只报告不阻断
    synth_t = {(r.get("task"), r["messages"][-2]["content"])
               for r in add_t + got_f + real_paraphrase}
    synth_e = {(r.get("task"), r["messages"][-2]["content"]) for r in add_e}
    bad_overlap = synth_t & synth_e
    text_overlap = ({t for _, t in synth_t} & {t for _, t in synth_e}) | \
                   ({t for _, t in synth_e} & seen_train)
    print("合成：train + %d，eval + %d；同任务重叠 %d 条（必须为 0），文本交叉 %d 条（容忍）"
          % (len(add_t) + len(got_f), len(add_e), len(bad_overlap), len(text_overlap)))
    assert not bad_overlap, "train/eval 合成样本同任务重叠，模板池隔离失效！"

    for r in add_t:
        train.append(r)
    for r in got_f:
        train.append(r)
    for r in real_paraphrase:
        train.append(r)
    for r in add_e:
        ev.append(r)

    # 备份 + 就地写回
    for path in (args.src, args.eval_src):
        bak = path.replace(".jsonl", ".v34.bak.jsonl")
        if not os.path.exists(bak):
            shutil.copy2(path, bak)
    rng.shuffle(train)
    rng.shuffle(ev)
    with open(args.src, "w", encoding="utf-8", newline="\n") as f:
        for r in train:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(args.eval_src, "w", encoding="utf-8", newline="\n") as f:
        for r in ev:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    st = {"train": stats(train), "eval": stats(ev),
          "vocab_version": vocab.get("version"), "seed": args.seed}
    with open(os.path.join(data_dir, "stats.json"), "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)
    print("train %d 条，eval %d 条；stats.json 已更新" % (len(train), len(ev)))
    return 0


if __name__ == "__main__":
    sys.exit(main())

# -*- coding: utf-8 -*-
"""
KiCad 符号库定义（自研，数据驱动）

每个符号由「引脚列表」和「图形」两部分组成，用于在原理图中生成内嵌的
lib_symbols 定义。符号采用「水平横放」约定（2 引脚器件 pin1 在左、pin2 在右），
这样放置时无需旋转，引脚坐标计算最简单、最不容易出错。

引脚元组格式： (number, name, etype, px, py, angle, length)
  - px/py  : 引脚电气点在符号局部坐标系中的位置（单位 mm）
  - angle  : 引脚朝向，0=向右，90=向上，180=向左，270=向下
  - etype  : electrical type（passive/input/output/power_in/power_out/bidirectional 等）
"""

# 常用电气类型
PASSIVE = "passive"
INPUT = "input"
OUTPUT = "output"
BIDI = "bidirectional"
POWER_IN = "power_in"
POWER_OUT = "power_out"


def _pin(num, name, etype, px, py, angle=0, length=2.54):
    return (str(num), name, etype, float(px), float(py), int(angle), float(length))


# 图形原语： ("rect", x1, y1, x2, y2)  或  ("line", [(x1,y1),(x2,y2),...])
def _rect(x1, y1, x2, y2):
    return ("rect", x1, y1, x2, y2)


def _line(points):
    return ("line", points)


# ---------------------------------------------------------------------------
# 无源器件（水平横放：pin1 左、pin2 右）
# ---------------------------------------------------------------------------
def _resistor():
    return {
        "pins": [
            _pin(1, "1", PASSIVE, -2.54, 0, 0),
            _pin(2, "2", PASSIVE, 2.54, 0, 180),
        ],
        "graphics": [
            _rect(-1.27, -1.27, 1.27, 1.27),
        ],
    }


def _capacitor():
    return {
        "pins": [
            _pin(1, "1", PASSIVE, -2.54, 0, 0),
            _pin(2, "2", PASSIVE, 2.54, 0, 180),
        ],
        "graphics": [
            # 两片平行板
            ("line", [(-0.762, -1.27), (-0.762, 1.27)]),
            ("line", [(0.762, -1.27), (0.762, 1.27)]),
        ],
    }


def _polarized_capacitor():
    return {
        "pins": [
            _pin(1, "1", PASSIVE, -2.54, 0, 0),
            _pin(2, "2", PASSIVE, 2.54, 0, 180),
        ],
        "graphics": [
            ("line", [(-1.016, -1.27), (-1.016, 1.27)]),   # 负极（直板）
            ("line", [(-0.2, -1.27), (-0.2, 1.27)]),
            ("line", [(-0.2, -1.27), (-1.016, -1.27)]),
            ("line", [(-0.2, 1.27), (-1.016, 1.27)]),
            ("line", [(0.762, -1.27), (0.762, 1.27)]),      # 正极（弯板）
            ("line", [(0.762, -1.27), (1.016, -1.016)]),
            ("line", [(0.762, 1.27), (1.016, 1.016)]),
        ],
    }


def _inductor():
    return {
        "pins": [
            _pin(1, "1", PASSIVE, -2.54, 0, 0),
            _pin(2, "2", PASSIVE, 2.54, 0, 180),
        ],
        "graphics": [
            ("line", [(-1.27, 0), (-0.762, 0), (-0.762, -1.016), (-0.254, -1.016),
                      (-0.254, 1.016), (0.254, 1.016), (0.254, -1.016),
                      (0.762, -1.016), (0.762, 0), (1.27, 0)]),
        ],
    }


def _led():
    return {
        "pins": [
            _pin(1, "K", PASSIVE, -2.54, 0, 0),
            _pin(2, "A", PASSIVE, 2.54, 0, 180),
        ],
        "graphics": [
            # 三角形 + 横线
            ("line", [(-1.27, 1.27), (1.27, 0), (-1.27, -1.27), (-1.27, 1.27)]),
            ("line", [(1.27, 1.27), (1.27, -1.27)]),
            # 箭头（发光指示）
            ("line", [(0.254, 0.762), (0.254, 1.524)]),
            ("line", [(0.254, -0.762), (0.254, -1.524)]),
            ("line", [(0.254, 1.524), (1.016, 1.016)]),
            ("line", [(0.254, 1.524), (-0.508, 1.016)]),
        ],
    }


def _diode():
    return {
        "pins": [
            _pin(1, "K", PASSIVE, -2.54, 0, 0),
            _pin(2, "A", PASSIVE, 2.54, 0, 180),
        ],
        "graphics": [
            ("line", [(-1.27, 1.27), (1.27, 0), (-1.27, -1.27), (-1.27, 1.27)]),
            ("line", [(1.27, 1.27), (1.27, -1.27)]),
        ],
    }


def _crystal():
    return {
        "pins": [
            _pin(1, "1", PASSIVE, -2.54, 0, 0),
            _pin(2, "2", PASSIVE, 2.54, 0, 180),
        ],
        "graphics": [
            _rect(-1.016, -1.524, 1.016, 1.524),
            # 两侧接地板
            ("line", [(-2.54, -1.016), (-2.54, 1.016)]),
            ("line", [(2.54, -1.016), (2.54, 1.016)]),
        ],
    }


# ---------------------------------------------------------------------------
# 三端器件
# ---------------------------------------------------------------------------
def _ldo():
    """通用三端线性稳压器：1=IN, 2=GND, 3=OUT"""
    return {
        "pins": [
            _pin(1, "IN", POWER_IN, -2.54, 1.27, 0),
            _pin(2, "GND", POWER_IN, 0, -2.54, 270),
            _pin(3, "OUT", POWER_OUT, 2.54, 1.27, 180),
        ],
        "graphics": [
            _rect(-2.54, -1.27, 2.54, 2.54),
        ],
    }


def _npn_transistor():
    """NPN 三极管：1=C, 2=B, 3=E"""
    return {
        "pins": [
            _pin(1, "C", PASSIVE, 0, 2.54, 90),
            _pin(2, "B", INPUT, -2.54, -1.27, 0),
            _pin(3, "E", PASSIVE, 0, -2.54, 270),
        ],
        "graphics": [
            ("line", [(0, 2.54), (0, 0.508)]),
            ("line", [(0, -0.508), (0, -2.54)]),
            ("line", [(-1.27, 0.508), (1.27, 0.508)]),
            ("line", [(-0.508, 0.508), (0, 0.508), (0.508, 0.508)]),
            ("line", [(0, 0.508), (-1.27, 1.27)]),
            ("line", [(0, 0.508), (-1.27, -1.27)]),
            ("line", [(-2.54, -1.27), (0, -0.508)]),
        ],
    }


# ---------------------------------------------------------------------------
# 接插件（排针）
# ---------------------------------------------------------------------------
def _pin_header(n):
    """1xN 排针：引脚 1 在顶部"""
    pins = []
    half = (n - 1) * 2.54 / 2.0
    for i in range(n):
        y = half - i * 2.54
        pins.append(_pin(i + 1, str(i + 1), PASSIVE, -2.54, y, 0))
    graphics = [_rect(-1.27, -half - 1.27, 1.27, half + 1.27)]
    return {"pins": pins, "graphics": graphics}


# ---------------------------------------------------------------------------
# MCU：ATmega328P（DIP-28）
# ---------------------------------------------------------------------------
_ATMEGA328P_PINS = [
    # (pin_number, name, etype)
    (1, "PC6/RESET", INPUT),
    (2, "PD0/RXD", BIDI),
    (3, "PD1/TXD", BIDI),
    (4, "PD2/INT0", BIDI),
    (5, "PD3/INT1", BIDI),
    (6, "PD4", BIDI),
    (7, "VCC", POWER_IN),
    (8, "GND", POWER_IN),
    (9, "PB6/XTAL1", INPUT),
    (10, "PB7/XTAL2", INPUT),
    (11, "PD5", BIDI),
    (12, "PD6", BIDI),
    (13, "PD7", BIDI),
    (14, "PB0", BIDI),
    (15, "PB1", BIDI),
    (16, "PB2", BIDI),
    (17, "PB3/MOSI", BIDI),
    (18, "PB4/MISO", BIDI),
    (19, "PB5/SCK", BIDI),
    (20, "AVCC", POWER_IN),
    (21, "AREF", INPUT),
    (22, "GND", POWER_IN),
    (23, "PC0/ADC0", BIDI),
    (24, "PC1/ADC1", BIDI),
    (25, "PC2/ADC2", BIDI),
    (26, "PC3/ADC3", BIDI),
    (27, "PC4/ADC4", BIDI),
    (28, "PC5/ADC5", BIDI),
]


def _atmega328p():
    pins = []
    n = len(_ATMEGA328P_PINS)
    half = (n - 1) * 2.54 / 2.0
    for i, (num, name, etype) in enumerate(_ATMEGA328P_PINS):
        if num <= 14:  # 左侧，从上到下
            y = half - (num - 1) * 2.54
            pins.append(_pin(num, name, etype, -7.62, y, 0))
        else:          # 右侧，从下到上
            y = -half + (num - 15) * 2.54
            pins.append(_pin(num, name, etype, 7.62, y, 180))
    graphics = [_rect(-7.62, -half, 7.62, half)]
    return {"pins": pins, "graphics": graphics}


# ---------------------------------------------------------------------------
# v2.1 新增：通用矩形 IC 符号（数据驱动，加器件只需给一张引脚表）
# ---------------------------------------------------------------------------
def _ic(left, right, half_w=7.62, pitch=2.54):
    """双列矩形 IC 符号。

    left  : [(pin, name, etype), ...] 自上而下
    right : [(pin, name, etype), ...] 自下而上（与真实 DIP 引脚顺序一致）
    """
    n = max(len(left), len(right), 1)
    half_h = ((n - 1) * pitch) / 2.0
    pins = []
    for i, (num, name, etype) in enumerate(left):
        pins.append(_pin(num, name, etype, -half_w, half_h - i * pitch, 0))
    for i, (num, name, etype) in enumerate(right):
        pins.append(_pin(num, name, etype, half_w, -half_h + i * pitch, 180))
    return {"pins": pins, "graphics": [_rect(-half_w, -half_h, half_w, half_h)]}


def _module(pins, half_w=7.62, pitch=2.54):
    """单列「模块/传感器」符号：引脚全部在左侧，名字显示在框内。

    pins: [(pin, name, etype), ...] 自上而下
    """
    n = max(len(pins), 1)
    half_h = ((n - 1) * pitch) / 2.0
    out = [_pin(num, name, etype, -half_w, half_h - i * pitch, 0)
           for i, (num, name, etype) in enumerate(pins)]
    return {"pins": out, "graphics": [_rect(-half_w, -half_h, half_w, half_h)]}


def _potentiometer():
    """三端电位器：1 端、2 抽头、3 端（横放，抽头朝上）"""
    return {
        "pins": [
            _pin(1, "1", PASSIVE, -5.08, 0, 0),
            _pin(2, "W", PASSIVE, 0, 2.54, 90),
            _pin(3, "3", PASSIVE, 5.08, 0, 180),
        ],
        "graphics": [
            _rect(-2.54, -1.27, 2.54, 1.27),
            # 抽头箭头
            ("line", [(0, 1.27), (0, 0.0)]),
            ("line", [(-0.635, 0.635), (0, 0.0), (0.635, 0.635)]),
        ],
    }


def _buzzer():
    """有源蜂鸣器（2 引脚）"""
    return {
        "pins": [
            _pin(1, "+", PASSIVE, -5.08, 0, 0),
            _pin(2, "-", PASSIVE, 5.08, 0, 180),
        ],
        "graphics": [
            _rect(-2.54, -2.54, 2.54, 2.54),
            ("line", [(-1.27, 1.27), (1.27, 1.27)]),
            ("line", [(-1.27, -1.27), (1.27, -1.27)]),
        ],
    }


def _speaker():
    """扬声器（2 引脚）"""
    return {
        "pins": [
            _pin(1, "1", PASSIVE, -5.08, 0, 0),
            _pin(2, "2", PASSIVE, 5.08, 0, 180),
        ],
        "graphics": [
            _rect(-2.54, -2.54, -0.635, 2.54),
            ("line", [(-0.635, 1.905), (1.905, 2.54), (1.905, -2.54), (-0.635, -1.905)]),
        ],
    }


def _battery_cell():
    """单节电池 / 电池座（2 引脚，带正负极标记）"""
    return {
        "pins": [
            _pin(1, "+", PASSIVE, -5.08, 0, 0),
            _pin(2, "-", PASSIVE, 5.08, 0, 180),
        ],
        "graphics": [
            ("line", [(-1.27, -2.54), (-1.27, 2.54)]),
            ("line", [(0.508, -1.27), (0.508, 1.27)]),
            ("line", [(-3.81, 2.54), (-1.27, 2.54)]),
            ("line", [(-3.81, 2.54), (-3.81, 1.27)]),
            ("line", [(-4.445, 1.905), (-3.175, 1.905)]),
        ],
    }


def _ldr():
    """光敏电阻（2 引脚）"""
    return {
        "pins": [
            _pin(1, "1", PASSIVE, -5.08, 0, 0),
            _pin(2, "2", PASSIVE, 5.08, 0, 180),
        ],
        "graphics": [
            _rect(-2.54, -1.27, 2.54, 1.27),
            # 入射光箭头
            ("line", [(-1.905, 2.54), (-0.635, 1.524)]),
            ("line", [(-1.905, 2.54), (-1.651, 1.778)]),
            ("line", [(-0.635, 2.54), (0.635, 1.524)]),
            ("line", [(-0.635, 2.54), (-0.381, 1.778)]),
        ],
    }


def _push_button():
    """轻触按键（2 引脚常开）"""
    return {
        "pins": [
            _pin(1, "1", PASSIVE, -5.08, 0, 0),
            _pin(2, "2", PASSIVE, 5.08, 0, 180),
        ],
        "graphics": [
            ("line", [(-5.08, 0), (-1.905, 0)]),
            ("line", [(1.905, 0), (5.08, 0)]),
            ("line", [(-1.905, 0), (-1.905, 1.27)]),
            ("line", [(1.905, 0), (1.905, 1.27)]),
            ("line", [(-1.905, 1.27), (1.905, 1.27)]),
            ("line", [(0, 1.27), (0, 2.54)]),
            ("line", [(-0.635, 2.54), (0.635, 2.54)]),
        ],
    }


def _nmos():
    """N 沟道 MOSFET：1=G, 2=S, 3=D（SOT-23 常见排布）"""
    return {
        "pins": [
            _pin(1, "G", INPUT, -5.08, 0, 0),
            _pin(2, "S", PASSIVE, 0, -5.08, 270),
            _pin(3, "D", PASSIVE, 0, 5.08, 90),
        ],
        "graphics": [
            ("line", [(-5.08, 0), (-2.54, 0)]),
            ("line", [(-2.54, -2.54), (-2.54, 2.54)]),
            ("line", [(-1.905, -2.54), (-1.905, -0.635)]),
            ("line", [(-1.905, -0.635), (-1.905, 0.635)]),
            ("line", [(-1.905, 0.635), (-1.905, 2.54)]),
            ("line", [(0, 5.08), (0, 1.905), (-1.905, 1.905)]),
            ("line", [(0, -5.08), (0, -1.905), (-1.905, -1.905)]),
            ("line", [(0, 0), (-1.905, 0)]),
            ("line", [(0, 0), (0, 0.635), (0.635, 0.381)]),
            ("line", [(-2.54, 0), (-1.905, 0)]),
        ],
    }


# ---- 经典集成电路 ---------------------------------------------------------
def _ne555():
    return _ic(
        [("1", "GND", POWER_IN), ("2", "TRIG", INPUT),
         ("3", "OUT", OUTPUT), ("4", "RESET", INPUT)],
        [("5", "CV", INPUT), ("6", "THR", INPUT),
         ("7", "DISCH", PASSIVE), ("8", "VCC", POWER_IN)],
    )


def _cd4017():
    return _ic(
        [("1", "Q5", OUTPUT), ("2", "Q1", OUTPUT), ("3", "Q0", OUTPUT),
         ("4", "Q2", OUTPUT), ("5", "Q6", OUTPUT), ("6", "Q7", OUTPUT),
         ("7", "Q4", OUTPUT), ("8", "VSS", POWER_IN)],
        [("9", "Q8", OUTPUT), ("10", "Q9", OUTPUT), ("11", "Q3", OUTPUT),
         ("12", "CO", OUTPUT), ("13", "CLK_INH", INPUT), ("14", "CLK", INPUT),
         ("15", "RESET", INPUT), ("16", "VDD", POWER_IN)],
    )


def _lm393():
    return _ic(
        [("1", "OUT1", OUTPUT), ("2", "IN1-", INPUT),
         ("3", "IN1+", INPUT), ("4", "GND", POWER_IN)],
        [("5", "IN2+", INPUT), ("6", "IN2-", INPUT),
         ("7", "OUT2", OUTPUT), ("8", "VCC", POWER_IN)],
    )


def _lm386():
    return _ic(
        [("1", "GAIN", PASSIVE), ("2", "IN-", INPUT),
         ("3", "IN+", INPUT), ("4", "GND", POWER_IN)],
        [("5", "VOUT", OUTPUT), ("6", "VS", POWER_IN),
         ("7", "BYPASS", PASSIVE), ("8", "GAIN", PASSIVE)],
    )


def _max485():
    return _ic(
        [("1", "RO", OUTPUT), ("2", "RE", INPUT),
         ("3", "DE", INPUT), ("4", "DI", INPUT)],
        [("5", "GND", POWER_IN), ("6", "A", BIDI),
         ("7", "B", BIDI), ("8", "VCC", POWER_IN)],
    )


def _tp4056():
    return _ic(
        [("1", "TEMP", INPUT), ("2", "PROG", PASSIVE),
         ("3", "GND", POWER_IN), ("4", "VCC", POWER_IN)],
        [("5", "BAT", POWER_OUT), ("6", "STDBY", OUTPUT),
         ("7", "CHRG", OUTPUT), ("8", "CE", INPUT)],
    )


def _uln2003():
    return _ic(
        [("1", "IN1", INPUT), ("2", "IN2", INPUT), ("3", "IN3", INPUT),
         ("4", "IN4", INPUT), ("5", "IN5", INPUT), ("6", "IN6", INPUT),
         ("7", "IN7", INPUT), ("8", "GND", POWER_IN)],
        [("9", "COM", PASSIVE), ("10", "OUT7", OUTPUT), ("11", "OUT6", OUTPUT),
         ("12", "OUT5", OUTPUT), ("13", "OUT4", OUTPUT), ("14", "OUT3", OUTPUT),
         ("15", "OUT2", OUTPUT), ("16", "OUT1", OUTPUT)],
    )


def _lm2596():
    """LM2596S-5 降压开关稳压（TO-220-5）"""
    return _ic(
        [("1", "VIN", POWER_IN), ("2", "OUT", POWER_OUT), ("3", "GND", POWER_IN)],
        [("4", "FB", INPUT), ("5", "ON/OFF", INPUT)],
    )


def _relay():
    """SRD 系列 5V 继电器（1、2 线圈，3 COM，4 NO，5 NC）"""
    return _ic(
        [("1", "COIL+", PASSIVE), ("2", "COIL-", PASSIVE)],
        [("3", "COM", PASSIVE), ("4", "NO", PASSIVE), ("5", "NC", PASSIVE)],
        half_w=6.35,
    )


# ---- 模块 / 传感器转接板 ---------------------------------------------------
def _dht11():
    return _module([("1", "VDD", POWER_IN), ("2", "DATA", BIDI), ("3", "GND", POWER_IN)])


def _ds18b20():
    return _module([("1", "GND", POWER_IN), ("2", "DQ", BIDI), ("3", "VDD", POWER_IN)])


def _hcsr04():
    return _module([("1", "VCC", POWER_IN), ("2", "TRIG", INPUT),
                    ("3", "ECHO", OUTPUT), ("4", "GND", POWER_IN)])


def _mq2():
    return _module([("1", "VCC", POWER_IN), ("2", "GND", POWER_IN),
                    ("3", "DO", OUTPUT), ("4", "AO", OUTPUT)])


def _hc_sr501():
    return _module([("1", "VCC", POWER_IN), ("2", "OUT", OUTPUT), ("3", "GND", POWER_IN)])


def _ssd1306():
    return _module([("1", "GND", POWER_IN), ("2", "VCC", POWER_IN),
                    ("3", "SCL", INPUT), ("4", "SDA", BIDI)])


def _sd_card():
    return _module([("1", "3V3", POWER_IN), ("2", "CS", OUTPUT), ("3", "MOSI", OUTPUT),
                    ("4", "CLK", OUTPUT), ("5", "MISO", INPUT), ("6", "GND", POWER_IN)])


def _esp01():
    """ESP-01 / ESP-01S 2x4 排针模块"""
    return _ic(
        [("1", "TXD", OUTPUT), ("2", "CH_PD", INPUT),
         ("3", "RST", INPUT), ("4", "VCC", POWER_IN)],
        [("5", "GND", POWER_IN), ("6", "GPIO2", BIDI),
         ("7", "GPIO0", BIDI), ("8", "RXD", INPUT)],
    )


# ---------------------------------------------------------------------------
# v2.9 扩充：压测暴露的高频缺失芯片
# 说明：引脚定义取芯片真实pinout的核心引脚（电源/地/关键IO），
#       未用到的引脚以 NC 列出，保证模型有合法引脚可用、数值可追溯。
# ---------------------------------------------------------------------------
def _stm32f103():
    """STM32F103C8T6 最小系统（48pin 中常用引脚）"""
    return _ic(
        [("1", "VBAT", POWER_IN), ("2", "PC13", BIDI), ("3", "PC14", BIDI),
         ("4", "PC15", BIDI), ("5", "PD0", BIDI), ("6", "PD1", BIDI),
         ("7", "NRST", INPUT), ("8", "VSSA", POWER_IN), ("9", "VDDA", POWER_IN)],
        [("20", "PB10", BIDI), ("21", "PB11", BIDI), ("22", "VSS_1", POWER_IN),
         ("23", "VDD_1", POWER_IN), ("24", "PB12", BIDI), ("25", "PB13", BIDI),
         ("26", "PB14", BIDI), ("27", "PB15", BIDI), ("28", "PA8", BIDI),
         ("44", "PA12", BIDI), ("45", "PA11", BIDI), ("46", "PA10", BIDI),
         ("47", "PA9", BIDI), ("48", "VDD_2", POWER_IN)],
    )


def _generic_ic(pins_a, pins_b=None):
    """通用多引脚 IC 封装：按其真实引脚编号列出，图形用矩形。"""
    return _ic(pins_a, pins_b or [])


def _extended_chips():
    """返回 v2.9 新增芯片符号表。"""
    out = {
        # MCU
        "MCU_ST_STM32:STM32F103C8T6": _stm32f103(),
        "MCU_Microchip_PIC:PIC16F877A": _generic_ic(
            [("1", "MCLR", INPUT), ("2", "RA0", BIDI), ("3", "RA1", BIDI),
             ("4", "RA2", BIDI), ("5", "RA3", BIDI), ("6", "RA4", BIDI),
             ("7", "VSS", POWER_IN), ("8", "VDD", POWER_IN)],
            [("9", "VSS_2", POWER_IN), ("10", "VDD_2", POWER_IN),
             ("11", "RB0", BIDI), ("12", "RB1", BIDI), ("13", "RB2", BIDI),
             ("14", "RB3", BIDI), ("15", "OSC1", INPUT), ("16", "OSC2", OUTPUT)]),
        "MCU_TI_MSP430:MSP430G2553": _generic_ic(
            [("1", "DVCC", POWER_IN), ("2", "P1.0", BIDI), ("3", "P1.1", BIDI),
             ("4", "P1.2", BIDI), ("5", "P1.3", BIDI), ("6", "P1.4", BIDI),
             ("7", "P1.5", BIDI), ("8", "RST", INPUT)],
            [("9", "P2.0", BIDI), ("10", "P2.1", BIDI), ("11", "XIN", INPUT),
             ("12", "XOUT", OUTPUT), ("13", "TEST", INPUT), ("14", "DVSS", POWER_IN)]),
        "MCU_RaspberryPi:RP2040": _generic_ic(
            [("1", "IO0", BIDI), ("2", "IO1", BIDI), ("3", "GND", POWER_IN),
             ("4", "IO2", BIDI), ("5", "IO3", BIDI), ("6", "IO4", BIDI),
             ("7", "IO5", BIDI), ("8", "IO6", BIDI)],
            [("40", "VBUS", POWER_IN), ("39", "VSYS", POWER_IN),
             ("38", "GND_2", POWER_IN), ("36", "3V3", POWER_OUT),
             ("35", "ADC_AVDD", POWER_IN), ("31", "IO26", BIDI),
             ("30", "IO27", BIDI), ("29", "IO28", BIDI)]),
        # 电源管理
        "Regulator_Switching:MC34063": _generic_ic(
            [("1", "SWC", OUTPUT), ("2", "SWE", OUTPUT), ("3", "TCAP", PASSIVE),
             ("4", "GND", POWER_IN)],
            [("5", "COMP", INPUT), ("6", "VCC", POWER_IN),
             ("7", "IPK", INPUT), ("8", "DRIVE", OUTPUT)]),
        "Regulator_Switching:XL6009": _generic_ic(
            [("1", "EN", INPUT), ("2", "SW", OUTPUT), ("3", "VIN", POWER_IN),
             ("4", "GND", POWER_IN)],
            [("5", "FB", INPUT)]),
        "Regulator_Switching:MT3608": _generic_ic(
            [("1", "SW", OUTPUT), ("2", "GND", POWER_IN),
             ("3", "FB", INPUT), ("4", "EN", INPUT), ("5", "VIN", POWER_IN)]),
        "Regulator_Switching:TPS63020": _generic_ic(
            [("1", "VINA", POWER_IN), ("2", "EN", INPUT), ("3", "PSKIP", INPUT),
             ("4", "GND", POWER_IN), ("5", "FB", INPUT), ("6", "VOUT", POWER_OUT)],
            [("7", "L1", PASSIVE), ("8", "L2", PASSIVE), ("9", "VIN", POWER_IN)]),
        "Regulator_Linear:LM317": _generic_ic(
            [("1", "ADJ", INPUT), ("2", "VOUT", POWER_OUT), ("3", "VIN", POWER_IN)]),
        "Regulator_Switching:L298N": _generic_ic(
            [("1", "ENA", INPUT), ("2", "IN1", INPUT), ("3", "OUT1", OUTPUT),
             ("4", "OUT2", OUTPUT), ("5", "GND", POWER_IN), ("6", "OUT3", OUTPUT),
             ("7", "OUT4", OUTPUT), ("8", "IN2", INPUT)],
            [("9", "Vs", POWER_IN), ("10", "IN3", INPUT), ("11", "ENB", INPUT),
             ("12", "IN4", INPUT), ("13", "GND_2", POWER_IN), ("14", "VSS", POWER_IN)]),
        "Battery_Management:DW01": _generic_ic(
            [("1", "OD", OUTPUT), ("2", "OC", OUTPUT), ("3", "GND", POWER_IN)]),
        "Battery_Management:BQ76920": _generic_ic(
            [("1", "VC0", POWER_IN), ("2", "VC1", POWER_IN), ("3", "VC2", POWER_IN),
             ("4", "VC3", POWER_IN), ("5", "SNS", INPUT), ("6", "GND", POWER_IN)],
            [("7", "CHG", OUTPUT), ("8", "DSG", OUTPUT), ("9", "SDA", BIDI),
             ("10", "SCL", INPUT)]),
        # 运放 / 比较器 / 仪表放大
        "Amplifier_Operational:LM358": _generic_ic(
            [("1", "OUT1", OUTPUT), ("2", "IN1-", INPUT), ("3", "IN1+", INPUT),
             ("4", "V-", POWER_IN)],
            [("5", "IN2+", INPUT), ("6", "IN2-", INPUT),
             ("7", "OUT2", OUTPUT), ("8", "V+", POWER_IN)]),
        "Amplifier_Instrumentation:INA128": _generic_ic(
            [("1", "RG", PASSIVE), ("2", "IN-", INPUT), ("3", "IN+", INPUT),
             ("4", "V-", POWER_IN)],
            [("5", "REF", INPUT), ("6", "OUT", OUTPUT), ("7", "V+", POWER_IN),
             ("8", "RG", PASSIVE)]),
        "Amplifier_Operational:OP07": _generic_ic(
            [("1", "VADJ", PASSIVE), ("2", "IN-", INPUT), ("3", "IN+", INPUT),
             ("4", "V-", POWER_IN)],
            [("5", "NC", PASSIVE), ("6", "OUT", OUTPUT),
             ("7", "V+", POWER_IN), ("8", "VADJ", PASSIVE)]),
        # 逻辑 / 驱动
        "Logic_74xx:74HC595": _generic_ic(
            [("1", "Q1", OUTPUT), ("2", "Q2", OUTPUT), ("3", "Q3", OUTPUT),
             ("4", "Q4", OUTPUT), ("5", "Q5", OUTPUT), ("6", "Q6", OUTPUT),
             ("7", "Q7", OUTPUT), ("8", "GND", POWER_IN)],
            [("9", "Q7S", OUTPUT), ("10", "MR", INPUT), ("11", "SH_CP", INPUT),
             ("12", "ST_CP", INPUT), ("13", "OE", INPUT), ("14", "DS", INPUT),
             ("15", "Q0", OUTPUT), ("16", "VCC", POWER_IN)]),
        "Logic_74xx:74HC14": _generic_ic(
            [("1", "IN1", INPUT), ("2", "OUT1", OUTPUT), ("3", "IN2", INPUT),
             ("4", "OUT2", OUTPUT), ("5", "IN3", INPUT), ("6", "OUT3", OUTPUT),
             ("7", "GND", POWER_IN)],
            [("8", "OUT4", OUTPUT), ("9", "IN4", INPUT), ("10", "OUT5", OUTPUT),
             ("11", "IN5", INPUT), ("12", "OUT6", OUTPUT), ("13", "IN6", INPUT),
             ("14", "VCC", POWER_IN)]),
        "Driver_Motor:A4988": _generic_ic(
            [("1", "ENABLE", INPUT), ("2", "MS1", INPUT), ("3", "MS2", INPUT),
             ("4", "MS3", INPUT), ("5", "RESET", INPUT), ("6", "SLEEP", INPUT),
             ("7", "STEP", INPUT), ("8", "DIR", INPUT)],
            [("9", "GND", POWER_IN), ("10", "VDD", POWER_IN),
             ("11", "1A", OUTPUT), ("12", "1B", OUTPUT),
             ("13", "2A", OUTPUT), ("14", "2B", OUTPUT),
             ("15", "VMOT", POWER_IN), ("16", "GND_2", POWER_IN)]),
        "Driver_Motor:DRV8833": _generic_ic(
            [("1", "AIN1", INPUT), ("2", "AIN2", INPUT), ("3", "BIN1", INPUT),
             ("4", "BIN2", INPUT), ("5", "nSLEEP", INPUT), ("6", "nFAULT", OUTPUT)],
            [("7", "GND", POWER_IN), ("8", "AOUT1", OUTPUT), ("9", "AOUT2", OUTPUT),
             ("10", "BOUT2", OUTPUT), ("11", "BOUT1", OUTPUT),
             ("12", "VM", POWER_IN), ("13", "VCC", POWER_IN)]),
        "Driver_Motor:BTS7960": _generic_ic(
            [("1", "GND", POWER_IN), ("2", "IN", INPUT), ("3", "INH", INPUT),
             ("4", "OUT", OUTPUT), ("5", "IS", OUTPUT), ("6", "VS", POWER_IN)]),
        "Driver_LED:PCA9685": _generic_ic(
            [("1", "A0", INPUT), ("2", "A1", INPUT), ("3", "A2", INPUT),
             ("4", "A3", INPUT), ("5", "A4", INPUT), ("6", "A5", INPUT),
             ("7", "OE", INPUT), ("8", "GND", POWER_IN)],
            [("9", "VDD", POWER_IN), ("10", "SDA", BIDI), ("11", "SCL", INPUT),
             ("12", "LED0", OUTPUT), ("13", "LED1", OUTPUT)]),
        "Optocoupler:PC817": _generic_ic(
            [("1", "ANODE", INPUT), ("2", "CATHODE", INPUT)],
            [("3", "EMITTER", OUTPUT), ("4", "COLLECTOR", OUTPUT)]),
        "Transistor:S8050": _generic_ic(
            [("1", "EMITTER", PASSIVE), ("2", "BASE", INPUT), ("3", "COLLECTOR", OUTPUT)]),
        "Transistor:AO3400": _generic_ic(
            [("1", "GATE", INPUT), ("2", "SOURCE", PASSIVE), ("3", "DRAIN", OUTPUT)]),
        "Transistor:IRF540N": _generic_ic(
            [("1", "GATE", INPUT), ("2", "DRAIN", OUTPUT), ("3", "SOURCE", PASSIVE)]),
        # ADC / DAC / 基准
        "ADC_ADS:ADS1115": _generic_ic(
            [("1", "ADDR", INPUT), ("2", "ALERT", OUTPUT), ("3", "GND", POWER_IN),
             ("4", "AIN0", INPUT), ("5", "AIN1", INPUT)],
            [("6", "AIN2", INPUT), ("7", "AIN3", INPUT), ("8", "VDD", POWER_IN),
             ("9", "SDA", BIDI), ("10", "SCL", INPUT)]),
        "ADC_HX711:HX711": _generic_ic(
            [("1", "VCC", POWER_IN), ("2", "DT", OUTPUT), ("3", "SCK", INPUT),
             ("4", "GND", POWER_IN), ("5", "EXC+", POWER_OUT), ("6", "EXC-", POWER_OUT)]),
        "DAC_Microchip:MCP4725": _generic_ic(
            [("1", "VOUT", OUTPUT), ("2", "VCC", POWER_IN), ("3", "GND", POWER_IN),
             ("4", "SDA", BIDI), ("5", "SCL", INPUT)]),
        "Voltage_Reference:REF3030": _generic_ic(
            [("1", "VIN", POWER_IN), ("2", "GND", POWER_IN), ("3", "VOUT", POWER_OUT)]),
        # 通信
        "Interface_CAN:MCP2515": _generic_ic(
            [("1", "TXCAN", OUTPUT), ("2", "RXCAN", INPUT), ("3", "CLK", INPUT),
             ("4", "TX0RTS", INPUT), ("5", "TX1RTS", INPUT), ("6", "TX2RTS", INPUT),
             ("7", "OSC2", OUTPUT), ("8", "GND", POWER_IN)],
            [("9", "VDD", POWER_IN), ("10", "RESET", INPUT), ("11", "CS", INPUT),
             ("12", "SCK", INPUT), ("13", "SI", INPUT), ("14", "SO", OUTPUT),
             ("15", "INT", OUTPUT), ("16", "OSC1", INPUT)]),
        "Interface_CAN:MCP2551": _generic_ic(
            [("1", "TXD", INPUT), ("2", "VSS", POWER_IN), ("3", "VDD", POWER_IN),
             ("4", "RXD", OUTPUT), ("5", "VREF", INPUT), ("6", "CANL", BIDI),
             ("7", "CANH", BIDI), ("8", "RS", INPUT)]),
        "Interface_USB:CH340G": _generic_ic(
            [("1", "GND", POWER_IN), ("2", "TXD", OUTPUT), ("3", "RXD", INPUT),
             ("4", "V3", PASSIVE), ("5", "UD+", BIDI), ("6", "UD-", BIDI),
             ("7", "XI", INPUT), ("8", "XO", OUTPUT)],
            [("9", "CTS", INPUT), ("10", "DSR", INPUT), ("11", "RI", INPUT),
             ("12", "DCD", INPUT), ("13", "DTR", OUTPUT), ("14", "RTS", OUTPUT),
             ("15", "R232", INPUT), ("16", "VCC", POWER_IN)]),
        "Interface_Ethernet:W5500": _generic_ic(
            [("1", "TXN", OUTPUT), ("2", "TXP", OUTPUT), ("3", "RXN", INPUT),
             ("4", "RXP", INPUT), ("5", "AVDD", POWER_IN), ("6", "AGND", POWER_IN),
             ("7", "XI", INPUT), ("8", "XO", OUTPUT)],
            [("9", "VDD", POWER_IN), ("10", "GND", POWER_IN), ("11", "CS", INPUT),
             ("12", "SCK", INPUT), ("13", "MOSI", INPUT), ("14", "MISO", OUTPUT),
             ("15", "INT", OUTPUT), ("16", "RESET", INPUT)]),
        "Interface_RF:nRF24L01": _generic_ic(
            [("1", "CE", INPUT), ("2", "CSN", INPUT), ("3", "SCK", INPUT),
             ("4", "MOSI", INPUT), ("5", "MISO", OUTPUT), ("6", "IRQ", OUTPUT),
             ("7", "VCC", POWER_IN), ("8", "GND", POWER_IN)]),
        "Interface_RF:MFRC522": _generic_ic(
            [("1", "SDA", INPUT), ("2", "SCK", INPUT), ("3", "MOSI", INPUT),
             ("4", "MISO", OUTPUT), ("5", "GND", POWER_IN), ("6", "RST", INPUT),
             ("7", "3V3", POWER_IN), ("8", "IRQ", OUTPUT)]),
        "RF_2G4:ESP32_WROOM": _generic_ic(
            [("1", "GND", POWER_IN), ("2", "3V3", POWER_IN), ("3", "EN", INPUT),
             ("4", "IO36", INPUT), ("5", "IO39", INPUT), ("6", "IO34", INPUT)],
            [("19", "IO21", BIDI), ("20", "IO22", BIDI), ("21", "IO23", BIDI),
             ("22", "IO19", BIDI), ("23", "IO18", BIDI), ("38", "IO5", BIDI)]),
        # 传感器扩展
        "Sensor:BMP280": _generic_ic(
            [("1", "VDD", POWER_IN), ("2", "GND", POWER_IN), ("3", "SCL", INPUT),
             ("4", "SDA", BIDI), ("5", "CSB", INPUT), ("6", "SDO", BIDI)]),
        "Sensor:ADXL345": _generic_ic(
            [("1", "GND", POWER_IN), ("2", "VCC", POWER_IN), ("3", "CS", INPUT),
             ("4", "INT1", OUTPUT), ("5", "INT2", OUTPUT), ("6", "SDA", BIDI),
             ("7", "SCL", INPUT)]),
        "Sensor:BH1750": _generic_ic(
            [("1", "VCC", POWER_IN), ("2", "GND", POWER_IN), ("3", "SDA", BIDI),
             ("4", "SCL", INPUT), ("5", "ADDR", INPUT)]),
        "Sensor:MAX30102": _generic_ic(
            [("1", "VIN_1V8", POWER_IN), ("2", "GND", POWER_IN), ("3", "SCL", INPUT),
             ("4", "SDA", BIDI), ("5", "INT", OUTPUT), ("6", "VIN_3V3", POWER_IN)]),
        "Sensor:INA219": _generic_ic(
            [("1", "IN+", INPUT), ("2", "IN-", INPUT), ("3", "GND", POWER_IN),
             ("4", "SCL", INPUT), ("5", "SDA", BIDI), ("6", "VCC", POWER_IN)]),
        "Sensor:DS3231": _generic_ic(
            [("1", "32K", OUTPUT), ("2", "VCC", POWER_IN), ("3", "INT", OUTPUT),
             ("4", "GND", POWER_IN), ("5", "SDA", BIDI), ("6", "SCL", INPUT),
             ("7", "VBAT", POWER_IN)]),
        "Sensor:HC05": _generic_ic(
            [("1", "TXD", OUTPUT), ("2", "RXD", INPUT), ("3", "GND", POWER_IN),
             ("4", "5V", POWER_IN), ("5", "KEY", INPUT), ("6", "STATE", OUTPUT)]),
        "Sensor:VS1838B": _generic_ic(
            [("1", "OUT", OUTPUT), ("2", "GND", POWER_IN), ("3", "VCC", POWER_IN)]),
        "Module:DHT22": _generic_ic(
            [("1", "VCC", POWER_IN), ("2", "DATA", BIDI), ("3", "GND", POWER_IN),
             ("4", "NC", PASSIVE)]),
        # 其他
        "Timer:AD9833": _generic_ic(
            [("1", "VCC", POWER_IN), ("2", "GND", POWER_IN), ("3", "FSYNC", INPUT),
             ("4", "SCK", INPUT), ("5", "SDATA", INPUT), ("6", "MCLK", INPUT),
             ("7", "VOUT", OUTPUT), ("8", "COMP", PASSIVE)]),
        "Audio:VS1053": _generic_ic(
            [("1", "GND", POWER_IN), ("2", "VCC", POWER_IN), ("3", "SCK", INPUT),
             ("4", "MOSI", INPUT), ("5", "MISO", OUTPUT), ("6", "CS", INPUT),
             ("7", "DCS", INPUT), ("8", "DREQ", OUTPUT)]),
        # v2.9 二轮补漏：62 块压测里 expect_chips 仍未覆盖的型号
        "Regulator_Linear:AMS1117-3.3": _generic_ic(
            [("1", "GND", POWER_IN), ("2", "VOUT", POWER_OUT),
             ("3", "VIN", POWER_IN)]),
        "Regulator_Linear:AP2112K-3.3": _generic_ic(
            [("1", "VIN", POWER_IN), ("2", "GND", POWER_IN),
             ("3", "EN", INPUT), ("4", "NC", PASSIVE), ("5", "VOUT", POWER_OUT)]),
        "MCU_Microchip_ATtiny:ATtiny85": _generic_ic(
            [("1", "PB5_RESET", BIDI), ("2", "PB3", BIDI),
             ("3", "PB4", BIDI), ("4", "GND", POWER_IN)],
            [("5", "PB0", BIDI), ("6", "PB1", BIDI),
             ("7", "PB2", BIDI), ("8", "VCC", POWER_IN)]),
        "MCU_ST_STM32:STM32F407VGT6": _generic_ic(
            [("1", "VBAT", POWER_IN), ("2", "PC13", BIDI), ("3", "PC14", BIDI),
             ("4", "PC15", BIDI), ("5", "PH0", INPUT), ("6", "PH1", INPUT),
             ("7", "NRST", INPUT), ("8", "PC0", BIDI), ("9", "PC1", BIDI),
             ("10", "PC2", BIDI), ("11", "VDD", POWER_IN), ("12", "VSS", POWER_IN)],
            [("50", "PA0", BIDI), ("51", "PA1", BIDI), ("52", "PA2", BIDI),
             ("53", "PA3", BIDI), ("54", "VDD", POWER_IN), ("55", "VSS", POWER_IN),
             ("56", "PA4", BIDI), ("57", "PA5", BIDI), ("58", "PA6", BIDI),
             ("59", "PA7", BIDI), ("60", "PC4", BIDI), ("61", "PC5", BIDI)]),
        "Interface_Ethernet:LAN8720A": _generic_ic(
            [("1", "VDD33A", POWER_IN), ("2", "VDD33D", POWER_IN),
             ("3", "nRST", INPUT), ("4", "TXD0", INPUT), ("5", "TXD1", INPUT),
             ("6", "TXEN", INPUT), ("7", "RXD0", OUTPUT), ("8", "RXD1", OUTPUT)],
            [("9", "CRS_DV", OUTPUT), ("10", "MDIO", BIDI), ("11", "MDC", INPUT),
             ("12", "GND", POWER_IN), ("13", "XO", OUTPUT), ("14", "XI", INPUT),
             ("15", "LED0", OUTPUT), ("16", "LED1", OUTPUT)]),
        "Sensor:MQ-7": _generic_ic(
            [("1", "VCC", POWER_IN), ("2", "GND", POWER_IN),
             ("3", "DO", OUTPUT), ("4", "AO", OUTPUT)]),
        # v2.9.1 二轮压测补漏：新 60 块用例引入的 12 种芯片
        "Amplifier_Instrumentation:AD620": _generic_ic(
            [("1", "RG", PASSIVE), ("2", "IN-", INPUT), ("3", "IN+", INPUT),
             ("4", "V-", POWER_IN)],
            [("5", "REF", INPUT), ("6", "OUT", OUTPUT),
             ("7", "V+", POWER_IN), ("8", "RG", PASSIVE)]),
        "Memory_EEPROM:24C02": _generic_ic(
            [("1", "A0", INPUT), ("2", "A1", INPUT), ("3", "A2", INPUT),
             ("4", "GND", POWER_IN)],
            [("5", "SDA", BIDI), ("6", "SCL", INPUT),
             ("7", "WP", INPUT), ("8", "VCC", POWER_IN)]),
        "Sensor_Fingerprint:AS608": _generic_ic(
            [("1", "VCC", POWER_IN), ("2", "GND", POWER_IN),
             ("3", "TXD", OUTPUT), ("4", "RXD", INPUT), ("5", "WAKE", INPUT)]),
        "RF_NBIoT:BC95": _generic_ic(
            [("1", "VCC", POWER_IN), ("2", "GND", POWER_IN),
             ("3", "TXD", INPUT), ("4", "RXD", OUTPUT), ("5", "RESET", INPUT)],
            [("6", "PSM", INPUT), ("7", "ANT", PASSIVE)]),
        "Sensor_Soil:FC-28": _generic_ic(
            [("1", "VCC", POWER_IN), ("2", "GND", POWER_IN),
             ("3", "DO", OUTPUT), ("4", "AO", OUTPUT)]),
        "Memory_FRAM:FM24CL16": _generic_ic(
            [("1", "A0", INPUT), ("2", "A1", INPUT), ("3", "WP", INPUT),
             ("4", "GND", POWER_IN)],
            [("5", "SDA", BIDI), ("6", "SCL", INPUT),
             ("7", "NC", PASSIVE), ("8", "VCC", POWER_IN)]),
        "Display_TFT:ILI9341": _generic_ic(
            [("1", "VCC", POWER_IN), ("2", "GND", POWER_IN),
             ("3", "CS", INPUT), ("4", "RESET", INPUT), ("5", "DC", INPUT)],
            [("6", "SDI", INPUT), ("7", "SCK", INPUT),
             ("8", "LED", POWER_IN), ("9", "SDO", OUTPUT)]),
        "Actuator_Servo:MG995": _generic_ic(
            [("1", "GND", POWER_IN), ("2", "VCC", POWER_IN),
             ("3", "PWM", INPUT)]),
        "Audio_Equalizer:MSGEQ7": _generic_ic(
            [("1", "AUDIO_IN", INPUT), ("2", "STROBE", INPUT),
             ("3", "RESET", INPUT), ("4", "GND", POWER_IN)],
            [("5", "VCC", POWER_IN), ("6", "DC_OUT", OUTPUT),
             ("7", "NC", PASSIVE), ("8", "AUDIO_OUT", OUTPUT)]),
        "RF_LoRa:SX1278": _generic_ic(
            [("1", "GND", POWER_IN), ("2", "VCC", POWER_IN),
             ("3", "MISO", OUTPUT), ("4", "MOSI", INPUT), ("5", "SCK", INPUT)],
            [("6", "NSS", INPUT), ("7", "RESET", INPUT),
             ("8", "DIO0", OUTPUT), ("9", "ANT", PASSIVE)]),
        "Interface_LIN:TJA1020": _generic_ic(
            [("1", "VBAT", POWER_IN), ("2", "GND", POWER_IN),
             ("3", "TXD", INPUT), ("4", "RXD", OUTPUT)],
            [("5", "NSLP", INPUT), ("6", "LIN", BIDI),
             ("7", "INH", OUTPUT), ("8", "VCC", POWER_IN)]),
        "CurrentLoop:XTR115": _generic_ic(
            [("1", "VREF", POWER_OUT), ("2", "IIN", INPUT),
             ("3", "IOUT", OUTPUT), ("4", "V+", POWER_IN)],
            [("5", "GND", POWER_IN), ("6", "EOUT", OUTPUT)]),
        "Radio:RDA5807": _generic_ic(
            [("1", "ANT", INPUT), ("2", "GND", POWER_IN),
             ("3", "SDA", BIDI), ("4", "SCL", INPUT)],
            [("5", "VCC", POWER_IN), ("6", "AUDIO_L", OUTPUT),
             ("7", "AUDIO_R", OUTPUT), ("8", "RST", INPUT)]),
    }
    return out


# ---------------------------------------------------------------------------
# 符号注册表： 键 = "库名:符号名"
# ---------------------------------------------------------------------------
SYMBOL_LIB = {
    "Device:R": _resistor(),
    "Device:C": _capacitor(),
    "Device:CP": _polarized_capacitor(),
    "Device:L": _inductor(),
    "Device:LED": _led(),
    "Device:D": _diode(),
    "Device:Crystal": _crystal(),
    "Device:Q_NPN_BCE": _npn_transistor(),
    "Regulator_Linear:LDO": _ldo(),
    "MCU_Microchip_ATmega:ATmega328P": _atmega328p(),
    # v2.1 扩充：无源与分立器件
    "Device:R_Potentiometer": _potentiometer(),
    "Device:Buzzer": _buzzer(),
    "Device:Speaker": _speaker(),
    "Device:Battery_Cell": _battery_cell(),
    "Device:R_PHOTO": _ldr(),
    "Device:SW_Push": _push_button(),
    "Device:Q_NMOS_GSD": _nmos(),
    "Relay:SANYOU_SRD_05VDC": _relay(),
    # v2.1 扩充：经典集成电路
    "Timer:NE555P": _ne555(),
    "Logic_4xxx:CD4017": _cd4017(),
    "Comparator:LM393": _lm393(),
    "Amplifier_Audio:LM386": _lm386(),
    "Interface_UART:MAX485": _max485(),
    "Battery_Management:TP4056": _tp4056(),
    "Transistor_Array:ULN2003": _uln2003(),
    "Regulator_Linear:LM7805": _ldo(),
    "Regulator_Switching:LM2596S-5": _lm2596(),
    # v2.1 扩充：模块 / 传感器转接板
    "Sensor:DHT11": _dht11(),
    "Sensor:DS18B20": _ds18b20(),
    "Sensor:HC-SR04": _hcsr04(),
    "Sensor:MQ-2": _mq2(),
    "Sensor:HC-SR501": _hc_sr501(),
    "Module:SSD1306": _ssd1306(),
    "Module:SD_Card": _sd_card(),
    "Module:ESP-01": _esp01(),
}

# v2.9 扩充：高频缺失芯片（基于 62 块压测结果）
SYMBOL_LIB.update(_extended_chips())

# 动态注册 1x2 ~ 1x12 排针
for _n in range(2, 13):
    SYMBOL_LIB[f"Connector_Generic:Conn_01x{_n:02d}"] = _pin_header(_n)

# 2x4 排针（ESP-01 类模块常用）
SYMBOL_LIB["Connector_Generic:Conn_02x04_Odd_Even"] = _esp01()


def get_symbol(lib_id):
    """按 lib_id 取符号定义；不存在则返回 None"""
    return SYMBOL_LIB.get(lib_id)

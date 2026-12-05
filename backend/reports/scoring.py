# -*- coding: utf-8 -*-
"""绘图评价系统（v3.0）：对每一次设计成品做三维量化评分。

三个维度（总分 100）：
  1. 元件选取正确性  35 分 —— 点名型号保真、器件合法可制造、位号不重复
  2. 连线正确性      35 分 —— 网表无错、通电模拟、KiCad ERC/DRC
  3. 功能实现程度    30 分 —— 需求识别到的功能在元件/网络/讲解中的证据覆盖

设计原则：
  * **双模式基准**：默认（产品模式）从需求文本自动抽取「应命中项」；
    若调用方显式传入 expect_chips / expect_features（对标 / 压测模式），
    则以显式期望为准，与压测 judge 口径完全一致。
  * **可解释**：每个维度给出 score / max / 明细（命中项、缺失项、扣分原因），
    不只是分数。
  * **纯函数**：evaluate(design, requirement, selfcheck, ...) 无副作用，
    便于单测与压测复用。

等级：S ≥ 90 / A ≥ 80 / B ≥ 70 / C ≥ 60 / D ≥ 40 / E < 40
"""
from __future__ import annotations

import json
import os
import re
from collections import Counter

from .explainer import _FEATURE_RULES, _feature_audit

# 权重（合计 100）
WEIGHTS = {"selection": 35, "wiring": 35, "function": 30}

GRADE_TABLE = [(90, "S", "优秀"), (80, "A", "良好"), (70, "B", "合格"),
               (60, "C", "基本可用"), (40, "D", "需改进"), (0, "E", "不合格")]


def _norm(s) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(s or "").upper())


def default_weights() -> dict:
    """默认权重；仅在显式开启校准开关时读取 calibration_weights.json。"""
    w = dict(WEIGHTS)
    if os.environ.get("EDA_AGENT_SCORE_CALIBRATED") != "1":
        return w
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "calibration_weights.json")
    try:
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            for k in w:
                if k in data:
                    w[k] = float(data[k])
    except Exception:  # noqa: BLE001
        pass
    return w


def _grade(total: float) -> tuple[str, str]:
    for threshold, letter, label in GRADE_TABLE:
        if total >= threshold:
            return letter, label
    return "E", "不合格"


def _expected(design: dict, requirement: str,
              expect_chips=None, expect_features=None) -> dict:
    """确定评分基准。显式期望优先；否则从需求自动抽取。"""
    comp_text = " ".join(str(c.get(k, "")) for c in design.get("components", [])
                         for k in ("ref", "value", "symbol", "lib", "lib_id"))
    if expect_chips is not None:
        chips = list(expect_chips)
        chip_source = "显式期望"
    else:
        # 自动基准：需求中出现的、符号表支持的型号
        try:
            from ..agent.prompts import named_chips
            chips = [c["name"] for c in named_chips(requirement) if c.get("lib_id")]
        except Exception:  # noqa: BLE001
            chips = []
        chip_source = "需求自动抽取（点名器件）"

    if expect_features is not None:
        feats = list(expect_features)
        feat_source = "显式期望"
    else:
        # 自动基准：需求文本里能找到触发词的功能说法（复用讲解器的规则表）
        rt = str(requirement or "").upper()
        flat = re.sub(r"[^A-Z0-9\u4e00-\u9fff]", "", rt)
        feats = []
        for phrase, mode, tokens in _FEATURE_RULES:
            if mode == "custom":
                continue
            for t in tokens:
                tu = str(t).upper()
                if (len(tu) <= 3 and tu.isascii()
                        and re.search(r"(?<![A-Z0-9])" + re.escape(tu) + r"(?![A-Z0-9])", rt)):
                    feats.append(phrase)
                    break
                if tu in rt or tu in flat:
                    feats.append(phrase)
                    break
        # 去重保序，避免同义 token 重复计数
        feats = list(dict.fromkeys(feats))
        feat_source = "需求自动抽取（功能关键词）"

    return {"chips": chips, "chip_source": chip_source,
            "features": feats, "feature_source": feat_source,
            "comp_text": comp_text,
            "explicit_chips": expect_chips is not None,
            "explicit_features": expect_features is not None}


def _score_selection(design: dict, requirement: str, base: dict) -> dict:
    """维度一：元件选取正确性（35 分）。

    20 分：点名型号逐个保真（命中率 × 20；无点名型号时按满分，但要求有 IC）
    10 分：器件合法性——符号/封装非空、非 UNKNOWN/TBD 占位符
     5 分：位号唯一、无重复
    """
    comps = design.get("components", []) or []
    comp_text = base["comp_text"]
    norm_comp = _norm(comp_text)
    chips = base["chips"]

    if chips:
        hits = {c: (_norm(c) in norm_comp) for c in chips}
        chip_score = 20.0 * sum(hits.values()) / len(hits)
        chip_missing = [c for c, ok in hits.items() if not ok]
    elif base.get("explicit_chips"):
        # 显式空期望 = 调用方声明「不考核型号」，按满分计（空集真值）
        chip_score, hits, chip_missing = 20.0, {}, []
    else:
        # 未点名型号：要求至少有一颗 IC（symbol 不在 Device 基础件里）
        has_ic = any(str(c.get("lib", "")).upper() not in
                     ("DEVICE", "CONNECTOR", "POWER", "SWITCH", "") for c in comps)
        chip_score = 20.0 if has_ic else 10.0
        hits, chip_missing = {}, [] if has_ic else ["未识别到主控 / 功能 IC"]

    placeholders, no_footprint = [], []
    for c in comps:
        val = str(c.get("value", "")).upper()
        if val in ("UNKNOWN", "TBD", "?", "PLACEHOLDER", "NONE", ""):
            placeholders.append(c.get("ref", "?"))
        if not str(c.get("footprint", "")).strip():
            no_footprint.append(c.get("ref", "?"))
    legal_penalty = min(10.0, len(placeholders) * 2.0 + len(no_footprint) * 0.5)
    legal_score = 10.0 - legal_penalty

    cnt = Counter(str(c.get("ref", "")) for c in comps)
    dups = sorted(r for r, n in cnt.items() if r and n > 1)
    ref_score = 5.0 - min(5.0, len(dups) * 2.5)

    deductions = []
    if chip_missing:
        deductions.append("点名型号缺失：%s（-%0.1f）" % (
            "、".join(chip_missing[:6]), 20.0 - chip_score))
    if placeholders:
        deductions.append("占位/空值元件：%s（-%0.1f）" % (
            "、".join(placeholders[:6]), min(10.0, len(placeholders) * 2.0)))
    if no_footprint:
        deductions.append("%d 个元件缺封装（-%0.1f）" % (
            len(no_footprint), min(10.0, len(no_footprint) * 0.5)))
    if dups:
        deductions.append("重复位号：%s（-%0.1f）" % (
            "、".join(dups[:6]), 5.0 - ref_score))

    total = chip_score + legal_score + ref_score
    return {
        "score": round(total, 1), "max": 35,
        "sub": [
            {"name": "点名型号保真", "score": round(chip_score, 1), "max": 20,
             "hits": sum(hits.values()), "total": len(hits), "missing": chip_missing},
            {"name": "器件合法可制造", "score": round(legal_score, 1), "max": 10,
             "placeholders": placeholders, "no_footprint": len(no_footprint)},
            {"name": "位号唯一性", "score": round(ref_score, 1), "max": 5,
             "duplicates": dups},
        ],
        "deductions": deductions,
        "basis": base["chip_source"],
    }


def _score_wiring(selfcheck: dict) -> dict:
    """维度二：连线正确性（35 分）。

    12 分：网表结构（0 error，warning 轻扣）
    12 分：通电模拟（ok + 电源轨可达比例）
    11 分：KiCad ERC / DRC（error 重扣，单封装内部几何 warning 不扣）
    """
    sc = selfcheck or {}
    err = int(sc.get("error_count") or 0)
    warn = int(sc.get("warning_count") or 0)
    net_score = max(0.0, 12.0 - err * 4.0 - warn * 0.5)

    power = sc.get("power_on") or {}
    p_ok = bool(power.get("ok"))
    reached = power.get("components_reached") or 0
    total_c = power.get("components_total") or 0
    coverage = (reached / total_c) if total_c else 0.0
    power_score = (8.0 + 4.0 * coverage) if p_ok else max(0.0, 4.0 * coverage)

    kicad = sc.get("kicad") or {}
    erc = (kicad.get("erc") or {}).get("errors")
    drc = (kicad.get("drc") or {}).get("errors")
    intra = int((kicad.get("drc") or {}).get("intra_footprint") or 0)
    if erc is None and drc is None:
        # 未跑 KiCad CLI：不给满分也不重罚（区别于「跑了且 0 错误」）
        erc_n = drc_n = None
        kicad_score = 5.5
        kicad_note = "未执行 KiCad ERC/DRC"
    else:
        erc_n, drc_n = int(erc or 0), int(drc or 0)
        kicad_score = max(0.0, 11.0 - erc_n * 4.0 - drc_n * 3.0)
        kicad_note = "" if erc_n == 0 and drc_n == 0 else "ERC %d / DRC %d" % (erc_n, drc_n)

    deductions = []
    if err:
        deductions.append("网表错误 %d 项（-%0.1f）" % (err, min(12.0, err * 4.0)))
    if warn:
        deductions.append("网表警告 %d 项（-%0.1f）" % (warn, min(12.0, warn * 0.5)))
    if not p_ok:
        deductions.append("通电模拟未通过（可达 %d/%d，-%0.1f）" % (
            reached, total_c, 12.0 - power_score))
    if kicad_note:
        deductions.append("%s（-%0.1f）" % (kicad_note, 11.0 - kicad_score))
    if intra:
        deductions.append("%d 处单封装几何警告（不计分，建议换封装）" % intra)

    total = net_score + power_score + kicad_score
    return {
        "score": round(min(35.0, total), 1), "max": 35,
        "sub": [
            {"name": "网表结构", "score": round(net_score, 1), "max": 12,
             "errors": err, "warnings": warn},
            {"name": "通电模拟", "score": round(power_score, 1), "max": 12,
             "ok": p_ok, "reached": reached, "total": total_c},
            {"name": "ERC / DRC", "score": round(kicad_score, 1), "max": 11,
             "erc_errors": erc, "drc_errors": drc, "note": kicad_note},
        ],
        "deductions": deductions,
        "basis": "自检 + 静态通电模拟 + KiCad ERC/DRC",
    }


def _score_function(design: dict, requirement: str, base: dict,
                    explain_md: str = "") -> dict:
    """维度三：功能实现程度（30 分）。

    功能证据命中率 × 24 + 电源/地回路完备性 6 分。
    证据来源：元件 / 网络 / 需求讲解（与 explainer 的核对表同口径）。
    """
    feats = base["features"]
    audited = {f for f, _ in _feature_audit(design, requirement)}
    if feats:
        hits = {f: (f in audited) for f in feats}
        feat_score = 24.0 * sum(hits.values()) / len(hits)
        missing = [f for f, ok in hits.items() if not ok]
    elif base.get("explicit_features"):
        # 显式空期望 = 调用方声明「不考核功能」，按满分计（空集真值）
        feat_score, hits, missing = 24.0, {}, []
    else:
        # 未识别到明确功能说法：按讲解文档是否生成 + 元件分类数兜底
        cats = set()
        for c in design.get("components", []):
            cats.add(str(c.get("lib", "")))
        feat_score = min(24.0, 4.0 * len(cats))
        hits, missing = {}, []

    nets = design.get("nets", []) or []
    net_names = " ".join(str(n.get("name", "")) for n in nets).upper()
    has_power = bool(re.search(r"VCC|VDD|VIN|VBAT|VBUS|\dV|\+3V3|\+5V|POWER", net_names))
    has_gnd = bool(re.search(r"GND|VSS|AGND|DGND|GROUND", net_names))
    rail_score = (6.0 if has_power and has_gnd else
                  3.0 if has_power or has_gnd else 0.0)

    deductions = []
    if missing:
        deductions.append("功能未落地：%s（-%0.1f）" % (
            "、".join(missing[:8]), 24.0 - feat_score))
    if not (has_power and has_gnd):
        missing_rail = []
        if not has_power:
            missing_rail.append("电源")
        if not has_gnd:
            missing_rail.append("地")
        deductions.append("缺少 %s 网络（-%0.1f）" % (
            "、".join(missing_rail), 6.0 - rail_score))

    total = feat_score + rail_score
    return {
        "score": round(min(30.0, total), 1), "max": 30,
        "sub": [
            {"name": "功能证据覆盖", "score": round(feat_score, 1), "max": 24,
             "hits": sum(hits.values()), "total": len(hits), "missing": missing,
             "audited": sorted(audited)},
            {"name": "电源/地回路", "score": rail_score, "max": 6,
             "power": has_power, "ground": has_gnd},
        ],
        "deductions": deductions,
        "basis": base["feature_source"] + " + 讲解核对表",
    }


def evaluate(design: dict, requirement: str = "", selfcheck: dict | None = None,
             explain_md: str = "", expect_chips=None, expect_features=None,
             weights: dict | None = None) -> dict:
    """对一次设计成品做三维评分，返回完整可解释结果。

    Args:
        design: 设计 JSON（含 components / nets）
        requirement: 用户需求原文（自动基准来源）
        selfcheck: assemble_result 中的 selfcheck 字典
        explain_md: 讲解文档（预留，功能判定已走 _feature_audit）
        expect_chips / expect_features: 显式期望（对标 / 压测模式）

    Returns:
        dict: total / grade / grade_label / dimensions / deductions / summary
    """
    design = design or {}
    base = _expected(design, requirement, expect_chips, expect_features)
    sel = _score_selection(design, requirement, base)
    wir = _score_wiring(selfcheck or {})
    fun = _score_function(design, requirement, base, explain_md)

    # 权重可校准：默认 35/35/30；传入自定义权重时归一化到 100。
    w = default_weights()
    if weights:
        for k in ("selection", "wiring", "function"):
            if k in weights:
                try:
                    w[k] = max(0.0, float(weights[k]))
                except (TypeError, ValueError):
                    pass
    wsum = sum(w.values()) or 100.0
    w = {k: round(v * 100.0 / wsum, 2) for k, v in w.items()}
    total = round(
        sel["score"] / sel["max"] * w["selection"]
        + wir["score"] / wir["max"] * w["wiring"]
        + fun["score"] / fun["max"] * w["function"], 1)
    letter, label = _grade(total)
    all_deductions = (
        ["【元件】" + d for d in sel["deductions"]]
        + ["【连线】" + d for d in wir["deductions"]]
        + ["【功能】" + d for d in fun["deductions"]]
    )
    summary = ("综合 %0.1f / 100（%s · %s）：元件 %0.1f/35，连线 %0.1f/35，功能 %0.1f/30"
               % (total, letter, label, sel["score"], wir["score"], fun["score"]))
    return {
        "total": total,
        "grade": letter,
        "grade_label": label,
        "dimensions": {
            "selection": sel,
            "wiring": wir,
            "function": fun,
        },
        "deductions": all_deductions,
        "summary": summary,
        "mode": "explicit" if (expect_chips is not None or expect_features is not None) else "auto",
        "weights": w,
    }


def to_markdown(ev: dict) -> str:
    """评分结果 → Markdown，写入工程包 / 讲解文档。"""
    dims = ev["dimensions"]
    lines = [
        "## 设计质量评分：%0.1f / 100（%s · %s）" % (
            ev["total"], ev["grade"], ev["grade_label"]),
        "",
        ev["summary"],
        "",
        "| 维度 | 得分 | 基准 |",
        "|---|---:|---|",
    ]
    for key, name in (("selection", "元件选取正确性"), ("wiring", "连线正确性"),
                      ("function", "功能实现程度")):
        d = dims[key]
        lines.append("| %s | %0.1f / %d | %s |" % (name, d["score"], d["max"], d["basis"]))
    lines += ["", "### 扣分与待改进", ""]
    if ev["deductions"]:
        lines += ["- " + d for d in ev["deductions"]]
    else:
        lines.append("- 无扣分项，三项均达标。")
    lines.append("")
    lines.append("> 评分为静态规则评价（型号保真 / 网表 / 通电模拟 / ERC-DRC / 功能证据），"
                 "不替代 SI/PI 仿真与工程审核。")
    return "\n".join(lines)

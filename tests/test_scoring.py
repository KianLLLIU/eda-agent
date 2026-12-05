# -*- coding: utf-8 -*-
"""绘图评价系统单元测试（v3.0）。

覆盖：三维打分边界、双模式基准、扣分可解释性、等级划分。
运行：python tests/test_scoring.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.reports.scoring import evaluate, to_markdown  # noqa: E402


def _design(chips, refs=None, nets=None):
    comps = []
    for i, v in enumerate(chips):
        refs = refs or []
        comps.append({"ref": refs[i] if i < len(refs) else "U%d" % (i + 1),
                      "value": v, "symbol": v, "lib": "TestLib",
                      "lib_id": "TestLib:" + v, "footprint": "F:" + v})
    return {"components": comps, "nets": nets or []}


def _selfcheck(ok=True, err=0, warn=0, erc=0, drc=0, reached=None, total=None):
    return {
        "error_count": err, "warning_count": warn,
        "power_on": {"ok": ok, "components_reached": reached or 10,
                     "components_total": total or 10},
        "kicad": {"erc": {"errors": erc}, "drc": {"errors": drc}},
    }


def test_full_score():
    d = _design(["STM32F103C8T6", "LM358", "AMS1117-3.3"],
                nets=[{"name": "VCC_3V3", "connections": []},
                      {"name": "GND", "connections": []}])
    ev = evaluate(d, "用 STM32F103C8T6、LM358 和 AMS1117-3.3 做信号采集",
                  _selfcheck(), expect_chips=["STM32F103C8T6", "LM358", "AMS1117-3.3"],
                  expect_features=[])
    assert ev["total"] == 100.0, ev
    assert ev["grade"] == "S"
    assert all(x["score"] == x["max"] for x in ev["dimensions"].values())
    print("PASS test_full_score")


def test_missing_chip_and_bad_wiring():
    d = _design(["LM358"])
    ev = evaluate(d, "用 STM32F103C8T6 和 LM358 做采集",
                  _selfcheck(ok=False, err=2, warn=1, erc=1, drc=2, reached=3, total=10),
                  expect_chips=["STM32F103C8T6", "LM358"], expect_features=["AD采集"])
    sel = ev["dimensions"]["selection"]
    wir = ev["dimensions"]["wiring"]
    assert sel["sub"][0]["hits"] == 1 and sel["sub"][0]["score"] == 10.0
    assert wir["score"] < 20, wir
    assert any("点名型号缺失" in d for d in ev["deductions"])
    assert any("通电模拟" in d for d in ev["deductions"])
    assert ev["grade"] in ("D", "E"), ev
    print("PASS test_missing_chip_and_bad_wiring  total=%.1f" % ev["total"])


def test_duplicate_ref_and_placeholder():
    d = _design(["R", "R", "UNKNOWN"], refs=["R1", "R1", "R2"])
    ev = evaluate(d, "做一个电路", _selfcheck(), expect_chips=[], expect_features=[])
    sel = ev["dimensions"]["selection"]
    assert sel["sub"][2]["duplicates"] == ["R1"]
    assert sel["sub"][1]["placeholders"] == ["R2"]
    assert sel["sub"][2]["score"] < 5 and sel["sub"][1]["score"] < 10
    assert sel["score"] < 35
    print("PASS test_duplicate_ref_and_placeholder")


def test_auto_basis():
    d = _design(["LM393", "LED", "R"],
                nets=[{"name": "VCC_5V", "connections": []}, {"name": "GND", "connections": []}])
    ev = evaluate(d, "用 LM393 比较器做阈值比较报警，LED 指示", _selfcheck())
    assert ev["mode"] == "auto"
    assert ev["dimensions"]["selection"]["basis"].startswith("需求自动抽取")
    assert ev["dimensions"]["function"]["score"] > 0
    print("PASS test_auto_basis  total=%.1f" % ev["total"])


def test_no_kicad_not_full_penalty():
    d = _design(["LM358"])
    sc = {"error_count": 0, "warning_count": 0,
          "power_on": {"ok": True, "components_reached": 1, "components_total": 1},
          "kicad": {}}
    ev = evaluate(d, "", sc, expect_chips=[], expect_features=[])
    wir = ev["dimensions"]["wiring"]
    assert wir["score"] == 29.5, wir   # 未跑 ERC/DRC 只给 5.5/11，但不重罚
    print("PASS test_no_kicad_not_full_penalty  wiring=%.1f" % wir["score"])


def test_markdown_render():
    ev = evaluate(_design(["LM358"]), "", _selfcheck(), [], [])
    md = to_markdown(ev)
    assert "设计质量评分" in md and "元件选取正确性" in md and "扣分与待改进" in md
    print("PASS test_markdown_render")


if __name__ == "__main__":
    test_full_score()
    test_missing_chip_and_bad_wiring()
    test_duplicate_ref_and_placeholder()
    test_auto_basis()
    test_no_kicad_not_full_penalty()
    test_markdown_render()
    print("\nALL SCORING TESTS PASSED")

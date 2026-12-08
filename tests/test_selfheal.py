# -*- coding: utf-8 -*-
"""v3.9 单测：电气自愈闭环（selfcheck 失败 → 结构化诊断 → LLM 修复 → 复检）。

运行：
    python tests/test_selfheal.py
"""
import json
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from backend.agent import pipeline  # noqa: E402
from backend.agent.llm import LLMError  # noqa: E402
from backend.agent.selfcheck import check_netlist, simulate_power_on  # noqa: E402


def _load_broken_blink():
    """led_blink 模板删掉 VCC/GND 网络 → IC_NO_POWER / IC_NO_GROUND / 通电失败。"""
    base = os.path.join(pipeline.config.TEMPLATE_DIR, "led_blink.json")
    d = json.load(open(base, encoding="utf-8"))
    broken = json.loads(json.dumps(d, ensure_ascii=False))
    broken["nets"] = [n for n in broken["nets"]
                      if n.get("name") not in ("VCC", "GND")]
    return d, broken


class FakeClient:
    """可编程 LLM 假件：按序返回响应或抛异常，记录每次调用。"""

    def __init__(self, responses=None, available=True):
        self.responses = list(responses or [])
        self.calls = []
        self.available = available
        self.mode = "fake"

    def chat_json(self, messages, temperature=0.1, retries=2, json_mode=True):
        self.calls.append(messages)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)


REQ = "做一个 LED 闪烁电路"


class SelfHealTest(unittest.TestCase):
    def setUp(self):
        self.good, self.broken = _load_broken_blink()
        # 确认坏设计确实触发自愈条件
        issues = check_netlist(self.broken)
        power = simulate_power_on(self.broken)
        self.assertTrue(pipeline._heal_trigger(issues, power),
                        "前置条件：坏设计应触发自愈")
        # 好设计不应触发
        self.assertFalse(pipeline._heal_trigger(
            check_netlist(self.good), simulate_power_on(self.good)))

    def test_heal_accepts_fix(self):
        """修复轮返回更好的设计 → 接受，mode 带自愈标记。"""
        fake = FakeClient([self.good])
        with mock.patch.object(pipeline, "LLMClient", return_value=fake):
            design, suffix, trace = pipeline.electrical_selfheal(self.broken, REQ)
        self.assertEqual(suffix, "(电气自愈1)")
        self.assertEqual(design["nets"], self.good["nets"])
        self.assertEqual(len(trace), 1)
        self.assertTrue(trace[0]["accepted"])
        self.assertLess(trace[0]["score_after"], trace[0]["score_before"])

    def test_heal_rejects_worse(self):
        """修复轮返回更差的设计 → 拒绝，保留原样，如实记录。"""
        worse = json.loads(json.dumps(self.broken, ensure_ascii=False))
        # 再删掉 XTAL1 网络，分数只会更差
        worse["nets"] = [n for n in worse["nets"] if n.get("name") != "XTAL1"]
        fake = FakeClient([worse, LLMError("第二轮失败")])
        with mock.patch.object(pipeline, "LLMClient", return_value=fake):
            design, suffix, trace = pipeline.electrical_selfheal(self.broken, REQ)
        self.assertEqual(suffix, "")
        self.assertEqual(design, self.broken)
        self.assertFalse(trace[0]["accepted"])
        self.assertEqual(trace[1].get("reason"), "llm_or_validate_failed")

    def test_heal_stops_when_clean(self):
        """一轮修干净后不再消耗第二轮。"""
        fake = FakeClient([self.good, self.good])
        with mock.patch.object(pipeline, "LLMClient", return_value=fake):
            design, suffix, trace = pipeline.electrical_selfheal(self.broken, REQ)
        self.assertEqual(len(fake.calls), 1, "清零后应提前结束")
        self.assertEqual(len(trace), 1)

    def test_disabled_by_env(self):
        """EDA_AI_SELFHEAL=0 时不触发，LLM 不被调用。"""
        fake = FakeClient([self.good])
        with mock.patch.object(pipeline, "LLMClient", return_value=fake), \
             mock.patch.dict(os.environ, {"EDA_AI_SELFHEAL": "0"}):
            design, suffix, trace = pipeline.electrical_selfheal(self.broken, REQ)
        self.assertEqual((suffix, trace), ("", []))
        self.assertEqual(design, self.broken)
        self.assertEqual(fake.calls, [])

    def test_llm_unavailable_passthrough(self):
        """无 LLM 时不自愈（模板/离线环境行为不变）。"""
        fake = FakeClient(available=False)
        with mock.patch.object(pipeline, "LLMClient", return_value=fake):
            design, suffix, trace = pipeline.electrical_selfheal(self.broken, REQ)
        self.assertEqual((suffix, trace, design), ("", [], self.broken))
        self.assertEqual(fake.calls, [])

    def test_rule_fixable_not_rerouted_to_llm(self):
        """PIN_IN_TWO_NETS / NO_GROUND 属于 selfcheck.auto_fix 职责，自愈不抢。"""
        d = json.loads(json.dumps(self.good, ensure_ascii=False))
        # 制造跨网引脚：把 U1 的一个已接 VCC 的引脚再塞进 XTAL1（模拟历史脏数据）
        vcc_pins = {c["ref"] + "." + str(c["pin"]) for c in
                    next(n for n in d["nets"] if n["name"] == "VCC")["connections"]}
        ref, pin = next(iter(vcc_pins)).split(".")
        next(n for n in d["nets"] if n["name"] == "XTAL1")["connections"].append(
            {"ref": ref, "pin": pin})
        issues = check_netlist(d)
        self.assertTrue(any(i.code == "PIN_IN_TWO_NETS" for i in issues))
        fake = FakeClient([self.good])
        with mock.patch.object(pipeline, "LLMClient", return_value=fake):
            design, suffix, trace = pipeline.electrical_selfheal(d, REQ)
        self.assertEqual(fake.calls, [], "纯规则可修问题不应触发 LLM 自愈")
        self.assertEqual((suffix, trace), ("", []))

    def test_wrapper_template_mode_skips_heal(self):
        """模板模式（含降级）不走自愈，接口保持 (design, mode, [])。"""
        fake = FakeClient([self.good])
        with mock.patch.object(pipeline, "LLMClient", return_value=fake):
            design, mode, trace = pipeline.generate_design_selfhealed(
                "画一个 LED 闪烁电路", use_llm=False)
        self.assertEqual(mode, "template")
        self.assertEqual(trace, [])
        self.assertEqual(fake.calls, [])

    def test_wrapper_llm_mode_full_chain(self):
        """LLM 模式全链路：生成坏 → 自愈修好 → mode 拼接正确。"""
        fake = FakeClient([self.broken, self.good])  # 第一次生成坏，自愈轮修好
        with mock.patch.object(pipeline, "LLMClient", return_value=fake):
            design, mode, trace = pipeline.generate_design_selfhealed(
                REQ, use_llm=True)
        self.assertIn("llm", mode)
        self.assertIn("电气自愈", mode)
        self.assertEqual(len(trace), 1)
        self.assertTrue(trace[0]["accepted"])
        self.assertEqual(len(fake.calls), 2)

    def test_trace_shape(self):
        """trace 结构稳定，供前端/报告消费。"""
        fake = FakeClient([self.good])
        with mock.patch.object(pipeline, "LLMClient", return_value=fake):
            _, _, trace = pipeline.electrical_selfheal(self.broken, REQ)
        t = trace[0]
        for key in ("round", "accepted", "score_before", "score_after", "trigger"):
            self.assertIn(key, t)
        self.assertIn("IC_NO_POWER", t["trigger"])
        self.assertIn("POWER_ON_FAIL", t["trigger"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

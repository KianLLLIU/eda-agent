# -*- coding: utf-8 -*-
"""本地小模型路由单元测试（v3.1）。

运行：
    python tests/test_local_model.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.agent.local_model import LocalRouter, parse_json  # noqa: E402


class LocalRouterTest(unittest.TestCase):
    def test_parse_json(self):
        self.assertEqual(parse_json('{"chips":["A"]}')["chips"], ["A"])
        self.assertEqual(parse_json('前缀 {"chips":["B"]} 后缀')["chips"], ["B"])
        self.assertIsNone(parse_json("not json"))

    def test_disabled_returns_none(self):
        old = os.environ.pop("EDA_AGENT_USE_LOCAL_MODEL", None)
        try:
            router = LocalRouter()
            self.assertFalse(router.enabled)
            self.assertIsNone(router.predict("extract_chips", "DS18B20"))
        finally:
            if old is not None:
                os.environ["EDA_AGENT_USE_LOCAL_MODEL"] = old

    def test_high_confidence_accepted(self):
        router = LocalRouter(predict_fn=lambda task, text: ({"chips": ["DS18B20"]}, 0.92))
        self.assertEqual(router.extract_chips("用 DS18B20 测温"), ["DS18B20"])

    def test_low_confidence_rejected(self):
        router = LocalRouter(predict_fn=lambda task, text: ({"chips": ["DS18B20"]}, 0.5))
        self.assertEqual(router.extract_chips("用 DS18B20 测温"), [])

    def test_empty_result_downgraded(self):
        router = LocalRouter(predict_fn=lambda task, text: ({"chips": []}, 1.0))
        pred = router.predict("extract_chips", "随便聊聊")
        self.assertFalse(pred["accepted"])
        self.assertLess(pred["confidence"], 0.75)


if __name__ == "__main__":
    unittest.main(verbosity=2)

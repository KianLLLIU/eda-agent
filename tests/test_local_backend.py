# -*- coding: utf-8 -*-
"""本地模型后端单测（v3.4）：加载失败回退、门控、状态上报。

不依赖 torch/transformers —— 没装依赖的机器上（比如 CI）必须也能过：
后端加载失败要安静回退成 None，而不是把主流程带崩。
"""
from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from backend.agent import local_model as lm  # noqa: E402


class BackendFallbackTest(unittest.TestCase):
    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in
                       ("EDA_AGENT_USE_LOCAL_MODEL", "EDA_AGENT_LOCAL_MODEL_DIR",
                        "EDA_AGENT_LOCAL_BASE", "EDA_AGENT_LOCAL_THRESHOLD")}

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_no_adapter_falls_back(self):
        os.environ["EDA_AGENT_USE_LOCAL_MODEL"] = "1"
        os.environ.pop("EDA_AGENT_LOCAL_MODEL_DIR", None)
        r = lm.LocalRouter()
        self.assertIsNone(r.backend())
        self.assertIsNone(r.predict("extract_chips", "用 STM32F103 做最小系统"))
        st = r.status()
        self.assertIn(st["backend"], ("none", "llama_cpp", "predict_fn"))

    def test_missing_dir_does_not_raise(self):
        os.environ["EDA_AGENT_USE_LOCAL_MODEL"] = "1"
        os.environ["EDA_AGENT_LOCAL_MODEL_DIR"] = r"E:/no/such/adapter"
        r = lm.LocalRouter()
        self.assertIsNone(r.backend())
        self.assertIsNone(r.predict("classify_intent", "做一个 LED 闪烁电路"))

    def test_backend_load_reports_error(self):
        be = lm.TransformersBackend(adapter_dir=r"E:/no/such/adapter")
        self.assertFalse(be.ready)
        self.assertFalse(be.load())
        self.assertTrue(be.error or not be.ready)

    def test_disabled_by_default(self):
        os.environ.pop("EDA_AGENT_USE_LOCAL_MODEL", None)
        r = lm.LocalRouter()
        self.assertFalse(r.enabled)
        self.assertIsNone(r.predict("extract_chips", "LM2596 降压"))

    def test_predict_fn_path(self):
        os.environ["EDA_AGENT_USE_LOCAL_MODEL"] = "1"

        def fake(task, text):
            if task == "extract_chips":
                return {"chips": ["LM2596"]}, 0.95
            if task == "classify_intent":
                return {"intent": "generate"}, 0.93
            return {"features": ["降压"]}, 0.9

        r = lm.LocalRouter(predict_fn=fake)
        self.assertEqual(r.extract_chips("用 LM2596 把 12V 降到 5V"), ["LM2596"])
        self.assertEqual(r.classify_intent("做一个电源板"), "generate")
        self.assertEqual(r.classify_features("需要降压"), ["降压"])
        self.assertEqual(r.status()["backend"], "predict_fn")

    def test_threshold_env(self):
        os.environ["EDA_AGENT_USE_LOCAL_MODEL"] = "1"
        os.environ["EDA_AGENT_LOCAL_THRESHOLD"] = "0.95"
        r = lm.LocalRouter(predict_fn=lambda t, x: ({"chips": ["R1"]}, 0.9))
        self.assertEqual(r.threshold, 0.95)
        self.assertEqual(r.extract_chips("R1"), [])  # 0.9 < 0.95 被拒

    def test_status_endpoint(self):
        """接口层：模型没装/没配置时必须正常返回状态，而不是 500。"""
        from fastapi.testclient import TestClient

        from backend.main import app

        c = TestClient(app)
        r = c.get("/api/local-model")
        self.assertEqual(r.status_code, 200, r.text[:200])
        d = r.json()
        for k in ("enabled", "backend", "threshold", "loaded"):
            self.assertIn(k, d)
        self.assertIn("error", d)

    def test_parse_json_variants(self):
        self.assertEqual(lm.parse_json('{"a":1}'), {"a": 1})
        self.assertEqual(lm.parse_json('```json\n{"a":2}\n```'), {"a": 2})
        self.assertEqual(lm.parse_json('废话 {"a":3} 收尾'), {"a": 3})
        self.assertIsNone(lm.parse_json("[]"))
        self.assertIsNone(lm.parse_json("not json"))


if __name__ == "__main__":
    unittest.main(verbosity=2)

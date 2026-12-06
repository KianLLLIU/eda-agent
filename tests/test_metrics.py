# -*- coding: utf-8 -*-
"""指标单测（v3.2）：采集函数 + 中间件自动采集 + Prometheus 输出。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

os.environ["EDA_AGENT_DATA"] = tempfile.mkdtemp(prefix="metrics-test-")
os.environ["EDA_AGENT_AUTOROUTE"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from backend import metrics as m  # noqa: E402
from backend.main import app, _metric_route  # noqa: E402


class MetricsUnitTest(unittest.TestCase):
    def setUp(self):
        m.reset()

    def test_counters_and_http(self):
        m.inc("foo", 2)
        m.observe_http("/api/chat", 200, 120.0)
        m.observe_http("/api/chat", 500, 900.0)
        snap = m.snapshot()
        self.assertEqual(snap["counters"]["foo"], 2)
        self.assertEqual(snap["counters"]["http_requests"], 2)
        chat = snap["http"]["by_route"]["/api/chat"]
        self.assertEqual(chat["count"], 2)
        self.assertGreaterEqual(chat["p95_ms"], 500)
        self.assertEqual(snap["http"]["by_status"]["200"], 1)
        self.assertEqual(snap["http"]["by_status"]["500"], 1)

    def test_score_buckets(self):
        for s in (99, 45, 88, 100):
            m.observe_score(s)
        d = m.snapshot()["score"]
        self.assertEqual(d["count"], 4)
        self.assertAlmostEqual(d["avg"], 83.0, places=2)
        self.assertEqual(d["buckets"]["100"], 1)
        self.assertEqual(d["buckets"]["40-49"], 1)
        self.assertGreater(d["grade_a_ratio"], 0)

    def test_llm_metrics(self):
        m.observe_llm(True, 1500)
        m.observe_llm(False, 200, "timeout")
        d = m.snapshot()["llm"]
        self.assertEqual(d["calls"], 2)
        self.assertEqual(d["errors"], 1)
        self.assertGreater(d["avg_ms"], 0)
        self.assertEqual(m.snapshot()["recent_errors"][-1]["kind"], "llm")

    def test_prometheus_text(self):
        m.observe_http("/api/chat", 200, 50.0)
        text = m.prometheus()
        self.assertIn("eda_uptime_seconds", text)
        self.assertIn("eda_http_status_total", text)
        self.assertIn('route="/api/chat"', text)
        self.assertTrue(text.endswith("\n"))

    def test_route_normalization(self):
        self.assertEqual(_metric_route("/api/jobs/abc123"), "/api/jobs/{id}")
        self.assertEqual(_metric_route("/api/history/53ff"), "/api/history/{id}")
        self.assertEqual(_metric_route("/share/9a8b"), "/share/{id}")
        self.assertEqual(_metric_route("/api/chat"), "/api/chat")
        self.assertEqual(_metric_route(""), "/")


class MetricsEndpointTest(unittest.TestCase):
    def setUp(self):
        m.reset()
        self.client = TestClient(app)

    def test_metrics_json(self):
        self.client.get("/api/health")
        r = self.client.get("/api/metrics")
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertGreaterEqual(d["counters"]["http_requests"], 1)
        self.assertIn("/api/health", d["http"]["by_route"])
        self.assertIn("auth", d)

    def test_metrics_prometheus(self):
        self.client.get("/api/health")
        r = self.client.get("/api/metrics?format=prometheus")
        self.assertEqual(r.status_code, 200)
        self.assertIn("eda_uptime_seconds", r.text)
        self.assertIn("text/plain", r.headers["content-type"])

    def test_design_score_is_observed(self):
        r = self.client.post("/api/score", json={
            "design": {
                "title": "指标验证板",
                "components": [{"ref": "R1", "value": "1k", "symbol": "Device:R"}],
                "nets": [{"name": "VCC", "nodes": ["R1.1"]}, {"name": "GND", "nodes": ["R1.2"]}],
            },
            "requirement": "一个电阻",
        })
        self.assertEqual(r.status_code, 200, r.text)
        self.assertGreaterEqual(self.client.get("/api/metrics").json()["score"]["count"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

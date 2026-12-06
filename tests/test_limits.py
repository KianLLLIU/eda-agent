# -*- coding: utf-8 -*-
"""限流与配额单测（v3.3）。

时间相关逻辑不 sleep，直接传 now 参数推进窗口 —— 否则测试要么慢，要么不稳定。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_TMP = tempfile.mkdtemp(prefix="limits-test-")
os.environ["EDA_AGENT_DATA"] = _TMP
os.environ["EDA_AGENT_AUTOROUTE"] = "0"
os.environ["EDA_AGENT_RATE_PER_MIN"] = "5"
os.environ["EDA_AGENT_WRITE_RATE_PER_MIN"] = "2"
os.environ["EDA_AGENT_DAILY_DESIGN_QUOTA"] = "2"

from fastapi.testclient import TestClient  # noqa: E402

from backend import config, limits  # noqa: E402
from backend.main import app  # noqa: E402


class SlidingWindowTest(unittest.TestCase):
    def setUp(self):
        limits._WINDOW.clear()
        config.USER_DATA_DIR = _TMP

    def test_read_limit_and_retry_after(self):
        t = 1000.0
        for i in range(5):
            ok, remaining, _ = limits.hit("u1", "read", now=t + i * 0.1)
            self.assertTrue(ok, i)
        ok, remaining, retry = limits.hit("u1", "read", now=t + 1.0)
        self.assertFalse(ok)
        self.assertEqual(remaining, 0)
        self.assertGreater(retry, 0)

    def test_window_rolls(self):
        t = 2000.0
        for i in range(5):
            limits.hit("u2", "read", now=t)
        self.assertFalse(limits.hit("u2", "read", now=t + 1)[0])
        # 61 秒后窗口滚过，名额恢复
        self.assertTrue(limits.hit("u2", "read", now=t + 61)[0])

    def test_write_limit_tighter(self):
        t = 3000.0
        self.assertTrue(limits.hit("u3", "write", now=t)[0])
        self.assertTrue(limits.hit("u3", "write", now=t + 1)[0])
        self.assertFalse(limits.hit("u3", "write", now=t + 2)[0])
        # 读的限制与写互不影响
        self.assertTrue(limits.hit("u3", "read", now=t + 2)[0])

    def test_identities_isolated(self):
        t = 4000.0
        for i in range(5):
            limits.hit("a", "read", now=t)
        self.assertFalse(limits.hit("a", "read", now=t)[0])
        self.assertTrue(limits.hit("b", "read", now=t)[0])

    def test_usage_report(self):
        import time as _t
        t = _t.time()          # usage() 用真实时间裁剪窗口，这里必须对齐
        limits.hit("u4", "read", now=t)
        u = limits.usage("u4", "read")
        self.assertEqual(u["used"], 1)
        self.assertEqual(u["remaining"], 4)


class DailyQuotaTest(unittest.TestCase):
    def setUp(self):
        config.USER_DATA_DIR = _TMP
        p = os.path.join(_TMP, "quotas.json")
        if os.path.isfile(p):
            os.remove(p)

    def test_consume_until_exhausted(self):
        ok1, st1 = limits.consume_design("alice")
        self.assertTrue(ok1)
        self.assertEqual(st1["used"], 1)
        ok2, st2 = limits.consume_design("alice")
        self.assertTrue(ok2)
        self.assertEqual(st2["used"], 2)
        ok3, st3 = limits.consume_design("alice")
        self.assertFalse(ok3)
        self.assertEqual(st3["remaining"], 0)

    def test_persisted_across_instances(self):
        limits.consume_design("bob")
        with open(os.path.join(_TMP, "quotas.json"), "r", encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["counts"]["bob"], 1)
        st = limits.quota_status("bob")
        self.assertEqual(st["used"], 1)

    def test_day_rollover_resets(self):
        limits.consume_design("carol")
        p = os.path.join(_TMP, "quotas.json")
        data = json.load(open(p, encoding="utf-8"))
        data["date"] = "2000-01-01"
        json.dump(data, open(p, "w", encoding="utf-8"))
        st = limits.quota_status("carol")
        self.assertEqual(st["used"], 0)
        self.assertNotEqual(st["date"], "2000-01-01")

    def test_reset(self):
        limits.consume_design("dave")
        limits.reset_quota("dave")
        self.assertEqual(limits.quota_status("dave")["used"], 0)
        limits.consume_design("dave")
        limits.reset_quota(None)
        self.assertEqual(limits.quota_status("dave")["used"], 0)


class RateLimitEndpointTest(unittest.TestCase):
    def setUp(self):
        limits._WINDOW.clear()
        config.USER_DATA_DIR = _TMP
        self.client = TestClient(app)

    def test_read_limit_returns_429(self):
        codes = [self.client.get("/api/health").status_code for _ in range(6)]
        self.assertIn(429, codes, codes)
        last = self.client.get("/api/health")
        self.assertEqual(last.status_code, 429)
        self.assertIn("Retry-After", last.headers)

    def test_limits_endpoint(self):
        limits._WINDOW.clear()
        d = self.client.get("/api/limits").json()
        self.assertIn("config", d)
        self.assertIn("quota", d)
        self.assertEqual(d["config"]["read_per_min"], 5)

    def test_quota_blocks_design(self):
        limits._WINDOW.clear()
        limits.reset_quota(None)
        # 这个用例只验配额：把写的限流调高、配额收到 1，两次请求就能说明问题
        old_w, old_q = limits._WRITE_PER_MIN, limits._DAILY_QUOTA
        limits._WRITE_PER_MIN, limits._DAILY_QUOTA = 1000, 1
        self.addCleanup(setattr, limits, "_WRITE_PER_MIN", old_w)
        self.addCleanup(setattr, limits, "_DAILY_QUOTA", old_q)
        body = {"requirement": "一个 LED 闪烁电路", "use_llm": False}
        first = self.client.post("/api/design", json=body)
        self.assertEqual(first.status_code, 200, first.text[:200])
        second = self.client.post("/api/design", json=body)
        self.assertEqual(second.status_code, 429)
        self.assertIn("配额", second.json()["detail"])
        # 配额只统计生成，阅读类接口不受影响
        self.assertIn(self.client.get("/api/limits").status_code, (200, 429))


if __name__ == "__main__":
    unittest.main(verbosity=2)

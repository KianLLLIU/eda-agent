# -*- coding: utf-8 -*-
"""批量预算与断点续跑单测（v3.6）。

三条不变量（都在这里钉住）：
  1. 预算不足 → 整单拒绝，且**一次都不扣**；
  2. 条目失败/取消 → 配额**自动返还**，且同一 job 只返一次（重启后也不重复退）；
  3. 断点续跑只重提失败项，成功项不重跑，子批次 parent 指回原批次、工程名保持原序号。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_TMP = tempfile.mkdtemp(prefix="budget-test-")
_OUT = tempfile.mkdtemp(prefix="budget-out-")
os.environ["EDA_AGENT_DATA"] = _TMP
os.environ["EDA_AGENT_OUTPUT"] = _OUT
os.environ["EDA_AGENT_AUTOROUTE"] = "0"
os.environ["EDA_AGENT_DAILY_DESIGN_QUOTA"] = "10"

from backend import batch, config, limits  # noqa: E402
from backend.jobs import Job, job_manager  # noqa: E402


def tearDownModule():
    try:
        job_manager.executor.shutdown(wait=False, cancel_futures=True)
    except Exception:  # noqa: BLE001
        pass


class FakeJobs:
    """把 submit 换成立即返回的假任务，并记录提交内容供断言。"""

    def __init__(self, case: unittest.TestCase):
        self.submitted = []
        self._orig = job_manager.submit
        case.addCleanup(setattr, job_manager, "submit", self._orig)
        self._case = case

    def install(self):
        def fake_submit(payload, kind="design", idempotency_key=None):
            job = Job(id=uuid.uuid4().hex[:10], kind=kind, payload=dict(payload))
            with job_manager.lock:
                job_manager.jobs[job.id] = job
            self.submitted.append(payload)
            return job, False
        job_manager.submit = fake_submit

    def set_status(self, job_id, status, score=None):
        with job_manager.lock:
            job = job_manager.jobs[job_id]
            job.status = status
            job.started_at = job.started_at or 1.0
            job.finished_at = 2.0
            if status == "succeeded":
                job.result = {"result": {
                    "evaluation": {"total": score if score is not None else 90.0, "grade": "S"},
                    "design": {"components": [{"ref": "R1"}]}, "mode": "llm",
                    "download_zip": ""}}


class BudgetTest(unittest.TestCase):
    def setUp(self):
        config.USER_DATA_DIR = _TMP
        config.OUTPUT_DIR = _OUT
        limits.reset_quota(None)
        limits._WINDOW.clear()
        p = os.path.join(_TMP, "batches.json")
        if os.path.isfile(p):
            os.remove(p)
        with job_manager.lock:
            job_manager.jobs.clear()
        self.fj = FakeJobs(self)
        self.fj.install()

    # -- 1. 预算 --
    def test_budget_smaller_than_items_rejected(self):
        limits._DAILY_QUOTA = 10
        used0 = limits.quota_status("u")["used"]
        with self.assertRaises(ValueError) as ctx:
            batch.create_batch(["板A", "板B", "板C"], "u", budget=2)
        self.assertIn("预算", str(ctx.exception))
        self.assertEqual(limits.quota_status("u")["used"], used0)
        self.assertEqual(self.fj.submitted, [])

    def test_quota_charged_exactly_once(self):
        """v3.6 修的 bug：提交扣一次、chat 生成又扣一次 → 批量白扣一半额度。"""
        limits._DAILY_QUOTA = 10
        batch.create_batch(["板A", "板B", "板C"], "u")
        self.assertEqual(limits.quota_status("u")["used"], 3)
        # 每个 job 的 payload 都必须带 quota_prepaid，否则生成分支会二次扣
        self.assertTrue(all(p.get("quota_prepaid") for p in self.fj.submitted))

    def test_budget_equal_items_ok(self):
        limits._DAILY_QUOTA = 10
        info = batch.create_batch(["板A", "板B"], "u", budget=2)
        self.assertEqual(info["total"], 2)
        self.assertEqual(info["budget"]["reserved"], 2)
        self.assertEqual(limits.quota_status("u")["used"], 2)

    def test_quota_below_budget_rejected(self):
        limits._DAILY_QUOTA = 2
        limits.reset_quota(None)
        with self.assertRaises(ValueError) as ctx:
            batch.create_batch(["板A", "板B", "板C"], "u")
        self.assertIn("配额不足", str(ctx.exception))
        self.assertEqual(limits.quota_status("u")["used"], 0)

    # -- 2. 失败返还 --
    def test_failed_item_refunds_once(self):
        limits._DAILY_QUOTA = 10
        info = batch.create_batch(["板A", "板B"], "u")
        bid = info["id"]
        self.assertEqual(limits.quota_status("u")["used"], 2)

        jid = info["items"][0]["job_id"]
        self.fj.set_status(jid, "failed")
        self.fj.set_status(info["items"][1]["job_id"], "succeeded", 88)

        budget = batch.budget_view(bid)
        self.assertEqual(budget["reserved"], 2)
        self.assertEqual(budget["refunded"], 1)
        self.assertEqual(budget["consumed"], 1)
        self.assertEqual(limits.quota_status("u")["used"], 1)

        # 重复调用不重复退
        again = batch.budget_view(bid)
        self.assertEqual(again["refunded"], 1)
        self.assertEqual(limits.quota_status("u")["used"], 1)

    def test_cancelled_item_refunds(self):
        limits._DAILY_QUOTA = 10
        info = batch.create_batch(["板X"], "u")
        self.fj.set_status(info["items"][0]["job_id"], "cancelled")
        self.assertEqual(batch.budget_view(info["id"])["refunded"], 1)
        self.assertEqual(limits.quota_status("u")["used"], 0)

    # -- 3. 断点续跑 --
    def test_retry_only_failed_items(self):
        limits._DAILY_QUOTA = 10
        info = batch.create_batch(["板A", "板B", "板C"], "u")
        bid = info["id"]
        self.fj.set_status(info["items"][0]["job_id"], "succeeded", 95)
        self.fj.set_status(info["items"][1]["job_id"], "failed")
        self.fj.set_status(info["items"][2]["job_id"], "failed")

        child = batch.retry_batch(bid, which="failed")
        self.assertEqual(child["total"], 2)              # 只补两条失败
        self.assertEqual(child["parent"], bid)
        self.assertEqual(child["origin_items"], [2, 3])
        # 工程名保持原序号
        names = [p["project_name"] for p in self.fj.submitted[-2:]]
        self.assertEqual(names, ["batch_02", "batch_03"])
        # 失败已返还 2 次，重跑又预扣 2 次 → 净额 = 3 - 2 + 2 = 3
        self.assertEqual(limits.quota_status("u")["used"], 3)

    def test_retry_no_failed_raises(self):
        limits._DAILY_QUOTA = 10
        info = batch.create_batch(["板A"], "u")
        self.fj.set_status(info["items"][0]["job_id"], "succeeded", 90)
        batch.budget_view(info["id"])      # 触发对账
        with self.assertRaises(ValueError):
            batch.retry_batch(info["id"], which="failed")

    def test_retry_pending_covers_restart_interruption(self):
        """进程重启后 ACTIVE 会被标 failed，这类「中断」也要能被续跑覆盖。"""
        limits._DAILY_QUOTA = 10
        info = batch.create_batch(["板A", "板B"], "u")
        self.fj.set_status(info["items"][0]["job_id"], "failed")
        self.fj.set_status(info["items"][1]["job_id"], "queued")
        child = batch.retry_batch(info["id"], which="pending")
        self.assertEqual(child["total"], 1)
        self.assertEqual(child["origin_items"], [2])

    def test_retry_by_explicit_index(self):
        limits._DAILY_QUOTA = 10
        info = batch.create_batch(["板A", "板B"], "u")
        self.fj.set_status(info["items"][0]["job_id"], "failed")
        child = batch.retry_batch(info["id"], indexes=[1])
        self.assertEqual(child["origin_items"], [1])


class BudgetEndpointTest(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient

        from backend.main import app

        config.USER_DATA_DIR = _TMP
        config.OUTPUT_DIR = _OUT
        limits.reset_quota(None)
        limits._WINDOW.clear()
        self.fj = FakeJobs(self)
        self.fj.install()
        self.client = TestClient(app)

    def test_submit_with_budget_and_view(self):
        r = self.client.post("/api/batch/submit", json={
            "text": "1. 板A\n2. 板B", "budget": 2})
        self.assertEqual(r.status_code, 200, r.text[:200])
        bid = r.json()["id"]
        b = self.client.get("/api/batch/%s/budget" % bid).json()
        self.assertTrue(b["ok"])
        self.assertEqual(b["reserved"], 2)
        self.assertEqual(b["refunded"], 0)

    def test_budget_too_small_returns_429(self):
        r = self.client.post("/api/batch/submit", json={
            "text": "1. 板A\n2. 板B", "budget": 1})
        self.assertEqual(r.status_code, 429)
        self.assertIn("预算", r.json()["detail"])

    def test_retry_endpoint(self):
        r = self.client.post("/api/batch/submit", json={"text": "板A\n板B"})
        bid = r.json()["id"]
        items = r.json()["items"]
        self.fj.set_status(items[0]["job_id"], "failed")
        self.fj.set_status(items[1]["job_id"], "succeeded", 90)
        rr = self.client.post("/api/batch/%s/retry" % bid, json={"which": "failed"})
        self.assertEqual(rr.status_code, 200, rr.text[:200])
        self.assertEqual(rr.json()["total"], 1)
        self.assertEqual(rr.json()["parent"], bid)


if __name__ == "__main__":
    unittest.main(verbosity=2)

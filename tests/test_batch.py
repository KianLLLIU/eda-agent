# -*- coding: utf-8 -*-
"""批量绘图单测（v3.5）：需求解析、配额整单拒绝、状态汇总、打包导出。

注意：批量层本身不生成电路，只负责「分组 + 汇总 + 打包」，
所以测试用一个假 job（直接写 job_manager.jobs）来避免真跑几分钟的生成。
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

_TMP = tempfile.mkdtemp(prefix="batch-test-")
OUT = tempfile.mkdtemp(prefix="batch-out-")
os.environ["EDA_AGENT_DATA"] = _TMP
os.environ["EDA_AGENT_OUTPUT"] = OUT
os.environ["EDA_AGENT_AUTOROUTE"] = "0"
os.environ["EDA_AGENT_DAILY_DESIGN_QUOTA"] = "10"

from backend import batch, config, limits  # noqa: E402
from backend.jobs import Job, job_manager  # noqa: E402


def tearDownModule():
    # 线程池是常驻的，不收掉 unittest 退出后进程会挂着
    try:
        job_manager.executor.shutdown(wait=False, cancel_futures=True)
    except Exception:  # noqa: BLE001
        pass


class ParseTest(unittest.TestCase):
    def test_parse_multiline(self):
        text = """
# 注释行不算
1. 做一个 5V 转 3.3V 的 LDO
2、用 STM32F103 做 LED 闪烁
- 12V 转 5V 降压板
3) DS18B20 测温板

"""
        out = batch.parse_requirements(text)
        self.assertEqual(len(out), 4, out)
        self.assertTrue(out[0].startswith("做一个"))
        self.assertTrue(out[1].startswith("用 STM32F103"))
        self.assertTrue(out[2].startswith("12V"))
        self.assertTrue(out[3].startswith("DS18B20"))

    def test_parse_array_and_dedup_empty(self):
        out = batch.parse_requirements("", ["一个电阻", "  ", ""])
        self.assertEqual(out, ["一个电阻"])

    def test_max_items(self):
        reqs = ["板%d" % i for i in range(batch.MAX_ITEMS + 1)]
        with self.assertRaises(ValueError):
            batch.create_batch(reqs, "tester")


class BatchTest(unittest.TestCase):
    def setUp(self):
        config.USER_DATA_DIR = _TMP
        config.OUTPUT_DIR = OUT
        limits.reset_quota(None)
        # 不让批量层真的去跑生成：submit 返回排队中的假任务，用例里再手工置状态
        self._orig_submit = job_manager.submit

        def fake_submit(payload, kind="design", idempotency_key=None):
            job = Job(id=uuid.uuid4().hex[:10], kind=kind, payload=dict(payload))
            with job_manager.lock:
                job_manager.jobs[job.id] = job
            return job, False

        job_manager.submit = fake_submit
        self.addCleanup(setattr, job_manager, "submit", self._orig_submit)
        # 清掉内存里的任务与批量记录
        with job_manager.lock:
            job_manager.jobs.clear()
        p = os.path.join(_TMP, "batches.json")
        if os.path.isfile(p):
            os.remove(p)

    def _fake_job(self, job_id, status="succeeded", score=92.0, comps=6, zip_name="b.zip"):
        job = Job(id=job_id, kind="design", payload={"requirement": "x"})
        job.status = status
        job.progress = 100 if status in ("succeeded", "failed") else 40
        if status == "succeeded":
            zpath = os.path.join(OUT, zip_name)
            os.makedirs(OUT, exist_ok=True)
            with open(zpath, "wb") as f:
                f.write(b"PK\x03\x04fake")
            job.result = {"result": {
                "evaluation": {"total": score, "grade": "S" if score >= 90 else "A"},
                "design": {"components": [{"ref": "R%d" % i} for i in range(comps)]},
                "mode": "llm", "download_zip": zpath},
                "session": {"id": "sess-" + job_id}}
        with job_manager.lock:
            job_manager.jobs[job_id] = job
        return job

    def test_quota_rejects_whole_batch(self):
        limits.reset_quota(None)
        old = limits._DAILY_QUOTA
        limits._DAILY_QUOTA = 2
        try:
            with self.assertRaises(ValueError) as ctx:
                batch.create_batch(["板%d" % i for i in range(3)], "tester")
            self.assertIn("配额不足", str(ctx.exception))
            # 整单拒绝：一条都不该扣
            self.assertEqual(limits.quota_status("tester")["used"], 0)
        finally:
            limits._DAILY_QUOTA = old

    def test_summary_and_progress(self):
        limits._DAILY_QUOTA = 10
        info = batch.create_batch(["板A", "板B"], "tester")
        bid = info["id"]
        self.assertEqual(info["total"], 2)
        items = [i for i in info["items"]]
        self.assertEqual(len(items), 2)
        # 把第一条标成成功、第二条失败
        self._fake_job(items[0]["job_id"], "succeeded", 95.0, 8, "a.zip")
        self._fake_job(items[1]["job_id"], "failed")
        s = batch.summary(bid)
        self.assertEqual(s["succeeded"], 1)
        self.assertEqual(s["failed"], 1)
        self.assertEqual(s["progress"], 100.0)
        self.assertEqual(s["avg_score"], 95.0)

    def test_export_zip(self):
        limits._DAILY_QUOTA = 10
        info = batch.create_batch(["板C"], "tester")
        bid = info["id"]
        self._fake_job(info["items"][0]["job_id"], "succeeded", 88, 5, "c.zip")
        path, meta = batch.export_zip(bid)
        self.assertIsNotNone(path)
        self.assertEqual(meta["boards"], 1)
        import zipfile
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
        self.assertTrue(any(n.startswith("boards/") for n in names))
        self.assertIn("manifest.json", names)

    def test_export_without_success(self):
        limits._DAILY_QUOTA = 10
        info = batch.create_batch(["板D"], "tester")
        path, meta = batch.export_zip(info["id"])
        self.assertIsNone(path)
        self.assertIn("error", meta)

    def test_list_batches_filters_owner(self):
        limits._DAILY_QUOTA = 10
        batch.create_batch(["板E"], "alice")
        batch.create_batch(["板F"], "bob")
        self.assertEqual(len(batch.list_batches("alice")), 1)
        self.assertGreaterEqual(len(batch.list_batches(None)), 2)


class BatchEndpointTest(unittest.TestCase):
    """接口层：把 job_manager.submit 换成立即返回的假任务，避免真跑生成。"""

    def setUp(self):
        from fastapi.testclient import TestClient

        from backend.main import app

        config.USER_DATA_DIR = _TMP
        config.OUTPUT_DIR = OUT
        limits.reset_quota(None)
        limits._WINDOW.clear()
        self.client = TestClient(app)

        self._orig_submit = job_manager.submit

        def fake_submit(payload, kind="design", idempotency_key=None):
            job = Job(id="fake" + uuid.uuid4().hex[:8], kind=kind, payload=dict(payload))
            with job_manager.lock:
                job_manager.jobs[job.id] = job
            return job, False

        job_manager.submit = fake_submit
        self.addCleanup(setattr, job_manager, "submit", self._orig_submit)

    def test_submit_and_detail(self):
        r = self.client.post("/api/batch/submit", json={
            "text": "1. 一个 LED 闪烁电路\n2. 5V 转 3.3V 稳压"})
        self.assertEqual(r.status_code, 200, r.text[:200])
        d = r.json()
        self.assertEqual(d["total"], 2)
        bid = d["id"]
        r2 = self.client.get("/api/batch/" + bid)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()["total"], 2)
        lst = self.client.get("/api/batch").json()
        self.assertTrue(any(b["id"] == bid for b in lst["batches"]))

    def test_empty_rejected(self):
        r = self.client.post("/api/batch/submit", json={"text": "\n\n# only comment\n"})
        self.assertEqual(r.status_code, 400)

    def test_unknown_batch(self):
        self.assertEqual(self.client.get("/api/batch/nope").status_code, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)

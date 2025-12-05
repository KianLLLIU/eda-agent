# -*- coding: utf-8 -*-
"""异步任务队列单元测试（v3.1）。

运行：
    python -m unittest tests.test_jobs -v
"""
import json
import os
import sys
import tempfile
import time
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend import config, jobs as jobs_mod  # noqa: E402


def _echo(job):
    time.sleep(0.1)
    return {"requirement": job.payload.get("requirement"), "done": True}


def _slow(job):
    time.sleep(0.8)
    return {"done": True}


class JobManagerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old_data = config.USER_DATA_DIR
        config.USER_DATA_DIR = cls.tmp.name
        cls.mgr = jobs_mod.JobManager()
        cls.mgr.register_handler("echo", _echo)
        cls.mgr.register_handler("slow", _slow)

    @classmethod
    def tearDownClass(cls):
        cls.mgr.executor.shutdown(wait=False)
        config.USER_DATA_DIR = cls.old_data
        cls.tmp.cleanup()

    def _wait(self, job_id, timeout=5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            job = self.mgr.get(job_id)
            if job and job.status in jobs_mod.TERMINAL:
                return job
            time.sleep(0.05)
        self.fail(f"任务 {job_id} 在 {timeout}s 内未结束")

    def test_execute_and_result(self):
        req = "异步执行测试-" + uuid.uuid4().hex[:6]
        job, hit = self.mgr.submit({"requirement": req}, kind="echo")
        self.assertFalse(hit)
        done = self._wait(job.id)
        self.assertEqual(done.status, "succeeded")
        self.assertEqual(done.progress, 100)
        self.assertEqual(done.result["requirement"], req)

    def test_idempotent_submit(self):
        req = "幂等测试-" + uuid.uuid4().hex[:6]
        first, hit1 = self.mgr.submit({"requirement": req}, kind="echo")
        second, hit2 = self.mgr.submit({"requirement": req}, kind="echo")
        self.assertFalse(hit1)
        self.assertTrue(hit2)
        self.assertEqual(first.id, second.id)

    def test_cancel_running(self):
        req = "取消测试-" + uuid.uuid4().hex[:6]
        job, _ = self.mgr.submit({"requirement": req}, kind="slow")
        time.sleep(0.15)
        self.assertTrue(self.mgr.cancel(job.id))
        done = self._wait(job.id)
        self.assertEqual(done.status, "cancelled")

    def test_unknown_handler_fails(self):
        job, _ = self.mgr.submit({"requirement": "未知类型"}, kind="no-such-kind")
        done = self._wait(job.id)
        self.assertEqual(done.status, "failed")
        self.assertIn("未知任务类型", done.error or "")

    def test_index_persisted(self):
        req = "持久化测试-" + uuid.uuid4().hex[:6]
        job, _ = self.mgr.submit({"requirement": req}, kind="echo")
        self._wait(job.id)
        index = os.path.join(self.tmp.name, "jobs", "index.json")
        self.assertTrue(os.path.isfile(index))
        with open(index, "r", encoding="utf-8") as f:
            data = json.load(f)
        self.assertTrue(any(item["id"] == job.id for item in data["jobs"]))

    def test_cancel_terminal_returns_false(self):
        req = "终态取消-" + uuid.uuid4().hex[:6]
        job, _ = self.mgr.submit({"requirement": req}, kind="echo")
        self._wait(job.id)
        self.assertFalse(self.mgr.cancel(job.id))


if __name__ == "__main__":
    unittest.main(verbosity=2)

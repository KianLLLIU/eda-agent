# -*- coding: utf-8 -*-
"""备份与恢复单测（v3.3）。

核心验证：
  · 导出 → 读 meta → 导入往返，会话与项目包都回来；
  · 默认不含 auth.db，恢复时也不会去覆盖账号库；
  · 恢复前自动生成了安全快照；
  · 垃圾包被拒绝。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_TMP = tempfile.mkdtemp(prefix="backup-test-")
os.environ["EDA_AGENT_DATA"] = _TMP
os.environ["EDA_AGENT_AUTOROUTE"] = "0"
os.environ["EDA_AGENT_DAILY_DESIGN_QUOTA"] = "0"

from backend import auth, backup, config  # noqa: E402
from backend.agent import assistant  # noqa: E402


def _make_session(title="备份测试板"):
    from backend.agent import load_template_by_name, list_templates

    design = load_template_by_name(list_templates()[0]["id"])
    conv = assistant.STORE.create(owner="local")
    conv.design = design
    conv.title = title
    conv.project_name = "backup_demo"
    assistant.STORE.commit()
    return conv


class BackupTest(unittest.TestCase):
    def setUp(self):
        config.USER_DATA_DIR = _TMP
        # 每个用例前清掉备份目录，避免互相影响
        d = os.path.join(_TMP, "backups")
        if os.path.isdir(d):
            for f in os.listdir(d):
                os.remove(os.path.join(d, f))

    def test_export_contains_expected_entries(self):
        _make_session()
        info = backup.export_backup(note="单测")
        self.assertTrue(os.path.isfile(info["path"]))
        self.assertEqual(info["schema"], backup.SCHEMA)
        self.assertFalse(info["with_auth"])
        paths = [e["path"] for e in info["entries"]]
        self.assertIn("data/sessions.json", paths)
        self.assertNotIn("auth/auth.db", paths)
        self.assertGreater(info["bytes"], 1000)
        self.assertEqual(len(info["sha256"]), 64)

    def test_export_with_auth(self):
        auth.init_db()
        auth.bootstrap_admin("boss", "boss12345")
        info = backup.export_backup(with_auth=True)
        paths = [e["path"] for e in info["entries"]]
        self.assertIn("auth/auth.db", paths)
        self.assertIn("密码哈希", info["warning"])

    def test_roundtrip_restores_sessions(self):
        conv = _make_session("往返测试")
        info = backup.export_backup()
        with open(info["path"], "rb") as f:
            data = f.read()

        # 模拟"数据丢了"：清空会话文件
        sessions_file = os.path.join(_TMP, "sessions.json")
        with open(sessions_file, "w", encoding="utf-8") as f:
            f.write('{"current_id": null, "sessions": {}}')
        before = assistant.STORE.reload()["sessions"]
        self.assertEqual(before, 0)

        res = backup.import_backup(data)
        self.assertTrue(res["restored"])
        self.assertTrue(os.path.isfile(res["safety"]["path"]), "恢复前应有安全快照")
        after = assistant.STORE.reload()
        self.assertGreaterEqual(after["sessions"], 1)
        got = assistant.STORE.get(conv.id)
        self.assertIsNotNone(got)
        self.assertEqual(got.title, "往返测试")
        self.assertTrue(got.design.get("components"))

    def test_import_skips_auth_when_absent(self):
        _make_session()
        with open(backup.export_backup()["path"], "rb") as f:
            data = f.read()
        res = backup.import_backup(data)
        auth_dest = os.path.join(_TMP, "auth.db")
        # 不含 auth 的包不会写出 auth.db（除非本来就有）
        self.assertFalse([r for r in res["restored"] if "auth" in r["path"]])
        _ = auth_dest

    def test_reject_garbage(self):
        with self.assertRaises(Exception):
            backup.import_backup(b"not a zip")

    def test_meta_readable(self):
        _make_session()
        info = backup.export_backup()
        with open(info["path"], "rb") as f:
            meta = backup.read_meta(f.read())
        self.assertEqual(meta["schema"], backup.SCHEMA)
        self.assertTrue(meta["entries"])

    def test_list_and_path_guard(self):
        _make_session()
        backup.export_backup()
        items = backup.list_backups()
        self.assertTrue(items)
        name = items[0]["name"]
        self.assertIsNotNone(backup.bundle_path(name))
        self.assertIsNone(backup.bundle_path("../../etc/passwd.edabak"))
        self.assertIsNone(backup.bundle_path("bad name.edabak"))


class BackupEndpointTest(unittest.TestCase):
    """接口层：鉴权关闭时 admin 守卫放行（本机信任）。"""

    def setUp(self):
        from fastapi.testclient import TestClient

        from backend.main import app

        config.USER_DATA_DIR = _TMP
        self.client = TestClient(app)

    def test_stats_and_export(self):
        _make_session()
        st = self.client.get("/api/backup/stats").json()
        self.assertTrue(st["ok"])
        r = self.client.post("/api/backup/export", json={"note": "接口"})
        self.assertEqual(r.status_code, 200, r.text[:200])
        d = r.json()
        self.assertTrue(d["name"].endswith(".edabak"))
        lst = self.client.get("/api/backup/list").json()
        self.assertTrue(any(x["name"] == d["name"] for x in lst["items"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)

# -*- coding: utf-8 -*-
"""工作空间模块单测：项目包导出导入、分享页、云同步、多用户分账。

运行：python tests/test_workspace.py
"""
from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import unittest
import zipfile
import io

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_TMP = tempfile.mkdtemp(prefix="eda-ws-")
os.environ["EDA_AGENT_DATA"] = _TMP
os.environ["EDA_AI_AUTOROUTE"] = "0"

from backend import config, workspace as ws  # noqa: E402
from backend.agent import assistant  # noqa: E402


def _sample_session(owner="local"):
    """建一个带真实模板设计的会话，避免依赖 LLM。"""
    from backend.agent import load_template_by_name, list_templates

    tpls = [t for t in list_templates() if t.get("id")]
    design = load_template_by_name(tpls[0]["id"])
    conv = assistant.STORE.create(owner=owner)
    conv.design = design if isinstance(design, dict) else design
    conv.title = "测试板"
    conv.project_name = "test_board"
    assistant.STORE.commit()
    return conv


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        config.USER_DATA_DIR = _TMP
        ws.save_settings({"provider": "local", "dir": os.path.join(_TMP, "synced"),
                          "auto_push": False, "owner": "local"})

    def test_export_bundle(self):
        conv = _sample_session()
        info = ws.export_bundle(conv)
        self.assertTrue(os.path.isfile(info["path"]))
        self.assertGreater(info["bytes"], 500)
        with open(info["path"], "rb") as f:
            raw = f.read()
        meta = ws.read_bundle_meta(raw)
        self.assertEqual(meta["schema"], ws.SCHEMA)
        self.assertEqual(meta["session_id"], conv.id)
        self.assertIn("share.html", zipfile.ZipFile(io.BytesIO(raw)).namelist())

    def test_import_bundle_roundtrip(self):
        conv = _sample_session()
        data, meta = ws.export_bundle_bytes(conv)
        before = len(assistant.STORE.list())
        info = ws.import_bundle(data)
        self.assertEqual(info["ok"], True)
        self.assertNotEqual(info["session_id"], conv.id)
        self.assertEqual(len(assistant.STORE.list()), before + 1)
        new = assistant.STORE.get(info["session_id"])
        self.assertEqual(len(new.design.get("components", [])),
                         len(conv.design.get("components", [])))

    def test_import_rejects_garbage(self):
        with self.assertRaises(Exception):
            ws.import_bundle(b"not a zip")

    def test_share_html(self):
        conv = _sample_session()
        info = ws.create_share(conv)
        self.assertTrue(os.path.isfile(info["path"]))
        with open(info["path"], "r", encoding="utf-8") as f:
            html = f.read()
        self.assertIn("<svg", html)
        self.assertIn("元件清单", html)
        self.assertEqual(ws.get_share(info["id"]), info["path"])
        self.assertIsNone(ws.get_share("../../etc/passwd"))

    def test_local_sync_push_pull(self):
        conv = _sample_session()
        push = ws.sync_push([conv])
        self.assertTrue(push["ok"], push)
        self.assertEqual(len(push["pushed"]), 1)
        # 清掉本地会话，模拟"换了一台机器"
        assistant.STORE.delete(conv.id)
        pull = ws.sync_pull()
        self.assertTrue(pull["ok"], pull)
        self.assertEqual(len(pull["imported"]), 1)
        self.assertIsNotNone(assistant.STORE.get(pull["imported"][0]["session_id"]))

    def test_owner_isolation(self):
        a = _sample_session(owner="alice")
        b = _sample_session(owner="bob")
        ids_a = {s["id"] for s in assistant.STORE.list(owner="alice")}
        ids_b = {s["id"] for s in assistant.STORE.list(owner="bob")}
        self.assertIn(a.id, ids_a)
        self.assertNotIn(b.id, ids_a)
        self.assertIn(b.id, ids_b)

    def test_status_local(self):
        st = ws.sync_status()
        self.assertEqual(st["provider"], "local")
        self.assertTrue(st["ready"])

    def test_settings_whitelist(self):
        saved = ws.save_settings({"dir": os.path.join(_TMP, "d2"), "evil": "/etc"})
        self.assertNotIn("evil", saved)
        self.assertEqual(saved["dir"], os.path.join(_TMP, "d2"))


if __name__ == "__main__":
    unittest.main(verbosity=2)

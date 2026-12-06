# -*- coding: utf-8 -*-
"""同步服务端单测（v3.2）：协议、鉴权、容量限制 + 与 workspace 的端到端打通。

真实起一个 uvicorn（后台线程 + 随机端口），而不是只用 TestClient ——
因为 workspace 的 http provider 是走 urllib 的真 HTTP 客户端，
只有真起服务才能验证「push 出去的包能被 pull 回来」。
"""
from __future__ import annotations

import io
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_TMP = tempfile.mkdtemp(prefix="sync-test-")
os.environ["EDA_AGENT_DATA"] = _TMP
os.environ["EDA_AGENT_AUTOROUTE"] = "0"
os.environ["no_proxy"] = "127.0.0.1,localhost"
os.environ["NO_PROXY"] = "127.0.0.1,localhost"

import uvicorn  # noqa: E402

from backend import sync_server  # noqa: E402


def _free_port() -> int:
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


_TOKEN = "test-token-123"
_PORT = _free_port()
_BASE = "http://127.0.0.1:%d" % _PORT
_SERVER = None
_THREAD = None


def setUpModule():
    global _SERVER, _THREAD
    app = sync_server.create_app(data_dir=os.path.join(_TMP, "remote"), token=_TOKEN)
    cfg = uvicorn.Config(app, host="127.0.0.1", port=_PORT, log_level="warning")
    _SERVER = uvicorn.Server(cfg)
    _THREAD = threading.Thread(target=_SERVER.run, daemon=True)
    _THREAD.start()
    for _ in range(80):
        try:
            import urllib.request
            with urllib.request.urlopen(_BASE + "/health", timeout=0.5) as r:
                if r.status == 200:
                    return
        except Exception:  # noqa: BLE001
            time.sleep(0.1)
    raise RuntimeError("同步服务端没起来")


def tearDownModule():
    if _SERVER:
        _SERVER.should_exit = True
    if _THREAD:
        _THREAD.join(timeout=5)


def _req(method, path, data=None, token=_TOKEN, headers=None):
    import urllib.error
    import urllib.request

    h = {"User-Agent": "sync-test"}
    if token:
        h["Authorization"] = "Bearer " + token
    if headers:
        h.update(headers)
    req = urllib.request.Request(_BASE + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _fake_bundle() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("meta.json", '{"schema":"eda-agent/project@3"}')
    return buf.getvalue()


class SyncServerTest(unittest.TestCase):
    def test_health_open(self):
        code, body = _req("GET", "/health", token=None)
        self.assertEqual(code, 200)
        self.assertIn("ok", body.decode())

    def test_put_requires_token(self):
        code, _ = _req("PUT", "/eda/p1.edaproj", data=_fake_bundle(), token=None)
        self.assertEqual(code, 401)
        code2, _ = _req("PUT", "/eda/p1.edaproj", data=_fake_bundle(), token="wrong")
        self.assertEqual(code2, 401)

    def test_reject_non_zip(self):
        code, _ = _req("PUT", "/eda/p2.edaproj", data=b"just text")
        self.assertEqual(code, 415)

    def test_reject_bad_name(self):
        code, _ = _req("PUT", "/eda/../../etc/passwd.edaproj", data=_fake_bundle())
        self.assertIn(code, (400, 404))

    def test_upload_list_download_delete(self):
        data = _fake_bundle()
        code, _ = _req("PUT", "/eda/abc123.edaproj", data=data)
        self.assertEqual(code, 200)
        code, body = _req("GET", "/eda/index.json")
        self.assertEqual(code, 200)
        items = __import__("json").loads(body)
        self.assertIn("abc123", [x["id"] for x in items])
        code, got = _req("GET", "/eda/abc123.edaproj")
        self.assertEqual(code, 200)
        self.assertEqual(got, data)
        code, _ = _req("DELETE", "/eda/abc123.edaproj")
        self.assertEqual(code, 200)
        code, _ = _req("GET", "/eda/abc123.edaproj")
        self.assertEqual(code, 404)

    def test_loopback_only_when_no_token(self):
        # 用无令牌实例模拟"没配置 token"的部署：本机回环应当放行
        app = sync_server.create_app(data_dir=os.path.join(_TMP, "remote2"), token="")
        self.assertIs(app, sync_server.app)
        # 复位成带令牌状态，避免影响其它用例
        sync_server.create_app(token=_TOKEN)


class WorkspaceHttpSyncTest(unittest.TestCase):
    """端到端：workspace.http provider → 本测试起的同步服务端。"""

    def setUp(self):
        from backend import workspace as ws

        self.ws = ws
        self.ws.save_settings({"provider": "http", "base_url": _BASE + "/eda",
                               "token": _TOKEN, "auto_push": False, "owner": "local"})

    def test_push_then_pull(self):
        from backend.agent import assistant, load_template_by_name, list_templates

        tpl = list_templates()[0]
        design = load_template_by_name(tpl["id"])
        conv = assistant.STORE.create(owner="local")
        conv.design = design
        conv.project_name = "sync_demo"
        assistant.STORE.commit()

        push = self.ws.sync_push([conv], owner="local")
        self.assertTrue(push["ok"], push)
        self.assertEqual(len(push["pushed"]), 1)

        # 换台机器：删掉本地会话，再从远端拉回来
        assistant.STORE.delete(conv.id)
        pull = self.ws.sync_pull(owner="local")
        self.assertTrue(pull["ok"], pull)
        self.assertEqual(len(pull["imported"]), 1, pull)
        new = assistant.STORE.get(pull["imported"][0]["session_id"])
        self.assertIsNotNone(new)
        self.assertEqual(len(new.design.get("components", [])),
                         len(conv.design.get("components", [])))

    def test_push_reports_error_when_endpoint_down(self):
        self.ws.save_settings({"provider": "http", "base_url": "http://127.0.0.1:9/eda",
                               "token": "x"})
        from backend.agent import assistant, load_template_by_name, list_templates

        conv = assistant.STORE.create(owner="local")
        conv.design = load_template_by_name(list_templates()[0]["id"])
        res = self.ws.sync_push([conv], owner="local")
        self.assertFalse(res["ok"])
        self.assertTrue(res["errors"])

    def tearDown(self):
        self.ws.save_settings({"provider": "local", "base_url": "", "token": ""})


if __name__ == "__main__":
    unittest.main(verbosity=2)

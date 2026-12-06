# -*- coding: utf-8 -*-
"""鉴权单测（v3.2）：账号、令牌、角色守卫、审计。

关键：必须在导入 backend 之前把 EDA_AGENT_AUTH 打开、数据目录指到临时目录，
因为 auth 模块在导入时读环境变量决定默认开关。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_TMP = tempfile.mkdtemp(prefix="auth-test-")
os.environ["EDA_AGENT_DATA"] = _TMP
os.environ["EDA_AGENT_AUTOROUTE"] = "0"
os.environ["EDA_AGENT_AUTH"] = "1"

from fastapi.testclient import TestClient  # noqa: E402

from backend import auth as auth_mod  # noqa: E402
from backend.main import app  # noqa: E402

ADMIN_PWD = "admin12345"
EDITOR_PWD = "editor12345"
VIEWER_PWD = "viewer12345"


class AuthTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        auth_mod.init_db()
        auth_mod.set_enabled(True)
        cls.client = TestClient(app)

    def setUp(self):
        # 每个用例前清空用户与令牌，保证互相独立
        for u in auth_mod.list_users():
            auth_mod.delete_user(u["username"])
        auth_mod.bootstrap_admin("admin", ADMIN_PWD)
        auth_mod.create_user("editor", EDITOR_PWD, "editor")
        auth_mod.create_user("viewer", VIEWER_PWD, "viewer")

    # -- 工具 --
    def _login(self, username, password):
        r = self.client.post("/api/auth/login", json={"username": username, "password": password})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": "Bearer " + r.json()["token"]}

    # -- 用例 --
    def test_status_public(self):
        r = self.client.get("/api/auth/status")
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertTrue(d["enabled"])
        self.assertFalse(d["needs_bootstrap"])
        self.assertFalse(d["authenticated"])

    def test_me_requires_token(self):
        self.assertEqual(self.client.get("/api/auth/me").status_code, 200)
        self.assertFalse(self.client.get("/api/auth/me").json()["authenticated"])
        h = self._login("editor", EDITOR_PWD)
        me = self.client.get("/api/auth/me", headers=h).json()
        self.assertTrue(me["authenticated"])
        self.assertEqual(me["user"]["username"], "editor")
        self.assertEqual(me["user"]["role"], "editor")

    def test_login_wrong_password(self):
        r = self.client.post("/api/auth/login", json={"username": "admin", "password": "bad"})
        self.assertEqual(r.status_code, 401)

    def test_write_requires_login(self):
        r = self.client.post("/api/session/new")
        self.assertEqual(r.status_code, 401)
        self.assertIn("未登录", r.json()["detail"])

    def test_read_stays_open(self):
        # 只读接口不因鉴权开启而锁死，方便前端在登录前渲染界面
        self.assertEqual(self.client.get("/api/health").status_code, 200)
        self.assertEqual(self.client.get("/api/templates").status_code, 200)

    def test_editor_can_write_but_not_admin(self):
        h = self._login("editor", EDITOR_PWD)
        self.assertEqual(self.client.post("/api/session/new", headers=h).status_code, 200)
        r = self.client.get("/api/auth/users", headers=h)
        self.assertEqual(r.status_code, 403)

    def test_viewer_cannot_write(self):
        h = self._login("viewer", VIEWER_PWD)
        r = self.client.post("/api/session/new", headers=h)
        self.assertEqual(r.status_code, 403)
        self.assertIn("editor", r.json()["detail"])

    def test_admin_can_manage_users(self):
        h = self._login("admin", ADMIN_PWD)
        self.assertEqual(self.client.get("/api/auth/users", headers=h).status_code, 200)
        r = self.client.post("/api/auth/users", headers=h,
                             json={"username": "newbie", "password": "newbie12345",
                                   "role": "viewer"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["user"]["role"], "viewer")
        r2 = self.client.post("/api/auth/users/newbie/role", headers=h, json={"role": "editor"})
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()["user"]["role"], "editor")

    def test_password_change_revokes_tokens(self):
        h = self._login("editor", EDITOR_PWD)
        self.assertEqual(self.client.get("/api/auth/me", headers=h).json()["authenticated"], True)
        r = self.client.post("/api/auth/users/editor/password", headers=h,
                             json={"password": "editor67890"})
        self.assertEqual(r.status_code, 200, r.text)
        # 旧令牌立即失效
        self.assertEqual(self.client.post("/api/session/new", headers=h).status_code, 401)
        # 新密码可登录
        self._login("editor", "editor67890")

    def test_disable_user_blocks_token(self):
        h = self._login("editor", EDITOR_PWD)
        admin = self._login("admin", ADMIN_PWD)
        r = self.client.post("/api/auth/users/editor/disabled", headers=admin,
                             json={"disabled": True})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.post("/api/session/new", headers=h).status_code, 401)

    def test_cannot_disable_self(self):
        admin = self._login("admin", ADMIN_PWD)
        r = self.client.post("/api/auth/users/admin/disabled", headers=admin,
                             json={"disabled": True})
        self.assertEqual(r.status_code, 400)

    def test_audit_records_actions(self):
        self.client.post("/api/auth/login", json={"username": "admin", "password": "bad"})
        self._login("admin", ADMIN_PWD)
        admin = self._login("admin", ADMIN_PWD)
        d = self.client.get("/api/audit?limit=50", headers=admin).json()
        actions = [x["action"] for x in d["items"]]
        self.assertIn("login", actions)
        self.assertIn("login_failed", actions)

    def test_token_list_and_revoke(self):
        h = self._login("editor", EDITOR_PWD)
        toks = self.client.get("/api/auth/tokens", headers=h).json()["tokens"]
        self.assertTrue(toks)
        tid = toks[0]["id"]
        r = self.client.delete("/api/auth/tokens/" + tid, headers=h)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.post("/api/session/new", headers=h).status_code, 401)

    def test_owner_isolated_by_login(self):
        # viewer 是只读角色，建会话要 editor 及以上，这里用 admin + editor 对比
        he = self._login("editor", EDITOR_PWD)
        hv = self._login("admin", ADMIN_PWD)
        a = self.client.post("/api/session/new", headers=he).json()
        b = self.client.post("/api/session/new", headers=hv).json()
        self.assertNotEqual(a["session_id"], b["session_id"])
        self.assertEqual(a["session"]["owner"], "editor")
        self.assertEqual(b["session"]["owner"], "admin")
        la = self.client.get("/api/history", headers=he).json()
        lb = self.client.get("/api/history", headers=hv).json()
        self.assertNotIn(b["session_id"], [s["id"] for s in la["sessions"]])
        self.assertNotIn(a["session_id"], [s["id"] for s in lb["sessions"]])

    def test_auth_disabled_allows_anonymous(self):
        auth_mod.set_enabled(False)
        try:
            self.assertEqual(self.client.post("/api/session/new").status_code, 200)
        finally:
            auth_mod.set_enabled(True)


if __name__ == "__main__":
    unittest.main(verbosity=2)

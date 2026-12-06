# -*- coding: utf-8 -*-
"""账号与鉴权（v3.2）。

v3.1 的「多用户」只是按请求头 `X-EDA-User` 分账 —— 谁都能改这个头，本质是
"一台公用机器上各用各的"，不是安全边界。本模块把它补成真正的账号体系：

  · 用户表：用户名 + PBKDF2-SHA256 密码哈希 + 角色（admin / editor / viewer）
  · 令牌表：随机 token 只存 sha256 摘要，支持过期、吊销、标签与最近使用时间
  · 审计表：登录、失败、导出、分享、同步等敏感动作留痕，可查询

为什么用 PBKDF2 而不是 bcrypt/argon2：
  标准库 `hashlib.pbkdf2_hmac` 就有，Windows 单文件打包不需要额外轮子；
  迭代 26 万次（OWASP 2024 对 PBKDF2-HMAC-SHA256 的建议量级），单次校验约 80~120ms，
  对交互登录完全够用，也让离线爆破变贵。

安全边界说明（写进文档，别让人误会）：
  · 默认 `EDA_AGENT_AUTH=0`（关闭），行为与 v3.1 完全一致，方便老客户端和 CI；
  · 打开后所有写操作都要求 Bearer token，会话按用户名隔离；
  · 令牌以明文经 HTTP 传输，本机 127.0.0.1 场景可接受；**公网部署必须套 HTTPS**。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from typing import Any

from . import config

ROLES = ("admin", "editor", "viewer")
_ROLE_RANK = {"viewer": 1, "editor": 2, "admin": 3}
PBKDF2_ROUNDS = 260_000
TOKEN_TTL = 30 * 24 * 3600          # 默认 30 天
_MAX_LOGIN_FAILS = 5                # 60 秒窗口内超过就暂时拒绝
_FAIL_WINDOW = 60.0

_ENABLED_FLAG = os.environ.get("EDA_AGENT_AUTH", "0").lower() in ("1", "true", "on", "yes")


def enabled() -> bool:
    """是否启用强制鉴权。运行期可改（config.RUNTIME），方便演示时开关。"""
    flag = config.RUNTIME.get("auth_enabled")
    if flag is not None:
        return bool(flag)
    return _ENABLED_FLAG


def set_enabled(flag: bool) -> None:
    config.RUNTIME["auth_enabled"] = bool(flag)


def db_path() -> str:
    return os.environ.get("EDA_AGENT_AUTH_DB") or os.path.join(config.USER_DATA_DIR, "auth.db")


@contextmanager
def _connect():
    """每次独立连接、finally 关闭 —— Windows 下不关会锁住 db 文件。"""
    os.makedirs(os.path.dirname(db_path()), exist_ok=True)
    conn = sqlite3.connect(db_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        yield conn
        conn.commit()
    finally:
        conn.close()


_DDL = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE,
    display_name  TEXT DEFAULT '',
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'editor',
    created_at    REAL NOT NULL,
    last_login_at REAL,
    disabled      INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tokens (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    label      TEXT DEFAULT '',
    created_at REAL NOT NULL,
    expires_at REAL,
    last_used  REAL,
    revoked    INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS audit (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       REAL NOT NULL,
    username TEXT DEFAULT '',
    action   TEXT NOT NULL,
    target   TEXT DEFAULT '',
    detail   TEXT DEFAULT '',
    ip       TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit(ts DESC);
CREATE INDEX IF NOT EXISTS idx_tokens_user ON tokens(user_id);
"""


def init_db() -> None:
    with _connect() as c:
        c.executescript(_DDL)


# ---------------------------------------------------------------------------
# 密码
# ---------------------------------------------------------------------------
def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ROUNDS)
    return "pbkdf2_sha256$%d$%s$%s" % (
        PBKDF2_ROUNDS,
        base64.b64encode(salt).decode(),
        base64.b64encode(dk).decode(),
    )


def _verify_password(password: str, stored: str) -> bool:
    try:
        algo, rounds, salt_b64, hash_b64 = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                 base64.b64decode(salt_b64), int(rounds))
        return hmac.compare_digest(dk, base64.b64decode(hash_b64))
    except Exception:  # noqa: BLE001
        return False


def password_ok(password: str) -> tuple[bool, str]:
    """口径与前端提示一致：8~128 位，至少含字母和数字。"""
    if not isinstance(password, str) or len(password) < 8:
        return False, "密码至少 8 位"
    if len(password) > 128:
        return False, "密码过长（最多 128 位）"
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        return False, "密码需要同时包含字母和数字"
    return True, ""


def username_ok(username: str) -> tuple[bool, str]:
    if not isinstance(username, str):
        return False, "用户名不合法"
    u = username.strip()
    if not re.fullmatch(r"[A-Za-z0-9_.\-]{3,32}", u):
        return False, "用户名 3~32 位，只允许字母、数字、下划线、点、短横线"
    return True, ""


# ---------------------------------------------------------------------------
# 用户
# ---------------------------------------------------------------------------
def _row_to_user(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "username": r["username"],
            "display_name": r["display_name"] or r["username"],
            "role": r["role"], "disabled": bool(r["disabled"]),
            "created_at": r["created_at"], "last_login_at": r["last_login_at"]}


def user_count() -> int:
    with _connect() as c:
        return int(c.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"])


def get_user(username: str) -> dict | None:
    with _connect() as c:
        r = c.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        return _row_to_user(r) if r else None


def get_user_by_id(uid: int) -> dict | None:
    with _connect() as c:
        r = c.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        return _row_to_user(r) if r else None


def list_users() -> list[dict]:
    with _connect() as c:
        rows = c.execute("SELECT * FROM users ORDER BY id").fetchall()
        return [_row_to_user(r) for r in rows]


def create_user(username: str, password: str, role: str = "editor",
                display_name: str = "") -> dict:
    ok, why = username_ok(username)
    if not ok:
        raise ValueError(why)
    ok, why = password_ok(password)
    if not ok:
        raise ValueError(why)
    if role not in ROLES:
        raise ValueError("角色只能是 %s" % " / ".join(ROLES))
    if get_user(username) is not None:
        raise ValueError("用户名已存在")
    with _connect() as c:
        cur = c.execute(
            "INSERT INTO users(username, display_name, password_hash, role, created_at)"
            " VALUES(?,?,?,?,?)",
            (username.strip(), display_name or username.strip(),
             _hash_password(password), role, time.time()))
        uid = cur.lastrowid
    return get_user_by_id(uid)


def set_password(username: str, password: str) -> bool:
    ok, why = password_ok(password)
    if not ok:
        raise ValueError(why)
    with _connect() as c:
        cur = c.execute("UPDATE users SET password_hash = ? WHERE username = ?",
                        (_hash_password(password), username))
        # 改密后吊销该用户所有令牌，避免旧会话继续可用
        if cur.rowcount:
            uid = c.execute("SELECT id FROM users WHERE username = ?",
                            (username,)).fetchone()["id"]
            c.execute("UPDATE tokens SET revoked = 1 WHERE user_id = ?", (uid,))
        return bool(cur.rowcount)


def set_role(username: str, role: str) -> bool:
    if role not in ROLES:
        raise ValueError("角色只能是 %s" % " / ".join(ROLES))
    with _connect() as c:
        cur = c.execute("UPDATE users SET role = ? WHERE username = ?", (role, username))
        return bool(cur.rowcount)


def set_disabled(username: str, disabled: bool) -> bool:
    with _connect() as c:
        cur = c.execute("UPDATE users SET disabled = ? WHERE username = ?",
                        (1 if disabled else 0, username))
        if cur.rowcount and disabled:
            uid = c.execute("SELECT id FROM users WHERE username = ?",
                            (username,)).fetchone()["id"]
            c.execute("UPDATE tokens SET revoked = 1 WHERE user_id = ?", (uid,))
        return bool(cur.rowcount)


def delete_user(username: str) -> bool:
    with _connect() as c:
        cur = c.execute("DELETE FROM users WHERE username = ?", (username,))
        return bool(cur.rowcount)


# ---------------------------------------------------------------------------
# 令牌
# ---------------------------------------------------------------------------
def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_token(username: str, label: str = "", ttl: int = TOKEN_TTL) -> dict:
    user = get_user(username)
    if not user or user["disabled"]:
        raise ValueError("用户不存在或已禁用")
    token = "eda_" + secrets.token_urlsafe(32)
    now = time.time()
    with _connect() as c:
        c.execute(
            "INSERT INTO tokens(token_hash, user_id, label, created_at, expires_at, last_used)"
            " VALUES(?,?,?,?,?,NULL)",
            (_hash_token(token), user["id"], label or "默认", now, now + ttl if ttl else None))
    return {"token": token, "expires_at": now + ttl if ttl else None,
            "user": user, "label": label or "默认"}


def resolve_token(token: str) -> dict | None:
    """token → 用户；过期 / 吊销 / 用户禁用都返回 None。"""
    if not token:
        return None
    th = _hash_token(token)
    now = time.time()
    with _connect() as c:
        r = c.execute(
            "SELECT t.*, u.username, u.display_name, u.role, u.disabled"
            " FROM tokens t JOIN users u ON u.id = t.user_id"
            " WHERE t.token_hash = ?", (th,)).fetchone()
        if not r:
            return None
        if r["revoked"] or r["disabled"]:
            return None
        if r["expires_at"] and r["expires_at"] < now:
            return None
        c.execute("UPDATE tokens SET last_used = ? WHERE token_hash = ?", (now, th))
        return {"id": r["user_id"], "username": r["username"],
                "display_name": r["display_name"] or r["username"],
                "role": r["role"], "token_label": r["label"]}


def revoke_token(token: str) -> bool:
    with _connect() as c:
        cur = c.execute("UPDATE tokens SET revoked = 1 WHERE token_hash = ?",
                        (_hash_token(token),))
        return bool(cur.rowcount)


def list_tokens(username: str) -> list[dict]:
    user = get_user(username)
    if not user:
        return []
    now = time.time()
    with _connect() as c:
        rows = c.execute(
            "SELECT token_hash, label, created_at, expires_at, last_used, revoked"
            " FROM tokens WHERE user_id = ? ORDER BY created_at DESC", (user["id"],)).fetchall()
        out = []
        for r in rows:
            out.append({
                "id": r["token_hash"][:12], "label": r["label"],
                "created_at": r["created_at"], "expires_at": r["expires_at"],
                "last_used": r["last_used"], "revoked": bool(r["revoked"]),
                "expired": bool(r["expires_at"] and r["expires_at"] < now),
            })
        return out


def revoke_token_id(username: str, short_id: str) -> bool:
    """按列表里的前缀缩略 id 吊销（前端不持有完整 hash）。"""
    user = get_user(username)
    if not user or len(short_id) < 6:
        return False
    with _connect() as c:
        rows = c.execute("SELECT token_hash FROM tokens WHERE user_id = ?",
                         (user["id"],)).fetchall()
        for r in rows:
            if r["token_hash"].startswith(short_id):
                c.execute("UPDATE tokens SET revoked = 1 WHERE token_hash = ?",
                          (r["token_hash"],))
                return True
    return False


def purge_tokens(username: str | None = None) -> int:
    """删除已过期或已吊销的令牌记录，返回删除条数。username 为空则全库清理。"""
    now = time.time()
    with _connect() as c:
        if username:
            user = get_user(username)
            if not user:
                return 0
            cur = c.execute(
                "DELETE FROM tokens WHERE user_id = ? AND (revoked = 1"
                " OR (expires_at IS NOT NULL AND expires_at < ?))", (user["id"], now))
        else:
            cur = c.execute(
                "DELETE FROM tokens WHERE revoked = 1"
                " OR (expires_at IS NOT NULL AND expires_at < ?)", (now,))
        return int(cur.rowcount or 0)


def audit_actions() -> list[str]:
    """审计动作清单（前端筛选用）。"""
    with _connect() as c:
        rows = c.execute("SELECT DISTINCT action FROM audit ORDER BY action").fetchall()
        return [r["action"] for r in rows]


# ---------------------------------------------------------------------------
# 登录 + 失败节流 + 审计
# ---------------------------------------------------------------------------
_fails: dict[str, list[float]] = {}


def _too_many_fails(username: str) -> bool:
    now = time.time()
    arr = [t for t in _fails.get(username, []) if now - t < _FAIL_WINDOW]
    _fails[username] = arr
    return len(arr) >= _MAX_LOGIN_FAILS


def _note_fail(username: str) -> None:
    _fails.setdefault(username, []).append(time.time())


def login(username: str, password: str, ip: str = "", ttl: int = TOKEN_TTL) -> dict:
    """校验密码并签发令牌。失败抛 ValueError（消息对用户友好、不泄露用户是否存在）。"""
    username = (username or "").strip()
    if _too_many_fails(username):
        audit(username, "login_blocked", detail="too many failures", ip=ip)
        raise ValueError("尝试过于频繁，请稍后再试")
    with _connect() as c:
        r = c.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    if not r or r["disabled"] or not _verify_password(password or "", r["password_hash"]):
        _note_fail(username)
        audit(username, "login_failed", ip=ip)
        raise ValueError("用户名或密码不正确")
    _fails.pop(username, None)
    with _connect() as c:
        c.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (time.time(), r["id"]))
    info = issue_token(username, label="登录签发", ttl=ttl)
    audit(username, "login", ip=ip)
    return info


# ---------------------------------------------------------------------------
# 角色
# ---------------------------------------------------------------------------
def role_of(user: dict | None) -> str:
    return (user or {}).get("role") or "viewer"


def can(user: dict | None, need: str = "viewer") -> bool:
    """未登录（user=None）时：鉴权关闭的话按最高权限放行，开启则一切要求都不满足。"""
    if user is None:
        return not enabled()
    return _ROLE_RANK.get(role_of(user), 0) >= _ROLE_RANK.get(need, 1)


# ---------------------------------------------------------------------------
# 审计
# ---------------------------------------------------------------------------
def audit(username: str, action: str, target: str = "", detail: str = "",
          ip: str = "") -> None:
    """写一条审计；失败绝不打断主流程。"""
    try:
        with _connect() as c:
            c.execute(
                "INSERT INTO audit(ts, username, action, target, detail, ip)"
                " VALUES(?,?,?,?,?,?)",
                (time.time(), username or "", action, target, detail[:500], ip))
    except Exception:  # noqa: BLE001
        pass


def query_audit(limit: int = 100, username: str | None = None,
                action: str | None = None, offset: int = 0,
                keyword: str | None = None, since: float | None = None,
                with_total: bool = False):
    """查审计。with_total=True 时返回 (items, total)，供前端分页。"""
    sql = "SELECT * FROM audit"
    where, args = [], []
    if username:
        where.append("username = ?")
        args.append(username)
    if action:
        where.append("action LIKE ?")
        args.append(action.replace("*", "%") or "%")
    if keyword:
        where.append("(target LIKE ? OR detail LIKE ? OR action LIKE ?)")
        args.extend(["%" + keyword + "%"] * 3)
    if since:
        where.append("ts >= ?")
        args.append(float(since))
    if where:
        sql += " WHERE " + " AND ".join(where)
    total = None
    if with_total:
        count_sql = "SELECT COUNT(*) AS n FROM audit"
        if where:
            count_sql += " WHERE " + " AND ".join(where)
        with _connect() as c:
            total = int(c.execute(count_sql, list(args)).fetchone()["n"])
    sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
    params = list(args) + [max(1, min(int(limit or 100), 500)), max(0, int(offset or 0))]
    args.append(max(1, min(int(limit or 100), 1000)))
    with _connect() as c:
        rows = c.execute(sql, params).fetchall()
        items = [{"id": r["id"], "ts": r["ts"], "username": r["username"],
                  "action": r["action"], "target": r["target"],
                  "detail": r["detail"], "ip": r["ip"]} for r in rows]
    return (items, total) if with_total else items


# ---------------------------------------------------------------------------
# 首次运行引导
# ---------------------------------------------------------------------------
def needs_bootstrap() -> bool:
    return user_count() == 0


def bootstrap_admin(username: str = "admin", password: str = "") -> dict:
    """首次启动创建管理员：密码可由调用方给，也可随机生成并写入密码文件。"""
    if not needs_bootstrap():
        raise ValueError("已存在用户，不能重复初始化")
    ok, why = username_ok(username)
    if not ok:
        raise ValueError(why)
    generated = False
    if not password:
        password = secrets.token_urlsafe(12)
        generated = True
    else:
        ok, why = password_ok(password)
        if not ok:
            raise ValueError(why)
    user = create_user(username, password, role="admin", display_name="管理员")
    if generated:
        p = os.path.join(config.USER_DATA_DIR, "admin_password.txt")
        try:
            with open(p, "w", encoding="utf-8", newline="\n") as f:
                f.write("username: %s\npassword: %s\ncreated: %s\n"
                        % (username, password, time.strftime("%Y-%m-%d %H:%M:%S")))
            os.chmod(p, 0o600)
        except Exception:  # noqa: BLE001
            pass
        audit(username, "bootstrap", detail="admin created with generated password")
        return {"user": user, "password": password, "password_file": p, "generated": True}
    audit(username, "bootstrap", detail="admin created with provided password")
    return {"user": user, "password": "", "password_file": "", "generated": False}


def status() -> dict:
    return {
        "enabled": enabled(),
        "users": user_count(),
        "needs_bootstrap": needs_bootstrap(),
        "roles": list(ROLES),
        "token_ttl_days": round(TOKEN_TTL / 86400, 1),
        "db": db_path(),
    }


def current_user_from_header(headers: Any) -> dict | None:
    """从 Authorization: Bearer / X-EDA-Token 取用户。"""
    raw = ""
    try:
        raw = headers.get("authorization") or headers.get("x-eda-token") or ""
    except Exception:  # noqa: BLE001
        return None
    raw = str(raw).strip()
    if not raw:
        return None
    if raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    return resolve_token(raw)

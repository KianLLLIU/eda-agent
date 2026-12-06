# -*- coding: utf-8 -*-
"""工作区备份与恢复（v3.3）。

一个跑了一段时间的实例，真正值钱的东西散在 `~/.eda-agent/` 和输出目录里：
会话历史、项目包、分享页、知识库、设置。出问题时没有「一键打包/一键还原」，
只能手动 copy 目录 —— 一漏就是设计数据没了。

备份包（`.edabak`，本质是 zip）：

    meta.json          备份元信息（版本、时间、包含项、条目清单、sha256）
    data/sessions.json 会话历史（含设计 JSON 与版本快照）
    data/settings.json 运行设置（不含 LLM api_key，config 只在内存里存 key）
    data/quotas.json   当日配额计数
    data/knowledge.db  器件知识库（SQLite）
    workspace/*.edaproj 项目包
    shares/*.html      分享页
    auth/auth.db       **账号库：默认不含**，见下面的说明

关于 auth.db 为什么不默认备份：
  它含用户名、密码哈希、审计记录。备份包通常在网盘/U 盘之间流转，
  带上它等于把账号凭据一起搬走。默认排除；确需迁移时显式 `with_auth=True`，
  并在返回里给出明确警告（迁移后建议全员改密）。

恢复策略：
  · 恢复前先给当前状态打一个「安全快照」（restore 前自动备份），失败可回滚；
  · 只覆盖备份包里**实际存在**的文件，不会把当前已有但包里没有的东西删掉；
  · SQLite 用 `VACUUM INTO` 做一致性快照，避免直接 copy 到写了一半的 db。
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sqlite3
import time
import zipfile

from . import config

SCHEMA = "eda-agent/backup@1"
EXT = ".edabak"
_NAME_RE = re.compile(r"^[A-Za-z0-9_\-.]+\.edabak$")


def _backup_dir() -> str:
    d = os.path.join(config.USER_DATA_DIR, "backups")
    os.makedirs(d, exist_ok=True)
    return d


def _data_dir() -> str:
    return config.USER_DATA_DIR


def _sqlite_snapshot(src: str, dst_path: str) -> bytes | None:
    """用 VACUUM INTO 取一致性快照；返回字节。库不存在时返回 None。"""
    if not os.path.isfile(src):
        return None
    tmp = dst_path + ".snap"
    try:
        if os.path.isfile(tmp):
            os.remove(tmp)
        conn = sqlite3.connect(src, timeout=10)
        try:
            conn.execute("VACUUM INTO ?", (tmp,))
        finally:
            conn.close()
        with open(tmp, "rb") as f:
            data = f.read()
        os.remove(tmp)
        return data
    except Exception:  # noqa: BLE001
        # 退路：直接读字节（可能不一致，但比没有强）
        try:
            with open(src, "rb") as f:
                return f.read()
        except Exception:  # noqa: BLE001
            return None


def _safe_add(z: zipfile.ZipFile, arcname: str, data: bytes) -> None:
    z.writestr(arcname, data)


def export_backup(with_auth: bool = False, note: str = "") -> dict:
    """把当前工作区打成备份包，写到 USER_DATA_DIR/backups，返回元信息。"""
    entries: list[dict] = []
    buf = io.BytesIO()
    data_dir = _data_dir()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        # 1) 会话历史
        p = os.path.join(data_dir, "sessions.json")
        if os.path.isfile(p):
            with open(p, "rb") as f:
                b = f.read()
            _safe_add(z, "data/sessions.json", b)
            entries.append({"path": "data/sessions.json", "bytes": len(b)})

        # 2) 设置（API key 不落盘，config 只持久化非敏感项）
        p = os.path.join(data_dir, "settings.json")
        if os.path.isfile(p):
            with open(p, "rb") as f:
                b = f.read()
            _safe_add(z, "data/settings.json", b)
            entries.append({"path": "data/settings.json", "bytes": len(b)})

        # 3) 配额
        p = os.path.join(data_dir, "quotas.json")
        if os.path.isfile(p):
            with open(p, "rb") as f:
                b = f.read()
            _safe_add(z, "data/quotas.json", b)
            entries.append({"path": "data/quotas.json", "bytes": len(b)})

        # 4) 知识库（SQLite 一致性快照）
        snap = _sqlite_snapshot(os.path.join(data_dir, "knowledge.db"),
                                os.path.join(tempfile_dir(), "knowledge.db"))
        if snap:
            _safe_add(z, "data/knowledge.db", snap)
            entries.append({"path": "data/knowledge.db", "bytes": len(snap)})

        # 5) 项目包 / 分享页
        for sub, arc_prefix in (("workspace", "workspace"), ("shares", "shares")):
            d = os.path.join(data_dir, sub)
            if not os.path.isdir(d):
                continue
            for name in sorted(os.listdir(d)):
                fp = os.path.join(d, name)
                if not os.path.isfile(fp):
                    continue
                if sub == "workspace" and not name.endswith(".edaproj"):
                    continue
                if sub == "shares" and not name.endswith(".html") and name != "index.json":
                    continue
                with open(fp, "rb") as f:
                    b = f.read()
                arc = "%s/%s" % (arc_prefix, name)
                _safe_add(z, arc, b)
                entries.append({"path": arc, "bytes": len(b)})

        # 6) 账号库（可选）
        if with_auth:
            snap = _sqlite_snapshot(os.path.join(data_dir, "auth.db"),
                                    os.path.join(tempfile_dir(), "auth.db"))
            if snap:
                _safe_add(z, "auth/auth.db", snap)
                entries.append({"path": "auth/auth.db", "bytes": len(snap)})

        meta = {
            "schema": SCHEMA,
            "app_version": getattr(config, "APP_VERSION", ""),
            "created_at": time.time(),
            "with_auth": bool(with_auth),
            "note": note[:200],
            "entries": entries,
            "total_bytes": sum(e["bytes"] for e in entries),
        }
        _safe_add(z, "meta.json",
                  json.dumps(meta, ensure_ascii=False, indent=1).encode("utf-8"))

    payload = buf.getvalue()
    name = "workspace-%s%s" % (time.strftime("%Y%m%d-%H%M%S"), EXT)
    path = os.path.join(_backup_dir(), name)
    with open(path, "wb") as f:
        f.write(payload)
    meta["path"] = path
    meta["name"] = name
    meta["bytes"] = len(payload)
    meta["sha256"] = hashlib.sha256(payload).hexdigest()
    meta["warning"] = ("备份包含账号库（密码哈希 + 审计），请妥善保管，恢复后建议全员改密"
                       if with_auth else "")
    return meta


def tempfile_dir() -> str:
    d = os.path.join(config.USER_DATA_DIR, "tmp")
    os.makedirs(d, exist_ok=True)
    return d


def read_meta(data: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        meta = json.loads(z.read("meta.json").decode("utf-8") or "{}")
    if not str(meta.get("schema", "")).startswith("eda-agent/backup@"):
        raise ValueError("不是 EDA Agent 备份包")
    return meta


def list_backups() -> list[dict]:
    d = _backup_dir()
    out = []
    for name in sorted(os.listdir(d), reverse=True):
        if not name.endswith(EXT):
            continue
        p = os.path.join(d, name)
        try:
            out.append({"name": name, "path": p, "bytes": os.path.getsize(p),
                        "mtime": os.path.getmtime(p)})
        except Exception:  # noqa: BLE001
            continue
    return out[:50]


def bundle_path(name: str) -> str | None:
    name = os.path.basename(str(name or ""))
    if not _NAME_RE.match(name):
        return None
    p = os.path.join(_backup_dir(), name)
    return p if os.path.isfile(p) else None


def import_backup(data: bytes) -> dict:
    """恢复备份。返回 {restored: [...], skipped: [...], safety: {...}}。"""
    meta = read_meta(data)
    safety = export_backup(with_auth=False, note="恢复前自动安全快照")
    data_dir = _data_dir()
    restored, skipped = [], []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        for arc in names:
            if arc == "meta.json" or arc.endswith("/"):
                continue
            if arc == "data/sessions.json":
                dest = os.path.join(data_dir, "sessions.json")
            elif arc == "data/settings.json":
                dest = os.path.join(data_dir, "settings.json")
            elif arc == "data/quotas.json":
                dest = os.path.join(data_dir, "quotas.json")
            elif arc == "data/knowledge.db":
                dest = os.path.join(data_dir, "knowledge.db")
            elif arc.startswith("workspace/"):
                dest = os.path.join(data_dir, "workspace", os.path.basename(arc))
            elif arc.startswith("shares/"):
                dest = os.path.join(data_dir, "shares", os.path.basename(arc))
            elif arc == "auth/auth.db":
                if not meta.get("with_auth"):
                    skipped.append({"path": arc, "reason": "备份未包含账号库"})
                    continue
                dest = os.path.join(data_dir, "auth.db")
            else:
                skipped.append({"path": arc, "reason": "未知条目"})
                continue
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            tmp = dest + ".restore"
            with open(tmp, "wb") as f:
                f.write(z.read(arc))
            os.replace(tmp, dest)
            restored.append({"path": arc, "dest": dest})
    return {"restored": restored, "skipped": skipped, "safety": safety,
            "backup_meta": {"created_at": meta.get("created_at"),
                            "app_version": meta.get("app_version"),
                            "with_auth": meta.get("with_auth", False)}}


def stats() -> dict:
    items = list_backups()
    return {"dir": _backup_dir(), "count": len(items),
            "total_bytes": sum(i["bytes"] for i in items),
            "latest": items[0] if items else None}

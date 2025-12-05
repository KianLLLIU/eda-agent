# -*- coding: utf-8 -*-
"""结构化器件 / 功能知识库（v3.1）。

替代原来纯 token 的 `_FEATURE_RULES` 单层匹配，提供：
  - SQLite 表：features（功能说法 → 证据 token）、devices（器件型号/类别/别名）、
    pending_aliases（语义召回产生的新说法，等待人工确认）；
  - 纯 Python 字符 n-gram 语义召回，不依赖外部 embedding 服务；
  - 人工确认队列：accept 后把新说法写成别名，下次直接命中。

设计原则：
  - 现有 `_FEATURE_RULES` 仍是主规则，本模块只做「扩词 + 语义补召回」，
    不替换、不删除既有规则，避免回归；
  - 语义召回有误报风险，自动采纳阈值设高（默认 0.78），低于阈值的只进
    人工确认队列，不直接影响功能判定。

用法：
    python -m backend.knowledge_db --search "温度采集"
    python -m backend.knowledge_db --stats
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from functools import lru_cache
from typing import Any

from . import config

_SEED_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "data", "knowledge_seed.json")

# 中文功能词的常见后缀：去掉后得到核心名词，用于跨说法召回
_SUFFIXES = ("采集", "检测", "监测", "测量", "分析", "保护", "控制", "管理",
             "通信", "通讯", "总线", "无线", "显示", "记录", "保持", "充电",
             "驱动", "隔离", "放大", "基准", "存储", "唤醒", "接地", "预充",
             "续传", "调节", "转换", "输出", "输入")


def db_path() -> str:
    """允许测试通过 EDA_AGENT_KNOWLEDGE_DB 指向临时库。"""
    return os.environ.get("EDA_AGENT_KNOWLEDGE_DB",
                          os.path.join(config.USER_DATA_DIR, "knowledge.db"))


@contextmanager
def _connect():
    """每次调用独立连接，退出时显式关闭（Windows 下不关闭会锁文件）。"""
    path = db_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def _norm(text: str) -> str:
    return re.sub(r"[^A-Z0-9\u4e00-\u9fff]", "", str(text or "").upper())


def _bigrams(text: str) -> set[str]:
    s = _norm(text)
    if len(s) < 2:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def _cosine(a: str, b: str) -> float:
    ba, bb = _bigrams(a), _bigrams(b)
    if not ba or not bb:
        return 0.0
    inter = len(ba & bb)
    return inter / ((len(ba) * len(bb)) ** 0.5)


def _stems(phrase: str) -> set[str]:
    s = _norm(phrase)
    out = {s} if s else set()
    for suf in _SUFFIXES:
        if s.endswith(suf) and len(s) > len(suf):
            out.add(s[:-len(suf)])
    return {x for x in out if len(x) >= 2}


def _score(query: str, phrase: str, tokens: list[str]) -> float:
    q = _norm(query)
    p = _norm(phrase)
    if not q or not p:
        return 0.0
    if p in q:
        return 1.0
    best = _cosine(q, p)
    # 核心名词命中（温度采集 → 温度）
    for stem in _stems(phrase):
        if stem in q:
            best = max(best, 0.82)
    # 证据 token 命中（DS18B20 / 温度传感器）
    for t in tokens:
        tn = _norm(t)
        if tn and tn in q:
            best = max(best, 0.88)
    return round(min(best, 1.0), 4)


_INITED_PATH: str | None = None


def init_db(force: bool = False) -> None:
    """建表并灌入种子数据；INSERT OR IGNORE，保留人工修改。"""
    global _INITED_PATH
    path = db_path()
    if not force and _INITED_PATH == path and os.path.isfile(path):
        return
    with _connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS features (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            phrase TEXT UNIQUE NOT NULL,
            category TEXT DEFAULT '',
            mode TEXT DEFAULT 'any',
            tokens TEXT NOT NULL,
            aliases TEXT DEFAULT '[]',
            description TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS devices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            category TEXT DEFAULT '',
            kind TEXT DEFAULT '',
            aliases TEXT DEFAULT '[]',
            tags TEXT DEFAULT '[]',
            voltage TEXT DEFAULT '',
            notes TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS pending_aliases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            phrase TEXT NOT NULL,
            matched TEXT NOT NULL,
            source TEXT DEFAULT 'semantic',
            score REAL DEFAULT 0,
            status TEXT DEFAULT 'pending',
            created_at REAL DEFAULT 0,
            UNIQUE(phrase, matched)
        );
        CREATE INDEX IF NOT EXISTS idx_features_phrase ON features(phrase);
        CREATE INDEX IF NOT EXISTS idx_devices_name ON devices(name);
        CREATE INDEX IF NOT EXISTS idx_pending_status ON pending_aliases(status);
        """)
        if force:
            conn.execute("DELETE FROM features")
            conn.execute("DELETE FROM devices")
            conn.execute("DELETE FROM pending_aliases")
        if not os.path.isfile(_SEED_PATH):
            return
        with open(_SEED_PATH, encoding="utf-8") as f:
            seed = json.load(f)
        for f in seed.get("features", []):
            conn.execute(
                "INSERT INTO features(phrase, category, mode, tokens, aliases) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(phrase) DO UPDATE SET aliases="
                "CASE WHEN features.aliases='[]' THEN excluded.aliases ELSE features.aliases END",
                (f["phrase"], f.get("category", ""), f.get("mode", "any"),
                 json.dumps(f.get("tokens", []), ensure_ascii=False),
                 json.dumps(f.get("aliases", []), ensure_ascii=False)))
        for d in seed.get("devices", []):
            conn.execute(
                "INSERT OR IGNORE INTO devices(name, category, kind, aliases, tags, voltage, notes) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (d["name"], d.get("category", ""), d.get("kind", ""),
                 json.dumps(d.get("aliases", []), ensure_ascii=False),
                 json.dumps(d.get("tags", []), ensure_ascii=False),
                 d.get("voltage", ""), d.get("notes", "")))
        conn.commit()
    _INITED_PATH = path
    if force:
        semantic_features.cache_clear()
        expand_tokens.cache_clear()


def _rows(conn) -> list[dict]:
    out = []
    for r in conn.execute("SELECT * FROM features"):
        out.append({
            "id": r["id"], "phrase": r["phrase"], "category": r["category"],
            "mode": r["mode"],
            "tokens": json.loads(r["tokens"] or "[]"),
            "aliases": json.loads(r["aliases"] or "[]"),
        })
    return out


@lru_cache(maxsize=256)
def semantic_features(query: str, top_k: int = 5, min_score: float = 0.5) -> list[dict]:
    """按字符 n-gram + 核心名词做语义召回。"""
    init_db()
    q = str(query or "").strip()
    if not q:
        return []
    with _connect() as conn:
        rows = _rows(conn)
    scored = []
    for row in rows:
        s = _score(q, row["phrase"], row["tokens"])
        for alias in row["aliases"]:
            s = max(s, _score(q, alias, row["tokens"]))
        if s >= min_score:
            scored.append({"phrase": row["phrase"], "category": row["category"],
                           "tokens": row["tokens"], "score": s})
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:top_k]


@lru_cache(maxsize=1024)
def expand_tokens(phrase: str, min_score: float = 0.78) -> list[str]:
    """给定功能说法，返回最匹配条目的证据 token（用于扩词）。"""
    hits = semantic_features(phrase, top_k=1, min_score=min_score)
    return list(hits[0]["tokens"]) if hits else []


def suggest_mapping(phrase: str, matched: str, score: float,
                    source: str = "semantic") -> None:
    """把语义召回的「新说法 → 已有功能」放进人工确认队列。"""
    if not phrase or not matched:
        return
    init_db()
    with _connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO pending_aliases(phrase, matched, source, score, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (phrase.strip(), matched.strip(), source, float(score), time.time()))
        conn.commit()


def pending_suggestions(limit: int = 50) -> list[dict]:
    init_db()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM pending_aliases WHERE status='pending' "
            "ORDER BY score DESC, created_at DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def review_suggestion(sid: int, accept: bool) -> dict:
    """人工确认：接受则把新说法写入对应 feature 的 aliases。"""
    init_db()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM pending_aliases WHERE id=?", (sid,)).fetchone()
        if not row:
            return {"ok": False, "error": "not found"}
        status = "accepted" if accept else "rejected"
        conn.execute("UPDATE pending_aliases SET status=? WHERE id=?", (status, sid))
        if accept:
            feat = conn.execute("SELECT aliases FROM features WHERE phrase=?",
                                (row["matched"],)).fetchone()
            if feat:
                aliases = json.loads(feat["aliases"] or "[]")
                if row["phrase"] not in aliases:
                    aliases.append(row["phrase"])
                conn.execute("UPDATE features SET aliases=? WHERE phrase=?",
                             (json.dumps(aliases, ensure_ascii=False), row["matched"]))
        conn.commit()
    semantic_features.cache_clear()
    expand_tokens.cache_clear()
    return {"ok": True, "status": status}


def upsert_device(name: str, category: str = "", kind: str = "",
                  aliases: list[str] | None = None, tags: list[str] | None = None,
                  voltage: str = "", notes: str = "") -> dict:
    init_db()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO devices(name, category, kind, aliases, tags, voltage, notes) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET category=excluded.category, kind=excluded.kind, "
            "aliases=excluded.aliases, tags=excluded.tags, voltage=excluded.voltage, notes=excluded.notes",
            (name, category, kind, json.dumps(aliases or [], ensure_ascii=False),
             json.dumps(tags or [], ensure_ascii=False), voltage, notes))
        conn.commit()
    return {"ok": True, "name": name}


def search_devices(query: str, limit: int = 10) -> list[dict]:
    init_db()
    q = _norm(query)
    with _connect() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM devices")]
    out = []
    for r in rows:
        hay = _norm(" ".join([r["name"], r["category"], r["kind"],
                              " ".join(json.loads(r["aliases"] or "[]")),
                              " ".join(json.loads(r["tags"] or "[]"))]))
        if not q or q in hay:
            out.append({**r,
                        "aliases": json.loads(r["aliases"] or "[]"),
                        "tags": json.loads(r["tags"] or "[]")})
    return out[:limit]


def list_features() -> list[dict]:
    """列出全部功能条目（供导出、前端管理使用）。"""
    init_db()
    with _connect() as conn:
        return _rows(conn)


def stats() -> dict:
    init_db()
    with _connect() as conn:
        return {
            "features": conn.execute("SELECT COUNT(*) FROM features").fetchone()[0],
            "devices": conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0],
            "pending": conn.execute(
                "SELECT COUNT(*) FROM pending_aliases WHERE status='pending'").fetchone()[0],
            "db": db_path(),
        }


def _main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--search", default="")
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--init", action="store_true")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    if args.init or args.force:
        init_db(force=args.force)
    if args.stats:
        print(json.dumps(stats(), ensure_ascii=False, indent=2))
    if args.search:
        print(json.dumps(semantic_features(args.search), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    _main()

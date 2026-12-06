# -*- coding: utf-8 -*-
"""限流与生成配额（v3.3）。

为什么单机也要限流：
  · 一个大模型接口被误触发的循环（前端重试、脚本压测）能在几分钟内烧掉积分；
  · 异步队列默认只有 2 个 worker，几十个请求一起进来只会让所有人在队列里干等；
  · 多人共用一台机器时，一个人跑批量压测会让别人完全用不了。

两层限制：
  1. **滑动窗口限流**（进程内）：读操作默认 240 次/分钟，写操作默认 60 次/分钟，
     按「登录用户 > IP」分桶。用 deque 存时间戳，过期即剔除 —— 内存只与并发量有关。
  2. **每日生成配额**（落盘）：每用户每天能真正"生成/修改设计"多少次，默认 100 次，
     存在 USER_DATA_DIR/quotas.json，按日期分桶，跨天自动重置。

设计取舍：
  · 不做分布式限流 —— 单机 + 单 worker 是当前部署形态，多进程要换 Redis 令牌桶；
  · 配额只算**真正触发生成**的动作（/api/design、/api/jobs/submit、对话里确认出图），
    只读、评分、导出、看历史都不占配额；
  · 429 一定带 Retry-After，前端可以据此提示"X 秒后再试"，而不是盲目重试。
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections import deque

from . import config

_LOCK = threading.Lock()
_WINDOW: dict[str, deque] = {}

_READ_PER_MIN = int(os.environ.get("EDA_AGENT_RATE_PER_MIN", "240"))
_WRITE_PER_MIN = int(os.environ.get("EDA_AGENT_WRITE_RATE_PER_MIN", "60"))
_DAILY_QUOTA = int(os.environ.get("EDA_AGENT_DAILY_DESIGN_QUOTA", "100"))


def _quota_file() -> str:
    return os.path.join(config.USER_DATA_DIR, "quotas.json")


def _today() -> str:
    return time.strftime("%Y-%m-%d")


# ---------------------------------------------------------------------------
# 滑动窗口
# ---------------------------------------------------------------------------
def _bucket(key: str) -> deque:
    d = _WINDOW.get(key)
    if d is None:
        d = deque()
        _WINDOW[key] = d
    return d


def hit(identity: str, kind: str = "read", now: float | None = None) -> tuple[bool, int, int]:
    """记一次访问。返回 (是否放行, 窗口内剩余次数, 需等待秒数)。"""
    limit = _WRITE_PER_MIN if kind == "write" else _READ_PER_MIN
    if limit <= 0:
        return True, 10 ** 9, 0
    now = time.time() if now is None else now
    key = "%s|%s" % (kind, identity or "anon")
    with _LOCK:
        d = _bucket(key)
        horizon = now - 60.0
        while d and d[0] < horizon:
            d.popleft()
        if len(d) >= limit:
            retry = max(1, int(60 - (now - d[0])) + 1)
            return False, 0, retry
        d.append(now)
        return True, limit - len(d), 0


def usage(identity: str, kind: str = "read") -> dict:
    limit = _WRITE_PER_MIN if kind == "write" else _READ_PER_MIN
    key = "%s|%s" % (kind, identity or "anon")
    now = time.time()
    with _LOCK:
        d = _bucket(key)
        horizon = now - 60.0
        while d and d[0] < horizon:
            d.popleft()
        used = len(d)
    return {"limit": limit, "used": used, "remaining": max(0, limit - used)}


# ---------------------------------------------------------------------------
# 每日生成配额
# ---------------------------------------------------------------------------
def _load_quotas() -> dict:
    try:
        with open(_quota_file(), "r", encoding="utf-8") as f:
            data = json.load(f) or {}
    except Exception:  # noqa: BLE001
        data = {}
    # 结构：{"date": "2026-12-06", "counts": {"alice": 3}}
    if data.get("date") != _today():
        return {"date": _today(), "counts": {}}
    data.setdefault("counts", {})
    return data


def _save_quotas(data: dict) -> None:
    try:
        p = _quota_file()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)
    except Exception:  # noqa: BLE001
        pass


def quota_status(owner: str) -> dict:
    data = _load_quotas()
    used = int(data["counts"].get(owner, 0))
    return {"limit": _DAILY_QUOTA, "used": used,
            "remaining": max(0, _DAILY_QUOTA - used) if _DAILY_QUOTA > 0 else 10 ** 9,
            "date": data["date"]}


def consume_design(owner: str) -> tuple[bool, dict]:
    """占用一次生成配额。返回 (是否允许, 状态)。允许时已计入。"""
    if _DAILY_QUOTA <= 0:
        return True, {"limit": 0, "used": 0, "remaining": 10 ** 9, "date": _today()}
    with _LOCK:
        data = _load_quotas()
        used = int(data["counts"].get(owner, 0))
        if used >= _DAILY_QUOTA:
            return False, {"limit": _DAILY_QUOTA, "used": used, "remaining": 0,
                           "date": data["date"]}
        data["counts"][owner] = used + 1
        _save_quotas(data)
    return True, {"limit": _DAILY_QUOTA, "used": used + 1,
                  "remaining": _DAILY_QUOTA - used - 1, "date": data["date"]}


def refund_design(owner: str, n: int = 1) -> dict:
    """返还生成配额（v3.6）。

    为什么要返还：批量里一条失败（超时、LLM 报错、被取消）不该占用户额度 ——
    否则用户会「因为系统失败而被扣次数」，这是最容易被投诉的行为。
    只减不增，最低到 0。
    """
    if _DAILY_QUOTA <= 0:
        return {"limit": 0, "used": 0, "remaining": 10 ** 9, "date": _today()}
    with _LOCK:
        data = _load_quotas()
        used = int(data["counts"].get(owner, 0))
        new_used = max(0, used - max(0, int(n)))
        if new_used:
            data["counts"][owner] = new_used
        else:
            data["counts"].pop(owner, None)
        _save_quotas(data)
    return {"limit": _DAILY_QUOTA, "used": new_used,
            "remaining": _DAILY_QUOTA - new_used, "date": data["date"]}


def reset_quota(owner: str | None = None) -> None:
    """管理员用：清空某人（或全部）的当日配额。"""
    with _LOCK:
        data = _load_quotas()
        if owner:
            data["counts"].pop(owner, None)
        else:
            data["counts"] = {}
        _save_quotas(data)


def config_summary() -> dict:
    return {"read_per_min": _READ_PER_MIN, "write_per_min": _WRITE_PER_MIN,
            "daily_design_quota": _DAILY_QUOTA,
            "window": "60s 滑动窗口", "identity": "登录用户 > IP"}


def summary(owner: str | None = None) -> dict:
    out = {"config": config_summary()}
    if owner:
        out["read"] = usage(owner, "read")
        out["write"] = usage(owner, "write")
        out["quota"] = quota_status(owner)
    return out

# -*- coding: utf-8 -*-
"""进程内指标采集（v3.2）。

目标不是替代 Prometheus，而是让「这台机器现在到底忙不忙、哪里在报错」一眼能看出来：

  · HTTP：请求数、状态码分布、按路由聚合的延迟（p50/p95/p99，用固定桶近似）
  · 任务队列：排队 / 运行 / 成功 / 失败 / 取消
  · LLM：调用次数、失败次数、平均耗时、最近一次失败原因
  · 评分：打分分布直方图（0~100 分十档）、均分
  · 鉴权：登录成功 / 失败 / 被拒（401）

实现选择说明：
  · 全部原子操作用 `threading.Lock` 保护 —— 任务队列是多线程跑的，别指望 GIL 帮你
  · 延迟用**固定桶**（10ms…10s）而不是保存每个样本：内存恒定，合适单机长跑
  · 暴露两种格式：`/api/metrics` 返回 JSON（前端健康页用），
    `/api/metrics?format=prometheus` 返回 Prometheus 文本（能直接接 Grafana/agent）

注意：指标是**进程内**的。uvicorn 多 worker 时每个进程各算一份，
要么用 `--workers 1`，要么换成 prometheus_client 的多进程模式 —— 这里如实标注。
"""
from __future__ import annotations

import threading
import time
from collections import deque

_LOCK = threading.Lock()
_STARTED = time.time()

# 延迟桶（毫秒上限）
_BUCKETS = (10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000)


class Counter:
    __slots__ = ("value",)

    def __init__(self) -> None:
        self.value = 0.0

    def inc(self, n: float = 1.0) -> None:
        self.value += n


class Histogram:
    """固定桶直方图：记录每个桶的计数 + 总和 + 样本数。"""

    __slots__ = ("counts", "total", "count", "max")

    def __init__(self) -> None:
        self.counts = [0] * (len(_BUCKETS) + 1)
        self.total = 0.0
        self.count = 0
        self.max = 0.0

    def observe(self, value_ms: float) -> None:
        self.total += value_ms
        self.count += 1
        self.max = max(self.max, value_ms)
        for i, ub in enumerate(_BUCKETS):
            if value_ms <= ub:
                self.counts[i] += 1
                return
        self.counts[-1] += 1

    def quantile(self, q: float) -> float:
        if not self.count:
            return 0.0
        target = self.count * q
        acc = 0
        for i, c in enumerate(self.counts):
            acc += c
            if acc >= target:
                return float(_BUCKETS[i]) if i < len(_BUCKETS) else float(_BUCKETS[-1])
        return float(_BUCKETS[-1])


_stats: dict[str, Counter] = {}
_http_latency: dict[str, Histogram] = {}
_status_counts: dict[str, Counter] = {}
_score_buckets = [0] * 11          # 0-9, 10-19, ... 90-99, 100
_score_sum = 0.0
_score_n = 0
_llm_latency = Histogram()
_recent_errors: deque = deque(maxlen=20)


def _counter(name: str) -> Counter:
    c = _stats.get(name)
    if c is None:
        c = Counter()
        _stats[name] = c
    return c


def inc(name: str, n: float = 1.0) -> None:
    with _LOCK:
        _counter(name).inc(n)


def observe_http(route: str, status: int, ms: float) -> None:
    with _LOCK:
        h = _http_latency.get(route)
        if h is None:
            h = Histogram()
            _http_latency[route] = h
        h.observe(ms)
        key = str(status)
        c = _status_counts.get(key)
        if c is None:
            c = Counter()
            _status_counts[key] = c
        c.inc()
        _counter("http_requests").inc()


def observe_llm(ok: bool, ms: float, error: str = "") -> None:
    with _LOCK:
        _llm_latency.observe(ms)
        _counter("llm_calls").inc()
        if not ok:
            _counter("llm_errors").inc()
            if error:
                _recent_errors.append({"ts": time.time(), "kind": "llm", "msg": error[:200]})


def observe_score(total: float) -> None:
    """评分分布按 10 分一档统计（0~100），和延迟分桶分开，避免语义混用。"""
    global _score_sum, _score_n
    if total is None:
        return
    try:
        v = float(total)
    except Exception:  # noqa: BLE001
        return
    idx = min(10, max(0, int(v // 10)))
    with _LOCK:
        _score_buckets[idx] += 1
        _score_sum += v
        _score_n += 1


def note_error(kind: str, msg: str) -> None:
    with _LOCK:
        _recent_errors.append({"ts": time.time(), "kind": kind, "msg": str(msg)[:200]})


def snapshot() -> dict:
    with _LOCK:
        counters = {k: round(v.value, 3) for k, v in _stats.items()}
        routes = {}
        for route, h in _http_latency.items():
            routes[route] = {
                "count": h.count,
                "avg_ms": round(h.total / h.count, 2) if h.count else 0.0,
                "p50_ms": h.quantile(0.5), "p95_ms": h.quantile(0.95),
                "p99_ms": h.quantile(0.99), "max_ms": round(h.max, 2),
            }
        status = {k: int(v.value) for k, v in _status_counts.items()}
        score = {
            "count": _score_n,
            "avg": round(_score_sum / _score_n, 2) if _score_n else 0.0,
            "buckets": {("100" if i == 10 else "%d-%d" % (i * 10, i * 10 + 9)): n
                        for i, n in enumerate(_score_buckets)},
            "grade_a_ratio": round(sum(_score_buckets[9:]) / _score_n, 3) if _score_n else 0.0,
        }
        llm = {"calls": counters.get("llm_calls", 0), "errors": counters.get("llm_errors", 0),
               "avg_ms": round(_llm_latency.total / _llm_latency.count, 1) if _llm_latency.count else 0.0}
        errors = list(_recent_errors)[-10:]
    try:
        from .jobs import job_manager
        q = job_manager.stats()
    except Exception:  # noqa: BLE001
        q = {}
    return {
        "uptime_s": round(time.time() - _STARTED, 1),
        "counters": counters,
        "http": {"by_route": routes, "by_status": status},
        "llm": llm,
        "score": score,
        "jobs": q,
        "recent_errors": errors,
    }


def prometheus() -> str:
    """Prometheus 文本格式（# HELP / # TYPE + 指标行）。"""
    snap = snapshot()
    lines = ["# HELP eda_uptime_seconds 进程运行时长", "# TYPE eda_uptime_seconds gauge",
             "eda_uptime_seconds %s" % snap["uptime_s"]]
    for name, val in snap["counters"].items():
        lines.append("# TYPE eda_%s counter" % name)
        lines.append("eda_%s %s" % (name, val))
    for code, val in snap["http"]["by_status"].items():
        lines.append('eda_http_status_total{status="%s"} %s' % (code, val))
    for route, m in snap["http"]["by_route"].items():
        safe = route.replace('"', "'")
        for k in ("count", "avg_ms", "p95_ms"):
            lines.append('eda_http_%s{route="%s"} %s' % (k, safe, m[k]))
    lines.append("eda_llm_calls_total %s" % snap["llm"]["calls"])
    lines.append("eda_llm_errors_total %s" % snap["llm"]["errors"])
    lines.append("eda_score_avg %s" % snap["score"]["avg"])
    lines.append("eda_score_count %s" % snap["score"]["count"])
    for k in ("queued", "running", "succeeded", "failed", "cancelled"):
        if k in snap.get("jobs", {}):
            lines.append('eda_jobs_total{state="%s"} %s' % (k, snap["jobs"][k]))
    return "\n".join(lines) + "\n"


def reset() -> None:
    """测试用：把指标清零。"""
    global _score_sum, _score_n
    with _LOCK:
        _stats.clear()
        _http_latency.clear()
        _status_counts.clear()
        _score_buckets = [0] * 11
        _score_sum = 0.0
        _score_n = 0
        _llm_latency = Histogram()
        _recent_errors.clear()

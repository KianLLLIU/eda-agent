# -*- coding: utf-8 -*-
"""批量绘图（v3.5）。

场景：一次课设/比赛要出十几块板子，一条条粘贴、等、下载，实在受不了。

做法：把每条需求拆成独立任务丢进现有 job 队列 —— 不另造一套执行器，
并发、取消、进度、幂等全部复用 v3.1 那套；批量层只管「分组 + 汇总 + 打包」。

三个必须处理的细节：
  1. **配额按条扣**：提交时一次性检查余额，不够就整单拒绝（不要跑一半再 429，
     那样用户会拿到半批结果还得回来对账）。
  2. **状态永远从 job 现算**：批量表不缓存状态，避免 job 完成而批量表不同步。
  3. **单条失败不连坐**：每条独立成败，汇总里带 error，导出包只放成功项。
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
import zipfile

from . import config, limits
from .jobs import job_manager

TERMINAL = {"succeeded", "failed", "cancelled"}
MAX_ITEMS = 50
_LOCK = threading.Lock()


def _path() -> str:
    return os.path.join(config.USER_DATA_DIR, "batches.json")


def _load() -> dict:
    try:
        with open(_path(), "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def _save(data: dict) -> None:
    try:
        os.makedirs(os.path.dirname(_path()), exist_ok=True)
        tmp = _path() + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, _path())
    except Exception:  # noqa: BLE001
        pass


def parse_requirements(text: str = "", items: list[str] | None = None) -> list[str]:
    """支持多行文本或数组；去掉空行、编号前缀与注释，保持输入顺序。"""
    raw = []
    if items:
        raw.extend([str(x) for x in items])
    if text:
        raw.extend(str(text).splitlines())
    out = []
    for line in raw:
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        # 去掉 "1. " / "1、" / "- " 之类的编号
        for prefix in ("- ", "* "):
            if s.startswith(prefix):
                s = s[len(prefix):].strip()
        head = s.split(".", 1)[0].split("、", 1)[0].split(")", 1)[0]
        if head.isdigit() and len(head) <= 3 and len(s) > len(head) + 1:
            s = s[len(head) + 1:].strip()
        if s:
            out.append(s)
    return out


def create_batch(requirements: list[str], owner: str, difficulty: str = "intermediate",
                 style: str = "classic", use_llm: bool | None = None,
                 project_prefix: str = "batch") -> dict:
    """建批量任务。返回批量摘要；额度不足抛 ValueError。"""
    reqs = [r for r in requirements if r.strip()]
    if not reqs:
        raise ValueError("没有可执行的需求")
    if len(reqs) > MAX_ITEMS:
        raise ValueError("单批最多 %d 条，当前 %d 条" % (MAX_ITEMS, len(reqs)))

    # 1) 先看余额，不够整单拒绝
    st = limits.quota_status(owner)
    if st["limit"] > 0 and st["remaining"] < len(reqs):
        raise ValueError("今日生成配额不足：还需要 %d 次，仅剩 %d 次（每天 %d 次）"
                         % (len(reqs), st["remaining"], st["limit"]))

    bid = "b" + uuid.uuid4().hex[:11]
    items = []
    for idx, req in enumerate(reqs, 1):
        # 2) 逐条扣配额（先扣后交，失败也只影响这一条）
        ok, q = limits.consume_design(owner)
        if not ok:
            raise ValueError("配额在第 %d 条时用尽，请调低本批数量后重试" % idx)
        job, hit = job_manager.submit(
            {"requirement": req, "difficulty": difficulty, "style": style,
             "use_llm": use_llm, "owner": owner,
             "project_name": "%s_%02d" % (project_prefix, idx),
             "force_new": True, "batch_id": bid},
            kind="design")
        items.append({"index": idx, "requirement": req, "job_id": job.id,
                      "idempotent": bool(hit)})

    rec = {"id": bid, "owner": owner, "created_at": time.time(),
           "options": {"difficulty": difficulty, "style": style, "use_llm": use_llm,
                       "project_prefix": project_prefix},
           "items": items}
    with _LOCK:
        data = _load()
        data[bid] = rec
        # 只保留最近 30 个批量记录，避免 json 无限膨胀
        if len(data) > 30:
            for k in sorted(data, key=lambda x: data[x].get("created_at", 0))[:-30]:
                data.pop(k, None)
        _save(data)
    return summary(bid) or rec


def _item_view(item: dict) -> dict:
    job = job_manager.get(item["job_id"])
    view = {"index": item["index"], "requirement": item["requirement"],
            "job_id": item["job_id"], "idempotent": item.get("idempotent", False),
            "status": "unknown", "progress": 0, "score": None, "grade": "",
            "components": None, "mode": "", "session_id": "",
            "zip_name": "", "error": "", "seconds": None}
    if job is None:
        view["error"] = "任务记录已丢失（可能被清理）"
        return view
    # 3) 状态实时从 job 取，批量表不缓存
    view["status"] = job.status
    view["progress"] = job.progress
    view["error"] = getattr(job, "error", "") or ""
    if job.started_at and job.finished_at:
        view["seconds"] = round(job.finished_at - job.started_at, 1)
    res = job.result or {}
    inner = res.get("result") or {}
    if inner:
        ev = inner.get("evaluation") or {}
        view["score"] = ev.get("total")
        view["grade"] = ev.get("grade", "")
        view["components"] = len((inner.get("design") or {}).get("components") or [])
        view["mode"] = inner.get("mode", "")
        view["session_id"] = (res.get("session") or {}).get("id", "") or res.get("session_id", "")
        z = inner.get("download_zip") or ""
        view["zip_name"] = os.path.basename(z) if z else ""
    return view


def summary(batch_id: str) -> dict | None:
    data = _load()
    rec = data.get(batch_id)
    if not rec:
        return None
    items = [_item_view(i) for i in rec.get("items", [])]
    done = [i for i in items if i["status"] in TERMINAL]
    scores = [i["score"] for i in items if isinstance(i["score"], (int, float))]
    return {
        "id": rec["id"], "owner": rec.get("owner", ""),
        "created_at": rec.get("created_at"), "options": rec.get("options", {}),
        "total": len(items), "finished": len(done),
        "succeeded": len([i for i in items if i["status"] == "succeeded"]),
        "failed": len([i for i in items if i["status"] == "failed"]),
        "running": len([i for i in items if i["status"] == "running"]),
        "queued": len([i for i in items if i["status"] == "queued"]),
        "progress": round(100.0 * len(done) / max(1, len(items)), 1),
        "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
        "items": items,
    }


def list_batches(owner: str | None = None, limit: int = 10) -> list[dict]:
    data = _load()
    out = []
    for bid, rec in data.items():
        if owner and rec.get("owner") != owner:
            continue
        items = rec.get("items", [])
        view = [{"job_id": i["job_id"], "status": (job_manager.get(i["job_id"]).status
                                                   if job_manager.get(i["job_id"]) else "unknown")}
                for i in items]
        out.append({"id": bid, "created_at": rec.get("created_at"),
                    "owner": rec.get("owner"),
                    "total": len(items),
                    "finished": len([v for v in view if v["status"] in TERMINAL]),
                    "first_requirement": (items[0]["requirement"][:40] if items else "")})
    out.sort(key=lambda x: -(x["created_at"] or 0))
    return out[:max(1, min(limit, 50))]


def cancel_batch(batch_id: str) -> int:
    rec = _load().get(batch_id)
    if not rec:
        return 0
    n = 0
    for item in rec.get("items", []):
        if job_manager.cancel(item["job_id"]):
            n += 1
    return n


def export_zip(batch_id: str) -> tuple[str | None, dict]:
    """把该批里所有成功项的工程包打成一个 zip，返回 (路径, 摘要)。"""
    rec = _load().get(batch_id)
    if not rec:
        return None, {"error": "批量任务不存在"}
    items = [_item_view(i) for i in rec.get("items", [])]
    ok = [i for i in items if i["status"] == "succeeded" and i["zip_name"]]
    if not ok:
        return None, {"error": "还没有成功的任务可打包"}
    out_dir = os.path.join(config.OUTPUT_DIR, "batches")
    os.makedirs(out_dir, exist_ok=True)
    name = "batch_%s_%s.zip" % (batch_id, time.strftime("%Y%m%d-%H%M%S"))
    path = os.path.join(out_dir, name)
    manifest = []
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for it in ok:
            job = job_manager.get(it["job_id"])
            inner = (job.result or {}).get("result") or {}
            src = inner.get("download_zip") or ""
            if src and os.path.isfile(src):
                z.write(src, "boards/%02d_%s" % (it["index"], os.path.basename(src)))
            manifest.append({"index": it["index"], "requirement": it["requirement"],
                             "score": it["score"], "grade": it["grade"],
                             "components": it["components"], "file": it["zip_name"]})
        z.writestr("manifest.json", json.dumps(
            {"batch_id": batch_id, "created_at": time.time(),
             "total": len(items), "succeeded": len(ok), "boards": manifest},
            ensure_ascii=False, indent=1))
    return path, {"name": name, "boards": len(ok),
                  "bytes": os.path.getsize(path)}

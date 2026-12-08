# -*- coding: utf-8 -*-
"""异步设计任务队列（v3.1）。

解决的问题：/api/design 同步执行 4~5 分钟，客户端靠抬高 timeout 兜底，
10 块连跑时尾部抖动、断流后无法恢复任务状态。

设计要点：
  - 提交即返回 job_id，执行在后台线程池，状态落在本地磁盘（重启后可读）；
  - 并发上限由 EDA_AGENT_JOB_WORKERS 控制，避免把 LLM 通道打爆；
  - 幂等键默认由 payload 计算，重复提交返回同一任务，避免重复扣积分；
  - 支持取消（协作式）、进度查询与 SSE 进度流；
  - 保留 /api/design 同步接口，老客户端零改动。

生产环境若使用多 worker（uvicorn --workers > 1），需要把 JobManager 换成
Redis / Celery 后端，否则各进程任务表不共享。见 docs/EDA-Agent-v3.1.0-升级说明.md。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable

from . import config

TERMINAL = {"succeeded", "failed", "cancelled"}
ACTIVE = {"queued", "running"}


def _now() -> float:
    return time.time()


def _stable_hash(payload: dict) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass
class Job:
    """单个设计任务的完整状态。"""

    id: str
    kind: str
    payload: dict
    idempotency_key: str = ""
    status: str = "queued"
    progress: int = 0
    stage: str = "queued"
    message: str = "已入队"
    created_at: float = field(default_factory=_now)
    started_at: float | None = None
    finished_at: float | None = None
    attempts: int = 0
    cancel_requested: bool = False
    error: str | None = None
    result: dict | None = None

    def summary(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "status": self.status,
            "progress": self.progress,
            "stage": self.stage,
            "message": self.message,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "attempts": self.attempts,
            "cancel_requested": self.cancel_requested,
            "error": self.error,
            "has_result": self.result is not None or self._result_file_exists(),
        }

    def _result_path(self) -> str:
        return os.path.join(self._store_dir, f"{self.id}.result.json")

    def _result_file_exists(self) -> bool:
        return bool(getattr(self, "_store_dir", None)) and os.path.isfile(self._result_path())


class JobManager:
    """线程安全的内存任务表 + 磁盘持久化。

    dev / 单机桌面版：默认实现，零外部依赖。
    prod / 多 worker：替换为 Redis 后端（接口保持一致）。
    """

    def __init__(self) -> None:
        self.max_workers = max(1, int(os.environ.get("EDA_AGENT_JOB_WORKERS", "2")))
        self.keep = max(1, int(os.environ.get("EDA_AGENT_JOB_KEEP", "50")))
        self.idempotent_window = float(os.environ.get("EDA_AGENT_JOB_IDEMPOTENT_WINDOW", "600"))
        self.dir = os.path.join(config.USER_DATA_DIR, "jobs")
        os.makedirs(self.dir, exist_ok=True)
        self.index_path = os.path.join(self.dir, "index.json")
        self.lock = threading.RLock()
        self.jobs: dict[str, Job] = {}
        self.executor = ThreadPoolExecutor(max_workers=self.max_workers,
                                           thread_name_prefix="eda-job")
        self._handlers: dict[str, Callable[[Job], dict]] = {"design": self._run_design}
        self._load()
        # 进程重启后，未完成任务不可能继续执行：标记为中断，避免永远 running
        with self.lock:
            for job in self.jobs.values():
                if job.status in ACTIVE:
                    job.status = "failed"
                    job.error = "服务重启导致任务中断，请重新提交"
                    job.finished_at = _now()
            self._save()

    # ------------------------------------------------------------------
    # 持久化
    # ------------------------------------------------------------------
    def _load(self) -> None:
        try:
            if not os.path.isfile(self.index_path):
                return
            with open(self.index_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for item in data.get("jobs", []):
                job = Job(
                    id=item["id"], kind=item.get("kind", "design"),
                    payload=item.get("payload", {}),
                    idempotency_key=item.get("idempotency_key", ""),
                    status=item.get("status", "queued"),
                    progress=int(item.get("progress", 0)),
                    stage=item.get("stage", "queued"),
                    message=item.get("message", ""),
                    created_at=float(item.get("created_at", _now())),
                    started_at=item.get("started_at"),
                    finished_at=item.get("finished_at"),
                    attempts=int(item.get("attempts", 0)),
                    cancel_requested=bool(item.get("cancel_requested", False)),
                    error=item.get("error"),
                )
                job._store_dir = self.dir
                self.jobs[job.id] = job
        except Exception:
            # 索引损坏不应阻止服务启动
            self.jobs = {}

    def _save(self) -> None:
        """原子写索引，只存元数据；大结果单独落盘。"""
        with self.lock:
            items = []
            for job in sorted(self.jobs.values(), key=lambda j: j.created_at, reverse=True)[:self.keep]:
                d = job.summary()
                d["payload"] = job.payload
                d["idempotency_key"] = job.idempotency_key
                items.append(d)
            tmp = self.index_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"jobs": items}, f, ensure_ascii=False)
            os.replace(tmp, self.index_path)
            # 清理超出 keep 的结果文件
            alive = {j.id for j in self.jobs.values()}
            for name in os.listdir(self.dir):
                if name.endswith(".result.json") and name[:-12] not in alive:
                    try:
                        os.remove(os.path.join(self.dir, name))
                    except OSError:
                        pass

    def _save_result(self, job: Job) -> None:
        try:
            path = job._result_path()
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(job.result or {}, f, ensure_ascii=False)
            os.replace(tmp, path)
        except Exception as exc:  # noqa: BLE001
            # 结果落盘失败不影响内存态与 API 返回
            job.message = f"结果持久化失败：{exc}"

    def _load_result(self, job: Job) -> dict | None:
        if job.result is not None:
            return job.result
        if not job._result_file_exists():
            return None
        try:
            with open(job._result_path(), "r", encoding="utf-8") as f:
                job.result = json.load(f)
            return job.result
        except Exception:
            return None

    # ------------------------------------------------------------------
    # 公共 API
    # ------------------------------------------------------------------
    def submit(self, payload: dict, kind: str = "design",
               idempotency_key: str | None = None) -> tuple[Job, bool]:
        """提交任务。返回 (任务, 是否命中幂等)。"""
        key = idempotency_key or _stable_hash({"kind": kind, "payload": payload})
        with self.lock:
            for job in self.jobs.values():
                if job.idempotency_key != key or job.kind != kind:
                    continue
                if job.status in ACTIVE:
                    return job, True
                if (job.status == "succeeded" and job.finished_at
                        and _now() - job.finished_at < self.idempotent_window):
                    return job, True
            job = Job(id=uuid.uuid4().hex[:16], kind=kind, payload=dict(payload),
                      idempotency_key=key)
            job._store_dir = self.dir
            self.jobs[job.id] = job
            self._save()
        self.executor.submit(self._run, job.id)
        return job, False

    def get(self, job_id: str) -> Job | None:
        with self.lock:
            job = self.jobs.get(job_id)
            if job and job.status == "succeeded":
                self._load_result(job)
            return job

    def list(self, limit: int = 20) -> list[dict]:
        with self.lock:
            jobs = sorted(self.jobs.values(), key=lambda j: j.created_at, reverse=True)
            return [j.summary() for j in jobs[:max(1, min(limit, 100))]]

    def cancel(self, job_id: str) -> bool:
        """协作式取消：running 任务在下一个阶段检查点退出。"""
        with self.lock:
            job = self.jobs.get(job_id)
            if not job or job.status in TERMINAL:
                return False
            job.cancel_requested = True
            if job.status == "queued":
                job.status = "cancelled"
                job.message = "已取消（未开始执行）"
                job.finished_at = _now()
            self._save()
            return True

    def delete(self, job_id: str) -> bool:
        with self.lock:
            job = self.jobs.pop(job_id, None)
            if not job:
                return False
            try:
                os.remove(job._result_path())
            except OSError:
                pass
            self._save()
            return True

    def register_handler(self, kind: str, fn: Callable[[Job], dict]) -> None:
        self._handlers[kind] = fn

    def stats(self) -> dict:
        with self.lock:
            counts = {s: 0 for s in ("queued", "running", "succeeded", "failed", "cancelled")}
            for job in self.jobs.values():
                counts[job.status] = counts.get(job.status, 0) + 1
            return {"workers": self.max_workers, "total": len(self.jobs), "counts": counts}

    # ------------------------------------------------------------------
    # 执行
    # ------------------------------------------------------------------
    def _update(self, job: Job, progress: int, stage: str, message: str) -> None:
        with self.lock:
            if job.cancel_requested and job.status != "cancelled":
                job.status = "cancelled"
                job.message = "已取消"
                job.finished_at = _now()
                self._save()
                raise _Cancelled()
            job.progress = progress
            job.stage = stage
            job.message = message
            self._save()

    def _run(self, job_id: str) -> None:
        with self.lock:
            job = self.jobs.get(job_id)
            if not job or job.status in TERMINAL:
                return
            job.status = "running"
            job.started_at = _now()
            job.attempts += 1
            self._save()
        try:
            handler = self._handlers.get(job.kind)
            if not handler:
                raise ValueError(f"未知任务类型: {job.kind}")
            result = handler(job)
            with self.lock:
                if job.cancel_requested:
                    job.status = "cancelled"
                    job.message = "已取消"
                else:
                    job.result = result
                    job.status = "succeeded"
                    job.progress = 100
                    job.stage = "done"
                    job.message = "完成"
                    self._save_result(job)
                job.finished_at = _now()
                self._save()
        except _Cancelled:
            with self.lock:
                job.status = "cancelled"
                job.finished_at = _now()
                self._save()
        except Exception as exc:  # noqa: BLE001
            with self.lock:
                job.status = "failed"
                job.error = f"{type(exc).__name__}: {exc}"
                job.message = "执行失败"
                job.finished_at = _now()
                self._save()

    def _run_design(self, job: Job) -> dict:
        """默认处理器：生成完整工程。

        v3.1.1：优先复用 /api/chat 的整套逻辑，让异步生成也会落会话、版本快照与
        离线库归档 —— 否则异步出图后用户再说「把电容换成 100nF」会被当成新需求，
        重新生成一版而不是修改。带 expect_* 断言参数的场景（离线评测、回归用例）
        仍走直连生成，避免对话层改写需求。

        返回结构：走 chat 时是 chat 响应（含 result/session_id）；直连时是结果包本身。
        前端做 `payload.result || payload` 的兼容读取。
        """
        p = job.payload
        requirement = (p.get("requirement") or "").strip()
        if not requirement:
            raise ValueError("需求不能为空")

        if p.get("expect_chips") or p.get("expect_features"):
            return self._run_design_direct(job, requirement)

        from .main import ChatRequest, handle_chat

        self._update(job, 12, "analyzing", "解析需求与元件选型")
        # 长任务心跳：避免前端进度条十几分钟停在 12%
        stop = threading.Event()

        def _beat() -> None:
            pct = 12
            while not stop.wait(20):
                if job.cancel_requested:
                    return
                pct = min(88, pct + 7)
                self._update(job, pct, "generating", "模型生成设计与工程文件")

        t = threading.Thread(target=_beat, name=f"job-beat-{job.id[:6]}", daemon=True)
        t.start()
        try:
            payload = handle_chat(ChatRequest(
                message=requirement,
                session_id=p.get("session_id"),
                difficulty=p.get("difficulty", "intermediate"),
                style=p.get("style", "classic"),
                project_name=p.get("project_name"),
                use_llm=p.get("use_llm"),
                force_new=bool(p.get("force_new")),
                quota_prepaid=bool(p.get("quota_prepaid")),
            ), owner=p.get("owner") or "local")
        finally:
            stop.set()

        if job.cancel_requested:
            raise _Cancelled()
        if not payload.get("result"):
            raise RuntimeError(payload.get("reply") or "未能生成设计结果")
        self._update(job, 96, "finalizing", "整理输出与报告")
        return payload

    def _run_design_direct(self, job: Job, requirement: str) -> dict:
        """直连生成：跳过对话层，用于需要精确对齐 expect_* 的评测场景。"""
        from .agent import extract_keywords, generate_design_selfhealed, nlu
        from .main import assemble_result

        p = job.payload
        difficulty = p.get("difficulty", "intermediate")
        style = p.get("style", "classic")

        self._update(job, 20, "generating", "模型生成设计中")
        design, mode, heal = generate_design_selfhealed(
            requirement, use_llm=p.get("use_llm"), difficulty=difficulty)
        self._update(job, 65, "assembling", "生成 KiCad 工程与报告")
        result = assemble_result(design, requirement, mode, difficulty, style,
                                 expect_chips=p.get("expect_chips"),
                                 expect_features=p.get("expect_features"))
        self._update(job, 90, "finalizing", "整理输出")
        result["keywords"] = extract_keywords(requirement)
        result["analysis"] = nlu.analyze(requirement)
        result["selfheal_trace"] = heal
        return result


class _Cancelled(Exception):
    pass


# 单例：FastAPI 进程内共享
job_manager = JobManager()

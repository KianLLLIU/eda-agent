# -*- coding: utf-8 -*-
"""EDA Agent 同步服务端（v3.2）。

v3.1 的 `workspace` 已经能往「任意 HTTP 端点」推项目包，但那个端点得自己找。
这里给一个自带的最小实现：一个只干四件事的 FastAPI 应用，可以单独跑，
也可以塞进 docker-compose 变成团队共享的「项目包仓库」。

协议（和 `backend/workspace.py` 的 http provider 严格对齐）：
    GET  /eda/index.json          列出所有项目包 [{id,title,bytes,updated_at,owner}]
    GET  /eda/{session}.edaproj   下载一个项目包
    PUT  /eda/{session}.edaproj   上传 / 覆盖（body 为原始 zip 字节）
    DELETE /eda/{session}.edaproj 删除
    GET  /health                  健康检查（不需要令牌）

鉴权：`Authorization: Bearer <EDA_SYNC_TOKEN>`；令牌从环境变量读，
不配置时就**只允许本机回环访问**（127.0.0.1 / ::1），绝不裸奔在公网上。

容量与安全：
    · 单包上限 EDA_SYNC_MAX_MB（默认 32MB），超了返回 413，避免磁盘被灌满；
    · 文件名只接受 `[A-Za-z0-9_-]{1,40}` + `.edaproj`，杜绝路径穿越；
    · 落盘用「临时文件 + os.replace」原子写，进程被杀不会留下半个包。

单独运行：
    EDA_SYNC_TOKEN=your-token python -m backend.sync_server --port 9000 --dir ./sync-data
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse

BUNDLE_EXT = ".edaproj"
_TOKEN = os.environ.get("EDA_SYNC_TOKEN", "").strip()
_MAX_MB = int(os.environ.get("EDA_SYNC_MAX_MB", "32"))
_DATA_DIR = os.environ.get("EDA_SYNC_DIR", os.path.join(".", "sync-data"))
_NAME_RE = re.compile(r"^[A-Za-z0-9_\-]{1,40}$")
_LOOPBACK = {"127.0.0.1", "::1", "localhost"}

app = FastAPI(title="EDA Agent Sync Server", version="3.2.0",
              description="项目包（.edaproj）同步端点：push / pull / index")


def _dir() -> str:
    os.makedirs(_DATA_DIR, exist_ok=True)
    return _DATA_DIR


def _meta_file() -> str:
    return os.path.join(_dir(), "_index.json")


def _load_meta() -> dict:
    try:
        with open(_meta_file(), "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def _save_meta(items: dict) -> None:
    tmp = _meta_file() + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(items, f, ensure_ascii=False, indent=1)
    os.replace(tmp, _meta_file())


def _client_allowed(request: Request) -> bool:
    host = (request.client.host if request.client else "") or ""
    return host in _LOOPBACK


def _auth(request: Request) -> str:
    """返回调用者标识（owner），失败直接 401/403。"""
    if not _TOKEN:
        if not _client_allowed(request):
            raise HTTPException(status_code=403,
                                detail="未配置 EDA_SYNC_TOKEN，只允许本机访问")
        return request.headers.get("x-eda-user", "local") or "local"
    raw = (request.headers.get("authorization") or "").strip()
    if raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    if not raw or raw != _TOKEN:
        raise HTTPException(status_code=401, detail="令牌无效",
                            headers={"WWW-Authenticate": "Bearer"})
    return request.headers.get("x-eda-user", "local") or "local"


def _check_name(session: str) -> str:
    session = (session or "").strip()
    if session.endswith(BUNDLE_EXT):
        session = session[: -len(BUNDLE_EXT)]
    if not _NAME_RE.fullmatch(session):
        raise HTTPException(status_code=400,
                            detail="session 只允许 1~40 位字母/数字/下划线/短横线")
    return session


@app.get("/health")
def health():
    return {"status": "ok", "version": app.version, "auth": bool(_TOKEN),
            "max_mb": _MAX_MB, "bundles": len(_load_meta())}


@app.get("/eda/index.json")
def index(request: Request):
    _auth(request)
    items = _load_meta()
    out = [{"id": k, **v} for k, v in items.items()]
    out.sort(key=lambda x: -(x.get("updated_at") or 0))
    return out


@app.get("/eda/{session}" + BUNDLE_EXT)
def download(session: str, request: Request):
    owner = _auth(request)
    sid = _check_name(session)
    path = os.path.join(_dir(), sid + BUNDLE_EXT)
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="项目包不存在")
    with open(path, "rb") as f:
        data = f.read()
    # 顺带记一次拉取，方便排查"谁在什么时候同步过"
    meta = _load_meta()
    if sid in meta:
        meta[sid]["last_pulled_by"] = owner
        meta[sid]["last_pulled_at"] = time.time()
        _save_meta(meta)
    return Response(content=data, media_type="application/octet-stream",
                    headers={"Content-Disposition": 'attachment; filename="%s%s"' % (sid, BUNDLE_EXT)})


@app.put("/eda/{session}" + BUNDLE_EXT)
async def upload(session: str, request: Request):
    owner = _auth(request)
    sid = _check_name(session)
    data = await request.body()
    if not data:
        raise HTTPException(status_code=400, detail="请求体为空")
    limit = _MAX_MB * 1024 * 1024
    if len(data) > limit:
        raise HTTPException(status_code=413, detail="项目包超过 %dMB 上限" % _MAX_MB)
    # 只接受 zip（.edaproj 是 zip），避免把这里当成任意文件仓储
    if not data.startswith(b"PK\x03\x04"):
        raise HTTPException(status_code=415, detail="不是合法的 .edaproj（zip）文件")
    path = os.path.join(_dir(), sid + BUNDLE_EXT)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
    meta = _load_meta()
    meta[sid] = {"title": (meta.get(sid) or {}).get("title", sid),
                 "bytes": len(data), "updated_at": time.time(),
                 "owner": owner, "pushed_by": owner}
    _save_meta(meta)
    return {"ok": True, "id": sid, "bytes": len(data)}


@app.delete("/eda/{session}" + BUNDLE_EXT)
def delete(session: str, request: Request):
    _auth(request)
    sid = _check_name(session)
    path = os.path.join(_dir(), sid + BUNDLE_EXT)
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="项目包不存在")
    os.remove(path)
    meta = _load_meta()
    meta.pop(sid, None)
    _save_meta(meta)
    return {"ok": True}


@app.exception_handler(HTTPException)
def _http_err(request: Request, exc: HTTPException):
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code,
                        headers=exc.headers or None)


def create_app(data_dir: str | None = None, token: str | None = None) -> FastAPI:
    """给测试和容器用：运行期改目录 / 令牌，不必动环境变量。"""
    global _DATA_DIR, _TOKEN
    if data_dir:
        _DATA_DIR = data_dir
    if token is not None:
        _TOKEN = token
    return app


def main() -> None:
    global _DATA_DIR
    parser = argparse.ArgumentParser(description="EDA Agent 项目包同步服务端")
    parser.add_argument("--host", default="0.0.0.0" if _TOKEN else "127.0.0.1")
    parser.add_argument("--port", type=int, default=9000)
    parser.add_argument("--dir", default=_DATA_DIR)
    args = parser.parse_args()
    if args.dir:
        _DATA_DIR = args.dir
    import uvicorn

    print("[sync] dir=%s auth=%s port=%d" % (os.path.abspath(_DATA_DIR),
                                             "token" if _TOKEN else "loopback-only",
                                             args.port))
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()

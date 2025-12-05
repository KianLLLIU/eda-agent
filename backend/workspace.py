# -*- coding: utf-8 -*-
"""工作空间：项目包导出/导入、分享快照、云同步与多用户骨架（v3.1）。

单机 / 课程作业场景下"云同步"到底怎么落地？这里给两条真实可用的路：

  1. local（默认）—— 把项目包写进一个**本身就被云盘同步**的目录
     （OneDrive、坚果云、百度同步盘、iCloud Drive 都行）。零服务端成本，
     换机、多人共用同一账号目录都能"自动同步"，这是最省的方案。
  2. http —— 任意支持 PUT/GET 的对象存储或自建端点（带 Bearer token）。
     推：PUT {base}/eda/{session}.edaproj；拉：GET {base}/eda/index.json。

多用户：**不做鉴权**，只按请求头 `X-EDA-User` 把会话分账。定位是
"局域网 / 一台公用机器上多人各用一套"，不是线上多租户。真要做多用户，
需要把 SessionStore 换成数据库 + 登录态；这里的 owner 字段是给那一步留的接口。

项目包（.edaproj）是一个 zip：

    meta.json         schema / app 版本 / owner / 标题 / 需求摘要 / 评分 / sha256
    design.json       电路设计 JSON（可再次导入继续改）
    bom.md            BOM 表格
    evaluation.json   三维评分明细
    share.html        可离线打开的单文件分享页（含原理图 SVG）

为什么带 share.html：分享给老师/同学时对方不需要装软件，双击就能看。
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import time
import uuid
import zipfile
from typing import Iterable

from . import config

SCHEMA = "eda-agent/project@3"
BUNDLE_EXT = ".edaproj"


# ---------------------------------------------------------------------------
# 目录与设置
# ---------------------------------------------------------------------------
def _base_dir() -> str:
    d = os.path.join(config.USER_DATA_DIR, "workspace")
    os.makedirs(d, exist_ok=True)
    return d


def _shares_dir() -> str:
    d = os.path.join(config.USER_DATA_DIR, "shares")
    os.makedirs(d, exist_ok=True)
    return d


def _settings_file() -> str:
    return os.path.join(_base_dir(), "sync.json")


DEFAULT_SETTINGS = {
    "provider": "local",       # local | http | off
    "dir": "",                 # local：同步目录（留空则用 workspace/synced）
    "base_url": "",            # http：端点基地址，如 https://box.example.com/eda
    "token": "",               # http：Bearer token
    "auto_push": False,        # 每次生成成功后自动推一份
    "owner": "local",          # 多用户骨架里的默认用户
}


def get_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    try:
        if os.path.isfile(_settings_file()):
            with open(_settings_file(), "r", encoding="utf-8") as f:
                s.update(json.load(f) or {})
    except Exception:  # noqa: BLE001
        pass
    if not s.get("dir"):
        s["dir"] = os.path.join(_base_dir(), "synced")
    return s


def save_settings(patch: dict) -> dict:
    """只接受已知字段，避免前端塞进任意路径造成误写。"""
    s = get_settings()
    for k in DEFAULT_SETTINGS:
        if k in patch and patch[k] is not None:
            s[k] = patch[k]
    s["provider"] = s["provider"] if s["provider"] in ("local", "http", "off") else "local"
    os.makedirs(os.path.dirname(_settings_file()), exist_ok=True)
    tmp = _settings_file() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)
    os.replace(tmp, _settings_file())
    return s


# ---------------------------------------------------------------------------
# 项目包
# ---------------------------------------------------------------------------
def _slug(s: str, fallback: str = "project") -> str:
    s = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fa5]+", "_", str(s or "")).strip("_")
    return s[:40] or fallback


def _design_bom_md(design: dict) -> str:
    try:
        from .kicad_gen.bom import bom_markdown
        return bom_markdown(design)
    except Exception:  # noqa: BLE001
        return ""


def _evaluate(design: dict, requirement: str) -> dict:
    try:
        from .reports.scoring import evaluate
        return evaluate(design, requirement)
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:120]}


def _svg(design: dict) -> str:
    try:
        from .kicad_gen.render_svg import build_svg
        return build_svg(design)
    except Exception:  # noqa: BLE001
        return ""


def _requirement_text(session) -> str:
    try:
        return session.requirement.to_summary() or session.title
    except Exception:  # noqa: BLE001
        return session.title


def build_meta(session, owner: str = "local") -> dict:
    design = session.design or {}
    req = _requirement_text(session)
    ev = _evaluate(design, req) if design else {}
    return {
        "schema": SCHEMA,
        "app_version": getattr(config, "APP_VERSION", ""),
        "owner": owner or "local",
        "session_id": session.id,
        "title": session.title,
        "design_title": design.get("title", ""),
        "project_name": session.project_name or "",
        "requirement": req,
        "components": len(design.get("components", []) or []),
        "nets": len(design.get("nets", []) or []),
        "iteration": getattr(session, "iteration", 0),
        "score": (ev or {}).get("total"),
        "evaluation": ev,
        "exported_at": time.time(),
        "generator": "EDA Agent v%s" % getattr(config, "APP_VERSION", ""),
    }


def export_bundle_bytes(session, owner: str = "local", with_project_zip: bool = True) -> tuple[bytes, dict]:
    """把会话打成 .edaproj 字节流。返回 (bytes, meta)。"""
    design = session.design or {}
    meta = build_meta(session, owner)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("design.json", json.dumps(design, ensure_ascii=False, indent=1))
        z.writestr("bom.md", _design_bom_md(design))
        z.writestr("evaluation.json", json.dumps(meta.get("evaluation") or {}, ensure_ascii=False, indent=1))
        z.writestr("share.html", build_share_html(session, meta=meta))
        z.writestr("meta.json", json.dumps(meta, ensure_ascii=False, indent=1))
        # 原始 KiCad 工程（如果有）附在包内，拿到包的人可直接用 KiCad 打开
        zp = getattr(session, "zip_path", "") or ""
        if with_project_zip and zp and os.path.isfile(zp) and os.path.getsize(zp) <= 24 * 1024 * 1024:
            try:
                z.write(zp, "project/" + os.path.basename(zp))
            except Exception:  # noqa: BLE001
                pass
    data = buf.getvalue()
    meta["sha256"] = hashlib.sha256(data).hexdigest()[:16]
    meta["bytes"] = len(data)
    return data, meta


def export_bundle(session, owner: str = "local", out_dir: str | None = None) -> dict:
    data, meta = export_bundle_bytes(session, owner)
    out_dir = out_dir or _base_dir()
    os.makedirs(out_dir, exist_ok=True)
    name = "%s_%s%s" % (_slug(meta.get("design_title") or session.title), session.id, BUNDLE_EXT)
    path = os.path.join(out_dir, name)
    with open(path, "wb") as f:
        f.write(data)
    return {"ok": True, "path": path, "name": name, "bytes": meta["bytes"],
            "sha256": meta["sha256"], "meta": meta}


def bundle_path(name: str) -> str | None:
    """按文件名取本机项目包（仅允许 workspace 目录内的 .edaproj）。"""
    name = os.path.basename(str(name or ""))
    if not name.endswith(BUNDLE_EXT) or not re.match(r"^[\w\-\u4e00-\u9fa5.]+$", name):
        return None
    p = os.path.join(_base_dir(), name)
    return p if os.path.isfile(p) else None


def read_bundle_meta(data: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        raw = z.read("meta.json").decode("utf-8")
    meta = json.loads(raw)
    if not str(meta.get("schema", "")).startswith("eda-agent/project@"):
        raise ValueError("不是 EDA Agent 项目包")
    return meta


def import_bundle(data: bytes, owner: str = "local") -> dict:
    """导入项目包：新建一个会话，恢复设计，可直接继续对话修改。"""
    from .agent import assistant
    from .agent import dialogue

    meta = read_bundle_meta(data)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        design = json.loads(z.read("design.json").decode("utf-8") or "{}")
    if not design:
        raise ValueError("项目包里没有设计数据")

    conv = assistant.STORE.create(owner=owner)
    conv.design = design
    conv.title = meta.get("title") or meta.get("design_title") or "导入的设计"
    conv.project_name = meta.get("project_name") or None
    conv.iteration = int(meta.get("iteration", 0) or 0)
    try:
        conv.requirement = dialogue.RequirementProfile({"summary": meta.get("requirement", "")})
    except Exception:  # noqa: BLE001
        pass
    conv.add_turn("assistant", "已从项目包导入：%s（%d 元件）"
                   % (meta.get("design_title") or conv.title, len(design.get("components", []) or [])))
    assistant.STORE.commit()
    return {"ok": True, "session_id": conv.id, "title": conv.title,
            "meta": meta, "design": design}


# ---------------------------------------------------------------------------
# 分享页（单文件 HTML，离线可看）
# ---------------------------------------------------------------------------
def _esc(s) -> str:
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


_SHARE_CSS = """
:root{--bg:#0f1219;--card:#161b26;--line:#252c3a;--txt:#e6e9f2;--dim:#8d97ad;--acc:#4f8cff;--good:#3ecf8e;--warn:#f5a623}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--txt);font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
.wrap{max-width:1080px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:22px;margin:0 0 6px}
.sub{color:var(--dim);font-size:13px;margin-bottom:18px}
.score{display:inline-flex;align-items:baseline;gap:6px;background:rgba(79,140,255,.12);
  border:1px solid rgba(79,140,255,.35);border-radius:10px;padding:6px 12px;color:var(--acc);font-weight:600}
.score b{font-size:22px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px;margin:14px 0}
.card h2{font-size:14px;margin:0 0 10px;color:var(--dim);font-weight:600;letter-spacing:.04em}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line)}
th{color:var(--dim);font-weight:500}
.svgbox{background:#fff;border-radius:10px;padding:8px;overflow:auto}
.svgbox svg{width:100%;height:auto;display:block}
.chips span{display:inline-block;background:#1d2431;border:1px solid var(--line);border-radius:99px;
  padding:3px 10px;margin:0 6px 6px 0;font-size:12px;color:var(--dim)}
.foot{margin-top:24px;color:var(--dim);font-size:12px}
"""


def build_share_html(session, meta: dict | None = None) -> str:
    """生成可离线打开的单文件分享页（内嵌原理图 SVG + BOM + 评分）。"""
    meta = meta or build_meta(session)
    design = session.design or {}
    comps = design.get("components", []) or []
    nets = design.get("nets", []) or []
    ev = meta.get("evaluation") or {}
    dims = ev.get("dimensions") or {}
    score = ev.get("total")
    rows = "".join(
        "<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
        % (_esc(c.get("ref")), _esc(c.get("value")), _esc(c.get("symbol")), _esc(c.get("footprint")))
        for c in comps)
    dim_rows = "".join(
        "<tr><td>%s</td><td>%s</td></tr>"
        % (_esc({"selection": "元件选取", "wiring": "连线正确", "function": "功能实现"}.get(k, k)),
           _esc(round((v or {}).get("score", 0), 1)))
        for k, v in dims.items())
    svg = _svg(design)
    ded = "".join("<span>%s</span>" % _esc(x) for x in (ev.get("deductions") or [])[:8])
    return """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>%s · EDA Agent 分享</title><style>%s</style></head>
<body><div class="wrap">
  <h1>%s</h1>
  <div class="sub">%s · %d 元件 · %d 网络 · 由 EDA Agent v%s 生成于 %s</div>
  %s
  <div class="card"><h2>原理图</h2><div class="svgbox">%s</div></div>
  <div class="card"><h2>元件清单（BOM）</h2><table>
    <tr><th>位号</th><th>参数</th><th>符号</th><th>封装</th></tr>%s</table></div>
  <div class="card"><h2>三维评分明细</h2><table>%s</table>%s</div>
  <div class="foot">本页为只读快照，用浏览器直接打开即可；设计与工程文件见同名 .edaproj 项目包。</div>
</div></body></html>""" % (
        _esc(meta.get("design_title") or session.title),
        _SHARE_CSS,
        _esc(meta.get("design_title") or session.title),
        _esc(meta.get("requirement") or ""),
        len(comps), len(nets),
        _esc(getattr(config, "APP_VERSION", "")),
        time.strftime("%Y-%m-%d %H:%M", time.localtime()),
        ('<div class="score">总分 <b>%s</b> / 100</div>' % _esc(round(score, 1))) if isinstance(score, (int, float)) else "",
        svg or "<p style='color:#888'>（无 SVG 预览）</p>",
        rows,
        dim_rows,
        ('<div class="chips" style="margin-top:10px">%s</div>' % ded) if ded else "",
    )


def create_share(session, owner: str = "local") -> dict:
    html = build_share_html(session)
    sid = uuid.uuid4().hex[:10]
    path = os.path.join(_shares_dir(), sid + ".html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    meta = {"id": sid, "path": path, "url": "/share/" + sid,
            "title": session.title, "bytes": len(html.encode("utf-8")),
            "created_at": time.time(), "owner": owner}
    idx = _load_share_index()
    idx.insert(0, {k: meta[k] for k in ("id", "title", "created_at", "bytes", "owner")})
    _save_share_index(idx[:100])
    return {"ok": True, **meta}


def _share_index_file() -> str:
    return os.path.join(_shares_dir(), "index.json")


def _load_share_index() -> list[dict]:
    try:
        with open(_share_index_file(), "r", encoding="utf-8") as f:
            return json.load(f) or []
    except Exception:  # noqa: BLE001
        return []


def _save_share_index(items: list[dict]) -> None:
    try:
        tmp = _share_index_file() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=1)
        os.replace(tmp, _share_index_file())
    except Exception:  # noqa: BLE001
        pass


def list_shares() -> list[dict]:
    return _load_share_index()


def get_share(sid: str) -> str | None:
    sid = re.sub(r"[^a-f0-9]", "", str(sid or ""))
    if len(sid) < 6:
        return None
    p = os.path.join(_shares_dir(), sid + ".html")
    return p if os.path.isfile(p) else None


# ---------------------------------------------------------------------------
# 云同步
# ---------------------------------------------------------------------------
def _local_dir(s: dict) -> str:
    d = s.get("dir") or os.path.join(_base_dir(), "synced")
    os.makedirs(d, exist_ok=True)
    return d


def _http_request(method: str, url: str, token: str, data: bytes | None = None,
                  timeout: float = 20.0) -> tuple[int, bytes]:
    import urllib.error
    import urllib.request

    req = urllib.request.Request(url, data=data, method=method)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    if data is not None:
        req.add_header("Content-Type", "application/octet-stream")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, b""
    except Exception as e:  # noqa: BLE001
        return 0, str(e).encode("utf-8")


def sync_push(sessions: Iterable, owner: str = "local") -> dict:
    """把给定会话推一份到同步位置。单个失败不影响其它。"""
    s = get_settings()
    provider = s.get("provider", "local")
    if provider == "off":
        return {"ok": False, "provider": "off", "error": "同步已关闭", "pushed": []}
    pushed, errors = [], []
    if provider == "local":
        d = _local_dir(s)
        for conv in sessions:
            if not conv or not getattr(conv, "design", None):
                continue
            try:
                info = export_bundle(conv, owner=owner, out_dir=d)
                pushed.append({"session_id": conv.id, "name": info["name"],
                               "bytes": info["bytes"], "sha256": info["sha256"]})
            except Exception as e:  # noqa: BLE001
                errors.append({"session_id": conv.id, "error": str(e)[:120]})
        return {"ok": not errors, "provider": "local", "dir": d,
                "pushed": pushed, "errors": errors}
    if provider == "http":
        base = (s.get("base_url") or "").rstrip("/")
        if not base:
            return {"ok": False, "provider": "http", "error": "未配置 base_url", "pushed": []}
        token = s.get("token") or ""
        for conv in sessions:
            if not conv or not getattr(conv, "design", None):
                continue
            try:
                data, meta = export_bundle_bytes(conv, owner=owner)
                code, _ = _http_request("PUT", "%s/%s%s" % (base, conv.id, BUNDLE_EXT), token, data)
                if code in (200, 201, 204):
                    pushed.append({"session_id": conv.id, "bytes": meta["bytes"]})
                else:
                    errors.append({"session_id": conv.id, "error": "HTTP %s" % code})
            except Exception as e:  # noqa: BLE001
                errors.append({"session_id": conv.id, "error": str(e)[:120]})
        return {"ok": not errors, "provider": "http", "base_url": base,
                "pushed": pushed, "errors": errors}
    return {"ok": False, "provider": provider, "error": "未知 provider", "pushed": []}


def sync_pull(owner: str = "local", limit: int = 20) -> dict:
    """从同步位置拉取尚未导入的项目包。"""
    s = get_settings()
    provider = s.get("provider", "local")
    if provider == "off":
        return {"ok": False, "provider": "off", "error": "同步已关闭", "imported": []}
    imported, errors, seen = [], [], 0
    if provider == "local":
        d = _local_dir(s)
        files = sorted(
            (os.path.join(d, f) for f in os.listdir(d) if f.endswith(BUNDLE_EXT)),
            key=lambda p: -os.path.getmtime(p))[:limit]
        for p in files:
            name = os.path.basename(p)
            sid = name.rsplit("_", 1)[-1].replace(BUNDLE_EXT, "")
            if _session_exists(sid):
                continue
            try:
                with open(p, "rb") as f:
                    data = f.read()
                info = import_bundle(data, owner=owner)
                imported.append({"file": name, "session_id": info["session_id"],
                                 "title": info["title"]})
                seen += 1
            except Exception as e:  # noqa: BLE001
                errors.append({"file": name, "error": str(e)[:120]})
        return {"ok": True, "provider": "local", "dir": d,
                "scanned": len(files), "imported": imported, "errors": errors}
    if provider == "http":
        base = (s.get("base_url") or "").rstrip("/")
        if not base:
            return {"ok": False, "provider": "http", "error": "未配置 base_url", "imported": []}
        token = s.get("token") or ""
        code, raw = _http_request("GET", base + "/index.json", token)
        if code != 200:
            return {"ok": False, "provider": "http", "error": "index.json 拉取失败 HTTP %s" % code,
                    "imported": []}
        try:
            items = json.loads(raw.decode("utf-8") or "[]")
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "provider": "http", "error": "index.json 解析失败: %s" % e,
                    "imported": []}
        ids = [it.get("id") for it in items if isinstance(it, dict)][:limit]
        for sid in ids:
            if not sid or _session_exists(sid):
                continue
            code, data = _http_request("GET", "%s/%s%s" % (base, sid, BUNDLE_EXT), token)
            if code != 200 or not data:
                errors.append({"session_id": sid, "error": "HTTP %s" % code})
                continue
            try:
                info = import_bundle(data, owner=owner)
                imported.append({"file": sid + BUNDLE_EXT, "session_id": info["session_id"],
                                 "title": info["title"]})
            except Exception as e:  # noqa: BLE001
                errors.append({"session_id": sid, "error": str(e)[:120]})
        return {"ok": True, "provider": "http", "base_url": base,
                "scanned": len(ids), "imported": imported, "errors": errors}
    return {"ok": False, "provider": provider, "error": "未知 provider", "imported": []}


def _session_exists(sid: str) -> bool:
    from .agent import assistant
    return bool(sid) and assistant.STORE.get(sid) is not None


def sync_status() -> dict:
    s = get_settings()
    out = {"settings": s, "provider": s.get("provider"),
           "ready": s.get("provider") != "off", "error": ""}
    if s.get("provider") == "local":
        d = s.get("dir") or os.path.join(_base_dir(), "synced")
        out["dir"] = d
        out["exists"] = os.path.isdir(d)
        try:
            out["bundles"] = len([f for f in os.listdir(d) if f.endswith(BUNDLE_EXT)]) if out["exists"] else 0
        except Exception:  # noqa: BLE001
            out["bundles"] = 0
    elif s.get("provider") == "http":
        base = (s.get("base_url") or "").rstrip("/")
        out["base_url"] = base
        if not base:
            out["ready"] = False
            out["error"] = "未配置 base_url"
        else:
            code, _ = _http_request("GET", base + "/index.json", s.get("token") or "", timeout=6.0)
            out["reachable"] = code == 200
            if code != 200:
                out["ready"] = False
                out["error"] = "端点返回 HTTP %s" % code
    return out

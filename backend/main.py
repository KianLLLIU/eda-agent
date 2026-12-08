# -*- coding: utf-8 -*-
"""
EDA Agent 后端服务（FastAPI）v2.0

单进程同时提供 REST API 与前端静态页面 / 桌面窗口内容：
    python run.py                 # 浏览器版
    python desktop_launcher.py    # 桌面窗口版
    http://127.0.0.1:8000

v2.0 新增能力：
  - /api/chat   统一对话入口（意图路由 + 上下文 + 动态助手回复 + 结果一次返回）
  - /api/analyze 实时 NLU 预览；/api/capabilities 助手能力档案
  - /api/templates + /api/template 离线模板库
  - /api/history* 多轮会话持久化；/api/settings 运行时配置
  - /api/render /api/export /api/file /api/open-folder /api/design-from-json
  - 所有 v1 接口保持兼容
"""

from __future__ import annotations

import glob
import json
import os
import platform
import re
import subprocess
import time
import uuid
import zipfile

from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse,
                               PlainTextResponse, StreamingResponse)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import auth as auth_mod
from . import backup as backup_mod
from . import batch as batch_mod
from . import config, kicad_detect, limits as limits_mod, offline_library
from . import metrics as metrics_mod, report_pdf, workspace as ws
from .agent import (
    generate_design_json,
    generate_design_selfhealed,
    apply_revision,
    extract_keywords,
    build_project_files,
    package_project,
    list_templates,
    list_template_categories,
    load_template_by_name,
    nlu,
    assistant,
    dialogue,
)
from .agent.validator import DesignError, validate_design
from .kicad_gen.render_svg import build_svg
from .kicad_gen.bom import bom_markdown, netlist_markdown
from .reports import work_report, operation_guide, hardware_requirements, explain_design
from .reports.scoring import evaluate as evaluate_design, to_markdown as score_markdown
from .jobs import job_manager, TERMINAL as JOB_TERMINAL

app = FastAPI(
    title="EDA Agent",
    version=config.APP_VERSION,
    description="自然语言驱动的 KiCad 电路设计智能体",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

FRONTEND_DIR = config.FRONTEND_DIR
STORE = assistant.STORE

# v3.2：每个请求先把 token 解析成用户挂到 request.state.user（关闭鉴权时也可能为空）
try:
    auth_mod.init_db()
except Exception:  # noqa: BLE001  数据库不可用不能挡住服务启动
    pass


@app.middleware("http")
async def _auth_middleware(request: Request, call_next):
    """解析令牌 + 写操作守卫。

    两件事必须放在同一个中间件里做：Starlette 的中间件顺序是"先加的外层"，
    拆成两个中间件时很容易出现"守卫跑在解析之前"，于是带着合法令牌也被判 401。
    """
    try:
        request.state.user = auth_mod.current_user_from_header(request.headers)
    except Exception:  # noqa: BLE001
        request.state.user = None
    if auth_mod.enabled() and request.method in ("POST", "PUT", "PATCH", "DELETE"):
        path = request.url.path
        if path.startswith("/api/") and path not in _WRITE_OPEN:
            user = request.state.user
            if user is None:
                return JSONResponse({"detail": "未登录或令牌已失效"}, status_code=401)
            # 改密接口本人即可（editor），其余账号管理类要 admin
            if path.endswith("/password"):
                need = "editor"
            else:
                need = "admin" if path.startswith(_WRITE_ADMIN_PREFIX) else "editor"
            if not auth_mod.can(user, need):
                metrics_mod.inc("auth_rejected")
                return JSONResponse({"detail": "权限不足：需要 %s 角色" % need}, status_code=403)
    # v3.3 限流：写操作更严；redis 多进程场景要换分布式令牌桶
    try:
        ident = (request.state.user or {}).get("username") or _client_ip(request) or "anon"
        kind = "write" if request.method in ("POST", "PUT", "PATCH", "DELETE") else "read"
        allowed, remaining, retry = limits_mod.hit(ident, kind)
        if not allowed:
            metrics_mod.inc("rate_limited")
            return JSONResponse({"detail": "请求过于频繁，请 %d 秒后再试" % retry},
                                status_code=429,
                                headers={"Retry-After": str(retry),
                                         "X-RateLimit-Remaining": "0"})
        request.state.rate_remaining = remaining
    except Exception:  # noqa: BLE001  限流失败不能挡住正常请求
        pass

    started = time.time()
    response = await call_next(request)
    try:
        # 只统计 API 与分享页，静态资源（js/css/字体）不进指标，免得把面板刷满
        path = request.url.path
        if path.startswith("/api/") or path.startswith("/share/"):
            metrics_mod.observe_http(_metric_route(path), response.status_code,
                                     (time.time() - started) * 1000)
            if response.status_code == 401:
                metrics_mod.inc("auth_unauthorized")
    except Exception:  # noqa: BLE001  指标失败不能影响响应
        pass
    return response


# ---------------------------------------------------------------------------
# 请求模型
# ---------------------------------------------------------------------------
class GenerateRequest(BaseModel):
    requirement: str = Field(..., description="自然语言电路需求")
    use_llm: bool | None = Field(None, description="是否强制使用 LLM；None 表示自动")
    difficulty: str = Field("intermediate", description="难度：beginner/intermediate/advanced")
    style: str = Field("classic", description="电路板风格：classic/minimal/retro")
    # v3.0 对标模式：显式给出期望型号 / 功能时，评分以期望为准（压测 / 教学对标用）
    expect_chips: list[str] | None = Field(None, description="期望出现的型号清单（可选）")
    expect_features: list[str] | None = Field(None, description="期望实现的功能清单（可选）")


class ScoreRequest(BaseModel):
    """v3.0 独立评分：对已有设计 / 结果包打分，不必重新生成。"""
    design: dict = Field(..., description="设计 JSON")
    requirement: str = Field("", description="需求原文（自动基准来源）")
    selfcheck: dict | None = Field(None, description="自检结果（连线维度依据）")
    expect_chips: list[str] | None = Field(None, description="显式期望型号（可选）")
    expect_features: list[str] | None = Field(None, description="显式期望功能（可选）")


class JobSubmitRequest(BaseModel):
    """v3.1 异步设计任务：提交后立即返回 job_id，不阻塞 HTTP 连接。"""
    requirement: str = Field(..., description="自然语言电路需求")
    use_llm: bool | None = Field(None, description="是否强制使用 LLM；None 表示自动")
    difficulty: str = Field("intermediate", description="难度：beginner/intermediate/advanced")
    style: str = Field("classic", description="电路板风格：classic/minimal/retro")
    session_id: str | None = Field(None, description="续接到已有会话；空则用当前会话")
    project_name: str | None = Field(None, description="工程名（可选）")
    force_new: bool = Field(False, description="强制新建会话")
    expect_chips: list[str] | None = Field(None, description="期望出现的型号清单（可选，评测用）")
    expect_features: list[str] | None = Field(None, description="期望实现的功能清单（可选，评测用）")
    idempotency_key: str | None = Field(None, description="幂等键；空则由需求内容自动生成")


class RevisionRequest(BaseModel):
    design: dict = Field(..., description="当前电路设计 JSON")
    instruction: str = Field(..., description="修改指令（如：把电容换成 100nF）")


class OpenKicadRequest(BaseModel):
    zip_path: str = Field(..., description="生成的工程 zip 路径")


class BuildRequest(BaseModel):
    design: dict = Field(..., description="电路设计 JSON")
    project_name: str = Field("circuit", description="工程名")


class AnalyzeRequest(BaseModel):
    text: str = Field(..., description="待分析文本")
    has_design: bool = Field(False, description="当前是否已有设计")


class ChatRequest(BaseModel):
    message: str = Field(..., description="用户消息")
    session_id: str | None = Field(None, description="会话 ID，空则用当前会话")
    difficulty: str = Field("intermediate")
    style: str = Field("classic")
    project_name: str | None = Field(None)
    use_llm: bool | None = Field(None)
    force_new: bool = Field(False, description="强制新建会话")
    # v3.6：配额已在入口（任务提交 / 批量提交）扣过，生成分支不再重复扣
    quota_prepaid: bool = Field(False, description="配额是否已预扣（内部用）")


class TemplateRequest(BaseModel):
    template_id: str = Field(..., description="模板 ID")
    style: str = Field("classic")
    difficulty: str = Field("intermediate")


class LibraryItemRequest(BaseModel):
    """新增 / 编辑离线库条目"""
    item_id: str | None = Field(None, description="编辑时传；新增留空")
    name: str = Field("", description="板子名称")
    description: str = Field("", description="板子描述")
    category: str = Field("其他", description="分类")
    tags: list[str] = Field(default_factory=list, description="标签")
    design: dict | None = Field(None, description="新增时的完整 design JSON")


class LibraryUseRequest(BaseModel):
    item_id: str = Field(..., description="库条目 ID（builtin:xxx 或 user-xxx）")
    style: str = Field("classic")
    difficulty: str = Field("intermediate")


class VersionRequest(BaseModel):
    version: int = Field(..., description="要回退的版本号 v")
    session_id: str | None = Field(None)


class RenderRequest(BaseModel):
    design: dict
    style: str = Field("classic")


class ExportRequest(BaseModel):
    design: dict
    kind: str = Field("design", description="bom/netlist/report/guide/hardware/explain/design/all")
    requirement: str = Field("", description="原始需求，用于报告标题")
    mode: str = Field("template")


class DesignFromJsonRequest(BaseModel):
    design: dict
    style: str = Field("classic")
    project_name: str | None = Field(None)
    difficulty: str = Field("intermediate")


class HistoryActivateRequest(BaseModel):
    session_id: str


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------
def _read(p):
    with open(p, "r", encoding="utf-8") as f:
        return f.read()


def _slugify(s):
    import re
    # KiCad 工程文件名建议使用 ASCII，避免跨平台兼容问题
    s = re.sub(r"[^A-Za-z0-9_-]+", "_", str(s)).strip("_")
    return s[:40] or "circuit"


def _owner(request: "Request | None") -> str:
    """确定当前数据归属人（会话 owner / 项目包 owner）。

    v3.2 起优先级：登录用户 > X-EDA-User 头 > 环境变量 > "local"。
    鉴权开启时只有登录用户算数 —— 否则改个头就能看别人的设计。
    """
    try:
        user = getattr(request.state, "user", None) if request is not None else None
    except Exception:  # noqa: BLE001
        user = None
    if user:
        return str(user["username"])
    raw = ""
    try:
        if request is not None:
            raw = request.headers.get("x-eda-user") or ""
    except Exception:  # noqa: BLE001
        raw = ""
    raw = raw or os.environ.get("EDA_AGENT_DEFAULT_USER", "") or "local"
    raw = re.sub(r"[^A-Za-z0-9_\-.\u4e00-\u9fa5]", "", str(raw))[:24]
    return raw or "local"


def _require(request: "Request", need: str = "editor") -> dict | None:
    """鉴权守卫：开启时必须登录，且角色不低于 need。

    关闭鉴权时（默认）直接放行，返回 None —— 保持 v3.1 的单机体验不变。
    """
    user = getattr(request.state, "user", None)
    if auth_mod.enabled() and user is None:
        raise HTTPException(status_code=401, detail="未登录或令牌已失效",
                            headers={"WWW-Authenticate": "Bearer"})
    if not auth_mod.can(user, need):
        raise HTTPException(status_code=403, detail="权限不足：需要 %s 角色" % need)
    return user


def _metric_route(path: str) -> str:
    """把 /api/jobs/ab12cd 这类动态路径归一成 /api/jobs/{id}，避免指标基数爆炸。"""
    p = re.sub(r"/api/(jobs|history|library|versions|auth/users|auth/tokens)/[^/]+",
               r"/api/\1/{id}", path or "")
    p = re.sub(r"/share/[^/]+", "/share/{id}", p)
    return p[:80] or "/"


def _consume_quota(owner: str) -> dict:
    """占用一次"生成"配额；用完了抛 429。只读操作不占配额。"""
    ok, st = limits_mod.consume_design(owner)
    if not ok:
        metrics_mod.inc("quota_exceeded")
        raise HTTPException(
            status_code=429,
            detail="今日生成配额已用完（%d 次/天）。明天自动重置，或让管理员调 EDA_AGENT_DAILY_DESIGN_QUOTA。"
                   % st.get("limit", 0),
            headers={"Retry-After": "3600"})
    return st


def _client_ip(request: "Request") -> str:
    try:
        return request.client.host if request.client else ""
    except Exception:  # noqa: BLE001
        return ""


def _status_dict():
    from .agent.llm import LLMClient
    client = LLMClient()
    s = config.llm_settings()
    if client.workbuddy_ready:
        model, base = client.wb_model, client.wb_endpoint
    elif client.api_key:
        model, base = client.model, client.base_url
    elif client.free_enabled:
        model, base = s["free_model"], s["free_base_url"]
    else:
        model, base = None, None
    kicad = kicad_detect.detect()
    return {
        "llm_available": client.available,
        "llm_mode": client.mode,
        "llm_model": model,
        "llm_base_url": base,
        # 兼容 v1 字段：探测到的 exe 路径或友好提示
        "kicad_cli": kicad["path"] or "未探测（本机可能未安装 KiCad，不影响生成原理图文件）",
        # v2.0.1：结构化探测结果，供状态栏与设置面板展示
        "kicad": {
            "found": kicad["found"],
            "path": kicad["path"],
            "version": kicad["version"],
            "source": kicad["source"],
            "checked_count": kicad["checked_count"],
            "hint": kicad["hint"],
        },
        "version": config.APP_VERSION,
        "frozen": config.IS_FROZEN,
        "platform": platform.system(),
        "output_dir": config.OUTPUT_DIR,
        "data_dir": config.USER_DATA_DIR,
    }


def _safe_path(path: str):
    """路径安全校验：只允许访问输出目录内的文件"""
    out = os.path.abspath(config.OUTPUT_DIR)
    full = os.path.abspath(path)
    if not full.startswith(out) or not os.path.isfile(full):
        raise HTTPException(status_code=404, detail="文件不存在或不允许访问")
    return full


def _selfcheck_markdown(sc: dict) -> str:
    """把自检报告渲染成 Markdown（工程包内可下载）。"""
    if not sc or sc.get("summary", "").startswith("未执行"):
        return "# 自检报告\n\n未执行自检。\n"
    lines = [
        "# 电路自检报告",
        "",
        "- **结论**：%s" % sc.get("summary", "—"),
        "- **评分**：%s / 100" % sc.get("score", "—"),
        "- **错误 / 警告**：%s / %s" % (sc.get("error_count", 0), sc.get("warning_count", 0)),
        "- **耗时**：%s ms" % sc.get("elapsed_ms", "—"),
        "",
        "## 通电模拟（静态电气推理）",
        "",
        "- 判定：**%s**" % (sc.get("power_on", {}).get("verdict") or "—"),
        "- 电源回路闭合：%s" % ("是" if sc.get("power_on", {}).get("power_loop_closed") else "否"),
        "- 信号链可达：%s" % ("是" if sc.get("power_on", {}).get("signal_chain_reachable") else "否"),
        "- 到达元件：%s / %s" % (sc.get("power_on", {}).get("components_reached", "—"),
                              sc.get("power_on", {}).get("components_total", "—")),
        "",
        "## 问题清单",
    ]
    issues = sc.get("issues") or []
    if not issues:
        lines.append("")
        lines.append("未发现问题。")
    else:
        lines.append("")
        lines.append("| 级别 | 代码 | 说明 |")
        lines.append("|---|---|---|")
        for i in issues:
            lines.append("| %s | %s | %s |" % (i.get("severity"), i.get("code"),
                                              str(i.get("message")).replace("|", "\\|")))
    fixes = sc.get("fixes") or []
    if fixes:
        lines += ["", "## 自动修正", ""]
        lines += ["- " + f for f in fixes]
    lines += ["", "---", "", "> 通电模拟为基于网表的静态电气推理，不是 SPICE 瞬态仿真；",
              "> 实际焊接上电前请用万用表确认电源电压与极性。"]
    return "\n".join(lines) + "\n"


def assemble_result(design: dict, requirement: str, mode: str,
                    difficulty: str = "intermediate", style: str = "classic",
                    project_name: str | None = None, session: str | None = None,
                    expect_chips=None, expect_features=None) -> dict:
    """设计 JSON → 完整结果包（工程文件 + SVG + 报告 + zip）"""
    project_name = project_name or _slugify(design.get("title", "circuit"))
    session = session or uuid.uuid4().hex[:8]
    out_dir = os.path.join(config.OUTPUT_DIR, session, project_name)
    files = build_project_files(design, out_dir, project_name)

    # v2.3：agent 只摆件，连线交给 Freerouting 自动布线。
    # 布线失败（未安装 / 超时 / 无走线）时保留带飞线的原始 PCB，绝不让生成失败。
    routing = {"ok": False, "skipped": True, "stats": {}, "error": ""}
    auto_route = os.environ.get("EDA_AI_AUTOROUTE", "1") != "0"
    if auto_route:
        try:
            from . import freerouting
            pcb_text = _read(files["pcb"])
            result = freerouting.route_board(design, pcb_text, out_dir,
                                             timeout=int(os.environ.get("EDA_AI_ROUTE_TIMEOUT", "90")))
            if result["ok"]:
                with open(files["pcb"], "w", encoding="utf-8") as f:
                    f.write(result["pcb_text"])
                routing = {"ok": True, "skipped": False,
                           "stats": result["stats"], "error": ""}
            else:
                routing = {"ok": False, "skipped": False,
                           "stats": result["stats"], "error": result["error"]}
        except Exception as e:  # noqa: BLE001
            routing = {"ok": False, "skipped": False, "stats": {},
                       "error": "自动布线异常: %s" % e}

    # v2.4：布线后自检 → 通电模拟 → DRC 有问题则用更大间距重布一次。
    selfcheck = {"ok": True, "score": 100, "summary": "未执行自检",
                 "issues": [], "fixes": [], "power_on": {}, "kicad": {}}
    try:
        from .agent import selfcheck as sc

        report, fixed_design = sc.run_selfcheck(
            design, files,
            auto_fix_enabled=os.environ.get("EDA_AI_SELFCHECK_FIX", "1") != "0")
        selfcheck = report
        # DRC 有 error 且布线成功 → 加大焊盘余量重布一次（自动修正）
        drc_err = (report.get("kicad") or {}).get("drc", {}).get("errors", 0) or 0
        if (drc_err > 0 and routing.get("ok")
                and os.environ.get("EDA_AI_ROUTE_RETRY", "1") != "0"):
            os.environ["FREEROUTE_MARGIN"] = "0.8"
            pcb_text = _read(files["pcb"])
            retry = freerouting.route_board(design, pcb_text, out_dir, timeout=120)
            if retry["ok"]:
                with open(files["pcb"], "w", encoding="utf-8") as f:
                    f.write(retry["pcb_text"])
                report2, _ = sc.run_selfcheck(design, files, auto_fix_enabled=False)
                if report2.get("error_count", 99) < report.get("error_count", 99):
                    selfcheck = report2
                    selfcheck["fixes"] = (report.get("fixes") or []) + ["加大焊盘间距后重新布线"]
                    routing = {"ok": True, "skipped": False,
                               "stats": retry["stats"], "error": ""}
            os.environ.pop("FREEROUTE_MARGIN", None)
    except Exception as e:  # noqa: BLE001
        selfcheck = {"ok": False, "score": 0, "summary": "自检异常: %s" % e,
                     "issues": [], "fixes": [], "power_on": {}, "kicad": {}}

    report_md = work_report(design, requirement, mode)
    guide_md = operation_guide(design, project_name)
    hw_md = hardware_requirements(design)
    # v2.7：原理讲解 + 画图思路（含自检复盘），供学习/提交
    explain_md = explain_design(design, requirement=requirement, mode=mode,
                                selfcheck=selfcheck, project_name=project_name)
    for fname, content in (("工作汇报.md", report_md), ("操作指南.md", guide_md),
                           ("硬件需求.md", hw_md), ("原理讲解与画图思路.md", explain_md)):
        with open(os.path.join(out_dir, fname), "w", encoding="utf-8") as f:
            f.write(content)

    # 自检报告落盘（工程包内可下载）
    sc_md = _selfcheck_markdown(selfcheck)
    with open(os.path.join(out_dir, "自检报告.md"), "w", encoding="utf-8") as f:
        f.write(sc_md)

    # v3.0 绘图评价系统：三维评分（元件选取 / 连线 / 功能实现），写入结果 + 工程包
    try:
        evaluation = evaluate_design(design, requirement, selfcheck,
                                     explain_md=explain_md,
                                     expect_chips=expect_chips,
                                     expect_features=expect_features)
        ev_md = score_markdown(evaluation)
        try:
            metrics_mod.observe_score(evaluation.get("total"))
            metrics_mod.inc("designs_scored")
        except Exception:  # noqa: BLE001
            pass
    except Exception as e:  # noqa: BLE001
        evaluation = {"total": 0, "grade": "E", "grade_label": "评分异常",
                      "summary": "评分失败: %s" % e, "dimensions": {},
                      "deductions": [], "mode": "error"}
        ev_md = "评分失败：%s\n" % e
    with open(os.path.join(out_dir, "设计质量评分.md"), "w", encoding="utf-8") as f:
        f.write(ev_md)
    # 评分摘要附在讲解文档末尾，学习 / 提交时一并可见
    explain_md = explain_md.rstrip() + "\n\n---\n\n" + ev_md + "\n"
    with open(os.path.join(out_dir, "原理讲解与画图思路.md"), "w", encoding="utf-8") as f:
        f.write(explain_md)

    # v3.9.2：布线后的真实铜层走线图（工程图样式），入工程包 + 返回前端
    pcb_svg = ""
    try:
        from .kicad_gen.pcb_render import render_pcb_svg
        pcb_svg = render_pcb_svg(_read(files["pcb"]), title=design.get("title"))
        with open(os.path.join(out_dir, "PCB布线图.svg"), "w", encoding="utf-8") as f:
            f.write(pcb_svg)
        files["pcb_render"] = os.path.join(out_dir, "PCB布线图.svg")
    except Exception as e:  # noqa: BLE001
        pcb_svg = ""  # 渲染失败不阻塞主流程，工程包里仍有 .kicad_pcb 可打开

    zip_path = package_project(out_dir, project_name)  # 布线+自检+评分后再打包

    return {
        "design": design,
        "mode": mode,
        "session": session,
        "project_name": project_name,
        "style": style,
        "svg": build_svg(design, style),
        "pcb_svg": pcb_svg,
        "bom_md": _read(files["bom_md"]),
        "netlist_md": _read(files["netlist_md"]),
        "report_md": report_md,
        "guide_md": guide_md,
        "hardware_md": hw_md,
        "explain_md": explain_md,
        "download_zip": zip_path,
        "files": {k: os.path.basename(v) for k, v in files.items()},
        "output_dir": out_dir,
        "routing": routing,
        "selfcheck": selfcheck,
        "selfcheck_md": sc_md,
        "evaluation": evaluation,
        "evaluation_md": ev_md,
        "explain_md": explain_md,
    }


def _find_kicad():
    """兼容旧调用：委托给多策略探测器，返回可执行文件路径或 None。

    v2.0.1 起不再只查 C:\\Program Files\\KiCad，详见 backend/kicad_detect.py。
    """
    return kicad_detect.detect()["path"]


def _open_in_os(path: str):
    """在系统文件管理器中打开目录（桌面端可用）"""
    if platform.system() == "Windows":
        os.startfile(path)  # noqa: S606
    elif platform.system() == "Darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


# ---------------------------------------------------------------------------
# 一、v1 兼容接口
# ---------------------------------------------------------------------------
@app.get("/api/health")
def health():
    return {"status": "ok", "time": time.time(), "version": config.APP_VERSION}


@app.get("/api/status")
def status():
    return _status_dict()


@app.post("/api/generate")
def generate(req: GenerateRequest):
    """步骤一：自然语言 → 设计 JSON（BOM + 网表）"""
    try:
        design, mode, heal = generate_design_selfhealed(req.requirement, use_llm=req.use_llm)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"生成失败: {e}") from e
    return {"design": design, "mode": mode, "selfheal_trace": heal,
            "analysis": nlu.analyze(req.requirement)}


@app.post("/api/build")
def build(req: BuildRequest):
    """步骤二：设计 JSON → KiCad 工程文件 + BOM + 报告"""
    try:
        design = validate_design(req.design)
    except DesignError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    result = assemble_result(design, design.get("title", ""), "manual",
                             project_name=req.project_name)
    return {
        "session": result["session"],
        "project_name": result["project_name"],
        "files": list(result["files"].values()),
        "download_zip": result["download_zip"],
        "bom_md": result["bom_md"],
        "netlist_md": result["netlist_md"],
        "report_md": result["report_md"],
        "guide_md": result["guide_md"],
        "hardware_md": result["hardware_md"],
        "explain_md": result["explain_md"],
    }


@app.post("/api/design")
def design_once(req: GenerateRequest, request: Request):
    """一步到位：自然语言 → 完整工程 + 全部报告 + 三维评分 + 实时构图 SVG"""
    _consume_quota(_owner(request))
    design, mode, heal = generate_design_selfhealed(
        req.requirement, use_llm=req.use_llm, difficulty=req.difficulty)
    result = assemble_result(design, req.requirement, mode, req.difficulty, req.style,
                             expect_chips=req.expect_chips,
                             expect_features=req.expect_features)
    result["keywords"] = extract_keywords(req.requirement)
    result["analysis"] = nlu.analyze(req.requirement)
    result["selfheal_trace"] = heal
    return result


@app.post("/api/score")
def score_design(req: ScoreRequest):
    """v3.0 独立评分：对已有设计打分（不必重新生成）。

    默认从需求自动抽取评价基准；显式给定期望时切换为对标模式。
    """
    try:
        ev = evaluate_design(req.design, req.requirement, req.selfcheck,
                             expect_chips=req.expect_chips,
                             expect_features=req.expect_features)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="评分失败: %s" % e) from e
    return {"ok": True, "evaluation": ev, "evaluation_md": score_markdown(ev)}


# ---------------------------------------------------------------------------
# v3.1 异步任务队列：长耗时设计不再占用 HTTP 连接
# ---------------------------------------------------------------------------
@app.post("/api/jobs/submit")
def job_submit(req: JobSubmitRequest, request: Request):
    """提交异步设计任务；重复需求在幂等窗口内返回同一任务。"""
    _consume_quota(_owner(request))
    payload = req.model_dump(exclude={"idempotency_key"})
    payload["owner"] = _owner(request)
    payload["quota_prepaid"] = True      # 入口已扣，避免生成分支再扣一次
    job, hit = job_manager.submit(payload, idempotency_key=req.idempotency_key)
    return {"ok": True, "job_id": job.id, "idempotent_hit": hit, "job": job.summary()}


@app.get("/api/jobs")
def job_list(limit: int = 20):
    """查看最近任务与队列状态。"""
    return {"ok": True, "jobs": job_manager.list(limit), "stats": job_manager.stats()}


@app.get("/api/jobs/{job_id}")
def job_get(job_id: str):
    """查询任务进度；succeeded 时附带完整结果。"""
    job = job_manager.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    data = job.summary()
    if job.status == "succeeded":
        data["result"] = job.result
    return {"ok": True, "job": data}


@app.get("/api/jobs/{job_id}/stream")
def job_stream(job_id: str):
    """SSE 进度流：每 0.6s 推送一次状态，终态自动结束。"""
    def gen():
        deadline = time.time() + 900
        while time.time() < deadline:
            job = job_manager.get(job_id)
            if not job:
                yield "data: " + json.dumps({"error": "任务不存在"}, ensure_ascii=False) + "\n\n"
                return
            yield "data: " + json.dumps(job.summary(), ensure_ascii=False) + "\n\n"
            if job.status in JOB_TERMINAL:
                return
            time.sleep(0.6)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/jobs/{job_id}/cancel")
def job_cancel(job_id: str):
    """协作式取消：running 任务在下一阶段检查点退出。"""
    ok = job_manager.cancel(job_id)
    return {"ok": ok, "job": job_manager.get(job_id).summary() if job_manager.get(job_id) else None}


@app.delete("/api/jobs/{job_id}")
def job_delete(job_id: str):
    return {"ok": job_manager.delete(job_id)}


@app.post("/api/revision")
def revision(req: RevisionRequest):
    """对话式实时修改（LLM 优先，离线规则兜底）"""
    try:
        new_design, mode, changes = apply_revision(req.design, req.instruction)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"修改失败: {e}") from e
    result = assemble_result(new_design, req.instruction, mode)
    result["changes"] = changes
    return result


@app.get("/api/download")
def download(path: str):
    """下载生成的 zip（path 为绝对路径，仅限输出目录内）"""
    return FileResponse(_safe_path(path), filename=os.path.basename(path))


@app.post("/api/open-kicad")
def open_kicad(req: OpenKicadRequest):
    """解压工程 zip，并用本机 KiCad 打开 .kicad_pro"""
    full = _safe_path(req.zip_path)
    info = kicad_detect.detect()
    kicad = info["path"]
    if not kicad:
        raise HTTPException(
            status_code=400,
            detail="未检测到本机 KiCad（已检查 %d 处）。%s" % (info["checked_count"], info["hint"]),
        )

    extract_dir = os.path.splitext(full)[0] + "_opened"
    os.makedirs(extract_dir, exist_ok=True)
    try:
        with zipfile.ZipFile(full) as z:
            z.extractall(extract_dir)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"解压失败: {e}") from e

    pro_files = glob.glob(os.path.join(extract_dir, "**", "*.kicad_pro"), recursive=True)
    if not pro_files:
        raise HTTPException(status_code=404, detail="工程包中未找到 .kicad_pro 文件")
    try:
        subprocess.Popen([kicad, pro_files[0]])
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"启动 KiCad 失败: {e}") from e
    return {"ok": True, "kicad": kicad, "project": pro_files[0]}


# ---------------------------------------------------------------------------
# v2.3：KiCad 实时联动（IPC）
# ---------------------------------------------------------------------------
@app.get("/api/kicad/ipc")
def kicad_ipc_status():
    """查询 KiCad IPC server 状态（实时绘图前置条件）。"""
    from . import kicad_live
    return kicad_live.ipc_status()


@app.post("/api/kicad/ipc/enable")
def kicad_ipc_enable():
    """开启 KiCad IPC API Server（需重启 KiCad 生效）。"""
    from . import kicad_live
    return kicad_live.enable_ipc()


class IpcPushRequest(BaseModel):
    design: dict
    pcb_path: str = Field("", description="已生成 PCB 的绝对路径（可选）")


@app.post("/api/kicad/ipc/push")
def kicad_ipc_push(req: IpcPushRequest):
    """把元件位置实时推送到已打开的 KiCad PCB（IPC）。"""
    from . import kicad_live
    result = kicad_live.push_preview(req.design, req.pcb_path)
    if not result.get("ok"):
        # IPC 不可用不算错误，返回 200 + 说明，前端可提示
        return {"ok": False, **result}
    return {"ok": True, **result}


# ---------------------------------------------------------------------------
# 二、v2 新增：NLU / 助手能力 / 统一对话
# ---------------------------------------------------------------------------
@app.post("/api/analyze")
def analyze(req: AnalyzeRequest):
    """实时 NLU 预览：前端输入框边打字边调用（建议 250ms 防抖）"""
    return nlu.analyze(req.text, has_design=req.has_design)


@app.get("/api/capabilities")
def capabilities():
    """助手能力档案 + 快捷指令 + 模板 + 动态欢迎语（前端启动时拉取）"""
    s = _status_dict()
    payload = assistant.capabilities_payload(s)
    payload["greeting"] = assistant.greeting(s)
    payload["templates"] = list_templates()
    payload["template_categories"] = list_template_categories()
    return payload


@app.post("/api/chat")
def chat_route(req: ChatRequest, request: Request):
    """统一对话入口（HTTP 包装）：取 X-EDA-User 后交给 handle_chat。"""
    return handle_chat(req, owner=_owner(request))


def handle_chat(req: ChatRequest, owner: str = "local"):
    """统一对话入口：意图识别 → 路由 → 生成/修改/解释/帮助 → 助手回复 + 结果

    前端只需调这一个接口，大幅简化交互逻辑，并天然拥有上下文记忆。
    异步任务线程也要走这里（不能直接调 HTTP 路由函数），所以拆成独立函数。
    """
    # 1. 会话（v3.1：按 X-EDA-User 分账，避免多人共用一台机器时串会话）
    owner = owner or "local"
    conv = STORE.get(req.session_id) if req.session_id else None
    if conv is not None and (conv.owner or "local") != owner:
        conv = None
    if conv is None:
        conv = STORE.current()
        if (conv.owner or "local") != owner:
            conv = STORE.create(owner=owner)
    if req.force_new:
        conv = STORE.create(owner=owner)

    message = (req.message or "").strip()
    if not message:
        raise HTTPException(status_code=400, detail="消息不能为空")

    has_design = bool(conv.design)
    analysis = nlu.analyze(message, has_design=has_design)
    intent = analysis["intent"]["name"]
    status_info = _status_dict()

    # v2.6：电子技术知识问答 —— 必须最前面短路，绝不累积进需求档案、绝不触发绘图
    if intent == "knowledge":
        kp = assistant.knowledge_reply(message, status_info)
        conv.add_turn("user", message, {"intent": "knowledge"})
        conv.add_turn("assistant", kp["reply"], {"intent": "knowledge"})
        STORE.commit()
        return {
            "reply": kp["reply"],
            "suggestions": kp["suggestions"],
            "actions": [],
            "intent": "knowledge",
            "intent_label": "电子技术问答",
            "analysis": analysis,
            "result": None,
            "changes": [],
            "session": conv.brief(),
            "session_id": conv.id,
            "has_design": has_design,
            "knowledge": {"hits": [
                {"id": h["id"], "title": h["title"], "cat": h["cat"], "score": h.get("score")}
                for h in kp["hits"]], "mode": kp["mode"]},
        }

    # v2.5：跨轮需求累积 —— 从日常对话的碎片里拼需求档案
    conv.remember_requirement(analysis, message)
    want_design, want_reason = dialogue.wants_design(message, analysis, conv.requirement, has_design)
    # 隐含绘图意图：NLU 没判 generate/revise，但档案已足够 + 语义像需求 → 当作生成
    if want_design and intent in ("unknown", "help", "status") and conv.requirement.signal_count() >= 2:
        intent = "revise" if has_design else "generate"
        analysis["intent"] = {"name": intent, "label": "生成电路" if not has_design else "修改电路",
                              "confidence": 0.7, "matched": ["跨轮需求累积"], "inferred": True}
    analysis["requirement"] = dialogue.build_digest(conv.requirement, message)

    # 明确要「换一个电路」时自动开新会话；口语推断出全新功能场景时也开新会话
    # （已有夜灯板，用户说"花盆忘浇水"→ 是新任务，不该在夜灯上改）
    new_scene = bool(analysis.get("colloquial")) and (
        analysis.get("intent", {}).get("label") == "口语化需求(推断)")
    if intent == "generate" and has_design and (
            new_scene or any(k in message for k in (
                "新做", "另外做", "重新做", "换一个电路", "再做一个", "从头做"))):
        conv = STORE.create()
        has_design = False
        analysis = nlu.analyze(message, has_design=False)

    ctx = {
        "has_design": has_design,
        "design": conv.design,
        "status": status_info,
        "style": req.style,
        "context_summary": conv.context_summary(),
    }
    reply_pack = assistant.build_reply(analysis, ctx)

    conv.add_turn("user", message, {"intent": intent, "confidence": analysis["confidence"]})
    conv.remember_keywords(analysis["keywords"])
    conv.last_intent = intent

    result = None
    changes = []

    # 2. 意图路由
    if intent in ("help", "status", "explain", "export", "render", "template", "reset"):
        if intent == "reset":
            conv = STORE.create()
            conv.add_turn("user", message, {"intent": intent})
            conv.remember_keywords(analysis["keywords"])
        elif intent == "explain" and has_design:
            reply_pack["reply"] = assistant.explain_design(conv.design)
        # 其余意图只回消息，由前端执行 action

    elif intent == "revise" and has_design:
        if not req.quota_prepaid:
            _consume_quota(owner)
        new_design, mode, changes = apply_revision(
            conv.design, message, analysis=analysis, context=conv.context_summary())
        result = assemble_result(new_design, message, mode, req.difficulty, req.style,
                                 project_name=req.project_name)
        result["keywords"] = nlu.keyword_terms(analysis)

    elif intent == "revise" and not has_design:
        # 用户想改但还没设计 → 转为生成
        analysis = nlu.analyze(message, has_design=False)
        reply_pack = assistant.build_reply(analysis, {**ctx, "has_design": False})
        if not req.quota_prepaid:
            _consume_quota(owner)
        design, mode, heal = generate_design_selfhealed(
            analysis.get("colloquial_expanded") or message,
            use_llm=req.use_llm, difficulty=req.difficulty,
            analysis=analysis, context=conv.context_summary())
        result = assemble_result(design, message, mode, req.difficulty, req.style,
                                 project_name=req.project_name)
        result["keywords"] = nlu.keyword_terms(analysis)
        result["selfheal_trace"] = heal

    else:  # generate / unknown
        if intent == "unknown" or (analysis["intent"].get("fallback") and not has_design):
            pass  # 仍然尝试生成，避免卡住用户
        # v2.8：口语化需求用扩写后的专业描述生成，保留用户原话作为报告里的需求原文
        gen_requirement = analysis.get("colloquial_expanded") or message
        if not req.quota_prepaid:
            _consume_quota(owner)
        design, mode, heal = generate_design_selfhealed(
            gen_requirement, use_llm=req.use_llm, difficulty=req.difficulty,
            analysis=analysis, context=conv.context_summary())
        result = assemble_result(design, message, mode, req.difficulty, req.style,
                                 project_name=req.project_name)
        result["keywords"] = nlu.keyword_terms(analysis)
        result["selfheal_trace"] = heal
        if analysis.get("colloquial"):
            result["colloquial_inference"] = analysis["colloquial"]

    # 3. 生成后的总结性回复（附加在意图回复之后）
    if result is not None:
        reply_pack["reply"] += "\n\n---\n\n" + assistant.success_reply(analysis, result, intent == "revise")
        if changes:
            reply_pack["reply"] += "\n\n**本次改动**：\n" + "\n".join("· " + c for c in changes)
        conv.design = result["design"]
        conv.project_name = result["project_name"]
        conv.zip_path = result["download_zip"]
        result["changes"] = changes

        # v2.5：版本快照 —— 同一任务可持续迭代、可回退
        snap = conv.snapshot("第 %d 版" % (conv.iteration + 1), changes)
        result["version"] = snap
        result["iteration"] = conv.iteration

        # v3.1：自动云同步（只在设置里打开 auto_push 时才推，失败绝不打断生成）
        try:
            if ws.get_settings().get("auto_push"):
                result["synced"] = ws.sync_push([conv], owner=owner)
        except Exception as e:  # noqa: BLE001
            result["synced"] = {"ok": False, "error": str(e)[:80]}

        # v2.5：任务特征归档到离线库（失败不影响生成结果）
        try:
            lib_meta = offline_library.archive(
                conv.design, message, analysis,
                name=conv.design.get("title", ""),
                project_name=conv.project_name,
            )
            result["archived"] = {"id": lib_meta["id"], "name": lib_meta["name"],
                                  "deduped": lib_meta.get("deduped", False)}
        except Exception as e:  # noqa: BLE001
            result["archived"] = {"error": str(e)[:80]}

    conv.add_turn("assistant", reply_pack["reply"], {"intent": intent})
    conv.requirement.confirmed = False  # 出图后重置确认态，等下一次新需求
    STORE.commit()

    return {
        "reply": reply_pack["reply"],
        "suggestions": reply_pack["suggestions"],
        "actions": reply_pack["actions"],
        "intent": intent,
        "intent_label": analysis["intent"]["label"],
        "analysis": analysis,
        "result": result,
        "changes": changes,
        "session": conv.brief(),
        "session_id": conv.id,
        "has_design": bool(conv.design),
    }


# ---------------------------------------------------------------------------
# 三、v2 新增：模板 / 会话 / 设置 / 导出 / 工具
# ---------------------------------------------------------------------------
@app.get("/api/templates")
def templates():
    return {"templates": list_templates()}


# ---------------------------------------------------------------------------
# v2.6：电子技术知识库（浏览 / 检索）
# ---------------------------------------------------------------------------
@app.get("/api/knowledge")
def knowledge_overview():
    """知识库总览：条目总数、分类、每个分类的标题列表。"""
    from . import knowledge as kb
    by_cat: dict = {}
    for item in kb.KNOWLEDGE:
        by_cat.setdefault(item["cat"], []).append({
            "id": item["id"], "title": item["title"],
            "short": item["short"], "aliases": item["aliases"][:3],
        })
    return {"total": len(kb.KNOWLEDGE), "categories": kb.categories(), "items": by_cat}


@app.post("/api/knowledge/search")
def knowledge_search(req: dict):
    """检索知识库（ publice 给前端做联想 / 直接查）。"""
    from . import knowledge as kb
    q = str((req or {}).get("query", "")).strip()
    hits = kb.search(q, top_n=int((req or {}).get("top_n", 3)))
    return {"query": q, "hits": hits,
            "answer": kb.format_answer(q, hits) if q else ""}


@app.get("/api/devices")
def device_search(q: str = "", limit: int = 20):
    """v3.1 结构化器件库检索：按型号/类别/别名/标签模糊匹配。"""
    from . import knowledge_db as kdb
    return {"ok": True, "stats": kdb.stats(), "devices": kdb.search_devices(q, limit)}


@app.post("/api/knowledge/semantic")
def knowledge_semantic(req: dict):
    """语义召回：把自然语言说法映射到已登记的功能条目。"""
    from . import knowledge_db as kdb
    q = str((req or {}).get("query", "")).strip()
    top_k = int((req or {}).get("top_k", 5))
    return {"query": q, "hits": kdb.semantic_features(q, top_k=top_k)}


@app.get("/api/knowledge/pending")
def knowledge_pending(limit: int = 50):
    """人工确认队列：低置信度语义映射等待审核。"""
    from . import knowledge_db as kdb
    return {"ok": True, "pending": kdb.pending_suggestions(limit)}


@app.post("/api/knowledge/review")
def knowledge_review(req: dict):
    from . import knowledge_db as kdb
    try:
        sid = int((req or {}).get("id"))
        accept = bool((req or {}).get("accept"))
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="需要 id 与 accept")
    return kdb.review_suggestion(sid, accept)


@app.post("/api/template")
def apply_template(req: TemplateRequest):
    """直接套用离线模板，返回完整结果包"""
    try:
        design = load_template_by_name(req.template_id)
    except DesignError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    conv = STORE.current()
    result = assemble_result(design, "套用模板：" + req.template_id, "template",
                             req.difficulty, req.style,
                             project_name=_slugify(design.get("title", "circuit")))
    result["keywords"] = []
    conv.design = design
    conv.project_name = result["project_name"]
    conv.zip_path = result["download_zip"]
    conv.add_turn("user", "套用模板：" + req.template_id, {"intent": "template"})
    conv.add_turn("assistant", "已套用模板「%s」。" % design.get("title", req.template_id))
    STORE.commit()
    return {"result": result, "session": conv.brief()}


# ---------------------------------------------------------------------------
# v2.5：离线板子库（归档 / 检索 / 增删改 / 直接调用）
# ---------------------------------------------------------------------------
@app.get("/api/library")
def library_list(category: str | None = None, source: str | None = None):
    return {"items": offline_library.list_items(category=category, source=source),
            "stats": offline_library.stats()}


@app.get("/api/library/search")
def library_search(q: str = "", top_k: int = 5):
    return {"items": offline_library.search(q, top_k=top_k), "query": q}


@app.get("/api/library/{item_id}")
def library_get(item_id: str):
    try:
        return offline_library.get_item(item_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@app.post("/api/library")
def library_add(req: LibraryItemRequest):
    if not req.design:
        raise HTTPException(status_code=400, detail="新增板子必须提供 design JSON")
    try:
        meta = offline_library.add_item(req.name or "未命名板子", req.description,
                                        req.category, req.design, req.tags)
        return {"ok": True, "item": meta}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.put("/api/library/{item_id}")
def library_update(item_id: str, req: LibraryItemRequest):
    patch = {k: v for k, v in (("name", req.name), ("description", req.description),
                               ("category", req.category), ("tags", req.tags)) if v is not None}
    try:
        return {"ok": True, "item": offline_library.update_item(item_id, patch)}
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@app.delete("/api/library/{item_id}")
def library_delete(item_id: str):
    try:
        ok = offline_library.delete_item(item_id)
        return {"ok": ok}
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e


@app.post("/api/library/use")
def library_use(req: LibraryUseRequest):
    """直接调用库里的板子：生成完整工程 + 自动布线 + 自检"""
    try:
        entry = offline_library.get_item(req.item_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    design = entry["design"]
    conv = STORE.current()
    result = assemble_result(design, "调用离线库：" + entry["meta"].get("name", req.item_id),
                             "library", req.difficulty, req.style,
                             project_name=_slugify(design.get("title", "circuit")))
    result["keywords"] = []
    conv.design = design
    conv.project_name = result["project_name"]
    conv.zip_path = result["download_zip"]
    conv.snapshot("调用库：" + entry["meta"].get("name", req.item_id))
    offline_library.mark_used(req.item_id)
    conv.add_turn("user", "调用离线库板子：" + entry["meta"].get("name", req.item_id))
    conv.add_turn("assistant", "已从离线库调出「%s」并生成工程。" % entry["meta"].get("name", req.item_id))
    STORE.commit()
    return {"result": result, "session": conv.brief(), "item": entry["meta"]}


@app.post("/api/library/archive-current")
def library_archive_current():
    """把当前会话的设计手动归档到离线库"""
    conv = STORE.current()
    if not conv.design:
        raise HTTPException(status_code=400, detail="当前会话还没有设计可归档")
    meta = offline_library.archive(
        conv.design, "手动归档：" + (conv.design.get("title") or conv.title),
        name=conv.design.get("title", conv.title),
        project_name=conv.project_name, dedupe=False,
    )
    return {"ok": True, "item": meta}


# ---------------------------------------------------------------------------
# v2.5：设计版本快照（同一任务内持续迭代、可回退）
# ---------------------------------------------------------------------------
@app.get("/api/versions")
def version_list(session_id: str | None = None):
    conv = STORE.get(session_id) if session_id else STORE.current()
    return {"versions": conv.version_list(), "iteration": conv.iteration}


@app.post("/api/version/rollback")
def version_rollback(req: VersionRequest):
    conv = STORE.get(req.session_id) if req.session_id else STORE.current()
    try:
        info = conv.rollback(req.version)
        # 回退后重新生成工程文件，保证 zip / 图与回退版本一致
        result = assemble_result(conv.design, "回退到 v%d" % req.version, "rollback",
                                 "intermediate", "classic",
                                 project_name=conv.project_name or _slugify(conv.design.get("title", "circuit")))
        conv.zip_path = result["download_zip"]
        STORE.commit()
        return {"ok": True, "rollback": info, "result": result, "session": conv.brief()}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@app.get("/api/history")
def history(request: Request):
    owner = _owner(request)
    cur = STORE.get(STORE._current_id) if STORE._current_id else None
    return {"sessions": STORE.list(owner=owner),
            "current_id": STORE._current_id if (cur and (cur.owner or "local") == owner) else None,
            "owner": owner}


@app.post("/api/session/new")
def session_new(request: Request):
    """新建会话（前端「新建」按钮），返回空会话与动态欢迎语"""
    conv = STORE.create(owner=_owner(request))
    return {
        "session": conv.brief(),
        "session_id": conv.id,
        "greeting": assistant.greeting(_status_dict()),
    }


@app.post("/api/history/activate")
def history_activate(req: HistoryActivateRequest):
    conv = STORE.activate(req.session_id)
    if not conv:
        raise HTTPException(status_code=404, detail="会话不存在")
    result = None
    if conv.design:
        # 重新组装完整结果包，让前端恢复后所有标签页与下载都能直接用
        result = assemble_result(conv.design, conv.title, "restored")
    return {"session": conv.to_dict(), "result": result}


@app.delete("/api/history/{session_id}")
def history_delete(session_id: str, request: Request):
    if not STORE.delete(session_id):
        raise HTTPException(status_code=404, detail="会话不存在")
    auth_mod.audit(_owner(request), "session_delete", target=session_id,
                   ip=_client_ip(request))
    return {"ok": True}


@app.delete("/api/history")
def history_clear():
    STORE.clear_all()
    STORE.create()
    return {"ok": True}


@app.get("/api/settings")
def get_settings():
    return config.public_settings()


@app.post("/api/settings")
def set_settings(data: dict):
    return config.apply_settings(data)


class LlmTestRequest(BaseModel):
    base_url: str = Field("", description="OpenAI 兼容接口根地址")
    api_key: str = Field("", description="API Key；留空则用当前生效配置")
    model: str = Field("", description="模型 ID；留空则用当前生效配置")


@app.post("/api/settings/test-llm")
def test_llm(req: LlmTestRequest):
    """测试大模型 API 连通性：发一条最小 chat 请求，返回延迟与模型回复摘要。

    不修改当前生效配置；前端可在"连接测试"通过后再点保存。
    """
    s = config.llm_settings()
    base = (req.base_url or s["base_url"]).rstrip("/")
    model = req.model or s["model"]
    key = req.api_key or s["api_key"]
    if not base:
        raise HTTPException(status_code=400, detail="请先填写接口地址 (Base URL)")
    if not model:
        raise HTTPException(status_code=400, detail="请先填写模型名称")

    import httpx

    url = base + "/chat/completions"
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": "回复 OK 两个字即可"}],
        "max_tokens": 16,
        "stream": False,
    }
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    t0 = time.time()
    try:
        with httpx.Client(timeout=20) as client:
            resp = client.post(url, json=payload, headers=headers)
        elapsed = round((time.time() - t0) * 1000)
        if resp.status_code >= 400:
            return {"ok": False, "status": resp.status_code,
                    "latency_ms": elapsed,
                    "error": resp.text[:300]}
        data = resp.json()
        content = ""
        try:
            content = data["choices"][0]["message"]["content"][:80]
        except (KeyError, IndexError, TypeError):
            content = json.dumps(data, ensure_ascii=False)[:80]
        return {"ok": True, "status": resp.status_code,
                "latency_ms": elapsed, "model": model,
                "reply": content}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "latency_ms": round((time.time() - t0) * 1000),
                "error": str(e)[:300]}


@app.post("/api/render")
def render(req: RenderRequest):
    """只重绘 SVG（切换板色 / 编辑 JSON 后刷新，无需重新生成工程文件）"""
    try:
        design = validate_design(req.design)
    except DesignError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"svg": build_svg(design, req.style), "style": req.style}


@app.post("/api/design-from-json")
def design_from_json(req: DesignFromJsonRequest):
    """编辑后的设计 JSON → 重新生成工程与预览（前端 JSON 编辑器「应用修改」）"""
    try:
        design = validate_design(req.design)
    except DesignError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    result = assemble_result(design, design.get("title", ""), "manual-json",
                             req.difficulty, req.style, project_name=req.project_name)
    conv = STORE.current()
    conv.design = design
    conv.project_name = result["project_name"]
    conv.zip_path = result["download_zip"]
    STORE.commit()
    return {"result": result, "session": conv.brief()}


@app.post("/api/export")
def export(req: ExportRequest):
    """导出单份文本（前端用 Blob 直接下载，无需落盘）"""
    design = req.design
    mapping = {
        "bom": ("BOM.md", bom_markdown(design)),
        "netlist": ("NETLIST.md", netlist_markdown(design)),
        "report": ("工作汇报.md", work_report(design, req.requirement, req.mode)),
        "guide": ("操作指南.md", operation_guide(design, _slugify(design.get("title", "circuit")))),
        "hardware": ("硬件需求.md", hardware_requirements(design)),
        "explain": ("原理讲解与画图思路.md", explain_design(
            design, requirement=req.requirement, mode=req.mode)),
        "design": ("design.json", __import__("json").dumps(design, ensure_ascii=False, indent=2)),
    }
    if req.kind == "all":
        text = "\n\n".join("# " + name + "\n\n" + content for name, content in mapping.values())
        return {"filename": "EDA-Agent-完整报告.md", "content": text, "mime": "text/markdown"}
    if req.kind not in mapping:
        raise HTTPException(status_code=400, detail="不支持的导出类型: " + req.kind)
    filename, content = mapping[req.kind]
    mime = "application/json" if req.kind == "design" else "text/markdown"
    return {"filename": filename, "content": content, "mime": mime}


@app.get("/api/file")
def get_file(path: str):
    """下载输出目录中的单个生成文件（BOM.md / design.json 等）"""
    return FileResponse(_safe_path(path), filename=os.path.basename(path))


@app.post("/api/open-folder")
def open_folder(data: dict | None = None):
    """在系统文件管理器打开目录（桌面端）"""
    target = (data or {}).get("path") or config.OUTPUT_DIR
    out = os.path.abspath(config.OUTPUT_DIR)
    full = os.path.abspath(target)
    if not (full == out or full.startswith(out)):
        full = out
    os.makedirs(full, exist_ok=True)
    try:
        _open_in_os(full)
        return {"ok": True, "path": full}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"打开目录失败: {e}") from e


# ---------------------------------------------------------------------------
# 四、v2.0.1 新增：KiCad 安装探测与手动配置
# ---------------------------------------------------------------------------
@app.get("/api/kicad")
def kicad_info():
    """KiCad 探测详情：路径 / 版本 / 来源 / 检查过的位置 / 建议"""
    return kicad_detect.detect()


@app.post("/api/kicad/detect")
def kicad_redetect():
    """强制重新探测（绕过 30 秒缓存）"""
    return kicad_detect.detect(force=True)


@app.post("/api/kicad/config")
def kicad_set_path(data: dict):
    """手动指定 kicad.exe 路径或安装目录；传空字符串表示恢复自动探测。

    路径会持久化到 ~/.eda-agent/settings.json，重启后依然生效。
    """
    raw = str((data or {}).get("path", "")).strip()
    normalized = kicad_detect.normalize_manual(raw) if raw else ""
    if normalized and not os.path.isfile(normalized):
        raise HTTPException(status_code=400, detail="路径不存在或不是文件：%s" % normalized)
    config.RUNTIME["kicad_path"] = normalized
    config.apply_settings({"kicad_path": normalized})
    kicad_detect.invalidate()
    return kicad_detect.detect(force=True)


@app.get("/api/app-info")
def app_info():
    """桌面窗口 / 关于面板使用"""
    return {
        "name": config.APP_NAME,
        "version": config.APP_VERSION,
        "frozen": config.IS_FROZEN,
        "desktop": bool(os.environ.get("EDA_AGENT_DESKTOP")),
        "platform": platform.system(),
        "python": platform.python_version(),
        "data_dir": config.USER_DATA_DIR,
        "output_dir": config.OUTPUT_DIR,
    }


class ReportExportRequest(BaseModel):
    session_id: str | None = Field(None, description="会话 id；空则用当前会话")
    title: str = Field("", description="报告标题（可选）")


@app.post("/api/report/export")
def report_export(req: ReportExportRequest, request: Request):
    """导出单板报告：优先 PDF（本机 Chrome/Edge 打印），否则回退单文件 HTML。"""
    _require(request, "viewer")
    sid = req.session_id or STORE._current_id
    conv = STORE.get(sid) if sid else None
    if conv is None or not conv.design:
        raise HTTPException(status_code=400, detail="该会话还没有设计，先出一版再导出")
    # 用会话里最后一次结果包（含 score/selfcheck/svg）；没有就现场组装一次
    result = getattr(conv, "last_result", None)
    if not result:
        requirement = conv.title or ""
        result = assemble_result(conv.design, requirement, "cached", "intermediate",
                                 "classic", project_name=conv.project_name,
                                 session=conv.id)
    title = req.title or ("EDA Agent 设计报告 · %s" % (conv.title or "未命名"))
    info = report_pdf.export_report(
        [{"result": result, "requirement": conv.title or ""}],
        slug=_slugify(conv.title or "report"), title=title,
        subtitle="需求原文：%s" % (conv.title or ""))
    auth_mod.audit(_owner(request), "report_export", target=sid,
                   detail=info["mode"], ip=_client_ip(request))
    return {"ok": True, "session_id": sid, **info,
            "download_url": "/api/report/download?name=%s" % quote(info["name"])}


@app.get("/api/report/download")
def report_download(name: str):
    """按文件名下载报告（限定在 reports 目录内，防目录穿越）。"""
    raw = str(name or "")
    # 显式挡掉路径分隔符与上跳，比 basename 默默擦掉更诚实（用户能看出被拒了）
    if not raw or any(ch in raw for ch in ("/", "\\", "..")):
        raise HTTPException(status_code=400, detail="文件名不合法")
    base = os.path.basename(raw)
    if not base.lower().endswith((".pdf", ".html")):
        raise HTTPException(status_code=400, detail="文件名不合法")
    path = os.path.join(config.OUTPUT_DIR, "reports", base)
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="报告不存在")
    mt = "application/pdf" if base.lower().endswith(".pdf") else "text/html; charset=utf-8"
    return FileResponse(path, filename=base, media_type=mt)


@app.post("/api/batch/{batch_id}/report")
def batch_report(batch_id: str, request: Request):
    """把整批成功项合成一份报告（每块板一页）。"""
    info = batch_mod.summary(batch_id)
    if not info:
        raise HTTPException(status_code=404, detail="批量任务不存在")
    boards = []
    for it in info["items"]:
        if it["status"] != "succeeded":
            continue
        job = job_manager.get(it["job_id"])
        inner = (job.result or {}).get("result") if job else None
        if inner:
            boards.append({"result": inner, "requirement": it["requirement"],
                           "index": it["index"]})
    if not boards:
        raise HTTPException(status_code=400, detail="还没有成功的板子可出报告")
    out = report_pdf.export_report(
        boards, slug="batch_" + batch_id, title="EDA Agent 批量设计报告",
        subtitle="批次 %s · %d 块板" % (batch_id, len(boards)))
    auth_mod.audit(_owner(request), "batch_report", target=batch_id,
                   detail="%d 块 · %s" % (len(boards), out["mode"]), ip=_client_ip(request))
    return {"ok": True, "boards": len(boards), **out,
            "download_url": "/api/report/download?name=%s" % quote(out["name"])}


# ---------------------------------------------------------------------------
# 四、v3.5 批量绘图
# ---------------------------------------------------------------------------
class BatchSubmitRequest(BaseModel):
    """批量需求：可传多行文本，也可传数组。"""
    text: str = Field("", description="多行需求，一行一条（# 开头视为注释）")
    items: list[str] | None = Field(None, description="需求数组（与 text 合并）")
    difficulty: str = Field("intermediate")
    style: str = Field("classic")
    use_llm: bool | None = Field(None)
    project_prefix: str = Field("batch", description="工程名前缀，实际为 prefix_01 …")
    budget: int | None = Field(None, description="本批最多跑几条；空则按剩余配额")


@app.post("/api/batch/submit")
def batch_submit(req: BatchSubmitRequest, request: Request):
    """提交一批需求：逐条入队，一次检查配额。"""
    _require(request, "editor")
    owner = _owner(request)
    reqs = batch_mod.parse_requirements(req.text, req.items)
    if not reqs:
        raise HTTPException(status_code=400, detail="没有解析到有效需求（一行一条）")
    try:
        info = batch_mod.create_batch(reqs, owner, difficulty=req.difficulty,
                                      style=req.style, use_llm=req.use_llm,
                                      project_prefix=req.project_prefix or "batch",
                                      budget=req.budget)
    except ValueError as e:
        metrics_mod.inc("batch_rejected")
        code = 429 if ("配额" in str(e) or "预算" in str(e)) else 400
        raise HTTPException(status_code=code, detail=str(e)) from e
    metrics_mod.inc("batch_submitted")
    auth_mod.audit(owner, "batch_submit", target=info["id"],
                   detail="%d 条" % info["total"], ip=_client_ip(request))
    return {"ok": True, **info}


@app.get("/api/batch")
def batch_list(request: Request, limit: int = 10):
    owner = _owner(request)
    # 管理员能看全部；其他人只看自己的
    user = getattr(request.state, "user", None)
    who = None if (user and user.get("role") == "admin") else owner
    return {"ok": True, "batches": batch_mod.list_batches(who, limit)}


@app.get("/api/batch/{batch_id}/budget")
def batch_budget(batch_id: str):
    """本批预算：reserved（预扣）/ refunded（失败返还）/ consumed（净消耗）。"""
    info = batch_mod.budget_view(batch_id)
    if not info:
        raise HTTPException(status_code=404, detail="批量任务不存在")
    return {"ok": True, **info}


class BatchRetryRequest(BaseModel):
    which: str = Field("failed", description="failed / pending / all")
    indexes: list[int] | None = Field(None, description="精确指定条目序号")


@app.post("/api/batch/{batch_id}/retry")
def batch_retry(batch_id: str, req: BatchRetryRequest, request: Request):
    """断点续跑：只补失败/取消的条目，生成子批次（parent 指回原批次）。"""
    _require(request, "editor")
    try:
        info = batch_mod.retry_batch(batch_id, which=req.which, indexes=req.indexes)
    except ValueError as e:
        msg = str(e)
        code = 429 if "配额" in msg or "预算" in msg else 400
        raise HTTPException(status_code=code, detail=msg) from e
    auth_mod.audit(_owner(request), "batch_retry", target=batch_id,
                   detail="%s -> %s" % (info["id"], info["total"]),
                   ip=_client_ip(request))
    return {"ok": True, **info}


@app.get("/api/batch/{batch_id}")
def batch_detail(batch_id: str):
    info = batch_mod.summary(batch_id)
    if not info:
        raise HTTPException(status_code=404, detail="批量任务不存在")
    return {"ok": True, **info}


@app.post("/api/batch/{batch_id}/cancel")
def batch_cancel(batch_id: str, request: Request):
    n = batch_mod.cancel_batch(batch_id)
    auth_mod.audit(_owner(request), "batch_cancel", target=batch_id, detail=str(n),
                   ip=_client_ip(request))
    return {"ok": True, "cancelled": n}


@app.get("/api/batch/{batch_id}/export")
def batch_export(batch_id: str, request: Request):
    path, info = batch_mod.export_zip(batch_id)
    if not path:
        raise HTTPException(status_code=400, detail=info.get("error", "无法打包"))
    auth_mod.audit(_owner(request), "batch_export", target=batch_id,
                   detail=info.get("name", ""), ip=_client_ip(request))
    return FileResponse(path, filename=os.path.basename(path),
                        media_type="application/zip")


# ---------------------------------------------------------------------------
# 五、v3.3 工作区备份与恢复
# ---------------------------------------------------------------------------
class BackupExportRequest(BaseModel):
    with_auth: bool = Field(False, description="是否包含账号库（含密码哈希，慎用）")
    note: str = Field("", description="备注")


class BackupImportRequest(BaseModel):
    path: str | None = Field(None, description="本机 .edabak 路径")
    base64: str | None = Field(None, description="备份包 base64")


@app.get("/api/backup/stats")
def backup_stats(request: Request):
    _require(request, "admin")
    return {"ok": True, **backup_mod.stats()}


@app.get("/api/backup/list")
def backup_list(request: Request):
    _require(request, "admin")
    return {"ok": True, "items": backup_mod.list_backups()}


@app.post("/api/backup/export")
def backup_export(req: BackupExportRequest, request: Request):
    """打包整个工作区（会话 / 项目包 / 分享页 / 知识库 / 设置）。"""
    _require(request, "admin")
    info = backup_mod.export_backup(with_auth=req.with_auth, note=req.note)
    auth_mod.audit(_owner(request), "backup_export", target=info["name"],
                   detail="auth=%s %dB" % (req.with_auth, info["bytes"]),
                   ip=_client_ip(request))
    return {"ok": True, **info}


@app.get("/api/backup/download")
def backup_download(name: str, request: Request):
    _require(request, "admin")
    p = backup_mod.bundle_path(name)
    if not p:
        raise HTTPException(status_code=404, detail="备份包不存在")
    return FileResponse(p, filename=os.path.basename(p),
                        media_type="application/octet-stream")


@app.post("/api/backup/import")
def backup_import(req: BackupImportRequest, request: Request):
    """恢复备份：先自动存一份当前状态快照，再覆盖；恢复后重新加载会话。"""
    import base64 as _b64

    _require(request, "admin")
    raw = None
    if req.base64:
        try:
            raw = _b64.b64decode(req.base64)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=400, detail="base64 解码失败: %s" % e) from e
    elif req.path:
        p = str(req.path).strip()
        if not os.path.isfile(p):
            raise HTTPException(status_code=400, detail="文件不存在：%s" % p)
        with open(p, "rb") as f:
            raw = f.read()
    if not raw:
        raise HTTPException(status_code=400, detail="请提供 path 或 base64")
    try:
        info = backup_mod.import_backup(raw)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="恢复失败: %s" % e) from e
    try:
        reloaded = STORE.reload()
    except Exception:  # noqa: BLE001
        reloaded = {}
    auth_mod.audit(_owner(request), "backup_import",
                   detail="restored=%d" % len(info["restored"]), ip=_client_ip(request))
    return {"ok": True, "reloaded": reloaded, **info}


# ---------------------------------------------------------------------------
# 六、v3.2 账号与鉴权
# ---------------------------------------------------------------------------
# 写操作统一守卫：鉴权开启时，除少数公开入口外一律要 editor 及以上；
# 账号管理 / 系统设置 / 同步设置等敏感写操作要 admin。
_WRITE_OPEN = {"/api/auth/login", "/api/auth/bootstrap", "/api/auth/logout",
               "/api/auth/enable", "/api/auth/status"}
_WRITE_ADMIN_PREFIX = ("/api/auth/users", "/api/audit", "/api/settings",
                       "/api/kicad/config", "/api/workspace/settings")


class LoginRequest(BaseModel):
    username: str = Field(..., description="用户名")
    password: str = Field(..., description="密码")
    ttl_days: int | None = Field(None, description="令牌有效期（天），默认 30")


class BootstrapRequest(BaseModel):
    username: str = Field("admin", description="管理员用户名")
    password: str = Field("", description="留空则随机生成并写入 admin_password.txt")


class CreateUserRequest(BaseModel):
    username: str
    password: str
    role: str = Field("editor", description="admin / editor / viewer")
    display_name: str = Field("")


class RoleRequest(BaseModel):
    role: str = Field(..., description="admin / editor / viewer")


class PasswordRequest(BaseModel):
    password: str
    username: str | None = Field(None, description="管理员为他人改密时指定；本人改密留空")


class DisableRequest(BaseModel):
    disabled: bool = True


class AuthSwitchRequest(BaseModel):
    enabled: bool


@app.get("/api/auth/status")
def auth_status(request: Request):
    """鉴权状态：前端据此决定是否弹登录框。公开接口。"""
    user = getattr(request.state, "user", None)
    st = auth_mod.status()
    st["authenticated"] = bool(user)
    st["user"] = user
    return st


@app.post("/api/auth/bootstrap")
def auth_bootstrap(req: BootstrapRequest, request: Request):
    """首次初始化管理员；只在没有任何用户时可用。"""
    if not auth_mod.needs_bootstrap():
        raise HTTPException(status_code=400, detail="已存在用户，请直接登录")
    try:
        info = auth_mod.bootstrap_admin(req.username or "admin", req.password or "")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    auth_mod.audit(info["user"]["username"], "bootstrap_http", ip=_client_ip(request))
    # 初始化后直接发一个令牌，省一次登录
    tok = auth_mod.issue_token(info["user"]["username"], label="引导签发")
    return {"ok": True, "user": info["user"], "token": tok["token"],
            "expires_at": tok["expires_at"], "generated_password": info["password"],
            "password_file": info["password_file"]}


@app.post("/api/auth/login")
def auth_login(req: LoginRequest, request: Request):
    try:
        info = auth_mod.login(req.username, req.password, ip=_client_ip(request),
                              ttl=(req.ttl_days or 30) * 86400)
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e)) from e
    return {"ok": True, "token": info["token"], "expires_at": info["expires_at"],
            "user": info["user"]}


@app.post("/api/auth/logout")
def auth_logout(request: Request):
    raw = (request.headers.get("authorization") or "").strip()
    if raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    ok = auth_mod.revoke_token(raw) if raw else False
    user = getattr(request.state, "user", None)
    if user:
        auth_mod.audit(user["username"], "logout", ip=_client_ip(request))
    return {"ok": ok}


@app.get("/api/auth/me")
def auth_me(request: Request):
    user = getattr(request.state, "user", None)
    return {"authenticated": bool(user), "user": user,
            "enabled": auth_mod.enabled()}


@app.post("/api/auth/enable")
def auth_enable(req: AuthSwitchRequest, request: Request):
    """开关鉴权。关闭状态下谁都能开（本机信任）；开启后只有 admin 能改。"""
    current = getattr(request.state, "user", None)
    if auth_mod.enabled() and not auth_mod.can(current, "admin"):
        raise HTTPException(status_code=403, detail="只有管理员能修改鉴权开关")
    if req.enabled and auth_mod.needs_bootstrap():
        raise HTTPException(status_code=400, detail="请先创建管理员账号再开启鉴权")
    auth_mod.set_enabled(req.enabled)
    who = (current or {}).get("username") or "local"
    auth_mod.audit(who, "auth_toggle", detail="enabled=%s" % req.enabled,
                   ip=_client_ip(request))
    return {"ok": True, "enabled": auth_mod.enabled()}


@app.get("/api/auth/users")
def auth_users(request: Request):
    _require(request, "admin")
    return {"users": auth_mod.list_users()}


@app.post("/api/auth/users")
def auth_users_create(req: CreateUserRequest, request: Request):
    _require(request, "admin")
    try:
        user = auth_mod.create_user(req.username, req.password, req.role, req.display_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    auth_mod.audit(_owner(request), "user_create", target=user["username"],
                   detail=user["role"], ip=_client_ip(request))
    return {"ok": True, "user": user}


@app.post("/api/auth/users/{username}/role")
def auth_user_role(username: str, req: RoleRequest, request: Request):
    _require(request, "admin")
    if not auth_mod.get_user(username):
        raise HTTPException(status_code=404, detail="用户不存在")
    try:
        auth_mod.set_role(username, req.role)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    auth_mod.audit(_owner(request), "user_role", target=username, detail=req.role,
                   ip=_client_ip(request))
    return {"ok": True, "user": auth_mod.get_user(username)}


@app.post("/api/auth/users/{username}/disabled")
def auth_user_disable(username: str, req: DisableRequest, request: Request):
    _require(request, "admin")
    if username == _owner(request) and req.disabled:
        raise HTTPException(status_code=400, detail="不能禁用自己")
    if not auth_mod.set_disabled(username, req.disabled):
        raise HTTPException(status_code=404, detail="用户不存在")
    auth_mod.audit(_owner(request), "user_disable", target=username,
                   detail=str(req.disabled), ip=_client_ip(request))
    return {"ok": True, "user": auth_mod.get_user(username)}


@app.post("/api/auth/users/{username}/password")
def auth_user_password(username: str, req: PasswordRequest, request: Request):
    """本人改密，或 admin 替他人重置。改密后该用户所有令牌吊销。"""
    me = getattr(request.state, "user", None)
    target = req.username or username
    if auth_mod.enabled():
        if me is None:
            raise HTTPException(status_code=401, detail="未登录")
        if me["username"] != target and me["role"] != "admin":
            raise HTTPException(status_code=403, detail="只能修改自己的密码")
    try:
        ok = auth_mod.set_password(target, req.password)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not ok:
        raise HTTPException(status_code=404, detail="用户不存在")
    auth_mod.audit((me or {}).get("username") or "local", "password_change",
                   target=target, ip=_client_ip(request))
    return {"ok": True, "note": "该用户已有令牌已全部吊销，需要重新登录"}


@app.delete("/api/auth/users/{username}")
def auth_user_delete(username: str, request: Request):
    _require(request, "admin")
    if username == _owner(request):
        raise HTTPException(status_code=400, detail="不能删除自己")
    if not auth_mod.delete_user(username):
        raise HTTPException(status_code=404, detail="用户不存在")
    auth_mod.audit(_owner(request), "user_delete", target=username, ip=_client_ip(request))
    return {"ok": True}


@app.get("/api/auth/tokens")
def auth_tokens(request: Request):
    user = getattr(request.state, "user", None)
    if auth_mod.enabled() and user is None:
        raise HTTPException(status_code=401, detail="未登录")
    who = (user or {}).get("username") or _owner(request)
    return {"username": who, "tokens": auth_mod.list_tokens(who)}


@app.delete("/api/auth/tokens/{token_id}")
def auth_token_revoke(token_id: str, request: Request):
    user = getattr(request.state, "user", None)
    if auth_mod.enabled() and user is None:
        raise HTTPException(status_code=401, detail="未登录")
    who = (user or {}).get("username") or _owner(request)
    ok = auth_mod.revoke_token_id(who, token_id)
    if not ok:
        raise HTTPException(status_code=404, detail="令牌不存在")
    auth_mod.audit(who, "token_revoke", target=token_id, ip=_client_ip(request))
    return {"ok": True}


@app.get("/api/local-model")
def local_model_status():
    """本地小模型状态（v3.4）：是否启用、后端类型、adapter 路径、阈值、加载/错误信息。

    前端「运行状态」与运维排查都用它 —— 模型没加载成功时这里能看到具体原因，
    而不是只能从"效果好像不对"反推。
    """
    from .agent.local_model import local_router
    st = local_router.status()
    st["enabled_env"] = os.environ.get("EDA_AGENT_USE_LOCAL_MODEL", "")
    st["base_dir"] = os.environ.get("EDA_AGENT_LOCAL_BASE", "")
    return st


@app.get("/api/limits")
def limits_view(request: Request):
    """当前身份的限制用量：滑动窗口 + 当日生成配额。"""
    user = getattr(request.state, "user", None)
    who = (user or {}).get("username") or _owner(request)
    data = limits_mod.summary(who)
    data["identity"] = who
    return data


@app.post("/api/limits/reset")
def limits_reset(request: Request, username: str | None = None):
    """清零当日生成配额（管理员清某人或全部）。"""
    _require(request, "admin")
    limits_mod.reset_quota(username)
    auth_mod.audit(_owner(request), "quota_reset", target=username or "*",
                   ip=_client_ip(request))
    return {"ok": True, "reset": username or "all"}


@app.get("/api/metrics")
def metrics_view(request: Request, format: str = "json"):
    """运行指标：默认 JSON（前端健康页），format=prometheus 输出文本格式（接监控）。"""
    if format.lower() in ("prometheus", "prom", "text"):
        return PlainTextResponse(metrics_mod.prometheus(),
                                 media_type="text/plain; version=0.0.4; charset=utf-8")
    data = metrics_mod.snapshot()
    data["auth"] = {"enabled": auth_mod.enabled(),
                    "users": auth_mod.user_count()}
    return data


@app.get("/api/audit")
def audit_query(request: Request, limit: int = 100, offset: int = 0,
                username: str | None = None, action: str | None = None,
                keyword: str | None = None, since_hours: float | None = None):
    """审计查询（管理员）。支持分页、按用户/动作过滤、关键字与时间窗口。"""
    _require(request, "admin")
    since = (time.time() - since_hours * 3600) if since_hours else None
    items, total = auth_mod.query_audit(limit=limit, username=username, action=action,
                                        offset=offset, keyword=keyword, since=since,
                                        with_total=True)
    return {"items": items, "total": total, "offset": offset, "limit": limit,
            "actions": auth_mod.audit_actions()}


@app.post("/api/auth/tokens/purge")
def auth_token_purge(request: Request):
    """清理已过期 / 已吊销的令牌记录（管理员清全库，其他人只清自己的）。"""
    user = getattr(request.state, "user", None)
    if auth_mod.enabled() and user is None:
        raise HTTPException(status_code=401, detail="未登录")
    if user and user["role"] == "admin":
        n = auth_mod.purge_tokens(None)
    else:
        n = auth_mod.purge_tokens((user or {}).get("username") or _owner(request))
    auth_mod.audit((user or {}).get("username") or _owner(request), "token_purge",
                   detail=str(n), ip=_client_ip(request))
    return {"ok": True, "deleted": n}


# ---------------------------------------------------------------------------
# 六、v3.1 工作空间：项目包 / 分享 / 云同步 / 多用户骨架
# ---------------------------------------------------------------------------
class WorkspaceExportRequest(BaseModel):
    session_id: str | None = Field(None, description="要导出的会话；空则用当前会话")


class WorkspaceImportRequest(BaseModel):
    path: str | None = Field(None, description="本机 .edaproj 路径")
    base64: str | None = Field(None, description="项目包内容的 base64（网页上传用）")
    name: str = Field("", description="文件名，仅用于回显")


class WorkspaceSyncRequest(BaseModel):
    action: str = Field("push", description="push=推送 / pull=拉取")
    session_ids: list[str] | None = Field(None, description="只推这些会话；空则推全部有设计的会话")


class ShareRequest(BaseModel):
    session_id: str | None = Field(None, description="要分享的会话；空则用当前会话")


@app.get("/api/workspace/status")
def workspace_status(request: Request):
    """同步配置与当前可用性；前端「工作台」面板用它渲染状态。"""
    st = ws.sync_status()
    st["owner"] = _owner(request)
    st["shares"] = len(ws.list_shares())
    return st


@app.post("/api/workspace/settings")
def workspace_settings(data: dict):
    """保存同步设置（provider / dir / base_url / token / auto_push / owner）。"""
    saved = ws.save_settings(data or {})
    return {"ok": True, "settings": saved, "status": ws.sync_status()}


@app.post("/api/workspace/export")
def workspace_export(req: WorkspaceExportRequest, request: Request):
    """把会话导出成 .edaproj 项目包（zip：设计 + BOM + 评分 + 离线分享页）。"""
    owner = _owner(request)
    conv = STORE.get(req.session_id) if req.session_id else STORE.current()
    if conv is None or (conv.owner or "local") != owner:
        raise HTTPException(status_code=404, detail="会话不存在")
    if not conv.design:
        raise HTTPException(status_code=400, detail="该会话还没有设计，先生成一版再导出")
    info = ws.export_bundle(conv, owner=owner)
    auth_mod.audit(owner, "project_export", target=info["name"],
                   detail="%dB" % info["bytes"], ip=_client_ip(request))
    return info


@app.get("/api/workspace/download")
def workspace_download(name: str):
    """下载本机导出的 .edaproj 项目包。"""
    p = ws.bundle_path(name)
    if not p:
        raise HTTPException(status_code=404, detail="项目包不存在")
    return FileResponse(p, filename=os.path.basename(p),
                        media_type="application/octet-stream")


@app.post("/api/workspace/import")
def workspace_import(req: WorkspaceImportRequest, request: Request):
    """导入项目包：本机路径或 base64 内容二选一。导入后可直接继续对话修改。"""
    import base64 as _b64

    owner = _owner(request)
    raw: bytes | None = None
    if req.base64:
        try:
            raw = _b64.b64decode(req.base64)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=400, detail="base64 解码失败: %s" % e) from e
    elif req.path:
        p = str(req.path).strip()
        if not os.path.isfile(p):
            raise HTTPException(status_code=400, detail="文件不存在：%s" % p)
        if not p.lower().endswith(ws.BUNDLE_EXT):
            raise HTTPException(status_code=400, detail="只支持 %s 项目包" % ws.BUNDLE_EXT)
        with open(p, "rb") as f:
            raw = f.read()
    if not raw:
        raise HTTPException(status_code=400, detail="请提供 path 或 base64")
    try:
        info = ws.import_bundle(raw, owner=owner)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="导入失败: %s" % e) from e
    STORE.commit()
    return info


@app.post("/api/workspace/sync")
def workspace_sync(req: WorkspaceSyncRequest, request: Request):
    """一键同步：push 把本机项目推到同步目录/端点，pull 把别处的拉回来。"""
    owner = _owner(request)
    action = (req.action or "push").lower()
    sessions = None
    auth_mod.audit(owner, "sync", detail=action, ip=_client_ip(request))
    if action == "push":
        if req.session_ids:
            sessions = [STORE.get(sid) for sid in req.session_ids]
        else:
            ids = [s["id"] for s in STORE.list(owner=owner) if s.get("has_design")]
            sessions = [STORE.get(sid) for sid in ids[:20]]
        return ws.sync_push([c for c in (sessions or []) if c], owner=owner)
    if action == "pull":
        return ws.sync_pull(owner=owner)
    raise HTTPException(status_code=400, detail="action 只支持 push / pull")


@app.get("/api/workspace/shares")
def workspace_shares():
    return {"shares": ws.list_shares()}


@app.post("/api/share")
def share_create(req: ShareRequest, request: Request):
    """生成只读分享页（单文件 HTML，离线双击可看），返回本机 URL。"""
    owner = _owner(request)
    conv = STORE.get(req.session_id) if req.session_id else STORE.current()
    if conv is None or (conv.owner or "local") != owner:
        raise HTTPException(status_code=404, detail="会话不存在")
    if not conv.design:
        raise HTTPException(status_code=400, detail="该会话还没有设计")
    info = ws.create_share(conv, owner=owner)
    auth_mod.audit(owner, "share_create", target=info["id"], ip=_client_ip(request))
    base = str(request.base_url).rstrip("/")
    info["absolute_url"] = base + info["url"]
    return info


@app.get("/share/{sid}", response_class=HTMLResponse)
def share_page(sid: str):
    """分享页（只读快照）。"""
    p = ws.get_share(sid)
    if not p:
        raise HTTPException(status_code=404, detail="分享页不存在或已过期")
    with open(p, "r", encoding="utf-8") as f:
        return HTMLResponse(f.read())


# ---------------------------------------------------------------------------
# 前端静态资源（挂在最后，避免覆盖 /api 路由）
# ---------------------------------------------------------------------------
if os.path.isdir(FRONTEND_DIR):
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="static")

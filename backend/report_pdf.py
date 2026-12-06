# -*- coding: utf-8 -*-
"""单板 / 批量报告导出（v3.5）。

目标：把结果页里那一堆东西（原理图、BOM、评分、自检、报告正文）变成一份能直接交上去的 A4 文档。

两条路，按本机条件自动选：
  1. 找到 Chrome / Edge → 用无头模式 `--print-to-pdf` 打真 PDF（矢量原理图、字体嵌入）；
  2. 找不到 → 只产出**单文件 HTML**，里面内嵌 SVG，用户浏览器 Ctrl+P 一样能存成 PDF，
     响应里明确告知走了哪条路（不假装成功）。

为什么不自己渲染 PDF（reportlab / weasyprint）：
  · reportlab 要手工排版表格与中文字体，能把原理图 SVG 完整吃进去还得先转 PNG，损失清晰度；
  · weasyprint 依赖 GTK 运行时，在 Windows 单文件打包里很难带；
  · 浏览器打印是**本机已有能力**，矢量 + 分页都由它负责，出错时还能退回 HTML，没有第三种失败态。
"""
from __future__ import annotations

import html
import os
import shutil
import subprocess
import time
from urllib.parse import quote

from . import config

_CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
]

_CSS = """
@page { size: A4; margin: 16mm 14mm 14mm; }
* { box-sizing: border-box; }
body { font-family: "Microsoft YaHei","Segoe UI",sans-serif; color:#1b1f27; font-size:10.4pt; line-height:1.7; margin:0; }
.board { page-break-after: always; }
.board:last-child { page-break-after: auto; }
.cover { border-bottom:3px solid #0E7A46; padding-bottom:10px; margin-bottom:14px; }
.cover h1 { font-size:20pt; margin:0 0 4px; color:#0E7A46; letter-spacing:-.01em; }
.cover .sub { color:#5b6b78; font-size:9.6pt; }
h2 { font-size:13pt; color:#12324a; margin:18px 0 8px; padding-bottom:4px; border-bottom:2px solid #e4efe9; }
h3 { font-size:11pt; color:#0E7A46; margin:12px 0 6px; }
p { margin:5px 0; }
.scores { display:flex; gap:8px; margin:10px 0 4px; }
.score-box { flex:1; border:1px solid #dbe7e1; border-radius:8px; padding:8px 10px; background:#f7fbf9; }
.score-box .k { font-size:8.8pt; color:#5b6b78; }
.score-box .v { font-size:15pt; font-weight:700; color:#0E7A46; font-family:"Cascadia Mono",Consolas,monospace; }
.schematic { border:1px solid #dbe7e1; border-radius:8px; padding:6px; background:#fff; text-align:center;
  page-break-inside: avoid; }
.schematic svg { max-width:100%; max-height:168mm; height:auto; }
table { page-break-inside: auto; }
h2 { page-break-after: avoid; }
table { width:100%; border-collapse:collapse; margin:8px 0 12px; font-size:9.4pt; }
th { background:#eef6f1; color:#12324a; text-align:left; padding:6px 8px; border:1px solid #dbe7e1; }
td { padding:5px 8px; border:1px solid #e3ece7; vertical-align:top; }
tr:nth-child(even) td { background:#fbfdfc; }
code { font-family:"Cascadia Mono",Consolas,monospace; font-size:9pt; background:#f2f5f7; padding:1px 4px; border-radius:3px; }
.muted { color:#5b6b78; font-size:9.2pt; }
.tag { display:inline-block; padding:1px 7px; border-radius:99px; font-size:8.6pt; border:1px solid #dbe7e1; }
.good { color:#0E7A46; border-color:#b9dcc8; background:#eef6f1; }
.bad { color:#b23a3a; border-color:#f0c9c9; background:#fdf1f1; }
.md { white-space:pre-wrap; font-size:9.6pt; }
"""


def chrome_path() -> str:
    p = os.environ.get("EDA_CHROME_PATH", "")
    if p and os.path.isfile(p):
        return p
    for c in _CHROME_CANDIDATES:
        if os.path.isfile(c):
            return c
    for name in ("chrome", "google-chrome", "chromium", "msedge"):
        found = shutil.which(name)
        if found:
            return found
    return ""


def _esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


def _md_to_html(md: str) -> str:
    """轻量 markdown → HTML：标题 / 表格 / 引用 / 列表 / 粗体。

    设计报告里大量出现管道表格（功能核对表、网络表），不处理的话会打印成一堆竖线，
    所以这里认认真真处理表格 —— 这是报告可读性的关键，而不是"能渲染就行"。
    """
    if not md:
        return ""
    import re

    def inline(s: str) -> str:
        s = _esc(s)
        s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
        s = re.sub(r"`(.+?)`", r"<code>\1</code>", s)
        return s

    lines = str(md).splitlines()
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        if not line.strip():
            i += 1
            continue

        # 表格：| a | b |  +  |---|---|
        if line.lstrip().startswith("|"):
            block = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                block.append(lines[i].strip())
                i += 1
            rows = []
            for row in block:
                cells = [c.strip() for c in row.strip("|").split("|")]
                if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c != ""):
                    continue      # 分隔行
                rows.append(cells)
            if rows:
                head = "".join("<th>%s</th>" % inline(c) for c in rows[0])
                body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % inline(c) for c in r)
                               for r in rows[1:])
                out.append("<table><tr>%s</tr>%s</table>" % (head, body))
            continue

        # 引用
        if line.lstrip().startswith(">"):
            block = []
            while i < len(lines) and lines[i].lstrip().startswith(">"):
                block.append(lines[i].lstrip().lstrip(">").strip())
                i += 1
            out.append('<blockquote><p>%s</p></blockquote>'
                       % "<br>".join(inline(b) for b in block if b))
            continue

        # 标题
        m = re.match(r"^(#{1,4})\s+(.*)$", line)
        if m:
            level = min(3, len(m.group(1)))
            out.append("<h%d>%s</h%d>" % (level, inline(m.group(2)), level))
            i += 1
            continue

        # 列表（连续项合并成一个列表）
        if re.match(r"^\s*([-*]|\d+[.)])\s+", line):
            items = []
            ordered = bool(re.match(r"^\s*\d+[.)]\s+", line))
            while i < len(lines) and re.match(r"^\s*([-*]|\d+[.)])\s+", lines[i]):
                items.append(re.sub(r"^\s*([-*]|\d+[.)])\s+", "", lines[i]).strip())
                i += 1
            tag = "ol" if ordered else "ul"
            out.append("<%s>%s</%s>" % (tag, "".join("<li>%s</li>" % inline(x) for x in items), tag))
            continue

        # 普通段落（连续非空行合并）
        buf = [line]
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(
                r"^\s*([-*]|\d+[.)]|#{1,4}\s|>|\|)", lines[i]):
            buf.append(lines[i].rstrip())
            i += 1
        out.append("<p>%s</p>" % "<br>".join(inline(b) for b in buf))
    return "\n".join(out)


def build_board_section(result: dict, requirement: str = "", index: int | None = None) -> str:
    """把一份结果包渲染成一节（一页）报告。"""
    design = result.get("design") or {}
    ev = result.get("evaluation") or {}
    sc = result.get("selfcheck") or {}
    title = design.get("title") or result.get("project_name") or "未命名电路"
    dims = ev.get("dimensions") or {}
    dim_cells = ""
    for key, label in (("selection", "元件选取"), ("wiring", "连线正确"), ("function", "功能实现")):
        d = dims.get(key) or {}
        if d:
            dim_cells += ('<div class="score-box"><div class="k">%s（满分 %s）</div>'
                          '<div class="v">%s</div></div>'
                          % (_esc(label), _esc(d.get("max", "")), _esc(d.get("score", ""))))
    grade = ev.get("grade", "")
    cls = "good" if grade in ("S", "A", "B") else "bad"
    parts = ['<div class="board">']
    if index is not None:
        parts.append('<div class="cover"><h1>%d. %s</h1><div class="sub">需求：%s</div></div>'
                     % (index, _esc(title), _esc(requirement or "")))
    else:
        parts.append('<div class="cover"><h1>%s</h1><div class="sub">需求：%s</div></div>'
                     % (_esc(title), _esc(requirement or "")))

    parts.append('<div class="scores"><div class="score-box"><div class="k">综合评分</div>'
                 '<div class="v">%s</div></div>%s'
                 '<div class="score-box"><div class="k">等级</div><div class="v">%s</div></div></div>'
                 % (_esc(ev.get("total", "—")), dim_cells, _esc(grade)))
    if ev.get("summary"):
        parts.append('<p class="muted">%s</p>' % _esc(ev["summary"]))

    svg = result.get("svg") or ""
    if svg:
        parts.append('<h2>原理图</h2><div class="schematic">%s</div>' % svg)

    comps = design.get("components") or []
    if comps:
        rows = "".join(
            "<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
            % (_esc(c.get("ref", "")), _esc(c.get("value", "")),
               _esc(c.get("name") or c.get("symbol", "")), _esc(c.get("footprint", "")))
            for c in comps[:40])
        parts.append('<h2>元件清单（%d）</h2><table><tr><th>位号</th><th>参数</th>'
                     '<th>型号/符号</th><th>封装</th></tr>%s</table>' % (len(comps), rows))

    ded = ev.get("deductions") or []
    if ded:
        rows = "".join("<tr><td>%s</td></tr>" % _esc(d) for d in ded[:20])
        parts.append('<h2>扣分明细</h2><table><tr><th>说明</th></tr>%s</table>' % rows)

    if sc:
        ok = sc.get("ok")
        badge = ('<span class="tag good">自检通过</span>' if ok
                 else '<span class="tag bad">自检有问题</span>')
        issues = sc.get("issues") or []
        body = "<p>%s　%s</p>" % (badge, _esc(sc.get("summary", "")))
        if issues:
            body += "<table><tr><th>问题</th></tr>%s</table>" % "".join(
                "<tr><td>%s</td></tr>" % _esc(i) for i in issues[:15])
        parts.append("<h2>自检</h2>" + body)

    if result.get("explain_md"):
        text = _md_to_html(result["explain_md"])
        if len(text) > 6000:
            text = text[:6000] + "<p class=\"muted\">（讲解过长，已截断；完整内容见网页版）</p>"
        parts.append("<h2>设计讲解</h2><div class=\"md\">%s</div>" % text)
    parts.append("</div>")
    return "\n".join(parts)


def build_report_html(boards: list[dict], title: str = "EDA Agent 设计报告",
                      subtitle: str = "") -> str:
    """boards: [{result, requirement, index?}]"""
    sections = []
    for i, b in enumerate(boards, 1):
        sections.append(build_board_section(b["result"], b.get("requirement", ""),
                                            b.get("index", i if len(boards) > 1 else None)))
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>%s</title><style>%s</style></head><body>
<div class="cover"><h1>%s</h1><div class="sub">%s　·　生成时间 %s</div></div>
%s
</body></html>""" % (_esc(title), _CSS, _esc(title), _esc(subtitle),
                     time.strftime("%Y-%m-%d %H:%M"), "\n".join(sections))


def html_to_pdf(html_path: str, pdf_path: str, timeout: int = 120) -> tuple[bool, str]:
    """用本机 Chrome/Edge 无头打印。返回 (成功?, 说明)。"""
    exe = chrome_path()
    if not exe:
        return False, "本机未找到 Chrome/Edge，已导出 HTML（浏览器里 Ctrl+P 可存 PDF）"
    os.makedirs(os.path.dirname(pdf_path), exist_ok=True)
    url = "file:///" + quote(os.path.abspath(html_path).replace("\\", "/"), safe="/:")
    cmd = [exe, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
           "--no-first-run", "--disable-extensions",
           "--virtual-time-budget=5000",
           "--print-to-pdf=" + pdf_path, url]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "打印超时（%ds），已保留 HTML" % timeout
    except Exception as e:  # noqa: BLE001
        return False, "调用浏览器失败：%s" % e
    if os.path.isfile(pdf_path) and os.path.getsize(pdf_path) > 1024:
        return True, "ok"
    tail = (r.stderr or b"")[-300:].decode("utf-8", "replace")
    return False, "浏览器没有产出 PDF：%s" % tail


def export_report(boards: list[dict], out_dir: str | None = None,
                  slug: str = "report", title: str = "EDA Agent 设计报告",
                  subtitle: str = "") -> dict:
    """渲染 + 尝试打印，返回 {html_path, pdf_path, mode, reason, bytes}。"""
    out_dir = out_dir or os.path.join(config.OUTPUT_DIR, "reports")
    os.makedirs(out_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = "%s_%s" % (slug, stamp)
    html_path = os.path.join(out_dir, base + ".html")
    pdf_path = os.path.join(out_dir, base + ".pdf")
    with open(html_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(build_report_html(boards, title=title, subtitle=subtitle))
    ok, reason = html_to_pdf(html_path, pdf_path)
    if ok:
        return {"html_path": html_path, "pdf_path": pdf_path, "mode": "pdf",
                "reason": "", "name": os.path.basename(pdf_path),
                "bytes": os.path.getsize(pdf_path)}
    if os.path.isfile(pdf_path):
        try:
            os.remove(pdf_path)   # 打坏的半截 PDF 不要留给用户
        except Exception:  # noqa: BLE001
            pass
    return {"html_path": html_path, "pdf_path": "", "mode": "html", "reason": reason,
            "name": os.path.basename(html_path), "bytes": os.path.getsize(html_path)}

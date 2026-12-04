# -*- coding: utf-8 -*-
"""把 Markdown 报告转成便于阅读的 PDF（Edge headless）。"""
import argparse
import html
import os
import re
import subprocess
import time

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"


def inline(s: str) -> str:
    s = html.escape(s, quote=False)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    return s


def md_to_html(md: str, title: str) -> str:
    lines = md.splitlines()
    out = []
    i = 0
    in_ul = False

    def close_ul():
        nonlocal in_ul
        if in_ul:
            out.append("</ul>")
            in_ul = False

    while i < len(lines):
        line = lines[i].rstrip()
        if not line.strip():
            close_ul()
            i += 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            close_ul()
            lvl = len(m.group(1))
            out.append(f"<h{lvl}>{inline(m.group(2))}</h{lvl}>")
            i += 1
            continue
        if line.lstrip().startswith("|") and i + 1 < len(lines) and re.match(
                r"^\s*\|?[\s:\-|]+\|", lines[i + 1]):
            close_ul()
            header = [c.strip() for c in line.strip().strip("|").split("|")]
            i += 2
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            out.append("<table><thead><tr>" + "".join(
                f"<th>{inline(c)}</th>" for c in header) + "</tr></thead><tbody>")
            for r in rows:
                out.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>")
            out.append("</tbody></table>")
            continue
        m = re.match(r"^\s*[-*]\s+(.*)$", line)
        if m:
            if not in_ul:
                out.append("<ul>")
                in_ul = True
            out.append(f"<li>{inline(m.group(1))}</li>")
            i += 1
            continue
        close_ul()
        # 合并连续普通行
        buf = [line.strip()]
        while i + 1 < len(lines) and lines[i + 1].strip() and not re.match(
                r"^(#{1,6}\s|[\s]*[-*]\s|\|)", lines[i + 1]):
            i += 1
            buf.append(lines[i + 1].strip())
        out.append("<p>" + inline(" ".join(buf)) + "</p>")
        i += 1
    close_ul()

    css = """
@page { size: A4; margin: 18mm 16mm 16mm 16mm; }
body { font-family: "Microsoft YaHei", "SimSun", sans-serif; font-size: 10.5pt;
       line-height: 1.65; color: #1a202c; }
h1 { font-size: 21pt; color: #1a365d; border-bottom: 3px solid #2b6cb0;
     padding-bottom: 8px; margin-bottom: 18px; }
h2 { font-size: 15pt; color: #2b6cb0; margin-top: 22px; border-left: 5px solid #2b6cb0;
     padding-left: 10px; }
h3 { font-size: 12pt; color: #2d3748; margin-top: 16px; }
p { margin: 6px 0; }
ul { margin: 6px 0 10px 20px; }
li { margin: 3px 0; }
code { font-family: Consolas, monospace; background: #edf2f7; color: #b83280;
       padding: 1px 4px; border-radius: 3px; font-size: 9.5pt; }
table { border-collapse: collapse; width: 100%; margin: 10px 0 16px; font-size: 9pt; }
th { background: #2b6cb0; color: #fff; text-align: left; }
th, td { border: 1px solid #cbd5e0; padding: 5px 7px; vertical-align: top; }
tr:nth-child(even) td { background: #f7fafc; }
"""
    return ("<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            f"<title>{html.escape(title)}</title><style>{css}</style></head>"
            "<body>" + "\n".join(out) + "</body></html>")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("md")
    ap.add_argument("pdf")
    args = ap.parse_args()
    md = open(args.md, encoding="utf-8").read()
    tmp = os.path.splitext(args.pdf)[0] + ".html"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(md_to_html(md, os.path.basename(args.pdf)))
    if os.path.isfile(args.pdf):
        os.remove(args.pdf)
    cmd = [EDGE, "--headless=new", "--disable-gpu", "--no-sandbox",
           "--no-pdf-header-footer", f"--print-to-pdf={args.pdf}",
           "file:///" + tmp.replace("\\", "/")]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120)
    # Edge 有时会晚一点才刷出文件
    for _ in range(20):
        if os.path.isfile(args.pdf) and os.path.getsize(args.pdf) > 10000:
            break
        time.sleep(0.5)
    print("rc", r.returncode, "pdf", args.pdf,
          "bytes", os.path.getsize(args.pdf) if os.path.isfile(args.pdf) else 0)


if __name__ == "__main__":
    main()

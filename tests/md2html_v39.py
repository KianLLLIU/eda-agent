# -*- coding: utf-8 -*-
"""v3.9.0 升级说明 md -> html（打印用）。"""
import re

MD = r"E:/工作空间/eda-agent/docs/EDA-Agent-v3.9.0-升级说明.md"
OUT = r"E:/EDA-Agent/v3.9.0/EDA-Agent-v3.9.0-升级说明.html"

md = open(MD, encoding="utf-8").read()
BT = chr(96)


def conv(text):
    lines = text.split("\n")
    out = ["<h1>%s</h1>" % lines[0].lstrip("# ")]
    in_table = in_list = in_pre = False
    for line in lines[1:]:
        if line.startswith(BT * 3):
            out.append("<pre>" if not in_pre else "</pre>")
            in_pre = not in_pre
            continue
        if in_pre:
            out.append(line.replace("&", "&amp;").replace("<", "&lt;"))
            continue
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if cells and set("".join(cells)) <= set("- :"):
                continue
            if not in_table:
                out.append("<table>")
                in_table = True
            out.append("<tr>" + "".join("<td>%s</td>" % c for c in cells) + "</tr>")
            continue
        if in_table:
            out.append("</table>")
            in_table = False
        if line.startswith("- "):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append("<li>%s</li>" % line[2:].replace("[x] ", "&#10003; "))
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        m = re.match(r"^(#{1,4}) (.*)", line)
        if m:
            lv = min(len(m.group(1)) + 1, 5)
            out.append("<h%d>%s</h%d>" % (lv, m.group(2), lv))
        elif line.strip().startswith("> "):
            out.append("<blockquote>%s</blockquote>" % line.strip()[2:])
        elif line.strip():
            out.append("<p>%s</p>" % line)
    if in_table:
        out.append("</table>")
    if in_list:
        out.append("</ul>")
    return "\n".join(out)


def inline(s):
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(re.escape(BT) + r"([^" + re.escape(BT) + r"]+)" + re.escape(BT),
               r"<code>\1</code>", s)
    return s


body = inline(conv(md))
doc = (
    '<!DOCTYPE html><html><head><meta charset="utf-8"><style>'
    "body{font-family:'Microsoft YaHei',sans-serif;font-size:11.5pt;line-height:1.7;"
    "max-width:760px;margin:32px auto;color:#222}"
    "h1{font-size:19pt;color:#0b5394;border-bottom:3px solid #0b5394;padding-bottom:8px}"
    "h2{font-size:14pt;color:#0b5394;margin-top:26px;border-left:5px solid #0b5394;padding-left:10px}"
    "table{border-collapse:collapse;width:100%;margin:12px 0;font-size:10.5pt}"
    "td,th{border:1px solid #bbb;padding:5px 8px;text-align:left}"
    "tr:nth-child(odd) td{background:#f4f7fb}"
    "code{background:#eef2f7;padding:1px 5px;border-radius:3px;font-family:Consolas,monospace}"
    "blockquote{border-left:4px solid #f0a13c;background:#fff8ec;margin:10px 0;"
    "padding:8px 14px;color:#555}"
    "pre{background:#1e2530;color:#d8e2f0;padding:14px;border-radius:6px;font-size:9.5pt;"
    "white-space:pre-wrap}"
    "li{margin:3px 0}"
    "</style></head><body>" + body + "</body></html>"
)
open(OUT, "w", encoding="utf-8").write(doc)
print("html ok:", OUT, len(doc), "chars")

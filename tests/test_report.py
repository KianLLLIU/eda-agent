# -*- coding: utf-8 -*-
"""报告导出单测（v3.5）。

关键验证：
  · HTML 里真的有原理图 SVG、BOM 表、评分与扣分（不是空壳模板）；
  · 找不到浏览器时**明确回退 HTML**，且不留下半截 PDF；
  · 打印成功时 mode=pdf 且文件非空；
  · 下载接口挡住目录穿越。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_TMP = tempfile.mkdtemp(prefix="report-test-")
_OUT = tempfile.mkdtemp(prefix="report-out-")
os.environ["EDA_AGENT_DATA"] = _TMP
os.environ["EDA_AGENT_OUTPUT"] = _OUT
os.environ["EDA_AGENT_AUTOROUTE"] = "0"

from backend import config, report_pdf  # noqa: E402


def fake_result():
    return {
        "design": {
            "title": "5V 转 3.3V LDO",
            "components": [
                {"ref": "U1", "value": "AMS1117-3.3", "name": "AMS1117-3.3", "footprint": "SOT-223"},
                {"ref": "C1", "value": "10uF", "name": "电容", "footprint": "0805"},
            ],
        },
        "mode": "template",
        "svg": '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="60">'
               '<rect x="0" y="0" width="120" height="60" fill="#fff"/></svg>',
        "evaluation": {"total": 92.5, "grade": "S", "summary": "结构完整",
                       "dimensions": {"selection": {"score": 33, "max": 35},
                                      "wiring": {"score": 30, "max": 35},
                                      "function": {"score": 29.5, "max": 30}},
                       "deductions": ["【连线】网表警告 2 项（-1.0）"]},
        "selfcheck": {"ok": True, "summary": "自检通过", "issues": []},
        "explain_md": "## 设计思路\n- 先定电源轨\n- 再挂负载",
    }


class HtmlBuildTest(unittest.TestCase):
    def setUp(self):
        config.OUTPUT_DIR = _OUT

    def test_html_contains_core_parts(self):
        html = report_pdf.build_report_html(
            [{"result": fake_result(), "requirement": "做一个 5V 转 3.3V LDO"}],
            title="单板报告")
        self.assertIn("单板报告", html)
        self.assertIn("<svg", html)                 # 原理图内嵌
        self.assertIn("AMS1117-3.3", html)          # BOM
        self.assertIn("92.5", html)                 # 综合分
        self.assertIn("扣分明细", html)
        self.assertIn("设计思路", html)

    def test_multi_board_sections(self):
        html = report_pdf.build_report_html(
            [{"result": fake_result(), "requirement": "板A", "index": 1},
             {"result": fake_result(), "requirement": "板B", "index": 2}],
            title="批量报告")
        self.assertEqual(html.count('class="board"'), 2)
        self.assertIn("板A", html)
        self.assertIn("板B", html)

    def test_escape_injection(self):
        r = fake_result()
        r["design"]["title"] = "<script>alert(1)</script>"
        html = report_pdf.build_report_html([{"result": r, "requirement": "x"}])
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;", html)


class ExportTest(unittest.TestCase):
    def setUp(self):
        config.OUTPUT_DIR = _OUT
        self._orig = report_pdf.chrome_path
        self._orig_pdf = report_pdf.html_to_pdf

    def tearDown(self):
        report_pdf.chrome_path = self._orig
        report_pdf.html_to_pdf = self._orig_pdf

    def test_fallback_to_html_without_chrome(self):
        report_pdf.chrome_path = lambda: ""
        info = report_pdf.export_report([{"result": fake_result(), "requirement": "x"}],
                                        slug="fallback")
        self.assertEqual(info["mode"], "html")
        self.assertTrue(os.path.isfile(info["html_path"]))
        self.assertEqual(info["pdf_path"], "")
        self.assertIn("Chrome", info["reason"])

    def test_pdf_success_path(self):
        def fake_print(html_path, pdf_path, timeout=120):
            with open(pdf_path, "wb") as f:
                f.write(b"%PDF-1.4\n%fake\n" + b"x" * 2000)
            return True, "ok"

        report_pdf.html_to_pdf = fake_print
        info = report_pdf.export_report([{"result": fake_result(), "requirement": "x"}],
                                        slug="okcase")
        self.assertEqual(info["mode"], "pdf")
        self.assertTrue(os.path.isfile(info["pdf_path"]))
        self.assertGreater(info["bytes"], 1000)

    def test_failed_print_removes_partial_pdf(self):
        def bad_print(html_path, pdf_path, timeout=120):
            with open(pdf_path, "wb") as f:      # 写出半截坏文件
                f.write(b"%PDF-broken")
            return False, "boom"

        report_pdf.html_to_pdf = bad_print
        info = report_pdf.export_report([{"result": fake_result(), "requirement": "x"}],
                                        slug="badcase")
        self.assertEqual(info["mode"], "html")
        # 坏 PDF 必须被清掉
        pdfs = [f for f in os.listdir(os.path.join(_OUT, "reports")) if f.startswith("badcase")]
        self.assertFalse([f for f in pdfs if f.endswith(".pdf") and "broken" in f], pdfs)


class EndpointTest(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient

        from backend.main import app
        from backend.agent import assistant, load_template_by_name, list_templates

        config.OUTPUT_DIR = _OUT
        self.client = TestClient(app)
        conv = assistant.STORE.create(owner="local")
        conv.design = load_template_by_name(list_templates()[0]["id"])
        conv.title = "报告导出测试板"
        assistant.STORE.commit()
        self.conv = conv

    def test_export_and_download(self):
        r = self.client.post("/api/report/export", json={"session_id": self.conv.id})
        self.assertEqual(r.status_code, 200, r.text[:200])
        d = r.json()
        self.assertIn(d["mode"], ("pdf", "html"))
        dl = self.client.get(d["download_url"])
        self.assertEqual(dl.status_code, 200)
        self.assertGreater(len(dl.content), 1000)

    def test_export_without_design(self):
        from backend.agent import assistant
        empty = assistant.STORE.create(owner="local")
        r = self.client.post("/api/report/export", json={"session_id": empty.id})
        self.assertEqual(r.status_code, 400)

    def test_download_rejects_traversal(self):
        bad = self.client.get("/api/report/download", params={"name": "../../etc/passwd.pdf"})
        self.assertEqual(bad.status_code, 400)
        bad2 = self.client.get("/api/report/download", params={"name": "nope.exe"})
        self.assertEqual(bad2.status_code, 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)

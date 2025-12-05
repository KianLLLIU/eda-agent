# -*- coding: utf-8 -*-
"""ngspice 电源轨仿真层单元测试（v3.1）。

运行：
    python tests/test_spice.py
"""
import os
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.agent import list_templates, load_template_by_name  # noqa: E402
from backend.agent import spice  # noqa: E402


def _fake_engine(voltage_map: dict[str, float]) -> str:
    """生成一个假的 ngspice 可执行脚本，按节点输出工作点。"""
    lines = [f"v({node}) = {val:.6e}" for node, val in voltage_map.items()]
    if os.name == "nt":
        path = os.path.join(tempfile.mkdtemp(), "fake_ngspice.bat")
        with open(path, "w", encoding="ascii") as f:
            f.write("@echo off\n" + "\n".join(f"echo {line}" for line in lines) + "\n")
        return path
    path = os.path.join(tempfile.mkdtemp(), "fake_ngspice.sh")
    with open(path, "w", encoding="ascii") as f:
        f.write("#!/bin/sh\n" + "\n".join(f"echo '{line}'" for line in lines) + "\n")
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
    return path


class SpiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tpl = list_templates()[0]
        cls.design = load_template_by_name(cls.tpl["id"])
        cls.old_bin = os.environ.get("NGSPICE_BIN")

    @classmethod
    def tearDownClass(cls):
        if cls.old_bin is None:
            os.environ.pop("NGSPICE_BIN", None)
        else:
            os.environ["NGSPICE_BIN"] = cls.old_bin

    def test_parse_value(self):
        self.assertEqual(spice.parse_value("10k"), 10000)
        self.assertAlmostEqual(spice.parse_value("4.7uF"), 4.7e-6)
        self.assertEqual(spice.parse_value("100R"), 100)
        self.assertIsNone(spice.parse_value("ABC"))

    def test_rail_voltage(self):
        self.assertEqual(spice._rail_voltage("+5V"), 5.0)
        self.assertEqual(spice._rail_voltage("3V3"), 3.3)
        self.assertEqual(spice._rail_voltage("1V8"), 1.8)
        self.assertEqual(spice._rail_voltage("NET_FIVE_VOLT"), 5.0)
        self.assertIsNone(spice._rail_voltage("SIGNAL_A"))

    def test_build_netlist(self):
        netlist, node_map, rails = spice.build_netlist(self.design)
        self.assertTrue(netlist)
        self.assertTrue(rails)
        self.assertIn(".control", netlist)
        self.assertIn("op", netlist)
        self.assertIn("print all", netlist)
        self.assertTrue(any(line.startswith("V") for line in netlist.splitlines()))
        self.assertTrue(any(line.startswith("R") for line in netlist.splitlines()))
        self.assertTrue(all(r["voltage"] > 0 for r in rails))

    def test_unavailable_falls_back(self):
        os.environ["NGSPICE_BIN"] = ""
        old_find = spice._find_ngspice
        spice._find_ngspice = lambda: ""
        try:
            result = spice.simulate(self.design)
        finally:
            spice._find_ngspice = old_find
        self.assertFalse(result["available"])
        self.assertIsNone(result["ok"])
        self.assertTrue(any("回退" in n for n in result["notes"]))

    def test_fake_engine_pass_and_fail(self):
        rails = spice.build_netlist(self.design)[2]
        good = {r["node"]: r["voltage"] for r in rails}
        os.environ["NGSPICE_BIN"] = _fake_engine(good)
        result = spice.simulate(self.design)
        self.assertTrue(result["available"])
        self.assertTrue(result["ok"], result["errors"])

        bad = {r["node"]: r["voltage"] * 0.5 for r in rails}
        os.environ["NGSPICE_BIN"] = _fake_engine(bad)
        result = spice.simulate(self.design)
        self.assertFalse(result["ok"])
        self.assertTrue(result["errors"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

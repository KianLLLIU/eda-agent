# -*- coding: utf-8 -*-
"""v3.9.2 单测：布线后 .kicad_pcb → 铜层走线 SVG 渲染器。

运行：
    python tests/test_pcb_render.py
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from backend.kicad_gen.pcb_render import render_pcb_svg  # noqa: E402

PCB = """(kicad_pcb (version 20250114)
  (net 0 "")
  (net 1 "GND")
  (net 2 "SIG")
  (net 3 "UNROUTED")
  (segment (start 20 20) (end 30 20) (width 0.5) (layer "F.Cu") (net 2))
  (segment (start 20 22) (end 30 22) (width 0.3) (layer "B.Cu") (net 2))
  (via (at 30 20) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 2))
  (footprint "Test:R" (layer "F.Cu") (at 20 30 0)
    (fp_text reference "R1" (at 0 -2) (layer "F.SilkS"))
    (pad "1" smd rect (at -1 0) (size 1 1.2) (layers "F.Cu") (net 2 "SIG"))
    (pad "2" smd rect (at 1 0) (size 1 1.2) (layers "F.Cu") (net 1 "GND"))
  )
  (footprint "Test:R" (layer "F.Cu") (at 25 25 90)
    (fp_text reference "R2" (at 0 -2) (layer "F.SilkS"))
    (pad "1" smd rect (at -1 0) (size 1 1.2) (layers "F.Cu") (net 2 "SIG"))
    (pad "2" smd rect (at 1 0) (size 1 1.2) (layers "F.Cu") (net 3 "UNROUTED"))
  )
  (footprint "Test:R" (layer "F.Cu") (at 32 32 0)
    (fp_text reference "R3" (at 0 -2) (layer "F.SilkS"))
    (pad "1" smd rect (at -1 0) (size 1 1.2) (layers "F.Cu") (net 3 "UNROUTED"))
    (pad "2" smd rect (at 1 0) (size 1 1.2) (layers "F.Cu") (net 1 "GND"))
  )
  (gr_line (start 10 10) (end 40 10) (layer "Edge.Cuts") (width 0.05))
  (gr_line (start 40 10) (end 40 40) (layer "Edge.Cuts") (width 0.05))
  (gr_line (start 40 40) (end 10 40) (layer "Edge.Cuts") (width 0.05))
  (gr_line (start 10 40) (end 10 10) (layer "Edge.Cuts") (width 0.05))
)
"""


class PcbRenderTest(unittest.TestCase):
    def setUp(self):
        self.svg = render_pcb_svg(PCB, title="测试板")

    def test_top_copper_width(self):
        """顶层铜走线使用文件里的真实线宽（0.5mm）。"""
        self.assertIn('stroke-width="0.5"', self.svg)

    def test_bottom_copper_color(self):
        """底层铜与顶层铜颜色可区分。"""
        self.assertIn("#C0392B", self.svg)   # 顶层红
        self.assertIn("#2E6E8E", self.svg)   # 底层青

    def test_via_rendered(self):
        self.assertIn('class="via"', self.svg)
        self.assertIn('cx="26.0"', self.svg)  # via at (30,20) → X=30-10+6=26.0

    def test_segment_coords(self):
        """segment (20,20)→(30,20)，板框 (10,10)-(40,40) 平移后 → (16,16)→(26,16)。"""
        self.assertIn('x1="16.0" y1="24.5" x2="26.0"', self.svg)

    def test_pad_rotation_90(self):
        """R2 旋转 90°：pad (-1,0) → 世界 (25,26)；焊盘 rect 左上角 (24.5, 25.4)。"""
        self.assertIn('x="20.5" y="29.9"', self.svg)  # 世界(25,26) → 画布(21,28)

    def test_ratlines_for_unrouted(self):
        """UNROUTED 网络没有走线 → 出现虚线飞线。"""
        self.assertIn('stroke-dasharray="0.8 0.5"', self.svg)
        self.assertIn("飞线（电源走整地层）", self.svg)

    def test_board_outline_size(self):
        """板框 (10,10)-(40,40) → 白底板 rect 30x30，平移后起点 (6,6)。"""
        self.assertIn('x="6.0" y="14.5" width="30.0" height="30.0"', self.svg)

    def test_refs_rendered(self):
        self.assertIn(">R1</text>", self.svg)
        self.assertIn(">R2</text>", self.svg)

    def test_title_and_legend(self):
        self.assertIn("测试板", self.svg)
        self.assertIn("信号覆盖", self.svg)

    def test_degenerate_pcb_no_crash(self):
        """只有 net 声明的空板也能渲染（不抛异常）。"""
        svg = render_pcb_svg('(kicad_pcb (version 20250114) (net 0 ""))')
        self.assertIn("<svg", svg)


if __name__ == "__main__":
    unittest.main(verbosity=2)

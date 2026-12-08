# -*- coding: utf-8 -*-
"""v3.9.1 单测：信号流语义排序 + PCB 分区锚定布局。

运行：
    python tests/test_layout_flow.py
"""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from backend.kicad_gen.placement import (  # noqa: E402
    affinity_graph, layout_pcb, layout_schematic,
    order_groups, signal_flow_group_order,
)

TPL = os.path.join(ROOT, "backend", "templates")


def _load(name):
    return json.load(open(os.path.join(TPL, name), encoding="utf-8"))


def _members(design):
    return {g["name"]: [r for r in g["refs"]] for g in design.get("groups", [])}


def _pcb_items(design, w=14.0, h=10.0):
    return [{"ref": c["ref"], "w": w, "h": h, "rot": 0}
            for c in design["components"]]


class SignalFlowOrderTest(unittest.TestCase):
    def setUp(self):
        self.mq2 = _load("mq2_gas_alarm.json")
        self.members = _members(self.mq2)
        self.comp_by_ref = {c["ref"]: c for c in self.mq2["components"]}
        self.aff = affinity_graph(self.mq2)

    def test_mq2_flow_order(self):
        """MQ-2 报警器：接口 → 气敏采集 → 阈值比较 → 声光报警。"""
        got = signal_flow_group_order(list(self.members), self.members,
                                      self.comp_by_ref, self.aff)
        self.assertEqual(got, ["接口", "气敏采集", "阈值比较", "声光报警"])

    def test_no_semantic_fallback(self):
        """组名与成员全部无语义 → 退回亲和度排序（行为不变）。"""
        members = {"A组": ["R2"], "B组": ["R3"]}
        comps = [c for c in self.mq2["components"] if c["ref"] in ("R2", "R3")]
        aff = affinity_graph({"components": comps, "nets": self.mq2["nets"]})
        got = signal_flow_group_order(["A组", "B组"], members,
                                      {c["ref"]: c for c in comps}, aff)
        self.assertEqual(got, order_groups(["A组", "B组"], members, aff))

    def test_member_role_vote(self):
        """组名无语义但成员有三极管 → 成员投票生效（驱动角色优先于无语义组）。"""
        members = {"A组": ["R2"], "C组": ["Q1"]}
        comps = [c for c in self.mq2["components"] if c["ref"] in ("R2", "Q1")]
        aff = affinity_graph({"components": comps, "nets": self.mq2["nets"]})
        got = signal_flow_group_order(["A组", "C组"], members,
                                      {c["ref"]: c for c in comps}, aff)
        self.assertEqual(got[0], "C组")

    def test_connector_group_named_interface_goes_first(self):
        """组名带「接口」的排最前，即使它连接最少。"""
        members = {"声光报警": ["BZ1", "LED1"], "接口": ["J1"]}
        got = signal_flow_group_order(list(members), members,
                                      self.comp_by_ref, self.aff)
        self.assertEqual(got[0], "接口")


class SchematicFlowTest(unittest.TestCase):
    def test_layout_schematic_uses_flow_order(self):
        """原理图布局输出的组顺序 = 信号流顺序。"""
        d = _load("mq2_gas_alarm.json")
        cells = {c["ref"]: (18.0, 14.0) for c in d["components"]}
        _, group_order, _, _, _ = layout_schematic(d, cells)
        self.assertEqual(group_order,
                         ["接口", "气敏采集", "阈值比较", "声光报警"])


class PcbZoneTest(unittest.TestCase):
    def setUp(self):
        self.mq2 = _load("mq2_gas_alarm.json")
        self.members = _members(self.mq2)

    def _layout(self):
        return layout_pcb(self.mq2, _pcb_items(self.mq2), seed=7, iterations=1800)

    def test_no_overlap(self):
        """分区布局后封装 courtyard 仍然零重叠。"""
        pos, m = self._layout()
        self.assertEqual(m["overlaps"], 0)

    def test_group_centroids_monotonic(self):
        """组质心 x 沿信号流方向单调不减（接口靠边 → 输出在另一侧）。"""
        pos, _ = self._layout()
        xs = []
        for g in ["接口", "气敏采集", "阈值比较", "声光报警"]:
            refs = [r for r in self.members[g] if r in pos]
            xs.append(sum(pos[r][0] for r in refs) / len(refs))
        for a, b in zip(xs, xs[1:]):
            self.assertLessEqual(a, b + 1e-6, "组质心 x 应沿信号流递增: %s" % (xs,))

    def test_connector_group_leftmost(self):
        """接口组（J1 端子）质心是全板最靠左的。"""
        pos, _ = self._layout()
        jx = pos["J1"][0]
        others = [pos[r][0] for r in pos if r != "J1"]
        self.assertLessEqual(jx, min(others) + 8.0)

    def test_seed_reproducible(self):
        """同 seed 布局完全一致（可复现、可回归）。"""
        pos1, m1 = self._layout()
        pos2, m2 = layout_pcb(self.mq2, _pcb_items(self.mq2), seed=7, iterations=1800)
        self.assertEqual(pos1, pos2)
        self.assertEqual(m1["cost"], m2["cost"])

    def test_metrics_records_flow(self):
        _, m = self._layout()
        self.assertEqual(m["group_flow"],
                         ["接口", "气敏采集", "阈值比较", "声光报警"])

    def test_ungrouped_components_placed(self):
        """无 groups 的设计照样完整布局（其他组兜底）。"""
        d = _load("led_indicator.json")
        pos, m = layout_pcb(d, _pcb_items(d), seed=3, iterations=600)
        self.assertEqual(len(pos), len(d["components"]))
        self.assertEqual(m["overlaps"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

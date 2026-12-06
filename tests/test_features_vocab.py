# -*- coding: utf-8 -*-
"""v3.7 单测：统一功能词表 / canon 归一 / 增强数据校验 / 本地路由新逻辑。

运行：
    python tests/test_features_vocab.py
"""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from backend.features import canon_feature, load_vocab, normalize_features  # noqa: E402
from backend.agent.local_model import LocalRouter  # noqa: E402

VOCAB = load_vocab()


class VocabTest(unittest.TestCase):
    def test_vocab_loaded(self):
        self.assertGreaterEqual(len(VOCAB["canonical"]), 85)
        self.assertGreaterEqual(len(VOCAB["alias"]), 130)
        # 规范词不允许重复
        self.assertEqual(len(VOCAB["canonical"]), len(set(VOCAB["canonical"])))

    def test_canon_exact(self):
        self.assertEqual(canon_feature("OLED显示"), "OLED显示")
        self.assertEqual(canon_feature(" 降压 "), "降压")

    def test_canon_alias(self):
        self.assertEqual(canon_feature("方波输出"), "信号发生")
        self.assertEqual(canon_feature("码库存储"), "非易失存储")
        self.assertEqual(canon_feature("WiFi模块"), "无线通信")
        self.assertEqual(canon_feature("H桥驱动"), "电机驱动")

    def test_canon_fallback(self):
        """词表外的词原样返回，不强行归类。"""
        self.assertEqual(canon_feature("玄学功能"), "玄学功能")
        self.assertEqual(canon_feature(""), "")

    def test_normalize_features(self):
        out = normalize_features(["蓝牙串口", "蓝牙", " 滤波 ", "", "玄学功能"])
        self.assertEqual(out, ["蓝牙", "滤波", "玄学功能"])


class AugmentedDataTest(unittest.TestCase):
    """增强数据集的结构与均衡校验（就地读取仓库内数据）。"""

    @classmethod
    def setUpClass(cls):
        path = os.path.join(ROOT, "training", "data", "distill_train.jsonl")
        cls.train = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
        epath = os.path.join(ROOT, "training", "data", "distill_eval.jsonl")
        cls.eval_rows = [json.loads(l) for l in open(epath, encoding="utf-8") if l.strip()]

    def test_targets(self):
        by_task = {}
        for r in self.train:
            by_task[r.get("task")] = by_task.get(r.get("task"), 0) + 1
        self.assertGreaterEqual(by_task.get("classify_intent", 0), 500)
        self.assertGreaterEqual(by_task.get("classify_features", 0), 500)
        self.assertGreater(by_task.get("extract_chips", 0), 80)

    def test_intent_balance(self):
        import collections
        counter = collections.Counter()
        for r in self.train:
            if r.get("task") != "classify_intent":
                continue
            g = r["messages"][-1]["content"]
            obj = json.loads(g[g.find("{"):g.rfind("}") + 1])
            counter[obj.get("intent", "")] += 1
        # 9 类意图全部有样本且没有一类独大（最大占比 < 30%；
        # generate 含刻意超配的长句对抗样本，允许略高）
        self.assertGreaterEqual(len(counter), 9)
        total = sum(counter.values())
        self.assertLess(counter.most_common(1)[0][1] / total, 0.30)

    def test_intent_eval_covers_all_labels(self):
        import collections
        counter = collections.Counter()
        for r in self.eval_rows:
            if r.get("task") != "classify_intent":
                continue
            g = r["messages"][-1]["content"]
            obj = json.loads(g[g.find("{"):g.rfind("}") + 1])
            counter[obj.get("intent", "")] += 1
        for label in ("generate", "revise", "status", "help", "knowledge",
                      "export", "reset", "template", "library"):
            self.assertGreaterEqual(counter.get(label, 0), 3, label)

    def test_features_gold_in_vocab(self):
        """超过 99% 的 features gold 能归一到词表（其余是已知兜底词）。"""
        total = in_vocab = 0
        for rows in (self.train, self.eval_rows):
            for r in rows:
                if r.get("task") != "classify_features":
                    continue
                g = r["messages"][-1]["content"]
                obj = json.loads(g[g.find("{"):g.rfind("}") + 1])
                for f in obj.get("features", []):
                    total += 1
                    if canon_feature(f) in VOCAB["canonical"]:
                        in_vocab += 1
        self.assertGreaterEqual(in_vocab / max(total, 1), 0.99)

    def test_format_consistent(self):
        for rows in (self.train[:50], self.eval_rows[:50]):
            for r in rows:
                self.assertEqual(len(r["messages"]), 3)
                self.assertEqual(r["messages"][0]["role"], "system")
                self.assertEqual(r["messages"][-1]["role"], "assistant")
                gold = r["messages"][-1]["content"]
                self.assertTrue(gold.lstrip().startswith("{"))


class RouterV37Test(unittest.TestCase):
    """v3.7 本地路由新逻辑：意图白名单 / library 映射 / 任务级阈值 / 词表归一。"""

    def test_intent_whitelist(self):
        router = LocalRouter(predict_fn=lambda t, x: ({"intent": "hacking"}, 0.99))
        self.assertIsNone(router.classify_intent("随便"))

    def test_intent_library_mapped_to_template(self):
        router = LocalRouter(predict_fn=lambda t, x: ({"intent": "library"}, 0.9))
        self.assertEqual(router.classify_intent("库里有 LM2596 吗"), "template")

    def test_intent_valid_passthrough(self):
        router = LocalRouter(predict_fn=lambda t, x: ({"intent": "status"}, 0.9))
        self.assertEqual(router.classify_intent("进度如何"), "status")

    def test_intent_invalid_label_dropped(self):
        """旧标签集 chat/question 应映射或丢弃，绝不原样返回。"""
        router = LocalRouter(predict_fn=lambda t, x: ({"intent": "question"}, 0.9))
        self.assertEqual(router.classify_intent("什么是上拉电阻"), "knowledge")
        router = LocalRouter(predict_fn=lambda t, x: ({"intent": "chat"}, 0.9))
        self.assertEqual(router.classify_intent("在吗"), "generate")

    def test_threshold_per_task(self):
        os.environ["EDA_AGENT_LOCAL_THRESHOLD_INTENT"] = "0.95"
        try:
            router = LocalRouter(predict_fn=lambda t, x: ({"intent": "status"}, 0.9))
            self.assertIsNone(router.classify_intent("进度如何"))
            router2 = LocalRouter(predict_fn=lambda t, x: ({"chips": ["X"]}, 0.9))
            self.assertEqual(router2.extract_chips("x"), ["X"])
        finally:
            os.environ.pop("EDA_AGENT_LOCAL_THRESHOLD_INTENT", None)

    def test_features_normalized_by_vocab(self):
        router = LocalRouter(
            predict_fn=lambda t, x: ({"features": ["蓝牙串口", "码库存储", "玄学"]}, 0.9))
        self.assertEqual(router.classify_features("x"), ["蓝牙", "非易失存储", "玄学"])

    def test_features_low_conf_rejected(self):
        router = LocalRouter(predict_fn=lambda t, x: ({"features": ["滤波"]}, 0.5))
        self.assertEqual(router.classify_features("x"), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)

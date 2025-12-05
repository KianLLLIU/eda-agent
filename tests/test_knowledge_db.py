# -*- coding: utf-8 -*-
"""结构化器件知识库单元测试（v3.1）。

运行：
    python tests/test_knowledge_db.py
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend import knowledge_db as kdb  # noqa: E402


class KnowledgeDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ["EDA_AGENT_KNOWLEDGE_DB"] = os.path.join(cls.tmp.name, "kb.db")
        kdb.init_db(force=True)

    @classmethod
    def tearDownClass(cls):
        os.environ.pop("EDA_AGENT_KNOWLEDGE_DB", None)
        cls.tmp.cleanup()

    def test_seed_counts(self):
        s = kdb.stats()
        self.assertGreaterEqual(s["features"], 40)
        self.assertGreaterEqual(s["devices"], 40)

    def test_semantic_temperature(self):
        hits = kdb.semantic_features("温度采集", top_k=1)
        self.assertTrue(hits)
        self.assertEqual(hits[0]["phrase"], "温度采集")
        self.assertGreaterEqual(hits[0]["score"], 0.9)

    def test_expand_tokens_for_synonym(self):
        tokens = kdb.expand_tokens("温度监测")
        self.assertTrue(any("DS18B20" in t for t in tokens))

    def test_review_adds_alias(self):
        kdb.suggest_mapping("测体温", "温度采集", 0.7)
        pending = kdb.pending_suggestions()
        self.assertTrue(pending)
        sid = pending[0]["id"]
        result = kdb.review_suggestion(sid, True)
        self.assertTrue(result["ok"])
        tokens = kdb.expand_tokens("测体温")
        self.assertTrue(any("DS18B20" in t for t in tokens))

    def test_search_devices(self):
        found = kdb.search_devices("DS18B20")
        self.assertTrue(found)
        self.assertEqual(found[0]["name"], "DS18B20")


if __name__ == "__main__":
    unittest.main(verbosity=2)

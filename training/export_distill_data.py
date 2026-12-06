# -*- coding: utf-8 -*-
"""导出小模型蒸馏数据（v3.1）。

从三轮压测用例（132 条）导出三类任务样本：
  1. extract_chips    需求 → 点名芯片 JSON
  2. classify_features 需求 → 功能说法 JSON
  3. classify_intent   需求 → 意图标签

输出 JSONL（messages 格式，兼容 ms-swift / LLaMA-Factory）：
  training/data/distill_train.jsonl
  training/data/distill_eval.jsonl
  training/data/stats.json

用法：
    python training/export_distill_data.py
"""
import hashlib
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from backend.agent import nlu  # noqa: E402

OUT_DIR = os.path.join(ROOT, "training", "data")

SYSTEM = {
    "extract_chips": "你是电路需求解析器。只输出 JSON：{\"chips\":[\"型号\", ...]}，"
                     "不要解释，不要编造需求中未出现的型号。",
    "classify_features": "你是电路功能解析器。只输出 JSON：{\"features\":[\"功能\", ...]}，"
                         "功能用简短中文名词，不要解释。",
    # v3.4：这里必须与 NLU 的真实意图名一致。v3.1 版写的是 generate|revise|question|chat，
    # 跟数据里的 status/help/export/reset/template 对不上 —— 模型只能瞎猜成 generate，
    # 评测准确率 0.583 就是这么来的（教训：prompt 里的枚举值必须来自代码而不是手打）。
    "classify_intent": "你是对话意图分类器。只输出 JSON：{\"intent\":"
                       "\"generate|revise|status|help|knowledge|export|reset|template|library\"}，"
                       "不要解释。",
}


def _sample(task, user, answer):
    return {"messages": [
        {"role": "system", "content": SYSTEM[task]},
        {"role": "user", "content": user},
        {"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)},
    ], "task": task}


def load_cases():
    cases = []
    seen = set()
    for module_name in ("stress_cases", "stress_cases_v2", "stress_cases_v3"):
        mod = __import__(module_name)
        for c in getattr(mod, "CASES", []):
            req = str(c.get("requirement", "")).strip()
            if not req or req in seen:
                continue
            seen.add(req)
            cases.append(c)
    return cases


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    cases = load_cases()
    samples = []
    for c in cases:
        req = c["requirement"]
        chips = list(dict.fromkeys(c.get("expect_chips") or []))
        feats = list(dict.fromkeys(c.get("expect_features") or []))
        if chips:
            samples.append(_sample("extract_chips", req, {"chips": chips}))
        if feats:
            samples.append(_sample("classify_features", req, {"features": feats}))
        intent = nlu.analyze(req).get("intent", {}).get("name", "generate")
        samples.append(_sample("classify_intent", req, {"intent": intent}))

    # 功能词最小增广：让模型见过知识库里的标准说法
    try:
        from backend import knowledge_db as kdb
        for row in kdb.list_features():
            phrase = row["phrase"]
            samples.append(_sample("classify_features",
                                   f"做一个带{phrase}的板子", {"features": [phrase]}))
    except Exception:  # noqa: BLE001
        pass

    train, evals = [], []
    for s in samples:
        key = json.dumps(s["messages"], ensure_ascii=False, sort_keys=True)
        bucket = int(hashlib.sha256(key.encode("utf-8")).hexdigest()[:8], 16) % 10
        (evals if bucket == 0 else train).append(s)

    def dump(path, rows):
        with open(path, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    dump(os.path.join(OUT_DIR, "distill_train.jsonl"), train)
    dump(os.path.join(OUT_DIR, "distill_eval.jsonl"), evals)
    stats = {"cases": len(cases), "samples": len(samples),
             "train": len(train), "eval": len(evals),
             "by_task": {t: sum(1 for s in samples if s["task"] == t)
                         for t in SYSTEM}}
    with open(os.path.join(OUT_DIR, "stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

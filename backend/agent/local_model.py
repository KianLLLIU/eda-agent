# -*- coding: utf-8 -*-
"""本地小模型接入骨架（v3.1）。

目标：把高频、规则化的子任务（点名型号抽取、意图分类、功能关键词抽取）
交给本地 Qwen3-0.6B 之类的模型，减少对 Hy4 的调用与 4~5 分钟延迟。

安全策略（默认关闭）：
  - 只有设置 EDA_AGENT_USE_LOCAL_MODEL=1 才启用；
  - 输出必须是合法 JSON，且置信度 >= 阈值（默认 0.75）才被采纳；
  - 抽取的芯片型号必须能在符号表里找到对应 lib_id，才允许进入设计约束；
  - 低置信度结果只记录、不改变生成与评分，避免小模型幻觉污染主链路。

依赖（可选）：
    pip install llama-cpp-python
    # 或使用 Ollama / vLLM 时，把 predict_fn 注入 LocalRouter
"""
from __future__ import annotations

import json
import os
import re
import threading
from typing import Any, Callable

_SYSTEM = {
    "extract_chips": "只输出 JSON：{\"chips\":[\"型号\", ...]}，不要解释。",
    "classify_features": "只输出 JSON：{\"features\":[\"功能\", ...]}，不要解释。",
    "classify_intent": "只输出 JSON：{\"intent\":\"generate|revise|question|chat\"}，不要解释。",
}


def parse_json(text: str) -> dict | None:
    """从模型输出里抠出第一个 JSON 对象。"""
    if not text:
        return None
    try:
        return json.loads(text)
    except Exception:
        pass
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


class LocalRouter:
    """置信度门控的本地模型路由器。"""

    def __init__(self, predict_fn: Callable[[str, str], Any] | None = None,
                 threshold: float = 0.75):
        self.threshold = threshold
        self.predict_fn = predict_fn
        self._llama = None
        self._lock = threading.Lock()
        self.enabled = bool(predict_fn) or os.environ.get("EDA_AGENT_USE_LOCAL_MODEL") == "1"

    def _load_llama(self):
        if self._llama is not None:
            return self._llama
        path = os.environ.get("EDA_AGENT_LOCAL_MODEL", "")
        if not path or not os.path.isfile(path):
            return None
        try:
            from llama_cpp import Llama  # type: ignore
        except Exception:
            return None
        with self._lock:
            if self._llama is None:
                self._llama = Llama(model_path=path, n_ctx=2048, verbose=False)
        return self._llama

    def _invoke(self, task: str, text: str) -> tuple[dict | None, float]:
        if self.predict_fn:
            raw = self.predict_fn(task, text)
            if isinstance(raw, tuple):
                return raw[0], float(raw[1])
            return raw, 1.0 if raw else 0.0
        llama = self._load_llama()
        if not llama:
            return None, 0.0
        prompt = (f"<|system|>\n{_SYSTEM.get(task, '')}\n<|user|>\n{text}\n<|assistant|>\n")
        try:
            out = llama(prompt, max_tokens=256, temperature=0.1, stop=["<|user|>"])
            content = out["choices"][0]["text"]
        except Exception:
            return None, 0.0
        data = parse_json(content)
        return data, 1.0 if data else 0.0

    def predict(self, task: str, text: str) -> dict | None:
        """返回 {result, confidence, accepted}；未启用或解析失败返回 None。"""
        if not self.enabled or not str(text or "").strip():
            return None
        data, conf = self._invoke(task, text)
        if data is None:
            return None
        # 结构化输出非空即视为高置信；空结果降级，避免「空列表也算成功」
        key = {"extract_chips": "chips", "classify_features": "features",
               "classify_intent": "intent"}.get(task, "")
        if key and isinstance(data.get(key), list):
            conf = min(conf, 0.9 if data[key] else 0.4)
        elif key and not data.get(key):
            conf = min(conf, 0.4)
        return {"result": data, "confidence": round(conf, 3),
                "accepted": conf >= self.threshold}

    def extract_chips(self, text: str) -> list[str]:
        pred = self.predict("extract_chips", text)
        if not pred or not pred["accepted"]:
            return []
        return [str(x) for x in (pred["result"].get("chips") or [])]

    def classify_intent(self, text: str) -> str | None:
        pred = self.predict("classify_intent", text)
        if not pred or not pred["accepted"]:
            return None
        return pred["result"].get("intent")

    def classify_features(self, text: str) -> list[str]:
        pred = self.predict("classify_features", text)
        if not pred or not pred["accepted"]:
            return []
        return [str(x) for x in (pred["result"].get("features") or [])]


local_router = LocalRouter()

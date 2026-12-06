# -*- coding: utf-8 -*-
"""本地小模型接入（v3.1 骨架 → v3.4 真推理）。

目标：把高频、规则化的子任务（点名型号抽取、意图分类、功能关键词抽取）
交给本地 Qwen3-0.6B + LoRA，减少对云端大模型的调用与 4~5 分钟延迟。

三种后端，按可用性自动选择：
  1. `predict_fn` 注入 —— 测试或接 Ollama / vLLM 时用；
  2. **Transformers 后端**（v3.4 新增）—— 本地 `base model + LoRA adapter`，
     实测（RTX 5060 Laptop 8GB，greedy，≤96 token）：首次加载约 14~18 秒，
     之后 1.8~3.4 秒/条；置信度用生成 token 的平均对数概率；
  3. llama.cpp GGUF —— 无 PyTorch 环境的轻量退路（保留 v3.1 行为）。

安全策略（默认关闭）：
  - 只有设置 `EDA_AGENT_USE_LOCAL_MODEL=1` 才启用；
  - 输出必须是合法 JSON，且置信度 >= 阈值（默认 0.75）才被采纳；
  - 抽取的芯片型号必须能在符号表里找到对应 lib_id，才允许进入设计约束；
  - 低置信度结果只记录、不改变生成与评分，避免小模型幻觉污染主链路。

配置（环境变量）：
  EDA_AGENT_LOCAL_MODEL_DIR   adapter 目录（内含 adapter_config.json）
  EDA_AGENT_LOCAL_BASE        基座模型目录（默认 E:/models/Qwen3-0.6B）
  EDA_AGENT_LOCAL_THRESHOLD   置信度阈值（默认 0.75）
"""
from __future__ import annotations

import json
import os
import re
import threading
from typing import Any, Callable

_SYSTEM = {
    # v3.7：与训练数据 system 提示词逐字一致（不一致会显著拉低效果，
    # v3.4 的意图提示词还是旧 4 类标签，实测拖累 intent 准确率）
    "extract_chips": "你是电路需求解析器。只输出 JSON：{\"chips\":[\"型号\", ...]}，不要解释，不要编造需求中未出现的型号。",
    "classify_features": "你是电路功能解析器。只输出 JSON：{\"features\":[\"功能\", ...]}，功能用简短中文名词，不要解释。",
    "classify_intent": "你是对话意图分类器。只输出 JSON：{\"intent\":\"generate|revise|status|help|knowledge|export|reset|template|library\"}，不要解释。",
}
_KEY = {"extract_chips": "chips", "classify_features": "features",
        "classify_intent": "intent"}

# v3.7：意图白名单（与 nlu.INTENTS 对齐；library 语义最近的是查模板，向上映射）
_INTENT_ALLOWED = {"generate", "revise", "status", "help", "knowledge",
                   "export", "reset", "template", "library"}
_INTENT_MAP = {"library": "template", "chat": "generate", "question": "knowledge"}


def parse_json(text: str) -> dict | None:
    """从模型输出里抠出第一个 JSON 对象（容忍 ```json 包裹）。"""
    if not text:
        return None
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except Exception:  # noqa: BLE001
        pass
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if fenced:
        try:
            return json.loads(fenced.group(1))
        except Exception:  # noqa: BLE001
            pass
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        try:
            obj = json.loads(text[start:end + 1])
            return obj if isinstance(obj, dict) else None
        except Exception:  # noqa: BLE001
            return None
    return None


class TransformersBackend:
    """base + LoRA adapter 的因果语言模型后端（懒加载，失败即返回 None）。"""

    def __init__(self, adapter_dir: str, base_dir: str = "", max_new: int = 96):
        self.adapter_dir = adapter_dir
        self.base_dir = base_dir or os.environ.get("EDA_AGENT_LOCAL_BASE", "")
        self.max_new = max_new
        self._model = None
        self._tok = None
        self._device = "cpu"
        self._lock = threading.Lock()
        self.error = ""

    @property
    def ready(self) -> bool:
        return bool(self.adapter_dir) and os.path.isdir(self.adapter_dir)

    def load(self) -> bool:
        if self._model is not None:
            return True
        with self._lock:
            if self._model is not None:
                return True
            try:
                import torch
                from transformers import AutoModelForCausalLM, AutoTokenizer

                base = self.base_dir
                if not base:
                    cfg_path = os.path.join(self.adapter_dir, "adapter_config.json")
                    with open(cfg_path, "r", encoding="utf-8") as f:
                        cfg = json.load(f)
                    base = cfg.get("base_model_name_or_path") or ""
                if not base or not os.path.isdir(base):
                    self.error = "基座模型目录不存在：%s" % base
                    return False

                use_bf16 = torch.cuda.is_available() and torch.cuda.is_bf16_supported()
                dtype = torch.bfloat16 if use_bf16 else torch.float32
                tok = AutoTokenizer.from_pretrained(self.adapter_dir, trust_remote_code=True)
                model = AutoModelForCausalLM.from_pretrained(
                    base, torch_dtype=dtype, trust_remote_code=True, low_cpu_mem_usage=True)
                try:
                    from peft import PeftModel
                    model = PeftModel.from_pretrained(model, self.adapter_dir)
                except Exception:  # noqa: BLE001  没有 peft 就用基座（效果差但能跑）
                    pass
                model.eval()
                self._device = "cuda" if torch.cuda.is_available() else "cpu"
                model.to(self._device)
                self._tok, self._model = tok, model
                return True
            except Exception as e:  # noqa: BLE001
                self.error = "%s: %s" % (type(e).__name__, str(e)[:160])
                self._model = None
                return False

    def predict(self, task: str, text: str) -> tuple[dict | None, float]:
        if not self.load():
            return None, 0.0
        try:
            import torch

            msgs = [{"role": "system", "content": _SYSTEM.get(task, "")},
                    {"role": "user", "content": str(text)[:1200]}]
            prompt = self._tok.apply_chat_template(msgs, tokenize=False,
                                                   add_generation_prompt=True)
            ids = self._tok(prompt, return_tensors="pt",
                            add_special_tokens=False).to(self._device)
            with torch.no_grad():
                out = self._model.generate(
                    **ids, max_new_tokens=self.max_new, do_sample=False,
                    temperature=None, top_p=None, top_k=None,
                    output_scores=True, return_dict_in_generate=True,
                    pad_token_id=self._tok.pad_token_id or self._tok.eos_token_id)
            seq = out.sequences[0][ids["input_ids"].shape[1]:]
            raw = self._tok.decode(seq, skip_special_tokens=True)
            conf = 0.0
            if out.scores:
                logps = []
                for step, scores in enumerate(out.scores):
                    if step >= len(seq):
                        break
                    lp = torch.log_softmax(scores[0].float(), dim=-1)
                    logps.append(float(lp[seq[step]]))
                if logps:
                    conf = float(torch.exp(torch.tensor(sum(logps) / len(logps))))
            return parse_json(raw), conf
        except Exception:  # noqa: BLE001
            return None, 0.0


class LocalRouter:
    """置信度门控的本地模型路由器（v3.7 支持按任务覆盖阈值）。"""

    def __init__(self, predict_fn: Callable[[str, str], Any] | None = None,
                 threshold: float = 0.75):
        self.threshold = float(os.environ.get("EDA_AGENT_LOCAL_THRESHOLD", threshold))
        self.predict_fn = predict_fn
        self._llama = None
        self._backend = None
        self._lock = threading.Lock()
        self.enabled = bool(predict_fn) or os.environ.get("EDA_AGENT_USE_LOCAL_MODEL") == "1"

    def threshold_for(self, task: str) -> float:
        """任务级阈值：EDA_AGENT_LOCAL_THRESHOLD_INTENT 等优先，否则用全局。"""
        suffix = {"extract_chips": "CHIPS", "classify_features": "FEATURES",
                  "classify_intent": "INTENT"}.get(task, task.upper())
        raw = os.environ.get("EDA_AGENT_LOCAL_THRESHOLD_" + suffix, "")
        try:
            return float(raw) if raw else self.threshold
        except ValueError:  # noqa: BLE001
            return self.threshold

    # -- 后端选择 --
    def backend(self) -> TransformersBackend | None:
        if self._backend is not None:
            return self._backend
        adapter = os.environ.get("EDA_AGENT_LOCAL_MODEL_DIR", "")
        if not adapter or not os.path.isdir(adapter):
            return None
        self._backend = TransformersBackend(adapter)
        return self._backend

    def _load_llama(self):
        if self._llama is not None:
            return self._llama
        path = os.environ.get("EDA_AGENT_LOCAL_MODEL", "")
        if not path or not os.path.isfile(path):
            return None
        try:
            from llama_cpp import Llama  # type: ignore
        except Exception:  # noqa: BLE001
            return None
        with self._lock:
            if self._llama is None:
                self._llama = Llama(model_path=path, n_ctx=2048, verbose=False)
        return self._llama

    # -- 调用 --
    def _invoke(self, task: str, text: str) -> tuple[dict | None, float]:
        if self.predict_fn:
            raw = self.predict_fn(task, text)
            if isinstance(raw, tuple):
                return raw[0], float(raw[1])
            return raw, 1.0 if raw else 0.0
        be = self.backend()
        if be is not None:
            return be.predict(task, text)
        llama = self._load_llama()
        if not llama:
            return None, 0.0
        prompt = (f"<|system|>\n{_SYSTEM.get(task, '')}\n<|user|>\n{text}\n<|assistant|>\n")
        try:
            out = llama(prompt, max_tokens=256, temperature=0.1, stop=["<|user|>"])
            content = out["choices"][0]["text"]
        except Exception:  # noqa: BLE001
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
        key = _KEY.get(task, "")
        if key and isinstance(data.get(key), list):
            # 空列表一律降到 0.4（"什么都没抽到"不能算高置信）；非空保留模型真实置信度
            conf = conf if data[key] else min(conf, 0.4)
        elif key and not data.get(key):
            conf = min(conf, 0.4)
        return {"result": data, "confidence": round(conf, 3),
                "accepted": conf >= self.threshold_for(task)}

    def extract_chips(self, text: str) -> list[str]:
        pred = self.predict("extract_chips", text)
        if not pred or not pred["accepted"]:
            return []
        return [str(x) for x in (pred["result"].get("chips") or [])]

    def classify_intent(self, text: str) -> str | None:
        pred = self.predict("classify_intent", text)
        if not pred or not pred["accepted"]:
            return None
        intent = str(pred["result"].get("intent", "")).strip().lower()
        # 先做旧标签兼容映射（chat/question），再校验白名单
        intent = _INTENT_MAP.get(intent, intent)
        if intent not in _INTENT_ALLOWED:
            return None
        return intent

    def classify_features(self, text: str) -> list[str]:
        pred = self.predict("classify_features", text)
        if not pred or not pred["accepted"]:
            return []
        # v3.7：输出经统一功能词表归一（训练标注与线上共用 backend.features）
        try:
            from ..features import normalize_features
            return normalize_features(pred["result"].get("features") or [])
        except Exception:  # noqa: BLE001
            return [str(x) for x in (pred["result"].get("features") or [])]

    def status(self) -> dict:
        be = self.backend()
        return {"enabled": self.enabled, "threshold": self.threshold,
                "backend": ("transformers" if be else
                            "llama_cpp" if self._llama else
                            "predict_fn" if self.predict_fn else "none"),
                "adapter_dir": os.environ.get("EDA_AGENT_LOCAL_MODEL_DIR", ""),
                "loaded": bool(self._model_loaded()),
                "error": (be.error if be else "")}

    def _model_loaded(self) -> bool:
        return bool(self._backend and self._backend._model is not None)


local_router = LocalRouter()

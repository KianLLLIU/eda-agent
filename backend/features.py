# -*- coding: utf-8 -*-
"""统一功能词表（v3.7）。

背景：v3.4 评估里 classify_features 的 gold 有 222 个离散长尾词，
模型输出一个近义词（「方波输出」vs「方波」）就要靠模糊匹配兜底。
v3.7 起训练标注与线上后处理共用这一套词表：

  - `canonical`：83 个规范词，模型输出与 gold 都归一到这个集合；
  - `alias`：历史长尾词 → 规范词的映射（含「码库存储→非易失存储」这类改名）；
  - 兜底：词表没收录的词原样返回，不做强行归类（fuzzy 评估仍能容忍）。

线上用法（local_model 后处理）：
    from backend.features import normalize_features
    features = normalize_features(model_output_features)
"""
from __future__ import annotations

import json
import os
import sys

_VOCAB: dict | None = None


def _candidate_paths() -> list[str]:
    here = os.path.dirname(os.path.abspath(__file__))
    names = [
        os.environ.get("EDA_AGENT_FEATURE_VOCAB", ""),
        # 源码运行：backend/../training/data/
        os.path.join(here, "..", "training", "data", "feature_vocab.json"),
        # PyInstaller 打包：资源解包目录
        getattr(sys, "_MEIPASS", "") and os.path.join(sys._MEIPASS, "training", "data", "feature_vocab.json"),
        os.path.join(os.getcwd(), "training", "data", "feature_vocab.json"),
    ]
    return [p for p in names if p]


def load_vocab(force: bool = False) -> dict:
    """加载词表（单例）。找不到文件返回空表（canon 退化为原样返回）。"""
    global _VOCAB
    if _VOCAB is not None and not force:
        return _VOCAB
    for path in _candidate_paths():
        if path and os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data.get("canonical"), list):
                    _VOCAB = data
                    return _VOCAB
            except Exception:  # noqa: BLE001
                pass
    _VOCAB = {"canonical": [], "alias": {}, "version": "none"}
    return _VOCAB


def canon_feature(word: str, vocab: dict | None = None) -> str:
    """单个功能词归一：去空白 → 规范词命中 → 别名表 → ASCII 大小写不敏感 → 原样返回。

    v3.8：真实数据里 WIFI / WiFi / wifi 混用，旧版大小写敏感导致
    gold「WiFi」与模型输出「无线通信」对不上（纯口径损失）。
    """
    v = vocab or load_vocab()
    s = str(word or "").strip()
    if not s:
        return ""
    canon = set(v["canonical"])
    alias = v.get("alias", {})
    if s in canon:
        return s
    if s in alias:
        return alias[s]
    low = s.lower()
    for c in canon:
        if c.lower() == low:
            return c
    for a, target in alias.items():
        if a.lower() == low:
            return target
    return s


def normalize_features(items, vocab: dict | None = None) -> list[str]:
    """功能词列表归一：逐词 canon + 规范词集合内才保留？——不，兜底词也保留，
    仅去空白项并按首次出现顺序去重。"""
    out: list[str] = []
    seen: set[str] = set()
    for x in items or []:
        c = canon_feature(x, vocab)
        if c and c not in seen:
            seen.add(c)
            out.append(c)
    return out

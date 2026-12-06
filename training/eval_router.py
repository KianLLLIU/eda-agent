# -*- coding: utf-8 -*-
"""本地小模型评测（v3.4）。

三类任务用不同指标，别混成一个"准确率"糊弄自己：

    extract_chips     型号集合 → 精确率 / 召回率 / F1（点名的 LM2596 漏一个就是错的）
    classify_features 功能集合 → 同上，用集合 F1 而不是逐字匹配
    classify_intent   单标签 → accuracy

同时统计**JSON 可解析率**（模型输出能不能被程序用）与**平均置信度**
（生成 token 的平均对数概率指数化，用来定门控阈值）。

用法：
    python training/eval_router.py --model E:/models/Qwen3-0.6B \
        --adapter training/out/qwen3-0.6b-eda-lora \
        --data training/data/distill_eval.jsonl --out training/reports
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time


def extract_json(text: str) -> dict | None:
    """从模型输出里抠出 JSON 对象（容忍 ```json 包裹与前后废话）。"""
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    raw = fenced.group(1) if fenced else None
    if raw is None:
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            raw = text[start:end + 1]
    if not raw:
        return None
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else None
    except Exception:  # noqa: BLE001
        return None


def set_prf(pred: set, gold: set) -> tuple[float, float, float]:
    if not pred and not gold:
        return 1.0, 1.0, 1.0
    tp = len(pred & gold)
    p = tp / len(pred) if pred else 0.0
    r = tp / len(gold) if gold else 0.0
    f1 = (2 * p * r / (p + r)) if (p + r) else 0.0
    return p, r, f1


def fuzzy_eq(a: str, b: str) -> bool:
    """功能词是自然语言短语，允许"包含"或"高度重叠"算同一个：
    「实时时钟」vs「时钟」、「方波输出」vs「方波」、「大电流H桥」vs「H桥驱动」都该算命中。
    """
    if a == b:
        return True
    if a in b or b in a:
        return True
    ga = {a[i:i + 2] for i in range(max(1, len(a) - 1))}
    gb = {b[i:i + 2] for i in range(max(1, len(b) - 1))}
    if not ga or not gb:
        return False
    inter = len(ga & gb)
    return inter / min(len(ga), len(gb)) >= 0.6


def set_prf_fuzzy(pred: set, gold: set) -> tuple[float, float, float]:
    """一对一的模糊匹配：贪心配对，每个 pred / gold 只用一次，避免一个词吃掉多个。"""
    if not pred and not gold:
        return 1.0, 1.0, 1.0
    used = set()
    hit = 0
    for p in pred:
        for g in gold:
            if g in used:
                continue
            if fuzzy_eq(p, g):
                used.add(g)
                hit += 1
                break
    pr = hit / len(pred) if pred else 0.0
    rc = hit / len(gold) if gold else 0.0
    f1 = (2 * pr * rc / (pr + rc)) if (pr + rc) else 0.0
    return pr, rc, f1


def norm_set(items) -> set:
    out = set()
    for x in items or []:
        s = re.sub(r"\s+", "", str(x)).upper()
        if s:
            out.add(s)
    return out


def load_rows(path: str) -> list[dict]:
    with open(path, "r", encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="E:/models/Qwen3-0.6B")
    ap.add_argument("--adapter", default="training/out/qwen3-0.6b-eda-lora")
    ap.add_argument("--data", default="training/data/distill_eval.jsonl")
    ap.add_argument("--out", default="training/reports")
    ap.add_argument("--max-new", type=int, default=96)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tok = AutoTokenizer.from_pretrained(args.adapter, trust_remote_code=True)
    use_bf16 = torch.cuda.is_available() and torch.cuda.is_bf16_supported()
    dtype = torch.bfloat16 if use_bf16 else torch.float32
    base = AutoModelForCausalLM.from_pretrained(
        args.model, torch_dtype=dtype, trust_remote_code=True, low_cpu_mem_usage=True)
    model = PeftModel.from_pretrained(base, args.adapter)
    model.eval()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model.to(device)

    rows = load_rows(args.data)
    if args.limit:
        rows = rows[:args.limit]

    per_task: dict[str, dict] = {}
    # v3.8：按 source 分组，gate 只看真实原始样本，合成样本只做泛化观察
    groups = ("all", "real", "synth")
    per_group: dict[str, dict[str, dict]] = {g: {} for g in groups}
    details = []
    t0 = time.time()
    try:
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
        from backend.features import normalize_features as _canon_list
    except Exception:  # noqa: BLE001
        _canon_list = None
    for i, r in enumerate(rows, 1):
        msgs = r["messages"]
        task = r.get("task", "unknown")
        gold_text = msgs[-1]["content"]
        prompt = tok.apply_chat_template(msgs[:-1], tokenize=False, add_generation_prompt=True)
        ids = tok(prompt, return_tensors="pt", add_special_tokens=False).to(device)
        with torch.no_grad():
            out = model.generate(
                **ids, max_new_tokens=args.max_new,
                do_sample=False, temperature=None, top_p=None,
                output_scores=True, return_dict_in_generate=True,
                pad_token_id=tok.pad_token_id or tok.eos_token_id)
        seq = out.sequences[0][ids["input_ids"].shape[1]:]
        text = tok.decode(seq, skip_special_tokens=True)

        # 平均对数概率 → 置信度（门控阈值靠它）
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

        pred = extract_json(text)
        gold = extract_json(gold_text) or {}
        src = str(r.get("source") or "")
        which = [g for g in groups if g == "all" or
                 (g == "synth" and src) or (g == "real" and not src)]
        stats = []
        for g in which:
            stats.append(per_group[g].setdefault(task, {
                "n": 0, "json_ok": 0, "conf": 0.0, "p": 0.0, "r": 0.0, "f1": 0.0,
                "acc": 0.0, "fuzzy_p": 0.0, "fuzzy_r": 0.0, "fuzzy_f1": 0.0}))
        stat = stats[0]  # all

        for stat in stats:
            stat["n"] += 1
            stat["conf"] += conf
            if pred is not None:
                stat["json_ok"] += 1

            if task == "extract_chips":
                p, rc, f1 = set_prf(norm_set(pred.get("chips") if pred else []),
                                    norm_set(gold.get("chips")))
                stat["p"] += p; stat["r"] += rc; stat["f1"] += f1
            elif task == "classify_features":
                ps = norm_set(pred.get("features") if pred else [])
                gs = norm_set(gold.get("features"))
                if _canon_list is not None:
                    # 词表归一后比较（与训练标注、线上后处理同一口径）
                    ps = norm_set(_canon_list(sorted(ps)))
                    gs = norm_set(_canon_list(sorted(gs)))
                p, rc, f1 = set_prf(ps, gs)
                stat["p"] += p; stat["r"] += rc; stat["f1"] += f1
                fp, fr, ff = set_prf_fuzzy(ps, gs)
                stat["fuzzy_p"] += fp; stat["fuzzy_r"] += fr; stat["fuzzy_f1"] += ff
            else:
                ok = 1.0 if (pred and str(pred.get("intent", "")).strip().lower()
                             == str(gold.get("intent", "")).strip().lower()) else 0.0
                stat["acc"] += ok

        details.append({"task": task, "source": src or "real",
                        "conf": round(conf, 3), "json_ok": pred is not None,
                        "pred": pred, "gold": gold, "raw": text[:200]})
        if i % 10 == 0 or i == len(rows):
            print("  [%d/%d] %.1fs" % (i, len(rows), time.time() - t0), flush=True)

    def _summarize(table: dict[str, dict]) -> dict:
        out = {}
        for task, s in table.items():
            n = s["n"] or 1
            out[task] = {
                "n": s["n"],
                "json_ok_rate": round(s["json_ok"] / n, 3),
                "avg_conf": round(s["conf"] / n, 3),
                "precision": round(s["p"] / n, 3),
                "recall": round(s["r"] / n, 3),
                "f1": round(s["f1"] / n, 3),
                "accuracy": round(s["acc"] / n, 3),
                "fuzzy_precision": round(s["fuzzy_p"] / n, 3),
                "fuzzy_recall": round(s["fuzzy_r"] / n, 3),
                "fuzzy_f1": round(s["fuzzy_f1"] / n, 3),
            }
        return out

    summary = _summarize(per_group["all"])
    by_group = {g: _summarize(per_group[g]) for g in ("real", "synth")}

    # v3.8：gate 固定用真实原始样本，合成样本不计入门控
    gates = {"extract_chips": ("f1", 0.85), "classify_features": ("fuzzy_f1", 0.80),
             "classify_intent": ("accuracy", 0.90)}
    verdict = {}
    gate_src = by_group["real"] or summary
    for task, (metric, need) in gates.items():
        got = gate_src.get(task, {}).get(metric)
        verdict[task] = {"metric": metric, "need": need, "source": "real" if by_group["real"] else "all",
                         "got": got, "pass": bool(got is not None and got >= need)}

    os.makedirs(args.out, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    payload = {"model": args.model, "adapter": args.adapter,
               "data": args.data, "n": len(rows), "seconds": round(time.time() - t0, 1),
               "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu",
               "summary": summary, "by_group": by_group, "verdict": verdict, "details": details}
    jpath = os.path.join(args.out, "eval-%s.json" % stamp)
    with open(jpath, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)

    lines = ["# 本地小模型评测报告", "",
             "- 基座：`%s`" % args.model, "- 适配器：`%s`" % args.adapter,
             "- 样本：%d 条　耗时：%.1fs　设备：%s" % (len(rows), payload["seconds"], payload["gpu"]),
             "", "| 任务 | 样本 | JSON 可解析 | 平均置信度 | P | R | F1 | 模糊F1 | 准确率 | 门槛 | 结论 |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    v = verdict.get("classify_features", {})
    lines.append("> 门控口径：真实原始样本（source 为空），合成样本仅作泛化观察。")
    lines.append("")
    lines.append("| 组 | 任务 | 样本 | 模糊F1 | F1 | 准确率 | 结论 |")
    lines.append("|---|---|---|---|---|---|---|")
    for group in ("all", "real", "synth"):
        table = summary if group == "all" else by_group.get(group, {})
        for task, s in table.items():
            vv = verdict.get(task, {}) if group == "real" else {}
            lines.append("| %s | %s | %d | %.3f | %.3f | %.3f | %s |" % (
                group, task, s["n"], s["fuzzy_f1"], s["f1"], s["accuracy"],
                ("通过" if vv.get("pass") else "未达标") if vv else "-"))
    mpath = os.path.join(args.out, "eval-report-%s.md" % stamp)
    with open(mpath, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")

    print("\n".join(lines[4:]), flush=True)
    print("\n[json] %s\n[md] %s" % (jpath, mpath), flush=True)
    return 0 if all(v["pass"] for v in verdict.values()) else 1


if __name__ == "__main__":
    sys.exit(main())

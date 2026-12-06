# -*- coding: utf-8 -*-
"""Qwen3-0.6B LoRA 微调（v3.4）。

三类任务一次训一个 adapter（数据里 task 字段区分，system prompt 不同）：

    extract_chips      需求 → {"chips": ["LM2596", ...]}
    classify_features  需求 → {"features": ["降压", "滤波", ...]}
    classify_intent    需求 → {"intent": "generate" | "revise" | "knowledge" | ...}

为什么合在一起训而不是三个模型：
  0.6B 参数量下，一个 adapter 学三个「输出格式不同、输入分布相同」的任务，
  互相之间有正则效果；分开训反而各自过拟合 120~180 条样本。

显存假设：RTX 5060 Laptop 8GB。0.6B bf16 权重约 1.2GB，LoRA r=8 可训练参数约 2M，
batch=2 + grad_accum=4 + max_len=768 在 8GB 上跑得动；不够就把 --batch 降到 1。

用法：
    python training/train_lora.py \
        --model E:/models/Qwen3-0.6B \
        --train training/data/distill_train.jsonl \
        --eval  training/data/distill_eval.jsonl \
        --out   training/out/qwen3-0.6b-eda-lora

冒烟（1 分钟验证流程通不通）：
    python training/train_lora.py --max-steps 8 --batch 1 --max-len 256
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time


def load_rows(path: str) -> list[dict]:
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def balance_rows(rows: list[dict], cap: float = 3.0, seed: int = 42) -> list[dict]:
    """按「task + 主标签」分组过采样，缓解意图 87:1 的类别偏斜。

    意图里 generate 有 87 条、reset 只有 1 条，直接训出来模型只会说 generate（实测 0.583）。
    这里把小类重复到接近中位数，同时限制最大放大倍数 cap，避免只是把同一条背下来。
    """
    import collections
    import random

    groups: dict[str, list[dict]] = collections.defaultdict(list)
    for r in rows:
        task = r.get("task", "")
        label = ""
        try:
            obj = json.loads(r["messages"][-1]["content"])
            if task == "classify_intent":
                label = str(obj.get("intent", ""))
            elif task == "extract_chips":
                label = "chips" if obj.get("chips") else "no_chips"
            else:
                label = "features" if obj.get("features") else "no_features"
        except Exception:  # noqa: BLE001
            pass
        groups["%s|%s" % (task, label)].append(r)

    sizes = sorted(len(v) for v in groups.values())
    target = sizes[len(sizes) // 2] if sizes else 0
    rnd = random.Random(seed)
    out: list[dict] = []
    for key, items in groups.items():
        times = 1
        if target > len(items) and "classify_intent" in key:
            times = max(1, min(int(cap), round(target / len(items))))
        for i in range(times):
            if i == 0:
                out.extend(items)
            else:
                # 复制时轻微打乱顺序，避免同一批里连续出现相同样本
                extra = list(items)
                rnd.shuffle(extra)
                out.extend(extra)
    rnd.shuffle(out)
    return out


def build_example(tokenizer, messages, max_len: int) -> dict | None:
    """把 chat 消息转成 input_ids / labels，且只对 assistant 回答算 loss。

    关键点：如果整段都算 loss，模型有一半梯度花在「复述 system prompt」上，
    0.6B 这种小模型会被拖得很惨，实测收敛慢一倍。
    """
    if len(messages) < 2:
        return None
    prompt_msgs = messages[:-1]
    answer = messages[-1]["content"]
    try:
        prompt_text = tokenizer.apply_chat_template(
            prompt_msgs, tokenize=False, add_generation_prompt=True)
    except Exception:  # noqa: BLE001
        return None
    eos = tokenizer.eos_token or ""
    full_text = prompt_text + answer + eos
    ids = tokenizer(full_text, add_special_tokens=False)["input_ids"]
    prompt_ids = tokenizer(prompt_text, add_special_tokens=False)["input_ids"]
    if len(ids) > max_len:
        # 截断优先保答案：从左边砍 prompt
        keep = max_len - (len(ids) - len(prompt_ids))
        if keep <= 8:
            ids = ids[:max_len]
            labels = [-100] * max(0, len(prompt_ids) - (len(ids) - keep)) + ids[-keep:] if keep > 0 else [-100] * len(ids)
            return {"input_ids": ids, "labels": labels}
        drop = len(ids) - max_len
        ids = ids[drop:]
        labels = [-100] * max(0, len(prompt_ids) - drop) + ids[len(prompt_ids) - drop:]
        return {"input_ids": ids, "labels": labels}
    labels = [-100] * len(prompt_ids) + ids[len(prompt_ids):]
    return {"input_ids": ids, "labels": labels}


class ChatDataset:
    """不继承 torch Dataset，用手写 __getitem__ —— 避免在 import 阶段就要求装 torch。"""

    def __init__(self, rows, tokenizer, max_len):
        self.items = []
        skipped = 0
        for r in rows:
            ex = build_example(tokenizer, r.get("messages") or [], max_len)
            if ex:
                ex["task"] = r.get("task", "")
                self.items.append(ex)
            else:
                skipped += 1
        self.skipped = skipped

    def __len__(self):
        return len(self.items)

    def __getitem__(self, i):
        return self.items[i]


def make_collator(pad_token_id: int):
    def collate(batch):
        import torch

        max_len = max(len(x["input_ids"]) for x in batch)
        input_ids, labels, mask = [], [], []
        for x in batch:
            pad = max_len - len(x["input_ids"])
            input_ids.append(x["input_ids"] + [pad_token_id] * pad)
            labels.append(x["labels"] + [-100] * pad)
            mask.append([1] * len(x["input_ids"]) + [0] * pad)
        return {
            "input_ids": torch.tensor(input_ids, dtype=torch.long),
            "labels": torch.tensor(labels, dtype=torch.long),
            "attention_mask": torch.tensor(mask, dtype=torch.long),
        }
    return collate


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=os.environ.get("EDA_TRAIN_MODEL", "E:/models/Qwen3-0.6B"))
    ap.add_argument("--train", default="training/data/distill_train.jsonl")
    ap.add_argument("--eval", default="training/data/distill_eval.jsonl")
    ap.add_argument("--out", default="training/out/qwen3-0.6b-eda-lora")
    ap.add_argument("--epochs", type=float, default=3.0)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--rank", type=int, default=8)
    ap.add_argument("--alpha", type=int, default=16)
    ap.add_argument("--dropout", type=float, default=0.05)
    ap.add_argument("--max-len", type=int, default=768)
    ap.add_argument("--batch", type=int, default=2)
    ap.add_argument("--accum", type=int, default=4)
    ap.add_argument("--max-steps", type=int, default=-1)
    ap.add_argument("--balance", action="store_true",
                    help="对意图等小类别过采样（推荐开启）")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--log-every", type=int, default=5)
    args = ap.parse_args()

    import torch
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import (AutoModelForCausalLM, AutoTokenizer, Trainer,
                              TrainingArguments, set_seed)

    set_seed(args.seed)
    random.seed(args.seed)
    print("[env] torch %s | cuda %s | %s" % (
        torch.__version__, torch.cuda.is_available(),
        torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu"), flush=True)

    if not os.path.isdir(args.model):
        print("[fatal] 模型目录不存在：%s（先用 modelscope 下载）" % args.model)
        return 2

    tok = AutoTokenizer.from_pretrained(args.model, trust_remote_code=True)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    use_bf16 = torch.cuda.is_available() and torch.cuda.is_bf16_supported()
    dtype = torch.bfloat16 if use_bf16 else torch.float32
    # transformers 5 把 torch_dtype 换成了 dtype；两个都试，兼容 4.x / 5.x
    import inspect as _inspect
    _kw = {}
    try:
        if "dtype" in _inspect.signature(AutoModelForCausalLM.from_pretrained).parameters:
            _kw["dtype"] = dtype
        else:
            _kw["torch_dtype"] = dtype
    except Exception:  # noqa: BLE001
        _kw["torch_dtype"] = dtype
    model = AutoModelForCausalLM.from_pretrained(
        args.model, trust_remote_code=True, low_cpu_mem_usage=True, **_kw)
    model.config.use_cache = False
    # v5 改名 activation_checkpointing_enable，v4 叫 gradient_checkpointing_enable
    for fn in ("gradient_checkpointing_enable", "activation_checkpointing_enable"):
        if hasattr(model, fn):
            try:
                getattr(model, fn)()
                break
            except TypeError:
                continue
    model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)

    lora = LoraConfig(
        r=args.rank, lora_alpha=args.alpha, lora_dropout=args.dropout, bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj",
                        "gate_proj", "up_proj", "down_proj"],
    )
    model = get_peft_model(model, lora)
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    total = sum(p.numel() for p in model.parameters())
    print("[lora] trainable %.2fM / total %.1fM (%.2f%%)"
          % (trainable / 1e6, total / 1e6, 100.0 * trainable / total), flush=True)

    train_rows = load_rows(args.train)
    if args.balance:
        before = len(train_rows)
        train_rows = balance_rows(train_rows, seed=args.seed)
        print("[balance] %d -> %d 条（意图小类过采样）" % (before, len(train_rows)), flush=True)
    train_ds = ChatDataset(train_rows, tok, args.max_len)
    eval_ds = ChatDataset(load_rows(args.eval), tok, args.max_len) if os.path.isfile(args.eval) else None
    print("[data] train %d (skip %d) eval %d"
          % (len(train_ds), train_ds.skipped, len(eval_ds) if eval_ds else 0), flush=True)

    os.makedirs(args.out, exist_ok=True)
    kw = dict(
        output_dir=args.out,
        num_train_epochs=args.epochs,
        max_steps=args.max_steps,
        per_device_train_batch_size=args.batch,
        gradient_accumulation_steps=args.accum,
        learning_rate=args.lr,
        lr_scheduler_type="cosine",
        logging_steps=args.log_every,
        save_strategy="no",
        eval_strategy="no",
        bf16=use_bf16,
        fp16=False,
        optim="adamw_torch",
        report_to=[],
        seed=args.seed,
        dataloader_num_workers=0,
        remove_unused_columns=False,
    )
    # v5 去掉了 warmup_ratio，只留 warmup_steps：按预期步数折算
    _params = set(_inspect.signature(TrainingArguments.__init__).parameters)
    if "warmup_ratio" in _params:
        kw["warmup_ratio"] = 0.05
    else:
        steps = args.max_steps if args.max_steps > 0 else max(
            1, int(len(train_ds) / max(1, args.batch * args.accum) * args.epochs))
        kw["warmup_steps"] = max(1, int(steps * 0.05))
    kw = {k: v for k, v in kw.items() if k in _params}
    targs = TrainingArguments(**kw)

    t0 = time.time()
    trainer = Trainer(model=model, args=targs, train_dataset=train_ds,
                      data_collator=make_collator(tok.pad_token_id))
    trainer.train()
    cost = time.time() - t0

    model.save_pretrained(args.out)
    tok.save_pretrained(args.out)
    info = {
        "base_model": args.model,
        "rank": args.rank, "alpha": args.alpha, "epochs": args.epochs,
        "lr": args.lr, "max_len": args.max_len, "batch": args.batch, "accum": args.accum,
        "train_samples": len(train_ds), "train_seconds": round(cost, 1),
        "trainable_params": trainable, "total_params": total,
        "torch": torch.__version__, "bf16": use_bf16,
        "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu",
        "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    with open(os.path.join(args.out, "train_info.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, ensure_ascii=False, indent=1)
    print("[done] adapter -> %s（%.1f 秒）" % (args.out, cost), flush=True)
    for k in ("base_model", "rank", "train_samples", "train_seconds", "gpu"):
        print("   %-14s %s" % (k, info[k]), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

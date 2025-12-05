# Qwen3-0.6B 蒸馏训练说明（v3.1）

目标：把**点名型号抽取、功能关键词抽取、意图分类**这三个高频子任务蒸馏到本地
小模型，让 Hy4 只负责复杂电路推理。这样单板耗时可以从 4~5 分钟压到 1~2 分钟，
同时减少积分消耗。

> 当前仓库只提供**数据导出、训练命令与接入骨架**，没有提交模型权重。
> 小模型默认关闭（`EDA_AGENT_USE_LOCAL_MODEL` 未设置），不影响现有链路。

## 1. 数据

```bash
python training/export_distill_data.py
```

输出：

| 文件 | 内容 |
|---|---|
| `training/data/distill_train.jsonl` | 训练集（约 405 条） |
| `training/data/distill_eval.jsonl` | 验证集（约 42 条） |
| `training/data/stats.json` | 样本统计 |

数据来源：三轮压测 132 条需求，导出三类任务：

- `extract_chips`：需求 → `{"chips":["STM32F103C8T6", ...]}`
- `classify_features`：需求 → `{"features":["仪表放大", ...]}`
- `classify_intent`：需求 → `{"intent":"generate|revise|question|chat"}`

格式为 `messages` JSONL，兼容 ms-swift 与 LLaMA-Factory。

## 2. 训练（RTX 5060 Laptop 8GB）

先确认 Blackwell sm_120 环境：

```bash
python -c "import torch; print(torch.__version__, torch.cuda.is_available())"
# 需要 PyTorch 2.7+ cu128
```

推荐 ms-swift（对 Qwen3 支持更完整）：

```bash
pip install ms-swift
swift sft \
  --model Qwen/Qwen3-0.6B \
  --train_type lora \
  --dataset training/data/distill_train.jsonl \
  --val_dataset training/data/distill_eval.jsonl \
  --num_train_epochs 3 \
  --per_device_train_batch_size 1 \
  --gradient_accumulation_steps 8 \
  --learning_rate 1e-4 \
  --lora_rank 8 \
  --lora_alpha 16 \
  --max_length 1024 \
  --bf16 true \
  --output_dir output/qwen3-0.6b-eda
```

LLaMA-Factory 替代方案：

```bash
llamafactory-cli train \
  --model_name_or_path Qwen/Qwen3-0.6B \
  --stage sft \
  --finetuning_type lora \
  --dataset_dir training/data \
  --dataset distill_train \
  --eval_dataset distill_eval \
  --template qwen3 \
  --cutoff_len 1024 \
  --per_device_train_batch_size 1 \
  --gradient_accumulation_steps 8 \
  --learning_rate 1e-4 \
  --num_train_epochs 3 \
  --bf16 true \
  --output_dir output/qwen3-0.6b-eda
```

8GB 显存注意事项：

- 0.6B + LoRA + bf16 约 3~4GB，剩余显存给 batch 与 KV cache；不要开 full fine-tune；
- `max_length` 先用 1024，稳定后再试 2048；
- 训练前关闭其他占显存程序，`nvidia-smi` 确认没有残留进程。

## 3. 导出与接入

训练完成后合并 LoRA 并导出 GGUF（llama.cpp）：

```bash
python -m swift export --adapters output/qwen3-0.6b-eda --merge_lora true
# 或使用 llama.cpp 的 convert_hf_to_gguf.py 转 GGUF
```

设置环境变量：

```bash
set EDA_AGENT_USE_LOCAL_MODEL=1
set EDA_AGENT_LOCAL_MODEL=E:\models\qwen3-0.6b-eda-q4.gguf
pip install llama-cpp-python
```

接入点：`backend/agent/local_model.py` 的 `local_router`。它只做**建议**：

- 输出必须是合法 JSON；
- 置信度 ≥ 0.75 才采纳；
- 抽取的芯片必须能在 `SYMBOL_LIB` 找到 `lib_id`，否则丢弃；
- 低置信度只记录，不改变生成与评分。

## 4. 评估

在验证集上至少看三个指标：

| 任务 | 指标 | 建议门槛 |
|---|---|---|
| extract_chips | 型号集合完全一致率 | ≥ 0.85 |
| classify_features | 功能集合 F1 | ≥ 0.80 |
| classify_intent | 准确率 | ≥ 0.90 |

如果达不到门槛，保持本地模型关闭，继续走 Hy4；不要为了「用上小模型」而放宽
置信度阈值，那会把幻觉带进硬约束。

## 5. 数据扩充建议

447 条样本只够跑通流程，不足以稳定上线。建议按以下顺序补：

1. 把三轮压测的失败样本、人工修正记录转成偏好对（chosen/rejected）；
2. 从真实用户对话里脱敏抽取需求（注意隐私）；
3. 对长尾型号做同义改写（`STM32F103` / `STM32F103C8T6` / `STM32`）；
4. 每类至少 1,000 条后再评估是否替换 Hy4 的子任务。

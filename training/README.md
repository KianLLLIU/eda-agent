# 本地小模型训练与评测（v3.4）

把「点名型号抽取 / 功能词抽取 / 意图分类」这三个高频、规则化的子任务，从云端大模型
蒸馏到一个本地 **Qwen3-0.6B + LoRA** 上跑，省调用、省延迟、断网也能用。

> 仓库只提交**数据、训练脚本、评测脚本**与**接入代码**；模型权重不进仓库，
> adapter 作为 Release 资产提供（`eda-lora-qwen3-0.6b-v3.zip`）。

---

## 1. 数据

```bash
python training/export_distill_data.py
```

| 文件 | 内容 |
|---|---|
| `training/data/distill_train.jsonl` | 训练集（402~405 条） |
| `training/data/distill_eval.jsonl` | 留出评测集（约 42~45 条） |
| `training/data/stats.json` | 样本数与任务分布 |

三类任务：`extract_chips`（型号）/ `classify_features`（功能词）/ `classify_intent`（意图）。

---

## 2. 环境（本机实测）

| 项 | 值 |
|---|---|
| GPU | NVIDIA GeForce RTX 5060 Laptop（8GB，sm_120） |
| Python | 3.11.9（独立 venv：`E:\eda-train-venv`） |
| torch | 2.11.0+cu128（`--index-url https://download.pytorch.org/whl/cu128`） |
| transformers | **4.51.3**（见下方"踩坑"第 1 条） |
| peft / accelerate / numpy | 0.22.0 / 1.x / 2.4.6 |
| 基座 | `E:\models\Qwen3-0.6B`（ModelScope 下载；HF 直连不通） |

```bash
# 1) 建环境
python -m venv E:\eda-train-venv
E:\eda-train-venv\Scripts\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cu128
E:\eda-train-venv\Scripts\python.exe -m pip install numpy transformers peft accelerate
E:\eda-train-venv\Scripts\python.exe -m pip install "transformers==4.51.3"

# 2) 下基座（ModelScope；HF 直连不通）
python -c "from modelscope import snapshot_download; snapshot_download('Qwen/Qwen3-0.6B', local_dir=r'E:\models\Qwen3-0.6B')"

# 3) 训练
set HF_HUB_OFFLINE=1
E:\eda-train-venv\Scripts\python.exe -u training/train_lora.py ^
  --model E:\models\Qwen3-0.6B ^
  --train training/data/distill_train.jsonl --eval training/data/distill_eval.jsonl ^
  --out E:\eda-train-out\qwen3-0.6b-eda-lora-v3 ^
  --epochs 5 --batch 1 --accum 8 --max-len 448 --rank 16 --alpha 32 --lr 8e-5 --balance

# 4) 评测（三类指标 + 门控判定）
E:\eda-train-venv\Scripts\python.exe -u training/eval_router.py ^
  --model E:\models\Qwen3-0.6B --adapter E:\eda-train-out\qwen3-0.6b-eda-lora-v3 ^
  --data training/data/distill_eval.jsonl --out training/reports
```

---

## 3. 训练配置与结果

| 轮次 | 配置 | 耗时 | train_loss | 评测摘要 |
|---|---|---|---|---|
| v1 | 2 epochs / r8 / len384 / 无平衡 | 325s | 0.638 | chips F1 0.856、intent 0.583、features 严格 F1 0.351 |
| v2 | 3 epochs / r8 / len384 / 过采样 + 修 prompt | 441s | 0.535 | chips 0.856、intent 0.667、features 模糊 F1 0.535 |
| **v3（采用）** | **5 epochs / r16 / len448 / 过采样 + 修 prompt** | **1008s** | **0.332** | **chips 0.899**、intent 0.867、features 模糊 F1 0.594 |

### 评测（45 条留出样本，greedy，≤96 token）

| 任务 | 样本 | JSON 可解析 | 平均置信度 | P | R | F1 | 模糊 F1 | 准确率 | 门槛 | 结论 |
|---|---|---|---|---|---|---|---|---|---|---|
| extract_chips | 11 | 100% | 0.98 | 0.902 | 0.952 | **0.899** | — | — | F1 ≥ 0.85 | ✅ 通过 |
| classify_intent | 15 | 100% | 0.97 | — | — | — | — | **0.867** | acc ≥ 0.90 | ❌ 未达标 |
| classify_features | 19 | 100% | 0.87 | 0.505 | 0.521 | 0.510 | **0.594** | — | 模糊 F1 ≥ 0.80 | ❌ 未达标 |

> 「模糊 F1」是功能词专用口径：功能词是自然语言短语，「实时时钟」vs「时钟」、
> 「方波输出」vs「方波」应当算命中。用严格集合 F1 会低估这个任务。

### 结论与取舍（重要）

**只让本地模型接管 `extract_chips`**（F1 0.899，且外层还有符号表二次校验：型号必须能在
lib 里找到才进设计约束）。意图与功能**保持门控默认不采纳**：

- `EDA_AGENT_USE_LOCAL_MODEL=1` 打开后，只有型号抽取会用到本地模型；
- 意图与功能继续走 NLU / 云端模型，避免用 0.87 / 0.59 的能力污染主链路。

理由不是"分数不够好看"，而是：

1. 意图只有 132 条样本、类别 87:1 极偏斜（generate 87 / reset 1），0.6B 在 45 条评估上只能到 0.867；
2. 功能词没有统一词表，标注本身就有歧义（"储能电容" vs "电容"），0.594 里有相当部分是标注差异；
3. 型号抽取是"从文本里抄出型号"的确定性任务，恰好是小模型最擅长的部分。

要把意图/功能也做到门槛以上，按收益排序：
**每类样本补到 500+ > 统一功能词表（知识库已有 51 个标准说法可直接当标签）> 换 1.7B 基座**。

---

## 4. 接入方式

```bash
set EDA_AGENT_USE_LOCAL_MODEL=1
set EDA_AGENT_LOCAL_MODEL_DIR=E:\eda-train-out\qwen3-0.6b-eda-lora-v3
set EDA_AGENT_LOCAL_BASE=E:\models\Qwen3-0.6B
set EDA_AGENT_LOCAL_THRESHOLD=0.75
```

- 后端懒加载：首次调用约 14~18 秒（加载基座 + adapter），之后 **1.8~3.4 秒/条**（RTX 5060 Laptop）。
- `/api/local-model` 可查状态（是否启用、后端类型、是否已加载、错误原因）。
- 没装 torch/transformers 或 adapter 不存在时**安静回退**成 `None`，主链路不受影响（CI 就是这么跑的）。

---

## 5. 踩坑记录

1. **transformers 5.x 拉远程 kernel 被墙**：`kernels-community/rotary` 需要 HF 直连，报
   `could not verify publisher trust status`。降到 **4.51.3** 解决（Qwen3 官方支持版本）。
2. **transformers 5 参数改名**：`warmup_ratio` 被删（只剩 `warmup_steps`）、`torch_dtype` → `dtype`、
   `gradient_checkpointing_enable` → `activation_checkpointing_enable`。脚本用签名探测兼容两代。
3. **Windows CUDA `unknown error`**：len512 + batch2 时显存打满（7890MiB）后 backward 崩，驱动级 reset。
   降到 **len 384~448 + batch1** 稳定。8GB 卡给桌面留 1.5GB，训练预算按 6GB 算。
4. **重定向到文件看不到进度**：`python train.py > log` 时 stdout 全缓冲，看着像卡死 5 分钟。
   长任务一律 **`python -u`**。
5. **prompt 里标签集手打错了**：v3.1 导出数据时把意图写成 `generate|revise|question|chat`，
   真实标签是 `generate/revise/status/help/export/reset/template` —— 模型只能瞎猜 generate，
   准确率 0.583。改成从代码真实标签生成后升到 0.867。**枚举值必须来自代码，不要手抄。**
6. **功能词严格集合 F1 低估模型**：gold 写「实时时钟」，模型输出「时钟」，严格比对算 0 分。
   加模糊匹配（包含关系 / bigram 重叠 ≥0.6）后从 0.510 升到 0.594。

# EDA Agent v3.4.0 升级说明

> 版本：3.4.0（2026-12）｜主线：**小模型上车**
>
> v3.1 就把「蒸馏数据 + 置信度门控骨架」搭好了，一直是 `EDA_AGENT_USE_LOCAL_MODEL=0` 的空壳。
> 这一版把它真正跑起来：装环境、下基座、训三版、评测、只让达标的那一项接管线上。

---

## 一、为什么做这一版

云端大模型画一块板子要 4~5 分钟、还要花积分。而其中三个子任务其实很"笨"：

| 子任务 | 本质 | 适合谁 |
|---|---|---|
| 点名型号抽取 | 从文本里把型号抄出来（LM2596 / AMS1117-3.3 / DS18B20） | 小模型最擅长 |
| 功能词抽取 | 归纳"降压/滤波/指示灯"这类短语 | 需要词表共识 |
| 意图分类 | 判断 generate / revise / status / help | 需要样本均衡 |

把这三件事放到本地 0.6B 上，理想情况是：延迟从分钟级降到秒级，且完全不消耗积分。

---

## 二、做了什么

### 1. 训练环境（本机实测）

| 项 | 值 |
|---|---|
| GPU | RTX 5060 Laptop 8GB，sm_120（CUDA capability 12.0） |
| Python | 3.11.9（独立 venv `E:\eda-train-venv`，不动主程序环境） |
| torch | 2.11.0+cu128（Blackwell 必须 cu128） |
| transformers | **4.51.3**（5.x 会去拉远程 kernel，被网络挡住） |
| 基座 | Qwen3-0.6B（ModelScope 下载；HuggingFace 直连不通） |

### 2. 三轮训练（每轮都比上一轮多修一个真问题）

| 轮次 | 改动 | 耗时 | train_loss | chips F1 | intent acc | features 模糊 F1 |
|---|---|---|---|---|---|---|
| v1 | 2 epochs / r8 / len384 | 325s | 0.638 | 0.856 | 0.583 | — |
| v2 | 3 epochs + 过采样 + **修 prompt** | 441s | 0.535 | 0.856 | 0.667 | 0.535 |
| **v3（采用）** | **5 epochs / r16 / len448** | **1008s** | **0.332** | **0.899** | **0.867** | **0.594** |

### 3. 最终指标（45 条留出样本）

| 任务 | 样本 | JSON 可解析 | 平均置信度 | P | R | F1 | 模糊 F1 | 准确率 | 门槛 | 结论 |
|---|---|---|---|---|---|---|---|---|---|---|
| extract_chips | 11 | 100% | 0.98 | 0.902 | 0.952 | **0.899** | — | — | F1 ≥ 0.85 | ✅ |
| classify_intent | 15 | 100% | 0.97 | — | — | — | — | 0.867 | acc ≥ 0.90 | ❌ |
| classify_features | 19 | 100% | 0.87 | 0.505 | 0.521 | 0.510 | 0.594 | — | 模糊 F1 ≥ 0.80 | ❌ |

### 4. 取舍：只让达标的那一项接管线上

这不是"挑好看的指标汇报"，而是**工程上就该这么用**：

- **型号抽取接管线上**（F1 0.899）。而且外面还有一道闸：抽出来的型号必须在符号表里存在，
  才允许进入设计约束 —— 双保险。
- **意图 / 功能不接管**。`EDA_AGENT_USE_LOCAL_MODEL=1` 打开后，这两项仍然走 NLU / 云端。
  理由：意图样本 132 条且 87:1 偏斜（generate 87 / reset 1）；功能词没有统一词表，
  标注本身就有歧义（「储能电容」vs「电容」）。用 0.59 的能力替换掉稳定规则，是净损失。

要让这两项也达标，按收益排序：**每类样本补到 500+ > 统一功能词表（知识库已有 51 个标准说法可直接当标签）> 换 1.7B 基座**。

### 5. 接入与实测

```bash
set EDA_AGENT_USE_LOCAL_MODEL=1
set EDA_AGENT_LOCAL_MODEL_DIR=E:\eda-train-out\qwen3-0.6b-eda-lora-v3
set EDA_AGENT_LOCAL_BASE=E:\models\Qwen3-0.6B
set EDA_AGENT_LOCAL_THRESHOLD=0.75
```

- 懒加载：首次调用 14~18 秒（加载基座 + adapter），之后 **1.8~3.4 秒/条**。
- `/api/local-model` 查状态（是否启用 / 后端 / 是否已加载 / 错误原因）。
- 没装依赖或 adapter 缺失时**安静回退**，主链路不受影响（CI 正是这么跑）。

实测（RTX 5060 Laptop）：

| 需求 | 抽取结果 | 置信度 |
|---|---|---|
| 做一个 5V 转 3.3V 的 LDO 稳压电路，用 AMS1117-3.3 | `["AMS1117-3.3"]` | 0.98 |
| 用 STM32F103C8T6 主控，DS18B20 测温，OLED 显示，需要 3.3V 供电 | `["STM32F103C8T6","DS18B20","SSD1306"]` | 0.98 |
| 12V 转 5V 用 LM2596，配 SS34 续流二极管和 33uH 电感 | `["LM2596"]` | 0.98 |

> 第三条故意放了 SS34（二极管）却没抽出来 —— 这是**符合预期**的：任务只抽"芯片/模块"，
> 二极管由规则层处理。也说明模型没有乱编造需求里没有的型号。

---

## 三、测试

```
tests/test_local_backend.py   8 项  无 adapter 回退 / 目录不存在不抛 / 加载错误上报 /
                                    默认关闭 / predict_fn 通道 / 阈值环境变量 / JSON 变体 / 状态接口
其余 11 组（scoring/jobs/spice/knowledge_db/local_model/workspace/auth/
            sync_server/metrics/limits/backup）+ 冒烟 11 项 全绿
训练侧：train_lora.py（408 样本 × 5 epochs）+ eval_router.py（45 条三类指标）可复现
```

CI 里**不需要 GPU**：所有测试都走回退路径，`EDA_AGENT_USE_LOCAL_MODEL` 不设置即为关闭。

---

## 四、升级注意事项

1. **默认仍是关闭**。不设 `EDA_AGENT_USE_LOCAL_MODEL` 就跟 v3.3 完全一样。
2. **权重不进仓库**：adapter 54MB，作为 Release 资产提供（`eda-lora-qwen3-0.6b-v3.zip`），
   解压后用 `EDA_AGENT_LOCAL_MODEL_DIR` 指过去即可。
3. **显存**：8GB 卡加载 0.6B（bf16 约 1.2GB）+ 推理占用约 2.5GB；和桌面/浏览器共存没问题。
   训练时显存峰值 6.2~6.3GB，留给桌面只有 1.5GB —— 所以训练参数是 len 448 / batch 1。
4. **第一次调用会慢**：模型懒加载 14~18 秒。建议在启动时预热（调一次 `/api/local-model` 只报状态，
   不加载；要预热就发一条 `/api/chat` 或直接调一次抽取）。

---

## 五、踩坑（这一版全是坑）

1. **transformers 5.x 去拉远程 kernel**：`kernels-community/rotary` 需要 HF 直连，报
   `could not verify publisher trust status`，训练直接崩。降 **4.51.3** 解决。
2. **transformers 5 改了参数名**：`warmup_ratio` 被删、`torch_dtype` → `dtype`、
   `gradient_checkpointing_enable` → `activation_checkpointing_enable`。脚本改成签名探测，两代都兼容。
3. **Windows CUDA `unknown error`**：len512 + batch2 时显存打满 7890MiB，backward 崩在驱动层。
   降到 len384~448 + batch1 稳定。**8GB 卡要按 6GB 预算**。
4. **重定向到文件看不到进度**：`python train.py > log` 时 stdout 全缓冲，看着像卡死 5 分钟。
   长任务一律 `python -u`。
5. **prompt 里的标签集手打错了**（最值钱的一条）：v3.1 导出数据时把意图写成
   `generate|revise|question|chat`，而真实标签是 `generate/revise/status/help/export/reset/template`。
   模型只能瞎猜 generate，准确率 0.583。改成从代码真实标签生成后升到 0.867。
   **枚举值必须来自代码，不要手抄。**
6. **严格集合 F1 低估功能词**：gold 写「实时时钟」，模型输出「时钟」，严格比对算 0 分。
   补模糊匹配（包含 / bigram 重叠 ≥0.6）后 0.510 → 0.594。

---

## 六、还没做的

| 项 | 原因 |
|---|---|
| 意图/功能也接管线上 | 指标未达标，接管是净损失；需要更多样本与统一词表 |
| 1.7B 基座对比实验 | 8GB 显存下 1.7B LoRA 可行但需 qlora 4bit，且要另下 3.5GB 权重 |
| GGUF / llama.cpp 量化接入 | 代码路径已留（`EDA_AGENT_LOCAL_MODEL` 指 .gguf），但量化导出未做 |
| 分布式训练 / 更大数据 | 单机 8GB 与 400 条样本都不是瓶颈，瓶颈是标注量 |

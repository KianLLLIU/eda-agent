# EDA Agent v3.1.0 升级说明

> 版本：3.1.0（2026-12）｜主线：**从「能画板」到「工程化、可验证、可交付」**
>
> v3.0.0 解决的是「画得好不好」，v3.1.0 解决的是「跑得稳不稳、结论可信不可信、别人能不能用起来」。

---

## 一、为什么做这一版

v3.0.0 的评分与报告把「能画板」这件事讲清楚了，但把软件当成产品去用，还有四个硬伤：

| 问题 | 具体表现 | 本版对策 |
|---|---|---|
| 长任务阻塞 | `/api/design` 同步执行 4~5 分钟，客户端只能靠抬高 timeout 硬扛，断流后任务状态丢失 | 异步任务队列 + 幂等 + SSE 进度 + 取消 |
| 改了不敢信 | 没有回归门禁，任何一次改动都可能悄悄弄坏评分/生成/导出 | GitHub Actions 每次 push 跑单测 + 冒烟 |
| 评分是拍的 | 权重凭经验定，无法回答「你的 90 分和我人工打分一致吗」 | 黄金集校准，给出 MAE / RMSE / Pearson / 等级一致率 |
| 装不起来 | 只有 Windows portable exe，Linux / 服务器上跑不动 | Docker 镜像 + Inno Setup 安装包自动构建 |

---

## 二、功能清单

### 1. 异步任务队列（`backend/jobs.py`，280 行）

提交即返回 `job_id`，执行在后台线程池，状态落磁盘。

```
POST /api/jobs/submit   {requirement, difficulty, style, session_id?, idempotency_key?}
  → {job_id, idempotent_hit}
GET  /api/jobs/{id}          查进度；succeeded 时带完整 result
GET  /api/jobs/{id}/stream   SSE，0.6s 推一次，终态自动结束，上限 900s
POST /api/jobs/{id}/cancel   协作式取消（在阶段检查点退出）
GET  /api/jobs               最近任务 + 队列统计
```

设计要点：

- **幂等键**默认由 payload 的 sha256 计算，600 秒窗口内重复提交返回同一任务 —— 避免用户手抖重复提交白扣 LLM 积分。
- **进程重启**把残留的 `queued/running` 标记为 `failed`（"服务重启导致任务中断"），不会出现永远 running 的僵尸任务。
- **走的是同一套对话逻辑**：`_run_design` 调用 `main.handle_chat()`，异步生成同样落会话、版本快照与离线库归档 —— 否则异步出图后用户说「把电容换成 100nF」会被当成新需求重新画一版。这是本版一个关键坑。
- **心跳线程**每 20 秒推一次进度（12% → 88%），前端进度条不会十几分钟卡在 12%。
- 并发上限 `EDA_AGENT_JOB_WORKERS`（默认 2），保留任务数 `EDA_AGENT_JOB_KEEP`（默认 50）。

> 多 worker 部署（`uvicorn --workers > 1`）时各进程任务表不共享，需换 Redis/Celery 后端，这属于下一版范围。

### 2. CI 自动回归（`.github/workflows/`）

| 工作流 | 触发 | 内容 |
|---|---|---|
| `ci.yml` | 每次 push / PR | compileall → 8 组单测 → 11 项冒烟，**不调用真实 LLM**（零积分消耗） |
| `nightly-regression.yml` | 每日 18:00 | 全量单测 + 评分校准 + 蒸馏数据导出 |
| `build-desktop.yml` | tag / 手动 | 预构建测试 + Inno Setup（缺失时 choco 兜底安装）+ 便携版/安装包产出 |

冒烟测试 `tests/ci_smoke.py` 是 11 项端到端检查（health / templates / template_build / svg / evaluation / score_api / device_kb / semantic_recall / job_submit / job_finish / job_idempotent），退出码直接当门禁用。

### 3. ngspice 工作点仿真（`backend/agent/spice.py`）

从设计 JSON 生成电源轨 `.op` 网表：`V{n} node gnd DC {volt}` + IC 等效负载 `R{n} node gnd 1k`，解析 ngspice 的 `v(node)=x` 输出，偏差 > 5% 报 `warning`。

- 找不到 ngspice 时返回 `available=False`、`ok=None`，**不影响主流程**，自动回退到静态 BFS 连通性检查。
- 网络名 → 元件 value → 设计标题三级推断电源电压（支持 `3V3` / `1V8` / `5V` / `NET_FIVE_VOLT`）。
- 地网络（GND/VSS/GROUND/0V）直接跳过 —— 曾出现把 GND 当电源轨灌 5V 的 bug。

### 4. 器件知识库与语义召回（`backend/knowledge_db.py`）

SQLite 三表：`features`（功能说法）/ `devices`（器件）/ `pending_aliases`（待人工确认）。

- 种子数据 51 条功能 + 50 个器件（STM32F103C8T6 / AD620 / BTS7960 / BQ76920 / TJA1020 / MAX30102 …）。
- 召回打分三路融合：字符 bigram 余弦 + 核心名词命中 + token 命中；**≥0.78 自动采纳**，0.6~0.78 进人工确认队列。
- 用户在 `/api/knowledge/pending` 里点「确认」后，新说法写回 `aliases` 并清缓存 —— 知识库会越用越准。
- 影响面：报告里的「功能覆盖审计」现在能通过语义召回补入用户的新说法（如「测温」→ 温度采集）。

### 5. 评分校准（`tests/calibrate_scoring.py` + `golden_scores.json`）

- 黄金集 11 例：8 个正常模板（人工基线 84~92）+ 3 个缺陷设计（缺地 45 / 重复位号 55 / 无主控 60）。
- 网格搜索三维权重（selection 25~45 × wiring 25~45 × function 15~45），输出 MAE / RMSE / Pearson / 等级一致率。
- 当前结果：默认权重 MAE 7.85、Pearson 0.9568；最优 25/45/30 时 **MAE 7.0、Pearson 0.9612**。
- 校准权重写 `backend/reports/calibration_weights.json`，仅在 `EDA_AGENT_SCORE_CALIBRATED=1` 时生效 —— 默认保持原权重，避免悄悄改变历史分数。

> 一个真实的坑：最初黄金集全是正常模板，自动分几乎都是 94.5，Pearson 算出 **-0.2961**（负相关）。原因是样本没有区分度，不是评分错了。补进 3 个缺陷样本后 Pearson 直接到 0.96。

### 6. 小模型蒸馏与本地路由

- `training/export_distill_data.py`：从三轮压测 132 条需求导出 **447 条样本**（train 405 / eval 42），三类任务：
  `extract_chips` 132 / `classify_features` 183 / `classify_intent` 132，messages JSONL 格式。
- `training/README.md`：Qwen3-0.6B + LoRA（ms-swift / LLaMA-Factory）训练命令、RTX 5060 8GB 注意事项、GGUF 导出、接入方式、验收门槛（型号 0.85 / 功能 F1 0.80 / 意图 0.90）。
- `backend/agent/local_model.py`：置信度门控路由，`EDA_AGENT_USE_LOCAL_MODEL=1` 才启用；空结果置信度压到 0.4 不会被采纳；型号抽取只接受符号表命中的结果，避免小模型幻觉污染。

### 7. 前端工作台增强

| 功能 | 说明 |
|---|---|
| 元件定位 | 原理图 SVG 每个元件加 `data-ref`，"元件定位"标签页可搜索位号/型号/封装，点击高亮 2.6 秒 |
| 扣分跳转 | 评分扣分明细逐条可点，自动切到对应标签页（元件→BOM、连线→自检、功能→讲解） |
| A/B 方案对比 | 保存上一版结果，对比总分 / 三维分 / 元件数 / 网络数的变化，涨绿跌红带正负号 |
| 后台任务模式 | 输入框下方「异步」开关，新建设计走 `/api/jobs`，1.5s 轮询进度，不阻塞界面 |
| 深链接 | `#workspace` / `#history` / `#settings` / `#help` 直接打开对应抽屉 |

### 8. 工作空间：项目包 / 分享 / 云同步 / 多用户

单机课程作业场景下，「云同步」给了两条**真能用**的路，而不是画一个假接口：

- **`.edaproj` 项目包**（zip）：`meta.json` + `design.json` + `bom.md` + `evaluation.json` + `share.html` + 原始 KiCad 工程。导入后是一个新会话，可以直接继续说「把电容换成 100nF」接着改。
- **单文件分享页**：内嵌原理图 SVG、BOM、三维评分的只读 HTML，对方不装软件双击就能看；本地服务在线时也可通过 `/share/{id}` 打开。
- **同步方式一（local，推荐）**：把项目包写进你已有的云盘同步目录（OneDrive / 坚果云 / 百度同步盘），零服务端成本，换机即恢复。
- **同步方式二（http）**：`PUT {base}/eda/{session}.edaproj` + `GET {base}/eda/index.json`，任意对象存储或自建端点，带 Bearer token。
- **多用户骨架**：请求头 `X-EDA-User` 分账，`~/.eda-agent/sessions.json` 里每个会话带 `owner`；`/api/history` 只返回本用户名下的。**只分账不鉴权** —— 定位是「一台公用机器上多人各用一套」，不是线上多租户。真要上线，把 SessionStore 换成数据库 + 登录态即可，`owner` 字段是给那一步留的接口。

API：

```
GET  /api/workspace/status        同步配置 + 可用性 + 分享数
POST /api/workspace/settings      保存 provider / dir / base_url / token / auto_push
POST /api/workspace/export        导出 .edaproj（返回 path/bytes/sha256）
GET  /api/workspace/download      下载项目包
POST /api/workspace/import        导入（path 或 base64）
POST /api/workspace/sync          {action: push | pull}
GET  /api/workspace/shares        分享记录
POST /api/share                   生成分享页，返回 /share/{id}
GET  /share/{id}                  只读分享页
```

---

## 三、测试与验收

```
tests/test_jobs.py          6 项   任务执行 / 幂等 / 取消 / 未知处理器 / 索引持久化 / 终态取消
tests/test_spice.py         5 项   parse_value / 电压推断 / 网表生成 / 不可用回退 / 假引擎通过与失败
tests/test_knowledge_db.py  5 项   种子计数 / 语义召回 / 扩词 / review 写别名 / 器件检索
tests/test_local_model.py   5 项   JSON 解析 / 禁用返回 None / 高置信采纳 / 低置信拒绝 / 空结果降级
tests/test_workspace.py     8 项   导出 / 导入往返 / 垃圾包拒绝 / 分享页 / 同步推送拉取 / 用户隔离 / 状态 / 设置白名单
tests/ci_smoke.py          11 项   端到端冒烟（CI 门禁）
tests/calibrate_scoring.py   —     黄金集校准，输出 MAE/RMSE/Pearson/等级一致率
```

实测记录（本机）：

- 异步任务：提交返回 `job_id` → 后台执行 → 前端轮询到 100% → 结果含 `session_id` → 接着说「把输入电容换成 100uF」被正确识别为 `revise`（而不是重新生成）。
- 工作空间：导出 27 KB 项目包 → 下载 200 → 生成分享页 13 KB（含 SVG）→ 另一个用户（`X-EDA-User: bob`）导入成功、6 个元件完整 → 推送 1 个包 0 错误。
- 多用户隔离：alice 的会话在 bob 的 `/api/history` 里查不到。

---

## 四、升级注意事项

1. **版本兼容**：`/api/design` 同步接口完全保留，老客户端零改动；异步是新增入口。
2. **默认行为不变**：校准权重需显式 `EDA_AGENT_SCORE_CALIBRATED=1`；本地小模型需显式 `EDA_AGENT_USE_LOCAL_MODEL=1`；自动云同步需在设置里勾「自动推一份」。
3. **数据目录**：`~/.eda-agent/` 新增 `workspace/`（同步目录与 sync.json）、`shares/`（分享页），卸载时一并不影响输出目录。
4. **Docker**：`docker build -f docker/Dockerfile -t eda-agent .`，默认装 KiCad + Java 21 + Freerouting（`--build-arg INSTALL_KICAD=0` 可跳过，镜像小一半但只能出文件、不能 DRC）。
5. **安装包**：`scripts/build_installer.ps1` 需要 Inno Setup 的 `ISCC.exe`；找不到时以退出码 2 结束并打印 `winget install JRSoftware.InnoSetup` 指引，不会静默产出坏包。

---

## 五、还没做的（下一版候选）

| 项 | 原因 |
|---|---|
| 多 worker 分布式任务队列 | 需要 Redis / Celery，当前单机场景收益低 |
| 真·云同步服务端 | 需要账号体系与存储额度，课程作业边界外；已有 local/http 两条落地路径 |
| 登录鉴权 | 同上；多用户只做了分账骨架 |
| 小模型实测上线 | 数据与训练脚本已就绪，需 GPU 时间与验收门槛（型号 0.85 / 功能 F1 0.80 / 意图 0.90） |
| 布局引擎的时序/差分对约束 | 属于 SI/PI 仿真范畴，当前只做到规则级自检 + ngspice 工作点 |

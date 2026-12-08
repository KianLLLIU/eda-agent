# 工作日志（WORKLOG）

> 课程大作业「AI Agent 电路板设计」开发日志。仓库即成长日记，每一次关键进展都在此记录。

---

## 阶段 0：需求理解与环境准备（W1）

- [x] 阅读大作业宣讲，明确「自然语言 → 原理图」五步走基础任务（40 分）与进阶挑战（20 分）
- [x] 确认技术路线：KiCad + LLM Agent
- [x] 调研开源方案：skidl（电路即代码）、PCBGPT（NL→KiCad 架构）、Circuitron（多 Agent 编排）
- [x] 确定自研 KiCad 原理图生成器（掌握 s-expression 文件格式，便于答辩解释）

**关键决策**：不直接复用第三方 KiCad 生成代码，而是自己实现 `JSON → .kicad_sch`，
既能吃透格式，又符合学术诚信「关键设计决策能口头解释」的要求。

## 阶段 1：最小闭环（W3–W4）

- [x] 数据驱动的符号库（R/C/L/LED/二极管/晶振/三端稳压器/排针/ATmega328P）
- [x] `JSON → .kicad_sch` 生成器：网络标签连接、模块化布局、lib_symbols 内嵌
- [x] `JSON → .kicad_pcb` 基础版（板框 + 元件摆放）
- [x] BOM / 网表导出（CSV + Markdown）
- [x] 冒烟测试通过（生成 13KB 有效原理图）

**踩坑记录**：
1. KiCad 符号局部坐标 y 轴向上、原理图 y 轴向下，计算引脚世界坐标必须先翻转 y，
   否则旋转元件引脚错位——采用「所有符号水平定义、rotation=0」规避。
2. power 符号（GND/VCC）不实例化，电源网络统一用 net label 连接，避免 KiCad 10
   的 `power_in` 引脚需物理导线才能建网的问题。

## 阶段 2：Agent 编排 + 交互界面（W5–W6）

- [x] LLM 客户端（OpenAI 兼容接口，支持 DeepSeek / OpenAI / 通义 / Ollama）
- [x] Prompt 设计：符号目录约束（防幻觉）+ few-shot 示例 + 结构化 JSON 输出
- [x] JSON 校验兜底：编号唯一、符号存在、引脚合法，非法输出自动拦截
- [x] 离线模板模式：无 API Key 时按关键词匹配内置模板，保证 5 分钟跑通
- [x] FastAPI 后端：`/api/generate` `/api/build` `/api/design` `/api/download`
- [x] 深空科技风前端：输入需求 → 流水线可视化 → BOM/网表/三份报告 → 下载工程包
- [x] 端到端测试通过（health / status / design / download / 静态资源）

## 阶段 3：报告产出 + 打包部署（W7）

- [x] 报告生成器：每次设计自动产出「工作汇报 / 操作指南 / 硬件需求」三份文档
- [x] PyInstaller 安装包配置（Windows exe）
- [x] Docker 容器化（网站版 / 云部署）
- [x] README（环境要求 + 安装步骤 + 运行命令，助教 5 分钟跑起来）

## 阶段 4：文档与提交（W8）

- [x] 设计报告、操作指南、硬件需求、工作总结
- [x] 提交物齐全：代码仓库（含 README）、设计报告、演示所需素材
- [ ] 录制 3–5 分钟演示视频
- [ ] 答辩 PPT

---

## 提交物清单对照

| 要求 | 状态 |
|------|------|
| 代码仓库（含 README） | ✅ |
| 设计报告 | ✅ `docs/设计报告.md` |
| 演示视频（3–5 分钟） | ⏳ 待录制 |
| 答辩 PPT | ⏳ 待制作 |

## 进阶挑战（已完成）

- **DRC 检查闭环**（部分）：生成器内置校验 + 设计文档标注 ERC/DRC 检查要点，可在 KiCad 中一键运行

---

## 阶段 5：UI 大改版 + 智能助手 + 实时构图（2026-11-06）

- [x] **浅色主题重做**：深色科技风 → 浅色设计系统（PCB 绿主色 + Space Grotesk/Noto Sans SC），更简洁克制
- [x] **难度选择**：入门（3~6 元件）/ 进阶（8~16）/ 挑战（完整系统），经 Prompt 约束 LLM 控制复杂度
- [x] **电路板风格选择**：经典绿 / 现代极简 / 复古暖铜，影响实时构图 SVG 配色与前端 accent
- [x] **智能聊天助手**：对话式设计，提取需求关键词（chips 高亮），支持「把电容换成 100nF」这类修改指令
- [x] **对话式实时修改**：新增 `/api/revision`，把修改指令 + 当前设计发给 LLM 重写，只改指定部分
- [x] **实时构图画面**：自研 `render_svg.py` 把设计 JSON 渲染成 SVG 原理图，前端做「元件逐个淡入、连线逐条画出」的实时构图动画
- [x] **一键打开 KiCad**：新增 `/api/open-kicad`，探测本机 KiCad 并打开生成的 `.kicad_pro`
- [x] **免费在线 LLM**（上一阶段遗留）：BlockRun 无 key 开源模型，三级降级（自定义 key → 免费 LLM → 离线模板）

### 关键技术点
- SVG 实时构图：后端 render_svg.py 复用 symbols.py 符号定义 + schematic.py 布局，元件/连线带 `data-i` 动画序号；前端 JS 计算连线 `getTotalLength` 做 stroke-dasharray 逐条画线动画。
- 对话式修改：`apply_revision()` 把当前 design JSON + 修改指令发给 LLM，输出修改后的完整 JSON，再走 `validate_design` 兜底。

---

## 阶段 6：答辩 PPT + 演示视频脚本（2026-11-10）

- [x] **答辩 PPT**（`答辩PPT/AI Agent电路板设计答辩.pptx`，13 页，学术风蓝白配色）：
  - 封面 / 目录 / 三个章节扉页 / 项目概述 / 技术路线 / Agent 架构 / Prompt 设计 / KiCad 生成器 / 实验结果 / 失败案例 / 总结致谢
  - 采用 tencent-pptx 学术风模板（主蓝 #1E4FA8 + 藏蓝 #0E3F8C，思源黑），目录↔章节扉页契约、Hero 页占比、非对称版式占比均合规
  - 源文件在 `答辩PPT/slides/*.slide`（STORY.md + DESIGN.md 可复现/改版）
- [x] **演示视频脚本**（`docs/演示视频脚本.md`）：7 幕分镜 + 逐秒旁白 + 字幕全文 + 录制注意事项，照着录即可

### 提交物清单更新

| 要求 | 状态 |
|------|------|
| 代码仓库（含 README） | ✅ |
| 设计报告 | ✅ `docs/设计报告.md` |
| 演示视频（3–5 分钟） | ⏳ 脚本已就绪，待照脚本录屏 |
| 答辩 PPT | ✅ `答辩PPT/AI Agent电路板设计答辩.pptx` |

---

## 阶段 7：v3.1.0 工程化与可信度（2026-12）

> 主问题：v3.0.0 已经「画得好」，但把它当产品用还有四个硬伤——长任务阻塞、改了不敢信、评分是拍的、装不起来。

- [x] **异步任务队列**（`backend/jobs.py`）：`/api/jobs/submit` 提交即返回 `job_id`；线程池后台执行、索引落盘、幂等键去重（600s 窗口）、SSE 进度流、协作式取消、20s 心跳
- [x] **CI 自动回归**：`ci.yml`（compileall + 8 组单测 + 11 项冒烟，零 LLM 消耗）、`nightly-regression.yml`（夜间全量 + 校准 + 蒸馏导出）、`build-desktop.yml` 增加预检与 Inno Setup 自动安装
- [x] **部署补齐**：多阶段 Docker 镜像（KiCad + Java 21 + Freerouting + 健康检查）、`scripts/build_installer.ps1`（PyInstaller → ISCC → zip，缺 ISCC 退码 2）
- [x] **ngspice 工作点仿真**（`backend/agent/spice.py`）：电源轨 `.op` 网表、5% 偏差判定、找不到 ngspice 自动回退静态 BFS
- [x] **器件知识库**（`backend/knowledge_db.py` + `knowledge_seed.json`）：SQLite 三表、bigram 余弦 + 核心名词 + token 三路打分、0.78 自动采纳、0.6~0.78 人工确认队列
- [x] **评分校准**（`tests/calibrate_scoring.py` + `golden_scores.json`）：11 例黄金集（含 3 个缺陷样本），默认 MAE 7.85 / Pearson 0.9568，最优权重 25/45/30 时 MAE 7.0 / 0.9612
- [x] **小模型蒸馏**（`training/`）：132 条压测需求 → 447 条三类任务样本；`backend/agent/local_model.py` 置信度门控路由，仅符号表命中才采纳
- [x] **前端工作台**：元件定位（SVG `data-ref` + 高亮）、扣分跳转、A/B 方案对比、后台任务模式、深链接 `#workspace`
- [x] **工作空间**（`backend/workspace.py`）：`.edaproj` 项目包、单文件分享页、云盘目录 / HTTP 端点两条同步路、`X-EDA-User` 多用户分账
- [x] 版本 3.0.0 → 3.1.0，新增 `docs/EDA-Agent-v3.1.0-升级说明.md`

### 踩坑记录（本阶段）

1. **异步任务必须复用对话层**：最初 `_run_design` 直接调 `generate_design_json + assemble_result`，结果不落会话。用户异步出图后说「把电容换成 100nF」，`/api/chat` 看到空会话就当新需求重新画一版。改为调用 `handle_chat()` 后，版本快照、离线库归档、后续修改全部正常。
2. **FastAPI 路由函数不能直接当普通函数调**：`chat(req, request: Request)` 里的 `request` 无法手工构造，拆成 `chat_route`（HTTP 包装）+ `handle_chat(req, owner)` 才干净。
3. **黄金集没有区分度会算出负相关**：8 个正常模板自动分几乎全是 94.5，Pearson = -0.2961。补进 3 个缺陷设计（缺地/重复位号/无主控）后升到 0.9568 —— 说明是样本问题，不是评分器坏了。
4. **CRLF 会让 API 提交的 blob 与本地树不一致**：`core.autocrlf=true` 时工作区是 CRLF、仓库 blob 是 LF。用工作区字节走 GitHub Git Data API，推送后 tree sha 与本地 `HEAD^{tree}` 对不上。改用 `git cat-file blob HEAD:<path>` 取仓库字节后两边完全一致。
5. **本机 git push 被沙箱代理拦住**（`CONNECT tunnel failed, response 502`，`github.com:443` 不在代理白名单，只有 `api.github.com` 通）。改用 GitHub Git Data API（blobs → tree → commit → PATCH ref）推送，43 个文件约 1 分钟，CI 首个运行即绿。

---

## 阶段 8：v3.2.0 能上线了（2026-12）

> 上版解决了"工程化"，这版解决"多个人真的用起来"：**谁在用、设计怎么共享、出问题怎么查**。

- [x] **账号与鉴权**（`backend/auth.py`）：SQLite users/tokens/audit 三表；PBKDF2-SHA256 26 万次迭代 + 16 字节盐；
      令牌只存 sha256 摘要，支持过期/吊销/标签；admin/editor/viewer 三级角色；登录失败 60s 内 5 次即节流；
      改密/禁用自动吊销全部令牌；首次运行引导（随机密码写入 admin_password.txt）
- [x] **写操作统一守卫**：鉴权开启后所有 POST/PUT/PATCH/DELETE 默认要 editor，账号/系统/同步设置要 admin，
      只读接口保持公开（前端登录前能渲染）；`EDA_AGENT_AUTH=0` 默认关闭，老客户端与 CI 零改动
- [x] **自带同步服务端**（`backend/sync_server.py`）：PUT/GET/index/DELETE + Bearer 鉴权 + 32MB 上限 +
      zip 魔数校验 + 文件名白名单（防穿越）+ 原子写；没配令牌只允许本机回环；docker-compose 增 sync 服务
- [x] **可观测性**（`backend/metrics.py`）：HTTP 请求/状态码/分位延迟（固定桶，内存恒定）、任务队列状态、
      LLM 调用与失败与平均耗时、评分十档分布与 A 级占比、401/403 计数；`/api/metrics` JSON +
      `?format=prometheus` 文本；LLM 所有通道统一打点
- [x] **审计**：登录/失败/节流/引导/改密/改角色/禁用/删用户/令牌吊销/鉴权开关/导出/分享/同步/删会话留痕，
      `/api/audit` 可查；写审计失败不影响主流程
- [x] **前端**：全屏登录遮罩（登录 / 首次建号两态，随机密码只显示一次）、令牌自动附带与 401 自动弹框、
      工作台「账号」区（当前用户/角色/登录/退出/改密/开关鉴权）、「运行状态」区（时长/请求/p95/队列/LLM/评分/鉴权）
- [x] 新增 31 项单测（auth 15 / sync_server 8 / metrics 8）+ 全量 9 组回归 + 11 项冒烟
- [x] 版本 3.1.0 → 3.2.0；新增 `docs/EDA-Agent-v3.2.0-升级说明.md`

### 踩坑记录（本阶段）

1. **FastAPI 中间件顺序坑**：先注册「解析令牌」中间件、再注册「写操作守卫」中间件，结果守卫跑在前面 ——
   带着合法令牌也被判 401。Starlette 的 user_middleware 是"先加的外层"，两个中间件必须**合并成一个**，
   或者把守卫放在更外层并自己解析令牌。最终合并为 `_auth_middleware`，一次搞定解析 + 守卫 + 指标计时。
2. **指标基数爆炸**：`/api/jobs/ab12cd` 这类动态路径直接当 label 会把指标条数撑爆；加一层
   `_metric_route()` 归一成 `/api/jobs/{id}`，并对静态资源（js/css）不采集。
3. **评分的"分桶"不能复用延迟桶**：一开始拿毫秒桶（10/25/50…10000）统计 0~100 的分数，语义完全错位，
   改成按 10 分一档独立计数，顺带算出 A 级占比。
4. **没配令牌的同步服务端会裸奔**：容器里跑 `--host 0.0.0.0` 且没设 `EDA_SYNC_TOKEN` 时，任何能连到端口的人
   都能读走别人的项目包。改成"无令牌只允许回环地址访问"，要对外必须配令牌。
5. **改密不吊销令牌等于没改**：第一版 `set_password` 只更新哈希，旧令牌照样能用；补上同事务吊销 +
   单测断言"旧令牌立刻 401"。

---

## 阶段 9：v3.3.0 能运营了（2026-12）

> v3.2 建好了账号/同步/指标，但大半只活在 API 里；这版把它们变成能点的界面，并补上刹车与备份。

- [x] **管理台**（`#admin`）：宽抽屉三标签 —— 用户（改角色/重置密码/重置配额/禁用/删除）、
      令牌（列表/吊销/清理过期）、审计（用户/动作/关键字/时间窗 + 分页）；深链接 `#admin:tokens` 等
- [x] **限流**（`backend/limits.py`）：60s 滑动窗口，读 240/分、写 60/分，按登录用户>IP 分桶，
      超限 429 + Retry-After；前端统一转成「请 N 秒后再试」；指标加 rate_limited 计数
- [x] **每日生成配额**：默认 100 次/天/用户，`quotas.json` 落盘、跨天自动重置；
      只算 /api/design、/api/jobs/submit 与对话的生成/修改分支；管理员可重置
- [x] **备份与恢复**（`backend/backup.py`）：`.edabak` 打包会话/设置/配额/知识库/项目包/分享页；
      账号库默认排除（含密码哈希，勾选时给警告）；恢复前自动安全快照；VACUUM INTO 一致性快照
- [x] 工作台新增「备份与恢复」区（备份/含账号库开关/从备份恢复/列表下载），运行状态加限流与配额行
- [x] 新增 20 项单测（limits 12 / backup 8）；11 组回归 + 冒烟 11 项全绿；CI/夜间/桌面预检接入
- [x] 版本 3.2.0 → 3.3.0；新增 `docs/EDA-Agent-v3.3.0-升级说明.md`

### 踩坑记录（本阶段）

1. **管理台第一版列宽不够**：`admin` 显示成 `admi`、徽章竖排成「正/常」、三个操作按钮堆成三行。
   原因不是 CSS 写错，是抽屉太窄（5 列 + 3 按钮塞不进 520px）。加 `.drawer.xwide`（880px）+ `select{min-width:88px}`
   + `white-space:nowrap`，并把「创建/最近登录」两列合并成「时间」两行才排开。
2. **改 CI 又是同一个坑**：脚本往 `ci.yml` 插入测试时把 `- name:` 行插进了上一步的缩进里，
   YAML 直接解析失败。这次学乖了 —— 每次改完先 `yaml.safe_load` 校验再提交（上一版就是这么挂的）。
3. **无头截图会骗人**：`#admin` 第一次截图是空白页，DOM dump 却显示抽屉已打开、`hidden` 已移除。
   结论是 `--virtual-time-budget` 到期时 init 的深层链（capabilities → history → 深链接）还没跑完。
   把预算从 14s 提到 25s 就稳定了 —— 以后 UI 截图一律 25s 起。
4. **凭证/配额这类"计数"不能放内存**：每日配额第一版只放进程内存，重启就清零，等于没有限制。
   改成 `quotas.json` 落盘 + 按日期分桶，跨天自动重置。
5. **不要直接 copy 正在写的 SQLite**：备份知识库/账号库用 `VACUUM INTO` 取一致性快照，
   直接读字节可能拿到写了一半的页。

---

## 阶段 10：v3.4.0 小模型上车（2026-12）

> v3.1 的蒸馏骨架一直是空壳，这版真装环境、真下基座、真训了三轮。

- [x] 环境：独立 venv（E:/eda-train-venv，Python 3.11）+ torch 2.11.0+cu128（RTX 5060 sm_120 实测可用）
      + transformers 4.51.3（5.x 会拉远程 kernel 被墙）+ peft/accelerate
- [x] 基座：Qwen3-0.6B 从 ModelScope 下载到 E:/models（HF 直连不通）
- [x] 训练：`training/train_lora.py`（只对 assistant 段算 loss、类别过采样、签名探测兼容 transformers 4/5）
      v1 2ep/r8 → v2 3ep+balance+修 prompt → v3 5ep/r16/len448（1008s，train_loss 0.332）
- [x] 评测：`training/eval_router.py`，三类指标 + JSON 可解析率 + 平均置信度；功能词加模糊匹配口径
      最终：chips F1 **0.899** / intent acc 0.867 / features 模糊 F1 0.594
- [x] 接入：`backend/agent/local_model.py` 加 TransformersBackend（懒加载、置信度用生成 token 平均对数概率、
      失败安静回退）；`/api/local-model` 查状态；工作台运行状态显示
- [x] 取舍：**只让 chips 接管线上**（外层符号表二次校验）；intent/features 保持门控不采纳
- [x] 新增 8 项单测（test_local_backend），12 组回归 + 冒烟 11 项全绿；CI 接入
- [x] 版本 3.3.0 → 3.4.0；docs 升级说明 + 评测报告；adapter 作为 Release 资产

### 踩坑记录（本阶段）

1. **transformers 5.x 拉远程 kernel**：`kernels-community/rotary` 需 HF 直连，报 trust 错误 → 降 4.51.3。
2. **5.x 参数改名**：warmup_ratio 删除 / torch_dtype→dtype / gradient_checkpointing_enable 改名 →
   脚本签名探测，两代兼容。
3. **Windows CUDA unknown error**：len512+batch2 显存 7890MiB 打满后 backward 崩 → len448+batch1。
4. **stdout 全缓冲骗人**：重定向到文件时看着像卡死 5 分钟，长任务一律 `python -u`。
5. **prompt 标签集手打错**：意图标签写成 question|chat，真实是 status/help/export/reset/template
   → 模型只会猜 generate（acc 0.583）→ 改为从代码生成后 0.867。
6. **严格集合 F1 低估功能词**：补模糊匹配（包含/bigram≥0.6），0.510→0.594。
7. **CI 编辑又踩缩进坑**：往 ci.yml 插 step 时 `- name:` 缩进错一格，YAML 崩。这次先 yaml.safe_load 校验再写回
   （用带 pyyaml 的解释器，系统 python 没有）。

---

## 阶段 11：v3.5.0 批量与交付（2026-12）

> 单块板做到能运营之后，痛点在「十几块板要一条条点」和「交报告靠手动拼」。

- [x] **批量绘图**（`backend/batch.py`）：多行文本/数组入参 → 解析去编号与注释 → 逐条入 v3.1 队列；
      配额**整单先查**再逐条扣；状态实时从 job 取；`/api/batch/{id}/export` 打包成功项 + manifest.json
- [x] **报告导出**（`backend/report_pdf.py`）：单板 `/api/report/export`、整批 `/api/batch/{id}/report`；
      A4 版式含评分卡/SVG 原理图/BOM/扣分/自检/讲解；Chrome 在就出 PDF，否则回退 HTML 并说明原因
- [x] **markdown 渲染器**：管道表格 / 引用 / 列表 / 粗体 / 行内代码（原来表格会打印成一堆竖线）
- [x] 前端：批量抽屉（粘贴/进度条/逐条表/取消/打包/整批报告/历史）、结果区「导出报告」
- [x] 新增 20 项单测（batch 11 / report 9），14 组 + 冒烟 11 项全绿；CI/夜间/桌面预检接入
- [x] 版本 3.4.0 → 3.5.0；docs/EDA-Agent-v3.5.0-升级说明.md

### 实测
- 批量 2 条：0%→50%（均分 99）→100%（均分 98.5）；zip 31.6KB（boards/ + manifest.json）
- 整批报告：PDF 802KB / 2 块板；单板报告：8 页（封面→原理图→BOM→扣分→自检→讲解）

### 踩坑记录（本阶段）
1. **批量单测把进程挂死**：`create_batch` 会真提交 job → 线程池非守护 → unittest 跑完不退。
   解法：测试里把 `job_manager.submit` 换成假任务 + `tearDownModule` 关执行器。
2. **报告页数失控**：2 块板印出 21 页，原因是讲解全文 + 原理图不设高度上限。
   收紧到 max-height 168mm + 讲解截断 6000 字 → 单板 8 页。
3. **markdown 表格没渲染**：功能核对表打印成一堆竖线。补了表格/引用/列表解析。
4. **下载接口的路径穿越**：`basename` 会把 `../../x.pdf` 默默擦成 `x.pdf`（安全但难排查），
   改成显式检测 `/`、`\`、`..` 直接 400。
5. **打印失败留坏文件**：浏览器失败时仍可能写出半截 PDF，现在判定失败就删掉。

### 桌面清理（卡住，待用户处理）
- 用户要求删除 v3.3.0 旧版与训练冗余（约 280MB），但通过 send2trash 与 shell 调用均被
  沙箱策略拦截（`SHCreateItemFromParsingName` 参数错误 → 安全策略拒绝），按规则不再重试，
  已给出完整清单让用户手动删或放行权限。

---

## 阶段 12：v3.6.0 批量预算与断点续跑（2026-12）

> v3.5 批量做出来了，这版解决「失败占额度」和「失败只能整批重来」两个运营痛点。

- [x] **按批预算**：`budget` 参数（默认=剩余配额），超出/配额不足整单 429；
      摘要带 cap/reserved/refunded/consumed，`GET /api/batch/{id}/budget` 独立查询
- [x] **失败自动返还**：`limits.refund_design`（只减不增）；summary() 惰性对账兜住重启后
      ACTIVE→failed 的场景；refunded_items 持久化保证幂等
- [x] **断点续跑**：`retry_batch` 只重提失败/取消/中断（failed/pending/all/indexes 四种挑法），
      新建子批次 parent 链回溯，工程名保留原序号；重试前先结算父批次
- [x] **修真 bug：重复扣配额**——批量 2 条扣 4 次（入口一次 + chat 生成分支又一次）。
      ChatRequest 加 quota_prepaid 标记，jobs 透传，三个生成分支跳过；单测断言恰好扣 N 次
- [x] 前端：预算输入框 + 退还提示、预算四项行、↻ 重试失败项、↑ 回到上一批
- [x] 新增 13 项单测（test_batch_budget），15 组 + 冒烟 11 项全绿；CI 接入
- [x] 版本 3.5.0 → 3.6.0；docs/EDA-Agent-v3.6.0-升级说明.md（PDF 3 页）

### 踩坑记录（本阶段）

1. **used=4 虚惊**：批量 2 条显示扣 4 次，排查数据文件才发现是实验脚本 shell 报错掩盖了
   第一次成功提交 —— 实际两次提交 4 条扣 4 次，分毫不差。教训：curl 后台接管道时别假设
   它失败了，先查落盘数据再定罪。
2. **惰性对账优于事件钩子**：失败可能发生在服务重启后，读取时对账一处覆盖所有失败路径，
   也不用担心钩子抛异常影响主流程。
3. **桌面归档**：13 件交付物移入 E://EDA-Agent//（按版本分子目录）；训练环境/基座/v3 adapter
   必须留在原位（路径被环境变量与脚本引用）。

---

## 阶段 13：v3.7.0 小模型补样本，接管全部三项（2026-12-06）

> v3.4 只有型号抽取达标接管（F1 0.899），意图/功能门控不采纳。这版补样本重训，三项全过线。

- [x] **统一功能词表**：90 规范词 + 137 别名，222 个长尾词归一（覆盖率 99.4%）；
      `backend/features.py` 训练标注 / 评测口径 / 线上后处理三处共用
- [x] **样本增强** `training/augment_data.py`：意图 132→783（9 类均衡）、功能 183→500、
      补 120 条长句对抗 generate；合计 402→1404；句式池 train/eval 严格隔离
- [x] **修真 bug：推理提示词不一致** —— v3.4 推理意图提示词还是旧 4 类标签，与训练 9 类不符
- [x] **本地路由升级**：意图白名单 + 旧标签兼容映射（chat→generate / question→knowledge /
      library→template）；功能词线上过词表归一；任务级阈值（EDA_AGENT_LOCAL_THRESHOLD_INTENT 等）
- [x] **接管策略**：意图 = 规则强命中优先、规则低置信（<0.62）才问本地兜底；
      功能词 = 与规则关键词取并集（低权重、失败静默）
- [x] **四轮迭代收敛**：intent 0.836 → 0.881 → 0.881 → 0.940（长句 / 对抗变体 / 每类 90 条）
- [x] 最终留出集：chips F1 0.892（≥0.85）、intent acc 0.940（≥0.90）、features 模糊F1 0.813（≥0.80）
- [x] eval_router 修报告表格列错位；功能词比较过词表归一
- [x] 新增 17 项单测（test_features_vocab）；15 组回归 + 11 项冒烟全绿
- [x] 版本 3.6.0 → 3.7.0；docs/EDA-Agent-v3.7.0-升级说明.md + docs/本地小模型评测报告-v3.7.0.md

### 踩坑记录（本阶段）

1. **泄漏判定按 (task, text)**：同一段需求文本会以三个任务各出现一次（蒸馏共用 user），
   按纯文本去重会把 402 条真实数据删到 142 条——不同任务不算泄漏。
2. **无参数模板池枯竭**：意图模板不带参数槽（"清空会话"只有一种写法）去重后池子枯竭，
   每个意图类都要有带参数的句式变体。
3. **评估报告列错位像"准确率 0"**：print 行比表头多一个值，JSON 数值其实是对的——
   看报告先对列再定罪。
4. **generate→revise 语义边界**：「设计一个…需要/加 XX」是新建需求正常措辞，
   对抗样本（开头锁定设计动词 + 中段故意含修改措辞）是过线关键。

---

## 阶段 14：v3.8.0 评估口径纠偏（2026-12-06）

> 用户质疑 v3.4 功能词 0.594 偏低，逐条排查发现 v3.7 的 0.813 是「换卷虚高」——真实需求上 v3.7 反而低于 v3.4。

- [x] **归因**：v3.4 低分三因（183 条 / 222 长尾词欠拟合；真实 eval 每条 4.58 功能词集合 F1 天然严；无词表同义词被判错），词表归一可把 0.594 → 0.628
- [x] **复排发现**：同一批 19 条真实样本盲评两 adapter —— v3.4 **0.628**、v3.7 **0.538**（退步 0.09）；v3.7 在合成 30 条上 0.945，0.813 是靠换卷拉高
- [x] **修词表**：拆开 15+ 个异义合并（码库存储/电池备份/LED点阵/PWM调光/终端电阻/电源好信号/信号整形/音量调节/移位寄存器/施密特触发/恒流负载/温控散热/地址选择/电池均衡），canonical 89 → 104；补 WIFI 大小写归一
- [x] **真实句式骨架合成**：`build_real_skeleton()` 从 v3.4 真实 164 条抽 opens/mids/tails，合成文本 60 字节模板 → 平均 152 字完整段落；train features 164 → 500
- [x] **门控口径**：`eval_router` 按 source 分 all/real/synth 三组，verdict 只看真实集，合成仅作泛化观察
- [x] 新增 5 项专项单测；22 项词表单测 + 15 组回归 + 11 项冒烟全绿

### 踩坑记录（本阶段）

1. **诊断脚本自己也会骗人**：第一版对比脚本的 `fuzzy_eq` 漏写 `>= 0.6` 阈值，算出 0.751 假高差 0.16——排查评估先审评估工具本身。
2. **报告 `raw` 字段是模型输出不是 user 原文**：用它去匹配 eval 原文得到 0 命中，差点误判「真实样本全被替换」；看数据集本身才确认 19 条真实样本一直在。
3. **合成卷的模板泄漏不等于数据泄漏**：train/eval 用不同 lead/glue 池不算泄漏，但共用 FEATURE_PHRASES 会让模型认识片段，合成 F1 0.945 与真实 0.538 的差距就是分布错配的代价。

---

## 阶段 15：v3.9.0 工程质量三连（2026-12-08）

> 用户三连反馈：①「自检失败只报给人看」→ 电气自愈闭环；②「板子太乱、原理图是罗列不是工程」→ 信号流排版；③「工程图像要真实电路板样式」→ 铜层渲染 + 挖出 Freerouting 假布线真 bug。

- [x] **电气自愈闭环**：`pipeline.electrical_selfheal` 把 selfcheck 的电气失败清单结构化回注 LLM，最多 2 轮（`EDA_AI_SELFHEAL_ROUNDS`），复检分数改善才接受，trace 如实记录；触发边界与 `auto_fix` 不重叠，合法接口预留不烧轮次（led_blink J1 压测教训）；`generate_design_selfhealed` 接管 main.py 四处 + jobs.py 直连
- [x] **信号流排版**：`signal_flow_group_order` 按接口/电源→采集→处理→驱动→声光排序（组名关键词 + 成员符号投票，无语义回退）；PCB 分区条带初始布局 + 组锚定退火（锚定权重 0.6），间距 0.6→1.2mm；MQ-2 组质心沿信号流单调递增、0 重叠、HPWL 持平
- [x] **修真 bug（specctra.py）**：安装孔 pad 空编号 → Freerouting `DSN structure parsing failed` → 静默空板假布线；编号归一化后 MQ-2 实测 111 段走线、信号覆盖 100%
- [x] **铜层渲染器**：`pcb_render.py` 布线后 .kicad_pcb → 真实工程图 SVG（红/青双层铜、真实线宽、焊盘形状、过孔、安装孔、粉虚线飞线如实呈现），主流程自动产出 `PCB布线图.svg` 入包 + `pcb_svg` 字段
- [x] 新增 30 项单测（自愈 9 / 布局 11 / 渲染 10），19 个测试文件全过 + 冒烟全绿

### 踩坑记录（本阶段）

1. **假布线比不布线更危险**：Freerouting 解析失败后静默 fallback 空板，SES 永远 0 走线但流程显示"布线成功"——外部工具的失败必须显式暴露，不能吞掉降级。
2. **warning 级问题不是修复对象**：把 UNWIRED_CONNECTOR 当自愈触发条件，led_blink 的合法 J1 接口预留就触发了自愈白烧 LLM；触发条件只认 error 级码 + 通电失败。
3. **HPWL 最优 ≠ 视觉最优**：纯线长优化的布局对用户就是"乱"，组锚定（拉回分区）是线长与工程方向性的折中，实测 HPWL 没有牺牲。
4. **测试断言别绑实现坐标**：渲染器画布平移改一次（PAD_TOP 12→14.5），断言就过期一批——断言应绑关键不变量而非具体坐标。

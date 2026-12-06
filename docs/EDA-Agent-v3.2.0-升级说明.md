# EDA Agent v3.2.0 升级说明

> 版本：3.2.0（2026-12）｜主线：**从「能交付」到「能上线」**
>
> v3.1.0 把工程化补齐了（异步任务、CI、仿真、校准、工作台）。
> v3.2.0 补的是「多个人真的用起来」时才会暴露的三件事：**谁在用（鉴权）、设计怎么共享（同步服务端）、出问题怎么查（指标与审计）**。

---

## 一、为什么做这一版

v3.1.0 的「多用户」只是按请求头 `X-EDA-User` 分账 —— 谁都能改这个头，本质是「一台公用机器上各用各的」，**不是安全边界**。三处具体的窟窿：

| 场景 | v3.1 的行为 | 风险 |
|---|---|---|
| 同一台机器多人用 | 改个头就能看别人的会话 | 设计数据串门 |
| 团队共享设计 | 只能用「云盘目录」或自建端点，而端点得自己写 | 想共享却没服务端 |
| 线上变慢 / 报错 | 只能翻控制台日志，没有量化指标 | 「到底慢在哪」全靠猜 |

v3.2.0 把这三件事分别落地为：账号体系、自带同步服务端、指标 + 审计。

---

## 二、功能清单

### 1. 账号与鉴权（`backend/auth.py`）

三张表：`users` / `tokens` / `audit`。

- **密码**：PBKDF2-HMAC-SHA256，迭代 26 万次（OWASP 2024 对 PBKDF2-SHA256 的建议量级），每账号独立 16 字节盐。单次校验约 80~120ms —— 登录体验无感，离线爆破成本抬高。
- **令牌**：`eda_` + `secrets.token_urlsafe(32)`，**库里只存 sha256 摘要**，支持标签、过期（默认 30 天）、吊销、最近使用时间。数据库泄露也拿不到可用令牌。
- **角色**：`admin / editor / viewer` 三级。
  - `viewer`：只读（看设计、看报告、看模板），不能生成、不能写。
  - `editor`：正常使用（生成、修改、导出、同步、分享）。
  - `admin`：账号管理、改系统设置、开关鉴权、看审计。
- **失败节流**：同一用户名 60 秒内失败 5 次即暂时拒绝（内存计数），挡住最简单的暴力猜密码。
- **改密即失效**：改密码 / 禁用账号会**吊销该用户全部令牌**，不存在「改了密码旧会话还能用」。
- **首次运行引导**：`/api/auth/bootstrap` 只在「零用户」时可用；密码可留空 → 随机生成并写入 `~/.eda-agent/admin_password.txt`（仅显示这一次）。

开关：**默认 `EDA_AGENT_AUTH=0`（关闭）**，行为与 v3.1 完全一致，老客户端与 CI 零改动；设为 `1` 强制鉴权。运行期可在工作台里切换（`POST /api/auth/enable`）。

接口：

```
GET    /api/auth/status              公开：是否开启 / 是否已登录 / 是否需要初始化
POST   /api/auth/bootstrap           首次创建管理员（仅零用户时）
POST   /api/auth/login               登录换令牌（带失败节流）
POST   /api/auth/logout              吊销当前令牌
GET    /api/auth/me                  当前用户
POST   /api/auth/enable              开关鉴权（开启后仅 admin 可改）
GET    /api/auth/users               admin：用户列表
POST   /api/auth/users               admin：新建用户
POST   /api/auth/users/{u}/role      admin：改角色
POST   /api/auth/users/{u}/disabled  admin：禁用 / 启用
POST   /api/auth/users/{u}/password  本人改密 / admin 重置
DELETE /api/auth/users/{u}           admin：删用户
GET    /api/auth/tokens              我的令牌列表
DELETE /api/auth/tokens/{id}         吊销我的某个令牌
```

### 2. 写操作统一守卫

鉴权开启后，**所有 POST/PUT/PATCH/DELETE** 默认要求 `editor` 及以上，账号管理 / 系统设置 / KiCad 配置 / 同步设置要求 `admin`；只有 `/api/auth/{login,bootstrap,logout,enable,status}` 白名单放行。只读接口（health / templates / capabilities / 历史列表等）保持开放，前端才能在登录前把界面渲染出来。

### 3. 自带同步服务端（`backend/sync_server.py`）

v3.1 的 `workspace` 早就能推包，缺的是「往哪推」。本版给了一个 190 行的最小实现：

```
GET    /health                 健康检查（不需要令牌）
GET    /eda/index.json         列出所有项目包 [{id,title,bytes,updated_at,owner}]
GET    /eda/{id}.edaproj       下载
PUT    /eda/{id}.edaproj       上传 / 覆盖
DELETE /eda/{id}.edaproj       删除
```

- **鉴权**：`Authorization: Bearer $EDA_SYNC_TOKEN`。**没配令牌时只允许本机回环访问**，不会因为忘配环境变量就把设计暴露到公网。
- **容量**：单包上限 `EDA_SYNC_MAX_MB`（默认 32MB），超了 413；只接受 zip 魔数（`PK\x03\x04`），不当通用文件仓储。
- **安全**：文件名白名单 `[A-Za-z0-9_-]{1,40}`，杜绝 `../../` 路径穿越；落盘用「临时文件 + `os.replace`」原子写，进程被杀不会留半个包。

两种跑法：

```bash
# 1) 直接跑（本机或内网服务器）
EDA_SYNC_TOKEN=your-token python -m backend.sync_server --port 9000 --dir ./sync-data

# 2) docker compose（与主服务一起）
EDA_SYNC_TOKEN=your-token docker compose -f docker/docker-compose.yml up sync
```

前端「工作台 → 同步方式 → HTTP 端点」填 `http://<host>:9000/eda` 与同一令牌即可；点「↑ 推送全部 / ↓ 拉取」就是真的走网络。

### 4. 指标（`backend/metrics.py`）

进程内采集，两种输出：

- `/api/metrics` → JSON（前端「工作台 → 运行状态」直接渲染）
- `/api/metrics?format=prometheus` → Prometheus 文本（能直接接 agent / Grafana）

采集内容：

| 类别 | 指标 |
|---|---|
| HTTP | 请求数、状态码分布、按路由的 avg/p50/p95/p99/max（动态路径归一成 `{id}`，避免基数爆炸） |
| 任务队列 | 排队 / 运行 / 成功 / 失败 / 取消 |
| 大模型 | 调用次数、失败次数、平均耗时、最近 10 条错误 |
| 评分 | 打分次数、均分、0~100 十档分布、A 级（≥90）占比 |
| 鉴权 | 401 次数、403 拦截次数 |

实现取舍（写在代码注释里）：延迟用**固定桶**（10ms~10s）而不是保存每个样本 —— 内存恒定，适合单机长跑；全部用锁保护，因为任务队列是多线程跑的。

> 口径提醒：指标是**进程内**的。`uvicorn --workers > 1` 时每个进程各算一份，要么单 worker，要么换 `prometheus_client` 多进程模式。

### 5. 审计

`audit` 表记录：登录 / 登录失败 / 登录被节流 / 引导建号 / 改密 / 改角色 / 禁用 / 删用户 / 令牌吊销 / 鉴权开关 / 项目导出 / 分享创建 / 同步 / 删会话。

`GET /api/audit?limit=100&username=&action=`（admin）可查。写入失败**绝不打断主流程** —— 审计是旁路，不是业务依赖。

### 6. 前端

- 全屏登录遮罩：登录 / 首次建号两种形态；随机密码只在建号那一次显示，并提供「我已保存，进入」。
- 令牌存 `localStorage`，请求自动带 `Authorization`；任何 401 自动清令牌 + 弹登录框。
- 工作台「账号」区：当前用户与角色、登录 / 切换账号 / 退出 / 改密 / 开关鉴权（admin）。
- 工作台「运行状态」区：运行时长、请求数、`/api/chat` p95、队列状态、大模型调用、评分均值与 A 级占比、鉴权状态、最近一条错误。
- 换账号时清空内存里的会话 / 设计 / 上一版对比，避免把上一个人的上下文带进来。

---

## 三、测试与验收

```
tests/test_auth.py         15 项  引导 / 登录 / 错密 / 未登录 401 / 只读开放 / 角色 403 /
                                 改密吊销 / 禁用 / 不能禁自己 / 审计 / 令牌列表与吊销 /
                                 登录态 owner 隔离 / 关闭鉴权匿名可用
tests/test_sync_server.py   8 项  健康检查 / 令牌 401 / 非 zip 415 / 路径穿越 400 /
                                 PUT-GET-index-DELETE 往返 / 无令牌仅回环 /
                                 workspace→服务端 push→pull 端到端 / 端点挂了报错不崩
tests/test_metrics.py       8 项  计数与延迟分位 / 评分十档 / LLM 打点 / Prometheus 文本 /
                                 路由归一化 / 端点 JSON / 端点文本 / 评分被采集
其余 6 组（scoring / jobs / spice / knowledge_db / local_model / workspace）全量回归通过
tests/ci_smoke.py          11 项  端到端冒烟，仍全绿
```

实测记录（本机）：

- 鉴权链路：无令牌写 → **401**；admin 令牌写 → **200**；viewer 写 → **403 需要 editor 角色**；viewer 读 → **200**。
- 审计：`user_create(bob) / login(bob) / login_failed(admin)` 全部落表，IP 记录为 `127.0.0.1`。
- 同步：起真 uvicorn，`workspace.sync_push` → 服务端落盘 → 删本地会话 → `sync_pull` 拉回，元件数一致；端点不可达时 `ok=false` 且带 errors，不抛异常。
- 指标：页面加载后 `/api/metrics` 显示 `http_requests=12`、`/api/chat` 尚无人使用（正确显示「暂无」）、评分 `2 次 · 均 100`（来自会话恢复时的重新评分）。

---

## 四、升级注意事项

1. **默认不改变现有行为**：不设 `EDA_AGENT_AUTH=1` 就是 v3.1 的单机模式；设了才拦未登录请求。
2. **数据目录新增**：`~/.eda-agent/auth.db`（账号/令牌/审计）。删掉它 = 清空所有账号，不影响设计与会话。
3. **首次使用顺序**：启动 → 打开界面 → 点「创建管理员」（或 `POST /api/auth/bootstrap`）→ 再去工作台开「鉴权」。**先开鉴权再建号会 400**（没有账号可登录，等于把自己锁在外面）。
4. **公网部署必须上 HTTPS**：令牌是 Bearer 明文传输，本机回环没问题，公网裸 HTTP 等于把令牌交给中间人。
5. **多 worker 限制**：指标与审计的计数是进程内的；任务队列本来就要求单 worker（或换 Redis 后端）。要扩到多进程，先做这两件事。

---

## 五、还没做的（下一版候选）

| 项 | 原因 |
|---|---|
| 分布式任务队列（Redis / Celery） | 单机场景收益低，且需要额外中间件 |
| 令牌自动续期 / OAuth / SSO | 课程项目用不到；当前 30 天令牌足够 |
| 小模型实测上线（Qwen3-0.6B LoRA） | 数据与脚本已就绪（447 条样本），差 GPU 训练时间与验收 |
| SI/PI 与时序约束 | 属于真实 EDA 的物理仿真范畴，当前只做到规则自检 + ngspice 工作点 |
| 前端账号管理完整页 | 目前账号管理只有 API + 少量按钮，多用户批量管理还需一个表格页 |

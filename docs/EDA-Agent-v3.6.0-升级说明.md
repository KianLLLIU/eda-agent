# EDA Agent v3.6.0 升级说明 —— 批量预算与断点续跑

> 日期：2026-12-06 ｜ 版本：3.5.0 → 3.6.0 ｜ 主线：批量绘制的**成本可控**与**失败可续**

v3.5 把批量绘图做出来了，但有两个运营层面的问题没解决：

1. **失败也占额度**：一条任务超时 / LLM 报错 / 被取消，配额照样被扣 —— 用户"因为系统失败而被扣次数"，是最容易被投诉的行为。
2. **失败只能整批重来**：10 条里失败 3 条，重跑整批 = 重新扣 10 次配额 + 前 7 条白跑。

这一版把这两个问题一起解决。

---

## 一、按批预算（budget）

提交批量时可指定**本批最多跑几条**：

```bash
curl -X POST /api/batch/submit -H "Content-Type: application/json" \
  -d '{"text":"板A\n板B","budget":1}'
# → 429 {"detail":"超出批次预算：本批 2 条，预算上限 1 条"}
```

- `budget` 缺省 = 按剩余配额跑满；指定后 `allowed = min(条数, budget, 剩余配额)`
- 配额不足**或**超出预算，整单拒绝（429），不产生半批结果
- 批次摘要带 `budget`：`cap`（上限）/ `reserved`（预扣）/ `refunded`（已退还）/ `consumed`（净消耗）
- 新接口 `GET /api/batch/{id}/budget` 单独查预算账本
- 前端提交框有"本批预算"输入框，进度区实时显示预算四项

## 二、失败自动返还配额

失败 / 取消的条目**自动退配额**，机制是**惰性对账**：

- 每次读批量摘要（`summary()`）时顺手核对：把 `failed / cancelled` 且未退过的条目一次性返还
- 幂等：已退的 `job_id` 持久化在 `budget.refunded_items`，重启后不重复退
- 返还走 `limits.refund_design(owner, n)`——只减不增，最低到 0；配额上限关闭（0）时是 no-op

为什么在读取时对账而不是失败瞬间退：失败可能发生在服务重启后（进程重启把 ACTIVE 标成 failed），读取时对账能兜住所有情况，且不用在多个失败路径上到处挂钩子。

## 三、断点续跑（retry）

```bash
curl -X POST /api/batch/{id}/retry -H "Content-Type: application/json" \
  -d '{"which":"failed"}'     # failed（默认）/ pending / all / indexes:[1,3]
# → 新建子批次，parent 指回原批次
```

- **只重提失败项**：复用原需求、原难度风格、**原工程名序号**（`batch_03` 重跑还叫 `batch_03`，方便对照）
- 子批次记录 `parent` 与 `origin_items`，前端有「↑ 回到上一批」跳转，链路可追溯
- 预算规则与普通批次相同：先结算父批次（失败项退回），再为新批次预扣
- `which=pending` 覆盖"进程重启后 ACTIVE 被标 failed"的中断场景；`indexes` 支持精确挑条目
- 前端失败 > 0 时出现「↻ 重试失败项」按钮

## 四、顺手修的真 bug：异步/批量重复扣配额

实测发现批量 2 条会扣 4 次配额：**入口扣一次（提交/批量），chat 生成分支又扣一次**。

修复：`ChatRequest` 增加 `quota_prepaid` 内部标记——

- `/api/jobs/submit` 与 `batch.create_batch` 的 payload 标 `quota_prepaid=True`
- `handle_chat` 三个生成分支（revise / 转生成 / generate）判断预扣过就跳过
- `jobs._run_design` 把标记透传进 `ChatRequest`
- 新增单测 `test_quota_charged_exactly_once`：3 条批量必须恰好扣 3 次

同步接口 `/api/design` 与对话直发不受影响（仍走入口扣费）。

---

## 测试

新增 `tests/test_batch_budget.py` **13 项**：预算不足 429 / 预算上限拒绝 / 等于预算放行 /
精确扣费 / 失败返还 / 返还幂等 / 重试只挑失败 / 重试保留工程名 / pending 覆盖中断 /
indexes 精确挑选 / 父子链路 / 配额恰好扣一次。

全量 **15 组单测 + 11 项冒烟全绿**；CI / nightly / 桌面预检接入。

## 实测（本机 8123 端口）

| 场景 | 结果 |
|---|---|
| 2 条 budget=1 | 429「超出批次预算：本批 2 条，预算上限 1 条」，配额未动 |
| 提交 1 条 | used=1，生成完成仍 used=1（不重复扣） |
| 批次完成 | budget `{cap:2, reserved:1, refunded:0, consumed:1}`，均分 99 |
| 批量抽屉 | 预算行 / 重试按钮 / 上一批跳转 / 历史进度（1/1、1/2、2/2）全部正常 |

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `EDA_AGENT_DAILY_DESIGN_QUOTA` | 100 | 每日生成配额；失败自动返还 |

## 兼容性

- 批量记录格式新增 `budget` / `parent` / `origin_items` 字段，旧记录缺失时按默认值处理（cap=MAX_ITEMS）
- `/api/batch/submit` 新增可选 `budget` 字段，老客户端不带该字段行为不变

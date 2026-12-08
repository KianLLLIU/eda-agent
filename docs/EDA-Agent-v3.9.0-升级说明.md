# EDA Agent v3.9.0 升级说明

> 主题：**工程质量三连** —— 自检失败的自动修复闭环、按真实工程方向组织原理图与 PCB 布局、真实布线渲染（含一个让 Freerouting 从未真正布过线的深层 bug 修复）。

---

## 一、电气自愈闭环（`backend/agent/pipeline.py`）

### 背景

v3.8 及之前的链路是「一次生成 → 自检 → 评分」：`selfcheck.py` 发现 IC 没接电源（`IC_NO_POWER`）、网表引用损坏（`PIN_UNKNOWN_REF`）、通电模拟失败等**电气级**问题时，只写进报告给人看。LLM 自纠只覆盖 JSON 结构校验层（`DesignError`），电气问题无人管。

### 实现

- 新增 `electrical_selfheal(design, requirement, ...)`：生成后跑轻量自检（`check_netlist` + `simulate_power_on`），失败时把问题清单**结构化**（问题码 + 元件 + 消息）拼进修复提示词回注 LLM，拿回新设计后**复检**。
- **分数改善才接受**：复检扣分更低才替换，否则如实保留原样并在 `selfheal_trace` 里记录未接受原因——绝不假装修复。
- 轮数由 `EDA_AI_SELFHEAL_ROUNDS` 控制（默认 2，0 = 关闭）；模板/降级模式不自愈。
- **触发边界与规则修正不重叠**：`PIN_IN_TWO_NETS` / `NO_GROUND` 等仍走 `selfcheck.auto_fix` 规则修正；`UNWIRED_COMPONENT` / `UNWIRED_CONNECTOR` / `SINGLE_PIN_NET` 只在自愈已被触发时搭车修复，不单独触发——合法的接口预留（如 MQ-2 的 J1 外接端子，warning 级）不会白烧 LLM 轮次。这是 led_blink 模板压测出来的教训。
- 接入点：新增 `generate_design_selfhealed` 包装入口，`main.py` 四个 API 调用点 + `jobs.py` 批量直连路径全部切换；响应新增 `selfheal_trace` 字段。

## 二、按真实工程方向排版（`backend/kicad_gen/placement.py`）

### 背景

用户的板子「太乱」：布局引擎只优化连线最短（HPWL），没有工程方向性；原理图模块纯按跨组连接强度排序，不是信号流。

### 信号流语义排序

- 新增 `signal_flow_group_order()`：模块按「**接口/电源 → 传感采集 → 信号处理 → 驱动 → 声光指示**」排列。
- 识别逻辑两级：组名关键词优先（接口/电源/采集/比较/放大/驱动/报警/指示…），组名无语义时按成员符号投票兜底（Conn/排针→接口，MQ-/DHT/光敏→传感，三极管/MOS→驱动，LED/蜂鸣器→声光指示）。
- 全部无语义时**退回原亲和度排序**，行为不变。

### PCB 分区式布局

- 初始布局从「一行多列」改为**信号流条带**：从左到右按模块分区，条带间留 5mm 布线通道，条带内网格排列并垂直居中。
- 退火代价函数新增**组锚定项**：每个模块的质心被拉向自己的分区初始位置（权重 0.6），HPWL 优化不再能把整组拉乱。
- 封装分离间距 0.6→**1.2mm**，分离循环 80→150 轮。
- MQ-2 实测：组质心 x 沿信号流单调递增（接口 0.6 → 气敏 7.9 → 比较 48.5 → 声光 98.6），**overlaps=0**，HPWL 与旧版持平（332）——分区没有牺牲布线质量。

## 三、真实布线渲染 + 真 bug 修复

### 真 bug：Freerouting 从未真正布过线

排查发现布线链路一直是断的：安装孔等 pad 的编号导出 DSN 时产生**空引脚号**（`(pin P_3800x3800 0 0)`），DSN 规范要求 pin number 是整数，Freerouting 报 `DSN structure parsing failed` 后**静默 fallback 到空板**——SES 输出永远是 0 走线，之前的「自动布线」实际是把没布线的板子原样写回。

修复（`specctra.py`）：非数字 pad 编号按 pad 序号归一化。修复后 MQ-2 实测 **111 段走线、信号网络覆盖 100%**（GND/VCC 电源网按主流程策略走整地层，不参与信号布线）。

### 铜层走线渲染器（`backend/kicad_gen/pcb_render.py`）

- 从布线后的 `.kicad_pcb` 解析铜走线（`segment`）、过孔（`via`）、焊盘（`pad`）、板框，渲染成真实工程图样式 SVG：
  - 双层铜：顶层红线 / 底层青线，线宽用文件里的真实值（电源粗、信号细）；
  - 焊盘按真实形状（矩形/圆形/椭圆），安装孔白心样式；
  - 未布网络画粉虚线飞线，**如实呈现、绝不假装连通**；
  - 标题栏 + 统计行（走线段数/过孔/信号覆盖率/总长）+ 图例。
- 接入主流程：`assemble_result` 在布线自检后渲染 `PCB布线图.svg` 入工程包，API 返回 `pcb_svg` 字段供前端展示。

## 四、验证

| 项 | 结果 |
|---|---|
| 新增单测 | `test_selfheal.py` 9 项、`test_layout_flow.py` 11 项、`test_pcb_render.py` 10 项（含 90° 旋转焊盘世界坐标校验、空板兜底） |
| 全量回归 | 19 个测试文件全过 |
| 冒烟 | `ci_smoke.py` 11 项全绿 |
| 端到端 | MQ-2：生成 → freerouting 布线（111 段）→ 铜层渲染，信号覆盖 100% |

## 五、配置项

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `EDA_AI_SELFHEAL_ROUNDS` | `2` | 电气自愈最大轮数，0 关闭 |

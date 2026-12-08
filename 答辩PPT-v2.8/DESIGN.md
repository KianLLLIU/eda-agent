# DESIGN.md · EDA Agent v2.8 答辩

## 一、全局视觉约定

### 画布与安全区
- 画布 1280×720；padding 上下 60 / 左右 60；内容区 1160×600（y 60–660）
- 页脚顶边 y=670，字号 14，左「EDA Agent · 山东大学」右页码
- 内容页统一 A3 顶条模式：主色顶条 + 三段区

### 配色方案（学术蓝，全篇锁定）
- 主色 `#1E4FA8`（顶条/编号/焦点）、深色 `#0E3F8C`（标题/深块）
- 辅色 `#3D7BD9`、浅色 `#E8EFF8` / `#F0F5FC`、背景 `#FFFFFF` / `#F7F9FC`
- 强调色 `#D9534F`（警示，单页≤1处）、数据黄 `#FFC107`（核心数字）
- 正文 `#1A2230`、副 `#4A5568`、辅助 `#8B97A8`、线框 `#D6DCE5`

### 字体系统
- 中文：Microsoft YaHei；西文：Times New Roman（仅封面英文长标题）
- 封面主标 60 / 章节大字 120 / 页面主标 34 / 卡内标题 26 / 正文 22 / 表格 19 / 注释 14

### 视觉母题
- 主标题下 1px 贯通细线（仅主标题一处）
- 页脚左下固定「EDA Agent · 山东大学未来技术学院」+ 右页码
- 章节编号用主色方块白字

### 配图清单
本 deck 全部使用 SVG 内联矢量图（架构图、流程图、数据流图）+ 真实数据表格，L1 视觉类型统一为「流程/架构 SVG」。不使用摄影/插画。

## 二、逐页设计

### 01 封面
- type: cover / role: hero / rhythm: peak / layout: 居中论文式标题
- visual: 主色顶条 + 电路走线 SVG 底纹（低透明）
- density: 字数约 45 / 图 1 张 / 留白约 40%
- anti_pattern: 禁红金、禁烟花、禁人物照
- description: 中文主标「EDA Agent」+ 英文长标题 + 副标「自然语言驱动的 AI 电路设计智能体」+ 汇报人 Kian + 日期 2026-12-01 + 版本 v2.8.0

### 02 目录
- type: catalog / role: supporting / rhythm: valley / layout: 左深色栏 + 右编号列表
- visual: 左侧 5 章节导航大字
- density: 字数约 90 / 图 0 / 留白约 25%
- anti_pattern: 禁圆球编号、禁英文比中文抢眼
- description: 5 章节：01 背景与目标、02 架构与技术路线、03 核心算法、04 实验验证、05 创新与交付

### 03 研究背景与问题
- type: content / role: supporting / rhythm: valley / layout: 三栏并列 + 底部结论条
- visual: 三张淡描边卡（门槛高/流程长/验证难）+ 主色结论条
- density: 字数约 260 / 图 0 / 留白约 18%
- anti_pattern: 禁大留白、禁等宽卡片无连接
- description: 讲电路设计三重门槛——需记专业术语与器件参数、从选型到布线验证流程长、手工检查易漏短路与悬空；结论：需要 Agent 把自然语言直接变成可验证工程

### 04 解决方案与技术路线
- type: content / role: hero / rhythm: peak / layout: 流程链 + 底部数据锚点
- visual: SVG 流程链「自然语言→NLU→JSON→KiCad→布线→自检→报告」
- density: 字数约 210 / 图 1 张 / 留白约 20%
- anti_pattern: 禁把流程拆成散卡、禁无箭头连接
- description: 一句话需求经 NLU 理解、LLM 生成设计 JSON、自研 KiCad 生成器出三件套、Freerouting 布线、自检闭环、报告层出四份文档；三级降级保证任何环境跑通；底部锚点「4 周 / 25 提交 / 13 版本」

### 05 系统总体架构
- type: content / role: supporting / rhythm: valley / layout: 分层金字塔 + 右注
- visual: SVG 五层架构图（理解层/生成层/布线层/保障层/报告层）
- density: 字数约 240 / 图 1 张 / 留白约 15%
- anti_pattern: 禁架构图无标注、禁层内空卡
- description: 逐层说明——理解层 NLU+口语+知识库+LLM 四通道；生成层模拟退火布局+KiCad 生成器；布线层 DSN/SES 桥；保障层四层自检；报告层四份文档；Python+FastAPI+原生前端

### 06 核心算法一：自然语言理解
- type: content / role: supporting / rhythm: valley / layout: 双栏对照 + 底部结论
- visual: 左卡「加权意图分类」右卡「实体与模板匹配」+ 中间箭头
- density: 字数约 280 / 图 0 / 留白约 15%
- anti_pattern: 禁纯文字堆砌、禁卡片无数据锚点
- description: 10 类意图、关键词+1 正则+2 类别权重、置信度 0.52–0.98；短词词边界保护、SequenceMatcher 模糊匹配；实体正则抽阻值/容值/电压/频率/位号；23 模板信号词加权打分；知识问答三条件隔离

### 07 核心算法二：口语推断与跨轮理解
- type: content / role: hero / rhythm: peak / layout: 左大数字 + 右流程
- visual: KPI「12 场景」+ SVG 口语→专业需求转换流程
- density: 字数约 250 / 图 1 张 / 留白约 20%
- anti_pattern: 禁把核心数字塞进卡角落、禁等宽卡片横排
- description: 12 条生活场景规则把「起夜怕黑」翻译成人体感应夜灯（PIR+LED+5V）；需求档案 7 槽位完整度评分（功能30+器件30+电压20+参数20）；隐含意图五级判断；新场景自动开新会话

### 08 核心算法三：智能布局与自动布线
- type: content / role: supporting / rhythm: valley / layout: 双栏对照 + 结论条
- visual: 左「模拟退火布局」右「Freerouting 布线链」SVG
- density: 字数约 290 / 图 1 张 / 留白约 15%
- anti_pattern: 禁只有算法名无代价函数、禁布线链无单位说明
- description: 亲和度图电源网络降权 0.25；HPWL+12×重叠+0.35×组偏离+8×越界，2200 次迭代 seed=42；DSN 1unit=1µm、SES 1unit=0.1µm；旋转烘焙进 pin 坐标；无网络焊盘独立网络防短路；焦土策略：失败保留飞线板

### 09 核心算法四：自检与通电模拟
- type: content / role: supporting / rhythm: valley / layout: 四步流程 + KPI 三联
- visual: SVG 四层检查流程 + 「100 分 / 0 错误 / 19/19 可达」KPI
- density: 字数约 270 / 图 1 张 / 留白约 15%
- anti_pattern: 禁只摆数字不给判断、禁把通电模拟说成 SPICE
- description: 网表电气检查→通电模拟→KiCad ERC/DRC→自动修正；BFS 最大连通分量判信号链，避开连接器未接线误判；评分 100−错误×15−警告×3−通电失败×20；明确标注静态推理非 SPICE 瞬态仿真

### 10 知识库与讲解生成
- type: content / role: supporting / rhythm: valley / layout: 双栏对照 + 底部结论
- visual: 左卡「32 条知识蒸馏」右卡「六步画图法」
- density: 字数约 280 / 图 0 / 留白约 15%
- anti_pattern: 禁模糊匹配误讲、禁空话模板
- description: 知识条目 9 字段结构、别名精确命中+10/标题+8/二元组模糊+6；知识问答与绘图严格隔离不污染档案；讲解生成器 6 节结构，器件类别→知识 id 硬编码精确映射杜绝 CD4017 误讲成 MOS 管

### 11 实验验证：复杂板压测
- type: content / role: hero / rhythm: peak / layout: 数据表格 + KPI
- visual: 对比表格（T1/T2）+ 四个 KPI 数字
- density: 字数约 240 / 图 0 / 留白约 18%
- anti_pattern: 禁只报喜不报忧、禁无数据来源
- description: T1 CD4017 流水灯 19 元件/18 网络，28.9s，自检 100 分，通电 19/19，ERC/DRC 0 错误，布线 187 段——通过；T2 环境监测节点 21 元件，LLM 自纠 1 轮，自检 23 分、12/21 可达——如实报告 7 悬空元件与 6 单引脚网络；结论：系统能理解复杂需求，自检机制可信

### 12 版本演进与工程化交付
- type: content / role: supporting / rhythm: valley / layout: 横向时间轴 + 底部数据
- visual: SVG 时间轴 6 个里程碑 + GitHub/CI 数据流
- density: 字数约 250 / 图 1 张 / 留白约 15%
- anti_pattern: 禁时间轴节点无日期、禁交付状态模糊
- description: 11-06 最小闭环 → 11-10 v2.0 → 11-13 v2.1 → 11-20 v2.3/v2.4 → 11-24 v2.5/v2.6 → 12-01 v2.7/v2.8；25 提交 13 tag；GitHub main + CI success + Release v2.8.0 双资产（113.6MB/22.7MB）

### 13 创新点与局限
- type: content / role: supporting / rhythm: valley / layout: 2×2 矩阵 + 底部警示条
- visual: 四象限创新矩阵 + 底部局限条
- density: 字数约 290 / 图 0 / 留白约 15%
- anti_pattern: 禁对称罗列八项、禁用「真正意义上」等 AI 味
- description: 创新：口语需求推断、静态通电模拟、知识蒸馏问答、讲解自动生成；局限：非 SPICE、Freerouting 布通率约 75%、IPC 需手动开启、便携版需本机 Java、自动修正范围有限

### 14 致谢
- type: ending / role: hero / rhythm: peak / layout: 居中大字
- visual: 主色顶条 + 电路线稿底纹
- density: 字数约 40 / 图 1 张 / 留白约 45%
- anti_pattern: 禁烟花、禁金装饰、禁印章
- description: 「谢谢」+ 仓库地址 + 欢迎提问

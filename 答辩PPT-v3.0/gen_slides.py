# -*- coding: utf-8 -*-
"""生成 v3.0 答辩 PPT 的 14 页 slide DSL（学术蓝设计系统，沿用 v2.8）。"""
import os

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "slides")
os.makedirs(OUT, exist_ok=True)

# 设计系统常量
PRIMARY = "#1E4FA8"
DEEP = "#0E3F8C"
ACCENT = "#3D7BD9"
LIGHT = "#E8EFF8"
BG = "#F7F9FC"
TEXT = "#1A2230"
SUB = "#4A5568"
FAINT = "#8B97A8"
LINE = "#D6DCE5"
WARN = "#D9534F"
GOLD = "#FFC107"

HEAD = """<Slide style={{ width: 1280, height: 720, padding: '42px 60px 56px 60px', background: '#FFFFFF', position: 'relative' }}>
  <Box style={{ position: 'absolute', top: 0, left: 0, width: 1280, height: 8, background: '%s' }} />
  <Text style={{ fontSize: 33, color: '%s', fontWeight: 'bold' }}>%s</Text>
  <Box style={{ width: 1160, height: 1, background: '%s', marginTop: 10 }} />
  <Text style={{ fontSize: 17, color: '%s', marginTop: 12 }}>%s</Text>
""" % (PRIMARY, DEEP, "%s", LINE, SUB, "%s")

FOOT = """  <Box style={{ position: 'absolute', bottom: 16, left: 60, width: 1160, flexDirection: 'row', justifyContent: 'space-between' }}>
    <Text style={{ fontSize: 13, color: '%s' }}>EDA Agent · 山东大学未来技术学院 · v3.0.0</Text>
    <Text style={{ fontSize: 13, color: '%s' }}>%s / 14</Text>
  </Box>
</Slide>
""" % (FAINT, FAINT, "%s")

pages = {}

# 01 封面
pages[1] = """<Slide style={{ width: 1280, height: 720, padding: 0, background: '#FFFFFF', position: 'relative' }}>
  <Box style={{ position: 'absolute', top: 0, left: 0, width: 1280, height: 14, background: '#1E4FA8' }} />
  <Box style={{ position: 'absolute', top: 14, right: 0, width: 320, height: 706, background: '#F7F9FC' }} />
  <svg width={300} height={430} viewBox='0 0 300 430' style={{ position: 'absolute', top: 175, right: 35, opacity: 0.55 }}>
    <path d='M40 40 L40 120 L120 120 L120 210 L200 210 L200 300 L260 300' fill='none' stroke='#3D7BD9' strokeWidth='3' />
    <path d='M260 40 L260 90 L180 90 L180 170 L100 170 L100 260 L40 260' fill='none' stroke='#D6DCE5' strokeWidth='3' />
    <path d='M40 330 L120 330 L120 390 L260 390' fill='none' stroke='#1E4FA8' strokeWidth='3' />
    <circle cx='40' cy='40' r='7' fill='#1E4FA8' /><circle cx='120' cy='120' r='7' fill='#1E4FA8' />
    <circle cx='200' cy='210' r='7' fill='#1E4FA8' /><circle cx='260' cy='300' r='7' fill='#1E4FA8' />
    <circle cx='120' cy='330' r='6' fill='#FFC107' /><circle cx='260' cy='390' r='6' fill='#FFC107' />
  </svg>
  <Box style={{ position: 'absolute', top: 145, left: 80, width: 850, flexDirection: 'column' }}>
    <Text style={{ fontSize: 18, color: '#3D7BD9', fontWeight: 'bold', letterSpacing: 4 }}>AI AGENT · CIRCUIT DESIGN · QUALITY SCORING</Text>
    <Text style={{ fontSize: 66, color: '#0E3F8C', fontWeight: 'bold', marginTop: 22, lineHeight: 1.15 }}>EDA Agent</Text>
    <Text style={{ fontSize: 30, color: '#1E4FA8', fontWeight: 'bold', marginTop: 10 }}>自然语言驱动的 AI 电路设计智能体</Text>
    <Text style={{ fontSize: 19, color: '#4A5568', marginTop: 28, lineHeight: 1.6 }}>
      说一句人话，换一块电路板。<br />从需求理解到 KiCad 工程、通电验证与三维质量评分的完整闭环。
    </Text>
    <Box style={{ width: 620, height: 1, background: '#D6DCE5', marginTop: 32 }} />
    <Text style={{ fontSize: 18, color: '#4A5568', marginTop: 24 }}>汇报人：Kian　｜　山东大学未来技术学院 · 智能感知工程</Text>
    <Text style={{ fontSize: 16, color: '#8B97A8', marginTop: 10 }}>2026-12-05　·　v3.0.0　·　github.com/KianLLLIU/eda-agent</Text>
  </Box>
</Slide>
"""

# 02 目录
pages[2] = HEAD % ("目录", "从能生成到能打分") + """
  <Box style={{ flexDirection: 'row', gap: 24, marginTop: 30 }}>
    <Box style={{ width: 250, height: 480, background: '#0E3F8C', borderRadius: 8, padding: 30, flexDirection: 'column', justifyContent: 'center' }}>
      <Text style={{ fontSize: 46, color: '#FFFFFF', fontWeight: 'bold', lineHeight: 1.3 }}>五个<br />章节</Text>
      <Box style={{ width: 80, height: 3, background: '#FFC107', marginTop: 22 }} />
      <Text style={{ fontSize: 16, color: '#C9D9F0', marginTop: 22, lineHeight: 1.7 }}>问题 → 方案 → 技术<br />→ 证据 → 结论</Text>
    </Box>
    <Box style={{ flex: 1, flexDirection: 'column', gap: 10 }}>
      {[
        { n: '01', t: '背景与目标', d: '电路设计门槛与本轮任务' },
        { n: '02', t: '系统架构与技术', d: '五层架构与生成链路' },
        { n: '03', t: '核心算法演进', d: '型号保真 · 容错净化 · 通道容错' },
        { n: '04', t: '实验验证', d: '三轮 132 块压测与真实工程 10 块' },
        { n: '05', t: '评分系统与交付', d: '三维评价 · GitHub · 桌面交付' },
      ].map((it, i) => (
        <Box key={i} style={{ flex: 1, flexDirection: 'row', alignItems: 'center', gap: 22, background: i === 4 ? '#E8EFF8' : '#F7F9FC', border: '1px solid #D6DCE5', borderRadius: 6, padding: '14px 22px' }}>
          <Text style={{ fontSize: 30, color: '#1E4FA8', fontWeight: 'bold', width: 56 }}>{it.n}</Text>
          <Box style={{ flexDirection: 'column' }}>
            <Text style={{ fontSize: 23, color: '#0E3F8C', fontWeight: 'bold' }}>{it.t}</Text>
            <Text style={{ fontSize: 15, color: '#4A5568', marginTop: 3 }}>{it.d}</Text>
          </Box>
        </Box>
      ))}
    </Box>
  </Box>
""" + (FOOT % "02")

# 03 背景与问题
pages[3] = HEAD % ("研究背景与任务目标", "电路设计的三重门槛，以及本轮要回答的两个问题") + """
  <Box style={{ flexDirection: 'row', gap: 18, marginTop: 26 }}>
    {[
      { t: '门槛一：专业术语', d: '器件型号、引脚编号、电气参数需长期积累；自然语言需求难以直接转成网表。', c: '#1E4FA8' },
      { t: '门槛二：流程漫长', d: '选型 → 原理图 → 布线 → 自检 → 验证，链路长且工具繁杂。', c: '#3D7BD9' },
      { t: '门槛三：验证困难', d: '短路、悬空、电源误接靠人工检查易漏；复杂板更依赖专业经验。', c: '#5A8BDD' },
    ].map((it, i) => (
      <Box key={i} style={{ flex: 1, height: 250, background: '#F7F9FC', border: '1px solid #D6DCE5', borderRadius: 8, padding: 22 }}>
        <Box style={{ width: 44, height: 44, background: it.c, borderRadius: 6, justifyContent: 'center', alignItems: 'center' }}>
          <Text style={{ fontSize: 22, color: '#FFFFFF', fontWeight: 'bold' }}>{i + 1}</Text>
        </Box>
        <Text style={{ fontSize: 22, color: '#0E3F8C', fontWeight: 'bold', marginTop: 18 }}>{it.t}</Text>
        <Text style={{ fontSize: 16, color: '#4A5568', marginTop: 10, lineHeight: 1.6 }}>{it.d}</Text>
      </Box>
    ))}
  </Box>
  <Box style={{ marginTop: 24, height: 176, background: '#E8EFF8', borderRadius: 8, padding: '20px 26px' }}>
    <Text style={{ fontSize: 21, color: '#0E3F8C', fontWeight: 'bold' }}>本轮任务的两个问题</Text>
    <Text style={{ fontSize: 18, color: '#1A2230', marginTop: 12, lineHeight: 1.7 }}>
      ① 系统在<strong>真实高难度工程场景</strong>下正确率如何？暴露什么漏洞？　② 能否把「设计得好不好」变成<strong>可解释的量化分数</strong>？
    </Text>
    <Text style={{ fontSize: 17, color: '#4A5568', marginTop: 12 }}>答案：10 块真实工程板压测 + 三维评分系统（v3.0.0）。</Text>
  </Box>
""" + (FOOT % "03")

# 04 解决方案与技术路线
pages[4] = HEAD % ("解决方案与技术路线", "一句话 → 设计 JSON → KiCad 工程 → 自检 → 评分") + """
  <svg width={1140} height={150} viewBox='0 0 1140 150' style={{ marginTop: 24 }}>
    <rect x='10' y='45' width='130' height='60' rx='8' fill='#E8EFF8' stroke='#1E4FA8' strokeWidth='2' />
    <text x='75' y='83' textAnchor='middle' fontSize='18' fill='#0E3F8C' fontWeight='bold'>自然语言</text>
    <path d='M145 75 L185 75' stroke='#1E4FA8' strokeWidth='2' markerEnd='url(#a)' />
    <rect x='190' y='45' width='130' height='60' rx='8' fill='#E8EFF8' stroke='#1E4FA8' strokeWidth='2' />
    <text x='255' y='83' textAnchor='middle' fontSize='18' fill='#0E3F8C' fontWeight='bold'>NLU 理解</text>
    <path d='M325 75 L365 75' stroke='#1E4FA8' strokeWidth='2' />
    <rect x='370' y='45' width='130' height='60' rx='8' fill='#E8EFF8' stroke='#1E4FA8' strokeWidth='2' />
    <text x='435' y='83' textAnchor='middle' fontSize='18' fill='#0E3F8C' fontWeight='bold'>设计 JSON</text>
    <path d='M505 75 L545 75' stroke='#1E4FA8' strokeWidth='2' />
    <rect x='550' y='45' width='130' height='60' rx='8' fill='#E8EFF8' stroke='#1E4FA8' strokeWidth='2' />
    <text x='615' y='83' textAnchor='middle' fontSize='18' fill='#0E3F8C' fontWeight='bold'>KiCad 三件套</text>
    <path d='M685 75 L725 75' stroke='#1E4FA8' strokeWidth='2' />
    <rect x='730' y='45' width='130' height='60' rx='8' fill='#E8EFF8' stroke='#1E4FA8' strokeWidth='2' />
    <text x='795' y='83' textAnchor='middle' fontSize='18' fill='#0E3F8C' fontWeight='bold'>布线 + 自检</text>
    <path d='M865 75 L905 75' stroke='#1E4FA8' strokeWidth='2' />
    <rect x='910' y='45' width='210' height='60' rx='8' fill='#1E4FA8' stroke='#0E3F8C' strokeWidth='2' />
    <text x='1015' y='83' textAnchor='middle' fontSize='18' fill='#FFFFFF' fontWeight='bold'>三维质量评分</text>
    <text x='75' y='135' textAnchor='middle' fontSize='13' fill='#8B97A8'>需求</text>
    <text x='435' y='135' textAnchor='middle' fontSize='13' fill='#8B97A8'>自研格式 · 型号保真闸门</text>
    <text x='795' y='135' textAnchor='middle' fontSize='13' fill='#8B97A8'>ERC/DRC · 通电模拟</text>
    <text x='1015' y='135' textAnchor='middle' fontSize='13' fill='#8B97A8'>35 + 35 + 30 分</text>
  </svg>
  <Box style={{ flexDirection: 'row', gap: 18, marginTop: 6 }}>
    {[
      { k: '132', u: '块累计压测', c: '#1E4FA8' },
      { k: '17', u: '个 Git tag', c: '#3D7BD9' },
      { k: '105/105', u: '终版芯片命中', c: '#0E3F8C' },
      { k: '100%', u: '真实工程板达标', c: '#D9534F' },
    ].map((it, i) => (
      <Box key={i} style={{ flex: 1, height: 118, background: '#F7F9FC', border: '1px solid #D6DCE5', borderRadius: 8, justifyContent: 'center', alignItems: 'center' }}>
        <Text style={{ fontSize: 36, color: it.c, fontWeight: 'bold' }}>{it.k}</Text>
        <Text style={{ fontSize: 15, color: '#4A5568', marginTop: 6 }}>{it.u}</Text>
      </Box>
    ))}
  </Box>
  <Text style={{ fontSize: 16, color: '#4A5568', marginTop: 14 }}>三级降级保证任何环境都能出图：LLM → 容错净化 → 离线模板，绝不因单点失败整板报废。</Text>
""" + (FOOT % "04")

# 05 系统架构
pages[5] = HEAD % ("系统总体架构", "五层架构：理解 → 生成 → 布线 → 保障 → 报告 + 评价") + """
  <Box style={{ flexDirection: 'row', gap: 20, marginTop: 24 }}>
    <Box style={{ width: 770, flexDirection: 'column', gap: 9 }}>
      {[
        { n: '1', t: '理解层', d: 'NLU 意图/实体 · 口语场景推理 · 跨轮需求档案 · 知识库 · LLM 四通道', c: '#1E4FA8' },
        { n: '2', t: '生成层', d: '设计 JSON 自纠 · 型号保真闸门 · 容错净化 · 模拟退火布局', c: '#2E5FB5' },
        { n: '3', t: '布线层', d: 'Specctra DSN 导出 → Freerouting → SES 合并回 PCB（真实铜箔走线）', c: '#3D7BD9' },
        { n: '4', t: '保障层', d: '网表电气自检 · 静态通电模拟 · KiCad ERC/DRC · 自动修正', c: '#5A8BDD' },
        { n: '5', t: '报告与评价层', d: '工作汇报 · 原理讲解 · 设计质量评分（三维）· 扣分明细', c: '#7BA3E5' },
      ].map((it, i) => (
        <Box key={i} style={{ flex: 1, flexDirection: 'row', alignItems: 'center', gap: 16, background: i === 4 ? '#E8EFF8' : '#F7F9FC', border: '1px solid #D6DCE5', borderRadius: 6, padding: '9px 16px' }}>
          <Box style={{ width: 36, height: 36, background: it.c, borderRadius: 5, justifyContent: 'center', alignItems: 'center' }}>
            <Text style={{ fontSize: 18, color: '#FFFFFF', fontWeight: 'bold' }}>{it.n}</Text>
          </Box>
          <Box style={{ flexDirection: 'column' }}>
            <Text style={{ fontSize: 19, color: '#0E3F8C', fontWeight: 'bold' }}>{it.t}</Text>
            <Text style={{ fontSize: 14, color: '#4A5568', marginTop: 2 }}>{it.d}</Text>
          </Box>
        </Box>
      ))}
    </Box>
    <Box style={{ flex: 1, flexDirection: 'column', gap: 12 }}>
      <Box style={{ flex: 1, background: '#0E3F8C', borderRadius: 8, padding: 20, flexDirection: 'column', justifyContent: 'center' }}>
        <Text style={{ fontSize: 19, color: '#B9D0F0', fontWeight: 'bold' }}>技术栈</Text>
        <Text style={{ fontSize: 17, color: '#FFFFFF', marginTop: 10, lineHeight: 1.8 }}>Python + FastAPI<br />原生前端 + WebView<br />KiCad 10 CLI<br />Freerouting<br />WorkBuddy Hy4</Text>
      </Box>
      <Box style={{ flex: 1, background: '#F7F9FC', border: '1px solid #D6DCE5', borderRadius: 8, padding: 20 }}>
        <Text style={{ fontSize: 18, color: '#0E3F8C', fontWeight: 'bold' }}>设计哲学</Text>
        <Text style={{ fontSize: 16, color: '#4A5568', marginTop: 10, lineHeight: 1.7 }}>离线可跑 · 如实报告<br />可解释可学习 · 质量可量化</Text>
      </Box>
    </Box>
  </Box>
""" + (FOOT % "05")

# 06 核心算法一：型号保真
pages[6] = HEAD % ("核心算法一：型号保真与容错净化", "用户点名的芯片必须保住——这是三轮压测最大的教训") + """
  <Box style={{ flexDirection: 'row', gap: 20, marginTop: 24 }}>
    <Box style={{ flex: 1, height: 300, background: '#F7F9FC', border: '1px solid #D6DCE5', borderRadius: 8, padding: 22 }}>
      <Text style={{ fontSize: 22, color: '#0E3F8C', fontWeight: 'bold' }}>问题：模型爱换芯片</Text>
      <Text style={{ fontSize: 17, color: '#4A5568', marginTop: 14, lineHeight: 1.7 }}>
        第一轮 62 块压测中，模型常把用户点名的 STM32F103、LM358、DW01 换成"相近型号"，芯片命中率仅 50.9%。
      </Text>
      <Box style={{ marginTop: 18, background: '#FFFFFF', border: '1px solid #D6DCE5', borderRadius: 6, padding: '12px 16px' }}>
        <Text style={{ fontSize: 15, color: '#D9534F', fontWeight: 'bold' }}>点名：STM32F103C8T6 + LM358</Text>
        <Text style={{ fontSize: 15, color: '#4A5568', marginTop: 6 }}>输出：ATmega328P + OP07　✗</Text>
      </Box>
      <Text style={{ fontSize: 17, color: '#1E4FA8', fontWeight: 'bold', marginTop: 18 }}>修复后：98.2% → 终版 100%</Text>
    </Box>
    <Box style={{ flex: 1, height: 300, background: '#E8EFF8', borderRadius: 8, padding: 22 }}>
      <Text style={{ fontSize: 22, color: '#0E3F8C', fontWeight: 'bold' }}>方案：三重保障</Text>
      <Box style={{ flexDirection: 'column', gap: 12, marginTop: 14 }}>
        {[
          '① named_chips() 从需求抽点名型号（词边界 + 噪声过滤）',
          '② Prompt 注入「必须逐个保留，禁止替换」硬约束',
          '③ _assert_named_chips() 校验闸门，缺失触发定向自纠',
          '④ 自纠失败 → sanitize_design() 容错净化，不再整板降级',
        ].map((t, i) => (
          <Box key={i} style={{ background: '#FFFFFF', borderRadius: 6, padding: '10px 14px' }}>
            <Text style={{ fontSize: 16, color: '#1A2230', lineHeight: 1.5 }}>{t}</Text>
          </Box>
        ))}
      </Box>
    </Box>
  </Box>
  <Box style={{ marginTop: 20, height: 96, background: '#0E3F8C', borderRadius: 8, padding: '18px 26px', flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' }}>
    <Text style={{ fontSize: 19, color: '#FFFFFF' }}>符号库：47 → 100 → <strong>113</strong> 个符号，覆盖三轮压测全部点名型号</Text>
    <Text style={{ fontSize: 34, color: '#FFC107', fontWeight: 'bold' }}>113</Text>
  </Box>
""" + (FOOT % "06")

# 07 核心算法二：通道容错
pages[7] = HEAD % ("核心算法二：通道容错与通电判据", "真实工程大板的两个工程化修复") + """
  <Box style={{ flexDirection: 'row', gap: 18, marginTop: 24 }}>
    <Box style={{ flex: 1, height: 340, background: '#F7F9FC', border: '1px solid #D6DCE5', borderRadius: 8, padding: 22 }}>
      <Text style={{ fontSize: 21, color: '#0E3F8C', fontWeight: 'bold' }}>① SSE 断流抢救 + 重试</Text>
      <Text style={{ fontSize: 16, color: '#4A5568', marginTop: 12, lineHeight: 1.7 }}>
        14 芯片级联大板在 WorkBuddy 通道偶发 400s 断流，一次网络错误就整板降级模板、点名芯片全丢。
      </Text>
      <Box style={{ marginTop: 14, background: '#FFFFFF', borderRadius: 6, padding: '12px 14px' }}>
        <Text style={{ fontSize: 15, color: '#1A2230', lineHeight: 1.75 }}>
          · 超时 180s → 280s<br />
          · 断流时已收片段能构成完整 JSON 直接复用<br />
          · 网络错误整轮重试 1 次<br />
          · 客户端 runner 超时 400s → 900s
        </Text>
      </Box>
      <Text style={{ fontSize: 18, color: '#1E4FA8', fontWeight: 'bold', marginTop: 16 }}>W03/W04/W08 三块超时板全部恢复</Text>
    </Box>
    <Box style={{ flex: 1, height: 340, background: '#F7F9FC', border: '1px solid #D6DCE5', borderRadius: 8, padding: 22 }}>
      <Text style={{ fontSize: 21, color: '#0E3F8C', fontWeight: 'bold' }}>② 通电判据工程化</Text>
      <Text style={{ fontSize: 16, color: '#4A5568', marginTop: 12, lineHeight: 1.7 }}>
        92 元件大板上，220VAC 输入端子、未贴片晶振座被当"孤儿"误判 NG——它们本就是合法外部预留。
      </Text>
      <Box style={{ marginTop: 14, background: '#FFFFFF', borderRadius: 6, padding: '12px 14px' }}>
        <Text style={{ fontSize: 15, color: '#1A2230', lineHeight: 1.75 }}>
          · 有源 IC（有电源脚）孤立 → 严格拦截<br />
          · 连接器/晶振/无源件孤立 → 判通过<br />
          · 单封装内部几何冲突 → 降级 warning
        </Text>
      </Box>
      <Text style={{ fontSize: 18, color: '#1E4FA8', fontWeight: 'bold', marginTop: 16 }}>连线正确率维持 100%，无误判</Text>
    </Box>
  </Box>
  <Text style={{ fontSize: 16, color: '#4A5568', marginTop: 18 }}>修复哲学：不把"检查失败"当"设计失败"，也不把"没检查"当"检查通过"。</Text>
""" + (FOOT % "07")

# 08 实验验证：三轮压测
pages[8] = HEAD % ("实验验证：三轮 132 块高难度压测", "每次都如实记录失败、定位根因、修完再测") + """
  <Box style={{ flexDirection: 'row', gap: 16, marginTop: 24 }}>
    {[
      { r: '第一轮', n: '62 块', d: '合成高难度功能板', chip: '50.9% → 98.2%', feat: '40.0% → 77.8%', c: '#1E4FA8' },
      { r: '第二轮', n: '60 块', d: '10 个全新领域', chip: '89.6% → 98.1%', feat: '93.4% → 98.6%', c: '#3D7BD9' },
      { r: '第三轮', n: '10 块', d: '真实立项级系统板', chip: '100%（105/105）', feat: '99.3% → 100%', c: '#0E3F8C' },
    ].map((it, i) => (
      <Box key={i} style={{ flex: 1, height: 300, background: i === 2 ? '#E8EFF8' : '#F7F9FC', border: '1px solid #D6DCE5', borderRadius: 8, padding: 20 }}>
        <Text style={{ fontSize: 17, color: it.c, fontWeight: 'bold' }}>{it.r}</Text>
        <Text style={{ fontSize: 34, color: '#0E3F8C', fontWeight: 'bold', marginTop: 8 }}>{it.n}</Text>
        <Text style={{ fontSize: 15, color: '#4A5568', marginTop: 4 }}>{it.d}</Text>
        <Box style={{ width: '100%', height: 1, background: '#D6DCE5', marginTop: 16 }} />
        <Text style={{ fontSize: 15, color: '#4A5568', marginTop: 14 }}>芯片命中</Text>
        <Text style={{ fontSize: 19, color: it.c, fontWeight: 'bold', marginTop: 3 }}>{it.chip}</Text>
        <Text style={{ fontSize: 15, color: '#4A5568', marginTop: 12 }}>功能实现</Text>
        <Text style={{ fontSize: 19, color: it.c, fontWeight: 'bold', marginTop: 3 }}>{it.feat}</Text>
      </Box>
    ))}
  </Box>
  <Box style={{ marginTop: 20, height: 150, background: '#FFFFFF', border: '1px solid #D6DCE5', borderRadius: 8, padding: '18px 24px' }}>
    <Text style={{ fontSize: 20, color: '#0E3F8C', fontWeight: 'bold' }}>第三轮终版：10/10 全达标</Text>
    <Box style={{ flexDirection: 'row', gap: 30, marginTop: 14 }}>
      {[
        { k: '100%', d: '有效完成率' }, { k: '105/105', d: '芯片命中' },
        { k: '100%', d: '连线正确' }, { k: '10/10', d: '三项全达标' },
        { k: '299s', d: '平均耗时' },
      ].map((it, i) => (
        <Box key={i} style={{ flexDirection: 'column' }}>
          <Text style={{ fontSize: 26, color: i === 4 ? '#4A5568' : '#1E4FA8', fontWeight: 'bold' }}>{it.k}</Text>
          <Text style={{ fontSize: 14, color: '#8B97A8', marginTop: 3 }}>{it.d}</Text>
        </Box>
      ))}
    </Box>
  </Box>
""" + (FOOT % "08")

# 09 真实工程场景
pages[9] = HEAD % ("真实工程场景：10 块立项级系统板", "不再是教学演示板，而是可立项的产品板需求") + """
  <Box style={{ flexDirection: 'column', gap: 8, marginTop: 20 }}>
    {[
      ['W01', '4-20mA 温度变送器', '环路供电 · AD620 仪表放大 · REF3030 基准 · 24V 降压链'],
      ['W02', '24V 双路电机驱动', 'BTS7960 H 桥 · 光耦隔离 · 继电器预充 · 储能电容'],
      ['W03', '三相导轨电能表', '三路电流采集 · DS3231+TPS63020 掉电记录 · RS485'],
      ['W04', '多协议 IoT 网关', '以太网 + LoRa + CAN 三下行 · FRAM 断点续传'],
      ['W05', '4 串 BMS 保护板', 'BQ76920 均衡 · DW01 二次保护 · 充电管理'],
      ['W06', '双极性源表 SMU', '±9V 双电源 · IV 变换环路 · 磁珠单点接地'],
      ['W07', '汽车 LIN 车门模块', 'TJA1020 · 低功耗常电 · TVS 抛负载保护'],
      ['W08', '电吉他综合效果器', 'MSGEQ7 频谱 · LM386 监听 · AGND/DGND 隔离'],
      ['W09', '太阳能 LoRa 墒情节点', '太阳能充电 · 多传感器 · 定时器唤醒'],
      ['W10', '床旁生命体征监护', 'MAX30102 · 导联脱落比较 · 患者电气隔离'],
    ].map((it, i) => (
      <Box key={i} style={{ flexDirection: 'row', alignItems: 'center', gap: 16, height: 39, background: i % 2 === 0 ? '#F7F9FC' : '#FFFFFF', border: '1px solid #D6DCE5', borderRadius: 4, padding: '0 14px' }}>
        <Text style={{ fontSize: 15, color: '#1E4FA8', fontWeight: 'bold', width: 44 }}>{it[0]}</Text>
        <Text style={{ fontSize: 16, color: '#0E3F8C', fontWeight: 'bold', width: 240 }}>{it[1]}</Text>
        <Text style={{ fontSize: 14, color: '#4A5568', flex: 1 }}>{it[2]}</Text>
      </Box>
    ))}
  </Box>
  <Text style={{ fontSize: 15, color: '#4A5568', marginTop: 14 }}>每块 7~14 颗点名芯片、11~18 项功能期望，强调多电源域、输入防护、地隔离与可制造性。</Text>
""" + (FOOT % "09")

# 10 评分系统
pages[10] = HEAD % ("v3.0.0 核心新增：绘图评价系统", "把「设计得好不好」变成 100 分制 + 可解释扣分") + """
  <Box style={{ flexDirection: 'row', gap: 18, marginTop: 22 }}>
    {[
      { t: '元件选取正确性', s: '35', d: '点名型号保真 20 · 器件合法可制造 10 · 位号唯一性 5', c: '#1E4FA8', pct: '100%' },
      { t: '连线正确性', s: '35', d: '网表结构 12 · 通电模拟 12 · ERC/DRC 11', c: '#3D7BD9', pct: '100%' },
      { t: '功能实现程度', s: '30', d: '功能证据覆盖 24 · 电源/地回路 6', c: '#5A8BDD', pct: '100%' },
    ].map((it, i) => (
      <Box key={i} style={{ flex: 1, height: 260, background: '#F7F9FC', border: '1px solid #D6DCE5', borderRadius: 8, padding: 20 }}>
        <Text style={{ fontSize: 20, color: '#0E3F8C', fontWeight: 'bold' }}>{it.t}</Text>
        <Text style={{ fontSize: 46, color: it.c, fontWeight: 'bold', marginTop: 8 }}>{it.s}<Text style={{ fontSize: 17, color: '#8B97A8' }}> 分</Text></Text>
        <Box style={{ width: '100%', height: 6, background: '#E8EFF8', borderRadius: 3, marginTop: 10 }}>
          <Box style={{ width: it.pct, height: 6, background: it.c, borderRadius: 3 }} />
        </Box>
        <Text style={{ fontSize: 15, color: '#4A5568', marginTop: 14, lineHeight: 1.7 }}>{it.d}</Text>
      </Box>
    ))}
  </Box>
  <Box style={{ marginTop: 18, flexDirection: 'row', gap: 18 }}>
    <Box style={{ flex: 1, height: 150, background: '#0E3F8C', borderRadius: 8, padding: 20 }}>
      <Text style={{ fontSize: 19, color: '#FFFFFF', fontWeight: 'bold' }}>双模式基准</Text>
      <Text style={{ fontSize: 16, color: '#C9D9F0', marginTop: 10, lineHeight: 1.7 }}>
        默认：从需求自动抽取点名型号与功能关键词<br />对标：显式传 expect_chips / expect_features
      </Text>
    </Box>
    <Box style={{ flex: 1, height: 150, background: '#E8EFF8', borderRadius: 8, padding: 20 }}>
      <Text style={{ fontSize: 19, color: '#0E3F8C', fontWeight: 'bold' }}>等级与扣分明细</Text>
      <Text style={{ fontSize: 16, color: '#4A5568', marginTop: 10, lineHeight: 1.7 }}>
        S≥90 / A≥80 / B≥70 / C≥60 / D≥40 / E&lt;40<br />每个维度逐条列出缺失型号与未落地功能
      </Text>
    </Box>
  </Box>
""" + (FOOT % "10")

# 11 评分系统接口与验证
pages[11] = HEAD % ("评分系统实现与验证", "纯函数设计，可测试可复用，已接入 API / 前端 / 工程包") + """
  <Box style={{ flexDirection: 'row', gap: 18, marginTop: 22 }}>
    <Box style={{ flex: 1, height: 320, background: '#F7F9FC', border: '1px solid #D6DCE5', borderRadius: 8, padding: 20 }}>
      <Text style={{ fontSize: 20, color: '#0E3F8C', fontWeight: 'bold' }}>接入点</Text>
      <Box style={{ marginTop: 12, background: '#FFFFFF', border: '1px solid #D6DCE5', borderRadius: 6, padding: '12px 14px' }}>
        <Text style={{ fontSize: 15, color: '#1A2230', lineHeight: 1.8 }}>
          · POST /api/design → evaluation<br />
          · POST /api/score → 独立打分<br />
          · 工程包 设计质量评分.md<br />
          · 讲解文档末尾附评分摘要<br />
          · 前端评分卡片（可展开扣分）
        </Text>
      </Box>
      <Text style={{ fontSize: 17, color: '#1E4FA8', fontWeight: 'bold', marginTop: 14 }}>backend/reports/scoring.py</Text>
      <Text style={{ fontSize: 14, color: '#8B97A8', marginTop: 4 }}>纯函数 evaluate()，无副作用</Text>
    </Box>
    <Box style={{ flex: 1, height: 320, background: '#E8EFF8', borderRadius: 8, padding: 20 }}>
      <Text style={{ fontSize: 20, color: '#0E3F8C', fontWeight: 'bold' }}>验证结果</Text>
      <Box style={{ flexDirection: 'column', gap: 10, marginTop: 14 }}>
        {[
          '6 项单元测试全过（满分/缺型号/重复位号/自动基准/未跑 KiCad/渲染）',
          '端到端：模板板缺 3 芯片 → 56 分 D 级，逐条列扣分',
          '10 块压测回放：芯片判定与 judge 完全一致',
          'exe 打包实测：/api/score 返回 200，前端卡片在资源内',
        ].map((t, i) => (
          <Box key={i} style={{ background: '#FFFFFF', borderRadius: 6, padding: '10px 13px' }}>
            <Text style={{ fontSize: 15, color: '#1A2230', lineHeight: 1.5 }}>{t}</Text>
          </Box>
        ))}
      </Box>
    </Box>
  </Box>
  <Text style={{ fontSize: 16, color: '#4A5568', marginTop: 16 }}>关键边界：未跑 KiCad CLI 时连线最高 29.5/35 —— 不把「没检查」当成「检查通过」。</Text>
""" + (FOOT % "11")

# 12 版本演进与工程化交付
pages[12] = HEAD % ("版本演进与工程化交付", "从 v2.9 到 v3.0：4 次提交 + 17 个 tag + 桌面交付") + """
  <Box style={{ flexDirection: 'row', gap: 18, marginTop: 22 }}>
    <Box style={{ flex: 1, height: 300, background: '#F7F9FC', border: '1px solid #D6DCE5', borderRadius: 8, padding: 20 }}>
      <Text style={{ fontSize: 20, color: '#0E3F8C', fontWeight: 'bold' }}>本轮版本演进</Text>
      <Box style={{ flexDirection: 'column', gap: 9, marginTop: 14 }}>
        {[
          ['v2.9.0', '型号保真 + 功能落地', '62 块'],
          ['v2.9.1', '容错净化 + 符号库扩展', '60 块'],
          ['v2.9.2', '真实工程场景强化', '10 块'],
          ['v3.0.0', '绘图评价系统', '评分'],
        ].map((it, i) => (
          <Box key={i} style={{ flexDirection: 'row', alignItems: 'center', gap: 12, background: i === 3 ? '#E8EFF8' : '#FFFFFF', borderRadius: 6, padding: '10px 13px' }}>
            <Text style={{ fontSize: 16, color: '#1E4FA8', fontWeight: 'bold', width: 70 }}>{it[0]}</Text>
            <Text style={{ fontSize: 15, color: '#1A2230', flex: 1 }}>{it[1]}</Text>
            <Text style={{ fontSize: 14, color: '#8B97A8' }}>{it[2]}</Text>
          </Box>
        ))}
      </Box>
    </Box>
    <Box style={{ flex: 1, height: 300, background: '#E8EFF8', borderRadius: 8, padding: 18 }}>
      <Text style={{ fontSize: 20, color: '#0E3F8C', fontWeight: 'bold' }}>交付清单</Text>
      <Text style={{ fontSize: 16, color: '#1A2230', marginTop: 10, lineHeight: 1.65 }}>
        ✓ GitHub main 同步至 01f1fba<br />
        ✓ 17 个 tag 全部推送<br />
        ✓ v3.0.0 便携版 exe（22.9 MB）<br />
        ✓ 完整交付包 zip + 使用说明<br />
        ✓ 任务报告 + 答辩 PPT<br />
        ✓ 三轮压测报告 + 评分系统说明
      </Text>
    </Box>
  </Box>
  <Box style={{ marginTop: 18, height: 78, background: '#0E3F8C', borderRadius: 8, justifyContent: 'center', padding: '0 26px' }}>
    <Text style={{ fontSize: 19, color: '#FFFFFF' }}>构建验证：PyInstaller 6.22.3 · exe 实测 /api/health = 3.0.0 · /api/score = 200</Text>
  </Box>
""" + (FOOT % "12")

# 13 创新点与局限
pages[13] = HEAD % ("创新点与局限", "诚实报告能力边界，也是工程交付的一部分") + """
  <Box style={{ flexDirection: 'row', gap: 18, marginTop: 22 }}>
    <Box style={{ flex: 1, height: 350, background: '#F7F9FC', border: '1px solid #D6DCE5', borderRadius: 8, padding: 20 }}>
      <Text style={{ fontSize: 21, color: '#0E3F8C', fontWeight: 'bold' }}>四个创新点</Text>
      <Box style={{ flexDirection: 'column', gap: 10, marginTop: 14 }}>
        {[
          '① 真实工程场景驱动的迭代方法——用立项级系统板逼出真实漏洞',
          '② 通道容错工程化——SSE 断流抢救 + 重试，避免网络抖动毁板',
          '③ 工程化通电判据——区分有源 IC 与合法外部预留',
          '④ 可解释三维评分——「好不好」变成 100 分 + 逐条扣分',
        ].map((t, i) => (
          <Box key={i} style={{ background: '#FFFFFF', borderRadius: 6, padding: '10px 13px' }}>
            <Text style={{ fontSize: 15, color: '#1A2230', lineHeight: 1.5 }}>{t}</Text>
          </Box>
        ))}
      </Box>
    </Box>
    <Box style={{ flex: 1, height: 350, background: '#F7F9FC', border: '1px solid #D6DCE5', borderRadius: 8, padding: 20 }}>
      <Text style={{ fontSize: 21, color: '#D9534F', fontWeight: 'bold' }}>已知局限</Text>
      <Box style={{ flexDirection: 'column', gap: 9, marginTop: 14 }}>
        {[
          '通电模拟是静态 BFS，非 SPICE 瞬态仿真',
          'Hy4 单板 4~5 分钟，连跑尾部有抖动风险',
          '新增符号为引脚级简化模型，需人工复核',
          '本机无 Inno Setup，v3.0 仅交付便携版',
          '功能判定基于文本证据，新说法需登记 token',
        ].map((t, i) => (
          <Box key={i} style={{ background: '#FFFFFF', borderRadius: 6, padding: '9px 13px' }}>
            <Text style={{ fontSize: 14, color: '#4A5568', lineHeight: 1.5 }}>{t}</Text>
          </Box>
        ))}
      </Box>
    </Box>
  </Box>
  <Box style={{ marginTop: 16, height: 82, background: '#E8EFF8', borderRadius: 8, padding: '14px 22px' }}>
    <Text style={{ fontSize: 18, color: '#0E3F8C', fontWeight: 'bold' }}>后续方向</Text>
    <Text style={{ fontSize: 15, color: '#4A5568', marginTop: 6 }}>接入 ngspice 瞬态验证 · 双通道策略压到 3 分钟 · 评分权重场景化 · 补出 Setup 安装包</Text>
  </Box>
""" + (FOOT % "13")

# 14 致谢
pages[14] = """<Slide style={{ width: 1280, height: 720, padding: 0, background: '#0E3F8C', position: 'relative' }}>
  <Box style={{ position: 'absolute', top: 0, left: 0, width: 1280, height: 10, background: '#1E4FA8' }} />
  <svg width={420} height={420} viewBox='0 0 420 420' style={{ position: 'absolute', top: 150, right: 60, opacity: 0.22 }}>
    <path d='M40 40 L40 140 L140 140 L140 240 L240 240 L240 340 L380 340' fill='none' stroke='#FFFFFF' strokeWidth='4' />
    <path d='M380 40 L380 100 L300 100 L300 200 L200 200 L200 300 L40 300' fill='none' stroke='#B9D0F0' strokeWidth='4' />
    <circle cx='40' cy='40' r='10' fill='#FFFFFF' /><circle cx='140' cy='140' r='10' fill='#FFFFFF' />
    <circle cx='240' cy='240' r='10' fill='#FFFFFF' /><circle cx='380' cy='340' r='10' fill='#FFC107' />
  </svg>
  <Box style={{ position: 'absolute', top: 230, left: 90, width: 760, flexDirection: 'column' }}>
    <Text style={{ fontSize: 72, color: '#FFFFFF', fontWeight: 'bold' }}>谢谢</Text>
    <Box style={{ width: 100, height: 4, background: '#FFC107', marginTop: 24 }} />
    <Text style={{ fontSize: 25, color: '#C9D9F0', marginTop: 30, lineHeight: 1.6 }}>
      EDA Agent v3.0.0 —— 能生成、能验证、能改错、能打分
    </Text>
    <Text style={{ fontSize: 19, color: '#B9D0F0', marginTop: 40 }}>Kian　|　山东大学未来技术学院 · 智能感知工程</Text>
    <Text style={{ fontSize: 17, color: '#8BA9D8', marginTop: 12 }}>github.com/KianLLLIU/eda-agent　·　2026-12-05</Text>
  </Box>
</Slide>
"""

for n, content in pages.items():
    path = os.path.join(OUT, "%02d.slide" % n)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
print("generated", len(pages), "slides in", OUT)

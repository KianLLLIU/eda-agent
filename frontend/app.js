/* ==========================================================================
   EDA Agent v2.0 — 前端交互工作台
   统一走 /api/chat，配合 NLU 实时预览、模板库、会话历史、设置与桌面化工具条。
   纯原生 JS，无构建、无外链依赖，离线可用。
   ========================================================================== */
(function () {
  'use strict';

  /* ---------------------------------------------------------------- 状态 */
  var state = {
    difficulty: 'intermediate',
    style: 'classic',
    projectName: '',
    forceOffline: false,
    design: null,
    result: null,
    prevResult: null,
    asyncMode: false,
    compareOpen: false,
    authEnabled: false,
    authUser: null,
    authToken: '',
    sessionId: null,
    generating: false,
    capabilities: null,
    templates: [],
    templateCats: [],
    templateCat: '全部',
    quickGroup: '',
    svgText: '',
    zoom: 1,
    panX: 0,
    panY: 0,
    theme: localStorage.getItem('eda-theme') || 'light',
    autoPreview: true,
    kicad: null,
    lastUserText: '',
    messages: []          // {role, text} 用于导出对话
  };

  function $(s) { return document.querySelector(s); }
  function $$(s) { return Array.prototype.slice.call(document.querySelectorAll(s)); }
  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function toast(msg, isError) {
    var t = $('#toast');
    t.textContent = msg;
    t.className = 'toast show' + (isError ? ' error' : '');
    clearTimeout(t._timer);
    t._timer = setTimeout(function () { t.className = 'toast'; }, 3200);
  }

  // v3.2：令牌存本地，请求自动带 Authorization；401 统一弹登录框
  function authToken() {
    try { return localStorage.getItem('eda_token') || ''; } catch (e) { return ''; }
  }

  function setAuthToken(tok) {
    try {
      if (tok) localStorage.setItem('eda_token', tok);
      else localStorage.removeItem('eda_token');
    } catch (e) { /* 隐私模式忽略 */ }
    state.authToken = tok || '';
  }

  async function api(path, opts) {
    opts = opts || {};
    var hdrs = { 'Content-Type': 'application/json' };
    var tok = authToken();
    if (tok) hdrs['Authorization'] = 'Bearer ' + tok;
    // v3.1：多用户分账（只分账不鉴权），鉴权关闭时后端仍认这个头
    try {
      var uu = localStorage.getItem('eda_user');
      if (uu) hdrs['X-EDA-User'] = uu;
    } catch (e) { /* 隐私模式忽略 */ }
    var init = {
      method: opts.method || 'GET',
      headers: hdrs
    };
    if (opts.body !== undefined) init.body = JSON.stringify(opts.body);
    var r;
    try { r = await fetch(path, init); }
    catch (e) { throw new Error('无法连接本地服务：' + e.message); }
    if (r.status === 401 && !opts.noAuthPrompt) {
      setAuthToken('');
      state.authUser = null;
      showAuthOverlay('登录已失效，请重新登录');
    }
    if (!r.ok) {
      var detail = '';
      try { var d = await r.json(); detail = d.detail || ''; } catch (e) { /* ignore */ }
      if (r.status === 429) {
        var wait = r.headers.get('Retry-After') || '';
        throw new Error((detail || '请求过于频繁') + (wait ? '（约 ' + wait + ' 秒后重试）' : ''));
      }
      throw new Error(detail || ('HTTP ' + r.status));
    }
    return r.json();
  }

  function downloadBlob(content, filename, mime) {
    var blob = new Blob([content], { type: (mime || 'text/plain') + ';charset=utf-8' });
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url; a.download = filename;
    document.body.appendChild(a); a.click(); document.body.removeChild(a);
    setTimeout(function () { URL.revokeObjectURL(url); }, 1500);
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      toast('已复制到剪贴板');
    } catch (e) {
      var ta = document.createElement('textarea');
      ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
      document.body.appendChild(ta); ta.select();
      try { document.execCommand('copy'); toast('已复制到剪贴板'); }
      catch (e2) { toast('复制失败，请手动选择', true); }
      document.body.removeChild(ta);
    }
  }

  /* ---------------------------------------------------------- Markdown 渲染 */
  function inline(s) {
    var t = esc(s);
    t = t.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
    t = t.replace(/`([^`]+)`/g, '<code>$1</code>');
    t = t.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
    return t;
  }

  function renderMd(md) {
    var lines = String(md || '').split('\n');
    var html = '';
    var inList = false, inTable = false, inQuote = false;
    function closeList() { if (inList) { html += '</ul>'; inList = false; } }
    function closeTable() { if (inTable) { html += '</table>'; inTable = false; } }
    function closeQuote() { if (inQuote) { html += '</blockquote>'; inQuote = false; } }
    lines.forEach(function (raw) {
      var line = raw;
      if (/^\s*---+\s*$/.test(line)) { closeQuote(); closeList(); closeTable(); html += '<hr/>'; return; }
      if (/^>\s?/.test(line)) {
        closeList(); closeTable();
        if (!inQuote) { html += '<blockquote>'; inQuote = true; }
        html += inline(line.replace(/^>\s?/, '')) + '<br/>';
        return;
      }
      closeQuote();
      if (/^\|.*\|/.test(line)) {
        closeList();
        var cells = line.split('|').slice(1, -1).map(function (c) { return c.trim(); });
        if (cells.every(function (c) { return /^:?-{2,}:?$/.test(c); })) return;
        if (!inTable) { html += '<table>'; inTable = true; }
        html += '<tr>' + cells.map(function (c) { return '<td>' + inline(c) + '</td>'; }).join('') + '</tr>';
        return;
      }
      closeTable();
      if (/^### /.test(line)) { closeList(); html += '<h3>' + inline(line.slice(4)) + '</h3>'; return; }
      if (/^## /.test(line)) { closeList(); html += '<h2>' + inline(line.slice(3)) + '</h2>'; return; }
      if (/^# /.test(line)) { closeList(); html += '<h1>' + inline(line.slice(2)) + '</h1>'; return; }
      if (/^[-*] /.test(line)) {
        if (!inList) { html += '<ul>'; inList = true; }
        html += '<li>' + inline(line.replace(/^[-*] /, '')) + '</li>';
        return;
      }
      if (/^\d+\. /.test(line)) {
        if (!inList) { html += '<ul>'; inList = true; }
        html += '<li>' + inline(line.replace(/^\d+\. /, '')) + '</li>';
        return;
      }
      closeList();
      if (line.trim() === '') return;
      html += '<p>' + inline(line) + '</p>';
    });
    closeList(); closeTable(); closeQuote();
    return html;
  }

  /* ------------------------------------------------------------ 聊天消息 */
  function addMessage(role, text, opts) {
    opts = opts || {};
    var box = $('#chatMessages');
    var div = document.createElement('div');
    div.className = 'msg ' + role;

    var avatar = document.createElement('div');
    avatar.className = 'avatar';
    avatar.textContent = role === 'user' ? '我' : 'W';

    var wrap = document.createElement('div');
    wrap.style.minWidth = '0';
    var bubble = document.createElement('div');
    bubble.className = 'bubble';
    if (role === 'assistant') {
      bubble.innerHTML = '<div class="md">' + renderMd(text) + '</div>';
    } else {
      bubble.textContent = text;
    }
    wrap.appendChild(bubble);

    if (opts.actions !== false) {
      var acts = document.createElement('div');
      acts.className = 'msg-actions';
      var copyBtn = document.createElement('button');
      copyBtn.className = 'msg-action'; copyBtn.textContent = '复制';
      copyBtn.onclick = function () { copyText(text); };
      acts.appendChild(copyBtn);
      if (role === 'user') {
        var again = document.createElement('button');
        again.className = 'msg-action'; again.textContent = '重新发送';
        again.onclick = function () { $('#chatInput').value = text; $('#chatInput').focus(); sendMessage(text); };
        acts.appendChild(again);
      }
      wrap.appendChild(acts);
    }

    div.appendChild(avatar);
    div.appendChild(wrap);
    box.appendChild(div);
    box.scrollTop = box.scrollHeight;
    state.messages.push({ role: role, text: text });
    return div;
  }

  function addTyping() {
    var box = $('#chatMessages');
    var div = document.createElement('div');
    div.className = 'msg assistant'; div.id = 'typingMsg';
    var av = document.createElement('div'); av.className = 'avatar'; av.textContent = 'W';
    var b = document.createElement('div'); b.className = 'bubble';
    b.innerHTML = '<span class="typing"><i></i><i></i><i></i></span>';
    div.appendChild(av); div.appendChild(b); box.appendChild(div);
    box.scrollTop = box.scrollHeight;
  }
  function removeTyping() { var t = $('#typingMsg'); if (t) t.remove(); }

  function clearMessages() {
    $('#chatMessages').innerHTML = '';
    state.messages = [];
  }

  function renderSuggestions(list) {
    var row = $('#suggestionRow');
    row.innerHTML = '';
    (list || []).forEach(function (s) {
      var b = document.createElement('button');
      b.className = 'suggest-chip'; b.textContent = s;
      b.onclick = function () { sendMessage(s); };
      row.appendChild(b);
    });
  }

  /* -------------------------------------------------------- 进度步骤动画 */
  function resetSteps() { $$('.step').forEach(function (s) { s.classList.remove('active', 'done'); }); }
  function setStep(n) {
    $$('.step').forEach(function (s, i) {
      var idx = i + 1;
      if (idx < n) { s.classList.add('done'); s.classList.remove('active'); }
      else if (idx === n) { s.classList.add('active'); s.classList.remove('done'); }
    });
  }
  function allStepsDone() { $$('.step').forEach(function (s) { s.classList.add('done'); s.classList.remove('active'); }); }

  /* ---------------------------------------------------------- 实时 NLU 预览 */
  var analyzeTimer = null;
  function renderInsight(a) {
    var bar = $('#insightBar');
    bar.hidden = false;
    $('#insightIntent').textContent = a.intent.label + (a.intent.fallback ? '（推断）' : '');
    var pct = Math.round((a.confidence || 0) * 100);
    $('#confFill').style.width = pct + '%';
    $('#confText').textContent = pct + '%';

    var chips = $('#insightChips');
    chips.innerHTML = '';
    (a.keywords || []).slice(0, 8).forEach(function (k) {
      var s = document.createElement('span');
      s.className = 'i-chip';
      s.innerHTML = '<span class="i-cat">' + esc(k.category) + '</span>' + esc(k.term);
      chips.appendChild(s);
    });
    var ents = a.entities || {};
    [['values', '参数'], ['refs', '元件'], ['voltage', '电压'], ['frequency', '频率']].forEach(function (pair) {
      (ents[pair[0]] || []).slice(0, 3).forEach(function (v) {
        var s = document.createElement('span');
        s.className = 'i-chip entity';
        s.textContent = pair[1] + ':' + v;
        chips.appendChild(s);
      });
    });
    $('#insightSummary').textContent = '理解：' + (a.summary || '—');
    var cl = $('#insightClarify');
    if (a.needs_clarification && a.clarifying_question) {
      cl.hidden = false; cl.textContent = '提示：' + a.clarifying_question;
    } else { cl.hidden = true; }
  }
  function hideInsight() { $('#insightBar').hidden = true; }

  function onInputChange() {
    var v = $('#chatInput').value.trim();
    if (v.charAt(0) === '/') {
      $('#hintText').textContent = '指令：/help 帮助 · /new 新建 · /status 状态 · /reset 清空 · /export 导出';
    } else {
      $('#hintText').textContent = state.design ? '可继续输入修改指令，或描述新电路' : '输入需求后回车发送';
    }
    clearTimeout(analyzeTimer);
    if (!v || !state.autoPreview) { hideInsight(); return; }
    analyzeTimer = setTimeout(async function () {
      try {
        var a = await api('/api/analyze', { method: 'POST', body: { text: v, has_design: !!state.design } });
        if ($('#chatInput').value.trim() === v) renderInsight(a);
      } catch (e) { /* 预览失败不影响主流程 */ }
    }, 280);
  }

  /* ------------------------------------------------------------ 结果渲染 */
  function switchTab(name) {
    $$('.tab').forEach(function (t) { t.classList.toggle('active', t.dataset.tab === name); });
    $$('.panel').forEach(function (p) { p.classList.toggle('active', p.id === 'panel-' + name); });
  }

  function jumpTabFor(text) {
    if (text.indexOf('【元件】') === 0) return 'bom';
    if (text.indexOf('【连线】') === 0) return 'selfcheck';
    if (text.indexOf('【功能】') === 0) return 'explain';
    return 'bom';
  }

  function locateRef(ref) {
    if (!ref) return;
    var target = $$('#stageSvg .comp').filter(function (g) {
      return g.getAttribute('data-ref') === ref;
    })[0];
    if (!target) { toast('原理图里没有找到 ' + ref, true); return; }
    $$('#stageSvg .comp.highlight').forEach(function (g) { g.classList.remove('highlight'); });
    target.classList.add('highlight');
    try { target.scrollIntoView({ block: 'center', inline: 'center', behavior: 'smooth' }); } catch (e) { /* ignore */ }
    setStageBadge('已定位 ' + ref);
    setTimeout(function () { target.classList.remove('highlight'); }, 2600);
  }

  function renderLocatePanel(design) {
    var el = $('#panel-locate');
    if (!el) return;
    var comps = (design && design.components) || [];
    if (!comps.length) { el.innerHTML = '<div class="md"><p>当前设计没有元件。</p></div>'; return; }
    el.innerHTML = '<div class="locate-wrap">'
      + '<input class="locate-search" id="locateSearch" placeholder="搜索位号 / 型号 / 封装，点结果在原理图定位…">'
      + '<div class="locate-list" id="locateList">'
      + comps.map(function (c) {
          return '<button class="locate-item" data-ref="' + esc(c.ref || '') + '">'
            + '<b>' + esc(c.ref || '?') + '</b>'
            + '<span>' + esc(c.value || '(无值)') + '</span>'
            + '<em>' + esc((c.symbol || '') + (c.footprint ? ' · ' + c.footprint : '')) + '</em>'
            + '</button>';
        }).join('')
      + '</div></div>';
    var list = $('#locateList');
    if (list) {
      list.onclick = function (e) {
        var btn = e.target.closest ? e.target.closest('.locate-item') : null;
        if (btn) locateRef(btn.getAttribute('data-ref'));
      };
    }
    var search = $('#locateSearch');
    if (search) {
      search.oninput = function () {
        var q = this.value.trim().toLowerCase();
        $$('#locateList .locate-item').forEach(function (it) {
          it.style.display = (!q || it.textContent.toLowerCase().indexOf(q) >= 0) ? '' : 'none';
        });
      };
    }
  }

  function deltaHtml(cur, prev) {
    var d = cur - prev;
    var cls = d > 0.05 ? 'delta-up' : d < -0.05 ? 'delta-down' : 'delta-flat';
    var sign = d > 0.05 ? '+' : '';
    return '<span class="' + cls + '">' + sign + d.toFixed(1) + '</span>';
  }

  function renderComparePanel(forceOpen) {
    var el = $('#comparePanel');
    if (!el) return;
    var cur = state.result, prev = state.prevResult;
    if (!cur || !prev) {
      el.hidden = true;
      state.compareOpen = false;
      var ob = $('#btnCompare');
      if (ob) ob.classList.remove('active');
      if (forceOpen) toast('还没有上一版设计，先修改一次再对比');
      return;
    }
    var ce = cur.evaluation || {}, pe = prev.evaluation || {};
    var cc = (cur.design && cur.design.components) || [];
    var pc = (prev.design && prev.design.components) || [];
    var cn = (cur.design && cur.design.nets) || [];
    var pn = (prev.design && prev.design.nets) || [];
    var dims = [['selection', '元件选取'], ['wiring', '连线正确'], ['function', '功能实现']];
    var ct = typeof ce.total === 'number' ? ce.total : 0;
    var pt = typeof pe.total === 'number' ? pe.total : 0;
    var rows = '<div class="ch">指标</div><div class="ch">上一版</div><div class="ch">当前</div><div class="ch">变化</div>';
    rows += '<div>总分</div><div class="cv">' + pt.toFixed(1) + '</div><div class="cv">'
      + ct.toFixed(1) + '</div><div>' + deltaHtml(ct, pt) + '</div>';
    dims.forEach(function (d) {
      var cv = ((ce.dimensions || {})[d[0]] || {}).score || 0;
      var pv = ((pe.dimensions || {})[d[0]] || {}).score || 0;
      rows += '<div>' + d[1] + '</div><div class="cv">' + pv.toFixed(1)
        + '</div><div class="cv">' + cv.toFixed(1) + '</div><div>'
        + deltaHtml(cv, pv) + '</div>';
    });
    rows += '<div>元件数</div><div class="cv">' + pc.length + '</div><div class="cv">'
      + cc.length + '</div><div>' + deltaHtml(cc.length, pc.length) + '</div>';
    rows += '<div>网络数</div><div class="cv">' + pn.length + '</div><div class="cv">'
      + cn.length + '</div><div>' + deltaHtml(cn.length, pn.length) + '</div>';
    el.innerHTML = '<h4>⇄ 方案对比 · ' + esc((prev.design && prev.design.title) || '上一版')
      + ' → ' + esc((cur.design && cur.design.title) || '当前') + '</h4>'
      + '<div class="compare-grid">' + rows + '</div>';
    el.hidden = forceOpen ? false : !state.compareOpen;
    if (forceOpen) state.compareOpen = true;
    var cb = $('#btnCompare');
    if (cb) cb.classList.toggle('active', !el.hidden);
  }

  function renderResult(data) {
    if (state.result && state.result !== data) state.prevResult = state.result;
    state.design = data.design;
    state.result = data;

    var title = (data.design && data.design.title) || '设计结果';
    $('#resultTitle').textContent = title;
    var mode = data.mode || '';
    var modeText = mode.indexOf('llm:') === 0 ? '大模型生成'
      : mode.indexOf('offline') === 0 ? '离线规则修改'
        : mode.indexOf('template') === 0 ? '离线模板' : mode || '手动生成';
    var comps = (data.design && data.design.components) || [];
    var nets = (data.design && data.design.nets) || [];
    var diffText = { beginner: '入门', intermediate: '进阶', advanced: '挑战' }[state.difficulty] || '进阶';
    $('#resultMeta').textContent = modeText + ' · ' + comps.length + ' 元件 · ' + nets.length + ' 网络 · ' + diffText + ' · ' + data.project_name;
    // v2.3：显示 Freerouting 自动布线状态
    var badge = $('#routeBadge');
    if (badge) {
      var rt = data.routing;
      if (rt && rt.ok) {
        var rs = rt.stats || {};
        badge.textContent = '✓ Freerouting 已自动布线 · ' + (rs.segments || 0) + ' 段走线'
          + (rs.vias ? ' · ' + rs.vias + ' 过孔' : '');
        badge.className = 'route-badge ok';
        badge.hidden = false;
      } else if (rt && !rt.skipped) {
        badge.textContent = '○ 已摆件，布线未完成（可设 EDA_AI_AUTOROUTE 或手动布）';
        badge.className = 'route-badge warn';
        badge.hidden = false;
      } else {
        badge.hidden = true;
      }
    }
    // v2.4：自检 / 通电模拟徽标
    var cb = $('#checkBadge');
    if (cb) {
      var sc = data.selfcheck;
      if (sc && sc.summary && sc.summary.indexOf('未执行') < 0) {
        cb.textContent = (sc.ok ? '✓ ' : '⚠ ') + '自检 ' + (sc.score || 0)
          + ' 分 · ' + (sc.error_count || 0) + ' 错误 / ' + (sc.warning_count || 0)
          + ' 警告 · ' + (sc.power_on && sc.power_on.ok ? '通电模拟正常' : '通电模拟异常');
        cb.className = 'check-badge ' + (sc.ok ? 'ok' : 'warn');
        cb.hidden = false;
        cb.onclick = function () {
          $$('#tabs .tab').forEach(function (t) { t.classList.toggle('active', t.dataset.tab === 'selfcheck'); });
          $$('.tab-panels .panel').forEach(function (p) { p.classList.remove('active'); });
          var sp = $('#panel-selfcheck'); if (sp) sp.classList.add('active');
        };
      } else {
        cb.hidden = true;
      }
    }

    // v3.0：三维评分卡片（元件选取 / 连线 / 功能实现）
    var evCard = $('#evalCard');
    if (evCard) {
      var ev = data.evaluation;
      if (ev && typeof ev.total === 'number') {
        var dims = ev.dimensions || {};
        var defs = [
          ['selection', '元件选取正确性'],
          ['wiring', '连线正确性'],
          ['function', '功能实现程度']
        ];
        $('#evalScore').innerHTML = ev.total.toFixed(0) + '<small>/100</small>';
        $('#evalGrade').textContent = ev.grade + ' · ' + (ev.grade_label || '');
        $('#evalSummary').textContent = '设计质量评分';
        $('#evalBars').innerHTML = defs.map(function (d) {
          var sub = dims[d[0]] || {};
          var sc = sub.score || 0, mx = sub.max || 100;
          var pct = Math.max(0, Math.min(100, sc / mx * 100));
          var cls = pct >= 80 ? 'good' : pct >= 60 ? 'mid' : 'low';
          return '<div class="eval-bar-row"><span class="eval-bar-label">' + d[1] + '</span>'
            + '<span class="eval-bar-track"><span class="eval-bar-fill ' + cls
            + '" style="width:' + pct.toFixed(0) + '%"></span></span>'
            + '<span class="eval-bar-num">' + sc.toFixed(0) + '/' + mx + '</span></div>';
        }).join('');
        var ded = ev.deductions || [];
        $('#evalDetail').innerHTML = (ded.length
          ? '<ul>' + ded.map(function (x) {
              return '<li class="ded-item" data-jump="' + jumpTabFor(x) + '" title="点击查看对应维度">'
                + escapeHtml(x) + '</li>';
            }).join('') + '</ul>'
          : '<ul><li>无扣分项，三项均达标。</li></ul>')
          + '<p class="eval-basis">评分模式：' + (ev.mode === 'explicit' ? '显式期望对标' : '需求自动抽取')
          + ' · 静态规则评价，不替代 SI/PI 仿真</p>';
        evCard.hidden = false;
      } else {
        evCard.hidden = true;
      }
    }

    ['bom', 'netlist', 'report', 'guide', 'hardware', 'explain', 'selfcheck'].forEach(function (k) {
      var el = $('#panel-' + k);
      if (el) el.innerHTML = '<div class="md">' + renderMd(data[k + '_md']) + '</div>';
    });
    renderLocatePanel(data.design);
    renderComparePanel(false);
    try { $('#jsonEditor').value = JSON.stringify(data.design, null, 2); } catch (e) { /* ignore */ }
    $('#btnDownload').href = '/api/download?path=' + encodeURIComponent(data.download_zip);

    $('#resultPanel').hidden = false;
    switchTab('bom');
    if (data.svg) playSvgAnimation(data.svg);
  }

  /* ---------------------------------------------------------- SVG 舞台 */
  function applyTransform() {
    $('#stageSvg').style.transform = 'translate(' + state.panX + 'px,' + state.panY + 'px) scale(' + state.zoom + ')';
    $('#zoomLabel').textContent = Math.round(state.zoom * 100) + '%';
  }
  function setZoom(z) { state.zoom = Math.max(0.4, Math.min(3, z)); applyTransform(); }
  function resetView() { state.zoom = 1; state.panX = 0; state.panY = 0; applyTransform(); }

  function playSvgAnimation(svgText) {
    state.svgText = svgText || '';
    var container = $('#stageSvg');
    container.innerHTML = state.svgText;
    container.hidden = false;
    $('#stageEmpty').hidden = true;
    $('#stageBadge').hidden = false;
    resetView();

    var svg = container.querySelector('svg');
    if (!svg) return;
    svg.querySelectorAll('.comp, .group').forEach(function (el) {
      el.style.setProperty('--i', el.getAttribute('data-i') || '0');
    });
    svg.querySelectorAll('.net').forEach(function (el) {
      el.style.setProperty('--i', el.getAttribute('data-i') || '0');
      var len;
      try { len = el.getTotalLength(); } catch (e) { len = 200; }
      el.style.setProperty('--len', len);
      el.style.strokeDasharray = len;
      el.style.strokeDashoffset = len;
    });
    var total = (svg.querySelectorAll('.comp, .group, .net').length || 1) * 120 + 800;
    $('#stageBadgeText').textContent = '构图进行中…';
    setTimeout(function () {
      $('#stageBadgeText').textContent = '构图完成';
      var dot = $('#stageBadge').querySelector('.badge-dot');
      if (dot) dot.style.animation = 'none';
    }, total);
  }

  function setStageBadge(text) {
    $('#stageBadge').hidden = false;
    $('#stageBadgeText').textContent = text;
    var dot = $('#stageBadge').querySelector('.badge-dot');
    if (dot) dot.style.animation = 'pulse 1.2s ease infinite';
  }

  /* ------------------------------------------------------------ 发送消息 */
  var SLASH_MAP = {
    '/help': '查看帮助', '/new': '新建会话', '/reset': '新建会话',
    '/status': '查询运行状态', '/export': '导出当前设计的报告',
    '/templates': '查看模板库', '/explain': '解释一下当前电路的工作原理'
  };

  async function sendMessage(text) {
    if (state.generating) { toast('正在处理上一条请求，请稍候'); return; }
    text = String(text || '').trim();
    if (!text) return;
    if (SLASH_MAP[text.toLowerCase()]) text = SLASH_MAP[text.toLowerCase()];

    state.lastUserText = text;
    state.generating = true;
    $('#sendBtn').disabled = true;
    $('#chatInput').value = '';
    hideInsight();
    $('#hintText').textContent = '正在处理…';
    $('#suggestionRow').innerHTML = '';
    addMessage('user', text);
    addTyping();

    resetSteps(); setStep(1);
    var isRevision = !!state.design;
    setStageBadge(isRevision ? '正在修改…' : '正在生成…');
    var stepTimer = setInterval(function () {
      var cur = 1;
      $$('.step').forEach(function (s, i) { if (s.classList.contains('active') || s.classList.contains('done')) cur = i + 1; });
      if (cur < 5) setStep(cur + 1);
    }, 600);

    // v3.1：异步模式只用于「新建设计」；已有设计走同步对话以保留上下文
    if (state.asyncMode && !state.design) {
      try {
        var sub = await api('/api/jobs/submit', {
          method: 'POST',
          body: {
            requirement: text,
            difficulty: state.difficulty,
            style: state.style,
            session_id: state.sessionId || null,
            project_name: state.projectName || null
          }
        });
        var jid = sub.job_id;
        var job = null, jr = null;
        while (true) {
          jr = await api('/api/jobs/' + encodeURIComponent(jid));
          job = jr.job || jr;
          var pct = job.progress || 0;
          $('#hintText').textContent = '后台任务 ' + pct + '% · ' + (job.message || '执行中');
          setStageBadge((job.message || '后台生成中') + ' ' + pct + '%');
          if (job.status === 'succeeded' || job.status === 'failed' || job.status === 'cancelled') break;
          await new Promise(function (r) { setTimeout(r, 1500); });
        }
        clearInterval(stepTimer); removeTyping();
        if (job.status !== 'succeeded') throw new Error(job.error || '后台任务未完成');
        // 兼容两种结果形态：走对话层时是 chat 响应，直连时是结果包
        var pack = job.result || {};
        var rdata = pack.result || pack;
        if (pack.session_id) state.sessionId = pack.session_id;
        allStepsDone();
        renderResult(rdata);
        if (pack.analysis && pack.analysis.requirement) renderRequirement(pack.analysis.requirement);
        var av = $('#btnVersion');
        if (av) { av.hidden = false; av.textContent = 'v' + (rdata.iteration || 1) + ' 历史'; }
        addMessage('assistant', '后台任务完成：'
          + ((rdata.design && rdata.design.title) || '设计已生成')
          + '（' + (rdata.mode || 'offline') + '，可在右侧继续修改）');
        $('#hintText').textContent = '可继续输入修改指令';
        toast('后台任务完成');
      } catch (err) {
        clearInterval(stepTimer); removeTyping(); resetSteps();
        addMessage('assistant', '后台任务失败：' + err.message);
        $('#hintText').textContent = '请重试，或切回同步模式';
        toast('后台任务失败：' + err.message, true);
      } finally {
        state.generating = false;
        $('#sendBtn').disabled = false;
        $('#chatInput').focus();
      }
      return;
    }

    var body = {
      message: text,
      session_id: state.sessionId,
      difficulty: state.difficulty,
      style: state.style,
      project_name: state.projectName || null,
      use_llm: state.forceOffline ? false : null
    };

    try {
      var d = await api('/api/chat', { method: 'POST', body: body });
      clearInterval(stepTimer);
      removeTyping();

      state.sessionId = d.session_id;
      var isKnowledge = (d.intent === 'knowledge');
      if (d.result) {
        allStepsDone();
        renderResult(d.result);
        var vb = $('#btnVersion');
        if (vb) { vb.hidden = false; vb.textContent = 'v' + (d.result.iteration || 1) + ' 历史'; }
      } else {
        // v2.6：知识问答不走「生成五步」流程，立即复位步骤条
        resetSteps();
      }
      if (isKnowledge) setStageBadge('知识问答');
      // v2.5 需求理解卡：把跨轮累积的需求展示给用户
      if (d.analysis && d.analysis.requirement) renderRequirement(d.analysis.requirement);

      addMessage('assistant', d.reply || '已处理。');
      renderSuggestions(d.suggestions);
      handleActions(d.actions);
      $('#hintText').textContent = isKnowledge ? '可继续提问，或描述电路需求让我画图'
        : (d.has_design ? '可继续输入修改指令，或描述新电路' : '输入需求后回车发送');
      toast(isKnowledge ? '已解答（电子技术知识库）'
        : (d.result ? (d.intent === 'revise' ? '电路已更新' : '电路生成完成') : '已响应'));
    } catch (err) {
      clearInterval(stepTimer);
      removeTyping();
      resetSteps();
      addMessage('assistant', '出错了：' + err.message);
      $('#hintText').textContent = '请重试';
      toast('请求失败：' + err.message, true);
    } finally {
      state.generating = false;
      $('#sendBtn').disabled = false;
      $('#chatInput').focus();
    }
  }

  function handleActions(actions) {
    (actions || []).forEach(function (a) {
      switch (a.type) {
        case 'tab': switchTab(a.value); break;
        case 'settings': openDrawer('settingsDrawer'); break;
        case 'download': if (state.result) window.location.href = $('#btnDownload').href; break;
        case 'render': if (state.design) rerender(); break;
        case 'template': applyTemplate(a.value); break;
        case 'library': openDrawer('libraryDrawer'); break;
        case 'archive': archiveCurrent(); break;
        default: break;
      }
    });
  }

  /* --------------------------------------------------------- 模板 / 重绘 */
  async function applyTemplate(id) {
    if (state.generating) return;
    toast('正在套用模板…');
    try {
      var d = await api('/api/template', {
        method: 'POST',
        body: { template_id: id, style: state.style, difficulty: state.difficulty }
      });
      state.sessionId = d.session.id;
      renderResult(d.result);
      addMessage('user', '套用模板：' + id);
      addMessage('assistant', '已套用模板「' + (d.result.design.title || id) + '」，右侧已生成完整工程与报告。');
      $('#resultPanel').hidden = false;
    } catch (e) { toast('套用模板失败：' + e.message, true); }
  }

  async function rerender() {
    if (!state.design) return;
    try {
      var d = await api('/api/render', { method: 'POST', body: { design: state.design, style: state.style } });
      playSvgAnimation(d.svg);
    } catch (e) { toast('重绘失败：' + e.message, true); }
  }

  function syncStyleUI(style) {
    $$('#styleGroup .style-opt').forEach(function (b) { b.classList.toggle('active', b.dataset.style === style); });
    $$('#stageStyles .mini-swatch').forEach(function (b) { b.classList.toggle('active', b.dataset.style === style); });
  }

  /* ------------------------------------------------------------- 抽屉 */
  function openDrawer(id) {
    $('#overlay').hidden = false;
    $('#' + id).hidden = false;
    if (id === 'historyDrawer') loadHistory();
    if (id === 'settingsDrawer') { loadSettings(); loadKicad(false); }
    if (id === 'modelDrawer') loadModelConfig();
    if (id === 'libraryDrawer') loadLibrary(false);
    if (id === 'versionDrawer') loadVersions();
    if (id === 'workspaceDrawer') loadWorkspace();
    if (id === 'adminDrawer') adminTab('users');
    if (id === 'batchDrawer') { loadBatchQuota(); loadBatchHistory(); }
  }
  function closeDrawers() {
    stopBatchPoll();
    $('#overlay').hidden = true;
    $$('.drawer').forEach(function (d) { d.hidden = true; });
  }

  async function loadHistory() {
    var list = $('#historyList');
    list.innerHTML = '<div class="empty-drawer">加载中…</div>';
    try {
      var d = await api('/api/history');
      list.innerHTML = '';
      if (!d.sessions.length) { list.innerHTML = '<div class="empty-drawer">暂无历史会话</div>'; return; }
      d.sessions.forEach(function (s) {
        var item = document.createElement('div');
        item.className = 'history-item' + (s.id === state.sessionId ? ' active' : '');
        var body = document.createElement('div'); body.className = 'hi-body';
        var title = document.createElement('span'); title.className = 'hi-title'; title.textContent = s.title;
        var meta = document.createElement('div'); meta.className = 'hi-meta';
        meta.textContent = new Date(s.updated_at * 1000).toLocaleString('zh-CN') + ' · ' + s.turns + ' 条消息' + (s.has_design ? ' · ' + (s.design_title || '有设计') : '');
        body.appendChild(title); body.appendChild(meta);
        var del = document.createElement('button'); del.className = 'hi-del'; del.textContent = '✕'; del.title = '删除会话';
        del.onclick = async function (ev) {
          ev.stopPropagation();
          try { await api('/api/history/' + s.id, { method: 'DELETE' }); loadHistory(); toast('会话已删除'); }
          catch (e) { toast('删除失败：' + e.message, true); }
        };
        item.appendChild(body); item.appendChild(del);
        item.onclick = function () { activateSession(s.id); };
        list.appendChild(item);
      });
    } catch (e) { list.innerHTML = '<div class="empty-drawer">加载失败：' + esc(e.message) + '</div>'; }
  }

  async function activateSession(id) {
    try {
      var d = await api('/api/history/activate', { method: 'POST', body: { session_id: id } });
      state.sessionId = id;
      clearMessages();
      (d.session.turns || []).forEach(function (t) { addMessage(t.role, t.text, { actions: false }); });
      if (d.result) {
        renderResult(d.result);
        $('#resultPanel').hidden = false;
      } else {
        $('#resultPanel').hidden = true;
        state.design = null; state.result = null;
        $('#stageSvg').hidden = true;
        $('#stageEmpty').hidden = false;
      }
      closeDrawers();
      toast('已切换到该会话');
    } catch (e) { toast('切换失败：' + e.message, true); }
  }

  async function loadSettings() {
    try {
      var s = await api('/api/settings');
      $('#setBaseUrl').value = s.base_url || '';
      $('#setModel').value = s.model || '';
      $('#setTimeout').value = s.timeout || 60;
      $('#setNoFree').checked = !!s.no_free_llm;
      $('#setKicadPath').value = s.kicad_path || '';
      $('#setAutoPreview').checked = s.auto_preview !== false;
      state.autoPreview = s.auto_preview !== false;
      $('#setDarkTheme').checked = state.theme === 'dark';
      $('#pathOutput').textContent = s.output_dir || '—';
      $('#pathData').textContent = s.data_dir || '—';
      $('#pathMode').textContent = (s.frozen ? '桌面打包运行' : '源码运行') + ' · v' + s.version;
      $('#settingsNote').textContent = s.api_key_set
        ? '当前已配置 API Key（留空表示保持不变）。密钥仅保存在内存中，重启后需重新填写。'
        : '未配置 API Key，将使用免费在线 LLM；网络不可用时自动降级到离线模板。';
    } catch (e) { toast('读取设置失败：' + e.message, true); }
  }

  async function saveSettings() {
    var payload = {
      base_url: $('#setBaseUrl').value.trim(),
      model: $('#setModel').value.trim(),
      timeout: Number($('#setTimeout').value) || 60,
      no_free_llm: $('#setNoFree').checked,
      auto_preview: $('#setAutoPreview').checked,
      theme: $('#setDarkTheme').checked ? 'dark' : 'light'
    };
    var key = $('#setApiKey').value.trim();
    if (key) payload.api_key = key;
    try {
      await api('/api/settings', { method: 'POST', body: payload });
      state.autoPreview = payload.auto_preview;
      applyTheme(payload.theme);
      $('#setApiKey').value = '';
      $('#settingsNote').textContent = '设置已保存并立即生效。';
      loadStatus();
      toast('设置已保存');
    } catch (e) { toast('保存失败：' + e.message, true); }
  }

  /* --------------------------------------------- v2.4 大模型 API 配置 */
  function escapeHtml(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  async function loadModelConfig() {
    try {
      var s = await api('/api/settings');
      if (!$('#mdlBaseUrl').value) $('#mdlBaseUrl').value = s.base_url || '';
      if (!$('#mdlModel').value) $('#mdlModel').value = s.model || '';
      $('#mdlTimeout').value = s.timeout || 90;
      $('#mdlNoFree').checked = !!s.no_free_llm;
      var wbcb = $('#mdlUseWorkbuddy'); if (wbcb) wbcb.checked = !!s.use_workbuddy;
      var wbsel = $('#mdlWbModel'); if (wbsel) wbsel.value = s.workbuddy_model || 'fast-model';
      $('#mdlCurBase').textContent = s.use_workbuddy ? (s.workbuddy_ready ? 'WorkBuddy 云服务' : '未就绪') : (s.base_url || '—');
      $('#mdlCurModel').textContent = s.use_workbuddy ? (s.workbuddy_model || 'hy4std') : (s.model || '—');
      $('#mdlCurKey').textContent = s.use_workbuddy ? '免 Key（消耗积分）' : (s.api_key_set ? '已配置（仅内存）' : '未配置');
      $('#mdlCurMode').textContent = s.use_workbuddy ? 'WorkBuddy Hy4 flash（积分）'
        : (s.llm_mode || (s.api_key_set ? '自定义 Key' : '免费在线'));
      // 高亮匹配的预设
      $$('#modelPresets .preset-card').forEach(function (b) {
        b.classList.toggle('active', b.dataset.base === s.base_url);
      });
    } catch (e) { toast('读取模型配置失败：' + e.message, true); }
  }

  function showModelResult(html, ok) {
    var el = $('#modelResult');
    el.innerHTML = html;
    el.className = 'model-result ' + (ok ? 'ok' : 'err');
    el.hidden = false;
  }

  function collectModelPayload(includeKey) {
    var wbcb = $('#mdlUseWorkbuddy');
    var p = {
      base_url: $('#mdlBaseUrl').value.trim(),
      model: $('#mdlModel').value.trim(),
      timeout: Number($('#mdlTimeout').value) || 90,
      no_free_llm: $('#mdlNoFree').checked,
      use_workbuddy: wbcb ? wbcb.checked : false,
      workbuddy_model: ($('#mdlWbModel') || {}).value || 'fast-model'
    };
    if (includeKey) {
      var key = $('#mdlApiKey').value.trim();
      if (key) p.api_key = key;
    }
    return p;
  }

  async function testLlm() {
    var payload = collectModelPayload(true);
    if (!payload.base_url || !payload.model) {
      showModelResult('请先填写接口地址和模型 ID', false); return;
    }
    showModelResult('正在连接…', true);
    $('#btnTestLlm').disabled = true;
    try {
      var d = await api('/api/settings/test-llm', { method: 'POST', body: payload });
      if (d.ok) {
        showModelResult('✓ 连接成功 · ' + (d.latency_ms || 0) + 'ms · 模型回复：'
          + escapeHtml(d.reply || '(空)'), true);
      } else {
        showModelResult('✗ 连接失败（HTTP ' + (d.status || '-') + '，'
          + (d.latency_ms || 0) + 'ms）：' + escapeHtml(d.error || ''), false);
      }
    } catch (e) {
      showModelResult('✗ 测试失败：' + escapeHtml(e.message), false);
    } finally {
      $('#btnTestLlm').disabled = false;
    }
  }

  async function saveModelConfig() {
    var payload = collectModelPayload(true);
    if (!payload.use_workbuddy && (!payload.base_url || !payload.model)) {
      showModelResult('请先填写接口地址和模型 ID，或开启 WorkBuddy 积分模型', false); return;
    }
    try {
      await api('/api/settings', { method: 'POST', body: payload });
      $('#mdlApiKey').value = '';
      showModelResult('✓ 已保存并立即生效，当前所有新对话都会使用该模型。', true);
      loadSettings(); loadStatus(); loadModelConfig();
      toast('大模型配置已更新');
    } catch (e) {
      showModelResult('✗ 保存失败：' + escapeHtml(e.message), false);
    }
  }

  /* ============================================================= v2.5 新能力 */

  /* ---------- 跨轮需求理解卡 ---------- */
  function renderRequirement(req) {
    if (!req) return;
    var card = $('#requirementCard');
    card.hidden = false;
    var score = req.completeness || 0;
    $('#reqScore').textContent = score + '%';
    $('#reqFill').style.width = score + '%';
    $('#reqFill').className = 'req-fill' + (score >= 80 ? ' ready' : '');
    $('#reqSummary').textContent = req.summary || '';
    var miss = $('#reqMissing');
    if (req.missing && req.missing.length) {
      miss.hidden = false;
      miss.textContent = '还差：' + req.missing.slice(0, 3).join('、');
    } else { miss.hidden = true; }
    $('#reqFoot').textContent = req.hint || '';
  }
  function hideRequirement() { $('#requirementCard').hidden = true; }

  /* ---------- 语音输入（Web Speech API，桌面 WebView2 / Chrome 可用） ---------- */
  function initVoice() {
    var SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    var btn = $('#btnVoice');
    if (!SR) {
      btn.hidden = true;  // 不支持则隐藏，不影响其它功能
      return;
    }
    var rec = new SR();
    rec.lang = 'zh-CN';
    rec.continuous = false;
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    state.voiceRec = rec;
    state.voiceOn = false;

    rec.onresult = function (e) {
      var finalText = '', interim = '';
      for (var i = e.resultIndex; i < e.results.length; i++) {
        var seg = e.results[i][0].transcript;
        if (e.results[i].isFinal) finalText += seg; else interim += seg;
      }
      var input = $('#chatInput');
      if (interim) input.value = (state.voiceBase || '') + interim;
      if (finalText) {
        input.value = (input.value || (state.voiceBase || '') + finalText).trim();
        onInputChange();
        // 说话结束自动发送，减少一次点击；用户可在识别中再次点按钮停止
        setTimeout(function () { if (input.value.trim()) sendMessage(input.value); }, 200);
      }
    };
    rec.onerror = function (e) {
      stopVoice();
      toast(e.error === 'not-allowed' ? '麦克风权限被拒绝，请在浏览器设置里允许'
        : ('语音识别失败：' + e.error), true);
    };
    rec.onend = function () { stopVoice(); };

    btn.onclick = function () {
      if (state.voiceOn) { stopVoice(); return; }
      try {
        state.voiceBase = $('#chatInput').value ? $('#chatInput').value.trim() + ' ' : '';
        rec.start();
        state.voiceOn = true;
        btn.classList.add('listening');
        btn.title = '点击停止录音';
        $('#hintText').textContent = '正在听… 说完自动发送';
      } catch (e) { toast('无法启动语音识别：' + e.message, true); }
    };
  }
  function stopVoice() {
    if (state.voiceRec) { try { state.voiceRec.stop(); } catch (e) { /* ignore */ } }
    state.voiceOn = false;
    var btn = $('#btnVoice');
    if (btn) { btn.classList.remove('listening'); btn.title = '点击说话（语音输入）'; }
  }

  /* ---------- 离线板子库 ---------- */
  var libState = { items: [], category: '', editing: null };

  async function loadLibrary(keepSearch) {
    var q = keepSearch ? ($('#libSearch').value || '').trim() : '';
    var listEl = $('#libList');
    listEl.innerHTML = '<div class="empty-drawer">加载中…</div>';
    try {
      var d;
      if (q) { d = await api('/api/library/search?q=' + encodeURIComponent(q) + '&top_k=40'); }
      else {
        d = await api('/api/library' + (libState.category ? '?category=' + encodeURIComponent(libState.category) : ''));
      }
      libState.items = d.items || [];
      renderLibStats(d.stats);
      renderLibFilters();
      renderLibList();
    } catch (e) { listEl.innerHTML = '<div class="empty-drawer">加载失败：' + esc(e.message) + '</div>'; }
  }

  function renderLibStats(stats) {
    if (!stats) return;
    $('#libStats').innerHTML =
      '<span>共 <b>' + stats.total + '</b> 块</span>' +
      '<span>内置 <b>' + stats.builtin + '</b></span>' +
      '<span>我的 <b>' + stats.user + '</b></span>';
  }

  function renderLibFilters() {
    var f = $('#libFilters'); f.innerHTML = '';
    var cats = ['', '电源', 'LED 灯光', '传感器', '驱动', '接口', '其他'];
    cats.forEach(function (c) {
      var b = document.createElement('button');
      b.className = 'lib-filter' + (libState.category === c ? ' active' : '');
      b.textContent = c || '全部';
      b.onclick = function () { libState.category = c; $('#libSearch').value = ''; loadLibrary(false); };
      f.appendChild(b);
    });
  }

  function renderLibList() {
    var el = $('#libList');
    if (!libState.items.length) { el.innerHTML = '<div class="empty-drawer">没有匹配的板子</div>'; return; }
    el.innerHTML = '';
    libState.items.forEach(function (it) {
      var card = document.createElement('div');
      card.className = 'lib-card';
      var isBuiltin = it.source === 'builtin';
      var tags = (it.tags || []).slice(0, 5).map(function (t) { return '<span class="lib-tag">' + esc(t) + '</span>'; }).join('');
      card.innerHTML =
        '<div class="lib-card-head">' +
          '<span class="lib-name">' + esc(it.name || it.title || '未命名') + '</span>' +
          '<span class="lib-badge ' + (isBuiltin ? 'b' : 'u') + '">' + (isBuiltin ? '内置' : '我的') + '</span>' +
        '</div>' +
        '<div class="lib-desc">' + esc(it.description || '（无描述）') + '</div>' +
        '<div class="lib-meta">' + esc(it.category || '其他') +
          ' · ' + (it.component_count != null ? it.component_count : '—') + ' 元件' +
          ' · ' + (it.net_count != null ? it.net_count : '—') + ' 网络' +
          ' · 调用 ' + (it.use_count || 0) + ' 次' + '</div>' +
        '<div class="lib-tags">' + tags + '</div>' +
        '<div class="lib-actions"></div>';
      var act = card.querySelector('.lib-actions');
      var use = document.createElement('button');
      use.className = 'btn-outline'; use.textContent = '调用出图';
      use.onclick = function () { useLibraryItem(it.id); };
      act.appendChild(use);
      if (!isBuiltin) {
        var edit = document.createElement('button');
        edit.className = 'btn-outline'; edit.textContent = '编辑';
        edit.onclick = function () { openLibEditor(it); };
        act.appendChild(edit);
        var del = document.createElement('button');
        del.className = 'btn-danger'; del.textContent = '删除';
        del.onclick = function () { deleteLibraryItem(it); };
        act.appendChild(del);
      }
      el.appendChild(card);
    });
  }

  function openLibEditor(item) {
    libState.editing = item ? item.id : null;
    $('#libEditorTitle').textContent = item ? '编辑板子' : '新增板子';
    $('#libName').value = item ? (item.name || '') : '';
    $('#libDesc').value = item ? (item.description || '') : '';
    $('#libCategory').value = item ? (item.category || '') : '';
    $('#libTags').value = item ? ((item.tags || []).join(', ')) : '';
    $('#libJsonWrap').hidden = !!item;  // 编辑不改 design
    if (!item && state.design) {
      $('#libJson').value = JSON.stringify(state.design, null, 2);
      if (!$('#libName').value) $('#libName').value = state.design.title || '';
    }
    $('#libEditor').hidden = false;
    $('#libEditor').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }

  async function saveLibraryItem() {
    var name = $('#libName').value.trim();
    if (!name) { toast('请填写名称', true); return; }
    var payload = {
      item_id: libState.editing || undefined,
      name: name,
      description: $('#libDesc').value.trim(),
      category: $('#libCategory').value.trim() || '其他',
      tags: $('#libTags').value.split(/[,，]/).map(function (x) { return x.trim(); }).filter(Boolean)
    };
    try {
      if (libState.editing) {
        await api('/api/library/' + encodeURIComponent(libState.editing),
                  { method: 'PUT', body: payload });
        toast('已保存修改');
      } else {
        var json = $('#libJson').value.trim();
        if (!json) { toast('新增板子必须填设计 JSON', true); return; }
        payload.design = JSON.parse(json);
        await api('/api/library', { method: 'POST', body: payload });
        toast('已新增到离线库');
      }
      $('#libEditor').hidden = true;
      libState.editing = null;
      loadLibrary(false);
    } catch (e) { toast('保存失败：' + e.message, true); }
  }

  async function deleteLibraryItem(it) {
    if (!window.confirm('确定删除「' + (it.name || it.id) + '」？此操作不可恢复。')) return;
    try {
      await api('/api/library/' + encodeURIComponent(it.id), { method: 'DELETE' });
      toast('已删除');
      loadLibrary(false);
    } catch (e) { toast('删除失败：' + e.message, true); }
  }

  async function useLibraryItem(id) {
    if (state.generating) { toast('正在处理上一条请求，请稍候'); return; }
    closeDrawers();
    state.generating = true;
    $('#sendBtn').disabled = true;
    setStageBadge('正在从库调出…');
    try {
      var d = await api('/api/library/use', {
        method: 'POST',
        body: { item_id: id, style: state.style, difficulty: state.difficulty }
      });
      state.sessionId = d.session_id;
      state.design = d.result.design;
      state.result = d.result;
      allStepsDone();
      renderResult(d.result);
      addMessage('user', '调用离线库：' + (d.item.name || id));
      addMessage('assistant', '已从离线库调出「' + (d.item.name || id) + '」并生成工程。');
      toast('已从库调出并生成');
    } catch (e) { toast('调用失败：' + e.message, true); }
    finally { state.generating = false; $('#sendBtn').disabled = false; }
  }

  /* ---------- v3.3 备份与恢复 ---------- */
  function fmtSize(n) {
    n = n || 0;
    if (n < 1024) return n + ' B';
    if (n < 1048576) return (n / 1024).toFixed(0) + ' KB';
    return (n / 1048576).toFixed(1) + ' MB';
  }

  async function loadBackups() {
    var info = $('#wsBackupInfo'), list = $('#wsBackupList');
    if (!info || !list) return;
    try {
      var d = await api('/api/backup/stats');
      info.innerHTML = '备份目录：<b>' + esc(d.dir || '') + '</b><br>已有 <b>' + (d.count || 0)
        + '</b> 个 · 合计 <b>' + fmtSize(d.total_bytes) + '</b>'
        + (d.latest ? '<br>最近：<b>' + esc(d.latest.name) + '</b>' : '');
      var lst = await api('/api/backup/list');
      if (!lst.items.length) { list.innerHTML = '<div class="empty-drawer">还没有备份</div>'; return; }
      list.innerHTML = '';
      lst.items.slice(0, 6).forEach(function (b) {
        var row = document.createElement('div');
        row.className = 'ws-item';
        row.innerHTML = '<span class="ws-item-title">' + esc(b.name) + '</span>'
          + '<span class="ws-item-meta">' + fmtSize(b.bytes) + '</span>';
        var a = document.createElement('a');
        a.href = '/api/backup/download?name=' + encodeURIComponent(b.name);
        a.textContent = '下载';
        row.appendChild(a);
        list.appendChild(row);
      });
    } catch (e) {
      info.innerHTML = '备份信息读取失败：' + esc(e.message);
    }
  }

  async function doBackupExport() {
    var withAuth = $('#wsBackupWithAuth') && $('#wsBackupWithAuth').checked;
    if (withAuth && !window.confirm('账号库含密码哈希与审计记录，随备份外流有风险。仍要包含？')) return;
    var btn = $('#wsBackupExport');
    if (btn) { btn.disabled = true; btn.textContent = '打包中…'; }
    try {
      var d = await api('/api/backup/export', { method: 'POST',
        body: { with_auth: !!withAuth, note: '工作台导出' } });
      toast('已备份：' + d.name + '（' + fmtSize(d.bytes) + '）');
      if (d.warning) toast(d.warning, true);
      window.location.href = '/api/backup/download?name=' + encodeURIComponent(d.name);
      loadBackups();
    } catch (e) { toast('备份失败：' + e.message, true); }
    finally { if (btn) { btn.disabled = false; btn.textContent = '⤓ 立即备份'; } }
  }

  function pickBackupFile() {
    var f = $('#wsBackupImportFile');
    if (f) { f.value = ''; f.click(); }
  }

  async function doBackupImport(file) {
    if (!file) return;
    if (!/\.edabak$/i.test(file.name)) { toast('请选择 .edabak 备份包', true); return; }
    if (!window.confirm('恢复会用备份里的内容覆盖当前工作区（恢复前会自动存一份安全快照）。继续？')) return;
    var info = $('#wsBackupInfo');
    if (info) info.textContent = '正在恢复 ' + file.name + ' …';
    try {
      var buf = await file.arrayBuffer();
      var bytes = new Uint8Array(buf), chunks = '';
      for (var i = 0; i < bytes.length; i += 0x8000) {
        chunks += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
      }
      var d = await api('/api/backup/import', { method: 'POST',
        body: { base64: btoa(chunks) } });
      toast('已恢复 ' + (d.restored || []).length + ' 项，安全快照：' + (d.safety && d.safety.name || '—'));
      await loadBackups();
      await afterAuthChange();
    } catch (e) {
      toast('恢复失败：' + e.message, true);
      if (info) info.textContent = '恢复失败：' + e.message;
    }
  }

  /* ---------- v3.5 报告导出 ---------- */
  async function exportReport() {
    if (!state.sessionId) { toast('先出一版设计再导出报告', true); return; }
    var btn = $('#btnReport');
    if (btn) { btn.disabled = true; btn.textContent = '出报告中…'; }
    try {
      var d = await api('/api/report/export', { method: 'POST', body: { session_id: state.sessionId } });
      if (d.mode === 'pdf') toast('报告已生成：' + d.name);
      else toast('未找到浏览器，已导出 HTML（Ctrl+P 可存 PDF）：' + d.name, true);
      window.location.href = d.download_url;
    } catch (e) { toast('导出失败：' + e.message, true); }
    finally { if (btn) { btn.disabled = false; btn.textContent = '📄 导出报告'; } }
  }

  async function exportBatchReport() {
    if (!batchState.id) return;
    var btn = $('#batchReport');
    if (btn) { btn.disabled = true; btn.textContent = '合成中…'; }
    try {
      var d = await api('/api/batch/' + batchState.id + '/report', { method: 'POST', body: {} });
      toast('整批报告已生成：' + d.boards + ' 块板 · ' + d.mode);
      window.location.href = d.download_url;
    } catch (e) { toast('导出失败：' + e.message, true); }
    finally { if (btn) { btn.disabled = false; btn.textContent = '📄 整批报告'; } }
  }

  /* ---------- v3.5 批量绘图 ---------- */
  var batchState = { id: null, timer: null };

  async function loadBatchQuota() {
    var el = $('#batchQuota'), opt = $('#batchOpts');
    try {
      var d = await api('/api/limits');
      if (el) {
        el.innerHTML = d.quota && d.quota.limit > 0
          ? ('今日配额：<b>' + d.quota.used + '/' + d.quota.limit + '</b>（剩 ' + d.quota.remaining + ' 条可批量）')
          : '今日配额：<b>不限</b>';
      }
      if (opt) opt.textContent = '难度 ' + state.difficulty + ' · 风格 ' + state.style;
    } catch (e) { if (el) el.textContent = '配额读取失败'; }
  }

  async function loadBatchHistory() {
    var el = $('#batchHistory');
    if (!el) return;
    try {
      var d = await api('/api/batch?limit=10');
      if (!d.batches.length) { el.innerHTML = '<div class="empty-drawer">暂无</div>'; return; }
      el.innerHTML = '';
      d.batches.forEach(function (b) {
        var row = document.createElement('div');
        row.className = 'ws-item';
        row.innerHTML = '<span class="ws-item-title">' + esc(b.first_requirement || b.id) + '…</span>'
          + '<span class="ws-item-meta">' + b.finished + '/' + b.total + '</span>';
        var btn = document.createElement('button');
        btn.className = 'admin-mini';
        btn.textContent = '查看';
        btn.onclick = function () { showBatch(b.id); };
        row.appendChild(btn);
        el.appendChild(row);
      });
    } catch (e) { el.innerHTML = '<div class="empty-drawer">读取失败：' + esc(e.message) + '</div>'; }
  }

  async function submitBatch() {
    var text = ($('#batchText').value || '').trim();
    if (!text) { toast('请先粘贴需求（一行一条）', true); return; }
    var btn = $('#batchSubmit');
    if (btn) { btn.disabled = true; btn.textContent = '提交中…'; }
    try {
      var budgetEl = $('#batchBudget');
      var budget = budgetEl && budgetEl.value ? parseInt(budgetEl.value, 10) : null;
      var d = await api('/api/batch/submit', { method: 'POST', body: {
        text: text, difficulty: state.difficulty, style: state.style,
        budget: (budget && budget > 0) ? budget : null
      } });
      batchState.id = d.id;
      toast('已提交 ' + d.total + ' 条，后台排队生成');
      showBatch(d.id);
      loadBatchHistory();
      loadBatchQuota();
    } catch (e) {
      toast('提交失败：' + e.message, true);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = '⚡ 提交批量任务'; }
    }
  }

  function stopBatchPoll() {
    if (batchState.timer) { clearTimeout(batchState.timer); batchState.timer = null; }
  }

  function batchStatusBadge(st) {
    var map = { succeeded: ['ok', '成功'], failed: ['bad', '失败'], cancelled: ['bad', '已取消'],
      running: ['run', '生成中'], queued: ['run', '排队'] };
    var m = map[st] || ['run', st];
    return '<span class="batch-badge ' + m[0] + '">' + m[1] + '</span>';
  }

  function renderBatch(d) {
    var prog = $('#batchProgress'), fill = $('#batchBarFill'), sum = $('#batchSummary'),
        table = $('#batchTable');
    if (prog) prog.hidden = false;
    if (fill) fill.style.width = (d.progress || 0) + '%';
    if (sum) {
      sum.innerHTML = '进度 <b>' + (d.progress || 0) + '%</b> · 成功 <b>' + d.succeeded
        + '</b> · 失败 <b>' + d.failed + '</b> · 排队 <b>' + d.queued + '</b>'
        + (d.avg_score ? ' · 平均分 <b>' + d.avg_score + '</b>' : '');
    }
    if (table) {
      if (!d.items.length) { table.innerHTML = '<tr><td class="admin-empty">暂无任务</td></tr>'; return; }
      table.innerHTML = '<tr><th>#</th><th>需求</th><th>状态</th><th>评分</th><th>元件</th><th>耗时</th></tr>'
        + d.items.map(function (it) {
          return '<tr><td class="mono">' + it.index + '</td>'
            + '<td class="batch-req" title="' + esc(it.requirement) + '">' + esc(it.requirement) + '</td>'
            + '<td>' + batchStatusBadge(it.status)
            + (it.error ? '<div class="mono" style="color:var(--accent)">' + esc(it.error.slice(0, 40)) + '</div>' : '')
            + '</td>'
            + '<td>' + (it.score != null ? (it.score + ' ' + (it.grade || '')) : '—') + '</td>'
            + '<td>' + (it.components != null ? it.components : '—') + '</td>'
            + '<td class="mono">' + (it.seconds != null ? it.seconds + 's' : '—') + '</td></tr>';
        }).join('');
    }
    var cancelBtn = $('#batchCancel'), expBtn = $('#batchExport'), repBtn = $('#batchReport');
    if (repBtn) repBtn.hidden = !(d.succeeded > 0);

    // v3.6 预算与续跑
    var retryBtn = $('#batchRetry'), parentBtn = $('#batchParent');
    if (retryBtn) retryBtn.hidden = !(d.failed > 0);
    if (parentBtn) {
      parentBtn.hidden = !d.parent;
      parentBtn.onclick = function () { if (d.parent) showBatch(d.parent); };
      parentBtn.textContent = '↑ 回到上一批';
    }
    var bLine = $('#batchBudgetLine');
    if (!bLine) {
      bLine = document.createElement('div');
      bLine.id = 'batchBudgetLine';
      bLine.className = 'batch-budget-line';
      var anchorEl = $('#batchSummary');
      if (anchorEl && anchorEl.parentNode) anchorEl.parentNode.insertBefore(bLine, anchorEl.nextSibling);
    }
    if (d.budget) {
      bLine.innerHTML = '本批预算 <b>' + d.budget.cap + '</b> 条 · 预扣 <b>' + d.budget.reserved
        + '</b> · 已退还 <b>' + d.budget.refunded + '</b> · 净消耗 <b>' + d.budget.consumed + '</b>'
        + (d.parent ? ' · 续跑自 <b>' + esc(d.parent) + '</b>' : '');
      bLine.hidden = false;
    } else {
      bLine.hidden = true;
    }
    if (cancelBtn) cancelBtn.hidden = !(d.queued + d.running + (d.total - d.finished) > 0);
    if (expBtn) expBtn.hidden = !(d.succeeded > 0);
  }

  async function showBatch(bid) {
    stopBatchPoll();
    batchState.id = bid;
    try {
      var d = await api('/api/batch/' + bid);
      renderBatch(d);
      if ((d.total - d.finished) > 0) {
        batchState.timer = setTimeout(function () { showBatch(bid); }, 2000);
      }
    } catch (e) { toast('读取批量进度失败：' + e.message, true); }
  }

  async function retryFailed() {
    if (!batchState.id) return;
    var btn = $('#batchRetry');
    if (btn) { btn.disabled = true; btn.textContent = '重跑中…'; }
    try {
      var d = await api('/api/batch/' + batchState.id + '/retry', { method: 'POST',
        body: { which: 'failed' } });
      toast('已重跑 ' + d.total + ' 条（子批次 ' + d.id + '）');
      showBatch(d.id);
      loadBatchHistory();
      loadBatchQuota();
    } catch (e) {
      toast('重跑失败：' + e.message, true);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = '↻ 重试失败项'; }
    }
  }

  async function cancelBatch() {
    if (!batchState.id) return;
    try {
      var d = await api('/api/batch/' + batchState.id + '/cancel', { method: 'POST', body: {} });
      toast('已取消 ' + d.cancelled + ' 条');
      showBatch(batchState.id);
    } catch (e) { toast('取消失败：' + e.message, true); }
  }

  async function exportBatch() {
    if (!batchState.id) return;
    toast('正在打包，稍等…');
    window.location.href = '/api/batch/' + batchState.id + '/export';
  }

  /* ---------- v3.3 管理台：账号 / 令牌 / 审计 ---------- */
  function adminTab(name) {
    $$('#adminTabs .admin-tab').forEach(function (b) {
      b.classList.toggle('active', b.dataset.atab === name);
    });
    ['users', 'tokens', 'audit'].forEach(function (k) {
      var el = $('#admin-' + k);
      if (el) el.hidden = k !== name;
    });
    if (name === 'users') loadAdminUsers();
    if (name === 'tokens') loadAdminTokens();
    if (name === 'audit') loadAudit(0);
  }

  function adminCanUse() {
    return !state.authEnabled || (state.authUser && state.authUser.role === 'admin');
  }

  async function loadAdminUsers() {
    var tb = $('#adminUserTable');
    if (!tb) return;
    tb.innerHTML = '<tr><td class="admin-empty">加载中…</td></tr>';
    try {
      var d = await api('/api/auth/users');
      if (!d.users.length) { tb.innerHTML = '<tr><td class="admin-empty">还没有账号，先在上方新建一个</td></tr>'; return; }
      var head = '<tr><th>用户名</th><th>角色</th><th>状态</th><th>时间</th><th>操作</th></tr>';
      tb.innerHTML = head + d.users.map(function (u) {
        var roleSel = '<select data-role-for="' + esc(u.username) + '">'
          + ['admin', 'editor', 'viewer'].map(function (r) {
              return '<option value="' + r + '"' + (u.role === r ? ' selected' : '') + '>' + r + '</option>';
            }).join('') + '</select>';
        return '<tr>'
          + '<td><b>' + esc(u.username) + '</b>' + (u.display_name && u.display_name !== u.username
              ? '<div class="mono">' + esc(u.display_name) + '</div>' : '') + '</td>'
          + '<td>' + roleSel + '</td>'
          + '<td>' + (u.disabled ? '<span class="admin-badge off">已禁用</span>' : '<span class="admin-badge">正常</span>') + '</td>'
          + '<td class="mono">建 ' + fmtTime(u.created_at)
          + '<br>登 ' + (u.last_login_at ? fmtTime(u.last_login_at) : '—') + '</td>'
          + '<td><div class="admin-actions">'
          + '<button class="admin-mini" data-quota="' + esc(u.username) + '">重置配额</button>'
          + '<button class="admin-mini" data-reset="' + esc(u.username) + '">重置密码</button>'
          + '<button class="admin-mini" data-toggle="' + esc(u.username) + '" data-disabled="' + (u.disabled ? 1 : 0) + '">'
          + (u.disabled ? '启用' : '禁用') + '</button>'
          + '<button class="admin-mini danger" data-del="' + esc(u.username) + '">删除</button>'
          + '</div></td></tr>';
      }).join('');
      tb.onclick = function (e) {
        var t = e.target;
        if (t.dataset && t.dataset.quota) return adminResetQuota(t.dataset.quota);
        if (t.dataset && t.dataset.reset) return adminResetPassword(t.dataset.reset);
        if (t.dataset && t.dataset.toggle) return adminToggleUser(t.dataset.toggle, t.dataset.disabled === '1');
        if (t.dataset && t.dataset.del) return adminDeleteUser(t.dataset.del);
      };
      tb.onchange = function (e) {
        var u = e.target.dataset && e.target.dataset.roleFor;
        if (u) adminSetRole(u, e.target.value);
      };
    } catch (e) {
      tb.innerHTML = '<tr><td class="admin-empty">读取失败：' + esc(e.message) + '</td></tr>';
    }
  }

  async function adminCreateUser() {
    var u = ($('#adminNewUser').value || '').trim();
    var p = $('#adminNewPass').value || '';
    var r = $('#adminNewRole').value;
    if (!u || !p) { toast('请填写用户名和初始密码', true); return; }
    try {
      await api('/api/auth/users', { method: 'POST', body: { username: u, password: p, role: r } });
      $('#adminNewUser').value = ''; $('#adminNewPass').value = '';
      toast('已创建：' + u + '（' + r + '）');
      loadAdminUsers();
    } catch (e) { toast('创建失败：' + e.message, true); }
  }

  async function adminResetQuota(username) {
    try {
      await api('/api/limits/reset?username=' + encodeURIComponent(username),
        { method: 'POST', body: {} });
      toast('已重置 ' + username + ' 的当日生成配额');
    } catch (e) { toast('重置失败：' + e.message, true); }
  }

  async function adminSetRole(username, role) {
    try {
      await api('/api/auth/users/' + encodeURIComponent(username) + '/role',
        { method: 'POST', body: { role: role } });
      toast(username + ' → ' + role);
    } catch (e) { toast('改角色失败：' + e.message, true); loadAdminUsers(); }
  }

  async function adminToggleUser(username, disabled) {
    try {
      await api('/api/auth/users/' + encodeURIComponent(username) + '/disabled',
        { method: 'POST', body: { disabled: !disabled } });
      toast(username + (disabled ? ' 已启用' : ' 已禁用'));
      loadAdminUsers();
    } catch (e) { toast('操作失败：' + e.message, true); }
  }

  async function adminResetPassword(username) {
    var p = window.prompt('给 ' + username + ' 设置新密码（≥8 位，含字母和数字）');
    if (!p) return;
    try {
      await api('/api/auth/users/' + encodeURIComponent(username) + '/password',
        { method: 'POST', body: { password: p, username: username } });
      toast('已重置，该用户旧令牌全部失效');
    } catch (e) { toast('重置失败：' + e.message, true); }
  }

  async function adminDeleteUser(username) {
    if (!window.confirm('删除用户 ' + username + '？其令牌会一并失效，设计数据不会删除。')) return;
    try {
      await api('/api/auth/users/' + encodeURIComponent(username), { method: 'DELETE' });
      toast('已删除：' + username);
      loadAdminUsers();
    } catch (e) { toast('删除失败：' + e.message, true); }
  }

  async function loadAdminTokens() {
    var tb = $('#adminTokenTable');
    if (!tb) return;
    tb.innerHTML = '<tr><td class="admin-empty">加载中…</td></tr>';
    try {
      var d = await api('/api/auth/tokens');
      var who = $('#adminTokenWho');
      if (who) who.textContent = '当前账号：' + (d.username || '—');
      if (!d.tokens.length) { tb.innerHTML = '<tr><td class="admin-empty">没有令牌记录</td></tr>'; return; }
      tb.innerHTML = '<tr><th>ID</th><th>标签</th><th>创建</th><th>过期</th><th>最近使用</th><th>状态</th><th>操作</th></tr>'
        + d.tokens.map(function (t) {
          var st = t.revoked ? '<span class="admin-badge off">已吊销</span>'
            : t.expired ? '<span class="admin-badge off">已过期</span>'
            : '<span class="admin-badge admin">有效</span>';
          return '<tr><td class="mono">' + esc(t.id) + '</td><td>' + esc(t.label) + '</td>'
            + '<td class="mono">' + fmtTime(t.created_at) + '</td>'
            + '<td class="mono">' + (t.expires_at ? fmtTime(t.expires_at) : '永久') + '</td>'
            + '<td class="mono">' + (t.last_used ? fmtTime(t.last_used) : '未使用') + '</td>'
            + '<td>' + st + '</td>'
            + '<td>' + (t.revoked ? '' : '<button class="admin-mini danger" data-revoke="' + esc(t.id) + '">吊销</button>') + '</td></tr>';
        }).join('');
      tb.onclick = function (e) {
        var id = e.target.dataset && e.target.dataset.revoke;
        if (!id) return;
        api('/api/auth/tokens/' + id, { method: 'DELETE' })
          .then(function () { toast('令牌已吊销'); loadAdminTokens(); })
          .catch(function (err) { toast('吊销失败：' + err.message, true); });
      };
    } catch (e) {
      tb.innerHTML = '<tr><td class="admin-empty">读取失败：' + esc(e.message) + '</td></tr>';
    }
  }

  async function adminPurgeTokens() {
    try {
      var d = await api('/api/auth/tokens/purge', { method: 'POST', body: {} });
      toast('已清理 ' + (d.deleted || 0) + ' 条过期/吊销记录');
      loadAdminTokens();
    } catch (e) { toast('清理失败：' + e.message, true); }
  }

  async function loadAudit(offset) {
    var tb = $('#adminAuditTable');
    if (!tb) return;
    state.auditOffset = offset || 0;
    var q = ['limit=50', 'offset=' + state.auditOffset];
    var u = ($('#adminAuditUser').value || '').trim();
    var k = ($('#adminAuditKeyword').value || '').trim();
    var a = $('#adminAuditAction').value;
    var since = $('#adminAuditSince').value;
    if (u) q.push('username=' + encodeURIComponent(u));
    if (k) q.push('keyword=' + encodeURIComponent(k));
    if (a) q.push('action=' + encodeURIComponent(a));
    if (since) q.push('since_hours=' + since);
    tb.innerHTML = '<tr><td class="admin-empty">查询中…</td></tr>';
    try {
      var d = await api('/api/audit?' + q.join('&'));
      var sel = $('#adminAuditAction');
      if (sel && sel.options.length <= 1 && d.actions) {
        sel.innerHTML = '<option value="">全部动作</option>'
          + d.actions.map(function (x) { return '<option value="' + esc(x) + '">' + esc(x) + '</option>'; }).join('');
      }
      var pager = $('#adminAuditPager');
      if (pager) {
        var from = d.total ? (d.offset + 1) : 0;
        var to = Math.min(d.offset + d.limit, d.total);
        pager.innerHTML = '<span>共 ' + d.total + ' 条 · 显示 ' + from + '~' + to + '</span>'
          + '<button id="auditPrev"' + (d.offset <= 0 ? ' disabled' : '') + '>上一页</button>'
          + '<button id="auditNext"' + (to >= d.total ? ' disabled' : '') + '>下一页</button>';
        var prev = $('#auditPrev'), next = $('#auditNext');
        if (prev) prev.onclick = function () { loadAudit(Math.max(0, d.offset - d.limit)); };
        if (next) next.onclick = function () { loadAudit(d.offset + d.limit); };
      }
      if (!d.items.length) { tb.innerHTML = '<tr><td class="admin-empty">没有匹配的审计记录</td></tr>'; return; }
      tb.innerHTML = '<tr><th>时间</th><th>用户</th><th>动作</th><th>目标</th><th>详情</th><th>IP</th></tr>'
        + d.items.map(function (x) {
          return '<tr><td class="mono">' + fmtTime(x.ts, true) + '</td>'
            + '<td>' + esc(x.username || '—') + '</td>'
            + '<td><span class="admin-badge">' + esc(x.action) + '</span></td>'
            + '<td class="mono">' + esc(x.target || '') + '</td>'
            + '<td>' + esc((x.detail || '').slice(0, 40)) + '</td>'
            + '<td class="mono">' + esc(x.ip || '') + '</td></tr>';
        }).join('');
    } catch (e) {
      tb.innerHTML = '<tr><td class="admin-empty">查询失败：' + esc(e.message) + '</td></tr>';
    }
  }

  function fmtTime(ts, withSec) {
    if (!ts) return '—';
    var d = new Date(ts * 1000);
    var p = function (n) { return (n < 10 ? '0' : '') + n; };
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate())
      + ' ' + p(d.getHours()) + ':' + p(d.getMinutes()) + (withSec ? ':' + p(d.getSeconds()) : '');
  }

  /* ---------- v3.2 运行指标 ---------- */
  function fmtUptime(sec) {
    sec = Math.round(sec || 0);
    var h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s2 = sec % 60;
    return h ? (h + ' 小时 ' + m + ' 分') : (m ? (m + ' 分 ' + s2 + ' 秒') : (s2 + ' 秒'));
  }

  async function loadMetrics() {
    var el = $('#wsMetrics');
    if (!el) return;
    try {
      var d = await api('/api/metrics');
      var top = (d.http && d.http.by_route && d.http.by_route['/api/chat']) || null;
      var jobs = d.jobs || {};
      var rows = [
        ['运行时长', fmtUptime(d.uptime_s)],
        ['HTTP 请求', (d.counters && d.counters.http_requests) || 0],
        ['/api/chat p95', top ? (top.p95_ms + ' ms / ' + top.count + ' 次') : '暂无'],
        ['任务队列', (jobs.queued || 0) + ' 排队 · ' + (jobs.running || 0) + ' 运行 · '
          + (jobs.succeeded || 0) + ' 成功 · ' + (jobs.failed || 0) + ' 失败'],
        ['大模型', (d.llm.calls || 0) + ' 次 · 失败 ' + (d.llm.errors || 0)
          + (d.llm.avg_ms ? ' · 均 ' + d.llm.avg_ms + ' ms' : '')],
        ['评分', d.score.count ? (d.score.count + ' 次 · 均 ' + d.score.avg
          + ' · A 级占比 ' + Math.round(d.score.grade_a_ratio * 100) + '%') : '暂无'],
        ['鉴权', d.auth && d.auth.enabled ? ('开启 · ' + d.auth.users + ' 个账号') : '未开启（本机模式）']
      ];
      try {
        var lmStat = await api('/api/local-model');
        rows.push(['本地小模型', lmStat.enabled
          ? (lmStat.loaded ? ('已加载 · ' + lmStat.backend + ' · 阈值 ' + lmStat.threshold)
                           : ('已启用但未加载' + (lmStat.error ? '：' + lmStat.error : '')))
          : '未启用（走云端/离线模板）']);
      } catch (e) { /* ignore */ }
      try {
        var lim = await api('/api/limits');
        if (lim.config) {
          rows.push(['限流（本分钟）', '读 ' + (lim.read ? lim.read.used + '/' + lim.read.limit : '—')
            + ' · 写 ' + (lim.write ? lim.write.used + '/' + lim.write.limit : '—')]);
        }
        if (lim.quota) {
          rows.push(['今日生成配额', lim.quota.limit > 0
            ? (lim.quota.used + ' / ' + lim.quota.limit + '（剩 ' + lim.quota.remaining + '）')
            : '不限']);
        }
      } catch (e) { /* 限流接口失败不影响其它指标 */ }
      el.innerHTML = rows.map(function (r) {
        return '<div class="ws-metric"><span>' + esc(r[0]) + '</span><b>' + esc(r[1]) + '</b></div>';
      }).join('') + (d.recent_errors && d.recent_errors.length
        ? '<div class="ws-err">最近错误：' + esc((d.recent_errors[d.recent_errors.length - 1].msg || '').slice(0, 90)) + '</div>'
        : '');
    } catch (e) {
      el.innerHTML = '<div class="empty-drawer">读取失败：' + esc(e.message) + '</div>';
    }
  }

  /* ---------- v3.2 账号与登录 ---------- */
  function authShowMode(mode) {
    var login = $('#authLoginForm'), boot = $('#authBootstrapForm');
    if (!login || !boot) return;
    login.hidden = mode !== 'login';
    boot.hidden = mode !== 'bootstrap';
    var sub = $('#authSub');
    if (sub) sub.textContent = mode === 'bootstrap'
      ? '首次使用：先创建一个管理员账号'
      : '登录后继续使用你的设计会话';
  }

  function showAuthOverlay(msg) {
    var ov = $('#authOverlay');
    if (!ov) return;
    ov.hidden = false;
    authShowMode(state.authNeedsBootstrap ? 'bootstrap' : 'login');
    var err = $('#authError');
    if (err) { err.hidden = !msg; err.textContent = msg || ''; }
    var note = $('#authModeNote');
    if (note) note.textContent = state.authEnabled ? '鉴权已开启 · 所有写操作需要令牌' : '鉴权未开启 · 可只用本机模式';
    var hint = $('#authBootstrapHint');
    if (hint) hint.hidden = !state.authNeedsBootstrap;
    var after = $('#authEnableAfter');
    if (after) after.checked = !state.authEnabled;
    var ud = $('#authUser');
    if (ud) { ud.value = localStorage.getItem('eda_last_user') || ''; }
    setTimeout(function () { (ud && !state.authNeedsBootstrap ? ud : $('#bootUser')).focus(); }, 60);
  }

  function hideAuthOverlay() {
    var ov = $('#authOverlay');
    if (ov) ov.hidden = true;
  }

  async function refreshAuthStatus() {
    try {
      var d = await api('/api/auth/status', { noAuthPrompt: true });
      state.authEnabled = !!d.enabled;
      state.authUser = d.user || null;
      state.authNeedsBootstrap = !!d.needs_bootstrap;
      state.authUsers = d.users || 0;
      renderAccount();
      return d;
    } catch (e) {
      state.authEnabled = false;
      state.authUser = null;
      renderAccount();
      return null;
    }
  }

  function renderAccount() {
    var name = $('#wsAccountName'), role = $('#wsAccountRole');
    if (!name || !role) return;
    if (state.authUser) {
      name.textContent = state.authUser.display_name || state.authUser.username;
      role.textContent = ({ admin: '管理员', editor: '编辑者', viewer: '只读' })[state.authUser.role] || state.authUser.role;
    } else if (state.authEnabled) {
      name.textContent = '未登录';
      role.textContent = '需要登录';
    } else {
      name.textContent = '本机模式';
      role.textContent = '未开启鉴权';
    }
    var loginBtn = $('#wsLoginBtn'), logoutBtn = $('#wsLogoutBtn'),
        pwdBtn = $('#wsPasswordBtn'), toggleBtn = $('#wsAuthToggle');
    var adminBtn = $('#btnAdmin');
    if (adminBtn) adminBtn.hidden = !adminCanUse();
    if (loginBtn) loginBtn.textContent = state.authUser ? '切换账号' : '登录';
    if (logoutBtn) logoutBtn.hidden = !state.authUser;
    if (pwdBtn) pwdBtn.hidden = !state.authUser;
    if (toggleBtn) {
      toggleBtn.hidden = !(state.authUser && state.authUser.role === 'admin') &&
        !(!state.authEnabled && state.authUsers > 0);
      toggleBtn.textContent = state.authEnabled ? '关闭鉴权（本机模式）' : '开启鉴权';
    }
  }

  async function doLogin(ev) {
    if (ev) ev.preventDefault();
    var u = ($('#authUser').value || '').trim();
    var p = $('#authPass').value || '';
    var err = $('#authError');
    if (!u || !p) { if (err) { err.hidden = false; err.textContent = '请输入用户名和密码'; } return; }
    var btn = $('#authLoginBtn');
    if (btn) { btn.disabled = true; btn.textContent = '登录中…'; }
    try {
      var d = await api('/api/auth/login', { method: 'POST', noAuthPrompt: true,
        body: { username: u, password: p } });
      setAuthToken(d.token);
      try { localStorage.setItem('eda_last_user', u); } catch (e) { /* ignore */ }
      state.authUser = d.user;
      // 换人 = 换数据：把上一个账号的会话/设计从内存里清掉，避免串上下文
      state.sessionId = null; state.design = null; state.result = null; state.prevResult = null;
      hideAuthOverlay();
      toast('已登录：' + (d.user.display_name || d.user.username));
      await afterAuthChange();
    } catch (e) {
      if (err) { err.hidden = false; err.textContent = e.message; }
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = '登录'; }
    }
  }

  async function doBootstrap(ev) {
    if (ev) ev.preventDefault();
    var u = ($('#bootUser').value || 'admin').trim();
    var p = $('#bootPass').value || '';
    var err = $('#bootError');
    var btn = $('#bootBtn');
    if (btn) { btn.disabled = true; btn.textContent = '创建中…'; }
    try {
      var d = await api('/api/auth/bootstrap', { method: 'POST', noAuthPrompt: true,
        body: { username: u, password: p } });
      setAuthToken(d.token);
      state.authUser = d.user;
      if ($('#authEnableAfter').checked) {
        await api('/api/auth/enable', { method: 'POST', body: { enabled: true }, noAuthPrompt: true });
      }
      await refreshAuthStatus();
      if (d.generated_password) {
        // 随机密码只显示这一次，让用户先记下来再进
        var card = $('.auth-card');
        if (card) {
          card.innerHTML = '<div class="auth-brand"><span class="auth-logo">EDA</span>'
            + '<div><h2>管理员已创建</h2><p>请把下面这串密码存到安全的地方</p></div></div>'
            + '<div class="auth-tip" style="font-family:var(--font-mono);font-size:13px;word-break:break-all">'
            + esc(d.generated_password) + '</div>'
            + '<p class="auth-note">同时写入了：<code>' + esc(d.password_file || 'admin_password.txt') + '</code></p>'
            + '<button class="btn-primary auth-submit" id="authEnterBtn">我已保存，进入</button>';
          $('#authEnterBtn').onclick = function () { hideAuthOverlay(); location.reload(); };
          return;
        }
      }
      hideAuthOverlay();
      toast('管理员已创建并登录');
      await afterAuthChange();
    } catch (e) {
      if (err) { err.hidden = false; err.textContent = e.message; }
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = '创建管理员并进入'; }
    }
  }

  async function doLogout() {
    try { await api('/api/auth/logout', { method: 'POST', noAuthPrompt: true }); } catch (e) { /* ignore */ }
    setAuthToken('');
    state.authUser = null;
    state.sessionId = null; state.design = null; state.result = null; state.prevResult = null;
    renderAccount();
    clearMessages();
    toast('已退出登录');
    if (state.authEnabled) showAuthOverlay('');
    else location.reload();
  }

  async function changePassword() {
    if (!state.authUser) { toast('请先登录', true); return; }
    var p1 = window.prompt('新密码（至少 8 位，需含字母和数字）');
    if (!p1) return;
    var p2 = window.prompt('再输入一次新密码');
    if (p1 !== p2) { toast('两次输入不一致', true); return; }
    try {
      await api('/api/auth/users/' + encodeURIComponent(state.authUser.username) + '/password',
        { method: 'POST', body: { password: p1 } });
      toast('密码已修改，请重新登录');
      setAuthToken('');
      state.authUser = null;
      if (state.authEnabled) showAuthOverlay('密码已修改，请用新密码登录');
    } catch (e) { toast('修改失败：' + e.message, true); }
  }

  async function toggleAuthEnabled() {
    var target = !state.authEnabled;
    if (target && !state.authUsers) { toast('请先创建管理员账号', true); showAuthOverlay(''); return; }
    if (!target && !window.confirm('关闭鉴权后，本机任何程序都能读写设计数据。确定关闭？')) return;
    try {
      await api('/api/auth/enable', { method: 'POST', body: { enabled: target } });
      toast(target ? '已开启鉴权' : '已关闭鉴权（本机模式）');
      await refreshAuthStatus();
      await loadWorkspace();
    } catch (e) { toast('切换失败：' + e.message, true); }
  }

  async function afterAuthChange() {
    await refreshAuthStatus();
    loadStatus();
    try {
      var h = await api('/api/history');
      var last = h.current_id
        ? h.sessions.filter(function (x) { return x.id === h.current_id && x.has_design; })[0] : null;
      if (last) {
        var d = await api('/api/history/activate', { method: 'POST', body: { session_id: last.id } });
        state.sessionId = last.id;
        clearMessages();
        (d.session.turns || []).slice(-12).forEach(function (t) { addMessage(t.role, t.text, { actions: false }); });
        if (d.result) { renderResult(d.result); $('#resultPanel').hidden = false; }
        toast('已恢复上次的设计会话');
      }
    } catch (e) { /* 恢复失败不影响使用 */ }
    if (!$('#workspaceDrawer').hidden) loadWorkspace();
  }

  /* ---------- 工作台：项目包 / 分享 / 同步 ---------- */
  function wsUser() {
    try { return localStorage.getItem('eda_user') || ''; } catch (e) { return ''; }
  }

  function wsStatusHtml(st) {
    var bits = [];
    bits.push('使用者：<b>' + esc(st.owner || 'local') + '</b>');
    bits.push('同步方式：<b>' + esc(st.provider || 'local') + '</b>');
    if (st.provider === 'local') {
      bits.push('目录：<b>' + esc(st.dir || '') + '</b>');
      bits.push('已有项目包：<b>' + (st.bundles || 0) + '</b> 个');
    } else if (st.provider === 'http') {
      bits.push('端点：<b>' + esc(st.base_url || '（未配置）') + '</b>');
      bits.push(st.reachable ? '<span class="ok">端点可达</span>' : '<span class="bad">端点不可达</span>');
    }
    bits.push('分享记录：<b>' + (st.shares || 0) + '</b> 条');
    if (st.error) bits.push('<span class="bad">' + esc(st.error) + '</span>');
    return bits.join(' · ');
  }

  function renderShares(items) {
    var el = $('#wsShares');
    if (!el) return;
    if (!items || !items.length) { el.innerHTML = '<div class="empty-drawer">暂无</div>'; return; }
    el.innerHTML = '';
    items.forEach(function (s) {
      var row = document.createElement('div');
      row.className = 'ws-item';
      row.innerHTML = '<span class="ws-item-title">' + esc(s.title || s.id) + '</span>'
        + '<span class="ws-item-meta">' + (Math.round((s.bytes || 0) / 102.4) / 10) + ' KB</span>';
      var a = document.createElement('a');
      a.href = '/share/' + s.id; a.target = '_blank'; a.textContent = '打开 ↗';
      row.appendChild(a);
      el.appendChild(row);
    });
  }

  async function loadWorkspace() {
    var u = $('#wsUser');
    if (u && !u.value) u.value = wsUser();
    try {
      var st = await api('/api/workspace/status');
      var s = st.settings || {};
      $('#wsProvider').value = st.provider || 'local';
      $('#wsDir').value = s.dir || '';
      $('#wsBaseUrl').value = s.base_url || '';
      $('#wsToken').value = s.token || '';
      $('#wsAutoPush').checked = !!s.auto_push;
      wsToggleProviderBox();
      var el = $('#wsStatus');
      if (el) el.innerHTML = wsStatusHtml(st);
      var sh = await api('/api/workspace/shares');
      renderShares(sh.shares);
      loadMetrics();
      loadBackups();
    } catch (e) {
      var el2 = $('#wsStatus');
      if (el2) el2.innerHTML = '<span class="bad">读取失败：' + esc(e.message) + '</span>';
    }
  }

  function wsToggleProviderBox() {
    var p = $('#wsProvider').value;
    var lb = $('#wsLocalBox'), hb = $('#wsHttpBox');
    if (lb) lb.hidden = p !== 'local';
    if (hb) hb.hidden = p !== 'http';
  }

  async function wsSaveSettings() {
    var body = {
      provider: $('#wsProvider').value,
      dir: $('#wsDir').value.trim(),
      base_url: $('#wsBaseUrl').value.trim(),
      token: $('#wsToken').value.trim(),
      auto_push: $('#wsAutoPush').checked
    };
    try {
      var d = await api('/api/workspace/settings', { method: 'POST', body: body });
      var el = $('#wsStatus');
      if (el) el.innerHTML = wsStatusHtml(d.status);
      toast('同步设置已保存');
    } catch (e) { toast('保存失败：' + e.message, true); }
  }

  async function wsSync(action) {
    var el = $('#wsStatus');
    if (el) el.innerHTML = action === 'push' ? '正在推送…' : '正在拉取…';
    try {
      var d = await api('/api/workspace/sync', { method: 'POST', body: { action: action } });
      if (action === 'push') {
        var n = (d.pushed || []).length, bad = (d.errors || []).length;
        toast('已推送 ' + n + ' 个' + (bad ? '，失败 ' + bad + ' 个' : ''));
      } else {
        var m = (d.imported || []).length;
        toast('已拉取 ' + m + ' 个' + (m ? '，可到历史会话里打开' : ''));
      }
      await loadWorkspace();
    } catch (e) {
      if (el) el.innerHTML = '<span class="bad">同步失败：' + esc(e.message) + '</span>';
      toast('同步失败：' + e.message, true);
    }
  }

  async function wsExport() {
    if (!state.design) { toast('当前没有可导出的设计', true); return; }
    try {
      var d = await api('/api/workspace/export', {
        method: 'POST', body: { session_id: state.sessionId || null }
      });
      toast('已导出：' + d.name);
      window.location.href = '/api/workspace/download?name=' + encodeURIComponent(d.name);
      loadWorkspace();
    } catch (e) { toast('导出失败：' + e.message, true); }
  }

  async function wsShare() {
    if (!state.design) { toast('当前没有可分享的设计', true); return; }
    try {
      var d = await api('/api/share', { method: 'POST', body: { session_id: state.sessionId || null } });
      copyText(d.absolute_url || d.url);
      toast('分享链接已复制：' + (d.absolute_url || d.url));
      window.open(d.url, '_blank');
      loadWorkspace();
    } catch (e) { toast('分享失败：' + e.message, true); }
  }

  function wsImportFile() {
    var f = $('#wsImportFile');
    if (f) { f.value = ''; f.click(); }
  }

  async function wsImport(file) {
    if (!file) return;
    if (!/\.edaproj$/i.test(file.name)) { toast('请选择 .edaproj 项目包', true); return; }
    var el = $('#wsStatus');
    if (el) el.textContent = '正在导入 ' + file.name + ' …';
    try {
      var buf = await file.arrayBuffer();
      var bytes = new Uint8Array(buf), chunks = '';
      for (var i = 0; i < bytes.length; i += 0x8000) {
        chunks += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
      }
      var b64 = btoa(chunks);
      var d = await api('/api/workspace/import', {
        method: 'POST', body: { base64: b64, name: file.name }
      });
      var act = await api('/api/history/activate', {
        method: 'POST', body: { session_id: d.session_id }
      });
      state.sessionId = d.session_id;
      if (act.result) { renderResult(act.result); }
      var vb = $('#btnVersion');
      if (vb) { vb.hidden = false; vb.textContent = 'v' + (d.meta.iteration || 1) + ' 历史'; }
      toast('已导入：' + (d.title || file.name));
      closeDrawers();
    } catch (e) {
      toast('导入失败：' + e.message, true);
      if (el) el.innerHTML = '<span class="bad">导入失败：' + esc(e.message) + '</span>';
    }
  }

  async function archiveCurrent() {
    if (!state.design) { toast('当前没有可归档的设计', true); return; }
    try {
      var d = await api('/api/library/archive-current', { method: 'POST', body: {} });
      toast('已归档到离线库：' + (d.item.name || d.item.id));
    } catch (e) { toast('归档失败：' + e.message, true); }
  }

  /* ---------- 版本历史 ---------- */
  async function loadVersions() {
    var el = $('#versionList');
    el.innerHTML = '<div class="empty-drawer">加载中…</div>';
    try {
      var d = await api('/api/versions?session_id=' + encodeURIComponent(state.sessionId || ''));
      if (!d.versions.length) { el.innerHTML = '<div class="empty-drawer">还没有版本快照</div>'; return; }
      el.innerHTML = '';
      d.versions.slice().reverse().forEach(function (v) {
        var row = document.createElement('div');
        row.className = 'version-row';
        row.innerHTML =
          '<div class="version-info"><b>v' + v.v + '</b> ' + esc(v.label) +
            '<div class="version-sub">' + v.components + ' 元件 · ' +
            new Date(v.ts * 1000).toLocaleString('zh-CN') + '</div>' +
            (v.changes && v.changes.length ? '<div class="version-changes">' +
              esc(v.changes.slice(0, 2).join('；')) + '</div>' : '') + '</div>';
        var btn = document.createElement('button');
        btn.className = 'btn-outline'; btn.textContent = '恢复';
        btn.onclick = function () { rollbackVersion(v.v); };
        row.appendChild(btn);
        el.appendChild(row);
      });
    } catch (e) { el.innerHTML = '<div class="empty-drawer">加载失败：' + esc(e.message) + '</div>'; }
  }

  async function rollbackVersion(v) {
    if (!window.confirm('确定回退到 v' + v + '？当前工程会被覆盖（可再回退到其它版本）。')) return;
    closeDrawers();
    try {
      var d = await api('/api/version/rollback', {
        method: 'POST', body: { version: v, session_id: state.sessionId }
      });
      state.result = d.result;
      state.design = d.result.design;
      renderResult(d.result);
      toast('已回退到 v' + v);
    } catch (e) { toast('回退失败：' + e.message, true); }
  }

  function applyTheme(t) {
    state.theme = t || 'light';
    document.documentElement.setAttribute('data-theme', state.theme);
    localStorage.setItem('eda-theme', state.theme);
    var cb = $('#setDarkTheme'); if (cb) cb.checked = state.theme === 'dark';
  }

  /* ------------------------------------------------------------- 能力 / 帮助 */
  function renderQuick() {
    var caps = state.capabilities;
    if (!caps) return;
    var cmds = caps.quick_commands || [];
    var groups = [];
    cmds.forEach(function (c) { if (groups.indexOf(c.group) < 0) groups.push(c.group); });
    if (!state.quickGroup || groups.indexOf(state.quickGroup) < 0) state.quickGroup = groups[0] || '';
    var tabs = $('#quickTabs'); tabs.innerHTML = '';
    groups.forEach(function (g) {
      var b = document.createElement('button');
      b.className = 'quick-tab' + (g === state.quickGroup ? ' active' : '');
      b.textContent = g;
      b.onclick = function () { state.quickGroup = g; renderQuick(); };
      tabs.appendChild(b);
    });
    var list = $('#quickList'); list.innerHTML = '';
    cmds.filter(function (c) { return c.group === state.quickGroup; }).forEach(function (c) {
      var b = document.createElement('button');
      b.className = 'quick-chip';
      var icon = document.createElement('span'); icon.className = 'qc-icon';
      icon.textContent = c.icon === 'edit' ? '✎' : c.icon === 'help' ? '?' : '⚡';
      b.appendChild(icon);
      b.appendChild(document.createTextNode(c.label));
      b.title = c.text;
      b.onclick = function () { sendMessage(c.text); };
      list.appendChild(b);
    });
  }

  function renderTemplates() {
    // 分类筛选
    var tabs = $('#templateTabs');
    if (tabs) {
      tabs.innerHTML = '';
      var cats = [{ name: '全部', count: state.templates.length }].concat(state.templateCats || []);
      cats.forEach(function (c) {
        var b = document.createElement('button');
        b.className = 'tpl-tab' + (state.templateCat === c.name ? ' active' : '');
        b.textContent = c.name + ' ' + c.count;
        b.onclick = function () { state.templateCat = c.name; renderTemplates(); };
        tabs.appendChild(b);
      });
    }

    var cnt = $('#templateCount');
    var list = $('#templateList');
    list.innerHTML = '';
    var items = state.templates.filter(function (t) {
      return state.templateCat === '全部' || t.category === state.templateCat;
    });
    if (cnt) cnt.textContent = items.length;
    if (!items.length) {
      list.innerHTML = '<div class="empty-drawer">该分类暂无板子</div>';
      return;
    }
    items.forEach(function (t) {
      var card = document.createElement('button');
      card.className = 'template-card';
      card.innerHTML =
        '<span class="tc-icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><rect x="3" y="3" width="18" height="18" rx="2"/><path d="M8 8h8M8 12h8M8 16h4"/></svg></span>' +
        '<span class="tc-body"><span class="tc-name">' + esc(t.name) +
        '<span class="tc-cat">' + esc(t.category || '') + '</span></span>' +
        '<span class="tc-desc">' + esc(t.description) + '</span>' +
        '<span class="tc-meta">' + t.components + ' 元件 · ' + t.nets + ' 网络</span></span>';
      card.onclick = function () { applyTemplate(t.id); };
      list.appendChild(card);
    });
  }

  function renderHelp() {
    var c = state.capabilities;
    if (!c) { $('#helpBody').innerHTML = '<div class="empty-drawer">加载中…</div>'; return; }
    var h = '<div class="help-block">';
    h += '<h3>助手简介</h3><p>' + esc(c.profile.description) + '</p>';
    h += '<h3>核心能力（' + c.capabilities.length + ' 项）</h3><div class="cap-grid">';
    c.capabilities.forEach(function (x, i) {
      h += '<div class="cap-item"><span class="cap-idx">' + (i + 1) + '</span><div><b>' + esc(x.title) + '</b><span>' + esc(x.desc) + '</span></div></div>';
    });
    h += '</div>';
    h += '<h3>工作流程</h3><ol>';
    c.workflow.forEach(function (x) { h += '<li>' + esc(x) + '</li>'; });
    h += '</ol>';
    h += '<h3>可识别的意图</h3><div class="intent-tags">';
    (c.intents || []).forEach(function (x) { h += '<span class="intent-tag">' + esc(x.label) + '</span>'; });
    h += '</div>';
    h += '<h3>术语词典</h3>';
    (c.keyword_groups || []).forEach(function (g) {
      h += '<p><b>' + esc(g.category) + '</b>：' + esc((g.terms || []).join('、')) + '</p>';
    });
    h += '<h3>使用小贴士</h3><ul>';
    (c.tips || []).forEach(function (x) { h += '<li>' + esc(x) + '</li>'; });
    h += '</ul>';
    h += '<h3>关于</h3><p>EDA Agent v' + esc(c.profile.version) + ' · 本地 NLU + LLM 双引擎 · 支持桌面安装与完全离线运行。</p>';
    h += '</div>';
    $('#helpBody').innerHTML = h;
  }

  /* --------------------------------------------------------- KiCad 集成 */
  function renderKicadChip(k) {
    var c = $('#chipKicad');
    if (!c) return;
    c.classList.remove('ok', 'warn');
    if (k && k.found) {
      c.classList.add('ok');
      c.querySelector('.chip-txt').textContent = 'KiCad ' + (k.version || '已就绪');
      c.title = '已检测到：' + k.path + '\n来源：' + k.source + '\n点击可查看 / 修改路径';
    } else {
      c.classList.add('warn');
      c.querySelector('.chip-txt').textContent = 'KiCad 未检测到 · 点此设置';
      c.title = (k && k.hint) || '点击设置 KiCad 路径';
    }
  }

  async function loadKicad(force) {
    var st = $('#kicadState');
    if (st) st.textContent = '检测中…';
    try {
      var k = force
        ? await api('/api/kicad/detect', { method: 'POST', body: {} })
        : await api('/api/kicad');
      state.kicad = k;
      renderKicadChip(k);
      if (st) {
        st.className = 'kicad-state ' + (k.found ? 'ok' : 'warn');
        st.innerHTML = k.found
          ? '<b>已检测到 KiCad ' + esc(k.version || '') + '</b><br/><span class="kicad-path">' + esc(k.path || '') +
            '</span><br/><small>来源：' + esc(k.source) + ' · 自动检查 ' + k.checked_count + ' 处</small>'
          : '<b>未检测到 KiCad</b><br/><small>' + esc(k.hint || '') + '</small>';
      }
      var diag = $('#kicadDiag');
      if (diag) {
        var html = '<div class="diag-title">自动探测检查过的位置（' + k.checked_count + '）</div>';
        html += (k.checked || []).slice(0, 20).map(function (x) {
          return '<div class="diag-line">' + esc(x) + '</div>';
        }).join('') || '<div class="diag-line">（本次由手动配置 / 缓存直接命中，未展开扫描）</div>';
        if ((k.candidates || []).length) {
          html += '<div class="diag-title">候选可执行文件</div>';
          html += k.candidates.map(function (x) { return '<div class="diag-line ok">' + esc(x) + '</div>'; }).join('');
        }
        diag.innerHTML = html;
      }
      return k;
    } catch (e) {
      if (st) { st.className = 'kicad-state warn'; st.textContent = '探测失败：' + e.message; }
      return null;
    }
  }

  async function saveKicadPath(path) {
    try {
      await api('/api/kicad/config', { method: 'POST', body: { path: path || '' } });
      await loadKicad(false);
      toast(path ? 'KiCad 路径已保存并立即生效' : '已清除手动路径，恢复自动探测');
    } catch (e) {
      toast('保存失败：' + e.message, true);
    }
  }

  async function browseKicad() {
    try {
      var apiObj = window.pywebview && window.pywebview.api;
      if (apiObj && apiObj.pick_kicad_exe) {
        var p = await apiObj.pick_kicad_exe();
        if (p) { $('#setKicadPath').value = p; toast('已选择：' + p); }
      } else {
        toast('浏览器模式拿不到本地绝对路径，请手动粘贴 kicad.exe 完整路径', true);
        $('#setKicadPath').focus();
      }
    } catch (e) {
      toast('打开文件对话框失败：' + e.message, true);
    }
  }

  /* ------------------------------------------------------------- 状态栏 */
  async function loadStatus() {
    try {
      var s = await api('/api/status');
      var c = $('#chipLlm');
      c.className = 'chip';
      if (s.llm_mode === 'workbuddy') { c.classList.add('ok'); c.querySelector('.chip-txt').textContent = 'LLM · Hy4 flash（积分）'; }
      else if (s.llm_mode === 'custom') { c.classList.add('ok'); c.querySelector('.chip-txt').textContent = 'LLM · ' + (s.llm_model || '自定义'); }
      else if (s.llm_mode === 'free') { c.classList.add('ok'); c.querySelector('.chip-txt').textContent = '免费在线 LLM'; }
      else { c.classList.add('warn'); c.querySelector('.chip-txt').textContent = '离线模板模式'; }
      $('#verBadge').textContent = 'v' + (s.version || '2.0');
      var kn = $('#chipNlu');
      if (kn) { kn.classList.add('ok'); kn.querySelector('.chip-txt').textContent = 'NLU · 本地引擎'; }
      renderKicadChip(s.kicad);
    } catch (e) {
      var c2 = $('#chipLlm'); c2.classList.add('warn'); c2.querySelector('.chip-txt').textContent = '服务连接失败';
    }
  }

  /* ------------------------------------------------------------- 结果工具 */
  async function exportKind(kind) {
    if (!state.design) { toast('请先生成电路', true); return; }
    // 讲解文档优先用结果里已生成的版本（含自检复盘），避免重复生成且信息更全
    if (kind === 'explain' && state.result && state.result.explain_md) {
      downloadBlob(state.result.explain_md, '原理讲解与画图思路.md', 'text/markdown');
      toast('已导出 原理讲解与画图思路.md');
      return;
    }
    try {
      var d = await api('/api/export', {
        method: 'POST',
        body: {
          design: state.design, kind: kind,
          requirement: state.lastUserText || '', mode: (state.result && state.result.mode) || 'template'
        }
      });
      downloadBlob(d.content, d.filename, d.mime);
      toast('已导出 ' + d.filename);
    } catch (e) { toast('导出失败：' + e.message, true); }
  }

  async function openKicad() {
    if (!state.result) { toast('请先生成电路', true); return; }
    try {
      var d = await api('/api/open-kicad', { method: 'POST', body: { zip_path: state.result.download_zip } });
      if (d && d.ok) toast('已在 KiCad 中打开工程');
    } catch (e) {
      toast(e.message || '未检测到本机 KiCad', true);
      if (e.message && e.message.indexOf('KiCad') >= 0) openDrawer('settingsDrawer');
    }
  }

  async function applyJson() {
    try {
      var design = JSON.parse($('#jsonEditor').value);
      var d = await api('/api/design-from-json', {
        method: 'POST',
        body: { design: design, style: state.style, difficulty: state.difficulty }
      });
      state.sessionId = d.session.id;
      renderResult(d.result);
      toast('设计 JSON 已应用，工程与原理图已重新生成');
    } catch (e) { toast('JSON 无效：' + e.message, true); }
  }

  function printPanel() {
    var active = $$('.panel.active')[0];
    if (!active) { toast('暂无可打印内容', true); return; }
    var w = window.open('', '_blank');
    if (!w) { toast('请允许弹出窗口以打印', true); return; }
    var css = 'body{font-family:"Segoe UI","Microsoft YaHei",sans-serif;padding:32px;color:#171C19;line-height:1.7}' +
      'h1,h2,h3{color:#0E7A46}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ddd;padding:8px}' +
      'code{background:#f2f4f3;padding:2px 5px;border-radius:4px}blockquote{border-left:3px solid #0E7A46;padding-left:12px}';
    w.document.write('<html><head><title>EDA Agent 报告</title><style>' + css + '</style></head><body>' + active.innerHTML + '</body></html>');
    w.document.close();
    setTimeout(function () { w.print(); }, 300);
  }

  /* ------------------------------------------------------------- 新建 / 清空 */
  async function newSession(silent) {
    try {
      var d = await api('/api/session/new', { method: 'POST', body: {} });
      state.sessionId = d.session_id;
      state.design = null; state.result = null; state.svgText = '';
      clearMessages();
      addMessage('assistant', d.greeting || '已开启新会话。');
      $('#resultPanel').hidden = true;
      $('#stageSvg').innerHTML = ''; $('#stageSvg').hidden = true;
      $('#stageEmpty').hidden = false;
      $('#stageBadge').hidden = true;
      $('#suggestionRow').innerHTML = '';
      hideInsight(); hideRequirement(); resetSteps();
      var vb = $('#btnVersion'); if (vb) vb.hidden = true;
      if (!silent) toast('已新建会话');
    } catch (e) { toast('新建会话失败：' + e.message, true); }
  }

  /* ------------------------------------------------------------- 事件绑定 */
  function bind() {
    // 顶栏
    $('#btnNew').onclick = function () { newSession(false); };
    $('#btnHistory').onclick = function () { openDrawer('historyDrawer'); };
    $('#btnLibrary').onclick = function () { openDrawer('libraryDrawer'); };
    $('#btnVersion').onclick = function () { openDrawer('versionDrawer'); };
    $('#btnArchive').onclick = archiveCurrent;
    $('#btnSettings').onclick = function () { openDrawer('settingsDrawer'); };
    $('#btnHelp').onclick = function () { renderHelp(); openDrawer('helpDrawer'); };
    $('#btnTheme').onclick = function () { applyTheme(state.theme === 'dark' ? 'light' : 'dark'); };
    $('#chipKicad').onclick = function () { openDrawer('settingsDrawer'); };
    $('#chipLlm').onclick = function () { openDrawer('modelDrawer'); };

    // v2.4 大模型配置抽屉
    $('#btnTestLlm').onclick = testLlm;
    $('#btnSaveModel').onclick = saveModelConfig;
    $$('#modelPresets .preset-card').forEach(function (b) {
      b.onclick = function () {
        $$('#modelPresets .preset-card').forEach(function (x) { x.classList.remove('active'); });
        b.classList.add('active');
        $('#mdlBaseUrl').value = b.dataset.base;
        $('#mdlModel').value = b.dataset.model;
        showModelResult('已选择预设：' + b.querySelector('b').textContent
          + '。填入 API Key 后点「测试连接」。', true);
      };
    });

    // v2.5 离线库表单
    $('#btnLibRefresh').onclick = function () { loadLibrary(false); };
    $('#btnLibNew').onclick = function () { openLibEditor(null); };
    $('#btnLibCancel').onclick = function () { $('#libEditor').hidden = true; libState.editing = null; };
    $('#btnLibSave').onclick = saveLibraryItem;
    $('#libSearch').oninput = function () {
      clearTimeout($('#libSearch')._t);
      $('#libSearch')._t = setTimeout(function () { loadLibrary(true); }, 350);
    };

    // 抽屉关闭
    $('#overlay').onclick = closeDrawers;
    $$('[data-close-drawer]').forEach(function (b) { b.onclick = closeDrawers; });
    $('#btnClearHistory').onclick = async function () {
      try { await api('/api/history', { method: 'DELETE' }); state.sessionId = null; await newSession(true); loadHistory(); toast('历史会话已清空'); }
      catch (e) { toast('清空失败：' + e.message, true); }
    };

    // 折叠面板
    $('#quickToggle').onclick = function () {
      var l = $('#quickList'), t = $('#quickTabs');
      var hide = !l.hidden;
      l.hidden = hide; t.hidden = hide;
      this.textContent = hide ? '展开' : '收起';
    };
    $('#paramToggle').onclick = function () {
      var b = $('#paramBody'); b.hidden = !b.hidden;
      this.textContent = b.hidden ? '展开' : '收起';
    };
    // v2.3：板子库降级为备用，默认收起
    var tplToggle = $('#tplToggle');
    if (tplToggle) tplToggle.onclick = function () {
      var b = $('#tplBody'); b.hidden = !b.hidden;
      this.textContent = b.hidden ? '展开' : '收起';
    };

    // 难度 / 风格 / 参数
    $$('#difficultyGroup .seg').forEach(function (b) {
      b.onclick = function () {
        $$('#difficultyGroup .seg').forEach(function (x) { x.classList.remove('active'); });
        b.classList.add('active'); state.difficulty = b.dataset.difficulty;
      };
    });
    $$('#styleGroup .style-opt').forEach(function (b) {
      b.onclick = function () { state.style = b.dataset.style; syncStyleUI(state.style); if (state.design) rerender(); };
    });
    $$('#stageStyles .mini-swatch').forEach(function (b) {
      b.onclick = function () { state.style = b.dataset.style; syncStyleUI(state.style); if (state.design) rerender(); };
    });
    $('#projectName').oninput = function () { state.projectName = this.value.trim(); };
    $('#forceOffline').onchange = function () { state.forceOffline = this.checked; toast(state.forceOffline ? '已切换为纯离线模板' : '已恢复自动模式'); };

    // 输入
    $('#sendBtn').onclick = function () { sendMessage($('#chatInput').value); };
    $('#chatInput').oninput = onInputChange;
    $('#chatInput').onkeydown = function (e) {
      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendMessage(this.value); }
    };
    $('#btnClearChat').onclick = function () { newSession(false); };
    $('#btnExportChat').onclick = function () {
      if (!state.messages.length) { toast('暂无对话可导出', true); return; }
      var md = '# EDA Agent 对话记录\n\n' + state.messages.map(function (m) {
        return '**' + (m.role === 'user' ? '我' : 'W') + '**：\n\n' + m.text;
      }).join('\n\n---\n\n');
      downloadBlob(md, 'EDA-Agent-对话记录.md', 'text/markdown');
      toast('对话已导出');
    };

    // 标签页
    $$('.tab').forEach(function (t) { t.onclick = function () { switchTab(t.dataset.tab); }; });

    // 舞台
    $('#zoomIn').onclick = function () { setZoom(state.zoom + 0.15); };
    $('#zoomOut').onclick = function () { setZoom(state.zoom - 0.15); };
    $('#zoomFit').onclick = resetView;
    $('#replayBtn').onclick = function () { if (state.svgText) playSvgAnimation(state.svgText); };
    $('#btnDownloadSvg').onclick = function () {
      if (!state.svgText) { toast('请先生成电路', true); return; }
      downloadBlob(state.svgText, 'EDA-Agent-原理图.svg', 'image/svg+xml');
      toast('SVG 已下载');
    };
    $('#btnFullscreen').onclick = function () {
      var el = $('#schematicStage');
      if (document.fullscreenElement) document.exitFullscreen();
      else if (el.requestFullscreen) el.requestFullscreen();
      else toast('当前环境不支持全屏', true);
    };
    var vp = $('#stageViewport');
    vp.addEventListener('wheel', function (e) {
      if (!state.svgText) return;
      e.preventDefault();
      setZoom(state.zoom + (e.deltaY < 0 ? 0.1 : -0.1));
    }, { passive: false });
    var dragging = false, sx = 0, sy = 0, ox = 0, oy = 0;
    vp.addEventListener('mousedown', function (e) {
      if (!state.svgText || e.button !== 0) return;
      dragging = true; sx = e.clientX; sy = e.clientY; ox = state.panX; oy = state.panY;
      vp.classList.add('dragging');
    });
    window.addEventListener('mousemove', function (e) {
      if (!dragging) return;
      state.panX = ox + (e.clientX - sx); state.panY = oy + (e.clientY - sy);
      applyTransform();
    });
    window.addEventListener('mouseup', function () { dragging = false; vp.classList.remove('dragging'); });

    // v3.0：评分卡片展开 / 折叠
    var evToggle = $('#evalToggle');
    if (evToggle) {
      evToggle.onclick = function () {
        var card = $('#evalCard');
        var detail = $('#evalDetail');
        var open = !card.classList.contains('open');
        card.classList.toggle('open', open);
        if (detail) detail.hidden = !open;
        evToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
      };
    }

    // v3.1：扣分明细点击 → 跳到对应标签页
    var evalDetail = $('#evalDetail');
    if (evalDetail) {
      evalDetail.addEventListener('click', function (e) {
        var li = e.target.closest ? e.target.closest('.ded-item') : null;
        if (!li) return;
        var tab = li.getAttribute('data-jump') || 'bom';
        switchTab(tab);
        var panel = $('#panel-' + tab);
        if (panel) { try { panel.scrollIntoView({ block: 'start', behavior: 'smooth' }); } catch (err) { /* ignore */ } }
      });
    }

    // v3.1：A/B 方案对比
    var cmpBtn = $('#btnCompare');
    if (cmpBtn) {
      cmpBtn.onclick = function () {
        if (state.compareOpen) {
          state.compareOpen = false;
          var p = $('#comparePanel');
          if (p) p.hidden = true;
          cmpBtn.classList.remove('active');
          return;
        }
        renderComparePanel(true);
        cmpBtn.classList.toggle('active', !!state.compareOpen);
      };
    }

    // v3.1：后台任务模式开关
    var asyncBtn = $('#btnAsync');
    if (asyncBtn) {
      asyncBtn.classList.toggle('active', !!state.asyncMode);
      asyncBtn.title = '开启后新建设计立即返回任务 ID，后台生成，可继续聊天';
      asyncBtn.onclick = function () {
        state.asyncMode = !state.asyncMode;
        asyncBtn.classList.toggle('active', state.asyncMode);
        toast(state.asyncMode
          ? '已开启后台任务模式：大设计不再阻塞界面'
          : '已切回同步模式：生成时会等待结果');
      };
    }

    // 结果工具条
    $$('#resultToolbar [data-export]').forEach(function (b) {
      b.onclick = function () { exportKind(b.dataset.export); };
    });
    $('#btnCopyMd').onclick = function () {
      if (!state.result) { toast('请先生成电路', true); return; }
      copyText(state.result.bom_md || '');
    };
    $('#btnOpenFolder').onclick = async function () {
      try {
        var d = await api('/api/open-folder', { method: 'POST', body: { path: state.result ? state.result.output_dir : '' } });
        toast('已打开：' + d.path);
      } catch (e) { toast('打开目录失败：' + e.message, true); }
    };
    $('#btnPrint').onclick = printPanel;
    $('#btnOpenKicad').onclick = openKicad;
    $('#btnFormatJson').onclick = function () {
      try { $('#jsonEditor').value = JSON.stringify(JSON.parse($('#jsonEditor').value), null, 2); toast('已格式化'); }
      catch (e) { toast('JSON 无效：' + e.message, true); }
    };
    $('#btnApplyJson').onclick = applyJson;

    // v3.5 批量绘图
    if ($('#btnBatch')) $('#btnBatch').onclick = function () { openDrawer('batchDrawer'); };
    if ($('#batchSubmit')) $('#batchSubmit').onclick = submitBatch;
    if ($('#batchCancel')) $('#batchCancel').onclick = cancelBatch;
    if ($('#batchExport')) $('#batchExport').onclick = exportBatch;
    if ($('#batchReport')) $('#batchReport').onclick = exportBatchReport;
    if ($('#batchRetry')) $('#batchRetry').onclick = retryFailed;
    if ($('#btnReport')) $('#btnReport').onclick = exportReport;
    if ($('#batchRefresh')) $('#batchRefresh').onclick = function () {
      if (batchState.id) showBatch(batchState.id); else loadBatchHistory();
    };

    // v3.3 管理台
    if ($('#btnAdmin')) $('#btnAdmin').onclick = function () { openDrawer('adminDrawer'); };
    $$('#adminTabs .admin-tab').forEach(function (b) {
      b.onclick = function () { adminTab(b.dataset.atab); };
    });
    if ($('#adminCreateUser')) $('#adminCreateUser').onclick = adminCreateUser;
    if ($('#adminPurgeTokens')) $('#adminPurgeTokens').onclick = adminPurgeTokens;
    if ($('#adminAuditSearch')) $('#adminAuditSearch').onclick = function () { loadAudit(0); };
    ['#adminAuditUser', '#adminAuditKeyword'].forEach(function (sel) {
      var el = $(sel);
      if (el) el.onkeydown = function (e) { if (e.key === 'Enter') loadAudit(0); };
    });
    if ($('#adminAuditSince')) $('#adminAuditSince').onchange = function () { loadAudit(0); };
    if ($('#adminAuditAction')) $('#adminAuditAction').onchange = function () { loadAudit(0); };

    // v3.2 账号：登录 / 引导 / 改密 / 鉴权开关
    if ($('#authLoginForm')) $('#authLoginForm').onsubmit = doLogin;
    if ($('#authBootstrapForm')) $('#authBootstrapForm').onsubmit = doBootstrap;
    if ($('#authToBootstrap')) $('#authToBootstrap').onclick = function (e) {
      e.preventDefault(); authShowMode('bootstrap'); $('#bootUser').focus();
    };
    if ($('#bootBack')) $('#bootBack').onclick = function (e) {
      e.preventDefault(); authShowMode('login');
    };
    if ($('#wsLoginBtn')) $('#wsLoginBtn').onclick = function () { showAuthOverlay(''); };
    if ($('#wsLogoutBtn')) $('#wsLogoutBtn').onclick = doLogout;
    if ($('#wsPasswordBtn')) $('#wsPasswordBtn').onclick = changePassword;
    if ($('#wsAuthToggle')) $('#wsAuthToggle').onclick = toggleAuthEnabled;

    // v3.1 工作台：项目包 / 分享 / 同步
    var wsBtn = $('#btnWorkspace');
    if (wsBtn) wsBtn.onclick = function () { openDrawer('workspaceDrawer'); };
    var wsUserSave = $('#wsUserSave');
    if (wsUserSave) {
      wsUserSave.onclick = function () {
        var v = ($('#wsUser').value || '').trim();
        try {
          if (v) localStorage.setItem('eda_user', v); else localStorage.removeItem('eda_user');
        } catch (e) { /* ignore */ }
        toast(v ? '已切换到使用者：' + v : '已恢复本机默认使用者');
        loadWorkspace();
      };
    }
    var wsProv = $('#wsProvider');
    if (wsProv) wsProv.onchange = wsToggleProviderBox;
    if ($('#wsSave')) $('#wsSave').onclick = wsSaveSettings;
    if ($('#wsPush')) $('#wsPush').onclick = function () { wsSync('push'); };
    if ($('#wsPull')) $('#wsPull').onclick = function () { wsSync('pull'); };
    if ($('#wsExport')) $('#wsExport').onclick = wsExport;
    if ($('#wsShare')) $('#wsShare').onclick = wsShare;
    if ($('#wsImportBtn')) $('#wsImportBtn').onclick = wsImportFile;
    if ($('#wsMetricsRefresh')) $('#wsMetricsRefresh').onclick = loadMetrics;
    if ($('#wsBackupExport')) $('#wsBackupExport').onclick = doBackupExport;
    if ($('#wsBackupImportBtn')) $('#wsBackupImportBtn').onclick = pickBackupFile;
    var bkIn = $('#wsBackupImportFile');
    if (bkIn) bkIn.onchange = function () { doBackupImport(this.files[0]); };
    var wsIn = $('#wsImportFile');
    if (wsIn) wsIn.onchange = function () { wsImport(this.files[0]); };

    // 设置
    $('#btnSaveSettings').onclick = saveSettings;
    $('#setAutoPreview').onchange = function () { state.autoPreview = this.checked; };
    $('#setDarkTheme').onchange = function () { applyTheme(this.checked ? 'dark' : 'light'); };

    // KiCad 集成
    $('#btnSaveKicad').onclick = function () { saveKicadPath($('#setKicadPath').value.trim()); };
    $('#btnDetectKicad').onclick = function () { loadKicad(true); toast('已重新自动探测'); };
    $('#btnClearKicad').onclick = function () { $('#setKicadPath').value = ''; saveKicadPath(''); };
    $('#btnBrowseKicad').onclick = browseKicad;
    $('#btnToggleKicadDiag').onclick = function () {
      var d = $('#kicadDiag');
      d.hidden = !d.hidden;
      this.textContent = d.hidden ? '查看探测诊断' : '收起探测诊断';
    };

    // 键盘快捷键
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { closeDrawers(); return; }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); $('#chatInput').focus(); }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'n') { e.preventDefault(); newSession(false); }
    });
  }

  /* ------------------------------------------------------------- 启动 */
  async function init() {
    applyTheme(state.theme);
    bind();
    initVoice();
    loadStatus();

    // v3.2：先确认登录态，没登录就挡住界面（公开数据仍可在背后加载）
    await refreshAuthStatus();
    if (state.authEnabled && !state.authUser) showAuthOverlay('');

    try {
      var caps = await api('/api/capabilities');
      state.capabilities = caps;
      state.templates = caps.templates || [];
      state.templateCats = caps.template_categories || [];
      renderQuick();
      renderTemplates();
      renderHelp();
      addMessage('assistant', caps.greeting || '你好，我是 W，你的电路设计助手。', { actions: false });
      renderSuggestions(['做一个 5V 转 3.3V 的 LDO 稳压电路', '设计一个 LED 闪烁最小系统', '查看帮助']);
    } catch (e) {
      addMessage('assistant', '服务连接失败：' + e.message, { actions: false });
      toast('无法连接本地服务', true);
    }

    // 桌面端体验：自动恢复上一次的设计会话
    try {
      var h = await api('/api/history');
      var last = h.current_id ? h.sessions.filter(function (s) { return s.id === h.current_id && s.has_design; })[0] : null;
      if (last) {
        var d = await api('/api/history/activate', { method: 'POST', body: { session_id: last.id } });
        state.sessionId = last.id;
        clearMessages();
        (d.session.turns || []).slice(-12).forEach(function (t) { addMessage(t.role, t.text, { actions: false }); });
        if (d.result) { renderResult(d.result); $('#resultPanel').hidden = false; }
        toast('已恢复上次的设计会话');
      }
    } catch (e) { /* 恢复失败不影响使用 */ }

    // v3.1：深链接 —— #workspace / #history / #settings / #help 可直接打开对应抽屉
    var deep = (location.hash || '').replace('#', '');
    var deepMap = { workspace: 'workspaceDrawer', history: 'historyDrawer',
      settings: 'settingsDrawer', help: 'helpDrawer', library: 'libraryDrawer',
      admin: 'adminDrawer', batch: 'batchDrawer' };
    if (deepMap[deep]) openDrawer(deepMap[deep]);
    // 支持 #admin:tokens / #admin:audit 直达子标签
    if (deep.indexOf('admin:') === 0) {
      openDrawer('adminDrawer');
      var sub = deep.split(':')[1] || 'users';
      if (['users', 'tokens', 'audit'].indexOf(sub) >= 0) adminTab(sub);
    }

    $('#chatInput').focus();
  }

  document.addEventListener('DOMContentLoaded', init);
})();

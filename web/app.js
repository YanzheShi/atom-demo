/* Atoms-Demo 前端：三栏 + SSE 事件驱动，无构建、无框架 */
(() => {
  const S = {
    sessions: [], presets: [], sid: null, meta: null,
    turns: [], tab: 'preview', version: 0, filter: '',
    es: null, busy: false, lastError: '', pendingTurn: 0,
    files: [], file: null, tabs: [], expanded: new Set(), treeFilter: '',
    att: [], open: new Set(), pub: null, lintMap: {},
  };

  const STAGE_NAME = { analyze: '需求分析', plan: '方案规划', code: '代码生成', preview: '渲染预览' };
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

  // ---------- utils ----------
  const fmtClock = (ts) => {
    if (!ts) return '';
    const d = new Date(ts * 1000);
    const p = (n) => String(n).padStart(2, '0');
    return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
  };
  const fmtDur = (s) => {
    if (s == null || s === '' || isNaN(s)) return '';
    return s >= 60 ? `${(s / 60).toFixed(1)} min` : `${Number(s).toFixed(1)} s`;
  };
  const fmtAgo = (ts) => {
    if (!ts) return '';
    const d = new Date(ts * 1000);
    const p = (n) => String(n).padStart(2, '0');
    return `${p(d.getHours())}:${p(d.getMinutes())}`;
  };

  async function api(path, { method = 'GET', body } = {}) {
    const isForm = typeof FormData !== 'undefined' && body instanceof FormData;
    const r = await fetch(path, {
      method,
      headers: body && !isForm ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? (isForm ? body : JSON.stringify(body)) : undefined,
    });
    if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
    return r.headers.get('content-type')?.includes('json') ? r.json() : r;
  }

  // ---------- 首页 / 工作页 ----------
  async function loadSessions() {
    const d = await api('/api/sessions');
    S.sessions = d.sessions || [];
    S.presets = d.presets || [];
    renderRecent();
    renderPresets();
  }

  function renderRecent() {
    const box = $('recentList');
    if (!box) return;
    const total = S.sessions.length;
    $('recentCount').textContent = total ? `共 ${total} 个` : '';
    if (!total) {
      box.innerHTML = '<div class="recent-empty">还没有项目，在上面说一句需求就开始了。</div>';
      return;
    }
    box.innerHTML = S.sessions.map((s) => `
      <div class="recent-item ${s.id === S.sid ? 'active' : ''}" data-sid="${s.id}"
           title="${esc(s.title || '新会话')}${s.turns ? ' · ' + s.turns + ' 轮' : ''}">
        <div class="rt"><b>${esc(s.title || '新会话')}</b>${s.versions ? `<span class="vtag">v${s.versions}</span>` : ''}<button
          class="rt-del" data-del="${s.id}" title="删除这个会话" aria-label="删除">×</button></div>
      </div>`).join('');
  }

  // ---------- 侧栏折叠 ----------
  const RAIL_KEY = 'atoms.railCollapsed';

  function railPref() {
    try {
      const v = localStorage.getItem(RAIL_KEY);
      return v === null ? null : v === '1';
    } catch (_) { return null; }
  }

  function applyRail(mode) {
    const pref = railPref();
    const collapsed = pref === null ? mode === 'work' : pref;
    const app = $('app');
    if (app) app.classList.toggle('rail-collapsed', collapsed);
    const btn = $('railToggle');
    if (btn) btn.textContent = collapsed ? '»' : '«';
    if ($('navHome')) $('navHome').classList.toggle('active', mode === 'home');
  }

  function showHome() {
    $('homeView').hidden = false;
    $('workView').hidden = true;
    if (S.es) { S.es.close(); S.es = null; }
    S.sid = null;
    applyRail('home');
    renderRecent();
    setTimeout(() => { if ($('homeInput')) $('homeInput').focus(); }, 80);
  }

  async function enterSession(sid, silent) {
    $('homeView').hidden = true;
    $('workView').hidden = false;
    applyRail('work');
    try { history.replaceState(null, '', `#/s/${sid}`); } catch (_) {}
    await select(sid, silent);
  }

  function renderRecentSessionsOnly() { renderRecent(); }

  function renderPresets() {
    const box = $('homePresets');
    if (box) {
      box.innerHTML = (S.presets || []).map((p) => `<button class="preset" data-preset="${esc(p)}">${esc(p)}</button>`).join('');
    }
    const old = $('presets');
    if (old) old.innerHTML = (S.presets || []).map((p) => `<button class="preset" data-preset="${esc(p)}">${esc(p)}</button>`).join('');
  }

  // 首页直接开工：建会话 → 进工作页 → 发第一轮
  async function startFromHome() {
    const input = $('homeInput');
    const prompt = (input.value || '').trim();
    if (!prompt) { input.focus(); return; }
    const pending = S.att.slice();   // 附件先留在本地，进入会话后再上传
    input.value = '';
    input.style.height = 'auto';
    const meta = await api('/api/sessions', { method: 'POST', body: { title: '新会话' } });
    await loadSessions();
    await enterSession(meta.id, true);
    S.att = pending;
    renderAttach();
    $('promptInput').value = prompt;
    await send(prompt);
  }

  // ---------- 线程渲染 ----------
  function stageRow(t, key) {
    const st = t.stages?.[key];
    if (!st) return '';
    // 生成早就完了、只是还没人打开过预览：别一直挂着「进行中」
    const waiting = key === 'preview' && t.status === 'done' && st.done == null;
    const running = st.start != null && st.done == null && !waiting;
    const ts = st.start;
    // 预览阶段的 done 是"渲染结束的绝对秒"，直接减 start 会受两端基准不同的影响；
    // 探针已经给了真实渲染毫秒数，优先用它
    let dur = st.done != null ? (st.done - (st.start || 0)) : null;
    if (key === 'preview' && st.render_ms != null) dur = st.render_ms / 1000;
    if (dur != null) dur = Math.max(0, dur);
    // 后台标签页会把探针计时拉成几分钟，这种假值宁可不显示
    if (key === 'preview' && dur != null && dur > 20) dur = null;
    let du;
    if (waiting) du = '待预览';
    else if (running) du = st.live != null ? fmtDur(st.live) + '…' : '进行中…';
    else du = fmtDur(dur) || '—';
    return `<div class="tl-row ${running ? 'run' : 'done'}">
      <span class="nm">${STAGE_NAME[key]}</span>
      <span class="tm">${fmtClock(t.startedAt + (ts || 0))}</span>
      <span class="du">${du}</span>
    </div>`;
  }

  function stageBlock(t, key) {
    const st = t.stages?.[key];
    if (!st || !st.text) return '';
    return `<details class="stage" open><summary>${STAGE_NAME[key]}</summary>
      <div class="body">${esc(st.text)}</div></details>`;
  }

  // ---------- 工具调用卡片 ----------
  const ACT = {
    read_file: { t: '读取文件', ic: '◧' },
    write_file: { t: '写入文件', ic: '✎' },
    edit_file: { t: '编辑文件', ic: '✎' },
    bash: { t: '在终端中运行命令', ic: '▶' },
    shot_web: { t: '可视化检查', ic: '▣' },
    view_image: { t: '查看图片', ic: '◨' },
    list_dir: { t: '浏览目录', ic: '▤' },
    glob: { t: '搜索文件', ic: '⌕' },
    grep: { t: '搜索内容', ic: '⌕' },
  };

  function resultOk(text) {
    if (!text) return true;
    if (/REJECTED|Traceback|Error:|错误/i.test(text)) return false;
    const m = text.match(/exit_code:\s*(-?\d+)/);
    if (m) return Number(m[1]) === 0;
    if (/^\s*(失败|error)/i.test(text)) return false;
    return true;
  }

  function callTarget(c) {
    const s = `${c.args || ''} ${c.r || ''}`;
    const p = s.match(/'path':\s*'([^']+)'/);
    if (p) return p[1].split(/[\\/]/).pop();
    const m = s.match(/[\w./\\-]+\.(html|css|js|ts|tsx|jsx|json|md|txt|py|yml|yaml)/i);
    if (m) return m[0].split(/[\\/]/).pop();
    if (c.name === 'bash') {
      const first = (c.args || '').split('\n')[0].trim();
      return first.length > 34 ? first.slice(0, 34) + '…' : first;
    }
    return '';
  }

  // 引擎的 args 是 python 的 dict repr，直接展示太脏，抽成人话
  function prettyArgs(c) {
    const a = (c.args || '').trim();
    const p = a.match(/['"]path['"]:\s*['"]([^'"]+)['"]/);
    if (p) {
      const edits = (a.match(/'edits'/g) || []).length;
      return `${p[1]}${edits ? `（${edits} 处替换）` : ''}`;
    }
    if (/['"]content['"]/.test(a)) return '（整篇内容，已写入）';
    const cmd = a.match(/['"]command['"]:\s*['"]([\s\S]*?)['"],?\s*\}?$/);
    if (cmd) return cmd[1].replace(/\\n/g, '\n');
    return a.length > 200 ? a.slice(0, 200) + '…' : a;
  }

  function callMeta(c) {
    const bits = [];
    const w = (c.r || '').match(/wrote (\d+) bytes/);
    const rd = (c.r || '').match(/(\d+) lines?/);
    if (w) bits.push((Number(w[1]) / 1024).toFixed(1) + 'KB');
    else if (rd) bits.push(rd[1] + ' 行');
    if (c.ms != null && c.ms >= 5) bits.push(c.ms < 1000 ? c.ms + 'ms' : (c.ms / 1000).toFixed(1) + 's');
    return bits.join(' · ');
  }

  function groupTimeline(items) {
    const out = [];
    for (const it of items) {
      const last = out[out.length - 1];
      if (it.k === 'call' && last && last.k === 'grp' && last.name === it.name) last.items.push(it);
      else if (it.k === 'call') out.push({ k: 'grp', name: it.name, items: [it] });
      else out.push(it);
    }
    return out;
  }

  function renderCards(t) {
    const items = (t.timeline || (t.tools || []).map((x) => ({ k: 'call', name: x.name, args: x.args, r: '', ok: true, ms: null })))
      .filter((x) => !(x.k === 'call' && x.name === 'stop'));   // 收尾动作不占卡片
    if (!items.length) return '';
    const grps = groupTimeline(items).slice(-70);
    const lastIdx = grps.length - 1;
    const html = grps.map((g, i) => {
      if (g.k === 'say') return `<div class="say">${esc(g.t)}</div>`;

      const act = ACT[g.name] || { t: g.name, ic: '·' };
      const n = g.items.length;
      const live = t.status === 'running';
      const running = live && g.items[n - 1].ms == null;
      const ok = g.items.every((x) => x.ok);
      const ms = g.items.reduce((a, x) => a + (x.ms || 0), 0);
      const metas = callMeta({ ...g.items[n - 1], ms: n === 1 ? g.items[0].ms : ms });
      const key = `${t.n}:${i}`;
      const open = OPEN_ALL || S.open.has(key) || (running && i === lastIdx);
      const slots = g.items.map((x) => {
        const target = callTarget(x);
        const pa = prettyArgs(x);
        return `<div class="slot">
          <div class="slot-h">${target ? `<span class="slot-f">${esc(target)}</span>` : ''}${callMeta(x) ? `<span class="slot-m">${esc(callMeta(x))}</span>` : ''}</div>
          ${pa && pa !== target ? `<pre class="slot-a">${esc(pa)}</pre>` : ''}
          ${x.r ? `<pre class="slot-o">${esc(x.r)}</pre>` : ''}
        </div>`;
      }).join('');
      return `<div class="call-grp ${open ? 'open' : ''} ${ok ? '' : 'bad'}" data-key="${key}">
        <div class="call-head">
          <span class="call-ic">${act.ic}</span>
          <span class="call-t">${esc(act.t)}</span>
          <span class="call-f">${n > 1 ? `显示 ${n} 个更多` : esc(callTarget(g.items[0]))}</span>
          <span class="call-mm">${esc(metas)}</span>
          <span class="call-dot ${running ? 'run' : ok ? 'ok' : 'err'}"></span>
        </div>
        <div class="call-body">${slots}</div>
      </div>`;
    }).join('');
    return `<div class="cards">${html}</div>`;
  }

  // 生成完了得有一句明白话：勾 + 版本号 + 用时 + 去哪看，别让人自己找
  function finishBlock(t) {
    if (t.status !== 'done' || !t.version) return '';
    const dur = t.elapsed != null ? `，用时 ${fmtDur(t.elapsed)}` : '';
    const note = (t.output || '').trim();
    return `<div class="finish">
      <div class="finish-main">
        <span class="finish-ic">✓</span>
        <span class="finish-txt">已完成 · <b>V${t.version}</b> 已生成${dur}，右边预览可以直接用</span>
        <button class="act solid" data-act="view" data-v="${t.version}">去右边看</button>
      </div>
      ${note ? `<details class="finish-note"><summary>看看它做了什么</summary><div class="body">${esc(note)}</div></details>` : ''}
    </div>`;
  }

  let doneTimer = null;
  function flashDone(v) {
    const el = $('doneToast');
    if (el) {
      $('doneToastText').textContent = `已完成 · V${v} 已就绪`;
      el.hidden = false;
      void el.offsetWidth;          // 先落一帧，过渡才有起点
      el.classList.add('show');
      clearTimeout(doneTimer);
      doneTimer = setTimeout(() => {
        el.classList.remove('show');
        setTimeout(() => { el.hidden = true; }, 320);
      }, 3200);
    }
    // 输入框上方常驻一条，滚到别处也知道做完了
    const bar = $('doneBar');
    if (bar) {
      $('doneBarText').textContent = `V${v} 已完成`;
      bar.hidden = false;
    }
  }

  function renderTurn(t) {
    const pending = !t.version;
    const timeline = ['analyze', 'plan', 'code', 'preview'].map((k) => stageRow(t, k)).join('');
    const err = t.error ? `<div class="turn-err">${esc(t.error)}</div>` : '';
    const running = t.status === 'running';
    return `
    <div class="turn ${t.status === 'failed' ? 'failed' : ''}" data-turn="${t.n}">
      <div class="turn-head">
        <span class="vchip ${pending ? 'pending' : ''}">${pending ? 'V…' : 'V' + t.version}</span>
        <span class="turn-title">${esc((t.prompt || '').slice(0, 40))}</span>
        <span class="turn-time">${fmtClock(t.startedAt)}</span>
      </div>
      <div class="actions">
        <button class="act" data-act="toggle">收起详情</button>
        <button class="act" data-act="view" data-v="${t.version || 0}">在预览中查看</button>
        <button class="act" data-act="copy" data-v="${t.version || 0}">复制代码</button>
        <button class="act" data-act="download">下载</button>
      </div>
      <div class="section">
        <div class="section-label">需求</div>
        <div class="demand">${esc(t.prompt)}</div>
      </div>
      <div class="section">
        <div class="section-label">生成过程</div>
        <div class="timeline">${timeline || '<div class="tl-row"><span class="tm">等待开始…</span></div>'}</div>
      </div>
      ${stageBlock(t, 'analyze')}
      ${stageBlock(t, 'plan')}
      ${renderCards(t)}
      ${err}
      ${running ? `<div class="section status"><span class="pulse"></span><span>${statusText(t)}</span></div>` : finishBlock(t)}
    </div>`;
  }

  function statusText(t) {
    const st = t.stages || {};
    if (st.preview?.start != null && st.preview?.done == null) return '页面已生成，正在渲染预览…';
    if (st.code?.start != null && st.code?.done == null) return 'Agent 正在写代码…';
    if (st.plan?.done != null) return '正在生成代码…';
    return '正在分析需求…';
  }

  // 每轮单独一个容器，只有内容变了才重写。生成期间 SSE 一秒几十个事件，
  // 整段 innerHTML 重建会把主线程打满，右边 iframe 的动画跟着掉帧。
  function renderThread() {
    const box = $('thread');
    if (box.dataset.sid !== (S.sid || '')) { box.innerHTML = ''; box.dataset.sid = S.sid || ''; }
    if (!S.turns.length) {
      box.innerHTML = `
      <div class="empty">
        <div class="empty-badge">◈</div>
        <h3>说一句人话，生成一个网页</h3>
        <p>描述你想要的页面，Agent 会分析需求、规划方案、写代码，右边实时预览。</p>
        <div class="presets">${(S.presets || []).map((p) => `<button class="preset" data-preset="${esc(p)}">${esc(p)}</button>`).join('')}</div>
      </div>`;
      return;
    }
    if (box.querySelector('.empty')) box.innerHTML = '';
    const alive = new Set();
    S.turns.forEach((t) => {
      const n = String(t.n);
      alive.add(n);
      let wrap = box.querySelector(`.turn-block[data-n="${n}"]`);
      if (!wrap) {
        wrap = document.createElement('div');
        wrap.className = 'turn-block';
        wrap.dataset.n = n;
        box.appendChild(wrap);
      }
      const html = `<div class="bubble-row"><div class="bubble">${esc(t.prompt)}</div></div>${renderTurn(t)}`;
      if (wrap._h !== html) { wrap.innerHTML = html; wrap._h = html; }
    });
    box.querySelectorAll('.turn-block').forEach((el) => { if (!alive.has(el.dataset.n)) el.remove(); });
  }

  // 一帧最多画一次；顺手决定要不要跟到底部（用户往上翻的时候别抢滚动条）
  let _paint = false;
  function scheduleRender() {
    if (_paint) return;
    const box = $('thread');
    const follow = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
    _paint = true;
    requestAnimationFrame(() => {
      _paint = false;
      renderThread(); renderStepper(); renderRight();
      if (follow) box.scrollTop = box.scrollHeight;
    });
  }

  function renderStepper() {
    const t = S.turns[S.turns.length - 1];
    document.querySelectorAll('.step').forEach((el) => {
      const k = el.dataset.stage;
      el.classList.remove('active', 'done');
      if (!t) return;
      const st = t.stages?.[k];
      if (!st) return;
      if (st.done != null) el.classList.add('done');
      else el.classList.add('active');
    });
  }

  function renderRight() {
    const t = [...S.turns].reverse().find((x) => x.version);
    const versions = [...new Set(S.turns.filter((x) => x.version).map((x) => x.version))].sort((a, b) => a - b);
    const chip = $('versionChip');
    if (!versions.length) { chip.hidden = true; chip._sig = ''; }
    else {
      chip.hidden = false;
      const sig = versions.join(',');
      if (chip._sig !== sig) {
        chip._sig = sig;
        chip.innerHTML = `<select id="versionSelect">${versions.map((v) =>
          `<option value="${v}">V${v}</option>`).join('')}</select>`;
        $('versionSelect').onchange = (e) => switchVersion(Number(e.target.value));
      }
      const sel = $('versionSelect');
      if (sel && versions.includes(S.version) && sel.value !== String(S.version)) sel.value = String(S.version);
    }
    $('frameTitle').textContent = t ? `${(t.prompt || '').slice(0, 22)}` : '未生成';
  }

  // ---------- 预览 ----------
  function previewUrl(sid, v) {
    const base = S.previewBase || '';
    return `${base}/p/${sid}/v${v}/index.html`;
  }

  function setPreview(sid, v) {
    if (!sid || !v) return;
    S.version = v;
    const mask = $('frameMask');
    mask.classList.remove('hide');
    $('maskSpinner').hidden = false;
    $('maskText').textContent = `正在加载 V${v} …`;
    S.lastError = '';
    $('errBar').hidden = true;
    renderLint();
    loadLint(sid, v);
    $('previewFrame').src = previewUrl(sid, v) + '?t=' + Date.now();
    renderRight();
  }

  // 静态检查：外链资源、框架没引入这类问题，白屏之前就该说清楚
  function renderLint() {
    const bar = $('lintBar');
    // 红条与琥珀条都贴顶，运行时错误优先，别叠在一起互相盖
    if (S.lastError) { bar.hidden = true; return; }
    const box = S.lintMap[S.version];
    if (!box) { bar.hidden = true; return; }
    const items = box.items || [];
    const errs = items.filter((x) => x.level === 'error');
    const warns = items.filter((x) => x.level === 'warn');
    if (!errs.length && !warns.length) { bar.hidden = true; return; }
    bar.hidden = false;
    bar.classList.toggle('warn-only', !errs.length);
    $('lintText').textContent = errs.length
      ? (box.headline || errs[0].msg)
      : `提示：${warns[0].msg}`;
    $('lintFixBtn').hidden = !errs.length;
  }

  async function loadLint(sid, v) {
    if (!sid || !v) return;
    if (S.lintMap[v] && S.lintMap[v].loaded) { renderLint(); return; }
    try {
      const res = await api(`/api/sessions/${sid}/versions/${v}/lint`);
      S.lintMap[v] = { ...res, loaded: true };
    } catch (_) {
      S.lintMap[v] = { items: [], loaded: true };
    }
    if (S.version === v) renderLint();
  }

  function switchVersion(v) {
    setPreview(S.sid, v);
    if (S.tab === 'source') loadSource(v);
  }

  // ---------- 源码面板 ----------
  // 文件类型 → 图标 + 配色类（对齐 IDE 的观感）
  const EXT = {
    html: { icon: '<>', cls: 'fl-html' },
    css: { icon: '#', cls: 'fl-css' },
    js: { icon: 'JS', cls: 'fl-js' },
    ts: { icon: 'TS', cls: 'fl-ts' },
    json: { icon: '{}', cls: 'fl-json' },
    md: { icon: 'M', cls: 'fl-md' },
    svg: { icon: '<>', cls: 'fl-html' },
    txt: { icon: '·', cls: 'fl-txt' },
  };
  const fileIcon = (lang) => EXT[lang] || EXT.txt;

  function buildTree(files) {
    const root = { path: '', dirs: new Map(), files: [] };
    for (const f of files) {
      const parts = f.name.split('/');
      let cur = root;
      for (let i = 0; i < parts.length - 1; i++) {
        const seg = parts[i];
        if (!cur.dirs.has(seg)) {
          cur.dirs.set(seg, { name: seg, path: parts.slice(0, i + 1).join('/'), dirs: new Map(), files: [] });
        }
        cur = cur.dirs.get(seg);
      }
      cur.files.push(f);
    }
    return root;
  }

  function renderTree() {
    const kw = S.treeFilter.trim().toLowerCase();
    const files = kw ? S.files.filter((f) => f.name.toLowerCase().includes(kw)) : S.files;
    const root = buildTree(files);
    const rows = [];
    const pad = (d) => `padding-left:${6 + d * 13}px`;

    const walk = (node, depth) => {
      const dirs = [...node.dirs.values()].sort((a, b) => a.name.localeCompare(b.name));
      for (const d of dirs) {
        const open = kw ? true : S.expanded.has(d.path);
        rows.push(`<div class="ft-row ft-dir" data-dir="${esc(d.path)}" style="${pad(depth)}">
          <span class="chev ${open ? 'open' : ''}">▸</span>
          <span class="ft-ic fl-dir">▣</span>
          <span class="ft-name">${esc(d.name)}</span></div>`);
        if (open) walk(d, depth + 1);
      }
      const fs = node.files.slice().sort((a, b) => a.name.localeCompare(b.name));
      for (const f of fs) {
        const ic = fileIcon(f.lang);
        const base = f.name.split('/').pop();
        rows.push(`<div class="ft-row ft-file ${f.name === S.file ? 'active' : ''}"
          data-file="${esc(f.name)}" data-lang="${f.lang}" style="${pad(depth)}">
          <span class="chev ghost"></span>
          <span class="ft-ic ${ic.cls}">${ic.icon}</span>
          <span class="ft-name">${esc(base)}</span>
          <span class="ft-size">${f.size > 1024 ? (f.size / 1024).toFixed(1) + 'K' : f.size + 'B'}</span>
        </div>`);
      }
    };
    walk(root, 0);
    $('fileTree').innerHTML = rows.join('') || '<div class="ft-empty">没有文件</div>';
  }

  function renderTabs() {
    $('srcTabs').innerHTML = S.tabs.map((n) => {
      const f = S.files.find((x) => x.name === n);
      const ic = fileIcon(f?.lang);
      return `<div class="src-tab ${n === S.file ? 'active' : ''}" data-file="${esc(n)}">
        <span class="ft-ic ${ic.cls}">${ic.icon}</span>
        <span class="tab-nm">${esc(n.split('/').pop())}</span>
        <span class="tab-x" data-close="${esc(n)}">×</span>
      </div>`;
    }).join('');
  }

  // 极简着色：先按注释/字符串切段，再对剩余的纯文本上关键词色，避免匹配到自己插入的 span
  const escHtml = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

  function kwPaint(text, words) {
    return escHtml(text).replace(new RegExp(`\\b(${words.join('|')})\\b`, 'g'), '<span class="k">$1</span>');
  }

  function hl(line, lang) {
    if (lang === 'js' || lang === 'ts' || lang === 'tsx' || lang === 'jsx') {
      let out = '', last = 0;
      const re = /(\/\/[^\n]*)|('(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|`(?:\\.|[^`\\])*`)/g;
      let m;
      while ((m = re.exec(line))) {
        out += kwPaint(line.slice(last, m.index), ['const', 'let', 'var', 'function', 'return', 'if', 'else', 'for', 'while', 'new', 'class', 'import', 'export', 'await', 'async', 'try', 'catch']);
        out += m[1] ? `<span class="c">${escHtml(m[1])}</span>` : `<span class="s">${escHtml(m[2])}</span>`;
        last = re.lastIndex;
      }
      return out + kwPaint(line.slice(last), ['const', 'let', 'var', 'function', 'return', 'if', 'else', 'for', 'while', 'new', 'class', 'import', 'export', 'await', 'async', 'try', 'catch']);
    }
    if (lang === 'css') {
      return escHtml(line)
        .replace(/(\/\*.*?\*\/)/g, '<span class="c">$1</span>')
        .replace(/(#[0-9a-fA-F]{3,8})\b/g, '<span class="num">$1</span>')
        .replace(/(--[\w-]+)/g, '<span class="v">$1</span>');
    }
    if (lang === 'html' || lang === 'svg') {
      return escHtml(line)
        .replace(/(&lt;!--.*?--&gt;)/g, '<span class="c">$1</span>')
        .replace(/(&lt;\/?)([a-zA-Z][\w-]*)/g, '$1<span class="k">$2</span>')
        .replace(/([a-zA-Z-]+)=(&quot;.*?&quot;|&#39;.*?&#39;)/g, '<span class="a">$1</span>=<span class="s">$2</span>');
    }
    return escHtml(line);
  }

  function renderCode(text, lang) {
    const lines = text.split('\n');
    $('codeView').innerHTML = lines.map((ln, i) =>
      `<div class="ln"><span class="ln-num">${i + 1}</span><span class="t">${hl(ln, lang) || '&nbsp;'}</span></div>`
    ).join('');
  }

  async function loadFiles(v) {
    try {
      const d = await api(`/api/sessions/${S.sid}/versions/${v}/files`);
      S.files = d.files || [];
      // 默认展开全部目录，首屏就能看到项目全貌
      S.expanded = new Set();
      S.files.forEach((f) => {
        const parts = f.name.split('/');
        for (let i = 1; i < parts.length; i++) S.expanded.add(parts.slice(0, i).join('/'));
      });
      renderTree();
    } catch (_) {
      S.files = [];
      $('fileTree').innerHTML = '<div class="ft-empty">没有文件</div>';
    }
  }

  async function openFile(name) {
    S.file = name;
    if (!S.tabs.includes(name)) S.tabs.push(name);
    renderTabs();
    renderTree();
    $('srcPath').textContent = name;
    try {
      const d = await api(`/api/sessions/${S.sid}/versions/${S.version}/source?name=${encodeURIComponent(name)}`);
      $('srcMeta').textContent = `${d.lines} 行`;
      const lang = S.files.find((f) => f.name === name)?.lang || 'txt';
      renderCode(d.text, lang);
    } catch (e) {
      $('codeView').textContent = '读取失败：' + e.message;
    }
  }

  function closeTab(name) {
    const i = S.tabs.indexOf(name);
    if (i < 0) return;
    S.tabs.splice(i, 1);
    const wasActive = S.file === name;
    if (wasActive) S.file = S.tabs[Math.max(0, i - 1)] || null;
    renderTabs();
    renderTree();
    if (wasActive) {
      if (S.file) openFile(S.file);
      else { $('srcPath').textContent = '—'; $('srcMeta').textContent = ''; $('codeView').innerHTML = ''; }
    }
  }

  async function loadSource(v) {
    S.version = v;
    S.file = null;
    S.tabs = [];
    await loadFiles(v);
    const first = S.files.find((f) => f.name === 'index.html')?.name || S.files[0]?.name;
    if (first) openFile(first);
    else { renderTabs(); $('codeView').innerHTML = '<span style="color:#4a5a75;padding:16px;display:block">这个版本还没有产物</span>'; }
  }

  function setTab(tab) {
    S.tab = tab;
    document.querySelectorAll('.tab').forEach((b) => b.classList.toggle('active', b.dataset.tab === tab));
    const isSrc = tab === 'source';
    document.querySelector('.frame-wrap').style.display = isSrc ? 'none' : '';
    $('sourceWrap').hidden = !isSrc;
    if (isSrc && S.version) loadSource(S.version);
  }

  // ---------- SSE ----------
  const NO_SSE = new URLSearchParams(location.search).has('no_sse');  // 截图/离线演示用
  const OPEN_ALL = new URLSearchParams(location.search).has('open');  // 截图/演示用：卡片全展开
  function connect(sid) {
    if (NO_SSE) return;
    if (S.es) { S.es.close(); S.es = null; }
    const es = new EventSource(`/api/sessions/${sid}/stream`);
    S.es = es;
    es.onmessage = (e) => {
      try { handle(JSON.parse(e.data)); } catch (_) { }
    };
    es.onerror = () => { /* 浏览器会自动重连 */ };
  }

  function turnOf(n) {
    let t = S.turns.find((x) => x.n === n);
    if (!t) {
      t = { n, prompt: '', status: 'running', version: 0, stages: {}, tools: [], startedAt: Date.now() / 1000 };
      S.turns.push(t);
      S.turns.sort((a, b) => a.n - b.n);
    }
    return t;
  }

  // 顶栏的「N 轮 · vM」要跟着 SSE 走，不然新生成一轮后还停在旧数字
  function syncMeta() {
    const n = S.turns.length;
    const v = S.turns.filter((t) => t.version).length;
    $('midSub').textContent = `${n} 轮 · v${v}`;
  }

  function handle(evt) {
    if (!evt || !evt.turn) return;
    const t = turnOf(evt.turn);
    switch (evt.type) {
      case 'turn':
        if (evt.state === 'start') { t.status = 'running'; t.prompt = evt.prompt || t.prompt; t.startedAt = evt.ts; $('doneBar').hidden = true; }
        if (evt.state === 'done') {
          t.status = 'done'; t.version = evt.version || t.version;
          t.elapsed = evt.elapsed != null ? evt.elapsed : t.elapsed;
          t.output = evt.output || t.output;
          S.busy = false; $('sendBtn').disabled = false;
          setPreview(S.sid, t.version);
          loadSessions();
          loadPublish();
          flashDone(t.version);
        }
        if (evt.state === 'failed') { t.status = 'failed'; S.busy = false; $('sendBtn').disabled = false; }
        syncMeta();
        break;
      case 'stage': {
        const st = (t.stages[evt.stage] = t.stages[evt.stage] || {});
        st[evt.state] = evt.elapsed;
        if (evt.render_ms != null) st.render_ms = evt.render_ms;
        if (evt.text) st.text = evt.text;
        if (evt.stage === 'preview' && evt.state === 'done') {
          $('frameMask').classList.add('hide');
        }
        break;
      }
      case 'tool': {
        // 引擎给的是 "read_file index.html" 这种拼好的 label，拆成 名字 + 参数
        const label = String(evt.name || '');
        const sp = label.indexOf(' ');
        const name = sp < 0 ? label : label.slice(0, sp);
        const rest = sp < 0 ? '' : label.slice(sp + 1);
        t.timeline = t.timeline || [];
        t.timeline.push({
          k: 'call', name,
          args: `${rest} ${evt.args || ''}`.trim(),
          r: '', ts: evt.ts, ms: null, ok: true,
        });
        break;
      }
      case 'tool_result': {
        // 先发多个 tool 再发 result，按先进先出配对
        const tl = t.timeline || [];
        const hit = tl.find((x) => x.k === 'call' && x.ms == null);
        if (hit) {
          hit.r = evt.text || '';
          if (evt.ts && hit.ts) hit.ms = Math.max(0, Math.round((evt.ts - hit.ts) * 1000));
          hit.ok = resultOk(evt.text || '');
        }
        break;
      }
      case 'thinking':
      case 'text': {
        const txt = (evt.text || '').trim();
        if (!txt) break;
        t.timeline = t.timeline || [];
        const last = t.timeline[t.timeline.length - 1];
        if (last && last.k === 'say') last.t = (last.t + '\n' + txt).slice(0, 1200);
        else t.timeline.push({ k: 'say', t: txt });
        break;
      }
      case 'lint': {
        // 后端在版本落盘后立刻算好的静态检查结果
        S.lintMap[evt.version] = {
          items: evt.items || [], loaded: true,
          errors: evt.errors || 0, headline: evt.headline || '', prompt: evt.prompt || '',
        };
        if (S.version === evt.version) renderLint();
        break;
      }
      case 'beat': {
        // 模型闷头写代码时的心跳：只刷新当前阶段的耗时，不往对话流里塞东西
        const st = (t.stages[evt.stage] = t.stages[evt.stage] || {});
        st.live = evt.stage_elapsed;
        break;
      }
      case 'preview':
        t.version = evt.version;
        break;
      case 'error':
        t.status = 'failed'; t.error = evt.message;
        S.busy = false; $('sendBtn').disabled = false;
        $('maskSpinner').hidden = true;
        $('maskText').textContent = '生成失败，看中栏报错';
        break;
    }
    scheduleRender();
  }

  // 把浏览器原始报错翻成人话：白屏九成是"框架没加载到"，直接抛 ReferenceError 没人看得懂
  const latestVer = () => Math.max(0, ...S.turns.filter((t) => t.version).map((t) => t.version));

  function explainError(msg) {
    const v = S.version || 0;
    const head = v ? `V${v}：` : '';
    const hit = msg.match(/ReferenceError:\s*([\w$.]+)\s+is not defined/i)
      || msg.match(/^([\w$.]+)\s+is not defined/i);   // Chrome 有时只给后半句
    if (!hit) {
    // 类型用错（最典型：拿对象当数组，调 .slice/.map 直接炸）
    const tf = msg.match(/TypeError:\s*([^\s]+)\s+is not a function/i);
    if (tf) {
      const latest = latestVer();
      return `${head}${tf[1]} 不是一个函数——这一版里某个变量拿到的类型不对（常见：本该是数组，实际给了对象或空值）。`
        + (latest > v ? `最新版 V${latest} 修过一轮了，点右边「看 V${latest}」先看新版。` : '可以点「让 AI 修这个错」让 Agent 直接定位。');
    }
    return head + msg;
  }
    const name = hit[1];
    const ext = (S.lintMap[v]?.items || []).find((x) => x.code === 'external-resource');
    if (ext) {
      const latest = latestVer();
      return `${head}${name} 没加载出来：这一版引的是外网脚本，被预览环境拦掉了。`
        + (latest > v ? `最新版 V${latest} 已改用内置运行时，点右边「看 V${latest}」即可。` : '建议按检查结果改成本地地址。');
    }
    return `${head}${name} 没有定义——脚本可能没加载成功，或者变量名写漏了。可以点「按检查结果修」让 Agent 定位。`;
  }

  function renderErr() {
    if (!S.lastError) { $('errBar').hidden = true; renderLint(); return; }
    $('errText').textContent = explainError(S.lastError);
    $('errBar').hidden = false;
    $('lintBar').hidden = true;
    // 有静态检查结果时，按钮回灌检查清单（比原始报错更可执行）
    const box = S.lintMap[S.version];
    // 已经有更新的版本：可能是这一版的错早被修掉了，先引导去看新版，别再让 AI 重复修
    const latest = latestVer();
    const stale = latest > (S.version || 0);
    const jump = $('jumpBtn');
    jump.hidden = !stale;
    $('fixBtn').hidden = stale;
    if (stale) {
      jump.textContent = `看V${latest}`;
      jump.onclick = () => switchVersion(latest);
    } else {
      $('fixBtn').textContent = box?.prompt ? '按检查结果修' : '让 AI 修这个错';
    }
  }

  // ---------- 预览探针消息 ----------
  window.addEventListener('message', (e) => {
    const d = e.data;
    if (!d || !d.__atoms) return;
    if (e.source !== $('previewFrame').contentWindow) return;
    if (d.t === 'ready') {
      $('frameMask').classList.add('hide');
      const t = [...S.turns].reverse().find((x) => x.version === S.version);
      if (t) api(`/api/sessions/${S.sid}/render-report`, {
        method: 'POST', body: { turn: t.n, ms: d.ms },
      }).catch(() => { });
    }
    if (d.t === 'error') {
      const msg = String(d.msg || '').trim();
      if (!msg || msg === 'undefined' || msg === 'error') return;   // 资源类空错误不值得打扰用户
      S.lastError = msg;
      renderErr();
      // 检查结果还没回来时先补一次，好把「缺框架」翻译成「这一版引了外网被拦」
      if (!S.lintMap[S.version]) loadLint(S.sid, S.version).then(() => { if (S.lastError) renderErr(); });
    }
  });

  // ---------- 发布 ----------
  const PUB_STATUS = {
    live: { t: '已上线', cls: 'live' },
    paused: { t: '已暂停', cls: 'paused' },
    unpublished: { t: '已下线', cls: 'gone' },
  };

  // 后端在单端口模式下给的是相对地址，这里补成绝对地址再展示
  function absUrl(u) {
    if (!u) return u;
    return u.startsWith('/') ? location.origin + u : u;
  }

  async function loadPublish() {
    if (!S.sid) return;
    try {
      S.pub = await api(`/api/sessions/${S.sid}/publish`);
      if (S.pub?.publish?.url) S.pub.publish.url = absUrl(S.pub.publish.url);
    } catch (_) {
      S.pub = null;
    }
    renderPubButton();
  }

  function renderPubButton() {
    const btn = $('publishBtn');
    const p = S.pub?.publish;
    const dot = $('pubDot');
    btn.disabled = !S.version;
    if (!p) {
      $('pubLabel').textContent = '发布';
      dot.className = 'pub-dot';
      return;
    }
    const st = PUB_STATUS[p.status] || PUB_STATUS.live;
    $('pubLabel').textContent = S.pub.has_update ? '更新' : st.t;
    dot.className = `pub-dot ${st.cls}`;
  }

  function renderPublish() {
    const box = $('pubBody');
    const p = S.pub?.publish;
    const latest = S.pub?.latest_version || 0;
    const st = p ? (PUB_STATUS[p.status] || PUB_STATUS.live) : null;
    const url = S.pub?.url || '';
    box.innerHTML = `
      <div class="pub-row">
        <span class="pub-k">状态</span>
        <span class="pub-v">${st ? `<i class="pub-dot ${st.cls}"></i>${st.t}` : '未发布'}</span>
        ${p ? `<span class="pub-views">${p.views || 0} 次访问</span>` : ''}
      </div>
      <div class="pub-row">
        <span class="pub-k">站点名</span>
        <input class="pub-input" id="pubSlug" value="${esc(p?.slug || S.sid || '')}"
               placeholder="6–30 位，小写字母/数字/连字符" ${p ? 'disabled' : ''}>
      </div>
      <div class="pub-row">
        <span class="pub-k">版本</span>
        <span class="pub-v">${p ? `v${p.version}` : '—'}${S.pub?.has_update ? ` <b class="pub-new">最新 v${latest}</b>` : ''}</span>
      </div>
      ${url ? `<div class="pub-url"><code>${esc(url)}</code>
        <button class="act" id="pubCopy">复制</button>
        <a class="act" href="${esc(url)}" target="_blank" rel="noreferrer">打开</a></div>` : ''}
      <div class="pub-actions">
        <button class="pub-primary" id="pubGo" ${p && !S.pub.has_update ? 'disabled' : ''}>${
          !p ? '发布' : S.pub.has_update ? '更新到 v' + latest : '已是最新'}</button>
        ${p ? `<button class="pub-ghost" id="pubToggle">${p.status === 'live' ? '暂停' : '恢复'}</button>
              <button class="pub-ghost danger" id="pubOff">下线</button>` : ''}
      </div>
      <div class="pub-hint">发布后任何人都能用这个地址打开；之后的修改需要点「更新」才会生效。</div>`;
  }

  async function openPublish() {
    if (!S.version) return;
    await loadPublish();
    renderPublish();
    $('pubModal').hidden = false;
  }

  async function publishNow() {
    const slugEl = $('pubSlug');
    const slug = (slugEl?.value || S.sid).trim().toLowerCase();
    try {
      S.pub = await api(`/api/sessions/${S.sid}/publish`, { method: 'POST', body: { slug } });
      if (S.pub?.publish?.url) S.pub.publish.url = absUrl(S.pub.publish.url);
      renderPublish(); renderPubButton();
    } catch (e) {
      alert('发布失败：' + e.message.replace(/^4\d\d\s/, ''));
    }
  }

  async function publishStatus(status) {
    try {
      S.pub = await api(`/api/sessions/${S.sid}/publish/status`, { method: 'POST', body: { status } });
      if (S.pub?.publish?.url) S.pub.publish.url = absUrl(S.pub.publish.url);
      renderPublish(); renderPubButton();
    } catch (e) {
      alert('操作失败：' + e.message);
    }
  }

  // ---------- 动作 ----------
  async function newSession(silent) {
    const m = await api('/api/sessions', { method: 'POST', body: { title: '新会话' } });
    await loadSessions();
    await enterSession(m.id, silent);
    return m;
  }

  async function select(sid, silent) {
    S.sid = sid;
    S.busy = false;
    $('sendBtn').disabled = false;
    const d = await api(`/api/sessions/${sid}`);
    S.meta = d.meta;
    S.turns = (d.turns || []).map((t) => ({
      ...t, tools: t.tools || [],
      startedAt: t.startedAt || t.started_at || Date.now() / 1000,   // 历史轮回放也要有时间列
    }));
    S.version = 0;
    S.att = [];
    S.lintMap = {};
    renderAttach();
    $('sessionTitle').textContent = d.meta.title || '新会话';
    $('midSub').textContent = `${S.turns.length} 轮 · v${d.meta.versions || 0}`;
    renderRecent(); renderThread(); renderRight(); renderStepper();
    const last = [...S.turns].reverse().find((t) => t.version);
    // 刷回来也要知道已经做完了：最新一轮是完成态就把完成条挂上
    if (last && last.status === 'done') {
      $('doneBar').hidden = false;
      $('doneBarText').textContent = `V${last.version} 已完成`;
    } else {
      $('doneBar').hidden = true;
    }
    // ?v=2 直接打开某一版（分享/排查用，不用手点下拉）
    const qv = Number(new URLSearchParams(location.search).get('v') || 0);
    const want = qv && S.turns.some((t) => t.version === qv) ? qv : (last ? last.version : 0);
    if (want) setPreview(sid, want);
    else {
      $('frameMask').classList.remove('hide');
      $('maskSpinner').hidden = true;
      $('maskText').textContent = '还没有产物，在下方说一句需求';
      $('previewFrame').src = 'about:blank';
    }
    connect(sid);
    loadPublish();
    const box = $('thread');
    // 一轮 rAF 时高度还没定（字体/卡片），挪到下一拍再对齐底部
    requestAnimationFrame(() => setTimeout(() => { box.scrollTop = box.scrollHeight; }, 60));
    if (!silent) $('promptInput').focus();
  }

  // ---------- 附件 ----------
  function renderAttach() {
    ['attachStrip', 'homeAttachStrip'].forEach((id) => {
      const strip = $(id);
      if (!strip) return;
      if (!S.att.length) { strip.hidden = true; strip.innerHTML = ''; return; }
      strip.hidden = false;
      strip.innerHTML = S.att.map((a, i) => `
        <div class="att-chip" title="${esc(a.name)}">
          ${a.kind === 'image'
            ? `<img src="${a.url || ''}" alt="">`
            : `<span class="att-ext">${esc((a.name.split('.').pop() || '').toUpperCase().slice(0, 4))}</span>`}
          <span class="att-nm">${esc(a.name)}</span>
          <span class="att-x" data-att="${i}">×</span>
        </div>`).join('');
    });
  }

  // 先收在本地（首页时还没有会话），真正发送前统一上传
  function uploadFiles(list) {
    if (!list || !list.length) return;
    [...list].forEach((f) => {
      S.att.push({
        name: f.name, size: f.size,
        kind: (f.type || '').startsWith('image/') ? 'image' : 'text',
        file: f, url: URL.createObjectURL(f),
      });
    });
    renderAttach();
  }

  async function flushUploads() {
    const pending = S.att.filter((a) => a.file);
    if (pending.length) {
      const fd = new FormData();
      pending.forEach((a) => fd.append('files', a.file));
      const d = await api(`/api/sessions/${S.sid}/uploads`, { method: 'POST', body: fd });
      const got = d.uploads || [];
      let k = 0;
      S.att = S.att.map((a) => (a.file ? (got[k++] || a) : a));
    }
    return S.att.map((a) => ({ name: a.name, path: a.path, size: a.size, kind: a.kind })).filter((a) => a.path);
  }

  async function send(text) {
    const prompt = (text || '').trim();
    if (!prompt || S.busy) return;
    if (!S.sid) await newSession(true);
    S.busy = true;
    $('sendBtn').disabled = true;
    $('promptInput').value = '';
    autoresize();
    let attachments = [];
    try {
      attachments = await flushUploads();
    } catch (e) {
      alert('附件上传失败：' + e.message);
    }
    S.att = [];
    renderAttach();
    try {
      await api(`/api/sessions/${S.sid}/turns`, { method: 'POST', body: { prompt, attachments } });
    } catch (e) {
      S.busy = false;
      $('sendBtn').disabled = false;
      alert('提交失败：' + e.message);
    }
  }

  async function copyCode(v) {
    if (!v) return;
    const d = await api(`/api/sessions/${S.sid}/versions/${v}/source`);
    try { await navigator.clipboard.writeText(d.text); } catch (_) { }
    const btn = event?.target;
    if (btn) { const old = btn.textContent; btn.textContent = '已复制'; setTimeout(() => btn.textContent = old, 1200); }
  }

  function downloadLatest() {
    if (!S.sid) return;
    location.href = `/api/sessions/${S.sid}/download`;
  }

  function autoresize() {
    const el = $('promptInput');
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, 200) + 'px';
  }

  // ---------- 事件绑定：首页 / 工作页 ----------
  $('backBtn').onclick = () => { location.hash = '#/'; };
  window.addEventListener('hashchange', route);

  $('railToggle').onclick = () => {
    const app = $('app');
    const next = !app.classList.contains('rail-collapsed');
    app.classList.toggle('rail-collapsed', next);
    try { localStorage.setItem(RAIL_KEY, next ? '1' : '0'); } catch (_) {}
    $('railToggle').textContent = next ? '»' : '«';
  };
  $('navHome').onclick = () => { location.hash = '#/'; };
  $('wsBtn').onclick = () => { location.hash = '#/'; };
  $('navNew').onclick = async () => {
    if (S.busy) { location.hash = '#/'; return; }
    await newSession();
  };

  $('homeSend').onclick = () => startFromHome();
  $('homeInput').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); startFromHome(); }
  });
  $('homeInput').addEventListener('input', () => {
    const el = $('homeInput');
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, 200) + 'px';
  });
  $('homeAttachBtn').onclick = () => $('homeFileInput').click();
  $('homeFileInput').onchange = (e) => { uploadFiles(e.target.files); e.target.value = ''; };
  $('homeAttachStrip').onclick = (e) => {
    const x = e.target.closest('[data-att]');
    if (!x) return;
    S.att.splice(Number(x.dataset.att), 1);
    renderAttach();
  };
  $('homePresets').onclick = (e) => {
    const p = e.target.closest('[data-preset]');
    if (!p) return;
    $('homeInput').value = p.dataset.preset;
    startFromHome();
  };
  $('homeInput').addEventListener('paste', (e) => {
    const files = [...(e.clipboardData?.items || [])]
      .filter((it) => it.kind === 'file')
      .map((it) => it.getAsFile())
      .filter(Boolean);
    if (files.length) { e.preventDefault(); uploadFiles(files); }
  });
  const homeBox = $('homeBox');
  homeBox.addEventListener('dragover', (e) => { e.preventDefault(); homeBox.classList.add('dragging'); });
  homeBox.addEventListener('dragleave', () => homeBox.classList.remove('dragging'));
  homeBox.addEventListener('drop', (e) => {
    e.preventDefault();
    homeBox.classList.remove('dragging');
    if (e.dataTransfer?.files?.length) uploadFiles(e.dataTransfer.files);
  });

  $('recentList').onclick = (e) => {
    const del = e.target.closest('.rt-del');
    if (del) {
      e.stopPropagation();
      armDelete(del);
      return;
    }
    const it = e.target.closest('.recent-item');
    if (!it) return;
    location.hash = `#/s/${it.dataset.sid}`;
  };

  // 删除要两步：第一次点变成「删?」，3 秒内再点才真删，避免手滑
  let delArmTimer = null;
  function armDelete(btn) {
    if (btn.dataset.armed === '1') {
      removeSession(btn.dataset.del, btn);
      return;
    }
    document.querySelectorAll('.rt-del[data-armed="1"]').forEach((b) => {
      b.dataset.armed = '0'; b.textContent = '×'; b.classList.remove('armed');
    });
    btn.dataset.armed = '1';
    btn.textContent = '删?';
    btn.classList.add('armed');
    clearTimeout(delArmTimer);
    delArmTimer = setTimeout(() => {
      btn.dataset.armed = '0'; btn.textContent = '×'; btn.classList.remove('armed');
    }, 3000);
  }

  async function removeSession(sid, btn) {
    try {
      await api(`/api/sessions/${sid}`, { method: 'DELETE' });
    } catch (err) {
      btn.textContent = '失败';
      btn.classList.add('armed');
      setTimeout(() => { btn.textContent = '×'; btn.classList.remove('armed'); }, 1800);
      return;
    }
    if (S.sid === sid) {                 // 删的是当前打开的这个，退回首页
      S.sid = null;
      S.turns = [];
      if (S.es) { S.es.close(); S.es = null; }
      location.hash = '#/';
    }
    await loadSessions();
  }

  $('thread').onclick = async (e) => {
    const preset = e.target.closest('[data-preset]');
    if (preset) { send(preset.dataset.preset); return; }
    const head = e.target.closest('.call-head');
    if (head) {
      const grp = head.parentElement;
      const key = grp.dataset.key;
      grp.classList.toggle('open');
      if (grp.classList.contains('open')) S.open.add(key); else S.open.delete(key);
      return;
    }
    const btn = e.target.closest('.act');
    if (!btn) return;
    const turnEl = btn.closest('.turn');
    const act = btn.dataset.act;
    if (act === 'toggle') {
      const detail = turnEl.querySelectorAll('details.stage');
      const hidden = detail.length && detail[0].style.display === 'none';
      detail.forEach((d) => d.style.display = hidden ? '' : 'none');
      btn.textContent = hidden ? '收起详情' : '展开详情';
    }
    if (act === 'view') {
      const v = Number(btn.dataset.v);
      if (v) { setTab('preview'); switchVersion(v); }
    }
    if (act === 'copy') copyCode(Number(btn.dataset.v));
    if (act === 'download') downloadLatest();
  };

  $('sendBtn').onclick = () => send($('promptInput').value);
  if ($('doneBarGo')) $('doneBarGo').onclick = () => setTab('preview');

  // 发布面板
  $('publishBtn').onclick = openPublish;
  $('pubClose').onclick = () => { $('pubModal').hidden = true; };
  $('pubModal').onclick = (e) => { if (e.target.id === 'pubModal') $('pubModal').hidden = true; };
  $('pubBody').onclick = async (e) => {
    if (e.target.id === 'pubGo') return publishNow();
    if (e.target.id === 'pubToggle') return publishStatus(S.pub.publish.status === 'live' ? 'paused' : 'live');
    if (e.target.id === 'pubOff') return publishStatus('unpublished');
    if (e.target.id === 'pubCopy') {
      try { await navigator.clipboard.writeText(S.pub.url); e.target.textContent = '已复制'; } catch (_) {}
      setTimeout(() => { e.target.textContent = '复制'; }, 1200);
    }
  };
  $('promptInput').addEventListener('input', autoresize);
  $('promptInput').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(e.target.value); }
  });

  // 附件：按钮选择 / 拖拽 / 粘贴截图
  $('attachBtn').onclick = () => $('fileInput').click();
  $('fileInput').onchange = (e) => { uploadFiles(e.target.files); e.target.value = ''; };
  $('attachStrip').onclick = (e) => {
    const x = e.target.closest('[data-att]');
    if (!x) return;
    S.att.splice(Number(x.dataset.att), 1);
    renderAttach();
  };
  $('promptInput').addEventListener('paste', (e) => {
    const files = [...(e.clipboardData?.items || [])]
      .filter((it) => it.kind === 'file')
      .map((it) => it.getAsFile())
      .filter(Boolean);
    if (files.length) { e.preventDefault(); uploadFiles(files); }
  });
  const composer = document.querySelector('.composer');
  composer.addEventListener('dragover', (e) => { e.preventDefault(); composer.classList.add('dragging'); });
  composer.addEventListener('dragleave', () => composer.classList.remove('dragging'));
  composer.addEventListener('drop', (e) => {
    e.preventDefault();
    composer.classList.remove('dragging');
    if (e.dataTransfer?.files?.length) uploadFiles(e.dataTransfer.files);
  });

  document.querySelectorAll('.tab').forEach((b) => { b.onclick = () => setTab(b.dataset.tab); });

  $('fileTree').onclick = (e) => {
    const dir = e.target.closest('.ft-dir');
    if (dir) {
      const p = dir.dataset.dir;
      if (S.expanded.has(p)) S.expanded.delete(p); else S.expanded.add(p);
      renderTree();
      return;
    }
    const f = e.target.closest('.ft-file');
    if (f) openFile(f.dataset.file);
  };

  $('srcTabs').onclick = (e) => {
    const x = e.target.closest('.tab-x');
    if (x) { e.stopPropagation(); closeTab(x.dataset.close); return; }
    const t = e.target.closest('.src-tab');
    if (t) openFile(t.dataset.file);
  };

  $('fileSearch').oninput = (e) => { S.treeFilter = e.target.value; renderTree(); };

  $('copyFileBtn').onclick = async () => {
    if (!S.file) return;
    const d = await api(`/api/sessions/${S.sid}/versions/${S.version}/source?name=${encodeURIComponent(S.file)}`);
    try { await navigator.clipboard.writeText(d.text); } catch (_) { }
    const b = $('copyFileBtn'); const old = b.textContent;
    b.textContent = '✓ 已复制'; setTimeout(() => (b.textContent = old), 1200);
  };

  $('refreshBtn').onclick = () => { if (S.version) setPreview(S.sid, S.version); };
  $('openBtn').onclick = () => { if (S.version) window.open(previewUrl(S.sid, S.version), '_blank'); };
  // 探针若被产物自身异常挡住，onload 兜底撤掉骨架屏（render_ms 仍以探针为准）
  $('previewFrame').onload = () => {
    setTimeout(() => {
      const m = $('frameMask');
      if (m && !m.classList.contains('hide')) m.classList.add('hide');
    }, 600);
  };
  $('fixBtn').onclick = () => {
    if (!S.lastError) return;
    const box = S.lintMap[S.version];
    // 检查清单能说清问题（比如引了外链）就回灌清单，否则回灌原始报错
    send(box?.prompt || `页面运行时报错：\n${S.lastError}\n请定位原因并修复。`);
    $('errBar').hidden = true;
  };

  $('lintFixBtn').onclick = () => {
    const box = S.lintMap[S.version];
    if (!box?.prompt) return;
    send(box.prompt);
    $('lintBar').hidden = true;
  };

  // ---------- 启动 ----------
  async function route() {
    const m = (location.hash || '').match(/#\/s\/([A-Za-z0-9_-]+)/);
    if (m) {
      const sid = m[1];
      if (S.sid === sid && !$('workView').hidden) return;
      await enterSession(sid, true);
      const qs = new URLSearchParams(location.search);
      if (qs.get('tab') === 'source' && S.version) setTab('source');
      if (qs.has('pub') && S.version) openPublish();
    } else {
      showHome();
    }
  }

  // 首页把「环境内置了什么」写出来，别让用户提了 Vue 却发现没生效
  async function loadCaps() {
    try {
      const caps = await api('/api/capabilities');
      const names = (caps.frameworks || []).map((f) => f.label || f.key).filter(Boolean);
      if (!names.length) return;
      const el = $('homeHint');
      if (el) el.textContent = `内置 ${names.join(' / ')} · 其他库用原生实现 · 可拖图或 Ctrl+V 粘贴截图`;
    } catch (_) { }
  }

  (async function boot() {
    try {
      const h = await api('/healthz');
      $('engineLabel').textContent = h.code_model;
      S.previewBase = h.preview_base || '';
    } catch (_) { }
    await loadCaps();
    await loadSessions();
    const qs = new URLSearchParams(location.search);
    const want = qs.get('sid');
    if (want && S.sessions.some((s) => s.id === want)) {
      try { history.replaceState(null, '', `#/s/${want}`); } catch (_) { }
    }
    if (/#\/s\//.test(location.hash)) await route();
    else showHome();
    // 调试钩子：?auto=需求文本 直接走一遍「首页 → 工作页」
    if (qs.get('auto')) {
      $('homeInput').value = qs.get('auto');
      startFromHome();
    }
  })();
})();

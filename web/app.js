/* ChromaStudio 前端：原生 JS，零构建。
 * 主界面只呈现「写下想法 → 看到作品」，不暴露任何专业参数。 */
(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const els = {
    app: $('app'), statusPill: $('statusPill'), statusText: $('statusText'), statusPop: $('statusPop'),
    popEngine: $('popEngine'), popEngineNote: $('popEngineNote'), popVlm: $('popVlm'), popVlmNote: $('popVlmNote'),
    popIssues: $('popIssues'), popLogWrap: $('popLogWrap'), popLog: $('popLog'), restartBtn: $('restartBtn'),
    albumBtn: $('albumBtn'), albumCount: $('albumCount'),
    stage: $('stage'), home: $('home'), homeWelcome: $('homeWelcome'), homeWarm: $('homeWarm'),
    examples: $('examples'), warmTitle: $('warmTitle'), warmSub: $('warmSub'), warmElapsed: $('warmElapsed'),
    warmActions: $('warmActions'), warmRestart: $('warmRestart'), warmDetails: $('warmDetails'), warmTip: $('warmTip'),
    view: $('view'), sheet: $('sheet'), label: $('label'), labelTitle: $('labelTitle'), favBtn: $('favBtn'),
    labelMeta: $('labelMeta'), labelAi: $('labelAi'), labelAiText: $('labelAiText'), labelActions: $('labelActions'),
    strip: $('strip'), track: $('stripTrack'),
    composer: $('composer'), modes: $('modes'), composerHint: $('composerHint'),
    refSlot: $('refSlot'), refTile: $('refTile'), refThumb: $('refThumb'), refMask: $('refMask'), refEmpty: $('refEmpty'),
    refRemove: $('refRemove'), refPaint: $('refPaint'), refPaintText: $('refPaintText'),
    prompt: $('prompt'), fileInput: $('fileInput'),
    aspectWrap: $('aspectWrap'), aspectBtn: $('aspectBtn'), aspectIcon: $('aspectIcon'), aspectLabel: $('aspectLabel'),
    aspectMenu: $('aspectMenu'), denoisePill: $('denoisePill'), denoise: $('denoise'), denoiseLo: $('denoiseLo'),
    denoiseHi: $('denoiseHi'), styleBtn: $('styleBtn'), styleSwatch: $('styleSwatch'), styleLabel: $('styleLabel'),
    styleMenu: $('styleMenu'), countPill: $('countPill'), smartBtn: $('smartBtn'),
    stopBtn: $('stopBtn'), genBtn: $('genBtn'), genLabel: $('genLabel'),
    album: $('album'), albumStats: $('albumStats'), albumFilters: $('albumFilters'), albumSearch: $('albumSearch'),
    albumClose: $('albumClose'), albumBody: $('albumBody'), albumGrid: $('albumGrid'), albumEmpty: $('albumEmpty'),
    albumMore: $('albumMore'),
    lightbox: $('lightbox'), lbImg: $('lbImg'), lbCaption: $('lbCaption'),
    painter: $('painter'), dropOverlay: $('dropOverlay'), toasts: $('toasts'),
  };

  // ---------------------------------------------------------------- 常量
  const DEFAULT_META = {
    aspects: [
      { key: '1:1', label: '方图 1:1', width: 1024, height: 1024 },
      { key: '3:4', label: '竖图 3:4', width: 896, height: 1152 },
      { key: '2:3', label: '竖图 2:3', width: 832, height: 1216 },
      { key: '9:16', label: '竖屏 9:16', width: 768, height: 1344 },
      { key: '4:3', label: '横图 4:3', width: 1152, height: 896 },
      { key: '3:2', label: '横图 3:2', width: 1216, height: 832 },
      { key: '16:9', label: '宽屏 16:9', width: 1344, height: 768 },
    ],
    default_aspect: '1:1',
    styles: [{ key: 'none', label: '自由风格', swatch: '#d9d1c3' }],
    default_style: 'none',
    denoise: { min: 0.35, max: 0.9, default: 0.65 },
    inpaint_denoise: { min: 0.5, max: 1.0, default: 0.9 },
    max_count: 4,
    max_queue: 8,
    max_upload_bytes: 30 * 1024 * 1024,
    max_prompt_chars: 4000,
  };
  const MODE_LABEL = { txt2img: '创作', img2img: '改图', inpaint: '局部重绘' };
  const PLACEHOLDER = {
    txt2img: '描述你想要的画面，中文即可…  例如：雨后的江南小巷，青石板反着光',
    img2img: '说说想怎么改这张图…  例如：换成冬天，屋顶积着雪',
    inpaint: '涂抹的区域里要画什么…  例如：一只蜷着睡觉的白猫',
  };
  const SLIDER_ENDS = {
    img2img: ['贴近原图', '大胆改变'],
    inpaint: ['贴合周围', '完全重画'],
  };
  const EXAMPLES = [
    '雨后的江南小巷，青石板反着光，撑油纸伞的人慢慢走远',
    '清晨薄雾里的雪山湖泊，一只白鹭掠过水面',
    '窗边打盹的橘猫，午后的阳光落在毛上，胶片质感',
    '霓虹灯下的夜市，积水倒映着灯牌，热气腾腾',
  ];
  const SAFE_IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/webp', 'image/bmp', 'image/gif'];
  const STRIP_LIMIT = 60;
  const ALBUM_PAGE = 40;
  const LABEL_H = 132;
  const LABEL_SIDE_W = 290;
  const GAP_V = 18;
  const GAP_H = 30;

  const store = {
    get(key) { try { return localStorage.getItem(key); } catch { return null; } },
    set(key, value) { try { localStorage.setItem(key, String(value)); } catch { /* 忽略 */ } },
  };

  function storedNumber(key, fallback) {
    const v = parseFloat(store.get(key));
    return Number.isFinite(v) ? v : fallback;
  }

  // ---------------------------------------------------------------- 状态
  const state = {
    meta: DEFAULT_META,
    connected: false,
    everConnected: false,
    online: false,
    engine: { state: 'idle', message: '' },
    engineSince: null,
    vlm: { available: false, reason: '' },
    diagnostics: [],

    records: new Map(), // id → 记录（所有已知记录的缓存）
    items: [], // 胶片条中的记录 id（新 → 旧）
    total: 0,
    favorites: 0,
    historyLoaded: false,

    tasks: new Map(), // 进行中 / 排队中的任务快照
    disp: new Map(), // 任务 id → 平滑显示的进度
    previews: new Map(), // 任务 id → 实时预览 data URL
    taskRecords: new Map(), // 任务 id → [记录 id]（按序号）
    sets: new Map(), // 已结束的多张任务 → { ids, prompt, created_at, style, mode }

    selection: { type: 'home' },
    userPicked: false,
    compare: false,

    mode: ['txt2img', 'img2img', 'inpaint'].includes(store.get('cs.mode')) ? store.get('cs.mode') : 'txt2img',
    ref: null, // { blob, url, width, height }
    mask: null, // { ops, coverage, canvas, width, height }
    aspect: store.get('cs.aspect') || DEFAULT_META.default_aspect,
    style: store.get('cs.style') || DEFAULT_META.default_style,
    count: Math.max(1, Math.min(4, parseInt(store.get('cs.count'), 10) || 1)),
    smart: store.get('cs.smart') !== '0',
    denoise: {
      img2img: storedNumber('cs.denoise.img2img', DEFAULT_META.denoise.default),
      inpaint: storedNumber('cs.denoise.inpaint', DEFAULT_META.inpaint_denoise.default),
    },
    submitting: false,

    album: { open: false, filter: 'all', q: '', ids: [], hasMore: false, loading: false, token: 0, loaded: false },
    lightbox: { open: false, ids: [], index: -1 },
  };

  // ---------------------------------------------------------------- 工具
  class ApiError extends Error {
    constructor(message, status, code) { super(message); this.status = status; this.code = code; }
  }

  async function api(path, { method = 'GET', body, json } = {}) {
    const headers = { 'X-ChromaStudio': '1' };
    if (json !== undefined) {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(json);
    }
    let res;
    try {
      res = await fetch(path, { method, body, headers });
    } catch {
      throw new ApiError('无法连接画室服务，请稍后再试。', 0, 'network');
    }
    let data = null;
    try { data = await res.json(); } catch { /* 非 JSON */ }
    if (!res.ok) {
      const message = (data && data.error && data.error.message) || `请求失败（${res.status}）`;
      throw new ApiError(message, res.status, data && data.error && data.error.code);
    }
    return data;
  }

  function h(tag, props, ...children) {
    const node = document.createElement(tag);
    if (props) {
      for (const [k, v] of Object.entries(props)) {
        if (v == null || v === false) continue;
        if (k === 'class') node.className = v;
        else if (k === 'text') node.textContent = v;
        else if (k === 'vars') for (const [name, val] of Object.entries(v)) node.style.setProperty(name, val);
        else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2), v);
        else node.setAttribute(k, v === true ? '' : String(v));
      }
    }
    for (const child of children.flat()) {
      if (child != null && child !== false) node.append(child);
    }
    return node;
  }

  function icon(name, cls) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    if (cls) svg.setAttribute('class', cls);
    svg.setAttribute('aria-hidden', 'true');
    const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', `#${name}`);
    svg.append(use);
    return svg;
  }

  function toast(message, type = 'info', ms) {
    const node = h('div', { class: `toast ${type}`, role: type === 'error' ? 'alert' : 'status', text: message });
    els.toasts.append(node);
    while (els.toasts.children.length > 3) els.toasts.firstElementChild.remove();
    const life = ms || (type === 'error' ? 7000 : 2600);
    setTimeout(() => {
      node.classList.add('leaving');
      setTimeout(() => node.remove(), 240);
    }, life);
  }

  const pad2 = (n) => String(n).padStart(2, '0');

  function formatTime(seconds) {
    const d = new Date(seconds * 1000);
    const now = new Date();
    const diff = (now - d) / 1000;
    const hm = `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
    if (diff < 60) return '刚刚';
    if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    if (d.getTime() >= today) return `今天 ${hm}`;
    if (d.getTime() >= today - 86400000) return `昨天 ${hm}`;
    if (d.getFullYear() === now.getFullYear()) return `${d.getMonth() + 1}月${d.getDate()}日 ${hm}`;
    return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日`;
  }

  function fileStamp(seconds) {
    const d = new Date(seconds * 1000);
    return `${d.getFullYear()}${pad2(d.getMonth() + 1)}${pad2(d.getDate())}-${pad2(d.getHours())}${pad2(d.getMinutes())}${pad2(d.getSeconds())}`;
  }

  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const aspectPreset = (key) => state.meta.aspects.find((a) => a.key === key) || state.meta.aspects[0];
  const stylePreset = (key) => state.meta.styles.find((s) => s.key === key) || state.meta.styles[0];
  const denoiseRange = (mode) => (mode === 'inpaint' ? state.meta.inpaint_denoise : state.meta.denoise);
  const isTyping = (target) => target && (target.tagName === 'TEXTAREA' || target.tagName === 'INPUT');

  function promptTitle(item) {
    if (item.prompt) return item.prompt;
    if (item.mode === 'inpaint') return '按周围画面自然补全';
    if (item.mode === 'img2img') return '沿用原图重新演绎';
    return '无题';
  }

  function sizeText(item) {
    if (item.width && item.height) return `${item.width}×${item.height}`;
    return '';
  }

  function overlayOpen() {
    return state.album.open || state.lightbox.open || (painter && painter.isOpen);
  }

  // ---------------------------------------------------------------- 状态栏
  function engineView() {
    const e = state.engine || {};
    if (!state.connected) {
      return state.everConnected
        ? { pill: 'disconnected', text: '画室服务已断开', title: '与画室服务的连接断开了', sub: '正在尝试重新连接…' }
        : { pill: 'connecting', text: '连接画室', title: '画室准备中…', sub: '正在连接画室服务。' };
    }
    if (state.online) return { pill: 'ready', text: '画室就绪' };
    switch (e.state) {
      case 'starting':
      case 'idle':
        return { pill: 'starting', text: '引擎热身中', title: '画室准备中…',
          sub: '正在唤醒绘画引擎，首次启动需要加载模型，通常一两分钟。', warming: true };
      case 'failed':
        return { pill: 'failed', text: '引擎未就绪', title: '绘画引擎没有顺利启动',
          sub: e.message || '启动过程中出了点问题。', failed: true };
      case 'stopped':
        return { pill: 'offline', text: '引擎已停止', title: '绘画引擎已停止', sub: e.message || '可以重新启动它。', failed: true };
      case 'ready':
      case 'external':
        return { pill: 'starting', text: '正在连接引擎', title: '画室准备中…', sub: '绘画引擎已启动，正在建立连接。', warming: true };
      default:
        return { pill: 'offline', text: '引擎未连接', title: '还没有连接到绘画引擎',
          sub: e.message || '请先启动 ComfyUI，或在配置中填写它的安装目录以便自动启动。', failed: true };
    }
  }

  function engineElapsed() {
    if (!state.engineSince) return '';
    const s = Math.max(0, Math.round((Date.now() - state.engineSince) / 1000));
    return s < 60 ? `已等待 ${s} 秒` : `已等待 ${Math.floor(s / 60)} 分 ${pad2(s % 60)} 秒`;
  }

  function renderStatus() {
    const view = engineView();
    const active = [...state.tasks.values()];
    let pill = view.pill;
    let text = view.text;
    if (state.connected && state.online && active.length) {
      pill = 'busy';
      const queued = active.length - 1;
      text = queued > 0 ? `作画中 · 还有 ${queued} 组排队` : '作画中';
    } else if (pill === 'starting' && state.engineSince) {
      const s = Math.round((Date.now() - state.engineSince) / 1000);
      text = `${view.text} ${s}s`;
    }
    els.statusPill.dataset.state = pill;
    els.statusText.textContent = text;

    // 状态卡
    const e = state.engine || {};
    const engineText = state.online ? ['已就绪', 'ok']
      : ({ starting: ['启动中', 'warn'], idle: ['启动中', 'warn'], failed: ['启动失败', 'bad'],
        stopped: ['已停止', 'bad'] }[e.state] || ['未连接', 'bad']);
    els.popEngine.textContent = engineText[0];
    els.popEngine.className = `pop-val ${engineText[1]}`;
    const engineNote = !state.online && e.message ? e.message : (state.online && e.ready_after
      ? `本次启动用时 ${Math.round(e.ready_after)} 秒` : '');
    els.popEngineNote.textContent = engineNote;
    els.popEngineNote.hidden = !engineNote;

    const vlm = state.vlm || {};
    els.popVlm.textContent = vlm.available ? (vlm.running ? '正在理解…' : '可用（按需启动，用完即关）') : '不可用';
    els.popVlm.className = `pop-val ${vlm.available ? 'ok' : 'warn'}`;
    els.popVlmNote.textContent = vlm.available ? '' : (vlm.reason || '');
    els.popVlmNote.hidden = vlm.available || !vlm.reason;

    els.popIssues.replaceChildren(...(state.diagnostics || []).map((d) => h('li', { text: d })));
    els.popIssues.hidden = !(state.diagnostics || []).length;
    els.popLog.textContent = e.log_tail || '';
    els.popLogWrap.hidden = !e.log_tail;
    const canRestart = Boolean(e.can_restart) && !state.online;
    els.restartBtn.hidden = !canRestart;
    els.warmRestart.hidden = !Boolean(e.can_restart);

    renderSmart();
    renderGenButton();
    if (state.selection.type === 'home') renderHome();
  }

  function renderHome() {
    const view = engineView();
    const warm = !state.online;
    els.homeWelcome.hidden = warm;
    els.homeWarm.hidden = !warm;
    if (!warm) return;
    els.homeWarm.classList.toggle('failed', Boolean(view.failed));
    els.warmTitle.textContent = view.title || '画室准备中…';
    els.warmSub.textContent = view.sub || '';
    els.warmElapsed.textContent = view.warming ? engineElapsed() : '';
    els.warmActions.hidden = !view.failed;
    els.warmTip.hidden = !(view.warming && state.connected);
  }

  function setEngine(engine) {
    const prev = state.engine && state.engine.state;
    state.engine = engine || { state: 'unmanaged' };
    if (state.engine.state === 'starting') {
      if (prev !== 'starting' || !state.engineSince) {
        state.engineSince = Date.now() - (Number(state.engine.elapsed) || 0) * 1000;
      }
    } else {
      state.engineSince = null;
    }
  }

  function setOnline(online) {
    const was = state.online;
    state.online = Boolean(online);
    if (!was && state.online) {
      // 引擎刚就绪：如果用户还没有自己选过，就展示最近的作品
      if (state.selection.type === 'home' && !state.userPicked && state.items.length) {
        select({ type: 'record', id: state.items[0] }, { auto: true });
      }
      if (state.sawOffline) toast('绘画引擎已就绪，可以开始创作了', 'success');
    }
    if (!state.online) state.sawOffline = true;
  }

  // ---------------------------------------------------------------- 记录与任务
  function remember(record) {
    if (!record || record.id == null) return record;
    state.records.set(record.id, record);
    return record;
  }

  function addToStrip(record, { front = true } = {}) {
    remember(record);
    if (state.items.includes(record.id)) return;
    if (front) state.items.unshift(record.id); else state.items.push(record.id);
    state.items.sort((a, b) => b - a);
    if (state.items.length > STRIP_LIMIT * 2) state.items.length = STRIP_LIMIT * 2;
  }

  function taskRecordIds(taskId) {
    return state.taskRecords.get(taskId) || [];
  }

  function orderedTasks() {
    return [...state.tasks.values()].sort((a, b) => (a.position ?? 0) - (b.position ?? 0));
  }

  async function loadHistory() {
    try {
      const data = await api(`/api/history?limit=${STRIP_LIMIT}`);
      const ids = [];
      for (const item of data.items) {
        remember(item);
        ids.push(item.id);
        if (item.task_id && state.tasks.has(item.task_id)) {
          // 刷新页面后找回进行中任务已完成的图片
          const list = state.taskRecords.get(item.task_id) || [];
          if (!list.includes(item.id)) list.push(item.id);
          list.sort((a, b) => a - b);
          state.taskRecords.set(item.task_id, list);
        }
      }
      state.items = ids;
      state.total = data.total;
      state.favorites = data.favorites;
      state.historyLoaded = true;
      renderAlbumCount();
      renderStrip();
      if (state.selection.type === 'home' && !state.userPicked && state.online && ids.length) {
        select({ type: 'record', id: ids[0] }, { auto: true });
      } else {
        renderStage();
      }
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  function renderAlbumCount() {
    els.albumCount.textContent = String(state.total);
    els.albumCount.hidden = !state.total;
  }

  // ---------------------------------------------------------------- 选择
  function select(selection, { auto = false } = {}) {
    if (!auto) state.userPicked = true;
    const changed = JSON.stringify(selection) !== JSON.stringify(state.selection);
    state.selection = selection;
    if (changed) state.compare = false;
    renderStage(true);
    renderStrip();
  }

  function selectedRecord() {
    const sel = state.selection;
    return sel.type === 'record' ? state.records.get(sel.id) : null;
  }

  // ---------------------------------------------------------------- 胶片条
  function renderStrip() {
    const nodes = [];
    const tasks = orderedTasks();
    for (const task of tasks) nodes.push(taskThumb(task));
    if (tasks.length && state.items.length) nodes.push(h('span', { class: 'strip-sep', 'aria-hidden': 'true' }));
    const sel = state.selection;
    for (const id of state.items.slice(0, STRIP_LIMIT)) {
      const rec = state.records.get(id);
      if (!rec) continue;
      const selected = (sel.type === 'record' && sel.id === id)
        || (sel.type === 'set' && (state.sets.get(sel.taskId)?.ids || []).includes(id));
      nodes.push(h('button', {
        type: 'button', class: `thumb${selected ? ' selected' : ''}`, role: 'listitem',
        title: rec.prompt || MODE_LABEL[rec.mode], 'data-id': id,
        onclick: () => select({ type: 'record', id }),
      },
      h('img', { src: rec.thumb_url, alt: '', loading: 'lazy', draggable: 'false' }),
      rec.favorite ? h('span', { class: 'thumb-fav', 'aria-label': '已收藏' }) : null));
    }
    els.track.replaceChildren(...nodes);
    els.strip.hidden = !nodes.length;
    const current = els.track.querySelector('.thumb.selected');
    if (current) current.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }

  function taskThumb(task) {
    const queued = (task.position ?? 0) > 0;
    const pct = displayPercent(task);
    const C = 2 * Math.PI * 17;
    const selected = state.selection.type === 'task' && state.selection.id === task.id;
    const ring = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    ring.setAttribute('class', 'ring');
    ring.setAttribute('viewBox', '0 0 40 40');
    ring.innerHTML = `<circle class="bg" cx="20" cy="20" r="17"/><circle class="fg" cx="20" cy="20" r="17" stroke-dasharray="${C.toFixed(2)}" stroke-dashoffset="${(C * (1 - pct / 100)).toFixed(2)}"/>`;
    const node = h('div', {
      class: `thumb task${queued ? ' queued' : ''}${task.status === 'stopping' ? ' stopping' : ''}${selected ? ' selected' : ''}`,
      role: 'listitem', tabindex: '0', 'data-task': task.id,
      title: queued ? `排队第 ${task.position} 位：${task.prompt || MODE_LABEL[task.mode]}` : `${task.stage}：${task.prompt || MODE_LABEL[task.mode]}`,
      onclick: () => select({ type: 'task', id: task.id }),
      onkeydown: (e) => { if (e.key === 'Enter') select({ type: 'task', id: task.id }); },
    },
    ring,
    h('span', { class: 't-text', text: queued ? `第${task.position}位` : `${Math.round(pct)}%` }),
    h('button', {
      type: 'button', class: 'thumb-x', title: queued ? '取消排队' : '停止', 'aria-label': queued ? '取消排队' : '停止',
      onclick: (e) => { e.stopPropagation(); stopTask(task.id); },
    }, icon('i-close')));
    return node;
  }

  function updateTaskThumb(task) {
    const node = els.track.querySelector(`[data-task="${task.id}"]`);
    if (!node) { renderStrip(); return; }
    const queued = (task.position ?? 0) > 0;
    if (queued !== node.classList.contains('queued')) { renderStrip(); return; }
    const pct = displayPercent(task);
    const C = 2 * Math.PI * 17;
    const fg = node.querySelector('.fg');
    if (fg) fg.setAttribute('stroke-dashoffset', (C * (1 - pct / 100)).toFixed(2));
    const text = node.querySelector('.t-text');
    if (text) text.textContent = queued ? `第${task.position}位` : `${Math.round(pct)}%`;
    node.classList.toggle('stopping', task.status === 'stopping');
  }

  // ---------------------------------------------------------------- 进度平滑
  function displayPercent(task) {
    const d = state.disp.get(task.id);
    const value = d ? d.value : task.percent;
    return clamp(value, 0, 100);
  }

  function tickProgress() {
    let changed = false;
    for (const task of state.tasks.values()) {
      const d = state.disp.get(task.id) || { value: task.percent };
      const target = Math.max(task.percent, d.value);
      let next = target;
      if ((task.position ?? 0) === 0 && task.status !== 'stopping') {
        const cap = Math.max(task.cap || 0, task.percent);
        if (next < cap) next += (cap - next) * 0.03; // 长阶段里缓慢推进，避免进度“卡住”
      }
      if (Math.abs(next - d.value) > 0.01) { d.value = next; changed = true; }
      state.disp.set(task.id, d);
    }
    if (changed) {
      for (const task of state.tasks.values()) updateTaskThumb(task);
      const sel = state.selection;
      if (sel.type === 'task' && state.tasks.has(sel.id)) updateTaskView(state.tasks.get(sel.id));
    }
  }

  // ---------------------------------------------------------------- 舞台布局
  function stageBox() {
    const cs = getComputedStyle(els.stage);
    const w = els.stage.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
    const hgt = els.stage.clientHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom);
    return { w: Math.max(120, w), h: Math.max(120, hgt) };
  }

  function planLayout(aw, ah, n) {
    const { w, h: hh } = stageBox();
    const pad = Math.round(clamp(Math.min(w, hh) * 0.035, 14, 32));
    const cols = n <= 1 ? 1 : (n === 2 ? (aw >= ah * 1.15 ? 1 : 2) : 2);
    const rows = Math.ceil(n / cols);
    const gap = n > 1 ? Math.round(pad * 0.6) : 0;
    const fit = (maxW, maxH) => {
      const cw = (maxW - gap * (cols - 1)) / cols;
      const ch = (maxH - gap * (rows - 1)) / rows;
      return Math.max(0.01, Math.min(cw / aw, ch / ah));
    };
    const below = fit(w - pad * 2, hh - pad * 2 - LABEL_H - GAP_V);
    const side = fit(w - pad * 2 - LABEL_SIDE_W - GAP_H, hh - pad * 2);
    const useSide = side > below * 1.12;
    const s = useSide ? side : below;
    return {
      pad, cols, rows, gap, side: useSide,
      cw: Math.max(48, Math.floor(aw * s)), ch: Math.max(48, Math.floor(ah * s)),
    };
  }

  let layoutInfo = null; // { aw, ah, n }

  function applyLayout() {
    if (!layoutInfo || els.view.hidden) return;
    const { aw, ah, n } = layoutInfo;
    const plan = planLayout(aw, ah, n);
    els.view.classList.toggle('side', plan.side);
    els.sheet.style.setProperty('--mat-pad', `${plan.pad}px`);
    els.sheet.classList.toggle('grid', n > 1);
    els.sheet.style.gridTemplateColumns = n > 1 ? `repeat(${plan.cols}, ${plan.cw}px)` : '';
    for (const art of els.sheet.querySelectorAll(':scope > .art')) {
      art.style.width = `${plan.cw}px`;
      art.style.height = `${plan.ch}px`;
      art.classList.toggle('small', n > 1 && plan.cw < 300);
    }
    const sheetW = plan.cols * plan.cw + (plan.cols - 1) * plan.gap + plan.pad * 2;
    els.label.style.setProperty('--label-w', `${Math.max(320, sheetW)}px`);
  }

  // ---------------------------------------------------------------- 舞台渲染
  let taskSlots = null; // 任务视图中各张的 DOM 与状态

  function renderStage() {
    let sel = state.selection;
    if (sel.type === 'record' && !state.records.has(sel.id)) sel = state.selection = { type: 'home' };
    if (sel.type === 'task' && !state.tasks.has(sel.id)) {
      sel = state.selection = state.sets.has(sel.id) ? { type: 'set', taskId: sel.id } : { type: 'home' };
    }
    if (sel.type === 'set' && !state.sets.has(sel.taskId)) sel = state.selection = { type: 'home' };

    const home = sel.type === 'home';
    els.home.hidden = !home;
    els.view.hidden = home;
    taskSlots = null;
    if (home) {
      layoutInfo = null;
      renderHome();
      return;
    }
    // 重新播放入场动画
    els.view.style.animation = 'none';
    void els.view.offsetWidth;
    els.view.style.animation = '';
    if (sel.type === 'record') buildRecordView(state.records.get(sel.id));
    else if (sel.type === 'task') buildTaskView(state.tasks.get(sel.id));
    else if (sel.type === 'set') buildSetView(state.sets.get(sel.taskId));
    applyLayout();
  }

  function artTool(name, title, onclick) {
    return h('button', { type: 'button', class: 'icon-btn', title, 'aria-label': title,
      onclick: (e) => { e.stopPropagation(); onclick(e); } }, icon(name));
  }

  function mainImage(src, alt) {
    const img = h('img', { class: 'art-main', alt: alt || '', draggable: 'false', decoding: 'async' });
    img.addEventListener('load', () => img.classList.add('loaded'), { once: true });
    img.src = src;
    if (img.complete && img.naturalWidth) img.classList.add('loaded');
    return img;
  }

  function buildRecordView(rec) {
    const aw = rec.width || 1024;
    const ah = rec.height || 1024;
    layoutInfo = { aw, ah, n: 1 };
    const art = h('div', { class: 'art clickable' });
    art.append(mainImage(rec.image_url, rec.prompt));
    if (state.compare && rec.reference_url) {
      art.classList.remove('clickable');
      attachCompare(art, rec);
    } else {
      art.addEventListener('click', () => openLightbox(rec.id));
    }
    const tools = h('div', { class: 'art-tools' },
      rec.reference_url ? artTool('i-compare', state.compare ? '退出对比' : '对比原图', () => toggleCompare()) : null,
      artTool('i-expand', '查看大图', () => openLightbox(rec.id)),
      artTool('i-download', '保存原图', () => download(rec)));
    art.append(tools);
    els.sheet.replaceChildren(art);

    els.labelTitle.textContent = promptTitle(rec);
    els.labelTitle.classList.toggle('muted', !rec.prompt);
    els.favBtn.hidden = false;
    setFav(rec.favorite);
    const style = stylePreset(rec.style);
    const parts = [`No.${String(rec.id).padStart(4, '0')}`, MODE_LABEL[rec.mode] || rec.mode];
    if (rec.style && rec.style !== 'none') parts.push(style.label);
    const size = sizeText(rec);
    if (size) parts.push(size);
    parts.push(formatTime(rec.created_at));
    setMeta(parts);
    setAi(rec.resolved_prompt && rec.resolved_prompt !== rec.prompt ? rec.resolved_prompt : '');

    const actions = [
      actionBtn('i-again', '再来一张', () => variation(rec.id, 1), '保持描述与设置，换一种画法'),
      actionBtn('i-edit', '以此继续改', () => useAsReference(rec, 'img2img'), '把这张作品当作参考图继续修改'),
      actionBtn('i-mask', '局部重绘', () => useAsReference(rec, 'inpaint'), '只重画涂抹的部分，其余保持不变'),
      actionBtn('i-reuse', '复用描述', () => reusePrompt(rec), '把描述与风格填回输入框'),
    ];
    if (rec.reference_url) {
      const cmp = actionBtn('i-compare', state.compare ? '退出对比' : '对比原图', () => toggleCompare());
      if (state.compare) cmp.classList.add('on');
      actions.push(cmp);
    }
    actions.push(deleteBtn(rec));
    els.labelActions.replaceChildren(...actions);
  }

  function attachCompare(art, rec) {
    const before = h('img', { class: 'art-before', alt: '原图', draggable: 'false', src: rec.reference_url });
    const handle = h('div', { class: 'compare-handle', 'aria-hidden': 'true' });
    const hit = h('div', { class: 'compare-hit', role: 'slider', tabindex: '0', 'aria-label': '拖动对比原图与新作',
      'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': '50' });
    art.style.setProperty('--split', '50%');
    const setSplit = (clientX) => {
      const r = art.getBoundingClientRect();
      const pct = clamp(((clientX - r.left) / r.width) * 100, 0, 100);
      art.style.setProperty('--split', `${pct}%`);
      hit.setAttribute('aria-valuenow', String(Math.round(pct)));
    };
    let dragging = false;
    hit.addEventListener('pointerdown', (e) => { dragging = true; hit.setPointerCapture(e.pointerId); setSplit(e.clientX); });
    hit.addEventListener('pointermove', (e) => { if (dragging || e.pointerType === 'mouse') setSplit(e.clientX); });
    hit.addEventListener('pointerup', () => { dragging = false; });
    hit.addEventListener('keydown', (e) => {
      const now = parseFloat(art.style.getPropertyValue('--split')) || 50;
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        e.preventDefault();
        e.stopPropagation();
        const next = clamp(now + (e.key === 'ArrowLeft' ? -5 : 5), 0, 100);
        art.style.setProperty('--split', `${next}%`);
        hit.setAttribute('aria-valuenow', String(next));
      }
    });
    art.append(before, handle, hit);
  }

  function toggleCompare() {
    state.compare = !state.compare;
    renderStage();
  }

  function actionBtn(name, text, onclick, title) {
    return h('button', { type: 'button', class: 'text-btn', title: title || text, onclick }, icon(name), h('span', { text }));
  }

  function deleteBtn(rec) {
    let armed = null;
    const label = h('span', { text: '删除' });
    const btn = h('button', { type: 'button', class: 'text-btn danger', title: '删除这幅作品' }, icon('i-trash'), label);
    btn.addEventListener('click', async () => {
      if (!armed) {
        label.textContent = '再点一次删除';
        btn.classList.add('on');
        armed = setTimeout(() => { armed = null; label.textContent = '删除'; btn.classList.remove('on'); }, 3000);
        return;
      }
      clearTimeout(armed);
      armed = null;
      btn.disabled = true;
      try {
        await api(`/api/history/${rec.id}`, { method: 'DELETE' });
        removeRecord(rec.id);
        toast('已删除');
      } catch (err) {
        btn.disabled = false;
        toast(err.message, 'error');
      }
    });
    return btn;
  }

  function setFav(on) {
    els.favBtn.setAttribute('aria-pressed', String(Boolean(on)));
    els.favBtn.title = on ? '取消收藏（F）' : '收藏（F）';
  }

  function setMeta(parts) {
    els.labelMeta.replaceChildren();
    parts.filter(Boolean).forEach((part, i) => {
      if (i) els.labelMeta.append(h('span', { class: 'dot', text: '·' }));
      els.labelMeta.append(document.createTextNode(part));
    });
  }

  function setAi(text) {
    const was = els.labelAiText.textContent;
    els.labelAiText.textContent = text || '';
    els.labelAi.hidden = !text;
    if (!text || text !== was) els.labelAi.open = false;
  }

  // ---- 任务视图（生成中）
  function buildTaskView(task) {
    const aspect = task.width && task.height ? [task.width, task.height]
      : (() => { const p = aspectPreset(task.aspect); return [p.width, p.height]; })();
    layoutInfo = { aw: aspect[0], ah: aspect[1], n: task.count };
    taskSlots = [];
    const nodes = [];
    for (let i = 0; i < task.count; i += 1) {
      const node = h('div', { class: 'art' });
      taskSlots.push({ node, kind: null, id: null });
      nodes.push(node);
    }
    els.sheet.replaceChildren(...nodes);
    els.favBtn.hidden = true;
    els.labelTitle.textContent = promptTitle(task);
    els.labelTitle.classList.toggle('muted', !task.prompt);
    els.labelActions.dataset.key = '';
    updateTaskView(task);
  }

  function slotSpec(task, i) {
    const ids = taskRecordIds(task.id);
    const id = ids[i];
    if (id != null && state.records.has(id)) return { kind: 'done', id };
    const queued = (task.position ?? 0) > 0;
    if (queued) return { kind: 'idle', text: task.count === 1 || i === 0 ? `排队第 ${task.position} 位` : '等待中' };
    if (i < task.done_count) return { kind: 'idle', text: '已完成' };
    const running = task.status === 'running' || task.status === 'stopping';
    if ((running && i === task.index) || (!running && i === 0) || task.count === 1) return { kind: 'active' };
    return { kind: 'idle', text: '等待中' };
  }

  function slotPercent(task, i) {
    const overall = displayPercent(task);
    if (task.count === 1) return overall;
    if (task.status !== 'running' && task.status !== 'stopping') return overall;
    const offset = task.rewrite ? 14 : 0;
    const share = (100 - offset) / task.count;
    return clamp(((overall - offset - share * i) / share) * 100, 0, 99.5);
  }

  function updateTaskView(task) {
    if (!taskSlots || taskSlots.length !== task.count) { renderStage(); return; }
    taskSlots.forEach((slot, i) => {
      const spec = slotSpec(task, i);
      const key = spec.kind === 'done' ? `done:${spec.id}` : spec.kind;
      if (slot.key !== key) {
        slot.key = key;
        fillSlot(slot, spec, task);
      }
      if (spec.kind === 'idle') {
        const t = slot.node.querySelector('.art-waiting');
        if (t) t.textContent = spec.text;
      } else if (spec.kind === 'active') {
        const pct = slotPercent(task, i);
        slot.percent.textContent = `${Math.floor(pct)}%`;
        slot.stage.textContent = task.status === 'stopping' ? '正在停止' : task.stage;
        slot.bar.style.width = `${pct}%`;
        const src = state.previews.get(task.id);
        if (src && slot.preview.dataset.src !== src && (task.status === 'running' || task.status === 'stopping')) {
          slot.preview.dataset.src = src;
          slot.preview.src = src;
          slot.preview.classList.add('on');
          slot.node.classList.add('has-preview');
        }
        if (slot.preview.classList.contains('on')) {
          slot.preview.style.filter = `blur(${Math.max(0, 7 - pct / 12).toFixed(1)}px) saturate(${(0.6 + pct / 250).toFixed(2)})`;
        }
      }
    });
    {
      const style = stylePreset(task.style);
      const queued = (task.position ?? 0) > 0;
      const parts = [MODE_LABEL[task.mode]];
      if (task.style && task.style !== 'none') parts.push(style.label);
      const size = sizeText(task);
      if (size) parts.push(size);
      if (task.count > 1) parts.push(`共 ${task.count} 张`);
      parts.push(queued ? `排队第 ${task.position} 位` : (task.status === 'stopping' ? '正在停止' : '生成中'));
      setMeta(parts);
      setAi(task.resolved_prompt && task.resolved_prompt !== task.prompt ? task.resolved_prompt : '');
      const key = `${queued}:${task.status === 'stopping'}`;
      if (els.labelActions.dataset.key !== `${task.id}:${key}`) {
        els.labelActions.dataset.key = `${task.id}:${key}`;
        const btn = actionBtn('i-stop', queued ? '取消排队' : (task.count > 1 ? '停止这一组' : '停止'), () => stopTask(task.id));
        btn.disabled = task.status === 'stopping';
        els.labelActions.replaceChildren(btn);
      }
    }
  }

  function fillSlot(slot, spec, task) {
    const node = slot.node;
    node.className = 'art';
    node.replaceChildren();
    node.onclick = null;
    if (spec.kind === 'done') {
      const rec = state.records.get(spec.id);
      node.classList.add('clickable');
      node.append(mainImage(rec.image_url, rec.prompt));
      node.onclick = () => select({ type: 'record', id: rec.id });
      return;
    }
    node.classList.add('pending');
    const wash = h('div', { class: 'ink-wash', 'aria-hidden': 'true' }, h('span'), h('span'), h('span'));
    if (spec.kind === 'idle') {
      node.classList.add('idle');
      node.append(wash, h('div', { class: 'art-state' }, h('div', { class: 'art-waiting', text: spec.text })));
      return;
    }
    slot.preview = h('img', { class: 'art-preview', alt: '', draggable: 'false' });
    slot.percent = h('div', { class: 'art-percent', text: '0%' });
    slot.stage = h('div', { class: 'art-stage', text: task.stage || '' });
    slot.bar = h('span');
    node.append(wash, slot.preview, h('div', { class: 'art-state' }, slot.percent, slot.stage),
      h('div', { class: 'art-progress' }, slot.bar));
  }

  // ---- 一组作品
  function buildSetView(set) {
    const recs = set.ids.map((id) => state.records.get(id)).filter(Boolean);
    if (!recs.length) { state.selection = { type: 'home' }; renderStage(); return; }
    const first = recs[0];
    layoutInfo = { aw: first.width || 1024, ah: first.height || 1024, n: recs.length };
    els.sheet.replaceChildren(...recs.map((rec) => {
      const art = h('div', { class: 'art clickable', title: '查看这一张' });
      art.append(mainImage(rec.image_url, rec.prompt));
      art.addEventListener('click', () => select({ type: 'record', id: rec.id }));
      return art;
    }));
    els.favBtn.hidden = true;
    els.labelTitle.textContent = promptTitle(first);
    els.labelTitle.classList.toggle('muted', !first.prompt);
    const parts = [`一组 ${recs.length} 幅`, MODE_LABEL[first.mode]];
    if (first.style && first.style !== 'none') parts.push(stylePreset(first.style).label);
    parts.push(formatTime(first.created_at));
    setMeta(parts);
    setAi(first.resolved_prompt && first.resolved_prompt !== first.prompt ? first.resolved_prompt : '');
    els.labelActions.dataset.key = '';
    els.labelActions.replaceChildren(
      actionBtn('i-again', '再来一组', () => variation(first.id, recs.length), '保持描述与设置，再画一组'),
      actionBtn('i-reuse', '复用描述', () => reusePrompt(first)),
    );
  }

  // ---------------------------------------------------------------- 作品操作
  function download(rec) {
    const a = h('a', { href: `${rec.image_url}?download=1`, download: `ChromaStudio-${fileStamp(rec.created_at)}.png` });
    document.body.append(a);
    a.click();
    a.remove();
  }

  async function toggleFavorite(id, value) {
    const rec = state.records.get(id);
    if (!rec) return;
    const next = value ?? !rec.favorite;
    rec.favorite = next; // 先行更新，失败再回滚
    onRecordChanged(rec);
    try {
      const data = await api(`/api/history/${id}/favorite`, { method: 'POST', json: { favorite: next } });
      remember(data.record);
      onRecordChanged(data.record);
    } catch (err) {
      rec.favorite = !next;
      onRecordChanged(rec);
      toast(err.message, 'error');
    }
  }

  function onRecordChanged(rec) {
    remember(rec);
    const sel = selectedRecord();
    if (sel && sel.id === rec.id) setFav(rec.favorite);
    renderStrip();
    const card = els.albumGrid.querySelector(`[data-id="${rec.id}"] .card-star`);
    if (card) {
      card.classList.toggle('on', rec.favorite);
      card.setAttribute('aria-pressed', String(rec.favorite));
    }
  }

  function removeRecord(id) {
    const index = state.items.indexOf(id);
    state.items = state.items.filter((x) => x !== id);
    state.records.delete(id);
    state.album.ids = state.album.ids.filter((x) => x !== id);
    for (const [taskId, set] of state.sets) {
      set.ids = set.ids.filter((x) => x !== id);
      if (!set.ids.length) state.sets.delete(taskId);
    }
    const card = els.albumGrid.querySelector(`[data-id="${id}"]`);
    if (card) card.remove();
    state.total = Math.max(0, state.total - 1);
    renderAlbumCount();
    const sel = state.selection;
    if (sel.type === 'record' && sel.id === id) {
      const next = state.items[Math.min(Math.max(0, index), state.items.length - 1)];
      state.selection = next != null ? { type: 'record', id: next } : { type: 'home' };
      state.compare = false;
      renderStage();
    } else if (sel.type === 'set') {
      renderStage();
    }
    if (state.lightbox.open) {
      const ids = state.lightbox.ids.filter((x) => x !== id);
      if (!ids.length) closeLightbox();
      else { state.lightbox.ids = ids; state.lightbox.index = Math.min(state.lightbox.index, ids.length - 1); showLightbox(); }
    }
    renderStrip();
  }

  async function variation(recordId, count) {
    try {
      const data = await api('/api/generate', { method: 'POST', json: { variation_of: String(recordId), count: String(count) } });
      acceptTask(data.task);
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  async function useAsReference(rec, mode) {
    try {
      const res = await fetch(rec.image_url);
      if (!res.ok) throw new Error();
      const blob = await res.blob();
      await setReference(blob, { mode, quiet: true });
      els.prompt.value = '';
      autoGrow();
      if (mode === 'inpaint') {
        await openPainter();
      } else {
        toast('已把这幅作品设为参考图，说说想怎么改吧');
        els.prompt.focus();
      }
    } catch {
      toast('读取这幅作品失败，请重试。', 'error');
    }
  }

  function reusePrompt(rec) {
    els.prompt.value = rec.prompt || '';
    autoGrow();
    if (rec.style && state.meta.styles.some((s) => s.key === rec.style)) setStyle(rec.style);
    if (rec.mode === 'txt2img' && rec.aspect && state.meta.aspects.some((a) => a.key === rec.aspect)) setAspect(rec.aspect);
    els.prompt.focus();
    els.prompt.setSelectionRange(els.prompt.value.length, els.prompt.value.length);
    toast('已填入描述');
  }

  async function stopTask(taskId) {
    try {
      await api('/api/stop', { method: 'POST', json: taskId ? { task_id: taskId } : {} });
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  // ---------------------------------------------------------------- 输入区
  function setMode(mode, { silent = false } = {}) {
    state.mode = mode;
    store.set('cs.mode', mode);
    for (const btn of els.modes.querySelectorAll('.mode')) {
      btn.setAttribute('aria-selected', String(btn.dataset.mode === mode));
    }
    els.prompt.placeholder = PLACEHOLDER[mode];
    const refMode = mode !== 'txt2img';
    els.refSlot.hidden = !refMode;
    els.aspectWrap.hidden = refMode;
    els.denoisePill.hidden = !refMode;
    if (refMode) syncDenoise();
    renderRef();
    if (!silent && mode === 'inpaint' && state.ref && !hasMask()) {
      els.refPaint.classList.remove('needs');
      void els.refPaint.offsetWidth;
      els.refPaint.classList.add('needs');
    }
  }

  function syncDenoise() {
    const mode = state.mode === 'inpaint' ? 'inpaint' : 'img2img';
    const range = denoiseRange(mode);
    const value = clamp(state.denoise[mode], range.min, range.max);
    els.denoise.min = String(range.min);
    els.denoise.max = String(range.max);
    els.denoise.step = '0.01';
    els.denoise.value = String(value);
    els.denoiseLo.textContent = SLIDER_ENDS[mode][0];
    els.denoiseHi.textContent = SLIDER_ENDS[mode][1];
    els.denoisePill.title = mode === 'inpaint' ? '涂抹区域：贴合周围 ↔ 完全重画' : '贴近原图 ↔ 大胆改变';
    fillRange(els.denoise);
  }

  function fillRange(input) {
    const min = parseFloat(input.min); const max = parseFloat(input.max);
    const pct = ((parseFloat(input.value) - min) / (max - min)) * 100;
    input.style.setProperty('--fill', `${clamp(pct, 0, 100)}%`);
  }

  function hasMask() { return Boolean(state.mask && state.mask.coverage > 0); }

  function renderRef() {
    const ref = state.ref;
    els.refTile.classList.toggle('empty', !ref);
    els.refThumb.hidden = !ref;
    els.refEmpty.hidden = Boolean(ref);
    els.refRemove.hidden = !ref;
    if (ref) {
      if (els.refThumb.getAttribute('src') !== ref.url) els.refThumb.src = ref.url;
    } else {
      els.refThumb.removeAttribute('src');
    }
    const inpaint = state.mode === 'inpaint';
    els.refPaint.hidden = !(inpaint && ref);
    els.refPaintText.textContent = hasMask() ? `已涂抹 ${Math.max(1, Math.round(state.mask.coverage * 100))}%` : '涂抹区域';
    els.refTile.title = !ref ? '添加图片（也可拖入或粘贴）' : (inpaint ? '涂抹需要重画的地方' : '更换图片');
    // 缩略图上叠加涂抹区域
    const showMask = inpaint && ref && hasMask();
    els.refMask.hidden = !showMask;
    if (showMask) {
      const c = els.refMask;
      const w = 140;
      const k = w / Math.max(state.mask.width, state.mask.height);
      c.width = Math.max(1, Math.round(state.mask.width * k));
      c.height = Math.max(1, Math.round(state.mask.height * k));
      const ctx = c.getContext('2d');
      ctx.clearRect(0, 0, c.width, c.height);
      ctx.globalAlpha = 0.6;
      ctx.drawImage(state.mask.canvas, 0, 0, c.width, c.height);
    }
  }

  function loadImageSize(url) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.onload = () => resolve({ width: img.naturalWidth, height: img.naturalHeight });
      img.onerror = () => reject(new Error('图片无法读取'));
      img.src = url;
    });
  }

  async function setReference(file, { mode, quiet = false } = {}) {
    if (!file) return;
    const type = (file.type || '').toLowerCase();
    if (type && !SAFE_IMAGE_TYPES.includes(type)) {
      toast('只支持 PNG / JPG / WEBP 图片。', 'error');
      return;
    }
    if (file.size > state.meta.max_upload_bytes) {
      toast('图片太大了（上限 30MB），换一张试试。', 'error');
      return;
    }
    const url = URL.createObjectURL(file);
    let size;
    try {
      size = await loadImageSize(url);
    } catch {
      URL.revokeObjectURL(url);
      toast('这张图片无法读取，换一张试试。', 'error');
      return;
    }
    if (state.ref) URL.revokeObjectURL(state.ref.url);
    state.ref = { blob: file, url, width: size.width, height: size.height };
    state.mask = null; // 涂抹区域属于旧图
    const nextMode = mode || (state.mode === 'txt2img' ? 'img2img' : state.mode);
    setMode(nextMode, { silent: true });
    if (!quiet) toast(nextMode === 'inpaint' ? '已添加图片，涂抹需要重画的地方' : '已添加图片，说说想怎么改吧');
    renderRef();
  }

  function clearReference() {
    if (state.ref) URL.revokeObjectURL(state.ref.url);
    state.ref = null;
    state.mask = null;
    renderRef();
  }

  // ---- 涂抹
  let painter = null;

  async function openPainter() {
    if (!state.ref) { els.fileInput.click(); return; }
    if (!painter) painter = new window.MaskPainter(els.painter);
    closeMenus();
    try {
      const result = await painter.open({ src: state.ref.url, ops: state.mask ? state.mask.ops : [] });
      if (result) {
        state.mask = result.coverage > 0 || result.ops.length ? result : null;
        if (state.mode !== 'inpaint') setMode('inpaint', { silent: true });
        renderRef();
        if (!hasMask()) toast('还没有涂抹任何区域', 'info');
        else els.prompt.focus();
      }
    } catch (err) {
      toast(err.message || '无法打开涂抹', 'error');
    }
  }

  // ---- 菜单
  function buildMenus() {
    els.aspectMenu.replaceChildren(...state.meta.aspects.map((a) => {
      const k = 16 / Math.max(a.width, a.height);
      return h('button', {
        type: 'button', class: 'menu-item', role: 'menuitemradio', 'data-key': a.key,
        'aria-checked': String(a.key === state.aspect),
        onclick: () => { setAspect(a.key); closeMenus(); els.prompt.focus(); },
      },
      h('span', { class: 'menu-icon' }, h('span', { class: 'ratio-icon', vars: { '--rw': `${Math.round(a.width * k)}px`, '--rh': `${Math.round(a.height * k)}px` } })),
      h('span', { text: a.label.replace(/\s*\d+:\d+$/, '') }),
      h('span', { class: 'menu-sub', text: a.key }),
      icon('i-check', 'menu-check'));
    }));
    els.styleMenu.replaceChildren(...state.meta.styles.map((s) => h('button', {
      type: 'button', class: 'style-item', role: 'menuitemradio', 'data-key': s.key,
      'aria-checked': String(s.key === state.style),
      onclick: () => { setStyle(s.key); closeMenus(); els.prompt.focus(); },
    }, h('span', { class: 'swatch', vars: { '--sw': s.swatch } }), h('span', { text: s.label }))));

    const counts = [1, 2, 3, 4].filter((n) => n <= state.meta.max_count);
    state.count = clamp(state.count, 1, state.meta.max_count);
    els.countPill.replaceChildren(h('span', { class: 'pill-key', text: '张数' }), ...counts.map((n) => h('button', {
      type: 'button', class: 'count-opt', role: 'radio', 'aria-checked': String(n === state.count), text: String(n),
      onclick: () => { state.count = n; store.set('cs.count', n); renderCount(); },
    })));
    // 元数据来自服务器后才校验并保存（启动前的默认元数据里风格不全）
    const fromServer = state.meta !== DEFAULT_META;
    setAspect(state.aspect, { persist: fromServer });
    setStyle(state.style, { persist: fromServer });
  }

  function renderCount() {
    for (const btn of els.countPill.querySelectorAll('.count-opt')) {
      btn.setAttribute('aria-checked', String(Number(btn.textContent) === state.count));
    }
  }

  function setAspect(key, { persist = true } = {}) {
    const preset = aspectPreset(key);
    if (persist) {
      state.aspect = preset.key;
      store.set('cs.aspect', preset.key);
    }
    const k = 14 / Math.max(preset.width, preset.height);
    els.aspectIcon.style.setProperty('--rw', `${Math.round(preset.width * k)}px`);
    els.aspectIcon.style.setProperty('--rh', `${Math.round(preset.height * k)}px`);
    els.aspectLabel.textContent = preset.key;
    els.aspectBtn.title = `画幅：${preset.label}`;
    for (const item of els.aspectMenu.querySelectorAll('.menu-item')) {
      item.setAttribute('aria-checked', String(item.dataset.key === preset.key));
    }
  }

  function setStyle(key, { persist = true } = {}) {
    const preset = stylePreset(key);
    if (persist) {
      state.style = preset.key;
      store.set('cs.style', preset.key);
    }
    els.styleSwatch.style.setProperty('--sw', preset.swatch);
    els.styleLabel.textContent = preset.label;
    for (const item of els.styleMenu.querySelectorAll('.style-item')) {
      item.setAttribute('aria-checked', String(item.dataset.key === preset.key));
    }
  }

  function renderSmart() {
    const available = Boolean(state.vlm && state.vlm.available);
    const on = available && state.smart;
    els.smartBtn.setAttribute('aria-checked', String(on));
    els.smartBtn.disabled = !available;
    els.smartBtn.title = available
      ? (on ? '智能理解已开启：先用本地视觉模型把你的中文理解成精准的画面描述（完全离线，用完即关）'
        : '智能理解已关闭：描述将直接交给绘画引擎（英文描述效果更好）')
      : `本地理解模型暂不可用${state.vlm && state.vlm.reason ? `：${state.vlm.reason}` : ''}`;
  }

  function toggleMenu(btn, menu) {
    const open = menu.hidden;
    closeMenus();
    if (open) {
      menu.hidden = false;
      btn.setAttribute('aria-expanded', 'true');
      const checked = menu.querySelector('[aria-checked="true"]') || menu.querySelector('button');
      if (checked) checked.focus({ preventScroll: true });
    }
  }

  function closeMenus() {
    for (const [btn, menu] of [[els.aspectBtn, els.aspectMenu], [els.styleBtn, els.styleMenu], [els.statusPill, els.statusPop]]) {
      menu.hidden = true;
      btn.setAttribute('aria-expanded', 'false');
    }
  }

  function anyMenuOpen() {
    return !els.aspectMenu.hidden || !els.styleMenu.hidden || !els.statusPop.hidden;
  }

  function autoGrow() {
    const ta = els.prompt;
    ta.style.height = 'auto';
    ta.style.height = `${Math.min(ta.scrollHeight, 200)}px`;
  }

  function renderGenButton() {
    const busy = state.tasks.size > 0;
    const full = state.tasks.size >= state.meta.max_queue;
    els.genLabel.textContent = busy ? '加入队列' : '生成';
    els.genBtn.classList.toggle('queue', busy);
    els.genBtn.disabled = state.submitting || full || !state.connected;
    els.genBtn.title = full ? `队列已满（最多 ${state.meta.max_queue} 组）` : (busy ? '排在当前任务之后依次生成' : '开始生成（Enter）');
    els.stopBtn.hidden = !busy;
    els.stopBtn.title = state.tasks.size > 1 ? '停止全部任务（包括排队中的）' : '停止当前任务';
  }

  async function submit() {
    if (state.submitting) return;
    const prompt = els.prompt.value.trim();
    const mode = state.mode;
    if (prompt.length > state.meta.max_prompt_chars) {
      toast(`描述太长了（上限 ${state.meta.max_prompt_chars} 字）。`, 'error');
      return;
    }
    if (mode === 'txt2img' && !prompt) {
      toast('先写一句想要的画面吧。');
      els.prompt.focus();
      return;
    }
    if (mode !== 'txt2img' && !state.ref) {
      toast('先添加一张要修改的图片。');
      els.fileInput.click();
      return;
    }
    if (mode === 'inpaint' && !hasMask()) {
      toast('先涂抹需要重画的地方。');
      openPainter();
      return;
    }

    const form = new FormData();
    form.append('prompt', prompt);
    form.append('style', state.style);
    form.append('count', String(state.count));
    form.append('smart', state.smart && state.vlm.available ? '1' : '0');
    if (mode === 'txt2img') {
      form.append('aspect', state.aspect);
    } else {
      form.append('denoise', els.denoise.value);
      form.append('image', state.ref.blob, 'reference');
    }
    state.submitting = true;
    renderGenButton();
    try {
      if (mode === 'inpaint') {
        const blob = await window.MaskPainter.exportPng(state.mask.canvas);
        form.append('mask', blob, 'mask.png');
      }
      const data = await api('/api/generate', { method: 'POST', body: form });
      acceptTask(data.task);
    } catch (err) {
      toast(err.message, 'error');
    } finally {
      state.submitting = false;
      renderGenButton();
    }
  }

  function acceptTask(task) {
    if (!task) return;
    state.tasks.set(task.id, task);
    state.disp.set(task.id, { value: task.percent || 0 });
    select({ type: 'task', id: task.id }, { auto: true });
    renderStatus();
    if ((task.position ?? 0) > 0) toast(`已加入队列，排在第 ${task.position} 位`);
  }

  // ---------------------------------------------------------------- 作品集
  function openAlbum() {
    closeMenus();
    state.album.open = true;
    els.album.hidden = false;
    if (!state.album.loaded) loadAlbum(true);
    else renderAlbumStats();
    setTimeout(() => els.albumSearch.focus({ preventScroll: true }), 50);
  }

  function closeAlbum() {
    state.album.open = false;
    els.album.hidden = true;
    els.prompt.focus({ preventScroll: true });
  }

  function renderAlbumStats() {
    els.albumStats.textContent = state.total ? `共 ${state.total} 幅 · 收藏 ${state.favorites}` : '';
  }

  async function loadAlbum(reset) {
    const album = state.album;
    if (album.loading && !reset) return;
    const token = ++album.token;
    album.loading = true;
    if (reset) {
      album.ids = [];
      album.hasMore = false;
      els.albumGrid.replaceChildren();
      els.albumEmpty.hidden = true;
    }
    els.albumMore.hidden = false;
    const params = new URLSearchParams({ limit: String(ALBUM_PAGE) });
    if (album.filter === 'favorite') params.set('favorite', '1');
    else if (album.filter !== 'all') params.set('mode', album.filter);
    if (album.q) params.set('q', album.q);
    if (!reset && album.ids.length) params.set('before', String(album.ids[album.ids.length - 1]));
    try {
      const data = await api(`/api/history?${params}`);
      if (token !== album.token) return;
      album.loaded = true;
      state.total = data.total;
      state.favorites = data.favorites;
      renderAlbumCount();
      renderAlbumStats();
      const cards = [];
      for (const rec of data.items) {
        remember(rec);
        if (album.ids.includes(rec.id)) continue;
        album.ids.push(rec.id);
        cards.push(albumCard(rec, cards.length));
      }
      els.albumGrid.append(...cards);
      album.hasMore = data.has_more;
      if (!album.ids.length) {
        els.albumEmpty.hidden = false;
        els.albumEmpty.textContent = album.q ? '没有找到相符的作品' : (album.filter === 'favorite' ? '还没有收藏的作品，看到喜欢的就点亮星星吧' : '这里还空着，去画第一幅吧');
      }
    } catch (err) {
      if (token === album.token) toast(err.message, 'error');
    } finally {
      if (token === album.token) {
        album.loading = false;
        els.albumMore.hidden = !album.hasMore;
      }
    }
  }

  function albumCard(rec, i) {
    const ratio = rec.width && rec.height ? `${rec.width} / ${rec.height}` : '1 / 1';
    const star = h('button', {
      type: 'button', class: `card-star${rec.favorite ? ' on' : ''}`, title: '收藏', 'aria-label': '收藏',
      'aria-pressed': String(Boolean(rec.favorite)),
      onclick: (e) => { e.stopPropagation(); toggleFavorite(rec.id); },
    }, icon('i-star'));
    const img = h('img', { src: rec.thumb_url, alt: rec.prompt || '', loading: 'lazy', draggable: 'false' });
    img.style.aspectRatio = ratio;
    return h('div', {
      class: 'card', role: 'listitem', tabindex: '0', 'data-id': rec.id, title: rec.prompt || '',
      vars: { 'animation-delay': `${Math.min(i, 12) * 28}ms` },
      onclick: () => { closeAlbum(); select({ type: 'record', id: rec.id }); },
      onkeydown: (e) => { if (e.key === 'Enter') { closeAlbum(); select({ type: 'record', id: rec.id }); } },
    },
    img,
    h('div', { class: 'card-cap' },
      h('span', { class: 'card-text', text: promptTitle(rec) }),
      h('span', { class: 'card-mode', text: MODE_LABEL[rec.mode] })),
    star);
  }

  // ---------------------------------------------------------------- 大图
  function openLightbox(id) {
    const ids = state.items.includes(id) ? state.items.slice() : [id];
    state.lightbox = { open: true, ids, index: ids.indexOf(id) };
    els.lightbox.hidden = false;
    showLightbox();
  }

  function showLightbox() {
    const lb = state.lightbox;
    const rec = state.records.get(lb.ids[lb.index]);
    if (!rec) { closeLightbox(); return; }
    els.lbImg.src = rec.image_url;
    els.lbImg.alt = rec.prompt || '';
    els.lbImg.style.animation = 'none';
    void els.lbImg.offsetWidth;
    els.lbImg.style.animation = '';
    els.lbCaption.textContent = promptTitle(rec);
    els.lightbox.querySelector('[data-lb="prev"]').disabled = lb.index <= 0;
    els.lightbox.querySelector('[data-lb="next"]').disabled = lb.index >= lb.ids.length - 1;
  }

  function stepLightbox(delta) {
    const lb = state.lightbox;
    const next = lb.index + delta;
    if (next < 0 || next >= lb.ids.length) return;
    lb.index = next;
    showLightbox();
  }

  function closeLightbox() {
    state.lightbox.open = false;
    els.lightbox.hidden = true;
    els.lbImg.removeAttribute('src');
    const rec = state.records.get(state.lightbox.ids[state.lightbox.index]);
    if (rec && state.items.includes(rec.id) && state.selection.type === 'record' && state.selection.id !== rec.id) {
      select({ type: 'record', id: rec.id });
    }
  }

  // ---------------------------------------------------------------- 实时事件
  let source = null;

  function connect() {
    if (source) source.close();
    source = new EventSource('/api/events');
    source.addEventListener('hello', (e) => onHello(JSON.parse(e.data)));
    source.addEventListener('status', (e) => onStatus(JSON.parse(e.data)));
    source.addEventListener('task', (e) => onTask(JSON.parse(e.data)));
    source.addEventListener('task_end', (e) => onTaskEnd(JSON.parse(e.data)));
    source.addEventListener('done', (e) => onDone(JSON.parse(e.data)));
    source.addEventListener('preview', (e) => onPreview(JSON.parse(e.data)));
    source.addEventListener('record', (e) => { const rec = JSON.parse(e.data); onRecordChanged(rec); });
    source.addEventListener('deleted', (e) => { const { id } = JSON.parse(e.data); if (state.records.has(id)) removeRecord(id); });
    source.onerror = () => {
      if (state.connected) {
        state.connected = false;
        renderStatus();
      }
    };
  }

  function onHello(data) {
    const first = !state.everConnected;
    state.connected = true;
    state.everConnected = true;
    state.meta = { ...DEFAULT_META, ...data };
    if (first) {
      buildMenus();
      setMode(state.mode, { silent: true });
      els.prompt.maxLength = state.meta.max_prompt_chars;
    }
    state.vlm = data.vlm || state.vlm;
    state.diagnostics = data.diagnostics || [];
    setEngine(data.engine);
    // 用服务器上的任务列表替换本地（断线重连时可能错过了事件）
    const live = new Set();
    for (const task of data.tasks || []) {
      live.add(task.id);
      state.tasks.set(task.id, task);
      if (!state.disp.has(task.id)) state.disp.set(task.id, { value: task.percent });
    }
    for (const id of [...state.tasks.keys()]) if (!live.has(id)) state.tasks.delete(id);
    setOnline(data.online);
    renderStatus();
    loadHistory();
  }

  function onStatus(data) {
    state.vlm = data.vlm || state.vlm;
    state.diagnostics = data.diagnostics || [];
    setEngine(data.engine);
    setOnline(data.online);
    renderStatus();
  }

  function onTask(task) {
    const known = state.tasks.has(task.id);
    const prev = state.tasks.get(task.id);
    state.tasks.set(task.id, task);
    if (!state.disp.has(task.id)) state.disp.set(task.id, { value: task.percent });
    if (!known || (prev && (prev.position ?? 0) !== (task.position ?? 0))) {
      renderStrip();
      renderStatus();
    } else {
      updateTaskThumb(task);
    }
    const sel = state.selection;
    if (sel.type === 'task' && sel.id === task.id) updateTaskView(task);
    if (prev && prev.status !== task.status) renderStatus();
  }

  function onDone(data) {
    const rec = remember(data.record);
    addToStrip(rec);
    const list = state.taskRecords.get(data.task_id) || [];
    list[data.index] = rec.id;
    state.taskRecords.set(data.task_id, list);
    state.total += 1;
    renderAlbumCount();
    if (state.album.loaded && state.album.filter === 'all' && !state.album.q && !state.album.ids.includes(rec.id)) {
      state.album.ids.unshift(rec.id);
      els.albumGrid.prepend(albumCard(rec, 0));
      els.albumEmpty.hidden = true;
      renderAlbumStats();
    }
    state.previews.delete(data.task_id);
    renderStrip();
    const sel = state.selection;
    if (sel.type === 'task' && sel.id === data.task_id) {
      const task = state.tasks.get(data.task_id);
      if (task) updateTaskView(task);
    }
  }

  function onPreview(data) {
    state.previews.set(data.task_id, data.src);
    const sel = state.selection;
    if (sel.type === 'task' && sel.id === data.task_id && state.tasks.has(data.task_id)) {
      updateTaskView(state.tasks.get(data.task_id));
    }
  }

  function onTaskEnd(data) {
    const task = state.tasks.get(data.task_id);
    state.tasks.delete(data.task_id);
    state.disp.delete(data.task_id);
    state.previews.delete(data.task_id);
    const ids = (data.record_ids || []).filter((id) => state.records.has(id));
    if (ids.length > 1) {
      const first = state.records.get(ids[0]);
      state.sets.set(data.task_id, { ids, created_at: first.created_at });
    }
    const sel = state.selection;
    if (sel.type === 'task' && sel.id === data.task_id) {
      if (ids.length === 1) state.selection = { type: 'record', id: ids[0] };
      else if (ids.length > 1) state.selection = { type: 'set', taskId: data.task_id };
      else state.selection = state.items.length && state.online ? { type: 'record', id: state.items[0] } : { type: 'home' };
      renderStage();
    }
    if (data.outcome === 'failed') {
      toast(data.message || '生成失败，请重试。', 'error', 9000);
    } else if (data.outcome === 'cancelled') {
      if (task) toast(data.done_count ? `已停止（完成了 ${data.done_count} 张）` : '已停止');
    }
    renderStrip();
    renderStatus();
  }

  // ---------------------------------------------------------------- 事件绑定
  function bind() {
    // 模式
    els.modes.addEventListener('click', (e) => {
      const btn = e.target.closest('.mode');
      if (!btn) return;
      setMode(btn.dataset.mode);
      if (btn.dataset.mode !== 'txt2img' && !state.ref) els.fileInput.click();
      else els.prompt.focus();
    });

    // 输入
    els.prompt.addEventListener('input', autoGrow);
    els.prompt.addEventListener('compositionstart', () => { state.composing = true; });
    els.prompt.addEventListener('compositionend', () => { state.composing = false; });
    els.prompt.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && !state.composing && e.keyCode !== 229) {
        e.preventDefault();
        submit();
      }
    });
    els.composer.addEventListener('submit', (e) => { e.preventDefault(); submit(); });
    els.stopBtn.addEventListener('click', () => stopTask(null));

    // 参考图
    els.refTile.addEventListener('click', () => {
      if (state.ref && state.mode === 'inpaint') openPainter();
      else els.fileInput.click();
    });
    els.refRemove.addEventListener('click', () => { clearReference(); els.prompt.focus(); });
    els.refPaint.addEventListener('click', () => openPainter());
    els.fileInput.addEventListener('change', () => {
      const file = els.fileInput.files && els.fileInput.files[0];
      els.fileInput.value = '';
      if (file) setReference(file);
    });

    // 菜单与开关
    els.aspectBtn.addEventListener('click', () => toggleMenu(els.aspectBtn, els.aspectMenu));
    els.styleBtn.addEventListener('click', () => toggleMenu(els.styleBtn, els.styleMenu));
    els.statusPill.addEventListener('click', () => toggleMenu(els.statusPill, els.statusPop));
    els.smartBtn.addEventListener('click', () => {
      state.smart = !state.smart;
      store.set('cs.smart', state.smart ? '1' : '0');
      renderSmart();
      toast(state.smart ? '智能理解已开启' : '智能理解已关闭：描述将直接交给绘画引擎');
    });
    els.denoise.addEventListener('input', () => {
      const mode = state.mode === 'inpaint' ? 'inpaint' : 'img2img';
      state.denoise[mode] = parseFloat(els.denoise.value);
      store.set(`cs.denoise.${mode}`, els.denoise.value);
      fillRange(els.denoise);
    });
    for (const menu of [els.aspectMenu, els.styleMenu]) {
      menu.addEventListener('keydown', (e) => {
        if (!['ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight'].includes(e.key)) return;
        e.preventDefault();
        const items = [...menu.querySelectorAll('button')];
        const i = items.indexOf(document.activeElement);
        const step = e.key === 'ArrowDown' || e.key === 'ArrowRight' ? 1 : -1;
        items[(i + step + items.length) % items.length].focus();
      });
    }
    document.addEventListener('pointerdown', (e) => {
      if (!anyMenuOpen()) return;
      if (e.target.closest('.popover') || e.target.closest('#aspectBtn, #styleBtn, #statusPill')) return;
      closeMenus();
    });

    const restart = async () => {
      try {
        await api('/api/engine/restart', { method: 'POST' });
        toast('正在重新启动绘画引擎…');
        closeMenus();
      } catch (err) {
        toast(err.message, 'error');
      }
    };
    els.restartBtn.addEventListener('click', restart);
    els.warmRestart.addEventListener('click', restart);
    els.warmDetails.addEventListener('click', () => toggleMenu(els.statusPill, els.statusPop));

    // 示例
    els.examples.replaceChildren(...EXAMPLES.map((text) => h('button', {
      type: 'button', class: 'example', text, title: text,
      onclick: () => {
        if (state.mode !== 'txt2img') setMode('txt2img');
        els.prompt.value = text;
        autoGrow();
        els.prompt.focus();
      },
    })));

    els.favBtn.addEventListener('click', () => {
      const rec = selectedRecord();
      if (!rec) return;
      els.favBtn.classList.remove('pulse');
      void els.favBtn.offsetWidth;
      if (!rec.favorite) els.favBtn.classList.add('pulse');
      toggleFavorite(rec.id);
    });
    document.querySelector('.brand').addEventListener('click', () => select({ type: 'home' }));

    // 作品集
    els.albumBtn.addEventListener('click', openAlbum);
    els.albumClose.addEventListener('click', closeAlbum);
    els.album.addEventListener('click', (e) => { if (e.target === els.album) closeAlbum(); });
    els.albumFilters.addEventListener('click', (e) => {
      const chip = e.target.closest('.chip');
      if (!chip || chip.dataset.filter === state.album.filter) return;
      state.album.filter = chip.dataset.filter;
      for (const c of els.albumFilters.querySelectorAll('.chip')) c.setAttribute('aria-selected', String(c === chip));
      loadAlbum(true);
    });
    let searchTimer = 0;
    els.albumSearch.addEventListener('input', () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => {
        const q = els.albumSearch.value.trim();
        if (q === state.album.q) return;
        state.album.q = q;
        loadAlbum(true);
      }, 280);
    });
    if ('IntersectionObserver' in window) {
      new IntersectionObserver((entries) => {
        if (entries.some((en) => en.isIntersecting) && state.album.open && state.album.hasMore && !state.album.loading) {
          loadAlbum(false);
        }
      }, { root: els.albumBody, rootMargin: '400px' }).observe(els.albumMore);
    }

    // 大图
    els.lightbox.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-lb]');
      if (btn) {
        const act = btn.dataset.lb;
        if (act === 'close') closeLightbox();
        else if (act === 'prev') stepLightbox(-1);
        else if (act === 'next') stepLightbox(1);
        return;
      }
      if (e.target === els.lightbox || e.target.classList.contains('lb-figure')) closeLightbox();
    });

    // 拖放 / 粘贴
    let dragDepth = 0;
    const hasFiles = (e) => e.dataTransfer && [...e.dataTransfer.types].includes('Files');
    window.addEventListener('dragenter', (e) => {
      if (!hasFiles(e) || overlayOpen()) return;
      e.preventDefault();
      dragDepth += 1;
      els.dropOverlay.hidden = false;
    });
    window.addEventListener('dragover', (e) => { if (hasFiles(e)) e.preventDefault(); });
    window.addEventListener('dragleave', () => {
      dragDepth = Math.max(0, dragDepth - 1);
      if (!dragDepth) els.dropOverlay.hidden = true;
    });
    window.addEventListener('drop', (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      dragDepth = 0;
      els.dropOverlay.hidden = true;
      if (overlayOpen()) return;
      const file = [...e.dataTransfer.files].find((f) => f.type.startsWith('image/'));
      if (file) setReference(file);
      else toast('请拖入一张图片。', 'error');
    });
    document.addEventListener('paste', (e) => {
      if (overlayOpen() || !e.clipboardData) return;
      const item = [...e.clipboardData.items].find((it) => it.kind === 'file' && it.type.startsWith('image/'));
      if (!item) return;
      e.preventDefault();
      setReference(item.getAsFile());
    });

    // 键盘
    document.addEventListener('keydown', (e) => {
      if (painter && painter.isOpen) return;
      if (e.key === 'Escape') {
        if (anyMenuOpen()) { closeMenus(); return; }
        if (state.lightbox.open) { closeLightbox(); return; }
        if (state.album.open) { closeAlbum(); return; }
        return;
      }
      if (state.lightbox.open) {
        if (e.key === 'ArrowLeft') stepLightbox(-1);
        else if (e.key === 'ArrowRight') stepLightbox(1);
        return;
      }
      if (isTyping(e.target) || e.ctrlKey || e.metaKey || e.altKey || state.album.open) return;
      const key = e.key.toLowerCase();
      if (key === 'g') { e.preventDefault(); openAlbum(); }
      else if (key === 'f') { const rec = selectedRecord(); if (rec) toggleFavorite(rec.id); }
      else if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') stepSelection(e.key === 'ArrowLeft' ? -1 : 1);
      else if (key === '/') { e.preventDefault(); els.prompt.focus(); }
    });

    // 窗口
    let raf = 0;
    window.addEventListener('resize', () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(applyLayout);
    });
    // 关闭窗口时告诉服务（应用模式下据此回收绘画引擎与显存）
    window.addEventListener('pagehide', () => {
      try { navigator.sendBeacon('/api/bye', new Blob(['{}'], { type: 'application/json' })); } catch { /* 忽略 */ }
    });

    setInterval(tickProgress, 250);
    setInterval(() => {
      if (state.engineSince && !state.online) {
        renderStatus();
      }
    }, 1000);
  }

  function stepSelection(delta) {
    const sel = state.selection;
    if (sel.type !== 'record') {
      if (state.items.length) select({ type: 'record', id: state.items[0] });
      return;
    }
    const i = state.items.indexOf(sel.id);
    const next = state.items[i + delta];
    if (i >= 0 && next != null) select({ type: 'record', id: next });
  }

  // ---------------------------------------------------------------- 启动
  bind();
  buildMenus();
  setMode(state.mode, { silent: true });
  renderCount();
  renderStatus();
  renderStage();
  autoGrow();
  connect();
  els.prompt.focus({ preventScroll: true });
})();

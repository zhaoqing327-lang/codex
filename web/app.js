/* ChromaStudio 前端：原生 JS，零构建。 */
(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const els = {
    conn: $('conn'), connText: $('connText'),
    main: $('main'), stageEmpty: $('stageEmpty'), emptyOffline: $('emptyOffline'),
    stageView: $('stageView'), frame: $('frame'), frameImg: $('frameImg'),
    frameGen: $('frameGen'), genPreview: $('genPreview'), genPercent: $('genPercent'),
    genStage: $('genStage'), genBar: $('genBar'), frameActions: $('frameActions'),
    captionText: $('captionText'), captionMeta: $('captionMeta'),
    gallery: $('gallery'), track: $('galleryTrack'),
    composer: $('composer'), composerBar: document.querySelector('#composerProgress span'),
    refRow: $('refRow'), refThumb: $('refThumb'), refRemove: $('refRemove'),
    prompt: $('prompt'), refBtn: $('refBtn'), fileInput: $('fileInput'),
    aspectBtn: $('aspectBtn'), aspectIcon: $('aspectIcon'), aspectLabel: $('aspectLabel'),
    aspectMenu: $('aspectMenu'), denoisePill: $('denoisePill'), denoise: $('denoise'),
    genBtn: $('genBtn'), genIcon: $('genIcon'), genLabel: $('genLabel'),
    dropOverlay: $('dropOverlay'), lightbox: $('lightbox'), lbImg: $('lbImg'),
    lbText: $('lbText'), lbMeta: $('lbMeta'), toasts: $('toasts'),
  };

  const DEFAULT_META = {
    aspects: [
      { key: '1:1', label: '1:1', width: 1024, height: 1024 },
      { key: '2:3', label: '竖图 2:3', width: 832, height: 1216 },
      { key: '3:2', label: '横图 3:2', width: 1216, height: 832 },
    ],
    default_aspect: '1:1',
    denoise: { min: 0.35, max: 0.9, default: 0.65 },
    max_upload_bytes: 30 * 1024 * 1024,
    max_prompt_chars: 4000,
  };
  const SAFE_IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/webp', 'image/bmp', 'image/gif'];
  const PAGE_SIZE = 60;

  const store = {
    get(key) { try { return localStorage.getItem(key); } catch { return null; } },
    set(key, value) { try { localStorage.setItem(key, value); } catch { /* 忽略 */ } },
  };

  const state = {
    meta: DEFAULT_META,
    serverUp: false,
    online: false,
    items: [],
    hasMore: false,
    loadingMore: false,
    selected: null, // 记录 id 或 'job'
    job: null, // 服务器任务快照
    jobLocal: null, // 提交时暂存的输入，失败 / 停止后用于恢复
    submitting: false,
    stopping: false,
    ref: null, // { blob, url, width, height, name }
    aspect: store.get('cs.aspect') || DEFAULT_META.default_aspect,
    denoise: parseFloat(store.get('cs.denoise')) || DEFAULT_META.denoise.default,
    lightbox: -1,
    composing: false,
  };

  // ---------------------------------------------------------------- 工具
  class ApiError extends Error {
    constructor(message, status, code) { super(message); this.status = status; this.code = code; }
  }

  async function api(path, { method = 'GET', body } = {}) {
    let res;
    try {
      res = await fetch(path, { method, body, headers: { 'X-ChromaStudio': '1' } });
    } catch {
      throw new ApiError('无法连接 ChromaStudio 服务，请确认启动窗口仍在运行。', 0, 'network');
    }
    let data = null;
    try { data = await res.json(); } catch { /* 非 JSON */ }
    if (!res.ok) {
      const message = (data && data.error && data.error.message) || `请求失败（HTTP ${res.status}）`;
      throw new ApiError(message, res.status, data && data.error && data.error.code);
    }
    return data;
  }

  function toast(message, type = 'info', ms) {
    const el = document.createElement('div');
    el.className = `toast ${type}`;
    el.textContent = message;
    els.toasts.appendChild(el);
    while (els.toasts.children.length > 3) els.toasts.firstChild.remove();
    const life = ms || (type === 'error' ? 6500 : 2600);
    setTimeout(() => {
      el.classList.add('leaving');
      setTimeout(() => el.remove(), 220);
    }, life);
  }

  function pad(n) { return String(n).padStart(2, '0'); }

  function formatTime(seconds) {
    const d = new Date(seconds * 1000);
    const now = new Date();
    const diff = (now - d) / 1000;
    const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
    if (diff < 60) return '刚刚';
    if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
    const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    if (d.getTime() >= startOfToday) return `今天 ${hm}`;
    if (d.getTime() >= startOfToday - 86400000) return `昨天 ${hm}`;
    if (d.getFullYear() === now.getFullYear()) return `${d.getMonth() + 1}月${d.getDate()}日 ${hm}`;
    return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日`;
  }

  function stamp(seconds) {
    const d = new Date(seconds * 1000);
    return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
  }

  function aspectPreset(key) {
    return state.meta.aspects.find((a) => a.key === key) || state.meta.aspects[0];
  }

  function recordRatio(rec) {
    if (rec && rec.width && rec.height) return rec.width / rec.height;
    const preset = rec && rec.aspect ? aspectPreset(rec.aspect) : null;
    return preset ? preset.width / preset.height : 1;
  }

  function recordLabel(rec) {
    if (rec.has_reference) return '参考图生成';
    const preset = rec.aspect ? state.meta.aspects.find((a) => a.key === rec.aspect) : null;
    return preset ? preset.label : '';
  }

  function findIndex(id) { return state.items.findIndex((r) => r.id === id); }
  function findRecord(id) { return state.items.find((r) => r.id === id) || null; }
  function generating() { return Boolean(state.job || state.submitting); }

  function loadImageSize(url) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.onload = () => resolve({ width: img.naturalWidth, height: img.naturalHeight, img });
      img.onerror = reject;
      img.src = url;
    });
  }

  // ---------------------------------------------------------------- 进度动画
  const progress = {
    shown: 0, target: 0, cap: 0, base: 0, t0: 0, raf: 0, done: false,
    reset() {
      this.shown = 0; this.target = 0; this.cap = 2; this.base = 0; this.done = false;
      this.t0 = performance.now();
      this.paint();
      this.loop();
    },
    set(target, cap) {
      if (target < this.target && !this.done) target = this.target;
      this.target = target;
      this.base = Math.max(target, this.shown);
      this.cap = Math.max(cap || target, target);
      this.t0 = performance.now();
      this.loop();
    },
    finish() { this.done = true; this.target = 100; this.loop(); },
    stop() { cancelAnimationFrame(this.raf); this.raf = 0; },
    loop() {
      if (this.raf) return;
      const step = (now) => {
        this.raf = 0;
        if (!generating() && !this.done) return;
        let goal;
        if (this.done) {
          goal = 100;
        } else {
          // 长时间没有事件时（如首次加载模型）向本阶段上限缓慢爬升，保持“活着”的感觉
          const creep = this.base + (this.cap - this.base) * (1 - Math.exp(-(now - this.t0) / 7000)) * 0.92;
          goal = Math.min(99.4, Math.max(this.target, creep));
        }
        this.shown += (goal - this.shown) * (this.done ? 0.25 : 0.09);
        if (Math.abs(goal - this.shown) < 0.02) this.shown = goal;
        this.paint();
        if (this.done && this.shown >= 99.9) return;
        this.raf = requestAnimationFrame(step);
      };
      this.raf = requestAnimationFrame(step);
    },
    paint() {
      const p = Math.max(0, Math.min(100, this.shown));
      els.genPercent.textContent = `${Math.floor(p)}%`;
      els.genBar.style.width = `${p}%`;
      els.composerBar.style.width = `${p}%`;
      const ring = els.track.querySelector('.thumb-pending .ring');
      if (ring) ring.style.setProperty('--p', p.toFixed(1));
    },
  };

  // ---------------------------------------------------------------- 渲染
  function renderConn() {
    let mode; let text; let title;
    if (!state.serverUp) { mode = 'down'; text = '服务未连接'; title = 'ChromaStudio 服务未响应，请确认启动窗口仍在运行'; }
    else if (!state.online) { mode = 'offline'; text = 'ComfyUI 未连接'; title = `正在等待 ComfyUI：${state.meta.comfyui_url || ''}`; }
    else { mode = 'online'; text = '已就绪'; title = `ComfyUI：${state.meta.comfyui_url || ''}`; }
    els.conn.dataset.state = mode;
    els.connText.textContent = text;
    els.conn.title = title;
    els.emptyOffline.hidden = !(state.serverUp && !state.online);
    renderComposer();
  }

  function renderComposer() {
    const busy = generating();
    els.composer.classList.toggle('is-generating', busy);
    const btn = els.genBtn;
    if (busy) {
      btn.classList.add('is-stop');
      els.genIcon.innerHTML = '<use href="#i-stop"/>';
      const stopping = state.stopping || (state.job && state.job.status === 'stopping');
      els.genLabel.textContent = stopping ? '停止中…' : '停止';
      btn.disabled = stopping || (state.submitting && !state.job);
      btn.title = '停止生成';
    } else {
      btn.classList.remove('is-stop');
      els.genIcon.innerHTML = '<use href="#i-send"/>';
      els.genLabel.textContent = '生成';
      const hasInput = els.prompt.value.trim().length > 0 || Boolean(state.ref);
      btn.disabled = !hasInput || !state.online || !state.serverUp;
      btn.title = !state.online ? 'ComfyUI 未连接' : (hasInput ? '生成（Enter）' : '请先输入画面描述');
    }
  }

  function renderRef() {
    const ref = state.ref;
    els.refRow.hidden = !ref;
    els.denoisePill.hidden = !ref;
    els.refBtn.classList.toggle('active', Boolean(ref));
    if (ref) els.refThumb.src = ref.url;
    renderAspect();
    renderComposer();
  }

  function setRatioIcon(el, w, h, max = 13) {
    const scale = max / Math.max(w, h);
    el.style.setProperty('--w', `${Math.max(6, Math.round(w * scale))}px`);
    el.style.setProperty('--h', `${Math.max(6, Math.round(h * scale))}px`);
  }

  function renderAspect() {
    const ref = state.ref;
    if (ref) {
      els.aspectLabel.textContent = '跟随参考图';
      setRatioIcon(els.aspectIcon, ref.width, ref.height);
      els.aspectBtn.disabled = true;
      els.aspectBtn.title = '已上传参考图：画幅自动跟随参考图比例';
      closeMenu();
    } else {
      const preset = aspectPreset(state.aspect);
      els.aspectLabel.textContent = preset.label;
      setRatioIcon(els.aspectIcon, preset.width, preset.height);
      els.aspectBtn.disabled = false;
      els.aspectBtn.title = '画幅比例';
    }
    for (const item of els.aspectMenu.querySelectorAll('.menu-item')) {
      item.setAttribute('aria-checked', String(item.dataset.key === state.aspect));
    }
  }

  function buildMenu() {
    els.aspectMenu.innerHTML = '';
    for (const preset of state.meta.aspects) {
      const item = document.createElement('button');
      item.type = 'button';
      item.className = 'menu-item';
      item.setAttribute('role', 'menuitemradio');
      item.dataset.key = preset.key;
      const box = document.createElement('span');
      box.className = 'ratio-box';
      const icon = document.createElement('span');
      icon.className = 'ratio-icon';
      setRatioIcon(icon, preset.width, preset.height, 15);
      box.appendChild(icon);
      const label = document.createElement('span');
      label.className = 'menu-label';
      label.textContent = preset.label;
      const dims = document.createElement('span');
      dims.className = 'menu-dims';
      dims.textContent = `${preset.width}×${preset.height}`;
      item.append(box, label, dims);
      item.insertAdjacentHTML('beforeend', '<svg class="menu-check"><use href="#i-check"/></svg>');
      item.addEventListener('click', () => { setAspect(preset.key); closeMenu(); els.prompt.focus(); });
      els.aspectMenu.appendChild(item);
    }
    renderAspect();
  }

  function renderDenoise() {
    const { min, max } = state.meta.denoise;
    els.denoise.min = String(min);
    els.denoise.max = String(max);
    els.denoise.value = String(state.denoise);
    const fill = ((state.denoise - min) / (max - min)) * 100;
    els.denoise.style.setProperty('--fill', `${fill}%`);
  }

  function setAspect(key) {
    state.aspect = aspectPreset(key).key;
    store.set('cs.aspect', state.aspect);
    renderAspect();
  }

  function setDenoise(value) {
    const { min, max } = state.meta.denoise;
    const v = Math.min(max, Math.max(min, Number(value) || state.meta.denoise.default));
    state.denoise = Math.round(v * 100) / 100;
    store.set('cs.denoise', String(state.denoise));
    renderDenoise();
  }

  function jobRatio() {
    const job = state.job;
    if (state.jobLocal && state.jobLocal.ratio) return state.jobLocal.ratio;
    if (job && job.width && job.height) return job.width / job.height;
    return 1;
  }

  let shownImage = null;
  function renderStage({ reveal = false } = {}) {
    const sel = state.selected;
    const showJob = sel === 'job' && generating();
    const rec = !showJob && sel != null ? findRecord(sel) : null;

    if (!showJob && !rec) {
      els.stageView.hidden = true;
      els.stageEmpty.hidden = false;
      shownImage = null;
      return;
    }
    els.stageEmpty.hidden = true;
    els.stageView.hidden = false;

    if (showJob) {
      els.frame.style.setProperty('--ratio', jobRatio());
      els.frame.classList.add('is-generating');
      els.frameGen.hidden = false;
      els.frameImg.hidden = true;
      const prompt = (state.job && state.job.prompt) || (state.jobLocal && state.jobLocal.prompt) || '';
      els.captionText.textContent = prompt || '（未填写描述，基于参考图自由变化）';
      els.captionText.classList.toggle('is-empty', !prompt);
      els.captionMeta.innerHTML = '';
      const tag = document.createElement('span');
      tag.textContent = '生成中';
      els.captionMeta.appendChild(tag);
      shownImage = null;
      return;
    }

    els.frame.classList.remove('is-generating');
    els.frameGen.hidden = true;
    els.frameImg.hidden = false;
    els.frame.style.setProperty('--ratio', recordRatio(rec));
    if (shownImage !== rec.image_url) {
      shownImage = rec.image_url;
      const img = els.frameImg;
      img.classList.remove('loaded', 'reveal');
      img.onload = () => {
        img.classList.add('loaded');
        if (reveal) img.classList.add('reveal');
      };
      img.src = rec.image_url;
      if (img.complete && img.naturalWidth) img.onload();
    }
    els.frameImg.alt = rec.prompt;
    els.captionText.textContent = rec.prompt || '（未填写描述）';
    els.captionText.classList.toggle('is-empty', !rec.prompt);
    els.captionMeta.innerHTML = '';
    const time = document.createElement('span');
    time.textContent = formatTime(rec.created_at);
    els.captionMeta.appendChild(time);
    const label = recordLabel(rec);
    if (label) {
      const tag = document.createElement('span');
      tag.className = 'tag';
      tag.textContent = label;
      els.captionMeta.appendChild(tag);
    }
    resetConfirm(els.frameActions.querySelector('[data-action="delete"]'));
  }

  function renderJobStatus() {
    const job = state.job;
    let stage = '提交中';
    if (job) stage = job.stage || '处理中';
    els.genStage.textContent = stage;
    renderComposer();
  }

  // 画廊：按 key 复用 DOM，避免图片闪烁
  const thumbEls = new Map();
  function makeThumb(key) {
    const el = document.createElement('button');
    el.type = 'button';
    el.setAttribute('role', 'listitem');
    if (key === 'job') {
      el.className = 'thumb thumb-pending';
      el.title = '生成中';
      el.innerHTML = '<span class="ring"></span>';
    } else {
      const rec = findRecord(key);
      el.className = 'thumb';
      el.style.setProperty('--r', recordRatio(rec).toFixed(4));
      el.title = rec.prompt || '';
      const img = document.createElement('img');
      img.loading = 'lazy';
      img.decoding = 'async';
      img.alt = '';
      img.draggable = false;
      img.src = rec.thumb_url;
      img.onerror = () => { if (img.src.indexOf(rec.image_url) < 0) img.src = rec.image_url; };
      el.appendChild(img);
      if (rec.has_reference) {
        el.insertAdjacentHTML('beforeend', '<span class="thumb-badge" title="参考图生成"><svg><use href="#i-ref"/></svg></span>');
      }
    }
    el.addEventListener('click', () => select(key));
    el.addEventListener('dblclick', () => { if (key !== 'job') openLightbox(findIndex(key)); });
    return el;
  }

  function renderGallery() {
    const keys = [];
    if (generating()) keys.push('job');
    for (const rec of state.items) keys.push(rec.id);
    const wanted = new Set(keys);
    for (const [key, el] of thumbEls) {
      if (!wanted.has(key)) { el.remove(); thumbEls.delete(key); }
    }
    let prev = null;
    for (const key of keys) {
      let el = thumbEls.get(key);
      if (!el) { el = makeThumb(key); thumbEls.set(key, el); }
      const expected = prev ? prev.nextSibling : els.track.firstChild;
      if (expected !== el) els.track.insertBefore(el, expected);
      el.classList.toggle('selected', key === state.selected);
      prev = el;
    }
    els.gallery.hidden = keys.length === 0;
    progress.paint();
  }

  function renderAll(opts) {
    renderStage(opts);
    renderGallery();
    renderJobStatus();
  }

  function select(key, { scroll = true } = {}) {
    state.selected = key;
    renderStage();
    renderGallery();
    if (scroll) {
      const el = thumbEls.get(key);
      if (el) el.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'smooth' });
    }
  }

  // ---------------------------------------------------------------- 历史
  async function loadHistory() {
    try {
      const data = await api(`/api/history?limit=${PAGE_SIZE}`);
      state.items = data.items;
      state.hasMore = data.has_more;
      if (state.selected == null || (state.selected !== 'job' && !findRecord(state.selected))) {
        state.selected = generating() ? 'job' : (state.items[0] ? state.items[0].id : null);
      }
      renderAll();
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  async function loadMore() {
    if (!state.hasMore || state.loadingMore || !state.items.length) return;
    state.loadingMore = true;
    try {
      const last = state.items[state.items.length - 1];
      const data = await api(`/api/history?limit=${PAGE_SIZE}&before=${last.id}`);
      const known = new Set(state.items.map((r) => r.id));
      state.items.push(...data.items.filter((r) => !known.has(r.id)));
      state.hasMore = data.has_more;
      renderGallery();
    } catch (err) {
      toast(err.message, 'error');
    } finally {
      state.loadingMore = false;
    }
  }

  function removeRecordLocal(id) {
    const index = findIndex(id);
    if (index < 0) return;
    state.items.splice(index, 1);
    if (state.selected === id) {
      const next = state.items[index] || state.items[index - 1];
      state.selected = generating() ? 'job' : (next ? next.id : null);
    }
    renderAll();
    if (state.lightbox >= 0) {
      if (!state.items.length) closeLightbox();
      else showLightbox(Math.min(index, state.items.length - 1));
    }
  }

  async function deleteRecord(rec) {
    try {
      await api(`/api/history/${rec.id}`, { method: 'DELETE' });
      removeRecordLocal(rec.id);
      toast('已删除', 'ok', 1600);
    } catch (err) {
      if (err.status === 404) removeRecordLocal(rec.id);
      toast(err.message, 'error');
    }
  }

  async function saveRecord(rec) {
    try {
      const res = await fetch(rec.image_url);
      if (!res.ok) throw new Error('fetch');
      const blob = await res.blob();
      const ext = (rec.image_url.match(/\.(\w+)$/) || [, 'png'])[1].toLowerCase();
      const name = `ChromaStudio-${stamp(rec.created_at)}.${ext}`;
      if (window.showSaveFilePicker) {
        try {
          const mime = blob.type || 'image/png';
          const handle = await window.showSaveFilePicker({
            suggestedName: name,
            types: [{ description: '图片', accept: { [mime]: [`.${ext}`] } }],
          });
          const writable = await handle.createWritable();
          await writable.write(blob);
          await writable.close();
          toast('原图已保存', 'ok');
          return;
        } catch (err) {
          if (err && err.name === 'AbortError') return;
        }
      }
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = name;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      toast('原图已开始下载', 'ok');
    } catch {
      toast('保存失败：无法读取原图文件。', 'error');
    }
  }

  async function reuseRecord(rec) {
    els.prompt.value = rec.prompt || '';
    autoresize();
    if (rec.reference_url) {
      try {
        const res = await fetch(rec.reference_url);
        if (!res.ok) throw new Error('fetch');
        const blob = await res.blob();
        const ok = await setReference(blob, rec.reference_url.split('/').pop());
        if (ok && rec.denoise) setDenoise(rec.denoise);
      } catch {
        toast('原参考图已不存在，仅填入了提示词。', 'error');
      }
    } else {
      clearReference();
      if (rec.aspect) setAspect(rec.aspect);
    }
    els.prompt.focus();
    els.prompt.setSelectionRange(els.prompt.value.length, els.prompt.value.length);
    renderComposer();
    toast('已填入该次提示词', 'ok', 1800);
  }

  function armConfirm(btn, action) {
    if (btn.classList.contains('confirm')) {
      resetConfirm(btn);
      action();
      return;
    }
    btn.classList.add('confirm');
    clearTimeout(btn._confirmTimer);
    btn._confirmTimer = setTimeout(() => resetConfirm(btn), 3000);
  }

  function resetConfirm(btn) {
    if (!btn) return;
    btn.classList.remove('confirm');
    clearTimeout(btn._confirmTimer);
  }

  // ---------------------------------------------------------------- 参考图
  async function normalizeImage(blob) {
    if (SAFE_IMAGE_TYPES.includes(blob.type)) return blob;
    // 其他格式（如 AVIF）先在浏览器里转成 PNG，保证 ComfyUI 可以读取
    const url = URL.createObjectURL(blob);
    try {
      const { img } = await loadImageSize(url);
      const canvas = document.createElement('canvas');
      canvas.width = img.naturalWidth;
      canvas.height = img.naturalHeight;
      canvas.getContext('2d').drawImage(img, 0, 0);
      return await new Promise((resolve, reject) => canvas.toBlob((b) => (b ? resolve(b) : reject()), 'image/png'));
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  async function setReference(blob, name) {
    if (!blob || !(blob.type || '').startsWith('image/')) {
      toast('只能使用图片作为参考图。', 'error');
      return false;
    }
    if (blob.size > state.meta.max_upload_bytes) {
      toast('图片太大了（上限 30MB），请换一张。', 'error');
      return false;
    }
    let normalized;
    let url;
    try {
      normalized = await normalizeImage(blob);
      url = URL.createObjectURL(normalized);
      const { width, height } = await loadImageSize(url);
      const ext = (normalized.type.split('/')[1] || 'png').replace('jpeg', 'jpg');
      const base = (name || 'reference').replace(/\.[^.]+$/, '');
      state.ref = { blob: normalized, url, width, height, name: `${base}.${ext}` };
      renderRef();
      return true;
    } catch {
      if (url) URL.revokeObjectURL(url);
      toast('无法读取这张图片，请换一张 PNG / JPG / WEBP 图片。', 'error');
      return false;
    }
  }

  function clearReference() {
    state.ref = null;
    els.fileInput.value = '';
    renderRef();
  }

  // ---------------------------------------------------------------- 生成
  function autoresize() {
    const ta = els.prompt;
    ta.style.height = 'auto';
    ta.style.height = `${Math.min(ta.scrollHeight, 172)}px`;
  }

  function restoreInputs(local) {
    if (!local) return;
    if (!els.prompt.value.trim() && local.prompt) {
      els.prompt.value = local.prompt;
      autoresize();
    }
    if (!state.ref && local.ref) {
      state.ref = local.ref;
      renderRef();
    }
    renderComposer();
  }

  async function submit() {
    if (generating()) return;
    const prompt = els.prompt.value.trim();
    if (!prompt && !state.ref) {
      toast('先写一句想要的画面吧。');
      els.prompt.focus();
      return;
    }
    if (!state.online) {
      toast('还没有连接到 ComfyUI，请确认它已启动。', 'error');
      return;
    }
    const form = new FormData();
    form.append('prompt', prompt);
    form.append('aspect', state.aspect);
    if (state.ref) {
      form.append('denoise', String(state.denoise));
      form.append('image', state.ref.blob, state.ref.name);
    }
    const preset = aspectPreset(state.aspect);
    const local = {
      prompt,
      ref: state.ref,
      ratio: state.ref ? state.ref.width / state.ref.height : preset.width / preset.height,
    };

    state.submitting = true;
    state.stopping = false;
    state.jobLocal = local;
    state.selected = 'job';
    els.genPreview.hidden = true;
    els.genPreview.removeAttribute('src');
    // 像对话一样发送后清空输入；失败或停止时会自动恢复
    els.prompt.value = '';
    autoresize();
    state.ref = null;
    renderRef();
    progress.reset();
    renderAll();

    try {
      const data = await api('/api/generate', { method: 'POST', body: form });
      state.submitting = false;
      if (!state.job || state.job.id !== data.job.id) applyJob(data.job);
      else renderAll();
    } catch (err) {
      state.submitting = false;
      if (!state.job) endJob();
      restoreInputs(local);
      if (err.code === 'busy') loadStatus();
      toast(err.message, 'error');
    }
  }

  async function stop() {
    if (!state.job || state.stopping) return;
    state.stopping = true;
    renderComposer();
    try {
      await api('/api/stop', { method: 'POST' });
    } catch (err) {
      state.stopping = false;
      renderComposer();
      toast(err.message, 'error');
    }
  }

  function isCurrent(jobId) { return Boolean(state.job && state.job.id === jobId); }

  function applyJob(snapshot) {
    const isNew = !state.job || state.job.id !== snapshot.id;
    state.job = snapshot;
    if (isNew) {
      const fromElsewhere = !state.submitting && !state.jobLocal;
      if (fromElsewhere) {
        // 其他窗口发起的任务，或刷新页面后恢复显示
        const ratio = snapshot.width && snapshot.height ? snapshot.width / snapshot.height : 1;
        state.jobLocal = { prompt: snapshot.prompt, ratio };
        progress.reset();
      }
      if (fromElsewhere || state.selected == null) state.selected = 'job';
      renderAll();
    } else {
      renderJobStatus();
    }
    progress.set(snapshot.percent, snapshot.cap);
  }

  function endJob() {
    state.job = null;
    state.submitting = false;
    state.stopping = false;
    state.jobLocal = null;
    els.genPreview.hidden = true;
    if (state.selected === 'job') state.selected = state.items[0] ? state.items[0].id : null;
  }

  function onDone({ job_id: jobId, record }) {
    const mine = isCurrent(jobId);
    const viewingJob = state.selected === 'job';
    if (mine) {
      progress.finish();
      endJob();
    }
    if (!findRecord(record.id)) state.items.unshift(record);
    if ((mine && viewingJob) || state.selected == null) state.selected = record.id;
    renderAll({ reveal: mine });
    const el = thumbEls.get(record.id);
    if (el && state.selected === record.id) el.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'smooth' });
  }

  function onFailed({ job_id: jobId, message }) {
    if (!isCurrent(jobId)) return;
    const local = state.jobLocal;
    endJob();
    restoreInputs(local);
    renderAll();
    toast(message || '生成失败。', 'error', 9000);
  }

  function onCancelled({ job_id: jobId }) {
    if (!isCurrent(jobId)) return;
    const local = state.jobLocal;
    endJob();
    restoreInputs(local);
    renderAll();
    toast('已停止生成');
  }

  function onPreview({ job_id: jobId, src }) {
    if (!state.job || state.job.id !== jobId) return;
    els.genPreview.src = src;
    els.genPreview.hidden = false;
  }

  // ---------------------------------------------------------------- 大图
  function openLightbox(index) {
    if (index < 0 || index >= state.items.length) return;
    els.lightbox.hidden = false;
    showLightbox(index);
  }

  function showLightbox(index) {
    state.lightbox = index;
    const rec = state.items[index];
    els.lbImg.src = rec.image_url;
    els.lbImg.alt = rec.prompt;
    els.lbText.textContent = rec.prompt || '（未填写描述）';
    const label = recordLabel(rec);
    els.lbMeta.textContent = `${formatTime(rec.created_at)}${label ? ` · ${label}` : ''} · ${index + 1} / ${state.items.length}${state.hasMore ? '+' : ''}`;
    els.lightbox.querySelector('[data-lb="prev"]').disabled = index <= 0;
    els.lightbox.querySelector('[data-lb="next"]').disabled = index >= state.items.length - 1 && !state.hasMore;
    resetConfirm(els.lightbox.querySelector('[data-lb="delete"]'));
    if (state.selected !== 'job') select(rec.id);
  }

  function closeLightbox() {
    els.lightbox.hidden = true;
    state.lightbox = -1;
  }

  async function lightboxStep(delta) {
    const next = state.lightbox + delta;
    if (next >= state.items.length && state.hasMore) await loadMore();
    if (next >= 0 && next < state.items.length) showLightbox(next);
  }

  // ---------------------------------------------------------------- 菜单
  function openMenu() {
    if (els.aspectBtn.disabled) return;
    els.aspectMenu.hidden = false;
    els.aspectBtn.setAttribute('aria-expanded', 'true');
    const current = els.aspectMenu.querySelector('[aria-checked="true"]');
    if (current) current.focus();
  }

  function closeMenu() {
    els.aspectMenu.hidden = true;
    els.aspectBtn.setAttribute('aria-expanded', 'false');
  }

  // ---------------------------------------------------------------- 服务器事件
  function applyMeta(data) {
    const meta = { ...state.meta };
    for (const key of ['aspects', 'default_aspect', 'denoise', 'max_upload_bytes', 'max_prompt_chars', 'comfyui_url', 'version']) {
      if (data[key] !== undefined) meta[key] = data[key];
    }
    const rebuild = JSON.stringify(meta.aspects) !== JSON.stringify(state.meta.aspects);
    state.meta = meta;
    if (!meta.aspects.some((a) => a.key === state.aspect)) state.aspect = meta.default_aspect;
    if (rebuild) buildMenu();
    setDenoise(state.denoise);
    els.prompt.maxLength = meta.max_prompt_chars || 4000;
  }

  function syncFromServer(data) {
    applyMeta(data);
    state.online = Boolean(data.online);
    if (data.job) {
      applyJob(data.job);
    } else if (state.job) {
      // 断线期间任务已结束：刷新历史，取回结果
      endJob();
      loadHistory();
    }
    renderConn();
    renderAll();
  }

  async function loadStatus() {
    try {
      const data = await api('/api/status');
      state.serverUp = true;
      syncFromServer(data);
    } catch {
      state.serverUp = false;
      renderConn();
    }
  }

  function connectEvents() {
    const es = new EventSource('/api/events');
    const on = (name, fn) => es.addEventListener(name, (e) => {
      let data = null;
      try { data = JSON.parse(e.data); } catch { return; }
      fn(data);
    });
    on('hello', (data) => {
      const wasDown = !state.serverUp;
      state.serverUp = true;
      syncFromServer(data);
      if (wasDown && state.items.length === 0) loadHistory();
    });
    on('status', (data) => { state.online = Boolean(data.online); renderConn(); });
    on('job', applyJob);
    on('preview', onPreview);
    on('done', onDone);
    on('failed', onFailed);
    on('cancelled', onCancelled);
    on('deleted', (data) => removeRecordLocal(data.id));
    es.onerror = () => {
      state.serverUp = false;
      renderConn();
    };
  }

  // ---------------------------------------------------------------- 事件绑定
  function bind() {
    els.composer.addEventListener('submit', (e) => {
      e.preventDefault();
      if (generating()) stop(); else submit();
    });

    els.prompt.addEventListener('input', () => { autoresize(); renderComposer(); });
    els.prompt.addEventListener('compositionstart', () => { state.composing = true; });
    els.prompt.addEventListener('compositionend', () => { state.composing = false; });
    els.prompt.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter' || e.shiftKey) return;
      if (e.isComposing || state.composing || e.keyCode === 229) return; // 输入法选词中
      e.preventDefault();
      if (!generating()) submit();
    });

    els.refBtn.addEventListener('click', () => els.fileInput.click());
    els.fileInput.addEventListener('change', () => {
      const file = els.fileInput.files && els.fileInput.files[0];
      if (file) setReference(file, file.name);
      els.fileInput.value = '';
    });
    els.refRemove.addEventListener('click', () => { clearReference(); els.prompt.focus(); });

    els.denoise.addEventListener('input', () => setDenoise(els.denoise.value));

    els.aspectBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (els.aspectMenu.hidden) openMenu(); else closeMenu();
    });
    document.addEventListener('click', (e) => {
      if (!els.aspectMenu.hidden && !els.aspectMenu.contains(e.target)) closeMenu();
    });

    // 粘贴图片作为参考图
    document.addEventListener('paste', (e) => {
      const items = (e.clipboardData && e.clipboardData.items) || [];
      for (const item of items) {
        if (item.kind === 'file' && item.type.startsWith('image/')) {
          const file = item.getAsFile();
          if (file) {
            e.preventDefault();
            setReference(file, file.name || 'pasted.png').then((ok) => { if (ok) toast('已添加参考图', 'ok', 1500); });
            return;
          }
        }
      }
    });

    // 拖拽图片
    let dragDepth = 0;
    const hasFiles = (e) => e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files');
    window.addEventListener('dragenter', (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      dragDepth += 1;
      els.dropOverlay.hidden = false;
    });
    window.addEventListener('dragover', (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = 'copy';
    });
    window.addEventListener('dragleave', (e) => {
      if (!hasFiles(e)) return;
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) els.dropOverlay.hidden = true;
    });
    window.addEventListener('drop', (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      dragDepth = 0;
      els.dropOverlay.hidden = true;
      const file = Array.from(e.dataTransfer.files || []).find((f) => f.type.startsWith('image/')) || e.dataTransfer.files[0];
      if (file) setReference(file, file.name);
    });

    // 大图预览中的操作
    els.frameImg.addEventListener('click', () => {
      const index = findIndex(state.selected);
      if (index >= 0) openLightbox(index);
    });
    els.frameActions.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-action]');
      const rec = findRecord(state.selected);
      if (!btn || !rec) return;
      const action = btn.dataset.action;
      if (action === 'zoom') openLightbox(findIndex(rec.id));
      else if (action === 'save') saveRecord(rec);
      else if (action === 'reuse') reuseRecord(rec);
      else if (action === 'delete') armConfirm(btn, () => deleteRecord(rec));
    });

    els.lightbox.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-lb]');
      const rec = state.items[state.lightbox];
      if (!btn) {
        if (e.target === els.lightbox || e.target.classList.contains('lb-figure')) closeLightbox();
        return;
      }
      const action = btn.dataset.lb;
      if (action === 'close') closeLightbox();
      else if (action === 'prev') lightboxStep(-1);
      else if (action === 'next') lightboxStep(1);
      else if (!rec) closeLightbox();
      else if (action === 'save') saveRecord(rec);
      else if (action === 'reuse') { closeLightbox(); reuseRecord(rec); }
      else if (action === 'delete') armConfirm(btn, () => deleteRecord(rec));
    });

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        if (!els.lightbox.hidden) closeLightbox();
        else if (!els.aspectMenu.hidden) { closeMenu(); els.aspectBtn.focus(); }
        return;
      }
      if (!els.lightbox.hidden) {
        if (e.key === 'ArrowLeft') { e.preventDefault(); lightboxStep(-1); }
        if (e.key === 'ArrowRight') { e.preventDefault(); lightboxStep(1); }
        return;
      }
      const typing = document.activeElement === els.prompt;
      if (!typing && (e.key === 'ArrowLeft' || e.key === 'ArrowRight') && state.items.length) {
        const index = state.selected === 'job' ? -1 : findIndex(state.selected);
        const next = e.key === 'ArrowLeft' ? index - 1 : index + 1;
        if (next >= 0 && next < state.items.length) { e.preventDefault(); select(state.items[next].id); }
        else if (next < 0 && generating()) select('job');
      }
    });

    // 画廊：滚轮横向滚动 + 滚到末尾加载更多
    els.track.addEventListener('wheel', (e) => {
      if (Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return;
      e.preventDefault();
      els.track.scrollBy({ left: e.deltaY, behavior: 'auto' });
    }, { passive: false });
    els.track.addEventListener('scroll', () => {
      const t = els.track;
      if (t.scrollLeft + t.clientWidth >= t.scrollWidth - 300) loadMore();
    });

    // 输入栏高度变化时为主区域留出空间
    const dockObserver = new ResizeObserver(() => {
      document.documentElement.style.setProperty('--dock-h', `${els.composer.offsetHeight}px`);
    });
    dockObserver.observe(els.composer);

    // 相对时间定期刷新
    setInterval(() => { if (state.selected !== 'job') renderStage(); }, 60000);
  }

  function init() {
    buildMenu();
    renderDenoise();
    renderRef();
    renderConn();
    bind();
    loadStatus().then(loadHistory);
    connectEvents();
    els.prompt.focus();
  }

  init();
})();

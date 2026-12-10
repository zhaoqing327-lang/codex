/* ChromaStudio 局部重绘涂抹器：原生 Canvas，零依赖。
 *
 * - 涂抹以矢量操作（笔画 / 清空 / 反选）记录，撤销重做靠重放，内存占用小；
 * - 工作画布不超过 2048px（服务器会用最近邻缩放到原图像素尺寸，保证严格对齐）；
 * - 导出为「黑底白笔」PNG：未涂抹处严格为 0，生成后与原图像素级一致。
 */
(() => {
  'use strict';

  const MAX_SIDE = 2048;
  const INK = 'rgb(173, 63, 46)';
  const SIZE_MIN = 6;
  const SIZE_MAX = 180;

  const canFilter = (() => {
    try {
      const ctx = document.createElement('canvas').getContext('2d');
      return typeof ctx.filter === 'string';
    } catch { return false; }
  })();

  function makeCanvas(w, h) {
    const c = document.createElement('canvas');
    c.width = w; c.height = h;
    return c;
  }

  function strokeBounds(op, w, h) {
    const pad = op.size / 2 + feather(op.size) * 3 + 2;
    let x0 = Infinity; let y0 = Infinity; let x1 = -Infinity; let y1 = -Infinity;
    for (let i = 0; i < op.pts.length; i += 2) {
      const x = op.pts[i]; const y = op.pts[i + 1];
      if (x < x0) x0 = x; if (x > x1) x1 = x;
      if (y < y0) y0 = y; if (y > y1) y1 = y;
    }
    const left = Math.max(0, Math.floor(x0 - pad));
    const top = Math.max(0, Math.floor(y0 - pad));
    const right = Math.min(w, Math.ceil(x1 + pad));
    const bottom = Math.min(h, Math.ceil(y1 + pad));
    return { x: left, y: top, w: Math.max(0, right - left), h: Math.max(0, bottom - top) };
  }

  function feather(size) { return Math.max(0.6, size * 0.05); }

  function tracePath(ctx, op) {
    const p = op.pts;
    ctx.beginPath();
    if (p.length <= 2) {
      ctx.arc(p[0], p[1], op.size / 2, 0, Math.PI * 2);
      ctx.fill();
      return;
    }
    ctx.moveTo(p[0], p[1]);
    // 二次曲线平滑
    for (let i = 2; i < p.length - 2; i += 2) {
      const mx = (p[i] + p[i + 2]) / 2;
      const my = (p[i + 1] + p[i + 3]) / 2;
      ctx.quadraticCurveTo(p[i], p[i + 1], mx, my);
    }
    ctx.lineTo(p[p.length - 2], p[p.length - 1]);
    ctx.stroke();
  }

  function drawStroke(ctx, op) {
    ctx.save();
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.lineWidth = op.size;
    ctx.strokeStyle = INK;
    ctx.fillStyle = INK;
    tracePath(ctx, op);
    ctx.restore();
  }

  class MaskPainter {
    constructor(root) {
      const q = (id) => root.querySelector(`#${id}`);
      this.root = root;
      this.els = {
        stage: q('pStage'), wrap: q('pCanvasWrap'), img: q('pImg'), canvas: q('pCanvas'),
        cursor: q('pCursor'), brush: q('pBrush'), eraser: q('pEraser'), size: q('pSize'),
        sizeDot: q('pSizeDot'), undo: q('pUndo'), redo: q('pRedo'), invert: q('pInvert'),
        clear: q('pClear'), cancel: q('pCancel'), done: q('pDone'), coverage: q('pCoverage'),
      };
      this.tool = 'paint';
      this.sizeCss = 40;
      this.ops = [];
      this.redoStack = [];
      this.live = null;
      this.scale = 1; // 工作像素 / 屏幕像素
      this.width = 0;
      this.height = 0;
      this.committed = null;
      this.scratch = null;
      this.coverage = 0;
      this._resolve = null;
      this._raf = 0;
      this._bind();
    }

    // ------------------------------------------------------------ 公共接口
    /** 打开涂抹器。返回 Promise：完成时 resolve({ops, coverage, canvas, width, height})，取消时 resolve(null)。 */
    open({ src, ops = [] }) {
      return new Promise((resolve, reject) => {
        const img = this.els.img;
        img.onload = () => {
          img.onload = null;
          img.onerror = null;
          const nw = img.naturalWidth;
          const nh = img.naturalHeight;
          if (!nw || !nh) { reject(new Error('无法读取图片尺寸')); return; }
          const k = Math.min(1, MAX_SIDE / Math.max(nw, nh));
          this.width = Math.max(1, Math.round(nw * k));
          this.height = Math.max(1, Math.round(nh * k));
          this.committed = makeCanvas(this.width, this.height);
          this.scratch = makeCanvas(this.width, this.height);
          this.els.canvas.width = this.width;
          this.els.canvas.height = this.height;
          this.ops = ops.map((op) => ({ ...op, pts: op.pts ? op.pts.slice() : undefined }));
          this.redoStack = [];
          this._replay();
          this._resolve = resolve;
          this.root.hidden = false;
          this._layout();
          this._render();
          this._updateButtons();
          this._updateCoverage();
          this.setTool('paint');
          this._setSize(this.sizeCss);
        };
        img.onerror = () => { img.onerror = null; reject(new Error('图片加载失败')); };
        img.src = src;
      });
    }

    get isOpen() { return !this.root.hidden; }

    /** 把某组操作渲染成遮罩画布（用于缩略图预览）。 */
    static render(ops, width, height) {
      const canvas = makeCanvas(width, height);
      const tmp = makeCanvas(width, height);
      const ctx = canvas.getContext('2d');
      for (const op of ops) MaskPainter._apply(ctx, tmp, op, width, height);
      return canvas;
    }

    /** 导出黑底白笔 PNG（Blob）。 */
    static exportPng(canvas) {
      const w = canvas.width; const h = canvas.height;
      const white = makeCanvas(w, h);
      const wctx = white.getContext('2d');
      wctx.drawImage(canvas, 0, 0);
      wctx.globalCompositeOperation = 'source-in';
      wctx.fillStyle = '#fff';
      wctx.fillRect(0, 0, w, h);
      const out = makeCanvas(w, h);
      const octx = out.getContext('2d');
      octx.fillStyle = '#000';
      octx.fillRect(0, 0, w, h);
      octx.drawImage(white, 0, 0);
      return new Promise((resolve, reject) => {
        out.toBlob((blob) => (blob ? resolve(blob) : reject(new Error('导出失败'))), 'image/png');
      });
    }

    /** 涂抹覆盖率（不透明度 ≥ 50% 的像素占比，与服务器判定一致）。 */
    static coverageOf(canvas) {
      const k = Math.min(1, 320 / Math.max(canvas.width, canvas.height));
      const w = Math.max(1, Math.round(canvas.width * k));
      const h = Math.max(1, Math.round(canvas.height * k));
      const small = makeCanvas(w, h);
      const ctx = small.getContext('2d', { willReadFrequently: true });
      ctx.drawImage(canvas, 0, 0, w, h);
      const data = ctx.getImageData(0, 0, w, h).data;
      let painted = 0;
      for (let i = 3; i < data.length; i += 4) if (data[i] >= 128) painted += 1;
      return painted / (w * h);
    }

    setTool(tool) {
      this.tool = tool;
      this.els.brush.setAttribute('aria-checked', String(tool === 'paint'));
      this.els.eraser.setAttribute('aria-checked', String(tool === 'erase'));
      this.root.classList.toggle('erasing', tool === 'erase');
    }

    // ------------------------------------------------------------ 绘制
    static _apply(ctx, scratch, op, width, height) {
      if (op.t === 'clear') {
        ctx.clearRect(0, 0, width, height);
        return;
      }
      if (op.t === 'invert') {
        ctx.save();
        ctx.globalCompositeOperation = 'xor';
        ctx.fillStyle = INK;
        ctx.fillRect(0, 0, width, height);
        ctx.restore();
        return;
      }
      if (op.t !== 'stroke' || !op.pts || op.pts.length < 2) return;
      const b = strokeBounds(op, width, height);
      if (!b.w || !b.h) return;
      const sctx = scratch.getContext('2d');
      sctx.clearRect(b.x, b.y, b.w, b.h);
      drawStroke(sctx, op);
      ctx.save();
      ctx.globalCompositeOperation = op.mode === 'erase' ? 'destination-out' : 'source-over';
      if (canFilter) ctx.filter = `blur(${feather(op.size).toFixed(2)}px)`;
      ctx.drawImage(scratch, b.x, b.y, b.w, b.h, b.x, b.y, b.w, b.h);
      ctx.restore();
      sctx.clearRect(b.x, b.y, b.w, b.h);
    }

    _replay() {
      const ctx = this.committed.getContext('2d');
      ctx.clearRect(0, 0, this.width, this.height);
      for (const op of this.ops) MaskPainter._apply(ctx, this.scratch, op, this.width, this.height);
    }

    _commit(op) {
      MaskPainter._apply(this.committed.getContext('2d'), this.scratch, op, this.width, this.height);
      this.ops.push(op);
      this.redoStack = [];
      this._render();
      this._updateButtons();
      this._updateCoverage();
    }

    _render() {
      cancelAnimationFrame(this._raf);
      this._raf = 0;
      const ctx = this.els.canvas.getContext('2d');
      ctx.clearRect(0, 0, this.width, this.height);
      ctx.drawImage(this.committed, 0, 0);
      const op = this.live;
      if (op && op.pts.length >= 2) {
        const sctx = this.scratch.getContext('2d');
        const b = strokeBounds(op, this.width, this.height);
        sctx.clearRect(b.x, b.y, b.w, b.h);
        drawStroke(sctx, op);
        ctx.save();
        ctx.globalCompositeOperation = op.mode === 'erase' ? 'destination-out' : 'source-over';
        ctx.drawImage(this.scratch, b.x, b.y, b.w, b.h, b.x, b.y, b.w, b.h);
        ctx.restore();
        sctx.clearRect(b.x, b.y, b.w, b.h);
      }
    }

    _schedule() {
      if (!this._raf) this._raf = requestAnimationFrame(() => this._render());
    }

    _updateButtons() {
      this.els.undo.disabled = this.ops.length === 0;
      this.els.redo.disabled = this.redoStack.length === 0;
      this.els.clear.disabled = this.ops.length === 0;
    }

    _updateCoverage() {
      this.coverage = MaskPainter.coverageOf(this.committed);
      const pct = this.coverage * 100;
      this.els.coverage.textContent = pct <= 0 ? '还没有涂抹' : `已涂抹 ${pct < 1 ? '<1' : Math.round(pct)}%`;
    }

    _layout() {
      const stage = this.els.stage;
      const availW = Math.max(60, stage.clientWidth - 64);
      const availH = Math.max(60, stage.clientHeight - 64);
      const k = Math.min(availW / this.width, availH / this.height);
      const dw = Math.max(1, Math.floor(this.width * k));
      const dh = Math.max(1, Math.floor(this.height * k));
      this.els.wrap.style.width = `${dw}px`;
      this.els.wrap.style.height = `${dh}px`;
      this.scale = this.width / dw;
      this._sizeCursor();
    }

    _setSize(css) {
      this.sizeCss = Math.max(SIZE_MIN, Math.min(SIZE_MAX, Math.round(css)));
      const slider = this.els.size;
      slider.min = String(SIZE_MIN);
      slider.max = String(SIZE_MAX);
      slider.value = String(this.sizeCss);
      const fill = ((this.sizeCss - SIZE_MIN) / (SIZE_MAX - SIZE_MIN)) * 100;
      slider.style.setProperty('--fill', `${fill}%`);
      this.els.sizeDot.style.setProperty('--d', `${Math.max(4, Math.min(22, this.sizeCss / 6))}px`);
      this._sizeCursor();
    }

    _sizeCursor() {
      const d = `${this.sizeCss}px`;
      this.els.cursor.style.width = d;
      this.els.cursor.style.height = d;
    }

    _point(e) {
      const rect = this.els.wrap.getBoundingClientRect();
      const x = (e.clientX - rect.left) * (this.width / rect.width);
      const y = (e.clientY - rect.top) * (this.height / rect.height);
      return [x, y];
    }

    _moveCursor(e) {
      const rect = this.els.wrap.getBoundingClientRect();
      this.els.cursor.style.left = `${e.clientX - rect.left}px`;
      this.els.cursor.style.top = `${e.clientY - rect.top}px`;
    }

    // ------------------------------------------------------------ 操作
    undo() {
      if (!this.ops.length) return;
      this.redoStack.push(this.ops.pop());
      this._replay();
      this._render();
      this._updateButtons();
      this._updateCoverage();
    }

    redo() {
      if (!this.redoStack.length) return;
      const op = this.redoStack.pop();
      MaskPainter._apply(this.committed.getContext('2d'), this.scratch, op, this.width, this.height);
      this.ops.push(op);
      this._render();
      this._updateButtons();
      this._updateCoverage();
    }

    _finish(result) {
      const resolve = this._resolve;
      this._resolve = null;
      this.live = null;
      this.root.hidden = true;
      this.els.img.removeAttribute('src');
      if (resolve) resolve(result);
    }

    cancel() { this._finish(null); }

    done() {
      this._finish({
        ops: this.ops.slice(),
        coverage: this.coverage,
        canvas: this.committed,
        width: this.width,
        height: this.height,
      });
    }

    _bind() {
      const { wrap } = this.els;
      wrap.addEventListener('pointerdown', (e) => {
        if (e.button !== 0 && e.pointerType === 'mouse') return;
        e.preventDefault();
        wrap.setPointerCapture(e.pointerId);
        const [x, y] = this._point(e);
        this.live = { t: 'stroke', mode: this.tool, size: Math.max(1, this.sizeCss * this.scale), pts: [x, y] };
        this._moveCursor(e);
        this._schedule();
      });
      wrap.addEventListener('pointermove', (e) => {
        this._moveCursor(e);
        if (!this.live) return;
        const events = typeof e.getCoalescedEvents === 'function' ? e.getCoalescedEvents() : [e];
        const pts = this.live.pts;
        for (const ev of (events.length ? events : [e])) {
          const [x, y] = this._point(ev);
          const lx = pts[pts.length - 2]; const ly = pts[pts.length - 1];
          if (Math.hypot(x - lx, y - ly) >= Math.max(0.75, this.scale * 0.75)) pts.push(x, y);
        }
        this._schedule();
      });
      const end = () => {
        if (!this.live) return;
        const op = this.live;
        this.live = null;
        this._commit(op);
      };
      wrap.addEventListener('pointerup', end);
      wrap.addEventListener('pointercancel', end);
      wrap.addEventListener('lostpointercapture', end);
      wrap.addEventListener('contextmenu', (e) => e.preventDefault());

      this.els.brush.addEventListener('click', () => this.setTool('paint'));
      this.els.eraser.addEventListener('click', () => this.setTool('erase'));
      this.els.size.addEventListener('input', () => this._setSize(Number(this.els.size.value)));
      this.els.undo.addEventListener('click', () => this.undo());
      this.els.redo.addEventListener('click', () => this.redo());
      this.els.invert.addEventListener('click', () => this._commit({ t: 'invert' }));
      this.els.clear.addEventListener('click', () => { if (this.ops.length) this._commit({ t: 'clear' }); });
      this.els.cancel.addEventListener('click', () => this.cancel());
      this.els.done.addEventListener('click', () => this.done());

      wrap.addEventListener('wheel', (e) => {
        if (!e.ctrlKey && !e.altKey) return;
        e.preventDefault();
        this._setSize(this.sizeCss * (e.deltaY < 0 ? 1.12 : 1 / 1.12));
      }, { passive: false });

      window.addEventListener('resize', () => { if (this.isOpen) { this._layout(); } });
      document.addEventListener('keydown', (e) => {
        if (!this.isOpen) return;
        const key = e.key.toLowerCase();
        const mod = e.ctrlKey || e.metaKey;
        e.stopPropagation(); // 涂抹器打开时，快捷键不再传给主界面
        if (mod && key === 'z') { e.preventDefault(); if (e.shiftKey) this.redo(); else this.undo(); return; }
        if (mod && key === 'y') { e.preventDefault(); this.redo(); return; }
        if (mod) return;
        if (key === 'escape') { e.preventDefault(); this.cancel(); }
        else if (key === 'enter') { e.preventDefault(); this.done(); }
        else if (key === 'b') this.setTool('paint');
        else if (key === 'e') this.setTool('erase');
        else if (key === '[') this._setSize(this.sizeCss / 1.15);
        else if (key === ']') this._setSize(this.sizeCss * 1.15);
        else if (key === 'x') this.setTool(this.tool === 'paint' ? 'erase' : 'paint');
      }, true);
    }
  }

  window.MaskPainter = MaskPainter;
})();

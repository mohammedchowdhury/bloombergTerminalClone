// Panel manager: grid slots, active-panel targeting, function registry,
// watch-set aggregation for the SSE feed, and tick/news dispatch.
import { esc } from './util.js';
import { subscribe } from './feed.js';

export const APPS = {};
export function registerApps(map) { Object.assign(APPS, map); refreshWatch(); }

export const slots = [null, null, null, null];
let gridEl = null;
let active = null;

const EXTRA = new Set();
export function addWatch(syms) {
  for (const s of syms) EXTRA.add(s);
  refreshWatch();
}

// apps that grow/shrink their own watch set (watchlist add/remove) call this
// so the SSE stream follows without waiting for a full panel re-render
export function refreshWatch() {
  const u = new Set();       // panels first: the server caps the list from the end
  for (const p of slots) {
    if (p && p.handle && Array.isArray(p.handle.watch)) {
      for (const s of p.handle.watch) u.add(s);
    }
  }
  for (const s of EXTRA) u.add(s);
  subscribe([...u]);
}

export class Panel {
  constructor(slot) {
    this.slot = slot;
    this.fn = null;
    this.args = null;
    this.handle = null;
    this.linked = false;
    this.hist = [];          // screens this panel replaced — the ◀ button pops back
    this._nav = false;       // true while stepping back, so the hop isn't re-recorded
    this.secFn = null;       // last security-driven function, for linked sync
    this.secArgs = null;
    this._runId = 0;
    this._ro = null;         // the pending resize-rewatch, if any
    const s = document.createElement('section');
    s.className = 'panel';
    s.dataset.slot = slot;
    // grid placement is owned by the per-layout CSS rules (#grid.layN [data-slot]);
    // inline grid-area is reserved for maximize only — an inline 'b'/'c' would
    // create phantom grid lines in layouts that don't define those areas.
    s.innerHTML = `
      <header>
        <span class="pfn"></span><span class="psec"></span><span class="psrc"></span>
        <div class="ptools">
          <button data-act="back" title="Back — previous screen in this panel (Alt+←)">&#9664;</button>
          <button data-act="link" title="Link panel — follows securities activated elsewhere">&#128279;</button>
          <button data-act="reload" title="Reload function">&#10227;</button>
          <button data-act="close" title="Clear panel">&times;</button>
        </div>
      </header>
      <div class="pbody"></div>`;
    this.el = s;
    this.body = s.querySelector('.pbody');
    this.titleFn = s.querySelector('.pfn');
    this.titleSec = s.querySelector('.psec');
    this.titleSrc = s.querySelector('.psrc');
    s.querySelector('[data-act="back"]').addEventListener('click', e => {
      e.stopPropagation();
      this.goBack();
    });
    s.querySelector('[data-act="link"]').addEventListener('click', e => {
      e.stopPropagation();
      this.linked = !this.linked;
      e.currentTarget.classList.toggle('on', this.linked);
    });
    s.querySelector('[data-act="reload"]').addEventListener('click', e => {
      e.stopPropagation();
      if (this.fn) this.run(this.fn, this.args);
    });
    s.querySelector('[data-act="close"]').addEventListener('click', e => {
      e.stopPropagation();
      this.clear();
    });
    s.addEventListener('click', () => setActive(this));
    s.addEventListener('mousedown', () => setActive(this));
    // double-click the header to maximize/restore
    s.querySelector('header').addEventListener('dblclick', () => toggleMax(this));
    gridEl.appendChild(s);
    this.clear();
  }

  setTitle(fn, sec, src = '') {
    this.titleFn.textContent = fn || '';
    this.titleSec.textContent = sec || '';
    this.titleSrc.textContent = src ? `· ${src}` : '';
  }

  clear() {
    if (this.handle && this.handle.dispose) {
      try { this.handle.dispose(); } catch { /* noop */ }
    }
    if (maximized === this) toggleMax(this);     // clearing an un-maximizes it
    this.handle = null;
    this.fn = null;
    this.args = null;
    this.hist = [];
    this._nav = false;
    this.updateBack();
    this.setTitle('', '', '');
    this.body.innerHTML = `
      <div class="empty">
        <div class="e1">TYPE A COMMAND · &lt;GO&gt;</div>
        <div class="e2">
          e.g. <span class="cy" data-cmd="WEI">WEI</span> ·
          <span class="cy" data-cmd="GP AAPL US Equity">GP AAPL</span> ·
          <span class="cy" data-cmd="ALPHA">ALPHA</span> ·
          <span class="cy" data-cmd="TOP">TOP</span> ·
          <span class="cy" data-cmd="HELP">HELP</span>
        </div>
      </div>`;
    refreshWatch();
    saveScene();
  }

  goBack() {
    const prev = this.hist.pop();
    if (!prev) return;
    this._nav = true;          // the run this triggers replaces, not extends, the stack
    this.updateBack();
    this.run(prev.fn, prev.args || {});
  }

  updateBack() {
    const b = this.el.querySelector('[data-act="back"]');
    if (b) b.classList.toggle('off', !this.hist.length);
  }

  error(msg, hint = '') {
    this.body.innerHTML =
      `<div class="perr">${esc(msg)}${hint ? `<div class="hint">${esc(hint)}</div>` : ''}</div>`;
  }

  async run(fn, args = {}) {
    const app = APPS[fn];
    if (!app) {
      this.error(`UNKNOWN FUNCTION: ${fn}`, 'Type <HELP><GO> for the function directory');
      return;
    }
    // record the screen this run replaces so ◀ can step back — reloading or
    // re-rendering the same screen creates no step
    if (!this._nav && !restoring && this.fn
        && (this.fn !== fn || JSON.stringify(this.args || {}) !== JSON.stringify(args || {}))) {
      this.hist.push({ fn: this.fn, args: this.args });
      if (this.hist.length > 20) this.hist.shift();
    }
    this._nav = false;
    this.updateBack();
    const my = ++this._runId;
    if (this._ro) { this._ro.disconnect(); this._ro = null; }   // no orphaned observers
    if (this.handle && this.handle.dispose) {
      try { this.handle.dispose(); } catch { /* noop */ }
    }
    this.handle = null;
    this.fn = fn;
    this.args = args;
    this.setTitle(fn, app.title ? app.title(args) : '', '');
    // swap in a FRESH body node per run: an in-flight render of a slow screen
    // keeps writing into the detached old node, so it can never clobber the
    // content of a newer command (stale renders were overwriting live panels).
    const oldBody = this.body;
    const nb = document.createElement('div');
    nb.className = 'pbody';
    oldBody.replaceWith(nb);
    this.body = nb;
    this.body.innerHTML = `<div class="loading">LOADING ${esc(fn)} ...</div>`;
    let h;
    try {
      h = (await app.render(this.body, args, this)) || {};
    } catch (e) {
      console.error(fn, e);
      if (my === this._runId) this.error(`${fn} ERROR: ${e.message || e}`);
      return;
    }
    if (my !== this._runId) {
      if (h && h.dispose) { try { h.dispose(); } catch { /* noop */ } }
      return;
    }
    this.handle = h;
    this.setTitle(fn, app.title ? app.title(args) : '', h.source || '');
    // remember security-driven functions so linked panels can follow
    if (SEC_FNS.has(fn) && args && args.security) {
      const { security, ...rest } = args;
      this.secFn = fn;
      this.secArgs = rest;
    }
    // a panel rendered while hidden (other layout slot) keeps 0-sized canvases —
    // re-render it once it actually becomes visible
    if (this.body.clientWidth === 0) {
      const ro = new ResizeObserver(() => {
        if (this.body.clientWidth > 0) {
          ro.disconnect();
          if (this._ro === ro) this._ro = null;
          if (this._runId === my) this.run(fn, args);
        }
      });
      this._ro = ro;
      ro.observe(this.body);
    }
    refreshWatch();
    saveScene();
  }
}

export function initPanels(grid, n = 3) {
  gridEl = grid;
  layout(n);
}

export function layout(n) {
  gridEl.className = 'lay' + n;
  if (maximized) {                                   // a layout change un-maximizes
    maximized.el.classList.remove('max');
    maximized.el.style.gridArea = '';                     // fall back to the layout CSS
    maximized = null;
    gridEl.classList.remove('hasmax');
  }
  for (let i = 0; i < n; i++) {
    if (!slots[i]) slots[i] = new Panel(i);
  }
  // slots beyond the new layout must STOP: their timers keep polling and the
  // SSE feed keeps dispatching ticks to them otherwise, and an auto-saved
  // scene would silently record a layout the user didn't choose
  for (let i = n; i < slots.length; i++) {
    if (slots[i]) {
      slots[i].clear();
      slots[i].el.remove();
      slots[i] = null;
    }
  }
  if (!active || slots.indexOf(active) >= n || !slots.includes(active)) {
    setActive(slots[0]);
  }
  refreshWatch();
  saveScene();
}

export function setActive(p) {
  if (active === p) { return; }
  for (const s of slots) if (s) s.el.classList.remove('on');
  active = p;
  if (p) p.el.classList.add('on');
}

/* ---------------- workspace scenes (persisted, slots 0..9) ---------------- */
let sceneT = null;
let restoring = false;

export function setRestoring(v) { restoring = !!v; }

const sceneKey = n => 'blm_scene' + (n > 0 ? '_' + n : '');

export function saveScene() {
  if (restoring) return;
  clearTimeout(sceneT);
  sceneT = setTimeout(() => saveSceneTo(0), 350);
}

export function saveSceneTo(n = 0) {
  try {
    const k = slots.filter(Boolean).length;
    const panels = slots.slice(0, k).map(p => (p && p.fn) ? { fn: p.fn, args: p.args } : null);
    localStorage.setItem(sceneKey(n), JSON.stringify({ n: k, panels }));
    return true;
  } catch { return false; }
}

export function loadScene(n = 0) {
  try {
    const s = JSON.parse(localStorage.getItem(sceneKey(n)));
    return (s && Array.isArray(s.panels) && s.panels.some(p => p && p.fn && APPS[p.fn])) ? s : null;
  } catch { return null; }
}

export function activePanel() { return active || slots[0]; }

export function runInActive(fn, args) {
  const p = activePanel();
  if (p) p.run(fn, args);
}

export function dispatchTick(quotes) {
  for (const p of slots) {
    if (p && p.handle && p.handle.onTick) {
      try { p.handle.onTick(quotes); } catch (e) { console.error(e); }
    }
  }
}

export function dispatchNews(item) {
  for (const p of slots) {
    if (p && p.handle && p.handle.onNews) {
      try { p.handle.onNews(item); } catch (e) { console.error(e); }
    }
  }
}

export function panelCount() { return slots.filter(Boolean).length; }

/* ---------------- maximize one panel (double-click header) ---------------- */
let maximized = null;

export function toggleMax(p) {
  if (!p) return;
  if (maximized === p) {
    maximized = null;
    p.el.classList.remove('max');
    p.el.style.gridArea = '';                     // fall back to the layout CSS
    gridEl.classList.remove('hasmax');
  } else {
    if (maximized) { maximized.el.classList.remove('max'); maximized.el.style.gridArea = ''; }
    maximized = p;
    p.el.classList.add('max');
    p.el.style.gridArea = '1 / 1 / -1 / -1';
    gridEl.classList.add('hasmax');
    setActive(p);
  }
}

/* ---------------- linked panels: sync a security across panels ----------- */
const SEC_FNS = new Set(['DES', 'GP', 'GIP', 'QR', 'N', 'OMON', 'RV']);

export function activateSecurity(sym, skip) {
  for (const p of slots) {
    if (!p || !p.linked || p === skip || !p.secFn) continue;
    p.run(p.secFn, { ...p.secArgs, security: sym, args: sym.split(' '), raw: sym, fnFirst: false });
  }
}

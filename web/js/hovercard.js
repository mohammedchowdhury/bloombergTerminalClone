// Global hover preview — a Webull-style pop-out card for anything carrying a
// data-sym attribute: scanner rows, watchlist rows, movers, inline tickers.
// One card per document. The synopsis streams from the live quote feed and
// the mini chart from the daily-history endpoint (the scan engine's bar cache
// is the fallback for names that are not on the live universe). Hovering only
// ever calls the same endpoints the panels use, with short in-memory caches.
import { el, esc, fmtPx, fmtPct, fmtVol, fmtMoney, chgCls, cssVar } from './util.js';
import { getQuotes, getHistory, getQullBars, store } from './data.js';

const Q_TTL = 10000;               // quote freshness window
const qCache = new Map();          // sym → { ts, q }
const qInflight = new Map();       // sym → in-flight quote promise
const barsCache = new Map();       // sym → OHLCV rows
let card = null;
let curSym = null;
let seq = 0;                       // show-generation guard against slow fetches
let showT = null;                  // pending show timer
let hideT = null;                  // pending hide timer

function hide() {
  clearTimeout(showT); clearTimeout(hideT);
  showT = hideT = null;
  curSym = null;
  if (card) card.style.display = 'none';
}

function blank(cv, msg) {
  const dpr = window.devicePixelRatio || 1;
  const W = cv.clientWidth, H = cv.clientHeight;
  cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
  const g = cv.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  g.fillStyle = cssVar('--grey', '#565b61');
  g.font = `9px ${cssVar('--mono', 'monospace')}`;
  g.textAlign = 'center';
  g.fillText(msg, W / 2, H / 2);
}

function draw(cv, bars) {
  const rows = (bars || []).slice(-120)
    .map(b => ({ o: +b[1], h: +b[2], l: +b[3], c: +b[4] }))
    .filter(r => r.c > 0 && r.h >= r.l);
  if (rows.length < 5) { blank(cv, 'NO BARS FOR THIS NAME'); return; }
  const UP = cssVar('--up', '#12d06a'), DN = cssVar('--dn', '#ff453a');
  const AMB = cssVar('--amber', '#ff9f1a'), CY = cssVar('--cyan', '#3fd2e8');
  const dpr = window.devicePixelRatio || 1;
  const W = cv.clientWidth, H = cv.clientHeight;
  cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
  const g = cv.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  const padT = 6, padB = 6, padR = 46, padL = 2;
  const n = rows.length, plotW = W - padL - padR, plotH = H - padT - padB;
  let lo = Infinity, hi = -Infinity;
  for (const r of rows) { if (r.l < lo) lo = r.l; if (r.h > hi) hi = r.h; }
  const sma = p => rows.map((_, i) => {
    if (i < p - 1) return null;
    let s = 0;
    for (let k = i - p + 1; k <= i; k++) s += rows[k].c;
    return s / p;
  });
  const s20 = sma(20), s50 = sma(50);
  for (const s of s20) if (s != null) { if (s < lo) lo = s; if (s > hi) hi = s; }
  for (const s of s50) if (s != null) { if (s < lo) lo = s; if (s > hi) hi = s; }
  if (hi <= lo) hi = lo + 1;
  const X = i => padL + (i + 0.5) * (plotW / n);
  const Y = v => padT + (hi - v) / (hi - lo) * plotH;
  const cw = Math.max(1.5, (plotW / n) * 0.66);
  rows.forEach((r, i) => {
    const col = r.c >= r.o ? UP : DN;
    g.strokeStyle = col; g.lineWidth = 1;
    g.beginPath(); g.moveTo(X(i), Y(r.h)); g.lineTo(X(i), Y(r.l)); g.stroke();
    g.fillStyle = col;
    const yO = Y(r.o), yC = Y(r.c);
    g.fillRect(X(i) - cw / 2, Math.min(yO, yC), cw, Math.max(1, Math.abs(yC - yO)));
  });
  const line = (arr, col) => {
    g.strokeStyle = col; g.lineWidth = 1; g.beginPath();
    let started = false;
    arr.forEach((v, i) => {
      if (v == null) return;
      if (!started) { g.moveTo(X(i), Y(v)); started = true; }
      else g.lineTo(X(i), Y(v));
    });
    g.stroke();
  };
  if (n >= 20) line(s20, AMB);
  if (n >= 50) line(s50, CY);
  const last = rows[n - 1].c, yl = Y(last);
  g.strokeStyle = AMB; g.setLineDash([3, 3]);
  g.beginPath(); g.moveTo(padL, yl); g.lineTo(W - padR, yl); g.stroke();
  g.setLineDash([]);
  g.fillStyle = cssVar('--panel', '#0a0c0e');
  g.fillRect(W - padR + 1, yl - 7, padR - 4, 14);
  g.strokeStyle = AMB;
  g.strokeRect(W - padR + 1.5, yl - 6.5, padR - 5, 13);
  g.fillStyle = AMB; g.font = `9px ${cssVar('--mono', 'monospace')}`;
  g.textAlign = 'center';
  g.fillText(fmtPx(last, last < 10 ? 3 : 2), W - padR / 2 - 1, yl + 3);
}

async function quoteFor(sym) {
  const hit = qCache.get(sym);
  if (hit && Date.now() - hit.ts < Q_TTL) return hit.q;
  const s = store.get(sym);          // panels poll continuously — this is free and fresh
  if (s && s.px != null) {
    qCache.set(sym, { ts: Date.now(), q: s });
    return s;
  }
  if (qInflight.has(sym)) return qInflight.get(sym);
  // NB: getQuotes resolves to the ARRAY of quotes, not the response envelope
  const p = getQuotes([sym]).then(list => (Array.isArray(list) && list[0]) || null)
    .catch(() => null);
  qInflight.set(sym, p);
  const q = await p;
  qInflight.delete(sym);
  qCache.set(sym, { ts: Date.now(), q });
  if (qCache.size > 400) qCache.clear();
  return q;
}

async function barsFor(sym) {
  if (barsCache.has(sym)) return barsCache.get(sym);
  let bars = [];
  try {
    const h = await getHistory(sym, '6M');
    bars = (h && h.bars) || [];
  } catch { bars = []; }
  if (!bars.length) {
    const tk = sym.split(' ')[0];
    if (/^[A-Z]{1,6}(\.[A-Z])?$/.test(tk)) {   // scan-engine name off the live universe
      try {
        const d = await getQullBars(tk);
        bars = (d && d.bars) || [];
      } catch { bars = []; }
    }
  }
  if (barsCache.size > 250) barsCache.clear();
  if (bars.length) barsCache.set(sym, bars);     // an empty answer may be a passing outage
  return bars;
}

function position(x, y) {
  const W = card.offsetWidth, H = card.offsetHeight;
  let left = x + 16;
  if (left + W > window.innerWidth - 8) left = x - W - 16;
  left = Math.max(8, Math.min(left, Math.max(8, window.innerWidth - W - 8)));
  card.style.left = left + 'px';
  card.style.top = Math.max(8, Math.min(y - 24, window.innerHeight - H - 8)) + 'px';
}

function show(sym, x, y) {
  curSym = sym;
  const my = ++seq;
  if (!card) {
    card = el(`<div class="hcard"></div>`);
    document.body.appendChild(card);
  }
  const tkr = sym.split(' ')[0];
  card.innerHTML = `
    <div class="qh-h">
      <span class="qh-tk">${esc(tkr)}</span>
      <span class="qh-nm">…</span>
    </div>
    <canvas width="272" height="118"></canvas>
    <div class="qh-g"></div>
    <div class="qh-f">CLICK FOR DES · ESC CLOSES</div>`;
  card.style.display = 'block';
  position(x, y);
  blank(card.querySelector('canvas'), 'LOADING CHART …');

  (async () => {
    const q = await quoteFor(sym);
    if (my !== seq || curSym !== sym || !card) return;
    const D = q && q.dec != null ? q.dec : 2;
    card.querySelector('.qh-h').innerHTML = `
      <span class="qh-tk">${esc(tkr)}</span>
      <span class="qh-nm">${esc(q && q.name ? q.name : (q ? '' : 'NOT ON THE LIVE FEED'))}</span>
      ${q && q.px != null ? `<span class="qh-px">${fmtPx(q.px, D)}</span>
      <span class="qh-ch ${chgCls(q.chg)}">${fmtPct(q.pct)}</span>` : ''}`;
    const cell = (l, v) => `<div><span>${l}</span><b>${v ?? '—'}</b></div>`;
    card.querySelector('.qh-g').innerHTML = [
      cell('OPEN', q && q.open != null ? fmtPx(q.open, D) : null),
      cell('HIGH', q && q.high != null ? fmtPx(q.high, D) : null),
      cell('LOW', q && q.low != null ? fmtPx(q.low, D) : null),
      cell('PREV', q && q.prev_close != null ? fmtPx(q.prev_close, D) : null),
      cell('VWAP', q && q.vwap != null ? fmtPx(q.vwap, D) : null),
      cell('VOL', q && q.volume != null ? fmtVol(q.volume) : null),
      cell('52W', q && q.ylow != null && q.yhigh != null
        ? `${fmtPx(q.ylow, D)}–${fmtPx(q.yhigh, D)}` : null),
      cell('MKT CAP', q && q.cap != null ? fmtMoney(q.cap) : null),
      cell('P/E', q && q.pe != null ? q.pe : null),
    ].join('');
    position(x, y);
  })();

  (async () => {
    const cv = card.querySelector('canvas');
    const bars = await barsFor(sym);
    if (my !== seq || curSym !== sym || !card) return;
    draw(cv, bars);
  })();
}

export function initHoverCard() {
  document.addEventListener('mouseover', e => {
    if (e.target.closest('canvas')) return;          // charts run their own hover logic
    const t = e.target.closest('[data-sym]');
    const sym = t ? t.getAttribute('data-sym') : null;
    if (sym && sym === curSym && card && card.style.display === 'block') return;
    clearTimeout(showT);
    if (!sym) {
      if (card && card.style.display === 'block') {
        clearTimeout(hideT);
        hideT = setTimeout(hide, 220);
      }
      return;
    }
    clearTimeout(hideT);
    const open = card && card.style.display === 'block';
    const x = e.clientX, y = e.clientY;
    showT = setTimeout(() => show(sym, x, y), open ? 50 : 300);
  });
  document.addEventListener('click', () => { clearTimeout(showT); hide(); });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' || e.key === 'Enter') { clearTimeout(showT); hide(); }
  });
  window.addEventListener('scroll', hide, true);     // rows move under the cursor
  document.documentElement.addEventListener('mouseleave', hide);
}

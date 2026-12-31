// shared helpers
export const $ = (s, el = document) => el.querySelector(s);
export const $$ = (s, el = document) => [...el.querySelectorAll(s)];

export function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

export function el(html) {
  const t = document.createElement('template');
  t.innerHTML = html.trim();
  return t.content.firstElementChild;
}

// Every API field is untrusted third-party data: a numeric field that arrives
// as a string must never flow through String.toLocaleString into innerHTML.
// Coerce to a real number first — anything non-finite renders as '—'.
// NB: Number(null) and Number('') are both 0, so missing fields must be
// filtered before coercion or they would render as a real zero.
function num(v) {
  if (v == null || v === '') return null;
  const n = typeof v === 'number' ? v : Number(v);
  return Number.isFinite(n) ? n : null;
}

export function fmtPx(v, dec = 2) {
  const n = num(v);
  if (n == null) return '—';
  return n.toLocaleString('en-US', { minimumFractionDigits: dec, maximumFractionDigits: dec });
}

export function fmtChg(v, dec = 2) {
  const n = num(v);
  if (n == null) return '—';
  return (n > 0 ? '+' : '') + n.toLocaleString('en-US', { minimumFractionDigits: dec, maximumFractionDigits: dec });
}

export function fmtPct(v) {
  const n = num(v);
  if (n == null) return '—';
  return (n > 0 ? '+' : '') + n.toFixed(2) + '%';
}

export function fmtVol(v) {
  const n = num(v);
  if (n == null || n === 0) return '—';   // 0 volume renders as '—' (bonds, FX)
  const a = Math.abs(n);
  if (a >= 1e12) return (n / 1e12).toFixed(2) + 'T';
  if (a >= 1e9) return (n / 1e9).toFixed(2) + 'B';
  if (a >= 1e6) return (n / 1e6).toFixed(2) + 'M';
  if (a >= 1e3) return (n / 1e3).toFixed(1) + 'K';
  return String(Math.round(n));
}

export function fmtMoney(v) {
  const n = num(v);
  if (n == null) return '—';
  return '$' + fmtVol(n);
}

export function fmtTime(ts) {
  if (!ts) return '';
  return new Date(ts * 1000).toLocaleTimeString('en-US', { hour12: false });
}

export function fmtHM(ts) {
  if (!ts) return '';
  const d = new Date(ts * 1000);
  return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
}

export function fmtDT(ts) {
  if (!ts) return '';
  const d = new Date(ts * 1000);
  const M = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][d.getMonth()];
  return `${M} ${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

export function chgCls(v) {
  const n = num(v);
  return n == null ? '' : n > 0 ? 'up' : n < 0 ? 'dn' : '';
}

export function shortName(q) {
  if (!q || typeof q.name !== 'string') return '';
  return q.name.replace(/\s+(Index|Curncy|Comdty|Equity)$/, '');
}

// flash a cell green/red when its numeric text changes.
// Throttled per node: the sim touches nearly every price every second, and
// restarting the blink each time leaves cells permanently tinted. One blink
// per cell per ~2s reads as discrete ticks instead of a strobing wall.
const _lastFlash = new WeakMap();

export function flashEl(node, dir) {
  if (!node || !node.classList) return;
  const now = performance.now();
  if (now - (_lastFlash.get(node) || 0) < 2200) return;
  _lastFlash.set(node, now);
  node.classList.remove('fl-up', 'fl-dn');
  void node.offsetWidth;
  node.classList.add(dir >= 0 ? 'fl-up' : 'fl-dn');
}

export function debounce(fn, ms) {
  let t = null;
  return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
}

// rows: array of arrays; downloads as a CSV file
export function downloadCSV(name, rows) {
  const csv = rows.map(r => r.map(v => {
    let s = String(v ?? '');
    // formula injection: a leading =+-@ executes as a formula in Excel
    // (plain signed numbers are safe, and quoting them exported losses as text)
    if (/^[=+\-@]/.test(s) && !/^[+-][\d.,]+%?$/.test(s)) s = "'" + s;
    return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  }).join(',')).join('\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv' }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 4000);
}

// Closing prices of several bar series on the dates they all share. Lining
// series up by position compares different days as soon as calendars differ
// (crypto trades weekends, Tokyo and New York keep different holidays).
export function alignCloses(series) {
  const day = t => (typeof t === 'number' ? new Date(t * 1000).toISOString().slice(0, 10) : t);
  const maps = series.map(bars => new Map((bars || []).map(b => [day(b[0]), b[4]])));
  if (!maps.length) return [];
  const dates = [...maps[0].keys()].filter(d => maps.every(m => m.has(d))).sort();
  return maps.map(m => dates.map(d => m.get(d)));
}

export function cssVar(name, fallback = '') {
  const v = getComputedStyle(document.body).getPropertyValue(name).trim();
  return v || fallback;
}

// rows of strings from a DOM table (includes thead + tfoot)
export function tableRows(table) {
  return [...table.querySelectorAll('tr')].map(tr =>
    [...tr.children].map(td => td.textContent.trim()));
}

// short two-tone chime for alerts (lazy AudioContext: needs a prior gesture)
let _ac = null;
export function chime() {
  try {
    _ac = _ac || new (window.AudioContext || window.webkitAudioContext)();
    const t = _ac.currentTime;
    [[880, 0], [1318.5, 0.14]].forEach(([freq, at]) => {
      const o = _ac.createOscillator(), g = _ac.createGain();
      o.type = 'sine'; o.frequency.value = freq;
      g.gain.setValueAtTime(0.0001, t + at);
      g.gain.exponentialRampToValueAtTime(0.12, t + at + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t + at + 0.30);
      o.connect(g); g.connect(_ac.destination);
      o.start(t + at); o.stop(t + at + 0.32);
    });
  } catch { /* audio is a nicety */ }
}

// download a canvas as PNG
export function downloadPNG(name, canvas) {
  canvas.toBlob(b => {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(b);
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  });
}

/** Status-bar text for the full-market scan: how many stocks, how far along. */
export function scanLabel(sc) {
  const n = v => Number(v || 0).toLocaleString('en-US');
  const at = ts => new Date(ts * 1000).toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit', hour12: false });
  const mk = String(sc.market || '').toUpperCase();
  const bad = sc.failed ? ` · ${n(sc.failed)} FAILED` : '';
  const pct = sc.total ? Math.floor(100 * sc.done / sc.total) : null;
  if (sc.running) {
    const count = sc.total ? ` ${n(sc.done)} / ${n(sc.total)} STOCKS · ${pct}%` : '';
    return sc.resumes
      ? { cls: 'wait', pct, text: `SCAN ${mk}${count}${bad} · PAUSED BY NASDAQ, RETRY ${at(sc.resumes)}` }
      : { cls: 'on', pct, text: count ? `SCANNING ${mk}${count}${bad}` : `SCAN ${mk} STARTING` };
  }
  if (sc.finished && sc.done) return { cls: '', pct: null, text: `SCANNED ${mk} ${n(sc.done)} / ${n(sc.total)} STOCKS${bad} · ${at(sc.finished)}` };
  return { cls: '', pct: null, text: 'NO SCAN YET' };
}

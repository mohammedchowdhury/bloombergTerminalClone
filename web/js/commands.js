// Command parser + autocomplete (Bloomberg-style <GO> line)
import { $, $$, esc, debounce } from './util.js';
import { resolve } from './data.js';
import { APPS, slots, runInActive, activePanel, activateSecurity, saveSceneTo, loadScene, layout, setRestoring } from './panels.js';

// lazily derived: apps register after this module loads
const fnWords = () => new Set(Object.keys(APPS));
const state = { sector: 'EQUITY', lastFn: 'DES', lastSecurity: null, lastSecurityKind: null };
// per-function defaults: the security used when nothing context-appropriate has been viewed
const DEFAULT_SEC = {
  DES: ['AAPL US Equity'], GP: ['AAPL US Equity'], GIP: ['SPX Index'],
  QR: ['EURUSD Curncy'], N: ['NVDA US Equity'], OMON: ['AAPL US Equity', 'eq'],
  RV: ['MSFT US Equity'], YAS: ['T 4.0 08/34 Govt', 'bond'], EE: ['AAPL US Equity', 'eq'],
  FA: ['MSFT US Equity', 'eq'],
};
const HKEY = 'blm_hist';
let hist = [];
try {
  const parsed = JSON.parse(localStorage.getItem(HKEY));
  hist = Array.isArray(parsed) ? parsed.filter(x => typeof x === 'string') : [];
} catch { hist = []; }

function pushHist(cmd) {
  hist = hist.filter(h => h !== cmd);
  hist.unshift(cmd);
  if (hist.length > 60) hist.pop();
  try { localStorage.setItem(HKEY, JSON.stringify(hist)); } catch { /* noop */ }
}

const FN_NEEDS_SEC = new Set(['DES', 'GP', 'GIP', 'QR', 'OMON', 'RV', 'YAS', 'EE', 'FA']);

export function parse(cmd) {
  const s = (cmd || '').trim().toUpperCase().replace(/\s+/g, ' ');
  if (!s) return null;
  const toks = s.split(' ');
  if (fnWords().has(toks[0])) {
    return { fn: toks[0], raw: s, security: toks.slice(1).join(' '), args: toks.slice(1), fnFirst: true };
  }
  const last = toks[toks.length - 1];
  if (fnWords().has(last) && toks.length > 1) {
    return { fn: last, raw: s, security: toks.slice(0, -1).join(' '), args: toks.slice(0, -1), fnFirst: false };
  }
  return { fn: state.lastFn, raw: s, security: s, args: toks, fnFirst: false };
}

// functions whose first arg is a plain security (resolve it)
function secArgFn(fn) {
  return FN_NEEDS_SEC.has(fn) || fn === 'N';
}

export async function execute(cmd) {
  const p = parse(cmd);
  if (!p) return;
  pushHist(p.raw);
  if (fnWords().has(p.fn) && !p.fnFirst) state.lastFn = p.fn;

  if (!p.security && secArgFn(p.fn)) {
    // bare function <GO>: use the last security viewed — but only when its
    // asset class fits the function (YAS needs a bond, OMON needs an equity)
    const need = DEFAULT_SEC[p.fn] && DEFAULT_SEC[p.fn][1];
    const memOk = state.lastSecurity && (need == null || state.lastSecurityKind === need);
    p.security = memOk ? state.lastSecurity : (DEFAULT_SEC[p.fn] ? DEFAULT_SEC[p.fn][0] : 'AAPL US Equity');
  }
  if (p.security && secArgFn(p.fn)) {
    try {
      const m = await resolve(p.security);
      if (!m.length) {
        activePanel().error(`UNKNOWN SECURITY: ${p.security}`, 'Check the ticker — or type <HELP><GO>');
        return;
      }
      // prefer a match in the sector selected on the function-key strip —
      // but a function with a hard asset-class need (YAS → bond) wins first
      const need = DEFAULT_SEC[p.fn] && DEFAULT_SEC[p.fn][1];
      const wantKind = need || { EQUITY: 'eq', INDEX: 'idx', CURNCY: 'fx', CMDTY: 'cmd',
                       GOVT: 'bond', CORP: 'bond', MUNI: 'bond' }[state.sector];
      const best = (wantKind && m.find(x => x.kind === wantKind)) || m[0];
      p.security = best.symbol;
      state.lastSecurity = p.security;       // context memory for bare <GO> next time
      state.lastSecurityKind = best.kind;
    } catch (e) {
      activePanel().error(`RESOLVE FAILED: ${e.message}`);
      return;
    }
  }
  // workspace commands handled inline (no screen)
  const A = p.fnFirst ? p.args : p.args;
  const slot = A.length === 1 ? +A[0] : NaN;
  if (p.fn === 'SCEN' && Number.isInteger(slot) && slot >= 1 && slot <= 9) {
    saveSceneTo(slot);
    window.dispatchEvent(new CustomEvent('blm-toast', { detail: `<span class="amber">◆ SCENE</span> WORKSPACE SAVED TO SLOT <b>${slot}</b>` }));
    return;
  }
  if ((p.fn === 'SCEN' || p.fn === 'RCL') && p.fnFirst && A.length === 1 && !Number.isInteger(slot)) {
    activePanel().error(`${p.fn}: SLOT MUST BE AN INTEGER`, `e.g. ${p.fn} 3 <GO>`);
    return;
  }
  if (p.fn === 'RCL' && Number.isInteger(slot) && slot >= 0 && slot <= 9) {
    const s = loadScene(slot);
    if (!s) {
      activePanel().error(`RCL: SLOT ${slot} IS EMPTY`, `Save one first: SCEN ${slot || 1} <GO>`);
      return;
    }
    setRestoring(true);
    layout(Math.min(4, Math.max(1, s.n)));
    $$('#laybar button').forEach(b => b.classList.toggle('on', +b.dataset.lay === Math.min(4, Math.max(1, s.n))));
    s.panels.forEach((sp, i) => { if (sp && sp.fn && APPS[sp.fn] && slots[i]) slots[i].run(sp.fn, sp.args || {}); });
    setTimeout(() => setRestoring(false), 2000);
    window.dispatchEvent(new CustomEvent('blm-toast', { detail: `<span class="amber">◆ SCENE</span> RECALLED SLOT <b>${slot}</b>` }));
    return;
  }
  // G2 resolves its two arguments inside the app — pass through untouched
  runInActive(p.fn, p);
  // security-first commands focus a name: sync linked panels onto it
  if (!p.fnFirst && p.security) activateSecurity(p.security, activePanel());
}

/* ---------------- autocomplete ---------------- */
const ac = document.getElementById('ac');
const input = document.getElementById('cmd');
let items = [];
let sel = -1;
const resCache = new Map();

async function resFor(q) {
  if (!q) return [];
  if (resCache.has(q)) return resCache.get(q);
  try {
    const m = await resolve(q);
    if (m.length) resCache.set(q, m);      // a miss may resolve once the feed is up
    if (resCache.size > 200) resCache.clear();
    return m;
  } catch { return []; }
}

function renderAc(groups) {
  items = [];
  sel = -1;
  let html = '';
  for (const [head, rows] of groups) {
    if (!rows.length) continue;
    html += `<div class="ac-h">${head}</div>`;
    for (const r of rows) {
      const idx = items.length;
      items.push(r);
      html += `<div class="ac-i" data-i="${idx}">
        <span class="t">${esc(r.text)}</span>
        <span class="d">${esc(r.desc)}</span>
        <span class="k">${esc(r.kind)}</span></div>`;
    }
  }
  if (!items.length) { ac.hidden = true; return; }
  ac.innerHTML = html;
  ac.hidden = false;
}

function markSel() {
  $$('.ac-i', ac).forEach(n => n.classList.toggle('sel', +n.dataset.i === sel));
  const elSel = ac.querySelector('.ac-i.sel');
  if (elSel) elSel.scrollIntoView({ block: 'nearest' });
}

function pick(i, exec) {
  const r = items[i];
  if (!r) return;
  ac.hidden = true;
  if (r.fnWord) {
    input.value = r.text + ' ';
    input.focus();
    suggest();
  } else {
    input.value = r.text;
    if (exec) { input.blur(); execute(input.value); clearInputSoon(); }
  }
}

let lastPlain = '';
const doRes = debounce(async () => {
  if (!input.value.trim()) return;
  const s = input.value.trim().toUpperCase();
  const toks = s.split(' ');
  let q = s;
  let prefix = '';
  if (fnWords().has(toks[0]) && toks.length > 1) { q = toks.slice(1).join(' '); prefix = toks[0] + ' '; }
  if (!q) return;
  const m = await resFor(q);
  // the line moved on (or was submitted) while this was in flight
  if (input.value.trim().toUpperCase() !== s || document.activeElement !== input) return;
  const rows = m.slice(0, 7).map(x => ({
    text: prefix + x.symbol,
    desc: x.name + ' — ' + x.exch,
    kind: x.kind.toUpperCase(),
  }));
  const fns = [...fnWords()].filter(f => q.split(' ').length === 1 && f.startsWith(q)).slice(0, 6)
    .map(f => ({ fnWord: true, text: f, desc: APPS[f] && APPS[f].title({}) || '', kind: 'FN' }));
  renderAc([['FUNCTIONS', fns], ['SECURITIES', rows]]);
}, 130);

function suggest() {
  const s = input.value.trim().toUpperCase();
  if (!s) { ac.hidden = true; return; }
  const toks = s.split(' ');
  lastPlain = s;
  if (fnWords().has(toks[0]) && toks.length > 1) {
    doRes();          // security suggestions for the argument
    return;
  }
  if (toks.length === 1) {
    const fns = [...fnWords()].filter(f => f.startsWith(s)).slice(0, 6)
      .map(f => ({ fnWord: true, text: f, desc: APPS[f] && APPS[f].title({}) || '', kind: 'FN' }));
    renderAc([['FUNCTIONS', fns]]);
    doRes();          // async securities merge in
    return;
  }
  doRes();
}

function clearInputSoon() { setTimeout(() => { input.value = ''; }, 40); }

export function initCommands() {
  input.addEventListener('input', suggest);
  input.addEventListener('focus', () => { if (input.value.trim()) suggest(); });
  input.addEventListener('keydown', e => {
    if (e.key === 'Enter') {
      if (sel >= 0) { pick(sel, true); e.preventDefault(); return; }
      ac.hidden = true;
      const v = input.value;
      clearInputSoon();
      if (v.trim()) execute(v);
      e.preventDefault();
    } else if (e.key === 'Tab') {
      e.preventDefault();
      if (sel >= 0) pick(sel, false);
      else if (items.length) pick(0, false);
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (ac.hidden) {                     // history
        const i = hist.indexOf(input.value.trim().toUpperCase());
        input.value = i > 0 ? hist[i - 1] : '';   // back toward the newest, then empty
      } else { sel = Math.min(sel + 1, items.length - 1); markSel(); }
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      if (ac.hidden) {
        const i = hist.indexOf(input.value.trim().toUpperCase());
        input.value = hist[Math.min(i + 1, hist.length - 1)] || hist[0] || '';
      } else { sel = Math.max(sel - 1, 0); markSel(); }
    } else if (e.key === 'Escape') {
      ac.hidden = true;
      input.blur();
    }
  });
  ac.addEventListener('mousedown', e => {
    const it = e.target.closest('.ac-i');
    if (it) { e.preventDefault(); pick(+it.dataset.i, true); }
  });
  document.addEventListener('click', e => {
    if (!ac.contains(e.target) && e.target !== input) ac.hidden = true;
  });
}

export function historyList() { return hist; }
export function cmdInput() { return input; }
export function commandState() { return state; }

// Terminal shell: boot screen, command line, function keys, clocks,
// ticker tape, status bar, default screens.
import { $, $$, esc, fmtPx, fmtChg, fmtPct, chgCls, shortName, chime, flashEl, el, scanLabel } from './util.js';
import { getQuotes, getStatus, getMovers, store } from './data.js';
import { onTick, onNews, onStatus, onAlert } from './feed.js';
import { initPanels, registerApps, slots, layout, setActive, addWatch, dispatchTick, dispatchNews, loadScene, setRestoring, activePanel } from './panels.js';
import { APPS } from './apps.js';
import { initCommands, execute, commandState } from './commands.js';
import { initHoverCard } from './hovercard.js';

/* ---------------- function key strip ---------------- */
const FKEYS = [
  ['F1', 'HELP', () => execute('HELP')],
  ['F2', 'GOVT', () => { setSector('GOVT'); execute('BOND GOVT'); }],
  ['F3', 'CORP', () => { setSector('CORP'); execute('BOND CORP'); }],
  ['F4', 'MTGE', () => { setSector('MTGE'); execute('MTGE'); }],
  ['F5', 'M-MKT', () => { setSector('M-MKT'); execute('MMKT'); }],
  ['F6', 'MUNI', () => { setSector('MUNI'); execute('BOND MUNI'); }],
  ['F7', 'PFD', () => { setSector('PFD'); execute('SECT PREFERRED STOCK'); }],
  ['F8', 'EQUITY', () => { setSector('EQUITY'); execute('EQS'); }],
  ['F9', 'CMDTY', () => { setSector('CMDTY'); execute('SECT COMMODITY'); }],
  ['F10', 'CURNCY', () => { setSector('CURNCY'); execute('FXC'); }],
  ['F11', 'INDEX', () => { setSector('INDEX'); execute('SECT INDEX'); }],
  ['F12', 'CLIENT', () => execute('PORT')],
];
function setSector(s) {
  commandState().sector = s;
  $$('#fkeys .fk').forEach(k => k.classList.toggle('sel', k.dataset.t === s));
}

function buildFkeys() {
  const nav = $('#fkeys');
  for (const [num, label, act] of FKEYS) {
    const k = document.createElement('span');
    k.className = 'fk';
    k.dataset.t = label;
    k.innerHTML = `<span class="n">${num}</span><span class="t">${label}</span>`;
    k.addEventListener('click', () => {
      k.classList.add('flash');
      setTimeout(() => k.classList.remove('flash'), 250);
      act();
    });
    nav.appendChild(k);
  }
}

/* ---------------- clocks ---------------- */
const CITIES = [['NY', 'America/New_York'], ['LDN', 'Europe/London'], ['ZRH', 'Europe/Zurich'], ['TYO', 'Asia/Tokyo']];
function buildClocks() {
  const box = $('#clocks');
  box.innerHTML = CITIES.map(([c]) => `<div class="clk" data-city="${c}"><div class="c-city">${c}</div><div class="c-time">--:--:--</div></div>`).join('');
  const tickClocks = () => {
    const now = new Date();
    for (const [c, tz] of CITIES) {
      const elC = box.querySelector(`[data-city="${c}"] .c-time`);
      if (elC) elC.textContent = now.toLocaleTimeString('en-GB', { timeZone: tz, hour12: false });
    }
  };
  tickClocks();
  setInterval(tickClocks, 1000);
}

/* ---------------- ticker tape ---------------- */
const TAPE = ['SPX Index', 'INDU Index', 'CCMP Index', 'RTY Index', 'VIX Index', 'NKY Index', 'DAX Index', 'UKX Index',
  'EURUSD Curncy', 'USDJPY Curncy', 'GBPUSD Curncy', 'USGG10YR Index', 'GC1 Comdty', 'CL1 Comdty', 'XBTUSD Curncy',
  'AAPL US Equity', 'MSFT US Equity', 'NVDA US Equity', 'AMZN US Equity', 'GOOGL US Equity', 'META US Equity',
  'TSLA US Equity', 'JPM US Equity', 'WMT US Equity', 'XOM US Equity'];

let tapePaused = false;
let tapeOff = 0;
let tapeHalf = 1;

function tapeItemHTML(q) {
  return `<span class="ti" data-t="${esc(q.symbol)}" title="${esc(q.symbol)}">
    <span class="ts">${esc(q.symbol.split(' ')[0])}</span>
    <span class="tp">${fmtPx(q.px, q.dec)}</span>
    <span class="tc ${chgCls(q.chg)}">${fmtChg(q.chg, q.dec)} ${fmtPct(q.pct)}</span></span>`;
}

async function buildTape() {
  const track = $('#tape-track');
  // retry with backoff: a first-fetch failure must not leave the tape empty
  // for the whole session
  for (let attempt = 0; attempt < 5; attempt++) {
    try {
      // whole live universe scrolls the tape (bonds stay on their own screens)
      const d = await getMovers();
      const syms = (d.symbols || []).filter(x => {
        const i = x.split(' ').slice(1).join(' ');
        return i !== 'Govt' && i !== 'Corp' && i !== 'Muni';
      });
      const qs = (await getQuotes(syms)).slice().sort((a, b) => (b.cap || 0) - (a.cap || 0));
      const html = qs.map(tapeItemHTML).join('');
      track.innerHTML = html + html;    // two copies for a seamless loop
      tapeHalf = track.scrollWidth / 2 || 1;
      addWatch(syms);                   // marquee symbols join the live stream
      break;
    } catch {
      await new Promise(r => setTimeout(r, 3000 * (attempt + 1)));
    }
  }
  $('#tape').addEventListener('mouseenter', () => { tapePaused = true; });
  $('#tape').addEventListener('mouseleave', () => { tapePaused = false; });
  const step = () => {
    if (!tapePaused && tapeHalf > 1) {
      tapeOff -= 0.55;
      if (-tapeOff >= tapeHalf) tapeOff += tapeHalf;
      track.style.transform = `translateX(${tapeOff.toFixed(1)}px)`;
    }
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
  window.addEventListener('resize', () => { tapeHalf = track.scrollWidth / 2 || 1; });
}

function tapeTick(qs) {
  const track = $('#tape-track');
  if (!track) return;
  for (const q of qs) {
    for (const node of track.querySelectorAll(`[data-t="${CSS.escape(q.symbol)}"]`)) {
      const p = node.querySelector('.tp');
      const prev = parseFloat(p.dataset.v || 'NaN');
      const prevText = p.textContent;
      p.textContent = fmtPx(q.px, q.dec);
      p.dataset.v = q.px;
      const c = node.querySelector('.tc');
      c.textContent = `${fmtChg(q.chg, q.dec)} ${fmtPct(q.pct)}`;
      c.className = `tc ${chgCls(q.chg)}`;
      // blink only when the displayed price actually moved (and at most ~1/s)
      if (!Number.isNaN(prev) && prev !== q.px && prevText !== p.textContent) {
        flashEl(node, q.px - prev);
      }
    }
  }
}

/* ---------------- status bar ---------------- */
let msgCount = 0;
function paintScan(sc) {
  const n = $('#st-scan');
  if (!n || !sc) return;
  const { cls, text, pct } = scanLabel(sc);
  n.className = cls;
  n.textContent = text;
  if (pct != null) n.append(el(`<span class="bar"><i style="width:${pct}%"></i></span>`));
}
function wireStatus() {
  const dot = $('#st-dot'), conn = $('#st-conn'), feed = $('#st-feed'), msgs = $('#st-msgs');
  onStatus(s => {
    dot.className = s === 'up' ? 'up' : 'down';
    conn.textContent = s === 'up' ? 'CONNECTED' : 'RECONNECTING';
  });
  const poll = async () => {
    try {
      const st = await getStatus();
      feed.textContent = `FEED ${st.mode.toUpperCase()} · LIVE ${st.live} / SIM ${st.sim}`;
      paintScan(st.scan);
      $('#st-user').textContent = `USER OPERATOR · DESK 1`;
      if (st.live_only) {
        const note = document.getElementById('st-note');
        note.textContent = 'REAL DATA ONLY — NO SIMULATED PRICES';
        note.className = 'up';
      }
      return st;
    } catch { feed.textContent = 'FEED UNREACHABLE'; return null; }
  };
  // follow a running scan closely, otherwise check now and then
  const loop = async () => {
    const st = await poll();
    setTimeout(loop, st && st.scan && st.scan.running ? 3000 : 12000);
  };
  loop();
  onTick(() => {
    msgCount += 1;
    if (msgCount % 5 === 0) msgs.textContent = `MSGS ${msgCount}`;
  });
}

/* ---------------- global click / keys ---------------- */
function wireGlobal() {
  // <GO> key executes whatever is on the command line (mouse-friendly)
  $('#cmd-label').addEventListener('click', () => {
    const c = $('#cmd');
    const v = (c.value || '').trim();
    if (v) { c.value = ''; execute(v); }
    c.focus();
  });
  document.addEventListener('click', e => {
    const c = e.target.closest('[data-cmd]');
    if (c) { execute(c.dataset.cmd); return; }
    const s = e.target.closest('[data-sym]');
    if (s) { execute(s.dataset.sym); return; }
  });
document.addEventListener('keydown', e => {
  const inInput = e.target === $('#cmd') || ['INPUT', 'SELECT', 'TEXTAREA'].includes(e.target.tagName);
  if (e.key === 'F1') { e.preventDefault(); execute('HELP'); return; }
  if (e.key === 'F12' || e.key === 'F5') return;   // leave devtools/refresh alone
  if (e.altKey && e.key === 'ArrowLeft' && !inInput) {  // panel back, browser-style
    e.preventDefault();
    activePanel().goBack();
    return;
  }
  const fk = FKEYS.find(f => f[0] === e.key);      // physical F-keys drive the strip
  if (fk) { e.preventDefault(); fk[2](); return; }
  if (e.altKey && e.key >= '1' && e.key <= '4' && !inInput) {  // workspace layouts
    e.preventDefault();
    $$('#laybar button').forEach(x => x.classList.toggle('on', +x.dataset.lay === +e.key));
    layout(+e.key);
    return;
  }
  if (inInput) return;                             // commands.js owns Enter inside #cmd
    if (e.key === 'Enter') {                          // <GO> from anywhere
      const c = $('#cmd');
      const v = (c.value || '').trim();
      c.focus();
      if (v) { c.value = ''; execute(v); }
      e.preventDefault();
      return;
    }
    if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
      $('#cmd').focus();   // typed characters land in the command line
    }
  });
  $$('#laybar button').forEach(b => b.addEventListener('click', () => {
    $$('#laybar button').forEach(x => x.classList.remove('on'));
    b.classList.add('on');
    layout(+b.dataset.lay);
  }));
}

/* ---------------- alert toasts ---------------- */
function toast(html, ms = 9000) {
  const box = $('#toasts');
  if (!box) return;
  const t = document.createElement('div');
  t.className = 'toast';
  t.innerHTML = html;
  t.addEventListener('click', () => t.remove());
  box.appendChild(t);
  requestAnimationFrame(() => t.classList.add('in'));
  setTimeout(() => { t.classList.remove('in'); setTimeout(() => t.remove(), 400); }, ms);
}

/* ---------------- phosphor theme ---------------- */
function applyTheme(name) {
  document.body.classList.toggle('t-green', name === 'green');
  document.body.classList.toggle('t-white', name === 'white');
  try { localStorage.setItem('blm_theme', name); } catch { /* noop */ }
  $$('#themeb button').forEach(b => b.classList.toggle('on', b.dataset.th === name));
}

function buildTheme() {
  const saved = (() => { try { return localStorage.getItem('blm_theme'); } catch { return null; } })() || 'amber';
  applyTheme(saved);
  $$('#themeb button').forEach(b => b.addEventListener('click', () => applyTheme(b.dataset.th)));
}

/* ---------------- boot screen ---------------- */
const BOOT_LINES = [
  ['BLOOMBERG PROFESSIONAL® SERVICE  —  TERMINAL CLONE', ''],
  ['EDUCATIONAL USE ONLY — NOT AFFILIATED WITH BLOOMBERG L.P.', 'dim'],
  ['', ''],
  ['TERMINAL ID: 4C1-9E27        NODE: LOCALHOST', ''],
  ['USER: OPERATOR              DESK: DESK 1', ''],
  ['', ''],
  ['CONNECTING TO MARKET DATA FEED .......... OK', 'ok'],
  ['AUTHENTICATING USER ..................... OK', 'ok'],
  ['LOADING SECURITY MASTER (… INSTRUMENTS) OK', 'ok'],
  ['LOADING NEWS WIRE ....................... OK', 'ok'],
  ['REAL-TIME STREAM ........................ OK', 'ok'],
  ['', ''],
  ['READY.', ''],
];
let bootDone = false;

async function boot() {
  const log = $('#boot-log');
  // keep the instrument count honest: patch it once both the answer and the
  // boot line exist (the animation types lines over ~1.5s)
  fetch('/api/status').then(r => r.json()).then(st => {
    if (!st || !st.instruments) return;
    const patch = () => {
      const line = log.children[8];
      if (line) line.textContent = `LOADING SECURITY MASTER (${st.instruments} INSTRUMENTS) OK`;
      else setTimeout(patch, 60);
    };
    patch();
  }).catch(() => { });
  const t0 = Date.now();
  for (const [txt, cls] of BOOT_LINES) {
    const line = document.createElement('span');
    if (cls) line.className = cls;
    line.textContent = txt;
    log.appendChild(line);
    log.appendChild(document.createTextNode('\n'));
    if (document.hidden || bootDone || Date.now() - t0 > 1800) continue;  // never dawdle
    await new Promise(r => setTimeout(r, 45));
  }
  if (!bootDone) {
    const go = $('#boot-go');
    if (go) go.hidden = false;
  }
}

function dismissBoot() {
  if (bootDone) return;
  bootDone = true;
  const b = $('#boot');
  if (b) {
    b.classList.add('off');
    setTimeout(() => b.remove(), 600);
  }
}

/* ---------------- start ---------------- */
registerApps(APPS);
initPanels($('#grid'), 3);
initCommands();
buildFkeys();
buildClocks();
buildTape();
wireStatus();
wireGlobal();
initHoverCard();
buildTheme();
wireSession();

addWatch(TAPE);

// restore the persisted workspace scene, else the default WEI/GP/TOP desk
const scene = loadScene();
setRestoring(true);
layout(scene ? Math.min(4, Math.max(1, scene.n | 0)) : 3);
$$('#laybar button').forEach(b => b.classList.toggle('on', +b.dataset.lay === (scene ? Math.min(4, Math.max(1, scene.n | 0)) : 3)));
const toRun = (scene && scene.panels) ? scene.panels : null;
if (toRun) {
  toRun.forEach((p, i) => { if (p && p.fn && APPS[p.fn] && slots[i]) slots[i].run(p.fn, p.args || {}); });
} else {
  slots[0].run('WEI', {});
  slots[1].run('GP', { security: 'AAPL US Equity', raw: 'GP AAPL US EQUITY', args: ['AAPL', 'US', 'EQUITY'], fnFirst: true });
  slots[2].run('TOP', {});
}
setTimeout(() => setRestoring(false), 2500);
setActive(slots[1]);

onTick(qs => { dispatchTick(qs); tapeTick(qs); });
onNews(item => dispatchNews(item));
onAlert(a => {
  chime();
  const sym = typeof a.symbol === 'string' ? a.symbol : '?';
  const px = a.last != null ? fmtPx(a.last, a.px < 5 ? 4 : 2) : '';
  toast(`<span class="amber">◈ ALERT</span> <b>${esc(sym.split(' ')[0])}</b> ${esc(a.op)} ${fmtPx(a.px, a.px < 5 ? 4 : 2)} — LAST <b class="${a.op === '>' ? 'up' : 'dn'}">${px}</b>`);
});
window.addEventListener('blm-toast', e => toast(e.detail));

/* ---------------- NYSE session clock ---------------- */
function wireSession() {
  const el = $('#st-sess');
  if (!el) return;
  const tickSess = () => {
    const parts = new Intl.DateTimeFormat('en-US', {
      timeZone: 'America/New_York', hour12: false, weekday: 'short',
      hour: '2-digit', minute: '2-digit',
    }).formatToParts(new Date());
    const get = t => parts.find(p => p.type === t)?.value;
    const wd = get('weekday'), mins = (+get('hour') % 24) * 60 + (+get('minute'));
    let label, next;
    if (wd === 'Sat' || wd === 'Sun') { label = 'WEEKEND'; next = 'MON 09:30'; }
    else if (mins >= 240 && mins < 570) { label = 'PRE-MKT'; next = 'OPEN 09:30'; }
    else if (mins >= 570 && mins < 960) { label = 'OPEN'; next = 'CLOSE 16:00'; }
    else if (mins >= 960 && mins < 1200) { label = 'AFTER-HRS'; next = 'CLOSE 20:00'; }
    else { label = 'CLOSED'; next = 'PRE 04:00'; }
    el.textContent = `${label} · ${next} ET`;
    el.className = label === 'OPEN' ? 'up' : 'dim';
  };
  tickSess();
  setInterval(tickSess, 15000);
}

if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('/sw.js').catch(() => { /* offline cache is optional */ });
}

document.addEventListener('keydown', dismissBoot, { capture: true, once: true });
$('#boot').addEventListener('click', dismissBoot);
boot();

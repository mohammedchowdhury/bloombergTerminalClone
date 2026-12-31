// Terminal "apps": the screens behind each function code.
import {
  $, $$, esc, el, fmtPx, fmtChg, fmtPct, fmtVol, fmtMoney, fmtHM, fmtDT, fmtTime, chgCls, shortName, flashEl,
  downloadCSV, cssVar, tableRows, chime, downloadPNG, alignCloses,
} from './util.js';
import {
  getQuotes, getHistory, getNews, getMost, resolve, store,
  getScreen, getEco, getOptions, getAlerts, addAlert, removeAlert, clearAlerts, getPref, setPref,
  getCurve, getStats, getStatus, getBonds, getBondAnalysis, getTrades, getBook, getMtge, getWirp, getFund, getNewsSearch,
  getWhales, getWhale, getWhaleOverlap, getCongress, getCongressTop, getInsiders, getCalendar, getMacro, getScreenerAll, getMovers,
  getAlpha, startAlpha, getQull, runQullBacktest, runBacktest, getJobs,
} from './data.js';
import { makeChart, spark, compare } from './charts.js';
import { onAlert, pxBuffer } from './feed.js';
import { loadScene, refreshWatch } from './panels.js';

export const APPS = {};
const def = (fn, o) => { APPS[fn] = o; };

const symLink = (sym, label) => `<span class="cy" data-sym="${esc(sym)}">${esc(label ?? sym)}</span>`;

// hrefs come from third-party feeds: only http(s) may ever reach an anchor —
// esc() blocks attribute breakout but not a javascript: scheme
const safeHref = u => /^https?:\/\//i.test(String(u || '')) ? esc(u) : null;

function needSec(app, args, example) {
  if (args.security) return null;
  return { msg: `${app}: ENTER A SECURITY`, hint: `e.g. ${example}` };
}

/* ================================================================== WEI */
const WEI_GROUPS = {
  AMERICAS: ['INDU Index', 'SPX Index', 'CCMP Index', 'RTY Index', 'VIX Index', 'TSX Index', 'IBOV Index', 'MEXBOL Index'],
  EMEA: ['UKX Index', 'DAX Index', 'CAC Index', 'SX5E Index', 'SMI Index', 'IBEX Index'],
  'ASIA PACIFIC': ['NKY Index', 'HSI Index', 'SHCOMP Index', 'KOSPI Index', 'TWSE Index', 'SENSEX Index', 'AS51 Index'],
  'RATES · COMMODITIES · FX': ['USGG2YR Index', 'USGG10YR Index', 'GC1 Comdty', 'CL1 Comdty', 'EURUSD Curncy', 'USDJPY Curncy', 'XBTUSD Curncy'],
};

def('WEI', {
  title: () => 'World Equity Indices',
  async render(body) {
    const all = Object.values(WEI_GROUPS).flat();
    await getQuotes(all);
    body.innerHTML = `<div class="sec-h">WORLD EQUITY INDICES <span class="dim" style="float:right;font-weight:400">REAL-TIME · CLICK ROW FOR DES · <span class="cy" data-c="csv">CSV</span></span></div>`;
    const rowsBy = {};
    for (const [g, syms] of Object.entries(WEI_GROUPS)) {
      body.appendChild(el(`<div class="grp">${g}</div>`));
      const tb = el(`<table class="t"><thead><tr><th>NAME</th><th>TICKER</th><th class="num">LAST</th><th class="num">CHG</th><th class="num">%CHG</th><th class="num">TIME</th></tr></thead><tbody></tbody></table>`);
      const tbody = tb.querySelector('tbody');
      for (const s of syms) {
        const tr = el(`<tr data-sym="${esc(s)}">
          <td class="nm"></td><td class="tk"></td>
          <td class="num" data-c="px"></td><td class="num" data-c="ch"></td>
          <td class="num" data-c="pc"></td><td class="num tm" data-c="tm"></td></tr>`);
        tbody.appendChild(tr);
        rowsBy[s] = tr;
      }
      body.appendChild(tb);
    }
    const upd = (q, first) => {
      const tr = rowsBy[q.symbol];
      if (!tr) return;
      const px = tr.querySelector('[data-c="px"]'), ch = tr.querySelector('[data-c="ch"]'),
        pc = tr.querySelector('[data-c="pc"]'), tm = tr.querySelector('[data-c="tm"]');
      const prevPx = parseFloat(px.dataset.v || 'NaN');
      tr.querySelector('.nm').textContent = shortName(q);
      tr.querySelector('.tk').textContent = q.symbol.split(' ')[0];
      px.textContent = fmtPx(q.px, q.dec); px.dataset.v = q.px;
      ch.textContent = fmtChg(q.chg, q.dec); ch.className = 'num ' + chgCls(q.chg);
      pc.textContent = fmtPct(q.pct); pc.className = 'num ' + chgCls(q.chg);
      tm.textContent = fmtHM(q.ts);
      if (!first && !Number.isNaN(prevPx) && prevPx !== q.px) flashEl(px, q.px - prevPx);
    };
    for (const s of all) { const q = store.get(s); if (q) upd(q, true); }
    body.addEventListener('click', e => {
      if (e.target.dataset.c !== 'csv') return;
      const rows = [];
      body.querySelectorAll('table').forEach(tb => { rows.push(...tableRows(tb), ['']); });
      downloadCSV('wei.csv', rows);
    });
    return {
      watch: all,
      onTick(qs) { for (const q of qs) upd(q, false); },
    };
  },
});

/* ================================================================== DES */
def('DES', {
  title: a => a.security ? `Security Description — ${a.security}` : 'Security Description',
  async render(body, args, panel) {
    const err = needSec('DES', args, 'DES AAPL US Equity');
    if (err) { panel.error(err.msg, err.hint); return {}; }
    const sec = args.security;
    const [q] = await getQuotes([sec], true);
    if (!q) { panel.error(`UNKNOWN SECURITY: ${sec}`, 'Try typing the ticker and <GO> — or HELP'); return {}; }
    body.innerHTML = `
      <div class="des-top">
        <div>
          <div class="des-name">${esc(q.name)}</div>
          <div class="des-sym">${esc(q.symbol)}</div>
          <div class="des-meta">${esc(q.exch)} · ${esc(q.ccy)} · ${esc(q.sector)}${q.unit ? ' · ' + esc(q.unit) : ''}</div>
        </div>
        <span class="src-tag ${q.source === 'live' ? 'live' : ''}" data-c="src"></span>
        <div style="text-align:right;margin-left:auto">
          <div class="des-px" data-c="px"></div>
          <div class="des-chg" data-c="chg"></div>
        </div>
      </div>
      <div class="cols">
        <div>
          <div class="sec-h">DESCRIPTIVE INFORMATION</div>
          <table class="kv">
            <tr><td class="k">SECURITY TYPE</td><td class="v">${esc(q.kind.toUpperCase())}</td></tr>
            <tr><td class="k">SECTOR</td><td class="v">${esc(q.sector)}</td></tr>
            <tr><td class="k">EXCHANGE</td><td class="v">${esc(q.exch)}</td></tr>
            <tr><td class="k">CURRENCY</td><td class="v">${esc(q.ccy)}</td></tr>
            <tr><td class="k">MARKET CAP</td><td class="v" data-c="cap">${q.cap ? fmtMoney(q.cap) : '—'}</td></tr>
            <tr><td class="k">SHARES OUT</td><td class="v">${q.shares ? fmtVol(q.shares) : '—'}</td></tr>
            <tr><td class="k">EPS (TTM)</td><td class="v">${q.eps ? fmtPx(q.eps, 2) : '—'}</td></tr>
            <tr><td class="k">P/E (TTM)</td><td class="v">${q.pe == null ? '—' : esc(String(q.pe))}</td></tr>
            <tr><td class="k">EST. DIV YLD</td><td class="v">${q.dy != null ? Number(q.dy).toFixed(2) + '%' : '—'}</td></tr>
          </table>
        </div>
        <div>
          <div class="sec-h">PRICE DISCOVERY</div>
          <table class="kv">
            <tr><td class="k">OPEN</td><td class="v" data-c="open"></td></tr>
            <tr><td class="k">PREV CLOSE</td><td class="v" data-c="prev"></td></tr>
            <tr data-c="extrow" hidden><td class="k">EXT-HRS</td><td class="v" data-c="ext"></td></tr>
            <tr><td class="k">DAY RANGE</td><td class="v" data-c="range"></td></tr>
            <tr><td class="k">52WK RANGE</td><td class="v" data-c="yrange"></td></tr>
            <tr><td class="k">VWAP</td><td class="v" data-c="vwap"></td></tr>
            <tr><td class="k">VOLUME</td><td class="v" data-c="vol"></td></tr>
            <tr><td class="k">BID x SIZE</td><td class="v" data-c="bid"></td></tr>
            <tr><td class="k">ASK x SIZE</td><td class="v" data-c="ask"></td></tr>
            <tr><td class="k">AS OF</td><td class="v" data-c="ts"></td></tr>
          </table>
        </div>
      </div>
      <canvas data-c="spark" style="width:100%;height:72px;margin-top:10px"></canvas>
      <div class="desc-p">${esc(q.desc || '')}</div>
      <div class="qlinks">
        <button class="btn" data-cmd="GP ${esc(sec)}">GP — PRICE CHART</button>
        <button class="btn" data-cmd="QR ${esc(sec)}">QR — QUOTE RECAP</button>
        <button class="btn" data-cmd="N ${esc(sec)}">N — COMPANY NEWS</button>
        <button class="btn" data-cmd="W ADD ${esc(sec)}">+ WATCHLIST</button>
      </div>`;
    const g = c => body.querySelector(`[data-c="${c}"]`);
    const paint = (qq, first) => {
      const pxN = g('px');
      const prev = parseFloat(pxN.dataset.v || 'NaN');
      pxN.textContent = fmtPx(qq.px, qq.dec);
      pxN.dataset.v = qq.px;
      pxN.className = 'des-px ' + chgCls(qq.chg);
      g('chg').textContent = `${fmtChg(qq.chg, qq.dec)}  ${fmtPct(qq.pct)}`;
      g('chg').className = 'des-chg ' + chgCls(qq.chg);
      const src = g('src');
      src.textContent = qq.source.toUpperCase() + ' FEED';
      src.className = 'src-tag ' + (qq.source === 'live' ? 'live' : '');
      g('open').textContent = fmtPx(qq.open, qq.dec);
      g('prev').textContent = fmtPx(qq.prev_close, qq.dec);
      const ex2 = body.querySelector('[data-c="extrow"]');
      if (ex2 && qq.ext && Number.isFinite(qq.ext.last)) {
        ex2.hidden = false;
        g('ext').innerHTML = `${fmtPx(qq.ext.last, qq.dec)} <span class="dim">${esc(qq.ext.chg || '')}</span>`;
      }
      g('range').textContent = `${fmtPx(qq.low, qq.dec)} — ${fmtPx(qq.high, qq.dec)}`;
      g('yrange').textContent = (qq.ylow == null && qq.yhigh == null)
        ? '—' : `${fmtPx(qq.ylow, qq.dec)} — ${fmtPx(qq.yhigh, qq.dec)}`;
      g('vwap').textContent = fmtPx(qq.vwap, qq.dec);
      g('vol').textContent = fmtVol(qq.volume);
      g('bid').textContent = `${fmtPx(qq.bid, qq.dec)} × ${fmtVol(qq.bs)}`;
      g('ask').textContent = `${fmtPx(qq.ask, qq.dec)} × ${fmtVol(qq.as_)}`;
      g('ts').textContent = fmtTime(qq.ts);
      if (qq.cap) g('cap').textContent = fmtMoney(qq.cap);
      if (!first && !Number.isNaN(prev) && prev !== qq.px) flashEl(pxN, qq.px - prev);
    };
    paint(q, true);
    // 3M sparkline: cached + redrawn when the panel becomes visible
    // (a canvas rendered while the panel is hidden keeps its 0x0 size forever)
    let sparkData = null;
    let sparkRo = null;
    const drawSpark = () => {
      const cv = g('spark');
      if (cv && sparkData && sparkData.length > 1 && cv.clientWidth > 10) spark(cv, sparkData);
    };
    getHistory(sec, '3M').then(h => {
      sparkData = (h.bars || []).map(b => b[4]);
      drawSpark();
    }).catch(() => { });
    if (window.ResizeObserver) {
      sparkRo = new ResizeObserver(drawSpark);
      sparkRo.observe(g('spark'));
    }
    return {
      watch: [sec],
      dispose() { if (sparkRo) sparkRo.disconnect(); },
      onTick(qs) { for (const qq of qs) if (qq.symbol === sec) paint(qq, false); },
    };
  },
});

/* ================================================================== GP / GIP */
function gpRender(kind) {
  return async function (body, args, panel) {
    const err = needSec('GP', args, 'GP AAPL US Equity');
    if (err) { panel.error(err.msg, err.hint); return {}; }
    const sec = args.security;
    const st = {
      range: kind === 'GIP' ? '1D' : '1Y',
      type: kind === 'GIP' ? 'line' : 'candle',
      ma20: true, ma50: true, vol: true, boll: false, rsi: false, macd: false,
      stoch: false, atr: false, vwap: false, log: false, ichi: false, donch: false,
    };
    let q = store.get(sec) || (await getQuotes([sec]))[0];
    if (!q) { panel.error(`UNKNOWN SECURITY: ${sec}`); return {}; }
    body.innerHTML = `
      <div class="chartwrap">
        <div class="chartbar">
          ${['1D', '5D', '1M', '3M', '6M', '1Y', '2Y', '5Y'].map(r => `<span class="tb" data-r="${r}">${r}</span>`).join('')}
          <span class="sep"></span>
          <span class="tb" data-t="candle">CANDLES</span><span class="tb" data-t="line">LINE</span>
          <span class="sep"></span>
          <span class="tb" data-m="ma20">MA20</span><span class="tb" data-m="ma50">MA50</span><span class="tb" data-m="vol">VOL</span>
          <span class="tb" data-m="ichi">ICHI</span><span class="tb" data-m="donch">DONCH</span><span class="tb" data-m="boll">BOLL</span><span class="tb" data-m="rsi">RSI</span><span class="tb" data-m="macd">MACD</span>
          <span class="tb" data-m="stoch">STOCH</span><span class="tb" data-m="atr">ATR</span><span class="tb" data-m="vwap">VWAP</span>
          <span class="tb" data-m="log">LOG</span>
          <span class="sep"></span>
          <span class="tb" data-x="csv">CSV</span><span class="tb" data-x="png">PNG</span>
          <span style="margin-left:auto" class="dim" data-c="src"></span>
        </div>
        <div class="chart-c"><canvas></canvas></div>
      </div>`;
    const canvas = body.querySelector('canvas');
    const chart = makeChart(canvas);
    let bars = [];
    let dec = q.dec;
    const spanFor = r => (r === '1D' ? 'intra' : r === '5D' ? 'intra5' : r === '5Y' ? 'long' : 'day');

    let loadSeq = 0;   // guard: a slow earlier range load must never win over a later click
    async function load(r, isFallback = false, silent = false) {
      st.range = r;
      if (!isFallback) ++loadSeq;   // the 1M fallback reuses its caller's guard slot
      const mySeq = loadSeq;
      const src = body.querySelector('[data-c="src"]');
      if (src && !silent) src.textContent = `LOADING ${r} ...`;
      // transient feed hiccups (server restart, network blip) must not leave a
      // permanently dead chart — retry twice before surfacing the failure
      let h = null;
      for (const wait of [0, 400, 1200]) {
        if (wait) await new Promise(res => setTimeout(res, wait));
        try {
          h = await getHistory(sec, r);
          if (h && h.bars && h.bars.length) break;
          h = h && h.bars ? h : h;
        } catch { h = null; }
        if (mySeq !== loadSeq) return;         // a newer range click superseded us
      }
      if (mySeq !== loadSeq) return;           // stale response: drop silently
      if (!h || !h.bars || !h.bars.length) {
        if (silent) return;                    // auto-refresh: keep the last good chart
        if (r === '1D' || r === '5D') {
          if (src) src.textContent = `${r} NEEDS A REAL INTRADAY FEED — LOADING 1M REAL DAILY`;
          await load('1M', true);                // same guard slot — a user click still wins
          if (mySeq !== loadSeq) return;         // user clicked again during the fallback
          const src2 = body.querySelector('[data-c="src"]');
          if (src2) {                            // keep the reason visible next to the result
            src2.textContent = /BARS/.test(src2.textContent)
              ? `${r} NEEDS LIVE INTRADAY — ` + src2.textContent
              : `${r} UNAVAILABLE (NO REAL INTRADAY FEED) — SHOWING 1M REAL DAILY`;
          }
          return;
        }
        if (src) src.textContent = 'FEED UNREACHABLE — HIT ↻ TO RETRY';
        return;   // keep the last good chart visible instead of a blank
      }
      if (mySeq !== loadSeq) return;           // stale: a newer range is loading
      bars = h.bars || [];
      dec = q.dec;
      // keep a live 1D chart breathing: silent re-pull every 60s — a hiccup
      // must never trigger the 1M fallback or stomp the user's range
      clearInterval(st.timer);
      if (r === '1D') st.timer = setInterval(() => { if (mySeq === loadSeq) load('1D', true, true); }, 60000);
      chart.setBars(bars, {
        dec,
        span: spanFor(r),
        title: `${sec}  ${r}`,
        source: (/^(live|synth)/.test(h.source) ? 'LIVE' : 'SIM') + ' HISTORY',
      });
      body.querySelector('[data-c="src"]').textContent = `${h.bars.length} BARS · ${h.source.toUpperCase()}`;
      $$('.chartbar [data-r]', body).forEach(b => b.classList.toggle('on', b.dataset.r === r));
    }
    $$('.chartbar .tb', body).forEach(btn => {
      btn.addEventListener('click', () => {
        if (btn.dataset.r) load(btn.dataset.r);
        else if (btn.dataset.t) { st.type = btn.dataset.t; chart.set({ type: st.type }); }
        else if (btn.dataset.m) {
          const k = btn.dataset.m;
          st[k] = !st[k];
          chart.set({ [k]: st[k] });
        } else if (btn.dataset.x === 'csv') {
          const rows = [['time', 'open', 'high', 'low', 'close', 'volume'],
            ...chart.bars.map(b => [typeof b[0] === 'number'
              ? new Date(b[0] * 1000).toISOString().slice(0, 16).replace('T', ' ') : b[0],
            b[1], b[2], b[3], b[4], b[5]])];
          downloadCSV(`${sec.split(' ')[0]}_${st.range}.csv`, rows);
        } else if (btn.dataset.x === 'png') {
          downloadPNG(`${sec.split(' ')[0]}_${st.range}.png`, canvas);
        }
        syncToggles();
      });
    });
    function syncToggles() {
      $$('[data-t]', body).forEach(b => b.classList.toggle('on', b.dataset.t === st.type));
      $$('[data-m]', body).forEach(b => b.classList.toggle('on', !!st[b.dataset.m]));
    }
    syncToggles();
    await load(st.range);
    return {
      watch: [sec],
      onTick(qs) {
        const qq = qs.find(x => x.symbol === sec);
        if (!qq) return;
        q = qq;
        if (st.range === '1D' || st.range === '5D') {
          if (bars.length) {
            const b = bars[bars.length - 1];
            b[4] = qq.px;
            b[2] = Math.max(b[2], qq.px);
            b[3] = Math.min(b[3], qq.px);
            if (qq.volume) b[5] = Math.max(b[5], Math.round(qq.volume / (st.range === '1D' ? 390 : 1950)));
            chart.draw();
          }
        }
      },
      dispose() { clearInterval(st.timer); chart.dispose(); },
    };
  };
}
def('GP', { title: a => a.security ? `Price Chart — ${a.security}` : 'Price Chart', render: gpRender('GP') });
def('GIP', { title: a => a.security ? `Intraday Chart — ${a.security}` : 'Intraday Chart', render: gpRender('GIP') });

/* ================================================================== QR */
def('QR', {
  title: a => a.security ? `Quote Recap — ${a.security}` : 'Quote Recap',
  async render(body, args, panel) {
    const err = needSec('QR', args, 'QR AAPL US Equity');
    if (err) { panel.error(err.msg, err.hint); return {}; }
    const sec = args.security;
    const [q] = await getQuotes([sec]);
    if (!q) { panel.error(`UNKNOWN SECURITY: ${sec}`); return {}; }
    body.innerHTML = `
      <div class="cols">
        <div>
          <div class="sec-h">QUOTES</div>
          <table class="kv">
            <tr><td class="k">LAST</td><td class="v" data-c="px" style="font-size:16px;font-weight:800"></td></tr>
            <tr><td class="k">NET CHG</td><td class="v" data-c="ch"></td></tr>
            <tr><td class="k">%CHG</td><td class="v" data-c="pc"></td></tr>
            <tr><td class="k">BID</td><td class="v" data-c="bid"></td></tr>
            <tr><td class="k">ASK</td><td class="v" data-c="ask"></td></tr>
            <tr><td class="k">OPEN</td><td class="v" data-c="open"></td></tr>
            <tr><td class="k">HIGH</td><td class="v" data-c="high"></td></tr>
            <tr><td class="k">LOW</td><td class="v" data-c="low"></td></tr>
            <tr><td class="k">PREV CLOSE</td><td class="v" data-c="prev"></td></tr>
            <tr><td class="k">VWAP</td><td class="v" data-c="vwap"></td></tr>
            <tr><td class="k">VOLUME</td><td class="v" data-c="vol"></td></tr>
            <tr><td class="k">52WK HIGH/LOW</td><td class="v" data-c="yr"></td></tr>
          </table>
          <div class="sec-h">ORDER BOOK <span class="dim" style="float:right;font-weight:400" data-c="booksrc"></span></div>
          <div class="ladder" data-c="ladder"></div>
        </div>
        <div>
          <div class="sec-h">TRADE PRINTS <span class="dim" style="float:right;font-weight:400" data-c="tapesrc"></span></div>
          <div class="prints" data-c="prints"></div>
        </div>
      </div>`;
    const g = c => body.querySelector(`[data-c="${c}"]`);
    const isCrypto = q.kind === 'crypto';
    // real tapes/L2 are Coinbase-only. Depth and prints are only made up for a
    // simulated instrument; a really-priced one shows none rather than fakes.
    const fake = q.source === 'sim';
    g('booksrc').textContent = fake ? 'SIMULATED DEPTH' : isCrypto ? 'CONNECTING ...' : 'NO L2 BOOK — DEPTH IS CRYPTO-ONLY (COINBASE)';
    g('tapesrc').textContent = fake ? 'SIMULATED TAPE' : isCrypto ? 'CONNECTING ...' : 'NO TAPE — REAL TRADES ARE CRYPTO-ONLY (COINBASE)';
    const paint = qq => {
      const pxN = g('px');
      const prev = parseFloat(pxN.dataset.v || 'NaN');
      pxN.textContent = fmtPx(qq.px, qq.dec); pxN.dataset.v = qq.px;
      pxN.className = 'v ' + chgCls(qq.chg);
      if (!Number.isNaN(prev) && prev !== qq.px) flashEl(pxN, qq.px - prev);
      g('ch').textContent = fmtChg(qq.chg, qq.dec); g('ch').className = 'v ' + chgCls(qq.chg);
      g('pc').textContent = fmtPct(qq.pct); g('pc').className = 'v ' + chgCls(qq.chg);
      g('bid').textContent = `${fmtPx(qq.bid, qq.dec)} × ${fmtVol(qq.bs)}`;
      g('ask').textContent = `${fmtPx(qq.ask, qq.dec)} × ${fmtVol(qq.as_)}`;
      g('open').textContent = fmtPx(qq.open, qq.dec);
      g('high').textContent = fmtPx(qq.high, qq.dec);
      g('low').textContent = fmtPx(qq.low, qq.dec);
      g('prev').textContent = fmtPx(qq.prev_close, qq.dec);
      g('vwap').textContent = fmtPx(qq.vwap, qq.dec);
      g('vol').textContent = fmtVol(qq.volume);
      g('yr').textContent = `${fmtPx(qq.ylow, qq.dec)} / ${fmtPx(qq.yhigh, qq.dec)}`;
    };
    paint(q);
    const printsEl = g('prints');
    let prints = 0;
    const addPrint = (qq) => {
      if (prints++ > 120) return;
      const isFx = qq.kind === 'fx' || qq.kind === 'crypto';
      const size = isFx ? (Math.floor(Math.random() * 8) + 1) + 'M'
        : String((Math.floor(Math.random() * 50) + 1) * 100);
      const atBid = Math.random() < 0.5;
      const px = atBid ? qq.bid : qq.ask;
      const dir = px >= qq.px ? 1 : -1;
      const row = el(`<div class="pr"><span class="pt">${fmtHM(qq.ts)}:${String(Math.floor(Math.random() * 60)).padStart(2, '0')}</span>
        <span class="pp ${dir >= 0 ? 'up' : 'dn'}">${fmtPx(px, qq.dec)}</span>
        <span class="pz">${size}</span></div>`);
      printsEl.prepend(row);
      while (printsEl.children.length > 60) printsEl.lastChild.remove();
    };
    // simulated depth ladder (sizes stick per price level, no flicker)
    const ladderEl = g('ladder');
    const szCache = new Map();
    const szFor = (qq, px) => {
      const key = px.toFixed(qq.dec + 2);
      if (!szCache.has(key)) {
        szCache.set(key, (qq.kind === 'fx' || qq.kind === 'crypto')
          ? (Math.floor(Math.random() * 8) + 1) * 1000000
          : (Math.floor(Math.random() * 40) + 1) * 100);
      }
      if (szCache.size > 600) szCache.clear();
      return szCache.get(key);
    };
    const paintBook = (qq) => {
      const tickSz = Math.max(Math.pow(10, -qq.dec), qq.px * 0.00004);
      const levels = [];
      for (let i = 7; i >= 1; i--) levels.push({ side: 'a', px: qq.ask + tickSz * i });
      levels.push({ side: 'a', px: qq.ask, best: true });
      levels.push({ side: 'b', px: qq.bid, best: true });
      for (let i = 1; i <= 7; i++) levels.push({ side: 'b', px: qq.bid - tickSz * i });
      const sizes = levels.map(l => szFor(qq, l.px));
      const maxSz = Math.max(...sizes, 1);
      ladderEl.innerHTML = levels.map((l, i) => `
        <div class="lr ${l.side}${l.best ? ' best' : ''}">
          <span class="lpx ${l.side === 'b' ? 'up' : 'dn'}">${fmtPx(l.px, qq.dec)}</span>
          <div class="lbarwrap"><div class="lbar ${l.side}" style="width:${(sizes[i] / maxSz * 100).toFixed(0)}%"></div></div>
          <span class="lsz">${fmtVol(sizes[i])}</span>
        </div>`).join('');
    };
    if (fake) paintBook(q);
    // ---- real tape / real book (crypto streams from Coinbase Exchange) ----
    let tapeLive = false, bookLive = false;
    const tapeSrc = g('tapesrc'), bookSrc = g('booksrc');
    const fmtT = iso => (iso || '').slice(11, 19);
    const renderRealTape = (trades) => {
      if (!tapeLive) { tapeLive = true; printsEl.innerHTML = ''; if (tapeSrc) tapeSrc.textContent = 'LIVE TAPE — REAL TRADES'; }
      printsEl.innerHTML = trades.map(t => {
        const side = t.side === 'sell' ? 'dn' : 'up';
        return `<div class="pr"><span class="pt">${fmtT(t.ts)}</span>
          <span class="pp ${side}">${fmtPx(t.px, Math.max(2, Math.min(8, Math.round(-Math.log10(Math.abs(t.px)) + 2) + 2)))}</span>
          <span class="pz">${fmtVol(t.size)}</span></div>`;
      }).join('');
    };
    const renderRealBook = (book) => {
      if (!bookLive) { bookLive = true; if (bookSrc) bookSrc.textContent = 'LIVE BOOK — COINBASE L2'; }
      const levels = [];
      for (let i = book.asks.length - 1; i >= 0; i--) levels.push({ side: 'a', px: book.asks[i][0], sz: book.asks[i][1], best: i === 0 });
      for (let i = 0; i < book.bids.length; i++) levels.push({ side: 'b', px: book.bids[i][0], sz: book.bids[i][1], best: i === 0 });
      const maxSz = Math.max(...levels.map(l => l.sz), 1e-12);
      const dec = Math.max(2, Math.min(8, Math.round(-Math.log10(Math.abs(levels[0]?.px || 1)) + 2) + 2));
      ladderEl.innerHTML = levels.map(l => `
        <div class="lr ${l.side}${l.best ? ' best' : ''}">
          <span class="lpx ${l.side === 'b' ? 'up' : 'dn'}">${fmtPx(l.px, dec)}</span>
          <div class="lbarwrap"><div class="lbar ${l.side}" style="width:${(l.sz / maxSz * 100).toFixed(0)}%"></div></div>
          <span class="lsz">${fmtVol(l.sz)}</span>
        </div>`).join('');
    };
    let tapeTimer = null, bookTimer = null;
    if (isCrypto) {
      const pollTape = async () => {
        try {
          const r = await getTrades(sec);
          if (r.trades && r.trades.length && printsEl.isConnected) renderRealTape(r.trades);
        } catch { /* keep the last tape */ }
      };
      const pollBook = async () => {
        try {
          const r = await getBook(sec);
          if (r.book && r.book.bids && ladderEl.isConnected) renderRealBook(r.book);
        } catch { /* keep the last ladder */ }
      };
      pollTape(); pollBook();
      tapeTimer = setInterval(pollTape, 5000);
      bookTimer = setInterval(pollBook, 4000);
    }
    return {
      watch: [sec],
      dispose() { clearInterval(tapeTimer); clearInterval(bookTimer); },
      onTick(qs) {
        for (const qq of qs) {
          if (qq.symbol !== sec) continue;
          paint(qq);
          if (fake && !bookLive) paintBook(qq);
          if (fake && !tapeLive) {
            const n = Math.floor(Math.random() * 3);
            for (let i = 0; i < n; i++) addPrint(qq);
          }
        }
      },
    };
  },
});

/* ================================================================== TOP / N */
function newsList(body, opts = {}) {
  let items = [];
  let wireNote = null;        // server notice, e.g. simulated wire disabled
  let filter = 'ALL';
  const list = el(`<div></div>`);
  const chips = el(`<div class="chips"></div>`);
  const CATS = opts.cats || ['ALL', 'MKT', 'EQ', 'FX', 'CMDTY', 'RATES', 'CRYPTO', 'MACRO'];
  let mode = 'list';
  let article = null;

  function chipRow() {
    chips.innerHTML = '';
    for (const c of CATS) {
      const ch = el(`<span class="chip ${c === filter ? 'on' : ''}">${c}</span>`);
      ch.addEventListener('click', () => { filter = c; paintList(); chipRow(); });
      chips.appendChild(ch);
    }
  }
  function match(it) {
    if (opts.sym) return (it.symbols || []).includes(opts.sym);
    return filter === 'ALL' || it.category === filter;
  }
  function row(it) {
    const r = el(`<div class="news-it">
      <span class="nt">${fmtHM(it.ts)}</span><span class="ns">${esc(it.source)}</span>
      <span class="nh">${esc(it.headline)}</span><span class="nc">${esc(it.category)}</span></div>`);
    r.addEventListener('click', () => show(it));
    return r;
  }
  function paintList() {
    list.innerHTML = '';
    const shown = items.filter(match);
    if (!shown.length) {
      list.appendChild(el(`<div class="dim" style="padding:16px">${wireNote
        ? esc(wireNote)
        : 'NO STORIES' + (opts.sym ? ' FOR ' + esc(opts.sym) : '') + ' — NEW ITEMS APPEAR LIVE'}</div>`));
    }
    for (const it of shown.slice(0, 100)) list.appendChild(row(it));
  }
  function show(it) {
    mode = 'article';
    article = it;
    list.innerHTML = '';
    const href = safeHref(it.link);
    const a = el(`<div class="article">
      <div class="back"><button class="btn">◄ BACK TO HEADLINES</button></div>
      <div class="a-h">${esc(it.headline)}</div>
      <div class="a-m">${fmtDT(it.ts)} · <b>${esc(it.source)}</b> · ${esc(it.category)}${(it.symbols || []).length ? ' · RELATED: ' + it.symbols.map(s => symLink(s)).join(', ') : ''}</div>
      ${String(it.body || '').split('\n\n').map(p => `<p>${esc(p)}</p>`).join('')}
      ${href ? `<p><a class="cy" href="${href}" target="_blank" rel="noopener noreferrer">OPEN FULL STORY ↗</a></p>` : ''}
    </div>`);
    a.querySelector('.back button').addEventListener('click', () => { mode = 'list'; paintList(); chipRow(); });
    list.appendChild(a);
  }
  function add(it) {
    items.unshift(it);
    if (items.length > 300) items.pop();
    if (mode === 'article') return;
    if (!match(it)) return;
    const r = row(it);
    r.classList.add('fl-new');
    list.prepend(r);
    while (list.children.length > 100) list.lastChild.remove();
  }
  return { root: null, async init(host) {
    host = host || body;
    const resp = await getNews(opts.sym);
    items = resp.items || [];
    wireNote = resp.note || null;
    chipRow(); paintList();
    const wrap = el('<div></div>');
    wrap.appendChild(chips); wrap.appendChild(list);
    host.innerHTML = ''; host.appendChild(wrap);
  }, onNews(it) { add(it); } };
}

def('TOP', {
  title: () => "Today's Top News",
  async render(body) {
    const strip = el(`<div class="sec-h">TOP NEWS WIRE
      <span class="dim" style="float:right;font-weight:400" data-c="ref">AUTO-REFRESH 60S</span></div>`);
    const host = el('<div></div>');       // the wire wipes its host on init — isolate it
    body.innerHTML = '';                  // drop the LOADING line
    body.appendChild(strip);
    body.appendChild(host);
    const nl = newsList(host, {});
    await nl.init();
    const timer = setInterval(async () => {
      try {
        await nl.init();
        const r = strip.querySelector('[data-c="ref"]');
        if (r) r.textContent = `AUTO-REFRESH 60S · LAST ${new Date().toLocaleTimeString('en-US', { hour12: false })}`;
        flashEl(body.querySelector('.chips') || body, 1);
      } catch { /* keep showing the last wire */ }
    }, 60000);
    return { onNews: nl.onNews, dispose() { clearInterval(timer); } };
  },
});

def('N', {
  title: a => a.security ? `News — ${a.security}` : 'Company News',
  async render(body, args, panel) {
    if (!args.security) {
      panel.error('N: ENTER A SECURITY', 'e.g. N AAPL US Equity · N NVDA US Equity · N TSLA US Equity');
      return {};
    }
    const sec = args.security;
    const [q] = await getQuotes([sec]);
    const head = q ? `<div class="des-top" style="margin-bottom:2px">
        <span class="des-sym">${esc(q.symbol)}</span>
        <span class="dim">${esc(q.name)}</span>
        <span class="des-px" style="font-size:16px" data-c="px"></span>
        <span class="des-chg" data-c="chg"></span></div>` : '';
    body.innerHTML = head + `<div data-c="list"></div>`;
    const holder = body.querySelector('[data-c="list"]');
    const nl = newsList(holder, { sym: sec, cats: ['ALL'] });
    await nl.init();
    const paint = qq => {
      const pxN = body.querySelector('[data-c="px"]');
      if (!pxN) return;
      pxN.textContent = fmtPx(qq.px, qq.dec);
      pxN.className = 'des-px ' + chgCls(qq.chg);
      body.querySelector('[data-c="chg"]').textContent = `${fmtChg(qq.chg, qq.dec)} ${fmtPct(qq.pct)}`;
      body.querySelector('[data-c="chg"]').className = 'des-chg ' + chgCls(qq.chg);
    };
    if (q) paint(q);
    return {
      watch: [sec],
      onTick(qs) { for (const qq of qs) if (qq.symbol === sec) paint(qq); },
      onNews: nl.onNews,
    };
  },
});

/* ================================================================== MOST */
def('MOST', {
  title: () => 'Most Active Equities',
  async render(body, args, panel) {
    const j = await getMost();
    const quotes = j.quotes || [];
    if (!quotes.length) { panel.error('NO DATA'); return {}; }
    const t = el(`<table class="t">
      <thead><tr><th>#</th><th>TICKER</th><th>NAME</th><th class="num">LAST</th><th class="num">CHG</th><th class="num">%CHG</th><th class="num">VOLUME</th><th class="num">MKT CAP</th></tr></thead>
      <tbody></tbody></table>`);
    const tbody = t.querySelector('tbody');
    const rows = [];
    quotes.forEach((q, i) => {
      const tr = el(`<tr data-sym="${esc(q.symbol)}">
        <td class="dim">${i + 1}</td>
        <td class="tk">${esc(q.symbol.split(' ')[0])}</td>
        <td class="nm">${esc(q.name)}</td>
        <td class="num" data-c="px"></td><td class="num" data-c="ch"></td>
        <td class="num" data-c="pc"></td><td class="num" data-c="vol"></td>
        <td class="num dim" data-c="cap"></td></tr>`);
      tbody.appendChild(tr);
      rows.push({ sym: q.symbol, tr });
      paintInto(tr, q, true);
    });
    body.innerHTML = `<div class="sec-h">MOST ACTIVE BY VOLUME — US EQUITIES <span class="dim" style="float:right;font-weight:400">CLICK ROW FOR DES · <span class="cy" data-c="csv">CSV</span></span></div>`;
    body.appendChild(t);
    body.addEventListener('click', e => {
      if (e.target.dataset.c === 'csv') downloadCSV('most.csv', tableRows(t));
    });
    function paintInto(tr, q, first) {
      const px = tr.querySelector('[data-c="px"]');
      const prev = parseFloat(px.dataset.v || 'NaN');
      px.textContent = fmtPx(q.px, q.dec); px.dataset.v = q.px;
      tr.querySelector('[data-c="ch"]').textContent = fmtChg(q.chg, 2);
      tr.querySelector('[data-c="ch"]').className = 'num ' + chgCls(q.chg);
      tr.querySelector('[data-c="pc"]').textContent = fmtPct(q.pct);
      tr.querySelector('[data-c="pc"]').className = 'num ' + chgCls(q.chg);
      tr.querySelector('[data-c="vol"]').textContent = fmtVol(q.volume);
      tr.querySelector('[data-c="cap"]').textContent = q.cap ? fmtMoney(q.cap) : '—';
      if (!first && !Number.isNaN(prev) && prev !== q.px) flashEl(px, q.px - prev);
    }
    return {
      watch: quotes.map(q => q.symbol),
      onTick(qs) {
        for (const q of qs) {
          const r = rows.find(x => x.sym === q.symbol);
          if (r) paintInto(r.tr, q, false);
        }
      },
    };
  },
});

/* ================================================================== FXC */
const FX_MAJORS = ['EUR', 'GBP', 'JPY', 'CHF', 'AUD', 'CAD', 'NZD', 'CNH'];
const FX_PAIR = {
  EUR: 'EURUSD Curncy', GBP: 'GBPUSD Curncy', JPY: 'USDJPY Curncy', CHF: 'USDCHF Curncy',
  AUD: 'AUDUSD Curncy', CAD: 'USDCAD Curncy', NZD: 'NZDUSD Curncy', CNH: 'USDCNH Curncy',
};
def('FXC', {
  title: () => 'FX Cross Rate Matrix',
  async render(body, args, panel) {
    const pairs = Object.values(FX_PAIR);
    await getQuotes(pairs);
    const bySym = {};
    for (const p of pairs) bySym[p] = store.get(p);
    const usd = {};
    usd.USD = 1;
    for (const c of FX_MAJORS) {
      const q = bySym[FX_PAIR[c]];
      if (!q) continue;
      usd[c] = FX_PAIR[c].startsWith(c + 'USD') ? q.px : 1 / q.px;
    }
    const dec = c => (c === 'JPY' ? 2 : 4);
    const cross = (r, c) => (usd[r] && usd[c]) ? usd[r] / usd[c] : null;
    const rows = ['USD', ...FX_MAJORS];
    const t = el(`<table class="t"><thead><tr><th></th>${rows.map(c => `<th class="num">${c}</th>`).join('')}</tr></thead><tbody></tbody></table>`);
    const tbody = t.querySelector('tbody');
    const cells = {};
    for (const r of rows) {
      const tr = el(`<tr><td class="tk">${r}</td></tr>`);
      for (const c of rows) {
        if (r === c) { tr.appendChild(el('<td class="num dim">—</td>')); continue; }
        const td = el(`<td class="num cy" data-sym="${r}${c} Curncy"></td>`);
        tr.appendChild(td);
        cells[`${r}|${c}`] = td;
      }
      tbody.appendChild(tr);
    }
    body.innerHTML = `<div class="sec-h">FX CROSS RATES — UNITS OF COLUMN CURRENCY PER 1 ROW CURRENCY <span class="dim" style="float:right;font-weight:400">CLICK A CELL FOR GP · <span class="cy" data-c="csv">CSV</span></span></div>`;
    body.appendChild(t);
    body.addEventListener('click', e => {
      if (e.target.dataset.c === 'csv') downloadCSV('fxc.csv', tableRows(t));
    });
    const paint = () => {
      for (const r of rows) for (const c of rows) {
        if (r === c) continue;
        const td = cells[`${r}|${c}`];
        const v = cross(r, c);
        if (v == null) { td.textContent = '—'; continue; }
        td.textContent = v.toLocaleString('en-US', { minimumFractionDigits: dec(c), maximumFractionDigits: dec(c) });
      }
    };
    paint();
    return {
      watch: pairs,
      onTick(qs) {
        let dirty = false;
        for (const q of qs) {
          if (!pairs.includes(q.symbol)) continue;
          bySym[q.symbol] = q;
          const c = Object.keys(FX_PAIR).find(k => FX_PAIR[k] === q.symbol);
          if (c) usd[c] = q.symbol.startsWith(c + 'USD') ? q.px : 1 / q.px;
          dirty = true;
        }
        if (dirty) paint();
      },
    };
  },
});

/* ================================================================== W (watchlist) */
const WKEY = 'blm_watch';
const W_DEFAULT = ['AAPL US Equity', 'MSFT US Equity', 'NVDA US Equity', 'AMZN US Equity',
  'TSLA US Equity', 'META US Equity', 'GOOGL US Equity', 'SPX Index', 'EURUSD Curncy',
  'GC1 Comdty', 'XBTUSD Curncy'];
const wloadLocal = () => { try { return JSON.parse(localStorage.getItem(WKEY)) || W_DEFAULT; } catch { return W_DEFAULT; } };
// sanitize: strings only, unique, non-empty — hand-edited storage must not break the screen
const wSanitize = l => [...new Set((Array.isArray(l) ? l : []).filter(s => typeof s === 'string' && s.trim()))];
const wload = async () => {
  let server = null;
  try { server = await getPref('watchlist'); } catch { /* server down */ }
  const s = wSanitize(server);
  if (s.length) return s;
  const l = wSanitize(wloadLocal());
  return l.length ? l : wSanitize(W_DEFAULT);
};
const wsave = l => {
  try { localStorage.setItem(WKEY, JSON.stringify(l)); } catch { /* noop */ }
  setPref('watchlist', l).catch(() => { });
};

def('W', {
  title: () => 'Watchlist',
  async render(body, args, panel) {
    let list = await wload();
    const A = (args && Array.isArray(args.args)) ? args.args : (Array.isArray(args) ? args : []);
    let argErr = '';
    if (A.length && (A[0] === 'ADD' || A[0] === 'REMOVE')) {
      const q = A.slice(1).join(' ');
      if (q) {
        const m = await resolve(q);
        if (!m.length) argErr = `UNKNOWN SECURITY: ${q}`;
        else if (A[0] === 'REMOVE') {
          list = list.filter(s => s !== m[0].symbol);
          wsave(list);
        } else {
          const sym = m[0].symbol;
          // resolve's SEC-master matches are ephemeral (not on the feed yet) —
          // only securities that actually quote may join the list
          const chk = await getQuotes([sym]);
          if (!chk.length) argErr = `NO QUOTE FOR: ${sym} — NOT ON THE FEED YET`;
          else if (!list.includes(sym)) {
            list.push(sym);
            wsave(list);
          }
        }
      }
    }
    body.innerHTML = `
      <div class="sec-h">MY WATCHLIST <span class="dim" style="float:right;font-weight:400">ROW → DES · LOCALSTORAGE · <span class="cy" data-c="csv">CSV</span></span></div>
      <div class="formrow">
        <input data-c="in" placeholder="ADD TICKER — e.g. NFLX US Equity" style="flex:1">
        <button class="btn" data-c="add">ADD</button>
        <button class="btn" data-c="save">SAVE VIEW</button>
      </div>
      <div class="w-err" data-c="err" hidden></div>
      <table class="t"><thead><tr><th>TICKER</th><th>NAME</th><th class="num">LAST</th><th class="num">CHG</th><th class="num">%CHG</th><th class="num">VOL</th><th>TREND</th><th></th><th></th></tr></thead><tbody></tbody></table>`;
    const errBox = body.querySelector('[data-c="err"]');
    const wErr = msg => { errBox.hidden = !msg; errBox.textContent = msg || ''; };
    const tbody = body.querySelector('tbody');
    const rows = {};
    const quote = async s => (store.get(s) || (await getQuotes([s]))[0]);
    async function paintAll() {
      tbody.innerHTML = '';
      for (const k of Object.keys(rows)) delete rows[k];
      const qs = await getQuotes(list);
      for (const q of qs) addRow(q, true);
      paintSparks();
    }
    function paintSparks() {
      // live-tape trend per row: fills in as the SSE stream prints
      $$('.wspark', tbody).forEach(cv => {
        const tr = cv.closest('tr');
        const sym = Object.keys(rows).find(k => rows[k] === tr);
        const h = sym ? pxBuffer(sym) : [];
        if (h.length > 2) {
          const up = h[h.length - 1] >= h[0];
          spark(cv, h, up ? cssVar('--up') : cssVar('--dn'));
        }
      });
    }
    function addRow(q, first) {
      const tr = el(`<tr data-sym="${esc(q.symbol)}">
        <td class="tk">${esc(q.symbol.split(' ')[0])}</td>
        <td class="nm">${esc(q.name)}</td>
        <td class="num" data-c="px"></td><td class="num" data-c="ch"></td>
        <td class="num" data-c="pc"></td><td class="num" data-c="vol"></td>
        <td><canvas class="wspark" style="width:76px;height:20px"></canvas></td>
        <td class="num cy" data-cmd="GP ${esc(q.symbol)}" style="font-size:10px">GP</td>
        <td class="num x" data-x="1" title="remove">×</td></tr>`);
      tbody.appendChild(tr);
      rows[q.symbol] = tr;
      paintInto(tr, q, first);
    }
    function paintInto(tr, q, first) {
      const px = tr.querySelector('[data-c="px"]');
      const prev = parseFloat(px.dataset.v || 'NaN');
      px.textContent = fmtPx(q.px, q.dec); px.dataset.v = q.px;
      tr.querySelector('[data-c="ch"]').textContent = fmtChg(q.chg, q.dec);
      tr.querySelector('[data-c="ch"]').className = 'num ' + chgCls(q.chg);
      tr.querySelector('[data-c="pc"]').textContent = fmtPct(q.pct);
      tr.querySelector('[data-c="pc"]').className = 'num ' + chgCls(q.chg);
      tr.querySelector('[data-c="vol"]').textContent = fmtVol(q.volume);
      if (!first && !Number.isNaN(prev) && prev !== q.px) flashEl(px, q.px - prev);
    }
    tbody.addEventListener('click', e => {
      const tr = e.target.closest('tr');
      if (e.target.dataset.x && tr) {
        const sym = Object.keys(rows).find(k => rows[k] === tr);
        if (sym) {
          // reconcile against storage first: +W from ALPHA/QULL may have changed
          // the list since this panel rendered — saving the stale copy would
          // silently drop those symbols
          wload().then(cur => {
            const i = cur.indexOf(sym);
            if (i >= 0) cur.splice(i, 1);
            list.length = 0;
            list.push(...cur);                 // keep handle.watch in sync
            wsave(cur);
            tr.remove();
            delete rows[sym];
            refreshWatch();                    // stop streaming the removed symbol
          });
        }
        e.stopPropagation();
      }
    });
    const inp = body.querySelector('[data-c="in"]');
    const doAdd = async () => {
      const v = inp.value.trim();
      if (!v) return;
      const m = await resolve(v);
      if (!m.length) { wErr(`UNKNOWN SECURITY: ${v}`); return; }
      const sym = m[0].symbol;
      const q = await quote(sym);              // quote first: an add must render a row
      if (!q) { wErr(`NO QUOTE FOR: ${sym} — NOT ON THE FEED YET`); return; }
      wErr('');
      const cur = await wload();               // fresh: external +W may have run
      if (!cur.includes(sym)) {
        cur.push(sym);
        wsave(cur);
        addRow(q, true);
        refreshWatch();                        // the new symbol joins the live stream
      }
      list.length = 0;
      list.push(...cur);
      inp.value = '';
    };
    body.querySelector('[data-c="add"]').addEventListener('click', doAdd);
    inp.addEventListener('keydown', e => { if (e.key === 'Enter') doAdd(); e.stopPropagation(); });
    body.querySelector('[data-c="save"]').addEventListener('click', () => wsave(list));
    body.addEventListener('click', e => {
      if (e.target.dataset.c === 'csv') downloadCSV('watchlist.csv', tableRows(body.querySelector('table')));
    });
    await paintAll();
    if (argErr) wErr(argErr);   // after the table: must not be clobbered by the render above
    let sparkN = 0;
    return {
      watch: list,
      onTick(qs) {
        for (const q of qs) { const tr = rows[q.symbol]; if (tr) paintInto(tr, q, false); }
        if (++sparkN % 10 === 0) paintSparks();   // trend column catches up every ~10s
      },
    };
  },
});

/* ================================================================== ALPHA (model desk) */
// Full-market factor ranking, computed server-side (rust/src/alpha.rs): every
// NASDAQ-listed name (or all US exchanges), 1Y bars cached on disk, scored with
// the published factors — 12-1 momentum (Jegadeesh & Titman 1993), trend stack,
// low-vol anomaly (inverted percentiles), volume accumulation, value (per-
// component ranks), 52-week position (George & Hwang 2004). Each factor only
// counts when the name has the full window its METHOD box claims; missing data
// blends as a neutral 50. The screen polls scan progress, syncs rows in place
// (no rebuild flicker), sorts/filters client-side, and draws an in-sample
// momentum-quintile strip. Educational research tool, not investment advice.
const ALPHA_W = { mom: 0.30, trd: 0.20, low: 0.10, vlq: 0.10, val: 0.20, hi: 0.10 };
const ALPHA_LIMITS = [25, 50, 100, 300];

def('ALPHA', {
  title: () => 'Model Desk — Full-Market Factor Ranking',
  async render(body, args, panel) {
    body.innerHTML = `
      <div class="sec-h">MODEL DESK <span class="dim" style="float:right;font-weight:400"><span class="cy alpha-mkt" data-c="mkt" data-mkt="nasdaq">NASDAQ</span> · <span class="cy alpha-mkt" data-c="mkt" data-mkt="all">ALL US</span> · <span class="cy" data-c="bt">BACKTEST</span> · <span class="cy" data-c="method">METHOD</span> · <span class="cy" data-c="rescan">RESCAN</span> · <span class="cy" data-c="csv">CSV</span></span></div>
      <div class="alpha-status" data-c="status">LOADING SCAN STATE ...</div>
      <div class="alpha-filters">
        <span class="lbl">SHOW</span>
        <span class="cy f-kind on" data-c="fkind" data-v="ALL">ALL</span><span class="dim">·</span><span class="cy f-kind" data-c="fkind" data-v="EQ">EQ</span><span class="dim">·</span><span class="cy f-kind" data-c="fkind" data-v="ETF">ETF</span>
        <span class="dim" style="padding:0 6px">·</span><span class="lbl">LIQ $/DAY</span>
        <span class="cy f-liq on" data-c="fliq" data-v="0">ANY</span><span class="dim">·</span><span class="cy f-liq" data-c="fliq" data-v="1000000">1M+</span><span class="dim">·</span><span class="cy f-liq" data-c="fliq" data-v="10000000">10M+</span><span class="dim">·</span><span class="cy f-liq" data-c="fliq" data-v="100000000">100M+</span>
        <input data-c="fq" spellcheck="false" autocomplete="off" placeholder="FILTER" maxlength="24">
      </div>
      <div class="alpha-method" data-c="mbox" hidden>
        <div class="sec-h">THE ALGORITHM — PUBLISHED FACTORS, FIXED WEIGHTS</div>
        <table class="kv">
          <tr><td class="k">MOMENTUM 30%</td><td class="v">12-1 return: 12 months skipping the most recent month — the most robust momentum window (Jegadeesh &amp; Titman 1993); skipping month -1 avoids short-term reversal (Jegadeesh 1990). Needs a full year of bars — younger names sit at a neutral 50</td></tr>
          <tr><td class="k">TREND 20%</td><td class="v">Confirmation stack: price &gt; MA50, price &gt; MA200, MA50 &gt; MA200, price &gt; 1M ago — each counted, scaled 0-100</td></tr>
          <tr><td class="k">LOW VOL 10%</td><td class="v">Inverse of 6M annualized daily σ, ranked so LOW σ scores HIGH — the low-volatility anomaly; needs 6 months of bars</td></tr>
          <tr><td class="k">VOL QUALITY 10%</td><td class="v">Share of the last 63 days' volume traded on up-days — accumulation vs distribution</td></tr>
          <tr><td class="k">VALUE 20%</td><td class="v">Inverse P/E (0-200 band) and dividend yield, each percentile-ranked among the names that carry that datum; a missing component blends as a neutral 50. Fundamentals exist only for names on the live feed — everyone else shows “—”. Size is deliberately not part of value</td></tr>
          <tr><td class="k">52W HIGH 10%</td><td class="v">Position in the 52-week range — proximity to the high predicts continuation (George &amp; Hwang 2004). Needs a full year of bars</td></tr>
        </table>
        <div class="alpha-note">Each factor is percentile-ranked across the scanned names (LOW VOL inverted, VALUE per-component) and blended into a 0-100 composite; a factor is computed only when the name has the full window its definition claims, otherwise it scores a neutral 50. COVERAGE: every name on Nasdaq's official screener — about 4,000 NASDAQ-listed, ~7,000 with ALL US. Bars come from Nasdaq's chart API and are cached on disk for 12h, so the first scan takes minutes (watch the progress line; rankings update as it goes) and later scans are quick. The finished ranking survives a server restart; ▲▼ marks rank movement vs the previous completed scan. The quintile strip sorts names by momentum as of a month ago and shows each bucket's average return since — in-sample and look-ahead by construction: a consistency check on the data, not a backtest. Liquidity is shown per row (hover σ%) instead of gating entry — check it before acting on a thin name. Bonds are not part of the model. Deterministic: same data, same ranking. EDUCATIONAL RESEARCH TOOL — NOT INVESTMENT ADVICE. Prices can and do go down; past factor premiums do not guarantee future returns.</div>
      </div>
      <div data-c="out"></div>`;
    const statusEl = body.querySelector('[data-c="status"]');
    const out = body.querySelector('[data-c="out"]');
    let market = 'nasdaq';
    let pollRun = 0;
    let lastSt = null;
    let lastSig = '';
    let shellKey = '';
    let tbody = null;
    const view = { k: 'score', dir: -1, kind: 'ALL', liq: 0, q: '', limit: 25 };
    const watchSyms = [];
    const trs = {};        // row symbol -> tr (view model)
    const feedTrs = {};    // live-feed symbol -> tr (quote ticks)

    const toast = html => window.dispatchEvent(new CustomEvent('blm-toast', { detail: html }));
    const markChips = () => {
      $$('.alpha-mkt', body).forEach(c => c.classList.toggle('on', c.dataset.mkt === market));
      $$('.f-kind', body).forEach(c => c.classList.toggle('on', c.dataset.v === view.kind));
      $$('.f-liq', body).forEach(c => c.classList.toggle('on', +c.dataset.v === view.liq));
    };

    function statusLine(st) {
      const mk = (st.market || market).toUpperCase();
      if (st.running) {
        return `SCANNING ${mk} — ${st.done}/${st.total} · FAILED ${st.failed} · ${st.results.length} RANKED SO FAR · TABLE UPDATES LIVE`;
      }
      const head = st.results.length
        ? `RANKED ${st.results.length} ${mk}` : `${mk} SCAN IDLE — HIT RESCAN`;
      const t = st.finished ? new Date(st.finished * 1000).toLocaleTimeString('en-US', { hour12: false }) : '';
      const asof = st.asof ? ` · AS OF ${String(st.asof).slice(0, 18)}` : '';
      const err = st.error ? ` · ${st.error}` : '';
      const W = st.weights || ALPHA_W;
      const w = `WEIGHTS MOM ${Math.round(W.mom * 100)} / TRD ${Math.round(W.trd * 100)} / LOWV ${Math.round(W.low * 100)} / VLQ ${Math.round(W.vlq * 100)} / VAL ${Math.round(W.val * 100)} / 52W ${Math.round(W.hi * 100)}`;
      const au = st.auto && st.auto.enabled
        ? ` · NIGHTLY AUTO-REFRESH${st.auto.next ? ' ' + new Date(st.auto.next * 1000).toLocaleDateString('en-US', { month: 'short', day: 'numeric' }) + ' ' + new Date(st.auto.next * 1000).toLocaleTimeString('en-US', { hour12: false, hour: '2-digit', minute: '2-digit' }) : ''}` : '';
      return `${head}${asof}${err}${t ? ' · ' + t : ''} · ${w}${au}`;
    }

    // ------------------------------------------------------------------ quintile strip
    function drawQuintile(st) {
      let wrap = out.querySelector('[data-c="quint"]');
      const qu = st.quintiles;
      if (!qu || !Array.isArray(qu.q) || qu.q.every(v => v == null)) {
        if (wrap) wrap.remove();
        return;
      }
      if (!wrap) {
        wrap = el(`<div data-c="quint">
          <div class="sec-h">MOMENTUM QUINTILES × RETURN OVER THE SKIPPED MONTH <span class="dim" style="float:right;font-weight:400">IN-SAMPLE · LOOK-AHEAD BY CONSTRUCTION — CONSISTENCY CHECK, NOT A BACKTEST · N=<span data-c="qn">0</span></span></div>
          <canvas class="alpha-quint" height="86"></canvas></div>`);
        out.insertBefore(wrap, out.firstChild);
      }
      wrap.querySelector('[data-c="qn"]').textContent = qu.n;
      const cv = wrap.querySelector('canvas');
      const dpr = window.devicePixelRatio || 1;
      const W = cv.clientWidth || out.clientWidth || 800, H = 86;
      cv.width = W * dpr; cv.height = H * dpr;
      const g = cv.getContext('2d');
      g.scale(dpr, dpr);
      g.clearRect(0, 0, W, H);
      const vals = qu.q.map(v => v == null ? 0 : v);
      const mx = Math.max(...vals.map(v => Math.abs(v)), 0.5);
      const zero = H / 2 + 6, bw = Math.min(110, (W - 80) / 5), gap = 16;
      const x0 = (W - (bw * 5 + gap * 4)) / 2;
      const up = cssVar('--up', '#3fb68b'), dn = cssVar('--dn', '#e05555'), dim = cssVar('--dim', '#8a919c');
      g.strokeStyle = '#2a2c31';
      g.beginPath(); g.moveTo(0, zero + .5); g.lineTo(W, zero + .5); g.stroke();
      g.font = '9px ' + cssVar('--mono', 'monospace');
      g.textAlign = 'center'; g.textBaseline = 'alphabetic';
      vals.forEach((v, i) => {
        const h = Math.abs(v) / mx * (H / 2 - 22);
        const x = x0 + i * (bw + gap);
        g.fillStyle = v >= 0 ? up : dn;
        g.fillRect(x, v >= 0 ? zero - h : zero, bw, Math.max(h, 1));
        g.fillStyle = v >= 0 ? up : dn;
        g.fillText(`${v > 0 ? '+' : ''}${v.toFixed(1)}%`, x + bw / 2, v >= 0 ? zero - h - 5 : zero + h + 11);
        g.fillStyle = dim;
        g.fillText(i === 0 ? 'Q1 LOW MOM' : i === 4 ? 'Q5 HIGH MOM' : `Q${i + 1}`, x + bw / 2, H - 2);
      });
    }

    // ------------------------------------------------------------------ backtest
    let showBT = false;
    function drawBacktest(st) {
      const bt = st.backtest;
      let wrap = out.querySelector('[data-c="btsec"]');
      if (!showBT && !(bt && bt.running)) {
        if (wrap) wrap.remove();
        return;
      }
      if (!wrap) {
        wrap = el(`<div data-c="btsec">
          <div class="sec-h">MODEL BACKTEST — WALK-FORWARD · MONTHLY TOP-10 EQUAL-WEIGHT <span class="dim" style="float:right;font-weight:400">PRICE/VOLUME FACTORS ONLY · TODAY'S LISTINGS = SURVIVORSHIP BIAS · <span class="cy" data-c="btrun">${bt && bt.curve ? 'RE-RUN' : 'RUN'}</span></span></div>
          <canvas data-c="btc" height="120"></canvas>
          <div class="alpha-status" data-c="bts"></div>
        </div>`);
        out.insertBefore(wrap, out.firstChild);
      }
      const statsEl = wrap.querySelector('[data-c="bts"]');
      if (bt && bt.running) { statsEl.textContent = 'COMPUTING WALK-FORWARD OVER THE CACHED 2Y BARS ...'; return; }
      if (!bt || bt.error || !Array.isArray(bt.curve) || bt.curve.length < 2) {
        statsEl.textContent = (bt && bt.error ? bt.error : 'NO BACKTEST YET — HIT RUN').toUpperCase();
        return;
      }
      const cv = wrap.querySelector('[data-c="btc"]');
      const dpr = window.devicePixelRatio || 1;
      const W = cv.clientWidth || out.clientWidth || 800, H = 120;
      cv.width = W * dpr; cv.height = H * dpr;
      const g = cv.getContext('2d');
      g.scale(dpr, dpr);
      g.clearRect(0, 0, W, H);
      const pts = bt.curve;
      const vals = pts.flatMap(p => [p.m, p.b]);
      const lo = Math.min(...vals, 95), hi = Math.max(...vals, 105);
      const X = i => 40 + i / (pts.length - 1) * (W - 90);
      const Y = v => 8 + (hi - v) / (hi - lo || 1) * (H - 32);
      const line = (key, col) => {
        g.strokeStyle = col; g.lineWidth = 1.4; g.beginPath();
        pts.forEach((p, i) => i ? g.lineTo(X(i), Y(p[key])) : g.moveTo(X(i), Y(p[key])));
        g.stroke();
      };
      line('b', cssVar('--dim', '#8a919c'));
      line('m', cssVar('--amber', '#ff9f1a'));
      g.font = '9px ' + cssVar('--mono', 'monospace');
      g.textAlign = 'left'; g.textBaseline = 'alphabetic';
      g.fillStyle = cssVar('--amber', '#ff9f1a');
      g.fillText('MODEL', 40, Y(pts[0].m) - 4);
      g.fillStyle = cssVar('--dim', '#8a919c');
      g.fillText('EW UNIV', 40, Y(pts[0].b) - 4);
      g.textAlign = 'right';
      g.fillStyle = cssVar('--amber', '#ff9f1a');
      g.fillText(`MODEL ${pts[pts.length - 1].m.toFixed(0)}`, W - 6, Y(pts[pts.length - 1].m) + 3);
      g.fillStyle = cssVar('--dim', '#8a919c');
      g.fillText(`EW UNIV ${pts[pts.length - 1].b.toFixed(0)}`, W - 6, Y(pts[pts.length - 1].b) + 3);
      g.fillText(pts[0].t, 40, H - 6);
      g.fillText(pts[pts.length - 1].t, W - 6, H - 6);
      const s = bt.stats || {};
      statsEl.textContent = `${bt.n} MONTHLY REBALANCES · ${bt.coverage} NAMES (${bt.avgElig}/MO) · MODEL ${s.totalM ?? '—'}% TOTAL · ${s.model?.ann ?? '—'}%/YR · SHARPE ${s.model?.sharpe ?? '—'} · MAXDD ${s.model?.maxdd ?? '—'}% · HIT ${s.hit ?? '—'}% · EW UNIVERSE ${s.totalB ?? '—'}% TOTAL · HONESTY: SURVIVORSHIP + IN-CACHE UNIVERSE, PRICE FACTORS ONLY`;
    }

    // ------------------------------------------------------------------ table
    const COLS = [
      ['#'], ['TICKER', 'sym'], ['NAME', 'name'], ['SECT'],
      ['SCORE', 'score'], ['MOM', 'mom'], ['TRD', 'trd'], ['LOWV', 'low'],
      ['VLQ', 'vlq'], ['VAL', 'val'], ['52W', 'hi'], ['σ%', 'annVol'],
      ['LAST', 'px'], ['CHG', 'pct'], ['7D', 'd7'], [''], [''],
    ];

    function buildTable(st) {
      const n = (st.results || []).length;
      out.querySelectorAll('[data-c="lim"], table.t, .alpha-note').forEach(x => x.remove());
      const shown = rowsFor(st).length;
      const filtered = shown !== n ? ` · ${shown} MATCH FILTERS` : '';
      const next = ALPHA_LIMITS[(ALPHA_LIMITS.indexOf(view.limit) + 1) % ALPHA_LIMITS.length];
      const lim = el(`<div class="sec-h" data-c="lim">TOP ${Math.min(view.limit, shown)} OF ${n} PUBLISHED${filtered} — CLICK HEADERS TO SORT · CLICK ROW FOR DES <span class="dim" style="float:right;font-weight:400">SCORE / 100 · <span class="cy" data-c="more">SHOW ${next === 300 ? 'ALL' : 'TOP ' + next}</span></span></div>`);
      const ths = COLS.map(([label, key]) =>
        `<th${key ? ` data-k="${key}"` : ''}${key === view.k ? ` class="sorted${view.dir > 0 ? ' asc' : ''}"` : ''}>${label}</th>`).join('');
      const tbl = el(`<table class="t"><thead><tr>${ths}</tr></thead><tbody></tbody></table>`);
      const note = el(`<div class="alpha-note">RANKED BY THE MODEL — NOT A RECOMMENDATION. Factor premiums are long-run statistics; any single name can underperform. [F?] = not on the live feed yet — click the row to adopt it, then +W. Hover any factor cell for the raw reading behind its percentile. ▲▼ next to the ticker = rank change vs the previous completed scan; the 7D column = vs ~1 week ago (NEW = joined since). CSV exports all ${n} published rows. Read METHOD before trusting anything on this screen.</div>`);
      out.appendChild(lim);
      out.appendChild(tbl);
      out.appendChild(note);
      tbody = tbl.querySelector('tbody');
    }

    function rowsFor(st) {
      let rows = (st.results || []).slice();
      if (view.kind !== 'ALL') rows = rows.filter(r => r.kind === view.kind);
      if (view.liq) rows = rows.filter(r => (r.advUsd || 0) >= view.liq);
      if (view.q) rows = rows.filter(r => r.sym.includes(view.q) || (r.name || '').toUpperCase().includes(view.q));
      rows.sort((a, b) => {
        if (view.k === 'sym') return view.dir * a.sym.localeCompare(b.sym);
        if (view.k === 'name') return view.dir * (a.name || '').localeCompare(b.name || '');
        const miss = v => v == null || Number.isNaN(v);
        const va = a[view.k], vb = b[view.k];
        if (miss(va) && miss(vb)) return 0;
        if (miss(va)) return 1;                       // unrankable always last
        if (miss(vb)) return -1;
        return view.dir * (va - vb);
      });
      return rows.slice(0, view.limit);
    }

    function makeTr(r) {
      const click = r.disp || r.sym;
      const addCell = r.onfeed
        ? `<td class="num cy" data-w="${esc(r.disp)}" title="add to watchlist" style="font-size:10px">+W</td>`
        : `<td class="num dim" title="not on the live feed yet — click the row to adopt it, then +W" style="font-size:10px">·</td>`;
      const tr = el(`<tr data-sym="${esc(click)}">
        <td class="num dim" data-c="rk"></td>
        <td class="tk" data-c="tk"></td>
        <td class="nm" data-c="nm"></td>
        <td class="dim" data-c="sect" style="font-size:9.5px"></td>
        <td><div class="scorewrap"><div class="scorebar"><i data-c="sb"></i></div><span class="num" data-c="sc"></span></div></td>
        <td class="num" data-f="mom"></td><td class="num" data-f="trd"></td><td class="num" data-f="low"></td>
        <td class="num" data-f="vlq"></td><td class="num" data-f="val"></td><td class="num" data-f="hi"></td>
        <td class="num dim" data-c="vol"></td>
        <td class="num" data-c="px"></td><td class="num" data-c="ch"></td>
        <td class="num" data-c="d7"></td>
        ${addCell}
        <td class="num cy" data-cmd="GP ${esc(click)}" style="font-size:10px">GP</td></tr>`);
      tr.dispRef = r.disp || null;
      return tr;
    }

    const pctl = v => v == null ? '—' : Math.round(v);

    function fillTr(tr, r, first) {
      const q = s => tr.querySelector(s);
      q('[data-c="rk"]').textContent = r._rank;
      q('[data-c="tk"]').innerHTML = `${esc(r.sym)}${r.onfeed ? '' : ' <span class="dim">[F?]</span>'}` +
        (r.dRank != null ? ` <span class="dr ${r.dRank > 0 ? 'up' : 'dn'}" title="rank change vs the previous completed scan">${r.dRank > 0 ? '▲' : '▼'}${Math.abs(r.dRank)}</span>` : '');
      q('[data-c="nm"]').textContent = r.name || r.sym;
      const sec = q('[data-c="sect"]');
      sec.textContent = r.sect ? r.sect.slice(0, 12) : '—';
      sec.title = r.sect || '';
      q('[data-c="sb"]').style.width = r.score + '%';
      q('[data-c="sc"]').textContent = r.score;
      const fcell = (key, txt, title) => {
        const c = q(`[data-f="${key}"]`);
        c.textContent = txt;
        c.className = 'num' + (txt === '—' ? ' dim' : '');
        c.title = title;
      };
      fcell('mom', pctl(r.mom), r.momRaw == null
        ? '12-1 momentum: n/a — under a year of bars, blends as a neutral 50'
        : `12-1 momentum: ${r.momRaw > 0 ? '+' : ''}${r.momRaw.toFixed(0)}% → percentile ${pctl(r.mom)}`);
      fcell('trd', pctl(r.trd), r.trdRaw == null ? '' :
        `trend stack: ${Math.round(r.trdRaw / 25)} of 4 confirmations → percentile ${pctl(r.trd)}`);
      fcell('low', pctl(r.low), r.annVol == null
        ? '6M σ: n/a — under 6 months of bars, blends as a neutral 50'
        : `6M annualized σ ${Number(r.annVol).toFixed(1)}% — LOW σ ⇒ HIGH percentile`);
      fcell('vlq', pctl(r.vlq), r.vlqRaw == null ? '' :
        `${Math.round(r.vlqRaw)}% of 63-day volume on up-days → percentile ${pctl(r.vlq)}`);
      fcell('val', pctl(r.val), (r.pe == null && r.dy == null)
        ? 'no fundamentals off the live feed — VALUE blends as a neutral 50'
        : `P/E ${r.pe == null ? '—' : Math.round(r.pe)} · yield ${r.dy == null ? '—' : r.dy + '%'} → percentile ${pctl(r.val)}`);
      fcell('hi', pctl(r.hi), r.hiRaw == null
        ? '52-week position: n/a — under a year of bars, blends as a neutral 50'
        : `${Math.round(r.hiRaw)}% of the 52-week range → percentile ${pctl(r.hi)}`);
      const vc = q('[data-c="vol"]');
      vc.textContent = r.annVol == null ? '—' : Number(r.annVol).toFixed(0);
      vc.title = `avg $ volume/day: ${r.advUsd != null ? fmtVol(r.advUsd) : '—'} — liquidity, NOT a model factor`;
      const d7c = q('[data-c="d7"]');
      if (r.d7new) {
        d7c.innerHTML = `<span class="cy" title="was not in the published list ~1 week ago">NEW</span>`;
      } else if (r.d7 != null) {
        d7c.innerHTML = `<span class="${r.d7 > 0 ? 'up' : 'dn'}" title="rank change vs ~1 week ago">${r.d7 > 0 ? '▲' : '▼'}${Math.abs(r.d7)}</span>`;
      } else {
        d7c.textContent = '—';
      }
      paintInto(tr, r, first);
    }

    function paintInto(tr, r, first) {
      const px = tr.querySelector('[data-c="px"]');
      if (!px) return;
      const prev = parseFloat(px.dataset.v || 'NaN');
      px.textContent = fmtPx(r.px, r.dec ?? 2); px.dataset.v = r.px;
      const ch = tr.querySelector('[data-c="ch"]');
      ch.textContent = fmtPct(r.pct); ch.className = 'num ' + chgCls(r.chg);
      if (!first && !Number.isNaN(prev) && prev !== r.px) flashEl(px, r.px - prev);
    }

    function syncRows(rows) {
      const keep = new Set();
      for (const r of rows) {
        keep.add(r.sym);
        let tr = trs[r.sym];
        const fresh = !tr;
        if (fresh) {
          tr = makeTr(r);
          trs[r.sym] = tr;
          if (r.disp) feedTrs[r.disp] = tr;
        }
        fillTr(tr, r, fresh);
        tbody.appendChild(tr);                        // in order; moves, not recreates
      }
      for (const sym of Object.keys(trs)) {
        if (!keep.has(sym)) {
          const tr = trs[sym];
          if (tr.dispRef && feedTrs[tr.dispRef] === tr) delete feedTrs[tr.dispRef];
          tr.remove();
          delete trs[sym];
        }
      }
      watchSyms.length = 0;
      for (const r of rows) if (r.onfeed && watchSyms.length < 40) watchSyms.push(r.disp);
      refreshWatch();
    }

    function renderAll(st, first) {
      (st.results || []).forEach((r, i) => { r._rank = i + 1; });
      drawQuintile(st);
      drawBacktest(st);
      const n = (st.results || []).length;
      if (!n) {
        out.querySelectorAll('[data-c="lim"], table.t, .alpha-note, [data-c="quint"]').forEach(x => x.remove());
        for (const sym of Object.keys(trs)) { trs[sym].remove(); delete trs[sym]; }
        for (const k of Object.keys(feedTrs)) delete feedTrs[k];
        watchSyms.length = 0;
        tbody = null;
        shellKey = '';
        return;
      }
      const shown = rowsFor(st).length;
      const key = `${n}|${shown}|${view.limit}|${view.k}|${view.dir}|${st.quintiles ? 'q' : ''}`;
      if (key !== shellKey) { buildTable(st); shellKey = key; }
      syncRows(rowsFor(st));
    }

    function applyView() {
      markChips();
      if (lastSt) renderAll(lastSt, false);
    }

    async function poll() {
      const my = ++pollRun;
      while (my === pollRun && body.isConnected) {
        let st;
        try { st = await getAlpha(); } catch { statusEl.textContent = 'SCAN ENDPOINT UNREACHABLE'; return; }
        lastSt = st;
        statusEl.textContent = statusLine(st);
        const bt = st.backtest || {};
        const sig = `${st.running}|${st.finished}|${(st.results || []).length}|${st.error || ''}|${bt.running ? 'B' : ''}|${bt.finished || ''}`;
        if (st.running || bt.running || sig !== lastSig) { renderAll(st, false); lastSig = sig; }
        if (!st.running && !bt.running) return;
        await new Promise(r => setTimeout(r, 2500));
      }
    }
    async function rescan() {
      markChips();
      let st = null;
      try { st = await startAlpha(market); } catch { statusEl.textContent = 'SCAN START FAILED'; return; }
      lastSt = st;
      statusEl.textContent = statusLine(st);
      renderAll(st, false);
      poll();
    }

    body.addEventListener('click', e => {
      const th = e.target.closest('th[data-k]');
      if (th) {
        const k = th.dataset.k;
        if (view.k === k) view.dir = -view.dir;
        else { view.k = k; view.dir = (k === 'sym' || k === 'name') ? 1 : -1; }
        shellKey = '';                                // force the sort marker to redraw
        applyView();
        return;
      }
      const w = e.target.dataset.w;
      if (w) {                                           // +W: add to watchlist, stay here
        e.stopPropagation();                             // (row click would run DES)
        wAddSym(w).then(l => {
          toast(`<span class="amber">◆ WATCHLIST</span> <b>${esc(w.split(' ')[0])}</b> ADDED (${l.length} SYMBOLS)`);
        });
        return;
      }
      const c = e.target.dataset.c;
      if (c === 'method') {
        const mb = body.querySelector('[data-c="mbox"]');
        mb.hidden = !mb.hidden;
      } else if (c === 'bt') {
        showBT = !showBT;
        if (showBT && !(lastSt && lastSt.backtest && lastSt.backtest.curve)) {
          runBacktest().then(() => poll()).catch(() => { });
        }
        if (lastSt) renderAll(lastSt, false);
      } else if (c === 'btrun') {
        runBacktest().then(() => poll()).catch(() => { });
      } else if (c === 'mkt') {
        const m = e.target.dataset.mkt;
        if (m === market) return;
        if (lastSt && lastSt.running && (lastSt.market || market) !== m) {
          toast(`<span class="amber">◆ ALPHA</span> SCAN IN PROGRESS FOR ${(lastSt.market || market).toUpperCase()} — MARKET LOCKED UNTIL IT FINISHES`);
          return;
        }
        market = m;
        rescan();
      } else if (c === 'rescan') {
        rescan();
      } else if (c === 'more') {
        view.limit = ALPHA_LIMITS[(ALPHA_LIMITS.indexOf(view.limit) + 1) % ALPHA_LIMITS.length];
        shellKey = '';
        applyView();
      } else if (c === 'fkind') {
        view.kind = e.target.dataset.v;
        applyView();
      } else if (c === 'fliq') {
        view.liq = +e.target.dataset.v;
        applyView();
      } else if (c === 'csv' && lastSt && (lastSt.results || []).length) {
        const rows = [['RANK', 'TICKER', 'NAME', 'SECTOR', 'KIND', 'ONFEED', 'SCORE',
          'MOM_PCTL', 'TRD_PCTL', 'LOWV_PCTL', 'VLQ_PCTL', 'VAL_PCTL', '52W_PCTL',
          'MOM_12-1_PCT', 'TRD_STACK_PCT', 'VLQ_UPVOL_PCT', '52W_POS_PCT',
          'ANN_VOL_PCT', 'PE', 'DIV_YIELD_PCT', 'LAST', 'DAY_CHG_PCT', 'AVG_USD_VOL', 'RANK_CHG', 'RANK_CHG_7D']];
        for (const r of lastSt.results) {
          rows.push([r._rank, r.sym, r.name, r.sect, r.kind, r.onfeed ? 'Y' : 'N', r.score,
            r.mom, r.trd, r.low, r.vlq, r.val, r.hi,
            r.momRaw, r.trdRaw, r.vlqRaw, r.hiRaw, r.annVol, r.pe, r.dy,
            r.px, r.pct, r.advUsd, r.dRank ?? '', r.d7new ? 'NEW' : (r.d7 ?? '')]);
        }
        downloadCSV(`alpha_${market}.csv`, rows);
      }
    });
    body.querySelector('[data-c="fq"]').addEventListener('input', e => {
      view.q = e.target.value.trim().toUpperCase();
      applyView();
    });

    // boot: show whatever the server has (a finished scan survives restarts);
    // auto-start a NASDAQ scan only when the server has nothing at all
    markChips();
    let st = null;
    try { st = await getAlpha(); } catch { /* older server / down */ }
    if (st && !st.running && (st.results || []).length && st.market) {
      market = st.market;                               // show the server's ranking, chips follow
    } else if (st && !st.running && !(st.results || []).length) {
      try { st = await startAlpha(market); } catch { /* fall through */ }
    }
    if (!st) {
      statusEl.textContent = 'SCAN SERVICE UNREACHABLE — restart the server to enable full-market ALPHA';
      return {};
    }
    lastSt = st;
    markChips();
    statusEl.textContent = statusLine(st);
    renderAll(st, true);
    if (st.running) poll();
    return {
      source: market.toUpperCase(),
      watch: watchSyms,
      onTick(qs) {
        for (const q of qs) {
          const tr = feedTrs[q.symbol];
          if (tr) paintInto(tr, q, false);
        }
      },
    };
  },
});

// add a symbol to the persisted watchlist without leaving the current screen
async function wAddSym(sym) {
  const l = await wload();
  if (!l.includes(sym)) {
    l.push(sym);
    wsave(l);
    refreshWatch();
  }
  return l;
}

/* ================================================================== JOBS (labor dashboard) */
// US jobs market off the official FRED series — same keyless fredgraph.csv
// fetcher as the macro panel. Payrolls/claims/JOLTS/wages plus the Sahm rule
// computed from the published unemployment series. Data is as fresh as the
// government publishes: every card carries its real observation date.
const JOBS_GOOD_UP = { PAYEMS: 1, EMRATIO: 1, CIVPART: 1, CES0500000003: 1 };
const JOBS_GOOD_DN = { ICSA: 1, CCSA: 1, UNRATE: 1 };

def('JOBS', {
  title: () => 'Jobs Market — US Labor Dashboard',
  async render(body, args, panel) {
    body.innerHTML = `
      <div class="sec-h">JOBS MARKET — US LABOR <span class="dim" style="float:right;font-weight:400">FRED · OFFICIAL SERIES · <span class="cy" data-c="re">REFRESH</span> · <span class="cy" data-c="csv">CSV</span></span></div>
      <div data-c="sahm"></div>
      <div class="jobs-grid" data-c="grid"></div>
      <div class="alpha-note" data-c="note"></div>`;
    const grid = body.querySelector('[data-c="grid"]');

    const num = (v, unit) => v == null ? '—'
      : unit === '$/hr' ? v.toFixed(2)
      : unit === '%' ? v.toFixed(1)
      : Math.round(v).toLocaleString('en-US');
    const chgTxt = (v, unit) => v == null ? '—'
      : unit === '$/hr' ? v.toFixed(2)
      : unit === '%' ? v.toFixed(1)
      : Math.round(v).toLocaleString('en-US');
    const cls = (r) => {
      if (r.chg == null) return '';
      if (JOBS_GOOD_UP[r.id]) return chgCls(r.chg);
      if (JOBS_GOOD_DN[r.id]) return chgCls(-r.chg);
      return '';                                   // JOLTS: no value judgement
    };

    function draw(d) {
      const sv = d.sahm && d.sahm.value;
      body.querySelector('[data-c="sahm"]').innerHTML = sv == null ? '' :
        `<div class="sahm ${d.sahm.signal ? 'dn' : 'up'}">SAHM RULE ${esc(Number(sv).toFixed(2))}pp — ${d.sahm.signal ? 'RECESSION SIGNAL (LINE +0.50)' : 'NO RECESSION SIGNAL (LINE +0.50)'}<span class="dim"> · 3M AVG UNEMPLOYMENT MINUS TRAILING-12M LOW · COMPUTED FROM PUBLISHED UNRATE</span></div>`;
      grid.innerHTML = (d.rows || []).map(r => `
        <div class="job-card">
          <div class="jn">${esc(r.name)}${r.stale ? ' <span class="stale-badge" title="FRED re-fetch failed — showing the last good reading">STALE</span>' : ''}</div>
          <div class="jv">${num(r.last, r.unit)} <span class="ju">${esc(r.unit || '')}</span></div>
          <div class="jc ${cls(r)}">${r.chg != null ? (r.chg > 0 ? '+' : '') + chgTxt(r.chg, r.unit) : '—'} <span class="dim">${r.unit === '%' ? 'pp' : esc(r.unit || '')} MoM</span>${r.avg3m != null ? ` · 3M AVG ${Number(r.avg3m) > 0 ? '+' : ''}${esc(String(r.avg3m))}` : ''}</div>
          ${r.wma4 != null ? `<div class="jx">4-WK AVG ${num(r.wma4, r.unit)}</div>` : ''}
          ${r.yoy != null ? `<div class="jx up">YoY +${esc(String(r.yoy))}%</div>` : ''}
          <canvas class="jspark" data-id="${CSS.escape(r.id)}" style="width:100%;height:34px"></canvas>
          <div class="jx">OBS ${esc(r.obs_date || '—')}</div>
        </div>`).join('');
      body.querySelector('[data-c="note"]').textContent = d.note || '';
      const ft = d.fetched ? new Date(d.fetched * 1000).toLocaleTimeString('en-US', { hour12: false }) : null;
      body.querySelector('[data-c="note"]').textContent =
        (ft ? `FETCHED ${ft} · AUTO-CACHE 10 MIN · REFRESH RE-PULLS FRED LIVE · ` : '')
        + (d.degraded ? '⚠ SOME SERIES FAILED TO REFRESH — MARKED STALE WITH LAST GOOD VALUES · ' : '')
        + (d.note || '');
      for (const r of d.rows || []) {
        const cv = grid.querySelector(`.jspark[data-id="${CSS.escape(r.id)}"]`);
        if (cv && r.history && r.history.length > 2) {
          spark(cv, r.history.map(x => x[1]), cssVar('--amber', '#ff9f1a'));
        }
      }
    }

    async function load(fresh = false) {
      grid.innerHTML = `<div class="loading">${fresh ? 'FETCHING FRESH FROM FRED ...' : 'LOADING JOBS DATA ...'}</div>`;
      try {
        draw(await getJobs(fresh));
      } catch {
        grid.innerHTML = '';
        panel.error('JOBS DATA UNREACHABLE', 'The FRED feed may be down — try REFRESH');
      }
    }
    body.addEventListener('click', e => {
      if (e.target.dataset.c === 're') load(true);
      else if (e.target.dataset.c === 'csv') {
        const rows = [['SERIES', 'NAME', 'LAST', 'UNIT', 'CHG_MOM', 'OBS_DATE']];
        $$('.job-card', grid).forEach(card => {
          const txt = s => card.querySelector(s)?.textContent.trim();
          rows.push([
            card.querySelector('.jspark')?.dataset.id,
            txt('.jn'), txt('.jv')?.split(' ')[0], txt('.ju'),
            txt('.jc')?.split(' ')[0],
            txt('.jx:last-of-type')?.replace('OBS ', ''),
          ]);
        });
        downloadCSV('jobs_market.csv', rows);
      }
    });
    await load();
    return {};
  },
});

/* ================================================================== QULL (Qullamaggie scanner) */
// Classifies every scanned name against Kristjan Kullamägi's publicly shared
// swing setups — server-side in rust/src/alpha.rs, sharing the ALPHA
// scan engine and bar cache. Educational approximation of public criteria,
// not affiliated with him and not investment advice.
const QULL_SETUPS = ['BREAKOUT', 'FLAT TOP', 'BURST', 'PULLBACK', 'HTF'];

def('QULL', {
  title: () => 'Qullamaggie Scanner — Momentum Setups',
  async render(body, args, panel) {
    body.innerHTML = `
      <div class="sec-h">QULLAMAGGIE SCANNER <span class="dim" style="float:right;font-weight:400"><span class="cy" data-c="qbt">BACKTEST</span> · <span class="cy" data-c="method">METHOD</span> · <span class="cy" data-c="rescan">RESCAN</span> · <span class="cy" data-c="csv">CSV</span></span></div>
      <div class="alpha-status" data-c="status">LOADING SCAN STATE ...</div>
      <div class="alpha-filters">
        <span class="lbl">SETUP</span>
        <span class="cy qf on" data-c="qf" data-v="ALL">ALL</span>
        <span class="dim">·</span><span class="cy qf" data-c="qf" data-v="PARA" title="every scanned name ranked by parabolic-likelihood score">★ PARA</span>
        ${QULL_SETUPS.map(s => `<span class="dim">·</span><span class="cy qf" data-c="qf" data-v="${s}">${s}</span>`).join('')}
        <span class="dim" style="padding:0 6px">·</span><span class="lbl">TT ONLY</span>
        <span class="cy qf" data-c="qf" data-v="TT">ON</span>
        <input data-c="fq" spellcheck="false" autocomplete="off" placeholder="FILTER" maxlength="24">
      </div>
      <div class="alpha-method" data-c="mbox" hidden>
        <div class="sec-h">THE SETUPS — QULLAMAGGIE'S PUBLIC SWING CRITERIA (APPROXIMATED)</div>
        <table class="kv">
          <tr><td class="k">BASE GATES</td><td class="v">Price ≥ $5 and ≥ $20M/day average dollar volume — he sizes for ~$100M/day, so check the $ADV column before committing size. Anything thinner never reaches the list</td></tr>
          <tr><td class="k">TREND TEMPLATE</td><td class="v">Gate for the continuation setups: price &gt; SMA50, SMA50 &gt; SMA200, SMA200 rising, ≥30% above the 52-week low, within 25% of the 52-week high (Minervini-style template — the same base filter he credits)</td></tr>
          <tr><td class="k">BURST</td><td class="v">Up ≥20% in ~10 sessions while riding a rising SMA20 — his momentum-burst bread and butter, usually 3-5 day swings</td></tr>
          <tr><td class="k">BREAKOUT</td><td class="v">Within 3% of the 100-day high, 5-day range ≤7% (tight), volume ≥1.3× the 50-day average — expansion confirming the pivot</td></tr>
          <tr><td class="k">FLAT TOP</td><td class="v">The same tight pivot at highs without the volume yet — the watchlist state before the breakout</td></tr>
          <tr><td class="k">PULLBACK</td><td class="v">Up ≥25% over 2 months, first pullback into a rising SMA20, still above SMA50 — buyable weakness in strength</td></tr>
          <tr><td class="k">HTF</td><td class="v">High tight flag: doubled in ~2 months and still holding within 25% of the high — his signature home-run setup</td></tr>
        </table>
        <div class="alpha-note">Setups are approximated from criteria he shares publicly (qullamaggie.com and his streams); they are not his proprietary scans and this screen is not affiliated with him. A tag means the chart-shape matches the definition — entries, stops and risk (he sizes position inversely to stop width, via ATR) remain your job. Same scan engine and bar cache as ALPHA; the list updates live while a scan runs and survives server restarts. ★PARA ranks every scanned name by a parabolic-likelihood blend (setup tag 30%, 5-day acceleration 20%, tightness 15%, volume expansion 15%, 52W position 10%, ATR 10%); BACKTEST runs the event study over every historical day each setup matched. EDUCATIONAL RESEARCH TOOL — NOT INVESTMENT ADVICE.</div>
      </div>
      <div data-c="out"></div>`;
    const statusEl = body.querySelector('[data-c="status"]');
    const out = body.querySelector('[data-c="out"]');
    const toast = html => window.dispatchEvent(new CustomEvent('blm-toast', { detail: html }));
    let filter = 'ALL';
    let query = '';
    let pollRun = 0;
    let lastSt = null;
    let lastSig = '';
    let showQBT = false;
    const watchSyms = [];
    const trs = {};

    const markFilter = () => $$('.qf', body).forEach(c =>
      c.classList.toggle('on', c.dataset.v === filter));
    const match = r =>
      (filter === 'ALL' || (filter === 'TT' ? r.tt : r.setups.includes(filter)))
      && (!query || r.sym.includes(query) || r.name.toUpperCase().includes(query));

    // ---------------------------------------------------------------- backtest
    function drawQbt(st) {
      const bt = st.qbt;
      let wrap = out.querySelector('[data-c="qbtsec"]');
      if (!showQBT && !(bt && bt.running)) {
        if (wrap) wrap.remove();
        return;
      }
      if (!wrap) {
        wrap = el(`<div data-c="qbtsec">
          <div class="sec-h">SETUP EVENT STUDY — EVERY HISTORICAL MATCH, WHAT HAPPENED NEXT <span class="dim" style="float:right;font-weight:400">FORWARD 5/10/21 SESSIONS VS SAME-DAY EW UNIVERSE · <span class="cy" data-c="qbtrun">${bt && bt.setups ? 'RE-RUN' : 'RUN'}</span></span></div>
          <div data-c="qbtt"></div>
          <div class="alpha-status" data-c="qbts"></div>
        </div>`);
        out.insertBefore(wrap, out.firstChild);
      }
      const statsEl = wrap.querySelector('[data-c="qbts"]');
      if (bt && bt.running) { statsEl.textContent = 'WALKING EVERY HISTORICAL DAY OF EVERY CACHED NAME ...'; return; }
      if (!bt || bt.error || !bt.setups || !Object.keys(bt.setups).length) {
        statsEl.textContent = (bt && bt.error ? bt.error : 'NO EVENT STUDY YET — HIT RUN').toUpperCase();
        wrap.querySelector('[data-c="qbtt"]').innerHTML = '';
        return;
      }
      const order = ['BREAKOUT', 'FLAT TOP', 'BURST', 'PULLBACK', 'HTF', 'ANY'];
      const rows = order.filter(s => bt.setups[s]).map(s => ({ s, x: bt.setups[s] }));
      wrap.querySelector('[data-c="qbtt"]').innerHTML = `
        <table class="t"><thead><tr>
          <th>SETUP</th><th class="num">SIGNALS</th><th class="num">WIN 10D</th>
          <th class="num">AVG 5D</th><th class="num">AVG 10D</th><th class="num">UNIV 10D</th><th class="num">EDGE 10D</th>
          <th class="num">AVG 21D</th><th class="num">MED 21D</th><th class="num">≥25% IN 21D</th><th class="num">UNIV ≥25%</th>
        </tr></thead><tbody>
        ${rows.map(({ s, x }) => `<tr>
          <td class="tk">${s}</td><td class="num">${x.n}</td>
          <td class="num ${x.win10 > 50 ? 'up' : 'dn'}">${x.win10}%</td>
          <td class="num ${x.avg5 > 0 ? 'up' : 'dn'}">${x.avg5}%</td>
          <td class="num ${x.avg10 > 0 ? 'up' : 'dn'}">${x.avg10}%</td>
          <td class="num dim">${x.base10}%</td>
          <td class="num ${x.edge10 > 0 ? 'up' : 'dn'}">${x.edge10 > 0 ? '+' : ''}${x.edge10}%</td>
          <td class="num ${x.avg21 > 0 ? 'up' : 'dn'}">${x.avg21}%</td>
          <td class="num dim">${x.med21}%</td>
          <td class="num">${x.para21}%</td>
          <td class="num dim">${x.basePara21 ?? '—'}%</td>
        </tr>`).join('')}</tbody></table>`;
      statsEl.textContent = `${bt.coverage} NAMES · ${bt.days} SESSIONS (${bt.span?.[0]} → ${bt.span?.[1]}) · EDGES ARE IN-SAMPLE, SURVIVORSHIP-BIASED, AND NOT A PROMISE`;
    }

    function statusLine(st) {
      const mk = (st.market || 'NASDAQ').toUpperCase();
      if (st.running) {
        return `SCANNING ${mk} — ${st.done}/${st.total} · FAILED ${st.failed} · ${(st.results || []).length} SETUP MATCHES SO FAR · TABLE UPDATES LIVE`;
      }
      const head = (st.results || []).length
        ? `${st.results.length} SETUP MATCHES · ${mk}` : `NO MATCHES YET — HIT RESCAN`;
      const t = st.finished ? new Date(st.finished * 1000).toLocaleTimeString('en-US', { hour12: false }) : '';
      const err = st.error ? ` · ${st.error}` : '';
      return `${head}${err}${t ? ' · ' + t : ''}`;
    }

    function renderTable(st) {
      const paraMode = filter === 'PARA';
      const source = paraMode ? (st.para || []) : (st.results || []).filter(match);
      const rows = source.filter(r =>
        !query || r.sym.includes(query) || (r.name || '').toUpperCase().includes(query));
      for (const k of Object.keys(trs)) delete trs[k];
      if (!rows.length) { out.innerHTML = `<div class="alpha-note">NO NAMES MATCH THE CURRENT FILTER.</div>`; return; }
      out.innerHTML = `
        <div class="sec-h">${paraMode ? '★ PARABOLIC SCORE — TOP NAMES BY EXPLOSION LIKELIHOOD' : `${rows.length} MATCHES · SHOWING ${Math.min(30, rows.length)}`} <span class="dim" style="float:right;font-weight:400">${paraMode ? 'SCORE / 100 · SORTED BY SCORE · CLICK ROW FOR DES' : 'SORTED: MOST SETUPS → STRONGEST 3M · CLICK ROW FOR DES'}</span></div>
        <table class="t"><thead><tr>
          <th>#</th><th>TICKER</th><th>NAME</th>${paraMode ? '<th>SCORE</th>' : ''}<th>SETUPS</th>
          <th class="num">LAST</th><th class="num">CHG</th><th class="num">1M%</th><th class="num">3M%</th>
          <th class="num">ATR%</th><th class="num">$ADV</th><th class="num">OFF-HI%</th><th class="num">VOL×</th>
          <th></th><th></th>
        </tr></thead><tbody></tbody></table>`;
      const tbody = out.querySelector('tbody');
      watchSyms.length = 0;
      rows.slice(0, paraMode ? 30 : 30).forEach((r, i) => {
        const click = r.disp || r.sym;
        const addCell = r.onfeed
          ? `<td class="num cy" data-w="${esc(r.disp)}" title="add to watchlist" style="font-size:10px">+W</td>`
          : `<td class="num dim" title="not on the live feed yet — click the row to adopt it, then +W" style="font-size:10px">·</td>`;
        const scoreCell = paraMode
          ? `<td><div class="scorewrap"><div class="scorebar"><i style="width:${Math.max(0, Math.min(100, Number(r.pscore) || 0))}%"></i></div><span class="num">${r.pscore == null ? '—' : esc(String(r.pscore))}</span></div></td>` : '';
        const tr = el(`<tr data-sym="${esc(click)}">
          <td class="num dim">${i + 1}</td>
          <td class="tk">${esc(r.sym)}</td>
          <td class="nm">${esc(r.name)}</td>
          ${scoreCell}
          <td class="qsetups">${(r.setups || []).map(s => `<b>${esc(s)}</b>`).join(' · ') || '<span class="dim">—</span>'}${(r.setups || []).length || !r.tt ? '' : ` <span class="dim" title="failed template: ${esc((r.ttMiss || []).join('; '))}">TT✗</span>`}</td>
          <td class="num" data-c="px"></td><td class="num" data-c="ch"></td>
          <td class="num">${r.g1m == null ? '—' : esc(String(r.g1m))}</td><td class="num">${r.g3m == null ? '—' : esc(String(r.g3m))}</td>
          <td class="num dim" title="14-day ATR as % of price — he sizes positions inversely to stop width">${r.atrPct == null ? '—' : esc(String(r.atrPct))}</td>
          <td class="num dim" title="average dollar volume per day">$${fmtVol(r.advUsd)}</td>
          <td class="num dim">${r.offHi == null ? '—' : esc(String(r.offHi))}</td>
          <td class="num dim" title="today's volume vs the 50-day average — ≥1.3× confirms a breakout">${r.volX ?? '—'}</td>
          ${addCell}
          <td class="num cy" data-cmd="GP ${esc(click)}" style="font-size:10px">GP</td></tr>`);
        tbody.appendChild(tr);
        trs[click] = tr;
        paintInto(tr, r, true);
        if (r.onfeed) watchSyms.push(r.disp);
      });
      refreshWatch();
    }

    function paintInto(tr, r, first) {
      const px = tr.querySelector('[data-c="px"]');
      if (!px) return;
      const prev = parseFloat(px.dataset.v || 'NaN');
      px.textContent = fmtPx(r.px, r.dec ?? 2); px.dataset.v = r.px;
      const ch = tr.querySelector('[data-c="ch"]');
      ch.textContent = fmtPct(r.pct); ch.className = 'num ' + chgCls(r.chg);
      if (!first && !Number.isNaN(prev) && prev !== r.px) flashEl(px, r.px - prev);
    }

    async function poll() {
      const my = ++pollRun;
      while (my === pollRun && body.isConnected) {
        let st;
        try { st = await getQull(); } catch { statusEl.textContent = 'SCAN ENDPOINT UNREACHABLE'; return; }
        lastSt = st;
        statusEl.textContent = statusLine(st);
        const bt = st.qbt || {};
        const sig = `${st.running}|${st.finished}|${(st.results || []).length}|${st.error || ''}|${bt.running ? 'B' : ''}|${bt.finished || ''}`;
        if (st.running || bt.running || sig !== lastSig) { renderTable(st); drawQbt(st); lastSig = sig; }
        if (!st.running && !bt.running) return;
        await new Promise(r => setTimeout(r, 2500));
      }
    }
    async function rescan() {
      const mkt = (lastSt && lastSt.market) || 'nasdaq';
      let st = null;
      try { st = await startAlpha(mkt); } catch { statusEl.textContent = 'SCAN START FAILED'; return; }
      lastSt = st;
      statusEl.textContent = statusLine(st);
      renderTable(st);
      poll();
    }

    body.addEventListener('click', e => {
      const w = e.target.dataset.w;
      if (w) {
        e.stopPropagation();
        wAddSym(w).then(l => toast(`<span class="amber">◆ WATCHLIST</span> <b>${esc(w.split(' ')[0])}</b> ADDED (${l.length} SYMBOLS)`));
        return;
      }
      const c = e.target.dataset.c;
      if (c === 'method') {
        const mb = body.querySelector('[data-c="mbox"]');
        mb.hidden = !mb.hidden;
      } else if (c === 'qbt') {
        showQBT = !showQBT;
        if (showQBT && !(lastSt && lastSt.qbt && lastSt.qbt.setups)) {
          runQullBacktest().then(() => poll()).catch(() => { });
        }
        if (lastSt) { renderTable(lastSt); drawQbt(lastSt); }
      } else if (c === 'qbtrun') {
        runQullBacktest().then(() => poll()).catch(() => { });
      } else if (c === 'qf') {
        filter = e.target.dataset.v;
        markFilter();
        if (lastSt) renderTable(lastSt);
      } else if (c === 'rescan') {
        rescan();
      } else if (c === 'csv' && lastSt && ((lastSt.results || []).length || (lastSt.para || []).length)) {
        const csv = [['TICKER', 'NAME', 'SETUPS', 'TT_PASS', 'PARA_SCORE', 'LAST', 'DAY_CHG_PCT',
          'GAIN_1M_PCT', 'GAIN_3M_PCT', 'ATR_PCT', 'AVG_USD_VOL', 'OFF_52W_HIGH_PCT', 'VOL_VS_50D', 'ONFEED']];
        const src = filter === 'PARA' ? (lastSt.para || []) : (lastSt.results || []);
        for (const r of src) {
          csv.push([r.sym, r.name, (r.setups || []).join('|'), r.tt ? 'Y' : 'N', r.pscore ?? '',
            r.px, r.pct, r.g1m, r.g3m, r.atrPct, r.advUsd, r.offHi, r.volX, r.onfeed ? 'Y' : 'N']);
        }
        downloadCSV('qull_scanner.csv', csv);
      }
    });
    body.querySelector('[data-c="fq"]').addEventListener('input', e => {
      query = e.target.value.trim().toUpperCase();
      if (lastSt) renderTable(lastSt);
    });

    // boot: the QULL list rides the shared scan engine — if the server has a
    // finished scan, show it; otherwise kick one off
    let st = null;
    try { st = await getQull(); } catch { /* older server / down */ }
    if (st && !st.running && !(st.results || []).length) {
      try { st = await startAlpha((st.market) || 'nasdaq'); } catch { /* fall through */ }
    }
    if (!st) {
      statusEl.textContent = 'SCAN SERVICE UNREACHABLE — restart the server to enable the scanner';
      return {};
    }
    lastSt = st;
    statusEl.textContent = statusLine(st);
    renderTable(st);
    if (st.running) poll();
    return {
      source: (st.market || 'NASDAQ').toUpperCase(),
      watch: watchSyms,
      onTick(qs) {
        for (const q of qs) {
          const tr = trs[q.symbol];
          if (tr) paintInto(tr, q, false);
        }
      },
    };
  },
});

/* ================================================================== PORT */
const PKEY = 'blm_port';
// no fabricated positions — the portfolio starts empty and the cost basis is
// always yours; every price column streams from the live feed
const P_DEFAULT = [];
const ploadLocal = () => { try { return JSON.parse(localStorage.getItem(PKEY)) || P_DEFAULT; } catch { return P_DEFAULT; } };
const pSanitize = l => (Array.isArray(l) ? l : []).filter(p => p && typeof p === 'object'
  && typeof p.s === 'string' && p.s.trim() && Number.isFinite(p.q) && p.q > 0
  && Number.isFinite(p.c) && p.c > 0);
const pload = async () => {
  let server = null;
  try { server = await getPref('portfolio'); } catch { /* server down */ }
  const s = pSanitize(server);
  if (s.length) return s;
  const l = pSanitize(ploadLocal());
  return l.length ? l : pSanitize(P_DEFAULT);
};
const psave = l => {
  try { localStorage.setItem(PKEY, JSON.stringify(l)); } catch { /* noop */ }
  setPref('portfolio', l).catch(() => { });
};

def('PORT', {
  title: () => 'Portfolio & Risk',
  async render(body, args, panel) {
    let pos = await pload();
    const A = (args && Array.isArray(args.args)) ? args.args : (Array.isArray(args) ? args : []);
    let argErr = '';
    if (A.length && (A[0] === 'ADD' || A[0] === 'REMOVE')) {
      const q = A.slice(1).join(' ');
      const m = await resolve(q.split(/\s+(?=\d)/)[0] || q);
      if (!m.length) argErr = `UNKNOWN SECURITY: ${q}`;
      else {
        const sym = m[0].symbol;
        if (A[0] === 'REMOVE') pos = pos.filter(p => p.s !== sym);
        else {
          // numbers after the name, however it was typed (AAPL / AAPL US EQUITY)
          const rest = q.slice((q.split(/\s+(?=\d)/)[0] || q).length).trim().split(/\s+/);
          const qty = parseFloat(rest[0]) || 100;
          const live = (await getQuotes([sym]))[0];
          const cost = parseFloat(rest[1]) || (live && live.px);
          if (!live) argErr = `NO QUOTE FOR: ${sym} — NOT ON THE FEED YET`;
          else if (!(qty > 0) || !(cost > 0)) argErr = 'QTY AND COST MUST BE POSITIVE';
          else {
            pos = pos.filter(p => p.s !== sym);
            pos.push({ s: sym, q: qty, c: cost });
          }
        }
        if (!argErr) psave(pos);
      }
    }
    const syms = [...new Set(pos.map(p => p.s))];
    const rewatch = () => {                    // handle.watch is this same array
      syms.splice(0, syms.length, ...new Set(pos.map(p => p.s)));
      refreshWatch();
    };
    await getQuotes(syms);
    body.innerHTML = `
      <div class="sec-h">PORTFOLIO POSITIONS <span class="dim" style="float:right;font-weight:400">LOCALSTORAGE · PORT ADD &lt;TICKER&gt; &lt;QTY&gt; &lt;COST&gt; · <span class="cy" data-c="csv">CSV</span></span></div>
      <div class="formrow">
        <input data-c="in" placeholder="TICKER" style="width:220px">
        <input data-c="qty" placeholder="QTY" style="width:90px">
        <input data-c="cost" placeholder="COST / UNIT" style="width:110px">
        <button class="btn" data-c="add">ADD POSITION</button>
      </div>
      <div class="w-err" data-c="err" hidden></div>
      <table class="t"><thead>
        <tr><th>SECURITY</th><th class="num">QTY</th><th class="num">COST</th><th class="num">LAST</th>
        <th class="num">MKT VALUE</th><th class="num">DAY P&L</th><th class="num">UNREAL P&L</th><th class="num">WEIGHT</th><th></th></tr>
      </thead><tbody></tbody>
      <tfoot></tfoot></table>
      <div class="sec-h">PORTFOLIO ANALYTICS · 3M <span class="dim" style="float:right;font-weight:400">VS SPX · APPROXIMATE</span></div>
      <canvas data-c="bench" style="width:100%;height:150px;margin:4px 0"></canvas>
      <div class="statrow" data-c="stats"></div>`;
    const tbody = body.querySelector('tbody');
    const tfoot = body.querySelector('tfoot');
    const errBox = body.querySelector('[data-c="err"]');
    const pErr = msg => { errBox.hidden = !msg; errBox.textContent = msg || ''; };
    const rows = {};
    function paintInto(tr, q, p, first) {
      const mval = q.px * p.q;
      const day = (q.px - q.prev_close) * p.q;
      const unr = (q.px - p.c) * p.q;
      const put = (c, txt, cls) => { const n = tr.querySelector(`[data-c="${c}"]`); n.textContent = txt; n.className = 'num ' + (cls || ''); };
      const px = tr.querySelector('[data-c="px"]');
      const prev = parseFloat(px.dataset.v || 'NaN');
      put('px', fmtPx(q.px, q.dec)); px.dataset.v = q.px;
      put('mv', fmtMoney(mval));
      put('day', fmtMoney(day), chgCls(day));
      put('unr', fmtMoney(unr), chgCls(unr));
      if (!first && !Number.isNaN(prev) && prev !== q.px) flashEl(px, q.px - prev);
    }
    function paintAll() {
      tbody.innerHTML = '';
      for (const k of Object.keys(rows)) delete rows[k];
      if (!pos.length) {
        tbody.innerHTML = `<tr><td colspan="9" class="dim" style="padding:16px">NO POSITIONS YET — ADD ONE ABOVE AND PRICES STREAM LIVE FROM THE FEED. THE ANALYTICS SECTION POPULATES ONCE YOU HOLD SOMETHING.</td></tr>`;
        tfoot.innerHTML = '';
        return;
      }
      let mvT = 0, dayT = 0, unrT = 0;
      for (const p of pos) {
        const q = store.get(p.s) || { px: p.c, dec: 2, prev_close: p.c };
        const tr = el(`<tr data-sym="${esc(p.s)}">
          <td class="tk">${esc(p.s)}</td>
          <td class="num">${p.q.toLocaleString()}</td>
          <td class="num dim">${fmtPx(p.c, q.dec)}</td>
          <td class="num" data-c="px"></td>
          <td class="num" data-c="mv"></td>
          <td class="num" data-c="day"></td>
          <td class="num" data-c="unr"></td>
          <td class="num dim" data-c="wt"></td>
          <td class="num x" data-x="1">×</td></tr>`);
        tbody.appendChild(tr);
        rows[p.s] = { tr, p };
      }
      // totals need weights: compute after
      const totals = {};
      for (const p of pos) {
        const q = store.get(p.s) || { px: p.c, prev_close: p.c };
        totals[p.s] = q;
        mvT += q.px * p.q;
        dayT += (q.px - q.prev_close) * p.q;
        unrT += (q.px - p.c) * p.q;
      }
      for (const p of pos) {
        const q = totals[p.s];
        const r = rows[p.s];
        paintInto(r.tr, q, p, true);
        const w = mvT ? (q.px * p.q) / mvT * 100 : 0;
        r.tr.querySelector('[data-c="wt"]').textContent = w.toFixed(1) + '%';
      }
      tfoot.innerHTML = `<tr>
        <td class="amber" style="font-weight:800">TOTAL</td><td colspan="3"></td>
        <td class="num amber" style="font-weight:800">${fmtMoney(mvT)}</td>
        <td class="num ${chgCls(dayT)}" style="font-weight:800">${fmtMoney(dayT)}</td>
        <td class="num ${chgCls(unrT)}" style="font-weight:800">${fmtMoney(unrT)}</td>
        <td class="num dim">100%</td><td></td></tr>`;
    }
    tbody.addEventListener('click', e => {
      if (!e.target.dataset.x) return;
      const tr = e.target.closest('tr');
      const sym = Object.keys(rows).find(k => rows[k].tr === tr);
      if (sym) {
        // fresh load: a PORT ADD from another panel may have changed storage
        pload().then(cur => {
          pos = cur.filter(p => p.s !== sym);
          psave(pos);
          paintAll();
          rewatch();
        });
      }
      e.stopPropagation();
    });
    const [inE, qtyE, costE] = ['in', 'qty', 'cost'].map(c => body.querySelector(`[data-c="${c}"]`));
    [inE, qtyE, costE].forEach(i => i.addEventListener('keydown', e => { if (e.key === 'Enter') add(); e.stopPropagation(); }));
    const add = async () => {
      const v = inE.value.trim();
      if (!v) return;
      const m = await resolve(v);
      if (!m.length) { pErr(`UNKNOWN SECURITY: ${v}`); return; }
      const sym = m[0].symbol;
      const q = await getQuotes([sym]);
      if (!q.length) { pErr(`NO QUOTE FOR: ${sym} — NOT ON THE FEED YET`); return; }
      const qty = parseFloat(qtyE.value) || 100;
      const cost = parseFloat(costE.value) || q[0].px;
      if (!(qty > 0) || !(cost > 0)) { pErr(`QTY AND COST MUST BE POSITIVE — BLANK COST DEFAULTS TO THE LIVE PRICE`); return; }
      pErr('');
      const cur = await pload();               // fresh: don't clobber other panels
      pos = cur.filter(p => p.s !== sym);
      pos.push({ s: sym, q: qty, c: cost });
      psave(pos);
      inE.value = qtyE.value = costE.value = '';
      paintAll();
      rewatch();
    };
    body.querySelector('[data-c="add"]').addEventListener('click', add);
    body.addEventListener('click', e => {
      if (e.target.dataset.c === 'csv') downloadCSV('portfolio.csv', tableRows(body.querySelector('table')));
    });
    paintAll();
    if (argErr) pErr(argErr);   // after the table: must not be clobbered by the render above
    // analytics: portfolio index vs SPX over 3M (positions with history only)
    (async () => {
      try {
        const bench = await getHistory('SPX Index', '3M');
        const series = await Promise.all(pos.map(p => getHistory(p.s, '3M').then(h => h.bars || []).catch(() => null)));
        const have = series.map((s, i) => ({ s, p: pos[i] })).filter(x => x.s && x.s.length > 10);
        if (!bench || !have.length) return;
        const [spxC, ...posC] = alignCloses([bench.bars, ...have.map(x => x.s)]);
        const n = spxC.length;
        if (n < 10) return;
        const pf = new Array(n).fill(0);
        have.forEach(({ p }, i) => {
          for (let t = 0; t < n; t++) pf[t] += posC[i][t] * p.q;
        });
        const norm = arr => { const b = arr[0] || 1; return arr.map(v => v / b * 100); };
        const spx = norm(spxC);
        const cv = body.querySelector('[data-c="bench"]');
        if (!cv || !cv.isConnected) return;
        compare(cv, norm(pf), spx, ['PORT', 'SPX'], 1);
        const rets = [];
        for (let t = 1; t < pf.length; t++) rets.push(pf[t] / pf[t - 1] - 1);
        const mean = rets.reduce((a, b) => a + b, 0) / rets.length;
        const vol = Math.sqrt(rets.reduce((a, b) => a + (b - mean) ** 2, 0) / rets.length) * Math.sqrt(252) * 100;
        let peak = -Infinity, dd = 0;
        for (const v of norm(pf)) { peak = Math.max(peak, v); dd = Math.min(dd, v / peak - 1); }
        const pRet = (pf[pf.length - 1] / pf[0] - 1) * 100;
        const bRet = (spx[spx.length - 1] / spx[0] - 1) * 100;
        // historical 1-day VaR from the realized daily-return distribution
        const sorted = [...rets].sort((a, b) => a - b);
        const pv = pf[pf.length - 1];
        const varAt = cl => {
          const q = sorted[Math.max(0, Math.floor(sorted.length * (1 - cl)))];
          return { pct: -q * 100, usd: -q * pv };
        };
        const v95 = varAt(0.95), v99 = varAt(0.99);
        const stats = body.querySelector('[data-c="stats"]');
        if (stats) stats.innerHTML = `
          <span>3M RETURN <b class="${chgCls(pRet)}">${(pRet > 0 ? '+' : '') + pRet.toFixed(1)}%</b></span>
          <span>SPX <b class="${chgCls(bRet)}">${(bRet > 0 ? '+' : '') + bRet.toFixed(1)}%</b></span>
          <span>ALPHA <b class="${chgCls(pRet - bRet)}">${(pRet - bRet > 0 ? '+' : '') + (pRet - bRet).toFixed(1)}%</b></span>
          <span>MAX DD <b class="dn">${dd.toFixed(1)}%</b></span>
          <span>ANN. VOL <b>${vol.toFixed(1)}%</b></span>
          <span>VAR 95 <b class="dn">-$${fmtVol(Math.round(v95.usd))}</b><span class="dim"> (${v95.pct.toFixed(1)}%)</span></span>
          <span>VAR 99 <b class="dn">-$${fmtVol(Math.round(v99.usd))}</b><span class="dim"> (${v99.pct.toFixed(1)}%)</span></span>`;
      } catch { /* analytics are best-effort */ }
    })();
    return {
      watch: syms,
      onTick(qs) {
        let touched = false;
        for (const q of qs) { if (rows[q.symbol]) { touched = true; } }
        if (touched) paintAll();
      },
    };
  },
});

/* ================================================================== ALERT */
def('ALERT', {
  title: () => 'Price Alerts',
  async render(body, args, panel) {
    const A = (args && Array.isArray(args.args)) ? args.args : [];
    if (A.length === 1 && A[0] === 'CLEAR') {
      await clearAlerts();
    } else if (A.length >= 3) {
      const op = A[1], px = parseFloat(A[2]);
      if (!['>', '<', '%'].includes(op) || !Number.isFinite(px)) {
        panel.error('ALERT: BAD CONDITION', 'e.g. ALERT AAPL > 350 · ALERT TSLA % 5 · ALERT CLEAR');
        return {};
      }
      const m = await resolve(A[0]);
      if (!m.length) { panel.error(`UNKNOWN SECURITY: ${A[0]}`); return {}; }
      await addAlert(m[0].symbol, op, px);
    }
    const alerts = (await getAlerts()).alerts || [];
    body.innerHTML = `
      <div class="sec-h">PRICE ALERTS <span class="dim" style="float:right;font-weight:400">SERVER-SIDE · FIRE ON TICK · TOAST ON TRIGGER · <span class="cy" data-c="csv">CSV</span></span></div>
      <div class="formrow">
        <input data-c="sym" placeholder="TICKER" style="width:170px">
        <select data-c="op" class="selfx"><option>&gt;</option><option>&lt;</option><option>%</option></select>
        <input data-c="px" placeholder="PRICE / %" style="width:110px">
        <button class="btn" data-c="add">SET ALERT</button>
        <button class="btn" data-c="clear">CLEAR ALL</button>
      </div>
      <table class="t"><thead><tr><th>SECURITY</th><th class="num">CONDITION</th><th class="num">LAST</th><th>STATUS</th><th></th></tr></thead><tbody></tbody></table>`;
    const tbody = body.querySelector('tbody');
    const dec = s => (store.get(s)?.dec ?? (s.includes('Curncy') ? 4 : 2));
    const paint = (list) => {
      tbody.innerHTML = '';
      for (const a of list.slice().reverse()) {
        const tr = el(`<tr data-id="${esc(String(a.id))}">
          <td class="tk" data-sym="${esc(a.symbol)}">${esc(a.symbol)}</td>
          <td class="num">${a.op === '%' ? `MOVE ${a.px}% <span class="dim">(REF ${fmtPx(a.ref, dec(a.symbol))})</span>` : `${esc(a.op)} ${fmtPx(a.px, dec(a.symbol))}`}</td>
          <td class="num" data-c="last">${a.last != null ? fmtPx(a.last, dec(a.symbol)) : '—'}</td>
          <td>${a.triggered
            ? `<span class="up">TRIGGERED ${fmtHM(a.triggered)}</span>`
            : (a.triggered === null ? '<span class="amber">ARMED</span>' : 'OFFLINE?')}</td>
          <td class="num x" data-x="${a.id}">×</td></tr>`);
        tbody.appendChild(tr);
      }
      if (!list.length) tbody.innerHTML = '<tr><td colspan="5" class="dim" style="padding:14px">NO ALERTS — SET ONE ABOVE OR: ALERT AAPL &gt; 350 &lt;GO&gt;</td></tr>';
    };
    paint(alerts);
    body.addEventListener('click', e => {
      if (e.target.dataset.c === 'csv') downloadCSV('alerts.csv', tableRows(body.querySelector('table')));
    });
    tbody.addEventListener('click', async e => {
      const x = e.target.dataset.x;
      if (!x) return;
      await removeAlert(+x);
      paint((await getAlerts()).alerts || []);
      e.stopPropagation();
    });
    const inp = body.querySelector('[data-c="sym"]'), pxIn = body.querySelector('[data-c="px"]');
    const doAdd = async () => {
      const v = inp.value.trim(), px = parseFloat(pxIn.value);
      const op = body.querySelector('[data-c="op"]').value;
      if (!v || !Number.isFinite(px)) return;
      const m = await resolve(v);
      if (!m.length) { panel.error(`UNKNOWN SECURITY: ${v}`); return; }
      await addAlert(m[0].symbol, op, px);
      inp.value = pxIn.value = '';
      paint((await getAlerts()).alerts || []);
    };
    body.querySelector('[data-c="add"]').addEventListener('click', doAdd);
    body.querySelector('[data-c="clear"]').addEventListener('click', async () => {
      await clearAlerts();
      paint([]);
    });
    [inp, pxIn].forEach(i => i.addEventListener('keydown', e => { if (e.key === 'Enter') doAdd(); e.stopPropagation(); }));
    const armed = alerts.filter(a => !a.triggered).map(a => a.symbol);
    // flip ARMED → TRIGGERED in place when the SSE alert arrives
    const offAlert = onAlert(async fired => {
      const row = [...tbody.querySelectorAll('tr')].find(tr => tr.dataset.id === String(fired.id));
      if (row && row.cells[3]) {
        row.cells[3].innerHTML = `<span class="up">TRIGGERED ${fmtHM(fired.triggered || Date.now() / 1000)}</span>`;
      }
    });
    return {
      watch: [...new Set(armed)],
      onTick(qs) {
        for (const q of qs) {
          for (const tr of tbody.querySelectorAll('tr')) {      // a name can carry several alerts
            if (tr.cells[0]?.textContent !== q.symbol || tr.textContent.includes('TRIGGERED')) continue;
            const last = tr.querySelector('[data-c="last"]');
            if (last) last.textContent = fmtPx(q.px, dec(q.symbol));
          }
        }
      },
      dispose() { offAlert(); },
    };
  },
});

/* ================================================================== EQS */
def('EQS', {
  title: () => 'Equity Screener',
  async render(body, args, panel) {
    body.innerHTML = '<div class="loading">LOADING EQS ...</div>';
    const { rows } = await getScreen();
    const eqs = rows.filter(r => r.kind === 'eq');
    const sectors = [...new Set(eqs.map(r => r.sector))].sort();
    let st = { src: 'UNIVERSE', sector: 'ALL', q: '', sort: 'cap', dir: -1, page: 0 };
    let all = null;          // whole-market snapshot (lazy)
    const PER = 250;

    body.innerHTML = `
      <div class="sec-h">EQUITY SCREEN
        <span class="dim" style="float:right;font-weight:400" data-c="src"></span></div>
      <div class="chips">
        <span class="chip on" data-src="UNIVERSE">UNIVERSE · LIVE (${eqs.length})</span>
        <span class="chip" data-src="ALL">ALL US · BULK</span>
      </div>
      <div class="formrow" data-c="uni-controls">
        <select data-c="sector" class="selfx" style="min-width:170px">
          <option>ALL</option>${sectors.map(s => `<option>${esc(s)}</option>`).join('')}
        </select>
        <input data-c="q" placeholder="FILTER TICKER / NAME" style="flex:1">
        <button class="btn" data-c="csv">CSV</button>
      </div>
      <div data-c="tbl"></div>`;

    const SRC = body.querySelector('[data-c="src"]');

    function filtered() {
      let out, key;
      if (st.src === 'ALL') {
        out = (all && all.rows) || [];
        key = ['px', 'pct', 'volume', 'cap'].includes(st.sort) ? st.sort : 'cap';
      } else {
        out = eqs.filter(r => st.sector === 'ALL' || r.sector === st.sector);
        key = ['px', 'pct', 'volume', 'cap', 'pe'].includes(st.sort) ? st.sort : 'cap';
      }
      if (st.q) {
        const q = st.q.toUpperCase();
        out = out.filter(r => r.symbol.toUpperCase().includes(q) || r.name.toUpperCase().includes(q));
      }
      return out.slice().sort((a, b) => {
        const va = a[key] ?? -Infinity, vb = b[key] ?? -Infinity;
        return (va < vb ? -1 : va > vb ? 1 : 0) * st.dir;
      });
    }

    function head(cols) {
      return `<tr>${cols.map(c => c.sort
        ? `<th class="num sortable" data-s="${c.k}">${c.h}</th>`
        : `<th>${c.h}</th>`).join('')}</tr>`;
    }

    function paint() {
      const tbl = body.querySelector('[data-c="tbl"]');
      if (!tbl) return;
      const list = filtered();
      if (st.src === 'ALL') {
        const ageS = all && all.fetched ? Math.round(Date.now() / 1000) - all.fetched : null;
        const pages = Math.max(1, Math.ceil(list.length / PER));
        st.page = Math.min(st.page, pages - 1);
        const slice = list.slice(st.page * PER, st.page * PER + PER);
        tbl.innerHTML = `
          <div class="formrow" style="margin:2px 0">
            <button class="btn" data-c="prev" ${st.page === 0 ? 'disabled' : ''}>‹ PREV</button>
            <span class="dim" style="align-self:center">PAGE ${st.page + 1} / ${pages} · ${list.length} STOCKS</span>
            <button class="btn" data-c="next" ${st.page >= pages - 1 ? 'disabled' : ''}>NEXT ›</button>
          </div>
          <table class="t"><thead>${head([
            { h: 'TICKER' }, { h: 'NAME' }, { h: 'COUNTRY' },
            { h: 'LAST', sort: 1, k: 'px' }, { h: '%CHG', sort: 1, k: 'pct' },
            { h: 'VOLUME', sort: 1, k: 'volume' }, { h: 'MKT CAP', sort: 1, k: 'cap' },
          ])}</thead><tbody>
          ${slice.map(r => `<tr>
            <td class="tk"><span class="cy" data-cmd="DES ${esc(r.symbol)} US Equity">${esc(r.symbol)}</span></td>
            <td class="nm">${esc(String(r.name).replace(/\s+Common Stock$/, ''))}</td>
            <td class="dim">${esc(r.country)}</td>
            <td class="num">${fmtPx(r.px, 2)}</td>
            <td class="num ${chgCls(r.pct)}">${fmtPct(r.pct)}</td>
            <td class="num">${fmtVol(r.volume)}</td>
            <td class="num">${r.cap ? fmtMoney(r.cap) : '—'}</td></tr>`).join('')}
          </tbody></table>`;
        tbl.querySelectorAll('[data-c="prev"]').forEach(b => b.addEventListener('click', () => { st.page--; paint(); }));
        tbl.querySelectorAll('[data-c="next"]').forEach(b => b.addEventListener('click', () => { st.page++; paint(); }));
        if (SRC) SRC.textContent = all
          ? `BULK SNAPSHOT · NASDAQ SCREENER · ${all.asof || all.count + ' STOCKS'} · REFRESHED ${ageS != null ? ageS + 'S AGO' : ''} · AUTO-REFRESH 60S`
          : '';
        return;
      }
      // UNIVERSE (live) mode
      tbl.innerHTML = `<table class="t"><thead>${head([
        { h: 'TICKER' }, { h: 'NAME' }, { h: 'SECTOR' }, { h: 'CCY' },
        { h: 'LAST', sort: 1, k: 'px' }, { h: '%CHG', sort: 1, k: 'pct' },
        { h: 'VOLUME', sort: 1, k: 'volume' }, { h: 'MKT CAP', sort: 1, k: 'cap' },
        { h: 'P/E', sort: 1, k: 'pe' },
      ])}</thead><tbody></tbody></table>`;
      const tbody = tbl.querySelector('tbody');
      for (const r of list.slice(0, 80)) {
        tbody.appendChild(el(`<tr data-sym="${esc(r.symbol)}">
          <td class="tk">${esc(r.symbol.split(' ')[0])}</td>
          <td class="nm">${esc(r.name)}</td>
          <td class="dim">${esc(r.sector)}</td>
          <td class="dim" style="width:34px">${esc(r.ccy)}</td>
          <td class="num">${fmtPx(r.px, 2)}</td>
          <td class="num ${chgCls(r.pct)}">${fmtPct(r.pct)}</td>
          <td class="num">${fmtVol(r.volume)}</td>
          <td class="num">${r.cap ? fmtMoney(r.cap) : '—'}</td>
          <td class="num dim">${r.pe == null ? '—' : esc(String(r.pe))}</td></tr>`));
      }
      if (!list.length) tbody.innerHTML = '<tr><td colspan="9" class="dim" style="padding:14px">NO MATCHES</td></tr>';
      if (SRC) SRC.textContent = `${eqs.length} EQUITIES · LIVE TICKING`;
    }

    let bulkTimer = null;
    async function setSrc(src) {
      st.src = src; st.page = 0;
      $$('.chip', body).forEach(x => x.classList.toggle('on', x.dataset.src === src));
      body.querySelector('[data-c="uni-controls"]').style.display = src === 'UNIVERSE' ? '' : 'none';
      clearInterval(bulkTimer);
      if (src === 'ALL') {
        if (SRC) SRC.textContent = 'DOWNLOADING WHOLE MARKET ...';
        try { all = await getScreenerAll(); }
        catch { if (SRC) SRC.textContent = 'BULK FEED UNREACHABLE — HIT ↻'; return; }
        paint();
        // the snapshot stays dynamic while you sit on it: re-download every 60s
        bulkTimer = setInterval(async () => {
          if (st.src !== 'ALL') return;
          try { all = await getScreenerAll(); paint(); } catch { /* keep the old snapshot */ }
        }, 60000);
        return;
      }
      paint();
    }

    // wire controls
    const sectorSel = body.querySelector('[data-c="sector"]');
    const qIn = body.querySelector('[data-c="q"]');
    sectorSel.addEventListener('change', () => { st.sector = sectorSel.value; paint(); });
    qIn.addEventListener('input', () => { st.q = qIn.value.trim(); paint(); });
    qIn.addEventListener('keydown', e => e.stopPropagation());
    body.querySelector('[data-c="csv"]').addEventListener('click', () => {
      const list = filtered();
      if (st.src === 'ALL') {
        downloadCSV('all_us.csv', [['ticker', 'name', 'country', 'last', 'chg', 'pct', 'volume', 'cap'],
          ...list.map(r => [r.symbol, r.name, r.country, r.px, r.chg, r.pct, r.volume, r.cap])]);
      } else {
        downloadCSV('screen.csv', [['ticker', 'name', 'sector', 'last', 'pct', 'volume', 'cap', 'pe'],
          ...list.map(r => [r.symbol, r.name, r.sector, r.px, r.pct, r.volume, r.cap, r.pe])]);
      }
    });
    body.addEventListener('click', e => {
      const ch = e.target.closest('.chip[data-src]');
      if (ch && ch.dataset.src !== st.src) setSrc(ch.dataset.src);
      const th = e.target.closest('th.sortable');
      if (th) {
        const k = th.dataset.s;
        st.dir = (st.sort === k) ? -st.dir : -1;
        st.sort = k;
        paint();
      }
    });
    paint();
    const visible = () => (st.src === 'UNIVERSE') ? filtered().slice(0, 80).map(r => r.symbol) : [];
    return {
      dispose() { clearInterval(bulkTimer); },
      watch: visible(),
      onTick(qs) {
        if (st.src !== 'UNIVERSE') return;
        const tds = {};
        for (const tr of body.querySelectorAll('tbody tr')) tds[tr.dataset.sym] = tr;
        for (const q of qs) {
          const tr = tds[q.symbol];
          if (!tr) continue;
          tr.cells[4].textContent = fmtPx(q.px, 2);
          tr.cells[5].textContent = fmtPct(q.pct);
          tr.cells[5].className = 'num ' + chgCls(q.pct);
        }
      },
    };
  },
});

/* ================================================================== COR */
def('COR', {
  title: a => 'Correlation Matrix',
  async render(body, args, panel) {
    const A = (args && Array.isArray(args.args)) ? args.args : [];
    const DEFAULTS = ['AAPL US Equity', 'MSFT US Equity', 'NVDA US Equity', 'JPM US Equity',
      'XOM US Equity', 'EURUSD Curncy', 'GC1 Comdty', 'XBTUSD Curncy'];
    let syms = [];
    if (A.length) {
      for (const tok of A) {
        const m = await resolve(tok);
        if (m.length && !syms.includes(m[0].symbol)) syms.push(m[0].symbol);
      }
      if (!syms.length) { panel.error(`NO MATCHES FOR: ${A.join(' ')}`); return {}; }
    } else {
      syms = DEFAULTS;
    }
    syms = syms.slice(0, 8);
    let period = '3M';
    const cache = {};   // period -> {sym: closes}
    body.innerHTML = `
      <div class="sec-h">CORRELATION MATRIX — DAILY RETURNS <span class="dim" style="float:right;font-weight:400">CLICK TICKER FOR DES</span></div>
      <div class="chips" data-c="prs">
        ${['1M', '3M', '6M', '1Y'].map(p => `<span class="chip ${p === period ? 'on' : ''}" data-p="${p}">${p}</span>`).join('')}
      </div>
      <div data-c="mx" class="dim" style="padding:14px">LOADING HISTORY ...</div>`;
    const mx = body.querySelector('[data-c="mx"]');
    const closesFor = async s => {
      cache[s] = cache[s] || {};
      if (!cache[s][period]) {
        const h = await getHistory(s, period).then(x => x.bars || []).catch(() => null);
        // never cache a failure: a poisoned null would throw on every later
        // paint (incl. period-chip clicks) and the panel could never recover
        if (h && h.length) cache[s][period] = h;
      }
      return cache[s][period] || [];
    };
    async function paint() {
      mx.className = 'dim';
      mx.style.padding = '14px';
      mx.textContent = 'LOADING HISTORY ...';
      const want = period;
      const [benchBars, ...all] = await Promise.all(['SPX Index', ...syms].map(closesFor));
      if (want !== period) return;             // another period was picked meanwhile
      const hasBench = benchBars.length > 0;
      const cols = alignCloses(hasBench ? [...all, benchBars] : all);
      const benchCloses = hasBench ? cols.pop() : null;
      const need = { '1M': 22, '3M': 64, '6M': 128, '1Y': 252 }[period];
      const n = Math.min(need, cols[0].length);
      const usable = cols.map(c => c.slice(-n));
      if (n < 15) { mx.textContent = 'NOT ENOUGH HISTORY'; return; }
      const rets = usable.map(a => a.map((v, i) => i ? v / a[i - 1] - 1 : 0).slice(1));
      // SPX beta (same window)
      let bRets = null;
      if (benchCloses) {
        const b = benchCloses.slice(-n);
        bRets = b.map((v, i) => i ? v / b[i - 1] - 1 : 0).slice(1);
      }
      const pearson = (x, y) => {
        const mx_ = x.reduce((a, b) => a + b, 0) / x.length, my_ = y.reduce((a, b) => a + b, 0) / y.length;
        let sxy = 0, sx = 0, sy = 0;
        for (let i = 0; i < x.length; i++) { sxy += (x[i] - mx_) * (y[i] - my_); sx += (x[i] - mx_) ** 2; sy += (y[i] - my_) ** 2; }
        return (sx && sy) ? sxy / Math.sqrt(sx * sy) : 0;
      };
      const betas = rets.map(r => {
        if (!bRets) return null;
        const mb = bRets.reduce((a, c) => a + c, 0) / bRets.length;
        const mr = r.reduce((a, c) => a + c, 0) / r.length;
        let sxy = 0, sx = 0;
        for (let i = 0; i < r.length; i++) { sxy += (r[i] - mr) * (bRets[i] - mb); sx += (bRets[i] - mb) ** 2; }
        return sx ? sxy / sx : null;
      });
      let html = '<table class="t cormx"><thead><tr><th></th>' +
        syms.map(s => `<th class="num">${esc(s.split(' ')[0])}</th>`).join('') +
        '<th class="num">BETA</th></tr></thead><tbody>';
      for (let i = 0; i < syms.length; i++) {
        html += `<tr><td class="tk" data-sym="${esc(syms[i])}">${esc(syms[i].split(' ')[0])}</td>`;
        for (let j = 0; j < syms.length; j++) {
          if (i === j) { html += '<td class="num dim">—</td>'; continue; }
          const rho = pearson(rets[i], rets[j]);
          const a = Math.min(Math.abs(rho), 1) * 0.55;
          const bg = rho >= 0 ? `rgba(18,208,106,${a.toFixed(2)})` : `rgba(255,69,58,${a.toFixed(2)})`;
          html += `<td class="num" style="background:${bg}">${rho.toFixed(2)}</td>`;
        }
        html += `<td class="num dim">${betas[i] == null ? '—' : betas[i].toFixed(2)}</td></tr>`;
      }
      html += '</tbody></table>';
      mx.innerHTML = html;
      mx.className = '';
      mx.style.padding = '0';
    }
    await paint();
    body.querySelector('[data-c="prs"]').addEventListener('click', e => {
      const p = e.target.dataset.p;
      if (!p) return;
      period = p;
      body.querySelectorAll('[data-c="prs"] .chip').forEach(c => c.classList.toggle('on', c.dataset.p === p));
      paint();
    });
    return {};
  },
});

/* ================================================================== ECO */
const odds = p => (p == null ? '—' : (p * 100).toFixed(0) + '%');
const fix2 = v => (v == null ? '—' : Number(v).toFixed(2));

def('ECO', {
  title: () => 'Economic Calendar & Prints — real data',
  async render(body, args, panel) {
    body.innerHTML = '<div class="loading">LOADING ECO ...</div>';
    const [macro, wirp] = await Promise.all([getMacro().catch(() => null), getWirp().catch(() => null)]);
    const fomc = (wirp && wirp.meetings || []).filter(m => m.bank === 'FED');
    body.innerHTML = `
      <div class="sec-h">ECONOMIC CALENDAR — REAL DATA ONLY
        <span class="src-tag live" style="float:right">FRED · OFFICIAL FOMC SCHEDULE</span></div>
      <div class="desc-p dim" style="margin:0 0 8px">This panel shows only what is real: the
      latest official prints of each macro series (St. Louis Fed) and the Fed's published
      meeting dates. No simulated releases, no estimated release times — a keyless honest
      calendar stops here.</div>
      <div class="sec-h">UPCOMING FOMC MEETINGS <span class="dim" style="font-weight:400">(official schedule · policy odds on WIRP)</span></div>
      <table class="t"><thead><tr><th>MEETING</th><th class="num">DAYS OUT</th><th class="num">CUT 25</th><th class="num">HOLD</th><th class="num">HIKE 25</th></tr></thead><tbody>
        ${fomc.map(m => `<tr>
          <td class="tm">${esc(m.date)}</td><td class="num dim">${m.days}</td>
          <td class="num up">${odds(m.p_cut25)}</td>
          <td class="num">${odds(m.p_hold)}</td>
          <td class="num dn">${odds(m.p_hike)}</td></tr>`).join('')
          || '<tr><td colspan="5" class="dim">FOMC SCHEDULE UNAVAILABLE</td></tr>'}
      </tbody></table>
      <div class="sec-h" style="margin-top:10px">LATEST OFFICIAL PRINTS <span class="dim" style="font-weight:400">(observation dates are actual releases)</span></div>
      <table class="t"><thead><tr><th>SERIES</th><th class="num">PRINT</th><th class="num">YoY</th><th class="num">OBS DATE</th></tr></thead><tbody>
        ${(macro && macro.series || []).map(s => `<tr>
          <td class="tk">${esc(s.name)}<span class="dim"> ${esc(s.id)}</span></td>
          <td class="num">${s.last == null ? '—' : (s.unit === 'idx' || s.unit === '$B' || s.unit === '$M' || s.unit === 'k jobs')
            ? Math.round(s.last).toLocaleString('en-US') : Number(s.last).toFixed(2) + '%'}</td>
          <td class="num amber">${s.yoy == null ? '—' : (s.yoy > 0 ? '+' : '') + Number(s.yoy).toFixed(1) + '%'}</td>
          <td class="num dim">${esc(s.obs_date || '—')}</td></tr>`).join('')}
      </tbody></table>
      <div class="desc-p">Full histories and trend charts: <span class="cy" data-cmd="MACRO">MACRO</span>.</div>`;
    return {};
  },
});

/* ================================================================== OMON */
def('OMON', {
  title: a => a.security ? `Option Monitor — ${a.security}` : 'Option Monitor',
  async render(body, args, panel) {
    const err = needSec('OMON', args, 'OMON AAPL US Equity');
    if (err) { panel.error(err.msg, err.hint); return {}; }
    const sec = args.security;
    let data;
    try {
      data = await getOptions(sec);
    } catch (e) {
      panel.error(`OMON: NO CHAIN FOR ${sec}`, 'Try a liquid US equity, e.g. OMON AAPL US Equity');
      return {};
    }
    let expIdx = 2;
    body.innerHTML = `
      <div class="des-top">
        <div>
          <div class="des-name">${esc(data.symbol.split(' ')[0])}</div>
          <div class="des-meta">SPOT <span class="amber" data-c="spot">${fmtPx(data.spot, 2)}</span> · BASE VOL ${esc(String(data.base_vol))}% <span class="dim">(${esc(data.vol_basis || 'MODEL')})</span> · R ${Number(data.rate * 100 || 0).toFixed(1)}%</div>
        </div>
      </div>
      <div class="chips" data-c="exps">
        ${data.expiries.map((x, i) => `<span class="chip ${i === expIdx ? 'on' : ''}" data-i="${i}">${x.days}D</span>`).join('')}
      </div>
      <div class="cols">
        <div><canvas data-c="smile" style="width:100%;height:110px"></canvas><div class="dim" style="font-size:9.5px;text-align:center">IV SMILE — SELECTED EXPIRY</div></div>
        <div><canvas data-c="delta" style="width:100%;height:110px"></canvas><div class="dim" style="font-size:9.5px;text-align:center">CALL / PUT DELTA</div></div>
      </div>
      <table class="t"><thead><tr>
        <th class="num">P DELTA</th><th class="num">PUT PX</th><th class="num">P IV</th>
        <th class="num">STRIKE</th>
        <th class="num">C IV</th><th class="num">CALL PX</th><th class="num">C DELTA</th>
      </tr></thead><tbody></tbody></table>`;
    const tbody = body.querySelector('tbody');
    const smileCv = body.querySelector('[data-c="smile"]');
    const deltaCv = body.querySelector('[data-c="delta"]');
    function paintExpiry() {
      // a refetched chain can carry fewer expiries than the selected index
      expIdx = Math.min(expIdx, (data.expiries || []).length - 1);
      if (expIdx < 0) return;
      const rows = data.expiries[expIdx].rows || [];
      if (!rows.length) { tbody.innerHTML = '<tr><td colspan="7" class="dim">NO STRIKES</td></tr>'; return; }
      const stepPx = rows.length >= 2 ? (rows[1].strike - rows[0].strike) / 2 : Infinity;
      tbody.innerHTML = rows.map(r => {
        const put = r.put || {}, call = r.call || {};
        const atm = Math.abs(r.strike - data.spot) < stepPx;
        return `<tr${atm ? ' style="outline:1px solid var(--amber-dim)"' : ''}>
          <td class="num dn">${put.delta == null ? '—' : Number(put.delta).toFixed(2)}</td>
          <td class="num">${fmtPx(put.px, 2)}</td>
          <td class="num dim">${put.iv == null ? '—' : Number(put.iv).toFixed(1)}</td>
          <td class="num tk">${fmtPx(r.strike, r.strike < 100 ? 1 : 0)}</td>
          <td class="num dim">${call.iv == null ? '—' : Number(call.iv).toFixed(1)}</td>
          <td class="num">${fmtPx(call.px, 2)}</td>
          <td class="num up">${call.delta == null ? '—' : Number(call.delta).toFixed(2)}</td></tr>`;
      }).join('');
      // smile
      const ivs = rows.map(r => (r.call || {}).iv).filter(v => Number.isFinite(v));
      const K = rows.map(r => r.strike);
      spark(smileCv, ivs, cssVar('--amber'), true);
      spark(deltaCv, rows.map(r => (r.call || {}).delta).filter(v => Number.isFinite(v)), '#12d06a', false);
      const g2 = deltaCv.getContext('2d');
      g2.strokeStyle = '#ff453a'; g2.lineWidth = 1.2; g2.beginPath();
      const W = deltaCv.clientWidth, H = deltaCv.clientHeight;
      const ds = rows.map(r => (r.put || {}).delta).filter(v => Number.isFinite(v));
      if (ds.length > 1) {
        const lo = Math.min(...ds), hi = Math.max(...rows.map(r => (r.call || {}).delta).filter(v => Number.isFinite(v)));
        ds.forEach((v, i) => {
          const x = 2 + (i / (ds.length - 1)) * (W - 6), y = 3 + (hi - v) / (hi - lo || 1) * (H - 8);
          i ? g2.lineTo(x, y) : g2.moveTo(x, y);
        });
        g2.stroke();
      }
    }
    paintExpiry();
    body.querySelector('[data-c="exps"]').addEventListener('click', e => {
      const i = +e.target.dataset.i;
      if (!Number.isFinite(i)) return;
      expIdx = i;
      body.querySelectorAll('[data-c="exps"] .chip').forEach(c => c.classList.toggle('on', +c.dataset.i === i));
      paintExpiry();
    });
    // live repricing: when spot moves vs the priced chain, refetch (throttled)
    let spot0 = data.spot, lastRef = 0, dirty = false;
    return {
      watch: [sec],
      onTick(qs) {
        const qq = qs.find(x => x.symbol === sec);
        if (!qq) return;
        spot0 = qq.px;
        const sp = body.querySelector('[data-c="spot"]');
        if (sp) sp.textContent = fmtPx(qq.px, 2);
        dirty = true;
        const now = Date.now();
        if (now - lastRef > 5000) {
          lastRef = now;
          dirty = false;
          getOptions(sec).then(fresh => {
            data = fresh;
            paintExpiry();
          }).catch(() => { });
        }
      },
      dispose() { if (dirty) { /* pending refetch dies with panel */ } },
    };
  },
});

/* ================================================================== IMAP */
def('IMAP', {
  title: () => 'Market Heatmap',
  async render(body, args, panel) {
    body.innerHTML = '<div class="loading">LOADING IMAP ...</div>';
    const { rows } = await getScreen();
    // USD-only: caps for non-USD listings are in local currency and would skew the treemap
    const eqs = rows.filter(r => r.kind === 'eq' && r.cap > 0 && r.ccy === 'USD').sort((a, b) => b.cap - a.cap);
    if (!eqs.length) { panel.error('NO DATA'); return {}; }
    body.innerHTML = `
      <div class="sec-h">US EQUITY HEATMAP <span class="dim" style="float:right;font-weight:400">AREA = MKT CAP · GREEN/RED = %CHG · CLICK FOR DES</span></div>
      <div class="heatwrap"><canvas data-c="heat"></canvas></div>`;
    const cv = body.querySelector('[data-c="heat"]');
    const bySym = new Map(eqs.map(r => [r.symbol, { ...r }]));
    let rects = [];

    // squarified treemap (standard algorithm): items sorted desc by value
    function squarify(items, X, Y, W, H) {
      const scale = (W * H) / items.reduce((s, r) => s + r.cap, 0);
      const rects = [];
      let cx = X, cy = Y, cw = W, ch = H, i = 0;
      const ratioOf = (row, area, short) => {
        const thick = area / short;
        let worst = 0;
        for (const it of row) {
          const len = (it.cap * scale) / thick;
          worst = Math.max(worst, Math.max(thick, len) / Math.min(thick, len));
        }
        return worst;
      };
      while (i < items.length) {
        const vertical = cw >= ch;
        const span = vertical ? ch : cw;   // strip runs along the shorter dimension
        let row = [items[i]];
        let rowArea = items[i].cap * scale;
        let best = ratioOf(row, rowArea, span);
        let j = i + 1;
        while (j < items.length) {
          const cand = [...row, items[j]];
          const candArea = rowArea + items[j].cap * scale;
          const r = ratioOf(cand, candArea, span);
          if (r <= best) { row = cand; rowArea = candArea; best = r; j++; } else break;
        }
        const thick = rowArea / span;
        let off = 0;
        for (const it of row) {
          const len = (it.cap * scale) / thick;
          rects.push(vertical
            ? { x: cx, y: cy + off, w: thick, h: len, r: it }
            : { x: cx + off, y: cy, w: len, h: thick, r: it });
          off += len;
        }
        if (vertical) { cx += thick; cw -= thick; } else { cy += thick; ch -= thick; }
        i = j;
        if (cw <= 0.5 || ch <= 0.5) break;
      }
      return rects;
    }

    function layout() {
      const W = cv.clientWidth, H = cv.clientHeight;
      if (W < 20 || H < 20) return;
      const dpr = window.devicePixelRatio || 1;
      cv.width = W * dpr; cv.height = H * dpr;
      rects = squarify(eqs, 0, 0, W, H);
    }

    function colorFor(pct) {
      const m = Math.min(Math.abs(pct) / 3, 1);
      return pct >= 0 ? `rgba(18,208,106,${(0.15 + m * 0.7).toFixed(2)})` : `rgba(255,69,58,${(0.15 + m * 0.7).toFixed(2)})`;
    }

    function draw() {
      const dpr = window.devicePixelRatio || 1;
      const g = cv.getContext('2d');
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      const W = cv.clientWidth, H = cv.clientHeight;
      g.clearRect(0, 0, W, H);
      g.font = '10px ui-monospace, Menlo, monospace';
      for (const rc of rects) {
        g.fillStyle = colorFor(bySym.get(rc.r.symbol)?.pct ?? 0);
        g.strokeStyle = '#000'; g.lineWidth = 1;
        g.fillRect(rc.x, rc.y, rc.w, rc.h);
        g.strokeRect(rc.x + 0.5, rc.y + 0.5, rc.w - 1, rc.h - 1);
        if (rc.w > 46 && rc.h > 26) {
          g.fillStyle = '#fff'; g.textAlign = 'left';
          g.fillText(rc.r.symbol.split(' ')[0], rc.x + 4, rc.y + 13);
          if (rc.w > 62 && rc.h > 38) {
            const pct = bySym.get(rc.r.symbol)?.pct ?? 0;
            g.fillStyle = 'rgba(255,255,255,.85)';
            g.fillText((pct > 0 ? '+' : '') + pct.toFixed(2) + '%', rc.x + 4, rc.y + 25);
          }
        }
      }
    }

    layout(); draw();
    let ro2 = null;
    if (window.ResizeObserver) {
      ro2 = new ResizeObserver(() => { layout(); draw(); });
      ro2.observe(body.querySelector('.heatwrap'));
    }
    // hover + click-through: the document-level [data-sym] delegate does the DES load
    cv.addEventListener('mousemove', e => {
      const b = cv.getBoundingClientRect();
      const hit = rects.find(rc => e.clientX - b.left >= rc.x && e.clientX - b.left <= rc.x + rc.w
        && e.clientY - b.top >= rc.y && e.clientY - b.top <= rc.y + rc.h);
      cv.style.cursor = hit ? 'pointer' : 'default';
      if (hit) cv.dataset.sym = hit.r.symbol; else delete cv.dataset.sym;
    });
    cv.addEventListener('mouseleave', () => { delete cv.dataset.sym; });
    return {
      watch: eqs.slice(0, 40).map(r => r.symbol),
      onTick(qs) {
        for (const q of qs) {
          const r = bySym.get(q.symbol);
          if (r) { r.pct = q.pct; r.px = q.px; }
        }
        draw();
      },
      dispose() { if (ro2) ro2.disconnect(); },
    };
  },
});

/* ================================================================== NSE */
def('NSE', {
  title: a => a.q ? `News Search — ${a.q}` : 'News Search',
  async render(body, args, panel) {
    const A = (args && Array.isArray(args.args)) ? args.args : [];
    const q0 = A.join(' ');
    body.innerHTML = `
      <div class="sec-h">NEWS SEARCH <span class="dim" style="float:right;font-weight:400">REAL HEADLINES · GOOGLE NEWS + CNBC WIRE</span></div>
      <div class="formrow">
        <input data-c="q" placeholder="e.g. CPI · BUYBACK · NVIDIA · OPEC" style="flex:1" value="${esc(q0)}">
        <button class="btn" data-c="go">SEARCH</button>
      </div>
      <div data-c="results"></div>`;
    const qIn = body.querySelector('[data-c="q"]');
    const res = body.querySelector('[data-c="results"]');
    async function run() {
    const q = qIn.value.trim();
    if (!q) return;
    res.innerHTML = '<div class="dim" style="padding:10px">SEARCHING REAL NEWS ...</div>';
    let items = [];
    try {
      items = (await getNewsSearch(q)).items || [];
    } catch { items = []; }
    res.innerHTML = '';
    if (!items.length) {
      res.innerHTML = `<div class="dim" style="padding:12px">NO REAL STORIES MATCH "${esc(q)}" IN THE LAST 7 DAYS</div>`;
      return;
    }
    for (const it of items.slice(0, 60)) {
      const r = el(`<div class="news-it">
        <span class="nt">${fmtHM(it.ts)}</span><span class="ns">${esc(it.source)}</span>
        <span class="nh">${esc(it.headline)}</span></div>`);
      r.addEventListener('click', () => show(it));
      res.appendChild(r);
    }
  }
  function show(it) {
    const href = safeHref(it.link);
    res.innerHTML = `<div class="article">
      <div class="back"><button class="btn">◄ BACK TO RESULTS</button></div>
      <div class="a-h">${esc(it.headline)}</div>
      <div class="a-m">${fmtDT(it.ts)} · <b>${esc(it.source)}</b></div>
      ${href ? `<p><a class="cy" href="${href}" target="_blank" rel="noopener noreferrer">OPEN FULL STORY ↗</a></p>` : ''}
    </div>`;
    res.querySelector('.back button').addEventListener('click', () => run());
  }
    body.querySelector('[data-c="go"]').addEventListener('click', run);
    qIn.addEventListener('keydown', e => { if (e.key === 'Enter') run(); e.stopPropagation(); });
    await run();
    return {};
  },
});

/* ================================================================== GC */
def('GC', {
  title: () => 'Yield Curve',
  async render(body, args, panel) {
    body.innerHTML = '<div class="loading">LOADING GC ...</div>';
    const [data, macro] = await Promise.all([getCurve(), getMacro().catch(() => null)]);
    if (!data.tenors) { panel.error('NO CURVE DATA'); return {}; }
    const spread = ((macro && macro.series) || []).find(x => x.id === 'T10Y2Y');
    body.innerHTML = `
      <div class="sec-h">US TREASURY YIELD CURVE
        <span class="dim" style="float:right;font-weight:400">OFFICIAL HISTORY · LIVE FRONT
        ${spread && spread.last != null ? ` · <span class="amber">2s10s ${(spread.last > 0 ? '+' : '') + spread.last.toFixed(2)}%</span>
          <canvas data-c="spread" style="width:70px;height:16px;vertical-align:middle"></canvas>` : ''}</span></div>
      <div class="formrow" style="margin:4px 0 2px">
        <button class="btn" data-c="play">▶ PLAY</button>
        <input data-c="slider" type="range" min="0" max="${Math.max(data.history.length - 1, 1)}" value="${data.history.length - 1}" style="flex:1">
        <span class="amber" data-c="date" style="min-width:86px;text-align:right">NOW</span>
      </div>
      <div class="chart-c gcwrap" style="position:relative;height:calc(100% - 52px);min-height:220px"><canvas data-c="gc"></canvas></div>
      <div class="dim" style="font-size:9.5px;margin-top:4px">GREY: HISTORICAL CURVES · AMBER: SNAPSHOT AT SLIDER · BRIGHT: LIVE TICKING CURVE</div>`;
    const cv = body.querySelector('[data-c="gc"]');
    const slider = body.querySelector('[data-c="slider"]');
    const spCv = body.querySelector('[data-c="spread"]');
    if (spCv && spread && spread.history && spread.history.length > 2) {
      spark(spCv, spread.history.map(h => h[1]), cssVar('--amber'));
    }
    const dateEl = body.querySelector('[data-c="date"]');
    const playBtn = body.querySelector('[data-c="play"]');
    let idx = data.history.length;      // === live (past the last snapshot)
    let playing = false, timer = null, ro3 = null;

    function draw() {
      const W = cv.clientWidth, H = cv.clientHeight;
      if (W < 60 || H < 60) return;
      const dpr = window.devicePixelRatio || 1;
      cv.width = W * dpr; cv.height = H * dpr;
      const g = cv.getContext('2d');
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      g.clearRect(0, 0, W, H);
      const AMB = cssVar('--amber', '#ff9f1a');
      const padL = 44, padR = 16, padT = 14, padB = 24;
      const pw = W - padL - padR, ph = H - padT - padB;
      const X = i => padL + (i / (data.tenors.length - 1)) * pw;
      const series = [];
      for (const h of data.history) if (h.y.every(v => v != null)) series.push(h);
      const snap = idx < data.history.length ? data.history[idx] : null;
      const all = [];
      for (const s of series) all.push(...s.y);
      all.push(...data.now.filter(v => v != null));
      let lo = Math.min(...all), hi = Math.max(...all);
      const pad = (hi - lo) * 0.12 || 0.5; lo -= pad; hi += pad;
      const Y = v => padT + (hi - v) / (hi - lo) * ph;
      // grid + y labels
      g.font = '10px ui-monospace, Menlo, monospace';
      for (let k = 0; k <= 4; k++) {
        const v = lo + (hi - lo) * k / 4, y = Y(v);
        g.strokeStyle = '#1d2126'; g.beginPath(); g.moveTo(padL, y); g.lineTo(W - padR, y); g.stroke();
        g.fillStyle = '#565b61'; g.textAlign = 'right';
        g.fillText(v.toFixed(2) + '%', padL - 6, y + 3);
      }
      // x labels
      g.textAlign = 'center';
      data.tenors.forEach((t, i) => {
        g.fillStyle = '#8b9198';
        g.fillText(t, X(i), H - 8);
      });
      // ghost history
      g.lineWidth = 1;
      for (const s of series) {
        g.strokeStyle = 'rgba(139,145,152,.16)';
        g.beginPath();
        s.y.forEach((v, i) => i ? g.lineTo(X(i), Y(v)) : g.moveTo(X(i), Y(v)));
        g.stroke();
      }
      // snapshot at playhead
      if (snap) {
        g.strokeStyle = 'rgba(255,159,26,.45)';
        g.lineWidth = 1.4;
        g.beginPath();
        snap.y.forEach((v, i) => i ? g.lineTo(X(i), Y(v)) : g.moveTo(X(i), Y(v)));
        g.stroke();
        g.lineWidth = 1;
      }
      // live curve
      if (data.now.every(v => v != null)) {
        g.strokeStyle = AMB; g.lineWidth = 2.2;
        g.beginPath();
        data.now.forEach((v, i) => i ? g.lineTo(X(i), Y(v)) : g.moveTo(X(i), Y(v)));
        g.stroke();
        g.lineWidth = 1;
        data.now.forEach((v, i) => {
          g.fillStyle = AMB;
          g.beginPath(); g.arc(X(i), Y(v), 3, 0, 7); g.fill();
          g.fillStyle = '#fff'; g.textAlign = 'center';
          g.fillText(v.toFixed(2), X(i), Y(v) - 9);
        });
      }
    }
    function sync() {
      const s = idx < data.history.length ? data.history[idx] : null;
      slider.value = Math.min(idx, data.history.length - 1);
      dateEl.textContent = s ? s.date.slice(2) : 'NOW';
      draw();
    }
    slider.addEventListener('input', () => { idx = +slider.value; playing = false; playBtn.textContent = '▶ PLAY'; clearInterval(timer); sync(); });
    playBtn.addEventListener('click', () => {
      playing = !playing;
      playBtn.textContent = playing ? '❚❚ PAUSE' : '▶ PLAY';
      clearInterval(timer);
      if (playing) {
        idx = 0;
        timer = setInterval(() => {
          idx++;
          if (idx > data.history.length) { idx = 0; }
          sync();
        }, 420);
      }
    });
    if (window.ResizeObserver) {
      ro3 = new ResizeObserver(() => draw());
      ro3.observe(cv.parentElement);
    }
    sync();
    // keep the live front dotted: refetch every 30s
    const refresh = setInterval(async () => {
      try {
        const fresh = await getCurve();
        if (!cv.isConnected) return;
        data.now = fresh.now;
        data.history = fresh.history;
        idx = Math.min(idx, data.history.length);
        sync();
      } catch { /* keep last curve */ }
    }, 30000);
    return {
      dispose() { clearInterval(timer); clearInterval(refresh); if (ro3) ro3.disconnect(); },
    };
  },
});

/* ================================================================== RV */
def('RV', {
  title: a => a.security ? `Relative Value — ${a.security}` : 'Relative Value',
  async render(body, args, panel) {
    const err = needSec('RV', args, 'RV MSFT US Equity');
    if (err) { panel.error(err.msg, err.hint); return {}; }
    const sec = args.security;
    const [q] = await getQuotes([sec]);
    if (!q) { panel.error(`UNKNOWN SECURITY: ${sec}`); return {}; }
    body.innerHTML = '<div class="loading">LOADING RV ...</div>';
    const { rows } = await getScreen();
    // peers: same sector for equities, same kind otherwise. Capped by dollar
    // volume: a giant sector (or ETF bucket) would otherwise fire hundreds of
    // parallel /api/history calls — self-DoS on the server's outbound feeds.
    const pool = rows
      .filter(r => r.kind === q.kind && (q.kind !== 'eq' || r.sector === q.sector))
      .sort((a, b) => (b.volume * b.px || 0) - (a.volume * a.px || 0))
      .slice(0, 40);
    const perfs = await Promise.all(pool.map(r =>
      getHistory(r.symbol, '1M').then(h => {
        const b = h.bars || [];
        return b.length > 5 ? (b[b.length - 1][4] / b[0][4] - 1) * 100 : null;
      }).catch(() => null)));
    const peers = pool.map((r, i) => ({ ...r, perf: perfs[i] }))
      .sort((a, b) => (b.perf ?? -999) - (a.perf ?? -999));
    body.innerHTML = `
      <div class="sec-h">RELATIVE VALUE — ${esc(q.sector.toUpperCase())} PEERS <span class="dim" style="float:right;font-weight:400">${peers.length} NAMES · 1M TOTAL RETURN · CLICK ROW FOR DES</span></div>
      <div class="formrow" style="margin-top:2px">
        <span class="des-sym">${esc(q.symbol)}</span>
        <span class="dim">${esc(q.name)}</span>
        <button class="btn" data-c="csv" style="margin-left:auto">CSV</button>
      </div>
      <table class="t"><thead><tr>
        <th>TICKER</th><th>NAME</th><th class="num">LAST</th><th class="num">%CHG</th>
        <th class="num">CAP</th><th class="num">P/E</th><th class="num">1M %</th>
      </tr></thead><tbody></tbody></table>`;
    const tbody = body.querySelector('tbody');
    const rowMap = {};
    for (const r of peers) {
      const me = r.symbol === q.symbol;
      const tr = el(`<tr${me ? ' style="outline:1px solid var(--amber-dim)"' : ''} data-sym="${esc(r.symbol)}">
        <td class="tk">${esc(r.symbol.split(' ')[0])}</td>
        <td class="nm">${esc(r.name)}${me ? ' <span class="amber">◂</span>' : ''}</td>
        <td class="num" data-c="px"></td>
        <td class="num" data-c="pc"></td>
        <td class="num">${r.cap ? fmtMoney(r.cap) : '—'}</td>
        <td class="num dim">${r.pe == null ? '—' : esc(String(r.pe))}</td>
        <td class="num ${chgCls(r.perf || 0)}">${r.perf == null ? '—' : (r.perf > 0 ? '+' : '') + Number(r.perf).toFixed(1) + '%'}</td></tr>`);
      tbody.appendChild(tr);
      rowMap[r.symbol] = tr;
      const qq = store.get(r.symbol);
      if (qq) {
        tr.querySelector('[data-c="px"]').textContent = fmtPx(qq.px, qq.dec);
        tr.querySelector('[data-c="pc"]').textContent = fmtPct(qq.pct);
        tr.querySelector('[data-c="pc"]').className = 'num ' + chgCls(qq.pct);
      }
    }
    body.querySelector('[data-c="csv"]').addEventListener('click', () =>
      downloadCSV('rv.csv', tableRows(body.querySelector('table'))));
    const paintTick = qq => {
      const tr = rowMap[qq.symbol];
      if (!tr) return;
      tr.querySelector('[data-c="px"]').textContent = fmtPx(qq.px, qq.dec);
      const pc = tr.querySelector('[data-c="pc"]');
      pc.textContent = fmtPct(qq.pct);
      pc.className = 'num ' + chgCls(qq.pct);
    };
    return {
      watch: peers.map(r => r.symbol),
      onTick(qs) { for (const qq of qs) paintTick(qq); },
    };
  },
});

/* ================================================================== STATS */
def('STATS', {
  title: () => 'Server Statistics',
  async render(body, args, panel) {
    body.innerHTML = `
      <div class="sec-h">SERVER STATS <span class="dim" style="float:right;font-weight:400">REFRESH 5S</span></div>
      <table class="kv" data-c="kv"></table>
      <div class="sec-h">DATA PROVIDERS</div>
      <div class="desc-p">CNBC batched quotes · Nasdaq daily history · Coinbase candles ·
      Frankfurter FX closes · Treasury.gov yield curve — each backs off independently on failure
      and leaves that symbol on the simulated path.</div>`;
    const kv = body.querySelector('[data-c="kv"]');
    let timer = null;
    const fmtUp = s => `${Math.floor(s / 3600)}h ${Math.floor(s % 3600 / 60)}m ${s % 60}s`;
    async function paint() {
      const s = await getStats();
      const pollAge = s.live_poll?.ts ? Math.max(0, Math.round(Date.now() / 1000 - s.live_poll.ts)) : '—';
      kv.innerHTML = `
        <tr><td class="k">UPTIME</td><td class="v">${fmtUp(s.uptime)}</td></tr>
        <tr><td class="k">TICKS SERVED</td><td class="v">${s.ticks.toLocaleString()}</td></tr>
        <tr><td class="k">API REQUESTS</td><td class="v">${s.requests.toLocaleString()}</td></tr>
        <tr><td class="k">SSE CLIENTS</td><td class="v">${s.clients}</td></tr>
        <tr><td class="k">ALERTS FIRED</td><td class="v">${s.alerts_fired}</td></tr>
        <tr><td class="k">NEWS WIRE</td><td class="v">${s.news} stories</td></tr>
        <tr><td class="k">DATA MODE</td><td class="v">${s.mode.toUpperCase()} — ${s.live} LIVE / ${s.sim} SIM of ${s.instruments}</td></tr>
        <tr><td class="k">LIVE POLL</td><td class="v">${s.live_poll.hit}/${s.live_poll.mapped} hit · ${pollAge}s ago</td></tr>
        <tr><td class="k">CACHES</td><td class="v">quotes ${s.caches.md_quote} · sim hist ${s.caches.md_hist} · live hist ${s.caches.live_hist} · eco ${s.caches.eco_events}</td></tr>`;
    }
    await paint().catch(() => { });
    timer = setInterval(() => paint().catch(() => { }), 5000);
    return { dispose() { clearInterval(timer); } };
  },
});

/* ================================================================== BOND */
def('BOND', {
  title: a => `Bond Market — ${(a.sector || 'ALL').toUpperCase()}`,
  async render(body, args, panel) {
    const A = (args && Array.isArray(args.args)) ? args.args : [];
    let sector = ['GOVT', 'CORP', 'MUNI'].includes(A[0]) ? A[0] : (A[0] === 'ALL' ? 'ALL' : '');
    if (!sector && A[0]) sector = A[0];          // pass through anything
    const labels = { GOVT: 'US TREASURIES', CORP: 'INVESTMENT-GRADE CORPORATES', MUNI: 'MUNICIPALS', ALL: 'ALL BONDS' };
    body.innerHTML = `
      <div class="sec-h">BOND MARKET — ${labels[sector.toUpperCase()] || esc(sector.toUpperCase())} <span class="dim" style="float:right;font-weight:400">PRICED OFF LIVE CURVE · CLICK ROW FOR YAS · <span class="cy" data-c="csv">CSV</span></span></div>
      <div class="chips">
        ${['GOVT', 'CORP', 'MUNI', 'ALL'].map(s => `<span class="chip ${s === sector.toUpperCase() ? 'on' : ''}" data-s="${s}">${s}</span>`).join('')}
      </div>
      <table class="t"><thead><tr>
        <th>TICKER</th><th class="num">COUPON</th><th>MATURITY</th>
        <th class="num">PRICE</th><th class="num">YLD %</th><th class="num">YLD CHG</th>
        <th class="num">MOD DUR</th><th class="num">DV01</th><th class="num">SPRD</th>
      </tr></thead><tbody></tbody></table>`;
    const tbody = body.querySelector('tbody');
    const rows = {};
    const { bonds } = await getBonds(sector);
    for (const b of bonds) {
      const tr = el(`<tr data-sym="${esc(b.symbol)}">
        <td class="tk">${esc(b.symbol.split(' ')[0])} <span class="dim">${esc(b.symbol.split(' ').slice(1).join(' '))}</span></td>
        <td class="num">${b.coupon.toFixed(3)}</td>
        <td class="tm">${esc(b.maturity)}</td>
        <td class="num" data-c="px"></td>
        <td class="num" data-c="yld" style="font-weight:700"></td>
        <td class="num" data-c="ybp"></td>
        <td class="num dim" data-c="dur"></td>
        <td class="num dim" data-c="dv01"></td>
        <td class="num dim">${b.spread_bp ? (b.spread_bp > 0 ? '+' : '') + b.spread_bp : '—'}</td></tr>`);
      tbody.appendChild(tr);
      rows[b.symbol] = tr;
      paintBond(tr, b);
    }
    function paintBond(tr, b) {
      tr.querySelector('[data-c="px"]').textContent = fmtPx(b.px, b.dec);
      const y = tr.querySelector('[data-c="yld"]');
      y.textContent = b.yld.toFixed(3);
      y.className = 'num ' + chgCls(-b.yld_chg_bp);
      const yb = tr.querySelector('[data-c="ybp"]');
      yb.textContent = (b.yld_chg_bp > 0 ? '+' : '') + b.yld_chg_bp + 'bp';
      yb.className = 'num ' + chgCls(-b.yld_chg_bp);
      tr.querySelector('[data-c="dur"]').textContent = b.mod_dur.toFixed(2);
      tr.querySelector('[data-c="dv01"]').textContent = b.dv01.toFixed(3);
    }
    body.addEventListener('click', e => {
      if (e.target.dataset.c === 'csv') downloadCSV('bonds.csv', tableRows(body.querySelector('table')));
    });
    body.querySelector('.chips').addEventListener('click', e => {
      const s = e.target.dataset.s;
      if (s) import('./commands.js').then(m => m.execute('BOND ' + s));
    });
    return {
      watch: bonds.map(b => b.symbol),
      onTick(qs) {
        for (const q of qs) if (rows[q.symbol] && q.yld != null) paintBond(rows[q.symbol], q);
      },
    };
  },
});

/* ================================================================== YAS */
def('YAS', {
  title: a => a.security ? `Yield & Spread — ${a.security}` : 'Yield & Spread Analysis',
  async render(body, args, panel) {
    const err = needSec('YAS', args, 'YAS T 4.0 08/34 Govt');
    if (err) { panel.error(err.msg, err.hint); return {}; }
    const sec = args.security;
    let a;
    try {
      a = await getBondAnalysis(sec);
    } catch {
      panel.error(`YAS: NOT A BOND — ${sec}`, 'Try a treasury: YAS T 4.0 08/34 Govt · or BOND <GO> for the market');
      return {};
    }
    body.innerHTML = `
      <div class="des-top">
        <div>
          <div class="des-name">${esc(a.name)}</div>
          <div class="des-sym">${esc(a.symbol)}</div>
          <div class="des-meta">COUPON ${a.coupon.toFixed(3)}% · MATURITY ${esc(a.maturity)} · SEMI-ANNUAL · ${a.source.toUpperCase()} CURVE</div>
        </div>
        <div style="text-align:right;margin-left:auto">
          <div class="des-px" data-c="px">${fmtPx(a.clean, 3)}</div>
          <div class="des-chg up" data-c="yld">YTM ${a.yld.toFixed(3)}%</div>
        </div>
      </div>
      <div class="cols">
        <div>
          <div class="sec-h">PRICING</div>
          <table class="kv">
            <tr><td class="k">CLEAN PRICE</td><td class="v" data-c="clean"></td></tr>
            <tr><td class="k">DIRTY PRICE</td><td class="v">${a.dirty.toFixed(3)}</td></tr>
            <tr><td class="k">ACCRUED INT</td><td class="v">${a.accrued.toFixed(3)}</td></tr>
            <tr><td class="k">YIELD TO MATURITY</td><td class="v" data-c="yld2"></td></tr>
            <tr><td class="k">CURVE SPREAD</td><td class="v">${a.spread_bp > 0 ? '+' : ''}${a.spread_bp}bp vs ${esc(a.curve)}</td></tr>
            <tr><td class="k">NEXT COUPON</td><td class="v">${esc(a.next_coupon)}</td></tr>
            <tr><td class="k">REMAINING COUPONS</td><td class="v">${a.n_coupons}</td></tr>
          </table>
          <div class="sec-h">RISK</div>
          <table class="kv">
            <tr><td class="k">MODIFIED DURATION</td><td class="v">${a.mod_dur.toFixed(3)}</td></tr>
            <tr><td class="k">MACAULAY DURATION</td><td class="v">${a.mac_dur.toFixed(3)}</td></tr>
            <tr><td class="k">DV01 (PER 100)</td><td class="v">${a.dv01.toFixed(4)}</td></tr>
            <tr><td class="k">CONVEXITY</td><td class="v">${a.convexity.toFixed(2)}</td></tr>
          </table>
        </div>
        <div>
          <div class="sec-h">PRICE / YIELD SENSITIVITY <span class="dim" style="float:right;font-weight:400">±200bp</span></div>
          <canvas data-c="sens" style="width:100%;height:170px"></canvas>
          <div class="sec-h">CASHFLOWS</div>
          <table class="t" style="font-size:10.5px"><thead><tr><th>DATE</th><th class="num">CF</th><th class="num">T(YRS)</th><th class="num">PV</th></tr></thead><tbody>
            ${a.cashflows.map(f => `<tr><td class="tm">${esc(f.date)}</td><td class="num">${f.cf.toFixed(2)}</td><td class="num dim">${f.t.toFixed(1)}</td><td class="num dim">${f.pv.toFixed(2)}</td></tr>`).join('')}
          </tbody></table>
        </div>
      </div>`;
    const g = c => body.querySelector(`[data-c="${c}"]`);
    const paint = q => {
      if (q.px != null) g('px').textContent = fmtPx(q.px, 3);
      if (q.yld != null) {
        g('yld').textContent = `YTM ${q.yld.toFixed(3)}%`;
        g('yld2').textContent = q.yld.toFixed(3) + '%';
        g('clean').textContent = fmtPx(q.px, 3);
      }
    };
    paint(store.get(sec) || {});
    // sensitivity chart: price vs yield shift, current marked
    const cv = g('sens');
    (function drawSens() {
      const W = cv.clientWidth, H = cv.clientHeight;
      if (W < 40 || H < 40) return;
      const dpr = window.devicePixelRatio || 1;
      cv.width = W * dpr; cv.height = H * dpr;
      const ctx = cv.getContext('2d');
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);
      const pts = a.sensitivity;
      let lo = Math.min(...pts.map(p => p[1])), hi = Math.max(...pts.map(p => p[1]));
      const pad = (hi - lo) * 0.1 || 1; lo -= pad; hi += pad;
      const X = bp => 34 + (bp + 200) / 400 * (W - 44);
      const Y = v => 6 + (hi - v) / (hi - lo) * (H - 22);
      ctx.font = '9px ui-monospace, Menlo, monospace';
      for (let k = 0; k <= 3; k++) {
        const y = 6 + k * (H - 22) / 3;
        ctx.strokeStyle = '#1d2126'; ctx.beginPath(); ctx.moveTo(34, y); ctx.lineTo(W - 10, y); ctx.stroke();
        ctx.fillStyle = '#565b61'; ctx.textAlign = 'right';
        ctx.fillText((hi - (hi - lo) * k / 3).toFixed(1), 30, y + 3);
      }
      ctx.textAlign = 'center';
      for (const bp of [-200, -100, 0, 100, 200]) {
        ctx.fillStyle = '#565b61';
        ctx.fillText((bp > 0 ? '+' : '') + bp, X(bp), H - 4);
      }
      ctx.strokeStyle = cssVar('--amber', '#ff9f1a'); ctx.lineWidth = 1.6; ctx.beginPath();
      pts.forEach(([bp, v], i) => i ? ctx.lineTo(X(bp), Y(v)) : ctx.moveTo(X(bp), Y(v)));
      ctx.stroke(); ctx.lineWidth = 1;
      const cur = pts.find(p => p[0] === 0);
      if (cur) {
        ctx.fillStyle = '#fff';
        ctx.beginPath(); ctx.arc(X(0), Y(cur[1]), 3, 0, 7); ctx.fill();
      }
    })();
    return {
      watch: [sec, a.curve],
      onTick(qs) { for (const q of qs) if (q.symbol === sec) paint(q); },
    };
  },
});

/* ================================================================== MMKT */
def('MMKT', {
  title: () => 'Money Markets',
  async render(body, args, panel) {
    const SYMS = ['SOFR Index', 'EFFR Index', 'USREPO Index', 'CP3M Index',
      'USIRP Index', 'USGG3M Index', 'USGG2YR Index'];
    const [qs] = await Promise.all([getQuotes(SYMS)]);
    const bySym = {};
    for (const q of qs) bySym[q.symbol] = q;
    const sofr = bySym['SOFR Index'], effr = bySym['EFFR Index'], tgt = bySym['USIRP Index'];
    const spread = sofr && effr ? sofr.px - effr.px : null;
    const simNote = !sofr ? 'OVERNIGHT FIXINGS UNAVAILABLE — TREASURY BILLS ARE REAL'
      : sofr.source === 'sim' ? 'SIMULATED RATES · LIVE TICK'
        : 'OFFICIAL NY FED DAILY FIXINGS · TREASURIES LIVE';
    body.innerHTML = `
      <div class="sec-h">MONEY MARKETS <span class="dim" style="float:right;font-weight:400">${simNote}</span></div>
      <table class="t"><thead><tr><th>RATE</th><th class="num">LAST</th><th class="num">CHG</th><th class="num">BP CHG</th></tr></thead><tbody></tbody></table>
      <div class="sec-h">POLICY GAP</div>
      <table class="kv">
        <tr><td class="k">FUNDS TARGET (UPPER)</td><td class="v">${tgt ? tgt.px.toFixed(2) + '%' : '—'}</td></tr>
        <tr><td class="k">SOFR</td><td class="v">${sofr ? sofr.px.toFixed(2) + '%' : '—'}</td></tr>
        <tr><td class="k">SOFR − EFFR SPREAD</td><td class="v ${chgCls(spread || 0)}">${spread == null ? '—' : (spread > 0 ? '+' : '') + (spread * 100).toFixed(1) + 'bp'}</td></tr>
        <tr><td class="k">3M BILL − SOFR</td><td class="v">${sofr && bySym['USGG3M Index'] ? ((bySym['USGG3M Index'].px - sofr.px) * 100).toFixed(1) + 'bp' : '—'}</td></tr>
      </table>
      <div class="desc-p">Repo and CP trading wide of SOFR signals balance-sheet pressure.
      The bill–SOFR basis goes negative around month-end and tax dates.</div>`;
    const tbody = body.querySelector('tbody');
    const rows = {};
    for (const s of SYMS) {
      const q = bySym[s];
      if (!q) continue;
      const tr = el(`<tr data-sym="${esc(s)}"><td>${esc(shortName(q))}</td>
        <td class="num" data-c="px"></td><td class="num" data-c="ch"></td><td class="num dim" data-c="bp"></td></tr>`);
      tbody.appendChild(tr);
      rows[s] = tr;
      paint(tr, q);
    }
    function paint(tr, q) {
      tr.querySelector('[data-c="px"]').textContent = q.px.toFixed(3) + '%';
      tr.querySelector('[data-c="ch"]').textContent = (q.chg > 0 ? '+' : '') + q.chg.toFixed(3);
      tr.querySelector('[data-c="ch"]').className = 'num ' + chgCls(q.chg);
      tr.querySelector('[data-c="bp"]').textContent = (q.chg * 100 > 0 ? '+' : '') + (q.chg * 100).toFixed(1);
    }
    return {
      watch: SYMS,
      onTick(qs) { for (const q of qs) if (rows[q.symbol]) paint(rows[q.symbol], q); },
    };
  },
});

/* ================================================================== MTGE */
def('MTGE', {
  title: () => 'MBS Coupon Ladder',
  async render(body, args, panel) {
    body.innerHTML = '<div class="loading">LOADING MTGE ...</div>';
    const data = await getMtge();
    body.innerHTML = `
      <div class="sec-h">MBS COUPON LADDER — 30Y TBA <span class="dim" style="float:right;font-weight:400">VS ${esc(data.curve)} @ <span data-c="cpx">${fix2(data.curve_px)}</span>% · <span class="cy" data-c="csv">CSV</span></span></div>
      <table class="t"><thead><tr>
        <th class="num">COUPON</th><th class="num">PRICE</th><th class="num">YLD</th>
        <th class="num">MOD DUR</th><th class="num">CONVEXITY</th><th class="num">CPR %</th>
      </tr></thead><tbody></tbody></table>
      <div class="desc-p">${esc(data.note)}. Note convexity turning negative for
      coupons priced near or above par — that is the prepayment option the
      homeowner holds against the investor.</div>`;
    const tbody = body.querySelector('tbody');
    const rows = {};
    for (const r of data.rows) {
      const tr = el(`<tr>
        <td class="num tk">${r.coupon.toFixed(1)}</td>
        <td class="num" data-c="px">${r.px.toFixed(2)}</td>
        <td class="num" data-c="yld">${r.yld.toFixed(2)}</td>
        <td class="num dim" data-c="dur">${r.mod_dur.toFixed(2)}</td>
        <td class="num ${r.convexity < 0 ? 'dn' : 'up'}" data-c="cv">${r.convexity.toFixed(1)}</td>
        <td class="num dim" data-c="cpr">${r.cpr.toFixed(0)}</td></tr>`);
      tbody.appendChild(tr);
      rows[r.coupon] = tr;
    }
    body.addEventListener('click', e => {
      if (e.target.dataset.c === 'csv') downloadCSV('mtge.csv', tableRows(body.querySelector('table')));
    });
    let last = 0;
    async function refresh() {
      const now = Date.now();
      if (now - last < 5000) return;          // max once / 5s — ticks only trigger
      last = now;
      try {
        const fresh = await getMtge();
        const cpx = body.querySelector('[data-c="cpx"]');
        if (cpx) cpx.textContent = fix2(fresh.curve_px);
        for (const r of fresh.rows) {
          const tr = rows[r.coupon];
          if (!tr) continue;
          tr.querySelector('[data-c="px"]').textContent = r.px.toFixed(2);
          tr.querySelector('[data-c="yld"]').textContent = r.yld.toFixed(2);
          tr.querySelector('[data-c="dur"]').textContent = r.mod_dur.toFixed(2);
          const cv = tr.querySelector('[data-c="cv"]');
          cv.textContent = r.convexity.toFixed(1);
          cv.className = `num ${r.convexity < 0 ? 'dn' : 'up'}`;
          tr.querySelector('[data-c="cpr"]').textContent = r.cpr.toFixed(0);
        }
      } catch { /* keep the last ladder */ }
    }
    return {
      watch: ['USGG10YR Index'],
      onTick() { refresh(); },                 // ladder re-prices as the 10Y moves
    };
  },
});

/* ================================================================== WIRP */
def('WIRP', {
  title: () => 'World Interest Rate Probabilities',
  async render(body, args, panel) {
    body.innerHTML = '<div class="loading">LOADING WIRP ...</div>';
    const data = await getWirp();
    body.innerHTML = `
      <div class="sec-h">POLICY PATH PROBABILITIES <span class="dim" style="float:right;font-weight:400" data-c="whead">SOFR ${fix2(data.current)}% · 3M ${fix2(data.u3)}% · ${data.note.toUpperCase()}</span></div>
      <table class="t"><thead><tr>
        <th>BANK</th><th>MEETING</th><th class="num">DAYS</th><th class="num">IMPLIED %</th>
        <th class="num">HOLD</th><th class="num">CUT 25</th><th class="num">HIKE 25</th><th class="num">CUM CUTS</th>
      </tr></thead><tbody></tbody></table>
      <div class="desc-p">Odds come from the gap between the overnight rate and where the
      front of the curve implies it will be by each meeting — 25bp bins, no hikes priced
      unless the curve inverts the path.</div>`;
    const tbody = body.querySelector('tbody');
    const paint = (data) => {
      tbody.innerHTML = '';
      for (const m of data.meetings) {
        tbody.appendChild(el(`<tr>
          <td class="tk">${esc(m.bank)}</td>
          <td class="tm">${esc(m.date)}</td>
          <td class="num dim">${m.days}</td>
          <td class="num">${fix2(m.implied)}</td>
          <td class="num">${odds(m.p_hold)}</td>
          <td class="num up">${odds(m.p_cut25)}</td>
          <td class="num dn">${odds(m.p_hike)}</td>
          <td class="num dim">${fix2(m.cum_cuts)}</td></tr>`));
      }
    };
    paint(data);
    let last = 0;
    async function refresh() {
      const now = Date.now();
      if (now - last < 5000) return;
      last = now;
      try {
        const fresh = await getWirp();
        paint(fresh);
        const head = body.querySelector('[data-c="whead"]');
        if (head) head.textContent = `SOFR ${fix2(fresh.current)}% · 3M ${fix2(fresh.u3)}% · ${fresh.note.toUpperCase()}`;
      } catch { /* keep the last odds */ }
    }
    return {
      watch: ['SOFR Index', 'USGG3M Index', 'USGG2YR Index'],
      onTick() { refresh(); },                 // odds reprice as the front curve moves
    };
  },
});

/* ================================================================== EE / FA */
function fundApp(mode) {
  return async function (body, args, panel) {
    const err = needSec(mode, args, `${mode} AAPL US Equity`);
    if (err) { panel.error(err.msg, err.hint); return {}; }
    const sec = args.security;
    body.innerHTML = '<div class="loading">LOADING ' + mode + ' ...</div>';
    let f;
    try {
      f = await getFund(sec);
    } catch (e) {
      panel.error(`${mode}: ${e.message || 'NO AS-FILED FUNDAMENTALS'}`,
        'Reads SEC XBRL 10-K/10-Q data — US operating companies only, e.g. FA AAPL US Equity');
      return {};
    }
    const usd = v => v == null ? '—'
      : Math.abs(v) >= 1e12 ? '$' + (v / 1e12).toFixed(2) + 'T'
      : Math.abs(v) >= 1e9 ? '$' + (v / 1e9).toFixed(1) + 'B'
      : '$' + Math.round(v / 1e6) + 'M';
    if (mode === 'EE') {
      // as-filed quarterly EPS — real history, no consensus estimates
      const qs = (f.quarters || []).slice().reverse();
      body.innerHTML = `
        <div class="des-top"><div>
          <div class="des-name">${esc(f.name)}</div>
          <div class="des-meta">EARNINGS HISTORY — AS-FILED SEC XBRL (10-Q/10-K)</div>
        </div></div>
        <table class="t"><thead><tr><th>QUARTER END</th><th class="num">DILUTED EPS</th><th class="num">REVENUE</th></tr></thead><tbody>
          ${qs.map(q => `<tr><td class="tk">${esc(q.end)}</td>
            <td class="num">${q.eps == null ? '—' : '$' + q.eps.toFixed(2)}</td>
            <td class="num dim">${usd(q.revenue)}</td></tr>`).join('')
          || '<tr><td colspan="3" class="dim">NO QUARTERLY FILINGS FOUND</td></tr>'}
        </tbody></table>
        <div class="desc-p">As-reported diluted EPS and revenue, straight from each 10-Q —
        the filing trail itself. Forward consensus estimates need paid analyst data and are
        deliberately not shown; everything here is already on the record.</div>`;
      return {};
    }
    // FA: multi-year as-filed statements + live-price comps
    const yrs = f.years || [];
    body.innerHTML = `
      <div class="des-top"><div>
        <div class="des-name">${esc(f.name)}</div>
        <div class="des-meta">AS-FILED SEC XBRL · ${yrs.length ? 'FY' + esc(String(yrs[0])) + '–FY' + esc(String(yrs[yrs.length - 1])) : ''} · SHARES OUT ${f.shares_out ? fmtVol(f.shares_out) : '—'}</div>
      </div>
      <button class="btn" data-c="csv" style="margin-left:auto">CSV</button></div>
      <table class="t"><thead><tr><th>METRIC</th>${yrs.map(y => `<th class="num">${f.quarterly_fallback ? 'Q·' + esc(y) : 'FY' + esc(y)}</th>`).join('')}</tr></thead><tbody>
        ${(f.rows || []).map(r => `<tr><td class="tk">${esc(r.label)}</td>
          ${r.vals.map(v => `<td class="num">${r.fmt === 'eps'
            ? (v == null ? '—' : '$' + Number(v).toFixed(2))
            : (v == null ? '—' : usd(v))}</td>`).join('')}</tr>`).join('')}
      </tbody></table>
      <div class="sec-h" style="margin-top:12px">COMPS — LIVE MARKET CAP × LATEST AS-FILED FY <span class="dim" style="font-weight:400">(sector peers · multiples computed, never sourced)</span></div>
      <table class="t"><thead><tr>
        <th>TICKER</th><th>COMPANY</th><th>FY</th><th class="num">MKT CAP</th>
        <th class="num">P/E</th><th class="num">P/S</th><th class="num">P/B</th><th class="num">DEBT/EQ</th>
      </tr></thead><tbody>
        ${(f.comps || []).map(c => `<tr>
          <td class="tk"><span class="cy" data-cmd="DES ${esc(c.ticker)} US Equity">${esc(c.ticker)}</span></td>
          <td class="tm">${esc(String(c.name).slice(0, 30))}</td><td class="tm dim">${esc(c.fy)}</td>
          <td class="num">${usd(c.mktcap)}</td>
          <td class="num">${c.pe == null ? '—' : c.pe.toFixed(1) + 'x'}</td>
          <td class="num">${c.ps == null ? '—' : c.ps.toFixed(1) + 'x'}</td>
          <td class="num">${c.pb == null ? '—' : c.pb.toFixed(1) + 'x'}</td>
          <td class="num dim">${c.de == null ? '—' : c.de.toFixed(2)}</td></tr>`).join('')}
      </tbody></table>
      <div class="desc-p">${esc(f.note || '')}. Blank cells mean the issuer never tagged that
      concept — blanks are honest, not gaps in a vendor's coverage.</div>`;
    body.addEventListener('click', e => {
      if (e.target.dataset.c === 'csv') downloadCSV('fa.csv', tableRows(body.querySelector('table')));
    });
    return {};
  };
}
def('EE', { title: a => a.security ? `Earnings History — ${a.security}` : 'Earnings History (as-filed)', render: fundApp('EE') });
def('FA', { title: a => a.security ? `Financial Analysis — ${a.security}` : 'Financial Analysis', render: fundApp('FA') });

/* ================================================================== G2 */
def('G2', {
  title: a => a.security ? `Comparative — ${a.security}` : 'Comparative Chart',
  async render(body, args, panel) {
    const A = (args && Array.isArray(args.args)) ? args.args : [];
    if (A.length < 2) {
      panel.error('G2: PICK TWO SECURITIES', 'e.g. G2 AAPL MSFT · G2 SPX EURUSD · G2 NVDA GC1');
      return {};
    }
    const res = await Promise.all(A.slice(0, 2).map(t => resolve(t)));
    if (!res[0].length || !res[1].length) {
      panel.error(`G2: UNKNOWN SECURITY — ${!res[0].length ? A[0] : A[1]}`);
      return {};
    }
    const symA = res[0][0].symbol, symB = res[1][0].symbol;
    if (symA === symB) { panel.error('G2: PICK TWO DIFFERENT SECURITIES'); return {}; }
    body.innerHTML = `
      <div class="sec-h">COMPARATIVE PERFORMANCE — 1Y, REBASED TO 100 <span class="dim" style="float:right;font-weight:400">CLICK HEADER ROW FOR DES</span></div>
      <div class="formrow" style="margin-top:2px">
        <span class="tk" data-sym="${esc(symA)}">${esc(symA.split(' ')[0])}</span>
        <span class="tk" data-sym="${esc(symB)}">${esc(symB.split(' ')[0])}</span>
        <span class="dim" data-c="rel" style="margin-left:auto"></span>
      </div>
      <div class="chart-c" style="position:relative;height:calc(100% - 60px);min-height:240px"><canvas data-c="cmp"></canvas></div>`;
    const [hA, hB] = await Promise.all([getHistory(symA, '1Y'), getHistory(symB, '1Y')]);
    const [cA, cB] = alignCloses([hA.bars, hB.bars]);
    if (cA.length < 10) { panel.error('G2: NOT ENOUGH HISTORY'); return {}; }
    const reb = arr => { const b = arr[0] || 1; return arr.map(v => v / b * 100); };
    const aA = reb(cA);
    const aB = reb(cB);
    const cv = body.querySelector('[data-c="cmp"]');
    compare(cv, aA, aB, [symA.split(' ')[0], symB.split(' ')[0]], 1);
    const rel = body.querySelector('[data-c="rel"]');
    const ra = aA[aA.length - 1] - 100, rb = aB[aB.length - 1] - 100;
    rel.innerHTML = `1Y: <b class="${chgCls(ra)}">${(ra > 0 ? '+' : '') + ra.toFixed(1)}%</b> vs <b class="${chgCls(rb)}">${(rb > 0 ? '+' : '') + rb.toFixed(1)}%</b> · SPREAD <b>${(ra - rb > 0 ? '+' : '') + (ra - rb).toFixed(1)}pt</b>`;
    return { watch: [symA, symB] };
  },
});

/* ================================================================== MAP */
const MAP_POINTS = [
  ['INDU Index', 40.7, -74.0], ['SPX Index', 40.7, -74.0], ['CCMP Index', 37.3, -122.0],
  ['TSX Index', 43.6, -79.4], ['IBOV Index', -23.5, -46.6], ['MEXBOL Index', 19.4, -99.1],
  ['UKX Index', 51.5, -0.1], ['DAX Index', 50.1, 8.7], ['CAC Index', 48.9, 2.3],
  ['SMI Index', 47.4, 8.5], ['NKY Index', 35.7, 139.7], ['HSI Index', 22.3, 114.2],
  ['SHCOMP Index', 31.2, 121.5], ['KOSPI Index', 37.6, 127.0], ['TWSE Index', 25.0, 121.5],
  ['SENSEX Index', 19.1, 72.9], ['AS51 Index', -33.9, 151.2],
];
def('MAP', {
  title: () => 'World Markets Map',
  async render(body, args, panel) {
    body.innerHTML = `
      <div class="sec-h">WORLD MARKETS <span class="dim" style="float:right;font-weight:400">BUBBLE = %CHG · CLICK FOR DES</span></div>
      <div class="mapwrap"><canvas data-c="map"></canvas></div>`;
    const cv = body.querySelector('[data-c="map"]');
    const syms = MAP_POINTS.map(p => p[0]);
    await getQuotes(syms);
    const bySym = {};
    for (const s of syms) bySym[s] = store.get(s);
    let ro4 = null;
    function draw() {
      const W = cv.clientWidth, H = cv.clientHeight;
      if (W < 60 || H < 40) return;
      const dpr = window.devicePixelRatio || 1;
      cv.width = W * dpr; cv.height = H * dpr;
      const g = cv.getContext('2d');
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      g.clearRect(0, 0, W, H);
      const AMB = cssVar('--amber', '#ff9f1a');
      // equirectangular projection, lat 62N..56S, lon 172W..172E
      const X = lon => (lon + 172) / 344 * W;
      const Y = lat => (62 - lat) / 118 * H;
      // graticule
      g.strokeStyle = 'rgba(35,38,44,.8)';
      g.font = '9px ui-monospace, Menlo, monospace';
      for (let lat = 60; lat >= -60; lat -= 30) {
        g.beginPath(); g.moveTo(0, Y(lat)); g.lineTo(W, Y(lat)); g.stroke();
        g.fillStyle = '#3a3e44'; g.textAlign = 'left';
        g.fillText(Math.abs(lat) + (lat > 0 ? 'N' : lat < 0 ? 'S' : ''), 4, Y(lat) - 4);
      }
      for (let lon = -150; lon <= 150; lon += 30) {
        g.beginPath(); g.moveTo(X(lon), 0); g.lineTo(X(lon), H); g.stroke();
      }
      const rects = [];
      for (const [sym, lat, lon] of MAP_POINTS) {
        const q = bySym[sym];
        if (!q) continue;
        const m = Math.min(Math.abs(q.pct) / 2.5, 1);
        const r = 7 + m * 16;
        const x = X(lon), y = Y(lat);
        const col = q.pct >= 0 ? `rgba(18,208,106,${0.25 + m * 0.55})` : `rgba(255,69,58,${0.25 + m * 0.55})`;
        g.beginPath(); g.arc(x, y, r, 0, 7); g.fillStyle = col; g.fill();
        g.strokeStyle = q.pct >= 0 ? '#12d06a' : '#ff453a'; g.lineWidth = 1; g.stroke();
        g.fillStyle = '#fff'; g.textAlign = 'center';
        g.fillText(q.symbol.split(' ')[0], x, y - r - 5);
        g.fillStyle = 'rgba(255,255,255,.85)';
        g.fillText((q.pct > 0 ? '+' : '') + q.pct.toFixed(2) + '%', x, y + r + 11);
        rects.push({ x: x - r, y: y - r, w: r * 2, h: r * 2, sym });
      }
      cv._rects = rects;
    }
    draw();
    if (window.ResizeObserver) {
      ro4 = new ResizeObserver(draw);
      ro4.observe(body.querySelector('.mapwrap'));
    }
    cv.addEventListener('mousemove', e => {
      const b = cv.getBoundingClientRect();
      const hit = (cv._rects || []).find(r => e.clientX - b.left >= r.x && e.clientX - b.left <= r.x + r.w
        && e.clientY - b.top >= r.y && e.clientY - b.top <= r.y + r.h);
      cv.style.cursor = hit ? 'pointer' : 'default';
      if (hit) cv.dataset.sym = hit.sym; else delete cv.dataset.sym;
    });
    cv.addEventListener('mouseleave', () => { delete cv.dataset.sym; });
    return {
      watch: syms,
      onTick(qs) {
        for (const q of qs) if (bySym[q.symbol]) bySym[q.symbol] = q;
        draw();
      },
      dispose() { if (ro4) ro4.disconnect(); },
    };
  },
});

/* ================================================================== SCEN / RCL */
def('SCEN', {
  title: () => 'Save Workspace — SCEN <1-9>',
  async render(body) {
    body.innerHTML = `<div class="sec-h">WORKSPACE SLOTS</div>
      <div class="desc-p">Type <b>SCEN &lt;1-9&gt;</b> &lt;GO&gt; to save the current panel layout and
      functions into that slot. Recall with <b>RCL &lt;slot&gt;</b>. Slot 0 is the auto-saved
      session that restores on reload.</div>`;
    const occupied = [];
    for (let i = 1; i <= 9; i++) if (loadScene(i)) occupied.push(i);
    if (occupied.length) {
      body.innerHTML += `<div class="desc-p">Occupied slots: <b>${occupied.join(', ')}</b></div>`;
    }
    return {};
  },
});
def('RCL', {
  title: () => 'Recall Workspace — RCL <0-9>',
  async render(body) {
    body.innerHTML = `<div class="sec-h">WORKSPACE SLOTS</div>
      <div class="desc-p">Type <b>RCL &lt;0-9&gt;</b> &lt;GO&gt; to recall a saved workspace
      (0 = the auto-saved session). Save first with <b>SCEN &lt;1-9&gt;</b>.</div>`;
    return {};
  },
});

/* ================================================================== SECT */
def('SECT', {
  title: a => {
    const raw = a.security || (a.args && a.args.join(' ')) || 'INDEX';
    return `Sector Board — ${raw.toUpperCase()}`;
  },
  async render(body, args, panel) {
    const A = (args && Array.isArray(args.args)) ? args.args : [];
    const key = (args.security || A.join(' ') || 'INDEX').trim().toUpperCase();
    const KIND = { INDEX: 'idx', COMMODITY: 'cmd', CURRENCY: 'fx' };
    const kind = KIND[key];
    const CHIPS = ['PREFERRED STOCK', 'ETF', 'COMMODITY', 'INDEX', 'ENERGY', 'TECHNOLOGY', 'FINANCIALS'];
    body.innerHTML = `
      <div class="sec-h">SECTOR BOARD — ${esc(key)} <span class="dim" style="float:right;font-weight:400">SORTED BY %CHG · CLICK ROW FOR DES · <span class="cy" data-c="csv">CSV</span></span></div>
      <div class="chips">
        ${CHIPS.map(c => `<span class="chip ${c === key ? 'on' : ''}" data-s="${esc(c)}">${esc(c)}</span>`).join('')}
      </div>
      <table class="t"><thead><tr>
        <th>TICKER</th><th>NAME</th>
        <th class="num sortable" data-s="px">LAST</th>
        <th class="num sortable on" data-s="pct">%CHG</th>
        <th class="num sortable" data-s="high">HIGH</th>
        <th class="num sortable" data-s="low">LOW</th>
        <th class="num sortable" data-s="volume">VOLUME</th>
        <th class="num sortable" data-s="cap">MKT CAP</th>
      </tr></thead><tbody></tbody></table>`;
    const { rows } = await getScreen();
    let st = { sort: 'pct', dir: -1 };
    const tbody = body.querySelector('tbody');
    const cells = {};
    const paint = () => {
      let list = rows.filter(r => (kind ? r.kind === kind : r.sector.toUpperCase() === key));
      list = list.slice().sort((x, y) => {
        const va = x[st.sort] ?? -Infinity, vb = y[st.sort] ?? -Infinity;
        return (va < vb ? -1 : va > vb ? 1 : 0) * st.dir;
      });
      tbody.innerHTML = '';
      for (const k of Object.keys(cells)) delete cells[k];
      for (const r of list) {
        const tr = el(`<tr data-sym="${esc(r.symbol)}">
          <td class="tk">${esc(r.symbol.split(' ')[0])}</td>
          <td class="nm">${esc(r.name)}</td>
          <td class="num" data-c="px"></td>
          <td class="num" data-c="pc"></td>
          <td class="num dim">${fmtPx(r.high ?? r.px, 2)}</td>
          <td class="num dim">${fmtPx(r.low ?? r.px, 2)}</td>
          <td class="num dim">${fmtVol(r.volume)}</td>
          <td class="num dim">${r.cap ? fmtMoney(r.cap) : '—'}</td></tr>`);
        tbody.appendChild(tr);
        paintRow(tr, r);
        cells[r.symbol] = tr;
      }
      if (!list.length) tbody.innerHTML = `<tr><td colspan="8" class="dim" style="padding:14px">NO LIVE QUOTES IN ${esc(key)} — INSTRUMENTS WITHOUT A REAL FEED ARE HIDDEN IN LIVE-ONLY MODE</td></tr>`;
    };
    function paintRow(tr, r) {
      const qq = store.get(r.symbol) || r;
      tr.querySelector('[data-c="px"]').textContent = fmtPx(qq.px, qq.dec ?? 2);
      const pc = tr.querySelector('[data-c="pc"]');
      pc.textContent = fmtPct(qq.pct);
      pc.className = 'num ' + chgCls(qq.pct);
    }
    paint();
    body.querySelectorAll('th.sortable').forEach(th => th.addEventListener('click', () => {
      const k = th.dataset.s;
      st.dir = (st.sort === k) ? -st.dir : -1;
      st.sort = k;
      paint();
    }));
    body.querySelector('.chips').addEventListener('click', e => {
      const s = e.target.dataset.s;
      if (s) import('./commands.js').then(m => m.execute('SECT ' + s));
    });
    body.addEventListener('click', e => {
      if (e.target.dataset.c === 'csv') downloadCSV(`sector_${key.toLowerCase().replace(/\s+/g, '_')}.csv`, tableRows(body.querySelector('table')));
    });
    const visible = () => Object.keys(cells);
    return {
      watch: visible(),
      onTick(qs) {
        for (const q of qs) if (cells[q.symbol]) paintRow(cells[q.symbol], q);
      },
    };
  },
});

/* ================================================================== WHLS */
def('WHLS', {
  title: a => a && a.fund ? `Whale Watch — ${a.fund}` : 'Whale Watch — SEC 13F',
  async render(body, args, panel) {
    body.innerHTML = '<div class="loading">LOADING WHLS ...</div>';
    const fmtB = v => v >= 1e9 ? '$' + (v / 1e9).toFixed(2) + 'B' : '$' + (v / 1e6).toFixed(0) + 'M';
    const fmtSh = v => {
      const s = v < 0 ? '-' : '';
      const a = Math.abs(v);
      return s + (a >= 1e9 ? (a / 1e9).toFixed(2) + 'B' : a >= 1e6 ? (a / 1e6).toFixed(2) + 'M'
        : a >= 1e3 ? (a / 1e3).toFixed(1) + 'K' : String(a));
    };
    const TAG_CLS = { NEW: 'up', ADDED: 'up', TRIMMED: 'dn', EXITED: 'dn' };
    const A = (args && Array.isArray(args.args)) ? args.args : [];
    let sel = String((args && args.fund) || A[0] || '').toUpperCase();

    const list = await getWhales();
    if (!sel) sel = 'BERKSHIRE';
    if (!list.funds.some(f => f.fund === sel)) sel = 'BERKSHIRE';

    function chips() {
      return `<div class="chips">${list.funds.map(f =>
        `<span class="chip ${f.fund === sel ? 'on' : ''}" data-f="${esc(f.fund)}">${esc(f.name)}</span>`).join('')}</div>`;
    }

    // quarter-end the holders reported; a range when their latest filings differ
    const asOf = keys => {
      const ps = list.funds.filter(f => keys.includes(f.fund) && f.period).map(f => f.period).sort();
      if (!ps.length) return '—';
      return ps[0] === ps[ps.length - 1] ? ps[0] : `${ps[0]} – ${ps[ps.length - 1]}`;
    };

    let view = 'FUND';
    async function drawOlap() {
      const src = body.querySelector('[data-c="src"]');
      if (src) src.textContent = 'BUILDING OVERLAP ...';
      const d = await getWhaleOverlap().catch(() => null);
      if (!d) { if (src) src.textContent = 'FEED UNREACHABLE — HIT ↻ TO RETRY'; return; }
      if (d.scanning) {
        if (src) src.textContent = 'FIRST OVERLAP BUILD IN PROGRESS — RETRY IN A MINUTE';
        return;
      }
      if (src) src.textContent = `${d.stocks} STOCKS · ${d.funds_used}/${d.funds_scanned} FUNDS · BUILT ${d.updated}`;
      const note = body.querySelector('[data-c="onote"]');
      if (note) note.textContent = d.note;
      const maxV = Math.max(...(d.rows || []).map(r => r.value), 1);
      const tb = body.querySelector('[data-c="olap"]');
      if (tb) {
        tb.innerHTML = '';
        for (const r of (d.rows || []).slice(0, 150)) {
          const barW = Math.max(4, Math.round(100 * r.value / maxV));
          tb.appendChild(el(`<tr>
            <td class="tk"><span class="cy" data-sym="${esc(r.ticker)} US Equity">${esc(r.ticker)}</span></td>
            <td class="tm dim">${esc(String(r.issuer).slice(0, 34))}</td>
            <td class="num ${r.n >= 3 ? 'up' : ''}">${r.n}</td>
            <td class="tm">${r.funds.map(k => `<span class="chip" data-jump="${esc(k)}" style="padding:0 4px;font-size:9px">${esc(k)}</span>`).join(' ')}</td>
            <td class="num">${fmtB(r.value)}
              <div style="height:4px;background:var(--amber);opacity:.55;width:${barW}%"></div></td>
            <td class="tm dim">${esc(asOf(r.funds))}</td></tr>`));
        }
      }
    }
    function setView(v) {
      view = v;
      $$('[data-view]', body).forEach(x => x.classList.toggle('on', x.dataset.view === v));
      body.querySelector('[data-c="fundview"]').hidden = v !== 'FUND';
      body.querySelector('[data-c="olapview"]').hidden = v !== 'OVERLAP';
      if (v === 'FUND') draw().catch(() => { });
      else drawOlap().catch(() => { });
    }
    async function draw() {
      const chipsEl = body.querySelector('[data-c="fundview"] .chips');
      if (chipsEl) chipsEl.outerHTML = chips();
      const fund = list.funds.find(f => f.fund === sel);
      const src = body.querySelector('[data-c="src"]');
      if (src) src.textContent = `LOADING ${sel} ...`;
      let d;
      try {
        d = await getWhale(sel);
      } catch {
        if (src) src.textContent = `${sel}: FILING FETCH FAILED — HIT ↻ TO RETRY`;
        return;
      }
      if (src) src.textContent = d.error ? `${sel}: ${d.error} — HIT ↻ TO RETRY` : `${fmtB(d.total_value || 0)} BOOK · ${d.n_positions || 0} POSITIONS · ${d.period || ''}`;
      const meta = body.querySelector('[data-c="meta"]');
      const filingHref = safeHref(d.filing_url);
      if (meta) meta.innerHTML = `
        <span class="ns">${esc(d.name || '')}</span> · FILED ${esc(d.filed || '—')}
        · PERIOD ${esc(d.period || '—')}
        ${filingHref ? ` · <a class="amber" href="${filingHref}" target="_blank" rel="noopener noreferrer">SEC FILING</a>` : ''}`;

      const posBody = body.querySelector('[data-c="pos"]');
      if (posBody) {
        posBody.innerHTML = '';
        for (const p of (d.positions || [])) {
          const pct = d.total_value ? (100 * Number(p.value) / Number(d.total_value)) : 0;
          const pctTxt = Number.isFinite(pct) ? pct.toFixed(1) + '%' : '—';
          posBody.appendChild(el(`<tr>
            <td class="tk">${esc(p.issuer)}</td><td class="tm dim">${esc(p.class)}</td>
            <td class="num">${fmtSh(p.shares)}</td><td class="num">${fmtB(p.value)}</td>
            <td class="num dim">${pctTxt}</td>
            <td class="tm dim">${esc(d.period || '—')}</td></tr>`));
        }
      }
      const actBody = body.querySelector('[data-c="act"]');
      const actHead = body.querySelector('[data-c="acthead"]');
      if (actBody && actHead) {
        actBody.innerHTML = '';
        const has = (d.activity || []).length;
        actHead.textContent = has
          ? `ACTIVITY VS ${esc(d.prior_period || 'PRIOR QTR')} — ${d.n_new || 0} NEW · ${d.n_added || 0} ADDED · ${d.n_trimmed || 0} TRIMMED · ${d.n_exited || 0} EXITED`
          : 'ACTIVITY VS PRIOR QTR';
        for (const a of (d.activity || [])) {
          const dl = a.tag === 'NEW' ? 'opens' : a.tag === 'EXITED' ? 'closed'
            : `${a.delta > 0 ? '+' : ''}${fmtSh(a.delta)} sh`;
          const pctTxt = Number.isFinite(a.pct) ? (a.pct > 0 ? '+' : '') + a.pct.toFixed(1) + '%' : '—';
          actBody.appendChild(el(`<tr>
            <td class="tm ${TAG_CLS[a.tag] || ''}">${esc(a.tag)}</td>
            <td class="tk">${esc(a.issuer)}</td><td class="tm dim">${esc(a.class)}</td>
            <td class="num">${esc(dl)}</td>
            <td class="num dim">${pctTxt}</td>
            <td class="num">${fmtB(a.value || a.prev_value)}</td>
            <td class="tm dim">${esc(d.period || '—')}</td></tr>`));
        }
        if (!has) actBody.appendChild(el('<tr><td colspan="7" class="dim">NO SECOND-NEWEST FILING — DIFF NEEDS TWO QUARTERS</td></tr>'));
      }
    }

    body.innerHTML = `
      <div class="sec-h">WHALE WATCH — SEC 13F-HR INSTITUTIONAL FILINGS
        <span class="src-tag live" data-c="src" style="float:right"></span></div>
      <div class="chips">
        <span class="chip on" data-view="FUND">FUND VIEW</span>
        <span class="chip" data-view="OVERLAP">OVERLAP</span>
      </div>
      <div data-c="fundview">
        <div class="desc-p dim" data-c="meta" style="margin:0 0 6px">…</div>
        ${chips()}
        <table class="t"><thead><tr>
          <th>ISSUER</th><th>CLASS</th><th class="num">SHARES</th><th class="num">VALUE</th><th class="num">%BOOK</th><th>AS OF</th>
        </tr></thead><tbody data-c="pos"></tbody></table>
        <div class="sec-h" style="margin-top:10px"><span data-c="acthead">ACTIVITY VS PRIOR QTR</span></div>
        <table class="t"><thead><tr>
          <th>MOVE</th><th>ISSUER</th><th>CLASS</th><th class="num">CHANGE</th><th class="num">Δ%</th><th class="num">VALUE</th><th>AS OF</th>
        </tr></thead><tbody data-c="act"></tbody></table>
      </div>
      <div data-c="olapview" hidden>
        <div class="desc-p dim" data-c="onote" style="margin:0 0 6px"></div>
        <table class="t"><thead><tr>
          <th>TICKER</th><th>ISSUER</th><th class="num">FUNDS</th><th>WHO HOLDS IT</th><th class="num">TOTAL 13F VALUE</th><th>AS OF</th>
        </tr></thead><tbody data-c="olap"></tbody></table>
        <div class="desc-p">Sorted by how many tracked funds hold the name — the top rows are
        the consensus whale trades. Click a fund tag to open that fund's book, a ticker to
        chart it. Each fund's positions are its own latest 13F quarter, so periods can differ.</div>
      </div>
      <div class="desc-p">Read straight from EDGAR filings: 13F shows quarter-end long-equity
      holdings, filed about 45 days later. AS OF is that quarter-end: filings do not say on which
      day a trade was made. MOVE tags compare this quarter's info table with the
      fund's previous one — NEW opens, ADDED/TRIMMED share-count changes, EXITED closes.
      A link to the raw filing is above for verification.</div>`;

    body.addEventListener('click', e => {
      const vch = e.target.closest('.chip[data-view]');
      if (vch && vch.dataset.view !== view) { setView(vch.dataset.view); return; }
      const jump = e.target.closest('.chip[data-jump]');
      if (jump) {
        sel = jump.dataset.jump;
        const p = panel;
        p.args = p.args || {};
        p.args.fund = sel;
        setView('FUND');
        return;
      }
      const ch = e.target.closest('.chip[data-f]');
      if (ch && ch.dataset.f !== sel && view === 'FUND') {
        sel = ch.dataset.f;
        const p = panel;
        p.args = p.args || {};
        p.args.fund = sel;
        draw();
      }
    });
    await draw();
    return { fund: sel };
  },
});

/* ================================================================== CONG */
def('CONG', {
  title: a => a && a.who ? `Congress — ${a.who}` : 'Congress Trades — STOCK Act',
  async render(body, args, panel) {
    body.innerHTML = '<div class="loading">LOADING CONG ...</div>';
    const fmtB = v => v >= 1e9 ? '$' + (v / 1e9).toFixed(2) + 'B' : v >= 1e6 ? '$' + (v / 1e6).toFixed(1) + 'M' : '$' + (v / 1e3).toFixed(0) + 'K';
    const A = (args && Array.isArray(args.args)) ? args.args : [];
    let who = String((args && args.who) || A[0] || '').toUpperCase();
    let filter = who ? 'WHO' : 'ALL';
    const NAMES = ['PELOSI', 'GREENE', 'KHANNA', 'GOTTHEIMER', 'MCCAUL'];

    const chips = () => `<div class="chips">
      <span class="chip ${filter === 'ALL' ? 'on' : ''}" data-f="ALL">ALL</span>
      <span class="chip ${filter === 'BUYS' ? 'on' : ''}" data-f="BUYS">BUYS</span>
      ${NAMES.map(n => `<span class="chip ${filter === 'WHO' && who === n ? 'on' : ''}" data-w="${n}">${n}</span>`).join('')}
    </div>`;

    body.innerHTML = `
      <div class="sec-h">CONGRESS TRADES — HOUSE CLERK PTRs (STOCK ACT)
        <span class="src-tag live" data-c="src" style="float:right"></span></div>
      <div class="desc-p dim" data-c="note" style="margin:0 0 6px">…</div>
      ${chips()}
      <div class="sec-h">MOST BOUGHT — LAST 90 DAYS <span class="dim" style="font-weight:400">(distinct members buying · buy $ = range midpoints)</span></div>
      <table class="t"><thead><tr>
        <th>TICKER</th><th>ASSET</th><th class="num">MEMBERS</th><th class="num">BUYS</th>
        <th class="num">SELLS</th><th class="num">BUY $</th><th class="num">LAST BUY</th>
      </tr></thead><tbody data-c="top"></tbody></table>
      <div class="sec-h" style="margin-top:10px">RECENT DISCLOSURES <span class="dim" style="font-weight:400">(newest filings first)</span></div>
      <table class="t"><thead><tr>
        <th>FILED</th><th>MEMBER</th><th>TICKER</th><th>ASSET</th><th>MOVE</th>
        <th class="num">TRADED</th><th class="num">AMOUNT</th><th class="num">LAG</th><th>PDF</th>
      </tr></thead><tbody data-c="trades"></tbody></table>
      <div class="desc-p">Read live from the House Clerk's official PTR filings — members must
      disclose trades within 30-45 days, so this is the freshest public record. LAG is days from
      trade to disclosure: short LAG + fresh FILED is the earliest signal the law allows (nobody
      sees these earlier). Senate filings are PDFs behind CAC sign-in, so this feed is House only.
      Click a ticker row to chart it; PDF links to the original filing.</div>`;

    // read once per visit: draw() stamps it, so re-reading wiped the NEW marks
    // the moment a filter chip was clicked
    const lastVisit = await getPref('cong_last').catch(() => null);
    async function draw() {
      const note = body.querySelector('[data-c="note"]');
      const src = body.querySelector('[data-c="src"]');
      const whoArg = filter === 'WHO' ? who : undefined;
      const [feed, top] = await Promise.all([
        getCongress(whoArg).catch(() => null),
        getCongressTop(90).catch(() => null),
      ]);
      if (!feed) {
        if (src) src.textContent = 'FEED UNREACHABLE — HIT ↻ TO RETRY';
        return;
      }
      if (note) note.textContent = (feed.note || '') + (feed.updated ? ` · SCANNED ${feed.updated}` : '')
        + ` · ${feed.count} DISCLOSURES ACROSS ${feed.tracked} TRACKED MEMBERS`;
      if (feed.scanning && !feed.count) {
        if (src) src.textContent = 'FIRST SCAN IN PROGRESS — HIT ↻ IN A MINUTE';
        return;
      }
      if (src) src.textContent = `HOUSE PTRs · SCANNED ${feed.updated || '…'} · ${feed.count} FILINGS`;

      const topBody = body.querySelector('[data-c="top"]');
      if (topBody) {
        topBody.innerHTML = '';
        for (const r of (top && top.rows || []).slice(0, 15)) {
          topBody.appendChild(el(`<tr>
            <td class="tk"><span class="cy" data-sym="${esc(r.ticker)} US Equity">${esc(r.ticker)}</span></td>
            <td class="tm dim">${esc(String(r.asset || '').slice(0, 40))}</td>
            <td class="num up">${r.buyers}</td>
            <td class="num">${r.buys}</td>
            <td class="num ${r.sells ? 'dn' : 'dim'}">${r.sells}</td>
            <td class="num">${fmtB(r.buy_mid)}</td>
            <td class="num dim">${esc(r.last_buy || '—')}</td></tr>`));
        }
      }
      const tb = body.querySelector('[data-c="trades"]');
      if (tb) {
        tb.innerHTML = '';
        for (const t of (feed.trades || []).slice(0, 120)) {
          const lag = t.tx_date && t.notif_date
            ? Math.round((new Date(t.notif_date) - new Date(t.tx_date)) / 86400000) : '—';
          const isNew = lastVisit && t.filed && t.filed > String(lastVisit).slice(0, 10);
          tb.appendChild(el(`<tr>
            <td class="tm">${esc(t.filed || '—')}${isNew ? ' <b class="amber">NEW</b>' : ''}</td>
            <td class="tm">${esc(String(t.member || '').replace(/^Hon\.\s*/, ''))}<span class="dim"> ${esc(t.office || '')}</span></td>
            <td class="tk"><span class="cy" data-sym="${esc(t.ticker)} US Equity">${esc(t.ticker || '—')}</span></td>
            <td class="tm dim">${esc(String(t.asset || '').slice(0, 44))}${t.atype === 'OP' ? ' <b class="amber">OPT</b>' : ''}</td>
            <td class="tm ${t.txtype === 'BUY' ? 'up' : t.txtype === 'SELL' ? 'dn' : ''}">${esc(t.txtype)}</td>
            <td class="num">${esc(t.tx_date || '—')}</td>
            <td class="num">$${fmtVol(t.amount_min)}–${fmtVol(t.amount_max)}</td>
            <td class="num dim">${lag}</td>
            <td class="tm"><a class="cy" href="${esc(t.pdf_url)}" target="_blank" rel="noopener">PDF</a></td></tr>`));
        }
        const now = new Date().toISOString();
        setPref('cong_last', now).catch(() => { });     // next draw marks the fresh ones
      }
    }

    body.addEventListener('click', e => {
      const ch = e.target.closest('.chip');
      if (!ch) return;
      if (ch.dataset.f) { filter = ch.dataset.f; if (filter !== 'WHO') who = ''; }
      if (ch.dataset.w) { who = ch.dataset.w; filter = 'WHO'; }
      const old = body.querySelector('.chips');
      if (old) old.outerHTML = chips();
      if (panel) { panel.args = panel.args || {}; if (filter === 'WHO') panel.args.who = who; else delete panel.args.who; }
      draw().catch(() => { });
    });
    await draw();
    return {};
  },
});

/* ================================================================== INSID */
def('INSID', {
  title: () => 'Insider Buying — SEC Form 4',
  async render(body, args, panel) {
    body.innerHTML = '<div class="loading">LOADING INSID ...</div>';
    const data = await getInsiders().catch(() => null);
    if (!data) { body.innerHTML = '<div class="desc-p">FEED UNREACHABLE — HIT ↻ TO RETRY</div>'; return {}; }
    if (data.scanning && !data.count) {
      body.innerHTML = '<div class="loading">FIRST UNIVERSE SCAN IN PROGRESS — HIT ↻ IN A MINUTE</div>';
      return {};
    }
    const fmt$ = v => v >= 1e6 ? '$' + (v / 1e6).toFixed(1) + 'M' : '$' + Math.round(v / 1e3) + 'K';
    body.innerHTML = `
      <div class="sec-h">INSIDER OPEN-MARKET BUYS — SEC FORM 4
        <span class="src-tag live" data-c="src" style="float:right">${data.count} BUYS · ${data.forms || 0} FORMS SCANNED${data.failed ? ` · ${data.failed} RETRYING` : ''} · ${esc(data.updated || '')}</span></div>
      <div class="desc-p dim" style="margin:0 0 6px">${esc(data.note)}</div>
      <div class="sec-h">CLUSTERS — MULTIPLE INSIDERS BUYING ONE NAME (21D)</div>
      <table class="t"><thead><tr>
        <th>TICKER</th><th>ISSUER</th><th class="num">INSIDERS</th><th class="num">BUYS</th>
        <th class="num">TOTAL $</th><th class="num">LAST BUY</th>
      </tr></thead><tbody data-c="clusters"></tbody></table>
      <div class="sec-h" style="margin-top:10px">RECENT FORM 4 PURCHASES</div>
      <table class="t"><thead><tr>
        <th>FILED</th><th>TICKER</th><th>INSIDER</th><th>ROLE</th>
        <th class="num">SHARES</th><th class="num">PRICE</th><th class="num">VALUE</th><th class="num">TRADED</th><th>PDF</th>
      </tr></thead><tbody data-c="trades"></tbody></table>
      <div class="desc-p">Read live from EDGAR: officers, directors and 10% owners filing
      code-P open-market purchases in the trailing 21 days across the terminal universe.
      Clusters — several insiders buying the same stock inside the window — are the classic
      research signal. PDF links to the original filing.</div>`;
    const cl = body.querySelector('[data-c="clusters"]');
    if (cl) cl.innerHTML = (data.clusters || []).filter(c => c.owners >= 2).map(c => `
      <tr><td class="tk"><span class="cy" data-cmd="GP ${esc(c.ticker)} US Equity">${esc(c.ticker)}</span></td>
      <td class="tm dim">${esc(String(c.issuer).slice(0, 40))}</td><td class="num up">${c.owners}</td>
      <td class="num">${c.buys}</td><td class="num">${fmt$(c.value)}</td><td class="num dim">${esc(c.last || '')}</td></tr>`).join('')
      || '<tr><td colspan="6" class="dim">NO MULTI-INSIDER CLUSTERS IN THE WINDOW</td></tr>';
    const tb = body.querySelector('[data-c="trades"]');
    if (tb) tb.innerHTML = (data.trades || []).slice(0, 120).map(t => `
      <tr><td class="tm">${esc(t.filed)}</td>
      <td class="tk"><span class="cy" data-sym="${esc(t.ticker)} US Equity">${esc(t.ticker || '—')}</span></td>
      <td class="tm">${esc(String(t.owner).replace(/^(Mr\.|Ms\.|Dr\.)\s*/, ''))}</td>
      <td class="tm dim">${esc(t.role)}</td>
      <td class="num">${fmtVol(t.shares)}</td>
      <td class="num">${t.px ? fmtPx(t.px) : '—'}</td>
      <td class="num">${t.value ? fmt$(t.value) : '—'}</td>
      <td class="num dim">${esc(t.tx_date)}</td>
      <td class="tm"><a class="cy" href="${esc(t.url)}" target="_blank" rel="noopener">PDF</a></td></tr>`).join('')
      || '<tr><td colspan="9" class="dim">NO INSIDER PURCHASES IN THE WINDOW YET</td></tr>';
    return {};
  },
});

/* ================================================================== CAL */
def('CAL', {
  title: () => 'Earnings & Dividend Calendar',
  async render(body, args, panel) {
    let kind = 'earnings';
    body.innerHTML = `
      <div class="sec-h">CORPORATE CALENDAR — NASDAQ PUBLIC FEEDS
        <span class="src-tag live" data-c="src" style="float:right"></span></div>
      <div class="chips">
        <span class="chip on" data-k="earnings">EARNINGS</span>
        <span class="chip" data-k="dividends">DIVIDENDS</span>
        <input data-c="q" placeholder="FILTER TICKER / COMPANY" style="flex:1;margin-left:6px">
      </div>
      <div class="desc-p dim" data-c="note" style="margin:0 0 6px"></div>
      <div data-c="tbl"><div class="loading">LOADING ...</div></div>`;
    let q = '';
    let calCache = null;       // payload for the current kind — the query only
    let calKind = null;        // filters client-side, so typing never refetches
    let seq = 0;
    async function draw() {
      const my = ++seq;
      const src = body.querySelector('[data-c="src"]');
      if (!calCache || calKind !== kind) {
        if (src) src.textContent = 'LOADING ...';
        const d = await getCalendar(kind, 7).catch(() => null);
        if (my !== seq) return;               // a newer draw superseded this one
        if (!d) { if (src) src.textContent = 'FEED UNREACHABLE — HIT ↻ TO RETRY'; return; }
        calCache = d;
        calKind = kind;
      }
      const d = calCache;
      if (!body.isConnected) return;
      const qIn = body.querySelector('[data-c="q"]');
      q = qIn ? qIn.value.trim().toUpperCase() : '';
      let rows = d.rows || [];
      if (q) rows = rows.filter(r =>
        (r.symbol || '').toUpperCase().includes(q) || (r.name || '').toUpperCase().includes(q));
      if (src) src.textContent = `${rows.length} OF ${rows.length ? (d.rows || []).length + ' ROWS' : 'NEXT 7 DAYS'} · LIVE`;
      const note = body.querySelector('[data-c="note"]');
      if (note) note.textContent = d.note + ' · WINDOW: NEXT 7 DAYS — STOCKS REPORTING LATER WILL NOT APPEAR';
      const tbl = body.querySelector('[data-c="tbl"]');
      if (!tbl) return;
      if (kind === 'earnings') {
        tbl.innerHTML = `<table class="t"><thead><tr>
          <th>DATE</th><th>TICKER</th><th>COMPANY</th><th>WHEN</th>
          <th class="num">EPS CONS</th><th class="num">ANALYSTS</th><th class="num">MKT CAP</th></tr></thead><tbody>
          ${rows.map(r => `<tr>
            <td class="tm">${esc(String(r.date).slice(5))}</td>
            <td class="tk"><span class="cy" data-sym="${esc(r.symbol)} US Equity">${esc(r.symbol)}</span></td>
            <td class="tm">${esc(String(r.name).slice(0, 36))}</td>
            <td class="tm dim">${r.time === 'AMC' ? 'AFTER CLOSE' : r.time === 'BMO' ? 'BEFORE OPEN' : '—'}</td>
            <td class="num">${r.eps_est == null ? '—' : Number(r.eps_est).toFixed(2)}</td>
            <td class="num dim">${r.n_ests || '—'}</td>
            <td class="num dim">${r.mktcap ? fmtMoney(r.mktcap) : '—'}</td></tr>`).join('')}
          ${rows.length ? '' : '<tr><td colspan="7" class="dim" style="padding:14px">NO MATCHES IN THE LOADED 7-DAY WINDOW</td></tr>'}
          </tbody></table>`;
      } else {
        tbl.innerHTML = `<table class="t"><thead><tr>
          <th>EX-DATE</th><th>TICKER</th><th>COMPANY</th><th class="num">AMOUNT</th>
          <th class="num">YLD</th><th class="num">RECORD</th><th class="num">PAYABLE</th></tr></thead><tbody>
          ${rows.map(r => `<tr>
            <td class="tm">${esc(r.ex_date || r.date)}</td>
            <td class="tk"><span class="cy" data-sym="${esc(r.symbol)} US Equity">${esc(r.symbol)}</span></td>
            <td class="tm">${esc(String(r.name).slice(0, 36))}</td>
            <td class="num">${r.amount == null ? '—' : '$' + Number(r.amount).toFixed(2)}</td>
            <td class="num dim">${r.yield_pct == null ? '—' : Number(r.yield_pct).toFixed(2) + '%'}</td>
            <td class="num dim">${esc(r.record || '—')}</td>
            <td class="num dim">${esc(r.pay || '—')}</td></tr>`).join('')}
          ${rows.length ? '' : '<tr><td colspan="7" class="dim" style="padding:14px">NO MATCHES IN THE LOADED 7-DAY WINDOW</td></tr>'}
          </tbody></table>`;
      }
    }
    body.addEventListener('click', e => {
      const ch = e.target.closest('.chip[data-k]');
      if (!ch || ch.dataset.k === kind) return;
      kind = ch.dataset.k;
      $$('.chip', body).forEach(x => x.classList.toggle('on', x === ch));
      draw().catch(() => { });
    });
    const qIn = body.querySelector('[data-c="q"]');
    qIn.addEventListener('input', () => draw().catch(() => { }));
    qIn.addEventListener('keydown', e => e.stopPropagation());
    await draw();
    return {};
  },
});

/* ================================================================== MACRO */
def('MACRO', {
  title: () => 'Macro Dashboard — FRED',
  async render(body, args, panel) {
    body.innerHTML = '<div class="loading">LOADING MACRO ...</div>';
    const d = await getMacro().catch(() => null);
    if (!d) { body.innerHTML = '<div class="desc-p">FEED UNREACHABLE — HIT ↻ TO RETRY</div>'; return {}; }
    body.innerHTML = `
      <div class="sec-h">MACRO DASHBOARD — OFFICIAL FRED SERIES
        <span class="src-tag live" data-c="src" style="float:right">ST. LOUIS FED · LIVE</span></div>
      <div class="desc-p dim" style="margin:0 0 8px">${esc(d.note)}</div>
      <table class="t"><thead><tr>
        <th>SERIES</th><th class="num">LAST</th><th class="num">PREV</th><th class="num">YoY</th>
        <th class="num">OBS</th><th>TREND</th>
      </tr></thead><tbody></tbody></table>
      <div class="desc-p">Levels and year-over-year changes are computed from published
      observations only — monthly YoY spans 13 published observations (12 months),
      quarterly GDP 5 (4 quarters). Observation dates are the actual latest releases; nothing here is forecast.</div>`;
    const tb = body.querySelector('tbody');
    for (const s of d.series) {
      const fmt = v => v == null ? '—'
        : (s.unit === '$B' ? (v >= 1000 ? '$' + (v / 1000).toFixed(1) + 'T' : '$' + Math.round(v) + 'B')
          : s.unit === '$M' ? '$' + Math.round(v / 1000) + 'B'
          : s.unit === 'k jobs' ? fmtVol(v * 1000)
          : v.toFixed(2) + (s.unit === '%' ? '%' : ''));
      const yoyCls = s.yoy == null ? 'dim' : 'amber';
      const tr = el(`<tr>
        <td class="tk">${esc(s.name)}<span class="dim"> ${esc(s.id)}</span></td>
        <td class="num">${fmt(s.last)}</td>
        <td class="num dim">${fmt(s.prev)}</td>
        <td class="num ${yoyCls}">${s.yoy == null ? '—' : (s.yoy > 0 ? '+' : '') + s.yoy.toFixed(1) + '%'}</td>
        <td class="num dim">${esc(s.obs_date || '—')}</td>
        <td><canvas class="mspark" style="width:120px;height:26px"></canvas></td></tr>`);
      tb.appendChild(tr);
      if (s.history && s.history.length > 2) {
        spark(tr.querySelector('.mspark'), s.history.map(h => h[1]));
      }
    }
    return {};
  },
});

/* ================================================================== MOVE */
def('MOVE', {
  title: () => 'Top Movers — live reorder',
  async render(body, args, panel) {
    body.innerHTML = '<div class="loading">LOADING MOVE ...</div>';
    const d = await getMovers().catch(() => null);
    if (!d) { body.innerHTML = '<div class="desc-p">FEED UNREACHABLE — HIT ↻ TO RETRY</div>'; return {}; }
    const book = {};
    for (const m of [...(d.up || []), ...(d.down || [])]) book[m.symbol] = { ...m };
    body.innerHTML = `
      <div class="sec-h">TOP MOVERS <span class="dim" style="float:right;font-weight:400">RE-SORTS ON EVERY TICK · UNIVERSE EQ</span></div>
      <div class="cols">
        <div><div class="sec-h up" style="margin:2px 0">▲ GAINERS</div>
          <table class="t"><thead><tr><th>TICKER</th><th class="num">LAST</th><th class="num">%CHG</th></tr></thead>
          <tbody data-c="up"></tbody></table></div>
        <div><div class="sec-h dn" style="margin:2px 0">▼ LOSERS</div>
          <table class="t"><thead><tr><th>TICKER</th><th class="num">LAST</th><th class="num">%CHG</th></tr></thead>
          <tbody data-c="down"></tbody></table></div>
      </div>`;
    let dirty = true;
    const paint = () => {
      if (!dirty) return;
      dirty = false;
      const list = Object.values(book).filter(m => m.pct != null);
      const up = list.filter(m => m.pct > 0).sort((a, b) => b.pct - a.pct).slice(0, 10);
      const dn = list.filter(m => m.pct < 0).sort((a, b) => a.pct - b.pct).slice(0, 10);
      const row = m => `<tr data-sym="${esc(m.symbol)}">
        <td class="tk">${esc(m.symbol.split(' ')[0])}</td>
        <td class="num">${fmtPx(m.px, 2)}</td>
        <td class="num ${chgCls(m.pct)}">${fmtPct(m.pct)}</td></tr>`;
      const upBody = body.querySelector('[data-c="up"]');
      const dnBody = body.querySelector('[data-c="down"]');
      if (upBody) upBody.innerHTML = up.map(row).join('') || '<tr><td colspan="3" class="dim">ALL FLAT</td></tr>';
      if (dnBody) dnBody.innerHTML = dn.map(row).join('') || '<tr><td colspan="3" class="dim">ALL FLAT</td></tr>';
    };
    paint();
    const timer = setInterval(() => paint(), 1000);
    return {
      watch: Object.keys(book),
      onTick(qs) {
        for (const q of qs) {
          const m = book[q.symbol];
          if (m) { m.px = q.px; m.pct = q.pct; m.chg = q.chg; m.volume = q.volume; dirty = true; }
        }
      },
      dispose() { clearInterval(timer); },
    };
  },
});

/* ================================================================== PULSE */
def('PULSE', {
  title: () => 'Market Pulse — live desk summary',
  async render(body, args, panel) {
    body.innerHTML = '<div class="loading">LOADING PULSE ...</div>';
    let fetched = 0;
    body.innerHTML = `
      <div class="sec-h">MARKET PULSE
        <span style="float:right" class="dim"><span class="pulse-dot"></span> <span data-c="age">…</span></span></div>
      <div class="cols">
        <div>
          <div class="sec-h up" style="margin:2px 0">▲ MOVERS NOW</div>
          <table class="t"><tbody data-c="movers"></tbody></table>
          <div class="sec-h" style="margin:8px 0 2px">INSIDER CLUSTER (21D)</div>
          <div class="desc-p" data-c="insider" style="margin:0">…</div>
          <div class="sec-h" style="margin:8px 0 2px">CONGRESS MOST BOUGHT (7D)</div>
          <table class="t"><tbody data-c="congress"></tbody></table>
        </div>
        <div>
          <div class="sec-h" style="margin:2px 0">MACRO — LATEST OFFICIAL PRINTS</div>
          <table class="t"><tbody data-c="macro"></tbody></table>
          <div class="sec-h" style="margin:8px 0 2px">SESSION</div>
          <div class="desc-p" data-c="session" style="margin:0">…</div>
        </div>
      </div>`;
    const set = (c, html) => { const n = body.querySelector(`[data-c="${c}"]`); if (n) n.innerHTML = html; };
    async function refresh() {
      fetched = Date.now();
      const [movers, insiders, congress, macro, status] = await Promise.all([
        getMovers().catch(() => null), getInsiders().catch(() => null),
        getCongressTop(7).catch(() => null), getMacro().catch(() => null),
        getStatus().catch(() => null),
      ]);
      if (movers) {
        const row = m => `<tr>
          <td class="tk"><span class="cy" data-sym="${esc(m.symbol)}">${esc(m.symbol.split(' ')[0])}</span></td>
          <td class="num">${fmtPx(m.px, 2)}</td>
          <td class="num ${chgCls(m.pct)}">${fmtPct(m.pct)}</td></tr>`;
        set('movers', [...(movers.up || []).slice(0, 4), ...(movers.down || []).slice(0, 4)]
          .map(row).join('') || '<tr><td class="dim">ALL FLAT</td></tr>');
      }
      const cl = insiders && insiders.clusters && insiders.clusters[0];
      set('insider', cl
        ? `<b class="up">${esc(cl.ticker)}</b> — ${cl.owners} insiders, ${cl.buys} buys, ${fmtMoney(cl.value)} in 21 days (latest: ${esc(cl.last || '')})`
        : 'no multi-insider cluster in the window');
      if (congress) {
        set('congress', (congress.rows || []).slice(0, 3).map(r => `<tr>
          <td class="tk"><span class="cy" data-sym="${esc(r.ticker)} US Equity">${esc(r.ticker)}</span></td>
          <td class="num up">${r.buyers} members</td>
          <td class="num dim">${fmtMoney(r.buy_mid || 0)}</td></tr>`).join('')
          || '<tr><td class="dim">no buy clusters</td></tr>');
      }
      if (macro) {
        set('macro', (macro.series || []).slice(0, 4).map(s0 => `<tr>
          <td class="tk">${esc(s0.name)}</td>
          <td class="num">${s0.last == null ? '—' : s0.last.toLocaleString('en-US', { maximumFractionDigits: 2 })}</td>
          <td class="num dim">${esc(s0.obs_date || '')}</td></tr>`).join(''));
      }
      if (status && status.session) {
        const mins = status.session.mins_to_next || 0;
        set('session', `<b>${esc(status.session.session)}</b> — ${mins >= 1440
          ? 'opens in ' + Math.round(mins / 1440) + 'd (' + esc(status.session.next || '') + ')'
          : 'next change in ' + Math.floor(mins / 60) + 'h ' + (mins % 60) + 'm'} · feeds: LIVE ${status.live} / SIM ${status.sim}`);
      }
    }
    const ageTimer = setInterval(() => {
      const n = body.querySelector('[data-c="age"]');
      if (n) n.textContent = fetched ? `UPDATED ${Math.max(0, Math.round((Date.now() - fetched) / 1000))}S AGO · CYCLE 15S` : 'LOADING';
    }, 1000);
    await refresh().catch(() => { });
    const timer = setInterval(() => refresh().catch(() => { }), 15000);
    return { dispose() { clearInterval(timer); clearInterval(ageTimer); } };
  },
});

/* ================================================================== HELP */
def('HELP', {
  title: () => 'Function Directory',
  async render(body) {
    const F = [
      ['WEI', 'World equity indices — global tape', 'WEI'],
      ['DES', 'Security description & key stats', 'AAPL US Equity DES'],
      ['GP', 'Historic chart — candles, MAs, Ichimoku, Donchian, Bollinger, RSI, MACD', 'GP TSLA US Equity'],
      ['GIP', 'Intraday price chart', 'GIP SPX Index'],
      ['QR', 'Quote recap + order book + trade prints', 'QR EURUSD Curncy'],
      ['TOP', "Top news wire — auto-refreshing", 'TOP'],
      ['PULSE', 'Market pulse — self-updating desk summary', 'PULSE'],
      ['MOVE', 'Top movers — reorders on every tick', 'MOVE'],
      ['N', 'Company news for a security', 'N NVDA US Equity'],
      ['NSE', 'Search the news wire', 'NSE CPI'],
      ['MOST', 'Most active equities by volume', 'MOST'],
      ['FXC', 'FX cross-rate matrix', 'FXC'],
      ['EQS', 'Equity screener — live universe + all 7,000 US stocks', 'EQS'],
      ['ALPHA', 'Model desk — factor ranking of all NASDAQ / US listings (not advice)', 'ALPHA'],
      ['QULL', 'Qullamaggie scanner — burst / breakout / pullback setups across NASDAQ (not advice)', 'QULL'],
      ['IMAP', 'Market-cap heatmap of the equity universe', 'IMAP'],
      ['SECT', 'Sector board — preferreds, commodities, indices, any sector', 'SECT COMMODITY'],
      ['COR', 'Correlation matrix + beta vs SPX', 'COR AAPL MSFT NVDA'],
      ['OMON', 'Option monitor — Black-Scholes chain & greeks', 'OMON AAPL US Equity'],
      ['ECO', 'Economic calendar & latest prints — real FRED/FOMC data', 'ECO'],
      ['GC', 'US Treasury yield curve — animated history', 'GC'],
      ['BOND', 'Bond market — treasuries, corporates, munis', 'BOND GOVT'],
      ['YAS', 'Yield & spread analysis — duration, DV01, cashflows', 'YAS T 4.0 08/34 Govt'],
      ['MMKT', 'Money markets — SOFR, repo, CP, policy gap', 'MMKT'],
      ['MTGE', 'MBS coupon ladder — negative convexity, CPR', 'MTGE'],
      ['WIRP', 'Central-bank meeting odds off the front curve', 'WIRP'],
      ['WHLS', 'Whale watch — what the big funds hold & changed (SEC 13F)', 'WHLS'],
      ['CONG', 'Congress trades — STOCK Act PTRs, most-bought leaderboard', 'CONG'],
      ['INSID', 'Insider buying — Form 4 open-market purchases & clusters', 'INSID'],
      ['CAL', 'Earnings & dividend calendars — next 7 days', 'CAL'],
      ['MACRO', 'Macro dashboard — official FRED series with trends', 'MACRO'],
      ['JOBS', 'Jobs market — payrolls, claims, JOLTS, participation, Sahm rule (FRED)', 'JOBS'],
      ['EE', 'Earnings history — as-filed SEC XBRL quarterly EPS', 'EE AAPL US Equity'],
      ['FA', 'Financial analysis — as-filed statements + live comps', 'FA MSFT US Equity'],
      ['G2', 'Comparative chart — two securities rebased to 100', 'G2 AAPL MSFT'],
      ['MAP', 'World markets bubble map', 'MAP'],
      ['RV', 'Relative value — sector peers, 1M performance', 'RV MSFT US Equity'],
      ['ALERT', 'Price alerts — toast when they fire', 'ALERT AAPL > 350'],
      ['W', 'Watchlist — W ADD/REMOVE <ticker>', 'W ADD NFLX US Equity'],
      ['PORT', 'Portfolio, P&L, VaR & analytics vs SPX', 'PORT'],
      ['STATS', 'Server statistics — ticks, polls, caches', 'STATS'],
      ['HELP', 'This directory', 'HELP'],
    ];
    body.innerHTML = `
      <div class="sec-h">TERMINAL FUNCTION DIRECTORY</div>
      <div class="help-g">${F.map(f => `
        <div class="help-i">
          <span class="hf" data-cmd="${esc(f[2].split(' ')[0])}">${f[0]}</span>
          <span class="hd">${esc(f[1])}</span>
          <span class="he" data-cmd="${esc(f[2])}">${esc(f[2])} &lt;GO&gt;</span>
        </div>`).join('')}</div>
      <div class="sec-h" style="margin-top:14px">COMMAND SYNTAX</div>
      <div class="desc-p">
        Type a <b>function code</b> and hit <span class="amber">&lt;GO&gt;</span> (Enter) — e.g. <span class="cy" data-cmd="WEI">WEI</span>.<br>
        Or a <b>security</b> with optional function: <span class="cy" data-cmd="AAPL US Equity">AAPL US Equity</span>,
        <span class="cy" data-cmd="SPX Index GP">SPX Index GP</span>, <span class="cy" data-cmd="EURUSD">EURUSD</span>,
        <span class="cy" data-cmd="GC1 Comdty DES">GC1 Comdty DES</span>.<br>
        <b>Alt+1–4</b> switches workspace layouts. <b>Alt+←</b> or a panel's ◀ button steps
        back to the previous screen in that panel — e.g. from a stock you opened by clicking
        a scanner row, back to the list. Hovering any ticker pops a preview card with a
        mini chart and live stats. Chart studies: ICHI (Ichimoku),
        DONCH (Donchian), BOLL, RSI, MACD, STOCH, ATR, VWAP.<br>
        Market sector suffixes work like the real terminal: <b>US Equity</b>, <b>Index</b>, <b>Curncy</b>, <b>Comdty</b>.<br>
        Function keys F1–F12 above map to market sectors; F2/F3/F6 open bond screens,
        F4 MTGE and F5 M-MKT open the money-market screens, F1 = HELP. Type anywhere to jump
        to the command line. Link a panel with the 🔗 button, activate a security anywhere to
        sync linked panels. Double-click a panel header to maximize it. Save/recall workspaces
        with <span class="cy" data-cmd="SCEN">SCEN 1</span> / <span class="cy" data-cmd="RCL">RCL 1</span>.
        Most tables export CSV; charts export CSV and PNG. Try an unmapped cross:
        <span class="cy" data-cmd="CADJPY">CADJPY</span> — synthetic FX crosses are built on the fly.
      </div>`;
    return {};
  },
});

export const DEFAULT_FN_LIST = Object.keys(APPS);

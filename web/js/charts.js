// Canvas price chart: candles / line, volume pane, moving averages, studies
// (Bollinger, RSI, MACD), crosshair readout, last-price tag. Zero dependencies.
import { fmtPx, fmtVol, cssVar } from './util.js';

const UP = '#12d06a', DN = '#ff453a', GRID = '#1d2126', AXIS = '#8b9198';
const MA20C = '#ffd60a', MA50C = '#e05fd0';

function rgba(hex, a) {
  const n = parseInt(hex.replace('#', ''), 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
}

export function sma(vals, n) {
  const out = new Array(vals.length).fill(null);
  let sum = 0;
  for (let i = 0; i < vals.length; i++) {
    sum += vals[i];
    if (i >= n) sum -= vals[i - n];
    if (i >= n - 1) out[i] = sum / n;
  }
  return out;
}

export function ema(vals, n) {
  const out = new Array(vals.length).fill(null);
  if (!vals.length) return out;
  const k = 2 / (n + 1);
  let e = vals[0];
  out[0] = e;
  for (let i = 1; i < vals.length; i++) {
    e = vals[i] * k + e * (1 - k);
    out[i] = e;
  }
  return out;
}

function rsi(closes, n = 14) {
  const out = new Array(closes.length).fill(null);
  let ag = 0, al = 0;
  for (let i = 1; i < closes.length; i++) {
    const ch = closes[i] - closes[i - 1];
    const g = Math.max(ch, 0), l = Math.max(-ch, 0);
    if (i <= n) {
      ag += g; al += l;
      if (i === n) { ag /= n; al /= n; out[i] = al === 0 ? 100 : 100 - 100 / (1 + ag / al); }
    } else {
      ag = (ag * (n - 1) + g) / n;
      al = (al * (n - 1) + l) / n;
      out[i] = al === 0 ? 100 : 100 - 100 / (1 + ag / al);
    }
  }
  return out;
}

function stdev(vals, n) {
  const out = new Array(vals.length).fill(null);
  for (let i = n - 1; i < vals.length; i++) {
    let s = 0;
    for (let j = i - n + 1; j <= i; j++) s += vals[j] * vals[j];
    const mean = vals.slice(i - n + 1, i + 1).reduce((a, b) => a + b, 0) / n;
    out[i] = Math.sqrt(Math.max(s / n - mean * mean, 0));   // rounding can dip below 0
  }
  return out;
}

function stochCalc(bars, n = 14, smooth = 3) {
  const k = new Array(bars.length).fill(null);
  for (let i = n - 1; i < bars.length; i++) {
    let hi = -Infinity, lo = Infinity;
    for (let j = i - n + 1; j <= i; j++) { hi = Math.max(hi, bars[j][2]); lo = Math.min(lo, bars[j][3]); }
    k[i] = hi === lo ? 50 : (bars[i][4] - lo) / (hi - lo) * 100;
  }
  const d = new Array(bars.length).fill(null);
  for (let i = 0; i < k.length; i++) {
    if (k[i] == null) continue;
    let s = 0, c = 0;
    for (let j = Math.max(0, i - smooth + 1); j <= i; j++) { if (k[j] != null) { s += k[j]; c++; } }
    d[i] = s / c;
  }
  return { k, d };
}

function atrCalc(bars, n = 14) {
  const atr = new Array(bars.length).fill(null);
  let prev = null;
  for (let i = 1; i < bars.length; i++) {
    const tr = Math.max(bars[i][2] - bars[i][3],
      Math.abs(bars[i][2] - (bars[i - 1][4] ?? bars[i][2])),
      Math.abs(bars[i][3] - (bars[i - 1][4] ?? bars[i][2])));
    prev = prev === null ? tr : (prev * (n - 1) + tr) / n;
    if (i >= n) atr[i] = prev;
  }
  return atr;
}

function vwapCalc(bars) {
  let pv = 0, vv = 0;
  return bars.map(b => {
    const v = b[5] || 0;
    pv += ((b[1] + b[2] + b[3] + b[4]) / 4) * v;
    vv += v;
    return vv > 0 ? pv / vv : null;
  });
}

function macdCalc(closes) {
  const e12 = ema(closes, 12), e26 = ema(closes, 26);
  const line = closes.map((_, i) => e12[i] - e26[i]);
  // EMA-9 of the MACD line (skip warmup)
  const sig = new Array(closes.length).fill(null);
  const k = 2 / 10;
  let e = null;
  for (let i = 26; i < line.length; i++) {
    e = e === null ? line[i] : line[i] * k + e * (1 - k);
    sig[i] = e;
  }
  return { line, sig };
}

function pad2(s) { return String(s).padStart(2, '0'); }

function labelFor(t, span) {
  if (typeof t === 'string') {
    const d = new Date(t + 'T12:00:00Z');
    const M = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][d.getUTCMonth()];
    if (span === 'long') return t.slice(0, 7);
    return `${M} ${t.slice(8, 10)}`;
  }
  const d = new Date(t * 1000);
  const M = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][d.getMonth()];
  if (span === 'intra' || span === 'intra5') {
    return span === 'intra5'
      ? `${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`
      : `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  }
  if (span === 'long') return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}`;
  return `${M} ${pad2(d.getDate())}`;
}

function fullLabel(t) {
  if (typeof t === 'number') {
    const d = new Date(t * 1000);
    return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  }
  return t;
}

export function makeChart(canvas) {
  let bars = [];
  let meta = { dec: 2, span: 'day', title: '', source: '' };
  let state = { type: 'candle', ma20: true, ma50: true, vol: true, boll: false, rsi: false, macd: false, stoch: false, atr: false, vwap: false, log: false, ichi: false, donch: false };
  let hover = -1;
  let hoverY = null;             // cursor y — the axis price tag tracks this
  let ro = null, dead = false;

  function draw() {
    if (dead || !canvas.isConnected) return;
    const W = canvas.clientWidth, H = canvas.clientHeight;
    if (W < 60 || H < 60) return;
    const AMB = cssVar('--amber', '#ff9f1a');
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
    const g = canvas.getContext('2d');
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, W, H);
    if (!bars.length) {
      g.fillStyle = '#565b61'; g.font = '12px monospace';
      g.fillText('NO DATA', 20, 24);
      return;
    }
    const dec = meta.dec ?? 2;
    const AX = 64, PADL = 4, XB = 18;
    const plotW = W - AX - PADL;
    const n = bars.length;
    const bw = plotW / n;

    // ---- pane layout ----
    const rsiH = state.rsi ? 54 : 0;
    const macdH = state.macd ? 62 : 0;
    const stochH = state.stoch ? 54 : 0;
    const volH = state.vol ? Math.max(30, H * 0.12) : 0;
    const studyH = rsiH + (rsiH ? 6 : 0) + macdH + (macdH ? 6 : 0) + stochH + (stochH ? 6 : 0);
    const pH = H - XB - volH - studyH;
    const volY = H - XB - studyH;
    // study panes stack downward from the volume baseline, never over the price
    const stochY = volY + 6;
    const rsiY = stochY + (stochH ? stochH + 6 : 0);
    const macdY = rsiY + (rsiH ? rsiH + 6 : 0);

    const closes = bars.map(b => b[4]);
    let lo = Infinity, hi = -Infinity;
    for (const b of bars) { if (b[3] < lo) lo = b[3]; if (b[2] > hi) hi = b[2]; }
    const ma20 = sma(closes, 20), ma50 = sma(closes, 50);
    for (const arr of [state.ma20 ? ma20 : null, state.ma50 ? ma50 : null]) {
      if (!arr) continue;
      for (const v of arr) if (v != null) { if (v < lo) lo = v; if (v > hi) hi = v; }
    }
    let bollMid = null, bollUp = null, bollDn = null;
    if (state.boll) {
      bollMid = ma20;
      const sd = stdev(closes, 20);
      bollUp = bollMid.map((m, i) => (m == null || sd[i] == null) ? null : m + 2 * sd[i]);
      bollDn = bollMid.map((m, i) => (m == null || sd[i] == null) ? null : m - 2 * sd[i]);
      for (const arr of [bollUp, bollDn]) for (const v of arr) if (v != null) { if (v < lo) lo = v; if (v > hi) hi = v; }
    }
    // ---- Ichimoku + Donchian series ----
    const rollMid = (p) => bars.map((_, i) => {
      if (i < p - 1) return null;
      let h = -Infinity, l = Infinity;
      for (let j = i - p + 1; j <= i; j++) { if (bars[j][2] > h) h = bars[j][2]; if (bars[j][3] < l) l = bars[j][3]; }
      return (h + l) / 2;
    });
    const rollHi = (p) => bars.map((_, i) => {
      if (i < p - 1) return null;
      let h = -Infinity;
      for (let j = i - p + 1; j <= i; j++) if (bars[j][2] > h) h = bars[j][2];
      return h;
    });
    const rollLo = (p) => bars.map((_, i) => {
      if (i < p - 1) return null;
      let l = Infinity;
      for (let j = i - p + 1; j <= i; j++) if (bars[j][3] < l) l = bars[j][3];
      return l;
    });
    let tenkan = null, kijun = null, senkouA = null, senkouB = null, chikou = null;
    if (state.ichi) {
      tenkan = rollMid(9); kijun = rollMid(26);
      senkouA = tenkan.map((t, i) => {
        const k = kijun[i]; return (t == null || k == null) ? null : (t + k) / 2;
      });
      senkouB = rollMid(52);
      // cloud plotted 26 bars forward: value computed at i draws at i+26
      const shiftFwd = (arr) => arr.map((_, i) => (i >= 26 ? arr[i - 26] : null));
      senkouA = shiftFwd(senkouA); senkouB = shiftFwd(senkouB);
      chikou = closes.map((_, i) => (i + 26 < n ? closes[i + 26] : null));
      for (const arr of [tenkan, kijun, senkouA, senkouB]) for (const v of arr) if (v != null) { if (v < lo) lo = v; if (v > hi) hi = v; }
    }
    let donUp = null, donLo = null, donMid = null;
    if (state.donch) {
      donUp = rollHi(20); donLo = rollLo(20);
      donMid = donUp.map((u, i) => (u == null || donLo[i] == null) ? null : (u + donLo[i]) / 2);
      for (const arr of [donUp, donLo]) for (const v of arr) if (v != null) { if (v < lo) lo = v; if (v > hi) hi = v; }
    }
    let atr = null;
    if (state.atr) {
      atr = atrCalc(bars, 14);
      for (let i = 0; i < n; i++) {
        if (atr[i] == null) continue;
        if (bars[i][2] + atr[i] > hi) hi = bars[i][2] + atr[i];
        if (bars[i][3] - atr[i] < lo) lo = bars[i][3] - atr[i];
      }
    }
    const useLog = state.log && lo > 0;
    // pad in the scale's own units: a linear pad can push a log axis below zero
    if (useLog) { lo = Math.log10(lo); hi = Math.log10(hi); }
    const padY = (hi - lo) * 0.07 || (useLog ? 0.01 : 1);
    lo -= padY; hi += padY;

    const X = i => PADL + (i + 0.5) * bw;
    const Y = useLog
      ? v => ((hi - Math.log10(Math.max(v, 1e-9))) / (hi - lo)) * (pH - 12) + 6
      : v => ((hi - v) / (hi - lo)) * (pH - 12) + 6;
    const yTick = k => useLog ? Math.pow(10, lo + (hi - lo) * (k / 5)) : lo + (hi - lo) * (k / 5);

    g.font = '10px ui-monospace, Menlo, monospace';
    g.textBaseline = 'middle';

    // ---- price pane: grid + y labels ----
    for (let k = 0; k <= 5; k++) {
      const v = yTick(k);
      const y = Y(v);
      g.strokeStyle = GRID; g.beginPath(); g.moveTo(PADL, y); g.lineTo(W - AX, y); g.stroke();
      g.fillStyle = AXIS; g.textAlign = 'left';
      g.fillText(v.toLocaleString('en-US', { minimumFractionDigits: dec, maximumFractionDigits: dec }), W - AX + 6, y);
    }
    // x labels
    g.textAlign = 'center'; g.textBaseline = 'alphabetic';
    const step = Math.max(1, Math.floor(n / Math.max(4, plotW / 110)));
    for (let i = Math.floor(step / 2); i < n; i += step) {
      g.fillStyle = AXIS;
      g.fillText(labelFor(bars[i][0], meta.span), X(i), H - 5);
    }

    // watermark
    g.textAlign = 'left'; g.textBaseline = 'alphabetic';
    g.fillStyle = rgba(AMB, 0.08);
    g.font = '800 26px ui-monospace, Menlo, monospace';
    g.fillText(meta.title, 16, 34);
    g.font = '10px ui-monospace, Menlo, monospace';

    // ---- bollinger fill (behind everything else in price pane) ----
    if (state.boll) {
      const band = (arr) => {
        g.beginPath();
        let started = false;
        for (let i = 0; i < n; i++) {
          const v = arr[i];
          if (v == null) { started = false; continue; }
          started ? g.lineTo(X(i), Y(v)) : g.moveTo(X(i), Y(v));
          started = true;
        }
        g.stroke();
      };
      g.strokeStyle = 'rgba(63,210,232,.5)'; g.lineWidth = 1;
      band(bollUp); band(bollDn);
      g.fillStyle = 'rgba(63,210,232,.06)';
      g.beginPath();
      let first = true;
      for (let i = 0; i < n; i++) if (bollUp[i] != null) { first ? g.moveTo(X(i), Y(bollUp[i])) : g.lineTo(X(i), Y(bollUp[i])); first = false; }
      for (let i = n - 1; i >= 0; i--) if (bollDn[i] != null) g.lineTo(X(i), Y(bollDn[i]));
      g.closePath(); g.fill();
      g.lineWidth = 1;
    }

    // ---- ATR bands (price overlay) ----
    if (state.atr) {
      const band = dir => {
        g.strokeStyle = 'rgba(255,214,10,.35)'; g.beginPath();
        let started = false;
        for (let i = 0; i < n; i++) {
          if (atr[i] == null) { started = false; continue; }
          const v = bars[i][4] + dir * atr[i];
          started ? g.lineTo(X(i), Y(v)) : g.moveTo(X(i), Y(v));
          started = true;
        }
        g.stroke();
      };
      band(1); band(-1);
    }

    // ---- VWAP (intraday anchor) ----
    if (state.vwap && (meta.span === 'intra' || meta.span === 'intra5')) {
      const vw = vwapCalc(bars);
      g.strokeStyle = '#3fd2e8'; g.setLineDash([5, 3]); g.beginPath();
      let started = false;
      for (let i = 0; i < n; i++) {
        if (vw[i] == null) { started = false; continue; }
        started ? g.lineTo(X(i), Y(vw[i])) : g.moveTo(X(i), Y(vw[i]));
        started = true;
      }
      g.stroke(); g.setLineDash([]);
    }

    // ---- Ichimoku cloud + lines ----
    if (state.ichi) {
      // cloud fill, colored by direction
      g.beginPath();
      let started = false;
      for (let i = 0; i < n; i++) {
        if (senkouA[i] == null || senkouB[i] == null) { started = false; continue; }
        started ? g.lineTo(X(i), Y(senkouA[i])) : g.moveTo(X(i), Y(senkouA[i]));
        started = true;
      }
      for (let i = n - 1; i >= 0; i--) {
        if (senkouA[i] == null || senkouB[i] == null) continue;
        g.lineTo(X(i), Y(senkouB[i]));
      }
      g.closePath();
      g.fillStyle = 'rgba(18,208,106,.10)'; g.fill();
      const line = (arr, col, dash) => {
        g.strokeStyle = col; g.lineWidth = 1; if (dash) g.setLineDash(dash);
        g.beginPath(); let st2 = false;
        for (let i = 0; i < n; i++) {
          const v = arr[i];
          if (v == null) { st2 = false; continue; }
          st2 ? g.lineTo(X(i), Y(v)) : g.moveTo(X(i), Y(v));
          st2 = true;
        }
        g.stroke(); g.setLineDash([]);
      };
      line(senkouA, 'rgba(18,208,106,.55)'); line(senkouB, 'rgba(255,69,58,.55)');
      line(tenkan, 'rgba(63,210,232,.8)'); line(kijun, 'rgba(255,214,10,.8)');
      line(chikou, 'rgba(160,160,160,.6)', [3, 3]);
    }

    // ---- Donchian channel ----
    if (state.donch) {
      const line = (arr, col, dash) => {
        g.strokeStyle = col; g.lineWidth = 1; if (dash) g.setLineDash(dash);
        g.beginPath(); let st2 = false;
        for (let i = 0; i < n; i++) {
          const v = arr[i];
          if (v == null) { st2 = false; continue; }
          st2 ? g.lineTo(X(i), Y(v)) : g.moveTo(X(i), Y(v));
          st2 = true;
        }
        g.stroke(); g.setLineDash([]);
      };
      line(donUp, 'rgba(63,210,232,.5)');
      line(donLo, 'rgba(63,210,232,.5)');
      line(donMid, 'rgba(63,210,232,.35)', [4, 3]);
    }

    // ---- volume pane ----
    if (state.vol) {
      let vmax = 0;
      for (const b of bars) if (b[5] > vmax) vmax = b[5];
      if (vmax > 0) {
        const baseY = volY;
        for (let i = 0; i < n; i++) {
          const b = bars[i];
          const h = (b[5] / vmax) * (volH - 8);
          if (h <= 0) continue;
          g.fillStyle = b[4] >= b[1] ? 'rgba(18,208,106,.45)' : 'rgba(255,69,58,.45)';
          const w = Math.max(bw * 0.62, 1);
          g.fillRect(X(i) - w / 2, baseY - h, w, h);
        }
        g.strokeStyle = GRID; g.beginPath(); g.moveTo(PADL, baseY - volH + 4); g.lineTo(W - AX, baseY - volH + 4); g.stroke();
      }
    }

    // ---- price series ----
    if (state.type === 'candle') {
      for (let i = 0; i < n; i++) {
        const b = bars[i];
        const up = b[4] >= b[1];
        const col = up ? UP : DN;
        g.strokeStyle = col; g.fillStyle = col;
        g.beginPath(); g.moveTo(X(i), Y(b[2])); g.lineTo(X(i), Y(b[3])); g.stroke();
        const w = Math.max(bw * 0.62, 1.5);
        const y1 = Y(Math.max(b[1], b[4])), y2 = Y(Math.min(b[1], b[4]));
        g.fillRect(X(i) - w / 2, y1, w, Math.max(y2 - y1, 1));
      }
    } else {
      const grad = g.createLinearGradient(0, 0, 0, pH);
      grad.addColorStop(0, rgba(AMB, 0.28));
      grad.addColorStop(1, rgba(AMB, 0));
      g.beginPath();
      bars.forEach((b, i) => i ? g.lineTo(X(i), Y(b[4])) : g.moveTo(X(i), Y(b[4])));
      g.strokeStyle = AMB; g.lineWidth = 1.4; g.stroke(); g.lineWidth = 1;
      g.lineTo(X(n - 1), pH); g.lineTo(PADL, pH); g.closePath();
      g.fillStyle = grad; g.fill();
    }

    const strokeSeries = (arr, color) => {
      if (!arr) return;
      g.strokeStyle = color; g.lineWidth = 1; g.beginPath();
      let started = false;
      for (let i = 0; i < arr.length; i++) {
        const v = arr[i];
        if (v == null) { started = false; continue; }
        started ? g.lineTo(X(i), Y(v)) : g.moveTo(X(i), Y(v));
        started = true;
      }
      g.stroke();
    };
    if (state.ma20) strokeSeries(ma20, MA20C);
    if (state.ma50) strokeSeries(ma50, MA50C);

    // ---- last price line + tag (price pane) ----
    const last = closes[n - 1];
    const ref = n > 1 ? closes[n - 2] : last;
    if (last != null && Number.isFinite(last)) {
      const upLast = last >= ref;
      const yl = Y(last);
      g.strokeStyle = upLast ? UP : DN;
      g.setLineDash([3, 3]);
      g.beginPath(); g.moveTo(PADL, yl); g.lineTo(W - AX, yl); g.stroke();
      g.setLineDash([]);
      const tag = last.toLocaleString('en-US', { minimumFractionDigits: dec, maximumFractionDigits: dec });
      g.fillStyle = upLast ? UP : DN;
      g.fillRect(W - AX + 2, Math.min(Math.max(yl - 8, 0), pH - 16), AX - 4, 16);
      g.fillStyle = '#000'; g.textAlign = 'left'; g.textBaseline = 'middle';
      g.fillText(tag, W - AX + 6, Math.min(Math.max(yl, 8), pH - 8));
      g.textBaseline = 'alphabetic';
    }

    // ---- RSI pane ----
    if (state.rsi) {
      const r = rsi(closes, 14);
      const ry = v => rsiY + (100 - v) / 100 * (rsiH - 8) + 4;
      g.strokeStyle = GRID; g.strokeRect(PADL, rsiY, W - AX - PADL, rsiH);
      g.fillStyle = '#565b61'; g.textAlign = 'left';
      g.fillText('RSI 14', PADL + 6, rsiY + 10);
      for (const lvl of [30, 50, 70]) {
        g.strokeStyle = lvl === 50 ? GRID : 'rgba(139,145,152,.35)';
        g.setLineDash(lvl === 50 ? [] : [3, 3]);
        g.beginPath(); g.moveTo(PADL, ry(lvl)); g.lineTo(W - AX, ry(lvl)); g.stroke();
        g.setLineDash([]);
        g.fillStyle = '#565b61';
        g.fillText(String(lvl), W - AX + 6, ry(lvl));
      }
      g.strokeStyle = '#3fd2e8'; g.beginPath();
      let started = false;
      for (let i = 0; i < n; i++) {
        if (r[i] == null) { started = false; continue; }
        started ? g.lineTo(X(i), ry(r[i])) : g.moveTo(X(i), ry(r[i]));
        started = true;
      }
      g.stroke();
    }

    // ---- Stochastic pane ----
    if (state.stoch) {
      const st = stochCalc(bars, 14, 3);
      const sy = v => stochY + (100 - v) / 100 * (stochH - 8) + 4;
      g.strokeStyle = '#1d2126'; g.strokeRect(PADL, stochY, W - AX - PADL, stochH);
      g.fillStyle = '#565b61'; g.textAlign = 'left';
      g.fillText('STOCH 14 3', PADL + 6, stochY + 10);
      for (const lvl of [20, 50, 80]) {
        g.strokeStyle = lvl === 50 ? '#1d2126' : 'rgba(139,145,152,.35)';
        g.setLineDash(lvl === 50 ? [] : [3, 3]);
        g.beginPath(); g.moveTo(PADL, sy(lvl)); g.lineTo(W - AX, sy(lvl)); g.stroke();
        g.setLineDash([]);
        g.fillStyle = '#565b61';
        g.fillText(String(lvl), W - AX + 6, sy(lvl));
      }
      const sline = (arr, color) => {
        g.strokeStyle = color; g.beginPath();
        let started = false;
        for (let i = 0; i < n; i++) {
          if (arr[i] == null) { started = false; continue; }
          started ? g.lineTo(X(i), sy(arr[i])) : g.moveTo(X(i), sy(arr[i]));
          started = true;
        }
        g.stroke();
      };
      sline(st.k, '#ffd60a');
      sline(st.d, '#e05fd0');
    }

    // ---- MACD pane ----
    if (state.macd) {
      const m = macdCalc(closes);
      const vals = [];
      for (let i = 0; i < n; i++) {
        vals.push(m.line[i]);
        if (m.sig[i] != null) vals.push(m.sig[i], m.line[i] - m.sig[i]);
      }
      let mlo = Math.min(...vals), mhi = Math.max(...vals);
      const pad = (mhi - mlo) * 0.1 || 1;
      mlo -= pad; mhi += pad;
      const my = v => macdY + (mhi - v) / (mhi - mlo) * (macdH - 8) + 4;
      g.strokeStyle = GRID; g.strokeRect(PADL, macdY, W - AX - PADL, macdH);
      g.fillStyle = '#565b61'; g.textAlign = 'left';
      g.fillText('MACD 12 26 9', PADL + 6, macdY + 10);
      g.strokeStyle = 'rgba(139,145,152,.35)';
      g.beginPath(); g.moveTo(PADL, my(0)); g.lineTo(W - AX, my(0)); g.stroke();
      for (let i = 0; i < n; i++) {
        if (m.line[i] == null || m.sig[i] == null) continue;
        const h = m.line[i] - m.sig[i];
        g.fillStyle = h >= 0 ? 'rgba(18,208,106,.5)' : 'rgba(255,69,58,.5)';
        const y0 = my(0), y1 = my(h);
        g.fillRect(X(i) - Math.max(bw * 0.3, 0.5), Math.min(y0, y1), Math.max(bw * 0.6, 1), Math.abs(y1 - y0) || 1);
      }
      const mline = (arr, color) => {
        g.strokeStyle = color; g.beginPath();
        let started = false;
        for (let i = 0; i < n; i++) {
          if (arr[i] == null) { started = false; continue; }
          started ? g.lineTo(X(i), my(arr[i])) : g.moveTo(X(i), my(arr[i]));
          started = true;
        }
        g.stroke();
      };
      mline(m.line, AMB);
      mline(m.sig, MA50C);
    }

    // ---- crosshair ----
    if (hover >= 0 && hover < n) {
      const b = bars[hover];
      g.strokeStyle = '#7c828a'; g.setLineDash([4, 4]);
      g.beginPath(); g.moveTo(X(hover), 0); g.lineTo(X(hover), H - XB); g.stroke();
      // horizontal follows the cursor so the axis tag reads the price under it
      const py = hoverY != null ? Math.min(Math.max(hoverY, 6), pH - 6) : Y(b[4]);
      g.beginPath(); g.moveTo(PADL, py); g.lineTo(W - AX, py); g.stroke();
      g.setLineDash([]);
      const priceAt = useLog
        ? Math.pow(10, lo + (hi - lo) * (1 - (py - 6) / (pH - 12)))
        : hi - ((py - 6) / (pH - 12)) * (hi - lo);
      g.font = '10px ui-monospace, Menlo, monospace';
      g.textAlign = 'left'; g.textBaseline = 'middle';
      g.fillStyle = AMB;
      g.fillRect(W - AX + 2, py - 8, AX - 4, 16);
      g.fillStyle = '#000';
      g.fillText(priceAt.toLocaleString('en-US', { minimumFractionDigits: dec, maximumFractionDigits: dec }),
        W - AX + 6, py);
      g.textBaseline = 'alphabetic';
      const prevC = hover > 0 ? bars[hover - 1][4] : b[1];
      const chgPct = prevC ? (b[4] - prevC) / prevC * 100 : 0;
      const txt = `${fullLabel(b[0])}   O ${fmtPx(b[1], dec)}  H ${fmtPx(b[2], dec)}  L ${fmtPx(b[3], dec)}  C ${fmtPx(b[4], dec)}  ${chgPct >= 0 ? '+' : ''}${chgPct.toFixed(2)}%  V ${fmtVol(b[5])}`;
      const wTxt = g.measureText(txt).width + 14;
      g.fillStyle = 'rgba(12,14,17,.95)';
      g.fillRect(4, 4, wTxt, 18);
      g.strokeStyle = '#3f434a'; g.strokeRect(4.5, 4.5, wTxt, 18);
      g.fillStyle = b[4] >= b[1] ? UP : DN;
      g.fillText(txt, 11, 18);
      // x tag
      const xl = labelFor(b[0], meta.span);
      const wx = Math.min(Math.max(X(hover) - 28, PADL), W - AX - 58);
      g.fillStyle = '#23262c'; g.fillRect(wx, H - XB, 56, XB - 2);
      g.fillStyle = '#fff'; g.textAlign = 'center'; g.textBaseline = 'alphabetic'; g.fillText(xl, wx + 28, H - 5);
      g.textAlign = 'left';
    }

    // ---- source tag ----
    if (meta.source) {
      g.fillStyle = '#565b61'; g.textAlign = 'right';
      g.fillText(meta.source, W - AX - 6, 12);
      g.textAlign = 'left';
    }
  }

  function onMove(e) {
    if (!bars.length) return;
    const r = canvas.getBoundingClientRect();
    const W = canvas.clientWidth, AX = 64, PADL = 4;
    const plotW = W - AX - PADL;
    const i = Math.floor((e.clientX - r.left - PADL) / (plotW / bars.length));
    const ni = Math.min(Math.max(i, 0), bars.length - 1);
    const moved = hoverY == null || Math.abs((e.clientY - r.top) - hoverY) > 2;
    hoverY = e.clientY - r.top;
    if (ni !== hover || moved) { hover = ni; draw(); }
  }
  function onLeave() { hover = -1; hoverY = null; draw(); }

  canvas.addEventListener('mousemove', onMove);
  canvas.addEventListener('mouseleave', onLeave);
  if (window.ResizeObserver) {
    ro = new ResizeObserver(() => draw());
    ro.observe(canvas.parentElement || canvas);
  }

  return {
    setBars(b, m) { bars = b || []; meta = Object.assign(meta, m || {}); hover = -1; draw(); },
    set(st) { Object.assign(state, st); draw(); },
    get state() { return state; },
    get bars() { return bars; },
    draw,
    dispose() {
      dead = true;
      canvas.removeEventListener('mousemove', onMove);
      canvas.removeEventListener('mouseleave', onLeave);
      if (ro) ro.disconnect();
    },
  };
}

// tiny sparkline (DES side panel)
export function spark(canvas, values, color = null, fill = true) {
  const dpr = window.devicePixelRatio || 1;
  const W = canvas.clientWidth || canvas.width, H = canvas.clientHeight || canvas.height;
  canvas.width = W * dpr; canvas.height = H * dpr;
  const g = canvas.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  if (!values || values.length < 2) return;
  const col = color || cssVar('--amber', '#ff9f1a');
  let lo = Math.min(...values), hi = Math.max(...values);
  if (hi === lo) { hi += 1; lo -= 1; }
  const X = i => 2 + (i / (values.length - 1)) * (W - 6);
  const Y = v => 3 + ((hi - v) / (hi - lo)) * (H - 8);
  g.beginPath();
  values.forEach((v, i) => i ? g.lineTo(X(i), Y(v)) : g.moveTo(X(i), Y(v)));
  if (fill) {
    g.save();
    g.lineTo(X(values.length - 1), H); g.lineTo(2, H); g.closePath();
    const grad = g.createLinearGradient(0, 0, 0, H);
    grad.addColorStop(0, rgba(col, 0.25));
    grad.addColorStop(1, rgba(col, 0));
    g.fillStyle = grad; g.fill();
    g.restore();
    g.beginPath();
    values.forEach((v, i) => i ? g.lineTo(X(i), Y(v)) : g.moveTo(X(i), Y(v)));
  }
  g.strokeStyle = col; g.lineWidth = 1.2; g.stroke();
}

// two-series comparison line (PORT analytics): series normalized by caller
export function compare(canvas, a, b, names = ['PORT', 'SPX'], dec = 1) {
  const dpr = window.devicePixelRatio || 1;
  const W = canvas.clientWidth || canvas.width, H = canvas.clientHeight || canvas.height;
  canvas.width = W * dpr; canvas.height = H * dpr;
  const g = canvas.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  // coerce: history bars that arrive as strings would throw on toFixed below
  const num = s => (s || []).map(Number).filter(Number.isFinite);
  a = num(a);
  b = b ? num(b) : b;
  if (!a || a.length < 2) return;
  const AMB = cssVar('--amber', '#ff9f1a');
  const series = [a, b].filter(Boolean);
  let lo = Infinity, hi = -Infinity;
  for (const s of series) for (const v of s) { if (v < lo) lo = v; if (v > hi) hi = v; }
  const pad = (hi - lo) * 0.08 || 1;
  lo -= pad; hi += pad;
  const X = i => 4 + (i / (a.length - 1)) * (W - 60);
  const Y = v => 6 + ((hi - v) / (hi - lo)) * (H - 24);
  g.strokeStyle = GRID;
  for (let k = 0; k <= 3; k++) {
    const y = 6 + k * (H - 24) / 3;
    g.beginPath(); g.moveTo(4, y); g.lineTo(W - 56, y); g.stroke();
    g.fillStyle = '#565b61'; g.font = '10px ui-monospace, Menlo, monospace'; g.textAlign = 'left';
    g.fillText((hi - (hi - lo) * k / 3).toFixed(dec), W - 52, y + 3);
  }
  const line = (s, color) => {
    g.strokeStyle = color; g.lineWidth = 1.3; g.beginPath();
    s.forEach((v, i) => i ? g.lineTo(X(i), Y(v)) : g.moveTo(X(i), Y(v)));
    g.stroke(); g.lineWidth = 1;
  };
  if (b) line(b, '#3fd2e8');
  line(a, AMB);
  g.font = '700 10px ui-monospace, Menlo, monospace';
  g.fillStyle = AMB; g.fillText(`${names[0]} ${a[a.length - 1].toFixed(dec)}`, 8, 12);
  if (b) { g.fillStyle = '#3fd2e8'; g.fillText(`${names[1]} ${b[b.length - 1].toFixed(dec)}`, 8, 24); }
}

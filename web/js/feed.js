// Server-Sent-Events feed: ticks + breaking news
import { store } from './data.js';

let es = null;
let want = new Set();
let subT = null;                     // debounce: symbol churn shouldn't reconnect-spam
let lastMsg = 0;                     // watchdog: freshness of the live stream
const tickSubs = new Set();
const pxHist = new Map();          // symbol -> recent live prints (watchlist sparks)
const newsSubs = new Set();
const statusSubs = new Set();
const alertSubs = new Set();

function same(a, b) {
  if (a.size !== b.size) return false;
  for (const s of a) if (!b.has(s)) return false;
  return true;
}

function connect() {
  if (es) { es.close(); es = null; }
  lastMsg = Date.now();
  const q = [...want].map(encodeURIComponent).join(',');
  es = new EventSource('/api/stream' + (q ? '?symbols=' + q : ''));
  es.onopen = () => { lastMsg = Date.now(); statusSubs.forEach(f => f('up')); };
  es.onerror = () => statusSubs.forEach(f => f('down'));
  es.onmessage = e => {
    lastMsg = Date.now();
    let m;
    try { m = JSON.parse(e.data); } catch { return; }
    if (m.type === 'tick') {
      // the stream is the highest-frequency untrusted input — validate shape
      // before it touches the store, or one bad message kills every subscriber
      if (!Array.isArray(m.quotes)) return;
      const clean = [];
      for (const qt of m.quotes) {
        if (!qt || typeof qt.symbol !== 'string' || !Number.isFinite(qt.px)) continue;
        clean.push(qt);
        store.set(qt.symbol, qt);
        let h = pxHist.get(qt.symbol);
        if (!h) { h = []; pxHist.set(qt.symbol, h); }
        const last = h[h.length - 1];
        if (last === undefined || last !== qt.px) {   // real prints only
          h.push(qt.px);
          if (h.length > 80) h.splice(0, h.length - 80);
        }
      }
      tickSubs.forEach(f => { try { f(clean); } catch { /* one bad panel can't kill the feed */ } });
    } else if (m.type === 'news') {
      if (m.item) newsSubs.forEach(f => { try { f(m.item); } catch { /* noop */ } });
    } else if (m.type === 'alert') {
      if (m.alert) alertSubs.forEach(f => { try { f(m.alert); } catch { /* noop */ } });
    }
  };
}

// watchdog: browsers throttle EventSource retries in backgrounded panes, and a
// silently-dead TCP stream never fires onerror at all — force a fresh stream
// whenever data goes stale for more than ~12s (server ticks every second).
setInterval(() => {
  if (want.size && Date.now() - lastMsg > 12000) connect();
}, 4000);

export function subscribe(symbols) {
  const next = new Set(symbols || []);
  if (same(next, want)) return;
    clearTimeout(subT);
  subT = setTimeout(() => {
    if (same(next, want)) return;      // skip if a newer subscribe already ran
    want = next;
    connect();
  }, 150);
}

export function onTick(f) { tickSubs.add(f); return () => tickSubs.delete(f); }
export function pxBuffer(sym) { return pxHist.get(sym) || []; }
export function onNews(f) { newsSubs.add(f); return () => newsSubs.delete(f); }
export function onStatus(f) { statusSubs.add(f); return () => statusSubs.delete(f); }
export function onAlert(f) { alertSubs.add(f); return () => alertSubs.delete(f); }

// API client + client-side quote cache

export const store = new Map();   // symbol -> latest quote object

export async function api(path) {
  // a hung backend must not leave LOADING spinners forever
  const r = await fetch(path, { signal: AbortSignal.timeout(20000) });
  let j;
  try {
    j = await r.json();
  } catch {
    if (!r.ok) throw new Error('HTTP ' + r.status);
    throw new Error('malformed response (not JSON)');
  }
  if (!r.ok) throw new Error((j && j.error) || ('HTTP ' + r.status));
  return j;
}

export async function getQuotes(symbols, withDesc = false) {
  if (!symbols.length) return [];
  const j = await api('/api/quotes?symbols=' + encodeURIComponent(symbols.join(',')) + (withDesc ? '&desc=1' : ''));
  if (!Array.isArray(j.quotes)) throw new Error('bad quotes payload');
  for (const q of j.quotes) if (q && q.symbol) store.set(q.symbol, q);
  return j.quotes;
}

export async function resolve(q) {
  if (!q) return [];
  const j = await api('/api/resolve?q=' + encodeURIComponent(q));
  return Array.isArray(j.matches) ? j.matches : [];
}

export async function getHistory(symbol, range) {
  return api('/api/history?symbol=' + encodeURIComponent(symbol) + '&range=' + encodeURIComponent(range));
}

export async function getNews(symbol) {
  const j = await api('/api/news' + (symbol ? '?symbol=' + encodeURIComponent(symbol) : ''));
  return { ...j, items: Array.isArray(j.items) ? j.items : [] };
}

export async function getMost() {
  const j = await api('/api/most');
  return { ...j, quotes: Array.isArray(j.quotes) ? j.quotes : [] };
}

export async function getStatus() {
  return api('/api/status');
}

export async function getScreen() {
  const j = await api('/api/screen');
  return { ...j, rows: Array.isArray(j.rows) ? j.rows : [] };
}

export async function getCurve() {
  return api('/api/curve');
}

export async function getBonds(sector) {
  return api('/api/bonds' + (sector ? '?sector=' + encodeURIComponent(sector) : ''));
}

export async function getBondAnalysis(symbol) {
  return api('/api/bonds/analysis?symbol=' + encodeURIComponent(symbol));
}

export async function getTrades(symbol) {
  return api('/api/trades?symbol=' + encodeURIComponent(symbol));
}

export async function getBook(symbol) {
  return api('/api/book?symbol=' + encodeURIComponent(symbol));
}

export async function getNewsSearch(q) {
  return api('/api/news_search?q=' + encodeURIComponent(q));
}

export async function getMtge() {
  return api('/api/mtge');
}

export async function getWirp() {
  return api('/api/wirp');
}

export async function getWhales() {
  return api('/api/whales');
}

export async function getWhale(fund) {
  return api('/api/whales?fund=' + encodeURIComponent(fund));
}

export async function getWhaleOverlap() {
  return api('/api/whales?view=overlap');
}

export async function getCongress(who) {
  return api('/api/congress' + (who ? '?who=' + encodeURIComponent(who) : ''));
}

export async function getCongressTop(days = 90) {
  return api('/api/congress?view=top&days=' + encodeURIComponent(days));
}

export async function getInsiders() {
  return api('/api/insiders');
}

export async function getCalendar(kind = 'earnings', days = 7) {
  return api('/api/calendar?kind=' + encodeURIComponent(kind) + '&days=' + encodeURIComponent(days));
}

export async function getMacro() {
  return api('/api/macro');
}

export async function getJobs(fresh = false) {
  return api('/api/jobs' + (fresh ? '?fresh=1' : ''));
}

export async function getScreenerAll() {
  return api('/api/screener_all');
}

export async function getMovers() {
  const j = await api('/api/movers');
  return {
    ...j,
    up: Array.isArray(j.up) ? j.up : [],
    down: Array.isArray(j.down) ? j.down : [],
    symbols: Array.isArray(j.symbols) ? j.symbols : [],
  };
}

export async function getAlpha() {
  return api('/api/alpha');
}

export async function startAlpha(market = 'nasdaq') {
  return api('/api/alpha/start?market=' + encodeURIComponent(market));
}

export async function getQull() {
  return api('/api/qull');
}

export async function getQullBars(sym) {
  return api('/api/qull/bars?sym=' + encodeURIComponent(sym));
}

export async function runQullBacktest() {
  return api('/api/qull/backtest?go=1');
}

export async function runBacktest() {
  return api('/api/alpha/backtest?go=1');
}

export async function getFund(symbol) {
  return api('/api/fund?symbol=' + encodeURIComponent(symbol));
}

export async function getStats() {
  return api('/api/stats');
}

export async function getEco() {
  return api('/api/eco');
}

export async function getOptions(symbol) {
  return api('/api/options?symbol=' + encodeURIComponent(symbol));
}

export async function getAlerts() {
  return api('/api/alerts');
}

export async function addAlert(symbol, op, px) {
  return api(`/api/alerts/add?symbol=${encodeURIComponent(symbol)}&op=${encodeURIComponent(op)}&px=${encodeURIComponent(px)}`);
}

export async function removeAlert(id) {
  return api('/api/alerts/remove?id=' + encodeURIComponent(id));
}

export async function clearAlerts() {
  return api('/api/alerts/clear');
}

export async function getPref(key) {
  const j = await api('/api/prefs?key=' + encodeURIComponent(key));
  return j.value;
}

export async function setPref(key, value) {
  const r = await fetch('/api/prefs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ key, value }),
  });
  if (!r.ok) throw new Error('prefs save failed');
}

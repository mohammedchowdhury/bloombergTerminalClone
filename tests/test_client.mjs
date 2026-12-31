// Client-side pure-function tests (node, no framework). Run: node tests/test_client.mjs
import { esc, fmtPx, fmtChg, fmtPct, fmtVol, fmtMoney, chgCls, tableRows, alignCloses, scanLabel } from '../web/js/util.js';
import { sma, ema } from '../web/js/charts.js';

let failures = 0;
function eq(actual, expected, label) {
  const ok = JSON.stringify(actual) === JSON.stringify(expected);
  if (!ok) { failures++; console.error(`FAIL ${label}: got ${JSON.stringify(actual)} want ${JSON.stringify(expected)}`); }
  else console.log(`ok   ${label}`);
}
function near(actual, expected, eps, label) {
  const ok = Math.abs(actual - expected) <= eps;
  if (!ok) { failures++; console.error(`FAIL ${label}: got ${actual} want ~${expected}`); }
  else console.log(`ok   ${label}`);
}
function ok(cond, label) {
  if (!cond) { failures++; console.error(`FAIL ${label}`); } else console.log(`ok   ${label}`);
}

// --- util ---
eq(esc('<a href="x">&"\'</a>'), '&lt;a href=&quot;x&quot;&gt;&amp;&quot;&#39;&lt;/a&gt;', 'esc escapes html');
eq(fmtPx(1234.5, 2), '1,234.50', 'fmtPx thousands + decimals');
eq(fmtPx(null, 2), '—', 'fmtPx null → em dash');
eq(fmtChg(3.5, 2), '+3.50', 'fmtChg positive sign');
eq(fmtChg(-0.5, 3), '-0.500', 'fmtChg negative');
eq(fmtPct(1.25), '+1.25%', 'fmtPct');
eq(fmtVol(1234567), '1.23M', 'fmtVol millions');
eq(fmtVol(0), '—', 'fmtVol zero');
eq(fmtVol(2500), '2.5K', 'fmtVol thousands');
eq(fmtMoney(4.87e12), '$4.87T', 'fmtMoney trillions');
eq(chgCls(0.01), 'up', 'chgCls up');
eq(chgCls(-0.01), 'dn', 'chgCls down');
eq(chgCls(0), '', 'chgCls flat');

// --- moving averages ---
near(sma([1, 2, 3, 4], 2)[1], 1.5, 1e-9, 'sma[1]');
near(sma([1, 2, 3, 4], 2)[3], 3.5, 1e-9, 'sma[3]');
eq(sma([1, 2, 3, 4], 2)[0], null, 'sma warmup null');
near(ema([10, 10, 10], 3)[2], 10, 1e-9, 'ema flat series');
ok(ema([1, 2, 3, 4, 5], 3)[4] > 4 && ema([1, 2, 3, 4, 5], 3)[4] < 5, 'ema trails last value');

// --- series alignment: crypto trades weekends, stocks do not ---
const bar = (d, c) => [d, c, c, c, c, 0];
eq(alignCloses([
  [bar('2026-12-24', 1), bar('2026-12-25', 2), bar('2026-12-26', 3), bar('2026-12-28', 4)],
  [bar('2026-12-24', 10), bar(Date.UTC(2026, 11, 28, 14, 30) / 1000, 40)],
]), [[1, 4], [10, 40]], 'alignCloses keeps shared dates only');
eq(alignCloses([[], [bar('2026-12-24', 1)]]), [[], []], 'alignCloses empty series');

const scan = { running: true, market: 'nasdaq', done: 1376, total: 4009, failed: 0 };
eq(scanLabel(scan).text, 'SCANNING NASDAQ 1,376 / 4,009 STOCKS · 34%', 'scanLabel running');
eq(scanLabel({ ...scan, resumes: 1798683600 }).cls, 'wait', 'scanLabel paused');
eq(scanLabel({ ...scan, done: 0, total: 0 }).text, 'SCAN NASDAQ STARTING', 'scanLabel starting');
eq(scanLabel({ running: false, finished: 0, done: 0 }).text, 'NO SCAN YET', 'scanLabel never');

// --- tableRows (CSV export helper) needs a DOM table: shim minimal enough ---
if (typeof document === 'undefined') {
  // crude DOM shim just for <table> parsing via regex-free structure is overkill;
  // tableRows is covered indirectly by browser verification. Note only.
  console.log('note DOM absent — tableRows exercised in browser suite');
}

if (failures) { console.error(`\n${failures} FAILURE(S)`); process.exit(1); }
console.log('\nall client tests passed');

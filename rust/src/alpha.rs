//! Full-market ALPHA scan: rank every listed name on 12-1 momentum, trend, low
//! volatility, volume quality, value and 52-week position; tag Qullamaggie-style
//! swing setups in the same pass; then walk both forward over the cached bars.
//!
//! Bars are cached on disk (12h) in the same files the Python server uses, and
//! a finished ranking survives a restart. Educational research, not advice.

use crate::market::{market, Bar};
use crate::prefs::{data_dir, write_atomic};
use crate::util::*;
use crate::{feeds, live};
use std::collections::{BTreeMap, HashMap, VecDeque};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{mpsc, Arc, LazyLock, Mutex};

const POOL: usize = 6;
const BAR_TTL: f64 = 12.0 * 3600.0;
const TOP_N: usize = 300;
const BUDGET_S: f64 = 90.0 * 60.0;
const ABORT_AFTER_FAILS: usize = 80;
const WAITING: &str = "nasdaq asked us to slow down — the scan resumes by itself";
const MIN_PX: f64 = 5.0;
const MIN_LIQ: f64 = 20e6;

struct State {
    running: bool,
    market: Option<String>,
    done: usize,
    total: usize,
    failed: usize,
    started: f64,
    finished: f64,
    error: Option<&'static str>,
    results: Vec<Value>,
    asof: String,
    quintiles: Value,
    qull: Vec<Value>,
    para: Vec<Value>,
    backtest: Value,
    qbt: Value,
    prev_ranks: HashMap<String, i64>,
    auto_next: f64,
}

static STATE: LazyLock<Mutex<State>> = LazyLock::new(|| Mutex::new(hydrate()));
static FILES: Mutex<()> = Mutex::new(()); // serializes read-modify-write of the stores

pub fn weights() -> Value {
    json!({"mom": 0.30, "trd": 0.20, "low": 0.10, "vlq": 0.10, "val": 0.20, "hi": 0.10})
}

pub fn state() -> Value {
    let s = lock(&STATE);
    json!({
        "running": s.running, "market": s.market, "done": s.done, "total": s.total, "failed": s.failed,
        "started": s.started, "finished": s.finished, "error": s.error, "results": s.results, "asof": s.asof,
        "quintiles": s.quintiles, "weights": weights(), "qull": s.qull, "para": s.para, "backtest": s.backtest,
        "qbt": s.qbt, "auto": {"enabled": s.auto_next > 0.0, "next": s.auto_next},
    })
}

/// Scan progress for the status bar: small enough to poll.
pub fn progress() -> Value {
    let resumes = live::nasdaq_resumes();
    let s = lock(&STATE);
    json!({"running": s.running, "market": s.market, "done": s.done, "total": s.total, "failed": s.failed,
           "finished": s.finished, "error": s.error, "resumes": resumes.filter(|_| s.running)})
}

pub fn study(key: &str) -> Value {
    let s = lock(&STATE);
    if key == "qbt" { s.qbt.clone() } else { s.backtest.clone() }
}

fn ranks_of(v: &Value) -> HashMap<String, i64> {
    v.as_object().into_iter().flatten().filter_map(|(k, r)| Some((k.clone(), r.as_f64()? as i64))).collect()
}

/// Start a scan. No-op while one is running.
pub fn start(market: &str) {
    let mk = if market.eq_ignore_ascii_case("all") { "all" } else { "nasdaq" };
    let prev = ranks_of(&read_json("alpha_last.json")[mk]["ranks"]);
    {
        let mut s = lock(&STATE);
        if s.running {
            return;
        }
        let old = std::mem::replace(&mut *s, blank());
        s.backtest = old.backtest;
        s.qbt = old.qbt;
        s.auto_next = old.auto_next;
        s.running = true;
        s.market = Some(mk.into());
        s.started = now();
        s.prev_ranks = prev;
    }
    std::thread::spawn(move || {
        let ok = std::panic::catch_unwind(|| scan(mk)).unwrap_or_else(|_| Err("scan failed — see server log"));
        let mut s = lock(&STATE);
        s.running = false;
        if s.finished == 0.0 {
            s.finished = now();
        }
        if let Err(e) = ok {
            s.error = Some(e);
        }
    });
}

// --- bars on disk ------------------------------------------------------------------

fn cache_path(sym: &str) -> PathBuf {
    let safe = |c: char| if c.is_ascii_uppercase() || c.is_ascii_digit() || c == '.' || c == '-' { c } else { '_' };
    let name: String = sym.chars().take(24).map(safe).collect();
    data_dir().join("alpha_cache").join(format!("{name}.json"))
}

fn read_bars(path: &PathBuf, max_age: f64) -> Option<Vec<Bar>> {
    let d: Value = serde_json::from_str(&std::fs::read_to_string(path).ok()?).ok()?;
    if d["v"] != 2 || now() - gf(&d, "t").unwrap_or(0.0) >= max_age {
        return None;
    }
    let one = |b: &Value| {
        let f = |i: usize| b[i].as_f64();
        Some(Bar::day(b[0].as_str()?, f(1)?, f(2)?, f(3)?, f(4)?, f(5).unwrap_or(0.0)))
    };
    Some(rows(&d, "bars").iter().filter_map(one).collect())
}

/// Symbols come from third-party JSON and end up in a URL: plain tickers only.
fn fetchable(sym: &str) -> bool {
    (1..=10).contains(&sym.len()) && sym.chars().all(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || c == '.' || c == '-')
}

/// About two years of daily bars: disk first, then the API.
fn bars_for(sym: &str) -> Vec<Bar> {
    if !fetchable(sym) {
        return vec![];
    }
    let path = cache_path(sym);
    if let Some(b) = read_bars(&path, BAR_TTL) {
        return b;
    }
    live::nasdaq_turn();
    let got = ["stocks", "etf"].iter().find_map(|c| live::nasdaq_history(sym, 800, c).ok().filter(|b| !b.is_empty()));
    let bars = got.filter(|b| b.len() >= 21).unwrap_or_default();
    if !bars.is_empty() {
        save_bars(&path, &bars);
    }
    bars
}

fn save_bars(path: &std::path::Path, bars: &[Bar]) {
    let body = json!({"v": 2, "t": now(), "bars": crate::market::bars_json(bars)});
    write_atomic(path, &body.to_string());
}

/// Does the quote carry on from the last saved bar? Its previous close must be
/// that bar's close: a missed session or a split breaks the match.
fn carries_on(last: &Bar, q: &live::Quote) -> bool {
    last.date() < q.day.as_str() && q.prev.is_some_and(|p| (p - last.c).abs() <= 0.0051)
}

/// The newest saved date that is directly followed by session `day`: there,
/// nearly every stock's previous close matches. One stock alone could match by
/// chance across a gap; hundreds cannot.
pub fn session_before(saved: &[(Vec<Bar>, live::Quote)], day: &str) -> Option<String> {
    let mut seen: BTreeMap<&str, (usize, usize)> = BTreeMap::new();
    for (bars, q) in saved.iter().filter(|(_, q)| q.day == day) {
        let Some(last) = bars.last().filter(|b| b.date() < day) else { continue };
        let e = seen.entry(last.date()).or_default();
        e.0 += 1;
        e.1 += usize::from(carries_on(last, q));
    }
    let (d, (n, hits)) = seen.into_iter().next_back()?;
    (n >= 20 && hits * 10 >= n * 8).then(|| d.to_string())
}

/// Bring saved bars up to date from one quote. False: only a download will do.
/// `before` is the session before the quote's; `closed` says its day is final.
pub fn top_up(bars: &mut Vec<Bar>, q: &live::Quote, before: Option<&str>, closed: bool) -> bool {
    let Some(last) = bars.last() else { return false };
    let same_day = last.date() == q.day;
    if same_day && (last.c - q.last).abs() <= 0.0051 {
        return true; // already has this session
    }
    if !same_day && !(before == Some(last.date()) && carries_on(last, q)) {
        return false;
    }
    if !closed {
        return !same_day; // complete through yesterday; today is still trading
    }
    let (Some(o), Some(h), Some(l), Some(v)) = (q.open, q.high, q.low, q.vol) else { return false };
    if o * h * l * v <= 0.0 || h < l {
        return false; // the feed clears the day's range overnight
    }
    if same_day {
        bars.pop(); // saved while that session was still trading
    }
    bars.push(Bar::day(&q.day, o, h.max(q.last), l.min(q.last), q.last, v));
    if bars.len() > 900 {
        bars.remove(0);
    }
    true
}

/// Update every saved chart from batched quotes (100 stocks a request), so a
/// daily scan downloads only new, split or long-unseen stocks.
fn top_up_all(syms: &[String]) {
    let saved: Vec<(String, Vec<Bar>)> = syms
        .iter()
        .filter(|s| fetchable(s))
        .filter_map(|s| Some((s.clone(), read_bars(&cache_path(s), 60.0 * 86400.0).filter(|b| !b.is_empty())?)))
        .collect();
    let quotes = live::fetch_cnbc(&saved.iter().map(|s| s.0.clone()).collect::<Vec<_>>());
    let (names, mut pairs): (Vec<String>, Vec<_>) =
        saved.into_iter().filter_map(|(s, b)| quotes.get(&s).map(|q| (s, (b, q.clone())))).unzip();
    let mut before: HashMap<String, Option<String>> = HashMap::new();
    for (_, q) in &pairs {
        if !before.contains_key(&q.day) {
            before.insert(q.day.clone(), session_before(&pairs, &q.day));
        }
    }
    let mut done = 0;
    for (sym, (bars, q)) in names.iter().zip(&mut pairs) {
        let closed = iso(&q.day).is_some_and(|d| now() > et_epoch(d, 16, 15) as f64);
        if top_up(bars, q, before[&q.day].as_deref(), closed) {
            save_bars(&cache_path(sym), bars);
            done += 1;
        }
    }
    eprintln!("alpha scan: {done} of {} saved charts brought up to date from batched quotes", names.len());
}

/// Hover previews: scan cache first, then one download at a time. Misses are
/// remembered for two minutes; old bars still beat an empty card.
pub fn hover_bars(sym: &str) -> Value {
    static MISS: LazyLock<Mutex<HashMap<String, f64>>> = LazyLock::new(Default::default);
    let sym = sym.to_uppercase();
    let path = cache_path(&sym);
    let mut bars = read_bars(&path, BAR_TTL).unwrap_or_default();
    if bars.is_empty() && fetchable(&sym) {
        let mut miss = lock(&MISS); // held across the fetch
        if miss.get(&sym).is_none_or(|t| *t <= now()) {
            bars = bars_for(&sym);
            if bars.is_empty() {
                bars = live::yahoo(&sym.replace('.', "-"), "1y", "1d").unwrap_or_default();
            }
            if bars.is_empty() {
                if miss.len() >= 1000 {
                    miss.clear();
                }
                miss.insert(sym, now() + 120.0);
            }
        }
    }
    if bars.is_empty() {
        bars = read_bars(&path, f64::INFINITY).unwrap_or_default();
    }
    crate::market::bars_json(&bars)
}

// --- factors -------------------------------------------------------------------------

fn mean(xs: &[f64]) -> f64 {
    xs.iter().sum::<f64>() / xs.len() as f64
}

fn stdev(xs: &[f64]) -> f64 {
    let m = mean(xs);
    (xs.iter().map(|x| (x - m).powi(2)).sum::<f64>() / xs.len() as f64).sqrt()
}

/// Mean of the `k` values ending just before index `end`.
fn sma(xs: &[f64], k: usize, end: usize) -> Option<f64> {
    (end >= k && end <= xs.len()).then(|| mean(&xs[end - k..end]))
}

/// Percent change over the last `k - 1` steps.
fn gain(c: &[f64], k: usize) -> Option<f64> {
    let base = *c.get(c.len().checked_sub(k)?)?;
    (base > 0.0).then(|| (c[c.len() - 1] / base - 1.0) * 100.0)
}

#[derive(Clone, Default, Debug)]
pub struct Factors {
    pub mom: Option<f64>,
    pub trd: Option<f64>,
    pub vol: Option<f64>,
    pub vlq: Option<f64>,
    pub hi: Option<f64>,
    pub fwd: Option<f64>,
    pub adv_usd: f64,
    pub pe: Option<f64>,
    pub dy: Option<f64>,
}

/// Share of the available trend checks that pass, 0-100.
fn trend(px: f64, s50: Option<f64>, s200: Option<f64>, month_ago: f64) -> f64 {
    let checks = [s50.map(|m| px > m), s200.map(|m| px > m), s50.zip(s200).map(|(a, b)| a > b), Some(px > month_ago)];
    let known: Vec<bool> = checks.into_iter().flatten().collect();
    known.iter().filter(|x| **x).count() as f64 / known.len() as f64 * 100.0
}

fn vol_quality(c: &[f64], v: &[f64]) -> Option<f64> {
    let (mut up, mut tot) = (0.0, 0.0);
    for i in c.len() - 63..c.len() {
        tot += v[i];
        if c[i] >= c[i - 1] {
            up += v[i];
        }
    }
    (tot > 0.0).then(|| up / tot * 100.0)
}

fn in_range(px: f64, w: &[f64]) -> Option<f64> {
    let (hi, lo) = (fmax(w.iter().copied()), fmin(w.iter().copied()));
    (hi > lo).then(|| (px - lo) / (hi - lo) * 100.0)
}

/// A factor exists only when the name has its full window: momentum over five
/// IPO weeks must not compete with a true twelve-month one.
pub fn factors(bars: &[Bar], pe: Option<f64>, dy: Option<f64>) -> Option<Factors> {
    let used: Vec<&Bar> = bars.iter().filter(|b| b.c > 0.0).collect();
    let c: Vec<f64> = used.iter().map(|b| b.c).collect();
    let v: Vec<f64> = used.iter().map(|b| b.v).collect();
    let n = c.len();
    if n < 21 {
        return None;
    }
    let (px, month) = (c[n - 1], c[n - 21]);
    let rets = || (n - 126..n).map(|i| c[i] / c[i - 1] - 1.0).collect::<Vec<_>>();
    Some(Factors {
        mom: (n >= 252).then(|| (month / c[n - 252] - 1.0) * 100.0),
        trd: Some(trend(px, sma(&c, 50, n), sma(&c, 200, n), month)),
        vol: (n > 126).then(|| stdev(&rets()) * 252f64.sqrt() * 100.0),
        vlq: if n > 63 { vol_quality(&c, &v) } else { None },
        hi: if n >= 252 { in_range(px, &c[n - 252..]) } else { None },
        fwd: Some((px / month - 1.0) * 100.0), // the month momentum skips
        adv_usd: mean(&v[n - 20..]) * px,
        pe: pe.filter(|p| *p > 0.0 && *p < 200.0),
        dy: dy.filter(|d| *d > 0.0),
    })
}

/// Percentile lookup over one column: sort once, then binary search.
pub struct Ranker(Vec<f64>);

impl Ranker {
    pub fn new(vals: impl IntoIterator<Item = Option<f64>>) -> Ranker {
        let mut v: Vec<f64> = vals.into_iter().flatten().filter(|x| !x.is_nan()).collect();
        v.sort_by(f64::total_cmp);
        Ranker(v)
    }

    /// Exact percentile, or None without a value.
    fn frac(&self, v: Option<f64>) -> Option<f64> {
        let v = v.filter(|x| !x.is_nan() && !self.0.is_empty())?;
        Some(self.0.partition_point(|x| *x < v) as f64 / self.0.len() as f64 * 100.0)
    }

    /// Whole-number percentile; missing is a neutral 50.
    pub fn pct(&self, v: Option<f64>) -> f64 {
        self.frac(v).map_or(50.0, f64::round_ties_even)
    }

    fn opt(&self, v: Option<f64>) -> Option<f64> {
        v.map(|x| self.pct(Some(x)))
    }
}

// --- Qullamaggie-style setups ------------------------------------------------------------

/// Point-in-time inputs shared by the live screen and the event study, so the
/// two can never drift apart.
#[derive(Default, Clone, Copy)]
struct Pit {
    px: f64,
    sma20: Option<f64>,
    sma50: Option<f64>,
    sma200: Option<f64>,
    sma200p: Option<f64>,
    sma20p: Option<f64>,
    hi52: f64,
    lo52: f64,
    hi100: f64,
    rng5: Option<f64>,
    lo10: f64,
    volx: Option<f64>,
    g10: Option<f64>,
    g2m: Option<f64>,
}

const TT: [&str; 5] = ["px > SMA50", "SMA50 > SMA200", "SMA200 rising", "≥30% above 52w low", "within 25% of 52w high"];

fn setups(p: &Pit) -> ([bool; 5], Vec<&'static str>) {
    let above50 = p.sma50.is_some_and(|s| p.px > s);
    let tt = [
        above50,
        p.sma50.zip(p.sma200).is_some_and(|(a, b)| a > b),
        p.sma200.zip(p.sma200p).is_none_or(|(a, b)| a > b),
        p.lo52 > 0.0 && p.px >= 1.30 * p.lo52,
        p.px >= 0.75 * p.hi52,
    ];
    let mut out = Vec::new();
    let over20 = p.sma20.is_some_and(|s| p.px > s && p.sma20p.is_none_or(|q| s >= q));
    if p.g10.is_some_and(|g| g >= 20.0) && over20 {
        out.push("BURST"); // 20%+ in two weeks, riding a rising SMA20
    }
    if tt.iter().all(|x| *x) {
        if p.px >= 0.97 * p.hi100 && p.rng5.is_some_and(|r| r <= 7.0) {
            // tight at the highs, with or without volume expansion today
            out.push(if p.volx.is_some_and(|v| v >= 1.3) { "BREAKOUT" } else { "FLAT TOP" });
        }
        let first_test =
            p.sma20.zip(p.sma20p).is_some_and(|(s, q)| s > q && p.px <= s * 1.05 && p.lo10 <= s * 1.02);
        if p.g2m.is_some_and(|g| g >= 25.0) && first_test && above50 {
            out.push("PULLBACK");
        }
        if p.g2m.is_some_and(|g| g >= 100.0) {
            out.push("HTF"); // high tight flag: doubled and still holding
        }
    }
    (tt, out)
}

fn bonus(setup: &str) -> f64 {
    match setup {
        "BREAKOUT" | "HTF" => 100.0,
        "BURST" => 85.0,
        "PULLBACK" => 70.0,
        "FLAT TOP" => 60.0,
        _ => 25.0,
    }
}

/// Swing metrics for one name, plus its setups if it passes the gates.
#[derive(Clone, Default, Debug)]
pub struct Swing {
    g5: Option<f64>,
    g1m: Option<f64>,
    g3m: Option<f64>,
    rng5: Option<f64>,
    volx: Option<f64>,
    atr: Option<f64>,
    off_hi: Option<f64>,
    adv_usd: f64,
    pub setups: Vec<&'static str>,
    tt: [bool; 5],
}

/// `live` is the streaming price when the name is on the feed.
pub fn swing(bars: &[Bar], live: Option<f64>) -> Option<Swing> {
    let used: Vec<&Bar> = bars.iter().filter(|b| b.c > 0.0).collect();
    let col = |f: fn(&Bar) -> f64| used.iter().map(|b| f(b)).collect::<Vec<f64>>();
    let (h, l, c, v) = (col(|b| b.h), col(|b| b.l), col(|b| b.c), col(|b| b.v));
    let n = c.len();
    if n < 6 {
        return None;
    }
    let last = |xs: &[f64], k: usize| xs[n.saturating_sub(k)..].to_vec();
    let (hi, lo) = (|k| fmax(last(&h, k)), |k| fmin(last(&l, k)));
    let base50 = if n >= 51 { mean(&v[n - 51..n - 1]) } else { 0.0 };
    let tr = |i: usize| (h[i] - l[i]).max((h[i] - c[i - 1]).abs()).max((l[i] - c[i - 1]).abs());
    let trs: Vec<f64> = (n.saturating_sub(14).max(1)..n).map(tr).collect();
    let px = c[n - 1];
    let adv20 = mean(&last(&v, 20));
    let mut s = Swing {
        g5: gain(&c, 6),
        g1m: gain(&c, 22),
        g3m: gain(&c, 64),
        rng5: (lo(5) > 0.0).then(|| (hi(5) / lo(5) - 1.0) * 100.0),
        volx: (base50 > 0.0).then(|| v[n - 1] / base50),
        atr: Some(rd(mean(&trs) / px * 100.0, 2)),
        off_hi: (hi(252) > 0.0).then(|| rd((px / hi(252) - 1.0) * 100.0, 1)),
        adv_usd: adv20 * px,
        ..Default::default()
    };
    let p = live.filter(|x| *x > 0.0).unwrap_or(px);
    if n >= 60 && p >= MIN_PX && adv20 * p >= MIN_LIQ {
        let pit = Pit {
            px: p,
            sma20: sma(&c, 20, n),
            sma50: sma(&c, 50, n),
            sma200: sma(&c, 200, n),
            sma200p: sma(&c, 200, n - 10),
            sma20p: sma(&c, 20, n - 10),
            hi52: hi(252),
            lo52: lo(252),
            hi100: hi(100),
            rng5: s.rng5,
            lo10: lo(10),
            volx: s.volx,
            g10: gain(&c, 11),
            g2m: gain(&c, 43),
        };
        (s.tt, s.setups) = setups(&pit);
        if !s.setups.is_empty() {
            s.off_hi = Some(rd((p / pit.hi52 - 1.0) * 100.0, 1));
            s.atr = Some(rd(mean(&trs) / p * 100.0, 2));
            s.adv_usd = adv20 * p;
        }
    }
    Some(s)
}

// --- scan -----------------------------------------------------------------------------------

struct Row {
    sym: String,
    disp: Option<String>,
    name: String,
    etf: bool,
    sect: String,
    f: Factors,
    s: Swing,
    px: Value,
    chg: Value,
    pct: Value,
    dec: Value,
}

/// Terminal symbol for a screener ticker when the live feed carries it.
fn feed_sym(m: &crate::market::Market, t: &str) -> Option<String> {
    let forms = [t.to_string(), t.replace('.', "-"), t.replace('-', ".")];
    let us = forms.iter().map(|f| format!("{f} US Equity")).find(|s| m.uni.contains_key(s));
    us.or_else(|| m.uni.keys().find(|s| code(s) == t).cloned())
}

fn make_row(r: &Value, bars: &[Bar]) -> Option<Row> {
    let sym = gs(r, "symbol");
    let (disp, q) = {
        let mut m = market();
        let d = feed_sym(&m, sym);
        let q = d.as_deref().and_then(|s| m.quote(s));
        (d, q)
    };
    let from = |k: &str, other: Value| q.as_ref().map_or(other, |q| q[k].clone());
    let qf = |k: &str| q.as_ref().and_then(|q| gf(q, k));
    let sector = gs(r, "sector").to_uppercase();
    Some(Row {
        f: factors(bars, qf("pe"), qf("dy"))?,
        s: swing(bars, qf("px"))?,
        name: q.as_ref().map_or(gs(r, "name"), |q| gs(q, "name")).to_string(),
        etf: sector == "ETF" || q.as_ref().is_some_and(|q| gs(q, "sector") == "ETF"),
        px: from("px", json!(bars.last()?.c)),
        chg: from("chg", r["chg"].clone()),
        pct: from("pct", r["pct"].clone()),
        dec: from("dec", json!(2)),
        sym: sym.into(),
        disp,
        sect: sector,
    })
}

fn scan(mk: &'static str) -> Result<(), &'static str> {
    let begun = now();
    let snap = loop {
        match feeds::all_stocks(mk) {
            Ok(s) => break s,
            Err(_) if live::nasdaq_paused() && now() - begun < BUDGET_S => {
                lock(&STATE).error = Some(WAITING);
                while live::nasdaq_paused() {
                    sleep(5.0);
                }
            }
            Err(e) => {
                eprintln!("alpha scan: {e}");
                return Err("screener feed unavailable — try RESCAN later");
            }
        }
    };
    let mut list: Vec<Value> = rows(&snap, "rows").iter().filter(|r| gf(r, "px").is_some_and(|p| p > 0.0)).cloned().collect();
    // biggest dollar volume first: partial rankings are useful early
    let dollar = |r: &Value| gf(r, "volume").unwrap_or(0.0) * gf(r, "px").unwrap_or(0.0);
    list.sort_by(|a, b| dollar(b).total_cmp(&dollar(a)));
    let total = list.len();
    let started = {
        let mut s = lock(&STATE);
        s.total = total;
        s.asof = gs(&snap, "asof").into();
        s.error = None;
        s.started = now(); // waiting for the feed does not use up the scan's time
        s.started
    };
    if total == 0 {
        return Err("screener feed returned no rows");
    }
    top_up_all(&list.iter().map(|r| gs(r, "symbol").to_string()).collect::<Vec<_>>());
    let list = Arc::new(list);
    let next = Arc::new(AtomicUsize::new(0));
    let stop = Arc::new(AtomicBool::new(false));
    let (tx, rx) = mpsc::channel();
    for _ in 0..POOL {
        let (list, next, stop, tx) = (list.clone(), next.clone(), stop.clone(), tx.clone());
        std::thread::spawn(move || {
            while !stop.load(Ordering::Relaxed) {
                let Some(r) = list.get(next.fetch_add(1, Ordering::Relaxed)) else { break };
                let mut bars = bars_for(gs(r, "symbol"));
                // refused or stalled is not a bad ticker: wait, then ask again
                while bars.is_empty() && live::nasdaq_paused() && !stop.load(Ordering::Relaxed) {
                    sleep(5.0);
                    if !live::nasdaq_paused() {
                        bars = bars_for(gs(r, "symbol"));
                    }
                }
                let row = if bars.is_empty() { None } else { make_row(r, &bars) };
                if tx.send(row).is_err() {
                    break;
                }
            }
        });
    }
    drop(tx);
    let hist = rows(&read_json("alpha_hist.json"), mk).to_vec();
    let (mut got, mut failed, mut tries) = (Vec::new(), 0, 0usize);
    let mut stopped = None;
    loop {
        match rx.recv_timeout(std::time::Duration::from_secs(10)) {
            Ok(Some(r)) => {
                lock(&STATE).error = None;
                got.push(r);
            }
            Ok(None) => failed += 1,
            Err(mpsc::RecvTimeoutError::Timeout) if now() - started > BUDGET_S => {}
            Err(mpsc::RecvTimeoutError::Timeout) => {
                if live::nasdaq_paused() {
                    lock(&STATE).error = Some(WAITING);
                }
                continue;
            }
            Err(mpsc::RecvTimeoutError::Disconnected) => break,
        }
        tries += 1;
        {
            let mut s = lock(&STATE);
            (s.done, s.failed) = (tries, failed);
        }
        if tries <= 100 && failed > ABORT_AFTER_FAILS {
            stopped = Some("upstream chart API failing — scan aborted, try RESCAN later");
        } else if now() - started > BUDGET_S {
            stopped = Some("time budget reached — RESCAN continues from cache");
        }
        if stopped.is_some() {
            stop.store(true, Ordering::Relaxed);
            break;
        }
        // re-ranking everything gets dearer as the list grows: publish less often
        if tries % 25.max(got.len() / 8) == 0 {
            publish(&got, tries, total, failed, &hist);
        }
    }
    publish(&got, if stopped.is_some() { tries } else { total }, total, failed, &hist);
    {
        let mut s = lock(&STATE);
        s.error = stopped;
        s.finished = now();
        s.running = false;
    }
    save_scan(mk);
    start_study("backtest");
    start_study("qbt");
    Ok(())
}

fn round_opt(v: Option<f64>, d: usize) -> Option<f64> {
    v.map(|x| rd(x, d))
}

/// Rank change against the newest snapshot at least five days old.
fn week_change(hist: &[Value], sym: &str, rank: i64) -> (Option<i64>, bool) {
    let old = hist.iter().take_while(|e| now() - gf(e, "t").unwrap_or(0.0) >= 5.0 * 86400.0).last();
    let Some(e) = old else { return (None, false) };
    let was = gf(&e["ranks"], sym);
    (was.map(|r| r as i64 - rank), was.is_none())
}

fn publish(got: &[Row], done: usize, total: usize, failed: usize, hist: &[Value]) {
    let col = |f: fn(&Row) -> Option<f64>| Ranker::new(got.iter().map(f));
    let (mom, trd, vol) = (col(|r| r.f.mom), col(|r| r.f.trd), col(|r| r.f.vol));
    let (vlq, hi) = (col(|r| r.f.vlq), col(|r| r.f.hi));
    let (pe, dy) = (col(|r| r.f.pe), col(|r| r.f.dy));
    let (g5, rng5) = (col(|r| r.s.g5), col(|r| r.s.rng5));
    let (volx, atr) = (col(|r| r.s.volx), col(|r| r.s.atr));
    struct Scored<'a> {
        r: &'a Row,
        p: [Option<f64>; 6], // mom trd low vlq val hi
        score: i64,
        para: i64,
    }
    let mut ranked: Vec<Scored> = got
        .iter()
        .map(|r| {
            let f = &r.f;
            let inv = |x: Option<f64>| x.map(|p| 100.0 - p);
            // value blends only the parts a name actually has
            let parts: Vec<f64> = [inv(pe.opt(f.pe)), dy.opt(f.dy)].into_iter().flatten().collect();
            let val = (!parts.is_empty()).then(|| mean(&parts));
            let p = [mom.opt(f.mom), trd.opt(f.trd), inv(vol.opt(f.vol)), vlq.opt(f.vlq), val, hi.opt(f.hi)];
            let score = p.iter().zip([0.30, 0.20, 0.10, 0.10, 0.20, 0.10]).map(|(x, w)| w * x.unwrap_or(50.0)).sum();
            // traits that precede big swings: setup, acceleration, tightness,
            // volume expansion, 52-week position, range
            let tag = r.s.setups.iter().map(|s| bonus(s)).fold(25.0, f64::max);
            let para = 0.30 * tag
                + 0.20 * g5.pct(r.s.g5)
                + 0.15 * (100.0 - rng5.pct(r.s.rng5))
                + 0.15 * volx.pct(r.s.volx)
                + 0.10 * hi.pct(f.hi)
                + 0.10 * atr.pct(r.s.atr);
            Scored { r, p, score: ri(score), para: ri(para) }
        })
        .collect();
    ranked.sort_by_key(|s| -s.score);
    let quote = |r: &Row| [("px", &r.px), ("chg", &r.chg), ("pct", &r.pct), ("dec", &r.dec)].map(|(k, v)| (k, v.clone()));
    let prev = lock(&STATE).prev_ranks.clone();
    let results: Vec<Value> = ranked
        .iter()
        .take(TOP_N)
        .zip(1i64..)
        .map(|(s, rank)| {
            let (r, f, p) = (s.r, &s.r.f, s.p);
            let (d7, d7new) = week_change(hist, &r.sym, rank);
            let mut o = json!({
                "sym": r.sym, "disp": r.disp, "name": r.name, "kind": if r.etf { "ETF" } else { "EQ" }, "sect": r.sect,
                "score": s.score, "onfeed": r.disp.is_some(), "dRank": prev.get(&r.sym).map(|x| x - rank), "d7": d7, "d7new": d7new,
                "mom": p[0], "trd": p[1], "low": p[2], "vlq": p[3], "val": p[4], "hi": p[5],
                "momRaw": round_opt(f.mom, 1), "trdRaw": round_opt(f.trd, 1), "vlqRaw": round_opt(f.vlq, 1),
                "hiRaw": round_opt(f.hi, 1), "annVol": round_opt(f.vol, 1), "advUsd": ri(f.adv_usd), "pe": f.pe, "dy": f.dy,
            });
            for (k, v) in quote(r) {
                o[k] = v;
            }
            o
        })
        .collect();
    let swing_row = |s: &Scored| {
        let (r, w) = (s.r, &s.r.s);
        let tagged = !w.setups.is_empty();
        let miss: Vec<&str> = TT.iter().zip(w.tt).filter(|(_, ok)| tagged && !ok).map(|(n, _)| *n).take(2).collect();
        let mut o = json!({
            "sym": r.sym, "disp": r.disp, "name": r.name, "onfeed": r.disp.is_some(), "sect": r.sect, "pscore": s.para,
            "setups": w.setups, "tt": tagged && w.tt.iter().all(|x| *x), "ttMiss": miss,
            "g1m": round_opt(w.g1m, 1), "g3m": round_opt(w.g3m, 1), "atrPct": w.atr, "advUsd": ri(w.adv_usd),
            "offHi": w.off_hi, "volX": round_opt(w.volx, 2),
        });
        for (k, v) in quote(r) {
            o[k] = v;
        }
        o
    };
    let mut tagged: Vec<&Scored> = ranked.iter().filter(|s| !s.r.s.setups.is_empty()).collect();
    let g3 = |s: &Scored| s.r.s.g3m.unwrap_or(f64::NEG_INFINITY);
    tagged.sort_by(|a, b| b.r.s.setups.len().cmp(&a.r.s.setups.len()).then(g3(b).total_cmp(&g3(a))));
    let mut para: Vec<&Scored> = ranked.iter().collect();
    para.sort_by_key(|s| -s.para);
    let qull = tagged.into_iter().take(400).map(swing_row).collect();
    let para = para.into_iter().take(100).map(swing_row).collect();
    let quintiles = quintiles(got);
    let mut s = lock(&STATE);
    (s.done, s.total, s.failed) = (done, total, failed);
    (s.results, s.qull, s.para, s.quintiles) = (results, qull, para, quintiles);
}

/// Return over the skipped month, by momentum quintile. In-sample: it shows
/// internal consistency, not tradable performance.
fn quintiles(got: &[Row]) -> Value {
    let mut pts: Vec<(f64, f64)> = got.iter().filter_map(|r| r.f.mom.zip(r.f.fwd)).collect();
    if pts.len() < 25 {
        return Value::Null;
    }
    pts.sort_by(|a, b| a.0.total_cmp(&b.0));
    let mut q = vec![Vec::new(); 5];
    for (i, p) in pts.iter().enumerate() {
        q[i * 5 / pts.len()].push(p.1);
    }
    json!({"q": q.iter().map(|b| rd(mean(b), 2)).collect::<Vec<_>>(), "n": pts.len()})
}

// --- studies over the cached bars --------------------------------------------------------------

/// Compute a study in the background; one at a time per kind.
pub fn start_study(kind: &'static str) {
    {
        let mut s = lock(&STATE);
        let slot = if kind == "qbt" { &mut s.qbt } else { &mut s.backtest };
        if slot["running"] == true {
            return;
        }
        *slot = json!({"running": true, "error": null});
    }
    std::thread::spawn(move || {
        let run = || if kind == "qbt" { event_study(&deep(140)) } else { walk_forward(&deep(390)) };
        let mut res = std::panic::catch_unwind(run).unwrap_or_else(|_| json!({"error": "backtest failed — see server log"}));
        res["running"] = json!(false);
        res["finished"] = json!(now());
        let mk = {
            let mut s = lock(&STATE);
            if kind == "qbt" {
                s.qbt = res.clone();
            } else {
                s.backtest = res.clone();
            }
            s.market.clone()
        };
        if let (None, Some(mk)) = (res.get("error"), mk) {
            update_json("alpha_last.json", |d| {
                if d[&mk].is_object() {
                    d[&mk][kind] = res;
                }
            });
        }
    });
}

/// Every cached name with at least `min` bars.
fn deep(min: usize) -> Vec<Vec<Bar>> {
    let dir = std::fs::read_dir(data_dir().join("alpha_cache"));
    let paths: Vec<PathBuf> = dir.into_iter().flatten().flatten().map(|e| e.path()).filter(|p| p.extension().is_some_and(|x| x == "json")).collect();
    let load = |p: &PathBuf| {
        let mut b = read_bars(p, f64::INFINITY).filter(|b| b.len() >= min && b.iter().all(|b| b.c > 0.0))?;
        b.sort_by(|a, b| a.date().cmp(b.date()));
        Some(b)
    };
    par_map(&paths, 4, load).into_iter().flatten().collect()
}

/// One name aligned on the shared calendar: days before its first bar are cut,
/// gaps carry the last bar forward.
struct Aligned {
    first: usize,
    h: Vec<f64>,
    l: Vec<f64>,
    c: Vec<f64>,
    v: Vec<f64>,
}

fn align(series: &[Vec<Bar>]) -> (Vec<String>, Vec<Aligned>) {
    let cal: Vec<String> = series.iter().max_by_key(|s| s.len()).map_or(vec![], |s| s.iter().map(|b| b.date().into()).collect());
    let one = |s: &Vec<Bar>| {
        let mut a = Aligned { first: cal.len(), h: vec![], l: vec![], c: vec![], v: vec![] };
        let mut j = 0;
        for (i, d) in cal.iter().enumerate() {
            while j < s.len() && s[j].date() <= d.as_str() {
                j += 1;
            }
            if j > 0 {
                a.first = a.first.min(i);
                let b = &s[j - 1];
                a.h.push(b.h);
                a.l.push(b.l);
                a.c.push(b.c);
                a.v.push(b.v);
            }
        }
        a
    };
    let out = series.iter().map(one).collect();
    (cal, out)
}

/// Monthly rebalance on the price/volume factors using only data up to that
/// day: top ten equal-weight against every eligible name.
pub fn walk_forward(series: &[Vec<Bar>]) -> Value {
    const STEP: usize = 21;
    const TOP: usize = 10;
    if series.is_empty() {
        return json!({"error": "no cached bar history to test"});
    }
    let (cal, names) = align(series);
    let n = cal.len();
    if n < 252 + 2 * STEP {
        return json!({"error": "not enough deep bar history — RESCAN extends coverage"});
    }
    let (mut curve, mut model, mut bench, mut elig) = (vec![], vec![], vec![], 0);
    let (mut eq_m, mut eq_b) = (1.0, 1.0);
    for i in (252..n - STEP).step_by(STEP) {
        let mut fs: Vec<([Option<f64>; 5], f64)> = Vec::new();
        for a in &names {
            let Some(t) = i.checked_sub(a.first).filter(|t| *t >= 252) else { continue };
            let (c, v) = (&a.c[..=t], &a.v[..=t]);
            let (px, month) = (c[t], c[t - 21]);
            let rets: Vec<f64> = (t - 124..=t).map(|k| c[k] / c[k - 1] - 1.0).collect();
            let f = [
                Some((month / c[t - 252] - 1.0) * 100.0),
                Some(trend(px, sma(c, 50, t + 1), sma(c, 200, t + 1), month)),
                Some(stdev(&rets)),
                vol_quality(c, v),
                in_range(px, &c[t - 251..]),
            ];
            fs.push((f, a.c[t + STEP] / px - 1.0));
        }
        if fs.len() < TOP + 1 {
            continue;
        }
        let ranks: Vec<Ranker> = (0..5).map(|k| Ranker::new(fs.iter().map(|x| x.0[k]))).collect();
        let score = |f: &[Option<f64>; 5]| -> f64 {
            let w = [0.30, 0.20, 0.10, 0.10, 0.10]; // value has no point-in-time data
            let tot: f64 = w.iter().sum();
            let pct = |k: usize| ranks[k].frac(f[k]).unwrap_or(50.0);
            (0..5).map(|k| w[k] / tot * if k == 2 { 100.0 - pct(k) } else { pct(k) }).sum()
        };
        let mut by: Vec<(f64, f64)> = fs.iter().map(|(f, r)| (score(f), *r)).collect();
        by.reverse(); // ties go to the later name, as in the Python version
        by.sort_by(|a, b| b.0.total_cmp(&a.0));
        let rm = by[..TOP].iter().map(|x| x.1).sum::<f64>() / TOP as f64;
        let rb = by.iter().map(|x| x.1).sum::<f64>() / by.len() as f64;
        eq_m *= 1.0 + rm;
        eq_b *= 1.0 + rb;
        model.push(rm);
        bench.push(rb);
        elig += fs.len();
        curve.push(json!({"t": cal[i], "m": rd(eq_m * 100.0, 2), "b": rd(eq_b * 100.0, 2)}));
    }
    if curve.is_empty() {
        return json!({"error": "no complete rebalances yet — deep caches still filling (RESCAN extends them)"});
    }
    let stats = |r: &[f64]| {
        let (mut e, mut peak, mut dd) = (1.0f64, 1.0f64, 0.0f64);
        for x in r {
            e *= 1.0 + x;
            peak = peak.max(e);
            dd = dd.min(e / peak - 1.0);
        }
        let sd = stdev(r);
        json!({"ann": rd(mean(r) * 1200.0, 1), "sharpe": (sd > 0.0).then(|| rd(mean(r) / sd * 12f64.sqrt(), 2)),
               "maxdd": rd(dd * 100.0, 1)})
    };
    let wins = model.iter().zip(&bench).filter(|(a, b)| a >= b).count();
    json!({
        "n": curve.len(), "coverage": series.len(), "avgElig": ri(elig as f64 / curve.len() as f64),
        "stats": {"model": stats(&model), "bench": stats(&bench), "totalM": rd((eq_m - 1.0) * 100.0, 1),
                  "totalB": rd((eq_b - 1.0) * 100.0, 1), "hit": ri(wins as f64 / curve.len() as f64 * 100.0)},
        "curve": curve,
        "note": "WALK-FORWARD · MONTHLY REBALANCE · TOP-10 EQUAL-WEIGHT VS EQUAL-WEIGHT UNIVERSE · PRICE/VOLUME FACTORS ONLY (80% OF MODEL WEIGHT — VALUE HAS NO POINT-IN-TIME FUNDAMENTALS) · UNIVERSE = TODAY'S LISTINGS (SURVIVORSHIP BIAS INFLATES EVERYTHING) · NAMES WITH ≥2Y OF CACHED BARS ONLY",
    })
}

/// Rolling maximum over up to `w` values (monotonic queue).
pub fn roll_max(xs: &[f64], w: usize) -> Vec<f64> {
    let mut q: VecDeque<usize> = VecDeque::new();
    let mut out = Vec::with_capacity(xs.len());
    for (i, x) in xs.iter().enumerate() {
        while q.back().is_some_and(|b| xs[*b] <= *x) {
            q.pop_back();
        }
        q.push_back(i);
        if q[0] + w <= i {
            q.pop_front();
        }
        out.push(xs[q[0]]);
    }
    out
}

fn roll_min(xs: &[f64], w: usize) -> Vec<f64> {
    let neg: Vec<f64> = xs.iter().map(|x| -x).collect();
    roll_max(&neg, w).into_iter().map(|x| -x).collect()
}

fn prefix(xs: &[f64]) -> Vec<f64> {
    let mut acc = 0.0;
    std::iter::once(0.0).chain(xs.iter().map(|x| { acc += x; acc })).collect()
}

#[derive(Default)]
struct Hits {
    n: usize,
    fw5: Vec<f64>,
    fw10: Vec<f64>,
    fw21: Vec<f64>,
    base10: Vec<f64>,
    base_para: Vec<f64>,
}

/// Every past day a setup matched: what happened over the next 5/10/21 sessions,
/// against every name passing the same gates that day.
pub fn event_study(series: &[Vec<Bar>]) -> Value {
    if series.is_empty() {
        return json!({"error": "no cached bar history to test"});
    }
    let (cal, names) = align(series);
    let n = cal.len();
    if n < 90 {
        return json!({"error": "not enough deep bar history — RESCAN extends coverage"});
    }
    let sums: Vec<(Vec<f64>, Vec<f64>)> = names.iter().map(|a| (prefix(&a.c), prefix(&a.v))).collect();
    // local index t, tradable price and liquidity
    let gate = |k: usize, t: usize| {
        let (px, pv) = (names[k].c[t], &sums[k].1);
        let w = 20.min(t + 1);
        px >= MIN_PX && (pv[t + 1] - pv[t + 1 - w]) / w as f64 * px >= MIN_LIQ
    };
    let fwd = |k: usize, t: usize, w: usize| Some(names[k].c.get(t + w)? / names[k].c[t] - 1.0);
    // same-day equal-weight baselines: (sum, count) at 10 days; (count, +25%) at 21
    let mut b10 = vec![(0.0, 0.0); n];
    let mut b21 = vec![(0.0, 0.0); n];
    for (k, a) in names.iter().enumerate() {
        for t in 0..a.c.len() {
            if a.first + t < 1 || !gate(k, t) {
                continue;
            }
            let day = a.first + t;
            if let Some(r) = fwd(k, t, 10) {
                b10[day] = (b10[day].0 + r, b10[day].1 + 1.0);
            }
            if let Some(r) = fwd(k, t, 21) {
                b21[day] = (b21[day].0 + 1.0, b21[day].1 + if r >= 0.25 { 1.0 } else { 0.0 });
            }
        }
    }
    let mut agg: BTreeMap<&str, Hits> = BTreeMap::new();
    for (k, a) in names.iter().enumerate() {
        let (c, pc, pv) = (&a.c, &sums[k].0, &sums[k].1);
        let (hi252, lo252, hi100) = (roll_max(&a.h, 252), roll_min(&a.l, 252), roll_max(&a.h, 100));
        let (hi5, lo5, lo10) = (roll_max(&a.h, 5), roll_min(&a.l, 5), roll_min(&a.l, 10));
        for t in 0..c.len().saturating_sub(1) {
            let day = a.first + t;
            if day < 62 || !gate(k, t) {
                continue;
            }
            let avg = |p: &[f64], w: usize, end: usize| (end >= w).then(|| (p[end] - p[end - w]) / w as f64);
            let back = |d: usize| (t >= d && c[t - d] > 0.0).then(|| (c[t] / c[t - d] - 1.0) * 100.0);
            let pit = Pit {
                px: c[t],
                sma20: avg(pc, 20, t + 1),
                sma50: avg(pc, 50, t + 1),
                sma200: avg(pc, 200, t + 1),
                sma200p: t.checked_sub(9).and_then(|e| avg(pc, 200, e)),
                sma20p: t.checked_sub(9).and_then(|e| avg(pc, 20, e)),
                hi52: hi252[t],
                lo52: lo252[t],
                hi100: hi100[t],
                rng5: (lo5[t] > 0.0).then(|| (hi5[t] / lo5[t] - 1.0) * 100.0),
                lo10: lo10[t],
                volx: avg(pv, 50, t).filter(|b| *b > 0.0).map(|b| a.v[t] / b),
                g10: back(10),
                g2m: back(42),
            };
            let tags = setups(&pit).1;
            if tags.is_empty() {
                continue;
            }
            let (f5, f10, f21) = (fwd(k, t, 5), fwd(k, t, 10), fwd(k, t, 21));
            let any = f21.map(|_| "ANY"); // pooled bucket
            for s in tags.into_iter().chain(any) {
                let h = agg.entry(s).or_default();
                h.n += 1;
                h.fw5.extend(f5);
                h.fw10.extend(f10);
                h.fw21.extend(f21);
                if f10.is_some() {
                    h.base10.push(b10[day].0 / b10[day].1);
                }
                if f21.is_some() {
                    h.base_para.push(b21[day].1 / b21[day].0);
                }
            }
        }
    }
    let pct = |xs: &[f64], d| (!xs.is_empty()).then(|| rd(mean(xs) * 100.0, d));
    let share = |xs: &[f64], ok: fn(f64) -> bool| {
        (!xs.is_empty()).then(|| rd(xs.iter().filter(|x| ok(**x)).count() as f64 / xs.len() as f64 * 100.0, 1))
    };
    let mut out = Map::new();
    for (s, h) in agg.iter().filter(|(_, h)| !h.fw5.is_empty()) {
        let mut sorted = h.fw21.clone();
        sorted.sort_by(f64::total_cmp);
        let (avg10, base10) = (pct(&h.fw10, 2), pct(&h.base10, 2));
        out.insert(s.to_string(), json!({
            "n": h.n, "win10": share(&h.fw10, |x| x > 0.0), "avg5": pct(&h.fw5, 2), "avg10": avg10, "avg21": pct(&h.fw21, 2),
            "med21": sorted.get(sorted.len() / 2).map(|x| rd(x * 100.0, 2)), "base10": base10,
            "edge10": avg10.zip(base10).map(|(a, b)| rd(a - b, 2)), "para21": share(&h.fw21, |x| x >= 0.25),
            "basePara21": pct(&h.base_para, 1),
        }));
    }
    json!({
        "coverage": series.len(), "days": n, "span": [cal[0], cal[n - 1]], "setups": out,
        "note": "EVENT STUDY — EVERY HISTORICAL DAY A SETUP MATCHED, FORWARD RETURNS MEASURED 5/10/21 SESSIONS LATER VS THE SAME-DAY EQUAL-WEIGHT UNIVERSE (SAME PRICE/LIQUIDITY GATES). PARA21 = SHARE OF SIGNALS UP ≥25% IN 21 SESSIONS (THE 20-50%+ SWING BAR). SURVIVORSHIP BIAS: TODAY'S LISTINGS ONLY. PAST HIT RATES DO NOT GUARANTEE FUTURE ONES — EDUCATIONAL RESEARCH, NOT INVESTMENT ADVICE.",
    })
}

// --- nightly refresh -------------------------------------------------------------------------------

/// Next weekday 17:30 New York.
fn next_refresh() -> f64 {
    let mut d = et_now().date_naive();
    while weekend(d) || et_epoch(d, 17, 30) as f64 <= now() {
        d = add_days(d, 1);
    }
    et_epoch(d, 17, 30) as f64
}

pub fn start_autorefresh() {
    lock(&STATE).auto_next = next_refresh();
    every(30.0, "alpha refresh", || {
        if now() < lock(&STATE).auto_next {
            return;
        }
        let d = read_json("alpha_last.json");
        let mut markets: Vec<String> = d.as_object().into_iter().flatten().filter(|(_, v)| v.is_object()).map(|(k, _)| k.clone()).collect();
        if markets.is_empty() {
            markets.push("nasdaq".into());
        }
        for mk in markets {
            while lock(&STATE).running {
                sleep(5.0); // one scan at a time, but every market gets its turn
            }
            start(&mk);
        }
        lock(&STATE).auto_next = next_refresh();
    });
}

// --- persistence --------------------------------------------------------------------------------------

fn read_json(name: &str) -> Value {
    let text = std::fs::read_to_string(data_dir().join(name)).unwrap_or_default();
    serde_json::from_str(&text).ok().filter(Value::is_object).unwrap_or_else(|| json!({}))
}

fn update_json(name: &str, f: impl FnOnce(&mut Value)) {
    let _one = lock(&FILES);
    let mut d = read_json(name);
    f(&mut d);
    write_atomic(&data_dir().join(name), &d.to_string());
}

fn save_scan(mk: &str) {
    let (block, ranks, finished) = {
        let s = lock(&STATE);
        if s.results.is_empty() {
            return;
        }
        let ranks: Map<String, Value> = s.results.iter().zip(1..).map(|(r, i)| (gs(r, "sym").into(), json!(i))).collect();
        let block = json!({"market": mk, "asof": s.asof, "finished": s.finished, "done": s.done, "total": s.total, "failed": s.failed, "quintiles": s.quintiles,
                           "results": s.results, "qull": s.qull, "para": s.para, "ranks": ranks});
        (block, ranks, s.finished)
    };
    update_json("alpha_last.json", |d| d[mk] = block);
    update_json("alpha_hist.json", |d| {
        let mut h = rows(d, mk).to_vec();
        h.push(json!({"t": finished, "ranks": ranks}));
        d[mk] = h.split_off(h.len().saturating_sub(40)).into();
    });
}

fn blank() -> State {
    State {
        running: false,
        market: None,
        done: 0,
        total: 0,
        failed: 0,
        started: 0.0,
        finished: 0.0,
        error: None,
        results: vec![],
        asof: String::new(),
        quintiles: Value::Null,
        qull: vec![],
        para: vec![],
        backtest: Value::Null,
        qbt: Value::Null,
        prev_ranks: HashMap::new(),
        auto_next: 0.0,
    }
}

/// Reload the most recent finished scan.
fn hydrate() -> State {
    let d = read_json("alpha_last.json");
    let done = |v: &&Value| !rows(v, "results").is_empty();
    let age = |v: &&Value| gf(v, "finished").unwrap_or(0.0);
    let newest = d.as_object().into_iter().flatten().map(|x| x.1).filter(done).max_by(|a, b| age(a).total_cmp(&age(b)));
    let Some(b) = newest else { return blank() };
    let list = |k: &str| rows(b, k).to_vec();
    State {
        market: b["market"].as_str().map(String::from),
        asof: gs(b, "asof").into(),
        finished: age(&b),
        done: b["done"].as_u64().unwrap_or(0) as usize,
        total: b["total"].as_u64().unwrap_or(0) as usize,
        failed: b["failed"].as_u64().unwrap_or(0) as usize,
        results: list("results"),
        qull: list("qull"),
        para: list("para"),
        quintiles: b["quintiles"].clone(),
        backtest: b["backtest"].clone(),
        qbt: b["qbt"].clone(),
        prev_ranks: ranks_of(&b["ranks"]),
        ..blank()
    }
}

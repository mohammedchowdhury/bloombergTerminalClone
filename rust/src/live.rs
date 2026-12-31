//! Real market data from free public endpoints, no API keys: CNBC quotes,
//! Nasdaq daily/intraday bars, Coinbase, ECB fixings (Frankfurter), Treasury
//! curve, NY Fed fixings, RSS headlines and the SEC company list. Each source
//! fails on its own and backs off.

use crate::bonds::BondQuote;
use crate::market::{market, Bar, Market, T};
use crate::util::*;
use chrono::{DateTime, Datelike, NaiveDate, Timelike};
use indexmap::IndexMap;
use regex::Regex;
use std::collections::HashMap;
use std::sync::{Arc, LazyLock, Mutex};
use std::time::Duration;

#[derive(Clone, Default, Debug)]
pub struct Quote {
    pub last: f64,
    pub prev: Option<f64>,
    pub open: Option<f64>,
    pub high: Option<f64>,
    pub low: Option<f64>,
    pub vol: Option<f64>,
    pub pe: Option<f64>,
    pub cap: Option<f64>,
    pub div: Option<f64>,
    pub ext: Option<(f64, String)>,
    pub bond: Option<BondQuote>,
    /// Session the last price belongs to, as an ISO date.
    pub day: String,
    pub name: String,
    pub exchange: String,
    pub country: String,
}

// --- quotes ------------------------------------------------------------------

/// '4.87T' / '512.3B' -> number.
fn cap_num(s: &str) -> Option<f64> {
    let s = s.trim();
    let mult = match s.chars().last()? {
        'T' => 1e12,
        'B' => 1e9,
        'M' => 1e6,
        _ => return num_str(s),
    };
    s[..s.len() - 1].trim().parse::<f64>().ok().map(|v| v * mult)
}

fn bond_terms(q: &Value) -> Option<BondQuote> {
    Some(BondQuote {
        coupon: num(&q["coupon"]).filter(|c| *c > 0.0)?,
        maturity: iso(gs(q, "maturity_date"))?,
        px: num(&q["bond_last_price"]).filter(|p| *p > 0.0)?,
        prev: num(&q["bond_prev_day_closing_price"]).filter(|p| *p > 0.0),
    })
}

pub fn parse_cnbc(data: &Value, asked: &[String], out: &mut HashMap<String, Quote>) {
    let found = &data["FormattedQuoteResult"]["FormattedQuote"];
    let list = found.as_array().map_or_else(|| std::slice::from_ref(found), |a| a.as_slice());
    for q in list {
        let Some(last) = num(&q["last"]).filter(|v| *v > 0.0) else { continue };
        let ext = &q["ExtendedMktQuote"];
        let ext_last = num_str(&gs(ext, "last").replace('$', ""));
        out.insert(
            gs(q, "symbol").into(),
            Quote {
                last,
                prev: num(&q["previous_day_closing"]),
                open: num(&q["open"]),
                high: num(&q["high"]),
                low: num(&q["low"]),
                vol: num(&q["volume"]).or_else(|| num(&q["volume_alt"])),
                pe: num(&q["pe"]),
                cap: cap_num(gs(q, "mktcapView")),
                div: num(&q["dividend"]),
                ext: ext_last.map(|l| (l, gs(ext, "change").into())),
                bond: bond_terms(q),
                day: head(gs(q, "last_time"), 10),
                name: gs(q, "name").into(),
                exchange: gs(q, "exchange").into(),
                country: gs(q, "countryCode").into(),
            },
        );
    }
    // share classes come back in another style (asked BRK-B, answered BRK.B)
    let norm = |s: &str| s.replace(['.', '-'], "").to_uppercase();
    for a in asked {
        if !out.contains_key(a) {
            let hit = out.iter().find(|(k, _)| norm(k) == norm(a)).map(|(_, v)| v.clone());
            if let Some(v) = hit {
                out.insert(a.clone(), v);
            }
        }
    }
}

pub fn fetch_cnbc(syms: &[String]) -> HashMap<String, Quote> {
    let mut out = HashMap::new();
    for (i, chunk) in syms.chunks(100).enumerate() {
        if i > 0 {
            sleep(0.3); // polite pacing between chunks
        }
        let list: Vec<String> = chunk.iter().map(|s| quote_url(s)).collect();
        let url = format!(
            "https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol?symbols={}\
             &requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json",
            list.join("%7C")
        );
        if let Ok(d) = http_json(&url, 12) {
            parse_cnbc(&d, chunk, &mut out);
        }
    }
    out
}

impl Market {
    /// Push one real quote into an instrument.
    pub fn apply_quote(&mut self, sym: &str, q: &Quote) {
        if self.bonds.contains_key(sym) {
            return self.apply_bond(sym, q);
        }
        let Some(ins) = self.uni.get_mut(sym) else { return };
        let r = |x: f64| rd(x, ins.dec);
        let some = |x: Option<f64>| x.filter(|v| *v != 0.0);
        if let Some((last, chg)) = &q.ext {
            ins.ext = json!({"last": r(*last), "chg": chg, "ts": now()});
        }
        (ins.pe, ins.cap, ins.div) = (q.pe, q.cap, q.div);
        let first = !ins.is_real();
        let px = r(q.last);
        let prev = some(q.prev).map(r);
        // the feed's previous close moved: a new day started
        let rolled = prev.is_some_and(|p| ins.prev_close != 0.0 && p != ins.prev_close);
        let (open, high, low) = (
            r(some(q.open).unwrap_or(q.last)),
            r(some(q.high).unwrap_or(q.last).max(px)),
            r(some(q.low).unwrap_or(q.last).min(px)),
        );
        let vol = some(q.vol).map(|v| v as i64);
        if first {
            // fields the feed omits start from the real print, never from
            // an unpriced instrument's zeros
            ins.prev_close = prev.unwrap_or(px);
            ins.volume = vol.unwrap_or(0);
            (ins.open, ins.high, ins.low) = (open, high, low);
        } else if rolled {
            ins.prev_close = prev.unwrap_or(px);
            ins.volume = vol.unwrap_or(ins.volume);
            (ins.open, ins.high, ins.low) = (open, high, low);
        } else {
            // the feed's extremes include prints between our polls
            ins.high = some(q.high).map_or(ins.high, r).max(px);
            ins.low = some(q.low).map_or(ins.low, r).min(px);
            ins.volume = ins.volume.max(vol.unwrap_or(0));
        }
        ins.px = px;
        ins.source = "live";
        ins.ts = now();
    }
}

/// Overnight rates the NY Fed publishes every morning.
const NYFED: [(&str, &str, &str); 4] = [
    ("SOFR Index", "secured/sofr", "percentRate"),
    ("EFFR Index", "unsecured/effr", "percentRate"),
    ("USREPO Index", "secured/tgcr", "percentRate"),
    ("USIRP Index", "unsecured/effr", "targetRateTo"),
];

fn poll_nyfed() {
    static NEXT: Mutex<f64> = Mutex::new(0.0);
    if now() < *lock(&NEXT) {
        return;
    }
    let mut pages: HashMap<&str, Value> = HashMap::new();
    let mut hits = 0;
    for (sym, path, field) in NYFED {
        let page = pages.entry(path).or_insert_with(|| {
            http_json(&format!("https://markets.newyorkfed.org/api/rates/{path}/last/2.json"), 8).unwrap_or_default()
        });
        let vals: Vec<Option<f64>> = rows(page, "refRates").iter().map(|r| num(&r[field])).collect();
        if let Some(Some(v)) = vals.first().copied() {
            let prev = vals.get(1).copied().flatten().or(Some(v));
            let q = Quote { last: v, prev, open: Some(v), high: Some(v), low: Some(v), ..Default::default() };
            market().apply_quote(sym, &q);
            hits += 1;
        }
    }
    *lock(&NEXT) = now() + if hits == NYFED.len() { 1800.0 } else { 120.0 };
}

/// One refresh of the whole mapped universe; returns how many quotes landed.
pub fn poll() -> usize {
    static BACKOFF: LazyLock<Mutex<HashMap<String, f64>>> = LazyLock::new(Default::default);
    let todo: Vec<(String, String)> = {
        let (m, b) = (market(), lock(&BACKOFF));
        let ready = |s: &str| m.uni.contains_key(s) && b.get(s).is_none_or(|t| *t <= now());
        m.cnbc.iter().filter(|(s, _)| ready(s)).map(|(a, b)| (a.clone(), b.clone())).collect()
    };
    poll_nyfed();
    let got = fetch_cnbc(&todo.iter().map(|t| t.1.clone()).collect::<Vec<_>>());
    // nothing at all came back: that is an outage, not 160 bad symbols
    let outage = got.is_empty();
    let (mut m, mut b) = (market(), lock(&BACKOFF));
    let mut hit = 0;
    for (sym, feed) in &todo {
        if let Some(q) = got.get(feed) {
            m.apply_quote(sym, q);
            hit += 1;
        } else if !outage {
            b.insert(sym.clone(), now() + 300.0);
        }
    }
    m.derive_crosses();
    hit
}

// --- Fed calendar ------------------------------------------------------------

const MONTHS: [&str; 12] = [
    "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
    "December",
];

/// Decision dates (last day of each meeting) from the Fed's calendar page.
/// Notation votes and the policy-strategy meeting are not rate decisions.
pub fn parse_fomc(html: &str) -> Vec<NaiveDate> {
    static YEAR: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"(\d{4}) FOMC Meetings").unwrap());
    static ROW: LazyLock<Regex> = LazyLock::new(|| Regex::new(r#"<div class="[^"]*\bfomc-meeting""#).unwrap());
    static TAG: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"(?:<[^>]*>|\s)+").unwrap());
    static DAY: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(r"([A-Z][a-z]+)(?:/([A-Z][a-z]+))? (\d{1,2})(?:-(\d{1,2}))?").unwrap());
    let marks: Vec<_> = YEAR.captures_iter(html).filter_map(|c| Some((c.get(0)?, c[1].parse::<i32>().ok()?))).collect();
    let mut out = Vec::new();
    for (i, (m, year)) in marks.iter().enumerate() {
        let end = marks.get(i + 1).map_or(html.len(), |n| n.0.start());
        for row in ROW.split(&html[m.end()..end]).skip(1) {
            let txt = TAG.replace_all(row, " ");
            let Some(c) = DAY.captures(&txt) else { continue };
            if ["notation vote", "unscheduled", "Strategy Meeting"].iter().any(|x| txt.contains(x)) {
                continue;
            }
            let name = c.get(2).or(c.get(1)).map_or("", |x| x.as_str());
            let month = MONTHS.iter().position(|m| name.len() >= 3 && m.starts_with(name));
            let day = c.get(4).or(c.get(3)).and_then(|x| x.as_str().parse().ok());
            if let (Some(mo), Some(d)) = (month, day) {
                out.extend(NaiveDate::from_ymd_opt(*year, mo as u32 + 1, d));
            }
        }
    }
    out.sort();
    out.dedup();
    out
}

pub fn fetch_fomc() -> Res<Vec<NaiveDate>> {
    Ok(parse_fomc(&http_text("https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm", 15)?))
}

// --- Nasdaq ------------------------------------------------------------------

/// Nasdaq stops answering (every read times out) once it decides we ask too
/// fast. After a few stalls in a row, fail
/// instantly for a while; the pause doubles up to half an hour.
#[derive(Default)]
pub struct Breaker {
    fails: u32,
    trips: u32,
    refused: bool,
    until: f64,
}

impl Breaker {
    pub const LIMIT: u32 = 4;

    pub fn is_open(&self) -> bool {
        now() < self.until
    }

    /// The feed said "slow down": wait 5 minutes, then longer each time it
    /// still refuses, up to 40.
    pub fn refused(&mut self) {
        if !self.is_open() {
            self.until = now() + 300.0 * f64::from(1 << self.trips.min(3));
            self.trips += 1;
        }
        self.refused = true;
    }

    pub fn note(&mut self, ok: bool) {
        if self.refused && self.is_open() {
            // replies still in flight do not lift a rate limit
        } else if ok {
            *self = Breaker::default();
        } else if !self.is_open() {
            self.fails += 1;
            // after a trip, one failed probe is enough to pause again
            if self.fails >= Self::LIMIT || self.trips > 0 {
                self.until = now() + 120.0 * f64::from(1 << self.trips.min(4));
                (self.fails, self.trips) = (0, self.trips + 1);
            }
        }
    }
}

static NASDAQ: Mutex<Breaker> = Mutex::new(Breaker { fails: 0, trips: 0, refused: false, until: 0.0 });

/// Nasdaq does not answer the longer browser string the other feeds get.
const NASDAQ_UA: &str = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36";

/// Every Nasdaq request goes through here and shares the breaker.
pub fn nasdaq_json(url: &str, timeout: u64) -> Res<Value> {
    if lock(&NASDAQ).is_open() {
        return Err("nasdaq: paused after timeouts or a rate limit".into());
    }
    let got = http_once(url, timeout, NASDAQ_UA, "application/json");
    match &got {
        Err(e) if e.status == Some(403) || e.status == Some(429) => lock(&NASDAQ).refused(),
        Err(e) if e.status.is_none() => lock(&NASDAQ).note(false),
        // any other HTTP error is an answer: the ticker is the problem, not the feed
        _ => lock(&NASDAQ).note(true),
    }
    serde_json::from_slice(&got?).map_err(|e| e.to_string())
}

/// When Nasdaq will be asked again, if it is paused.
pub fn nasdaq_resumes() -> Option<f64> {
    let b = lock(&NASDAQ);
    b.is_open().then_some(b.until)
}

pub fn nasdaq_paused() -> bool {
    lock(&NASDAQ).is_open()
}

/// Space bulk downloads two a second: about 1,500 in a minute got refused.
pub fn nasdaq_turn() {
    static NEXT: Mutex<f64> = Mutex::new(0.0);
    let wait = {
        let mut next = lock(&NEXT);
        let at = next.max(now());
        *next = at + 0.5;
        at - now()
    };
    sleep(wait);
}

fn nasdaq_chart(ticker: &str, class: &str, extra: &str) -> Res<Vec<Value>> {
    let url = format!("https://api.nasdaq.com/api/quote/{}/chart?assetclass={class}{extra}", quote_url(ticker));
    let d = nasdaq_json(&url, 8)?;
    Ok(rows(&d["data"], "chart").to_vec())
}

/// Daily bars for a US-listed ticker.
pub fn nasdaq_history(ticker: &str, days: i64, class: &str) -> Res<Vec<Bar>> {
    let from = add_days(today(), -((days as f64 * 1.6) as i64));
    let chart = nasdaq_chart(ticker, class, &format!("&fromdate={from}&todate={}", today()))?;
    let mut bars: Vec<Bar> = chart
        .iter()
        .filter_map(|r| {
            let z = &r["z"];
            let f = |k: &str| num(&z[k]);
            let v = f("volume").unwrap_or(0.0);
            Some(Bar::day(mdy(gs(z, "dateTime"))?, f("open")?, f("high")?, f("low")?, f("close")?, v))
        })
        .collect();
    patch_today(ticker, class, &mut bars);
    Ok(bars)
}

/// The chart API runs a day behind the quote feed: add today's session from
/// the live quote. Real data only; no fresh quote, no patch.
fn patch_today(ticker: &str, class: &str, bars: &mut Vec<Bar>) {
    let et = et_now();
    let day = et.date_naive();
    let Some(last) = bars.last() else { return };
    if last.date() >= day.to_string().as_str() || weekend(day) || (et.hour(), et.minute()) < (9, 25) {
        return;
    }
    let m = market();
    let Some(i) = m.uni.get(&format!("{ticker} US Equity")) else { return };
    let fresh = i.is_real() && now() - i.ts <= 900.0 && (i.sector == "ETF") == (class == "etf");
    // an unchanged volume means the quote still shows the last bar's session
    if fresh && i.volume != 0 && i.volume as f64 != last.v && i.open * i.high * i.low * i.px != 0.0 {
        bars.push(Bar::day(day, i.open, i.high, i.low, i.px, i.volume as f64));
    }
}

/// 1-minute line of the latest session. Prints only: OHLC mirror the price.
fn nasdaq_intraday(ticker: &str, class: &str) -> Res<Vec<Bar>> {
    let line = |r: &Value| {
        let (t, y) = (num(&r["x"])? as i64 / 1000, num(&r["y"])?);
        Some(Bar { t: T::At(t), o: y, h: y, l: y, c: y, v: 0.0 })
    };
    Ok(nasdaq_chart(ticker, class, "")?.iter().filter_map(line).collect())
}

// --- Coinbase ------------------------------------------------------------------

fn product(sym: &str) -> &'static str {
    if sym.starts_with("XBT") { "BTC-USD" } else { "ETH-USD" }
}

/// Coinbase rows are [time, low, high, open, close, volume], newest first.
fn coinbase(product: &str, granularity: u32) -> Res<Vec<(i64, Bar)>> {
    let d = http_json(
        &format!("https://api.exchange.coinbase.com/products/{product}/candles?granularity={granularity}"),
        8,
    )?;
    let one = |c: &Value| {
        let f = |i: usize| num(&c[i]);
        let t = f(0)? as i64;
        Some((t, Bar { t: T::At(t), o: f(3)?, h: f(2)?, l: f(1)?, c: f(4)?, v: f(5)? }))
    };
    let mut out: Vec<_> = d.as_array().into_iter().flatten().filter_map(one).collect();
    out.sort_by_key(|x| x.0);
    Ok(out)
}

fn is_crypto(sym: &str) -> bool {
    market().uni.get(sym).is_some_and(|i| i.kind == "crypto")
}

/// Real trade prints, newest first; None where no free tape exists.
pub fn tape(sym: &str) -> Option<Res<Value>> {
    if !is_crypto(sym) {
        return None;
    }
    let url = format!("https://api.exchange.coinbase.com/products/{}/trades?limit=40", product(sym));
    Some(http_json(&url, 8).map(|d| {
        let one = |t: &Value| Some(json!({"ts": t["time"], "px": num(&t["price"])?, "size": num(&t["size"])?, "side": t["side"]}));
        d.as_array().into_iter().flatten().filter_map(one).collect()
    }))
}

pub fn book(sym: &str) -> Option<Res<Value>> {
    if !is_crypto(sym) {
        return None;
    }
    let url = format!("https://api.exchange.coinbase.com/products/{}/book?level=2", product(sym));
    Some(http_json(&url, 8).map(|d| {
        let side = |k: &str| -> Value {
            rows(&d, k).iter().take(8).filter_map(|r| Some(json!([num(&r[0])?, num(&r[1])?]))).collect()
        };
        json!({"bids": side("bids"), "asks": side("asks")})
    }))
}

// --- FX and rates --------------------------------------------------------------

/// Daily series from one value per day: open is the prior value and the bar
/// spans just those two, with no invented wicks.
fn step_bars(points: Vec<(String, f64)>) -> Vec<Bar> {
    let mut prev = None;
    points
        .into_iter()
        .map(|(d, c)| {
            let o = prev.replace(c).unwrap_or(c);
            Bar::day(d, o, o.max(c), o.min(c), c, 0.0)
        })
        .collect()
}

fn ecb(base: &str, targets: &str, days: i64) -> Res<Vec<(String, Value)>> {
    let from = add_days(today(), -((days as f64 * 1.75) as i64));
    let d = http_json(&format!("https://api.frankfurter.dev/v1/{from}..?base={base}&symbols={targets}"), 12)?;
    let mut out: Vec<_> = d["rates"].as_object().into_iter().flatten().map(|(k, v)| (k.clone(), v.clone())).collect();
    out.sort_by(|a, b| a.0.cmp(&b.0));
    Ok(out)
}

/// Dollar index from ECB legs with the published formula, labelled as computed.
fn dxy(days: i64) -> Res<Vec<Bar>> {
    let w = [("EUR", 0.576), ("JPY", 0.136), ("GBP", 0.119), ("CAD", 0.091), ("SEK", 0.042), ("CHF", 0.036)];
    let one = |(d, r): (String, Value)| {
        let mut x = 50.14348112;
        for (c, p) in w {
            x *= gf(&r, c)?.powf(p);
        }
        Some((d, x))
    };
    Ok(step_bars(ecb("USD", "EUR,JPY,GBP,CAD,SEK,CHF", days)?.into_iter().filter_map(one).collect()))
}

pub type Curve = HashMap<&'static str, Vec<Bar>>;
pub const TENORS: [(&str, &str, &str); 5] = [
    ("3M", "3 Mo", "USGG3M Index"),
    ("2Y", "2 Yr", "USGG2YR Index"),
    ("5Y", "5 Yr", "USGG5YR Index"),
    ("10Y", "10 Yr", "USGG10YR Index"),
    ("30Y", "30 Yr", "USGG30YR Index"),
];

/// Official daily yield curve, this year and last.
pub fn treasury_curve() -> Arc<Curve> {
    static CACHE: Mutex<Option<(f64, Arc<Curve>)>> = Mutex::new(None);
    let mut cache = lock(&CACHE); // held across the fetch: one download at a time
    if let Some((t, c)) = &*cache {
        if now() - t < 3600.0 {
            return c.clone();
        }
    }
    let years = [today().year(), today().year() - 1];
    let pages = par_map(&years, 2, |y| {
        http_text(
            &format!(
                "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/\
                 {y}/all?type=daily_treasury_yield_curve&field_tdr_date_value={y}&page&_format=csv"
            ),
            12,
        )
    });
    let mut out: Curve = TENORS.iter().map(|t| (t.0, vec![])).collect();
    for text in pages.into_iter().flatten() {
        let mut lines = text.trim().lines();
        let split = |l: &str| l.split(',').map(|c| c.trim_matches('"').to_string()).collect::<Vec<_>>();
        let head = split(lines.next().unwrap_or(""));
        let col = |name: &str| head.iter().position(|h| h == name);
        let Some(dc) = col("Date") else { continue };
        for line in lines {
            let cells = split(line);
            let Some(d) = cells.get(dc).and_then(|s| mdy(s)) else { continue };
            for (tenor, name, _) in TENORS {
                if let Some(v) = col(name).and_then(|i| num_str(cells.get(i)?)) {
                    out.entry(tenor).or_default().push(Bar::day(d, v, v, v, v, 0.0));
                }
            }
        }
    }
    for b in out.values_mut() {
        b.sort_by(|a, b| a.date().cmp(b.date()));
    }
    let out = Arc::new(out);
    if out.values().all(|b| b.is_empty()) {
        return cache.as_ref().map_or(out, |c| c.1.clone()); // outage: never cache "no curve"
    }
    *cache = Some((now(), out.clone()));
    out
}

// --- chart history -------------------------------------------------------------

type Cached = (f64, Vec<Bar>, &'static str);
static HIST: LazyLock<Mutex<HashMap<(String, String), Cached>>> = LazyLock::new(Default::default);

pub fn hist_cached() -> usize {
    lock(&HIST).len()
}

/// Real bars for a range, or None when no real source covers it. When the
/// source is down, daily bars up to a day old stand in: every bar is dated.
pub fn history(sym: &str, rng: &str) -> Option<(Vec<Bar>, &'static str)> {
    fresh_history(sym, rng).or_else(|| {
        let c = lock(&HIST);
        let (t, b, s) = c.get(&(sym.to_string(), rng.to_string()))?;
        (rng != "1D" && rng != "5D" && now() - t < 86400.0).then(|| (b.clone(), *s))
    })
}

fn fresh_history(sym: &str, rng: &str) -> Option<(Vec<Bar>, &'static str)> {
    let intraday = rng == "1D" || rng == "5D";
    let key = (sym.to_string(), rng.to_string());
    if let Some((t, b, s)) = lock(&HIST).get(&key) {
        if now() - t < if intraday { 60.0 } else { 600.0 } {
            return Some((b.clone(), s));
        }
    }
    let (kind, class, feed) = {
        let m = market();
        let i = m.uni.get(sym)?;
        let class = if i.sector == "ETF" { "etf" } else { "stocks" };
        (i.kind.clone(), class, m.cnbc.get(sym).cloned())
    };
    let plain = |f: &String| f.chars().all(|c| c.is_ascii_uppercase()) && sym.ends_with("US Equity");
    let us = feed.clone().filter(plain);
    let days = if rng == "1M" || rng == "3M" { 380 } else { 1350 };
    let pair = code(sym);
    let (mut bars, src) = match (kind.as_str(), rng) {
        ("crypto", "1D") => (tail(coinbase(product(sym), 900).ok()?, 96), "live-coinbase"),
        ("crypto", "5D") => (tail(coinbase(product(sym), 3600).ok()?, 120), "live-coinbase"),
        ("eq", "1D") => (nasdaq_intraday(&us?, class).ok()?, "live-nasdaq-intraday"),
        (_, "1D" | "5D") => return None,
        ("eq", _) => (nasdaq_history(&us?, days, class).ok()?, "live"),
        ("crypto", _) => {
            let daily = |(t, b): (i64, Bar)| {
                let d = DateTime::from_timestamp(t, 0).unwrap_or_default().date_naive();
                Bar { t: T::Day(d.to_string()), v: rd(b.v, 2), ..b }
            };
            (coinbase(product(sym), 86400).ok()?.into_iter().map(daily).collect(), "live")
        }
        ("fx", _) if pair == "DXY" => (dxy(days).ok()?, "synth-dxy"),
        ("fx", _) if feed.is_some() && pair.len() == 6 => {
            let (a, b) = pair.split_at(3);
            let one = |(d, r): (String, Value)| Some((d, gf(&r, b)?));
            (step_bars(ecb(a, b, days).ok()?.into_iter().filter_map(one).collect()), "live")
        }
        ("rate", _) => {
            let tenor = TENORS.iter().find(|t| t.2 == sym)?.0;
            (treasury_curve().get(tenor)?.clone(), "live")
        }
        _ => return None,
    };
    if bars.len() < 10 {
        return None;
    }
    if !intraday {
        let need = match rng {
            "1M" => 21,
            "3M" => 64,
            "6M" => 128,
            "2Y" => 504,
            "5Y" => 1000,
            _ => 252,
        };
        bars.drain(..bars.len().saturating_sub(need));
    }
    lock(&HIST).insert(key, (now(), bars.clone(), src));
    Some((bars, src))
}

fn tail(rows: Vec<(i64, Bar)>, n: usize) -> Vec<Bar> {
    let skip = rows.len().saturating_sub(n);
    rows.into_iter().skip(skip).map(|r| r.1).collect()
}

// --- Yahoo fallback --------------------------------------------------------------

#[derive(Default)]
struct Yahoo {
    session: Option<(f64, ureq::Agent, String)>,
    bars: HashMap<String, (f64, Vec<Bar>)>,
    fail: HashMap<String, f64>,
}

static YAHOO: LazyLock<Mutex<Yahoo>> = LazyLock::new(Default::default);

/// Yahoo refuses anonymous calls: get its cookie, then a crumb (good ~1h).
fn yahoo_session() -> Option<(ureq::Agent, String)> {
    static HANDSHAKE: Mutex<f64> = Mutex::new(0.0);
    let mut retry_at = lock(&HANDSHAKE);
    if let Some((t, a, c)) = &lock(&YAHOO).session {
        if now() - t < 1800.0 {
            return Some((a.clone(), c.clone()));
        }
    }
    if now() < *retry_at {
        return None;
    }
    *retry_at = now() + 60.0;
    let a = ureq::AgentBuilder::new().timeout(Duration::from_secs(6)).user_agent(BROWSER_UA).build();
    let _ = a.get("https://fc.yahoo.com").call(); // a 404, but it sets the cookie
    let crumb = a.get("https://query1.finance.yahoo.com/v1/test/getcrumb").call().ok()?.into_string().ok()?;
    let crumb = crumb.trim().to_string();
    if crumb.is_empty() || crumb.len() >= 64 {
        return None;
    }
    lock(&YAHOO).session = Some((now(), a.clone(), crumb.clone()));
    Some((a, crumb))
}

pub fn yahoo(ticker: &str, range: &str, interval: &str) -> Res<Vec<Bar>> {
    let key = format!("{ticker}|{range}|{interval}");
    let intraday = interval.ends_with('m');
    {
        let y = lock(&YAHOO);
        if let Some((t, b)) = y.bars.get(&key) {
            if now() - t < if intraday { 60.0 } else { 300.0 } {
                return Ok(b.clone());
            }
        }
        if y.fail.get(ticker).is_some_and(|t| *t > now()) {
            return Err("backoff".into());
        }
    }
    let got = yahoo_fetch(ticker, range, interval);
    let mut y = lock(&YAHOO);
    match got {
        Ok(b) => {
            y.fail.remove(ticker);
            y.bars.insert(key, (now(), b.clone()));
            Ok(b)
        }
        Err(e) => {
            y.fail.insert(ticker.into(), now() + if e.status == Some(429) { 300.0 } else { 60.0 });
            Err(e.msg)
        }
    }
}

/// Every split of the last five years as (date, new shares per old share).
pub fn yahoo_splits(ticker: &str) -> Res<Vec<(String, f64)>> {
    let url = format!("https://query1.finance.yahoo.com/v8/finance/chart/{}?range=5y&interval=3mo&events=split", quote_url(ticker));
    let d = http_json(&url, 10)?;
    let r = &d["chart"]["result"][0];
    if !r["meta"].is_object() {
        return Err("yahoo: no chart".into());
    }
    let one = |e: &Value| {
        let at = chrono::DateTime::from_timestamp(gf(e, "date")? as i64, 0)?;
        let ratio = gf(e, "numerator")? / gf(e, "denominator").filter(|d| *d > 0.0)?;
        Some((at.date_naive().to_string(), ratio))
    };
    Ok(r["events"]["splits"].as_object().into_iter().flatten().filter_map(|(_, e)| one(e)).collect())
}

fn yahoo_fetch(ticker: &str, range: &str, interval: &str) -> Result<Vec<Bar>, HttpErr> {
    let bad = |m: &str| HttpErr { status: None, msg: m.into() };
    let (agent, crumb) = yahoo_session().ok_or_else(|| bad("yahoo: no session"))?;
    let url = format!(
        "https://query1.finance.yahoo.com/v8/finance/chart/{}?range={range}&interval={interval}&includePrePost=false&crumb={}",
        quote_url(ticker),
        quote_url(&crumb)
    );
    let d: Value = serde_json::from_slice(&read_body(agent.get(&url).call())?).map_err(|e| bad(&e.to_string()))?;
    let r = &d["chart"]["result"][0];
    let q = &r["indicators"]["quote"][0];
    let bars: Vec<Bar> = rows(r, "timestamp")
        .iter()
        .enumerate()
        .filter_map(|(i, t)| {
            let c = q["close"][i].as_f64()?;
            let f = |k: &str| rd(q[k][i].as_f64().filter(|v| *v != 0.0).unwrap_or(c), 6);
            let v = q["volume"][i].as_f64().unwrap_or(0.0);
            Some(Bar { t: T::At(t.as_i64()?), o: f("open"), h: f("high"), l: f("low"), c: rd(c, 6), v })
        })
        .collect();
    if bars.is_empty() { Err(bad("empty")) } else { Ok(bars) }
}

// --- headlines -------------------------------------------------------------------

/// Bucket a headline by keyword, most specific first.
pub fn classify(headline: &str) -> &'static str {
    const RULES: [(&str, &[&str]); 6] = [
        ("CRYPTO", &["BITCOIN", "CRYPTO", "ETHEREUM", "ETHER", "XRP", "SOLANA", "COINBASE", "BLOCKCHAIN", "STABLECOIN", "TOKEN"]),
        ("CMDTY", &["OIL", "CRUDE", "OPEC", "GOLD", "SILVER", "COPPER", "WHEAT", "NATURAL GAS", "COMMODIT", "COFFEE"]),
        ("FX", &["DOLLAR", "EURO ", "EUROS", "YEN", "YUAN", "POUND", "CURRENCY", "CURRENCIES", "FOREX"]),
        ("RATES", &["FED ", " FED", "FOMC", "POWELL", "RATE CUT", "RATE HIKE", "INTEREST RATE", "TREASURY YIELD", "TREASURYS", "YIELDS", " BOND", "BOND MARKET", " BONDS", "CURVE"]),
        ("MACRO", &["INFLATION", "CPI", "PCE", "GDP", "JOBS REPORT", "JOBS DATA", "NONFARM", "UNEMPLOYMENT", "RETAIL SALES", "CONSUMER", "RECESSION", " ECONOMY", "ECONOMIC", "PPI", "JOBLESS"]),
        ("EQ", &["EARNINGS", "EPS", " IPO", "MERGER", "ACQUISITION", "BUYOUT", "SHARES OF", "UPGRADE", "DOWNGRADE", " CEO", "LAYOFF", "GUIDANCE", "PROFIT", "QUARTERLY", " REVENUE"]),
    ];
    let h = format!(" {} ", headline.to_uppercase());
    RULES.iter().find(|(_, words)| words.iter().any(|w| h.contains(w))).map_or("MKT", |r| r.0)
}

/// RSS items. The parser refuses DTDs, so no entity-expansion bombs.
pub fn parse_rss(xml: &str, default_src: &str, max: usize) -> Res<Vec<Value>> {
    let doc = roxmltree::Document::parse(xml).map_err(|e| e.to_string())?;
    let items = doc.descendants().filter(|n| n.tag_name().name() == "item");
    Ok(items
        .filter(|i| !child_text(*i, "title").is_empty())
        .take(max)
        .map(|i| {
            let title = child_text(i, "title");
            let ts = DateTime::parse_from_rfc2822(child_text(i, "pubDate")).map_or(0, |d| d.timestamp());
            let src = Some(child_text(i, "source")).filter(|s| !s.is_empty()).unwrap_or(default_src);
            json!({"ts": ts, "source": head(src, 12), "headline": title, "category": classify(title),
                   "link": child_text(i, "link")})
        })
        .collect())
}

/// Per-ticker or search headlines via Google News, else CNBC's wire.
pub fn real_news(sym: Option<&str>, query: Option<&str>) -> Res<Vec<Value>> {
    static CACHE: LazyLock<Mutex<IndexMap<String, (f64, Vec<Value>)>>> = LazyLock::new(Default::default);
    let google = |q: String| {
        format!("https://news.google.com/rss/search?q={}&hl=en-US&gl=US&ceid=US:en", quote_url(&q))
    };
    let (url, src, max) = match (query, sym) {
        (Some(q), _) => (google(format!("{q} when:7d")), "GOOGLE", 60),
        (_, Some(s)) => (google(format!("{} when:30d", s.split(' ').next().unwrap_or(""))), "GOOGLE", 40),
        _ => (
            "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114".into(),
            "CNBC",
            40,
        ),
    };
    if let Some((t, items)) = lock(&CACHE).get(&url) {
        if now() - t < 60.0 {
            return Ok(items.clone());
        }
    }
    let got = http(&url, 8, BROWSER_UA, "application/rss+xml, application/xml, text/xml")
        .map_err(String::from)
        .and_then(|raw| parse_rss(&String::from_utf8_lossy(&raw), src, max));
    let items = match got {
        Ok(i) => i,
        // headlines carry their own times, so the last good ones stay honest
        Err(e) => return lock(&CACHE).get(&url).map(|c| c.1.clone()).ok_or(e),
    };
    let mut c = lock(&CACHE);
    while c.len() > 200 {
        c.shift_remove_index(0); // bounded: queries come from the client
    }
    c.insert(url, (now(), items.clone()));
    Ok(items)
}

// --- SEC company list --------------------------------------------------------------

pub struct Company {
    pub title: String,
    pub cik: u64,
}

pub type Master = IndexMap<String, Company>;

/// Ticker -> company for every SEC registrant, refreshed daily.
pub fn sec_master() -> Res<Arc<Master>> {
    static CACHE: Mutex<Option<(f64, Arc<Master>)>> = Mutex::new(None);
    let mut c = lock(&CACHE); // one download; others wait for it
    if let Some((t, m)) = &*c {
        if now() - t < 86400.0 {
            return Ok(m.clone());
        }
    }
    let d = match sec_json("https://www.sec.gov/files/company_tickers.json", 25) {
        Ok(d) => d,
        Err(e) => return c.as_ref().map(|c| c.1.clone()).ok_or(e), // yesterday's list still works
    };
    let one = |v: &Value| {
        Some((gs(v, "ticker").to_uppercase(), Company { title: gs(v, "title").to_uppercase(), cik: v["cik_str"].as_u64()? }))
    };
    let m: Master = d.as_object().into_iter().flatten().filter_map(|(_, v)| one(v)).collect();
    if m.is_empty() {
        return Err("SEC list empty".into());
    }
    let m = Arc::new(m);
    *c = Some((now(), m.clone()));
    Ok(m)
}

/// Companies whose ticker or name contains every part of the query.
pub fn sec_name_matches(query: &str, limit: usize) -> Vec<(String, String)> {
    let q = query.to_uppercase();
    let parts: Vec<&str> = q.split(|c: char| !c.is_ascii_alphanumeric()).filter(|p| p.len() >= 2).collect();
    let Ok(master) = sec_master() else { return vec![] };
    if parts.is_empty() {
        return vec![];
    }
    let hit = |(t, c): &(&String, &Company)| parts.iter().all(|p| c.title.contains(p) || t.starts_with(p));
    let mut out: Vec<(String, String)> =
        master.iter().filter(hit).take(limit * 4).map(|(t, c)| (t.clone(), c.title.clone())).collect();
    out.sort_by_key(|(t, name)| (name.chars().count(), t.clone()));
    out.truncate(limit);
    out
}

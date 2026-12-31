//! Market state: the instrument universe, the simulated tape, quotes, symbol
//! resolution and chart history. Live prices are pushed in by `live`.

use crate::util::*;
use crate::{bonds, live, prefs};
use indexmap::IndexMap;
use regex::Regex;
use std::collections::HashMap;
use std::sync::{LazyLock, Mutex, MutexGuard, OnceLock};

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Mode {
    /// Real data only: nothing simulated is ever shown.
    Live,
    /// Live where a feed answers, simulated elsewhere.
    Auto,
    Sim,
}

impl Mode {
    pub fn name(self) -> &'static str {
        match self {
            Mode::Live => "live",
            Mode::Auto => "auto",
            Mode::Sim => "sim",
        }
    }
}

pub static MODE: OnceLock<Mode> = OnceLock::new();

pub fn mode() -> Mode {
    *MODE.get_or_init(|| Mode::Live)
}

static MARKET: LazyLock<Mutex<Market>> = LazyLock::new(|| Mutex::new(Market::new(mode())));

pub fn market() -> MutexGuard<'static, Market> {
    lock(&MARKET)
}

/// One OHLCV bar; `t` is an ISO date (daily) or epoch seconds (intraday).
#[derive(Clone, Debug, PartialEq)]
pub struct Bar {
    pub t: T,
    pub o: f64,
    pub h: f64,
    pub l: f64,
    pub c: f64,
    pub v: f64,
}

#[derive(Clone, Debug, PartialEq, PartialOrd)]
pub enum T {
    Day(String),
    At(i64),
}

impl Bar {
    pub fn day(d: impl ToString, o: f64, h: f64, l: f64, c: f64, v: f64) -> Bar {
        Bar { t: T::Day(d.to_string()), o, h, l, c, v }
    }

    pub fn date(&self) -> &str {
        match &self.t {
            T::Day(d) => d,
            T::At(_) => "",
        }
    }

    pub fn json(&self) -> Value {
        match &self.t {
            T::Day(d) => json!([d, self.o, self.h, self.l, self.c, self.v]),
            T::At(t) => json!([t, self.o, self.h, self.l, self.c, self.v]),
        }
    }
}

pub fn bars_json(bars: &[Bar]) -> Value {
    Value::Array(bars.iter().map(Bar::json).collect())
}

#[derive(Clone, Debug)]
pub struct Instrument {
    pub symbol: String,
    pub name: String,
    pub kind: String,
    pub sector: String,
    pub exch: String,
    pub ccy: String,
    pub base: f64,
    pub vol: f64,
    pub dec: usize,
    pub yf: Option<String>,
    pub avg_vol: f64,
    pub shares: f64,
    pub eps: f64,
    pub blurb: String,
    pub region: String,
    pub unit: String,
    pub px: f64,
    pub open: f64,
    pub high: f64,
    pub low: f64,
    pub prev_close: f64,
    pub volume: i64,
    pub vwap: f64,
    pub ts: f64,
    pub source: &'static str,
    mu: f64,
    pub pe: Option<f64>,
    pub cap: Option<f64>,
    pub div: Option<f64>,
    pub ext: Value,
}

#[derive(Default, Clone)]
pub struct Spec {
    pub symbol: String,
    pub name: String,
    pub kind: String,
    pub sector: String,
    pub exch: String,
    pub ccy: String,
    pub base: f64,
    pub vol: f64,
    pub dec: usize,
    pub yf: Option<String>,
    pub avg_vol: f64,
    pub shares: f64,
    pub eps: f64,
    pub blurb: String,
    pub region: String,
    pub unit: String,
}

impl Instrument {
    /// Placeholder session seeded by symbol, replaced by the first real quote.
    pub fn new(s: Spec) -> Instrument {
        let mut rng = PyRandom::named(&s.symbol);
        let d = s.dec;
        let prev_close = rd(s.base * (1.0 + rng.uniform(-0.018, 0.018)), d);
        let open = rd(prev_close * (1.0 + rng.uniform(-0.005, 0.005)), d);
        let px = rd(open * (1.0 + rng.uniform(-0.004, 0.004)), d);
        let high = rd(px.max(open).max(prev_close) * (1.0 + rng.uniform(0.0, 0.004)), d);
        let low = rd(px.min(open).min(prev_close) * (1.0 - rng.uniform(0.0, 0.004)), d);
        let volume = if s.avg_vol > 0.0 { (s.avg_vol * session_fraction() * rng.uniform(0.7, 1.1)) as i64 } else { 0 };
        Instrument {
            vwap: rd((high + low + 2.0 * px) / 4.0, d),
            mu: rng.uniform(-0.15, 0.20),
            symbol: s.symbol,
            name: s.name,
            kind: s.kind,
            sector: s.sector,
            exch: s.exch,
            ccy: s.ccy,
            base: s.base,
            vol: s.vol,
            dec: d,
            yf: s.yf,
            avg_vol: s.avg_vol,
            shares: s.shares,
            eps: s.eps,
            blurb: s.blurb,
            region: s.region,
            unit: s.unit,
            px,
            open,
            high,
            low,
            prev_close,
            volume,
            ts: now(),
            source: "sim",
            pe: None,
            cap: None,
            div: None,
            ext: Value::Null,
        }
    }

    pub fn is_real(&self) -> bool {
        self.source != "sim"
    }

    /// Value of one unit of the pair's foreign currency in USD.
    fn usd(&self, v: f64) -> Option<f64> {
        if v == 0.0 {
            None
        } else if self.symbol.starts_with("USD") {
            Some(1.0 / v)
        } else if self.symbol.ends_with("USD Curncy") {
            Some(v)
        } else {
            None
        }
    }
}

pub fn session_fraction() -> f64 {
    use chrono::Timelike;
    let t = et_now();
    if weekend(t.date_naive()) {
        return 1.0;
    }
    let mins = (t.hour() * 60 + t.minute()) as f64 - 570.0;
    (mins / 390.0).clamp(0.02, 1.0)
}

fn session_mult() -> f64 {
    match session_label().0 {
        "OPEN" => 1.0,
        "PRE-MKT" | "AFTER-HRS" => 0.6,
        _ => 0.3,
    }
}

fn session_label() -> (&'static str, u32) {
    use chrono::Timelike;
    let t = et_now();
    let m = t.hour() * 60 + t.minute();
    if weekend(t.date_naive()) {
        ("WEEKEND", 1440)
    } else if (240..570).contains(&m) {
        ("PRE-MKT", 570 - m)
    } else if (570..960).contains(&m) {
        ("OPEN", 960 - m)
    } else if (960..1200).contains(&m) {
        ("AFTER-HRS", 1200 - m)
    } else {
        ("CLOSED", 1440 - m)
    }
}

pub fn session_info() -> Value {
    let (label, m) = session_label();
    json!({"session": label, "mins_to_next": m, "mult": session_mult()})
}

/// Epoch of the most recent NY 09:30 open, skipping weekends.
pub fn last_session_open() -> i64 {
    let mut d = et_now().date_naive();
    while weekend(d) {
        d = add_days(d, -1);
    }
    if (now() as i64) < et_epoch(d, 9, 30) {
        d = prev_weekday(d);
    }
    et_epoch(d, 9, 30)
}

fn prev_weekday(mut d: chrono::NaiveDate) -> chrono::NaiveDate {
    d = add_days(d, -1);
    while weekend(d) {
        d = add_days(d, -1);
    }
    d
}

fn weekday_dates(n: usize) -> Vec<String> {
    let mut d = add_days(et_now().date_naive(), 1);
    let mut out: Vec<String> = (0..n)
        .map(|_| {
            d = prev_weekday(d);
            d.to_string()
        })
        .collect();
    out.reverse();
    out
}

pub struct Market {
    pub mode: Mode,
    pub live_only: bool,
    pub uni: IndexMap<String, Instrument>,
    pub bonds: IndexMap<String, bonds::Meta>,
    pub cnbc: IndexMap<String, String>,
    by_code: HashMap<String, String>,
    discovered: IndexMap<String, String>,
    range52: HashMap<String, (f64, f64, f64)>,
    burst: (f64, f64),
    rng: PyRandom,
}

impl Market {
    pub fn new(mode: Mode) -> Market {
        let d: Value = serde_json::from_str(include_str!("../data/universe.json")).expect("embedded universe");
        let spec = |r: &Value| {
            let s = |i: usize| r[i].as_str().unwrap_or("").to_string();
            let f = |i: usize| r[i].as_f64().unwrap_or(0.0);
            Spec {
                symbol: s(0),
                name: s(1),
                kind: s(2),
                sector: s(3),
                exch: s(4),
                ccy: s(5),
                base: f(6),
                vol: f(7),
                dec: f(8) as usize,
                yf: r[9].as_str().map(String::from),
                avg_vol: f(10),
                shares: f(11),
                eps: f(12),
                blurb: s(13),
                region: s(14),
                unit: s(15),
            }
        };
        let strings = |k: &str| {
            let o = d[k].as_object().expect("embedded map");
            o.iter().map(|(k, v)| (k.clone(), v.as_str().unwrap_or("").to_string())).collect::<Vec<_>>()
        };
        let mut m = Market {
            mode,
            live_only: mode == Mode::Live,
            uni: IndexMap::new(),
            bonds: IndexMap::new(),
            cnbc: strings("cnbc").into_iter().collect(),
            by_code: strings("by_code").into_iter().collect(),
            discovered: IndexMap::new(),
            range52: HashMap::new(),
            burst: (0.0, 1.0),
            rng: PyRandom::clock(),
        };
        for r in rows(&d, "instruments") {
            m.add(spec(r));
        }
        for r in rows(&d, "bonds") {
            m.bonds.insert(spec(r).symbol, bonds::Meta::from_row(r));
            m.add(spec(r));
        }
        m
    }

    pub fn add(&mut self, s: Spec) -> &mut Instrument {
        let key = s.symbol.clone();
        self.uni.insert(key.clone(), Instrument::new(s));
        &mut self.uni[&key]
    }

    pub fn live_count(&self) -> usize {
        self.uni.values().filter(|i| i.is_real()).count()
    }

    // --- simulation --------------------------------------------------------

    pub fn set_burst(&mut self, mult: f64, seconds: f64) {
        self.burst = (now() + seconds, mult.max(1.0));
    }

    pub fn burst(&self) -> f64 {
        if now() < self.burst.0 { self.burst.1 } else { 1.0 }
    }

    /// Advance the simulated market one second. Live-only prices hold at their
    /// last real print, so "as of" times stay honest.
    pub fn tick(&mut self) {
        if self.live_only {
            return;
        }
        let t = now();
        let burst = self.burst() * session_mult();
        let fm = self.rng.gauss(0.0, 1.0);
        let mut shocks: HashMap<String, f64> = HashMap::new();
        for ins in self.uni.values_mut() {
            let (wm, ws, key) = match ins.kind.as_str() {
                "eq" => (0.45, 0.30, format!("eq:{}", ins.sector)),
                "fx" => (0.25, 0.40, "fx".into()),
                "crypto" => (0.25, 0.60, "crypto".into()),
                "cmd" => (0.30, 0.40, format!("cmd:{}", cmd_group(code(&ins.symbol)))),
                "rate" => (0.20, 0.30, "rates".into()),
                "bond" => continue, // derived: no state of its own
                _ => (0.2, 0.0, String::new()),
            };
            let shock = if ws > 0.0 { *shocks.entry(key).or_insert_with(|| self.rng.gauss(0.0, 1.0)) } else { 0.0 };
            let own = (1.0f64 - wm * wm - ws * ws).max(0.05).sqrt();
            let sigma = ins.vol / (252.0f64 * 6.5 * 3600.0).sqrt() * 1.25 * burst;
            let mut px = ins.px * (sigma * (wm * fm + ws * shock + own * self.rng.gauss(0.0, 1.0))).exp();
            if ins.kind == "rate" {
                px += (ins.base - px) * 0.002; // yields mean-revert mildly
            }
            ins.px = rd(px, ins.dec);
            ins.high = ins.high.max(ins.px);
            ins.low = ins.low.min(ins.px);
            if ins.avg_vol > 0.0 {
                ins.volume += ((ins.avg_vol / 390.0 / 60.0 * self.rng.uniform(0.2, 2.4)) as i64).max(1);
            }
            ins.vwap = rd(ins.vwap * 0.9995 + ins.px * 0.0005, ins.dec);
            ins.ts = t;
        }
    }

    fn sim_daily(&self, sym: &str, n: usize) -> Vec<Bar> {
        const DAYS: usize = 1300;
        let ins = &self.uni[sym];
        let daily = ins.vol / 252f64.sqrt();
        let mut rng = PyRandom::named(&format!("hist:{sym}"));
        let rets: Vec<f64> = (0..DAYS)
            .map(|_| {
                let mut r = rng.gauss(ins.mu / 252.0, daily);
                if rng.random() < 0.012 {
                    let sign = if rng.below(2) == 0 { -1.0 } else { 1.0 };
                    r += sign * rng.uniform(0.03, 0.09); // earnings / event jumps
                }
                r
            })
            .collect();
        let mut mult = vec![1.0; DAYS];
        let mut acc = 0.0;
        for i in (0..DAYS - 1).rev() {
            acc += rets[i + 1];
            mult[i] = (-acc).exp();
        }
        let mut rng = PyRandom::named(&format!("vol:{sym}"));
        let mut prev: Option<f64> = None;
        let days = weekday_dates(n);
        days.into_iter()
            .zip(&mult[DAYS - n..])
            .map(|(d, m)| {
                let c = ins.px * m;
                let wig = c * ins.vol / 252f64.sqrt() * 0.55;
                let start = prev.unwrap_or_else(|| c * (1.0 - rng.gauss(0.0, 0.004)));
                let o = start * (1.0 + rng.gauss(0.0, 0.002));
                let h = o.max(c) + rng.gauss(0.0, wig * 0.5).abs();
                let l = o.min(c) - rng.gauss(0.0, wig * 0.5).abs();
                let v = if ins.avg_vol > 0.0 { ins.avg_vol * rng.uniform(0.6, 1.6) } else { 1e6 * rng.uniform(0.5, 2.0) };
                prev = Some(c);
                Bar::day(d, rd(o, ins.dec), rd(h, ins.dec), rd(l, ins.dec), rd(c, ins.dec), v.trunc())
            })
            .collect()
    }

    fn sim_intraday(&self, sym: &str, minutes: usize, sessions: usize) -> Vec<Bar> {
        let ins = &self.uni[sym];
        let per = 390 / minutes;
        let total = per * sessions;
        let mut rng = PyRandom::named(&format!("intra:{sym}"));
        let sigma = ins.vol / (252.0 * 390.0 / minutes as f64).sqrt() * 1.15;
        let mut cum = vec![0.0];
        for i in 0..total - 1 {
            cum.push(cum[i] + rng.gauss(0.0, sigma));
        }
        let k = (ins.px.max(1e-9) / ins.open.max(1e-9)).ln() - cum[total - 1];
        let mut opens = vec![et_date(last_session_open())];
        while opens.len() < sessions {
            opens.push(prev_weekday(opens[opens.len() - 1]));
        }
        opens.reverse();
        let end = now();
        let mut prev = ins.open;
        let mut out = Vec::new();
        for i in 0..total {
            let ts = et_epoch(opens[i / per], 9, 30) + ((i % per) * minutes * 60) as i64;
            if ts as f64 > end {
                break; // never a bar from the future
            }
            let x = i as f64;
            let c = ins.open * (cum[i] + k * (x / (total - 1).max(1) as f64)).exp();
            let w = 1.0 + 1.4 * ((-x / 70.0).exp() + (-(total as f64 - x) / 70.0).exp());
            let wig = c * sigma * 0.5;
            let h = prev.max(c) + rng.gauss(0.0, wig).abs();
            let l = prev.min(c) - rng.gauss(0.0, wig).abs();
            let v = if ins.avg_vol > 0.0 { ins.avg_vol / per as f64 * rng.uniform(0.25, 1.6) * w } else { 1000.0 };
            let d = ins.dec;
            out.push(Bar { t: T::At(ts), o: rd(prev, d), h: rd(h, d), l: rd(l, d), c: rd(c, d), v: v.trunc() });
            prev = c;
        }
        out
    }

    // --- quotes ------------------------------------------------------------

    pub fn quote(&mut self, sym: &str) -> Option<Value> {
        self.quote_with(sym, false)
    }

    pub fn px(&mut self, sym: &str) -> Option<f64> {
        self.quote(sym).and_then(|q| gf(&q, "px"))
    }

    pub fn quote_with(&mut self, sym: &str, desc: bool) -> Option<Value> {
        let live_only = self.live_only;
        let ins = self.uni.get(sym)?;
        if ins.kind == "bond" {
            // an unpriced curve leg means no price, not an invented one
            return self.bond_quote(sym, desc).filter(|q| !live_only || gs(q, "source") != "sim");
        }
        if live_only && !ins.is_real() {
            return None;
        }
        let (yh, yl) = match self.range52.get(sym) {
            Some((ts, h, l)) if now() - ts < 6.0 * 3600.0 => (Some(*h), Some(*l)),
            _ => (None, None),
        };
        let chg = ins.px - ins.prev_close;
        let per = |x: f64| if ins.px != 0.0 { Some(rd(x / ins.px * 100.0, 2)) } else { None };
        let dy = match ins.div {
            Some(d) if d != 0.0 => per(d),
            _ if !live_only && ins.eps > 0.0 => per(ins.eps * 0.45),
            _ => None,
        };
        // no free feed carries a VWAP, a bid/ask or sizes: live-only shows none
        let spread = (2.0 * 10f64.powi(-(ins.dec as i32))).max(ins.px * if ins.kind == "fx" { 0.00012 } else { 0.0004 });
        let sim = |x: f64| if live_only { None } else { Some(rd(x, ins.dec)) };
        let (hi, unit) = if ins.kind == "eq" { (40, 100) } else { (9, 1_000_000) };
        let mut size = || if live_only { 0 } else { self.rng.randint(1, hi) * unit };
        let mut q = json!({
            "symbol": ins.symbol, "name": ins.name, "kind": ins.kind, "sector": ins.sector,
            "exch": ins.exch, "ccy": ins.ccy, "dec": ins.dec, "unit": ins.unit, "region": ins.region,
            "px": ins.px, "chg": rd(chg, ins.dec + 2),
            "pct": if ins.prev_close != 0.0 { rd(chg / ins.prev_close * 100.0, 3) } else { 0.0 },
            "open": ins.open, "high": ins.high, "low": ins.low, "prev_close": ins.prev_close,
            "volume": ins.volume, "vwap": sim(ins.vwap), "yhigh": yh, "ylow": yl, "ext": ins.ext,
            "bid": sim(ins.px - spread / 2.0), "ask": sim(ins.px + spread / 2.0),
            "bs": size(), "as_": size(),
            "cap": ri(ins.cap.filter(|c| *c != 0.0).unwrap_or(ins.px * ins.shares)), "shares": ins.shares,
            "eps": if live_only { None } else { Some(ins.eps) },
            "pe": ins.pe.filter(|p| *p != 0.0), "dy": dy, "source": ins.source, "ts": ins.ts as i64,
        });
        if desc {
            q["desc"] = if ins.blurb.is_empty() {
                json!(format!("{} is listed on {} and quoted in {}.", ins.name, ins.exch, ins.ccy))
            } else {
                json!(ins.blurb)
            };
        }
        Some(q)
    }

    pub fn set_range52(&mut self, sym: &str, bars: &[Bar]) {
        if bars.len() > 20 {
            let w = &bars[bars.len().saturating_sub(252)..];
            let r = (now(), fmax(w.iter().map(|b| b.h)), fmin(w.iter().map(|b| b.l)));
            self.range52.insert(sym.into(), r);
        }
    }

    pub fn ranges(&self) -> usize {
        self.range52.len()
    }

    // --- synthetic FX crosses ------------------------------------------------

    /// Symbol pricing one unit of `ccy` against USD; None when unknown.
    fn usd_leg(&self, ccy: &str) -> Option<String> {
        let direct = [format!("{ccy}USD Curncy"), format!("USD{ccy} Curncy")];
        direct.into_iter().find(|c| self.uni.contains_key(c)).or_else(|| self.by_code.get(ccy).cloned())
    }

    /// Create or fetch the cross 'AAABBB Curncy' from its USD legs.
    pub fn ensure_cross(&mut self, a: &str, b: &str) -> Option<String> {
        let sym = format!("{a}{b} Curncy");
        let leg = |c: &str| if c == "USD" { Some(None) } else { self.usd_leg(c).map(Some) };
        let (ia, ib) = (leg(a)?, leg(b)?);
        if self.uni.contains_key(&sym) {
            return Some(sym);
        }
        let get = |l: &Option<String>| l.as_ref().map(|s| &self.uni[s]);
        let (la, lb) = (get(&ia), get(&ib));
        let usd = |i: Option<&Instrument>| i.map_or(Some(1.0), |i| i.usd(i.px));
        let px = usd(la)? / usd(lb)?;
        if self.live_only && ![la, lb].iter().flatten().all(|i| i.is_real()) {
            return None;
        }
        let vol = [la, lb].iter().flatten().map(|i| i.vol).fold(0.0, f64::max) * 0.9;
        let dec = if b == "JPY" { 2 } else { 4 };
        self.add(Spec {
            symbol: sym.clone(),
            name: format!("{a}/{b} Cross"),
            kind: "fx".into(),
            sector: "Currency".into(),
            exch: "FX".into(),
            ccy: b.into(),
            base: rd(px, dec),
            vol,
            dec,
            yf: Some(format!("{a}{b}=X")),
            ..Default::default()
        });
        self.reprice_cross(&sym);
        Some(sym)
    }

    /// Price a cross off its legs: last, open and previous close alike, so its
    /// change is the legs' real change. False unless both legs are real.
    pub fn reprice_cross(&mut self, sym: &str) -> bool {
        let pair = code(sym);
        if pair.len() != 6 || !pair.is_ascii() || !self.uni.contains_key(sym) {
            return false;
        }
        let mut legs: Vec<Option<&Instrument>> = Vec::new();
        for c in [&pair[..3], &pair[3..]] {
            let leg = if c == "USD" { None } else { self.usd_leg(c).and_then(|s| self.uni.get(&s)) };
            if c != "USD" && !leg.is_some_and(|l| l.symbol != sym && l.is_real()) {
                return false;
            }
            legs.push(leg);
        }
        let dec = self.uni[sym].dec;
        let at = |f: fn(&Instrument) -> f64| {
            let v = |i: Option<&Instrument>| i.map_or(Some(1.0), |i| i.usd(f(i)));
            Some(rd(v(legs[0])? / v(legs[1])?, dec)).filter(|x| *x != 0.0)
        };
        let (Some(px), Some(prev)) = (at(|i| i.px), at(|i| i.prev_close)) else { return false };
        let open = at(|i| i.open).unwrap_or(prev);
        let ins = &mut self.uni[sym];
        if ins.source != "calc" || prev != ins.prev_close {
            ins.prev_close = prev; // adoption, or a new day
            ins.open = open;
            ins.high = px.max(open);
            ins.low = px.min(open);
        }
        ins.px = px;
        ins.high = ins.high.max(px);
        ins.low = ins.low.min(px);
        ins.vwap = px;
        ins.source = "calc";
        ins.ts = now();
        true
    }

    pub fn derive_crosses(&mut self) {
        let is_cross = |s: &String, i: &Instrument| i.kind == "fx" && code(s).len() == 6 && !self.cnbc.contains_key(s);
        let todo: Vec<String> = self.uni.iter().filter(|(s, i)| is_cross(s, i)).map(|(s, _)| s.clone()).collect();
        for s in todo {
            self.reprice_cross(&s);
        }
    }

    // --- discovery -----------------------------------------------------------

    fn add_discovered(&mut self, t: &str, name: &str, px: f64, avg_vol: f64, feed: &str) -> &mut Instrument {
        let sym = format!("{t} US Equity");
        self.discovered.insert(sym.clone(), name.into());
        self.cnbc.insert(sym.clone(), feed.into()); // keep it on every live poll
        self.add(Spec {
            symbol: sym,
            name: name.into(),
            kind: "eq".into(),
            sector: "Equity".into(),
            exch: "CNBC".into(),
            ccy: "USD".into(),
            base: px,
            vol: 0.45,
            dec: 2,
            yf: Some(t.into()),
            avg_vol,
            blurb: "Discovered symbol via live feed.".into(),
            ..Default::default()
        })
    }

    /// Re-create discovered tickers after a restart. The stored value is
    /// client-writable, so anything malformed is skipped.
    pub fn restore_discovered(&mut self, stored: &Value) -> usize {
        for (sym, e) in stored.as_object().into_iter().flatten() {
            let t = sym.split(' ').next().unwrap_or("");
            if *sym != format!("{t} US Equity") || !is_ticker(t) || self.uni.contains_key(sym) {
                continue;
            }
            let name = e.as_str().or(e["name"].as_str()).filter(|n| !n.is_empty()).unwrap_or(t);
            let px = if e["px"].is_null() { Some(1.0) } else { num(&e["px"]) };
            let Some(px) = px.filter(|p| *p > 0.0) else { continue };
            let feed = Some(gs(e, "feed")).filter(|f| is_ticker(f)).unwrap_or(t);
            self.add_discovered(t, &head(name, 64), px, 500_000.0, feed);
        }
        self.discovered.len()
    }

    fn has_feed(&self, sym: &str) -> bool {
        self.uni.get(sym).is_some_and(|i| i.kind == "bond" || i.is_real() || self.cnbc.contains_key(sym))
    }

    /// Universe matches for a query, best first.
    fn search(&self, q: &str, limit: usize) -> Vec<Value> {
        let first = code(q);
        let mut hits: Vec<(u8, usize, &Instrument)> = Vec::new();
        for (sym, ins) in &self.uni {
            let (t, name) = (code(sym), ins.name.to_uppercase());
            let score = if sym.to_uppercase() == q {
                0
            } else if t == first {
                1
            } else if t.starts_with(first) {
                3
            } else if name.starts_with(first) {
                4
            } else if name.contains(first) {
                5
            } else {
                continue;
            };
            // strict mode: only tickers with a real data source resolve
            if !self.live_only || self.has_feed(sym) {
                hits.push((score, sym.chars().count(), ins));
            }
        }
        hits.sort_by_key(|h| (h.0, h.1));
        hits.iter().take(limit).map(|h| match_row(h.2)).collect()
    }
}

fn cmd_group(t: &str) -> &'static str {
    match t {
        "CL1" | "CO1" | "NG1" => "energy",
        "GC1" | "SI1" | "HG1" | "PL1" => "metals",
        _ => "grains",
    }
}

fn match_row(i: &Instrument) -> Value {
    json!({"symbol": i.symbol, "name": i.name, "kind": i.kind, "exch": i.exch})
}

pub fn is_ticker(t: &str) -> bool {
    static RE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[A-Z]{1,5}(?:[.-][A-Z])?$").unwrap());
    RE.is_match(t)
}

fn tickerish(t: &str) -> bool {
    static RE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[A-Z][A-Z0-9.\-]{0,9}$").unwrap());
    RE.is_match(t)
}

/// str.title()
fn title(s: &str) -> String {
    let mut start = true;
    s.chars()
        .flat_map(|c| {
            let out: Vec<char> = if start { c.to_uppercase().collect() } else { c.to_lowercase().collect() };
            start = !c.is_alphabetic();
            out
        })
        .collect()
}

/// Misses are remembered for 10 minutes; the map is bounded because queries
/// come from the client.
static MISSES: LazyLock<Mutex<IndexMap<String, f64>>> = LazyLock::new(Default::default);

fn remember_miss(q: &str) {
    let mut m = lock(&MISSES);
    if m.len() >= 2000 {
        let t = now();
        m.retain(|_, exp| *exp > t);
        while m.len() >= 2000 {
            m.shift_remove_index(0);
        }
    }
    m.insert(q.into(), now() + 600.0);
}

/// Add an unknown US ticker from the live quote feed.
fn discover(q: &str) -> Option<Value> {
    if mode() == Mode::Sim || !is_ticker(q) || lock(&MISSES).get(q).is_some_and(|e| *e > now()) {
        return None;
    }
    let forms = [q.to_string(), q.replace('-', "."), q.replace('.', "-")]; // BRK-B vs BRK.B
    let found = forms.into_iter().find_map(|f| live::fetch_cnbc(std::slice::from_ref(&f)).remove(&f).map(|d| (f, d)));
    let Some((feed, d)) = found else {
        remember_miss(q);
        return None;
    };
    // the feed fuzzy-matches unrelated foreign instruments: want a US listing
    // or a matching name prefix
    let exch = d.exchange.to_uppercase();
    let us = d.country.eq_ignore_ascii_case("US")
        || ["NASDAQ", "NYSE", "ARCA", "AMEX", "CBOE", "OTC"].iter().any(|x| exch.contains(x));
    if !us && !head(&d.name.to_uppercase(), 8).contains(&head(q, 2)) {
        remember_miss(q);
        return None;
    }
    let sym = format!("{q} US Equity");
    let (row, stored) = {
        let mut m = market();
        if let Some(i) = m.uni.get(&sym) {
            return Some(match_row(i));
        }
        let name = if d.name.trim().is_empty() { q.to_string() } else { head(&title(d.name.trim()), 64) };
        m.add_discovered(q, &name, d.last, d.vol.unwrap_or(0.0).max(500_000.0), &feed);
        m.apply_quote(&sym, &d);
        let stored: Map<String, Value> = m
            .discovered
            .iter()
            .map(|(k, v)| (k.clone(), json!({"name": v, "px": m.uni[k].px, "feed": m.cnbc.get(k)})))
            .collect();
        (match_row(&m.uni[&sym]), stored)
    };
    let _ = prefs::set("discovered", Value::Object(stored));
    Some(row)
}

/// Match a user query to symbols: universe, FX cross, live discovery, then the
/// SEC company list. No lock is held across the network calls.
pub fn resolve(query: &str) -> Vec<Value> {
    let q = query.trim().to_uppercase();
    if q.is_empty() {
        return vec![];
    }
    let first = code(&q).to_string();
    {
        let mut m = market();
        let out = m.search(&q, 8);
        if !out.is_empty() {
            return out;
        }
        if first.len() == 6 && first.chars().all(|c| c.is_ascii_alphabetic()) {
            if let Some(s) = m.ensure_cross(&first[..3], &first[3..]) {
                return vec![match_row(&m.uni[&s])];
            }
        }
    }
    // "NOKBF US Equity" must resolve exactly like "NOKBF"
    let mut parts: Vec<&str> = q.split_whitespace().collect();
    while parts.len() > 1
        && ["EQUITY", "INDEX", "CURNCY", "CMDTY", "GOVT", "CORP", "MUNI", "US"].contains(&parts[parts.len() - 1])
    {
        parts.pop();
    }
    if parts.len() == 1 && tickerish(parts[0]) {
        if let Some(r) = discover(parts[0]) {
            return vec![r];
        }
    }
    if mode() == Mode::Sim || !(tickerish(parts[0]) || parts[0].chars().all(char::is_alphabetic)) {
        return vec![];
    }
    let cands = live::sec_name_matches(&parts.join(" "), 6);
    if cands.iter().any(|(t, _)| t == parts[0]) {
        if let Some(r) = discover(parts[0]) {
            return vec![r];
        }
    }
    cands
        .into_iter()
        .map(|(t, name)| json!({"symbol": t, "name": name, "kind": "eq", "exch": "SEC LIST", "ephemeral": true}))
        .collect()
}

/// Chart bars: real history first, then Yahoo, then (never in live-only mode)
/// the simulation.
pub fn history(sym: &str, rng: &str) -> Value {
    let (m, yf) = {
        let mk = market();
        (mk.mode, mk.uni.get(sym).and_then(|i| i.yf.clone()))
    };
    if m != Mode::Sim {
        if let Some((bars, src)) = live::history(sym, rng) {
            let iv = if rng == "1D" || rng == "5D" { rng } else { "1d" };
            return json!({"symbol": sym, "range": rng, "interval": iv, "bars": bars_json(&bars), "source": src});
        }
        let (yr, iv) = match rng {
            "1D" => ("1d", "1m"),
            "5D" => ("5d", "15m"),
            "1M" => ("1mo", "1d"),
            "3M" => ("3mo", "1d"),
            "6M" => ("6mo", "1d"),
            "2Y" => ("2y", "1d"),
            "5Y" => ("5y", "1wk"),
            _ => ("1y", "1d"),
        };
        if let Some(Ok(bars)) = yf.map(|t| live::yahoo(&t, yr, iv)) {
            let tail = &bars[bars.len().saturating_sub(1000)..];
            return json!({"symbol": sym, "range": rng, "interval": iv, "bars": bars_json(tail), "source": "live-yf"});
        }
    }
    let mk = market();
    if mk.live_only || !mk.uni.contains_key(sym) {
        return json!({"symbol": sym, "range": rng, "interval": "1d", "bars": [], "source": "none"});
    }
    let bars = match rng {
        "1D" => mk.sim_intraday(sym, 1, 1),
        "5D" => mk.sim_intraday(sym, 15, 5),
        "1M" => mk.sim_daily(sym, 22),
        "3M" => mk.sim_daily(sym, 64),
        "6M" => mk.sim_daily(sym, 128),
        "1Y" => mk.sim_daily(sym, 252),
        "2Y" => mk.sim_daily(sym, 504),
        _ => mk.sim_daily(sym, 1300).into_iter().step_by(5).collect(),
    };
    let iv = if rng == "5D" { "1d" } else { rng };
    json!({"symbol": sym, "range": rng, "interval": iv, "bars": bars_json(&bars), "source": "sim"})
}

/// Refresh the 52-week range (background only: this uses the network).
pub fn refresh_yearly(sym: &str) {
    let yf = market().uni.get(sym).and_then(|i| i.yf.clone());
    let bars = live::history(sym, "1Y").map(|(b, _)| b).or_else(|| live::yahoo(&yf?, "1y", "1d").ok());
    if let Some(b) = bars {
        market().set_range52(sym, &b);
    }
}

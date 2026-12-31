//! Smaller official datasets: Nasdaq screener and calendars, FRED macro and
//! labor dashboards.

use crate::live::nasdaq_json;
use crate::util::*;
use indexmap::IndexMap;
use std::collections::HashMap;
use std::sync::{Arc, LazyLock, Mutex};

// --- whole-market screener -------------------------------------------------------

/// Every US listing (~7,000 rows), or one venue. Cached five minutes.
pub fn all_stocks(market: &str) -> Res<Arc<Value>> {
    static CACHE: LazyLock<Mutex<HashMap<&'static str, (f64, Arc<Value>)>>> = LazyLock::new(Default::default);
    let mk = if market.eq_ignore_ascii_case("nasdaq") { "nasdaq" } else { "all" };
    if let Some((t, p)) = lock(&CACHE).get(mk) {
        if now() - t < 300.0 {
            return Ok(p.clone());
        }
    }
    let venue = if mk == "nasdaq" { "&exchange=NASDAQ" } else { "" };
    let d = match nasdaq_json(&format!("https://api.nasdaq.com/api/screener/stocks?download=true{venue}"), 30) {
        Ok(d) => d,
        // an outage shows the last good copy: its "asof" says how old it is
        Err(e) => return lock(&CACHE).get(mk).map(|c| c.1.clone()).ok_or(e),
    };
    let out: Vec<Value> = rows(&d["data"], "rows").iter().filter_map(screener_row).collect();
    let asof = Some(gs(&d["data"], "asof")).filter(|s| !s.is_empty()).unwrap_or(gs(&d["data"]["table"], "asof"));
    let p = Arc::new(json!({"source": "live", "asof": asof, "count": out.len(), "rows": out, "market": mk,
                            "fetched": now() as i64}));
    if !out_is_empty(&p) {
        lock(&CACHE).insert(mk, (now(), p.clone())); // an empty answer is retried, not kept
    }
    Ok(p)
}

fn out_is_empty(p: &Value) -> bool {
    rows(p, "rows").is_empty()
}

fn screener_row(r: &Value) -> Option<Value> {
    let sym = gs(r, "symbol").trim().to_uppercase();
    if sym.is_empty() {
        return None;
    }
    Some(json!({
        "symbol": sym, "name": gs(r, "name"), "px": money(&r["lastsale"]), "chg": money(&r["netchange"]),
        "pct": money(&r["pctchange"]), "volume": money(&r["volume"]), "cap": money(&r["marketCap"]),
        "country": gs(r, "country"), "sector": gs(r, "sector"), "exchange": gs(r, "exchange").to_uppercase(),
    }))
}

// --- earnings / dividend calendar ----------------------------------------------------

fn calendar_rows(kind: &str, date: &str) -> Res<Arc<Vec<Value>>> {
    type Days = IndexMap<String, (f64, Arc<Vec<Value>>)>;
    static CACHE: LazyLock<Mutex<Days>> = LazyLock::new(Default::default);
    let key = format!("{kind}|{date}");
    if let Some((t, r)) = lock(&CACHE).get(&key) {
        if now() - t < 6.0 * 3600.0 {
            return Ok(r.clone());
        }
    }
    let d = nasdaq_json(&format!("https://api.nasdaq.com/api/calendar/{kind}?date={date}"), 12)?;
    // earnings live at data.rows, dividends at data.calendar.rows
    let got = if d["data"]["rows"].is_array() { rows(&d["data"], "rows") } else { rows(&d["data"]["calendar"], "rows") };
    let r = Arc::new(got.to_vec());
    let mut c = lock(&CACHE);
    while c.len() >= 60 {
        c.shift_remove_index(0);
    }
    c.insert(key, (now(), r.clone()));
    Ok(r)
}

pub fn calendar_row(kind: &str, date: &str, r: &Value) -> Value {
    let sym = gs(r, "symbol").trim().to_uppercase();
    if kind == "earnings" {
        let when = match gs(r, "time") {
            "time-pre-market" => "BMO",
            "time-after-hours" => "AMC",
            "" => "time-not-supplied",
            t => t,
        };
        return json!({"date": date, "symbol": sym, "name": gs(r, "name"), "time": when,
                      "eps_est": money(&r["epsForecast"]), "n_ests": num(&r["noOfEsts"]).unwrap_or(0.0) as i64,
                      "mktcap": money(&r["marketCap"]), "fiscal_q": gs(r, "fiscalQuarterEnding")});
    }
    let amount = if r["dividend_Rate"].is_null() { &r["dividend"] } else { &r["dividend_Rate"] };
    json!({"date": date, "symbol": sym, "name": gs(r, "companyName"), "amount": money(amount),
           "yield_pct": money(&r["yield"]), "ex_date": first_str(r, &["dividend_Ex_Date", "exDividend_Date_"]),
           "record": first_str(r, &["record_Date", "recordDate"]), "declare": gs(r, "declarationDate"),
           "pay": first_str(r, &["payment_Date", "dividendPaymentDate"])})
}

pub fn calendar(kind: &str, days: i64) -> Value {
    let kind = if kind == "dividends" { "dividends" } else { "earnings" };
    let dates: Vec<String> = (0..days.clamp(1, 14)).map(|i| add_days(today(), i).to_string()).collect();
    let days = par_map(&dates, 4, |d| {
        let day = calendar_rows(kind, d).ok()?;
        Some(day.iter().map(|r| calendar_row(kind, d, r)).collect::<Vec<_>>())
    });
    let down = days.iter().all(Option::is_none);
    let out: Vec<Value> = days.into_iter().flatten().flatten().collect();
    let note = if down {
        "NASDAQ CALENDAR UNAVAILABLE — NOT AN EMPTY WEEK, RETRY SHORTLY"
    } else if kind == "earnings" {
        "CONSENSUS EPS ESTIMATES ARE ANALYST COUNT-WEIGHTED, FROM NASDAQ'S PUBLIC CALENDAR"
    } else {
        "OFFICIAL DECLARED DIVIDENDS FROM NASDAQ'S PUBLIC CALENDAR"
    };
    json!({"source": "live", "kind": kind, "days": dates.len(), "note": note, "rows": out})
}

// --- FRED ------------------------------------------------------------------------------

/// (id, name, unit, kind, days fetched). "index" series also get a YoY.
type Series = (&'static str, &'static str, &'static str, &'static str, i64);

const MACRO: [Series; 8] = [
    ("CPIAUCSL", "CPI-U (All Items)", "idx", "index", 900),
    ("PCEPILFE", "Core PCE Price Index", "idx", "index", 900),
    ("UNRATE", "Unemployment Rate", "%", "rate", 900),
    ("PAYEMS", "Nonfarm Payrolls", "k jobs", "index", 900),
    ("RSAFS", "Retail Sales", "$M", "index", 900),
    ("GDPC1", "Real GDP", "$B", "index", 2900),
    ("T10Y2Y", "10Y-2Y Treasury Spread", "%", "rate", 400),
    ("FEDFUNDS", "Effective Fed Funds", "%", "rate", 900),
];

const JOBS: [Series; 10] = [
    ("PAYEMS", "Nonfarm Payrolls", "k jobs", "level", 900),
    ("UNRATE", "Unemployment Rate", "%", "rate", 900),
    ("ICSA", "Initial Claims (weekly)", "k", "level", 400),
    ("CCSA", "Continuing Claims (weekly)", "k", "level", 400),
    ("JTSJOL", "Job Openings — JOLTS", "k", "level", 900),
    ("JTSHIL", "Hires — JOLTS", "k", "level", 900),
    ("JTSQUR", "Quits Rate — JOLTS", "%", "rate", 900),
    ("CIVPART", "Labor Force Participation", "%", "rate", 900),
    ("EMRATIO", "Employment-Population Ratio", "%", "rate", 900),
    ("CES0500000003", "Avg Hourly Earnings — Private", "$/hr", "index", 900),
];

pub type Obs = Vec<(String, f64)>;

pub fn parse_fred(text: &str) -> Obs {
    let one = |l: &str| {
        let (d, v) = l.split_once(',')?;
        Some((d.to_string(), v.trim().parse().ok()?)) // FRED prints "." for missing
    };
    text.lines().skip(1).filter_map(one).collect()
}

/// FRED's CDN only answers clients that say they are curl-compatible.
const FRED_UA: &str = "curl/8.7.1 (compatible; bloomterm/1.0)";

fn fred(id: &str, days: i64) -> Obs {
    let url = format!("https://fred.stlouisfed.org/graph/fredgraph.csv?id={id}&cosd={}", add_days(today(), -days));
    for _ in 0..2 {
        if let Ok(b) = http(&url, 20, FRED_UA, "*/*") {
            let obs = parse_fred(&String::from_utf8_lossy(&b));
            if !obs.is_empty() {
                return obs;
            }
        }
        sleep(1.0);
    }
    vec![]
}

/// Year-over-year against the year-ago DATE; None when that month was never
/// published (October 2025), instead of silently spanning 13 months.
pub fn yoy(obs: &Obs) -> Option<f64> {
    let (d, last) = obs.last()?;
    let want = format!("{}{}", d.get(..4)?.parse::<i32>().ok()? - 1, d.get(4..)?);
    let (_, base) = obs.iter().rev().find(|o| o.0 == want)?;
    (*base != 0.0).then(|| (last / base - 1.0) * 100.0)
}

/// Observations per series id, with a TTL: long for data, short for a failure.
fn series(s: &Series, fresh: bool) -> Arc<Obs> {
    type Cache = HashMap<&'static str, (f64, Arc<Obs>)>;
    static CACHE: LazyLock<Mutex<Cache>> = LazyLock::new(Default::default);
    if let Some((t, o)) = lock(&CACHE).get(s.0) {
        if !fresh && now() - t < if o.is_empty() { 60.0 } else { 6.0 * 3600.0 } {
            return o.clone();
        }
    }
    let o = Arc::new(fred(s.0, s.4));
    let mut c = lock(&CACHE);
    // a failed refresh must not wipe good numbers for the other panel
    if !o.is_empty() || c.get(s.0).is_none_or(|x| x.1.is_empty()) {
        c.insert(s.0, (now(), o.clone()));
    }
    o
}

fn history(obs: &[(String, f64)], div: f64) -> Vec<Value> {
    obs[obs.len().saturating_sub(26)..].iter().map(|(d, v)| json!([d, v / div])).collect()
}

pub fn macro_panel() -> Value {
    let out = par_map(&MACRO, 4, |s| {
        let obs = series(s, false);
        let mut r = json!({"id": s.0, "name": s.1, "unit": s.2, "kind": s.3, "last": null});
        if let Some((d, last)) = obs.last() {
            r["last"] = json!(last);
            r["prev"] = json!(obs.iter().rev().nth(1).map(|o| o.1));
            r["yoy"] = json!(if s.3 == "index" { yoy(&obs) } else { None });
            r["obs_date"] = json!(d);
            r["history"] = json!(history(&obs, 1.0));
        }
        r
    });
    json!({"source": "live", "series": out,
           "note": "OFFICIAL FRED SERIES (ST. LOUIS FED) — LEVELS & YEAR-OVER-YEAR COMPUTED FROM PUBLISHED OBSERVATIONS"})
}

/// Sahm rule: 3-month average unemployment minus the lowest 3-month average of
/// the previous 12 months; 0.50 or more signals a recession.
pub fn sahm(u: &[f64]) -> (Option<f64>, bool) {
    if u.len() < 13 {
        return (None, false);
    }
    let ma: Vec<f64> = u.windows(3).map(|w| w.iter().sum::<f64>() / 3.0).collect();
    let (last, rest) = (ma[ma.len() - 1], &ma[..ma.len() - 1]);
    let v = rd(last - fmin(rest[rest.len().saturating_sub(12)..].iter().copied()), 2);
    (Some(v), v >= 0.50)
}

fn jobs_row(s: &Series, obs: &Obs) -> Value {
    let mut r = json!({"id": s.0, "name": s.1, "unit": s.2, "last": null});
    let Some((d, last)) = obs.last() else { return r };
    let div = if s.0 == "ICSA" || s.0 == "CCSA" { 1000.0 } else { 1.0 }; // FRED counts people
    let prev = obs.iter().rev().nth(1).map(|o| o.1 / div);
    r["last"] = json!(last / div);
    r["prev"] = json!(prev);
    r["obs_date"] = json!(d);
    r["history"] = json!(history(obs, div));
    if let Some(p) = prev {
        r["chg"] = json!(rd(last / div - p, 2));
    }
    if let Some(y) = yoy(obs).filter(|_| s.3 == "index") {
        r["yoy"] = json!(rd(y, 2)); // wages only: YoY of the levels is noise
    }
    if let Some(w) = obs.get(obs.len().wrapping_sub(4)..) {
        if s.0 == "PAYEMS" {
            r["avg3m"] = json!(rd((w[3].1 - w[0].1) / 3.0, 1));
        }
        if s.0 == "ICSA" {
            r["wma4"] = json!(rd(w.iter().map(|o| o.1 / div).sum::<f64>() / 4.0, 1));
        }
    }
    r
}

/// Labor dashboard. `fresh` re-pulls every series; one that fails keeps its
/// last good row, flagged stale.
pub fn jobs(fresh: bool) -> Value {
    static CACHE: Mutex<Option<(f64, Value)>> = Mutex::new(None);
    let old = lock(&CACHE).clone();
    if let Some((t, p)) = &old {
        // rows still missing after an outage are retried soon
        let full = rows(p, "rows").iter().all(|r| !r["last"].is_null() && r["stale"] != true);
        if !fresh && now() - t < if full { 600.0 } else { 30.0 } {
            return p.clone();
        }
    }
    let mut out = par_map(&JOBS, 4, |s| jobs_row(s, &series(s, fresh)));
    let mut degraded = false;
    for r in out.iter_mut().filter(|r| r["last"].is_null()) {
        let kept = old.iter().flat_map(|(_, p)| rows(p, "rows")).find(|o| o["id"] == r["id"] && !o["last"].is_null());
        if let Some(o) = kept {
            *r = o.clone();
            r["stale"] = json!(true);
            degraded = true;
        }
    }
    let u = out.iter().find(|r| r["id"] == "UNRATE").map(|r| rows(r, "history").iter().filter_map(|h| h[1].as_f64()).collect());
    let (value, signal) = sahm(&u.unwrap_or_else(Vec::new));
    let p = json!({
        "source": "live", "fetched": now() as i64, "degraded": degraded,
        "note": "OFFICIAL FRED LABOR SERIES (ST. LOUIS FED) · PAYROLLS CHG = MONTHLY NET · SAHM = 3M AVG UNEMPLOYMENT MINUS TRAILING-12M LOW, RECESSION LINE +0.50PP",
        "rows": out, "sahm": {"value": value, "signal": signal},
    });
    *lock(&CACHE) = Some((now(), p.clone()));
    p
}

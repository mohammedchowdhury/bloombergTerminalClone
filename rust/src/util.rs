//! Shared helpers: time, HTTP, JSON access, Python-compatible rounding and RNG.

use chrono::{DateTime, Datelike, Duration as Days, Local, NaiveDate, TimeZone, Utc};
use chrono_tz::{America::New_York, Tz};
use std::io::Read;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{LazyLock, Mutex, MutexGuard};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

pub use serde_json::{json, Map, Value};
pub type Res<T> = Result<T, String>;

pub const BROWSER_UA: &str = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36";

/// SEC fair access asks for contact details; the user supplies their own.
pub static SEC_UA: LazyLock<String> = LazyLock::new(|| {
    std::env::var("SEC_USER_AGENT")
        .unwrap_or_else(|_| "BloombergTerminal educational research contact@example.com".into())
});

/// Lock that survives a panic in another thread: one bad request must not
/// take the whole server down with a poisoned mutex.
pub fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

// --- time ------------------------------------------------------------------

pub fn now() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map_or(0.0, |d| d.as_secs_f64())
}

pub fn sleep(secs: f64) {
    std::thread::sleep(Duration::from_secs_f64(secs.max(0.0)));
}

pub fn today() -> NaiveDate {
    Local::now().date_naive()
}

pub fn et_now() -> DateTime<Tz> {
    Utc::now().with_timezone(&New_York)
}

/// Epoch seconds of a New York wall-clock time.
pub fn et_epoch(d: NaiveDate, h: u32, m: u32) -> i64 {
    let naive = d.and_hms_opt(h, m, 0).unwrap_or_default();
    New_York.from_local_datetime(&naive).earliest().map_or(0, |t| t.timestamp())
}

pub fn weekend(d: NaiveDate) -> bool {
    d.weekday().num_days_from_monday() >= 5
}

pub fn add_days(d: NaiveDate, n: i64) -> NaiveDate {
    d + Days::days(n)
}

pub fn iso(s: &str) -> Option<NaiveDate> {
    NaiveDate::parse_from_str(s, "%Y-%m-%d").ok()
}

pub fn mdy(s: &str) -> Option<NaiveDate> {
    NaiveDate::parse_from_str(s, "%m/%d/%Y").ok()
}

pub fn stamp() -> String {
    Local::now().format("%Y-%m-%d %H:%M").to_string()
}

// --- numbers ---------------------------------------------------------------

/// Python's round(x, d): correctly rounded on the exact binary value, ties to even.
pub fn rd(x: f64, d: usize) -> f64 {
    format!("{x:.d$}").parse().unwrap_or(x)
}

/// Python's round(x) for whole numbers.
pub fn ri(x: f64) -> i64 {
    x.round_ties_even() as i64
}

/// '7,722.72' / '+1.02%' / 4.8 -> number.
pub fn num_str(s: &str) -> Option<f64> {
    let t: String = s.chars().filter(|c| !matches!(c, ',' | '%' | '+')).collect();
    t.trim().parse::<f64>().ok().filter(|v| v.is_finite())
}

pub fn num(v: &Value) -> Option<f64> {
    match v {
        Value::Number(n) => n.as_f64(),
        Value::String(s) => num_str(s),
        _ => None,
    }
}

/// '$3,318,209,790' / '($0.05)' / '-0.74%' -> number (Nasdaq's money cells).
pub fn money(v: &Value) -> Option<f64> {
    let s = match v {
        Value::Number(n) => return n.as_f64(),
        Value::String(s) if !s.is_empty() => s,
        _ => return None,
    };
    let neg = s.contains('(') || s.trim().trim_start_matches('$').starts_with('-');
    let digits: String = s.chars().filter(|c| c.is_ascii_digit() || *c == '.').collect();
    let x: f64 = digits.parse().ok()?;
    Some(if neg { -x } else { x })
}

pub fn fmax(it: impl IntoIterator<Item = f64>) -> f64 {
    it.into_iter().fold(f64::NEG_INFINITY, f64::max)
}

pub fn fmin(it: impl IntoIterator<Item = f64>) -> f64 {
    it.into_iter().fold(f64::INFINITY, f64::min)
}

// --- JSON access -----------------------------------------------------------

pub fn gs<'a>(v: &'a Value, k: &str) -> &'a str {
    v.get(k).and_then(Value::as_str).unwrap_or("")
}

pub fn gf(v: &Value, k: &str) -> Option<f64> {
    v.get(k).and_then(Value::as_f64)
}

pub fn rows<'a>(v: &'a Value, k: &str) -> &'a [Value] {
    v.get(k).and_then(Value::as_array).map_or(&[], |a| a.as_slice())
}

/// First of `keys` holding a non-empty string.
pub fn first_str(v: &Value, keys: &[&str]) -> String {
    keys.iter().map(|k| gs(v, k)).find(|s| !s.is_empty()).unwrap_or("").to_string()
}

pub fn head(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// Leading ticker of a terminal symbol: "AAPL US Equity" -> "AAPL".
pub fn code(sym: &str) -> &str {
    sym.split_whitespace().next().unwrap_or("")
}

pub fn quote_url(s: &str) -> String {
    let mut out = String::new();
    for b in s.bytes() {
        if b.is_ascii_alphanumeric() || b"_.-~".contains(&b) {
            out.push(b as char);
        } else {
            out.push_str(&format!("%{b:02X}"));
        }
    }
    out
}

pub fn unquote(s: &str, plus: bool) -> String {
    let b = s.as_bytes();
    let (mut out, mut i) = (Vec::with_capacity(b.len()), 0);
    while i < b.len() {
        let hex = b.get(i + 1..i + 3).filter(|_| b[i] == b'%');
        let byte = hex
            .filter(|h| h.iter().all(u8::is_ascii_hexdigit))
            .and_then(|h| std::str::from_utf8(h).ok())
            .and_then(|h| u8::from_str_radix(h, 16).ok());
        if let Some(v) = byte {
            out.push(v);
            i += 3;
        } else {
            out.push(if plus && b[i] == b'+' { b' ' } else { b[i] });
            i += 1;
        }
    }
    String::from_utf8_lossy(&out).into_owned()
}

/// roxmltree text of the first direct child called `name`.
pub fn child_text<'a>(n: roxmltree::Node<'a, '_>, name: &str) -> &'a str {
    n.children().find(|c| c.tag_name().name() == name).and_then(|c| c.text()).unwrap_or("").trim()
}

// --- HTTP ------------------------------------------------------------------

#[derive(Debug)]
pub struct HttpErr {
    pub status: Option<u16>,
    pub msg: String,
}

impl From<HttpErr> for String {
    fn from(e: HttpErr) -> String {
        e.msg
    }
}

static AGENT: LazyLock<ureq::Agent> = LazyLock::new(|| ureq::AgentBuilder::new().build());

pub fn read_body(res: Result<ureq::Response, ureq::Error>) -> Result<Vec<u8>, HttpErr> {
    let r = res.map_err(|e| match e {
        ureq::Error::Status(c, _) => HttpErr { status: Some(c), msg: format!("HTTP {c}") },
        e => HttpErr { status: None, msg: e.to_string() },
    })?;
    let mut b = Vec::new();
    r.into_reader()
        .take(30_000_000) // cap: no unbounded reads
        .read_to_end(&mut b)
        .map_err(|e| HttpErr { status: None, msg: e.to_string() })?;
    Ok(b)
}

pub fn http(url: &str, timeout: u64, ua: &str, accept: &str) -> Result<Vec<u8>, HttpErr> {
    let req = AGENT.get(url).timeout(Duration::from_secs(timeout));
    read_body(req.set("User-Agent", ua).set("Accept", accept).call())
}

/// One request per connection. Nasdaq never answers a request that leaves
/// the connection open for reuse.
pub fn http_once(url: &str, timeout: u64, ua: &str, accept: &str) -> Result<Vec<u8>, HttpErr> {
    let req = AGENT.get(url).timeout(Duration::from_secs(timeout)).set("Connection", "close");
    read_body(req.set("User-Agent", ua).set("Accept", accept).call())
}

pub fn http_text(url: &str, timeout: u64) -> Res<String> {
    Ok(String::from_utf8_lossy(&http(url, timeout, BROWSER_UA, "*/*")?).into_owned())
}

pub fn http_json(url: &str, timeout: u64) -> Res<Value> {
    serde_json::from_slice(&http(url, timeout, BROWSER_UA, "application/json")?).map_err(|e| e.to_string())
}

pub fn sec_json(url: &str, timeout: u64) -> Res<Value> {
    serde_json::from_slice(&http(url, timeout, &SEC_UA, "*/*")?).map_err(|e| e.to_string())
}

pub fn post_form(url: &str, ua: &str, form: &[(&str, &str)]) -> Res<String> {
    let req = AGENT.post(url).timeout(Duration::from_secs(20)).set("User-Agent", ua);
    let b = read_body(req.set("X-Requested-With", "XMLHttpRequest").send_form(form))?;
    Ok(String::from_utf8_lossy(&b).into_owned())
}

/// Map over items on `n` threads, keeping input order.
pub fn par_map<T: Sync, R: Send>(items: &[T], n: usize, f: impl Fn(&T) -> R + Sync) -> Vec<R> {
    let next = AtomicUsize::new(0);
    let out: Mutex<Vec<(usize, R)>> = Mutex::new(Vec::with_capacity(items.len()));
    std::thread::scope(|s| {
        for _ in 0..n.min(items.len()) {
            s.spawn(|| loop {
                let i = next.fetch_add(1, Ordering::Relaxed);
                let Some(item) = items.get(i) else { break };
                let r = f(item);
                lock(&out).push((i, r));
            });
        }
    });
    let mut v = out.into_inner().unwrap_or_else(|e| e.into_inner());
    v.sort_by_key(|(i, _)| *i);
    v.into_iter().map(|(_, r)| r).collect()
}

/// Run `f` forever on its own thread, sleeping between passes. A panic in one
/// pass is logged and the loop carries on.
pub fn every(secs: f64, name: &'static str, mut f: impl FnMut() + Send + 'static) {
    std::thread::spawn(move || loop {
        if std::panic::catch_unwind(std::panic::AssertUnwindSafe(&mut f)).is_err() {
            eprintln!("{name}: pass failed, will retry");
        }
        sleep(secs);
    });
}

/// Like `every`, for jobs that can fail: a failed pass is retried after five
/// minutes instead of a full period, so an outage at startup heals itself.
pub fn every_ok(secs: f64, name: &'static str, mut f: impl FnMut() -> bool + Send + 'static) {
    std::thread::spawn(move || loop {
        let ok = std::panic::catch_unwind(std::panic::AssertUnwindSafe(&mut f)).unwrap_or(false);
        if !ok {
            eprintln!("{name}: pass failed, will retry");
        }
        sleep(if ok { secs } else { secs.min(300.0) });
    });
}
